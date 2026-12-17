"""Xác minh provider trước khi account được phép gửi/nhận production traffic."""
from __future__ import annotations

import inspect
import logging
from collections.abc import Callable
from typing import Any
from uuid import UUID

from agent.channels.base import ChannelAdapter, ConnectionCheck

from agent.omnichannel.accounts.account_service import AccountNotFound
from agent.omnichannel.accounts.accounts import AccountStatus, Channel, ChannelAccount
from agent.omnichannel.accounts.bi_mat_may_chu import bo_sung_bi_mat_may_chu

logger = logging.getLogger(__name__)


class NativeVerificationAdapterFactory:
    def __init__(self, credential_loader: Any) -> None:
        self._credential_loader = credential_loader

    async def __call__(self, account: ChannelAccount) -> ChannelAdapter:
        credentials = await self._credential_loader.load(account.id)
        if not credentials:
            raise RuntimeError("tài khoản chưa có credential")
        values = dict(credentials)
        values.setdefault("external_account_id", account.external_account_id)
        # Bí mật của MÁY CHỦ lấy từ `.env`, không tin bản trong vault.
        #
        # ĐO ĐƯỢC 15.09.2026. Đường này là chỗ DUY NHẤT dựng adapter mà quên
        # gọi hàm ấy, trong khi `_zalo_personal_adapter` (QR, khôi phục,
        # trạng thái) thì có. Hậu quả là một cặp kết quả mâu thuẫn trên cùng
        # một tài khoản Zalo cá nhân đang chạy tốt:
        #
        #   GET  .../zalo-personal/status  -> connected, own_id đúng
        #   POST .../verify                -> provider.unreachable,
        #                                     "Chữ ký sidecar không hợp lệ"
        #
        # Và `verify` ghi luôn `degraded` vào sức khoẻ kênh, nên dashboard
        # hiện Gián đoạn cho một kênh vẫn nhận tin bình thường. Đỏ giả thì
        # tệ hơn đỏ thật: người ta đi chữa thứ không hỏng, rồi thôi đọc bảng.
        #
        # Gọi cho MỌI kênh chứ không riêng Zalo cá nhân: hàm trả nguyên bản
        # với các kênh khác, nên đặt ở đây thì kênh sau có bí mật máy chủ
        # không phải nhớ thêm một dòng nào nữa.
        values = bo_sung_bi_mat_may_chu(account.channel, values)
        if account.channel == Channel.FACEBOOK:
            from agent.channels.messenger import FacebookAdapter
            return FacebookAdapter(account_id=account.id, credentials=values)
        if account.channel == Channel.INSTAGRAM:
            from agent.channels.meta_channels import InstagramAdapter
            return InstagramAdapter(account_id=account.id, credentials=values)
        if account.channel == Channel.WHATSAPP:
            from agent.channels.meta_channels import WhatsAppAdapter
            return WhatsAppAdapter(account_id=account.id, credentials=values)
        if account.channel == Channel.ZALO_PERSONAL:
            from agent.channels.zalo_personal import ZaloPersonalAdapter
            return ZaloPersonalAdapter(account_id=account.id, credentials=values)
        if account.channel == Channel.WEBCHAT:
            from agent.channels.webchat import WebchatAdapter
            return WebchatAdapter(account_id=account.id, credentials=values)
        if account.channel == Channel.ZALO_OA:
            from agent.channels.zalo_oa import ZaloOAAdapter

            async def persist(rotated) -> None:
                await self._credential_loader.store_rotated(account.id, rotated)

            # Nút “Xác minh provider” chính là đường hay xoay khoá nhất —
            # nên nó cũng phải biết đọc lại kho, không thì bấm hai lần sát
            # nhau là lần sau hỏng.
            async def reload_credentials():
                return await self._credential_loader.load(account.id)

            return ZaloOAAdapter(
                account_id=account.id,
                credentials=values,
                on_credentials_rotated=persist,
                on_credentials_reload=reload_credentials,
            )
        raise RuntimeError("connector này không hỗ trợ xác minh native")


class NativeConnectionVerifier:
    def __init__(
        self,
        repository: Any,
        adapter_factory: Callable[[ChannelAccount], ChannelAdapter | Any],
    ) -> None:
        self._repository = repository
        self._adapter_factory = adapter_factory

    async def verify(self, account_id: UUID, *, actor_id: UUID) -> ConnectionCheck:
        account = await self._repository.get(account_id)
        if account is None:
            raise AccountNotFound("không tìm thấy tài khoản kênh")
        adapter = None
        try:
            adapter = self._adapter_factory(account)
            if inspect.isawaitable(adapter):
                adapter = await adapter
            result = await adapter.verify_connection()
        except Exception as exc:  # provider/network failure becomes explicit health
            # Lỗi của CHÍNH bước dựng adapter (vault, thiếu credential) cũng
            # rơi vào đây và bị gọi là "unreachable" — ghi đủ lỗi để người
            # vận hành không đi kiểm mạng trong khi gốc là credential.
            logger.warning("xác minh tài khoản %s hỏng: %s: %s",
                           account_id, type(exc).__name__, exc)
            result = ConnectionCheck(
                False,
                "provider.unreachable",
                detail={"error_type": type(exc).__name__},
            )
        finally:
            close = getattr(adapter, "aclose", None) if adapter is not None else None
            if close is not None:
                await close()

        status = AccountStatus.ACTIVE if result.ok else (
            AccountStatus.REAUTH_REQUIRED
            if result.code in {"provider.unauthorized", "provider.token_expired"}
            else AccountStatus.DEGRADED
        )
        if result.ok and result.external_account_id:
            await self._repository.bind_external_identity(
                account_id,
                result.external_account_id,
                actor_id=actor_id,
            )
        await self._repository.record_health(
            account_id,
            status=status,
            code=result.code,
            detail=result.detail,
        )
        if account.status != status:
            await self._repository.update_status(
                account_id,
                status,
                actor_id=actor_id,
            )
        from agent import db as _db
        if getattr(_db, "_pool", None) is not None:
            from agent.operations import thong_bao_noi_bo

            if status == AccountStatus.REAUTH_REQUIRED:
                await thong_bao_noi_bo.bao_kenh_can_xac_thuc(
                    account_id,
                    ten_tai_khoan=account.display_name,
                    kenh=account.channel.value,
                    ly_do=str((result.detail or {}).get("message") or result.code or ""),
                )
            elif status == AccountStatus.ACTIVE:
                await thong_bao_noi_bo.ket_thuc_kenh_xac_thuc(None, account_id)
        return result
