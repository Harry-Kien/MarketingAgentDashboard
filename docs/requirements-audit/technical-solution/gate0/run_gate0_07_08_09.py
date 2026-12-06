"""GATE0-07 (Timeout, Idempotency & Reconciliation TI-F01),
GATE0-08 (Quote Token, xác nhận khách & đồng thời đổi giá/SKU/policy TI-F04),
GATE0-09 (Kiểm kê & khóa bán bền vững khi thiếu tồn TI-F06 / OPEN-04).

Sử dụng PostgreSQL thử nghiệm cô lập `kiemthu:5433` (schema `gate0_harness`) kết hợp ERPNext sandbox `erpnext-kiemthu:8081`.
Tuyệt đối không đụng `marketing_agent`, không gọi LLM thật, không gửi tin nhắn thật.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import secrets
import socket
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import asyncpg
import httpx

GATE0_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(GATE0_DIR))

from gate0_common import (  # noqa: E402
    DEFAULT_GATE0_TOKENS,
    ENV_META,
    PG_TEST_DSN,
    PL_RETAIL,
    WH_MAIN,
    Gate0CaseResult,
    create_fresh_sku,
    db_inspect_order,
    db_inspect_policy,
    db_inspect_sku,
    disable_all_gate0_auto_policies,
    ensure_gate0_customer,
    get_clients,
    rpc,
    save_suite_log,
    upsert_policy,
)
from poc_client import ErpPocClient, load_tokens  # noqa: E402

RUN_TAG = f"G789-{int(time.time()) % 100000}"


# ---------------------------------------------------------------------------
# PostgreSQL Harness Schema (cô lập hoàn toàn trong kiemthu.gate0_harness)
# ---------------------------------------------------------------------------
async def init_pg_harness() -> None:
    conn = await asyncpg.connect(PG_TEST_DSN)
    try:
        db = await conn.fetchval("SELECT current_database()")
        if db != "kiemthu":
            raise RuntimeError(f"VI PHẠM AN TOÀN PG: {db}")
        await conn.execute("CREATE SCHEMA IF NOT EXISTS gate0_harness")
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS gate0_harness.commerce_commands (
                id BIGSERIAL PRIMARY KEY,
                command_type TEXT NOT NULL,
                cskh_order_id TEXT NOT NULL,
                expected_revision INT NULL,
                idempotency_key TEXT UNIQUE NOT NULL,
                canonical_payload JSONB NOT NULL,
                request_hash TEXT NOT NULL,
                status TEXT NOT NULL,
                attempt_count INT NOT NULL DEFAULT 0,
                max_attempts INT NOT NULL DEFAULT 3,
                leased_by TEXT NULL,
                lease_expires_at TIMESTAMPTZ NULL,
                erp_doc_name TEXT NULL,
                erp_revision INT NULL,
                response_json JSONB NULL,
                error_code TEXT NULL,
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            );
            CREATE TABLE IF NOT EXISTS gate0_harness.order_projections (
                cskh_order_id TEXT PRIMARY KEY,
                erp_sales_order TEXT NULL,
                current_revision INT NOT NULL DEFAULT 0,
                commercial_status TEXT NOT NULL DEFAULT 'draft',
                sync_status TEXT NOT NULL DEFAULT 'pending',
                grand_total_vnd BIGINT NOT NULL DEFAULT 0,
                updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            );
            CREATE TABLE IF NOT EXISTS gate0_harness.quote_snapshots (
                quote_token TEXT PRIMARY KEY,
                cskh_contact_id TEXT NOT NULL,
                conversation_id TEXT NOT NULL,
                canonical_cart_json JSONB NOT NULL,
                quote_hash TEXT NOT NULL,
                grand_total_vnd BIGINT NOT NULL,
                quote_message_ref TEXT NOT NULL,
                customer_confirmation_event_ref TEXT NULL,
                confirmation_source TEXT NULL,
                staff_actor TEXT NULL,
                status TEXT NOT NULL DEFAULT 'quoted',
                locked_by_command_id BIGINT NULL,
                expires_at TIMESTAMPTZ NOT NULL,
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            );
            CREATE TABLE IF NOT EXISTS gate0_harness.discount_override_approvals (
                approval_id TEXT PRIMARY KEY,
                cskh_contact_id TEXT NOT NULL,
                cart_hash TEXT NOT NULL,
                approved_amount_vnd BIGINT NOT NULL,
                approved_by TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'approved',
                used_by_order_id TEXT NULL,
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            );
        """)
    finally:
        await conn.close()


def _canonical_hash(payload: dict[str, Any]) -> str:
    clean = {k: v for k, v in payload.items() if k not in {"client_request_hash", "fault_inject", "simulate_delay_ms"}}
    return hashlib.sha256(json.dumps(clean, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")).hexdigest()


# ---------------------------------------------------------------------------
# Local TCP Drop-Response Proxy cho GATE0-07 Case 1 (chặn phản hồi SAU khi ERPNext trả 200 OK!)
# ---------------------------------------------------------------------------
class DropResponseProxy:
    """Proxy TCP cục bộ: chuyển tiếp request tới 127.0.0.1:8081, đợi ERPNext trả 200 OK rồi cắt kết nối client!"""

    def __init__(self, target_host: str = "127.0.0.1", target_port: int = 8081):
        self.target_host = target_host
        self.target_port = target_port
        self.dropped_count = 0
        self.seen_upstream_200 = False
        self._srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._srv.bind(("127.0.0.1", 0))
        self.port = self._srv.getsockname()[1]
        self._srv.listen(5)
        self._stop = threading.Event()
        self._th = threading.Thread(target=self._serve, daemon=True)

    def start(self) -> None:
        self._th.start()

    def stop(self) -> None:
        self._stop.set()
        try:
            self._srv.close()
        except Exception:
            pass

    def _serve(self) -> None:
        self._srv.settimeout(0.5)
        while not self._stop.is_set():
            try:
                cli, _ = self._srv.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            threading.Thread(target=self._handle, args=(cli,), daemon=True).start()

    def _handle(self, cli: socket.socket) -> None:
        up = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            up.connect((self.target_host, self.target_port))
            cli.settimeout(5.0)
            req_buf = b""
            while b"\r\n\r\n" not in req_buf:
                chunk = cli.recv(4096)
                if not chunk:
                    break
                req_buf += chunk
            hdr_part, _, rest = req_buf.partition(b"\r\n\r\n")
            clen = 0
            for ln in hdr_part.decode("latin1").splitlines():
                if ln.lower().startswith("content-length:"):
                    clen = int(ln.split(":", 1)[1].strip())
            while len(rest) < clen:
                chunk = cli.recv(4096)
                if not chunk:
                    break
                rest += chunk
            # Đóng keep-alive để đọc gọn phản hồi upstream
            full_req = hdr_part.replace(b"keep-alive", b"close") + b"\r\n\r\n" + rest
            up.sendall(full_req)
            up.settimeout(30.0)
            resp = b""
            while True:
                chunk = up.recv(4096)
                if not chunk:
                    break
                resp += chunk
                if b"\r\n\r\n" in resp:
                    break
            if b"200 OK" in resp[:64]:
                self.seen_upstream_200 = True
            self.dropped_count += 1
            # CẮT NGANG kết nối client sau khi ERPNext đã commit và trả 200 OK!
            cli.close()
        finally:
            try:
                up.close()
            except Exception:
                pass


# ---------------------------------------------------------------------------
# Minimal Durable Command Orchestrator & Reconciliation Worker (PG kiemthu <-> ERPNext)
# ---------------------------------------------------------------------------
async def pg_dispatch_command(
    command_type: str,
    cskh_order_id: str,
    idempotency_key: str,
    canonical_payload: dict[str, Any],
    *,
    expected_revision: int | None = None,
    max_attempts: int = 3,
) -> dict[str, Any]:
    """PG TX 1 (ngắn): kiểm idempotency, lưu canonical_payload + server hash, COMMIT trước khi gọi HTTP."""
    req_hash = _canonical_hash(canonical_payload)
    conn = await asyncpg.connect(PG_TEST_DSN)
    try:
        async with conn.transaction():
            ex = await conn.fetchrow(
                "SELECT id, request_hash, status, response_json FROM gate0_harness.commerce_commands WHERE idempotency_key = $1 FOR UPDATE",
                idempotency_key,
            )
            if ex:
                if ex["request_hash"] != req_hash:
                    return {"ok": False, "http_status": 409, "error_code": "IDEMPOTENCY_PAYLOAD_MISMATCH"}
                if ex["status"] == "succeeded":
                    return {"ok": True, "http_status": 200, "idempotent_replay": True, "cmd_id": int(ex["id"]), "response": json.loads(ex["response_json"])}
                if ex["status"] in ("unknown_timeout", "pending_reconcile", "dispatched", "in_flight"):
                    return {"ok": False, "http_status": 202, "error_code": "PENDING_RECONCILE", "cmd_id": int(ex["id"])}
            cmd_id = await conn.fetchval(
                """
                INSERT INTO gate0_harness.commerce_commands
                    (command_type, cskh_order_id, expected_revision, idempotency_key, canonical_payload, request_hash, status, max_attempts)
                VALUES ($1, $2, $3, $4, $5::jsonb, $6, 'dispatched', $7)
                RETURNING id
                """,
                command_type, cskh_order_id, expected_revision, idempotency_key,
                json.dumps(canonical_payload, ensure_ascii=False), req_hash, max_attempts,
            )
            await conn.execute(
                """
                INSERT INTO gate0_harness.order_projections (cskh_order_id, commercial_status, sync_status)
                VALUES ($1, 'confirming', 'confirming')
                ON CONFLICT (cskh_order_id) DO UPDATE SET sync_status = 'confirming', updated_at = NOW()
                """,
                cskh_order_id,
            )
            return {"ok": True, "http_status": 100, "cmd_id": int(cmd_id), "request_hash": req_hash}
    finally:
        await conn.close()


async def pg_mark_command_result(cmd_id: int, status: str, *, erp_doc_name: str | None = None, erp_rev: int | None = None, response_obj: dict[str, Any] | None = None, error_code: str | None = None, grand_total_vnd: int | None = None) -> None:
    """PG TX 2 (ngắn): cập nhật trạng thái command & Order Projection sau phản hồi HTTP."""
    conn = await asyncpg.connect(PG_TEST_DSN)
    try:
        async with conn.transaction():
            row = await conn.fetchrow("SELECT cskh_order_id FROM gate0_harness.commerce_commands WHERE id = $1 FOR UPDATE", cmd_id)
            oid = row["cskh_order_id"]
            await conn.execute(
                """
                UPDATE gate0_harness.commerce_commands
                SET status = $2, erp_doc_name = COALESCE($3, erp_doc_name), erp_revision = COALESCE($4, erp_revision),
                    response_json = COALESCE($5::jsonb, response_json), error_code = $6,
                    leased_by = NULL, lease_expires_at = NULL, updated_at = NOW()
                WHERE id = $1
                """,
                cmd_id, status, erp_doc_name, erp_rev,
                json.dumps(response_obj, ensure_ascii=False) if response_obj is not None else None, error_code,
            )
            if status == "succeeded" and erp_doc_name:
                await conn.execute(
                    """
                    UPDATE gate0_harness.order_projections
                    SET erp_sales_order = $2, current_revision = COALESCE($3, current_revision),
                        commercial_status = 'confirmed', sync_status = 'synced',
                        grand_total_vnd = COALESCE($4, grand_total_vnd), updated_at = NOW()
                    WHERE cskh_order_id = $1 AND (current_revision <= COALESCE($3, 1))
                    """,
                    oid, erp_doc_name, erp_rev, grand_total_vnd,
                )
            elif status in ("unknown_timeout", "pending_reconcile"):
                await conn.execute(
                    "UPDATE gate0_harness.order_projections SET sync_status = 'pending_reconcile', updated_at = NOW() WHERE cskh_order_id = $1",
                    oid,
                )
            elif status == "rejected":
                await conn.execute(
                    "UPDATE gate0_harness.order_projections SET commercial_status = 'rejected', sync_status = 'failed_business', updated_at = NOW() WHERE cskh_order_id = $1",
                    oid,
                )
            elif status == "manual_required":
                await conn.execute(
                    "UPDATE gate0_harness.order_projections SET sync_status = 'manual_required', updated_at = NOW() WHERE cskh_order_id = $1",
                    oid,
                )
    finally:
        await conn.close()


async def pg_claim_lease(worker_id: str, cmd_id: int, lease_seconds: int = 60) -> dict[str, Any] | None:
    """Worker chiếm lease nguyên tử trên 1 command (chống 2 worker cùng xử lý)."""
    conn = await asyncpg.connect(PG_TEST_DSN)
    try:
        row = await conn.fetchrow(
            """
            UPDATE gate0_harness.commerce_commands
            SET leased_by = $1,
                lease_expires_at = NOW() + ($2 || ' seconds')::interval,
                attempt_count = attempt_count + 1,
                updated_at = NOW()
            WHERE id = $3
              AND status IN ('dispatched', 'in_flight', 'unknown_timeout', 'pending_reconcile')
              AND (lease_expires_at IS NULL OR lease_expires_at < NOW())
            RETURNING id, command_type, cskh_order_id, idempotency_key, canonical_payload, request_hash, status, attempt_count, max_attempts
            """,
            worker_id, str(lease_seconds), cmd_id,
        )
        return dict(row) if row else None
    finally:
        await conn.close()


def reconcile_one_command(worker_id: str, cmd_id: int, service: ErpPocClient, *, simulate_unreachable: bool = False) -> dict[str, Any]:
    """Chu kỳ đối soát của Reconciliation Worker tuân thủ TI-F01:
    1. Claim lease.
    2. Gọi lookup_idempotency(idempotency_key):
       - Nếu COMMITTED -> khôi phục Order Projection & đánh dấu succeeded!
       - Nếu NOT_FOUND -> TUYỆT ĐỐI KHÔNG suy ra rollback! Duy trì pending_reconcile và retry
         bằng CHÍNH idempotency_key & canonical_payload từ PG (hoặc chuyển manual_required nếu quá ngưỡng).
    """
    claimed = asyncio.run(pg_claim_lease(worker_id, cmd_id))
    if not claimed:
        return {"claimed": False, "reason": "LEASE_HELD_OR_TERMINAL"}

    idem_key = claimed["idempotency_key"]
    payload = json.loads(claimed["canonical_payload"]) if isinstance(claimed["canonical_payload"], str) else dict(claimed["canonical_payload"])
    method_map = {
        "confirm_order": "confirm_sales_order_atomic",
        "amend_order": "amend_sales_order_atomic",
        "cancel_order": "cancel_sales_order_atomic",
        "deliver_order": "deliver_order_atomic",
    }
    rpc_name = method_map[claimed["command_type"]]

    if simulate_unreachable:
        if claimed["attempt_count"] >= claimed["max_attempts"]:
            asyncio.run(pg_mark_command_result(cmd_id, "manual_required", error_code="ERP_UNREACHABLE_EXHAUSTED"))
            return {"claimed": True, "lookup_status": "UNREACHABLE", "final_status": "manual_required"}
        asyncio.run(pg_mark_command_result(cmd_id, "pending_reconcile", error_code="ERP_UNREACHABLE"))
        return {"claimed": True, "lookup_status": "UNREACHABLE", "final_status": "pending_reconcile"}

    st_lk, lk, _ = rpc(service, "lookup_idempotency", {"idempotency_key": idem_key}, use_get=True)
    if st_lk == 200 and lk.get("found") and lk.get("status") == "COMMITTED":
        resp = lk.get("response") or {}
        asyncio.run(pg_mark_command_result(
            cmd_id, "succeeded",
            erp_doc_name=lk.get("erp_doc_name"),
            erp_rev=resp.get("revision"),
            response_obj=resp,
            grand_total_vnd=int(resp.get("erp_grand_total") or 0) or None,
        ))
        return {"claimed": True, "lookup_status": "COMMITTED", "final_status": "succeeded", "erp_doc_name": lk.get("erp_doc_name")}

    # TI-F01: NOT_FOUND KHÔNG phải bằng chứng rollback! Giữ pending_reconcile rồi retry CÙNG key + CÙNG canonical_payload!
    asyncio.run(pg_mark_command_result(cmd_id, "pending_reconcile", error_code="LOOKUP_NOT_FOUND_RETRYING"))
    # Gửi lại đúng canonical_payload (loại simulate_delay_ms nếu từng có ở client test) với CÙNG idempotency_key
    retry_payload = dict(payload)
    retry_payload.pop("simulate_delay_ms", None)
    st_r, res_r, _ = rpc(service, rpc_name, retry_payload)
    if st_r == 200 and res_r.get("ok"):
        asyncio.run(pg_mark_command_result(
            cmd_id, "succeeded",
            erp_doc_name=res_r.get("sales_order") or res_r.get("delivery_note"),
            erp_rev=res_r.get("revision"),
            response_obj=res_r,
            grand_total_vnd=int(res_r.get("erp_grand_total") or 0) or None,
        ))
        return {
            "claimed": True, "lookup_status": "NOT_FOUND", "retried_same_key": True,
            "idempotent_replay": bool(res_r.get("idempotent_replay")),
            "final_status": "succeeded", "erp_doc_name": res_r.get("sales_order"),
        }
    if 400 <= st_r < 500:
        asyncio.run(pg_mark_command_result(cmd_id, "rejected", response_obj=res_r, error_code=res_r.get("error_code")))
        return {"claimed": True, "lookup_status": "NOT_FOUND", "retried_same_key": True, "final_status": "rejected", "error_code": res_r.get("error_code")}

    final_st = "manual_required" if claimed["attempt_count"] >= claimed["max_attempts"] else "pending_reconcile"
    asyncio.run(pg_mark_command_result(cmd_id, final_st, error_code=res_r.get("error_code") or f"HTTP_{st_r}"))
    return {"claimed": True, "lookup_status": "NOT_FOUND", "retried_same_key": True, "final_status": final_st}


# ---------------------------------------------------------------------------
# GATE0-07: Timeout, Idempotency & Reconciliation (9 Fault Injection Cases)
# ---------------------------------------------------------------------------
def run_gate0_07(clients: dict[str, Any], cust_a: str) -> Gate0CaseResult:
    admin = clients["admin"]
    service = clients["service"]
    sub: dict[str, Any] = {}
    disable_all_gate0_auto_policies()

    sku = f"GATE0-07-SKU-{RUN_TAG}"
    create_fresh_sku(admin, service, sku, price_vnd=100000, initial_qty=20)
    pol = f"GATE0-07-POL-{RUN_TAG}"
    vc = f"G07V-{RUN_TAG}"
    upsert_policy({
        "policy_code": pol, "policy_type": "voucher", "voucher_code": vc,
        "discount_scope": "order", "discount_type": "fixed", "discount_value": 10000,
        "max_total_uses": 20, "max_per_customer": 20,
    })

    gt = load_tokens(DEFAULT_GATE0_TOKENS)
    svc_key = gt["gate0-service@kiemthu.local"]["api_key"]
    svc_sec = gt["gate0-service@kiemthu.local"]["api_secret"]

    # Case 1: ERPNext commit nhưng mất HTTP response (DropResponseProxy thật!)
    proxy = DropResponseProxy()
    proxy.start()
    try:
        oid1 = f"GATE0-07-C1-{RUN_TAG}"
        k1 = f"g07-c1-{RUN_TAG}"
        p1 = {
            "idempotency_key": k1, "cskh_order_id": oid1, "cskh_contact_id": f"c07-{RUN_TAG}",
            "customer": cust_a, "price_list": PL_RETAIL,
            "items": [{"item_code": sku, "warehouse": WH_MAIN, "qty": 1}], "voucher_code": vc,
        }
        d1 = asyncio.run(pg_dispatch_command("confirm_order", oid1, k1, p1))
        proxy_cli = ErpPocClient(svc_key, svc_sec, base_url=f"http://127.0.0.1:{proxy.port}", timeout=20.0)
        dropped_exc = None
        try:
            rpc(proxy_cli, "confirm_sales_order_atomic", p1)
        except Exception as exc:
            dropped_exc = type(exc).__name__
        # CSKH KHÔNG báo thành công -> đặt unknown_timeout (202 PENDING_RECONCILE)
        asyncio.run(pg_mark_command_result(d1["cmd_id"], "unknown_timeout", error_code=f"DROPPED:{dropped_exc}"))
        # Chạy Reconciliation Worker 1 chu kỳ
        rec1 = reconcile_one_command("worker-1", d1["cmd_id"], service)
        ord1_erp = db_inspect_order(oid1)
        async def _get_proj(oid: str) -> dict[str, Any]:
            c = await asyncpg.connect(PG_TEST_DSN)
            try:
                r = await c.fetchrow("SELECT * FROM gate0_harness.order_projections WHERE cskh_order_id = $1", oid)
                return dict(r) if r else {}
            finally:
                await c.close()
        proj1 = asyncio.run(_get_proj(oid1))
        sub["case1_drop_response_after_commit_reconciled"] = {
            "proxy_seen_200": proxy.seen_upstream_200, "dropped_exc": dropped_exc,
            "reconcile": rec1, "erp_so_count": len(ord1_erp["sales_orders"]),
            "erp_usage_count": len(ord1_erp["coupon_usages"]),
            "pg_projection_so": proj1.get("erp_sales_order"), "pg_sync_status": proj1.get("sync_status"),
            "passed": (
                proxy.seen_upstream_200 and dropped_exc is not None
                and rec1["lookup_status"] == "COMMITTED" and rec1["final_status"] == "succeeded"
                and len(ord1_erp["sales_orders"]) == 1 and len(ord1_erp["coupon_usages"]) == 1
                and proj1.get("erp_sales_order") == ord1_erp["sales_orders"][0]["name"]
                and proj1.get("sync_status") == "synced"
            ),
        }
    finally:
        proxy.stop()

    # Case 2 (TI-F01 TRỌNG YẾU): ERPNext ĐANG in-flight (delay 2.2s) khi reconciliation lookup trả NOT_FOUND!
    oid2 = f"GATE0-07-C2-{RUN_TAG}"
    k2 = f"g07-c2-{RUN_TAG}"
    p2 = {
        "idempotency_key": k2, "cskh_order_id": oid2, "cskh_contact_id": f"c07-{RUN_TAG}",
        "customer": cust_a, "price_list": PL_RETAIL,
        "items": [{"item_code": sku, "warehouse": WH_MAIN, "qty": 1}], "voucher_code": vc,
    }
    d2 = asyncio.run(pg_dispatch_command("confirm_order", oid2, k2, p2))
    asyncio.run(pg_mark_command_result(d2["cmd_id"], "unknown_timeout", error_code="SIMULATED_CLIENT_READ_TIMEOUT"))
    slow_holder: dict[str, Any] = {}
    def _run_slow_orig() -> None:
        p2_slow = dict(p2)
        p2_slow["simulate_delay_ms"] = 2200
        st, b, _ = rpc(service, "confirm_sales_order_atomic", p2_slow)
        slow_holder["orig"] = {"st": st, **b}
    th_slow = threading.Thread(target=_run_slow_orig)
    th_slow.start()
    time.sleep(0.5)  # Đợi TX gốc giữ khóa tabGate0 Idempotency Key & đang in-flight (chưa commit!)
    rec2 = reconcile_one_command("worker-inflight", d2["cmd_id"], service)
    th_slow.join(timeout=20)
    ord2_erp = db_inspect_order(oid2)
    sub["case2_inflight_not_found_does_not_rollback_or_duplicate"] = {
        "lookup_during_inflight": rec2.get("lookup_status"),
        "retried_same_key": rec2.get("retried_same_key"),
        "worker_got_replay": rec2.get("idempotent_replay"),
        "final_status": rec2.get("final_status"),
        "orig_so": slow_holder.get("orig", {}).get("sales_order"),
        "worker_so": rec2.get("erp_doc_name"),
        "erp_so_count": len(ord2_erp["sales_orders"]),
        "erp_usage_count": len(ord2_erp["coupon_usages"]),
        "passed": (
            rec2.get("lookup_status") == "NOT_FOUND"
            and rec2.get("retried_same_key") is True
            and rec2.get("idempotent_replay") is True
            and rec2.get("final_status") == "succeeded"
            and len(ord2_erp["sales_orders"]) == 1
            and len(ord2_erp["coupon_usages"]) == 1
            and rec2.get("erp_doc_name") == slow_holder.get("orig", {}).get("sales_order")
        ),
    }

    # Case 3: ERPNext rollback trước commit:
    # (3a) Rollback trước commit do lỗi 500 trên SKU đủ tồn -> 0 SO/0 SRE/0 voucher -> worker retry cùng key thành công đúng 1 SO
    # (3b) Rollback trước commit do hết tồn trên sku_zero -> worker retry cùng key nhận 417 xác định -> rejected!
    oid3a = f"GATE0-07-C3A-{RUN_TAG}"
    k3a = f"g07-c3a-{RUN_TAG}"
    p3a = {
        "idempotency_key": k3a, "cskh_order_id": oid3a, "cskh_contact_id": f"c07-{RUN_TAG}",
        "customer": cust_a, "price_list": PL_RETAIL,
        "items": [{"item_code": sku, "warehouse": WH_MAIN, "qty": 1}], "voucher_code": vc,
    }
    d3a = asyncio.run(pg_dispatch_command("confirm_order", oid3a, k3a, p3a))
    st3a_0, _, _ = rpc(service, "confirm_sales_order_atomic", {**p3a, "fault_inject": "fail_before_commit"})
    mid3a_erp = db_inspect_order(oid3a)
    asyncio.run(pg_mark_command_result(d3a["cmd_id"], "unknown_timeout", error_code="HTTP_500_BEFORE_COMMIT"))
    rec3a = reconcile_one_command("worker-c3a", d3a["cmd_id"], service)
    end3a_erp = db_inspect_order(oid3a)

    sku_zero = f"GATE0-07-ZERO-{RUN_TAG}"
    create_fresh_sku(admin, service, sku_zero, price_vnd=100000, initial_qty=0)
    oid3b = f"GATE0-07-C3B-{RUN_TAG}"
    k3b = f"g07-c3b-{RUN_TAG}"
    p3b = {
        "idempotency_key": k3b, "cskh_order_id": oid3b, "cskh_contact_id": f"c07-{RUN_TAG}",
        "customer": cust_a, "price_list": PL_RETAIL,
        "items": [{"item_code": sku_zero, "warehouse": WH_MAIN, "qty": 1}], "voucher_code": vc,
    }
    d3b = asyncio.run(pg_dispatch_command("confirm_order", oid3b, k3b, p3b))
    asyncio.run(pg_mark_command_result(d3b["cmd_id"], "unknown_timeout", error_code="SIMULATED_TIMEOUT_ON_OOS"))
    rec3b = reconcile_one_command("worker-c3b", d3b["cmd_id"], service)
    ord3b_erp = db_inspect_order(oid3b)
    sub["case3_erp_rollback_before_commit_and_definite_rejection"] = {
        "3a_first_500_status": st3a_0, "3a_so_after_500": len(mid3a_erp["sales_orders"]),
        "3a_reconcile": rec3a, "3a_final_so_count": len(end3a_erp["sales_orders"]),
        "3b_reconcile": rec3b, "3b_final_so_count": len(ord3b_erp["sales_orders"]),
        "passed": (
            st3a_0 == 500 and len(mid3a_erp["sales_orders"]) == 0
            and rec3a["final_status"] == "succeeded" and len(end3a_erp["sales_orders"]) == 1
            and rec3b["final_status"] == "rejected" and rec3b.get("error_code") == "INSUFFICIENT_STOCK"
            and len(ord3b_erp["sales_orders"]) == 0
        ),
    }

    # Case 4: Process FastAPI chết NGAY SAU khi dispatch PG TX 1 (chưa kịp gọi ERPNext) -> khôi phục hoàn toàn từ canonical_payload trong PG!
    oid4 = f"GATE0-07-C4-{RUN_TAG}"
    k4 = f"g07-c4-{RUN_TAG}"
    p4 = {
        "idempotency_key": k4, "cskh_order_id": oid4, "cskh_contact_id": f"c07-{RUN_TAG}",
        "customer": cust_a, "price_list": PL_RETAIL,
        "items": [{"item_code": sku, "warehouse": WH_MAIN, "qty": 1}],
    }
    d4 = asyncio.run(pg_dispatch_command("confirm_order", oid4, k4, p4))
    # KHÔNG gọi ERPNext (mô phỏng FastAPI crash ngay sau PG TX 1!) -> Worker khởi động lại đọc canonical_payload từ PG và thực thi!
    rec4 = reconcile_one_command("worker-restart-c4", d4["cmd_id"], service)
    ord4_erp = db_inspect_order(oid4)
    sub["case4_crash_after_dispatch_recovers_from_pg_canonical_payload"] = {
        "reconcile": rec4, "erp_so_count": len(ord4_erp["sales_orders"]),
        "passed": rec4["final_status"] == "succeeded" and len(ord4_erp["sales_orders"]) == 1,
    }

    # Case 5: Process chết SAU ERPNext commit nhưng TRƯỚC khi cập nhật PG TX 2!
    oid5 = f"GATE0-07-C5-{RUN_TAG}"
    k5 = f"g07-c5-{RUN_TAG}"
    p5 = {
        "idempotency_key": k5, "cskh_order_id": oid5, "cskh_contact_id": f"c07-{RUN_TAG}",
        "customer": cust_a, "price_list": PL_RETAIL,
        "items": [{"item_code": sku, "warehouse": WH_MAIN, "qty": 1}],
    }
    d5 = asyncio.run(pg_dispatch_command("confirm_order", oid5, k5, p5))
    st5, r5, _ = rpc(service, "confirm_sales_order_atomic", p5)
    assert st5 == 200 and r5.get("ok")
    # Mô phỏng crash TRƯỚC khi PG TX 2 cập nhật (PG vẫn ở status='dispatched' / projection chưa có SO!)
    rec5 = reconcile_one_command("worker-restart-c5", d5["cmd_id"], service)
    ord5_erp = db_inspect_order(oid5)
    proj5 = asyncio.run(_get_proj(oid5))
    sub["case5_crash_after_erp_commit_before_pg_update"] = {
        "reconcile": rec5, "erp_so_count": len(ord5_erp["sales_orders"]),
        "pg_so": proj5.get("erp_sales_order"), "pg_sync": proj5.get("sync_status"),
        "passed": rec5["lookup_status"] == "COMMITTED" and rec5["final_status"] == "succeeded" and len(ord5_erp["sales_orders"]) == 1 and proj5.get("erp_sales_order") == r5["sales_order"],
    }

    # Case 6: Hai reconciliation worker CÙNG tranh chấp claim lease 1 command -> CHỈ 1 worker thắng lease!
    oid6 = f"GATE0-07-C6-{RUN_TAG}"
    k6 = f"g07-c6-{RUN_TAG}"
    p6 = {
        "idempotency_key": k6, "cskh_order_id": oid6, "cskh_contact_id": f"c07-{RUN_TAG}",
        "customer": cust_a, "price_list": PL_RETAIL,
        "items": [{"item_code": sku, "warehouse": WH_MAIN, "qty": 1}],
    }
    d6 = asyncio.run(pg_dispatch_command("confirm_order", oid6, k6, p6))
    asyncio.run(pg_mark_command_result(d6["cmd_id"], "unknown_timeout", error_code="TEST_LEASE"))
    async def _race_lease() -> tuple[Any, Any]:
        return await asyncio.gather(
            pg_claim_lease("worker-A", d6["cmd_id"], lease_seconds=60),
            pg_claim_lease("worker-B", d6["cmd_id"], lease_seconds=60),
        )
    cl_a, cl_b = asyncio.run(_race_lease())
    lease_winners = sum(1 for x in (cl_a, cl_b) if x is not None)
    sub["case6_two_workers_lease_exclusivity"] = {
        "worker_a_claimed": cl_a is not None, "worker_b_claimed": cl_b is not None,
        "winners": lease_winners,
        "passed": lease_winners == 1,
    }

    # Case 7 & 8: Retry cùng key + cùng payload -> idempotent; cùng key + khác payload -> 409 tại CẢ PG lẫn ERPNext!
    d7_replay = asyncio.run(pg_dispatch_command("confirm_order", oid5, k5, p5))
    p5_diff = dict(p5)
    p5_diff["items"] = [{"item_code": sku, "warehouse": WH_MAIN, "qty": 2}]
    d8_pg_409 = asyncio.run(pg_dispatch_command("confirm_order", oid5, k5, p5_diff))
    st8_erp, r8_erp, _ = rpc(service, "confirm_sales_order_atomic", p5_diff)
    sub["case7_8_same_key_replay_and_diff_payload_409_both_tiers"] = {
        "pg_replay_ok": d7_replay.get("idempotent_replay") is True,
        "pg_409": d8_pg_409.get("http_status") == 409 and d8_pg_409.get("error_code") == "IDEMPOTENCY_PAYLOAD_MISMATCH",
        "erp_409": st8_erp == 409 and r8_erp.get("error_code") == "IDEMPOTENCY_PAYLOAD_MISMATCH",
        "passed": (
            d7_replay.get("idempotent_replay") is True
            and d8_pg_409.get("http_status") == 409
            and st8_erp == 409 and r8_erp.get("error_code") == "IDEMPOTENCY_PAYLOAD_MISMATCH"
        ),
    }

    # Case 9: Command cũ (expected_revision=1) đến SAU khi đơn đã lên revision=2 + kiểm chứng đường manual_required!
    # Amend oid5 từ rev 1 -> rev 2
    st_am5, r_am5, _ = rpc(service, "amend_sales_order_atomic", {
        "idempotency_key": f"g07-am5-{RUN_TAG}", "cskh_order_id": oid5,
        "cskh_contact_id": f"c07-{RUN_TAG}", "expected_revision": 1,
        "items": [{"item_code": sku, "warehouse": WH_MAIN, "qty": 2}],
    })
    assert st_am5 == 200 and r_am5.get("revision") == 2
    # Gửi stale command với expected_revision=1 -> 409 STALE_ORDER_REVISION!
    st_stale9, r_stale9, _ = rpc(service, "cancel_sales_order_atomic", {
        "idempotency_key": f"g07-stale9-{RUN_TAG}", "cskh_order_id": oid5, "expected_revision": 1,
    })
    # Kiểm đường manual_required khi vượt ngưỡng max_attempts=2 mà ERPNext vẫn không truy cập được
    oid_man = f"GATE0-07-MAN-{RUN_TAG}"
    k_man = f"g07-man-{RUN_TAG}"
    p_man = {
        "idempotency_key": k_man, "cskh_order_id": oid_man, "cskh_contact_id": f"c07-{RUN_TAG}",
        "customer": cust_a, "price_list": PL_RETAIL,
        "items": [{"item_code": sku, "warehouse": WH_MAIN, "qty": 1}],
    }
    d_man = asyncio.run(pg_dispatch_command("confirm_order", oid_man, k_man, p_man, max_attempts=2))
    asyncio.run(pg_mark_command_result(d_man["cmd_id"], "unknown_timeout", error_code="NETWORK_DOWN"))
    m1 = reconcile_one_command("worker-m1", d_man["cmd_id"], service, simulate_unreachable=True)
    m2 = reconcile_one_command("worker-m2", d_man["cmd_id"], service, simulate_unreachable=True)
    proj_man = asyncio.run(_get_proj(oid_man))
    sub["case9_stale_revision_blocked_and_manual_required_path"] = {
        "stale_status": st_stale9, "stale_code": r_stale9.get("error_code"),
        "attempt1_status": m1["final_status"], "attempt2_status": m2["final_status"],
        "pg_manual_sync": proj_man.get("sync_status"),
        "passed": (
            st_stale9 == 409 and r_stale9.get("error_code") == "STALE_ORDER_REVISION"
            and m1["final_status"] == "pending_reconcile"
            and m2["final_status"] == "manual_required"
            and proj_man.get("sync_status") == "manual_required"
        ),
    }

    assertions = [{"name": k, "passed": bool(v["passed"]), **{sk: sv for sk, sv in v.items() if sk != "passed"}} for k, v in sub.items()]
    passed = all(a["passed"] for a in assertions)
    log_ref = save_suite_log("gate0_07", {"subtests": sub})

    return Gate0CaseResult(
        test_id="GATE0-07",
        scenario_id="GATE0-07",
        requirement_refs=["TI-F01", "DS-08", "BR-CROSS-06", "IT-02"],
        environment=ENV_META,
        preconditions="PostgreSQL `kiemthu` (commerce_commands + order_projections), DropResponseProxy TCP cục bộ và ERPNext `gate0_commerce`.",
        expected="Đạt toàn bộ 9 ca fault injection: drop-response khôi phục 1 SO, in-flight NOT_FOUND không suy thành rollback và không tạo SO thứ 2, rollback trước commit -> rejected, crash sau dispatch/commit khôi phục từ PG, lease 2 worker loại trừ lẫn nhau, 409 mismatch, stale revision, manual_required.",
        actual=f"Đạt {sum(1 for a in assertions if a['passed'])}/{len(assertions)} ca fault injection end-to-end PG + MariaDB; in-flight NOT_FOUND retry đúng key nhận idempotent_replay=True với tổng SO=1.",
        iterations={"fault_injection_cases": 9},
        assertions=assertions,
        result="PASS" if passed else "FAIL",
        evidence_refs=[log_ref],
        failure_reason=None if passed else f"Thất bại: {[a['name'] for a in assertions if not a['passed']]}",
        remaining_risk="Lease worker được kiểm chứng bằng 2 coroutine trên 1 tiến trình Python kết nối PG thật; chưa kiểm chứng crash SIGKILL quy mô nhiều pod FastAPI song song.",
    )


# ---------------------------------------------------------------------------
# GATE0-08: Bảo vệ báo giá, bằng chứng xác nhận khách (TI-F04) & đồng thời đổi giá/SKU/policy
# ---------------------------------------------------------------------------
async def _create_quote_snapshot_pg(
    *,
    cskh_contact_id: str,
    conversation_id: str,
    cart: list[dict[str, Any]],
    quote_hash: str,
    grand_total_vnd: int,
    quote_message_ref: str,
    ttl_seconds: int = 1800,
    customer_confirmation_event_ref: str | None = None,
    confirmation_source: str | None = None,
    staff_actor: str | None = None,
) -> str:
    token = f"qt_{secrets.token_hex(12)}"
    exp = datetime.now(timezone.utc) + timedelta(seconds=ttl_seconds)
    status = "confirmed" if customer_confirmation_event_ref else "quoted"
    conn = await asyncpg.connect(PG_TEST_DSN)
    try:
        await conn.execute(
            """
            INSERT INTO gate0_harness.quote_snapshots
                (quote_token, cskh_contact_id, conversation_id, canonical_cart_json, quote_hash,
                 grand_total_vnd, quote_message_ref, customer_confirmation_event_ref,
                 confirmation_source, staff_actor, status, expires_at)
            VALUES ($1, $2, $3, $4::jsonb, $5, $6, $7, $8, $9, $10, $11, $12)
            """,
            token, cskh_contact_id, conversation_id,
            json.dumps(sorted(cart, key=lambda x: (x["item_code"], x["warehouse"])), sort_keys=True),
            quote_hash, grand_total_vnd, quote_message_ref, customer_confirmation_event_ref,
            confirmation_source, staff_actor, status, exp,
        )
        return token
    finally:
        await conn.close()


async def _validate_and_lock_quote_pg(
    *,
    quote_token: str,
    cskh_contact_id: str,
    conversation_id: str,
    cart: list[dict[str, Any]],
    command_id: int,
    caller_type: str = "ai_tool",
    ai_claimed_confirmed_bool: bool = False,
) -> dict[str, Any]:
    """Cổng kiểm soát TI-F04 phía server PG (chống LLM tự ghi boolean & chống 2 command dùng 1 token)."""
    norm_cart = json.dumps(sorted(cart, key=lambda x: (x["item_code"], x["warehouse"])), sort_keys=True)
    conn = await asyncpg.connect(PG_TEST_DSN)
    try:
        async with conn.transaction():
            row = await conn.fetchrow(
                "SELECT * FROM gate0_harness.quote_snapshots WHERE quote_token = $1 FOR UPDATE",
                quote_token,
            )
            if not row:
                return {"ok": False, "http_status": 404, "error_code": "QUOTE_TOKEN_NOT_FOUND"}
            if row["cskh_contact_id"] != cskh_contact_id:
                return {"ok": False, "http_status": 403, "error_code": "QUOTE_CUSTOMER_MISMATCH"}
            if row["conversation_id"] != conversation_id:
                return {"ok": False, "http_status": 403, "error_code": "QUOTE_CONVERSATION_MISMATCH"}
            if row["expires_at"] < datetime.now(timezone.utc):
                return {"ok": False, "http_status": 409, "error_code": "QUOTE_EXPIRED"}
            snap_cart = json.dumps(json.loads(row["canonical_cart_json"]), sort_keys=True)
            if snap_cart != norm_cart:
                return {"ok": False, "http_status": 409, "error_code": "QUOTE_PAYLOAD_TAMPERED"}

            # TI-F04: LLM boolean tuyệt đối không thay thế được customer_confirmation_event_ref phía server!
            if not row["customer_confirmation_event_ref"]:
                if caller_type == "ai_tool" and ai_claimed_confirmed_bool:
                    return {"ok": False, "http_status": 403, "error_code": "AI_BOOLEAN_CONFIRMATION_REJECTED"}
                return {"ok": False, "http_status": 403, "error_code": "CUSTOMER_CONFIRMATION_MISSING"}
            if caller_type == "dashboard_staff" and not row["staff_actor"]:
                return {"ok": False, "http_status": 403, "error_code": "STAFF_ACTOR_AUDIT_MISSING"}

            # Kiểm tra trạng thái token: cho phép retry CÙNG command_id khi đang in_flight, chặn command khác!
            if row["status"] == "consumed":
                return {"ok": False, "http_status": 409, "error_code": "QUOTE_TOKEN_ALREADY_CONSUMED"}
            if row["status"] == "in_flight":
                if int(row["locked_by_command_id"] or 0) == command_id:
                    return {"ok": True, "retry_same_command": True, "quote_hash": row["quote_hash"]}
                return {"ok": False, "http_status": 409, "error_code": "QUOTE_TOKEN_LOCKED_BY_OTHER_COMMAND"}

            await conn.execute(
                "UPDATE gate0_harness.quote_snapshots SET status = 'in_flight', locked_by_command_id = $2 WHERE quote_token = $1",
                quote_token, command_id,
            )
            return {"ok": True, "retry_same_command": False, "quote_hash": row["quote_hash"]}
    finally:
        await conn.close()


async def _consume_override_approval_pg(approval_id: str, cskh_contact_id: str, cart_hash: str, amount_vnd: int, order_id: str) -> dict[str, Any]:
    conn = await asyncpg.connect(PG_TEST_DSN)
    try:
        async with conn.transaction():
            r = await conn.fetchrow(
                "SELECT * FROM gate0_harness.discount_override_approvals WHERE approval_id = $1 FOR UPDATE",
                approval_id,
            )
            if not r:
                return {"ok": False, "error_code": "APPROVAL_NOT_FOUND"}
            if r["status"] != "approved" or r["used_by_order_id"] is not None:
                return {"ok": False, "error_code": "APPROVAL_ALREADY_USED"}
            if r["cskh_contact_id"] != cskh_contact_id or r["cart_hash"] != cart_hash or int(r["approved_amount_vnd"]) != amount_vnd:
                return {"ok": False, "error_code": "APPROVAL_BINDING_MISMATCH"}
            await conn.execute(
                "UPDATE gate0_harness.discount_override_approvals SET status = 'consumed', used_by_order_id = $2 WHERE approval_id = $1",
                approval_id, order_id,
            )
            return {"ok": True}
    finally:
        await conn.close()


def run_gate0_08(clients: dict[str, Any], cust_a: str) -> Gate0CaseResult:
    admin = clients["admin"]
    service = clients["service"]
    sub: dict[str, Any] = {}
    disable_all_gate0_auto_policies()

    sku = f"GATE0-08-SKU-{RUN_TAG}"
    create_fresh_sku(admin, service, sku, price_vnd=100000, initial_qty=30)
    cart = [{"item_code": sku, "warehouse": WH_MAIN, "qty": 1}]
    _, q_res, _ = rpc(service, "quote_order", {
        "cskh_contact_id": f"cust08-{RUN_TAG}", "price_list": PL_RETAIL, "items": cart,
    })
    q = q_res["quote"]

    # 1..7: Các ca kiểm tra TI-F04 trên quote_snapshots PG
    tok_valid = asyncio.run(_create_quote_snapshot_pg(
        cskh_contact_id=f"cust08-{RUN_TAG}", conversation_id=f"conv08-{RUN_TAG}",
        cart=cart, quote_hash=q["quote_hash"], grand_total_vnd=q["grand_total_vnd"],
        quote_message_ref=f"msg-quote-{RUN_TAG}",
        customer_confirmation_event_ref=f"evt-cust-yes-{RUN_TAG}", confirmation_source="customer_inbound_message",
    ))
    tok_unconf = asyncio.run(_create_quote_snapshot_pg(
        cskh_contact_id=f"cust08-{RUN_TAG}", conversation_id=f"conv08-{RUN_TAG}",
        cart=cart, quote_hash=q["quote_hash"], grand_total_vnd=q["grand_total_vnd"],
        quote_message_ref=f"msg-q-unconf-{RUN_TAG}", customer_confirmation_event_ref=None,
    ))
    tok_exp = asyncio.run(_create_quote_snapshot_pg(
        cskh_contact_id=f"cust08-{RUN_TAG}", conversation_id=f"conv08-{RUN_TAG}",
        cart=cart, quote_hash=q["quote_hash"], grand_total_vnd=q["grand_total_vnd"],
        quote_message_ref=f"msg-q-exp-{RUN_TAG}", customer_confirmation_event_ref=f"evt-exp-{RUN_TAG}",
        ttl_seconds=-10,
    ))
    tok_staff = asyncio.run(_create_quote_snapshot_pg(
        cskh_contact_id=f"cust08-{RUN_TAG}", conversation_id=f"conv08-{RUN_TAG}",
        cart=cart, quote_hash=q["quote_hash"], grand_total_vnd=q["grand_total_vnd"],
        quote_message_ref=f"msg-q-stf-{RUN_TAG}", customer_confirmation_event_ref=f"evt-call-rec-{RUN_TAG}",
        confirmation_source="dashboard_staff_recorded", staff_actor="staff_linh@blanica",
    ))

    # Kiểm 7 ca lỗi/từ chối
    r_unconf = asyncio.run(_validate_and_lock_quote_pg(
        quote_token=tok_unconf, cskh_contact_id=f"cust08-{RUN_TAG}", conversation_id=f"conv08-{RUN_TAG}",
        cart=cart, command_id=8001, caller_type="ai_tool", ai_claimed_confirmed_bool=False,
    ))
    r_ai_bool = asyncio.run(_validate_and_lock_quote_pg(
        quote_token=tok_unconf, cskh_contact_id=f"cust08-{RUN_TAG}", conversation_id=f"conv08-{RUN_TAG}",
        cart=cart, command_id=8002, caller_type="ai_tool", ai_claimed_confirmed_bool=True,
    ))
    r_exp = asyncio.run(_validate_and_lock_quote_pg(
        quote_token=tok_exp, cskh_contact_id=f"cust08-{RUN_TAG}", conversation_id=f"conv08-{RUN_TAG}",
        cart=cart, command_id=8003,
    ))
    r_wrong_cust = asyncio.run(_validate_and_lock_quote_pg(
        quote_token=tok_valid, cskh_contact_id="other-cust", conversation_id=f"conv08-{RUN_TAG}",
        cart=cart, command_id=8004,
    ))
    r_wrong_conv = asyncio.run(_validate_and_lock_quote_pg(
        quote_token=tok_valid, cskh_contact_id=f"cust08-{RUN_TAG}", conversation_id="other-conv",
        cart=cart, command_id=8005,
    ))
    r_tampered = asyncio.run(_validate_and_lock_quote_pg(
        quote_token=tok_valid, cskh_contact_id=f"cust08-{RUN_TAG}", conversation_id=f"conv08-{RUN_TAG}",
        cart=[{"item_code": sku, "warehouse": WH_MAIN, "qty": 2}], command_id=8006,
    ))
    r_staff_ok = asyncio.run(_validate_and_lock_quote_pg(
        quote_token=tok_staff, cskh_contact_id=f"cust08-{RUN_TAG}", conversation_id=f"conv08-{RUN_TAG}",
        cart=cart, command_id=8007, caller_type="dashboard_staff",
    ))
    sub["tif04_validation_rules_and_staff_actor"] = {
        "unconfirmed": r_unconf.get("error_code"),
        "ai_boolean_rejected": r_ai_bool.get("error_code"),
        "expired": r_exp.get("error_code"),
        "wrong_customer": r_wrong_cust.get("error_code"),
        "wrong_conversation": r_wrong_conv.get("error_code"),
        "tampered_payload": r_tampered.get("error_code"),
        "staff_with_actor_ok": r_staff_ok.get("ok"),
        "passed": (
            r_unconf.get("error_code") == "CUSTOMER_CONFIRMATION_MISSING"
            and r_ai_bool.get("error_code") == "AI_BOOLEAN_CONFIRMATION_REJECTED"
            and r_exp.get("error_code") == "QUOTE_EXPIRED"
            and r_wrong_cust.get("error_code") == "QUOTE_CUSTOMER_MISMATCH"
            and r_wrong_conv.get("error_code") == "QUOTE_CONVERSATION_MISMATCH"
            and r_tampered.get("error_code") == "QUOTE_PAYLOAD_TAMPERED"
            and r_staff_ok.get("ok") is True
        ),
    }

    # 8 & 9: Hai command KHÁC NHAU đua dùng cùng tok_valid -> CHỈ 1 chiếm in_flight; command khác bị chặn trong unknown_timeout, nhưng RETRY cùng command_id được phép!
    async def _race_two_cmds_same_token() -> tuple[dict[str, Any], dict[str, Any]]:
        return await asyncio.gather(
            _validate_and_lock_quote_pg(quote_token=tok_valid, cskh_contact_id=f"cust08-{RUN_TAG}", conversation_id=f"conv08-{RUN_TAG}", cart=cart, command_id=8101),
            _validate_and_lock_quote_pg(quote_token=tok_valid, cskh_contact_id=f"cust08-{RUN_TAG}", conversation_id=f"conv08-{RUN_TAG}", cart=cart, command_id=8102),
        )
    rc1, rc2 = asyncio.run(_race_two_cmds_same_token())
    winner_cmd = 8101 if rc1.get("ok") else 8102
    loser_cmd = 8102 if winner_cmd == 8101 else 8101
    # Trong lúc winner_cmd đang in_flight / unknown_timeout:
    r_other_while_pending = asyncio.run(_validate_and_lock_quote_pg(
        quote_token=tok_valid, cskh_contact_id=f"cust08-{RUN_TAG}", conversation_id=f"conv08-{RUN_TAG}", cart=cart, command_id=loser_cmd,
    ))
    r_same_retry = asyncio.run(_validate_and_lock_quote_pg(
        quote_token=tok_valid, cskh_contact_id=f"cust08-{RUN_TAG}", conversation_id=f"conv08-{RUN_TAG}", cart=cart, command_id=winner_cmd,
    ))
    # Xác nhận đơn thật trên ERPNext bằng quote_hash của winner_cmd
    st_ok8, r_ok8, _ = rpc(service, "confirm_sales_order_atomic", {
        "idempotency_key": f"g08-valid-{RUN_TAG}", "cskh_order_id": f"GATE0-08-OVALID-{RUN_TAG}",
        "cskh_contact_id": f"cust08-{RUN_TAG}", "customer": cust_a, "price_list": PL_RETAIL,
        "items": cart, "expected_quote_hash": r_same_retry["quote_hash"],
    })
    sub["concurrent_token_lock_and_same_cmd_retry_during_pending"] = {
        "race_winners": sum(1 for x in (rc1, rc2) if x.get("ok")),
        "other_blocked_during_pending": r_other_while_pending.get("error_code"),
        "same_cmd_retry_allowed": r_same_retry.get("retry_same_command"),
        "erp_confirm_ok": st_ok8 == 200 and r_ok8.get("ok"),
        "passed": (
            sum(1 for x in (rc1, rc2) if x.get("ok")) == 1
            and r_other_while_pending.get("error_code") == "QUOTE_TOKEN_LOCKED_BY_OTHER_COMMAND"
            and r_same_retry.get("ok") is True and r_same_retry.get("retry_same_command") is True
            and st_ok8 == 200 and r_ok8.get("ok")
        ),
    }

    # Override approval single-use binding check
    async def _test_override_approval() -> dict[str, Any]:
        aid = f"APR-{RUN_TAG}"
        conn = await asyncpg.connect(PG_TEST_DSN)
        try:
            await conn.execute(
                "INSERT INTO gate0_harness.discount_override_approvals (approval_id, cskh_contact_id, cart_hash, approved_amount_vnd, approved_by) "
                "VALUES ($1, $2, $3, 15000, 'manager_an')",
                aid, f"cust08-{RUN_TAG}", q["quote_hash"],
            )
        finally:
            await conn.close()
        wrong_amt = await _consume_override_approval_pg(aid, f"cust08-{RUN_TAG}", q["quote_hash"], 20000, "O-BAD")
        first_use = await _consume_override_approval_pg(aid, f"cust08-{RUN_TAG}", q["quote_hash"], 15000, f"O-OV1-{RUN_TAG}")
        second_use = await _consume_override_approval_pg(aid, f"cust08-{RUN_TAG}", q["quote_hash"], 15000, f"O-OV2-{RUN_TAG}")
        return {
            "wrong_amt": wrong_amt.get("error_code"), "first_ok": first_use.get("ok"), "reuse_blocked": second_use.get("error_code"),
            "passed": wrong_amt.get("error_code") == "APPROVAL_BINDING_MISMATCH" and first_use.get("ok") and second_use.get("error_code") == "APPROVAL_ALREADY_USED",
        }
    sub["override_approval_single_use_and_binding"] = asyncio.run(_test_override_approval())

    # 10 & 11: Giá, trạng thái SKU, hoặc Policy thay đổi SAU báo giá & ĐỒNG THỜI với confirm_order!
    # 10a. Thay đổi giá đồng thời (6 vòng Barrier(2))
    price_race_safe = 0
    for r in range(1, 7):
        sp = f"GATE0-08-PR-{RUN_TAG}-R{r}"
        create_fresh_sku(admin, service, sp, price_vnd=100000, initial_qty=5)
        _, qp, _ = rpc(service, "quote_order", {
            "cskh_contact_id": f"c08-pr-{r}", "price_list": PL_RETAIL,
            "items": [{"item_code": sp, "warehouse": WH_MAIN, "qty": 1}],
        })
        old_hash = qp["quote"]["quote_hash"]
        _, ip_rows, _ = admin.list_docs("Item Price", filters=[["item_code", "=", sp], ["price_list", "=", PL_RETAIL]], fields=["name"])
        ip_name = ip_rows[0]["name"]
        bar = threading.Barrier(2)
        out_pr: dict[str, Any] = {}
        def _c_pr() -> None:
            bar.wait(timeout=15)
            st, b, _ = rpc(service, "confirm_sales_order_atomic", {
                "idempotency_key": f"g08-pr-c-{RUN_TAG}-{r}", "cskh_order_id": f"GATE0-08-OPR-{RUN_TAG}-{r}",
                "cskh_contact_id": f"c08-pr-{r}", "customer": cust_a, "price_list": PL_RETAIL,
                "items": [{"item_code": sp, "warehouse": WH_MAIN, "qty": 1}], "expected_quote_hash": old_hash,
            })
            out_pr["confirm"] = {"st": st, **b}
        def _mut_pr() -> None:
            bar.wait(timeout=15)
            st, b, _ = admin.update_doc("Item Price", ip_name, {"price_list_rate": 135000})
            out_pr["mut"] = {"st": st}
        with ThreadPoolExecutor(max_workers=2) as pool:
            pool.submit(_c_pr)
            pool.submit(_mut_pr)
        c = out_pr["confirm"]
        # An toàn tuyệt đối: HOẶC chốt đúng giá cũ 100,000đ (trước khi đổi giá) HOẶC bị chặn 409 PRICE_OR_PROMO_CHANGED!
        # TUYỆT ĐỐI KHÔNG bao giờ chốt đơn ở giá 135,000đ mà khách chưa đồng ý!
        if (c.get("ok") and float(c.get("erp_grand_total") or 0) == 100000.0) or (not c.get("ok") and c.get("st") == 409 and c.get("error_code") == "PRICE_OR_PROMO_CHANGED"):
            price_race_safe += 1

    # 10b. Khóa sản phẩm (disabled=1) đồng thời với confirm_order (6 vòng)
    item_race_safe = 0
    for r in range(1, 7):
        si = f"GATE0-08-IT-{RUN_TAG}-R{r}"
        create_fresh_sku(admin, service, si, price_vnd=100000, initial_qty=5)
        _, qi, _ = rpc(service, "quote_order", {
            "cskh_contact_id": f"c08-it-{r}", "price_list": PL_RETAIL,
            "items": [{"item_code": si, "warehouse": WH_MAIN, "qty": 1}],
        })
        old_hash = qi["quote"]["quote_hash"]
        bar = threading.Barrier(2)
        out_it: dict[str, Any] = {}
        def _c_it() -> None:
            bar.wait(timeout=15)
            st, b, _ = rpc(service, "confirm_sales_order_atomic", {
                "idempotency_key": f"g08-it-c-{RUN_TAG}-{r}", "cskh_order_id": f"GATE0-08-OIT-{RUN_TAG}-{r}",
                "cskh_contact_id": f"c08-it-{r}", "customer": cust_a, "price_list": PL_RETAIL,
                "items": [{"item_code": si, "warehouse": WH_MAIN, "qty": 1}], "expected_quote_hash": old_hash,
            })
            out_it["confirm"] = {"st": st, **b}
        def _mut_it() -> None:
            bar.wait(timeout=15)
            st, _, _ = admin.update_doc("Item", si, {"disabled": 1})
            out_it["mut"] = {"st": st}
        with ThreadPoolExecutor(max_workers=2) as pool:
            pool.submit(_c_it)
            pool.submit(_mut_it)
        c = out_it["confirm"]
        # Thêm kiểm tra sau khi disabled=1 chắc chắn bị chặn ITEM_NOT_SELLABLE!
        st_after_dis, r_after_dis, _ = rpc(service, "confirm_sales_order_atomic", {
            "idempotency_key": f"g08-it-post-{RUN_TAG}-{r}", "cskh_order_id": f"GATE0-08-OITPOST-{RUN_TAG}-{r}",
            "cskh_contact_id": f"c08-it-{r}", "customer": cust_a, "price_list": PL_RETAIL,
            "items": [{"item_code": si, "warehouse": WH_MAIN, "qty": 1}], "expected_quote_hash": old_hash,
        })
        if (
            ((c.get("ok") and float(c.get("erp_grand_total") or 0) == 100000.0) or (not c.get("ok") and c.get("error_code") == "ITEM_NOT_SELLABLE"))
            and st_after_dis == 409 and r_after_dis.get("error_code") == "ITEM_NOT_SELLABLE"
        ):
            item_race_safe += 1

    # 10c. Sửa/tắt Promotion Policy đồng thời với confirm_order (6 vòng)
    pol_race_safe = 0
    for r in range(1, 7):
        pc8 = f"GATE0-08-POL-{RUN_TAG}-R{r}"
        vc8 = f"G08P-{RUN_TAG}-R{r}"
        upsert_policy({
            "policy_code": pc8, "policy_type": "voucher", "voucher_code": vc8,
            "discount_scope": "order", "discount_type": "fixed", "discount_value": 15000,
            "max_total_uses": 5, "max_per_customer": 5, "version": 1,
        })
        _, qpol, _ = rpc(service, "quote_order", {
            "cskh_contact_id": f"c08-pol-{r}", "price_list": PL_RETAIL,
            "items": cart, "voucher_code": vc8,
        })
        old_hash = qpol["quote"]["quote_hash"]
        bar = threading.Barrier(2)
        out_pol: dict[str, Any] = {}
        def _c_pol() -> None:
            bar.wait(timeout=15)
            st, b, _ = rpc(service, "confirm_sales_order_atomic", {
                "idempotency_key": f"g08-pol-c-{RUN_TAG}-{r}", "cskh_order_id": f"GATE0-08-OPOL-{RUN_TAG}-{r}",
                "cskh_contact_id": f"c08-pol-{r}", "customer": cust_a, "price_list": PL_RETAIL,
                "items": cart, "voucher_code": vc8, "expected_quote_hash": old_hash,
            })
            out_pol["confirm"] = {"st": st, **b}
        def _mut_pol() -> None:
            bar.wait(timeout=15)
            upsert_policy({
                "policy_code": pc8, "policy_type": "voucher", "voucher_code": vc8,
                "discount_scope": "order", "discount_type": "fixed", "discount_value": 5000,
                "max_total_uses": 5, "max_per_customer": 5, "version": 2,
            })
            out_pol["mut"] = {"ok": True}
        with ThreadPoolExecutor(max_workers=2) as pool:
            pool.submit(_c_pol)
            pool.submit(_mut_pol)
        c = out_pol["confirm"]
        # Sau khi policy đổi thành giảm 5k (version=2), mọi gọi lại với old_hash PHẢI bị chặn 409 PRICE_OR_PROMO_CHANGED!
        st_post_p, r_post_p, _ = rpc(service, "confirm_sales_order_atomic", {
            "idempotency_key": f"g08-pol-post-{RUN_TAG}-{r}", "cskh_order_id": f"GATE0-08-OPOLP-{RUN_TAG}-{r}",
            "cskh_contact_id": f"c08-pol-{r}", "customer": cust_a, "price_list": PL_RETAIL,
            "items": cart, "voucher_code": vc8, "expected_quote_hash": old_hash,
        })
        if (
            ((c.get("ok") and float(c.get("erp_grand_total") or 0) == 85000.0) or (not c.get("ok") and c.get("st") == 409 and c.get("error_code") == "PRICE_OR_PROMO_CHANGED"))
            and st_post_p == 409 and r_post_p.get("error_code") == "PRICE_OR_PROMO_CHANGED"
        ):
            pol_race_safe += 1

    sub["concurrent_price_item_policy_mutations_vs_confirm"] = {
        "price_race_safe": f"{price_race_safe}/6",
        "item_disable_race_safe": f"{item_race_safe}/6",
        "policy_edit_race_safe": f"{pol_race_safe}/6",
        "passed": price_race_safe == 6 and item_race_safe == 6 and pol_race_safe == 6,
    }

    assertions = [{"name": k, "passed": bool(v["passed"]), **{sk: sv for sk, sv in v.items() if sk != "passed"}} for k, v in sub.items()]
    passed = all(a["passed"] for a in assertions)
    log_ref = save_suite_log("gate0_08", {"subtests": sub})

    return Gate0CaseResult(
        test_id="GATE0-08",
        scenario_id="GATE0-08",
        requirement_refs=["TI-F04", "GC-20", "GC-21", "DH-03", "DH-04"],
        environment=ENV_META,
        preconditions="Bảng quote_snapshots & discount_override_approvals trên PG `kiemthu` + ERPNext `gate0_commerce` (không gọi LLM thật).",
        expected="Chặn quote chưa xác nhận, AI truyền boolean trần, hết hạn, sai khách/hội thoại, sửa payload, 2 command đua 1 token, tái dùng override approval; đồng thời đổi giá/SKU/policy không bao giờ chốt sai giá đã báo.",
        actual=f"Đạt {sum(1 for a in assertions if a['passed'])}/{len(assertions)} nhóm kiểm thử TI-F04; đua đổi giá={price_race_safe}/6, khóa SKU={item_race_safe}/6, sửa policy={pol_race_safe}/6.",
        iterations={"price_race": 6, "item_disable_race": 6, "policy_edit_race": 6},
        assertions=assertions,
        result="PASS" if passed else "FAIL",
        evidence_refs=[log_ref],
        failure_reason=None if passed else f"Thất bại: {[a['name'] for a in assertions if not a['passed']]}",
        remaining_risk="Chưa kiểm thử end-to-end với kênh hội thoại Zalo/Meta thật để kiểm tra trích xuất `customer_confirmation_event_ref` ở lớp webhook.",
    )


# ---------------------------------------------------------------------------
# GATE0-09: Kiểm kê & Khóa bán bền vững khi thiếu tồn (TI-F06 & OPEN-04)
# ---------------------------------------------------------------------------
def run_gate0_09(clients: dict[str, Any], cust_a: str) -> Gate0CaseResult:
    admin = clients["admin"]
    service = clients["service"]
    sub: dict[str, Any] = {}
    disable_all_gate0_auto_policies()

    # 1. Kiểm kê khi SRE = 0 -> Stock Reconciliation chuẩn
    sku_a = f"GATE0-09-NOSRE-{RUN_TAG}"
    create_fresh_sku(admin, service, sku_a, price_vnd=100000, initial_qty=5)
    st_a, r_a, _ = rpc(service, "reconcile_stock_controlled", {
        "idempotency_key": f"g09-a-{RUN_TAG}", "item_code": sku_a, "warehouse": WH_MAIN, "counted_qty": 8,
    })
    info_a = db_inspect_sku(sku_a)
    sub["stocktake_no_sre_native_reconciliation"] = {
        "status": st_a, "branch": r_a.get("branch"), "actual": info_a["bin"]["actual_qty"], "sle": info_a["latest_sle_qty"],
        "passed": st_a == 200 and r_a.get("ok") and r_a.get("branch") == "stock_reconciliation_native" and info_a["bin"]["actual_qty"] == 8.0 and info_a["latest_sle_qty"] == 8.0,
    }

    # 2. Kiểm kê khi có SRE nhưng counted_qty >= reserved_stock -> Stock Entry bù chênh lệch (lách POC-TK-10 an toàn!)
    sku_b = f"GATE0-09-SUFSRE-{RUN_TAG}"
    create_fresh_sku(admin, service, sku_b, price_vnd=100000, initial_qty=5)
    rpc(service, "confirm_sales_order_atomic", {
        "idempotency_key": f"g09-bc-{RUN_TAG}", "cskh_order_id": f"GATE0-09-OB-{RUN_TAG}",
        "cskh_contact_id": f"c09-{RUN_TAG}", "customer": cust_a, "price_list": PL_RETAIL,
        "items": [{"item_code": sku_b, "warehouse": WH_MAIN, "qty": 2}],
    })
    st_b, r_b, _ = rpc(service, "reconcile_stock_controlled", {
        "idempotency_key": f"g09-b-{RUN_TAG}", "item_code": sku_b, "warehouse": WH_MAIN, "counted_qty": 3,
    })
    info_b = db_inspect_sku(sku_b)
    sub["stocktake_counted_gte_reserved_compensating_se"] = {
        "status": st_b, "branch": r_b.get("branch"), "actual": info_b["bin"]["actual_qty"], "sre": info_b["active_sre_sum"],
        "passed": st_b == 200 and r_b.get("ok") and r_b.get("branch") == "stock_entry_compensating_delta" and info_b["bin"]["actual_qty"] == 3.0 and info_b["active_sre_sum"] == 2.0,
    }

    # 3..9: Kiểm kê thấp hơn lượng đang giữ (actual=5, reserved=3 [2 đơn: O1 qty=2, O2 qty=1], counted=1!)
    sku_c = f"GATE0-09-SHORT-{RUN_TAG}"
    create_fresh_sku(admin, service, sku_c, price_vnd=100000, initial_qty=5)
    oid_c1 = f"GATE0-09-OC1-{RUN_TAG}"
    oid_c2 = f"GATE0-09-OC2-{RUN_TAG}"
    _, rc1, _ = rpc(service, "confirm_sales_order_atomic", {
        "idempotency_key": f"g09-cc1-{RUN_TAG}", "cskh_order_id": oid_c1,
        "cskh_contact_id": f"c09-1-{RUN_TAG}", "customer": cust_a, "price_list": PL_RETAIL,
        "items": [{"item_code": sku_c, "warehouse": WH_MAIN, "qty": 2}],
    })
    _, rc2, _ = rpc(service, "confirm_sales_order_atomic", {
        "idempotency_key": f"g09-cc2-{RUN_TAG}", "cskh_order_id": oid_c2,
        "cskh_contact_id": f"c09-2-{RUN_TAG}", "customer": cust_a, "price_list": PL_RETAIL,
        "items": [{"item_code": sku_c, "warehouse": WH_MAIN, "qty": 1}],
    })

    # Kiểm kê counted=1 < reserved=3 -> trả HTTP 409 NHƯNG lưu bền vững sự kiện + Stock Hold!
    st_short, r_short, _ = rpc(service, "reconcile_stock_controlled", {
        "idempotency_key": f"g09-short-{RUN_TAG}", "item_code": sku_c, "warehouse": WH_MAIN, "counted_qty": 1,
    })
    info_short = db_inspect_sku(sku_c)
    affected_sos = [a["sales_order"] for a in r_short.get("affected_sales_orders", [])]
    sub["stocktake_below_reserved_persists_event_and_hold_despite_409"] = {
        "http_status": st_short, "error_code": r_short.get("error_code"),
        "hold_status_in_db": (info_short["hold"] or {}).get("status"),
        "event_count_in_db": len(info_short["discrepancy_events"]),
        "affected_sos": affected_sos,
        "actual_unchanged": info_short["bin"]["actual_qty"],
        "sre_not_auto_cancelled": info_short["active_sre_sum"],
        "passed": (
            st_short == 409 and r_short.get("error_code") == "STOCKTAKE_BELOW_RESERVED_HOLD_APPLIED"
            and (info_short["hold"] or {}).get("status") == "ACTIVE"
            and len(info_short["discrepancy_events"]) >= 1
            and rc1["sales_order"] in affected_sos and rc2["sales_order"] in affected_sos
            and info_short["bin"]["actual_qty"] == 5.0
            and info_short["active_sre_sum"] == 3.0
        ),
    }

    # Đơn mới & AI kiểm tồn bán đều bị chặn khi SKU đang hold!
    _, sell_while_hold, _ = rpc(service, "get_sellable_stock", {"item_code": sku_c, "warehouse": WH_MAIN}, use_get=True)
    st_new_blk, r_new_blk, _ = rpc(service, "confirm_sales_order_atomic", {
        "idempotency_key": f"g09-newblk-{RUN_TAG}", "cskh_order_id": f"GATE0-09-ONEW-{RUN_TAG}",
        "cskh_contact_id": f"c09-3-{RUN_TAG}", "customer": cust_a, "price_list": PL_RETAIL,
        "items": [{"item_code": sku_c, "warehouse": WH_MAIN, "qty": 1}],
    })
    sub["new_order_and_ai_blocked_while_held"] = {
        "ai_sellable": sell_while_hold.get("sellable"), "ai_avail": sell_while_hold.get("available_for_sale"),
        "ai_hold_active": sell_while_hold.get("hold_active"),
        "new_order_status": st_new_blk, "new_order_code": r_new_blk.get("error_code"),
        "passed": (
            sell_while_hold.get("hold_active") is True
            and sell_while_hold.get("sellable") is False
            and sell_while_hold.get("available_for_sale") == 0.0
            and st_new_blk == 409 and r_new_blk.get("error_code") == "SKU_ON_STOCK_DISCREPANCY_HOLD"
        ),
    }

    # Kiểm kê đua đồng thời với confirm_order (10 vòng Barrier(2)): 0 đơn lọt qua sau khi hold kích hoạt!
    race_hold_ok = 0
    for r in range(1, 11):
        sk_r = f"GATE0-09-RACE-{RUN_TAG}-R{r:02d}"
        create_fresh_sku(admin, service, sk_r, price_vnd=100000, initial_qty=5)
        # 1 đơn đang giữ 2 sp
        rpc(service, "confirm_sales_order_atomic", {
            "idempotency_key": f"g09-rinit-{RUN_TAG}-{r}", "cskh_order_id": f"GATE0-09-RI-{RUN_TAG}-{r}",
            "cskh_contact_id": f"c09-r-{r}", "customer": cust_a, "price_list": PL_RETAIL,
            "items": [{"item_code": sk_r, "warehouse": WH_MAIN, "qty": 2}],
        })
        bar = threading.Barrier(2)
        out_r: dict[str, Any] = {}
        def _st_r() -> None:
            bar.wait(timeout=15)
            st, b, _ = rpc(service, "reconcile_stock_controlled", {
                "idempotency_key": f"g09-rst-{RUN_TAG}-{r}", "item_code": sk_r, "warehouse": WH_MAIN, "counted_qty": 1,
            })
            out_r["stocktake"] = {"st": st, **b}
        def _cf_r() -> None:
            bar.wait(timeout=15)
            st, b, _ = rpc(service, "confirm_sales_order_atomic", {
                "idempotency_key": f"g09-rcf-{RUN_TAG}-{r}", "cskh_order_id": f"GATE0-09-RN-{RUN_TAG}-{r}",
                "cskh_contact_id": f"c09-rn-{r}", "customer": cust_a, "price_list": PL_RETAIL,
                "items": [{"item_code": sk_r, "warehouse": WH_MAIN, "qty": 1}],
            })
            out_r["confirm"] = {"st": st, **b}
        with ThreadPoolExecutor(max_workers=2) as pool:
            pool.submit(_st_r)
            pool.submit(_cf_r)
        post_r = db_inspect_sku(sk_r)
        # Trường hợp 1: stocktake vào trước -> hold ACTIVE, confirm bị chặn 409 SKU_ON_STOCK_DISCREPANCY_HOLD (active_sre=2)
        # Trường hợp 2: confirm vào trước -> active_sre=3, stocktake sau đó bắt giữ cả 2 đơn trong affected_sales_orders và bật hold ACTIVE!
        case_st_first = (
            out_r["stocktake"]["st"] == 409 and (post_r["hold"] or {}).get("status") == "ACTIVE"
            and not out_r["confirm"].get("ok") and out_r["confirm"].get("error_code") == "SKU_ON_STOCK_DISCREPANCY_HOLD"
            and post_r["active_sre_sum"] == 2.0
        )
        case_cf_first = (
            out_r["confirm"].get("ok") and out_r["stocktake"]["st"] == 409
            and (post_r["hold"] or {}).get("status") == "ACTIVE"
            and post_r["active_sre_sum"] == 3.0
            and len(out_r["stocktake"].get("affected_sales_orders", [])) == 2
        )
        if case_st_first or case_cf_first:
            race_hold_ok += 1
    sub["concurrent_stocktake_vs_confirm_10r"] = {"passed_rounds": f"{race_hold_ok}/10", "passed": race_hold_ok == 10}

    # Thử gỡ hold sớm khi chưa xử lý đơn liên quan -> BỊ CHẶN 409 HOLD_RELEASE_INVARIANT_NOT_RESTORED!
    st_prem, r_prem, _ = rpc(service, "release_stock_hold_controlled", {
        "item_code": sku_c, "warehouse": WH_MAIN, "verified_counted_qty": 1,
    })
    # Nhân viên chủ động hủy đơn O1 (qty=2) -> reserved giảm từ 3 xuống 1 (đúng bằng counted_qty=1; O2 qty=1 vẫn nguyên vẹn!)
    st_cx1, r_cx1, _ = rpc(service, "cancel_sales_order_atomic", {
        "idempotency_key": f"g09-cx1-{RUN_TAG}", "cskh_order_id": oid_c1, "expected_revision": 1,
    })
    # Vẫn chặn gỡ hold nếu chưa điều chỉnh tồn thực tế từ 5 xuống 1!
    st_prem2, r_prem2, _ = rpc(service, "release_stock_hold_controlled", {
        "item_code": sku_c, "warehouse": WH_MAIN, "verified_counted_qty": 1,
    })
    # Điều chỉnh kho có kiểm soát (counted=1 >= reserved=1) -> thành công (actual=1, reserved=1)!
    st_adj, r_adj, _ = rpc(service, "reconcile_stock_controlled", {
        "idempotency_key": f"g09-adj-{RUN_TAG}", "item_code": sku_c, "warehouse": WH_MAIN, "counted_qty": 1,
    })
    # Gỡ hold có kiểm soát sau khi bất biến đã khôi phục (actual=1, reserved=1, counted=1) -> RELEASED!
    st_rel, r_rel, _ = rpc(service, "release_stock_hold_controlled", {
        "item_code": sku_c, "warehouse": WH_MAIN, "verified_counted_qty": 1,
    })
    info_final = db_inspect_sku(sku_c)
    ord_c2_final = db_inspect_order(oid_c2)
    _, sell_after_rel, _ = rpc(service, "get_sellable_stock", {"item_code": sku_c, "warehouse": WH_MAIN}, use_get=True)
    sub["staff_resolves_orders_adjusts_stock_and_controlled_hold_release"] = {
        "premature_release1": r_prem.get("error_code"),
        "cancel_o1_ok": st_cx1 == 200 and r_cx1.get("ok"),
        "premature_release2_before_adjust": r_prem2.get("error_code"),
        "controlled_adjust_ok": st_adj == 200 and r_adj.get("ok"),
        "release_ok": st_rel == 200 and r_rel.get("hold_status") == "RELEASED",
        "final_actual": info_final["bin"]["actual_qty"], "final_sre": info_final["active_sre_sum"],
        "final_hold_status": (info_final["hold"] or {}).get("status"),
        "o2_still_confirmed": ord_c2_final["order_lock"]["status"] == "CONFIRMED",
        "ai_hold_active_after_release": sell_after_rel.get("hold_active"),
        "passed": (
            st_prem == 409 and r_prem.get("error_code") == "HOLD_RELEASE_INVARIANT_NOT_RESTORED"
            and st_cx1 == 200 and r_cx1.get("ok")
            and st_prem2 == 409 and r_prem2.get("error_code") == "HOLD_RELEASE_INVARIANT_NOT_RESTORED"
            and st_adj == 200 and r_adj.get("ok")
            and st_rel == 200 and r_rel.get("hold_status") == "RELEASED"
            and info_final["bin"]["actual_qty"] == 1.0 and info_final["active_sre_sum"] == 1.0
            and ord_c2_final["order_lock"]["status"] == "CONFIRMED"
            and sell_after_rel.get("hold_active") is False
        ),
    }

    assertions = [{"name": k, "passed": bool(v["passed"]), **{sk: sv for sk, sv in v.items() if sk != "passed"}} for k, v in sub.items()]
    passed = all(a["passed"] for a in assertions)
    log_ref = save_suite_log("gate0_09", {"subtests": sub})

    return Gate0CaseResult(
        test_id="GATE0-09",
        scenario_id="GATE0-09",
        requirement_refs=["TI-F06", "OPEN-04", "TK-09"],
        environment=ENV_META,
        preconditions="3 SKU độc lập (SRE=0, counted>=SRE, counted<SRE với 2 đơn đang giữ) + 10 SKU đua đồng thời.",
        expected="Sự kiện kiểm kê & Stock Hold tồn tại bền vững sau HTTP 409; chặn đơn mới & AI; không tự hủy đơn cũ; kiểm kê đua chốt đơn 10/10 nhất quán; chỉ gỡ hold khi đã giải quyết đơn & điều chỉnh khớp tồn.",
        actual=f"Đạt {sum(1 for a in assertions if a['passed'])}/{len(assertions)} kiểm thử TI-F06/OPEN-04; đua kiểm kê vs chốt đơn={race_hold_ok}/10; gỡ hold sớm bị chặn cả 2 bước trước khi khôi phục bất biến.",
        iterations={"stocktake_vs_confirm_race": 10},
        assertions=assertions,
        result="PASS" if passed else "FAIL",
        evidence_refs=[log_ref],
        failure_reason=None if passed else f"Thất bại: {[a['name'] for a in assertions if not a['passed']]}",
        remaining_risk="Cảnh báo Dashboard UI & quy trình thông báo cho nhân viên xử lý đơn ảnh hưởng sẽ hoàn thiện ở pha phát triển Dashboard.",
    )


def main() -> None:
    only = sys.argv[1] if len(sys.argv) > 1 else "all"
    asyncio.run(init_pg_harness())
    clients = get_clients()
    cust_a = ensure_gate0_customer(clients["admin"], "GATE0-CUST-A")
    out = []
    if only in ("all", "07"):
        out.append(run_gate0_07(clients, cust_a).to_dict())
    if only in ("all", "08"):
        out.append(run_gate0_08(clients, cust_a).to_dict())
    if only in ("all", "09"):
        out.append(run_gate0_09(clients, cust_a).to_dict())
    save_suite_log(f"gate0_07_08_09_{only}_summary", {"results": out})
    print(json.dumps(out, ensure_ascii=False, indent=2))
    if any(r["result"] != "PASS" for r in out):
        sys.exit(2)


if __name__ == "__main__":
    main()
