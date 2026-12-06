"""Cài đặt nguyên mẫu tối thiểu `gate0_commerce` vào sandbox `erpnext-kiemthu` (port 8081, site `poc.kiemthu.local`).

- Đi qua chốt cô lập 5 lớp `assert_poc_isolation()`.
- 0 sửa mã lõi `apps/erpnext` hoặc `apps/frappe`.
- Bảo toàn `poc_tx_ext` và toàn bộ dữ liệu `POC-*`.
- Lưu API key/secret của tài khoản test `gate0-service` và `gate0-staff` ra tệp ngoài repo (`0600`), không in ra stdout.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
POC_DIR = ROOT / "docs" / "requirements-audit" / "erpnext-poc"
GATE0_DIR = Path(__file__).resolve().parent
PROTO_SRC = GATE0_DIR / "prototype" / "gate0_commerce"
sys.path.insert(0, str(POC_DIR))
sys.path.insert(0, str(POC_DIR / "tests_poc"))

from poc_client import COMPANY, container_python  # noqa: E402
from poc_safety import EXPECTED_BACKEND_CONTAINER, EXPECTED_SITE, EXPECTED_URL, assert_poc_isolation  # noqa: E402

PY_CONTAINERS = [
    "erpnext-kiemthu-backend",
    "erpnext-kiemthu-queue-short",
    "erpnext-kiemthu-queue-long",
    "erpnext-kiemthu-scheduler",
]


def _run(cmd: list[str]) -> str:
    p = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if p.returncode != 0:
        raise RuntimeError(f"Command failed ({' '.join(cmd)}): {(p.stderr or p.stdout)[-800:]}")
    return p.stdout.strip()


def install_app_in_containers() -> None:
    app_dest = "/home/frappe/frappe-bench/apps/gate0_commerce"
    for c in PY_CONTAINERS:
        _run(["docker", "exec", "-u", "root", c, "rm", "-rf", app_dest])
        _run(["docker", "cp", str(PROTO_SRC), f"{c}:{app_dest}"])
        _run(["docker", "exec", "-u", "root", c, "chown", "-R", "frappe:frappe", app_dest])
        _run([
            "docker", "exec", c,
            "/home/frappe/frappe-bench/env/bin/pip",
            "install", "--no-deps", "--no-build-isolation", "-e", app_dest,
        ])


def bootstrap_site_and_tokens(token_out: Path) -> dict:
    code = r"""
import json, os, frappe
from frappe.installer import add_to_installed_apps
from frappe.custom.doctype.custom_field.custom_field import create_custom_fields

os.chdir("/home/frappe/frappe-bench/sites")

apps_txt = "/home/frappe/frappe-bench/sites/apps.txt"
lines = [l.strip() for l in open(apps_txt).read().splitlines() if l.strip()]
if "gate0_commerce" not in lines:
    lines.append("gate0_commerce")
    open(apps_txt, "w").write("\n".join(lines) + "\n")

frappe.init(site="poc.kiemthu.local")
frappe.connect()
try:
    if "gate0_commerce" not in frappe.get_installed_apps():
        add_to_installed_apps("gate0_commerce")

    import gate0_commerce.api
    from gate0_commerce.locks import ensure_gate0_tables
    ensure_gate0_tables()

    # 1. Custom Fields cho Sales Order & Sales Order Item (prefix gate0_)
    custom_fields = {
        "Sales Order": [
            {"fieldname": "gate0_cskh_order_id", "label": "Gate0 CSKH Order ID", "fieldtype": "Data", "insert_after": "po_no"},
            {"fieldname": "gate0_idempotency_key", "label": "Gate0 Idempotency Key", "fieldtype": "Data", "insert_after": "gate0_cskh_order_id"},
            {"fieldname": "gate0_promo_code", "label": "Gate0 Promo Code", "fieldtype": "Data", "insert_after": "gate0_idempotency_key"},
            {"fieldname": "gate0_promo_discount_vnd", "label": "Gate0 Promo Discount VND", "fieldtype": "Int", "insert_after": "gate0_promo_code"},
            {"fieldname": "gate0_receiver_name", "label": "Gate0 Receiver Name", "fieldtype": "Data", "allow_on_submit": 1, "insert_after": "gate0_promo_discount_vnd"},
            {"fieldname": "gate0_receiver_phone", "label": "Gate0 Receiver Phone", "fieldtype": "Data", "allow_on_submit": 1, "insert_after": "gate0_receiver_name"},
            {"fieldname": "gate0_shipping_address", "label": "Gate0 Shipping Address", "fieldtype": "Small Text", "allow_on_submit": 1, "insert_after": "gate0_receiver_phone"},
        ],
        "Sales Order Item": [
            {"fieldname": "gate0_line_discount_vnd", "label": "Gate0 Line Discount VND", "fieldtype": "Int", "insert_after": "discount_amount"},
            {"fieldname": "gate0_net_line_total_vnd", "label": "Gate0 Net Line Total VND", "fieldtype": "Int", "insert_after": "gate0_line_discount_vnd"},
        ],
    }
    create_custom_fields(custom_fields, update=True)

    # 2. TI-F02: Property Setter precision=6 CHỈ cho các trường đơn giá của Sales Order Item & Delivery Note Item
    # (KHÔNG đổi precision toàn hệ thống System Settings; cột MariaDB sẵn là decimal(21,9))
    ps_targets = [
        ("Sales Order Item", "rate"),
        ("Sales Order Item", "base_rate"),
        ("Sales Order Item", "net_rate"),
        ("Sales Order Item", "base_net_rate"),
        ("Sales Order Item", "discount_amount"),
        ("Delivery Note Item", "rate"),
        ("Delivery Note Item", "base_rate"),
        ("Delivery Note Item", "net_rate"),
        ("Delivery Note Item", "base_net_rate"),
        ("Delivery Note Item", "discount_amount"),
    ]
    for dt, fn in ps_targets:
        ps_name = f"{dt}-{fn}-precision"
        if frappe.db.exists("Property Setter", ps_name):
            frappe.db.set_value("Property Setter", ps_name, "value", "6")
        else:
            ps = frappe.new_doc("Property Setter")
            ps.doctype_or_field = "DocField"
            ps.doc_type = dt
            ps.field_name = fn
            ps.property = "precision"
            ps.property_type = "Select"
            ps.value = "6"
            ps.insert(ignore_permissions=True)

    # 3. Tạo 2 Role & 2 User thử nghiệm phân quyền chặt (OPS-01 & TI-F03)
    for role_name, desk_acc in [("Gate0 Commerce RPC", 0), ("Gate0 Staff Desk", 1)]:
        if not frappe.db.exists("Role", role_name):
            r = frappe.new_doc("Role")
            r.role_name = role_name
            r.desk_access = desk_acc
            r.insert(ignore_permissions=True)

    # Custom DocPerm: CHỈ read=1, tuyệt đối create=write=submit=cancel=delete=0 trên 5 DocType bảo vệ
    read_only_dts = [
        "Sales Order", "Stock Reservation Entry", "Stock Entry",
        "Delivery Note", "Stock Reconciliation",
        "Item", "Item Price", "Bin", "Warehouse", "Customer", "Price List",
    ]
    for role_name in ("Gate0 Commerce RPC", "Gate0 Staff Desk"):
        for dt in read_only_dts:
            existing = frappe.db.get_value("Custom DocPerm", {"parent": dt, "role": role_name, "permlevel": 0}, "name")
            if existing:
                frappe.db.set_value("Custom DocPerm", existing, {
                    "read": 1, "write": 0, "create": 0, "delete": 0, "submit": 0, "cancel": 0, "amend": 0,
                })
            else:
                cp = frappe.new_doc("Custom DocPerm")
                cp.parent = dt
                cp.parenttype = "DocType"
                cp.parentfield = "permissions"
                cp.role = role_name
                cp.permlevel = 0
                cp.read = 1
                cp.write = 0
                cp.create = 0
                cp.delete = 0
                cp.submit = 0
                cp.cancel = 0
                cp.amend = 0
                cp.insert(ignore_permissions=True)

    tokens = {}
    for email, first_name, role_name, desk_acc in [
        ("gate0-service@kiemthu.local", "Gate0 Service", "Gate0 Commerce RPC", 0),
        ("gate0-staff@kiemthu.local", "Gate0 Staff", "Gate0 Staff Desk", 1),
    ]:
        if not frappe.db.exists("User", email):
            u = frappe.new_doc("User")
            u.email = email
            u.first_name = first_name
            u.enabled = 1
            u.user_type = "System User"
            u.send_welcome_email = 0
            u.append("roles", {"role": role_name})
            u.insert(ignore_permissions=True)
        else:
            u = frappe.get_doc("User", email)
            u.enabled = 1
            u.roles = []
            u.append("roles", {"role": role_name})
            u.save(ignore_permissions=True)
        api_key = u.api_key or frappe.generate_hash(length=15)
        api_secret = frappe.generate_hash(length=15)
        u.api_key = api_key
        u.api_secret = api_secret
        u.save(ignore_permissions=True)
        tokens[email] = {"api_key": api_key, "api_secret": api_secret}

    frappe.db.commit()
    frappe.clear_cache()

    # Xác nhận precision mới của Sales Order Item.rate vs amount
    so_d = frappe.new_doc("Sales Order")
    so_d.currency = "VND"
    so_d.company = "POC Cosmetics Co"
    print(json.dumps({
        "installed_apps": frappe.get_installed_apps(),
        "soi_rate_precision": so_d.precision("rate", "items"),
        "soi_discount_precision": so_d.precision("discount_amount", "items"),
        "soi_amount_precision": so_d.precision("amount", "items"),
        "so_grand_total_precision": so_d.precision("grand_total"),
        "tokens_payload": tokens,
    }))
finally:
    frappe.destroy()
"""
    res = container_python(code)
    tokens = res.pop("tokens_payload")
    token_out.parent.mkdir(parents=True, exist_ok=True)
    token_out.write_text(json.dumps(tokens, indent=2), encoding="utf-8")
    os.chmod(token_out, 0o600)
    return res


def restart_workers() -> None:
    _run(["docker", "restart"] + PY_CONTAINERS)
    time.sleep(5.0)


def main() -> None:
    assert_poc_isolation(
        url=EXPECTED_URL,
        site=EXPECTED_SITE,
        docker_project="erpnext-kiemthu",
        require_site_ready=True,
        expected_company=COMPANY,
    )
    token_out = Path(
        sys.argv[1]
        if len(sys.argv) > 1
        else "/Users/huynhlehoaibao/.gemini/antigravity/brain/90b070c9-d0eb-477d-930c-e4919b000e01/scratch/gate0_tokens.json"
    )
    install_app_in_containers()
    info = bootstrap_site_and_tokens(token_out)
    restart_workers()
    print(json.dumps({"status": "INSTALLED_AND_RESTARTED", **info, "token_file_saved": str(token_out)}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
