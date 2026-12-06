"""Sandbox-only PoC Custom App (`poc_tx_ext/api.py`) cho RETEST-04 và RETEST-06 (SA-01.8).

KHÔNG sửa bất kỳ dòng mã lõi nào của ERPNext 15.120.0 hoặc Frappe 15.118.0.
Chỉ cài đặt độc lập trên site PoC `poc.kiemthu.local` (stack `erpnext-kiemthu`).
Mục đích: kiểm chứng định lượng (1) khả năng rollback nguyên tử trong 1 DB transaction Frappe
và (2) khả năng báo giá in-memory không lưu DB; KHÔNG phải giải pháp production-ready.
"""
from __future__ import annotations

import json
from typing import Any

import frappe
from frappe.utils import flt


@frappe.whitelist()
def atomic_confirm_sales_order(
    so_name: str,
    lock_bin: int = 1,
    fresh_snapshot: int = 1,
    recheck_price: int = 0,
) -> dict[str, Any]:
    """RETEST-04: Xác nhận Sales Order trong 1 transaction Frappe, đảm bảo giữ đủ 100% SRE.

    Luồng thực thi:
    1. Tải Sales Order Draft hiện có (kiểm tra quyền submit) để lấy khóa `(item_code, warehouse)` & `coupon_code`.
    2. (Nếu lock_bin=1):
       - Nếu `fresh_snapshot=1`: gọi `frappe.db.rollback()` trước khi khóa để đóng read-view cũ
         (do bước xác thực HTTP của Frappe đã mở trước đó). Trong InnoDB `REPEATABLE READ`,
         `SELECT ... FOR UPDATE` không mở consistent-read snapshot; snapshot mới chỉ được tạo ở
         câu `SELECT` thường đầu tiên SAU khi đã nắm khóa, nên Tx đến sau luôn đọc đúng trạng thái
         `SRE` & `tabBin` đã commit của Tx trước.
       - Khóa hàng `tabBin` theo thứ tự xác định `(item_code, warehouse)` bằng `SELECT ... FOR UPDATE`
         và khóa `tabCoupon Code` (nếu có mã giảm giá), sau đó tải lại `Sales Order`.
    3. (Nếu recheck_price=1) Kiểm tra lại `Item Price` hiện hành so với `price_list_rate` trên Draft.
    4. Gọi `so.submit()` chuẩn của ERPNext (tái sử dụng toàn bộ validate, update_reserved_qty,
       update_coupon_code_count, create_stock_reservation_entries).
    5. Đọc lượng SRE thực tế vừa tạo cho TỪNG dòng sản phẩm kho của `so.name`.
       Nếu bất kỳ dòng nào không giữ đủ 100% `stock_qty` -> `frappe.throw(...)` trước khi commit,
       khiến Frappe tự động `ROLLBACK` toàn bộ SO, SRE, Bin và Coupon Code!
    """
    so = frappe.get_doc("Sales Order", so_name)
    so.check_permission("submit")
    if so.docstatus != 0:
        frappe.throw(f"Sales Order {so_name} không ở trạng thái Draft (docstatus={so.docstatus}).")

    # Bước 2: Khóa tài nguyên theo thứ tự xác định để giảm deadlock trên đơn nhiều SKU
    if int(lock_bin):
        pairs = sorted(
            {(it.item_code, it.warehouse) for it in so.items if it.item_code and it.warehouse}
        )
        coupon_name = so.coupon_code
        if int(fresh_snapshot):
            # Đóng read-view cũ trước khi khóa để sau khi chờ khóa xong sẽ đọc snapshot mới nhất
            frappe.db.rollback()
        for item_code, warehouse in pairs:
            frappe.db.sql(
                """
                SELECT name, actual_qty, reserved_qty, reserved_stock
                FROM `tabBin`
                WHERE item_code = %s AND warehouse = %s
                FOR UPDATE
                """,
                (item_code, warehouse),
            )
        if coupon_name:
            frappe.db.sql(
                "SELECT name, used, maximum_use FROM `tabCoupon Code` WHERE name = %s FOR UPDATE",
                (coupon_name,),
            )
        if int(fresh_snapshot):
            so = frappe.get_doc("Sales Order", so_name)
            so.check_permission("submit")
            if so.docstatus != 0:
                frappe.throw(f"Sales Order {so_name} đã thay đổi trạng thái (docstatus={so.docstatus}).")

    # Bước 3 (tùy chọn): Kiểm tra lệch giá bán hiện hành trước khi chốt
    if int(recheck_price):
        from erpnext.stock.get_item_details import get_item_details

        for it in so.items:
            latest = get_item_details({
                "item_code": it.item_code,
                "company": so.company,
                "customer": so.customer,
                "doctype": "Sales Order",
                "selling_price_list": so.selling_price_list,
                "price_list": so.selling_price_list,
                "price_list_currency": so.currency,
                "currency": so.currency,
                "conversion_rate": so.conversion_rate or 1,
                "plc_conversion_rate": so.plc_conversion_rate or 1,
                "qty": it.qty,
                "warehouse": it.warehouse,
                "transaction_date": str(so.transaction_date),
            })
            if flt(latest.get("price_list_rate")) != flt(it.price_list_rate):
                frappe.throw(
                    f"Giá SKU {it.item_code} đã thay đổi từ {flt(it.price_list_rate)} sang {flt(latest.get('price_list_rate'))}."
                )

    # Bước 4: Dùng hoàn toàn `so.submit()` chuẩn của ERPNext
    so.reserve_stock = 1
    for it in so.items:
        if frappe.get_cached_value("Item", it.item_code, "is_stock_item"):
            it.reserve_stock = 1
    so.save()
    so.submit()

    # Bước 5: Xác minh thực tế 100% dòng sản phẩm kho đều đã có SRE đủ `stock_qty`
    # Dùng locking read / truy vấn trực tiếp trong chính transaction hiện tại
    sre_rows = frappe.db.sql(
        """
        SELECT voucher_detail_no, item_code, COALESCE(SUM(reserved_qty), 0) AS qty
        FROM `tabStock Reservation Entry`
        WHERE voucher_type = 'Sales Order' AND voucher_no = %s AND docstatus = 1
        GROUP BY voucher_detail_no, item_code
        """,
        (so.name,),
        as_dict=True,
    )
    reserved_by_row = {r["voucher_detail_no"]: flt(r["qty"]) for r in sre_rows}
    shortages = []
    for it in so.items:
        if not frappe.get_cached_value("Item", it.item_code, "is_stock_item"):
            continue
        need = flt(it.stock_qty)
        got = flt(reserved_by_row.get(it.name, 0.0))
        if got < need:
            shortages.append({"item_code": it.item_code, "needed": need, "reserved": got})

    if shortages:
        # Ném ValidationError TRƯỚC khi HTTP request commit -> Frappe rollback TOÀN BỘ
        # (Sales Order quay về Draft, mọi SRE vừa tạo bị hủy rollback, Bin & Coupon.used không đổi!)
        frappe.throw(
            f"Không giữ đủ 100% tồn kho cho {so.name}: {json.dumps(shortages)} — đã rollback giao dịch.",
            exc=frappe.ValidationError,
        )

    return {
        "status": "CONFIRMED",
        "sales_order": so.name,
        "docstatus": so.docstatus,
        "grand_total": flt(so.grand_total),
        "coupon_code": so.coupon_code,
        "reserved_by_row": reserved_by_row,
    }


@frappe.whitelist()
def stateless_quote(payload: str | dict[str, Any]) -> dict[str, Any]:
    """RETEST-06: Khởi tạo Sales Order hoặc Quotation TRONG BỘ NHỚ và tính giá đầy đủ KHÔNG lưu DB.

    Không gọi `.insert()` hoặc `.save()`, không tiêu hao `Coupon Code.used`.
    Hỗ trợ cả chế độ dùng `Pricing Rule` chuẩn lẫn chế độ `ignore_pricing_rule=1` +
    truyền mức giảm đã tính bởi quy tắc nghiệp vụ (trần giảm tối đa, không cộng dồn, giới hạn/khách).
    """
    data = json.loads(payload) if isinstance(payload, str) else dict(payload)
    doctype = data.get("doctype") or "Sales Order"
    if doctype not in ("Sales Order", "Quotation"):
        frappe.throw("Chỉ hỗ trợ Sales Order hoặc Quotation.")

    # Kiểm tra hiệu lực coupon ở chế độ chỉ đọc (validate_coupon_code KHÔNG tăng used)
    coupon_valid = None
    coupon_error = None
    if data.get("coupon_code"):
        from erpnext.accounts.doctype.pricing_rule.utils import validate_coupon_code

        try:
            validate_coupon_code(data["coupon_code"])
            coupon_valid = True
        except Exception as exc:
            coupon_valid = False
            coupon_error = str(exc)

    doc_dict = {
        "doctype": doctype,
        "company": data["company"],
        "transaction_date": data["transaction_date"],
        "selling_price_list": data["selling_price_list"],
        "currency": data.get("currency", "VND"),
        "ignore_pricing_rule": int(data.get("ignore_pricing_rule", 0)),
        "items": data["items"],
    }
    if doctype == "Sales Order":
        doc_dict["customer"] = data["customer"]
        doc_dict["delivery_date"] = data.get("delivery_date", data["transaction_date"])
        doc_dict["set_warehouse"] = data.get("set_warehouse")
    else:
        doc_dict["quotation_to"] = "Customer"
        doc_dict["party_name"] = data["customer"]

    if data.get("coupon_code") and coupon_valid:
        doc_dict["coupon_code"] = data["coupon_code"]
    if data.get("apply_discount_on"):
        doc_dict["apply_discount_on"] = data["apply_discount_on"]
    if data.get("additional_discount_percentage") is not None:
        doc_dict["additional_discount_percentage"] = flt(data["additional_discount_percentage"])
    if data.get("discount_amount") is not None:
        doc_dict["discount_amount"] = flt(data["discount_amount"])

    # Khởi tạo document HOÀN TOÀN TRONG BỘ NHỚ (không insert/save!)
    doc = frappe.get_doc(doc_dict)
    doc.set_missing_values()
    if not doc.ignore_pricing_rule:
        from erpnext.accounts.doctype.pricing_rule.utils import apply_pricing_rule_on_transaction

        doc.calculate_taxes_and_totals()
        apply_pricing_rule_on_transaction(doc)
    doc.calculate_taxes_and_totals()

    return {
        "doctype": doctype,
        "is_saved_in_db": bool(doc.name and frappe.db.exists(doctype, doc.name)),
        "ignore_pricing_rule": int(doc.ignore_pricing_rule or 0),
        "coupon_code": data.get("coupon_code"),
        "coupon_valid": coupon_valid,
        "coupon_error": coupon_error,
        "total": flt(doc.total),
        "additional_discount_percentage": flt(doc.additional_discount_percentage),
        "discount_amount": flt(doc.discount_amount),
        "grand_total": flt(doc.grand_total),
        "items": [
            {
                "item_code": it.item_code,
                "qty": flt(it.qty),
                "price_list_rate": flt(it.price_list_rate),
                "discount_percentage": flt(it.discount_percentage),
                "discount_amount": flt(it.discount_amount),
                "rate": flt(it.rate),
                "amount": flt(it.amount),
                "pricing_rules": it.pricing_rules,
            }
            for it in doc.items
        ],
    }
