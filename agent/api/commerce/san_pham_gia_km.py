"""
API quản trị Sản phẩm, Danh mục, Ảnh, Giá bán và Khuyến mãi/Voucher trên Dashboard CSKH (WP-CM-07).

NGUYÊN TẮC KIẾN TRÚC B1-LEAN & AN TOÀN GIAO DỊCH
------------------------------------------------
1. Tái sử dụng 100% `NguonErpNext` (Adapter v2 — `WP-PE-06`) và các RPC nguyên tử của
   `cskh_commerce` (`set_item_price_atomic`, `set_item_status_atomic`, `promo_rpc.*`, `quote_order`).
2. Cấm tuyệt đối fallback sang `data/catalog.json` hoặc bảng tạm PostgreSQL; cấm trả giá `0đ`
   hoặc tồn `0` giả khi dữ liệu thiếu hay khi mất kết nối ERPNext (`DS-02`, `DS-08`).
3. Phân quyền hỏng-đóng (`fail-closed`) độc lập giữa `kho.doc`, `san_pham.sua`, `gia_ban.sua`,
   `khuyen_mai.doc` và `khuyen_mai.sua`. Nhân viên chỉ có `san_pham.sua` không thể sửa giá bán
   kể cả qua payload ghép; nhân viên chỉ có `gia_ban.sua` được cập nhật riêng giá bán.
4. Khi lưu đồng thời `Item` và `Item Price` (hai thao tác HTTP độc lập tới ERPNext):
   - Xác thực toàn bộ quyền và định dạng giá nguyên VND trước khi ghi bước đầu tiên.
   - Không tuyên bố hai lệnh HTTP là một giao dịch nguyên tử.
   - Nếu `Item` đã lưu nhưng `Item Price` lỗi/timeout, trả HTTP `207` kèm `partial_success=True`,
     `item_saved=True`, `price_saved=False` để giao diện cho phép thử lại riêng bước lưu giá
     mà không tạo trùng sản phẩm.
5. Điều chỉnh phạm vi `SP-10` đã thống nhất (`CHANGED_SCOPE_PENDING_BASELINE_UPDATE`):
   - Không nhận và không hiển thị 6 trường tư vấn chuyên sâu trên form sản phẩm.
   - Khi cập nhật `Item`, chỉ gửi các trường thương mại được sửa để Frappe bảo toàn nguyên vẹn
     mọi dữ liệu tư vấn `SP-10` đã có trên ERPNext.
"""
from __future__ import annotations

import hashlib
from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import Any
from urllib.parse import quote

from fastapi import APIRouter, Depends, File, HTTPException, Query, Response, UploadFile
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, StrictFloat, StrictInt

from agent import cau_hinh_dong, db
from agent.audit import nhat_ky_kiem_toan
from agent.security import xac_thuc
from agent.erp import nha_may
from agent.erp.cong import Cong
from agent.erp.hop_dong import LoiERP
from agent.erp.loi_v2 import LoiPhanLoaiERP, PhanLoaiLoiERP, phan_loai_hien_thi_ui
from agent.erp.thuong_mai_v2 import (
    CHUA_GAN_THUONG_HIEU,
    DUNG_LUONG_ANH_TOI_DA_BYTES,
    MUI_GIO_VN,
    TapPhuongThucErpNextV2,
    kiem_gia_nguyen_vnd,
)

from agent.api.phu_thuoc import can_quyen

router = APIRouter(tags=["san-pham-gia-km"])


# =====================================================================
#  Hạ tầng lấy Adapter v2, chuẩn hóa lỗi & làm sạch bí mật
# =====================================================================


def _ten_tac_nhan(nguoi: Mapping[str, Any]) -> str:
    return str(nguoi.get("ten_dang_nhap") or nguoi.get("id") or "staff")


def _lam_sach_thong_diep(van_ban: str) -> str:
    sach = nhat_ky_kiem_toan.lam_sach(van_ban or "")
    return str(sach)


def _chi_tiet_loi_erp(exc: LoiPhanLoaiERP) -> dict[str, Any]:
    ui = phan_loai_hien_thi_ui(exc)
    ma_http = int(ui["http_status"])
    thong_diep = _lam_sach_thong_diep(exc.thong_diep)
    if ui["nhom_loi_ui"] == "chua_xac_dinh_timeout":
        thong_diep = (
            "Kết quả thao tác ghi sang ERPNext chưa xác định do quá thời gian chờ phản hồi. "
            "Tuyệt đối không gửi tạo mới trùng lặp; vui lòng đối soát trạng thái trước khi thử lại."
        )
    elif ui["nhom_loi_ui"] == "mat_ket_noi" and exc.ma_loi != "LEGACY_CATALOG_FALLBACK_FORBIDDEN":
        thong_diep = f"Không thể kết nối tới máy chủ ERPNext ({thong_diep})."

    # Khi cskh_commerce chưa cài hoặc schema chưa sẵn sàng, chuẩn hóa mã lỗi để giao diện khóa thao tác ghi
    ma_loi_chuan = exc.ma_loi
    if ui["nhom_loi_ui"] == "thieu_custom_app":
        ma_loi_chuan = "ERPNEXT_MISSING_CSKH_COMMERCE_APP"
    elif ui["nhom_loi_ui"] == "schema_chua_san_sang" and ma_loi_chuan != "SCHEMA_NOT_READY":
        ma_loi_chuan = "ERPNEXT_SCHEMA_NOT_READY"

    du_lieu_sach = nhat_ky_kiem_toan.lam_sach(dict(exc.du_lieu or {}))
    return {
        "ok": False,
        "ma_loi": ma_loi_chuan,
        "phan_loai": exc.phan_loai.value,
        "nhom_loi_ui": ui["nhom_loi_ui"],
        "tieu_de_loi": ui["tieu_de_loi"],
        "huong_dan": ui["huong_dan"],
        "cho_phep_ghi": bool(ui["cho_phep_ghi"]),
        "thong_diep": thong_diep,
        "http_status": ma_http,
        "tx_committed": exc.tx_committed,
        "tx_rolled_back": exc.tx_rolled_back,
        "ket_qua_chua_xac_dinh": exc.ket_qua_chua_xac_dinh,
        "duoc_phep_retry_key_moi": exc.duoc_phep_retry_key_moi,
        "idempotency_key": exc.idempotency_key,
        "du_lieu": du_lieu_sach if isinstance(du_lieu_sach, dict) else {},
    }


def _nem_loi_http_tu_erp(exc: Exception) -> HTTPException:
    if isinstance(exc, HTTPException):
        return exc
    if isinstance(exc, LoiPhanLoaiERP):
        chi_tiet = _chi_tiet_loi_erp(exc)
        return HTTPException(status_code=int(chi_tiet["http_status"]), detail=chi_tiet)
    if isinstance(exc, (cau_hinh_dong.LoiDocCauHinhCSDL, ValueError, LoiERP)):
        thong_diep = _lam_sach_thong_diep(str(exc))
        return HTTPException(
            status_code=503,
            detail={
                "ok": False,
                "ma_loi": "ERPNEXT_UNAVAILABLE",
                "phan_loai": PhanLoaiLoiERP.LOI_KET_NOI_HOAC_HE_THONG.value,
                "nhom_loi_ui": "mat_ket_noi",
                "tieu_de_loi": "Chưa cấu hình hoặc không thể kết nối tới ERPNext",
                "huong_dan": "Kiểm tra cấu hình kết nối ERPNext trong phần Cài đặt tích hợp.",
                "cho_phep_ghi": False,
                "thong_diep": f"Không thể kết nối tới ERPNext: {thong_diep}",
                "ket_qua_chua_xac_dinh": False,
                "duoc_phep_retry_key_moi": False,
            },
        )
    raise exc


async def _lay_cong_va_nguon_v2() -> tuple[Cong, TapPhuongThucErpNextV2]:
    """Lấy cổng và Adapter v2; chặn cứng nếu cấu hình đang ở chế độ `tep` (`catalog.json`)."""
    try:
        await nha_may.dong_bo_neu_can()
        cong = nha_may.cong()
        nguon = cong._nguon_thuong_mai_v2()
        return cong, nguon
    except Exception as exc:  # noqa: BLE001 — chuẩn hóa qua _nem_loi_http_tu_erp
        raise _nem_loi_http_tu_erp(exc) from exc


# =====================================================================
#  Chuẩn hóa dữ liệu Sản phẩm & Khuyến mãi cho Dashboard
# =====================================================================


def _url_anh_an_toan(image_path: str) -> str:
    duong = (image_path or "").strip()
    if duong.startswith("/files/") and ".." not in duong and "\\" not in duong:
        return f"/api/san-pham-quan-tri/anh-tep?duong_dan={quote(duong, safe='')}"
    return ""


def _dinh_dang_san_pham_dashboard(sp: Mapping[str, Any]) -> dict[str, Any]:
    """Chuẩn hóa bản ghi sản phẩm cho giao diện quản trị (ẩn 6 trường `SP-10` và tách chỉ số kho nội bộ)."""
    disabled = int(bool(sp.get("disabled", 0)))
    is_sales_item = int(bool(sp.get("is_sales_item", 1)))
    ngung_ban = disabled == 1 or is_sales_item == 0
    co_gia = bool(sp.get("co_gia"))
    co_bin = bool(sp.get("co_bin"))
    hold_active = bool(sp.get("hold_active"))

    # Chỉ trả số lượng tồn khả dụng khi SKU đã thực sự có Bin và không bị khóa kiểm kê;
    # khi chưa có Bin trả `None` để UI hiện rõ "Chưa có dữ liệu tồn kho" thay vì số 0 giả.
    raw_avail = sp.get("available_for_sale")
    ton_kha_dung: float | int | None
    if not co_bin or raw_avail is None:
        ton_kha_dung = None
    else:
        fl = float(raw_avail)
        ton_kha_dung = int(fl) if fl.is_integer() else round(fl, 3)

    image_raw = str(sp.get("image") or "").strip()
    return {
        "item_code": str(sp.get("item_code") or ""),
        "item_name": str(sp.get("item_name") or ""),
        "item_group": str(sp.get("item_group") or ""),
        "brand": str(sp.get("brand") or ""),
        "stock_uom": str(sp.get("stock_uom") or ""),
        "description": str(sp.get("description") or ""),
        "image": image_raw if image_raw.startswith("/files/") else "",
        "anh_url": _url_anh_an_toan(image_raw),
        "disabled": disabled,
        "is_sales_item": is_sales_item,
        "is_stock_item": int(bool(sp.get("is_stock_item", 1))),
        "trang_thai_kinh_doanh": "ngung_ban" if ngung_ban else "dang_ban",
        "co_gia": co_gia,
        "gia_ban_vnd": int(sp["gia_ban_vnd"]) if (co_gia and sp.get("gia_ban_vnd") is not None) else None,
        "bang_gia": str(sp.get("bang_gia") or ""),
        "gia_hieu_luc_den": sp.get("gia_hieu_luc_den"),
        "co_bin": co_bin,
        "ton_kha_dung": ton_kha_dung,
        "hold_active": hold_active,
        "trang_thai_thuong_mai": str(sp.get("trang_thai_thuong_mai") or ""),
        "canh_bao_thuong_mai": list(sp.get("canh_bao_thuong_mai") or []),
        "san_sang_ban": bool(sp.get("san_sang_ban")),
        "warehouse": str(sp.get("warehouse") or ""),
        "modified": str(sp.get("modified") or ""),
    }


def _phan_tich_moc_vn(gia_tri: Any) -> datetime | None:
    s = str(gia_tri or "").strip()
    if not s:
        return None
    chuan = s.replace(" ", "T")
    try:
        dt = datetime.fromisoformat(chuan)
    except ValueError:
        try:
            dt = datetime.strptime(s[:19], "%Y-%m-%d %H:%M:%S")
        except ValueError:
            try:
                dt = datetime.strptime(s[:10], "%Y-%m-%d")
            except ValueError:
                return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=MUI_GIO_VN)
    return dt.astimezone(MUI_GIO_VN)


def _policy_tu(chi_tiet: Mapping[str, Any], kq: Mapping[str, Any]) -> Mapping[str, Any]:
    """Bản chính sách đọc lại sau khi ghi; ERP không trả thì lấy bản kèm kết quả ghi."""
    p = chi_tiet.get("policy")
    if isinstance(p, Mapping):
        return p
    p = kq.get("policy")
    return p if isinstance(p, Mapping) else {}


def _lam_giau_trang_thai_khuyen_mai(
    pol: Mapping[str, Any],
    *,
    now_vn: datetime | None = None,
) -> dict[str, Any]:
    """Xác định trạng thái hiệu lực thực tế theo `Asia/Ho_Chi_Minh`, tách bạch bật/tắt, thời hạn và lượt dùng."""
    hien_tai = now_vn or datetime.now(MUI_GIO_VN)
    status = str(pol.get("status") or "active").strip().lower()
    enabled = int(pol.get("enabled") or 0)
    used_count = int(pol.get("used_count") or 0)
    max_total = int(pol.get("max_total_uses") or 0)
    max_cust = int(pol.get("max_per_customer") or 0)

    vf = _phan_tich_moc_vn(pol.get("valid_from"))
    vu = _phan_tich_moc_vn(pol.get("valid_upto"))

    if vu is not None and hien_tai > vu:
        tinh_trang_thoi_gian = "het_han"
    elif vf is not None and hien_tai < vf:
        tinh_trang_thoi_gian = "chua_bat_dau"
    else:
        tinh_trang_thoi_gian = "trong_han"

    da_het_luot = max_total > 0 and used_count >= max_total

    if status == "draft":
        trang_thai_hieu_luc = "nhap"
    elif status in {"paused", "archived"} or enabled == 0:
        trang_thai_hieu_luc = "ngung_ap_dung"
    elif status == "expired" or tinh_trang_thoi_gian == "het_han":
        trang_thai_hieu_luc = "het_han"
    elif da_het_luot:
        trang_thai_hieu_luc = "het_luot"
    elif tinh_trang_thoi_gian == "chua_bat_dau":
        trang_thai_hieu_luc = "chua_bat_dau"
    else:
        trang_thai_hieu_luc = "dang_ap_dung"

    ra = dict(pol)
    ra["trang_thai_quan_tri"] = status
    ra["dang_bat"] = enabled == 1 and status == "active"
    ra["tinh_trang_thoi_gian"] = tinh_trang_thoi_gian
    ra["da_het_luot"] = da_het_luot
    ra["con_lai_luot"] = max(0, max_total - used_count) if max_total > 0 else None
    ra["khong_gioi_han_tong"] = max_total == 0
    ra["khong_gioi_han_khach"] = max_cust == 0
    ra["trang_thai_hieu_luc"] = trang_thai_hieu_luc
    ra["mui_gio"] = "Asia/Ho_Chi_Minh"
    return ra


def _tach_tham_so_da_chon(ds: Sequence[str] | None) -> list[str]:
    if not ds:
        return []
    ket_qua: list[str] = []
    da_co: set[str] = set()
    for muc in ds:
        for phan in (muc or "").split(","):
            s = phan.strip()
            if s and s not in da_co:
                da_co.add(s)
                ket_qua.append(s)
    return ket_qua


# =====================================================================
#  Schema Request (chặn trường lạ extra="forbid", tách rõ SP-10)
# =====================================================================


class TaoSanPhamIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    item_code: str = Field(min_length=1, max_length=140)
    item_name: str = Field(min_length=1, max_length=255)
    item_group: str = Field(min_length=1, max_length=140)
    stock_uom: str = Field(min_length=1, max_length=80)
    brand: str = Field(default="", max_length=140)
    description: str = Field(default="", max_length=5000)
    ngung_ban: bool = False
    gia_ban_vnd: StrictInt | StrictFloat | str | None = None


class CapNhatSanPhamIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    item_name: str = Field(min_length=1, max_length=255)
    item_group: str = Field(min_length=1, max_length=140)
    stock_uom: str = Field(min_length=1, max_length=80)
    brand: str = Field(default="", max_length=140)
    description: str = Field(default="", max_length=5000)
    ngung_ban: bool | None = None
    cap_nhat_gia: bool = False
    gia_ban_vnd: StrictInt | StrictFloat | str | None = None
    expected_modified: str | None = Field(default=None, max_length=80)


class CapNhatGiaBanIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    gia_ban_vnd: StrictInt | StrictFloat | str


class DoiTrangThaiBanIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ngung_ban: bool


class TaoDanhMucIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    item_group_name: str = Field(min_length=1, max_length=140)
    parent_item_group: str = Field(min_length=1, max_length=140)
    is_group: bool = False


class CapNhatDanhMucIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    parent_item_group: str | None = Field(default=None, max_length=140)
    is_group: bool | None = None
    item_group_name: str | None = Field(default=None, max_length=140)


class ChinhSachKhuyenMaiIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    idempotency_key: str = Field(min_length=4, max_length=140)
    policy_code: str | None = Field(default=None, max_length=81)
    title: str = Field(min_length=1, max_length=255)
    policy_type: str = Field(min_length=3, max_length=20)
    voucher_code: str | None = Field(default=None, max_length=41)
    discount_scope: str = Field(min_length=3, max_length=30)
    discount_type: str = Field(min_length=3, max_length=20)
    discount_value: int | float | str
    max_discount_vnd: int | float | str = 0
    min_order_amount_vnd: int | float | str = 0
    min_item_qty: int | float | str = 0
    applicable_items: list[str] = Field(default_factory=list)
    applicable_categories: list[str] = Field(default_factory=list)
    valid_from: str | None = Field(default=None, max_length=40)
    valid_upto: str | None = Field(default=None, max_length=40)
    max_total_uses: int | float | str = 0
    max_per_customer: int | float | str = 0
    priority: int | float | str = 100
    status: str = Field(default="active", max_length=20)
    enabled: bool | int | None = None
    expected_version: int | None = None


class CapNhatKhuyenMaiIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    idempotency_key: str = Field(min_length=4, max_length=140)
    title: str = Field(min_length=1, max_length=255)
    policy_type: str = Field(min_length=3, max_length=20)
    voucher_code: str | None = Field(default=None, max_length=41)
    discount_scope: str = Field(min_length=3, max_length=30)
    discount_type: str = Field(min_length=3, max_length=20)
    discount_value: int | float | str
    max_discount_vnd: int | float | str = 0
    min_order_amount_vnd: int | float | str = 0
    min_item_qty: int | float | str = 0
    applicable_items: list[str] = Field(default_factory=list)
    applicable_categories: list[str] = Field(default_factory=list)
    valid_from: str | None = Field(default=None, max_length=40)
    valid_upto: str | None = Field(default=None, max_length=40)
    max_total_uses: int | float | str = 0
    max_per_customer: int | float | str = 0
    priority: int | float | str | None = None
    status: str | None = Field(default=None, max_length=20)
    enabled: bool | int | None = None
    expected_version: int = Field(ge=1)


class DoiTrangThaiKhuyenMaiIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    idempotency_key: str = Field(min_length=4, max_length=140)
    status: str = Field(min_length=3, max_length=20)
    expected_version: int = Field(ge=1)


class DongBaoGiaThuIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    item_code: str = Field(min_length=1, max_length=140)
    qty: float = Field(gt=0, le=10000)


class KiemThuBaoGiaIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    items: list[DongBaoGiaThuIn] = Field(min_length=1, max_length=30)
    voucher_code: str | None = Field(default=None, max_length=41)
    cskh_contact_id: str | None = Field(default=None, max_length=120)


class DoiSoatIdempotencyIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    idempotency_key: str = Field(min_length=4, max_length=140)


# =====================================================================
#  1. API Quản trị Sản phẩm, Danh mục, Ảnh & Giá bán
# =====================================================================


@router.get("/api/san-pham-quan-tri/bo-chon")
async def bo_chon_san_pham(
    _nguoi: dict = Depends(can_quyen("kho.doc")),
) -> dict[str, Any]:
    """Trả danh sách thật `Item Group`, `Brand` và `UOM` từ ERPNext (0 hardcode trên giao diện)."""
    _, nguon = await _lay_cong_va_nguon_v2()
    try:
        nhom = await nguon.danh_sach_nhom_san_pham()
        cay = await nguon.cay_nhom_san_pham()
        thuong_hieu = await nguon.danh_sach_thuong_hieu(limit=200)
        uoms = await nguon.danh_sach_don_vi_tinh(limit=200)
    except Exception as exc:  # noqa: BLE001
        raise _nem_loi_http_tu_erp(exc) from exc

    return {
        "ok": True,
        "item_groups": nhom,
        "category_tree": cay,
        "brands": thuong_hieu,
        "chua_gan_thuong_hieu_sentinel": CHUA_GAN_THUONG_HIEU,
        "uoms": uoms,
    }


@router.get("/api/san-pham-quan-tri/anh-tep")
async def xem_anh_san_pham_proxy(
    duong_dan: str = Query(..., min_length=8, max_length=500),
    _nguoi: dict = Depends(can_quyen("kho.doc")),
) -> Response:
    """Proxy ảnh `/files/...` qua FastAPI bằng phiên nội bộ, không bao giờ lộ URL nội bộ hay khóa ERPNext."""
    _, nguon = await _lay_cong_va_nguon_v2()
    try:
        noi_dung, mime = await nguon.tai_noi_dung_anh_san_pham(duong_dan)
    except Exception as exc:  # noqa: BLE001
        raise _nem_loi_http_tu_erp(exc) from exc

    return Response(
        content=noi_dung,
        media_type=mime,
        headers={
            "Cache-Control": "private, max-age=300",
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.get("/api/san-pham-quan-tri/danh-muc/cay")
async def xem_cay_danh_muc(
    _nguoi: dict = Depends(can_quyen("kho.doc")),
) -> dict[str, Any]:
    _, nguon = await _lay_cong_va_nguon_v2()
    try:
        phang = await nguon.danh_sach_nhom_san_pham()
        cay = await nguon.cay_nhom_san_pham()
    except Exception as exc:  # noqa: BLE001
        raise _nem_loi_http_tu_erp(exc) from exc
    return {
        "ok": True,
        "item_groups": phang,
        "tree": cay,
        "rename_supported": False,
        "rename_limitation_note": (
            "Tên danh mục là khóa định danh gốc trên ERPNext (Item Group.name); "
            "OPS-01 chặn rename_doc để bảo toàn liên kết SKU và chính sách khuyến mãi."
        ),
    }


@router.post("/api/san-pham-quan-tri/danh-muc", status_code=201)
async def tao_danh_muc_san_pham(
    body: TaoDanhMucIn,
    nguoi: dict = Depends(can_quyen("san_pham.sua")),
) -> dict[str, Any]:
    _, nguon = await _lay_cong_va_nguon_v2()
    try:
        tao = await nguon.tao_nhom_san_pham(
            item_group_name=body.item_group_name,
            parent_item_group=body.parent_item_group,
            is_group=body.is_group,
        )
        phang = await nguon.danh_sach_nhom_san_pham()
        cay = await nguon.cay_nhom_san_pham()
    except Exception as exc:  # noqa: BLE001
        raise _nem_loi_http_tu_erp(exc) from exc

    await db.log_event(
        "san_pham.danh_muc_tao",
        actor=_ten_tac_nhan(nguoi),
        item_group_name=str(tao.get("name") or body.item_group_name),
        parent_item_group=body.parent_item_group,
        is_group=body.is_group,
    )
    return {
        "ok": True,
        "category": tao,
        "item_groups": phang,
        "tree": cay,
    }


@router.put("/api/san-pham-quan-tri/danh-muc/{name:path}")
async def cap_nhat_danh_muc_san_pham(
    name: str,
    body: CapNhatDanhMucIn,
    nguoi: dict = Depends(can_quyen("san_pham.sua")),
) -> dict[str, Any]:
    _, nguon = await _lay_cong_va_nguon_v2()
    payload: dict[str, Any] = {}
    if body.parent_item_group is not None:
        payload["parent_item_group"] = body.parent_item_group
    if body.is_group is not None:
        payload["is_group"] = body.is_group
    if body.item_group_name is not None:
        payload["item_group_name"] = body.item_group_name

    try:
        cap_nhat = await nguon.cap_nhat_nhom_san_pham(name, payload)
        phang = await nguon.danh_sach_nhom_san_pham()
        cay = await nguon.cay_nhom_san_pham()
    except Exception as exc:  # noqa: BLE001
        raise _nem_loi_http_tu_erp(exc) from exc

    await db.log_event(
        "san_pham.danh_muc_sua",
        actor=_ten_tac_nhan(nguoi),
        item_group_name=name,
        parent_item_group=body.parent_item_group,
        is_group=body.is_group,
    )
    return {
        "ok": True,
        "category": cap_nhat,
        "item_groups": phang,
        "tree": cay,
    }


@router.get("/api/san-pham-quan-tri")
async def danh_sach_san_pham_quan_tri(
    q: str = Query(default="", max_length=140),
    danh_muc: list[str] | None = Query(default=None),
    thuong_hieu: list[str] | None = Query(default=None),
    trang_thai_kinh_doanh: list[str] | None = Query(default=None),
    tinh_trang_ton: list[str] | None = Query(default=None),
    tinh_trang_gia: list[str] | None = Query(default=None),
    page: int = Query(default=1, ge=1, le=10000),
    page_size: int = Query(default=20, ge=1, le=100),
    _nguoi: dict = Depends(can_quyen("kho.doc")),
) -> dict[str, Any]:
    _, nguon = await _lay_cong_va_nguon_v2()
    offset = (page - 1) * page_size
    try:
        kq = await nguon.danh_sach_san_pham_phan_trang(
            tu_khoa=q,
            item_groups=_tach_tham_so_da_chon(danh_muc),
            brands=_tach_tham_so_da_chon(thuong_hieu),
            trang_thai_kinh_doanh=_tach_tham_so_da_chon(trang_thai_kinh_doanh),
            tinh_trang_ton=_tach_tham_so_da_chon(tinh_trang_ton),
            tinh_trang_gia=_tach_tham_so_da_chon(tinh_trang_gia),
            limit=page_size,
            offset=offset,
            bao_gom_tu_van_sp10=False,
        )
    except Exception as exc:  # noqa: BLE001
        raise _nem_loi_http_tu_erp(exc) from exc

    tong = int(kq.get("total") or 0)
    tong_trang = max(1, (tong + page_size - 1) // page_size)
    return {
        "ok": True,
        "items": [_dinh_dang_san_pham_dashboard(sp) for sp in (kq.get("items") or [])],
        "total": tong,
        "page": page,
        "page_size": page_size,
        "total_pages": tong_trang,
        "warehouse": kq.get("warehouse"),
        "price_list": kq.get("price_list"),
    }


@router.post("/api/san-pham-quan-tri", status_code=201)
async def tao_san_pham_quan_tri(
    body: TaoSanPhamIn,
    nguoi: dict = Depends(can_quyen("san_pham.sua")),
) -> JSONResponse:
    """Tạo `Item` mới và (tùy chọn) thiết lập `Item Price` nếu nhân viên đồng thời có `gia_ban.sua`."""
    cong, nguon = await _lay_cong_va_nguon_v2()

    co_gui_gia = body.gia_ban_vnd is not None and str(body.gia_ban_vnd).strip() != ""
    muc_gia: int | None = None
    if co_gui_gia:
        if not xac_thuc.duoc_phep(nguoi, "gia_ban.sua"):
            raise HTTPException(
                status_code=403,
                detail={
                    "ok": False,
                    "ma_loi": "THIEU_QUYEN_GIA_BAN",
                    "thong_diep": "Thiếu quyền: gia_ban.sua — bạn được tạo sản phẩm nhưng không có quyền thiết lập giá bán.",
                },
            )
        try:
            muc_gia = kiem_gia_nguyen_vnd(body.gia_ban_vnd, ten_truong="gia_ban_vnd")
        except Exception as exc:  # noqa: BLE001
            raise _nem_loi_http_tu_erp(exc) from exc

    payload_item = {
        "item_code": body.item_code.strip(),
        "item_name": body.item_name.strip(),
        "item_group": body.item_group.strip(),
        "stock_uom": body.stock_uom.strip(),
        "brand": body.brand.strip(),
        "description": body.description.strip(),
        "disabled": 1 if body.ngung_ban else 0,
        "is_sales_item": 1,
        "is_stock_item": 1,
    }

    try:
        da_tao = await nguon.tao_san_pham_v2(payload_item)
    except Exception as exc:  # noqa: BLE001
        raise _nem_loi_http_tu_erp(exc) from exc

    ma_sp = str(da_tao.get("item_code") or da_tao.get("name") or body.item_code.strip())
    ten_nv = _ten_tac_nhan(nguoi)
    await db.log_event(
        "san_pham.tao",
        actor=ten_nv,
        item_code=ma_sp,
        item_name=body.item_name.strip(),
        item_group=body.item_group.strip(),
        ngung_ban=body.ngung_ban,
    )

    if muc_gia is not None:
        try:
            await nguon.luu_gia_ban_nguyen_tu(ma_sp, muc_gia)
            cong.xoa_cache(ma_sp)
            # Bắt buộc đọc lại giá trực tiếp từ ERPNext (0 qua cache cũ)
            gia_song = await nguon.doc_gia_hieu_luc(ma_sp)
            sp_moi = await nguon.chi_tiet_san_pham_v2(ma_sp, bao_gom_tu_van_sp10=False)
        except Exception as exc_gia:  # noqa: BLE001
            cong.xoa_cache(ma_sp)
            chi_tiet_loi = (
                _chi_tiet_loi_erp(exc_gia)
                if isinstance(exc_gia, LoiPhanLoaiERP)
                else {
                    "ok": False,
                    "ma_loi": "PRICE_SAVE_FAILED",
                    "phan_loai": PhanLoaiLoiERP.LOI_KET_NOI_HOAC_HE_THONG.value,
                    "thong_diep": _lam_sach_thong_diep(str(exc_gia)),
                    "ket_qua_chua_xac_dinh": False,
                    "duoc_phep_retry_key_moi": False,
                }
            )
            sp_tam: dict[str, Any] | None = None
            try:
                sp_tam = _dinh_dang_san_pham_dashboard(
                    await nguon.chi_tiet_san_pham_v2(ma_sp, bao_gom_tu_van_sp10=False)
                )
            except Exception:  # noqa: BLE001
                sp_tam = None
            await db.log_event(
                "gia_ban.cap_nhat_loi",
                actor=ten_nv,
                ok=False,
                item_code=ma_sp,
                ma_loi=str(chi_tiet_loi.get("ma_loi") or ""),
                ket_qua_chua_xac_dinh=bool(chi_tiet_loi.get("ket_qua_chua_xac_dinh")),
            )
            return JSONResponse(
                status_code=207,
                content={
                    "ok": False,
                    "partial_success": True,
                    "item_saved": True,
                    "price_saved": False,
                    "item_code": ma_sp,
                    "san_pham": sp_tam,
                    "loi_gia": chi_tiet_loi,
                    "thong_diep": (
                        f"Đã tạo sản phẩm '{ma_sp}' trên ERPNext nhưng bước thiết lập giá bán chưa hoàn tất: "
                        f"{chi_tiet_loi['thong_diep']}"
                    ),
                },
            )

        await db.log_event(
            "gia_ban.cap_nhat",
            actor=ten_nv,
            item_code=ma_sp,
            gia_ban_vnd=gia_song.gia_ban if gia_song is not None else muc_gia,
        )
        return JSONResponse(
            status_code=201,
            content={
                "ok": True,
                "partial_success": False,
                "item_saved": True,
                "price_saved": True,
                "san_pham": _dinh_dang_san_pham_dashboard(sp_moi),
            },
        )

    cong.xoa_cache(ma_sp)
    try:
        sp_moi = await nguon.chi_tiet_san_pham_v2(ma_sp, bao_gom_tu_van_sp10=False)
    except Exception as exc:  # noqa: BLE001
        raise _nem_loi_http_tu_erp(exc) from exc

    return JSONResponse(
        status_code=201,
        content={
            "ok": True,
            "partial_success": False,
            "item_saved": True,
            "price_saved": False,
            "san_pham": _dinh_dang_san_pham_dashboard(sp_moi),
        },
    )


@router.get("/api/san-pham-quan-tri/{item_code}")
async def chi_tiet_san_pham_quan_tri(
    item_code: str,
    _nguoi: dict = Depends(can_quyen("kho.doc")),
) -> dict[str, Any]:
    _, nguon = await _lay_cong_va_nguon_v2()
    try:
        sp = await nguon.chi_tiet_san_pham_v2(item_code, bao_gom_tu_van_sp10=False)
    except Exception as exc:  # noqa: BLE001
        raise _nem_loi_http_tu_erp(exc) from exc
    return {
        "ok": True,
        "san_pham": _dinh_dang_san_pham_dashboard(sp),
    }


@router.put("/api/san-pham-quan-tri/{item_code}")
async def cap_nhat_san_pham_quan_tri(
    item_code: str,
    body: CapNhatSanPhamIn,
    nguoi: dict = Depends(can_quyen("san_pham.sua")),
) -> JSONResponse:
    """Cập nhật thông tin thương mại sản phẩm (bảo toàn 6 trường `SP-10`) và tùy chọn cập nhật giá bán."""
    cong, nguon = await _lay_cong_va_nguon_v2()

    co_doi_gia = body.cap_nhat_gia or (body.gia_ban_vnd is not None and str(body.gia_ban_vnd).strip() != "")
    muc_gia: int | None = None
    if co_doi_gia:
        if not xac_thuc.duoc_phep(nguoi, "gia_ban.sua"):
            raise HTTPException(
                status_code=403,
                detail={
                    "ok": False,
                    "ma_loi": "THIEU_QUYEN_GIA_BAN",
                    "thong_diep": "Thiếu quyền: gia_ban.sua — không được thay đổi giá bán qua API cập nhật sản phẩm.",
                },
            )
        try:
            muc_gia = kiem_gia_nguyen_vnd(body.gia_ban_vnd, ten_truong="gia_ban_vnd")
        except Exception as exc:  # noqa: BLE001
            raise _nem_loi_http_tu_erp(exc) from exc

    # Chỉ gửi đúng các trường thương mại cơ bản; tuyệt đối không chạm vào 6 trường SP-10
    payload_item: dict[str, Any] = {
        "item_name": body.item_name.strip(),
        "item_group": body.item_group.strip(),
        "stock_uom": body.stock_uom.strip(),
        "brand": body.brand.strip(),
        "description": body.description.strip(),
    }

    try:
        await nguon.cap_nhat_san_pham_v2(
            item_code,
            payload_item,
            expected_modified=body.expected_modified,
        )
        if body.ngung_ban is not None:
            await nguon.dat_trang_thai_ban_san_pham(item_code, ngung_ban=body.ngung_ban)
    except Exception as exc:  # noqa: BLE001
        raise _nem_loi_http_tu_erp(exc) from exc

    ten_nv = _ten_tac_nhan(nguoi)
    await db.log_event(
        "san_pham.cap_nhat",
        actor=ten_nv,
        item_code=item_code,
        item_group=body.item_group.strip(),
        ngung_ban=body.ngung_ban,
    )

    if muc_gia is not None:
        try:
            await nguon.luu_gia_ban_nguyen_tu(item_code, muc_gia)
            cong.xoa_cache(item_code)
            gia_song = await nguon.doc_gia_hieu_luc(item_code)
            sp_moi = await nguon.chi_tiet_san_pham_v2(item_code, bao_gom_tu_van_sp10=False)
        except Exception as exc_gia:  # noqa: BLE001
            cong.xoa_cache(item_code)
            chi_tiet_loi = (
                _chi_tiet_loi_erp(exc_gia)
                if isinstance(exc_gia, LoiPhanLoaiERP)
                else {
                    "ok": False,
                    "ma_loi": "PRICE_SAVE_FAILED",
                    "phan_loai": PhanLoaiLoiERP.LOI_KET_NOI_HOAC_HE_THONG.value,
                    "thong_diep": _lam_sach_thong_diep(str(exc_gia)),
                    "ket_qua_chua_xac_dinh": False,
                    "duoc_phep_retry_key_moi": False,
                }
            )
            sp_tam: dict[str, Any] | None = None
            try:
                sp_tam = _dinh_dang_san_pham_dashboard(
                    await nguon.chi_tiet_san_pham_v2(item_code, bao_gom_tu_van_sp10=False)
                )
            except Exception:  # noqa: BLE001
                sp_tam = None
            await db.log_event(
                "gia_ban.cap_nhat_loi",
                actor=ten_nv,
                ok=False,
                item_code=item_code,
                ma_loi=str(chi_tiet_loi.get("ma_loi") or ""),
                ket_qua_chua_xac_dinh=bool(chi_tiet_loi.get("ket_qua_chua_xac_dinh")),
            )
            return JSONResponse(
                status_code=207,
                content={
                    "ok": False,
                    "partial_success": True,
                    "item_saved": True,
                    "price_saved": False,
                    "item_code": item_code,
                    "san_pham": sp_tam,
                    "loi_gia": chi_tiet_loi,
                    "thong_diep": (
                        f"Đã lưu thông tin sản phẩm '{item_code}' nhưng bước cập nhật giá bán chưa thành công: "
                        f"{chi_tiet_loi['thong_diep']}"
                    ),
                },
            )

        await db.log_event(
            "gia_ban.cap_nhat",
            actor=ten_nv,
            item_code=item_code,
            gia_ban_vnd=gia_song.gia_ban if gia_song is not None else muc_gia,
        )
        return JSONResponse(
            status_code=200,
            content={
                "ok": True,
                "partial_success": False,
                "item_saved": True,
                "price_saved": True,
                "san_pham": _dinh_dang_san_pham_dashboard(sp_moi),
            },
        )

    cong.xoa_cache(item_code)
    try:
        sp_moi = await nguon.chi_tiet_san_pham_v2(item_code, bao_gom_tu_van_sp10=False)
    except Exception as exc:  # noqa: BLE001
        raise _nem_loi_http_tu_erp(exc) from exc

    return JSONResponse(
        status_code=200,
        content={
            "ok": True,
            "partial_success": False,
            "item_saved": True,
            "price_saved": False,
            "san_pham": _dinh_dang_san_pham_dashboard(sp_moi),
        },
    )


@router.put("/api/san-pham-quan-tri/{item_code}/gia")
async def cap_nhat_rieng_gia_ban(
    item_code: str,
    body: CapNhatGiaBanIn,
    nguoi: dict = Depends(can_quyen("gia_ban.sua")),
) -> dict[str, Any]:
    """Thiết lập hoặc cập nhật riêng giá bán nguyên VND qua `set_item_price_atomic`, sau đó đọc lại trực tiếp."""
    cong, nguon = await _lay_cong_va_nguon_v2()
    try:
        muc_gia = kiem_gia_nguyen_vnd(body.gia_ban_vnd, ten_truong="gia_ban_vnd")
        ket_qua_rpc = await nguon.luu_gia_ban_nguyen_tu(item_code, muc_gia)
        cong.xoa_cache(item_code)
        # Bắt buộc đọc lại từ ERPNext (0 dùng cache cũ)
        gia_song = await nguon.doc_gia_hieu_luc(item_code)
        sp_moi = await nguon.chi_tiet_san_pham_v2(item_code, bao_gom_tu_van_sp10=False)
    except Exception as exc:  # noqa: BLE001
        raise _nem_loi_http_tu_erp(exc) from exc

    gia_xac_nhan = gia_song.gia_ban if gia_song is not None else None
    await db.log_event(
        "gia_ban.cap_nhat",
        actor=_ten_tac_nhan(nguoi),
        item_code=item_code,
        gia_ban_vnd=gia_xac_nhan,
        action=str(ket_qua_rpc.get("action") or "updated"),
    )
    return {
        "ok": True,
        "action": ket_qua_rpc.get("action"),
        "gia_ban_vnd": gia_xac_nhan,
        "san_pham": _dinh_dang_san_pham_dashboard(sp_moi),
    }


@router.post("/api/san-pham-quan-tri/{item_code}/trang-thai-ban")
async def doi_trang_thai_ban_san_pham(
    item_code: str,
    body: DoiTrangThaiBanIn,
    nguoi: dict = Depends(can_quyen("san_pham.sua")),
) -> dict[str, Any]:
    """Ngừng bán hoặc mở bán lại sản phẩm qua RPC `set_item_status_atomic` (độc lập với RAG/embedding)."""
    cong, nguon = await _lay_cong_va_nguon_v2()
    try:
        kq_rpc = await nguon.dat_trang_thai_ban_san_pham(item_code, ngung_ban=body.ngung_ban)
        cong.xoa_cache(item_code)
        sp_moi = await nguon.chi_tiet_san_pham_v2(item_code, bao_gom_tu_van_sp10=False)
    except Exception as exc:  # noqa: BLE001
        raise _nem_loi_http_tu_erp(exc) from exc

    await db.log_event(
        "san_pham.doi_trang_thai",
        actor=_ten_tac_nhan(nguoi),
        item_code=item_code,
        ngung_ban=body.ngung_ban,
    )
    return {
        "ok": True,
        "rpc_result": kq_rpc,
        "san_pham": _dinh_dang_san_pham_dashboard(sp_moi),
    }


@router.post("/api/san-pham-quan-tri/{item_code}/anh")
async def tai_anh_san_pham_quan_tri(
    item_code: str,
    file: UploadFile = File(...),
    nguoi: dict = Depends(can_quyen("san_pham.sua")),
) -> dict[str, Any]:
    """Tải ảnh sản phẩm hợp lệ (`.jpg/.jpeg/.png/.webp`, chữ ký nhị phân chuẩn, `<= 5MB`) lên ERPNext."""
    cong, nguon = await _lay_cong_va_nguon_v2()
    ten_tep = (file.filename or "").strip()
    noi_dung = await file.read(DUNG_LUONG_ANH_TOI_DA_BYTES + 1)
    try:
        kq_anh = await nguon.tai_anh_san_pham(
            item_code,
            ten_tep=ten_tep,
            noi_dung=noi_dung,
            la_rieng_tu=False,
            gan_anh_dai_dien=True,
        )
        cong.xoa_cache(item_code)
        sp_moi = await nguon.chi_tiet_san_pham_v2(item_code, bao_gom_tu_van_sp10=False)
    except Exception as exc:  # noqa: BLE001
        raise _nem_loi_http_tu_erp(exc) from exc

    await db.log_event(
        "san_pham.tai_anh",
        actor=_ten_tac_nhan(nguoi),
        item_code=item_code,
        file_name=str(kq_anh.get("file_name") or ten_tep),
    )
    return {
        "ok": True,
        "upload": {
            "item_code": item_code,
            "file_name": kq_anh.get("file_name"),
            "anh_url": _url_anh_an_toan(str(kq_anh.get("file_url") or "")),
        },
        "san_pham": _dinh_dang_san_pham_dashboard(sp_moi),
    }


# =====================================================================
#  2. API Quản trị Khuyến mãi & Mã giảm giá (KM-01..04)
# =====================================================================


@router.get("/api/khuyen-mai-quan-tri/bo-chon")
async def bo_chon_khuyen_mai(
    q: str = Query(default="", max_length=120),
    _nguoi: dict = Depends(can_quyen("khuyen_mai.doc")),
) -> dict[str, Any]:
    """Cung cấp danh sách SKU thật và `Item Group` thật cho bộ chọn đối tượng áp dụng KM-03."""
    _, nguon = await _lay_cong_va_nguon_v2()
    try:
        nhom = await nguon.danh_sach_nhom_san_pham()
        loc_item: list[list[Any]] = []
        or_loc: list[list[Any]] = []
        if q.strip():
            mau = f"%{q.strip()}%"
            or_loc = [["item_code", "like", mau], ["item_name", "like", mau]]
        tham_so: dict[str, Any] = {
            "filters": "[]" if not loc_item else str(loc_item),
            "fields": '["item_code","item_name","item_group","disabled","is_sales_item"]',
            "order_by": "item_code asc",
            "limit_page_length": "200",
        }
        if or_loc:
            import json as _json

            tham_so["or_filters"] = _json.dumps(or_loc)
        goi_sp = await nguon._request_v2(
            "GET",
            "/api/resource/Item",
            ngu_canh="đọc danh sách SKU cho cấu hình khuyến mãi",
            la_thao_tac_ghi=False,
            params=tham_so,
        )
    except Exception as exc:  # noqa: BLE001
        raise _nem_loi_http_tu_erp(exc) from exc

    ds_sp = [
        {
            "item_code": str(r.get("item_code") or ""),
            "item_name": str(r.get("item_name") or ""),
            "item_group": str(r.get("item_group") or ""),
            "disabled": int(bool(r.get("disabled", 0))),
        }
        for r in (goi_sp.get("data") or [])
        if isinstance(r, Mapping) and r.get("item_code")
    ]
    return {
        "ok": True,
        "items": ds_sp,
        "item_groups": nhom,
    }


@router.post("/api/khuyen-mai-quan-tri/kiem-thu-bao-gia")
async def kiem_thu_bao_gia_khuyen_mai(
    body: KiemThuBaoGiaIn,
    _nguoi: dict = Depends(can_quyen("khuyen_mai.doc")),
) -> dict[str, Any]:
    """Kiểm chứng mức giảm thực tế qua RPC `quote_order` của `cskh_commerce` (0 tự dựng pricing engine)."""
    _, nguon = await _lay_cong_va_nguon_v2()
    payload: dict[str, Any] = {
        "items": [{"item_code": d.item_code.strip(), "qty": d.qty} for d in body.items],
        "cskh_contact_id": (
            body.cskh_contact_id.strip()
            if (body.cskh_contact_id and body.cskh_contact_id.strip())
            else "PREVIEW-ADMIN-CHECK"
        ),
    }
    if body.voucher_code and body.voucher_code.strip():
        payload["voucher_code"] = body.voucher_code.strip().upper()

    try:
        kq = await nguon.quote_order(payload)
    except Exception as exc:  # noqa: BLE001
        raise _nem_loi_http_tu_erp(exc) from exc
    return {"ok": True, "quote_result": kq}


@router.post("/api/khuyen-mai-quan-tri/doi-soat-idempotency")
async def doi_soat_idempotency_khuyen_mai(
    body: DoiSoatIdempotencyIn,
    _nguoi: dict = Depends(can_quyen("khuyen_mai.sua")),
) -> dict[str, Any]:
    """Đối soát trạng thái `idempotency_key` sau lỗi timeout chưa xác định trước khi gửi lại cùng key."""
    _, nguon = await _lay_cong_va_nguon_v2()
    try:
        kq = await nguon.lookup_idempotency(body.idempotency_key)
    except Exception as exc:  # noqa: BLE001
        raise _nem_loi_http_tu_erp(exc) from exc
    return {"ok": True, "reconciliation": kq}


@router.get("/api/khuyen-mai-quan-tri")
async def danh_sach_khuyen_mai_quan_tri(
    q: str = Query(default="", max_length=140),
    trang_thai_hieu_luc: list[str] | None = Query(default=None),
    policy_type: list[str] | None = Query(default=None),
    discount_type: list[str] | None = Query(default=None),
    page: int = Query(default=1, ge=1, le=10000),
    page_size: int = Query(default=20, ge=1, le=100),
    _nguoi: dict = Depends(can_quyen("khuyen_mai.doc")),
) -> dict[str, Any]:
    _, nguon = await _lay_cong_va_nguon_v2()
    tap_tt = [s.lower() for s in _tach_tham_so_da_chon(trang_thai_hieu_luc)]
    tap_loai_cs = [s.lower() for s in _tach_tham_so_da_chon(policy_type)]
    tap_loai_giam = [s.lower() for s in _tach_tham_so_da_chon(discount_type)]

    hop_le_tt = {"dang_ap_dung", "chua_bat_dau", "het_han", "het_luot", "ngung_ap_dung", "nhap"}
    for s in tap_tt:
        if s not in hop_le_tt:
            raise HTTPException(422, {"ma_loi": "INVALID_PROMO_STATUS_FILTER", "thong_diep": f"Trạng thái lọc không hợp lệ: {s}"})
    for s in tap_loai_cs:
        if s not in {"auto", "voucher"}:
            raise HTTPException(422, {"ma_loi": "INVALID_POLICY_TYPE_FILTER", "thong_diep": f"Hình thức lọc không hợp lệ: {s}"})
    for s in tap_loai_giam:
        if s not in {"percent", "fixed"}:
            raise HTTPException(422, {"ma_loi": "INVALID_DISCOUNT_TYPE_FILTER", "thong_diep": f"Loại giảm giá lọc không hợp lệ: {s}"})

    try:
        kq = await nguon.list_promotion_policies({"limit": 500})
    except Exception as exc:  # noqa: BLE001
        raise _nem_loi_http_tu_erp(exc) from exc

    now_vn = datetime.now(MUI_GIO_VN)
    tu_khoa = q.strip().lower()
    khop: list[dict[str, Any]] = []
    for raw in kq.get("policies") or []:
        if not isinstance(raw, Mapping):
            continue
        pol = _lam_giau_trang_thai_khuyen_mai(raw, now_vn=now_vn)
        if tu_khoa:
            chuoi_tim = " ".join(
                [
                    str(pol.get("policy_code") or ""),
                    str(pol.get("title") or ""),
                    str(pol.get("voucher_code") or ""),
                ]
            ).lower()
            if tu_khoa not in chuoi_tim:
                continue
        if tap_tt and pol["trang_thai_hieu_luc"] not in tap_tt:
            continue
        if tap_loai_cs and str(pol.get("policy_type") or "").lower() not in tap_loai_cs:
            continue
        if tap_loai_giam and str(pol.get("discount_type") or "").lower() not in tap_loai_giam:
            continue
        khop.append(pol)

    tong = len(khop)
    offset = (page - 1) * page_size
    trang = khop[offset : offset + page_size]
    tong_trang = max(1, (tong + page_size - 1) // page_size)
    return {
        "ok": True,
        "policies": trang,
        "total": tong,
        "page": page,
        "page_size": page_size,
        "total_pages": tong_trang,
        "mui_gio": "Asia/Ho_Chi_Minh",
    }


@router.get("/api/khuyen-mai-quan-tri/{policy_code}")
async def chi_tiet_khuyen_mai_quan_tri(
    policy_code: str,
    _nguoi: dict = Depends(can_quyen("khuyen_mai.doc")),
) -> dict[str, Any]:
    _, nguon = await _lay_cong_va_nguon_v2()
    try:
        kq = await nguon.get_promotion_policy(policy_code)
    except Exception as exc:  # noqa: BLE001
        raise _nem_loi_http_tu_erp(exc) from exc
    pol = kq.get("policy")
    if not isinstance(pol, Mapping):
        raise HTTPException(404, {"ma_loi": "POLICY_NOT_FOUND", "thong_diep": f"Không tìm thấy khuyến mãi '{policy_code}'."})
    return {
        "ok": True,
        "policy": _lam_giau_trang_thai_khuyen_mai(pol),
    }


def _sinh_ma_chuong_trinh_tu_dong(policy_type: str, idempotency_key: str) -> str:
    """Sinh `policy_code` tất định từ `(policy_type, idempotency_key)` khi người dùng không nhập tay.

    VÌ SAO PHẢI TẤT ĐỊNH THEO `idempotency_key` (KHÔNG DÙNG ĐỒNG HỒ HAY RANDOM)
    --------------------------------------------------------------------------
    Nếu request đầu bị timeout (`504`) rồi client phát lại với ĐÚNG `idempotency_key` cũ
    (kể cả qua mốc nửa đêm), hàm vẫn trả ra ĐÚNG CÙNG `policy_code` và `client_request_hash`,
    nên `acquire_idempotency_slot` của `cskh_commerce` trả `idempotent_replay=True` an toàn,
    tuyệt đối không tạo hai chương trình trùng lặp.
    """
    loai = policy_type.strip().lower()
    tien_to = "KMVC" if loai == "voucher" else "KMAU"
    bam = hashlib.sha256(
        f"cskh_policy_code_v1:{loai}:{idempotency_key.strip()}".encode("utf-8")
    ).hexdigest()[:12].upper()
    return f"{tien_to}-{bam[:6]}-{bam[6:12]}"


def _chuan_hoa_payload_khuyen_mai(
    body: ChinhSachKhuyenMaiIn | CapNhatKhuyenMaiIn,
    *,
    policy_code: str,
    actor: str,
    la_tao_moi: bool,
) -> dict[str, Any]:
    loai_cs = body.policy_type.strip().lower()
    pham_vi = body.discount_scope.strip().lower()
    loai_giam = body.discount_type.strip().lower()

    voucher_code = (body.voucher_code or "").strip().upper() or None
    if loai_cs == "auto":
        voucher_code = None

    max_giam = body.max_discount_vnd if loai_giam == "percent" else 0
    ds_sp = [s.strip() for s in body.applicable_items if (s or "").strip()] if pham_vi == "item" else []
    ds_nhom = [s.strip() for s in body.applicable_categories if (s or "").strip()] if pham_vi == "category" else []

    payload: dict[str, Any] = {
        "idempotency_key": body.idempotency_key.strip(),
        "policy_code": policy_code.strip(),
        "title": body.title.strip(),
        "policy_type": loai_cs,
        "voucher_code": voucher_code,
        "discount_scope": pham_vi,
        "discount_type": loai_giam,
        "discount_value": body.discount_value,
        "max_discount_vnd": max_giam,
        "min_order_amount_vnd": body.min_order_amount_vnd,
        "min_item_qty": body.min_item_qty,
        "applicable_items": ds_sp,
        "applicable_categories": ds_nhom,
        "valid_from": (body.valid_from or "").strip() or None,
        "valid_upto": (body.valid_upto or "").strip() or None,
        "max_total_uses": body.max_total_uses,
        "max_per_customer": body.max_per_customer,
        "cskh_actor": actor,
    }

    # Bảo toàn priority và status/enabled hiện có khi chỉnh sửa (Mục 4.3):
    # - Khi tạo mới: mặc định priority=100, status="active", enabled=1 nếu không truyền.
    # - Khi cập nhật: chỉ đính kèm priority/status/enabled khi người dùng chủ động gửi lên,
    #   nhờ đó chương trình đang Tạm dừng / Bản nháp hoặc có priority riêng không bị reset.
    if la_tao_moi:
        trang_thai = (body.status or "active").strip().lower()
        enabled_val = (
            (1 if bool(body.enabled) else 0)
            if body.enabled is not None
            else (1 if trang_thai == "active" else 0)
        )
        if trang_thai != "active":
            enabled_val = 0
        payload["priority"] = body.priority if body.priority is not None else 100
        payload["status"] = trang_thai
        payload["enabled"] = enabled_val
    else:
        if body.priority is not None:
            payload["priority"] = body.priority
        if body.status is not None and body.status.strip():
            trang_thai_sua = body.status.strip().lower()
            payload["status"] = trang_thai_sua
            if body.enabled is not None:
                payload["enabled"] = 1 if (trang_thai_sua == "active" and bool(body.enabled)) else 0
            elif trang_thai_sua != "active":
                payload["enabled"] = 0
            else:
                payload["enabled"] = 1
        elif body.enabled is not None:
            payload["enabled"] = 1 if bool(body.enabled) else 0

    if body.expected_version is not None:
        payload["expected_version"] = body.expected_version
    return payload


@router.post("/api/khuyen-mai-quan-tri", status_code=201)
async def tao_khuyen_mai_quan_tri(
    body: ChinhSachKhuyenMaiIn,
    response: Response,
    nguoi: dict = Depends(can_quyen("khuyen_mai.sua")),
) -> dict[str, Any]:
    _, nguon = await _lay_cong_va_nguon_v2()
    ten_nv = _ten_tac_nhan(nguoi)
    ma_nhap = (body.policy_code or "").strip()
    if ma_nhap and len(ma_nhap) < 3:
        raise HTTPException(
            status_code=422,
            detail={
                "ok": False,
                "ma_loi": "INVALID_POLICY_CODE",
                "nhom_loi_ui": "du_lieu_khong_hop_le",
                "tieu_de_loi": "Mã chương trình không hợp lệ",
                "thong_diep": "Mã chương trình tối thiểu 3 ký tự (A-Z, 0-9, -, _).",
            },
        )
    ma_cs = ma_nhap or _sinh_ma_chuong_trinh_tu_dong(body.policy_type, body.idempotency_key)
    payload = _chuan_hoa_payload_khuyen_mai(
        body,
        policy_code=ma_cs,
        actor=ten_nv,
        la_tao_moi=True,
    )

    try:
        kq = await nguon.create_promotion_policy(payload)
        chi_tiet = await nguon.get_promotion_policy(ma_cs)
    except Exception as exc:  # noqa: BLE001
        raise _nem_loi_http_tu_erp(exc) from exc

    if kq.get("idempotent_replay"):
        response.status_code = 200

    pol: Mapping[str, Any] = _policy_tu(chi_tiet, kq)
    await db.log_event(
        "khuyen_mai.tao",
        actor=ten_nv,
        policy_code=ma_cs,
        policy_type=payload["policy_type"],
        voucher_code=payload.get("voucher_code") or "",
        idempotent_replay=bool(kq.get("idempotent_replay")),
    )
    return {
        "ok": True,
        "idempotent_replay": bool(kq.get("idempotent_replay")),
        "policy": _lam_giau_trang_thai_khuyen_mai(pol),
    }


@router.put("/api/khuyen-mai-quan-tri/{policy_code}")
async def cap_nhat_khuyen_mai_quan_tri(
    policy_code: str,
    body: CapNhatKhuyenMaiIn,
    nguoi: dict = Depends(can_quyen("khuyen_mai.sua")),
) -> dict[str, Any]:
    _, nguon = await _lay_cong_va_nguon_v2()
    ten_nv = _ten_tac_nhan(nguoi)
    payload = _chuan_hoa_payload_khuyen_mai(
        body,
        policy_code=policy_code,
        actor=ten_nv,
        la_tao_moi=False,
    )

    try:
        kq = await nguon.update_promotion_policy(payload)
        chi_tiet = await nguon.get_promotion_policy(policy_code.strip())
    except Exception as exc:  # noqa: BLE001
        raise _nem_loi_http_tu_erp(exc) from exc

    pol: Mapping[str, Any] = _policy_tu(chi_tiet, kq)
    await db.log_event(
        "khuyen_mai.cap_nhat",
        actor=ten_nv,
        policy_code=policy_code.strip(),
        version=int(pol.get("version") or body.expected_version),
        idempotent_replay=bool(kq.get("idempotent_replay")),
    )
    return {
        "ok": True,
        "idempotent_replay": bool(kq.get("idempotent_replay")),
        "policy": _lam_giau_trang_thai_khuyen_mai(pol),
    }


@router.post("/api/khuyen-mai-quan-tri/{policy_code}/trang-thai")
async def doi_trang_thai_khuyen_mai_quan_tri(
    policy_code: str,
    body: DoiTrangThaiKhuyenMaiIn,
    nguoi: dict = Depends(can_quyen("khuyen_mai.sua")),
) -> dict[str, Any]:
    _, nguon = await _lay_cong_va_nguon_v2()
    ten_nv = _ten_tac_nhan(nguoi)
    trang_thai = body.status.strip().lower()
    if trang_thai not in {"active", "paused", "draft", "archived"}:
        raise HTTPException(
            status_code=422,
            detail={
                "ok": False,
                "ma_loi": "INVALID_POLICY_STATUS",
                "thong_diep": f"Trạng thái '{trang_thai}' không hợp lệ.",
            },
        )
    payload = {
        "idempotency_key": body.idempotency_key.strip(),
        "policy_code": policy_code.strip(),
        "status": trang_thai,
        "expected_version": body.expected_version,
        "cskh_actor": ten_nv,
    }
    try:
        kq = await nguon.set_promotion_policy_status(payload)
        chi_tiet = await nguon.get_promotion_policy(policy_code.strip())
    except Exception as exc:  # noqa: BLE001
        raise _nem_loi_http_tu_erp(exc) from exc

    pol: Mapping[str, Any] = _policy_tu(chi_tiet, kq)
    await db.log_event(
        "khuyen_mai.doi_trang_thai",
        actor=ten_nv,
        policy_code=policy_code.strip(),
        status=trang_thai,
        version=int(pol.get("version") or body.expected_version),
    )
    return {
        "ok": True,
        "idempotent_replay": bool(kq.get("idempotent_replay")),
        "policy": _lam_giau_trang_thai_khuyen_mai(pol),
    }
