"""API nền tảng (WP-PE-01) và xuất khẩu thống nhất RPC Kho (WP-PE-04), Khuyến mãi & Đơn hàng (WP-PE-03) của `cskh_commerce`."""
from __future__ import annotations

from decimal import Decimal, InvalidOperation
from typing import Any

import frappe

from cskh_commerce import __version__
from cskh_commerce.guards import (
    ALL_GUARDED_DOCTYPES,
    API_ROLE,
    RPC_ONLY_DOCTYPES,
    SHARED_LOCK_MASTER_DOCTYPES,
    authorized_rpc_context,
    begin_break_glass_session,
    end_break_glass_session,
    get_active_break_glass_session,
    get_configured_api_users,
    require_administrator_only,
    require_rpc_caller,
)
from cskh_commerce.inventory_rpc import (
    deliver_order_atomic,
    get_sellable_stock,
    lookup_idempotency,
    post_stock_entry_atomic,
    reconcile_bin_vs_sle_sre,
    reconcile_stock_controlled,
    release_stock_hold_controlled,
    return_goods_atomic,
)
from cskh_commerce.locks import (
    TABLE_BREAK_GLASS_AUDIT,
    begin_fresh_tx,
    lock_item_and_bins_shared,
    lock_item_price_shared,
    run_with_deadlock_retry,
)
from cskh_commerce.order_rpc import (
    amend_sales_order_atomic,
    cancel_sales_order_atomic,
    confirm_sales_order_atomic,
    quote_order,
)
from cskh_commerce.promo_rpc import (
    create_promotion_policy,
    get_promotion_policy,
    list_promotion_policies,
    reconcile_coupon_usage,
    set_promotion_policy_status,
    sync_coupon_usage_contact_merge,
    update_promotion_policy,
)

INVENTORY_RPC_NAMES: tuple[str, ...] = (
    "get_sellable_stock",
    "post_stock_entry_atomic",
    "deliver_order_atomic",
    "return_goods_atomic",
    "reconcile_stock_controlled",
    "release_stock_hold_controlled",
    "lookup_idempotency",
    "reconcile_bin_vs_sle_sre",
)

PROMO_RPC_NAMES: tuple[str, ...] = (
    "create_promotion_policy",
    "update_promotion_policy",
    "set_promotion_policy_status",
    "get_promotion_policy",
    "list_promotion_policies",
    "sync_coupon_usage_contact_merge",
    "reconcile_coupon_usage",
)

ORDER_RPC_NAMES: tuple[str, ...] = (
    "quote_order",
    "confirm_sales_order_atomic",
    "amend_sales_order_atomic",
    "cancel_sales_order_atomic",
)

__all__ = [
    "amend_sales_order_atomic",
    "begin_break_glass",
    "cancel_sales_order_atomic",
    "confirm_sales_order_atomic",
    "create_promotion_policy",
    "deliver_order_atomic",
    "end_break_glass",
    "get_break_glass_audit",
    "get_promotion_policy",
    "get_sellable_stock",
    "health_check",
    "list_promotion_policies",
    "lookup_idempotency",
    "post_stock_entry_atomic",
    "quote_order",
    "reconcile_bin_vs_sle_sre",
    "reconcile_coupon_usage",
    "reconcile_stock_controlled",
    "release_stock_hold_controlled",
    "return_goods_atomic",
    "set_item_price_atomic",
    "set_item_status_atomic",
    "set_promotion_policy_status",
    "sync_coupon_usage_contact_merge",
    "update_promotion_policy",
]


@frappe.whitelist(methods=["GET", "POST"])
def health_check() -> dict[str, Any]:
    """Kiểm tra trạng thái vận hành của `cskh_commerce` (chỉ dành cho API Role hợp lệ)."""
    caller = require_rpc_caller()
    from cskh_commerce.schema import MANAGED_DOCTYPES, TD01_PRECISION_TARGETS, TECHNICAL_LOCK_TABLES

    doctypes_ready = all(bool(frappe.db.exists("DocType", dt)) for dt in MANAGED_DOCTYPES)
    tables_ready = all(bool(frappe.db.sql("SHOW TABLES LIKE %s", (t,))) for t in TECHNICAL_LOCK_TABLES)
    td01_ready = all(
        str(frappe.db.get_value("Property Setter", f"{dt}-{fn}-precision", "value") or "") == "6"
        for dt, fn in TD01_PRECISION_TARGETS
    )
    return {
        "ok": True,
        "app": "cskh_commerce",
        "version": __version__,
        "caller": caller,
        "api_role": API_ROLE,
        "configured_api_users_count": len(get_configured_api_users()),
        "rpc_only_doctypes": sorted(RPC_ONLY_DOCTYPES),
        "shared_lock_master_doctypes": sorted(SHARED_LOCK_MASTER_DOCTYPES),
        "all_guarded_doctypes_count": len(ALL_GUARDED_DOCTYPES),
        "schema_ready": bool(doctypes_ready and tables_ready and td01_ready),
        "inventory_rpcs": list(INVENTORY_RPC_NAMES),
        "promo_rpcs": list(PROMO_RPC_NAMES),
        "order_rpcs": list(ORDER_RPC_NAMES),
        "warehouses": frappe.conf.get("cskh_commerce_warehouses") or {},
        "break_glass_active": get_active_break_glass_session("Administrator") is not None,
    }


@frappe.whitelist(methods=["POST"])
def set_item_status_atomic(item_code: str, disabled: int | bool) -> dict[str, Any]:
    """Cập nhật trạng thái kinh doanh (`Item.disabled`) nguyên tử với khóa `tabItem -> tabBin` + deadlock retry."""
    require_rpc_caller()
    code = str(item_code or "").strip()
    if not code:
        frappe.throw("Thiếu item_code.", frappe.ValidationError)
    disabled_flag = 1 if int(bool(int(disabled) if isinstance(disabled, str) and disabled.isdigit() else disabled)) else 0

    def _exec(_attempt: int) -> dict[str, Any]:
        begin_fresh_tx()
        with authorized_rpc_context("set_item_status_atomic"):
            locked = lock_item_and_bins_shared(code)
            if locked["item"] is None:
                frappe.throw(f"Không tìm thấy sản phẩm '{code}'.", frappe.DoesNotExistError)
            doc = frappe.get_doc("Item", code)
            prev_disabled = int(bool(doc.disabled))
            if prev_disabled != disabled_flag:
                doc.disabled = disabled_flag
                doc.save()
                frappe.db.commit()
            return {
                "ok": True,
                "item_code": code,
                "previous_disabled": prev_disabled,
                "disabled": int(bool(doc.disabled)),
                "locked_bins_count": len(locked["bins"]),
            }

    return run_with_deadlock_retry(_exec)


@frappe.whitelist(methods=["POST"])
def set_item_price_atomic(
    item_code: str,
    price_list: str,
    price_list_rate: int | float | str,
    currency: str = "VND",
    selling: int = 1,
) -> dict[str, Any]:
    """Upsert giá bán nguyên tử với khóa chung `tabItem -> tabBin -> tabItem Price` + deadlock retry."""
    require_rpc_caller()
    code = str(item_code or "").strip()
    pl = str(price_list or "").strip()
    cur = str(currency or "VND").strip().upper()
    if not code or not pl:
        frappe.throw("Thiếu item_code hoặc price_list.", frappe.ValidationError)

    try:
        dec_rate = Decimal(str(price_list_rate))
    except InvalidOperation:
        frappe.throw(f"Giá bán không hợp lệ: {price_list_rate!r}.", frappe.ValidationError)
    if dec_rate < 0:
        frappe.throw("Giá bán (price_list_rate) không được nhỏ hơn 0.", frappe.ValidationError)
    if cur == "VND" and dec_rate != dec_rate.to_integral_value():
        frappe.throw(
            f"INVALID_VND_PRICE: Giá bán VND phải là số nguyên (nhận được {price_list_rate}).",
            frappe.ValidationError,
        )
    rate_value = int(dec_rate) if cur == "VND" else float(dec_rate)
    selling_flag = 1 if int(selling) else 0

    def _exec(_attempt: int) -> dict[str, Any]:
        begin_fresh_tx()
        with authorized_rpc_context("set_item_price_atomic"):
            locked = lock_item_price_shared(code, pl)
            if locked["item"] is None:
                frappe.throw(f"Không tìm thấy sản phẩm '{code}'.", frappe.DoesNotExistError)

            # ERPNext tự điền valid_from = today() khi tạo Item Price nên chỉ lọc bỏ bản ghi theo lô
            # hoặc có ngày kết thúc hiệu lực (valid_upto) cố định.
            existing = next(
                (
                    r
                    for r in locked["price_rows"]
                    if int(bool(r.get("selling", 0))) == selling_flag
                    and not r.get("batch_no")
                    and not r.get("valid_upto")
                ),
                None,
            )
            if existing is not None:
                doc = frappe.get_doc("Item Price", existing["name"])
                prev_rate = doc.price_list_rate
                doc.price_list_rate = rate_value
                doc.currency = cur
                doc.save()
                action = "updated"
            else:
                prev_rate = None
                doc = frappe.new_doc("Item Price")
                doc.item_code = code
                doc.price_list = pl
                doc.currency = cur
                doc.selling = selling_flag
                doc.price_list_rate = rate_value
                doc.insert()
                action = "created"
            frappe.db.commit()
            return {
                "ok": True,
                "action": action,
                "item_price": doc.name,
                "item_code": code,
                "price_list": pl,
                "currency": cur,
                "previous_rate": prev_rate,
                "price_list_rate": doc.price_list_rate,
                "locked_bins_count": len(locked["bins"]),
            }

    return run_with_deadlock_retry(_exec)


@frappe.whitelist(methods=["POST"])
def begin_break_glass(reason: str, ticket_ref: str, ttl_minutes: int = 15) -> dict[str, Any]:
    """Mở cửa sổ bảo trì khẩn cấp DA-06 (chỉ `Administrator`, có thời hạn tối đa 30 phút)."""
    return begin_break_glass_session(reason=reason, ticket_ref=ticket_ref, ttl_minutes=int(ttl_minutes))


@frappe.whitelist(methods=["POST"])
def end_break_glass(session_id: str, reconciliation_note: str) -> dict[str, Any]:
    """Đóng cửa sổ bảo trì khẩn cấp DA-06 kèm ghi chú đối soát."""
    return end_break_glass_session(session_id=session_id, reconciliation_note=reconciliation_note)


@frappe.whitelist(methods=["GET", "POST"])
def get_break_glass_audit(session_id: str | None = None, limit: int = 50) -> dict[str, Any]:
    """Đọc nhật ký kiểm toán break-glass DA-06 (chỉ `Administrator`)."""
    require_administrator_only()
    lim = max(1, min(int(limit), 200))
    if not frappe.db.sql("SHOW TABLES LIKE %s", (TABLE_BREAK_GLASS_AUDIT,)):
        return {"ok": True, "active_session": None, "events": []}
    if session_id:
        rows = frappe.db.sql(
            f"""
            SELECT id, session_id, event_type, actor, reason, ticket_ref,
                   target_doctype, target_name, hook_method, reconciliation_note,
                   expires_at, created_at
            FROM `{TABLE_BREAK_GLASS_AUDIT}`
            WHERE session_id = %s
            ORDER BY id ASC
            LIMIT %s
            """,
            (str(session_id), lim),
            as_dict=True,
        )
    else:
        rows = frappe.db.sql(
            f"""
            SELECT id, session_id, event_type, actor, reason, ticket_ref,
                   target_doctype, target_name, hook_method, reconciliation_note,
                   expires_at, created_at
            FROM `{TABLE_BREAK_GLASS_AUDIT}`
            ORDER BY id DESC
            LIMIT %s
            """,
            (lim,),
            as_dict=True,
        )
    return {
        "ok": True,
        "active_session": get_active_break_glass_session("Administrator"),
        "events": rows,
    }
