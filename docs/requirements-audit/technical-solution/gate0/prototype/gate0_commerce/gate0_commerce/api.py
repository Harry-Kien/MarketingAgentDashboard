"""RPC thương mại & tồn kho nguyên tử cho nguyên mẫu Gate 0 (ánh xạ 1-1 sang cskh_commerce/api/*).

Tất cả RPC tuân thủ:
- TI-F01: Server-side SHA-256 payload hash, idempotency xử lý race 2 request đồng thời,
          Order Lock chống 2 SO active dù khác key, expected_revision chống ghi đè stale.
- TI-F02: Tiền tệ VND Decimal + ROUND_HALF_UP + Largest Remainder + xác minh khớp 0đ trước commit.
- TI-F03: Mọi đường ghi đi qua RPC có xác thực danh tính + ngữ cảnh không giả mạo + thứ tự khóa toàn cục
          + rollback đầy đủ trước retry deadlock (1213/1205).
- TI-F05: Trả hàng khóa Delivery Note gốc + DN Item + Bin đích, hỗ trợ 1 request nhiều kho (WH_MAIN + WH_DAMAGED).
- TI-F06: Kiểm kê counted_qty < reserved_stock commit bền vững sự kiện & Stock Hold trước khi trả 409.
"""
from __future__ import annotations

import json
import time
from datetime import date, timedelta
from typing import Any

import frappe
from erpnext.controllers.accounts_controller import update_child_qty_rate as _core_update_child_qty_rate
from erpnext.selling.doctype.sales_order.sales_order import make_delivery_note as _core_make_delivery_note
from erpnext.stock.doctype.delivery_note.delivery_note import make_sales_return as _core_make_sales_return

from gate0_commerce.guards import authorized_rpc_context, elevated_internal_erp_call, require_rpc_caller
from gate0_commerce.locks import (
    acquire_idempotency_slot,
    begin_fresh_tx,
    compute_request_hash,
    ensure_gate0_tables,
    finalize_idempotency_slot,
    lock_bins_and_holds,
    lock_delivery_note_and_items,
    lock_order_record,
    lock_policies,
    run_with_deadlock_retry,
)
from gate0_commerce.pricing import (
    compute_canonical_quote,
    compute_partial_return_refund_vnd,
    compute_unit_values_6dp,
)


def _as_dict(val: Any) -> dict[str, Any]:
    if isinstance(val, str):
        return json.loads(val)
    if isinstance(val, dict):
        return dict(val)
    return {}


def _as_list(val: Any) -> list[Any]:
    if isinstance(val, str):
        return json.loads(val)
    if isinstance(val, list):
        return list(val)
    return []


def _fail(
    http_status: int,
    error_code: str,
    message: str,
    *,
    extra: dict[str, Any] | None = None,
    do_rollback: bool = True,
) -> dict[str, Any]:
    if do_rollback:
        frappe.db.rollback()
    frappe.local.response["http_status_code"] = http_status
    body: dict[str, Any] = {"ok": False, "error_code": error_code, "message": message}
    if extra:
        body.update(extra)
    return body


def _verify_client_hash_if_present(payload: dict[str, Any], server_hash: str) -> dict[str, Any] | None:
    client_hash = payload.get("client_request_hash")
    if client_hash and str(client_hash) != server_hash:
        return _fail(
            409,
            "CLIENT_REQUEST_HASH_MISMATCH",
            "Hash client gửi không khớp canonical payload tính tại server.",
            extra={"server_hash": server_hash, "client_hash": client_hash},
        )
    return None


def _get_active_policy_codes_for_quote(voucher_code: str | None) -> list[str]:
    if voucher_code:
        rows = frappe.db.sql(
            "SELECT policy_code FROM `tabGate0 Promotion Policy` WHERE voucher_code = %s",
            (voucher_code,),
        )
        return [r[0] for r in rows]
    rows = frappe.db.sql(
        "SELECT policy_code FROM `tabGate0 Promotion Policy` WHERE policy_type = 'auto' AND enabled = 1 ORDER BY policy_code ASC"
    )
    return [r[0] for r in rows]


def _verify_full_sre(so_name: str, expected_items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Xác minh cứng 100% SRE đã được tạo cho mọi dòng hàng kho của Sales Order."""
    sre_rows = frappe.db.sql(
        """
        SELECT name, item_code, warehouse, voucher_detail_no, voucher_qty, reserved_qty, delivered_qty, status
        FROM `tabStock Reservation Entry`
        WHERE voucher_type = 'Sales Order' AND voucher_no = %s AND docstatus = 1
          AND status NOT IN ('Cancelled')
        """,
        (so_name,),
        as_dict=True,
    )
    by_pair: dict[tuple[str, str], float] = {}
    for r in sre_rows:
        k = (r["item_code"], r["warehouse"])
        by_pair[k] = by_pair.get(k, 0.0) + float(r["reserved_qty"] or 0)

    req_by_pair: dict[tuple[str, str], float] = {}
    for it in expected_items:
        k = (it["item_code"], it["warehouse"])
        req_by_pair[k] = req_by_pair.get(k, 0.0) + float(it["qty"])

    for pair, needed in req_by_pair.items():
        got = by_pair.get(pair, 0.0)
        if got + 1e-6 < needed:
            frappe.throw(
                f"SRE_INCOMPLETE: SKU '{pair[0]}' kho '{pair[1]}' chỉ giữ được {got}/{needed}.",
                frappe.ValidationError,
            )
    return sre_rows


def _build_and_submit_so(
    *,
    company: str,
    customer: str,
    cskh_order_id: str,
    idempotency_key: str,
    quote: dict[str, Any],
    amended_from: str | None = None,
    receiver_info: dict[str, Any] | None = None,
) -> tuple[Any, list[dict[str, Any]]]:
    today = date.today().isoformat()
    delivery = (date.today() + timedelta(days=2)).isoformat()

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
    so.gate0_cskh_order_id = cskh_order_id
    so.gate0_idempotency_key = idempotency_key
    so.gate0_promo_code = quote.get("applied_policy_code") or ""
    so.gate0_promo_discount_vnd = int(quote.get("promo_discount_vnd") or 0)
    if receiver_info:
        so.gate0_receiver_name = receiver_info.get("receiver_name") or ""
        so.gate0_receiver_phone = receiver_info.get("receiver_phone") or ""
        so.gate0_shipping_address = receiver_info.get("shipping_address") or ""

    for it in quote["items"]:
        so.append(
            "items",
            {
                "item_code": it["item_code"],
                "warehouse": it["warehouse"],
                "qty": it["qty"],
                "delivery_date": delivery,
                "price_list_rate": it["price_list_rate_vnd"],
                "discount_amount": it["erp_discount_amount_6dp"],
                "rate": it["erp_rate_6dp"],
                "gate0_line_discount_vnd": it["line_discount_vnd"],
                "gate0_net_line_total_vnd": it["net_line_total_vnd"],
            },
        )

    so.flags.ignore_permissions = True
    so.set_missing_values()
    # Bảo toàn chính xác giá gốc & chiết khấu 6dp sau set_missing_values()
    for row, it in zip(so.items, quote["items"]):
        row.price_list_rate = it["price_list_rate_vnd"]
        row.discount_percentage = 0
        row.discount_amount = it["erp_discount_amount_6dp"]
        row.rate = it["erp_rate_6dp"]
        row.gate0_line_discount_vnd = it["line_discount_vnd"]
        row.gate0_net_line_total_vnd = it["net_line_total_vnd"]
    so.ignore_pricing_rule = 1
    so.disable_rounded_total = 1
    so.discount_amount = 0
    so.calculate_taxes_and_totals()

    # TI-F02: Chốt cứng khớp 0đ trên từng dòng & tổng đơn chuẩn ERPNext trước khi ghi DB
    for row, it in zip(so.items, quote["items"]):
        if abs(float(row.net_amount) - float(it["net_line_total_vnd"])) > 1e-6:
            frappe.throw(
                f"VND_LINE_MISMATCH: SKU {it['item_code']} ERP net_amount={row.net_amount} != {it['net_line_total_vnd']}",
                frappe.ValidationError,
            )
    if abs(float(so.grand_total) - float(quote["goods_net_total_vnd"])) > 1e-6:
        frappe.throw(
            f"VND_TOTAL_MISMATCH: ERP grand_total={so.grand_total} != {quote['goods_net_total_vnd']}",
            frappe.ValidationError,
        )

    so.insert(ignore_permissions=True)
    so.submit()
    sres = _verify_full_sre(so.name, quote["items"])
    return so, sres


def _release_coupon_usage_strict(sales_order: str) -> dict[str, Any] | None:
    """Hoàn lượt voucher nghiêm ngặt (Bất biến #3: bất thường -> rollback/cảnh báo, KHÔNG dùng GREATEST)."""
    rows = frappe.db.sql(
        """
        SELECT id, policy_code, cskh_contact_id
        FROM `tabGate0 Coupon Usage`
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
            f"COUPON_USAGE_ANOMALY: Phát hiện {len(rows)} bản ghi Coupon Usage active cho '{sales_order}'.",
            frappe.ValidationError,
        )
    usage = rows[0]
    pol_rows = frappe.db.sql(
        "SELECT policy_code, used_count FROM `tabGate0 Promotion Policy` WHERE policy_code = %s FOR UPDATE",
        (usage["policy_code"],),
        as_dict=True,
    )
    if not pol_rows or int(pol_rows[0]["used_count"]) < 1:
        frappe.throw(
            f"COUPON_COUNTER_UNDERFLOW_ANOMALY: Policy '{usage['policy_code']}' có used_count < 1 khi hoàn lượt.",
            frappe.ValidationError,
        )
    frappe.db.sql(
        "UPDATE `tabGate0 Coupon Usage` SET status = 'released', released_at = NOW() WHERE id = %s AND status = 'active'",
        (usage["id"],),
    )
    affected = frappe.db.sql("SELECT ROW_COUNT()")[0][0]
    if int(affected) != 1:
        frappe.throw("COUPON_RELEASE_RACE_ANOMALY: Không cập nhật được đúng 1 dòng usage.", frappe.ValidationError)
    frappe.db.sql(
        "UPDATE `tabGate0 Promotion Policy` SET used_count = used_count - 1, updated_at = NOW() WHERE policy_code = %s",
        (usage["policy_code"],),
    )
    return usage


def _record_coupon_usage(policy_code: str | None, cskh_contact_id: str, cskh_order_id: str, sales_order: str) -> None:
    if not policy_code or policy_code == "OVERRIDE_APPROVED":
        return
    frappe.db.sql(
        """
        INSERT INTO `tabGate0 Coupon Usage`
            (policy_code, cskh_contact_id, cskh_order_id, sales_order, status, created_at)
        VALUES (%s, %s, %s, %s, 'active', NOW())
        """,
        (policy_code, cskh_contact_id, cskh_order_id, sales_order),
    )
    frappe.db.sql(
        "UPDATE `tabGate0 Promotion Policy` SET used_count = used_count + 1, updated_at = NOW() WHERE policy_code = %s",
        (policy_code,),
    )


# ---------------------------------------------------------------------------
# 1. RPC Báo giá stateless (TI-01 & TI-F02)
# ---------------------------------------------------------------------------
@frappe.whitelist()
def quote_order(payload: Any = None, **kwargs: Any) -> dict[str, Any]:
    require_rpc_caller()
    data = _as_dict(payload) if payload is not None else dict(kwargs)
    try:
        quote = compute_canonical_quote(
            cskh_contact_id=str(data["cskh_contact_id"]),
            price_list=str(data["price_list"]),
            items=_as_list(data["items"]),
            voucher_code=data.get("voucher_code"),
            shipping_fee_vnd=int(data.get("shipping_fee_vnd") or 0),
            shipping_discount_vnd=int(data.get("shipping_discount_vnd") or 0),
            prepaid_vnd=int(data.get("prepaid_vnd") or 0),
            override_discount_vnd=int(data.get("override_discount_vnd") or 0),
            exclude_sales_order=data.get("exclude_sales_order"),
        )
        return {"ok": True, "quote": quote}
    except frappe.ValidationError as exc:
        msg = str(exc)
        code = msg.split(":")[0] if ":" in msg else "QUOTE_INVALID"
        return _fail(422, code, msg, do_rollback=False)


# ---------------------------------------------------------------------------
# 2. RPC Xác nhận đơn hàng nguyên tử (GATE0-01, 06, 07, 08, 09)
# ---------------------------------------------------------------------------
@frappe.whitelist()
def confirm_sales_order_atomic(payload: Any = None, **kwargs: Any) -> dict[str, Any]:
    require_rpc_caller()
    data = _as_dict(payload) if payload is not None else dict(kwargs)

    def _tx(attempt: int) -> dict[str, Any]:
        begin_fresh_tx()
        idem_key = str(data.get("idempotency_key") or "").strip()
        cskh_order_id = str(data.get("cskh_order_id") or "").strip()
        cskh_contact_id = str(data.get("cskh_contact_id") or "").strip()
        company = str(data.get("company") or "POC Cosmetics Co")
        customer = str(data["customer"])
        price_list = str(data["price_list"])
        items = _as_list(data["items"])
        voucher_code = data.get("voucher_code")
        expected_quote_hash = data.get("expected_quote_hash")

        server_hash = compute_request_hash(data)
        mismatch_client = _verify_client_hash_if_present(data, server_hash)
        if mismatch_client:
            return mismatch_client

        # Tầng 1: Idempotency (xử lý race 2 request đồng thời khi bản ghi chưa tồn tại)
        slot_state, replay_resp = acquire_idempotency_slot(idem_key, "confirm_order", server_hash)
        if slot_state == "MISMATCH":
            return _fail(409, "IDEMPOTENCY_PAYLOAD_MISMATCH", f"Key '{idem_key}' đã dùng với payload khác.")
        if slot_state == "REPLAY":
            frappe.db.rollback()
            out = dict(replay_resp or {})
            out["idempotent_replay"] = True
            return out

        # Tầng 2: Order Lock (chống 2 key khác nhau tạo 2 SO active cho cùng cskh_order_id)
        order_lock = lock_order_record(cskh_order_id)
        if order_lock.get("active_sales_order") and order_lock.get("status") in ("CONFIRMED", "HANDED_OFF"):
            return _fail(
                409,
                "ORDER_ALREADY_CONFIRMED",
                f"Đơn CSKH '{cskh_order_id}' đã có Sales Order đang hoạt động '{order_lock['active_sales_order']}'.",
                extra={"active_sales_order": order_lock["active_sales_order"]},
            )

        # Tầng 4 & 5: Khóa Bin theo thứ tự (item_code, warehouse) ASC + kiểm Stock Hold
        bin_pairs = [(str(it["item_code"]), str(it["warehouse"])) for it in items]
        bins_state, holds_state = lock_bins_and_holds(bin_pairs)

        for pair in sorted(set(bin_pairs)):
            h = holds_state.get(pair)
            if h and h.get("status") == "ACTIVE":
                return _fail(
                    409,
                    "SKU_ON_STOCK_DISCREPANCY_HOLD",
                    f"SKU '{pair[0]}' tại kho '{pair[1]}' đang bị khóa bán do chênh lệch kiểm kê.",
                    extra={"item_code": pair[0], "warehouse": pair[1], "hold_event_id": h.get("latest_event_id")},
                )

        # Tầng 6: Khóa Promotion Policy theo thứ tự tăng dần
        policy_codes = _get_active_policy_codes_for_quote(voucher_code)
        locked_pols = lock_policies(policy_codes)

        # Đọc tươi & tái tính giá/KM/trạng thái SKU sau khi đã giữ khóa (Bất biến #5)
        try:
            quote = compute_canonical_quote(
                cskh_contact_id=cskh_contact_id,
                price_list=price_list,
                items=items,
                voucher_code=voucher_code,
                shipping_fee_vnd=int(data.get("shipping_fee_vnd") or 0),
                shipping_discount_vnd=int(data.get("shipping_discount_vnd") or 0),
                prepaid_vnd=int(data.get("prepaid_vnd") or 0),
                override_discount_vnd=int(data.get("override_discount_vnd") or 0),
                locked_policies=locked_pols if (voucher_code is None or locked_pols) else None,
            )
        except frappe.ValidationError as exc:
            msg = str(exc)
            code = msg.split(":")[0] if ":" in msg else "QUOTE_VALIDATION_FAILED"
            status = 409 if code in {
                "VOUCHER_TOTAL_LIMIT_REACHED",
                "VOUCHER_CUSTOMER_LIMIT_REACHED",
                "PROMO_MIN_ORDER_NOT_MET",
                "POLICY_DISABLED",
                "POLICY_EXPIRED",
                "ITEM_NOT_SELLABLE",
            } else 422
            return _fail(status, code, msg)

        if expected_quote_hash and quote["quote_hash"] != expected_quote_hash:
            return _fail(
                409,
                "PRICE_OR_PROMO_CHANGED",
                "Giá bán, khuyến mãi hoặc trạng thái sản phẩm đã thay đổi so với báo giá đã xác nhận.",
                extra={"expected_quote_hash": expected_quote_hash, "live_quote_hash": quote["quote_hash"], "live_quote": quote},
            )

        # Kiểm tồn khả dụng tươi (actual_qty - active_sre_qty) trước khi submit
        req_qty_by_pair: dict[tuple[str, str], float] = {}
        for it in quote["items"]:
            p = (it["item_code"], it["warehouse"])
            req_qty_by_pair[p] = req_qty_by_pair.get(p, 0.0) + float(it["qty"])
        for pair, need in req_qty_by_pair.items():
            b = bins_state[pair]
            avail = float(b["actual_qty"] or 0) - float(b["active_sre_qty"] or 0)
            if avail + 1e-6 < need:
                return _fail(
                    417,
                    "INSUFFICIENT_STOCK",
                    f"SKU '{pair[0]}' kho '{pair[1]}' không đủ tồn khả dụng ({avail} < {need}).",
                    extra={"item_code": pair[0], "warehouse": pair[1], "available": avail, "requested": need},
                )

        # Hỗ trợ mô phỏng in-flight chậm cho GATE0-07 (lookup trả NOT_FOUND khi TX chưa commit)
        delay_ms = int(data.get("simulate_delay_ms") or 0)
        if delay_ms > 0:
            time.sleep(min(delay_ms, 5000) / 1000.0)

        if data.get("fault_inject") == "fail_before_commit":
            return _fail(500, "INJECTED_ROLLBACK_BEFORE_COMMIT", "Mô phỏng lỗi rollback trước commit ERPNext.")

        try:
            with authorized_rpc_context("confirm_order", locked_bins=set(bins_state.keys())):
                with elevated_internal_erp_call():
                    so, sres = _build_and_submit_so(
                        company=company,
                        customer=customer,
                        cskh_order_id=cskh_order_id,
                        idempotency_key=idem_key,
                        quote=quote,
                        receiver_info=data.get("receiver_info"),
                    )
            _record_coupon_usage(quote.get("applied_policy_code"), cskh_contact_id, cskh_order_id, so.name)
            new_rev = int(order_lock["current_revision"] or 0) + 1
            frappe.db.sql(
                """
                UPDATE `tabGate0 Order Lock`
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
                "quote": quote,
                "sre_names": [r["name"] for r in sres],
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


# ---------------------------------------------------------------------------
# 3. RPC Sửa đơn hàng nguyên tử (3 nhánh — GATE0-02, TI-F02, OPEN-03, OPEN-09)
# ---------------------------------------------------------------------------
@frappe.whitelist()
def amend_sales_order_atomic(payload: Any = None, **kwargs: Any) -> dict[str, Any]:
    require_rpc_caller()
    data = _as_dict(payload) if payload is not None else dict(kwargs)

    def _tx(attempt: int) -> dict[str, Any]:
        begin_fresh_tx()
        idem_key = str(data.get("idempotency_key") or "").strip()
        cskh_order_id = str(data.get("cskh_order_id") or "").strip()
        expected_revision = data.get("expected_revision")
        mode = str(data.get("mode") or "items_or_promo")

        server_hash = compute_request_hash(data)
        mismatch_client = _verify_client_hash_if_present(data, server_hash)
        if mismatch_client:
            return mismatch_client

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
            return _fail(409, "ALREADY_HANDED_OFF", "Đơn đã bàn giao, không được sửa trực tiếp (OPEN-09).")
        if order_lock["status"] != "CONFIRMED" or not order_lock.get("active_sales_order"):
            return _fail(409, "ORDER_NOT_AMENDABLE", f"Đơn ở trạng thái '{order_lock['status']}', không thể sửa.")
        if expected_revision is not None and int(expected_revision) != int(order_lock["current_revision"]):
            return _fail(
                409,
                "STALE_ORDER_REVISION",
                f"expected_revision={expected_revision} != current_revision={order_lock['current_revision']}.",
                extra={"current_revision": int(order_lock["current_revision"])},
            )

        old_so_name = order_lock["active_sales_order"]
        # Kiểm thực tế Delivery Note & per_delivered từ DB tươi
        dn_cnt = frappe.db.sql(
            """
            SELECT COUNT(*) FROM `tabDelivery Note Item` dni
            INNER JOIN `tabDelivery Note` dn ON dn.name = dni.parent
            WHERE dni.against_sales_order = %s AND dn.docstatus = 1 AND dn.is_return = 0
            """,
            (old_so_name,),
        )[0][0]
        if int(dn_cnt) > 0:
            return _fail(409, "ALREADY_HANDED_OFF", "Đơn đã có Delivery Note xác nhận, cấm sửa.")

        old_so = frappe.get_doc("Sales Order", old_so_name)
        if old_so.docstatus != 1 or float(old_so.per_delivered or 0) > 0:
            return _fail(409, "ALREADY_HANDED_OFF", "Sales Order không ở trạng thái chưa bàn giao.")

        # Nhánh 1: Sửa thông tin giao hàng (allow_on_submit=1)
        if mode == "shipping_info":
            rec = data.get("receiver_info") or {}
            with authorized_rpc_context("amend_shipping_info"):
                with elevated_internal_erp_call():
                    old_so.flags.ignore_permissions = True
                    old_so.gate0_receiver_name = rec.get("receiver_name", old_so.gate0_receiver_name)
                    old_so.gate0_receiver_phone = rec.get("receiver_phone", old_so.gate0_receiver_phone)
                    old_so.gate0_shipping_address = rec.get("shipping_address", old_so.gate0_shipping_address)
                    old_so.save(ignore_permissions=True)
            new_rev = int(order_lock["current_revision"]) + 1
            frappe.db.sql(
                "UPDATE `tabGate0 Order Lock` SET current_revision = %s, updated_at = NOW() WHERE cskh_order_id = %s",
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

        # Nhánh 2 & 3: Sửa sản phẩm / số lượng / đổi voucher
        cskh_contact_id = str(data["cskh_contact_id"])
        price_list = str(data.get("price_list") or old_so.selling_price_list)
        new_items = _as_list(data["items"])
        new_voucher_code = data.get("voucher_code")
        expected_quote_hash = data.get("expected_quote_hash")

        old_pairs = {(r.item_code, r.warehouse) for r in old_so.items}
        new_pairs = {(str(it["item_code"]), str(it["warehouse"])) for it in new_items}
        bins_state, holds_state = lock_bins_and_holds(list(old_pairs | new_pairs))

        # Kiểm Stock Hold cho mọi SKU tăng số lượng hoặc thêm mới
        old_qty_map: dict[tuple[str, str], float] = {}
        for r in old_so.items:
            k = (r.item_code, r.warehouse)
            old_qty_map[k] = old_qty_map.get(k, 0.0) + float(r.qty)
        new_qty_map: dict[tuple[str, str], float] = {}
        for it in new_items:
            k = (str(it["item_code"]), str(it["warehouse"]))
            new_qty_map[k] = new_qty_map.get(k, 0.0) + float(it["qty"])
        for pair, nq in new_qty_map.items():
            if nq > old_qty_map.get(pair, 0.0):
                h = holds_state.get(pair)
                if h and h.get("status") == "ACTIVE":
                    return _fail(
                        409,
                        "SKU_ON_STOCK_DISCREPANCY_HOLD",
                        f"SKU '{pair[0]}' đang bị khóa bán kiểm kê, không được tăng số lượng hoặc thêm mới.",
                    )

        # Khóa CẢ policy cũ & policy mới theo thứ tự từ điển tăng dần (Bất biến #4)
        old_usage_rows = frappe.db.sql(
            "SELECT policy_code FROM `tabGate0 Coupon Usage` WHERE sales_order = %s AND status = 'active'",
            (old_so.name,),
        )
        old_policy_code = old_usage_rows[0][0] if old_usage_rows else None
        cand_policies = _get_active_policy_codes_for_quote(new_voucher_code)
        if old_policy_code:
            cand_policies.append(old_policy_code)
        locked_pols = lock_policies(cand_policies)

        # Tái đánh giá khuyến mãi, loại trừ chính đơn hiện tại khỏi đếm lượt (Bất biến #2)
        try:
            quote = compute_canonical_quote(
                cskh_contact_id=cskh_contact_id,
                price_list=price_list,
                items=new_items,
                voucher_code=new_voucher_code,
                shipping_fee_vnd=int(data.get("shipping_fee_vnd") or 0),
                shipping_discount_vnd=int(data.get("shipping_discount_vnd") or 0),
                prepaid_vnd=int(data.get("prepaid_vnd") or 0),
                override_discount_vnd=int(data.get("override_discount_vnd") or 0),
                exclude_sales_order=old_so.name,
                locked_policies=locked_pols if (new_voucher_code is None or locked_pols) else None,
            )
        except frappe.ValidationError as exc:
            msg = str(exc)
            code = msg.split(":")[0] if ":" in msg else "PROMO_NO_LONGER_ELIGIBLE"
            return _fail(409, code, msg)

        if expected_quote_hash and quote["quote_hash"] != expected_quote_hash:
            return _fail(
                409,
                "PRICE_OR_PROMO_CHANGED",
                "Báo giá mới thay đổi so với xác nhận của khách.",
                extra={"expected_quote_hash": expected_quote_hash, "live_quote_hash": quote["quote_hash"]},
            )

        # Kiểm tồn tăng thêm (tính cả lượng SRE cũ sẽ được giải phóng của chính đơn này!)
        for pair, need in new_qty_map.items():
            b = bins_state[pair]
            avail_after_release = (
                float(b["actual_qty"] or 0) - float(b["active_sre_qty"] or 0) + old_qty_map.get(pair, 0.0)
            )
            if avail_after_release + 1e-6 < need:
                return _fail(
                    417,
                    "INSUFFICIENT_STOCK",
                    f"Không đủ tồn khi sửa đơn cho '{pair[0]}' ({avail_after_release} < {need}).",
                )

        # Quyết định Nhánh 2 (update_child_qty_rate bọc khóa) vs Nhánh 3 (Cancel & Amend nguyên tử trong 1 TX)
        same_policy = (quote.get("applied_policy_code") == old_policy_code)
        same_discount = (int(quote.get("promo_discount_vnd") or 0) == int(old_so.gate0_promo_discount_vnd or 0))
        use_in_place = (
            same_policy
            and same_discount
            and int(quote.get("promo_discount_vnd") or 0) == 0
            and not data.get("force_cancel_amend")
            and not data.get("fault_inject")
        )

        if use_in_place:
            # Nhánh 2: Bọc update_child_qty_rate + kiểm 100% SRE (chống RETEST-01 1E1/1E2)
            old_row_by_key = {(r.item_code, r.warehouse): r for r in old_so.items}
            trans_items = []
            for it in quote["items"]:
                k = (it["item_code"], it["warehouse"])
                row_payload = {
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
            with authorized_rpc_context("amend_in_place", locked_bins=set(bins_state.keys())):
                with elevated_internal_erp_call():
                    _core_update_child_qty_rate("Sales Order", json.dumps(trans_items), old_so.name)
            updated_so = frappe.get_doc("Sales Order", old_so.name)
            sres = _verify_full_sre(updated_so.name, quote["items"])
            if abs(float(updated_so.grand_total) - float(quote["goods_net_total_vnd"])) > 1e-6:
                frappe.throw("VND_TOTAL_MISMATCH_AFTER_UPDATE_ITEMS", frappe.ValidationError)
            new_rev = int(order_lock["current_revision"]) + 1
            frappe.db.sql(
                "UPDATE `tabGate0 Order Lock` SET current_revision = %s, updated_at = NOW() WHERE cskh_order_id = %s",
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

        # Nhánh 3: Cancel & Amend nguyên tử trong ĐÚNG 1 MariaDB TX
        try:
            with authorized_rpc_context("amend_cancel_and_recreate", locked_bins=set(bins_state.keys())):
                with elevated_internal_erp_call():
                    old_so.flags.ignore_permissions = True
                    old_so.cancel()
                    _release_coupon_usage_strict(old_so.name)

                    # Fault injection GATE0-02: lỗi xảy ra SAU khi hủy đơn cũ nhưng TRƯỚC khi xác nhận đơn mới!
                    if data.get("fault_inject") == "fail_after_old_so_cancel":
                        frappe.throw(
                            "INJECTED_FAULT_AFTER_OLD_SO_CANCEL: Mô phỏng lỗi sau khi hủy đơn cũ.",
                            frappe.ValidationError,
                        )

                    new_so, sres = _build_and_submit_so(
                        company=old_so.company,
                        customer=old_so.customer,
                        cskh_order_id=cskh_order_id,
                        idempotency_key=idem_key,
                        quote=quote,
                        amended_from=old_so.name,
                        receiver_info=data.get("receiver_info") or {
                            "receiver_name": old_so.gate0_receiver_name,
                            "receiver_phone": old_so.gate0_receiver_phone,
                            "shipping_address": old_so.gate0_shipping_address,
                        },
                    )
            _record_coupon_usage(quote.get("applied_policy_code"), cskh_contact_id, cskh_order_id, new_so.name)
            new_rev = int(order_lock["current_revision"]) + 1
            frappe.db.sql(
                """
                UPDATE `tabGate0 Order Lock`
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
                "quote": quote,
                "sre_names": [r["name"] for r in sres],
                "idempotent_replay": False,
            }
            finalize_idempotency_slot(idem_key, "Sales Order", new_so.name, resp)
            frappe.db.commit()
            return resp
        except Exception as exc:
            if "INJECTED_FAULT_AFTER_OLD_SO_CANCEL" in str(exc):
                return _fail(500, "INJECTED_FAULT_AFTER_OLD_SO_CANCEL", str(exc))
            if "SRE_INCOMPLETE" in str(exc):
                return _fail(417, "INSUFFICIENT_STOCK", str(exc))
            raise

    return run_with_deadlock_retry(_tx)


# ---------------------------------------------------------------------------
# 4. RPC Hủy đơn hàng nguyên tử (GATE0-03, Bất biến #3 & #9)
# ---------------------------------------------------------------------------
@frappe.whitelist()
def cancel_sales_order_atomic(payload: Any = None, **kwargs: Any) -> dict[str, Any]:
    require_rpc_caller()
    data = _as_dict(payload) if payload is not None else dict(kwargs)

    def _tx(attempt: int) -> dict[str, Any]:
        begin_fresh_tx()
        idem_key = str(data.get("idempotency_key") or "").strip()
        cskh_order_id = str(data.get("cskh_order_id") or "").strip()
        expected_revision = data.get("expected_revision")

        server_hash = compute_request_hash(data)
        mismatch_client = _verify_client_hash_if_present(data, server_hash)
        if mismatch_client:
            return mismatch_client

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
            return _fail(409, "ALREADY_HANDED_OFF", "Không được hủy đơn đã bàn giao (OPEN-09 / Bất biến #9).")
        if order_lock["status"] == "CANCELLED":
            return _fail(409, "ALREADY_CANCELLED", f"Đơn '{cskh_order_id}' đã được hủy trước đó.")
        if order_lock["status"] != "CONFIRMED" or not order_lock.get("active_sales_order"):
            return _fail(409, "ORDER_NOT_CANCELLABLE", f"Trạng thái đơn '{order_lock['status']}' không thể hủy.")
        if expected_revision is not None and int(expected_revision) != int(order_lock["current_revision"]):
            return _fail(409, "STALE_ORDER_REVISION", "Revision đơn không khớp.")

        so_name = order_lock["active_sales_order"]
        dn_cnt = frappe.db.sql(
            """
            SELECT COUNT(*) FROM `tabDelivery Note Item` dni
            INNER JOIN `tabDelivery Note` dn ON dn.name = dni.parent
            WHERE dni.against_sales_order = %s AND dn.docstatus = 1 AND dn.is_return = 0
            """,
            (so_name,),
        )[0][0]
        if int(dn_cnt) > 0:
            return _fail(409, "ALREADY_HANDED_OFF", "Đã có Delivery Note xác nhận, cấm hủy đơn.")

        so = frappe.get_doc("Sales Order", so_name)
        bin_pairs = [(r.item_code, r.warehouse) for r in so.items]
        bins_state, _ = lock_bins_and_holds(bin_pairs)

        usage_pols = [
            r[0]
            for r in frappe.db.sql(
                "SELECT policy_code FROM `tabGate0 Coupon Usage` WHERE sales_order = %s AND status = 'active'",
                (so.name,),
            )
        ]
        lock_policies(usage_pols)

        with authorized_rpc_context("cancel_order", locked_bins=set(bins_state.keys())):
            with elevated_internal_erp_call():
                so.flags.ignore_permissions = True
                so.cancel()
        released_usage = _release_coupon_usage_strict(so.name)

        new_rev = int(order_lock["current_revision"]) + 1
        frappe.db.sql(
            """
            UPDATE `tabGate0 Order Lock`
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
            "idempotent_replay": False,
        }
        finalize_idempotency_slot(idem_key, "Sales Order", so.name, resp)
        frappe.db.commit()
        return resp

    return run_with_deadlock_retry(_tx)


# ---------------------------------------------------------------------------
# 5. RPC Bàn giao toàn bộ đơn & xuất kho (GATE0-04, OPEN-06)
# ---------------------------------------------------------------------------
@frappe.whitelist()
def deliver_order_atomic(payload: Any = None, **kwargs: Any) -> dict[str, Any]:
    require_rpc_caller()
    data = _as_dict(payload) if payload is not None else dict(kwargs)

    def _tx(attempt: int) -> dict[str, Any]:
        begin_fresh_tx()
        idem_key = str(data.get("idempotency_key") or "").strip()
        cskh_order_id = str(data.get("cskh_order_id") or "").strip()
        expected_revision = data.get("expected_revision")

        if data.get("partial_items"):
            return _fail(422, "PARTIAL_SHIPMENT_NOT_SUPPORTED", "Không hỗ trợ bàn giao một phần (OPEN-06).")

        server_hash = compute_request_hash(data)
        mismatch_client = _verify_client_hash_if_present(data, server_hash)
        if mismatch_client:
            return mismatch_client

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
                f"Đơn '{cskh_order_id}' đã bàn giao qua Delivery Note '{order_lock.get('delivery_note')}'.",
                extra={"delivery_note": order_lock.get("delivery_note")},
            )
        if order_lock["status"] != "CONFIRMED" or not order_lock.get("active_sales_order"):
            return _fail(409, "ORDER_NOT_CONFIRMED", f"Đơn ở trạng thái '{order_lock['status']}', không thể bàn giao.")
        if expected_revision is not None and int(expected_revision) != int(order_lock["current_revision"]):
            return _fail(409, "STALE_ORDER_REVISION", "Revision đơn không khớp.")

        so_name = order_lock["active_sales_order"]
        so = frappe.get_doc("Sales Order", so_name)
        if so.docstatus != 1:
            return _fail(409, "SALES_ORDER_NOT_SUBMITTED", f"SO '{so_name}' không ở trạng thái Submitted.")

        bin_pairs = [(r.item_code, r.warehouse) for r in so.items]
        bins_state, _ = lock_bins_and_holds(bin_pairs)

        if data.get("fault_inject") == "erp_error_on_handoff":
            return _fail(503, "ERP_TEMPORARY_UNAVAILABLE", "Mô phỏng lỗi ERPNext sau khi nhận bằng chứng bàn giao.")

        with authorized_rpc_context("deliver_order", locked_bins=set(bins_state.keys())):
            with elevated_internal_erp_call():
                dn = _core_make_delivery_note(so.name)
                dn.ignore_pricing_rule = 1
                dn.disable_rounded_total = 1
                # Bảo toàn chính xác đơn giá 6dp & thành tiền VND từ Sales Order Item
                so_by_detail = {r.name: r for r in so.items}
                for d_row in dn.items:
                    src = so_by_detail.get(d_row.so_detail)
                    if src:
                        d_row.price_list_rate = src.price_list_rate
                        d_row.discount_percentage = 0
                        d_row.discount_amount = src.discount_amount
                        d_row.rate = src.rate
                dn.discount_amount = 0
                dn.calculate_taxes_and_totals()
                if abs(float(dn.grand_total) - float(so.grand_total)) > 1e-6:
                    frappe.throw(
                        f"VND_DN_MISMATCH: DN grand_total={dn.grand_total} != SO grand_total={so.grand_total}",
                        frappe.ValidationError,
                    )
                dn.flags.ignore_permissions = True
                dn.insert(ignore_permissions=True)
                dn.submit()

        new_rev = int(order_lock["current_revision"]) + 1
        frappe.db.sql(
            """
            UPDATE `tabGate0 Order Lock`
            SET status = 'HANDED_OFF',
                delivery_note = %s,
                current_revision = %s,
                updated_at = NOW()
            WHERE cskh_order_id = %s
            """,
            (dn.name, new_rev, cskh_order_id),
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


# ---------------------------------------------------------------------------
# 6. RPC Ghi nhận hàng hoàn sau kiểm tra chất lượng (GATE0-05, TI-F05, OPEN-07)
# ---------------------------------------------------------------------------
@frappe.whitelist()
def return_goods_atomic(payload: Any = None, **kwargs: Any) -> dict[str, Any]:
    require_rpc_caller()
    data = _as_dict(payload) if payload is not None else dict(kwargs)

    def _tx(attempt: int) -> dict[str, Any]:
        begin_fresh_tx()
        idem_key = str(data.get("idempotency_key") or "").strip()
        cskh_order_id = str(data.get("cskh_order_id") or "").strip()
        orig_dn_name = str(data["original_delivery_note"])
        return_lines = _as_list(data["return_lines"])
        if not return_lines:
            return _fail(422, "EMPTY_RETURN_LINES", "Danh sách hàng hoàn trống.")

        server_hash = compute_request_hash(data)
        mismatch_client = _verify_client_hash_if_present(data, server_hash)
        if mismatch_client:
            return mismatch_client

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
        # Tầng 3: Khóa Delivery Note gốc & toàn bộ DN Item gốc (chống 2 key đua trả về 2 kho khác nhau - TI-F05!)
        orig_dn, orig_dn_items = lock_delivery_note_and_items(orig_dn_name)
        if int(orig_dn["docstatus"]) != 1 or int(orig_dn["is_return"]) == 1:
            return _fail(422, "INVALID_ORIGINAL_DN", "Delivery Note gốc không hợp lệ để trả hàng.")

        # Tầng 4: Khóa Bin tất cả kho đích (WH_MAIN & WH_DAMAGED) theo thứ tự tăng dần
        target_pairs = [(str(rl["item_code"]), str(rl["target_warehouse"])) for rl in return_lines]
        bins_state, _ = lock_bins_and_holds(target_pairs)

        # Đọc tổng đã trả hiện có trên mọi Return DN (docstatus=1) của DN gốc
        prev_ret_rows = frappe.db.sql(
            """
            SELECT rdi.item_code, rdi.dn_detail, COALESCE(SUM(ABS(rdi.qty)), 0) AS returned_qty
            FROM `tabDelivery Note Item` rdi
            INNER JOIN `tabDelivery Note` rdn ON rdn.name = rdi.parent
            WHERE rdn.return_against = %s AND rdn.is_return = 1 AND rdn.docstatus = 1
            GROUP BY rdi.item_code, rdi.dn_detail
            """,
            (orig_dn_name,),
            as_dict=True,
        )
        returned_by_detail: dict[str, int] = {}
        for pr in prev_ret_rows:
            returned_by_detail[str(pr["dn_detail"])] = returned_by_detail.get(str(pr["dn_detail"]), 0) + int(round(float(pr["returned_qty"] or 0)))

        dn_item_by_item_code: dict[str, dict[str, Any]] = {r["item_code"]: r for r in orig_dn_items}
        # Gom yêu cầu trong cùng request theo dn_detail để kiểm tổng (vd: 1 tốt WH_MAIN + 1 hỏng WH_DAMAGED cùng SKU!)
        running_returned: dict[str, int] = dict(returned_by_detail)
        prepared_rows: list[dict[str, Any]] = []
        total_refund_suggested_vnd = 0

        for rl in return_lines:
            ic = str(rl["item_code"])
            qty = int(rl["qty"])
            wh = str(rl["target_warehouse"])
            if qty <= 0:
                return _fail(422, "INVALID_RETURN_QTY", f"Số lượng trả phải > 0 cho '{ic}'.")
            src = dn_item_by_item_code.get(ic)
            if not src:
                return _fail(422, "ITEM_NOT_IN_ORIGINAL_DN", f"SKU '{ic}' không thuộc Delivery Note '{orig_dn_name}'.")
            dn_detail = str(src["name"])
            delivered_qty = int(round(float(src["qty"])))
            already = running_returned.get(dn_detail, 0)
            if already + qty > delivered_qty:
                return _fail(
                    422,
                    "OVER_RETURN_QTY",
                    f"SKU '{ic}' trả vượt số lượng đã giao ({already} + {qty} > {delivered_qty}).",
                    extra={"item_code": ic, "already_returned": already, "requested": qty, "delivered_qty": delivered_qty},
                )
            net_line_vnd = int(round(float(src["net_amount"])))
            refund_vnd = compute_partial_return_refund_vnd(net_line_vnd, delivered_qty, already, qty)
            # Giữ nguyên đơn giá gốc orig_dn_item.rate để tương thích validate_returned_items()
            # của ERPNext 15.120.0 (chặn d.rate > ref.rate trên FIFO); tiền hoàn nguyên VND dùng suggested_refund_vnd trên PG!
            orig_rate = float(src["rate"])
            running_returned[dn_detail] = already + qty
            total_refund_suggested_vnd += refund_vnd
            prepared_rows.append(
                {
                    "item_code": ic,
                    "qty": -qty,
                    "warehouse": wh,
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

                # Giữ nguyên template dòng đầu tiên từ make_sales_return để lấy đủ uom/stock_uom/income_account...
                tmpl_by_item = {r.item_code: r.as_dict() for r in rdn.items}
                rdn.items = []
                for pr in prepared_rows:
                    base = dict(tmpl_by_item[pr["item_code"]])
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
                # Với trả 1 phần đơn giá chia lẻ (vd 96,666.666667), ERPNext tính -96,666.67 (chênh <= 1đ mỗi đợt,
                # tổng các đợt trả cộng lại vẫn khớp tuyệt đối -290,000.00); chặn nếu lệch > 1đ/dòng.
                if abs(float(rdn.grand_total) - float(-total_refund_suggested_vnd)) > len(prepared_rows):
                    frappe.throw(
                        f"VND_RETURN_MISMATCH: Return DN grand_total={rdn.grand_total} lệch quá ngưỡng so với {-total_refund_suggested_vnd}",
                        frappe.ValidationError,
                    )
                rdn.flags.ignore_permissions = True
                rdn.insert(ignore_permissions=True)
                rdn.submit()

        resp = {
            "ok": True,
            "cskh_order_id": cskh_order_id,
            "original_delivery_note": orig_dn_name,
            "return_delivery_note": rdn.name,
            "return_grand_total": float(rdn.grand_total),
            "suggested_refund_vnd": total_refund_suggested_vnd,
            "lines": prepared_rows,
            "idempotent_replay": False,
        }
        finalize_idempotency_slot(idem_key, "Delivery Note", rdn.name, resp)
        frappe.db.commit()
        return resp

    return run_with_deadlock_retry(_tx)


# ---------------------------------------------------------------------------
# 7. RPC Nhập/Xuất/Chuyển kho có kiểm soát (GATE0-06 Part B)
# ---------------------------------------------------------------------------
@frappe.whitelist()
def post_stock_entry_atomic(payload: Any = None, **kwargs: Any) -> dict[str, Any]:
    require_rpc_caller()
    data = _as_dict(payload) if payload is not None else dict(kwargs)

    def _tx(attempt: int) -> dict[str, Any]:
        begin_fresh_tx()
        idem_key = str(data.get("idempotency_key") or "").strip()
        purpose = str(data["stock_entry_type"])
        company = str(data.get("company") or "POC Cosmetics Co")
        items = _as_list(data["items"])
        remarks = str(data.get("remarks") or "Gate0 Controlled Stock Entry")

        server_hash = compute_request_hash(data)
        mismatch_client = _verify_client_hash_if_present(data, server_hash)
        if mismatch_client:
            return mismatch_client

        slot_state, replay_resp = acquire_idempotency_slot(idem_key, "stock_entry", server_hash)
        if slot_state == "MISMATCH":
            return _fail(409, "IDEMPOTENCY_PAYLOAD_MISMATCH", f"Key '{idem_key}' đã dùng với payload khác.")
        if slot_state == "REPLAY":
            frappe.db.rollback()
            out = dict(replay_resp or {})
            out["idempotent_replay"] = True
            return out

        bin_pairs: list[tuple[str, str]] = []
        for it in items:
            ic = str(it["item_code"])
            if it.get("s_warehouse"):
                bin_pairs.append((ic, str(it["s_warehouse"])))
            if it.get("t_warehouse"):
                bin_pairs.append((ic, str(it["t_warehouse"])))
        bins_state, _ = lock_bins_and_holds(bin_pairs)

        # Kiểm tra cứng cho mọi dòng xuất: actual_qty - active_sre_qty >= qty
        out_by_pair: dict[tuple[str, str], float] = {}
        for it in items:
            if it.get("s_warehouse"):
                p = (str(it["item_code"]), str(it["s_warehouse"]))
                out_by_pair[p] = out_by_pair.get(p, 0.0) + float(it["qty"])
        for pair, qty_out in out_by_pair.items():
            b = bins_state[pair]
            avail = float(b["actual_qty"] or 0) - float(b["active_sre_qty"] or 0)
            if avail + 1e-6 < qty_out:
                return _fail(
                    417,
                    "INSUFFICIENT_UNRESERVED_STOCK",
                    f"Xuất kho vượt tồn chưa giữ cho '{pair[0]}' ({avail} < {qty_out}).",
                    extra={"actual_qty": float(b["actual_qty"] or 0), "active_sre_qty": float(b["active_sre_qty"] or 0)},
                )

        with authorized_rpc_context("post_stock_entry", locked_bins=set(bins_state.keys())):
            with elevated_internal_erp_call():
                se = frappe.new_doc("Stock Entry")
                se.stock_entry_type = purpose
                se.company = company
                se.remarks = remarks
                for it in items:
                    row = {"item_code": str(it["item_code"]), "qty": float(it["qty"])}
                    if it.get("s_warehouse"):
                        row["s_warehouse"] = str(it["s_warehouse"])
                    if it.get("t_warehouse"):
                        row["t_warehouse"] = str(it["t_warehouse"])
                    if it.get("basic_rate") is not None:
                        row["basic_rate"] = float(it["basic_rate"])
                    se.append("items", row)
                se.flags.ignore_permissions = True
                se.insert(ignore_permissions=True)
                se.submit()

        resp = {
            "ok": True,
            "stock_entry": se.name,
            "stock_entry_type": purpose,
            "idempotent_replay": False,
        }
        finalize_idempotency_slot(idem_key, "Stock Entry", se.name, resp)
        frappe.db.commit()
        return resp

    return run_with_deadlock_retry(_tx)


# ---------------------------------------------------------------------------
# 8. RPC Kiểm kê & Khóa bán bền vững khi thiếu tồn (GATE0-09, TI-F06, OPEN-04)
# ---------------------------------------------------------------------------
@frappe.whitelist()
def reconcile_stock_controlled(payload: Any = None, **kwargs: Any) -> dict[str, Any]:
    actor = require_rpc_caller()
    data = _as_dict(payload) if payload is not None else dict(kwargs)

    def _tx(attempt: int) -> dict[str, Any]:
        begin_fresh_tx()
        idem_key = str(data.get("idempotency_key") or "").strip()
        item_code = str(data["item_code"])
        warehouse = str(data["warehouse"])
        counted_qty = float(data["counted_qty"])
        company = str(data.get("company") or "POC Cosmetics Co")
        valuation_rate = float(data.get("valuation_rate") or 50000)

        if counted_qty < 0:
            return _fail(422, "NEGATIVE_COUNTED_QTY", "Số lượng kiểm kê không được âm.")

        server_hash = compute_request_hash(data)
        mismatch_client = _verify_client_hash_if_present(data, server_hash)
        if mismatch_client:
            return mismatch_client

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
        actual_qty = float(b["actual_qty"] or 0)
        active_sre = float(b["active_sre_qty"] or 0)

        # Trường hợp C (TI-F06 / OPEN-04): counted_qty < reserved_stock -> COMMIT bền vững sự kiện & HOLD rồi mới trả 409!
        if active_sre > 0 and counted_qty + 1e-6 < active_sre:
            affected = frappe.db.sql(
                """
                SELECT voucher_no AS sales_order, reserved_qty, delivered_qty, status
                FROM `tabStock Reservation Entry`
                WHERE item_code = %s AND warehouse = %s
                  AND docstatus = 1 AND status NOT IN ('Delivered', 'Cancelled')
                ORDER BY creation ASC
                """,
                (item_code, warehouse),
                as_dict=True,
            )
            shortage = active_sre - counted_qty
            frappe.db.sql(
                """
                INSERT INTO `tabGate0 Stock Discrepancy Event`
                    (item_code, warehouse, system_actual_qty, reserved_stock, counted_qty, shortage,
                     affected_orders_json, actor, idempotency_key, created_at)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, NOW())
                """,
                (
                    item_code,
                    warehouse,
                    actual_qty,
                    active_sre,
                    counted_qty,
                    shortage,
                    json.dumps(affected, ensure_ascii=False, default=str),
                    actor,
                    idem_key,
                ),
            )
            event_id = int(frappe.db.sql("SELECT LAST_INSERT_ID()")[0][0])
            frappe.db.sql(
                """
                INSERT INTO `tabGate0 Stock Hold`
                    (item_code, warehouse, status, latest_event_id, counted_qty, reserved_at_detection, updated_at)
                VALUES (%s, %s, 'ACTIVE', %s, %s, %s, NOW())
                ON DUPLICATE KEY UPDATE
                    status = 'ACTIVE',
                    latest_event_id = VALUES(latest_event_id),
                    counted_qty = VALUES(counted_qty),
                    reserved_at_detection = VALUES(reserved_at_detection),
                    updated_at = NOW()
                """,
                (item_code, warehouse, event_id, counted_qty, active_sre),
            )
            resp_hold = {
                "ok": False,
                "error_code": "STOCKTAKE_BELOW_RESERVED_HOLD_APPLIED",
                "message": f"Tồn kiểm kê ({counted_qty}) < lượng đang giữ ({active_sre}). Đã khóa bán SKU bền vững.",
                "hold_active": True,
                "event_id": event_id,
                "item_code": item_code,
                "warehouse": warehouse,
                "system_actual_qty": actual_qty,
                "reserved_stock": active_sre,
                "counted_qty": counted_qty,
                "shortage": shortage,
                "affected_sales_orders": affected,
            }
            finalize_idempotency_slot(idem_key, "Gate0 Stock Discrepancy Event", str(event_id), resp_hold)
            # QUAN TRỌNG (TI-F06): COMMIT bền vững TRƯỚC khi trả HTTP 409 để hold không bao giờ bị rollback!
            frappe.db.commit()
            frappe.local.response["http_status_code"] = 409
            return resp_hold

        # Trường hợp A: Không có SRE (active_sre == 0) -> Stock Reconciliation chuẩn
        if active_sre == 0:
            doc_name = None
            if abs(counted_qty - actual_qty) > 1e-6:
                with authorized_rpc_context("reconcile_stock_sr", locked_bins={(item_code, warehouse)}):
                    with elevated_internal_erp_call():
                        sr = frappe.new_doc("Stock Reconciliation")
                        sr.company = company
                        sr.purpose = "Stock Reconciliation"
                        sr.append(
                            "items",
                            {
                                "item_code": item_code,
                                "warehouse": warehouse,
                                "qty": counted_qty,
                                "valuation_rate": valuation_rate,
                            },
                        )
                        sr.flags.ignore_permissions = True
                        sr.insert(ignore_permissions=True)
                        sr.submit()
                        doc_name = sr.name
            resp = {
                "ok": True,
                "branch": "stock_reconciliation_native",
                "item_code": item_code,
                "warehouse": warehouse,
                "previous_actual_qty": actual_qty,
                "new_actual_qty": counted_qty,
                "reserved_stock": 0.0,
                "erp_doc_type": "Stock Reconciliation" if doc_name else None,
                "erp_doc_name": doc_name,
                "idempotent_replay": False,
            }
            finalize_idempotency_slot(idem_key, "Stock Reconciliation" if doc_name else None, doc_name, resp)
            frappe.db.commit()
            return resp

        # Trường hợp B: Có SRE và counted_qty >= active_sre -> Stock Entry bù chênh lệch
        delta = counted_qty - actual_qty
        doc_name = None
        if abs(delta) > 1e-6:
            se_type = "Material Receipt" if delta > 0 else "Material Issue"
            with authorized_rpc_context("reconcile_stock_se_delta", locked_bins={(item_code, warehouse)}):
                with elevated_internal_erp_call():
                    se = frappe.new_doc("Stock Entry")
                    se.stock_entry_type = se_type
                    se.company = company
                    se.remarks = f"Kiểm kê kho CSKH (counted={counted_qty}, reserved={active_sre})"
                    row = {"item_code": item_code, "qty": abs(delta)}
                    if delta > 0:
                        row["t_warehouse"] = warehouse
                        row["basic_rate"] = valuation_rate
                    else:
                        row["s_warehouse"] = warehouse
                    se.append("items", row)
                    se.flags.ignore_permissions = True
                    se.insert(ignore_permissions=True)
                    se.submit()
                    doc_name = se.name

        resp = {
            "ok": True,
            "branch": "stock_entry_compensating_delta",
            "item_code": item_code,
            "warehouse": warehouse,
            "previous_actual_qty": actual_qty,
            "new_actual_qty": counted_qty,
            "reserved_stock": active_sre,
            "delta": delta,
            "erp_doc_type": "Stock Entry" if doc_name else None,
            "erp_doc_name": doc_name,
            "idempotent_replay": False,
        }
        finalize_idempotency_slot(idem_key, "Stock Entry" if doc_name else None, doc_name, resp)
        frappe.db.commit()
        return resp

    return run_with_deadlock_retry(_tx)


@frappe.whitelist()
def release_stock_hold_controlled(payload: Any = None, **kwargs: Any) -> dict[str, Any]:
    """Gỡ trạng thái khóa bán kiểm kê CHỈ KHI các bất biến tồn kho và reservation đã được khôi phục (TI-F06)."""
    require_rpc_caller()
    data = _as_dict(payload) if payload is not None else dict(kwargs)
    begin_fresh_tx()
    item_code = str(data["item_code"])
    warehouse = str(data["warehouse"])
    verified_counted_qty = data.get("verified_counted_qty")

    bins_state, holds_state = lock_bins_and_holds([(item_code, warehouse)])
    b = bins_state[(item_code, warehouse)]
    h = holds_state.get((item_code, warehouse))
    if not h or h.get("status") != "ACTIVE":
        return _fail(409, "NO_ACTIVE_HOLD", "Không có trạng thái khóa bán đang hoạt động.")

    actual_qty = float(b["actual_qty"] or 0)
    active_sre = float(b["active_sre_qty"] or 0)
    target_counted = float(verified_counted_qty) if verified_counted_qty is not None else float(h["counted_qty"])

    # Không mở bán lại nếu tồn đếm hoặc tồn sổ vẫn < lượng đang giữ hoặc tồn sổ chưa điều chỉnh khớp tồn đếm!
    if actual_qty + 1e-6 < active_sre or target_counted + 1e-6 < active_sre or abs(actual_qty - target_counted) > 1e-6:
        return _fail(
            409,
            "HOLD_RELEASE_INVARIANT_NOT_RESTORED",
            f"Chưa khôi phục bất biến tồn kho: actual={actual_qty}, active_sre={active_sre}, counted={target_counted}.",
            extra={"actual_qty": actual_qty, "active_sre": active_sre, "counted_qty": target_counted},
        )

    frappe.db.sql(
        """
        UPDATE `tabGate0 Stock Hold`
        SET status = 'RELEASED', counted_qty = %s, updated_at = NOW()
        WHERE item_code = %s AND warehouse = %s
        """,
        (target_counted, item_code, warehouse),
    )
    frappe.db.commit()
    return {
        "ok": True,
        "item_code": item_code,
        "warehouse": warehouse,
        "hold_status": "RELEASED",
        "actual_qty": actual_qty,
        "active_sre": active_sre,
    }


@frappe.whitelist()
def get_sellable_stock(item_code: str, warehouse: str) -> dict[str, Any]:
    """Đọc tồn bán được cho AI Agent & Dashboard — luôn kiểm Stock Hold (TI-F06)."""
    require_rpc_caller()
    b = frappe.db.get_value(
        "Bin",
        {"item_code": item_code, "warehouse": warehouse},
        ["actual_qty", "reserved_qty", "reserved_stock"],
        as_dict=True,
    ) or {"actual_qty": 0, "reserved_qty": 0, "reserved_stock": 0}
    h = frappe.db.sql(
        "SELECT status, latest_event_id, counted_qty FROM `tabGate0 Stock Hold` WHERE item_code = %s AND warehouse = %s",
        (item_code, warehouse),
        as_dict=True,
    )
    hold_active = bool(h and h[0]["status"] == "ACTIVE")
    raw_avail = max(0.0, float(b["actual_qty"] or 0) - float(b["reserved_stock"] or 0))
    return {
        "ok": True,
        "item_code": item_code,
        "warehouse": warehouse,
        "actual_qty": float(b["actual_qty"] or 0),
        "reserved_stock": float(b["reserved_stock"] or 0),
        "hold_active": hold_active,
        "sellable": (not hold_active) and raw_avail > 0,
        "available_for_sale": 0.0 if hold_active else raw_avail,
        "hold_event_id": h[0]["latest_event_id"] if hold_active else None,
    }


# ---------------------------------------------------------------------------
# 9. Tra cứu Idempotency & Đối soát bất biến DB (GATE0-07, Trụ cột 3 TI-F03)
# ---------------------------------------------------------------------------
@frappe.whitelist()
def lookup_idempotency(idempotency_key: str) -> dict[str, Any]:
    """Tra cứu bản ghi đã COMMIT theo idempotency_key (không thấy TX đang in-flight -> NOT_FOUND)."""
    require_rpc_caller()
    begin_fresh_tx()
    rows = frappe.db.sql(
        """
        SELECT idempotency_key, scope, request_hash, status, erp_doc_type, erp_doc_name, response_json
        FROM `tabGate0 Idempotency Key`
        WHERE idempotency_key = %s AND status = 'COMMITTED'
        """,
        (idempotency_key,),
        as_dict=True,
    )
    if not rows:
        return {"ok": True, "found": False, "status": "NOT_FOUND", "idempotency_key": idempotency_key}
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


@frappe.whitelist()
def reconcile_bin_vs_sle_sre(item_prefix: str = "GATE0-") -> dict[str, Any]:
    """Job phát hiện lệch chỉ đọc: kiểm Bin vs SLE cuối cùng, Bin.reserved_stock vs active SRE, Policy vs Usage."""
    require_rpc_caller()
    begin_fresh_tx()
    bins = frappe.db.sql(
        """
        SELECT item_code, warehouse, actual_qty, reserved_stock
        FROM `tabBin`
        WHERE item_code LIKE %s
        ORDER BY item_code, warehouse
        """,
        (f"{item_prefix}%",),
        as_dict=True,
    )
    bin_drifts = []
    for b in bins:
        sle = frappe.db.sql(
            """
            SELECT qty_after_transaction
            FROM `tabStock Ledger Entry`
            WHERE item_code = %s AND warehouse = %s AND is_cancelled = 0
            ORDER BY posting_datetime DESC, creation DESC
            LIMIT 1
            """,
            (b["item_code"], b["warehouse"]),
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
                (b["item_code"], b["warehouse"]),
            )[0][0]
            or 0
        )
        if abs(float(b["actual_qty"] or 0) - sle_qty) > 1e-6 or abs(float(b["reserved_stock"] or 0) - sre_qty) > 1e-6:
            bin_drifts.append(
                {
                    "item_code": b["item_code"],
                    "warehouse": b["warehouse"],
                    "bin_actual": float(b["actual_qty"] or 0),
                    "sle_qty": sle_qty,
                    "bin_reserved_stock": float(b["reserved_stock"] or 0),
                    "active_sre": sre_qty,
                }
            )
    pol_drifts = frappe.db.sql(
        """
        SELECT p.policy_code, p.used_count,
               COALESCE(SUM(CASE WHEN u.status = 'active' THEN 1 ELSE 0 END), 0) AS active_usages
        FROM `tabGate0 Promotion Policy` p
        LEFT JOIN `tabGate0 Coupon Usage` u ON u.policy_code = p.policy_code
        GROUP BY p.policy_code, p.used_count
        HAVING p.used_count != active_usages
        """,
        as_dict=True,
    )
    return {
        "ok": True,
        "checked_bins": len(bins),
        "bin_drifts": bin_drifts,
        "policy_drifts": pol_drifts,
    }


@frappe.whitelist()
def bootstrap_schema() -> dict[str, Any]:
    require_rpc_caller()
    ensure_gate0_tables()
    return {"ok": True}
