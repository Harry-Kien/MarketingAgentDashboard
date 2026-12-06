"""SA-01.8 – Cài đặt custom app PoC tối thiểu `poc_tx_ext` (chỉ trong sandbox `erpnext-kiemthu`)
và chạy RETEST-04 (Transaction wrapper & rollback) + RETEST-06 (Báo giá in-memory không lưu DB).

- KHÔNG sửa bất kỳ dòng mã lõi nào của `apps/erpnext` hay `apps/frappe`.
- Đi qua chốt an toàn 5 lớp `assert_poc_isolation()`.
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path
from typing import Any

POC_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(POC_DIR))
sys.path.insert(0, str(POC_DIR / "tests_poc"))

from poc_safety import EXPECTED_BACKEND_CONTAINER, assert_poc_isolation  # noqa: E402
from poc_client import (  # noqa: E402
    COMPANY,
    PL_RETAIL,
    WH_MAIN,
    ErpPocClient,
    bootstrap_clients,
    container_python,
    extract_error_msg,
    set_stock_settings_poc,
)

RUN_TAG = str(int(time.time()))[-5:]


def _install_sandbox_poc_app() -> dict[str, Any]:
    """Cài app `poc_tx_ext` (1 file API, 0 hooks, 0 sửa core) chỉ trong `erpnext-kiemthu-backend`."""
    api_src = (Path(__file__).resolve().parent / "poc_tx_ext_api.py").read_text(encoding="utf-8")
    loc_count = len([ln for ln in api_src.splitlines() if ln.strip() and not ln.strip().startswith("#")])

    setup_py = r'''
import json, os, subprocess, sys
api_src = sys.stdin.read()
app_root = "/home/frappe/frappe-bench/apps/poc_tx_ext"
pkg_dir = os.path.join(app_root, "poc_tx_ext")
os.makedirs(pkg_dir, exist_ok=True)

open(os.path.join(app_root, "pyproject.toml"), "w", encoding="utf-8").write(
    "[project]\nname = 'poc_tx_ext'\nversion = '0.0.1'\n[build-system]\nrequires = ['setuptools']\nbuild-backend = 'setuptools.build_meta'\n"
)
open(os.path.join(pkg_dir, "__init__.py"), "w", encoding="utf-8").write("__version__ = '0.0.1'\n")
open(os.path.join(pkg_dir, "hooks.py"), "w", encoding="utf-8").write(
    "app_name = 'poc_tx_ext'\napp_title = 'POC TX Ext'\napp_publisher = 'POC'\napp_description = 'Sandbox PoC'\napp_email = 'poc@example.invalid'\napp_license = 'MIT'\n"
)
open(os.path.join(pkg_dir, "modules.txt"), "w", encoding="utf-8").write("POC TX Ext\n")
open(os.path.join(pkg_dir, "api.py"), "w", encoding="utf-8").write(api_src)

# Cài editable vào venv container (không đụng core apps/erpnext hay apps/frappe)
subprocess.run(["/home/frappe/frappe-bench/env/bin/pip", "install", "--no-deps", "--no-build-isolation", "-e", app_root], check=True, capture_output=True)

apps_txt = "/home/frappe/frappe-bench/sites/apps.txt"
lines = [l.strip() for l in open(apps_txt).read().splitlines() if l.strip()]
if "poc_tx_ext" not in lines:
    lines.append("poc_tx_ext")
    open(apps_txt, "w").write("\n".join(lines) + "\n")

# Đăng ký app trên site poc.kiemthu.local bằng hàm chuẩn Frappe `add_to_installed_apps`
reg_code = """
import json, os, frappe, poc_tx_ext.api
from frappe.installer import add_to_installed_apps
os.chdir('/home/frappe/frappe-bench/sites')
frappe.init(site='poc.kiemthu.local'); frappe.connect()
if 'poc_tx_ext' not in frappe.get_installed_apps():
    add_to_installed_apps('poc_tx_ext')
frappe.db.commit()
frappe.clear_cache()
installed = frappe.get_installed_apps()
assert 'poc_tx_ext' in installed, f'Failed to register poc_tx_ext: {installed}'
frappe.destroy()
print(json.dumps({'installed_apps': installed}))
"""
out = subprocess.run(["/home/frappe/frappe-bench/env/bin/python", "-c", reg_code], check=True, capture_output=True, text=True)
print(out.stdout.strip())
'''
    proc = subprocess.run(
        ["docker", "exec", "-i", EXPECTED_BACKEND_CONTAINER, "/home/frappe/frappe-bench/env/bin/python", "-c", setup_py],
        input=api_src, capture_output=True, text=True, check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"Install poc_tx_ext failed: {(proc.stderr or proc.stdout)[-800:]}")
    # Restart ONLY erpnext-kiemthu-backend để gunicorn workers nạp module mới
    r_res = subprocess.run(["docker", "restart", EXPECTED_BACKEND_CONTAINER], capture_output=True, text=True, check=False)
    if r_res.returncode != 0:
        raise RuntimeError(f"Restart backend failed: {r_res.stderr}")
    time.sleep(4.0)
    return {
        "app_name": "poc_tx_ext",
        "files_created": ["pyproject.toml", "poc_tx_ext/__init__.py", "poc_tx_ext/hooks.py", "poc_tx_ext/api.py"],
        "hooks_added": 0,
        "whitelisted_methods": ["poc_tx_ext.api.atomic_confirm_sales_order", "poc_tx_ext.api.stateless_quote"],
        "api_non_comment_loc": loc_count,
        "core_erpnext_modified": False,
        "core_frappe_modified": False,
    }


def _fresh_sku(admin: ErpPocClient, code: str, qty: int, price: float = 200000) -> None:
    admin.create_doc("Item", {
        "item_code": code, "item_name": f"RT04 {code}",
        "item_group": "POC-CAT-SKINCARE", "brand": "POC-BRAND-BLANICA",
        "stock_uom": "Nos", "is_stock_item": 1, "is_sales_item": 1, "valuation_rate": 100000,
    })
    admin.create_doc("Item Price", {
        "item_code": code, "price_list": PL_RETAIL, "price_list_rate": price,
        "currency": "VND", "selling": 1, "valid_from": "2026-01-01",
    })
    if qty > 0:
        _, se, _ = admin.create_doc("Stock Entry", {
            "stock_entry_type": "Material Receipt", "company": COMPANY, "to_warehouse": WH_MAIN,
            "items": [{"item_code": code, "qty": qty, "t_warehouse": WH_MAIN, "basic_rate": 100000}],
        })
        admin.submit_doc("Stock Entry", se["name"])


def _reset_coupon(name: str, max_use: int, used: int = 0) -> None:
    container_python(
        "\n".join([
            "import os, sys, json, frappe",
            "p = json.loads(sys.stdin.read())",
            "os.chdir('/home/frappe/frappe-bench/sites')",
            "frappe.init(site='poc.kiemthu.local'); frappe.connect()",
            "frappe.db.set_value('Coupon Code', p['name'], {'maximum_use': p['max_use'], 'used': p['used']})",
            "frappe.db.commit(); frappe.destroy()",
        ]),
        {"name": name, "max_use": max_use, "used": used},
    )


def _draft_so(admin: ErpPocClient, po_no: str, items: list[dict[str, Any]], *, customer: str = "POC-CUST-MAIN", coupon: str | None = None) -> str:
    td = date.today().isoformat()
    p: dict[str, Any] = {
        "customer": customer, "company": COMPANY, "po_no": po_no,
        "transaction_date": td, "delivery_date": td,
        "selling_price_list": PL_RETAIL, "set_warehouse": WH_MAIN,
        "reserve_stock": 1,
        "items": [{"warehouse": WH_MAIN, "reserve_stock": 1, **it} for it in items],
    }
    if coupon:
        p["coupon_code"] = coupon
    st, d, _ = admin.create_doc("Sales Order", p)
    if st not in (200, 201):
        raise RuntimeError(f"Draft SO {po_no} failed: {st} {extract_error_msg(d)}")
    return d["name"]


def run_retest_04(admin: ErpPocClient) -> dict[str, Any]:
    set_stock_settings_poc(admin, enable_stock_reservation=1, allow_partial_reservation=0, allow_negative_stock=0)
    _, prs, _ = admin.list_docs("Pricing Rule", fields=["name", "title"])
    pr_map = {r["title"]: r["name"] for r in prs}
    for t, nm in pr_map.items():
        admin.update_doc("Pricing Rule", nm, {"disable": 0 if t == "POC-PR-COUPON-PCT20" else 1})

    sku_ok = f"POC-RT04-OK-{RUN_TAG}"
    sku_part = f"POC-RT04-PART-{RUN_TAG}"
    sku_oos = f"POC-RT04-OOS-{RUN_TAG}"
    _fresh_sku(admin, sku_ok, qty=10, price=350000)
    _fresh_sku(admin, sku_part, qty=2, price=250000)
    _fresh_sku(admin, sku_oos, qty=0, price=180000)

    cases: dict[str, Any] = {}

    # 4.1: Tất cả SKU đủ hàng
    so1 = _draft_so(admin, f"RT04-1-{RUN_TAG}", [{"item_code": sku_ok, "qty": 2}, {"item_code": sku_part, "qty": 1}])
    st1, b1, _ = admin.call_method("poc_tx_ext.api.atomic_confirm_sales_order", {"so_name": so1, "lock_bin": 1})
    cases["1_all_skus_sufficient"] = {
        "http": st1, "resp": b1.get("message") if st1 == 200 else extract_error_msg(b1),
        "so_docstatus": admin.get_doc("Sales Order", so1)[1].get("docstatus"),
        "sre_ok": admin.get_sre_snapshot(sku_ok, so1),
        "sre_part": admin.get_sre_snapshot(sku_part, so1),
        "bin_ok": admin.get_bin_snapshot(sku_ok, WH_MAIN),
        "bin_part": admin.get_bin_snapshot(sku_part, WH_MAIN),
    }
    admin.cancel_doc("Sales Order", so1)

    # 4.2: Một SKU hết hàng -> verify FULL ROLLBACK!
    bin_ok_pre = admin.get_bin_snapshot(sku_ok, WH_MAIN)
    so2 = _draft_so(admin, f"RT04-2-{RUN_TAG}", [{"item_code": sku_ok, "qty": 2}, {"item_code": sku_oos, "qty": 1}])
    st2, b2, _ = admin.call_method("poc_tx_ext.api.atomic_confirm_sales_order", {"so_name": so2, "lock_bin": 1})
    cases["2_one_sku_oos_rollback"] = {
        "http": st2, "err": extract_error_msg(b2),
        "so_docstatus_after": admin.get_doc("Sales Order", so2)[1].get("docstatus"),
        "sre_ok_after": admin.get_sre_snapshot(sku_ok, so2),
        "sre_oos_after": admin.get_sre_snapshot(sku_oos, so2),
        "bin_ok_before": bin_ok_pre,
        "bin_ok_after": admin.get_bin_snapshot(sku_ok, WH_MAIN),
    }
    admin.delete(f"/api/resource/Sales Order/{so2}")

    # 4.3: Nhiều SKU nhưng 1 SKU chỉ đủ một phần (sku_part chỉ có 2, đặt 5) -> FULL ROLLBACK!
    bin_ok_pre3 = admin.get_bin_snapshot(sku_ok, WH_MAIN)
    bin_part_pre3 = admin.get_bin_snapshot(sku_part, WH_MAIN)
    so3 = _draft_so(admin, f"RT04-3-{RUN_TAG}", [{"item_code": sku_ok, "qty": 2}, {"item_code": sku_part, "qty": 5}])
    st3, b3, _ = admin.call_method("poc_tx_ext.api.atomic_confirm_sales_order", {"so_name": so3, "lock_bin": 1})
    cases["3_multi_sku_partial_only_rollback"] = {
        "http": st3, "err": extract_error_msg(b3),
        "so_docstatus_after": admin.get_doc("Sales Order", so3)[1].get("docstatus"),
        "sre_ok_after": admin.get_sre_snapshot(sku_ok, so3),
        "sre_part_after": admin.get_sre_snapshot(sku_part, so3),
        "bin_ok_unchanged": admin.get_bin_snapshot(sku_ok, WH_MAIN) == bin_ok_pre3,
        "bin_part_unchanged": admin.get_bin_snapshot(sku_part, WH_MAIN) == bin_part_pre3,
    }
    admin.delete(f"/api/resource/Sales Order/{so3}")

    # 4.4: Voucher hợp lệ nhưng tồn không đủ -> FULL ROLLBACK cả SO, SRE, Bin VÀ Coupon.used!
    _reset_coupon("POC-VOUCHER-LIMIT5", 5, 0)
    so4 = _draft_so(admin, f"RT04-4-{RUN_TAG}", [{"item_code": sku_ok, "qty": 2}, {"item_code": sku_oos, "qty": 1}], coupon="POC-VOUCHER-LIMIT5")
    st4, b4, _ = admin.call_method("poc_tx_ext.api.atomic_confirm_sales_order", {"so_name": so4, "lock_bin": 1})
    _, cc4_after, _ = admin.get_doc("Coupon Code", "POC-VOUCHER-LIMIT5")
    cases["4_valid_voucher_insufficient_stock_rollback"] = {
        "http": st4, "err": extract_error_msg(b4),
        "so_docstatus_after": admin.get_doc("Sales Order", so4)[1].get("docstatus"),
        "sre_ok_after": admin.get_sre_snapshot(sku_ok, so4),
        "coupon_used_after": int(cc4_after.get("used") or 0),
        "bin_ok_after": admin.get_bin_snapshot(sku_ok, WH_MAIN),
    }
    admin.delete(f"/api/resource/Sales Order/{so4}")

    # 4.5: Voucher hết lượt nhưng tồn đủ -> FULL ROLLBACK!
    _reset_coupon("POC-VOUCHER-LAST1", 1, 0)
    so5 = _draft_so(admin, f"RT04-5-{RUN_TAG}", [{"item_code": sku_ok, "qty": 2}], coupon="POC-VOUCHER-LAST1")
    _reset_coupon("POC-VOUCHER-LAST1", 1, 1)  # hết lượt trước khi xác nhận
    st5, b5, _ = admin.call_method("poc_tx_ext.api.atomic_confirm_sales_order", {"so_name": so5, "lock_bin": 1})
    cases["5_exhausted_voucher_sufficient_stock_rollback"] = {
        "http": st5, "err": extract_error_msg(b5),
        "so_docstatus_after": admin.get_doc("Sales Order", so5)[1].get("docstatus"),
        "sre_ok_after": admin.get_sre_snapshot(sku_ok, so5),
        "bin_ok_after": admin.get_bin_snapshot(sku_ok, WH_MAIN),
    }
    admin.delete(f"/api/resource/Sales Order/{so5}")
    _reset_coupon("POC-VOUCHER-LAST1", 1, 0)

    # 4.6a0: Thử nghiệm đối chứng 5 vòng `lock_bin=1, fresh_snapshot=0` (khóa sau khi đã mở read-view REPEATABLE READ!)
    r6a0_one_ok, r6a0_both_ok, r6a0_bin_mismatch = 0, 0, 0
    for i in range(1, 6):
        code = f"POC-RT04-C6A0-{RUN_TAG}-R{i:02d}"
        _fresh_sku(admin, code, qty=1)
        so_a = _draft_so(admin, f"PO-{code}-A", [{"item_code": code, "qty": 1}], customer="POC-CUST-MAIN")
        so_b = _draft_so(admin, f"PO-{code}-B", [{"item_code": code, "qty": 1}], customer="POC-CUST-B")
        bar = threading.Barrier(2)

        def _conf0(nm: str, _b: threading.Barrier = bar) -> dict[str, Any]:
            _b.wait()
            st, body, _ = admin.call_method("poc_tx_ext.api.atomic_confirm_sales_order", {"so_name": nm, "lock_bin": 1, "fresh_snapshot": 0})
            return {"http": st, "err": "" if st == 200 else extract_error_msg(body)[:120]}

        with ThreadPoolExecutor(max_workers=2) as pool:
            list(pool.map(_conf0, [so_a, so_b]))
        ds_a = int(admin.get_doc("Sales Order", so_a)[1].get("docstatus") or 0)
        ds_b = int(admin.get_doc("Sales Order", so_b)[1].get("docstatus") or 0)
        cnt = (1 if ds_a == 1 else 0) + (1 if ds_b == 1 else 0)
        b_end = admin.get_bin_snapshot(code, WH_MAIN)
        sre_end = admin.get_sre_snapshot(code)
        if cnt == 1:
            r6a0_one_ok += 1
        elif cnt == 2:
            r6a0_both_ok += 1
        if b_end["reserved_qty"] != float(cnt) or b_end["reserved_stock"] != sum(float(s["reserved_qty"]) for s in sre_end):
            r6a0_bin_mismatch += 1

    cases["6a0_control_naive_lock_stale_repeatable_read_5rounds"] = {
        "rounds": 5, "one_succeeded_exact": r6a0_one_ok,
        "both_succeeded_overcommit": r6a0_both_ok, "bin_mismatch_rounds": r6a0_bin_mismatch,
        "note": "Chứng minh nếu đặt SELECT FOR UPDATE SAU khi Frappe đã mở consistent-read snapshot (REPEATABLE READ), Tx đến sau vẫn đọc snapshot cũ.",
    }

    # 4.6a: 20 vòng đồng thời 2 yêu cầu gọi `atomic_confirm_sales_order(lock_bin=1, fresh_snapshot=1)` trên 20 SKU mới (qty=1)
    r6a_one_ok, r6a_both_ok, r6a_both_fail, r6a_bin_mismatch, r6a_excs = 0, 0, 0, 0, {}
    for i in range(1, 21):
        code = f"POC-RT04-C6A-{RUN_TAG}-R{i:02d}"
        _fresh_sku(admin, code, qty=1)
        so_a = _draft_so(admin, f"PO-{code}-A", [{"item_code": code, "qty": 1}], customer="POC-CUST-MAIN")
        so_b = _draft_so(admin, f"PO-{code}-B", [{"item_code": code, "qty": 1}], customer="POC-CUST-B")
        bar = threading.Barrier(2)

        def _conf(nm: str, _b: threading.Barrier = bar) -> dict[str, Any]:
            _b.wait()
            st, body, _ = admin.call_method("poc_tx_ext.api.atomic_confirm_sales_order", {"so_name": nm, "lock_bin": 1, "fresh_snapshot": 1})
            return {"http": st, "err": "" if st == 200 else extract_error_msg(body)[:120]}

        with ThreadPoolExecutor(max_workers=2) as pool:
            res = list(pool.map(_conf, [so_a, so_b]))
        ds_a = int(admin.get_doc("Sales Order", so_a)[1].get("docstatus") or 0)
        ds_b = int(admin.get_doc("Sales Order", so_b)[1].get("docstatus") or 0)
        cnt = (1 if ds_a == 1 else 0) + (1 if ds_b == 1 else 0)
        b_end = admin.get_bin_snapshot(code, WH_MAIN)
        sre_end = admin.get_sre_snapshot(code)
        if cnt == 1:
            r6a_one_ok += 1
        elif cnt == 2:
            r6a_both_ok += 1
        else:
            r6a_both_fail += 1
        if b_end["reserved_qty"] != float(cnt) or b_end["reserved_stock"] != sum(float(s["reserved_qty"]) for s in sre_end):
            r6a_bin_mismatch += 1
        for r in res:
            if r["err"]:
                key = "InsufficientStockRollback" if "Không giữ đủ 100%" in r["err"] else r["err"][:60]
                r6a_excs[key] = r6a_excs.get(key, 0) + 1

    cases["6a_concurrent_2_atomic_confirms_with_bin_lock_20rounds"] = {
        "rounds": 20, "one_succeeded_exact": r6a_one_ok,
        "both_succeeded_overcommit": r6a_both_ok, "both_failed": r6a_both_fail,
        "bin_mismatch_rounds": r6a_bin_mismatch, "exceptions": r6a_excs,
    }

    # 4.6b: Kiểm chứng giới hạn khóa — 10 vòng `atomic_confirm_sales_order(lock_bin=1)` ĐỒNG THỜI với
    # `Stock Entry (Material Issue)` CHUẨN (không khóa `tabBin FOR UPDATE`!) trên 10 SKU mới (qty=1)
    r6b_both_commit, r6b_se_blocked, r6b_so_blocked, r6b_bin_ne_sle = 0, 0, 0, 0
    for i in range(1, 11):
        code = f"POC-RT04-C6B-{RUN_TAG}-R{i:02d}"
        _fresh_sku(admin, code, qty=1)
        so_nm = _draft_so(admin, f"PO-{code}-SO", [{"item_code": code, "qty": 1}])
        _, d_se, _ = admin.create_doc("Stock Entry", {
            "stock_entry_type": "Material Issue", "company": COMPANY, "from_warehouse": WH_MAIN,
            "items": [{"item_code": code, "qty": 1, "s_warehouse": WH_MAIN}],
        })
        se_nm = d_se["name"]
        bar = threading.Barrier(2)

        def _do_atomic(_b: threading.Barrier = bar, _nm: str = so_nm) -> int:
            _b.wait()
            return admin.call_method("poc_tx_ext.api.atomic_confirm_sales_order", {"so_name": _nm, "lock_bin": 1})[0]

        def _do_issue(_b: threading.Barrier = bar, _nm: str = se_nm) -> int:
            _b.wait()
            return admin.submit_doc("Stock Entry", _nm)[0]

        with ThreadPoolExecutor(max_workers=2) as pool:
            f1 = pool.submit(_do_atomic)
            f2 = pool.submit(_do_issue)
            f1.result(), f2.result()

        ds_so = int(admin.get_doc("Sales Order", so_nm)[1].get("docstatus") or 0)
        ds_se = int(admin.get_doc("Stock Entry", se_nm)[1].get("docstatus") or 0)
        b_end = admin.get_bin_snapshot(code, WH_MAIN)
        sle_end = admin.get_sle_summary(code, WH_MAIN)
        sle_q = float(sle_end["latest"][0]["qty_after_transaction"]) if sle_end["latest"] else None
        if ds_so == 1 and ds_se == 1:
            r6b_both_commit += 1
        elif ds_se == 0:
            r6b_se_blocked += 1
        elif ds_so == 0:
            r6b_so_blocked += 1
        if sle_q is not None and b_end["actual_qty"] != sle_q:
            r6b_bin_ne_sle += 1

    cases["6b_atomic_confirm_vs_unlocked_material_issue_10rounds"] = {
        "rounds": 10, "both_committed_inconsistent": r6b_both_commit,
        "se_blocked": r6b_se_blocked, "so_blocked": r6b_so_blocked,
        "bin_actual_ne_sle_rounds": r6b_bin_ne_sle,
        "finding": "Kiểm chứng thực tế liệu SELECT FOR UPDATE chỉ ở một đường ghi có đủ bảo vệ khi đường ghi khác (Material Issue chuẩn) không cùng khóa hay không.",
    }

    return {"retest_id": "RETEST-04", "cases": cases}


def run_retest_06(admin: ErpPocClient) -> dict[str, Any]:
    """RETEST-06: Báo giá trước khi lưu chứng từ qua in-memory Sales Order & Quotation."""
    _, prs, _ = admin.list_docs("Pricing Rule", fields=["name", "title"])
    pr_map = {r["title"]: r["name"] for r in prs}
    # Bật cả Item rule (10% trên Serum) + Coupon rule (20%) để quan sát rõ sự khác biệt ignore_pricing_rule=0 vs =1
    for t, nm in pr_map.items():
        admin.update_doc("Pricing Rule", nm, {"disable": 0 if t in ("POC-PR-AUTO-PCT10", "POC-PR-COUPON-PCT20") else 1})
    _reset_coupon("POC-VOUCHER-LIMIT5", 5, 0)
    td = date.today().isoformat()

    so_cnt_before = len(admin.list_docs("Sales Order", fields=["name"])[1])
    qt_cnt_before = len(admin.list_docs("Quotation", fields=["name"])[1])

    # 6.1: In-memory Sales Order với Pricing Rule chuẩn (ignore_pricing_rule=0) + Coupon hợp lệ
    st1, b1, _ = admin.call_method("poc_tx_ext.api.stateless_quote", {
        "payload": json.dumps({
            "doctype": "Sales Order", "company": COMPANY, "customer": "POC-CUST-MAIN",
            "transaction_date": td, "selling_price_list": PL_RETAIL, "set_warehouse": WH_MAIN,
            "coupon_code": "POC-VOUCHER-LIMIT5", "ignore_pricing_rule": 0,
            "items": [{"item_code": "POC-SKU-SERUM-30ML", "qty": 2, "warehouse": WH_MAIN}],
        })
    })
    # 6.2: In-memory Quotation với Pricing Rule chuẩn + Coupon hết hạn (kiểm tra báo lỗi coupon mà không lưu!)
    st2, b2, _ = admin.call_method("poc_tx_ext.api.stateless_quote", {
        "payload": json.dumps({
            "doctype": "Quotation", "company": COMPANY, "customer": "POC-CUST-MAIN",
            "transaction_date": td, "selling_price_list": PL_RETAIL,
            "coupon_code": "POC-VOUCHER-EXPIRED", "ignore_pricing_rule": 0,
            "items": [{"item_code": "POC-SKU-SERUM-30ML", "qty": 2}],
        })
    })
    # 6.3: In-memory Sales Order với `ignore_pricing_rule=1` + truyền mức giảm do nghiệp vụ tính
    # (VD: 20% trên 700,000 = 140,000 nhưng áp trần tối đa 100,000 và KHÔNG cộng dồn Item 10% -> grand_total=600,000!)
    st3, b3, _ = admin.call_method("poc_tx_ext.api.stateless_quote", {
        "payload": json.dumps({
            "doctype": "Sales Order", "company": COMPANY, "customer": "POC-CUST-MAIN",
            "transaction_date": td, "selling_price_list": PL_RETAIL, "set_warehouse": WH_MAIN,
            "ignore_pricing_rule": 1, "apply_discount_on": "Grand Total", "discount_amount": 100000,
            "items": [{"item_code": "POC-SKU-SERUM-30ML", "qty": 2, "warehouse": WH_MAIN}],
        })
    })
    # 6.4: Kiểm chứng thật việc tạo & lưu Draft SO với `ignore_pricing_rule=1` + `discount_amount=100000` (xem ERPNext có tôn trọng mức giảm truyền vào mà không tự cộng dồn Item rule 10% không!)
    st_sv, d_sv, _ = admin.create_doc("Sales Order", {
        "customer": "POC-CUST-MAIN", "company": COMPANY, "po_no": f"RT06-IGNPR-{RUN_TAG}",
        "transaction_date": td, "delivery_date": td, "selling_price_list": PL_RETAIL,
        "set_warehouse": WH_MAIN, "ignore_pricing_rule": 1,
        "apply_discount_on": "Grand Total", "discount_amount": 100000,
        "items": [{"item_code": "POC-SKU-SERUM-30ML", "qty": 2, "warehouse": WH_MAIN}],
    })
    saved_ign_check = {
        "http": st_sv,
        "item_rate": (d_sv.get("items") or [{}])[0].get("rate"),
        "item_disc_pct": (d_sv.get("items") or [{}])[0].get("discount_percentage"),
        "total": d_sv.get("total"),
        "discount_amount": d_sv.get("discount_amount"),
        "grand_total": d_sv.get("grand_total"),
    }
    if st_sv in (200, 201) and d_sv.get("name"):
        admin.delete(f"/api/resource/Sales Order/{d_sv['name']}")

    so_cnt_after = len(admin.list_docs("Sales Order", fields=["name"])[1])
    qt_cnt_after = len(admin.list_docs("Quotation", fields=["name"])[1])
    _, cc_after, _ = admin.get_doc("Coupon Code", "POC-VOUCHER-LIMIT5")

    # Tắt lại Item rule 10%
    for t, nm in pr_map.items():
        admin.update_doc("Pricing Rule", nm, {"disable": 0 if t == "POC-PR-COUPON-PCT20" else 1})

    return {
        "retest_id": "RETEST-06",
        "so_count_delta": so_cnt_after - so_cnt_before,
        "quotation_count_delta": qt_cnt_after - qt_cnt_before,
        "coupon_used_after_quotes": int(cc_after.get("used") or 0),
        "case_6_1_in_memory_so_native_rules": {"http": st1, "result": b1.get("message") if st1 == 200 else extract_error_msg(b1)},
        "case_6_2_in_memory_quotation_expired_coupon": {"http": st2, "result": b2.get("message") if st2 == 200 else extract_error_msg(b2)},
        "case_6_3_in_memory_so_ignore_pr_custom_cap": {"http": st3, "result": b3.get("message") if st3 == 200 else extract_error_msg(b3)},
        "case_6_4_persist_so_with_ignore_pricing_rule": saved_ign_check,
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--tokens", required=True)
    args = parser.parse_args()
    assert_poc_isolation(require_site_ready=True, expected_company=COMPANY)
    app_meta = _install_sandbox_poc_app()
    admin, _ = bootstrap_clients(Path(args.tokens))
    rt04 = run_retest_04(admin)
    rt06 = run_retest_06(admin)
    out = {"poc_app_meta": app_meta, "retest_04": rt04, "retest_06": rt06}
    out_path = POC_DIR / "logs" / "11_retest_04_06.json"
    out_path.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[OK] Saved {out_path}")
    print("POC APP META:", json.dumps(app_meta, ensure_ascii=False))
    print("RETEST-04 1-5:")
    for k in ("1_all_skus_sufficient", "2_one_sku_oos_rollback", "3_multi_sku_partial_only_rollback", "4_valid_voucher_insufficient_stock_rollback", "5_exhausted_voucher_sufficient_stock_rollback"):
        c = rt04["cases"][k]
        print(f"  {k}: http={c['http']} so_ds={c.get('so_docstatus', c.get('so_docstatus_after'))} coupon_used={c.get('coupon_used_after')}")
    print("RETEST-04 6A0 (5r naive lock without fresh snapshot):", rt04["cases"]["6a0_control_naive_lock_stale_repeatable_read_5rounds"])
    print("RETEST-04 6A (20r atomic lock + fresh snapshot):", rt04["cases"]["6a_concurrent_2_atomic_confirms_with_bin_lock_20rounds"])
    print("RETEST-04 6B (10r atomic vs unlocked Material Issue):", rt04["cases"]["6b_atomic_confirm_vs_unlocked_material_issue_10rounds"])
    print("RETEST-06 deltas: so=", rt06["so_count_delta"], "qt=", rt06["quotation_count_delta"], "coupon_used=", rt06["coupon_used_after_quotes"])
    print("RETEST-06 6.1 (native):", rt06["case_6_1_in_memory_so_native_rules"]["result"])
    print("RETEST-06 6.3 (ignore_pr+cap):", rt06["case_6_3_in_memory_so_ignore_pr_custom_cap"]["result"])
    print("RETEST-06 6.4 (persist ignore_pr):", rt06["case_6_4_persist_so_with_ignore_pricing_rule"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
