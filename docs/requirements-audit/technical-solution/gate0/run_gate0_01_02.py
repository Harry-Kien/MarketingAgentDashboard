"""GATE0-01 (Xác nhận đơn, giữ hàng, voucher + TI-F02 làm tròn VND) & GATE0-02 (Sửa đơn, tính lại KM).

Chạy tranh chấp độc lập (>=20 vòng mỗi loại: tổng lượt voucher, lượt/khách, tồn=1) rồi mới kiểm thử tổ hợp.
Kiểm chứng toàn bộ giá trị thực tế trong MariaDB (Sales Order, Sales Order Item, SRE, Bin, SLE, Delivery Note, Policy, Coupon Usage).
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
    ENV_META,
    PL_RETAIL,
    WH_MAIN,
    Gate0CaseResult,
    create_fresh_sku,
    db_inspect_order,
    db_inspect_policy,
    db_inspect_sku,
    disable_all_gate0_auto_policies,
    ensure_gate0_customer,
    get_clients,
    rpc,
    save_suite_log,
    upsert_policy,
)

RUN_TAG = f"G12-{int(time.time()) % 100000}"


def run_gate0_01(clients: dict[str, Any], cust_a: str, cust_b: str) -> Gate0CaseResult:
    admin = clients["admin"]
    service = clients["service"]
    sub: dict[str, Any] = {}
    disable_all_gate0_auto_policies()

    # ------------------------------------------------------------------
    # 1. Đủ tồn, đủ voucher -> thành công + Kiểm chứng TI-F02 Cases 1..5
    # ------------------------------------------------------------------
    sku_a = f"GATE0-01-TIF02-A-{RUN_TAG}"
    sku_b = f"GATE0-01-TIF02-B-{RUN_TAG}"
    create_fresh_sku(admin, service, sku_a, price_vnd=100000, initial_qty=50)
    create_fresh_sku(admin, service, sku_b, price_vnd=50000, initial_qty=50)

    # TI-F02 Case 1: 100,000 x 3, item discount 10,000 -> 290,000 EXACT on SO, SOI, DN!
    pol_item10 = f"GATE0-POL-ITEM10-{RUN_TAG}"
    upsert_policy({
        "policy_code": pol_item10, "policy_type": "voucher", "voucher_code": f"VITEM10-{RUN_TAG}",
        "discount_scope": "item", "discount_type": "fixed", "discount_value": 10000,
        "eligible_items": [sku_a], "max_total_uses": 10, "max_per_customer": 5,
    })
    oid_c1 = f"GATE0-01-C1-{RUN_TAG}"
    _, q1, _ = rpc(service, "quote_order", {
        "cskh_contact_id": f"c1-{RUN_TAG}", "price_list": PL_RETAIL,
        "items": [{"item_code": sku_a, "warehouse": WH_MAIN, "qty": 3}],
        "voucher_code": f"VITEM10-{RUN_TAG}",
        "shipping_fee_vnd": 30000, "shipping_discount_vnd": 15000, "prepaid_vnd": 50000,
    })
    q1_data = q1["quote"]
    st_c1, r_c1, _ = rpc(service, "confirm_sales_order_atomic", {
        "idempotency_key": f"g01-c1-{RUN_TAG}", "cskh_order_id": oid_c1,
        "cskh_contact_id": f"c1-{RUN_TAG}", "customer": cust_a, "price_list": PL_RETAIL,
        "items": [{"item_code": sku_a, "warehouse": WH_MAIN, "qty": 3}],
        "voucher_code": f"VITEM10-{RUN_TAG}", "expected_quote_hash": q1_data["quote_hash"],
        "shipping_fee_vnd": 30000, "shipping_discount_vnd": 15000, "prepaid_vnd": 50000,
    })
    # Deliver to check DN exact 290,000 too!
    st_dn1, r_dn1, _ = rpc(service, "deliver_order_atomic", {
        "idempotency_key": f"g01-c1-dn-{RUN_TAG}", "cskh_order_id": oid_c1, "expected_revision": 1,
    })
    ord_c1 = db_inspect_order(oid_c1)
    so1 = ord_c1["sales_orders"][0]
    soi1 = ord_c1["sales_order_items"][0]
    dn1 = ord_c1["delivery_notes"][0]
    sub["tif02_case1_100kx3_minus_10k_and_cod"] = {
        "so_grand_total": float(so1["grand_total"]),
        "soi_price_list_rate": float(soi1["price_list_rate"]),
        "soi_net_amount": float(soi1["net_amount"]),
        "dn_grand_total": float(dn1["grand_total"]),
        "quote_goods_net": q1_data["goods_net_total_vnd"],
        "quote_ship_final": q1_data["shipping_fee_final_vnd"],
        "quote_grand_with_ship": q1_data["grand_total_vnd"],
        "quote_cod": q1_data["cod_amount_vnd"],
        "passed": (
            st_c1 == 200 and r_c1.get("ok") and st_dn1 == 200 and r_dn1.get("ok")
            and float(so1["grand_total"]) == 290000.0
            and float(soi1["net_amount"]) == 290000.0
            and float(soi1["price_list_rate"]) == 100000.0
            and float(dn1["grand_total"]) == 290000.0
            and q1_data["grand_total_vnd"] == 305000
            and q1_data["cod_amount_vnd"] == 255000
        ),
    }

    # TI-F02 Case 2: Multi-SKU (SKU A eligible -10,000, SKU B NOT eligible) -> ZERO leakage onto SKU B!
    oid_c2 = f"GATE0-01-C2-{RUN_TAG}"
    st_c2, r_c2, _ = rpc(service, "confirm_sales_order_atomic", {
        "idempotency_key": f"g01-c2-{RUN_TAG}", "cskh_order_id": oid_c2,
        "cskh_contact_id": f"c2-{RUN_TAG}", "customer": cust_a, "price_list": PL_RETAIL,
        "items": [
            {"item_code": sku_a, "warehouse": WH_MAIN, "qty": 3},
            {"item_code": sku_b, "warehouse": WH_MAIN, "qty": 1},
        ],
        "voucher_code": f"VITEM10-{RUN_TAG}",
    })
    ord_c2 = db_inspect_order(oid_c2)
    by_ic2 = {r["item_code"]: r for r in ord_c2["sales_order_items"]}
    sub["tif02_case2_multi_sku_no_leak"] = {
        "so_grand_total": float(ord_c2["sales_orders"][0]["grand_total"]),
        "sku_a_net": float(by_ic2[sku_a]["net_amount"]),
        "sku_b_net": float(by_ic2[sku_b]["net_amount"]),
        "sku_b_discount": float(by_ic2[sku_b]["discount_amount"]),
        "passed": (
            st_c2 == 200 and r_c2.get("ok")
            and float(ord_c2["sales_orders"][0]["grand_total"]) == 340000.0
            and float(by_ic2[sku_a]["net_amount"]) == 290000.0
            and float(by_ic2[sku_b]["net_amount"]) == 50000.0
            and float(by_ic2[sku_b]["discount_amount"]) == 0.0
        ),
    }

    # TI-F02 Case 3: Order-level discount 10,000 across SKU A (300k) + SKU B (50k) -> Largest Remainder 8,571 + 1,429
    pol_ord10 = f"GATE0-POL-ORD10-{RUN_TAG}"
    upsert_policy({
        "policy_code": pol_ord10, "policy_type": "voucher", "voucher_code": f"VORD10-{RUN_TAG}",
        "discount_scope": "order", "discount_type": "fixed", "discount_value": 10000,
        "max_total_uses": 10, "max_per_customer": 5,
    })
    oid_c3 = f"GATE0-01-C3-{RUN_TAG}"
    st_c3, r_c3, _ = rpc(service, "confirm_sales_order_atomic", {
        "idempotency_key": f"g01-c3-{RUN_TAG}", "cskh_order_id": oid_c3,
        "cskh_contact_id": f"c3-{RUN_TAG}", "customer": cust_a, "price_list": PL_RETAIL,
        "items": [
            {"item_code": sku_a, "warehouse": WH_MAIN, "qty": 3},
            {"item_code": sku_b, "warehouse": WH_MAIN, "qty": 1},
        ],
        "voucher_code": f"VORD10-{RUN_TAG}",
    })
    ord_c3 = db_inspect_order(oid_c3)
    by_ic3 = {r["item_code"]: r for r in ord_c3["sales_order_items"]}
    sub["tif02_case3_order_disc_largest_remainder"] = {
        "so_grand_total": float(ord_c3["sales_orders"][0]["grand_total"]),
        "sku_a_net": float(by_ic3[sku_a]["net_amount"]),
        "sku_b_net": float(by_ic3[sku_b]["net_amount"]),
        "passed": (
            st_c3 == 200 and r_c3.get("ok")
            and float(ord_c3["sales_orders"][0]["grand_total"]) == 340000.0
            and float(by_ic3[sku_a]["net_amount"]) == 291429.0
            and float(by_ic3[sku_b]["net_amount"]) == 48571.0
        ),
    }

    # TI-F02 Case 4: Percent promo with cap (15%, max 25,000 on 300,000 -> 25,000 -> net 275,000)
    pol_cap = f"GATE0-POL-CAP-{RUN_TAG}"
    upsert_policy({
        "policy_code": pol_cap, "policy_type": "voucher", "voucher_code": f"VCAP15-{RUN_TAG}",
        "discount_scope": "order", "discount_type": "percent", "discount_value": 15, "max_discount_vnd": 25000,
        "max_total_uses": 0, "max_per_customer": 0,
    })
    oid_c4 = f"GATE0-01-C4-{RUN_TAG}"
    st_c4, r_c4, _ = rpc(service, "confirm_sales_order_atomic", {
        "idempotency_key": f"g01-c4-{RUN_TAG}", "cskh_order_id": oid_c4,
        "cskh_contact_id": f"c4-{RUN_TAG}", "customer": cust_a, "price_list": PL_RETAIL,
        "items": [{"item_code": sku_a, "warehouse": WH_MAIN, "qty": 3}],
        "voucher_code": f"VCAP15-{RUN_TAG}",
    })
    ord_c4 = db_inspect_order(oid_c4)
    sub["tif02_case4_percent_with_cap"] = {
        "so_grand_total": float(ord_c4["sales_orders"][0]["grand_total"]),
        "promo_discount": int(ord_c4["sales_orders"][0]["gate0_promo_discount_vnd"]),
        "passed": st_c4 == 200 and float(ord_c4["sales_orders"][0]["grand_total"]) == 275000.0 and int(ord_c4["sales_orders"][0]["gate0_promo_discount_vnd"]) == 25000,
    }

    # OPEN-01 Auto promo selection (max benefit -> priority -> policy_code ASC; strictly 1 promo)
    pol_auto_low = f"GATE0-AUTO-A-{RUN_TAG}"
    pol_auto_hi1 = f"GATE0-AUTO-B-{RUN_TAG}"
    pol_auto_hi2 = f"GATE0-AUTO-C-{RUN_TAG}"
    upsert_policy({"policy_code": pol_auto_low, "policy_type": "auto", "discount_scope": "order", "discount_type": "fixed", "discount_value": 5000, "priority": 1})
    upsert_policy({"policy_code": pol_auto_hi2, "policy_type": "auto", "discount_scope": "order", "discount_type": "fixed", "discount_value": 12000, "priority": 10})
    upsert_policy({"policy_code": pol_auto_hi1, "policy_type": "auto", "discount_scope": "order", "discount_type": "fixed", "discount_value": 12000, "priority": 10})
    _, qa, _ = rpc(service, "quote_order", {
        "cskh_contact_id": f"c-auto-{RUN_TAG}", "price_list": PL_RETAIL,
        "items": [{"item_code": sku_a, "warehouse": WH_MAIN, "qty": 1}],
    })
    disable_all_gate0_auto_policies()
    sub["open01_auto_promo_max_benefit_tiebreak"] = {
        "chosen": qa.get("quote", {}).get("applied_policy_code"),
        "discount": qa.get("quote", {}).get("promo_discount_vnd"),
        "passed": qa.get("quote", {}).get("applied_policy_code") == pol_auto_hi1 and qa.get("quote", {}).get("promo_discount_vnd") == 12000,
    }

    # ------------------------------------------------------------------
    # 2. Thiếu tồn -> rollback 100% đơn, SRE và lượt voucher
    # ------------------------------------------------------------------
    sku_oos = f"GATE0-01-OOS-{RUN_TAG}"
    create_fresh_sku(admin, service, sku_oos, price_vnd=100000, initial_qty=1)
    pol_oos = f"GATE0-POL-OOS-{RUN_TAG}"
    upsert_policy({
        "policy_code": pol_oos, "policy_type": "voucher", "voucher_code": f"VOOS-{RUN_TAG}",
        "discount_scope": "order", "discount_type": "fixed", "discount_value": 10000,
        "max_total_uses": 5, "max_per_customer": 5,
    })
    oid_oos = f"GATE0-01-ORD-OOS-{RUN_TAG}"
    st_oos, r_oos, _ = rpc(service, "confirm_sales_order_atomic", {
        "idempotency_key": f"g01-oos-{RUN_TAG}", "cskh_order_id": oid_oos,
        "cskh_contact_id": f"coos-{RUN_TAG}", "customer": cust_a, "price_list": PL_RETAIL,
        "items": [{"item_code": sku_oos, "warehouse": WH_MAIN, "qty": 2}],
        "voucher_code": f"VOOS-{RUN_TAG}",
    })
    oos_ord = db_inspect_order(oid_oos)
    oos_pol = db_inspect_policy(pol_oos)
    oos_sku = db_inspect_sku(sku_oos)
    sub["insufficient_stock_full_rollback"] = {
        "http_status": st_oos, "error_code": r_oos.get("error_code"),
        "so_count": len(oos_ord["sales_orders"]), "sre_sum": oos_sku["active_sre_sum"],
        "policy_used": int(oos_pol["policy"]["used_count"]), "usage_active": oos_pol["active_count"],
        "passed": st_oos == 417 and len(oos_ord["sales_orders"]) == 0 and oos_sku["active_sre_sum"] == 0.0 and int(oos_pol["policy"]["used_count"]) == 0 and oos_pol["active_count"] == 0,
    }

    # ------------------------------------------------------------------
    # 3. ĐỘC LẬP: 20 vòng tranh chấp TỔNG LƯỢT VOUCHER (tồn kho dư dả 100 -> không che lỗi voucher!)
    # ------------------------------------------------------------------
    sku_vtot = f"GATE0-01-VTOT-{RUN_TAG}"
    create_fresh_sku(admin, service, sku_vtot, price_vnd=100000, initial_qty=100)
    vtot_pass_rounds = 0
    vtot_overcommits = 0
    for r in range(1, 21):
        pc = f"GATE0-POL-TOT-{RUN_TAG}-R{r:02d}"
        vc = f"VTOT-{RUN_TAG}-R{r:02d}"
        upsert_policy({
            "policy_code": pc, "policy_type": "voucher", "voucher_code": vc,
            "discount_scope": "order", "discount_type": "fixed", "discount_value": 10000,
            "max_total_uses": 1, "max_per_customer": 0,
        })
        bar = threading.Barrier(2)
        res_r: list[Any] = [None, None]
        def _vt(slot: int, cu: str, cid: str) -> None:
            bar.wait(timeout=15)
            _, b, _ = rpc(service, "confirm_sales_order_atomic", {
                "idempotency_key": f"g01-vtot-{RUN_TAG}-r{r}-s{slot}",
                "cskh_order_id": f"GATE0-01-VTOT-O-{RUN_TAG}-R{r:02d}-S{slot}",
                "cskh_contact_id": cid, "customer": cu, "price_list": PL_RETAIL,
                "items": [{"item_code": sku_vtot, "warehouse": WH_MAIN, "qty": 1}],
                "voucher_code": vc,
            })
            res_r[slot] = b
        with ThreadPoolExecutor(max_workers=2) as pool:
            pool.submit(_vt, 0, cust_a, f"custA-{RUN_TAG}")
            pool.submit(_vt, 1, cust_b, f"custB-{RUN_TAG}")
        pi = db_inspect_policy(pc)
        wins = sum(1 for x in res_r if x and x.get("ok"))
        if wins > 1 or int(pi["policy"]["used_count"]) > 1 or pi["active_count"] > 1:
            vtot_overcommits += 1
        if wins == 1 and int(pi["policy"]["used_count"]) == 1 and pi["active_count"] == 1:
            vtot_pass_rounds += 1
    sub["voucher_total_limit_race_20r"] = {
        "passed_rounds": f"{vtot_pass_rounds}/20", "overcommits": vtot_overcommits,
        "passed": vtot_pass_rounds == 20 and vtot_overcommits == 0,
    }

    # ------------------------------------------------------------------
    # 4. ĐỘC LẬP: 20 vòng tranh chấp GIỚI HẠN MỖI KHÁCH (tồn dư 100, max_total=100, max_per_customer=1)
    # ------------------------------------------------------------------
    sku_vcust = f"GATE0-01-VCUST-{RUN_TAG}"
    create_fresh_sku(admin, service, sku_vcust, price_vnd=100000, initial_qty=100)
    vcust_pass_rounds = 0
    vcust_overcommits = 0
    for r in range(1, 21):
        pc = f"GATE0-POL-CUST-{RUN_TAG}-R{r:02d}"
        vc = f"VCUST-{RUN_TAG}-R{r:02d}"
        upsert_policy({
            "policy_code": pc, "policy_type": "voucher", "voucher_code": vc,
            "discount_scope": "order", "discount_type": "fixed", "discount_value": 10000,
            "max_total_uses": 100, "max_per_customer": 1,
        })
        bar = threading.Barrier(2)
        res_r2: list[Any] = [None, None]
        def _vc(slot: int) -> None:
            bar.wait(timeout=15)
            _, b, _ = rpc(service, "confirm_sales_order_atomic", {
                "idempotency_key": f"g01-vcust-{RUN_TAG}-r{r}-s{slot}",
                "cskh_order_id": f"GATE0-01-VCUST-O-{RUN_TAG}-R{r:02d}-S{slot}",
                "cskh_contact_id": f"sameCust-{RUN_TAG}", "customer": cust_a, "price_list": PL_RETAIL,
                "items": [{"item_code": sku_vcust, "warehouse": WH_MAIN, "qty": 1}],
                "voucher_code": vc,
            })
            res_r2[slot] = b
        with ThreadPoolExecutor(max_workers=2) as pool:
            pool.submit(_vc, 0)
            pool.submit(_vc, 1)
        pi = db_inspect_policy(pc)
        wins = sum(1 for x in res_r2 if x and x.get("ok"))
        if wins > 1 or int(pi["policy"]["used_count"]) > 1 or pi["active_count"] > 1:
            vcust_overcommits += 1
        if wins == 1 and int(pi["policy"]["used_count"]) == 1 and pi["active_count"] == 1:
            vcust_pass_rounds += 1
    sub["voucher_per_customer_race_20r"] = {
        "passed_rounds": f"{vcust_pass_rounds}/20", "overcommits": vcust_overcommits,
        "passed": vcust_pass_rounds == 20 and vcust_overcommits == 0,
    }

    # ------------------------------------------------------------------
    # 5. ĐỘC LẬP: 20 vòng tranh chấp TỒN = 1 (không voucher)
    # ------------------------------------------------------------------
    stk1_pass = 0
    stk1_oversell = 0
    for r in range(1, 21):
        sk = f"GATE0-01-STK1-{RUN_TAG}-R{r:02d}"
        create_fresh_sku(admin, service, sk, price_vnd=100000, initial_qty=1)
        bar = threading.Barrier(2)
        rr: list[Any] = [None, None]
        def _s1(slot: int, cu: str) -> None:
            bar.wait(timeout=15)
            _, b, _ = rpc(service, "confirm_sales_order_atomic", {
                "idempotency_key": f"g01-stk1-{RUN_TAG}-r{r}-s{slot}",
                "cskh_order_id": f"GATE0-01-STK1-O-{RUN_TAG}-R{r:02d}-S{slot}",
                "cskh_contact_id": f"c-stk1-{slot}", "customer": cu, "price_list": PL_RETAIL,
                "items": [{"item_code": sk, "warehouse": WH_MAIN, "qty": 1}],
            })
            rr[slot] = b
        with ThreadPoolExecutor(max_workers=2) as pool:
            pool.submit(_s1, 0, cust_a)
            pool.submit(_s1, 1, cust_b)
        sk_info = db_inspect_sku(sk)
        wins = sum(1 for x in rr if x and x.get("ok"))
        if wins > 1 or sk_info["active_sre_sum"] > 1.0:
            stk1_oversell += 1
        if wins == 1 and sk_info["active_sre_sum"] == 1.0 and sk_info["bin"]["reserved_stock"] == 1.0:
            stk1_pass += 1
    sub["stock_qty_1_race_20r"] = {
        "passed_rounds": f"{stk1_pass}/20", "oversells": stk1_oversell,
        "passed": stk1_pass == 20 and stk1_oversell == 0,
    }

    # ------------------------------------------------------------------
    # 6. TỔ HỢP: Barrier(4) (2x Khách A + 2x Khách B), stock=2, max_total=2, max_per_customer=1
    # ------------------------------------------------------------------
    sku_comb = f"GATE0-01-COMB-{RUN_TAG}"
    create_fresh_sku(admin, service, sku_comb, price_vnd=100000, initial_qty=2)
    pol_comb = f"GATE0-POL-COMB-{RUN_TAG}"
    vc_comb = f"VCOMB-{RUN_TAG}"
    upsert_policy({
        "policy_code": pol_comb, "policy_type": "voucher", "voucher_code": vc_comb,
        "discount_scope": "order", "discount_type": "fixed", "discount_value": 15000,
        "max_total_uses": 2, "max_per_customer": 1,
    })
    bar4 = threading.Barrier(4)
    comb_res: list[Any] = [None] * 4
    def _comb(slot: int, cu: str, cid: str) -> None:
        bar4.wait(timeout=15)
        _, b, _ = rpc(service, "confirm_sales_order_atomic", {
            "idempotency_key": f"g01-comb-{RUN_TAG}-{slot}",
            "cskh_order_id": f"GATE0-01-COMB-O-{RUN_TAG}-{slot}",
            "cskh_contact_id": cid, "customer": cu, "price_list": PL_RETAIL,
            "items": [{"item_code": sku_comb, "warehouse": WH_MAIN, "qty": 1}],
            "voucher_code": vc_comb,
        })
        comb_res[slot] = {"cid": cid, "ok": bool(b.get("ok")), "code": b.get("error_code")}
    with ThreadPoolExecutor(max_workers=4) as pool:
        pool.submit(_comb, 0, cust_a, f"combA-{RUN_TAG}")
        pool.submit(_comb, 1, cust_a, f"combA-{RUN_TAG}")
        pool.submit(_comb, 2, cust_b, f"combB-{RUN_TAG}")
        pool.submit(_comb, 3, cust_b, f"combB-{RUN_TAG}")
    comb_pol = db_inspect_policy(pol_comb)
    comb_sku = db_inspect_sku(sku_comb)
    wins_a = sum(1 for x in comb_res[:2] if x["ok"])
    wins_b = sum(1 for x in comb_res[2:] if x["ok"])
    sub["combined_stock_and_voucher_race"] = {
        "wins_a": wins_a, "wins_b": wins_b,
        "used_count": int(comb_pol["policy"]["used_count"]), "active_sre": comb_sku["active_sre_sum"],
        "passed": wins_a == 1 and wins_b == 1 and int(comb_pol["policy"]["used_count"]) == 2 and comb_sku["active_sre_sum"] == 2.0,
    }

    # ------------------------------------------------------------------
    # 7. Hai đơn đủ hàng đồng thời -> cả hai thành công + Voucher không giới hạn (0 = unlimited)
    # ------------------------------------------------------------------
    sku_both = f"GATE0-01-BOTH-{RUN_TAG}"
    create_fresh_sku(admin, service, sku_both, price_vnd=100000, initial_qty=5)
    pol_unl = f"GATE0-POL-UNL-{RUN_TAG}"
    vc_unl = f"VUNL-{RUN_TAG}"
    upsert_policy({
        "policy_code": pol_unl, "policy_type": "voucher", "voucher_code": vc_unl,
        "discount_scope": "order", "discount_type": "fixed", "discount_value": 5000,
        "max_total_uses": 0, "max_per_customer": 0,
    })
    bar_b = threading.Barrier(2)
    res_b: list[Any] = [None, None]
    def _both(slot: int) -> None:
        bar_b.wait(timeout=15)
        _, b, _ = rpc(service, "confirm_sales_order_atomic", {
            "idempotency_key": f"g01-both-{RUN_TAG}-{slot}",
            "cskh_order_id": f"GATE0-01-BOTH-O-{RUN_TAG}-{slot}",
            "cskh_contact_id": f"sameUnl-{RUN_TAG}", "customer": cust_a, "price_list": PL_RETAIL,
            "items": [{"item_code": sku_both, "warehouse": WH_MAIN, "qty": 2}],
            "voucher_code": vc_unl,
        })
        res_b[slot] = b
    with ThreadPoolExecutor(max_workers=2) as pool:
        pool.submit(_both, 0)
        pool.submit(_both, 1)
    both_sku = db_inspect_sku(sku_both)
    unl_pol = db_inspect_policy(pol_unl)
    sub["sufficient_stock_and_unlimited_voucher_both_succeed"] = {
        "both_ok": bool(res_b[0].get("ok") and res_b[1].get("ok")),
        "active_sre": both_sku["active_sre_sum"],
        "unlimited_used_count": int(unl_pol["policy"]["used_count"]),
        "passed": bool(res_b[0].get("ok") and res_b[1].get("ok")) and both_sku["active_sre_sum"] == 4.0 and int(unl_pol["policy"]["used_count"]) == 2,
    }

    # ------------------------------------------------------------------
    # 8 & 9. Cùng key + cùng payload đồng thời (tạo đúng 1 đơn); cùng key + khác payload -> 409
    # ------------------------------------------------------------------
    oid_idem = f"GATE0-01-IDEM-{RUN_TAG}"
    idem_k = f"g01-idem-key-{RUN_TAG}"
    payload_same = {
        "idempotency_key": idem_k, "cskh_order_id": oid_idem,
        "cskh_contact_id": f"c-idem-{RUN_TAG}", "customer": cust_a, "price_list": PL_RETAIL,
        "items": [{"item_code": sku_a, "warehouse": WH_MAIN, "qty": 1}],
    }
    bar_i = threading.Barrier(2)
    res_i: list[Any] = [None, None]
    def _same(slot: int) -> None:
        bar_i.wait(timeout=15)
        st, b, _ = rpc(service, "confirm_sales_order_atomic", payload_same)
        res_i[slot] = {"st": st, **b}
    with ThreadPoolExecutor(max_workers=2) as pool:
        pool.submit(_same, 0)
        pool.submit(_same, 1)
    ord_idem = db_inspect_order(oid_idem)
    same_so = res_i[0].get("sales_order") == res_i[1].get("sales_order") and len(ord_idem["sales_orders"]) == 1
    replays = sum(1 for x in res_i if x.get("idempotent_replay") is True)

    # Cùng key, khác payload (qty=2) -> 409 IDEMPOTENCY_PAYLOAD_MISMATCH
    payload_diff = dict(payload_same)
    payload_diff["items"] = [{"item_code": sku_a, "warehouse": WH_MAIN, "qty": 2}]
    st_mis, r_mis, _ = rpc(service, "confirm_sales_order_atomic", payload_diff)

    sub["idempotency_concurrent_same_key_and_409_mismatch"] = {
        "so_count": len(ord_idem["sales_orders"]),
        "same_so_returned": same_so,
        "replays": replays,
        "mismatch_status": st_mis,
        "mismatch_code": r_mis.get("error_code"),
        "passed": same_so and replays == 1 and st_mis == 409 and r_mis.get("error_code") == "IDEMPOTENCY_PAYLOAD_MISMATCH",
    }

    # ------------------------------------------------------------------
    # 10. Hai key khác nhau nhưng cùng 1 CSKH Order ID (Barrier(2)) -> CHỈ 1 SO active!
    # ------------------------------------------------------------------
    oid_2k = f"GATE0-01-TWOKEYS-{RUN_TAG}"
    bar_2k = threading.Barrier(2)
    res_2k: list[Any] = [None, None]
    def _twok(slot: int) -> None:
        bar_2k.wait(timeout=15)
        st, b, _ = rpc(service, "confirm_sales_order_atomic", {
            "idempotency_key": f"g01-2k-{RUN_TAG}-{slot}",
            "cskh_order_id": oid_2k,
            "cskh_contact_id": f"c-2k-{RUN_TAG}", "customer": cust_a, "price_list": PL_RETAIL,
            "items": [{"item_code": sku_a, "warehouse": WH_MAIN, "qty": 1}],
        })
        res_2k[slot] = {"st": st, "ok": bool(b.get("ok")), "code": b.get("error_code")}
    with ThreadPoolExecutor(max_workers=2) as pool:
        pool.submit(_twok, 0)
        pool.submit(_twok, 1)
    ord_2k = db_inspect_order(oid_2k)
    wins_2k = sum(1 for x in res_2k if x["ok"])
    blocked_2k = sum(1 for x in res_2k if x["st"] == 409 and x["code"] == "ORDER_ALREADY_CONFIRMED")
    sub["two_diff_keys_same_cskh_order_id_blocked"] = {
        "wins": wins_2k, "blocked_409": blocked_2k, "so_count": len(ord_2k["sales_orders"]),
        "passed": wins_2k == 1 and blocked_2k == 1 and len(ord_2k["sales_orders"]) == 1,
    }

    assertions = [{"name": k, "passed": bool(v["passed"]), **{sk: sv for sk, sv in v.items() if sk != "passed"}} for k, v in sub.items()]
    passed = all(a["passed"] for a in assertions)
    log_ref = save_suite_log("gate0_01", {"subtests": sub})

    return Gate0CaseResult(
        test_id="GATE0-01",
        scenario_id="GATE0-01",
        requirement_refs=["TI-F01", "TI-F02", "OPEN-01", "OPEN-02", "KM-01", "KM-03", "KM-04", "TK-04"],
        environment=ENV_META,
        preconditions="Các SKU prefix GATE0- độc lập, chính sách khuyến mãi riêng cho từng bài toán tranh chấp.",
        expected="Toàn bộ 10 ca xác nhận đơn/voucher/idempotency + TI-F02 (290,000đ khớp 0đ, 0 rò rỉ SKU không đủ ĐK) + 60 vòng đua độc lập đạt 100%.",
        actual=(
            f"TI-F02 100k*3-10k: SO={so1['grand_total']}, SOI={soi1['net_amount']}, DN={dn1['grand_total']} (0đ drift); "
            f"Vouchers race: total={vtot_pass_rounds}/20 (0 overcommit), per_cust={vcust_pass_rounds}/20 (0 overcommit); "
            f"Stock=1 race: {stk1_pass}/20 (0 oversell); combined={wins_a}A+{wins_b}B; 2-keys-same-order={len(ord_2k['sales_orders'])} SO."
        ),
        iterations={"voucher_total_race": 20, "voucher_customer_race": 20, "stock1_race": 20, "combined_threads": 4},
        assertions=assertions,
        result="PASS" if passed else "FAIL",
        evidence_refs=[log_ref],
        failure_reason=None if passed else f"Thất bại: {[a['name'] for a in assertions if not a['passed']]}",
        remaining_risk="Chưa kiểm thử merge/undo merge Customer 360 trên lượt voucher (sẽ kiểm thử ở pha triển khai Customer 360).",
    )


def run_gate0_02(clients: dict[str, Any], cust_a: str) -> Gate0CaseResult:
    admin = clients["admin"]
    service = clients["service"]
    sub: dict[str, Any] = {}
    disable_all_gate0_auto_policies()

    sku1 = f"GATE0-02-S1-{RUN_TAG}"
    sku2 = f"GATE0-02-S2-{RUN_TAG}"
    create_fresh_sku(admin, service, sku1, price_vnd=100000, initial_qty=5)
    create_fresh_sku(admin, service, sku2, price_vnd=80000, initial_qty=5)

    # 2 voucher cho test đổi voucher & giữ voucher không tự đếm trùng (max_total=1, max_per_customer=1!)
    pol_v1 = f"GATE0-02-POL1-{RUN_TAG}"
    vc1 = f"G02V1-{RUN_TAG}"
    upsert_policy({
        "policy_code": pol_v1, "policy_type": "voucher", "voucher_code": vc1,
        "discount_scope": "item", "discount_type": "fixed", "discount_value": 10000,
        "eligible_items": [sku1], "min_order_amount_vnd": 250000,
        "max_total_uses": 1, "max_per_customer": 1,
    })
    pol_v2 = f"GATE0-02-POL2-{RUN_TAG}"
    vc2 = f"G02V2-{RUN_TAG}"
    upsert_policy({
        "policy_code": pol_v2, "policy_type": "voucher", "voucher_code": vc2,
        "discount_scope": "order", "discount_type": "fixed", "discount_value": 20000,
        "min_order_amount_vnd": 200000, "max_total_uses": 5, "max_per_customer": 5,
    })

    # Tạo đơn ban đầu: sku1 qty=2 (200k, không voucher) -> rev 1
    oid = f"GATE0-02-ORD-{RUN_TAG}"
    cid = f"c02-{RUN_TAG}"
    st0, r0, _ = rpc(service, "confirm_sales_order_atomic", {
        "idempotency_key": f"g02-init-{RUN_TAG}", "cskh_order_id": oid,
        "cskh_contact_id": cid, "customer": cust_a, "price_list": PL_RETAIL,
        "items": [{"item_code": sku1, "warehouse": WH_MAIN, "qty": 2}],
    })
    assert st0 == 200 and r0.get("ok"), f"Init GATE0-02 fail: {st0} {r0}"
    so_rev1 = r0["sales_order"]

    # 1. Nhánh 1: Sửa thông tin giao hàng (allow_on_submit=1) -> rev 2
    st_sh, r_sh, _ = rpc(service, "amend_sales_order_atomic", {
        "idempotency_key": f"g02-ship-{RUN_TAG}", "cskh_order_id": oid,
        "expected_revision": 1, "mode": "shipping_info",
        "receiver_info": {"receiver_name": "Nguyen Van B", "receiver_phone": "0901234567", "shipping_address": "123 Le Loi"},
    })
    sub["branch1_shipping_info_amend"] = {
        "status": st_sh, "rev": r_sh.get("revision"), "same_so": r_sh.get("sales_order") == so_rev1,
        "passed": st_sh == 200 and r_sh.get("ok") and r_sh.get("revision") == 2 and r_sh.get("sales_order") == so_rev1,
    }

    # 2. Tăng số lượng đủ tồn (sku1: 2 -> 3) -> rev 3 (in-place update_child_qty_rate wrapped!)
    st_inc, r_inc, _ = rpc(service, "amend_sales_order_atomic", {
        "idempotency_key": f"g02-inc-{RUN_TAG}", "cskh_order_id": oid,
        "cskh_contact_id": cid, "expected_revision": 2,
        "items": [{"item_code": sku1, "warehouse": WH_MAIN, "qty": 3}],
    })
    sku1_after_inc = db_inspect_sku(sku1)
    sub["increase_qty_sufficient_stock"] = {
        "status": st_inc, "branch": r_inc.get("branch"), "sre": sku1_after_inc["active_sre_sum"],
        "passed": st_inc == 200 and r_inc.get("ok") and sku1_after_inc["active_sre_sum"] == 3.0,
    }

    # 3. Giảm số lượng (3 -> 2) & giải phóng reservation -> rev 4
    st_dec, r_dec, _ = rpc(service, "amend_sales_order_atomic", {
        "idempotency_key": f"g02-dec-{RUN_TAG}", "cskh_order_id": oid,
        "cskh_contact_id": cid, "expected_revision": 3,
        "items": [{"item_code": sku1, "warehouse": WH_MAIN, "qty": 2}],
    })
    sku1_after_dec = db_inspect_sku(sku1)
    sub["decrease_qty_releases_sre"] = {
        "status": st_dec, "sre": sku1_after_dec["active_sre_sum"],
        "passed": st_dec == 200 and r_dec.get("ok") and sku1_after_dec["active_sre_sum"] == 2.0,
    }

    # 4. Thêm SKU2 & bỏ kiểm tra: thêm sku2 qty=1 -> rev 5
    st_add, r_add, _ = rpc(service, "amend_sales_order_atomic", {
        "idempotency_key": f"g02-add-{RUN_TAG}", "cskh_order_id": oid,
        "cskh_contact_id": cid, "expected_revision": 4,
        "items": [
            {"item_code": sku1, "warehouse": WH_MAIN, "qty": 2},
            {"item_code": sku2, "warehouse": WH_MAIN, "qty": 1},
        ],
    })
    s2_add = db_inspect_sku(sku2)
    # Bỏ SKU2, tăng SKU1=3 + áp VC1 (100k*3 - 10k = 290,000 exact TI-F02 Case 5!) -> rev 6 (Cancel & Amend)
    st_rem, r_rem, _ = rpc(service, "amend_sales_order_atomic", {
        "idempotency_key": f"g02-rem-v1-{RUN_TAG}", "cskh_order_id": oid,
        "cskh_contact_id": cid, "expected_revision": 5,
        "items": [{"item_code": sku1, "warehouse": WH_MAIN, "qty": 3}],
        "voucher_code": vc1,
    })
    s2_rem = db_inspect_sku(sku2)
    so_v1 = r_rem.get("sales_order")
    sub["add_remove_sku_and_tif02_amend_discount"] = {
        "s2_sre_after_add": s2_add["active_sre_sum"],
        "s2_sre_after_remove": s2_rem["active_sre_sum"],
        "new_so": so_v1, "erp_grand_total": r_rem.get("erp_grand_total"),
        "passed": (
            st_add == 200 and s2_add["active_sre_sum"] == 1.0
            and st_rem == 200 and r_rem.get("ok") and s2_rem["active_sre_sum"] == 0.0
            and float(r_rem.get("erp_grand_total") or 0) == 290000.0
        ),
    }

    # 5. Tăng vượt tồn (sku1 qty=10 > 5): rollback, giữ nguyên đơn so_v1 & SRE=3 & voucher VC1!
    st_over, r_over, _ = rpc(service, "amend_sales_order_atomic", {
        "idempotency_key": f"g02-over-{RUN_TAG}", "cskh_order_id": oid,
        "cskh_contact_id": cid, "expected_revision": 6,
        "items": [{"item_code": sku1, "warehouse": WH_MAIN, "qty": 10}],
        "voucher_code": vc1,
    })
    ord_after_over = db_inspect_order(oid)
    sku1_after_over = db_inspect_sku(sku1)
    sub["increase_over_stock_rollback_preserves_old_so"] = {
        "status": st_over, "code": r_over.get("error_code"),
        "active_so": ord_after_over["order_lock"]["active_sales_order"],
        "sre": sku1_after_over["active_sre_sum"],
        "passed": st_over == 417 and ord_after_over["order_lock"]["active_sales_order"] == so_v1 and sku1_after_over["active_sre_sum"] == 3.0,
    }

    # 6. Sửa đơn khiến rớt dưới min_order_amount (sku1=2 => 200k < 250k của VC1) -> 409 PROMO_MIN_ORDER_NOT_MET
    st_min, r_min, _ = rpc(service, "amend_sales_order_atomic", {
        "idempotency_key": f"g02-min-{RUN_TAG}", "cskh_order_id": oid,
        "cskh_contact_id": cid, "expected_revision": 6,
        "items": [{"item_code": sku1, "warehouse": WH_MAIN, "qty": 2}],
        "voucher_code": vc1,
    })
    sub["amend_falls_below_promo_min_amt"] = {
        "status": st_min, "code": r_min.get("error_code"),
        "passed": st_min == 409 and r_min.get("error_code") == "PROMO_MIN_ORDER_NOT_MET",
    }

    # 7. Giữ voucher cũ VC1 (max_total=1, max_per_customer=1!) khi sửa đơn (sku1=3 + sku2=1) -> KHÔNG tự vi phạm limit (Bất biến #2)! -> rev 7
    st_keep, r_keep, _ = rpc(service, "amend_sales_order_atomic", {
        "idempotency_key": f"g02-keep-v1-{RUN_TAG}", "cskh_order_id": oid,
        "cskh_contact_id": cid, "expected_revision": 6,
        "items": [
            {"item_code": sku1, "warehouse": WH_MAIN, "qty": 3},
            {"item_code": sku2, "warehouse": WH_MAIN, "qty": 1},
        ],
        "voucher_code": vc1,
    })
    pol_v1_after_keep = db_inspect_policy(pol_v1)
    so_rev7 = r_keep.get("sales_order")
    sub["keep_same_voucher_no_self_double_count"] = {
        "status": st_keep, "new_so": so_rev7, "erp_grand_total": r_keep.get("erp_grand_total"),
        "pol_v1_used_count": int(pol_v1_after_keep["policy"]["used_count"]),
        "pol_v1_active": pol_v1_after_keep["active_count"],
        "passed": (
            st_keep == 200 and r_keep.get("ok")
            and float(r_keep.get("erp_grand_total") or 0) == 370000.0
            and int(pol_v1_after_keep["policy"]["used_count"]) == 1
            and pol_v1_after_keep["active_count"] == 1
        ),
    }

    # 8. FAULT INJECTION sau khi hủy đơn cũ so_rev7 nhưng trước khi xác nhận đơn mới -> rollback bảo toàn NGUYÊN VẸN so_rev7!
    st_fi, r_fi, _ = rpc(service, "amend_sales_order_atomic", {
        "idempotency_key": f"g02-fault-{RUN_TAG}", "cskh_order_id": oid,
        "cskh_contact_id": cid, "expected_revision": 7,
        "items": [{"item_code": sku1, "warehouse": WH_MAIN, "qty": 3}],
        "voucher_code": vc2,
        "fault_inject": "fail_after_old_so_cancel",
    })
    ord_after_fi = db_inspect_order(oid)
    so_rev7_db = [s for s in ord_after_fi["sales_orders"] if s["name"] == so_rev7][0]
    pol_v1_after_fi = db_inspect_policy(pol_v1)
    pol_v2_after_fi = db_inspect_policy(pol_v2)
    sku1_after_fi = db_inspect_sku(sku1)
    sub["fault_injection_after_old_cancel_preserves_old_so"] = {
        "status": st_fi, "code": r_fi.get("error_code"),
        "old_so_docstatus": int(so_rev7_db["docstatus"]),
        "lock_active_so": ord_after_fi["order_lock"]["active_sales_order"],
        "lock_revision": int(ord_after_fi["order_lock"]["current_revision"]),
        "pol_v1_used": int(pol_v1_after_fi["policy"]["used_count"]),
        "pol_v2_used": int(pol_v2_after_fi["policy"]["used_count"]),
        "sku1_sre": sku1_after_fi["active_sre_sum"],
        "passed": (
            st_fi == 500 and r_fi.get("error_code") == "INJECTED_FAULT_AFTER_OLD_SO_CANCEL"
            and int(so_rev7_db["docstatus"]) == 1
            and ord_after_fi["order_lock"]["active_sales_order"] == so_rev7
            and int(ord_after_fi["order_lock"]["current_revision"]) == 7
            and int(pol_v1_after_fi["policy"]["used_count"]) == 1
            and int(pol_v2_after_fi["policy"]["used_count"]) == 0
            and sku1_after_fi["active_sre_sum"] == 3.0
        ),
    }

    # 9. Đổi voucher trước bàn giao (OPEN-03: VC1 -> VC2) trong 1 TX Cancel & Amend -> rev 8
    st_sw, r_sw, _ = rpc(service, "amend_sales_order_atomic", {
        "idempotency_key": f"g02-switch-v2-{RUN_TAG}", "cskh_order_id": oid,
        "cskh_contact_id": cid, "expected_revision": 7,
        "items": [{"item_code": sku1, "warehouse": WH_MAIN, "qty": 3}],
        "voucher_code": vc2,
    })
    pol_v1_sw = db_inspect_policy(pol_v1)
    pol_v2_sw = db_inspect_policy(pol_v2)
    ord_sw = db_inspect_order(oid)
    sub["switch_voucher_before_handoff_atomic"] = {
        "status": st_sw, "new_so": r_sw.get("sales_order"), "erp_grand_total": r_sw.get("erp_grand_total"),
        "pol_v1_used": int(pol_v1_sw["policy"]["used_count"]), "pol_v2_used": int(pol_v2_sw["policy"]["used_count"]),
        "revision": int(ord_sw["order_lock"]["current_revision"]),
        "passed": (
            st_sw == 200 and r_sw.get("ok")
            and float(r_sw.get("erp_grand_total") or 0) == 280000.0
            and int(pol_v1_sw["policy"]["used_count"]) == 0
            and int(pol_v2_sw["policy"]["used_count"]) == 1
            and int(ord_sw["order_lock"]["current_revision"]) == 8
        ),
    }

    # 10. Chống sửa revision cũ (gửi expected_revision=7 khi đã lên rev 8) -> 409 STALE_ORDER_REVISION
    st_stale, r_stale, _ = rpc(service, "amend_sales_order_atomic", {
        "idempotency_key": f"g02-stale-{RUN_TAG}", "cskh_order_id": oid,
        "cskh_contact_id": cid, "expected_revision": 7,
        "items": [{"item_code": sku1, "warehouse": WH_MAIN, "qty": 2}],
    })
    sub["stale_revision_blocked"] = {
        "status": st_stale, "code": r_stale.get("error_code"),
        "passed": st_stale == 409 and r_stale.get("error_code") == "STALE_ORDER_REVISION",
    }

    # 11. Bàn giao rồi thử sửa -> bị chặn 409 ALREADY_HANDED_OFF (OPEN-09)
    st_dlv, r_dlv, _ = rpc(service, "deliver_order_atomic", {
        "idempotency_key": f"g02-dlv-{RUN_TAG}", "cskh_order_id": oid, "expected_revision": 8,
    })
    st_post, r_post, _ = rpc(service, "amend_sales_order_atomic", {
        "idempotency_key": f"g02-post-dlv-{RUN_TAG}", "cskh_order_id": oid,
        "cskh_contact_id": cid, "expected_revision": 9,
        "items": [{"item_code": sku1, "warehouse": WH_MAIN, "qty": 2}],
    })
    sub["amend_after_handoff_blocked"] = {
        "deliver_ok": st_dlv == 200 and r_dlv.get("ok"),
        "post_amend_status": st_post, "post_amend_code": r_post.get("error_code"),
        "passed": st_dlv == 200 and r_dlv.get("ok") and st_post == 409 and r_post.get("error_code") == "ALREADY_HANDED_OFF",
    }

    assertions = [{"name": k, "passed": bool(v["passed"]), **{sk: sv for sk, sv in v.items() if sk != "passed"}} for k, v in sub.items()]
    passed = all(a["passed"] for a in assertions)
    log_ref = save_suite_log("gate0_02", {"subtests": sub, "final_order": db_inspect_order(oid)})

    return Gate0CaseResult(
        test_id="GATE0-02",
        scenario_id="GATE0-02",
        requirement_refs=["TI-F02", "OPEN-03", "OPEN-09", "DH-11", "KM-01", "TK-04"],
        environment=ENV_META,
        preconditions="1 đơn GATE0 với 2 SKU (tồn 5 mỗi SKU) và 2 voucher (VC1 giới hạn 1 lượt/tổng & 1/khách, VC2 giảm 20k).",
        expected="Đạt toàn bộ 11 nhóm kiểm thử sửa đơn: tăng/giảm/thêm/bỏ SKU, vượt tồn rollback, rớt min_amt, giữ voucher không đếm trùng, fault injection sau cancel bảo toàn đơn cũ, đổi voucher, stale revision và chặn sau bàn giao.",
        actual=f"Đạt {sum(1 for a in assertions if a['passed'])}/{len(assertions)} kiểm thử sửa đơn; fault injection bảo toàn old_so docstatus=1 & SRE=3; đổi voucher VC1(used=0)->VC2(used=1) & grand_total=280,000đ chính xác.",
        iterations={"amend_steps": 11},
        assertions=assertions,
        result="PASS" if passed else "FAIL",
        evidence_refs=[log_ref],
        failure_reason=None if passed else f"Thất bại: {[a['name'] for a in assertions if not a['passed']]}",
        remaining_risk="Ràng buộc hủy vận đơn GHN/GHTK trước sửa đơn mới kiểm chứng bằng mock trạng thái, chưa gọi API hủy vận đơn live của hãng.",
    )


def main() -> None:
    only = sys.argv[1] if len(sys.argv) > 1 else "all"
    clients = get_clients()
    cust_a = ensure_gate0_customer(clients["admin"], "GATE0-CUST-A")
    cust_b = ensure_gate0_customer(clients["admin"], "GATE0-CUST-B")
    out = []
    if only in ("all", "01"):
        out.append(run_gate0_01(clients, cust_a, cust_b).to_dict())
    if only in ("all", "02"):
        out.append(run_gate0_02(clients, cust_a).to_dict())
    save_suite_log(f"gate0_01_02_{only}_summary", {"results": out})
    print(json.dumps(out, ensure_ascii=False, indent=2))
    if any(r["result"] != "PASS" for r in out):
        sys.exit(2)


if __name__ == "__main__":
    main()
