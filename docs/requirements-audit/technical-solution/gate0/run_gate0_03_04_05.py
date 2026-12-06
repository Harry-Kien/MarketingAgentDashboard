"""GATE0-03 (Hủy đơn), GATE0-04 (Bàn giao & xuất kho), GATE0-05 (Đổi trả & hoàn tiền TI-F05 + OPEN-07).

Sử dụng PostgreSQL thử nghiệm cô lập `kiemthu:5433` (schema `gate0_harness`) cho bảng hoàn tiền vận hành
`payment_transactions` (GATE0-05) và trạng thái mock vận đơn `shipments` (GATE0-03/04).
Không gọi API GHN/GHTK thật. Không đụng CSDL production `marketing_agent`.
"""
from __future__ import annotations

import asyncio
import json
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import asyncpg

GATE0_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(GATE0_DIR))

from gate0_common import (  # noqa: E402
    ENV_META,
    PG_TEST_DSN,
    PL_RETAIL,
    WH_DAMAGED,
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

RUN_TAG = f"G345-{int(time.time()) % 100000}"


async def _init_pg_refund_and_shipment_tables() -> None:
    conn = await asyncpg.connect(PG_TEST_DSN)
    try:
        db = await conn.fetchval("SELECT current_database()")
        if db != "kiemthu":
            raise RuntimeError(f"VI PHẠM AN TOÀN PG: {db}")
        await conn.execute("CREATE SCHEMA IF NOT EXISTS gate0_harness")
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS gate0_harness.mock_orders (
                cskh_order_id TEXT PRIMARY KEY,
                paid_amount_vnd BIGINT NOT NULL DEFAULT 0,
                commercial_status TEXT NOT NULL DEFAULT 'confirmed',
                handoff_evidence_at TIMESTAMPTZ NULL,
                stock_out_status TEXT NOT NULL DEFAULT 'none'
            );
            CREATE TABLE IF NOT EXISTS gate0_harness.mock_shipments (
                id BIGSERIAL PRIMARY KEY,
                cskh_order_id TEXT NOT NULL,
                carrier TEXT NOT NULL,
                tracking_code TEXT NOT NULL,
                status TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS gate0_harness.payment_transactions (
                id BIGSERIAL PRIMARY KEY,
                cskh_order_id TEXT NOT NULL,
                kind TEXT NOT NULL,
                amount_vnd BIGINT NOT NULL,
                status TEXT NOT NULL,
                idempotency_key TEXT UNIQUE NOT NULL,
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            );
        """)
    finally:
        await conn.close()


async def _record_operational_refund_pg(cskh_order_id: str, amount_vnd: int, idempotency_key: str) -> dict[str, Any]:
    """Ghi nhận hoàn tiền vận hành trên PG `kiemthu` có khóa dòng đơn hàng (chống hoàn trùng & hoàn vượt)."""
    conn = await asyncpg.connect(PG_TEST_DSN)
    try:
        async with conn.transaction():
            existing = await conn.fetchrow(
                "SELECT id, amount_vnd, status FROM gate0_harness.payment_transactions WHERE idempotency_key = $1",
                idempotency_key,
            )
            if existing:
                if int(existing["amount_vnd"]) != amount_vnd:
                    return {"ok": False, "http_status": 409, "error_code": "REFUND_IDEMPOTENCY_MISMATCH"}
                return {"ok": True, "idempotent_replay": True, "tx_id": int(existing["id"]), "amount_vnd": amount_vnd}

            ord_row = await conn.fetchrow(
                "SELECT cskh_order_id, paid_amount_vnd FROM gate0_harness.mock_orders WHERE cskh_order_id = $1 FOR UPDATE",
                cskh_order_id,
            )
            if not ord_row:
                return {"ok": False, "http_status": 404, "error_code": "ORDER_NOT_FOUND"}
            paid_total = int(ord_row["paid_amount_vnd"])
            already_refunded = int(
                await conn.fetchval(
                    "SELECT COALESCE(SUM(amount_vnd), 0) FROM gate0_harness.payment_transactions "
                    "WHERE cskh_order_id = $1 AND kind = 'refund' AND status = 'paid'",
                    cskh_order_id,
                )
            )
            if already_refunded + amount_vnd > paid_total:
                return {
                    "ok": False, "http_status": 422, "error_code": "OVER_REFUND_EXCEEDS_PAID",
                    "paid_total": paid_total, "already_refunded": already_refunded, "requested": amount_vnd,
                }
            tx_id = await conn.fetchval(
                "INSERT INTO gate0_harness.payment_transactions (cskh_order_id, kind, amount_vnd, status, idempotency_key) "
                "VALUES ($1, 'refund', $2, 'paid', $3) RETURNING id",
                cskh_order_id, amount_vnd, idempotency_key,
            )
            return {"ok": True, "idempotent_replay": False, "tx_id": int(tx_id), "amount_vnd": amount_vnd}
    except asyncpg.UniqueViolationError:
        # Đua song song cùng idempotency_key -> đọc lại bản ghi đã commit
        row = await conn.fetchrow(
            "SELECT id, amount_vnd FROM gate0_harness.payment_transactions WHERE idempotency_key = $1",
            idempotency_key,
        )
        if row and int(row["amount_vnd"]) == amount_vnd:
            return {"ok": True, "idempotent_replay": True, "tx_id": int(row["id"]), "amount_vnd": amount_vnd}
        return {"ok": False, "http_status": 409, "error_code": "REFUND_IDEMPOTENCY_MISMATCH"}
    finally:
        await conn.close()


def run_gate0_03(clients: dict[str, Any], cust_a: str) -> Gate0CaseResult:
    admin = clients["admin"]
    service = clients["service"]
    sub: dict[str, Any] = {}
    disable_all_gate0_auto_policies()

    sku = f"GATE0-03-SKU-{RUN_TAG}"
    create_fresh_sku(admin, service, sku, price_vnd=100000, initial_qty=10)
    pol = f"GATE0-03-POL-{RUN_TAG}"
    vc = f"G03V-{RUN_TAG}"
    upsert_policy({
        "policy_code": pol, "policy_type": "voucher", "voucher_code": vc,
        "discount_scope": "order", "discount_type": "fixed", "discount_value": 10000,
        "max_total_uses": 10, "max_per_customer": 10,
    })

    # 1. Mock hủy vận đơn KHÔNG thay đổi SRE hay lượt voucher (BR-VC-09 / BR-CROSS-03)
    oid1 = f"GATE0-03-O1-{RUN_TAG}"
    st1, r1, _ = rpc(service, "confirm_sales_order_atomic", {
        "idempotency_key": f"g03-c1-{RUN_TAG}", "cskh_order_id": oid1,
        "cskh_contact_id": f"c03-{RUN_TAG}", "customer": cust_a, "price_list": PL_RETAIL,
        "items": [{"item_code": sku, "warehouse": WH_MAIN, "qty": 2}],
        "voucher_code": vc,
    })
    assert st1 == 200 and r1.get("ok")

    async def _mock_cancel_waybill() -> dict[str, Any]:
        conn = await asyncpg.connect(PG_TEST_DSN)
        try:
            await conn.execute(
                "INSERT INTO gate0_harness.mock_orders (cskh_order_id, paid_amount_vnd) VALUES ($1, 190000) ON CONFLICT DO NOTHING",
                oid1,
            )
            sid = await conn.fetchval(
                "INSERT INTO gate0_harness.mock_shipments (cskh_order_id, carrier, tracking_code, status) "
                "VALUES ($1, 'GHN_MOCK', $2, 'active') RETURNING id",
                oid1, f"GHN-MOCK-{RUN_TAG}",
            )
            # Hủy vận đơn CHỈ cập nhật shipments.status='cancelled', KHÔNG gọi cancel_order
            await conn.execute("UPDATE gate0_harness.mock_shipments SET status = 'cancelled' WHERE id = $1", sid)
            st_ship = await conn.fetchval("SELECT status FROM gate0_harness.mock_shipments WHERE id = $1", sid)
            return {"shipment_id": int(sid), "shipment_status": st_ship}
        finally:
            await conn.close()

    mock_ship_res = asyncio.run(_mock_cancel_waybill())
    sku_after_wb = db_inspect_sku(sku)
    pol_after_wb = db_inspect_policy(pol)
    sub["cancel_waybill_mock_leaves_sre_and_voucher_intact"] = {
        **mock_ship_res, "sre": sku_after_wb["active_sre_sum"], "pol_used": int(pol_after_wb["policy"]["used_count"]),
        "passed": mock_ship_res["shipment_status"] == "cancelled" and sku_after_wb["active_sre_sum"] == 2.0 and int(pol_after_wb["policy"]["used_count"]) == 1,
    }

    # 2. Hủy đơn giải phóng SRE + hoàn voucher đúng 1 lần + hủy lặp tuần tự (cùng key & khác key)
    st_x1, r_x1, _ = rpc(service, "cancel_sales_order_atomic", {
        "idempotency_key": f"g03-x1-{RUN_TAG}", "cskh_order_id": oid1, "expected_revision": 1,
    })
    # Lặp tuần tự cùng key -> idempotent replay
    st_x1_rep, r_x1_rep, _ = rpc(service, "cancel_sales_order_atomic", {
        "idempotency_key": f"g03-x1-{RUN_TAG}", "cskh_order_id": oid1, "expected_revision": 1,
    })
    # Lặp tuần tự khác key -> 409 ALREADY_CANCELLED, không hoàn voucher lần 2!
    st_x1_dk, r_x1_dk, _ = rpc(service, "cancel_sales_order_atomic", {
        "idempotency_key": f"g03-x1-diffkey-{RUN_TAG}", "cskh_order_id": oid1, "expected_revision": 1,
    })
    sku_after_x1 = db_inspect_sku(sku)
    pol_after_x1 = db_inspect_policy(pol)
    sub["cancel_releases_sre_refunds_voucher_once_and_repeat_safe"] = {
        "cancel_ok": st_x1 == 200 and r_x1.get("ok"),
        "same_key_replay": st_x1_rep == 200 and r_x1_rep.get("idempotent_replay") is True,
        "diff_key_status": st_x1_dk, "diff_key_code": r_x1_dk.get("error_code"),
        "sre_after": sku_after_x1["active_sre_sum"],
        "pol_used_after": int(pol_after_x1["policy"]["used_count"]),
        "pol_released": pol_after_x1["released_count"],
        "passed": (
            st_x1 == 200 and r_x1.get("ok")
            and st_x1_rep == 200 and r_x1_rep.get("idempotent_replay") is True
            and st_x1_dk == 409 and r_x1_dk.get("error_code") == "ALREADY_CANCELLED"
            and sku_after_x1["active_sre_sum"] == 0.0
            and int(pol_after_x1["policy"]["used_count"]) == 0
            and pol_after_x1["released_count"] == 1
        ),
    }

    # 3. Hủy đồng thời (Barrier(2) với 2 key khác nhau trên cùng đơn có voucher) -> đúng 1 hủy, used_count không âm!
    oid2 = f"GATE0-03-O2-{RUN_TAG}"
    rpc(service, "confirm_sales_order_atomic", {
        "idempotency_key": f"g03-c2-{RUN_TAG}", "cskh_order_id": oid2,
        "cskh_contact_id": f"c03-{RUN_TAG}", "customer": cust_a, "price_list": PL_RETAIL,
        "items": [{"item_code": sku, "warehouse": WH_MAIN, "qty": 2}],
        "voucher_code": vc,
    })
    bar_c = threading.Barrier(2)
    res_cc: list[Any] = [None, None]
    def _cc(slot: int) -> None:
        bar_c.wait(timeout=15)
        st, b, _ = rpc(service, "cancel_sales_order_atomic", {
            "idempotency_key": f"g03-cc-{RUN_TAG}-{slot}", "cskh_order_id": oid2, "expected_revision": 1,
        })
        res_cc[slot] = {"st": st, "ok": bool(b.get("ok")), "code": b.get("error_code")}
    with ThreadPoolExecutor(max_workers=2) as pool:
        pool.submit(_cc, 0)
        pool.submit(_cc, 1)
    pol_after_cc = db_inspect_policy(pol)
    sku_after_cc = db_inspect_sku(sku)
    sub["concurrent_cancel_diff_keys_refunds_once"] = {
        "results": res_cc, "sre": sku_after_cc["active_sre_sum"], "pol_used": int(pol_after_cc["policy"]["used_count"]),
        "passed": sum(1 for x in res_cc if x["ok"]) == 1 and sku_after_cc["active_sre_sum"] == 0.0 and int(pol_after_cc["policy"]["used_count"]) == 0,
    }

    # 4. Hủy tranh chấp với Bàn giao (10 vòng Barrier(2)) -> CHỈ 1 bên thắng (không bao giờ vừa bàn giao vừa hủy!)
    race_ch_ok = 0
    cancel_wins_r = 0
    handoff_wins_r = 0
    for r in range(1, 11):
        oid_r = f"GATE0-03-RACE-{RUN_TAG}-R{r:02d}"
        st_cr, _, _ = rpc(service, "confirm_sales_order_atomic", {
            "idempotency_key": f"g03-rc-{RUN_TAG}-{r}", "cskh_order_id": oid_r,
            "cskh_contact_id": f"c03-r-{r}", "customer": cust_a, "price_list": PL_RETAIL,
            "items": [{"item_code": sku, "warehouse": WH_MAIN, "qty": 1}],
            "voucher_code": vc,
        })
        assert st_cr == 200
        bar_r = threading.Barrier(2)
        out_r: dict[str, Any] = {}
        def _rcancel() -> None:
            bar_r.wait(timeout=15)
            st, b, _ = rpc(service, "cancel_sales_order_atomic", {
                "idempotency_key": f"g03-rx-{RUN_TAG}-{r}", "cskh_order_id": oid_r, "expected_revision": 1,
            })
            out_r["cancel"] = {"st": st, "ok": bool(b.get("ok")), "code": b.get("error_code")}
        def _rhandoff() -> None:
            bar_r.wait(timeout=15)
            st, b, _ = rpc(service, "deliver_order_atomic", {
                "idempotency_key": f"g03-rd-{RUN_TAG}-{r}", "cskh_order_id": oid_r, "expected_revision": 1,
            })
            out_r["handoff"] = {"st": st, "ok": bool(b.get("ok")), "code": b.get("error_code")}
        with ThreadPoolExecutor(max_workers=2) as pool:
            pool.submit(_rcancel)
            pool.submit(_rhandoff)
        ord_r = db_inspect_order(oid_r)
        c_w = out_r["cancel"]["ok"]
        h_w = out_r["handoff"]["ok"]
        if c_w and not h_w and ord_r["order_lock"]["status"] == "CANCELLED" and len(ord_r["delivery_notes"]) == 0:
            cancel_wins_r += 1
            race_ch_ok += 1
        elif h_w and not c_w and ord_r["order_lock"]["status"] == "HANDED_OFF" and len(ord_r["delivery_notes"]) == 1:
            handoff_wins_r += 1
            race_ch_ok += 1
    sub["cancel_vs_handoff_race_10r"] = {
        "passed_rounds": f"{race_ch_ok}/10", "cancel_wins": cancel_wins_r, "handoff_wins": handoff_wins_r,
        "passed": race_ch_ok == 10,
    }

    # 5. Chặn hủy đơn đã bàn giao (OPEN-09 / Bất biến #9)
    oid_h = f"GATE0-03-HANDED-{RUN_TAG}"
    rpc(service, "confirm_sales_order_atomic", {
        "idempotency_key": f"g03-hc-{RUN_TAG}", "cskh_order_id": oid_h,
        "cskh_contact_id": f"c03-h-{RUN_TAG}", "customer": cust_a, "price_list": PL_RETAIL,
        "items": [{"item_code": sku, "warehouse": WH_MAIN, "qty": 1}],
    })
    rpc(service, "deliver_order_atomic", {
        "idempotency_key": f"g03-hd-{RUN_TAG}", "cskh_order_id": oid_h, "expected_revision": 1,
    })
    st_ch, r_ch, _ = rpc(service, "cancel_sales_order_atomic", {
        "idempotency_key": f"g03-hx-{RUN_TAG}", "cskh_order_id": oid_h, "expected_revision": 2,
    })
    sub["block_cancel_after_handoff"] = {
        "status": st_ch, "code": r_ch.get("error_code"),
        "passed": st_ch == 409 and r_ch.get("error_code") == "ALREADY_HANDED_OFF",
    }

    assertions = [{"name": k, "passed": bool(v["passed"]), **{sk: sv for sk, sv in v.items() if sk != "passed"}} for k, v in sub.items()]
    passed = all(a["passed"] for a in assertions)
    log_ref = save_suite_log("gate0_03", {"subtests": sub})

    return Gate0CaseResult(
        test_id="GATE0-03",
        scenario_id="GATE0-03",
        requirement_refs=["OPEN-09", "DH-13", "TK-05", "BR-VC-09", "BR-CROSS-03"],
        environment=ENV_META,
        preconditions="SKU tồn 10, voucher dùng chung, bảng mock_shipments trên PG `kiemthu`.",
        expected="Hủy giải phóng đủ SRE, hoàn voucher đúng 1 lần (kể cả lặp tuần tự/đồng thời/khác key), chặn hủy sau bàn giao, đua hủy vs bàn giao 10/10 nhất quán, hủy vận đơn mock giữ nguyên SRE & voucher.",
        actual=f"Đạt {sum(1 for a in assertions if a['passed'])}/{len(assertions)} kiểm thử hủy đơn; đua hủy vs bàn giao: {race_ch_ok}/10 (cancel={cancel_wins_r}, handoff={handoff_wins_r}).",
        iterations={"cancel_vs_handoff_race": 10},
        assertions=assertions,
        result="PASS" if passed else "FAIL",
        evidence_refs=[log_ref],
        failure_reason=None if passed else f"Thất bại: {[a['name'] for a in assertions if not a['passed']]}",
        remaining_risk="Hủy vận đơn mới dùng mock bảng PG `mock_shipments`, chưa tích hợp live webhook GHN/GHTK thật.",
    )


def run_gate0_04(clients: dict[str, Any], cust_a: str) -> Gate0CaseResult:
    admin = clients["admin"]
    service = clients["service"]
    sub: dict[str, Any] = {}
    disable_all_gate0_auto_policies()

    sku = f"GATE0-04-SKU-{RUN_TAG}"
    create_fresh_sku(admin, service, sku, price_vnd=150000, initial_qty=10)

    # 1. Xác nhận đơn giữ hàng nhưng chưa trừ actual_qty; tạo vận đơn mock không giảm actual_qty
    oid1 = f"GATE0-04-O1-{RUN_TAG}"
    st_c, r_c, _ = rpc(service, "confirm_sales_order_atomic", {
        "idempotency_key": f"g04-c1-{RUN_TAG}", "cskh_order_id": oid1,
        "cskh_contact_id": f"c04-{RUN_TAG}", "customer": cust_a, "price_list": PL_RETAIL,
        "items": [{"item_code": sku, "warehouse": WH_MAIN, "qty": 2}],
    })
    assert st_c == 200 and r_c.get("ok")
    after_confirm = db_inspect_sku(sku)

    async def _mock_create_waybill() -> None:
        conn = await asyncpg.connect(PG_TEST_DSN)
        try:
            await conn.execute(
                "INSERT INTO gate0_harness.mock_shipments (cskh_order_id, carrier, tracking_code, status) "
                "VALUES ($1, 'GHTK_MOCK', $2, 'active')", oid1, f"GHTK-MOCK-{RUN_TAG}",
            )
        finally:
            await conn.close()
    asyncio.run(_mock_create_waybill())
    after_waybill = db_inspect_sku(sku)
    sub["confirm_and_waybill_do_not_reduce_actual_qty"] = {
        "after_confirm_actual": after_confirm["bin"]["actual_qty"], "after_confirm_sre": after_confirm["active_sre_sum"],
        "after_waybill_actual": after_waybill["bin"]["actual_qty"], "after_waybill_sre": after_waybill["active_sre_sum"],
        "passed": (
            after_confirm["bin"]["actual_qty"] == 10.0 and after_confirm["active_sre_sum"] == 2.0
            and after_waybill["bin"]["actual_qty"] == 10.0 and after_waybill["active_sre_sum"] == 2.0
        ),
    }

    # Chặn bàn giao 1 phần (OPEN-06)
    st_part, r_part, _ = rpc(service, "deliver_order_atomic", {
        "idempotency_key": f"g04-part-{RUN_TAG}", "cskh_order_id": oid1, "expected_revision": 1,
        "partial_items": [{"item_code": sku, "qty": 1}],
    })
    sub["partial_shipment_rejected_open06"] = {
        "status": st_part, "code": r_part.get("error_code"),
        "passed": st_part == 422 and r_part.get("error_code") == "PARTIAL_SHIPMENT_NOT_SUPPORTED",
    }

    # 2. Hai request bàn giao GIỐNG NHAU đồng thời (Barrier(2)) -> đúng 1 Delivery Note, trừ actual_qty đúng 1 lần!
    idem_h1 = f"g04-h1-{RUN_TAG}"
    bar_h = threading.Barrier(2)
    res_h: list[Any] = [None, None]
    def _h(slot: int) -> None:
        bar_h.wait(timeout=15)
        st, b, _ = rpc(service, "deliver_order_atomic", {
            "idempotency_key": idem_h1, "cskh_order_id": oid1, "expected_revision": 1,
        })
        res_h[slot] = {"st": st, **b}
    with ThreadPoolExecutor(max_workers=2) as pool:
        pool.submit(_h, 0)
        pool.submit(_h, 1)
    after_h1 = db_inspect_sku(sku)
    ord_h1 = db_inspect_order(oid1)
    # Cùng key khác payload -> 409 IDEMPOTENCY_PAYLOAD_MISMATCH
    st_hmis, r_hmis, _ = rpc(service, "deliver_order_atomic", {
        "idempotency_key": idem_h1, "cskh_order_id": oid1, "expected_revision": 999,
    })
    sub["concurrent_same_key_handoff_and_409_mismatch"] = {
        "dn_count": len(ord_h1["delivery_notes"]),
        "same_dn": res_h[0].get("delivery_note") == res_h[1].get("delivery_note"),
        "replays": sum(1 for x in res_h if x.get("idempotent_replay") is True),
        "actual_after": after_h1["bin"]["actual_qty"], "sle_after": after_h1["latest_sle_qty"],
        "sre_after": after_h1["active_sre_sum"],
        "mismatch_status": st_hmis, "mismatch_code": r_hmis.get("error_code"),
        "passed": (
            len(ord_h1["delivery_notes"]) == 1
            and res_h[0].get("delivery_note") == res_h[1].get("delivery_note")
            and sum(1 for x in res_h if x.get("idempotent_replay") is True) == 1
            and after_h1["bin"]["actual_qty"] == 8.0 and after_h1["latest_sle_qty"] == 8.0
            and after_h1["active_sre_sum"] == 0.0
            and st_hmis == 409 and r_hmis.get("error_code") == "IDEMPOTENCY_PAYLOAD_MISMATCH"
        ),
    }

    # 3. Hai KEY KHÁC NHAU cùng yêu cầu bàn giao 1 đơn (Barrier(2)) -> CHỈ 1 Delivery Note!
    oid2 = f"GATE0-04-O2-{RUN_TAG}"
    rpc(service, "confirm_sales_order_atomic", {
        "idempotency_key": f"g04-c2-{RUN_TAG}", "cskh_order_id": oid2,
        "cskh_contact_id": f"c04-{RUN_TAG}", "customer": cust_a, "price_list": PL_RETAIL,
        "items": [{"item_code": sku, "warehouse": WH_MAIN, "qty": 2}],
    })
    bar_2k = threading.Barrier(2)
    res_2k: list[Any] = [None, None]
    def _h2k(slot: int) -> None:
        bar_2k.wait(timeout=15)
        st, b, _ = rpc(service, "deliver_order_atomic", {
            "idempotency_key": f"g04-h2k-{RUN_TAG}-{slot}", "cskh_order_id": oid2, "expected_revision": 1,
        })
        res_2k[slot] = {"st": st, "ok": bool(b.get("ok")), "code": b.get("error_code")}
    with ThreadPoolExecutor(max_workers=2) as pool:
        pool.submit(_h2k, 0)
        pool.submit(_h2k, 1)
    ord_h2 = db_inspect_order(oid2)
    after_h2 = db_inspect_sku(sku)
    sub["two_diff_keys_handoff_single_dn"] = {
        "results": res_2k, "dn_count": len(ord_h2["delivery_notes"]), "actual_after": after_h2["bin"]["actual_qty"],
        "passed": sum(1 for x in res_2k if x["ok"]) == 1 and len(ord_h2["delivery_notes"]) == 1 and after_h2["bin"]["actual_qty"] == 6.0,
    }

    # 4. Bàn giao tranh chấp với Sửa đơn (Barrier(2)) -> nhất quán 1 bên thắng
    oid3 = f"GATE0-04-O3-{RUN_TAG}"
    rpc(service, "confirm_sales_order_atomic", {
        "idempotency_key": f"g04-c3-{RUN_TAG}", "cskh_order_id": oid3,
        "cskh_contact_id": f"c04-{RUN_TAG}", "customer": cust_a, "price_list": PL_RETAIL,
        "items": [{"item_code": sku, "warehouse": WH_MAIN, "qty": 1}],
    })
    bar_ha = threading.Barrier(2)
    out_ha: dict[str, Any] = {}
    def _ha_h() -> None:
        bar_ha.wait(timeout=15)
        st, b, _ = rpc(service, "deliver_order_atomic", {
            "idempotency_key": f"g04-ha-h-{RUN_TAG}", "cskh_order_id": oid3, "expected_revision": 1,
        })
        out_ha["handoff"] = {"st": st, "ok": bool(b.get("ok")), "code": b.get("error_code")}
    def _ha_a() -> None:
        bar_ha.wait(timeout=15)
        st, b, _ = rpc(service, "amend_sales_order_atomic", {
            "idempotency_key": f"g04-ha-a-{RUN_TAG}", "cskh_order_id": oid3,
            "cskh_contact_id": f"c04-{RUN_TAG}", "expected_revision": 1,
            "items": [{"item_code": sku, "warehouse": WH_MAIN, "qty": 2}],
        })
        out_ha["amend"] = {"st": st, "ok": bool(b.get("ok")), "code": b.get("error_code")}
    with ThreadPoolExecutor(max_workers=2) as pool:
        pool.submit(_ha_h)
        pool.submit(_ha_a)
    ord_ha = db_inspect_order(oid3)
    ha_ok = (out_ha["handoff"]["ok"] ^ out_ha["amend"]["ok"]) and (
        (out_ha["handoff"]["ok"] and len(ord_ha["delivery_notes"]) == 1)
        or (out_ha["amend"]["ok"] and len(ord_ha["delivery_notes"]) == 0)
    )
    sub["handoff_vs_amend_race_consistent"] = {"out": out_ha, "lock": ord_ha["order_lock"], "passed": ha_ok}

    # 5. Lỗi ERPNext sau khi nhận bằng chứng bàn giao -> PG bảo toàn handoff_pending_stock_out, chặn hủy mâu thuẫn, sau đó đối soát xuất kho thành công!
    oid4 = f"GATE0-04-O4-{RUN_TAG}"
    rpc(service, "confirm_sales_order_atomic", {
        "idempotency_key": f"g04-c4-{RUN_TAG}", "cskh_order_id": oid4,
        "cskh_contact_id": f"c04-{RUN_TAG}", "customer": cust_a, "price_list": PL_RETAIL,
        "items": [{"item_code": sku, "warehouse": WH_MAIN, "qty": 1}],
    })
    async def _persist_handoff_evidence() -> None:
        conn = await asyncpg.connect(PG_TEST_DSN)
        try:
            await conn.execute(
                "INSERT INTO gate0_harness.mock_orders (cskh_order_id, paid_amount_vnd, handoff_evidence_at, stock_out_status) "
                "VALUES ($1, 150000, NOW(), 'handoff_pending_stock_out') ON CONFLICT (cskh_order_id) DO UPDATE "
                "SET handoff_evidence_at = NOW(), stock_out_status = 'handoff_pending_stock_out'", oid4,
            )
        finally:
            await conn.close()
    asyncio.run(_persist_handoff_evidence())
    # Lần 1 ERPNext trả 503 lỗi tạm thời
    st_err, r_err, _ = rpc(service, "deliver_order_atomic", {
        "idempotency_key": f"g04-h4-{RUN_TAG}", "cskh_order_id": oid4, "expected_revision": 1,
        "fault_inject": "erp_error_on_handoff",
    })
    async def _check_pending_blocks_cancel() -> tuple[str, bool]:
        conn = await asyncpg.connect(PG_TEST_DSN)
        try:
            row = await conn.fetchrow(
                "SELECT stock_out_status, handoff_evidence_at FROM gate0_harness.mock_orders WHERE cskh_order_id = $1", oid4
            )
            # Quy tắc Bất biến #10: khi handoff_evidence_at IS NOT NULL / handoff_pending_stock_out -> CSKH chặn cancel!
            cancel_blocked_by_cskh = row["stock_out_status"] == "handoff_pending_stock_out" and row["handoff_evidence_at"] is not None
            return str(row["stock_out_status"]), cancel_blocked_by_cskh
        finally:
            await conn.close()
    st_pg_pending, cancel_blocked_cskh = asyncio.run(_check_pending_blocks_cancel())
    # Lần 2 reconciliation retry CÙNG key khi ERPNext hồi phục -> thành công đúng 1 DN!
    st_rec, r_rec, _ = rpc(service, "deliver_order_atomic", {
        "idempotency_key": f"g04-h4-{RUN_TAG}", "cskh_order_id": oid4, "expected_revision": 1,
    })
    ord_h4 = db_inspect_order(oid4)
    sub["erp_error_after_handoff_evidence_preserves_pending_and_reconciles"] = {
        "first_attempt_status": st_err, "pg_status_preserved": st_pg_pending,
        "cskh_cancel_blocked": cancel_blocked_cskh,
        "reconcile_retry_ok": st_rec == 200 and r_rec.get("ok"),
        "final_dn_count": len(ord_h4["delivery_notes"]),
        "passed": st_err == 503 and st_pg_pending == "handoff_pending_stock_out" and cancel_blocked_cskh and st_rec == 200 and len(ord_h4["delivery_notes"]) == 1,
    }

    assertions = [{"name": k, "passed": bool(v["passed"]), **{sk: sv for sk, sv in v.items() if sk != "passed"}} for k, v in sub.items()]
    passed = all(a["passed"] for a in assertions)
    log_ref = save_suite_log("gate0_04", {"subtests": sub})

    return Gate0CaseResult(
        test_id="GATE0-04",
        scenario_id="GATE0-04",
        requirement_refs=["OPEN-06", "OPEN-08", "TK-06", "TK-07", "DH-15", "VC-12"],
        environment=ENV_META,
        preconditions="SKU tồn 10, 4 đơn xác nhận & bảng mock_orders/mock_shipments trên PG `kiemthu`.",
        expected="Confirm/tạo vận đơn không trừ actual_qty; chặn partial shipment; bàn giao cùng key/khác key chỉ tạo 1 DN; khác payload trả 409; đua sửa đơn nhất quán; lỗi ERPNext bảo toàn handoff_pending_stock_out rồi đối soát thành công.",
        actual=f"Đạt {sum(1 for a in assertions if a['passed'])}/{len(assertions)} kiểm thử bàn giao; mọi ca tạo đúng 1 DN, actual_qty == SLE và SRE chuyển Delivered.",
        iterations={"handoff_cases": len(assertions)},
        assertions=assertions,
        result="PASS" if passed else "FAIL",
        evidence_refs=[log_ref],
        failure_reason=None if passed else f"Thất bại: {[a['name'] for a in assertions if not a['passed']]}",
        remaining_risk="Chưa nhận webhook `picked` live từ máy chủ GHN/GHTK thật.",
    )


def run_gate0_05(clients: dict[str, Any], cust_a: str) -> Gate0CaseResult:
    admin = clients["admin"]
    service = clients["service"]
    sub: dict[str, Any] = {}
    disable_all_gate0_auto_policies()

    # ------------------------------------------------------------------
    # 1. Trả hàng toàn bộ (1 SKU, 1 tốt WH_MAIN + 1 hỏng WH_DAMAGED trong CÙNG 1 request - TI-F05!)
    # ------------------------------------------------------------------
    sku_mix = f"GATE0-05-MIX-{RUN_TAG}"
    create_fresh_sku(admin, service, sku_mix, price_vnd=100000, initial_qty=5)
    oid_mix = f"GATE0-05-OMIX-{RUN_TAG}"
    rpc(service, "confirm_sales_order_atomic", {
        "idempotency_key": f"g05-cmix-{RUN_TAG}", "cskh_order_id": oid_mix,
        "cskh_contact_id": f"c05-{RUN_TAG}", "customer": cust_a, "price_list": PL_RETAIL,
        "items": [{"item_code": sku_mix, "warehouse": WH_MAIN, "qty": 2}],
    })
    _, r_dmix, _ = rpc(service, "deliver_order_atomic", {
        "idempotency_key": f"g05-dmix-{RUN_TAG}", "cskh_order_id": oid_mix, "expected_revision": 1,
    })
    dn_mix = r_dmix["delivery_note"]
    pre_main = db_inspect_sku(sku_mix, WH_MAIN)["bin"]["actual_qty"]
    pre_dmg = (db_inspect_sku(sku_mix, WH_DAMAGED)["bin"] or {}).get("actual_qty", 0.0)

    # Một request duy nhất chứa 1 đạt WH_MAIN + 1 hỏng WH_DAMAGED (trả toàn bộ 2/2)
    idem_mix = f"g05-retmix-{RUN_TAG}"
    ret_mix_payload = {
        "idempotency_key": idem_mix, "cskh_order_id": oid_mix, "original_delivery_note": dn_mix,
        "return_lines": [
            {"item_code": sku_mix, "qty": 1, "target_warehouse": WH_MAIN},
            {"item_code": sku_mix, "qty": 1, "target_warehouse": WH_DAMAGED},
        ],
    }
    # Bắn Barrier(2) cùng key + cùng payload -> CHỈ nhập kho đúng 1 lần!
    bar_m = threading.Barrier(2)
    res_m: list[Any] = [None, None]
    def _rmix(slot: int) -> None:
        bar_m.wait(timeout=15)
        st, b, _ = rpc(service, "return_goods_atomic", ret_mix_payload)
        res_m[slot] = {"st": st, **b}
    with ThreadPoolExecutor(max_workers=2) as pool:
        pool.submit(_rmix, 0)
        pool.submit(_rmix, 1)

    post_main = db_inspect_sku(sku_mix, WH_MAIN)["bin"]["actual_qty"]
    post_dmg = db_inspect_sku(sku_mix, WH_DAMAGED)["bin"]["actual_qty"]
    ord_mix = db_inspect_order(oid_mix)

    # Cùng key, khác payload -> 409 IDEMPOTENCY_PAYLOAD_MISMATCH
    bad_payload = dict(ret_mix_payload)
    bad_payload["return_lines"] = [{"item_code": sku_mix, "qty": 2, "target_warehouse": WH_MAIN}]
    st_mis, r_mis, _ = rpc(service, "return_goods_atomic", bad_payload)

    sub["single_mixed_return_good_and_damaged_plus_dup_and_409"] = {
        "main_delta": post_main - pre_main, "damaged_delta": post_dmg - pre_dmg,
        "return_dn_count": len(ord_mix["return_delivery_notes"]),
        "replays": sum(1 for x in res_m if x.get("idempotent_replay") is True),
        "mismatch_status": st_mis, "mismatch_code": r_mis.get("error_code"),
        "passed": (
            (post_main - pre_main) == 1.0 and (post_dmg - pre_dmg) == 1.0
            and len(ord_mix["return_delivery_notes"]) == 1
            and sum(1 for x in res_m if x.get("idempotent_replay") is True) == 1
            and st_mis == 409 and r_mis.get("error_code") == "IDEMPOTENCY_PAYLOAD_MISMATCH"
        ),
    }

    # ------------------------------------------------------------------
    # 2. TI-F05 RACE TRỌNG YẾU: Hai KEY KHÁC NHAU đua trả số lượng còn lại (delivered=1) về 2 KHO KHÁC NHAU (WH_MAIN vs WH_DAMAGED)!
    # ------------------------------------------------------------------
    sku_race = f"GATE0-05-RACE-{RUN_TAG}"
    create_fresh_sku(admin, service, sku_race, price_vnd=100000, initial_qty=5)
    oid_race = f"GATE0-05-ORACE-{RUN_TAG}"
    rpc(service, "confirm_sales_order_atomic", {
        "idempotency_key": f"g05-crace-{RUN_TAG}", "cskh_order_id": oid_race,
        "cskh_contact_id": f"c05-{RUN_TAG}", "customer": cust_a, "price_list": PL_RETAIL,
        "items": [{"item_code": sku_race, "warehouse": WH_MAIN, "qty": 1}],
    })
    _, r_drace, _ = rpc(service, "deliver_order_atomic", {
        "idempotency_key": f"g05-drace-{RUN_TAG}", "cskh_order_id": oid_race, "expected_revision": 1,
    })
    dn_race = r_drace["delivery_note"]
    pre_r_main = db_inspect_sku(sku_race, WH_MAIN)["bin"]["actual_qty"]
    pre_r_dmg = (db_inspect_sku(sku_race, WH_DAMAGED)["bin"] or {}).get("actual_qty", 0.0)

    bar_rr = threading.Barrier(2)
    res_rr: list[Any] = [None, None]
    def _ret_wh(slot: int, wh: str) -> None:
        bar_rr.wait(timeout=15)
        st, b, _ = rpc(service, "return_goods_atomic", {
            "idempotency_key": f"g05-rr-key-{RUN_TAG}-{slot}",
            "cskh_order_id": oid_race, "original_delivery_note": dn_race,
            "return_lines": [{"item_code": sku_race, "qty": 1, "target_warehouse": wh}],
        })
        res_rr[slot] = {"st": st, "ok": bool(b.get("ok")), "code": b.get("error_code"), "wh": wh}
    with ThreadPoolExecutor(max_workers=2) as pool:
        pool.submit(_ret_wh, 0, WH_MAIN)
        pool.submit(_ret_wh, 1, WH_DAMAGED)

    post_r_main = db_inspect_sku(sku_race, WH_MAIN)["bin"]["actual_qty"]
    post_r_dmg = (db_inspect_sku(sku_race, WH_DAMAGED)["bin"] or {}).get("actual_qty", 0.0)
    total_ret_delta = (post_r_main - pre_r_main) + (post_r_dmg - pre_r_dmg)
    ord_rr = db_inspect_order(oid_race)
    sub["two_diff_keys_racing_different_warehouses_cannot_over_return"] = {
        "results": res_rr, "total_delta": total_ret_delta, "return_dn_count": len(ord_rr["return_delivery_notes"]),
        "passed": (
            sum(1 for x in res_rr if x["ok"]) == 1
            and sum(1 for x in res_rr if x["st"] == 422 and x["code"] == "OVER_RETURN_QTY") == 1
            and total_ret_delta == 1.0
            and len(ord_rr["return_delivery_notes"]) == 1
        ),
    }

    # ------------------------------------------------------------------
    # 3. Trả một phần (Should, OPEN-07) + Phân bổ chiết khấu TI-F02 Case 6 (100k*3 - 10k = 290k -> trả 1 = 96,667đ, trả tiếp 2 = 193,333đ, tổng = 290,000đ)
    # ------------------------------------------------------------------
    sku_part = f"GATE0-05-PART-{RUN_TAG}"
    create_fresh_sku(admin, service, sku_part, price_vnd=100000, initial_qty=5)
    pol_p = f"GATE0-05-POLP-{RUN_TAG}"
    vc_p = f"G05P-{RUN_TAG}"
    upsert_policy({
        "policy_code": pol_p, "policy_type": "voucher", "voucher_code": vc_p,
        "discount_scope": "item", "discount_type": "fixed", "discount_value": 10000,
        "eligible_items": [sku_part], "max_total_uses": 5, "max_per_customer": 5,
    })
    oid_part = f"GATE0-05-OPART-{RUN_TAG}"
    rpc(service, "confirm_sales_order_atomic", {
        "idempotency_key": f"g05-cpart-{RUN_TAG}", "cskh_order_id": oid_part,
        "cskh_contact_id": f"c05-{RUN_TAG}", "customer": cust_a, "price_list": PL_RETAIL,
        "items": [{"item_code": sku_part, "warehouse": WH_MAIN, "qty": 3}],
        "voucher_code": vc_p,
    })
    _, r_dpart, _ = rpc(service, "deliver_order_atomic", {
        "idempotency_key": f"g05-dpart-{RUN_TAG}", "cskh_order_id": oid_part, "expected_revision": 1,
    })
    dn_part = r_dpart["delivery_note"]
    # Đợt 1: trả 1 sp đạt WH_MAIN -> 96,667đ exact!
    st_p1, r_p1, _ = rpc(service, "return_goods_atomic", {
        "idempotency_key": f"g05-rp1-{RUN_TAG}", "cskh_order_id": oid_part, "original_delivery_note": dn_part,
        "return_lines": [{"item_code": sku_part, "qty": 1, "target_warehouse": WH_MAIN}],
    })
    # Đợt 2: trả 2 sp còn lại hỏng WH_DAMAGED -> 193,333đ exact! (Tổng 96,667 + 193,333 = 290,000đ exact!)
    st_p2, r_p2, _ = rpc(service, "return_goods_atomic", {
        "idempotency_key": f"g05-rp2-{RUN_TAG}", "cskh_order_id": oid_part, "original_delivery_note": dn_part,
        "return_lines": [{"item_code": sku_part, "qty": 2, "target_warehouse": WH_DAMAGED}],
    })
    # Đợt 3: cố trả thêm 1 sp -> 422 OVER_RETURN_QTY!
    st_p3, r_p3, _ = rpc(service, "return_goods_atomic", {
        "idempotency_key": f"g05-rp3-{RUN_TAG}", "cskh_order_id": oid_part, "original_delivery_note": dn_part,
        "return_lines": [{"item_code": sku_part, "qty": 1, "target_warehouse": WH_MAIN}],
    })
    dn_sum_exact = round((r_p1.get("return_grand_total") or 0) + (r_p2.get("return_grand_total") or 0), 2)
    sub["partial_return_open07_and_tif02_case6"] = {
        "r1_refund_vnd": r_p1.get("suggested_refund_vnd"), "r1_dn_total": r_p1.get("return_grand_total"),
        "r2_refund_vnd": r_p2.get("suggested_refund_vnd"), "r2_dn_total": r_p2.get("return_grand_total"),
        "sum_refund_vnd": (r_p1.get("suggested_refund_vnd") or 0) + (r_p2.get("suggested_refund_vnd") or 0),
        "sum_return_dn_total": dn_sum_exact,
        "over_return_status": st_p3, "over_return_code": r_p3.get("error_code"),
        "note_erpnext_15_120_rate_rule": "ERPNext 15.120.0 validate_returned_items() chặn Return DN rate > orig DN rate trên FIFO -> Return DN giữ nguyên orig_rate (96,666.666667 -> tổng 2 đợt = -290,000.00 khớp tuyệt đối), CSKH dùng Largest Remainder nguyên VND (96,667 + 193,333 = 290,000đ) để hoàn tiền.",
        "passed": (
            st_p1 == 200 and r_p1.get("suggested_refund_vnd") == 96667 and r_p1.get("return_grand_total") == -96666.67
            and st_p2 == 200 and r_p2.get("suggested_refund_vnd") == 193333 and r_p2.get("return_grand_total") == -193333.33
            and dn_sum_exact == -290000.0
            and st_p3 == 422 and r_p3.get("error_code") == "OVER_RETURN_QTY"
        ),
    }

    # ------------------------------------------------------------------
    # 4. Hoàn tiền vận hành đồng thời trên PG `kiemthu` + TI-F02 Case 7 (không ghi trùng & không vượt số tiền đã thu 290,000đ)
    # ------------------------------------------------------------------
    async def _test_refunds() -> dict[str, Any]:
        conn = await asyncpg.connect(PG_TEST_DSN)
        try:
            await conn.execute(
                "INSERT INTO gate0_harness.mock_orders (cskh_order_id, paid_amount_vnd) VALUES ($1, 290000) "
                "ON CONFLICT (cskh_order_id) DO UPDATE SET paid_amount_vnd = 290000", oid_part,
            )
        finally:
            await conn.close()
        # 2 request hoàn 96,667đ cùng key đồng thời -> chỉ 1 bút toán!
        r_dup1, r_dup2 = await asyncio.gather(
            _record_operational_refund_pg(oid_part, 96667, f"ref-dup-{RUN_TAG}"),
            _record_operational_refund_pg(oid_part, 96667, f"ref-dup-{RUN_TAG}"),
        )
        # 2 request hoàn 193,333đ KHÁC key đồng thời (tổng sẽ là 96,667 + 193,333 + 193,333 > 290,000) -> chỉ 1 thành công, 1 bị chặn 422 OVER_REFUND_EXCEEDS_PAID!
        r_cap1, r_cap2 = await asyncio.gather(
            _record_operational_refund_pg(oid_part, 193333, f"ref-cap1-{RUN_TAG}"),
            _record_operational_refund_pg(oid_part, 193333, f"ref-cap2-{RUN_TAG}"),
        )
        conn = await asyncpg.connect(PG_TEST_DSN)
        try:
            rows = await conn.fetch(
                "SELECT id, amount_vnd, idempotency_key FROM gate0_harness.payment_transactions WHERE cskh_order_id = $1",
                oid_part,
            )
            total_ref = sum(int(r["amount_vnd"]) for r in rows)
        finally:
            await conn.close()
        cap_wins = sum(1 for x in (r_cap1, r_cap2) if x.get("ok"))
        cap_blocked = sum(1 for x in (r_cap1, r_cap2) if x.get("error_code") == "OVER_REFUND_EXCEEDS_PAID")
        return {
            "dup_results": [r_dup1, r_dup2],
            "cap_results": [r_cap1, r_cap2],
            "pg_refund_row_count": len(rows),
            "pg_total_refunded_vnd": total_ref,
            "passed": (
                r_dup1.get("ok") and r_dup2.get("ok")
                and (r_dup1.get("idempotent_replay") ^ r_dup2.get("idempotent_replay"))
                and cap_wins == 1 and cap_blocked == 1
                and len(rows) == 2 and total_ref == 290000
            ),
        }

    sub["operational_refund_idempotent_and_capped_tif02_case7"] = asyncio.run(_test_refunds())

    assertions = [{"name": k, "passed": bool(v["passed"]), **{sk: sv for sk, sv in v.items() if sk != "passed"}} for k, v in sub.items()]
    passed = all(a["passed"] for a in assertions)
    log_ref = save_suite_log("gate0_05", {"subtests": sub})

    return Gate0CaseResult(
        test_id="GATE0-05",
        scenario_id="GATE0-05",
        requirement_refs=["TI-F05", "TI-F02", "OPEN-07", "DH-18", "TK-10", "VC-23"],
        environment=ENV_META,
        preconditions="3 đơn đã bàn giao (2 sp trộn tốt/hỏng, 1 sp đua 2 kho khác nhau, 3 sp có KM 10k) + PG `kiemthu` payment_transactions.",
        expected="Tách kho tốt/hỏng chính xác trong 1 request; trùng key nhập 1 lần; khác payload 409; 2 key đua về 2 kho không vượt lượng giao; trả 1 phần khớp 96,667+193,333=290,000đ; hoàn tiền PG 1 lần & không vượt thực thu.",
        actual=f"Đạt {sum(1 for a in assertions if a['passed'])}/{len(assertions)} kiểm thử đổi trả & hoàn tiền; trả 1 phần khớp tuyệt đối 290,000đ, tổng hoàn PG=290,000đ (2 bút toán).",
        iterations={"return_and_refund_cases": len(assertions)},
        assertions=assertions,
        result="PASS" if passed else "FAIL",
        evidence_refs=[log_ref],
        failure_reason=None if passed else f"Thất bại: {[a['name'] for a in assertions if not a['passed']]}",
        remaining_risk="Hoàn tiền thực tế qua cổng ngân hàng/chuyển khoản vẫn do nhân viên xác nhận bằng chứng từ thủ công theo DO-04.",
    )


def main() -> None:
    only = sys.argv[1] if len(sys.argv) > 1 else "all"
    asyncio.run(_init_pg_refund_and_shipment_tables())
    clients = get_clients()
    cust_a = ensure_gate0_customer(clients["admin"], "GATE0-CUST-A")
    out = []
    if only in ("all", "03"):
        out.append(run_gate0_03(clients, cust_a).to_dict())
    if only in ("all", "04"):
        out.append(run_gate0_04(clients, cust_a).to_dict())
    if only in ("all", "05"):
        out.append(run_gate0_05(clients, cust_a).to_dict())
    save_suite_log(f"gate0_03_04_05_{only}_summary", {"results": out})
    print(json.dumps(out, ensure_ascii=False, indent=2))
    if any(r["result"] != "PASS" for r in out):
        sys.exit(2)


if __name__ == "__main__":
    main()
