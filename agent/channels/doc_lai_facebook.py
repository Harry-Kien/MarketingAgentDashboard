"""
Đọc lại tin của Trang Facebook qua Conversations API, thay vì chờ webhook.

VÌ SAO CẦN KHI ĐÃ CÓ WEBHOOK
----------------------------
Webhook chỉ tới được khi địa chỉ công khai còn sống ĐÚNG LÚC khách nhắn. Đo
trên Trang thật 21.12.2026: ngày 27.08 một khách nhắn "xin chào, tôi muốn tư
vấn", tên miền tunnel đã đổi từ hôm trước, và tin ấy nằm trên Facebook gần
bốn tháng mà hệ thống không hề biết — không lỗi, không nhật ký.

Đường này đi CHIỀU RA nên không cần tên miền công khai, và lấy lại được cả
tin khách nhắn trong lúc máy tắt.

MÃ TIN VÀ MÃ KHÁCH TRÙNG KHỚP VỚI WEBHOOK
----------------------------------------
`message.id` ở đây chính là `mid` của webhook, và `from.id` chính là PSID (đối
chiếu 5/5 tin thật). Nên `dedupe_key` dựng giống hệt, hai đường chạy song song
không sinh tin trùng, không trả lời khách hai lần.

Token đi trong header, KHÔNG trong query: `httpx` ghi URL đầy đủ ở mức INFO.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

import httpx

from agent.channels.base import InboundMessage

MOI_TRANG_KQ = 25
SO_TRANG_KQ_TOI_DA = 8
SO_TIN_MOI_HOI_THOAI = 50

CHU_KHONG_DOC_DUOC = ("[Khách gửi nội dung mà Facebook không cho đọc qua API — "
                      "mở hộp thư của Trang để xem]")


class LoiDocLai(RuntimeError):
    """Graph từ chối hoặc không gọi được. `ma` là mã lỗi Graph, 0 là lỗi mạng."""

    def __init__(self, ma: int, chi_tiet: str) -> None:
        super().__init__(f"mã {ma}: {chi_tiet}"[:300])
        self.ma = ma


@dataclass
class HoiThoaiDocLai:
    tin_khach: list[InboundMessage] = field(default_factory=list)   # cũ -> mới
    tin_trang: list[tuple[str, datetime]] = field(default_factory=list)


def _gio(value: Any) -> datetime:
    """`2026-08-27T08:36:30+0000`. Không đọc được thì NÉM: đoán giờ là trả lời tin cũ."""
    return datetime.strptime(str(value), "%Y-%m-%dT%H:%M:%S%z").astimezone(timezone.utc)


def _dinh_kem(tin: dict) -> list[dict]:
    """Conversations API gói tệp khác webhook; chuẩn hoá về cùng khoá loai/url/goc."""
    ra: list[dict] = []
    for a in ((tin.get("attachments") or {}).get("data") or []):
        anh, video = a.get("image_data") or {}, a.get("video_data") or {}
        url = str(anh.get("url") or video.get("url") or a.get("file_url") or "")
        if not url:
            continue
        mime = str(a.get("mime_type") or "")
        loai = ("image" if anh else "video" if video
                else "audio" if mime.startswith("audio/") else "file")
        ra.append({"loai": loai, "url": url, "goc": url})
    if (nhan_dan := str(tin.get("sticker") or "")):
        ra.append({"loai": "image", "url": nhan_dan, "goc": nhan_dan})
    return ra


async def _hoi(adapter, duong: str, params: dict[str, Any]) -> dict:
    try:
        r = await adapter._client.get(
            duong, params=params,
            headers={"Authorization": f"Bearer {adapter._page_token}"})
    except httpx.HTTPError as exc:
        raise LoiDocLai(0, type(exc).__name__) from exc
    try:
        d = r.json()
    except ValueError as exc:
        raise LoiDocLai(0, f"HTTP {r.status_code}, không phải JSON") from exc
    if (loi := d.get("error")):
        raise LoiDocLai(int(loi.get("code") or 0), str(loi.get("message") or ""))
    return d


async def cac_hoi_thoai(adapter, tu_luc: datetime) -> list[tuple[str, str]]:
    """[(mã hội thoại, mốc cập nhật)] có hoạt động từ `tu_luc`, mới nhất trước."""
    ra: list[tuple[str, str]] = []
    params: dict[str, Any] = {"platform": "messenger", "fields": "id,updated_time",
                              "limit": MOI_TRANG_KQ}
    for _ in range(SO_TRANG_KQ_TOI_DA):
        d = await _hoi(adapter, f"/{adapter._external_account_id or 'me'}/conversations", params)
        for h in (d.get("data") or []):
            if _gio(h.get("updated_time")) < tu_luc:
                return ra
            ra.append((str(h["id"]), str(h["updated_time"])))
        paging = d.get("paging") or {}
        sau = (paging.get("cursors") or {}).get("after")
        if not paging.get("next") or not sau:
            break
        params = {**params, "after": sau}
    return ra


async def tin_cua_hoi_thoai(adapter, ma: str, tu_luc: datetime) -> HoiThoaiDocLai:
    d = await _hoi(adapter, f"/{ma}/messages", {
        "fields": "id,created_time,from{id,name},message,sticker,"
                  "attachments{mime_type,file_url,image_data,video_data}",
        "limit": SO_TIN_MOI_HOI_THOAI})
    kq = HoiThoaiDocLai()
    trang = str(adapter._external_account_id)
    for tin in reversed(d.get("data") or []):       # Graph trả mới trước
        luc, nguoi = _gio(tin.get("created_time")), tin.get("from") or {}
        khach, mid = str(nguoi.get("id") or ""), str(tin.get("id") or "")
        if luc < tu_luc or not khach or not mid:
            continue
        if khach == trang:
            kq.tin_trang.append((mid, luc))
            continue
        chu, dinh_kem = str(tin.get("message") or "").strip(), _dinh_kem(tin)
        meta: dict[str, Any] = {"nen_tang_goc": "facebookpage", "lay_bu": True}
        if not chu and not dinh_kem:
            # Bỏ qua là đúng kiểu "tin biến mất hoàn toàn": để NGƯỜI mở xem.
            chu, meta["standby"] = CHU_KHONG_DOC_DUOC, True
        kq.tin_khach.append(InboundMessage(
            account_id=adapter.account_id, channel=adapter.name,
            conversation_ref=khach, customer_ref=khach,
            customer_name=str(nguoi.get("name") or "").strip() or "Khách",
            text=chu, dedupe_key=f"{adapter.name}:{mid}", received_at=luc,
            attachments=dinh_kem, meta=meta))
    return kq
