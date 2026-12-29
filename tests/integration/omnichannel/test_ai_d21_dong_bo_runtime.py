"""
AI-Đ2.1 — Kiểm thử nghiệm thu đồng bộ trạng thái runtime AI giữa các tiến trình.

Phủ đủ 12 trường hợp nghiệm thu của AI-Đ2.1:
  1. Một tiến trình: bật/tắt AI vẫn hoạt động như trước.
  2. Hai tiến trình — Tắt AI: A và B là hai tiến trình Python độc lập (khác PID)
     cùng nối CSDL kiểm thử; A tắt AI -> B không restart, chặn lượt AI mới
     (cả `agent_duoc_tra_loi` lẫn `handle_inbound`).
  3. Hai tiến trình — Bật AI: A bật lại AI -> B không restart, nhận biết ngay.
  4. Hai tiến trình — Đổi chế độ: A chuyển `assist` <-> `auto` -> B dùng chế độ mới
     ở cả `uy_quyen.che_do_hieu_luc` lẫn `handle_inbound`.
  5. Bảo toàn cấu hình: bật/tắt AI không ghi đè `mode`, các trường runtime khác
     và quyền `ai_uy_quyen`.
  6. Cập nhật từ nhiều tiến trình: A và B có RAM lệch nhau cập nhật các trường khác
     nhau -> không làm mất thay đổi trong PostgreSQL và giá trị trả về hợp nhất cả hai;
     đồng thời `dat_lai_mac_dinh` ở A cũng đưa B về mặc định.
  7. Lỗi đọc cấu hình: hỏng-đóng (không dùng `enabled=True` cũ trong RAM để mở
     lượt AI mới), tin khách vẫn được lưu và chuyển nhân viên; `che_do_hieu_luc`
     rơi về `goi_y`; `tu_dong` bỏ qua gửi mẫu tự động.
  8. AI toàn cục tắt + tài khoản kênh bật AI -> vẫn bị chặn.
  9. AI toàn cục bật + tài khoản kênh tắt HOẶC hội thoại do nhân viên tiếp quản
     -> giữ nguyên giới hạn hiện có.
 10. Phòng thử: hoạt động độc lập khi AI xử lý hội thoại đang tắt.
 11. Nhân viên: vẫn tiếp nhận, nhận xử lý và gửi trả lời khi AI tắt.
 12. Hồi quy: ủy quyền tạo/hủy đơn + Gợi ý/Tự động + các API Dashboard phản ánh
     trạng thái đã lưu từ tiến trình khác + đo số truy vấn CSDL phát sinh thêm.

Tuyệt đối không truy cập `marketing_agent`, không gọi LLM / ERPNext / GHN thật.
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


# ---------------------------------------------------------------------------
#  Bộ điều khiển tiến trình Python độc lập thật (JSON-lines qua stdin/stdout)
# ---------------------------------------------------------------------------

_MA_TIEN_TRINH_CON = textwrap.dedent(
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
    from agent.channels.base import InboundMessage
    from agent.ai_agent import agent_bat, uy_quyen
    from agent.omnichannel.inbox import xu_ly_tin_vao


    async def main():
        async def _codec(conn):
            await conn.set_type_codec(
                "jsonb", encoder=json.dumps, decoder=json.loads, schema="pg_catalog"
            )

        db._pool = await asyncpg.create_pool(
            os.environ["TEST_DB_URL"], min_size=1, max_size=3, init=_codec
        )
        await runtime.nap()

        print(json.dumps({
            "ready": True,
            "pid": os.getpid(),
            "state": dict(runtime.STATE),
        }), flush=True)

        loop = asyncio.get_running_loop()
        while True:
            dong = await loop.run_in_executor(None, sys.stdin.readline)
            if not dong:
                break
            req = json.loads(dong)
            cmd = req["cmd"]
            try:
                if cmd == "state_ram":
                    res = {"ok": True, "pid": os.getpid(), "state": dict(runtime.STATE)}
                elif cmd == "luu":
                    st = await runtime.luu(req["fields"], boi=req.get("boi", "admin"))
                    res = {"ok": True, "pid": os.getpid(), "state": st}
                elif cmd == "dat_lai_mac_dinh":
                    st = await runtime.dat_lai_mac_dinh(boi=req.get("boi", "admin"))
                    res = {"ok": True, "pid": os.getpid(), "state": st}
                elif cmd == "agent_duoc_tra_loi":
                    tk = uuid.UUID(req["account_id"]) if req.get("account_id") else None
                    conv = req.get("conv")
                    if conv and conv.get("id"):
                        conv = {**conv, "id": uuid.UUID(conv["id"])}
                    kq = await agent_bat.agent_duoc_tra_loi(tk, conv)
                    res = {
                        "ok": True,
                        "pid": os.getpid(),
                        "duoc": kq.duoc,
                        "ly_do": kq.ly_do,
                        "enabled": runtime.enabled(),
                        "mode": runtime.mode(),
                    }
                elif cmd == "che_do_hieu_luc":
                    cid = uuid.UUID(req["conversation_id"]) if req.get("conversation_id") else None
                    che_do, ly_do = await uy_quyen.che_do_hieu_luc(cid)
                    res = {
                        "ok": True,
                        "pid": os.getpid(),
                        "che_do": che_do,
                        "ly_do": ly_do,
                        "mode": runtime.mode(),
                    }
                elif cmd == "handle_inbound_gia_llm":
                    goi_llm = []

                    from agent.channels import registry as channels
                    from agent.ai_agent import agent as brain

                    async def _fake_respond(**kw):
                        goi_llm.append(kw.get("question"))
                        return brain.Reply(
                            text="Dạ shop xin hỗ trợ chị ạ.",
                            confidence=0.95,
                            grounded=True,
                            sources=["Bảng giá"],
                            model="mock",
                            cost_usd=0.001,
                            latency_ms=5,
                        )

                    class _FakeAdapter:
                        async def can_send_now(self, ref):
                            return True

                        async def bao_dang_go(self, ref, bat):
                            return None

                        async def send_text(self, ref, text):
                            return SimpleNamespace(ok=True, external_message_id="ext-1")

                        async def send_note(self, ref, text):
                            return None

                    async def _fake_get_for_account(_aid):
                        return _FakeAdapter()

                    brain.respond = _fake_respond
                    channels.get_for_account = _fake_get_for_account

                    msg = InboundMessage(
                        channel="webchat",
                        account_id=uuid.UUID(req["account_id"]),
                        conversation_ref=req["conversation_ref"],
                        customer_ref=req["customer_ref"],
                        customer_name="Khách test",
                        text=req["text"],
                        dedupe_key=req["external_message_id"],
                        received_at=datetime.now(timezone.utc),
                    )
                    await xu_ly_tin_vao.handle_inbound(msg)
                    row = await db.fetchrow(
                        "SELECT id, mode, status FROM conversations WHERE external_id = $1",
                        req["conversation_ref"],
                    )
                    cid = row["id"]
                    drafts_row = await db.fetchrow(
                        "SELECT count(*) AS n FROM messages "
                        "WHERE conversation_id = $1 AND role = 'agent' "
                        "AND delivery_status = 'draft'",
                        cid,
                    )
                    gui_row = await db.fetchrow(
                        "SELECT count(*) AS n FROM messages "
                        "WHERE conversation_id = $1 AND role = 'agent' "
                        "AND delivery_status <> 'draft' AND content LIKE '%hỗ trợ%'",
                        cid,
                    )
                    khach_row = await db.fetchrow(
                        "SELECT count(*) AS n FROM messages "
                        "WHERE conversation_id = $1 AND role = 'customer'",
                        cid,
                    )
                    res = {
                        "ok": True,
                        "pid": os.getpid(),
                        "goi_llm": len(goi_llm),
                        "gui_ngoai": int((gui_row or {}).get("n") or 0),
                        "drafts": int((drafts_row or {}).get("n") or 0),
                        "tin_khach": int((khach_row or {}).get("n") or 0),
                        "conv_mode": row["mode"],
                        "conv_status": row["status"],
                        "runtime_enabled": runtime.enabled(),
                        "runtime_mode": runtime.mode(),
                    }
                elif cmd == "quit":
                    print(json.dumps({"ok": True}), flush=True)
                    break
                else:
                    res = {"ok": False, "error": f"lệnh lạ: {cmd}"}
            except Exception as exc:
                res = {"ok": False, "pid": os.getpid(), "error": f"{type(exc).__name__}: {exc}"}
            print(json.dumps(res), flush=True)

        await db._pool.close()
        db._pool = None


    asyncio.run(main())
    """
)


class TienTrinhDocLap:
    """Tiến trình Python độc lập (PID riêng), giữ pool Postgres và RAM sống qua nhiều lệnh."""

    def __init__(self, db_url: str, *, env_them: dict[str, str] | None = None):
        env = {
            **os.environ,
            "REPO_ROOT": str(ROOT),
            "TEST_DB_URL": db_url,
            "DATABASE_URL": db_url,
            "GCP_PROJECT_ID": "test",
            "AGENT_ENABLED": "true",
            "AGENT_MODE": "assist",
            "PYTHONUNBUFFERED": "1",
        }
        if env_them:
            env.update(env_them)
        self.proc = subprocess.Popen(
            [sys.executable, "-c", _MA_TIEN_TRINH_CON],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            env=env,
        )
        assert self.proc.stdout is not None and self.proc.stdin is not None
        line = self.proc.stdout.readline()
        if not line:
            err = self.proc.stderr.read() if self.proc.stderr else ""
            raise RuntimeError(f"Tiến trình con không khởi động được: {err}")
        khoi = json.loads(line)
        assert khoi.get("ready") is True, khoi
        self.pid: int = khoi["pid"]
        self.state_ban_dau: dict = khoi["state"]

    def goi(self, cmd: str, **kw) -> dict:
        assert self.proc.stdin is not None and self.proc.stdout is not None
        self.proc.stdin.write(json.dumps({"cmd": cmd, **kw}) + "\n")
        self.proc.stdin.flush()
        line = self.proc.stdout.readline()
        if not line:
            err = self.proc.stderr.read() if self.proc.stderr else ""
            raise RuntimeError(f"Tiến trình con thoát sớm khi chạy {cmd}: {err}")
        return json.loads(line)

    def dong(self) -> None:
        try:
            if self.proc.poll() is None:
                self.goi("quit")
                self.proc.wait(timeout=5)
        except Exception:
            self.proc.kill()
            self.proc.wait(timeout=5)


def _chuan_bi_csdl(db_url: str) -> dict[str, str]:
    """Áp schema + migrations, tạo 1 kênh bật AI và 1 kênh tắt AI, 1 nhân viên nhận chuông."""
    from agent.migrations.runner import apply_all

    async def _lam() -> dict[str, str]:
        conn = await asyncpg.connect(db_url)
        try:
            await conn.execute((ROOT / "agent" / "schema.sql").read_text(encoding="utf-8"))
            await apply_all(conn)
            tk_bat = await conn.fetchval(
                "INSERT INTO channel_accounts "
                "(channel, display_name, status, external_account_id, agent_bat) "
                "VALUES ('webchat', 'Web bật AI', 'active', 'web-bat-d21', true) RETURNING id"
            )
            tk_tat = await conn.fetchval(
                "INSERT INTO channel_accounts "
                "(channel, display_name, status, external_account_id, agent_bat, agent_tat_ly_do) "
                "VALUES ('webchat', 'Web tắt AI', 'active', 'web-tat-d21', false, 'bảo trì kênh') "
                "RETURNING id"
            )
            nv = await conn.fetchval(
                "INSERT INTO nguoi_dung (ten_dang_nhap, mat_khau_bam) "
                "VALUES ('nv_d21', 'x') RETURNING id"
            )
            await conn.execute(
                "INSERT INTO nguoi_dung_vai_tro (nguoi_dung_id, vai_tro_id) "
                "SELECT $1, id FROM vai_tro WHERE ten = 'Nhân viên'",
                nv,
            )
            await conn.execute(
                "INSERT INTO account_memberships (account_id, user_id, role) "
                "VALUES ($1, $2, 'agent'), ($3, $2, 'agent')",
                tk_bat, nv, tk_tat,
            )
            return {"tk_bat": str(tk_bat), "tk_tat": str(tk_tat), "nv": str(nv)}
        finally:
            await conn.close()

    return asyncio.run(_lam())


# ---------------------------------------------------------------------------
#  Case 1: Một tiến trình — bật/tắt AI vẫn hoạt động như trước
# ---------------------------------------------------------------------------

def test_01_mot_tien_trinh_bat_tat_ai_hoat_dong_nhu_truoc(csdl_kiem_thu, monkeypatch):
    from agent import db, runtime
    from agent.ai_agent import agent_bat

    ids = _chuan_bi_csdl(csdl_kiem_thu)
    goc = dict(runtime.STATE)
    monkeypatch.setattr(runtime, "STATE", dict(runtime.MAC_DINH))

    async def _chay():
        async def _codec(conn):
            await conn.set_type_codec(
                "jsonb", encoder=json.dumps, decoder=json.loads, schema="pg_catalog"
            )

        pool = await asyncpg.create_pool(csdl_kiem_thu, min_size=1, max_size=3, init=_codec)
        cu = db._pool
        db._pool = pool
        try:
            tk = uuid.UUID(ids["tk_bat"])
            kq0 = await agent_bat.agent_duoc_tra_loi(tk, {"status": "auto", "mode": "auto"})
            assert kq0.duoc is True

            await runtime.luu({"enabled": False}, boi="admin")
            kq1 = await agent_bat.agent_duoc_tra_loi(tk, {"status": "auto", "mode": "auto"})
            assert kq1.duoc is False and "toàn hệ thống" in kq1.ly_do

            await runtime.luu({"enabled": True}, boi="admin")
            kq2 = await agent_bat.agent_duoc_tra_loi(tk, {"status": "auto", "mode": "auto"})
            assert kq2.duoc is True
        finally:
            await pool.close()
            db._pool = cu
            runtime.STATE.clear()
            runtime.STATE.update(goc)

    asyncio.run(_chay())


# ---------------------------------------------------------------------------
#  Case 2 & 3: Hai tiến trình Python độc lập — Tắt AI và Bật lại AI không restart
# ---------------------------------------------------------------------------

def test_02_03_hai_tien_trinh_tat_va_bat_lai_ai_khong_can_restart(csdl_kiem_thu):
    """
    Hai tiến trình OS Python độc lập (khác PID) cùng nối CSDL kiểm thử:
    - A tắt AI -> B không restart, chặn cả `agent_duoc_tra_loi` lẫn `handle_inbound`
      (tin khách vẫn lưu, không gọi LLM, chuyển hàng chờ nhân viên).
    - A bật lại AI -> B không restart, nhận biết ngay và cho phép lượt AI mới.
    """
    ids = _chuan_bi_csdl(csdl_kiem_thu)
    tk = ids["tk_bat"]
    pa = TienTrinhDocLap(csdl_kiem_thu)
    pb = TienTrinhDocLap(csdl_kiem_thu)
    try:
        assert pa.pid != pb.pid
        assert pa.state_ban_dau["enabled"] is True
        assert pb.state_ban_dau["enabled"] is True

        # Ban đầu B cho phép AI trả lời.
        r0 = pb.goi("agent_duoc_tra_loi", account_id=tk, conv={"status": "auto", "mode": "auto"})
        assert r0["ok"] and r0["duoc"] is True

        # A tắt AI -> ghi xuống PostgreSQL.
        luu_tat = pa.goi("luu", fields={"enabled": False}, boi="admin_a")
        assert luu_tat["ok"] and luu_tat["state"]["enabled"] is False

        # B KHÔNG restart: kiểm tra quyền hoạt động -> phải chặn ngay.
        r1 = pb.goi("agent_duoc_tra_loi", account_id=tk, conv={"status": "auto", "mode": "auto"})
        assert r1["ok"] and r1["duoc"] is False, r1
        assert "toàn hệ thống" in r1["ly_do"]

        # B xử lý tin khách thật qua `handle_inbound`: lưu tin, không gọi LLM, chuyển người.
        in1 = pb.goi(
            "handle_inbound_gia_llm",
            account_id=tk,
            conversation_ref="ref-d21-tat",
            customer_ref="kh-d21-tat",
            text="Shop ơi tư vấn sữa rửa mặt giúp em",
            external_message_id="m-d21-1",
        )
        assert in1["ok"], in1
        assert in1["goi_llm"] == 0
        assert in1["tin_khach"] == 1
        assert in1["conv_mode"] == "human" and in1["conv_status"] == "escalated"

        # A bật lại AI -> B KHÔNG restart, nhận biết AI đã bật lại.
        luu_bat = pa.goi("luu", fields={"enabled": True}, boi="admin_a")
        assert luu_bat["ok"] and luu_bat["state"]["enabled"] is True

        r2 = pb.goi("agent_duoc_tra_loi", account_id=tk, conv={"status": "auto", "mode": "auto"})
        assert r2["ok"] and r2["duoc"] is True, r2

        in2 = pb.goi(
            "handle_inbound_gia_llm",
            account_id=tk,
            conversation_ref="ref-d21-bat-lai",
            customer_ref="kh-d21-bat-lai",
            text="Cho em hỏi giá kem dưỡng",
            external_message_id="m-d21-2",
        )
        assert in2["ok"], in2
        assert in2["goi_llm"] == 1
        assert in2["tin_khach"] == 1
    finally:
        pa.dong()
        pb.dong()


# ---------------------------------------------------------------------------
#  Case 4: Hai tiến trình Python độc lập — Đổi chế độ Gợi ý <-> Tự động
# ---------------------------------------------------------------------------

def test_04_hai_tien_trinh_doi_che_do_goi_y_va_tu_dong(csdl_kiem_thu):
    ids = _chuan_bi_csdl(csdl_kiem_thu)
    tk = ids["tk_bat"]
    pa = TienTrinhDocLap(csdl_kiem_thu)
    pb = TienTrinhDocLap(csdl_kiem_thu)
    try:
        assert pa.pid != pb.pid
        # Mặc định là `assist` (Gợi ý).
        c0 = pb.goi("che_do_hieu_luc", conversation_id=None)
        assert c0["ok"] and c0["che_do"] == "goi_y"

        # A chuyển sang Tự động (`auto`) -> B không restart, nhận biết ở cả
        # `che_do_hieu_luc` lẫn `handle_inbound` (tự gửi, không lưu nháp).
        assert pa.goi("luu", fields={"mode": "auto"}, boi="admin_a")["ok"]
        c1 = pb.goi("che_do_hieu_luc", conversation_id=None)
        assert c1["ok"] and c1["che_do"] == "tu_dong" and c1["mode"] == "auto"

        in_auto = pb.goi(
            "handle_inbound_gia_llm",
            account_id=tk,
            conversation_ref="ref-d21-auto",
            customer_ref="kh-d21-auto",
            text="Giá sữa rửa mặt bao nhiêu ạ?",
            external_message_id="m-d21-auto-1",
        )
        assert in_auto["ok"], in_auto
        assert in_auto["goi_llm"] == 1
        assert in_auto["gui_ngoai"] >= 1
        assert in_auto["drafts"] == 0
        assert in_auto["runtime_mode"] == "auto"

        # A chuyển lại Gợi ý (`assist`) -> B không restart, dùng lại Gợi ý
        # (chỉ lưu nháp, không tự gửi khách).
        assert pa.goi("luu", fields={"mode": "assist"}, boi="admin_a")["ok"]
        c2 = pb.goi("che_do_hieu_luc", conversation_id=None)
        assert c2["ok"] and c2["che_do"] == "goi_y" and c2["mode"] == "assist"

        in_assist = pb.goi(
            "handle_inbound_gia_llm",
            account_id=tk,
            conversation_ref="ref-d21-assist",
            customer_ref="kh-d21-assist",
            text="Shop còn toner không ạ?",
            external_message_id="m-d21-assist-1",
        )
        assert in_assist["ok"], in_assist
        assert in_assist["goi_llm"] == 1
        assert in_assist["gui_ngoai"] == 0
        assert in_assist["drafts"] == 1
        assert in_assist["runtime_mode"] == "assist"
    finally:
        pa.dong()
        pb.dong()


# ---------------------------------------------------------------------------
#  Case 5: Bảo toàn cấu hình khi bật/tắt AI
# ---------------------------------------------------------------------------

def test_05_bat_tat_ai_khong_ghi_de_mode_va_uy_quyen(app_that):
    qt = _quan_tri_vao(app_that)

    # Đặt trước mode, confidence_floor, tran_chi_phi_ngay_usd và quyền ai_uy_quyen.
    r_rt = qt.post(
        "/api/runtime",
        json={"mode": "auto", "confidence_floor": 0.78, "tran_chi_phi_ngay_usd": 12.5},
    )
    assert r_rt.status_code == 200, r_rt.text
    r_uq = qt.put(
        "/api/ai-uy-quyen",
        json={
            "hanh_dong": {
                "tao_don": {"muc": "tu_dong", "nguong_vnd": 450000},
                "huy_don": {"muc": "co_phe_duyet"},
            },
            "han_gio": 36,
        },
    )
    assert r_uq.status_code == 200, r_uq.text

    # Tắt rồi bật lại AI — chỉ gửi trường `enabled`.
    assert qt.post("/api/runtime", json={"enabled": False}).status_code == 200
    st_tat = qt.get("/api/overview").json()["runtime"]
    assert st_tat["enabled"] is False
    assert st_tat["mode"] == "auto"
    assert st_tat["confidence_floor"] == pytest.approx(0.78)
    assert st_tat["tran_chi_phi_ngay_usd"] == pytest.approx(12.5)

    assert qt.post("/api/runtime", json={"enabled": True}).status_code == 200
    st_bat = qt.get("/api/overview").json()["runtime"]
    assert st_bat["enabled"] is True
    assert st_bat["mode"] == "auto"
    assert st_bat["confidence_floor"] == pytest.approx(0.78)
    assert st_bat["tran_chi_phi_ngay_usd"] == pytest.approx(12.5)

    uq = qt.get("/api/ai-uy-quyen").json()
    ds = {h["ma"]: h for h in uq["hanh_dong"]}
    assert uq["ai_bat"] is True and uq["che_do_chung"] == "auto"
    assert uq["han_gio"] == 36
    assert ds["tao_don"]["muc"] == "tu_dong" and ds["tao_don"]["nguong_vnd"] == 450000
    assert ds["huy_don"]["muc"] == "co_phe_duyet"


# ---------------------------------------------------------------------------
#  Case 6: Cập nhật từ nhiều tiến trình (RAM lệch nhau) không làm mất thay đổi
# ---------------------------------------------------------------------------

def test_06_hai_tien_trinh_cap_nhat_truong_khac_nhau_khong_ghi_de(csdl_kiem_thu):
    """
    A và B khởi động cùng trạng thái ban đầu (enabled=True, mode='assist',
    confidence_floor=0.55).
    - A đổi `enabled=False`.
    - B (RAM đang giữ `enabled=True` cũ!) đổi `mode='auto'` và `confidence_floor=0.82`.
    Kết quả:
    - CSDL giữ ĐỦ cả ba thay đổi (`enabled=False`, `mode='auto'`, `confidence_floor=0.82`).
    - Giá trị `runtime.luu()` của B trả về ĐÃ hợp nhất `enabled=False` từ A (không
      trả `enabled=True` cũ từ RAM).
    - Khi A gọi `dat_lai_mac_dinh`, B cũng quay về mặc định ở lần kiểm tra tiếp theo.
    """
    ids = _chuan_bi_csdl(csdl_kiem_thu)
    pa = TienTrinhDocLap(csdl_kiem_thu)
    pb = TienTrinhDocLap(csdl_kiem_thu)
    try:
        assert pa.pid != pb.pid
        # A tắt AI.
        ra = pa.goi("luu", fields={"enabled": False}, boi="admin_a")
        assert ra["ok"] and ra["state"]["enabled"] is False

        # B chưa đọc lại DB — RAM của B vẫn còn enabled=True.
        assert pb.goi("state_ram")["state"]["enabled"] is True

        # B cập nhật `mode` và `confidence_floor` (KHÔNG gửi `enabled`).
        rb = pb.goi("luu", fields={"mode": "auto", "confidence_floor": 0.82}, boi="admin_b")
        assert rb["ok"], rb
        assert rb["state"]["enabled"] is False, "B không được trả enabled=True cũ từ RAM"
        assert rb["state"]["mode"] == "auto"
        assert rb["state"]["confidence_floor"] == pytest.approx(0.82)

        # Kiểm tra trực tiếp trong PostgreSQL: không trường nào bị ghi đè mất.
        async def _doc_db():
            conn = await asyncpg.connect(csdl_kiem_thu)
            try:
                rows = await conn.fetch("SELECT khoa, gia_tri FROM cau_hinh_agent")
                return {r["khoa"]: json.loads(r["gia_tri"]) for r in rows}
            finally:
                await conn.close()

        db_vals = asyncio.run(_doc_db())
        assert db_vals["enabled"] is False
        assert db_vals["mode"] == "auto"
        assert db_vals["confidence_floor"] == pytest.approx(0.82)

        # A gọi đặt lại mặc định -> B (không restart) phải nhận lại mặc định (enabled=True, mode='assist').
        assert pa.goi("dat_lai_mac_dinh", boi="admin_a")["ok"]
        sau_reset = pb.goi(
            "agent_duoc_tra_loi",
            account_id=ids["tk_bat"],
            conv={"status": "auto", "mode": "auto"},
        )
        assert sau_reset["ok"] and sau_reset["duoc"] is True
        assert sau_reset["enabled"] is True and sau_reset["mode"] == "assist"
    finally:
        pa.dong()
        pb.dong()


# ---------------------------------------------------------------------------
#  Case 7: Lỗi đọc cấu hình -> hỏng-đóng, không dùng enabled=True cũ trong RAM
# ---------------------------------------------------------------------------

def test_07_loi_doc_cau_hinh_hong_dong_khong_mo_luot_ai_nhung_van_luu_tin(
    csdl_kiem_thu, monkeypatch
):
    from agent import db, runtime
    from agent.channels import registry as channels
    from agent.channels.base import InboundMessage
    from agent.ai_agent import agent as brain
    from agent.ai_agent import agent_bat, uy_quyen
    from agent.omnichannel.inbox import xu_ly_tin_vao

    ids = _chuan_bi_csdl(csdl_kiem_thu)
    tk = uuid.UUID(ids["tk_bat"])
    goc = dict(runtime.STATE)
    goi_llm: list[str] = []

    async def _fake_respond(**kw):
        goi_llm.append(kw.get("question", ""))
        return brain.Reply(text="không được gọi", confidence=0.9, grounded=True)

    class _FakeAdapter:
        async def can_send_now(self, ref):
            return True

        async def bao_dang_go(self, ref, bat):
            return None

        async def send_note(self, ref, text):
            return None

    async def _fake_adapter(_aid):
        return _FakeAdapter()

    monkeypatch.setattr(brain, "respond", _fake_respond)
    monkeypatch.setattr(channels, "get_for_account", _fake_adapter)

    async def _chay():
        async def _codec(conn):
            await conn.set_type_codec(
                "jsonb", encoder=json.dumps, decoder=json.loads, schema="pg_catalog"
            )

        pool = await asyncpg.create_pool(csdl_kiem_thu, min_size=1, max_size=3, init=_codec)
        cu = db._pool
        db._pool = pool
        fetch_goc = db.fetch
        try:
            # RAM cũ đang mang enabled=True và mode='auto'.
            runtime.STATE["enabled"] = True
            runtime.STATE["mode"] = "auto"

            # Chỉ làm hỏng truy vấn đọc bảng `cau_hinh_agent`, các bảng khác vẫn sống
            # (mô phỏng lỗi đọc cấu hình mà tiếp nhận tin nhắn / nhân viên không sập).
            async def _fetch_loi_cau_hinh(sql: str, *args):
                if "cau_hinh_agent" in sql:
                    raise ConnectionError("mất kết nối đọc cau_hinh_agent")
                return await fetch_goc(sql, *args)

            monkeypatch.setattr(db, "fetch", _fetch_loi_cau_hinh)

            # 1) agent_duoc_tra_loi phải hỏng-đóng dù RAM đang là enabled=True.
            kq = await agent_bat.agent_duoc_tra_loi(tk, {"status": "auto", "mode": "auto"})
            assert kq.duoc is False
            assert "Không đọc được trạng thái hoạt động AI" in kq.ly_do

            # 2) uy_quyen.che_do_hieu_luc phải hỏng-đóng về `goi_y` dù RAM là `auto`.
            che_do, ly_do_cd = await uy_quyen.che_do_hieu_luc(None)
            assert che_do == "goi_y"
            assert "Không đọc được chế độ AI" in ly_do_cd

            # 3) handle_inbound: tin khách VẪN được lưu, LLM KHÔNG chạy, chuyển nhân viên & báo chuông.
            msg = InboundMessage(
                channel="webchat",
                account_id=tk,
                conversation_ref="ref-d21-loi-db",
                customer_ref="kh-d21-loi-db",
                customer_name="Chị Hoa",
                text="Em hỏi serum cấp ẩm ạ",
                dedupe_key="m-d21-loi-1",
                received_at=datetime.now(timezone.utc),
            )
            await xu_ly_tin_vao.handle_inbound(msg)

            async with pool.acquire() as c:
                conv = await c.fetchrow(
                    "SELECT id, mode, status FROM conversations WHERE external_id = $1",
                    "ref-d21-loi-db",
                )
                assert conv is not None
                cid = conv["id"]
                tin_khach = await c.fetchval(
                    "SELECT count(*) FROM messages WHERE conversation_id = $1 AND role = 'customer'",
                    cid,
                )
                tin_ai = await c.fetchval(
                    "SELECT count(*) FROM messages WHERE conversation_id = $1 AND role = 'agent'",
                    cid,
                )
                tb = await c.fetchval(
                    "SELECT count(*) FROM thong_bao WHERE conversation_id = $1",
                    cid,
                )

            assert goi_llm == [], "Lỗi đọc cấu hình mà LLM vẫn bị gọi!"
            assert tin_khach == 1, "Tin nhắn khách vẫn phải được lưu"
            assert tin_ai == 0
            assert conv["mode"] == "human" and conv["status"] == "escalated"
            assert tb >= 1, "Phải báo nhân viên tiếp nhận"

            # 4) Quy tắc tự động không còn gửi mẫu (BA-AI-06) nên không còn
            # chốt riêng ở tu_dong. Tin nhắn tự động nhường AI theo ĐÚNG câu
            # trả lời của agent_duoc_tra_loi — đọc hỏng thì câu ấy là "không",
            # nên AI không trả lời (tin_ai == 0 ở trên) và không có hai câu.
        finally:
            monkeypatch.setattr(db, "fetch", fetch_goc)
            await pool.close()
            db._pool = cu
            runtime.STATE.clear()
            runtime.STATE.update(goc)

    asyncio.run(_chay())


# ---------------------------------------------------------------------------
#  Case 8 & 9: Ba cấp kiểm soát (toàn cục, tài khoản kênh, hội thoại)
# ---------------------------------------------------------------------------

def test_08_09_ba_cap_kiem_soat_toan_cuc_kenh_va_hoi_thoai(csdl_kiem_thu):
    ids = _chuan_bi_csdl(csdl_kiem_thu)
    pa = TienTrinhDocLap(csdl_kiem_thu)
    pb = TienTrinhDocLap(csdl_kiem_thu)
    try:
        # Case 8: AI toàn cục TẮT + tài khoản kênh đang BẬT -> vẫn chặn.
        assert pa.goi("luu", fields={"enabled": False}, boi="admin")["ok"]
        r8 = pb.goi(
            "agent_duoc_tra_loi",
            account_id=ids["tk_bat"],
            conv={"status": "auto", "mode": "auto"},
        )
        assert r8["ok"] and r8["duoc"] is False
        assert "toàn hệ thống" in r8["ly_do"]

        # Case 9: AI toàn cục BẬT ->
        assert pa.goi("luu", fields={"enabled": True}, boi="admin")["ok"]
        # 9a) Kênh bị tắt AI -> vẫn bị chặn theo lý do của kênh.
        r9a = pb.goi(
            "agent_duoc_tra_loi",
            account_id=ids["tk_tat"],
            conv={"status": "auto", "mode": "auto"},
        )
        assert r9a["ok"] and r9a["duoc"] is False
        assert "Web tắt AI" in r9a["ly_do"] and "bảo trì kênh" in r9a["ly_do"]

        # 9b) Hội thoại đã do nhân viên tiếp quản -> vẫn bị chặn bởi nấc hội thoại.
        r9b = pb.goi(
            "agent_duoc_tra_loi",
            account_id=ids["tk_bat"],
            conv={"status": "escalated", "mode": "human"},
        )
        assert r9b["ok"] and r9b["duoc"] is False
        assert "người tiếp quản" in r9b["ly_do"]
    finally:
        pa.dong()
        pb.dong()


# ---------------------------------------------------------------------------
#  Case 10: Phòng thử vẫn hoạt động độc lập khi AI xử lý hội thoại tắt
# ---------------------------------------------------------------------------

def test_10_phong_thu_hoat_dong_doc_lap_khi_ai_toan_cuc_tat(app_that, monkeypatch):
    from agent.api.ai import phong_thu_agent
    from agent.ai_agent import agent as brain

    qt = _quan_tri_vao(app_that)
    assert qt.post("/api/runtime", json={"enabled": False}).status_code == 200
    assert qt.get("/api/overview").json()["runtime"]["enabled"] is False

    async def _fake_respond(**kw):
        return brain.Reply(
            text="Dạ sản phẩm giá 250.000đ ạ.",
            confidence=0.92,
            grounded=True,
            sources=["Bảng giá"],
            model="mock",
            cost_usd=0.01,
            latency_ms=15,
        )

    monkeypatch.setattr(phong_thu_agent.brain, "respond", _fake_respond)

    r_tao = qt.post("/api/phong-thu/phien")
    assert r_tao.status_code in (200, 201), r_tao.text
    pid = r_tao.json()["id"]

    r_hoi = qt.post(f"/api/phong-thu/phien/{pid}/hoi", json={"cau_hoi": "Giá sản phẩm?"})
    assert r_hoi.status_code == 200, r_hoi.text
    assert r_hoi.json()["tra_loi"].startswith("Dạ")


# ---------------------------------------------------------------------------
#  Case 11: Nhân viên vẫn tiếp nhận và xử lý hội thoại khi AI tắt
# ---------------------------------------------------------------------------

def test_11_nhan_vien_van_tiep_nhan_va_tra_loi_khi_ai_tat(app_that):
    from agent import db
    from agent.channels.base import InboundMessage
    from agent.omnichannel.inbox import xu_ly_tin_vao

    qt = _quan_tri_vao(app_that)
    # Tắt AI toàn hệ thống.
    assert qt.post("/api/runtime", json={"enabled": False}).status_code == 200

    # Tạo kênh webchat bật AI và đưa 1 tin nhắn khách vào.
    r_tk = qt.post(
        "/api/channel-accounts",
        json={"channel": "webchat", "display_name": "Web NV D21", "external_account_id": "web-nv-d21"},
    )
    assert r_tk.status_code in (200, 201), r_tk.text
    tk_id = uuid.UUID(r_tk.json()["id"])

    async def _nhan_tin():
        await xu_ly_tin_vao.handle_inbound(
            InboundMessage(
                channel="webchat",
                account_id=tk_id,
                conversation_ref="ref-nv-d21",
                customer_ref="kh-nv-d21",
                customer_name="Chị Mai",
                text="Shop ơi cho em hỏi đơn hàng ạ",
                dedupe_key="m-nv-d21-1",
                received_at=datetime.now(timezone.utc),
            )
        )
        return await db.fetchrow(
            "SELECT id, mode, status FROM conversations WHERE external_id = 'ref-nv-d21'"
        )

    conv = _sql(app_that, _nhan_tin)
    assert conv is not None
    assert conv["mode"] == "human" and conv["status"] == "escalated"
    cid = str(conv["id"])

    # Nhân viên thấy hội thoại trong hộp thư, tiếp quản và gửi trả lời bình thường.
    ds = qt.get("/api/conversations").json()
    items = ds.get("items") if isinstance(ds, dict) else ds
    assert any(str(x["id"]) == cid for x in items)

    r_take = qt.post(f"/api/conversations/{cid}/takeover")
    assert r_take.status_code == 200, r_take.text

    r_gui = qt.post(f"/api/conversations/{cid}/send", json={"text": "Dạ em là nhân viên, em hỗ trợ chị ạ."})
    assert r_gui.status_code == 200, r_gui.text
    assert r_gui.json()["ok"] is True


# ---------------------------------------------------------------------------
#  Case 12: Hồi quy ủy quyền + API Dashboard phản ánh trạng thái từ tiến trình khác
#           + đo số truy vấn CSDL phát sinh thêm trong 1 lượt AI thường
# ---------------------------------------------------------------------------

def test_12a_api_dashboard_phan_anh_thay_doi_tu_tien_trinh_khac(app_that):
    """
    Mô phỏng nhiều API worker: tiến trình khác ghi thẳng `cau_hinh_agent`
    (như `runtime.luu()` ở worker khác), các endpoint đọc của Dashboard ở
    tiến trình hiện tại (`overview`, `cau-hinh`, `ai-uy-quyen`, `healthz`)
    phải phản ánh ngay trạng thái mới mà không cần restart.
    """
    from agent import db, runtime

    qt = _quan_tri_vao(app_that)
    assert qt.get("/api/overview").json()["runtime"]["enabled"] is True

    # Ghi trực tiếp vào bảng `cau_hinh_agent` (bỏ qua RAM tiến trình hiện tại,
    # đúng như việc một tiến trình API/Worker khác vừa gọi `runtime.luu`).
    async def _ghi_tu_tien_trinh_khac():
        await db.execute(
            "INSERT INTO cau_hinh_agent (khoa, gia_tri, sua_boi) VALUES "
            "('enabled', $1::jsonb, 'worker_khac'), "
            "('mode', $2::jsonb, 'worker_khac') "
            "ON CONFLICT (khoa) DO UPDATE SET gia_tri = EXCLUDED.gia_tri, sua_luc = now()",
            False,
            "auto",
        )

    _sql(app_that, _ghi_tu_tien_trinh_khac)
    # RAM tiến trình hiện tại vẫn đang cũ trước khi gọi endpoint.
    assert runtime.STATE["enabled"] is True

    ov = qt.get("/api/overview").json()["runtime"]
    assert ov["enabled"] is False and ov["mode"] == "auto"

    ch = {m["khoa"]: m["gia_tri"] for m in qt.get("/api/cau-hinh").json()["muc"]}
    assert ch["enabled"] is False and ch["mode"] == "auto"

    uq = qt.get("/api/ai-uy-quyen").json()
    assert uq["ai_bat"] is False and uq["che_do_chung"] == "auto"

    hz = qt.get("/healthz").json()["runtime"]
    assert hz["enabled"] is False and hz["mode"] == "auto"


@pytest.mark.usefixtures("chot_duoc")
def test_12b_hoi_quy_uy_quyen_tao_huy_don_va_do_so_truy_van_luot_ai(
    app_that, monkeypatch
):
    """
    - Xác minh cơ chế ủy quyền `tao_don` / `huy_don` theo chế độ Gợi ý/Tự động
      khi chế độ được cập nhật trực tiếp trong PostgreSQL (giống tiến trình khác đổi).
    - Đo số truy vấn `cau_hinh_agent` phát sinh thêm trong MỘT lượt `handle_inbound`
      AI thông thường (không có quy tắc tự động, không gọi tool ghi): đúng 1 truy vấn.
    """
    from agent import db, runtime
    from agent.channels import registry as channels
    from agent.channels.base import InboundMessage
    from agent.ai_agent import agent as brain
    from agent.ai_agent import tools, uy_quyen
    from agent.omnichannel.inbox import xu_ly_tin_vao

    qt = _quan_tri_vao(app_that)
    _ton(app_that, so=10)
    conv = _hoi_thoai(app_that)

    async def _catalog():
        return {"san_pham": [SP]}

    monkeypatch.setattr(tools, "_catalog_song", _catalog)
    uy_quyen.xoa_dem()

    # Đặt `tao_don` mức `tu_dong`, `huy_don` mức `co_phe_duyet`.
    assert qt.put(
        "/api/ai-uy-quyen",
        json={
            "hanh_dong": {
                "tao_don": {"muc": "tu_dong", "nguong_vnd": 1_000_000},
                "huy_don": {"muc": "co_phe_duyet"},
            }
        },
    ).status_code == 200

    # Ghi `mode='assist'` xuống DB trong khi RAM đang mang `mode='auto'` ->
    # `tao_don_hang` phải tạo đề xuất (không tự chốt đơn thật).
    runtime.STATE["mode"] = "auto"

    async def _set_db_mode(m: str):
        await db.execute(
            "INSERT INTO cau_hinh_agent (khoa, gia_tri, sua_boi) VALUES ('mode', $1::jsonb, 'other') "
            "ON CONFLICT (khoa) DO UPDATE SET gia_tri = EXCLUDED.gia_tri, sua_luc = now()",
            m,
        )

    _sql(app_that, _set_db_mode, "assist")
    don_args = {
        "khach_da_xac_nhan": True,
        "tong_da_bao": SP["gia"],
        "khach_ten": "Chị Lan",
        "khach_sdt": "0912345678",
        "khach_dia_chi": "12 Lê Lợi, Phường Bến Thành, TP Hồ Chí Minh",
        "items": [{"ten_san_pham": SP["ten"], "so_luong": 1}],
    }

    async def _run_tao():
        return await tools.run_tool("tao_don_hang", dict(don_args), conv)

    kq_goi_y = _sql(app_that, _run_tao)
    assert kq_goi_y["tao_duoc"] is False and kq_goi_y["da_de_xuat"] is True

    # Đổi sang `mode='auto'` trong DB (RAM vẫn cũ `'assist'`) -> `tao_don_hang` tự chốt đơn.
    _sql(app_that, _set_db_mode, "auto")
    kq_tu_dong = _sql(app_that, _run_tao)
    assert kq_tu_dong["tao_duoc"] is True and kq_tu_dong.get("ma_don")

    # `xin_huy_don` ở mức `co_phe_duyet` vẫn tạo đề xuất, không tự hủy.
    async def _run_huy():
        return await tools.run_tool(
            "xin_huy_don", {"ma_don": kq_tu_dong["ma_don"], "ly_do": "đổi ý"}, conv
        )

    kq_huy = _sql(app_that, _run_huy)
    assert kq_huy["da_de_xuat"] is True and kq_huy.get("da_huy") is False

    # Đo số truy vấn `cau_hinh_agent` trong MỘT lượt AI thông thường (hỏi đáp).
    r_tk = qt.post(
        "/api/channel-accounts",
        json={"channel": "webchat", "display_name": "Web đo truy vấn", "external_account_id": "web-dem-q"},
    )
    tk_id = uuid.UUID(r_tk.json()["id"])

    async def _fake_respond(**kw):
        return brain.Reply(
            text="Dạ sản phẩm hiện còn hàng ạ.",
            confidence=0.95,
            grounded=True,
            sources=["Bảng giá"],
            model="mock",
            cost_usd=0.001,
            latency_ms=5,
        )

    class _FakeAdapter:
        async def can_send_now(self, ref):
            return True

        async def bao_dang_go(self, ref, bat):
            return None

        async def send_note(self, ref, text):
            return None

    async def _fake_adapter(_aid):
        return _FakeAdapter()

    monkeypatch.setattr(brain, "respond", _fake_respond)
    monkeypatch.setattr(channels, "get_for_account", _fake_adapter)

    dem_cau_hinh: list[str] = []
    fetch_goc = db.fetch

    async def _dem_fetch(sql: str, *args):
        if "cau_hinh_agent" in sql:
            dem_cau_hinh.append(sql)
        return await fetch_goc(sql, *args)

    monkeypatch.setattr(db, "fetch", _dem_fetch)

    async def _luot_thuong():
        await xu_ly_tin_vao.handle_inbound(
            InboundMessage(
                channel="webchat",
                account_id=tk_id,
                conversation_ref="ref-dem-q-1",
                customer_ref="kh-dem-q-1",
                customer_name="Khách A",
                text="Shop có kem chống nắng không ạ?",
                dedupe_key="m-dem-q-1",
                received_at=datetime.now(timezone.utc),
            )
        )

    _sql(app_that, _luot_thuong)
    # AI-Đ2.1: 1 truy vấn ở cửa vào `agent_duoc_tra_loi`;
    # AI-Đ2.2 bổ sung thêm 1 chốt kiểm tra trước phản hồi/nháp -> tổng đúng 2 truy vấn.
    assert len(dem_cau_hinh) == 2, (
        f"Kỳ vọng đúng 2 truy vấn cau_hinh_agent/lượt thường, thực tế: {len(dem_cau_hinh)}"
    )
