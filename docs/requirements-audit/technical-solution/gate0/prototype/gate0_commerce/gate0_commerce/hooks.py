app_name = "gate0_commerce"
app_title = "Gate0 Commerce"
app_publisher = "KN-05.2 Gate 0 Prototype"
app_description = "Sandbox prototype mapping 1-to-1 to cskh_commerce (TI-F01..TI-F06)"
app_email = "gate0@example.invalid"
app_license = "MIT"

# TI-F03: Hook phòng thủ nhiều sự kiện trên 5 DocType thương mại & kho (chặn đường ghi ngoài RPC)
_GUARD = "gate0_commerce.guards.enforce_rpc_only_guard"
_PROTECTED_EVENTS = {
    "before_insert": _GUARD,
    "validate": _GUARD,
    "before_submit": _GUARD,
    "before_cancel": _GUARD,
    "before_update_after_submit": _GUARD,
    "on_update_after_submit": _GUARD,
}

doc_events = {
    "Sales Order": _PROTECTED_EVENTS,
    "Stock Reservation Entry": _PROTECTED_EVENTS,
    "Stock Entry": _PROTECTED_EVENTS,
    "Delivery Note": _PROTECTED_EVENTS,
    "Stock Reconciliation": _PROTECTED_EVENTS,
    "Item Price": {
        "validate": "gate0_commerce.guards.validate_item_price_non_negative",
    },
}

# TI-F03: Chặn trực tiếp các core whitelisted methods ghi đơn/kho/giữ hàng bỏ qua RPC (0 sửa core ERPNext)
override_whitelisted_methods = {
    "erpnext.controllers.accounts_controller.update_child_qty_rate": "gate0_commerce.guards.reject_direct_whitelisted_write",
    "erpnext.selling.doctype.sales_order.sales_order.create_stock_reservation_entries": "gate0_commerce.guards.reject_direct_whitelisted_write",
    "erpnext.selling.doctype.sales_order.sales_order.cancel_stock_reservation_entries": "gate0_commerce.guards.reject_direct_whitelisted_write",
    "erpnext.selling.doctype.sales_order.sales_order.close_or_unclose_sales_orders": "gate0_commerce.guards.reject_direct_whitelisted_write",
    "erpnext.selling.doctype.sales_order.sales_order.update_status": "gate0_commerce.guards.reject_direct_whitelisted_write",
    "erpnext.selling.doctype.sales_order.sales_order.make_delivery_note": "gate0_commerce.guards.reject_direct_whitelisted_write",
    "erpnext.stock.doctype.delivery_note.delivery_note.make_sales_return": "gate0_commerce.guards.reject_direct_whitelisted_write",
    "erpnext.stock.doctype.delivery_note.delivery_note.update_delivery_note_status": "gate0_commerce.guards.reject_direct_whitelisted_write",
}
