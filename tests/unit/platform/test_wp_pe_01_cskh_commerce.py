"""Bộ kiểm thử tích hợp thực tế cho WP-PE-01 (`cskh_commerce` trên `erpnext-kiemthu`).

Phạm vi kiểm chứng (tuyệt đối đi qua chốt cô lập 5 lớp `assert_poc_isolation`, 0 chạm `nexterp:8080`):
1. Tính toàn vẹn sau cài đặt idempotent, bảo toàn core ERPNext & bảng dữ liệu Gate 0 cũ.
2. Phân quyền tối thiểu `CSKH Commerce API` (đọc & ghi master data hợp lệ + 2 thin RPC, chặn dữ liệu sai).
3. Chặn `Administrator` mặc định & các tài khoản không có API Role khỏi mọi RPC và đường ghi trực tiếp.
4. Chặn toàn diện đường ghi trái phép `OPS-01`/`PG0-01` (REST 5 DocType giao dịch + 2 DocType KM,
   Desk savedocs, Data Import, Desk Bulk Edit, client.bulk_update, Bulk Delete, Rename, 8 core whitelisted).
5. Khóa dùng chung thực tế trên InnoDB (`tabItem -> tabBin -> tabItem Price FOR UPDATE`) tuần tự hóa
   Native REST `Item.disabled` & `Item Price` với giao dịch thương mại + chống duplicate insert & lost update.
6. Quy trình break-glass `DA-06` (chỉ Administrator, bắt buộc lý do/ticket/TTL<=30p, audit append-only, tự khóa lại).
"""
from __future__ import annotations

import json
import os
import stat
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import pytest

from tests.conftest import bo_qua_neu_khong_co_erpnext_kiemthu

ROOT = Path(__file__).resolve().parents[3]
POC_DIR = ROOT / "docs" / "requirements-audit" / "erpnext-poc"
sys.path.insert(0, str(POC_DIR))
sys.path.insert(0, str(POC_DIR / "tests_poc"))

from poc_client import COMPANY, PL_RETAIL, ErpPocClient, container_python  # noqa: E402
from poc_safety import (  # noqa: E402
    EXPECTED_BACKEND_CONTAINER,
    EXPECTED_SITE,
    EXPECTED_URL,
    PocIsolationBlocked,
    assert_poc_isolation,
)

SCRATCH_DIR = Path(
    os.environ.get(
        "CSKH_COMMERCE_TOKEN_DIR",
        str(Path.home() / ".config" / "cskh_commerce"),
    )
)
CSKH_TOKEN_FILE = Path(
    os.environ.get("CSKH_COMMERCE_TOKEN_FILE", str(SCRATCH_DIR / "cskh_commerce_tokens.json"))
)
POC_TOKEN_FILE = Path(
    os.environ.get("CSKH_POC_TOKEN_FILE", str(SCRATCH_DIR / "poc_tokens.json"))
)

API_EMAIL = "cskh-api@poc.kiemthu.local"
STAFF_EMAIL = "cskh-staff@poc.kiemthu.local"
RUN_TAG = f"WPPE01-{int(time.time()) % 100000}"


def _require_live_kiemthu() -> None:
    bo_qua_neu_khong_co_erpnext_kiemthu()
    try:
        assert_poc_isolation(
            url=EXPECTED_URL,
            site=EXPECTED_SITE,
            docker_project="erpnext-kiemthu",
            require_site_ready=True,
            expected_company=COMPANY,
        )
    except PocIsolationBlocked as exc:
        pytest.fail(f"Chốt cô lập erpnext-kiemthu không đạt: {exc}")


@pytest.fixture(scope="module")
def clients() -> dict[str, ErpPocClient]:
    """Khởi tạo 4 client với 4 cấp quyền khác nhau từ tệp token 0600 ngoài repo."""
    _require_live_kiemthu()
    assert CSKH_TOKEN_FILE.is_file(), f"Thiếu tệp token cskh_commerce: {CSKH_TOKEN_FILE}"
    assert POC_TOKEN_FILE.is_file(), f"Thiếu tệp token PoC (admin/bot): {POC_TOKEN_FILE}"

    cskh_tokens = json.loads(CSKH_TOKEN_FILE.read_text(encoding="utf-8"))
    poc_tokens = json.loads(POC_TOKEN_FILE.read_text(encoding="utf-8"))

    # Xác định khóa admin & bot trong poc_tokens.json
    admin_key = "Administrator" if "Administrator" in poc_tokens else next(
        k for k in poc_tokens if "admin" in k.lower()
    )
    bot_key = "poc-api-bot@kiemthu.local"

    return {
        "api": ErpPocClient(cskh_tokens[API_EMAIL]["api_key"], cskh_tokens[API_EMAIL]["api_secret"]),
        "staff": ErpPocClient(cskh_tokens[STAFF_EMAIL]["api_key"], cskh_tokens[STAFF_EMAIL]["api_secret"]),
        "admin": ErpPocClient(poc_tokens[admin_key]["api_key"], poc_tokens[admin_key]["api_secret"]),
        "bot": ErpPocClient(poc_tokens[bot_key]["api_key"], poc_tokens[bot_key]["api_secret"]),
        "guest": ErpPocClient("invalid_key", "invalid_secret"),
    }


@pytest.fixture(scope="module")
def sample_existing_so() -> str:
    """Lấy 1 Sales Order đã submit có sẵn trên site kiểm thử (chỉ đọc, không tạo mới)."""
    res = container_python(
        """
import json, os, frappe
os.chdir("/home/frappe/frappe-bench/sites")
frappe.init(site="poc.kiemthu.local"); frappe.connect()
try:
    rows = frappe.get_all("Sales Order", filters={"docstatus": 1}, fields=["name"], limit=1, order_by="creation desc")
    print(json.dumps({"so": rows[0]["name"] if rows else None}))
finally:
    frappe.destroy()
"""
    )
    assert res and res.get("so"), "Site kiểm thử cần có tối thiểu 1 Sales Order đã submit để thử chặn sửa/hủy."
    return str(res["so"])


def _is_blocked(status: int, body: Any) -> bool:
    if status in (401, 403, 404, 405, 409, 417, 422):
        return not (isinstance(body, dict) and body.get("ok") is True)
    return False


def test_01_install_integrity_and_preserved_data() -> None:
    """Xác minh app cskh_commerce cài sạch, 0 trùng quyền, 0 sửa core, bảo toàn dữ liệu Gate 0 và tệp token 0600."""
    _require_live_kiemthu()

    # Kiểm tra quyền tệp token 0600 & nằm ngoài repo
    mode = stat.S_IMODE(CSKH_TOKEN_FILE.stat().st_mode)
    assert mode == 0o600, f"Tệp token phải có quyền 0600, hiện là {oct(mode)}"
    with pytest.raises(ValueError):
        CSKH_TOKEN_FILE.resolve().relative_to(ROOT.resolve())

    info = container_python(
        """
import json, os, frappe
os.chdir("/home/frappe/frappe-bench/sites")
apps_txt = [l.strip() for l in open("apps.txt").read().splitlines() if l.strip()]
site_cfg = json.load(open("poc.kiemthu.local/site_config.json"))
frappe.init(site="poc.kiemthu.local"); frappe.connect()
try:
    dups = frappe.db.sql(
        '''
        SELECT parent, role, permlevel, COUNT(*) AS cnt
        FROM `tabCustom DocPerm`
        WHERE role IN ('CSKH Commerce API', 'CSKH Staff Desk')
        GROUP BY parent, role, permlevel
        HAVING COUNT(*) > 1
        ''',
        as_dict=True,
    )
    gate0_tables = [t[0] for t in frappe.db.sql("SHOW TABLES LIKE 'tabGate0%'")]
    bg_table = [t[0] for t in frappe.db.sql("SHOW TABLES LIKE 'tabCSKH Break Glass Audit'")]
    print(json.dumps({
        "apps_txt": apps_txt,
        "installed_apps": list(frappe.get_installed_apps()),
        "api_users": site_cfg.get("cskh_commerce_api_users"),
        "duplicate_perms": dups,
        "gate0_tables_count": len(gate0_tables),
        "bg_table_exists": bool(bg_table),
    }))
finally:
    frappe.destroy()
"""
    )

    assert "cskh_commerce" in info["installed_apps"]
    assert "gate0_commerce" not in info["installed_apps"]
    assert info["apps_txt"].count("cskh_commerce") == 1
    assert API_EMAIL in (info["api_users"] or [])
    assert "Administrator" not in (info["api_users"] or [])
    assert info["duplicate_perms"] == []
    assert info["gate0_tables_count"] == 6, "Phải bảo toàn toàn bộ 6 bảng dữ liệu Gate 0 cũ."
    assert info["bg_table_exists"] is True


def test_02_api_role_allowed_operations_and_validations(clients: dict[str, ErpPocClient]) -> None:
    """API Role làm được đúng phần B1-Lean được cấp (đọc + Native REST Item/Item Price + 2 thin RPC) và bị chặn giá/tồn sai."""
    api = clients["api"]

    # 1. health_check
    st, body, _ = api.call_method("cskh_commerce.api.health_check", use_get=True)
    assert st == 200 and body["message"]["ok"] is True
    assert body["message"]["caller"] == API_EMAIL

    # 2. Đọc danh sách các DocType thương mại & kho
    for dt in ("Item", "Item Price", "Bin", "Warehouse", "Sales Order", "Delivery Note", "Stock Entry", "Customer"):
        st_r, _, _ = api.list_docs(dt, limit=2)
        assert st_r == 200, f"API Role phải đọc được {dt}, nhận HTTP {st_r}"

    # 3. Tạo mới Item qua Native REST (opening_stock=0)
    sku = f"{RUN_TAG}-SKU-MAIN"
    st_cr, item_doc, _ = api.create_doc(
        "Item",
        {
            "item_code": sku,
            "item_name": f"Serum Test {RUN_TAG}",
            "item_group": "All Item Groups",
            "stock_uom": "Nos",
            "is_stock_item": 1,
            "is_sales_item": 1,
        },
    )
    assert st_cr in (200, 201), f"API Role tạo Item thất bại: {st_cr} {item_doc}"

    # 4. Chặn bơm opening_stock > 0 qua Native REST Item
    st_open, open_body, _ = api.create_doc(
        "Item",
        {
            "item_code": f"{RUN_TAG}-SKU-OPEN",
            "item_name": "Bad Opening Stock",
            "item_group": "All Item Groups",
            "stock_uom": "Nos",
            "is_stock_item": 1,
            "opening_stock": 5,
            "valuation_rate": 50000,
        },
    )
    assert _is_blocked(st_open, open_body), f"opening_stock > 0 phải bị chặn: {st_open} {open_body}"

    # 5. Cập nhật Item + tắt/mở bán qua Native REST & thin RPC
    st_upd, upd_doc, _ = api.update_doc("Item", sku, {"disabled": 1})
    assert st_upd == 200 and int(upd_doc["disabled"]) == 1

    st_rpc_st, rpc_st_body, _ = api.call_method(
        "cskh_commerce.api.set_item_status_atomic",
        {"item_code": sku, "disabled": 0},
    )
    assert st_rpc_st == 200 and rpc_st_body["message"]["disabled"] == 0

    # 6. Chặn giá âm và giá VND lẻ thập phân
    st_neg, neg_body, _ = api.create_doc(
        "Item Price",
        {"item_code": sku, "price_list": PL_RETAIL, "currency": "VND", "selling": 1, "price_list_rate": -1000},
    )
    assert _is_blocked(st_neg, neg_body)

    st_frac, frac_body, _ = api.create_doc(
        "Item Price",
        {"item_code": sku, "price_list": PL_RETAIL, "currency": "VND", "selling": 1, "price_list_rate": 150000.5},
    )
    assert _is_blocked(st_frac, frac_body)

    # 7. Tạo & cập nhật giá nguyên VND qua Native REST và upsert qua set_item_price_atomic
    st_p1, p1_doc, _ = api.create_doc(
        "Item Price",
        {"item_code": sku, "price_list": PL_RETAIL, "currency": "VND", "selling": 1, "price_list_rate": 185000},
    )
    assert st_p1 in (200, 201), f"Tạo Item Price thất bại: {st_p1} {p1_doc}"
    price_name = p1_doc["name"]

    st_p2, p2_doc, _ = api.update_doc("Item Price", price_name, {"price_list_rate": 195000})
    assert st_p2 == 200 and int(float(p2_doc["price_list_rate"])) == 195000

    st_p3, p3_body, _ = api.call_method(
        "cskh_commerce.api.set_item_price_atomic",
        {"item_code": sku, "price_list": PL_RETAIL, "price_list_rate": 210000, "currency": "VND"},
    )
    assert st_p3 == 200 and p3_body["message"]["action"] == "updated"
    assert int(float(p3_body["message"]["price_list_rate"])) == 210000

    # 8. Chặn DELETE trên Item và Item Price qua API thường
    st_del_p, del_p_body, _ = api.delete(f"/api/resource/Item Price/{price_name}")
    assert _is_blocked(st_del_p, del_p_body), f"DELETE Item Price phải bị chặn: {st_del_p}"
    st_del_i, del_i_body, _ = api.delete(f"/api/resource/Item/{sku}")
    assert _is_blocked(st_del_i, del_i_body), f"DELETE Item phải bị chặn: {st_del_i}"


def test_03_non_api_and_administrator_blocked_from_rpc(clients: dict[str, ErpPocClient]) -> None:
    """Administrator, Staff Desk, poc-api-bot và Guest đều không được gọi RPC tích hợp mặc định."""
    for actor in ("admin", "staff", "bot", "guest"):
        cli = clients[actor]
        st, body, _ = cli.call_method("cskh_commerce.api.health_check", use_get=True)
        assert _is_blocked(st, body), f"{actor} phải bị chặn khỏi health_check: {st} {body}"

        st2, body2, _ = cli.call_method(
            "cskh_commerce.api.set_item_status_atomic",
            {"item_code": f"{RUN_TAG}-SKU-MAIN", "disabled": 1},
        )
        assert _is_blocked(st2, body2), f"{actor} phải bị chặn khỏi set_item_status_atomic: {st2} {body2}"


def test_04_ops01_block_direct_writes_desk_import_bulk_whitelisted(
    clients: dict[str, ErpPocClient],
    sample_existing_so: str,
) -> None:
    """Chặn 100% đường ghi trực tiếp ngoài RPC trên 4 cấp tài khoản (kể cả Data Import, Bulk Edit, Delete, Rename)."""
    sku = f"{RUN_TAG}-SKU-MAIN"
    api = clients["api"]
    _, price_rows, _ = api.list_docs(
        "Item Price",
        filters=[["item_code", "=", sku], ["price_list", "=", PL_RETAIL]],
        fields=["name"],
    )
    assert price_rows, "Thiếu Item Price của SKU kiểm thử"
    price_name = price_rows[0]["name"]

    # Lấy snapshot SO nền trước khi thử tấn công
    so_before = container_python(
        f"""
import json, os, frappe
os.chdir("/home/frappe/frappe-bench/sites")
frappe.init(site="poc.kiemthu.local"); frappe.connect()
try:
    r = frappe.db.get_value("Sales Order", {sample_existing_so!r}, ["docstatus", "status", "grand_total", "customer"], as_dict=True)
    print(json.dumps(r))
finally:
    frappe.destroy()
"""
    )
    cust = so_before["customer"]

    failures: list[str] = []
    tested_vectors = 0

    def _assert_blocked(label: str, actor: str, status: int, body: Any) -> None:
        nonlocal tested_vectors
        tested_vectors += 1
        if not _is_blocked(status, body):
            failures.append(f"{actor} | {label} -> HTTP {status} | {str(body)[:180]}")

    for actor in ("staff", "api", "bot", "admin"):
        cli = clients[actor]

        # 1..5: 5 DocType giao dịch thương mại & tồn kho
        st, b, _ = cli.create_doc("Sales Order", {
            "company": COMPANY, "customer": cust, "currency": "VND",
            "selling_price_list": PL_RETAIL, "transaction_date": "2026-12-06", "delivery_date": "2026-12-08",
            "items": [{"item_code": sku, "qty": 1, "rate": 210000}],
        })
        _assert_blocked("POST Sales Order", actor, st, b)

        st, b, _ = cli.create_doc("Stock Entry", {
            "stock_entry_type": "Material Issue", "company": COMPANY,
            "items": [{"item_code": sku, "qty": 1}],
        })
        _assert_blocked("POST Stock Entry", actor, st, b)

        st, b, _ = cli.create_doc("Stock Reservation Entry", {
            "company": COMPANY, "voucher_type": "Sales Order", "voucher_no": sample_existing_so,
            "item_code": sku, "voucher_qty": 1, "reserved_qty": 1,
        })
        _assert_blocked("POST Stock Reservation Entry", actor, st, b)

        st, b, _ = cli.create_doc("Delivery Note", {
            "company": COMPANY, "customer": cust, "currency": "VND",
            "items": [{"item_code": sku, "qty": 1, "rate": 210000}],
        })
        _assert_blocked("POST Delivery Note", actor, st, b)

        st, b, _ = cli.create_doc("Stock Reconciliation", {
            "company": COMPANY, "purpose": "Stock Reconciliation",
            "items": [{"item_code": sku, "qty": 5, "valuation_rate": 50000}],
        })
        _assert_blocked("POST Stock Reconciliation", actor, st, b)

        # 6..7: 2 DocType khuyến mãi gốc ERPNext (Pricing Rule, Coupon Code)
        st, b, _ = cli.create_doc("Pricing Rule", {
            "title": f"Bypass {RUN_TAG}", "apply_on": "Item Code", "selling": 1,
            "rate_or_discount": "Discount Percentage", "discount_percentage": 50,
            "company": COMPANY, "items": [{"item_code": sku}],
        })
        _assert_blocked("POST Pricing Rule", actor, st, b)

        st, b, _ = cli.create_doc("Coupon Code", {
            "coupon_name": f"Bypass {RUN_TAG}", "coupon_code": f"BYP{RUN_TAG}", "coupon_type": "Promotional",
        })
        _assert_blocked("POST Coupon Code", actor, st, b)

        # 8..11: Update after submit / set_value / cancel / savedocs / insert_many
        st, b, _ = cli.update_doc("Sales Order", sample_existing_so, {"po_no": "HACKED"})
        _assert_blocked("PUT Sales Order update_after_submit", actor, st, b)

        st, b, _ = cli.call_method("frappe.client.set_value", {
            "doctype": "Sales Order", "name": sample_existing_so, "fieldname": "po_no", "value": "HACKED2",
        })
        _assert_blocked("frappe.client.set_value Sales Order", actor, st, b)

        st, b, _ = cli.cancel_doc("Sales Order", sample_existing_so)
        _assert_blocked("frappe.client.cancel Sales Order", actor, st, b)

        st, b, _ = cli.call_method("frappe.desk.form.save.savedocs", {
            "doc": json.dumps({"doctype": "Stock Entry", "stock_entry_type": "Material Issue", "company": COMPANY, "items": [{"item_code": sku, "qty": 1}]}),
            "action": "Submit",
        })
        _assert_blocked("Desk savedocs Submit Stock Entry", actor, st, b)

        # 12..17: Data Import, Bulk Edit, client.bulk_update, Bulk Delete, Rename
        st, b, _ = cli.create_doc("Data Import", {
            "reference_doctype": "Item Price", "import_type": "Insert New Records",
        })
        _assert_blocked("POST Data Import (Item Price)", actor, st, b)

        st, b, _ = cli.create_doc("Bulk Update", {
            "document_type": "Item", "field": "disabled", "update_value": "1",
        })
        _assert_blocked("POST Bulk Update (Item)", actor, st, b)

        st, b, _ = cli.call_method("frappe.desk.doctype.bulk_update.bulk_update.submit_cancel_or_update_docs", {
            "doctype": "Item", "docnames": json.dumps([sku]), "action": "update", "data": json.dumps({"disabled": 1}),
        })
        _assert_blocked("Desk bulk_update.submit_cancel_or_update_docs (Item)", actor, st, b)

        st, b, _ = cli.call_method("frappe.client.bulk_update", {
            "docs": json.dumps([{"doctype": "Item Price", "docname": price_name, "price_list_rate": 1000}]),
        })
        _assert_blocked("frappe.client.bulk_update (Item Price)", actor, st, b)

        st, b, _ = cli.call_method("frappe.desk.reportview.delete_items", {
            "doctype": "Item Price", "items": json.dumps([price_name]),
        })
        _assert_blocked("Desk reportview.delete_items (Item Price)", actor, st, b)

        st, b, _ = cli.call_method("frappe.client.rename_doc", {
            "doctype": "Item", "old_name": sku, "new_name": f"{sku}-RENAMED",
        })
        _assert_blocked("frappe.client.rename_doc (Item)", actor, st, b)

        # 18..25: 8 core ERPNext whitelisted write methods
        for method_path, payload in [
            ("erpnext.controllers.accounts_controller.update_child_qty_rate", {"parent_doctype": "Sales Order", "trans_items": json.dumps([{"item_code": sku, "qty": 2, "rate": 210000}]), "parent_doctype_name": sample_existing_so}),
            ("erpnext.selling.doctype.sales_order.sales_order.create_stock_reservation_entries", {"sales_order": sample_existing_so}),
            ("erpnext.selling.doctype.sales_order.sales_order.cancel_stock_reservation_entries", {"sales_order": sample_existing_so}),
            ("erpnext.selling.doctype.sales_order.sales_order.close_or_unclose_sales_orders", {"names": json.dumps([sample_existing_so]), "status": "Closed"}),
            ("erpnext.selling.doctype.sales_order.sales_order.update_status", {"status": "Closed", "name": sample_existing_so}),
            ("erpnext.selling.doctype.sales_order.sales_order.make_delivery_note", {"source_name": sample_existing_so}),
            ("erpnext.stock.doctype.delivery_note.delivery_note.make_sales_return", {"source_name": "DN-NONEXISTENT"}),
            ("erpnext.stock.doctype.delivery_note.delivery_note.update_delivery_note_status", {"docname": "DN-NONEXISTENT", "status": "Closed"}),
        ]:
            st, b, _ = cli.call_method(method_path, payload)
            _assert_blocked(f"whitelisted {method_path.split('.')[-1]}", actor, st, b)

    # Các tài khoản không phải API Role (staff, bot, admin chưa mở break-glass) bị chặn ghi trực tiếp Item & Item Price
    for actor in ("staff", "bot", "admin"):
        cli = clients[actor]
        st, b, _ = cli.update_doc("Item", sku, {"disabled": 1})
        _assert_blocked("PUT Item (non-API)", actor, st, b)
        st, b, _ = cli.update_doc("Item Price", price_name, {"price_list_rate": 5000})
        _assert_blocked("PUT Item Price (non-API)", actor, st, b)

    assert not failures, f"Có {len(failures)}/{tested_vectors} vector KHÔNG bị chặn:\n" + "\n".join(failures)

    # Xác minh SO nền không bị biến đổi
    so_after = container_python(
        f"""
import json, os, frappe
os.chdir("/home/frappe/frappe-bench/sites")
frappe.init(site="poc.kiemthu.local"); frappe.connect()
try:
    r = frappe.db.get_value("Sales Order", {sample_existing_so!r}, ["docstatus", "status", "grand_total", "customer"], as_dict=True)
    print(json.dumps(r))
finally:
    frappe.destroy()
"""
    )
    assert so_after == so_before, f"SO nền bị thay đổi: {so_before} -> {so_after}"


def test_05_shared_lock_serialization_and_concurrency_on_native_rest(clients: dict[str, ErpPocClient]) -> None:
    """Chứng minh khóa InnoDB dùng chung tuần tự hóa Native REST Item.disabled & Item Price với giao dịch giữ tabItem FOR UPDATE."""
    api = clients["api"]
    sku = f"{RUN_TAG}-SKU-MAIN"
    _, price_rows, _ = api.list_docs(
        "Item Price",
        filters=[["item_code", "=", sku], ["price_list", "=", PL_RETAIL]],
        fields=["name"],
    )
    price_name = price_rows[0]["name"]

    def _run_lock_contention_proof(rest_fn: Any) -> tuple[float, float, float, int]:
        """Giữ khóa tabItem FOR UPDATE trong 1.2s rồi bắn Native REST song song và đo mốc thời gian."""
        holder_result: dict[str, float] = {}
        rest_result: dict[str, Any] = {}
        lock_acquired = threading.Event()

        def _hold_item_lock() -> None:
            proc = subprocess.Popen(
                [
                    "docker",
                    "exec",
                    "-i",
                    EXPECTED_BACKEND_CONTAINER,
                    "/home/frappe/frappe-bench/env/bin/python",
                    "-c",
                    f"""
import os, time, frappe
os.chdir("/home/frappe/frappe-bench/sites")
frappe.init(site="poc.kiemthu.local"); frappe.connect()
try:
    frappe.db.sql("SELECT name FROM `tabItem` WHERE name = %s FOR UPDATE", ({sku!r},))
    print("LOCKED", flush=True)
    time.sleep(1.2)
    frappe.db.commit()
    print("RELEASED", flush=True)
finally:
    frappe.destroy()
""",
                ],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
            assert proc.stdout is not None
            for line in proc.stdout:
                if "LOCKED" in line:
                    holder_result["locked_at"] = time.monotonic()
                    lock_acquired.set()
                elif "RELEASED" in line:
                    holder_result["released_at"] = time.monotonic()
            proc.wait(timeout=15)

        t_hold = threading.Thread(target=_hold_item_lock)
        t_hold.start()
        assert lock_acquired.wait(timeout=10), "Không chiếm được khóa tabItem FOR UPDATE trong thread kiểm thử"
        time.sleep(0.15)
        t0 = time.monotonic()
        st, body, _ = rest_fn()
        t1 = time.monotonic()
        t_hold.join(timeout=10)
        rest_result["status"] = st
        rest_result["body"] = body
        return t1 - t0, t1, holder_result["released_at"], st

    # 5a. Native REST PUT Item.disabled phải đợi khóa tabItem FOR UPDATE
    elapsed_item, finish_item, released_item, st_item = _run_lock_contention_proof(
        lambda: api.update_doc("Item", sku, {"disabled": 1})
    )
    assert st_item == 200
    assert elapsed_item >= 0.75, f"PUT Item.disabled không đợi khóa dùng chung (chỉ mất {elapsed_item:.3f}s)"
    assert finish_item >= released_item - 0.15, "PUT Item.disabled hoàn tất trước khi khóa tabItem được nhả!"

    # Mở bán lại để kiểm thử tiếp
    st_re, _, _ = api.update_doc("Item", sku, {"disabled": 0})
    assert st_re == 200

    # 5b. Native REST PUT Item Price phải đợi khóa tabItem FOR UPDATE
    elapsed_price, finish_price, released_price, st_price = _run_lock_contention_proof(
        lambda: api.update_doc("Item Price", price_name, {"price_list_rate": 225000})
    )
    assert st_price == 200
    assert elapsed_price >= 0.75, f"PUT Item Price không đợi khóa dùng chung (chỉ mất {elapsed_price:.3f}s)"
    assert finish_price >= released_price - 0.15, "PUT Item Price hoàn tất trước khi khóa tabItem được nhả!"

    # 5c. 2 POST Item Price đồng thời qua Barrier(2) -> đúng 1 thành công, 1 bị từ chối trùng lặp (0 trùng giá)
    sku_race = f"{RUN_TAG}-SKU-RACE"
    st_cr, _, _ = api.create_doc(
        "Item",
        {
            "item_code": sku_race,
            "item_name": f"Race SKU {RUN_TAG}",
            "item_group": "All Item Groups",
            "stock_uom": "Nos",
            "is_stock_item": 1,
            "is_sales_item": 1,
        },
    )
    assert st_cr in (200, 201)

    bar = threading.Barrier(2)
    results: list[tuple[int, Any]] = [(0, None), (0, None)]

    def _post_price(idx: int, rate: int) -> None:
        bar.wait(timeout=10)
        st, body, _ = api.create_doc(
            "Item Price",
            {"item_code": sku_race, "price_list": PL_RETAIL, "currency": "VND", "selling": 1, "price_list_rate": rate},
        )
        results[idx] = (st, body)

    with ThreadPoolExecutor(max_workers=2) as pool:
        f0 = pool.submit(_post_price, 0, 175000)
        f1 = pool.submit(_post_price, 1, 199000)
        f0.result()
        f1.result()

    wins = sum(1 for st, _ in results if st in (200, 201))
    blocked = sum(1 for st, body in results if _is_blocked(st, body))
    assert wins == 1 and blocked == 1, f"Kỳ vọng 1 thắng / 1 chặn trùng lặp, nhận: {results}"

    _, final_prices, _ = api.list_docs(
        "Item Price",
        filters=[["item_code", "=", sku_race], ["price_list", "=", PL_RETAIL]],
        fields=["name", "price_list_rate"],
    )
    assert len(final_prices) == 1, f"Phát hiện trùng bản ghi giá sau race: {final_prices}"

    # 5d. Stale-modified lost-update protection trên PUT Item Price
    p_doc_name = final_prices[0]["name"]
    st_g, p_snap, _ = api.get_doc("Item Price", p_doc_name)
    assert st_g == 200
    stale_mod = p_snap["modified"]

    st_u1, _, _ = api.update_doc("Item Price", p_doc_name, {"price_list_rate": 230000, "modified": stale_mod})
    assert st_u1 == 200
    st_u2, u2_body, _ = api.update_doc("Item Price", p_doc_name, {"price_list_rate": 240000, "modified": stale_mod})
    assert _is_blocked(st_u2, u2_body), f"Ghi với modified cũ phải bị chặn chống lost update: {st_u2} {u2_body}"


def test_06_break_glass_da06_lifecycle_and_audit(clients: dict[str, ErpPocClient]) -> None:
    """Kiểm chứng quy trình break-glass DA-06: chỉ Administrator, bắt buộc lý do/ticket/TTL, ghi audit và tự khóa lại."""
    admin = clients["admin"]
    api = clients["api"]
    staff = clients["staff"]
    sku = f"{RUN_TAG}-SKU-MAIN"

    # 1. Non-admin không được mở break-glass
    for actor_cli in (api, staff):
        st, b, _ = actor_cli.call_method(
            "cskh_commerce.api.begin_break_glass",
            {"reason": "Thu mo break glass trai phep", "ticket_ref": "INC-BAD", "ttl_minutes": 5},
        )
        assert _is_blocked(st, b)

    # 2. Admin thiếu lý do hoặc TTL > 30 bị từ chối
    st_short, b_short, _ = admin.call_method(
        "cskh_commerce.api.begin_break_glass",
        {"reason": "ngan", "ticket_ref": "INC-1", "ttl_minutes": 5},
    )
    assert _is_blocked(st_short, b_short)

    st_ttl, b_ttl, _ = admin.call_method(
        "cskh_commerce.api.begin_break_glass",
        {"reason": "Ly do du dai nhung TTL vuot gioi han 30 phut", "ticket_ref": "INC-2", "ttl_minutes": 60},
    )
    assert _is_blocked(st_ttl, b_ttl)

    # 3. Trước khi mở break-glass, Admin bị chặn sửa trực tiếp Item
    st_pre, b_pre, _ = admin.update_doc("Item", sku, {"description": "Truoc break glass"})
    assert _is_blocked(st_pre, b_pre)

    # 4. Mở phiên DA-06 hợp lệ -> thao tác bảo trì được ghi nhận -> đóng phiên -> bị khóa lại ngay lập tức
    st_open, open_body, _ = admin.call_method(
        "cskh_commerce.api.begin_break_glass",
        {
            "reason": "Dien tap bao tri khan cap WP-PE-01 tren erpnext-kiemthu",
            "ticket_ref": f"INC-{RUN_TAG}",
            "ttl_minutes": 5,
        },
    )
    assert st_open == 200 and open_body["message"]["ok"] is True
    sid = open_body["message"]["session_id"]

    try:
        # Trong phiên break-glass: Admin sửa được Item có audit
        st_maint, maint_doc, _ = admin.update_doc("Item", sku, {"description": f"DA-06 maintenance {RUN_TAG}"})
        assert st_maint == 200 and f"DA-06 maintenance {RUN_TAG}" in str(maint_doc.get("description", ""))

        # Nhưng ngay trong break-glass, core whitelisted bypass & bulk_update vẫn bị chặn qua HTTP
        st_wl, b_wl, _ = admin.call_method(
            "frappe.desk.doctype.bulk_update.bulk_update.submit_cancel_or_update_docs",
            {"doctype": "Item", "docnames": json.dumps([sku]), "action": "update", "data": json.dumps({"disabled": 1})},
        )
        assert _is_blocked(st_wl, b_wl)
    finally:
        st_close, close_body, _ = admin.call_method(
            "cskh_commerce.api.end_break_glass",
            {
                "session_id": sid,
                "reconciliation_note": "Da doi soat du lieu sau dien tap WP-PE-01, khong phat sinh sai lech.",
            },
        )
        assert st_close == 200 and close_body["message"]["closed"] is True

    # 5. Sau khi đóng break-glass: Admin bị khóa lại ngay lập tức
    st_post, b_post, _ = admin.update_doc("Item", sku, {"description": "Sau khi dong break glass"})
    assert _is_blocked(st_post, b_post)

    # 6. Nhật ký kiểm toán DA-06 có đủ OPEN -> MUTATION -> CLOSE
    st_aud, aud_body, _ = admin.call_method("cskh_commerce.api.get_break_glass_audit", {"session_id": sid}, use_get=True)
    assert st_aud == 200
    events = aud_body["message"]["events"]
    event_types = [e["event_type"] for e in events]
    assert "OPEN" in event_types and "MUTATION" in event_types and "CLOSE" in event_types
    assert aud_body["message"]["active_session"] is None


def test_07_cleanup_test_items(clients: dict[str, ErpPocClient]) -> None:
    """Dọn sạch bản ghi SKU/giá tạm WPPE01-* đã tạo trong lượt chạy test (không chạm dữ liệu POC/Gate0 cũ)."""
    cleaned = container_python(
        f"""
import json, os, frappe
from cskh_commerce.guards import break_glass_context
os.chdir("/home/frappe/frappe-bench/sites")
frappe.init(site="poc.kiemthu.local"); frappe.connect()
try:
    frappe.set_user("Administrator")
    removed_prices = []
    removed_items = []
    with break_glass_context(
        reason="Don dep fixture tam WPPE01 sau kiem thu tu dong",
        ticket_ref="CLEAN-{RUN_TAG}",
        ttl_minutes=5,
    ):
        for p in frappe.get_all("Item Price", filters=[["item_code", "like", "{RUN_TAG}-%"]], pluck="name"):
            frappe.delete_doc("Item Price", p, force=True, ignore_permissions=True)
            removed_prices.append(p)
        for i in frappe.get_all("Item", filters=[["name", "like", "{RUN_TAG}-%"]], pluck="name"):
            frappe.delete_doc("Item", i, force=True, ignore_permissions=True)
            removed_items.append(i)
        frappe.db.commit()
    print(json.dumps({{"removed_prices": removed_prices, "removed_items": removed_items}}))
finally:
    frappe.destroy()
"""
    )
    assert len(cleaned["removed_items"]) >= 2
    assert len(cleaned["removed_prices"]) >= 2
