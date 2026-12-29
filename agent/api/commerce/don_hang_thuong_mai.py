"""
Router HTTP quản trị Đơn hàng thương mại 8 trục, Báo giá, Sửa/Hủy trước bàn giao và Sổ thanh toán (`WP-CM-08` — Mục 5).

NGUYÊN TẮC BẢO MẬT & PHÂN QUYỀN (`core-architecture.md`)
--------------------------------------------------------
1. Mọi endpoint đều khai báo `Depends(can_quyen(...))` thuộc tập quyền chuẩn `QUYEN`
   (`don.doc`, `don.tao`, `don.sua`, `don.duyet`, `van_chuyen.ban_giao`).
2. Không sử dụng hậu tố tạm thời (`_v2`, `_new`); đặt trong miền không gian tên sạch `/api/don-hang-thuong-mai/*`
   đồng bộ với `/api/san-pham-quan-tri/*`, `/api/khuyen-mai-quan-tri/*` và `/api/kho-quan-tri/*`.
3. Toàn bộ thao tác tạo, duyệt, sửa, hủy, xuất kho bàn giao và ghi nhận thanh toán đều đi qua đúng một tầng
   Business Services thương mại (`agent/commerce/`), không giữ giao dịch PostgreSQL qua HTTP (`D-02`).
"""
from __future__ import annotations

from typing import Any
from uuid import UUID

from fastapi import APIRouter, Body, Depends, HTTPException, Query
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, StrictInt, ValidationError

from agent.commerce import chot_phi_van_chuyen
from agent.commerce.don_hang_nghiep_vu import (
    bao_gia_don_hang_dashboard,
    doi_soat_lenh_don_hang_dashboard,
    duyet_don_cho_duyet_dashboard,
    huy_don_truoc_ban_giao_dashboard,
    sua_san_pham_uu_dai_phi_ship_don_dashboard,
    sua_thong_tin_giao_hang_don_dashboard,
    tao_va_xac_nhan_don_truc_tiep_dashboard,
    tao_yeu_cau_dat_hang_dashboard,
    tra_cuu_trang_thai_bao_gia_dashboard,
    tra_cuu_trang_thai_lenh_don_dashboard,
    xac_nhan_bao_gia_dashboard,
    xuat_kho_ban_giao_don_dashboard,
)
from agent.commerce.don_hang_truy_van import (
    chi_tiet_don_hang_thuong_mai,
    danh_sach_don_hang_thuong_mai,
    danh_sach_van_don_thuong_mai,
)
from agent.commerce.thanh_toan import ghi_nhan_thanh_toan_don_hang, lay_so_thanh_toan_don
from agent.commerce.service import _giao_dich_pg_ngan, _kiem_pham_vi_don_hien_hanh, _ten_nguoi_thuc_hien
from agent.shipping import doi_soat as shipping_doi_soat
from agent.shipping.service import (
    cau_hinh_van_chuyen_hien_tai,
    tao_van_don_don_hang,
    tinh_phi_van_chuyen,
    tra_cuu_van_don_don_hang,
)

from agent.api.commerce.chot_che_do import can_che_do_erpnext
from agent.api.commerce.kho_quan_tri import _chuyen_loi_thuong_mai_sang_http
from agent.api.phu_thuoc import can_mot_trong_quyen, can_quyen

# Chốt chế độ đặt ở CỬA router (xem `chot_che_do.py`): route thêm sau tự được khoá.
router = APIRouter(
    prefix="/api/don-hang-thuong-mai",
    tags=["don-hang-thuong-mai"],
    dependencies=[Depends(can_che_do_erpnext)],
)


class DongBaoGiaIn(BaseModel):
    model_config = ConfigDict(extra="allow")

    item_code: str = Field(..., min_length=1, max_length=140)
    qty: StrictInt
    warehouse: str | None = Field(default=None, max_length=140)


class TaoBaoGiaBody(BaseModel):
    model_config = ConfigDict(extra="allow")

    items: list[DongBaoGiaIn] = Field(..., min_length=1, max_length=100)
    conversation_id: UUID | None = None
    contact_id: UUID | None = None
    target_order_id: UUID | None = None
    voucher_code: str | None = Field(default=None, max_length=80)
    shipping_fee_vnd: StrictInt | None = None
    shipping_discount_vnd: StrictInt | None = None
    prepaid_vnd: StrictInt | None = None
    ttl_seconds: StrictInt | None = None
    # Địa chỉ giao hàng của form, để máy chủ tự hỏi lại hãng khi kiểm phí ship gửi lên.
    khach_dia_chi: str | None = Field(default=None, max_length=500)


class XacNhanBaoGiaBody(BaseModel):
    model_config = ConfigDict(extra="allow")

    confirmation_message_id: UUID | None = None
    manual_confirmation_note: str | None = Field(default=None, max_length=500)
    conversation_id: UUID | None = None


class TaoDonTuBaoGiaBody(BaseModel):
    model_config = ConfigDict(extra="allow")

    quote_token: str = Field(..., min_length=4, max_length=120)
    khach_ten: str = Field(..., min_length=1, max_length=200)
    khach_sdt: str = Field(..., min_length=1, max_length=40)
    khach_dia_chi: str = Field(..., min_length=1, max_length=500)
    ghi_chu: str | None = Field(default=None, max_length=500)
    conversation_id: UUID | None = None
    idempotency_key: str | None = Field(default=None, max_length=140)
    send_notification: bool = True


class DuyetDonChoDuyetBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    idempotency_key: str | None = Field(default=None, max_length=140)
    send_notification: bool = True


class NguoiNhanSuaBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    receiver_name: str | None = Field(default=None, max_length=200)
    receiver_phone: str | None = Field(default=None, max_length=40)
    shipping_address: str | None = Field(default=None, max_length=500)
    shipping_note: str | None = Field(default=None, max_length=500)


class HuyDonBody(BaseModel):
    model_config = ConfigDict(extra="allow")

    cancel_reason: str = Field(..., min_length=1, max_length=500)
    expected_revision: StrictInt | None = None
    idempotency_key: str | None = Field(default=None, max_length=140)
    send_notification: bool = True


class BangChungBanGiaoIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    handoff_source: str = Field(..., min_length=1, max_length=60)
    handoff_ref: str = Field(..., min_length=1, max_length=140)


class XuatKhoBanGiaoBody(BaseModel):
    model_config = ConfigDict(extra="allow")

    expected_revision: StrictInt
    bang_chung_ban_giao: BangChungBanGiaoIn | None = None
    idempotency_key: str | None = Field(default=None, max_length=140)
    send_notification: bool = True


class GhiThanhToanBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    idempotency_key: str = Field(..., min_length=1, max_length=140)
    amount_vnd: StrictInt
    payment_method: str = Field(default="bank_transfer", max_length=40)
    reference_code: str | None = Field(default=None, max_length=120)
    carrier_waybill_ref: str | None = Field(default=None, max_length=120)
    note: str | None = Field(default=None, max_length=500)
    paid_at: str | None = Field(default=None, max_length=64)


class DoiSoatLenhDonBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    command_id: UUID | None = None


class TinhPhiVanChuyenBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    order_id: UUID | None = None
    khach_dia_chi: str | None = Field(default=None, max_length=500)
    items: list[DongBaoGiaIn] | None = None
    tong_khoi_luong_gram: StrictInt | None = None
    gia_tri_don_vnd: StrictInt | None = None
    thu_ho_cod_vnd: StrictInt | None = None
    service_id: StrictInt | None = None
    service_type_id: StrictInt = 2
    coupon: str = Field(default="", max_length=80)
    transport: str = Field(default="road", max_length=20)
    deliver_option: str = Field(default="", max_length=40)
    hang: str = Field(default="", max_length=16)


class TaoVanDonDonHangBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    hang: str = Field(default="", max_length=16)
    van_tay_van_hanh: str = Field(default="", max_length=32)
    yeu_cau_giao: str = Field(default="KHONGCHOXEMHANG", max_length=32)
    ghi_chu: str | None = Field(default=None, max_length=500)


@router.get("")
async def api_danh_sach_don_hang_thuong_mai(
    q: str = Query(default="", max_length=200),
    kenh: list[str] | None = Query(default=None),
    phe_duyet: list[str] | None = Query(default=None),
    thuong_mai: list[str] | None = Query(default=None),
    giu_hang: list[str] | None = Query(default=None),
    van_chuyen: list[str] | None = Query(default=None),
    thanh_toan: list[str] | None = Query(default=None),
    doi_tra: list[str] | None = Query(default=None),
    hoan_tien: list[str] | None = Query(default=None),
    dong_bo: list[str] | None = Query(default=None),
    can_xu_ly: bool = Query(default=False),
    contact_id: UUID | None = Query(default=None),
    conversation_id: UUID | None = Query(default=None),
    tu_ngay: str = Query(default="", max_length=20),
    den_ngay: str = Query(default="", max_length=20),
    limit: int = Query(default=20, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    nguoi: dict[str, Any] = Depends(can_quyen("don.doc")),
) -> dict[str, Any]:
    """Danh sách đơn hàng 8 trục có phân trang, tìm kiếm, lọc đa chiều và 4 thẻ KPI (`DH-01`, `DH-02`)."""
    try:
        return await danh_sach_don_hang_thuong_mai(
            tu_khoa=q,
            kenh=kenh,
            phe_duyet=phe_duyet,
            thuong_mai=thuong_mai,
            giu_hang=giu_hang,
            van_chuyen=van_chuyen,
            thanh_toan=thanh_toan,
            doi_tra=doi_tra,
            hoan_tien=hoan_tien,
            dong_bo=dong_bo,
            chi_can_xu_ly=can_xu_ly,
            contact_id=contact_id,
            conversation_id=conversation_id,
            tu_ngay=tu_ngay,
            den_ngay=den_ngay,
            limit=limit,
            offset=offset,
            nguoi_thuc_hien=nguoi,
        )
    except Exception as exc:  # noqa: BLE001
        raise _chuyen_loi_thuong_mai_sang_http(exc) from exc


@router.get("/van-chuyen")
async def api_danh_sach_van_don_thuong_mai(
    q: str = Query(default="", max_length=200),
    trang_thai: list[str] | None = Query(default=None),
    kpi: str = Query(default="", max_length=40),
    limit: int = Query(default=20, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    nguoi: dict[str, Any] = Depends(can_quyen("van_chuyen.doc")),
) -> dict[str, Any]:
    """Danh sách vận đơn thương mại (4 KPI, tìm kiếm, lọc trạng thái giao hàng, phân trang)."""
    try:
        return await danh_sach_van_don_thuong_mai(
            tu_khoa=q,
            trang_thai=trang_thai,
            kpi=kpi,
            limit=limit,
            offset=offset,
            nguoi_thuc_hien=nguoi,
        )
    except Exception as exc:  # noqa: BLE001
        raise _chuyen_loi_thuong_mai_sang_http(exc) from exc


@router.get("/van-chuyen/cau-hinh-hien-tai")
async def api_cau_hinh_van_chuyen_hien_tai(
    nguoi: dict[str, Any] = Depends(
        can_mot_trong_quyen("van_chuyen.doc", "van_chuyen.tao", "don.tao", "don.sua")
    ),
) -> dict[str, Any]:
    """Thông tin chỉ đọc hãng vận chuyển đang kích hoạt và quyền ngoại lệ nhập phí thủ công cho form tạo đơn."""
    try:
        kq = await cau_hinh_van_chuyen_hien_tai()
        # Hai cờ này chỉ để giao diện ẩn/hiện ô nhập; chốt thật nằm ở `tao_bao_gia_song`, đọc cùng điều kiện.
        kq["co_ngoai_le_phi_thu_cong"] = chot_phi_van_chuyen.co_ngoai_le_phi_thu_cong(nguoi)
        kq["cho_phep_nhap_phi_thu_cong"] = chot_phi_van_chuyen.cho_phep_nhap_phi_thu_cong(
            nguoi, san_sang_tinh_phi=bool(kq.get("san_sang_tinh_phi"))
        )
        return kq
    except Exception as exc:  # noqa: BLE001
        raise _chuyen_loi_thuong_mai_sang_http(exc) from exc


@router.post("/van-chuyen/tinh-phi")
async def api_tinh_phi_van_chuyen(
    body: TinhPhiVanChuyenBody,
    nguoi: dict[str, Any] = Depends(
        can_mot_trong_quyen("van_chuyen.doc", "van_chuyen.tao", "don.tao", "don.sua")
    ),
) -> dict[str, Any]:
    """Tính phí vận chuyển dự kiến qua API hãng (GHN/GHTK), tuyệt đối không tự tính công thức tay."""
    try:
        items_dict = [it.model_dump() for it in body.items] if body.items is not None else None
        return await tinh_phi_van_chuyen(
            order_id=body.order_id,
            khach_dia_chi=body.khach_dia_chi,
            items=items_dict,
            tong_khoi_luong_gram=body.tong_khoi_luong_gram,
            gia_tri_don_vnd=body.gia_tri_don_vnd,
            thu_ho_cod_vnd=body.thu_ho_cod_vnd,
            service_id=body.service_id,
            service_type_id=body.service_type_id,
            coupon=body.coupon,
            transport=body.transport,
            deliver_option=body.deliver_option,
            hang_yeu_cau=body.hang,
            nguoi_thuc_hien=nguoi,
            caller_type="staff",
        )
    except Exception as exc:  # noqa: BLE001
        raise _chuyen_loi_thuong_mai_sang_http(exc) from exc


@router.post("/bao-gia")
async def api_tao_bao_gia_don_hang(
    body: TaoBaoGiaBody,
    nguoi: dict[str, Any] = Depends(can_mot_trong_quyen("don.tao", "don.sua", "don.duyet")),
) -> dict[str, Any]:
    """Tạo báo giá sống stateless từ ERPNext (`0` giữ hàng, `0` trừ lượt voucher, lưu `Quote Snapshot`)."""
    raw = body.model_dump(exclude_none=True)
    try:
        return await bao_gia_don_hang_dashboard(
            items=[it.model_dump(exclude_none=True) for it in body.items],
            conversation_id=body.conversation_id,
            contact_id=body.contact_id,
            target_order_id=body.target_order_id,
            voucher_code=body.voucher_code,
            shipping_fee_vnd=body.shipping_fee_vnd,
            shipping_discount_vnd=body.shipping_discount_vnd,
            prepaid_vnd=body.prepaid_vnd,
            ttl_seconds=body.ttl_seconds,
            nguoi_thuc_hien=nguoi,
            raw_args=raw,
            khach_dia_chi=body.khach_dia_chi,
        )
    except Exception as exc:  # noqa: BLE001
        raise _chuyen_loi_thuong_mai_sang_http(exc) from exc


@router.get("/bao-gia/{quote_token}")
async def api_tra_cuu_trang_thai_bao_gia(
    quote_token: str,
    nguoi: dict[str, Any] = Depends(can_quyen("don.doc")),
) -> dict[str, Any]:
    """Tra cứu chỉ đọc trạng thái `Quote Snapshot` và đơn/lệnh liên kết để khôi phục sau refresh/mất response (`V07`)."""
    try:
        return await tra_cuu_trang_thai_bao_gia_dashboard(quote_token=quote_token, nguoi_thuc_hien=nguoi)
    except Exception as exc:  # noqa: BLE001
        raise _chuyen_loi_thuong_mai_sang_http(exc) from exc


@router.post("/bao-gia/{quote_token}/xac-nhan")
async def api_xac_nhan_bao_gia(
    quote_token: str,
    body: XacNhanBaoGiaBody,
    nguoi: dict[str, Any] = Depends(can_mot_trong_quyen("don.tao", "don.sua", "don.duyet")),
) -> dict[str, Any]:
    """Gắn bằng chứng xác nhận khách hàng vào `Quote Snapshot` (`PG0-04`)."""
    raw = body.model_dump(exclude_none=True)
    try:
        return await xac_nhan_bao_gia_dashboard(
            quote_token=quote_token,
            confirmation_message_id=body.confirmation_message_id,
            manual_confirmation_note=body.manual_confirmation_note,
            conversation_id=body.conversation_id,
            nguoi_thuc_hien=nguoi,
            raw_args=raw,
        )
    except Exception as exc:  # noqa: BLE001
        raise _chuyen_loi_thuong_mai_sang_http(exc) from exc


@router.post("/yeu-cau-cho-duyet")
async def api_tao_yeu_cau_cho_duyet(
    body: TaoDonTuBaoGiaBody,
    nguoi: dict[str, Any] = Depends(can_quyen("don.tao")),
) -> dict[str, Any]:
    """Tạo `Order Request` chờ duyệt (`cho_duyet`, `0` giữ hàng `SRE`, `0` trừ lượt voucher)."""
    raw = body.model_dump(exclude_none=True)
    try:
        return await tao_yeu_cau_dat_hang_dashboard(
            quote_token=body.quote_token,
            khach_ten=body.khach_ten,
            khach_sdt=body.khach_sdt,
            khach_dia_chi=body.khach_dia_chi,
            ghi_chu=body.ghi_chu,
            conversation_id=body.conversation_id,
            idempotency_key=body.idempotency_key,
            nguoi_thuc_hien=nguoi,
            raw_args=raw,
        )
    except Exception as exc:  # noqa: BLE001
        raise _chuyen_loi_thuong_mai_sang_http(exc) from exc


@router.post("/xac-nhan-truc-tiep", response_model=None)
async def api_tao_va_xac_nhan_don_truc_tiep(
    body: TaoDonTuBaoGiaBody,
    nguoi: dict[str, Any] = Depends(can_mot_trong_quyen("don.tao", "don.duyet")),
) -> dict[str, Any] | JSONResponse:
    """Tạo và xác nhận ngay đơn hàng thương mại trên ERPNext (`Sales Order` + `100%` `SRE` + `Coupon Usage`)."""
    raw = body.model_dump(exclude_none=True)
    try:
        kq = await tao_va_xac_nhan_don_truc_tiep_dashboard(
            quote_token=body.quote_token,
            khach_ten=body.khach_ten,
            khach_sdt=body.khach_sdt,
            khach_dia_chi=body.khach_dia_chi,
            ghi_chu=body.ghi_chu,
            conversation_id=body.conversation_id,
            idempotency_key=body.idempotency_key,
            send_notification=body.send_notification,
            nguoi_thuc_hien=nguoi,
            raw_args=raw,
        )
    except Exception as exc:  # noqa: BLE001
        raise _chuyen_loi_thuong_mai_sang_http(exc) from exc

    if kq.get("trang_thai_giao_dich") == "chua_ro_ket_qua":
        return JSONResponse(status_code=504, content=kq)
    return kq


@router.get("/lenh/{idempotency_key}")
async def api_tra_cuu_trang_thai_lenh_don(
    idempotency_key: str,
    nguoi: dict[str, Any] = Depends(can_quyen("don.doc")),
) -> dict[str, Any]:
    """Tra cứu chỉ đọc trạng thái `commerce_commands` theo `idempotency_key` (`0` gọi ERPNext, `0` replay — `V02`, `V07`)."""
    try:
        return await tra_cuu_trang_thai_lenh_don_dashboard(
            idempotency_key=idempotency_key,
            nguoi_thuc_hien=nguoi,
        )
    except Exception as exc:  # noqa: BLE001
        raise _chuyen_loi_thuong_mai_sang_http(exc) from exc


@router.get("/{order_id}")
async def api_chi_tiet_don_hang_thuong_mai(
    order_id: UUID,
    nguoi: dict[str, Any] = Depends(can_quyen("don.doc")),
) -> dict[str, Any]:
    """Chi tiết đơn hàng 8 trục, C360 vs người nhận, revision ERPNext, sổ thanh toán và lịch sử kiểm toán (`DH-03`)."""
    try:
        return await chi_tiet_don_hang_thuong_mai(order_id, nguoi_thuc_hien=nguoi, caller_type="staff")
    except Exception as exc:  # noqa: BLE001
        raise _chuyen_loi_thuong_mai_sang_http(exc) from exc


@router.post("/{order_id}/duyet", response_model=None)
async def api_duyet_don_cho_duyet(
    order_id: UUID,
    body: DuyetDonChoDuyetBody | None = None,
    nguoi: dict[str, Any] = Depends(can_quyen("don.duyet")),
) -> dict[str, Any] | JSONResponse:
    """Phê duyệt `Order Request` chờ duyệt sang `Sales Order` giữ hàng nguyên tử (`don.duyet`, `DH-08`)."""
    pl = body or DuyetDonChoDuyetBody()
    try:
        kq = await duyet_don_cho_duyet_dashboard(
            order_id=order_id,
            idempotency_key=pl.idempotency_key,
            send_notification=pl.send_notification,
            nguoi_thuc_hien=nguoi,
            raw_args=pl.model_dump(exclude_none=True),
        )
    except Exception as exc:  # noqa: BLE001
        raise _chuyen_loi_thuong_mai_sang_http(exc) from exc

    if kq.get("trang_thai_giao_dich") == "chua_ro_ket_qua":
        return JSONResponse(status_code=504, content=kq)
    return kq


@router.post("/{order_id}/sua-giao-hang", response_model=None)
async def api_sua_thong_tin_giao_hang_don(
    order_id: UUID,
    body: dict[str, Any] = Body(...),
    nguoi: dict[str, Any] = Depends(can_quyen("don.sua")),
) -> dict[str, Any] | JSONResponse:
    """Sửa thông tin người nhận / địa chỉ giao hàng trước bàn giao (`DH-05`), chặn đổi danh tính đơn gốc."""
    if not isinstance(body, dict):
        raise HTTPException(status_code=422, detail={"ma_loi": "INVALID_PAYLOAD", "thong_diep": "Payload không hợp lệ."})
    exp_rev = body.get("expected_revision")
    if isinstance(exp_rev, bool) or not isinstance(exp_rev, int):
        raise HTTPException(
            status_code=422,
            detail={"ok": False, "ma_loi": "INVALID_EXPECTED_REVISION", "thong_diep": "expected_revision phải là số nguyên."},
        )
    rec_raw = body.get("receiver_info")
    if not isinstance(rec_raw, dict):
        raise HTTPException(
            status_code=422,
            detail={"ok": False, "ma_loi": "MISSING_RECEIVER_INFO", "thong_diep": "Thiếu object receiver_info."},
        )
    try:
        rec = NguoiNhanSuaBody.model_validate(rec_raw)
    except ValidationError as exc_val:
        raise HTTPException(
            status_code=422,
            detail={"ok": False, "ma_loi": "INVALID_RECEIVER_INFO", "thong_diep": str(exc_val)},
        ) from exc_val
    try:
        kq = await sua_thong_tin_giao_hang_don_dashboard(
            order_id=order_id,
            expected_revision=exp_rev,
            receiver_info=rec.model_dump(exclude_none=True),
            amend_reason=str(body.get("amend_reason") or ""),
            idempotency_key=str(body["idempotency_key"]) if body.get("idempotency_key") is not None else None,
            send_notification=bool(body.get("send_notification", True)),
            nguoi_thuc_hien=nguoi,
            raw_args=body,
        )
    except Exception as exc:  # noqa: BLE001
        raise _chuyen_loi_thuong_mai_sang_http(exc) from exc

    if kq.get("trang_thai_giao_dich") == "chua_ro_ket_qua":
        return JSONResponse(status_code=504, content=kq)
    return kq


@router.post("/{order_id}/sua-san-pham", response_model=None)
async def api_sua_san_pham_uu_dai_don(
    order_id: UUID,
    body: dict[str, Any] = Body(...),
    nguoi: dict[str, Any] = Depends(can_quyen("don.sua")),
) -> dict[str, Any] | JSONResponse:
    """Sửa sản phẩm / số lượng / voucher / phí vận chuyển trước bàn giao qua `Quote Snapshot` xác nhận (`DH-06`, `DH-07`, `DH-11`)."""
    if not isinstance(body, dict):
        raise HTTPException(status_code=422, detail={"ma_loi": "INVALID_PAYLOAD", "thong_diep": "Payload không hợp lệ."})
    exp_rev = body.get("expected_revision")
    if isinstance(exp_rev, bool) or not isinstance(exp_rev, int):
        raise HTTPException(
            status_code=422,
            detail={"ok": False, "ma_loi": "INVALID_EXPECTED_REVISION", "thong_diep": "expected_revision phải là số nguyên."},
        )
    rec_parsed: dict[str, Any] | None = None
    if body.get("receiver_info") is not None:
        if not isinstance(body["receiver_info"], dict):
            raise HTTPException(status_code=422, detail={"ok": False, "ma_loi": "INVALID_RECEIVER_INFO", "thong_diep": "receiver_info phải là object."})
        try:
            rec_parsed = NguoiNhanSuaBody.model_validate(body["receiver_info"]).model_dump(exclude_none=True)
        except ValidationError as exc_val:
            raise HTTPException(
                status_code=422,
                detail={"ok": False, "ma_loi": "INVALID_RECEIVER_INFO", "thong_diep": str(exc_val)},
            ) from exc_val

    try:
        kq = await sua_san_pham_uu_dai_phi_ship_don_dashboard(
            order_id=order_id,
            expected_revision=exp_rev,
            quote_token=str(body.get("quote_token") or ""),
            amend_reason=str(body.get("amend_reason") or ""),
            receiver_info=rec_parsed,
            force_cancel_amend=bool(body.get("force_cancel_amend", False)),
            idempotency_key=str(body["idempotency_key"]) if body.get("idempotency_key") is not None else None,
            send_notification=bool(body.get("send_notification", True)),
            nguoi_thuc_hien=nguoi,
            raw_args=body,
        )
    except Exception as exc:  # noqa: BLE001
        raise _chuyen_loi_thuong_mai_sang_http(exc) from exc

    if kq.get("trang_thai_giao_dich") == "chua_ro_ket_qua":
        return JSONResponse(status_code=504, content=kq)
    return kq


@router.post("/{order_id}/huy", response_model=None)
async def api_huy_don_truoc_ban_giao(
    order_id: UUID,
    body: HuyDonBody,
    nguoi: dict[str, Any] = Depends(can_quyen("don.sua")),
) -> dict[str, Any] | JSONResponse:
    """Hủy đơn trước bàn giao (`DH-09`, `DH-10`): giải phóng `SRE`, hoàn lượt voucher, ghi `can_hoan_tien` nếu đã thu."""
    raw = body.model_dump(exclude_none=True)
    try:
        kq = await huy_don_truoc_ban_giao_dashboard(
            order_id=order_id,
            cancel_reason=body.cancel_reason,
            expected_revision=body.expected_revision,
            idempotency_key=body.idempotency_key,
            send_notification=body.send_notification,
            nguoi_thuc_hien=nguoi,
            raw_args=raw,
        )
    except Exception as exc:  # noqa: BLE001
        raise _chuyen_loi_thuong_mai_sang_http(exc) from exc

    if kq.get("trang_thai_giao_dich") == "chua_ro_ket_qua":
        return JSONResponse(status_code=504, content=kq)
    return kq


@router.post("/{order_id}/xuat-kho-ban-giao", response_model=None)
async def api_xuat_kho_ban_giao_don(
    order_id: UUID,
    body: XuatKhoBanGiaoBody,
    nguoi: dict[str, Any] = Depends(can_quyen("van_chuyen.ban_giao")),
) -> dict[str, Any] | JSONResponse:
    """Xác nhận bàn giao xuất kho `100%` đơn qua `deliver_order_atomic` (`van_chuyen.ban_giao`, hỗ trợ `D-INV-01`)."""
    raw = body.model_dump(exclude_none=True)
    try:
        kq = await xuat_kho_ban_giao_don_dashboard(
            order_id=order_id,
            expected_revision=body.expected_revision,
            bang_chung_ban_giao=(
                body.bang_chung_ban_giao.model_dump() if body.bang_chung_ban_giao is not None else None
            ),
            idempotency_key=body.idempotency_key,
            send_notification=body.send_notification,
            nguoi_thuc_hien=nguoi,
            raw_args=raw,
        )
    except Exception as exc:  # noqa: BLE001
        raise _chuyen_loi_thuong_mai_sang_http(exc) from exc

    if kq.get("trang_thai_giao_dich") == "chua_ro_ket_qua":
        return JSONResponse(status_code=504, content=kq)
    return kq


@router.get("/{order_id}/thanh-toan")
async def api_lay_so_thanh_toan_don(
    order_id: UUID,
    nguoi: dict[str, Any] = Depends(can_quyen("don.doc")),
) -> dict[str, Any]:
    """Đọc toàn bộ sổ bút toán thanh toán append-only và 4 chỉ số tài chính / COD tách biệt (`DH-12`)."""
    try:
        return await lay_so_thanh_toan_don(order_id, nguoi_thuc_hien=nguoi, caller_type="staff")
    except Exception as exc:  # noqa: BLE001
        raise _chuyen_loi_thuong_mai_sang_http(exc) from exc


@router.post("/{order_id}/thanh-toan")
async def api_ghi_nhan_thanh_toan_don(
    order_id: UUID,
    body: GhiThanhToanBody,
    nguoi: dict[str, Any] = Depends(can_quyen("don.sua")),
) -> dict[str, Any]:
    """Ghi nhận bút toán thanh toán vận hành thủ công append-only (`DH-12`, kiểm tra trần `payable_total_vnd`)."""
    try:
        return await ghi_nhan_thanh_toan_don_hang(
            order_id=order_id,
            amount_vnd=body.amount_vnd,
            payment_method=body.payment_method,
            idempotency_key=body.idempotency_key,
            reference_code=body.reference_code,
            carrier_waybill_ref=body.carrier_waybill_ref,
            note=body.note,
            paid_at=body.paid_at,
            nguoi_thuc_hien=nguoi,
            caller_type="staff",
        )
    except Exception as exc:  # noqa: BLE001
        raise _chuyen_loi_thuong_mai_sang_http(exc) from exc


@router.post("/{order_id}/doi-soat-lenh")
async def api_doi_soat_lenh_don(
    order_id: UUID,
    body: DoiSoatLenhDonBody | None = None,
    nguoi: dict[str, Any] = Depends(
        can_mot_trong_quyen("don.tao", "don.sua", "don.duyet", "van_chuyen.ban_giao")
    ),
) -> dict[str, Any]:
    """Đối soát lệnh `commerce_commands` đang `unknown_timeout`/`pending_reconcile` của đơn (`DA-04`)."""
    pl = body or DoiSoatLenhDonBody()
    try:
        return await doi_soat_lenh_don_hang_dashboard(
            order_id=order_id,
            command_id=pl.command_id,
            nguoi_thuc_hien=nguoi,
        )
    except Exception as exc:  # noqa: BLE001
        raise _chuyen_loi_thuong_mai_sang_http(exc) from exc


@router.get("/{order_id}/van-chuyen")
async def api_tra_cuu_van_chuyen_don(
    order_id: UUID,
    refresh: bool = Query(default=False),
    nguoi: dict[str, Any] = Depends(can_quyen("van_chuyen.doc")),
) -> dict[str, Any]:
    """Tra cứu thông tin vận đơn, lịch sử CSKH và hành trình mới nhất của đơn hàng."""
    try:
        return await tra_cuu_van_don_don_hang(
            order_id=order_id,
            refresh=refresh,
            nguoi_thuc_hien=nguoi,
            caller_type="staff",
        )
    except Exception as exc:  # noqa: BLE001
        raise _chuyen_loi_thuong_mai_sang_http(exc) from exc


@router.post("/{order_id}/van-chuyen", response_model=None)
async def api_tao_van_don_don_thuong_mai(
    order_id: UUID,
    body: TaoVanDonDonHangBody | None = None,
    nguoi: dict[str, Any] = Depends(can_quyen("van_chuyen.tao")),
) -> dict[str, Any] | JSONResponse:
    """Tạo vận đơn 1:1 cho đơn hàng đã xác nhận trên ERPNext."""
    pl = body or TaoVanDonDonHangBody()
    try:
        kq = await tao_van_don_don_hang(
            order_id=order_id,
            hang_yeu_cau=pl.hang,
            van_tay_xac_nhan=pl.van_tay_van_hanh,
            yeu_cau_giao=pl.yeu_cau_giao,
            ghi_chu=pl.ghi_chu,
            nguoi_thuc_hien=nguoi,
            caller_type="staff",
        )
    except Exception as exc:  # noqa: BLE001
        raise _chuyen_loi_thuong_mai_sang_http(exc) from exc

    if kq.get("khong_ro_ket_qua"):
        return JSONResponse(status_code=int(kq.get("http_status") or 504), content=kq)
    return kq


@router.post("/{order_id}/van-chuyen/doi-soat", response_model=None)
async def api_doi_soat_van_don_thuong_mai(
    order_id: UUID,
    nguoi: dict[str, Any] = Depends(can_quyen("van_chuyen.tao")),
) -> dict[str, Any] | JSONResponse:
    """Đối soát lại yêu cầu tạo vận đơn đang bị `unknown_timeout`/`manual_required`."""
    try:
        async with _giao_dich_pg_ngan() as conn:
            await _kiem_pham_vi_don_hien_hanh(conn, order_id, caller_type="staff", nguoi=nguoi, khoa_dong=False)
        kq = await shipping_doi_soat.kiem_tra_lai_thu_cong(
            order_id,
            actor=_ten_nguoi_thuc_hien(nguoi, caller_type="staff"),
        )
    except Exception as exc:  # noqa: BLE001
        raise _chuyen_loi_thuong_mai_sang_http(exc) from exc

    if not kq.get("ok") and kq.get("status_code"):
        return JSONResponse(status_code=int(kq["status_code"]), content=kq)
    return kq
