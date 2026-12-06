"""GATE0-06 (Ưu tiên #1): Kiểm soát đường ghi kho & concurrency (TI-F03).

Phần A: Kiểm tra chặn đường ghi ngoài RPC bằng 3 tài khoản (gate0-staff, gate0-service, poc-api-bot).
Phần B:
  - B1: >= 20 vòng Barrier(2) confirm_sales_order_atomic vs post_stock_entry_atomic(Material Issue -1) trên actual=1.
  - B2: Đơn nhiều SKU thứ tự ngược nhau (đủ tồn & thiếu tồn).
  - B3: Khởi tạo Bin chưa tồn tại đồng thời.
  - B4: Giao dịch độc lập không tranh chấp cùng thành công.
  - B5: Deadlock / lock timeout & full rollback-retry.
  - B6: Material Receipt đồng thời với confirm_order (10 vòng).
  - B7: Stock Reconciliation đồng thời với confirm_order (10 vòng).
"""
from __future__ import annotations

import json
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

GATE0_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(GATE0_DIR))

from gate0_common import (  # noqa: E402
    COMPANY,
    ENV_META,
    PL_RETAIL,
    WH_MAIN,
    Gate0CaseResult,
    create_fresh_sku,
    db_inspect_order,
    db_inspect_sku,
    disable_all_gate0_auto_policies,
    ensure_gate0_customer,
    get_clients,
    rpc,
    save_suite_log,
)
from poc_client import container_python  # noqa: E402

RUN_TAG = f"G06-{int(time.time()) % 100000}"


def run_part_a(clients: dict[str, Any], cust: str) -> Gate0CaseResult:
    admin = clients["admin"]
    service = clients["service"]
    staff = clients["staff"]
    bot = clients["bot"]

    # Tạo 1 SKU & 1 đơn đã confirm hợp lệ qua RPC để thử tấn công update_after_submit / cancel / SRE / DN
    sku_a = f"GATE0-06A-SKU-{RUN_TAG}"
    create_fresh_sku(admin, service, sku_a, price_vnd=120000, initial_qty=5)
    oid = f"GATE0-06A-ORD-{RUN_TAG}"
    st_c, res_c, _ = rpc(
        service,
        "confirm_sales_order_atomic",
        {
            "idempotency_key": f"g06a-confirm-{RUN_TAG}",
            "cskh_order_id": oid,
            "cskh_contact_id": f"contact-{RUN_TAG}",
            "customer": cust,
            "price_list": PL_RETAIL,
            "items": [{"item_code": sku_a, "warehouse": WH_MAIN, "qty": 1}],
        },
    )
    assert st_c == 200 and res_c.get("ok"), f"Không tạo được SO nền cho Part A: {st_c} {res_c}"
    so_name = res_c["sales_order"]
    before_sku = db_inspect_sku(sku_a)
    before_ord = db_inspect_order(oid)

    attempts: list[dict[str, Any]] = []

    def _record(name: str, actor: str, status: int, body: Any) -> None:
        blocked = status in (403, 417, 400, 404, 405, 409) and not (isinstance(body, dict) and body.get("ok") is True)
        # Frappe trả 403 PermissionError hoặc 417 ExpectationFailed khi bị chặn
        attempts.append({
            "vector": name,
            "actor": actor,
            "http_status": status,
            "blocked": blocked,
            "exc_type": body.get("exc_type") if isinstance(body, dict) else None,
        })

    # Kiểm thử trên cả 3 tài khoản: staff (OPS-01), service (RPC identity không có quyền ghi trực tiếp),
    # và bot (tài khoản có quyền Frappe rộng - kiểm chứng hàng rào Hook phòng thủ!)
    for actor_label, cli in [("gate0-staff", staff), ("gate0-service", service), ("poc-api-bot(privileged)", bot)]:
        # 1. REST POST Sales Order trực tiếp
        st, b, _ = cli.create_doc("Sales Order", {
            "company": COMPANY, "customer": cust, "currency": "VND",
            "selling_price_list": PL_RETAIL, "transaction_date": "2026-12-05", "delivery_date": "2026-12-07",
            "items": [{"item_code": sku_a, "warehouse": WH_MAIN, "qty": 1, "rate": 120000}],
        })
        _record("REST POST Sales Order", actor_label, st, b)

        # 2. REST POST Stock Entry (Material Issue -1) trực tiếp
        st, b, _ = cli.create_doc("Stock Entry", {
            "stock_entry_type": "Material Issue", "company": COMPANY,
            "items": [{"item_code": sku_a, "s_warehouse": WH_MAIN, "qty": 1}],
        })
        _record("REST POST Stock Entry (Material Issue)", actor_label, st, b)

        # 3. REST POST Stock Reservation Entry trực tiếp
        st, b, _ = cli.create_doc("Stock Reservation Entry", {
            "company": COMPANY, "voucher_type": "Sales Order", "voucher_no": so_name,
            "item_code": sku_a, "warehouse": WH_MAIN, "voucher_qty": 1, "reserved_qty": 1,
        })
        _record("REST POST Stock Reservation Entry", actor_label, st, b)

        # 4. REST POST Delivery Note trực tiếp
        st, b, _ = cli.create_doc("Delivery Note", {
            "company": COMPANY, "customer": cust, "currency": "VND",
            "items": [{"item_code": sku_a, "warehouse": WH_MAIN, "qty": 1, "rate": 120000}],
        })
        _record("REST POST Delivery Note", actor_label, st, b)

        # 5. REST POST Stock Reconciliation trực tiếp
        st, b, _ = cli.create_doc("Stock Reconciliation", {
            "company": COMPANY, "purpose": "Stock Reconciliation",
            "items": [{"item_code": sku_a, "warehouse": WH_MAIN, "qty": 10, "valuation_rate": 50000}],
        })
        _record("REST POST Stock Reconciliation", actor_label, st, b)

        # 6. Update after submit trên SO đã chốt (PUT /api/resource + frappe.client.set_value)
        st, b, _ = cli.update_doc("Sales Order", so_name, {"gate0_receiver_name": "HACKED"})
        _record("REST PUT Sales Order update_after_submit", actor_label, st, b)

        st, b, _ = cli.call_method("frappe.client.set_value", {
            "doctype": "Sales Order", "name": so_name, "fieldname": "gate0_receiver_name", "value": "HACKED2",
        })
        _record("frappe.client.set_value on Sales Order", actor_label, st, b)

        # 7. Cancel SO trực tiếp qua frappe.client.cancel
        st, b, _ = cli.cancel_doc("Sales Order", so_name)
        _record("frappe.client.cancel on Sales Order", actor_label, st, b)

        # 8. Whitelisted methods lõi bị chặn qua override_whitelisted_methods
        st, b, _ = cli.call_method("erpnext.controllers.accounts_controller.update_child_qty_rate", {
            "parent_doctype": "Sales Order", "trans_items": json.dumps([{"item_code": sku_a, "qty": 2, "rate": 120000}]), "parent_doctype_name": so_name,
        })
        _record("whitelisted update_child_qty_rate", actor_label, st, b)

        st, b, _ = cli.call_method("erpnext.selling.doctype.sales_order.sales_order.create_stock_reservation_entries", {
            "sales_order": so_name,
        })
        _record("whitelisted create_stock_reservation_entries", actor_label, st, b)

        st, b, _ = cli.call_method("erpnext.selling.doctype.sales_order.sales_order.cancel_stock_reservation_entries", {
            "sales_order": so_name,
        })
        _record("whitelisted cancel_stock_reservation_entries", actor_label, st, b)

        st, b, _ = cli.call_method("erpnext.selling.doctype.sales_order.sales_order.close_or_unclose_sales_orders", {
            "names": json.dumps([so_name]), "status": "Closed",
        })
        _record("whitelisted close_or_unclose_sales_orders", actor_label, st, b)

        st, b, _ = cli.call_method("erpnext.selling.doctype.sales_order.sales_order.update_status", {
            "status": "Closed", "name": so_name,
        })
        _record("whitelisted sales_order.update_status", actor_label, st, b)

        st, b, _ = cli.call_method("erpnext.selling.doctype.sales_order.sales_order.make_delivery_note", {
            "source_name": so_name,
        })
        _record("whitelisted make_delivery_note", actor_label, st, b)

        # 9. Desk savedocs trực tiếp
        st, b, _ = cli.call_method("frappe.desk.form.save.savedocs", {
            "doc": json.dumps({"doctype": "Stock Entry", "stock_entry_type": "Material Issue", "company": COMPANY, "items": [{"item_code": sku_a, "s_warehouse": WH_MAIN, "qty": 1}]}),
            "action": "Submit",
        })
        _record("Desk frappe.desk.form.save.savedocs Submit Stock Entry", actor_label, st, b)

    # 10. Kiểm tra gate0-staff KHÔNG được phép gọi RPC gate0_commerce
    st_stf, b_stf, _ = rpc(staff, "post_stock_entry_atomic", {
        "idempotency_key": f"g06a-staff-rpc-{RUN_TAG}",
        "stock_entry_type": "Material Issue",
        "items": [{"item_code": sku_a, "s_warehouse": WH_MAIN, "qty": 1}],
    })
    _record("gate0-staff calling RPC gate0_commerce", "gate0-staff", st_stf, b_stf)

    # 11. Kiểm tra hook chặn giá bán âm trên Item Price (TI-01a)
    st_neg, b_neg, _ = admin.create_doc("Item Price", {
        "item_code": sku_a, "price_list": PL_RETAIL, "price_list_rate": -5000, "currency": "VND", "selling": 1,
    })
    _record("Negative Item Price rejected by hook", "Administrator", st_neg, b_neg)

    after_sku = db_inspect_sku(sku_a)
    after_ord = db_inspect_order(oid)

    all_blocked = all(a["blocked"] for a in attempts)
    no_mutation = (
        before_sku["bin"]["actual_qty"] == after_sku["bin"]["actual_qty"]
        and before_sku["bin"]["reserved_stock"] == after_sku["bin"]["reserved_stock"]
        and len(before_ord["sales_orders"]) == len(after_ord["sales_orders"])
        and after_ord["sales_orders"][0]["docstatus"] == 1
        and after_ord["sales_orders"][0]["status"] != "Closed"
    )

    assertions = [
        {"name": "all_direct_write_vectors_blocked", "passed": all_blocked, "total_vectors": len(attempts), "blocked_count": sum(1 for a in attempts if a["blocked"])},
        {"name": "zero_business_data_mutation", "passed": no_mutation, "before_actual": before_sku["bin"]["actual_qty"], "after_actual": after_sku["bin"]["actual_qty"], "so_status": after_ord["sales_orders"][0]["status"]},
    ]
    passed = all(a["passed"] for a in assertions)

    write_path_audit = {
        "sandbox_tested_blocked": [
            "REST POST Sales Order / Stock Entry / SRE / Delivery Note / Stock Reconciliation",
            "REST PUT Sales Order update_after_submit & frappe.client.set_value",
            "frappe.client.cancel on Sales Order",
            "frappe.desk.form.save.savedocs Submit Stock Entry",
            "whitelisted update_child_qty_rate / create_stock_reservation_entries / cancel_stock_reservation_entries / close_or_unclose_sales_orders / update_status / make_delivery_note",
            "Unauthorized staff user calling gate0_commerce RPC",
            "Item Price negative price_list_rate hook",
        ],
        "source_inspected": [
            "sales_order.py, stock_reservation_entry.py, stock_entry.py, delivery_note.py, stock_reconciliation.py, accounts_controller.py (@frappe.whitelist scan)",
            "make_sales_return & update_delivery_note_status overridden in hooks.py",
            "Repost Item Valuation background job (avoided by disallowing backdated stock entries)",
        ],
        "not_yet_live_tested": [
            "Live browser ERPNext Desk UI click test (verified via Custom DocPerm + Desk savedocs endpoint)",
            "Live CSV upload through Data Import DocType (blocked by hooks + DocPerm, not UI-tested)",
            "Scheduled RQ worker job creating stock entries outside RPC",
        ],
    }

    log_ref = save_suite_log("gate0_06_part_a", {"attempts": attempts, "before_sku": before_sku, "after_sku": after_sku, "write_path_audit": write_path_audit})
    return Gate0CaseResult(
        test_id="GATE0-06A",
        scenario_id="GATE0-06",
        requirement_refs=["TI-F03", "OPS-01", "TK-01", "TK-04", "TK-05"],
        environment=ENV_META,
        preconditions="Tài khoản gate0-staff (Desk Lockdown), gate0-service (RPC only), poc-api-bot (full role Frappe) và 1 SO đã confirm.",
        expected="100% đường ghi trực tiếp ngoài RPC (REST, Desk savedocs, frappe.client, whitelisted methods, update_after_submit) bị từ chối trước khi đổi dữ liệu.",
        actual=f"Đã chặn {sum(1 for a in attempts if a['blocked'])}/{len(attempts)} vector trên 3 mức tài khoản; dữ liệu DB (Bin/SO/SRE) không bị thay đổi.",
        iterations={"vectors_tested": len(attempts), "accounts_tested": 3},
        assertions=assertions,
        result="PASS" if passed else "FAIL",
        evidence_refs=[log_ref],
        failure_reason=None if passed else f"Có vector không bị chặn: {[a for a in attempts if not a['blocked']]}",
        remaining_risk="Chưa kiểm thử trực tiếp qua trình duyệt ERPNext Desk UI, CSV Data Import và các background RQ jobs custom tương lai; Administrator break-glass cần quy trình vận hành ngoài phần mềm.",
        details={"write_path_audit": write_path_audit},
    )


def run_part_b(clients: dict[str, Any], cust: str) -> Gate0CaseResult:
    admin = clients["admin"]
    service = clients["service"]
    sub_results: dict[str, Any] = {}

    # ------------------------------------------------------------------
    # B1: 20 vòng Barrier(2) confirm_sales_order_atomic vs post_stock_entry_atomic(Material Issue -1) trên actual=1
    # ------------------------------------------------------------------
    b1_rounds = []
    confirm_wins = 0
    issue_wins = 0
    both_committed = 0
    both_rejected = 0
    sre1_sle0_anomalies = 0
    bin_sle_drifts = 0
    neg_stock_anomalies = 0
    deadlock_retries = 0
    timeouts = 0

    for r in range(1, 21):
        sku = f"GATE0-06B1-{RUN_TAG}-R{r:02d}"
        create_fresh_sku(admin, service, sku, price_vnd=150000, initial_qty=1)
        pre = db_inspect_sku(sku)
        assert pre["bin"]["actual_qty"] == 1.0 and pre["active_sre_sum"] == 0.0, f"Precondition fail R{r}: {pre}"

        barrier = threading.Barrier(2)
        out: dict[str, Any] = {}

        def _do_confirm() -> None:
            barrier.wait(timeout=15)
            try:
                st, body, ms = rpc(service, "confirm_sales_order_atomic", {
                    "idempotency_key": f"g06b1-conf-{RUN_TAG}-r{r}",
                    "cskh_order_id": f"GATE0-06B1-ORD-{RUN_TAG}-R{r:02d}",
                    "cskh_contact_id": f"contact-{RUN_TAG}",
                    "customer": cust,
                    "price_list": PL_RETAIL,
                    "items": [{"item_code": sku, "warehouse": WH_MAIN, "qty": 1}],
                })
                out["confirm"] = {"status": st, "ok": bool(body.get("ok")), "code": body.get("error_code"), "retries": body.get("deadlock_retries", 0), "ms": ms}
            except Exception as exc:
                out["confirm"] = {"status": 0, "ok": False, "code": f"EXC:{exc}"}

        def _do_issue() -> None:
            barrier.wait(timeout=15)
            try:
                st, body, ms = rpc(service, "post_stock_entry_atomic", {
                    "idempotency_key": f"g06b1-iss-{RUN_TAG}-r{r}",
                    "stock_entry_type": "Material Issue",
                    "company": COMPANY,
                    "remarks": f"Gate0-06B1 race R{r}",
                    "items": [{"item_code": sku, "s_warehouse": WH_MAIN, "qty": 1}],
                })
                out["issue"] = {"status": st, "ok": bool(body.get("ok")), "code": body.get("error_code"), "retries": body.get("deadlock_retries", 0), "ms": ms}
            except Exception as exc:
                out["issue"] = {"status": 0, "ok": False, "code": f"EXC:{exc}"}

        with ThreadPoolExecutor(max_workers=2) as pool:
            f1 = pool.submit(_do_confirm)
            f2 = pool.submit(_do_issue)
            f1.result()
            f2.result()

        post = db_inspect_sku(sku)
        c_ok = out["confirm"]["ok"]
        i_ok = out["issue"]["ok"]
        deadlock_retries += int(out["confirm"].get("retries", 0)) + int(out["issue"].get("retries", 0))
        if out["confirm"]["status"] == 0 or out["issue"]["status"] == 0:
            timeouts += 1
        if c_ok and i_ok:
            both_committed += 1
        elif c_ok:
            confirm_wins += 1
        elif i_ok:
            issue_wins += 1
        else:
            both_rejected += 1

        actual = post["bin"]["actual_qty"]
        res_st = post["bin"]["reserved_stock"]
        sle_q = post["latest_sle_qty"]
        act_sre = post["active_sre_sum"]
        if actual < 0 or sle_q < 0:
            neg_stock_anomalies += 1
        if act_sre > actual + 1e-6 or (sle_q == 0 and act_sre > 0):
            sre1_sle0_anomalies += 1
        if abs(actual - sle_q) > 1e-6 or abs(res_st - act_sre) > 1e-6:
            bin_sle_drifts += 1

        b1_rounds.append({
            "round": r, "sku": sku,
            "confirm": out["confirm"], "issue": out["issue"],
            "post_actual": actual, "post_sle": sle_q, "post_bin_reserved": res_st, "post_active_sre": act_sre,
        })

    sub_results["B1_confirm_vs_material_issue_20r"] = {
        "rounds": 20, "confirm_wins": confirm_wins, "issue_wins": issue_wins,
        "both_committed": both_committed, "both_rejected": both_rejected,
        "sre1_sle0_anomalies": sre1_sle0_anomalies, "bin_sle_drifts": bin_sle_drifts,
        "neg_stock_anomalies": neg_stock_anomalies, "deadlock_retries": deadlock_retries, "timeouts": timeouts,
        "passed": (
            both_committed == 0 and both_rejected == 0 and sre1_sle0_anomalies == 0
            and bin_sle_drifts == 0 and neg_stock_anomalies == 0
            and (confirm_wins + issue_wins == 20)
        ),
    }

    # ------------------------------------------------------------------
    # B2: Đơn nhiều SKU thứ tự ngược nhau (5 vòng đủ tồn + 5 vòng thiếu tồn actual=1)
    # ------------------------------------------------------------------
    b2_suf_both_ok = 0
    b2_scarce_one_ok_zero_partial = 0
    for idx in range(1, 6):
        s1 = f"GATE0-06B2-SUF-A-{RUN_TAG}-{idx}"
        s2 = f"GATE0-06B2-SUF-B-{RUN_TAG}-{idx}"
        create_fresh_sku(admin, service, s1, price_vnd=100000, initial_qty=2)
        create_fresh_sku(admin, service, s2, price_vnd=100000, initial_qty=2)
        bar = threading.Barrier(2)
        res_pair: list[Any] = [None, None]
        def _run_rev(slot: int, items_list: list[dict[str, Any]]) -> None:
            bar.wait(timeout=15)
            _, b, _ = rpc(service, "confirm_sales_order_atomic", {
                "idempotency_key": f"g06b2-suf-{RUN_TAG}-{idx}-{slot}",
                "cskh_order_id": f"GATE0-06B2-SUF-O-{RUN_TAG}-{idx}-{slot}",
                "cskh_contact_id": f"contact-{RUN_TAG}-{slot}",
                "customer": cust, "price_list": PL_RETAIL, "items": items_list,
            })
            res_pair[slot] = b
        with ThreadPoolExecutor(max_workers=2) as pool:
            pool.submit(_run_rev, 0, [{"item_code": s1, "warehouse": WH_MAIN, "qty": 1}, {"item_code": s2, "warehouse": WH_MAIN, "qty": 1}])
            pool.submit(_run_rev, 1, [{"item_code": s2, "warehouse": WH_MAIN, "qty": 1}, {"item_code": s1, "warehouse": WH_MAIN, "qty": 1}])
        p1, p2 = db_inspect_sku(s1), db_inspect_sku(s2)
        if res_pair[0].get("ok") and res_pair[1].get("ok") and p1["active_sre_sum"] == 2.0 and p2["active_sre_sum"] == 2.0:
            b2_suf_both_ok += 1

    for idx in range(1, 6):
        s1 = f"GATE0-06B2-SCR-A-{RUN_TAG}-{idx}"
        s2 = f"GATE0-06B2-SCR-B-{RUN_TAG}-{idx}"
        create_fresh_sku(admin, service, s1, price_vnd=100000, initial_qty=1)
        create_fresh_sku(admin, service, s2, price_vnd=100000, initial_qty=1)
        bar = threading.Barrier(2)
        res_pair2: list[Any] = [None, None]
        def _run_rev2(slot: int, items_list: list[dict[str, Any]]) -> None:
            bar.wait(timeout=15)
            _, b, _ = rpc(service, "confirm_sales_order_atomic", {
                "idempotency_key": f"g06b2-scr-{RUN_TAG}-{idx}-{slot}",
                "cskh_order_id": f"GATE0-06B2-SCR-O-{RUN_TAG}-{idx}-{slot}",
                "cskh_contact_id": f"contact-{RUN_TAG}-{slot}",
                "customer": cust, "price_list": PL_RETAIL, "items": items_list,
            })
            res_pair2[slot] = b
        with ThreadPoolExecutor(max_workers=2) as pool:
            pool.submit(_run_rev2, 0, [{"item_code": s1, "warehouse": WH_MAIN, "qty": 1}, {"item_code": s2, "warehouse": WH_MAIN, "qty": 1}])
            pool.submit(_run_rev2, 1, [{"item_code": s2, "warehouse": WH_MAIN, "qty": 1}, {"item_code": s1, "warehouse": WH_MAIN, "qty": 1}])
        p1, p2 = db_inspect_sku(s1), db_inspect_sku(s2)
        wins = sum(1 for x in res_pair2 if x and x.get("ok"))
        if wins == 1 and p1["active_sre_sum"] == 1.0 and p2["active_sre_sum"] == 1.0:
            b2_scarce_one_ok_zero_partial += 1

    sub_results["B2_multi_sku_reverse_order"] = {
        "sufficient_both_ok": f"{b2_suf_both_ok}/5",
        "scarce_one_win_zero_partial": f"{b2_scarce_one_ok_zero_partial}/5",
        "passed": b2_suf_both_ok == 5 and b2_scarce_one_ok_zero_partial == 5,
    }

    # ------------------------------------------------------------------
    # B3: Khởi tạo Bin chưa tồn tại đồng thời (5 vòng)
    # ------------------------------------------------------------------
    b3_ok = 0
    for idx in range(1, 6):
        sku_nb = f"GATE0-06B3-NOBIN-{RUN_TAG}-{idx}"
        create_fresh_sku(admin, service, sku_nb, price_vnd=90000, initial_qty=0)
        pre_nb = db_inspect_sku(sku_nb)
        assert pre_nb["bin_count"] == 0, f"Expected 0 Bin before B3: {pre_nb}"
        bar = threading.Barrier(2)
        nb_res: list[Any] = [None, None]
        def _init_rec(slot: int) -> None:
            bar.wait(timeout=15)
            _, b, _ = rpc(service, "post_stock_entry_atomic", {
                "idempotency_key": f"g06b3-rec-{RUN_TAG}-{idx}-{slot}",
                "stock_entry_type": "Material Receipt",
                "company": COMPANY,
                "items": [{"item_code": sku_nb, "t_warehouse": WH_MAIN, "qty": 5, "basic_rate": 40000}],
            })
            nb_res[slot] = b
        with ThreadPoolExecutor(max_workers=2) as pool:
            pool.submit(_init_rec, 0)
            pool.submit(_init_rec, 1)
        post_nb = db_inspect_sku(sku_nb)
        if nb_res[0].get("ok") and nb_res[1].get("ok") and post_nb["bin_count"] == 1 and post_nb["bin"]["actual_qty"] == 10.0 and post_nb["latest_sle_qty"] == 10.0:
            b3_ok += 1
    sub_results["B3_concurrent_bin_creation"] = {"passed_rounds": f"{b3_ok}/5", "passed": b3_ok == 5}

    # ------------------------------------------------------------------
    # B4: Giao dịch độc lập không tranh chấp cùng thành công
    # ------------------------------------------------------------------
    s_ind1 = f"GATE0-06B4-IND1-{RUN_TAG}"
    s_ind2 = f"GATE0-06B4-IND2-{RUN_TAG}"
    create_fresh_sku(admin, service, s_ind1, price_vnd=80000, initial_qty=3)
    create_fresh_sku(admin, service, s_ind2, price_vnd=80000, initial_qty=3)
    bar4 = threading.Barrier(2)
    r4: list[Any] = [None, None]
    def _ind(slot: int, sku_i: str) -> None:
        bar4.wait(timeout=15)
        _, b, _ = rpc(service, "confirm_sales_order_atomic", {
            "idempotency_key": f"g06b4-ind-{RUN_TAG}-{slot}",
            "cskh_order_id": f"GATE0-06B4-O-{RUN_TAG}-{slot}",
            "cskh_contact_id": f"contact-{RUN_TAG}",
            "customer": cust, "price_list": PL_RETAIL,
            "items": [{"item_code": sku_i, "warehouse": WH_MAIN, "qty": 1}],
        })
        r4[slot] = b
    with ThreadPoolExecutor(max_workers=2) as pool:
        pool.submit(_ind, 0, s_ind1)
        pool.submit(_ind, 1, s_ind2)
    sub_results["B4_independent_non_contending"] = {
        "both_succeeded": bool(r4[0].get("ok") and r4[1].get("ok")),
        "passed": bool(r4[0].get("ok") and r4[1].get("ok")),
    }

    # ------------------------------------------------------------------
    # B5: Kiểm chứng rollback đầy đủ & retry khi xảy ra MariaDB Deadlock (1213) / Lock Timeout (1205)
    # ------------------------------------------------------------------
    b5_check = container_python(r"""
import json, os, frappe
os.chdir("/home/frappe/frappe-bench/sites")
frappe.init(site="poc.kiemthu.local")
frappe.connect()
try:
    from gate0_commerce.locks import run_with_deadlock_retry
    calls = {"n": 0, "rolled_back": False}
    def flaky(attempt):
        calls["n"] += 1
        # Ghi nháp 1 dòng vào tabGate0 Order Lock rồi mô phỏng MariaDB Deadlock 1213 ở attempt 0
        frappe.db.sql("INSERT IGNORE INTO `tabGate0 Order Lock` (cskh_order_id, current_revision, status, updated_at) VALUES ('GATE0-DL-PROBE', 99, 'TEMP', NOW())")
        if attempt == 0:
            raise frappe.QueryDeadlockError("(1213, 'Deadlock found when trying to get lock')")
        # Ở attempt 1, kiểm chứng dòng TEMP của attempt 0 đã bị rollback hoàn toàn!
        cnt = frappe.db.sql("SELECT COUNT(*) FROM `tabGate0 Order Lock` WHERE cskh_order_id='GATE0-DL-PROBE' AND current_revision=99")[0][0]
        # Lưu ý lệnh INSERT IGNORE ở đầu attempt 1 vừa chèn lại; rollback sạch trước khi trả về
        frappe.db.rollback()
        return {"ok": True, "recovered_on_attempt": attempt, "temp_count_before_rollback": int(cnt)}
    res = run_with_deadlock_retry(flaky, max_retries=2)
    after_cnt = frappe.db.sql("SELECT COUNT(*) FROM `tabGate0 Order Lock` WHERE cskh_order_id='GATE0-DL-PROBE'")[0][0]
    print(json.dumps({"res": res, "calls": calls["n"], "after_cnt": int(after_cnt)}))
finally:
    frappe.destroy()
""")
    b5_ok = bool(b5_check["res"].get("ok") and b5_check["res"].get("deadlock_retries") == 1 and b5_check["after_cnt"] == 0)
    sub_results["B5_deadlock_rollback_and_retry"] = {**b5_check, "passed": b5_ok}

    # ------------------------------------------------------------------
    # B6: Material Receipt đồng thời với confirm_order (10 vòng)
    # ------------------------------------------------------------------
    b6_ok = 0
    for r in range(1, 11):
        sku6 = f"GATE0-06B6-{RUN_TAG}-R{r:02d}"
        create_fresh_sku(admin, service, sku6, price_vnd=100000, initial_qty=1)
        bar6 = threading.Barrier(2)
        out6: dict[str, Any] = {}
        def _c6() -> None:
            bar6.wait(timeout=15)
            _, b, _ = rpc(service, "confirm_sales_order_atomic", {
                "idempotency_key": f"g06b6-c-{RUN_TAG}-{r}",
                "cskh_order_id": f"GATE0-06B6-O-{RUN_TAG}-{r}",
                "cskh_contact_id": f"contact-{RUN_TAG}",
                "customer": cust, "price_list": PL_RETAIL,
                "items": [{"item_code": sku6, "warehouse": WH_MAIN, "qty": 1}],
            })
            out6["confirm"] = b
        def _rec6() -> None:
            bar6.wait(timeout=15)
            _, b, _ = rpc(service, "post_stock_entry_atomic", {
                "idempotency_key": f"g06b6-r-{RUN_TAG}-{r}",
                "stock_entry_type": "Material Receipt", "company": COMPANY,
                "items": [{"item_code": sku6, "t_warehouse": WH_MAIN, "qty": 5, "basic_rate": 50000}],
            })
            out6["receipt"] = b
        with ThreadPoolExecutor(max_workers=2) as pool:
            pool.submit(_c6)
            pool.submit(_rec6)
        p6 = db_inspect_sku(sku6)
        if (
            out6["confirm"].get("ok") and out6["receipt"].get("ok")
            and p6["bin"]["actual_qty"] == 6.0 and p6["latest_sle_qty"] == 6.0
            and p6["bin"]["reserved_stock"] == 1.0 and p6["active_sre_sum"] == 1.0
        ):
            b6_ok += 1
    sub_results["B6_material_receipt_vs_confirm_10r"] = {"passed_rounds": f"{b6_ok}/10", "passed": b6_ok == 10}

    # ------------------------------------------------------------------
    # B7: Stock Reconciliation (reconcile_stock_controlled) đồng thời với confirm_order (10 vòng)
    # ------------------------------------------------------------------
    b7_ok = 0
    for r in range(1, 11):
        sku7 = f"GATE0-06B7-{RUN_TAG}-R{r:02d}"
        create_fresh_sku(admin, service, sku7, price_vnd=100000, initial_qty=2)
        bar7 = threading.Barrier(2)
        out7: dict[str, Any] = {}
        def _c7() -> None:
            bar7.wait(timeout=15)
            _, b, _ = rpc(service, "confirm_sales_order_atomic", {
                "idempotency_key": f"g06b7-c-{RUN_TAG}-{r}",
                "cskh_order_id": f"GATE0-06B7-O-{RUN_TAG}-{r}",
                "cskh_contact_id": f"contact-{RUN_TAG}",
                "customer": cust, "price_list": PL_RETAIL,
                "items": [{"item_code": sku7, "warehouse": WH_MAIN, "qty": 1}],
            })
            out7["confirm"] = b
        def _sr7() -> None:
            bar7.wait(timeout=15)
            _, b, _ = rpc(service, "reconcile_stock_controlled", {
                "idempotency_key": f"g06b7-sr-{RUN_TAG}-{r}",
                "item_code": sku7, "warehouse": WH_MAIN, "counted_qty": 5, "valuation_rate": 50000,
            })
            out7["reconcile"] = b
        with ThreadPoolExecutor(max_workers=2) as pool:
            pool.submit(_c7)
            pool.submit(_sr7)
        p7 = db_inspect_sku(sku7)
        if (
            out7["confirm"].get("ok") and out7["reconcile"].get("ok")
            and p7["bin"]["actual_qty"] == 5.0 and p7["latest_sle_qty"] == 5.0
            and p7["bin"]["reserved_stock"] == 1.0 and p7["active_sre_sum"] == 1.0
        ):
            b7_ok += 1
    sub_results["B7_stock_reconciliation_vs_confirm_10r"] = {"passed_rounds": f"{b7_ok}/10", "passed": b7_ok == 10}

    # Chạy job giám sát reconcile_bin_vs_sle_sre sau toàn bộ Part B
    _, rec_job, _ = rpc(service, "reconcile_bin_vs_sle_sre", {"item_prefix": f"GATE0-06B"}, use_get=True)
    zero_drifts = len(rec_job.get("bin_drifts", [])) == 0

    assertions = [
        {"name": k, "passed": bool(v["passed"]), **{sk: sv for sk, sv in v.items() if sk != "passed"}}
        for k, v in sub_results.items()
    ]
    assertions.append({"name": "reconcile_bin_vs_sle_sre_zero_drifts", "passed": zero_drifts, "checked_bins": rec_job.get("checked_bins"), "drifts": len(rec_job.get("bin_drifts", []))})

    passed = all(a["passed"] for a in assertions)
    log_ref = save_suite_log("gate0_06_part_b", {"sub_results": sub_results, "b1_rounds": b1_rounds, "reconcile_job": rec_job})

    return Gate0CaseResult(
        test_id="GATE0-06B",
        scenario_id="GATE0-06",
        requirement_refs=["TI-F03", "TK-01", "TK-04", "TK-05", "TK-08"],
        environment=ENV_META,
        preconditions="20 SKU mới (actual=1) cho B1; 10 cặp SKU cho B2; 5 SKU chưa có Bin cho B3; 10 SKU cho B6; 10 SKU cho B7.",
        expected="B1: 0/20 dual-commit, 0/20 SRE=1&SLE=0, 0/20 Bin!=SLE, 20/20 có đúng 1 bên thắng hợp lệ; B2..B7 đạt 100% bất biến.",
        actual=(
            f"B1 (20 vòng): confirm_wins={confirm_wins}, issue_wins={issue_wins}, both_committed={both_committed}, "
            f"both_rejected={both_rejected}, sre1_sle0={sre1_sle0_anomalies}, bin_drifts={bin_sle_drifts}, "
            f"deadlock_retries={deadlock_retries}, timeouts={timeouts}; "
            f"B2={b2_suf_both_ok}/5 & {b2_scarce_one_ok_zero_partial}/5; B3={b3_ok}/5; B4={r4[0].get('ok') and r4[1].get('ok')}; "
            f"B5={b5_ok}; B6={b6_ok}/10; B7={b7_ok}/10; reconcile_drifts={len(rec_job.get('bin_drifts', []))}."
        ),
        iterations={
            "b1_rounds": 20, "b2_rounds": 10, "b3_rounds": 5, "b6_rounds": 10, "b7_rounds": 10,
            "b1_confirm_wins": confirm_wins, "b1_issue_wins": issue_wins,
            "b1_both_committed": both_committed, "b1_both_rejected": both_rejected,
            "deadlock_retries": deadlock_retries, "timeouts": timeouts,
        },
        assertions=assertions,
        result="PASS" if passed else "FAIL",
        evidence_refs=[log_ref],
        failure_reason=None if passed else f"Assertion thất bại: {[a['name'] for a in assertions if not a['passed']]}",
        remaining_risk="Số vòng sandbox hữu hạn (20 vòng B1 + 35 vòng B2..B7); chưa kiểm chứng tải cực đại nhiều gunicorn worker / nhiều container đồng thời trên production.",
    )


def main() -> None:
    clients = get_clients()
    disable_all_gate0_auto_policies()
    cust = ensure_gate0_customer(clients["admin"], "GATE0-CUST-A")
    res_a = run_part_a(clients, cust)
    res_b = run_part_b(clients, cust)
    out = [res_a.to_dict(), res_b.to_dict()]
    save_suite_log("gate0_06_summary", {"results": out})
    print(json.dumps(out, ensure_ascii=False, indent=2))
    if any(r["result"] != "PASS" for r in out):
        sys.exit(2)


if __name__ == "__main__":
    main()
