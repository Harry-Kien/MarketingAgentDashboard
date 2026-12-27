"""Thư viện khóa tài nguyên dùng chung, idempotency và chống deadlock cho `cskh_commerce`.

Kế thừa trực tiếp từ prototype `gate0_commerce/locks.py` (đã qua Gate 0), đã loại bỏ hoàn toàn
tham số mô phỏng lỗi kiểm thử (`fault_inject`, `simulate_delay_ms`) và chuẩn hóa sang bảng `tabCSKH *`.

Thứ tự khóa bất biến toàn cục (tuyệt đối tuân thủ mọi đường ghi — cả Native REST lẫn Custom RPC —
để tránh deadlock giữa quản trị giá/trạng thái SKU và giao dịch đơn hàng/tồn kho):
  1. `tabCSKH Idempotency Key` (`idempotency_key`)
  2. `tabCSKH Order Lock` (`cskh_order_id`)
  3. `tabDelivery Note` + `tabDelivery Note Item` (theo `name ASC` — chỉ trong luồng nhập hàng hoàn)
  4. `tabItem` (theo `name ASC`) -> `tabBin` (theo `(item_code, warehouse) ASC`) -> `tabItem Price` (theo `name ASC`)
  5. `tabCSKH Stock Hold` (theo `(item_code, warehouse) ASC`, sau `tabBin`)
  6. `tabCSKH Promotion Policy` (theo `policy_code ASC`)

Vì sao khóa `tabItem` trước `tabBin` trên MỌI luồng (thay vì chỉ khi chưa có Bin như prototype):
- Khi thao tác cập nhật giá (`Item Price`) hoặc tắt/mở bán (`Item.disabled`) đi qua ERPNext Native
  REST API, hook của `cskh_commerce` khóa `tabItem -> tabBin` đúng thứ tự với RPC xác nhận/sửa đơn.
- Nhờ đó hai luồng được tuần tự hóa tuyệt đối ở mức InnoDB: không phát sinh race giữa tắt bán /
  đổi giá với xác nhận đơn (`GATE0-08`) và không thể tạo vòng khóa deadlock.
"""
from __future__ import annotations

import hashlib
import json
import random
import time
from collections.abc import Callable
from typing import Any

import frappe
from erpnext.stock.utils import get_or_make_bin

TABLE_BREAK_GLASS_AUDIT = "tabCSKH Break Glass Audit"
TABLE_IDEMPOTENCY = "tabCSKH Idempotency Key"
TABLE_ORDER_LOCK = "tabCSKH Order Lock"
TABLE_STOCK_HOLD = "tabCSKH Stock Hold"
TABLE_PROMO_POLICY = "tabCSKH Promotion Policy"


def canonical_json(obj: Any) -> str:
    """Chuẩn hóa JSON tất định để băm payload yêu cầu idempotency."""
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def compute_request_hash(payload: dict[str, Any]) -> str:
    """Tính SHA-256 phía server trực tiếp từ canonical payload thực tế (TI-F01)."""
    clean = {k: v for k, v in payload.items() if k != "client_request_hash"}
    return hashlib.sha256(canonical_json(clean).encode("utf-8")).hexdigest()


def ensure_break_glass_audit_table() -> None:
    """Khởi tạo bảng nhật ký kiểm toán break-glass (DA-06) dạng append-only (idempotent)."""
    frappe.db.sql(
        f"""
        CREATE TABLE IF NOT EXISTS `{TABLE_BREAK_GLASS_AUDIT}` (
            id BIGINT NOT NULL AUTO_INCREMENT PRIMARY KEY,
            session_id VARCHAR(64) NOT NULL,
            event_type VARCHAR(32) NOT NULL,
            actor VARCHAR(140) NOT NULL,
            reason VARCHAR(500) NOT NULL,
            ticket_ref VARCHAR(140) NOT NULL,
            target_doctype VARCHAR(140) NULL,
            target_name VARCHAR(190) NULL,
            hook_method VARCHAR(64) NULL,
            reconciliation_note VARCHAR(500) NULL,
            expires_at DATETIME NULL,
            created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
            INDEX idx_cskh_bg_session (session_id, event_type),
            INDEX idx_cskh_bg_created (created_at)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
        """
    )
    frappe.db.commit()


def begin_fresh_tx() -> None:
    """Đóng read-view REPEATABLE-READ cũ CHỈ tại cửa vào RPC trước khi ghi (TI-F03)."""
    frappe.db.rollback()


def _table_exists(table_name: str) -> bool:
    rows = frappe.db.sql("SHOW TABLES LIKE %s", (table_name,))
    return bool(rows)


def lock_item_and_bins_shared(item_code: str) -> dict[str, Any]:
    """Khóa dùng chung tầng 4a -> 4b cho thao tác ghi `Item` (kể cả `Item.disabled`).

    Trả về bản ghi tươi (`FOR UPDATE` current read) của `tabItem` và số Bin đã khóa.
    """
    code = str(item_code or "").strip()
    if not code:
        frappe.throw("Thiếu mã sản phẩm (item_code) khi khóa tài nguyên.", frappe.ValidationError)

    item_rows = frappe.db.sql(
        """
        SELECT name, modified, disabled, is_sales_item, is_stock_item
        FROM `tabItem`
        WHERE name = %s
        FOR UPDATE
        """,
        (code,),
        as_dict=True,
    )
    bin_rows = frappe.db.sql(
        """
        SELECT name, item_code, warehouse, actual_qty, reserved_qty, reserved_stock
        FROM `tabBin`
        WHERE item_code = %s
        ORDER BY warehouse ASC
        FOR UPDATE
        """,
        (code,),
        as_dict=True,
    )
    return {
        "item": item_rows[0] if item_rows else None,
        "bins": bin_rows,
    }


def lock_item_price_shared(
    item_code: str,
    price_list: str,
    *,
    price_name: str | None = None,
) -> dict[str, Any]:
    """Khóa dùng chung tầng 4a -> 4b -> 4c cho thao tác tạo/sửa/xóa `Item Price`.

    Thứ tự cố định: `tabItem` -> `tabBin` (warehouse ASC) -> `tabItem Price` (name ASC).
    """
    base = lock_item_and_bins_shared(item_code)
    price_rows = frappe.db.sql(
        """
        SELECT name, modified, item_code, price_list, uom, batch_no,
               selling, buying, currency, price_list_rate, valid_from, valid_upto
        FROM `tabItem Price`
        WHERE item_code = %s AND price_list = %s
        ORDER BY name ASC
        FOR UPDATE
        """,
        (str(item_code), str(price_list or "")),
        as_dict=True,
    )
    target_row = None
    if price_name:
        for row in price_rows:
            if row["name"] == price_name:
                target_row = row
                break
        if target_row is None:
            direct = frappe.db.sql(
                """
                SELECT name, modified, item_code, price_list, uom, batch_no,
                       selling, buying, currency, price_list_rate, valid_from, valid_upto
                FROM `tabItem Price`
                WHERE name = %s
                FOR UPDATE
                """,
                (price_name,),
                as_dict=True,
            )
            if direct:
                target_row = direct[0]
    return {
        "item": base["item"],
        "bins": base["bins"],
        "price_rows": price_rows,
        "target_row": target_row,
    }


def lock_bins_and_holds(
    bin_pairs: list[tuple[str, str]],
) -> tuple[dict[tuple[str, str], dict[str, Any]], dict[tuple[str, str], dict[str, Any]]]:
    """Khóa toàn bộ `tabItem` (ASC) -> `tabBin` (`(item_code, warehouse)` ASC) -> `tabCSKH Stock Hold`.

    Luôn khóa `tabItem` trước `tabBin` để đồng bộ tuyệt đối với khóa của Native REST `Item`/`Item Price`,
    chống deadlock và chống race khởi tạo Bin chưa tồn tại.
    """
    ordered = sorted({(str(i), str(w)) for i, w in bin_pairs if i and w})
    ordered_items = sorted({i for i, _ in ordered})

    # Tầng 4a: luôn khóa tabItem theo thứ tự từ điển tăng dần trước khi chạm tabBin
    for item_code in ordered_items:
        frappe.db.sql("SELECT name, disabled FROM `tabItem` WHERE name = %s FOR UPDATE", (item_code,))

    bins_state: dict[tuple[str, str], dict[str, Any]] = {}
    holds_state: dict[tuple[str, str], dict[str, Any]] = {}

    # Tầng 4b: khóa tabBin theo (item_code, warehouse) tăng dần
    for item_code, warehouse in ordered:
        rows = frappe.db.sql(
            """
            SELECT name, item_code, warehouse, actual_qty, reserved_qty, reserved_stock, valuation_rate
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
                SELECT name, item_code, warehouse, actual_qty, reserved_qty, reserved_stock, valuation_rate
                FROM `tabBin`
                WHERE item_code = %s AND warehouse = %s
                FOR UPDATE
                """,
                (item_code, warehouse),
                as_dict=True,
            )
        bin_row = rows[0]
        # Đọc tươi tổng SRE đang giữ hàng dưới khóa dùng chung (chống snapshot cũ REPEATABLE-READ)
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
        bin_row["active_sre_qty"] = float(sre_sum or 0)
        bins_state[(item_code, warehouse)] = bin_row

    # Tầng 5: đọc khóa CSKH Stock Hold (bảng được khởi tạo ở WP-PE-02)
    if ordered and _table_exists(TABLE_STOCK_HOLD):
        for item_code, warehouse in ordered:
            h_rows = frappe.db.sql(
                f"""
                SELECT item_code, warehouse, status, latest_event_name, counted_qty,
                       reserved_at_detection, released_by, released_at, release_note, updated_at
                FROM `{TABLE_STOCK_HOLD}`
                WHERE item_code = %s AND warehouse = %s
                FOR UPDATE
                """,
                (item_code, warehouse),
                as_dict=True,
            )
            if h_rows:
                holds_state[(item_code, warehouse)] = h_rows[0]

    return bins_state, holds_state


def resolve_company(explicit_company: str | None = None) -> str:
    """Xác định Company hợp lệ từ tham số hoặc cấu hình site (không hardcode tên công ty thử nghiệm)."""
    cand = str(explicit_company or "").strip()
    if cand:
        if not frappe.db.exists("Company", cand):
            frappe.throw(f"COMPANY_NOT_FOUND: Không tồn tại Company '{cand}'.", frappe.DoesNotExistError)
        return cand

    for cfg_cand in (
        frappe.conf.get("cskh_commerce_company"),
        frappe.defaults.get_global_default("company"),
    ):
        val = str(cfg_cand or "").strip()
        if val and frappe.db.exists("Company", val):
            return val

    companies = frappe.get_all("Company", pluck="name", limit=2)
    if len(companies) == 1:
        return str(companies[0])
    frappe.throw(
        "COMPANY_REQUIRED: Không xác định được Company mặc định; vui lòng truyền tham số 'company'.",
        frappe.ValidationError,
    )
    return ""


def resolve_configured_warehouses(company: str | None = None) -> dict[str, str]:
    """Đọc ánh xạ kho `WH_MAIN` / `WH_DAMAGED` từ `site_config.json` hoặc tra cứu theo Company."""
    raw = frappe.conf.get("cskh_commerce_warehouses")
    out: dict[str, str] = {}
    if isinstance(raw, dict):
        for k, v in raw.items():
            if k and v:
                out[str(k)] = str(v)
    if "WH_MAIN" in out and "WH_DAMAGED" in out:
        return out

    comp = resolve_company(company)
    for wh_code in ("WH_MAIN", "WH_DAMAGED"):
        if wh_code not in out:
            found = frappe.db.get_value(
                "Warehouse",
                {"warehouse_name": wh_code, "company": comp, "is_group": 0},
                "name",
            )
            if found:
                out[wh_code] = str(found)
    return out


def verify_full_sre(so_name: str, expected_items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Xác minh cứng 100% SRE đã được tạo cho mọi dòng hàng kho của Sales Order (INV-04, cấm giữ 1 phần)."""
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
        k = (str(r["item_code"]), str(r["warehouse"]))
        by_pair[k] = by_pair.get(k, 0.0) + float(r["reserved_qty"] or 0)

    req_by_pair: dict[tuple[str, str], float] = {}
    for it in expected_items:
        k = (str(it["item_code"]), str(it["warehouse"]))
        req_by_pair[k] = req_by_pair.get(k, 0.0) + float(it["qty"])

    for pair, needed in req_by_pair.items():
        got = by_pair.get(pair, 0.0)
        if got + 1e-6 < needed:
            frappe.throw(
                f"SRE_INCOMPLETE: SKU '{pair[0]}' kho '{pair[1]}' chỉ giữ được {got}/{needed}.",
                frappe.ValidationError,
            )
    return sre_rows


def sync_locked_bins_reserved_stock(bin_pairs: list[tuple[str, str]] | set[tuple[str, str]]) -> None:
    """Đồng bộ cả `Bin.actual_qty` lẫn `Bin.reserved_stock` bằng current read (`LOCK IN SHARE MODE`) dưới khóa `tabBin FOR UPDATE`.

    Vì sao bắt buộc đồng bộ CẢ HAI chỉ số (0 sửa core ERPNext):
    - Trong ERPNext 15.120.0, các hàm `Bin.update_reserved_qty()` / `Bin.update_reserved_stock()` / `update_bin_qty()`
      nạp `frappe.get_doc("Bin", name)` bằng câu `SELECT` thường (MVCC snapshot read tại thời điểm mở TX) rồi gọi
      `bin_doc.db_update()` ghi đè toàn bộ các cột của `tabBin`.
    - Dưới MariaDB `REPEATABLE-READ`, nếu một giao dịch xác nhận đơn chạy song song ngay sau một giao dịch kiểm kê/nhập kho
      (hoặc ngược lại), `bin_doc.db_update()` có thể ghi đè ngược `actual_qty` hoặc `reserved_stock` về giá trị snapshot cũ
      dù giao dịch đã xếp hàng chờ `tabBin FOR UPDATE` (`POC-RT02` mở rộng cho đua Đơn x Kho).
    - Đọc tươi `qty_after_transaction` mới nhất từ `tabStock Ledger Entry` (`LOCK IN SHARE MODE`) và tổng `SRE` hiệu lực
      từ `tabStock Reservation Entry` (`LOCK IN SHARE MODE`) ngay trước `commit()` khi đang giữ `tabBin FOR UPDATE`
      bảo đảm bất biến `Bin.actual_qty == SLE cuối` và `Bin.reserved_stock == active_sre` khớp tuyệt đối 100%.
    """
    for item_code, warehouse in sorted({(str(i), str(w)) for i, w in bin_pairs if i and w}):
        true_sre = float(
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
        sle_rows = frappe.db.sql(
            """
            SELECT qty_after_transaction
            FROM `tabStock Ledger Entry`
            WHERE item_code = %s AND warehouse = %s AND is_cancelled = 0
            ORDER BY posting_datetime DESC, creation DESC
            LIMIT 1
            LOCK IN SHARE MODE
            """,
            (item_code, warehouse),
            as_dict=True,
        )
        true_actual = float(sle_rows[0]["qty_after_transaction"] or 0.0) if sle_rows else 0.0
        frappe.db.sql(
            """
            UPDATE `tabBin`
            SET actual_qty = %s,
                reserved_stock = %s,
                projected_qty = (
                    %s
                    - COALESCE(reserved_qty, 0)
                    - COALESCE(reserved_qty_for_production, 0)
                    - COALESCE(reserved_qty_for_sub_contract, 0)
                    - COALESCE(reserved_qty_for_production_plan, 0)
                    + COALESCE(ordered_qty, 0)
                    + COALESCE(indented_qty, 0)
                    + COALESCE(planned_qty, 0)
                ),
                modified = NOW()
            WHERE item_code = %s AND warehouse = %s
            """,
            (true_actual, true_sre, true_actual, item_code, warehouse),
        )
        bin_names = frappe.db.sql(
            "SELECT name FROM `tabBin` WHERE item_code = %s AND warehouse = %s FOR UPDATE",
            (item_code, warehouse),
            as_dict=True,
        )
        if bin_names:
            frappe.clear_document_cache("Bin", str(bin_names[0]["name"]))


def acquire_idempotency_slot(
    idempotency_key: str,
    scope: str,
    server_hash: str,
) -> tuple[str, dict[str, Any] | None]:
    """Khóa và kiểm tra idempotency ở tầng 1 (sẵn sàng cho WP-PE-02/03/04)."""
    if not idempotency_key or not str(idempotency_key).strip():
        frappe.throw("Thiếu idempotency_key bắt buộc.", frappe.ValidationError)

    frappe.db.sql(
        f"""
        INSERT IGNORE INTO `{TABLE_IDEMPOTENCY}`
            (idempotency_key, scope, request_hash, status, created_at, updated_at)
        VALUES (%s, %s, %s, 'IN_PROGRESS', NOW(), NOW())
        """,
        (idempotency_key, scope, server_hash),
    )
    rows = frappe.db.sql(
        f"""
        SELECT idempotency_key, scope, request_hash, status, erp_doc_type, erp_doc_name, response_json
        FROM `{TABLE_IDEMPOTENCY}`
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
        f"""
        UPDATE `{TABLE_IDEMPOTENCY}`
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
    """Khóa định danh đơn hàng CSKH (tầng 2 — sẵn sàng cho WP-PE-02/03)."""
    frappe.db.sql(
        f"""
        INSERT IGNORE INTO `{TABLE_ORDER_LOCK}`
            (cskh_order_id, active_sales_order, current_revision, status, delivery_note, updated_at)
        VALUES (%s, NULL, 0, 'INIT', NULL, NOW())
        """,
        (cskh_order_id,),
    )
    rows = frappe.db.sql(
        f"""
        SELECT cskh_order_id, active_sales_order, current_revision, status, delivery_note
        FROM `{TABLE_ORDER_LOCK}`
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


def lock_policies(policy_codes: list[str]) -> dict[str, dict[str, Any]]:
    """Khóa danh sách CSKH Promotion Policy theo thứ tự từ điển tăng dần (tầng 6)."""
    ordered = sorted({str(c) for c in policy_codes if c})
    out: dict[str, dict[str, Any]] = {}
    for code in ordered:
        rows = frappe.db.sql(
            f"""
            SELECT *
            FROM `{TABLE_PROMO_POLICY}`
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
