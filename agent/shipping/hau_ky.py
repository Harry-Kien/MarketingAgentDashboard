"""
Việc làm SAU khi đã có mã vận đơn: báo khách và đồng bộ ERP.

Hỏng ở đây không được làm mất vận đơn đã tạo, nên cả hai hàm đều nuốt lỗi và
GHI LẠI. Luồng tạo mới và luồng đối soát gọi chung, để khách nhận cùng một
cách báo dù mã vận đơn tới bằng đường nào.
"""
from __future__ import annotations

import json
from typing import Any

from agent import db
from agent.shipping.models import CreateWaybillResult


def _jsonb(gia_tri: Any) -> Any:
    """
    Giá trị truyền vào tham số `$n::jsonb`: dict/list THƯỜNG, không phải chuỗi.

    Codec JSONB ở `agent/db.py` đã `json.dumps` hộ. Truyền chuỗi đã dumps
    là mã hoá HAI lần: cột lưu một chuỗi JSON thay vì một object, và mọi
    câu `du_lieu_phan_hoi->>'...'` trả NULL — lặng lẽ. Vòng qua
    `dumps(default=str)` rồi `loads` để datetime/Decimal vẫn ghi được.
    """
    return json.loads(json.dumps(gia_tri, default=str, ensure_ascii=False))


async def _bao_khach(conversation_id, text: str, khoa: str) -> None:
    """
    Gửi tin cho khách QUA OUTBOX. Không bao giờ gọi thẳng adapter.

    VÌ SAO
    ------
    Bản trước gọi `adapter.send_text(...)` rồi `except Exception: pass`. Bốn
    thứ mất cùng lúc:

        thử lại      provider lỗi một giây là tin bay mất
        chống trùng  webhook GHN phát lại là khách nhận hai lần
        lưu vết      tin KHÔNG vào bảng `messages`, nên nó không hiện trong
                     khung chat, Customer 360 không thấy, kiểm toán không có
        báo lỗi      `except: pass` nuốt im

    Mọi tin khác trong hệ thống đều đi qua outbox. Không có lý do gì để tin
    vận chuyển là ngoại lệ.

    Mục đích để mặc định `transactional`: báo mã đơn cho khách vừa đặt hàng
    là tin giao dịch, không phải quảng cáo. Xếp nhầm sang `marketing` là
    chốt chặn consent chặn luôn, và khách không nhận được mã đơn của chính
    mình.
    """
    if not conversation_id:
        return
    from agent.omnichannel.outbox.outbound_service import OutboundService, PostgresOutboundRepository

    try:
        await OutboundService(PostgresOutboundRepository()).queue_text(
            conversation_id=conversation_id,
            role="system",
            text=text,
            idempotency_key=khoa,
        )
    except Exception as exc:  # noqa: BLE001
        # Vận đơn ĐÃ tạo ở phía hãng. Để lỗi gửi tin làm cả hàm ném là hàng
        # vẫn đi mà hệ thống tưởng chưa tạo — rồi có người tạo vận đơn thứ
        # hai cho cùng một đơn.
        #
        # Nhưng KHÔNG nuốt im: ghi lại để người trực báo khách bằng tay.
        await db.log_event(
            "shipping.bao_khach_that_bai", khoa=khoa[:80],
            error=f"{type(exc).__name__}: {exc}"[:200],
        )


async def _dong_bo_erp_sau_luu(
    order: dict[str, Any],
    result: CreateWaybillResult,
    *,
    _da_dong_bo: bool = False,
) -> None:
    """Thử riêng bước ERP; lỗi ERP không được làm mất kết quả GHN."""
    if not order.get("erp_ma_don"):
        result.thong_tin_them["erp_sync"] = {
            "ok": False, "trang_thai": "not_required",
            "loi": "Đơn chưa có liên kết Sales Order ERPNext",
        }
        return
    from agent.erp.dong_bo_van_don import dong_bo_ngay

    try:
        result.thong_tin_them["erp_sync"] = await dong_bo_ngay(
            str(order["ma_don"]), _da_dong_bo=_da_dong_bo
        )
    except Exception as exc:  # noqa: BLE001 - mã GHN vẫn phải được trả về
        result.thong_tin_them["erp_sync"] = {
            "ok": False, "trang_thai": "retry",
            "loi": f"{type(exc).__name__}: {exc}"[:300],
        }
        await db.log_event(
            "shipping.erp_sync_dispatch_failed", ref_id=order.get("id"),
            ma_don=order.get("ma_don"), ma_van_don=result.ma_van_don,
        )


async def bao_ma_van_don(conversation_id, ma_don: str, ten_hang: str, ma_van_don: str) -> None:
    """
    Báo mã vận đơn cho khách — cùng một câu dù mã tới từ lúc tạo hay lúc đối soát.

    KHÔNG hứa ngày giao: hệ thống đọc sổ cửa hàng, không đọc vị trí kiện hàng
    theo thời gian thực. Khoá chống trùng gắn theo mã vận đơn, nên hai đường
    cùng báo thì khách vẫn chỉ nhận một tin.
    """
    await _bao_khach(
        conversation_id,
        f"Dạ đơn {ma_don} của mình đã được bàn giao cho "
        f"{ten_hang} rồi ạ.\n\n"
        f"Mã vận đơn: {ma_van_don}\n"
        "Mình tra mã này trên ứng dụng của hãng để xem hàng đang ở đâu "
        "nha. Có gì cần hỗ trợ mình cứ nhắn em ạ.",
        f"vandon-tao:{ma_van_don}",
    )
