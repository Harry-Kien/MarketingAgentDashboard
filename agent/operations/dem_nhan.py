"""
Đếm nơi đang dùng một nhãn, để ngừng hay gộp nhãn không làm mất dấu.
"""
from __future__ import annotations

from typing import Any

from agent import db
from agent.operations import nhan as nhan_loi


async def _dang_dung(loai: str) -> list[dict[str, Any]]:
    rows = await db.fetch(
        "SELECT id, loai, ten, mau, mo_ta, dang_dung, thu_tu FROM nhan "
        "WHERE loai = $1 AND dang_dung ORDER BY thu_tu, lower(ten)", loai)
    return [nhan_loi.dong(r) for r in rows]
