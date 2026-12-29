"""
BA-DH-01.1 — Bộ kiểm thử nghiệm thu Backend tạo đơn hàng thủ công từ hội thoại.

Phủ đủ 35 tiêu chí nghiệm thu chia 5 nhóm (A: RBAC 1–6, B: Phân định AI & nhân viên
7–13, C: Dữ liệu & tồn kho 14–22, D: Chống trùng & nguồn đơn 23–28, E: ERPNext & hồi
quy 29–35) trên CSDL kiểm thử biệt lập (`app_that` / `csdl_kiem_thu`), mock LLM,
ERPNext và GHN. Tuyệt đối không truy cập `marketing_agent`.
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import asyncpg
import pytest

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("GCP_PROJECT_ID", "test")

from tests.integration.ai.test_nghiem_thu_saas import Nguoi, _kenh_webchat, _nhan_vien_moi, _quan_tri_vao, _sql

DIA_CHI_HOP_LE = "12 Lê Lợi, Phường Bến Thành, TP Hồ Chí Minh"

SP_A = {"ma": "BA-SP01", "ten": "Kem dưỡng ẩm Blanica Test", "gia": 250000, "ton_kho": 20}
SP_B = {"ma": "BA-SP02", "ten": "Serum phục hồi Blanica Test", "gia": 350000, "ton_kho": 15}
SP_NGUNG = {
    "ma": "BA-NGUNG",
    "ten": "Sản phẩm ngừng bán Test",
    "gia": 199000,
    "ton_kho": 50,
    "ngung_ban": True,
}


@pytest.fixture(autouse=True)
def _khoi_phuc_runtime():
    from agent import runtime

    goc = dict(runtime.STATE)
    yield
    runtime.STATE.clear()
    runtime.STATE.update(goc)


def _val(app, sql: str, *args):
    from agent import db

    async def _lam():
        r = await db.fetchrow(sql, *args)
        if r is None:
            return None
        return next(iter(r.values()))

    return _sql(app, _lam)


def _cai_danh_muc(monkeypatch, ds_sp: list[dict] | None = None):
    """Giả lập danh mục sản phẩm chính thức + tắt ERP_GHI_DON mặc định."""
    from agent.config import settings
    from agent.commerce import danh_muc

    ds = list(ds_sp if ds_sp is not None else [SP_A, SP_B, SP_NGUNG])

    async def _catalog_gia():
        return {"thuong_hieu": "BLANICA", "san_pham": [dict(x) for x in ds]}

    monkeypatch.setattr(danh_muc, "lay_song", _catalog_gia)
    monkeypatch.setattr(settings, "erp_loai", "tep")
    monkeypatch.setattr(settings, "erp_ghi_don", False)
    return ds


def _seed_ton_kho(app, ton_map: dict[str, int]) -> None:
    from agent import db

    async def _lam():
        for ma, sl in ton_map.items():
            await db.execute(
                "INSERT INTO ton_kho (ma, so_luong) VALUES ($1, $2) "
                "ON CONFLICT (ma) DO UPDATE SET so_luong = EXCLUDED.so_luong",
                ma,
                sl,
            )

    _sql(app, _lam)


def _gan_kenh(app, account_id: str, user_id: str, role: str = "agent") -> None:
    from agent import db

    async def _lam():
        await db.execute(
            "INSERT INTO account_memberships (account_id, user_id, role) "
            "VALUES ($1, $2, $3) ON CONFLICT (account_id, user_id) DO UPDATE SET role = EXCLUDED.role",
            uuid.UUID(account_id),
            uuid.UUID(user_id),
            role,
        )

    _sql(app, _lam)


def _tao_vai_tro_va_nv(
    app,
    qt: Nguoi,
    ten_nv: str,
    quyen: list[str],
    *,
    account_id: str | None = None,
    vai_tro_kenh: str = "agent",
) -> tuple[str, Nguoi]:
    r_vt = qt.post(
        "/api/vai-tro",
        json={"ten": f"VT {ten_nv}", "mo_ta": "test BA-DH-01.1", "quyen": quyen},
    )
    assert r_vt.status_code == 201, r_vt.text
    uid, nv = _nhan_vien_moi(qt, ten_nv, vai_tro=f"VT {ten_nv}")
    if account_id is not None:
        _gan_kenh(app, account_id, uid, vai_tro_kenh)
    return uid, nv


def _seed_hoi_thoai(
    app,
    account_id: str,
    *,
    channel: str = "webchat",
    nen_tang: str | None = None,
    mode: str = "human",
    status: str = "escalated",
    ten_khach: str = "Chị Lan Gốc",
    sdt_khach: str | None = "0900111222",
    thread_type: int = 0,
    la_nhom_contact: bool = False,
    owner_user_id: str | None = None,
) -> dict[str, str]:
    from agent import db

    async def _lam() -> dict[str, str]:
        tk_uuid = uuid.UUID(account_id)
        kh_row = await db.fetchrow(
            "INSERT INTO contacts (display_name, phone, owner_user_id) "
            "VALUES ($1, $2, $3) RETURNING id",
            ten_khach,
            sdt_khach,
            uuid.UUID(owner_user_id) if owner_user_id else None,
        )
        assert kh_row is not None
        kh_id = kh_row["id"]
        ext_uid = (
            f"group:{uuid.uuid4().hex[:8]}"
            if la_nhom_contact
            else f"kh-{uuid.uuid4().hex[:8]}"
        )
        meta = {"loai": "nhom"} if la_nhom_contact else {}
        cp_row = await db.fetchrow(
            "INSERT INTO contact_points (contact_id, channel_account_id, external_user_id, metadata) "
            "VALUES ($1, $2, $3, $4) RETURNING id",
            kh_id,
            tk_uuid,
            ext_uid,
            meta,
        )
        assert cp_row is not None
        cp_id = cp_row["id"]
        conv_row = await db.fetchrow(
            "INSERT INTO conversations "
            "(channel, nen_tang, account_id, contact_id, contact_point_id, "
            " external_id, customer_name, customer_ref, mode, status, thread_type) "
            "VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11) RETURNING id",
            channel,
            nen_tang,
            tk_uuid,
            kh_id,
            cp_id,
            f"ext-{uuid.uuid4().hex[:10]}",
            ten_khach,
            ext_uid,
            mode,
            status,
            thread_type,
        )
        assert conv_row is not None
        return {"cid": str(conv_row["id"]), "contact_id": str(kh_id), "account_id": account_id}

    return _sql(app, _lam)


def _payload(cid: str, **ghi_de) -> dict:
    base = {
        "conversation_id": cid,
        "items": [{"ma": SP_A["ma"], "so_luong": 2}],
        "khach_ten": "Nguyễn Thị Mai",
        "khach_sdt": "0912345678",
        "khach_dia_chi": DIA_CHI_HOP_LE,
        "khach_da_xac_nhan": True,
        "ghi_chu": "Giao giờ hành chính",
    }
    base.update(ghi_de)
    return base


# =====================================================================
#  NHÓM A — RBAC (Tiêu chí 1–6)
# =====================================================================


def test_nhom_a_rbac_quyen_don_tao_va_pham_vi_hoi_thoai(app_that, monkeypatch):
    """TC-01..TC-06: phân quyền don.tao, phạm vi hội thoại, không leo thang quyền."""
    from agent import db
    from agent.security import pham_vi

    _cai_danh_muc(monkeypatch)
    _seed_ton_kho(app_that, {SP_A["ma"]: 20})

    qt = _quan_tri_vao(app_that)

    # Kiểm tra danh mục quyền & vai trò mặc định.
    dm = qt.get("/api/quyen").json()
    nhom_don = next(n for n in dm["nhom_hien_thi"] if n["ma"] == "don_hang")
    ma_trong_nhom = [q["ma"] for q in nhom_don["quyen"]]
    assert "don.tao" in ma_trong_nhom
    assert next(q["nhan"] for q in nhom_don["quyen"] if q["ma"] == "don.tao") == "Tạo đơn hàng"

    vai_tro_ds = qt.get("/api/vai-tro").json()["vai_tro"]
    vt_qt = next(v for v in vai_tro_ds if v["ten"] == "Quản trị")
    vt_nv = next(v for v in vai_tro_ds if v["ten"] == "Nhân viên")
    assert "don.tao" in vt_qt["quyen"]
    assert "don.tao" not in vt_nv["quyen"], "Nhân viên mặc định không tự có don.tao"

    tk_a = _kenh_webchat(qt, "Kênh A", agent_bat=False)
    tk_b = _kenh_webchat(qt, "Kênh B", agent_bat=False)
    ht_a = _seed_hoi_thoai(app_that, tk_a, mode="human", status="escalated")
    ht_b = _seed_hoi_thoai(app_that, tk_b, mode="human", status="escalated")

    # TC-05: Chưa đăng nhập -> 401.
    app_that.cookies.clear()
    r_unauth = app_that.post("/api/orders", json=_payload(ht_a["cid"]))
    assert r_unauth.status_code == 401

    # TC-02: Nhân viên mặc định (không có don.tao) -> 403.
    uid_mac_dinh, nv_mac_dinh = _nhan_vien_moi(qt, "nv_macdinh")
    _gan_kenh(app_that, tk_a, uid_mac_dinh)
    assert nv_mac_dinh.post("/api/orders", json=_payload(ht_a["cid"])).status_code == 403

    # TC-03: Có don.sua + don.doc + hoi_thoai.doc nhưng thiếu don.tao -> 403.
    _, nv_chi_sua = _tao_vai_tro_va_nv(
        app_that, qt, "nv_chisua", ["hoi_thoai.doc", "don.doc", "don.sua"], account_id=tk_a
    )
    assert nv_chi_sua.post("/api/orders", json=_payload(ht_a["cid"])).status_code == 403

    # TC-04a: Có don.tao + hoi_thoai.doc nhưng KHÔNG thuộc kênh B -> 404.
    _, nv_tao = _tao_vai_tro_va_nv(
        app_that, qt, "nv_taodon", ["hoi_thoai.doc", "don.tao"], account_id=tk_a
    )
    assert nv_tao.post("/api/orders", json=_payload(ht_b["cid"])).status_code == 404

    # TC-04b: Có don.tao + thuộc kênh A nhưng KHÔNG có hoi_thoai.doc -> 403.
    _, nv_khong_doc_ht = _tao_vai_tro_va_nv(
        app_that, qt, "nv_kotruycap_ht", ["don.tao"], account_id=tk_a
    )
    assert nv_khong_doc_ht.post("/api/orders", json=_payload(ht_a["cid"])).status_code == 403

    # TC-04c: Khách đã giao nhân viên khác và mức tầm nhìn là `chi_doc` -> 403.
    ht_khach_khac = _seed_hoi_thoai(
        app_that, tk_a, mode="human", status="escalated", owner_user_id=uid_mac_dinh
    )
    _sql(
        app_that,
        lambda: db.execute(
            "INSERT INTO cau_hinh_agent (khoa, gia_tri, sua_boi) VALUES ($1, $2::jsonb, 'sep') "
            "ON CONFLICT (khoa) DO UPDATE SET gia_tri = EXCLUDED.gia_tri",
            pham_vi.KHOA_CAU_HINH,
            "chi_doc",
        ),
    )
    r_tam_nhin = nv_tao.post("/api/orders", json=_payload(ht_khach_khac["cid"]))
    assert r_tam_nhin.status_code == 403
    _sql(
        app_that,
        lambda: db.execute(
            "DELETE FROM cau_hinh_agent WHERE khoa = $1", pham_vi.KHOA_CAU_HINH
        ),
    )

    # TC-01: Có don.tao + hoi_thoai.doc + thuộc kênh A -> tạo đơn thành công (201).
    r_ok = nv_tao.post("/api/orders", json=_payload(ht_a["cid"], khoa_chong_trung="rbac-1"))
    assert r_ok.status_code == 201, r_ok.text
    don = r_ok.json()
    assert don["trang_thai"] == "da_chot"
    assert don["tao_boi"] == "nv_taodon"
    assert don["tong_tien"] == 2 * SP_A["gia"]

    # TC-06: Quyền don.tao KHÔNG tự cấp don.doc hoặc don.sua (duyệt/huỷ/thu tiền/vận đơn).
    oid = don["id"]
    assert nv_tao.get("/api/orders").status_code == 403
    assert nv_tao.get(f"/api/orders/{oid}").status_code == 403
    assert nv_tao.post(f"/api/orders/{oid}/approve").status_code == 403
    assert nv_tao.post(f"/api/orders/{oid}/cancel").status_code == 403
    assert nv_tao.post(f"/api/orders/{oid}/da-thu-tien", json={"so_tien": 100000}).status_code == 403
    assert nv_tao.post(f"/api/orders/{oid}/van-don", json={}).status_code == 403

    assert _val(app_that, "SELECT so_luong FROM ton_kho WHERE ma=$1", SP_A["ma"]) == 18


# =====================================================================
#  NHÓM B — PHÂN ĐỊNH AI VÀ NHÂN VIÊN (Tiêu chí 7–13)
# =====================================================================


def test_nhom_b_phan_dinh_ai_va_tiep_quan_khi_tao_don(app_that, monkeypatch):
    """TC-07..TC-10: AI toàn cục tắt, AI kênh tắt, AI bật đã tiếp quản, AI bật chưa tiếp quản."""
    from agent import db, runtime

    _cai_danh_muc(monkeypatch)
    _seed_ton_kho(app_that, {SP_A["ma"]: 30})
    qt = _quan_tri_vao(app_that)

    tk_bat = _kenh_webchat(qt, "Kênh AI bật", agent_bat=True)
    tk_tat = _kenh_webchat(qt, "Kênh AI tắt", agent_bat=False)
    uid_nv, nv = _tao_vai_tro_va_nv(
        app_that,
        qt,
        "nv_phandinh",
        ["hoi_thoai.doc", "hoi_thoai.nhan", "don.tao"],
        account_id=tk_bat,
    )
    _gan_kenh(app_that, tk_tat, uid_nv)

    # Bật AI toàn cục trong PostgreSQL.
    _sql(app_that, lambda: runtime.luu({"enabled": True, "mode": "auto"}, boi="sep"))

    # TC-10: Hội thoại còn do AI phụ trách (mode='auto', AI toàn cục + kênh đều bật) -> 409 CAN_TIEP_QUAN
    # và KHÔNG âm thầm đổi mode/status/version của hội thoại.
    ht_ai = _seed_hoi_thoai(app_that, tk_bat, mode="auto", status="auto")
    truoc_conv = _sql(
        app_that,
        lambda: db.fetchrow("SELECT mode, status, version FROM conversations WHERE id=$1", uuid.UUID(ht_ai["cid"])),
    )
    r_chan = nv.post("/api/orders", json=_payload(ht_ai["cid"], khoa_chong_trung="b-chan"))
    assert r_chan.status_code == 409, r_chan.text
    assert r_chan.json()["detail"]["ma_loi"] == "CAN_TIEP_QUAN"
    sau_conv = _sql(
        app_that,
        lambda: db.fetchrow("SELECT mode, status, version FROM conversations WHERE id=$1", uuid.UUID(ht_ai["cid"])),
    )
    assert dict(sau_conv) == dict(truoc_conv), "Không được âm thầm đổi trạng thái hội thoại"

    # TC-09: Nhân viên tiếp quản qua API takeover -> tạo đơn thành công dù AI toàn cục + kênh bật.
    r_tk = nv.post(
        f"/api/inbox/conversations/{ht_ai['cid']}/takeover",
        json={"expected_version": int(truoc_conv["version"]), "reason": "Nhân viên tiếp quản lên đơn"},
    )
    assert r_tk.status_code == 200, r_tk.text
    r_ok_tq = nv.post("/api/orders", json=_payload(ht_ai["cid"], khoa_chong_trung="b-tq"))
    assert r_ok_tq.status_code == 201, r_ok_tq.text

    # TC-08: AI của tài khoản kênh tắt -> tạo đơn trực tiếp không cần takeover dư thừa.
    ht_kenh_tat = _seed_hoi_thoai(app_that, tk_tat, mode="auto", status="auto")
    r_ok_kt = nv.post("/api/orders", json=_payload(ht_kenh_tat["cid"], khoa_chong_trung="b-kenhtat"))
    assert r_ok_kt.status_code == 201, r_ok_kt.text

    # TC-07: AI toàn cục tắt -> tạo đơn trực tiếp trên kênh có agent_bat=True không cần takeover.
    _sql(app_that, lambda: runtime.luu({"enabled": False}, boi="sep"))
    ht_global_tat = _seed_hoi_thoai(app_that, tk_bat, mode="auto", status="auto")
    r_ok_gt = nv.post("/api/orders", json=_payload(ht_global_tat["cid"], khoa_chong_trung="b-globaltat"))
    assert r_ok_gt.status_code == 201, r_ok_gt.text


def test_nhom_b_tc11_ai_dang_cho_llm_nhan_vien_tiep_quan_chan_giua_luot(
    csdl_kiem_thu, monkeypatch
):
    """
    TC-11: AI đang chờ LLM, nhân viên tiếp quản hội thoại -> AI không khởi tạo
    công cụ tạo đơn mới, không tạo đề xuất, không ghi bản nháp/phản hồi và không trừ kho.
    """
    from agent import db, runtime
    from agent.channels import registry as channels_reg
    from agent.channels.base import InboundMessage
    from agent.ai_agent import llm, tools
    from agent.migrations.runner import apply_all
    from agent.omnichannel.inbox import xu_ly_tin_vao

    _cai_danh_muc(monkeypatch)

    class _AdapterGia:
        def __init__(self):
            self.gui_log: list[str] = []

        async def can_send_now(self, ref):
            return True

        async def bao_dang_go(self, ref, bat):
            return None

        async def send_text(self, ref, text):
            self.gui_log.append(text)
            return SimpleNamespace(ok=True, external_message_id="ext-1")

        async def bao_chuyen_nguoi(self, ref, ly_do, tom_tat=""):
            return None

    async def _chay():
        async def _codec(conn):
            await conn.set_type_codec(
                "jsonb", encoder=json.dumps, decoder=json.loads, schema="pg_catalog"
            )

        pool = await asyncpg.create_pool(csdl_kiem_thu, min_size=1, max_size=4, init=_codec)
        try:
            async with pool.acquire() as c:
                await c.execute((ROOT / "agent" / "schema.sql").read_text(encoding="utf-8"))
                await apply_all(c)
                tk = await c.fetchval(
                    "INSERT INTO channel_accounts (channel, display_name, status, external_account_id, agent_bat) "
                    "VALUES ('webchat', 'Web TC11', 'active', 'web-tc11', true) RETURNING id"
                )
                await c.execute(
                    "INSERT INTO ton_kho (ma, so_luong) VALUES ($1, 10) "
                    "ON CONFLICT (ma) DO UPDATE SET so_luong = 10",
                    SP_A["ma"],
                )
            monkeypatch.setattr(db, "_pool", pool)
            await runtime.luu({"enabled": True, "mode": "auto"}, boi="test")

            adapter = _AdapterGia()
            monkeypatch.setattr(channels_reg, "get_for_account", AsyncMock(return_value=adapter))

            dang_cho_llm = asyncio.Event()
            da_tiep_quan = asyncio.Event()

            async def _llm_gia(**kw):
                dang_cho_llm.set()
                await da_tiep_quan.wait()
                return llm.LLMResult(
                    text="",
                    tool_calls=[
                        {
                            "id": "call-1",
                            "name": "tao_don_hang",
                            "input": {
                                "khach_da_xac_nhan": True, "tong_da_bao": 10_000_000,
                                "khach_ten": "Chị Lan",
                                "khach_sdt": "0912345678",
                                "khach_dia_chi": DIA_CHI_HOP_LE,
                                "items": [{"ten_san_pham": SP_A["ten"], "so_luong": 2}],
                            },
                        }
                    ],
                    stop_reason="tool_use",
                    cost_usd=0.002,
                    tokens_in=50,
                    tokens_out=20,
                    cache_read=0,
                    latency_ms=10,
                    model="mock",
                )

            monkeypatch.setattr(llm, "complete", _llm_gia)
            monkeypatch.setattr(
                tools,
                "_tao_don_hang",
                AsyncMock(side_effect=AssertionError("AI không được gọi _tao_don_hang sau tiếp quản")),
            )

            msg = InboundMessage(
                channel="webchat",
                account_id=tk,
                conversation_ref="ref-tc11",
                customer_ref="kh-tc11",
                customer_name="Chị Lan",
                text="Em chốt 2 hộp kem dưỡng ẩm nhé",
                dedupe_key=f"tc11-{uuid.uuid4().hex}",
                received_at=datetime.now(timezone.utc),
            )

            luot_task = asyncio.create_task(xu_ly_tin_vao.handle_inbound(msg))
            await asyncio.wait_for(dang_cho_llm.wait(), timeout=5)

            # Nhân viên tiếp quản hội thoại trong PostgreSQL khi AI đang chờ LLM.
            cid_row = await db.fetchrow("SELECT id FROM conversations WHERE external_id = 'ref-tc11'")
            assert cid_row is not None
            cid = cid_row["id"]
            await db.execute(
                "UPDATE conversations SET mode = 'human', status = 'escalated', version = version + 1 "
                "WHERE id = $1",
                cid,
            )
            da_tiep_quan.set()
            await asyncio.wait_for(luot_task, timeout=5)

            async with pool.acquire() as c:
                assert await c.fetchval("SELECT count(*) FROM orders WHERE conversation_id = $1", cid) == 0
                assert await c.fetchval("SELECT count(*) FROM ai_de_xuat WHERE conversation_id = $1", cid) == 0
                assert await c.fetchval("SELECT count(*) FROM messages WHERE conversation_id = $1 AND role = 'agent'", cid) == 0
                assert await c.fetchval("SELECT so_luong FROM ton_kho WHERE ma = $1", SP_A["ma"]) == 10
                assert await c.fetchval("SELECT count(*) FROM events WHERE kind = 'agent.dung_do_tat' AND ref_id = $1", cid) == 1
                assert await c.fetchval("SELECT count(*) FROM events WHERE kind = 'agent.error' AND ref_id = $1", cid) == 0
            assert not adapter.gui_log
        finally:
            await pool.close()

    asyncio.run(_chay())


def test_nhom_b_tc12_tc13_trung_don_ai_va_de_xuat_ai(app_that, monkeypatch):
    """
    TC-12: AI tạo đơn trước khi tiếp quản -> bảo toàn đơn AI, kiểm soát tạo trùng.
    TC-13: Đề xuất AI tao_don tồn tại -> không tự xóa/hủy; sau khi nhân viên tạo
    đơn thay cho đề xuất (hoặc cùng sản phẩm), phê duyệt đề xuất cũ bị chặn 409.
    """
    from agent import runtime
    from agent.ai_agent import tools, uy_quyen
    from agent.erp import nha_may
    from agent.erp.hop_dong import TonKho
    from tests.erp_gia import NguonGia

    _cai_danh_muc(monkeypatch)
    _seed_ton_kho(app_that, {SP_A["ma"]: 20, SP_B["ma"]: 20})

    n_gia = NguonGia(ton={SP_A["ma"]: TonKho(ban_duoc=20), SP_B["ma"]: TonKho(ban_duoc=20)})
    nha_may.dat_lai()
    monkeypatch.setattr(nha_may, "tao_nguon", lambda: n_gia)

    qt = _quan_tri_vao(app_that)
    tk = _kenh_webchat(qt, "Kênh TC12-13", agent_bat=True)
    _, nv = _tao_vai_tro_va_nv(
        app_that,
        qt,
        "nv_tc12",
        ["hoi_thoai.doc", "hoi_thoai.nhan", "don.tao", "don.doc", "don.sua", "ai.duyet"],
        account_id=tk,
    )

    # --- TC-12: AI vừa tạo đơn trước khi nhân viên tiếp quản ---
    ht12 = _seed_hoi_thoai(app_that, tk, mode="auto", status="auto")
    _sql(app_that, lambda: runtime.luu({"enabled": True, "mode": "auto"}, boi="sep"))
    kq_ai = _sql(
        app_that,
        lambda: tools._tao_don_hang(
            {
                "khach_da_xac_nhan": True, "tong_da_bao": 10_000_000,
                "khach_ten": "Chị Lan",
                "khach_sdt": "0912345678",
                "khach_dia_chi": DIA_CHI_HOP_LE,
                "items": [{"ten_san_pham": SP_A["ten"], "so_luong": 2}],
            },
            products=[SP_A, SP_B],
            conversation_id=ht12["cid"],
        ),
    )
    assert kq_ai["tao_duoc"] is True, kq_ai

    # Nhân viên tiếp quản rồi bấm tạo đơn thủ công cùng sản phẩm -> 409 TRUNG_DON_GAN_DAY.
    assert nv.post(
        f"/api/inbox/conversations/{ht12['cid']}/takeover",
        json={"expected_version": 1, "reason": "Tiếp quản kiểm tra đơn"},
    ).status_code == 200
    r_trung = nv.post("/api/orders", json=_payload(ht12["cid"]))
    assert r_trung.status_code == 409, r_trung.text
    dt = r_trung.json()["detail"]
    assert dt["ma_loi"] == "TRUNG_DON_GAN_DAY"
    assert dt["don_trung"]["ma_don"] == kq_ai["ma_don"]
    assert dt["don_trung"]["tao_boi"] == "agent"
    assert _val(app_that, "SELECT count(*) FROM orders WHERE conversation_id=$1", uuid.UUID(ht12["cid"])) == 1

    # --- TC-13: Đề xuất AI (chế độ Gợi ý) đang tồn tại ---
    ht13 = _seed_hoi_thoai(app_that, tk, mode="auto", status="auto")
    _sql(app_that, lambda: runtime.luu({"enabled": True, "mode": "assist"}, boi="sep"))
    kq_dx = _sql(
        app_that,
        lambda: tools._tao_don_hang(
            {
                "khach_da_xac_nhan": True, "tong_da_bao": 10_000_000,
                "khach_ten": "Chị Lan",
                "khach_sdt": "0912345678",
                "khach_dia_chi": DIA_CHI_HOP_LE,
                "items": [{"ten_san_pham": SP_A["ten"], "so_luong": 2}],
            },
            products=[SP_A, SP_B],
            conversation_id=ht13["cid"],
            quyet=uy_quyen.QuyetDinh("tao_don", "goi_y", "tu_dong", "Chế độ Gợi ý"),
        ),
    )
    assert kq_dx.get("da_de_xuat") is True, kq_dx
    dx_id = kq_dx["de_xuat_id"]

    # Nhân viên tiếp quản.
    assert nv.post(
        f"/api/inbox/conversations/{ht13['cid']}/takeover",
        json={"expected_version": 1, "reason": "Tiếp quản xử lý"},
    ).status_code == 200

    # Gửi tạo đơn chưa chỉ định de_xuat_ai_id / xac_nhan_dat_them -> 409 TRUNG_DE_XUAT_AI.
    r_cb = nv.post("/api/orders", json=_payload(ht13["cid"]))
    assert r_cb.status_code == 409, r_cb.text
    assert r_cb.json()["detail"]["ma_loi"] == "TRUNG_DE_XUAT_AI"
    assert r_cb.json()["detail"]["de_xuat_trung"]["id"] == dx_id

    # Đề xuất AI vẫn nguyên trạng thái `cho_duyet` (không bị tự động xóa/hủy).
    assert _val(app_that, "SELECT trang_thai FROM ai_de_xuat WHERE id=$1", uuid.UUID(dx_id)) == "cho_duyet"

    # Nhân viên tạo đơn thủ công thay cho đề xuất AI (truyền `de_xuat_ai_id`).
    r_thay = nv.post(
        "/api/orders",
        json=_payload(ht13["cid"], de_xuat_ai_id=dx_id, khoa_chong_trung="tc13-thay"),
    )
    assert r_thay.status_code == 201, r_thay.text
    assert _val(app_that, "SELECT trang_thai FROM ai_de_xuat WHERE id=$1", uuid.UUID(dx_id)) == "cho_duyet"

    ton_truoc_duyet = _val(app_that, "SELECT so_luong FROM ton_kho WHERE ma=$1", SP_A["ma"])
    # Phê duyệt đề xuất AI cũ -> PHẢI bị chặn 409, không tạo đơn thứ hai, không trừ kho lần hai.
    r_duyet = nv.post(f"/api/ai-de-xuat/{dx_id}/duyet")
    assert r_duyet.status_code == 409, r_duyet.text
    assert _val(app_that, "SELECT count(*) FROM orders WHERE conversation_id=$1", uuid.UUID(ht13["cid"])) == 1
    assert _val(app_that, "SELECT so_luong FROM ton_kho WHERE ma=$1", SP_A["ma"]) == ton_truoc_duyet

    nha_may.dat_lai()


# =====================================================================
#  NHÓM C — DỮ LIỆU, GIÁ VÀ TỒN KHO (Tiêu chí 14–22)
# =====================================================================


def test_nhom_c_du_lieu_gia_ton_kho_va_nguoi_nhan(app_that, monkeypatch):
    """TC-14..TC-19 & TC-22: 1 SP, nhiều SP, gộp SKU, SKU lỗi, SL lỗi, tồn kho, chống giả giá, đổi giá, không đè Customer 360."""
    from agent import db

    _cai_danh_muc(monkeypatch)
    _seed_ton_kho(app_that, {SP_A["ma"]: 10, SP_B["ma"]: 5})

    qt = _quan_tri_vao(app_that)
    tk = _kenh_webchat(qt, "Kênh Nhóm C", agent_bat=False)
    ht = _seed_hoi_thoai(
        app_that,
        tk,
        ten_khach="Khách C360 Gốc",
        sdt_khach="0988777666",
    )

    # TC-15: SKU không tồn tại và SKU ngừng bán -> 422.
    assert qt.post("/api/orders", json=_payload(ht["cid"], items=[{"ma": "SKU-LA", "so_luong": 1}])).status_code == 422
    assert qt.post("/api/orders", json=_payload(ht["cid"], items=[{"ma": SP_NGUNG["ma"], "so_luong": 1}])).status_code == 422

    # TC-16: Số lượng không hợp lệ & chưa xác nhận khách & thông tin giao hàng thiếu -> 422.
    for bad_sl in (0, -2, 1000, True, "2"):
        r = qt.post("/api/orders", json=_payload(ht["cid"], items=[{"ma": SP_A["ma"], "so_luong": bad_sl}]))
        assert r.status_code == 422, (bad_sl, r.text)
    assert qt.post("/api/orders", json=_payload(ht["cid"], khach_da_xac_nhan=False)).status_code == 422
    assert qt.post("/api/orders", json=_payload(ht["cid"], khach_sdt="12345")).status_code == 422
    assert qt.post("/api/orders", json=_payload(ht["cid"], khach_dia_chi="Quận 1")).status_code == 422

    # TC-17: Tồn kho không đủ -> 409, không tạo đơn, không trừ kho.
    r_thieu = qt.post("/api/orders", json=_payload(ht["cid"], items=[{"ma": SP_B["ma"], "so_luong": 6}]))
    assert r_thieu.status_code == 409, r_thieu.text
    assert r_thieu.json()["detail"]["ma_loi"] == "KHONG_DU_TON_KHO"
    assert _val(app_that, "SELECT so_luong FROM ton_kho WHERE ma=$1", SP_B["ma"]) == 5

    # TC-19: Giá thay đổi so với giá nhân viên đã xác nhận -> 409 GIA_THAY_DOI kèm giá hiện hành.
    r_gia = qt.post(
        "/api/orders",
        json=_payload(
            ht["cid"],
            items=[{"ma": SP_A["ma"], "so_luong": 2, "don_gia_xac_nhan": 200000}],
            tong_tien_xac_nhan=400000,
        ),
    )
    assert r_gia.status_code == 409, r_gia.text
    dt_gia = r_gia.json()["detail"]
    assert dt_gia["ma_loi"] == "GIA_THAY_DOI"
    assert dt_gia["tong_tien_hien_hanh"] == 500000
    assert dt_gia["items_hien_hanh"][0]["don_gia_hien_hanh"] == SP_A["gia"]

    # TC-18: Giá/tổng tiền giả mạo do client gửi -> bị bỏ qua hoàn toàn, Backend tự tính từ danh mục.
    r_gia_mao = qt.post(
        "/api/orders",
        json=_payload(
            ht["cid"],
            items=[{"ma": SP_A["ma"], "so_luong": 1, "don_gia": 1, "thanh_tien": 1}],
            tong_tien=1,
            khoa_chong_trung="tc18-giam",
        ),
    )
    assert r_gia_mao.status_code == 201, r_gia_mao.text
    assert r_gia_mao.json()["tong_tien"] == SP_A["gia"]
    assert r_gia_mao.json()["items"][0]["don_gia"] == SP_A["gia"]

    # TC-14: Nhiều sản phẩm + gộp nhất quán các dòng trùng SKU.
    r_nhieu = qt.post(
        "/api/orders",
        json=_payload(
            ht["cid"],
            items=[
                {"ma": SP_A["ma"], "so_luong": 1, "don_gia_xac_nhan": SP_A["gia"]},
                {"ma": SP_B["ma"], "so_luong": 2, "don_gia_xac_nhan": SP_B["gia"]},
                {"ma": SP_A["ma"], "so_luong": 2},
            ],
            tong_tien_xac_nhan=3 * SP_A["gia"] + 2 * SP_B["gia"],
            khach_ten="Người Nhận Khác Hẳn",
            khach_sdt="0911222333",
            khoa_chong_trung="tc14-nhieu",
        ),
    )
    assert r_nhieu.status_code == 201, r_nhieu.text
    don_nhieu = r_nhieu.json()
    assert len(don_nhieu["items"]) == 2
    assert don_nhieu["items"][0]["ma"] == SP_A["ma"] and don_nhieu["items"][0]["so_luong"] == 3
    assert don_nhieu["items"][1]["ma"] == SP_B["ma"] and don_nhieu["items"][1]["so_luong"] == 2
    assert don_nhieu["tong_tien"] == 3 * SP_A["gia"] + 2 * SP_B["gia"]

    # TC-22: Thông tin người nhận khác hồ sơ khách hàng KHÔNG ghi đè Customer 360.
    kh_sau = _sql(
        app_that,
        lambda: db.fetchrow(
            "SELECT display_name, phone FROM contacts WHERE id=$1", uuid.UUID(ht["contact_id"])
        ),
    )
    assert kh_sau["display_name"] == "Khách C360 Gốc"
    assert kh_sau["phone"] == "0988777666"

    # Hồ sơ khách hàng thiếu SĐT vẫn cho cung cấp thông tin người nhận trong request tạo đơn.
    ht_thieu_kh = _seed_hoi_thoai(app_that, tk, ten_khach="Khách Chưa Có SĐT", sdt_khach=None)
    r_ok_thieu = qt.post("/api/orders", json=_payload(ht_thieu_kh["cid"], khoa_chong_trung="tc22-thieu"))
    assert r_ok_thieu.status_code == 201, r_ok_thieu.text
    assert _val(app_that, "SELECT phone FROM contacts WHERE id=$1", uuid.UUID(ht_thieu_kh["contact_id"])) is None


def test_nhom_c_tc20_tc21_dong_thoi_ton_kho_va_rollback_transaction(app_that, monkeypatch):
    """
    TC-20: Hai request đồng thời cạnh tranh cùng tồn kho -> không gây bán âm.
    TC-21: Transaction thất bại giữa chừng -> rollback sạch, không sót đơn/lệch kho.
    """
    from agent.commerce import kho, thao_tac_don

    _cai_danh_muc(monkeypatch)
    _seed_ton_kho(app_that, {SP_A["ma"]: 3})
    qt = _quan_tri_vao(app_that)
    tk = _kenh_webchat(qt, "Kênh TC20-21", agent_bat=False)
    ht1 = _seed_hoi_thoai(app_that, tk)
    ht2 = _seed_hoi_thoai(app_that, tk)

    # TC-20: Kho còn 3, 2 request đồng thời mỗi cái mua 2 -> đúng 1 thành công, 1 bị 409, tồn còn 1.
    async def _chay_song_song():
        async def _goi(cid_str: str, k: str):
            try:
                return ("ok", await thao_tac_don.tao_don_thu_cong(
                    conversation_id=uuid.UUID(cid_str),
                    items=[{"ma": SP_A["ma"], "so_luong": 2}],
                    khach_ten="Khách Song Song",
                    khach_sdt="0912345678",
                    khach_dia_chi=DIA_CHI_HOP_LE,
                    khach_da_xac_nhan=True,
                    actor="sep",
                    khoa_chong_trung=k,
                ))
            except thao_tac_don.LoiThaoTacDon as exc:
                return ("loi", exc.ma, exc.ma_loi)

        return await asyncio.gather(_goi(ht1["cid"], "race-1"), _goi(ht2["cid"], "race-2"))

    kqs = _sql(app_that, _chay_song_song)
    assert sum(1 for x in kqs if x[0] == "ok") == 1, kqs
    assert sum(1 for x in kqs if x[0] == "loi" and x[1] == 409 and x[2] == "KHONG_DU_TON_KHO") == 1, kqs
    assert _val(app_that, "SELECT so_luong FROM ton_kho WHERE ma=$1", SP_A["ma"]) == 1
    assert _val(app_that, "SELECT count(*) FROM orders") == 1

    # TC-21: Giả lập lỗi giữa chừng sau khi giữ hàng -> toàn bộ transaction rollback.
    ht3 = _seed_hoi_thoai(app_that, tk)
    giu_goc = kho.giu_hang

    async def _giu_roi_no(items, ma_don, *, conn=None):
        ok, ly_do = await giu_goc(items, ma_don, conn=conn)
        assert ok
        raise RuntimeError("Mô phỏng lỗi SQL giữa transaction")

    monkeypatch.setattr(kho, "giu_hang", _giu_roi_no)
    r_fail = qt.post(
        "/api/orders",
        json=_payload(ht3["cid"], items=[{"ma": SP_A["ma"], "so_luong": 1}], khoa_chong_trung="tx-fail"),
    )
    assert r_fail.status_code == 500
    assert _val(app_that, "SELECT so_luong FROM ton_kho WHERE ma=$1", SP_A["ma"]) == 1
    assert _val(app_that, "SELECT count(*) FROM orders WHERE conversation_id=$1", uuid.UUID(ht3["cid"])) == 0
    assert _val(app_that, "SELECT count(*) FROM kho_bien_dong WHERE ma=$1", SP_A["ma"]) == 1


# =====================================================================
#  NHÓM D — CHỐNG TRÙNG, NGUỒN ĐƠN VÀ NHẬT KÝ (Tiêu chí 23–28)
# =====================================================================


def test_nhom_d_chong_trung_idempotency_va_mua_moi_hop_le(app_that, monkeypatch):
    """TC-23..TC-25: retry idempotency, đồng thời cùng idempotency key, mua mới hợp lệ."""
    from agent import db
    from agent.commerce import thao_tac_don

    _cai_danh_muc(monkeypatch)
    _seed_ton_kho(app_that, {SP_A["ma"]: 10})
    qt = _quan_tri_vao(app_that)
    tk = _kenh_webchat(qt, "Kênh TC23-25", agent_bat=False)
    ht = _seed_hoi_thoai(app_that, tk)

    # TC-23: Gửi lại cùng Idempotency-Key (header) -> lần 1: 201, lần 2: 200 replay, không trừ kho lần hai.
    body1 = _payload(ht["cid"], items=[{"ma": SP_A["ma"], "so_luong": 2}])
    r1 = qt.post("/api/orders", json=body1, headers={"Idempotency-Key": "idem-header-1"})
    assert r1.status_code == 201, r1.text
    assert r1.json()["idempotent_replay"] is False

    r2 = qt.post("/api/orders", json=body1, headers={"Idempotency-Key": "idem-header-1"})
    assert r2.status_code == 200, r2.text
    assert r2.json()["idempotent_replay"] is True
    assert r2.json()["id"] == r1.json()["id"]
    assert r2.json()["ma_don"] == r1.json()["ma_don"]
    assert _val(app_that, "SELECT so_luong FROM ton_kho WHERE ma=$1", SP_A["ma"]) == 8

    # Tái sử dụng cùng Idempotency-Key với payload khác -> 409 IDEMPOTENCY_XUNG_DOT.
    r_xung = qt.post(
        "/api/orders",
        json=_payload(ht["cid"], items=[{"ma": SP_A["ma"], "so_luong": 3}]),
        headers={"Idempotency-Key": "idem-header-1"},
    )
    assert r_xung.status_code == 409
    assert r_xung.json()["detail"]["ma_loi"] == "IDEMPOTENCY_XUNG_DOT"

    # TC-24: 4 request đồng thời cùng khóa idempotency -> đúng 1 đơn, trừ kho đúng 1 lần.
    ht_par = _seed_hoi_thoai(app_that, tk)

    async def _goi_song_song_idem():
        return await asyncio.gather(*(
            thao_tac_don.tao_don_thu_cong(
                conversation_id=uuid.UUID(ht_par["cid"]),
                items=[{"ma": SP_A["ma"], "so_luong": 2}],
                khach_ten="Khách Retry",
                khach_sdt="0912345678",
                khach_dia_chi=DIA_CHI_HOP_LE,
                khach_da_xac_nhan=True,
                actor="sep",
                khoa_chong_trung="idem-dong-thoi",
            )
            for _ in range(4)
        ))

    kq_par = _sql(app_that, _goi_song_song_idem)
    order_ids = {str(x["order_id"]) for x in kq_par}
    assert len(order_ids) == 1
    assert sum(1 for x in kq_par if not x["idempotent_replay"]) == 1
    assert sum(1 for x in kq_par if x["idempotent_replay"]) == 3
    assert _val(app_that, "SELECT so_luong FROM ton_kho WHERE ma=$1", SP_A["ma"]) == 6

    # TC-25: Mua mới hợp lệ (cùng sản phẩm & số lượng) không bị chặn vĩnh viễn:
    # (a) Bật xac_nhan_dat_them=True với khóa mới trong cùng cửa sổ 10 phút -> tạo đơn 2.
    r_mua_them = qt.post(
        "/api/orders",
        json=_payload(
            ht["cid"],
            items=[{"ma": SP_A["ma"], "so_luong": 2}],
            khoa_chong_trung="mua-them-1",
            xac_nhan_dat_them=True,
        ),
    )
    assert r_mua_them.status_code == 201, r_mua_them.text
    assert r_mua_them.json()["id"] != r1.json()["id"]

    # (b) Đẩy thời gian đơn trước ra ngoài cửa sổ 600s -> đặt lại bình thường không cần cờ.
    _sql(
        app_that,
        lambda: db.execute(
            "UPDATE orders SET created_at = now() - interval '20 minutes' WHERE conversation_id = $1",
            uuid.UUID(ht["cid"]),
        ),
    )
    r_mua_lai = qt.post(
        "/api/orders",
        json=_payload(ht["cid"], items=[{"ma": SP_A["ma"], "so_luong": 2}], khoa_chong_trung="mua-lai-2"),
    )
    assert r_mua_lai.status_code == 201, r_mua_lai.text
    assert _val(app_that, "SELECT count(*) FROM orders WHERE conversation_id=$1", uuid.UUID(ht["cid"])) == 3
    assert _val(app_that, "SELECT so_luong FROM ton_kho WHERE ma=$1", SP_A["ma"]) == 2


def test_nhom_d_nguon_don_tu_choi_nhom_phong_thu_va_nhat_ky(app_that, monkeypatch):
    """TC-26..TC-28: nguồn đơn từ hội thoại, chặn nhóm/Phòng thử/ID lạ, ghi nhận nhân viên & nhật ký."""
    from agent.commerce import kho
    from agent.audit import nhat_ky_kiem_toan

    _cai_danh_muc(monkeypatch)
    _seed_ton_kho(app_that, {SP_A["ma"]: 30})
    qt = _quan_tri_vao(app_that)

    # TC-26: Nguồn đơn lấy từ conversations.channel, bỏ qua channel="manual"/"staff" do client gửi.
    for kenh in ("webchat", "zalo_personal", "facebook"):
        tk_k = _val(
            app_that,
            "INSERT INTO channel_accounts (channel, display_name, status, external_account_id, agent_bat) "
            "VALUES ($1, $2, 'active', $3, false) RETURNING id",
            kenh,
            f"Kênh {kenh}",
            f"ext-{kenh}-{uuid.uuid4().hex[:6]}",
        )
        ht_k = _seed_hoi_thoai(app_that, str(tk_k), channel=kenh, nen_tang=kenh)
        r = qt.post(
            "/api/orders",
            json={
                **_payload(ht_k["cid"], khoa_chong_trung=f"src-{kenh}"),
                "channel": "manual",
                "tao_boi": "agent",
                "customer_id": str(uuid.uuid4()),
            },
        )
        assert r.status_code == 201, r.text
        assert r.json()["channel"] == kenh
        assert r.json()["tao_boi"] == "sep"

    # TC-27: Từ chối hội thoại nhóm (thread_type=1 và contact group:), Phòng thử và ID không tồn tại.
    tk_thuong = _kenh_webchat(qt, "Kênh Thường", agent_bat=False)
    ht_nhom_tt = _seed_hoi_thoai(app_that, tk_thuong, thread_type=1)
    r_n1 = qt.post("/api/orders", json=_payload(ht_nhom_tt["cid"]))
    assert r_n1.status_code == 422 and r_n1.json()["detail"]["ma_loi"] == "HOI_THOAI_NHOM"

    ht_nhom_ct = _seed_hoi_thoai(app_that, tk_thuong, la_nhom_contact=True)
    r_n2 = qt.post("/api/orders", json=_payload(ht_nhom_ct["cid"]))
    assert r_n2.status_code == 422 and r_n2.json()["detail"]["ma_loi"] == "HOI_THOAI_NHOM"

    tk_pt = _val(
        app_that,
        "INSERT INTO channel_accounts (channel, display_name, status, external_account_id, agent_bat) "
        "VALUES ('phong_thu', 'Phòng thử', 'active', 'phong-thu', false) RETURNING id",
    )
    ht_pt = _seed_hoi_thoai(app_that, str(tk_pt), channel="phong_thu", nen_tang="phong_thu")
    r_pt = qt.post("/api/orders", json=_payload(ht_pt["cid"]))
    assert r_pt.status_code == 422 and r_pt.json()["detail"]["ma_loi"] == "HOI_THOAI_PHONG_THU"

    assert qt.post("/api/orders", json=_payload(str(uuid.uuid4()))).status_code == 404
    assert qt.post("/api/orders", json={**_payload(ht_nhom_tt["cid"]), "conversation_id": "khong-phai-uuid"}).status_code == 422

    # TC-28: Ghi nhận chính xác nhân viên thực hiện trong orders, events, nhật ký kiểm toán và sổ biến động kho.
    _, nv_ghi = _tao_vai_tro_va_nv(
        app_that, qt, "nv_ghinhan", ["hoi_thoai.doc", "don.tao"], account_id=tk_thuong
    )
    ht_nv = _seed_hoi_thoai(app_that, tk_thuong)
    r_nv = nv_ghi.post("/api/orders", json=_payload(ht_nv["cid"], khoa_chong_trung="tc28-nv"))
    assert r_nv.status_code == 201, r_nv.text
    don_nv = r_nv.json()
    assert don_nv["tao_boi"] == "nv_ghinhan"

    nk = _sql(
        app_that,
        lambda: nhat_ky_kiem_toan.tim(
            hoi_thoai_id=uuid.UUID(ht_nv["cid"]), kind="order.created", limit=10
        ),
    )
    assert len(nk["items"]) == 1
    ev = nk["items"][0]
    assert ev["tac_nhan"]["loai"] == "nhan_vien"
    assert ev["tac_nhan"]["id"] is not None
    assert ev["chi_tiet"]["nguon_thuc_thi"] == "thu_cong"
    assert ev["chi_tiet"]["contact_id"] == ht_nv["contact_id"]
    loai_lk = {lk["loai"]: lk["id"] for lk in ev["lien_ket"]}
    assert loai_lk.get("don_hang") == don_nv["id"]
    assert loai_lk.get("hoi_thoai") == ht_nv["cid"]

    bd = _sql(app_that, lambda: kho.so_bien_dong_bang(q=don_nv["ma_don"]))
    assert len(bd["items"]) == 1
    assert bd["items"][0]["nguoi_khoi_tao"] == "nv_ghinhan"
    assert bd["items"][0]["nguon_thuc_thi"] == "thu_cong"


# =====================================================================
#  NHÓM E — ERPNEXT VÀ HỒI QUY (Tiêu chí 29–35)
# =====================================================================


def test_nhom_e_erpnext_khong_ghn_khong_outbox_hien_thi_va_huy_hoan_kho(
    app_that, monkeypatch
):
    """TC-29..TC-35: ERPNext thành công / cho_lai + retry không trùng / tu_choi hoàn kho, không GHN/Outbox, hiển thị API & lịch sử khách, huỷ hoàn kho."""
    from agent.config import settings
    from agent.erp import day_don, nha_may
    from agent.erp.hop_dong import KetQuaDon, LoiERP, NguonGhiERP, TuChoiERP
    from agent.shipping import service as shipping_service

    _cai_danh_muc(monkeypatch)
    _seed_ton_kho(app_that, {SP_A["ma"]: 20})

    cam_ghn = AsyncMock(side_effect=AssertionError("Không được tự tạo vận đơn GHN khi tạo đơn"))
    monkeypatch.setattr(shipping_service, "tao_van_don_cho_don", cam_ghn)

    qt = _quan_tri_vao(app_that)
    tk = _kenh_webchat(qt, "Kênh Nhóm E", agent_bat=False)
    ht = _seed_hoi_thoai(app_that, tk)

    class _ErpMock(NguonGhiERP):
        ten = "erpnext"

        def __init__(self, mode: str):
            self.mode = mode
            self.don_da_tao: dict[str, str] = {}
            self.so_lan_tao = 0

        async def danh_sach_san_pham(self, chi_ban_duoc: bool = True):
            return []

        async def gia(self, ma: str):
            return None

        async def ton_kho(self, ma: str):
            return None

        async def suc_khoe(self) -> bool:
            return True

        async def tim_don(self, ma_don: str) -> str | None:
            return self.don_da_tao.get(ma_don)

        async def bao_dam_khach(self, ten: str, sdt: str, dia_chi: str) -> str:
            return "CUST-001"

        async def tao_don(self, ma_don: str, khach_id: str, items, ghi_chu: str = "") -> KetQuaDon:
            self.so_lan_tao += 1
            if self.mode == "ok":
                erp_id = f"SO-{self.so_lan_tao:04d}"
                self.don_da_tao[ma_don] = erp_id
                return KetQuaDon(thanh_cong=True, erp_ma_don=erp_id)
            if self.mode == "timeout_sau_khi_ghi":
                self.don_da_tao[ma_don] = "SO-RETRY-001"
                raise LoiERP("timeout mạng")
            raise TuChoiERP("Khách hàng bị khoá công nợ bên ERP")

    # TC-29: ERPNext bật và đồng bộ thành công.
    erp_ok = _ErpMock("ok")
    monkeypatch.setattr(settings, "erp_ghi_don", True)
    monkeypatch.setattr(nha_may, "tao_nguon", lambda: erp_ok)

    dem_msg_truoc = _val(app_that, "SELECT count(*) FROM messages")
    dem_outbox_truoc = _val(app_that, "SELECT count(*) FROM outbox_jobs")

    r_erp = qt.post("/api/orders", json=_payload(ht["cid"], khoa_chong_trung="erp-ok"))
    assert r_erp.status_code == 201, r_erp.text
    don_ok = r_erp.json()
    assert don_ok["trang_thai"] == "da_chot"
    assert don_ok["erp"] == "xong"
    assert don_ok["erp_ma_don"] == "SO-0001"
    assert don_ok["ma_van_don"] is None

    # TC-31: Không tạo vận đơn GHN và không gửi tin nhắn ngoài phạm vi.
    cam_ghn.assert_not_awaited()
    assert _val(app_that, "SELECT count(*) FROM shipping_waybill_requests") == 0
    assert _val(app_that, "SELECT count(*) FROM messages") == dem_msg_truoc
    assert _val(app_that, "SELECT count(*) FROM outbox_jobs") == dem_outbox_truoc

    # TC-32: Hiển thị đúng qua GET /api/orders, GET /api/orders/bang, GET /api/orders/{id}.
    ds_all = qt.get("/api/orders").json()
    assert any(o["id"] == don_ok["id"] and o["tao_boi"] == "sep" for o in ds_all)
    bang = qt.get(f"/api/orders/bang?q={don_ok['ma_don']}").json()
    assert len(bang["items"]) == 1 and bang["items"][0]["id"] == don_ok["id"]
    ct = qt.get(f"/api/orders/{don_ok['id']}").json()
    assert ct["ma_don"] == don_ok["ma_don"] and ct["tao_boi"] == "sep"

    # TC-33: Liên kết đúng với lịch sử đơn của hội thoại và khách hàng (Customer 360).
    ds_ht = qt.get(f"/api/orders?conversation_id={ht['cid']}").json()
    assert any(o["id"] == don_ok["id"] for o in ds_ht)
    kh_detail = qt.get(f"/api/contacts/{ht['contact_id']}").json()
    assert any(o["id"] == don_ok["id"] and o["ma_don"] == don_ok["ma_don"] for o in kh_detail["orders"])

    # TC-30a: Lỗi tạm thời ERPNext -> cho_dong_bo, giữ kho; retry không tạo đơn ERP trùng.
    erp_retry = _ErpMock("timeout_sau_khi_ghi")
    monkeypatch.setattr(nha_may, "tao_nguon", lambda: erp_retry)
    ht2 = _seed_hoi_thoai(app_that, tk)
    r_cho = qt.post("/api/orders", json=_payload(ht2["cid"], khoa_chong_trung="erp-retry"))
    assert r_cho.status_code == 201, r_cho.text
    don_cho = r_cho.json()
    assert don_cho["trang_thai"] == "cho_dong_bo"
    assert don_cho["erp"] == "cho_lai"
    assert erp_retry.so_lan_tao == 1

    # Chạy retry qua đúng `day_don.day_don` -> lưới 1 `tim_don` tìm thấy SO-RETRY-001, không gọi `tao_don` lần 2.
    kq_retry = _sql(
        app_that,
        lambda: day_don.day_don(
            ma_don=don_cho["ma_don"],
            khach_ten=don_cho["khach_ten"],
            khach_sdt=don_cho["khach_sdt"],
            khach_dia_chi=don_cho["khach_dia_chi"],
            items=don_cho["items"],
            ghi_chu=don_cho["ghi_chu"] or "",
        ),
    )
    assert kq_retry.ket_cuc == "xong" and kq_retry.erp_ma_don == "SO-RETRY-001"
    assert erp_retry.so_lan_tao == 1, "Retry không được tạo đơn trùng bên ERP"

    # TC-30b: ERPNext từ chối -> 422 ERP_TU_CHOI, đơn da_huy và tự hoàn tồn kho.
    ton_truoc_tc = _val(app_that, "SELECT so_luong FROM ton_kho WHERE ma=$1", SP_A["ma"])
    erp_tc = _ErpMock("tu_choi")
    monkeypatch.setattr(nha_may, "tao_nguon", lambda: erp_tc)
    ht3 = _seed_hoi_thoai(app_that, tk)
    r_tc = qt.post("/api/orders", json=_payload(ht3["cid"], khoa_chong_trung="erp-tuchoi"))
    assert r_tc.status_code == 422, r_tc.text
    assert r_tc.json()["detail"]["ma_loi"] == "ERP_TU_CHOI"
    assert r_tc.json()["detail"]["trang_thai"] == "da_huy"
    assert _val(app_that, "SELECT so_luong FROM ton_kho WHERE ma=$1", SP_A["ma"]) == ton_truoc_tc

    # TC-35: Quy trình huỷ đơn & hoàn kho hiện tại hoạt động trên đơn thủ công.
    ton_truoc_huy = _val(app_that, "SELECT so_luong FROM ton_kho WHERE ma=$1", SP_A["ma"])
    r_huy = qt.post(f"/api/orders/{don_ok['id']}/cancel")
    assert r_huy.status_code == 200, r_huy.text
    assert r_huy.json()["ok"] is True
    assert r_huy.json()["da_tra_kho"] == 1
    assert _val(app_that, "SELECT so_luong FROM ton_kho WHERE ma=$1", SP_A["ma"]) == ton_truoc_huy + 2
    assert _val(app_that, "SELECT trang_thai FROM orders WHERE id=$1", uuid.UUID(don_ok["id"])) == "da_huy"
