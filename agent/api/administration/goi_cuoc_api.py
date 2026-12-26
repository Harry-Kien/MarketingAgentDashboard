"""Gói cước, mức đã dùng và hạn — để chủ shop thấy TRƯỚC khi bị chặn."""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends

from agent import goi_cuoc
from agent.api.phu_thuoc import can_quyen

router = APIRouter(prefix="/api/goi-cuoc", tags=["goi-cuoc"])


@router.get("")
async def xem_goi_cuoc(_: dict = Depends(can_quyen("cau_hinh.doc"))) -> dict[str, Any]:
    return await goi_cuoc.tom_tat()
