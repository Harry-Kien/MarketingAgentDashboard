"""
Trang người dùng tick ở màn chọn Trang thì phải nhận tin thật.

Đo 21.12.2026: 25 trong 26 Trang đang "đã tắt". Tick lại một Trang như thế thì
màn hình báo "Đã nối" mà Trang vẫn tắt — tin khách không bao giờ vào.
"""
from __future__ import annotations

import base64

import pytest

from tests.integration.ai.test_nghiem_thu_saas import _quan_tri_vao, _sql


@pytest.fixture
def noi(app_that, monkeypatch):
    from agent import db
    from agent.api.integrations import oauth_meta as om

    async def _bo_han_muc(*_a, **_k):
        return None

    dang_ky = {"ok": True}

    async def _dang_ky(**_kw):
        return dang_ky["ok"], "" if dang_ky["ok"] else "thiếu quyền"

    monkeypatch.setattr("agent.goi_cuoc.kiem_them_kenh", _bo_han_muc)
    monkeypatch.setattr("agent.channels.dang_ky_webhook_meta.dang_ky_webhook_trang", _dang_ky)
    monkeypatch.setattr(om, "_app_id_va_secret", lambda: ("1", "s"))
    monkeypatch.setattr(om.settings, "credential_master_keys",
                        "1:" + base64.b64encode(b"\x01" * 32).decode())
    monkeypatch.setattr(om.settings, "credential_active_key_version", 1)
    _quan_tri_vao(app_that)
    ai = str(_sql(app_that, lambda: db.fetchrow(
        "SELECT id FROM nguoi_dung WHERE ten_dang_nhap = 'sep'"))["id"])

    def chay() -> None:
        _sql(app_that, lambda: om._tao_tai_khoan_tu_danh_sach(
            [{"id": "pg-1", "name": "Trang", "access_token": "t",
              "instagram_id": "ig-1", "instagram_username": "trang"}], ai))

    def trang_thai() -> dict[str, str]:
        return {r["channel"]: r["status"] for r in _sql(app_that, lambda: db.fetch(
            "SELECT channel, status FROM channel_accounts "
            "WHERE external_account_id IN ('pg-1', 'ig-1')"))}

    def tat() -> None:
        _sql(app_that, lambda: db.execute(
            "UPDATE channel_accounts SET status = 'disabled' "
            "WHERE external_account_id IN ('pg-1', 'ig-1')"))

    return chay, trang_thai, tat, dang_ky


def test_trang_moi_nhan_tin_ngay_khong_can_bam_them(noi):
    chay, trang_thai, _, _ = noi
    chay()
    assert trang_thai() == {"facebook": "active", "instagram": "active"}


def test_tick_lai_trang_da_tat_thi_bat_len_nhung_instagram_giu_nguyen(noi):
    chay, trang_thai, tat, _ = noi
    chay()
    tat()
    chay()
    # Màn chọn chỉ có ô tick của TRANG; Instagram đi kèm, không ai tick nó,
    # nên quyết định tắt Instagram trước đây được giữ.
    assert trang_thai() == {"facebook": "active", "instagram": "disabled"}


def test_dang_ky_webhook_hong_thi_khong_hien_la_dang_bat(noi):
    chay, trang_thai, _, dang_ky = noi
    dang_ky["ok"] = False
    chay()
    assert trang_thai()["facebook"] == "pending"
