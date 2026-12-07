"""Lõi RPC Kho, Giữ hàng, Bàn giao, Nhập hoàn và Kiểm kê Stock Hold cho `cskh_commerce` (WP-PE-04).

Kế thừa trực tiếp từ prototype `gate0_commerce` (đã kiểm chứng qua GATE0-04, GATE0-05, GATE0-06B,
GATE0-07, GATE0-09), đã loại bỏ hoàn toàn cơ chế tiêm lỗi kiểm thử (`fault_inject`, `simulate_delay_ms`)
và chuẩn hóa sang hệ bảng/DocType chính thức `CSKH *` của WP-PE-02.

Các nguyên tắc & bất biến bắt buộc được cưỡng chế trong mã:
- Tận dụng tối đa chứng từ gốc ERPNext (`Stock Entry`, `Stock Reconciliation`, `Delivery Note`,
  `Return Delivery Note`, `Bin`, `Stock Ledger Entry`, `Stock Reservation Entry`), 0 sửa core.
- Thứ tự khóa toàn cục chống deadlock & chống race (`TI-F03`, `TI-F05`):
  1. `tabCSKH Idempotency Key` (`FOR UPDATE`)
  2. `tabCSKH Order Lock` (`FOR UPDATE`)
  3. `tabDelivery Note` + `tabDelivery Note Item` gốc (`ORDER BY name ASC FOR UPDATE`, luồng nhập hoàn)
  4. `tabItem` (`name ASC FOR UPDATE`) -> `tabBin` (`(item_code, warehouse) ASC FOR UPDATE`) + `SRE` (`LOCK IN SHARE MODE`)
  5. `tabCSKH Stock Hold` (`(item_code, warehouse) ASC FOR UPDATE`)
- `INV-04`: Không tồn âm, không giữ hàng một phần (`allow_partial_reservation=0`), không xuất vượt tồn chưa giữ.
- `INV-09` & `OPEN-06`: Chỉ trừ `actual_qty` tại bước bàn giao hợp lệ 100% đơn; 0 xuất kho trùng dù cùng key hay khác key.
- `INV-10`, `INV-11`, `TI-F05`, `OPEN-07`, `TD-01`: Chỉ nhập hoàn sau kiểm tra chất lượng; tách kho `WH_MAIN` (đạt) và
  `WH_DAMAGED` (hỏng, tuyệt đối không tính vào tồn bán được); giữ nguyên `orig_rate` 6dp trên `Return DN`; tính gợi ý
  tiền hoàn nguyên VND bằng Largest Remainder mà không tự đánh dấu đã hoàn tiền; khóa `DN gốc` chặn đua 2 kho vượt lượng giao.
- `INV-13` & `TI-F01` & `DA-04`: SHA-256 `request_hash` tính phía server; cùng key + cùng payload trả replay; cùng key +
  khác payload trả `409 IDEMPOTENCY_PAYLOAD_MISMATCH`; rollback sạch khi lỗi và trước khi retry deadlock (`1213`/`1205`).
- `INV-14`, `OPEN-04`, `TI-F06`: Khi `counted_qty < active_sre`, ghi nhận `CSKH Stock Discrepancy Event` + bật `CSKH Stock Hold`
  và `frappe.db.commit()` bền vững TRƯỚC khi đặt HTTP `409` (`tx_committed=True`), không tự hủy `Sales Order` đang giữ.
"""
from __future__ import annotations

import hashlib
import json
import math
from decimal import Decimal, InvalidOperation
from typing import Any
from zoneinfo import ZoneInfo

import frappe
from erpnext.selling.doctype.sales_order.sales_order import make_delivery_note as _core_make_delivery_note
from erpnext.stock.doctype.delivery_note.delivery_note import make_sales_return as _core_make_sales_return
from frappe.utils import now_datetime

from cskh_commerce.guards import authorized_rpc_context, elevated_internal_erp_call, require_rpc_caller
from cskh_commerce.locks import (
    TABLE_IDEMPOTENCY,
    TABLE_ORDER_LOCK,
    TABLE_PROMO_POLICY,
    TABLE_STOCK_HOLD,
    acquire_idempotency_slot,
    begin_fresh_tx,
    canonical_json,
    compute_request_hash,
    finalize_idempotency_slot,
    lock_bins_and_holds,
    lock_delivery_note_and_items,
    lock_order_record,
    resolve_company,
    resolve_configured_warehouses,
    run_with_deadlock_retry,
    sync_locked_bins_reserved_stock,
    verify_full_sre,
)
from cskh_commerce.pricing import compute_partial_return_refund_vnd

VN_TZ = ZoneInfo("Asia/Ho_Chi_Minh")
SUPPORTED_STOCK_ENTRY_TYPES = frozenset({"Material Receipt", "Material Issue", "Material Transfer"})


def _as_dict(val: Any) -> dict[str, Any]:
    if isinstance(val, str):
        parsed = json.loads(val)
        if not isinstance(parsed, dict):
            frappe.throw("Payload JSON phải là object.", frappe.ValidationError)
        return parsed
    if isinstance(val, dict):
        return dict(val)
    return {}


def _as_list(val: Any) -> list[Any]:
    if isinstance(val, str):
        parsed = json.loads(val)
        if not isinstance(parsed, list):
            frappe.throw("Danh sách dòng hàng phải là JSON array.", frappe.ValidationError)
        return parsed
    if isinstance(val, list):
        return list(val)
    return []


def _extract_payload(payload: Any = None, **kwargs: Any) -> dict[str, Any]:
    if payload is not None:
        return _as_dict(payload)
    clean = dict(kwargs)
    # Loại bỏ tham số định tuyến nội bộ do Frappe thêm vào form_dict khi gọi qua HTTP
    clean.pop("cmd", None)
    return clean


def _fail(
    http_status: int,
    error_code: str,
    message: str,
    *,
    extra: dict[str, Any] | None = None,
    do_rollback: bool = True,
    side_effect_committed: bool = False,
) -> dict[str, Any]:
    """Chuẩn hóa phản hồi từ chối/lỗi kèm cờ tường minh phân biệt 409 rollback vs 409 đã commit (TI-F06, TD-PE07A-04)."""
    if do_rollback:
        frappe.db.rollback()
    frappe.local.response["http_status_code"] = http_status
    committed = bool(side_effect_committed)
    body: dict[str, Any] = {
        "ok": False,
        "error_code": error_code,
        "message": message,
        "tx_committed": committed,
        "tx_rolled_back": not committed,
    }
    if extra:
        body.update(extra)
    return body


def _parse_strict_int_qty(
    val: Any,
    *,
    allow_zero: bool,
    error_code: str,
    negative_error_code: str | None = None,
    label: str = "qty",
    do_rollback: bool = False,
) -> tuple[int | None, dict[str, Any] | None]:
    """Ràng buộc số lượng kho/đơn là số nguyên chặt chẽ; cấm bool, số âm và số lẻ thập phân (D-INV-02)."""
    if isinstance(val, bool) or val is None or str(val).strip() == "":
        return None, _fail(422, error_code, f"Giá trị {label} không hợp lệ ({val!r}).", do_rollback=do_rollback)
    try:
        dec = Decimal(str(val).strip())
    except InvalidOperation:
        return None, _fail(422, error_code, f"Giá trị {label} không phải số hợp lệ ({val!r}).", do_rollback=do_rollback)
    if not dec.is_finite():
        return None, _fail(422, error_code, f"Giá trị {label} không hữu hạn ({val!r}).", do_rollback=do_rollback)
    if dec < 0:
        neg_code = negative_error_code or error_code
        return None, _fail(422, neg_code, f"Giá trị {label} không được âm ({val!r}).", do_rollback=do_rollback)
    if dec != dec.to_integral_value():
        return None, _fail(
            422,
            error_code,
            f"Giá trị {label} bắt buộc là số nguyên trong phạm vi bán lẻ hiện tại (nhận {val!r}).",
            do_rollback=do_rollback,
        )
    ival = int(dec)
    if not allow_zero and ival <= 0:
        return None, _fail(422, error_code, f"Giá trị {label} phải lớn hơn 0 (nhận {val!r}).", do_rollback=do_rollback)
    return ival, None


def _capture_locked_stock_snapshot(item_code: str, warehouse: str) -> dict[str, Any]:
    """Đọc ảnh chụp tức thời SLE cuối + Bin + SRE + Stock Hold ngay dưới khóa giao dịch để làm bằng chứng kiểm kê."""
    sle_rows = frappe.db.sql(
        """
        SELECT name, posting_datetime, qty_after_transaction, voucher_type, voucher_no
        FROM `tabStock Ledger Entry`
        WHERE item_code = %s AND warehouse = %s AND is_cancelled = 0
        ORDER BY posting_datetime DESC, creation DESC, name DESC
        LIMIT 1
        LOCK IN SHARE MODE
        """,
        (item_code, warehouse),
        as_dict=True,
    )
    latest_sle = sle_rows[0] if sle_rows else None
    latest_sle_name = str(latest_sle["name"]) if latest_sle and latest_sle.get("name") else None

    bin_row = frappe.db.get_value(
        "Bin",
        {"item_code": item_code, "warehouse": warehouse},
        ["actual_qty", "reserved_stock", "valuation_rate"],
        as_dict=True,
    ) or {"actual_qty": 0.0, "reserved_stock": 0.0, "valuation_rate": 0.0}
    actual_qty = float(bin_row.get("actual_qty") or 0.0)

    active_sre = float(
        frappe.db.sql(
            """
            SELECT COALESCE(SUM(reserved_qty - delivered_qty), 0)
            FROM `tabStock Reservation Entry`
            WHERE item_code = %s AND warehouse = %s
              AND docstatus = 1 AND status NOT IN ('Delivered', 'Cancelled')
            LOCK IN SHARE MODE
            """,
            (item_code, warehouse),
        )[0][0]
        or 0.0
    )

    hold_rows = frappe.db.sql(
        f"""
        SELECT status, latest_event_name, counted_qty
        FROM `{TABLE_STOCK_HOLD}`
        WHERE item_code = %s AND warehouse = %s
        LIMIT 1
        """,
        (item_code, warehouse),
        as_dict=True,
    )
    hold_row = hold_rows[0] if hold_rows else None
    hold_status = str(hold_row.get("status") or "NONE") if hold_row else "NONE"
    hold_event_name = (
        str(hold_row.get("latest_event_name") or "")
        if (hold_row and hold_status == "ACTIVE" and hold_row.get("latest_event_name"))
        else None
    )

    fp_basis = {
        "item_code": item_code,
        "warehouse": warehouse,
        "actual_qty": round(actual_qty, 6),
        "reserved_stock": round(active_sre, 6),
        "latest_sle_name": latest_sle_name,
        "hold_status": hold_status,
        "hold_event_name": hold_event_name,
    }
    fingerprint = hashlib.sha256(canonical_json(fp_basis).encode("utf-8")).hexdigest()
    return {
        "item_code": item_code,
        "warehouse": warehouse,
        "actual_qty": actual_qty,
        "reserved_stock": active_sre,
        "available_for_sale": 0.0 if hold_status == "ACTIVE" else max(0.0, actual_qty - active_sre),
        "valuation_rate": float(bin_row.get("valuation_rate") or 0.0),
        "latest_sle_name": latest_sle_name,
        "hold_active": hold_status == "ACTIVE",
        "hold_status": hold_status,
        "hold_event_name": hold_event_name,
        "erp_state_fingerprint": fingerprint,
    }


def _verify_client_hash_if_present(payload: dict[str, Any], server_hash: str) -> dict[str, Any] | None:
    client_hash = payload.get("client_request_hash")
    if client_hash and str(client_hash) != server_hash:
        return _fail(
            409,
            "CLIENT_REQUEST_HASH_MISMATCH",
            "Hash client gửi không khớp canonical payload tính tại server.",
            extra={"server_hash": server_hash, "client_hash": str(client_hash)},
        )
    return None


def _fetch_stock_item(item_code: str) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    code = str(item_code or "").strip()
    if not code:
        return None, _fail(422, "MISSING_ITEM_CODE", "Thiếu mã sản phẩm (item_code).", do_rollback=False)
    rows = frappe.db.sql(
        """
        SELECT name, item_name, disabled, is_stock_item, is_sales_item, valuation_rate
        FROM `tabItem`
        WHERE name = %s
        LIMIT 1
        """,
        (code,),
        as_dict=True,
    )
    if not rows:
        return None, _fail(404, "ITEM_NOT_FOUND", f"Không tồn tại sản phẩm '{code}'.", do_rollback=False)
    row = rows[0]
    if int(row.get("is_stock_item") or 0) != 1:
        return None, _fail(
            422,
            "NOT_A_STOCK_ITEM",
            f"Sản phẩm '{code}' không phải mặt hàng quản lý tồn kho (is_stock_item=0).",
            do_rollback=False,
        )
    return row, None


def _fetch_leaf_warehouse(
    warehouse: str,
    *,
    company: str | None = None,
) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    wh_name = str(warehouse or "").strip()
    if not wh_name:
        return None, _fail(422, "MISSING_WAREHOUSE", "Thiếu mã kho (warehouse).", do_rollback=False)
    rows = frappe.db.sql(
        """
        SELECT name, warehouse_name, company, is_group, disabled
        FROM `tabWarehouse`
        WHERE name = %s
        LIMIT 1
        """,
        (wh_name,),
        as_dict=True,
    )
    if not rows:
        return None, _fail(404, "WAREHOUSE_NOT_FOUND", f"Không tồn tại kho '{wh_name}'.", do_rollback=False)
    row = rows[0]
    if int(row.get("is_group") or 0) == 1:
        return None, _fail(
            422,
            "WAREHOUSE_IS_GROUP",
            f"Kho '{wh_name}' là kho nhóm (is_group=1), không thể giao dịch tồn kho trực tiếp.",
            do_rollback=False,
        )
    if int(row.get("disabled") or 0) == 1:
        return None, _fail(422, "WAREHOUSE_DISABLED", f"Kho '{wh_name}' đang bị vô hiệu hóa.", do_rollback=False)
    if company and str(row.get("company") or "") != company:
        return None, _fail(
            422,
            "WAREHOUSE_COMPANY_MISMATCH",
            f"Kho '{wh_name}' thuộc '{row.get('company')}', không khớp Company '{company}'.",
            do_rollback=False,
        )
    return row, None


def _is_damaged_warehouse(wh_row: dict[str, Any], configured_whs: dict[str, str]) -> bool:
    wh_name = str(wh_row.get("name") or "")
    wh_short = str(wh_row.get("warehouse_name") or "")
    return bool(
        (configured_whs.get("WH_DAMAGED") and wh_name == configured_whs["WH_DAMAGED"])
        or wh_short == "WH_DAMAGED"
    )


def _resolve_grounded_valuation_rate(
    item_code: str,
    warehouse: str,
    *,
    explicit_rate: Any = None,
    allow_zero_valuation: bool = False,
    zero_valuation_reason: str = "",
    allow_zero_when_unvalued: bool = False,
    do_rollback: bool = True,
) -> tuple[float | None, str | None, dict[str, Any] | None]:
    """Phân giải đơn giá vốn có căn cứ (D-INV-05 — cấm fallback 50.000đ giả định và cấm lấy nhầm giá bán lẻ).

    Thứ tự ưu tiên duy nhất được phép:
    1. Đơn giá nhập tường minh do người dùng truyền (`explicit_rate > 0`).
    2. Giá vốn `Bin.valuation_rate > 0` tại đúng `(item_code, warehouse)`.
    3. Giá vốn `Item.valuation_rate > 0` của sản phẩm.
    4. Bảng giá mua `Item Price` hợp lệ (`buying = 1 AND IFNULL(selling, 0) = 0 AND price_list_rate > 0`).
    5. Chỉ cho phép `valuation_rate = 0` khi truyền tường minh `allow_zero_valuation=True` kèm lý do `>= 5` ký tự.
    """
    from datetime import datetime

    reason_clean = str(zero_valuation_reason or "").strip()
    if isinstance(explicit_rate, bool):
        return (
            None,
            None,
            _fail(
                422,
                "INVALID_VALUATION_RATE",
                f"Đơn giá vốn không hợp lệ cho '{item_code}'.",
                extra={"item_code": item_code, "warehouse": warehouse},
                do_rollback=do_rollback,
            ),
        )

    if explicit_rate is not None and str(explicit_rate).strip() != "":
        try:
            val = float(explicit_rate)
        except (TypeError, ValueError):
            return (
                None,
                None,
                _fail(
                    422,
                    "INVALID_VALUATION_RATE",
                    f"Đơn giá vốn không hợp lệ cho '{item_code}'.",
                    extra={"item_code": item_code, "warehouse": warehouse},
                    do_rollback=do_rollback,
                ),
            )
        if not math.isfinite(val) or val < 0:
            return (
                None,
                None,
                _fail(
                    422,
                    "INVALID_VALUATION_RATE",
                    f"Đơn giá vốn không được âm cho '{item_code}'.",
                    extra={"item_code": item_code, "warehouse": warehouse},
                    do_rollback=do_rollback,
                ),
            )
        if val == 0.0:
            if allow_zero_valuation is True:
                if len(reason_clean) < 5:
                    return (
                        None,
                        None,
                        _fail(
                            422,
                            "ZERO_VALUATION_REQUIRES_REASON",
                            f"Nhập/kiểm kê đơn giá vốn 0đ cho '{item_code}' bắt buộc có lý do tối thiểu 5 ký tự.",
                            extra={"item_code": item_code, "warehouse": warehouse},
                            do_rollback=do_rollback,
                        ),
                    )
                return 0.0, "explicit_zero_valuation", None
            return (
                None,
                None,
                _fail(
                    422,
                    "INVALID_VALUATION_RATE",
                    f"Đơn giá vốn phải > 0 cho '{item_code}' (hoặc xác nhận allow_zero_valuation kèm lý do).",
                    extra={"item_code": item_code, "warehouse": warehouse},
                    do_rollback=do_rollback,
                ),
            )
        return val, "explicit_unit_cost", None

    if allow_zero_valuation is True:
        if len(reason_clean) < 5:
            return (
                None,
                None,
                _fail(
                    422,
                    "ZERO_VALUATION_REQUIRES_REASON",
                    f"Xác nhận giá vốn 0đ cho '{item_code}' bắt buộc có lý do tối thiểu 5 ký tự.",
                    extra={"item_code": item_code, "warehouse": warehouse},
                    do_rollback=do_rollback,
                ),
            )
        return 0.0, "explicit_zero_valuation", None

    bin_val = frappe.db.get_value("Bin", {"item_code": item_code, "warehouse": warehouse}, "valuation_rate")
    if bin_val is not None and float(bin_val) > 0:
        return float(bin_val), "bin_valuation_rate", None

    item_val = frappe.db.get_value("Item", item_code, "valuation_rate")
    if item_val is not None and float(item_val) > 0:
        return float(item_val), "item_valuation_rate", None

    today_vn = datetime.now(VN_TZ).strftime("%Y-%m-%d")
    buying_rows = frappe.db.sql(
        """
        SELECT price_list_rate
        FROM `tabItem Price`
        WHERE item_code = %s
          AND buying = 1
          AND IFNULL(selling, 0) = 0
          AND (batch_no IS NULL OR batch_no = '')
          AND (valid_from IS NULL OR valid_from <= %s)
          AND (valid_upto IS NULL OR valid_upto >= %s)
          AND price_list_rate > 0
        ORDER BY COALESCE(valid_from, '1900-01-01') DESC, modified DESC
        LIMIT 1
        """,
        (item_code, today_vn, today_vn),
    )
    if buying_rows and float(buying_rows[0][0] or 0) > 0:
        return float(buying_rows[0][0]), "buying_item_price", None

    if allow_zero_when_unvalued:
        return 0.0, "preserve_zero_valued_bin_on_decrease", None

    return (
        None,
        None,
        _fail(
            422,
            "VALUATION_RATE_REQUIRED",
            f"SKU '{item_code}' tại kho '{warehouse}' chưa có giá vốn có căn cứ trên ERPNext "
            "(Bin / Item / Bảng giá mua); bắt buộc truyền đơn giá nhập > 0 hoặc xác nhận giá vốn 0đ kèm lý do.",
            extra={"item_code": item_code, "warehouse": warehouse},
            do_rollback=do_rollback,
        ),
    )


# ==============================================================================
# 1. Tra cứu 3 chỉ số tồn kho chuẩn & trạng thái Stock Hold (TK-12, INV-11, INV-14)
# ==============================================================================


@frappe.whitelist(methods=["GET", "POST"])
def get_sellable_stock(
    item_code: str | None = None,
    warehouse: str | None = None,
    payload: Any = None,
    **kwargs: Any,
) -> dict[str, Any]:
    """Đọc 3 chỉ số tồn chuẩn (`actual_qty`, `reserved_stock`, `available_for_sale`) + Stock Hold.

    Chống hỏng im lặng (fail-closed):
    - Nếu thiếu mã, SKU không tồn tại hoặc kho không tồn tại / là kho nhóm -> trả lỗi 404/422 tường minh,
      TUYỆT ĐỐI không trả `0` giả tạo.
    - Nếu phát hiện `Bin.reserved_stock` lệch khỏi tổng `Stock Reservation Entry` đang hiệu lực -> trả 500
      `STOCK_RESERVATION_DRIFT_DETECTED` để cảnh báo đối soát ngay lập tức.
    - Nếu truy vấn kho hàng hỏng (`WH_DAMAGED`) -> luôn trả `available_for_sale = 0, sellable = False`
      (`INV-11`: hàng hỏng tuyệt đối không tính vào tồn bán được).
    - Phân biệt tường minh `OUT_OF_STOCK` vs `ON_STOCK_HOLD` (`INV-14`).
    """
    require_rpc_caller()
    begin_fresh_tx()

    data = _extract_payload(payload, **kwargs)
    code = str(item_code if item_code is not None else data.get("item_code") or "").strip()
    wh_arg = str(warehouse if warehouse is not None else data.get("warehouse") or "").strip()

    item_row, item_err = _fetch_stock_item(code)
    if item_err is not None or item_row is None:
        return item_err  # type: ignore[return-value]

    configured_whs = resolve_configured_warehouses(data.get("company"))
    target_wh = wh_arg or str(configured_whs.get("WH_MAIN") or "").strip()
    if not target_wh:
        return _fail(
            422,
            "WAREHOUSE_NOT_CONFIGURED",
            "Chưa cấu hình kho bán hàng WH_MAIN và không truyền tham số warehouse.",
            do_rollback=False,
        )

    wh_row, wh_err = _fetch_leaf_warehouse(target_wh)
    if wh_err is not None or wh_row is None:
        return wh_err  # type: ignore[return-value]

    bin_row = frappe.db.get_value(
        "Bin",
        {"item_code": code, "warehouse": target_wh},
        ["actual_qty", "reserved_qty", "reserved_stock"],
        as_dict=True,
    ) or {"actual_qty": 0.0, "reserved_qty": 0.0, "reserved_stock": 0.0}

    active_sre = float(
        frappe.db.sql(
            """
            SELECT COALESCE(SUM(reserved_qty - delivered_qty), 0)
            FROM `tabStock Reservation Entry`
            WHERE item_code = %s AND warehouse = %s
              AND docstatus = 1 AND status NOT IN ('Delivered', 'Cancelled')
            """,
            (code, target_wh),
        )[0][0]
        or 0.0
    )
    actual_qty = float(bin_row.get("actual_qty") or 0.0)
    bin_reserved_stock = float(bin_row.get("reserved_stock") or 0.0)
    if abs(bin_reserved_stock - active_sre) > 1e-6:
        return _fail(
            500,
            "STOCK_RESERVATION_DRIFT_DETECTED",
            f"Phát hiện lệch giữ hàng giữa Bin ({bin_reserved_stock}) và SRE ({active_sre}) tại ({code}, {target_wh}).",
            extra={
                "item_code": code,
                "warehouse": target_wh,
                "bin_reserved_stock": bin_reserved_stock,
                "active_sre_qty": active_sre,
            },
            do_rollback=False,
        )

    hold_rows = frappe.db.sql(
        f"""
        SELECT status, latest_event_name, counted_qty, reserved_at_detection,
               released_by, released_at, release_note
        FROM `{TABLE_STOCK_HOLD}`
        WHERE item_code = %s AND warehouse = %s
        LIMIT 1
        """,
        (code, target_wh),
        as_dict=True,
    )
    hold_row = hold_rows[0] if hold_rows else None
    hold_active = bool(hold_row and hold_row.get("status") == "ACTIVE")
    is_damaged = _is_damaged_warehouse(wh_row, configured_whs)
    item_disabled = bool(int(item_row.get("disabled") or 0) == 1 or int(item_row.get("is_sales_item") or 0) == 0)

    raw_available = max(0.0, actual_qty - active_sre)
    if is_damaged:
        stock_state = "DAMAGED_WAREHOUSE_NOT_SELLABLE"
        available_for_sale = 0.0
        sellable = False
    elif hold_active:
        stock_state = "ON_STOCK_HOLD"
        available_for_sale = 0.0
        sellable = False
    elif item_disabled:
        stock_state = "ITEM_DISABLED"
        available_for_sale = 0.0
        sellable = False
    elif raw_available <= 0.0:
        stock_state = "OUT_OF_STOCK"
        available_for_sale = 0.0
        sellable = False
    else:
        stock_state = "IN_STOCK"
        available_for_sale = raw_available
        sellable = True

    return {
        "ok": True,
        "item_code": code,
        "warehouse": target_wh,
        "actual_qty": actual_qty,
        "reserved_stock": active_sre,
        "available_for_sale": available_for_sale,
        "available": available_for_sale,
        "sellable": sellable,
        "stock_state": stock_state,
        "is_damaged_warehouse": is_damaged,
        "item_disabled": item_disabled,
        "hold_active": hold_active,
        "hold_reason": "stock_discrepancy" if hold_active else None,
        "hold_event_name": hold_row.get("latest_event_name") if (hold_active and hold_row) else None,
    }


# ==============================================================================
# 2. Nhập / Xuất / Chuyển kho nguyên tử có kiểm soát (TK-04, TK-13, INV-04, INV-11, INV-13)
# ==============================================================================


@frappe.whitelist(methods=["POST"])
def post_stock_entry_atomic(payload: Any = None, **kwargs: Any) -> dict[str, Any]:
    """Tạo & Submit `Stock Entry` chuẩn ERPNext dưới khóa `tabItem -> tabBin -> tabCSKH Stock Hold`."""
    require_rpc_caller()
    data = _extract_payload(payload, **kwargs)

    idem_key = str(data.get("idempotency_key") or "").strip()
    if not idem_key:
        return _fail(422, "MISSING_IDEMPOTENCY_KEY", "Thiếu idempotency_key bắt buộc.", do_rollback=False)

    purpose = str(data.get("stock_entry_type") or "").strip()
    if purpose not in SUPPORTED_STOCK_ENTRY_TYPES:
        return _fail(
            422,
            "UNSUPPORTED_STOCK_ENTRY_TYPE",
            f"Loại phiếu kho '{purpose}' không được hỗ trợ (chỉ hỗ trợ {sorted(SUPPORTED_STOCK_ENTRY_TYPES)}).",
            do_rollback=False,
        )

    if (
        data.get("is_return_goods") is True
        or data.get("return_request_id")
        or data.get("original_delivery_note")
    ):
        return _fail(
            422,
            "RETURN_GOODS_VIA_STOCK_ENTRY_FORBIDDEN",
            "Không dùng phiếu kho thông thường để nhập hàng hoàn của đơn đã giao; bắt buộc đi qua return_goods_atomic.",
            do_rollback=False,
        )

    try:
        items = _as_list(data.get("items"))
    except Exception as exc:  # noqa: BLE001
        return _fail(422, "INVALID_ITEMS_PAYLOAD", str(exc), do_rollback=False)
    if not items:
        return _fail(422, "EMPTY_STOCK_ITEMS", "Danh sách dòng hàng phiếu kho không được trống.", do_rollback=False)

    try:
        company = resolve_company(data.get("company"))
    except frappe.DoesNotExistError as exc:
        return _fail(404, "COMPANY_NOT_FOUND", str(exc), do_rollback=False)
    except frappe.ValidationError as exc:
        return _fail(422, "COMPANY_REQUIRED", str(exc), do_rollback=False)

    configured_whs = resolve_configured_warehouses(company)
    wh_damaged = configured_whs.get("WH_DAMAGED")
    wh_main = configured_whs.get("WH_MAIN")

    top_allow_zero_val = bool(data.get("allow_zero_valuation") is True)
    top_zero_val_reason = str(data.get("zero_valuation_reason") or "").strip()

    # Kiểm tra đầu vào chặt trước khi mở khóa giao dịch
    normalized_items: list[dict[str, Any]] = []
    bin_pairs: list[tuple[str, str]] = []
    for raw_it in items:
        if not isinstance(raw_it, dict):
            return _fail(422, "INVALID_ITEM_ROW", "Mỗi dòng hàng phải là JSON object.", do_rollback=False)
        ic = str(raw_it.get("item_code") or "").strip()
        _, item_err = _fetch_stock_item(ic)
        if item_err is not None:
            return item_err

        qty_int, qty_err = _parse_strict_int_qty(
            raw_it.get("qty"),
            allow_zero=False,
            error_code="INVALID_STOCK_QTY",
            label=f"qty của '{ic}'",
            do_rollback=False,
        )
        if qty_err is not None or qty_int is None:
            return qty_err  # type: ignore[return-value]
        qty = float(qty_int)

        s_wh = str(raw_it.get("s_warehouse") or "").strip()
        t_wh = str(raw_it.get("t_warehouse") or "").strip()
        if purpose == "Material Receipt":
            if not t_wh or s_wh:
                return _fail(
                    422,
                    "INVALID_WAREHOUSE_FOR_RECEIPT",
                    "Material Receipt bắt buộc có t_warehouse và không có s_warehouse.",
                    do_rollback=False,
                )
        elif purpose == "Material Issue":
            if not s_wh or t_wh:
                return _fail(
                    422,
                    "INVALID_WAREHOUSE_FOR_ISSUE",
                    "Material Issue bắt buộc có s_warehouse và không có t_warehouse.",
                    do_rollback=False,
                )
        elif purpose == "Material Transfer":
            if not s_wh or not t_wh or s_wh == t_wh:
                return _fail(
                    422,
                    "INVALID_WAREHOUSE_FOR_TRANSFER",
                    "Material Transfer bắt buộc có cả s_warehouse và t_warehouse khác nhau.",
                    do_rollback=False,
                )

        if s_wh:
            _, s_err = _fetch_leaf_warehouse(s_wh, company=company)
            if s_err is not None:
                return s_err
            bin_pairs.append((ic, s_wh))
        if t_wh:
            _, t_err = _fetch_leaf_warehouse(t_wh, company=company)
            if t_err is not None:
                return t_err
            bin_pairs.append((ic, t_wh))

        # INV-11: Tuyệt đối cấm chuyển trực tiếp hàng từ kho hư hỏng WH_DAMAGED sang kho bán được WH_MAIN
        # hoặc nhập mới hàng bán vào kho hư hỏng WH_DAMAGED qua Material Receipt thông thường.
        if wh_damaged and t_wh == wh_damaged and purpose == "Material Receipt":
            return _fail(
                422,
                "DIRECT_RECEIPT_TO_DAMAGED_FORBIDDEN",
                "Không nhập mới hàng mua vào kho hư hỏng WH_DAMAGED; hàng hoàn hỏng phải đi qua return_goods_atomic.",
                do_rollback=False,
            )
        if wh_damaged and s_wh == wh_damaged and (not wh_main or t_wh == wh_main or purpose == "Material Transfer"):
            return _fail(
                422,
                "DAMAGED_TO_SELLABLE_TRANSFER_FORBIDDEN",
                "Hàng trong kho hư hỏng WH_DAMAGED tuyệt đối không được chuyển sang kho bán được (INV-11).",
                do_rollback=False,
            )

        line_allow_zero = bool(raw_it.get("allow_zero_valuation") is True or top_allow_zero_val)
        line_zero_reason = str(raw_it.get("zero_valuation_reason") or top_zero_val_reason or "").strip()
        raw_basic_rate = raw_it.get("basic_rate")
        if raw_basic_rate is not None and str(raw_basic_rate).strip() != "":
            if isinstance(raw_basic_rate, bool):
                return _fail(422, "INVALID_VALUATION_RATE", f"basic_rate không hợp lệ cho '{ic}'.", do_rollback=False)
            try:
                parsed_rate = float(raw_basic_rate)
            except (TypeError, ValueError):
                return _fail(422, "INVALID_VALUATION_RATE", f"basic_rate không hợp lệ cho '{ic}'.", do_rollback=False)
            if not math.isfinite(parsed_rate) or parsed_rate < 0:
                return _fail(422, "INVALID_VALUATION_RATE", f"basic_rate không được âm cho '{ic}'.", do_rollback=False)
            if parsed_rate == 0.0 and not line_allow_zero:
                return _fail(
                    422,
                    "ZERO_VALUATION_REQUIRES_REASON",
                    f"basic_rate=0 cho '{ic}' chỉ hợp lệ khi bật allow_zero_valuation=True kèm lý do tối thiểu 5 ký tự.",
                    do_rollback=False,
                )
        else:
            parsed_rate = None

        normalized_items.append(
            {
                "item_code": ic,
                "qty": qty,
                "qty_int": qty_int,
                "s_warehouse": s_wh or None,
                "t_warehouse": t_wh or None,
                "basic_rate": parsed_rate,
                "allow_zero_valuation": line_allow_zero,
                "zero_valuation_reason": line_zero_reason,
            }
        )

    remarks = str(data.get("remarks") or "CSKH Controlled Stock Entry").strip()
    server_hash = compute_request_hash(data)
    mismatch_client = _verify_client_hash_if_present(data, server_hash)
    if mismatch_client:
        return mismatch_client

    def _tx(_attempt: int) -> dict[str, Any]:
        begin_fresh_tx()

        slot_state, replay_resp = acquire_idempotency_slot(idem_key, "stock_entry", server_hash)
        if slot_state == "MISMATCH":
            return _fail(409, "IDEMPOTENCY_PAYLOAD_MISMATCH", f"Key '{idem_key}' đã dùng với payload khác.")
        if slot_state == "REPLAY":
            frappe.db.rollback()
            out = dict(replay_resp or {})
            out["idempotent_replay"] = True
            return out

        bins_state, holds_state = lock_bins_and_holds(bin_pairs)

        # Kiểm tra cứng mọi dòng xuất kho: không đang bị Stock Hold và không xâm phạm lượng đang giữ SRE
        out_by_pair: dict[tuple[str, str], float] = {}
        for it in normalized_items:
            if it["s_warehouse"]:
                pair = (str(it["item_code"]), str(it["s_warehouse"]))
                out_by_pair[pair] = out_by_pair.get(pair, 0.0) + float(it["qty"])

        for pair, qty_out in out_by_pair.items():
            h = holds_state.get(pair)
            if h and h.get("status") == "ACTIVE":
                return _fail(
                    409,
                    "SKU_ON_STOCK_DISCREPANCY_HOLD",
                    f"SKU '{pair[0]}' tại kho '{pair[1]}' đang bị khóa kiểm kê (Stock Hold), cấm xuất/chuyển kho thường.",
                    extra={
                        "item_code": pair[0],
                        "warehouse": pair[1],
                        "hold_event_name": h.get("latest_event_name"),
                    },
                )
            b = bins_state[pair]
            actual = float(b["actual_qty"] or 0.0)
            active_sre = float(b["active_sre_qty"] or 0.0)
            avail = actual - active_sre
            if avail + 1e-6 < qty_out:
                return _fail(
                    417,
                    "INSUFFICIENT_UNRESERVED_STOCK",
                    f"Xuất kho vượt tồn chưa giữ cho '{pair[0]}' tại '{pair[1]}' ({avail} < {qty_out}).",
                    extra={
                        "item_code": pair[0],
                        "warehouse": pair[1],
                        "actual_qty": actual,
                        "reserved_stock": active_sre,
                        "available_for_sale": max(0.0, avail),
                        "requested_qty": qty_out,
                    },
                )

        # D-INV-05: Với Material Receipt, xác thực đơn giá vốn có căn cứ cho TẤT CẢ dòng dưới khóa Bin;
        # nếu bất kỳ dòng nào thiếu giá vốn có căn cứ -> rollback nguyên tử toàn bộ phiếu nhập kho.
        resolved_receipt_rates: list[dict[str, Any]] = []
        zero_val_notes: list[str] = []
        if purpose == "Material Receipt":
            for it in normalized_items:
                rate_val, rate_src, rate_err = _resolve_grounded_valuation_rate(
                    str(it["item_code"]),
                    str(it["t_warehouse"]),
                    explicit_rate=it["basic_rate"],
                    allow_zero_valuation=bool(it["allow_zero_valuation"]),
                    zero_valuation_reason=str(it["zero_valuation_reason"] or ""),
                    do_rollback=True,
                )
                if rate_err is not None or rate_val is None or rate_src is None:
                    return rate_err  # type: ignore[return-value]
                resolved_receipt_rates.append(
                    {
                        "item_code": it["item_code"],
                        "warehouse": it["t_warehouse"],
                        "qty": it["qty_int"],
                        "valuation_rate": rate_val,
                        "valuation_source": rate_src,
                        "zero_valuation_reason": it["zero_valuation_reason"] if rate_val == 0.0 else None,
                    }
                )
                if rate_val == 0.0 and it["zero_valuation_reason"]:
                    zero_val_notes.append(f"{it['item_code']}:0đ({it['zero_valuation_reason']})")

        final_remarks = remarks
        if zero_val_notes:
            final_remarks = f"{remarks} [ZERO_VALUATION_AUDIT: {'; '.join(zero_val_notes)}]"[:500]

        try:
            with authorized_rpc_context("post_stock_entry", locked_bins=set(bins_state.keys())):
                with elevated_internal_erp_call():
                    se = frappe.new_doc("Stock Entry")
                    se.stock_entry_type = purpose
                    se.company = company
                    se.remarks = final_remarks
                    for idx_it, it in enumerate(normalized_items):
                        row: dict[str, Any] = {"item_code": it["item_code"], "qty": it["qty"]}
                        if it["s_warehouse"]:
                            row["s_warehouse"] = it["s_warehouse"]
                        if it["t_warehouse"]:
                            row["t_warehouse"] = it["t_warehouse"]
                        eff_rate = (
                            resolved_receipt_rates[idx_it]["valuation_rate"]
                            if purpose == "Material Receipt"
                            else it["basic_rate"]
                        )
                        if eff_rate is not None:
                            row["basic_rate"] = eff_rate
                            if eff_rate == 0:
                                row["allow_zero_valuation_rate"] = 1
                        se.append("items", row)
                    se.flags.ignore_permissions = True
                    se.insert(ignore_permissions=True)
                    se.submit()
        except frappe.ValidationError as exc:
            return _fail(422, "STOCK_ENTRY_VALIDATION_FAILED", str(exc))

        sync_locked_bins_reserved_stock(bins_state.keys())
        updated_bins: list[dict[str, Any]] = []
        for ic, wh in sorted(set(bin_pairs)):
            b_rows = frappe.db.sql(
                """
                SELECT actual_qty, reserved_stock, valuation_rate
                FROM `tabBin`
                WHERE item_code = %s AND warehouse = %s
                FOR UPDATE
                """,
                (ic, wh),
                as_dict=True,
            )
            b_after = b_rows[0] if b_rows else {"actual_qty": 0.0, "reserved_stock": 0.0, "valuation_rate": 0.0}
            act = float(b_after["actual_qty"] or 0.0)
            res_st = float(b_after["reserved_stock"] or 0.0)
            hold_still_active = bool((holds_state.get((ic, wh)) or {}).get("status") == "ACTIVE")
            updated_bins.append(
                {
                    "item_code": ic,
                    "warehouse": wh,
                    "actual_qty": act,
                    "reserved_stock": res_st,
                    "available_for_sale": 0.0 if hold_still_active else max(0.0, act - res_st),
                    "valuation_rate": float(b_after.get("valuation_rate") or 0.0),
                    "hold_active": hold_still_active,
                }
            )

        resp = {
            "ok": True,
            "stock_entry": se.name,
            "stock_entry_type": purpose,
            "company": company,
            "bins": updated_bins,
            "valuation_details": resolved_receipt_rates,
            "idempotent_replay": False,
        }
        finalize_idempotency_slot(idem_key, "Stock Entry", se.name, resp)
        frappe.db.commit()
        return resp

    return run_with_deadlock_retry(_tx)


# ==============================================================================
# 3. Xuất kho khi bàn giao 100% đơn hàng (OPEN-06, TK-09, VC-20, INV-09, INV-13)
# ==============================================================================


@frappe.whitelist(methods=["POST"])
def deliver_order_atomic(payload: Any = None, **kwargs: Any) -> dict[str, Any]:
    """Lập & Submit `Delivery Note` cho 100% đơn hàng khi có sự kiện bàn giao hợp lệ (OPEN-06 / INV-09)."""
    require_rpc_caller()
    data = _extract_payload(payload, **kwargs)

    idem_key = str(data.get("idempotency_key") or "").strip()
    cskh_order_id = str(data.get("cskh_order_id") or "").strip()
    if not idem_key:
        return _fail(422, "MISSING_IDEMPOTENCY_KEY", "Thiếu idempotency_key bắt buộc.", do_rollback=False)
    if not cskh_order_id:
        return _fail(422, "MISSING_CSKH_ORDER_ID", "Thiếu cskh_order_id bắt buộc.", do_rollback=False)

    # OPEN-06: Cấm xuất kho / bàn giao một phần đơn hàng
    if data.get("partial_items") or data.get("allow_partial"):
        return _fail(
            422,
            "PARTIAL_SHIPMENT_NOT_SUPPORTED",
            "Không hỗ trợ bàn giao hoặc xuất kho một phần đơn hàng (OPEN-06).",
            do_rollback=False,
        )

    # INV-09: Nếu luồng gọi truyền tường minh cờ chưa xác minh bằng chứng bàn giao -> từ chối ngay
    if data.get("handoff_verified") is False:
        return _fail(
            422,
            "HANDOFF_EVIDENCE_REQUIRED",
            "Chưa có bằng chứng bàn giao thực tế, không được trừ tồn kho (TK-09 / INV-09).",
            do_rollback=False,
        )

    expected_revision = data.get("expected_revision")
    server_hash = compute_request_hash(data)
    mismatch_client = _verify_client_hash_if_present(data, server_hash)
    if mismatch_client:
        return mismatch_client

    def _tx(_attempt: int) -> dict[str, Any]:
        begin_fresh_tx()

        slot_state, replay_resp = acquire_idempotency_slot(idem_key, "deliver_order", server_hash)
        if slot_state == "MISMATCH":
            return _fail(409, "IDEMPOTENCY_PAYLOAD_MISMATCH", f"Key '{idem_key}' đã dùng với payload khác.")
        if slot_state == "REPLAY":
            frappe.db.rollback()
            out = dict(replay_resp or {})
            out["idempotent_replay"] = True
            return out

        order_lock = lock_order_record(cskh_order_id)
        if order_lock["status"] == "HANDED_OFF" or order_lock.get("delivery_note"):
            return _fail(
                409,
                "ALREADY_HANDED_OFF",
                f"Đơn '{cskh_order_id}' đã xuất kho qua Delivery Note '{order_lock.get('delivery_note')}'.",
                extra={"delivery_note": order_lock.get("delivery_note")},
            )
        if order_lock["status"] == "CANCELLED":
            return _fail(
                409,
                "ORDER_NOT_CONFIRMED",
                f"Đơn '{cskh_order_id}' đã hủy, không thể bàn giao xuất kho.",
            )

        so_name = order_lock.get("active_sales_order")
        cur_rev = int(order_lock.get("current_revision") or 0)

        # Hỗ trợ an toàn dưới khóa FOR UPDATE cho cả Sales Order đã chốt qua WP-PE-03 lẫn
        # Sales Order precondition hợp lệ (custom_cskh_order_id = cskh_order_id, docstatus = 1) khi lock ở INIT.
        if order_lock["status"] == "INIT" and not so_name:
            so_rows = frappe.db.sql(
                """
                SELECT name, docstatus, per_delivered
                FROM `tabSales Order`
                WHERE custom_cskh_order_id = %s AND docstatus = 1
                ORDER BY creation DESC
                FOR UPDATE
                """,
                (cskh_order_id,),
                as_dict=True,
            )
            if len(so_rows) > 1:
                return _fail(
                    409,
                    "MULTIPLE_ACTIVE_SALES_ORDERS",
                    f"Phát hiện {len(so_rows)} Sales Order đang Submitted cho '{cskh_order_id}'.",
                )
            if not so_rows:
                return _fail(
                    409,
                    "ORDER_NOT_CONFIRMED",
                    f"Đơn '{cskh_order_id}' chưa có Sales Order xác nhận để bàn giao.",
                )
            so_name = str(so_rows[0]["name"])
            cur_rev = max(1, cur_rev)
        elif order_lock["status"] != "CONFIRMED" or not so_name:
            return _fail(
                409,
                "ORDER_NOT_CONFIRMED",
                f"Đơn '{cskh_order_id}' ở trạng thái '{order_lock['status']}', không thể bàn giao.",
            )

        if expected_revision is not None and int(expected_revision) != cur_rev:
            return _fail(
                409,
                "STALE_ORDER_REVISION",
                f"expected_revision={expected_revision} không khớp current_revision={cur_rev}.",
                extra={"current_revision": cur_rev},
            )

        # Khóa tươi Sales Order và kiểm tra cứng chưa từng phát sinh Delivery Note xuất kho nào
        so_lock_rows = frappe.db.sql(
            "SELECT name, docstatus, per_delivered FROM `tabSales Order` WHERE name = %s FOR UPDATE",
            (so_name,),
            as_dict=True,
        )
        if not so_lock_rows or int(so_lock_rows[0]["docstatus"]) != 1:
            return _fail(409, "SALES_ORDER_NOT_SUBMITTED", f"Sales Order '{so_name}' không ở trạng thái Submitted.")

        existing_dns = frappe.db.sql(
            """
            SELECT DISTINCT dn.name
            FROM `tabDelivery Note Item` dni
            INNER JOIN `tabDelivery Note` dn ON dn.name = dni.parent
            WHERE dni.against_sales_order = %s AND dn.docstatus = 1 AND dn.is_return = 0
            """,
            (so_name,),
            as_dict=True,
        )
        if existing_dns or float(so_lock_rows[0]["per_delivered"] or 0) > 0:
            return _fail(
                409,
                "ALREADY_HANDED_OFF",
                f"Sales Order '{so_name}' đã có chứng từ xuất kho trước đó.",
                extra={"existing_delivery_notes": [r["name"] for r in existing_dns]},
            )

        so = frappe.get_doc("Sales Order", so_name)
        bin_pairs = [(str(r.item_code), str(r.warehouse)) for r in so.items]
        bins_state, holds_state = lock_bins_and_holds(bin_pairs)

        # D-INV-01: Chặn tạo mới Delivery Note nếu bất kỳ SKU nào của đơn đang bị khóa kiểm kê (Stock Hold).
        # Replay hợp lệ cùng idempotency_key đã trả về ở acquire_idempotency_slot phía trên.
        held_skus: list[dict[str, Any]] = []
        for pair in sorted(set(bin_pairs)):
            h = holds_state.get(pair)
            if h and h.get("status") == "ACTIVE":
                held_skus.append(
                    {
                        "item_code": pair[0],
                        "warehouse": pair[1],
                        "hold_event_name": h.get("latest_event_name"),
                        "counted_qty": float(h.get("counted_qty") or 0.0),
                        "reserved_at_detection": float(h.get("reserved_at_detection") or 0.0),
                    }
                )
        if held_skus:
            first_held = held_skus[0]
            return _fail(
                409,
                "SKU_ON_STOCK_DISCREPANCY_HOLD",
                f"Đơn '{cskh_order_id}' chứa SKU '{first_held['item_code']}' tại kho '{first_held['warehouse']}' "
                "đang bị khóa kiểm kê (Stock Hold), cấm tạo mới chứng từ xuất kho Delivery Note (D-INV-01).",
                extra={
                    "cskh_order_id": cskh_order_id,
                    "sales_order": so.name,
                    "item_code": first_held["item_code"],
                    "warehouse": first_held["warehouse"],
                    "hold_event_name": first_held["hold_event_name"],
                    "held_skus": held_skus,
                },
            )

        # Xác minh đơn có bật reserve_stock thì phải đang giữ đủ 100% SRE trước khi xuất bàn giao (INV-04)
        expected_so_items = [
            {"item_code": str(r.item_code), "warehouse": str(r.warehouse), "qty": float(r.qty)}
            for r in so.items
        ]
        if int(getattr(so, "reserve_stock", 0) or 0) == 1:
            try:
                verify_full_sre(so.name, expected_so_items)
            except frappe.ValidationError as exc:
                return _fail(409, "SRE_MISSING_BEFORE_HANDOFF", str(exc))

        with authorized_rpc_context("deliver_order", locked_bins=set(bins_state.keys())):
            with elevated_internal_erp_call():
                dn = _core_make_delivery_note(so.name)
                dn.ignore_pricing_rule = 1
                dn.disable_rounded_total = 1
                dn.custom_cskh_order_id = cskh_order_id

                # OPEN-06 & TD-01: Bắt buộc khớp 100% số dòng/số lượng của Sales Order và bảo toàn đơn giá 6dp
                if len(dn.items) != len(so.items):
                    return _fail(
                        409,
                        "PARTIAL_DELIVERY_DETECTED",
                        f"Delivery Note sinh ra {len(dn.items)}/{len(so.items)} dòng hàng (OPEN-06 cấm giao một phần).",
                    )
                so_by_detail = {r.name: r for r in so.items}
                for d_row in dn.items:
                    src = so_by_detail.get(d_row.so_detail)
                    if not src or abs(float(d_row.qty) - float(src.qty)) > 1e-6:
                        return _fail(
                            409,
                            "PARTIAL_DELIVERY_DETECTED",
                            "Số lượng dòng Delivery Note không khớp 100% Sales Order (OPEN-06).",
                        )
                    d_row.price_list_rate = src.price_list_rate
                    d_row.discount_percentage = 0
                    d_row.discount_amount = src.discount_amount
                    d_row.rate = src.rate

                dn.discount_amount = 0
                dn.calculate_taxes_and_totals()
                if abs(float(dn.grand_total) - float(so.grand_total)) > 1e-6:
                    return _fail(
                        422,
                        "VND_DN_MISMATCH",
                        f"Delivery Note grand_total={dn.grand_total} lệch Sales Order grand_total={so.grand_total}.",
                    )

                dn.flags.ignore_permissions = True
                dn.insert(ignore_permissions=True)
                dn.submit()

        # Xác minh toàn bộ SRE của Sales Order đã chuyển sang Delivered (không rò rỉ giữ hàng treo)
        rem_sre = float(
            frappe.db.sql(
                """
                SELECT COALESCE(SUM(reserved_qty - delivered_qty), 0)
                FROM `tabStock Reservation Entry`
                WHERE voucher_type = 'Sales Order' AND voucher_no = %s
                  AND docstatus = 1 AND status NOT IN ('Delivered', 'Cancelled')
                """,
                (so.name,),
            )[0][0]
            or 0.0
        )
        if rem_sre > 1e-6:
            return _fail(
                500,
                "SRE_NOT_CONSUMED_ON_DELIVERY",
                f"Còn {rem_sre} đơn vị SRE chưa giải phóng sau khi submit Delivery Note '{dn.name}'.",
            )

        sync_locked_bins_reserved_stock(bins_state.keys())
        new_rev = cur_rev + 1
        frappe.db.sql(
            f"""
            UPDATE `{TABLE_ORDER_LOCK}`
            SET active_sales_order = %s,
                status = 'HANDED_OFF',
                delivery_note = %s,
                current_revision = %s,
                updated_at = NOW()
            WHERE cskh_order_id = %s
            """,
            (so.name, dn.name, new_rev, cskh_order_id),
        )
        resp = {
            "ok": True,
            "cskh_order_id": cskh_order_id,
            "sales_order": so.name,
            "delivery_note": dn.name,
            "revision": new_rev,
            "dn_grand_total": float(dn.grand_total),
            "idempotent_replay": False,
        }
        finalize_idempotency_slot(idem_key, "Delivery Note", dn.name, resp)
        frappe.db.commit()
        return resp

    return run_with_deadlock_retry(_tx)


# ==============================================================================
# 4. Nhập hàng hoàn sau kiểm tra chất lượng (TI-F05, OPEN-07, TD-01, INV-10, INV-11)
# ==============================================================================


@frappe.whitelist(methods=["POST"])
def return_goods_atomic(payload: Any = None, **kwargs: Any) -> dict[str, Any]:
    """Lập & Submit `Return Delivery Note` (`is_return=1`) tách kho `WH_MAIN` / `WH_DAMAGED` sau kiểm hàng."""
    require_rpc_caller()
    data = _extract_payload(payload, **kwargs)

    idem_key = str(data.get("idempotency_key") or "").strip()
    cskh_order_id = str(data.get("cskh_order_id") or "").strip()
    orig_dn_name = str(data.get("original_delivery_note") or "").strip()
    return_request_id = str(data.get("return_request_id") or "").strip()

    if not idem_key:
        return _fail(422, "MISSING_IDEMPOTENCY_KEY", "Thiếu idempotency_key bắt buộc.", do_rollback=False)
    if not cskh_order_id:
        return _fail(422, "MISSING_CSKH_ORDER_ID", "Thiếu cskh_order_id bắt buộc.", do_rollback=False)
    if not orig_dn_name:
        return _fail(422, "MISSING_ORIGINAL_DN", "Thiếu original_delivery_note bắt buộc.", do_rollback=False)

    # VC-22 / VC-23 / DH-17: Cấm tự động nhập kho từ webhook 'returned' khi nhân viên chưa kiểm tra chất lượng
    if data.get("webhook_auto_return") is True:
        return _fail(
            422,
            "WEBHOOK_AUTO_RETURN_FORBIDDEN",
            "Cấm tự động nhập kho hàng hoàn từ sự kiện webhook khi chưa có biên bản kiểm tra chất lượng (VC-22).",
            do_rollback=False,
        )
    if data.get("inspection_verified") is False:
        return _fail(
            422,
            "RETURN_INSPECTION_REQUIRED",
            "Bắt buộc kiểm tra chất lượng hàng hoàn trước khi nhập kho (DH-17 / VC-23).",
            do_rollback=False,
        )

    try:
        return_lines = _as_list(data.get("return_lines"))
    except Exception as exc:  # noqa: BLE001
        return _fail(422, "INVALID_RETURN_LINES", str(exc), do_rollback=False)
    if not return_lines:
        return _fail(422, "EMPTY_RETURN_LINES", "Danh sách hàng hoàn trống.", do_rollback=False)

    server_hash = compute_request_hash(data)
    mismatch_client = _verify_client_hash_if_present(data, server_hash)
    if mismatch_client:
        return mismatch_client

    def _tx(_attempt: int) -> dict[str, Any]:
        begin_fresh_tx()

        slot_state, replay_resp = acquire_idempotency_slot(idem_key, "return_goods", server_hash)
        if slot_state == "MISMATCH":
            return _fail(409, "IDEMPOTENCY_PAYLOAD_MISMATCH", f"Key '{idem_key}' đã dùng với payload khác.")
        if slot_state == "REPLAY":
            frappe.db.rollback()
            out = dict(replay_resp or {})
            out["idempotent_replay"] = True
            return out

        # Tầng 2: Order Lock
        lock_order_record(cskh_order_id)

        # Tầng 3: Khóa Delivery Note gốc & toàn bộ dòng DN Item gốc theo name ASC (TI-F05 chống đua 2 kho!)
        try:
            orig_dn, orig_dn_items = lock_delivery_note_and_items(orig_dn_name)
        except frappe.DoesNotExistError as exc:
            return _fail(404, "ORIGINAL_DN_NOT_FOUND", str(exc))

        if int(orig_dn["docstatus"]) != 1 or int(orig_dn["is_return"]) == 1:
            return _fail(422, "INVALID_ORIGINAL_DN", f"Delivery Note gốc '{orig_dn_name}' không hợp lệ để trả hàng.")

        configured_whs = resolve_configured_warehouses(str(orig_dn.get("company") or ""))
        wh_main = configured_whs.get("WH_MAIN")
        wh_damaged = configured_whs.get("WH_DAMAGED")
        if not wh_main or not wh_damaged:
            return _fail(500, "RETURN_WAREHOUSES_NOT_CONFIGURED", "Chưa cấu hình đủ kho WH_MAIN và WH_DAMAGED.")

        # Xác thực chất lượng & ánh xạ kho đích chặt cho từng dòng hoàn (INV-11)
        validated_lines: list[dict[str, Any]] = []
        target_pairs: list[tuple[str, str]] = []
        for rl in return_lines:
            if not isinstance(rl, dict):
                return _fail(422, "INVALID_RETURN_LINE", "Mỗi dòng hàng hoàn phải là JSON object.")
            if rl.get("inspected") is False:
                return _fail(422, "RETURN_INSPECTION_REQUIRED", "Tất cả dòng hàng hoàn phải được kiểm tra chất lượng.")
            ic = str(rl.get("item_code") or "").strip()
            q_status = str(rl.get("quality_status") or "").strip().lower()
            target_wh = str(rl.get("target_warehouse") or "").strip()

            if q_status == "uninspected":
                return _fail(422, "RETURN_INSPECTION_REQUIRED", f"SKU '{ic}' chưa phân loại chất lượng đạt/hỏng.")
            if q_status and q_status not in {"good", "damaged"}:
                return _fail(422, "INVALID_QUALITY_STATUS", f"quality_status='{q_status}' không hợp lệ (chỉ good|damaged).")

            if not target_wh:
                if q_status == "good":
                    target_wh = wh_main
                elif q_status == "damaged":
                    target_wh = wh_damaged
                else:
                    return _fail(422, "MISSING_RETURN_WAREHOUSE", f"Thiếu target_warehouse hoặc quality_status cho '{ic}'.")

            if target_wh not in {wh_main, wh_damaged}:
                return _fail(
                    422,
                    "INVALID_RETURN_WAREHOUSE",
                    f"Kho nhận hàng hoàn '{target_wh}' không hợp lệ (chỉ cho phép '{wh_main}' hoặc '{wh_damaged}').",
                )
            if q_status == "damaged" and target_wh != wh_damaged:
                return _fail(
                    422,
                    "DAMAGED_ITEM_TO_SELLABLE_FORBIDDEN",
                    f"Hàng hỏng của '{ic}' bắt buộc nhập vào '{wh_damaged}', cấm nhập vào kho bán được (INV-11).",
                )
            if q_status == "good" and target_wh != wh_main:
                return _fail(
                    422,
                    "GOOD_ITEM_WAREHOUSE_MISMATCH",
                    f"Hàng đạt chuẩn của '{ic}' phải nhập vào '{wh_main}', không nhập nhầm sang '{target_wh}'.",
                )

            inferred_quality = q_status or ("good" if target_wh == wh_main else "damaged")
            qty_int, qty_err = _parse_strict_int_qty(
                rl.get("qty"),
                allow_zero=False,
                error_code="INVALID_RETURN_QTY",
                label=f"qty hoàn của '{ic}'",
                do_rollback=True,
            )
            if qty_err is not None or qty_int is None:
                return qty_err  # type: ignore[return-value]

            validated_lines.append(
                {
                    "item_code": ic,
                    "qty": qty_int,
                    "target_warehouse": target_wh,
                    "quality_status": inferred_quality,
                    "dn_detail": str(rl.get("dn_detail") or "").strip() or None,
                }
            )
            target_pairs.append((ic, target_wh))

        # Tầng 4 & 5: Khóa tabItem -> tabBin tất cả kho đích (WH_MAIN & WH_DAMAGED) theo thứ tự tăng dần
        bins_state, _ = lock_bins_and_holds(target_pairs)

        # Đọc tổng số lượng đã hoàn trước đó trên mọi Return DN đã Submit của Delivery Note gốc
        prev_ret_rows = frappe.db.sql(
            """
            SELECT rdi.dn_detail, COALESCE(SUM(ABS(rdi.qty)), 0) AS returned_qty
            FROM `tabDelivery Note Item` rdi
            INNER JOIN `tabDelivery Note` rdn ON rdn.name = rdi.parent
            WHERE rdn.return_against = %s AND rdn.is_return = 1 AND rdn.docstatus = 1
            GROUP BY rdi.dn_detail
            """,
            (orig_dn_name,),
            as_dict=True,
        )
        returned_by_detail: dict[str, int] = {}
        for pr in prev_ret_rows:
            if pr.get("dn_detail"):
                key = str(pr["dn_detail"])
                returned_by_detail[key] = returned_by_detail.get(key, 0) + int(round(float(pr["returned_qty"] or 0)))

        dn_item_by_detail: dict[str, dict[str, Any]] = {str(r["name"]): r for r in orig_dn_items}
        dn_item_by_code: dict[str, dict[str, Any]] = {str(r["item_code"]): r for r in orig_dn_items}

        running_returned: dict[str, int] = dict(returned_by_detail)
        prepared_rows: list[dict[str, Any]] = []
        total_refund_suggested_vnd = 0

        for vl in validated_lines:
            ic = vl["item_code"]
            qty = vl["qty"]
            wh = vl["target_warehouse"]
            src = dn_item_by_detail.get(vl["dn_detail"]) if vl["dn_detail"] else dn_item_by_code.get(ic)
            if not src or str(src["item_code"]) != ic:
                return _fail(
                    422,
                    "ITEM_NOT_IN_ORIGINAL_DN",
                    f"SKU '{ic}' không thuộc Delivery Note gốc '{orig_dn_name}'.",
                )
            dn_detail = str(src["name"])
            delivered_qty = int(round(float(src["qty"])))
            already = running_returned.get(dn_detail, 0)
            if already + qty > delivered_qty:
                return _fail(
                    422,
                    "OVER_RETURN_QTY",
                    f"SKU '{ic}' nhập hoàn vượt số lượng đã bàn giao ({already} + {qty} > {delivered_qty}).",
                    extra={
                        "item_code": ic,
                        "already_returned": already,
                        "requested": qty,
                        "delivered_qty": delivered_qty,
                    },
                )

            net_line_vnd = int(round(float(src["net_amount"])))
            refund_vnd = compute_partial_return_refund_vnd(net_line_vnd, delivered_qty, already, qty)
            # TD-01: Bảo toàn nguyên đơn giá 6dp gốc (orig_rate) trên Return DN để tương thích
            # validate_returned_items() của ERPNext 15.120.0; tiền hoàn thực tế dùng suggested_refund_vnd nguyên VND.
            orig_rate = float(src["rate"])
            running_returned[dn_detail] = already + qty
            total_refund_suggested_vnd += refund_vnd
            prepared_rows.append(
                {
                    "item_code": ic,
                    "qty": -qty,
                    "returned_qty": qty,
                    "warehouse": wh,
                    "quality_status": vl["quality_status"],
                    "dn_detail": dn_detail,
                    "against_sales_order": src["against_sales_order"],
                    "so_detail": src["so_detail"],
                    "rate": orig_rate,
                    "refund_vnd": refund_vnd,
                }
            )

        with authorized_rpc_context("return_goods", locked_bins=set(bins_state.keys())):
            with elevated_internal_erp_call():
                rdn = _core_make_sales_return(orig_dn_name)
                rdn.custom_cskh_order_id = cskh_order_id
                if return_request_id:
                    rdn.custom_cskh_return_request_id = return_request_id

                tmpl_by_detail = {str(r.dn_detail): r.as_dict() for r in rdn.items if getattr(r, "dn_detail", None)}
                tmpl_by_item = {str(r.item_code): r.as_dict() for r in rdn.items}
                rdn.items = []
                for pr in prepared_rows:
                    base_tmpl = tmpl_by_detail.get(pr["dn_detail"]) or tmpl_by_item.get(pr["item_code"])
                    if not base_tmpl:
                        return _fail(422, "RETURN_TEMPLATE_MISSING", f"Không tạo được dòng hoàn cho '{pr['item_code']}'.")
                    base = dict(base_tmpl)
                    for k in ("name", "idx", "parent", "parentfield", "parenttype", "creation", "modified"):
                        base.pop(k, None)
                    base["qty"] = pr["qty"]
                    base["stock_qty"] = pr["qty"]
                    base["warehouse"] = pr["warehouse"]
                    base["dn_detail"] = pr["dn_detail"]
                    base["against_sales_order"] = pr["against_sales_order"]
                    base["so_detail"] = pr["so_detail"]
                    base["price_list_rate"] = pr["rate"]
                    base["discount_percentage"] = 0
                    base["discount_amount"] = 0
                    base["rate"] = pr["rate"]
                    rdn.append("items", base)

                rdn.ignore_pricing_rule = 1
                rdn.disable_rounded_total = 1
                rdn.discount_amount = 0
                rdn.calculate_taxes_and_totals()

                # Cho phép sai số <= 1đ/dòng trên chứng từ ERPNext khi chia lẻ 6dp (tổng các đợt hoàn vẫn khớp 0đ),
                # đồng thời trả suggested_refund_vnd nguyên VND chính xác tuyệt đối theo OPEN-07.
                if abs(float(rdn.grand_total) - float(-total_refund_suggested_vnd)) > len(prepared_rows):
                    return _fail(
                        422,
                        "VND_RETURN_MISMATCH",
                        f"Return DN grand_total={rdn.grand_total} lệch quá ngưỡng so với {-total_refund_suggested_vnd}.",
                    )

                rdn.flags.ignore_permissions = True
                rdn.insert(ignore_permissions=True)
                rdn.submit()

        sync_locked_bins_reserved_stock(bins_state.keys())
        resp = {
            "ok": True,
            "cskh_order_id": cskh_order_id,
            "return_request_id": return_request_id or None,
            "original_delivery_note": orig_dn_name,
            "return_delivery_note": rdn.name,
            "return_grand_total": float(rdn.grand_total),
            "suggested_refund_vnd": total_refund_suggested_vnd,
            "refund_status": "NOT_REFUNDED_YET",
            "refund_auto_marked": False,
            "lines": prepared_rows,
            "idempotent_replay": False,
        }
        finalize_idempotency_slot(idem_key, "Delivery Note", rdn.name, resp)
        frappe.db.commit()
        return resp

    return run_with_deadlock_retry(_tx)


# ==============================================================================
# 5. Kiểm kê kho & Khóa bán bền vững Stock Hold (OPEN-04, TI-F06, TK-06, INV-14)
# ==============================================================================


@frappe.whitelist(methods=["POST"])
def reconcile_stock_controlled(payload: Any = None, **kwargs: Any) -> dict[str, Any]:
    """Kiểm kê điều chỉnh tồn kho an toàn với 3 nhánh (SRE=0 / counted >= SRE / counted < SRE).

    Đặc biệt ở Nhánh C (`counted_qty < active_sre` — `OPEN-04`, `TI-F06`, `INV-14`):
    - Ghi nhận `CSKH Stock Discrepancy Event` + bật `tabCSKH Stock Hold (status='ACTIVE')`.
    - TUYỆT ĐỐI KHÔNG tự động hủy `Sales Order` đang giữ hàng.
    - Chốt `finalize_idempotency_slot` và `frappe.db.commit()` bền vững TRƯỚC KHI đặt HTTP `409`
      (`tx_committed=True, tx_rolled_back=False`), tách biệt rõ với phản hồi `409` do xung đột rollback.
    """
    api_caller = require_rpc_caller()
    data = _extract_payload(payload, **kwargs)

    idem_key = str(data.get("idempotency_key") or "").strip()
    item_code = str(data.get("item_code") or "").strip()
    warehouse = str(data.get("warehouse") or "").strip()
    cskh_actor = str(data.get("cskh_actor") or "").strip()
    audit_actor = f"{cskh_actor} ({api_caller})" if cskh_actor else api_caller

    if not idem_key:
        return _fail(422, "MISSING_IDEMPOTENCY_KEY", "Thiếu idempotency_key bắt buộc.", do_rollback=False)

    _, item_err = _fetch_stock_item(item_code)
    if item_err is not None:
        return item_err

    try:
        company = resolve_company(data.get("company"))
    except frappe.DoesNotExistError as exc:
        return _fail(404, "COMPANY_NOT_FOUND", str(exc), do_rollback=False)
    except frappe.ValidationError as exc:
        return _fail(422, "COMPANY_REQUIRED", str(exc), do_rollback=False)

    _, wh_err = _fetch_leaf_warehouse(warehouse, company=company)
    if wh_err is not None:
        return wh_err

    if data.get("counted_qty") is None or str(data.get("counted_qty")).strip() == "":
        return _fail(422, "MISSING_COUNTED_QTY", "Thiếu số lượng kiểm kê thực tế (counted_qty).", do_rollback=False)
    counted_int, counted_err = _parse_strict_int_qty(
        data.get("counted_qty"),
        allow_zero=True,
        error_code="INVALID_COUNTED_QTY",
        negative_error_code="NEGATIVE_COUNTED_QTY",
        label="counted_qty",
        do_rollback=False,
    )
    if counted_err is not None or counted_int is None:
        return counted_err  # type: ignore[return-value]
    counted_qty = float(counted_int)

    allow_zero_val = bool(data.get("allow_zero_valuation") is True)
    zero_val_reason = str(data.get("zero_valuation_reason") or "").strip()
    raw_val_rate = data.get("valuation_rate")
    if raw_val_rate is not None and str(raw_val_rate).strip() != "":
        _, _, pre_val_err = _resolve_grounded_valuation_rate(
            item_code,
            warehouse,
            explicit_rate=raw_val_rate,
            allow_zero_valuation=allow_zero_val,
            zero_valuation_reason=zero_val_reason,
            do_rollback=False,
        )
        if pre_val_err is not None:
            return pre_val_err
    elif allow_zero_val and len(zero_val_reason) < 5:
        return _fail(
            422,
            "ZERO_VALUATION_REQUIRES_REASON",
            "Xác nhận giá vốn 0đ khi kiểm kê bắt buộc kèm lý do tối thiểu 5 ký tự.",
            do_rollback=False,
        )
    stocktake_reason = str(data.get("reason") or data.get("remarks") or "").strip()

    server_hash = compute_request_hash(data)
    mismatch_client = _verify_client_hash_if_present(data, server_hash)
    if mismatch_client:
        return mismatch_client

    def _tx(_attempt: int) -> dict[str, Any]:
        begin_fresh_tx()

        slot_state, replay_resp = acquire_idempotency_slot(idem_key, "reconcile_stock", server_hash)
        if slot_state == "MISMATCH":
            return _fail(409, "IDEMPOTENCY_PAYLOAD_MISMATCH", f"Key '{idem_key}' đã dùng với payload khác.")
        if slot_state == "REPLAY":
            frappe.db.rollback()
            out = dict(replay_resp or {})
            out["idempotent_replay"] = True
            if not out.get("ok") and out.get("error_code") == "STOCKTAKE_BELOW_RESERVED_HOLD_APPLIED":
                frappe.local.response["http_status_code"] = 409
            return out

        bins_state, _ = lock_bins_and_holds([(item_code, warehouse)])
        b = bins_state[(item_code, warehouse)]
        actual_qty = float(b["actual_qty"] or 0.0)
        active_sre = float(b["active_sre_qty"] or 0.0)

        # Nhánh C (TI-F06 / OPEN-04 / INV-14): counted_qty < active_sre -> COMMIT bền vững sự kiện & HOLD rồi mới trả 409!
        if active_sre > 0 and counted_qty + 1e-6 < active_sre:
            affected = frappe.db.sql(
                """
                SELECT sre.voucher_no AS sales_order,
                       so.custom_cskh_order_id AS cskh_order_id,
                       sre.name AS sre_name,
                       sre.reserved_qty,
                       sre.delivered_qty,
                       sre.status
                FROM `tabStock Reservation Entry` sre
                LEFT JOIN `tabSales Order` so ON so.name = sre.voucher_no
                WHERE sre.item_code = %s AND sre.warehouse = %s
                  AND sre.docstatus = 1 AND sre.status NOT IN ('Delivered', 'Cancelled')
                ORDER BY sre.creation ASC
                """,
                (item_code, warehouse),
                as_dict=True,
            )
            shortage = active_sre - counted_qty

            with authorized_rpc_context("reconcile_stock_discrepancy", locked_bins={(item_code, warehouse)}):
                with elevated_internal_erp_call():
                    ev_doc = frappe.new_doc("CSKH Stock Discrepancy Event")
                    ev_doc.item_code = item_code
                    ev_doc.warehouse = warehouse
                    ev_doc.system_actual_qty = actual_qty
                    ev_doc.reserved_stock = active_sre
                    ev_doc.counted_qty = counted_qty
                    ev_doc.shortage = shortage
                    ev_doc.affected_orders_json = json.dumps(affected, ensure_ascii=False, default=str)
                    ev_doc.actor = audit_actor
                    ev_doc.idempotency_key = idem_key
                    ev_doc.detected_at = now_datetime()
                    ev_doc.flags.ignore_permissions = True
                    ev_doc.insert(ignore_permissions=True)
                    event_name = str(ev_doc.name)

            frappe.db.sql(
                f"""
                INSERT INTO `{TABLE_STOCK_HOLD}`
                    (item_code, warehouse, status, latest_event_name, counted_qty, reserved_at_detection,
                     released_by, released_at, release_note, updated_at)
                VALUES (%s, %s, 'ACTIVE', %s, %s, %s, NULL, NULL, NULL, NOW())
                ON DUPLICATE KEY UPDATE
                    status = 'ACTIVE',
                    latest_event_name = VALUES(latest_event_name),
                    counted_qty = VALUES(counted_qty),
                    reserved_at_detection = VALUES(reserved_at_detection),
                    released_by = NULL,
                    released_at = NULL,
                    release_note = NULL,
                    updated_at = NOW()
                """,
                (item_code, warehouse, event_name, counted_qty, active_sre),
            )
            resp_hold = {
                "ok": False,
                "error_code": "STOCKTAKE_BELOW_RESERVED_HOLD_APPLIED",
                "message": (
                    f"Tồn kiểm kê ({counted_qty}) thấp hơn lượng đang giữ ({active_sre}). "
                    "Đã lưu sự kiện chênh lệch và bật khóa bán SKU bền vững (OPEN-04 / TI-F06)."
                ),
                "tx_committed": True,
                "tx_rolled_back": False,
                "hold_active": True,
                "hold_reason": "stock_discrepancy",
                "event_name": event_name,
                "item_code": item_code,
                "warehouse": warehouse,
                "system_actual_qty": actual_qty,
                "reserved_stock": active_sre,
                "counted_qty": counted_qty,
                "shortage": shortage,
                "affected_sales_orders": affected,
                "orders_auto_cancelled": False,
                "idempotent_replay": False,
            }
            finalize_idempotency_slot(idem_key, "CSKH Stock Discrepancy Event", event_name, resp_hold)
            # QUAN TRỌNG (TI-F06): COMMIT bền vững TRƯỚC khi đặt HTTP 409 để Stock Hold không bị rollback!
            frappe.db.commit()
            frappe.local.response["http_status_code"] = 409
            return resp_hold

        # Nhánh A: Không có SRE (active_sre == 0) -> dùng Stock Reconciliation chuẩn ERPNext (0 tạo voucher nếu delta == 0)
        if active_sre == 0:
            doc_name = None
            val_source = "unchanged_no_movement"
            resolved_val_rate: float | None = None
            if abs(counted_qty - actual_qty) > 1e-6:
                resolved_val_rate, val_source_tmp, val_err = _resolve_grounded_valuation_rate(
                    item_code,
                    warehouse,
                    explicit_rate=raw_val_rate,
                    allow_zero_valuation=allow_zero_val,
                    zero_valuation_reason=zero_val_reason,
                    allow_zero_when_unvalued=bool(counted_qty <= actual_qty and raw_val_rate is None),
                    do_rollback=True,
                )
                if val_err is not None or resolved_val_rate is None:
                    if isinstance(val_err, dict) and val_err.get("error_code") == "VALUATION_RATE_REQUIRED":
                        val_err.update(
                            {
                                "requires_valuation_input": True,
                                "valuation_field": "valuation_rate",
                                "current_actual_qty": int(round(actual_qty)),
                                "counted_qty": counted_int,
                                "positive_delta_qty": max(0, counted_int - int(round(actual_qty))),
                                "cho_phep_tao_khoa_moi": True,
                            }
                        )
                    return val_err  # type: ignore[return-value]
                val_source = str(val_source_tmp)
                with authorized_rpc_context("reconcile_stock_sr", locked_bins={(item_code, warehouse)}):
                    with elevated_internal_erp_call():
                        sr = frappe.new_doc("Stock Reconciliation")
                        sr.company = company
                        sr.purpose = "Stock Reconciliation"
                        sr_row: dict[str, Any] = {
                            "item_code": item_code,
                            "warehouse": warehouse,
                            "qty": counted_qty,
                            "valuation_rate": resolved_val_rate,
                        }
                        if resolved_val_rate == 0.0:
                            sr_row["allow_zero_valuation_rate"] = 1
                        sr.append("items", sr_row)
                        sr.flags.ignore_permissions = True
                        sr.insert(ignore_permissions=True)
                        sr.submit()
                        doc_name = sr.name

            sync_locked_bins_reserved_stock([(item_code, warehouse)])
            snap = _capture_locked_stock_snapshot(item_code, warehouse)
            resp = {
                "ok": True,
                "branch": "stock_reconciliation_native",
                "item_code": item_code,
                "warehouse": warehouse,
                "previous_actual_qty": actual_qty,
                "new_actual_qty": counted_qty,
                "reserved_stock": 0.0,
                "available_for_sale": 0.0 if snap["hold_active"] else counted_qty,
                "delta": counted_qty - actual_qty,
                "erp_doc_type": "Stock Reconciliation" if doc_name else None,
                "erp_doc_name": doc_name,
                "valuation_rate": resolved_val_rate,
                "valuation_source": val_source,
                "stocktake_snapshot": {
                    **snap,
                    "verified_counted_qty": counted_int,
                    "movement_voucher_created": bool(doc_name),
                },
                "idempotent_replay": False,
            }
            finalize_idempotency_slot(idem_key, "Stock Reconciliation" if doc_name else None, doc_name, resp)
            frappe.db.commit()
            return resp

        # Nhánh B: Đang có SRE và counted_qty >= active_sre -> dùng Stock Entry bù phần lệch (0 tạo voucher nếu delta == 0)
        delta = counted_qty - actual_qty
        doc_name = None
        val_source_b = "unchanged_no_movement"
        resolved_val_b: float | None = None
        if abs(delta) > 1e-6:
            se_type = "Material Receipt" if delta > 0 else "Material Issue"
            if delta > 0:
                resolved_val_b, val_src_tmp, val_err_b = _resolve_grounded_valuation_rate(
                    item_code,
                    warehouse,
                    explicit_rate=raw_val_rate,
                    allow_zero_valuation=allow_zero_val,
                    zero_valuation_reason=zero_val_reason,
                    do_rollback=True,
                )
                if val_err_b is not None or resolved_val_b is None:
                    if isinstance(val_err_b, dict) and val_err_b.get("error_code") == "VALUATION_RATE_REQUIRED":
                        val_err_b.update(
                            {
                                "requires_valuation_input": True,
                                "valuation_field": "valuation_rate",
                                "current_actual_qty": int(round(actual_qty)),
                                "counted_qty": counted_int,
                                "positive_delta_qty": max(0, counted_int - int(round(actual_qty))),
                                "cho_phep_tao_khoa_moi": True,
                            }
                        )
                    return val_err_b  # type: ignore[return-value]
                val_source_b = str(val_src_tmp)
            else:
                val_source_b = "material_issue_fifo"
            remark_suffix = f" — {stocktake_reason}" if stocktake_reason else ""
            with authorized_rpc_context("reconcile_stock_se_delta", locked_bins={(item_code, warehouse)}):
                with elevated_internal_erp_call():
                    se = frappe.new_doc("Stock Entry")
                    se.stock_entry_type = se_type
                    se.company = company
                    se.remarks = f"Kiểm kê kho CSKH (counted={counted_int}, reserved={active_sre}){remark_suffix}"[:500]
                    row: dict[str, Any] = {"item_code": item_code, "qty": abs(delta)}
                    if delta > 0:
                        row["t_warehouse"] = warehouse
                        row["basic_rate"] = resolved_val_b
                        if resolved_val_b == 0.0:
                            row["allow_zero_valuation_rate"] = 1
                    else:
                        row["s_warehouse"] = warehouse
                    se.append("items", row)
                    se.flags.ignore_permissions = True
                    se.insert(ignore_permissions=True)
                    se.submit()
                    doc_name = se.name

        sync_locked_bins_reserved_stock([(item_code, warehouse)])
        snap_b = _capture_locked_stock_snapshot(item_code, warehouse)
        resp = {
            "ok": True,
            "branch": "stock_entry_compensating_delta",
            "item_code": item_code,
            "warehouse": warehouse,
            "previous_actual_qty": actual_qty,
            "new_actual_qty": counted_qty,
            "reserved_stock": active_sre,
            "available_for_sale": 0.0 if snap_b["hold_active"] else max(0.0, counted_qty - active_sre),
            "delta": delta,
            "erp_doc_type": "Stock Entry" if doc_name else None,
            "erp_doc_name": doc_name,
            "valuation_rate": resolved_val_b,
            "valuation_source": val_source_b,
            "stocktake_snapshot": {
                **snap_b,
                "verified_counted_qty": counted_int,
                "movement_voucher_created": bool(doc_name),
            },
            "idempotent_replay": False,
        }
        finalize_idempotency_slot(idem_key, "Stock Entry" if doc_name else None, doc_name, resp)
        frappe.db.commit()
        return resp

    return run_with_deadlock_retry(_tx)


@frappe.whitelist(methods=["POST"])
def release_stock_hold_controlled(payload: Any = None, **kwargs: Any) -> dict[str, Any]:
    """Gỡ khóa bán kiểm kê (`Stock Hold`) CHỈ KHI bất biến tồn kho đã khôi phục & có ghi chú kiểm toán (TI-F06)."""
    api_caller = require_rpc_caller()
    data = _extract_payload(payload, **kwargs)

    item_code = str(data.get("item_code") or "").strip()
    warehouse = str(data.get("warehouse") or "").strip()
    release_note = str(data.get("release_note") or data.get("reason") or "").strip()
    cskh_actor = str(data.get("cskh_actor") or "").strip()
    audit_actor = f"{cskh_actor} ({api_caller})" if cskh_actor else api_caller
    idem_key = str(data.get("idempotency_key") or "").strip()
    verified_counted_qty = data.get("verified_counted_qty")
    require_evidence_snapshot = bool(data.get("require_evidence_snapshot") is True)
    stocktake_evidence_ref = str(data.get("stocktake_evidence_ref") or "").strip() or None

    if not item_code or not warehouse:
        return _fail(422, "MISSING_ITEM_OR_WAREHOUSE", "Thiếu item_code hoặc warehouse.", do_rollback=False)
    if len(release_note) < 5:
        return _fail(
            422,
            "RELEASE_AUDIT_NOTE_REQUIRED",
            "Bắt buộc cung cấp lý do/ghi chú kiểm toán (release_note tối thiểu 5 ký tự) khi gỡ Stock Hold.",
            do_rollback=False,
        )
    if require_evidence_snapshot and (
        not stocktake_evidence_ref
        or verified_counted_qty is None
        or str(verified_counted_qty).strip() == ""
    ):
        return _fail(
            422,
            "STOCKTAKE_EVIDENCE_REQUIRED",
            "Mở khóa tồn kho bắt buộc gắn mã bằng chứng kiểm kê hợp lệ (stocktake_evidence_ref & verified_counted_qty).",
            do_rollback=False,
        )

    parsed_verified_int: int | None = None
    if verified_counted_qty is not None and str(verified_counted_qty).strip() != "":
        parsed_verified_int, ver_err = _parse_strict_int_qty(
            verified_counted_qty,
            allow_zero=True,
            error_code="INVALID_VERIFIED_COUNTED_QTY",
            label="verified_counted_qty",
            do_rollback=False,
        )
        if ver_err is not None:
            return ver_err

    server_hash = compute_request_hash(data) if idem_key else ""
    if idem_key:
        mismatch_client = _verify_client_hash_if_present(data, server_hash)
        if mismatch_client:
            return mismatch_client

    def _tx(_attempt: int) -> dict[str, Any]:
        begin_fresh_tx()

        if idem_key:
            slot_state, replay_resp = acquire_idempotency_slot(idem_key, "release_stock_hold", server_hash)
            if slot_state == "MISMATCH":
                return _fail(409, "IDEMPOTENCY_PAYLOAD_MISMATCH", f"Key '{idem_key}' đã dùng với payload khác.")
            if slot_state == "REPLAY":
                frappe.db.rollback()
                out = dict(replay_resp or {})
                out["idempotent_replay"] = True
                return out

        bins_state, holds_state = lock_bins_and_holds([(item_code, warehouse)])
        b = bins_state[(item_code, warehouse)]
        h = holds_state.get((item_code, warehouse))
        if not h or h.get("status") != "ACTIVE":
            return _fail(409, "NO_ACTIVE_HOLD", f"Không có Stock Hold đang hoạt động cho ({item_code}, {warehouse}).")

        live_snap = _capture_locked_stock_snapshot(item_code, warehouse)
        if require_evidence_snapshot or "expected_hold_event_name" in data:
            exp_ev = str(data.get("expected_hold_event_name") or "").strip() or None
            live_ev = str(h.get("latest_event_name") or "").strip() or None
            if exp_ev != live_ev:
                return _fail(
                    409,
                    "STALE_STOCKTAKE_EVIDENCE",
                    "Bằng chứng kiểm kê không khớp sự kiện khóa tồn (Stock Hold) hiện hành; vui lòng kiểm kê lại.",
                    extra={
                        "stocktake_evidence_ref": stocktake_evidence_ref,
                        "expected_hold_event_name": exp_ev,
                        "live_hold_event_name": live_ev,
                        "live_snapshot": live_snap,
                    },
                )
        if require_evidence_snapshot or "expected_latest_sle_name" in data:
            exp_sle = str(data.get("expected_latest_sle_name") or "").strip() or None
            live_sle = live_snap["latest_sle_name"]
            if exp_sle != live_sle:
                return _fail(
                    409,
                    "STALE_STOCKTAKE_EVIDENCE",
                    "Đã phát sinh biến động kho mới (SLE) sau thời điểm kiểm kê; bắt buộc kiểm kê xác nhận lại trước khi mở khóa.",
                    extra={
                        "stocktake_evidence_ref": stocktake_evidence_ref,
                        "expected_latest_sle_name": exp_sle,
                        "live_latest_sle_name": live_sle,
                        "live_snapshot": live_snap,
                    },
                )
        if data.get("expected_erp_fingerprint"):
            exp_fp = str(data["expected_erp_fingerprint"]).strip()
            if exp_fp != live_snap["erp_state_fingerprint"]:
                return _fail(
                    409,
                    "STALE_STOCKTAKE_EVIDENCE",
                    "Trạng thái tồn kho / giữ hàng / khóa bán trên ERPNext đã thay đổi so với bằng chứng kiểm kê; vui lòng kiểm kê lại.",
                    extra={
                        "stocktake_evidence_ref": stocktake_evidence_ref,
                        "expected_erp_fingerprint": exp_fp,
                        "live_erp_fingerprint": live_snap["erp_state_fingerprint"],
                        "live_snapshot": live_snap,
                    },
                )

        actual_qty = float(b["actual_qty"] or 0.0)
        active_sre = float(b["active_sre_qty"] or 0.0)
        target_counted = float(parsed_verified_int) if parsed_verified_int is not None else float(h["counted_qty"])

        if (
            actual_qty + 1e-6 < active_sre
            or target_counted + 1e-6 < active_sre
            or abs(actual_qty - target_counted) > 1e-6
        ):
            return _fail(
                409,
                "HOLD_RELEASE_INVARIANT_NOT_RESTORED",
                f"Chưa khôi phục bất biến tồn kho: actual={actual_qty}, active_sre={active_sre}, counted={target_counted}.",
                extra={"actual_qty": actual_qty, "active_sre": active_sre, "counted_qty": target_counted},
            )

        released_dt = now_datetime()
        note_stored = (
            f"[{stocktake_evidence_ref}] {release_note}"[:500]
            if stocktake_evidence_ref
            else release_note[:500]
        )
        frappe.db.sql(
            f"""
            UPDATE `{TABLE_STOCK_HOLD}`
            SET status = 'RELEASED',
                counted_qty = %s,
                released_by = %s,
                released_at = %s,
                release_note = %s,
                updated_at = NOW()
            WHERE item_code = %s AND warehouse = %s
            """,
            (target_counted, audit_actor[:140], released_dt, note_stored, item_code, warehouse),
        )
        resp = {
            "ok": True,
            "item_code": item_code,
            "warehouse": warehouse,
            "hold_status": "RELEASED",
            "actual_qty": actual_qty,
            "reserved_stock": active_sre,
            "available_for_sale": max(0.0, actual_qty - active_sre),
            "verified_counted_qty": int(round(target_counted)),
            "stocktake_evidence_ref": stocktake_evidence_ref,
            "released_by": audit_actor[:140],
            "released_at": released_dt.isoformat(),
            "release_note": note_stored,
            "idempotent_replay": False,
        }
        if idem_key:
            finalize_idempotency_slot(idem_key, "CSKH Stock Hold", f"{item_code}::{warehouse}", resp)
        frappe.db.commit()
        return resp

    return run_with_deadlock_retry(_tx)


# ==============================================================================
# 6. Tra cứu Idempotency & Đối soát chỉ đọc Bin / SLE / SRE / Policy (INV-13)
# ==============================================================================


@frappe.whitelist(methods=["GET", "POST"])
def lookup_idempotency(
    idempotency_key: str | None = None,
    payload: Any = None,
    **kwargs: Any,
) -> dict[str, Any]:
    """Tra cứu bản ghi Idempotency đã COMMIT (không lộ giao dịch đang IN_PROGRESS -> NOT_FOUND)."""
    require_rpc_caller()
    begin_fresh_tx()

    data = _extract_payload(payload, **kwargs)
    key = str(idempotency_key if idempotency_key is not None else data.get("idempotency_key") or "").strip()
    if not key:
        return _fail(422, "MISSING_IDEMPOTENCY_KEY", "Thiếu idempotency_key cần tra cứu.", do_rollback=False)

    rows = frappe.db.sql(
        f"""
        SELECT idempotency_key, scope, request_hash, status, erp_doc_type, erp_doc_name, response_json
        FROM `{TABLE_IDEMPOTENCY}`
        WHERE idempotency_key = %s AND status = 'COMMITTED'
        LIMIT 1
        """,
        (key,),
        as_dict=True,
    )
    if not rows:
        return {"ok": True, "found": False, "status": "NOT_FOUND", "idempotency_key": key}
    r = rows[0]
    return {
        "ok": True,
        "found": True,
        "status": "COMMITTED",
        "idempotency_key": r["idempotency_key"],
        "scope": r["scope"],
        "request_hash": r["request_hash"],
        "erp_doc_type": r["erp_doc_type"],
        "erp_doc_name": r["erp_doc_name"],
        "response": json.loads(r["response_json"]) if r.get("response_json") else {},
    }


@frappe.whitelist(methods=["GET", "POST"])
def reconcile_bin_vs_sle_sre(
    item_prefix: str = "",
    payload: Any = None,
    **kwargs: Any,
) -> dict[str, Any]:
    """Đối soát chỉ đọc toàn vẹn `Bin.actual_qty == SLE cuối`, `Bin.reserved_stock == active SRE` và `Policy == Usage`."""
    require_rpc_caller()
    begin_fresh_tx()

    data = _extract_payload(payload, **kwargs)
    prefix = str(item_prefix if item_prefix != "" else data.get("item_prefix") or "").strip()

    if prefix:
        bins = frappe.db.sql(
            """
            SELECT item_code, warehouse, actual_qty, reserved_stock
            FROM `tabBin`
            WHERE item_code LIKE %s
            ORDER BY item_code ASC, warehouse ASC
            """,
            (f"{prefix}%",),
            as_dict=True,
        )
    else:
        bins = frappe.db.sql(
            """
            SELECT item_code, warehouse, actual_qty, reserved_stock
            FROM `tabBin`
            ORDER BY item_code ASC, warehouse ASC
            """,
            as_dict=True,
        )

    bin_drifts: list[dict[str, Any]] = []
    negative_stock_bins: list[dict[str, Any]] = []
    oversold_bins: list[dict[str, Any]] = []

    for b in bins:
        ic = str(b["item_code"])
        wh = str(b["warehouse"])
        sle = frappe.db.sql(
            """
            SELECT qty_after_transaction
            FROM `tabStock Ledger Entry`
            WHERE item_code = %s AND warehouse = %s AND is_cancelled = 0
            ORDER BY posting_datetime DESC, creation DESC
            LIMIT 1
            """,
            (ic, wh),
            as_dict=True,
        )
        sle_qty = float(sle[0]["qty_after_transaction"]) if sle else 0.0
        sre_qty = float(
            frappe.db.sql(
                """
                SELECT COALESCE(SUM(reserved_qty - delivered_qty), 0)
                FROM `tabStock Reservation Entry`
                WHERE item_code = %s AND warehouse = %s
                  AND docstatus = 1 AND status NOT IN ('Delivered', 'Cancelled')
                """,
                (ic, wh),
            )[0][0]
            or 0.0
        )
        bin_actual = float(b["actual_qty"] or 0.0)
        bin_res = float(b["reserved_stock"] or 0.0)

        if abs(bin_actual - sle_qty) > 1e-6 or abs(bin_res - sre_qty) > 1e-6:
            bin_drifts.append(
                {
                    "item_code": ic,
                    "warehouse": wh,
                    "bin_actual": bin_actual,
                    "sle_qty": sle_qty,
                    "bin_reserved_stock": bin_res,
                    "active_sre": sre_qty,
                }
            )
        if bin_actual < -1e-6 or sle_qty < -1e-6:
            negative_stock_bins.append({"item_code": ic, "warehouse": wh, "bin_actual": bin_actual, "sle_qty": sle_qty})
        if sre_qty > bin_actual + 1e-6:
            oversold_bins.append({"item_code": ic, "warehouse": wh, "bin_actual": bin_actual, "active_sre": sre_qty})

    pol_drifts = frappe.db.sql(
        f"""
        SELECT p.policy_code, p.used_count,
               COALESCE(SUM(CASE WHEN u.status = 'active' THEN 1 ELSE 0 END), 0) AS active_usages
        FROM `{TABLE_PROMO_POLICY}` p
        LEFT JOIN `tabCSKH Coupon Usage` u ON u.policy_code = p.policy_code
        GROUP BY p.policy_code, p.used_count
        HAVING p.used_count != active_usages
        """,
        as_dict=True,
    )

    active_holds = frappe.db.sql(
        f"""
        SELECT item_code, warehouse, latest_event_name, counted_qty, reserved_at_detection, updated_at
        FROM `{TABLE_STOCK_HOLD}`
        WHERE status = 'ACTIVE'
        ORDER BY item_code ASC, warehouse ASC
        """,
        as_dict=True,
    )

    return {
        "ok": True,
        "item_prefix": prefix,
        "checked_bins": len(bins),
        "bin_drifts": bin_drifts,
        "negative_stock_bins": negative_stock_bins,
        "oversold_bins": oversold_bins,
        "policy_drifts": pol_drifts,
        "active_holds_count": len(active_holds),
        "active_holds": active_holds,
    }
