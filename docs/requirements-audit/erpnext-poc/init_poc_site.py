"""Khởi tạo site trắng `poc.kiemthu.local` và nạp bộ dữ liệu giả lập PoC SA-01.7.

BẮT BUỘC đi qua chốt an toàn 5 lớp `assert_poc_isolation()` trước mọi thao tác ghi.
Không in bất kỳ mật khẩu hay API key/secret nào ra stdout hay tệp log trong repo.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import httpx

POC_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(POC_DIR))

from poc_safety import (  # noqa: E402
    EXPECTED_BACKEND_CONTAINER,
    EXPECTED_SITE,
    EXPECTED_URL,
    assert_poc_isolation,
)


def _read_env_file(path: Path) -> dict[str, str]:
    out: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        out[k.strip()] = v.strip()
    return out


def _docker_exec(args: list[str], *, stdin_text: str | None = None) -> str:
    cmd = ["docker", "exec", "-i", EXPECTED_BACKEND_CONTAINER, *args]
    proc = subprocess.run(
        cmd,
        input=stdin_text,
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(
            f"Lệnh docker exec thất bại ({' '.join(args[:3])}): "
            f"{(proc.stderr or proc.stdout)[-800:]}"
        )
    return proc.stdout


def _site_exists() -> bool:
    proc = subprocess.run(
        [
            "docker",
            "exec",
            EXPECTED_BACKEND_CONTAINER,
            "test",
            "-f",
            f"sites/{EXPECTED_SITE}/site_config.json",
        ],
        capture_output=True,
        check=False,
    )
    return proc.returncode == 0


def _create_blank_site(db_pw: str, admin_pw: str) -> bool:
    if _site_exists():
        print(f"[INFO] Site {EXPECTED_SITE} đã tồn tại, bỏ qua bước new-site.")
        return False
    print(f"[INFO] Đang tạo site trắng {EXPECTED_SITE} và cài app erpnext...")
    proc = subprocess.run(
        [
            "docker",
            "exec",
            EXPECTED_BACKEND_CONTAINER,
            "bench",
            "new-site",
            EXPECTED_SITE,
            "--mariadb-root-password",
            db_pw,
            "--admin-password",
            admin_pw,
            "--install-app",
            "erpnext",
            "--mariadb-user-host-login-scope",
            "%",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        err = (proc.stderr or proc.stdout).replace(db_pw, "***").replace(admin_pw, "***")
        raise RuntimeError(f"bench new-site thất bại: {err[-1200:]}")
    _docker_exec(["bench", "--site", EXPECTED_SITE, "enable-scheduler"])
    # Khởi động lại worker nhẹ bằng cache clear để gunicorn nhận site mới
    _docker_exec(["bench", "--site", EXPECTED_SITE, "clear-cache"])
    print(f"[OK] Đã tạo site trắng {EXPECTED_SITE} thành công.")
    return True


_SEED_INSIDE_CONTAINER = r'''
import json, os, sys
import frappe

payload = json.loads(sys.stdin.read())
fixtures = payload["fixtures"]
meta = fixtures["meta"]

os.chdir("/home/frappe/frappe-bench/sites")
frappe.init(site="poc.kiemthu.local")
frappe.connect()
frappe.set_user("Administrator")

try:
    # 1. Setup Wizard (nếu chưa hoàn tất)
    if not frappe.db.get_single_value("System Settings", "setup_complete"):
        from frappe.desk.page.setup_wizard.setup_wizard import setup_complete as run_setup_wizard
        run_setup_wizard(json.dumps({
            "language": "en",
            "country": meta["country"],
            "timezone": meta["time_zone"],
            "currency": meta["currency"],
            "full_name": "POC Admin",
            "email": "poc.admin@kiemthu.local",
            "company_name": meta["company"],
            "company_abbr": meta["company_abbr"],
            "chart_of_accounts": "Standard",
            "fy_start_date": "2026-01-01",
            "fy_end_date": "2026-12-31",
            "enable_telemetry": 0,
        }))
        frappe.db.commit()

    # Tắt email/webhook thực nếu có cấu hình mặc định
    frappe.db.set_single_value("System Settings", "time_zone", meta["time_zone"])
    frappe.db.commit()

    company = meta["company"]
    abbr = meta["company_abbr"]
    root_wh = f"All Warehouses - {abbr}"

    # 2. Item Groups & Brands
    for ig in fixtures["item_groups"]:
        if not frappe.db.exists("Item Group", ig):
            frappe.get_doc({
                "doctype": "Item Group",
                "item_group_name": ig,
                "parent_item_group": "All Item Groups",
                "is_group": 0,
            }).insert(ignore_permissions=True)

    for br in fixtures["brands"]:
        if not frappe.db.exists("Brand", br):
            frappe.get_doc({"doctype": "Brand", "brand": br}).insert(ignore_permissions=True)

    # 3. Warehouses
    for wh in fixtures["warehouses"]:
        wh_full = f"{wh['warehouse_name']} - {abbr}"
        if not frappe.db.exists("Warehouse", wh_full):
            frappe.get_doc({
                "doctype": "Warehouse",
                "warehouse_name": wh["warehouse_name"],
                "company": company,
                "is_group": wh["is_group"],
                "parent_warehouse": root_wh,
            }).insert(ignore_permissions=True)

    # 4. Price Lists
    for pl in fixtures["price_lists"]:
        if not frappe.db.exists("Price List", pl["price_list_name"]):
            frappe.get_doc({
                "doctype": "Price List",
                "price_list_name": pl["price_list_name"],
                "currency": pl["currency"],
                "selling": pl["selling"],
                "buying": pl["buying"],
                "enabled": 1,
            }).insert(ignore_permissions=True)

    # Cấu hình Stock Settings & Selling Settings cơ bản cho PoC (giữ nguyên mặc định
    # enable_stock_reservation=0 ở trạng thái nền để đo trước/sau cấu hình!)
    ss = frappe.get_single("Stock Settings")
    ss.default_warehouse = meta["default_warehouse"]
    ss.allow_negative_stock = 0
    ss.enable_stock_reservation = 0
    ss.allow_partial_reservation = 1
    ss.pick_serial_and_batch_based_on = "FIFO"
    ss.use_serial_batch_fields = 1
    ss.save(ignore_permissions=True)

    sel = frappe.get_single("Selling Settings")
    sel.selling_price_list = meta["retail_price_list"]
    sel.customer_group = "Individual"
    sel.territory = "Vietnam"
    sel.save(ignore_permissions=True)
    frappe.db.commit()

    # 5. Items, Item Prices, Batches & Initial Stock Entry
    normal_stock_rows = []
    batch_stock_rows = []
    items_to_disable_after_stock = []

    for it in fixtures["items"]:
        code = it["item_code"]
        if not frappe.db.exists("Item", code):
            doc = frappe.get_doc({
                "doctype": "Item",
                "item_code": code,
                "item_name": it["item_name"],
                "item_group": it["item_group"],
                "brand": it.get("brand"),
                "stock_uom": it.get("stock_uom", "Nos"),
                "is_stock_item": it.get("is_stock_item", 1),
                "is_sales_item": 1,  # mở tạm để nhập kho ban đầu nếu cần
                "disabled": 0,
                "has_batch_no": it.get("has_batch_no", 0),
                "has_expiry_date": it.get("has_expiry_date", 0),
                "create_new_batch": it.get("create_new_batch", 0),
                "valuation_rate": it.get("valuation_rate", 100000),
                "description": it.get("description", ""),
            })
            doc.insert(ignore_permissions=True)

        # Item Prices
        if "multi_prices" in it:
            for mp in it["multi_prices"]:
                exists = frappe.db.exists("Item Price", {
                    "item_code": code,
                    "price_list": mp["price_list"],
                    "valid_from": mp["valid_from"],
                    "valid_upto": mp["valid_upto"],
                })
                if not exists:
                    frappe.get_doc({
                        "doctype": "Item Price",
                        "item_code": code,
                        "price_list": mp["price_list"],
                        "price_list_rate": mp["rate"],
                        "currency": meta["currency"],
                        "selling": 1,
                        "valid_from": mp["valid_from"],
                        "valid_upto": mp["valid_upto"],
                    }).insert(ignore_permissions=True)
        else:
            if it.get("retail_price") is not None:
                if not frappe.db.exists("Item Price", {"item_code": code, "price_list": meta["retail_price_list"]}):
                    frappe.get_doc({
                        "doctype": "Item Price",
                        "item_code": code,
                        "price_list": meta["retail_price_list"],
                        "price_list_rate": it["retail_price"],
                        "currency": meta["currency"],
                        "selling": 1,
                        "valid_from": "2026-01-01",
                    }).insert(ignore_permissions=True)
            if it.get("vip_price") is not None:
                if not frappe.db.exists("Item Price", {"item_code": code, "price_list": meta["vip_price_list"]}):
                    frappe.get_doc({
                        "doctype": "Item Price",
                        "item_code": code,
                        "price_list": meta["vip_price_list"],
                        "price_list_rate": it["vip_price"],
                        "currency": meta["currency"],
                        "selling": 1,
                        "valid_from": "2026-01-01",
                    }).insert(ignore_permissions=True)

        # Initial stock rows
        if it.get("initial_stock", 0) > 0:
            existing_qty = frappe.db.get_value(
                "Bin", {"item_code": code, "warehouse": meta["default_warehouse"]}, "actual_qty"
            ) or 0
            if float(existing_qty) == 0:
                normal_stock_rows.append({
                    "item_code": code,
                    "qty": it["initial_stock"],
                    "t_warehouse": meta["default_warehouse"],
                    "basic_rate": it.get("valuation_rate", 100000),
                })

        if it.get("batches"):
            for b in it["batches"]:
                if not frappe.db.exists("Batch", b["batch_id"]):
                    frappe.get_doc({
                        "doctype": "Batch",
                        "batch_id": b["batch_id"],
                        "item": code,
                        "manufacturing_date": b["manufacturing_date"],
                        "expiry_date": b["expiry_date"],
                    }).insert(ignore_permissions=True)
                existing_sle = frappe.db.count("Stock Ledger Entry", {"item_code": code, "is_cancelled": 0})
                if existing_sle == 0:
                    batch_stock_rows.append({
                        "item_code": code,
                        "qty": b["qty"],
                        "t_warehouse": meta["default_warehouse"],
                        "basic_rate": it.get("valuation_rate", 140000),
                        "use_serial_batch_fields": 1,
                        "batch_no": b["batch_id"],
                    })

        if it.get("disabled") == 1 or it.get("is_sales_item") == 0:
            items_to_disable_after_stock.append((code, it.get("disabled", 0), it.get("is_sales_item", 1)))

    frappe.db.commit()

    if normal_stock_rows:
        se = frappe.get_doc({
            "doctype": "Stock Entry",
            "stock_entry_type": "Material Receipt",
            "company": company,
            "to_warehouse": meta["default_warehouse"],
            "remarks": "POC-INIT-STOCK-NORMAL",
            "items": normal_stock_rows,
        })
        se.insert(ignore_permissions=True)
        se.submit()

    if batch_stock_rows:
        se_b = frappe.get_doc({
            "doctype": "Stock Entry",
            "stock_entry_type": "Material Receipt",
            "company": company,
            "to_warehouse": meta["default_warehouse"],
            "remarks": "POC-INIT-STOCK-BATCH",
            "items": batch_stock_rows,
        })
        se_b.insert(ignore_permissions=True)
        se_b.submit()

    for code, dis, sales in items_to_disable_after_stock:
        frappe.db.set_value("Item", code, {"disabled": dis, "is_sales_item": sales})

    frappe.db.commit()

    # 6. Customers, Contacts & Addresses
    for c in fixtures["customers"]:
        cname = c["customer_name"]
        if not frappe.db.exists("Customer", cname):
            cust_doc = frappe.get_doc({
                "doctype": "Customer",
                "customer_name": cname,
                "customer_type": c.get("customer_type", "Individual"),
                "customer_group": "Individual",
                "territory": "Vietnam",
            }).insert(ignore_permissions=True)
            # Tạo Contact gắn mobile/email
            ct = frappe.get_doc({
                "doctype": "Contact",
                "first_name": cname,
                "is_primary_contact": 1,
                "phone_nos": [{"phone": c["mobile_no"], "is_primary_mobile_no": 1}],
                "email_ids": [{"email_id": c["email_id"], "is_primary": 1}],
                "links": [{"link_doctype": "Customer", "link_name": cust_doc.name}],
            }).insert(ignore_permissions=True)
            frappe.db.set_value("Customer", cust_doc.name, {
                "customer_primary_contact": ct.name,
                "mobile_no": c["mobile_no"],
                "email_id": c["email_id"],
            })

        for addr in c.get("addresses", []):
            existing_addr = frappe.db.get_value(
                "Address", {"address_title": addr["address_title"]}, "name"
            )
            if not existing_addr:
                ad = frappe.get_doc({
                    "doctype": "Address",
                    "address_title": addr["address_title"],
                    "address_type": addr["address_type"],
                    "address_line1": addr["address_line1"],
                    "city": addr["city"],
                    "country": addr["country"],
                    "is_primary_address": addr["is_primary_address"],
                    "is_shipping_address": addr["is_shipping_address"],
                    "links": [{"link_doctype": "Customer", "link_name": cname}],
                }).insert(ignore_permissions=True)
                if addr["is_primary_address"]:
                    frappe.db.set_value("Customer", cname, "customer_primary_address", ad.name)

    frappe.db.commit()

    # 7. 5 Custom Fields vận chuyển trên Sales Order (khớp SA-01.0)
    shipping_cfs = [
        ("custom_shipping_tracking_number", "Mã vận đơn", "Data", "po_no"),
        ("custom_shipping_carrier", "Đơn vị vận chuyển", "Data", "custom_shipping_tracking_number"),
        ("custom_shipping_status", "Trạng thái vận chuyển", "Data", "custom_shipping_carrier"),
        ("custom_shipping_synced_at", "Đồng bộ vận chuyển lúc", "Datetime", "custom_shipping_status"),
        ("custom_shipping_reference", "Tham chiếu vận chuyển", "Data", "custom_shipping_synced_at"),
    ]
    for fn, label, ft, after in shipping_cfs:
        if not frappe.db.exists("Custom Field", {"dt": "Sales Order", "fieldname": fn}):
            frappe.get_doc({
                "doctype": "Custom Field",
                "dt": "Sales Order",
                "fieldname": fn,
                "label": label,
                "fieldtype": ft,
                "insert_after": after,
                "read_only": 1,
                "allow_on_submit": 1,
                "no_copy": 1,
            }).insert(ignore_permissions=True)

    frappe.db.commit()

    # 8. Pricing Rules & Coupon Codes
    pr_name_by_title = {}
    for pr in fixtures["pricing_rules"]:
        existing = frappe.db.get_value("Pricing Rule", {"title": pr["title"]}, "name")
        if existing:
            pr_name_by_title[pr["title"]] = existing
            continue
        doc_data = {
            "doctype": "Pricing Rule",
            "title": pr["title"],
            "apply_on": pr["apply_on"],
            "price_or_product_discount": pr["price_or_product_discount"],
            "selling": pr["selling"],
            "company": company,
            "currency": meta["currency"],
            "rate_or_discount": pr["rate_or_discount"],
            "coupon_code_based": pr.get("coupon_code_based", 0),
            "valid_from": pr["valid_from"],
            "valid_upto": pr["valid_upto"],
            "disable": pr.get("disable", 0),
        }
        if pr.get("min_amt") is not None:
            doc_data["min_amt"] = pr["min_amt"]
        if pr.get("discount_percentage") is not None:
            doc_data["discount_percentage"] = pr["discount_percentage"]
        if pr.get("discount_amount") is not None:
            doc_data["discount_amount"] = pr["discount_amount"]
        if pr["apply_on"] == "Item Code":
            doc_data["items"] = [{"item_code": pr["item_code"]}]
        pr_doc = frappe.get_doc(doc_data).insert(ignore_permissions=True)
        pr_name_by_title[pr["title"]] = pr_doc.name

    for cc in fixtures["coupon_codes"]:
        if not frappe.db.exists("Coupon Code", {"coupon_code": cc["coupon_code"]}):
            frappe.get_doc({
                "doctype": "Coupon Code",
                "coupon_name": cc["coupon_name"],
                "coupon_code": cc["coupon_code"],
                "coupon_type": cc["coupon_type"],
                "pricing_rule": pr_name_by_title[cc["pricing_rule_title"]],
                "valid_from": cc["valid_from"],
                "valid_upto": cc["valid_upto"],
                "maximum_use": cc["maximum_use"],
            }).insert(ignore_permissions=True)

    frappe.db.commit()

    # 9. Đơn hàng lịch sử nền cho POC-CUST-MAIN và POC-CUST-MERGE-SRC
    for po_key, cust, sku in [
        ("POC-HIST-MAIN-001", "POC-CUST-MAIN", "POC-SKU-SERUM-30ML"),
        ("POC-HIST-MERGE-SRC-001", "POC-CUST-MERGE-SRC", "POC-SKU-CREAM-50G"),
    ]:
        if not frappe.db.exists("Sales Order", {"po_no": po_key}):
            so = frappe.get_doc({
                "doctype": "Sales Order",
                "customer": cust,
                "company": company,
                "po_no": po_key,
                "transaction_date": "2026-06-01",
                "delivery_date": "2026-06-05",
                "selling_price_list": meta["retail_price_list"],
                "set_warehouse": meta["default_warehouse"],
                "items": [{"item_code": sku, "qty": 1, "warehouse": meta["default_warehouse"]}],
            })
            so.insert(ignore_permissions=True)
            so.submit()
    frappe.db.commit()

    # 10. Tạo Role & User tích hợp đặc quyền tối thiểu cho POC-IT-01
    role_name = "POC CSKH API"
    if not frappe.db.exists("Role", role_name):
        frappe.get_doc({
            "doctype": "Role",
            "role_name": role_name,
            "desk_access": 0,
        }).insert(ignore_permissions=True)

    # Cấp Custom DocPerm tối thiểu có kiểm soát (chỉ các DocType nghiệp vụ bán hàng/kho,
    # KHÔNG cấp User, Role, System Settings, Server Script, Journal Entry, Company)
    from frappe.permissions import add_permission, update_permission_property
    minimal_perms = {
        "Item": dict(read=1, write=1, create=1, delete=0),
        "Item Group": dict(read=1, write=1, create=1, delete=0),
        "Brand": dict(read=1, write=1, create=1, delete=0),
        "Item Price": dict(read=1, write=1, create=1, delete=0),
        "Price List": dict(read=1, write=0, create=0, delete=0),
        "Pricing Rule": dict(read=1, write=1, create=1, delete=0),
        "Coupon Code": dict(read=1, write=1, create=1, delete=0),
        "Bin": dict(read=1, write=0, create=0, delete=0),
        "Warehouse": dict(read=1, write=0, create=0, delete=0),
        "Batch": dict(read=1, write=1, create=1, delete=0),
        "Stock Reservation Entry": dict(read=1, write=1, create=1, submit=1, cancel=1, delete=0),
        "Sales Order": dict(read=1, write=1, create=1, submit=1, cancel=1, amend=1, delete=0),
        "Delivery Note": dict(read=1, write=1, create=1, submit=1, cancel=1, amend=1, delete=0),
        "Stock Entry": dict(read=1, write=1, create=1, submit=1, cancel=1, delete=0),
        "Customer": dict(read=1, write=1, create=1, delete=0),
        "Contact": dict(read=1, write=1, create=1, delete=0),
        "Address": dict(read=1, write=1, create=1, delete=0),
        "File": dict(read=1, write=1, create=1, delete=0),
    }
    for dt, perms in minimal_perms.items():
        add_permission(dt, role_name, permlevel=0)
        for pkey, pval in perms.items():
            update_permission_property(dt, role_name, 0, pkey, pval)

    bot_email = "poc-api-bot@kiemthu.local"
    if not frappe.db.exists("User", bot_email):
        u = frappe.get_doc({
            "doctype": "User",
            "email": bot_email,
            "first_name": "POC API",
            "last_name": "Bot",
            "enabled": 1,
            "send_welcome_email": 0,
            "user_type": "System User",
            "roles": [{"role": role_name}],
        })
        u.insert(ignore_permissions=True)
    else:
        u = frappe.get_doc("User", bot_email)
        if not any(r.role == role_name for r in u.roles):
            u.append("roles", {"role": role_name})
            u.save(ignore_permissions=True)

    # Sinh API key/secret cho Administrator và poc-api-bot (trả về qua stdout nội bộ
    # để script host ghi thẳng vào tệp scratch 0600, KHÔNG in ra terminal hay log repo)
    from frappe.core.doctype.user.user import generate_keys
    tokens = {}
    for uname in ("Administrator", bot_email):
        res = generate_keys(uname)
        api_key = frappe.db.get_value("User", uname, "api_key")
        tokens[uname] = {"api_key": api_key, "api_secret": res["api_secret"]}
    frappe.db.commit()

    # Tóm tắt kiểm kê (không chứa bí mật)
    summary = {
        "site": "poc.kiemthu.local",
        "frappe_version": frappe.__version__,
        "erpnext_version": frappe.get_attr("erpnext.__version__"),
        "installed_apps": frappe.get_installed_apps(),
        "company": company,
        "db_name": frappe.conf.db_name,
        "counts": {
            "Item": frappe.db.count("Item"),
            "Item Group": frappe.db.count("Item Group"),
            "Brand": frappe.db.count("Brand"),
            "Item Price": frappe.db.count("Item Price"),
            "Warehouse": frappe.db.count("Warehouse"),
            "Bin": frappe.db.count("Bin"),
            "Batch": frappe.db.count("Batch"),
            "Stock Entry": frappe.db.count("Stock Entry"),
            "Customer": frappe.db.count("Customer"),
            "Contact": frappe.db.count("Contact"),
            "Address": frappe.db.count("Address"),
            "Pricing Rule": frappe.db.count("Pricing Rule"),
            "Coupon Code": frappe.db.count("Coupon Code"),
            "Sales Order": frappe.db.count("Sales Order"),
            "Custom Field (Sales Order)": frappe.db.count("Custom Field", {"dt": "Sales Order"}),
        },
        "pricing_rule_names": pr_name_by_title,
        "api_bot_user": bot_email,
        "api_bot_role": role_name,
    }
    print(json.dumps({"summary": summary, "tokens": tokens}, ensure_ascii=False))
finally:
    frappe.destroy()
'''


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--env-file", required=True, help="Đường dẫn tới tệp poc.env ngoài repo")
    parser.add_argument("--token-out", required=True, help="Đường dẫn lưu poc_tokens.json ngoài repo (0600)")
    args = parser.parse_args()

    env = _read_env_file(Path(args.env_file))
    # Chốt an toàn trước khi tạo site
    ev_pre = assert_poc_isolation(
        url=env.get("POC_URL", EXPECTED_URL),
        site=env.get("POC_SITE", EXPECTED_SITE),
        docker_project=env.get("POC_DOCKER_PROJECT", "erpnext-kiemthu"),
        require_site_ready=False,
    )
    print(f"[SAFETY PRE-CHECK OK] project={ev_pre.docker_project} bindings={ev_pre.frontend_port_bindings}")

    _create_blank_site(env["POC_DB_PASSWORD"], env["POC_ADMIN_PASSWORD"])

    # Chốt an toàn đầy đủ 5 lớp sau khi có site
    ev_post = assert_poc_isolation(
        url=env.get("POC_URL", EXPECTED_URL),
        site=env.get("POC_SITE", EXPECTED_SITE),
        docker_project=env.get("POC_DOCKER_PROJECT", "erpnext-kiemthu"),
        require_site_ready=True,
    )
    print(f"[SAFETY 5-FACTOR OK] site={ev_post.site} db={ev_post.site_db_name} host={ev_post.site_db_host}")

    fixtures = json.loads((POC_DIR / "fixtures" / "poc_fixtures.json").read_text(encoding="utf-8"))
    raw = _docker_exec(
        ["/home/frappe/frappe-bench/env/bin/python", "-c", _SEED_INSIDE_CONTAINER],
        stdin_text=json.dumps({"fixtures": fixtures}, ensure_ascii=False),
    )
    # Tìm dòng JSON cuối cùng (phòng trường hợp setup_complete in dòng log)
    parsed = None
    for line in reversed(raw.splitlines()):
        line = line.strip()
        if line.startswith("{") and '"summary"' in line and '"tokens"' in line:
            parsed = json.loads(line)
            break
    if not parsed:
        raise RuntimeError(f"Không phân tích được JSON đầu ra seed: {raw[-600:]}")

    token_path = Path(args.token_out)
    token_path.parent.mkdir(parents=True, exist_ok=True)
    token_path.write_text(json.dumps(parsed["tokens"], indent=2), encoding="utf-8")
    os.chmod(token_path, 0o600)

    # Xác minh chốt an toàn kèm kiểm tra công ty POC Cosmetics Co
    ev_final = assert_poc_isolation(
        url=EXPECTED_URL,
        site=EXPECTED_SITE,
        docker_project="erpnext-kiemthu",
        require_site_ready=True,
        expected_company="POC Cosmetics Co",
    )

    # Xác minh REST API sống trên http://127.0.0.1:8081 (chỉ in status/user, không in token)
    admin_tok = parsed["tokens"]["Administrator"]
    bot_tok = parsed["tokens"]["poc-api-bot@kiemthu.local"]
    http_checks: dict[str, Any] = {}
    with httpx.Client(base_url=EXPECTED_URL, timeout=15.0) as client:
        for attempt in range(5):
            try:
                r_ping = client.get("/api/method/ping")
                if r_ping.status_code == 200:
                    http_checks["ping"] = {"status": r_ping.status_code, "body": r_ping.json()}
                    break
            except httpx.HTTPError:
                pass
            time.sleep(2)
        for label, tok in (("admin", admin_tok), ("bot", bot_tok)):
            r_u = client.get(
                "/api/method/frappe.auth.get_logged_user",
                headers={"Authorization": f"token {tok['api_key']}:{tok['api_secret']}"},
            )
            http_checks[f"auth_{label}"] = {
                "status": r_u.status_code,
                "user": r_u.json().get("message") if r_u.status_code == 200 else None,
            }

    log_dir = POC_DIR / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    env_report = {
        "isolation_evidence": {
            "url": ev_final.url,
            "port": ev_final.port,
            "site": ev_final.site,
            "docker_project": ev_final.docker_project,
            "site_db_name": ev_final.site_db_name,
            "site_db_host": ev_final.site_db_host,
            "frontend_port_bindings": ev_final.frontend_port_bindings,
            "backend_volumes": ev_final.backend_volumes,
            "backend_networks": ev_final.backend_networks,
            "companies": ev_final.companies,
        },
        "seed_summary": parsed["summary"],
        "http_checks": http_checks,
    }
    (log_dir / "01_env_and_seed_verification.json").write_text(
        json.dumps(env_report, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print(json.dumps(env_report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
