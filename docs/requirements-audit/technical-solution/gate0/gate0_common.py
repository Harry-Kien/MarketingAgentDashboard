"""Helper dùng chung cho toàn bộ 9 bộ kịch bản Gate 0 (GATE0-01..GATE0-09).

- Bắt buộc gọi `assert_poc_isolation()` trước mọi thao tác ghi.
- Sử dụng prefix `GATE0-` độc lập, không chạm dữ liệu `POC-*`.
- Không in token/secret ra stdout hoặc lưu vào JSON kết quả.
"""
from __future__ import annotations

import json
import sys
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[4]
POC_DIR = ROOT / "docs" / "requirements-audit" / "erpnext-poc"
GATE0_DIR = Path(__file__).resolve().parent
RAW_LOG_DIR = GATE0_DIR / "raw_logs"
RAW_LOG_DIR.mkdir(parents=True, exist_ok=True)

sys.path.insert(0, str(POC_DIR))
sys.path.insert(0, str(POC_DIR / "tests_poc"))

from poc_client import (  # noqa: E402
    BOT_USER,
    COMPANY,
    PL_RETAIL,
    WH_DAMAGED,
    WH_MAIN,
    ErpPocClient,
    container_python,
    load_tokens,
)
from poc_safety import EXPECTED_SITE, EXPECTED_URL, assert_poc_isolation  # noqa: E402

DEFAULT_POC_TOKENS = Path(
    "/Users/huynhlehoaibao/.gemini/antigravity/brain/90b070c9-d0eb-477d-930c-e4919b000e01/scratch/poc_tokens.json"
)
DEFAULT_GATE0_TOKENS = Path(
    "/Users/huynhlehoaibao/.gemini/antigravity/brain/90b070c9-d0eb-477d-930c-e4919b000e01/scratch/gate0_tokens.json"
)
PG_TEST_DSN = "postgresql://agent:agent@127.0.0.1:5433/kiemthu"

ENV_META = {
    "erpnext_url": EXPECTED_URL,
    "erpnext_site": EXPECTED_SITE,
    "erpnext_version": "15.120.0",
    "frappe_version": "15.118.0",
    "mariadb_version": "10.6.28",
    "docker_project": "erpnext-kiemthu",
    "prototype_app": "gate0_commerce",
    "pg_test_db": "kiemthu@127.0.0.1:5433",
}


@dataclass
class Gate0CaseResult:
    """Đúng 13 trường tối thiểu theo Mục 9.2."""
    test_id: str
    scenario_id: str
    requirement_refs: list[str]
    environment: dict[str, Any]
    preconditions: str
    expected: str
    actual: str
    iterations: dict[str, Any]
    assertions: list[dict[str, Any]]
    result: str  # PASS | FAIL | PARTIAL | UNVERIFIED | BLOCKED
    evidence_refs: list[str]
    failure_reason: str | None = None
    remaining_risk: str = ""
    details: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def get_clients(
    poc_tokens: Path = DEFAULT_POC_TOKENS,
    gate0_tokens: Path = DEFAULT_GATE0_TOKENS,
) -> dict[str, ErpPocClient]:
    assert_poc_isolation(
        url=EXPECTED_URL,
        site=EXPECTED_SITE,
        docker_project="erpnext-kiemthu",
        require_site_ready=True,
        expected_company=COMPANY,
    )
    pt = load_tokens(poc_tokens)
    gt = load_tokens(gate0_tokens)
    return {
        "admin": ErpPocClient(pt["Administrator"]["api_key"], pt["Administrator"]["api_secret"], timeout=45.0),
        "bot": ErpPocClient(pt[BOT_USER]["api_key"], pt[BOT_USER]["api_secret"], timeout=45.0),
        "service": ErpPocClient(
            gt["gate0-service@kiemthu.local"]["api_key"],
            gt["gate0-service@kiemthu.local"]["api_secret"],
            timeout=45.0,
        ),
        "staff": ErpPocClient(
            gt["gate0-staff@kiemthu.local"]["api_key"],
            gt["gate0-staff@kiemthu.local"]["api_secret"],
            timeout=45.0,
        ),
    }


def rpc(client: ErpPocClient, method: str, payload: dict[str, Any] | None = None, *, use_get: bool = False) -> tuple[int, dict[str, Any], float]:
    full = f"gate0_commerce.api.{method}"
    if use_get:
        st, body, ms = client.call_method(full, payload or {}, use_get=True)
    else:
        st, body, ms = client.call_method(full, {"payload": payload or {}})
    msg = body.get("message", body) if isinstance(body, dict) else {"raw": body}
    return st, (msg if isinstance(msg, dict) else {"message": msg}), ms


def ensure_gate0_customer(admin: ErpPocClient, code: str) -> str:
    st, doc, _ = admin.get_doc("Customer", code)
    if st == 200 and doc.get("name") == code:
        return code
    _, cgs, _ = admin.list_docs("Customer Group", filters=[["is_group", "=", 0]], fields=["name"], limit=1)
    _, ters, _ = admin.list_docs("Territory", filters=[["is_group", "=", 0]], fields=["name"], limit=1)
    cg = cgs[0]["name"] if cgs else "Individual"
    ter = ters[0]["name"] if ters else "Rest Of The World"
    st2, res, _ = admin.create_doc(
        "Customer",
        {
            "customer_name": code,
            "customer_type": "Individual",
            "customer_group": cg,
            "territory": ter,
        },
    )
    if st2 not in (200, 201):
        raise RuntimeError(f"Không tạo được Customer {code}: {st2} {res}")
    return str(res.get("name") or code)


def create_fresh_sku(
    admin: ErpPocClient,
    service: ErpPocClient,
    item_code: str,
    *,
    price_vnd: int = 100000,
    initial_qty: int = 0,
    warehouse: str = WH_MAIN,
    valuation_rate: int = 50000,
) -> dict[str, Any]:
    """Tạo SKU mới hoàn toàn (prefix GATE0-), giá Item Price và tồn ban đầu qua RPC kiểm soát."""
    st_i, res_i, _ = admin.create_doc(
        "Item",
        {
            "item_code": item_code,
            "item_name": f"Gate0 {item_code}",
            "item_group": "POC-CAT-SKINCARE",
            "brand": "POC-BRAND-BLANICA",
            "stock_uom": "Nos",
            "is_stock_item": 1,
            "is_sales_item": 1,
            "valuation_rate": valuation_rate,
        },
    )
    if st_i not in (200, 201):
        raise RuntimeError(f"Không tạo được Item {item_code}: {st_i} {res_i}")

    st_p, res_p, _ = admin.create_doc(
        "Item Price",
        {
            "item_code": item_code,
            "price_list": PL_RETAIL,
            "price_list_rate": price_vnd,
            "currency": "VND",
            "selling": 1,
            "valid_from": "2026-01-01",
        },
    )
    if st_p not in (200, 201):
        raise RuntimeError(f"Không tạo được Item Price {item_code}: {st_p} {res_p}")

    if initial_qty > 0:
        st_se, res_se, _ = rpc(
            service,
            "post_stock_entry_atomic",
            {
                "idempotency_key": f"seed:{item_code}:{warehouse}:{int(time.time() * 1000)}",
                "stock_entry_type": "Material Receipt",
                "company": COMPANY,
                "remarks": f"Gate0 seed {item_code}",
                "items": [
                    {
                        "item_code": item_code,
                        "t_warehouse": warehouse,
                        "qty": initial_qty,
                        "basic_rate": valuation_rate,
                    }
                ],
            },
        )
        if st_se != 200 or not res_se.get("ok"):
            raise RuntimeError(f"Không nhập tồn seed cho {item_code}: {st_se} {res_se}")

    return {"item_code": item_code, "price_vnd": price_vnd, "initial_qty": initial_qty, "warehouse": warehouse}


def upsert_policy(policy: dict[str, Any]) -> None:
    """Tạo/cập nhật bản ghi trong tabGate0 Promotion Policy trong sandbox."""
    code = r"""
import json, os, sys, frappe
p = json.loads(sys.stdin.read())
os.chdir("/home/frappe/frappe-bench/sites")
frappe.init(site="poc.kiemthu.local")
frappe.connect()
try:
    frappe.db.sql(
        '''
        INSERT INTO `tabGate0 Promotion Policy`
            (policy_code, policy_type, voucher_code, discount_scope, discount_type,
             discount_value, max_discount_vnd, min_order_amount_vnd, eligible_items_json,
             priority, max_total_uses, max_per_customer, used_count, enabled,
             valid_from, valid_upto, version, updated_at)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, NOW())
        ON DUPLICATE KEY UPDATE
            policy_type=VALUES(policy_type),
            voucher_code=VALUES(voucher_code),
            discount_scope=VALUES(discount_scope),
            discount_type=VALUES(discount_type),
            discount_value=VALUES(discount_value),
            max_discount_vnd=VALUES(max_discount_vnd),
            min_order_amount_vnd=VALUES(min_order_amount_vnd),
            eligible_items_json=VALUES(eligible_items_json),
            priority=VALUES(priority),
            max_total_uses=VALUES(max_total_uses),
            max_per_customer=VALUES(max_per_customer),
            enabled=VALUES(enabled),
            valid_from=VALUES(valid_from),
            valid_upto=VALUES(valid_upto),
            version=VALUES(version),
            updated_at=NOW()
        ''',
        (
            p["policy_code"],
            p.get("policy_type", "voucher"),
            p.get("voucher_code"),
            p.get("discount_scope", "order"),
            p.get("discount_type", "fixed"),
            p.get("discount_value", 0),
            p.get("max_discount_vnd", 0),
            p.get("min_order_amount_vnd", 0),
            json.dumps(p["eligible_items"]) if p.get("eligible_items") is not None else None,
            p.get("priority", 100),
            p.get("max_total_uses", 0),
            p.get("max_per_customer", 0),
            p.get("used_count", 0),
            p.get("enabled", 1),
            p.get("valid_from", "2026-01-01 00:00:00"),
            p.get("valid_upto", "2027-12-31 23:59:59"),
            p.get("version", 1),
        ),
    )
    frappe.db.commit()
    print(json.dumps({"ok": True}))
finally:
    frappe.destroy()
"""
    container_python(code, stdin_obj=policy)


def disable_all_gate0_auto_policies() -> None:
    """Tắt các auto policy GATE0 cũ trước mỗi test để tránh ảnh hưởng chéo giữa các kịch bản."""
    code = r"""
import json, os, frappe
os.chdir("/home/frappe/frappe-bench/sites")
frappe.init(site="poc.kiemthu.local")
frappe.connect()
try:
    frappe.db.sql("UPDATE `tabGate0 Promotion Policy` SET enabled = 0 WHERE policy_type = 'auto'")
    frappe.db.commit()
    print(json.dumps({"ok": True}))
finally:
    frappe.destroy()
"""
    container_python(code)


def db_inspect_sku(item_code: str, warehouse: str = WH_MAIN) -> dict[str, Any]:
    """Đọc trạng thái thực tế từ MariaDB: Bin, SLE cuối cùng, active SRE, Stock Hold, Discrepancy Events."""
    code = r"""
import json, os, sys, frappe
req = json.loads(sys.stdin.read())
ic, wh = req["item_code"], req["warehouse"]
os.chdir("/home/frappe/frappe-bench/sites")
frappe.init(site="poc.kiemthu.local")
frappe.connect()
try:
    bins = frappe.db.sql(
        "SELECT name, actual_qty, reserved_qty, reserved_stock FROM `tabBin` WHERE item_code=%s AND warehouse=%s",
        (ic, wh), as_dict=True,
    )
    sle = frappe.db.sql(
        "SELECT name, voucher_type, voucher_no, actual_qty, qty_after_transaction FROM `tabStock Ledger Entry` "
        "WHERE item_code=%s AND warehouse=%s AND is_cancelled=0 ORDER BY posting_datetime DESC, creation DESC LIMIT 5",
        (ic, wh), as_dict=True,
    )
    sres = frappe.db.sql(
        "SELECT name, voucher_no, status, docstatus, voucher_qty, reserved_qty, delivered_qty "
        "FROM `tabStock Reservation Entry` WHERE item_code=%s AND warehouse=%s ORDER BY creation ASC",
        (ic, wh), as_dict=True,
    )
    active_sre = sum(float(r["reserved_qty"] or 0) - float(r["delivered_qty"] or 0) for r in sres if r["docstatus"] == 1 and r["status"] not in ("Delivered", "Cancelled"))
    holds = frappe.db.sql(
        "SELECT * FROM `tabGate0 Stock Hold` WHERE item_code=%s AND warehouse=%s",
        (ic, wh), as_dict=True,
    )
    events = frappe.db.sql(
        "SELECT id, system_actual_qty, reserved_stock, counted_qty, shortage, affected_orders_json, actor "
        "FROM `tabGate0 Stock Discrepancy Event` WHERE item_code=%s AND warehouse=%s ORDER BY id DESC LIMIT 5",
        (ic, wh), as_dict=True,
    )
    print(json.dumps({
        "bin_count": len(bins),
        "bin": {k: (float(v) if isinstance(v, (int, float)) else str(v)) for k, v in bins[0].items()} if bins else None,
        "latest_sle_qty": float(sle[0]["qty_after_transaction"]) if sle else 0.0,
        "sle_count": len(sle),
        "active_sre_sum": active_sre,
        "sres": sres,
        "hold": holds[0] if holds else None,
        "discrepancy_events": events,
    }, ensure_ascii=False, default=str))
finally:
    frappe.destroy()
"""
    return container_python(code, stdin_obj={"item_code": item_code, "warehouse": warehouse})


def db_inspect_order(cskh_order_id: str) -> dict[str, Any]:
    """Đọc trạng thái thực tế từ MariaDB: Order Lock, tất cả Sales Order, SRE, DN, Return DN, Coupon Usage, Idempotency."""
    code = r"""
import json, os, sys, frappe
oid = json.loads(sys.stdin.read())["cskh_order_id"]
os.chdir("/home/frappe/frappe-bench/sites")
frappe.init(site="poc.kiemthu.local")
frappe.connect()
try:
    lock = frappe.db.sql("SELECT * FROM `tabGate0 Order Lock` WHERE cskh_order_id=%s", (oid,), as_dict=True)
    sos = frappe.db.sql(
        "SELECT name, docstatus, status, amended_from, total, net_total, discount_amount, grand_total, per_delivered, gate0_promo_code, gate0_promo_discount_vnd "
        "FROM `tabSales Order` WHERE gate0_cskh_order_id=%s ORDER BY creation ASC",
        (oid,), as_dict=True,
    )
    so_names = [s["name"] for s in sos]
    so_items = []
    dns = []
    rdns = []
    sres = []
    if so_names:
        placeholders = ",".join(["%s"] * len(so_names))
        so_items = frappe.db.sql(
            f"SELECT parent, name, item_code, warehouse, qty, price_list_rate, discount_amount, rate, amount, net_amount, distributed_discount_amount, gate0_line_discount_vnd, gate0_net_line_total_vnd "
            f"FROM `tabSales Order Item` WHERE parent IN ({placeholders}) ORDER BY parent, idx",
            tuple(so_names), as_dict=True,
        )
        sres = frappe.db.sql(
            f"SELECT name, voucher_no, item_code, warehouse, docstatus, status, voucher_qty, reserved_qty, delivered_qty "
            f"FROM `tabStock Reservation Entry` WHERE voucher_no IN ({placeholders}) ORDER BY creation ASC",
            tuple(so_names), as_dict=True,
        )
        dns = frappe.db.sql(
            f"SELECT DISTINCT dn.name, dn.docstatus, dn.is_return, dn.return_against, dn.grand_total "
            f"FROM `tabDelivery Note` dn INNER JOIN `tabDelivery Note Item` dni ON dni.parent=dn.name "
            f"WHERE dni.against_sales_order IN ({placeholders}) AND dn.is_return=0 ORDER BY dn.creation ASC",
            tuple(so_names), as_dict=True,
        )
        dn_names = [d["name"] for d in dns]
        if dn_names:
            dph = ",".join(["%s"] * len(dn_names))
            rdns = frappe.db.sql(
                f"SELECT name, docstatus, is_return, return_against, grand_total FROM `tabDelivery Note` "
                f"WHERE return_against IN ({dph}) AND is_return=1 ORDER BY creation ASC",
                tuple(dn_names), as_dict=True,
            )
    usages = frappe.db.sql(
        "SELECT id, policy_code, cskh_contact_id, sales_order, status FROM `tabGate0 Coupon Usage` WHERE cskh_order_id=%s ORDER BY id ASC",
        (oid,), as_dict=True,
    )
    print(json.dumps({
        "order_lock": lock[0] if lock else None,
        "sales_orders": sos,
        "sales_order_items": so_items,
        "sres": sres,
        "delivery_notes": dns,
        "return_delivery_notes": rdns,
        "coupon_usages": usages,
    }, ensure_ascii=False, default=str))
finally:
    frappe.destroy()
"""
    return container_python(code, stdin_obj={"cskh_order_id": cskh_order_id})


def db_inspect_policy(policy_code: str) -> dict[str, Any]:
    code = r"""
import json, os, sys, frappe
pc = json.loads(sys.stdin.read())["policy_code"]
os.chdir("/home/frappe/frappe-bench/sites")
frappe.init(site="poc.kiemthu.local")
frappe.connect()
try:
    pol = frappe.db.sql("SELECT * FROM `tabGate0 Promotion Policy` WHERE policy_code=%s", (pc,), as_dict=True)
    usages = frappe.db.sql(
        "SELECT id, cskh_contact_id, cskh_order_id, sales_order, status FROM `tabGate0 Coupon Usage` WHERE policy_code=%s ORDER BY id ASC",
        (pc,), as_dict=True,
    )
    print(json.dumps({
        "policy": pol[0] if pol else None,
        "usages": usages,
        "active_count": sum(1 for u in usages if u["status"] == "active"),
        "released_count": sum(1 for u in usages if u["status"] == "released"),
    }, ensure_ascii=False, default=str))
finally:
    frappe.destroy()
"""
    return container_python(code, stdin_obj={"policy_code": policy_code})


def save_suite_log(suite_name: str, payload: dict[str, Any]) -> str:
    p = RAW_LOG_DIR / f"{suite_name}.json"
    p.write_text(json.dumps(payload, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    return str(p.relative_to(ROOT))
