"""API thêm, sửa sản phẩm cho cửa hàng dùng kho của hệ thống (không ERPNext)."""
from __future__ import annotations

from typing import Annotated, Any, NoReturn

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from agent import db
from agent.api.phu_thuoc import can_quyen
from agent.commerce import san_pham_nha
from agent.security import xac_thuc

router = APIRouter(prefix="/api/san-pham-nha", tags=["san-pham-nha"])

Y = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]


class SanPhamIn(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    ten: str = Field(min_length=1, max_length=200)
    gia: int = Field(gt=0, le=10_000_000_000)
    loai: str = Field(default="", max_length=80)
    dung_tich: str = Field(default="", max_length=80)
    da_phu_hop: list[Y] = Field(default=[], max_length=20)
    van_de_ho_tro: list[Y] = Field(default=[], max_length=20)
    thanh_phan_chinh: list[Y] = Field(default=[], max_length=40)
    cach_dung: str = Field(default="", max_length=1000)
    luu_y: str = Field(default="", max_length=1000)


class TaoIn(SanPhamIn):
    ma: str = Field(default="", pattern=r"^([A-Z0-9][A-Z0-9_-]{0,59})?$")
    so_luong: int = Field(default=0, ge=0, le=100_000)
    ten_cua_hang: str = Field(default="", max_length=60)


class SuaIn(SanPhamIn):
    phien_ban: str = Field(min_length=1, max_length=64)


class TrangThaiIn(BaseModel):
    ngung_ban: bool


def _nem(exc: ValueError) -> NoReturn:
    if isinstance(exc, san_pham_nha.LoiSanPham):
        raise HTTPException(exc.ma_http, str(exc)) from exc
    raise exc


@router.get("")
async def danh_sach(_nguoi: dict = Depends(can_quyen("kho.doc"))) -> dict:
    try:
        return await san_pham_nha.danh_sach()
    except ValueError as exc:
        _nem(exc)


@router.post("", status_code=201)
async def tao(body: TaoIn, nguoi: dict = Depends(can_quyen("san_pham.sua", "gia_ban.sua"))) -> dict[str, Any]:
    if body.so_luong and not xac_thuc.duoc_phep(nguoi, "kho.sua"):
        raise HTTPException(403, "Tài khoản của bạn không có quyền nhập kho. Để số lượng bằng 0 rồi lưu.")
    try:
        sp = await san_pham_nha.tao(
            body.model_dump(exclude={"ma", "so_luong", "ten_cua_hang"}),
            ma=body.ma, so_luong=body.so_luong, ten_cua_hang=body.ten_cua_hang)
    except ValueError as exc:
        _nem(exc)
    await db.log_event("san_pham.tao", actor=nguoi.get("ten_dang_nhap", "nguoi"),
                       ma=sp["ma"], ten=sp["ten"], gia=sp["gia"], so_luong=body.so_luong)
    return {"san_pham": sp}


@router.put("/{ma}")
async def sua(ma: str, body: SuaIn, nguoi: dict = Depends(can_quyen("san_pham.sua"))) -> dict[str, Any]:
    try:
        sp, doi_gia = await san_pham_nha.sua(
            ma, body.model_dump(exclude={"phien_ban"}, exclude_unset=True), body.phien_ban,
            duoc_doi_gia=xac_thuc.duoc_phep(nguoi, "gia_ban.sua"))
    except ValueError as exc:
        _nem(exc)
    ai = nguoi.get("ten_dang_nhap", "nguoi")
    await db.log_event("san_pham.cap_nhat", actor=ai, ma=ma, ten=sp["ten"])
    if doi_gia:
        await db.log_event("gia_ban.cap_nhat", actor=ai, ma=ma, gia=sp["gia"])
    return {"san_pham": sp}


@router.post("/{ma}/trang-thai")
async def trang_thai(ma: str, body: TrangThaiIn,
                     nguoi: dict = Depends(can_quyen("san_pham.sua"))) -> dict[str, Any]:
    try:
        sp = await san_pham_nha.doi_trang_thai(ma, body.ngung_ban)
    except ValueError as exc:
        _nem(exc)
    await db.log_event("san_pham.doi_trang_thai", actor=nguoi.get("ten_dang_nhap", "nguoi"),
                       ma=ma, ngung_ban=body.ngung_ban)
    return {"san_pham": sp}


@router.post("/{ma}/anh")
async def tai_anh(ma: str, file: UploadFile = File(...), la_anh_that: bool = Form(False),
                  nguoi: dict = Depends(can_quyen("san_pham.sua"))) -> dict[str, bool]:
    try:
        await san_pham_nha.luu_anh(ma, await file.read(san_pham_nha.ANH_TOI_DA + 1), la_anh_that)
    except ValueError as exc:
        _nem(exc)
    await db.log_event("san_pham.tai_anh", actor=nguoi.get("ten_dang_nhap", "nguoi"),
                       ma=ma, la_anh_that=la_anh_that)
    return {"ok": True}
