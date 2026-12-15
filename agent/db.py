"""Kết nối Postgres. Một pool duy nhất, khởi tạo lược đồ khi app start."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import asyncpg

from agent.config import settings
from agent.ai_agent.observability import luot_ai
from agent.migrations.runner import apply_all

_pool: asyncpg.Pool | None = None


async def init_db() -> asyncpg.Pool:
    global _pool
    if _pool is not None:
        return _pool

    async def _setup(conn: asyncpg.Connection) -> None:
        # Mặc định asyncpg trả JSONB về dạng CHUỖI. Không đặt codec thì
        # `sources` và `scenes` sang tới dashboard là string, và mọi thao tác
        # mảng phía JS sẽ hỏng. Đặt một lần ở đây cho toàn hệ thống.
        await conn.set_type_codec(
            "jsonb",
            encoder=json.dumps,
            decoder=json.loads,
            schema="pg_catalog",
        )

    moi = await asyncpg.create_pool(
        settings.database_url,
        min_size=1,
        max_size=10,
        command_timeout=30,
        init=_setup,
        # TẮT JIT. Postgres bật nó khi ƯỚC LƯỢNG chi phí cao, mà các câu lọc
        # phạm vi có nhiều EXISTS lồng nhau luôn bị ước lượng cao dù chạy trên
        # vài dòng: câu đếm việc mất 1,4 giây để biên dịch rồi 0,14 ms để chạy.
        # JIT chỉ có lợi cho câu phân tích quét hàng triệu dòng, ta không có.
        server_settings={"jit": "off"},
    )
    # Chỉ công bố pool khi lược đồ ĐÃ sẵn sàng. Giữ pool sau migration hỏng
    # khiến lần thử lại bỏ qua migration và báo như đã khởi tạo thành công.
    try:
        schema = (Path(__file__).parent / "schema.sql").read_text(encoding="utf-8")
        async with moi.acquire() as conn:
            await conn.execute(schema)
            await apply_all(conn)
    except BaseException:
        await moi.close()
        raise
    _pool = moi
    return _pool


async def close_db() -> None:
    global _pool
    if _pool is not None:
        await _pool.close()
        _pool = None


def pool() -> asyncpg.Pool:
    if _pool is None:
        raise RuntimeError("Chưa gọi init_db()")
    return _pool


async def fetch(sql: str, *args: Any) -> list[dict]:
    async with pool().acquire() as conn:
        rows = await conn.fetch(sql, *args)
    return [dict(r) for r in rows]


async def fetchrow(sql: str, *args: Any) -> dict | None:
    async with pool().acquire() as conn:
        row = await conn.fetchrow(sql, *args)
    return dict(row) if row else None


async def fetchrow_chac(sql: str, *args: Any) -> dict:
    """
    Truy vấn CHẮC CHẮN có một dòng: `count(*)`, `INSERT ... RETURNING` không
    kèm `ON CONFLICT DO NOTHING`, `ON CONFLICT DO UPDATE ... RETURNING`.

    Không có dòng thì nổ NGAY với câu SQL trong thông báo — thay vì để
    `None` trôi tới dòng sau thành `'NoneType' object is not subscriptable`,
    lỗi không nói được truy vấn nào hụt. Gọi qua `fetchrow` (tên module) để
    test vá `db.fetchrow` vẫn vá trúng cả đường này.
    """
    row = await fetchrow(sql, *args)
    if row is None:
        raise LookupError("truy vấn lẽ ra trả một dòng nhưng không có: "
                          + " ".join(sql.split())[:160])
    return row


async def execute(sql: str, *args: Any, conn: Any = None) -> str:
    if conn is not None:
        return await conn.execute(sql, *args)
    async with pool().acquire() as moi:
        return await moi.execute(sql, *args)


async def log_event(
    kind: str, *, actor: str = "system", ref_id=None, conn: Any = None, **detail
) -> None:
    """Ghi nhật ký kiểm toán. Nếu `conn` được truyền vào, ghi trong transaction."""
    # Trong một lượt AI, mọi dòng tự mang mã lượt — nơi ghi không phải nhớ.
    # Xem agent/ai_agent/observability/luot_ai.py.
    detail = luot_ai.gan_vao(detail, ref_id)
    if conn is not None:
        await execute(
            "INSERT INTO events (kind, actor, ref_id, detail) VALUES ($1,$2,$3,$4)",
            kind,
            actor,
            ref_id,
            detail,
            conn=conn,
        )
        return
    try:
        await execute(
            "INSERT INTO events (kind, actor, ref_id, detail) VALUES ($1,$2,$3,$4)",
            kind,
            actor,
            ref_id,
            detail,   # codec JSONB tu ma hoa — KHONG dumps thu cong
        )
    except Exception as exc:  # noqa: BLE001
        # KHÔNG im lặng. Nhật ký kiểm toán hỏng thì luồng chính vẫn phải
        # chạy — nhưng nếu hỏng mà không ai biết thì nó hỏng MÃI MÃI.
        #
        # Đã xảy ra: một lời gọi truyền `ref_id=str(uuid)` vào cột uuid.
        # asyncpg từ chối, dòng dưới nuốt, và thao tác XOÁ TÀI KHOẢN KÊNH —
        # không đảo ngược được — không để lại dấu vết nào. Phát hiện ra chỉ
        # vì tình cờ đi đếm bảng `events` sau khi thử.
        #
        # Ghi qua logging chứ không qua CSDL: chính CSDL vừa là thứ hỏng.
        # Bộ lọc trong `agent/nhat_ky.py` che bí mật trước khi in.
        import logging

        logging.getLogger("agent.nhat_ky_kiem_toan").error(
            "KHÔNG ghi được nhật ký kiểm toán %r: %s: %s",
            kind, type(exc).__name__, exc,
        )


async def seen_webhook(key: str) -> bool:
    """Chống trùng: ZaloCRM có thể gửi lại cùng một tin nhắn."""
    async with pool().acquire() as conn:
        inserted = await conn.fetchval(
            "INSERT INTO processed_webhooks (message_key) VALUES ($1) "
            "ON CONFLICT DO NOTHING RETURNING message_key",
            key,
        )
    return inserted is None
