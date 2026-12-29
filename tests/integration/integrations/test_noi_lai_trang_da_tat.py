"""
Trang người dùng tick ở màn chọn Trang thì phải nhận tin thật.

Đo 21.12.2026: 25 trong 26 Trang đang "đã tắt". Tick lại một Trang như thế thì
màn hình báo "Đã nối" mà Trang vẫn tắt — tin khách không bao giờ vào.
"""
from __future__ import annotations

import base64

import pytest

from agent import goi_cuoc as _goi_cuoc
from tests.integration.ai.test_nghiem_thu_saas import _quan_tri_vao, _sql

# Giữ bản THẬT trước khi fixture `noi` thay nó bằng bản bỏ qua hạn mức.
_KIEM_THEM_KENH_THAT = _goi_cuoc.kiem_them_kenh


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


# ------------------------------------------------------------ gói đã đầy kênh
#
# Hai ca dưới dùng `kiem_them_kenh` THẬT (fixture `noi` thay nó bằng bản bỏ
# qua) và đếm bằng SQL thật của `goi_cuoc.dang_dung`. Bản đơn vị không cần
# Postgres: tests/unit/omnichannel/test_oauth_meta_han_muc.py.

def _goi_vua_day(app_that, monkeypatch) -> int:
    """Hạn mức kênh = ĐÚNG số kênh đang dùng lúc này. Trả về số ấy."""
    from agent import goi_cuoc

    monkeypatch.setattr("agent.goi_cuoc.kiem_them_kenh", _KIEM_THEM_KENH_THAT)
    dang = _sql(app_that, goi_cuoc.dang_dung)["kenh"]
    assert dang >= 1, "hạn mức 0 nghĩa là không giới hạn — ca này cần ít nhất một kênh đang dùng"
    monkeypatch.setattr(goi_cuoc.settings, "goi_cuoc", "dung_thu")
    monkeypatch.setattr(goi_cuoc.settings, "gioi_han_kenh", dang)
    return dang


def _dat_trang_thai(app_that, ma_ngoai: str, trang_thai: str) -> None:
    from agent import db

    _sql(app_that, lambda: db.execute(
        "UPDATE channel_accounts SET status = $2 WHERE external_account_id = $1",
        ma_ngoai, trang_thai))


def test_goi_da_day_van_noi_lai_duoc_trang_het_han_token(noi, app_that, monkeypatch):
    """Nối lại không thêm kênh nào: cửa hàng đầy kênh vẫn phải đổi được token hết hạn."""
    chay, trang_thai, _, _ = noi
    chay()
    _dat_trang_thai(app_that, "pg-1", "reauth_required")
    _goi_vua_day(app_that, monkeypatch)          # Trang + Instagram chiếm trọn gói

    chay()

    assert trang_thai() == {"facebook": "active", "instagram": "active"}


def test_goi_da_day_thi_tick_lai_trang_da_tat_khong_bat_len(noi, app_that, monkeypatch):
    """Tài khoản đã tắt không tính vào hạn mức — bật lại nó là thêm một kênh, phải bị gói chặn."""
    chay, trang_thai, _, _ = noi
    chay()
    _dat_trang_thai(app_that, "pg-1", "disabled")
    _goi_vua_day(app_that, monkeypatch)          # còn Instagram đang bật = gói đầy

    chay()

    assert trang_thai() == {"facebook": "disabled", "instagram": "active"}


def test_het_cho_dung_luc_ghi_thi_khong_de_lai_credential_moi(noi, app_that, monkeypatch):
    """
    Lượt hỏi trước còn thấy chỗ, tới lúc ghi thì kênh khác đã chiếm mất: Trang
    vẫn tắt thì credential cũng phải còn nguyên. Đổi khoá và bật lại là MỘT
    giao dịch, không phải hai.
    """
    from agent import db

    chay, trang_thai, _, _ = noi
    chay()
    _dat_trang_thai(app_that, "pg-1", "disabled")
    _goi_vua_day(app_that, monkeypatch)

    async def _hoi_truoc_con_cho(conn=None):
        if conn is not None:
            await _KIEM_THEM_KENH_THAT(conn)

    monkeypatch.setattr("agent.goi_cuoc.kiem_them_kenh", _hoi_truoc_con_cho)

    def khoa() -> bytes:
        return _sql(app_that, lambda: db.fetchrow(
            "SELECT s.ciphertext FROM credential_secrets s JOIN channel_accounts a "
            "ON a.id = s.account_id WHERE a.external_account_id = 'pg-1'"))["ciphertext"]

    truoc = khoa()
    chay()

    assert trang_thai()["facebook"] == "disabled"
    assert khoa() == truoc
