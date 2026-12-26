"""
Luồng xử lý MỘT tin nhắn đến, mọi kênh — TRẠM B1 trong bản đồ ba chặng.

Chặng giữa là `agent/ai_agent/agent.py:respond()`; chặng cuối là outbox worker.

VÌ SAO TÁCH KHỎI main.py
------------------------
Trước 23.10.2026 hàm này nằm trong `agent/main.py`, nên năm bộ webhook ở
`agent/api/` phải `from agent.main import handle_inbound` TRONG thân hàm để
tránh import vòng (main import router của chúng). Import trong thân hàm là
lỗi chờ nổ lúc chạy, không phải lúc khởi động — và test phải vá `main` để
chặn một hàm mà webhook lấy từ chỗ khác. Giờ có MỘT chỗ để gọi và MỘT chỗ
để vá: `xu_ly_tin_vao.handle_inbound`.
"""
from __future__ import annotations

import logging
import uuid
from contextlib import suppress

from agent import cau_hinh_dong, db, runtime
from agent.channels import registry as channels
from agent.channels.base import ChannelAdapter, InboundMessage
from agent.config import settings
from agent.ai_agent import agent as brain
from agent.ai_agent import agent_bat, agent_ho_so, anh_khach, tu_nhien
from agent.ai_agent.observability import dau_vet_ai, luot_ai
from agent.operations import thong_bao_noi_bo
from agent.omnichannel.handover import giai_quyet
from agent.omnichannel.automation import thong_bao_ai, tin_tu_dong, tu_dong
from agent.omnichannel.inbox.inbox_service import InboxIngestResult, InboxService, PostgresInboxRepository
from agent.omnichannel.outbox.outbound_service import OutboundBlocked, OutboundService, PostgresOutboundRepository, QueuedOutbound
from agent.omnichannel.handover.bao_chuyen_nguoi import (  # noqa: F401 -- tên cũ, nơi gọi và test vẫn dùng
    _queue_handover_notice,
    bao_khach_dang_chuyen_nguoi,
    bao_nhan_vien_tiep_quan,
)

HISTORY_TURNS = 12


async def _queue_ai_text(
    cid: uuid.UUID,
    text: str,
    idempotency_key: str,
    metadata: dict | None = None,
) -> QueuedOutbound:
    return await OutboundService(PostgresOutboundRepository()).queue_text(
        conversation_id=cid,
        role="agent",
        text=text,
        idempotency_key=idempotency_key,
        metadata=metadata,
    )


async def _queue_ai_file(
    cid: uuid.UUID,
    path: str,
    caption: str,
    idempotency_key: str,
) -> QueuedOutbound:
    return await OutboundService(PostgresOutboundRepository()).queue_file(
        conversation_id=cid,
        role="agent",
        path=path,
        caption=caption,
        idempotency_key=idempotency_key,
    )


async def _gui_nhu_nguoi(
    _adapter,
    msg,
    cid,
    text: str,
    metadata: dict | None = None,
) -> list[QueuedOutbound]:
    """
    Gửi câu trả lời theo nhịp của một người thật đang nhắn tin.

    Ba việc, theo thứ tự:
      1. Dọn dấu hiệu lộ bot (markdown, chào lại, câu kết sáo rỗng) và tách
         khối dài thành 2-3 tin ngắn — xem agent/ai_agent/tu_nhien.py.
      2. Nghỉ giữa các tin đúng khoảng thời gian gõ chừng ấy chữ. Ba tin
         nhảy ra cùng một giây thì dù nội dung có tự nhiên đến mấy, khách
         vẫn biết ngay là máy.
      3. Giữ cờ "đang soạn tin" suốt quá trình để dashboard hiển thị đúng.

    Mỗi phần được ghi message + outbox trong cùng transaction. Provider chỉ
    được gọi bởi worker sau commit; vì thế kết quả ở đây là ``queued``, chưa
    phải ``delivered``.
    """
    lan_dau = await _la_tin_dau(cid)
    # Công tắc `NHIP_NGUOI_THAT` phải THẬT SỰ tắt được.
    #
    # Trước đây nó được khai trong `config.py` kèm chú thích "tắt đi thì gửi
    # một cục" — nhưng không ai đọc, nên tắt cũng không có tác dụng gì. Một
    # công tắc nói dối tệ hơn không có công tắc: người vận hành tưởng đã tắt
    # rồi đi tìm nguyên nhân ở chỗ khác.
    tins = (tu_nhien.lam_tu_nhien(text, lan_dau=lan_dau)
            if settings.nhip_nguoi_that else [text.strip()])
    tins = [t for t in tins if t]
    if not tins:
        return []

    queued: list[QueuedOutbound] = []
    for i, phan in enumerate(tins):
        queued.append(
            await _queue_ai_text(
                cid,
                phan,
                f"ai:{msg.dedupe_key}:part:{i}",
                metadata if i == 0 else None,
            )
        )
    runtime.clear_busy(cid)
    return queued


async def _la_tin_dau(cid) -> bool:
    """Agent đã nói câu nào trong hội thoại này chưa? Quyết định có chào không."""
    r = await db.fetchrow(
        "SELECT count(*) n FROM messages WHERE conversation_id = $1 AND role = 'agent'",
        cid,
    )
    return (r["n"] if r else 0) == 0


async def _ingest_inbound(msg: InboundMessage):
    """Commit inbox trước khi AI hoặc provider bên ngoài được gọi."""
    return await InboxService(PostgresInboxRepository()).ingest(msg)


logger = logging.getLogger("agent.xu_ly_tin_vao")

# Tuỳ chọn RIÊNG của một Trang trong `channel_accounts.metadata`. Cửa hàng
# có nhiều Trang thì mỗi Trang một quyết định: Trang bán lẻ ẩn SĐT, Trang
# tuyển cộng tác viên lại muốn để công khai.
TUY_CHON_AN_BINH_LUAN = "an_binh_luan_co_sdt"


async def che_do_an_binh_luan(account_id) -> str:
    """'bat' / 'tat' cho Trang này: tuỳ chọn riêng thắng cấu hình chung.

    Đọc CSDL hỏng thì lui về cấu hình chung VÀ ghi cảnh báo — không đoán
    "tắt" lặng lẽ: số điện thoại khách nằm công khai là thứ người trực cần
    biết.
    """
    try:
        r = await db.fetchrow(
            "SELECT metadata->>$2 AS v FROM channel_accounts WHERE id = $1",
            account_id, TUY_CHON_AN_BINH_LUAN)
    except Exception as exc:  # noqa: BLE001
        logger.warning("binh_luan: không đọc được tuỳ chọn riêng của Trang %s (%s), "
                       "dùng cấu hình chung", account_id, type(exc).__name__)
        r = None
    rieng = str((r or {}).get("v") or "")
    if rieng in ("bat", "tat"):
        return rieng
    return cau_hinh_dong.lay("AN_BINH_LUAN_CO_SDT")


LY_DO_BINH_LUAN = ("Khách bình luận dưới bài đăng — AI không trả lời bình luận, "
                   "cần nhân viên xem.")


async def _xu_ly_binh_luan(msg, cid: uuid.UUID) -> None:
    # `mode <> 'human'` + RETURNING: biết hội thoại VỪA đổi sang chờ người
    # hay người đã cầm sẵn — chỉ lần đầu mới báo.
    doi = await db.fetchrow(
        "UPDATE conversations SET status = 'escalated', mode = 'human', "
        "version = version + 1, updated_at = now() "
        "WHERE id = $1 AND mode <> 'human' RETURNING id", cid)
    if doi is not None:
        # ĐỔI CỜ KHÔNG PHẢI LÀ BÁO. Đây từng là đường chuyển người duy nhất
        # trong tệp chỉ UPDATE rồi thôi: bình luận nằm trong hộp thư chờ ai
        # đó tình cờ mở, và vòng canh SLA chuyển giao không bao giờ mở lượt
        # đo — nó tìm đúng sự kiện `conversation.escalated`
        # (agent/omnichannel/sla/sla_chuyen_giao.py) mà đường này không ghi.
        #
        # TRƯỚC bước ẩn bên dưới: bước ấy gọi ra Graph, chậm và có thể hỏng;
        # người trực phải biết có bình luận dù việc ẩn ra sao.
        await db.log_event("conversation.escalated", ref_id=cid, reason=LY_DO_BINH_LUAN)
        await thong_bao_noi_bo.bao_ai_chuyen_giao(cid, ly_do=LY_DO_BINH_LUAN)
    meta = msg.meta or {}
    if not meta.get("co_sdt") or await che_do_an_binh_luan(msg.account_id) != "bat":
        return
    # Ẩn là hành động CÔNG KHAI trên Trang của khách hàng — chỉ khi cửa hàng
    # bật. Hỏng thì ghi nhật ký cảnh báo, không nuốt: số điện thoại của
    # khách đang nằm công khai, người trực cần biết để ẩn tay.
    try:
        ad = await channels.get_for_account(msg.account_id)
        kq = await ad.an_binh_luan(str(meta.get("comment_id")))
        ok, chi_tiet = kq.ok, kq.detail
    except Exception as exc:  # noqa: BLE001 — ghi lại, không làm rơi tin
        ok, chi_tiet = False, f"{type(exc).__name__}: {exc}"[:200]
    await db.log_event(
        "binh_luan.da_an" if ok else "binh_luan.an_that_bai", ref_id=cid,
        comment_id=meta.get("comment_id"), chi_tiet=chi_tiet or None)


async def _giao_nguoi_khi_ai_khong_duoc_noi(cid: uuid.UUID, cho_phep: agent_bat.KetQua) -> None:
    """AI tắt hoặc bị chặn: hội thoại sang người VÀ báo nhân viên — tắt không phải là im."""
    await db.execute(
        "UPDATE conversations SET status = 'escalated', mode = 'human', "
        "version = version + 1, updated_at = now() "
        "WHERE id = $1",
        cid,
    )
    # Hội thoại người đã cầm rồi thì KHÔNG báo lại: họ đang làm, và
    # một tiếng chuông nữa chỉ làm loãng. Chỉ báo khi agent bị chặn vì
    # cấu hình — đó mới là lúc chưa ai biết mình phải vào.
    if "đã do người tiếp quản" not in cho_phep.ly_do:
        await db.log_event("conversation.escalated", ref_id=cid,
                           reason=cho_phep.ly_do)
        await thong_bao_noi_bo.bao_ai_chuyen_giao(cid, ly_do=cho_phep.ly_do)


async def _chuyen_nguoi_vi_khach_doi(doi_ngay: bool, cid: uuid.UUID, msg: InboundMessage) -> None:
    """Khách đòi gặp nhân viên: chuyển ngay bằng mã, không qua model."""
    if doi_ngay:
        await db.log_event(thong_bao_ai.SU_KIEN_DOI_GAP_NGUOI, ref_id=cid)
    await db.execute(
        "UPDATE conversations SET status = 'escalated', mode = 'human', "
        "version = version + 1, outcome = 'escalated', updated_at = now() "
        "WHERE id = $1", cid,
    )
    await db.log_event("conversation.escalated", ref_id=cid, reason="khách đòi gặp nhân viên")
    await thong_bao_noi_bo.bao_ai_chuyen_giao(cid, ly_do="Khách đòi gặp nhân viên.")
    # Báo khách ở MỌI chế độ, kể cả Gợi ý: câu báo là câu cố định trong
    # cấu hình, không phải lời model — và khách vừa đòi gặp người mà
    # nhận lại im lặng là đúng thứ vừa hứa sẽ không xảy ra.
    with suppress(Exception):
        ad = await channels.get_for_account(msg.account_id)
        await bao_nhan_vien_tiep_quan(ad, msg.conversation_ref, cid, "khách đòi gặp nhân viên")
        await bao_khach_dang_chuyen_nguoi(ad, msg.conversation_ref, cid)


async def _chuyen_nguoi_vi_chi_co_anh(
    cid: uuid.UUID, msg: InboundMessage, tu_dong_kq: tu_dong.KetQua,
) -> None:
    """Ảnh không kèm chữ: chuyển người, không để model đoán bệnh da qua ảnh."""
    await db.execute(
        "UPDATE conversations SET status = 'escalated', mode = 'human', "
        "version = version + 1, "
        "outcome = 'escalated', updated_at = now() WHERE id = $1", cid,
    )
    await db.log_event("conversation.escalated", ref_id=cid,
                       reason="khách gửi ảnh không kèm chữ")
    # Một dòng nhật ký không phải một người chịu trách nhiệm. Không
    # báo ai thì chuyện này chỉ được nhớ tới nếu tình cờ có ai mở
    # đúng hội thoại — và "tình cờ" không phải một cơ chế.
    await thong_bao_noi_bo.bao_ai_chuyen_giao(
        cid, ly_do="Khách gửi ảnh không kèm chữ — agent không đoán.")
    with suppress(Exception):
        # Quy tắc vừa gửi mẫu cho chính tin này thì khách đã có một câu
        # — câu báo chuyển người thứ hai là thừa (tu_dong.py, chính sách a).
        await adapter_bao_nguoi(msg, cid, bao_khach=not tu_dong_kq.da_gui_khach)


async def _doc_anh_khach(msg: InboundMessage, cid: uuid.UUID) -> tuple[str, list[dict]]:
    """Câu hỏi và các khối ảnh đưa cho model; tải ảnh hỏng thì nói rõ trong câu hỏi."""
    cau_hoi = msg.text
    khoi_anh: list[dict] = []
    if msg.attachments:
        async def _ghi_loi_anh(ly_do: str) -> None:
            await db.log_event("anh_khach.tai_that_bai", ref_id=cid,
                               ly_do=ly_do)

        from agent.omnichannel.media import media

        khoi_anh = await anh_khach.lay_khoi_anh(
            msg.attachments, ghi_loi=_ghi_loi_anh, ban_dia=media.ban_dia_theo_url)
        if not khoi_anh:
            cau_hoi = (f"[khách gửi kèm {len(msg.attachments)} tệp nhưng "
                           f"hệ thống KHÔNG tải về xem được] {msg.text}")
    return cau_hoi, khoi_anh


async def _bo_phan_hoi(
    cid: uuid.UUID, reply: brain.Reply, ho_so: agent_ho_so.HoSo, ingested: InboxIngestResult,
) -> bool:
    """Câu trả lời không còn được phép gửi: AI vừa bị tắt, hoặc hội thoại đã đi tiếp."""
    # CHỐT CUỐI LƯỢT (AI-Đ2.2): kiểm tra lại công tắc AI toàn cục từ PostgreSQL
    # ngay trước khi lưu bản nháp hoặc xếp hàng phản hồi gửi khách.
    kq_truoc_gui = await agent_bat.kiem_tra_tiep_tuc_luot(
        diem="truoc_phan_hoi", conversation_id=cid
    )
    if not kq_truoc_gui.duoc:
        await agent_bat.ghi_nhan_dung_luot(
            cid,
            ly_do=kq_truoc_gui.ly_do,
            chi_phi=float(reply.cost_usd or 0.0),
            diem="truoc_phan_hoi",
            dau_vet=_dau_vet_luot_khong_tin(reply, ho_so, "dung_do_tat"),
        )
        return True

    # PHẢN HỒI LỖI THỜI (DEV-03). Model mất vài giây tới vài chục giây; trong
    # lúc ấy khách có thể nhắn thêm, nhân viên có thể tiếp quản, hoặc hội
    # thoại đã được giải quyết. Gửi câu trả lời cho tin CŨ lúc đó là:
    #   - khách nhận hai câu trả lời cho hai tin, câu sau mâu thuẫn câu trước
    #     (lượt của tin mới đã có cả tin cũ trong lịch sử);
    #   - AI nói chen vào lúc người thật đang trả lời;
    #   - và đoạn cập nhật trạng thái ngay dưới ghi `mode='assist'` ĐÈ lên
    #     lựa chọn tiếp quản của nhân viên — kéo hội thoại về tay AI.
    # Bỏ câu trả lời, ghi lại lý do và chi phí đã tốn. NGOẠI LỆ: AI xin
    # chuyển người thì vẫn chuyển — tín hiệu "vượt thẩm quyền" (mang thai,
    # bệnh da…) không được mất chỉ vì khách nhắn thêm một tin.
    if not reply.escalate:
        ly_do_cu = await ly_do_loi_thoi(cid, ingested.message_id)
        if ly_do_cu:
            await db.execute(
                "UPDATE conversations SET cost_usd = cost_usd + $2 WHERE id = $1",
                cid, reply.cost_usd)
            await db.log_event("agent.superseded", ref_id=cid, ly_do=ly_do_cu,
                               cost_usd=reply.cost_usd, do_dai=len(reply.text or ""),
                               dau_vet=_dau_vet_luot_khong_tin(reply, ho_so, "bo_loi_thoi"))
            return True
    return False


async def _tu_gui_tra_loi(
    *, reply: brain.Reply, dau_vet: dict | None, adapter: ChannelAdapter, msg: InboundMessage,
    cid: uuid.UUID,
) -> list[QueuedOutbound] | None:
    """Xếp hàng câu trả lời rồi tới ảnh. None = nhân viên vừa tiếp quản, phải dừng lượt."""
    metadata = {
        "grounded": reply.grounded,
        "confidence": reply.confidence,
        "sources": reply.sources,
        "model": reply.model,
        "tokens_in": reply.tokens_in,
        "tokens_out": reply.tokens_out,
        "cache_read": reply.cache_read,
        "cost_usd": reply.cost_usd,
        "latency_ms": reply.latency_ms,
        "dau_vet_ai": dau_vet,
    }
    try:
        queued_parts = await _gui_nhu_nguoi(
            adapter, msg, cid, reply.text, metadata
        )
    except OutboundBlocked as exc:
        # Nhân viên tiếp quản hoặc giải quyết SAU bước kiểm lỗi thời mà
        # TRƯỚC lúc xếp hàng. Rơi xuống nhánh dưới là lưu nháp rồi ghi
        # `mode='assist'` đè lên lựa chọn của nhân viên — kéo hội thoại
        # về tay AI. Dừng ở đây, chỉ ghi chi phí và lý do.
        await db.execute(
            "UPDATE conversations SET cost_usd = cost_usd + $2 WHERE id = $1",
            cid, reply.cost_usd)
        await db.log_event("agent.superseded", ref_id=cid,
                           ly_do=f"chặn lúc xếp hàng: {exc}"[:200],
                           cost_usd=reply.cost_usd, do_dai=len(reply.text or ""),
                           dau_vet=dau_vet_ai.tom_tat(
                               dau_vet_ai.doi_ket_cuc(dau_vet, "chan_luc_xep_hang")))
        return None
    except Exception as exc:  # noqa: BLE001 — giữ draft để người gửi tay
        await db.log_event(
            "outbox.enqueue_error",
            ref_id=cid,
            error=f"{type(exc).__name__}: {exc}"[:500],
        )
        queued_parts = []

    # Ảnh đi SAU lời, không đi trước. Nhận ảnh trước khi biết đó là gì
    # thì khách phải tự đoán; nhận lời trước rồi thấy ảnh là đúng thứ
    # tự nhiên của một người bán hàng.
    for i, anh in enumerate(reply.anh_can_gui):
        try:
            await _queue_ai_file(
                cid,
                anh["duong_dan"],
                anh["ten"],
                f"ai:{msg.dedupe_key}:file:{i}",
            )
        except Exception as exc:  # noqa: BLE001 — một ảnh hỏng không chặn ảnh sau
            await db.log_event(
                "anh.queue_that_bai", ref_id=cid, ten=anh.get("ten", ""),
                ly_do=f"{type(exc).__name__}: {exc}"[:200],
            )
    return queued_parts


async def _luu_ban_nhap(dau_vet: dict | None, reply: brain.Reply, cid: uuid.UUID) -> dict | None:
    """Lưu câu trả lời làm bản nháp chờ người duyệt; dấu vết phải nói đúng là nháp."""
    # Rơi xuống nháp dù đã định tự gửi (xếp hàng hỏng): dấu vết phải nói
    # đúng điều đã xảy ra, không phải điều đã định.
    if dau_vet is not None and dau_vet.get("che_do", {}).get("tu_gui"):
        dau_vet = {**dau_vet, "che_do": {**dau_vet["che_do"], "tu_gui": False}}
        if not reply.escalate:
            dau_vet = dau_vet_ai.doi_ket_cuc(dau_vet, "ban_nhap")
    await db.execute(
        """
        INSERT INTO messages
            (conversation_id, role, content, delivered, direction,
             delivery_status, grounded, confidence, sources, model,
             tokens_in, tokens_out, cache_read, cost_usd, latency_ms,
             dau_vet_ai)
        VALUES (
            $1,'agent',$2,false,'outbound','draft',$3,$4,$5,$6,$7,$8,$9,$10,$11,$12
        )
        """,
        cid,
        reply.text,
        reply.grounded,
        reply.confidence,
        reply.sources,
        reply.model,
        reply.tokens_in,
        reply.tokens_out,
        reply.cache_read,
        reply.cost_usd,
        reply.latency_ms,
        dau_vet,
    )
    return dau_vet


async def _cap_nhat_hoi_thoai(
    cid: uuid.UUID, reply: brain.Reply, status: str, stored_draft: bool,
) -> None:
    """Cộng chi phí và số tin; chỉ đổi trạng thái khi hội thoại vẫn là của AI."""
    # Trạng thái chỉ ghi khi hội thoại VẪN là của AI: chưa ai tiếp quản, chưa
    # ai giải quyết. Model chạy vài chục giây; trong lúc ấy nhân viên có thể
    # bấm "Nhận" (ghi đè `human` bằng `assist` là kéo hội thoại về tay AI)
    # hoặc "Giải quyết" (ghi `escalated` lên `resolved` là trạng thái lai kẹt
    # mãi — rà soát 16.11.2026). Chi phí và số tin thì luôn ghi: tiền đã tốn.
    # `version` chỉ tăng khi trạng thái đổi, kẻo màn hình người đang cầm
    # hội thoại nhận 409 "đã thay đổi" vì một lần cộng chi phí.
    await db.execute(
        """
        UPDATE conversations
        SET cost_usd = cost_usd + $2,
            msg_count = msg_count + $4,
            status = CASE WHEN mode <> 'human' AND state NOT IN ('resolved', 'closed')
                          THEN $3 ELSE status END,
            mode = CASE
                WHEN mode = 'human' OR state IN ('resolved', 'closed') THEN mode
                WHEN $3 = 'escalated' THEN 'human'
                WHEN $3 = 'assist' THEN 'assist'
                ELSE mode
            END,
            version = version + CASE
                WHEN mode <> 'human' AND state NOT IN ('resolved', 'closed') THEN 1
                ELSE 0 END,
            outcome = CASE
                WHEN $3 = 'escalated' AND mode <> 'human'
                     AND state NOT IN ('resolved', 'closed') THEN 'escalated'
                ELSE outcome END,
            updated_at = now()
        WHERE id = $1
        """,
        cid,
        reply.cost_usd,
        status,
        1 if stored_draft else 0,
    )


async def _ghi_so_va_bao_nguoi(
    *, queued_parts: list[QueuedOutbound], cid: uuid.UUID, reply: brain.Reply,
    dau_vet: dict | None, stored_draft: bool, adapter: ChannelAdapter, msg: InboundMessage,
) -> None:
    """Nhật ký kết quả lượt, nối đề xuất vào tin, báo người duyệt hoặc người tiếp quản."""
    # KẾT QUẢ LƯỢT — một dòng nhật ký. Trước bản này "AI đã tự gửi" và "AI
    # đã soạn nháp" là hai việc quan trọng nhất của AI mà KHÔNG để lại dòng
    # nhật ký nào: chỉ lần ra được bằng cách đọc bảng tin nhắn.
    if queued_parts:
        await _ghi_ket_qua_luot(cid, reply, "ai.tu_gui", dau_vet, len(queued_parts))
    elif stored_draft and (reply.text or "").strip():
        await _ghi_ket_qua_luot(cid, reply, "ai.soan_nhap", dau_vet, 1)

    # Đề xuất hành động lượt này sinh ra (mục 17) trỏ về đúng tin AI vừa lưu,
    # để thẻ đề xuất mở được "Xem căn cứ" của lượt ấy.
    de_xuat_ids = [c["ket_qua"]["de_xuat_id"] for c in (getattr(reply, "cong_cu", None) or [])
                   if isinstance(c, dict) and isinstance(c.get("ket_qua"), dict)
                   and c["ket_qua"].get("de_xuat_id")]
    if de_xuat_ids:
        from agent.ai_agent import uy_quyen

        await uy_quyen.gan_tin_nhan(cid, de_xuat_ids)

    # Bản nháp nằm chờ người duyệt (chế độ Gợi ý, hoặc xếp hàng gửi hỏng):
    # báo người duyệt. Không báo thì nháp chỉ hiện ra khi có ai tình cờ mở
    # đúng hội thoại, còn khách thì chờ. Nhánh chuyển người ngay dưới tự báo
    # — một chuyện một tiếng chuông, không hai.
    if stored_draft and not reply.escalate and (reply.text or "").strip():
        await thong_bao_noi_bo.bao_can_duyet_nhap(cid)

    if reply.escalate:
        await db.log_event(
            "conversation.escalated", ref_id=cid, reason=reply.escalate_reason
        )
        await thong_bao_noi_bo.bao_ai_chuyen_giao(
            cid, ly_do=reply.escalate_reason or "agent không xử lý được")
        await bao_nhan_vien_tiep_quan(
            adapter, msg.conversation_ref, cid,
            reply.escalate_reason or "agent không xử lý được",
            tom_tat=msg.text[:200],
        )


async def _hoan_tat_luot(
    *, cid: uuid.UUID, reply: brain.Reply, adapter: ChannelAdapter, msg: InboundMessage,
    ho_so: agent_ho_so.HoSo,
) -> None:
    """Đưa câu trả lời tới khách hoặc tới người duyệt, rồi ghi sổ lượt."""
    # Chế độ assist: soạn nhưng KHÔNG gửi, chờ người duyệt — theo chế độ
    # CHUNG, và theo cờ "Duyệt trước khi gửi" nhân viên đặt cho RIÊNG hội
    # thoại này (migration 0052). Đọc lúc gửi, không đọc lúc nhận tin: nhân
    # viên có thể bấm trong vài giây model đang soạn.
    duyet_rieng = await db.fetchrow(
        "SELECT duyet_truoc_khi_gui FROM conversations WHERE id = $1", cid)
    co_duyet_rieng = bool(duyet_rieng and duyet_rieng.get("duyet_truoc_khi_gui"))
    che_do_chung = luot_ai.che_do_khong_nang_quyen(runtime.mode())
    auto_send = (che_do_chung == "auto" and not reply.escalate
                 and not co_duyet_rieng)
    gui_thang = auto_send and await adapter.can_send_now(msg.conversation_ref)
    # Dấu vết "vì sao AI nói câu này" của TỪNG tin (migration 0053). Dựng ở
    # đây chứ không trong `respond()`: hồ sơ kênh, chế độ chung và cờ duyệt
    # riêng chỉ tầng này biết. Hỏng thì tin vẫn đi, nhưng phải để lại dấu:
    # một dấu vết thiếu lặng lẽ là đúng thứ tính năng này sinh ra để chống.
    try:
        dau_vet: dict | None = dau_vet_ai.dung(
            reply, ho_so=ho_so, che_do_chung=che_do_chung,
            duyet_rieng=co_duyet_rieng, tu_gui=gui_thang, luot=luot_ai.hien_tai())
    except Exception as exc:  # noqa: BLE001 — dấu vết không được chặn câu trả lời
        dau_vet = None
        await db.log_event("dau_vet_ai.loi", ref_id=cid,
                           ly_do=f"{type(exc).__name__}: {exc}"[:200])
    queued_parts: list[QueuedOutbound] = []
    if gui_thang:
        da_xep = await _tu_gui_tra_loi(
            reply=reply, dau_vet=dau_vet, adapter=adapter, msg=msg, cid=cid,
        )
        if da_xep is None:
            return
        queued_parts = da_xep

    # Chuyển người mà không nói gì với khách là để họ ngồi im không biết có
    # ai thấy tin của mình chưa. Nhân viên thì đã có thông báo và hàng chờ,
    # còn khách thì chịu toàn bộ khoảng lặng đó.
    #
    # Gửi câu CỐ ĐỊNH trong cấu hình chứ không gửi lời model vừa sinh ra:
    # lúc chuyển người là lúc agent đã tự nhận không đủ thẩm quyền, nên đó
    # chính là lúc không nên để nó tự chọn chữ. Câu cố định không thể chứa
    # lời khuyên, không thể hứa gì, và không thể vi phạm quảng cáo.
    #
    # Chỉ ở chế độ auto. Chế độ assist thì người duyệt mọi thứ, tự gửi thêm
    # một câu là đi ngược ý nghĩa của chế độ đó.
    elif reply.escalate and runtime.mode() == "auto" and che_do_chung == "auto":
        await bao_khach_dang_chuyen_nguoi(adapter, msg.conversation_ref, cid)

    # Khi đã enqueue, OutboundService đã tạo message cùng transaction với job.
    # Chỉ lưu bản nháp ở đây cho assist/escalate hoặc khi enqueue hỏng.
    stored_draft = not queued_parts
    if stored_draft:
        dau_vet = await _luu_ban_nhap(dau_vet, reply, cid)

    status = (
        "escalated" if reply.escalate else ("auto" if queued_parts else "assist")
    )
    await _cap_nhat_hoi_thoai(cid, reply, status, stored_draft)

    await _ghi_so_va_bao_nguoi(
        queued_parts=queued_parts, cid=cid, reply=reply, dau_vet=dau_vet,
        stored_draft=stored_draft, adapter=adapter, msg=msg,
    )


@luot_ai.pham_vi_luot
async def handle_inbound(msg: InboundMessage) -> None:
    """Toàn bộ luồng xử lý một tin nhắn đến."""
    # ĐỌC: ══ ĐIỂM VÀO CỦA MỌI TIN NHẮN, MỌI KÊNH ═══════════════════════════
    # ĐỌC: Đọc hàm này TRƯỚC khi đọc lifespan(). Nó là một đầu của luồng;
    # ĐỌC: agent/ai_agent/agent.py:respond() là phần giữa; outbox worker là đầu kia.
    # ĐỌC:
    # ĐỌC: Địa chỉ trong bản đồ ba chặng: TRẠM B1. Bản đồ đầy đủ, gồm cả
    # ĐỌC: chặng cài kỹ năng, ở agent/ky_nang/__init__.py.
    # ĐỌC:
    # ĐỌC: Thứ tự sáu việc, và thứ tự này quan trọng:
    # ĐỌC:   1. _ingest_inbound  → chống trùng, lưu tin, COMMIT
    # ĐỌC:      tin NHÓM Zalo     → giao người, AI KHÔNG BAO GIỜ nói trong nhóm
    # ĐỌC:   2. kiểm standby / mode=human → người thật đang phụ trách thì đứng ngoài
    # ĐỌC:   3. ảnh KHÔNG kèm chữ → chuyển người NGAY, mô hình không được nhìn
    # ĐỌC:   4. _history(cid)    → lấy lượt trước, BỎ tin vừa lưu
    # ĐỌC:   5. brain.respond()  → cửa vào lõi agent
    # ĐỌC:   6. _gui_nhu_nguoi   → tách 2–3 tin, ghi message + outbox CÙNG transaction
    # ĐỌC:
    # ĐỌC: Nguyên tắc xuyên suốt: COMMIT XONG MỚI GỌI RA NGOÀI. App chết đúng
    # ĐỌC: giây đó thì tin vẫn còn, và worker sẽ gửi lại sau.
    ingested = await _ingest_inbound(msg)
    if ingested.duplicate:
        return
    if ingested.conversation_id is None:
        raise RuntimeError("inbox ingest không trả conversation_id")
    cid: uuid.UUID = ingested.conversation_id
    conv = {
        "id": cid,
        "status": ingested.conversation_status or "auto",
        "mode": ingested.conversation_mode or "auto",
    }

    # TIN NHÓM ZALO -> CHỈ NGƯỜI. Quyết định của chủ dự án (20.11.2026).
    #
    # Đặt TRƯỚC mọi nhánh khác, kể cả quy tắc tự động và CSAT: trong nhóm,
    # mọi câu máy tự nói — trả lời AI, "em là trợ lý AI", câu báo chuyển
    # người, mẫu tự động, câu hỏi chấm điểm — đều gửi cho CẢ NHÓM, những
    # người không hỏi gì. Đã xảy ra thật: AI soạn câu tư vấn mỹ phẩm vào
    # nhóm khoá luận, và trí nhớ riêng về một thành viên bị đọc vào câu trả
    # lời trong nhóm. Lưới thứ hai nằm ở outbox (`_ensure_role_allowed`).
    if msg.la_nhom or getattr(ingested, "la_nhom", False):
        await _giao_nguoi_tin_nhom(cid, conv, getattr(ingested, "conversation_state", None))
        return

    # TIN VỀ QUA `standby` — người thật đang phụ trách hội thoại này.
    #
    # Meta đã chuyển quyền cho Page Inbox, nghĩa là nhân viên đang trả lời
    # khách ở đó. Tin vẫn phải LƯU để hồ sơ khách không đứt một đoạn, nhưng
    # agent tuyệt đối không được nói chen vào.
    #
    # Đặt cờ `escalated` luôn: nếu hội thoại chưa được đánh dấu (ví dụ quyền
    # bị app khác giành, không đi qua đường chuyển người của ta) thì đây là
    # lần duy nhất hệ thống biết được điều đó — nên phải BÁO, không chỉ đổi
    # cờ. Hội thoại đã giải quyết thì mở lại trước. Xem hàm bên dưới.
    if (msg.meta or {}).get("standby"):
        await _giao_nguoi_tin_standby(
            cid, conv, getattr(ingested, "conversation_state", None))
        return

    # BÌNH LUẬN dưới bài đăng: lưu, chuyển người, ẩn nếu có SĐT.
    #
    # Agent KHÔNG tự trả lời: Meta chỉ cho trả lời riêng MỘT tin mỗi bình
    # luận, còn agent tách câu trả lời thành 2–3 tin — tin thứ hai trở đi
    # chết trong outbox. Xem agent/channels/binh_luan_meta.py.
    if (msg.meta or {}).get("loai") == "binh_luan":
        await _xu_ly_binh_luan(msg, cid)
        return

    # Hội thoại ĐÃ GIẢI QUYẾT nhận tin mới: hoặc là điểm CSAT đang chờ (ghi
    # điểm, đóng lại, agent đứng ngoài), hoặc là một lượt phục vụ mới (mở
    # lại, trả cho agent). Xem agent/omnichannel/handover/giai_quyet.py.
    # Chỉ hội thoại đang ĐÓNG mới cần xét: không thêm truy vấn nào vào
    # đường đi của tin thường.
    #
    # Xét `state`, không chỉ `status`: trước 16.11.2026 hội thoại được giải
    # quyết đúng lúc AI đang soạn một câu chuyển người bị ghi thành
    # `state='resolved'` + `status='escalated'` — không `closed` nên không
    # bao giờ mở lại, khách nhắn bao nhiêu cũng rơi vào một hội thoại đã
    # đóng. Dữ liệu kẹt như thế vẫn còn, nên đường mở lại phải nhận ra nó.
    if (conv["status"] == "closed"
            or getattr(ingested, "conversation_state", None) == "resolved"):
        if await giai_quyet.ghi_diem_neu_la_csat(cid, msg.text or ""):
            return
        if await giai_quyet.mo_lai_neu_da_giai_quyet(cid):
            conv["status"], conv["mode"] = "auto", "auto"

    # QUY TẮC TỰ ĐỘNG của cửa hàng (agent/omnichannel/automation/tu_dong.py) — chạy
    # TRƯỚC agent: quy tắc "chuyển người" phải chặn được agent ngay ở tin
    # này, không phải từ tin sau. Quy tắc không còn gửi tin (BA-AI-06) — chỉ
    # gắn nhãn, tạo việc, chuyển người. Hỏng thì tự ghi nhật ký, không chặn.
    tu_dong_kq = await tu_dong.chay_tin_khach(msg, cid)
    # Agent có được trả lời hội thoại này không — ba nấc: công tắc toàn cục,
    # bật/tắt theo TÀI KHOẢN KÊNH, và người đã tiếp quản hội thoại. Hỏi MỘT
    # lần: tin tự động ngay dưới nhường AI theo đúng câu trả lời này.
    cho_phep = (agent_bat.KetQua(False, "quy tắc tự động đã chuyển người")
                if tu_dong_kq.dung_agent
                else await agent_bat.agent_duoc_tra_loi(msg.account_id, conv))
    doi_ngay = thong_bao_ai.khach_doi_gap_nguoi(msg.text or "")
    doi_gap = cho_phep.duoc and (doi_ngay or await thong_bao_ai.da_doi_gap_nguoi(cid))
    anh_khong_chu = bool(msg.attachments) and not msg.text.strip()
    # TIN NHẮN TỰ ĐỘNG (agent/omnichannel/automation/tin_tu_dong.py) — CHỖ GỌI DUY NHẤT.
    # Sau quy tắc (câu báo chuyển người của quy tắc thắng), sau khi biết AI
    # có trả lời không (để nhường), trước mọi nhánh còn lại. Khách đòi gặp
    # người / gửi ảnh không chữ mà AI đang phụ trách thì nhánh dưới gửi câu
    # báo chuyển người — tin tự động nhường câu ấy.
    sap_chuyen = doi_gap or (cho_phep.duoc and anh_khong_chu)
    tin_td = await tin_tu_dong.chay_tin_khach(
        msg, cid, ai_phu_trach=cho_phep.duoc and not sap_chuyen,
        cau_bao_chuyen_nguoi=tu_dong_kq.da_gui_khach or sap_chuyen,
        tin_khach_id=getattr(ingested, "message_id", None))
    if tu_dong_kq.dung_agent:
        return

    # TẮT KHÔNG PHẢI LÀ IM. Hội thoại chuyển sang người VÀ báo nhân viên
    # (thông báo nội bộ + tin báo ngoài). Bỏ vế thứ hai thì "agent là tuỳ
    # chọn" biến thành "kênh chết im lặng": tin vào, không ai trả lời, và
    # dashboard vẫn xanh vì không có gì hỏng cả.
    if not cho_phep.duoc:
        await _giao_nguoi_khi_ai_khong_duoc_noi(cid, cho_phep)
        return

    # KHÁCH ĐÒI GẶP NGƯỜI -> chuyển ngay, không qua model. Câu thông báo AI
    # (thong_bao_ai.py) hứa "nhắn gặp nhân viên là gặp người"; lời hứa ấy
    # giữ bằng mã — NĐ 356/2025 Điều 10 khoản 3 cho khách quyền không bị xử
    # lý tự động, và để model tự hiểu là có lúc nó "dạ em hỗ trợ mình luôn".
    if doi_gap:
        await _chuyen_nguoi_vi_khach_doi(doi_ngay, cid, msg)
        return

    # KHÁCH GỬI ẢNH KHÔNG KÈM CHỮ -> CHUYỂN NGƯỜI, KHÔNG ĐOÁN
    # -------------------------------------------------------
    # Model đang chạy nhìn được ảnh, nhưng đó không phải lý do để nó trả
    # lời. Người ta chụp chỗ da đang có vấn đề thay vì tả bằng lời — và
    # nhìn ảnh da rồi khuyên dùng gì chính là chẩn đoán, đúng việc mà
    # prompt đã cấm và `_bat_buoc_chuyen` đã chặn khi khách MÔ TẢ bằng chữ.
    # Chặn chữ mà bỏ lọt ảnh thì chốt tuân thủ chỉ là hình thức: khách nào
    # gửi ảnh là đi vòng qua được.
    #
    # Ảnh CÓ kèm chữ thì đi đường thường: câu chữ cho agent đủ căn cứ để
    # biết mình có đủ thẩm quyền hay không, và các lớp lưới cũ vẫn chạy.
    if anh_khong_chu:
        await _chuyen_nguoi_vi_chi_co_anh(cid, msg, tu_dong_kq)
        return

    # TIN TỰ ĐỘNG ĐÃ TRẢ LỜI TIN NÀY -> AI NHƯỜNG (chỉ câu từ khoá bật «Trả
    # lời thay AI»). Đặt SAU các nhánh chuyển người ở trên: agent tắt theo
    # kênh, khách đòi gặp người, ảnh không kèm chữ vẫn phải giao người và
    # báo nhân viên — một câu tự động không được nuốt mất việc ấy. Đặt
    # TRƯỚC "em là trợ lý AI": AI không nói gì thì câu ấy là nói sai.
    if tin_td.ai_nhuong:
        await db.log_event("tin_tu_dong.ai_nhuong", ref_id=cid, tin=(tin_td.ten or "")[:80])
        return

    # TỪ ĐÂY LÀ MỘT LƯỢT AI: mọi dòng nhật ký bên dưới — tra tài liệu, gọi
    # công cụ, lên đơn, chuyển người, trả lời — mang chung một `luot_id`
    # (agent/ai_agent/observability/luot_ai.py). Mở ở đây chứ không sớm hơn: các nhánh phía
    # trên là hệ thống quyết định, AI chưa chạy. Đóng lượt: decorator
    # `pham_vi_luot` của hàm này, ở MỌI lối ra.
    luot_ai.bat_dau(cid, getattr(ingested, "message_id", None), che_do=runtime.mode())

    # Agent SẮP trả lời: báo khách đang nói với trợ lý AI (một lần mỗi hội
    # thoại). Đặt ở đây chứ không sớm hơn: các nhánh phía trên đều là lúc
    # NGƯỜI tiếp khách, và "em là trợ lý AI" khi ấy là nói sai.
    await thong_bao_ai.gui_neu_chua(msg, cid)

    history = await _history(cid)

    runtime.mark_busy(cid)          # dashboard vẽ bong bóng "đang soạn tin"
    # Và báo luôn cho kênh, để KHÁCH cũng thấy — không chỉ người vận hành.
    # Màn hình im lặng rồi bỗng hiện ra một đoạn dài là dấu hiệu máy trả
    # lời; thấy "đang soạn tin" thì cảm giác hoàn toàn khác.
    adapter = await channels.get_for_account(msg.account_id)
    with suppress(Exception):
        await adapter.bao_dang_go(msg.conversation_ref, True)
    try:
        # Agent phải BIẾT là có ảnh. Không nói thì nó trả lời câu chữ như
        # thể ảnh không tồn tại — khách gửi ảnh kèm "cái này còn hàng
        # không ạ?" mà nhận về câu hỏi lại "mình muốn hỏi sản phẩm nào ạ?".
        # Agent NHÌN ĐƯỢC ảnh khách gửi.
        #
        # Bản trước nói thẳng với model "[bạn KHÔNG xem được nội dung ảnh]" —
        # trung thực và đúng lúc đó, nhưng nghĩa là mọi ca khách gửi ảnh đều
        # phải chuyển người: ảnh sản phẩm muốn mua, ảnh hàng nhận được bị vỡ,
        # ảnh màn hình chuyển khoản.
        #
        # Tải ảnh hỏng thì rơi về đúng hành vi cũ, không làm đứt lượt trả
        # lời: tin nhắn của khách mới là việc chính.
        cau_hoi, khoi_anh = await _doc_anh_khach(msg, cid)

        # Hồ sơ agent của KÊNH này. Chưa gán thì `cho_kenh` trả hồ sơ mặc
        # định, mang đúng ngưỡng toàn cục — nên không cần rẽ nhánh ở đây.
        ho_so = await agent_ho_so.cho_kenh(msg.account_id)
        reply = await brain.respond(
            conversation_id=cid, history=history, question=cau_hoi,
            customer_ref=msg.customer_ref, channel=msg.channel,
            anh=khoi_anh or None, ho_so=ho_so,
        )
    except agent_bat.DungLuotAI as exc:
        # Lượt AI bị dừng có chủ ý do công tắc đã tắt hoặc không đọc được cấu
        # hình runtime: kết thúc sạch, KHÔNG coi là lỗi kỹ thuật (`agent.error`),
        # KHÔNG gửi fallback khách và KHÔNG kích hoạt retry.
        await agent_bat.ghi_nhan_dung_luot(
            cid,
            ly_do=exc.ly_do,
            chi_phi=float(getattr(exc, "chi_phi_da_tieu", 0.0) or 0.0),
            diem=exc.diem or "giua_luot",
        )
        return
    except Exception as exc:  # noqa: BLE001 — suy giảm êm, không bao giờ im lặng
        # Nếu AI đã bị tắt trong lúc gọi LLM/công cụ rồi rơi vào nhánh lỗi,
        # không gửi câu fallback cho khách và không phát cảnh báo sự cố giả.
        kq_con_bat = await agent_bat.kiem_tra_tiep_tuc_luot(
            diem="nhanh_loi", conversation_id=cid
        )
        if not kq_con_bat.duoc:
            await agent_bat.ghi_nhan_dung_luot(
                cid,
                ly_do=kq_con_bat.ly_do,
                chi_phi=float(getattr(exc, "chi_phi_da_tieu", 0.0) or 0.0),
                diem=f"nhanh_loi:{type(exc).__name__}",
            )
            return
        # Chuyển người ĐỦ như mọi nhánh khác (công việc, báo nhân viên, báo
        # khách, cộng chi phí) và báo động khi lỗi lặp — xem agent_loi.py.
        # Bản trước chỉ đổi trạng thái + ghi `agent.error`: khoá API hỏng là
        # mọi tin khách rơi vào đây, không ai được giao, không ai được báo.
        from agent.omnichannel.automation import agent_loi

        await agent_loi.chuyen_nguoi_vi_agent_loi(msg, cid, adapter, exc)
        return
    finally:
        runtime.clear_busy(cid)
        with suppress(Exception):
            await adapter.bao_dang_go(msg.conversation_ref, False)

    if await _bo_phan_hoi(cid, reply, ho_so, ingested):
        return

    return await _hoan_tat_luot(cid=cid, reply=reply, adapter=adapter, msg=msg, ho_so=ho_so)


async def _ghi_ket_qua_luot(cid: uuid.UUID, reply, kind: str,
                            dau_vet: dict | None, so_tin: int) -> None:
    """
    Dòng nhật ký kết quả của lượt AI: chế độ, căn cứ, lưới, có chuyển người.

    Ghi SỐ ĐO và NHÃN, không chép câu trả lời: `events` không phải chỗ nhân
    bản chữ gửi khách (xem `tin_nhan.sua_ban_nhap`). Câu trả lời và căn cứ
    đầy đủ nằm ở `messages.dau_vet_ai`, nối về đây bằng `luot_id`.

    `muc_uy_quyen` để trống có chủ ý: mức uỷ quyền của AI (phiếu việc mục 17)
    chưa có. Khoá có sẵn để màn Nhật ký có cột, và bản sau chỉ việc điền.
    """
    try:
        dv = dau_vet or {}
        che_do = dv.get("che_do") or {}
        tc = dv.get("tin_cay") or {}
        detail = {
            "che_do": che_do.get("chung") or runtime.mode(),
            "duyet_rieng": bool(che_do.get("duyet_rieng")),
            "ho_so": (dv.get("ho_so") or {}).get("ten"),
            # Điểm THEO BẰNG CHỨNG (dau_vet_ai.tinh_tin_cay). Dấu vết hỏng thì
            # None — không lấy điểm khớp RAG điền thế dưới cùng tên: đó là hai
            # con số khác nghĩa, và điền thế là xanh giả.
            "diem_tin_cay": tc.get("diem"),
            "muc_tin_cay": tc.get("muc"),
            "diem_khop": round(float(getattr(reply, "confidence", 0) or 0), 3),
            "ket_cuc": ((dv.get("kiem_soat") or {}).get("ket_cuc") or {}).get("ma"),
            "giao_dich": [{"ten": g.get("ten"), "ket_qua": g.get("ket_qua")}
                          for g in dv.get("giao_dich") or []],
            "nguong": tc.get("nguong"),
            "co_can_cu": bool(getattr(reply, "grounded", False)),
            "luoi": getattr(reply, "luoi_bat", None),
            "chuyen_nguoi": bool(getattr(reply, "escalate", False)),
            "cong_cu": [str(c.get("ten", "")) for c in
                        list(getattr(reply, "cong_cu", None) or [])[:8]
                        if isinstance(c, dict)],
            "so_tin": so_tin,
            "model": getattr(reply, "model", "") or "",
            "cost_usd": float(getattr(reply, "cost_usd", 0) or 0),
            "muc_uy_quyen": None,
        }
    except Exception as exc:  # noqa: BLE001 — nhật ký không được chặn lượt trả lời
        detail = {"loi_dung_chi_tiet": f"{type(exc).__name__}: {exc}"[:200]}
    await db.log_event(kind, actor="agent", ref_id=cid, **detail)


def _dau_vet_luot_khong_tin(reply, ho_so, ket_cuc: str) -> dict | None:
    """
    Dấu vết GỌN cho lượt AI không để lại tin nhắn (bỏ vì lỗi thời, dừng vì
    tắt AI) — gắn vào chính dòng nhật ký của lượt ấy.

    Lượt bị bỏ vẫn có thể đã lên đơn hay tạo đề xuất trong `respond()`. Trước
    bản này việc ấy chỉ còn ở các dòng `cong_cu.goi` rời rạc, và lượt hiện ra
    như "không làm gì". Hỏng thì trả None: dấu vết không được chặn lối ra.
    """
    try:
        dv = dau_vet_ai.dung(
            reply, ho_so=ho_so,
            che_do_chung=luot_ai.che_do_khong_nang_quyen(runtime.mode()),
            duyet_rieng=False, tu_gui=False, luot=luot_ai.hien_tai(), ket_cuc=ket_cuc)
        return dau_vet_ai.tom_tat(dv)
    except Exception:  # noqa: BLE001
        logger.warning("không dựng được dấu vết lượt không tin", exc_info=True)
        return None


LY_DO_TIN_NHOM = "Tin trong nhóm Zalo — AI không trả lời trong nhóm, cần nhân viên xem."


async def _giao_nguoi_tin_nhom(cid: uuid.UUID, conv: dict, state: str | None) -> None:
    """
    Tin nhóm: lưu rồi (bước ingest), giao cho người, AI đứng ngoài hẳn.

    Cùng khuôn với đường "agent bị tắt cho kênh này": đổi sang người và
    BÁO nhân viên (`thong_bao_noi_bo.bao_ai_chuyen_giao` — một thông báo
    chưa đọc mỗi người mỗi hội thoại). Không báo thì tin nhóm vào hộp thư
    rồi nằm đó — "AI không trả lời" biến thành "không ai trả lời".

    KHÔNG gửi gì vào nhóm: không câu báo chuyển người, không "em là trợ lý
    AI". Đó là khác biệt duy nhất với đường chuyển người thường, và là cả
    lý do của hàm này.

    Hội thoại nhóm ĐÃ GIẢI QUYẾT mà có tin mới thì mở một lượt mới (chu kỳ
    SLA mới — `mo_lai_neu_da_giai_quyet`) rồi giao người, đúng như hội thoại
    riêng được mở lại; chỉ khác là trả cho người chứ không trả cho AI. Để
    nguyên "đã giải quyết" thì tin mới chỉ là một con số chưa đọc trên một
    hội thoại đã đóng, và hàng chờ người không bao giờ thấy nó.
    """
    if conv.get("status") == "closed" or state == "resolved":
        await giai_quyet.mo_lai_neu_da_giai_quyet(cid)
    doi = await db.fetchrow(
        "UPDATE conversations SET status = 'escalated', mode = 'human', "
        "version = version + 1, updated_at = now() "
        "WHERE id = $1 AND mode <> 'human' AND state NOT IN ('resolved', 'closed') "
        "RETURNING id", cid)
    # Người đã cầm rồi thì không báo lại — họ đang làm (giống nhánh
    # `agent_duoc_tra_loi` bên dưới).
    if doi is None:
        return
    await db.log_event("conversation.escalated", ref_id=cid, reason=LY_DO_TIN_NHOM)
    await thong_bao_noi_bo.bao_ai_chuyen_giao(cid, ly_do=LY_DO_TIN_NHOM)


LY_DO_STANDBY = ("Khách nhắn khi nhân viên đang phụ trách ở hộp thư Trang (Messenger) — "
                 "AI đứng ngoài, cần nhân viên xem.")


async def _giao_nguoi_tin_standby(cid: uuid.UUID, conv: dict, state: str | None) -> None:
    """
    Tin `standby`: giao người (`escalated`) VÀ báo nhân viên; AI đứng ngoài.

    Cùng khuôn với `_giao_nguoi_tin_nhom`. Trước bản này nhánh standby chỉ
    chạy một câu UPDATE rồi `return`, và hỏng im lặng ở hai chỗ:

    * Hội thoại ĐÃ GIẢI QUYẾT: câu UPDATE không khớp dòng nào (chốt `state
      NOT IN` bên dưới), còn `return` thì đứng TRƯỚC nhánh mở lại của luồng
      thường. Khách nhắn lại mà hội thoại vẫn "đã xong" — không mở lại,
      không vào hàng chờ người, không ai được báo. Nay mở một lượt mới bằng
      đúng hàm mở lại của luồng thường (chu kỳ SLA mới) rồi mới giao người.
    * Hội thoại đang ở tay AI (`auto`/`assist`): đổi cờ mà không ghi sự kiện
      `conversation.escalated`, nên không ai được báo và SLA chuyển giao
      không mở lượt đo.

    CHỐT `state NOT IN ('resolved', 'closed')` VẪN GIỮ, có chủ ý (rà soát
    16.11.2026): ghi `status='escalated'` lên một hội thoại còn đóng là
    trạng thái lai — hộp thư coi nó đã xong, hàng chờ người coi nó đang chờ,
    và không đường nào dọn nó. Mở lại TRƯỚC rồi mới UPDATE nên chốt này chỉ
    còn chặn ca hàm mở lại không mở được.

    KHÔNG giành lại thread control với Meta: standby nghĩa là người thật
    đang trả lời khách ở Page Inbox, giành quyền là cắt ngang họ. Và KHÔNG
    xét điểm CSAT như luồng thường: nhánh ấy tự gửi câu cảm ơn, mà standby
    là lúc máy không được tự nói với khách — con số khách nhắn lúc này để
    NGƯỜI đọc.
    """
    if conv.get("status") == "closed" or state == "resolved":
        await giai_quyet.mo_lai_neu_da_giai_quyet(cid)
    doi = await db.fetchrow(
        "UPDATE conversations SET status = 'escalated', mode = 'human', "
        "version = version + 1, updated_at = now() "
        "WHERE id = $1 AND mode <> 'human' AND state NOT IN ('resolved', 'closed') "
        "RETURNING id", cid)
    # Người đã cầm rồi (ca thường gặp: ta chuyển người, khách nhắn tiếp cho
    # nhân viên) thì không báo lại ở mỗi tin — họ đang làm.
    if doi is None:
        return
    await db.log_event("conversation.escalated", ref_id=cid, reason=LY_DO_STANDBY)
    await thong_bao_noi_bo.bao_ai_chuyen_giao(cid, ly_do=LY_DO_STANDBY)


async def adapter_bao_nguoi(msg: InboundMessage, cid: uuid.UUID, *, bao_khach: bool = True) -> None:
    """
    Báo cả hai phía khi chuyển người: khách nhận một câu, nhân viên nhận
    ghi chú trong hộp thư của kênh.

    Tách ra dùng chung vì nhánh "ảnh không kèm chữ" thoát sớm, không đi qua
    đoạn báo chuyển người ở cuối `handle_inbound`. Không gọi ở đây thì khách
    gửi ảnh xong nhận lại đúng sự im lặng — tức là vẫn bị bỏ rơi, chỉ khác
    là nay có bản ghi trong CSDL để sau này truy ra.
    """
    adapter = await channels.get_for_account(msg.account_id)
    await bao_nhan_vien_tiep_quan(
        adapter, msg.conversation_ref, cid, "khách gửi ảnh, cần người xem"
    )
    if bao_khach and runtime.mode() == "auto":
        await bao_khach_dang_chuyen_nguoi(adapter, msg.conversation_ref, cid)


LY_DO_LOI_THOI = {
    "co_tin_moi_hon": "khách đã nhắn tin mới hơn trong lúc AI soạn",
    "nguoi_da_tiep_quan": "nhân viên đã tiếp quản trong lúc AI soạn",
    "da_giai_quyet": "hội thoại đã được giải quyết trong lúc AI soạn",
}


async def ly_do_loi_thoi(cid, message_id) -> str | None:
    """
    Câu trả lời AI vừa soạn cho tin `message_id` còn dùng được không. Trả mã
    lý do (khoá của LY_DO_LOI_THOI) nếu đã LỖI THỜI, None nếu còn dùng được.

    So theo thời điểm LƯU tin trong CSDL, không theo giờ khách gửi: giờ của
    kênh có thể lệch, còn thứ tự lưu là thứ tự hệ thống thật sự biết tới.
    """
    r = await db.fetchrow(
        """
        SELECT c.mode, c.state,
               EXISTS (
                   SELECT 1 FROM messages m
                   WHERE m.conversation_id = c.id AND m.role = 'customer'
                     AND m.id <> $2
                     AND m.created_at > (SELECT created_at FROM messages WHERE id = $2)
               ) AS co_tin_moi
        FROM conversations c WHERE c.id = $1
        """, cid, message_id)
    if r is None:
        return None
    if r["mode"] == "human":
        return "nguoi_da_tiep_quan"
    if r["state"] in ("resolved", "closed"):
        return "da_giai_quyet"
    if r["co_tin_moi"]:
        return "co_tin_moi_hon"
    return None


async def _history(cid: uuid.UUID) -> list[dict]:
    """Lấy các lượt gần nhất, đã chuẩn hoá cho Messages API."""
    rows = await db.fetch(
        """
        SELECT role, content FROM messages
        WHERE conversation_id = $1 AND role IN ('customer','agent','staff')
        ORDER BY created_at DESC LIMIT $2
        """,
        cid,
        HISTORY_TURNS + 1,
    )
    turns = []
    for r in reversed(rows[1:]):  # bỏ tin vừa lưu, nó sẽ là `question`
        turns.append(
            {
                "role": "user" if r["role"] == "customer" else "assistant",
                "content": r["content"],
            }
        )
    # Messages API yêu cầu lượt đầu là user.
    while turns and turns[0]["role"] != "user":
        turns.pop(0)
    return turns
