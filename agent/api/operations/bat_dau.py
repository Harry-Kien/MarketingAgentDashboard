"""API màn "Bắt đầu": việc còn thiếu trước khi cửa hàng nhận khách thật."""
from __future__ import annotations

from fastapi import APIRouter, Depends

from agent.api.phu_thuoc import can_quyen
from agent.operations import bat_dau

router = APIRouter(prefix="/api/bat-dau", tags=["bat-dau"])


@router.get("")
async def xem(_nguoi: dict = Depends(can_quyen("cau_hinh.sua"))) -> dict:
    return await bat_dau.doc()
