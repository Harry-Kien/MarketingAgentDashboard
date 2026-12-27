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
from agent.shipping.models import CreateWaybillResult, InternalShippingStatus


def _jsonb(gia_tri: Any) -> Any:
    """
    Giá trị truyền vào tham số `$n::jsonb`: dict/list THƯỜNG, không phải chuỗi.

    Codec JSONB ở `agent/db.py` đã `json.dumps` hộ. Truyền chuỗi đã dumps
    là mã hoá HAI lần: cột lưu một chuỗi JSON thay vì một object, và mọi
    câu `du_lieu_phan_hoi->>'...'` trả NULL — lặng lẽ. Vòng qua
    `dumps(default=str)` rồi `loads` để datetime/Decimal vẫn ghi được.
    """
    return json.loads(json.dumps(gia_tri, default=str, ensure_ascii=False))


async def _bao_khach(conversation_id, text: str, khoa: str) -> dict[str, Any]:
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

    HAI CHỐT TRƯỚC KHI XẾP HÀNG (VC-29/30)
    --------------------------------------
    Hội thoại phòng thử, nhóm, hoặc không còn tài khoản kênh thì không có ai
    để nhận. Ngoài cửa sổ gửi tin của kênh thì nền tảng từ chối chắc: xếp vào
    outbox chỉ để tin chết sau tám lần thử rồi báo động một lỗi đã biết trước.
    Cả hai đều BỎ QUA CÓ GHI NHẬT KÝ, không xếp hàng.

    Trả `{queued, reason, ...}` để nơi gọi ghi vào kết quả của mình.
    """
    if not conversation_id:
        return {"queued": False, "reason": "no_conversation"}
    from agent.channels.base import THREAD_NHOM, TIEN_TO_NHOM
    from agent.core.nen_tang import sql_khong_phai_hoi_thoai_phong_thu
    from agent.omnichannel.outbox.cua_so_gui import xet_tin_nhan_vien
    from agent.omnichannel.outbox.outbound_service import OutboundService, PostgresOutboundRepository

    try:
        cv = await db.fetchrow(
            f"SELECT id, account_id, thread_type, external_id FROM conversations "
            f"WHERE id = $1 AND {sql_khong_phai_hoi_thoai_phong_thu('conversations')}",
            conversation_id,
        )
        if (
            cv is None
            or cv.get("account_id") is None
            or cv.get("thread_type") == THREAD_NHOM
            or str(cv.get("external_id") or "").startswith(TIEN_TO_NHOM)
        ):
            await db.log_event(
                "shipping.bao_khach_bo_qua",
                khoa=khoa[:80],
                conversation_id=str(conversation_id),
            )
            return {"queued": False, "reason": "unroutable_or_group"}

        qd = await xet_tin_nhan_vien(cv["id"], loai="chu")
        if not qd.duoc:
            await db.log_event(
                "shipping.bao_khach_ngoai_cua_so",
                khoa=khoa[:80],
                conversation_id=str(cv["id"]),
                ly_do=qd.ly_do[:200],
            )
            return {"queued": False, "reason": "outside_channel_window", "ly_do": qd.ly_do}

        queued = await OutboundService(PostgresOutboundRepository()).queue_text(
            conversation_id=cv["id"],
            role="system",
            text=text,
            idempotency_key=khoa,
            purpose="transactional",
            the=qd.the,
        )
        return {
            "queued": True, "reason": "queued",
            "job_id": str(queued.job_id), "idempotency_key": khoa,
        }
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
        return {"queued": False, "reason": "error", "error": f"{type(exc).__name__}: {exc}"[:200]}


async def _dong_bo_erp_sau_luu(
    order: dict[str, Any],
    result: CreateWaybillResult,
    *,
    erp_adapter: Any = None,
    _da_dong_bo: bool = False,
) -> None:
    """
    Thử riêng bước ERP; lỗi ERP không được làm mất kết quả GHN.

    Đơn thương mại (`b1_lean`) đi đường đồng bộ riêng của nó; đơn cũ giữ đường
    cũ. `erp_adapter` để nơi gọi đã có sẵn cổng ERP dùng lại, khỏi mở cái thứ hai.
    """
    if not order.get("erp_ma_don"):
        result.thong_tin_them["erp_sync"] = {
            "ok": False, "trang_thai": "not_required",
            "loi": "Đơn chưa có liên kết Sales Order ERPNext",
        }
        return
    from agent.erp.dong_bo_van_don import dong_bo_b1_lean_ngay, dong_bo_ngay

    try:
        if str(order.get("che_do_giao_dich") or "legacy") == "b1_lean":
            result.thong_tin_them["erp_sync"] = await dong_bo_b1_lean_ngay(
                str(order["ma_don"]), nguon=erp_adapter, _da_dong_bo=_da_dong_bo
            )
        else:
            result.thong_tin_them["erp_sync"] = await dong_bo_ngay(
                str(order["ma_don"]), nguon=erp_adapter, _da_dong_bo=_da_dong_bo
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


def _noi_dung_thong_bao_van_chuyen(
    moc: InternalShippingStatus | str,
    *,
    ma_don: str,
    ma_van_don: str,
    ten_hang: str = "",
    trang_thai_goc: str = "",
    mo_ta: str = "",
) -> tuple[str, str] | None:
    """
    Câu báo khách và khoá chống trùng cho từng mốc vận chuyển (VC-29/30).

    Câu VIẾT SẴN, không gọi mô hình: tin giao dịch phải đúng từng chữ và giống
    nhau dù mốc tới từ webhook, tra cứu hay đối soát. KHÔNG hứa ngày giao — hệ
    thống đọc sổ cửa hàng, không đọc vị trí kiện hàng theo thời gian thực.

    Khoá gắn theo MÃ VẬN ĐƠN và mốc: hãng phát lại webhook là chuyện thường, và
    lần phát thứ hai không được sinh tin thứ hai. None = mốc này không báo khách.
    """
    if not ma_van_don:
        return None
    hang_hien = ten_hang or "đơn vị vận chuyển"
    if moc == "created":
        return (
            f"Dạ đơn {ma_don} của mình đã được tạo vận đơn qua {hang_hien} rồi ạ.\n\n"
            f"Mã vận đơn: {ma_van_don}\n"
            "Mình tra mã này trên ứng dụng của hãng để theo dõi hành trình nha. "
            "Có gì cần hỗ trợ mình cứ nhắn em ạ.",
            f"vandon-tao:{ma_van_don}",
        )
    if moc == InternalShippingStatus.DELIVERING:
        return (
            f"Dạ đơn {ma_don} (mã vận đơn {ma_van_don} - {hang_hien}) đã được bàn giao cho "
            "đơn vị vận chuyển và đang trên đường giao tới mình ạ.",
            f"vandon-danggiao:{ma_van_don}",
        )
    if moc == InternalShippingStatus.DELIVERED:
        return (
            f"Dạ đơn {ma_don} đã giao thành công tới mình rồi ạ. "
            "Cảm ơn mình đã tin tưởng shop nha. Sản phẩm có gì cần hỗ trợ "
            "mình cứ nhắn em ạ.",
            f"vandon-dagiao:{ma_van_don}",
        )
    if moc == InternalShippingStatus.DELIVERY_FAILED:
        ly_do = f" ({mo_ta.strip()[:120]})" if (mo_ta or "").strip() else ""
        ma_goc = (trang_thai_goc or "failed").strip()[:40]
        return (
            f"Dạ đơn {ma_don} (mã vận đơn {ma_van_don}) vừa giao chưa thành công{ly_do}. "
            "Nhân viên shop sẽ liên hệ hỗ trợ mình hẹn lại thời gian giao phù hợp ạ.",
            f"vandon-giaothatbai:{ma_van_don}:{ma_goc}",
        )
    if moc == InternalShippingStatus.RETURNING:
        return (
            f"Dạ đơn {ma_don} (mã vận đơn {ma_van_don}) hiện đang trên đường hoàn về kho shop. "
            "Nếu mình vẫn muốn nhận lại đơn, mình nhắn em hỗ trợ ngay nha.",
            f"vandon-danghoan:{ma_van_don}",
        )
    if moc == InternalShippingStatus.RETURNED:
        return (
            f"Dạ đơn {ma_don} (mã vận đơn {ma_van_don}) đã hoàn về tới kho shop rồi ạ. "
            "Shop sẽ kiểm tra và liên hệ hỗ trợ mình các bước tiếp theo nha.",
            f"vandon-dahoan:{ma_van_don}",
        )
    return None


async def bao_ma_van_don(
    conversation_id, ma_don: str, ten_hang: str, ma_van_don: str,
) -> dict[str, Any]:
    """
    Báo mã vận đơn cho khách — cùng một câu dù mã tới từ lúc tạo hay lúc đối soát.

    KHÔNG hứa ngày giao: hệ thống đọc sổ cửa hàng, không đọc vị trí kiện hàng
    theo thời gian thực. Khoá chống trùng gắn theo mã vận đơn, nên hai đường
    cùng báo thì khách vẫn chỉ nhận một tin.

    Câu nói "đã TẠO vận đơn", không nói "đã bàn giao": lúc này shipper chưa
    tới lấy hàng. Mốc bàn giao có tin riêng (`DELIVERING`) khi hãng báo đã lấy.
    """
    mau = _noi_dung_thong_bao_van_chuyen(
        "created", ma_don=ma_don, ma_van_don=ma_van_don, ten_hang=ten_hang,
    )
    if mau is None:
        return {"queued": False, "reason": "missing_waybill"}
    # Khoá viết ngay tại chỗ gọi, không lấy từ `mau`: đây là thứ ngăn khách
    # nhận hai tin, và người đọc phải thấy nó gắn theo mã vận đơn.
    return await _bao_khach(conversation_id, mau[0], f"vandon-tao:{ma_van_don}")
