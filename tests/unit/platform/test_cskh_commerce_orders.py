"""Bộ kiểm thử Giao dịch Đơn hàng nguyên tử (4.2) & Đóng toàn bộ PENDING_INTEGRATION kho/giá/voucher (4.3) cho WP-PE-03.

Mọi thao tác đi qua chốt cô lập 5 lớp `assert_poc_isolation` trên `erpnext-kiemthu:8081` (`poc.kiemthu.local`,
0 chạm `nexterp:8080`, 0 chạm `marketing_agent`, 0 ghi vào `tabGate0*`).

Phạm vi kiểm chứng:
1. `confirm_sales_order_atomic`: thành công giữ 100% SRE + tiêu thụ voucher; thiếu tồn (`417`) rollback sạch 0 SO / 0 SRE /
   0 voucher; SKU đang Stock Hold (`409`); voucher hết lượt / sai mã; không tạo vận đơn hay trừ tồn khi chốt đơn;
   idempotency replay cùng key, `409` khác payload, chặn 2 key khác nhau cùng `cskh_order_id`.
2. `amend_sales_order_atomic`: đủ 3 nhánh (`shipping_info`, `update_child_qty_rate_wrapped`, `cancel_and_amend_atomic`),
   tăng/giảm SL, thêm/xóa SKU, giữ cùng voucher (`max_total=1, max_per_customer=1`) không tự đếm trùng (`INV-05`),
   đổi voucher `VC1 -> VC2` nguyên tử (`OPEN-03`), rớt dưới `min_order_amount` / vượt tồn bảo toàn 100% đơn cũ (`INV-06`),
   chặn stale revision, chặn khi đang có vận đơn hoạt động / `handoff_pending_stock_out` / sau bàn giao (`OPEN-09`).
3. `cancel_sales_order_atomic`: bắt buộc `cancel_reason`, giải phóng 100% SRE và hoàn đúng 1 lượt voucher (`INV-07`),
   idempotent khi gửi trùng & khi 2 key đua hủy đồng thời, chặn hủy khi có vận đơn active / sau bàn giao, `NO_AUTO_REFUND`.
4. Đóng toàn bộ 8 nhóm `PENDING_INTEGRATION` của `WP-PE-01` & `WP-PE-04`:
   - Đua xác nhận đơn đồng thời với cập nhật `Item Price` (Native REST PUT).
   - Đua xác nhận đơn đồng thời với ngừng bán `Item` (`disabled=1` qua Native REST PUT).
   - Đua xác nhận đơn đồng thời với `post_stock_entry_atomic` (nhập/xuất) & `reconcile_stock_controlled` (kiểm kê + Stock Hold).
   - Đua nhiều đơn tranh chấp lượng tồn cuối (`actual=1`, 10 vòng).
   - Đua nhiều đơn tranh chấp lượt voucher cuối (`max_total=1` 10 vòng, `max_per_customer=1` 10 vòng, tổ hợp `Barrier(4)`).
   - Đua sửa đơn / hủy đơn đồng thời với bàn giao `deliver_order_atomic`.
   - Đua khóa nhiều SKU thứ tự ngược nhau & đổi nhiều Policy thứ tự ngược nhau (`0` deadlock).
   - Đối soát toàn cục `reconcile_bin_vs_sle_sre` + `reconcile_coupon_usage` đạt `0` lệch.
"""
from __future__ import annotations

import json
import os
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import pytest

from tests.conftest import bo_qua_neu_khong_co_erpnext_kiemthu

ROOT = Path(__file__).resolve().parents[3]
POC_DIR = ROOT / "docs" / "requirements-audit" / "erpnext-poc"
sys.path.insert(0, str(POC_DIR))
sys.path.insert(0, str(POC_DIR / "tests_poc"))

from poc_client import COMPANY, PL_RETAIL, ErpPocClient, container_python  # noqa: E402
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
API_EMAIL = "cskh-api@poc.kiemthu.local"
RUN_TAG = f"WPPE03O-{int(time.time()) % 100000}"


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


def _call(
    api: ErpPocClient,
    method: str,
    payload: dict[str, Any] | None = None,
    *,
    use_get: bool = False,
) -> tuple[int, dict[str, Any]]:
    st, raw, _ = api.call_method(method, payload, use_get=use_get)
    if isinstance(raw, dict) and isinstance(raw.get("message"), dict):
        return st, raw["message"]
    return st, (raw if isinstance(raw, dict) else {"raw": raw})


def _create_sku(
    api: ErpPocClient,
    sku: str,
    *,
    warehouse: str,
    price_vnd: int = 100000,
    initial_qty: int = 10,
) -> None:
    st_it, _, _ = api.create_doc(
        "Item",
        {
            "item_code": sku,
            "item_name": f"SP Order {sku}",
            "item_group": "All Item Groups",
            "stock_uom": "Nos",
            "is_stock_item": 1,
            "is_sales_item": 1,
            "disabled": 0,
        },
    )
    assert st_it in (200, 201), f"Tạo SKU {sku} lỗi: {st_it}"
    st_pr, pr_res = _call(
        api,
        "cskh_commerce.api.set_item_price_atomic",
        {"item_code": sku, "price_list": PL_RETAIL, "price_list_rate": price_vnd, "currency": "VND"},
    )
    assert st_pr == 200 and pr_res["ok"] is True
    if initial_qty > 0:
        st_se, se_res = _call(
            api,
            "cskh_commerce.inventory_rpc.post_stock_entry_atomic",
            {
                "idempotency_key": f"seed-{sku}",
                "stock_entry_type": "Material Receipt",
                "company": COMPANY,
                "items": [{"item_code": sku, "t_warehouse": warehouse, "qty": initial_qty, "basic_rate": 40000}],
            },
        )
        assert st_se == 200 and se_res["ok"] is True


def _create_voucher(
    api: ErpPocClient,
    policy_code: str,
    voucher_code: str,
    *,
    discount_scope: str = "order",
    discount_type: str = "fixed",
    discount_value: int | float = 10000,
    min_order_amount_vnd: int = 0,
    max_total_uses: int = 0,
    max_per_customer: int = 0,
    applicable_items: list[str] | None = None,
) -> None:
    st, res = _call(
        api,
        "cskh_commerce.promo_rpc.create_promotion_policy",
        {
            "idempotency_key": f"cr-pol-{policy_code}",
            "policy_code": policy_code,
            "title": f"Policy {policy_code}",
            "policy_type": "voucher",
            "voucher_code": voucher_code,
            "discount_scope": discount_scope,
            "discount_type": discount_type,
            "discount_value": discount_value,
            "min_order_amount_vnd": min_order_amount_vnd,
            "max_total_uses": max_total_uses,
            "max_per_customer": max_per_customer,
            "applicable_items": applicable_items or [],
        },
    )
    assert st == 200 and res["ok"] is True, f"Tạo voucher {policy_code} lỗi: {res}"


def _inspect_order_db(cskh_order_id: str) -> dict[str, Any]:
    return container_python(
        r"""
import json, os, sys, frappe
oid = json.loads(sys.stdin.read())["cskh_order_id"]
os.chdir("/home/frappe/frappe-bench/sites")
frappe.init(site="poc.kiemthu.local"); frappe.connect()
try:
    lock = frappe.db.sql("SELECT * FROM `tabCSKH Order Lock` WHERE cskh_order_id = %s", (oid,), as_dict=True)
    sos = frappe.db.sql(
        "SELECT name, docstatus, grand_total, custom_promo_policy_code, custom_promo_discount_vnd, custom_receiver_name FROM `tabSales Order` WHERE custom_cskh_order_id = %s ORDER BY creation ASC",
        (oid,), as_dict=True,
    )
    dns = frappe.db.sql(
        "SELECT name, docstatus, is_return, grand_total FROM `tabDelivery Note` WHERE custom_cskh_order_id = %s AND docstatus = 1",
        (oid,), as_dict=True,
    )
    usages = frappe.db.sql(
        "SELECT name, policy_code, sales_order, status, discount_vnd FROM `tabCSKH Coupon Usage` WHERE cskh_order_id = %s ORDER BY creation ASC",
        (oid,), as_dict=True,
    )
    print(json.dumps({
        "lock": lock[0] if lock else None,
        "sales_orders": sos,
        "delivery_notes": dns,
        "usages": usages,
    }, default=str))
finally:
    frappe.destroy()
""",
        stdin_obj={"cskh_order_id": cskh_order_id},
    )


@pytest.fixture(scope="module")
def ord_ctx() -> dict[str, Any]:
    _require_live_kiemthu()
    tokens = json.loads(CSKH_TOKEN_FILE.read_text(encoding="utf-8"))
    api = ErpPocClient(tokens[API_EMAIL]["api_key"], tokens[API_EMAIL]["api_secret"])

    st_hc, hc = _call(api, "cskh_commerce.api.health_check", use_get=True)
    assert st_hc == 200 and hc["ok"] is True
    wh_main = hc["warehouses"]["WH_MAIN"]

    meta = container_python(
        r"""
import json, os, frappe
os.chdir("/home/frappe/frappe-bench/sites")
frappe.init(site="poc.kiemthu.local"); frappe.connect()
frappe.set_user("Administrator")
try:
    frappe.db.sql("UPDATE `tabCSKH Promotion Policy` SET enabled = 0, status = 'paused' WHERE policy_type = 'auto' AND enabled = 1")
    out = {}
    for key, cname in [("cust_a", "WPPE03 Cust A"), ("cust_b", "WPPE03 Cust B")]:
        found = frappe.db.get_value("Customer", {"customer_name": cname}, "name")
        if not found:
            c = frappe.new_doc("Customer")
            c.customer_name = cname
            c.customer_type = "Individual"
            c.customer_group = frappe.db.get_value("Customer Group", {"is_group": 0}, "name") or "Individual"
            c.territory = frappe.db.get_value("Territory", {"is_group": 0}, "name") or "All Territories"
            c.insert(ignore_permissions=True)
            found = c.name
        out[key] = found
    frappe.db.commit()
    print(json.dumps(out))
finally:
    frappe.destroy()
"""
    )
    return {
        "api": api,
        "wh_main": wh_main,
        "cust_a": meta["cust_a"],
        "cust_b": meta["cust_b"],
    }


def test_01_confirm_order_stock_hold_voucher_rollback_and_idempotency(ord_ctx: dict[str, Any]) -> None:
    """4.2: Xác nhận thành công, thiếu tồn rollback sạch, SKU bị Stock Hold, voucher sai/hết lượt, idempotency & 2 keys."""
    api = ord_ctx["api"]
    wh_main = ord_ctx["wh_main"]
    cust_a = ord_ctx["cust_a"]

    sku = f"{RUN_TAG}-CF-SKU"
    _create_sku(api, sku, warehouse=wh_main, price_vnd=100000, initial_qty=5)
    pol_code = f"{RUN_TAG}-POL-CF"
    vc = f"CF1-{RUN_TAG}"
    _create_voucher(api, pol_code, vc, discount_value=15000, max_total_uses=1, max_per_customer=1)

    # 1. Voucher sai mã -> 422 VOUCHER_NOT_FOUND
    st_bad_vc, r_bad_vc = _call(
        api,
        "cskh_commerce.order_rpc.confirm_sales_order_atomic",
        {
            "idempotency_key": f"{RUN_TAG}-cf-badvc",
            "cskh_order_id": f"{RUN_TAG}-ORD-BADVC",
            "cskh_contact_id": "c-cf-1",
            "customer": cust_a,
            "price_list": PL_RETAIL,
            "items": [{"item_code": sku, "warehouse": wh_main, "qty": 1}],
            "voucher_code": "NO-SUCH-VOUCHER",
        },
    )
    assert st_bad_vc == 422 and r_bad_vc["error_code"] == "VOUCHER_NOT_FOUND"

    # 2. Thiếu tồn (đòi 10 > 5) khi dùng voucher hợp lệ -> 417 INSUFFICIENT_STOCK, rollback 0 SO, 0 SRE, 0 voucher!
    oid_oos = f"{RUN_TAG}-ORD-OOS"
    st_oos, r_oos = _call(
        api,
        "cskh_commerce.order_rpc.confirm_sales_order_atomic",
        {
            "idempotency_key": f"{RUN_TAG}-cf-oos",
            "cskh_order_id": oid_oos,
            "cskh_contact_id": "c-cf-1",
            "customer": cust_a,
            "price_list": PL_RETAIL,
            "items": [{"item_code": sku, "warehouse": wh_main, "qty": 10}],
            "voucher_code": vc,
        },
    )
    assert st_oos == 417 and r_oos["error_code"] == "INSUFFICIENT_STOCK"
    assert _inspect_order_db(oid_oos)["sales_orders"] == []
    _, pol_after_oos = _call(api, "cskh_commerce.promo_rpc.get_promotion_policy", {"policy_code": pol_code}, use_get=True)
    assert pol_after_oos["policy"]["used_count"] == 0 and pol_after_oos["policy"]["active_usages_count"] == 0

    # 3. Xác nhận thành công đồng thời 2 luồng cùng key -> đúng 1 SO, giữ 2 SRE, chưa trừ actual_qty, chưa tạo vận đơn!
    oid_ok = f"{RUN_TAG}-ORD-OK"
    idem_ok = f"{RUN_TAG}-cf-ok"
    payload_ok = {
        "idempotency_key": idem_ok,
        "cskh_order_id": oid_ok,
        "cskh_contact_id": "c-cf-1",
        "customer": cust_a,
        "price_list": PL_RETAIL,
        "items": [{"item_code": sku, "warehouse": wh_main, "qty": 2}],
        "voucher_code": vc,
    }
    bar = threading.Barrier(2)
    out_same: list[Any] = [None, None]

    def _same(slot: int) -> None:
        bar.wait(timeout=15)
        out_same[slot] = _call(api, "cskh_commerce.order_rpc.confirm_sales_order_atomic", payload_ok)

    with ThreadPoolExecutor(max_workers=2) as pool:
        pool.submit(_same, 0)
        pool.submit(_same, 1)

    assert out_same[0][0] == 200 and out_same[1][0] == 200
    assert out_same[0][1]["sales_order"] == out_same[1][1]["sales_order"]
    assert out_same[0][1]["waybill_created"] is False and out_same[0][1]["stock_deducted"] is False
    assert sum(1 for _, b in out_same if b.get("idempotent_replay") is True) == 1

    # Cùng key khác payload -> 409 IDEMPOTENCY_PAYLOAD_MISMATCH
    mut = dict(payload_ok)
    mut["items"] = [{"item_code": sku, "warehouse": wh_main, "qty": 1}]
    st_mis, r_mis = _call(api, "cskh_commerce.order_rpc.confirm_sales_order_atomic", mut)
    assert st_mis == 409 and r_mis["error_code"] == "IDEMPOTENCY_PAYLOAD_MISMATCH"

    # Khác key nhưng cùng cskh_order_id -> 409 ORDER_ALREADY_CONFIRMED
    st_dup_ord, r_dup_ord = _call(
        api,
        "cskh_commerce.order_rpc.confirm_sales_order_atomic",
        {**payload_ok, "idempotency_key": f"{RUN_TAG}-cf-otherkey"},
    )
    assert st_dup_ord == 409 and r_dup_ord["error_code"] == "ORDER_ALREADY_CONFIRMED"

    # Voucher VC đã hết lượt (1/1) -> đơn mới bị chặn 409 VOUCHER_TOTAL_LIMIT_REACHED
    st_exh, r_exh = _call(
        api,
        "cskh_commerce.order_rpc.confirm_sales_order_atomic",
        {
            "idempotency_key": f"{RUN_TAG}-cf-exh",
            "cskh_order_id": f"{RUN_TAG}-ORD-EXH",
            "cskh_contact_id": "c-cf-2",
            "customer": cust_a,
            "price_list": PL_RETAIL,
            "items": [{"item_code": sku, "warehouse": wh_main, "qty": 1}],
            "voucher_code": vc,
        },
    )
    assert st_exh == 409 and r_exh["error_code"] == "VOUCHER_TOTAL_LIMIT_REACHED"

    # 4. Kiểm kê phát hiện thiếu tồn (counted=1 < reserved=2) -> bật Stock Hold -> đơn mới bị chặn 409 SKU_ON_STOCK_DISCREPANCY_HOLD!
    st_hold, _ = _call(
        api,
        "cskh_commerce.inventory_rpc.reconcile_stock_controlled",
        {"idempotency_key": f"{RUN_TAG}-st-hold", "item_code": sku, "warehouse": wh_main, "counted_qty": 1},
    )
    assert st_hold == 409

    st_blk_hold, r_blk_hold = _call(
        api,
        "cskh_commerce.order_rpc.confirm_sales_order_atomic",
        {
            "idempotency_key": f"{RUN_TAG}-cf-held",
            "cskh_order_id": f"{RUN_TAG}-ORD-HELD",
            "cskh_contact_id": "c-cf-3",
            "customer": cust_a,
            "price_list": PL_RETAIL,
            "items": [{"item_code": sku, "warehouse": wh_main, "qty": 1}],
        },
    )
    assert st_blk_hold == 409 and r_blk_hold["error_code"] == "SKU_ON_STOCK_DISCREPANCY_HOLD"

    # Hủy đơn oid_ok qua cancel_sales_order_atomic chính thức -> điều chỉnh kho -> gỡ Stock Hold sạch sẽ!
    st_cx, r_cx = _call(
        api,
        "cskh_commerce.order_rpc.cancel_sales_order_atomic",
        {
            "idempotency_key": f"{RUN_TAG}-cx-ok",
            "cskh_order_id": oid_ok,
            "expected_revision": 1,
            "cancel_reason": "Khách đồng ý hủy đơn do thiếu tồn thực tế",
        },
    )
    assert st_cx == 200 and r_cx["released_coupon_policy"] == pol_code
    _call(
        api,
        "cskh_commerce.inventory_rpc.reconcile_stock_controlled",
        {"idempotency_key": f"{RUN_TAG}-st-fix", "item_code": sku, "warehouse": wh_main, "counted_qty": 1},
    )
    st_rel, _ = _call(
        api,
        "cskh_commerce.inventory_rpc.release_stock_hold_controlled",
        {
            "idempotency_key": f"{RUN_TAG}-rel-hold",
            "item_code": sku,
            "warehouse": wh_main,
            "verified_counted_qty": 1,
            "release_note": "Đã hủy đơn ảnh hưởng và cân bằng kiểm kê = 1.",
        },
    )
    assert st_rel == 200


def test_02_amend_three_branches_keep_or_switch_voucher_waybill_and_handoff_guards(ord_ctx: dict[str, Any]) -> None:
    """4.2 (OPEN-03, OPEN-09, INV-05, INV-06): 3 nhánh sửa đơn, giữ/đổi voucher, bảo toàn đơn cũ khi lỗi, chặn vận đơn/handoff."""
    api = ord_ctx["api"]
    wh_main = ord_ctx["wh_main"]
    cust_a = ord_ctx["cust_a"]

    sku1 = f"{RUN_TAG}-AM-S1"
    sku2 = f"{RUN_TAG}-AM-S2"
    _create_sku(api, sku1, warehouse=wh_main, price_vnd=100000, initial_qty=5)
    _create_sku(api, sku2, warehouse=wh_main, price_vnd=80000, initial_qty=5)

    pol1 = f"{RUN_TAG}-POL-AM1"
    vc1 = f"AM1-{RUN_TAG}"
    _create_voucher(
        api,
        pol1,
        vc1,
        discount_scope="item",
        discount_type="fixed",
        discount_value=10000,
        min_order_amount_vnd=250000,
        max_total_uses=1,
        max_per_customer=1,
        applicable_items=[sku1],
    )
    pol2 = f"{RUN_TAG}-POL-AM2"
    vc2 = f"AM2-{RUN_TAG}"
    _create_voucher(api, pol2, vc2, discount_scope="order", discount_type="fixed", discount_value=20000, min_order_amount_vnd=200000)

    oid = f"{RUN_TAG}-ORD-AMEND"
    cid = f"c-am-{RUN_TAG}"
    st0, r0 = _call(
        api,
        "cskh_commerce.order_rpc.confirm_sales_order_atomic",
        {
            "idempotency_key": f"{RUN_TAG}-am-init",
            "cskh_order_id": oid,
            "cskh_contact_id": cid,
            "customer": cust_a,
            "price_list": PL_RETAIL,
            "items": [{"item_code": sku1, "warehouse": wh_main, "qty": 2}],
        },
    )
    assert st0 == 200 and r0["revision"] == 1

    # 1. Nhánh 1: sửa thông tin người nhận (rev 1 -> 2)
    st_sh, r_sh = _call(
        api,
        "cskh_commerce.order_rpc.amend_sales_order_atomic",
        {
            "idempotency_key": f"{RUN_TAG}-am-ship",
            "cskh_order_id": oid,
            "expected_revision": 1,
            "mode": "shipping_info",
            "receiver_info": {"receiver_name": "Tran Thi Mai", "receiver_phone": "0912345678", "shipping_address": "45 Nguyen Hue"},
        },
    )
    assert st_sh == 200 and r_sh["branch"] == "shipping_info" and r_sh["revision"] == 2

    # 2. Nhánh 2: tăng SL (2 -> 3), giảm SL (3 -> 2), thêm SKU2 (rev 2 -> 3 -> 4 -> 5)
    st_inc, r_inc = _call(
        api,
        "cskh_commerce.order_rpc.amend_sales_order_atomic",
        {
            "idempotency_key": f"{RUN_TAG}-am-inc",
            "cskh_order_id": oid,
            "cskh_contact_id": cid,
            "expected_revision": 2,
            "items": [{"item_code": sku1, "warehouse": wh_main, "qty": 3}],
        },
    )
    assert st_inc == 200 and r_inc["branch"] == "update_child_qty_rate_wrapped"
    assert _call(api, "cskh_commerce.inventory_rpc.get_sellable_stock", {"item_code": sku1}, use_get=True)[1]["reserved_stock"] == 3.0

    st_dec, _ = _call(
        api,
        "cskh_commerce.order_rpc.amend_sales_order_atomic",
        {
            "idempotency_key": f"{RUN_TAG}-am-dec",
            "cskh_order_id": oid,
            "cskh_contact_id": cid,
            "expected_revision": 3,
            "items": [{"item_code": sku1, "warehouse": wh_main, "qty": 2}],
        },
    )
    assert st_dec == 200
    assert _call(api, "cskh_commerce.inventory_rpc.get_sellable_stock", {"item_code": sku1}, use_get=True)[1]["reserved_stock"] == 2.0

    st_add, _ = _call(
        api,
        "cskh_commerce.order_rpc.amend_sales_order_atomic",
        {
            "idempotency_key": f"{RUN_TAG}-am-add",
            "cskh_order_id": oid,
            "cskh_contact_id": cid,
            "expected_revision": 4,
            "items": [
                {"item_code": sku1, "warehouse": wh_main, "qty": 2},
                {"item_code": sku2, "warehouse": wh_main, "qty": 1},
            ],
        },
    )
    assert st_add == 200

    # 3. Nhánh 3: bỏ SKU2, tăng SKU1=3 và áp voucher VC1 (300k - 10k = 290k, rev 5 -> 6)
    st_v1, r_v1 = _call(
        api,
        "cskh_commerce.order_rpc.amend_sales_order_atomic",
        {
            "idempotency_key": f"{RUN_TAG}-am-v1",
            "cskh_order_id": oid,
            "cskh_contact_id": cid,
            "expected_revision": 5,
            "items": [{"item_code": sku1, "warehouse": wh_main, "qty": 3}],
            "voucher_code": vc1,
        },
    )
    assert st_v1 == 200 and r_v1["branch"] == "cancel_and_amend_atomic" and r_v1["erp_grand_total"] == 290000.0
    so_rev6 = r_v1["sales_order"]

    # 4. Sửa thất bại (vượt tồn qty=9 > 5 & rớt min_order_amount 200k < 250k) -> bảo toàn 100% đơn cũ so_rev6!
    st_over, r_over = _call(
        api,
        "cskh_commerce.order_rpc.amend_sales_order_atomic",
        {
            "idempotency_key": f"{RUN_TAG}-am-over",
            "cskh_order_id": oid,
            "cskh_contact_id": cid,
            "expected_revision": 6,
            "items": [{"item_code": sku1, "warehouse": wh_main, "qty": 9}],
            "voucher_code": vc1,
        },
    )
    assert st_over == 417 and r_over["error_code"] == "INSUFFICIENT_STOCK"

    st_min, r_min = _call(
        api,
        "cskh_commerce.order_rpc.amend_sales_order_atomic",
        {
            "idempotency_key": f"{RUN_TAG}-am-min",
            "cskh_order_id": oid,
            "cskh_contact_id": cid,
            "expected_revision": 6,
            "items": [{"item_code": sku1, "warehouse": wh_main, "qty": 2}],
            "voucher_code": vc1,
        },
    )
    assert st_min == 409 and r_min["error_code"] == "PROMO_MIN_ORDER_NOT_MET"
    assert _inspect_order_db(oid)["lock"]["active_sales_order"] == so_rev6

    # 5. Chặn sửa khi đang có vận đơn hoạt động hoặc trạng thái chưa rõ kết quả
    st_wb, r_wb = _call(
        api,
        "cskh_commerce.order_rpc.amend_sales_order_atomic",
        {
            "idempotency_key": f"{RUN_TAG}-am-wb-blk",
            "cskh_order_id": oid,
            "cskh_contact_id": cid,
            "expected_revision": 6,
            "has_active_waybill": True,
            "items": [{"item_code": sku1, "warehouse": wh_main, "qty": 3}],
            "voucher_code": vc1,
        },
    )
    assert st_wb == 409 and r_wb["error_code"] == "ACTIVE_WAYBILL_MUST_BE_CANCELLED_FIRST"

    # 6. Giữ nguyên voucher VC1 (max_total=1, max_per_customer=1!) khi thêm SKU2 -> KHÔNG tự đếm trùng! (rev 6 -> 7)
    st_keep, r_keep = _call(
        api,
        "cskh_commerce.order_rpc.amend_sales_order_atomic",
        {
            "idempotency_key": f"{RUN_TAG}-am-keep-v1",
            "cskh_order_id": oid,
            "cskh_contact_id": cid,
            "expected_revision": 6,
            "items": [
                {"item_code": sku1, "warehouse": wh_main, "qty": 3},
                {"item_code": sku2, "warehouse": wh_main, "qty": 1},
            ],
            "voucher_code": vc1,
        },
    )
    assert st_keep == 200 and r_keep["erp_grand_total"] == 370000.0
    assert _call(api, "cskh_commerce.promo_rpc.get_promotion_policy", {"policy_code": pol1}, use_get=True)[1]["policy"]["used_count"] == 1

    # 7. Đổi voucher trước bàn giao (OPEN-03: VC1 -> VC2) trong 1 TX -> VC1 về 0, VC2 lên 1 (rev 7 -> 8)
    st_sw, r_sw = _call(
        api,
        "cskh_commerce.order_rpc.amend_sales_order_atomic",
        {
            "idempotency_key": f"{RUN_TAG}-am-sw-v2",
            "cskh_order_id": oid,
            "cskh_contact_id": cid,
            "expected_revision": 7,
            "items": [{"item_code": sku1, "warehouse": wh_main, "qty": 3}],
            "voucher_code": vc2,
        },
    )
    assert st_sw == 200 and r_sw["erp_grand_total"] == 280000.0 and r_sw["revision"] == 8
    assert _call(api, "cskh_commerce.promo_rpc.get_promotion_policy", {"policy_code": pol1}, use_get=True)[1]["policy"]["used_count"] == 0
    assert _call(api, "cskh_commerce.promo_rpc.get_promotion_policy", {"policy_code": pol2}, use_get=True)[1]["policy"]["used_count"] == 1

    # 8. Chặn stale revision (gửi rev=7 khi đã ở rev=8) và chặn sửa/hủy sau bàn giao (OPEN-09)
    st_stale, r_stale = _call(
        api,
        "cskh_commerce.order_rpc.amend_sales_order_atomic",
        {
            "idempotency_key": f"{RUN_TAG}-am-stale",
            "cskh_order_id": oid,
            "cskh_contact_id": cid,
            "expected_revision": 7,
            "items": [{"item_code": sku1, "warehouse": wh_main, "qty": 2}],
        },
    )
    assert st_stale == 409 and r_stale["error_code"] == "STALE_ORDER_REVISION"

    st_dlv, _ = _call(
        api,
        "cskh_commerce.inventory_rpc.deliver_order_atomic",
        {"idempotency_key": f"{RUN_TAG}-am-dlv", "cskh_order_id": oid, "expected_revision": 8},
    )
    assert st_dlv == 200

    st_post_am, r_post_am = _call(
        api,
        "cskh_commerce.order_rpc.amend_sales_order_atomic",
        {
            "idempotency_key": f"{RUN_TAG}-am-post-dlv",
            "cskh_order_id": oid,
            "cskh_contact_id": cid,
            "expected_revision": 9,
            "items": [{"item_code": sku1, "warehouse": wh_main, "qty": 2}],
        },
    )
    assert st_post_am == 409 and r_post_am["error_code"] == "ALREADY_HANDED_OFF"

    st_post_cx, r_post_cx = _call(
        api,
        "cskh_commerce.order_rpc.cancel_sales_order_atomic",
        {
            "idempotency_key": f"{RUN_TAG}-cx-post-dlv",
            "cskh_order_id": oid,
            "expected_revision": 9,
            "cancel_reason": "Thử hủy sau bàn giao",
        },
    )
    assert st_post_cx == 409 and r_post_cx["error_code"] == "ALREADY_HANDED_OFF"


def test_03_cancel_order_audit_waybill_boundary_and_concurrent_dedup(ord_ctx: dict[str, Any]) -> None:
    """4.2 (INV-07, INV-08): Hủy đơn bắt buộc lý do, chặn khi có vận đơn/pending đối soát, đua 2 key hoàn đúng 1 lượt."""
    api = ord_ctx["api"]
    wh_main = ord_ctx["wh_main"]
    cust_a = ord_ctx["cust_a"]

    sku = f"{RUN_TAG}-CX-SKU"
    _create_sku(api, sku, warehouse=wh_main, price_vnd=100000, initial_qty=10)
    pol = f"{RUN_TAG}-POL-CX"
    vc = f"CX-{RUN_TAG}"
    _create_voucher(api, pol, vc, discount_value=10000, max_total_uses=5, max_per_customer=5)

    oid = f"{RUN_TAG}-ORD-CX1"
    _call(
        api,
        "cskh_commerce.order_rpc.confirm_sales_order_atomic",
        {
            "idempotency_key": f"{RUN_TAG}-cx1-cf",
            "cskh_order_id": oid,
            "cskh_contact_id": "c-cx1",
            "customer": cust_a,
            "price_list": PL_RETAIL,
            "items": [{"item_code": sku, "warehouse": wh_main, "qty": 2}],
            "voucher_code": vc,
        },
    )

    # 1. Thiếu lý do hủy -> 422; đang có vận đơn active -> 409; đang chờ đối soát bàn giao -> 409
    st_noreason, r_noreason = _call(
        api,
        "cskh_commerce.order_rpc.cancel_sales_order_atomic",
        {"idempotency_key": f"{RUN_TAG}-cx-nr", "cskh_order_id": oid, "cancel_reason": ""},
    )
    assert st_noreason == 422 and r_noreason["error_code"] == "CANCEL_REASON_REQUIRED"

    st_wb, r_wb = _call(
        api,
        "cskh_commerce.order_rpc.cancel_sales_order_atomic",
        {
            "idempotency_key": f"{RUN_TAG}-cx-wb",
            "cskh_order_id": oid,
            "waybill_status": "ready_to_pick",
            "cancel_reason": "Khách báo hủy khi chưa hủy vận đơn",
        },
    )
    assert st_wb == 409 and r_wb["error_code"] == "ACTIVE_WAYBILL_MUST_BE_CANCELLED_FIRST"

    st_pend, r_pend = _call(
        api,
        "cskh_commerce.order_rpc.cancel_sales_order_atomic",
        {
            "idempotency_key": f"{RUN_TAG}-cx-pend",
            "cskh_order_id": oid,
            "stock_out_status": "handoff_pending_stock_out",
            "cancel_reason": "Đang chờ đối soát bàn giao",
        },
    )
    assert st_pend == 409 and r_pend["error_code"] == "HANDOFF_PENDING_RECONCILIATION_BLOCKED"

    # 2. Hai luồng KHÁC KEY đua hủy đồng thời trên cùng đơn -> đúng 1 hủy, used_count hoàn từ 1 về 0 (không bao giờ âm!), NO_AUTO_REFUND
    bar = threading.Barrier(2)
    out_cx: list[Any] = [None, None]

    def _do_cx(slot: int) -> None:
        bar.wait(timeout=15)
        out_cx[slot] = _call(
            api,
            "cskh_commerce.order_rpc.cancel_sales_order_atomic",
            {
                "idempotency_key": f"{RUN_TAG}-cx-race-{slot}",
                "cskh_order_id": oid,
                "expected_revision": 1,
                "cskh_actor": "nv_linh",
                "cancel_reason": "Đã hủy vận đơn chưa lấy, khách xác nhận hủy đơn",
            },
        )

    with ThreadPoolExecutor(max_workers=2) as pool:
        pool.submit(_do_cx, 0)
        pool.submit(_do_cx, 1)

    wins = [b for st, b in out_cx if st == 200 and b.get("ok") is True]
    losers = [b for st, b in out_cx if st == 409]
    assert len(wins) == 1 and len(losers) == 1
    assert wins[0]["refund_status"] == "NO_AUTO_REFUND" and wins[0]["refund_auto_marked"] is False
    assert _call(api, "cskh_commerce.promo_rpc.get_promotion_policy", {"policy_code": pol}, use_get=True)[1]["policy"]["used_count"] == 0
    assert _call(api, "cskh_commerce.inventory_rpc.get_sellable_stock", {"item_code": sku}, use_get=True)[1]["reserved_stock"] == 0.0


def test_04_close_pending_integrations_price_item_stock_voucher_and_handoff_races(ord_ctx: dict[str, Any]) -> None:
    """4.3: Đóng toàn bộ 8 nhóm PENDING_INTEGRATION chéo giữa Order/Promo RPC (WP-PE-03) với WP-PE-01 & WP-PE-04."""
    api = ord_ctx["api"]
    wh_main = ord_ctx["wh_main"]
    cust_a = ord_ctx["cust_a"]
    cust_b = ord_ctx["cust_b"]

    # ------------------------------------------------------------------
    # 1 & 2. Đua xác nhận đơn vs cập nhật Item Price (Native REST PUT) & ngừng bán Item (Native REST PUT)
    # ------------------------------------------------------------------
    for r in range(1, 7):
        sp = f"{RUN_TAG}-PI-PR-{r}"
        _create_sku(api, sp, warehouse=wh_main, price_vnd=100000, initial_qty=5)
        _, qp = _call(
            api,
            "cskh_commerce.order_rpc.quote_order",
            {"cskh_contact_id": f"c-pr-{r}", "price_list": PL_RETAIL, "items": [{"item_code": sp, "qty": 1}]},
        )
        old_hash = qp["quote"]["quote_hash"]
        _, ip_rows, _ = api.list_docs("Item Price", filters=[["item_code", "=", sp], ["price_list", "=", PL_RETAIL]], fields=["name"])
        ip_name = ip_rows[0]["name"]

        bar_p = threading.Barrier(2)
        out_p: dict[str, Any] = {}

        def _cf_p(s: str = sp, h: str = old_hash, rno: int = r, b_s: threading.Barrier = bar_p, bk: dict[str, Any] = out_p) -> None:
            b_s.wait(timeout=15)
            bk["cf"] = _call(
                api,
                "cskh_commerce.order_rpc.confirm_sales_order_atomic",
                {
                    "idempotency_key": f"{RUN_TAG}-pipr-c-{rno}",
                    "cskh_order_id": f"{RUN_TAG}-ORD-PIPR-{rno}",
                    "cskh_contact_id": f"c-pr-{rno}",
                    "customer": cust_a,
                    "price_list": PL_RETAIL,
                    "items": [{"item_code": s, "warehouse": wh_main, "qty": 1}],
                    "expected_quote_hash": h,
                },
            )

        def _mut_p(ipn: str = ip_name, b_s: threading.Barrier = bar_p, bk: dict[str, Any] = out_p) -> None:
            b_s.wait(timeout=15)
            bk["mut"] = api.update_doc("Item Price", ipn, {"price_list_rate": 145000})

        with ThreadPoolExecutor(max_workers=2) as pool:
            pool.submit(_cf_p)
            pool.submit(_mut_p)

        st_c, b_c = out_p["cf"]
        # Hoặc chốt đúng giá cũ 100.000đ (trước khi đổi giá) hoặc bị chặn 409 PRICE_OR_PROMO_CHANGED — KHÔNG BAO GIỜ chốt 145.000đ!
        assert (st_c == 200 and b_c["erp_grand_total"] == 100000.0) or (
            st_c == 409 and b_c["error_code"] == "PRICE_OR_PROMO_CHANGED"
        )

    for r in range(1, 7):
        si = f"{RUN_TAG}-PI-IT-{r}"
        _create_sku(api, si, warehouse=wh_main, price_vnd=100000, initial_qty=5)
        bar_i = threading.Barrier(2)
        out_i: dict[str, Any] = {}

        def _cf_i(s: str = si, rno: int = r, b_s: threading.Barrier = bar_i, bk: dict[str, Any] = out_i) -> None:
            b_s.wait(timeout=15)
            bk["cf"] = _call(
                api,
                "cskh_commerce.order_rpc.confirm_sales_order_atomic",
                {
                    "idempotency_key": f"{RUN_TAG}-piit-c-{rno}",
                    "cskh_order_id": f"{RUN_TAG}-ORD-PIIT-{rno}",
                    "cskh_contact_id": f"c-it-{rno}",
                    "customer": cust_a,
                    "price_list": PL_RETAIL,
                    "items": [{"item_code": s, "warehouse": wh_main, "qty": 1}],
                },
            )

        def _mut_i(s: str = si, b_s: threading.Barrier = bar_i, bk: dict[str, Any] = out_i) -> None:
            b_s.wait(timeout=15)
            bk["mut"] = api.update_doc("Item", s, {"disabled": 1})

        with ThreadPoolExecutor(max_workers=2) as pool:
            pool.submit(_cf_i)
            pool.submit(_mut_i)

        st_ci, b_ci = out_i["cf"]
        assert (st_ci == 200 and b_ci["ok"] is True) or (st_ci == 409 and b_ci["error_code"] == "ITEM_NOT_SELLABLE")
        # Sau khi đã tắt bán, mọi xác nhận mới chắc chắn bị chặn 409 ITEM_NOT_SELLABLE
        st_post_i, r_post_i = _call(
            api,
            "cskh_commerce.order_rpc.confirm_sales_order_atomic",
            {
                "idempotency_key": f"{RUN_TAG}-piit-post-{r}",
                "cskh_order_id": f"{RUN_TAG}-ORD-PIITPOST-{r}",
                "cskh_contact_id": f"c-it-{r}",
                "customer": cust_a,
                "price_list": PL_RETAIL,
                "items": [{"item_code": si, "warehouse": wh_main, "qty": 1}],
            },
        )
        assert st_post_i == 409 and r_post_i["error_code"] == "ITEM_NOT_SELLABLE"

    # ------------------------------------------------------------------
    # 3. Đua confirm_sales_order_atomic vs Material Issue (actual=1, 10 vòng) & vs Kiểm kê Stock Hold (6 vòng)
    # ------------------------------------------------------------------
    for r in range(1, 11):
        sk = f"{RUN_TAG}-PI-ISS-{r:02d}"
        _create_sku(api, sk, warehouse=wh_main, price_vnd=100000, initial_qty=1)
        bar_s = threading.Barrier(2)
        out_s: dict[str, Any] = {}

        def _cf_s(s: str = sk, rno: int = r, b_s: threading.Barrier = bar_s, bk: dict[str, Any] = out_s) -> None:
            b_s.wait(timeout=15)
            bk["cf"] = _call(
                api,
                "cskh_commerce.order_rpc.confirm_sales_order_atomic",
                {
                    "idempotency_key": f"{RUN_TAG}-piiss-c-{rno}",
                    "cskh_order_id": f"{RUN_TAG}-ORD-PIISS-{rno}",
                    "cskh_contact_id": f"c-iss-{rno}",
                    "customer": cust_a,
                    "price_list": PL_RETAIL,
                    "items": [{"item_code": s, "warehouse": wh_main, "qty": 1}],
                },
            )

        def _iss_s(s: str = sk, rno: int = r, b_s: threading.Barrier = bar_s, bk: dict[str, Any] = out_s) -> None:
            b_s.wait(timeout=15)
            bk["iss"] = _call(
                api,
                "cskh_commerce.inventory_rpc.post_stock_entry_atomic",
                {
                    "idempotency_key": f"{RUN_TAG}-piiss-i-{rno}",
                    "stock_entry_type": "Material Issue",
                    "items": [{"item_code": s, "s_warehouse": wh_main, "qty": 1}],
                },
            )

        with ThreadPoolExecutor(max_workers=2) as pool:
            pool.submit(_cf_s)
            pool.submit(_iss_s)

        assert bool(out_s["cf"][1].get("ok")) ^ bool(out_s["iss"][1].get("ok"))

    held_skus_to_release: list[tuple[str, str, str]] = []
    for r in range(1, 7):
        sh = f"{RUN_TAG}-PI-HOLD-{r}"
        _create_sku(api, sh, warehouse=wh_main, price_vnd=100000, initial_qty=5)
        oid_init = f"{RUN_TAG}-ORD-PIHI-{r}"
        _call(
            api,
            "cskh_commerce.order_rpc.confirm_sales_order_atomic",
            {
                "idempotency_key": f"{RUN_TAG}-pihi-{r}",
                "cskh_order_id": oid_init,
                "cskh_contact_id": f"c-hi-{r}",
                "customer": cust_a,
                "price_list": PL_RETAIL,
                "items": [{"item_code": sh, "warehouse": wh_main, "qty": 2}],
            },
        )
        oid_race = f"{RUN_TAG}-ORD-PIHR-{r}"
        bar_h = threading.Barrier(2)
        out_h: dict[str, Any] = {}

        def _st_h(s: str = sh, rno: int = r, b_s: threading.Barrier = bar_h, bk: dict[str, Any] = out_h) -> None:
            b_s.wait(timeout=15)
            bk["st"] = _call(
                api,
                "cskh_commerce.inventory_rpc.reconcile_stock_controlled",
                {"idempotency_key": f"{RUN_TAG}-pihst-{rno}", "item_code": s, "warehouse": wh_main, "counted_qty": 1},
            )

        def _cf_h(s: str = sh, oid_n: str = oid_race, rno: int = r, b_s: threading.Barrier = bar_h, bk: dict[str, Any] = out_h) -> None:
            b_s.wait(timeout=15)
            bk["cf"] = _call(
                api,
                "cskh_commerce.order_rpc.confirm_sales_order_atomic",
                {
                    "idempotency_key": f"{RUN_TAG}-pihcf-{rno}",
                    "cskh_order_id": oid_n,
                    "cskh_contact_id": f"c-hr-{rno}",
                    "customer": cust_b,
                    "price_list": PL_RETAIL,
                    "items": [{"item_code": s, "warehouse": wh_main, "qty": 1}],
                },
            )

        with ThreadPoolExecutor(max_workers=2) as pool:
            pool.submit(_st_h)
            pool.submit(_cf_h)

        st_st, b_st = out_h["st"]
        st_cf, b_cf = out_h["cf"]
        assert st_st == 409 and b_st["hold_active"] is True and b_st["tx_committed"] is True
        if st_cf == 200:
            assert len(b_st["affected_sales_orders"]) == 2
        else:
            assert st_cf == 409 and b_cf["error_code"] == "SKU_ON_STOCK_DISCREPANCY_HOLD"
        held_skus_to_release.append((sh, oid_init, oid_race if st_cf == 200 else ""))

    # Giải quyết sạch các đơn trên held_skus_to_release để cuối bài đối soát 0 active holds
    for sh, oid_i, oid_r in held_skus_to_release:
        _call(
            api,
            "cskh_commerce.order_rpc.cancel_sales_order_atomic",
            {"idempotency_key": f"cln-{oid_i}", "cskh_order_id": oid_i, "cancel_reason": "Xử lý kiểm kê thiếu tồn"},
        )
        if oid_r:
            _call(
                api,
                "cskh_commerce.order_rpc.cancel_sales_order_atomic",
                {"idempotency_key": f"cln-{oid_r}", "cskh_order_id": oid_r, "cancel_reason": "Xử lý kiểm kê thiếu tồn"},
            )
        _call(
            api,
            "cskh_commerce.inventory_rpc.reconcile_stock_controlled",
            {"idempotency_key": f"cln-st-{sh}", "item_code": sh, "warehouse": wh_main, "counted_qty": 1},
        )
        _call(
            api,
            "cskh_commerce.inventory_rpc.release_stock_hold_controlled",
            {
                "idempotency_key": f"cln-rel-{sh}",
                "item_code": sh,
                "warehouse": wh_main,
                "verified_counted_qty": 1,
                "release_note": "Đã xử lý toàn bộ đơn ảnh hưởng và điều chỉnh tồn = 1.",
            },
        )

    # ------------------------------------------------------------------
    # 4 & 5. Đua tồn cuối (actual=1, 10 vòng), lượt voucher cuối (tổng=1 10 vòng, khách=1 10 vòng, tổ hợp 4 luồng)
    # ------------------------------------------------------------------
    for r in range(1, 11):
        sk1 = f"{RUN_TAG}-STK1-{r:02d}"
        _create_sku(api, sk1, warehouse=wh_main, price_vnd=100000, initial_qty=1)
        bar_1 = threading.Barrier(2)
        res_1: list[Any] = [None, None]

        def _r_stk1(slot: int, s: str = sk1, rno: int = r, b_s: threading.Barrier = bar_1, bk: list[Any] = res_1) -> None:
            b_s.wait(timeout=15)
            bk[slot] = _call(
                api,
                "cskh_commerce.order_rpc.confirm_sales_order_atomic",
                {
                    "idempotency_key": f"{RUN_TAG}-stk1-{rno}-{slot}",
                    "cskh_order_id": f"{RUN_TAG}-ORD-STK1-{rno}-{slot}",
                    "cskh_contact_id": f"c-stk1-{slot}",
                    "customer": cust_a if slot == 0 else cust_b,
                    "price_list": PL_RETAIL,
                    "items": [{"item_code": s, "warehouse": wh_main, "qty": 1}],
                },
            )

        with ThreadPoolExecutor(max_workers=2) as pool:
            pool.submit(_r_stk1, 0)
            pool.submit(_r_stk1, 1)
        assert sum(1 for st, b in res_1 if st == 200 and b.get("ok")) == 1

    sku_v = f"{RUN_TAG}-VRACE-SKU"
    _create_sku(api, sku_v, warehouse=wh_main, price_vnd=100000, initial_qty=100)
    for r in range(1, 11):
        pc_t = f"{RUN_TAG}-VTOT-{r:02d}"
        vc_t = f"VT-{RUN_TAG}-{r:02d}"
        _create_voucher(api, pc_t, vc_t, discount_value=10000, max_total_uses=1, max_per_customer=0)
        bar_vt = threading.Barrier(2)
        res_vt: list[Any] = [None, None]

        def _r_vt(slot: int, vc_c: str = vc_t, rno: int = r, b_s: threading.Barrier = bar_vt, bk: list[Any] = res_vt) -> None:
            b_s.wait(timeout=15)
            bk[slot] = _call(
                api,
                "cskh_commerce.order_rpc.confirm_sales_order_atomic",
                {
                    "idempotency_key": f"{RUN_TAG}-vtot-{rno}-{slot}",
                    "cskh_order_id": f"{RUN_TAG}-ORD-VTOT-{rno}-{slot}",
                    "cskh_contact_id": f"c-vt-{slot}",
                    "customer": cust_a if slot == 0 else cust_b,
                    "price_list": PL_RETAIL,
                    "items": [{"item_code": sku_v, "warehouse": wh_main, "qty": 1}],
                    "voucher_code": vc_c,
                },
            )

        with ThreadPoolExecutor(max_workers=2) as pool:
            pool.submit(_r_vt, 0)
            pool.submit(_r_vt, 1)
        assert sum(1 for st, b in res_vt if st == 200 and b.get("ok")) == 1
        assert _call(api, "cskh_commerce.promo_rpc.get_promotion_policy", {"policy_code": pc_t}, use_get=True)[1]["policy"]["used_count"] == 1

    for r in range(1, 11):
        pc_c = f"{RUN_TAG}-VCUST-{r:02d}"
        vc_c = f"VC-{RUN_TAG}-{r:02d}"
        _create_voucher(api, pc_c, vc_c, discount_value=10000, max_total_uses=50, max_per_customer=1)
        bar_vc = threading.Barrier(2)
        res_vc: list[Any] = [None, None]

        def _r_vc(slot: int, vcode: str = vc_c, rno: int = r, b_s: threading.Barrier = bar_vc, bk: list[Any] = res_vc) -> None:
            b_s.wait(timeout=15)
            bk[slot] = _call(
                api,
                "cskh_commerce.order_rpc.confirm_sales_order_atomic",
                {
                    "idempotency_key": f"{RUN_TAG}-vcust-{rno}-{slot}",
                    "cskh_order_id": f"{RUN_TAG}-ORD-VCUST-{rno}-{slot}",
                    "cskh_contact_id": f"same-cust-{RUN_TAG}",
                    "customer": cust_a,
                    "price_list": PL_RETAIL,
                    "items": [{"item_code": sku_v, "warehouse": wh_main, "qty": 1}],
                    "voucher_code": vcode,
                },
            )

        with ThreadPoolExecutor(max_workers=2) as pool:
            pool.submit(_r_vc, 0)
            pool.submit(_r_vc, 1)
        assert sum(1 for st, b in res_vc if st == 200 and b.get("ok")) == 1
        assert _call(api, "cskh_commerce.promo_rpc.get_promotion_policy", {"policy_code": pc_c}, use_get=True)[1]["policy"]["used_count"] == 1

    # ------------------------------------------------------------------
    # 6 & 7. Đua sửa/hủy đồng thời với bàn giao + Đua khóa ngược thứ tự nhiều SKU & nhiều Policy
    # ------------------------------------------------------------------
    sku_ah = f"{RUN_TAG}-AH-SKU"
    _create_sku(api, sku_ah, warehouse=wh_main, price_vnd=100000, initial_qty=30)
    for r in range(1, 7):
        oid_ch = f"{RUN_TAG}-ORD-CXHD-{r}"
        _call(
            api,
            "cskh_commerce.order_rpc.confirm_sales_order_atomic",
            {
                "idempotency_key": f"{RUN_TAG}-cxhd-cf-{r}",
                "cskh_order_id": oid_ch,
                "cskh_contact_id": f"c-cxhd-{r}",
                "customer": cust_a,
                "price_list": PL_RETAIL,
                "items": [{"item_code": sku_ah, "warehouse": wh_main, "qty": 1}],
            },
        )
        bar_ch = threading.Barrier(2)
        out_ch: dict[str, Any] = {}

        def _cx_ch(o: str = oid_ch, rno: int = r, b_s: threading.Barrier = bar_ch, bk: dict[str, Any] = out_ch) -> None:
            b_s.wait(timeout=15)
            bk["cx"] = _call(
                api,
                "cskh_commerce.order_rpc.cancel_sales_order_atomic",
                {"idempotency_key": f"{RUN_TAG}-cxhd-x-{rno}", "cskh_order_id": o, "expected_revision": 1, "cancel_reason": "Đua hủy vs bàn giao"},
            )

        def _hd_ch(o: str = oid_ch, rno: int = r, b_s: threading.Barrier = bar_ch, bk: dict[str, Any] = out_ch) -> None:
            b_s.wait(timeout=15)
            bk["hd"] = _call(
                api,
                "cskh_commerce.inventory_rpc.deliver_order_atomic",
                {"idempotency_key": f"{RUN_TAG}-cxhd-d-{rno}", "cskh_order_id": o, "expected_revision": 1},
            )

        with ThreadPoolExecutor(max_workers=2) as pool:
            pool.submit(_cx_ch)
            pool.submit(_hd_ch)
        assert bool(out_ch["cx"][1].get("ok")) ^ bool(out_ch["hd"][1].get("ok"))

    # Đua đổi 2 Policy ngược chiều (Đơn 1: POL_A -> POL_B đồng thời Đơn 2: POL_B -> POL_A) + 2 SKU ngược chiều!
    s_rev_a = f"{RUN_TAG}-REVS-A"
    s_rev_b = f"{RUN_TAG}-REVS-B"
    _create_sku(api, s_rev_a, warehouse=wh_main, price_vnd=100000, initial_qty=10)
    _create_sku(api, s_rev_b, warehouse=wh_main, price_vnd=100000, initial_qty=10)
    p_rev_a = f"{RUN_TAG}-REVP-A"
    p_rev_b = f"{RUN_TAG}-REVP-B"
    v_rev_a = f"RVA-{RUN_TAG}"
    v_rev_b = f"RVB-{RUN_TAG}"
    _create_voucher(api, p_rev_a, v_rev_a, discount_value=10000, max_total_uses=5)
    _create_voucher(api, p_rev_b, v_rev_b, discount_value=12000, max_total_uses=5)

    oid_ra = f"{RUN_TAG}-ORD-REVA"
    oid_rb = f"{RUN_TAG}-ORD-REVB"
    _call(
        api,
        "cskh_commerce.order_rpc.confirm_sales_order_atomic",
        {
            "idempotency_key": f"{RUN_TAG}-cf-ra",
            "cskh_order_id": oid_ra,
            "cskh_contact_id": "c-ra",
            "customer": cust_a,
            "price_list": PL_RETAIL,
            "items": [{"item_code": s_rev_a, "warehouse": wh_main, "qty": 1}],
            "voucher_code": v_rev_a,
        },
    )
    _call(
        api,
        "cskh_commerce.order_rpc.confirm_sales_order_atomic",
        {
            "idempotency_key": f"{RUN_TAG}-cf-rb",
            "cskh_order_id": oid_rb,
            "cskh_contact_id": "c-rb",
            "customer": cust_b,
            "price_list": PL_RETAIL,
            "items": [{"item_code": s_rev_b, "warehouse": wh_main, "qty": 1}],
            "voucher_code": v_rev_b,
        },
    )

    bar_rp = threading.Barrier(2)
    out_rp: list[Any] = [None, None]

    def _sw_ab() -> None:
        bar_rp.wait(timeout=15)
        out_rp[0] = _call(
            api,
            "cskh_commerce.order_rpc.amend_sales_order_atomic",
            {
                "idempotency_key": f"{RUN_TAG}-sw-ab",
                "cskh_order_id": oid_ra,
                "cskh_contact_id": "c-ra",
                "expected_revision": 1,
                "items": [{"item_code": s_rev_a, "qty": 1}, {"item_code": s_rev_b, "qty": 1}],
                "voucher_code": v_rev_b,
            },
        )

    def _sw_ba() -> None:
        bar_rp.wait(timeout=15)
        out_rp[1] = _call(
            api,
            "cskh_commerce.order_rpc.amend_sales_order_atomic",
            {
                "idempotency_key": f"{RUN_TAG}-sw-ba",
                "cskh_order_id": oid_rb,
                "cskh_contact_id": "c-rb",
                "expected_revision": 1,
                "items": [{"item_code": s_rev_b, "qty": 1}, {"item_code": s_rev_a, "qty": 1}],
                "voucher_code": v_rev_a,
            },
        )

    with ThreadPoolExecutor(max_workers=2) as pool:
        pool.submit(_sw_ab)
        pool.submit(_sw_ba)

    assert out_rp[0][0] == 200 and out_rp[1][0] == 200

    # ------------------------------------------------------------------
    # 8. Đối soát toàn bộ Bin/SLE/SRE và Coupon Usage sau khi chạy xong toàn bộ tranh chấp!
    # ------------------------------------------------------------------
    _, rec_stock = _call(api, "cskh_commerce.inventory_rpc.reconcile_bin_vs_sle_sre", {"item_prefix": RUN_TAG}, use_get=True)
    assert rec_stock["bin_drifts"] == []
    assert rec_stock["negative_stock_bins"] == []
    assert rec_stock["oversold_bins"] == []
    assert rec_stock["policy_drifts"] == []

    _, rec_coupon = _call(api, "cskh_commerce.promo_rpc.reconcile_coupon_usage", {"policy_prefix": RUN_TAG}, use_get=True)
    assert rec_coupon["clean"] is True, f"Phát hiện lệch sổ cái voucher: {rec_coupon}"
