"""Zalo cá nhân native qua sidecar Node được cách ly và ký HMAC."""
from __future__ import annotations

from agent.core.tls import ngu_canh_tls
from agent.channels.base import kha_nang

import hashlib
import hmac
import json
import logging
import secrets
import time
from collections.abc import Mapping
from datetime import datetime, timezone
from typing import Any
from uuid import UUID

import httpx

from agent.channels.base import (THREAD_NHOM, THREAD_RIENG, ChannelAdapter,
                                 ConnectionCheck, Delivery, InboundMessage,
                                 la_ref_nhom, ref_nhom)
from agent.channels.ten_khach import ten_nhom_du_phong
from agent.channels.ly_do_loi import chi_tiet_loi

log = logging.getLogger("agent.zalo_personal")

# Loại thread phía Zalo: 0 nhắn riêng một người, 1 nhóm. Hằng số nằm ở
# `base` (lớp trên cũng cần nhận ra nhóm); `THREAD_NHOM` vẫn import được từ
# đây cho chỗ gọi cũ.


def _so_nguyen(gia_tri: Any) -> int:
    try:
        return int(gia_tri or 0)
    except (TypeError, ValueError):
        return THREAD_RIENG


def ly_do_bo_qua(payload: Mapping[str, Any]) -> dict[str, Any]:
    """
    VÌ SAO `parse()` bỏ một callback `message` — để GHI LẠI, không bỏ câm.

    Lỗi số 1 lịch sử repo là "bộ đọc webhook bỏ tin chỉ có ảnh" — và nó
    quay lại y hệt ở Zalo cá nhân: sidecar không đọc ảnh, parse trả None,
    webhook trả `skipped` không một dòng nhật ký. 80 tin, 0 tệp, không ai
    biết. Không ghi nội dung tin (đó là lời khách), chỉ ghi hình dạng của nó.
    """
    message = payload.get("message") or {}
    if not isinstance(message, Mapping):
        return {"ly_do": "message_khong_phai_object"}
    co_thread = bool(message.get("thread_id"))
    co_msg_id = bool(message.get("msg_id"))
    if not co_thread or not co_msg_id:
        ly_do = "thieu_thread_id_hoac_msg_id"
    else:
        ly_do = "khong_co_chu_va_khong_co_tep"
    return {
        "ly_do": ly_do,
        "msg_type": str(message.get("msg_type") or "")[:60],
        "co_thread_id": co_thread,
        "co_msg_id": co_msg_id,
        "so_tep_tho": len(message.get("attachments") or []),
    }


def _received_at(value: Any) -> datetime:
    try:
        number = float(value)
        if number > 10_000_000_000:
            number /= 1000
        return datetime.fromtimestamp(number, timezone.utc)
    except (TypeError, ValueError, OSError):
        return datetime.now(timezone.utc)


def _kem_boi_canh(
    delivery: Delivery, thread_id: str, loai: int, do_dai: int
) -> Delivery:
    """
    Gắn bối cảnh vào lý do gửi hỏng.

    VÌ SAO: Zalo trả về những câu như "Tham số không hợp lệ" — đúng ngữ
    pháp và vô dụng, vì nó không nói THAM SỐ NÀO. Một job đã chết trong
    outbox với đúng câu đó, và truy ra nguyên nhân mất nhiều thời gian hơn
    hẳn mức đáng phải mất.

    Ba thứ dưới đây là ba nghi phạm thường gặp, và in kèm chúng không tốn
    gì. KHÔNG in nội dung tin nhắn: nhật ký lỗi không phải chỗ chứa lời
    khách, chỉ in độ dài là đủ để loại trừ nghi phạm "tin quá dài".
    """
    return Delivery(
        False,
        f"{delivery.detail} "
        f"[thread_id={thread_id!r} thread_type={loai} do_dai={do_dai}]"[:400],
    )


class ZaloPersonalAdapter(ChannelAdapter):
    name = "zalo_personal"
    KHA_NANG_KENH = kha_nang(van_ban=True, nhan_anh=True, nhan_tep=True, gui_anh=True,
                             gui_tep=True, da_gui=True)

    def __init__(
        self,
        *,
        account_id: UUID,
        credentials: Mapping[str, Any],
        client: httpx.AsyncClient | None = None,
    ) -> None:
        super().__init__(account_id=account_id)
        # Loại thread của từng hội thoại, nhớ lại từ tin ĐẾN.
        #
        # VÌ SAO CẦN: Zalo phân biệt nhắn cho MỘT NGƯỜI (type 0) với nhắn
        # vào NHÓM (type 1). `parse()` đã đọc đúng giá trị này từ lâu và cất
        # vào `meta`, nhưng `send_text`/`send_file` lại gán cứng 0 — nên mọi
        # câu trả lời vào nhóm đều gửi sai loại và bị Zalo từ chối với
        # "Tham số không hợp lệ", một câu không nói được tham số nào sai.
        #
        # Adapter cũ (đã gỡ) mang đúng `threadType` đi; bản native
        # này đánh rơi nó.
        #
        # ĐÂY CHỈ LÀ BỘ ĐỆM. Nguồn thật là cột `conversations.thread_type`
        # (migration 0042), ghi lúc ingest. Vì sao: adapter ĐỌC tin đến là
        # một instance tạm dựng trong webhook rồi đóng; adapter GỬI là
        # instance khác nằm trong cache của registry — RAM của cái này
        # không bao giờ tới cái kia, nên bản chỉ-nhớ-trong-RAM trước đây
        # luôn gửi 0 (và test của nó xanh giả vì dùng chung một instance).
        self._loai_thread: dict[str, int] = {}
        self._secret = str(credentials.get("sidecar_secret") or "")
        self._owns_client = client is None
        self._client = client or httpx.AsyncClient(
            verify=ngu_canh_tls(),
            base_url=str(
                credentials.get("sidecar_url") or "http://127.0.0.1:3210"
            ).rstrip("/"),
            timeout=30,
        )

    def parse(self, payload: dict) -> InboundMessage | None:
        if payload.get("event") != "message":
            return None
        message = payload.get("message") or {}
        thread_id = str(message.get("thread_id") or "")
        sender_id = str(message.get("sender_id") or thread_id)
        msg_id = str(message.get("msg_id") or "")
        if not thread_id or not msg_id:
            return None
        attachments = []
        for raw in message.get("attachments") or []:
            url = str(raw.get("url") or "")
            if not url:
                continue
            tep: dict[str, Any] = {
                "loai": str(raw.get("type") or "file"),
                "url": url,
                "goc": url,
                "mime_type": str(raw.get("mime_type") or ""),
            }
            # Tên và cỡ tệp (share.file): nhân viên cần biết khách gửi gì
            # trước khi bấm tải, và `normalize_attachment` đọc `size`.
            if raw.get("name"):
                tep["ten"] = str(raw["name"])[:255]
            if raw.get("size"):
                tep["size"] = raw["size"]
            attachments.append(tep)
        text = str(message.get("text") or "").strip()
        if not text and not attachments:
            return None
        loai = _so_nguyen(message.get("thread_type"))
        # Sidecar mới khai `is_group`; sidecar cũ chỉ có `thread_type` — nhận
        # cả hai, vì sidecar là tiến trình riêng và có thể chạy bản cũ hơn app.
        la_nhom = bool(message.get("is_group")) or loai == THREAD_NHOM
        if la_nhom:
            loai = THREAD_NHOM
        ten_nguoi_gui = str(message.get("sender_name") or "").strip()
        if la_nhom:
            # Danh tính của hội thoại nhóm là NHÓM, không phải người vừa gõ.
            #
            # Bản trước lấy người gửi: hội thoại nhóm mang tên người nói sau
            # cùng, bị gắn vào contact của cuộc nhắn riêng với người đó, và
            # trí nhớ agent về khách ấy (khoá theo `customer_ref`) bị đọc vào
            # câu trả lời trong nhóm — lộ chuyện riêng của một người ra cả
            # nhóm — rồi chuyện phiếm trong nhóm lại ghi vào hồ sơ của họ.
            customer_ref = ref_nhom(thread_id)
            customer_name = (str(message.get("group_name") or "").strip()
                             or ten_nhom_du_phong(thread_id))
            # Tin nhóm không có người gửi thì để trống, KHÔNG lấy id nhóm làm
            # người gửi như tin riêng — nhóm không gõ được tin.
            sender_id = str(message.get("sender_id") or "")
        else:
            customer_ref = sender_id
            customer_name = ten_nguoi_gui or "Khách Zalo"
        # Nhớ loại thread NGAY khi đọc tin đến, để câu trả lời đi ra đúng
        # loại. Ghi ở đây chứ không ghi ở tầng trên vì đây là chỗ duy nhất
        # còn nhìn thấy payload gốc của sidecar.
        self._loai_thread[thread_id] = loai
        return InboundMessage(
            account_id=self.account_id,
            channel=self.name,
            conversation_ref=thread_id,
            customer_ref=customer_ref,
            customer_name=customer_name,
            text=text,
            dedupe_key=f"{self.name}:{msg_id}",
            received_at=_received_at(message.get("timestamp")),
            attachments=attachments,
            meta={
                "nen_tang_goc": "zalo_personal",
                "thread_type": loai,
            },
            la_nhom=la_nhom,
            sender_ref=sender_id,
            sender_name=ten_nguoi_gui,
        )

    async def _request(self, action: str, payload: Mapping[str, Any]) -> tuple[Delivery, dict]:
        if not self._secret:
            return Delivery(False, "sidecar secret chưa được cấu hình"), {}
        path = f"/v1/accounts/{self.account_id}/{action}"
        body = json.dumps(
            dict(payload), ensure_ascii=False, separators=(",", ":"), sort_keys=True
        ).encode()
        timestamp = str(int(time.time()))
        nonce = secrets.token_urlsafe(16)
        canonical = b".".join(
            [
                timestamp.encode(),
                nonce.encode(),
                b"POST",
                path.encode(),
                body,
            ]
        )
        signature = "sha256=" + hmac.new(
            self._secret.encode(), canonical, hashlib.sha256
        ).hexdigest()
        try:
            response = await self._client.post(
                path,
                content=body,
                headers={
                    "content-type": "application/json",
                    "x-sidecar-timestamp": timestamp,
                    "x-sidecar-nonce": nonce,
                    "x-sidecar-signature": signature,
                },
            )
        except httpx.HTTPError as exc:
            return Delivery(False, f"{type(exc).__name__}: sidecar không phản hồi"), {}
        try:
            data = response.json()
        except ValueError:
            return Delivery(False, f"sidecar HTTP {response.status_code}"), {}
        if response.is_error or not data.get("ok"):
            return Delivery(False, str(data.get("error") or "sidecar từ chối")[:200]), data
        return Delivery(True), data

    async def _loai(self, conversation_ref: str) -> int:
        """
        Loại thread của hội thoại: bộ đệm, rồi CSDL, mặc định 0 (nhắn riêng).

        Đọc CSDL hỏng thì lùi về 0 NHƯNG ghi log: gửi sai loại vào nhóm thì
        Zalo từ chối "Tham số không hợp lệ" — job hỏng có dấu vết, còn lỗi
        đọc này phải để lại dấu vết riêng để không ai phải đoán.

        `thread_type` rỗng (hội thoại có trước migration 0042 mà backfill
        không với tới — nó dựa vào `tin_vao`, chỉ giữ 3 ngày) thì suy từ
        danh tính: hội thoại nhóm có `customer_ref` dạng `group:` (hoặc, ở
        dữ liệu cũ, là id NGƯỜI GỬI — khác id thread; nhắn riêng thì thread
        chính là người kia). Bản trước mặc định 0 ở đây, và câu trả lời của
        nhân viên vào nhóm chết trong outbox với "Tham số không hợp lệ".
        """
        if conversation_ref in self._loai_thread:
            return self._loai_thread[conversation_ref]
        try:
            from agent import db

            r = await db.fetchrow(
                "SELECT thread_type, customer_ref FROM conversations "
                "WHERE account_id = $1 AND external_id = $2",
                self.account_id, conversation_ref)
        except Exception:  # noqa: BLE001 — gửi vẫn phải đi, nhưng không câm
            log.warning("zalo_personal: không đọc được thread_type của %s",
                        conversation_ref, exc_info=True)
            return THREAD_RIENG
        if r is None:
            return THREAD_RIENG
        if r["thread_type"] is not None:
            loai = int(r["thread_type"])
        else:
            ref = str(r["customer_ref"] or "")
            loai = (THREAD_NHOM if la_ref_nhom(ref) or (ref and ref != conversation_ref)
                    else THREAD_RIENG)
            log.warning("zalo_personal: %s thiếu thread_type, suy ra %s từ customer_ref",
                        conversation_ref, loai)
        self._loai_thread[conversation_ref] = loai
        return loai

    async def send_text(self, conversation_ref: str, text: str) -> Delivery:
        loai = await self._loai(conversation_ref)
        delivery, data = await self._request(
            "send-text",
            {"thread_id": conversation_ref, "thread_type": loai, "text": text},
        )
        if delivery.ok:
            return Delivery(
                True,
                provider_message_id=str(data.get("message_id") or ""),
            )
        return _kem_boi_canh(delivery, conversation_ref, loai, len(text))

    async def send_file(self, conversation_ref: str, path: str, caption: str = "") -> Delivery:
        loai = await self._loai(conversation_ref)
        delivery, data = await self._request(
            "send-file",
            {
                "thread_id": conversation_ref,
                "thread_type": loai,
                "path": path,
                "caption": caption,
            },
        )
        if delivery.ok:
            return Delivery(
                True,
                provider_message_id=str(data.get("message_id") or ""),
            )
        return _kem_boi_canh(delivery, conversation_ref, loai, len(caption))

    async def start_qr(self) -> dict[str, Any]:
        delivery, data = await self._request("login-qr", {})
        if not delivery.ok:
            raise RuntimeError(delivery.detail)
        return data

    async def restore_session(self, session: Mapping[str, Any]) -> dict[str, Any]:
        delivery, data = await self._request("restore-session", {"session": dict(session)})
        if not delivery.ok:
            raise RuntimeError(delivery.detail)
        return data

    async def status(self) -> dict[str, Any]:
        delivery, data = await self._request("status", {})
        if not delivery.ok:
            raise RuntimeError(delivery.detail)
        return data

    async def verify_connection(self) -> ConnectionCheck:
        try:
            data = await self.status()
        except RuntimeError as exc:
            return ConnectionCheck(False, "provider.unreachable", detail=chi_tiet_loi(exc))
        if data.get("status") != "connected":
            return ConnectionCheck(False, "provider.not_connected", detail={"status": str(data.get("status") or "unknown")})
        own_id = str(data.get("own_id") or "").strip()
        if not own_id:
            return ConnectionCheck(False, "provider.identity_missing")
        return ConnectionCheck(True, "provider.ok", own_id)

    async def aclose(self) -> None:
        await self._client.aclose()
