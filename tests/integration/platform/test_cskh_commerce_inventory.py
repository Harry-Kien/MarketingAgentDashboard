"""Bộ kiểm thử tích hợp thực tế cho WP-PE-04 trên `cskh_commerce` (`erpnext-kiemthu:8081` & PG `kiemthu:5433`).

Kiểm chứng toàn bộ 13 tiêu chí chấp nhận và 6 bất biến dữ liệu (`INV-04`, `INV-09`, `INV-10`,
`INV-11`, `INV-13`, `INV-14`) cùng `OPEN-04`, `OPEN-06`, `OPEN-07`, `TD-01`, `TI-F01`, `TI-F03`,
`TI-F05`, `TI-F06`, `DA-04`, `OPS-01`:
1. Mọi thao tác đi qua chốt cô lập 5 lớp `assert_poc_isolation` (`poc.kiemthu.local`, 0 chạm `nexterp:8080`,
   0 chạm CSDL `marketing_agent`, 0 ghi vào bảng `tabGate0*`).
2. `post_stock_entry_atomic`: nhập/xuất/chuyển kho chuẩn ERPNext, idempotency replay cùng key, `409` khác payload,
   chặn xuất vượt tồn chưa giữ (`417`), chặn chuyển từ `WH_DAMAGED` sang `WH_MAIN` (`INV-11`).
3. `get_sellable_stock`: trả đúng 3 chỉ số chuẩn (`actual_qty`, `reserved_stock`, `available_for_sale`),
   phân biệt `OUT_OF_STOCK` vs `ON_STOCK_HOLD` vs `DAMAGED_WAREHOUSE_NOT_SELLABLE`, fail-closed `404`/`422`
   khi SKU/kho sai (không trả tồn `0` giả).
4. Giao dịch đồng thời trên cùng SKU (`>= 10` vòng `Barrier(2)`), khởi tạo `Bin` đồng thời, đa SKU ngược thứ tự
   và `DA-04` rollback + retry khi xảy ra MariaDB Deadlock (`1213`) / Lock Timeout (`1205`).
5. `deliver_order_atomic`: chỉ trừ `actual_qty` khi có bàn giao hợp lệ; chặn giao một phần (`OPEN-06`);
   chống xuất trùng cùng key & khác key (`INV-09`); khôi phục đối soát từ `handoff_pending_stock_out` trên PG `kiemthu`.
6. `return_goods_atomic`: bắt buộc kiểm hàng chất lượng; tách kho `WH_MAIN` (đạt) & `WH_DAMAGED` (hỏng);
   bảo toàn `orig_rate` 6dp (`TD-01`); tính hoàn một phần `OPEN-07` Largest Remainder (`96.667 + 193.333 = 290.000đ`)
   với `refund_status = 'NOT_REFUNDED_YET'`; khóa `DN gốc` chặn 2 key đua nhập hoàn 2 kho vượt lượng giao (`TI-F05`).
7. `reconcile_stock_controlled` & `release_stock_hold_controlled`: đủ 3 nhánh (`SRE=0`, `counted >= SRE`,
   `counted < SRE`); chứng minh HTTP `409` vẫn commit bền vững `CSKH Stock Discrepancy Event` + `ACTIVE Stock Hold`
   (`tx_committed=True` khác biệt rõ với `409` rollback `tx_committed=False`), không tự hủy `Sales Order`,
   chặn bán/xuất mới và chỉ cho gỡ Hold khi khôi phục bất biến kèm ghi chú kiểm toán.
8. `reconcile_bin_vs_sle_sre`: 0 lệch `Bin` vs `SLE` vs `SRE`, 0 tồn âm, 0 oversell, bảo toàn 100% bảng `tabGate0*`.
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import asyncpg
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
POC_TOKEN_FILE = Path(
    os.environ.get("CSKH_POC_TOKEN_FILE", str(SCRATCH_DIR / "poc_tokens.json"))
)
PG_TEST_DSN = os.environ.get("TEST_DATABASE_URL", "postgresql://agent:agent@127.0.0.1:5433/kiemthu")

API_EMAIL = "cskh-api@poc.kiemthu.local"
STAFF_EMAIL = "cskh-staff@poc.kiemthu.local"
RUN_TAG = f"WPPE04-{int(time.time()) % 100000}"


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
    assert "kiemthu" in PG_TEST_DSN and "marketing_agent" not in PG_TEST_DSN


def _rpc(
    client: ErpPocClient,
    fn_name: str,
    payload: dict[str, Any] | None = None,
    *,
    use_get: bool = False,
    via_api_module: bool = False,
) -> tuple[int, dict[str, Any], float]:
    mod = "cskh_commerce.api" if via_api_module else "cskh_commerce.inventory_rpc"
    st, raw, ms = client.call_method(f"{mod}.{fn_name}", payload, use_get=use_get)
    if isinstance(raw, dict) and isinstance(raw.get("message"), dict):
        return st, raw["message"], ms
    return st, (raw if isinstance(raw, dict) else {"raw": raw}), ms


def _create_sku_and_stock(
    api: ErpPocClient,
    sku: str,
    *,
    warehouse: str,
    initial_qty: int = 0,
    price_vnd: int = 100000,
    basic_rate: int = 45000,
) -> None:
    st_it, _, _ = api.create_doc(
        "Item",
        {
            "item_code": sku,
            "item_name": f"SP Kho {sku}",
            "item_group": "All Item Groups",
            "stock_uom": "Nos",
            "is_stock_item": 1,
            "is_sales_item": 1,
            "disabled": 0,
        },
    )
    assert st_it in (200, 201), f"Tạo SKU {sku} thất bại: HTTP {st_it}"

    st_pr, pr_res, _ = api.call_method(
        "cskh_commerce.api.set_item_price_atomic",
        {
            "item_code": sku,
            "price_list": PL_RETAIL,
            "price_list_rate": price_vnd,
            "currency": "VND",
            "selling": 1,
        },
    )
    assert st_pr == 200 and pr_res["message"]["ok"] is True

    if initial_qty > 0:
        st_se, se_res, _ = _rpc(
            api,
            "post_stock_entry_atomic",
            {
                "idempotency_key": f"seed-rec-{sku}",
                "stock_entry_type": "Material Receipt",
                "company": COMPANY,
                "items": [
                    {
                        "item_code": sku,
                        "t_warehouse": warehouse,
                        "qty": initial_qty,
                        "basic_rate": basic_rate,
                    }
                ],
            },
        )
        assert st_se == 200 and se_res.get("ok") is True, f"Seed tồn cho {sku} thất bại: {se_res}"


def _get_api_client() -> ErpPocClient:
    cskh_tokens = json.loads(CSKH_TOKEN_FILE.read_text(encoding="utf-8"))
    return ErpPocClient(cskh_tokens[API_EMAIL]["api_key"], cskh_tokens[API_EMAIL]["api_secret"])


def _setup_precondition_sales_order(
    *,
    customer: str,
    cskh_order_id: str,
    items: list[dict[str, Any]],
    register_order_lock: bool = True,
) -> dict[str, Any]:
    """Tạo Sales Order tiền điều kiện bằng RPC chính thức `confirm_sales_order_atomic` (WP-PE-03, 0 break-glass)."""
    _ = register_order_lock
    api = _get_api_client()
    voucher_code: str | None = None
    total_disc = sum(int(it.get("line_discount_vnd") or 0) for it in items)
    if total_disc > 0:
        pol_code = f"POL-{cskh_order_id}"[:75]
        voucher_code = f"VC-{cskh_order_id}"[:38].upper()
        api.call_method(
            "cskh_commerce.promo_rpc.create_promotion_policy",
            {
                "idempotency_key": f"pol-idem-{cskh_order_id}",
                "policy_code": pol_code,
                "title": f"Promo {cskh_order_id}",
                "policy_type": "voucher",
                "voucher_code": voucher_code,
                "discount_scope": "item",
                "discount_type": "fixed",
                "discount_value": total_disc,
                "applicable_items": [str(items[0]["item_code"])],
            },
        )

    clean_items = [
        {"item_code": it["item_code"], "warehouse": it["warehouse"], "qty": int(it["qty"])}
        for it in items
    ]
    st, raw, _ = api.call_method(
        "cskh_commerce.order_rpc.confirm_sales_order_atomic",
        {
            "idempotency_key": f"cf-idem-{cskh_order_id}",
            "cskh_order_id": cskh_order_id,
            "cskh_contact_id": f"contact-{cskh_order_id}",
            "customer": customer,
            "price_list": PL_RETAIL,
            "items": clean_items,
            "voucher_code": voucher_code,
        },
    )
    msg = raw.get("message", raw) if isinstance(raw, dict) else {"ok": False}
    if st == 200 and msg.get("ok") is True:
        return {
            "ok": True,
            "sales_order": msg["sales_order"],
            "grand_total": float(msg["erp_grand_total"]),
            "sre_names": msg["sre_names"],
        }
    return {
        "ok": False,
        "error_code": msg.get("error_code", f"HTTP_{st}"),
        "message": msg.get("message", ""),
    }


def _cancel_precondition_sales_order(cskh_order_id: str, sales_order: str) -> dict[str, Any]:
    """Hủy Sales Order bằng RPC chính thức `cancel_sales_order_atomic` (WP-PE-03, 0 break-glass)."""
    _ = sales_order
    api = _get_api_client()
    st, raw, _ = api.call_method(
        "cskh_commerce.order_rpc.cancel_sales_order_atomic",
        {
            "idempotency_key": f"cx-idem-{cskh_order_id}",
            "cskh_order_id": cskh_order_id,
            "cancel_reason": "Nhân viên hủy đơn thiếu tồn sau kiểm kê WP-PE-04",
        },
    )
    msg = raw.get("message", raw) if isinstance(raw, dict) else {"ok": False}
    return {"ok": bool(st == 200 and msg.get("ok")), **msg}


def _db_inspect_sku(item_code: str, warehouse: str) -> dict[str, Any]:
    script = f"""
import json, os, frappe
os.chdir("/home/frappe/frappe-bench/sites")
frappe.init(site="poc.kiemthu.local")
frappe.connect()
try:
    ic, wh = {json.dumps(item_code)}, {json.dumps(warehouse)}
    bins = frappe.db.sql(
        "SELECT name, actual_qty, reserved_qty, reserved_stock FROM `tabBin` WHERE item_code=%s AND warehouse=%s",
        (ic, wh), as_dict=True,
    )
    sle = frappe.db.sql(
        "SELECT qty_after_transaction FROM `tabStock Ledger Entry` WHERE item_code=%s AND warehouse=%s AND is_cancelled=0 ORDER BY posting_datetime DESC, creation DESC LIMIT 1",
        (ic, wh), as_dict=True,
    )
    sre = float(frappe.db.sql(
        "SELECT COALESCE(SUM(reserved_qty - delivered_qty), 0) FROM `tabStock Reservation Entry` WHERE item_code=%s AND warehouse=%s AND docstatus=1 AND status NOT IN ('Delivered', 'Cancelled')",
        (ic, wh),
    )[0][0] or 0.0)
    hold = frappe.db.sql(
        "SELECT status, latest_event_name, counted_qty, reserved_at_detection, released_by, released_at, release_note FROM `tabCSKH Stock Hold` WHERE item_code=%s AND warehouse=%s",
        (ic, wh), as_dict=True,
    )
    events = frappe.db.sql(
        "SELECT name, system_actual_qty, reserved_stock, counted_qty, shortage, actor, idempotency_key FROM `tabCSKH Stock Discrepancy Event` WHERE item_code=%s AND warehouse=%s ORDER BY creation ASC",
        (ic, wh), as_dict=True,
    )
    print(json.dumps({{
        "bin_count": len(bins),
        "bin": {{k: (float(v) if k != "name" and v is not None else v) for k, v in bins[0].items()}} if bins else None,
        "latest_sle_qty": float(sle[0]["qty_after_transaction"]) if sle else 0.0,
        "active_sre_sum": sre,
        "hold": {{k: (float(v) if k in ("counted_qty", "reserved_at_detection") and v is not None else (str(v) if v is not None else None)) for k, v in hold[0].items()}} if hold else None,
        "events": events,
    }}, default=str))
finally:
    frappe.destroy()
"""
    return container_python(script)


@pytest.fixture(scope="module")
def env_ctx() -> dict[str, Any]:
    """Khởi tạo các HTTP client phân quyền, đọc cấu hình kho `WH_MAIN`/`WH_DAMAGED`, khách hàng test và kho phụ."""
    _require_live_kiemthu()
    cskh_tokens = json.loads(CSKH_TOKEN_FILE.read_text(encoding="utf-8"))
    poc_tokens = json.loads(POC_TOKEN_FILE.read_text(encoding="utf-8"))
    admin_key = "Administrator" if "Administrator" in poc_tokens else next(
        k for k in poc_tokens if "admin" in k.lower()
    )
    bot_key = "poc-api-bot@kiemthu.local"

    clients = {
        "api": ErpPocClient(cskh_tokens[API_EMAIL]["api_key"], cskh_tokens[API_EMAIL]["api_secret"]),
        "staff": ErpPocClient(cskh_tokens[STAFF_EMAIL]["api_key"], cskh_tokens[STAFF_EMAIL]["api_secret"]),
        "admin": ErpPocClient(poc_tokens[admin_key]["api_key"], poc_tokens[admin_key]["api_secret"]),
        "bot": ErpPocClient(poc_tokens[bot_key]["api_key"], poc_tokens[bot_key]["api_secret"]),
        "guest": ErpPocClient("invalid_key", "invalid_secret"),
    }

    st_hc, hc_body, _ = clients["api"].call_method("cskh_commerce.api.health_check", use_get=True)
    assert st_hc == 200 and hc_body["message"]["ok"] is True
    whs = hc_body["message"]["warehouses"]
    wh_main = whs["WH_MAIN"]
    wh_damaged = whs["WH_DAMAGED"]

    # Đảm bảo có 1 khách hàng test và 1 kho nhánh phụ (WH_TRANSIT_TEST) để test Material Transfer + chụp baseline Gate0
    meta = container_python(
        f"""
import json, os, frappe
os.chdir("/home/frappe/frappe-bench/sites")
frappe.init(site="poc.kiemthu.local"); frappe.connect()
frappe.set_user("Administrator")
try:
    cust_name = "WPPE04 Test Customer"
    existing_cust = frappe.db.get_value("Customer", {{"customer_name": cust_name}}, "name")
    if not existing_cust:
        c = frappe.new_doc("Customer")
        c.customer_name = cust_name
        c.customer_type = "Individual"
        c.customer_group = frappe.db.get_value("Customer Group", {{"is_group": 0}}, "name") or "Individual"
        c.territory = frappe.db.get_value("Territory", {{"is_group": 0}}, "name") or "All Territories"
        c.insert(ignore_permissions=True)
        existing_cust = c.name

    abbr = frappe.db.get_value("Company", {json.dumps(COMPANY)}, "abbr")
    root_wh = f"All Warehouses - {{abbr}}"
    sec_wh = frappe.db.get_value("Warehouse", {{"warehouse_name": "WH_SECONDARY_TEST", "company": {json.dumps(COMPANY)}}}, "name")
    if not sec_wh:
        w = frappe.new_doc("Warehouse")
        w.warehouse_name = "WH_SECONDARY_TEST"
        w.company = {json.dumps(COMPANY)}
        w.parent_warehouse = root_wh
        w.is_group = 0
        w.insert(ignore_permissions=True)
        sec_wh = w.name
    frappe.db.commit()

    gate0_counts = {{
        t[0]: int(frappe.db.sql(f"SELECT COUNT(*) FROM `{{t[0]}}`")[0][0])
        for t in frappe.db.sql("SHOW TABLES LIKE 'tabGate0%%'")
    }}
    print(json.dumps({{
        "customer": existing_cust,
        "root_warehouse": root_wh,
        "secondary_warehouse": sec_wh,
        "gate0_counts_before": gate0_counts,
    }}))
finally:
    frappe.destroy()
"""
    )

    return {
        "clients": clients,
        "wh_main": wh_main,
        "wh_damaged": wh_damaged,
        "wh_secondary": meta["secondary_warehouse"],
        "wh_group": meta["root_warehouse"],
        "customer": meta["customer"],
        "gate0_counts_before": meta["gate0_counts_before"],
    }


def test_01_rpc_auth_and_direct_write_guards_ops01(env_ctx: dict[str, Any]) -> None:
    """OPS-01: Chặn tài khoản không có vai trò `CSKH Commerce API` gọi RPC kho và chặn ghi trực tiếp phiếu kho."""
    clients = env_ctx["clients"]
    wh_main = env_ctx["wh_main"]

    for role_key in ("staff", "admin", "bot", "guest"):
        st, body, _ = _rpc(
            clients[role_key],
            "get_sellable_stock",
            {"item_code": "ANY-SKU", "warehouse": wh_main},
            use_get=True,
        )
        assert st in (401, 403), f"Tài khoản '{role_key}' phải bị chặn khỏi RPC kho, nhận HTTP {st}: {body}"

    # Kể cả API Role cũng bị chặn tạo trực tiếp Stock Entry / Delivery Note / Stock Reconciliation qua REST
    api = clients["api"]
    for dt in ("Stock Entry", "Delivery Note", "Stock Reconciliation", "Stock Reservation Entry"):
        st_direct, _, _ = api.create_doc(dt, {"company": COMPANY})
        assert st_direct in (401, 403, 417, 422), f"Ghi trực tiếp {dt} qua REST phải bị chặn, nhận {st_direct}"


def test_02_material_receipt_idempotency_and_sellable_stock_metrics(env_ctx: dict[str, Any]) -> None:
    """AC-1, AC-2, AC-12 (TK-04, TK-12, TK-13, INV-11, INV-13): Nhập kho, idempotency, 3 chỉ số tồn & chống tồn giả."""
    api = env_ctx["clients"]["api"]
    wh_main = env_ctx["wh_main"]
    wh_damaged = env_ctx["wh_damaged"]
    wh_group = env_ctx["wh_group"]

    # 1. Chống hỏng im lặng: SKU không tồn tại / kho không tồn tại / kho nhóm phải báo lỗi rõ, KHÔNG trả 0 giả
    st_nf_sku, r_nf_sku, _ = _rpc(api, "get_sellable_stock", {"item_code": f"{RUN_TAG}-NO-SUCH-SKU"}, use_get=True)
    assert st_nf_sku == 404 and r_nf_sku.get("error_code") == "ITEM_NOT_FOUND" and r_nf_sku.get("ok") is False

    sku = f"{RUN_TAG}-MAT-01"
    _create_sku_and_stock(api, sku, warehouse=wh_main, initial_qty=0)

    st_nf_wh, r_nf_wh, _ = _rpc(
        api, "get_sellable_stock", {"item_code": sku, "warehouse": "NO-SUCH-WH - POC"}, use_get=True
    )
    assert st_nf_wh == 404 and r_nf_wh.get("error_code") == "WAREHOUSE_NOT_FOUND"

    st_grp, r_grp, _ = _rpc(api, "get_sellable_stock", {"item_code": sku, "warehouse": wh_group}, use_get=True)
    assert st_grp == 422 and r_grp.get("error_code") == "WAREHOUSE_IS_GROUP"

    # 2. SKU mới chưa nhập kho -> OUT_OF_STOCK (available=0, hold_active=False)
    st_oos, r_oos, _ = _rpc(api, "get_sellable_stock", {"item_code": sku}, use_get=True)
    assert st_oos == 200 and r_oos["ok"] is True
    assert r_oos["warehouse"] == wh_main
    assert (r_oos["actual_qty"], r_oos["reserved_stock"], r_oos["available_for_sale"]) == (0.0, 0.0, 0.0)
    assert r_oos["sellable"] is False and r_oos["hold_active"] is False and r_oos["stock_state"] == "OUT_OF_STOCK"

    # 3. Chặn nhập mới trực tiếp vào kho hư hỏng WH_DAMAGED
    st_bad_dmg, r_bad_dmg, _ = _rpc(
        api,
        "post_stock_entry_atomic",
        {
            "idempotency_key": f"{RUN_TAG}-bad-dmg-rec",
            "stock_entry_type": "Material Receipt",
            "items": [{"item_code": sku, "t_warehouse": wh_damaged, "qty": 3, "basic_rate": 40000}],
        },
    )
    assert st_bad_dmg == 422 and r_bad_dmg.get("error_code") == "DIRECT_RECEIPT_TO_DAMAGED_FORBIDDEN"

    # 4. Nhập kho Material Receipt đồng thời 2 luồng CÙNG idempotency_key -> chỉ tạo 1 Stock Entry, cộng tồn đúng 1 lần!
    idem_rec = f"{RUN_TAG}-rec-idem-01"
    rec_payload = {
        "idempotency_key": idem_rec,
        "stock_entry_type": "Material Receipt",
        "company": COMPANY,
        "remarks": "Nhập lô đầu WP-PE-04",
        "items": [{"item_code": sku, "t_warehouse": wh_main, "qty": 10, "basic_rate": 45000}],
    }
    bar = threading.Barrier(2)
    pair_out: list[Any] = [None, None]

    def _post_same_key(slot: int) -> None:
        bar.wait(timeout=15)
        st, b, _ = _rpc(api, "post_stock_entry_atomic", rec_payload, via_api_module=(slot == 1))
        pair_out[slot] = (st, b)

    with ThreadPoolExecutor(max_workers=2) as pool:
        pool.submit(_post_same_key, 0)
        pool.submit(_post_same_key, 1)

    assert pair_out[0][0] == 200 and pair_out[1][0] == 200
    assert pair_out[0][1]["stock_entry"] == pair_out[1][1]["stock_entry"]
    assert sum(1 for _, b in pair_out if b.get("idempotent_replay") is True) == 1

    # Cùng idempotency_key nhưng sửa qty -> 409 IDEMPOTENCY_PAYLOAD_MISMATCH (rollback sạch)
    mut_payload = dict(rec_payload)
    mut_payload["items"] = [{"item_code": sku, "t_warehouse": wh_main, "qty": 99, "basic_rate": 45000}]
    st_mis, r_mis, _ = _rpc(api, "post_stock_entry_atomic", mut_payload)
    assert st_mis == 409 and r_mis["error_code"] == "IDEMPOTENCY_PAYLOAD_MISMATCH"
    assert r_mis["tx_committed"] is False and r_mis["tx_rolled_back"] is True

    # Tra cứu lookup_idempotency
    st_lk, r_lk, _ = _rpc(api, "lookup_idempotency", {"idempotency_key": idem_rec}, use_get=True)
    assert st_lk == 200 and r_lk["found"] is True and r_lk["erp_doc_name"] == pair_out[0][1]["stock_entry"]
    st_lk_nf, r_lk_nf, _ = _rpc(api, "lookup_idempotency", {"idempotency_key": f"{RUN_TAG}-never-sent"}, use_get=True)
    assert st_lk_nf == 200 and r_lk_nf["found"] is False and r_lk_nf["status"] == "NOT_FOUND"

    # 5. Giữ hàng 3 đơn vị qua Sales Order precondition -> kiểm tra chính xác 3 chỉ số tồn chuẩn
    so_res = _setup_precondition_sales_order(
        customer=env_ctx["customer"],
        cskh_order_id=f"{RUN_TAG}-ORD-METRICS",
        items=[{"item_code": sku, "warehouse": wh_main, "qty": 3, "price_list_rate_vnd": 100000}],
    )
    assert so_res["ok"] is True

    st_s, r_s, _ = _rpc(api, "get_sellable_stock", {"item_code": sku, "warehouse": wh_main}, use_get=True)
    assert st_s == 200 and r_s["ok"] is True
    assert r_s["actual_qty"] == 10.0
    assert r_s["reserved_stock"] == 3.0
    assert r_s["available_for_sale"] == 7.0 and r_s["available"] == 7.0
    assert r_s["sellable"] is True and r_s["stock_state"] == "IN_STOCK"

    # Khi tắt bán SKU (disabled=1) -> ITEM_DISABLED, available_for_sale = 0, sellable = False
    api.call_method("cskh_commerce.api.set_item_status_atomic", {"item_code": sku, "disabled": 1})
    _, r_dis, _ = _rpc(api, "get_sellable_stock", {"item_code": sku, "warehouse": wh_main}, use_get=True)
    assert r_dis["stock_state"] == "ITEM_DISABLED" and r_dis["available_for_sale"] == 0.0 and r_dis["sellable"] is False
    api.call_method("cskh_commerce.api.set_item_status_atomic", {"item_code": sku, "disabled": 0})


def test_03_no_oversell_no_negative_stock_and_no_partial_reservation(env_ctx: dict[str, Any]) -> None:
    """AC-3 (TK-07, INV-04): Không bán vượt tồn khả dụng, không tồn âm, không giữ hàng một phần."""
    api = env_ctx["clients"]["api"]
    wh_main = env_ctx["wh_main"]
    cust = env_ctx["customer"]

    sku_a = f"{RUN_TAG}-NOOVER-A"
    sku_b = f"{RUN_TAG}-NOOVER-B"
    _create_sku_and_stock(api, sku_a, warehouse=wh_main, initial_qty=5)
    _create_sku_and_stock(api, sku_b, warehouse=wh_main, initial_qty=0)

    # Đơn 1 giữ 3/5 đơn vị của sku_a -> còn available = 2
    r_so1 = _setup_precondition_sales_order(
        customer=cust,
        cskh_order_id=f"{RUN_TAG}-ORD-NOOVER-1",
        items=[{"item_code": sku_a, "warehouse": wh_main, "qty": 3}],
    )
    assert r_so1["ok"] is True

    # Xuất kho Material Issue đòi 3 đơn vị (> available 2) -> 417 INSUFFICIENT_UNRESERVED_STOCK, rollback sạch!
    st_iss, r_iss, _ = _rpc(
        api,
        "post_stock_entry_atomic",
        {
            "idempotency_key": f"{RUN_TAG}-iss-over",
            "stock_entry_type": "Material Issue",
            "items": [{"item_code": sku_a, "s_warehouse": wh_main, "qty": 3}],
        },
    )
    assert st_iss == 417 and r_iss["error_code"] == "INSUFFICIENT_UNRESERVED_STOCK"
    assert r_iss["tx_rolled_back"] is True

    # Đơn 2 gồm 2 dòng (sku_a đủ 1/2, nhưng sku_b có tồn = 0) -> cấm giữ một phần (0 SRE cho cả sku_a lẫn sku_b!)
    r_so2 = _setup_precondition_sales_order(
        customer=cust,
        cskh_order_id=f"{RUN_TAG}-ORD-NOOVER-2",
        items=[
            {"item_code": sku_a, "warehouse": wh_main, "qty": 1},
            {"item_code": sku_b, "warehouse": wh_main, "qty": 1},
        ],
    )
    assert r_so2["ok"] is False and r_so2["error_code"] == "INSUFFICIENT_STOCK"

    snap_a = _db_inspect_sku(sku_a, wh_main)
    snap_b = _db_inspect_sku(sku_b, wh_main)
    assert snap_a["bin"]["actual_qty"] == 5.0 and snap_a["active_sre_sum"] == 3.0
    assert snap_b["active_sre_sum"] == 0.0


def test_04_concurrent_same_sku_and_deadlock_retry_da04(env_ctx: dict[str, Any]) -> None:
    """AC-4 (TI-F03, DA-04, INV-04): Đua đồng thời >= 10 vòng trên cùng SKU, khởi tạo Bin, đa SKU ngược chiều & retry 1213/1205."""
    api = env_ctx["clients"]["api"]
    wh_main = env_ctx["wh_main"]
    wh_sec = env_ctx["wh_secondary"]
    cust = env_ctx["customer"]

    # 1. 12 vòng đua trên cùng 1 SKU (actual=1): Luồng A xuất kho (Material Issue) vs Luồng B giữ hàng (SRE)
    issue_wins = 0
    reserve_wins = 0
    for r in range(1, 13):
        sku_r = f"{RUN_TAG}-RACE-12R-{r:02d}"
        _create_sku_and_stock(api, sku_r, warehouse=wh_main, initial_qty=1)
        bar = threading.Barrier(2)
        out: dict[str, Any] = {}

        def _do_issue(
            round_no: int = r,
            s: str = sku_r,
            b_sync: threading.Barrier = bar,
            bucket: dict[str, Any] = out,
        ) -> None:
            b_sync.wait(timeout=20)
            st, b, _ = _rpc(
                api,
                "post_stock_entry_atomic",
                {
                    "idempotency_key": f"{RUN_TAG}-r12-iss-{round_no}",
                    "stock_entry_type": "Material Issue",
                    "items": [{"item_code": s, "s_warehouse": wh_main, "qty": 1}],
                },
            )
            bucket["issue"] = (st, b)

        def _do_reserve(
            round_no: int = r,
            s: str = sku_r,
            b_sync: threading.Barrier = bar,
            bucket: dict[str, Any] = out,
        ) -> None:
            b_sync.wait(timeout=20)
            res = _setup_precondition_sales_order(
                customer=cust,
                cskh_order_id=f"{RUN_TAG}-ORD-R12-{round_no:02d}",
                items=[{"item_code": s, "warehouse": wh_main, "qty": 1}],
            )
            bucket["reserve"] = res

        with ThreadPoolExecutor(max_workers=2) as pool:
            f1 = pool.submit(_do_issue)
            f2 = pool.submit(_do_reserve)
            f1.result()
            f2.result()

        i_ok = bool(out["issue"][1].get("ok"))
        r_ok = bool(out["reserve"].get("ok"))
        assert i_ok ^ r_ok, f"Vòng {r}: phải có ĐÚNG 1 bên thắng, nhận issue={out['issue']}, reserve={out['reserve']}"

        post = _db_inspect_sku(sku_r, wh_main)
        if i_ok:
            issue_wins += 1
            assert post["bin"]["actual_qty"] == 0.0 and post["latest_sle_qty"] == 0.0 and post["active_sre_sum"] == 0.0
        else:
            reserve_wins += 1
            assert post["bin"]["actual_qty"] == 1.0 and post["latest_sle_qty"] == 1.0 and post["active_sre_sum"] == 1.0

    assert issue_wins + reserve_wins == 12

    # 2. 5 vòng đua 2 SKU thứ tự ngược nhau ([s1, s2] vs [s2, s1], mỗi SKU actual=1) -> 0 deadlock, đúng 1 phiếu thắng
    for idx in range(1, 6):
        s1 = f"{RUN_TAG}-REV-A-{idx}"
        s2 = f"{RUN_TAG}-REV-B-{idx}"
        _create_sku_and_stock(api, s1, warehouse=wh_main, initial_qty=1)
        _create_sku_and_stock(api, s2, warehouse=wh_main, initial_qty=1)
        bar_rev = threading.Barrier(2)
        rev_out: list[Any] = [None, None]

        def _rev_transfer(
            slot: int,
            first_sku: str,
            second_sku: str,
            round_i: int = idx,
            b_sync: threading.Barrier = bar_rev,
            bucket: list[Any] = rev_out,
        ) -> None:
            b_sync.wait(timeout=15)
            st, b, _ = _rpc(
                api,
                "post_stock_entry_atomic",
                {
                    "idempotency_key": f"{RUN_TAG}-rev-{round_i}-{slot}",
                    "stock_entry_type": "Material Transfer",
                    "items": [
                        {"item_code": first_sku, "s_warehouse": wh_main, "t_warehouse": wh_sec, "qty": 1},
                        {"item_code": second_sku, "s_warehouse": wh_main, "t_warehouse": wh_sec, "qty": 1},
                    ],
                },
            )
            bucket[slot] = (st, b)

        with ThreadPoolExecutor(max_workers=2) as pool:
            pool.submit(_rev_transfer, 0, s1, s2)
            pool.submit(_rev_transfer, 1, s2, s1)

        wins = sum(1 for _, b in rev_out if b.get("ok") is True)
        assert wins == 1, f"Đua ngược thứ tự 2 SKU phải có đúng 1 bên thắng: {rev_out}"
        assert _db_inspect_sku(s1, wh_main)["bin"]["actual_qty"] == 0.0
        assert _db_inspect_sku(s2, wh_main)["bin"]["actual_qty"] == 0.0

    # 3. Khởi tạo Bin chưa tồn tại đồng thời (3 vòng Barrier(2)) -> đúng 1 dòng tabBin, actual_qty = 10 = SLE
    for idx in range(1, 4):
        sku_nb = f"{RUN_TAG}-NOBIN-{idx}"
        _create_sku_and_stock(api, sku_nb, warehouse=wh_main, initial_qty=0)
        assert _db_inspect_sku(sku_nb, wh_main)["bin_count"] == 0
        bar_nb = threading.Barrier(2)
        nb_out: list[Any] = [None, None]

        def _nb_rec(
            slot: int,
            s: str = sku_nb,
            round_i: int = idx,
            b_sync: threading.Barrier = bar_nb,
            bucket: list[Any] = nb_out,
        ) -> None:
            b_sync.wait(timeout=15)
            st, b, _ = _rpc(
                api,
                "post_stock_entry_atomic",
                {
                    "idempotency_key": f"{RUN_TAG}-nb-{round_i}-{slot}",
                    "stock_entry_type": "Material Receipt",
                    "items": [{"item_code": s, "t_warehouse": wh_main, "qty": 5, "basic_rate": 40000}],
                },
            )
            bucket[slot] = (st, b)

        with ThreadPoolExecutor(max_workers=2) as pool:
            pool.submit(_nb_rec, 0)
            pool.submit(_nb_rec, 1)

        assert nb_out[0][1]["ok"] is True and nb_out[1][1]["ok"] is True
        post_nb = _db_inspect_sku(sku_nb, wh_main)
        assert post_nb["bin_count"] == 1 and post_nb["bin"]["actual_qty"] == 10.0 and post_nb["latest_sle_qty"] == 10.0

    # 4. DA-04: Xác minh run_with_deadlock_retry trong cskh_commerce.locks rollback sạch trước khi retry 1213 & 1205
    dl_probe = container_python(
        f"""
import json, os, frappe
os.chdir("/home/frappe/frappe-bench/sites")
frappe.init(site="poc.kiemthu.local"); frappe.connect()
try:
    from cskh_commerce.locks import TABLE_ORDER_LOCK, run_with_deadlock_retry
    probe_id = "{RUN_TAG}-DL-PROBE"
    seen_dirty_on_retry = []

    def flaky(attempt: int):
        cnt_prev = int(frappe.db.sql(f"SELECT COUNT(*) FROM `{{TABLE_ORDER_LOCK}}` WHERE cskh_order_id = %s", (probe_id,))[0][0])
        seen_dirty_on_retry.append(cnt_prev)
        frappe.db.sql(
            f"INSERT INTO `{{TABLE_ORDER_LOCK}}` (cskh_order_id, current_revision, status, updated_at) VALUES (%s, 77, 'DIRTY', NOW())",
            (probe_id,),
        )
        if attempt == 0:
            raise frappe.QueryDeadlockError("(1213, 'Deadlock found when trying to get lock')")
        if attempt == 1:
            raise frappe.QueryTimeoutError("(1205, 'Lock wait timeout exceeded')")
        frappe.db.rollback()
        return {{"ok": True}}

    res = run_with_deadlock_retry(flaky, max_retries=2)
    leftover = int(frappe.db.sql(f"SELECT COUNT(*) FROM `{{TABLE_ORDER_LOCK}}` WHERE cskh_order_id = %s", (probe_id,))[0][0])
    print(json.dumps({{"res": res, "seen_dirty_on_retry": seen_dirty_on_retry, "leftover": leftover}}))
finally:
    frappe.destroy()
"""
    )
    assert dl_probe["res"]["ok"] is True
    assert dl_probe["res"]["deadlock_retries"] == 2
    assert dl_probe["seen_dirty_on_retry"] == [0, 0, 0], "Mọi lần retry sau 1213/1205 phải thấy DB đã rollback sạch!"
    assert dl_probe["leftover"] == 0


def test_05_deliver_order_atomic_open06_dedup_and_pending_reconcile(env_ctx: dict[str, Any]) -> None:
    """AC-5, AC-6 (OPEN-06, TK-09, VC-20, INV-09, INV-13): Chỉ trừ tồn tại bàn giao, cấm giao 1 phần, 0 xuất trùng & đối soát pending."""
    api = env_ctx["clients"]["api"]
    wh_main = env_ctx["wh_main"]
    cust = env_ctx["customer"]

    sku = f"{RUN_TAG}-DELIV-01"
    _create_sku_and_stock(api, sku, warehouse=wh_main, initial_qty=10, price_vnd=150000)

    oid1 = f"{RUN_TAG}-ORD-DEL-1"
    so1 = _setup_precondition_sales_order(
        customer=cust,
        cskh_order_id=oid1,
        items=[{"item_code": sku, "warehouse": wh_main, "qty": 2, "price_list_rate_vnd": 150000}],
    )
    assert so1["ok"] is True

    # 1. Xác nhận đơn & tạo/hủy vận đơn trên PG kiemthu KHÔNG được trừ actual_qty; chặn xuất khi chưa có bằng chứng bàn giao
    snap_pre = _db_inspect_sku(sku, wh_main)
    assert snap_pre["bin"]["actual_qty"] == 10.0 and snap_pre["active_sre_sum"] == 2.0

    st_noev, r_noev, _ = _rpc(
        api,
        "deliver_order_atomic",
        {"idempotency_key": f"{RUN_TAG}-del-noev", "cskh_order_id": oid1, "handoff_verified": False},
    )
    assert st_noev == 422 and r_noev["error_code"] == "HANDOFF_EVIDENCE_REQUIRED"

    # 2. OPEN-06: Chặn bàn giao một phần đơn hàng
    st_part, r_part, _ = _rpc(
        api,
        "deliver_order_atomic",
        {
            "idempotency_key": f"{RUN_TAG}-del-part",
            "cskh_order_id": oid1,
            "expected_revision": 1,
            "partial_items": [{"item_code": sku, "qty": 1}],
        },
    )
    assert st_part == 422 and r_part["error_code"] == "PARTIAL_SHIPMENT_NOT_SUPPORTED"
    assert _db_inspect_sku(sku, wh_main)["bin"]["actual_qty"] == 10.0

    # 3. Bàn giao đồng thời 2 request CÙNG idempotency_key -> đúng 1 Delivery Note, trừ actual_qty đúng 1 lần (10 -> 8)
    idem_d1 = f"{RUN_TAG}-del-idem-1"
    bar1 = threading.Barrier(2)
    res_d1: list[Any] = [None, None]

    def _del_same_key(slot: int) -> None:
        bar1.wait(timeout=15)
        st, b, _ = _rpc(
            api,
            "deliver_order_atomic",
            {"idempotency_key": idem_d1, "cskh_order_id": oid1, "expected_revision": 1},
        )
        res_d1[slot] = (st, b)

    with ThreadPoolExecutor(max_workers=2) as pool:
        pool.submit(_del_same_key, 0)
        pool.submit(_del_same_key, 1)

    assert res_d1[0][0] == 200 and res_d1[1][0] == 200
    assert res_d1[0][1]["delivery_note"] == res_d1[1][1]["delivery_note"]
    assert sum(1 for _, b in res_d1 if b.get("idempotent_replay") is True) == 1
    snap_after_d1 = _db_inspect_sku(sku, wh_main)
    assert snap_after_d1["bin"]["actual_qty"] == 8.0 and snap_after_d1["active_sre_sum"] == 0.0

    # 4. Bàn giao đồng thời 2 KEY KHÁC NHAU trên cùng đơn (kể cả khi Order Lock ở INIT -> bootstrap dưới FOR UPDATE)
    oid2 = f"{RUN_TAG}-ORD-DEL-2"
    so2 = _setup_precondition_sales_order(
        customer=cust,
        cskh_order_id=oid2,
        items=[{"item_code": sku, "warehouse": wh_main, "qty": 2, "price_list_rate_vnd": 150000}],
        register_order_lock=False,
    )
    assert so2["ok"] is True

    bar2 = threading.Barrier(2)
    res_d2: list[Any] = [None, None]

    def _del_diff_key(slot: int) -> None:
        bar2.wait(timeout=15)
        st, b, _ = _rpc(
            api,
            "deliver_order_atomic",
            {"idempotency_key": f"{RUN_TAG}-del-2k-{slot}", "cskh_order_id": oid2, "expected_revision": 1},
        )
        res_d2[slot] = (st, b)

    with ThreadPoolExecutor(max_workers=2) as pool:
        pool.submit(_del_diff_key, 0)
        pool.submit(_del_diff_key, 1)

    assert sum(1 for st, b in res_d2 if st == 200 and b.get("ok") is True) == 1
    assert sum(1 for st, b in res_d2 if st == 409 and b.get("error_code") == "ALREADY_HANDED_OFF") == 1
    assert _db_inspect_sku(sku, wh_main)["bin"]["actual_qty"] == 6.0

    # 5. Kịch bản đối soát handoff_pending_stock_out trên PostgreSQL `kiemthu` (dọn sạch dữ liệu tạm sau kiểm thử)
    oid3 = f"{RUN_TAG}-ORD-DEL-RECON"
    so3 = _setup_precondition_sales_order(
        customer=cust,
        cskh_order_id=oid3,
        items=[{"item_code": sku, "warehouse": wh_main, "qty": 1, "price_list_rate_vnd": 150000}],
    )
    assert so3["ok"] is True
    idem_d3 = f"{RUN_TAG}-del-recon-key"

    async def _run_pg_handoff_reconcile() -> dict[str, Any]:
        conn = await asyncpg.connect(PG_TEST_DSN)
        tbl = f"temp_wppe04_handoff_{int(time.time()) % 100000}"
        try:
            await conn.execute(
                f"""
                CREATE TABLE {tbl} (
                    cskh_order_id TEXT PRIMARY KEY,
                    waybill_status TEXT NOT NULL,
                    stock_out_status TEXT NOT NULL,
                    erp_delivery_note TEXT NULL
                )
                """
            )
            # Tạo vận đơn -> hủy vận đơn -> tạo vận đơn mới và nhận picked nhưng ERPNext chưa kịp ghi nhận
            await conn.execute(
                f"INSERT INTO {tbl} (cskh_order_id, waybill_status, stock_out_status) VALUES ($1, 'picked', 'handoff_pending_stock_out')",
                oid3,
            )
            # Kiểm tra lookup_idempotency trả NOT_FOUND trước khi gửi/commit sang ERPNext
            _, lk_pre, _ = _rpc(api, "lookup_idempotency", {"idempotency_key": idem_d3}, use_get=True)
            assert lk_pre["found"] is False

            # Worker đối soát gọi deliver_order_atomic với đúng idempotency_key
            st_r, b_r, _ = _rpc(
                api,
                "deliver_order_atomic",
                {"idempotency_key": idem_d3, "cskh_order_id": oid3, "expected_revision": 1},
            )
            assert st_r == 200 and b_r["ok"] is True
            await conn.execute(
                f"UPDATE {tbl} SET stock_out_status = 'completed', erp_delivery_note = $2 WHERE cskh_order_id = $1",
                oid3,
                b_r["delivery_note"],
            )
            row = await conn.fetchrow(f"SELECT stock_out_status, erp_delivery_note FROM {tbl} WHERE cskh_order_id = $1", oid3)
            return dict(row)
        finally:
            await conn.execute(f"DROP TABLE IF EXISTS {tbl}")
            await conn.close()

    pg_recon = asyncio.run(_run_pg_handoff_reconcile())
    assert pg_recon["stock_out_status"] == "completed" and pg_recon["erp_delivery_note"]
    assert _db_inspect_sku(sku, wh_main)["bin"]["actual_qty"] == 5.0


def test_06_return_goods_inspection_warehouses_td01_open07_and_tif05_race(env_ctx: dict[str, Any]) -> None:
    """AC-7, AC-8 (TI-F05, OPEN-07, TD-01, INV-10, INV-11): Kiểm hàng hoàn, tách kho, giữ orig_rate, hoàn 1 phần & đua 2 kho."""
    api = env_ctx["clients"]["api"]
    wh_main = env_ctx["wh_main"]
    wh_damaged = env_ctx["wh_damaged"]
    cust = env_ctx["customer"]

    # 1. Chặn nhập hoàn khi chưa kiểm tra chất lượng / từ webhook tự động / nhét hàng hỏng vào WH_MAIN
    sku_mix = f"{RUN_TAG}-RET-MIX"
    _create_sku_and_stock(api, sku_mix, warehouse=wh_main, initial_qty=5, price_vnd=100000)
    oid_mix = f"{RUN_TAG}-ORD-RETMIX"
    _setup_precondition_sales_order(
        customer=cust,
        cskh_order_id=oid_mix,
        items=[{"item_code": sku_mix, "warehouse": wh_main, "qty": 2, "price_list_rate_vnd": 100000}],
    )
    _, del_mix, _ = _rpc(
        api, "deliver_order_atomic", {"idempotency_key": f"{RUN_TAG}-dmix", "cskh_order_id": oid_mix}
    )
    dn_mix = del_mix["delivery_note"]

    st_wh_auto, r_wh_auto, _ = _rpc(
        api,
        "return_goods_atomic",
        {
            "idempotency_key": f"{RUN_TAG}-ret-whauto",
            "cskh_order_id": oid_mix,
            "original_delivery_note": dn_mix,
            "webhook_auto_return": True,
            "return_lines": [{"item_code": sku_mix, "qty": 1, "target_warehouse": wh_main}],
        },
    )
    assert st_wh_auto == 422 and r_wh_auto["error_code"] == "WEBHOOK_AUTO_RETURN_FORBIDDEN"

    st_uninsp, r_uninsp, _ = _rpc(
        api,
        "return_goods_atomic",
        {
            "idempotency_key": f"{RUN_TAG}-ret-uninsp",
            "cskh_order_id": oid_mix,
            "original_delivery_note": dn_mix,
            "inspection_verified": False,
            "return_lines": [{"item_code": sku_mix, "qty": 1, "target_warehouse": wh_main}],
        },
    )
    assert st_uninsp == 422 and r_uninsp["error_code"] == "RETURN_INSPECTION_REQUIRED"

    st_dmg_main, r_dmg_main, _ = _rpc(
        api,
        "return_goods_atomic",
        {
            "idempotency_key": f"{RUN_TAG}-ret-dmg-main",
            "cskh_order_id": oid_mix,
            "original_delivery_note": dn_mix,
            "inspection_verified": True,
            "return_lines": [
                {"item_code": sku_mix, "qty": 1, "quality_status": "damaged", "target_warehouse": wh_main}
            ],
        },
    )
    assert st_dmg_main == 422 and r_dmg_main["error_code"] == "DAMAGED_ITEM_TO_SELLABLE_FORBIDDEN"

    # 2. Một request trộn 1 tốt (WH_MAIN) + 1 hỏng (WH_DAMAGED) bắn đồng thời cùng key -> nhập đúng 1 lần!
    idem_mix = f"{RUN_TAG}-ret-mix-ok"
    mix_payload = {
        "idempotency_key": idem_mix,
        "cskh_order_id": oid_mix,
        "return_request_id": f"RMA-{RUN_TAG}-01",
        "original_delivery_note": dn_mix,
        "inspection_verified": True,
        "return_lines": [
            {"item_code": sku_mix, "qty": 1, "quality_status": "good"},
            {"item_code": sku_mix, "qty": 1, "quality_status": "damaged"},
        ],
    }
    bar_m = threading.Barrier(2)
    out_m: list[Any] = [None, None]

    def _do_mix(slot: int) -> None:
        bar_m.wait(timeout=15)
        st, b, _ = _rpc(api, "return_goods_atomic", mix_payload)
        out_m[slot] = (st, b)

    with ThreadPoolExecutor(max_workers=2) as pool:
        pool.submit(_do_mix, 0)
        pool.submit(_do_mix, 1)

    assert out_m[0][0] == 200 and out_m[1][0] == 200
    assert out_m[0][1]["return_delivery_note"] == out_m[1][1]["return_delivery_note"]
    assert out_m[0][1]["refund_status"] == "NOT_REFUNDED_YET" and out_m[0][1]["refund_auto_marked"] is False
    assert sum(1 for _, b in out_m if b.get("idempotent_replay") is True) == 1

    # Kiểm chứng AC-8 / INV-11: WH_MAIN tăng từ 3 -> 4 (sellable=True), WH_DAMAGED có actual=1 nhưng available_for_sale=0!
    _, s_main, _ = _rpc(api, "get_sellable_stock", {"item_code": sku_mix, "warehouse": wh_main}, use_get=True)
    _, s_dmg, _ = _rpc(api, "get_sellable_stock", {"item_code": sku_mix, "warehouse": wh_damaged}, use_get=True)
    assert s_main["actual_qty"] == 4.0 and s_main["available_for_sale"] == 4.0 and s_main["sellable"] is True
    assert s_dmg["actual_qty"] == 1.0
    assert s_dmg["available_for_sale"] == 0.0 and s_dmg["sellable"] is False
    assert s_dmg["stock_state"] == "DAMAGED_WAREHOUSE_NOT_SELLABLE"

    # Cấm chuyển hàng từ WH_DAMAGED ngược sang WH_MAIN qua post_stock_entry_atomic
    st_tr_blk, r_tr_blk, _ = _rpc(
        api,
        "post_stock_entry_atomic",
        {
            "idempotency_key": f"{RUN_TAG}-blk-dmg-to-main",
            "stock_entry_type": "Material Transfer",
            "items": [{"item_code": sku_mix, "s_warehouse": wh_damaged, "t_warehouse": wh_main, "qty": 1}],
        },
    )
    assert st_tr_blk == 422 and r_tr_blk["error_code"] == "DAMAGED_TO_SELLABLE_TRANSFER_FORBIDDEN"

    # 3. TD-01 + OPEN-07: Đơn 3 sp * 100.000đ giảm 10.000đ = 290.000đ (orig_rate = 96666.666667) -> trả 1 sp + trả 2 sp
    sku_part = f"{RUN_TAG}-RET-PART"
    _create_sku_and_stock(api, sku_part, warehouse=wh_main, initial_qty=5, price_vnd=100000)
    oid_part = f"{RUN_TAG}-ORD-RETPART"
    so_part = _setup_precondition_sales_order(
        customer=cust,
        cskh_order_id=oid_part,
        items=[
            {
                "item_code": sku_part,
                "warehouse": wh_main,
                "qty": 3,
                "price_list_rate_vnd": 100000,
                "line_discount_vnd": 10000,
            }
        ],
    )
    assert so_part["ok"] is True and so_part["grand_total"] == 290000.0
    _, del_part, _ = _rpc(
        api, "deliver_order_atomic", {"idempotency_key": f"{RUN_TAG}-dpart", "cskh_order_id": oid_part}
    )
    dn_part = del_part["delivery_note"]
    assert del_part["dn_grand_total"] == 290000.0

    # Đợt 1: trả 1 sp đạt -> 96.667đ nguyên VND, bảo toàn orig_rate = 96666.666667 trên Return DN
    st_p1, r_p1, _ = _rpc(
        api,
        "return_goods_atomic",
        {
            "idempotency_key": f"{RUN_TAG}-rp1",
            "cskh_order_id": oid_part,
            "original_delivery_note": dn_part,
            "inspection_verified": True,
            "return_lines": [{"item_code": sku_part, "qty": 1, "target_warehouse": wh_main}],
        },
    )
    assert st_p1 == 200 and r_p1["suggested_refund_vnd"] == 96667
    assert abs(r_p1["lines"][0]["rate"] - 96666.666667) < 1e-6
    assert r_p1["return_grand_total"] == -96666.67
    assert r_p1["refund_status"] == "NOT_REFUNDED_YET"

    # Đợt 2: trả 2 sp hỏng còn lại -> 193.333đ nguyên VND (96.667 + 193.333 = 290.000đ khớp 0đ!)
    st_p2, r_p2, _ = _rpc(
        api,
        "return_goods_atomic",
        {
            "idempotency_key": f"{RUN_TAG}-rp2",
            "cskh_order_id": oid_part,
            "original_delivery_note": dn_part,
            "inspection_verified": True,
            "return_lines": [{"item_code": sku_part, "qty": 2, "target_warehouse": wh_damaged}],
        },
    )
    assert st_p2 == 200 and r_p2["suggested_refund_vnd"] == 193333
    assert r_p1["suggested_refund_vnd"] + r_p2["suggested_refund_vnd"] == 290000
    assert round(r_p1["return_grand_total"] + r_p2["return_grand_total"], 2) == -290000.0

    # Đợt 3: cố trả thêm 1 sp vượt số lượng đã giao -> 422 OVER_RETURN_QTY
    st_p3, r_p3, _ = _rpc(
        api,
        "return_goods_atomic",
        {
            "idempotency_key": f"{RUN_TAG}-rp3",
            "cskh_order_id": oid_part,
            "original_delivery_note": dn_part,
            "inspection_verified": True,
            "return_lines": [{"item_code": sku_part, "qty": 1, "target_warehouse": wh_main}],
        },
    )
    assert st_p3 == 422 and r_p3["error_code"] == "OVER_RETURN_QTY"

    # 4. TI-F05 RACE TRỌNG YẾU: 2 KEY KHÁC NHAU đua trả 1 đơn vị đã giao về 2 KHO KHÁC NHAU (WH_MAIN vs WH_DAMAGED)
    sku_rc = f"{RUN_TAG}-RET-RACE"
    _create_sku_and_stock(api, sku_rc, warehouse=wh_main, initial_qty=5, price_vnd=100000)
    oid_rc = f"{RUN_TAG}-ORD-RETRACE"
    _setup_precondition_sales_order(
        customer=cust,
        cskh_order_id=oid_rc,
        items=[{"item_code": sku_rc, "warehouse": wh_main, "qty": 1, "price_list_rate_vnd": 100000}],
    )
    _, del_rc, _ = _rpc(
        api, "deliver_order_atomic", {"idempotency_key": f"{RUN_TAG}-drc", "cskh_order_id": oid_rc}
    )
    dn_rc = del_rc["delivery_note"]
    pre_main_rc = _db_inspect_sku(sku_rc, wh_main)["bin"]["actual_qty"]
    pre_dmg_rc = (_db_inspect_sku(sku_rc, wh_damaged)["bin"] or {}).get("actual_qty", 0.0)

    bar_rc = threading.Barrier(2)
    out_rc: list[Any] = [None, None]

    def _race_ret(slot: int, target_wh: str) -> None:
        bar_rc.wait(timeout=15)
        st, b, _ = _rpc(
            api,
            "return_goods_atomic",
            {
                "idempotency_key": f"{RUN_TAG}-rrc-{slot}",
                "cskh_order_id": oid_rc,
                "original_delivery_note": dn_rc,
                "inspection_verified": True,
                "return_lines": [{"item_code": sku_rc, "qty": 1, "target_warehouse": target_wh}],
            },
        )
        out_rc[slot] = (st, b)

    with ThreadPoolExecutor(max_workers=2) as pool:
        pool.submit(_race_ret, 0, wh_main)
        pool.submit(_race_ret, 1, wh_damaged)

    assert sum(1 for st, b in out_rc if st == 200 and b.get("ok") is True) == 1
    assert sum(1 for st, b in out_rc if st == 422 and b.get("error_code") == "OVER_RETURN_QTY") == 1
    post_main_rc = _db_inspect_sku(sku_rc, wh_main)["bin"]["actual_qty"]
    post_dmg_rc = (_db_inspect_sku(sku_rc, wh_damaged)["bin"] or {}).get("actual_qty", 0.0)
    assert (post_main_rc - pre_main_rc) + (post_dmg_rc - pre_dmg_rc) == 1.0


def test_07_stocktake_reconciliation_durable_hold_409_and_controlled_release(env_ctx: dict[str, Any]) -> None:
    """AC-9, AC-10 (OPEN-04, TI-F06, TK-06, INV-14): 3 nhánh kiểm kê, Stock Hold bền vững sau 409 & gỡ Hold có kiểm soát."""
    api = env_ctx["clients"]["api"]
    wh_main = env_ctx["wh_main"]
    cust = env_ctx["customer"]

    # Nhánh A: SRE == 0 -> Stock Reconciliation chuẩn ERPNext
    sku_a = f"{RUN_TAG}-ST-NOSRE"
    _create_sku_and_stock(api, sku_a, warehouse=wh_main, initial_qty=5)
    st_a, r_a, _ = _rpc(
        api,
        "reconcile_stock_controlled",
        {"idempotency_key": f"{RUN_TAG}-sta", "item_code": sku_a, "warehouse": wh_main, "counted_qty": 8},
    )
    assert st_a == 200 and r_a["ok"] is True and r_a["branch"] == "stock_reconciliation_native"
    assert _db_inspect_sku(sku_a, wh_main)["bin"]["actual_qty"] == 8.0

    # Nhánh B: SRE == 2, counted_qty == 3 >= 2 -> Stock Entry bù chênh lệch (-2), giữ nguyên SRE == 2
    sku_b = f"{RUN_TAG}-ST-SUFSRE"
    _create_sku_and_stock(api, sku_b, warehouse=wh_main, initial_qty=5)
    _setup_precondition_sales_order(
        customer=cust,
        cskh_order_id=f"{RUN_TAG}-ORD-STB",
        items=[{"item_code": sku_b, "warehouse": wh_main, "qty": 2}],
    )
    st_b, r_b, _ = _rpc(
        api,
        "reconcile_stock_controlled",
        {"idempotency_key": f"{RUN_TAG}-stb", "item_code": sku_b, "warehouse": wh_main, "counted_qty": 3},
    )
    assert st_b == 200 and r_b["ok"] is True and r_b["branch"] == "stock_entry_compensating_delta"
    snap_b = _db_inspect_sku(sku_b, wh_main)
    assert snap_b["bin"]["actual_qty"] == 3.0 and snap_b["active_sre_sum"] == 2.0

    # Nhánh C: actual=5, reserved=3 (2 đơn O1=2, O2=1), counted_qty=1 < 3 -> HTTP 409 NHƯNG COMMIT bền vững Event + Hold!
    sku_c = f"{RUN_TAG}-ST-SHORT"
    _create_sku_and_stock(api, sku_c, warehouse=wh_main, initial_qty=5)
    oid_c1 = f"{RUN_TAG}-ORD-STC1"
    oid_c2 = f"{RUN_TAG}-ORD-STC2"
    so_c1 = _setup_precondition_sales_order(
        customer=cust, cskh_order_id=oid_c1, items=[{"item_code": sku_c, "warehouse": wh_main, "qty": 2}]
    )
    so_c2 = _setup_precondition_sales_order(
        customer=cust, cskh_order_id=oid_c2, items=[{"item_code": sku_c, "warehouse": wh_main, "qty": 1}]
    )
    assert so_c1["ok"] is True and so_c2["ok"] is True

    idem_short = f"{RUN_TAG}-st-short-key"
    st_c, r_c, _ = _rpc(
        api,
        "reconcile_stock_controlled",
        {
            "idempotency_key": idem_short,
            "item_code": sku_c,
            "warehouse": wh_main,
            "counted_qty": 1,
            "cskh_actor": "kho_minh",
        },
    )
    assert st_c == 409
    assert r_c["error_code"] == "STOCKTAKE_BELOW_RESERVED_HOLD_APPLIED"
    # Phân biệt tường minh 409 có commit bền vững vs 409 bị rollback
    assert r_c["tx_committed"] is True and r_c["tx_rolled_back"] is False
    assert r_c["hold_active"] is True and r_c["orders_auto_cancelled"] is False
    affected_so_names = {row["sales_order"] for row in r_c["affected_sales_orders"]}
    assert {so_c1["sales_order"], so_c2["sales_order"]} <= affected_so_names

    # Đối chứng trực tiếp với 409 xung đột payload bị rollback
    st_mis, r_mis, _ = _rpc(
        api,
        "reconcile_stock_controlled",
        {
            "idempotency_key": idem_short,
            "item_code": sku_c,
            "warehouse": wh_main,
            "counted_qty": 2,
            "cskh_actor": "kho_minh",
        },
    )
    assert st_mis == 409 and r_mis["error_code"] == "IDEMPOTENCY_PAYLOAD_MISMATCH"
    assert r_mis["tx_committed"] is False and r_mis["tx_rolled_back"] is True

    # Gửi lại đúng key + đúng payload -> HTTP 409 replay, KHÔNG sinh thêm CSKH Stock Discrepancy Event trùng!
    st_rep, r_rep, _ = _rpc(
        api,
        "reconcile_stock_controlled",
        {
            "idempotency_key": idem_short,
            "item_code": sku_c,
            "warehouse": wh_main,
            "counted_qty": 1,
            "cskh_actor": "kho_minh",
        },
    )
    assert st_rep == 409 and r_rep["idempotent_replay"] is True and r_rep["event_name"] == r_c["event_name"]

    snap_short = _db_inspect_sku(sku_c, wh_main)
    assert snap_short["hold"] is not None and snap_short["hold"]["status"] == "ACTIVE"
    assert len(snap_short["events"]) == 1
    assert snap_short["bin"]["actual_qty"] == 5.0 and snap_short["active_sre_sum"] == 3.0  # Không tự hủy đơn!

    # Khi đang ACTIVE Stock Hold: get_sellable_stock trả ON_STOCK_HOLD (available=0), xuất kho thường & đơn mới bị chặn!
    _, s_held, _ = _rpc(api, "get_sellable_stock", {"item_code": sku_c, "warehouse": wh_main}, use_get=True)
    assert s_held["hold_active"] is True and s_held["available_for_sale"] == 0.0 and s_held["sellable"] is False
    assert s_held["stock_state"] == "ON_STOCK_HOLD" and s_held["hold_event_name"] == r_c["event_name"]

    st_out_blk, r_out_blk, _ = _rpc(
        api,
        "post_stock_entry_atomic",
        {
            "idempotency_key": f"{RUN_TAG}-out-while-held",
            "stock_entry_type": "Material Issue",
            "items": [{"item_code": sku_c, "s_warehouse": wh_main, "qty": 1}],
        },
    )
    assert st_out_blk == 409 and r_out_blk["error_code"] == "SKU_ON_STOCK_DISCREPANCY_HOLD"

    new_so_while_held = _setup_precondition_sales_order(
        customer=cust,
        cskh_order_id=f"{RUN_TAG}-ORD-WHILE-HELD",
        items=[{"item_code": sku_c, "warehouse": wh_main, "qty": 1}],
    )
    assert new_so_while_held["ok"] is False and new_so_while_held["error_code"] == "SKU_ON_STOCK_DISCREPANCY_HOLD"

    # Thử gỡ Hold thiếu ghi chú kiểm toán -> 422; thử gỡ Hold sớm khi chưa xử lý thiếu tồn -> 409!
    st_nonote, r_nonote, _ = _rpc(
        api,
        "release_stock_hold_controlled",
        {"item_code": sku_c, "warehouse": wh_main, "verified_counted_qty": 1, "release_note": ""},
    )
    assert st_nonote == 422 and r_nonote["error_code"] == "RELEASE_AUDIT_NOTE_REQUIRED"

    st_prem1, r_prem1, _ = _rpc(
        api,
        "release_stock_hold_controlled",
        {
            "item_code": sku_c,
            "warehouse": wh_main,
            "verified_counted_qty": 1,
            "release_note": "Thử gỡ sớm khi chưa hủy đơn",
        },
    )
    assert st_prem1 == 409 and r_prem1["error_code"] == "HOLD_RELEASE_INVARIANT_NOT_RESTORED"

    # Nhân viên chủ động hủy đơn O1 (qty=2) -> active_sre giảm về 1 (đơn O2 qty=1 vẫn giữ nguyên);
    # nhưng chưa điều chỉnh actual_qty (5 -> 1) thì vẫn bị chặn gỡ Hold!
    cx_res = _cancel_precondition_sales_order(oid_c1, so_c1["sales_order"])
    assert cx_res["ok"] is True

    st_prem2, r_prem2, _ = _rpc(
        api,
        "release_stock_hold_controlled",
        {
            "item_code": sku_c,
            "warehouse": wh_main,
            "verified_counted_qty": 1,
            "release_note": "Thử gỡ trước khi điều chỉnh sổ kho",
        },
    )
    assert st_prem2 == 409 and r_prem2["error_code"] == "HOLD_RELEASE_INVARIANT_NOT_RESTORED"

    # Điều chỉnh kho qua reconcile_stock_controlled (counted=1 >= active_sre=1) -> thành công, sau đó gỡ Hold thành công!
    st_adj, r_adj, _ = _rpc(
        api,
        "reconcile_stock_controlled",
        {"idempotency_key": f"{RUN_TAG}-st-adj", "item_code": sku_c, "warehouse": wh_main, "counted_qty": 1},
    )
    assert st_adj == 200 and r_adj["ok"] is True

    idem_rel = f"{RUN_TAG}-rel-hold-ok"
    st_rel, r_rel, _ = _rpc(
        api,
        "release_stock_hold_controlled",
        {
            "idempotency_key": idem_rel,
            "item_code": sku_c,
            "warehouse": wh_main,
            "verified_counted_qty": 1,
            "cskh_actor": "quanly_lan",
            "release_note": "Đã liên hệ khách hủy đơn STC1 và điều chỉnh khớp kiểm kê thực tế = 1.",
        },
    )
    assert st_rel == 200 and r_rel["ok"] is True and r_rel["hold_status"] == "RELEASED"

    # Replay idempotency cho release_stock_hold_controlled
    st_rel_rep, r_rel_rep, _ = _rpc(
        api,
        "release_stock_hold_controlled",
        {
            "idempotency_key": idem_rel,
            "item_code": sku_c,
            "warehouse": wh_main,
            "verified_counted_qty": 1,
            "cskh_actor": "quanly_lan",
            "release_note": "Đã liên hệ khách hủy đơn STC1 và điều chỉnh khớp kiểm kê thực tế = 1.",
        },
    )
    assert st_rel_rep == 200 and r_rel_rep["idempotent_replay"] is True

    snap_final = _db_inspect_sku(sku_c, wh_main)
    assert snap_final["hold"]["status"] == "RELEASED"
    assert "quanly_lan" in (snap_final["hold"]["released_by"] or "")
    assert snap_final["hold"]["released_at"] is not None
    assert "STC1" in (snap_final["hold"]["release_note"] or "")
    assert snap_final["bin"]["actual_qty"] == 1.0 and snap_final["active_sre_sum"] == 1.0


def test_08_reconcile_bin_vs_sle_sre_zero_drift_and_gate0_untouched(env_ctx: dict[str, Any]) -> None:
    """AC-11, AC-13: Đối soát toàn bộ SKU của đợt chạy đạt 0 lệch Bin/SLE/SRE và bảo toàn nguyên vẹn bảng Gate0."""
    api = env_ctx["clients"]["api"]

    st_rec, r_rec, _ = _rpc(api, "reconcile_bin_vs_sle_sre", {"item_prefix": RUN_TAG}, use_get=True)
    assert st_rec == 200 and r_rec["ok"] is True
    assert r_rec["checked_bins"] >= 20
    assert r_rec["bin_drifts"] == [], f"Phát hiện lệch Bin vs SLE/SRE: {r_rec['bin_drifts']}"
    assert r_rec["negative_stock_bins"] == []
    assert r_rec["oversold_bins"] == []
    assert r_rec["policy_drifts"] == []

    # Xác minh 6 bảng tabGate0* không bị xóa và không phát sinh bất kỳ bản ghi mới nào từ cskh_commerce
    gate0_after = container_python(
        """
import json, os, frappe
os.chdir("/home/frappe/frappe-bench/sites")
frappe.init(site="poc.kiemthu.local"); frappe.connect()
try:
    counts = {
        t[0]: int(frappe.db.sql(f"SELECT COUNT(*) FROM `{t[0]}`")[0][0])
        for t in frappe.db.sql("SHOW TABLES LIKE 'tabGate0%%'")
    }
    print(json.dumps({"counts": counts}))
finally:
    frappe.destroy()
"""
    )["counts"]
    assert gate0_after == env_ctx["gate0_counts_before"], (
        f"Bảng dữ liệu Gate 0 bị thay đổi ngoài ý muốn: before={env_ctx['gate0_counts_before']} != after={gate0_after}"
    )
