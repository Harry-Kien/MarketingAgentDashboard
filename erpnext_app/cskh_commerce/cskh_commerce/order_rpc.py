"""RPC Báo giá stateless và Giao dịch Đơn hàng nguyên tử (Xác nhận / Sửa 3 nhánh / Hủy) cho `cskh_commerce` (WP-PE-03).

Kế thừa trực tiếp từ prototype `gate0_commerce/api.py` (đã qua GATE0-01, GATE0-02, GATE0-03, GATE0-06B, GATE0-08),
đã loại bỏ hoàn toàn cơ chế tiêm lỗi (`fault_inject`, `simulate_delay_ms`) và tích hợp chặt với:
- `cskh_commerce.pricing`: Promotion Engine `KM-01..04`, `ROUND_HALF_UP`, `Largest Remainder`, `TD-01` 6dp.
- `cskh_commerce.locks`: Thứ tự khóa bất biến toàn cục 6 tầng + `run_with_deadlock_retry` (`DA-04`).
- `cskh_commerce.inventory_rpc`: Dùng chung `tabCSKH Order Lock`, `tabBin`, `tabCSKH Stock Hold` và `SRE`.

Các bất biến bắt buộc cưỡng chế trong mã:
- `INV-01`: `quote_order` tuyệt đối chỉ đọc (`0` giữ hàng, `0` tiêu thụ lượt voucher, `0` tạo Sales Order).
- `INV-03` & `GC-22`: Mọi lệnh xác nhận/sửa đơn đều tái đọc giá, trạng thái SKU, chính sách KM và tồn kho dưới khóa
  `FOR UPDATE`, đối chiếu `expected_quote_hash` (`409 PRICE_OR_PROMO_CHANGED` nếu thay đổi).
- `INV-04`: `Sales Order` bật `reserve_stock=1`, xác minh `100%` `Stock Reservation Entry` ngay trong cùng MariaDB TX;
  không giữ một phần, không bán vượt tồn, không tạo vận đơn hay xuất kho khi xác nhận đơn.
- `INV-05`: Ghi nhận & hoàn lượt `CSKH Coupon Usage` nguyên tử cùng `Sales Order`; giữ nguyên voucher khi sửa đơn
  không tự đếm trùng; cấm dùng `GREATEST` clamp che giấu sai lệch `used_count`.
- `INV-06` & `OPEN-03` & `OPEN-09`: 3 nhánh sửa đơn trước bàn giao (`shipping_info`, `update_child_qty_rate_wrapped`,
  `cancel_and_amend_atomic` trong 1 MariaDB TX); kiểm tra `expected_revision`; nếu sửa lỗi thì đơn cũ, `SRE` cũ và
  voucher cũ được bảo toàn `100%`.
- `INV-07` & `INV-08`: Hủy đơn trước bàn giao giải phóng toàn bộ `SRE` và hoàn đúng `1` lượt voucher; chặn sửa/hủy khi
  đã bàn giao, đang có vận đơn hoạt động hoặc đang ở trạng thái chưa xác định cần đối soát; không tự hoàn tiền.
- `INV-13`: Server-side SHA-256 `request_hash`; cùng key + cùng payload trả replay; cùng key + khác payload trả `409`.
"""
from __future__ import annotations

import json
from datetime import timedelta
from typing import Any

import frappe
from erpnext.controllers.accounts_controller import update_child_qty_rate as _core_update_child_qty_rate

from cskh_commerce.guards import authorized_rpc_context, elevated_internal_erp_call, require_rpc_caller
from cskh_commerce.inventory_rpc import (
    _as_dict,
    _as_list,
    _extract_payload,
    _fail,
    _parse_strict_int_qty,
    _verify_client_hash_if_present,
)
from cskh_commerce.locks import (
    TABLE_ORDER_LOCK,
    TABLE_PROMO_POLICY,
    acquire_idempotency_slot,
    begin_fresh_tx,
    compute_request_hash,
    finalize_idempotency_slot,
    lock_bins_and_holds,
    lock_order_record,
    lock_policies,
    resolve_company,
    resolve_configured_warehouses,
    run_with_deadlock_retry,
    sync_locked_bins_reserved_stock,
    verify_full_sre,
)
from cskh_commerce.pricing import (
    compute_canonical_quote,
    get_candidate_policy_codes,
    now_vn,
    reject_untrusted_client_pricing_fields,
)

HANDED_OFF_WAYBILL_STATUSES = frozenset({"picked", "delivering", "delivered", "returning", "returned"})
UNCERTAIN_WAYBILL_STATUSES = frozenset({"unknown_timeout", "pending_reconcile", "cancel_pending"})
ACTIVE_PRE_PICK_WAYBILL_STATUSES = frozenset({"active", "created", "ready_to_pick", "picking"})


def _quote_error_http_status(error_code: str) -> int:
    if error_code in {"ITEM_NOT_FOUND", "WAREHOUSE_NOT_FOUND", "PRICE_LIST_NOT_FOUND"}:
        return 404
    if error_code == "INSUFFICIENT_STOCK":
        return 417
    if error_code in {
        "SKU_ON_STOCK_DISCREPANCY_HOLD",
        "VOUCHER_TOTAL_LIMIT_REACHED",
        "VOUCHER_CUSTOMER_LIMIT_REACHED",
        "PROMO_MIN_ORDER_NOT_MET",
        "PROMO_MIN_QTY_NOT_MET",
        "PROMO_NO_ELIGIBLE_ITEMS",
        "POLICY_DISABLED",
        "POLICY_DRAFT",
        "POLICY_ARCHIVED",
        "POLICY_EXPIRED",
        "POLICY_NOT_STARTED",
        "ITEM_NOT_SELLABLE",
        "COUPON_COUNTER_DRIFT_DETECTED",
    }:
        return 409
    return 422


def _check_pre_handoff_shipment_boundary(data: dict[str, Any], so_doc: Any) -> dict[str, Any] | None:
    """Kiểm soát ranh giới vận đơn trước khi sửa/hủy đơn (`OPEN-09`, `INV-08` — không tự hủy vận đơn từ ERPNext)."""
    stock_out_status = str(data.get("stock_out_status") or "").strip().lower()
    if stock_out_status == "handoff_pending_stock_out" or data.get("reconcile_pending") is True:
        return _fail(
            409,
            "HANDOFF_PENDING_RECONCILIATION_BLOCKED",
            "Đơn đang ở trạng thái chờ đối soát bàn giao (handoff_pending_stock_out), cấm sửa hoặc hủy trực tiếp.",
        )

    wb_status = str(
        data.get("waybill_status") or getattr(so_doc, "custom_shipping_status", "") or ""
    ).strip().lower()
    wb_tracking = str(
        data.get("tracking_number") or getattr(so_doc, "custom_shipping_tracking_number", "") or ""
    ).strip()

    if wb_status in HANDED_OFF_WAYBILL_STATUSES:
        return _fail(
            409,
            "ALREADY_HANDED_OFF",
            f"Vận đơn đã chuyển sang trạng thái '{wb_status}', cấm sửa hoặc hủy đơn trực tiếp (OPEN-09).",
        )
    if wb_status in UNCERTAIN_WAYBILL_STATUSES:
        return _fail(
            409,
            "WAYBILL_STATUS_UNCERTAIN",
            f"Trạng thái vận đơn đang chưa xác định ('{wb_status}'), phải đối soát trước khi sửa/hủy đơn.",
        )
    if (
        data.get("has_active_waybill") is True
        or wb_status in ACTIVE_PRE_PICK_WAYBILL_STATUSES
        or (wb_tracking and wb_status not in {"", "cancelled", "cancel", "failed_create"})
    ):
        return _fail(
            409,
            "ACTIVE_WAYBILL_MUST_BE_CANCELLED_FIRST",
            "Đơn hàng đang có vận đơn hoạt động; phải hủy vận đơn chưa lấy trước khi sửa hoặc hủy đơn (ERPNext không tự hủy vận đơn).",
        )
    return None


def _build_and_submit_so(
    *,
    company: str,
    customer: str,
    cskh_order_id: str,
    cskh_contact_id: str,
    idempotency_key: str,
    quote: dict[str, Any],
    amended_from: str | None = None,
    receiver_info: dict[str, Any] | None = None,
) -> tuple[Any, list[dict[str, Any]]]:
    """Khởi tạo, kiểm chứng `0đ` sai lệch (`TI-F02` / `TD-01`), `Submit` `Sales Order` và kiểm `100%` `SRE` (`INV-04`)."""
    now_dt = now_vn()
    today = now_dt.strftime("%Y-%m-%d")
    delivery = (now_dt.date() + timedelta(days=2)).isoformat()

    so = frappe.new_doc("Sales Order")
    so.company = company
    so.customer = customer
    so.currency = "VND"
    so.selling_price_list = quote["price_list"]
    so.transaction_date = today
    so.delivery_date = delivery
    so.ignore_pricing_rule = 1
    so.disable_rounded_total = 1
    so.reserve_stock = 1
    if amended_from:
        so.amended_from = amended_from

    so.custom_cskh_order_id = cskh_order_id
    so.custom_cskh_contact_id = cskh_contact_id
    so.custom_cskh_idempotency_key = idempotency_key
    so.custom_promo_policy_code = quote.get("applied_policy_code") or ""
    so.custom_promo_coupon_code = quote.get("applied_voucher_code") or ""
    so.custom_promo_discount_vnd = int(quote.get("promo_discount_vnd") or 0)
    so.custom_quote_hash = quote["quote_hash"]
    so.custom_shipping_fee_original = int(quote.get("shipping_fee_vnd") or 0)
    so.custom_shipping_fee_discount = int(quote.get("shipping_discount_vnd") or 0)
    if receiver_info:
        so.custom_receiver_name = str(receiver_info.get("receiver_name") or "")
        so.custom_receiver_phone = str(receiver_info.get("receiver_phone") or "")
        so.custom_shipping_address = str(receiver_info.get("shipping_address") or "")
        so.custom_shipping_note = str(receiver_info.get("shipping_note") or "")

    for it in quote["items"]:
        so.append(
            "items",
            {
                "item_code": it["item_code"],
                "warehouse": it["warehouse"],
                "qty": it["qty"],
                "delivery_date": delivery,
                "price_list_rate": it["price_list_rate_vnd"],
                "discount_percentage": 0,
                "discount_amount": it["erp_discount_amount_6dp"],
                "rate": it["erp_rate_6dp"],
                "custom_line_promo_discount_vnd": it["line_promo_discount_vnd"],
                "custom_allocated_order_discount_vnd": it["allocated_order_discount_vnd"],
                "custom_net_line_total_vnd": it["net_line_total_vnd"],
            },
        )

    so.flags.ignore_permissions = True
    so.set_missing_values()
    # Bảo toàn tuyệt đối giá gốc & chiết khấu 6dp sau khi set_missing_values() chạy
    for row, it in zip(so.items, quote["items"], strict=True):
        row.price_list_rate = it["price_list_rate_vnd"]
        row.discount_percentage = 0
        row.discount_amount = it["erp_discount_amount_6dp"]
        row.rate = it["erp_rate_6dp"]
        row.custom_line_promo_discount_vnd = it["line_promo_discount_vnd"]
        row.custom_allocated_order_discount_vnd = it["allocated_order_discount_vnd"]
        row.custom_net_line_total_vnd = it["net_line_total_vnd"]

    so.ignore_pricing_rule = 1
    so.disable_rounded_total = 1
    so.discount_amount = 0
    so.calculate_taxes_and_totals()

    # TI-F02 / PG0-06: Chốt cứng khớp 0đ trên từng dòng & tổng đơn chuẩn ERPNext trước khi ghi MariaDB
    for row, it in zip(so.items, quote["items"], strict=True):
        if abs(float(row.net_amount) - float(it["net_line_total_vnd"])) > 1e-6:
            frappe.throw(
                f"VND_LINE_MISMATCH: SKU {it['item_code']} ERP net_amount={row.net_amount} != {it['net_line_total_vnd']}.",
                frappe.ValidationError,
            )
    if abs(float(so.grand_total) - float(quote["goods_net_total_vnd"])) > 1e-6:
        frappe.throw(
            f"VND_TOTAL_MISMATCH: ERP grand_total={so.grand_total} != {quote['goods_net_total_vnd']}.",
            frappe.ValidationError,
        )

    so.insert(ignore_permissions=True)
    so.submit()
    sres = verify_full_sre(so.name, quote["items"])
    return so, sres


def _record_coupon_usage(
    *,
    policy_code: str | None,
    voucher_code: str | None,
    cskh_contact_id: str,
    original_cskh_contact_id: str | None,
    merged_from_contact_ids_json: str | None,
    cskh_order_id: str,
    sales_order: str,
    discount_vnd: int,
    idempotency_key: str,
) -> str | None:
    """Ghi nhận bút toán `CSKH Coupon Usage` và tăng `used_count` nguyên tử trong cùng MariaDB TX (`INV-05`)."""
    if not policy_code:
        return None
    usage_doc = frappe.new_doc("CSKH Coupon Usage")
    usage_doc.policy_code = policy_code
    usage_doc.voucher_code = voucher_code or ""
    usage_doc.cskh_contact_id = cskh_contact_id
    usage_doc.original_cskh_contact_id = original_cskh_contact_id or cskh_contact_id
    if merged_from_contact_ids_json:
        usage_doc.merged_from_contact_ids_json = merged_from_contact_ids_json
    usage_doc.cskh_order_id = cskh_order_id
    usage_doc.sales_order = sales_order
    usage_doc.discount_vnd = int(discount_vnd)
    usage_doc.status = "active"
    usage_doc.idempotency_key = f"{idempotency_key}::usage"
    usage_doc.used_at = now_vn()
    usage_doc.flags.ignore_permissions = True
    usage_doc.insert(ignore_permissions=True)

    frappe.db.sql(
        f"UPDATE `{TABLE_PROMO_POLICY}` SET used_count = used_count + 1, modified = NOW() WHERE policy_code = %s",
        (policy_code,),
    )
    return str(usage_doc.name)


def _release_coupon_usage_strict(sales_order: str, *, release_reason: str) -> dict[str, Any] | None:
    """Hoàn lượt voucher nghiêm ngặt (`INV-05`, `INV-07` — tuyệt đối KHÔNG dùng `GREATEST` clamp che lệch!)."""
    rows = frappe.db.sql(
        """
        SELECT name, policy_code, voucher_code, cskh_contact_id,
               original_cskh_contact_id, merged_from_contact_ids_json
        FROM `tabCSKH Coupon Usage`
        WHERE sales_order = %s AND status = 'active'
        FOR UPDATE
        """,
        (sales_order,),
        as_dict=True,
    )
    if not rows:
        return None
    if len(rows) > 1:
        frappe.throw(
            f"COUPON_USAGE_ANOMALY: Phát hiện {len(rows)} bản ghi CSKH Coupon Usage đang active cho '{sales_order}'.",
            frappe.ValidationError,
        )
    usage = rows[0]
    pol_rows = frappe.db.sql(
        f"SELECT policy_code, used_count FROM `{TABLE_PROMO_POLICY}` WHERE policy_code = %s FOR UPDATE",
        (usage["policy_code"],),
        as_dict=True,
    )
    if not pol_rows or int(pol_rows[0]["used_count"] or 0) < 1:
        frappe.throw(
            f"COUPON_COUNTER_UNDERFLOW_ANOMALY: Chính sách '{usage['policy_code']}' có used_count < 1 khi hoàn lượt.",
            frappe.ValidationError,
        )

    frappe.db.sql(
        """
        UPDATE `tabCSKH Coupon Usage`
        SET status = 'released',
            released_at = %s,
            release_reason = %s,
            modified = NOW()
        WHERE name = %s AND status = 'active'
        """,
        (now_vn(), release_reason[:140], usage["name"]),
    )
    affected = int(frappe.db.sql("SELECT ROW_COUNT()")[0][0] or 0)
    if affected != 1:
        frappe.throw(
            "COUPON_RELEASE_RACE_ANOMALY: Không cập nhật được đúng 1 bản ghi CSKH Coupon Usage khi hoàn lượt.",
            frappe.ValidationError,
        )
    frappe.db.sql(
        f"UPDATE `{TABLE_PROMO_POLICY}` SET used_count = used_count - 1, modified = NOW() WHERE policy_code = %s",
        (usage["policy_code"],),
    )
    return usage


# ==============================================================================
# 1. RPC Báo giá stateless (GC-16, GC-17, GC-22, OPEN-01, OPEN-02, TD-01, INV-01)
# ==============================================================================


@frappe.whitelist(methods=["GET", "POST"])
def quote_order(payload: Any = None, **kwargs: Any) -> dict[str, Any]:
    """Tính báo giá hiện hành từ `Item Price` + `CSKH Promotion Policy` + kiểm tồn/`Stock Hold` (`0` ghi DB)."""
    require_rpc_caller()
    begin_fresh_tx()
    data = _extract_payload(payload, **kwargs)

    try:
        items = _as_list(data.get("items"))
        reject_untrusted_client_pricing_fields(data, items)
        company = resolve_company(data.get("company"))
        price_list = str(data.get("price_list") or "").strip()
        if not price_list:
            return _fail(422, "MISSING_PRICE_LIST", "Thiếu bảng giá bán (price_list).", do_rollback=False)

        quote = compute_canonical_quote(
            cskh_contact_id=str(data.get("cskh_contact_id") or ""),
            price_list=price_list,
            items=items,
            company=company,
            customer=str(data.get("customer") or "").strip() or None,
            voucher_code=data.get("voucher_code"),
            shipping_fee_vnd=data.get("shipping_fee_vnd", 0),
            shipping_discount_vnd=data.get("shipping_discount_vnd", 0),
            prepaid_vnd=data.get("prepaid_vnd", 0),
            exclude_sales_order=data.get("exclude_sales_order"),
            exclude_cskh_order_id=data.get("exclude_cskh_order_id"),
            check_live_stock=bool(data.get("check_live_stock", True)),
            verify_in_memory_so=True,
        )
        # Đảm bảo tuyệt đối không để lại bất kỳ thay đổi trạng thái nào từ phiên báo giá
        frappe.db.rollback()
        return {"ok": True, "quote": quote}
    except frappe.DoesNotExistError as exc:
        msg = str(exc)
        code = msg.split(":")[0] if ":" in msg else "NOT_FOUND"
        return _fail(404, code, msg)
    except frappe.ValidationError as exc:
        msg = str(exc)
        code = msg.split(":")[0] if ":" in msg else "QUOTE_INVALID"
        return _fail(_quote_error_http_status(code), code, msg)


# ==============================================================================
# 2. RPC Xác nhận đơn hàng nguyên tử (DH-04, DH-07, DH-08, TK-07, INV-04, INV-05, INV-13)
# ==============================================================================


@frappe.whitelist(methods=["POST"])
def confirm_sales_order_atomic(payload: Any = None, **kwargs: Any) -> dict[str, Any]:
    """Xác nhận đơn hàng, giữ `100%` `SRE` và tiêu thụ lượt voucher trong đúng `1` MariaDB TX."""
    require_rpc_caller()
    data = _extract_payload(payload, **kwargs)

    idem_key = str(data.get("idempotency_key") or "").strip()
    cskh_order_id = str(data.get("cskh_order_id") or "").strip()
    cskh_contact_id = str(data.get("cskh_contact_id") or "").strip()
    customer = str(data.get("customer") or "").strip()
    price_list = str(data.get("price_list") or "").strip()

    if not idem_key:
        return _fail(422, "MISSING_IDEMPOTENCY_KEY", "Thiếu idempotency_key bắt buộc.", do_rollback=False)
    if not cskh_order_id:
        return _fail(422, "MISSING_CSKH_ORDER_ID", "Thiếu cskh_order_id bắt buộc.", do_rollback=False)
    if not cskh_contact_id:
        return _fail(422, "MISSING_CSKH_CONTACT_ID", "Thiếu cskh_contact_id bắt buộc.", do_rollback=False)
    if not customer:
        return _fail(422, "MISSING_CUSTOMER", "Thiếu mã Customer ERPNext.", do_rollback=False)
    if not price_list:
        return _fail(422, "MISSING_PRICE_LIST", "Thiếu bảng giá bán (price_list).", do_rollback=False)

    try:
        items = _as_list(data.get("items"))
        reject_untrusted_client_pricing_fields(data, items)
    except frappe.ValidationError as exc:
        msg = str(exc)
        code = msg.split(":")[0] if ":" in msg else "INVALID_ORDER_PAYLOAD"
        return _fail(422, code, msg, do_rollback=False)
    if not items:
        return _fail(422, "EMPTY_ORDER_ITEMS", "Danh sách sản phẩm đặt hàng không được trống.", do_rollback=False)

    try:
        company = resolve_company(data.get("company"))
    except frappe.DoesNotExistError as exc:
        return _fail(404, "COMPANY_NOT_FOUND", str(exc), do_rollback=False)
    except frappe.ValidationError as exc:
        return _fail(422, "COMPANY_REQUIRED", str(exc), do_rollback=False)

    if not frappe.db.exists("Customer", customer):
        return _fail(404, "CUSTOMER_NOT_FOUND", f"Không tồn tại Customer '{customer}'.", do_rollback=False)

    configured_whs = resolve_configured_warehouses(company)
    default_wh = str(configured_whs.get("WH_MAIN") or "").strip()
    voucher_code = data.get("voucher_code")
    expected_quote_hash = str(data.get("expected_quote_hash") or "").strip() or None

    server_hash = compute_request_hash(data)
    mismatch_client = _verify_client_hash_if_present(data, server_hash)
    if mismatch_client:
        return mismatch_client

    def _tx(_attempt: int) -> dict[str, Any]:
        begin_fresh_tx()

        # Tầng 1: Idempotency Key (FOR UPDATE)
        slot_state, replay_resp = acquire_idempotency_slot(idem_key, "confirm_order", server_hash)
        if slot_state == "MISMATCH":
            return _fail(409, "IDEMPOTENCY_PAYLOAD_MISMATCH", f"Key '{idem_key}' đã dùng với payload khác.")
        if slot_state == "REPLAY":
            frappe.db.rollback()
            out = dict(replay_resp or {})
            out["idempotent_replay"] = True
            return out

        # Tầng 2: Order Lock (chống 2 key khác nhau tạo 2 Sales Order active cho cùng cskh_order_id)
        order_lock = lock_order_record(cskh_order_id)
        if order_lock.get("active_sales_order") and order_lock.get("status") in ("CONFIRMED", "HANDED_OFF"):
            return _fail(
                409,
                "ORDER_ALREADY_CONFIRMED",
                f"Đơn CSKH '{cskh_order_id}' đã có Sales Order đang hoạt động '{order_lock['active_sales_order']}'.",
                extra={"active_sales_order": order_lock["active_sales_order"]},
            )
        if order_lock.get("status") == "CANCELLED":
            return _fail(409, "ORDER_ALREADY_CANCELLED", f"Đơn CSKH '{cskh_order_id}' đã bị hủy trước đó.")

        # Chuẩn hóa cặp (item_code, warehouse) để khóa Tầng 4 & 5 theo thứ tự tăng dần
        norm_items: list[dict[str, Any]] = []
        bin_pairs: list[tuple[str, str]] = []
        for raw_it in items:
            if not isinstance(raw_it, dict):
                return _fail(422, "INVALID_CART_LINE", "Dòng sản phẩm không hợp lệ.")
            ic = str(raw_it.get("item_code") or "").strip()
            wh = str(raw_it.get("warehouse") or default_wh).strip()
            if not ic or not wh:
                return _fail(422, "MISSING_ITEM_OR_WAREHOUSE", "Thiếu item_code hoặc warehouse trên dòng hàng.")
            if not frappe.db.exists("Item", ic):
                return _fail(404, "ITEM_NOT_FOUND", f"Không tồn tại SKU '{ic}'.")
            if not frappe.db.exists("Warehouse", wh):
                return _fail(404, "WAREHOUSE_NOT_FOUND", f"Không tồn tại kho '{wh}'.")
            norm_items.append({"item_code": ic, "warehouse": wh, "qty": raw_it.get("qty")})
            bin_pairs.append((ic, wh))

        # Tầng 4 & 5: Khóa tabItem (ASC) -> tabBin ((item_code, warehouse) ASC) -> tabCSKH Stock Hold
        bins_state, holds_state = lock_bins_and_holds(bin_pairs)
        for pair in sorted(set(bin_pairs)):
            h = holds_state.get(pair)
            if h and h.get("status") == "ACTIVE":
                return _fail(
                    409,
                    "SKU_ON_STOCK_DISCREPANCY_HOLD",
                    f"SKU '{pair[0]}' tại kho '{pair[1]}' đang bị khóa bán kiểm kê.",
                    extra={"item_code": pair[0], "warehouse": pair[1], "hold_event_name": h.get("latest_event_name")},
                )

        # Tầng 6: Khóa CSKH Promotion Policy theo policy_code ASC
        policy_codes = get_candidate_policy_codes(voucher_code)
        locked_pols = lock_policies(policy_codes)

        # Tái đọc & tính lại báo giá sống sau khi đã giữ đủ khóa (GC-22 / INV-03 / INV-05)
        try:
            quote = compute_canonical_quote(
                cskh_contact_id=cskh_contact_id,
                price_list=price_list,
                items=norm_items,
                company=company,
                customer=customer,
                voucher_code=voucher_code,
                shipping_fee_vnd=data.get("shipping_fee_vnd", 0),
                shipping_discount_vnd=data.get("shipping_discount_vnd", 0),
                prepaid_vnd=data.get("prepaid_vnd", 0),
                locked_policies=locked_pols,
                check_live_stock=False,
                verify_in_memory_so=False,
            )
        except frappe.ValidationError as exc:
            msg = str(exc)
            code = msg.split(":")[0] if ":" in msg else "QUOTE_VALIDATION_FAILED"
            return _fail(_quote_error_http_status(code), code, msg)

        if expected_quote_hash and quote["quote_hash"] != expected_quote_hash:
            return _fail(
                409,
                "PRICE_OR_PROMO_CHANGED",
                "Giá bán, khuyến mãi hoặc trạng thái sản phẩm đã thay đổi so với báo giá đã xác nhận.",
                extra={
                    "expected_quote_hash": expected_quote_hash,
                    "live_quote_hash": quote["quote_hash"],
                    "live_quote": quote,
                },
            )

        # Kiểm tra cứng tồn khả dụng tươi từ Bin & SRE vừa khóa (INV-04: cấm oversell & cấm giữ một phần)
        req_qty_by_pair: dict[tuple[str, str], float] = {}
        for it in quote["items"]:
            p = (it["item_code"], it["warehouse"])
            req_qty_by_pair[p] = req_qty_by_pair.get(p, 0.0) + float(it["qty"])
        for pair, need in req_qty_by_pair.items():
            b = bins_state[pair]
            avail = float(b["actual_qty"] or 0.0) - float(b["active_sre_qty"] or 0.0)
            if avail + 1e-6 < need:
                return _fail(
                    417,
                    "INSUFFICIENT_STOCK",
                    f"SKU '{pair[0]}' tại kho '{pair[1]}' không đủ tồn khả dụng ({avail} < {need}).",
                    extra={"item_code": pair[0], "warehouse": pair[1], "available": avail, "requested": need},
                )

        try:
            with authorized_rpc_context("confirm_order", locked_bins=set(bins_state.keys())):
                with elevated_internal_erp_call():
                    so, sres = _build_and_submit_so(
                        company=company,
                        customer=customer,
                        cskh_order_id=cskh_order_id,
                        cskh_contact_id=cskh_contact_id,
                        idempotency_key=idem_key,
                        quote=quote,
                        receiver_info=_as_dict(data.get("receiver_info")) if data.get("receiver_info") else None,
                    )
                    usage_name = _record_coupon_usage(
                        policy_code=quote.get("applied_policy_code"),
                        voucher_code=quote.get("applied_voucher_code"),
                        cskh_contact_id=cskh_contact_id,
                        original_cskh_contact_id=cskh_contact_id,
                        merged_from_contact_ids_json=None,
                        cskh_order_id=cskh_order_id,
                        sales_order=so.name,
                        discount_vnd=int(quote.get("promo_discount_vnd") or 0),
                        idempotency_key=idem_key,
                    )

            sync_locked_bins_reserved_stock(bins_state.keys())
            new_rev = int(order_lock["current_revision"] or 0) + 1
            frappe.db.sql(
                f"""
                UPDATE `{TABLE_ORDER_LOCK}`
                SET active_sales_order = %s,
                    current_revision = %s,
                    status = 'CONFIRMED',
                    updated_at = NOW()
                WHERE cskh_order_id = %s
                """,
                (so.name, new_rev, cskh_order_id),
            )
            resp = {
                "ok": True,
                "cskh_order_id": cskh_order_id,
                "sales_order": so.name,
                "revision": new_rev,
                "erp_grand_total": float(so.grand_total),
                "erp_net_total": float(so.net_total),
                "coupon_usage": usage_name,
                "quote": quote,
                "sre_names": [r["name"] for r in sres],
                "waybill_created": False,
                "stock_deducted": False,
                "idempotent_replay": False,
            }
            finalize_idempotency_slot(idem_key, "Sales Order", so.name, resp)
            frappe.db.commit()
            return resp
        except Exception as exc:
            if "SRE_INCOMPLETE" in str(exc) or "INSUFFICIENT" in str(exc):
                return _fail(417, "INSUFFICIENT_STOCK", str(exc))
            if "VND_" in str(exc):
                return _fail(422, "VND_ROUNDING_MISMATCH", str(exc))
            raise

    return run_with_deadlock_retry(_tx)


# ==============================================================================
# 3. RPC Sửa đơn hàng nguyên tử 3 nhánh (DH-05, DH-06, DH-07, OPEN-03, OPEN-09, INV-06)
# ==============================================================================


@frappe.whitelist(methods=["POST"])
def amend_sales_order_atomic(payload: Any = None, **kwargs: Any) -> dict[str, Any]:
    """Sửa đơn trước bàn giao với 3 nhánh (`shipping_info`, `update_child_qty_rate_wrapped`, `cancel_and_amend_atomic`)."""
    api_caller = require_rpc_caller()
    data = _extract_payload(payload, **kwargs)

    idem_key = str(data.get("idempotency_key") or "").strip()
    cskh_order_id = str(data.get("cskh_order_id") or "").strip()
    mode = str(data.get("mode") or "items_or_promo").strip()
    expected_revision = data.get("expected_revision")

    if not idem_key:
        return _fail(422, "MISSING_IDEMPOTENCY_KEY", "Thiếu idempotency_key bắt buộc.", do_rollback=False)
    if not cskh_order_id:
        return _fail(422, "MISSING_CSKH_ORDER_ID", "Thiếu cskh_order_id bắt buộc.", do_rollback=False)
    if expected_revision is None or str(expected_revision).strip() == "":
        return _fail(
            422,
            "MISSING_EXPECTED_REVISION",
            "Bắt buộc truyền expected_revision để chống ghi đè dữ liệu cũ (INV-06).",
            do_rollback=False,
        )

    if mode != "shipping_info":
        try:
            raw_items_preview = _as_list(data.get("items"))
            reject_untrusted_client_pricing_fields(data, raw_items_preview)
        except frappe.ValidationError as exc:
            msg = str(exc)
            code = msg.split(":")[0] if ":" in msg else "INVALID_AMEND_PAYLOAD"
            return _fail(422, code, msg, do_rollback=False)

    server_hash = compute_request_hash(data)
    mismatch_client = _verify_client_hash_if_present(data, server_hash)
    if mismatch_client:
        return mismatch_client

    def _tx(_attempt: int) -> dict[str, Any]:
        begin_fresh_tx()

        slot_state, replay_resp = acquire_idempotency_slot(idem_key, "amend_order", server_hash)
        if slot_state == "MISMATCH":
            return _fail(409, "IDEMPOTENCY_PAYLOAD_MISMATCH", f"Key '{idem_key}' đã dùng với payload khác.")
        if slot_state == "REPLAY":
            frappe.db.rollback()
            out = dict(replay_resp or {})
            out["idempotent_replay"] = True
            return out

        order_lock = lock_order_record(cskh_order_id)
        if order_lock["status"] == "HANDED_OFF" or order_lock.get("delivery_note"):
            return _fail(409, "ALREADY_HANDED_OFF", "Đơn đã bàn giao xuất kho, cấm sửa trực tiếp (OPEN-09).")
        if order_lock["status"] != "CONFIRMED" or not order_lock.get("active_sales_order"):
            return _fail(
                409,
                "ORDER_NOT_AMENDABLE",
                f"Đơn '{cskh_order_id}' ở trạng thái '{order_lock['status']}', không thể sửa.",
            )
        if int(expected_revision) != int(order_lock["current_revision"]):
            return _fail(
                409,
                "STALE_ORDER_REVISION",
                f"expected_revision={expected_revision} != current_revision={order_lock['current_revision']}.",
                extra={"current_revision": int(order_lock["current_revision"])},
            )

        old_so_name = str(order_lock["active_sales_order"])
        frappe.db.sql("SELECT name FROM `tabSales Order` WHERE name = %s FOR UPDATE", (old_so_name,))
        dn_cnt = int(
            frappe.db.sql(
                """
                SELECT COUNT(*) FROM `tabDelivery Note Item` dni
                INNER JOIN `tabDelivery Note` dn ON dn.name = dni.parent
                WHERE dni.against_sales_order = %s AND dn.docstatus = 1 AND dn.is_return = 0
                """,
                (old_so_name,),
            )[0][0]
            or 0
        )
        if dn_cnt > 0:
            return _fail(409, "ALREADY_HANDED_OFF", "Đơn đã có Delivery Note xác nhận, cấm sửa (OPEN-09).")

        old_so = frappe.get_doc("Sales Order", old_so_name)
        if old_so.docstatus != 1 or float(old_so.per_delivered or 0) > 0:
            return _fail(409, "ALREADY_HANDED_OFF", "Sales Order không còn ở trạng thái chưa bàn giao.")

        wb_err = _check_pre_handoff_shipment_boundary(data, old_so)
        if wb_err is not None:
            return wb_err

        # Nhánh 1: Chỉ sửa thông tin người nhận / địa chỉ giao hàng (allow_on_submit=1)
        if mode == "shipping_info":
            rec = _as_dict(data.get("receiver_info"))
            if not rec:
                return _fail(422, "MISSING_RECEIVER_INFO", "Thiếu receiver_info khi sửa thông tin giao hàng.")
            with authorized_rpc_context("amend_shipping_info"):
                with elevated_internal_erp_call():
                    old_so.flags.ignore_permissions = True
                    if "receiver_name" in rec:
                        old_so.custom_receiver_name = str(rec.get("receiver_name") or "")
                    if "receiver_phone" in rec:
                        old_so.custom_receiver_phone = str(rec.get("receiver_phone") or "")
                    if "shipping_address" in rec:
                        old_so.custom_shipping_address = str(rec.get("shipping_address") or "")
                    if "shipping_note" in rec:
                        old_so.custom_shipping_note = str(rec.get("shipping_note") or "")
                    old_so.save(ignore_permissions=True)
            new_rev = int(order_lock["current_revision"]) + 1
            frappe.db.sql(
                f"UPDATE `{TABLE_ORDER_LOCK}` SET current_revision = %s, updated_at = NOW() WHERE cskh_order_id = %s",
                (new_rev, cskh_order_id),
            )
            resp = {
                "ok": True,
                "branch": "shipping_info",
                "cskh_order_id": cskh_order_id,
                "sales_order": old_so.name,
                "revision": new_rev,
                "idempotent_replay": False,
            }
            finalize_idempotency_slot(idem_key, "Sales Order", old_so.name, resp)
            frappe.db.commit()
            return resp

        # Nhánh 2 & 3: Sửa sản phẩm / số lượng / đổi hoặc giữ hoặc gỡ voucher
        cskh_contact_id = str(data.get("cskh_contact_id") or old_so.custom_cskh_contact_id or "").strip()
        if not cskh_contact_id:
            return _fail(422, "MISSING_CSKH_CONTACT_ID", "Thiếu cskh_contact_id khi sửa đơn.")
        price_list = str(data.get("price_list") or old_so.selling_price_list).strip()
        raw_new_items = _as_list(data.get("items"))
        if not raw_new_items:
            return _fail(422, "EMPTY_ORDER_ITEMS", "Danh sách sản phẩm khi sửa đơn không được trống.")

        configured_whs = resolve_configured_warehouses(old_so.company)
        default_wh = str(configured_whs.get("WH_MAIN") or "").strip()
        new_items: list[dict[str, Any]] = []
        for raw_it in raw_new_items:
            if not isinstance(raw_it, dict):
                return _fail(422, "INVALID_CART_LINE", "Dòng sản phẩm không hợp lệ.")
            ic = str(raw_it.get("item_code") or "").strip()
            wh = str(raw_it.get("warehouse") or default_wh).strip()
            if not ic or not wh:
                return _fail(422, "MISSING_ITEM_OR_WAREHOUSE", "Thiếu item_code hoặc warehouse.")
            if not frappe.db.exists("Item", ic):
                return _fail(404, "ITEM_NOT_FOUND", f"Không tồn tại SKU '{ic}'.")
            if not frappe.db.exists("Warehouse", wh):
                return _fail(404, "WAREHOUSE_NOT_FOUND", f"Không tồn tại kho '{wh}'.")
            new_items.append({"item_code": ic, "warehouse": wh, "qty": raw_it.get("qty")})

        new_voucher_code = data.get("voucher_code")
        expected_quote_hash = str(data.get("expected_quote_hash") or "").strip() or None

        # Tầng 4 & 5: Khóa HỢP của cặp kho cũ và cặp kho mới theo (item_code, warehouse) ASC
        old_pairs = {(str(r.item_code), str(r.warehouse)) for r in old_so.items}
        new_pairs = {(str(it["item_code"]), str(it["warehouse"])) for it in new_items}
        bins_state, holds_state = lock_bins_and_holds(list(old_pairs | new_pairs))

        # Chặn tăng số lượng hoặc thêm mới SKU đang bị khóa kiểm kê (Stock Hold)
        old_qty_map: dict[tuple[str, str], float] = {}
        for r in old_so.items:
            k = (str(r.item_code), str(r.warehouse))
            old_qty_map[k] = old_qty_map.get(k, 0.0) + float(r.qty)
        new_qty_map: dict[tuple[str, str], float] = {}
        for it in new_items:
            q_int, q_err = _parse_strict_int_qty(
                it["qty"],
                allow_zero=False,
                error_code="INVALID_ITEM_QTY",
                label=f"qty của '{it['item_code']}'",
                do_rollback=True,
            )
            if q_err is not None or q_int is None:
                return q_err  # type: ignore[return-value]
            k = (str(it["item_code"]), str(it["warehouse"]))
            new_qty_map[k] = new_qty_map.get(k, 0.0) + float(q_int)

        for pair, nq in sorted(new_qty_map.items()):
            if nq > old_qty_map.get(pair, 0.0) + 1e-6:
                h = holds_state.get(pair)
                if h and h.get("status") == "ACTIVE":
                    return _fail(
                        409,
                        "SKU_ON_STOCK_DISCREPANCY_HOLD",
                        f"SKU '{pair[0]}' tại '{pair[1]}' đang bị khóa bán kiểm kê, không được tăng SL hoặc thêm mới.",
                    )

        # Tầng 6: Khóa CẢ policy cũ lẫn ứng viên policy mới theo policy_code ASC chống deadlock!
        old_usage_rows = frappe.db.sql(
            "SELECT policy_code FROM `tabCSKH Coupon Usage` WHERE sales_order = %s AND status = 'active'",
            (old_so.name,),
        )
        old_policy_code = str(old_usage_rows[0][0]) if old_usage_rows else None
        cand_policies = get_candidate_policy_codes(new_voucher_code)
        if old_policy_code:
            cand_policies.append(old_policy_code)
        locked_pols = lock_policies(cand_policies)

        raw_ship_fee = (
            data["shipping_fee_vnd"]
            if "shipping_fee_vnd" in data and data["shipping_fee_vnd"] is not None
            else (old_so.custom_shipping_fee_original or 0)
        )
        raw_ship_disc = (
            data["shipping_discount_vnd"]
            if "shipping_discount_vnd" in data and data["shipping_discount_vnd"] is not None
            else (old_so.custom_shipping_fee_discount or 0)
        )
        raw_prepaid = data.get("prepaid_vnd", 0)

        # Tái tính khuyến mãi loại trừ chính đơn hiện tại khỏi bộ đếm sử dụng (INV-05)
        try:
            quote = compute_canonical_quote(
                cskh_contact_id=cskh_contact_id,
                price_list=price_list,
                items=new_items,
                company=old_so.company,
                customer=old_so.customer,
                voucher_code=new_voucher_code,
                shipping_fee_vnd=raw_ship_fee,
                shipping_discount_vnd=raw_ship_disc,
                prepaid_vnd=raw_prepaid,
                exclude_sales_order=old_so.name,
                exclude_cskh_order_id=cskh_order_id,
                locked_policies=locked_pols,
                check_live_stock=False,
                verify_in_memory_so=False,
            )
        except frappe.ValidationError as exc:
            msg = str(exc)
            code = msg.split(":")[0] if ":" in msg else "PROMO_NO_LONGER_ELIGIBLE"
            return _fail(_quote_error_http_status(code), code, msg)

        if expected_quote_hash and quote["quote_hash"] != expected_quote_hash:
            return _fail(
                409,
                "PRICE_OR_PROMO_CHANGED",
                "Báo giá sau sửa đơn thay đổi so với báo giá đã xác nhận với khách.",
                extra={"expected_quote_hash": expected_quote_hash, "live_quote_hash": quote["quote_hash"]},
            )

        # Kiểm tra tồn khả dụng cho giỏ mới (cộng lại đúng lượng SRE cũ của chính đơn này!)
        for pair, need in sorted(new_qty_map.items()):
            b = bins_state[pair]
            avail_after_release = (
                float(b["actual_qty"] or 0.0) - float(b["active_sre_qty"] or 0.0) + old_qty_map.get(pair, 0.0)
            )
            if avail_after_release + 1e-6 < need:
                return _fail(
                    417,
                    "INSUFFICIENT_STOCK",
                    f"Không đủ tồn khả dụng khi sửa đơn cho '{pair[0]}' ({avail_after_release} < {need}).",
                    extra={"item_code": pair[0], "warehouse": pair[1], "available": avail_after_release, "requested": need},
                )

        same_policy = quote.get("applied_policy_code") == old_policy_code
        same_discount = int(quote.get("promo_discount_vnd") or 0) == int(old_so.custom_promo_discount_vnd or 0)
        # Chỉ dùng in-place update_child_qty_rate khi không có khuyến mãi và không có trùng nhiều dòng cùng (SKU, kho)
        distinct_new_keys = {(it["item_code"], it["warehouse"]) for it in quote["items"]}
        use_in_place = (
            same_policy
            and same_discount
            and old_policy_code is None
            and int(quote.get("promo_discount_vnd") or 0) == 0
            and len(distinct_new_keys) == len(quote["items"])
            and not bool(data.get("force_cancel_amend"))
        )

        if use_in_place:
            old_row_by_key = {(str(r.item_code), str(r.warehouse)): r for r in old_so.items}
            items_unchanged = len(old_so.items) == len(quote["items"]) and all(
                (it["item_code"], it["warehouse"]) in old_row_by_key
                and abs(float(old_row_by_key[(it["item_code"], it["warehouse"])].qty) - float(it["qty"])) <= 1e-6
                and abs(float(old_row_by_key[(it["item_code"], it["warehouse"])].rate) - float(it["erp_rate_6dp"])) <= 1e-6
                for it in quote["items"]
            )
            trans_items = []
            for it in quote["items"]:
                k = (it["item_code"], it["warehouse"])
                row_payload: dict[str, Any] = {
                    "item_code": it["item_code"],
                    "warehouse": it["warehouse"],
                    "qty": it["qty"],
                    "rate": it["erp_rate_6dp"],
                    "delivery_date": str(old_so.delivery_date),
                }
                if k in old_row_by_key:
                    row_payload["docname"] = old_row_by_key[k].name
                    row_payload["name"] = old_row_by_key[k].name
                trans_items.append(row_payload)

            so_header_updates: dict[str, Any] = {
                "custom_quote_hash": quote["quote_hash"],
                "custom_shipping_fee_original": int(quote.get("shipping_fee_vnd") or 0),
                "custom_shipping_fee_discount": int(quote.get("shipping_discount_vnd") or 0),
            }
            if data.get("receiver_info"):
                rec_in = _as_dict(data.get("receiver_info"))
                if "receiver_name" in rec_in:
                    so_header_updates["custom_receiver_name"] = str(rec_in.get("receiver_name") or "")
                if "receiver_phone" in rec_in:
                    so_header_updates["custom_receiver_phone"] = str(rec_in.get("receiver_phone") or "")
                if "shipping_address" in rec_in:
                    so_header_updates["custom_shipping_address"] = str(rec_in.get("shipping_address") or "")
                if "shipping_note" in rec_in:
                    so_header_updates["custom_shipping_note"] = str(rec_in.get("shipping_note") or "")

            try:
                with authorized_rpc_context("amend_in_place", locked_bins=set(bins_state.keys())):
                    with elevated_internal_erp_call():
                        if not items_unchanged:
                            _core_update_child_qty_rate("Sales Order", json.dumps(trans_items), old_so.name)
                        frappe.db.set_value(
                            "Sales Order",
                            old_so.name,
                            so_header_updates,
                            update_modified=False,
                        )
                updated_so = frappe.get_doc("Sales Order", old_so.name)
                sres = verify_full_sre(updated_so.name, quote["items"])
                if abs(float(updated_so.grand_total) - float(quote["goods_net_total_vnd"])) > 1e-6:
                    return _fail(422, "VND_TOTAL_MISMATCH_AFTER_UPDATE_ITEMS", "Tổng tiền lệch sau update_child_qty_rate.")
            except Exception as exc:
                if "SRE_INCOMPLETE" in str(exc) or "INSUFFICIENT" in str(exc):
                    return _fail(417, "INSUFFICIENT_STOCK", str(exc))
                raise

            sync_locked_bins_reserved_stock(bins_state.keys())
            new_rev = int(order_lock["current_revision"]) + 1
            frappe.db.sql(
                f"UPDATE `{TABLE_ORDER_LOCK}` SET current_revision = %s, updated_at = NOW() WHERE cskh_order_id = %s",
                (new_rev, cskh_order_id),
            )
            resp = {
                "ok": True,
                "branch": "update_child_qty_rate_wrapped",
                "cskh_order_id": cskh_order_id,
                "sales_order": updated_so.name,
                "previous_sales_order": old_so.name,
                "revision": new_rev,
                "erp_grand_total": float(updated_so.grand_total),
                "quote": quote,
                "sre_names": [r["name"] for r in sres],
                "idempotent_replay": False,
            }
            finalize_idempotency_slot(idem_key, "Sales Order", updated_so.name, resp)
            frappe.db.commit()
            return resp

        # Nhánh 3: Cancel & Amend nguyên tử trong ĐÚNG 1 MariaDB TX (không hở cửa sổ rò rỉ SRE hay voucher!)
        amend_reason = str(data.get("amend_reason") or f"Amend order by {api_caller}").strip()
        receiver_payload = (
            _as_dict(data.get("receiver_info"))
            if data.get("receiver_info")
            else {
                "receiver_name": old_so.custom_receiver_name,
                "receiver_phone": old_so.custom_receiver_phone,
                "shipping_address": old_so.custom_shipping_address,
                "shipping_note": old_so.custom_shipping_note,
            }
        )
        try:
            with authorized_rpc_context("amend_cancel_and_recreate", locked_bins=set(bins_state.keys())):
                with elevated_internal_erp_call():
                    old_so.flags.ignore_permissions = True
                    old_so.cancel()
                    released_usage = _release_coupon_usage_strict(
                        old_so.name,
                        release_reason=f"order_amended: {amend_reason}",
                    )
                    new_so, sres = _build_and_submit_so(
                        company=old_so.company,
                        customer=old_so.customer,
                        cskh_order_id=cskh_order_id,
                        cskh_contact_id=cskh_contact_id,
                        idempotency_key=idem_key,
                        quote=quote,
                        amended_from=old_so.name,
                        receiver_info=receiver_payload,
                    )
                    orig_cid = (
                        str(released_usage["original_cskh_contact_id"])
                        if released_usage and released_usage.get("cskh_contact_id") == cskh_contact_id
                        else cskh_contact_id
                    )
                    merged_json = (
                        released_usage.get("merged_from_contact_ids_json")
                        if released_usage and released_usage.get("cskh_contact_id") == cskh_contact_id
                        else None
                    )
                    usage_name = _record_coupon_usage(
                        policy_code=quote.get("applied_policy_code"),
                        voucher_code=quote.get("applied_voucher_code"),
                        cskh_contact_id=cskh_contact_id,
                        original_cskh_contact_id=orig_cid,
                        merged_from_contact_ids_json=merged_json,
                        cskh_order_id=cskh_order_id,
                        sales_order=new_so.name,
                        discount_vnd=int(quote.get("promo_discount_vnd") or 0),
                        idempotency_key=idem_key,
                    )

            sync_locked_bins_reserved_stock(bins_state.keys())
            new_rev = int(order_lock["current_revision"]) + 1
            frappe.db.sql(
                f"""
                UPDATE `{TABLE_ORDER_LOCK}`
                SET active_sales_order = %s,
                    current_revision = %s,
                    status = 'CONFIRMED',
                    updated_at = NOW()
                WHERE cskh_order_id = %s
                """,
                (new_so.name, new_rev, cskh_order_id),
            )
            resp = {
                "ok": True,
                "branch": "cancel_and_amend_atomic",
                "cskh_order_id": cskh_order_id,
                "sales_order": new_so.name,
                "previous_sales_order": old_so.name,
                "revision": new_rev,
                "erp_grand_total": float(new_so.grand_total),
                "coupon_usage": usage_name,
                "quote": quote,
                "sre_names": [r["name"] for r in sres],
                "idempotent_replay": False,
            }
            finalize_idempotency_slot(idem_key, "Sales Order", new_so.name, resp)
            frappe.db.commit()
            return resp
        except Exception as exc:
            if "SRE_INCOMPLETE" in str(exc) or "INSUFFICIENT" in str(exc):
                return _fail(417, "INSUFFICIENT_STOCK", str(exc))
            if "COUPON_" in str(exc):
                return _fail(409, "COUPON_LEDGER_INTEGRITY_ERROR", str(exc))
            raise

    return run_with_deadlock_retry(_tx)


# ==============================================================================
# 4. RPC Hủy đơn hàng nguyên tử trước bàn giao (DH-09, TK-08, OPEN-09, INV-07, INV-08)
# ==============================================================================


@frappe.whitelist(methods=["POST"])
def cancel_sales_order_atomic(payload: Any = None, **kwargs: Any) -> dict[str, Any]:
    """Hủy `Sales Order` trước bàn giao, giải phóng `100%` `SRE` và hoàn đúng `1` lượt voucher (`INV-07`)."""
    api_caller = require_rpc_caller()
    data = _extract_payload(payload, **kwargs)

    idem_key = str(data.get("idempotency_key") or "").strip()
    cskh_order_id = str(data.get("cskh_order_id") or "").strip()
    cancel_reason = str(data.get("cancel_reason") or data.get("reason") or "").strip()
    cskh_actor = str(data.get("cskh_actor") or "").strip()
    expected_revision = data.get("expected_revision")

    if not idem_key:
        return _fail(422, "MISSING_IDEMPOTENCY_KEY", "Thiếu idempotency_key bắt buộc.", do_rollback=False)
    if not cskh_order_id:
        return _fail(422, "MISSING_CSKH_ORDER_ID", "Thiếu cskh_order_id bắt buộc.", do_rollback=False)
    if len(cancel_reason) < 3:
        return _fail(
            422,
            "CANCEL_REASON_REQUIRED",
            "Bắt buộc cung cấp lý do hủy đơn (cancel_reason tối thiểu 3 ký tự) để lưu kiểm toán (DH-09).",
            do_rollback=False,
        )

    server_hash = compute_request_hash(data)
    mismatch_client = _verify_client_hash_if_present(data, server_hash)
    if mismatch_client:
        return mismatch_client

    def _tx(_attempt: int) -> dict[str, Any]:
        begin_fresh_tx()

        slot_state, replay_resp = acquire_idempotency_slot(idem_key, "cancel_order", server_hash)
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
                "Không được hủy trực tiếp đơn đã bàn giao xuất kho (OPEN-09).",
                extra={"delivery_note": order_lock.get("delivery_note")},
            )
        if order_lock["status"] == "CANCELLED":
            return _fail(409, "ALREADY_CANCELLED", f"Đơn '{cskh_order_id}' đã được hủy trước đó.")
        if order_lock["status"] != "CONFIRMED" or not order_lock.get("active_sales_order"):
            return _fail(
                409,
                "ORDER_NOT_CANCELLABLE",
                f"Đơn '{cskh_order_id}' ở trạng thái '{order_lock['status']}', không thể hủy.",
            )
        if expected_revision is not None and str(expected_revision).strip() != "" and int(expected_revision) != int(order_lock["current_revision"]):
            return _fail(
                409,
                "STALE_ORDER_REVISION",
                f"expected_revision={expected_revision} != current_revision={order_lock['current_revision']}.",
                extra={"current_revision": int(order_lock["current_revision"])},
            )

        so_name = str(order_lock["active_sales_order"])
        frappe.db.sql("SELECT name FROM `tabSales Order` WHERE name = %s FOR UPDATE", (so_name,))
        dn_cnt = int(
            frappe.db.sql(
                """
                SELECT COUNT(*) FROM `tabDelivery Note Item` dni
                INNER JOIN `tabDelivery Note` dn ON dn.name = dni.parent
                WHERE dni.against_sales_order = %s AND dn.docstatus = 1 AND dn.is_return = 0
                """,
                (so_name,),
            )[0][0]
            or 0
        )
        if dn_cnt > 0:
            return _fail(409, "ALREADY_HANDED_OFF", "Đã tồn tại Delivery Note xác nhận, cấm hủy đơn.")

        so = frappe.get_doc("Sales Order", so_name)
        if so.docstatus != 1 or float(so.per_delivered or 0) > 0:
            return _fail(409, "ALREADY_HANDED_OFF", "Sales Order không còn ở trạng thái chưa bàn giao.")

        wb_err = _check_pre_handoff_shipment_boundary(data, so)
        if wb_err is not None:
            return wb_err

        # Tầng 4 & 5: Khóa tabItem -> tabBin -> tabCSKH Stock Hold
        bin_pairs = [(str(r.item_code), str(r.warehouse)) for r in so.items]
        bins_state, _ = lock_bins_and_holds(bin_pairs)

        # Tầng 6: Khóa CSKH Promotion Policy theo policy_code ASC trước khi hoàn lượt
        usage_pols = [
            str(r[0])
            for r in frappe.db.sql(
                "SELECT policy_code FROM `tabCSKH Coupon Usage` WHERE sales_order = %s AND status = 'active'",
                (so.name,),
            )
            if r and r[0]
        ]
        lock_policies(usage_pols)

        audit_actor = f"{cskh_actor} ({api_caller})" if cskh_actor else api_caller
        try:
            with authorized_rpc_context("cancel_order", locked_bins=set(bins_state.keys())):
                with elevated_internal_erp_call():
                    so.flags.ignore_permissions = True
                    so.cancel()
                    released_usage = _release_coupon_usage_strict(
                        so.name,
                        release_reason=f"cancelled_by={audit_actor}: {cancel_reason}",
                    )
                    frappe.get_doc(
                        {
                            "doctype": "Comment",
                            "comment_type": "Info",
                            "reference_doctype": "Sales Order",
                            "reference_name": so.name,
                            "content": f"[CSKH Cancel] actor={audit_actor} | reason={cancel_reason}",
                        }
                    ).insert(ignore_permissions=True)
        except frappe.ValidationError as exc:
            if "COUPON_" in str(exc):
                return _fail(409, "COUPON_LEDGER_INTEGRITY_ERROR", str(exc))
            raise

        # Xác minh 100% SRE của đơn đã hủy được giải phóng về 0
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
            return _fail(500, "SRE_NOT_RELEASED_ON_CANCEL", f"Còn {rem_sre} đơn vị SRE chưa giải phóng sau hủy đơn.")

        sync_locked_bins_reserved_stock(bins_state.keys())
        new_rev = int(order_lock["current_revision"]) + 1
        frappe.db.sql(
            f"""
            UPDATE `{TABLE_ORDER_LOCK}`
            SET active_sales_order = NULL,
                current_revision = %s,
                status = 'CANCELLED',
                updated_at = NOW()
            WHERE cskh_order_id = %s
            """,
            (new_rev, cskh_order_id),
        )
        resp = {
            "ok": True,
            "cskh_order_id": cskh_order_id,
            "cancelled_sales_order": so.name,
            "revision": new_rev,
            "released_coupon_policy": released_usage["policy_code"] if released_usage else None,
            "cancel_reason": cancel_reason,
            "cancelled_by": audit_actor,
            "refund_status": "NO_AUTO_REFUND",
            "refund_auto_marked": False,
            "idempotent_replay": False,
        }
        finalize_idempotency_slot(idem_key, "Sales Order", so.name, resp)
        frappe.db.commit()
        return resp

    return run_with_deadlock_retry(_tx)
