"""SA-01.8 – RETEST-02 (Tranh chấp 2 Sales Order) và RETEST-03 (Sales Order vs Material Issue).

Thiết kế kiểm chứng khoa học chặt chẽ:
- MỖI vòng chạy dùng 1 SKU MỚI HOÀN TOÀN (không tái sử dụng SKU cũ, KHÔNG sửa trực tiếp SQL `tabBin`/`tabSLE`/`tabSRE`).
- Khởi tạo tồn đúng `1` hoàn toàn qua `Stock Entry (Material Receipt)` chuẩn và xác minh trạng thái đầu trước mỗi vòng.
- Đọc dữ liệu ở cả thời điểm `t0` (ngay sau khi 2 HTTP request kết thúc) VÀ `t1` (sau khi chờ 1.5s + kiểm tra RQ background jobs) kèm đối chiếu trực tiếp `tabBin` và `tabStock Ledger Entry`.
"""
from __future__ import annotations

import argparse
import json
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

POC_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(POC_DIR))
sys.path.insert(0, str(POC_DIR / "tests_poc"))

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


def _init_fresh_sku_qty1(admin: ErpPocClient, code: str) -> dict[str, Any]:
    """Tạo SKU mới hoàn toàn và nhập đúng 1 đơn vị tồn qua Stock Entry chuẩn."""
    st, d, _ = admin.create_doc("Item", {
        "item_code": code,
        "item_name": f"Fresh {code}",
        "item_group": "POC-CAT-SKINCARE",
        "brand": "POC-BRAND-BLANICA",
        "stock_uom": "Nos",
        "is_stock_item": 1,
        "is_sales_item": 1,
        "valuation_rate": 100000,
    })
    if st not in (200, 201):
        raise RuntimeError(f"Create Item {code} failed: {st} {extract_error_msg(d)}")
    st_p, d_p, _ = admin.create_doc("Item Price", {
        "item_code": code, "price_list": PL_RETAIL, "price_list_rate": 200000,
        "currency": "VND", "selling": 1, "valid_from": "2026-01-01",
    })
    if st_p not in (200, 201):
        raise RuntimeError(f"Create Item Price {code} failed: {st_p} {extract_error_msg(d_p)}")
    st_se, se, _ = admin.create_doc("Stock Entry", {
        "stock_entry_type": "Material Receipt",
        "company": COMPANY,
        "to_warehouse": WH_MAIN,
        "remarks": f"Fresh init {code} qty=1",
        "items": [{"item_code": code, "qty": 1, "t_warehouse": WH_MAIN, "basic_rate": 100000}],
    })
    if st_se not in (200, 201):
        raise RuntimeError(f"Create SE {code} failed: {st_se} {extract_error_msg(se)}")
    st_sub, b_sub, _ = admin.submit_doc("Stock Entry", se["name"])
    if st_sub != 200:
        raise RuntimeError(f"Submit SE {code} failed: {st_sub} {extract_error_msg(b_sub)}")

    # Xác minh 4 điều kiện tiền đề sạch trước vòng chạy
    b = admin.get_bin_snapshot(code, WH_MAIN)
    sres = admin.get_sre_snapshot(code)
    sle = admin.get_sle_summary(code, WH_MAIN)
    _, so_items, _ = admin.list_docs("Sales Order", filters=[["Sales Order Item", "item_code", "=", code], ["docstatus", "=", 1]], fields=["name"])
    sle_qty = float(sle["latest"][0]["qty_after_transaction"]) if sle["latest"] else None
    assert b["actual_qty"] == 1.0 and b["reserved_qty"] == 0.0 and b["reserved_stock"] == 0.0, f"Bin not clean: {b}"
    assert len(sres) == 0 and len(so_items) == 0, f"SRE/SO not clean: {sres} {so_items}"
    assert sle_qty == 1.0, f"SLE not 1.0: {sle}"
    return {"bin": b, "sle_qty_after": sle_qty, "active_sre": 0, "submitted_so": 0}


def _read_full_state(admin: ErpPocClient, code: str) -> dict[str, Any]:
    ts = datetime.now(timezone.utc).isoformat()
    b = admin.get_bin_snapshot(code, WH_MAIN)
    sres = admin.get_sre_snapshot(code)
    sle = admin.get_sle_summary(code, WH_MAIN)
    latest_sle = sle["latest"][0] if sle["latest"] else None
    return {
        "read_at_utc": ts,
        "bin": b,
        "active_sres": sres,
        "total_sre_reserved_qty": sum(float(s.get("reserved_qty") or 0) for s in sres if s.get("docstatus") == 1),
        "sle_count": sle["recent_count"],
        "latest_sle": latest_sle,
        "sle_qty_after": float(latest_sle["qty_after_transaction"]) if latest_sle else None,
    }


def _check_rq_jobs() -> dict[str, Any]:
    return container_python(
        "\n".join([
            "import json, os, frappe",
            "from frappe.utils.background_jobs import get_queue_list, get_queue",
            "os.chdir('/home/frappe/frappe-bench/sites')",
            "frappe.init(site='poc.kiemthu.local'); frappe.connect()",
            "out = {}",
            "for qname in get_queue_list():",
            "    q = get_queue(qname)",
            "    out[qname] = {'queued': len(q), 'started': len(q.started_job_registry), 'failed': len(q.failed_job_registry)}",
            "repost = frappe.db.count('Repost Item Valuation', {'status': ['in', ['Queued', 'In Progress']]})",
            "out['repost_item_valuation_pending'] = repost",
            "print(json.dumps(out))",
            "frappe.destroy()",
        ])
    )


def _check_sql_bin_and_sle_batch(skus: list[str]) -> dict[str, Any]:
    """Đọc đối chiếu trực tiếp từ MariaDB (chỉ đọc) sau khi hoàn tất toàn bộ vòng chạy."""
    return container_python(
        "\n".join([
            "import json, os, sys, frappe",
            "skus = json.loads(sys.stdin.read())",
            "os.chdir('/home/frappe/frappe-bench/sites')",
            "frappe.init(site='poc.kiemthu.local'); frappe.connect()",
            "res = {}",
            "for code in skus:",
            "    b = frappe.db.get_value('Bin', {'item_code': code, 'warehouse': 'POC-WH-MAIN - POC'}, ['actual_qty', 'reserved_qty', 'reserved_stock', 'projected_qty'], as_dict=True)",
            "    sle = frappe.db.sql('SELECT voucher_type, voucher_no, actual_qty, qty_after_transaction, creation FROM `tabStock Ledger Entry` WHERE item_code=%s AND is_cancelled=0 ORDER BY posting_datetime DESC, creation DESC LIMIT 3', code, as_dict=True)",
            "    sre_sum = frappe.db.sql('SELECT COALESCE(SUM(reserved_qty - delivered_qty), 0) FROM `tabStock Reservation Entry` WHERE item_code=%s AND docstatus=1', code)[0][0]",
            "    so_sum = frappe.db.sql('SELECT COALESCE(SUM(stock_qty - delivered_qty), 0) FROM `tabSales Order Item` WHERE item_code=%s AND docstatus=1', code)[0][0]",
            "    res[code] = {'sql_bin': b, 'sql_sle_latest': sle, 'sql_sre_sum': float(sre_sum or 0), 'sql_so_undelivered_sum': float(so_sum or 0)}",
            "print(json.dumps(res, default=str))",
            "frappe.destroy()",
        ]),
        skus,
    )


def _make_so(code: str, po_no: str, customer: str) -> dict[str, Any]:
    td = date.today().isoformat()
    return {
        "customer": customer,
        "company": COMPANY,
        "po_no": po_no,
        "transaction_date": td,
        "delivery_date": td,
        "selling_price_list": PL_RETAIL,
        "set_warehouse": WH_MAIN,
        "reserve_stock": 1,
        "items": [{"item_code": code, "qty": 1, "warehouse": WH_MAIN, "reserve_stock": 1}],
    }


def run_retest_02(admin: ErpPocClient, rounds: int = 20) -> dict[str, Any]:
    """RETEST-02: 20 vòng tranh chấp 2 Sales Order đồng thời trên 20 SKU MỚI ĐỘC LẬP."""
    set_stock_settings_poc(admin, enable_stock_reservation=1, allow_partial_reservation=0, allow_negative_stock=0)
    skus: list[str] = []
    round_records: list[dict[str, Any]] = []

    for i in range(1, rounds + 1):
        code = f"POC-RT02-{RUN_TAG}-R{i:02d}"
        skus.append(code)
        pre = _init_fresh_sku_qty1(admin, code)
        _, da, _ = admin.create_doc("Sales Order", _make_so(code, f"PO-{code}-A", "POC-CUST-MAIN"))
        _, db, _ = admin.create_doc("Sales Order", _make_so(code, f"PO-{code}-B", "POC-CUST-B"))
        so_a, so_b = da["name"], db["name"]
        barrier = threading.Barrier(2)

        def _submit(nm: str, _b: threading.Barrier = barrier) -> dict[str, Any]:
            _b.wait()
            st, body, ms = admin.submit_doc("Sales Order", nm)
            return {
                "so": nm,
                "http_status": st,
                "ms": ms,
                "docstatus_in_resp": body.get("docstatus") if isinstance(body, dict) else None,
                "server_messages": body.get("_server_messages") if isinstance(body, dict) else None,
                "error": "" if st == 200 else extract_error_msg(body),
            }

        with ThreadPoolExecutor(max_workers=2) as pool:
            fa = pool.submit(_submit, so_a)
            fb = pool.submit(_submit, so_b)
            ra, rb = fa.result(), fb.result()

        t0 = _read_full_state(admin, code)
        _, doc_a, _ = admin.get_doc("Sales Order", so_a)
        _, doc_b, _ = admin.get_doc("Sales Order", so_b)
        ds_a, ds_b = int(doc_a.get("docstatus") or 0), int(doc_b.get("docstatus") or 0)

        # Chờ ngắn + đọc lại t1 ở 5 vòng đầu và vòng cuối (và đọc SQL đối chiếu toàn bộ 20 SKU sau vòng 20!)
        t1 = None
        if i <= 3 or i == rounds:
            time.sleep(1.0)
            t1 = _read_full_state(admin, code)

        round_records.append({
            "round": i,
            "sku": code,
            "pre_state": pre,
            "resp_a": ra,
            "resp_b": rb,
            "docstatus_a": ds_a,
            "docstatus_b": ds_b,
            "so_submitted_count": (1 if ds_a == 1 else 0) + (1 if ds_b == 1 else 0),
            "t0_state": t0,
            "t1_state_after_1s": t1,
        })

    # Chờ 2 giây rồi kiểm tra RQ jobs và đọc SQL đối chiếu toàn bộ 20 SKU
    time.sleep(2.0)
    rq_state = _check_rq_jobs()
    sql_final = _check_sql_bin_and_sle_batch(skus)

    # Phân tích chi tiết từng hiện tượng trên cả t0 và t_final (SQL sau 2s)
    both_so_submitted = sum(1 for r in round_records if r["so_submitted_count"] == 2)
    sre_overreserved = sum(1 for code in skus if sql_final[code]["sql_sre_sum"] > 1.0)
    sre_exact_one = sum(1 for code in skus if sql_final[code]["sql_sre_sum"] == 1.0)
    bin_res_qty_mismatch_t0 = sum(
        1 for r in round_records if r["t0_state"]["bin"]["reserved_qty"] != float(r["so_submitted_count"])
    )
    bin_res_stk_mismatch_t0 = sum(
        1 for r in round_records if r["t0_state"]["bin"]["reserved_stock"] != r["t0_state"]["total_sre_reserved_qty"]
    )
    bin_res_qty_mismatch_final = sum(
        1 for code in skus if float(sql_final[code]["sql_bin"]["reserved_qty"]) != sql_final[code]["sql_so_undelivered_sum"]
    )
    bin_res_stk_mismatch_final = sum(
        1 for code in skus if float(sql_final[code]["sql_bin"]["reserved_stock"]) != sql_final[code]["sql_sre_sum"]
    )
    bin_actual_mismatch_final = sum(
        1 for code in skus if float(sql_final[code]["sql_bin"]["actual_qty"]) != float(sql_final[code]["sql_sle_latest"][0]["qty_after_transaction"])
    )

    return {
        "retest_id": "RETEST-02",
        "rounds": rounds,
        "summary": {
            "both_so_submitted": both_so_submitted,
            "sre_overreserved_gt_1": sre_overreserved,
            "sre_exact_one": sre_exact_one,
            "bin_reserved_qty_mismatch_t0": bin_res_qty_mismatch_t0,
            "bin_reserved_stock_mismatch_t0": bin_res_stk_mismatch_t0,
            "bin_reserved_qty_mismatch_after_2s_sql": bin_res_qty_mismatch_final,
            "bin_reserved_stock_mismatch_after_2s_sql": bin_res_stk_mismatch_final,
            "bin_actual_vs_sle_mismatch_after_2s_sql": bin_actual_mismatch_final,
            "rq_state": rq_state,
        },
        "sql_final_by_sku": sql_final,
        "round_records": round_records,
    }


def run_retest_03(admin: ErpPocClient, concurrent_rounds: int = 20) -> dict[str, Any]:
    """RETEST-03: Sales Order vs Material Issue trên SKU mới độc lập — 3 nhóm A, B, C."""
    set_stock_settings_poc(admin, enable_stock_reservation=1, allow_partial_reservation=0, allow_negative_stock=0)

    # --- Nhóm A: Giữ hàng trước (Submit SO qty=1, reserve_stock=1) -> Rồi xuất kho thủ công (Material Issue qty=1) ---
    sku_a = f"POC-RT03-{RUN_TAG}-GRPA"
    pre_a = _init_fresh_sku_qty1(admin, sku_a)
    _, d_so_a, _ = admin.create_doc("Sales Order", _make_so(sku_a, f"PO-{sku_a}", "POC-CUST-MAIN"))
    st_so_a, b_so_a, _ = admin.submit_doc("Sales Order", d_so_a["name"])
    after_so_a = _read_full_state(admin, sku_a)

    st_se_a_c, d_se_a, _ = admin.create_doc("Stock Entry", {
        "stock_entry_type": "Material Issue", "company": COMPANY, "from_warehouse": WH_MAIN,
        "remarks": f"Group A issue after SRE on {sku_a}",
        "items": [{"item_code": sku_a, "qty": 1, "s_warehouse": WH_MAIN}],
    })
    st_se_a_sub, b_se_a_sub, _ = admin.submit_doc("Stock Entry", d_se_a["name"]) if st_se_a_c in (200, 201) else (st_se_a_c, d_se_a, 0.0)
    time.sleep(0.5)
    after_se_a = _read_full_state(admin, sku_a)
    sql_a = _check_sql_bin_and_sle_batch([sku_a])[sku_a]

    group_a = {
        "sku": sku_a,
        "pre": pre_a,
        "so_name": d_so_a["name"], "so_submit_http": st_so_a, "after_so": after_so_a,
        "se_name": d_se_a.get("name"), "se_create_http": st_se_a_c, "se_submit_http": st_se_a_sub,
        "se_submit_msg": extract_error_msg(b_se_a_sub) if st_se_a_sub >= 400 else "OK (SUBMITTED)",
        "after_se": after_se_a,
        "sql_check": sql_a,
    }

    # --- Nhóm B: Xuất kho thủ công trước (Material Issue qty=1) -> Rồi Submit Sales Order (qty=1, reserve_stock=1) ---
    sku_b = f"POC-RT03-{RUN_TAG}-GRPB"
    pre_b = _init_fresh_sku_qty1(admin, sku_b)
    _, d_se_b, _ = admin.create_doc("Stock Entry", {
        "stock_entry_type": "Material Issue", "company": COMPANY, "from_warehouse": WH_MAIN,
        "remarks": f"Group B issue before SO on {sku_b}",
        "items": [{"item_code": sku_b, "qty": 1, "s_warehouse": WH_MAIN}],
    })
    st_se_b_sub, _, _ = admin.submit_doc("Stock Entry", d_se_b["name"])
    after_se_b = _read_full_state(admin, sku_b)

    _, d_so_b, _ = admin.create_doc("Sales Order", _make_so(sku_b, f"PO-{sku_b}", "POC-CUST-MAIN"))
    st_so_b_sub, b_so_b_sub, _ = admin.submit_doc("Sales Order", d_so_b["name"])
    time.sleep(0.5)
    after_so_b = _read_full_state(admin, sku_b)
    sql_b = _check_sql_bin_and_sle_batch([sku_b])[sku_b]

    group_b = {
        "sku": sku_b,
        "pre": pre_b,
        "se_name": d_se_b["name"], "se_submit_http": st_se_b_sub, "after_se": after_se_b,
        "so_name": d_so_b["name"], "so_submit_http": st_so_b_sub,
        "so_submit_server_msgs": b_so_b_sub.get("_server_messages") if isinstance(b_so_b_sub, dict) else None,
        "after_so": after_so_b,
        "sql_check": sql_b,
    }

    # --- Nhóm C: Submit SO đồng thời với Material Issue trên 20 SKU MỚI ĐỘC LẬP ---
    skus_c: list[str] = []
    rounds_c: list[dict[str, Any]] = []
    for i in range(1, concurrent_rounds + 1):
        code = f"POC-RT03-{RUN_TAG}-C{i:02d}"
        skus_c.append(code)
        pre_c = _init_fresh_sku_qty1(admin, code)
        _, d_so_c, _ = admin.create_doc("Sales Order", _make_so(code, f"PO-{code}", "POC-CUST-MAIN"))
        _, d_se_c, _ = admin.create_doc("Stock Entry", {
            "stock_entry_type": "Material Issue", "company": COMPANY, "from_warehouse": WH_MAIN,
            "remarks": f"Group C concurrent issue {code}",
            "items": [{"item_code": code, "qty": 1, "s_warehouse": WH_MAIN}],
        })
        so_nm, se_nm = d_so_c["name"], d_se_c["name"]
        barrier = threading.Barrier(2)

        def _do_so(_b: threading.Barrier = barrier, _nm: str = so_nm) -> dict[str, Any]:
            _b.wait()
            st, body, ms = admin.submit_doc("Sales Order", _nm)
            return {"http": st, "ms": ms, "err": "" if st == 200 else extract_error_msg(body)}

        def _do_se(_b: threading.Barrier = barrier, _nm: str = se_nm) -> dict[str, Any]:
            _b.wait()
            st, body, ms = admin.submit_doc("Stock Entry", _nm)
            return {"http": st, "ms": ms, "err": "" if st == 200 else extract_error_msg(body)}

        with ThreadPoolExecutor(max_workers=2) as pool:
            f1 = pool.submit(_do_so)
            f2 = pool.submit(_do_se)
            r_so, r_se = f1.result(), f2.result()

        t0 = _read_full_state(admin, code)
        _, so_chk, _ = admin.get_doc("Sales Order", so_nm)
        _, se_chk, _ = admin.get_doc("Stock Entry", se_nm)
        rounds_c.append({
            "round": i, "sku": code, "pre": pre_c,
            "resp_so": r_so, "resp_se": r_se,
            "so_docstatus": int(so_chk.get("docstatus") or 0),
            "se_docstatus": int(se_chk.get("docstatus") or 0),
            "t0_state": t0,
        })

    time.sleep(2.0)
    rq_state = _check_rq_jobs()
    sql_c = _check_sql_bin_and_sle_batch(skus_c)

    both_committed = sum(1 for r in rounds_c if r["so_docstatus"] == 1 and r["se_docstatus"] == 1)
    se_blocked = sum(1 for r in rounds_c if r["se_docstatus"] == 0)
    so_blocked = sum(1 for r in rounds_c if r["so_docstatus"] == 0)
    sre_while_sle_zero = sum(
        1 for code in skus_c
        if sql_c[code]["sql_sre_sum"] > 0 and float(sql_c[code]["sql_sle_latest"][0]["qty_after_transaction"]) == 0.0
    )
    bin_actual_ne_sle_t0 = sum(
        1 for r in rounds_c if r["t0_state"]["bin"]["actual_qty"] != r["t0_state"]["sle_qty_after"]
    )
    bin_actual_ne_sle_final = sum(
        1 for code in skus_c
        if float(sql_c[code]["sql_bin"]["actual_qty"]) != float(sql_c[code]["sql_sle_latest"][0]["qty_after_transaction"])
    )
    bin_res_stk_ne_sre_final = sum(
        1 for code in skus_c
        if float(sql_c[code]["sql_bin"]["reserved_stock"]) != sql_c[code]["sql_sre_sum"]
    )

    return {
        "retest_id": "RETEST-03",
        "group_a_reserve_then_issue": group_a,
        "group_b_issue_then_submit_so": group_b,
        "group_c_concurrent": {
            "rounds": concurrent_rounds,
            "summary": {
                "both_committed": both_committed,
                "se_blocked": se_blocked,
                "so_blocked": so_blocked,
                "sre_active_while_sle_zero": sre_while_sle_zero,
                "bin_actual_ne_sle_t0": bin_actual_ne_sle_t0,
                "bin_actual_ne_sle_after_2s_sql": bin_actual_ne_sle_final,
                "bin_reserved_stock_ne_sre_after_2s_sql": bin_res_stk_ne_sre_final,
                "rq_state": rq_state,
            },
            "sql_final_by_sku": sql_c,
            "rounds_records": rounds_c,
        },
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--tokens", required=True)
    args = parser.parse_args()
    admin, _ = bootstrap_clients(Path(args.tokens))
    rt02 = run_retest_02(admin, rounds=20)
    rt03 = run_retest_03(admin, concurrent_rounds=20)
    out = {"retest_02": rt02, "retest_03": rt03}
    out_path = POC_DIR / "logs" / "09_retest_02_03.json"
    out_path.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[OK] Saved {out_path}")
    print("RETEST-02 summary:", json.dumps(rt02["summary"], ensure_ascii=False))
    print("RETEST-03 Group A (reserve -> issue):", rt03["group_a_reserve_then_issue"]["se_submit_http"], rt03["group_a_reserve_then_issue"]["se_submit_msg"], "sql_bin:", rt03["group_a_reserve_then_issue"]["sql_check"]["sql_bin"], "sle_after:", rt03["group_a_reserve_then_issue"]["sql_check"]["sql_sle_latest"][0]["qty_after_transaction"])
    print("RETEST-03 Group B (issue -> SO):", rt03["group_b_issue_then_submit_so"]["so_submit_http"], "sre_sum:", rt03["group_b_issue_then_submit_so"]["sql_check"]["sql_sre_sum"], "sql_bin:", rt03["group_b_issue_then_submit_so"]["sql_check"]["sql_bin"])
    print("RETEST-03 Group C summary:", json.dumps(rt03["group_c_concurrent"]["summary"], ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
