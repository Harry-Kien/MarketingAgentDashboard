"""
Router HTTP quản trị Tồn kho, Nhập kho, Kiểm kê, Mở khóa tồn và Sổ biến động SLE (`WP-CM-08` — Mục 4).

NGUYÊN TẮC BẢO MẬT & PHÂN QUYỀN (`core-architecture.md`)
--------------------------------------------------------
1. Mọi endpoint đều khai báo tường minh `Depends(can_quyen(...))` thuộc tập quyền chuẩn `QUYEN`
   (`kho.doc`, `kho.sua`, `kho.mo_khoa`).
2. Mọi nghiệp vụ đều ủy quyền qua các dịch vụ miền trong `agent/commerce/kho_*.py` (0 viết logic
   giao dịch trực tiếp tại router, 0 giữ PG TX qua HTTP, 0 fallback `ton_kho` hay `catalog.json`).
3. Phản hồi HTTP phân biệt rõ:
   - `200 OK`: giao dịch thành công đã xác thực.
   - `409 Conflict` (`tx_committed=True, hold_active=True`): kiểm kê Nhánh C đã lưu bền vững `Stock Hold`.
   - `409 Conflict` (`tx_rolled_back=True`): xung đột idempotency, bằng chứng kiểm kê hết hiệu lực (`STALE_STOCKTAKE_EVIDENCE`),
     hoặc chưa khôi phục bất biến tồn kho.
   - `504 Gateway Timeout` (`trang_thai_giao_dich='chua_ro_ket_qua'`): quá hạn phản hồi ERPNext, cấm tạo `idempotency_key` mới.
   - `503 Service Unavailable`: ERPNext không sẵn sàng (fail-closed, không bịa tồn `0` hay giá `0đ`).
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Body, Depends, HTTPException, Query
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, StrictFloat, StrictInt

from agent.commerce.kho_bien_dong import truy_van_so_bien_dong_kho
from agent.commerce.kho_kiem_ke import kiem_ke_kho_co_bang_chung, mo_khoa_ton_kho_co_kiem_soat
from agent.commerce.kho_nhap import doi_soat_lenh_kho, nhap_kho_nguyen_tu, tra_cuu_trang_thai_lenh_kho
from agent.commerce.kho_ton import lay_bo_chon_kho, lay_chi_tiet_ton_kho_sku, lay_danh_sach_ton_kho
from agent.commerce.service import LoiNghiepVuThuongMai
from agent.audit import nhat_ky_kiem_toan

from agent.api.commerce.chot_che_do import can_che_do_erpnext
from agent.api.phu_thuoc import can_mot_trong_quyen, can_quyen
from agent.api.commerce.san_pham_gia_km import _nem_loi_http_tu_erp

# Chốt chế độ đặt ở CỬA router (xem `chot_che_do.py`): route thêm sau tự được khoá.
router = APIRouter(
    prefix="/api/kho-quan-tri",
    tags=["kho-quan-tri"],
    dependencies=[Depends(can_che_do_erpnext)],
)


def _chuyen_loi_thuong_mai_sang_http(exc: Exception) -> HTTPException:
    if isinstance(exc, HTTPException):
        return exc
    if isinstance(exc, LoiNghiepVuThuongMai):
        than = nhat_ky_kiem_toan.lam_sach(exc.sang_dict())
        return HTTPException(
            status_code=int(exc.ma_http),
            detail=than if isinstance(than, dict) else exc.sang_dict(),
        )
    return _nem_loi_http_tu_erp(exc)


class DongNhapKhoBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    item_code: str = Field(..., min_length=1, max_length=140)
    qty: StrictInt
    unit_cost_vnd: StrictInt | StrictFloat | None = None
    allow_zero_valuation: bool = False
    zero_valuation_reason: str | None = Field(default=None, max_length=500)


class PhieuNhapKhoBody(BaseModel):
    model_config = ConfigDict(extra="allow")

    idempotency_key: str = Field(..., min_length=1, max_length=140)
    ly_do: str = Field(..., min_length=1, max_length=500)
    warehouse: str | None = Field(default=None, max_length=140)
    items: list[DongNhapKhoBody] = Field(..., min_length=1, max_length=100)
    allow_zero_valuation: bool = False
    zero_valuation_reason: str | None = Field(default=None, max_length=500)


class PhieuKiemKeBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    idempotency_key: str = Field(..., min_length=1, max_length=140)
    item_code: str = Field(..., min_length=1, max_length=140)
    counted_qty: StrictInt
    ly_do: str = Field(..., min_length=1, max_length=500)
    warehouse: str | None = Field(default=None, max_length=140)
    valuation_rate: StrictInt | StrictFloat | None = None
    allow_zero_valuation: bool = False
    zero_valuation_reason: str | None = Field(default=None, max_length=500)


@router.get("/bo-chon")
async def api_bo_chon_kho(
    nguoi: dict[str, Any] = Depends(can_quyen("kho.doc")),
) -> dict[str, Any]:
    """Danh sách kho hoạt động (`WH_MAIN`, `WH_DAMAGED` chỉ đọc), nhóm hàng và thương hiệu."""
    try:
        return await lay_bo_chon_kho(nguoi_thuc_hien=nguoi, caller_type="staff")
    except Exception as exc:  # noqa: BLE001
        raise _chuyen_loi_thuong_mai_sang_http(exc) from exc


@router.get("/ton-kho")
async def api_danh_sach_ton_kho(
    q: str = Query(default="", max_length=200),
    warehouse: str | None = Query(default=None, max_length=140),
    price_list: str | None = Query(default=None, max_length=140),
    item_group: list[str] | None = Query(default=None),
    brand: list[str] | None = Query(default=None),
    trang_thai_kinh_doanh: list[str] | None = Query(default=None),
    tinh_trang_ton: list[str] | None = Query(default=None),
    tinh_trang_gia: list[str] | None = Query(default=None),
    limit: int = Query(default=20, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    nguoi: dict[str, Any] = Depends(can_quyen("kho.doc")),
) -> dict[str, Any]:
    """Danh sách tồn kho phân trang phía server kèm 4 thẻ KPI tính trên toàn bộ dữ liệu tại `WH_MAIN` (`TK-01`, `TK-02`)."""
    try:
        return await lay_danh_sach_ton_kho(
            tu_khoa=q,
            warehouse=warehouse,
            price_list=price_list,
            item_groups=item_group,
            brands=brand,
            trang_thai_kinh_doanh=trang_thai_kinh_doanh,
            tinh_trang_ton=tinh_trang_ton,
            tinh_trang_gia=tinh_trang_gia,
            limit=limit,
            offset=offset,
            nguoi_thuc_hien=nguoi,
            caller_type="staff",
        )
    except Exception as exc:  # noqa: BLE001
        raise _chuyen_loi_thuong_mai_sang_http(exc) from exc


@router.get("/ton-kho/{item_code}")
async def api_chi_tiet_ton_kho_sku(
    item_code: str,
    warehouse: str | None = Query(default=None, max_length=140),
    price_list: str | None = Query(default=None, max_length=140),
    sle_limit: int = Query(default=20, ge=1, le=100),
    nguoi: dict[str, Any] = Depends(can_quyen("kho.doc")),
) -> dict[str, Any]:
    """Chi tiết tồn kho theo SKU (`TK-03`): 3 chỉ số `WH_MAIN`, tồn `WH_DAMAGED`, danh sách `SRE`, `Stock Hold` và `SLE`."""
    try:
        return await lay_chi_tiet_ton_kho_sku(
            item_code,
            warehouse=warehouse,
            price_list=price_list,
            sle_limit=sle_limit,
            nguoi_thuc_hien=nguoi,
            caller_type="staff",
        )
    except Exception as exc:  # noqa: BLE001
        raise _chuyen_loi_thuong_mai_sang_http(exc) from exc


@router.post("/nhap-kho", response_model=None)
async def api_nhap_kho_nguyen_tu(
    body: PhieuNhapKhoBody,
    nguoi: dict[str, Any] = Depends(can_quyen("kho.sua")),
) -> dict[str, Any] | JSONResponse:
    """Lập phiếu nhập kho nguyên tử nhiều dòng vào `WH_MAIN` (`TK-04`, `D-INV-05`)."""
    raw = body.model_dump()
    try:
        kq = await nhap_kho_nguyen_tu(
            items=[it.model_dump() for it in body.items],
            ly_do=body.ly_do,
            idempotency_key=body.idempotency_key,
            warehouse=body.warehouse,
            allow_zero_valuation=body.allow_zero_valuation,
            zero_valuation_reason=body.zero_valuation_reason,
            nguoi_thuc_hien=nguoi,
            caller_type="staff",
            raw_args=raw,
        )
    except Exception as exc:  # noqa: BLE001
        raise _chuyen_loi_thuong_mai_sang_http(exc) from exc

    if kq.get("trang_thai_giao_dich") == "chua_ro_ket_qua":
        return JSONResponse(status_code=504, content=kq)
    return kq


@router.post("/kiem-ke", response_model=None)
async def api_kiem_ke_kho(
    body: PhieuKiemKeBody,
    nguoi: dict[str, Any] = Depends(can_quyen("kho.sua")),
) -> dict[str, Any] | JSONResponse:
    """Thực thi kiểm kê kho 3 nhánh, sinh bằng chứng kiểm kê `stocktake_evidences` và bảo toàn `Stock Hold` (`TK-06`)."""
    try:
        kq = await kiem_ke_kho_co_bang_chung(
            item_code=body.item_code,
            counted_qty=body.counted_qty,
            ly_do=body.ly_do,
            idempotency_key=body.idempotency_key,
            warehouse=body.warehouse,
            valuation_rate=body.valuation_rate,
            allow_zero_valuation=body.allow_zero_valuation,
            zero_valuation_reason=body.zero_valuation_reason,
            nguoi_thuc_hien=nguoi,
            caller_type="staff",
        )
    except Exception as exc:  # noqa: BLE001
        raise _chuyen_loi_thuong_mai_sang_http(exc) from exc

    if kq.get("outcome_class") == "business_error_with_committed_side_effect":
        return JSONResponse(status_code=409, content=kq)
    if kq.get("trang_thai_giao_dich") == "chua_ro_ket_qua":
        return JSONResponse(status_code=504, content=kq)
    return kq


@router.post("/mo-khoa", response_model=None)
async def api_mo_khoa_ton_kho(
    body: dict[str, Any] = Body(...),
    nguoi: dict[str, Any] = Depends(can_quyen("kho.mo_khoa")),
) -> dict[str, Any] | JSONResponse:
    """Mở khóa tồn kho có kiểm soát (`kho.mo_khoa`), sử dụng `stocktake_evidence_ref` đã kiểm kê xác nhận (`Mục 4.4`)."""
    if not isinstance(body, dict):
        raise HTTPException(status_code=422, detail={"ma_loi": "INVALID_PAYLOAD", "thong_diep": "Payload không hợp lệ."})

    # Kiểm tra các trường lạ ngoài hợp đồng (nhưng giữ thông báo nghiệp vụ rõ cho counted_qty / verified_counted_qty)
    cho_phep = {"idempotency_key", "item_code", "stocktake_evidence_ref", "ly_do", "warehouse", "counted_qty", "verified_counted_qty"}
    la = sorted(set(body.keys()) - cho_phep)
    if la:
        raise HTTPException(
            status_code=422,
            detail={"ok": False, "ma_loi": "UNKNOWN_FIELDS", "thong_diep": f"Trường không được phép: {la}"},
        )

    try:
        kq = await mo_khoa_ton_kho_co_kiem_soat(
            item_code=str(body.get("item_code") or ""),
            stocktake_evidence_ref=str(body.get("stocktake_evidence_ref") or ""),
            ly_do=str(body.get("ly_do") or ""),
            idempotency_key=str(body.get("idempotency_key") or ""),
            warehouse=str(body["warehouse"]) if body.get("warehouse") is not None else None,
            nguoi_thuc_hien=nguoi,
            caller_type="staff",
            raw_args=body,
        )
    except Exception as exc:  # noqa: BLE001
        raise _chuyen_loi_thuong_mai_sang_http(exc) from exc

    if kq.get("trang_thai_giao_dich") == "chua_ro_ket_qua":
        return JSONResponse(status_code=504, content=kq)
    return kq


@router.get("/lenh/{idempotency_key}")
async def api_tra_cuu_trang_thai_lenh_kho(
    idempotency_key: str,
    nguoi: dict[str, Any] = Depends(can_quyen("kho.doc")),
) -> dict[str, Any]:
    """Tra cứu chỉ đọc trạng thái lệnh kho từ PostgreSQL (`0` gọi ERPNext, `0` replay — `V02`, `V07`)."""
    try:
        return await tra_cuu_trang_thai_lenh_kho(
            idempotency_key=idempotency_key,
            nguoi_thuc_hien=nguoi,
            caller_type="staff",
        )
    except Exception as exc:  # noqa: BLE001
        raise _chuyen_loi_thuong_mai_sang_http(exc) from exc


@router.post("/lenh/{idempotency_key}/doi-soat", response_model=None)
async def api_doi_soat_lenh_kho(
    idempotency_key: str,
    nguoi: dict[str, Any] = Depends(can_mot_trong_quyen("kho.sua", "kho.mo_khoa")),
) -> dict[str, Any] | JSONResponse:
    """Đối soát lệnh kho bị quá hạn phản hồi theo đúng 2 bước `lookup_idempotency` -> replay cùng key (`INV-13`, `V02`)."""
    try:
        kq = await doi_soat_lenh_kho(
            idempotency_key=idempotency_key,
            nguoi_thuc_hien=nguoi,
            caller_type="staff",
        )
    except Exception as exc:  # noqa: BLE001
        raise _chuyen_loi_thuong_mai_sang_http(exc) from exc

    if kq.get("outcome_class") == "business_error_with_committed_side_effect":
        return JSONResponse(status_code=409, content=kq)
    if kq.get("outcome_class") == "rolled_back_rejection":
        return JSONResponse(status_code=422, content=kq)
    return kq


@router.get("/bien-dong")
async def api_so_bien_dong_kho(
    q: str = Query(default="", max_length=200),
    item_code: str = Query(default="", max_length=140),
    warehouse: str = Query(default="", max_length=140),
    loai_bien_dong: list[str] | None = Query(default=None),
    chieu_bien_dong: str = Query(default="", max_length=20),
    tu_ngay: str = Query(default="", max_length=20),
    den_ngay: str = Query(default="", max_length=20),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    nguoi: dict[str, Any] = Depends(can_quyen("kho.doc")),
) -> dict[str, Any]:
    """Tra cứu Sổ biến động kho chuẩn `SLE` ERPNext có phân trang, lọc và làm giàu kiểm toán (`TK-11`, `D-INV-03`)."""
    try:
        return await truy_van_so_bien_dong_kho(
            tu_khoa=q,
            item_code=item_code,
            warehouse=warehouse,
            loai_bien_dong=loai_bien_dong,
            chieu_bien_dong=chieu_bien_dong,
            tu_ngay=tu_ngay,
            den_ngay=den_ngay,
            limit=limit,
            offset=offset,
            nguoi_thuc_hien=nguoi,
            caller_type="staff",
        )
    except Exception as exc:  # noqa: BLE001
        raise _chuyen_loi_thuong_mai_sang_http(exc) from exc
