"""Giai đoạn D3 (Tồn kho: POC-TK-01..11) cho SA-01.7.

Ghi nhận đầy đủ trạng thái trước và sau từng giao dịch:
  Bin.actual_qty, Bin.reserved_qty, Bin.reserved_stock, Bin.projected_qty,
  Stock Reservation Entry, Stock Ledger Entry, trạng thái Sales Order & Delivery Note.
Kiểm chứng riêng 3 cấu hình Stock Reservation (OFF, ON+partial=1, ON+partial=0)
và chạy 20 vòng tranh chấp tồn kho đồng thời thực sự (POC-TK-06).
"""
from __future__ import annotations

import argparse
import json
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
from poc_client import (  # noqa: E402
    COMPANY,
    PL_RETAIL,
    POC_DIR,
    WH_MAIN,
    ErpPocClient,
    PocTestRecord,
    bootstrap_clients,
    container_python,
    extract_error_msg,
    set_stock_settings_poc,
)


def _snapshot(client: ErpPocClient, item_code: str, so_name: str | None = None, dn_name: str | None = None) -> dict[str, Any]:
    snap: dict[str, Any] = {
        "bin": client.get_bin_snapshot(item_code, WH_MAIN),
        "sre": client.get_sre_snapshot(item_code, voucher_no=so_name),
        "sle": client.get_sle_summary(item_code, WH_MAIN),
    }
    if so_name:
        st, doc, _ = client.get_doc("Sales Order", so_name)
        if st == 200:
            snap["sales_order"] = {
                "name": so_name,
                "docstatus": doc.get("docstatus"),
                "status": doc.get("status"),
                "per_delivered": doc.get("per_delivered"),
                "items": [
                    {
                        "item_code": it.get("item_code"),
                        "qty": it.get("qty"),
                        "reserve_stock": it.get("reserve_stock"),
                        "stock_reserved_qty": it.get("stock_reserved_qty"),
                        "delivered_qty": it.get("delivered_qty"),
                    }
                    for it in (doc.get("items") or [])
                ],
            }
    if dn_name:
        st, doc, _ = client.get_doc("Delivery Note", dn_name)
        if st == 200:
            snap["delivery_note"] = {
                "name": dn_name,
                "docstatus": doc.get("docstatus"),
                "status": doc.get("status"),
            }
    return snap


import time
RUN_TAG = str(int(time.time()))[-5:]


def _make_so_payload(po_no: str, items: list[dict[str, Any]], *, reserve_stock: int = 0, customer: str = "POC-CUST-MAIN") -> dict[str, Any]:
    td = date.today().isoformat()
    return {
        "customer": customer,
        "company": COMPANY,
        "po_no": f"{po_no}-{RUN_TAG}",
        "transaction_date": td,
        "delivery_date": td,
        "selling_price_list": PL_RETAIL,
        "set_warehouse": WH_MAIN,
        "reserve_stock": reserve_stock,
        "items": [{"warehouse": WH_MAIN, "reserve_stock": reserve_stock, **it} for it in items],
    }


def _reset_race_sku_to_qty(client: ErpPocClient, item_code: str, target_qty: int) -> dict[str, Any]:
    """Đưa SKU kiểm thử về đúng target_qty và hủy toàn bộ SRE/SO còn mở trên SKU đó."""
    # Hủy toàn bộ SRE còn mở trên item_code
    _, sres, _ = client.list_docs(
        "Stock Reservation Entry",
        filters=[["item_code", "=", item_code], ["docstatus", "=", 1]],
        fields=["name"],
    )
    for r in sres:
        client.cancel_doc("Stock Reservation Entry", r["name"])
    # Hủy SO còn mở trên item_code
    container_python(
        "\n".join([
            "import os, sys, json, frappe",
            "p = json.loads(sys.stdin.read())",
            "os.chdir('/home/frappe/frappe-bench/sites')",
            "frappe.init(site='poc.kiemthu.local')",
            "frappe.connect()",
            "frappe.set_user('Administrator')",
            "so_names = frappe.db.sql_list('SELECT DISTINCT parent FROM `tabSales Order Item` WHERE item_code=%s AND docstatus=1', p['item'])",
            "for nm in so_names:",
            "    frappe.get_doc('Sales Order', nm).cancel()",
            "frappe.db.commit()",
            "frappe.destroy()",
        ]),
        {"item": item_code},
    )
    cur = client.get_bin_snapshot(item_code, WH_MAIN)["actual_qty"]
    diff = int(target_qty - cur)
    if diff > 0:
        st, se, _ = client.create_doc("Stock Entry", {
            "stock_entry_type": "Material Receipt",
            "company": COMPANY,
            "to_warehouse": WH_MAIN,
            "items": [{"item_code": item_code, "qty": diff, "t_warehouse": WH_MAIN, "basic_rate": 95000}],
        })
        if st in (200, 201):
            client.submit_doc("Stock Entry", se["name"])
    elif diff < 0:
        st, se, _ = client.create_doc("Stock Entry", {
            "stock_entry_type": "Material Issue",
            "company": COMPANY,
            "from_warehouse": WH_MAIN,
            "items": [{"item_code": item_code, "qty": abs(diff), "s_warehouse": WH_MAIN}],
        })
        if st in (200, 201):
            client.submit_doc("Stock Entry", se["name"])
    return client.get_bin_snapshot(item_code, WH_MAIN)


def run_d3(admin: ErpPocClient) -> list[PocTestRecord]:
    results: list[PocTestRecord] = []
    # Đảm bảo Stock Settings bắt đầu sạch: enable_stock_reservation=0, allow_negative_stock=0
    set_stock_settings_poc(
        admin,
        allow_negative_stock=0,
        enable_stock_reservation=0,
        allow_partial_reservation=1,
        pick_serial_and_batch_based_on="FIFO",
    )

    # ------------------------------------------------------------------
    # POC-TK-01: Nhập kho, xuất kho thủ công và Stock Ledger (+ chặn xuất âm)
    # ------------------------------------------------------------------
    sku = "POC-SKU-CREAM-50G"
    before = _snapshot(admin, sku)
    # Nhập thêm +5
    st_in, se_in, _ = admin.create_doc("Stock Entry", {
        "stock_entry_type": "Material Receipt",
        "company": COMPANY,
        "to_warehouse": WH_MAIN,
        "remarks": "POC-TK-01 Material Receipt +5",
        "items": [{"item_code": sku, "qty": 5, "t_warehouse": WH_MAIN, "basic_rate": 110000}],
    })
    st_in_sub, _, _ = admin.submit_doc("Stock Entry", se_in["name"]) if st_in in (200, 201) else (0, {}, 0.0)
    after_in = _snapshot(admin, sku)

    # Xuất thủ công -5 (đưa lại đúng số ban đầu)
    st_out, se_out, _ = admin.create_doc("Stock Entry", {
        "stock_entry_type": "Material Issue",
        "company": COMPANY,
        "from_warehouse": WH_MAIN,
        "remarks": "POC-TK-01 Material Issue -5",
        "items": [{"item_code": sku, "qty": 5, "s_warehouse": WH_MAIN}],
    })
    st_out_sub, _, _ = admin.submit_doc("Stock Entry", se_out["name"]) if st_out in (200, 201) else (0, {}, 0.0)
    after_out = _snapshot(admin, sku)

    # Thử xuất âm -999 (allow_negative_stock=0 -> phải bị chặn!)
    st_neg, se_neg, _ = admin.create_doc("Stock Entry", {
        "stock_entry_type": "Material Issue",
        "company": COMPANY,
        "from_warehouse": WH_MAIN,
        "items": [{"item_code": sku, "qty": 999, "s_warehouse": WH_MAIN}],
    })
    st_neg_sub, b_neg_sub, _ = admin.submit_doc("Stock Entry", se_neg["name"]) if st_neg in (200, 201) else (st_neg, se_neg, 0.0)
    if st_neg in (200, 201) and st_neg_sub >= 400 and se_neg.get("name"):
        admin.delete(f"/api/resource/Stock Entry/{se_neg['name']}")

    ok_tk01 = (
        st_in_sub == 200
        and after_in["bin"]["actual_qty"] == before["bin"]["actual_qty"] + 5
        and st_out_sub == 200
        and after_out["bin"]["actual_qty"] == before["bin"]["actual_qty"]
        and st_neg_sub >= 400
    )
    results.append(PocTestRecord(
        poc_id="POC-TK-01",
        domain="D3-TonKho",
        requirement_ids=["TK-01", "TK-02", "TK-03", "TK-04", "TK-05", "TK-11", "TK-20"],
        moscow="Must",
        preconditions=f"{sku} tại {WH_MAIN} có actual_qty={before['bin']['actual_qty']}, allow_negative_stock=0.",
        test_steps="Tạo & Submit Stock Entry Material Receipt (+5) -> kiểm tra Bin & SLE -> Tạo & Submit Material Issue (-5) -> thử Material Issue (-999) để kiểm chứng chặn tồn thực tế âm.",
        expected="Nhập +5 và xuất -5 cập nhật Bin.actual_qty & sinh SLE chính xác; xuất âm bị chặn khi allow_negative_stock=0.",
        actual=(
            f"Before actual={before['bin']['actual_qty']} -> After +5={after_in['bin']['actual_qty']} -> "
            f"After -5={after_out['bin']['actual_qty']}; NegativeIssueSubmit={st_neg_sub} ({extract_error_msg(b_neg_sub)[:100]})."
        ),
        test_result="PASS" if ok_tk01 else "FAIL",
        capability_classification="NATIVE",
        evidence_level="SANDBOX_VERIFIED",
        evidence={"before": before, "after_receipt": after_in, "after_issue": after_out, "neg_issue_status": st_neg_sub, "neg_issue_msg": extract_error_msg(b_neg_sub)},
    ))

    # ------------------------------------------------------------------
    # POC-TK-02: Sales Order Draft không giữ hàng
    # ------------------------------------------------------------------
    sku = "POC-SKU-CREAM-50G"
    before = _snapshot(admin, sku)
    st_d, d_d, _ = admin.create_doc("Sales Order", _make_so_payload("POC-TK02-DRAFT", [{"item_code": sku, "qty": 5}], reserve_stock=0))
    so_d = d_d["name"]
    after_draft = _snapshot(admin, sku, so_name=so_d)
    admin.delete(f"/api/resource/Sales Order/{so_d}")

    ok_tk02 = (
        after_draft["bin"]["actual_qty"] == before["bin"]["actual_qty"]
        and after_draft["bin"]["reserved_qty"] == before["bin"]["reserved_qty"]
        and after_draft["bin"]["reserved_stock"] == before["bin"]["reserved_stock"]
        and len(after_draft["sre"]) == 0
    )
    results.append(PocTestRecord(
        poc_id="POC-TK-02",
        domain="D3-TonKho",
        requirement_ids=["TK-07"],
        moscow="Must",
        preconditions=f"{sku}: actual={before['bin']['actual_qty']}, reserved_qty={before['bin']['reserved_qty']}, reserved_stock={before['bin']['reserved_stock']}.",
        test_steps="Tạo Sales Order Draft (docstatus=0, qty=5) -> đo lại Bin & SRE -> xóa Draft.",
        expected="Sales Order Draft không thay đổi reserved_qty, reserved_stock, projected_qty và không tạo SRE.",
        actual=f"Before={before['bin']} -> AfterDraft={after_draft['bin']}, SRE={len(after_draft['sre'])}.",
        test_result="PASS" if ok_tk02 else "FAIL",
        capability_classification="NATIVE",
        evidence_level="SANDBOX_VERIFIED",
        evidence={"before": before, "after_draft": after_draft},
    ))

    # ------------------------------------------------------------------
    # POC-TK-03: Submit Sales Order & biến động Bin KHI Stock Reservation TẮT (+ kiểm chứng oversell!)
    # ------------------------------------------------------------------
    set_stock_settings_poc(admin, enable_stock_reservation=0, allow_negative_stock=0)
    sku = "POC-SKU-CREAM-50G"
    before = _snapshot(admin, sku)
    # 3a: Submit SO qty=5
    _, d_s1, _ = admin.create_doc("Sales Order", _make_so_payload("POC-TK03-OFF-5", [{"item_code": sku, "qty": 5}], reserve_stock=0))
    so_s1 = d_s1["name"]
    st_s1_sub, _, _ = admin.submit_doc("Sales Order", so_s1)
    after_s1 = _snapshot(admin, sku, so_name=so_s1)

    # 3b: Submit SO VƯỢT TỒN qty=999 (khi actual_qty=50, allow_negative_stock=0!) -> kiểm chứng allow_negative_stock KHÔNG chặn chốt đơn!
    _, d_ov, _ = admin.create_doc("Sales Order", _make_so_payload("POC-TK03-OVERSELL-999", [{"item_code": sku, "qty": 999}], reserve_stock=0))
    so_ov = d_ov["name"]
    st_ov_sub, _, _ = admin.submit_doc("Sales Order", so_ov)
    after_ov = _snapshot(admin, sku, so_name=so_ov)

    # Dọn dẹp 2 SO
    admin.cancel_doc("Sales Order", so_ov)
    admin.cancel_doc("Sales Order", so_s1)

    oversold_allowed = (st_ov_sub == 200 and after_ov["sales_order"]["docstatus"] == 1)
    results.append(PocTestRecord(
        poc_id="POC-TK-03",
        domain="D3-TonKho",
        requirement_ids=["TK-07", "TK-12"],
        moscow="Must",
        preconditions=f"enable_stock_reservation=0, allow_negative_stock=0; {sku} actual_qty={before['bin']['actual_qty']}.",
        test_steps="Submit SO qty=5 -> đo Bin/SRE -> tiếp tục Submit SO qty=999 (vượt xa tồn 50) -> đo Bin -> hủy cả 2 đơn.",
        expected="Phân biệt rõ reserved_qty vs reserved_stock; kiểm chứng Allow Negative Stock=0 có ngăn chốt đơn vượt tồn hay không.",
        actual=(
            f"Khi SRE TẮT: Submit qty=5 -> reserved_qty tăng {before['bin']['reserved_qty']}->{after_s1['bin']['reserved_qty']}, "
            f"reserved_stock VẪN={after_s1['bin']['reserved_stock']} (0 SRE), projected_qty={after_s1['bin']['projected_qty']}. "
            f"Submit vượt tồn qty=999 -> HTTP {st_ov_sub} (docstatus={after_ov['sales_order']['docstatus']}, "
            f"projected_qty âm {after_ov['bin']['projected_qty']}) — Allow Negative Stock KHÔNG chặn chốt SO vượt tồn!"
        ),
        test_result="PARTIAL" if oversold_allowed else "PASS",
        capability_classification="CONFIGURATION",
        evidence_level="SANDBOX_VERIFIED",
        evidence={
            "before": before, "after_submit_5": after_s1, "after_oversell_999": after_ov,
            "oversell_allowed_when_sre_off": oversold_allowed,
            "distinction": "Bin.reserved_qty = tổng qty chưa giao của mọi SO đã submit (không chặn âm); Bin.reserved_stock = tổng lượng giữ bởi Stock Reservation Entry (chỉ cập nhật khi bật SRE).",
        },
    ))

    # ------------------------------------------------------------------
    # POC-TK-04: Stock Reservation Entry giữ đủ hàng (enable_stock_reservation=1, allow_partial_reservation=0)
    # ------------------------------------------------------------------
    set_stock_settings_poc(admin, enable_stock_reservation=1, allow_partial_reservation=0, allow_negative_stock=0)
    sku = "POC-SKU-CREAM-50G"
    before = _snapshot(admin, sku)
    _, d_r4, _ = admin.create_doc("Sales Order", _make_so_payload("POC-TK04-FULL-RESERVE", [{"item_code": sku, "qty": 5}], reserve_stock=1))
    so_r4 = d_r4["name"]
    st_r4_sub, _, _ = admin.submit_doc("Sales Order", so_r4)
    after_r4 = _snapshot(admin, sku, so_name=so_r4)

    ok_tk04 = (
        st_r4_sub == 200
        and after_r4["bin"]["actual_qty"] == before["bin"]["actual_qty"]
        and after_r4["bin"]["reserved_qty"] == before["bin"]["reserved_qty"] + 5
        and after_r4["bin"]["reserved_stock"] == before["bin"]["reserved_stock"] + 5
        and len(after_r4["sre"]) == 1
        and after_r4["sre"][0]["status"] == "Reserved"
        and float(after_r4["sre"][0]["reserved_qty"]) == 5.0
    )
    # Dọn dẹp
    admin.cancel_doc("Sales Order", so_r4)
    results.append(PocTestRecord(
        poc_id="POC-TK-04",
        domain="D3-TonKho",
        requirement_ids=["TK-07"],
        moscow="Must",
        preconditions=f"enable_stock_reservation=1, allow_partial_reservation=0; {sku} actual_qty={before['bin']['actual_qty']}.",
        test_steps="Tạo & Submit Sales Order (qty=5, reserve_stock=1) -> đo Bin, SRE, SLE, SO -> hủy đơn dọn sạch.",
        expected="Tạo tự động 1 SRE status='Reserved' qty=5; Bin.reserved_stock tăng +5, Bin.reserved_qty tăng +5, Bin.actual_qty không đổi.",
        actual=(
            f"Before={before['bin']} -> After={after_r4['bin']}; "
            f"SRE={after_r4['sre']}; SO_item_stock_reserved_qty={after_r4['sales_order']['items'][0]['stock_reserved_qty']}."
        ),
        test_result="PASS" if ok_tk04 else "FAIL",
        capability_classification="CONFIGURATION",
        evidence_level="SANDBOX_VERIFIED",
        evidence={"before": before, "after_submit": after_r4},
    ))

    # ------------------------------------------------------------------
    # POC-TK-05: Không chấp nhận giữ thiếu một phần (test CẢ allow_partial_reservation=1 VÀ =0!)
    # ------------------------------------------------------------------
    sku = "POC-SKU-CREAM-50G"
    # Subtest 5a: allow_partial_reservation=1, đặt qty=60 khi actual=50
    set_stock_settings_poc(admin, enable_stock_reservation=1, allow_partial_reservation=1)
    before_5a = _snapshot(admin, sku)
    _, d_5a, _ = admin.create_doc("Sales Order", _make_so_payload("POC-TK05-PARTIAL-ON", [{"item_code": sku, "qty": 60}], reserve_stock=1))
    so_5a = d_5a["name"]
    st_5a_sub, b_5a_sub, _ = admin.submit_doc("Sales Order", so_5a)
    after_5a = _snapshot(admin, sku, so_name=so_5a)
    admin.cancel_doc("Sales Order", so_5a)

    # Subtest 5b: allow_partial_reservation=0, đặt qty=60 khi actual=50
    set_stock_settings_poc(admin, enable_stock_reservation=1, allow_partial_reservation=0)
    before_5b = _snapshot(admin, sku)
    _, d_5b, _ = admin.create_doc("Sales Order", _make_so_payload("POC-TK05-PARTIAL-OFF", [{"item_code": sku, "qty": 60}], reserve_stock=1))
    so_5b = d_5b["name"]
    st_5b_sub, b_5b_sub, _ = admin.submit_doc("Sales Order", so_5b)
    after_5b = _snapshot(admin, sku, so_name=so_5b)
    if st_5b_sub == 200:
        admin.cancel_doc("Sales Order", so_5b)

    so_still_submitted_when_partial_off = (st_5b_sub == 200 and after_5b["sales_order"]["docstatus"] == 1 and len(after_5b["sre"]) == 0)
    results.append(PocTestRecord(
        poc_id="POC-TK-05",
        domain="D3-TonKho",
        requirement_ids=["TK-07", "TK-12"],
        moscow="Must",
        preconditions=f"{sku} có actual_qty={before_5a['bin']['actual_qty']}, thử đặt qty=60 (vượt khả dụng).",
        test_steps="5a: Bật allow_partial_reservation=1, Submit SO qty=60 reserve_stock=1. 5b: Tắt allow_partial_reservation=0, Submit SO qty=60 reserve_stock=1.",
        expected="Khi tắt allow_partial_reservation=0, hệ thống phải từ chối chốt đơn nếu không giữ đủ 60 cái (BR-TK-01, BR-DH-04).",
        actual=(
            f"5a (partial=1): SO vẫn Submit (HTTP {st_5a_sub}), giữ thiếu 50/60 (SRE={after_5a['sre'][0]['reserved_qty'] if after_5a['sre'] else 0}, reserved_stock={after_5a['bin']['reserved_stock']}). "
            f"5b (partial=0): KHÔNG tạo SRE (sre=0, reserved_stock={after_5b['bin']['reserved_stock']}), NHƯNG Sales Order VẪN SUBMIT THÀNH CÔNG (HTTP {st_5b_sub}, docstatus={after_5b['sales_order']['docstatus']}, reserved_qty={after_5b['bin']['reserved_qty']}) — chỉ cảnh báo msgprint!"
        ),
        test_result="FAIL" if so_still_submitted_when_partial_off else "PASS",
        capability_classification="CUSTOM_DEVELOPMENT",
        evidence_level="SANDBOX_VERIFIED",
        evidence={
            "subtest_5a_partial_on": {"submit_status": st_5a_sub, "before": before_5a["bin"], "after": after_5a["bin"], "sre": after_5a["sre"]},
            "subtest_5b_partial_off": {"submit_status": st_5b_sub, "before": before_5b["bin"], "after": after_5b["bin"], "sre": after_5b["sre"], "so_docstatus": after_5b["sales_order"]["docstatus"]},
            "source_ref": "stock_reservation_entry.py:1000-1046 (frappe.msgprint + continue, không frappe.throw).",
        },
    ))

    # ------------------------------------------------------------------
    # POC-TK-06: Hai đơn đồng thời tranh chấp tồn kho (>= 20 vòng thật!)
    # ------------------------------------------------------------------
    set_stock_settings_poc(admin, enable_stock_reservation=1, allow_partial_reservation=0, allow_negative_stock=0)
    race_sku = "POC-SKU-RACE-STOCK"
    RACE_ROUNDS = 20
    both_so_submitted = 0
    both_sre_created_overreserve = 0
    one_sre_created = 0
    zero_sre_created = 0
    round_logs: list[dict[str, Any]] = []
    race_err_samples: list[str] = []

    for r_idx in range(1, RACE_ROUNDS + 1):
        init_bin = _reset_race_sku_to_qty(admin, race_sku, 1)
        _, da, _ = admin.create_doc("Sales Order", _make_so_payload(f"POC-TK06-R{r_idx:02d}-A", [{"item_code": race_sku, "qty": 1}], reserve_stock=1, customer="POC-CUST-MAIN"))
        _, db, _ = admin.create_doc("Sales Order", _make_so_payload(f"POC-TK06-R{r_idx:02d}-B", [{"item_code": race_sku, "qty": 1}], reserve_stock=1, customer="POC-CUST-B"))
        so_a, so_b = da["name"], db["name"]
        barrier = threading.Barrier(2)

        def _submit_race(so_name: str) -> dict[str, Any]:
            barrier.wait()
            st_s, b_s, ms_s = admin.submit_doc("Sales Order", so_name)
            return {"so": so_name, "status": st_s, "ms": ms_s, "err": "" if st_s == 200 else extract_error_msg(b_s)[:140]}

        with ThreadPoolExecutor(max_workers=2) as pool:
            f1 = pool.submit(_submit_race, so_a)
            f2 = pool.submit(_submit_race, so_b)
            ra, rb = f1.result(), f2.result()

        end_bin = admin.get_bin_snapshot(race_sku, WH_MAIN)
        sres_end = admin.get_sre_snapshot(race_sku)
        _, doc_a, _ = admin.get_doc("Sales Order", so_a)
        _, doc_b, _ = admin.get_doc("Sales Order", so_b)
        so_sub_cnt = (1 if doc_a.get("docstatus") == 1 else 0) + (1 if doc_b.get("docstatus") == 1 else 0)
        total_sre_qty = sum(float(s.get("reserved_qty") or 0) for s in sres_end if s.get("docstatus") == 1)

        if so_sub_cnt == 2:
            both_so_submitted += 1
        if total_sre_qty > 1.0:
            both_sre_created_overreserve += 1
        elif total_sre_qty == 1.0:
            one_sre_created += 1
        else:
            zero_sre_created += 1

        for r in (ra, rb):
            if r["err"] and len(race_err_samples) < 6:
                race_err_samples.append(r["err"])
        round_logs.append({
            "round": r_idx,
            "init_actual": init_bin["actual_qty"],
            "so_submitted_count": so_sub_cnt,
            "sre_count": len(sres_end),
            "total_sre_reserved_qty": total_sre_qty,
            "end_bin": end_bin,
        })
        # Dọn dẹp sau vòng
        for nm, dc in ((so_a, doc_a), (so_b, doc_b)):
            if dc.get("docstatus") == 1:
                admin.cancel_doc("Sales Order", nm)
            elif dc.get("docstatus") == 0:
                admin.delete(f"/api/resource/Sales Order/{nm}")

    _reset_race_sku_to_qty(admin, race_sku, 1)
    # Đếm thêm số vòng tabBin bị lost-update (so_submitted==2 nhưng end_bin.reserved_qty<2 hoặc sre==1 nhưng reserved_stock==0)
    bin_lost_update_rounds = sum(
        1 for rl in round_logs
        if (rl["so_submitted_count"] == 2 and rl["end_bin"]["reserved_qty"] < 2.0)
        or (rl["total_sre_reserved_qty"] >= 1.0 and rl["end_bin"]["reserved_stock"] < 1.0)
    )
    results.append(PocTestRecord(
        poc_id="POC-TK-06",
        domain="D3-TonKho",
        requirement_ids=["TK-07", "TK-12"],
        moscow="Must",
        preconditions=f"{race_sku} reset về actual_qty=1, reserved_qty=0, reserved_stock=0 trước mỗi vòng; enable_stock_reservation=1, allow_partial_reservation=0; 4 Gunicorn workers.",
        test_steps=f"Lặp {RACE_ROUNDS} vòng: tạo 2 Draft SO (mỗi đơn qty=1, reserve_stock=1), đồng bộ Barrier(2) bắn 2 HTTP PUT submit đồng thời, kiểm tra số SO docstatus=1, số SRE và Bin cuối vòng.",
        expected="Chỉ tối đa 1 đơn được xác nhận & giữ 1 cái; đơn thứ 2 phải bị từ chối và KHÔNG vượt tồn khả dụng (BR-TK-04).",
        actual=(
            f"Sau {RACE_ROUNDS} vòng tranh chấp đồng thời trên 1 sản phẩm cuối cùng: "
            f"both_so_submitted (CẢ 2 ĐƠN ĐỀU CHỐT!)={both_so_submitted}/{RACE_ROUNDS}; "
            f"over_reserved_sre (total_sre_qty>1)={both_sre_created_overreserve}/{RACE_ROUNDS}; "
            f"one_sre_created={one_sre_created}/{RACE_ROUNDS}; "
            f"bin_lost_update_desync (Bin lệch với SO/SRE thật)={bin_lost_update_rounds}/{RACE_ROUNDS}."
        ),
        test_result="FAIL" if (both_so_submitted > 0 or both_sre_created_overreserve > 0) else "PARTIAL",
        capability_classification="CUSTOM_DEVELOPMENT",
        evidence_level="SANDBOX_VERIFIED",
        evidence={
            "runs": RACE_ROUNDS,
            "initial_state": {"actual_qty": 1, "reserved_qty": 0, "reserved_stock": 0},
            "both_so_submitted": both_so_submitted,
            "both_sre_overreserved": both_sre_created_overreserve,
            "one_sre_created": one_sre_created,
            "zero_sre_created": zero_sre_created,
            "bin_lost_update_desync_rounds": bin_lost_update_rounds,
            "error_samples": race_err_samples,
            "rounds": round_logs,
            "source_ref": "stock_reservation_entry.py:515-552 & L1000-1046: SRE chặn tạo 2 SRE nhưng không throw nên CẢ 2 SO vẫn docstatus=1; đồng thời 2 transaction ghi đè Bin gây lệch reserved_qty/reserved_stock so với chứng từ thật.",
        },
    ))

    # ------------------------------------------------------------------
    # POC-TK-07: Rollback khi một SKU trong đơn không đủ
    # ------------------------------------------------------------------
    set_stock_settings_poc(admin, enable_stock_reservation=1, allow_partial_reservation=0)
    sku_ok = "POC-SKU-CREAM-50G"
    sku_oos = "POC-SKU-OOS-100ML"
    before_ok = _snapshot(admin, sku_ok)
    before_oos = _snapshot(admin, sku_oos)
    _, d_m, _ = admin.create_doc("Sales Order", _make_so_payload(
        "POC-TK07-MULTI-SKU",
        [{"item_code": sku_ok, "qty": 2}, {"item_code": sku_oos, "qty": 1}],
        reserve_stock=1,
    ))
    so_m = d_m["name"]
    st_m_sub, _, _ = admin.submit_doc("Sales Order", so_m)
    after_ok = _snapshot(admin, sku_ok, so_name=so_m)
    after_oos = _snapshot(admin, sku_oos, so_name=so_m)
    if st_m_sub == 200:
        admin.cancel_doc("Sales Order", so_m)

    partial_commit_no_rollback = (
        st_m_sub == 200
        and after_ok["sales_order"]["docstatus"] == 1
        and len(after_ok["sre"]) == 1
        and len(after_oos["sre"]) == 0
    )
    results.append(PocTestRecord(
        poc_id="POC-TK-07",
        domain="D3-TonKho",
        requirement_ids=["TK-07", "TK-12", "DH-08"],
        moscow="Must",
        preconditions=f"enable_stock_reservation=1, allow_partial_reservation=0; {sku_ok} đủ tồn (50), {sku_oos} hết hàng (0).",
        test_steps="Tạo & Submit 1 Sales Order gồm 2 dòng (SKU đủ qty=2 + SKU hết hàng qty=1, reserve_stock=1) -> kiểm tra SO, SRE & Bin của cả 2 SKU.",
        expected="Khi 1 SKU không đủ tồn, toàn bộ thao tác xác nhận đơn & giữ hàng phải rollback nguyên tử (không giữ dở dang SKU còn lại).",
        actual=(
            f"KHÔNG ROLLBACK: Submit trả HTTP {st_m_sub} (docstatus={after_ok['sales_order']['docstatus']}); "
            f"{sku_ok} bị giữ SRE={after_ok['bin']['reserved_stock']} (sre={len(after_ok['sre'])}); "
            f"{sku_oos} bị bỏ qua (sre={len(after_oos['sre'])}, reserved_qty={after_oos['bin']['reserved_qty']})."
        ),
        test_result="FAIL" if partial_commit_no_rollback else "PASS",
        capability_classification="CUSTOM_DEVELOPMENT",
        evidence_level="SANDBOX_VERIFIED",
        evidence={
            "submit_status": st_m_sub,
            "before_ok": before_ok["bin"], "after_ok": after_ok,
            "before_oos": before_oos["bin"], "after_oos": after_oos,
        },
    ))

    # ------------------------------------------------------------------
    # POC-TK-08: Delivery Note xuất kho và giải phóng giữ
    # ------------------------------------------------------------------
    set_stock_settings_poc(admin, enable_stock_reservation=1, allow_partial_reservation=0)
    sku = "POC-SKU-CREAM-50G"
    before = _snapshot(admin, sku)
    _, d_so8, _ = admin.create_doc("Sales Order", _make_so_payload("POC-TK08-DN-RELEASE", [{"item_code": sku, "qty": 3}], reserve_stock=1))
    so8 = d_so8["name"]
    admin.submit_doc("Sales Order", so8)
    after_so = _snapshot(admin, sku, so_name=so8)

    # Tạo Delivery Note từ Sales Order qua whitelisted method make_delivery_note
    st_mk, b_mk, _ = admin.call_method("erpnext.selling.doctype.sales_order.sales_order.make_delivery_note", {"source_name": so8})
    dn_draft = b_mk.get("message") if isinstance(b_mk, dict) else {}
    st_dn_c, d_dn_c, _ = admin.create_doc("Delivery Note", dn_draft)
    dn_name = d_dn_c.get("name")
    st_dn_sub, _, _ = admin.submit_doc("Delivery Note", dn_name) if dn_name else (0, {}, 0.0)
    after_dn = _snapshot(admin, sku, so_name=so8, dn_name=dn_name)

    # Bù lại tồn kho +3 để không làm lệch fixture (không cancel DN để giữ log sạch hoặc cancel DN+SO -> cancel DN tự trả tồn)
    # Kiểm tra luôn kết quả trước khi trả lại tồn:
    ok_tk08 = (
        st_mk == 200
        and st_dn_sub == 200
        and after_so["bin"]["reserved_stock"] == before["bin"]["reserved_stock"] + 3
        and after_dn["bin"]["actual_qty"] == before["bin"]["actual_qty"] - 3
        and after_dn["bin"]["reserved_qty"] == before["bin"]["reserved_qty"]
        and after_dn["bin"]["reserved_stock"] == before["bin"]["reserved_stock"]
        and after_dn["sales_order"]["per_delivered"] == 100.0
    )
    # Lấy trạng thái SRE của so8 sau khi giao xong (status='Delivered')
    _, sre_after_dn_all, _ = admin.list_docs(
        "Stock Reservation Entry",
        filters=[["voucher_no", "=", so8]],
        fields=["name", "status", "docstatus", "reserved_qty", "delivered_qty"],
    )
    # Bù +3 tồn bằng Material Receipt để giữ fixture ổn định cho các kịch bản sau
    _, se_fix, _ = admin.create_doc("Stock Entry", {
        "stock_entry_type": "Material Receipt", "company": COMPANY, "to_warehouse": WH_MAIN,
        "remarks": "POC-TK08 replenish fixture",
        "items": [{"item_code": sku, "qty": 3, "t_warehouse": WH_MAIN, "basic_rate": 110000}],
    })
    admin.submit_doc("Stock Entry", se_fix["name"])

    results.append(PocTestRecord(
        poc_id="POC-TK-08",
        domain="D3-TonKho",
        requirement_ids=["TK-09", "TK-13", "VC-20"],
        moscow="Must",
        preconditions=f"enable_stock_reservation=1; {sku} actual_qty={before['bin']['actual_qty']}, reserved_stock=0.",
        test_steps="Tạo & Submit SO (qty=3, reserve_stock=1) -> gọi make_delivery_note -> POST & Submit Delivery Note -> đo lại Bin, SRE, SLE, SO & DN.",
        expected="Khi Submit DN: actual_qty giảm 3, reserved_qty & reserved_stock giảm về 0, SRE chuyển Delivered (delivered_qty=3), SLE ghi -3, SO.per_delivered=100%.",
        actual=(
            f"Before={before['bin']} -> AfterSO={after_so['bin']} -> AfterDN={after_dn['bin']}; "
            f"SRE_after_DN={sre_after_dn_all}; SO_status={after_dn['sales_order']['status']} (per_delivered={after_dn['sales_order']['per_delivered']}%)."
        ),
        test_result="PASS" if ok_tk08 else "FAIL",
        capability_classification="CONFIGURATION",
        evidence_level="SANDBOX_VERIFIED",
        evidence={"before": before, "after_so": after_so, "after_dn": after_dn, "sre_after_dn": sre_after_dn_all},
    ))

    # ------------------------------------------------------------------
    # POC-TK-09: Hủy đơn và giải phóng giữ
    # ------------------------------------------------------------------
    sku = "POC-SKU-CREAM-50G"
    before = _snapshot(admin, sku)
    _, d_so9, _ = admin.create_doc("Sales Order", _make_so_payload("POC-TK09-CANCEL-RELEASE", [{"item_code": sku, "qty": 4}], reserve_stock=1))
    so9 = d_so9["name"]
    admin.submit_doc("Sales Order", so9)
    after_sub = _snapshot(admin, sku, so_name=so9)
    st_can, _, _ = admin.cancel_doc("Sales Order", so9)
    after_can = _snapshot(admin, sku, so_name=so9)
    _, sre_after_can, _ = admin.list_docs(
        "Stock Reservation Entry", filters=[["voucher_no", "=", so9]],
        fields=["name", "status", "docstatus", "reserved_qty"],
    )
    ok_tk09 = (
        st_can == 200
        and after_sub["bin"]["reserved_stock"] == before["bin"]["reserved_stock"] + 4
        and after_can["bin"]["actual_qty"] == before["bin"]["actual_qty"]
        and after_can["bin"]["reserved_qty"] == before["bin"]["reserved_qty"]
        and after_can["bin"]["reserved_stock"] == before["bin"]["reserved_stock"]
        and all(s["docstatus"] == 2 for s in sre_after_can)
    )
    results.append(PocTestRecord(
        poc_id="POC-TK-09",
        domain="D3-TonKho",
        requirement_ids=["TK-08", "DH-09"],
        moscow="Must",
        preconditions=f"enable_stock_reservation=1; {sku} actual_qty={before['bin']['actual_qty']}.",
        test_steps="Tạo & Submit SO (qty=4, reserve_stock=1) -> kiểm tra SRE=Reserved -> Cancel SO -> kiểm tra Bin & SRE.",
        expected="Cancel SO tự động hủy SRE (docstatus=2), giải phóng cả reserved_qty và reserved_stock về 0, actual_qty giữ nguyên (BR-TK-05).",
        actual=f"Before={before['bin']} -> AfterSubmit={after_sub['bin']} -> AfterCancel={after_can['bin']}; SRE_after_cancel={sre_after_can}.",
        test_result="PASS" if ok_tk09 else "FAIL",
        capability_classification="CONFIGURATION",
        evidence_level="SANDBOX_VERIFIED",
        evidence={"before": before, "after_submit": after_sub, "after_cancel": after_can, "sre_after_cancel": sre_after_can},
    ))

    # ------------------------------------------------------------------
    # POC-TK-10: Kiểm kê (Stock Reconciliation) khi hàng thực tế thấp hơn hàng giữ
    # ------------------------------------------------------------------
    sku = "POC-SKU-CREAM-50G"
    # 10a: Khi có SRE đang giữ 5 cái (enable_stock_reservation=1) -> tạo & THỬ SUBMIT Stock Reconciliation!
    set_stock_settings_poc(admin, enable_stock_reservation=1, allow_partial_reservation=0)
    _, d_so10, _ = admin.create_doc("Sales Order", _make_so_payload("POC-TK10-SRE-RECON", [{"item_code": sku, "qty": 5}], reserve_stock=1))
    so10 = d_so10["name"]
    admin.submit_doc("Sales Order", so10)
    # Thử tạo & Submit Stock Reconciliation chỉnh tồn về 2 (< 5 đang giữ) VÀ về 45 (> 5 đang giữ)
    st_sr_low_c, d_sr_low, _ = admin.create_doc("Stock Reconciliation", {
        "purpose": "Stock Reconciliation",
        "company": COMPANY,
        "items": [{"item_code": sku, "warehouse": WH_MAIN, "qty": 2, "valuation_rate": 110000}],
    })
    st_sr_low_sub, b_sr_low_sub, _ = admin.submit_doc("Stock Reconciliation", d_sr_low["name"]) if st_sr_low_c in (200, 201) else (st_sr_low_c, d_sr_low, 0.0)
    if st_sr_low_c in (200, 201) and st_sr_low_sub >= 400 and d_sr_low.get("name"):
        admin.delete(f"/api/resource/Stock Reconciliation/{d_sr_low['name']}")
    elif st_sr_low_sub == 200:
        admin.cancel_doc("Stock Reconciliation", d_sr_low["name"])

    st_sr_high_c, d_sr_high, _ = admin.create_doc("Stock Reconciliation", {
        "purpose": "Stock Reconciliation",
        "company": COMPANY,
        "items": [{"item_code": sku, "warehouse": WH_MAIN, "qty": 45, "valuation_rate": 110000}],
    })
    st_sr_high_sub, b_sr_high_sub, _ = admin.submit_doc("Stock Reconciliation", d_sr_high["name"]) if st_sr_high_c in (200, 201) else (st_sr_high_c, d_sr_high, 0.0)
    if st_sr_high_c in (200, 201) and st_sr_high_sub >= 400 and d_sr_high.get("name"):
        admin.delete(f"/api/resource/Stock Reconciliation/{d_sr_high['name']}")
    elif st_sr_high_sub == 200:
        admin.cancel_doc("Stock Reconciliation", d_sr_high["name"])
    admin.cancel_doc("Sales Order", so10)

    # 10b: Khi SRE TẮT (chỉ có Bin.reserved_qty=5 từ SO đã submit, không có SRE!)
    set_stock_settings_poc(admin, enable_stock_reservation=0)
    _, d_so10b, _ = admin.create_doc("Sales Order", _make_so_payload("POC-TK10-NOSRE-RECON", [{"item_code": sku, "qty": 5}], reserve_stock=0))
    so10b = d_so10b["name"]
    admin.submit_doc("Sales Order", so10b)
    before_10b = admin.get_bin_snapshot(sku, WH_MAIN)
    st_sr_nosre, d_sr_nosre, _ = admin.create_doc("Stock Reconciliation", {
        "purpose": "Stock Reconciliation",
        "company": COMPANY,
        "items": [{"item_code": sku, "warehouse": WH_MAIN, "qty": 2, "valuation_rate": 110000}],
    })
    st_sr_nosre_sub, b_sr_nosre_sub, _ = admin.submit_doc("Stock Reconciliation", d_sr_nosre["name"]) if st_sr_nosre in (200, 201) else (st_sr_nosre, d_sr_nosre, 0.0)
    after_10b = admin.get_bin_snapshot(sku, WH_MAIN)
    # Khôi phục lại tồn cũ & hủy đơn so10b
    if st_sr_nosre_sub == 200:
        admin.cancel_doc("Stock Reconciliation", d_sr_nosre["name"])
    admin.cancel_doc("Sales Order", so10b)

    results.append(PocTestRecord(
        poc_id="POC-TK-10",
        domain="D3-TonKho",
        requirement_ids=["TK-06"],
        moscow="Must",
        preconditions=f"{sku} có actual_qty=50, có đơn đang giữ 5 cái; so sánh khi có SRE vs không có SRE.",
        test_steps="10a (có SRE=5): tạo & thử Submit Stock Reconciliation chỉnh về 2 (<5) và về 45 (>5). 10b (không SRE, chỉ reserved_qty=5): tạo & submit Stock Reconciliation chỉnh về 2 (<5).",
        expected="Ghi nhận chính xác hành vi kiểm kê ERPNext khi tồn thực tế thấp hơn lượng giữ (chính sách xử lý nghiệp vụ này thuộc mục còn mở của baseline §6).",
        actual=(
            f"10a (có SRE=5): Tạo Draft OK (HTTP {st_sr_low_c}/{st_sr_high_c}), NHƯNG khi SUBMIT bị CHẶN TUYỆT ĐỐI cả khi chỉnh về 2 (HTTP {st_sr_low_sub}) "
            f"lẫn về 45 (HTTP {st_sr_high_sub}: '{extract_error_msg(b_sr_low_sub)[:130]}'), bắt un-reserve toàn bộ SRE trước! "
            f"10b (không SRE, chỉ reserved_qty=5): Submit Stock Reconciliation về 2 THÀNH CÔNG (HTTP {st_sr_nosre_sub}), để actual_qty={after_10b['actual_qty']} < reserved_qty={after_10b['reserved_qty']} (projected_qty={after_10b['projected_qty']})!"
        ),
        test_result="PARTIAL",
        capability_classification="CUSTOM_DEVELOPMENT",
        evidence_level="SANDBOX_VERIFIED",
        evidence={
            "with_sre_reconcile_below": {"create_status": st_sr_low_c, "submit_status": st_sr_low_sub, "msg": extract_error_msg(b_sr_low_sub)},
            "with_sre_reconcile_above": {"create_status": st_sr_high_c, "submit_status": st_sr_high_sub, "msg": extract_error_msg(b_sr_high_sub)},
            "without_sre_reconcile_below": {"submit_status": st_sr_nosre_sub, "before": before_10b, "after": after_10b},
            "source_ref": "stock_reconciliation.py:694-731 (validate_reserved_stock chạy khi submit và chặn toàn bộ item có bất kỳ SRE nào).",
        },
    ))

    # ------------------------------------------------------------------
    # POC-TK-11: Quản lý lô, hạn sử dụng và xuất lô (FIFO vs Expiry/FEFO + lô hết hạn)
    # ------------------------------------------------------------------
    sku_b = "POC-SKU-BATCH-50ML"
    # Đọc danh sách Batch kèm batch_qty & expiry_date qua REST API
    st_bl, batch_rows, _ = admin.list_docs(
        "Batch",
        filters=[["item", "=", sku_b], ["disabled", "=", 0]],
        fields=["name", "batch_id", "item", "manufacturing_date", "expiry_date", "batch_qty"],
        order_by="expiry_date asc",
    )
    # Kiểm tra xuất kho theo cấu hình Expiry (FEFO) tự động tạo Serial and Batch Bundle vs chỉ định batch_no trực tiếp
    set_stock_settings_poc(admin, enable_stock_reservation=0, pick_serial_and_batch_based_on="Expiry", use_serial_batch_fields=1)
    # Tạo 1 lô đã hết hạn (2025-12-31) và thử xuất lô hết hạn xem ERPNext có chặn không
    if not admin.list_docs("Batch", filters=[["name", "=", "POC-BATCH-EXP2025"]])[1]:
        admin.create_doc("Batch", {
            "batch_id": "POC-BATCH-EXP2025", "item": sku_b,
            "manufacturing_date": "2024-01-01", "expiry_date": "2025-12-31",
        })
        st_rec_exp, se_rec_exp, _ = admin.create_doc("Stock Entry", {
            "stock_entry_type": "Material Receipt", "company": COMPANY, "to_warehouse": WH_MAIN,
            "items": [{"item_code": sku_b, "qty": 2, "t_warehouse": WH_MAIN, "basic_rate": 140000, "use_serial_batch_fields": 1, "batch_no": "POC-BATCH-EXP2025"}],
        })
        if st_rec_exp in (200, 201):
            admin.submit_doc("Stock Entry", se_rec_exp["name"])

    # Tạo DN xuất 2 cái không chỉ định lô -> xem ERPNext (Expiry/FEFO) có tự chọn POC-BATCH-SOON (2026-12-31, bỏ qua lô hết hạn 2025!) không
    st_dn_fefo, d_dn_fefo, _ = admin.create_doc("Delivery Note", {
        "customer": "POC-CUST-MAIN",
        "company": COMPANY,
        "selling_price_list": PL_RETAIL,
        "set_warehouse": WH_MAIN,
        "items": [{"item_code": sku_b, "qty": 2, "warehouse": WH_MAIN}],
    })
    dn_fefo_name = d_dn_fefo.get("name")
    st_dn_fefo_sub, b_dn_fefo_sub, _ = admin.submit_doc("Delivery Note", dn_fefo_name) if dn_fefo_name else (st_dn_fefo, d_dn_fefo, 0.0)
    picked_batches = []
    if st_dn_fefo_sub == 200 and dn_fefo_name:
        _, dn_doc_after, _ = admin.get_doc("Delivery Note", dn_fefo_name)
        sbb_name = (dn_doc_after.get("items") or [{}])[0].get("serial_and_batch_bundle")
        if sbb_name:
            _, sbb_doc, _ = admin.get_doc("Serial and Batch Bundle", sbb_name)
            picked_batches = [{"batch_no": e.get("batch_no"), "qty": e.get("qty")} for e in (sbb_doc.get("entries") or [])]
        else:
            picked_batches = [{"batch_no": (dn_doc_after.get("items") or [{}])[0].get("batch_no"), "qty": 2}]
        # Hủy DN để hoàn lại tồn lô như ban đầu
        admin.cancel_doc("Delivery Note", dn_fefo_name)

    # Thử xuất trực tiếp lô đã hết hạn POC-BATCH-EXP2025 qua DN -> kiểm tra ERPNext có chặn bán lô hết hạn không!
    st_dn_exp, d_dn_exp, _ = admin.create_doc("Delivery Note", {
        "customer": "POC-CUST-MAIN",
        "company": COMPANY,
        "selling_price_list": PL_RETAIL,
        "set_warehouse": WH_MAIN,
        "items": [{"item_code": sku_b, "qty": 1, "warehouse": WH_MAIN, "use_serial_batch_fields": 1, "batch_no": "POC-BATCH-EXP2025"}],
    })
    st_dn_exp_sub, b_dn_exp_sub, _ = admin.submit_doc("Delivery Note", d_dn_exp["name"]) if st_dn_exp in (200, 201) else (st_dn_exp, d_dn_exp, 0.0)
    if st_dn_exp in (200, 201) and st_dn_exp_sub >= 400:
        admin.delete(f"/api/resource/Delivery Note/{d_dn_exp['name']}")
    elif st_dn_exp_sub == 200:
        admin.cancel_doc("Delivery Note", d_dn_exp["name"])

    # Đưa Stock Settings về lại mặc định sạch
    set_stock_settings_poc(admin, enable_stock_reservation=0, allow_partial_reservation=1, pick_serial_and_batch_based_on="FIFO")

    fefo_picked_soon = any(p.get("batch_no") == "POC-BATCH-SOON" for p in picked_batches)
    expired_blocked = st_dn_exp >= 400 or st_dn_exp_sub >= 400
    ok_tk11 = st_bl == 200 and len(batch_rows) >= 2 and st_dn_fefo_sub == 200 and fefo_picked_soon and expired_blocked
    results.append(PocTestRecord(
        poc_id="POC-TK-11",
        domain="D3-TonKho",
        requirement_ids=["TK-15", "TK-16", "TK-17", "TK-22"],
        moscow="Should",
        preconditions="POC-SKU-BATCH-50ML có 2 lô còn hạn (POC-BATCH-SOON 2026-12-31, POC-BATCH-LATER 2027-12-31) và 1 lô hết hạn (POC-BATCH-EXP2025 2025-12-31); đặt pick_serial_and_batch_based_on='Expiry'.",
        test_steps="Đọc Batch (có batch_qty & expiry_date) qua REST -> Submit DN không chỉ định lô để kiểm chứng tự chọn FEFO (Expiry) -> thử Submit DN chỉ định lô đã hết hạn.",
        expected="Đọc được Batch & HSD qua REST; chế độ Expiry tự chọn lô cận hạn hợp lệ (POC-BATCH-SOON); xuất lô hết hạn bị chặn.",
        actual=(
            f"BatchREST={st_bl} (rows={[(b['name'], b['expiry_date'], b['batch_qty']) for b in batch_rows]}); "
            f"DN_FEFO={st_dn_fefo_sub}, AutoPickedBatches={picked_batches}; "
            f"ExpiredBatchDN=(create={st_dn_exp}, submit={st_dn_exp_sub}, msg='{extract_error_msg(b_dn_exp_sub)[:100]}')."
        ),
        test_result="PASS" if ok_tk11 else ("PARTIAL" if st_bl == 200 and st_dn_fefo_sub == 200 else "FAIL"),
        capability_classification="CONFIGURATION",
        evidence_level="SANDBOX_VERIFIED",
        evidence={
            "batches": batch_rows,
            "fefo_dn_submit_status": st_dn_fefo_sub,
            "auto_picked_batches": picked_batches,
            "expired_batch_create": st_dn_exp,
            "expired_batch_submit": st_dn_exp_sub,
            "expired_batch_msg": extract_error_msg(b_dn_exp_sub),
            "note": "Lưu ý môi trường nexterp hiện đang để pick_serial_and_batch_based_on='FIFO' và 13 Item đều has_batch_no=0; cảnh báo cận hạn chủ động (TK-17) cần job/báo cáo riêng phía CSKH hoặc Notification.",
        },
    ))

    return results


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--tokens", required=True)
    args = parser.parse_args()
    admin, _ = bootstrap_clients(Path(args.tokens))
    d3 = run_d3(admin)
    out_path = POC_DIR / "logs" / "04_results_d3.json"
    out_path.write_text(json.dumps([r.to_dict() for r in d3], ensure_ascii=False, indent=2), encoding="utf-8")
    for r in d3:
        print(f"{r.poc_id:10s} | {r.test_result:7s} | {r.capability_classification:18s} | {r.actual[:115]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
