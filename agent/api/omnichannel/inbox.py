"""API native inbox có account scope, unread và SSE replay được."""
from __future__ import annotations

import asyncio
import base64
import json
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field, field_validator

from agent.config import settings
from agent.operations import nhan as nhan_loi
from agent.security.xac_thuc import duoc_phep
from agent.omnichannel.routing.routing import AssignmentDenied, ConversationConflict, ConversationNotFound, ConversationRoutingService, PostgresRoutingRepository, RoutingError

from agent.api.phu_thuoc import can_quyen, chan_neu_ngoai_kenh, nguoi_hien_tai
from agent.omnichannel.inbox.truy_van_hop_thu import (  # noqa: F401 -- tên cũ, nơi gọi và test vẫn dùng
    InboxFilters,
    PostgresInboxQueryRepository,
    sla_qua_han_sql,
    tac_gia,
)


router = APIRouter(prefix="/api/inbox", tags=["native-inbox"])


def _the_khach_cho(user: dict) -> bool:
    return nhan_loi.hien_the_khach() and duoc_phep(user, "khach.doc")


def encode_cursor(updated_at: datetime, conversation_id: UUID) -> str:
    raw = json.dumps(
        [updated_at.isoformat(), str(conversation_id)],
        separators=(",", ":"),
    ).encode()
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def decode_cursor(cursor: str) -> tuple[datetime, UUID]:
    try:
        padded = cursor + "=" * (-len(cursor) % 4)
        timestamp, conversation_id = json.loads(
            base64.urlsafe_b64decode(padded).decode()
        )
        return datetime.fromisoformat(timestamp), UUID(conversation_id)
    # pyrefly: ignore[unreachable-except-clause]
    except (ValueError, TypeError, json.JSONDecodeError) as exc:
        raise ValueError("cursor inbox không hợp lệ") from exc


def _json_default(value: Any) -> str:
    if isinstance(value, (UUID, datetime)):
        return value.isoformat() if isinstance(value, datetime) else str(value)
    raise TypeError(f"không thể JSON hoá {type(value).__name__}")


# Một luồng mở cả ca trực, nên quyền kiểm lúc mở là quyền của đầu ca. 15 giây
# là mức trễ chấp nhận được khi khoá một tài khoản; kiểm ở MỌI nhịp 0,25 giây
# thì mỗi người trực thêm bốn truy vấn phiên mỗi giây.
KIEM_LAI_PHIEN_GIAY = 15.0


async def event_stream(
    repository: PostgresInboxQueryRepository,
    *,
    user_id: UUID,
    is_admin: bool,
    after: int,
    poll_seconds: float = settings.sse_poll_seconds,
    pham_vi_hien_tai: Callable[[], Awaitable[tuple[UUID, bool] | None]] | None = None,
) -> AsyncIterator[str]:
    """
    `pham_vi_hien_tai` đọc lại (người, xem tất cả kênh) theo nhịp. Trả None
    là phiên đã hết hoặc mất quyền: luồng ĐÓNG, trình duyệt nối lại và nhận
    401/403 như mọi request khác.
    """
    cursor = max(0, after)
    kiem_luc = time.monotonic()
    while True:
        if pham_vi_hien_tai and time.monotonic() - kiem_luc >= KIEM_LAI_PHIEN_GIAY:
            pham_vi = await pham_vi_hien_tai()
            if pham_vi is None:
                return
            user_id, is_admin = pham_vi
            kiem_luc = time.monotonic()
        events = await repository.events_after(
            user_id=user_id,
            is_admin=is_admin,
            after=cursor,
        )
        if events:
            for event in events:
                sequence = int(event["sequence_id"])
                cursor = max(cursor, sequence)
                data = json.dumps(event, default=_json_default, ensure_ascii=False)
                yield f"id: {sequence}\nevent: {event['topic']}\ndata: {data}\n\n"
        else:
            yield ": keep-alive\n\n"
        await asyncio.sleep(poll_seconds)


def get_inbox_repository() -> PostgresInboxQueryRepository:
    return PostgresInboxQueryRepository()


def get_routing_service() -> ConversationRoutingService:
    return ConversationRoutingService(PostgresRoutingRepository())


def _user_scope(user: dict) -> tuple[UUID, bool]:
    """
    (id người dùng, có thấy hội thoại của MỌI kênh không).

    `hoi_thoai.xem_tat_ca` không nằm trong tập vai trò `Nhân viên` nạp sẵn,
    nên ngữ nghĩa lọc giữ nguyên hệt trước bản này — xem chú thích cùng ý ở
    `agent/api/customers/contacts.py::_scope`.
    """
    return UUID(str(user["id"])), duoc_phep(user, "hoi_thoai.xem_tat_ca")


def resolve_event_cursor(after: int | None, last_event_id: str | None) -> int | None:
    """
    Query tường minh thắng header; header phục hồi kết nối SSE chuẩn.

    Không có cả hai là trang VỪA MỞ: trả None để nơi gọi bắt đầu từ sự kiện
    mới nhất. Trả 0 như trước là phát lại cả lịch sử lưu trữ.
    """
    if after is not None:
        return max(0, after)
    if not last_event_id:
        return None
    try:
        return max(0, int(last_event_id))
    except ValueError as exc:
        raise ValueError("Last-Event-ID không hợp lệ") from exc


class TakeoverIn(BaseModel):
    assignee_id: UUID | None = None
    team_id: UUID | None = None
    expected_version: int = Field(ge=1)
    reason: str = Field(min_length=3, max_length=500)


class ReleaseIn(BaseModel):
    expected_version: int = Field(ge=1)
    reason: str = Field(min_length=3, max_length=500)


class DatCheDoIn(BaseModel):
    """
    Đổi giữa `auto` và `assist`.

    KHÔNG nhận `human`: chuyển sang human là GIAO VIỆC cho một người cụ thể,
    cần biết giao cho ai và mở bản ghi phân công — `takeover` làm việc đó.
    Nhận cả ba ở đây là hai đường cùng đổi một trường theo hai luật khác nhau.
    """

    che_do: Literal["auto", "assist"]
    expected_version: int = Field(ge=1)
    # Cùng luật với takeover/release: nhật ký ghi "ai đó bật auto lúc 2 giờ
    # sáng" mà không có lý do thì nó không dùng được khi cần truy.
    reason: str = Field(min_length=3, max_length=500)

    @field_validator("reason")
    @classmethod
    def _ly_do_khong_duoc_toan_khoang_trang(cls, v: str) -> str:
        """
        `min_length` đếm cả khoảng trắng, nên "   " lọt qua.

        Một lý do toàn dấu cách ghi vào nhật ký kiểm toán trông y hệt một lý
        do thật cho tới lúc có người mở ra đọc — và lúc đó thì đã cần nó rồi.
        """
        v = v.strip()
        if len(v) < 3:
            raise ValueError("lý do phải có ít nhất 3 ký tự thực")
        return v


def _routing_response(state) -> dict[str, Any]:
    return {
        "conversation_id": str(state.conversation_id),
        "mode": state.mode,
        "status": state.status,
        "assigned_to": str(state.assigned_to) if state.assigned_to else None,
        "assigned_team_id": (
            str(state.assigned_team_id) if state.assigned_team_id else None
        ),
        "version": state.version,
    }


def _raise_routing(exc: RoutingError) -> None:
    if isinstance(exc, ConversationNotFound):
        raise HTTPException(404, str(exc)) from exc
    if isinstance(exc, AssignmentDenied):
        raise HTTPException(403, str(exc)) from exc
    if isinstance(exc, ConversationConflict):
        raise HTTPException(409, str(exc)) from exc
    raise exc


@router.get("/conversations")
async def list_inbox_conversations(
    account_id: UUID | None = None,
    channel: str | None = None,
    status: str | None = None,
    assignee_id: UUID | None = None,
    nhan: str | None = Query(None, max_length=80),
    nhan_id: UUID | None = None,
    nhan_hoi_thoai_id: list[UUID] = Query(default=[]),
    nhan_khach_id: list[UUID] = Query(default=[]),
    trang_thai_doc: Literal["chua_doc", "da_doc"] | None = None,
    q: str | None = Query(None, max_length=100),
    chua_giao: bool = False,
    loai: Literal["nhom", "rieng"] | None = None,
    qua_han_sla: bool = False,
    cursor: str | None = None,
    limit: int = Query(50, ge=1, le=100),
    user: dict = Depends(can_quyen("hoi_thoai.doc")),
    repository: PostgresInboxQueryRepository = Depends(get_inbox_repository),
) -> dict[str, Any]:
    decoded = None
    if cursor:
        try:
            decoded = decode_cursor(cursor)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
    if chua_giao and assignee_id is not None:
        # Hai điều kiện loại trừ nhau: trả danh sách rỗng là để người trực
        # tưởng "không có hội thoại nào" — nói thẳng là bộ lọc mâu thuẫn.
        raise HTTPException(422, "chua_giao và assignee_id không dùng cùng nhau")
    ht_ids = tuple(dict.fromkeys(nhan_hoi_thoai_id))
    kh_ids = tuple(dict.fromkeys(nhan_khach_id))
    if kh_ids and not duoc_phep(user, "khach.doc"):
        raise HTTPException(403, "Không có quyền lọc theo nhãn khách hàng")
    user_id, is_admin = _user_scope(user)
    rows = await repository.list_conversations(
        user_id=user_id,
        is_admin=is_admin,
        # Dưới 2 ký tự thì bỏ qua: "a" khớp gần như mọi tin, một lượt quét
        # tốn mà không thu hẹp được gì.
        filters=InboxFilters(account_id, channel, status, assignee_id,
                             (nhan or "").strip() or None,
                             q.strip() if q and len(q.strip()) >= 2 else None,
                             chua_giao=chua_giao, loai_thread=loai,
                             qua_han_sla=qua_han_sla, nhan_id=nhan_id,
                             trang_thai_doc=trang_thai_doc,
                             nhan_hoi_thoai_ids=ht_ids,
                             nhan_khach_ids=kh_ids),
        cursor=decoded,
        limit=limit + 1,
        the_khach=_the_khach_cho(user),
    )
    has_more = len(rows) > limit
    visible = rows[:limit]
    next_cursor = None
    if has_more and visible:
        tail = visible[-1]
        next_cursor = encode_cursor(tail["updated_at"], tail["id"])
    return {"items": visible, "next_cursor": next_cursor}


@router.get("/conversations/{conversation_id}")
async def inbox_conversation_detail(
    conversation_id: UUID,
    user: dict = Depends(can_quyen("hoi_thoai.doc")),
    repository: PostgresInboxQueryRepository = Depends(get_inbox_repository),
) -> dict[str, Any]:
    user_id, is_admin = _user_scope(user)
    conversation = await repository.get_conversation(
        conversation_id=conversation_id,
        user_id=user_id,
        is_admin=is_admin,
        # Ô Phân loại hiện thẻ khách (chỉ đọc) theo quyền, KHÔNG theo công
        # tắc danh sách — công tắc chỉ dọn chỗ trên dòng danh sách.
        the_khach=duoc_phep(user, "khach.doc"),
    )
    if conversation is None:
        raise HTTPException(404, "Không tìm thấy hội thoại")
    return conversation


@router.get("/conversations/{conversation_id}/lich-su-phan-cong")
async def lich_su_phan_cong(
    conversation_id: UUID,
    user: dict = Depends(can_quyen("hoi_thoai.doc")),
    repository: PostgresInboxQueryRepository = Depends(get_inbox_repository),
) -> dict[str, Any]:
    """
    Dòng thời gian bàn giao: AI chuyển người, ai nhận, ai giao cho ai, trả AI.

    `conversation_assignments` ghi đủ từ 0005 nhưng không có đường nào đọc:
    câu "ai đã cầm khách này lúc 9 giờ" chỉ trả lời được bằng SQL tay.
    """
    user_id, is_admin = _user_scope(user)
    muc = await repository.lich_su_phan_cong(
        conversation_id=conversation_id, user_id=user_id, is_admin=is_admin)
    if muc is None:
        raise HTTPException(404, "Không tìm thấy hội thoại")
    return {"items": muc}


@router.get("/conversations/{conversation_id}/nguoi-nhan-duoc")
async def nguoi_nhan_duoc(
    conversation_id: UUID,
    user: dict = Depends(can_quyen("hoi_thoai.nhan")),
    repository: PostgresInboxQueryRepository = Depends(get_inbox_repository),
) -> dict[str, Any]:
    """Danh sách cho ô "Giao cho…" — máy chủ vẫn kiểm lại lúc giao (`can_assign`)."""
    user_id, is_admin = _user_scope(user)
    kq = await repository.nguoi_nhan_duoc(
        conversation_id=conversation_id, user_id=user_id, is_admin=is_admin)
    if kq is None:
        raise HTTPException(404, "Không tìm thấy hội thoại")
    return kq


@router.get("/bo-loc")
async def bo_loc_hop_thu(
    user: dict = Depends(can_quyen("hoi_thoai.doc")),
    repository: PostgresInboxQueryRepository = Depends(get_inbox_repository),
) -> dict[str, Any]:
    """Kênh và người để dựng ô lọc — chỉ những gì người này THẤY được."""
    user_id, is_admin = _user_scope(user)
    return await repository.bo_loc(user_id=user_id, is_admin=is_admin)


@router.post("/conversations/{conversation_id}/read")
async def mark_inbox_read(
    conversation_id: UUID,
    user: dict = Depends(can_quyen("hoi_thoai.doc")),
    repository: PostgresInboxQueryRepository = Depends(get_inbox_repository),
) -> dict[str, bool]:
    user_id, is_admin = _user_scope(user)
    if not await repository.mark_read(
        conversation_id=conversation_id,
        user_id=user_id,
        is_admin=is_admin,
    ):
        raise HTTPException(404, "Không tìm thấy hội thoại")
    return {"ok": True}


@router.post("/conversations/{conversation_id}/takeover")
async def takeover_conversation(
    conversation_id: UUID,
    body: TakeoverIn,
    user: dict = Depends(can_quyen("hoi_thoai.nhan")),
    service: ConversationRoutingService = Depends(get_routing_service),
) -> dict[str, Any]:
    actor_id, is_admin = _user_scope(user)
    try:
        state = await service.takeover(
            conversation_id=conversation_id,
            actor_id=actor_id,
            assignee_id=body.assignee_id or actor_id,
            team_id=body.team_id,
            expected_version=body.expected_version,
            reason=body.reason,
            actor_is_admin=is_admin,
        )
    except RoutingError as exc:
        _raise_routing(exc)
    # Giao cho NGƯỜI KHÁC thì người ấy phải biết — không thì hội thoại nằm
    # trong "của tôi" của họ mà họ không hay. Tự nhận thì hàm tự bỏ qua.
    # Gọi SAU giao dịch giao: chuông hỏng không được làm hỏng lượt giao.
    if state.assigned_to is not None:
        from agent.operations import thong_bao_noi_bo

        await thong_bao_noi_bo.bao_duoc_giao_hoi_thoai(
            conversation_id, state.assigned_to, boi=actor_id)
        await thong_bao_noi_bo.dong_bo_chuyen_nguoi_hoi_thoai(
            conversation_id, state.assigned_to)
    return _routing_response(state)


def get_buoc_gianh_quyen_meta() -> Callable[[UUID], Any]:
    """
    Bước Messenger sau release: đổi cờ trong CSDL chưa đủ, phải giành lại
    thread control từ Meta — xem `hoi_thoai_cu.nhan_lai_quyen_sau_release`.
    Là dependency để test router trần (không CSDL) thay được, giống
    `get_routing_service`. Import muộn để tránh vòng import với route cũ.
    """
    from agent.api.omnichannel.hoi_thoai_cu import nhan_lai_quyen_sau_release

    return nhan_lai_quyen_sau_release


@router.post("/conversations/{conversation_id}/release")
async def release_conversation(
    conversation_id: UUID,
    body: ReleaseIn,
    user: dict = Depends(can_quyen("hoi_thoai.nhan")),
    service: ConversationRoutingService = Depends(get_routing_service),
    gianh_quyen: Callable[[UUID], Any] = Depends(get_buoc_gianh_quyen_meta),
) -> dict[str, Any]:
    actor_id, is_admin = _user_scope(user)
    try:
        state = await service.release(
            conversation_id=conversation_id,
            actor_id=actor_id,
            expected_version=body.expected_version,
            reason=body.reason,
            actor_is_admin=is_admin,
        )
    except RoutingError as exc:
        _raise_routing(exc)
    result = _routing_response(state)
    # Chưa giành lại được quyền Meta thì nói ra (dashboard hiện thành lỗi):
    # thiếu bước này agent "bật mà câm" với Messenger.
    if ghi_chu := await gianh_quyen(conversation_id):
        result["ghi_chu"] = ghi_chu
    return result


@router.post("/conversations/{conversation_id}/che-do")
async def dat_che_do_conversation(
    conversation_id: UUID,
    body: DatCheDoIn,
    user: dict = Depends(can_quyen("hoi_thoai.nhan")),
    service: ConversationRoutingService = Depends(get_routing_service),
) -> dict[str, Any]:
    """
    Trả hội thoại về cho agent tự xử lý, hoặc bắt duyệt trước khi gửi.

    Trước khi có đường này, hội thoại rơi xuống `assist` hoặc `human` là KẸT
    ở đó vĩnh viễn: chỉ có nút đi xuống, không có nút đi lên. Người trực xử
    lý xong một ca khó rồi muốn trả lại cho agent — không có cách nào. Mọi
    hội thoại cũ dồn dần vào hàng chờ duyệt.

    Phạm vi kênh chặn HAI lần: ở đây (404 trước khi đụng khoá hội thoại) và
    trong `dat_che_do` (route khác gọi service cũng không lọt).
    """
    await chan_neu_ngoai_kenh(conversation_id, user)
    actor_id, is_admin = _user_scope(user)
    try:
        state = await service.dat_che_do(
            conversation_id=conversation_id,
            actor_id=actor_id,
            che_do=body.che_do,
            expected_version=body.expected_version,
            reason=body.reason,
            actor_is_admin=is_admin,
        )
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    except RoutingError as exc:
        _raise_routing(exc)
    return _routing_response(state)


@router.get("/events")
async def inbox_events(
    request: Request,
    after: int | None = Query(None, ge=0),
    last_event_id: str | None = Header(None, alias="Last-Event-ID"),
    user: dict = Depends(can_quyen("hoi_thoai.doc")),
    repository: PostgresInboxQueryRepository = Depends(get_inbox_repository),
) -> StreamingResponse:
    user_id, is_admin = _user_scope(user)
    try:
        cursor = resolve_event_cursor(after, last_event_id)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    if cursor is None:
        cursor = await repository.vi_tri_su_kien_cuoi()

    async def pham_vi_hien_tai() -> tuple[UUID, bool] | None:
        nguoi = await nguoi_hien_tai(request)
        if nguoi is None or not duoc_phep(nguoi, "hoi_thoai.doc"):
            return None
        return _user_scope(nguoi)

    return StreamingResponse(
        event_stream(
            repository,
            user_id=user_id,
            is_admin=is_admin,
            after=cursor,
            poll_seconds=settings.sse_poll_seconds,
            pham_vi_hien_tai=pham_vi_hien_tai,
        ),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
