"""
Kênh đã TẮT thì không nhận tin gửi đi — và người trực phải biết ngay.

LỖ ĐO ĐƯỢC 25.12.2026
---------------------
Nhân viên trả lời một hội thoại của kênh Chatwoot cũ. Ô trả lời vẫn mở,
bấm Gửi vẫn báo "Đang gửi cho khách"; outbox thử tám lần rồi `dead`. Tắt
hẳn kênh cũng không đổi gì: không chỗ nào trên đường gửi đọc trạng thái
kênh. Mọi kênh tạm ngắt sau này (Zalo, Facebook) đều dính y như vậy.

Ba chốt: API trả lý do trước khi xếp hàng, `OutboundService` chặn mọi đường
còn lại (tin tự động, báo vận đơn), giao diện không vẽ ô trả lời.
"""
from __future__ import annotations

import asyncio
import json
import shutil
from pathlib import Path
from uuid import UUID, uuid4

import asyncpg
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from tests.conftest import nguoi_thu
from tests.integration.omnichannel.test_outbound_enqueue import _Store
from tests.node_tam import chay_node

from agent.omnichannel.outbox.outbound_service import OutboundBlocked, OutboundService

ROOT = Path(__file__).resolve().parents[3]
QT = UUID("00000000-0000-0000-0000-000000000901")


def _goi(dich_vu, duong, cid, mid):
    chung = {"conversation_id": cid, "idempotency_key": "k-1"}
    if duong == "chu":
        return dich_vu.queue_text(role="staff", text="Dạ em chào chị", **chung)
    if duong == "tep":
        return dich_vu.queue_file(role="staff", path="data/uploads/a.png", caption="ảnh", **chung)
    return dich_vu.queue_existing_text(message_id=mid, text="Dạ còn hàng ạ", **chung)


@pytest.mark.parametrize("duong", ["chu", "tep", "duyet_nhap"])
def test_outbox_khong_nhan_tin_cua_kenh_da_tat(duong):
    store, cid, mid = _Store(), uuid4(), uuid4()
    store.conversations[cid] = {
        "id": cid, "account_id": uuid4(), "external_id": "khach-1",
        "status": "auto", "account_status": "disabled",
    }
    store.existing_messages[mid] = {
        "id": mid, "conversation_id": cid, "role": "agent",
        "content": "Dạ còn hàng ạ", "delivery_status": "draft",
    }
    with pytest.raises(OutboundBlocked, match="đã tắt"):
        asyncio.run(_goi(OutboundService(store), duong, cid, mid))
    assert store.jobs == {} and store.messages == [] and store.queued_existing == []


def test_api_tra_409_va_khong_xep_hang_khi_kenh_da_tat(csdl_kiem_thu, monkeypatch):
    """Đi trọn đường thật: route -> SQL -> Postgres. Kênh đang bật vẫn gửi được."""
    from agent import db
    from agent.api.omnichannel import hoi_thoai_cu, inbox
    from agent.api.routes import nguoi_da_dang_nhap
    from agent.migrations.runner import apply_all

    async def _ma_hoa(conn):
        await conn.set_type_codec("jsonb", encoder=json.dumps, decoder=json.loads,
                                  schema="pg_catalog")

    async def seed():
        conn = await asyncpg.connect(csdl_kiem_thu)
        await _ma_hoa(conn)
        try:
            await conn.execute((ROOT / "agent" / "schema.sql").read_text(encoding="utf-8"))
            await apply_all(conn)
            await conn.execute(
                "INSERT INTO nguoi_dung (id, ten_dang_nhap, mat_khau_bam, ho_ten) "
                "VALUES ($1, 'qt_tat', 'x', 'Quản trị')", QT)
            ra = {}
            for tt in ("active", "disabled"):
                tk = await conn.fetchval(
                    "INSERT INTO channel_accounts (channel, display_name, status, external_account_id) "
                    "VALUES ('webchat', $1, $1, $1) RETURNING id", tt)
                kh = await conn.fetchval(
                    "INSERT INTO contacts (display_name) VALUES ('Khách') RETURNING id")
                cp = await conn.fetchval(
                    "INSERT INTO contact_points (contact_id, channel_account_id, external_user_id) "
                    "VALUES ($1, $2, $3) RETURNING id", kh, tk, f"u-{tt}")
                ra[tt] = str(await conn.fetchval(
                    "INSERT INTO conversations (account_id, contact_id, contact_point_id, channel, "
                    "external_id, customer_ref, customer_name) "
                    "VALUES ($1, $2, $3, 'webchat', $4, $4, 'Khách') RETURNING id",
                    tk, kh, cp, f"u-{tt}"))
            return ra
        finally:
            await conn.close()

    async def dem_job():
        conn = await asyncpg.connect(csdl_kiem_thu)
        try:
            return await conn.fetchval("SELECT count(*) FROM outbox_jobs")
        finally:
            await conn.close()

    ids = asyncio.run(seed())
    app = FastAPI()
    app.include_router(hoi_thoai_cu.router)
    app.include_router(inbox.router)
    nguoi = nguoi_thu("hoi_thoai.doc", "hoi_thoai.tra_loi", "hoi_thoai.xem_tat_ca",
                      id=str(QT), ten="qt_tat")
    app.dependency_overrides[nguoi_da_dang_nhap] = lambda: nguoi

    @app.on_event("startup")
    async def _mo():
        monkeypatch.setattr(db, "_pool", await asyncpg.create_pool(
            csdl_kiem_thu, min_size=1, max_size=4, init=_ma_hoa))

    @app.on_event("shutdown")
    async def _dong():
        await db._pool.close()

    with TestClient(app) as k:
        r = k.post(f"/api/conversations/{ids['disabled']}/send", json={"text": "Dạ em chào chị"})
        assert r.status_code == 409, r.text
        assert "đã tắt" in r.json()["detail"]
        assert asyncio.run(dem_job()) == 0

        ct = k.get(f"/api/inbox/conversations/{ids['disabled']}").json()
        assert ct["account_status"] == "disabled"

        r = k.post(f"/api/conversations/{ids['active']}/send", json={"text": "Dạ em chào chị"})
        assert r.status_code == 200, r.text
        assert asyncio.run(dem_job()) == 1


def test_giao_dien_khong_ve_o_tra_loi_khi_kenh_da_tat():
    node = shutil.which("node")
    if not node:
        pytest.skip("cần node để chạy JS của dashboard")
    js = (ROOT / "dashboard/src/hoi-thoai/03b-thanh-hoi-thoai.js").read_text(encoding="utf-8")
    dau = js.find("function veOSoan(")
    assert dau >= 0, "chưa có veOSoan"
    ham = js[dau:js.index("\n}\n", dau) + 3]
    r = chay_node(node, ham + """
      console.log(JSON.stringify({
        bat: veOSoan({ ghi: false, nhom: false, kenhTat: false }),
        tat: veOSoan({ ghi: false, nhom: false, kenhTat: true }),
        ghi: veOSoan({ ghi: true, nhom: false, kenhTat: true }),
      }));""", capture_output=True, text=True, encoding="utf-8", timeout=20)
    assert r.returncode == 0, r.stderr
    o = json.loads(r.stdout.strip().splitlines()[-1])
    assert "<textarea" in o["bat"] and "data-dinhkem" in o["bat"]
    assert "đã tắt" in o["tat"]
    assert "<textarea" not in o["tat"] and 'type="submit"' not in o["tat"]
    # Ghi chú nội bộ không đi qua kênh nên vẫn viết được.
    assert "<textarea" in o["ghi"] and "Lưu ghi chú" in o["ghi"]
