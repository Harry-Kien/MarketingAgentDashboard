"""Instagram Messaging và WhatsApp Cloud native, account-scoped."""
from __future__ import annotations

from agent.security.so_bi_mat import bang_nhau
from agent.core.tls import ngu_canh_tls
from agent.channels.base import kha_nang

import hashlib
import hmac
import mimetypes
import os
from collections.abc import Mapping
from datetime import datetime, timezone
from typing import Any
from uuid import UUID

import httpx

from agent.config import settings
from agent.channels.base import (
    ChannelAdapter,
    ConnectionCheck,
    Delivery,
    InboundMessage,
    con_trong_cua_so,
)
from agent.channels.ly_do_loi import chi_tiet_loi


def _timestamp_ms(value: Any) -> datetime:
    try:
        number = float(value)
        if number > 10_000_000_000:
            number /= 1000
        return datetime.fromtimestamp(number, timezone.utc)
    except (TypeError, ValueError, OSError):
        return datetime.now(timezone.utc)


def _error_detail(response: httpx.Response) -> str:
    try:
        data = response.json()
        error = data.get("error") or data
        if isinstance(error, dict):
            return str(error.get("message") or error.get("code") or "provider error")[:200]
    except ValueError:
        pass
    return f"HTTP {response.status_code}"


# Nằm chung mảng `messages[]` của WhatsApp nhưng KHÔNG phải lời khách nói:
# thả cảm xúc lên một tin cũ, và thông báo hệ thống (khách đổi số…). Đưa
# vào hộp thư là mở lại hội thoại đã giải quyết và gọi agent trả lời một cái
# 👍. Danh sách ĐÓNG có chủ ý: loại nào không nằm ở đây đều được coi là tin
# của khách — Meta thêm loại mới thì nó hiện ra thay vì biến mất.
_WA_KHONG_PHAI_TIN_KHACH = frozenset({"reaction", "system"})

_WA_TEP = frozenset({"image", "video", "audio", "document", "sticker"})

_WA_CHUA_DOC_DUOC = "[Khách gửi một loại tin chưa đọc được]"


def _tu_dien(gia_tri: Any) -> Mapping[str, Any]:
    """Payload từ ngoài vào: chỗ lẽ ra là object mà không phải thì coi như rỗng,
    để một tin dị dạng không kéo rơi các tin lành chung webhook."""
    return gia_tri if isinstance(gia_tri, Mapping) else {}


def _chu(gia_tri: Any) -> str:
    return gia_tri.strip() if isinstance(gia_tri, str) else ""


def _la_toa_do(gia_tri: Any) -> bool:
    if isinstance(gia_tri, bool):
        return False
    return isinstance(gia_tri, (int, float)) or bool(_chu(gia_tri))


def _wa_chu_thay_the(kind: str, message: Mapping[str, Any]) -> str:
    """
    Một dòng chữ cho tin WhatsApp không mang chữ lẫn tệp.

    Cùng khuôn ngoặc vuông với `agent/channels/telegram.py`. Trước đây các
    loại này rơi vào `else: continue` không một dòng nhật ký: khách bấm nút
    trên tin mẫu hay gửi vị trí giao hàng, shop không thấy gì.

    Thiếu trường thì lui về câu chung chứ không ném và không in `None`.
    """
    if kind == "location":
        vi_tri = _tu_dien(message.get("location"))
        vi_do, kinh_do = vi_tri.get("latitude"), vi_tri.get("longitude")
        # Đủ cả hai, và đều là số hoặc chuỗi, mới in — "10.7, None" hay một
        # object lồng in thẳng ra trông như toạ độ thật.
        if not (_la_toa_do(vi_do) and _la_toa_do(kinh_do)):
            return "[Khách gửi vị trí — chưa đọc được toạ độ]"
        noi = ", ".join(x for x in (_chu(vi_tri.get("name")),
                                    _chu(vi_tri.get("address"))) if x)
        return f"[Khách gửi vị trí: {vi_do}, {kinh_do}" + (f" — {noi}]" if noi else "]")
    if kind == "interactive":
        tuong_tac = _tu_dien(message.get("interactive"))
        for khoa, nhan in (("button_reply", "bấm nút"), ("list_reply", "chọn mục")):
            tieu_de = _chu(_tu_dien(tuong_tac.get(khoa)).get("title"))
            if tieu_de:
                return f"[Khách {nhan}: {tieu_de}]"
        return "[Khách bấm một nút tương tác chưa đọc được]"
    if kind == "button":
        chu = _chu(_tu_dien(message.get("button")).get("text"))
        return f"[Khách bấm nút: {chu}]" if chu else "[Khách bấm một nút chưa đọc được]"
    if kind == "contacts":
        ds = message.get("contacts")
        ra = []
        for muc in ds if isinstance(ds, list) else []:
            muc = _tu_dien(muc)
            ten = _chu(_tu_dien(muc.get("name")).get("formatted_name"))
            so = muc.get("phones")
            so_dt = _chu(_tu_dien(so[0]).get("phone")) if isinstance(so, list) and so else ""
            if ten or so_dt:
                ra.append(f"{ten} {so_dt}".strip())
        return f"[Khách gửi danh bạ: {'; '.join(ra)}]" if ra else "[Khách gửi danh bạ]"
    if kind == "order":
        don = _tu_dien(message.get("order"))
        hang = don.get("product_items")
        # Chỉ báo SỐ mặt hàng: mã hàng ở đây là mã trong danh mục Meta, chưa
        # chắc khớp mã của shop — in ra là mời người trực lên đơn nhầm hàng.
        so_luong = f": {len(hang)} mặt hàng" if isinstance(hang, list) and hang else ""
        loi_nhan = _chu(don.get("text"))
        return ("[Khách gửi đơn đặt hàng từ danh mục WhatsApp" + so_luong
                + (f" — {loi_nhan}]" if loi_nhan else "]"))
    return _WA_CHUA_DOC_DUOC


class _MetaAdapter(ChannelAdapter):
    DUNG_LAI_KHI_DOI_KHOA = True

    def __init__(
        self,
        *,
        account_id: UUID,
        credentials: Mapping[str, Any],
        client: httpx.AsyncClient | None = None,
    ) -> None:
        super().__init__(account_id=account_id)
        creds = dict(credentials)
        self._access_token = str(creds.get("access_token") or "")
        self._app_secret = str(creds.get("app_secret") or "")
        self._verify_token = str(creds.get("verify_token") or "")
        self._window_hours = float(creds.get("window_hours") or 24)
        self._owns_client = client is None
        self._client = client or httpx.AsyncClient(
            verify=ngu_canh_tls(),
            base_url=str(
                creds.get("api_base") or settings.graph_base
            ).rstrip("/"),
            timeout=20,
        )

    def verify_signature(self, raw_body: bytes, signature: str) -> bool:
        if not self._app_secret or not signature:
            return False
        expected = "sha256=" + hmac.new(
            self._app_secret.encode(), raw_body, hashlib.sha256
        ).hexdigest()
        return bang_nhau(expected, signature)

    def verify_challenge(self, params) -> str | None:
        if (
            params.get("hub.mode") == "subscribe"
            and self._verify_token
            and params.get("hub.verify_token") == self._verify_token
        ):
            return params.get("hub.challenge")
        return None

    async def _post(self, path: str, body: Mapping[str, Any]) -> tuple[Delivery, dict]:
        if not self._access_token:
            return Delivery(False, "tài khoản Meta chưa có access token"), {}
        try:
            response = await self._client.post(
                path,
                headers={"Authorization": f"Bearer {self._access_token}"},
                json=dict(body),
            )
        except httpx.HTTPError as exc:
            return Delivery(False, f"{type(exc).__name__}: kết nối Meta lỗi"), {}
        if response.is_error:
            return Delivery(False, _error_detail(response)), {}
        try:
            data = response.json()
        except ValueError:
            return Delivery(False, "Meta trả response không phải JSON"), {}
        return Delivery(True), data

    async def verify_connection(self) -> ConnectionCheck:
        if not self._access_token:
            return ConnectionCheck(False, "provider.unauthorized")
        external_id = str(getattr(self, "_external_account_id", "") or "")
        target = "me" if not external_id or external_id.startswith("pending:") else external_id
        try:
            response = await self._client.get(
                f"/{target}",
                params={"fields": "id,name"},
                headers={"Authorization": f"Bearer {self._access_token}"},
            )
        except httpx.HTTPError as exc:
            return ConnectionCheck(False, "provider.unreachable", detail=chi_tiet_loi(exc))
        if response.status_code in {401, 403}:
            return ConnectionCheck(False, "provider.unauthorized")
        if response.is_error:
            return ConnectionCheck(False, "provider.rejected", detail={"http_status": response.status_code})
        try:
            data = response.json()
        except ValueError:
            return ConnectionCheck(False, "provider.invalid_response")
        verified_id = str(data.get("id") or "").strip()
        if not verified_id:
            return ConnectionCheck(False, "provider.identity_missing")
        return ConnectionCheck(
            True,
            "provider.ok",
            verified_id,
            {"name": str(data.get("name") or "")[:120]},
        )

    async def aclose(self) -> None:
        await self._client.aclose()


class InstagramAdapter(_MetaAdapter):
    name = "instagram"
    KHA_NANG_KENH = kha_nang(van_ban=True, nhan_anh=True, nhan_tep=True, gui_anh=True,
                             da_gui=True)

    def __init__(self, *, account_id: UUID, credentials, client=None) -> None:
        super().__init__(account_id=account_id, credentials=credentials, client=client)
        self._instagram_id = str(
            credentials.get("instagram_id") or credentials.get("external_account_id") or "me"
        )
        # Định danh dùng để LỌC webhook phải là thứ Meta đặt vào `entry.id`,
        # tức chính IG business ID. Trước đây trường này chỉ đọc
        # `external_account_id`, nên tài khoản khai bằng `instagram_id` có
        # định danh rỗng — và phép lọc cũ (fail-open) im lặng bỏ qua, khiến
        # adapter đọc luôn entry của tài khoản khác. Lấy cả hai khoá, và
        # KHÔNG nhận "me": đó là bí danh gọi API, không phải định danh.
        self._external_account_id = str(
            credentials.get("external_account_id")
            or credentials.get("instagram_id")
            or ""
        )
        self._public_media_base = str(credentials.get("public_media_base") or "")

    def parse(self, payload: dict) -> InboundMessage | None:
        messages = self.parse_nhieu(payload)
        return messages[0] if messages else None

    def parse_nhieu(self, payload: dict) -> list[InboundMessage]:
        if payload.get("object") != "instagram":
            return []
        # Chưa gắn định danh thì KHÔNG đọc gì, thay vì đọc tất cả.
        #
        # Một webhook Meta mang entry[] của nhiều tài khoản, và bộ điều phối
        # đưa cả payload cho từng adapter. Bỏ phép lọc khi thiếu định danh là
        # để adapter này nuốt tin của tài khoản khác — rồi trả lời khách từ
        # đúng tài khoản sai, mà không có gì lệch để ai nhận ra.
        if not self._external_account_id:
            return []
        result: list[InboundMessage] = []
        for entry in payload.get("entry") or []:
            if str(entry.get("id") or "") != self._external_account_id:
                continue
            for event in entry.get("messaging") or []:
                message = event.get("message") or {}
                sender = str((event.get("sender") or {}).get("id") or "")
                if not sender or message.get("is_echo"):
                    continue
                attachments = []
                for item in message.get("attachments") or []:
                    url = str((item.get("payload") or {}).get("url") or "")
                    if url:
                        attachments.append(
                            {
                                "loai": str(item.get("type") or "file"),
                                "url": url,
                                "goc": url,
                            }
                        )
                text = str(message.get("text") or "").strip()
                if not text and not attachments:
                    # Không có `mid` thì đây không phải tin (đã xem, thả tim…);
                    # `is_deleted` là khách thu hồi tin — cả hai không phải
                    # lời khách nói, bỏ qua là đúng.
                    if not message.get("mid") or message.get("is_deleted"):
                        continue
                    # Còn lại là TIN CỦA KHÁCH mà ta không đọc được: nhắc shop
                    # trong story, chia sẻ bài, loại Meta chưa mở cho API.
                    # KHÔNG `continue` — bỏ là khách chờ câu trả lời cho thứ
                    # không ai trong shop nhìn thấy, không một dòng nhật ký.
                    text = _WA_CHUA_DOC_DUOC
                mid = str(message.get("mid") or event.get("timestamp") or "")
                result.append(
                    InboundMessage(
                        account_id=self.account_id,
                        channel=self.name,
                        conversation_ref=sender,
                        customer_ref=sender,
                        customer_name="Khách Instagram",
                        text=text,
                        dedupe_key=f"{self.name}:{mid}",
                        received_at=_timestamp_ms(event.get("timestamp")),
                        attachments=attachments,
                        meta={"nen_tang_goc": "instagram"},
                    )
                )
        return result

    async def send_text(self, conversation_ref: str, text: str,
                        the: str | None = None) -> Delivery:
        body: dict = {"recipient": {"id": conversation_ref}, "message": {"text": text}}
        if the:
            # Instagram nhận cùng thẻ HUMAN_AGENT như Messenger — xem
            # agent/omnichannel/outbox/cua_so_gui.py.
            body.update(messaging_type="MESSAGE_TAG", tag=the)
        delivery, data = await self._post(f"/{self._instagram_id}/messages", body)
        if delivery.ok:
            return Delivery(True, provider_message_id=str(data.get("message_id") or ""))
        return delivery

    async def send_file(self, conversation_ref: str, path: str, caption: str = "",
                        the: str | None = None) -> Delivery:
        if not self._public_media_base:
            return Delivery(False, "Instagram cần public_media_base để gửi tệp")
        url = self._public_media_base.rstrip("/") + "/" + path.replace("\\", "/").lstrip("/")
        if caption:
            caption_result = await self.send_text(conversation_ref, caption, the=the)
            if not caption_result.ok:
                return caption_result
        delivery, data = await self._post(
            f"/{self._instagram_id}/messages",
            {
                "recipient": {"id": conversation_ref},
                "message": {
                    "attachment": {"type": "image", "payload": {"url": url}}
                },
            },
        )
        if delivery.ok:
            return Delivery(True, provider_message_id=str(data.get("message_id") or ""))
        return delivery

    async def can_send_now(self, conversation_ref: str) -> bool:
        return await con_trong_cua_so(
            self.name,
            conversation_ref,
            self._window_hours,
            account_id=self.account_id,
        )


class WhatsAppAdapter(_MetaAdapter):
    name = "whatsapp"
    KHA_NANG_KENH = kha_nang(van_ban=True, nhan_anh=True, nhan_tep=True, gui_anh=True,
                             gui_tep=True, da_gui=True)

    def __init__(self, *, account_id: UUID, credentials, client=None) -> None:
        super().__init__(account_id=account_id, credentials=credentials, client=client)
        self._phone_number_id = str(credentials.get("phone_number_id") or "")
        if not self._phone_number_id:
            self._phone_number_id = str(credentials.get("external_account_id") or "")
        self._external_account_id = self._phone_number_id

    def parse(self, payload: dict) -> InboundMessage | None:
        messages = self.parse_nhieu(payload)
        return messages[0] if messages else None

    def parse_nhieu(self, payload: dict) -> list[InboundMessage]:
        if payload.get("object") != "whatsapp_business_account":
            return []
        # Fail closed — xem chú thích cùng lý do ở InstagramAdapter.parse_nhieu.
        if not self._phone_number_id:
            return []
        result: list[InboundMessage] = []
        for entry in payload.get("entry") or []:
            for change in entry.get("changes") or []:
                value = change.get("value") or {}
                metadata = value.get("metadata") or {}
                if (
                    str(metadata.get("phone_number_id") or "")
                    != self._phone_number_id
                ):
                    continue
                names = {
                    str(contact.get("wa_id") or ""): str(
                        (contact.get("profile") or {}).get("name") or "Khách WhatsApp"
                    )
                    for contact in value.get("contacts") or []
                }
                for message in value.get("messages") or []:
                    sender = str(message.get("from") or "")
                    message_id = str(message.get("id") or "")
                    if not sender or not message_id:
                        continue
                    kind = str(message.get("type") or "")
                    if kind in _WA_KHONG_PHAI_TIN_KHACH:
                        continue
                    text = ""
                    attachments = []
                    if kind == "text":
                        text = str(_tu_dien(message.get("text")).get("body") or "")
                    elif kind in _WA_TEP:
                        media = _tu_dien(message.get(kind))
                        text = str(media.get("caption") or "")
                        attachments.append(
                            {
                                "loai": kind,
                                "provider_media_id": str(media.get("id") or ""),
                                "mime_type": str(media.get("mime_type") or ""),
                            }
                        )
                    if not text.strip() and not attachments:
                        # KHÔNG `continue`. Đây là tin của khách (có người
                        # gửi, có id) mà ta không đọc được nội dung; bỏ là
                        # khách chờ câu trả lời cho thứ không ai thấy.
                        text = _wa_chu_thay_the(kind, message)
                    result.append(
                        InboundMessage(
                            account_id=self.account_id,
                            channel=self.name,
                            conversation_ref=sender,
                            customer_ref=sender,
                            customer_name=names.get(sender, "Khách WhatsApp"),
                            text=text,
                            dedupe_key=f"{self.name}:{message_id}",
                            received_at=_timestamp_ms(message.get("timestamp")),
                            attachments=attachments,
                            meta={"nen_tang_goc": "whatsapp"},
                        )
                    )
        return result

    async def nguon_tai_media(self, tep: dict) -> tuple[str, dict[str, str]] | None:
        """
        WhatsApp chỉ gửi `provider_media_id`: hỏi Graph lấy URL rồi mới tải.

        URL Graph trả về sống ~5 phút và ĐÒI token khi tải — nên trả kèm
        header, và worker media hỏi lại mỗi lần thử chứ không lưu URL này.
        """
        media_id = str(tep.get("provider_media_id") or "").strip()
        if not media_id or not self._access_token:
            return None
        hdr = {"Authorization": f"Bearer {self._access_token}"}
        try:
            r = await self._client.get(f"/{media_id}", headers=hdr)
        except httpx.HTTPError:
            return None
        if r.is_error:
            return None
        try:
            url = str((r.json() or {}).get("url") or "")
        except ValueError:
            return None
        return (url, hdr) if url else None

    async def send_text(self, conversation_ref: str, text: str) -> Delivery:
        delivery, data = await self._post(
            f"/{self._phone_number_id}/messages",
            {
                "messaging_product": "whatsapp",
                "recipient_type": "individual",
                "to": conversation_ref,
                "type": "text",
                "text": {"preview_url": False, "body": text},
            },
        )
        if delivery.ok:
            provider_id = str(((data.get("messages") or [{}])[0]).get("id") or "")
            return Delivery(True, provider_message_id=provider_id)
        return delivery

    async def send_file(self, conversation_ref: str, path: str, caption: str = "") -> Delivery:
        if not os.path.isfile(path):
            return Delivery(False, "không tìm thấy tệp outbound")
        mime = mimetypes.guess_type(path)[0] or "application/octet-stream"
        kind = "image" if mime.startswith("image/") else "document"
        try:
            with open(path, "rb") as handle:
                upload = await self._client.post(
                    f"/{self._phone_number_id}/media",
                    headers={"Authorization": f"Bearer {self._access_token}"},
                    data={"messaging_product": "whatsapp"},
                    files={"file": (os.path.basename(path), handle, mime)},
                )
        except (OSError, httpx.HTTPError) as exc:
            return Delivery(False, f"{type(exc).__name__}: tải tệp WhatsApp lỗi")
        if upload.is_error:
            return Delivery(False, _error_detail(upload))
        media_id = str(upload.json().get("id") or "")
        if not media_id:
            return Delivery(False, "WhatsApp không trả media id")
        media: dict[str, Any] = {"id": media_id}
        if caption:
            media["caption"] = caption
        delivery, data = await self._post(
            f"/{self._phone_number_id}/messages",
            {
                "messaging_product": "whatsapp",
                "to": conversation_ref,
                "type": kind,
                kind: media,
            },
        )
        if delivery.ok:
            provider_id = str(((data.get("messages") or [{}])[0]).get("id") or "")
            return Delivery(True, provider_message_id=provider_id)
        return delivery

    async def can_send_now(self, conversation_ref: str) -> bool:
        return await con_trong_cua_so(
            self.name,
            conversation_ref,
            self._window_hours,
            account_id=self.account_id,
        )
