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

logger = logging.getLogger(__name__)


class NativeVerificationAdapterFactory:
    def __init__(self, credential_loader: Any) -> None:
        self._credential_loader = credential_loader

    async def __call__(self, account: ChannelAccount) -> ChannelAdapter:
        credentials = await self._credential_loader.load(account.id)
        if not credentials:
            raise RuntimeError("tài khoản chưa có credential")
        # Dựng bằng ĐÚNG hàm của đường gửi/nhận, không chép lại danh sách kênh.
        #
        # ĐO ĐƯỢC 15.09.2026. Bản chép tay ở đây từng quên bổ sung bí mật máy
        # chủ, trong khi `_zalo_personal_adapter` (QR, khôi phục, trạng thái)
        # thì có. Hậu quả là một cặp kết quả mâu thuẫn trên cùng một tài
        # khoản Zalo cá nhân đang chạy tốt:
        #
        #   GET  .../zalo-personal/status  -> connected, own_id đúng
        #   POST .../verify                -> provider.unreachable,
        #                                     "Chữ ký sidecar không hợp lệ"
        #
        # Và `verify` ghi luôn `degraded` vào sức khoẻ kênh, nên dashboard
        # hiện Gián đoạn cho một kênh vẫn nhận tin bình thường. Đỏ giả thì
        # tệ hơn đỏ thật: người ta đi chữa thứ không hỏng, rồi thôi đọc bảng.
        #
        # Nhập trễ: `agent.channels` nhập ngược gói này lúc khởi tạo.
        from agent.channels.factory import dung_adapter_native

        try:
            return dung_adapter_native(account, credentials, self._credential_loader)
        except LookupError:
            raise RuntimeError("connector này không hỗ trợ xác minh native") from None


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
        health_code = result.code
        # Zalo cá nhân đã xác nhận hết phiên (`reauth_required`): bấm Kiểm tra kết nối
        # khi sidecar chỉ báo chưa nối (`provider.not_connected`) không được hạ nhầm
        # về `degraded` làm ẩn nút Quét QR. Chỉ đổi khi đã `active` hoặc sidecar mất kết nối.
        if (
            account.channel == Channel.ZALO_PERSONAL
            and account.status == AccountStatus.REAUTH_REQUIRED
            and not result.ok
            and result.code == "provider.not_connected"
        ):
            status = AccountStatus.REAUTH_REQUIRED
            health_code = "zalo_personal.can_quet_lai"
        if result.ok and result.external_account_id:
            await self._repository.bind_external_identity(
                account_id,
                result.external_account_id,
                actor_id=actor_id,
            )
        await self._repository.record_health(
            account_id,
            status=status,
            code=health_code,
            detail=result.detail,
        )
        # Kênh ĐÃ TẮT thì chỉ ghi kết quả đo, KHÔNG đổi trạng thái. Kiểm tra
        # kết nối là phép đo chứ không phải lệnh bật: đổi trạng thái ở đây là
        # kênh quản trị đã tắt chạy lại sau một cú bấm "Kiểm tra", và hạn mức
        # gói vượt được bằng tắt A → tạo C → kiểm tra A — đường Bật
        # (`enable_account`) có hỏi hạn mức, đường này thì không. Kết quả đo
        # không mất: `enable_account` đọc `latest_health` lúc bật lại.
        #
        # Chốt "trừ khi đã tắt" nằm trong câu UPDATE của kho, không so ở đây:
        # `account` là bản đọc TRƯỚC lúc gọi ra nhà cung cấp, quản trị có thể
        # đã bấm Tắt trong mấy giây ấy.
        if account.status != status:
            await self._repository.update_status_tru_khi_da_tat(
                account_id,
                status,
                actor_id=actor_id,
            )
        from agent import db as _db
        if getattr(_db, "_pool", None) is not None:
            from agent.omnichannel.accounts import giai_thich_loi_kenh
            from agent.operations import thong_bao_noi_bo

            if status == AccountStatus.REAUTH_REQUIRED:
                # Thân chuông là LỜI, mã đứng cuối. Trước đây nó là nguyên cái
                # mã (`provider.unauthorized`): nhân viên trực thấy chuông mà
                # không biết bấm gì, kênh cứ thế nằm chết.
                await thong_bao_noi_bo.bao_kenh_can_xac_thuc(
                    account_id,
                    ten_tai_khoan=account.display_name,
                    kenh=account.channel.value,
                    ly_do=giai_thich_loi_kenh.cau_cho_nguoi(
                        health_code, kenh=account.channel.value,
                        ly_do=(result.detail or {}).get("message")),
                )
            elif status == AccountStatus.ACTIVE:
                await thong_bao_noi_bo.ket_thuc_kenh_xac_thuc(None, account_id)
        return result
