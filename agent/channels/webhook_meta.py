"""
Phân phối webhook Meta native: payload -> đúng tài khoản -> tin đã xác minh.

Nằm ở tầng kênh, không ở tầng API: lệnh khai callback (`webhook_app_meta`)
cũng cần danh sách verify token từ đây, và tầng kênh không được nhập ngược
tầng API. Route HTTP vẫn ở `agent/api/integrations/native_webhooks.py`.
"""
from __future__ import annotations

import logging
from typing import Any, Protocol
from uuid import UUID

from fastapi import HTTPException

from agent.channels.factory import AccountAdapterFactory
from agent.channels.ten_khach import lam_giau_ten
from agent.config import settings
from agent.omnichannel.accounts.account_repository import PostgresAccountRepository
from agent.omnichannel.accounts.accounts import Channel, ChannelAccount
from agent.omnichannel.accounts.credential_loader import VaultCredentialLoader
from agent.security.credential_vault import CredentialVault, parse_master_keys

logger = logging.getLogger(__name__)


class AccountLookup(Protocol):
    async def get(self, account_id: UUID) -> ChannelAccount | None: ...

    async def find_active_by_external_ids(
        self, channel: Channel, external_ids: set[str]
    ) -> list[ChannelAccount]: ...

    async def list_active_by_channel(self, channel: Channel) -> list[ChannelAccount]: ...


class AdapterFactory(Protocol):
    async def create(self, account_id): ...


def extract_meta_targets(payload: dict) -> tuple[Channel, set[str]]:
    object_name = str(payload.get("object") or "")
    if object_name == "page":
        return Channel.FACEBOOK, {
            str(entry.get("id"))
            for entry in (payload.get("entry") or [])
            if entry.get("id")
        }
    if object_name == "instagram":
        return Channel.INSTAGRAM, {
            str(entry.get("id"))
            for entry in (payload.get("entry") or [])
            if entry.get("id")
        }
    if object_name == "whatsapp_business_account":
        identities: set[str] = set()
        for entry in payload.get("entry") or []:
            for change in entry.get("changes") or []:
                phone_id = str(
                    ((change.get("value") or {}).get("metadata") or {}).get(
                        "phone_number_id"
                    )
                    or ""
                )
                if phone_id:
                    identities.add(phone_id)
        return Channel.WHATSAPP, identities
    raise HTTPException(422, "Loại webhook Meta không được hỗ trợ")


class MetaWebhookDispatcher:
    def __init__(self, accounts: AccountLookup, factory: AdapterFactory) -> None:
        self._accounts = accounts
        self._factory = factory
        # Sự kiện đổi quyền hội thoại (Handover Protocol) đọc được ở lần
        # dispatch gần nhất: [(account_id, {"khach", "loai", "ve_tay_ta"})].
        #
        # VÌ SAO: đường native trước đây chỉ đọc TIN, bỏ qua sự kiện bàn
        # giao — nhân viên bấm "Xong" trong Page Inbox, Meta trả quyền về,
        # không ai nghe, hội thoại kẹt `human` vĩnh viễn. Trả kèm qua thuộc
        # tính (dispatcher dựng mới mỗi request) để giữ nguyên chữ ký
        # `dispatch() -> list[tin]` mà các chỗ gọi khác đang dùng.
        self.ban_giao: list[tuple[Any, dict]] = []

    def _gom_ban_giao(self, adapter, payload: dict) -> None:
        doc = getattr(adapter, "doc_ban_giao", None)
        if doc is None:
            return              # Instagram/WhatsApp: không có Handover ở đây
        for bg in doc(payload):
            self.ban_giao.append((adapter.account_id, bg))

    async def dispatch(
        self,
        *,
        raw_body: bytes,
        signature: str,
        payload: dict,
    ) -> list:
        channel, identities = extract_meta_targets(payload)
        if not identities:
            raise HTTPException(422, "Webhook Meta không có account identity")
        accounts = await self._accounts.find_active_by_external_ids(
            channel, identities
        )
        if not accounts:
            raise HTTPException(404, "Không tìm thấy tài khoản nhận webhook")

        adapters = [await self._factory.create(account.id) for account in accounts]
        if any(
            not getattr(adapter, "verify_signature", lambda *_: False)(
                raw_body, signature
            )
            for adapter in adapters
        ):
            raise HTTPException(401, "Chữ ký webhook Meta không hợp lệ")

        messages = []
        self.ban_giao = []
        for adapter in adapters:
            self._gom_ban_giao(adapter, payload)
            phan = adapter.parse_nhieu(payload)
            await self._lam_giau_ten(adapter, phan)
            messages.extend(phan)
        return messages

    @staticmethod
    async def _lam_giau_ten(adapter, messages: list) -> None:
        """Uỷ quyền sang bản dùng chung — xem agent/channels/ten_khach.py.

        Giữ lại tên cũ để các ca kiểm và mã gọi sẵn không phải đổi.
        """
        await lam_giau_ten(adapter, messages)

    async def verify_tokens_dang_dung(self) -> set[str]:
        """
        Mọi verify token của tài khoản Meta đang hoạt động.

        Đọc từ vault chứ không từ `.env`: credential nằm theo từng tài khoản,
        và đường native không đọc `.env` — trộn hai nguồn là lúc nào đó chúng
        lệch nhau mà không ai biết.
        """
        ra: set[str] = set()
        for kenh in (Channel.FACEBOOK, Channel.INSTAGRAM, Channel.WHATSAPP):
            for account in await self._accounts.list_active_by_channel(kenh):
                try:
                    adapter = await self._factory.create(account.id)
                except Exception as exc:  # noqa: BLE001 — một tài khoản hỏng không chặn phần còn lại
                    # Không ghi thì verify token của tài khoản này lặng lẽ
                    # biến mất: Meta báo "verify failed", không ai thấy gốc.
                    logger.warning("verify token: không dựng được adapter %s (%s)",
                                   account.id, type(exc).__name__)
                    continue
                token = str(getattr(adapter, "_verify_token", "") or "")
                if token:
                    ra.add(token)
        return ra

    async def verify_account_challenge(
        self,
        account_id: UUID,
        params: dict[str, str],
    ) -> str:
        account = await self._accounts.get(account_id)
        if account is None or account.status.value not in {"active", "degraded"}:
            raise HTTPException(404, "Không tìm thấy tài khoản Meta hoạt động")
        if account.channel not in {
            Channel.FACEBOOK,
            Channel.INSTAGRAM,
            Channel.WHATSAPP,
        }:
            raise HTTPException(422, "Tài khoản không thuộc kênh Meta")
        adapter = await self._factory.create(account_id)
        challenge = getattr(adapter, "verify_challenge", lambda *_: None)(params)
        if challenge is None:
            raise HTTPException(403, "Verify token Meta không hợp lệ")
        return str(challenge)

    async def dispatch_account(
        self,
        *,
        account_id: UUID,
        raw_body: bytes,
        signature: str,
        payload: dict,
    ) -> list:
        account = await self._accounts.get(account_id)
        if account is None or account.status.value not in {"active", "degraded"}:
            raise HTTPException(404, "Không tìm thấy tài khoản Meta hoạt động")
        channel, identities = extract_meta_targets(payload)
        if channel != account.channel or account.external_account_id not in identities:
            raise HTTPException(422, "Payload không thuộc tài khoản Meta trên URL")
        adapter = await self._factory.create(account_id)
        if not getattr(adapter, "verify_signature", lambda *_: False)(
            raw_body, signature
        ):
            raise HTTPException(401, "Chữ ký webhook Meta không hợp lệ")
        self.ban_giao = []
        self._gom_ban_giao(adapter, payload)
        return adapter.parse_nhieu(payload)


def _dispatcher() -> MetaWebhookDispatcher:
    try:
        vault = CredentialVault(
            parse_master_keys(settings.credential_master_keys),
            active_version=settings.credential_active_key_version,
        )
    except ValueError as exc:
        raise HTTPException(503, "Kho credential native chưa sẵn sàng") from exc
    repository = PostgresAccountRepository()
    return MetaWebhookDispatcher(
        repository,
        AccountAdapterFactory(
            repository,
            VaultCredentialLoader(repository, vault),
        ),
    )
