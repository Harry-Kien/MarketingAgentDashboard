"""Script cài đặt idempotent cho Thin Custom Frappe App `cskh_commerce` (WP-PE-01 / B1-Lean).

Tính năng chính:
- Bảo vệ cô lập 5 lớp (`assert_poc_isolation`) trên môi trường kiểm thử `erpnext-kiemthu`
  (cổng `8081`, site `poc.kiemthu.local`, nghiêm cấm `nexterp:8080` và `marketing_agent`).
- Kiểm tra dependency, trạng thái container, site và app trước khi ghi cấu hình.
- Cài đặt mã nguồn `erpnext_app/cskh_commerce` vào toàn bộ container Python và `configurator`
  mà không sửa ERPNext/Frappe Core.
- Thiết lập phân quyền tối thiểu `OPS-01` (`CSKH Commerce API`, `CSKH Staff Desk`, khóa quyền ghi
  trực tiếp trên các vai trò Desk vận hành, Data Import và Bulk Update), bảng kiểm toán `DA-06`
  và danh sách `cskh_commerce_api_users` trong `site_config.json`.
- Chạy lại nhiều lần hoàn toàn idempotent: không tạo trùng vai trò/Custom DocPerm/bảng và giữ
  nguyên API Key/Secret hiện hành trừ khi truyền cờ `--rotate-secrets`.
- Không bao giờ đưa bí mật vào source code và không in API Key/Secret ra stdout.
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

ROOT = Path(__file__).resolve().parents[1]
APP_SRC = ROOT / "erpnext_app" / "cskh_commerce"
POC_DIR = ROOT / "docs" / "requirements-audit" / "erpnext-poc"
DEFAULT_TOKEN_FILE = Path.home() / ".config" / "cskh_commerce" / "tokens.poc.kiemthu.local.json"

PY_CONTAINERS_DEFAULT = [
    "erpnext-kiemthu-backend",
    "erpnext-kiemthu-queue-short",
    "erpnext-kiemthu-queue-long",
    "erpnext-kiemthu-scheduler",
]
CONFIGURATOR_CONTAINER_DEFAULT = "erpnext-kiemthu-configurator"
APP_DEST = "/home/frappe/frappe-bench/apps/cskh_commerce"

sys.path.insert(0, str(POC_DIR))
from poc_safety import (  # noqa: E402
    EXPECTED_BACKEND_CONTAINER,
    EXPECTED_SITE,
    EXPECTED_URL,
    assert_poc_isolation,
)


def _run(cmd: list[str], *, stdin_text: str | None = None) -> str:
    proc = subprocess.run(
        cmd,
        input=stdin_text,
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        err = (proc.stderr or proc.stdout).strip()[-900:]
        raise RuntimeError(f"Lệnh thất bại ({' '.join(cmd[:5])}): {err}")
    return proc.stdout.strip()


def _container_exists(name: str) -> bool:
    proc = subprocess.run(
        ["docker", "inspect", name],
        capture_output=True,
        text=True,
        check=False,
    )
    return proc.returncode == 0


def _container_running(name: str) -> bool:
    proc = subprocess.run(
        ["docker", "inspect", "-f", "{{.State.Status}}", name],
        capture_output=True,
        text=True,
        check=False,
    )
    return proc.returncode == 0 and proc.stdout.strip() == "running"


def check_prerequisites(
    *,
    url: str,
    site: str,
    py_containers: list[str],
    expected_company: str | None,
) -> dict[str, Any]:
    """Kiểm tra chặt nguồn App, chốt cô lập 5 lớp, container và cấu trúc site trước khi cài."""
    required_files = [
        APP_SRC / "pyproject.toml",
        APP_SRC / "cskh_commerce" / "__init__.py",
        APP_SRC / "cskh_commerce" / "hooks.py",
        APP_SRC / "cskh_commerce" / "guards.py",
        APP_SRC / "cskh_commerce" / "locks.py",
        APP_SRC / "cskh_commerce" / "schema.py",
        APP_SRC / "cskh_commerce" / "pricing.py",
        APP_SRC / "cskh_commerce" / "inventory_rpc.py",
        APP_SRC / "cskh_commerce" / "promo_rpc.py",
        APP_SRC / "cskh_commerce" / "order_rpc.py",
        APP_SRC / "cskh_commerce" / "api.py",
    ]
    missing = [str(p.relative_to(ROOT)) for p in required_files if not p.is_file()]
    if missing:
        raise FileNotFoundError(f"Thiếu tệp nguồn cskh_commerce: {missing}")

    iso = assert_poc_isolation(
        url=url,
        site=site,
        docker_project="erpnext-kiemthu",
        require_site_ready=True,
        expected_company=expected_company,
    )

    stopped = [c for c in py_containers if not _container_running(c)]
    if stopped:
        raise RuntimeError(f"Các container Python kiểm thử chưa chạy: {stopped}")

    return {
        "site": iso.site,
        "url": iso.url,
        "site_db_name": iso.site_db_name,
        "docker_project": iso.docker_project,
        "companies": iso.companies,
    }


def install_app_in_containers(
    *,
    py_containers: list[str],
    configurator_container: str | None,
) -> dict[str, Any]:
    """Chép sạch mã `cskh_commerce` và cài editable package vào các container (0 sửa core ERPNext)."""
    installed_in: list[str] = []
    for cname in py_containers:
        _run(["docker", "exec", "-u", "root", cname, "rm", "-rf", APP_DEST])
        _run(["docker", "cp", str(APP_SRC), f"{cname}:{APP_DEST}"])
        _run(["docker", "exec", "-u", "root", cname, "chown", "-R", "frappe:frappe", APP_DEST])
        _run(
            [
                "docker",
                "exec",
                cname,
                "/home/frappe/frappe-bench/env/bin/pip",
                "install",
                "--no-deps",
                "--no-build-isolation",
                "-e",
                APP_DEST,
            ]
        )
        installed_in.append(cname)

    # Đồng bộ cả vào container configurator (kể cả khi đang stopped) để `ls -1 apps > sites/apps.txt`
    # không xóa mất `cskh_commerce` nếu configurator được khởi chạy lại.
    configurator_synced = False
    if configurator_container and _container_exists(configurator_container):
        _run(["docker", "cp", str(APP_SRC), f"{configurator_container}:{APP_DEST}"])
        configurator_synced = True

    return {
        "installed_in_containers": installed_in,
        "configurator_synced": configurator_synced,
    }


def _bootstrap_inside_backend(
    *,
    backend_container: str,
    site: str,
    company: str,
    api_email: str,
    staff_email: str,
    rotate_secrets: bool,
    supersede_gate0_hooks: bool,
) -> dict[str, Any]:
    """Đăng ký App trên site, khởi tạo schema WP-PE-02, phân quyền OPS-01, bảng DA-06 và service users."""
    params = {
        "site": site,
        "company": company,
        "api_email": api_email,
        "staff_email": staff_email,
        "rotate_secrets": bool(rotate_secrets),
        "supersede_gate0_hooks": bool(supersede_gate0_hooks),
    }

    py_script = r"""
import json
import os
import sys
import frappe
from frappe.installer import add_to_installed_apps, remove_from_installed_apps
from frappe.permissions import setup_custom_perms
from frappe.utils.password import get_decrypted_password

cfg = json.loads(sys.stdin.read())
site = cfg["site"]
company = cfg["company"]
api_email = cfg["api_email"]
staff_email = cfg["staff_email"]
rotate_secrets = bool(cfg["rotate_secrets"])
supersede_gate0 = bool(cfg["supersede_gate0_hooks"])

os.chdir("/home/frappe/frappe-bench/sites")

# 1. Cập nhật sites/apps.txt idempotent (không xóa dữ liệu bảng Gate 0; chỉ bỏ đăng ký hook prototype)
apps_txt_path = "/home/frappe/frappe-bench/sites/apps.txt"
raw_apps = [line.strip() for line in open(apps_txt_path, encoding="utf-8").read().splitlines() if line.strip()]
seen = set()
new_apps = []
for a in raw_apps:
    if supersede_gate0 and a == "gate0_commerce":
        continue
    if a not in seen:
        seen.add(a)
        new_apps.append(a)
if "cskh_commerce" not in seen:
    new_apps.append("cskh_commerce")
with open(apps_txt_path, "w", encoding="utf-8") as f:
    f.write("\n".join(new_apps) + "\n")

# 2. Cập nhật site_config.json (cskh_commerce_api_users) giữ nguyên các khóa hiện có
site_cfg_path = f"/home/frappe/frappe-bench/sites/{site}/site_config.json"
with open(site_cfg_path, encoding="utf-8") as f:
    site_cfg = json.load(f)
existing_api_users = list(site_cfg.get("cskh_commerce_api_users") or [])
if api_email not in existing_api_users:
    existing_api_users.append(api_email)
site_cfg["cskh_commerce_api_users"] = sorted(set(existing_api_users))
with open(site_cfg_path, "w", encoding="utf-8") as f:
    json.dump(site_cfg, f, indent=1)
    f.write("\n")

frappe.init(site=site)
frappe.connect()
try:
    installed_before = list(frappe.get_installed_apps())
    if supersede_gate0 and "gate0_commerce" in installed_before:
        # Chỉ gỡ đăng ký hook prototype trên site kiểm thử; giữ nguyên 100% bảng tabGate0* & dữ liệu GATE0-*
        remove_from_installed_apps("gate0_commerce")
    if "cskh_commerce" not in frappe.get_installed_apps():
        add_to_installed_apps("cskh_commerce")

    from cskh_commerce.locks import ensure_break_glass_audit_table
    from cskh_commerce.schema import bootstrap_wp_pe_02_schema

    ensure_break_glass_audit_table()
    # 2b. Khởi tạo idempotent toàn bộ schema WP-PE-02 (5 Custom DocType, 3 bảng khóa InnoDB,
    # composite indexes, Custom Fields SP-10/C360/SO/DN, Property Setter TD-01, Stock Settings & WH_MAIN/WH_DAMAGED)
    schema_result = bootstrap_wp_pe_02_schema(company=company)

    # Đồng bộ tên kho chuẩn vào site_config.json (giữ nguyên mọi khóa hiện có)
    site_cfg["cskh_commerce_warehouses"] = schema_result["stock_and_warehouses"]["warehouses"]
    with open(site_cfg_path, "w", encoding="utf-8") as f:
        json.dump(site_cfg, f, indent=1)
        f.write("\n")

    # 3. Khởi tạo 2 vai trò chuẩn OPS-01 (idempotent)
    API_ROLE = "CSKH Commerce API"
    STAFF_ROLE = "CSKH Staff Desk"
    for role_name, desk_access in [(API_ROLE, 0), (STAFF_ROLE, 1)]:
        if not frappe.db.exists("Role", role_name):
            r = frappe.new_doc("Role")
            r.role_name = role_name
            r.desk_access = desk_access
            r.insert(ignore_permissions=True)
        else:
            frappe.db.set_value("Role", role_name, "desk_access", desk_access)

    # 4. Cấu hình Custom DocPerm theo nguyên tắc quyền tối thiểu & khóa cứng đường ghi Desk/Import/Bulk
    # Nhóm A: 5 DocType giao dịch + 2 DocType khuyến mãi ERPNext + kho/bảng giá (tuyệt đối read-only cho mọi vai trò thường)
    LOCKED_READ_ONLY_DTS = [
        "Sales Order",
        "Stock Reservation Entry",
        "Stock Entry",
        "Delivery Note",
        "Stock Reconciliation",
        "Pricing Rule",
        "Coupon Code",
        "CSKH Promotion Policy",
        "CSKH Coupon Usage",
        "CSKH Stock Discrepancy Event",
        "Bin",
        "Warehouse",
        "Stock Ledger Entry",
        "Price List",
    ]
    # Nhóm B: Master data cho phép CSKH Commerce API ghi qua Native REST (Item & Item Price có hook khóa dùng chung)
    API_CONTROLLED_WRITE_DTS = [
        "Item",
        "Item Price",
        "Item Group",
        "Brand",
        "File",
        "Customer",
        "Contact",
        "Address",
    ]
    # Nhóm C: Danh mục tra cứu phụ trợ chỉ đọc cho CSKH Commerce API
    API_EXTRA_READ_DTS = [
        "Company",
        "UOM",
        "Currency",
        "Customer Group",
        "Territory",
        "Batch",
    ]
    # Nhóm D: Công cụ nhập/sửa hàng loạt phải khóa quyền ghi/tạo cho toàn bộ vai trò vận hành & API
    BULK_TOOL_DTS = [
        "Data Import",
        "Bulk Update",
    ]

    NON_API_LOCKDOWN_ROLES = {
        "Sales User", "Sales Manager", "Sales Master Manager",
        "Stock User", "Stock Manager", "Item Manager",
        "Purchase User", "Purchase Manager", "Purchase Master Manager",
        "Accounts User", "Accounts Manager",
        "Delivery User", "Delivery Manager",
        "Manufacturing User", "Manufacturing Manager",
        "Maintenance User", "Maintenance Manager",
        "Website Manager", "Desk User", "Employee", "All",
        "CSKH Staff Desk", "Gate0 Staff Desk", "Gate0 Commerce RPC", "POC CSKH API",
    }

    def _upsert_custom_perm(dt: str, role: str, perm_values: dict) -> None:
        rows = frappe.get_all(
            "Custom DocPerm",
            filters={"parent": dt, "role": role, "permlevel": 0},
            fields=["name"],
            order_by="creation asc",
        )
        if rows:
            keep = rows[0]["name"]
            # Dọn bản ghi Custom DocPerm trùng lặp (nếu có) để bảo đảm idempotent sạch
            for extra in rows[1:]:
                frappe.delete_doc("Custom DocPerm", extra["name"], ignore_permissions=True)
            frappe.db.set_value("Custom DocPerm", keep, perm_values)
        else:
            cp = frappe.new_doc("Custom DocPerm")
            cp.parent = dt
            cp.parenttype = "DocType"
            cp.parentfield = "permissions"
            cp.role = role
            cp.permlevel = 0
            for k, v in perm_values.items():
                setattr(cp, k, v)
            cp.insert(ignore_permissions=True)

    # Khởi tạo Custom DocPerm từ quyền gốc nếu DocType chưa có Custom DocPerm
    all_managed_dts = LOCKED_READ_ONLY_DTS + API_CONTROLLED_WRITE_DTS + API_EXTRA_READ_DTS + BULK_TOOL_DTS
    for dt in all_managed_dts:
        if not frappe.db.exists("DocType", dt):
            continue
        if not frappe.db.exists("Custom DocPerm", {"parent": dt}):
            setup_custom_perms(dt)

    # Khóa ghi trên mọi vai trò vận hành/cũ đối với DocType thương mại, kho, giá, khuyến mãi & Bulk/Import
    zero_mut_fields = {
        "write": 0, "create": 0, "delete": 0, "submit": 0,
        "cancel": 0, "amend": 0, "import": 0,
    }
    lockdown_targets = LOCKED_READ_ONLY_DTS + ["Item", "Item Price"] + BULK_TOOL_DTS
    for dt in lockdown_targets:
        if not frappe.db.exists("DocType", dt):
            continue
        existing_rows = frappe.get_all(
            "Custom DocPerm",
            filters={"parent": dt},
            fields=["name", "role", "permlevel"],
        )
        for row in existing_rows:
            if row["role"] in NON_API_LOCKDOWN_ROLES or (dt in BULK_TOOL_DTS and row["role"] != "System Manager"):
                frappe.db.set_value("Custom DocPerm", row["name"], zero_mut_fields)
            elif dt in LOCKED_READ_ONLY_DTS and row["role"] == "System Manager":
                # Ngay cả System Manager thường cũng chỉ đọc trực tiếp trên 5 DocType giao dịch & KM (break-glass chỉ qua Administrator)
                frappe.db.set_value("Custom DocPerm", row["name"], {**zero_mut_fields, "read": 1})

    # Cấp quyền tối thiểu cho CSKH Commerce API
    ro_perm = {"read": 1, **zero_mut_fields, "select": 1, "report": 1}
    master_rw_perm = {"read": 1, "create": 1, "write": 1, "delete": 0, "submit": 0, "cancel": 0, "amend": 0, "import": 0, "select": 1}
    no_access_perm = {"read": 0, **zero_mut_fields, "select": 0, "report": 0}

    for dt in LOCKED_READ_ONLY_DTS + API_EXTRA_READ_DTS:
        if frappe.db.exists("DocType", dt):
            _upsert_custom_perm(dt, API_ROLE, ro_perm)
    for dt in API_CONTROLLED_WRITE_DTS:
        if frappe.db.exists("DocType", dt):
            _upsert_custom_perm(dt, API_ROLE, master_rw_perm)
    for dt in BULK_TOOL_DTS:
        if frappe.db.exists("DocType", dt):
            _upsert_custom_perm(dt, API_ROLE, no_access_perm)

    # Cấp quyền chỉ đọc trên Desk cho CSKH Staff Desk
    staff_view_dts = [
        "Item", "Item Price", "Item Group", "Brand", "Price List",
        "Bin", "Warehouse", "Stock Ledger Entry",
        "Sales Order", "Delivery Note", "Stock Entry", "Stock Reconciliation",
        "Stock Reservation Entry", "Customer",
        "CSKH Promotion Policy", "CSKH Coupon Usage", "CSKH Stock Discrepancy Event",
    ]
    for dt in staff_view_dts:
        if frappe.db.exists("DocType", dt):
            _upsert_custom_perm(dt, STAFF_ROLE, ro_perm)
    for dt in BULK_TOOL_DTS:
        if frappe.db.exists("DocType", dt):
            _upsert_custom_perm(dt, STAFF_ROLE, no_access_perm)

    # 5. Tạo/đồng bộ 2 tài khoản không phải Administrator (idempotent; bảo toàn secret nếu không rotate)
    tokens_out = {}
    secret_actions = {}
    for email, first_name, role_name in [
        (api_email, "CSKH Commerce API", API_ROLE),
        (staff_email, "CSKH Staff Desk", STAFF_ROLE),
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
            u.user_type = "System User"
            current_roles = [r.role for r in (u.roles or [])]
            if current_roles != [role_name]:
                u.roles = []
                u.append("roles", {"role": role_name})
                u.save(ignore_permissions=True)

        existing_key = u.api_key
        existing_secret = get_decrypted_password("User", email, "api_secret", raise_exception=False)
        if rotate_secrets or not existing_key or not existing_secret:
            api_key = existing_key if (existing_key and not rotate_secrets) else frappe.generate_hash(length=15)
            api_secret = frappe.generate_hash(length=15)
            u.api_key = api_key
            u.api_secret = api_secret
            u.save(ignore_permissions=True)
            secret_actions[email] = "rotated" if (existing_key and rotate_secrets) else "generated"
        else:
            api_key = existing_key
            api_secret = existing_secret
            secret_actions[email] = "preserved"
        tokens_out[email] = {"api_key": api_key, "api_secret": api_secret}

    frappe.db.commit()
    frappe.clear_cache()

    custom_perm_count = frappe.db.count("Custom DocPerm", {"role": ["in", [API_ROLE, STAFF_ROLE]]})
    bg_table_exists = bool(frappe.db.sql("SHOW TABLES LIKE 'tabCSKH Break Glass Audit'"))
    print(json.dumps({
        "installed_apps_before": installed_before,
        "installed_apps_after": list(frappe.get_installed_apps()),
        "apps_txt": new_apps,
        "cskh_commerce_api_users": site_cfg["cskh_commerce_api_users"],
        "cskh_commerce_warehouses": site_cfg["cskh_commerce_warehouses"],
        "custom_perm_rows_cskh_roles": custom_perm_count,
        "break_glass_audit_table_ready": bg_table_exists,
        "wp_pe_02_schema": schema_result,
        "secret_actions": secret_actions,
        "tokens_payload": tokens_out,
    }))
finally:
    frappe.destroy()
"""

    raw_out = _run(
        [
            "docker",
            "exec",
            "-i",
            backend_container,
            "/home/frappe/frappe-bench/env/bin/python",
            "-c",
            py_script,
        ],
        stdin_text=json.dumps(params),
    )
    for line in reversed(raw_out.splitlines()):
        stripped = line.strip()
        if stripped.startswith("{"):
            return json.loads(stripped)
    raise RuntimeError(f"Không phân tích được kết quả bootstrap JSON: {raw_out[-400:]}")


def _save_tokens_securely(token_file: Path, tokens_payload: dict[str, dict[str, str]]) -> None:
    """Lưu API Key/Secret ra tệp ngoài repo với quyền 0600 (không chạm vào cây mã nguồn)."""
    resolved = token_file.expanduser().resolve()
    try:
        resolved.relative_to(ROOT.resolve())
        raise ValueError(
            f"Từ chối lưu token bên trong thư mục repository ({resolved}). "
            "Hãy dùng đường dẫn ngoài repo."
        )
    except ValueError as exc:
        if "Từ chối lưu token" in str(exc):
            raise

    resolved.parent.mkdir(parents=True, exist_ok=True)
    resolved.write_text(json.dumps(tokens_payload, indent=2) + "\n", encoding="utf-8")
    os.chmod(resolved, 0o600)


def restart_and_wait_healthy(
    *,
    py_containers: list[str],
    url: str,
    api_creds: dict[str, str],
    timeout_seconds: float = 45.0,
) -> dict[str, Any]:
    """Khởi động lại các container Python và xác minh endpoint `cskh_commerce.api.health_check`."""
    _run(["docker", "restart", *py_containers])

    deadline = time.monotonic() + timeout_seconds
    last_err = ""
    while time.monotonic() < deadline:
        try:
            with httpx.Client(base_url=url.rstrip("/"), timeout=5.0) as client:
                r = client.get("/api/method/ping")
                if r.status_code == 200:
                    break
                last_err = f"ping HTTP {r.status_code}"
        except Exception as exc:  # noqa: BLE001
            last_err = str(exc)
        time.sleep(1.5)
    else:
        raise RuntimeError(f"ERPNext không sẵn sàng sau khi restart ({last_err})")

    headers = {"Authorization": f"token {api_creds['api_key']}:{api_creds['api_secret']}"}
    with httpx.Client(base_url=url.rstrip("/"), headers=headers, timeout=15.0) as client:
        res = client.get("/api/method/cskh_commerce.api.health_check")
    if res.status_code != 200:
        raise RuntimeError(f"health_check thất bại: HTTP {res.status_code} {res.text[:300]}")
    body = res.json()
    msg = body.get("message", body)
    if not isinstance(msg, dict) or not msg.get("ok"):
        raise RuntimeError(f"health_check trả payload không hợp lệ: {body}")
    return msg


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Cài đặt idempotent Thin Custom App cskh_commerce lên ERPNext kiểm thử.",
    )
    parser.add_argument("--url", default=EXPECTED_URL, help="URL ERPNext kiểm thử (mặc định http://127.0.0.1:8081)")
    parser.add_argument("--site", default=EXPECTED_SITE, help="Tên site kiểm thử (mặc định poc.kiemthu.local)")
    parser.add_argument("--company", default="POC Cosmetics Co", help="Công ty kiểm thử kỳ vọng trong chốt cô lập")
    parser.add_argument("--api-email", default="cskh-api@poc.kiemthu.local", help="Email service user CSKH Commerce API")
    parser.add_argument("--staff-email", default="cskh-staff@poc.kiemthu.local", help="Email tài khoản Desk chỉ đọc")
    parser.add_argument(
        "--token-file",
        type=Path,
        default=DEFAULT_TOKEN_FILE,
        help="Tệp ngoài repo (0600) lưu API Key/Secret của service/staff user",
    )
    parser.add_argument(
        "--rotate-secrets",
        action="store_true",
        help="Xoay mới API Key/Secret (mặc định giữ nguyên để bảo đảm idempotent)",
    )
    parser.add_argument(
        "--keep-gate0-hooks",
        action="store_true",
        help="Giữ đăng ký hook prototype gate0_commerce (mặc định chuyển sang hook cskh_commerce, bảo toàn bảng dữ liệu Gate 0)",
    )
    parser.add_argument("--skip-restart", action="store_true", help="Không restart worker sau khi cài")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    pre = check_prerequisites(
        url=args.url,
        site=args.site,
        py_containers=PY_CONTAINERS_DEFAULT,
        expected_company=args.company,
    )
    deploy = install_app_in_containers(
        py_containers=PY_CONTAINERS_DEFAULT,
        configurator_container=CONFIGURATOR_CONTAINER_DEFAULT,
    )
    boot = _bootstrap_inside_backend(
        backend_container=EXPECTED_BACKEND_CONTAINER,
        site=args.site,
        company=args.company,
        api_email=args.api_email,
        staff_email=args.staff_email,
        rotate_secrets=args.rotate_secrets,
        supersede_gate0_hooks=not args.keep_gate0_hooks,
    )

    tokens_payload = boot.pop("tokens_payload")
    _save_tokens_securely(args.token_file, tokens_payload)

    health = None
    if not args.skip_restart:
        health = restart_and_wait_healthy(
            py_containers=PY_CONTAINERS_DEFAULT,
            url=args.url,
            api_creds=tokens_payload[args.api_email],
        )

    summary = {
        "status": "INSTALLED_AND_VERIFIED" if health else "INSTALLED_NO_RESTART",
        "environment": pre,
        "deploy": deploy,
        "bootstrap": boot,
        "health_check": health,
        "token_file_saved": str(args.token_file.expanduser().resolve()),
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
