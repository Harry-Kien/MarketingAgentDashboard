"""
Hai lời báo khi một hội thoại chuyển cho người: cho KHÁCH và cho NHÂN VIÊN.

Mọi đường chuyển người (luồng tin vào, quy tắc tự động, agent ném lỗi) gọi
cùng hai hàm này. Đứng riêng để các đường ấy không phải nhập ngược luồng tin
vào — nơi lại gọi chính chúng.
"""
from __future__ import annotations

import uuid

from agent import db
from agent.omnichannel.outbox.outbound_service import OutboundService, PostgresOutboundRepository, QueuedOutbound, handover_idempotency_key
from agent.operations import gio_lam_viec


async def bao_khach_dang_chuyen_nguoi(adapter, conversation_ref: str, cid) -> None:
    """
    Nói với KHÁCH rằng việc đang được chuyển cho người. MỘT bản, hai lối gọi.

    VÌ SAO GỘP LẠI THAY VÌ VÁ TỪNG CHỖ
    ----------------------------------
    Trước đây hai nhánh tự viết lấy đoạn này: nhánh tin có chữ, và nhánh tin
    CHỈ CÓ ẢNH. Nhánh có chữ từng gửi hỏng mà nuốt luôn — bắt gặp thật trên
    Chatwoot, hai hội thoại hỏi retinol khi mang thai, khách không nhận được
    dòng nào — nên nó được sửa để ghi nhật ký. Nhánh ảnh thì KHÔNG ai sửa,
    và nó nằm im với `suppress(Exception)` câm thêm một thời gian nữa.

    Đó không phải lỗi của người sửa. Đó là điều luôn xảy ra với hai bản sao
    của cùng một việc: bản ít người đọc hơn sẽ mục. Nên cách sửa đúng không
    phải vá bản thứ hai, mà là bỏ nó đi.

    Câu gửi đi là câu CỐ ĐỊNH trong cấu hình, không phải lời model vừa sinh:
    lúc chuyển người là lúc agent đã tự nhận không đủ thẩm quyền, nên đó
    chính là lúc không nên để nó tự chọn chữ. Câu cố định không thể chứa lời
    khuyên, không thể hứa gì, không thể vi phạm luật quảng cáo.

    Hỏng thì KHÔNG làm sập luồng, nhưng PHẢI để lại dấu vết — người trực còn
    biết mà nhắn tay. Im lặng ở đây nghĩa là khách ngồi chờ một câu trả lời
    không bao giờ tới, và không ai trong nhà biết điều đó đang xảy ra.
    """
    try:
        if not await adapter.can_send_now(conversation_ref):
            await db.log_event(
                "escalate.khong_gui_duoc", ref_id=cid,
                ly_do="kênh từ chối gửi lúc này (ngoài cửa sổ cho phép)",
            )
            return
        # Câu đổi theo giờ: trong giờ thì "sẽ nhắn lại sớm" là thật; ngoài
        # giờ phải nói rõ mấy giờ có người, vì lúc 2 giờ sáng chữ "sớm" là
        # một lời hứa không ai giữ được.
        await _queue_handover_notice(cid, gio_lam_viec.tin_chuyen_nguoi())
    except Exception as exc:  # noqa: BLE001 — không được làm sập luồng
        await db.log_event(
            "escalate.bao_that_bai", ref_id=cid,
            ly_do=f"{type(exc).__name__}: {exc}"[:200],
        )


async def _queue_handover_notice(cid: uuid.UUID, text: str) -> QueuedOutbound:
    conversation = await db.fetchrow(
        "SELECT version FROM conversations WHERE id = $1",
        cid,
    )
    version = int(conversation["version"]) if conversation else 1
    return await OutboundService(PostgresOutboundRepository()).queue_text(
        conversation_id=cid,
        role="system",
        text=text,
        idempotency_key=handover_idempotency_key(cid, version),
    )


async def bao_nhan_vien_tiep_quan(
    adapter, conversation_ref: str, cid, ly_do: str, tom_tat: str = ""
) -> None:
    """
    Bàn giao nhìn thấy được ở phía kênh — và biết được khi nó hỏng.

    Ghi 'escalated' vào CSDL của mình thôi thì nhân viên đang làm việc trong
    hộp thư của kênh không thấy gì: hội thoại trông như đã xử lý xong, khách
    ngồi chờ, không ai biết. Bàn giao chỉ là bàn giao khi bên nhận nhìn
    thấy — nên khi bước này hỏng, đó là hàng chờ đang rò rỉ, không phải một
    chi tiết trang trí.
    """
    try:
        await adapter.bao_chuyen_nguoi(conversation_ref, ly_do, tom_tat=tom_tat)
    except Exception as exc:  # noqa: BLE001 — không được làm sập luồng
        await db.log_event(
            "escalate.bao_kenh_that_bai", ref_id=cid,
            ly_do=f"{type(exc).__name__}: {exc}"[:200],
        )
