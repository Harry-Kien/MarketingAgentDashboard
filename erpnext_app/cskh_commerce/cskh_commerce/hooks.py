"""Khai báo hooks của Thin Custom Frappe App `cskh_commerce` (0 sửa core ERPNext/Frappe)."""

app_name = "cskh_commerce"
app_title = "CSKH Commerce"
app_publisher = "CSKH AI Agent Thesis Project (KN-05.2 B1-Lean)"
app_description = "Thin Custom Frappe App bao ve duong ghi OPS-01, khoa dung chung, break-glass DA-06 va RPC thuong mai nguyen tu"
app_email = "cskh-commerce@example.invalid"
app_license = "MIT"

# Hook phòng thủ đa sự kiện (kể cả xóa on_trash và đổi mã before_rename) cho DocType bắt buộc đi qua RPC
_RPC_GUARD = "cskh_commerce.guards.enforce_rpc_only_guard"
_RPC_ONLY_EVENTS = {
    "before_insert": _RPC_GUARD,
    "validate": _RPC_GUARD,
    "before_submit": _RPC_GUARD,
    "before_cancel": _RPC_GUARD,
    "before_update_after_submit": _RPC_GUARD,
    "on_update_after_submit": _RPC_GUARD,
    "on_trash": _RPC_GUARD,
    "before_rename": _RPC_GUARD,
}

# Hook RBAC + khóa dùng chung tabItem -> tabBin cho ghi Native REST trên Item & Item Price
_ITEM_GUARD = "cskh_commerce.guards.guard_item_write"
_ITEM_EVENTS = {
    "before_insert": _ITEM_GUARD,
    "validate": _ITEM_GUARD,
    "on_trash": _ITEM_GUARD,
    "before_rename": _ITEM_GUARD,
}

_ITEM_PRICE_GUARD = "cskh_commerce.guards.guard_item_price_write"
_ITEM_PRICE_EVENTS = {
    "before_insert": _ITEM_PRICE_GUARD,
    "validate": _ITEM_PRICE_GUARD,
    "on_trash": _ITEM_PRICE_GUARD,
    "before_rename": _ITEM_PRICE_GUARD,
}

_BULK_IMPORT_GUARD = "cskh_commerce.guards.guard_data_import_and_bulk_update"
_BULK_IMPORT_EVENTS = {
    "before_insert": _BULK_IMPORT_GUARD,
    "validate": _BULK_IMPORT_GUARD,
}

doc_events = {
    # 5 DocType giao dịch thương mại & tồn kho
    "Sales Order": _RPC_ONLY_EVENTS,
    "Stock Reservation Entry": _RPC_ONLY_EVENTS,
    "Stock Entry": _RPC_ONLY_EVENTS,
    "Delivery Note": _RPC_ONLY_EVENTS,
    "Stock Reconciliation": _RPC_ONLY_EVENTS,
    # DocType khuyến mãi & sự kiện kiểm kê (ERPNext gốc + CSKH Commerce Custom DocType)
    "Pricing Rule": _RPC_ONLY_EVENTS,
    "Coupon Code": _RPC_ONLY_EVENTS,
    "CSKH Promotion Policy": _RPC_ONLY_EVENTS,
    "CSKH Coupon Usage": _RPC_ONLY_EVENTS,
    "CSKH Stock Discrepancy Event": _RPC_ONLY_EVENTS,
    # Master data cho phép Native REST nhưng bắt buộc khóa cạnh tranh & validate
    "Item": _ITEM_EVENTS,
    "Item Price": _ITEM_PRICE_EVENTS,
    # Chặn Data Import & Bulk Update tạo mới nhắm vào DocType thương mại/kho/giá
    "Data Import": _BULK_IMPORT_EVENTS,
    "Bulk Update": _BULK_IMPORT_EVENTS,
}

# Chặn các whitelisted methods lõi ERPNext & các đường ghi hàng loạt/nhập liệu bỏ qua kiểm soát
override_whitelisted_methods = {
    # 8 core ERPNext order/SRE/delivery write bypasses (kế thừa từ Gate 0)
    "erpnext.controllers.accounts_controller.update_child_qty_rate": "cskh_commerce.guards.reject_direct_whitelisted_write",
    "erpnext.selling.doctype.sales_order.sales_order.create_stock_reservation_entries": "cskh_commerce.guards.reject_direct_whitelisted_write",
    "erpnext.selling.doctype.sales_order.sales_order.cancel_stock_reservation_entries": "cskh_commerce.guards.reject_direct_whitelisted_write",
    "erpnext.selling.doctype.sales_order.sales_order.close_or_unclose_sales_orders": "cskh_commerce.guards.reject_direct_whitelisted_write",
    "erpnext.selling.doctype.sales_order.sales_order.update_status": "cskh_commerce.guards.reject_direct_whitelisted_write",
    "erpnext.selling.doctype.sales_order.sales_order.make_delivery_note": "cskh_commerce.guards.reject_direct_whitelisted_write",
    "erpnext.stock.doctype.delivery_note.delivery_note.make_sales_return": "cskh_commerce.guards.reject_direct_whitelisted_write",
    "erpnext.stock.doctype.delivery_note.delivery_note.update_delivery_note_status": "cskh_commerce.guards.reject_direct_whitelisted_write",
    # Chặn đường vòng Desk Bulk Edit, Data Import, Bulk Delete và Rename trên DocType bảo vệ
    "frappe.desk.doctype.bulk_update.bulk_update.submit_cancel_or_update_docs": "cskh_commerce.guards.guarded_submit_cancel_or_update_docs",
    "frappe.client.bulk_update": "cskh_commerce.guards.guarded_client_bulk_update",
    "frappe.core.doctype.data_import.data_import.form_start_import": "cskh_commerce.guards.guarded_form_start_import",
    "frappe.desk.reportview.delete_items": "cskh_commerce.guards.guarded_delete_items",
    "frappe.client.rename_doc": "cskh_commerce.guards.guarded_client_rename_doc",
    "frappe.model.rename_doc.update_document_title": "cskh_commerce.guards.guarded_update_document_title",
}
