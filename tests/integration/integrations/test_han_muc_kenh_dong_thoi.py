"""
Hạn mức KÊNH của gói không vượt được bằng hai lượt tới cùng lúc.

Trước 27.12.2026 `kiem_them_kenh()` đếm qua pool rồi lượt ghi mới mở giao
dịch: hai lượt nối kênh cùng thấy "còn một chỗ" và cùng ghi — gói 3 kênh thành
4, không lỗi nào. Hạn mức nhân viên đã đếm trong giao dịch sau một khoá tư vấn
(test_han_muc_goi_mo_khoa.py); đây là nửa còn lại.

Chốt nằm trong chính kho Postgres (`create`, `update_status`), không chỉ ở nơi
gọi: một đường thêm kênh viết sau này mà quên hỏi hạn mức vẫn bị chặn. Chạy
trên Postgres thật vì thứ được kiểm là khoá tư vấn và phép đếm của CSDL.
"""
from __future__ import annotations

import asyncio
import uuid
from dataclasses import replace

import pytest

from tests.integration.ai.test_nghiem_thu_saas import _quan_tri_vao, _sql


@pytest.fixture
def kenh(app_that, monkeypatch):
    from agent import db, goi_cuoc
    from agent.omnichannel.accounts.account_repository import PostgresAccountRepository
    from agent.omnichannel.accounts.account_service import (
        AccountActor,
        ChannelAccountService,
        CreateAccountCommand,
    )
    from agent.omnichannel.accounts.accounts import AccountStatus, Channel, ChannelAccount

    _quan_tri_vao(app_that)
    nguoi = _sql(app_that, lambda: db.fetchrow(
        "SELECT id FROM nguoi_dung WHERE ten_dang_nhap = 'sep'"))["id"]
    kho = PostgresAccountRepository()
    # Không lượt nào ở đây mang credential mới nên két không bị gọi tới.
    dich_vu = ChannelAccountService(kho, vault=None)       # type: ignore[arg-type]
    nguoi_bam = AccountActor(user_id=nguoi, quyen=frozenset({"kenh.sua"}))

    class _Kenh:
        Status = AccountStatus

        def dang_dung(self) -> int:
            return _sql(app_that, goi_cuoc.dang_dung)["kenh"]

        def con_cho(self, so: int) -> None:
            monkeypatch.setattr(goi_cuoc.settings, "goi_cuoc", "dung_thu")
            monkeypatch.setattr(goi_cuoc.settings, "gioi_han_kenh", self.dang_dung() + so)

        def moi(self, trang_thai: str = "pending", *, cu: bool = False) -> ChannelAccount:
            ma = uuid.uuid4()
            return ChannelAccount(
                id=ma, channel=Channel.TELEGRAM, display_name="Bot thử",
                external_account_id=f"bot-{ma}", status=AccountStatus(trang_thai),
                capabilities={}, metadata={}, is_legacy=cu)

        def ghi_thang(self, trang_thai: str, *, cu: bool = False) -> uuid.UUID:
            """Dựng sẵn một kênh, KHÔNG qua chốt — kèm credential để bật được."""
            tk = self.moi(trang_thai, cu=cu)

            async def _ghi():
                await db.execute(
                    "INSERT INTO channel_accounts (id, channel, display_name, "
                    "external_account_id, status, capabilities, metadata, is_legacy) "
                    "VALUES ($1,'telegram',$2,$3,$4,$5,$6,$7)",
                    tk.id, tk.display_name, tk.external_account_id, trang_thai, {}, {}, cu)
                await db.execute(
                    "INSERT INTO credential_secrets (account_id, key_version, nonce, ciphertext) "
                    "VALUES ($1, 1, $2, $3)", tk.id, b"\x00" * 12, b"\x00" * 32)

            _sql(app_that, _ghi)
            return tk.id

        def tao(self):
            return dich_vu.create_account(
                CreateAccountCommand(
                    channel=Channel.TELEGRAM, display_name="Bot thử",
                    external_account_id=None, capabilities={}, metadata={}),
                actor=nguoi_bam)

        def bat(self, ma: uuid.UUID):
            return dich_vu.enable_account(ma, actor=nguoi_bam)

        def kho_tao(self, tk: ChannelAccount):
            return kho.create(tk, None, actor_id=nguoi)

        def kho_doi(self, ma: uuid.UUID, trang_thai: str):
            return kho.update_status(ma, AccountStatus(trang_thai), actor_id=nguoi)

        def cung_luc(self, *viec):
            async def _chay():
                return await asyncio.gather(*(v() for v in viec), return_exceptions=True)

            return _sql(app_that, _chay)

        def chay(self, viec):
            return _sql(app_that, viec)

        def trang_thai(self, ma: uuid.UUID) -> str:
            return _sql(app_that, lambda: db.fetchrow(
                "SELECT status FROM channel_accounts WHERE id = $1", ma))["status"]

    return _Kenh()


def _phan_loai(ket_qua) -> list[str]:
    from agent.goi_cuoc import VuotHanMuc

    for kq in ket_qua:
        if isinstance(kq, Exception) and not isinstance(kq, VuotHanMuc):
            raise kq
    return sorted("chan" if isinstance(kq, VuotHanMuc) else "qua" for kq in ket_qua)


def test_hai_luot_tao_kenh_cung_luc_chi_mot_luot_lot_qua_cho_trong_cuoi(kenh):
    kenh.con_cho(1)
    truoc = kenh.dang_dung()

    kq = kenh.cung_luc(kenh.tao, kenh.tao)

    assert _phan_loai(kq) == ["chan", "qua"], "hai lượt cùng lúc phải một qua một bị chặn"
    assert kenh.dang_dung() == truoc + 1


def test_hai_luot_bat_lai_kenh_cung_luc_chi_mot_luot_lot_qua_cho_trong_cuoi(kenh):
    a, b = kenh.ghi_thang("disabled"), kenh.ghi_thang("disabled")
    kenh.con_cho(1)
    truoc = kenh.dang_dung()

    kq = kenh.cung_luc(lambda: kenh.bat(a), lambda: kenh.bat(b))

    assert _phan_loai(kq) == ["chan", "qua"], "hai lượt cùng lúc phải một qua một bị chặn"
    assert kenh.dang_dung() == truoc + 1
    assert sorted([kenh.trang_thai(a), kenh.trang_thai(b)]) == ["active", "disabled"]


def test_tao_va_bat_lai_cung_luc_xep_hang_sau_cung_mot_khoa(kenh):
    """Hai ĐƯỜNG khác nhau cùng thêm một kênh: phải chung một khoá, không mỗi đường một khoá."""
    a = kenh.ghi_thang("disabled")
    kenh.con_cho(1)
    truoc = kenh.dang_dung()

    kq = kenh.cung_luc(kenh.tao, lambda: kenh.bat(a))

    assert _phan_loai(kq) == ["chan", "qua"]
    assert kenh.dang_dung() == truoc + 1


def test_kho_tu_chan_du_noi_goi_quen_hoi_han_muc(kenh):
    """
    Hỏng-đóng: gọi THẲNG kho, không qua `ChannelAccountService` — như một
    đường thêm kênh viết sau này mà quên `kiem_them_kenh()`.
    """
    from agent.goi_cuoc import VuotHanMuc

    da_tat = kenh.ghi_thang("disabled")
    # Phải có ít nhất một kênh đang dùng: hạn mức 0 nghĩa là KHÔNG giới hạn.
    kenh.ghi_thang("active")
    kenh.con_cho(0)
    truoc = kenh.dang_dung()

    with pytest.raises(VuotHanMuc, match="tài khoản kênh"):
        kenh.chay(lambda: kenh.kho_tao(kenh.moi()))
    with pytest.raises(VuotHanMuc, match="tài khoản kênh"):
        kenh.chay(lambda: kenh.kho_doi(da_tat, "active"))

    assert kenh.dang_dung() == truoc and kenh.trang_thai(da_tat) == "disabled"


def test_chot_chi_chan_viec_THEM_kenh(kenh):
    """Gói đã đầy vẫn phải tắt được kênh, đổi trạng thái kênh đang dùng, và giữ kênh cũ."""
    dang_cho = kenh.ghi_thang("pending")
    cu_da_tat = kenh.ghi_thang("disabled", cu=True)
    kenh.con_cho(0)
    truoc = kenh.dang_dung()

    # Kênh đang chờ đã được đếm lúc tạo: kích hoạt nó không thêm kênh nào.
    assert kenh.chay(lambda: kenh.kho_doi(dang_cho, "active")).status == kenh.Status.ACTIVE
    # Kênh cũ (`is_legacy`) không nằm trong phép đếm của gói.
    assert kenh.chay(lambda: kenh.kho_doi(cu_da_tat, "active")).status == kenh.Status.ACTIVE
    kenh.chay(lambda: kenh.kho_tao(kenh.moi(cu=True)))
    # Tạo một kênh ở trạng thái tắt cũng không thêm kênh đang dùng.
    kenh.chay(lambda: kenh.kho_tao(kenh.moi("disabled")))
    assert kenh.dang_dung() == truoc
    # Tắt thì bao giờ cũng được — và nhường ra đúng một chỗ.
    assert kenh.chay(lambda: kenh.kho_doi(dang_cho, "disabled")).status == kenh.Status.DISABLED
    assert kenh.dang_dung() == truoc - 1


def test_tai_khoan_khong_ton_tai_van_la_khong_tim_thay(kenh):
    from agent.omnichannel.accounts.account_service import AccountNotFound

    kenh.con_cho(0)
    with pytest.raises(AccountNotFound):
        kenh.chay(lambda: kenh.kho_doi(uuid.uuid4(), "active"))


def test_goi_day_ma_tai_khoan_da_co_thi_bao_trung_khong_bao_het_cho(kenh):
    """
    Hai lượt đăng nhập cùng một Trang mới, chỉ còn một chỗ: lượt sau tới kho khi
    lượt trước đã ghi. Báo "gói đầy" là sai — luồng Meta cần đúng
    `AccountAlreadyExists` để rẽ sang nối lại, vốn không tốn thêm chỗ nào.
    """
    from agent.omnichannel.accounts.account_service import AccountAlreadyExists

    da_co = kenh.moi("active")
    kenh.con_cho(1)
    kenh.chay(lambda: kenh.kho_tao(da_co))
    truoc = kenh.dang_dung()
    lan_hai = replace(da_co, id=uuid.uuid4())

    with pytest.raises(AccountAlreadyExists):
        kenh.chay(lambda: kenh.kho_tao(lan_hai))

    assert kenh.dang_dung() == truoc
