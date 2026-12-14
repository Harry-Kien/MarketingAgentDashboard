"""Bộ kiểm thử tích hợp thực tế cho WP-PE-02 (Schema `cskh_commerce`, SP-10, TD-01, Kho & Sổ cái Voucher).

Mọi thao tác đều đi qua chốt cô lập 5 lớp `assert_poc_isolation` trên `erpnext-kiemthu:8081`
(site `poc.kiemthu.local`), tuyệt đối không chạm `nexterp:8080` hay `marketing_agent`.
"""
from __future__ import annotations

import json
import os
import sys
import time
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path
from typing import Any

import pytest

from tests.conftest import bo_qua_neu_khong_co_erpnext_kiemthu

ROOT = Path(__file__).resolve().parents[3]
POC_DIR = ROOT / "docs" / "requirements-audit" / "erpnext-poc"
sys.path.insert(0, str(POC_DIR))
sys.path.insert(0, str(POC_DIR / "tests_poc"))

from poc_client import COMPANY, ErpPocClient, container_python  # noqa: E402
from poc_safety import (  # noqa: E402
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
RUN_TAG = f"WPPE02-{int(time.time()) % 100000}"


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


def _is_blocked(status: int, body: Any) -> bool:
    if status in (401, 403, 404, 405, 409, 417, 422):
        return not (isinstance(body, dict) and body.get("ok") is True)
    return False


@pytest.fixture(scope="module")
def clients() -> dict[str, ErpPocClient]:
    _require_live_kiemthu()
    cskh_tokens = json.loads(CSKH_TOKEN_FILE.read_text(encoding="utf-8"))
    poc_tokens = json.loads(POC_TOKEN_FILE.read_text(encoding="utf-8"))
    admin_key = "Administrator" if "Administrator" in poc_tokens else next(
        k for k in poc_tokens if "admin" in k.lower()
    )
    bot_key = "poc-api-bot@kiemthu.local"
    return {
        "api": ErpPocClient(cskh_tokens[API_EMAIL]["api_key"], cskh_tokens[API_EMAIL]["api_secret"]),
        "staff": ErpPocClient(cskh_tokens[STAFF_EMAIL]["api_key"], cskh_tokens[STAFF_EMAIL]["api_secret"]),
        "admin": ErpPocClient(poc_tokens[admin_key]["api_key"], poc_tokens[admin_key]["api_secret"]),
        "bot": ErpPocClient(poc_tokens[bot_key]["api_key"], poc_tokens[bot_key]["api_secret"]),
    }


def test_01_custom_doctypes_technical_tables_indexes_and_gate0_preserved() -> None:
    """Xác minh đủ 5 Custom DocType, 4 bảng InnoDB kỹ thuật, 6 composite indexes và bảo toàn 100% Gate 0."""
    _require_live_kiemthu()
    info = container_python(
        """
import json, os, frappe
os.chdir("/home/frappe/frappe-bench/sites")
frappe.init(site="poc.kiemthu.local"); frappe.connect()
try:
    dts = {}
    for dt in (
        "CSKH Promo Target Item",
        "CSKH Promo Target Group",
        "CSKH Promotion Policy",
        "CSKH Coupon Usage",
        "CSKH Stock Discrepancy Event",
    ):
        assert frappe.db.exists("DocType", dt), f"Missing DocType {dt}"
        doc = frappe.get_doc("DocType", dt)
        dts[dt] = {
            "module": doc.module,
            "istable": int(doc.istable or 0),
            "autoname": doc.autoname,
            "fields": {
                f.fieldname: {
                    "fieldtype": f.fieldtype,
                    "reqd": int(f.reqd or 0),
                    "unique": int(f.unique or 0),
                    "read_only": int(f.read_only or 0),
                    "options": f.options,
                }
                for f in doc.fields
            },
        }

    cskh_tables = sorted(t[0] for t in frappe.db.sql("SHOW TABLES LIKE %s", ("tabCSKH%",)))
    gate0_tables = sorted(t[0] for t in frappe.db.sql("SHOW TABLES LIKE %s", ("tabGate0%",)))

    def _indexes(tbl):
        rows = frappe.db.sql(f"SHOW INDEX FROM `{tbl}`", as_dict=True)
        out = {}
        for r in rows:
            out.setdefault(r["Key_name"], []).append(r["Column_name"])
        return out

    idx_map = {
        "tabCSKH Promotion Policy": _indexes("tabCSKH Promotion Policy"),
        "tabCSKH Coupon Usage": _indexes("tabCSKH Coupon Usage"),
        "tabCSKH Stock Discrepancy Event": _indexes("tabCSKH Stock Discrepancy Event"),
        "tabCSKH Idempotency Key": _indexes("tabCSKH Idempotency Key"),
        "tabCSKH Order Lock": _indexes("tabCSKH Order Lock"),
        "tabCSKH Stock Hold": _indexes("tabCSKH Stock Hold"),
    }

    print(json.dumps({
        "doctypes": dts,
        "cskh_tables": cskh_tables,
        "gate0_tables": gate0_tables,
        "indexes": idx_map,
        "poc_items": frappe.db.count("Item", {"name": ["like", "POC-%"]}),
        "gate0_items": frappe.db.count("Item", {"name": ["like", "GATE0-%"]}),
    }))
finally:
    frappe.destroy()
"""
    )

    dts = info["doctypes"]
    # Kiểm tra child table dùng Data (tránh LinkExistsError chặn xóa SKU RETEST-07)
    assert dts["CSKH Promo Target Item"]["istable"] == 1
    assert dts["CSKH Promo Target Item"]["fields"]["item_code"]["fieldtype"] == "Data"
    assert dts["CSKH Promo Target Group"]["istable"] == 1
    assert dts["CSKH Promo Target Group"]["fields"]["item_group"]["fieldtype"] == "Data"

    # Kiểm tra CSKH Promotion Policy
    pp_fields = dts["CSKH Promotion Policy"]["fields"]
    assert pp_fields["policy_code"]["unique"] == 1
    assert pp_fields["voucher_code"]["unique"] == 1
    assert pp_fields["used_count"]["read_only"] == 1
    assert pp_fields["applicable_items"]["fieldtype"] == "Table"
    assert pp_fields["applicable_categories"]["fieldtype"] == "Table"

    # Kiểm tra CSKH Coupon Usage hỗ trợ merge/unmerge C360 (PG0-03)
    cu_fields = dts["CSKH Coupon Usage"]["fields"]
    for req_fn in (
        "policy_code", "voucher_code", "cskh_contact_id", "original_cskh_contact_id",
        "merged_from_contact_ids_json", "cskh_order_id", "sales_order", "status", "idempotency_key",
    ):
        assert req_fn in cu_fields, f"Thiếu trường {req_fn} trên CSKH Coupon Usage"
    assert cu_fields["idempotency_key"]["unique"] == 1

    # Kiểm tra đủ bảng MariaDB và khóa chính / composite index
    for expected_tbl in (
        "tabCSKH Break Glass Audit",
        "tabCSKH Coupon Usage",
        "tabCSKH Idempotency Key",
        "tabCSKH Order Lock",
        "tabCSKH Promo Target Group",
        "tabCSKH Promo Target Item",
        "tabCSKH Promotion Policy",
        "tabCSKH Stock Discrepancy Event",
        "tabCSKH Stock Hold",
    ):
        assert expected_tbl in info["cskh_tables"], f"Thiếu bảng {expected_tbl}"

    idxs = info["indexes"]
    assert idxs["tabCSKH Idempotency Key"]["PRIMARY"] == ["idempotency_key"]
    assert idxs["tabCSKH Order Lock"]["PRIMARY"] == ["cskh_order_id"]
    assert idxs["tabCSKH Stock Hold"]["PRIMARY"] == ["item_code", "warehouse"]
    assert idxs["tabCSKH Promotion Policy"]["idx_cskh_pp_type_enabled"] == [
        "policy_type", "enabled", "status", "priority",
    ]
    assert idxs["tabCSKH Coupon Usage"]["idx_cskh_cu_pol_cust"] == ["policy_code", "cskh_contact_id", "status"]
    assert idxs["tabCSKH Coupon Usage"]["idx_cskh_cu_pol_orig_cust"] == [
        "policy_code", "original_cskh_contact_id", "status",
    ]
    assert idxs["tabCSKH Coupon Usage"]["idx_cskh_cu_so"] == ["sales_order", "status"]
    assert idxs["tabCSKH Coupon Usage"]["idx_cskh_cu_order"] == ["cskh_order_id", "status"]
    assert idxs["tabCSKH Stock Discrepancy Event"]["idx_cskh_sde_item_wh"] == ["item_code", "warehouse"]

    # Bảo toàn 100% dữ liệu Gate 0 & PoC
    assert len(info["gate0_tables"]) == 6
    assert info["poc_items"] >= 100
    assert info["gate0_items"] >= 100


def test_02_item_advisory_sp10_fields_and_roundtrip(clients: dict[str, ErpPocClient]) -> None:
    """Xác minh đủ 6 trường tư vấn SP-10 trên Item, 0 trùng trường, 0 giá/tồn tĩnh và round-trip Native REST."""
    info = container_python(
        """
import json, os, frappe
os.chdir("/home/frappe/frappe-bench/sites")
frappe.init(site="poc.kiemthu.local"); frappe.connect()
try:
    cfs = frappe.get_all("Custom Field", filters={"dt": "Item"}, fields=["name", "fieldname", "label", "fieldtype"])
    print(json.dumps({"item_custom_fields": cfs}))
finally:
    frappe.destroy()
"""
    )
    by_fn = {}
    for row in info["item_custom_fields"]:
        assert row["fieldname"] not in by_fn, f"Trùng Custom Field trên Item: {row['fieldname']}"
        by_fn[row["fieldname"]] = row

    required_sp10 = {
        "custom_skin_type",
        "custom_ingredients",
        "custom_benefits",
        "custom_usage_guide",
        "custom_contraindications",
        "custom_advisory_faq",
    }
    assert required_sp10.issubset(by_fn.keys()), f"Thiếu trường SP-10: {required_sp10 - set(by_fn.keys())}"

    # Cấm lưu giá bán hay tồn kho làm trường tri thức tĩnh trên Item (KD-01/KD-02)
    forbidden_tokens = ("price", "gia_ban", "stock", "ton_kho", "qty")
    for fn in by_fn:
        assert not any(tok in fn.lower() for tok in forbidden_tokens), f"Phát hiện trường giá/tồn tĩnh trên Item: {fn}"

    # Round-trip Native REST ghi & đọc 6 trường SP-10 bằng CSKH Commerce API
    api = clients["api"]
    sku = f"{RUN_TAG}-SP10"
    payload = {
        "item_code": sku,
        "item_name": f"Kem chong nang {RUN_TAG}",
        "item_group": "All Item Groups",
        "stock_uom": "Nos",
        "is_stock_item": 1,
        "is_sales_item": 1,
        "custom_skin_type": "Da dau, da hon hop thien dau",
        "custom_ingredients": "Zinc Oxide, Niacinamide 2%, Centella",
        "custom_benefits": "Chong nang pho rong SPF50+ PA++++, kiem dau",
        "custom_usage_guide": "Thoa luong bang 2 dot ngon tay truoc khi ra nang 15 phut",
        "custom_contraindications": "Khong thoa len vet thuong ho; ngung dung neu kich ung",
        "custom_advisory_faq": "Hoi: Co dung duoc cho da nhay cam? Dap: Khong con, khong huong lieu.",
    }
    try:
        st, created, _ = api.create_doc("Item", payload)
        assert st in (200, 201), f"Tạo Item SP-10 thất bại: {st} {created}"
        st_g, fetched, _ = api.get_doc("Item", sku)
        assert st_g == 200
        for fn in required_sp10:
            assert fetched.get(fn) == payload[fn], f"Lệch giá trị trường {fn}"
    finally:
        container_python(
            f"""
import os, frappe
from cskh_commerce.guards import break_glass_context
os.chdir("/home/frappe/frappe-bench/sites")
frappe.init(site="poc.kiemthu.local"); frappe.connect()
try:
    frappe.set_user("Administrator")
    with break_glass_context(reason="Don SKU tam kiem thu WP-PE-02 SP-10", ticket_ref="CLEAN-{RUN_TAG}", ttl_minutes=5):
        if frappe.db.exists("Item", {sku!r}):
            frappe.delete_doc("Item", {sku!r}, force=True, ignore_permissions=True)
            frappe.db.commit()
finally:
    frappe.destroy()
"""
        )


def test_03_linking_custom_fields_and_customer_c360_roundtrip(clients: dict[str, ErpPocClient]) -> None:
    """Xác minh Custom Fields liên kết Customer/Sales Order/Sales Order Item/Delivery Note, 0 trùng và round-trip Customer."""
    info = container_python(
        """
import json, os, frappe
os.chdir("/home/frappe/frappe-bench/sites")
frappe.init(site="poc.kiemthu.local"); frappe.connect()
try:
    out = {}
    for dt in ("Customer", "Sales Order", "Sales Order Item", "Delivery Note"):
        rows = frappe.get_all(
            "Custom Field",
            filters={"dt": dt},
            fields=["fieldname", "fieldtype", "allow_on_submit", "read_only", "search_index", "unique", "options"],
        )
        out[dt] = rows
    print(json.dumps(out))
finally:
    frappe.destroy()
"""
    )

    def _to_map(rows: list[dict[str, Any]], dt: str) -> dict[str, dict[str, Any]]:
        m: dict[str, dict[str, Any]] = {}
        for r in rows:
            assert r["fieldname"] not in m, f"Trùng Custom Field trên {dt}: {r['fieldname']}"
            m[r["fieldname"]] = r
        return m

    cust_cf = _to_map(info["Customer"], "Customer")
    assert "custom_cskh_contact_id" in cust_cf
    assert int(cust_cf["custom_cskh_contact_id"]["search_index"] or 0) == 1
    assert int(cust_cf["custom_cskh_contact_id"]["unique"] or 0) == 0  # Hỗ trợ 1:N contact_erp_links sau merge

    so_cf = _to_map(info["Sales Order"], "Sales Order")
    for fn in (
        "custom_cskh_order_id", "custom_cskh_contact_id", "custom_cskh_idempotency_key",
        "custom_promo_policy_code", "custom_promo_coupon_code", "custom_promo_discount_vnd",
        "custom_quote_hash", "custom_receiver_name", "custom_receiver_phone",
        "custom_shipping_address", "custom_shipping_note",
        "custom_shipping_tracking_number", "custom_shipping_carrier",
        "custom_shipping_status", "custom_shipping_synced_at", "custom_shipping_reference",
    ):
        assert fn in so_cf, f"Thiếu trường {fn} trên Sales Order"
    assert so_cf["custom_promo_policy_code"]["options"] == "CSKH Promotion Policy"
    for fn in (
        "custom_receiver_name", "custom_receiver_phone", "custom_shipping_address",
        "custom_shipping_tracking_number", "custom_shipping_carrier",
        "custom_shipping_status", "custom_shipping_synced_at", "custom_shipping_reference",
    ):
        assert int(so_cf[fn]["allow_on_submit"] or 0) == 1, f"{fn} phải bật allow_on_submit=1"

    # Bảo toàn các trường gate0_* lịch sử trên Sales Order
    assert "gate0_cskh_order_id" in so_cf

    soi_cf = _to_map(info["Sales Order Item"], "Sales Order Item")
    for fn in ("custom_line_promo_discount_vnd", "custom_allocated_order_discount_vnd", "custom_net_line_total_vnd"):
        assert fn in soi_cf and soi_cf[fn]["fieldtype"] == "Int"

    dn_cf = _to_map(info["Delivery Note"], "Delivery Note")
    assert "custom_cskh_order_id" in dn_cf and "custom_cskh_return_request_id" in dn_cf

    # Round-trip ghi & đọc Customer.custom_cskh_contact_id bằng CSKH Commerce API
    api = clients["api"]
    cust_name = f"Khach {RUN_TAG}"
    c360_uuid = f"c360-{RUN_TAG}"
    created_name = None
    try:
        st, doc, _ = api.create_doc(
            "Customer",
            {
                "customer_name": cust_name,
                "customer_type": "Individual",
                "custom_cskh_contact_id": c360_uuid,
            },
        )
        assert st in (200, 201), f"Tạo Customer C360 thất bại: {st} {doc}"
        created_name = doc["name"]
        st_g, fetched, _ = api.get_doc("Customer", created_name)
        assert st_g == 200 and fetched.get("custom_cskh_contact_id") == c360_uuid
    finally:
        if created_name:
            container_python(
                f"""
import os, frappe
os.chdir("/home/frappe/frappe-bench/sites")
frappe.init(site="poc.kiemthu.local"); frappe.connect()
try:
    frappe.set_user("Administrator")
    if frappe.db.exists("Customer", {created_name!r}):
        frappe.delete_doc("Customer", {created_name!r}, force=True, ignore_permissions=True)
        frappe.db.commit()
finally:
    frappe.destroy()
"""
            )


def test_04_td01_precision_6_local_only_and_global_unchanged() -> None:
    """Xác minh 10 Property Setter precision=6 (TD-01) chỉ tác động đơn giá, không đổi global precision."""
    _require_live_kiemthu()
    info = container_python(
        """
import json, os, frappe
os.chdir("/home/frappe/frappe-bench/sites")
frappe.init(site="poc.kiemthu.local"); frappe.connect()
try:
    pss = frappe.get_all(
        "Property Setter",
        filters={"doc_type": ["in", ["Sales Order Item", "Delivery Note Item"]], "property": "precision"},
        fields=["name", "doc_type", "field_name", "value"],
    )
    sys_s = frappe.get_doc("System Settings")
    so = frappe.new_doc("Sales Order"); so.company = "POC Cosmetics Co"; so.currency = "VND"
    dn = frappe.new_doc("Delivery Note"); dn.company = "POC Cosmetics Co"; dn.currency = "VND"
    print(json.dumps({
        "property_setters": pss,
        "global_currency_precision": getattr(sys_s, "currency_precision", None),
        "global_float_precision": getattr(sys_s, "float_precision", None),
        "so_item_rate_p": so.precision("rate", "items"),
        "so_item_discount_p": so.precision("discount_amount", "items"),
        "so_item_amount_p": so.precision("amount", "items"),
        "so_grand_total_p": so.precision("grand_total"),
        "dn_item_rate_p": dn.precision("rate", "items"),
        "dn_item_amount_p": dn.precision("amount", "items"),
    }))
finally:
    frappe.destroy()
"""
    )

    assert len(info["property_setters"]) == 10
    assert all(str(r["value"]) == "6" for r in info["property_setters"])
    assert info["so_item_rate_p"] == 6 and info["so_item_discount_p"] == 6
    assert info["dn_item_rate_p"] == 6
    # Thành tiền dòng & tổng đơn không bị đẩy lên 6 chữ số thập phân toàn cục
    assert info["so_item_amount_p"] != 6 and info["so_grand_total_p"] != 6 and info["dn_item_amount_p"] != 6
    assert str(info["global_currency_precision"] or "") == ""
    assert str(info["global_float_precision"]) == "3"

    # Kiểm chứng phép tính VND 6dp khớp 0đ (290,000 / 3)
    unit_6dp = (Decimal(290000) / Decimal(3)).quantize(Decimal("0.000001"), rounding=ROUND_HALF_UP)
    assert (unit_6dp * Decimal(3)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP) == Decimal("290000.00")


def test_05_stock_settings_and_standard_warehouses() -> None:
    """Xác minh bật giữ hàng, tắt giữ hàng một phần (OPEN-06), tạo đủ WH_MAIN/WH_DAMAGED và giữ nguyên POC-WH-*."""
    _require_live_kiemthu()
    info = container_python(
        """
import json, os, frappe
os.chdir("/home/frappe/frappe-bench/sites")
site_cfg = json.load(open("poc.kiemthu.local/site_config.json"))
frappe.init(site="poc.kiemthu.local"); frappe.connect()
try:
    ss = frappe.get_doc("Stock Settings")
    whs = frappe.get_all(
        "Warehouse",
        filters={"company": "POC Cosmetics Co"},
        fields=["name", "warehouse_name", "is_group", "parent_warehouse"],
    )
    print(json.dumps({
        "enable_stock_reservation": int(getattr(ss, "enable_stock_reservation", 0) or 0),
        "allow_partial_reservation": int(getattr(ss, "allow_partial_reservation", 0) or 0),
        "allow_negative_stock": int(getattr(ss, "allow_negative_stock", 0) or 0),
        "warehouses": whs,
        "site_cfg_warehouses": site_cfg.get("cskh_commerce_warehouses"),
    }))
finally:
    frappe.destroy()
"""
    )

    assert info["enable_stock_reservation"] == 1
    assert info["allow_partial_reservation"] == 0
    assert info["allow_negative_stock"] == 0

    wh_by_name = {w["name"]: w for w in info["warehouses"]}
    assert "WH_MAIN - POC" in wh_by_name and int(wh_by_name["WH_MAIN - POC"]["is_group"]) == 0
    assert "WH_DAMAGED - POC" in wh_by_name and int(wh_by_name["WH_DAMAGED - POC"]["is_group"]) == 0
    assert info["site_cfg_warehouses"] == {"WH_MAIN": "WH_MAIN - POC", "WH_DAMAGED": "WH_DAMAGED - POC"}
    # Đảm bảo không tạo trùng kho và vẫn giữ nguyên 2 kho PoC cũ
    wh_names_list = [w["warehouse_name"] for w in info["warehouses"]]
    assert wh_names_list.count("WH_MAIN") == 1 and wh_names_list.count("WH_DAMAGED") == 1
    assert "POC-WH-MAIN - POC" in wh_by_name and "POC-WH-DAMAGED - POC" in wh_by_name


def test_06_compatibility_with_wp_pe_01_guards_hooks_and_locks(clients: dict[str, ErpPocClient]) -> None:
    """Xác minh 3 DocType mới tương thích chặt với WP-PE-01: API đọc được, mọi ghi trực tiếp/Import/Bulk bị chặn, locks chạy sạch."""
    api = clients["api"]

    # 1. API Role đọc được cả 3 DocType mới qua Native REST
    for dt in ("CSKH Promotion Policy", "CSKH Coupon Usage", "CSKH Stock Discrepancy Event"):
        st, _, _ = api.list_docs(dt, limit=2)
        assert st == 200, f"API Role phải đọc được {dt}, nhận HTTP {st}"

    # 2. Mọi tài khoản (staff, api, bot, admin chưa break-glass) bị chặn ghi trực tiếp & Data Import / Bulk Update
    for actor in ("staff", "api", "bot", "admin"):
        cli = clients[actor]
        st1, b1, _ = cli.create_doc(
            "CSKH Promotion Policy",
            {
                "policy_code": f"BYPASS-{RUN_TAG}-{actor}",
                "title": "Bypass Policy",
                "status": "active",
                "policy_type": "voucher",
                "discount_scope": "order",
                "discount_type": "fixed",
                "discount_value": 10000,
            },
        )
        assert _is_blocked(st1, b1), f"{actor} ghi trực tiếp CSKH Promotion Policy phải bị chặn: {st1} {b1}"

        st2, b2, _ = cli.create_doc(
            "CSKH Stock Discrepancy Event",
            {
                "item_code": "ANY",
                "warehouse": "WH_MAIN - POC",
                "system_actual_qty": 1,
                "reserved_stock": 2,
                "counted_qty": 0,
                "shortage": 2,
                "actor": actor,
            },
        )
        assert _is_blocked(st2, b2), f"{actor} ghi trực tiếp CSKH Stock Discrepancy Event phải bị chặn: {st2} {b2}"

        st3, b3, _ = cli.create_doc(
            "Data Import",
            {"reference_doctype": "CSKH Promotion Policy", "import_type": "Insert New Records"},
        )
        assert _is_blocked(st3, b3), f"{actor} Data Import CSKH Promotion Policy phải bị chặn: {st3} {b3}"

    # 3. Xác minh trực tiếp các hàm khóa trong cskh_commerce.locks chạy khớp schema thật (rollback sạch sau kiểm tra)
    lock_probe = container_python(
        f"""
import json, os, frappe
from cskh_commerce.locks import (
    acquire_idempotency_slot,
    begin_fresh_tx,
    compute_request_hash,
    finalize_idempotency_slot,
    lock_order_record,
    lock_policies,
)
os.chdir("/home/frappe/frappe-bench/sites")
frappe.init(site="poc.kiemthu.local"); frappe.connect()
try:
    begin_fresh_tx()
    key = "probe-{RUN_TAG}"
    h = compute_request_hash({{"order": "O1", "qty": 1}})
    st1, _ = acquire_idempotency_slot(key, "wp_pe_02_probe", h)
    finalize_idempotency_slot(key, "Sales Order", "SO-PROBE", {{"ok": True}})
    st2, replay = acquire_idempotency_slot(key, "wp_pe_02_probe", h)
    st3, _ = acquire_idempotency_slot(key, "wp_pe_02_probe", compute_request_hash({{"order": "O1", "qty": 2}}))
    ol = lock_order_record("ORD-PROBE-{RUN_TAG}")
    pols = lock_policies(["NONEXISTENT-POL"])
    frappe.db.rollback()
    # Kiểm chứng rollback sạch không để lại dữ liệu tạm
    leftover_idem = frappe.db.sql("SELECT COUNT(*) FROM `tabCSKH Idempotency Key` WHERE idempotency_key = %s", (key,))[0][0]
    leftover_ol = frappe.db.sql("SELECT COUNT(*) FROM `tabCSKH Order Lock` WHERE cskh_order_id = %s", ("ORD-PROBE-{RUN_TAG}",))[0][0]
    print(json.dumps({{
        "st1": st1, "st2": st2, "replay": replay, "st3": st3,
        "ol_status": ol["status"], "pols_len": len(pols),
        "leftover_idem": leftover_idem, "leftover_ol": leftover_ol,
    }}))
finally:
    frappe.destroy()
"""
    )
    assert lock_probe["st1"] == "NEW"
    assert lock_probe["st2"] == "REPLAY" and lock_probe["replay"] == {"ok": True}
    assert lock_probe["st3"] == "MISMATCH"
    assert lock_probe["ol_status"] == "INIT"
    assert lock_probe["pols_len"] == 0
    assert lock_probe["leftover_idem"] == 0 and lock_probe["leftover_ol"] == 0
