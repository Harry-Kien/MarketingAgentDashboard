"""Luật nghiệp vụ quản trị tài khoản kênh và credential của chúng."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Mapping, Protocol
from uuid import UUID, uuid4

from agent.security.credential_vault import CredentialVault, SealedCredential

from agent.omnichannel.accounts.accounts import AccountStatus, Channel, ChannelAccount, kiem_metadata_khong_bi_mat


# Ai đang GIỮ credential trong bộ nhớ thì đăng ký vào đây để được báo khi
# khoá đổi. Đăng ký chứ không gọi thẳng: bộ giữ adapter (`agent.channels.
# registry`) đã nhập gói này, gọi ngược là vòng phụ thuộc.
_SAU_DOI_KHOA: list[Callable[[UUID], None]] = []


def dang_ky_sau_doi_khoa(bao: Callable[[UUID], None]) -> None:
    if bao not in _SAU_DOI_KHOA:
        _SAU_DOI_KHOA.append(bao)


class AccountServiceError(RuntimeError):
    """Lỗi nghiệp vụ public của account service."""


class AccountAlreadyExists(AccountServiceError):
    pass


class AccountNotFound(AccountServiceError):
    pass


class AccountPermissionDenied(AccountServiceError):
    pass


class AccountDisabled(AccountServiceError):
    pass


@dataclass(frozen=True, slots=True)
class AccountActor:
    user_id: UUID
    quyen: frozenset[str] = frozenset()

    @property
    def is_admin(self) -> bool:
        """
        Toàn quyền trên tài khoản kênh = có `kenh.sua`.

        Trước đây là `role == "quan_tri"`, đọc thẳng cột `nguoi_dung.vai_tro`.
        Cột ấy thôi làm nguồn sự thật từ migration 0019: quyền giờ đến từ vai
        trò tự tạo, nên một "Trưởng nhóm kênh" có thể có `kenh.sua` mà không
        phải quản trị.

        Ngữ nghĩa lọc GIỮ NGUYÊN so với trước: vai trò `Nhân viên` nạp sẵn chỉ
        có `kenh.doc`, nên đúng những người từng là admin mới qua được.
        """
        return "kenh.sua" in self.quyen


@dataclass(frozen=True, slots=True)
class CreateAccountCommand:
    channel: Channel
    display_name: str
    external_account_id: str | None
    capabilities: Mapping[str, Any]
    metadata: Mapping[str, Any]
    credentials: Mapping[str, Any] | None = None


class AccountRepository(Protocol):
    async def find_by_external(
        self,
        channel: Channel,
        external_account_id: str | None,
    ) -> ChannelAccount | None: ...

    async def create(
        self,
        account: ChannelAccount,
        sealed: SealedCredential | None,
        *,
        actor_id: UUID,
    ) -> ChannelAccount: ...

    async def get(self, account_id: UUID) -> ChannelAccount | None: ...

    async def has_credentials(self, account_id: UUID) -> bool: ...

    async def store_credentials(
        self,
        account_id: UUID,
        sealed: SealedCredential,
        *,
        actor_id: UUID,
        trang_thai_moi: AccountStatus | None = None,
    ) -> None: ...

    async def update_status(
        self,
        account_id: UUID,
        status: AccountStatus,
        *,
        actor_id: UUID,
    ) -> ChannelAccount: ...


class ChannelAccountService:
    def __init__(self, repository: AccountRepository, vault: CredentialVault):
        self._repository = repository
        self._vault = vault

    @staticmethod
    def _require_admin(actor: AccountActor) -> None:
        if not actor.is_admin:
            raise AccountPermissionDenied("chỉ quản trị viên được thay đổi tài khoản kênh")

    async def create_account(
        self,
        command: CreateAccountCommand,
        *,
        actor: AccountActor,
    ) -> ChannelAccount:
        self._require_admin(actor)
        display_name = command.display_name.strip()
        if not display_name:
            raise ValueError("tên hiển thị tài khoản không được để trống")
        account_id = uuid4()
        external_id = (command.external_account_id or "").strip()
        if external_id:
            existing = await self._repository.find_by_external(
                command.channel,
                external_id,
            )
            if existing is not None:
                raise AccountAlreadyExists("tài khoản kênh này đã tồn tại")
        else:
            # Provider ID thường chỉ có sau OAuth/QR. Placeholder theo UUID
            # cho phép tạo nhiều connection session mà vẫn giữ unique index.
            external_id = f"pending:{account_id}"
        # Hạn mức gói kiểm SAU khi biết đây là tài khoản MỚI. Luồng đăng nhập
        # Meta bắt `AccountAlreadyExists` để rẽ sang nối lại tài khoản cũ —
        # việc không thêm kênh nào. Kiểm trước thì cửa hàng đã đầy kênh nhận
        # `VuotHanMuc` thay cho lỗi trùng, và không nối lại được chính Trang
        # của mình (trang kết quả báo "Đã nối 0 Trang" không lý do).
        from agent import goi_cuoc
        await goi_cuoc.kiem_them_kenh()
        account = ChannelAccount(
            id=account_id,
            channel=command.channel,
            display_name=display_name,
            external_account_id=external_id,
            status=AccountStatus.PENDING,
            capabilities=dict(command.capabilities),
            metadata=dict(kiem_metadata_khong_bi_mat(command.metadata)),
            is_legacy=False,
        )
        sealed = None
        if command.credentials:
            sealed = self._vault.encrypt(command.credentials, account_id=account.id)
        return await self._repository.create(
            account,
            sealed,
            actor_id=actor.user_id,
        )

    async def rotate_credentials(
        self,
        account_id: UUID,
        credentials: Mapping[str, Any],
        *,
        actor: AccountActor,
        trang_thai_moi: AccountStatus | None = None,
    ) -> None:
        """Thay credential; có `trang_thai_moi` thì cả hai cùng xong hoặc cùng không."""
        self._require_admin(actor)
        if await self._repository.get(account_id) is None:
            raise AccountNotFound("không tìm thấy tài khoản kênh")
        sealed = self._vault.encrypt(credentials, account_id=account_id)
        await self._repository.store_credentials(
            account_id,
            sealed,
            actor_id=actor.user_id,
            trang_thai_moi=trang_thai_moi,
        )
        for bao in _SAU_DOI_KHOA:
            bao(account_id)

    async def enable_account(
        self,
        account_id: UUID,
        *,
        actor: AccountActor,
    ) -> ChannelAccount:
        self._require_admin(actor)
        account = await self._repository.get(account_id)
        if account is None:
            raise AccountNotFound("không tìm thấy tài khoản kênh")
        if not await self._repository.has_credentials(account_id):
            raise AccountDisabled("tài khoản chưa có credential để kích hoạt")
        # BUG-TB-04: không đánh đồng thao tác bật tài khoản với xác thực kết nối thành công.
        if account.status in {AccountStatus.REAUTH_REQUIRED, AccountStatus.DEGRADED}:
            return account
        # Kênh đã tắt KHÔNG tính vào hạn mức gói (`goi_cuoc.dang_dung`), nên
        # bật lại nó là thêm một kênh — phải hỏi hạn mức như lúc tạo mới.
        # Không hỏi là có đường vượt gói: tắt A, tạo C, bật lại A. Kênh đang
        # chờ kích hoạt thì đã được đếm lúc tạo, không hỏi lần nữa; kênh cũ
        # (`is_legacy`) không nằm trong phép đếm nên cũng không hỏi.
        if account.status == AccountStatus.DISABLED and not account.is_legacy:
            from agent import goi_cuoc
            await goi_cuoc.kiem_them_kenh()
        target_status = AccountStatus.ACTIVE
        latest_health = getattr(self._repository, "latest_health", None)
        if account.status == AccountStatus.DISABLED and latest_health is not None:
            health = await latest_health(account_id)
            if isinstance(health, Mapping) and health.get("status") in {
                AccountStatus.REAUTH_REQUIRED.value,
                AccountStatus.DEGRADED.value,
            }:
                target_status = AccountStatus(str(health["status"]))
        return await self._repository.update_status(
            account_id,
            target_status,
            actor_id=actor.user_id,
        )

    async def disable_account(
        self,
        account_id: UUID,
        *,
        actor: AccountActor,
    ) -> ChannelAccount:
        self._require_admin(actor)
        if await self._repository.get(account_id) is None:
            raise AccountNotFound("không tìm thấy tài khoản kênh")
        return await self._repository.update_status(
            account_id,
            AccountStatus.DISABLED,
            actor_id=actor.user_id,
        )

    async def require_sendable(self, account_id: UUID) -> ChannelAccount:
        account = await self._repository.get(account_id)
        if account is None:
            raise AccountNotFound("không tìm thấy tài khoản kênh")
        if account.status not in {AccountStatus.ACTIVE, AccountStatus.DEGRADED}:
            raise AccountDisabled("tài khoản hiện không được phép gửi")
        if not await self._repository.has_credentials(account_id):
            raise AccountDisabled("tài khoản không có credential để gửi")
        return account
