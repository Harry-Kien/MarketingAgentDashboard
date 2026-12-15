"""
Kết nối của ứng dụng phải TẮT JIT của Postgres.

Đo được 16.12.2026: câu đếm việc trong `/api/overview` mất 1.398 ms, trong đó
1.397 ms là biên dịch 456 hàm; tắt JIT thì còn 0,14 ms. Mỗi tab dashboard gọi
nó 6 giây một lần. Không lỗi nào hiện ra, chỉ là mọi màn chậm đi và CPU cháy.
"""
from __future__ import annotations

import asyncio
import dataclasses


def test_pool_ung_dung_tat_jit(csdl_kiem_thu, monkeypatch):
    from agent import db
    from agent.config import settings

    async def chay():
        monkeypatch.setattr(db, "_pool", None)
        if dataclasses.is_dataclass(settings):
            monkeypatch.setattr(db, "settings", dataclasses.replace(settings, database_url=csdl_kiem_thu))
        else:
            monkeypatch.setattr(db, "settings", settings.model_copy(update={"database_url": csdl_kiem_thu}))
        pool = await db.init_db()
        try:
            return await pool.fetchval("SHOW jit")
        finally:
            await db.close_db()

    assert asyncio.run(chay()) == "off"
