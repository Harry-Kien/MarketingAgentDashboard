"""Màn "Bắt đầu" đọc trạng thái THẬT của cửa hàng qua API."""
from __future__ import annotations

import uuid

from tests.integration.ai.test_nghiem_thu_saas import _nhan_vien_moi, _quan_tri_vao, _sql
from tests.integration.commerce.test_san_pham_nha import _them, tep_danh_muc  # noqa: F401 — fixture

URL = "/api/bat-dau"


def _buoc(c) -> dict:
    r = c.get(URL)
    assert r.status_code == 200, r.text
    return {b["ma"]: b for b in r.json()["buoc"]}


def test_chua_dang_nhap_thi_khong_xem_duoc(app_that):
    from fastapi.testclient import TestClient

    from agent.main import app

    assert TestClient(app).get(URL).status_code == 401


def test_nhan_vien_thuong_khong_bi_dua_vao_man_nay(app_that):
    """Vai trò Nhân viên XEM được cấu hình. Mở theo quyền xem là mỗi sáng họ rơi vào danh sách việc của chủ shop."""
    _, nv = _nhan_vien_moi(_quan_tri_vao(app_that), "nv_bat_dau")
    assert nv.get("/api/toi").status_code == 200
    assert nv.get(URL).status_code == 403


def test_nhap_san_pham_that_thi_tu_danh_dau_xong(app_that, tep_danh_muc):  # noqa: F811
    qt = _quan_tri_vao(app_that)
    assert _buoc(qt)["san_pham"]["xong"] is False
    assert _them(qt).status_code == 201
    assert _buoc(qt)["san_pham"]["xong"] is True


def test_kenh_chi_tinh_khi_nha_cung_cap_da_xac_minh(app_that):
    from agent import db
    from agent.operations import bat_dau

    ma = uuid.uuid4()
    _sql(app_that, db.execute, "INSERT INTO channel_accounts (id, channel, display_name, external_account_id, status, "
         "capabilities, is_legacy) VALUES ($1, 'telegram', 'KT', $2, 'active', '{}', FALSE)", ma, str(ma))

    def so() -> int:
        return sum(r["total"] for r in _sql(app_that, bat_dau.kenh_da_xac_minh) if r["channel"] == "telegram")

    truoc = so()
    _sql(app_that, db.execute, "INSERT INTO account_health_events (account_id, status, code) "
                               "VALUES ($1, 'active', 'kt')", ma)
    assert so() == truoc + 1
    # Hỏng SAU khi từng sống thì không còn là kênh nhận được tin.
    _sql(app_that, db.execute, "INSERT INTO account_health_events (account_id, status, code, observed_at) "
                               "VALUES ($1, 'degraded', 'kt', now() + interval '1 second')", ma)
    assert so() == truoc
    _sql(app_that, db.execute, "DELETE FROM channel_accounts WHERE id = $1", ma)


def test_chi_doc_ban_tai_lieu_dang_xuat_ban(app_that):
    from agent import db
    from agent.operations import bat_dau

    ten = f"kt-{uuid.uuid4().hex[:8]}"

    async def tao():
        tk = await db.fetchrow("INSERT INTO channel_accounts (channel, display_name, external_account_id, status, "
                               "capabilities, is_legacy) VALUES ('telegram', 'KT', $1, 'active', '{}', FALSE) "
                               "RETURNING id", ten)
        d = await db.fetchrow("INSERT INTO documents (title, source, account_id, lifecycle_status) "
                              "VALUES ($1, $1, $2, 'draft') RETURNING id", ten, tk["id"])
        v = await db.fetchrow("INSERT INTO document_versions (document_id, version, status, content) "
                              "VALUES ($1, 1, 'draft', 'nội dung') RETURNING id", d["id"])
        return tk["id"], d["id"], v["id"]

    tk, d, v = _sql(app_that, tao)

    def thay() -> bool:
        return any(t == ten for t, _ in _sql(app_that, bat_dau._tai_lieu))

    assert not thay()
    _sql(app_that, db.execute, "UPDATE document_versions SET status='published', index_status='ready' WHERE id=$1", v)
    _sql(app_that, db.execute, "UPDATE documents SET lifecycle_status='published', current_published_version_id=$2 "
                               "WHERE id=$1", d, v)
    assert thay()
    # Cùng bộ lọc với đường AI tra cứu: AI không đọc được thì không tính là có.
    for cot, hong, lanh in (("audience_scope", "'internal_only'", "'customer_public'"),
                            ("effective_to", "now() - interval '1 day'", "NULL"),
                            ("effective_from", "now() + interval '1 day'", "NULL")):
        _sql(app_that, db.execute, f"UPDATE documents SET {cot} = {hong} WHERE id=$1", d)
        assert not thay(), cot
        _sql(app_that, db.execute, f"UPDATE documents SET {cot} = {lanh} WHERE id=$1", d)
    _sql(app_that, db.execute, "UPDATE channel_accounts SET status='disabled' WHERE id=$1", tk)
    assert not thay(), "tài liệu riêng của kênh đã tắt"
    _sql(app_that, db.execute, "UPDATE channel_accounts SET status='active' WHERE id=$1", tk)
    assert thay()
    _sql(app_that, db.execute, "UPDATE documents SET lifecycle_status='archived' WHERE id=$1", d)
    assert not thay()
    _sql(app_that, db.execute, "DELETE FROM documents WHERE id=$1", d)
    _sql(app_that, db.execute, "DELETE FROM channel_accounts WHERE id=$1", tk)


def test_nhan_thu_xong_moi_danh_dau(app_that):
    from agent import db
    from agent.operations import bat_dau

    _sql(app_that, db.execute, "DELETE FROM events WHERE kind = 'phong_thu.hoi'")
    assert _sql(app_that, bat_dau._da_thu) is False
    _sql(app_that, db.log_event, "phong_thu.hoi")
    assert _sql(app_that, bat_dau._da_thu) is True


def test_doi_khoa_ai_thi_phai_thu_lai(app_that):
    from agent import db
    from agent.operations import bat_dau

    async def doi(nhom):
        await db.log_event("cau_hinh_api.doi", khoa="X", nhom=nhom)

    _sql(app_that, db.log_event, "phong_thu.hoi")
    _sql(app_that, doi, "van_chuyen")
    assert _sql(app_that, bat_dau._da_thu) is True, "đổi khoá vận chuyển không liên quan tới AI"
    _sql(app_that, doi, "model")
    assert _sql(app_that, bat_dau._da_thu) is False
    _sql(app_that, db.log_event, "phong_thu.hoi")
    assert _sql(app_that, bat_dau._da_thu) is True

