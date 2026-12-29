"""Hành vi nghiệp vụ khi quản trị nhiều tài khoản kênh."""
from __future__ import annotations

import asyncio
from uuid import UUID, uuid4

import pytest

from agent.omnichannel.accounts.account_service import AccountActor, AccountAlreadyExists, AccountDisabled, AccountPermissionDenied, ChannelAccountService, CreateAccountCommand
from agent.omnichannel.accounts.accounts import AccountStatus, Channel, ChannelAccount
from agent.security.credential_vault import CredentialVault, SealedCredential


class _AccountsInMemory:
    """Repository bộ nhớ giữ hiệu ứng thật của service, không gọi mạng/CSDL."""

    def __init__(self):
        self.accounts: dict[UUID, ChannelAccount] = {}
        self.secrets: dict[UUID, SealedCredential] = {}
        self.audits: list[dict] = []

    async def find_by_external(self, channel: Channel, external_account_id: str | None):
        return next(
            (
                account
                for account in self.accounts.values()
                if account.channel == channel
                and account.external_account_id == external_account_id
            ),
            None,
        )

    async def create(
        self,
        account: ChannelAccount,
        sealed: SealedCredential | None,
        *,
        actor_id: UUID,
    ):
        self.accounts[account.id] = account
        if sealed:
            self.secrets[account.id] = sealed
        self.audits.append(
            {"kind": "channel_account.created", "account_id": account.id, "actor": actor_id}
        )
        return account

    async def get(self, account_id: UUID):
        return self.accounts.get(account_id)

    async def has_credentials(self, account_id: UUID):
        return account_id in self.secrets

    async def store_credentials(
        self,
        account_id: UUID,
        sealed: SealedCredential,
        *,
        actor_id: UUID,
        trang_thai_moi: AccountStatus | None = None,
    ):
        if trang_thai_moi is not None:
            await self.update_status(account_id, trang_thai_moi, actor_id=actor_id)
        self.secrets[account_id] = sealed
        self.audits.append(
            {"kind": "channel_account.credentials_rotated", "account_id": account_id}
        )

    async def update_status(
        self,
        account_id: UUID,
        status: AccountStatus,
        *,
        actor_id: UUID,
    ):
        old = self.accounts[account_id]
        updated = ChannelAccount(
            id=old.id,
            channel=old.channel,
            display_name=old.display_name,
            external_account_id=old.external_account_id,
            status=status,
            capabilities=old.capabilities,
            metadata=old.metadata,
            is_legacy=old.is_legacy,
            created_at=old.created_at,
            updated_at=old.updated_at,
        )
        self.accounts[account_id] = updated
        self.audits.append(
            {"kind": "channel_account.status_changed", "account_id": account_id}
        )
        return updated


def _service(repository: _AccountsInMemory) -> ChannelAccountService:
    vault = CredentialVault({1: bytes.fromhex("01" * 32)}, active_version=1)
    return ChannelAccountService(repository, vault)


def _admin() -> AccountActor:
    return AccountActor(user_id=uuid4(), quyen=frozenset({"kenh.sua"}))


def _command() -> CreateAccountCommand:
    return CreateAccountCommand(
        channel=Channel.ZALO_OA,
        display_name="OA Hà Nội",
        external_account_id="oa-1",
        capabilities={"send_text": True},
        metadata={},
        credentials={"access_token": "secret"},
    )


def test_create_account_ma_hoa_bi_mat_va_audit_khong_lo_token():
    repository = _AccountsInMemory()

    created = asyncio.run(_service(repository).create_account(_command(), actor=_admin()))

    assert created.channel == Channel.ZALO_OA
    assert asyncio.run(repository.has_credentials(created.id)) is True
    assert b"secret" not in repository.secrets[created.id].ciphertext
    assert "secret" not in repr(repository.audits)


def test_trung_external_account_bi_tu_choi():
    repository = _AccountsInMemory()
    service = _service(repository)
    admin = _admin()
    asyncio.run(service.create_account(_command(), actor=admin))

    with pytest.raises(AccountAlreadyExists):
        asyncio.run(service.create_account(_command(), actor=admin))

    assert len(repository.accounts) == 1


def test_co_the_tao_nhieu_account_chua_biet_provider_id():
    repository = _AccountsInMemory()
    service = _service(repository)
    admin = _admin()
    command = CreateAccountCommand(
        channel=Channel.ZALO_PERSONAL,
        display_name="Zalo chờ đăng nhập",
        external_account_id=None,
        capabilities={},
        metadata={},
        credentials={"sidecar_secret": "s" * 32},
    )

    first = asyncio.run(service.create_account(command, actor=admin))
    second = asyncio.run(service.create_account(command, actor=admin))

    assert first.external_account_id.startswith("pending:")
    assert second.external_account_id.startswith("pending:")
    assert first.external_account_id != second.external_account_id


def test_nhan_vien_khong_duoc_xoay_credential():
    repository = _AccountsInMemory()
    service = _service(repository)
    account = asyncio.run(service.create_account(_command(), actor=_admin()))
    staff = AccountActor(user_id=uuid4(), quyen=frozenset({"kenh.doc"}))

    with pytest.raises(AccountPermissionDenied):
        asyncio.run(
            service.rotate_credentials(
                account.id,
                {"access_token": "new-secret"},
                actor=staff,
            )
        )


def test_disable_account_chan_moi_duong_gui():
    repository = _AccountsInMemory()
    service = _service(repository)
    admin = _admin()
    account = asyncio.run(service.create_account(_command(), actor=admin))
    asyncio.run(service.enable_account(account.id, actor=admin))
    assert asyncio.run(service.require_sendable(account.id)).id == account.id

    asyncio.run(service.disable_account(account.id, actor=admin))

    with pytest.raises(AccountDisabled):
        asyncio.run(service.require_sendable(account.id))


# ---------------------------------------------------------------- hạn mức gói

def _da_cham_han_muc(monkeypatch) -> list[int]:
    """Gói đã đầy kênh: `kiem_them_kenh` ném như thật. Trả bộ đếm số lần bị hỏi."""
    from agent import goi_cuoc

    da_hoi: list[int] = []

    async def _vuot() -> None:
        da_hoi.append(1)
        raise goi_cuoc.VuotHanMuc("Gói dung_thu cho tối đa 1 tài khoản kênh. "
                                  "Tắt một kênh cũ hoặc nâng gói.")

    monkeypatch.setattr("agent.goi_cuoc.kiem_them_kenh", _vuot)
    return da_hoi


def test_tai_khoan_da_co_thi_bao_trung_chu_khong_bao_vuot_han_muc(monkeypatch):
    """
    Luồng đăng nhập Meta dựa vào `AccountAlreadyExists` để rẽ sang NỐI LẠI
    tài khoản cũ. Kiểm hạn mức trước khi biết tài khoản đã có thì cửa hàng đã
    đầy kênh không nối lại được Trang nào của chính mình — và trang kết quả
    báo "Đã nối 0 Trang" không lý do. Nối lại không tăng số kênh.
    """
    repository = _AccountsInMemory()
    service = _service(repository)
    admin = _admin()
    asyncio.run(service.create_account(_command(), actor=admin))
    da_hoi = _da_cham_han_muc(monkeypatch)

    with pytest.raises(AccountAlreadyExists):
        asyncio.run(service.create_account(_command(), actor=admin))

    assert da_hoi == [], "tài khoản đã có thì không có gì để hỏi hạn mức"
    assert len(repository.accounts) == 1


def test_tao_moi_that_su_van_bi_han_muc_chan(monkeypatch):
    """Chiều ngược lại: dời chốt xuống dưới không được làm nó biến mất."""
    from agent.goi_cuoc import VuotHanMuc

    repository = _AccountsInMemory()
    service = _service(repository)
    da_hoi = _da_cham_han_muc(monkeypatch)
    cho_dang_nhap = CreateAccountCommand(
        channel=Channel.ZALO_PERSONAL, display_name="Zalo chờ đăng nhập",
        external_account_id=None, capabilities={}, metadata={},
        credentials={"sidecar_secret": "s" * 32})

    for lenh in (_command(), cho_dang_nhap):       # có mã ngoài · chưa có mã ngoài
        with pytest.raises(VuotHanMuc, match="tối đa 1 tài khoản kênh"):
            asyncio.run(service.create_account(lenh, actor=_admin()))

    assert len(da_hoi) == 2
    assert repository.accounts == {} and repository.secrets == {} and repository.audits == []


def test_bat_lai_kenh_da_tat_khi_goi_da_day_thi_bi_chan(monkeypatch):
    """
    Kênh đã tắt không tính vào hạn mức. Bật lại mà không hỏi hạn mức là có
    đường vượt gói: tắt kênh A, tạo kênh C (đang 1/2, qua), bật lại A — ba
    kênh chạy trên gói hai kênh, lặp lại được vô hạn.
    """
    from agent.goi_cuoc import VuotHanMuc

    repository = _AccountsInMemory()
    service = _service(repository)
    admin = _admin()
    account = asyncio.run(service.create_account(_command(), actor=admin))
    asyncio.run(service.enable_account(account.id, actor=admin))
    asyncio.run(service.disable_account(account.id, actor=admin))

    da_hoi = _da_cham_han_muc(monkeypatch)
    with pytest.raises(VuotHanMuc, match="tối đa 1 tài khoản kênh"):
        asyncio.run(service.enable_account(account.id, actor=admin))

    assert da_hoi == [1]
    assert repository.accounts[account.id].status == AccountStatus.DISABLED


def test_bat_kenh_chua_tung_tat_khong_hoi_han_muc(monkeypatch):
    """
    Kênh đang chờ kích hoạt ĐÃ được đếm lúc tạo. Hỏi lại ở bước bật là cửa
    hàng dùng đúng số kênh của gói không kích hoạt nổi kênh cuối cùng.
    """
    repository = _AccountsInMemory()
    service = _service(repository)
    admin = _admin()
    account = asyncio.run(service.create_account(_command(), actor=admin))

    da_hoi = _da_cham_han_muc(monkeypatch)
    bat = asyncio.run(service.enable_account(account.id, actor=admin))

    assert da_hoi == [] and bat.status == AccountStatus.ACTIVE


def test_route_bat_kenh_vuot_han_muc_tra_402_chu_khong_500():
    """Route chỉ bắt hai lỗi cũ thì `VuotHanMuc` thành 500 trần trụi trên dashboard."""
    from uuid import uuid4

    from fastapi import HTTPException

    from agent.api.integrations import channel_accounts
    from agent.goi_cuoc import VuotHanMuc

    class _DichVuDay:
        async def enable_account(self, account_id, *, actor):
            raise VuotHanMuc("Gói co_ban cho tối đa 3 tài khoản kênh. "
                             "Tắt một kênh cũ hoặc nâng gói.")

    with pytest.raises(HTTPException) as loi:
        asyncio.run(channel_accounts.enable_account(
            uuid4(), user={"id": str(uuid4()), "ten_dang_nhap": "qt", "quyen": ["kenh.sua"]},
            service=_DichVuDay()))
    assert loi.value.status_code == 402
    assert "tối đa 3 tài khoản kênh" in str(loi.value.detail)
