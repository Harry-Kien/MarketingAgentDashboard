"""SA-01.8 – RETEST-05: Kiểm thử Voucher Concurrency nhiều lượt và retry sau TimestampMismatchError.

Bao phủ đủ 5 tình huống yêu cầu:
- 5A: Voucher còn 2 lượt, 2 khách hợp lệ Submit đồng thời (20 vòng).
- 5B: Voucher còn 10 lượt, 5 khách hợp lệ Submit đồng thời (10 vòng = 50 giao dịch).
- 5C: Một khách gửi request lặp lại đồng thời (cả khác po_no lẫn cùng po_no).
- 5D: Voucher hết lượt trong thời gian xác nhận (so sánh đồng thời vs tuần tự).
- 5E: Thử retry có backoff sau `TimestampMismatchError` (cả max=2 lẫn max=1).

Tách bạch 3 kết luận độc lập: (1) tổng giới hạn voucher, (2) giới hạn mỗi khách, (3) optimistic concurrency.
"""
from __future__ import annotations

import argparse
import json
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

from poc_client import (  # noqa: E402
    COMPANY,
    PL_RETAIL,
    WH_MAIN,
    ErpPocClient,
    bootstrap_clients,
    container_python,
    extract_error_msg,
)

RUN_TAG = str(int(time.time()))[-5:]


def _ensure_customers(admin: ErpPocClient, names: list[str]) -> None:
    for nm in names:
        if admin.get_doc("Customer", nm)[0] != 200:
            admin.create_doc("Customer", {
                "customer_name": nm, "customer_type": "Individual",
                "customer_group": "Individual", "territory": "Vietnam",
            })


def _create_voucher(admin: ErpPocClient, name: str, code: str, max_use: int, pr_name: str) -> str:
    if admin.get_doc("Coupon Code", name)[0] == 200:
        container_python(
            "\n".join([
                "import os, sys, json, frappe",
                "p = json.loads(sys.stdin.read())",
                "os.chdir('/home/frappe/frappe-bench/sites')",
                "frappe.init(site='poc.kiemthu.local'); frappe.connect()",
                "frappe.db.set_value('Coupon Code', p['name'], {'maximum_use': p['max_use'], 'used': 0})",
                "frappe.db.commit(); frappe.destroy()",
            ]),
            {"name": name, "max_use": max_use},
        )
        return name
    st, d, _ = admin.create_doc("Coupon Code", {
        "coupon_name": name, "coupon_code": code, "coupon_type": "Promotional",
        "pricing_rule": pr_name, "valid_from": "2026-01-01", "valid_upto": "2026-12-31",
        "maximum_use": max_use,
    })
    if st not in (200, 201):
        raise RuntimeError(f"Create coupon {name} failed: {st} {extract_error_msg(d)}")
    return d["name"]


def _reset_voucher(name: str, max_use: int, used: int = 0) -> None:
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


def _classify_exc(body: Any) -> str:
    if not isinstance(body, dict):
        return "Other"
    exc_type = str(body.get("exc_type") or "")
    msg = extract_error_msg(body)
    if "TimestampMismatch" in exc_type or "Document has been modified" in msg:
        return "TimestampMismatchError"
    if "Allowed quantity is exhausted" in msg or "no longer valid" in msg:
        return "CouponExhaustedValidationError"
    if "Deadlock" in msg or "Lock wait" in msg or "QueryDeadlock" in exc_type:
        return "DBLockOrDeadlockError"
    if "already exists against Customer's Purchase Order" in msg:
        return "DuplicatePONoValidationError"
    return exc_type or msg[:60]


def _make_so_draft(admin: ErpPocClient, customer: str, po_no: str, coupon_name: str) -> str:
    td = date.today().isoformat()
    st, d, _ = admin.create_doc("Sales Order", {
        "customer": customer, "company": COMPANY, "po_no": po_no,
        "transaction_date": td, "delivery_date": td,
        "selling_price_list": PL_RETAIL, "set_warehouse": WH_MAIN,
        "reserve_stock": 0, "coupon_code": coupon_name,
        "items": [{"item_code": "POC-SKU-SERUM-30ML", "qty": 1, "warehouse": WH_MAIN}],
    })
    if st not in (200, 201):
        raise RuntimeError(f"Create SO Draft {po_no} failed: {st} {extract_error_msg(d)}")
    return d["name"]


def _cleanup_sos(admin: ErpPocClient, so_names: list[str]) -> None:
    for nm in so_names:
        _, doc, _ = admin.get_doc("Sales Order", nm)
        ds = int(doc.get("docstatus") or 0)
        if ds == 1:
            admin.cancel_doc("Sales Order", nm)
        elif ds == 0:
            admin.delete(f"/api/resource/Sales Order/{nm}")


def run_retest_05(admin: ErpPocClient) -> dict[str, Any]:
    # Giữ nguyên enable_stock_reservation hiện tại (không cần tắt toàn cục vì mọi SO của RETEST-05 đặt reserve_stock=0)
    _, prs, _ = admin.list_docs("Pricing Rule", fields=["name", "title"])
    pr_map = {r["title"]: r["name"] for r in prs}
    for t, nm in pr_map.items():
        admin.update_doc("Pricing Rule", nm, {"disable": 0 if t == "POC-PR-COUPON-PCT20" else 1})
    pr_coupon = pr_map["POC-PR-COUPON-PCT20"]

    custs = ["POC-CUST-MAIN", "POC-CUST-B", "POC-RT05-CUST-3", "POC-RT05-CUST-4", "POC-RT05-CUST-5"]
    _ensure_customers(admin, custs[2:])

    v2 = _create_voucher(admin, f"POC-RT05-MAX2-{RUN_TAG}", f"RT05-M2-{RUN_TAG}", 2, pr_coupon)
    v10 = _create_voucher(admin, f"POC-RT05-MAX10-{RUN_TAG}", f"RT05-M10-{RUN_TAG}", 10, pr_coupon)
    v5_dup = _create_voucher(admin, f"POC-RT05-DUP-{RUN_TAG}", f"RT05-D5-{RUN_TAG}", 5, pr_coupon)
    v1 = _create_voucher(admin, f"POC-RT05-MAX1-{RUN_TAG}", f"RT05-M1-{RUN_TAG}", 1, pr_coupon)

    # --- 5A: Voucher còn 2 lượt, 2 khách hợp lệ Submit đồng thời (20 vòng) ---
    s5a_valid_ok, s5a_valid_fail, s5a_over, s5a_excs = 0, 0, 0, {}
    s5a_rounds = []
    for i in range(1, 21):
        _reset_voucher(v2, 2, 0)
        sos = [
            _make_so_draft(admin, custs[0], f"RT05A-{RUN_TAG}-R{i:02d}-1", v2),
            _make_so_draft(admin, custs[1], f"RT05A-{RUN_TAG}-R{i:02d}-2", v2),
        ]
        barrier = threading.Barrier(2)

        def _sub(nm: str, _b: threading.Barrier = barrier) -> dict[str, Any]:
            _b.wait()
            st, body, _ = admin.submit_doc("Sales Order", nm)
            return {"so": nm, "http": st, "exc": "" if st == 200 else _classify_exc(body)}

        with ThreadPoolExecutor(max_workers=2) as pool:
            res = list(pool.map(_sub, sos))

        _, cc, _ = admin.get_doc("Coupon Code", v2)
        used = int(cc.get("used") or 0)
        committed = sum(1 for nm in sos if int(admin.get_doc("Sales Order", nm)[1].get("docstatus") or 0) == 1)
        s5a_valid_ok += committed
        s5a_valid_fail += (2 - committed)
        if committed > 2 or used > 2:
            s5a_over += 1
        for r in res:
            if r["exc"]:
                s5a_excs[r["exc"]] = s5a_excs.get(r["exc"], 0) + 1
        s5a_rounds.append({"round": i, "committed": committed, "coupon_used": used, "excs": [r["exc"] for r in res if r["exc"]]})
        _cleanup_sos(admin, sos)

    # --- 5B: Voucher còn 10 lượt, 5 khách hợp lệ Submit đồng thời (10 vòng = 50 giao dịch) ---
    s5b_valid_ok, s5b_valid_fail, s5b_over, s5b_excs = 0, 0, 0, {}
    s5b_rounds = []
    for i in range(1, 11):
        _reset_voucher(v10, 10, 0)
        sos = [_make_so_draft(admin, custs[k], f"RT05B-{RUN_TAG}-R{i:02d}-{k+1}", v10) for k in range(5)]
        barrier = threading.Barrier(5)

        def _sub5(nm: str, _b: threading.Barrier = barrier) -> dict[str, Any]:
            _b.wait()
            st, body, _ = admin.submit_doc("Sales Order", nm)
            return {"so": nm, "http": st, "exc": "" if st == 200 else _classify_exc(body)}

        with ThreadPoolExecutor(max_workers=5) as pool:
            res = list(pool.map(_sub5, sos))

        _, cc, _ = admin.get_doc("Coupon Code", v10)
        used = int(cc.get("used") or 0)
        committed = sum(1 for nm in sos if int(admin.get_doc("Sales Order", nm)[1].get("docstatus") or 0) == 1)
        s5b_valid_ok += committed
        s5b_valid_fail += (5 - committed)
        if committed > 10 or used > 10:
            s5b_over += 1
        for r in res:
            if r["exc"]:
                s5b_excs[r["exc"]] = s5b_excs.get(r["exc"], 0) + 1
        s5b_rounds.append({"round": i, "committed": committed, "coupon_used": used, "excs": [r["exc"] for r in res if r["exc"]]})
        _cleanup_sos(admin, sos)

    # --- 5C: Một khách gửi request lặp lại đồng thời ---
    # 5C1: Cùng khách, 2 POST tạo đơn + submit trùng po_no đồng thời (kiểm chứng validate_po khi song song!)
    _reset_voucher(v5_dup, 5, 0)
    td = date.today().isoformat()
    po_same = f"RT05C-SAMEPO-{RUN_TAG}"
    barrier_c1 = threading.Barrier(2)

    def _create_same_po(_: int) -> dict[str, Any]:
        barrier_c1.wait()
        st, body, _ = admin.create_doc("Sales Order", {
            "customer": custs[0], "company": COMPANY, "po_no": po_same,
            "transaction_date": td, "delivery_date": td,
            "selling_price_list": PL_RETAIL, "set_warehouse": WH_MAIN,
            "reserve_stock": 0, "coupon_code": v5_dup,
            "items": [{"item_code": "POC-SKU-SERUM-30ML", "qty": 1, "warehouse": WH_MAIN}],
        })
        return {"http": st, "name": body.get("name") if st in (200, 201) else None, "exc": "" if st in (200, 201) else _classify_exc(body)}

    with ThreadPoolExecutor(max_workers=2) as pool:
        c1_res = list(pool.map(_create_same_po, [1, 2]))
    _, c1_docs, _ = admin.list_docs("Sales Order", filters=[["po_no", "=", po_same]], fields=["name", "docstatus"])
    _cleanup_sos(admin, [r["name"] for r in c1_docs])

    # 5C2: Cùng khách, 2 đơn khác po_no dùng cùng mã voucher tuần tự (kiểm chứng per-customer limit không có sẵn!)
    _reset_voucher(v5_dup, 5, 0)
    so_c2_1 = _make_so_draft(admin, custs[0], f"RT05C2-{RUN_TAG}-1", v5_dup)
    so_c2_2 = _make_so_draft(admin, custs[0], f"RT05C2-{RUN_TAG}-2", v5_dup)
    st_c2_1, _, _ = admin.submit_doc("Sales Order", so_c2_1)
    st_c2_2, _, _ = admin.submit_doc("Sales Order", so_c2_2)
    _, cc_c2, _ = admin.get_doc("Coupon Code", v5_dup)
    c2_used = int(cc_c2.get("used") or 0)
    _cleanup_sos(admin, [so_c2_1, so_c2_2])

    # --- 5D: Voucher hết lượt trong thời gian xác nhận (max=1: 10 vòng đồng thời + 1 vòng tuần tự) ---
    s5d_concurrent_excs, s5d_ok, s5d_over = {}, 0, 0
    for i in range(1, 11):
        _reset_voucher(v1, 1, 0)
        sos = [
            _make_so_draft(admin, custs[0], f"RT05D-{RUN_TAG}-R{i:02d}-1", v1),
            _make_so_draft(admin, custs[1], f"RT05D-{RUN_TAG}-R{i:02d}-2", v1),
        ]
        barrier = threading.Barrier(2)

        def _sub1(nm: str, _b: threading.Barrier = barrier) -> dict[str, Any]:
            _b.wait()
            st, body, _ = admin.submit_doc("Sales Order", nm)
            return {"so": nm, "http": st, "exc": "" if st == 200 else _classify_exc(body)}

        with ThreadPoolExecutor(max_workers=2) as pool:
            res = list(pool.map(_sub1, sos))
        committed = sum(1 for nm in sos if int(admin.get_doc("Sales Order", nm)[1].get("docstatus") or 0) == 1)
        s5d_ok += committed
        if committed > 1:
            s5d_over += 1
        for r in res:
            if r["exc"]:
                s5d_concurrent_excs[r["exc"]] = s5d_concurrent_excs.get(r["exc"], 0) + 1
        _cleanup_sos(admin, sos)

    # Tuần tự: Draft 1 & Draft 2 cùng tạo khi used=0 -> Submit 1 thành công (used=1) -> Submit 2 sau khi đã hết lượt!
    _reset_voucher(v1, 1, 0)
    seq1 = _make_so_draft(admin, custs[0], f"RT05D-SEQ-{RUN_TAG}-1", v1)
    seq2 = _make_so_draft(admin, custs[1], f"RT05D-SEQ-{RUN_TAG}-2", v1)
    st_seq1, _, _ = admin.submit_doc("Sales Order", seq1)
    st_seq2, b_seq2, _ = admin.submit_doc("Sales Order", seq2)
    seq_exc = _classify_exc(b_seq2)
    seq_msg = extract_error_msg(b_seq2)
    _cleanup_sos(admin, [seq1, seq2])

    # --- 5E: Kiểm tra kết quả khi RETRY sau TimestampMismatchError (max=2: 10 vòng; max=1: 10 vòng) ---
    def _run_retry_experiment(v_name: str, max_use: int, rounds: int, tag: str) -> dict[str, Any]:
        tot_ok, tot_fail, tot_over, retries_triggered, final_excs = 0, 0, 0, 0, {}
        for i in range(1, rounds + 1):
            _reset_voucher(v_name, max_use, 0)
            sos = [
                _make_so_draft(admin, custs[0], f"RT05E-{tag}-{RUN_TAG}-R{i:02d}-1", v_name),
                _make_so_draft(admin, custs[1], f"RT05E-{tag}-{RUN_TAG}-R{i:02d}-2", v_name),
            ]
            barrier = threading.Barrier(2)

            def _sub_with_retry(nm: str, _b: threading.Barrier = barrier) -> dict[str, Any]:
                _b.wait()
                attempts = 0
                exc = ""
                st = 0
                for att in range(1, 4):
                    attempts = att
                    st, body, _ = admin.submit_doc("Sales Order", nm)
                    if st == 200:
                        return {"so": nm, "http": 200, "attempts": attempts, "exc": ""}
                    exc = _classify_exc(body)
                    if exc == "TimestampMismatchError":
                        time.sleep(0.08 * att)
                        continue
                    break
                return {"so": nm, "http": st, "attempts": attempts, "exc": exc}

            with ThreadPoolExecutor(max_workers=2) as pool:
                res = list(pool.map(_sub_with_retry, sos))
            committed = sum(1 for nm in sos if int(admin.get_doc("Sales Order", nm)[1].get("docstatus") or 0) == 1)
            _, cc, _ = admin.get_doc("Coupon Code", v_name)
            used = int(cc.get("used") or 0)
            tot_ok += committed
            tot_fail += (2 - committed)
            if committed > max_use or used > max_use:
                tot_over += 1
            retries_triggered += sum(1 for r in res if r["attempts"] > 1)
            for r in res:
                if r["exc"]:
                    final_excs[r["exc"]] = final_excs.get(r["exc"], 0) + 1
            _cleanup_sos(admin, sos)
        return {
            "rounds": rounds, "max_use": max_use, "total_requests": rounds * 2,
            "committed_total": tot_ok, "failed_total": tot_fail,
            "overcommit_rounds": tot_over, "retries_triggered": retries_triggered,
            "final_exceptions": final_excs,
        }

    s5e_max2 = _run_retry_experiment(v2, 2, 10, "M2")
    s5e_max1 = _run_retry_experiment(v1, 1, 10, "M1")

    return {
        "retest_id": "RETEST-05",
        "case_5a_max2_2_concurrent_20rounds": {
            "rounds": 20, "total_valid_requests": 40,
            "valid_succeeded": s5a_valid_ok, "valid_failed_false_reject": s5a_valid_fail,
            "overcommit_rounds": s5a_over, "exceptions": s5a_excs,
            "sample_rounds": s5a_rounds[:5],
        },
        "case_5b_max10_5_concurrent_10rounds": {
            "rounds": 10, "total_valid_requests": 50,
            "valid_succeeded": s5b_valid_ok, "valid_failed_false_reject": s5b_valid_fail,
            "overcommit_rounds": s5b_over, "exceptions": s5b_excs,
            "sample_rounds": s5b_rounds[:5],
        },
        "case_5c_same_customer_repeated": {
            "5c1_concurrent_same_po": {"responses": c1_res, "created_count": len(c1_docs)},
            "5c2_sequential_same_customer_2_orders": {
                "submit1_http": st_c2_1, "submit2_http": st_c2_2, "coupon_used": c2_used,
            },
        },
        "case_5d_exhausted_mid_confirm": {
            "concurrent_10rounds": {"committed_total": s5d_ok, "overcommit_rounds": s5d_over, "exceptions": s5d_concurrent_excs},
            "sequential_after_exhausted": {"submit1_http": st_seq1, "submit2_http": st_seq2, "exc": seq_exc, "msg": seq_msg},
        },
        "case_5e_retry_after_timestamp_mismatch": {
            "max_use_2_with_retry": s5e_max2,
            "max_use_1_with_retry": s5e_max1,
        },
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--tokens", required=True)
    args = parser.parse_args()
    admin, _ = bootstrap_clients(Path(args.tokens))
    out = run_retest_05(admin)
    out_path = POC_DIR / "logs" / "10_retest_05.json"
    out_path.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[OK] Saved {out_path}")
    print("5A (max=2, 20r=40 valid):", out["case_5a_max2_2_concurrent_20rounds"]["valid_succeeded"], "ok,", out["case_5a_max2_2_concurrent_20rounds"]["valid_failed_false_reject"], "false-fail,", out["case_5a_max2_2_concurrent_20rounds"]["exceptions"])
    print("5B (max=10, 10r=50 valid):", out["case_5b_max10_5_concurrent_10rounds"]["valid_succeeded"], "ok,", out["case_5b_max10_5_concurrent_10rounds"]["valid_failed_false_reject"], "false-fail,", out["case_5b_max10_5_concurrent_10rounds"]["exceptions"])
    print("5C (same cust):", out["case_5c_same_customer_repeated"])
    print("5D (exhausted):", out["case_5d_exhausted_mid_confirm"])
    print("5E (retry max=2):", out["case_5e_retry_after_timestamp_mismatch"]["max_use_2_with_retry"])
    print("5E (retry max=1):", out["case_5e_retry_after_timestamp_mismatch"]["max_use_1_with_retry"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
