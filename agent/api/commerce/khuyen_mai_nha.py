"""API khuyến mãi theo số lượng cho cửa hàng không dùng ERPNext."""
from __future__ import annotations

from typing import Any, NoReturn
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

from agent import db
from agent.api.phu_thuoc import can_quyen
from agent.commerce import khuyen_mai_nha as km

router = APIRouter(prefix="/api/khuyen-mai-nha", tags=["khuyen-mai-nha"])


class BacIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    mua_tu: int = Field(ge=1, le=999)
    giam: int = Field(ge=1, le=km.GIAM_TOI_DA)


class KhuyenMaiIn(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    ten: str = Field(min_length=1, max_length=80)
    # Bắt buộc có múi giờ: thiếu nó là chương trình lệch 7 tiếng mà không ai báo.
    bat_dau: AwareDatetime
    ket_thuc: AwareDatetime
    bac: list[BacIn] = Field(min_length=1, max_length=10)
    san_pham: list[str] = Field(default=[], max_length=500)
    bat: bool = True
    # Mốc sửa của bản đang xem. Khác bản trong CSDL thì từ chối, không ghi đè.
    sua_luc: AwareDatetime | None = None


def _nem(exc: ValueError) -> NoReturn:
    if isinstance(exc, km.LoiKhuyenMai):
        raise HTTPException(exc.ma_http, str(exc)) from exc
    raise exc


@router.get("")
async def danh_sach(_nguoi: dict = Depends(can_quyen("khuyen_mai.doc"))) -> dict[str, Any]:
    try:
        return {"chuong_trinh": await km.danh_sach()}
    except ValueError as exc:
        _nem(exc)


@router.post("", status_code=201)
async def tao(body: KhuyenMaiIn, nguoi: dict = Depends(can_quyen("khuyen_mai.sua"))) -> dict[str, Any]:
    try:
        ma = await km.luu(body.model_dump())
    except ValueError as exc:
        _nem(exc)
    await db.log_event("khuyen_mai.tao", actor=nguoi.get("ten_dang_nhap", "nguoi"), ref_id=ma,
                       ten=body.ten, bac=[b.model_dump() for b in body.bac])
    return {"id": str(ma)}


@router.put("/{ma}")
async def sua(ma: UUID, body: KhuyenMaiIn, nguoi: dict = Depends(can_quyen("khuyen_mai.sua"))) -> dict[str, Any]:
    try:
        await km.luu(body.model_dump(), ma)
    except ValueError as exc:
        _nem(exc)
    await db.log_event("khuyen_mai.cap_nhat", actor=nguoi.get("ten_dang_nhap", "nguoi"), ref_id=ma,
                       ten=body.ten, bat=body.bat, bac=[b.model_dump() for b in body.bac])
    return {"id": str(ma)}


@router.delete("/{ma}")
async def xoa(ma: UUID, nguoi: dict = Depends(can_quyen("khuyen_mai.sua"))) -> dict[str, Any]:
    try:
        ten = await km.xoa(ma)
    except ValueError as exc:
        _nem(exc)
    await db.log_event("khuyen_mai.xoa", actor=nguoi.get("ten_dang_nhap", "nguoi"), ref_id=ma, ten=ten)
    return {"ok": True}
