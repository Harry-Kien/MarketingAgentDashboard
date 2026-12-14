"""Webhook Meta native: fan-out một batch về đúng từng channel account."""
from __future__ import annotations

import json
from typing import Any
from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, HTTPException, Request
from fastapi.responses import JSONResponse, PlainTextResponse

from agent.omnichannel.inbox import hop_thu_ben
from agent.channels.webhook_meta import (  # noqa: F401 -- tên cũ, nơi gọi và test vẫn dùng
    AccountLookup,
    AdapterFactory,
    MetaWebhookDispatcher,
    _dispatcher,
    extract_meta_targets,
)


router = APIRouter(prefix="/webhook/native", tags=["native-webhooks"])


def doc_thach_thuc(params: dict, token_hop_le: set[str]) -> str | None:
    """
    Đọc `hub.challenge` nếu yêu cầu xác minh của Meta hợp lệ.

    TẬP TOKEN RỖNG KHÔNG PHẢI LÀ "CHẤP NHẬN TẤT CẢ"
    ------------------------------------------------
    Chưa nối tài khoản nào thì `token_hop_le` rỗng, và lúc đó phải TỪ CHỐI.
    Cho qua là fail-open: ai gõ đúng URL cũng xác minh được webhook, rồi Meta
    bắt đầu đẩy tin vào một hệ thống chưa có tài khoản nào để nhận — tin rơi
    vào hư không và không có gì báo.
    """
    if params.get("hub.mode") != "subscribe":
        return None
    token = params.get("hub.verify_token")
    thach_thuc = params.get("hub.challenge")
    if not token or not thach_thuc or not token_hop_le:
        return None
    return str(thach_thuc) if token in token_hop_le else None


@router.post("/meta")
async def native_meta_webhook(
    request: Request,
    tasks: BackgroundTasks,
) -> JSONResponse:
    raw_body = await request.body()
    try:
        payload: dict[str, Any] = json.loads(raw_body)
    except (json.JSONDecodeError, UnicodeDecodeError, ValueError) as exc:
        raise HTTPException(400, "Payload Meta không phải JSON") from exc
    dispatcher = _dispatcher()
    messages = await dispatcher.dispatch(
        raw_body=raw_body,
        signature=request.headers.get("x-hub-signature-256", ""),
        payload=payload,
    )
    await _ap_ban_giao(dispatcher)
    for message in messages:
        await hop_thu_ben.nhan(message, tasks)
    return JSONResponse({"ok": True, "queued": len(messages)})


async def _ap_ban_giao(dispatcher: MetaWebhookDispatcher) -> None:
    """
    Áp sự kiện bàn giao TRƯỚC khi xếp tin, và chờ nó xong ngay trong request.

    Trước tin: lô vừa báo "quyền về tay ta" vừa mang tin mới thì tin ấy phải
    được agent trả lời, không rơi vào nhánh `human` của trạng thái cũ.
    Trong request (không BackgroundTasks): CSDL hỏng thì trả 5xx để Meta gửi
    lại cả lô — tin trong lô chống trùng theo khoá, gửi lại vô hại.
    """
    from agent.omnichannel.handover.ban_giao_meta import ap_dung_ban_giao

    for account_id, bg in dispatcher.ban_giao:
        await ap_dung_ban_giao(bg, account_id, boi="meta_native")


@router.get("/meta")
async def verify_native_meta_gop(request: Request) -> PlainTextResponse:
    """
    Xác minh webhook cho ĐƯỜNG GỘP.

    Meta chỉ cho khai MỘT url webhook cho mỗi ứng dụng, nên nhiều Trang đều
    đi qua `/webhook/native/meta`. Lúc bấm "Xác minh và lưu", Meta gửi GET
    tới chính url đó — thiếu route này là nhận 405 và không lưu được, với
    thông báo lỗi không nói gì về nguyên nhân thật.

    Chấp nhận nếu verify token khớp BẤT KỲ tài khoản Meta nào đang hoạt
    động: các Trang trên cùng một app dùng chung một verify token, vì Meta
    chỉ có một ô để khai nó.
    """
    tokens = await _dispatcher().verify_tokens_dang_dung()
    thach_thuc = doc_thach_thuc(dict(request.query_params), tokens)
    if thach_thuc is None:
        raise HTTPException(403, "Verify token Meta không hợp lệ")
    return PlainTextResponse(thach_thuc)


@router.get("/meta/{account_id}")
async def verify_native_meta_account(
    account_id: UUID,
    request: Request,
) -> PlainTextResponse:
    challenge = await _dispatcher().verify_account_challenge(
        account_id,
        dict(request.query_params),
    )
    return PlainTextResponse(challenge)


@router.post("/meta/{account_id}")
async def native_meta_account_webhook(
    account_id: UUID,
    request: Request,
    tasks: BackgroundTasks,
) -> JSONResponse:
    raw_body = await request.body()
    try:
        payload: dict[str, Any] = json.loads(raw_body)
    except (json.JSONDecodeError, UnicodeDecodeError, ValueError) as exc:
        raise HTTPException(400, "Payload Meta không phải JSON") from exc
    dispatcher = _dispatcher()
    messages = await dispatcher.dispatch_account(
        account_id=account_id,
        raw_body=raw_body,
        signature=request.headers.get("x-hub-signature-256", ""),
        payload=payload,
    )
    await _ap_ban_giao(dispatcher)
    for message in messages:
        await hop_thu_ben.nhan(message, tasks)
    return JSONResponse({"ok": True, "queued": len(messages)})
