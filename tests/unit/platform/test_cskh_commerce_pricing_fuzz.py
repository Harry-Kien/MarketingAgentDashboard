"""Bộ kiểm thử Khuyến mãi (`KM-01..04`), Sổ cái Voucher (`PG0-03`) và Fuzz Tiền tệ VND (`PG0-06` >= 100 ca) cho WP-PE-03.

Kiểm chứng trực tiếp trên `cskh_commerce` tại `erpnext-kiemthu:8081` (`poc.kiemthu.local`, đi qua chốt
cô lập 5 lớp `assert_poc_isolation`, 0 chạm `nexterp:8080` và `marketing_agent`):
1. CRUD chính sách khuyến mãi phạm vi Must (`KM-01..04`): thời gian hiệu lực, điều kiện SKU/nhóm SP/SL/giá trị đơn,
   quy ước `0 = không giới hạn`, chặn sửa `used_count` trực tiếp, chặn giảm `max_total_uses < used_count`,
   chặn mở rộng ngoài phạm vi Must (`shipping`/freeship, combo).
2. Báo giá `quote_order` stateless (`INV-01`): 0 giữ hàng, 0 trừ lượt voucher, chọn tối đa 1 ưu đãi theo `OPEN-01`/`DA-02`
   (lợi ích VND cao nhất -> `priority ASC` -> `policy_code ASC`), chặn giá/giảm giá hoặc boolean xác nhận do client/AI tự truyền.
3. Sổ cái `CSKH Coupon Usage` & hợp đồng đồng bộ nhóm nhận diện Customer 360 (`PG0-03` merge/unmerge bảo toàn
   `original_cskh_contact_id`), phát hiện sai lệch `used_count` không clamp che giấu (`INV-05`).
4. `PG0-06` Property / Fuzz Test (`145` tổ hợp = `120` tổ hợp thuật toán tất định + `25` tổ hợp giao dịch chứng từ sống
   `Quote -> Sales Order -> Delivery Note -> Return Delivery Note` trên ERPNext): sai lệch `0đ` tuyệt đối,
   `0đ` rò rỉ sang SKU không đủ điều kiện, bảo toàn `orig_rate` 6dp (`TD-01`) và phân biệt `suggested_refund_vnd`
   với `refund_status = 'NOT_REFUNDED_YET'`.
"""
from __future__ import annotations

import json
import os
import random
import sys
import time
from datetime import datetime, timedelta, timezone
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

# UTC+7 cố định: máy Windows không có tzdata (xem test_khong_dung_zoneinfo)
VN_TZ = timezone(timedelta(hours=7))


def _now_vn() -> datetime:
    return datetime.now(VN_TZ).replace(tzinfo=None)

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
RUN_TAG = f"WPPE03F-{int(time.time()) % 100000}"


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
    price_vnd: int,
    initial_qty: int = 200,
    item_group: str = "All Item Groups",
) -> None:
    st_it, _, _ = api.create_doc(
        "Item",
        {
            "item_code": sku,
            "item_name": f"SP Fuzz {sku}",
            "item_group": item_group,
            "stock_uom": "Nos",
            "is_stock_item": 1,
            "is_sales_item": 1,
            "disabled": 0,
        },
    )
    assert st_it in (200, 201), f"Tạo SKU {sku} thất bại: {st_it}"
    st_pr, pr_body = _call(
        api,
        "cskh_commerce.api.set_item_price_atomic",
        {"item_code": sku, "price_list": PL_RETAIL, "price_list_rate": price_vnd, "currency": "VND"},
    )
    assert st_pr == 200 and pr_body["ok"] is True
    if initial_qty > 0:
        st_se, se_body = _call(
            api,
            "cskh_commerce.inventory_rpc.post_stock_entry_atomic",
            {
                "idempotency_key": f"seed-{sku}",
                "stock_entry_type": "Material Receipt",
                "company": COMPANY,
                "items": [{"item_code": sku, "t_warehouse": warehouse, "qty": initial_qty, "basic_rate": 30000}],
            },
        )
        assert st_se == 200 and se_body["ok"] is True


@pytest.fixture(scope="module")
def fuzz_ctx() -> dict[str, Any]:
    _require_live_kiemthu()
    tokens = json.loads(CSKH_TOKEN_FILE.read_text(encoding="utf-8"))
    api = ErpPocClient(tokens[API_EMAIL]["api_key"], tokens[API_EMAIL]["api_secret"])

    st_hc, hc = _call(api, "cskh_commerce.api.health_check", use_get=True)
    assert st_hc == 200 and hc["ok"] is True
    wh_main = hc["warehouses"]["WH_MAIN"]
    wh_damaged = hc["warehouses"]["WH_DAMAGED"]

    # Tạm tắt các auto policy cũ (nếu có) và khởi tạo nhóm sản phẩm con phục vụ test KM-03 theo danh mục
    setup_info = container_python(
        r"""
import json, os, frappe
os.chdir("/home/frappe/frappe-bench/sites")
frappe.init(site="poc.kiemthu.local"); frappe.connect()
frappe.set_user("Administrator")
try:
    frappe.db.sql("UPDATE `tabCSKH Promotion Policy` SET enabled = 0, status = 'paused' WHERE policy_type = 'auto' AND enabled = 1")
    cat_name = "CSKH Skincare Serum"
    if not frappe.db.exists("Item Group", cat_name):
        ig = frappe.new_doc("Item Group")
        ig.item_group_name = cat_name
        ig.parent_item_group = "All Item Groups"
        ig.is_group = 0
        ig.insert(ignore_permissions=True)
    cust_name = "WPPE03 Fuzz Customer"
    cust = frappe.db.get_value("Customer", {"customer_name": cust_name}, "name")
    if not cust:
        c = frappe.new_doc("Customer")
        c.customer_name = cust_name
        c.customer_type = "Individual"
        c.customer_group = frappe.db.get_value("Customer Group", {"is_group": 0}, "name") or "Individual"
        c.territory = frappe.db.get_value("Territory", {"is_group": 0}, "name") or "All Territories"
        c.insert(ignore_permissions=True)
        cust = c.name
    frappe.db.commit()
    print(json.dumps({"category": cat_name, "customer": cust}))
finally:
    frappe.destroy()
"""
    )
    return {
        "api": api,
        "wh_main": wh_main,
        "wh_damaged": wh_damaged,
        "category": setup_info["category"],
        "customer": setup_info["customer"],
    }


def test_01_promo_policy_crud_validations_and_must_scope_guards(fuzz_ctx: dict[str, Any]) -> None:
    """Kiểm tra CRUD chính sách KM-01..04, chặn sửa used_count, chặn giảm max_total_uses < used_count, chặn ngoài Must."""
    api = fuzz_ctx["api"]
    wh_main = fuzz_ctx["wh_main"]
    cust = fuzz_ctx["customer"]

    sku = f"{RUN_TAG}-POL-SKU"
    _create_sku(api, sku, warehouse=wh_main, price_vnd=120000, initial_qty=20)

    # 1. Chặn phạm vi ngoài Must (shipping/freeship) và chặn truyền trực tiếp used_count
    st_ship, r_ship = _call(
        api,
        "cskh_commerce.promo_rpc.create_promotion_policy",
        {
            "idempotency_key": f"{RUN_TAG}-ship-blk",
            "policy_code": f"{RUN_TAG}-POL-SHIP",
            "title": "Freeship Ngoài Must",
            "policy_type": "voucher",
            "voucher_code": f"SHIP-{RUN_TAG}",
            "discount_scope": "shipping",
            "discount_type": "fixed",
            "discount_value": 15000,
        },
    )
    assert st_ship == 422 and r_ship["error_code"] == "UNSUPPORTED_PROMO_SCOPE_MUST_ONLY"

    st_uc, r_uc = _call(
        api,
        "cskh_commerce.promo_rpc.create_promotion_policy",
        {
            "idempotency_key": f"{RUN_TAG}-uc-blk",
            "policy_code": f"{RUN_TAG}-POL-UC",
            "title": "Cố sửa used_count",
            "policy_type": "voucher",
            "voucher_code": f"UC-{RUN_TAG}",
            "discount_scope": "order",
            "discount_type": "fixed",
            "discount_value": 10000,
            "used_count": 5,
        },
    )
    assert st_uc == 422 and r_uc["error_code"] == "DIRECT_USED_COUNT_EDIT_FORBIDDEN"

    # 2. Chặn thời gian hiệu lực không hợp lệ (valid_upto <= valid_from) và % > 100
    st_bad_win, r_bad_win = _call(
        api,
        "cskh_commerce.promo_rpc.create_promotion_policy",
        {
            "idempotency_key": f"{RUN_TAG}-win-blk",
            "policy_code": f"{RUN_TAG}-POL-WIN",
            "title": "Sai cửa sổ thời gian",
            "policy_type": "auto",
            "discount_scope": "order",
            "discount_type": "percent",
            "discount_value": 10,
            "valid_from": "2026-12-20 10:00:00",
            "valid_upto": "2026-12-10 10:00:00",
        },
    )
    assert st_bad_win == 422 and r_bad_win["error_code"] == "INVALID_VALIDITY_WINDOW"

    # 3. Tạo hợp lệ voucher giới hạn 3 lượt tổng, tiêu thụ 2 lượt, sau đó thử giảm max_total_uses xuống 1 -> 409!
    pol_code = f"{RUN_TAG}-POL-LIM"
    vc = f"LIM-{RUN_TAG}"
    st_cr, r_cr = _call(
        api,
        "cskh_commerce.promo_rpc.create_promotion_policy",
        {
            "idempotency_key": f"{RUN_TAG}-cr-lim",
            "policy_code": pol_code,
            "title": "Voucher Giới Hạn 3",
            "policy_type": "voucher",
            "voucher_code": vc,
            "discount_scope": "order",
            "discount_type": "fixed",
            "discount_value": 15000,
            "max_total_uses": 3,
            "max_per_customer": 2,
        },
    )
    assert st_cr == 200 and r_cr["ok"] is True

    for idx in (1, 2):
        st_cf, r_cf = _call(
            api,
            "cskh_commerce.order_rpc.confirm_sales_order_atomic",
            {
                "idempotency_key": f"{RUN_TAG}-cf-lim-{idx}",
                "cskh_order_id": f"{RUN_TAG}-ORD-LIM-{idx}",
                "cskh_contact_id": f"contact-lim-{idx}",
                "customer": cust,
                "price_list": PL_RETAIL,
                "items": [{"item_code": sku, "warehouse": wh_main, "qty": 1}],
                "voucher_code": vc,
            },
        )
        assert st_cf == 200 and r_cf["ok"] is True

    # Không được giảm max_total_uses = 1 < used_count = 2
    st_low, r_low = _call(
        api,
        "cskh_commerce.promo_rpc.update_promotion_policy",
        {
            "idempotency_key": f"{RUN_TAG}-upd-low",
            "policy_code": pol_code,
            "max_total_uses": 1,
            "max_per_customer": 1,
        },
    )
    assert st_low == 409 and r_low["error_code"] == "MAX_TOTAL_USES_BELOW_USED_COUNT"

    # Cho phép đặt max_total_uses = 0 (quy ước không giới hạn) mà vẫn giữ nguyên used_count = 2!
    st_unl, r_unl = _call(
        api,
        "cskh_commerce.promo_rpc.update_promotion_policy",
        {
            "idempotency_key": f"{RUN_TAG}-upd-unl",
            "policy_code": pol_code,
            "max_total_uses": 0,
        },
    )
    assert st_unl == 200 and r_unl["policy"]["max_total_uses"] == 0 and r_unl["policy"]["used_count"] == 2

    # Bật/tắt chính sách và kiểm tra list/get
    st_pause, r_pause = _call(
        api,
        "cskh_commerce.promo_rpc.set_promotion_policy_status",
        {"idempotency_key": f"{RUN_TAG}-pause-lim", "policy_code": pol_code, "status": "paused"},
    )
    assert st_pause == 200 and r_pause["enabled"] == 0 and r_pause["status"] == "paused"

    st_q_paused, r_q_paused = _call(
        api,
        "cskh_commerce.order_rpc.quote_order",
        {
            "cskh_contact_id": "contact-lim-3",
            "price_list": PL_RETAIL,
            "items": [{"item_code": sku, "warehouse": wh_main, "qty": 1}],
            "voucher_code": vc,
        },
    )
    assert st_q_paused == 409 and r_q_paused["error_code"] == "POLICY_DISABLED"

    st_ls, r_ls = _call(api, "cskh_commerce.promo_rpc.list_promotion_policies", {"policy_prefix": RUN_TAG}, use_get=True)
    assert st_ls == 200 and r_ls["count"] >= 1


def test_02_km01_to_km04_open01_tiebreak_stateless_quote_and_untrusted_client_block(fuzz_ctx: dict[str, Any]) -> None:
    """Kiểm tra đủ KM-01..04, thời gian hiệu lực, OPEN-01/DA-02 tie-break, INV-01 stateless quote & chặn giá từ client."""
    api = fuzz_ctx["api"]
    wh_main = fuzz_ctx["wh_main"]
    cat = fuzz_ctx["category"]

    sku_serum = f"{RUN_TAG}-SERUM"
    sku_toner = f"{RUN_TAG}-TONER"
    _create_sku(api, sku_serum, warehouse=wh_main, price_vnd=200000, initial_qty=50, item_group=cat)
    _create_sku(api, sku_toner, warehouse=wh_main, price_vnd=100000, initial_qty=50, item_group="All Item Groups")

    # 1. Chặn client/AI tự truyền giá hoặc số tiền giảm hoặc boolean xác nhận
    st_cli1, r_cli1 = _call(
        api,
        "cskh_commerce.order_rpc.quote_order",
        {
            "cskh_contact_id": "c-untrusted",
            "price_list": PL_RETAIL,
            "override_discount_vnd": 50000,
            "items": [{"item_code": sku_serum, "warehouse": wh_main, "qty": 1}],
        },
    )
    assert st_cli1 == 422 and r_cli1["error_code"] == "CLIENT_AUTHORITATIVE_PRICE_OR_DISCOUNT_REJECTED"

    st_cli2, r_cli2 = _call(
        api,
        "cskh_commerce.order_rpc.quote_order",
        {
            "cskh_contact_id": "c-untrusted",
            "price_list": PL_RETAIL,
            "items": [{"item_code": sku_serum, "warehouse": wh_main, "qty": 1, "rate": 1000}],
        },
    )
    assert st_cli2 == 422 and r_cli2["error_code"] == "CLIENT_AUTHORITATIVE_PRICE_OR_DISCOUNT_REJECTED"

    st_cli3, r_cli3 = _call(
        api,
        "cskh_commerce.order_rpc.quote_order",
        {
            "cskh_contact_id": "c-untrusted",
            "price_list": PL_RETAIL,
            "ai_confirmed": True,
            "items": [{"item_code": sku_serum, "warehouse": wh_main, "qty": 1}],
        },
    )
    assert st_cli3 == 422 and r_cli3["error_code"] == "UNTRUSTED_CLIENT_CONFIRMATION_BOOLEAN"

    # 2. KM-03 (category scope + percent KM-01 có trần + min_item_qty=2) — chỉ giảm trên nhóm Serum, 0 rò rỉ sang Toner!
    vc_cat = f"CAT15-{RUN_TAG}"
    _call(
        api,
        "cskh_commerce.promo_rpc.create_promotion_policy",
        {
            "idempotency_key": f"{RUN_TAG}-cr-cat",
            "policy_code": f"{RUN_TAG}-POL-CAT",
            "title": "Giảm 15% nhóm Serum tối đa 45k khi mua >=2",
            "policy_type": "voucher",
            "voucher_code": vc_cat,
            "discount_scope": "category",
            "discount_type": "percent",
            "discount_value": 15,
            "max_discount_vnd": 45000,
            "min_item_qty": 2,
            "applicable_categories": [cat],
        },
    )
    # Mua 1 Serum -> chưa đạt min_item_qty=2 -> 409 PROMO_MIN_QTY_NOT_MET
    st_mq, r_mq = _call(
        api,
        "cskh_commerce.order_rpc.quote_order",
        {
            "cskh_contact_id": "c-cat",
            "price_list": PL_RETAIL,
            "items": [{"item_code": sku_serum, "warehouse": wh_main, "qty": 1}],
            "voucher_code": vc_cat,
        },
    )
    assert st_mq == 409 and r_mq["error_code"] == "PROMO_MIN_QTY_NOT_MET"

    # Mua 2 Serum (400k -> 15% = 60k, kẹp trần 45k) + 1 Toner (100k, không thuộc nhóm Serum -> giảm 0đ!)
    st_qcat, r_qcat = _call(
        api,
        "cskh_commerce.order_rpc.quote_order",
        {
            "cskh_contact_id": "c-cat",
            "price_list": PL_RETAIL,
            "items": [
                {"item_code": sku_serum, "warehouse": wh_main, "qty": 2},
                {"item_code": sku_toner, "warehouse": wh_main, "qty": 1},
            ],
            "voucher_code": vc_cat,
        },
    )
    assert st_qcat == 200 and r_qcat["ok"] is True
    qcat = r_qcat["quote"]
    by_sku = {r["item_code"]: r for r in qcat["items"]}
    assert qcat["promo_discount_vnd"] == 45000 and qcat["goods_net_total_vnd"] == 455000
    assert by_sku[sku_serum]["line_discount_vnd"] == 45000 and by_sku[sku_serum]["net_line_total_vnd"] == 355000
    assert by_sku[sku_toner]["line_discount_vnd"] == 0 and by_sku[sku_toner]["net_line_total_vnd"] == 100000

    # INV-01: Gọi quote_order KHÔNG giữ hàng và KHÔNG tiêu thụ lượt voucher!
    _, pol_det = _call(api, "cskh_commerce.promo_rpc.get_promotion_policy", {"policy_code": f"{RUN_TAG}-POL-CAT"}, use_get=True)
    _, stk_det = _call(api, "cskh_commerce.inventory_rpc.get_sellable_stock", {"item_code": sku_serum}, use_get=True)
    assert pol_det["policy"]["used_count"] == 0 and pol_det["policy"]["active_usages_count"] == 0
    assert stk_det["reserved_stock"] == 0.0

    # 3. Thời gian hiệu lực (chưa bắt đầu / đã hết hạn)
    now_dt = _now_vn()
    vc_fut = f"FUT-{RUN_TAG}"
    vc_exp = f"EXP-{RUN_TAG}"
    _call(
        api,
        "cskh_commerce.promo_rpc.create_promotion_policy",
        {
            "idempotency_key": f"{RUN_TAG}-cr-fut",
            "policy_code": f"{RUN_TAG}-POL-FUT",
            "title": "Chưa bắt đầu",
            "policy_type": "voucher",
            "voucher_code": vc_fut,
            "discount_scope": "order",
            "discount_type": "fixed",
            "discount_value": 10000,
            "valid_from": (now_dt + timedelta(hours=2)).strftime("%Y-%m-%d %H:%M:%S"),
            "valid_upto": (now_dt + timedelta(hours=10)).strftime("%Y-%m-%d %H:%M:%S"),
        },
    )
    _call(
        api,
        "cskh_commerce.promo_rpc.create_promotion_policy",
        {
            "idempotency_key": f"{RUN_TAG}-cr-exp",
            "policy_code": f"{RUN_TAG}-POL-EXP",
            "title": "Đã hết hạn",
            "policy_type": "voucher",
            "voucher_code": vc_exp,
            "discount_scope": "order",
            "discount_type": "fixed",
            "discount_value": 10000,
            "valid_from": (now_dt - timedelta(hours=10)).strftime("%Y-%m-%d %H:%M:%S"),
            "valid_upto": (now_dt - timedelta(hours=1)).strftime("%Y-%m-%d %H:%M:%S"),
        },
    )
    st_qf, r_qf = _call(
        api,
        "cskh_commerce.order_rpc.quote_order",
        {"cskh_contact_id": "c-time", "price_list": PL_RETAIL, "items": [{"item_code": sku_toner, "qty": 1}], "voucher_code": vc_fut},
    )
    st_qe, r_qe = _call(
        api,
        "cskh_commerce.order_rpc.quote_order",
        {"cskh_contact_id": "c-time", "price_list": PL_RETAIL, "items": [{"item_code": sku_toner, "qty": 1}], "voucher_code": vc_exp},
    )
    assert st_qf == 409 and r_qf["error_code"] == "POLICY_NOT_STARTED"
    assert st_qe == 409 and r_qe["error_code"] == "POLICY_EXPIRED"

    # 4. OPEN-01 / DA-02 Tie-break: Lợi ích VND cao nhất -> priority ASC -> policy_code ASC (không cộng dồn!)
    p_low = f"{RUN_TAG}-AUTO-01"
    p_tie_p20 = f"{RUN_TAG}-AUTO-02"
    p_tie_b = f"{RUN_TAG}-AUTO-03B"
    p_tie_a = f"{RUN_TAG}-AUTO-03A"
    for p_code, disc_v, prio in [
        (p_low, 10000, 1),       # priority nhỏ hơn nhưng tiền giảm ít hơn (10k < 25k) -> thua
        (p_tie_p20, 25000, 20),  # cùng 25k nhưng priority 20 > 10 -> thua
        (p_tie_b, 25000, 10),    # cùng 25k, cùng priority 10, nhưng policy_code '03B' > '03A' -> thua
        (p_tie_a, 25000, 10),    # THẮNG!
    ]:
        st_ap, _ = _call(
            api,
            "cskh_commerce.promo_rpc.create_promotion_policy",
            {
                "idempotency_key": f"cr-{p_code}",
                "policy_code": p_code,
                "title": f"Auto {p_code}",
                "policy_type": "auto",
                "discount_scope": "order",
                "discount_type": "fixed",
                "discount_value": disc_v,
                "priority": prio,
            },
        )
        assert st_ap == 200

    st_qa, r_qa = _call(
        api,
        "cskh_commerce.order_rpc.quote_order",
        {"cskh_contact_id": "c-auto-tie", "price_list": PL_RETAIL, "items": [{"item_code": sku_serum, "qty": 1}]},
    )
    assert st_qa == 200 and r_qa["quote"]["applied_policy_code"] == p_tie_a
    assert r_qa["quote"]["promo_discount_vnd"] == 25000  # Không cộng dồn 4 chính sách!

    # Tạm dừng 4 auto policy sau bài test để không ảnh hưởng các ca sau
    for p_code in (p_low, p_tie_p20, p_tie_b, p_tie_a):
        _call(
            api,
            "cskh_commerce.promo_rpc.set_promotion_policy_status",
            {"idempotency_key": f"pause-{p_code}", "policy_code": p_code, "status": "paused"},
        )


def test_03_pg0_03_c360_merge_unmerge_contract_and_counter_drift_guard(fuzz_ctx: dict[str, Any]) -> None:
    """PG0-03 & INV-05: Bảo toàn giới hạn mỗi khách qua merge/unmerge C360 và chặn ngay khi lệch bộ đếm used_count."""
    api = fuzz_ctx["api"]
    wh_main = fuzz_ctx["wh_main"]
    cust = fuzz_ctx["customer"]

    sku = f"{RUN_TAG}-PG03-SKU"
    _create_sku(api, sku, warehouse=wh_main, price_vnd=100000, initial_qty=20)
    pol_code = f"{RUN_TAG}-POL-PG03"
    vc = f"PG03-{RUN_TAG}"
    _call(
        api,
        "cskh_commerce.promo_rpc.create_promotion_policy",
        {
            "idempotency_key": f"{RUN_TAG}-cr-pg03",
            "policy_code": pol_code,
            "title": "1 lượt mỗi khách C360",
            "policy_type": "voucher",
            "voucher_code": vc,
            "discount_scope": "order",
            "discount_type": "fixed",
            "discount_value": 10000,
            "max_total_uses": 10,
            "max_per_customer": 1,
        },
    )

    cid_b = f"c360-sec-{RUN_TAG}"
    cid_a = f"c360-pri-{RUN_TAG}"

    # 1. Hồ sơ B dùng 1 lượt trước khi gộp vào hồ sơ chính A
    st_b1, r_b1 = _call(
        api,
        "cskh_commerce.order_rpc.confirm_sales_order_atomic",
        {
            "idempotency_key": f"{RUN_TAG}-pg03-b1",
            "cskh_order_id": f"{RUN_TAG}-ORD-PG03-B1",
            "cskh_contact_id": cid_b,
            "customer": cust,
            "price_list": PL_RETAIL,
            "items": [{"item_code": sku, "warehouse": wh_main, "qty": 1}],
            "voucher_code": vc,
        },
    )
    assert st_b1 == 200 and r_b1["ok"] is True

    # 2. Hợp nhất B -> A qua hợp đồng sync_coupon_usage_contact_merge
    st_mg, r_mg = _call(
        api,
        "cskh_commerce.promo_rpc.sync_coupon_usage_contact_merge",
        {
            "idempotency_key": f"{RUN_TAG}-merge-ba",
            "action": "merge",
            "source_contact_id": cid_b,
            "target_contact_id": cid_a,
        },
    )
    assert st_mg == 200 and r_mg["updated_usage_rows"] == 1

    # Hồ sơ gộp A thử dùng thêm mã VC -> bị chặn 409 VOUCHER_CUSTOMER_LIMIT_REACHED!
    st_a_blk, r_a_blk = _call(
        api,
        "cskh_commerce.order_rpc.confirm_sales_order_atomic",
        {
            "idempotency_key": f"{RUN_TAG}-pg03-ablk",
            "cskh_order_id": f"{RUN_TAG}-ORD-PG03-ABLK",
            "cskh_contact_id": cid_a,
            "customer": cust,
            "price_list": PL_RETAIL,
            "items": [{"item_code": sku, "warehouse": wh_main, "qty": 1}],
            "voucher_code": vc,
        },
    )
    assert st_a_blk == 409 and r_a_blk["error_code"] == "VOUCHER_CUSTOMER_LIMIT_REACHED"

    # 3. Hoàn tác gộp (unmerge B khỏi A): B vẫn giữ original_cskh_contact_id nên B VẪN bị chặn dùng lại!
    st_um, r_um = _call(
        api,
        "cskh_commerce.promo_rpc.sync_coupon_usage_contact_merge",
        {
            "idempotency_key": f"{RUN_TAG}-unmerge-ba",
            "action": "unmerge",
            "source_contact_id": cid_b,
            "target_contact_id": cid_a,
        },
    )
    assert st_um == 200 and r_um["updated_usage_rows"] == 1

    st_b_blk, r_b_blk = _call(
        api,
        "cskh_commerce.order_rpc.confirm_sales_order_atomic",
        {
            "idempotency_key": f"{RUN_TAG}-pg03-bblk",
            "cskh_order_id": f"{RUN_TAG}-ORD-PG03-BBLK",
            "cskh_contact_id": cid_b,
            "customer": cust,
            "price_list": PL_RETAIL,
            "items": [{"item_code": sku, "warehouse": wh_main, "qty": 1}],
            "voucher_code": vc,
        },
    )
    assert st_b_blk == 409 and r_b_blk["error_code"] == "VOUCHER_CUSTOMER_LIMIT_REACHED"

    # 4. Kiểm chứng không che giấu sai lệch used_count: giả lập sửa thô used_count trong DB -> reconcile & quote bắt lỗi ngay!
    container_python(
        r"""
import json, os, sys, frappe
p_code = json.loads(sys.stdin.read())["policy_code"]
os.chdir("/home/frappe/frappe-bench/sites")
frappe.init(site="poc.kiemthu.local"); frappe.connect()
try:
    frappe.db.sql("UPDATE `tabCSKH Promotion Policy` SET used_count = 99 WHERE policy_code = %s", (p_code,))
    frappe.db.commit()
    print(json.dumps({"tampered": True}))
finally:
    frappe.destroy()
""",
        stdin_obj={"policy_code": pol_code},
    )
    try:
        _, rec_drift = _call(api, "cskh_commerce.promo_rpc.reconcile_coupon_usage", {"policy_prefix": pol_code}, use_get=True)
        assert rec_drift["clean"] is False and len(rec_drift["counter_drifts"]) == 1
        st_dr, r_dr = _call(
            api,
            "cskh_commerce.order_rpc.quote_order",
            {
                "cskh_contact_id": "fresh-cust",
                "price_list": PL_RETAIL,
                "items": [{"item_code": sku, "warehouse": wh_main, "qty": 1}],
                "voucher_code": vc,
            },
        )
        assert st_dr == 409 and r_dr["error_code"] == "COUPON_COUNTER_DRIFT_DETECTED"
    finally:
        # Khôi phục đúng used_count = 1 để sổ cái sạch hoàn toàn sau kiểm thử
        container_python(
            r"""
import json, os, sys, frappe
p_code = json.loads(sys.stdin.read())["policy_code"]
os.chdir("/home/frappe/frappe-bench/sites")
frappe.init(site="poc.kiemthu.local"); frappe.connect()
try:
    frappe.db.sql("UPDATE `tabCSKH Promotion Policy` SET used_count = 1 WHERE policy_code = %s", (p_code,))
    frappe.db.commit()
    print(json.dumps({"restored": True}))
finally:
    frappe.destroy()
""",
            stdin_obj={"policy_code": pol_code},
        )


def test_04_pg0_06_pricing_and_partial_return_fuzz_145_combinations(fuzz_ctx: dict[str, Any]) -> None:
    """PG0-06: Fuzz/property test 145 tổ hợp (120 thuật toán tất định + 25 giao dịch SO/SOI/DN/Return DN thật trên ERPNext)."""
    rng = random.Random(20261206)

    # ------------------------------------------------------------------
    # Phần A: 120 tổ hợp chạy trực tiếp trên cskh_commerce.pricing đã cài trong erpnext-kiemthu-backend
    # ------------------------------------------------------------------
    algo_res = container_python(
        r"""
import json, random
from decimal import Decimal, ROUND_HALF_UP
from cskh_commerce.pricing import (
    compute_partial_return_refund_vnd,
    compute_unit_values_6dp,
    largest_remainder_allocate,
    round_vnd,
)

rng = random.Random(20261206)
odd_prices = [17900, 29500, 49000, 88800, 99000, 113700, 149000, 199500, 259000, 333300, 512900]
odd_qtys = [1, 2, 3, 5, 7, 11, 13, 17, 23, 29, 37, 53]
odd_pcts = [3, 7, 11, 13, 15, 17, 25, 33, 47]
odd_fixed = [5000, 10000, 13333, 17777, 25000, 39999, 50000]
odd_caps = [0, 10000, 15555, 25000, 44444]

passed = 0
for case_idx in range(120):
    line_count = rng.randint(1, 4)
    lines = []
    for l_idx in range(line_count):
        price = rng.choice(odd_prices)
        qty = rng.choice(odd_qtys)
        eligible = True if l_idx == 0 else rng.choice([True, False])
        lines.append({"key": f"C{case_idx:03d}-L{l_idx}", "price": price, "qty": qty, "gross": price * qty, "eligible": eligible})

    elig_lines = [ln for ln in lines if ln["eligible"]]
    elig_base = sum(ln["gross"] for ln in elig_lines)
    if case_idx % 2 == 0:
        pct = rng.choice(odd_pcts)
        raw_disc = round_vnd(Decimal(elig_base) * Decimal(pct) / Decimal("100"))
        cap = rng.choice(odd_caps)
        if cap > 0:
            raw_disc = min(raw_disc, cap)
    else:
        raw_disc = min(rng.choice(odd_fixed), elig_base)

    alloc = largest_remainder_allocate(raw_disc, [(ln["key"], ln["gross"]) for ln in elig_lines])
    assert sum(alloc.values()) == raw_disc

    total_net = 0
    for ln in lines:
        ld = alloc.get(ln["key"], 0)
        if not ln["eligible"]:
            assert ld == 0
        rate_6dp, disc_6dp, net_vnd = compute_unit_values_6dp(ln["price"], ln["qty"], ld)
        erp_line_net = float((Decimal(str(rate_6dp)) * Decimal(ln["qty"])).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))
        assert erp_line_net == float(net_vnd), f"Drift at {case_idx}: {erp_line_net} != {net_vnd}"
        assert disc_6dp >= 0.0 and rate_6dp >= 0.0
        total_net += net_vnd

        already = 0
        cum_refund = 0
        while already < ln["qty"]:
            step = rng.randint(1, ln["qty"] - already)
            ref = compute_partial_return_refund_vnd(net_vnd, ln["qty"], already, step)
            assert ref >= 0
            cum_refund += ref
            already += step
        assert cum_refund == net_vnd

    assert total_net == sum(ln["gross"] for ln in lines) - raw_disc
    passed += 1

print(json.dumps({"algo_cases_passed": passed}))
"""
    )
    assert algo_res["algo_cases_passed"] == 120

    # ------------------------------------------------------------------
    # Phần B: 25 tổ hợp giao dịch chứng từ thật trên ERPNext (Quote -> SO -> DN -> Return DN nhiều đợt)
    # ------------------------------------------------------------------
    api = fuzz_ctx["api"]
    wh_main = fuzz_ctx["wh_main"]
    wh_damaged = fuzz_ctx["wh_damaged"]
    cust = fuzz_ctx["customer"]
    cat = fuzz_ctx["category"]

    pool_skus = []
    sku_specs = [
        (f"{RUN_TAG}-FZ-S1", 99000, cat),
        (f"{RUN_TAG}-FZ-S2", 135500, cat),
        (f"{RUN_TAG}-FZ-S3", 67900, "All Item Groups"),
        (f"{RUN_TAG}-FZ-S4", 249000, "All Item Groups"),
    ]
    for scode, sprice, sgrp in sku_specs:
        _create_sku(api, scode, warehouse=wh_main, price_vnd=sprice, initial_qty=500, item_group=sgrp)
        pool_skus.append((scode, sprice, sgrp))

    # Tạo bộ 5 voucher phủ đủ KM-01..04 có số chia lẻ khó nhất (3, 7, 11...)
    fuzz_vouchers = [
        ("V1-ORD-FIX10K", "order", "fixed", 10000, 0, [], []),
        ("V2-ORD-PCT13-CAP29K", "order", "percent", 13, 29000, [], []),
        ("V3-ITEM-FIX17777", "item", "fixed", 17777, 0, [pool_skus[0][0], pool_skus[2][0]], []),
        ("V4-CAT-PCT17-CAP35K", "category", "percent", 17, 35000, [], [cat]),
        ("V5-ITEM-PCT7", "item", "percent", 7, 0, [pool_skus[1][0], pool_skus[3][0]], []),
    ]
    voucher_codes: list[str | None] = [None]
    for suffix, scope, dtype, dval, cap, titems, tcats in fuzz_vouchers:
        vc = f"{suffix}-{RUN_TAG}"[:38]
        pcode = f"{RUN_TAG}-{suffix}"[:75]
        st_p, r_p = _call(
            api,
            "cskh_commerce.promo_rpc.create_promotion_policy",
            {
                "idempotency_key": f"fz-pol-{pcode}",
                "policy_code": pcode,
                "title": f"Fuzz {suffix}",
                "policy_type": "voucher",
                "voucher_code": vc,
                "discount_scope": scope,
                "discount_type": dtype,
                "discount_value": dval,
                "max_discount_vnd": cap,
                "max_total_uses": 0,
                "max_per_customer": 0,
                "applicable_items": titems,
                "applicable_categories": tcats,
            },
        )
        assert st_p == 200 and r_p["ok"] is True
        voucher_codes.append(vc)

    live_erp_cases_passed = 0
    for idx in range(1, 26):
        chosen_count = rng.randint(1, 3)
        chosen_skus = rng.sample(pool_skus, chosen_count)
        # Bảo đảm giỏ hàng luôn khớp điều kiện nếu chọn voucher theo SKU/category
        vc_choice = voucher_codes[idx % len(voucher_codes)]
        if vc_choice and "V3-ITEM" in vc_choice and all(s[0] not in (pool_skus[0][0], pool_skus[2][0]) for s in chosen_skus):
            chosen_skus[0] = pool_skus[0]
        elif vc_choice and "V4-CAT" in vc_choice and all(s[2] != cat for s in chosen_skus):
            chosen_skus[0] = pool_skus[0]
        elif vc_choice and "V5-ITEM" in vc_choice and all(s[0] not in (pool_skus[1][0], pool_skus[3][0]) for s in chosen_skus):
            chosen_skus[0] = pool_skus[1]

        cart = [
            {"item_code": s[0], "warehouse": wh_main, "qty": rng.choice([1, 3, 5, 7])}
            for s in chosen_skus
        ]
        cid = f"fz-cust-{RUN_TAG}-{idx}"
        oid = f"{RUN_TAG}-ORD-FZ-{idx:02d}"

        st_q, r_q = _call(
            api,
            "cskh_commerce.order_rpc.quote_order",
            {"cskh_contact_id": cid, "price_list": PL_RETAIL, "items": cart, "voucher_code": vc_choice},
        )
        assert st_q == 200 and r_q["ok"] is True, f"Live fuzz quote #{idx} fail: {r_q}"
        q = r_q["quote"]

        st_cf, r_cf = _call(
            api,
            "cskh_commerce.order_rpc.confirm_sales_order_atomic",
            {
                "idempotency_key": f"{RUN_TAG}-fz-cf-{idx}",
                "cskh_order_id": oid,
                "cskh_contact_id": cid,
                "customer": cust,
                "price_list": PL_RETAIL,
                "items": cart,
                "voucher_code": vc_choice,
                "expected_quote_hash": q["quote_hash"],
            },
        )
        assert st_cf == 200 and r_cf["ok"] is True, f"Live fuzz confirm #{idx} fail: {r_cf}"
        assert r_cf["erp_grand_total"] == float(q["goods_net_total_vnd"])

        st_dlv, r_dlv = _call(
            api,
            "cskh_commerce.inventory_rpc.deliver_order_atomic",
            {"idempotency_key": f"{RUN_TAG}-fz-dlv-{idx}", "cskh_order_id": oid, "expected_revision": 1},
        )
        assert st_dlv == 200 and r_dlv["ok"] is True
        assert r_dlv["dn_grand_total"] == float(q["goods_net_total_vnd"])
        dn_name = r_dlv["delivery_note"]

        # Thực hiện trả hàng 2 đợt (đợt 1 trả 1 đơn vị dòng đầu về WH_MAIN, đợt 2 trả toàn bộ phần còn lại về WH_DAMAGED)
        first_line = cart[0]
        st_r1, r_r1 = _call(
            api,
            "cskh_commerce.inventory_rpc.return_goods_atomic",
            {
                "idempotency_key": f"{RUN_TAG}-fz-r1-{idx}",
                "cskh_order_id": oid,
                "original_delivery_note": dn_name,
                "inspection_verified": True,
                "return_lines": [{"item_code": first_line["item_code"], "qty": 1, "target_warehouse": wh_main}],
            },
        )
        assert st_r1 == 200 and r_r1["ok"] is True and r_r1["refund_status"] == "NOT_REFUNDED_YET"

        rem_lines = []
        if first_line["qty"] > 1:
            rem_lines.append(
                {"item_code": first_line["item_code"], "qty": first_line["qty"] - 1, "target_warehouse": wh_damaged}
            )
        for extra_ln in cart[1:]:
            rem_lines.append(
                {"item_code": extra_ln["item_code"], "qty": extra_ln["qty"], "target_warehouse": wh_damaged}
            )

        cum_suggested_vnd = int(r_r1["suggested_refund_vnd"])
        cum_rdn_total = float(r_r1["return_grand_total"])
        if rem_lines:
            st_r2, r_r2 = _call(
                api,
                "cskh_commerce.inventory_rpc.return_goods_atomic",
                {
                    "idempotency_key": f"{RUN_TAG}-fz-r2-{idx}",
                    "cskh_order_id": oid,
                    "original_delivery_note": dn_name,
                    "inspection_verified": True,
                    "return_lines": rem_lines,
                },
            )
            assert st_r2 == 200 and r_r2["ok"] is True and r_r2["refund_status"] == "NOT_REFUNDED_YET"
            cum_suggested_vnd += int(r_r2["suggested_refund_vnd"])
            cum_rdn_total += float(r_r2["return_grand_total"])

        assert cum_suggested_vnd == int(q["goods_net_total_vnd"]), (
            f"Lệch tiền đề xuất hoàn tại #{idx}: {cum_suggested_vnd} != {q['goods_net_total_vnd']}"
        )
        assert round(cum_rdn_total, 2) == float(-q["goods_net_total_vnd"]), (
            f"Lệch Return DN grand_total tại #{idx}: {round(cum_rdn_total, 2)} != {-q['goods_net_total_vnd']}"
        )
        live_erp_cases_passed += 1

    assert live_erp_cases_passed == 25
