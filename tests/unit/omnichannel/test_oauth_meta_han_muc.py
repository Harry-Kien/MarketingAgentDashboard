"""
Đăng nhập Meta khi cửa hàng đã chạm hạn mức kênh của gói.

Ba điều phải cùng đúng, và trước 26.12.2026 cả ba đều sai theo kiểu im lặng:

- NỐI LẠI một Trang đang nối (đổi token hết hạn) không thêm kênh nào, nên
  không được bị hạn mức chặn — trước đây bị chặn nhầm vì hạn mức được hỏi
  trước khi biết Trang đã có;
- BẬT LẠI một Trang đã tắt thì CÓ thêm một kênh đang dùng (tài khoản đã tắt
  không tính vào hạn mức), nên phải bị hỏi hạn mức như tạo mới;
- bị gói chặn thì trang kết quả phải NÓI RA — "Đã nối 0 Trang" trơ trọi là
  người dùng bấm lại mãi mà không biết phải nâng gói.

Không cần Postgres: kho tài khoản trong bộ nhớ của `test_account_service`.
"""
from __future__ import annotations

import asyncio
import base64
import inspect
from uuid import uuid4

import pytest

from agent import goi_cuoc
from agent.api.integrations import oauth_meta as om
from agent.omnichannel.accounts.account_service import (
    AccountActor,
    ChannelAccountService,
    CreateAccountCommand,
)
from agent.omnichannel.accounts.accounts import AccountStatus, Channel
from agent.security.credential_vault import CredentialVault
from tests.unit.omnichannel.test_account_service import _AccountsInMemory

_CAU_VUOT = "Gói dung_thu cho tối đa 2 tài khoản kênh. Tắt một kênh cũ hoặc nâng gói."
_TRANG = {"id": "pg-1", "name": "Trang <b>A</b>", "access_token": "token-moi"}


@pytest.fixture
def meta(monkeypatch):
    """Kho trong bộ nhớ + mọi lời gọi ra ngoài (CSDL, Graph) thay bằng bản ghi lại."""
    kho = _AccountsInMemory()
    su_kien: list[tuple[str, dict]] = []
    han_muc = {"day": False, "da_hoi": 0}

    async def _kiem() -> None:
        han_muc["da_hoi"] += 1
        day = han_muc["day"]
        if day() if callable(day) else day:
            raise goi_cuoc.VuotHanMuc(_CAU_VUOT)

    async def _log_event(loai, **kw):
        su_kien.append((loai, kw))

    async def _khong_lam_gi(*a, **kw):
        return True

    async def _dang_ky(**kw):
        return True, ""

    async def _verify_token():
        return "verify-chung"

    monkeypatch.setattr("agent.goi_cuoc.kiem_them_kenh", _kiem)
    monkeypatch.setattr(om.db, "log_event", _log_event)
    monkeypatch.setattr(om.db, "_pool", None, raising=False)
    monkeypatch.setattr("agent.ket_noi_tich_hop.ghi_lich_su", _khong_lam_gi)
    monkeypatch.setattr("agent.operations.thong_bao_noi_bo.ket_thuc_kenh_xac_thuc", _khong_lam_gi)
    monkeypatch.setattr("agent.channels.dang_ky_webhook_meta.dang_ky_webhook_trang", _dang_ky)
    monkeypatch.setattr("agent.omnichannel.accounts.account_repository.PostgresAccountRepository",
                        lambda: kho)
    monkeypatch.setattr(om, "_chon_verify_token", _verify_token)
    monkeypatch.setattr(om.settings, "credential_master_keys",
                        "1:" + base64.b64encode(b"\x01" * 32).decode())
    monkeypatch.setattr(om.settings, "credential_active_key_version", 1)
    return kho, su_kien, han_muc


def _dich_vu(kho: _AccountsInMemory) -> tuple[ChannelAccountService, AccountActor]:
    vault = CredentialVault({1: b"\x01" * 32}, active_version=1)
    return (ChannelAccountService(kho, vault),
            AccountActor(user_id=uuid4(), quyen=frozenset({"kenh.sua"})))


def _co_trang(kho: _AccountsInMemory, trang_thai: AccountStatus, *,
              kenh: Channel = Channel.FACEBOOK, ma_ngoai: str = "pg-1"):
    """Một Trang đã nối từ trước, đang ở `trang_thai`, giữ token cũ."""
    service, actor = _dich_vu(kho)
    tk = asyncio.run(service.create_account(CreateAccountCommand(
        channel=kenh, display_name="Trang cũ", external_account_id=ma_ngoai,
        capabilities={}, metadata={}, credentials={"access_token": "token-cu"}), actor=actor))
    asyncio.run(kho.update_status(tk.id, trang_thai, actor_id=actor.user_id))
    kho.audits.clear()
    return tk


def _noi_lai(kho: _AccountsInMemory, kenh: Channel = Channel.FACEBOOK, ma: str = "pg-1") -> bool:
    service, actor = _dich_vu(kho)
    return asyncio.run(om._noi_lai_tai_khoan_cu(
        kenh, ma, {"access_token": "token-moi"}, repository=kho, service=service,
        actor=actor, ten_nguoi="sep"))


# ------------------------------------------------------------ nối lại / bật lại

@pytest.mark.parametrize("trang_thai", [
    AccountStatus.ACTIVE, AccountStatus.REAUTH_REQUIRED, AccountStatus.DEGRADED,
    AccountStatus.PENDING])
def test_noi_lai_trang_dang_tinh_vao_han_muc_thi_khong_hoi_han_muc(meta, trang_thai):
    """Bốn trạng thái này ĐÃ nằm trong số kênh đang dùng: nối lại không thêm kênh nào."""
    kho, _, han_muc = meta
    tk = _co_trang(kho, trang_thai)
    han_muc.update(day=True, da_hoi=0)

    assert _noi_lai(kho) is True

    assert han_muc["da_hoi"] == 0
    assert any(a["kind"] == "channel_account.credentials_rotated" for a in kho.audits)
    assert kho.accounts[tk.id].status in {AccountStatus.ACTIVE}


def test_bat_lai_trang_da_tat_khi_goi_da_day_thi_bi_chan_va_khong_doi_gi(meta):
    """
    Tài khoản đã tắt KHÔNG tính vào hạn mức. Tắt một Trang → nối Trang khác
    cho đầy gói → tick lại Trang đã tắt: không có chốt này là vượt gói một kênh
    mỗi vòng. Chặn TRƯỚC khi đổi credential để không để lại trạng thái nửa vời.
    """
    kho, _, han_muc = meta
    tk = _co_trang(kho, AccountStatus.DISABLED)
    khoa_cu = kho.secrets[tk.id]
    han_muc.update(day=True, da_hoi=0)

    with pytest.raises(goi_cuoc.VuotHanMuc, match="tối đa 2 tài khoản kênh"):
        _noi_lai(kho)

    assert kho.accounts[tk.id].status == AccountStatus.DISABLED
    assert kho.secrets[tk.id] is khoa_cu and kho.audits == []


def test_bat_lai_trang_da_tat_khi_goi_con_cho_thi_van_bat(meta):
    kho, _, han_muc = meta
    tk = _co_trang(kho, AccountStatus.DISABLED)
    han_muc.update(day=False, da_hoi=0)

    assert _noi_lai(kho) is True

    assert han_muc["da_hoi"] == 1
    assert kho.accounts[tk.id].status == AccountStatus.ACTIVE


def test_instagram_da_tat_khong_duoc_bat_nen_khong_hoi_han_muc(meta):
    """Instagram đi kèm Trang giữ nguyên quyết định tắt — không bật thì không có gì để hỏi."""
    kho, _, han_muc = meta
    tk = _co_trang(kho, AccountStatus.DISABLED, kenh=Channel.INSTAGRAM, ma_ngoai="ig-1")
    han_muc.update(day=True, da_hoi=0)

    assert _noi_lai(kho, Channel.INSTAGRAM, "ig-1") is True

    assert han_muc["da_hoi"] == 0
    assert kho.accounts[tk.id].status == AccountStatus.DISABLED


# ------------------------------------------------------------ cả luồng tạo tài khoản

def _chay_luong(danh_sach: list[dict]) -> tuple[tuple[list, list, list], list[tuple[str, str]]]:
    vuot: list[tuple[str, str]] = []
    kq = asyncio.run(om._tao_tai_khoan_tu_danh_sach(
        danh_sach, uuid4(), app_id="1", app_secret="s", vuot_han_muc=vuot))
    return kq, vuot


def test_goi_da_day_van_noi_lai_duoc_trang_dang_noi(meta):
    """Ca gốc: cửa hàng đầy kênh đăng nhập Facebook lại để đổi token hết hạn."""
    kho, su_kien, han_muc = meta
    tk = _co_trang(kho, AccountStatus.REAUTH_REQUIRED)
    han_muc.update(day=True, da_hoi=0)

    (da_noi, chua_dang_ky, _), vuot = _chay_luong([_TRANG])

    assert da_noi == [_TRANG["name"]] and chua_dang_ky == [] and vuot == []
    assert kho.accounts[tk.id].status == AccountStatus.ACTIVE
    assert not any(loai == "oauth.meta.tao_tai_khoan_loi" for loai, _ in su_kien), su_kien


def test_goi_da_day_thi_trang_moi_bi_chan_va_ly_do_toi_duoc_noi_goi(meta):
    kho, su_kien, han_muc = meta
    han_muc["day"] = True

    (da_noi, _, da_noi_ig), vuot = _chay_luong(
        [{**_TRANG, "instagram_id": "ig-1", "instagram_username": "shop"}])

    assert da_noi == [] and da_noi_ig == [] and kho.accounts == {}
    assert vuot == [(_TRANG["name"], _CAU_VUOT)]
    # Nhật ký sự kiện vẫn ghi — trang kết quả là thêm vào, không thay thế.
    assert [kw["error"] for loai, kw in su_kien if loai == "oauth.meta.tao_tai_khoan_loi"] == [
        f"VuotHanMuc: {_CAU_VUOT}"]


def test_trang_noi_duoc_ma_instagram_bi_goi_chan_thi_cung_noi_ra(meta):
    """Trang chiếm chỗ cuối cùng của gói; Instagram đi kèm bị chặn — trước đây chỉ nằm trong log."""
    kho, _, han_muc = meta
    han_muc["day"] = lambda: len(kho.accounts) >= 1      # gói còn đúng MỘT chỗ

    (da_noi, _, da_noi_ig), vuot = _chay_luong(
        [{**_TRANG, "instagram_id": "ig-1", "instagram_username": "shop"}])

    assert da_noi == [_TRANG["name"]] and da_noi_ig == []
    assert vuot == [("shop (Instagram)", _CAU_VUOT)]


# ------------------------------------------------------------ trang kết quả

def test_trang_ket_qua_neu_ly_do_goi_chan_va_thoat_ten_trang():
    html = om._khoi_vuot_han_muc([(_TRANG["name"], _CAU_VUOT), ("shop (Instagram)", _CAU_VUOT)])

    assert "2 tài khoản CHƯA nối" in html
    assert "tối đa 2 tài khoản kênh" in html and "nâng gói" in html
    # Tên Trang do người ngoài đặt: không thoát là chạy được mã trong phiên quản trị.
    assert "<b>A</b>" not in html and "Trang &lt;b&gt;A&lt;/b&gt;" in html
    assert html.count(_CAU_VUOT) == 1, "cùng một lý do thì nói một lần"
    assert om._khoi_vuot_han_muc([]) == ""


def test_duong_chon_trang_dua_ly_do_len_trang_ket_qua():
    nguon = inspect.getsource(om.meta_chon)
    assert "vuot_han_muc=" in nguon and "_khoi_vuot_han_muc(" in nguon
