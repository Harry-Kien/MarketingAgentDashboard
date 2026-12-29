"""
Báo khách đang nói chuyện với AI, và giữ lời hứa "nhắn gặp nhân viên".

CĂN CỨ
------
Nghị định 356/2025/NĐ-CP Điều 10 khoản 3: thông báo cho chủ thể việc xử lý
tự động, và cho họ lựa chọn không bị xử lý tự động. Điều 6 khoản 4: báo cho
chủ thể biết dữ liệu là dữ liệu nhạy cảm. Ảnh vùng da, mô tả mụn, kích ứng
là "tình trạng sức khoẻ" — NĐ 356 Điều 4 khoản 1 điểm d.

HAI NỬA, KHÔNG TÁCH ĐƯỢC
------------------------
Câu thông báo hứa: nhắn "gặp nhân viên" là gặp người. Lời hứa ấy phải được
giữ bằng MÃ — `khach_doi_gap_nguoi()` chạy TRƯỚC agent và chuyển người ngay.
Để model tự hiểu là để nó có lúc trả lời "dạ em hỗ trợ mình luôn ạ" cho
một người vừa nói rõ không muốn nói chuyện với máy.

CHỈ GỬI KHI AGENT THẬT SỰ TRẢ LỜI
---------------------------------
Hàm này được gọi SAU chốt `agent_bat` trong xu_ly_tin_vao. Agent tắt, nhân
viên đang tiếp khách, mà vẫn gửi "em là trợ lý AI" là nói sai sự thật.

Ở chế độ Gợi ý VẪN gửi — có chủ ý. Câu khách nhận khi ấy vẫn do AI soạn,
nhân viên chỉ duyệt trước khi gửi; nói "đang nói với trợ lý AI" là đúng sự
thật, và im đi vì có người duyệt là giấu khách việc máy viết câu họ đọc.

MỘT LẦN MỖI HỘI THOẠI
---------------------
Khoá chống trùng của outbox (`thong_bao_ai:<hội thoại>`), kiểm trên bảng
`messages`. Hội thoại bị dọn theo thời hạn lưu trữ thì lần sau khách nhắn
là hội thoại mới — và được báo lại, đúng như phải thế.
"""
from __future__ import annotations

import logging
import uuid
from agent.omnichannel.automation.noi_dung_thong_bao_ai import (  # noqa: F401 -- tên cũ, nơi gọi và test vẫn dùng
    CUM_GAP_NGUOI,
    DO_DAI_TOI_DA,
    _KHONG_MUON_MAY,
    _NGOAC_KEP,
    _NOI_AI,
    _chuan,
    khach_doi_gap_nguoi,
    kiem_noi_dung,
)

logger = logging.getLogger(__name__)

SU_KIEN_DOI_GAP_NGUOI = "khach.doi_gap_nguoi"
# Lựa chọn của khách được NHỚ chừng này: hội thoại đã giải quyết rồi mở lại
# thì agent không tự trả lời lại người vừa nói không muốn nói chuyện với máy.
NHO_NGAY = 30


async def da_doi_gap_nguoi(cid: uuid.UUID) -> bool:
    """Khách đã đòi gặp người trong hội thoại này, trong NHO_NGAY ngày qua."""
    from agent import db

    r = await db.fetchrow(
        "SELECT 1 FROM events WHERE kind = $1 AND ref_id = $2 "
        "AND created_at > now() - make_interval(days => $3) LIMIT 1",
        SU_KIEN_DOI_GAP_NGUOI, cid, NHO_NGAY)
    return r is not None


def khoa(cid: uuid.UUID) -> str:
    return f"thong_bao_ai:{cid}"


def cau_thong_bao() -> str:
    from agent import cau_hinh_dong
    from agent.config import Settings
    from agent.ai_agent import tools

    ten = (tools.ten_thuong_hieu() or "").strip() or "shop"
    # Qua cấu hình động: quản trị viên sửa câu trên dashboard thì hội thoại
    # MỚI nhận câu mới. Hội thoại đã được báo thì không báo lại — khoá chống
    # trùng là theo hội thoại, không theo nội dung.
    mau = cau_hinh_dong.lay("TIN_THONG_BAO_AI")
    try:
        return mau.format(ten=ten)
    except (KeyError, IndexError, ValueError):
        # Chỉ tới được đây nếu `.env` mang câu hỏng (dashboard đã chặn qua
        # `kiem_noi_dung`). Lui về câu mặc định thay vì không báo gì — im
        # lặng ở đây là vi phạm nghĩa vụ báo khách.
        logger.error("thong_bao_ai: TIN_THONG_BAO_AI hỏng định dạng, dùng câu mặc định")
        mac_dinh = str(Settings.model_fields["tin_thong_bao_ai"].default)
        return mac_dinh.format(ten=ten)


async def gui_neu_chua(msg, cid: uuid.UUID) -> bool:
    """
    Gửi câu thông báo nếu hội thoại này chưa nhận. Trả True nếu vừa xếp hàng.

    Hỏng KHÔNG chặn câu trả lời của agent — nhưng không im lặng: ghi
    `thong_bao_ai.loi` để `san_sang`/nhật ký thấy được.
    """
    from agent import cau_hinh_dong, db

    try:
        if (cau_hinh_dong.lay("THONG_BAO_AI") or "bat") != "bat":
            return False
        if await db.fetchrow("SELECT 1 FROM messages WHERE conversation_id = $1 "
                             "AND client_idempotency_key = $2 LIMIT 1", cid, khoa(cid)):
            return False
        from agent.ai_agent import tools
        from agent.channels import registry as channels
        from agent.omnichannel.outbox.outbound_service import OutboundService, PostgresOutboundRepository

        adapter = await channels.get_for_account(msg.account_id)
        if not await adapter.can_send_now(msg.conversation_ref):
            return False
        await tools.ten_thuong_hieu_moi()
        await OutboundService(PostgresOutboundRepository()).queue_text(
            conversation_id=cid, role="system", text=cau_thong_bao(), idempotency_key=khoa(cid),
            metadata={"thong_bao_ai": True},
        )
        return True
    except Exception as exc:  # noqa: BLE001 — không chặn lượt trả lời của khách
        logger.exception("thong_bao_ai: không gửi được cho %s", cid)
        try:
            await db.log_event("thong_bao_ai.loi", ref_id=cid, loi=f"{type(exc).__name__}: {exc}"[:200])
        except Exception:  # noqa: BLE001
            pass
        return False
