"""HTTP client, snapshot helpers và schema kết quả dùng chung cho 54 kịch bản PoC SA-01.7.

Mọi thao tác ghi đều đi qua chốt an toàn 5 lớp `assert_poc_isolation()`.
Không bao giờ ghi token, mật khẩu hay Authorization header vào log/JSON kết quả.
"""
from __future__ import annotations

import json
import subprocess
import sys
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

import httpx

POC_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(POC_DIR))

from poc_safety import (  # noqa: E402
    EXPECTED_BACKEND_CONTAINER,
    EXPECTED_SITE,
    EXPECTED_URL,
    assert_poc_isolation,
)

COMPANY = "POC Cosmetics Co"
WH_MAIN = "POC-WH-MAIN - POC"
WH_DAMAGED = "POC-WH-DAMAGED - POC"
PL_RETAIL = "POC-PL-RETAIL"
PL_VIP = "POC-PL-VIP"
BOT_USER = "poc-api-bot@kiemthu.local"


@dataclass
class PocTestRecord:
    poc_id: str
    domain: str
    requirement_ids: list[str]
    moscow: str
    preconditions: str
    test_steps: str
    expected: str
    actual: str
    test_result: str  # PASS | PARTIAL | FAIL | BLOCKED | NOT_TESTED
    capability_classification: str  # NATIVE | CONFIGURATION | CUSTOMIZATION | CUSTOM_DEVELOPMENT | NOT_APPLICABLE | UNVERIFIED
    evidence_level: str  # DOC_EVIDENCE | SOURCE_VERIFIED | SANDBOX_VERIFIED | UNVERIFIED
    evidence: dict[str, Any] = field(default_factory=dict)
    subtests: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def load_tokens(token_path: Path) -> dict[str, dict[str, str]]:
    return json.loads(token_path.read_text(encoding="utf-8"))


class ErpPocClient:
    """Wrapper HTTP REST cho site PoC `http://127.0.0.1:8081`."""

    def __init__(self, api_key: str, api_secret: str, *, base_url: str = EXPECTED_URL, timeout: float = 30.0):
        self.base_url = base_url.rstrip("/")
        self._headers = {"Authorization": f"token {api_key}:{api_secret}"}
        self.timeout = timeout

    def _client(self, timeout: float | None = None) -> httpx.Client:
        return httpx.Client(
            base_url=self.base_url,
            headers=self._headers,
            timeout=timeout or self.timeout,
        )

    def get(self, path: str, params: dict[str, Any] | None = None, timeout: float | None = None) -> tuple[int, Any, float]:
        t0 = time.perf_counter()
        with self._client(timeout) as c:
            r = c.get(path, params=params)
        ms = round((time.perf_counter() - t0) * 1000, 1)
        return r.status_code, _safe_json(r), ms

    def post(self, path: str, payload: dict[str, Any] | None = None, *, data: dict[str, Any] | None = None, files: Any = None, timeout: float | None = None) -> tuple[int, Any, float]:
        t0 = time.perf_counter()
        with self._client(timeout) as c:
            if files is not None:
                r = c.post(path, data=data, files=files)
            elif data is not None:
                r = c.post(path, data=data)
            else:
                r = c.post(path, json=payload)
        ms = round((time.perf_counter() - t0) * 1000, 1)
        return r.status_code, _safe_json(r), ms

    def put(self, path: str, payload: dict[str, Any], timeout: float | None = None) -> tuple[int, Any, float]:
        t0 = time.perf_counter()
        with self._client(timeout) as c:
            r = c.put(path, json=payload)
        ms = round((time.perf_counter() - t0) * 1000, 1)
        return r.status_code, _safe_json(r), ms

    def delete(self, path: str, timeout: float | None = None) -> tuple[int, Any, float]:
        t0 = time.perf_counter()
        with self._client(timeout) as c:
            r = c.delete(path)
        ms = round((time.perf_counter() - t0) * 1000, 1)
        return r.status_code, _safe_json(r), ms

    def list_docs(
        self,
        doctype: str,
        *,
        filters: list | dict | None = None,
        fields: list[str] | None = None,
        order_by: str | None = None,
        limit: int = 0,
    ) -> tuple[int, list[dict[str, Any]], float]:
        params: dict[str, Any] = {"limit_page_length": str(limit)}
        if filters is not None:
            params["filters"] = json.dumps(filters)
        if fields is not None:
            params["fields"] = json.dumps(fields)
        if order_by:
            params["order_by"] = order_by
        st, body, ms = self.get(f"/api/resource/{doctype}", params=params)
        return st, (body.get("data", []) if isinstance(body, dict) else []), ms

    def get_doc(self, doctype: str, name: str) -> tuple[int, dict[str, Any], float]:
        st, body, ms = self.get(f"/api/resource/{doctype}/{name}")
        return st, (body.get("data", body) if isinstance(body, dict) else {"raw": body}), ms

    def create_doc(self, doctype: str, payload: dict[str, Any]) -> tuple[int, dict[str, Any], float]:
        st, body, ms = self.post(f"/api/resource/{doctype}", payload=payload)
        if st in (200, 201) and isinstance(body, dict) and "data" in body:
            return st, body["data"], ms
        return st, (body if isinstance(body, dict) else {"raw": body}), ms

    def update_doc(self, doctype: str, name: str, payload: dict[str, Any]) -> tuple[int, dict[str, Any], float]:
        st, body, ms = self.put(f"/api/resource/{doctype}/{name}", payload=payload)
        if st in (200, 201) and isinstance(body, dict) and "data" in body:
            return st, body["data"], ms
        return st, (body if isinstance(body, dict) else {"raw": body}), ms

    def call_method(self, method: str, payload: dict[str, Any] | None = None, *, use_get: bool = False) -> tuple[int, Any, float]:
        if use_get:
            return self.get(f"/api/method/{method}", params=payload)
        return self.post(f"/api/method/{method}", payload=payload or {})

    def submit_doc(self, doctype: str, name: str) -> tuple[int, dict[str, Any], float]:
        return self.update_doc(doctype, name, {"docstatus": 1})

    def cancel_doc(self, doctype: str, name: str) -> tuple[int, dict[str, Any], float]:
        return self.call_method("frappe.client.cancel", {"doctype": doctype, "name": name})

    def get_bin_snapshot(self, item_code: str, warehouse: str = WH_MAIN) -> dict[str, Any]:
        st, rows, _ = self.list_docs(
            "Bin",
            filters=[["item_code", "=", item_code], ["warehouse", "=", warehouse]],
            fields=["item_code", "warehouse", "actual_qty", "reserved_qty", "reserved_stock", "projected_qty"],
        )
        if st == 200 and rows:
            r = rows[0]
            return {
                "actual_qty": float(r.get("actual_qty") or 0),
                "reserved_qty": float(r.get("reserved_qty") or 0),
                "reserved_stock": float(r.get("reserved_stock") or 0),
                "projected_qty": float(r.get("projected_qty") or 0),
            }
        return {"actual_qty": 0.0, "reserved_qty": 0.0, "reserved_stock": 0.0, "projected_qty": 0.0, "_no_bin": True}

    def get_sre_snapshot(self, item_code: str, voucher_no: str | None = None) -> list[dict[str, Any]]:
        flt: list[Any] = [["item_code", "=", item_code], ["docstatus", "!=", 2]]
        if voucher_no:
            flt.append(["voucher_no", "=", voucher_no])
        _, rows, _ = self.list_docs(
            "Stock Reservation Entry",
            filters=flt,
            fields=["name", "voucher_no", "status", "docstatus", "voucher_qty", "reserved_qty", "delivered_qty"],
        )
        return rows

    def get_sle_summary(self, item_code: str, warehouse: str = WH_MAIN) -> dict[str, Any]:
        _, rows, _ = self.list_docs(
            "Stock Ledger Entry",
            filters=[["item_code", "=", item_code], ["warehouse", "=", warehouse], ["is_cancelled", "=", 0]],
            fields=["name", "voucher_type", "voucher_no", "actual_qty", "qty_after_transaction"],
            order_by="creation desc",
            limit=10,
        )
        return {"recent_count": len(rows), "latest": rows[:3]}


def _safe_json(res: httpx.Response) -> Any:
    try:
        return res.json()
    except ValueError:
        return {"http_text": res.text[:300]}


def extract_error_msg(body: Any) -> str:
    if not isinstance(body, dict):
        return str(body)[:250]
    if body.get("_server_messages"):
        try:
            msgs = json.loads(body["_server_messages"])
            if msgs:
                first = json.loads(msgs[0])
                if isinstance(first, dict) and first.get("message"):
                    return str(first["message"])[:280]
        except Exception:
            pass
    if body.get("exception"):
        return str(body["exception"])[:280]
    if body.get("exc_type"):
        return f"{body.get('exc_type')}: {str(body.get('message') or '')[:220]}"
    return str(body)[:250]


def container_python(code: str, stdin_obj: Any = None) -> Any:
    """Chạy hàm hỗ trợ/reset fixture sạch bên trong `erpnext-kiemthu-backend`."""
    proc = subprocess.run(
        [
            "docker",
            "exec",
            "-i",
            EXPECTED_BACKEND_CONTAINER,
            "/home/frappe/frappe-bench/env/bin/python",
            "-c",
            code,
        ],
        input=json.dumps(stdin_obj) if stdin_obj is not None else None,
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"container_python failed: {(proc.stderr or proc.stdout)[-800:]}")
    out = proc.stdout.strip()
    if not out:
        return None
    for line in reversed(out.splitlines()):
        s = line.strip()
        if s.startswith("{") or s.startswith("["):
            return json.loads(s)
    return out


def set_stock_settings_poc(client: ErpPocClient, **kwargs: Any) -> dict[str, Any]:
    st, doc, _ = client.update_doc("Stock Settings", "Stock Settings", kwargs)
    if st not in (200, 201):
        raise RuntimeError(f"Không cập nhật được Stock Settings: {st} {extract_error_msg(doc)}")
    return {k: doc.get(k) for k in kwargs}


def bootstrap_clients(token_path: Path) -> tuple[ErpPocClient, ErpPocClient]:
    assert_poc_isolation(
        url=EXPECTED_URL,
        site=EXPECTED_SITE,
        docker_project="erpnext-kiemthu",
        require_site_ready=True,
        expected_company=COMPANY,
    )
    toks = load_tokens(token_path)
    admin = ErpPocClient(toks["Administrator"]["api_key"], toks["Administrator"]["api_secret"])
    bot = ErpPocClient(toks[BOT_USER]["api_key"], toks[BOT_USER]["api_secret"])
    return admin, bot
