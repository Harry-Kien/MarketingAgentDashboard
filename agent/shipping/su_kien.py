"""
Ghi một dòng vào `shipping_events` — sổ lịch sử vận chuyển và huỷ vận đơn (D-2).

VÌ SAO LÀ MỘT MÔ-ĐUN LÁ
-----------------------
Hàm này vốn nằm trong `agent.shipping.doi_soat`. `agent.commerce.service` cần
đúng nó khi huỷ đơn có vận đơn (ghi "đã yêu cầu huỷ" trong CÙNG giao dịch khoá
đơn), mà `doi_soat` lại đứng TRÊN tầng thương mại (đối soát xong thì kích bàn
giao xuất kho) — nhập cả `doi_soat` là khép vòng phụ thuộc. Hàm chỉ là một câu
INSERT trên kết nối được trao, nên đặt xuống lá thì cả hai phía cùng dùng được.
Thân hàm dời nguyên văn (27.12.2026); `doi_soat` nhập lại tên cũ.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any

from agent.shipping import hau_ky


async def ghi_su_kien_van_chuyen(
    conn: Any,
    *,
    order_id: uuid.UUID,
    waybill_request_id: uuid.UUID | None = None,
    ma_don: str,
    provider: str,
    event_type: str,
    ma_van_don: str | None = None,
    client_order_code: str | None = None,
    carrier_status: str | None = None,
    internal_status: str | None = None,
    description: str | None = None,
    actor: str | None = None,
    payload: dict[str, Any] | None = None,
    occurred_at: datetime | None = None,
) -> None:
    """Lưu vết lịch sử vận chuyển & hủy vận đơn vào bảng `shipping_events` (D-2)."""
    await conn.execute(
        """
        INSERT INTO shipping_events (
            order_id, waybill_request_id, ma_don, provider, ma_van_don,
            client_order_code, event_type, carrier_status, internal_status,
            description, actor, payload_json, occurred_at
        ) VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12::jsonb,$13)
        """,
        order_id,
        waybill_request_id,
        str(ma_don),
        str(provider),
        (str(ma_van_don).strip() or None) if ma_van_don is not None else None,
        (str(client_order_code).strip() or None) if client_order_code is not None else None,
        str(event_type),
        carrier_status,
        internal_status,
        (description or "")[:500] or None,
        actor,
        hau_ky._jsonb(payload or {}),
        occurred_at or datetime.now(timezone.utc),
    )
