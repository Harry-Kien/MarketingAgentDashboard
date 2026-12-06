"""Thư viện khóa tài nguyên & idempotency dùng chung cho gate0_commerce (ánh xạ 1-1 sang cskh_commerce/stock_locks.py).

Thứ tự khóa bất biến toàn cục (tránh deadlock đa tài nguyên & đa RPC):
  1. tabGate0 Idempotency Key (idempotency_key)
  2. tabGate0 Order Lock (cskh_order_id)
  3. tabDelivery Note + tabDelivery Note Item (theo name ASC - chỉ trong return_goods)
  4. tabItem (nếu chưa có Bin) -> tabBin (theo (item_code, warehouse) ASC)
  5. tabGate0 Stock Hold (đọc khóa sau tabBin)
  6. tabGate0 Promotion Policy (theo policy_code ASC - gồm cả policy cũ & mới khi sửa đơn)
"""
from __future__ import annotations

import hashlib
import json
import random
import time
from typing import Any, Callable

import frappe
from erpnext.stock.utils import get_or_make_bin


def canonical_json(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def compute_request_hash(payload: dict[str, Any]) -> str:
    """Tính SHA-256 phía server trực tiếp từ canonical payload thực tế (TI-F01)."""
    # Loại bỏ các trường điều khiển fault-injection thuần túy test hoặc hash client gửi kèm
    clean = {
        k: v
        for k, v in payload.items()
        if k not in {"client_request_hash", "fault_inject", "simulate_delay_ms"}
    }
    return hashlib.sha256(canonical_json(clean).encode("utf-8")).hexdigest()


def ensure_gate0_tables() -> None:
    """Khởi tạo 6 bảng InnoDB riêng biệt cho prototype Gate 0 (0 ảnh hưởng schema core ERPNext)."""
    ddls = [
        """
        CREATE TABLE IF NOT EXISTS `tabGate0 Promotion Policy` (
            policy_code VARCHAR(140) NOT NULL PRIMARY KEY,
            policy_type VARCHAR(32) NOT NULL DEFAULT 'voucher',
            voucher_code VARCHAR(140) NULL UNIQUE,
            discount_scope VARCHAR(32) NOT NULL DEFAULT 'order',
            discount_type VARCHAR(32) NOT NULL DEFAULT 'fixed',
            discount_value DECIMAL(18, 4) NOT NULL DEFAULT 0,
            max_discount_vnd BIGINT NOT NULL DEFAULT 0,
            min_order_amount_vnd BIGINT NOT NULL DEFAULT 0,
            eligible_items_json LONGTEXT NULL,
            priority INT NOT NULL DEFAULT 100,
            max_total_uses INT NOT NULL DEFAULT 0,
            max_per_customer INT NOT NULL DEFAULT 0,
            used_count INT NOT NULL DEFAULT 0,
            enabled TINYINT(1) NOT NULL DEFAULT 1,
            valid_from DATETIME NULL,
            valid_upto DATETIME NULL,
            version INT NOT NULL DEFAULT 1,
            updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
        """,
        """
        CREATE TABLE IF NOT EXISTS `tabGate0 Coupon Usage` (
            id BIGINT NOT NULL AUTO_INCREMENT PRIMARY KEY,
            policy_code VARCHAR(140) NOT NULL,
            cskh_contact_id VARCHAR(140) NOT NULL,
            cskh_order_id VARCHAR(140) NOT NULL,
            sales_order VARCHAR(140) NOT NULL,
            status VARCHAR(32) NOT NULL DEFAULT 'active',
            created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
            released_at DATETIME NULL,
            INDEX idx_g0_pol_cust (policy_code, cskh_contact_id, status),
            INDEX idx_g0_so (sales_order, status),
            INDEX idx_g0_order (cskh_order_id, status)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
        """,
        """
        CREATE TABLE IF NOT EXISTS `tabGate0 Idempotency Key` (
            idempotency_key VARCHAR(190) NOT NULL PRIMARY KEY,
            scope VARCHAR(64) NOT NULL,
            request_hash VARCHAR(64) NOT NULL,
            status VARCHAR(32) NOT NULL DEFAULT 'IN_PROGRESS',
            erp_doc_type VARCHAR(64) NULL,
            erp_doc_name VARCHAR(140) NULL,
            response_json LONGTEXT NULL,
            created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
        """,
        """
        CREATE TABLE IF NOT EXISTS `tabGate0 Order Lock` (
            cskh_order_id VARCHAR(140) NOT NULL PRIMARY KEY,
            active_sales_order VARCHAR(140) NULL,
            current_revision INT NOT NULL DEFAULT 0,
            status VARCHAR(32) NOT NULL DEFAULT 'INIT',
            delivery_note VARCHAR(140) NULL,
            updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
        """,
        """
        CREATE TABLE IF NOT EXISTS `tabGate0 Stock Hold` (
            item_code VARCHAR(140) NOT NULL,
            warehouse VARCHAR(140) NOT NULL,
            status VARCHAR(32) NOT NULL DEFAULT 'ACTIVE',
            latest_event_id BIGINT NULL,
            counted_qty DECIMAL(18, 6) NOT NULL DEFAULT 0,
            reserved_at_detection DECIMAL(18, 6) NOT NULL DEFAULT 0,
            updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
            PRIMARY KEY (item_code, warehouse)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
        """,
        """
        CREATE TABLE IF NOT EXISTS `tabGate0 Stock Discrepancy Event` (
            id BIGINT NOT NULL AUTO_INCREMENT PRIMARY KEY,
            item_code VARCHAR(140) NOT NULL,
            warehouse VARCHAR(140) NOT NULL,
            system_actual_qty DECIMAL(18, 6) NOT NULL,
            reserved_stock DECIMAL(18, 6) NOT NULL,
            counted_qty DECIMAL(18, 6) NOT NULL,
            shortage DECIMAL(18, 6) NOT NULL,
            affected_orders_json LONGTEXT NULL,
            actor VARCHAR(140) NOT NULL,
            idempotency_key VARCHAR(190) NULL,
            created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
            INDEX idx_g0_disc_item_wh (item_code, warehouse)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
        """,
    ]
    for ddl in ddls:
        frappe.db.sql(ddl)
    frappe.db.commit()


def begin_fresh_tx() -> None:
    """Đóng read-view REPEATABLE-READ cũ CHỈ tại cửa vào an toàn trước khi có biến đổi nghiệp vụ (TI-F03)."""
    frappe.db.rollback()


def acquire_idempotency_slot(
    idempotency_key: str,
    scope: str,
    server_hash: str,
) -> tuple[str, dict[str, Any] | None]:
    """Khóa và kiểm tra idempotency ở tầng 1, xử lý an toàn 2 request đồng thời khi dòng chưa tồn tại (TI-F01).

    Trả về:
      - ("NEW", None): TX hiện tại sở hữu khóa dòng IN_PROGRESS; phải gọi finalize_idempotency_slot trước COMMIT.
      - ("REPLAY", response_dict): Đã commit cùng key & cùng payload -> trả response cũ, không ghi mới.
      - ("MISMATCH", existing_row): Đã commit cùng key nhưng khác payload -> từ chối 409.
    """
    if not idempotency_key or not str(idempotency_key).strip():
        frappe.throw("Thiếu idempotency_key bắt buộc.", frappe.ValidationError)

    # INSERT IGNORE sẽ chiếm X-lock trên PK mới; request thứ 2 đồng thời phải đợi TX 1 COMMIT hoặc ROLLBACK
    frappe.db.sql(
        """
        INSERT IGNORE INTO `tabGate0 Idempotency Key`
            (idempotency_key, scope, request_hash, status, created_at, updated_at)
        VALUES (%s, %s, %s, 'IN_PROGRESS', NOW(), NOW())
        """,
        (idempotency_key, scope, server_hash),
    )
    rows = frappe.db.sql(
        """
        SELECT idempotency_key, scope, request_hash, status, erp_doc_type, erp_doc_name, response_json
        FROM `tabGate0 Idempotency Key`
        WHERE idempotency_key = %s
        FOR UPDATE
        """,
        (idempotency_key,),
        as_dict=True,
    )
    row = rows[0]
    if row["status"] == "COMMITTED":
        if row["request_hash"] != server_hash:
            return "MISMATCH", row
        parsed = json.loads(row["response_json"]) if row.get("response_json") else {}
        return "REPLAY", parsed
    # Trường hợp hiếm: nếu bản ghi còn IN_PROGRESS của chính TX này
    if row["request_hash"] != server_hash:
        return "MISMATCH", row
    return "NEW", None


def finalize_idempotency_slot(
    idempotency_key: str,
    erp_doc_type: str | None,
    erp_doc_name: str | None,
    response_obj: dict[str, Any],
) -> None:
    """Chốt bản ghi Idempotency trong CÙNG MariaDB TX với chứng từ nghiệp vụ."""
    frappe.db.sql(
        """
        UPDATE `tabGate0 Idempotency Key`
        SET status = 'COMMITTED',
            erp_doc_type = %s,
            erp_doc_name = %s,
            response_json = %s,
            updated_at = NOW()
        WHERE idempotency_key = %s
        """,
        (erp_doc_type, erp_doc_name, json.dumps(response_obj, ensure_ascii=False), idempotency_key),
    )


def lock_order_record(cskh_order_id: str) -> dict[str, Any]:
    """Khóa định danh đơn hàng CSKH (tầng 2) — chống 2 key khác nhau tạo 2 SO active & kiểm soát revision."""
    frappe.db.sql(
        """
        INSERT IGNORE INTO `tabGate0 Order Lock`
            (cskh_order_id, active_sales_order, current_revision, status, delivery_note, updated_at)
        VALUES (%s, NULL, 0, 'INIT', NULL, NOW())
        """,
        (cskh_order_id,),
    )
    rows = frappe.db.sql(
        """
        SELECT cskh_order_id, active_sales_order, current_revision, status, delivery_note
        FROM `tabGate0 Order Lock`
        WHERE cskh_order_id = %s
        FOR UPDATE
        """,
        (cskh_order_id,),
        as_dict=True,
    )
    return rows[0]


def lock_delivery_note_and_items(dn_name: str) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Khóa Delivery Note gốc và toàn bộ dòng DN Item theo thứ tự xác định (tầng 3, TI-F05)."""
    dn_rows = frappe.db.sql(
        """
        SELECT name, docstatus, is_return, customer, company, currency, grand_total
        FROM `tabDelivery Note`
        WHERE name = %s
        FOR UPDATE
        """,
        (dn_name,),
        as_dict=True,
    )
    if not dn_rows:
        frappe.throw(f"Không tìm thấy Delivery Note gốc '{dn_name}'.", frappe.DoesNotExistError)
    item_rows = frappe.db.sql(
        """
        SELECT name, item_code, qty, warehouse, rate, amount, net_amount, against_sales_order, so_detail
        FROM `tabDelivery Note Item`
        WHERE parent = %s
        ORDER BY name ASC
        FOR UPDATE
        """,
        (dn_name,),
        as_dict=True,
    )
    return dn_rows[0], item_rows


def lock_bins_and_holds(bin_pairs: list[tuple[str, str]]) -> tuple[dict[tuple[str, str], dict[str, Any]], dict[tuple[str, str], dict[str, Any]]]:
    """Khóa toàn bộ (item_code, warehouse) theo thứ tự từ điển tăng dần (tầng 4 & 5).

    - Nếu Bin chưa tồn tại: khóa tabItem FOR UPDATE rồi khởi tạo Bin an toàn (chống race khởi tạo Bin).
    - Trả về dữ liệu tươi (fresh state) của Bin và Stock Hold sau khi giữ khóa.
    """
    ordered = sorted({(str(i), str(w)) for i, w in bin_pairs if i and w})
    bins_state: dict[tuple[str, str], dict[str, Any]] = {}
    holds_state: dict[tuple[str, str], dict[str, Any]] = {}

    for item_code, warehouse in ordered:
        rows = frappe.db.sql(
            """
            SELECT name, item_code, warehouse, actual_qty, reserved_qty, reserved_stock
            FROM `tabBin`
            WHERE item_code = %s AND warehouse = %s
            FOR UPDATE
            """,
            (item_code, warehouse),
            as_dict=True,
        )
        if not rows:
            # Chống race khởi tạo Bin chưa tồn tại: khóa tabItem trước khi tạo Bin
            frappe.db.sql("SELECT name FROM `tabItem` WHERE name = %s FOR UPDATE", (item_code,))
            rows = frappe.db.sql(
                """
                SELECT name, item_code, warehouse, actual_qty, reserved_qty, reserved_stock
                FROM `tabBin`
                WHERE item_code = %s AND warehouse = %s
                FOR UPDATE
                """,
                (item_code, warehouse),
                as_dict=True,
            )
            if not rows:
                get_or_make_bin(item_code, warehouse)
                rows = frappe.db.sql(
                    """
                    SELECT name, item_code, warehouse, actual_qty, reserved_qty, reserved_stock
                    FROM `tabBin`
                    WHERE item_code = %s AND warehouse = %s
                    FOR UPDATE
                    """,
                    (item_code, warehouse),
                    as_dict=True,
                )
        b = rows[0]
        # Đọc tươi tổng active SRE trong cùng khóa tabBin (chống snapshot cũ; MariaDB 10.6 dùng LOCK IN SHARE MODE)
        sre_sum = frappe.db.sql(
            """
            SELECT COALESCE(SUM(reserved_qty - delivered_qty), 0) AS active_sre
            FROM `tabStock Reservation Entry`
            WHERE item_code = %s AND warehouse = %s
              AND docstatus = 1
              AND status NOT IN ('Delivered', 'Cancelled')
            LOCK IN SHARE MODE
            """,
            (item_code, warehouse),
            as_dict=True,
        )[0]["active_sre"]
        b["active_sre_qty"] = float(sre_sum or 0)
        bins_state[(item_code, warehouse)] = b

    for item_code, warehouse in ordered:
        h_rows = frappe.db.sql(
            """
            SELECT item_code, warehouse, status, latest_event_id, counted_qty, reserved_at_detection
            FROM `tabGate0 Stock Hold`
            WHERE item_code = %s AND warehouse = %s
            FOR UPDATE
            """,
            (item_code, warehouse),
            as_dict=True,
        )
        if h_rows:
            holds_state[(item_code, warehouse)] = h_rows[0]

    return bins_state, holds_state


def lock_policies(policy_codes: list[str]) -> dict[str, dict[str, Any]]:
    """Khóa danh sách Promotion Policy theo thứ tự từ điển tăng dần (tầng 6, Bất biến #4)."""
    ordered = sorted({str(c) for c in policy_codes if c})
    out: dict[str, dict[str, Any]] = {}
    for code in ordered:
        rows = frappe.db.sql(
            """
            SELECT *
            FROM `tabGate0 Promotion Policy`
            WHERE policy_code = %s
            FOR UPDATE
            """,
            (code,),
            as_dict=True,
        )
        if rows:
            out[code] = rows[0]
    return out


def is_deadlock_or_lock_timeout(exc: Exception) -> bool:
    """Nhận diện lỗi deadlock (1213) hoặc lock wait timeout (1205) của MariaDB/Frappe."""
    if isinstance(exc, (frappe.QueryDeadlockError, frappe.QueryTimeoutError)):
        return True
    msg = str(exc)
    return (
        "(1213," in msg
        or "(1205," in msg
        or "Deadlock found" in msg
        or "Lock wait timeout exceeded" in msg
    )


def run_with_deadlock_retry(
    fn: Callable[[int], dict[str, Any]],
    *,
    max_retries: int = 2,
) -> dict[str, Any]:
    """Chạy giao dịch có rollback đầy đủ trước khi retry nếu gặp deadlock/lock timeout (TI-F03)."""
    attempt = 0
    while True:
        try:
            res = fn(attempt)
            if isinstance(res, dict):
                res.setdefault("deadlock_retries", attempt)
            return res
        except Exception as exc:
            if is_deadlock_or_lock_timeout(exc) and attempt < max_retries:
                frappe.db.rollback()
                attempt += 1
                time.sleep(random.uniform(0.05, 0.15))
                continue
            raise
