"""SA-01.8 – Deep Source Audit + RETEST-01 (Update Items & SRE) + RETEST-07 (5-case SKU Deletion).

Chỉ chạy trên stack cô lập `erpnext-kiemthu` (http://127.0.0.1:8081, site `poc.kiemthu.local`)
qua chốt an toàn 5 lớp `assert_poc_isolation()`. Không ghi đè bất kỳ tệp SA-01.7 nào.
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from datetime import date
from pathlib import Path
from typing import Any

POC_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(POC_DIR))
sys.path.insert(0, str(POC_DIR / "tests_poc"))

from poc_safety import EXPECTED_BACKEND_CONTAINER  # noqa: E402
from poc_client import (  # noqa: E402
    COMPANY,
    PL_RETAIL,
    WH_MAIN,
    ErpPocClient,
    bootstrap_clients,
    extract_error_msg,
    set_stock_settings_poc,
)

RUN_TAG = str(int(time.time()))[-5:]


def run_deep_source_audit() -> dict[str, Any]:
    """Đọc trực tiếp mã nguồn ERPNext 15.120.0 liên quan đến Update Items, Bin, SLE, Stock Entry, Item.on_trash."""
    py = r'''
import json, os, re

def slice_file(rel, start, end):
    p = os.path.join("/home/frappe/frappe-bench/apps", rel)
    lines = open(p, encoding="utf-8").read().splitlines()
    return "\n".join(f"{i}: {lines[i-1]}" for i in range(max(1, start), min(len(lines), end)+1))

def grep_lines(rel, pattern):
    p = os.path.join("/home/frappe/frappe-bench/apps", rel)
    rx = re.compile(pattern)
    out = []
    for idx, ln in enumerate(open(p, encoding="utf-8"), 1):
        if rx.search(ln):
            out.append({"line": idx, "text": ln.rstrip()})
    return out

out = {
    "update_child_qty_rate_4150_4305": slice_file("erpnext/erpnext/controllers/accounts_controller.py", 4150, 4305),
    "bin_full_1_245": slice_file("erpnext/erpnext/stock/doctype/bin/bin.py", 1, 245),
    "sales_order_update_reserved_qty_530_575": slice_file("erpnext/erpnext/selling/doctype/sales_order/sales_order.py", 530, 575),
    "stock_ledger_update_bin_grep": grep_lines("erpnext/erpnext/stock/stock_ledger.py", r"def update_bin|update_stock|for_update|reserved_stock"),
    "stock_entry_sre_grep": grep_lines("erpnext/erpnext/stock/doctype/stock_entry/stock_entry.py", r"reserv|Stock Reservation|sre"),
    "item_on_trash_grep": grep_lines("erpnext/erpnext/stock/doctype/item/item.py", r"def on_trash|Item Price|Pricing Rule|Bin|Stock Ledger"),
}
# Lấy thêm thân hàm `update_bin` và `update_qty` trong bin.py / stock_ledger.py
for h in out["stock_ledger_update_bin_grep"]:
    if "def update_bin" in h["text"]:
        out["stock_ledger_update_bin_def"] = slice_file("erpnext/erpnext/stock/stock_ledger.py", h["line"], h["line"] + 45)
        break
for h in out["item_on_trash_grep"]:
    if "def on_trash" in h["text"]:
        out["item_on_trash_def"] = slice_file("erpnext/erpnext/stock/doctype/item/item.py", h["line"], h["line"] + 45)
        break
print(json.dumps(out, ensure_ascii=False))
'''
    proc = subprocess.run(
        ["docker", "exec", EXPECTED_BACKEND_CONTAINER, "/home/frappe/frappe-bench/env/bin/python", "-c", py],
        capture_output=True, text=True, check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"Source audit failed: {(proc.stderr or proc.stdout)[-800:]}")
    return json.loads(proc.stdout)


def _create_fresh_sku(admin: ErpPocClient, code: str, price: float | None = 200000, stock: int = 0) -> None:
    st, d, _ = admin.create_doc("Item", {
        "item_code": code,
        "item_name": f"Retest {code}",
        "item_group": "POC-CAT-SKINCARE",
        "brand": "POC-BRAND-BLANICA",
        "stock_uom": "Nos",
        "is_stock_item": 1,
        "is_sales_item": 1,
        "valuation_rate": 100000,
    })
    if st not in (200, 201):
        raise RuntimeError(f"Không tạo được SKU {code}: {st} {extract_error_msg(d)}")
    if price is not None:
        st_p, d_p, _ = admin.create_doc("Item Price", {
            "item_code": code, "price_list": PL_RETAIL, "price_list_rate": price,
            "currency": "VND", "selling": 1, "valid_from": "2026-01-01",
        })
        if st_p not in (200, 201):
            raise RuntimeError(f"Không tạo được Item Price cho {code}: {st_p} {extract_error_msg(d_p)}")
    if stock > 0:
        st_se, se, _ = admin.create_doc("Stock Entry", {
            "stock_entry_type": "Material Receipt",
            "company": COMPANY,
            "to_warehouse": WH_MAIN,
            "remarks": f"Init {code} qty={stock}",
            "items": [{"item_code": code, "qty": stock, "t_warehouse": WH_MAIN, "basic_rate": 100000}],
        })
        if st_se not in (200, 201):
            raise RuntimeError(f"Không tạo được Stock Entry cho {code}: {st_se} {extract_error_msg(se)}")
        st_sub, b_sub, _ = admin.submit_doc("Stock Entry", se["name"])
        if st_sub != 200:
            raise RuntimeError(f"Không submit được Stock Entry cho {code}: {st_sub} {extract_error_msg(b_sub)}")


def _snap_so_sre_bin(admin: ErpPocClient, so_name: str, skus: list[str]) -> dict[str, Any]:
    _, so_doc, _ = admin.get_doc("Sales Order", so_name)
    # Lấy TẤT CẢ SRE gắn với SO này (bao gồm cả Cancelled docstatus=2 để kiểm chứng SRE cũ có bị cancel không!)
    _, all_sres, _ = admin.list_docs(
        "Stock Reservation Entry",
        filters=[["voucher_no", "=", so_name]],
        fields=["name", "item_code", "voucher_detail_no", "voucher_qty", "reserved_qty", "delivered_qty", "status", "docstatus"],
        order_by="creation asc",
    )
    return {
        "so": {
            "name": so_name,
            "docstatus": so_doc.get("docstatus"),
            "status": so_doc.get("status"),
            "total": so_doc.get("total"),
            "discount_amount": so_doc.get("discount_amount"),
            "additional_discount_percentage": so_doc.get("additional_discount_percentage"),
            "grand_total": so_doc.get("grand_total"),
            "coupon_code": so_doc.get("coupon_code"),
            "items": [
                {
                    "name": it.get("name"),
                    "item_code": it.get("item_code"),
                    "qty": it.get("qty"),
                    "price_list_rate": it.get("price_list_rate"),
                    "rate": it.get("rate"),
                    "discount_amount": it.get("discount_amount"),
                    "discount_percentage": it.get("discount_percentage"),
                    "reserve_stock": it.get("reserve_stock"),
                    "stock_reserved_qty": it.get("stock_reserved_qty"),
                }
                for it in (so_doc.get("items") or [])
            ],
        },
        "all_sres_for_so": all_sres,
        "bins": {s: admin.get_bin_snapshot(s, WH_MAIN) for s in skus},
    }


def run_retest_01(admin: ErpPocClient) -> dict[str, Any]:
    """RETEST-01: Mâu thuẫn Update Items (`update_child_qty_rate`) và Stock Reservation Entry."""
    set_stock_settings_poc(admin, enable_stock_reservation=1, allow_partial_reservation=0, allow_negative_stock=0)
    sku_a = f"POC-RT01-A-{RUN_TAG}"
    sku_b = f"POC-RT01-B-{RUN_TAG}"
    _create_fresh_sku(admin, sku_a, price=350000, stock=10)
    _create_fresh_sku(admin, sku_b, price=250000, stock=10)

    td = date.today().isoformat()
    _, d_so, _ = admin.create_doc("Sales Order", {
        "customer": "POC-CUST-MAIN",
        "company": COMPANY,
        "po_no": f"POC-RT01-SO-{RUN_TAG}",
        "transaction_date": td,
        "delivery_date": td,
        "selling_price_list": PL_RETAIL,
        "set_warehouse": WH_MAIN,
        "reserve_stock": 1,
        "items": [{"item_code": sku_a, "qty": 2, "warehouse": WH_MAIN, "reserve_stock": 1}],
    })
    so_name = d_so["name"]
    admin.submit_doc("Sales Order", so_name)
    snap_init = _snap_so_sre_bin(admin, so_name, [sku_a, sku_b])
    row_a = snap_init["so"]["items"][0]

    # Case 1B: Tăng số lượng A từ 2 -> 4 VÀ thêm SKU B qty=1 (CHỈ gọi update_child_qty_rate, KHÔNG gọi thêm method SRE nào!)
    st_inc, b_inc, _ = admin.call_method("erpnext.controllers.accounts_controller.update_child_qty_rate", {
        "parent_doctype": "Sales Order",
        "parent_doctype_name": so_name,
        "child_docname": "items",
        "trans_items": json.dumps([
            {"docname": row_a["name"], "name": row_a["name"], "item_code": sku_a, "qty": 4, "rate": row_a["rate"], "uom": "Nos", "conversion_factor": 1, "delivery_date": td},
            {"item_code": sku_b, "qty": 1, "rate": 250000, "uom": "Nos", "conversion_factor": 1, "delivery_date": td},
        ]),
    })
    snap_after_inc_add = _snap_so_sre_bin(admin, so_name, [sku_a, sku_b])

    # Case 1C: Giảm số lượng A từ 4 -> 1 (vẫn giữ B qty=1)
    row_a2 = next(it for it in snap_after_inc_add["so"]["items"] if it["item_code"] == sku_a)
    row_b2 = next(it for it in snap_after_inc_add["so"]["items"] if it["item_code"] == sku_b)
    st_dec, b_dec, _ = admin.call_method("erpnext.controllers.accounts_controller.update_child_qty_rate", {
        "parent_doctype": "Sales Order",
        "parent_doctype_name": so_name,
        "child_docname": "items",
        "trans_items": json.dumps([
            {"docname": row_a2["name"], "name": row_a2["name"], "item_code": sku_a, "qty": 1, "rate": row_a2["rate"], "uom": "Nos", "conversion_factor": 1, "delivery_date": td},
            {"docname": row_b2["name"], "name": row_b2["name"], "item_code": sku_b, "qty": 1, "rate": row_b2["rate"], "uom": "Nos", "conversion_factor": 1, "delivery_date": td},
        ]),
    })
    snap_after_dec = _snap_so_sre_bin(admin, so_name, [sku_a, sku_b])

    # Case 1D: Xóa SKU B khỏi đơn (chỉ giữ lại A qty=1)
    row_a3 = next(it for it in snap_after_dec["so"]["items"] if it["item_code"] == sku_a)
    st_rem, b_rem, _ = admin.call_method("erpnext.controllers.accounts_controller.update_child_qty_rate", {
        "parent_doctype": "Sales Order",
        "parent_doctype_name": so_name,
        "child_docname": "items",
        "trans_items": json.dumps([
            {"docname": row_a3["name"], "name": row_a3["name"], "item_code": sku_a, "qty": 1, "rate": row_a3["rate"], "uom": "Nos", "conversion_factor": 1, "delivery_date": td},
        ]),
    })
    snap_after_rem = _snap_so_sre_bin(admin, so_name, [sku_a, sku_b])

    # Case 1E-1: Tăng vượt tồn khả dụng (A từ 1 -> 25 khi tồn chỉ là 10) với allow_partial_reservation=0
    row_a4 = next(it for it in snap_after_rem["so"]["items"] if it["item_code"] == sku_a)
    st_over_p0, b_over_p0, _ = admin.call_method("erpnext.controllers.accounts_controller.update_child_qty_rate", {
        "parent_doctype": "Sales Order",
        "parent_doctype_name": so_name,
        "child_docname": "items",
        "trans_items": json.dumps([
            {"docname": row_a4["name"], "name": row_a4["name"], "item_code": sku_a, "qty": 25, "rate": row_a4["rate"], "uom": "Nos", "conversion_factor": 1, "delivery_date": td},
        ]),
    })
    snap_after_over_p0 = _snap_so_sre_bin(admin, so_name, [sku_a, sku_b])

    # Case 1E-2: Tăng vượt tồn khả dụng (từ 25 -> 20 khi tồn là 10) với allow_partial_reservation=1
    set_stock_settings_poc(admin, enable_stock_reservation=1, allow_partial_reservation=1)
    row_a5 = next(it for it in snap_after_over_p0["so"]["items"] if it["item_code"] == sku_a)
    st_over_p1, b_over_p1, _ = admin.call_method("erpnext.controllers.accounts_controller.update_child_qty_rate", {
        "parent_doctype": "Sales Order",
        "parent_doctype_name": so_name,
        "child_docname": "items",
        "trans_items": json.dumps([
            {"docname": row_a5["name"], "name": row_a5["name"], "item_code": sku_a, "qty": 20, "rate": row_a5["rate"], "uom": "Nos", "conversion_factor": 1, "delivery_date": td},
        ]),
    })
    snap_after_over_p1 = _snap_so_sre_bin(admin, so_name, [sku_a, sku_b])
    admin.cancel_doc("Sales Order", so_name)

    # Case 1F: Kiểm tra tính lại giá và khuyến mãi (Transaction Pricing Rule min_amt=500,000 giảm 50,000 + Coupon 20%)
    set_stock_settings_poc(admin, enable_stock_reservation=1, allow_partial_reservation=0)
    _, prs, _ = admin.list_docs("Pricing Rule", fields=["name", "title"])
    pr_map = {r["title"]: r["name"] for r in prs}
    # Bật duy nhất POC-PR-AUTO-AMT50K (min_amt=500,000 -> giảm 50,000)
    for t, nm in pr_map.items():
        admin.update_doc("Pricing Rule", nm, {"disable": 0 if t == "POC-PR-AUTO-AMT50K" else 1})
    _, d_so_pr, _ = admin.create_doc("Sales Order", {
        "customer": "POC-CUST-MAIN", "company": COMPANY, "po_no": f"POC-RT01-PR-{RUN_TAG}",
        "transaction_date": td, "delivery_date": td, "selling_price_list": PL_RETAIL,
        "set_warehouse": WH_MAIN, "reserve_stock": 1,
        "items": [{"item_code": sku_a, "qty": 2, "warehouse": WH_MAIN, "reserve_stock": 1}],  # 700k >= 500k -> disc 50k -> 650k
    })
    so_pr = d_so_pr["name"]
    admin.submit_doc("Sales Order", so_pr)
    snap_pr_before = _snap_so_sre_bin(admin, so_pr, [sku_a])
    # Giảm qty từ 2 -> 1 (total còn 350,000 < min_amt 500,000!) xem ERPNext có gỡ giảm 50,000 hay giữ nguyên!
    row_pr = snap_pr_before["so"]["items"][0]
    st_pr_upd, b_pr_upd, _ = admin.call_method("erpnext.controllers.accounts_controller.update_child_qty_rate", {
        "parent_doctype": "Sales Order",
        "parent_doctype_name": so_pr,
        "child_docname": "items",
        "trans_items": json.dumps([
            {"docname": row_pr["name"], "name": row_pr["name"], "item_code": sku_a, "qty": 1, "rate": row_pr["rate"], "uom": "Nos", "conversion_factor": 1, "delivery_date": td},
        ]),
    })
    snap_pr_after = _snap_so_sre_bin(admin, so_pr, [sku_a])
    admin.cancel_doc("Sales Order", so_pr)

    # Case 1F-2: Thử Coupon % (20%) khi tăng qty từ 1 (350k -> 280k) lên 2 (700k -> xem có tự tính lại 20% = 140k -> 560k không!)
    for t, nm in pr_map.items():
        admin.update_doc("Pricing Rule", nm, {"disable": 0 if t == "POC-PR-COUPON-PCT20" else 1})
    _, d_so_cc, _ = admin.create_doc("Sales Order", {
        "customer": "POC-CUST-MAIN", "company": COMPANY, "po_no": f"POC-RT01-CC-{RUN_TAG}",
        "transaction_date": td, "delivery_date": td, "selling_price_list": PL_RETAIL,
        "set_warehouse": WH_MAIN, "reserve_stock": 1, "coupon_code": "POC-VOUCHER-LIMIT5",
        "items": [{"item_code": sku_a, "qty": 1, "warehouse": WH_MAIN, "reserve_stock": 1}],
    })
    so_cc = d_so_cc["name"]
    admin.submit_doc("Sales Order", so_cc)
    snap_cc_before = _snap_so_sre_bin(admin, so_cc, [sku_a])
    row_cc = snap_cc_before["so"]["items"][0]
    st_cc_upd, b_cc_upd, _ = admin.call_method("erpnext.controllers.accounts_controller.update_child_qty_rate", {
        "parent_doctype": "Sales Order",
        "parent_doctype_name": so_cc,
        "child_docname": "items",
        "trans_items": json.dumps([
            {"docname": row_cc["name"], "name": row_cc["name"], "item_code": sku_a, "qty": 2, "rate": row_cc["rate"], "uom": "Nos", "conversion_factor": 1, "delivery_date": td},
        ]),
    })
    snap_cc_after = _snap_so_sre_bin(admin, so_cc, [sku_a])
    admin.cancel_doc("Sales Order", so_cc)

    return {
        "retest_id": "RETEST-01",
        "skus": [sku_a, sku_b],
        "case_1a_initial_submit": snap_init,
        "case_1b_inc_2_to_4_and_add_b": {
            "http_status": st_inc, "msg": extract_error_msg(b_inc), "snapshot": snap_after_inc_add,
        },
        "case_1c_dec_4_to_1": {
            "http_status": st_dec, "msg": extract_error_msg(b_dec), "snapshot": snap_after_dec,
        },
        "case_1d_remove_sku_b": {
            "http_status": st_rem, "msg": extract_error_msg(b_rem), "snapshot": snap_after_rem,
        },
        "case_1e1_over_stock_partial_off": {
            "http_status": st_over_p0, "msg": extract_error_msg(b_over_p0), "snapshot": snap_after_over_p0,
        },
        "case_1e2_over_stock_partial_on": {
            "http_status": st_over_p1, "msg": extract_error_msg(b_over_p1), "snapshot": snap_after_over_p1,
        },
        "case_1f1_auto_tx_rule_below_min_amt": {
            "before": snap_pr_before["so"], "http_status": st_pr_upd, "after": snap_pr_after["so"],
        },
        "case_1f2_coupon_pct_recalc_on_qty_inc": {
            "before": snap_cc_before["so"], "http_status": st_cc_upd, "after": snap_cc_after["so"],
        },
    }


def run_retest_07(admin: ErpPocClient) -> dict[str, Any]:
    """RETEST-07: Kiểm chứng xóa SKU trên 5 SKU hoàn toàn độc lập."""
    td = date.today().isoformat()
    cases: dict[str, Any] = {}

    # 1. SKU sạch không liên kết nào
    s1 = f"POC-RT07-CLEAN-{RUN_TAG}"
    _create_fresh_sku(admin, s1, price=None, stock=0)
    st, body, _ = admin.delete(f"/api/resource/Item/{s1}")
    cases["1_clean_no_links"] = {"sku": s1, "delete_http": st, "msg": extract_error_msg(body)}

    # 2. SKU chỉ có Item Price
    s2 = f"POC-RT07-PRICE-{RUN_TAG}"
    _create_fresh_sku(admin, s2, price=150000, stock=0)
    st, body, _ = admin.delete(f"/api/resource/Item/{s2}")
    _, ip_left, _ = admin.list_docs("Item Price", filters=[["item_code", "=", s2]], fields=["name"])
    cases["2_item_price_only"] = {"sku": s2, "delete_http": st, "msg": extract_error_msg(body), "item_prices_remaining": len(ip_left)}

    # 3. SKU chỉ có Pricing Rule (không Item Price, không SO, không SLE)
    s3 = f"POC-RT07-PRULE-{RUN_TAG}"
    _create_fresh_sku(admin, s3, price=None, stock=0)
    _, pr_doc, _ = admin.create_doc("Pricing Rule", {
        "title": f"PR-{s3}", "apply_on": "Item Code", "price_or_product_discount": "Price",
        "selling": 1, "company": COMPANY, "currency": "VND",
        "rate_or_discount": "Discount Percentage", "discount_percentage": 5,
        "disable": 1, "items": [{"item_code": s3}],
    })
    st, body, _ = admin.delete(f"/api/resource/Item/{s3}")
    cases["3_pricing_rule_only"] = {
        "sku": s3, "pricing_rule": pr_doc.get("name"), "delete_http": st, "msg": extract_error_msg(body),
    }

    # 4a. SKU chỉ có Sales Order Draft (không SLE, không Pricing Rule)
    s4a = f"POC-RT07-SODRAFT-{RUN_TAG}"
    _create_fresh_sku(admin, s4a, price=150000, stock=0)
    _, so_d, _ = admin.create_doc("Sales Order", {
        "customer": "POC-CUST-MAIN", "company": COMPANY, "po_no": f"PO-{s4a}",
        "transaction_date": td, "delivery_date": td, "selling_price_list": PL_RETAIL,
        "set_warehouse": WH_MAIN, "items": [{"item_code": s4a, "qty": 1, "warehouse": WH_MAIN}],
    })
    st, body, _ = admin.delete(f"/api/resource/Item/{s4a}")
    cases["4a_so_draft_only_no_sle"] = {
        "sku": s4a, "sales_order": so_d.get("name"), "so_docstatus": 0, "delete_http": st, "msg": extract_error_msg(body),
    }
    admin.delete(f"/api/resource/Sales Order/{so_d['name']}")

    # 4b. SKU chỉ có Sales Order Submitted (không SLE, không Pricing Rule)
    s4b = f"POC-RT07-SOSUB-{RUN_TAG}"
    _create_fresh_sku(admin, s4b, price=150000, stock=0)
    set_stock_settings_poc(admin, enable_stock_reservation=0)
    _, so_s, _ = admin.create_doc("Sales Order", {
        "customer": "POC-CUST-MAIN", "company": COMPANY, "po_no": f"PO-{s4b}",
        "transaction_date": td, "delivery_date": td, "selling_price_list": PL_RETAIL,
        "set_warehouse": WH_MAIN, "items": [{"item_code": s4b, "qty": 1, "warehouse": WH_MAIN}],
    })
    admin.submit_doc("Sales Order", so_s["name"])
    st, body, _ = admin.delete(f"/api/resource/Item/{s4b}")
    cases["4b_so_submitted_only_no_sle"] = {
        "sku": s4b, "sales_order": so_s.get("name"), "so_docstatus": 1, "delete_http": st, "msg": extract_error_msg(body),
    }
    admin.cancel_doc("Sales Order", so_s["name"])

    # 5. SKU chỉ có SLE (Stock Entry Material Receipt), KHÔNG có Pricing Rule, KHÔNG có Sales Order
    s5 = f"POC-RT07-SLE-{RUN_TAG}"
    _create_fresh_sku(admin, s5, price=None, stock=5)
    _, sle_rows, _ = admin.list_docs("Stock Ledger Entry", filters=[["item_code", "=", s5]], fields=["name", "voucher_type", "voucher_no"])
    st, body, _ = admin.delete(f"/api/resource/Item/{s5}")
    cases["5_sle_only_no_pr_no_so"] = {
        "sku": s5, "sle_count": len(sle_rows), "delete_http": st, "msg": extract_error_msg(body),
    }

    return {"retest_id": "RETEST-07", "cases": cases}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--tokens", required=True)
    args = parser.parse_args()
    admin, _ = bootstrap_clients(Path(args.tokens))
    src = run_deep_source_audit()
    (POC_DIR / "logs" / "08_retest_source_deep.json").write_text(json.dumps(src, ensure_ascii=False, indent=2), encoding="utf-8")
    rt01 = run_retest_01(admin)
    rt07 = run_retest_07(admin)
    out = {"retest_01": rt01, "retest_07": rt07}
    out_path = POC_DIR / "logs" / "08_retest_01_07.json"
    out_path.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[OK] Saved {out_path}")
    print("RETEST-01 1B (2->4 + B=1) active SREs:", [(s["item_code"], s["reserved_qty"], s["docstatus"], s["voucher_detail_no"]) for s in rt01["case_1b_inc_2_to_4_and_add_b"]["snapshot"]["all_sres_for_so"]])
    print("RETEST-01 1C (4->1) active SREs:", [(s["item_code"], s["reserved_qty"], s["docstatus"], s["status"]) for s in rt01["case_1c_dec_4_to_1"]["snapshot"]["all_sres_for_so"]])
    print("RETEST-01 1D (remove B) active SREs:", [(s["item_code"], s["reserved_qty"], s["docstatus"], s["status"]) for s in rt01["case_1d_remove_sku_b"]["snapshot"]["all_sres_for_so"]])
    print("RETEST-01 1E1 (over stock p=0):", rt01["case_1e1_over_stock_partial_off"]["http_status"], "items:", [(i["item_code"], i["qty"], i["stock_reserved_qty"]) for i in rt01["case_1e1_over_stock_partial_off"]["snapshot"]["so"]["items"]])
    print("RETEST-01 1E2 (over stock p=1):", rt01["case_1e2_over_stock_partial_on"]["http_status"], "items:", [(i["item_code"], i["qty"], i["stock_reserved_qty"]) for i in rt01["case_1e2_over_stock_partial_on"]["snapshot"]["so"]["items"]])
    print("RETEST-01 1F1 (auto tx rule):", "before_disc=", rt01["case_1f1_auto_tx_rule_below_min_amt"]["before"]["discount_amount"], "after_disc=", rt01["case_1f1_auto_tx_rule_below_min_amt"]["after"]["discount_amount"])
    print("RETEST-01 1F2 (coupon 20%):", "before=", (rt01["case_1f2_coupon_pct_recalc_on_qty_inc"]["before"]["discount_amount"], rt01["case_1f2_coupon_pct_recalc_on_qty_inc"]["before"]["grand_total"]), "after=", (rt01["case_1f2_coupon_pct_recalc_on_qty_inc"]["after"]["discount_amount"], rt01["case_1f2_coupon_pct_recalc_on_qty_inc"]["after"]["grand_total"]))
    print("RETEST-07 cases:")
    for k, v in rt07["cases"].items():
        print(f"  {k}: HTTP {v['delete_http']} | {v['msg'][:120]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
