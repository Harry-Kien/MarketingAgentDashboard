"""Giai đoạn C – Truy xuất mã nguồn ERPNext 15.120.0 và Frappe 15.118.0 trực tiếp trong container PoC.

Chỉ đọc (read-only) bên trong `erpnext-kiemthu-backend`. Xuất đầy đủ file, hàm, số dòng,
danh sách hàm `@frappe.whitelist()`, schema DocType thực tế và trích đoạn logic trọng yếu
vào `logs/02_source_inspection.json`.
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

POC_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(POC_DIR))

from poc_safety import EXPECTED_BACKEND_CONTAINER, assert_poc_isolation  # noqa: E402

_INSPECT_SCRIPT = r'''
import inspect, json, os, re
import frappe

os.chdir("/home/frappe/frappe-bench/sites")
frappe.init(site="poc.kiemthu.local")
frappe.connect()

def _src_info(obj):
    try:
        fpath = inspect.getsourcefile(obj)
        lines, start = inspect.getsourcelines(obj)
        rel = fpath.replace("/home/frappe/frappe-bench/apps/", "") if fpath else ""
        return {
            "file": rel,
            "start_line": start,
            "end_line": start + len(lines) - 1,
            "signature": str(inspect.signature(obj)) if callable(obj) else None,
            "is_whitelisted": obj in getattr(frappe, "whitelisted", set()),
            "snippet": "".join(lines[:45]),
        }
    except Exception as exc:
        return {"error": f"{type(exc).__name__}: {exc}"}

def _resolve_app_path(rel_path):
    app = rel_path.split("/", 1)[0]
    return os.path.join("/home/frappe/frappe-bench/apps", app, rel_path)

def _find_whitelisted_in_file(rel_path):
    full = _resolve_app_path(rel_path)
    if not os.path.exists(full):
        return {"exists": False, "whitelisted_methods": []}
    text = open(full, encoding="utf-8").read().splitlines()
    found = []
    for idx, line in enumerate(text):
        if "@frappe.whitelist" in line:
            for j in range(idx + 1, min(idx + 6, len(text))):
                m = re.match(r"^\s*def\s+([a-zA-Z0-9_]+)\s*\(", text[j])
                if m:
                    found.append({"func": m.group(1), "decorator_line": idx + 1, "def_line": j + 1, "decorator": line.strip()})
                    break
    return {"exists": True, "total_lines": len(text), "whitelisted_methods": found}

def _grep_file(rel_path, pattern, max_hits=20):
    full = _resolve_app_path(rel_path)
    if not os.path.exists(full):
        return []
    hits = []
    rx = re.compile(pattern)
    for idx, line in enumerate(open(full, encoding="utf-8"), 1):
        if rx.search(line):
            hits.append({"line": idx, "text": line.rstrip()})
            if len(hits) >= max_hits:
                break
    return hits

def _meta_fields(dt):
    meta = frappe.get_meta(dt)
    return {
        "module": meta.module,
        "is_submittable": bool(meta.is_submittable),
        "track_changes": bool(meta.track_changes),
        "allow_rename": bool(meta.allow_rename),
        "fields": [
            {
                "fieldname": df.fieldname,
                "fieldtype": df.fieldtype,
                "reqd": int(df.reqd or 0),
                "allow_on_submit": int(df.allow_on_submit or 0),
                "read_only": int(df.read_only or 0),
                "options": df.options,
            }
            for df in meta.fields
            if df.fieldtype not in ("Section Break", "Column Break", "Tab Break", "HTML", "Button")
        ],
    }

try:
    # 1. Whitelisted methods across key modules
    key_files = [
        "erpnext/stock/doctype/item/item.py",
        "erpnext/stock/doctype/item_price/item_price.py",
        "erpnext/stock/get_item_details.py",
        "erpnext/accounts/doctype/pricing_rule/pricing_rule.py",
        "erpnext/accounts/doctype/pricing_rule/utils.py",
        "erpnext/accounts/doctype/coupon_code/coupon_code.py",
        "erpnext/stock/doctype/stock_reservation_entry/stock_reservation_entry.py",
        "erpnext/stock/doctype/bin/bin.py",
        "erpnext/selling/doctype/sales_order/sales_order.py",
        "erpnext/controllers/accounts_controller.py",
        "erpnext/stock/doctype/delivery_note/delivery_note.py",
        "erpnext/controllers/sales_and_purchase_return.py",
        "erpnext/stock/doctype/stock_entry/stock_entry.py",
        "erpnext/stock/doctype/stock_reconciliation/stock_reconciliation.py",
        "erpnext/stock/stock_ledger.py",
        "erpnext/selling/doctype/customer/customer.py",
        "frappe/contacts/doctype/address/address.py",
        "frappe/contacts/doctype/contact/contact.py",
        "frappe/model/document.py",
        "frappe/model/rename_doc.py",
        "frappe/database/database.py",
        "frappe/api/v1.py",
        "frappe/api/v2.py",
        "frappe/client.py",
        "frappe/handler.py",
    ]
    files_index = {f: _find_whitelisted_in_file(f) for f in key_files}

    # 2. Specific critical functions (exact lines + signatures + snippets)
    from erpnext.stock import get_item_details
    from erpnext.accounts.doctype.pricing_rule import pricing_rule as pr_mod
    from erpnext.accounts.doctype.pricing_rule import utils as pr_utils
    from erpnext.accounts.doctype.coupon_code import coupon_code as cc_mod
    from erpnext.stock.doctype.stock_reservation_entry import stock_reservation_entry as sre_mod
    from erpnext.stock.doctype.bin import bin as bin_mod
    from erpnext.selling.doctype.sales_order import sales_order as so_mod
    from erpnext.controllers import accounts_controller as ac_mod
    from erpnext.stock.doctype.delivery_note import delivery_note as dn_mod
    from erpnext.controllers import sales_and_purchase_return as ret_mod
    from erpnext.stock.doctype.stock_reconciliation import stock_reconciliation as sr_mod
    from erpnext.selling.doctype.customer import customer as cust_mod
    from frappe.model import rename_doc as rename_mod
    from frappe.model import document as doc_mod

    targets = {
        "get_item_details": getattr(get_item_details, "get_item_details", None),
        "get_item_price": getattr(get_item_details, "get_item_price", None),
        "get_price_list_rate_for": getattr(get_item_details, "get_price_list_rate_for", None),
        "apply_pricing_rule": getattr(pr_mod, "apply_pricing_rule", None),
        "apply_pricing_rule_on_transaction": getattr(pr_utils, "apply_pricing_rule_on_transaction", None),
        "validate_coupon_code": getattr(pr_utils, "validate_coupon_code", None),
        "update_coupon_code_count": getattr(pr_utils, "update_coupon_code_count", None),
        "CouponCode.validate": getattr(cc_mod.CouponCode, "validate", None),
        "SRE.validate": getattr(sre_mod.StockReservationEntry, "validate", None),
        "SRE.on_submit": getattr(sre_mod.StockReservationEntry, "on_submit", None),
        "SRE.on_cancel": getattr(sre_mod.StockReservationEntry, "on_cancel", None),
        "SRE.validate_stock_reservation_entry": getattr(sre_mod, "validate_stock_reservation_entry", None),
        "get_available_qty_to_reserve": getattr(sre_mod, "get_available_qty_to_reserve", None),
        "create_stock_reservation_entries_for_so_items": getattr(sre_mod, "create_stock_reservation_entries_for_so_items", None),
        "cancel_stock_reservation_entries": getattr(sre_mod, "cancel_stock_reservation_entries", None),
        "Bin.update_reserved_qty": getattr(bin_mod.Bin, "update_reserved_qty", None),
        "Bin.update_reserved_stock": getattr(bin_mod.Bin, "update_reserved_stock", None),
        "SalesOrder.on_submit": getattr(so_mod.SalesOrder, "on_submit", None),
        "SalesOrder.on_cancel": getattr(so_mod.SalesOrder, "on_cancel", None),
        "SalesOrder.create_stock_reservation_entries": getattr(so_mod.SalesOrder, "create_stock_reservation_entries", None),
        "SalesOrder.cancel_stock_reservation_entries": getattr(so_mod.SalesOrder, "cancel_stock_reservation_entries", None),
        "make_delivery_note": getattr(so_mod, "make_delivery_note", None),
        "make_sales_invoice": getattr(so_mod, "make_sales_invoice", None),
        "update_child_qty_rate": getattr(ac_mod, "update_child_qty_rate", None),
        "DeliveryNote.on_submit": getattr(dn_mod.DeliveryNote, "on_submit", None),
        "make_sales_return": getattr(dn_mod, "make_sales_return", None),
        "validate_return": getattr(ret_mod, "validate_return", None),
        "StockReconciliation.validate": getattr(sr_mod.StockReconciliation, "validate", None),
        "Customer.after_rename": getattr(cust_mod.Customer, "after_rename", None),
        "rename_doc": getattr(rename_mod, "rename_doc", None),
        "Document.submit": getattr(doc_mod.Document, "submit", None),
        "Document.cancel": getattr(doc_mod.Document, "cancel", None),
        "Document.validate_update_after_submit": getattr(doc_mod.Document, "validate_update_after_submit", None),
    }
    functions_info = {k: (_src_info(v) if v is not None else {"missing": True}) for k, v in targets.items()}

    # 3. Targeted code greps for critical capability questions
    code_checks = {
        "pricing_rule_max_discount_fields": [
            df.fieldname for df in frappe.get_meta("Pricing Rule").fields
            if any(w in (df.fieldname or "").lower() for w in ("max", "cap", "limit", "discount", "coupon", "priority", "multiple", "cumul"))
        ],
        "coupon_code_fields": [
            df.fieldname for df in frappe.get_meta("Coupon Code").fields
            if df.fieldtype not in ("Section Break", "Column Break", "Tab Break")
        ],
        "coupon_for_update_locks": _grep_file("erpnext/accounts/doctype/pricing_rule/utils.py", r"for_update|FOR UPDATE|update_coupon_code_count|used|maximum_use"),
        "sre_for_update_locks": _grep_file("erpnext/stock/doctype/stock_reservation_entry/stock_reservation_entry.py", r"for_update|FOR UPDATE|allow_partial_reservation|available_qty_to_reserve|reserved_stock"),
        "so_coupon_hooks": _grep_file("erpnext/selling/doctype/sales_order/sales_order.py", r"coupon_code|reserve_stock|update_coupon_code_count|update_reserved_qty"),
        "accounts_ctrl_coupon_hooks": _grep_file("erpnext/controllers/accounts_controller.py", r"coupon_code|update_coupon_code_count|validate_coupon_code"),
        "so_allow_on_submit_fields": [
            df.fieldname for df in frappe.get_meta("Sales Order").fields if df.allow_on_submit
        ],
        "so_item_allow_on_submit_fields": [
            df.fieldname for df in frappe.get_meta("Sales Order Item").fields if df.allow_on_submit
        ],
        "stock_reconciliation_reservation_checks": _grep_file("erpnext/stock/doctype/stock_reconciliation/stock_reconciliation.py", r"reserv|Stock Reservation"),
        "bin_projected_qty_formula": _grep_file("erpnext/stock/doctype/bin/bin.py", r"projected_qty|reserved_qty|reserved_stock|for_update"),
        "frappe_api_v1_routes": _grep_file("frappe/api/v1.py", r"def |@|resource|method"),
        "frappe_client_whitelisted": files_index["frappe/client.py"]["whitelisted_methods"],
        "track_changes_by_doctype": {
            dt: bool(frappe.get_meta(dt).track_changes)
            for dt in ["Item", "Item Price", "Pricing Rule", "Coupon Code", "Sales Order", "Delivery Note", "Stock Entry", "Stock Reconciliation", "Customer", "Contact", "Address"]
        },
        "allow_rename_by_doctype": {
            dt: bool(frappe.get_meta(dt).allow_rename)
            for dt in ["Item", "Customer", "Contact", "Address", "Sales Order"]
        },
    }

    # 4. Full schema summary of key DocTypes
    doctypes_meta = {
        dt: _meta_fields(dt)
        for dt in ["Pricing Rule", "Coupon Code", "Stock Reservation Entry", "Bin", "Sales Order", "Delivery Note"]
    }

    out = {
        "frappe_version": frappe.__version__,
        "erpnext_version": frappe.get_attr("erpnext.__version__"),
        "files_index": files_index,
        "functions_info": functions_info,
        "code_checks": code_checks,
        "doctypes_meta": doctypes_meta,
    }
    print(json.dumps(out, ensure_ascii=False, indent=2, default=str))
finally:
    frappe.destroy()
'''


def main() -> int:
    ev = assert_poc_isolation(require_site_ready=True, expected_company="POC Cosmetics Co")
    proc = subprocess.run(
        [
            "docker",
            "exec",
            EXPECTED_BACKEND_CONTAINER,
            "/home/frappe/frappe-bench/env/bin/python",
            "-c",
            _INSPECT_SCRIPT,
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"Source inspection failed: {(proc.stderr or proc.stdout)[-1000:]}")
    raw = proc.stdout
    data = json.loads(raw[raw.index("{"):])
    log_dir = POC_DIR / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    out_path = log_dir / "02_source_inspection.json"
    out_path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    print(
        f"[OK] Source inspection saved to {out_path} "
        f"(site={ev.site}, frappe={data['frappe_version']}, erpnext={data['erpnext_version']}, "
        f"bytes={out_path.stat().st_size})"
    )
    # In tóm tắt ngắn các phát hiện mã nguồn trọng yếu
    cc = data["code_checks"]
    print("pricing_rule_max_discount_fields:", cc["pricing_rule_max_discount_fields"])
    print("coupon_code_fields:", cc["coupon_code_fields"])
    print("so_allow_on_submit_fields:", cc["so_allow_on_submit_fields"])
    print("track_changes_by_doctype:", cc["track_changes_by_doctype"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
