"""
Bộ kiểm thử tích hợp thực tế cho WP-PE-07a: Business Services Đơn hàng, Quote Token,
Durable Command, Reconciliation Worker, Cô lập Worker Legacy, Outbox DH-29 & Đối soát Voucher.

Môi trường chạy bắt buộc (cô lập 100% khỏi production):
- PostgreSQL kiểm thử: CSDL tạm `kt_wppe07a_*` tạo trên `127.0.0.1:5433` (`0` chạm `marketing_agent`).
- ERPNext sandbox: `http://127.0.0.1:8081` (`site=poc.kiemthu.local`, Docker `erpnext-kiemthu`),
  bảo vệ bởi chốt 5 lớp `assert_poc_isolation` (`0` chạm `8080`, `0` dùng Administrator cho RPC).

Phân nhóm kiểm thử bắt buộc (40 ca kiểm thử độc lập):
- Nhóm A (`test_a01..a10`): Quote Snapshot (`TI-F04`, `DA-03`) & Bằng chứng xác nhận (`PG0-04`).
- Nhóm B (`test_b01..b10`): Giao dịch xác nhận / sửa 3 nhánh / hủy / bàn giao xuất kho / thanh toán `DH-12`.
- Nhóm C (`test_c01..c12`): Durable Command (`TI-F01`), Reconciliation Worker (`DA-04`), Proxy cắt TCP sau commit,
  2 tiến trình OS đua claim, fencing stale worker, trần `manual_required`, chống lùi revision & `0` `idle in transaction`.
- Nhóm D (`test_d01..d08`): RBAC, phạm vi kênh, chặn nâng quyền AI (`WP-CM-02`), chống báo hoàn tất giả,
  Outbox `DH-29` nguyên tử không trùng, `0` ghi kho PostgreSQL & đối soát sổ cái voucher (`PG0-07`).
"""
from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
import json
import os
from pathlib import Path
import subprocess
import sys
import time
from typing import Any
from urllib.parse import urlsplit
from uuid import UUID, uuid4

import asyncpg
import pytest

# Tệp nằm ở tests/integration/commerce/ nên gốc repo cách ba tầng.
ROOT = Path(__file__).resolve().parents[3]
POC_DIR = ROOT / "docs" / "requirements-audit" / "erpnext-poc"
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(POC_DIR) not in sys.path:
    sys.path.insert(0, str(POC_DIR))
if str(POC_DIR / "tests_poc") not in sys.path:
    sys.path.insert(0, str(POC_DIR / "tests_poc"))

os.environ.setdefault("GCP_PROJECT_ID", "test")

from tests.conftest import (  # noqa: E402
    bo_qua_neu_khong_co_erpnext_kiemthu,
    dem_bo_qua_integration,
    dia_chi_csdl_kiem_thu,
    nguoi_thu,
    toan_quyen,
)
from poc_client import COMPANY, PL_RETAIL, ErpPocClient, container_python  # noqa: E402
from poc_safety import (  # noqa: E402
    EXPECTED_SITE,
    EXPECTED_URL,
    PocIsolationBlocked,
    assert_poc_isolation,
)

from agent import db  # noqa: E402
# Gói `agent.commerce` không còn là barrel (cấu trúc v21): mỗi tên nhập từ
# đúng module định nghĩa nó.
from agent.ai_agent import uy_quyen  # noqa: E402
from agent.commerce import kiem_soat_giao_dich  # noqa: E402
from agent.commerce.nen_giao_dich import (  # noqa: E402
    LoiNghiepVuThuongMai,
    _giao_dich_pg_ngan,
    so_giao_dich_pg_dang_mo_trong_task,
)
from agent.commerce.reconcile_worker import (  # noqa: E402
    chay_mot_luot_doi_soat,
    claim_lenh_can_doi_soat,
    thuc_thi_doi_soat_lenh_da_claim,
)
from agent.commerce.service import (  # noqa: E402
    _phan_loai_pham_vi_policy,
    ap_dung_ket_qua_lenh_da_xac_thuc,
    ban_giao_xuat_kho,
    doi_soat_so_cai_voucher,
    duyet_va_xac_nhan_don,
    gan_bang_chung_xac_nhan_khach,
    huy_don_truoc_ban_giao,
    sua_don_truoc_ban_giao,
    tao_anh_chup_de_xuat_sua_don,
    tao_bao_gia_song,
    tao_order_request_cho_duyet,
    truy_vet_lich_su_phien_ban_don,
)
from agent.commerce.thanh_toan import ghi_nhan_thanh_toan_thu_cong  # noqa: E402
from agent.erp import day_don  # noqa: E402
from agent.erp.erpnext import NguonErpNext  # noqa: E402
from agent.erp.vong_dong_bo import PostgresKhoDon  # noqa: E402
from agent.migrations.runner import apply_all  # noqa: E402

# `huy_don_truoc_ban_giao` huỷ vận đơn ở hãng qua điểm đăng ký
# `agent.commerce.cong_van_chuyen`; phía vận chuyển TỰ đăng ký lúc được nạp.
# Ứng dụng thật nạp nó qua các router, còn tệp này gọi thẳng tầng dịch vụ nên
# phải tự nạp — thiếu thì đơn có vận đơn nổ `RuntimeError
# THIEU_DANG_KY_CONG_VAN_CHUYEN` thay vì lỗi nghiệp vụ 409 mà test b08 trông vào.
from agent.shipping import service as _dang_ky_cong_van_chuyen  # noqa: E402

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
WH_MAIN = "WH_MAIN - POC"
LUOC_DO = ROOT / "agent" / "schema.sql"
RUN_TAG = f"WPPE07A-{int(time.time()) % 100000}-{uuid4().hex[:4].upper()}"


def _chay(coro: Any) -> Any:
    return asyncio.run(coro)


def _kiem_co_lap_erpnext() -> None:
    # Máy không có container ERPNext kiểm thử (CI, máy chỉ làm CSKH) thì BỎ QUA
    # kèm khối cảnh báo đỏ cuối lượt — cùng cách với test_api_san_pham_gia_km.
    # Container CÓ mà chốt cô lập không đạt vẫn `fail`: đó là sự cố an toàn.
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


def _doc_token_api() -> tuple[str, str]:
    # Tệp token chỉ có trên máy có ERPNext kiểm thử.
    bo_qua_neu_khong_co_erpnext_kiemthu()
    if not CSKH_TOKEN_FILE.is_file():
        pytest.fail(f"Không tìm thấy tệp token kiểm thử ngoài repo: {CSKH_TOKEN_FILE}")
    du_lieu = json.loads(CSKH_TOKEN_FILE.read_text(encoding="utf-8"))
    cap = du_lieu[API_EMAIL]
    return str(cap["api_key"]), str(cap["api_secret"])


def _dung_adapter(goc: str = EXPECTED_URL, **ghi_de: Any) -> NguonErpNext:
    _kiem_co_lap_erpnext()
    api_key, api_secret = _doc_token_api()
    return NguonErpNext(
        goc=goc,
        api_key=api_key,
        api_secret=api_secret,
        ma_kho=WH_MAIN,
        pricelist=PL_RETAIL,
        company=COMPANY,
        **ghi_de,
    )


def _call_poc(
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


def _tao_sku_kiemthu(
    api: ErpPocClient,
    sku: str,
    *,
    price_vnd: int = 120_000,
    initial_qty: int = 12,
) -> str:
    st_it, _, _ = api.create_doc(
        "Item",
        {
            "item_code": sku,
            "item_name": f"SP B1Lean {sku}",
            "item_group": "All Item Groups",
            "stock_uom": "Nos",
            "is_stock_item": 1,
            "is_sales_item": 1,
            "disabled": 0,
        },
    )
    assert st_it in (200, 201), f"Tạo SKU {sku} lỗi: {st_it}"
    st_pr, pr_res = _call_poc(
        api,
        "cskh_commerce.api.set_item_price_atomic",
        {"item_code": sku, "price_list": PL_RETAIL, "price_list_rate": price_vnd, "currency": "VND"},
    )
    assert st_pr == 200 and pr_res["ok"] is True
    if initial_qty > 0:
        st_se, se_res = _call_poc(
            api,
            "cskh_commerce.inventory_rpc.post_stock_entry_atomic",
            {
                "idempotency_key": f"seed-{sku}",
                "stock_entry_type": "Material Receipt",
                "company": COMPANY,
                "items": [{"item_code": sku, "t_warehouse": WH_MAIN, "qty": initial_qty, "basic_rate": 45_000}],
            },
        )
        assert st_se == 200 and se_res["ok"] is True
    return sku


def _tao_voucher_kiemthu(
    api: ErpPocClient,
    policy_code: str,
    voucher_code: str,
    *,
    discount_value: int = 20_000,
    min_order_amount_vnd: int = 0,
    max_total_uses: int = 0,
    max_per_customer: int = 0,
) -> tuple[str, str]:
    st, res = _call_poc(
        api,
        "cskh_commerce.promo_rpc.create_promotion_policy",
        {
            "idempotency_key": f"pol-{policy_code}",
            "policy_code": policy_code,
            "title": f"Voucher {policy_code}",
            "policy_type": "voucher",
            "voucher_code": voucher_code,
            "discount_scope": "order",
            "discount_type": "fixed",
            "discount_value": discount_value,
            "min_order_amount_vnd": min_order_amount_vnd,
            "max_total_uses": max_total_uses,
            "max_per_customer": max_per_customer,
        },
    )
    assert st == 200 and res["ok"] is True, f"Tạo voucher {policy_code} lỗi: {res}"
    return policy_code, voucher_code


def _soi_erp_don(cskh_order_id: str) -> dict[str, Any]:
    """Đọc trực tiếp chứng từ thật trên MariaDB của `poc.kiemthu.local` (chỉ đọc)."""
    _kiem_co_lap_erpnext()
    return container_python(
        r"""
import json, os, sys, frappe
oid = json.loads(sys.stdin.read())["cskh_order_id"]
os.chdir("/home/frappe/frappe-bench/sites")
frappe.init(site="poc.kiemthu.local"); frappe.connect()
try:
    lock = frappe.db.sql("SELECT * FROM `tabCSKH Order Lock` WHERE cskh_order_id = %s", (oid,), as_dict=True)
    sos = frappe.db.sql(
        "SELECT name, docstatus, grand_total, custom_promo_policy_code, custom_promo_discount_vnd, "
        "custom_receiver_name, custom_receiver_phone, custom_shipping_address "
        "FROM `tabSales Order` WHERE custom_cskh_order_id = %s ORDER BY creation ASC",
        (oid,), as_dict=True,
    )
    so_names = [r["name"] for r in sos]
    sres = []
    if so_names:
        placeholders = ",".join(["%s"] * len(so_names))
        sres = frappe.db.sql(
            f"SELECT name, voucher_no, item_code, reserved_qty, delivered_qty, status, docstatus "
            f"FROM `tabStock Reservation Entry` WHERE voucher_no IN ({placeholders}) ORDER BY creation ASC",
            tuple(so_names), as_dict=True,
        )
    dns = frappe.db.sql(
        "SELECT name, docstatus, is_return, grand_total FROM `tabDelivery Note` "
        "WHERE custom_cskh_order_id = %s AND docstatus = 1",
        (oid,), as_dict=True,
    )
    usages = frappe.db.sql(
        "SELECT name, policy_code, sales_order, status, discount_vnd "
        "FROM `tabCSKH Coupon Usage` WHERE cskh_order_id = %s ORDER BY creation ASC",
        (oid,), as_dict=True,
    )
    print(json.dumps({
        "lock": lock[0] if lock else None,
        "sales_orders": sos,
        "active_sales_orders": [s for s in sos if int(s["docstatus"]) == 1],
        "active_sres": [s for s in sres if int(s["docstatus"]) == 1 and s["status"] not in ("Cancelled", "Delivered")],
        "all_sres": sres,
        "delivery_notes": dns,
        "active_usages": [u for u in usages if str(u.get("status") or "").lower() not in ("released", "cancelled")],
        "all_usages": usages,
    }, default=str))
finally:
    frappe.destroy()
""",
        stdin_obj={"cskh_order_id": cskh_order_id},
    )


class _FaultInjectionHttpProxy:
    """Proxy TCP/HTTP thật trên `127.0.0.1:<ephemeral>` chuyển tiếp tới `erpnext-kiemthu:8081`.

    Cho phép kiểm thử trung thực các kịch bản mạng thực tế mà mock không mô phỏng hết:
    - Chuyển tiếp tới ERPNext thật, chờ ERPNext commit `200 OK`, rồi ngắt socket trước khi trả byte nào về client.
    - Ngắt socket ngay trước khi đẩy lên ERPNext (`NOT_FOUND` thật trên `tabCSKH Idempotency Key`).
    - Trả `503` lỗi cổng trung gian.
    - Tạm dừng giữa chuyến HTTP để kiểm tra trực tiếp `pg_stat_activity` (`0` `idle in transaction`).
    """

    def __init__(
        self,
        upstream_url: str = EXPECTED_URL,
        *,
        drop_after_upstream_paths: tuple[str, ...] = (),
        drop_before_upstream_paths: tuple[str, ...] = (),
        return_503_paths: tuple[str, ...] = (),
        delay_seconds: float = 0.0,
        delay_paths: tuple[str, ...] = (),
        on_inflight: Any = None,
    ) -> None:
        parsed = urlsplit(upstream_url)
        self.upstream_host = parsed.hostname or "127.0.0.1"
        self.upstream_port = parsed.port or 8081
        self.drop_after_upstream_paths = drop_after_upstream_paths
        self.drop_before_upstream_paths = drop_before_upstream_paths
        self.return_503_paths = return_503_paths
        self.delay_seconds = delay_seconds
        self.delay_paths = delay_paths
        self.on_inflight = on_inflight
        self.captured_upstream_bodies: list[bytes] = []
        self.seen_paths: list[str] = []
        self._server: asyncio.AbstractServer | None = None
        self.port: int = 0

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    async def __aenter__(self) -> _FaultInjectionHttpProxy:
        self._server = await asyncio.start_server(self._handle_client, "127.0.0.1", 0)
        self.port = int(self._server.sockets[0].getsockname()[1])
        return self

    async def __aexit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        if self._server is not None:
            self._server.close()
            await self._server.wait_closed()

    async def _doc_http_message(self, reader: asyncio.StreamReader) -> tuple[bytes, bytes, str]:
        head = await reader.readuntil(b"\r\n\r\n")
        dong_dau = head.split(b"\r\n", 1)[0].decode("latin-1", errors="replace")
        phan = dong_dau.split(" ")
        path = phan[1] if len(phan) >= 2 else ""
        content_len = 0
        for line in head.split(b"\r\n")[1:]:
            if line.lower().startswith(b"content-length:"):
                content_len = int(line.split(b":", 1)[1].strip())
                break
        body = await reader.readexactly(content_len) if content_len > 0 else b""
        return head, body, path

    async def _handle_client(self, client_r: asyncio.StreamReader, client_w: asyncio.StreamWriter) -> None:
        try:
            head, body, path = await self._doc_http_message(client_r)
            self.seen_paths.append(path)

            if self.delay_seconds > 0 and (not self.delay_paths or any(p in path for p in self.delay_paths)):
                if self.on_inflight is not None:
                    await self.on_inflight(path)
                await asyncio.sleep(self.delay_seconds)

            if any(p in path for p in self.drop_before_upstream_paths):
                client_w.close()
                await client_w.wait_closed()
                return

            if any(p in path for p in self.return_503_paths):
                resp_503 = (
                    b"HTTP/1.1 503 Service Unavailable\r\n"
                    b"Content-Type: text/plain; charset=utf-8\r\n"
                    b"Content-Length: 23\r\n"
                    b"Connection: close\r\n\r\n"
                    b"Upstream gateway 503 err"
                )
                client_w.write(resp_503)
                await client_w.drain()
                client_w.close()
                await client_w.wait_closed()
                return

            # Chuyển đổi Connection: close để đọc trọn phản hồi từ upstream một cách tất định
            dong_headers = head[:-4].split(b"\r\n")
            dong_moi = [dong_headers[0]]
            for h in dong_headers[1:]:
                low = h.lower()
                if low.startswith(b"connection:"):
                    continue
                if low.startswith(b"host:"):
                    dong_moi.append(f"Host: {self.upstream_host}:{self.upstream_port}".encode("latin-1"))
                else:
                    dong_moi.append(h)
            dong_moi.append(b"Connection: close")
            raw_forward = b"\r\n".join(dong_moi) + b"\r\n\r\n" + body

            up_r, up_w = await asyncio.open_connection(self.upstream_host, self.upstream_port)
            try:
                up_w.write(raw_forward)
                await up_w.drain()
                up_bytes = await up_r.read()
            finally:
                up_w.close()
                await up_w.wait_closed()

            self.captured_upstream_bodies.append(up_bytes)
            if any(p in path for p in self.drop_after_upstream_paths):
                # ERPNext ĐÃ xử lý & commit xong — cắt ngang TCP về phía client!
                client_w.close()
                await client_w.wait_closed()
                return

            client_w.write(up_bytes)
            await client_w.drain()
        except Exception:  # noqa: BLE001
            pass
        finally:
            if not client_w.is_closing():
                client_w.close()


async def _codec_pg(conn: asyncpg.Connection) -> None:
    await conn.set_type_codec(
        "jsonb", encoder=json.dumps, decoder=json.loads, schema="pg_catalog"
    )


def _bo_qua_ca_module_neu_thieu_erpnext(request: pytest.FixtureRequest) -> None:
    """Thiếu container ERPNext kiểm thử thì bỏ qua, và ĐẾM ĐỦ từng test bị bỏ.

    `moi_truong_module` có phạm vi module: pytest chạy thân fixture MỘT lần rồi
    phát lại đúng ngoại lệ `skip` ấy cho mọi test còn lại của module. Gọi
    `bo_qua_neu_khong_co_erpnext_kiemthu()` một lần thì khối cảnh báo đỏ cuối
    lượt báo "1 test bị bỏ qua" trong khi thật ra là cả module — đúng kiểu báo
    nhẹ hơn sự thật mà khối cảnh báo ấy sinh ra để chống. Nên ở đây góp số cho
    từng test của module đang xin fixture này (kể cả module khác nhập lại
    fixture). Máy CÓ container thì hàm kia trả về ngay, vòng lặp không làm gì.
    """
    so_test = sum(
        1
        for muc in request.session.items
        if getattr(muc, "module", None) is request.module
        and "moi_truong_module" in getattr(muc, "fixturenames", ())
    )
    for _ in range(max(so_test - 1, 0)):
        try:
            bo_qua_neu_khong_co_erpnext_kiemthu()
        except pytest.skip.Exception:
            continue
        return
    bo_qua_neu_khong_co_erpnext_kiemthu()


@pytest.fixture(scope="module")
def moi_truong_module(request: pytest.FixtureRequest):
    """Khởi tạo 1 CSDL tạm `kt_wppe07a_*` chạy đủ migration `0001..0083` + bộ SKU dùng chung trên sandbox."""
    _bo_qua_ca_module_neu_thieu_erpnext(request)
    _kiem_co_lap_erpnext()
    base_pg = dia_chi_csdl_kiem_thu()
    if not base_pg:
        # Thiếu Postgres thì bỏ qua và GÓP SỐ vào khối cảnh báo đỏ cuối lượt như
        # mọi test integration khác của main, thay vì đỏ vì hạ tầng.
        dem_bo_qua_integration()
        pytest.skip("chưa có PostgreSQL kiểm thử (TEST_DATABASE_URL / cổng 5433)")
    assert "marketing_agent" not in base_pg, "Tuyệt đối cấm trỏ vào CSDL production marketing_agent!"

    goc_pg = base_pg.rpartition("/")[0]
    ten_db = f"kt_wppe07a_{uuid4().hex[:10]}"
    db_url = f"{goc_pg}/{ten_db}"

    async def _tao_db() -> None:
        conn_adm = await asyncpg.connect(f"{goc_pg}/postgres")
        try:
            await conn_adm.execute(f'CREATE DATABASE "{ten_db}"')
        finally:
            await conn_adm.close()
        conn_kt = await asyncpg.connect(db_url)
        await _codec_pg(conn_kt)
        try:
            await conn_kt.execute(LUOC_DO.read_text(encoding="utf-8"))
            await apply_all(conn_kt)
        finally:
            await conn_kt.close()

    async def _xoa_db() -> None:
        conn_adm = await asyncpg.connect(f"{goc_pg}/postgres")
        try:
            await conn_adm.execute(
                "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                "WHERE datname = $1 AND pid <> pg_backend_pid()",
                ten_db,
            )
            await conn_adm.execute(f'DROP DATABASE IF EXISTS "{ten_db}"')
        finally:
            await conn_adm.close()

    _chay(_tao_db())

    api_key, api_secret = _doc_token_api()
    api = ErpPocClient(api_key, api_secret)
    mod_tag = f"WPPE07A-{int(time.time()) % 100000}-{uuid4().hex[:4].upper()}"
    sku_a = _tao_sku_kiemthu(api, f"{mod_tag}-SKUA", price_vnd=150_000, initial_qty=80)
    sku_b = _tao_sku_kiemthu(api, f"{mod_tag}-SKUB", price_vnd=90_000, initial_qty=60)
    pol_std, vc_std = _tao_voucher_kiemthu(
        api,
        f"{mod_tag}-POLSTD",
        f"{mod_tag}-VCSTD",
        discount_value=25_000,
        min_order_amount_vnd=100_000,
        max_total_uses=50,
        max_per_customer=20,
    )

    try:
        yield {
            "db_url": db_url,
            "api": api,
            "sku_a": sku_a,
            "sku_b": sku_b,
            "pol_std": pol_std,
            "vc_std": vc_std,
        }
    finally:
        _chay(_xoa_db())


# Độ sâu lồng nhau của `_phien_kiem_thu` — xem docstring của nó.
_DO_SAU_PHIEN = 0


@asynccontextmanager
async def _phien_kiem_thu(
    env: dict[str, Any],
    *,
    adapter_goc: str = EXPECTED_URL,
    adapter_kwargs: dict[str, Any] | None = None,
):
    """Mở pool PG trỏ vào `kt_wppe07a_*` + Adapter ERPNext v2 sạch cho từng test.

    Đồng thời là CHỖ DUY NHẤT giữ cho chế độ ERPNext của các test này không rò
    sang test khác (bộ test của main chạy mặc định `ERP_LOAI=tep`):

    - `settings.erp_loai`, `nha_may.tao_nguon`... do từng test đặt qua
      `monkeypatch`, pytest tự trả lại. Nhưng CỔNG ERP (`nha_may._cong`) sống
      suốt đời tiến trình và không thuộc `monkeypatch`: test đặt `tao_nguon`
      trả adapter ERPNext rồi mã gọi `nha_may.cong()` là cổng ấy nằm lại — test
      sau (đang ở chế độ `tep`) hỏi giá/tồn qua một adapter ERPNext đã đóng.
      Chiều ngược lại cũng hỏng: cổng `tep` do test trước dựng nằm sẵn thì
      `tao_nguon` của test này KHÔNG được gọi, và chốt 409 "đang nối ERPNext"
      im lặng không bật. Nên bỏ cổng cả lúc vào lẫn lúc ra.
    - `runtime.STATE` (bật/tắt AI, chế độ) cũng là biến toàn cục trong bộ nhớ;
      vài test đổi nó qua `runtime.luu` trên CSDL tạm — trả lại lúc ra.

    Phiên lồng nhau (proxy tiêm lỗi + adapter sạch) chỉ dọn ở tầng ngoài cùng,
    để tầng trong đóng lại không xoá cổng tầng ngoài đang dùng.
    """
    global _DO_SAU_PHIEN
    from agent import runtime
    from agent.config import settings
    from agent.erp import nha_may

    cu_url = settings.database_url
    cu_pool = db._pool
    ngoai_cung = _DO_SAU_PHIEN == 0
    cu_runtime = dict(runtime.STATE) if ngoai_cung else None
    if ngoai_cung:
        nha_may.dat_lai()
    _DO_SAU_PHIEN += 1
    settings.database_url = env["db_url"]
    uy_quyen.xoa_dem()

    pool = await asyncpg.create_pool(env["db_url"], min_size=1, max_size=8, init=_codec_pg)
    db._pool = pool
    try:
        async with _dung_adapter(goc=adapter_goc, **(adapter_kwargs or {})) as adapter:
            yield pool, adapter
    finally:
        _DO_SAU_PHIEN -= 1
        db._pool = cu_pool
        settings.database_url = cu_url
        uy_quyen.xoa_dem()
        if ngoai_cung:
            nha_may.dat_lai()
            runtime.STATE.clear()
            runtime.STATE.update(cu_runtime or {})
        await pool.close()


async def _dung_boi_canh_hoi_thoai(
    conn: asyncpg.Connection,
    *,
    tag: str | None = None,
    sdt: str = "0901234567",
) -> dict[str, Any]:
    """Tạo bộ nhân viên (kênh A, kênh B, thiếu quyền, quản trị), khách hàng A & B, hội thoại & tin nhắn mẫu."""
    nhan = tag or uuid4().hex[:8]
    acc_a = await conn.fetchval(
        "INSERT INTO channel_accounts (channel, display_name, status, external_account_id) "
        "VALUES ('zalo_oa', $1, 'active', $2) RETURNING id",
        f"Zalo OA A {nhan}",
        f"zoa-a-{nhan}",
    )
    acc_b = await conn.fetchval(
        "INSERT INTO channel_accounts (channel, display_name, status, external_account_id) "
        "VALUES ('facebook', $1, 'active', $2) RETURNING id",
        f"FB B {nhan}",
        f"fb-b-{nhan}",
    )

    nv_a_id = await conn.fetchval(
        "INSERT INTO nguoi_dung (ten_dang_nhap, mat_khau_bam, ho_ten) VALUES ($1, 'x', 'NV Kênh A') RETURNING id",
        f"nva_{nhan}",
    )
    nv_b_id = await conn.fetchval(
        "INSERT INTO nguoi_dung (ten_dang_nhap, mat_khau_bam, ho_ten) VALUES ($1, 'x', 'NV Kênh B') RETURNING id",
        f"nvb_{nhan}",
    )
    qt_id = await conn.fetchval(
        "INSERT INTO nguoi_dung (ten_dang_nhap, mat_khau_bam, ho_ten, vai_tro) "
        "VALUES ($1, 'x', 'Quản trị', 'quan_tri') RETURNING id",
        f"qt_{nhan}",
    )
    await conn.execute("INSERT INTO account_memberships (account_id, user_id) VALUES ($1, $2)", acc_a, nv_a_id)
    await conn.execute("INSERT INTO account_memberships (account_id, user_id) VALUES ($1, $2)", acc_b, nv_b_id)

    contact_a = await conn.fetchval(
        "INSERT INTO contacts (display_name, phone, email, profile) "
        "VALUES ($1, $2, $3, '{}'::jsonb) RETURNING id",
        f"Chị Mai {nhan}",
        sdt,
        f"mai.{nhan}@example.com",
    )
    cp_a = await conn.fetchval(
        "INSERT INTO contact_points (contact_id, channel_account_id, external_user_id, handle) "
        "VALUES ($1, $2, $3, $4) RETURNING id",
        contact_a,
        acc_a,
        f"zuid-mai-{nhan}",
        f"Mai {nhan}",
    )
    conv_a = await conn.fetchval(
        "INSERT INTO conversations (account_id, channel, external_id, customer_ref, customer_name, "
        "contact_id, contact_point_id, msg_count) "
        "VALUES ($1, 'zalo_oa', $2, $2, $3, $4, $5, 1) RETURNING id",
        acc_a,
        f"zuid-mai-{nhan}",
        f"Chị Mai {nhan}",
        contact_a,
        cp_a,
    )

    contact_b = await conn.fetchval(
        "INSERT INTO contacts (display_name, phone, email, profile) "
        "VALUES ($1, '0908889999', $2, '{}'::jsonb) RETURNING id",
        f"Anh Nam {nhan}",
        f"nam.{nhan}@example.com",
    )
    cp_b = await conn.fetchval(
        "INSERT INTO contact_points (contact_id, channel_account_id, external_user_id, handle) "
        "VALUES ($1, $2, $3, $4) RETURNING id",
        contact_b,
        acc_b,
        f"fbid-nam-{nhan}",
        f"Nam {nhan}",
    )
    conv_b = await conn.fetchval(
        "INSERT INTO conversations (account_id, channel, external_id, customer_ref, customer_name, "
        "contact_id, contact_point_id, msg_count) "
        "VALUES ($1, 'facebook', $2, $2, $3, $4, $5, 1) RETURNING id",
        acc_b,
        f"fbid-nam-{nhan}",
        f"Anh Nam {nhan}",
        contact_b,
        cp_b,
    )

    nv_a = nguoi_thu(
        "don.doc",
        "don.tao",
        "don.sua",
        "don.duyet",
        "van_chuyen.ban_giao",
        "khuyen_mai.doc",
        id=str(nv_a_id),
        ten=f"nva_{nhan}",
    )
    nv_chi_doc = nguoi_thu("don.doc", id=str(nv_a_id), ten=f"nva_{nhan}")
    nv_b = nguoi_thu(
        "don.doc",
        "don.tao",
        "don.sua",
        "don.duyet",
        "van_chuyen.ban_giao",
        id=str(nv_b_id),
        ten=f"nvb_{nhan}",
    )
    qt = toan_quyen(id=str(qt_id), ten=f"qt_{nhan}")

    return {
        "acc_a": acc_a,
        "acc_b": acc_b,
        "contact_a": contact_a,
        "contact_b": contact_b,
        "conv_a": conv_a,
        "conv_b": conv_b,
        "nv_a": nv_a,
        "nv_chi_doc": nv_chi_doc,
        "nv_b": nv_b,
        "qt": qt,
        "dia_chi_chuan": "123 Nguyễn Trãi, Phường Bến Thành, Quận 1, TP. Hồ Chí Minh",
    }


async def _them_tin_khach(
    conn: asyncpg.Connection,
    conversation_id: UUID,
    noi_dung: str = "Dạ chốt đơn giúp chị theo báo giá này nhé!",
    *,
    offset_seconds: float | None = None,
) -> UUID:
    if offset_seconds is None:
        return await conn.fetchval(
            "INSERT INTO messages (conversation_id, role, direction, content) "
            "VALUES ($1, 'customer', 'inbound', $2) RETURNING id",
            conversation_id,
            noi_dung,
        )
    return await conn.fetchval(
        "INSERT INTO messages (conversation_id, role, direction, content, created_at) "
        "VALUES ($1, 'customer', 'inbound', $2, now() + make_interval(secs => $3::double precision)) RETURNING id",
        conversation_id,
        noi_dung,
        float(offset_seconds),
    )


async def _tao_va_xac_nhan_quote(
    conn: asyncpg.Connection,
    adapter: NguonErpNext,
    *,
    conv_id: UUID,
    nv: dict[str, Any],
    items: list[dict[str, Any]],
    voucher_code: str | None = None,
    target_order_id: UUID | str | None = None,
    shipping_fee_vnd: int = 25_000,
) -> dict[str, Any]:
    bg = await tao_bao_gia_song(
        items=items,
        conversation_id=conv_id,
        target_order_id=target_order_id,
        voucher_code=voucher_code,
        shipping_fee_vnd=shipping_fee_vnd,
        caller_type="staff",
        nguoi_thuc_hien=nv,
        adapter=adapter,
    )
    msg_id = await _them_tin_khach(conn, conv_id, f"Chốt báo giá {bg['quote_token']}")
    await gan_bang_chung_xac_nhan_khach(
        quote_token=bg["quote_token"],
        confirmation_message_id=msg_id,
        conversation_id=conv_id,
        caller_type="staff",
        nguoi_thuc_hien=nv,
    )
    return bg


# ==============================================================================
# NHÓM A — Quote Snapshot & Bằng chứng xác nhận (`TI-F04`, `DA-03`, `PG0-04`)
# ==============================================================================


def test_a01_tao_bao_gia_song_khong_giu_hang_khong_tru_kho_khong_tieu_thu_voucher(moi_truong_module):
    """Nhóm A #1: `tao_bao_gia_song` tạo 0 `SRE`, 0 biến động kho PostgreSQL, 0 lượt dùng voucher."""

    async def _chay_test() -> None:
        async with _phien_kiem_thu(moi_truong_module) as (pool, adapter):
            async with pool.acquire() as conn:
                ctx = await _dung_boi_canh_hoi_thoai(conn)
                ton_truoc = await adapter.get_sellable_stock(moi_truong_module["sku_a"])
                pol_truoc = (await adapter.get_promotion_policy(moi_truong_module["pol_std"]))["policy"]
                pg_ton_truoc = await conn.fetchval("SELECT count(*) FROM ton_kho")
                pg_bd_truoc = await conn.fetchval("SELECT count(*) FROM kho_bien_dong")

                bg = await tao_bao_gia_song(
                    items=[{"item_code": moi_truong_module["sku_a"], "qty": 2}],
                    conversation_id=ctx["conv_a"],
                    voucher_code=moi_truong_module["vc_std"],
                    shipping_fee_vnd=30_000,
                    caller_type="staff",
                    nguoi_thuc_hien=ctx["nv_a"],
                    adapter=adapter,
                )
                assert bg["ok"] is True
                assert bg["stock_reserved"] is False
                assert bg["voucher_consumed"] is False
                assert bg["ttl_seconds"] == 1800

                ton_sau = await adapter.get_sellable_stock(moi_truong_module["sku_a"])
                pol_sau = (await adapter.get_promotion_policy(moi_truong_module["pol_std"]))["policy"]
                assert ton_sau["reserved_stock"] == ton_truoc["reserved_stock"]
                assert ton_sau["available_for_sale"] == ton_truoc["available_for_sale"]
                assert int(pol_sau["used_count"]) == int(pol_truoc["used_count"])
                assert await conn.fetchval("SELECT count(*) FROM ton_kho") == pg_ton_truoc
                assert await conn.fetchval("SELECT count(*) FROM kho_bien_dong") == pg_bd_truoc

    _chay(_chay_test())


def test_a02_tao_order_request_cho_duyet_khong_tao_so_sre_hay_tieu_thu_voucher(moi_truong_module):
    """Nhóm A #2: `tao_order_request_cho_duyet` tạo 0 `Sales Order`, 0 `SRE`, 0 lượt voucher."""

    async def _chay_test() -> None:
        async with _phien_kiem_thu(moi_truong_module) as (pool, adapter):
            async with pool.acquire() as conn:
                ctx = await _dung_boi_canh_hoi_thoai(conn)
                ton_truoc = await adapter.get_sellable_stock(moi_truong_module["sku_a"])
                pol_truoc = (await adapter.get_promotion_policy(moi_truong_module["pol_std"]))["policy"]

                bg = await _tao_va_xac_nhan_quote(
                    conn,
                    adapter,
                    conv_id=ctx["conv_a"],
                    nv=ctx["nv_a"],
                    items=[{"item_code": moi_truong_module["sku_a"], "qty": 1}],
                    voucher_code=moi_truong_module["vc_std"],
                )
                req = await tao_order_request_cho_duyet(
                    quote_token=bg["quote_token"],
                    khach_ten="Chị Mai",
                    khach_sdt="0901234567",
                    khach_dia_chi=ctx["dia_chi_chuan"],
                    conversation_id=ctx["conv_a"],
                    caller_type="staff",
                    nguoi_thuc_hien=ctx["nv_a"],
                )
                assert req["ok"] is True
                assert req["erp_ma_don"] is None
                assert req["axes"]["phe_duyet"] == "cho_duyet"
                assert req["axes"]["thuong_mai"] == "yeu_cau_dat_hang"
                assert req["axes"]["giu_hang"] == "chua_giu"

                erp_db = _soi_erp_don(req["ma_don"])
                assert erp_db["sales_orders"] == []
                assert erp_db["all_sres"] == []
                assert erp_db["all_usages"] == []

                ton_sau = await adapter.get_sellable_stock(moi_truong_module["sku_a"])
                pol_sau = (await adapter.get_promotion_policy(moi_truong_module["pol_std"]))["policy"]
                assert ton_sau["reserved_stock"] == ton_truoc["reserved_stock"]
                assert int(pol_sau["used_count"]) == int(pol_truoc["used_count"])

    _chay(_chay_test())


def test_a03_quote_token_het_han_bi_tu_choi_409(moi_truong_module):
    """Nhóm A #3: `quote_token` hết hạn bị từ chối rõ ràng (`409 QUOTE_EXPIRED`)."""

    async def _chay_test() -> None:
        async with _phien_kiem_thu(moi_truong_module) as (pool, adapter):
            async with pool.acquire() as conn:
                ctx = await _dung_boi_canh_hoi_thoai(conn)
                bg = await _tao_va_xac_nhan_quote(
                    conn,
                    adapter,
                    conv_id=ctx["conv_a"],
                    nv=ctx["nv_a"],
                    items=[{"item_code": moi_truong_module["sku_a"], "qty": 1}],
                )
                await conn.execute(
                    "UPDATE quote_snapshots SET created_at = now() - interval '2 hours', "
                    "expires_at = now() - interval '1 minute' WHERE quote_token = $1",
                    bg["quote_token"],
                )
                with pytest.raises(LoiNghiepVuThuongMai) as exc:
                    await duyet_va_xac_nhan_don(
                        quote_token=bg["quote_token"],
                        khach_ten="Chị Mai",
                        khach_sdt="0901234567",
                        khach_dia_chi=ctx["dia_chi_chuan"],
                        caller_type="staff",
                        nguoi_thuc_hien=ctx["nv_a"],
                        adapter=adapter,
                    )
                assert exc.value.ma_http == 409
                assert exc.value.ma_loi == "QUOTE_EXPIRED"

    _chay(_chay_test())


def test_a04_dua_claim_dong_thoi_cung_quote_token_chi_mot_thang_mot_409(moi_truong_module):
    """Nhóm A #4: 2 luồng đua xác nhận cùng `quote_token` -> đúng 1 `Sales Order`, luồng kia `409`."""

    async def _chay_test() -> None:
        async with _phien_kiem_thu(moi_truong_module) as (pool, adapter):
            async with pool.acquire() as conn:
                ctx = await _dung_boi_canh_hoi_thoai(conn)
                bg = await _tao_va_xac_nhan_quote(
                    conn,
                    adapter,
                    conv_id=ctx["conv_a"],
                    nv=ctx["nv_a"],
                    items=[{"item_code": moi_truong_module["sku_a"], "qty": 1}],
                )

            ket_qua = await asyncio.gather(
                duyet_va_xac_nhan_don(
                    quote_token=bg["quote_token"],
                    idempotency_key=f"{RUN_TAG}-race-qt-1",
                    khach_ten="Chị Mai",
                    khach_sdt="0901234567",
                    khach_dia_chi=ctx["dia_chi_chuan"],
                    caller_type="staff",
                    nguoi_thuc_hien=ctx["nv_a"],
                    adapter=adapter,
                ),
                duyet_va_xac_nhan_don(
                    quote_token=bg["quote_token"],
                    idempotency_key=f"{RUN_TAG}-race-qt-2",
                    khach_ten="Chị Mai",
                    khach_sdt="0901234567",
                    khach_dia_chi=ctx["dia_chi_chuan"],
                    caller_type="staff",
                    nguoi_thuc_hien=ctx["nv_a"],
                    adapter=adapter,
                ),
                return_exceptions=True,
            )
            thang = [r for r in ket_qua if isinstance(r, dict) and r.get("ok") is True]
            thua = [r for r in ket_qua if isinstance(r, LoiNghiepVuThuongMai)]
            assert len(thang) == 1
            assert len(thua) == 1
            assert thua[0].ma_http == 409
            assert thua[0].ma_loi == "QUOTE_TOKEN_ALREADY_CLAIMED_OR_CONSUMED"

            erp_db = _soi_erp_don(thang[0]["ma_don"])
            assert len(erp_db["active_sales_orders"]) == 1

    _chay(_chay_test())


def test_a05_tu_choi_boolean_xac_nhan_va_contact_id_tu_llm(moi_truong_module):
    """Nhóm A #5: Cờ xác nhận boolean (`confirmed=True`) và `contact_id` từ LLM bị chặn ngay (`422`)."""

    async def _chay_test() -> None:
        async with _phien_kiem_thu(moi_truong_module) as (pool, adapter):
            async with pool.acquire() as conn:
                ctx = await _dung_boi_canh_hoi_thoai(conn)

                with pytest.raises(LoiNghiepVuThuongMai) as exc_bool:
                    await tao_bao_gia_song(
                        items=[{"item_code": moi_truong_module["sku_a"], "qty": 1}],
                        conversation_id=ctx["conv_a"],
                        caller_type="ai_tool",
                        raw_args={"customer_confirmed": True},
                        adapter=adapter,
                    )
                assert exc_bool.value.ma_http == 422
                assert exc_bool.value.ma_loi == "UNTRUSTED_CONFIRMATION_BOOLEAN_REJECTED"

                with pytest.raises(LoiNghiepVuThuongMai) as exc_cid:
                    await tao_bao_gia_song(
                        items=[{"item_code": moi_truong_module["sku_a"], "qty": 1}],
                        conversation_id=ctx["conv_a"],
                        contact_id=ctx["contact_b"],
                        caller_type="ai_tool",
                        raw_args={"contact_id": str(ctx["contact_b"])},
                        adapter=adapter,
                    )
                assert exc_cid.value.ma_http == 422
                assert exc_cid.value.ma_loi == "UNTRUSTED_LLM_CONTACT_ID"

    _chay(_chay_test())


def test_a06_confirmation_message_id_khong_ton_tai_bi_tu_choi_404(moi_truong_module):
    """Nhóm A #6: `confirmation_message_id` không tồn tại trong bảng `messages` bị từ chối (`404`)."""

    async def _chay_test() -> None:
        async with _phien_kiem_thu(moi_truong_module) as (pool, adapter):
            async with pool.acquire() as conn:
                ctx = await _dung_boi_canh_hoi_thoai(conn)
                bg = await tao_bao_gia_song(
                    items=[{"item_code": moi_truong_module["sku_a"], "qty": 1}],
                    conversation_id=ctx["conv_a"],
                    caller_type="ai_tool",
                    adapter=adapter,
                )
                with pytest.raises(LoiNghiepVuThuongMai) as exc:
                    await gan_bang_chung_xac_nhan_khach(
                        quote_token=bg["quote_token"],
                        confirmation_message_id=uuid4(),
                        conversation_id=ctx["conv_a"],
                        caller_type="ai_tool",
                    )
                assert exc.value.ma_http == 404
                assert exc.value.ma_loi == "CONFIRMATION_MESSAGE_NOT_FOUND"

    _chay(_chay_test())


def test_a07_confirmation_message_id_cua_hoi_thoai_khac_hoac_tin_agent_bi_tu_choi(moi_truong_module):
    """Nhóm A #7: Tin nhắn của khách khác / hội thoại khác (`409`) hoặc tin của agent (`422`) bị từ chối."""

    async def _chay_test() -> None:
        async with _phien_kiem_thu(moi_truong_module) as (pool, adapter):
            async with pool.acquire() as conn:
                ctx = await _dung_boi_canh_hoi_thoai(conn)
                bg = await tao_bao_gia_song(
                    items=[{"item_code": moi_truong_module["sku_a"], "qty": 1}],
                    conversation_id=ctx["conv_a"],
                    caller_type="ai_tool",
                    adapter=adapter,
                )
                msg_khach_b = await _them_tin_khach(conn, ctx["conv_b"], "Chốt đơn bên hội thoại B")
                with pytest.raises(LoiNghiepVuThuongMai) as exc_wrong_conv:
                    await gan_bang_chung_xac_nhan_khach(
                        quote_token=bg["quote_token"],
                        confirmation_message_id=msg_khach_b,
                        conversation_id=ctx["conv_a"],
                        caller_type="ai_tool",
                    )
                assert exc_wrong_conv.value.ma_http == 409
                assert exc_wrong_conv.value.ma_loi == "CONFIRMATION_MESSAGE_WRONG_CONVERSATION"

                msg_agent = await conn.fetchval(
                    "INSERT INTO messages (conversation_id, role, direction, content) "
                    "VALUES ($1, 'agent', 'outbound', 'Em tự xác nhận cho chị') RETURNING id",
                    ctx["conv_a"],
                )
                with pytest.raises(LoiNghiepVuThuongMai) as exc_role:
                    await gan_bang_chung_xac_nhan_khach(
                        quote_token=bg["quote_token"],
                        confirmation_message_id=msg_agent,
                        conversation_id=ctx["conv_a"],
                        caller_type="ai_tool",
                    )
                assert exc_role.value.ma_http == 422
                assert exc_role.value.ma_loi == "CONFIRMATION_MESSAGE_NOT_FROM_CUSTOMER"

    _chay(_chay_test())


def test_a08_tin_nhan_co_truoc_khi_tao_bao_gia_bi_tu_choi_409(moi_truong_module):
    """Nhóm A #8: Tin nhắn khách xảy ra TRƯỚC thời điểm tạo báo giá bị từ chối (`409`)."""

    async def _chay_test() -> None:
        async with _phien_kiem_thu(moi_truong_module) as (pool, adapter):
            async with pool.acquire() as conn:
                ctx = await _dung_boi_canh_hoi_thoai(conn)
                msg_cu = await _them_tin_khach(conn, ctx["conv_a"], "Ok chốt nhé", offset_seconds=-120)
                bg = await tao_bao_gia_song(
                    items=[{"item_code": moi_truong_module["sku_a"], "qty": 1}],
                    conversation_id=ctx["conv_a"],
                    caller_type="ai_tool",
                    adapter=adapter,
                )
                with pytest.raises(LoiNghiepVuThuongMai) as exc:
                    await gan_bang_chung_xac_nhan_khach(
                        quote_token=bg["quote_token"],
                        confirmation_message_id=msg_cu,
                        conversation_id=ctx["conv_a"],
                        caller_type="ai_tool",
                    )
                assert exc.value.ma_http == 409
                assert exc.value.ma_loi == "CONFIRMATION_MESSAGE_PRECEDES_QUOTE"

    _chay(_chay_test())


def test_a09_tai_su_dung_cung_confirmation_message_id_cho_bao_gia_thu_hai_bi_chan(moi_truong_module):
    """Nhóm A #9: Một `confirmation_message_id` không được replay cho `quote_token` thứ hai (`409`)."""

    async def _chay_test() -> None:
        async with _phien_kiem_thu(moi_truong_module) as (pool, adapter):
            async with pool.acquire() as conn:
                ctx = await _dung_boi_canh_hoi_thoai(conn)
                bg1 = await tao_bao_gia_song(
                    items=[{"item_code": moi_truong_module["sku_a"], "qty": 1}],
                    conversation_id=ctx["conv_a"],
                    caller_type="ai_tool",
                    adapter=adapter,
                )
                msg_ok = await _them_tin_khach(conn, ctx["conv_a"], "Chốt báo giá 1")
                await gan_bang_chung_xac_nhan_khach(
                    quote_token=bg1["quote_token"],
                    confirmation_message_id=msg_ok,
                    conversation_id=ctx["conv_a"],
                    caller_type="ai_tool",
                )

                bg2 = await tao_bao_gia_song(
                    items=[{"item_code": moi_truong_module["sku_a"], "qty": 2}],
                    conversation_id=ctx["conv_a"],
                    caller_type="ai_tool",
                    adapter=adapter,
                )
                # Gắn lại đúng msg_ok (dù lùi created_at của bg2 để qua kiểm thời gian) vẫn bị chặn bởi UNIQUE bằng chứng!
                await conn.execute(
                    "UPDATE quote_snapshots SET created_at = now() - interval '10 seconds' WHERE quote_token = $1",
                    bg2["quote_token"],
                )
                with pytest.raises(LoiNghiepVuThuongMai) as exc:
                    await gan_bang_chung_xac_nhan_khach(
                        quote_token=bg2["quote_token"],
                        confirmation_message_id=msg_ok,
                        conversation_id=ctx["conv_a"],
                        caller_type="ai_tool",
                    )
                assert exc.value.ma_http == 409
                assert exc.value.ma_loi == "CONFIRMATION_MESSAGE_ALREADY_USED"

    _chay(_chay_test())


def test_a10_gia_ton_hoac_voucher_thay_doi_giua_quote_va_confirm_bi_chan(moi_truong_module):
    """Nhóm A #10: Giá đổi (`409 PRICE_OR_PROMO_CHANGED`) hoặc tồn cạn (`417 INSUFFICIENT_STOCK`) bị chặn sạch."""

    async def _chay_test() -> None:
        api = moi_truong_module["api"]
        sku_p = _tao_sku_kiemthu(api, f"{RUN_TAG}-A10P", price_vnd=130_000, initial_qty=2)
        async with _phien_kiem_thu(moi_truong_module) as (pool, adapter):
            async with pool.acquire() as conn:
                ctx = await _dung_boi_canh_hoi_thoai(conn)

                # 10a: Đổi giá bán trước lúc confirm -> 409 PRICE_OR_PROMO_CHANGED
                bg_gia = await _tao_va_xac_nhan_quote(
                    conn,
                    adapter,
                    conv_id=ctx["conv_a"],
                    nv=ctx["nv_a"],
                    items=[{"item_code": sku_p, "qty": 1}],
                )
                await adapter.luu_gia_ban_nguyen_tu(sku_p, 145_000)
                with pytest.raises(LoiNghiepVuThuongMai) as exc_gia:
                    await duyet_va_xac_nhan_don(
                        quote_token=bg_gia["quote_token"],
                        khach_ten="Chị Mai",
                        khach_sdt="0901234567",
                        khach_dia_chi=ctx["dia_chi_chuan"],
                        caller_type="staff",
                        nguoi_thuc_hien=ctx["nv_a"],
                        adapter=adapter,
                    )
                assert exc_gia.value.ma_http == 409
                assert exc_gia.value.ma_loi == "PRICE_OR_PROMO_CHANGED"

                # 10b: Tồn bị xuất cạn trước lúc confirm -> 417 INSUFFICIENT_STOCK
                bg_ton = await _tao_va_xac_nhan_quote(
                    conn,
                    adapter,
                    conv_id=ctx["conv_a"],
                    nv=ctx["nv_a"],
                    items=[{"item_code": sku_p, "qty": 2}],
                )
                await adapter.post_stock_entry_atomic(
                    {
                        "idempotency_key": f"drain-{sku_p}",
                        "stock_entry_type": "Material Issue",
                        "items": [{"item_code": sku_p, "s_warehouse": WH_MAIN, "qty": 2}],
                    }
                )
                with pytest.raises(LoiNghiepVuThuongMai) as exc_ton:
                    await duyet_va_xac_nhan_don(
                        quote_token=bg_ton["quote_token"],
                        khach_ten="Chị Mai",
                        khach_sdt="0901234567",
                        khach_dia_chi=ctx["dia_chi_chuan"],
                        caller_type="staff",
                        nguoi_thuc_hien=ctx["nv_a"],
                        adapter=adapter,
                    )
                assert exc_ton.value.ma_http == 417
                assert exc_ton.value.ma_loi == "INSUFFICIENT_STOCK"

    _chay(_chay_test())


# ==============================================================================
# NHÓM B — Giao dịch Đơn hàng, 3 nhánh sửa đơn, hủy đơn, bàn giao & thanh toán
# ==============================================================================


def test_b01_duyet_va_xac_nhan_don_tao_dung_1_so_100_phan_tram_sre_va_1_voucher_usage(moi_truong_module):
    """Nhóm B #1: Duyệt Order Request tạo đúng 1 `Sales Order`, giữ đủ `100%` `SRE` và 1 `CSKH Coupon Usage`."""

    async def _chay_test() -> None:
        async with _phien_kiem_thu(moi_truong_module) as (pool, adapter):
            async with pool.acquire() as conn:
                ctx = await _dung_boi_canh_hoi_thoai(conn)
                pol_truoc = (await adapter.get_promotion_policy(moi_truong_module["pol_std"]))["policy"]

                bg = await _tao_va_xac_nhan_quote(
                    conn,
                    adapter,
                    conv_id=ctx["conv_a"],
                    nv=ctx["nv_a"],
                    items=[{"item_code": moi_truong_module["sku_a"], "qty": 2}],
                    voucher_code=moi_truong_module["vc_std"],
                )
                req = await tao_order_request_cho_duyet(
                    quote_token=bg["quote_token"],
                    khach_ten="Chị Mai",
                    khach_sdt="0901234567",
                    khach_dia_chi=ctx["dia_chi_chuan"],
                    conversation_id=ctx["conv_a"],
                    caller_type="staff",
                    nguoi_thuc_hien=ctx["nv_a"],
                )
                kq = await duyet_va_xac_nhan_don(
                    order_id=req["order_id"],
                    idempotency_key=f"{RUN_TAG}-b01-confirm",
                    caller_type="staff",
                    nguoi_thuc_hien=ctx["nv_a"],
                    adapter=adapter,
                )
                assert kq["ok"] is True
                assert kq["erp_order_revision"] == 1
                assert kq["axes"]["phe_duyet"] == "da_duyet"
                assert kq["axes"]["thuong_mai"] == "da_xac_nhan"
                assert kq["axes"]["giu_hang"] == "da_giu_du"
                assert kq["axes"]["dong_bo"] == "da_dong_bo"

                erp_db = _soi_erp_don(kq["ma_don"])
                assert len(erp_db["active_sales_orders"]) == 1
                assert len(erp_db["active_sres"]) == 1
                assert float(erp_db["active_sres"][0]["reserved_qty"]) == 2.0
                assert len(erp_db["active_usages"]) == 1
                pol_sau = (await adapter.get_promotion_policy(moi_truong_module["pol_std"]))["policy"]
                assert int(pol_sau["used_count"]) == int(pol_truoc["used_count"]) + 1

    _chay(_chay_test())


def test_b02_cung_idempotency_key_cung_payload_tra_dung_ket_qua_cu(moi_truong_module):
    """Nhóm B #2: Gửi lại cùng `idempotency_key` + cùng payload trả `idempotent_replay=True`, 0 tạo SO thứ hai."""

    async def _chay_test() -> None:
        async with _phien_kiem_thu(moi_truong_module) as (pool, adapter):
            async with pool.acquire() as conn:
                ctx = await _dung_boi_canh_hoi_thoai(conn)
                bg = await _tao_va_xac_nhan_quote(
                    conn,
                    adapter,
                    conv_id=ctx["conv_a"],
                    nv=ctx["nv_a"],
                    items=[{"item_code": moi_truong_module["sku_a"], "qty": 1}],
                )
                idem = f"{RUN_TAG}-b02-idem"
                lan_1 = await duyet_va_xac_nhan_don(
                    quote_token=bg["quote_token"],
                    idempotency_key=idem,
                    khach_ten="Chị Mai",
                    khach_sdt="0901234567",
                    khach_dia_chi=ctx["dia_chi_chuan"],
                    caller_type="staff",
                    nguoi_thuc_hien=ctx["nv_a"],
                    adapter=adapter,
                )
                lan_2 = await duyet_va_xac_nhan_don(
                    quote_token=bg["quote_token"],
                    idempotency_key=idem,
                    khach_ten="Chị Mai",
                    khach_sdt="0901234567",
                    khach_dia_chi=ctx["dia_chi_chuan"],
                    caller_type="staff",
                    nguoi_thuc_hien=ctx["nv_a"],
                    adapter=adapter,
                )
                assert lan_2["ok"] is True
                assert lan_2["idempotent_replay"] is True
                assert lan_2["erp_ma_don"] == lan_1["erp_ma_don"]
                assert lan_2["order_id"] == lan_1["order_id"]
                assert len(_soi_erp_don(lan_1["ma_don"])["sales_orders"]) == 1

    _chay(_chay_test())


def test_b03_cung_idempotency_key_nhung_khac_payload_bi_chan_409(moi_truong_module):
    """Nhóm B #3: Cùng `idempotency_key` nhưng đổi thông tin nhận hàng / báo giá bị chặn (`409 IDEMPOTENCY_PAYLOAD_MISMATCH`)."""

    async def _chay_test() -> None:
        async with _phien_kiem_thu(moi_truong_module) as (pool, adapter):
            async with pool.acquire() as conn:
                ctx = await _dung_boi_canh_hoi_thoai(conn)
                bg = await _tao_va_xac_nhan_quote(
                    conn,
                    adapter,
                    conv_id=ctx["conv_a"],
                    nv=ctx["nv_a"],
                    items=[{"item_code": moi_truong_module["sku_a"], "qty": 1}],
                )
                idem = f"{RUN_TAG}-b03-idem"
                await duyet_va_xac_nhan_don(
                    quote_token=bg["quote_token"],
                    idempotency_key=idem,
                    khach_ten="Chị Mai",
                    khach_sdt="0901234567",
                    khach_dia_chi=ctx["dia_chi_chuan"],
                    caller_type="staff",
                    nguoi_thuc_hien=ctx["nv_a"],
                    adapter=adapter,
                )
                with pytest.raises(LoiNghiepVuThuongMai) as exc:
                    await duyet_va_xac_nhan_don(
                        quote_token=bg["quote_token"],
                        idempotency_key=idem,
                        khach_ten="Người Nhận Khác Hẳn",
                        khach_sdt="0901234567",
                        khach_dia_chi=ctx["dia_chi_chuan"],
                        caller_type="staff",
                        nguoi_thuc_hien=ctx["nv_a"],
                        adapter=adapter,
                    )
                assert exc.value.ma_http == 409
                assert exc.value.ma_loi == "IDEMPOTENCY_PAYLOAD_MISMATCH"

    _chay(_chay_test())


def test_b04_dua_dong_thoi_tren_ton_cuoi_actual_1_va_voucher_max_1_khong_ban_qua_ton(moi_truong_module):
    """Nhóm B #4: Đua xác nhận trên `actual_qty=1` và trên `max_total_uses=1` -> 0 oversell, 0 over-redemption."""

    async def _chay_test() -> None:
        api = moi_truong_module["api"]
        sku_last = _tao_sku_kiemthu(api, f"{RUN_TAG}-LAST1", price_vnd=110_000, initial_qty=1)
        pol_last, vc_last = _tao_voucher_kiemthu(
            api, f"{RUN_TAG}-VC1USE", f"{RUN_TAG}-CODE1", discount_value=15_000, max_total_uses=1
        )

        async with _phien_kiem_thu(moi_truong_module) as (pool, adapter):
            async with pool.acquire() as conn:
                ctx1 = await _dung_boi_canh_hoi_thoai(conn, tag=f"r1_{uuid4().hex[:4]}", sdt="0903111222")
                ctx2 = await _dung_boi_canh_hoi_thoai(conn, tag=f"r2_{uuid4().hex[:4]}", sdt="0903333444")
                # Đua tồn cuối actual=1
                q_s1 = await _tao_va_xac_nhan_quote(
                    conn, adapter, conv_id=ctx1["conv_a"], nv=ctx1["nv_a"], items=[{"item_code": sku_last, "qty": 1}]
                )
                q_s2 = await _tao_va_xac_nhan_quote(
                    conn, adapter, conv_id=ctx2["conv_a"], nv=ctx2["nv_a"], items=[{"item_code": sku_last, "qty": 1}]
                )

            kq_ton = await asyncio.gather(
                duyet_va_xac_nhan_don(
                    quote_token=q_s1["quote_token"],
                    khach_ten="Khách 1",
                    khach_sdt="0903111222",
                    khach_dia_chi=ctx1["dia_chi_chuan"],
                    caller_type="staff",
                    nguoi_thuc_hien=ctx1["nv_a"],
                    adapter=adapter,
                ),
                duyet_va_xac_nhan_don(
                    quote_token=q_s2["quote_token"],
                    khach_ten="Khách 2",
                    khach_sdt="0903333444",
                    khach_dia_chi=ctx2["dia_chi_chuan"],
                    caller_type="staff",
                    nguoi_thuc_hien=ctx2["nv_a"],
                    adapter=adapter,
                ),
                return_exceptions=True,
            )
            win_ton = [r for r in kq_ton if isinstance(r, dict) and r.get("ok") is True]
            err_ton = [r for r in kq_ton if isinstance(r, LoiNghiepVuThuongMai)]
            assert len(win_ton) == 1 and len(err_ton) == 1
            ton_kiem = await adapter.get_sellable_stock(sku_last)
            assert ton_kiem["reserved_stock"] == 1.0 and ton_kiem["available_for_sale"] == 0.0

            # Đua voucher max_total_uses=1 trên SKU còn nhiều tồn
            async with pool.acquire() as conn:
                q_v1 = await _tao_va_xac_nhan_quote(
                    conn,
                    adapter,
                    conv_id=ctx1["conv_a"],
                    nv=ctx1["nv_a"],
                    items=[{"item_code": moi_truong_module["sku_a"], "qty": 1}],
                    voucher_code=vc_last,
                )
                q_v2 = await _tao_va_xac_nhan_quote(
                    conn,
                    adapter,
                    conv_id=ctx2["conv_a"],
                    nv=ctx2["nv_a"],
                    items=[{"item_code": moi_truong_module["sku_a"], "qty": 1}],
                    voucher_code=vc_last,
                )

            kq_vc = await asyncio.gather(
                duyet_va_xac_nhan_don(
                    quote_token=q_v1["quote_token"],
                    khach_ten="Khách 1",
                    khach_sdt="0903111222",
                    khach_dia_chi=ctx1["dia_chi_chuan"],
                    caller_type="staff",
                    nguoi_thuc_hien=ctx1["nv_a"],
                    adapter=adapter,
                ),
                duyet_va_xac_nhan_don(
                    quote_token=q_v2["quote_token"],
                    khach_ten="Khách 2",
                    khach_sdt="0903333444",
                    khach_dia_chi=ctx2["dia_chi_chuan"],
                    caller_type="staff",
                    nguoi_thuc_hien=ctx2["nv_a"],
                    adapter=adapter,
                ),
                return_exceptions=True,
            )
            win_vc = [r for r in kq_vc if isinstance(r, dict) and r.get("ok") is True]
            err_vc = [r for r in kq_vc if isinstance(r, LoiNghiepVuThuongMai)]
            assert len(win_vc) == 1 and len(err_vc) == 1
            pol_kiem = (await adapter.get_promotion_policy(pol_last))["policy"]
            assert int(pol_kiem["used_count"]) == 1

    _chay(_chay_test())


def test_b05_sua_don_bao_toan_du_3_nhanh_wp_pe_03_va_chuoi_revision_lien_tuc(moi_truong_module):
    """Nhóm B #5: Bảo toàn cả 3 nhánh sửa đơn (`shipping_info`, `update_child_qty_rate_wrapped`, `cancel_and_amend_atomic`)."""

    async def _chay_test() -> None:
        async with _phien_kiem_thu(moi_truong_module) as (pool, adapter):
            async with pool.acquire() as conn:
                ctx = await _dung_boi_canh_hoi_thoai(conn)
                # Khởi tạo đơn r1 KHÔNG voucher
                q1 = await _tao_va_xac_nhan_quote(
                    conn,
                    adapter,
                    conv_id=ctx["conv_a"],
                    nv=ctx["nv_a"],
                    items=[{"item_code": moi_truong_module["sku_a"], "qty": 1}],
                )
                r1 = await duyet_va_xac_nhan_don(
                    quote_token=q1["quote_token"],
                    khach_ten="Chị Mai",
                    khach_sdt="0901234567",
                    khach_dia_chi=ctx["dia_chi_chuan"],
                    caller_type="staff",
                    nguoi_thuc_hien=ctx["nv_a"],
                    adapter=adapter,
                )
                oid = r1["order_id"]
                so_1 = r1["erp_ma_don"]

                # Nhánh 1: shipping_info (r1 -> r2)
                r2 = await sua_don_truoc_ban_giao(
                    order_id=oid,
                    expected_revision=1,
                    mode="shipping_info",
                    receiver_info={
                        "receiver_name": "Chị Mai Đổi ĐC",
                        "receiver_phone": "0901234567",
                        "shipping_address": "456 Lê Lợi, Phường Bến Thành, Quận 1, TP. Hồ Chí Minh",
                    },
                    caller_type="staff",
                    nguoi_thuc_hien=ctx["nv_a"],
                    adapter=adapter,
                )
                assert r2["erp_branch"] == "shipping_info"
                assert r2["erp_order_revision"] == 2
                assert r2["erp_ma_don"] == so_1

                # Nhánh 2: update_child_qty_rate_wrapped — tăng qty=2 cùng mặt hàng, không voucher (r2 -> r3)
                q3 = await _tao_va_xac_nhan_quote(
                    conn,
                    adapter,
                    conv_id=ctx["conv_a"],
                    nv=ctx["nv_a"],
                    target_order_id=oid,
                    items=[{"item_code": moi_truong_module["sku_a"], "qty": 2}],
                )
                r3 = await sua_don_truoc_ban_giao(
                    order_id=oid,
                    expected_revision=2,
                    mode="items_or_promo",
                    quote_token=q3["quote_token"],
                    caller_type="staff",
                    nguoi_thuc_hien=ctx["nv_a"],
                    adapter=adapter,
                )
                assert r3["erp_branch"] == "update_child_qty_rate_wrapped"
                assert r3["erp_order_revision"] == 3
                assert r3["erp_ma_don"] == so_1

                # Nhánh 3: cancel_and_amend_atomic — gắn thêm voucher + SKU thứ hai (r3 -> r4)
                q4 = await _tao_va_xac_nhan_quote(
                    conn,
                    adapter,
                    conv_id=ctx["conv_a"],
                    nv=ctx["nv_a"],
                    target_order_id=oid,
                    items=[
                        {"item_code": moi_truong_module["sku_a"], "qty": 2},
                        {"item_code": moi_truong_module["sku_b"], "qty": 1},
                    ],
                    voucher_code=moi_truong_module["vc_std"],
                )
                r4 = await sua_don_truoc_ban_giao(
                    order_id=oid,
                    expected_revision=3,
                    mode="items_or_promo",
                    quote_token=q4["quote_token"],
                    caller_type="staff",
                    nguoi_thuc_hien=ctx["nv_a"],
                    adapter=adapter,
                )
                assert r4["erp_branch"] == "cancel_and_amend_atomic"
                assert r4["erp_order_revision"] == 4
                assert r4["erp_ma_don"] != so_1
                assert r4["ma_don"] == r1["ma_don"]

                lich_su = await truy_vet_lich_su_phien_ban_don(oid, nguoi_thuc_hien=ctx["nv_a"])
                assert [rv["revision_no"] for rv in lich_su["revisions"]] == [1, 2, 3, 4]
                assert [rv["erp_branch"] for rv in lich_su["revisions"]] == [
                    "confirm",
                    "shipping_info",
                    "update_child_qty_rate_wrapped",
                    "cancel_and_amend_atomic",
                ]
                assert lich_su["revisions"][-1]["previous_sales_order_name"] == so_1
                assert lich_su["revisions"][-1]["is_active"] is True
                assert sum(1 for rv in lich_su["revisions"] if rv["is_active"]) == 1

    _chay(_chay_test())


def test_b06_expected_revision_hoac_order_fingerprint_cu_tra_409(moi_truong_module):
    """Nhóm B #6: `expected_revision` cũ (`STALE_ORDER_REVISION`) và `order_fingerprint` cũ (`REUSE-01`) trả `409`."""

    async def _chay_test() -> None:
        async with _phien_kiem_thu(moi_truong_module) as (pool, adapter):
            async with pool.acquire() as conn:
                ctx = await _dung_boi_canh_hoi_thoai(conn)
                q1 = await _tao_va_xac_nhan_quote(
                    conn, adapter, conv_id=ctx["conv_a"], nv=ctx["nv_a"], items=[{"item_code": moi_truong_module["sku_a"], "qty": 1}]
                )
                r1 = await duyet_va_xac_nhan_don(
                    quote_token=q1["quote_token"],
                    khach_ten="Chị Mai",
                    khach_sdt="0901234567",
                    khach_dia_chi=ctx["dia_chi_chuan"],
                    caller_type="staff",
                    nguoi_thuc_hien=ctx["nv_a"],
                    adapter=adapter,
                )
                oid = r1["order_id"]
                anh = await tao_anh_chup_de_xuat_sua_don(oid, nguoi_thuc_hien=ctx["nv_a"])

                # Đổi địa chỉ sang revision 2
                await sua_don_truoc_ban_giao(
                    order_id=oid,
                    expected_revision=1,
                    mode="shipping_info",
                    receiver_info={
                        "receiver_name": "Chị Mai",
                        "receiver_phone": "0901234567",
                        "shipping_address": "789 Hai Bà Trưng, Phường Đa Kao, Quận 1, TP. Hồ Chí Minh",
                    },
                    caller_type="staff",
                    nguoi_thuc_hien=ctx["nv_a"],
                    adapter=adapter,
                )

                with pytest.raises(LoiNghiepVuThuongMai) as exc_rev:
                    await sua_don_truoc_ban_giao(
                        order_id=oid,
                        expected_revision=1,
                        mode="shipping_info",
                        receiver_info={
                            "receiver_name": "Chị Mai",
                            "receiver_phone": "0901234567",
                            "shipping_address": ctx["dia_chi_chuan"],
                        },
                        caller_type="staff",
                        nguoi_thuc_hien=ctx["nv_a"],
                        adapter=adapter,
                    )
                assert exc_rev.value.ma_http == 409
                assert exc_rev.value.ma_loi == "STALE_ORDER_REVISION"

                with pytest.raises(LoiNghiepVuThuongMai) as exc_fp:
                    await sua_don_truoc_ban_giao(
                        order_id=oid,
                        expected_revision=2,
                        expected_order_fingerprint=anh["order_fingerprint"],
                        mode="shipping_info",
                        receiver_info={
                            "receiver_name": "Chị Mai",
                            "receiver_phone": "0901234567",
                            "shipping_address": ctx["dia_chi_chuan"],
                        },
                        caller_type="staff",
                        nguoi_thuc_hien=ctx["nv_a"],
                        adapter=adapter,
                    )
                assert exc_fp.value.ma_http == 409
                assert exc_fp.value.ma_loi == "STALE_ORDER_PROPOSAL_SNAPSHOT"

    _chay(_chay_test())


def test_b07_sua_don_dong_thoi_huy_don_va_co_lap_worker_legacy_d07(moi_truong_module):
    """Nhóm B #7: Sửa đơn đua với hủy đơn tuần tự an toàn (`REUSE-02`), và worker legacy bỏ qua 100% đơn `b1_lean` (`D-07`)."""

    async def _chay_test() -> None:
        async with _phien_kiem_thu(moi_truong_module) as (pool, adapter):
            async with pool.acquire() as conn:
                ctx = await _dung_boi_canh_hoi_thoai(conn)
                q1 = await _tao_va_xac_nhan_quote(
                    conn, adapter, conv_id=ctx["conv_a"], nv=ctx["nv_a"], items=[{"item_code": moi_truong_module["sku_a"], "qty": 1}]
                )
                r1 = await duyet_va_xac_nhan_don(
                    quote_token=q1["quote_token"],
                    khach_ten="Chị Mai",
                    khach_sdt="0901234567",
                    khach_dia_chi=ctx["dia_chi_chuan"],
                    caller_type="staff",
                    nguoi_thuc_hien=ctx["nv_a"],
                    adapter=adapter,
                )
                oid = r1["order_id"]

            # Đua sửa đơn vs hủy đơn cùng expected_revision=1
            kq_dua = await asyncio.gather(
                sua_don_truoc_ban_giao(
                    order_id=oid,
                    expected_revision=1,
                    mode="shipping_info",
                    receiver_info={
                        "receiver_name": "Chị Mai Đua",
                        "receiver_phone": "0901234567",
                        "shipping_address": ctx["dia_chi_chuan"],
                    },
                    caller_type="staff",
                    nguoi_thuc_hien=ctx["nv_a"],
                    adapter=adapter,
                ),
                huy_don_truoc_ban_giao(
                    order_id=oid,
                    expected_revision=1,
                    cancel_reason="Khách báo hủy ngay lúc nhân viên khác đang sửa",
                    caller_type="staff",
                    nguoi_thuc_hien=ctx["nv_a"],
                    adapter=adapter,
                ),
                return_exceptions=True,
            )
            thang = [r for r in kq_dua if isinstance(r, dict) and r.get("ok") is True]
            thua = [r for r in kq_dua if isinstance(r, LoiNghiepVuThuongMai)]
            assert len(thang) == 1 and len(thua) == 1
            assert thua[0].ma_http == 409

            # Cô lập worker legacy (`PostgresKhoDon` & `day_don_da_luu`): dù một đơn b1_lean đang ở `cho_dong_bo`,
            # worker cũ TUYỆT ĐỐI không bốc và không ghi đè!
            kho_legacy = PostgresKhoDon()
            ds_legacy = await kho_legacy.don_cho_dong_bo(gioi_han=50)
            assert all(str(d["id"]) != str(oid) for d in ds_legacy)
            ds_da_day_legacy = await kho_legacy.don_da_day(gioi_han=50)
            assert all(str(d["id"]) != str(oid) for d in ds_da_day_legacy)

            kq_day_legacy = await day_don.day_don_da_luu(
                UUID(str(oid)),
                r1["ma_don"],
                "Chị Mai",
                "0901234567",
                ctx["dia_chi_chuan"],
                [],
            )
            assert kq_day_legacy.ket_cuc == "tu_choi"

    _chay(_chay_test())


def test_b08_huy_don_truoc_ban_giao_giai_phong_100_phan_tram_sre_hoan_voucher_va_chan_khi_co_van_don(moi_truong_module):
    """Nhóm B #8: Hủy đơn giải phóng 100% `SRE` + hoàn đúng 1 lượt voucher, `NO_AUTO_REFUND`, chặn khi có vận đơn active."""

    async def _chay_test() -> None:
        async with _phien_kiem_thu(moi_truong_module) as (pool, adapter):
            async with pool.acquire() as conn:
                ctx = await _dung_boi_canh_hoi_thoai(conn)
                pol_truoc = int((await adapter.get_promotion_policy(moi_truong_module["pol_std"]))["policy"]["used_count"])
                ton_truoc = await adapter.get_sellable_stock(moi_truong_module["sku_a"])

                bg = await _tao_va_xac_nhan_quote(
                    conn,
                    adapter,
                    conv_id=ctx["conv_a"],
                    nv=ctx["nv_a"],
                    items=[{"item_code": moi_truong_module["sku_a"], "qty": 2}],
                    voucher_code=moi_truong_module["vc_std"],
                )
                r1 = await duyet_va_xac_nhan_don(
                    quote_token=bg["quote_token"],
                    khach_ten="Chị Mai",
                    khach_sdt="0901234567",
                    khach_dia_chi=ctx["dia_chi_chuan"],
                    caller_type="staff",
                    nguoi_thuc_hien=ctx["nv_a"],
                    adapter=adapter,
                )
                oid = UUID(r1["order_id"])

                # Ghi nhận khách đã chuyển khoản cọc trước 100.000đ -> khi hủy phải sang `can_hoan_tien`, KHÔNG tự hoàn!
                await ghi_nhan_thanh_toan_thu_cong(
                    order_id=oid,
                    amount_vnd=100_000,
                    payment_method="bank_transfer",
                    idempotency_key=f"{RUN_TAG}-pay-b08",
                    nguoi_thuc_hien=ctx["nv_a"],
                )

                # WP-CM-05 (D-1): Nếu đang có vận đơn trước bàn giao mà thiếu hãng / hãng từ chối hủy -> KHÔNG được hủy đơn!
                await conn.execute(
                    "UPDATE orders SET ma_van_don = 'GHN-ACTIVE-01', trang_thai_van_chuyen = 'cho_lay_hang' WHERE id = $1",
                    oid,
                )
                with pytest.raises(LoiNghiepVuThuongMai) as exc_wb:
                    await huy_don_truoc_ban_giao(
                        order_id=oid,
                        expected_revision=1,
                        cancel_reason="Khách đổi ý xin hủy đơn",
                        caller_type="staff",
                        nguoi_thuc_hien=ctx["nv_a"],
                        adapter=adapter,
                    )
                assert exc_wb.value.ma_http == 409
                assert exc_wb.value.ma_loi == "WAYBILL_CARRIER_UNKNOWN"

                # Khi có hãng mock xác nhận hủy vận đơn thành công -> hủy luôn vận đơn + hủy đơn + giải phóng SRE/voucher!
                from agent.shipping.mock import MockShippingProvider  # noqa: PLC0415

                await conn.execute(
                    "UPDATE orders SET don_vi_van_chuyen = 'mock' WHERE id = $1",
                    oid,
                )
                kq_huy = await huy_don_truoc_ban_giao(
                    order_id=oid,
                    expected_revision=1,
                    cancel_reason="Khách đổi ý sau khi hủy vận đơn",
                    caller_type="staff",
                    nguoi_thuc_hien=ctx["nv_a"],
                    adapter=adapter,
                    shipping_provider=MockShippingProvider(),
                )
                assert kq_huy["ok"] is True
                assert kq_huy["waybill_cancelled"] is True
                assert kq_huy["axes"]["van_chuyen"] == "da_huy_van_don"
                assert kq_huy["refund_auto_marked"] is False
                assert kq_huy["axes"]["thuong_mai"] == "da_huy"
                assert kq_huy["axes"]["giu_hang"] == "da_giai_phong"
                assert kq_huy["axes"]["hoan_tien"] == "can_hoan_tien"
                assert kq_huy["axes"]["thanh_toan"] == "thanh_toan_mot_phan"

                ton_sau = await adapter.get_sellable_stock(moi_truong_module["sku_a"])
                pol_sau = int((await adapter.get_promotion_policy(moi_truong_module["pol_std"]))["policy"]["used_count"])
                assert ton_sau["reserved_stock"] == ton_truoc["reserved_stock"]
                assert pol_sau == pol_truoc

    _chay(_chay_test())


def test_b09_ban_giao_xuat_kho_tao_delivery_note_tru_ton_va_chan_sua_huy_sau_ban_giao(moi_truong_module):
    """Nhóm B #9: `ban_giao_xuat_kho` tạo `Delivery Note` 100%, trừ `actual_qty`, và chặn sửa/hủy cả khi đang chờ đối soát bàn giao."""

    async def _chay_test() -> None:
        api = moi_truong_module["api"]
        sku_dlv = _tao_sku_kiemthu(api, f"{RUN_TAG}-DLV", price_vnd=160_000, initial_qty=5)
        async with _phien_kiem_thu(moi_truong_module) as (pool, adapter):
            async with pool.acquire() as conn:
                ctx = await _dung_boi_canh_hoi_thoai(conn)
                q1 = await _tao_va_xac_nhan_quote(
                    conn, adapter, conv_id=ctx["conv_a"], nv=ctx["nv_a"], items=[{"item_code": sku_dlv, "qty": 2}]
                )
                r1 = await duyet_va_xac_nhan_don(
                    quote_token=q1["quote_token"],
                    khach_ten="Chị Mai",
                    khach_sdt="0901234567",
                    khach_dia_chi=ctx["dia_chi_chuan"],
                    caller_type="staff",
                    nguoi_thuc_hien=ctx["nv_a"],
                    adapter=adapter,
                )
                oid = UUID(r1["order_id"])

                # Kiểm tra ngay trong lúc đang chờ xuất kho bàn giao (`cho_xuat_kho_ban_giao`) -> sửa/hủy bị chặn cứng!
                da_kiem_chan_giua_chung = False

                async def _kiem_giua_chung(_cmd: dict[str, Any]) -> None:
                    nonlocal da_kiem_chan_giua_chung
                    with pytest.raises(LoiNghiepVuThuongMai) as exc_mid:
                        await huy_don_truoc_ban_giao(
                            order_id=oid,
                            expected_revision=1,
                            cancel_reason="Cố hủy lúc đang bàn giao xuất kho",
                            caller_type="staff",
                            nguoi_thuc_hien=ctx["nv_a"],
                            adapter=adapter,
                        )
                    assert exc_mid.value.ma_http == 409
                    assert exc_mid.value.ma_loi == "HANDOFF_PENDING_RECONCILIATION_BLOCKED"
                    da_kiem_chan_giua_chung = True

                kq_bg = await ban_giao_xuat_kho(
                    order_id=oid,
                    expected_revision=1,
                    bang_chung_ban_giao={"handoff_source": "staff_handover_scan", "handoff_ref": "SCAN-BB-009"},
                    caller_type="staff",
                    nguoi_thuc_hien=ctx["nv_a"],
                    adapter=adapter,
                    _truoc_khi_goi_erp=_kiem_giua_chung,
                )
                assert da_kiem_chan_giua_chung is True
                assert kq_bg["ok"] is True
                assert kq_bg["erp_delivery_note"]
                assert kq_bg["axes"]["thuong_mai"] == "da_ban_giao"
                assert kq_bg["axes"]["giu_hang"] == "da_xuat_kho"

                ton_sau = await adapter.get_sellable_stock(sku_dlv)
                assert ton_sau["actual_qty"] == 3.0
                assert ton_sau["reserved_stock"] == 0.0
                assert ton_sau["available_for_sale"] == 3.0

                # Sau bàn giao -> cả sửa lẫn hủy trực tiếp đều bị từ chối `409 ALREADY_HANDED_OFF`
                with pytest.raises(LoiNghiepVuThuongMai) as exc_am:
                    await sua_don_truoc_ban_giao(
                        order_id=oid,
                        expected_revision=kq_bg["erp_order_revision"],
                        mode="shipping_info",
                        receiver_info={
                            "receiver_name": "Chị Mai",
                            "receiver_phone": "0901234567",
                            "shipping_address": ctx["dia_chi_chuan"],
                        },
                        caller_type="staff",
                        nguoi_thuc_hien=ctx["nv_a"],
                        adapter=adapter,
                    )
                assert exc_am.value.ma_http == 409
                assert exc_am.value.ma_loi == "ALREADY_HANDED_OFF"

                with pytest.raises(LoiNghiepVuThuongMai) as exc_ca:
                    await huy_don_truoc_ban_giao(
                        order_id=oid,
                        expected_revision=kq_bg["erp_order_revision"],
                        cancel_reason="Cố hủy sau khi đã xuất kho",
                        caller_type="staff",
                        nguoi_thuc_hien=ctx["nv_a"],
                        adapter=adapter,
                    )
                assert exc_ca.value.ma_http == 409
                assert exc_ca.value.ma_loi == "ALREADY_HANDED_OFF"

    _chay(_chay_test())


def test_b10_trang_thai_thanh_toan_dh12_doc_lap_voi_xac_nhan_va_ban_giao(moi_truong_module):
    """Nhóm B #10: `trang_thai_thanh_toan` (`DH-12`) độc lập hoàn toàn với xác nhận đơn & bàn giao xuất kho."""

    async def _chay_test() -> None:
        async with _phien_kiem_thu(moi_truong_module) as (pool, adapter):
            async with pool.acquire() as conn:
                ctx = await _dung_boi_canh_hoi_thoai(conn)
                q1 = await _tao_va_xac_nhan_quote(
                    conn, adapter, conv_id=ctx["conv_a"], nv=ctx["nv_a"], items=[{"item_code": moi_truong_module["sku_a"], "qty": 1}]
                )
                r1 = await duyet_va_xac_nhan_don(
                    quote_token=q1["quote_token"],
                    khach_ten="Chị Mai",
                    khach_sdt="0901234567",
                    khach_dia_chi=ctx["dia_chi_chuan"],
                    caller_type="staff",
                    nguoi_thuc_hien=ctx["nv_a"],
                    adapter=adapter,
                )
                oid = r1["order_id"]
                payable = r1["payable_total_vnd"]
                assert r1["axes"]["thanh_toan"] == "chua_thanh_toan"

                r_dlv = await ban_giao_xuat_kho(
                    order_id=oid,
                    expected_revision=1,
                    bang_chung_ban_giao={"handoff_source": "carrier_webhook_picked", "handoff_ref": "GHN-PICK-10"},
                    caller_type="staff",
                    nguoi_thuc_hien=ctx["nv_a"],
                    adapter=adapter,
                )
                assert r_dlv["axes"]["thuong_mai"] == "da_ban_giao"
                assert r_dlv["axes"]["thanh_toan"] == "chua_thanh_toan"

                p1 = await ghi_nhan_thanh_toan_thu_cong(
                    order_id=oid,
                    amount_vnd=50_000,
                    payment_method="vietqr",
                    idempotency_key=f"{RUN_TAG}-b10-p1",
                    nguoi_thuc_hien=ctx["nv_a"],
                )
                assert p1["trang_thai_thanh_toan"] == "thanh_toan_mot_phan"
                assert p1["trang_thai_thuong_mai"] == "da_ban_giao"

                p2 = await ghi_nhan_thanh_toan_thu_cong(
                    order_id=oid,
                    amount_vnd=payable - 50_000,
                    payment_method="cod_manual",
                    idempotency_key=f"{RUN_TAG}-b10-p2",
                    nguoi_thuc_hien=ctx["nv_a"],
                )
                assert p2["trang_thai_thanh_toan"] == "da_thanh_toan"
                assert p2["cod_con_lai_vnd"] == 0
                assert p2["trang_thai_thuong_mai"] == "da_ban_giao"

    _chay(_chay_test())


# ==============================================================================
# NHÓM C — Durable Command, Reconciliation Worker & Tiêm lỗi thật (`TI-F01`, `DA-04`, `D-07`)
# ==============================================================================


def test_c01_loi_truoc_khi_goi_erpnext_khong_de_lai_command_treo_hay_so(moi_truong_module):
    """Nhóm C #1: Lỗi đầu vào / quyền trước khi gọi ERPNext không sinh `commerce_commands` mồ côi hay `Sales Order`."""

    async def _chay_test() -> None:
        async with _phien_kiem_thu(moi_truong_module) as (pool, adapter):
            async with pool.acquire() as conn:
                ctx = await _dung_boi_canh_hoi_thoai(conn)
                so_cmd_truoc = await conn.fetchval("SELECT count(*) FROM commerce_commands")
                bg = await _tao_va_xac_nhan_quote(
                    conn, adapter, conv_id=ctx["conv_a"], nv=ctx["nv_a"], items=[{"item_code": moi_truong_module["sku_a"], "qty": 1}]
                )
                with pytest.raises(LoiNghiepVuThuongMai) as exc:
                    await duyet_va_xac_nhan_don(
                        quote_token=bg["quote_token"],
                        khach_ten="Chị Mai",
                        khach_sdt="sdt-sai",
                        khach_dia_chi="",
                        caller_type="staff",
                        nguoi_thuc_hien=ctx["nv_a"],
                        adapter=adapter,
                    )
                assert exc.value.ma_http == 422
                assert await conn.fetchval("SELECT count(*) FROM commerce_commands") == so_cmd_truoc
                st_qs = await conn.fetchval("SELECT status FROM quote_snapshots WHERE quote_token = $1", bg["quote_token"])
                assert st_qs == "confirmed"

    _chay(_chay_test())


def test_c02_erpnext_commit_xong_nhung_proxy_cat_phan_hoi_http_duoc_worker_khoi_phuc(moi_truong_module):
    """Nhóm C #2: ERPNext đã commit `Sales Order`, proxy cắt TCP trước khi trả phản hồi -> `202` -> worker khôi phục từ `lookup_idempotency`."""

    async def _chay_test() -> None:
        async with _FaultInjectionHttpProxy(
            drop_after_upstream_paths=("confirm_sales_order_atomic",)
        ) as proxy:
            async with _phien_kiem_thu(moi_truong_module, adapter_goc=proxy.base_url) as (pool, flaky_adapter):
                async with pool.acquire() as conn:
                    ctx = await _dung_boi_canh_hoi_thoai(conn)
                    bg = await _tao_va_xac_nhan_quote(
                        conn,
                        flaky_adapter,
                        conv_id=ctx["conv_a"],
                        nv=ctx["nv_a"],
                        items=[{"item_code": moi_truong_module["sku_a"], "qty": 1}],
                    )

                kq_unk = await duyet_va_xac_nhan_don(
                    quote_token=bg["quote_token"],
                    idempotency_key=f"{RUN_TAG}-c02-drop-after",
                    khach_ten="Chị Mai",
                    khach_sdt="0901234567",
                    khach_dia_chi=ctx["dia_chi_chuan"],
                    caller_type="staff",
                    nguoi_thuc_hien=ctx["nv_a"],
                    adapter=flaky_adapter,
                )
                assert kq_unk["http_status"] == 202
                assert kq_unk["unknown_timeout"] is True
                assert kq_unk["trang_thai_giao_dich"] == "chua_ro_ket_qua"
                assert kq_unk["_hop_dong_giao_dich"]["cho_phep_bao_hoan_tat"] is False

                # Chứng minh ERPNext ĐÃ THẬT SỰ COMMIT Sales Order dù client bị rớt TCP!
                erp_truoc_worker = _soi_erp_don(kq_unk["ma_don"])
                assert len(erp_truoc_worker["active_sales_orders"]) == 1
                so_da_commit = erp_truoc_worker["active_sales_orders"][0]["name"]

                # Chưa có outbox_jobs nào được xếp hàng khi còn unknown_timeout
                async with pool.acquire() as conn:
                    assert await conn.fetchval(
                        "SELECT count(*) FROM outbox_jobs WHERE conversation_id = $1", ctx["conv_a"]
                    ) == 0
                    await conn.execute(
                        "UPDATE commerce_commands SET next_retry_at = now() - interval '1 second' WHERE id = $1::uuid",
                        kq_unk["command_id"],
                    )

                # Chạy worker đối soát qua kết nối bình thường -> khôi phục từ `lookup_idempotency` (0 tạo đơn thứ 2)
                async with _dung_adapter() as clean_adapter:
                    tk_rec = await chay_mot_luot_doi_soat(
                        worker_id="w-c02",
                        only_command_id=kq_unk["command_id"],
                        adapter=clean_adapter,
                    )
                assert tk_rec["succeeded"] == 1
                assert tk_rec["results"][0]["outcome"] == "recovered_from_lookup"
                assert tk_rec["results"][0]["erp_doc_name"] == so_da_commit

                async with pool.acquire() as conn:
                    don_sau = await conn.fetchrow("SELECT * FROM orders WHERE id = $1::uuid", kq_unk["order_id"])
                    assert don_sau["erp_ma_don"] == so_da_commit
                    assert don_sau["trang_thai_thuong_mai"] == "da_xac_nhan"
                    assert don_sau["trang_thai_dong_bo"] == "da_dong_bo"
                    assert await conn.fetchval(
                        "SELECT count(*) FROM outbox_jobs WHERE conversation_id = $1", ctx["conv_a"]
                    ) == 1
                assert len(_soi_erp_don(kq_unk["ma_don"])["sales_orders"]) == 1

    _chay(_chay_test())


def test_c03_erpnext_rollback_that_trong_rpc_bao_toan_100_phan_tram_don_da_xac_nhan(moi_truong_module):
    """Nhóm C #3: ERPNext rollback thật bên trong `amend_sales_order_atomic` -> lệnh `rejected`, đơn r1 còn nguyên 100%."""

    async def _chay_test() -> None:
        api = moi_truong_module["api"]
        sku_rb = _tao_sku_kiemthu(api, f"{RUN_TAG}-C03RB", price_vnd=140_000, initial_qty=2)
        async with _phien_kiem_thu(moi_truong_module) as (pool, adapter):
            async with pool.acquire() as conn:
                ctx = await _dung_boi_canh_hoi_thoai(conn)
                q1 = await _tao_va_xac_nhan_quote(
                    conn, adapter, conv_id=ctx["conv_a"], nv=ctx["nv_a"], items=[{"item_code": sku_rb, "qty": 1}]
                )
                r1 = await duyet_va_xac_nhan_don(
                    quote_token=q1["quote_token"],
                    khach_ten="Chị Mai",
                    khach_sdt="0901234567",
                    khach_dia_chi=ctx["dia_chi_chuan"],
                    caller_type="staff",
                    nguoi_thuc_hien=ctx["nv_a"],
                    adapter=adapter,
                )
                oid = UUID(r1["order_id"])
                so_r1 = r1["erp_ma_don"]

                q2 = await _tao_va_xac_nhan_quote(
                    conn,
                    adapter,
                    conv_id=ctx["conv_a"],
                    nv=ctx["nv_a"],
                    target_order_id=oid,
                    items=[{"item_code": sku_rb, "qty": 2}],
                )

                # Ngay sau khi PG TX 1 đã đóng (trước khi gọi `amend_sales_order_atomic`), rút 1 đơn vị tồn còn lại
                # để ép ERPNext thực sự rollback ở bên trong RPC `amend_sales_order_atomic`!
                async def _rut_ton_truoc_rpc(_cmd: dict[str, Any]) -> None:
                    await adapter.post_stock_entry_atomic(
                        {
                            "idempotency_key": f"drain-c03-{sku_rb}",
                            "stock_entry_type": "Material Issue",
                            "items": [{"item_code": sku_rb, "s_warehouse": WH_MAIN, "qty": 1}],
                        }
                    )

                with pytest.raises(LoiNghiepVuThuongMai) as exc_rb:
                    await sua_don_truoc_ban_giao(
                        order_id=oid,
                        expected_revision=1,
                        mode="items_or_promo",
                        quote_token=q2["quote_token"],
                        idempotency_key=f"{RUN_TAG}-c03-amend-rb",
                        caller_type="staff",
                        nguoi_thuc_hien=ctx["nv_a"],
                        adapter=adapter,
                        _truoc_khi_goi_erp=_rut_ton_truoc_rpc,
                    )
                assert exc_rb.value.ma_http == 417
                assert exc_rb.value.ma_loi == "INSUFFICIENT_STOCK"

                don_sau = await conn.fetchrow("SELECT * FROM orders WHERE id = $1", oid)
                cmd_rb = await conn.fetchrow(
                    "SELECT * FROM commerce_commands WHERE idempotency_key = $1", f"{RUN_TAG}-c03-amend-rb"
                )
                assert cmd_rb["status"] == "rejected"
                assert cmd_rb["tx_rolled_back"] is True
                assert don_sau["erp_ma_don"] == so_r1
                assert int(don_sau["erp_order_revision"]) == 1
                assert don_sau["trang_thai_thuong_mai"] == "da_xac_nhan"
                assert don_sau["trang_thai_giu_hang"] == "da_giu_du"
                assert len(_soi_erp_don(r1["ma_don"])["active_sales_orders"]) == 1

    _chay(_chay_test())


def test_c04_lookup_not_found_khong_coi_la_rollback_va_replay_cung_idempotency_key(moi_truong_module):
    """Nhóm C #4: `lookup_idempotency == NOT_FOUND` không coi là rollback, worker phát lại ĐÚNG `idempotency_key` cũ."""

    async def _chay_test() -> None:
        async with _FaultInjectionHttpProxy(
            drop_before_upstream_paths=("confirm_sales_order_atomic",)
        ) as proxy:
            async with _phien_kiem_thu(moi_truong_module, adapter_goc=proxy.base_url) as (pool, drop_adapter):
                async with pool.acquire() as conn:
                    ctx = await _dung_boi_canh_hoi_thoai(conn)
                    bg = await _tao_va_xac_nhan_quote(
                        conn,
                        drop_adapter,
                        conv_id=ctx["conv_a"],
                        nv=ctx["nv_a"],
                        items=[{"item_code": moi_truong_module["sku_a"], "qty": 1}],
                    )

                idem_goc = f"{RUN_TAG}-c04-notfound-replay"
                kq_unk = await duyet_va_xac_nhan_don(
                    quote_token=bg["quote_token"],
                    idempotency_key=idem_goc,
                    khach_ten="Chị Mai",
                    khach_sdt="0901234567",
                    khach_dia_chi=ctx["dia_chi_chuan"],
                    caller_type="staff",
                    nguoi_thuc_hien=ctx["nv_a"],
                    adapter=drop_adapter,
                )
                assert kq_unk["http_status"] == 202
                assert _soi_erp_don(kq_unk["ma_don"])["sales_orders"] == []

                async with _dung_adapter() as clean_adapter:
                    lk = await clean_adapter.lookup_idempotency(idem_goc)
                    assert lk["found"] is False and lk["status"] == "NOT_FOUND"
                    assert lk["rollback_confirmed"] is False
                    assert lk["safe_to_generate_new_key"] is False

                    async with pool.acquire() as conn:
                        await conn.execute(
                            "UPDATE commerce_commands SET next_retry_at = now() - interval '1 second' WHERE id = $1::uuid",
                            kq_unk["command_id"],
                        )

                    tk_rec = await chay_mot_luot_doi_soat(
                        worker_id="w-c04",
                        only_command_id=kq_unk["command_id"],
                        adapter=clean_adapter,
                    )
                    assert tk_rec["succeeded"] == 1
                    assert tk_rec["results"][0]["outcome"] == "recovered_from_replay"

                async with pool.acquire() as conn:
                    cmd_sau = await conn.fetchrow("SELECT * FROM commerce_commands WHERE id = $1::uuid", kq_unk["command_id"])
                    assert cmd_sau["idempotency_key"] == idem_goc
                    assert cmd_sau["last_lookup_status"] == "NOT_FOUND"
                    assert cmd_sau["status"] == "succeeded"
                assert len(_soi_erp_don(kq_unk["ma_don"])["active_sales_orders"]) == 1

    _chay(_chay_test())


def test_c05_backend_gian_doan_ngay_sau_pg_tx1_dispatched_duoc_worker_khoi_phuc(moi_truong_module):
    """Nhóm C #5: Tiến trình dừng ngay sau khi ghi `commerce_commands` (`dispatched`) trước lúc gọi HTTP -> worker khôi phục đủ."""

    async def _chay_test() -> None:
        class _MoPhongSapTienTrinh(BaseException):
            pass

        async with _phien_kiem_thu(moi_truong_module) as (pool, adapter):
            async with pool.acquire() as conn:
                ctx = await _dung_boi_canh_hoi_thoai(conn)
                bg = await _tao_va_xac_nhan_quote(
                    conn, adapter, conv_id=ctx["conv_a"], nv=ctx["nv_a"], items=[{"item_code": moi_truong_module["sku_a"], "qty": 1}]
                )

            cmd_captured: dict[str, Any] = {}

            async def _sap_truoc_http(cmd: dict[str, Any]) -> None:
                cmd_captured.update(cmd)
                raise _MoPhongSapTienTrinh("dừng ngay sau PG TX 1")

            with pytest.raises(_MoPhongSapTienTrinh):
                await duyet_va_xac_nhan_don(
                    quote_token=bg["quote_token"],
                    idempotency_key=f"{RUN_TAG}-c05-crash-tx1",
                    khach_ten="Chị Mai",
                    khach_sdt="0901234567",
                    khach_dia_chi=ctx["dia_chi_chuan"],
                    caller_type="staff",
                    nguoi_thuc_hien=ctx["nv_a"],
                    adapter=adapter,
                    _truoc_khi_goi_erp=_sap_truoc_http,
                )

            assert cmd_captured["status"] == "dispatched"
            # Hết hạn lease inline của tiến trình vừa sập để worker nhận bàn giao
            async with pool.acquire() as conn:
                await conn.execute(
                    "UPDATE commerce_commands SET lease_expires_at = now() - interval '1 second' WHERE id = $1",
                    cmd_captured["id"],
                )

            tk = await chay_mot_luot_doi_soat(
                worker_id="w-c05",
                only_command_id=cmd_captured["id"],
                adapter=adapter,
            )
            assert tk["succeeded"] == 1
            assert tk["results"][0]["outcome"] == "recovered_from_replay"
            assert len(_soi_erp_don(cmd_captured["cskh_order_id"])["active_sales_orders"]) == 1

    _chay(_chay_test())


def test_c06_backend_gian_doan_sau_erp_commit_truoc_pg_tx2_projection(moi_truong_module):
    """Nhóm C #6: Tiến trình dừng sau khi ERPNext đã commit nhưng trước PG TX 2 -> worker khôi phục projection, 0 đơn đôi."""

    async def _chay_test() -> None:
        class _SapTruocProjection(BaseException):
            pass

        async with _phien_kiem_thu(moi_truong_module) as (pool, adapter):
            async with pool.acquire() as conn:
                ctx = await _dung_boi_canh_hoi_thoai(conn)
                bg = await _tao_va_xac_nhan_quote(
                    conn, adapter, conv_id=ctx["conv_a"], nv=ctx["nv_a"], items=[{"item_code": moi_truong_module["sku_a"], "qty": 1}]
                )

            captured: dict[str, Any] = {}

            async def _sap_truoc_tx2(cmd: dict[str, Any], erp_resp: dict[str, Any]) -> None:
                captured["cmd"] = cmd
                captured["erp_resp"] = erp_resp
                raise _SapTruocProjection("dừng trước PG TX 2")

            with pytest.raises(_SapTruocProjection):
                await duyet_va_xac_nhan_don(
                    quote_token=bg["quote_token"],
                    idempotency_key=f"{RUN_TAG}-c06-crash-tx2",
                    khach_ten="Chị Mai",
                    khach_sdt="0901234567",
                    khach_dia_chi=ctx["dia_chi_chuan"],
                    caller_type="staff",
                    nguoi_thuc_hien=ctx["nv_a"],
                    adapter=adapter,
                    _sau_khi_erp_commit_truoc_projection=_sap_truoc_tx2,
                )

            cmd_id = captured["cmd"]["id"]
            async with pool.acquire() as conn:
                don_giua = await conn.fetchrow("SELECT * FROM orders WHERE id = $1", captured["cmd"]["order_id"])
                assert don_giua["erp_ma_don"] is None
                await conn.execute(
                    "UPDATE commerce_commands SET lease_expires_at = now() - interval '1 second' WHERE id = $1",
                    cmd_id,
                )

            tk = await chay_mot_luot_doi_soat(worker_id="w-c06", only_command_id=cmd_id, adapter=adapter)
            assert tk["succeeded"] == 1
            assert tk["results"][0]["outcome"] == "recovered_from_lookup"
            assert tk["results"][0]["erp_doc_name"] == captured["erp_resp"]["sales_order"]
            assert len(_soi_erp_don(captured["cmd"]["cskh_order_id"])["sales_orders"]) == 1

    _chay(_chay_test())


def test_c07_hai_tien_trinh_os_worker_doc_lap_dua_claim_khong_thuc_thi_trung(moi_truong_module):
    """Nhóm C #7: 2 tiến trình OS độc lập (`subprocess`) cùng chạy `claim_lenh_can_doi_soat` tại 1 mốc -> đúng 1 thắng claim."""

    async def _chay_test() -> None:
        async with _FaultInjectionHttpProxy(
            drop_before_upstream_paths=("confirm_sales_order_atomic",)
        ) as proxy:
            async with _phien_kiem_thu(moi_truong_module, adapter_goc=proxy.base_url) as (pool, drop_adapter):
                async with pool.acquire() as conn:
                    ctx = await _dung_boi_canh_hoi_thoai(conn)
                    bg = await _tao_va_xac_nhan_quote(
                        conn,
                        drop_adapter,
                        conv_id=ctx["conv_a"],
                        nv=ctx["nv_a"],
                        items=[{"item_code": moi_truong_module["sku_a"], "qty": 1}],
                    )
                kq_unk = await duyet_va_xac_nhan_don(
                    quote_token=bg["quote_token"],
                    idempotency_key=f"{RUN_TAG}-c07-2proc",
                    khach_ten="Chị Mai",
                    khach_sdt="0901234567",
                    khach_dia_chi=ctx["dia_chi_chuan"],
                    caller_type="staff",
                    nguoi_thuc_hien=ctx["nv_a"],
                    adapter=drop_adapter,
                )
                cmd_id = kq_unk["command_id"]
                async with pool.acquire() as conn:
                    await conn.execute(
                        "UPDATE commerce_commands SET next_retry_at = now() - interval '1 second', lease_expires_at = NULL WHERE id = $1::uuid",
                        cmd_id,
                    )

        worker_code = "\n".join(
            [
                "import asyncio, asyncpg, json, os, sys, time",
                f"sys.path.insert(0, {str(ROOT)!r})",
                "os.environ.setdefault('GCP_PROJECT_ID', 'test')",
                "from agent import db",
                "from agent.commerce.reconcile_worker import claim_lenh_can_doi_soat",
                "db_url = sys.argv[1]; wid = sys.argv[2]; cid = sys.argv[3]; t0 = float(sys.argv[4])",
                "async def _codec(c):",
                "    await c.set_type_codec('jsonb', encoder=json.dumps, decoder=json.loads, schema='pg_catalog')",
                "async def main():",
                "    pool = await asyncpg.create_pool(db_url, min_size=1, max_size=2, init=_codec)",
                "    db._pool = pool",
                "    try:",
                "        while time.time() < t0:",
                "            await asyncio.sleep(0.002)",
                "        rows = await claim_lenh_can_doi_soat(worker_id=wid, only_command_id=cid, lease_seconds=60)",
                "        print(json.dumps({'wid': wid, 'claimed': len(rows), 'fencing': rows[0]['fencing_token'] if rows else None}))",
                "    finally:",
                "        db._pool = None",
                "        await pool.close()",
                "asyncio.run(main())",
            ]
        )
        start_at = time.time() + 0.6
        p1 = subprocess.Popen(
            [sys.executable, "-c", worker_code, moi_truong_module["db_url"], "subproc-w1", cmd_id, str(start_at)],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        p2 = subprocess.Popen(
            [sys.executable, "-c", worker_code, moi_truong_module["db_url"], "subproc-w2", cmd_id, str(start_at)],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        out1, err1 = p1.communicate(timeout=20)
        out2, err2 = p2.communicate(timeout=20)
        assert p1.returncode == 0, err1
        assert p2.returncode == 0, err2
        r1 = json.loads(out1.strip().splitlines()[-1])
        r2 = json.loads(out2.strip().splitlines()[-1])
        assert sorted([r1["claimed"], r2["claimed"]]) == [0, 1]

        # Hoàn tất thực thi cho worker thắng claim -> đúng 1 Sales Order
        async with _phien_kiem_thu(moi_truong_module) as (pool, clean_adapter):
            async with pool.acquire() as conn:
                cmd_claimed = await conn.fetchrow("SELECT * FROM commerce_commands WHERE id = $1::uuid", cmd_id)
                assert int(cmd_claimed["fencing_token"]) == 2
            kq_exec = await thuc_thi_doi_soat_lenh_da_claim(
                dict(cmd_claimed),
                worker_id=str(cmd_claimed["lease_owner"]),
                adapter=clean_adapter,
            )
            assert kq_exec["status"] == "succeeded"
            assert len(_soi_erp_don(kq_unk["ma_don"])["active_sales_orders"]) == 1

    _chay(_chay_test())


def test_c08_worker_het_lease_quay_ve_muon_bi_fencing_token_chan_khong_ghi_de(moi_truong_module):
    """Nhóm C #8: Worker 1 hết lease quay về muộn sau khi Worker 2 đã hoàn tất -> bị `fencing_token` chặn sạch."""

    async def _chay_test() -> None:
        async with _FaultInjectionHttpProxy(
            drop_before_upstream_paths=("confirm_sales_order_atomic",)
        ) as proxy:
            async with _phien_kiem_thu(moi_truong_module, adapter_goc=proxy.base_url) as (pool, drop_adapter):
                async with pool.acquire() as conn:
                    ctx = await _dung_boi_canh_hoi_thoai(conn)
                    bg = await _tao_va_xac_nhan_quote(
                        conn,
                        drop_adapter,
                        conv_id=ctx["conv_a"],
                        nv=ctx["nv_a"],
                        items=[{"item_code": moi_truong_module["sku_a"], "qty": 1}],
                    )
                kq_unk = await duyet_va_xac_nhan_don(
                    quote_token=bg["quote_token"],
                    idempotency_key=f"{RUN_TAG}-c08-fence",
                    khach_ten="Chị Mai",
                    khach_sdt="0901234567",
                    khach_dia_chi=ctx["dia_chi_chuan"],
                    caller_type="staff",
                    nguoi_thuc_hien=ctx["nv_a"],
                    adapter=drop_adapter,
                )
                cmd_id = kq_unk["command_id"]

        async with _phien_kiem_thu(moi_truong_module) as (pool, clean_adapter):
            async with pool.acquire() as conn:
                await conn.execute(
                    "UPDATE commerce_commands SET next_retry_at = now() - interval '1 second' WHERE id = $1::uuid",
                    cmd_id,
                )
            # Worker 1 claim với lease ngắn 1s (`fencing_token == 2`), rồi bị treo
            w1_claims = await claim_lenh_can_doi_soat(
                worker_id="worker-1-cham", only_command_id=cmd_id, lease_seconds=1.0
            )
            assert len(w1_claims) == 1 and int(w1_claims[0]["fencing_token"]) == 2

            await asyncio.sleep(1.15)

            # Worker 2 claim sau khi lease hết hạn (`fencing_token == 3`) và hoàn tất lệnh
            tk_w2 = await chay_mot_luot_doi_soat(
                worker_id="worker-2-nhanh", only_command_id=cmd_id, adapter=clean_adapter
            )
            assert tk_w2["succeeded"] == 1

            # Worker 1 tỉnh dậy muộn với `fencing_token=2` cũ -> bị chặn hoàn toàn!
            kq_w1_muon = await thuc_thi_doi_soat_lenh_da_claim(
                w1_claims[0],
                worker_id="worker-1-cham",
                adapter=clean_adapter,
            )
            assert kq_w1_muon["outcome"] == "fenced"
            assert kq_w1_muon["expected_fencing_token"] == 2
            assert kq_w1_muon["current_fencing_token"] == 3

            async with pool.acquire() as conn:
                so_su_kien_fence = await conn.fetchval(
                    "SELECT count(*) FROM events WHERE kind = 'commerce.reconcile.fenced_stale_worker' AND ref_id = $1::uuid",
                    kq_unk["order_id"],
                )
                assert so_su_kien_fence >= 1
            assert len(_soi_erp_don(kq_unk["ma_don"])["sales_orders"]) == 1

    _chay(_chay_test())


def test_c09_doi_soat_khoi_phuc_dung_1_sales_order_va_1_delivery_note_khi_sua_va_ban_giao_timeout(moi_truong_module):
    """Nhóm C #9: Đối soát khôi phục đúng 1 `Sales Order` (khi sửa rớt TCP) và đúng 1 `Delivery Note` (khi bàn giao rớt TCP)."""

    async def _chay_test() -> None:
        async with _FaultInjectionHttpProxy(
            drop_after_upstream_paths=("amend_sales_order_atomic", "deliver_order_atomic")
        ) as proxy:
            async with _phien_kiem_thu(moi_truong_module, adapter_goc=proxy.base_url) as (pool, flaky_adapter):
                async with pool.acquire() as conn:
                    ctx = await _dung_boi_canh_hoi_thoai(conn)
                    q1 = await _tao_va_xac_nhan_quote(
                        conn,
                        flaky_adapter,
                        conv_id=ctx["conv_a"],
                        nv=ctx["nv_a"],
                        items=[{"item_code": moi_truong_module["sku_a"], "qty": 1}],
                    )
                r1 = await duyet_va_xac_nhan_don(
                    quote_token=q1["quote_token"],
                    khach_ten="Chị Mai",
                    khach_sdt="0901234567",
                    khach_dia_chi=ctx["dia_chi_chuan"],
                    caller_type="staff",
                    nguoi_thuc_hien=ctx["nv_a"],
                    adapter=flaky_adapter,
                )
                oid = r1["order_id"]

                # Sửa đơn bị rớt TCP sau khi ERPNext đã commit
                am_unk = await sua_don_truoc_ban_giao(
                    order_id=oid,
                    expected_revision=1,
                    mode="shipping_info",
                    receiver_info={
                        "receiver_name": "Chị Mai C09",
                        "receiver_phone": "0901234567",
                        "shipping_address": ctx["dia_chi_chuan"],
                    },
                    caller_type="staff",
                    nguoi_thuc_hien=ctx["nv_a"],
                    adapter=flaky_adapter,
                )
                assert am_unk["http_status"] == 202
                async with pool.acquire() as conn:
                    await conn.execute(
                        "UPDATE commerce_commands SET next_retry_at = now() - interval '1 second' WHERE id = $1::uuid",
                        am_unk["command_id"],
                    )
                async with _dung_adapter() as clean_adapter:
                    tk_am = await chay_mot_luot_doi_soat(
                        worker_id="w-c09-am", only_command_id=am_unk["command_id"], adapter=clean_adapter
                    )
                    assert tk_am["succeeded"] == 1

                # Bàn giao xuất kho bị rớt TCP sau khi ERPNext đã commit Delivery Note
                dlv_unk = await ban_giao_xuat_kho(
                    order_id=oid,
                    expected_revision=2,
                    bang_chung_ban_giao={"handoff_source": "staff_handover_scan", "handoff_ref": "SCAN-C09"},
                    caller_type="staff",
                    nguoi_thuc_hien=ctx["nv_a"],
                    adapter=flaky_adapter,
                )
                assert dlv_unk["http_status"] == 202
                async with pool.acquire() as conn:
                    don_dang_cho = await conn.fetchrow("SELECT * FROM orders WHERE id = $1::uuid", oid)
                    assert don_dang_cho["trang_thai_giu_hang"] == "cho_xuat_kho_ban_giao"
                    await conn.execute(
                        "UPDATE commerce_commands SET next_retry_at = now() - interval '1 second' WHERE id = $1::uuid",
                        dlv_unk["command_id"],
                    )
                async with _dung_adapter() as clean_adapter:
                    tk_dlv = await chay_mot_luot_doi_soat(
                        worker_id="w-c09-dlv", only_command_id=dlv_unk["command_id"], adapter=clean_adapter
                    )
                    assert tk_dlv["succeeded"] == 1

                erp_db = _soi_erp_don(r1["ma_don"])
                assert len(erp_db["active_sales_orders"]) == 1
                assert len(erp_db["delivery_notes"]) == 1

    _chay(_chay_test())


def test_c10_vuot_max_attempts_chuyen_manual_required_va_canh_bao_noi_bo(moi_truong_module):
    """Nhóm C #10: Đối soát thất bại tạm thời chạm `max_attempts` chuyển `manual_required` + `can_xu_ly_thu_cong`."""

    async def _chay_test() -> None:
        async with _FaultInjectionHttpProxy(
            return_503_paths=("confirm_sales_order_atomic", "lookup_idempotency")
        ) as proxy_503:
            async with _phien_kiem_thu(moi_truong_module) as (pool, clean_adapter):
                async with pool.acquire() as conn:
                    ctx = await _dung_boi_canh_hoi_thoai(conn)
                    bg = await _tao_va_xac_nhan_quote(
                        conn,
                        clean_adapter,
                        conv_id=ctx["conv_a"],
                        nv=ctx["nv_a"],
                        items=[{"item_code": moi_truong_module["sku_a"], "qty": 1}],
                    )

                async with _dung_adapter(goc=proxy_503.base_url) as adapter_503:
                    kq_unk = await duyet_va_xac_nhan_don(
                        quote_token=bg["quote_token"],
                        idempotency_key=f"{RUN_TAG}-c10-manual",
                        khach_ten="Chị Mai",
                        khach_sdt="0901234567",
                        khach_dia_chi=ctx["dia_chi_chuan"],
                        max_attempts=2,
                        caller_type="staff",
                        nguoi_thuc_hien=ctx["nv_a"],
                        adapter=adapter_503,
                    )
                    assert kq_unk["http_status"] == 202
                    cmd_id = kq_unk["command_id"]

                    # Lần thử 1/2 -> retry_scheduled
                    async with pool.acquire() as conn:
                        await conn.execute(
                            "UPDATE commerce_commands SET next_retry_at = now() - interval '1 second' WHERE id = $1::uuid",
                            cmd_id,
                        )
                    tk1 = await chay_mot_luot_doi_soat(
                        worker_id="w-c10", only_command_id=cmd_id, adapter=adapter_503, base_backoff_seconds=0.05
                    )
                    assert tk1["retry_scheduled"] == 1

                    # Lần thử 2/2 -> chạm trần max_attempts -> manual_required!
                    async with pool.acquire() as conn:
                        await conn.execute(
                            "UPDATE commerce_commands SET next_retry_at = now() - interval '1 second' WHERE id = $1::uuid",
                            cmd_id,
                        )
                    tk2 = await chay_mot_luot_doi_soat(
                        worker_id="w-c10", only_command_id=cmd_id, adapter=adapter_503, base_backoff_seconds=0.05
                    )
                    assert tk2["manual_required"] == 1

                    # Lần quét kế tiếp KHÔNG tự động claim lại lệnh manual_required
                    tk3 = await chay_mot_luot_doi_soat(
                        worker_id="w-c10", only_command_id=cmd_id, adapter=adapter_503
                    )
                    assert tk3["claimed"] == 0

                    async with pool.acquire() as conn:
                        cmd_m = await conn.fetchrow("SELECT * FROM commerce_commands WHERE id = $1::uuid", cmd_id)
                        don_m = await conn.fetchrow("SELECT * FROM orders WHERE id = $1::uuid", kq_unk["order_id"])
                        assert cmd_m["status"] == "manual_required"
                        assert don_m["trang_thai_dong_bo"] == "can_xu_ly_thu_cong"

    _chay(_chay_test())


def test_c11_projection_khong_ghi_de_nguoc_khi_orders_da_o_revision_moi_hon(moi_truong_module):
    """Nhóm C #11: Lệnh có `incoming_revision` thấp hơn `orders.erp_order_revision` không bao giờ làm lùi projection."""

    async def _chay_test() -> None:
        async with _phien_kiem_thu(moi_truong_module) as (pool, adapter):
            async with pool.acquire() as conn:
                ctx = await _dung_boi_canh_hoi_thoai(conn)
                q1 = await _tao_va_xac_nhan_quote(
                    conn, adapter, conv_id=ctx["conv_a"], nv=ctx["nv_a"], items=[{"item_code": moi_truong_module["sku_a"], "qty": 1}]
                )
                r1 = await duyet_va_xac_nhan_don(
                    quote_token=q1["quote_token"],
                    khach_ten="Chị Mai",
                    khach_sdt="0901234567",
                    khach_dia_chi=ctx["dia_chi_chuan"],
                    caller_type="staff",
                    nguoi_thuc_hien=ctx["nv_a"],
                    adapter=adapter,
                )
                oid = UUID(r1["order_id"])
                r2 = await sua_don_truoc_ban_giao(
                    order_id=oid,
                    expected_revision=1,
                    mode="shipping_info",
                    receiver_info={
                        "receiver_name": "Tên Mới Nhất Ở Rev 2",
                        "receiver_phone": "0901234567",
                        "shipping_address": ctx["dia_chi_chuan"],
                    },
                    caller_type="staff",
                    nguoi_thuc_hien=ctx["nv_a"],
                    adapter=adapter,
                )
                assert r2["erp_order_revision"] == 2

                # Dựng một lệnh cũ có revision=1 đến muộn và gọi `ap_dung_ket_qua_lenh_da_xac_thuc`
                cmd_stale_id = uuid4()
                await conn.execute(
                    """
                    INSERT INTO commerce_commands (
                        id, command_type, order_id, cskh_order_id, idempotency_key,
                        canonical_payload, request_hash, expected_revision,
                        status, fencing_token, actor, actor_type, send_notification
                    ) VALUES ($1,'amend_order',$2,$3,$4,'{}'::jsonb,$5,0,'pending_reconcile',5,'w-stale','worker',false)
                    """,
                    cmd_stale_id,
                    oid,
                    r1["ma_don"],
                    f"{RUN_TAG}-c11-stale-cmd",
                    "a" * 64,
                )

            async with _giao_dich_pg_ngan() as conn_tx:
                kq_guard = await ap_dung_ket_qua_lenh_da_xac_thuc(
                    conn_tx,
                    cmd_id=cmd_stale_id,
                    erp_resp={"sales_order": r1["erp_ma_don"], "revision": 1, "branch": "shipping_info"},
                    expected_fencing_token=5,
                )
            assert kq_guard["revision_guarded_noop"] is True
            assert kq_guard["current_revision"] == 2

            async with pool.acquire() as conn:
                don_hien = await conn.fetchrow("SELECT * FROM orders WHERE id = $1", oid)
                assert int(don_hien["erp_order_revision"]) == 2
                assert don_hien["khach_ten"] == "Tên Mới Nhất Ở Rev 2"

    _chay(_chay_test())


def test_c12_khong_giu_ket_noi_pg_idle_in_transaction_khi_cho_http_erpnext(moi_truong_module):
    """Nhóm C #12: Đo trực tiếp `pg_stat_activity` ngay giữa lúc chờ HTTP sang ERPNext -> `0` `idle in transaction` (`D-02`)."""

    async def _chay_test() -> None:
        quan_sat: dict[str, Any] = {"checked": False, "idle_in_tx": -1, "task_tx_depth": -1}
        pool_ref: list[asyncpg.Pool] = []

        async def _soi_pg_giua_http(_path: str) -> None:
            quan_sat["task_tx_depth"] = so_giao_dich_pg_dang_mo_trong_task()
            async with pool_ref[0].acquire() as conn_obs:
                idle_cnt = await conn_obs.fetchval(
                    """
                    SELECT count(*)
                    FROM pg_stat_activity
                    WHERE datname = current_database()
                      AND pid <> pg_backend_pid()
                      AND state LIKE 'idle in transaction%'
                    """
                )
                quan_sat["idle_in_tx"] = int(idle_cnt or 0)
                quan_sat["checked"] = True

        async with _FaultInjectionHttpProxy(
            delay_seconds=0.25,
            delay_paths=("confirm_sales_order_atomic",),
            on_inflight=_soi_pg_giua_http,
        ) as slow_proxy:
            async with _phien_kiem_thu(moi_truong_module, adapter_goc=slow_proxy.base_url) as (pool, slow_adapter):
                pool_ref.append(pool)
                async with pool.acquire() as conn:
                    ctx = await _dung_boi_canh_hoi_thoai(conn)
                    bg = await _tao_va_xac_nhan_quote(
                        conn,
                        slow_adapter,
                        conv_id=ctx["conv_a"],
                        nv=ctx["nv_a"],
                        items=[{"item_code": moi_truong_module["sku_a"], "qty": 1}],
                    )
                kq = await duyet_va_xac_nhan_don(
                    quote_token=bg["quote_token"],
                    khach_ten="Chị Mai",
                    khach_sdt="0901234567",
                    khach_dia_chi=ctx["dia_chi_chuan"],
                    caller_type="staff",
                    nguoi_thuc_hien=ctx["nv_a"],
                    adapter=slow_adapter,
                )
                assert kq["ok"] is True
                assert quan_sat["checked"] is True
                assert quan_sat["task_tx_depth"] == 0
                assert quan_sat["idle_in_tx"] == 0

    _chay(_chay_test())


# ==============================================================================
# NHÓM D — Bảo mật RBAC, Phạm vi Kênh, Outbox DH-29 & Đối soát Voucher (`PG0-07`)
# ==============================================================================


def test_d01_nhan_vien_thieu_quyen_bi_chan_403_tren_duyet_sua_ban_giao(moi_truong_module):
    """Nhóm D #1: Nhân viên chỉ có `don.doc` bị từ chối `403` khi duyệt đơn, sửa đơn hoặc bàn giao xuất kho."""

    async def _chay_test() -> None:
        async with _phien_kiem_thu(moi_truong_module) as (pool, adapter):
            async with pool.acquire() as conn:
                ctx = await _dung_boi_canh_hoi_thoai(conn)
                bg = await _tao_va_xac_nhan_quote(
                    conn, adapter, conv_id=ctx["conv_a"], nv=ctx["nv_a"], items=[{"item_code": moi_truong_module["sku_a"], "qty": 1}]
                )
                req = await tao_order_request_cho_duyet(
                    quote_token=bg["quote_token"],
                    khach_ten="Chị Mai",
                    khach_sdt="0901234567",
                    khach_dia_chi=ctx["dia_chi_chuan"],
                    conversation_id=ctx["conv_a"],
                    caller_type="staff",
                    nguoi_thuc_hien=ctx["nv_a"],
                )
                oid = req["order_id"]

                with pytest.raises(LoiNghiepVuThuongMai) as e_duyet:
                    await duyet_va_xac_nhan_don(
                        order_id=oid, caller_type="staff", nguoi_thuc_hien=ctx["nv_chi_doc"], adapter=adapter
                    )
                assert e_duyet.value.ma_http == 403

                await duyet_va_xac_nhan_don(
                    order_id=oid, caller_type="staff", nguoi_thuc_hien=ctx["nv_a"], adapter=adapter
                )

                with pytest.raises(LoiNghiepVuThuongMai) as e_sua:
                    await sua_don_truoc_ban_giao(
                        order_id=oid,
                        expected_revision=1,
                        mode="shipping_info",
                        receiver_info={
                            "receiver_name": "Chị Mai",
                            "receiver_phone": "0901234567",
                            "shipping_address": ctx["dia_chi_chuan"],
                        },
                        caller_type="staff",
                        nguoi_thuc_hien=ctx["nv_chi_doc"],
                        adapter=adapter,
                    )
                assert e_sua.value.ma_http == 403

                with pytest.raises(LoiNghiepVuThuongMai) as e_bg:
                    await ban_giao_xuat_kho(
                        order_id=oid,
                        expected_revision=1,
                        bang_chung_ban_giao={"handoff_source": "staff_handover_scan", "handoff_ref": "SCAN-403"},
                        caller_type="staff",
                        nguoi_thuc_hien=ctx["nv_chi_doc"],
                        adapter=adapter,
                    )
                assert e_bg.value.ma_http == 403

    _chay(_chay_test())


def test_d02_chan_thao_tac_cheo_kenh_account_memberships_va_cheo_hoi_thoai_ai(moi_truong_module):
    """Nhóm D #2: Nhân viên kênh B không thao tác được đơn kênh A (`404`); AI hội thoại B bị chặn thao tác đơn hội thoại A (`404`)."""

    async def _chay_test() -> None:
        async with _phien_kiem_thu(moi_truong_module) as (pool, adapter):
            async with pool.acquire() as conn:
                ctx = await _dung_boi_canh_hoi_thoai(conn)
                bg = await _tao_va_xac_nhan_quote(
                    conn, adapter, conv_id=ctx["conv_a"], nv=ctx["nv_a"], items=[{"item_code": moi_truong_module["sku_a"], "qty": 1}]
                )
                r1 = await duyet_va_xac_nhan_don(
                    quote_token=bg["quote_token"],
                    khach_ten="Chị Mai",
                    khach_sdt="0901234567",
                    khach_dia_chi=ctx["dia_chi_chuan"],
                    caller_type="staff",
                    nguoi_thuc_hien=ctx["nv_a"],
                    adapter=adapter,
                )
                oid = r1["order_id"]

                # Nhân viên thuộc kênh B (không có hoi_thoai.xem_tat_ca) cố xem/sửa đơn kênh A -> 404
                with pytest.raises(LoiNghiepVuThuongMai) as exc_nvb:
                    await truy_vet_lich_su_phien_ban_don(oid, caller_type="staff", nguoi_thuc_hien=ctx["nv_b"])
                assert exc_nvb.value.ma_http == 404
                assert exc_nvb.value.ma_loi == "OUT_OF_ORDER_SCOPE"

                # AI từ hội thoại B cố truy vết đơn của hội thoại A -> 404
                with pytest.raises(LoiNghiepVuThuongMai) as exc_ai:
                    await truy_vet_lich_su_phien_ban_don(
                        oid, caller_type="ai_tool", conversation_id=ctx["conv_b"]
                    )
                assert exc_ai.value.ma_http == 404
                assert exc_ai.value.ma_loi == "CROSS_CONVERSATION_ORDER_BLOCKED"

    _chay(_chay_test())


def test_d03_khong_nang_quyen_ai_vuot_wp_cm_02(moi_truong_module):
    """Nhóm D #3: Cấm AI phê duyệt đơn chờ duyệt, cấm AI tự chốt vượt ngưỡng, cấm AI sửa đơn trực tiếp & cấm AI xuất kho."""

    async def _chay_test() -> None:
        async with _phien_kiem_thu(moi_truong_module) as (pool, adapter):
            async with pool.acquire() as conn:
                ctx = await _dung_boi_canh_hoi_thoai(conn)
                bg = await _tao_va_xac_nhan_quote(
                    conn,
                    adapter,
                    conv_id=ctx["conv_a"],
                    nv=ctx["nv_a"],
                    items=[{"item_code": moi_truong_module["sku_a"], "qty": 8}],  # 8 * 150k = 1.200.000đ >= ngưỡng 1tr
                )
                req = await tao_order_request_cho_duyet(
                    quote_token=bg["quote_token"],
                    khach_ten="Chị Mai",
                    khach_sdt="0901234567",
                    khach_dia_chi=ctx["dia_chi_chuan"],
                    conversation_id=ctx["conv_a"],
                    caller_type="ai_tool",
                )
                oid = req["order_id"]

                # 1. AI cố phê duyệt đơn chờ duyệt -> 403
                with pytest.raises(LoiNghiepVuThuongMai) as e1:
                    await duyet_va_xac_nhan_don(
                        order_id=oid, conversation_id=ctx["conv_a"], caller_type="ai_tool", adapter=adapter
                    )
                assert e1.value.ma_http == 403 and e1.value.ma_loi == "AI_CANNOT_APPROVE_PENDING_ORDER"

                # 2. Dù bật `tao_don` sang `tu_dong`, đơn >= ngưỡng 1.000.000đ vẫn bị chặn tự chốt -> 403
                from agent import runtime

                await runtime.luu({"enabled": True, "mode": "auto"}, boi="qt")
                await uy_quyen.luu_chinh_sach("tao_don", "tu_dong", nguong_vnd=1_000_000, boi="qt")
                try:
                    bg_cao = await tao_bao_gia_song(
                        items=[{"item_code": moi_truong_module["sku_a"], "qty": 8}],
                        conversation_id=ctx["conv_a"],
                        caller_type="ai_tool",
                        adapter=adapter,
                    )
                    msg_cao = await _them_tin_khach(conn, ctx["conv_a"], "Chốt đơn 8 chai")
                    await gan_bang_chung_xac_nhan_khach(
                        quote_token=bg_cao["quote_token"],
                        confirmation_message_id=msg_cao,
                        conversation_id=ctx["conv_a"],
                        caller_type="ai_tool",
                    )
                    with pytest.raises(LoiNghiepVuThuongMai) as e2:
                        await duyet_va_xac_nhan_don(
                            quote_token=bg_cao["quote_token"],
                            khach_ten="Chị Mai",
                            khach_sdt="0901234567",
                            khach_dia_chi=ctx["dia_chi_chuan"],
                            conversation_id=ctx["conv_a"],
                            caller_type="ai_tool",
                            adapter=adapter,
                        )
                    assert e2.value.ma_http == 403 and e2.value.ma_loi == "AI_ORDER_EXCEEDS_AUTO_THRESHOLD"
                finally:
                    await uy_quyen.luu_chinh_sach("tao_don", "co_phe_duyet", nguong_vnd=1_000_000, boi="qt")
                    await runtime.luu({"enabled": True, "mode": "assist"}, boi="qt")

                # Duyệt đơn bằng nhân viên để kiểm tra chặn AI sửa & bàn giao xuất kho
                await duyet_va_xac_nhan_don(
                    order_id=oid, caller_type="staff", nguoi_thuc_hien=ctx["nv_a"], adapter=adapter
                )
                with pytest.raises(LoiNghiepVuThuongMai) as e3:
                    await sua_don_truoc_ban_giao(
                        order_id=oid,
                        expected_revision=1,
                        mode="shipping_info",
                        receiver_info={
                            "receiver_name": "Chị Mai",
                            "receiver_phone": "0901234567",
                            "shipping_address": ctx["dia_chi_chuan"],
                        },
                        conversation_id=ctx["conv_a"],
                        caller_type="ai_tool",
                        adapter=adapter,
                    )
                assert e3.value.ma_http == 403 and e3.value.ma_loi == "AI_AMEND_EXECUTION_DISABLED"

                from agent.api.ai import uy_quyen_ai

                ok_dx_sua, kq_dx_sua, loi_dx_sua, _ = await uy_quyen_ai._thi_hanh(
                    {
                        "id": uuid4(),
                        "hanh_dong": "sua_don",
                        "conversation_id": ctx["conv_a"],
                        "order_id": oid,
                        "tham_so": {"ma_don": "ANY"},
                    },
                    ctx["nv_a"],
                )
                assert ok_dx_sua is False
                assert kq_dx_sua["ma_loi"] == "B1_LEAN_LEGACY_AI_PROPOSAL_BLOCKED"
                assert "WP-CM-10" in str(loi_dx_sua)

                with pytest.raises(LoiNghiepVuThuongMai) as e4:
                    await ban_giao_xuat_kho(
                        order_id=oid,
                        expected_revision=1,
                        bang_chung_ban_giao={"handoff_source": "staff_handover_scan", "handoff_ref": "AI-TRY"},
                        caller_type="ai_tool",
                        adapter=adapter,
                    )
                assert e4.value.ma_http == 403 and e4.value.ma_loi == "AI_HANDOFF_STOCK_OUT_FORBIDDEN"

    _chay(_chay_test())


def test_d04_timeout_tra_chua_ro_ket_qua_va_chan_bao_hoan_tat_gia(moi_truong_module):
    """Nhóm D #4: Timeout trả `chua_ro_ket_qua` (`cho_phep_bao_hoan_tat=False`), lưới `kiem_soat_giao_dich` chặn câu nói dối."""

    async def _chay_test() -> None:
        async with _FaultInjectionHttpProxy(
            drop_before_upstream_paths=("confirm_sales_order_atomic",)
        ) as proxy:
            async with _phien_kiem_thu(moi_truong_module, adapter_goc=proxy.base_url) as (pool, drop_adapter):
                async with pool.acquire() as conn:
                    ctx = await _dung_boi_canh_hoi_thoai(conn)
                    bg = await _tao_va_xac_nhan_quote(
                        conn,
                        drop_adapter,
                        conv_id=ctx["conv_a"],
                        nv=ctx["nv_a"],
                        items=[{"item_code": moi_truong_module["sku_a"], "qty": 1}],
                    )
                kq_unk = await duyet_va_xac_nhan_don(
                    quote_token=bg["quote_token"],
                    khach_ten="Chị Mai",
                    khach_sdt="0901234567",
                    khach_dia_chi=ctx["dia_chi_chuan"],
                    caller_type="staff",
                    nguoi_thuc_hien=ctx["nv_a"],
                    adapter=drop_adapter,
                )
                hd = kq_unk["_hop_dong_giao_dich"]
                assert hd["trang_thai_ket_qua"] == "chua_ro_ket_qua"
                assert hd["cho_phep_bao_hoan_tat"] is False

                kiem = kiem_soat_giao_dich.kiem_tra_bao_thanh_cong_gia(
                    f"Em đã lên đơn thành công mã {kq_unk['ma_don']} cho chị rồi ạ!",
                    [{"ten": "duyet_va_xac_nhan_don", "ket_qua": kq_unk}],
                )
                assert kiem is not None
                assert kiem.ma_luat == "BR-CROSS-06"
                assert kiem.trang_thai_thuc_te == "chua_ro_ket_qua"
                assert "đối soát" in kiem.cau_thay_the.lower()

    _chay(_chay_test())


def test_d05_outbox_dh29_chi_tao_khi_command_succeeded_khong_tao_khi_timeout_hay_rejected(moi_truong_module):
    """Nhóm D #5: `outbox_jobs` (`DH-29`) bằng `0` khi `unknown_timeout`/`rejected` và đúng `1` ngay khi `succeeded`."""

    async def _chay_test() -> None:
        async with _FaultInjectionHttpProxy(
            drop_before_upstream_paths=("confirm_sales_order_atomic",)
        ) as proxy:
            async with _phien_kiem_thu(moi_truong_module, adapter_goc=proxy.base_url) as (pool, drop_adapter):
                async with pool.acquire() as conn:
                    ctx = await _dung_boi_canh_hoi_thoai(conn)
                    bg = await _tao_va_xac_nhan_quote(
                        conn,
                        drop_adapter,
                        conv_id=ctx["conv_a"],
                        nv=ctx["nv_a"],
                        items=[{"item_code": moi_truong_module["sku_a"], "qty": 1}],
                    )
                kq_unk = await duyet_va_xac_nhan_don(
                    quote_token=bg["quote_token"],
                    idempotency_key=f"{RUN_TAG}-d05-dh29",
                    khach_ten="Chị Mai",
                    khach_sdt="0901234567",
                    khach_dia_chi=ctx["dia_chi_chuan"],
                    caller_type="staff",
                    nguoi_thuc_hien=ctx["nv_a"],
                    adapter=drop_adapter,
                )
                async with pool.acquire() as conn:
                    assert await conn.fetchval(
                        "SELECT count(*) FROM outbox_jobs WHERE conversation_id = $1", ctx["conv_a"]
                    ) == 0
                    await conn.execute(
                        "UPDATE commerce_commands SET next_retry_at = now() - interval '1 second' WHERE id = $1::uuid",
                        kq_unk["command_id"],
                    )

                async with _dung_adapter() as clean_adapter:
                    await chay_mot_luot_doi_soat(
                        worker_id="w-d05", only_command_id=kq_unk["command_id"], adapter=clean_adapter
                    )

                async with pool.acquire() as conn:
                    jobs = await conn.fetch(
                        "SELECT * FROM outbox_jobs WHERE conversation_id = $1", ctx["conv_a"]
                    )
                    assert len(jobs) == 1
                    assert jobs[0]["idempotency_key"] == f"dh29:{kq_unk['order_id']}:confirm_order:r1"
                    assert jobs[0]["status"] == "pending"

    _chay(_chay_test())


def test_d06_replay_va_worker_retry_khong_tao_thong_bao_dh29_trung(moi_truong_module):
    """Nhóm D #6: Phát lại cùng `idempotency_key` nhiều lần không sinh thêm `outbox_jobs` hay `messages` trùng."""

    async def _chay_test() -> None:
        async with _phien_kiem_thu(moi_truong_module) as (pool, adapter):
            async with pool.acquire() as conn:
                ctx = await _dung_boi_canh_hoi_thoai(conn)
                bg = await _tao_va_xac_nhan_quote(
                    conn, adapter, conv_id=ctx["conv_a"], nv=ctx["nv_a"], items=[{"item_code": moi_truong_module["sku_a"], "qty": 1}]
                )
                idem = f"{RUN_TAG}-d06-nodup-outbox"
                r1 = await duyet_va_xac_nhan_don(
                    quote_token=bg["quote_token"],
                    idempotency_key=idem,
                    khach_ten="Chị Mai",
                    khach_sdt="0901234567",
                    khach_dia_chi=ctx["dia_chi_chuan"],
                    caller_type="staff",
                    nguoi_thuc_hien=ctx["nv_a"],
                    adapter=adapter,
                )
                for _ in range(3):
                    rp = await duyet_va_xac_nhan_don(
                        quote_token=bg["quote_token"],
                        idempotency_key=idem,
                        khach_ten="Chị Mai",
                        khach_sdt="0901234567",
                        khach_dia_chi=ctx["dia_chi_chuan"],
                        caller_type="staff",
                        nguoi_thuc_hien=ctx["nv_a"],
                        adapter=adapter,
                    )
                    assert rp["idempotent_replay"] is True
                    assert rp["notification_outbox_job_id"] == r1["notification_outbox_job_id"]

                so_jobs = await conn.fetchval(
                    "SELECT count(*) FROM outbox_jobs WHERE conversation_id = $1", ctx["conv_a"]
                )
                so_sys_msgs = await conn.fetchval(
                    "SELECT count(*) FROM messages WHERE conversation_id = $1 AND role = 'system'", ctx["conv_a"]
                )
                assert so_jobs == 1
                assert so_sys_msgs == 1

    _chay(_chay_test())


def test_d07_khong_ghi_ton_kho_hoac_kho_bien_dong_postgresql_trong_toan_bo_vong_doi_b1_lean(moi_truong_module):
    """Nhóm D #7: Trọn vòng đời `quote -> order_request -> confirm -> amend -> deliver` ghi đúng `0` dòng vào `ton_kho`/`kho_bien_dong`."""

    async def _chay_test() -> None:
        async with _phien_kiem_thu(moi_truong_module) as (pool, adapter):
            async with pool.acquire() as conn:
                ctx = await _dung_boi_canh_hoi_thoai(conn)
                ton_rows_0 = await conn.fetchval("SELECT count(*) FROM ton_kho")
                bd_rows_0 = await conn.fetchval("SELECT count(*) FROM kho_bien_dong")

                q1 = await _tao_va_xac_nhan_quote(
                    conn, adapter, conv_id=ctx["conv_a"], nv=ctx["nv_a"], items=[{"item_code": moi_truong_module["sku_a"], "qty": 1}]
                )
                req = await tao_order_request_cho_duyet(
                    quote_token=q1["quote_token"],
                    khach_ten="Chị Mai",
                    khach_sdt="0901234567",
                    khach_dia_chi=ctx["dia_chi_chuan"],
                    conversation_id=ctx["conv_a"],
                    caller_type="staff",
                    nguoi_thuc_hien=ctx["nv_a"],
                )
                r1 = await duyet_va_xac_nhan_don(
                    order_id=req["order_id"], caller_type="staff", nguoi_thuc_hien=ctx["nv_a"], adapter=adapter
                )
                r2 = await sua_don_truoc_ban_giao(
                    order_id=r1["order_id"],
                    expected_revision=1,
                    mode="shipping_info",
                    receiver_info={
                        "receiver_name": "Chị Mai D07",
                        "receiver_phone": "0901234567",
                        "shipping_address": ctx["dia_chi_chuan"],
                    },
                    caller_type="staff",
                    nguoi_thuc_hien=ctx["nv_a"],
                    adapter=adapter,
                )
                await ban_giao_xuat_kho(
                    order_id=r1["order_id"],
                    expected_revision=r2["erp_order_revision"],
                    bang_chung_ban_giao={"handoff_source": "staff_handover_scan", "handoff_ref": "SCAN-D07"},
                    caller_type="staff",
                    nguoi_thuc_hien=ctx["nv_a"],
                    adapter=adapter,
                )

                assert await conn.fetchval("SELECT count(*) FROM ton_kho") == ton_rows_0
                assert await conn.fetchval("SELECT count(*) FROM kho_bien_dong") == bd_rows_0

    _chay(_chay_test())


def test_d08_doi_soat_so_cai_voucher_pg0_07_phat_hien_lech_khong_tu_clamp_va_tach_du_lieu_lich_su(moi_truong_module):
    """Nhóm D #8: `doi_soat_so_cai_voucher` phát hiện lệch `used_count`, không tự clamp, lưu cảnh báo & tách phạm vi lịch sử PoC."""

    async def _chay_test() -> None:
        api = moi_truong_module["api"]
        pol_drift, vc_drift = _tao_voucher_kiemthu(
            api, f"{RUN_TAG}-DRIFT", f"{RUN_TAG}-VCDRIFT", discount_value=15_000, max_total_uses=10
        )

        def _dat_used_count_kiem_thu(policy_code: str, gia_tri: int) -> None:
            _kiem_co_lap_erpnext()
            container_python(
                r"""
import json, os, sys, frappe
inp = json.loads(sys.stdin.read())
os.chdir("/home/frappe/frappe-bench/sites")
frappe.init(site="poc.kiemthu.local"); frappe.connect()
try:
    frappe.db.sql("UPDATE `tabCSKH Promotion Policy` SET used_count = %s WHERE name = %s", (inp["val"], inp["pc"]))
    frappe.db.commit()
    print(json.dumps({"ok": True}))
finally:
    frappe.destroy()
""",
                stdin_obj={"pc": policy_code, "val": int(gia_tri)},
            )

        async with _phien_kiem_thu(moi_truong_module) as (pool, adapter):
            async with pool.acquire() as conn:
                ctx = await _dung_boi_canh_hoi_thoai(conn)
                bg = await _tao_va_xac_nhan_quote(
                    conn,
                    adapter,
                    conv_id=ctx["conv_a"],
                    nv=ctx["nv_a"],
                    items=[{"item_code": moi_truong_module["sku_a"], "qty": 1}],
                    voucher_code=vc_drift,
                )
                await duyet_va_xac_nhan_don(
                    quote_token=bg["quote_token"],
                    khach_ten="Chị Mai",
                    khach_sdt="0901234567",
                    khach_dia_chi=ctx["dia_chi_chuan"],
                    caller_type="staff",
                    nguoi_thuc_hien=ctx["nv_a"],
                    adapter=adapter,
                )

                # Trước khi tiêm lệch -> đối soát sạch 100%
                clean_rep = await doi_soat_so_cai_voucher(policy_prefix=pol_drift, adapter=adapter)
                assert clean_rep["clean_all"] is True
                assert clean_rep["clean_operational"] is True

                # Tiêm lệch bộ đếm trên đúng policy kiểm thử của test này và khôi phục trong finally!
                _dat_used_count_kiem_thu(pol_drift, 4)
                try:
                    drift_rep = await doi_soat_so_cai_voucher(
                        policy_prefix=pol_drift,
                        caller_type="staff",
                        nguoi_thuc_hien=ctx["nv_a"],
                        adapter=adapter,
                    )
                    assert drift_rep["clean_operational"] is False
                    assert drift_rep["auto_clamped"] is False
                    assert len(drift_rep["operational_anomalies"]) == 1
                    anom = drift_rep["operational_anomalies"][0]
                    assert anom["anomaly_type"] == "counter_drift"
                    assert anom["policy_code"] == pol_drift

                    # Xác minh KHÔNG tự động clamp sửa số đếm trên ERPNext!
                    pol_kiem = (await adapter.get_promotion_policy(pol_drift))["policy"]
                    assert int(pol_kiem["used_count"]) == 4

                    # Xác minh cảnh báo đã lưu bền vững vào `voucher_reconciliation_alerts`
                    al_row = await conn.fetchrow(
                        "SELECT * FROM voucher_reconciliation_alerts WHERE alert_key = $1",
                        f"counter_drift:{pol_drift}",
                    )
                    assert al_row is not None
                    assert al_row["status"] == "open"
                    assert al_row["scope_classification"] == "b1_lean_operational"
                finally:
                    _dat_used_count_kiem_thu(pol_drift, 1)

                # Tách minh bạch dữ liệu lịch sử PoC / Gate 0 khỏi sai lệch vận hành B1-Lean
                assert _phan_loai_pham_vi_policy("GATE0-POL-01", None) == "historical_poc_or_test"
                assert _phan_loai_pham_vi_policy("POC-POL-99", None) == "historical_poc_or_test"
                assert _phan_loai_pham_vi_policy(pol_drift, None) == "b1_lean_operational"

    _chay(_chay_test())
