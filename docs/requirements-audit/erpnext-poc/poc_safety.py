"""Chốt an toàn đa lớp bắt buộc cho toàn bộ script PoC SA-01.7.

Mọi script ghi dữ liệu vào ERPNext PoC PHẢI gọi `assert_poc_isolation()` trước khi
thực hiện bất kỳ thao tác ghi nào. Kiểm tra đồng thời 5 yếu tố độc lập:
1. URL kiểm thử (`http://127.0.0.1:8081`).
2. Cổng kiểm thử (`8081`, nghiêm cấm `8080`).
3. Tên site kiểm thử (`poc.kiemthu.local`, nghiêm cấm `localhost`).
4. Docker project (`erpnext-kiemthu`, cô lập mạng và volume khỏi `nexterp` và `erpnext-company-a`).
5. Database kiểm thử (tên DB của site khác hoàn toàn `_77f5e42251d79843` của `nexterp`,
   `db_host` thuộc `erpnext-kiemthu-net`, và không chứa công ty `CSKHAgent`).

Nếu bất kỳ điều kiện nào không chứng minh được -> ném `PocIsolationBlocked` và dừng ngay.
"""
from __future__ import annotations

import json
import subprocess
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlparse

EXPECTED_URL = "http://127.0.0.1:8081"
EXPECTED_PORT = 8081
FORBIDDEN_PORTS = {8080, 5432, 5433}
EXPECTED_SITE = "poc.kiemthu.local"
FORBIDDEN_SITES = {"localhost", "site1.local"}
EXPECTED_PROJECT = "erpnext-kiemthu"
FORBIDDEN_PROJECTS = {"nexterp", "erpnext-company-a", "cskh-erp"}
FORBIDDEN_DB_NAMES = {"_77f5e42251d79843", "marketing_agent"}
FORBIDDEN_COMPANIES = {"CSKHAgent"}
EXPECTED_BACKEND_CONTAINER = "erpnext-kiemthu-backend"
EXPECTED_FRONTEND_CONTAINER = "erpnext-kiemthu-frontend"
EXPECTED_NETWORK = "erpnext-kiemthu-net"
EXPECTED_VOLUMES = {
    "erpnext-kiemthu-db",
    "erpnext-kiemthu-sites",
    "erpnext-kiemthu-logs",
    "erpnext-kiemthu-redis-queue",
}


class PocIsolationBlocked(RuntimeError):
    """Dừng toàn bộ thao tác ghi khi không chứng minh được môi trường PoC đã cô lập."""


@dataclass(frozen=True)
class IsolationEvidence:
    url: str
    port: int
    site: str
    docker_project: str
    site_db_name: str
    site_db_host: str
    frontend_port_bindings: list[str]
    backend_volumes: list[str]
    backend_networks: list[str]
    companies: list[str] | None = None


def _run_cmd(args: list[str]) -> str:
    proc = subprocess.run(args, capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        raise PocIsolationBlocked(
            f"BLOCKED: Lệnh kiểm tra cô lập thất bại ({' '.join(args[:4])}): "
            f"{(proc.stderr or proc.stdout).strip()[:200]}"
        )
    return proc.stdout


def _docker_inspect(container: str) -> dict[str, Any]:
    raw = _run_cmd(["docker", "inspect", container])
    items = json.loads(raw)
    if not items:
        raise PocIsolationBlocked(f"BLOCKED: Không tìm thấy container {container}")
    return items[0]


def assert_poc_isolation(
    *,
    url: str = EXPECTED_URL,
    site: str = EXPECTED_SITE,
    docker_project: str = EXPECTED_PROJECT,
    require_site_ready: bool = True,
    expected_company: str | None = None,
) -> IsolationEvidence:
    """Xác minh đồng thời 5 lớp cô lập trước khi cho phép bất kỳ thao tác ghi nào."""
    # 1. URL & 2. Port
    parsed = urlparse(url.rstrip("/"))
    if parsed.scheme != "http" or parsed.hostname != "127.0.0.1":
        raise PocIsolationBlocked(
            f"BLOCKED: URL kiểm thử không hợp lệ ({url!r}); bắt buộc http://127.0.0.1:8081"
        )
    if parsed.port != EXPECTED_PORT or parsed.port in FORBIDDEN_PORTS:
        raise PocIsolationBlocked(
            f"BLOCKED: Cổng kiểm thử {parsed.port!r} không phải {EXPECTED_PORT} (cấm 8080)"
        )

    # 3. Tên site
    if site != EXPECTED_SITE or site in FORBIDDEN_SITES:
        raise PocIsolationBlocked(
            f"BLOCKED: Tên site {site!r} không phải {EXPECTED_SITE!r} (cấm localhost)"
        )

    # 4. Docker project, network, volume, port mapping
    if docker_project != EXPECTED_PROJECT or docker_project in FORBIDDEN_PROJECTS:
        raise PocIsolationBlocked(
            f"BLOCKED: Docker project {docker_project!r} không phải {EXPECTED_PROJECT!r}"
        )

    backend_info = _docker_inspect(EXPECTED_BACKEND_CONTAINER)
    frontend_info = _docker_inspect(EXPECTED_FRONTEND_CONTAINER)

    for cname, info in (
        (EXPECTED_BACKEND_CONTAINER, backend_info),
        (EXPECTED_FRONTEND_CONTAINER, frontend_info),
    ):
        if info.get("State", {}).get("Status") != "running":
            raise PocIsolationBlocked(f"BLOCKED: Container {cname} không ở trạng thái running")
        proj = info.get("Config", {}).get("Labels", {}).get("com.docker.compose.project")
        if proj != EXPECTED_PROJECT:
            raise PocIsolationBlocked(
                f"BLOCKED: Container {cname} thuộc project {proj!r}, không phải {EXPECTED_PROJECT!r}"
            )

    # Kiểm tra port mapping frontend chỉ bind 127.0.0.1:8081
    ports_map = frontend_info.get("NetworkSettings", {}).get("Ports", {}) or {}
    bindings: list[str] = []
    for cport, host_list in ports_map.items():
        if not host_list:
            continue
        for b in host_list:
            hp = f"{b.get('HostIp')}:{b.get('HostPort')}->{cport}"
            bindings.append(hp)
            if str(b.get("HostPort")) != str(EXPECTED_PORT) or b.get("HostIp") != "127.0.0.1":
                raise PocIsolationBlocked(
                    f"BLOCKED: Frontend port binding bất thường: {hp}"
                )
    if not bindings:
        raise PocIsolationBlocked("BLOCKED: Frontend không publish cổng 127.0.0.1:8081")

    # Kiểm tra network & volume cô lập hoàn toàn khỏi nexterp / erpnext-company-a
    backend_nets = sorted((backend_info.get("NetworkSettings", {}).get("Networks") or {}).keys())
    if backend_nets != [EXPECTED_NETWORK]:
        raise PocIsolationBlocked(
            f"BLOCKED: Backend gắn network {backend_nets!r}, yêu cầu duy nhất [{EXPECTED_NETWORK!r}]"
        )
    backend_vols = sorted(
        m.get("Name", "")
        for m in (backend_info.get("Mounts") or [])
        if m.get("Type") == "volume"
    )
    for v in backend_vols:
        if not v.startswith("erpnext-kiemthu-") or v not in EXPECTED_VOLUMES:
            raise PocIsolationBlocked(f"BLOCKED: Backend mount volume ngoài PoC: {v!r}")

    # Kiểm tra FRAPPE_SITE_NAME_HEADER trên frontend
    fe_env = frontend_info.get("Config", {}).get("Env") or []
    site_header = next(
        (e.split("=", 1)[1] for e in fe_env if e.startswith("FRAPPE_SITE_NAME_HEADER=")),
        "",
    )
    if site_header != EXPECTED_SITE:
        raise PocIsolationBlocked(
            f"BLOCKED: FRAPPE_SITE_NAME_HEADER={site_header!r}, yêu cầu {EXPECTED_SITE!r}"
        )

    # 5. Database kiểm thử & Site config bên trong container PoC
    site_db_name = ""
    site_db_host = ""
    companies: list[str] | None = None
    if require_site_ready:
        py_check = (
            "import json, os; "
            "os.chdir('/home/frappe/frappe-bench/sites'); "
            "csc = json.load(open('common_site_config.json')); "
            "sc = json.load(open('poc.kiemthu.local/site_config.json')); "
            "print(json.dumps({'default_site': csc.get('default_site'), "
            "'csc_db_host': csc.get('db_host'), 'db_name': sc.get('db_name'), "
            "'db_host': sc.get('db_host') or csc.get('db_host'), 'db_type': sc.get('db_type')}))"
        )
        cfg = json.loads(
            _run_cmd(
                [
                    "docker",
                    "exec",
                    EXPECTED_BACKEND_CONTAINER,
                    "/home/frappe/frappe-bench/env/bin/python",
                    "-c",
                    py_check,
                ]
            )
        )
        site_db_name = str(cfg.get("db_name") or "")
        site_db_host = str(cfg.get("db_host") or "")
        if not site_db_name or site_db_name in FORBIDDEN_DB_NAMES:
            raise PocIsolationBlocked(
                f"BLOCKED: Tên CSDL site không hợp lệ hoặc trùng production/nexterp: {site_db_name!r}"
            )
        if site_db_host != "db" or cfg.get("default_site") != EXPECTED_SITE:
            raise PocIsolationBlocked(
                f"BLOCKED: Cấu hình site không khớp PoC: db_host={site_db_host!r}, default_site={cfg.get('default_site')!r}"
            )

        if expected_company is not None:
            comp_py = (
                "import json, os, frappe; "
                "os.chdir('/home/frappe/frappe-bench/sites'); "
                "frappe.init(site='poc.kiemthu.local'); frappe.connect(); "
                "print(json.dumps([r['name'] for r in frappe.get_all('Company', fields=['name'])])); "
                "frappe.destroy()"
            )
            companies = json.loads(
                _run_cmd(
                    [
                        "docker",
                        "exec",
                        EXPECTED_BACKEND_CONTAINER,
                        "/home/frappe/frappe-bench/env/bin/python",
                        "-c",
                        comp_py,
                    ]
                )
            )
            if any(c in FORBIDDEN_COMPANIES for c in companies):
                raise PocIsolationBlocked(
                    f"BLOCKED: Phát hiện công ty ngoài PoC trên site: {companies!r}"
                )
            if expected_company and expected_company not in companies:
                raise PocIsolationBlocked(
                    f"BLOCKED: Không thấy công ty kiểm thử {expected_company!r} (hiện có: {companies!r})"
                )

    return IsolationEvidence(
        url=url.rstrip("/"),
        port=EXPECTED_PORT,
        site=site,
        docker_project=docker_project,
        site_db_name=site_db_name,
        site_db_host=site_db_host,
        frontend_port_bindings=bindings,
        backend_volumes=backend_vols,
        backend_networks=backend_nets,
        companies=companies,
    )
