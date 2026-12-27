"""
Chuẩn hóa phân loại lỗi, kết quả giao dịch và băm canonical payload cho ERPNext Adapter v2 (WP-PE-06).

VÌ SAO PHẢI TÁCH LỚP LỖI NÀY KHỎI `LoiERP` / `TuChoiERP` CŨ
------------------------------------------------------------
Ở luồng đẩy đơn một chiều trước đây, chỉ cần biết "thử lại được" (`LoiERP`) hay
"từ chối vĩnh viễn" (`TuChoiERP`). Sang kiến trúc B1-Lean với `cskh_commerce`:

1. Cùng mã HTTP `409` có HAI bản chất giao dịch trái ngược nhau trên MariaDB:
   - `409` do xung đột giá/revision/idempotency: `tx_committed = False`,
     `tx_rolled_back = True` — ERPNext chưa ghi gì cả.
   - `409 STOCKTAKE_BELOW_RESERVED_HOLD_APPLIED`: `tx_committed = True`,
     `hold_active = True` — ERPNext ĐÃ COMMIT bền vững sự kiện chênh lệch và bật
     khóa bán `Stock Hold` trước khi trả `409` (`TI-F06` / `OPEN-04`). Nếu gộp vào
     `TuChoiERP` thường, tầng trên tưởng ERPNext đã rollback và bỏ sót cảnh báo.

2. Timeout hoặc lỗi mạng trên thao tác GHI (`CHUA_XAC_DINH_TIMEOUT`):
   - Tuyệt đối không coi là giao dịch chắc chắn thất bại.
   - Tuyệt đối không tự động retry bằng `idempotency_key` mới (sẽ vượt khóa
     `tabCSKH Idempotency Key` và tạo chứng từ trùng).
   - `NOT_FOUND` từ `lookup_idempotency` chỉ có nghĩa là chưa thấy bản ghi
     `COMMITTED`, KHÔNG chứng minh giao dịch đang bay đã rollback.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import re
from collections.abc import Mapping, Sequence
from enum import StrEnum
from typing import Any

import httpx

from agent.erp.hop_dong import LoiERP, TuChoiERP


class PhanLoaiLoiERP(StrEnum):
    """12 nhóm lỗi chuẩn hóa từ ERPNext Native REST và `cskh_commerce` RPC."""

    DU_LIEU_KHONG_HOP_LE = "du_lieu_khong_hop_le"
    KHONG_CO_QUYEN = "khong_co_quyen"
    KHONG_TIM_THAY = "khong_tim_thay"
    KHONG_DU_TON_KHO = "khong_du_ton_kho"
    SKU_KHOA_HOAC_NGUNG_BAN = "sku_khoa_hoac_ngung_ban"
    GIA_HOAC_KM_THAY_DOI = "gia_hoac_km_thay_doi"
    VOUCHER_KHONG_HOP_LE = "voucher_khong_hop_le"
    REVISION_HOAC_TRANG_THAI_XUNG_DOT = "revision_hoac_trang_thai_xung_dot"
    IDEMPOTENCY_XUNG_DOT = "idempotency_xung_dot"
    STOCK_HOLD_DA_COMMIT = "stock_hold_da_commit"
    CHUA_XAC_DINH_TIMEOUT = "chua_xac_dinh_timeout"
    LOI_KET_NOI_HOAC_HE_THONG = "loi_ket_noi_hoac_he_thong"


# Ánh xạ trực tiếp error_code của cskh_commerce / Frappe sang nhóm lỗi chuẩn
_ANH_XA_MA_LOI_CU_THE: dict[str, PhanLoaiLoiERP] = {
    # Không có quyền / chặn đường vòng OPS-01
    "RPC_ACCESS_DENIED": PhanLoaiLoiERP.KHONG_CO_QUYEN,
    "DIRECT_WRITE_BLOCKED": PhanLoaiLoiERP.KHONG_CO_QUYEN,
    "MASTER_DESTRUCTIVE_WRITE_BLOCKED": PhanLoaiLoiERP.KHONG_CO_QUYEN,
    "OPENING_STOCK_VIA_REST_BLOCKED": PhanLoaiLoiERP.KHONG_CO_QUYEN,
    "OPS01_BULK_OR_IMPORT_BLOCKED": PhanLoaiLoiERP.KHONG_CO_QUYEN,
    "OPS01_BULK_UPDATE_BLOCKED": PhanLoaiLoiERP.KHONG_CO_QUYEN,
    "OPS01_DATA_IMPORT_BLOCKED": PhanLoaiLoiERP.KHONG_CO_QUYEN,
    "OPS01_BULK_DELETE_BLOCKED": PhanLoaiLoiERP.KHONG_CO_QUYEN,
    "OPS01_RENAME_BLOCKED": PhanLoaiLoiERP.KHONG_CO_QUYEN,
    "WHITELISTED_DIRECT_WRITE_BLOCKED": PhanLoaiLoiERP.KHONG_CO_QUYEN,
    "BREAK_GLASS_ADMIN_ONLY": PhanLoaiLoiERP.KHONG_CO_QUYEN,
    "ADMINISTRATOR_INTEGRATION_FORBIDDEN": PhanLoaiLoiERP.KHONG_CO_QUYEN,
    # Không tìm thấy
    "ITEM_NOT_FOUND": PhanLoaiLoiERP.KHONG_TIM_THAY,
    "WAREHOUSE_NOT_FOUND": PhanLoaiLoiERP.KHONG_TIM_THAY,
    "COMPANY_NOT_FOUND": PhanLoaiLoiERP.KHONG_TIM_THAY,
    "PRICE_LIST_NOT_FOUND": PhanLoaiLoiERP.KHONG_TIM_THAY,
    "POLICY_NOT_FOUND": PhanLoaiLoiERP.KHONG_TIM_THAY,
    "ORDER_NOT_FOUND": PhanLoaiLoiERP.KHONG_TIM_THAY,
    "SALES_ORDER_NOT_FOUND": PhanLoaiLoiERP.KHONG_TIM_THAY,
    "DELIVERY_NOTE_NOT_FOUND": PhanLoaiLoiERP.KHONG_TIM_THAY,
    "STOCK_HOLD_NOT_FOUND": PhanLoaiLoiERP.KHONG_TIM_THAY,
    # Không đủ tồn kho
    "INSUFFICIENT_STOCK": PhanLoaiLoiERP.KHONG_DU_TON_KHO,
    "INSUFFICIENT_UNRESERVED_STOCK": PhanLoaiLoiERP.KHONG_DU_TON_KHO,
    # SKU đang Stock Hold / ngừng bán / kho hỏng không bán được
    "SKU_ON_STOCK_DISCREPANCY_HOLD": PhanLoaiLoiERP.SKU_KHOA_HOAC_NGUNG_BAN,
    "ITEM_NOT_SELLABLE": PhanLoaiLoiERP.SKU_KHOA_HOAC_NGUNG_BAN,
    "ITEM_DISABLED": PhanLoaiLoiERP.SKU_KHOA_HOAC_NGUNG_BAN,
    "DAMAGED_WAREHOUSE_NOT_SELLABLE": PhanLoaiLoiERP.SKU_KHOA_HOAC_NGUNG_BAN,
    # Giá hoặc khuyến mãi đã đổi so với báo giá
    "PRICE_OR_PROMO_CHANGED": PhanLoaiLoiERP.GIA_HOAC_KM_THAY_DOI,
    # Voucher / chính sách khuyến mãi không hợp lệ hoặc hết lượt
    "VOUCHER_NOT_FOUND": PhanLoaiLoiERP.VOUCHER_KHONG_HOP_LE,
    "VOUCHER_TOTAL_LIMIT_REACHED": PhanLoaiLoiERP.VOUCHER_KHONG_HOP_LE,
    "VOUCHER_CUSTOMER_LIMIT_REACHED": PhanLoaiLoiERP.VOUCHER_KHONG_HOP_LE,
    "PROMO_MIN_ORDER_NOT_MET": PhanLoaiLoiERP.VOUCHER_KHONG_HOP_LE,
    "PROMO_MIN_QTY_NOT_MET": PhanLoaiLoiERP.VOUCHER_KHONG_HOP_LE,
    "PROMO_NO_ELIGIBLE_ITEMS": PhanLoaiLoiERP.VOUCHER_KHONG_HOP_LE,
    "POLICY_DISABLED": PhanLoaiLoiERP.VOUCHER_KHONG_HOP_LE,
    "POLICY_DRAFT": PhanLoaiLoiERP.VOUCHER_KHONG_HOP_LE,
    "POLICY_ARCHIVED": PhanLoaiLoiERP.VOUCHER_KHONG_HOP_LE,
    "POLICY_EXPIRED": PhanLoaiLoiERP.VOUCHER_KHONG_HOP_LE,
    "POLICY_NOT_STARTED": PhanLoaiLoiERP.VOUCHER_KHONG_HOP_LE,
    "COUPON_COUNTER_DRIFT_DETECTED": PhanLoaiLoiERP.VOUCHER_KHONG_HOP_LE,
    # Xung đột revision / vòng đời đơn / bản ghi đồng thời
    "STALE_ORDER_REVISION": PhanLoaiLoiERP.REVISION_HOAC_TRANG_THAI_XUNG_DOT,
    "CONCURRENT_MODIFICATION_CONFLICT": PhanLoaiLoiERP.REVISION_HOAC_TRANG_THAI_XUNG_DOT,
    "POLICY_VERSION_CONFLICT": PhanLoaiLoiERP.REVISION_HOAC_TRANG_THAI_XUNG_DOT,
    "POLICY_ALREADY_EXISTS": PhanLoaiLoiERP.REVISION_HOAC_TRANG_THAI_XUNG_DOT,
    "DUPLICATE_ITEM_PRICE_CONFLICT": PhanLoaiLoiERP.REVISION_HOAC_TRANG_THAI_XUNG_DOT,
    "DUPLICATE_POLICY_CODE": PhanLoaiLoiERP.REVISION_HOAC_TRANG_THAI_XUNG_DOT,
    "DUPLICATE_VOUCHER_CODE": PhanLoaiLoiERP.REVISION_HOAC_TRANG_THAI_XUNG_DOT,
    "DUPLICATE_POLICY_OR_VOUCHER": PhanLoaiLoiERP.REVISION_HOAC_TRANG_THAI_XUNG_DOT,
    "MAX_TOTAL_USES_BELOW_USED_COUNT": PhanLoaiLoiERP.REVISION_HOAC_TRANG_THAI_XUNG_DOT,
    "VOUCHER_CODE_IMMUTABLE_AFTER_USAGE": PhanLoaiLoiERP.REVISION_HOAC_TRANG_THAI_XUNG_DOT,
    "CATEGORY_HAS_CHILDREN": PhanLoaiLoiERP.REVISION_HOAC_TRANG_THAI_XUNG_DOT,
    "ORDER_ALREADY_CONFIRMED": PhanLoaiLoiERP.REVISION_HOAC_TRANG_THAI_XUNG_DOT,
    "ORDER_NOT_ACTIVE": PhanLoaiLoiERP.REVISION_HOAC_TRANG_THAI_XUNG_DOT,
    "ALREADY_HANDED_OFF": PhanLoaiLoiERP.REVISION_HOAC_TRANG_THAI_XUNG_DOT,
    "ALREADY_CANCELLED": PhanLoaiLoiERP.REVISION_HOAC_TRANG_THAI_XUNG_DOT,
    "ORDER_ALREADY_DELIVERED": PhanLoaiLoiERP.REVISION_HOAC_TRANG_THAI_XUNG_DOT,
    "DELIVERY_NOTE_ALREADY_EXISTS": PhanLoaiLoiERP.REVISION_HOAC_TRANG_THAI_XUNG_DOT,
    "ACTIVE_WAYBILL_MUST_BE_CANCELLED_FIRST": PhanLoaiLoiERP.REVISION_HOAC_TRANG_THAI_XUNG_DOT,
    "HANDOFF_PENDING_RECONCILIATION_BLOCKED": PhanLoaiLoiERP.REVISION_HOAC_TRANG_THAI_XUNG_DOT,
    "WAYBILL_STATUS_UNCERTAIN": PhanLoaiLoiERP.REVISION_HOAC_TRANG_THAI_XUNG_DOT,
    "RETURN_QTY_EXCEEDS_DELIVERED": PhanLoaiLoiERP.REVISION_HOAC_TRANG_THAI_XUNG_DOT,
    "STOCK_HOLD_NOT_ACTIVE": PhanLoaiLoiERP.REVISION_HOAC_TRANG_THAI_XUNG_DOT,
    "NO_ACTIVE_HOLD": PhanLoaiLoiERP.REVISION_HOAC_TRANG_THAI_XUNG_DOT,
    "HOLD_RELEASE_INVARIANT_NOT_RESTORED": PhanLoaiLoiERP.REVISION_HOAC_TRANG_THAI_XUNG_DOT,
    "STALE_STOCKTAKE_EVIDENCE": PhanLoaiLoiERP.REVISION_HOAC_TRANG_THAI_XUNG_DOT,
    # Dữ liệu đầu vào / định giá kho / phí vận chuyển không hợp lệ (WP-CM-08)
    "VALUATION_RATE_REQUIRED": PhanLoaiLoiERP.DU_LIEU_KHONG_HOP_LE,
    "ZERO_VALUATION_REQUIRES_REASON": PhanLoaiLoiERP.DU_LIEU_KHONG_HOP_LE,
    "INVALID_VALUATION_RATE": PhanLoaiLoiERP.DU_LIEU_KHONG_HOP_LE,
    "INVALID_STOCK_QTY": PhanLoaiLoiERP.DU_LIEU_KHONG_HOP_LE,
    "INVALID_COUNTED_QTY": PhanLoaiLoiERP.DU_LIEU_KHONG_HOP_LE,
    "NEGATIVE_COUNTED_QTY": PhanLoaiLoiERP.DU_LIEU_KHONG_HOP_LE,
    "INVALID_VERIFIED_COUNTED_QTY": PhanLoaiLoiERP.DU_LIEU_KHONG_HOP_LE,
    "INVALID_RETURN_QTY": PhanLoaiLoiERP.DU_LIEU_KHONG_HOP_LE,
    "INVALID_ITEM_QTY": PhanLoaiLoiERP.DU_LIEU_KHONG_HOP_LE,
    "INVALID_SHIPPING_FEE": PhanLoaiLoiERP.DU_LIEU_KHONG_HOP_LE,
    "SHIPPING_DISCOUNT_EXCEEDS_FEE": PhanLoaiLoiERP.DU_LIEU_KHONG_HOP_LE,
    "INVALID_PREPAID_AMOUNT": PhanLoaiLoiERP.DU_LIEU_KHONG_HOP_LE,
    "RETURN_GOODS_VIA_STOCK_ENTRY_FORBIDDEN": PhanLoaiLoiERP.DU_LIEU_KHONG_HOP_LE,
    "STOCKTAKE_EVIDENCE_REQUIRED": PhanLoaiLoiERP.DU_LIEU_KHONG_HOP_LE,
    # Idempotency / request hash mismatch
    "IDEMPOTENCY_PAYLOAD_MISMATCH": PhanLoaiLoiERP.IDEMPOTENCY_XUNG_DOT,
    "CLIENT_REQUEST_HASH_MISMATCH": PhanLoaiLoiERP.IDEMPOTENCY_XUNG_DOT,
    # Lỗi bất biến hệ thống phía server
    "STOCK_RESERVATION_DRIFT_DETECTED": PhanLoaiLoiERP.LOI_KET_NOI_HOAC_HE_THONG,
}

_MA_LOI_TRONG_CHUOI_RE = re.compile(r"\b([A-Z][A-Z0-9]{2,}(?:_[A-Z0-9]+)+)\b")

# Các khóa đơn giá / chiết khấu / cờ xác nhận không tin cậy nếu client/AI tự truyền vào Adapter
_KHOA_GIA_UU_DAI_CAM_CLIENT = frozenset(
    {
        "rate",
        "base_rate",
        "net_rate",
        "price",
        "unit_price",
        "price_list_rate",
        "override_price",
        "custom_price",
        "don_gia",
        "gia_ban",
        "discount_amount",
        "discount_percentage",
        "discount_rate",
        "additional_discount_percentage",
        "so_tien_giam",
        "ti_le_giam",
        "free_item",
        "gift_item",
        "qua_tang",
        "customer_confirmed",
        "ai_confirmed",
        "confirmed_by_ai",
        "auto_approve",
    }
)


class LoiPhanLoaiERP(LoiERP):
    """Ngoại lệ có cấu trúc mang đầy đủ phân loại giao dịch cho Backend CSKH."""

    def __init__(
        self,
        thong_diep: str,
        *,
        phan_loai: PhanLoaiLoiERP,
        ma_loi: str = "",
        http_status: int | None = None,
        tx_committed: bool = False,
        tx_rolled_back: bool = False,
        ket_qua_chua_xac_dinh: bool = False,
        duoc_phep_retry_key_moi: bool = False,
        idempotency_key: str | None = None,
        du_lieu: Mapping[str, Any] | None = None,
    ) -> None:
        super().__init__(thong_diep)
        self.thong_diep = thong_diep
        self.phan_loai = phan_loai
        self.ma_loi = ma_loi or phan_loai.value.upper()
        self.http_status = http_status
        self.tx_committed = tx_committed
        self.tx_rolled_back = tx_rolled_back
        self.ket_qua_chua_xac_dinh = ket_qua_chua_xac_dinh
        self.duoc_phep_retry_key_moi = duoc_phep_retry_key_moi
        self.idempotency_key = idempotency_key
        self.du_lieu: dict[str, Any] = dict(du_lieu or {})

    def sang_trang_thai_giao_dich(self) -> str:
        """Ánh xạ sang hợp đồng 5 trạng thái kết quả giao dịch `BR-CROSS-06`."""
        if self.ket_qua_chua_xac_dinh or self.phan_loai == PhanLoaiLoiERP.CHUA_XAC_DINH_TIMEOUT:
            return "chua_ro_ket_qua"
        return "tu_choi_hoac_loi"

    def sang_dict(self) -> dict[str, Any]:
        return {
            "ok": False,
            "phan_loai": self.phan_loai.value,
            "ma_loi": self.ma_loi,
            "thong_diep": self.thong_diep,
            "http_status": self.http_status,
            "tx_committed": self.tx_committed,
            "tx_rolled_back": self.tx_rolled_back,
            "ket_qua_chua_xac_dinh": self.ket_qua_chua_xac_dinh,
            "duoc_phep_retry_key_moi": self.duoc_phep_retry_key_moi,
            "idempotency_key": self.idempotency_key,
            "trang_thai_giao_dich": self.sang_trang_thai_giao_dich(),
            "du_lieu": dict(self.du_lieu),
        }


class LoiTuChoiNghiepVuERP(LoiPhanLoaiERP, TuChoiERP):
    """ERPNext từ chối yêu cầu xác định (`tx_committed=False`, đã rollback hoặc chặn ở cửa kiểm tra)."""


class LoiStockHoldDaCommitERP(LoiPhanLoaiERP):
    """HTTP `409` đặc biệt khi kiểm kê phát hiện `counted_qty < active_sre` (`TI-F06` / `OPEN-04`).

    Cố ý KHÔNG kế thừa `TuChoiERP`: giao dịch MariaDB ĐÃ COMMIT bền vững bản ghi
    `CSKH Stock Discrepancy Event` và bật `tabCSKH Stock Hold (status='ACTIVE')`.
    """

    def __init__(
        self,
        thong_diep: str,
        *,
        ma_loi: str = "STOCKTAKE_BELOW_RESERVED_HOLD_APPLIED",
        http_status: int = 409,
        idempotency_key: str | None = None,
        du_lieu: Mapping[str, Any] | None = None,
    ) -> None:
        payload = dict(du_lieu or {})
        super().__init__(
            thong_diep,
            phan_loai=PhanLoaiLoiERP.STOCK_HOLD_DA_COMMIT,
            ma_loi=ma_loi,
            http_status=http_status,
            tx_committed=True,
            tx_rolled_back=False,
            ket_qua_chua_xac_dinh=False,
            duoc_phep_retry_key_moi=False,
            idempotency_key=idempotency_key,
            du_lieu=payload,
        )
        self.hold_active: bool = bool(payload.get("hold_active", True))
        self.event_name: str = str(payload.get("event_name") or "")
        self.shortage: float = float(payload.get("shortage") or 0.0)
        self.affected_sales_orders: list[dict[str, Any]] = list(
            payload.get("affected_sales_orders") or []
        )


class LoiChuaXacDinhKetQuaERP(LoiPhanLoaiERP):
    """Timeout hoặc đứt kết nối sau khi gửi lệnh ghi — KHÔNG RÕ ERPNext đã commit hay chưa.

    Bất biến `INV-13`: `duoc_phep_retry_key_moi` luôn là `False`. Tầng dịch vụ chỉ
    được phép đối soát hoặc replay với ĐÚNG `idempotency_key` cũ.
    """

    def __init__(
        self,
        thong_diep: str,
        *,
        ma_loi: str = "WRITE_OUTCOME_UNKNOWN",
        http_status: int | None = None,
        idempotency_key: str | None = None,
        du_lieu: Mapping[str, Any] | None = None,
    ) -> None:
        super().__init__(
            thong_diep,
            phan_loai=PhanLoaiLoiERP.CHUA_XAC_DINH_TIMEOUT,
            ma_loi=ma_loi,
            http_status=http_status,
            tx_committed=False,
            tx_rolled_back=False,
            ket_qua_chua_xac_dinh=True,
            duoc_phep_retry_key_moi=False,
            idempotency_key=idempotency_key,
            du_lieu=du_lieu,
        )


class LoiKetNoiHoacHeThongERP(LoiPhanLoaiERP):
    """Lỗi kết nối mạng (trước khi ghi hoặc trên đường đọc), phản hồi phi JSON hoặc lỗi 5xx hệ thống."""


def canonical_json_erp(obj: Any) -> str:
    """Chuẩn hóa JSON đồng nhất 100% với `cskh_commerce.locks.canonical_json`."""
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def tinh_request_hash_chuan(payload: Mapping[str, Any]) -> str:
    """Tính SHA-256 canonical payload khớp byte-for-byte với `cskh_commerce.locks.compute_request_hash`."""
    sach = {k: v for k, v in payload.items() if k != "client_request_hash"}
    return hashlib.sha256(canonical_json_erp(sach).encode("utf-8")).hexdigest()


def chan_tham_so_gia_uu_dai_khong_tin_cay(
    payload: Mapping[str, Any],
    *,
    ngu_canh: str,
    cho_phep_override_da_duyet: bool = False,
) -> None:
    """Chặn giá bán, chiết khấu hoặc boolean xác nhận từ client/AI lọt qua Adapter (`BR-GC-06`)."""
    tap_kiem: list[Mapping[str, Any]] = [payload]
    items = payload.get("items")
    if isinstance(items, Sequence) and not isinstance(items, (str, bytes)):
        tap_kiem.extend(it for it in items if isinstance(it, Mapping))

    for muc in tap_kiem:
        for k, v in muc.items():
            if v in (None, "", False):
                continue
            khoa = k.strip().lower()
            if cho_phep_override_da_duyet and khoa in {
                "manual_discount_vnd",
                "override_approval_id",
            }:
                continue
            if khoa in _KHOA_GIA_UU_DAI_CAM_CLIENT:
                raise LoiTuChoiNghiepVuERP(
                    f"Từ chối trường không tin cậy '{k}' khi {ngu_canh}: "
                    "Adapter không nhận đơn giá, chiết khấu hay cờ xác nhận tự gán từ client/AI.",
                    phan_loai=PhanLoaiLoiERP.DU_LIEU_KHONG_HOP_LE,
                    ma_loi="UNTRUSTED_CLIENT_PRICING_OR_CONFIRMATION_FIELD",
                    http_status=422,
                    tx_rolled_back=True,
                    du_lieu={"truong_vi_pham": k, "ngu_canh": ngu_canh},
                )


def _nhan_dien_loi_moi_truong_frappe(
    ec_top: str,
    exc_type: str,
    van_ban: str,
) -> str:
    """Nhận diện tường minh lỗi thiếu `cskh_commerce` hoặc thiếu Schema/Custom Fields trên ERPNext.

    VÌ SAO CẦN TÁCH RIÊNG TRƯỚC KHI RƠI VÀO NHÁNH HTTP CHUNG
    --------------------------------------------------------
    Frappe trả `417 DataError` hoặc `500/404 AppNotInstalledError` với câu thông báo có thể
    đã dịch sang tiếng Việt theo ngôn ngữ tài khoản API (ví dụ: *"Trường không được phép trong
    truy vấn: custom_skin_type"*, *"Chưa cài đặt ứng dụng cskh_commerce"*). Nếu không tách mã
    lỗi chuẩn ở đây, tầng trên sẽ gộp nhầm vào `DU_LIEU_KHONG_HOP_LE` hoặc *"mất kết nối"*.
    """
    vb_thuong = van_ban.lower()
    et_thuong = exc_type.lower()

    dau_hieu_thieu_app = (
        "appnotinstallederror" in et_thuong
        or "no module named 'cskh_commerce'" in vb_thuong
        or 'no module named "cskh_commerce"' in vb_thuong
        or "app cskh_commerce is not installed" in vb_thuong
        or "failed to get method for command cskh_commerce." in vb_thuong
        or "chưa cài đặt ứng dụng cskh_commerce" in vb_thuong
        or "ứng dụng cskh_commerce chưa được cài đặt" in vb_thuong
    )
    if dau_hieu_thieu_app:
        return "ERPNEXT_MISSING_CSKH_COMMERCE_APP"

    dau_hieu_thieu_schema = (
        "field not permitted in query" in vb_thuong
        or "trường không được phép trong truy vấn" in vb_thuong
        or "unknown column" in vb_thuong
        or ("table " in vb_thuong and " doesn't exist" in vb_thuong)
        or ("doctype " in vb_thuong and " not found" in vb_thuong and "cskh" in vb_thuong)
        or "không tìm thấy doctype cskh" in vb_thuong
    )
    if dau_hieu_thieu_schema:
        return "ERPNEXT_SCHEMA_NOT_READY"

    return ec_top


def _boc_thong_diep_frappe(goi: Mapping[str, Any], status_code: int) -> tuple[str, str]:
    """Trích `(ma_loi, thong_diep)` từ cả cấu trúc `_fail()` của `cskh_commerce` lẫn lỗi chuẩn Frappe."""
    msg_inner = goi.get("message")
    if isinstance(msg_inner, Mapping):
        ec = str(msg_inner.get("error_code") or "").strip()
        txt = str(msg_inner.get("message") or ec or f"ERPNext HTTP {status_code}").strip()
        return _nhan_dien_loi_moi_truong_frappe(ec, "", txt), txt

    ec_top = str(goi.get("error_code") or "").strip()
    exc_type = str(goi.get("exc_type") or "").strip()

    van_ban = ""
    tin = goi.get("_server_messages")
    if isinstance(tin, str) and tin.strip():
        try:
            ds = json.loads(tin)
            if isinstance(ds, list) and ds:
                dau = json.loads(ds[0]) if isinstance(ds[0], str) else ds[0]
                if isinstance(dau, Mapping):
                    van_ban = str(dau.get("message") or "")
                else:
                    van_ban = str(dau)
        except (ValueError, TypeError):
            van_ban = tin

    if not van_ban and goi.get("exception"):
        van_ban = str(goi["exception"])
    if not van_ban and isinstance(msg_inner, str):
        van_ban = msg_inner
    van_ban = van_ban.strip() or f"ERPNext HTTP {status_code}"

    ec_moi_truong = _nhan_dien_loi_moi_truong_frappe(ec_top, exc_type, van_ban)
    if ec_moi_truong in {"ERPNEXT_MISSING_CSKH_COMMERCE_APP", "ERPNEXT_SCHEMA_NOT_READY"}:
        return ec_moi_truong, van_ban

    if not ec_top:
        m = _MA_LOI_TRONG_CHUOI_RE.search(van_ban)
        if m:
            ec_top = m.group(1)
        elif exc_type:
            ec_top = exc_type.upper()

    return ec_top, van_ban


def _suy_phan_loai_tu_ma_va_http(
    ma_loi: str,
    exc_type: str,
    status_code: int,
    *,
    la_thao_tac_ghi: bool,
) -> PhanLoaiLoiERP:
    if ma_loi in {"ERPNEXT_MISSING_CSKH_COMMERCE_APP", "ERPNEXT_SCHEMA_NOT_READY"}:
        return PhanLoaiLoiERP.LOI_KET_NOI_HOAC_HE_THONG

    if ma_loi in _ANH_XA_MA_LOI_CU_THE:
        return _ANH_XA_MA_LOI_CU_THE[ma_loi]

    if ma_loi.startswith(("INVALID_", "MISSING_", "NEGATIVE_", "UNSUPPORTED_", "AUTO_POLICY_", "DIRECT_USED_COUNT_")):
        return PhanLoaiLoiERP.DU_LIEU_KHONG_HOP_LE
    if ma_loi.endswith("_NOT_FOUND"):
        return PhanLoaiLoiERP.KHONG_TIM_THAY

    if status_code in (401, 403) or exc_type in ("PermissionError", "AuthenticationError"):
        return PhanLoaiLoiERP.KHONG_CO_QUYEN
    if status_code == 404 or exc_type in ("DoesNotExistError", "NotFound"):
        return PhanLoaiLoiERP.KHONG_TIM_THAY
    if exc_type in ("TimestampMismatchError", "DuplicateEntryError"):
        return PhanLoaiLoiERP.REVISION_HOAC_TRANG_THAI_XUNG_DOT
    if status_code in (408, 502, 503, 504) and la_thao_tac_ghi:
        return PhanLoaiLoiERP.CHUA_XAC_DINH_TIMEOUT
    if status_code in (408, 429) or status_code >= 500:
        return PhanLoaiLoiERP.LOI_KET_NOI_HOAC_HE_THONG
    if status_code == 409:
        return PhanLoaiLoiERP.REVISION_HOAC_TRANG_THAI_XUNG_DOT
    return PhanLoaiLoiERP.DU_LIEU_KHONG_HOP_LE


def chuyen_loi_mang_erp(
    exc: BaseException,
    *,
    ngu_canh: str,
    la_thao_tac_ghi: bool,
    idempotency_key: str | None = None,
) -> LoiPhanLoaiERP:
    """Chuyển ngoại lệ transport/timeout sang lỗi phân loại tường minh (không đoán mò rollback)."""
    if isinstance(exc, LoiPhanLoaiERP):
        return exc

    la_timeout = isinstance(exc, (httpx.TimeoutException, asyncio.TimeoutError))
    # ConnectError xảy ra ở tầng bắt tay TCP trước khi gửi HTTP request:
    # phân biệt với ReadError/WriteError/RemoteProtocolError xảy ra SAU khi bytes đã rời client.
    la_dut_sau_khi_gui = isinstance(
        exc, (httpx.ReadError, httpx.WriteError, httpx.RemoteProtocolError)
    )

    if la_thao_tac_ghi and (la_timeout or la_dut_sau_khi_gui):
        ma = "WRITE_TIMEOUT_OUTCOME_UNKNOWN" if la_timeout else "WRITE_CONNECTION_LOST_OUTCOME_UNKNOWN"
        return LoiChuaXacDinhKetQuaERP(
            f"Chưa xác định kết quả giao dịch khi {ngu_canh} ({type(exc).__name__}: {exc}). "
            "Không tự động retry bằng idempotency_key mới.",
            ma_loi=ma,
            idempotency_key=idempotency_key,
            du_lieu={"ngu_canh": ngu_canh, "loai_ngoai_le": type(exc).__name__},
        )

    ma_ket_noi = "ERP_READ_TIMEOUT" if la_timeout else "ERP_CONNECTION_ERROR"
    return LoiKetNoiHoacHeThongERP(
        f"Lỗi kết nối ERPNext khi {ngu_canh} ({type(exc).__name__}: {exc})",
        phan_loai=PhanLoaiLoiERP.LOI_KET_NOI_HOAC_HE_THONG,
        ma_loi=ma_ket_noi,
        tx_committed=False,
        tx_rolled_back=False,
        ket_qua_chua_xac_dinh=False,
        duoc_phep_retry_key_moi=not la_thao_tac_ghi,
        idempotency_key=idempotency_key,
        du_lieu={"ngu_canh": ngu_canh, "loai_ngoai_le": type(exc).__name__},
    )


def kiem_va_boc_phan_hoi_erp(
    res: httpx.Response,
    *,
    ngu_canh: str,
    la_thao_tac_ghi: bool,
    idempotency_key: str | None = None,
) -> dict[str, Any]:
    """Giải mã phản hồi JSON của ERPNext / `cskh_commerce` và ném lỗi phân loại chuẩn nếu thất bại."""
    status = res.status_code
    try:
        goi = res.json()
    except ValueError as exc:
        if la_thao_tac_ghi and status in (408, 502, 503, 504):
            raise LoiChuaXacDinhKetQuaERP(
                f"Gateway/ERPNext trả HTTP {status} không phải JSON khi {ngu_canh}; "
                "chưa xác định giao dịch đã commit hay chưa.",
                ma_loi=f"HTTP_{status}_OUTCOME_UNKNOWN",
                http_status=status,
                idempotency_key=idempotency_key,
            ) from exc
        raise LoiKetNoiHoacHeThongERP(
            f"ERPNext trả phản hồi không phải JSON (HTTP {status}) khi {ngu_canh}",
            phan_loai=PhanLoaiLoiERP.LOI_KET_NOI_HOAC_HE_THONG,
            ma_loi="INVALID_ERP_JSON_RESPONSE",
            http_status=status,
            idempotency_key=idempotency_key,
        ) from exc

    if not isinstance(goi, Mapping):
        raise LoiKetNoiHoacHeThongERP(
            f"ERPNext trả cấu trúc JSON không hợp lệ khi {ngu_canh}",
            phan_loai=PhanLoaiLoiERP.LOI_KET_NOI_HOAC_HE_THONG,
            ma_loi="UNEXPECTED_ERP_JSON_ROOT",
            http_status=status,
            idempotency_key=idempotency_key,
        )

    msg_inner = goi.get("message")
    inner_dict = dict(msg_inner) if isinstance(msg_inner, Mapping) else {}
    inner_failed = isinstance(msg_inner, Mapping) and msg_inner.get("ok") is False

    if status in (200, 201) and not inner_failed:
        return dict(goi)

    ma_loi, thong_diep = _boc_thong_diep_frappe(goi, status)
    exc_type = str(goi.get("exc_type") or "").strip()

    # ĐẶC BIỆT (Mục 3.6 / TI-F06 / V05):
    # - Tuyệt đối KHÔNG kết luận rollback hay commit chỉ dựa trên HTTP status code (vd: 409).
    # - Lưu ý thực tế từ `cskh_commerce.inventory_rpc._fail(..., do_rollback=False)`: các lỗi
    #   validate đầu vào TRƯỚC khi mở giao dịch ghi cũng trả `"tx_committed": not do_rollback == True`
    #   dù chưa hề ghi bất kỳ side effect nào vào MariaDB.
    # - Vì vậy, lỗi nghiệp vụ có side effect đã commit thật sự phải đồng thời có `tx_committed = True`
    #   VÀ bằng chứng side effect tường minh (`STOCKTAKE_BELOW_RESERVED_HOLD_APPLIED`, `hold_active=True`,
    #   `side_effect_committed=True`, `event_name` hoặc `committed_doc_name`), bất kể mã HTTP là 409 hay mã khác.
    raw_tx_committed = bool(inner_dict.get("tx_committed", False))
    co_bang_chung_side_effect = (
        ma_loi == "STOCKTAKE_BELOW_RESERVED_HOLD_APPLIED"
        or inner_dict.get("hold_active") is True
        or inner_dict.get("side_effect_committed") is True
        or bool(inner_dict.get("event_name"))
        or bool(inner_dict.get("committed_doc_name"))
    )
    tx_committed = raw_tx_committed and co_bang_chung_side_effect
    if tx_committed:
        raise LoiStockHoldDaCommitERP(
            thong_diep,
            ma_loi=ma_loi or "STOCKTAKE_BELOW_RESERVED_HOLD_APPLIED",
            http_status=status,
            idempotency_key=idempotency_key,
            du_lieu=inner_dict,
        )

    phan_loai = _suy_phan_loai_tu_ma_va_http(
        ma_loi, exc_type, status, la_thao_tac_ghi=la_thao_tac_ghi
    )

    if "tx_rolled_back" in inner_dict and raw_tx_committed and not co_bang_chung_side_effect:
        # Phản hồi `_fail(..., do_rollback=False)` ở bước kiểm tra đầu vào trước TX:
        # chưa ghi dữ liệu nào lên ERPNext nên an toàn tương đương rollback xác định.
        tx_rolled_back = (
            phan_loai
            not in (
                PhanLoaiLoiERP.CHUA_XAC_DINH_TIMEOUT,
                PhanLoaiLoiERP.LOI_KET_NOI_HOAC_HE_THONG,
            )
            and 400 <= status < 500
            and status not in (408, 429)
        )
    elif "tx_rolled_back" in inner_dict:
        tx_rolled_back = bool(inner_dict.get("tx_rolled_back")) and not tx_committed
    else:
        tx_rolled_back = (
            not tx_committed
            and phan_loai
            not in (
                PhanLoaiLoiERP.CHUA_XAC_DINH_TIMEOUT,
                PhanLoaiLoiERP.LOI_KET_NOI_HOAC_HE_THONG,
            )
            and 400 <= status < 500
            and status not in (408, 429)
        )

    if phan_loai == PhanLoaiLoiERP.CHUA_XAC_DINH_TIMEOUT:
        raise LoiChuaXacDinhKetQuaERP(
            thong_diep,
            ma_loi=ma_loi or f"HTTP_{status}_OUTCOME_UNKNOWN",
            http_status=status,
            idempotency_key=idempotency_key,
            du_lieu=inner_dict,
        )

    if phan_loai == PhanLoaiLoiERP.LOI_KET_NOI_HOAC_HE_THONG:
        raise LoiKetNoiHoacHeThongERP(
            thong_diep,
            phan_loai=phan_loai,
            ma_loi=ma_loi or f"ERP_HTTP_{status}",
            http_status=status,
            tx_committed=tx_committed,
            tx_rolled_back=tx_rolled_back,
            idempotency_key=idempotency_key,
            du_lieu=inner_dict,
        )

    raise LoiTuChoiNghiepVuERP(
        thong_diep,
        phan_loai=phan_loai,
        ma_loi=ma_loi or f"ERP_REJECTED_{status}",
        http_status=status,
        tx_committed=False,
        tx_rolled_back=tx_rolled_back,
        ket_qua_chua_xac_dinh=False,
        duoc_phep_retry_key_moi=False,
        idempotency_key=idempotency_key,
        du_lieu=inner_dict,
    )


def phan_loai_hien_thi_ui(exc: LoiPhanLoaiERP) -> dict[str, Any]:
    """Chuẩn hóa thông tin lỗi hiển thị cho Dashboard (Mục 6.3 WP-CM-07).

    Phân biệt rạch ròi 6 nhóm vận hành để giao diện KHÔNG BAO GIỜ gán nhầm lỗi thiếu
    Custom App, thiếu Schema hay thiếu quyền thành *"mất kết nối ERPNext"*:
    1. `mat_ket_noi`: Chưa kết nối hoặc mất kết nối mạng tới ERPNext.
    2. `thieu_custom_app`: Máy chủ ERPNext chưa cài `cskh_commerce`.
    3. `schema_chua_san_sang`: Thiếu DocType / Custom Field / bảng trên ERPNext.
    4. `thieu_quyen_truy_cap`: Tài khoản API thiếu quyền hoặc vi phạm `OPS-01`.
    5. `du_lieu_khong_hop_le`: Dữ liệu đầu vào / điều kiện nghiệp vụ không hợp lệ.
    6. `loi_he_thong`: Lỗi nội bộ phía máy chủ ERPNext (`5xx`, phản hồi hỏng).
    """
    ma = (exc.ma_loi or "").strip().upper()
    vb = (exc.thong_diep or "").strip()
    ec_mt = _nhan_dien_loi_moi_truong_frappe(ma, "", vb)

    if exc.phan_loai == PhanLoaiLoiERP.CHUA_XAC_DINH_TIMEOUT or exc.ket_qua_chua_xac_dinh:
        return {
            "nhom_loi_ui": "chua_xac_dinh_timeout",
            "http_status": 504,
            "cho_phep_ghi": True,
            "tieu_de_loi": "Chưa xác định kết quả phản hồi từ ERPNext",
            "huong_dan": (
                "Yêu cầu ghi đã gửi nhưng quá thời gian chờ phản hồi. Vui lòng đối soát trạng thái "
                "trước khi thử lại để tránh tạo bản ghi trùng lặp."
            ),
        }

    if ec_mt == "ERPNEXT_MISSING_CSKH_COMMERCE_APP":
        return {
            "nhom_loi_ui": "thieu_custom_app",
            "http_status": 503,
            "cho_phep_ghi": False,
            "tieu_de_loi": "Môi trường ERPNext chưa cài đặt ứng dụng thương mại",
            "huong_dan": (
                "Máy chủ ERPNext đang kết nối chưa có ứng dụng cskh_commerce nên các thao tác quản trị "
                "giá bán, tồn khả dụng và khuyến mãi đang tạm khóa. Nếu đang nghiệm thu, hãy mở phiên "
                "Dashboard thử nghiệm kết nối tới ERPNext sandbox (cổng 8081)."
            ),
        }

    if ec_mt == "ERPNEXT_SCHEMA_NOT_READY" or ma == "SCHEMA_NOT_READY":
        return {
            "nhom_loi_ui": "schema_chua_san_sang",
            "http_status": 503,
            "cho_phep_ghi": False,
            "tieu_de_loi": "Cấu trúc dữ liệu trên ERPNext chưa sẵn sàng",
            "huong_dan": (
                "Máy chủ ERPNext đang kết nối thiếu bảng hoặc trường dữ liệu cần thiết. "
                "Các thao tác thêm/sửa đã tạm vô hiệu hóa cho tới khi đồng bộ đủ schema."
            ),
        }

    if ma == "LEGACY_CATALOG_FALLBACK_FORBIDDEN":
        return {
            "nhom_loi_ui": "mat_ket_noi",
            "http_status": 503,
            "cho_phep_ghi": False,
            "tieu_de_loi": "Chưa cấu hình kết nối tới ERPNext",
            "huong_dan": (
                "Hệ thống đang ở chế độ tệp cục bộ; quản trị sản phẩm và khuyến mãi yêu cầu kết nối "
                "trực tiếp tới ERPNext (không đọc dữ liệu từ catalog.json)."
            ),
        }

    if exc.phan_loai == PhanLoaiLoiERP.KHONG_CO_QUYEN:
        return {
            "nhom_loi_ui": "thieu_quyen_truy_cap",
            "http_status": 403,
            "cho_phep_ghi": False,
            "tieu_de_loi": "Thiếu quyền truy cập trên ERPNext",
            "huong_dan": (
                "Tài khoản tích hợp API hiện tại không đủ quyền thực hiện truy vấn hoặc thao tác này "
                "trên ERPNext. Vui lòng kiểm tra vai trò CSKH Commerce API."
            ),
        }

    if exc.phan_loai == PhanLoaiLoiERP.KHONG_TIM_THAY:
        return {
            "nhom_loi_ui": "khong_tim_thay",
            "http_status": 404,
            "cho_phep_ghi": True,
            "tieu_de_loi": "Không tìm thấy dữ liệu trên ERPNext",
            "huong_dan": "",
        }

    if exc.phan_loai in {
        PhanLoaiLoiERP.REVISION_HOAC_TRANG_THAI_XUNG_DOT,
        PhanLoaiLoiERP.IDEMPOTENCY_XUNG_DOT,
        PhanLoaiLoiERP.GIA_HOAC_KM_THAY_DOI,
        PhanLoaiLoiERP.STOCK_HOLD_DA_COMMIT,
    }:
        return {
            "nhom_loi_ui": "xung_dot_trang_thai",
            "http_status": 409,
            "cho_phep_ghi": True,
            "tieu_de_loi": "Dữ liệu vừa thay đổi hoặc xung đột trạng thái",
            "huong_dan": "Vui lòng tải lại bản ghi mới nhất trước khi lưu lại.",
        }

    if exc.phan_loai == PhanLoaiLoiERP.LOI_KET_NOI_HOAC_HE_THONG:
        vb_th = vb.lower()
        la_loi_mang = (
            ma in {"ERP_CONNECTION_ERROR", "ERP_READ_TIMEOUT", "ERPNEXT_UNAVAILABLE"}
            or "CONNECTION" in ma
            or "UNAVAILABLE" in ma
            or "connecterror" in vb_th
            or "connection refused" in vb_th
            or exc.http_status == 503
        )
        if la_loi_mang:
            return {
                "nhom_loi_ui": "mat_ket_noi",
                "http_status": 503,
                "cho_phep_ghi": False,
                "tieu_de_loi": "Không thể kết nối tới máy chủ ERPNext",
                "huong_dan": "Kiểm tra máy chủ ERPNext đang hoạt động và cấu hình địa chỉ kết nối hợp lệ.",
            }
        return {
            "nhom_loi_ui": "loi_he_thong",
            "http_status": 502,
            "cho_phep_ghi": True,
            "tieu_de_loi": "Máy chủ ERPNext gặp lỗi hệ thống khi xử lý",
            "huong_dan": "Vui lòng thử lại sau hoặc kiểm tra nhật ký máy chủ ERPNext.",
        }

    return {
        "nhom_loi_ui": "du_lieu_khong_hop_le",
        "http_status": exc.http_status if (exc.http_status and 400 <= exc.http_status < 500) else 422,
        "cho_phep_ghi": True,
        "tieu_de_loi": "Dữ liệu hoặc điều kiện áp dụng chưa hợp lệ",
        "huong_dan": "",
    }
