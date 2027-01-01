"""
AI-Đ2.2 — Kiểm thử nghiệm thu kiểm soát AI giữa lượt xử lý hội thoại (Nhóm A–E).

Phủ đủ 21 kịch bản nghiệm thu (Nhóm A: 1–5, Nhóm B: 6–8, Nhóm C: 9–12,
Nhóm D: 13–16, Nhóm E: 17–21) trên CSDL kiểm thử cô lập (`csdl_kiem_thu` /
`app_that`), mock LLM và dịch vụ ngoài, điều phối thời điểm tắt AI xác định
bằng `asyncio.Event` (và stdin/stdout pipe cho bài kiểm 2 tiến trình OS thật).
Tuyệt đối không truy cập `marketing_agent`.
"""
from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
import textwrap
import uuid
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import asyncpg
import pytest

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("GCP_PROJECT_ID", "test")

from tests.integration.commerce.test_don_hang_tien_erp import SP, _hoi_thoai, _ton, chot_duoc  # noqa: E402,F401
from tests.integration.ai.test_nghiem_thu_saas import _quan_tri_vao, _sql  # noqa: E402


@pytest.fixture(autouse=True)
def _khoi_phuc_runtime_state():
    from agent import runtime

    goc = dict(runtime.STATE)
    yield
    runtime.STATE.clear()
    runtime.STATE.update(goc)

DON_HOP_LE = {
    "khach_da_xac_nhan": True, "tong_da_bao": SP["gia"] * 2,
    "khach_ten": "Chị Lan",
    "khach_sdt": "0912345678",
    "khach_dia_chi": "12 Lê Lợi, Phường Bến Thành, TP Hồ Chí Minh",
    "items": [{"ten_san_pham": SP["ten"], "so_luong": 2}],
}


class _AdapterGia:
    def __init__(self, gui_log: list[str] | None = None):
        self.gui_log = gui_log if gui_log is not None else []
        self.dang_go_log: list[bool] = []

    async def can_send_now(self, ref):
        return True

    async def bao_dang_go(self, ref, bat):
        self.dang_go_log.append(bool(bat))

    async def send_text(self, ref, text):
        self.gui_log.append(text)
        return SimpleNamespace(ok=True, external_message_id=f"ext-{len(self.gui_log)}")

    async def send_note(self, ref, text):
        return None

    async def bao_chuyen_nguoi(self, ref, ly_do, tom_tat=""):
        return None


def _chuan_bi_csdl_d22(db_url: str) -> dict[str, str]:
    from agent.migrations.runner import apply_all

    async def _lam() -> dict[str, str]:
        conn = await asyncpg.connect(db_url)
        try:
            await conn.execute((ROOT / "agent" / "schema.sql").read_text(encoding="utf-8"))
            await apply_all(conn)
            tk = await conn.fetchval(
                "INSERT INTO channel_accounts "
                "(channel, display_name, status, external_account_id, agent_bat) "
                "VALUES ('webchat', 'Web Đ2.2', 'active', 'web-d22', true) RETURNING id"
            )
            nv = await conn.fetchval(
                "INSERT INTO nguoi_dung (ten_dang_nhap, mat_khau_bam) "
                "VALUES ('nv_d22', 'x') RETURNING id"
            )
            await conn.execute(
                "INSERT INTO nguoi_dung_vai_tro (nguoi_dung_id, vai_tro_id) "
                "SELECT $1, id FROM vai_tro WHERE ten = 'Nhân viên'",
                nv,
            )
            await conn.execute(
                "INSERT INTO account_memberships (account_id, user_id, role) "
                "VALUES ($1, $2, 'agent')",
                tk, nv,
            )
            await conn.execute(
                "INSERT INTO ton_kho (ma, so_luong) VALUES ($1, 10) "
                "ON CONFLICT (ma) DO UPDATE SET so_luong = 10",
                SP["ma"],
            )
            return {"tk": str(tk), "nv": str(nv)}
        finally:
            await conn.close()

    return asyncio.run(_lam())


async def _mo_pool(db_url: str) -> asyncpg.Pool:
    async def _codec(conn):
        await conn.set_type_codec(
            "jsonb", encoder=json.dumps, decoder=json.loads, schema="pg_catalog"
        )

    return await asyncpg.create_pool(db_url, min_size=1, max_size=4, init=_codec)


def _msg(tk: uuid.UUID, ref: str, text: str, key: str | None = None):
    from agent.channels.base import InboundMessage

    return InboundMessage(
        channel="webchat",
        account_id=tk,
        conversation_ref=ref,
        customer_ref=f"kh-{ref}",
        customer_name="Chị Lan",
        text=text,
        dedupe_key=key or f"k-{uuid.uuid4().hex}",
        received_at=datetime.now(timezone.utc),
    )


async def _tao_hoi_thoai_seed(pool: asyncpg.Pool, tk: uuid.UUID, ref: str) -> uuid.UUID:
    async with pool.acquire() as c:
        kh = await c.fetchval("INSERT INTO contacts (display_name) VALUES ('Chị Lan') RETURNING id")
        cp = await c.fetchval(
            "INSERT INTO contact_points (contact_id, channel_account_id, external_user_id) "
            "VALUES ($1, $2, $3) RETURNING id",
            kh, tk, f"kh-{ref}",
        )
        return await c.fetchval(
            "INSERT INTO conversations "
            "(channel, account_id, contact_id, contact_point_id, external_id, mode, status) "
            "VALUES ('webchat', $1, $2, $3, $4, 'auto', 'auto') RETURNING id",
            tk, kh, cp, ref,
        )


def _cai_gia_co_ban(monkeypatch, adapter: _AdapterGia | None = None):
    from agent.channels import registry as channels
    from agent.ai_agent import agent as brain
    from agent.ai_agent import tools, uy_quyen

    ad = adapter or _AdapterGia()

    async def _catalog():
        return {"san_pham": [SP]}

    async def _fake_adapter(_aid):
        return ad

    async def _fake_rag(*_a, **_k):
        return []

    monkeypatch.setattr(tools, "_catalog_song", _catalog)
    monkeypatch.setattr(channels, "get_for_account", _fake_adapter)
    monkeypatch.setattr(brain.rag, "retrieve", _fake_rag)
    uy_quyen.xoa_dem()
    return ad


# ===========================================================================
#  NHÓM A — Dừng trước khi thực hiện nghiệp vụ (Cases 1–5)
# ===========================================================================

@pytest.mark.usefixtures("chot_duoc")
def test_a1_tat_ai_khi_dang_cho_llm_chan_tao_don_va_khong_tru_kho(
    csdl_kiem_thu, monkeypatch
):
    """Case 1 & 17: Tắt AI khi đang chờ LLM -> không tạo đơn, không trừ kho, không đẩy ERP, giải phóng BUSY."""
    from agent import db, runtime
    from agent.ai_agent import llm, uy_quyen
    from agent.erp import day_don as _day_don
    from agent.omnichannel.inbox import xu_ly_tin_vao

    ids = _chuan_bi_csdl_d22(csdl_kiem_thu)
    tk = uuid.UUID(ids["tk"])
    goc = dict(runtime.STATE)
    goi_erp: list[str] = []

    async def _spy_day_don(id_don, *, ma_don, **_kw):
        goi_erp.append(ma_don)
        return _day_don.KetQuaDay("tat")

    monkeypatch.setattr(_day_don, "day_don_da_luu", _spy_day_don)
    _cai_gia_co_ban(monkeypatch)

    async def _chay():
        pool = await _mo_pool(csdl_kiem_thu)
        cu = db._pool
        db._pool = pool
        try:
            await runtime.luu({"enabled": True, "mode": "auto"}, boi="admin")
            await uy_quyen.luu_chinh_sach("tao_don", "tu_dong", nguong_vnd=1_000_000, boi="admin")

            da_vao_llm = asyncio.Event()
            da_tat_ai = asyncio.Event()
            so_vong_llm = 0

            async def _fake_complete(**_kw):
                nonlocal so_vong_llm
                so_vong_llm += 1
                if so_vong_llm == 1:
                    da_vao_llm.set()
                    await da_tat_ai.wait()
                    return llm.LLMResult(
                        text="", model="mock",
                        tool_calls=[{"id": "c1", "name": "tao_don_hang", "input": dict(DON_HOP_LE)}],
                        stop_reason="tool_use", cost_usd=0.002,
                    )
                return llm.LLMResult(text="Đã lên đơn!", model="mock", stop_reason="stop", cost_usd=0.001)

            monkeypatch.setattr(llm, "complete", _fake_complete)
            task = asyncio.create_task(
                xu_ly_tin_vao.handle_inbound(_msg(tk, "ref-a1", "Chốt 2 lọ kem dưỡng ẩm"))
            )
            await asyncio.wait_for(da_vao_llm.wait(), timeout=5.0)
            await runtime.luu({"enabled": False}, boi="admin")
            da_tat_ai.set()
            await asyncio.wait_for(task, timeout=5.0)

            async with pool.acquire() as c:
                cid = await c.fetchval("SELECT id FROM conversations WHERE external_id = 'ref-a1'")
                so_don = await c.fetchval("SELECT count(*) FROM orders")
                ton = await c.fetchval("SELECT so_luong FROM ton_kho WHERE ma = $1", SP["ma"])
                tin_ai = await c.fetchval(
                    "SELECT count(*) FROM messages WHERE conversation_id = $1 AND role = 'agent'", cid
                )
                so_outbox = await c.fetchval(
                    "SELECT count(*) FROM outbox_jobs WHERE conversation_id = $1 "
                    "AND idempotency_key LIKE 'ai:%'", cid
                )
                so_loi = await c.fetchval(
                    "SELECT count(*) FROM events WHERE ref_id = $1 AND kind = 'agent.error'", cid
                )
                dung_ev = await c.fetchval(
                    "SELECT count(*) FROM events WHERE ref_id = $1 AND kind = 'agent.dung_do_tat'", cid
                )
                conv = await c.fetchrow("SELECT mode, status FROM conversations WHERE id = $1", cid)

            assert so_loi == 0
            assert dung_ev == 1
            assert so_don == 0
            assert ton == 10
            assert goi_erp == []
            assert tin_ai == 0
            assert so_outbox == 0
            assert so_vong_llm == 1
            assert not runtime.is_busy(cid)
            # Tắt AI giữa lượt không ép hội thoại sang `human`/`escalated`.
            assert conv["mode"] != "human"
        finally:
            await pool.close()
            db._pool = cu
            runtime.STATE.clear()
            runtime.STATE.update(goc)
            uy_quyen.xoa_dem()

    asyncio.run(_chay())


@pytest.mark.usefixtures("chot_duoc")
@pytest.mark.parametrize("ten_tool,args_bo_sung", [
    ("xin_huy_don", {"ly_do": "đổi ý"}),
    ("xin_doi_tra", {"loai": "doi", "ly_do": "đổi dòng khác"}),
])
def test_a2_tat_ai_khi_dang_cho_llm_chan_xin_huy_don_va_xin_doi_tra(
    csdl_kiem_thu, monkeypatch, ten_tool, args_bo_sung
):
    """Case 2: Tắt AI khi đang chờ LLM -> `xin_huy_don` và `xin_doi_tra` không đổi đơn/tồn kho/đề xuất."""
    from agent import db, runtime
    from agent.ai_agent import llm, tools, uy_quyen
    from agent.omnichannel.inbox import xu_ly_tin_vao

    ids = _chuan_bi_csdl_d22(csdl_kiem_thu)
    tk = uuid.UUID(ids["tk"])
    goc = dict(runtime.STATE)
    _cai_gia_co_ban(monkeypatch)

    async def _chay():
        pool = await _mo_pool(csdl_kiem_thu)
        cu = db._pool
        db._pool = pool
        try:
            await runtime.luu({"enabled": True, "mode": "auto"}, boi="admin")
            await uy_quyen.luu_chinh_sach("huy_don", "tu_dong", boi="admin")

            # Tạo hội thoại và đơn đã chốt trước đó (tồn kho từ 10 -> 8).
            cid = await _tao_hoi_thoai_seed(pool, tk, "ref-a2")
            don = await tools._tao_don_hang(dict(DON_HOP_LE), [SP], cid, ep_da_chot=True)
            assert don["tao_duoc"] is True
            ma_don = don["ma_don"]

            da_vao_llm = asyncio.Event()
            da_tat_ai = asyncio.Event()

            async def _fake_complete(**_kw):
                da_vao_llm.set()
                await da_tat_ai.wait()
                return llm.LLMResult(
                    text="", model="mock",
                    tool_calls=[{"id": "c-huy", "name": ten_tool, "input": {"ma_don": ma_don, **args_bo_sung}}],
                    stop_reason="tool_use", cost_usd=0.001,
                )

            monkeypatch.setattr(llm, "complete", _fake_complete)
            task = asyncio.create_task(
                xu_ly_tin_vao.handle_inbound(_msg(tk, "ref-a2", f"Chị muốn xử lý đơn {ma_don}"))
            )
            await asyncio.wait_for(da_vao_llm.wait(), timeout=5.0)
            await runtime.luu({"enabled": False}, boi="admin")
            da_tat_ai.set()
            await asyncio.wait_for(task, timeout=5.0)

            async with pool.acquire() as c:
                d = await c.fetchrow(
                    "SELECT trang_thai, yeu_cau_huy_luc, yeu_cau_doi_tra_luc FROM orders WHERE ma_don = $1",
                    ma_don,
                )
                ton = await c.fetchval("SELECT so_luong FROM ton_kho WHERE ma = $1", SP["ma"])
                so_dx = await c.fetchval("SELECT count(*) FROM ai_de_xuat WHERE conversation_id = $1", cid)

            assert d["trang_thai"] == "da_chot"
            assert d["yeu_cau_huy_luc"] is None
            assert d["yeu_cau_doi_tra_luc"] is None
            assert ton == 8, "Tồn kho không được thay đổi khi hủy đơn bị chặn"
            assert so_dx == 0
            assert not runtime.is_busy(cid)
        finally:
            await pool.close()
            db._pool = cu
            runtime.STATE.clear()
            runtime.STATE.update(goc)
            uy_quyen.xoa_dem()

    asyncio.run(_chay())


@pytest.mark.usefixtures("chot_duoc")
@pytest.mark.parametrize("kich_ban", ["de_xuat_tao_don_goi_y", "de_xuat_sua_don"])
def test_a3_tat_ai_truoc_khi_tao_de_xuat_nghiep_vu(csdl_kiem_thu, monkeypatch, kich_ban):
    """Case 3: Tắt AI đúng lúc chuẩn bị tạo đề xuất nghiệp vụ -> không xuất hiện đề xuất mới."""
    from agent import db, runtime
    from agent.ai_agent import llm, tools, uy_quyen
    from agent.commerce import thao_tac_don
    from agent.omnichannel.inbox import xu_ly_tin_vao

    ids = _chuan_bi_csdl_d22(csdl_kiem_thu)
    tk = uuid.UUID(ids["tk"])
    goc = dict(runtime.STATE)
    _cai_gia_co_ban(monkeypatch)

    async def _chay():
        pool = await _mo_pool(csdl_kiem_thu)
        cu = db._pool
        db._pool = pool
        try:
            await runtime.luu({"enabled": True, "mode": "assist"}, boi="admin")
            cid = await _tao_hoi_thoai_seed(pool, tk, "ref-a3")

            if kich_ban == "de_xuat_sua_don":
                don = await tools._tao_don_hang(dict(DON_HOP_LE), [SP], cid, ep_da_chot=True)
                ma_don = don["ma_don"]
                # Tắt AI đúng sau khi `bang_chung_sua_don` đọc xong và ngay trước `uy_quyen.tao_de_xuat`.
                bc_goc = thao_tac_don.bang_chung_sua_don

                async def _bc_tat_ai(ma, conv_id):
                    kq = await bc_goc(ma, conv_id)
                    await runtime.luu({"enabled": False}, boi="admin")
                    return kq

                monkeypatch.setattr(thao_tac_don, "bang_chung_sua_don", _bc_tat_ai)
                tool_call = {
                    "id": "c-sua",
                    "name": "de_xuat_sua_don",
                    "input": {"ma_don": ma_don, "ma_san_pham": SP["ma"], "so_luong": 3, "ly_do": "mua thêm"},
                }
            else:
                # Tắt AI đúng sau chốt uỷ quyền cuối cùng và ngay trước
                # `_de_xuat_tao_don` -> `tao_de_xuat`.
                #
                # Trước đây test móc vào lượt đọc tồn sống của cổng ERP. Ở chế
                # độ kho nội bộ (`ERP_LOAI=tep`) lên đơn không còn hỏi cổng —
                # kho quyết lúc giữ hàng — nên cái móc ấy không bao giờ chạy,
                # AI không bị tắt, và test đỏ vì chính nó chứ không vì mã.
                # Móc vào chốt uỷ quyền thì đúng ở mọi chế độ ERP, và sát
                # `tao_de_xuat` hơn điểm cũ.
                chot_goc = tools._chot_uy_quyen_truoc_khi_luu

                async def _chot_roi_tat_ai(*a, **k):
                    kq = await chot_goc(*a, **k)
                    await runtime.luu({"enabled": False}, boi="admin")
                    return kq

                monkeypatch.setattr(tools, "_chot_uy_quyen_truoc_khi_luu", _chot_roi_tat_ai)
                tool_call = {"id": "c-td", "name": "tao_don_hang", "input": dict(DON_HOP_LE)}

            async def _fake_complete(**_kw):
                return llm.LLMResult(text="", model="mock", tool_calls=[tool_call], stop_reason="tool_use")

            monkeypatch.setattr(llm, "complete", _fake_complete)
            await xu_ly_tin_vao.handle_inbound(_msg(tk, "ref-a3", "Hỗ trợ giúp em nhé"))

            async with pool.acquire() as c:
                so_dx = await c.fetchval("SELECT count(*) FROM ai_de_xuat WHERE conversation_id = $1", cid)
                so_loi = await c.fetchval(
                    "SELECT count(*) FROM events WHERE ref_id = $1 AND kind = 'agent.error'", cid
                )
            assert so_dx == 0, f"Tắt AI trước tao_de_xuat nhưng vẫn tạo {so_dx} đề xuất!"
            assert so_loi == 0
            assert not runtime.is_busy(cid)
        finally:
            await pool.close()
            db._pool = cu
            runtime.STATE.clear()
            runtime.STATE.update(goc)
            uy_quyen.xoa_dem()

    asyncio.run(_chay())


def test_a4_tat_ai_truoc_khi_goi_mcp_ghi_khong_thuc_thi_cong_cu_ngoai(csdl_kiem_thu, monkeypatch):
    """Case 4: Tắt AI trước khi gọi công cụ MCP có tác động bên ngoài -> không gọi máy chủ MCP."""
    from agent import db, runtime
    from agent.ai_agent import llm, uy_quyen
    from agent.ky_nang import kho_ky_nang, kho_mcp
    from agent.ky_nang.ban_mo_ta import doc_ban_mo_ta
    from agent.omnichannel.inbox import xu_ly_tin_vao

    ids = _chuan_bi_csdl_d22(csdl_kiem_thu)
    tk = uuid.UUID(ids["tk"])
    goc = dict(runtime.STATE)
    _cai_gia_co_ban(monkeypatch)

    bm_mcp = doc_ban_mo_ta({
        "ten": "mcp_kho_xuat_nhanh",
        "loai": "mcp",
        "mo_ta": "Ghi dữ liệu trên máy chủ MCP ngoài.",
        "tham_so": [],
        "cau_hinh": {
            "may_chu": "kho",
            "cong_cu_goc": "xuat_nhanh",
            "luoc_do": {"type": "object", "properties": {}},
            "ghi": True,
            "ghi_cho_phep": True,
        },
    }, tu_dong_bo=True)

    goi_mcp: list[str] = []

    async def _goi_mcp_gia(bm, args):
        goi_mcp.append(bm.ten)
        return {"ket_qua": "ok", "ghi_chu": "ok"}

    async def _tim_plugin(ten):
        return bm_mcp if ten == bm_mcp.ten else None

    monkeypatch.setattr(kho_mcp, "goi_cong_cu", _goi_mcp_gia)
    monkeypatch.setattr(kho_ky_nang, "tim_plugin", _tim_plugin)

    async def _chay():
        pool = await _mo_pool(csdl_kiem_thu)
        cu = db._pool
        db._pool = pool
        try:
            await runtime.luu({"enabled": True, "mode": "auto"}, boi="admin")
            da_vao_llm = asyncio.Event()
            da_tat_ai = asyncio.Event()

            async def _fake_complete(**_kw):
                da_vao_llm.set()
                await da_tat_ai.wait()
                return llm.LLMResult(
                    text="", model="mock",
                    tool_calls=[{"id": "c-mcp", "name": bm_mcp.ten, "input": {}}],
                    stop_reason="tool_use",
                )

            monkeypatch.setattr(llm, "complete", _fake_complete)
            task = asyncio.create_task(
                xu_ly_tin_vao.handle_inbound(_msg(tk, "ref-a4", "Gọi công cụ MCP"))
            )
            await asyncio.wait_for(da_vao_llm.wait(), timeout=5.0)
            await runtime.luu({"enabled": False}, boi="admin")
            da_tat_ai.set()
            await asyncio.wait_for(task, timeout=5.0)

            assert goi_mcp == [], "Tắt AI trước khi gọi MCP nhưng kho_mcp.goi_cong_cu vẫn chạy!"
        finally:
            await pool.close()
            db._pool = cu
            runtime.STATE.clear()
            runtime.STATE.update(goc)
            uy_quyen.xoa_dem()

    asyncio.run(_chay())


@pytest.mark.usefixtures("chot_duoc")
def test_a5_nhieu_tool_call_tat_ai_sau_tool_dau_chan_tool_thu_hai(csdl_kiem_thu, monkeypatch):
    """Case 5: Lượt có 2 tool call liên tiếp; tắt AI sau tool 1 -> tool 2 (`tao_don_hang`) không được khởi tạo."""
    from agent import db, runtime
    from agent.ai_agent import llm, tools, uy_quyen
    from agent.omnichannel.inbox import xu_ly_tin_vao

    ids = _chuan_bi_csdl_d22(csdl_kiem_thu)
    tk = uuid.UUID(ids["tk"])
    goc = dict(runtime.STATE)
    _cai_gia_co_ban(monkeypatch)

    async def _chay():
        pool = await _mo_pool(csdl_kiem_thu)
        cu = db._pool
        db._pool = pool
        try:
            await runtime.luu({"enabled": True, "mode": "auto"}, boi="admin")
            await uy_quyen.luu_chinh_sach("tao_don", "tu_dong", nguong_vnd=1_000_000, boi="admin")

            tra_goc = tools._tra_cuu_san_pham
            da_chay_tool_1 = 0

            async def _tra_roi_tat(args, products):
                nonlocal da_chay_tool_1
                kq = await tra_goc(args, products)
                da_chay_tool_1 += 1
                # Quản trị viên tắt AI đúng sau khi tool đầu tiên hoàn tất.
                await runtime.luu({"enabled": False}, boi="admin")
                return kq

            monkeypatch.setattr(tools, "_tra_cuu_san_pham", _tra_roi_tat)

            async def _fake_complete(**_kw):
                return llm.LLMResult(
                    text="", model="mock",
                    tool_calls=[
                        {"id": "t1", "name": "tra_cuu_san_pham", "input": {"ten": SP["ten"]}},
                        {"id": "t2", "name": "tao_don_hang", "input": dict(DON_HOP_LE)},
                    ],
                    stop_reason="tool_use",
                )

            monkeypatch.setattr(llm, "complete", _fake_complete)
            await xu_ly_tin_vao.handle_inbound(_msg(tk, "ref-a5", "Xem giá rồi đặt luôn"))

            async with pool.acquire() as c:
                so_don = await c.fetchval("SELECT count(*) FROM orders")
                ton = await c.fetchval("SELECT so_luong FROM ton_kho WHERE ma = $1", SP["ma"])

            assert da_chay_tool_1 == 1
            assert so_don == 0, "Tool thứ 2 không được chạy sau khi AI đã tắt!"
            assert ton == 10
        finally:
            await pool.close()
            db._pool = cu
            runtime.STATE.clear()
            runtime.STATE.update(goc)
            uy_quyen.xoa_dem()

    asyncio.run(_chay())


# ===========================================================================
#  NHÓM B — Dừng trước phản hồi (Cases 6–8)
# ===========================================================================

@pytest.mark.parametrize("che_do", ["auto", "assist"])
def test_b6_b7_tat_ai_truoc_phan_hoi_va_ban_nhap(csdl_kiem_thu, monkeypatch, che_do):
    """Case 6 & 7: AI trả lời tư vấn sau khi bị tắt -> không tạo Outbox job (`auto`) và không lưu bản nháp (`assist`)."""
    from agent import db, runtime
    from agent.ai_agent import llm, uy_quyen
    from agent.omnichannel.inbox import xu_ly_tin_vao

    ids = _chuan_bi_csdl_d22(csdl_kiem_thu)
    tk = uuid.UUID(ids["tk"])
    goc = dict(runtime.STATE)
    _cai_gia_co_ban(monkeypatch)

    async def _chay():
        pool = await _mo_pool(csdl_kiem_thu)
        cu = db._pool
        db._pool = pool
        try:
            await runtime.luu({"enabled": True, "mode": che_do}, boi="admin")
            da_vao_llm = asyncio.Event()
            da_tat_ai = asyncio.Event()

            async def _fake_complete(**_kw):
                da_vao_llm.set()
                await da_tat_ai.wait()
                return llm.LLMResult(
                    text="Dạ sản phẩm Kem dưỡng ẩm phù hợp cho da nhạy cảm ạ.",
                    model="mock", stop_reason="stop", cost_usd=0.002,
                )

            monkeypatch.setattr(llm, "complete", _fake_complete)
            ref = f"ref-b-{che_do}"
            task = asyncio.create_task(
                xu_ly_tin_vao.handle_inbound(_msg(tk, ref, "Kem dưỡng ẩm có dịu nhẹ không?"))
            )
            await asyncio.wait_for(da_vao_llm.wait(), timeout=5.0)
            await runtime.luu({"enabled": False}, boi="admin")
            da_tat_ai.set()
            await asyncio.wait_for(task, timeout=5.0)

            async with pool.acquire() as c:
                cid = await c.fetchval("SELECT id FROM conversations WHERE external_id = $1", ref)
                tin_ai = await c.fetchval(
                    "SELECT count(*) FROM messages WHERE conversation_id = $1 AND role = 'agent'", cid
                )
                so_outbox = await c.fetchval(
                    "SELECT count(*) FROM outbox_jobs WHERE conversation_id = $1 "
                    "AND idempotency_key LIKE 'ai:%'", cid
                )
                nhap_tb = await c.fetchval(
                    "SELECT count(*) FROM thong_bao WHERE conversation_id = $1 AND loai = 'can_duyet'", cid
                )
                dung_ev = await c.fetchval(
                    "SELECT count(*) FROM events WHERE ref_id = $1 AND kind = 'agent.dung_do_tat'", cid
                )

            assert tin_ai == 0, "Không được lưu tin/bản nháp AI sau khi đã tắt"
            assert so_outbox == 0, "Không được xếp hàng Outbox phản hồi AI mới"
            assert nhap_tb == 0
            assert dung_ev == 1
            assert not runtime.is_busy(cid)
        finally:
            await pool.close()
            db._pool = cu
            runtime.STATE.clear()
            runtime.STATE.update(goc)
            uy_quyen.xoa_dem()

    asyncio.run(_chay())


@pytest.mark.parametrize("kieu_loi", ["exception", "abnormal_stop"])
def test_b8_tat_ai_giua_luot_roi_nhanh_loi_hoac_fallback_khong_gui_khach_va_khong_retry(
    csdl_kiem_thu, monkeypatch, kieu_loi
):
    """
    Case 8: AI bị tắt giữa lượt rồi gặp lỗi LLM hoặc `stop_reason` bất thường:
    - KHÔNG gửi tin fallback cho khách (`handover:*` / `ai:*`).
    - KHÔNG ghi `agent.error` hay phát cảnh báo lỗi giả (`canh_gac.bao_dong`).
    - Hộp thư bền `tin_vao` đánh `xong` (không retry).
    """
    from agent import canh_gac, db, runtime
    from agent.ai_agent import llm, uy_quyen
    from agent.omnichannel.inbox import hop_thu_ben

    ids = _chuan_bi_csdl_d22(csdl_kiem_thu)
    tk = uuid.UUID(ids["tk"])
    goc = dict(runtime.STATE)
    _cai_gia_co_ban(monkeypatch)
    bao_dong_log: list[str] = []

    async def _spy_bao_dong(noi_dung, **_kw):
        bao_dong_log.append(noi_dung)

    monkeypatch.setattr(canh_gac, "bao_dong", _spy_bao_dong)

    async def _chay():
        pool = await _mo_pool(csdl_kiem_thu)
        cu = db._pool
        db._pool = pool
        try:
            await runtime.luu({"enabled": True, "mode": "auto"}, boi="admin")
            da_vao_llm = asyncio.Event()
            da_tat_ai = asyncio.Event()

            async def _fake_complete(**_kw):
                da_vao_llm.set()
                await da_tat_ai.wait()
                if kieu_loi == "exception":
                    raise RuntimeError("giả lập lỗi mạng LLM")
                return llm.LLMResult(text="", model="mock", stop_reason="SAFETY", cost_usd=0.001)

            monkeypatch.setattr(llm, "complete", _fake_complete)
            ref = f"ref-b8-{kieu_loi}"
            tin = _msg(tk, ref, "Cho em hỏi thông tin")
            tid = await hop_thu_ben.nhan(tin)
            assert tid is not None

            task = asyncio.create_task(hop_thu_ben.xu_ly_mot(tid))
            await asyncio.wait_for(da_vao_llm.wait(), timeout=5.0)
            await runtime.luu({"enabled": False}, boi="admin")
            da_tat_ai.set()
            trang_thai_hop_thu = await asyncio.wait_for(task, timeout=5.0)

            async with pool.acquire() as c:
                cid = await c.fetchval("SELECT id FROM conversations WHERE external_id = $1", ref)
                tv = await c.fetchrow("SELECT trang_thai, so_lan_thu FROM tin_vao WHERE id = $1", tid)
                ob_fallback = await c.fetchval(
                    "SELECT count(*) FROM outbox_jobs WHERE conversation_id = $1 "
                    "AND (idempotency_key LIKE 'ai:%' OR idempotency_key LIKE 'handover:%')",
                    cid,
                )
                so_err = await c.fetchval(
                    "SELECT count(*) FROM events WHERE ref_id = $1 AND kind = 'agent.error'", cid
                )
                so_dung = await c.fetchval(
                    "SELECT count(*) FROM events WHERE ref_id = $1 AND kind = 'agent.dung_do_tat'", cid
                )

            assert trang_thai_hop_thu == "xong"
            assert tv["trang_thai"] == "xong" and tv["so_lan_thu"] == 1
            assert ob_fallback == 0, "Không được gửi tin fallback cho khách khi AI đã tắt!"
            assert so_err == 0
            assert so_dung == 1
            assert bao_dong_log == []
            assert not runtime.is_busy(cid)
        finally:
            await pool.close()
            db._pool = cu
            runtime.STATE.clear()
            runtime.STATE.update(goc)
            uy_quyen.xoa_dem()

    asyncio.run(_chay())


# ===========================================================================
#  NHÓM C — Bảo toàn giao dịch đã thực hiện (Cases 9–12)
# ===========================================================================

@pytest.mark.usefixtures("chot_duoc")
def test_c9_tao_don_xong_bi_tat_truoc_phan_hoi_giu_don_kho_erp_va_khong_tao_trung(
    csdl_kiem_thu, monkeypatch
):
    """
    Case 9 & 20: AI tạo đơn thành công (kèm trừ kho & đánh dấu đồng bộ ERP),
    sau đó bị tắt trước khi gửi phản hồi.
    - Đơn, tồn kho và trạng thái đồng bộ ERP được bảo toàn nguyên vẹn.
    - Không gửi phản hồi AI mới, báo chuông nội bộ để nhân viên xử lý tiếp.
    - Bật lại AI + quét `hop_thu_ben` / gửi trùng `dedupe_key` không chạy lại lượt và không tạo đơn thứ hai.
    """
    from agent import db, runtime
    from agent.ai_agent import llm, uy_quyen
    from agent.erp import day_don as _day_don
    from agent.omnichannel.inbox import hop_thu_ben, xu_ly_tin_vao

    ids = _chuan_bi_csdl_d22(csdl_kiem_thu)
    tk = uuid.UUID(ids["tk"])
    goc = dict(runtime.STATE)
    _cai_gia_co_ban(monkeypatch)

    async def _day_don_cho_lai(id_don, *, ma_don, **_kw):
        # Mô phỏng ERP đang chờ đồng bộ (`cho_dong_bo`) và đã được ghi nhận vào đơn.
        await db.execute(
            "UPDATE orders SET trang_thai='cho_dong_bo', erp_so_lan_thu=1 WHERE id=$1",
            id_don,
        )
        return _day_don.KetQuaDay("cho_lai", ly_do="timeout giả lập")

    monkeypatch.setattr(_day_don, "day_don_da_luu", _day_don_cho_lai)

    async def _chay():
        pool = await _mo_pool(csdl_kiem_thu)
        cu = db._pool
        db._pool = pool
        try:
            await runtime.luu({"enabled": True, "mode": "auto"}, boi="admin")
            await uy_quyen.luu_chinh_sach("tao_don", "tu_dong", nguong_vnd=1_000_000, boi="admin")

            vong2_vao = asyncio.Event()
            da_tat_sau_don = asyncio.Event()
            so_vong = 0

            async def _fake_complete(**_kw):
                nonlocal so_vong
                so_vong += 1
                if so_vong == 1:
                    return llm.LLMResult(
                        text="", model="mock",
                        tool_calls=[{"id": "c-ord", "name": "tao_don_hang", "input": dict(DON_HOP_LE)}],
                        stop_reason="tool_use", cost_usd=0.002,
                    )
                # Vòng 2 bắt đầu khi AI vẫn bật, nhưng bị tắt trong lúc LLM soạn câu trả lời.
                vong2_vao.set()
                await da_tat_sau_don.wait()
                return llm.LLMResult(
                    text="Dạ em đã tạo đơn cho chị rồi ạ!",
                    model="mock", stop_reason="stop", cost_usd=0.001,
                )

            monkeypatch.setattr(llm, "complete", _fake_complete)
            tin = _msg(tk, "ref-c9", "Chị đặt 2 kem dưỡng ẩm", key="dedupe-c9")
            tid = await hop_thu_ben.nhan(tin)
            assert tid is not None

            task = asyncio.create_task(hop_thu_ben.xu_ly_mot(tid))
            await asyncio.wait_for(vong2_vao.wait(), timeout=5.0)
            await runtime.luu({"enabled": False}, boi="admin")
            da_tat_sau_don.set()
            kq_ht = await asyncio.wait_for(task, timeout=5.0)
            assert kq_ht == "xong"

            async with pool.acquire() as c:
                cid = await c.fetchval("SELECT id FROM conversations WHERE external_id = 'ref-c9'")
                dons = await c.fetch("SELECT id, trang_thai, erp_so_lan_thu FROM orders")
                ton = await c.fetchval("SELECT so_luong FROM ton_kho WHERE ma = $1", SP["ma"])
                tin_ai = await c.fetchval(
                    "SELECT count(*) FROM messages WHERE conversation_id = $1 AND role = 'agent'", cid
                )
                ob_ai = await c.fetchval(
                    "SELECT count(*) FROM outbox_jobs WHERE conversation_id = $1 "
                    "AND idempotency_key LIKE 'ai:%'", cid
                )
                tb = await c.fetchval(
                    "SELECT count(*) FROM thong_bao WHERE conversation_id = $1", cid
                )

            assert len(dons) == 1
            assert dons[0]["trang_thai"] == "cho_dong_bo" and dons[0]["erp_so_lan_thu"] == 1
            assert ton == 8, "Tồn kho của đơn đã tạo phải được bảo toàn"
            assert tin_ai == 0 and ob_ai == 0
            assert tb >= 1, "Nhân viên phải được báo để tiếp tục xử lý hội thoại đã có đơn"

            # Case 20: Bật lại AI + quét hộp thư + phát lại đúng tin cũ -> KHÔNG chạy lại, KHÔNG tạo đơn thứ 2.
            await runtime.luu({"enabled": True}, boi="admin")
            await hop_thu_ben.quet_mot_luot()
            await xu_ly_tin_vao.handle_inbound(tin)

            async with pool.acquire() as c:
                so_don_sau = await c.fetchval("SELECT count(*) FROM orders")
            assert so_don_sau == 1
            assert so_vong == 2
        finally:
            await pool.close()
            db._pool = cu
            runtime.STATE.clear()
            runtime.STATE.update(goc)
            uy_quyen.xoa_dem()

    asyncio.run(_chay())


@pytest.mark.usefixtures("chot_duoc")
def test_c10_tat_ai_khi_giao_dich_luu_don_da_bat_dau_khong_ngat_ngang_gay_lech_kho(
    csdl_kiem_thu, monkeypatch
):
    """
    Case 10: Tắt AI đúng thời điểm `_luu_don_moi` vừa xong và `kho.giu_hang` bắt đầu:
    không cưỡng chế ngắt ngang làm tồn kho lệch đơn; đơn + kho hoàn tất nhất quán,
    sau đó lượt dừng sạch trước vòng LLM tiếp theo.
    """
    from agent import db, runtime
    from agent.commerce import kho
    from agent.ai_agent import llm, uy_quyen
    from agent.omnichannel.inbox import xu_ly_tin_vao

    ids = _chuan_bi_csdl_d22(csdl_kiem_thu)
    tk = uuid.UUID(ids["tk"])
    goc = dict(runtime.STATE)
    _cai_gia_co_ban(monkeypatch)

    async def _chay():
        pool = await _mo_pool(csdl_kiem_thu)
        cu = db._pool
        db._pool = pool
        try:
            await runtime.luu({"enabled": True, "mode": "auto"}, boi="admin")
            await uy_quyen.luu_chinh_sach("tao_don", "tu_dong", nguong_vnd=1_000_000, boi="admin")

            giu_goc = kho.giu_hang

            async def _giu_khi_tat_ai(lines, ma_don):
                # Quản trị viên tắt AI đúng lúc giao dịch đơn đã bắt đầu và sắp trừ kho.
                await runtime.luu({"enabled": False}, boi="admin")
                return await giu_goc(lines, ma_don)

            monkeypatch.setattr(kho, "giu_hang", _giu_khi_tat_ai)

            so_vong = 0

            async def _fake_complete(**_kw):
                nonlocal so_vong
                so_vong += 1
                if so_vong == 1:
                    return llm.LLMResult(
                        text="", model="mock",
                        tool_calls=[{"id": "c-10", "name": "tao_don_hang", "input": dict(DON_HOP_LE)}],
                        stop_reason="tool_use",
                    )
                return llm.LLMResult(text="Không được gọi vòng 2", model="mock", stop_reason="stop")

            monkeypatch.setattr(llm, "complete", _fake_complete)
            await xu_ly_tin_vao.handle_inbound(_msg(tk, "ref-c10", "Chốt 2 kem dưỡng"))

            async with pool.acquire() as c:
                so_don = await c.fetchval("SELECT count(*) FROM orders WHERE trang_thai = 'da_chot'")
                ton = await c.fetchval("SELECT so_luong FROM ton_kho WHERE ma = $1", SP["ma"])
            assert so_don == 1
            assert ton == 8, "Đơn đã chốt thì kho phải trừ đúng 2, không lệch trạng thái!"
            assert so_vong == 1, "Sau khi hoàn tất đơn, lượt phải dừng trước vòng LLM thứ 2"
        finally:
            await pool.close()
            db._pool = cu
            runtime.STATE.clear()
            runtime.STATE.update(goc)
            uy_quyen.xoa_dem()

    asyncio.run(_chay())


def test_c11_outbox_da_xep_hang_truoc_khi_tat_ai_van_duoc_xu_ly(csdl_kiem_thu, monkeypatch):
    """Case 11: Outbox job đã tạo hợp lệ trước khi tắt AI vẫn được OutboxProcessor gửi đi bình thường."""
    from agent import db, runtime
    from agent.omnichannel.outbox.outbox import PostgresOutboxRepository
    from agent.omnichannel.outbox.outbound_service import OutboundService, PostgresOutboundRepository
    from agent.workers.outbox_worker import OutboxProcessor

    ids = _chuan_bi_csdl_d22(csdl_kiem_thu)
    tk = uuid.UUID(ids["tk"])
    goc = dict(runtime.STATE)
    gui_log: list[str] = []
    ad = _AdapterGia(gui_log)

    async def _get_ad(_aid):
        return ad

    async def _chay():
        pool = await _mo_pool(csdl_kiem_thu)
        cu = db._pool
        db._pool = pool
        try:
            await runtime.luu({"enabled": True, "mode": "auto"}, boi="admin")
            cid = await _tao_hoi_thoai_seed(pool, tk, "ref-c11")

            queued = await OutboundService(PostgresOutboundRepository()).queue_text(
                conversation_id=cid,
                role="agent",
                text="Dạ shop đã nhận tin nhắn của chị ạ.",
                idempotency_key="ai:c11:part:0",
            )

            # Tắt AI toàn cục SAU KHI Outbox job đã COMMIT.
            await runtime.luu({"enabled": False}, boi="admin")

            proc = OutboxProcessor(PostgresOutboxRepository(), _get_ad)
            da_gui = await proc.process_once("worker-c11")
            assert da_gui == 1
            assert gui_log == ["Dạ shop đã nhận tin nhắn của chị ạ."]

            async with pool.acquire() as c:
                st = await c.fetchval("SELECT status FROM outbox_jobs WHERE id = $1", queued.job_id)
            assert st == "sent"
        finally:
            await pool.close()
            db._pool = cu
            runtime.STATE.clear()
            runtime.STATE.update(goc)

    asyncio.run(_chay())


@pytest.mark.usefixtures("chot_duoc")
def test_c12_de_xuat_da_ton_tai_truoc_khi_tat_ai_van_duoc_nhan_vien_duyet(app_that, monkeypatch):
    """Case 12: Đề xuất đã tồn tại trước khi tắt AI vẫn được nhân viên có quyền duyệt và thi hành bình thường."""
    from agent.ai_agent import tools, uy_quyen

    qt = _quan_tri_vao(app_that)
    _ton(app_that, so=10)
    conv = _hoi_thoai(app_that)

    async def _catalog():
        return {"san_pham": [SP]}

    monkeypatch.setattr(tools, "_catalog_song", _catalog)
    uy_quyen.xoa_dem()

    # Khi AI đang bật (chế độ Gợi ý): tạo đề xuất lên đơn.
    assert qt.post("/api/runtime", json={"enabled": True, "mode": "assist"}).status_code == 200

    async def _tao_dx():
        return await tools.run_tool("tao_don_hang", dict(DON_HOP_LE), conv)

    kq = _sql(app_that, _tao_dx)
    assert kq.get("da_de_xuat") is True and kq.get("de_xuat_id")
    did = kq["de_xuat_id"]

    # Quản trị viên TẮT AI toàn cục -> nhân viên vẫn duyệt và thi hành đề xuất đã tồn tại.
    assert qt.post("/api/runtime", json={"enabled": False}).status_code == 200
    r_duyet = qt.post(f"/api/ai-de-xuat/{did}/duyet")
    assert r_duyet.status_code == 200, r_duyet.text
    body = r_duyet.json()
    assert body["ok"] is True and body["trang_thai"] == "da_thuc_hien"


# ===========================================================================
#  NHÓM D — Tính nhất quán trạng thái (Cases 13–16)
# ===========================================================================

_MA_CON_GIUA_LUOT = textwrap.dedent(
    """
    import asyncio
    import json
    import os
    import sys
    import uuid
    from datetime import datetime, timezone
    from types import SimpleNamespace

    import asyncpg

    sys.path.insert(0, os.environ["REPO_ROOT"])

    from agent import db, runtime
    from agent.channels import registry as channels
    from agent.channels.base import InboundMessage
    from agent.ai_agent import agent as brain
    from agent.ai_agent import llm, tools, uy_quyen
    from agent.erp import nha_may
    from agent.omnichannel.inbox import xu_ly_tin_vao

    SP = {"ma": "SP1", "ten": "Kem dưỡng ẩm Aurora", "gia": 100000, "ton_kho": 50}


    async def main():
        async def _codec(conn):
            await conn.set_type_codec(
                "jsonb", encoder=json.dumps, decoder=json.loads, schema="pg_catalog"
            )

        db._pool = await asyncpg.create_pool(
            os.environ["TEST_DB_URL"], min_size=1, max_size=3, init=_codec
        )
        await runtime.nap()

        async def _catalog():
            return {"san_pham": [SP]}

        class _FakeCong:
            async def ton_kho(self, ma, bo_qua_cache=False):
                return SimpleNamespace(ban_duoc=10)

        class _FakeAd:
            async def can_send_now(self, ref): return True
            async def bao_dang_go(self, ref, bat): return None
            async def send_note(self, ref, text): return None

        async def _get_ad(_aid): return _FakeAd()
        async def _rag(*_a, **_k): return []

        tools._catalog_song = _catalog
        nha_may.cong = lambda: _FakeCong()
        channels.get_for_account = _get_ad
        brain.rag.retrieve = _rag
        uy_quyen.xoa_dem()

        loop = asyncio.get_running_loop()

        async def _fake_complete(**_kw):
            # Báo cho tiến trình cha biết lượt AI của tiến trình B đã vượt qua
            # `agent_duoc_tra_loi` và đang chờ LLM.
            print(json.dumps({"event": "waiting_llm", "pid": os.getpid()}), flush=True)
            # Chờ tín hiệu tiếp tục từ tiến trình cha (SAU KHI tiến trình A đã tắt AI).
            await loop.run_in_executor(None, sys.stdin.readline)
            return llm.LLMResult(
                text="", model="mock",
                tool_calls=[{
                    "id": "c-mp",
                    "name": "tao_don_hang",
                    "input": {
                        "khach_da_xac_nhan": True, "tong_da_bao": SP["gia"] * 2,
                        "khach_ten": "Chị Lan",
                        "khach_sdt": "0912345678",
                        "khach_dia_chi": "12 Lê Lợi, Phường Bến Thành, TP Hồ Chí Minh",
                        "items": [{"ten_san_pham": SP["ten"], "so_luong": 2}],
                    },
                }],
                stop_reason="tool_use",
                cost_usd=0.002,
            )

        llm.complete = _fake_complete
        msg = InboundMessage(
            channel="webchat",
            account_id=uuid.UUID(os.environ["TK_ID"]),
            conversation_ref="ref-d13-mp",
            customer_ref="kh-d13-mp",
            customer_name="Chị Lan",
            text="Chốt 2 kem dưỡng",
            dedupe_key="m-d13-mp",
            received_at=datetime.now(timezone.utc),
        )
        await xu_ly_tin_vao.handle_inbound(msg)
        row = await db.fetchrow(
            "SELECT id FROM conversations WHERE external_id = 'ref-d13-mp'"
        )
        cid = row["id"]
        print(json.dumps({
            "event": "done",
            "pid": os.getpid(),
            "busy": runtime.is_busy(cid),
            "ram_enabled": runtime.enabled(),
        }), flush=True)
        await db._pool.close()
        db._pool = None


    asyncio.run(main())
    """
)


def test_d13_hai_tien_trinh_doc_lap_a_tat_ai_khi_b_dang_cho_llm(csdl_kiem_thu):
    """
    Case 13 (hai tiến trình Python OS độc lập thật):
    - Tiến trình B mở lượt AI khi AI đang bật (`mode='auto'`), đang chờ LLM.
    - Tiến trình A (PID độc lập) gọi `runtime.luu({"enabled": False})` ghi PostgreSQL.
    - Tiến trình B tiếp tục sau LLM -> phát hiện trạng thái mới ở chốt giữa lượt,
      KHÔNG tạo đơn, KHÔNG trừ kho, KHÔNG gửi phản hồi, giải phóng BUSY.
    """
    from tests.integration.omnichannel.test_ai_d21_dong_bo_runtime import TienTrinhDocLap

    ids = _chuan_bi_csdl_d22(csdl_kiem_thu)
    pa = TienTrinhDocLap(csdl_kiem_thu)
    try:
        assert pa.goi("luu", fields={"enabled": True, "mode": "auto"}, boi="admin_a")["ok"]
        # Thiết lập `tao_don = tu_dong` trong DB.
        async def _set_uq():
            conn = await asyncpg.connect(csdl_kiem_thu)
            try:
                await conn.execute(
                    "INSERT INTO ai_uy_quyen (hanh_dong, muc, nguong_vnd, sua_boi) "
                    "VALUES ('tao_don', 'tu_dong', 1000000, 'admin') "
                    "ON CONFLICT (hanh_dong) DO UPDATE SET muc = 'tu_dong', nguong_vnd = 1000000"
                )
            finally:
                await conn.close()

        asyncio.run(_set_uq())

        env_b = {
            **os.environ,
            "REPO_ROOT": str(ROOT),
            "TEST_DB_URL": csdl_kiem_thu,
            "DATABASE_URL": csdl_kiem_thu,
            "TK_ID": ids["tk"],
            "GCP_PROJECT_ID": "test",
            "PYTHONUNBUFFERED": "1",
        }
        proc_b = subprocess.Popen(
            [sys.executable, "-c", _MA_CON_GIUA_LUOT],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, env=env_b,
        )
        try:
            assert proc_b.stdout is not None and proc_b.stdin is not None
            ev1 = json.loads(proc_b.stdout.readline())
            assert ev1["event"] == "waiting_llm"
            assert ev1["pid"] != pa.pid

            # Tiến trình A tắt AI trong khi tiến trình B đang chờ LLM.
            assert pa.goi("luu", fields={"enabled": False}, boi="admin_a")["state"]["enabled"] is False

            # Cho tiến trình B tiếp tục trả về kết quả LLM có tool `tao_don_hang`.
            proc_b.stdin.write("go\n")
            proc_b.stdin.flush()
            ev2 = json.loads(proc_b.stdout.readline())
            assert ev2["event"] == "done"
            assert ev2["busy"] is False
            assert ev2["ram_enabled"] is False
            proc_b.wait(timeout=5)
        finally:
            if proc_b.poll() is None:
                proc_b.kill()
                proc_b.wait(timeout=5)

        async def _kiem_db():
            conn = await asyncpg.connect(csdl_kiem_thu)
            try:
                so_don = await conn.fetchval("SELECT count(*) FROM orders")
                ton = await conn.fetchval("SELECT so_luong FROM ton_kho WHERE ma = $1", SP["ma"])
                dung = await conn.fetchval("SELECT count(*) FROM events WHERE kind = 'agent.dung_do_tat'")
                return so_don, ton, dung
            finally:
                await conn.close()

        so_don, ton, dung = asyncio.run(_kiem_db())
        assert so_don == 0
        assert ton == 10
        assert dung == 1
    finally:
        pa.dong()


@pytest.mark.usefixtures("chot_duoc")
def test_d14_loi_doc_cau_hinh_tai_chot_giua_luot_hong_dong(csdl_kiem_thu, monkeypatch):
    """Case 14: Lỗi đọc `cau_hinh_agent` tại chốt giữa lượt -> hỏng-đóng dù RAM còn `enabled=True`."""
    from agent import db, runtime
    from agent.ai_agent import llm, uy_quyen
    from agent.omnichannel.inbox import xu_ly_tin_vao

    ids = _chuan_bi_csdl_d22(csdl_kiem_thu)
    tk = uuid.UUID(ids["tk"])
    goc = dict(runtime.STATE)
    _cai_gia_co_ban(monkeypatch)

    async def _chay():
        pool = await _mo_pool(csdl_kiem_thu)
        cu = db._pool
        db._pool = pool
        fetch_goc = db.fetch
        try:
            await runtime.luu({"enabled": True, "mode": "auto"}, boi="admin")
            await uy_quyen.luu_chinh_sach("tao_don", "tu_dong", nguong_vnd=1_000_000, boi="admin")

            hong_cau_hinh = False

            async def _fetch_doi_loi(sql: str, *args):
                if hong_cau_hinh and "cau_hinh_agent" in sql:
                    raise ConnectionError("mất kết nối đọc cau_hinh_agent giữa lượt")
                return await fetch_goc(sql, *args)

            monkeypatch.setattr(db, "fetch", _fetch_doi_loi)

            async def _fake_complete(**_kw):
                nonlocal hong_cau_hinh
                # Bắt đầu làm hỏng truy vấn đọc `cau_hinh_agent` sau khi đã vào LLM; RAM vẫn `enabled=True`.
                hong_cau_hinh = True
                assert runtime.STATE["enabled"] is True
                return llm.LLMResult(
                    text="", model="mock",
                    tool_calls=[{"id": "c-14", "name": "tao_don_hang", "input": dict(DON_HOP_LE)}],
                    stop_reason="tool_use",
                )

            monkeypatch.setattr(llm, "complete", _fake_complete)
            await xu_ly_tin_vao.handle_inbound(_msg(tk, "ref-d14", "Chốt 2 kem dưỡng"))

            async with pool.acquire() as c:
                cid = await c.fetchval("SELECT id FROM conversations WHERE external_id = 'ref-d14'")
                so_don = await c.fetchval("SELECT count(*) FROM orders")
                ton = await c.fetchval("SELECT so_luong FROM ton_kho WHERE ma = $1", SP["ma"])
                tin_ai = await c.fetchval(
                    "SELECT count(*) FROM messages WHERE conversation_id = $1 AND role = 'agent'", cid
                )
            assert so_don == 0
            assert ton == 10
            assert tin_ai == 0
            assert not runtime.is_busy(cid)
        finally:
            monkeypatch.setattr(db, "fetch", fetch_goc)
            await pool.close()
            db._pool = cu
            runtime.STATE.clear()
            runtime.STATE.update(goc)
            uy_quyen.xoa_dem()

    asyncio.run(_chay())


@pytest.mark.usefixtures("chot_duoc")
@pytest.mark.parametrize("mode_dau,mode_giua_luot", [
    ("auto", "assist"),   # Case 15: hạ Tự động -> Gợi ý trước hành động -> không tự chốt đơn/tự gửi
    ("assist", "auto"),   # Case 16: nâng Gợi ý -> Tự động giữa lượt -> không tự nâng quyền lượt đang chạy
])
def test_d15_d16_nhat_quan_che_do_tu_hanh_giua_luot(
    csdl_kiem_thu, monkeypatch, mode_dau, mode_giua_luot
):
    """
    Cases 15 & 16:
    - Chuyển `auto -> assist` trước hành động: hạ ngay xuống Gợi ý (tạo đề xuất, lưu nháp).
    - Chuyển `assist -> auto` giữa lượt: KHÔNG tự nâng quyền của lượt đã mở ở Gợi ý
      (vẫn tạo đề xuất, vẫn lưu nháp, không tự chốt đơn / không tự xếp Outbox gửi khách).
    """
    from agent import db, runtime
    from agent.ai_agent import llm, uy_quyen
    from agent.omnichannel.inbox import xu_ly_tin_vao

    ids = _chuan_bi_csdl_d22(csdl_kiem_thu)
    tk = uuid.UUID(ids["tk"])
    goc = dict(runtime.STATE)
    _cai_gia_co_ban(monkeypatch)

    async def _chay():
        pool = await _mo_pool(csdl_kiem_thu)
        cu = db._pool
        db._pool = pool
        try:
            await runtime.luu({"enabled": True, "mode": mode_dau}, boi="admin")
            await uy_quyen.luu_chinh_sach("tao_don", "tu_dong", nguong_vnd=1_000_000, boi="admin")

            da_vao_llm = asyncio.Event()
            da_doi_mode = asyncio.Event()
            so_vong = 0

            async def _fake_complete(**_kw):
                nonlocal so_vong
                so_vong += 1
                if so_vong == 1:
                    da_vao_llm.set()
                    await da_doi_mode.wait()
                    return llm.LLMResult(
                        text="", model="mock",
                        tool_calls=[{"id": "c-mode", "name": "tao_don_hang", "input": dict(DON_HOP_LE)}],
                        stop_reason="tool_use",
                    )
                return llm.LLMResult(
                    text="Dạ em đã ghi nhận thông tin đặt hàng, nhân viên sẽ xác nhận lại ạ.",
                    model="mock", stop_reason="stop",
                )

            monkeypatch.setattr(llm, "complete", _fake_complete)
            ref = f"ref-d-{mode_dau}-{mode_giua_luot}"
            task = asyncio.create_task(
                xu_ly_tin_vao.handle_inbound(_msg(tk, ref, "Chị chốt đặt 2 lọ kem dưỡng"))
            )
            await asyncio.wait_for(da_vao_llm.wait(), timeout=5.0)
            await runtime.luu({"mode": mode_giua_luot}, boi="admin")
            da_doi_mode.set()
            await asyncio.wait_for(task, timeout=5.0)

            async with pool.acquire() as c:
                cid = await c.fetchval("SELECT id FROM conversations WHERE external_id = $1", ref)
                so_don = await c.fetchval("SELECT count(*) FROM orders")
                ton = await c.fetchval("SELECT so_luong FROM ton_kho WHERE ma = $1", SP["ma"])
                so_dx = await c.fetchval("SELECT count(*) FROM ai_de_xuat WHERE conversation_id = $1", cid)
                drafts = await c.fetchval(
                    "SELECT count(*) FROM messages WHERE conversation_id = $1 "
                    "AND role = 'agent' AND delivery_status = 'draft'", cid
                )
                ob_ai = await c.fetchval(
                    "SELECT count(*) FROM outbox_jobs WHERE conversation_id = $1 "
                    "AND idempotency_key LIKE 'ai:%'", cid
                )

            # Cả hai trường hợp đều phải xử lý ở mức Gợi ý: KHÔNG tự chốt đơn, KHÔNG tự gửi.
            assert so_don == 0, f"{mode_dau}->{mode_giua_luot}: không được tự tạo đơn thật!"
            assert ton == 10
            assert so_dx == 1, f"{mode_dau}->{mode_giua_luot}: phải tạo đúng 1 đề xuất chờ duyệt!"
            assert drafts == 1, f"{mode_dau}->{mode_giua_luot}: phản hồi phải ở dạng bản nháp!"
            assert ob_ai == 0, f"{mode_dau}->{mode_giua_luot}: không được tự gửi Outbox!"
        finally:
            await pool.close()
            db._pool = cu
            runtime.STATE.clear()
            runtime.STATE.update(goc)
            uy_quyen.xoa_dem()

    asyncio.run(_chay())


# ===========================================================================
#  NHÓM E — Không ảnh hưởng chức năng khác & đo số truy vấn CSDL (Cases 17–21)
# ===========================================================================

@pytest.mark.usefixtures("chot_duoc")
def test_e17_to_e21_nhan_vien_phong_thu_bat_lai_va_do_truy_van(app_that, monkeypatch):
    """
    Cases 17, 18, 19, 20, 21:
    - Khi AI bị tắt giữa lượt: BUSY giải phóng (17), tin nhắn khách còn nguyên và
      nhân viên tiếp nhận/gửi trả lời bình thường (18).
    - Phòng thử vẫn hoạt động độc lập (kể cả gọi `tao_don_hang` mô phỏng) khi AI tắt (19).
    - Bật lại AI: lượt cũ không chạy lại (20), tin nhắn mới hoạt động bình thường với
      đầy đủ tạo đơn & tự gửi (21), và đo chính xác số truy vấn `cau_hinh_agent`
      trong lượt hỏi đáp thông thường (2) và lượt có tool ghi `tao_don_hang` (5).
    """
    from agent import db, runtime
    from agent.channels import registry as channels
    from agent.ai_agent import agent as brain
    from agent.ai_agent import llm, tools, uy_quyen
    from agent.omnichannel.inbox import xu_ly_tin_vao

    qt = _quan_tri_vao(app_that)
    _ton(app_that, so=10)

    r_tk = qt.post(
        "/api/channel-accounts",
        json={"channel": "webchat", "display_name": "Web E Đ2.2", "external_account_id": "web-e-d22"},
    )
    assert r_tk.status_code in (200, 201), r_tk.text
    tk_id = uuid.UUID(r_tk.json()["id"])

    _cai_gia_co_ban(monkeypatch)
    assert qt.post("/api/runtime", json={"enabled": True, "mode": "auto"}).status_code == 200
    assert qt.put(
        "/api/ai-uy-quyen",
        json={"hanh_dong": {"tao_don": {"muc": "tu_dong", "nguong_vnd": 1_000_000}}},
    ).status_code == 200

    # --- 1) Tắt AI giữa lượt tư vấn -> BUSY=False, tin khách tồn tại, nhân viên xử lý được (17, 18) ---
    async def _luot_bi_tat():
        async def _llm_tat(**_kw):
            await runtime.luu({"enabled": False}, boi="admin")
            return llm.LLMResult(text="Câu trả lời bị chặn", model="mock", stop_reason="stop")

        monkeypatch.setattr(llm, "complete", _llm_tat)
        await xu_ly_tin_vao.handle_inbound(_msg(tk_id, "ref-e-nv", "Shop ơi tư vấn giúp em"))
        row = await db.fetchrow("SELECT id FROM conversations WHERE external_id = 'ref-e-nv'")
        return row["id"], runtime.is_busy(row["id"])

    cid_nv, busy_nv = _sql(app_that, _luot_bi_tat)
    assert busy_nv is False
    assert qt.post(f"/api/conversations/{cid_nv}/takeover").status_code == 200
    r_send = qt.post(f"/api/conversations/{cid_nv}/send", json={"text": "Nhân viên hỗ trợ chị ạ."})
    assert r_send.status_code == 200 and r_send.json()["ok"] is True

    # --- 2) Phòng thử vẫn chạy (kể cả tool `tao_don_hang` mô phỏng) khi AI toàn cục đang TẮT (19) ---
    vong_pt = 0

    async def _llm_phong_thu(**_kw):
        nonlocal vong_pt
        vong_pt += 1
        if vong_pt == 1:
            return llm.LLMResult(
                text="", model="mock",
                tool_calls=[{"id": "pt-1", "name": "tao_don_hang", "input": dict(DON_HOP_LE)}],
                stop_reason="tool_use", cost_usd=0.001,
            )
        return llm.LLMResult(
            text="Dạ em đã ghi nhận đơn thử cho chị rồi ạ.",
            model="mock", stop_reason="stop", cost_usd=0.001,
        )

    monkeypatch.setattr(llm, "complete", _llm_phong_thu)
    r_pt = qt.post("/api/phong-thu/phien")
    assert r_pt.status_code in (200, 201), r_pt.text
    pid = r_pt.json()["id"]
    r_hoi = qt.post(f"/api/phong-thu/phien/{pid}/hoi", json={"cau_hoi": "Chị đặt 2 kem dưỡng"})
    assert r_hoi.status_code == 200, r_hoi.text
    assert r_hoi.json()["cong_cu"][0]["thu_nghiem"] is True

    # --- 3) Bật lại AI: đo số truy vấn CSDL lượt hỏi đáp thường (2) và lượt có tool ghi (5) (21) ---
    assert qt.post("/api/runtime", json={"enabled": True, "mode": "auto"}).status_code == 200

    dem_q: list[str] = []
    fetch_goc = db.fetch

    async def _dem_fetch(sql: str, *args):
        if "cau_hinh_agent" in sql:
            dem_q.append(sql)
        return await fetch_goc(sql, *args)

    monkeypatch.setattr(db, "fetch", _dem_fetch)

    # 3a) Lượt hỏi đáp thông thường (1 vòng LLM, không gọi tool) -> đúng 2 truy vấn cau_hinh_agent
    async def _luot_hoi_dap():
        async def _llm_qa(**_kw):
            return llm.LLMResult(text="Dạ mình cần tư vấn gì ạ?", model="mock", stop_reason="stop")

        monkeypatch.setattr(llm, "complete", _llm_qa)
        # Không hỏi giá/tồn: câu ấy mà chưa tra thì bị nhắc thêm một vòng, không còn là lượt một vòng.
        await xu_ly_tin_vao.handle_inbound(_msg(tk_id, "ref-e-qa", "Shop tư vấn giúp em với"))

    dem_q.clear()
    _sql(app_that, _luot_hoi_dap)
    assert len(dem_q) == 2, f"Kỳ vọng đúng 2 truy vấn cau_hinh_agent (đầu lượt + trước gửi), thực tế: {len(dem_q)}"

    # 3b) Lượt có tool ghi `tao_don_hang` (2 vòng LLM) -> đúng 5 truy vấn cau_hinh_agent
    async def _luot_tao_don():
        vong = 0

        async def _llm_td(**_kw):
            nonlocal vong
            vong += 1
            if vong == 1:
                return llm.LLMResult(
                    text="", model="mock",
                    tool_calls=[{"id": "td-e", "name": "tao_don_hang", "input": dict(DON_HOP_LE)}],
                    stop_reason="tool_use",
                )
            return llm.LLMResult(text="Dạ em đã tạo đơn cho chị rồi ạ.", model="mock", stop_reason="stop")

        monkeypatch.setattr(llm, "complete", _llm_td)
        await xu_ly_tin_vao.handle_inbound(_msg(tk_id, "ref-e-td", "Chốt 2 kem dưỡng"))
        return await db.fetchrow("SELECT count(*) AS n FROM orders")

    dem_q.clear()
    don_row = _sql(app_that, _luot_tao_don)
    assert don_row["n"] == 1
    assert len(dem_q) == 5, (
        f"Kỳ vọng đúng 5 truy vấn cau_hinh_agent (đầu lượt + cửa tool + sát lưu đơn "
        f"+ trước vòng LLM 2 + trước phản hồi), thực tế: {len(dem_q)}"
    )
    # Đảm bảo biến không dùng báo lint sạch (giữ imports rõ ràng)
    assert channels and brain and tools and uy_quyen
