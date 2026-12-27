"""Kiểm thử Playwright E2E toàn diện cho WP-CM-08 Giai đoạn 2/3 — Giao diện Quản lý Kho B1-Lean.

Môi trường chạy cô lập (không chạm CSDL production `marketing_agent` hay ERPNext `:8080`):
- PostgreSQL kiểm thử: `postgresql://agent:agent@127.0.0.1:5433/kiemthu` (`TEST_DATABASE_URL`).
- ERPNext sandbox: `http://127.0.0.1:8081` (`site=poc.kiemthu.local`, bảo vệ bởi `assert_poc_isolation`).

Câu lệnh thực thi:
    RUN_BROWSER_E2E=1 python -m pytest -q tests/integration/security/test_wp_cm_08_kho_e2e_browser.py

Màn Kho B1-Lean chỉ có ở biến thể ERPNext của dashboard (`index-erpnext.html` + `app-erpnext.js`);
máy chủ chọn trang gốc theo từng yêu cầu bằng `agent.commerce.kho.la_che_do_single_sor_erpnext()`.
Test đặt `settings.erp_loai = "erpnext"` qua `monkeypatch` TRƯỚC khi dựng uvicorn (cùng tiến
trình, cùng đối tượng `settings`) nên máy chủ thử phục vụ đúng biến thể ấy dù `tests/conftest.py`
đặt mặc định `ERP_LOAI=tep`; hết test `monkeypatch` trả chế độ về như cũ.
"""
from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
import json
import os
from pathlib import Path
import re
import secrets
import socket
import sys
import threading
import time
from typing import Any
from urllib.parse import urlsplit
from uuid import UUID, uuid4

import asyncpg
import pytest

from tests.conftest import (
    bo_qua_neu_khong_co_erpnext_kiemthu,
    co_bat_trinh_duyet,
    dsn_kiemthu_trinh_duyet,
)

# Tệp nằm ở tests/integration/security/ (cạnh các `*_browser.py` khác) nên gốc
# repo cách ba tầng.
ROOT = Path(__file__).resolve().parents[3]
POC_DIR = ROOT / "docs" / "requirements-audit" / "erpnext-poc"
for _p in (ROOT, POC_DIR, POC_DIR / "tests_poc"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

pytestmark = pytest.mark.skipif(
    not co_bat_trinh_duyet("RUN_KHO_BROWSER", "RUN_WP_CM_08_BROWSER"),
    reason="Opt-in Playwright E2E (đặt RUN_BROWSER_E2E=1 hoặc RUN_WP_CM_08_BROWSER=1)",
)

WH_MAIN = "WH_MAIN - POC"


def _lay_dsn_kiemthu() -> str:
    # Một chỗ đọc duy nhất (`tests/conftest.py`): không bao giờ rơi về
    # `DATABASE_URL` — trên máy cửa hàng đó là CSDL production.
    dsn = dsn_kiemthu_trinh_duyet()
    assert urlsplit(dsn).path == "/kiemthu" and "marketing_agent" not in dsn, (
        "Tuyệt đối không chạy Playwright E2E trên CSDL production marketing_agent"
    )
    return dsn


def _call_erp(client: Any, method: str, payload: dict[str, Any] | None = None) -> tuple[int, dict[str, Any]]:
    st, raw, _ = client.call_method(method, payload)
    if isinstance(raw, dict) and isinstance(raw.get("message"), dict):
        return st, raw["message"]
    return st, (raw if isinstance(raw, dict) else {"raw": raw})


async def _pg_ton_kho_snapshot(dsn: str) -> dict[str, Any]:
    conn = await asyncpg.connect(dsn)
    try:
        co_bang = await conn.fetchval(
            "SELECT EXISTS (SELECT 1 FROM information_schema.tables WHERE table_name = 'ton_kho')"
        )
        if not co_bang:
            return {"exists": False}
        row = await conn.fetchrow(
            "SELECT count(*)::int AS cnt, coalesce(sum(so_luong), 0)::bigint AS sum_qty, "
            "md5(coalesce((SELECT string_agg(row_to_json(t)::text, '|' ORDER BY t.ma) FROM ton_kho t), '')) AS hash_all "
            "FROM ton_kho"
        )
        return {"exists": True, "cnt": row["cnt"], "sum_qty": row["sum_qty"], "hash_all": row["hash_all"]}
    finally:
        await conn.close()


async def _setup_pg_uat_fixtures(
    dsn: str,
    *,
    tag: str,
    ma_don: str,
    so_name: str,
    sku_hold: str,
    ephemeral_pw: str,
) -> dict[str, Any]:
    from agent.security import xac_thuc

    conn = await asyncpg.connect(dsn)
    try:
        protected = await conn.fetchval("SELECT to_jsonb(o)::text FROM orders o WHERE ma_don='AS2611262000164YS'")
        pw_hash = xac_thuc.bam_mat_khau(ephemeral_pw)
        vt_doc_id = uuid4()
        vt_sua_id = uuid4()
        u_admin_id = uuid4()
        u_doc_id = uuid4()
        u_sua_id = uuid4()
        order_id = uuid4()

        user_admin = f"e2e_khoadmin_{tag.lower()}"
        user_doc = f"e2e_khodoc_{tag.lower()}"
        user_sua = f"e2e_khosua_{tag.lower()}"

        async with conn.transaction():
            await conn.execute(
                "INSERT INTO vai_tro (id, ten, mo_ta, he_thong) VALUES ($1, $2, 'Role test kho.doc', false)",
                vt_doc_id,
                f"vt_kho_doc_{tag}",
            )
            await conn.execute(
                "INSERT INTO vai_tro_quyen (vai_tro_id, quyen) VALUES ($1, 'kho.doc')",
                vt_doc_id,
            )

            await conn.execute(
                "INSERT INTO vai_tro (id, ten, mo_ta, he_thong) VALUES ($1, $2, 'Role test kho.sua', false)",
                vt_sua_id,
                f"vt_kho_sua_{tag}",
            )
            await conn.execute(
                "INSERT INTO vai_tro_quyen (vai_tro_id, quyen) VALUES ($1, 'kho.doc'), ($1, 'kho.sua')",
                vt_sua_id,
            )

            await conn.execute(
                """
                INSERT INTO nguoi_dung (id, ten_dang_nhap, ho_ten, mat_khau_bam, vai_tro, khoa, phai_doi_mat_khau, hai_buoc_bat)
                VALUES ($1, $2, 'Quản trị Kho E2E', $3, 'quan_tri', false, false, false),
                       ($4, $5, 'NV Chỉ Đọc Kho', $3, 'nhan_vien', false, false, false),
                       ($6, $7, 'NV Sửa Kho Không Mở Khóa', $3, 'nhan_vien', false, false, false)
                """,
                u_admin_id,
                user_admin,
                pw_hash,
                u_doc_id,
                user_doc,
                u_sua_id,
                user_sua,
            )
            await conn.execute(
                "INSERT INTO nguoi_dung_vai_tro (nguoi_dung_id, vai_tro_id) "
                "SELECT $1, id FROM vai_tro WHERE ten = 'Quản trị'",
                u_admin_id,
            )
            await conn.execute(
                "INSERT INTO nguoi_dung_vai_tro (nguoi_dung_id, vai_tro_id) VALUES ($1, $2), ($3, $4)",
                u_doc_id,
                vt_doc_id,
                u_sua_id,
                vt_sua_id,
            )

            await conn.execute(
                """
                INSERT INTO orders (
                    id, ma_don, khach_ten, khach_sdt, khach_dia_chi, items, tong_tien, trang_thai,
                    channel, erp_ma_don, trang_thai_thuong_mai, trang_thai_giu_hang, trang_thai_van_chuyen
                ) VALUES (
                    $1, $2, 'Chị Lan Kiểm Thử Kho', '0909123456', 'Quận 1, TP.HCM',
                    $3::jsonb, 2100000, 'da_chot', 'webchat', $4, 'da_xac_nhan', 'da_giu_du', 'chua_tao_van_don'
                )
                """,
                order_id,
                ma_don,
                json.dumps([{"ma": sku_hold, "ten": f"Tinh chất {sku_hold}", "so_luong": 6, "gia": 350000}]),
                so_name,
            )
            await conn.execute(
                """
                INSERT INTO order_erp_revisions (
                    order_id, cskh_order_id, revision_no, sales_order_name, action_type, is_active, actor, reason
                ) VALUES ($1, $2, 1, $3, 'confirm', true, $4, 'Seed kiểm thử SRE WP-CM-08 GĐ2')
                """,
                order_id,
                ma_don,
                so_name,
                user_admin,
            )

        return {
            "protected": protected,
            "vt_ids": [str(vt_doc_id), str(vt_sua_id)],
            "user_ids": [str(u_admin_id), str(u_doc_id), str(u_sua_id)],
            "u_admin_id": str(u_admin_id),
            "user_admin": user_admin,
            "user_doc": user_doc,
            "user_sua": user_sua,
            "order_id": str(order_id),
            "ma_don": ma_don,
        }
    finally:
        await conn.close()


async def _insert_dispatched_stocktake_cmd(
    dsn: str,
    *,
    company: str,
    actor_user_id: str,
    actor_name: str,
    idem_key: str,
    sku: str,
    counted_qty: int,
    ly_do: str,
) -> str:
    from agent.erp.loi_v2 import tinh_request_hash_chuan

    conn = await asyncpg.connect(dsn)
    try:
        canonical_payload = {
            "idempotency_key": idem_key,
            "item_code": sku,
            "warehouse": WH_MAIN,
            "company": company,
            "counted_qty": counted_qty,
            "cskh_actor": actor_name,
            "reason": ly_do,
        }
        req_hash = tinh_request_hash_chuan(canonical_payload)
        cmd_id = uuid4()
        await conn.execute(
            """
            INSERT INTO inventory_commands (
                id, command_type, idempotency_key, warehouse, item_code,
                items_payload, canonical_payload, request_hash, reason,
                status, actor, actor_user_id, actor_type
            ) VALUES (
                $1, 'stocktake', $2, $3, $4,
                $5::jsonb, $6::jsonb, $7, $8,
                'dispatched', $9, $10::uuid, 'staff'
            )
            """,
            cmd_id,
            idem_key,
            WH_MAIN,
            sku,
            json.dumps([{"item_code": sku, "warehouse": WH_MAIN, "counted_qty": counted_qty}]),
            json.dumps(canonical_payload),
            req_hash,
            ly_do,
            actor_name,
            UUID(actor_user_id),
        )
        return str(cmd_id)
    finally:
        await conn.close()


async def _cleanup_pg_uat_fixtures(dsn: str, fx: dict[str, Any]) -> None:
    conn = await asyncpg.connect(dsn)
    try:
        after = await conn.fetchval("SELECT to_jsonb(o)::text FROM orders o WHERE ma_don='AS2611262000164YS'")
        assert after == fx["protected"], "Bằng chứng TEST-17-01 bị thay đổi!"
    finally:
        await conn.execute("DELETE FROM order_erp_revisions WHERE order_id = $1::uuid", fx["order_id"])
        await conn.execute("DELETE FROM orders WHERE id = $1::uuid", fx["order_id"])
        await conn.execute("DELETE FROM phien WHERE nguoi_dung_id = ANY($1::uuid[])", fx["user_ids"])
        await conn.execute("DELETE FROM nguoi_dung_vai_tro WHERE nguoi_dung_id = ANY($1::uuid[])", fx["user_ids"])
        await conn.execute("DELETE FROM nguoi_dung WHERE id = ANY($1::uuid[])", fx["user_ids"])
        await conn.execute("DELETE FROM vai_tro_quyen WHERE vai_tro_id = ANY($1::uuid[])", fx["vt_ids"])
        await conn.execute("DELETE FROM vai_tro WHERE id = ANY($1::uuid[])", fx["vt_ids"])
        await conn.close()


def _login(page: Any, base_url: str, username: str, password: str) -> None:
    page.goto(base_url, wait_until="networkidle")
    if not page.locator("#cong").evaluate("el => el.classList.contains('is-off')"):
        page.fill('#loginform [name="ten_dang_nhap"]', username)
        page.fill('#loginform [name="mat_khau"]', password)
        page.click('#loginform button[type="submit"]')
        page.wait_for_function(
            "() => document.querySelector('#cong')?.classList.contains('is-off') === true",
            timeout=15000,
        )


def test_wp_cm_08_kho_e2e_playwright(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    import uvicorn
    from playwright.sync_api import expect, sync_playwright
    from poc_client import COMPANY, PL_RETAIL, ErpPocClient
    from poc_safety import EXPECTED_SITE, EXPECTED_URL, assert_poc_isolation

    from agent import cau_hinh_dong, db
    from agent.config import settings
    from agent.erp import nha_may
    from agent.erp.erpnext import NguonErpNext
    from agent.main import app
    from scripts.evaluation.chay_uat_kiemthu import _doc_cap_khoa, _tim_tep_token

    # Bật RUN_BROWSER_E2E=1 trên máy không có sandbox ERPNext thì BỎ QUA kèm
    # cảnh báo đỏ cuối lượt, không đỏ vì thiếu môi trường. Container có mà chốt
    # cô lập không đạt thì `assert_poc_isolation` vẫn làm test đỏ.
    bo_qua_neu_khong_co_erpnext_kiemthu()
    assert_poc_isolation(
        url=EXPECTED_URL,
        site=EXPECTED_SITE,
        docker_project="erpnext-kiemthu",
        require_site_ready=True,
        expected_company=COMPANY,
    )
    api_key, api_secret = _doc_cap_khoa(_tim_tep_token(None))
    erp = ErpPocClient(api_key, api_secret)
    dsn = _lay_dsn_kiemthu()

    shots_dir = Path(os.getenv("WP_CM_08_SCREENSHOT_DIR") or (tmp_path / "wp_cm_08_p2_shots"))
    shots_dir.mkdir(parents=True, exist_ok=True)

    tag = f"P2{int(time.time()) % 100000}{uuid4().hex[:2].upper()}"
    ephemeral_pw = secrets.token_urlsafe(18)
    ton_kho_before = asyncio.run(_pg_ton_kho_snapshot(dsn))

    sku_a = f"CM08-{tag}-A"
    sku_unval = f"CM08-{tag}-UNV"
    sku_hold = f"CM08-{tag}-HLD"

    for code, name in (
        (sku_a, f"Kem dưỡng ẩm {tag} A"),
        (sku_unval, f"Mặt nạ mới chưa giá {tag}"),
        (sku_hold, f"Tinh chất phục hồi {tag} Hold"),
    ):
        st_i, _, _ = erp.create_doc(
            "Item",
            {
                "item_code": code,
                "item_name": name,
                "item_group": "All Item Groups",
                "stock_uom": "Nos",
                "is_stock_item": 1,
                "is_sales_item": 1,
                "disabled": 0,
            },
        )
        assert st_i in (200, 201), f"Tạo Item {code} thất bại: {st_i}"

    for code, price in ((sku_a, 280_000), (sku_hold, 350_000)):
        st_p, res_p = _call_erp(
            erp,
            "cskh_commerce.api.set_item_price_atomic",
            {"item_code": code, "price_list": PL_RETAIL, "price_list_rate": price, "currency": "VND"},
        )
        assert st_p == 200 and res_p["ok"] is True

    st_seed, res_seed = _call_erp(
        erp,
        "cskh_commerce.inventory_rpc.post_stock_entry_atomic",
        {
            "idempotency_key": f"seed-{tag}",
            "stock_entry_type": "Material Receipt",
            "company": COMPANY,
            "items": [
                {"item_code": sku_a, "t_warehouse": WH_MAIN, "qty": 5, "basic_rate": 110_000},
                {"item_code": sku_hold, "t_warehouse": WH_MAIN, "qty": 10, "basic_rate": 150_000},
            ],
        },
    )
    assert st_seed == 200 and res_seed["ok"] is True

    async def _tao_khach() -> str:
        ad = NguonErpNext(
            goc=EXPECTED_URL,
            api_key=api_key,
            api_secret=api_secret,
            ma_kho=WH_MAIN,
            pricelist=PL_RETAIL,
            company=COMPANY,
        )
        return await ad.bao_dam_khach_v2(cskh_contact_id=f"ct-{tag}", ten=f"KH UAT {tag}")

    cust_name = asyncio.run(_tao_khach())
    ma_don = f"DH-{tag}"
    st_so, res_so = _call_erp(
        erp,
        "cskh_commerce.order_rpc.confirm_sales_order_atomic",
        {
            "idempotency_key": f"so-{tag}",
            "cskh_order_id": ma_don,
            "cskh_contact_id": f"ct-{tag}",
            "customer": cust_name,
            "price_list": PL_RETAIL,
            "items": [{"item_code": sku_hold, "warehouse": WH_MAIN, "qty": 6}],
        },
    )
    assert st_so == 200 and res_so["ok"] is True, f"Tạo SO giữ hàng lỗi: {res_so}"
    so_name = str(res_so["sales_order"])

    fx = asyncio.run(
        _setup_pg_uat_fixtures(
            dsn,
            tag=tag,
            ma_don=ma_don,
            so_name=so_name,
            sku_hold=sku_hold,
            ephemeral_pw=ephemeral_pw,
        )
    )

    @asynccontextmanager
    async def test_lifespan(_: Any):
        async def codec(c: Any) -> None:
            await c.set_type_codec("jsonb", encoder=json.dumps, decoder=json.loads, schema="pg_catalog")

        pool = await asyncpg.create_pool(dsn, min_size=1, max_size=6, init=codec)
        db._pool = pool
        await cau_hinh_dong.nap()
        try:
            yield
        finally:
            await pool.close()
            db._pool = None

    if not getattr(settings, "credential_master_keys", ""):
        monkeypatch.setattr(settings, "credential_master_keys", "1:MDEyMzQ1Njc4OWFiY2RlZjAxMjM0NTY3ODlhYmNkZWY=")
    monkeypatch.setattr(settings, "database_url", dsn)
    monkeypatch.setattr(settings, "cookie_bao_mat", False)
    monkeypatch.setattr(settings, "erp_loai", "erpnext")
    monkeypatch.setattr(settings, "erpnext_url", EXPECTED_URL)
    monkeypatch.setattr(settings, "erpnext_api_key", api_key)
    monkeypatch.setattr(settings, "erpnext_api_secret", api_secret)
    monkeypatch.setattr(settings, "erp_company", COMPANY)
    monkeypatch.setattr(settings, "erp_ma_kho", WH_MAIN)
    monkeypatch.setattr(settings, "erp_ma_kho_hong", "WH_DAMAGED - POC")
    monkeypatch.setattr(settings, "erp_pricelist", PL_RETAIL)
    monkeypatch.setattr(app.router, "lifespan_context", test_lifespan)
    # Cổng ERP (`nha_may._cong`) sống suốt đời tiến trình, ngoài tầm `monkeypatch`:
    # cổng `tep` do test trước dựng nằm sẵn thì máy chủ thử vẫn hỏi tệp dù
    # `erp_loai` đã là "erpnext"; bỏ nó để lần gọi đầu dựng cổng ERPNext.
    nha_may.dat_lai()

    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    base_url = f"http://127.0.0.1:{sock.getsockname()[1]}"
    server = uvicorn.Server(uvicorn.Config(app, log_level="error"))
    thread = threading.Thread(target=lambda: server.run(sockets=[sock]), daemon=True)
    thread.start()

    evidence: dict[str, Any] = {
        "tag": tag,
        "skus": {"sku_a": sku_a, "sku_unval": sku_unval, "sku_hold": sku_hold},
        "sales_order": so_name,
        "cskh_order": ma_don,
        "ton_kho_before": ton_kho_before,
        "transactions": {},
        "screenshots": [],
        "page_errors": [],
    }

    try:
        for _ in range(100):
            if server.started:
                break
            time.sleep(0.05)
        assert server.started

        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            context = browser.new_context(viewport={"width": 1440, "height": 900})
            page = context.new_page()
            page.on("pageerror", lambda err: evidence["page_errors"].append(str(err)))

            _login(page, base_url, fx["user_admin"], ephemeral_pw)

            # 1. Deep link từ module Sản phẩm -> Xem tồn kho chi tiết -> Modal 3 tab
            page.click('.rail__item[data-view="sanpham"]')
            sp_search = page.locator("#sp-danh-sach .dh-search")
            sp_search.wait_for(state="visible", timeout=10000)
            sp_search.fill(sku_a)
            page.locator(f'#sp-danh-sach table [data-sp-xem-hang="{sku_a}"]').wait_for(state="visible", timeout=10000)
            page.click(f'#sp-danh-sach table [data-sp-xem-hang="{sku_a}"]')
            page.locator(f'[data-sp-sang-kho="{sku_a}"]').wait_for(state="visible", timeout=10000)
            page.click(f'[data-sp-sang-kho="{sku_a}"]')

            expect(page.locator("#khoModalChiTiet")).not_to_have_class(re.compile(r"\bis-off\b"))
            expect(page.locator("#khoModalChiTiet")).to_contain_text(sku_a)
            expect(page.locator("#khoModalChiTiet .kho-ct-tab")).to_have_count(3)
            page.locator("#khoModalChiTiet [data-kho-ct-dong]").first.click()
            expect(page.locator("#khoModalChiTiet")).to_have_class(re.compile(r"\bis-off\b"))

            # Phân trang server-side trên tập tồn kho đầy đủ
            page.click("#khoReset")
            page.locator('#khoPager [data-kpage="2"]').first.wait_for(state="visible", timeout=10000)
            page.locator('#khoPager [data-kpage="2"]').first.click()
            expect(page.locator("#khoPager")).to_contain_text("21–")
            page.locator('#khoPager [data-kpage="1"]').first.click()
            expect(page.locator("#khoPager")).to_contain_text("1–20")
            evidence["pagination_verified"] = True

            # 2. 4 KPI, Bảng 8 cột, phân biệt Chưa có Bin / Chưa có giá, Accordion Checkbox sap_het
            page.fill("#khoSearch", f"CM08-{tag}")
            page.locator(f'#khoRows tr:has-text("{sku_unval}")').wait_for(state="visible", timeout=10000)
            expect(page.locator("#khoCards .readout__cell")).to_have_count(4)
            for lbl in ("Tổng SKU kho", "Hết khả dụng", "Đang khóa tồn", "Giá trị tồn ước tính"):
                expect(page.locator("#khoCards")).to_contain_text(lbl)
            expect(page.locator("#khoRows .kho-table thead th")).to_have_count(8)

            unval_row = page.locator(f'#khoRows tr:has-text("{sku_unval}")')
            expect(unval_row).to_contain_text("Chưa có giá")
            expect(unval_row).to_contain_text("Chưa có Bin")

            page.click("#khoNutLoc")
            expect(page.locator("#khoPopLoc")).to_be_visible()
            expect(page.locator("#khoPopLoc .kho-loc-acc")).to_have_count(3)
            page.click('#khoPopLoc [data-sp-loc-acc="tinh_trang_ton"]')
            expect(page.locator('#khoPopLoc [data-sp-loc-val="sap_het"]')).to_be_visible()
            page.screenshot(path=str(shots_dir / "wp_cm_08_p2_02_bo_loc_accordion_desktop.png"))

            page.check('#khoPopLoc [data-sp-loc-val="sap_het"]')
            page.click('#khoPopLoc [data-sp-loc-apply="1"]')
            expect(page.locator("#khoDemLoc")).to_have_text("1")
            page.wait_for_timeout(500)
            expect(page.locator(f'#khoRows tr:has-text("{sku_a}")')).to_be_visible()
            expect(page.locator(f'#khoRows tr:has-text("{sku_unval}")')).to_have_count(0)

            page.click("#khoReset")
            page.fill("#khoSearch", f"CM08-{tag}")
            page.locator(f'#khoRows tr:has-text("{sku_unval}")').wait_for(state="visible", timeout=10000)

            # 3. Kiểm kê thiếu valuation (422 VALUATION_RATE_REQUIRED -> hiện ô Đơn giá nhập, giữ nguyên dữ liệu)
            page.click(f'#khoRows .kho-table [data-kho-menu="{sku_unval}"]')
            page.click(f'#khoRows .kho-table .kho-menu-pop [data-kho-kiem="{sku_unval}"]')
            expect(page.locator("#khoModalKiemKe")).to_be_visible()
            expect(page.locator('#khoModalKiemKe input[name="counted_qty"]')).to_have_value("")
            expect(page.locator('#khoModalKiemKe input[name="valuation_rate"]')).to_have_count(0)

            page.fill('#khoModalKiemKe input[name="counted_qty"]', "3")
            expect(page.locator("#khoModalKiemKe [data-kho-kk-lech]")).to_have_text("+3")
            page.fill('#khoModalKiemKe textarea[name="ly_do"]', "Kiểm kê phát hiện 3 mặt nạ mới tại kệ")
            page.click('#khoModalKiemKe button[type="submit"]')

            val_inp = page.locator('#khoModalKiemKe input[name="valuation_rate"]')
            val_inp.wait_for(state="visible", timeout=10000)
            expect(page.locator('#khoModalKiemKe input[name="counted_qty"]')).to_have_value("3")
            page.screenshot(path=str(shots_dir / "wp_cm_08_p2_06_kiem_ke_valuation_desktop.png"))

            val_inp.fill("95000")
            page.click('#khoModalKiemKe button[type="submit"]')
            page.wait_for_function(
                "() => document.querySelector('#khoModalKiemKe')?.classList.contains('is-off') === true",
                timeout=15000,
            )
            expect(page.locator(f'#khoRows tr:has-text("{sku_unval}")')).to_contain_text("3")

            # 4. Nhập kho nguyên tử nhiều SKU + gộp dòng trùng SKU
            page.click("#khoNutNhapKho")
            expect(page.locator("#khoModalNhapKho")).to_be_visible()

            tim_nhap = page.locator("#khoModalNhapKho [data-kho-nhap-tim]")
            for _ in range(2):
                tim_nhap.fill(sku_a)
                page.locator(f'#khoModalNhapKho [data-kho-nhap-chon="{sku_a}"]').wait_for(state="visible", timeout=10000)
                page.click(f'#khoModalNhapKho [data-kho-nhap-chon="{sku_a}"]')
            expect(page.locator("#khoModalNhapKho tbody tr")).to_have_count(1)
            expect(page.locator(f'#khoModalNhapKho input[data-kho-nhap-qty="{sku_a}"]')).to_have_value("2")

            tim_nhap.fill(sku_unval)
            page.locator(f'#khoModalNhapKho [data-kho-nhap-chon="{sku_unval}"]').wait_for(state="visible", timeout=10000)
            page.click(f'#khoModalNhapKho [data-kho-nhap-chon="{sku_unval}"]')
            expect(page.locator("#khoModalNhapKho tbody tr")).to_have_count(2)

            page.fill(f'#khoModalNhapKho input[data-kho-nhap-qty="{sku_a}"]', "8")
            page.fill(f'#khoModalNhapKho input[data-kho-nhap-cost="{sku_a}"]', "115000")
            page.fill(f'#khoModalNhapKho input[data-kho-nhap-qty="{sku_unval}"]', "4")
            page.fill(f'#khoModalNhapKho input[data-kho-nhap-cost="{sku_unval}"]', "95000")
            page.fill('#khoModalNhapKho textarea[name="ly_do"]', "Nhập lô hàng chuẩn bị chiến dịch cuối năm")
            expect(page.locator("#khoModalNhapKho [data-kho-nhap-tong]")).to_contain_text("12 Nos")
            page.screenshot(path=str(shots_dir / "wp_cm_08_p2_05_nhap_kho_nhieu_sku_desktop.png"))

            page.click('#khoModalNhapKho button[type="submit"]')
            page.wait_for_function(
                "() => document.querySelector('#khoModalNhapKho')?.classList.contains('is-off') === true",
                timeout=15000,
            )
            expect(page.locator(f'#khoRows tr:has-text("{sku_a}")')).to_contain_text("13")
            expect(page.locator(f'#khoRows tr:has-text("{sku_unval}")')).to_contain_text("7")

            # Kiểm kê bình thường trên sku_a (13 -> 12)
            page.click("#khoNutKiemKe")
            page.fill("#khoModalKiemKe [data-kho-kk-tim]", sku_a)
            page.locator(f'#khoModalKiemKe [data-kho-kk-chon="{sku_a}"]').wait_for(state="visible", timeout=10000)
            page.click(f'#khoModalKiemKe [data-kho-kk-chon="{sku_a}"]')
            page.fill('#khoModalKiemKe input[name="counted_qty"]', "12")
            expect(page.locator("#khoModalKiemKe [data-kho-kk-lech]")).to_have_text("-1")
            page.fill('#khoModalKiemKe textarea[name="ly_do"]', "Kiểm kê định kỳ cuối ca khớp thực tế 12")
            page.click('#khoModalKiemKe button[type="submit"]')
            page.wait_for_function(
                "() => document.querySelector('#khoModalKiemKe')?.classList.contains('is-off') === true",
                timeout=15000,
            )
            expect(page.locator(f'#khoRows tr:has-text("{sku_a}")')).to_contain_text("12")

            # 5. Kiểm kê thiếu -> 409 Stock Hold bền vững -> nhập kho không tự mở khóa -> 409 STALE_STOCKTAKE_EVIDENCE -> mở khóa hợp lệ
            page.click(f'#khoRows .kho-table [data-kho-menu="{sku_hold}"]')
            page.click(f'#khoRows .kho-table .kho-menu-pop [data-kho-kiem="{sku_hold}"]')
            expect(page.locator("#khoModalKiemKe")).to_be_visible()
            page.fill('#khoModalKiemKe input[name="counted_qty"]', "4")
            expect(page.locator("#khoModalKiemKe [data-kho-kk-canh-bao-hold]")).to_be_visible()
            page.fill('#khoModalKiemKe textarea[name="ly_do"]', "Đếm kệ thực tế chỉ còn 4 hộp, thấp hơn 6 hộp đang giữ")
            page.click('#khoModalKiemKe button[type="submit"]')
            page.wait_for_function(
                "() => document.querySelector('#khoModalKiemKe')?.classList.contains('is-off') === true",
                timeout=15000,
            )

            hold_row = page.locator(f'#khoRows tr:has-text("{sku_hold}")')
            expect(hold_row).to_contain_text("Đang khóa tồn")
            page.screenshot(path=str(shots_dir / "wp_cm_08_p2_01_ton_kho_desktop_light.png"))

            page.click(f'#khoRows .kho-table [data-kho-xem="{sku_hold}"]')
            page.locator("#khoModalChiTiet .kho-hold-khung").wait_for(state="visible", timeout=10000)
            expect(page.locator("#khoModalChiTiet .kho-hold-khung")).to_contain_text("Cảnh báo khóa tồn kho")
            expect(page.locator("#khoModalChiTiet .kho-hold-khung")).to_contain_text("Số kiểm đếm lúc phát hiện")
            page.screenshot(path=str(shots_dir / "wp_cm_08_p2_03_chi_tiet_hold_desktop.png"))

            page.click('#khoModalChiTiet [data-kho-ct-tab="don_giu"]')
            expect(page.locator("#khoModalChiTiet")).to_contain_text(ma_don)
            expect(page.locator("#khoModalChiTiet")).to_contain_text(so_name)
            page.screenshot(path=str(shots_dir / "wp_cm_08_p2_04_chi_tiet_don_giu_desktop.png"))

            page.click('#khoModalChiTiet [data-kho-ct-tab="tong_quan"]')
            page.click('#khoModalChiTiet .kho-hold-khung [data-kho-ct-nhap="1"]')
            page.locator(f'#khoModalNhapKho input[data-kho-nhap-qty="{sku_hold}"]').wait_for(state="visible", timeout=10000)
            page.fill(f'#khoModalNhapKho input[data-kho-nhap-qty="{sku_hold}"]', "5")
            page.fill('#khoModalNhapKho textarea[name="ly_do"]', "Nhập bù hàng thiếu cho SKU đang khóa tồn")
            page.click('#khoModalNhapKho button[type="submit"]')
            page.wait_for_function(
                "() => document.querySelector('#khoModalNhapKho')?.classList.contains('is-off') === true",
                timeout=15000,
            )
            expect(page.locator("#khoModalChiTiet .kho-hold-khung")).to_be_visible()
            expect(page.locator("#khoModalChiTiet .kho-hold-khung")).to_contain_text("15")

            page.click('#khoModalChiTiet .kho-hold-khung [data-kho-ct-kiem="1"]')
            page.locator('#khoModalKiemKe input[name="counted_qty"]').wait_for(state="visible", timeout=10000)
            page.fill('#khoModalKiemKe input[name="counted_qty"]', "15")
            page.fill('#khoModalKiemKe textarea[name="ly_do"]', "Kiểm kê xác nhận đã đủ 15 hộp tại kho")
            page.click('#khoModalKiemKe button[type="submit"]')
            page.wait_for_function(
                "() => document.querySelector('#khoModalKiemKe')?.classList.contains('is-off') === true",
                timeout=15000,
            )

            page.click('#khoModalChiTiet .kho-hold-khung [data-kho-ct-mo-khoa="1"]')
            page.locator("#khoModalMoKhoa").wait_for(state="visible", timeout=10000)
            expect(page.locator("#khoModalMoKhoa")).to_contain_text("Đủ điều kiện mở khóa")
            expect(page.locator('#khoModalMoKhoa input[type="number"]')).to_have_count(0)
            page.screenshot(path=str(shots_dir / "wp_cm_08_p2_07_mo_khoa_ton_desktop.png"))

            st_mut, res_mut = _call_erp(
                erp,
                "cskh_commerce.inventory_rpc.post_stock_entry_atomic",
                {
                    "idempotency_key": f"mut-stale-{tag}",
                    "stock_entry_type": "Material Receipt",
                    "company": COMPANY,
                    "items": [{"item_code": sku_hold, "t_warehouse": WH_MAIN, "qty": 1, "basic_rate": 150_000}],
                },
            )
            assert st_mut == 200 and res_mut["ok"] is True

            page.fill('#khoModalMoKhoa textarea[name="ly_do"]', "Mở khóa sau khi kiểm đếm bổ sung")
            page.click('#khoModalMoKhoa button[type="submit"]')
            expect(page.locator("#khoModalMoKhoa .sp-canh-bao--do")).to_contain_text("Kiểm kê lại")

            page.click('#khoModalMoKhoa [data-kho-mk-kiem-lai="1"]')
            page.locator('#khoModalKiemKe input[name="counted_qty"]').wait_for(state="visible", timeout=10000)
            page.fill('#khoModalKiemKe input[name="counted_qty"]', "16")
            page.fill('#khoModalKiemKe textarea[name="ly_do"]', "Kiểm kê lại chốt 16 hộp mới nhất")
            page.click('#khoModalKiemKe button[type="submit"]')
            page.wait_for_function(
                "() => document.querySelector('#khoModalKiemKe')?.classList.contains('is-off') === true",
                timeout=15000,
            )

            page.click('#khoModalChiTiet .kho-hold-khung [data-kho-ct-mo-khoa="1"]')
            page.locator('#khoModalMoKhoa textarea[name="ly_do"]').wait_for(state="visible", timeout=10000)
            page.fill('#khoModalMoKhoa textarea[name="ly_do"]', "Đã kiểm kê lại khớp 16 hộp, đủ bù 6 hộp giữ hàng")
            page.click('#khoModalMoKhoa button[type="submit"]')
            page.wait_for_function(
                "() => document.querySelector('#khoModalMoKhoa')?.classList.contains('is-off') === true",
                timeout=15000,
            )
            expect(page.locator("#khoModalChiTiet .kho-hold-khung")).to_have_count(0)
            expect(page.locator("#khoModalChiTiet .kho-ct-so-luoi")).to_contain_text("10 Nos")

            # 6. Tab 3 Lịch sử biến động -> Sổ biến động 6 cột & Modal nhỏ chỉ đọc (Dark mode)
            page.click('#khoModalChiTiet [data-kho-ct-tab="lich_su"]')
            page.locator("#khoModalChiTiet [data-kho-ct-xem-so]").wait_for(state="visible", timeout=10000)
            page.click("#khoModalChiTiet [data-kho-ct-xem-so]")

            expect(page.locator("#khoTabBienDong")).to_be_visible()
            expect(page.locator("#khoBdSkuChip")).to_contain_text(sku_hold)
            expect(page.locator("#khoSo .kho-bd-table thead th")).to_have_count(6)

            page.click("#themetoggle")
            expect(page.locator("html")).to_have_attribute("data-theme", "dark")

            page.locator("#khoSo .kho-bd-table [data-kho-bd-xem]").first.click()
            expect(page.locator("#khoModalBienDong")).to_be_visible()
            expect(page.locator("#khoModalBienDong dt")).to_have_text(
                [
                    "Sản phẩm",
                    "SKU",
                    "Kho",
                    "Loại biến động",
                    "Tồn trước",
                    "Số lượng thay đổi",
                    "Tồn sau",
                    "Thời gian",
                    "Người thực hiện",
                    "Mã chứng từ",
                    "Ghi chú",
                ]
            )
            assert (
                page.locator(
                    "#khoModalBienDong .panel, #khoModalBienDong .readout, "
                    "#khoModalBienDong .kho-ct-so-luoi, #khoModalBienDong .sp-canh-bao, "
                    "#khoModalBienDong [role='tablist'], #khoModalBienDong svg"
                ).count()
                == 0
            )
            expect(page.locator("#khoModalBienDong button")).to_have_count(1)
            expect(page.locator("#khoModalBienDong button")).to_have_text("Đóng")
            page.screenshot(path=str(shots_dir / "wp_cm_08_p2_09_bien_dong_va_chi_tiet_sle_desktop_dark.png"))

            page.click("#khoModalBienDong [data-kho-bd-dong]")
            page.click("#themetoggle")
            expect(page.locator("html")).to_have_attribute("data-theme", "light")

            # 7. Khôi phục & Đối soát giao dịch chưa rõ kết quả
            idem_pending = f"kiemke_pending_{tag}"
            with ThreadPoolExecutor(max_workers=1) as pool_thr:
                pool_thr.submit(
                    lambda: asyncio.run(
                        _insert_dispatched_stocktake_cmd(
                            dsn,
                            company=COMPANY,
                            actor_user_id=fx["u_admin_id"],
                            actor_name=fx["user_admin"],
                            idem_key=idem_pending,
                            sku=sku_a,
                            counted_qty=11,
                            ly_do="Kiểm kê giả lập đứt mạng 504",
                        )
                    )
                ).result()
            page.evaluate(
                """([key, sku]) => {
                    sessionStorage.setItem("cskh_kho_lenh_treo", JSON.stringify([{
                        idempotency_key: key,
                        command_type: "stocktake",
                        item_code: sku,
                        nhan: "Kiểm kê " + sku,
                        tao_luc: new Date().toISOString(),
                        indeterminate: true
                    }]));
                }""",
                [idem_pending, sku_a],
            )
            page.click('[data-ktab="ton_kho"]')
            page.locator("#khoBannerDoiSoat [data-kho-doi-soat-lenh]").wait_for(state="visible", timeout=10000)
            expect(page.locator("#khoBannerDoiSoat")).to_contain_text(sku_a)
            page.screenshot(path=str(shots_dir / "wp_cm_08_p2_08_banner_doi_soat_desktop.png"))

            page.click(f'#khoBannerDoiSoat [data-kho-doi-soat-lenh="{idem_pending}"]')
            page.wait_for_function("() => document.querySelector('#khoBannerDoiSoat')?.hidden === true", timeout=15000)
            expect(page.locator(f'#khoRows tr:has-text("{sku_a}")')).to_contain_text("11")

            # 8. Responsive Mobile (390x844)
            page.set_viewport_size({"width": 390, "height": 844})
            page.wait_for_timeout(300)
            expect(page.locator("#khoRows .dh-cards")).to_be_visible()
            page.screenshot(path=str(shots_dir / "wp_cm_08_p2_10_mobile_390x844_light.png"))
            context.close()

            # 9. Phân quyền RBAC giao diện & API (kho.doc vs kho.sua vs kho.mo_khoa)
            ctx_doc = browser.new_context(viewport={"width": 1440, "height": 900})
            p_doc = ctx_doc.new_page()
            _login(p_doc, base_url, fx["user_doc"], ephemeral_pw)
            p_doc.goto(f"{base_url}/#/kho/ton_kho", wait_until="networkidle")
            p_doc.fill("#khoSearch", sku_hold)
            p_doc.locator(f'#khoRows tr:has-text("{sku_hold}")').wait_for(state="visible", timeout=10000)
            expect(p_doc.locator("#khoNutKiemKe")).to_be_hidden()
            expect(p_doc.locator("#khoNutNhapKho")).to_be_hidden()
            expect(p_doc.locator(f'#khoRows [data-kho-menu="{sku_hold}"]')).to_have_count(0)

            p_doc.click(f'#khoRows .kho-table [data-kho-xem="{sku_hold}"]')
            p_doc.locator('#khoModalChiTiet [data-kho-ct-tab="don_giu"]').wait_for(state="visible", timeout=10000)
            p_doc.click('#khoModalChiTiet [data-kho-ct-tab="don_giu"]')
            expect(p_doc.locator("#khoModalChiTiet")).to_contain_text(ma_don)
            expect(p_doc.locator("#khoModalChiTiet [data-kho-mo-don]")).to_have_count(0)

            codes_doc = p_doc.evaluate(
                """async (sku) => {
                    const r1 = await fetch('/api/kho-quan-tri/nhap-kho', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({idempotency_key:'rbac1', ly_do:'test', items:[{item_code:sku, qty:1}]})});
                    const r2 = await fetch('/api/kho-quan-tri/kiem-ke', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({idempotency_key:'rbac2', item_code:sku, counted_qty:1, ly_do:'test'})});
                    const r3 = await fetch('/api/kho-quan-tri/mo-khoa', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({idempotency_key:'rbac3', item_code:sku, stocktake_evidence_ref:'ste_x', ly_do:'test unlock'})});
                    return [r1.status, r2.status, r3.status];
                }""",
                sku_a,
            )
            assert codes_doc == [403, 403, 403], f"RBAC kho.doc sai: {codes_doc}"
            ctx_doc.close()

            ctx_sua = browser.new_context(viewport={"width": 1440, "height": 900})
            p_sua = ctx_sua.new_page()
            _login(p_sua, base_url, fx["user_sua"], ephemeral_pw)
            p_sua.goto(f"{base_url}/#/kho/ton_kho", wait_until="networkidle")
            expect(p_sua.locator("#khoNutKiemKe")).to_be_visible()
            expect(p_sua.locator("#khoNutNhapKho")).to_be_visible()
            code_mo_khoa = p_sua.evaluate(
                """async (sku) => {
                    const r = await fetch('/api/kho-quan-tri/mo-khoa', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({idempotency_key:'rbac4', item_code:sku, stocktake_evidence_ref:'ste_x', ly_do:'test unlock'})});
                    return r.status;
                }""",
                sku_hold,
            )
            assert code_mo_khoa == 403, f"RBAC kho.mo_khoa sai: {code_mo_khoa}"
            ctx_sua.close()
            browser.close()

        ton_kho_after = asyncio.run(_pg_ton_kho_snapshot(dsn))
        assert ton_kho_before == ton_kho_after, f"Bảng PG ton_kho bị biến đổi: {ton_kho_before} != {ton_kho_after}"
        assert not evidence["page_errors"], f"Có pageerror trên trình duyệt: {evidence['page_errors']}"
    finally:
        server.should_exit = True
        thread.join(timeout=5)
        sock.close()
        # Trả chế độ về như cũ: `monkeypatch` lo `settings.erp_loai`, còn cổng
        # ERPNext vừa dựng phải bỏ tay — để lại là test sau (chế độ `tep`) hỏi
        # giá/tồn qua sandbox ERPNext.
        nha_may.dat_lai()
        _call_erp(
            erp,
            "cskh_commerce.order_rpc.cancel_sales_order_atomic",
            {
                "idempotency_key": f"cancel-so-{tag}",
                "cskh_order_id": ma_don,
                "sales_order": so_name,
                "reason": "Cleanup E2E WP-CM-08 P2",
            },
        )
        asyncio.run(_cleanup_pg_uat_fixtures(dsn, fx))
