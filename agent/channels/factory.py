"""Tạo adapter theo account; tuyệt đối không fallback khi ID sai."""
from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Protocol
from uuid import UUID

from agent.omnichannel.accounts.accounts import AccountStatus, Channel, ChannelAccount
from agent.omnichannel.accounts.bi_mat_may_chu import ThieuBiMatMayChu, bo_sung_bi_mat_may_chu

from agent.channels.base import ChannelAdapter
from agent.channels.messenger import FacebookAdapter, MessengerAdapter
from agent.channels.meta_channels import InstagramAdapter, WhatsAppAdapter
from agent.channels.telegram import TelegramAdapter
from agent.channels.zalo_oa import ZaloOAAdapter
from agent.channels.zalo_personal import ZaloPersonalAdapter
from agent.channels.webchat import WebchatAdapter


class AccountAdapterNotFound(RuntimeError):
    """Account không tồn tại, bị khóa hoặc chưa có connector an toàn."""


class AccountReader(Protocol):
    async def get(self, account_id: UUID) -> ChannelAccount | None: ...


class CredentialReader(Protocol):
    async def load(self, account_id: UUID) -> Mapping[str, Any] | None: ...


_LEGACY_ADAPTERS: dict[Channel, type[ChannelAdapter]] = {
    Channel.LEGACY_MESSENGER: MessengerAdapter,
}

_NATIVE_ADAPTERS: dict[Channel, type[ChannelAdapter]] = {
    Channel.FACEBOOK: FacebookAdapter,
    Channel.ZALO_OA: ZaloOAAdapter,
    Channel.INSTAGRAM: InstagramAdapter,
    Channel.WHATSAPP: WhatsAppAdapter,
    Channel.ZALO_PERSONAL: ZaloPersonalAdapter,
    Channel.WEBCHAT: WebchatAdapter,
    Channel.TELEGRAM: TelegramAdapter,
}


def dung_adapter_native(
    account: ChannelAccount,
    da_nap: Mapping[str, Any],
    kho_khoa: Any,
) -> ChannelAdapter:
    """
    Dựng adapter native từ tài khoản và khoá đã nạp. MỘT chỗ duy nhất.

    Đường gửi/nhận (`AccountAdapterFactory`) và nút "Kiểm tra kết nối"
    (`NativeVerificationAdapterFactory`) từng giữ HAI bản chép tay của đoạn
    này. Hai lần lệch nhau đã thành lỗi thật: bản xác minh quên bổ sung bí
    mật máy chủ (15.09.2026 — kênh đang chạy tốt bị báo Gián đoạn), và thiếu
    đường đọc lại khoá của Zalo OA. Kênh mới giờ chỉ cần thêm vào
    `_NATIVE_ADAPTERS`; test canh: test_telegram_noi_vao_he_thong.py.

    Ném `LookupError` khi kênh chưa có connector, `ThieuBiMatMayChu` khi
    thiếu bí mật của máy chủ — mỗi nơi gọi tự đổi sang lỗi của mình.
    """
    adapter_class = _NATIVE_ADAPTERS.get(account.channel)
    if adapter_class is None:
        raise LookupError("connector native của tài khoản này chưa được kích hoạt")
    credentials = dict(da_nap)
    credentials.setdefault("external_account_id", account.external_account_id)
    # Bí mật của MÁY CHỦ (sidecar) lấy từ .env, đè lên bản trong vault.
    # Xem agent/omnichannel/accounts/bi_mat_may_chu.py, mục "đè cả lúc đọc".
    credentials = bo_sung_bi_mat_may_chu(account.channel, credentials)
    kwargs: dict[str, Any] = {"account_id": account.id, "credentials": credentials}
    if account.channel == Channel.ZALO_OA:
        rotate = getattr(kho_khoa, "store_rotated", None)
        if rotate is not None:
            async def persist(payload: Mapping[str, Any]) -> None:
                await rotate(account.id, payload)

            kwargs["on_credentials_rotated"] = persist

        # ĐỌC LẠI KHO, KHÔNG CHỈ GHI VÀO KHO.
        #
        # Refresh token của Zalo chết ngay sau một lần dùng, và adapter
        # này bị CACHE trong `channels.get_for_account()`. Đường khác
        # xoay khoá (nút “Xác minh provider”, nối lại OAuth) là bản
        # trong bộ nhớ ở đây thành rác. Thiếu đường đọc lại thì nó chết
        # tới lúc khởi động lại tiến trình — xem
        # tests/unit/omnichannel/test_zalo_oa_token_chet.py.
        async def reload_credentials() -> Mapping[str, Any] | None:
            return await kho_khoa.load(account.id)

        kwargs["on_credentials_reload"] = reload_credentials
    return adapter_class(**kwargs)


class AccountAdapterFactory:
    """Ranh giới strangler: account cũ chạy được, account native fail closed."""

    def __init__(
        self,
        repository: AccountReader,
        credentials: CredentialReader | None = None,
    ):
        self._repository = repository
        self._credentials = credentials

    async def create(self, account_id: UUID) -> ChannelAdapter:
        account = await self._repository.get(account_id)
        if account is None:
            raise AccountAdapterNotFound("không tìm thấy tài khoản kênh")
        if account.status not in {AccountStatus.ACTIVE, AccountStatus.DEGRADED}:
            raise AccountAdapterNotFound("tài khoản kênh không hoạt động")
        if account.is_legacy:
            adapter_class = _LEGACY_ADAPTERS.get(account.channel)
            if adapter_class is None:
                raise AccountAdapterNotFound(
                    "connector legacy của tài khoản này không tồn tại"
                )
            return adapter_class(account_id=account.id)

        if account.channel not in _NATIVE_ADAPTERS:
            raise AccountAdapterNotFound(
                "connector native của tài khoản này chưa được kích hoạt"
            )
        if self._credentials is None:
            raise AccountAdapterNotFound("chưa cấu hình credential loader")
        loaded = await self._credentials.load(account.id)
        if not loaded:
            raise AccountAdapterNotFound("tài khoản native không có credential")
        try:
            return dung_adapter_native(account, loaded, self._credentials)
        except ThieuBiMatMayChu as exc:
            raise AccountAdapterNotFound(str(exc)) from exc
