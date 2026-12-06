"""Khởi tạo idempotent toàn bộ schema, Custom Fields, Property Setter (TD-01) và kho cho `cskh_commerce` (WP-PE-02).

Nguyên tắc thiết kế (B1-Lean / ADR-KN05.2-001 / TI-01 / TI-02):
1. Tận dụng cơ chế Frappe chuẩn (`DocType`, `Custom Field`, `Property Setter`, `Warehouse`,
   `Stock Settings`) cho thực thể nghiệp vụ & metadata, đồng thời dùng bảng InnoDB gọn với khóa
   chính đơn/phức hợp tường minh cho 3 bảng khóa đồng thời nóng (`tabCSKH Idempotency Key`,
   `tabCSKH Order Lock`, `tabCSKH Stock Hold`) để `INSERT IGNORE ... FOR UPDATE` hoạt động xác định.
2. Tuyệt đối KHÔNG xóa hoặc ghi đè 6 bảng `tabGate0*`, Custom Fields `gate0_*` hay kho `POC-WH-*`.
3. Không lưu giá bán hay tồn kho dưới dạng Custom Field tư vấn tĩnh trên `Item` (`KD-01`/`KD-02`).
4. Chỉ gắn `Property Setter precision=6` cục bộ cho 10 trường đơn giá trên `Sales Order Item` và
   `Delivery Note Item` (`TD-01`), không đổi global precision của `System Settings`.
"""
from __future__ import annotations

from typing import Any

import frappe
from frappe.custom.doctype.custom_field.custom_field import create_custom_fields

from cskh_commerce.locks import (
    TABLE_IDEMPOTENCY,
    TABLE_ORDER_LOCK,
    TABLE_STOCK_HOLD,
    ensure_break_glass_audit_table,
)

MODULE_NAME = "CSKH Commerce"

# 10 trường đơn giá cần precision=6 theo TD-01 (không sửa global System Settings)
TD01_PRECISION_TARGETS: tuple[tuple[str, str], ...] = (
    ("Sales Order Item", "rate"),
    ("Sales Order Item", "base_rate"),
    ("Sales Order Item", "net_rate"),
    ("Sales Order Item", "base_net_rate"),
    ("Sales Order Item", "discount_amount"),
    ("Delivery Note Item", "rate"),
    ("Delivery Note Item", "base_rate"),
    ("Delivery Note Item", "net_rate"),
    ("Delivery Note Item", "base_net_rate"),
    ("Delivery Note Item", "discount_amount"),
)

# 6 trường tư vấn mỹ phẩm chuẩn SP-10 trên Item (tuyệt đối không có trường giá/tồn tĩnh)
ITEM_ADVISORY_FIELDNAMES: tuple[str, ...] = (
    "custom_skin_type",
    "custom_ingredients",
    "custom_benefits",
    "custom_usage_guide",
    "custom_contraindications",
    "custom_advisory_faq",
)

# Các Custom DocType nghiệp vụ do cskh_commerce quản lý
MANAGED_DOCTYPES: tuple[str, ...] = (
    "CSKH Promo Target Item",
    "CSKH Promo Target Group",
    "CSKH Promotion Policy",
    "CSKH Coupon Usage",
    "CSKH Stock Discrepancy Event",
)

# 3 bảng InnoDB kỹ thuật khóa/idempotency + 1 bảng kiểm toán break-glass (WP-PE-01)
TECHNICAL_LOCK_TABLES: tuple[str, ...] = (
    TABLE_IDEMPOTENCY,
    TABLE_ORDER_LOCK,
    TABLE_STOCK_HOLD,
)


def _ensure_module_def() -> None:
    if not frappe.db.exists("Module Def", MODULE_NAME):
        doc = frappe.new_doc("Module Def")
        doc.module_name = MODULE_NAME
        doc.app_name = "cskh_commerce"
        doc.insert(ignore_permissions=True)


def _doctype_specs() -> list[dict[str, Any]]:
    """Khai báo 5 Custom DocType chuẩn Frappe (2 child table điều kiện KM + 3 thực thể lõi)."""
    base_perm = [{"role": "System Manager", "read": 1, "write": 0, "create": 0, "delete": 0}]
    return [
        {
            "name": "CSKH Promo Target Item",
            "istable": 1,
            "fields": [
                # Dùng Data thay vì Link để tránh LinkExistsError chặn xóa SKU chưa giao dịch (RETEST-07)
                {
                    "fieldname": "item_code",
                    "label": "Mã SKU áp dụng",
                    "fieldtype": "Data",
                    "reqd": 1,
                    "search_index": 1,
                    "in_list_view": 1,
                },
            ],
        },
        {
            "name": "CSKH Promo Target Group",
            "istable": 1,
            "fields": [
                {
                    "fieldname": "item_group",
                    "label": "Nhóm sản phẩm áp dụng",
                    "fieldtype": "Data",
                    "reqd": 1,
                    "search_index": 1,
                    "in_list_view": 1,
                },
            ],
        },
        {
            "name": "CSKH Promotion Policy",
            "istable": 0,
            "autoname": "field:policy_code",
            "permissions": base_perm,
            "fields": [
                {"fieldname": "policy_code", "label": "Mã chính sách", "fieldtype": "Data", "reqd": 1, "unique": 1, "in_list_view": 1},
                {"fieldname": "title", "label": "Tên chương trình", "fieldtype": "Data", "reqd": 1, "in_list_view": 1},
                {"fieldname": "status", "label": "Trạng thái", "fieldtype": "Select", "options": "draft\nactive\npaused\nexpired\narchived", "default": "active", "reqd": 1, "in_list_view": 1, "search_index": 1},
                {"fieldname": "policy_type", "label": "Loại kích hoạt", "fieldtype": "Select", "options": "voucher\nauto", "default": "voucher", "reqd": 1, "in_list_view": 1, "search_index": 1},
                {"fieldname": "voucher_code", "label": "Mã voucher", "fieldtype": "Data", "unique": 1},
                {"fieldname": "discount_scope", "label": "Phạm vi áp dụng", "fieldtype": "Select", "options": "order\nitem\ncategory\nshipping", "default": "order", "reqd": 1},
                {"fieldname": "discount_type", "label": "Kiểu giảm giá", "fieldtype": "Select", "options": "fixed\npercent", "default": "fixed", "reqd": 1},
                {"fieldname": "discount_value", "label": "Giá trị giảm", "fieldtype": "Float", "default": "0", "reqd": 1},
                {"fieldname": "max_discount_vnd", "label": "Trần giảm tối đa (VND)", "fieldtype": "Int", "default": "0"},
                {"fieldname": "min_order_amount_vnd", "label": "Đơn tối thiểu (VND)", "fieldtype": "Int", "default": "0"},
                {"fieldname": "min_item_qty", "label": "Số lượng tối thiểu", "fieldtype": "Float", "default": "0"},
                {"fieldname": "priority", "label": "Độ ưu tiên (số nhỏ ưu tiên cao)", "fieldtype": "Int", "default": "100"},
                {"fieldname": "max_total_uses", "label": "Giới hạn tổng lượt (0=không giới hạn)", "fieldtype": "Int", "default": "0"},
                {"fieldname": "max_per_customer", "label": "Giới hạn mỗi khách (0=không giới hạn)", "fieldtype": "Int", "default": "0"},
                {"fieldname": "used_count", "label": "Số lượt đã dùng", "fieldtype": "Int", "default": "0", "read_only": 1},
                {"fieldname": "enabled", "label": "Đang bật", "fieldtype": "Check", "default": "1", "search_index": 1},
                {"fieldname": "valid_from", "label": "Hiệu lực từ (Asia/Ho_Chi_Minh)", "fieldtype": "Datetime"},
                {"fieldname": "valid_upto", "label": "Hiệu lực đến (Asia/Ho_Chi_Minh)", "fieldtype": "Datetime"},
                {"fieldname": "version", "label": "Phiên bản chính sách", "fieldtype": "Int", "default": "1", "read_only": 1},
                {"fieldname": "cskh_actor_username", "label": "Nhân viên thao tác CSKH", "fieldtype": "Data"},
                {"fieldname": "eligible_items_json", "label": "Danh sách SKU áp dụng (JSON)", "fieldtype": "Long Text"},
                {"fieldname": "eligible_categories_json", "label": "Danh sách nhóm SP áp dụng (JSON)", "fieldtype": "Long Text"},
                {"fieldname": "applicable_items", "label": "Sản phẩm áp dụng", "fieldtype": "Table", "options": "CSKH Promo Target Item"},
                {"fieldname": "applicable_categories", "label": "Nhóm sản phẩm áp dụng", "fieldtype": "Table", "options": "CSKH Promo Target Group"},
            ],
        },
        {
            "name": "CSKH Coupon Usage",
            "istable": 0,
            "autoname": "hash",
            "permissions": base_perm,
            "fields": [
                {"fieldname": "policy_code", "label": "Chính sách khuyến mãi", "fieldtype": "Link", "options": "CSKH Promotion Policy", "reqd": 1, "search_index": 1, "in_list_view": 1},
                {"fieldname": "voucher_code", "label": "Snapshot mã voucher", "fieldtype": "Data", "search_index": 1, "in_list_view": 1},
                # cskh_contact_id là UUID C360 hiện hành (cập nhật khi merge/unmerge); original_cskh_contact_id bất biến lúc chốt đơn
                {"fieldname": "cskh_contact_id", "label": "CSKH Contact ID hiện hành (C360)", "fieldtype": "Data", "reqd": 1, "search_index": 1, "in_list_view": 1},
                {"fieldname": "original_cskh_contact_id", "label": "CSKH Contact ID gốc lúc chốt đơn", "fieldtype": "Data", "reqd": 1, "search_index": 1},
                {"fieldname": "merged_from_contact_ids_json", "label": "Vết hợp nhất Contact C360 (JSON)", "fieldtype": "Long Text"},
                {"fieldname": "cskh_order_id", "label": "Mã đơn hàng CSKH", "fieldtype": "Data", "reqd": 1, "search_index": 1},
                {"fieldname": "sales_order", "label": "Sales Order ERPNext", "fieldtype": "Link", "options": "Sales Order", "reqd": 1, "search_index": 1, "in_list_view": 1},
                {"fieldname": "discount_vnd", "label": "Tiền giảm thực tế (VND)", "fieldtype": "Int", "default": "0"},
                {"fieldname": "status", "label": "Trạng thái lượt dùng", "fieldtype": "Select", "options": "active\nreleased", "default": "active", "reqd": 1, "search_index": 1, "in_list_view": 1},
                {"fieldname": "idempotency_key", "label": "Idempotency Key", "fieldtype": "Data", "reqd": 1, "unique": 1},
                {"fieldname": "used_at", "label": "Thời điểm sử dụng", "fieldtype": "Datetime"},
                {"fieldname": "released_at", "label": "Thời điểm hoàn lượt", "fieldtype": "Datetime"},
                {"fieldname": "release_reason", "label": "Lý do hoàn lượt", "fieldtype": "Data"},
            ],
        },
        {
            "name": "CSKH Stock Discrepancy Event",
            "istable": 0,
            "autoname": "hash",
            "permissions": base_perm,
            "fields": [
                {"fieldname": "item_code", "label": "Mã SKU", "fieldtype": "Data", "reqd": 1, "search_index": 1, "in_list_view": 1},
                {"fieldname": "warehouse", "label": "Kho kiểm kê", "fieldtype": "Data", "reqd": 1, "search_index": 1, "in_list_view": 1},
                {"fieldname": "system_actual_qty", "label": "Tồn thực hệ thống", "fieldtype": "Float", "reqd": 1},
                {"fieldname": "reserved_stock", "label": "Tồn đang giữ (active SRE)", "fieldtype": "Float", "reqd": 1},
                {"fieldname": "counted_qty", "label": "Số lượng kiểm đếm thực tế", "fieldtype": "Float", "reqd": 1},
                {"fieldname": "shortage", "label": "Lượng thiếu hụt (reserved - counted)", "fieldtype": "Float", "reqd": 1},
                {"fieldname": "affected_orders_json", "label": "Danh sách đơn bị ảnh hưởng (JSON)", "fieldtype": "Long Text"},
                {"fieldname": "actor", "label": "Người thực hiện kiểm kê", "fieldtype": "Data", "reqd": 1},
                {"fieldname": "idempotency_key", "label": "Idempotency Key", "fieldtype": "Data", "unique": 1},
                {"fieldname": "detected_at", "label": "Thời điểm phát hiện", "fieldtype": "Datetime"},
            ],
        },
    ]


def ensure_custom_doctypes() -> dict[str, Any]:
    """Khởi tạo/đồng bộ idempotent 5 Custom DocType Frappe của `cskh_commerce`."""
    _ensure_module_def()
    created: list[str] = []
    updated: list[str] = []
    unchanged: list[str] = []

    for spec in _doctype_specs():
        dt_name = spec["name"]
        if not frappe.db.exists("DocType", dt_name):
            doc = frappe.new_doc("DocType")
            doc.name = dt_name
            doc.module = MODULE_NAME
            doc.custom = 1
            doc.istable = int(spec.get("istable", 0))
            if spec.get("autoname"):
                doc.autoname = spec["autoname"]
            for field in spec["fields"]:
                doc.append("fields", field)
            for perm in spec.get("permissions", []):
                doc.append("permissions", perm)
            doc.insert(ignore_permissions=True)
            created.append(dt_name)
        else:
            doc = frappe.get_doc("DocType", dt_name)
            existing_by_name = {f.fieldname: f for f in (doc.fields or [])}
            dirty = False
            if doc.module != MODULE_NAME:
                doc.module = MODULE_NAME
                dirty = True
            for field in spec["fields"]:
                fn = field["fieldname"]
                if fn not in existing_by_name:
                    doc.append("fields", field)
                    dirty = True
                else:
                    cur = existing_by_name[fn]
                    for attr in ("fieldtype", "options", "reqd", "unique", "read_only", "search_index"):
                        expected_val = field.get(attr)
                        if expected_val is not None:
                            cur_val = getattr(cur, attr, None)
                            if attr in ("reqd", "unique", "read_only", "search_index"):
                                if int(cur_val or 0) != int(expected_val):
                                    setattr(cur, attr, int(expected_val))
                                    dirty = True
                            elif str(cur_val or "") != str(expected_val):
                                setattr(cur, attr, expected_val)
                                dirty = True
            if dirty:
                doc.save(ignore_permissions=True)
                updated.append(dt_name)
            else:
                unchanged.append(dt_name)

    frappe.db.commit()
    return {"created": created, "updated": updated, "unchanged": unchanged}


def _ensure_index(table_name: str, index_name: str, columns_sql: str) -> bool:
    """Tạo composite index InnoDB idempotent nếu chưa tồn tại."""
    existing = frappe.db.sql(
        f"SHOW INDEX FROM `{table_name}` WHERE Key_name = %s",
        (index_name,),
    )
    if existing:
        return False
    frappe.db.sql(f"CREATE INDEX `{index_name}` ON `{table_name}` ({columns_sql})")
    return True


def ensure_technical_tables_and_indexes() -> dict[str, Any]:
    """Tạo idempotent 3 bảng khóa InnoDB nóng + bảng kiểm toán DA-06 + composite indexes."""
    ensure_break_glass_audit_table()

    ddls = [
        f"""
        CREATE TABLE IF NOT EXISTS `{TABLE_IDEMPOTENCY}` (
            idempotency_key VARCHAR(190) NOT NULL PRIMARY KEY,
            scope VARCHAR(64) NOT NULL,
            request_hash VARCHAR(64) NOT NULL,
            status VARCHAR(32) NOT NULL DEFAULT 'IN_PROGRESS',
            erp_doc_type VARCHAR(64) NULL,
            erp_doc_name VARCHAR(140) NULL,
            response_json LONGTEXT NULL,
            created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
            INDEX idx_cskh_idem_scope_status (scope, status)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
        """,
        f"""
        CREATE TABLE IF NOT EXISTS `{TABLE_ORDER_LOCK}` (
            cskh_order_id VARCHAR(140) NOT NULL PRIMARY KEY,
            active_sales_order VARCHAR(140) NULL,
            current_revision INT NOT NULL DEFAULT 0,
            status VARCHAR(32) NOT NULL DEFAULT 'INIT',
            delivery_note VARCHAR(140) NULL,
            updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
            INDEX idx_cskh_ol_so (active_sales_order)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
        """,
        f"""
        CREATE TABLE IF NOT EXISTS `{TABLE_STOCK_HOLD}` (
            item_code VARCHAR(140) NOT NULL,
            warehouse VARCHAR(140) NOT NULL,
            status VARCHAR(32) NOT NULL DEFAULT 'ACTIVE',
            latest_event_name VARCHAR(140) NULL,
            counted_qty DECIMAL(18, 6) NOT NULL DEFAULT 0,
            reserved_at_detection DECIMAL(18, 6) NOT NULL DEFAULT 0,
            released_by VARCHAR(140) NULL,
            released_at DATETIME NULL,
            release_note VARCHAR(500) NULL,
            updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
            PRIMARY KEY (item_code, warehouse),
            INDEX idx_cskh_sh_status (status)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
        """,
    ]
    for ddl in ddls:
        frappe.db.sql(ddl)

    # Composite indexes phục vụ kiểm đếm voucher dưới khóa (<1ms) kể cả sau merge/unmerge C360 (PG0-03)
    indexes_to_ensure = [
        ("tabCSKH Promotion Policy", "idx_cskh_pp_type_enabled", "policy_type, enabled, status, priority"),
        ("tabCSKH Coupon Usage", "idx_cskh_cu_pol_cust", "policy_code, cskh_contact_id, status"),
        ("tabCSKH Coupon Usage", "idx_cskh_cu_pol_orig_cust", "policy_code, original_cskh_contact_id, status"),
        ("tabCSKH Coupon Usage", "idx_cskh_cu_so", "sales_order, status"),
        ("tabCSKH Coupon Usage", "idx_cskh_cu_order", "cskh_order_id, status"),
        ("tabCSKH Stock Discrepancy Event", "idx_cskh_sde_item_wh", "item_code, warehouse"),
    ]
    created_indexes: list[str] = []
    for table_name, idx_name, cols in indexes_to_ensure:
        if _ensure_index(table_name, idx_name, cols):
            created_indexes.append(f"{table_name}.{idx_name}")

    frappe.db.commit()
    return {
        "technical_tables": list(TECHNICAL_LOCK_TABLES),
        "created_indexes": created_indexes,
    }


def ensure_custom_fields() -> dict[str, Any]:
    """Tạo/cập nhật idempotent Custom Fields SP-10 (Item) & liên kết C360/Đơn/Vận chuyển.

    Giữ nguyên toàn bộ fieldname đã có trên site kiểm thử (`custom_skin_type`, `custom_ingredients`,
    `custom_usage_guide`, 5 trường `custom_shipping_*`) để không mất dữ liệu hay tạo trùng trường.
    """
    custom_fields: dict[str, list[dict[str, Any]]] = {
        "Item": [
            {
                "fieldname": "custom_cskh_advisory_section",
                "label": "Hồ sơ tư vấn sản phẩm (CSKH)",
                "fieldtype": "Section Break",
                "collapsible": 1,
                "insert_after": "description",
            },
            {
                "fieldname": "custom_skin_type",
                "label": "Loại da phù hợp",
                "fieldtype": "Small Text",
                "insert_after": "custom_cskh_advisory_section",
            },
            {
                "fieldname": "custom_ingredients",
                "label": "Thành phần",
                "fieldtype": "Text",
                "insert_after": "custom_skin_type",
            },
            {
                "fieldname": "custom_benefits",
                "label": "Công dụng",
                "fieldtype": "Text",
                "insert_after": "custom_ingredients",
            },
            {
                "fieldname": "custom_usage_guide",
                "label": "Hướng dẫn sử dụng",
                "fieldtype": "Text",
                "insert_after": "custom_benefits",
            },
            {
                "fieldname": "custom_contraindications",
                "label": "Lưu ý và chống chỉ định",
                "fieldtype": "Text",
                "insert_after": "custom_usage_guide",
            },
            {
                "fieldname": "custom_advisory_faq",
                "label": "Thông tin tư vấn & FAQ sản phẩm",
                "fieldtype": "Long Text",
                "insert_after": "custom_contraindications",
            },
        ],
        "Customer": [
            {
                "fieldname": "custom_cskh_contact_id",
                "label": "CSKH Contact ID (C360)",
                "fieldtype": "Data",
                "search_index": 1,
                "insert_after": "customer_name",
            },
        ],
        "Sales Order": [
            {
                "fieldname": "custom_cskh_section",
                "label": "Liên kết CSKH, Khuyến mãi & Giao nhận",
                "fieldtype": "Section Break",
                "collapsible": 1,
                "insert_after": "po_no",
            },
            {
                "fieldname": "custom_cskh_order_id",
                "label": "CSKH Order ID",
                "fieldtype": "Data",
                "search_index": 1,
                "read_only": 1,
                "insert_after": "custom_cskh_section",
            },
            {
                "fieldname": "custom_cskh_contact_id",
                "label": "CSKH Contact ID (C360)",
                "fieldtype": "Data",
                "search_index": 1,
                "read_only": 1,
                "insert_after": "custom_cskh_order_id",
            },
            {
                "fieldname": "custom_cskh_idempotency_key",
                "label": "CSKH Idempotency Key",
                "fieldtype": "Data",
                "search_index": 1,
                "read_only": 1,
                "insert_after": "custom_cskh_contact_id",
            },
            {
                "fieldname": "custom_promo_policy_code",
                "label": "Chính sách khuyến mãi CSKH",
                "fieldtype": "Link",
                "options": "CSKH Promotion Policy",
                "search_index": 1,
                "read_only": 1,
                "insert_after": "custom_cskh_idempotency_key",
            },
            {
                "fieldname": "custom_promo_coupon_code",
                "label": "Mã voucher áp dụng",
                "fieldtype": "Data",
                "read_only": 1,
                "insert_after": "custom_promo_policy_code",
            },
            {
                "fieldname": "custom_promo_discount_vnd",
                "label": "Tổng giảm khuyến mãi (VND)",
                "fieldtype": "Int",
                "read_only": 1,
                "insert_after": "custom_promo_coupon_code",
            },
            {
                "fieldname": "custom_quote_hash",
                "label": "Quote Hash (TI-F04)",
                "fieldtype": "Data",
                "read_only": 1,
                "insert_after": "custom_promo_discount_vnd",
            },
            {
                "fieldname": "custom_override_approval_id",
                "label": "Mã phê duyệt giảm giá ngoài chính sách",
                "fieldtype": "Data",
                "read_only": 1,
                "insert_after": "custom_quote_hash",
            },
            {
                "fieldname": "custom_receiver_name",
                "label": "Tên người nhận",
                "fieldtype": "Data",
                "allow_on_submit": 1,
                "insert_after": "custom_override_approval_id",
            },
            {
                "fieldname": "custom_receiver_phone",
                "label": "SĐT người nhận",
                "fieldtype": "Data",
                "allow_on_submit": 1,
                "insert_after": "custom_receiver_name",
            },
            {
                "fieldname": "custom_shipping_address",
                "label": "Địa chỉ giao hàng",
                "fieldtype": "Small Text",
                "allow_on_submit": 1,
                "insert_after": "custom_receiver_phone",
            },
            {
                "fieldname": "custom_shipping_note",
                "label": "Ghi chú giao hàng",
                "fieldtype": "Small Text",
                "allow_on_submit": 1,
                "insert_after": "custom_shipping_address",
            },
            {
                "fieldname": "custom_shipping_fee_original",
                "label": "Phí vận chuyển gốc (VND)",
                "fieldtype": "Int",
                "allow_on_submit": 1,
                "insert_after": "custom_shipping_note",
            },
            {
                "fieldname": "custom_shipping_fee_discount",
                "label": "Giảm phí vận chuyển (VND)",
                "fieldtype": "Int",
                "allow_on_submit": 1,
                "insert_after": "custom_shipping_fee_original",
            },
            # 5 trường đồng bộ vận đơn hiện hữu (giữ nguyên tên & allow_on_submit=1)
            {
                "fieldname": "custom_shipping_tracking_number",
                "label": "Mã vận đơn",
                "fieldtype": "Data",
                "allow_on_submit": 1,
                "insert_after": "custom_shipping_fee_discount",
            },
            {
                "fieldname": "custom_shipping_carrier",
                "label": "Đơn vị vận chuyển",
                "fieldtype": "Data",
                "allow_on_submit": 1,
                "insert_after": "custom_shipping_tracking_number",
            },
            {
                "fieldname": "custom_shipping_status",
                "label": "Trạng thái vận chuyển",
                "fieldtype": "Data",
                "allow_on_submit": 1,
                "insert_after": "custom_shipping_carrier",
            },
            {
                "fieldname": "custom_shipping_synced_at",
                "label": "Đồng bộ vận chuyển lúc",
                "fieldtype": "Datetime",
                "allow_on_submit": 1,
                "insert_after": "custom_shipping_status",
            },
            {
                "fieldname": "custom_shipping_reference",
                "label": "Tham chiếu vận chuyển",
                "fieldtype": "Data",
                "allow_on_submit": 1,
                "insert_after": "custom_shipping_synced_at",
            },
        ],
        "Sales Order Item": [
            {
                "fieldname": "custom_line_promo_discount_vnd",
                "label": "Giảm giá cấp dòng (VND)",
                "fieldtype": "Int",
                "read_only": 1,
                "insert_after": "discount_amount",
            },
            {
                "fieldname": "custom_allocated_order_discount_vnd",
                "label": "Giảm cấp đơn phân bổ (VND)",
                "fieldtype": "Int",
                "read_only": 1,
                "insert_after": "custom_line_promo_discount_vnd",
            },
            {
                "fieldname": "custom_net_line_total_vnd",
                "label": "Thành tiền ròng dòng (VND)",
                "fieldtype": "Int",
                "read_only": 1,
                "insert_after": "custom_allocated_order_discount_vnd",
            },
        ],
        "Delivery Note": [
            {
                "fieldname": "custom_cskh_order_id",
                "label": "CSKH Order ID",
                "fieldtype": "Data",
                "search_index": 1,
                "read_only": 1,
                "insert_after": "po_no",
            },
            {
                "fieldname": "custom_cskh_return_request_id",
                "label": "CSKH Return Request ID (RMA)",
                "fieldtype": "Data",
                "search_index": 1,
                "read_only": 1,
                "insert_after": "custom_cskh_order_id",
            },
        ],
    }

    before_names = set(frappe.get_all("Custom Field", pluck="name"))
    create_custom_fields(custom_fields, update=True)
    frappe.db.commit()
    after_names = set(frappe.get_all("Custom Field", pluck="name"))

    return {
        "managed_counts_by_doctype": {dt: len(fields) for dt, fields in custom_fields.items()},
        "newly_created_custom_fields": sorted(after_names - before_names),
        "total_managed_custom_fields": sum(len(fields) for fields in custom_fields.values()),
    }


def ensure_td01_property_setters() -> dict[str, Any]:
    """Áp dụng cục bộ Property Setter `precision=6` theo TD-01 (0 đổi global System Settings)."""
    created: list[str] = []
    preserved: list[str] = []

    for dt, fn in TD01_PRECISION_TARGETS:
        ps_name = f"{dt}-{fn}-precision"
        if frappe.db.exists("Property Setter", ps_name):
            cur = frappe.db.get_value("Property Setter", ps_name, "value")
            if str(cur) != "6":
                frappe.db.set_value("Property Setter", ps_name, "value", "6")
            preserved.append(ps_name)
        else:
            ps = frappe.new_doc("Property Setter")
            ps.doctype_or_field = "DocField"
            ps.doc_type = dt
            ps.field_name = fn
            ps.property = "precision"
            ps.property_type = "Select"
            ps.value = "6"
            ps.insert(ignore_permissions=True)
            created.append(ps_name)

    frappe.db.commit()
    return {
        "created": created,
        "preserved": preserved,
        "total_td01_property_setters": len(TD01_PRECISION_TARGETS),
    }


def ensure_stock_settings_and_warehouses(company: str) -> dict[str, Any]:
    """Bật Stock Reservation (tắt giữ hàng một phần) và khởi tạo kho `WH_MAIN`, `WH_DAMAGED` idempotent."""
    if not frappe.db.exists("Company", company):
        frappe.throw(f"Không tìm thấy Company '{company}' để cấu hình kho.", frappe.DoesNotExistError)

    # 1. Stock Settings: bật giữ hàng, cấm giữ một phần (OPEN-06), cấm tồn âm và cấm giao/nhận vượt lượng đặt (TI-02)
    ss = frappe.get_doc("Stock Settings")
    ss_changes: dict[str, Any] = {}
    desired_ss: dict[str, int | float] = {
        "enable_stock_reservation": 1,
        "allow_partial_reservation": 0,
        "allow_negative_stock": 0,
        "over_delivery_receipt_allowance": 0.0,
    }
    for fieldname, expected in desired_ss.items():
        if hasattr(ss, fieldname) and abs(float(getattr(ss, fieldname) or 0) - float(expected)) > 1e-9:
            setattr(ss, fieldname, expected)
            ss_changes[fieldname] = expected
    if ss_changes:
        ss.save(ignore_permissions=True)

    # 2. Tìm kho nhóm gốc của Company và tạo WH_MAIN, WH_DAMAGED idempotent (không chạm kho POC-WH-*)
    abbr = frappe.db.get_value("Company", company, "abbr")
    root_wh = frappe.db.get_value(
        "Warehouse",
        {"company": company, "is_group": 1, "parent_warehouse": ["in", ["", None]]},
        "name",
    ) or f"All Warehouses - {abbr}"

    warehouses_out: dict[str, str] = {}
    created_warehouses: list[str] = []
    for wh_code in ("WH_MAIN", "WH_DAMAGED"):
        existing_name = frappe.db.get_value(
            "Warehouse",
            {"warehouse_name": wh_code, "company": company},
            "name",
        )
        if existing_name:
            warehouses_out[wh_code] = str(existing_name)
        else:
            wh = frappe.new_doc("Warehouse")
            wh.warehouse_name = wh_code
            wh.company = company
            wh.parent_warehouse = root_wh
            wh.is_group = 0
            wh.insert(ignore_permissions=True)
            warehouses_out[wh_code] = str(wh.name)
            created_warehouses.append(str(wh.name))

    frappe.db.commit()
    return {
        "company": company,
        "company_abbr": abbr,
        "stock_settings_updated": ss_changes,
        "stock_settings_effective": {
            "enable_stock_reservation": int(getattr(ss, "enable_stock_reservation", 0) or 0),
            "allow_partial_reservation": int(getattr(ss, "allow_partial_reservation", 0) or 0),
            "allow_negative_stock": int(getattr(ss, "allow_negative_stock", 0) or 0),
            "over_delivery_receipt_allowance": float(getattr(ss, "over_delivery_receipt_allowance", 0) or 0),
        },
        "warehouses": warehouses_out,
        "created_warehouses": created_warehouses,
    }


def bootstrap_wp_pe_02_schema(company: str) -> dict[str, Any]:
    """Chạy trọn bộ khởi tạo WP-PE-02 theo thứ tự phụ thuộc an toàn & idempotent."""
    doctypes_info = ensure_custom_doctypes()
    tables_info = ensure_technical_tables_and_indexes()
    cf_info = ensure_custom_fields()
    ps_info = ensure_td01_property_setters()
    stock_info = ensure_stock_settings_and_warehouses(company)
    return {
        "doctypes": doctypes_info,
        "tables_and_indexes": tables_info,
        "custom_fields": cf_info,
        "td01_property_setters": ps_info,
        "stock_and_warehouses": stock_info,
    }
