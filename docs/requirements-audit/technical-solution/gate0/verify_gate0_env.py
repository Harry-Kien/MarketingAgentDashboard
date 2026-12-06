"""Xác minh an toàn môi trường Gate 0 (Mục 5.1):
- ERPNext sandbox: erpnext-kiemthu (127.0.0.1:8081, site poc.kiemthu.local)
- PostgreSQL test DB: 127.0.0.1:5433/kiemthu (TUYỆT ĐỐI KHÔNG động marketing_agent)
Không in mật khẩu, API key hay secret.
"""
from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

import asyncpg

ROOT = Path(__file__).resolve().parents[4]
POC_DIR = ROOT / "docs" / "requirements-audit" / "erpnext-poc"
sys.path.insert(0, str(POC_DIR))
sys.path.insert(0, str(POC_DIR / "tests_poc"))

from poc_client import COMPANY, WH_DAMAGED, WH_MAIN, bootstrap_clients, container_python  # noqa: E402
from poc_safety import EXPECTED_SITE, EXPECTED_URL, assert_poc_isolation  # noqa: E402

PG_TEST_DSN = "postgresql://agent:agent@127.0.0.1:5433/kiemthu"
FORBIDDEN_PG_DBS = {"marketing_agent", "postgres", "template0", "template1"}


async def verify_pg_kiemthu() -> dict:
    conn = await asyncpg.connect(PG_TEST_DSN)
    try:
        row = await conn.fetchrow("SELECT current_database() AS db, version() AS ver, inet_server_port() AS port")
        db_name = str(row["db"])
        if db_name != "kiemthu" or db_name in FORBIDDEN_PG_DBS:
            raise RuntimeError(f"VI PHẠM AN TOÀN PG: current_database={db_name}")
        return {
            "database": db_name,
            "server_port_internal": row["port"],
            "host_port": 5433,
            "version": str(row["ver"]).split(",")[0],
        }
    finally:
        await conn.close()


def verify_erp_sandbox(token_path: Path) -> dict:
    iso = assert_poc_isolation(
        url=EXPECTED_URL,
        site=EXPECTED_SITE,
        docker_project="erpnext-kiemthu",
        require_site_ready=True,
        expected_company=COMPANY,
    )
    admin, bot = bootstrap_clients(token_path)
    st, ver_body, _ = admin.call_method("frappe.utils.change_log.get_versions", use_get=True)
    if st != 200:
        raise RuntimeError(f"Không đọc được phiên bản ERPNext: HTTP {st}")
    versions = ver_body.get("message", {})

    inspect_code = r"""
import json, os, frappe
os.chdir("/home/frappe/frappe-bench/sites")
frappe.init(site="poc.kiemthu.local")
frappe.connect()
try:
    mdb = frappe.db.sql("SELECT VERSION()")[0][0]
    apps = frappe.get_installed_apps()
    ss = frappe.get_single("Stock Settings")
    sel = frappe.get_single("Selling Settings")
    sys_set = frappe.get_single("System Settings")
    vnd = frappe.db.get_value("Currency", "VND", ["name", "enabled", "fraction_units", "smallest_currency_fraction_value", "number_format"], as_dict=True)
    poc_items = frappe.db.count("Item", {"name": ["like", "POC-%"]})
    gate0_items = frappe.db.count("Item", {"name": ["like", "GATE0-%"]})
    whs = frappe.get_all("Warehouse", filters={"company": "POC Cosmetics Co", "is_group": 0}, pluck="name")
    print(json.dumps({
        "mariadb_version": mdb,
        "installed_apps": apps,
        "stock_settings": {
            "allow_negative_stock": ss.allow_negative_stock,
            "enable_stock_reservation": ss.enable_stock_reservation,
            "allow_partial_reservation": ss.allow_partial_reservation,
            "over_delivery_receipt_allowance": ss.over_delivery_receipt_allowance,
        },
        "selling_settings": {
            "disable_rounded_total": getattr(sel, "disable_rounded_total", None),
            "selling_price_list": getattr(sel, "selling_price_list", None),
        },
        "system_settings": {
            "currency_precision": getattr(sys_set, "currency_precision", None),
            "float_precision": getattr(sys_set, "float_precision", None),
            "rounding_method": getattr(sys_set, "rounding_method", None),
        },
        "vnd_currency": vnd,
        "poc_items_preserved": poc_items,
        "gate0_items_existing": gate0_items,
        "warehouses": whs,
    }, ensure_ascii=False))
finally:
    frappe.destroy()
"""
    internal = container_python(inspect_code)
    st_bot, bot_me, _ = bot.call_method("frappe.auth.get_logged_user", use_get=True)
    return {
        "isolation": iso,
        "versions": {k: v.get("version") for k, v in versions.items()},
        "bot_auth_ok": st_bot == 200 and bot_me.get("message") == "poc-api-bot@kiemthu.local",
        "internal": internal,
        "warehouses_expected": [WH_MAIN, WH_DAMAGED],
    }


def main() -> None:
    token_path = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(
        "/Users/huynhlehoaibao/.gemini/antigravity/brain/90b070c9-d0eb-477d-930c-e4919b000e01/scratch/poc_tokens.json"
    )
    erp_info = verify_erp_sandbox(token_path)
    pg_info = asyncio.run(verify_pg_kiemthu())
    out = {"erpnext_sandbox": erp_info, "pg_kiemthu": pg_info}
    print(json.dumps(out, ensure_ascii=False, indent=2, default=lambda o: getattr(o, "__dict__", str(o))))


if __name__ == "__main__":
    main()
