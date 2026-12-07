"""Kiểm thử Playwright E2E toàn diện cho WP-CM-08 Giai đoạn 3/3 — Giao diện Đơn hàng B1-Lean & Tích hợp Liên module.

Môi trường chạy cô lập (không chạm CSDL production `marketing_agent` hay ERPNext `:8080`):
- PostgreSQL kiểm thử: `postgresql://agent:agent@127.0.0.1:5433/kiemthu` (`TEST_DATABASE_URL`).
- ERPNext sandbox: `http://127.0.0.1:8081` (`site=poc.kiemthu.local`, bảo vệ bởi `assert_poc_isolation`).

Câu lệnh thực thi:
    RUN_BROWSER_E2E=1 .venv/bin/pytest -o pythonpath=. -q tests/test_wp_cm_08_don_hang_e2e_browser.py
"""
from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
import json
import os
from pathlib import Path
import secrets
import socket
import sys
import threading
import time
from typing import Any
from urllib.parse import urlsplit
from uuid import uuid4

import asyncpg
import pytest

from conftest import co_bat_trinh_duyet

ROOT = Path(__file__).resolve().parents[1]
POC_DIR = ROOT / "docs" / "requirements-audit" / "erpnext-poc"
for _p in (ROOT, POC_DIR, POC_DIR / "tests_poc"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

pytestmark = pytest.mark.skipif(
    not co_bat_trinh_duyet("RUN_ORDER_BROWSER", "RUN_WP_CM_08_BROWSER"),
    reason="Opt-in Playwright E2E (đặt RUN_BROWSER_E2E=1 hoặc RUN_WP_CM_08_BROWSER=1)",
)

WH_MAIN = "WH_MAIN - POC"


def _lay_dsn_kiemthu() -> str:
    dsn = (
        os.getenv("TEST_DATABASE_URL")
        or os.getenv("DATABASE_URL")
        or "postgresql://agent:agent@127.0.0.1:5433/kiemthu"
    )
    assert urlsplit(dsn).path == "/kiemthu" and "marketing_agent" not in dsn, (
        "Tuyệt đối không chạy Playwright E2E trên CSDL production marketing_agent"
    )
    return dsn


def _call_erp(client: Any, method: str, payload: dict[str, Any] | None = None) -> tuple[int, dict[str, Any]]:
    st, raw, _ = client.call_method(method, payload)
    if isinstance(raw, dict) and isinstance(raw.get("message"), dict):
        return st, raw["message"]
    return st, (raw if isinstance(raw, dict) else {"raw": raw})


def _tao_sku_sandbox(erp: Any, company: str, pl_retail: str, item_code: str, ten: str, gia_ban: int, sl_nhap: int) -> str:
    st_c, res_c, _ = erp.create_doc(
        "Item",
        {
            "item_code": item_code,
            "item_name": ten,
            "item_group": "All Item Groups",
            "stock_uom": "Nos",
            "is_stock_item": 1,
            "is_sales_item": 1,
            "disabled": 0,
        },
    )
    assert st_c in (200, 201), f"Create Item failed: {st_c} {res_c}"

    st_p, res_p = _call_erp(
        erp,
        "cskh_commerce.api.set_item_price_atomic",
        {
            "item_code": item_code,
            "price_list": pl_retail,
            "price_list_rate": gia_ban,
            "currency": "VND",
        },
    )
    assert st_p == 200 and res_p.get("ok") is True, f"Set Item Price failed: {st_p} {res_p}"

    st_r, msg_r = _call_erp(
        erp,
        "cskh_commerce.inventory_rpc.post_stock_entry_atomic",
        {
            "idempotency_key": f"seed-{item_code}-{uuid4().hex[:6]}",
            "stock_entry_type": "Material Receipt",
            "company": company,
            "items": [{"item_code": item_code, "qty": sl_nhap, "t_warehouse": WH_MAIN, "basic_rate": 80000}],
        },
    )
    assert st_r == 200 and msg_r.get("ok") is True, f"Receipt seed failed: {st_r} {msg_r}"
    return item_code


def _doc_ton_erp(erp: Any, item_code: str) -> dict[str, Any]:
    st, msg = _call_erp(
        erp,
        "cskh_commerce.inventory_rpc.get_sellable_stock",
        {"item_code": item_code, "warehouse": WH_MAIN},
    )
    assert st == 200, f"get_sellable_stock failed: {st} {msg}"
    return msg


async def _pg_ton_kho_snapshot(dsn: str) -> dict[str, Any]:
    conn = await asyncpg.connect(dsn)
    try:
        row = await conn.fetchrow(
            "SELECT count(*)::int AS cnt, coalesce(sum(so_luong), 0)::bigint AS sum_qty, "
            "md5(coalesce((SELECT string_agg(row_to_json(t)::text, '|' ORDER BY t.ma) FROM ton_kho t), '')) AS hash_all "
            "FROM ton_kho"
        )
        return {"cnt": row["cnt"], "sum_qty": row["sum_qty"], "hash_all": row["hash_all"]}
    finally:
        await conn.close()


async def _setup_pg_fixtures(dsn: str, tag: str, ephemeral_pw: str) -> dict[str, Any]:
    from agent.core import xac_thuc

    conn = await asyncpg.connect(dsn)
    await conn.set_type_codec("jsonb", encoder=json.dumps, decoder=json.loads, schema="pg_catalog")
    try:
        protected = await conn.fetchval("SELECT to_jsonb(o)::text FROM orders o WHERE ma_don='AS2611262000164YS'")
        pw_hash = xac_thuc.bam_mat_khau(ephemeral_pw)
        acc_id = uuid4()
        ct_id = uuid4()
        cp_1, cp_2 = uuid4(), uuid4()
        conv_1, conv_2 = uuid4(), uuid4()
        user_admin = "e2e_sandbox_admin"

        roles = {
            "doc": (uuid4(), f"vt_dondoc_{tag}", ("don.doc",)),
            "sua": (uuid4(), f"vt_donsua_{tag}", ("don.doc", "don.sua", "kho.doc", "hoi_thoai.doc")),
            "tao": (uuid4(), f"vt_dontao_{tag}", ("don.doc", "don.tao", "kho.doc", "hoi_thoai.doc", "khach.doc")),
        }
        users = {
            "doc": (uuid4(), f"e2e_dondoc_{tag.lower()}"),
            "sua": (uuid4(), f"e2e_donsua_{tag.lower()}"),
            "tao": (uuid4(), f"e2e_dontao_{tag.lower()}"),
        }

        async with conn.transaction():
            u_admin_id = await conn.fetchval(
                """
                INSERT INTO nguoi_dung (id, ten_dang_nhap, ho_ten, mat_khau_bam, vai_tro, khoa, phai_doi_mat_khau, hai_buoc_bat)
                VALUES ($1, $2, 'Quản trị Đơn E2E', $3, 'quan_tri', false, false, false)
                ON CONFLICT (ten_dang_nhap) DO UPDATE
                    SET mat_khau_bam = EXCLUDED.mat_khau_bam,
                        vai_tro = 'quan_tri',
                        khoa = false,
                        phai_doi_mat_khau = false,
                        hai_buoc_bat = false
                RETURNING id
                """,
                uuid4(),
                user_admin,
                pw_hash,
            )
            await conn.execute(
                "INSERT INTO nguoi_dung_vai_tro (nguoi_dung_id, vai_tro_id) "
                "SELECT $1, id FROM vai_tro WHERE ten = 'Quản trị' "
                "ON CONFLICT DO NOTHING",
                u_admin_id,
            )
            await conn.execute(
                "INSERT INTO channel_accounts (id, channel, display_name, external_account_id, status, agent_bat) "
                "VALUES ($1, 'webchat', $2, $3, 'active', true)",
                acc_id,
                f"Webchat E2E {tag}",
                f"ext-e2e-{tag}",
            )
            await conn.execute(
                "INSERT INTO account_memberships (account_id, user_id, role) VALUES ($1, $2, 'owner') ON CONFLICT DO NOTHING",
                acc_id,
                u_admin_id,
            )
            for key, (vt_id, vt_ten, ds_q) in roles.items():
                await conn.execute(
                    "INSERT INTO vai_tro (id, ten, mo_ta, he_thong) VALUES ($1, $2, 'Role E2E Order', false)",
                    vt_id,
                    vt_ten,
                )
                for q in ds_q:
                    await conn.execute("INSERT INTO vai_tro_quyen (vai_tro_id, quyen) VALUES ($1, $2)", vt_id, q)
                u_id, u_name = users[key]
                await conn.execute(
                    "INSERT INTO nguoi_dung (id, ten_dang_nhap, ho_ten, mat_khau_bam, vai_tro, khoa, phai_doi_mat_khau, hai_buoc_bat) "
                    "VALUES ($1, $2, $3, $4, 'nhan_vien', false, false, false)",
                    u_id,
                    u_name,
                    f"E2E {key.upper()}",
                    pw_hash,
                )
                await conn.execute(
                    "INSERT INTO nguoi_dung_vai_tro (nguoi_dung_id, vai_tro_id) VALUES ($1, $2)",
                    u_id,
                    vt_id,
                )
                await conn.execute(
                    "INSERT INTO account_memberships (account_id, user_id, role) VALUES ($1, $2, 'agent')",
                    acc_id,
                    u_id,
                )

            await conn.execute(
                "INSERT INTO contacts (id, display_name, phone, email, profile) VALUES ($1, $2, $3, $4, $5)",
                ct_id,
                f"Chị Mai E2E {tag}",
                "0903456789",
                f"mai.{tag.lower()}@example.com",
                {"dia_chi": "18 Đồng Khởi, Phường Bến Nghé, Quận 1, TP Hồ Chí Minh"},
            )
            for cp_id, cv_id, suffix in [(cp_1, conv_1, "A"), (cp_2, conv_2, "B")]:
                await conn.execute(
                    "INSERT INTO contact_points (id, contact_id, channel_account_id, external_user_id) VALUES ($1, $2, $3, $4)",
                    cp_id,
                    ct_id,
                    acc_id,
                    f"usr-{tag}-{suffix}",
                )
                await conn.execute(
                    "INSERT INTO conversations (id, account_id, contact_id, contact_point_id, channel, nen_tang, external_id, customer_name, customer_ref, mode) "
                    "VALUES ($1, $2, $3, $4, 'webchat', 'webchat', $5, $6, $5, 'human')",
                    cv_id,
                    acc_id,
                    ct_id,
                    cp_id,
                    f"cv-{tag}-{suffix}",
                    f"Chị Mai E2E {tag}",
                )

        return {
            "protected": protected,
            "acc_id": str(acc_id),
            "contact_id": str(ct_id),
            "contact_name": f"Chị Mai E2E {tag}",
            "conv_1": str(conv_1),
            "conv_2": str(conv_2),
            "roles": [str(v[0]) for v in roles.values()],
            "u_admin_id": str(u_admin_id),
            "sub_user_ids": [str(v[0]) for v in users.values()],
            "user_admin": user_admin,
            "usernames": {k: v[1] for k, v in users.items()},
        }
    finally:
        await conn.close()


async def _cleanup_pg_users(dsn: str, fx: dict[str, Any]) -> None:
    conn = await asyncpg.connect(dsn)
    try:
        after = await conn.fetchval("SELECT to_jsonb(o)::text FROM orders o WHERE ma_don='AS2611262000164YS'")
        assert after == fx["protected"], "Bằng chứng TEST-17-01 bị thay đổi!"
    finally:
        sub_uids = fx["sub_user_ids"]
        all_uids = [fx["u_admin_id"], *sub_uids]
        await conn.execute("DELETE FROM phien WHERE nguoi_dung_id = ANY($1::uuid[])", all_uids)
        await conn.execute("DELETE FROM account_memberships WHERE account_id = $1::uuid", fx["acc_id"])
        await conn.execute("DELETE FROM nguoi_dung_vai_tro WHERE nguoi_dung_id = ANY($1::uuid[])", sub_uids)
        await conn.execute("DELETE FROM nguoi_dung WHERE id = ANY($1::uuid[])", sub_uids)
        # Giữ bản ghi tham chiếu FK cho sổ chỉ-thêm payment_transactions nhưng vô hiệu hóa mật khẩu và khóa tài khoản ngay sau test
        await conn.execute("UPDATE nguoi_dung SET khoa = true, mat_khau_bam = 'x' WHERE id = $1::uuid", fx["u_admin_id"])
        await conn.execute("DELETE FROM vai_tro_quyen WHERE vai_tro_id = ANY($1::uuid[])", fx["roles"])
        await conn.execute("DELETE FROM vai_tro WHERE id = ANY($1::uuid[])", fx["roles"])
        await conn.close()


def _dang_nhap(page: Any, expect_fn: Any, base_url: str, username: str, password: str) -> None:
    page.goto(base_url)
    page.locator('#loginform input[name="ten_dang_nhap"]').wait_for(timeout=15000)
    page.locator('#loginform input[name="ten_dang_nhap"]').fill(username)
    page.locator('#loginform input[name="mat_khau"]').fill(password)
    page.locator('#loginform button[type="submit"]').click()
    expect_fn(page.locator("#cong")).to_have_class("cong is-off", timeout=15000)


def test_wp_cm_08_don_hang_e2e_playwright(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    import uvicorn
    from playwright.sync_api import expect, sync_playwright
    from poc_client import COMPANY, PL_RETAIL, ErpPocClient
    from poc_safety import EXPECTED_SITE, EXPECTED_URL, assert_poc_isolation

    from agent import cau_hinh_dong, db
    from agent.config import settings
    from agent.main import app
    from scripts.chay_uat_kiemthu import _doc_cap_khoa, _tim_tep_token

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

    shots_dir = Path(os.getenv("WP_CM_08_SCREENSHOT_DIR") or (tmp_path / "wp_cm_08_p3_shots"))
    shots_dir.mkdir(parents=True, exist_ok=True)

    tag = uuid4().hex[:6].upper()
    ephemeral_pw = secrets.token_urlsafe(18)
    ton_pg_before = asyncio.run(_pg_ton_kho_snapshot(dsn))

    sku_a = _tao_sku_sandbox(erp, COMPANY, PL_RETAIL, f"CM08P3-{tag}-A", f"Kem Dưỡng Phục Hồi {tag}", 220_000, 20)
    sku_b = _tao_sku_sandbox(erp, COMPANY, PL_RETAIL, f"CM08P3-{tag}-B", f"Tinh Chất Cấp Ẩm {tag}", 180_000, 15)
    fx = asyncio.run(_setup_pg_fixtures(dsn, tag, ephemeral_pw))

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

    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    base_url = f"http://127.0.0.1:{sock.getsockname()[1]}"
    server = uvicorn.Server(uvicorn.Config(app, log_level="error"))
    thread = threading.Thread(target=lambda: server.run(sockets=[sock]), daemon=True)
    thread.start()

    try:
        for _ in range(100):
            if server.started:
                break
            time.sleep(0.05)
        assert server.started

        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            ctx = browser.new_context(viewport={"width": 1440, "height": 900})
            page = ctx.new_page()
            js_errors: list[str] = []
            page.on("pageerror", lambda e: js_errors.append(str(e)))

            # 1. Đăng nhập tài khoản quản trị tạm -> Kiểm chứng Sản phẩm (0 regression) & Kho (KPI Giá trị tồn ước tính)
            _dang_nhap(page, expect, base_url, fx["user_admin"], ephemeral_pw)

            page.locator('button[data-view="sanpham"]').click()
            expect(page.locator("#sp-danh-sach")).to_be_visible(timeout=15000)
            page.locator("#sp-danh-sach .nhan-loc__nut").click()
            expect(page.locator("#sp-danh-sach .sp-loc-pop")).to_be_visible()
            page.locator("#sp-danh-sach .nhan-loc__nut").click()

            page.locator('button[data-view="kho"]').click()
            expect(page.locator(".kho-table")).to_be_visible(timeout=15000)
            r_kho_api = page.request.get(f"{base_url}/api/kho-quan-tri/ton-kho?limit=5&offset=0")
            assert r_kho_api.status == 200
            gia_tri_api = int(r_kho_api.json()["kpis"]["gia_tri_ton_uoc_tinh_vnd"])
            cards_kho_txt = page.locator("#khoCards").inner_text()
            assert f"{gia_tri_api:,}".replace(",", ".") in cards_kho_txt

            # 2. Mở màn Đơn hàng: 4 KPI, bảng 9 cột, bộ lọc Accordion 8 trục + Kênh
            page.locator('button[data-view="donhang"]').click()
            expect(page.locator("#orderKpi .readout__cell")).to_have_count(4, timeout=15000)
            expect(page.locator("#dhNutTaoDon")).to_be_visible()

            page.locator("#dhNutLoc").click()
            expect(page.locator("#dhPopLoc")).to_be_visible()
            for ten_nhom in (
                "Kênh tiếp nhận",
                "Phê duyệt",
                "Đơn thương mại",
                "Giữ hàng ERP",
                "Vận chuyển",
                "Thanh toán",
                "Đổi trả",
                "Hoàn tiền",
                "Đồng bộ ERP",
            ):
                expect(page.locator("#dhPopLoc")).to_contain_text(ten_nhom)
            page.locator('#dhPopLoc [data-sp-loc-acc="giu_hang"]').click()
            page.screenshot(path=str(shots_dir / "wp_cm_08_p3_02_bo_loc_accordion_8_truc_desktop.png"))
            page.locator("#dhNutLoc").click()

            # 3. Tạo báo giá sống (0 giữ hàng) -> Hủy hiệu lực khi đổi SL -> Tạo yêu cầu chờ duyệt (0 giữ hàng)
            assert _doc_ton_erp(erp, sku_a)["reserved_stock"] == 0

            page.locator("#dhNutTaoDon").click()
            expect(page.locator("#donTao")).to_be_visible()
            page.locator("#donTao [data-don-tim-ngucanh]").fill(fx["contact_name"])
            page.locator("#donTao [data-don-nut-tim-ngucanh]").click()
            expect(page.locator("#donTao [data-don-chon-khach]")).to_be_visible(timeout=10000)
            page.locator("#donTao [data-don-chon-khach]").select_option(fx["contact_id"])
            page.wait_for_timeout(300)
            if page.locator("#donTao [data-don-chon-conv]").count() > 0:
                page.locator("#donTao [data-don-chon-conv]").select_option(fx["conv_1"])

            page.locator('#donTao [name="khach_ten"]').fill(f"Người Nhận Hộ {tag}")
            page.locator('#donTao [name="khach_sdt"]').fill("0919888777")
            page.locator('#donTao [name="khach_dia_chi"]').fill("25 Nguyễn Huệ, Phường Bến Nghé, Quận 1, TP Hồ Chí Minh")

            page.locator("#donTaoTimSp").fill(sku_a)
            page.locator(f'#donTao [data-don-chon-sp="{sku_a}"]').click()
            page.locator("#donTaoTimSp").fill(sku_a)
            page.locator(f'#donTao [data-don-chon-sp="{sku_a}"]').click()
            expect(page.locator(f'#donTao [data-don-sl-nhap="{sku_a}"]')).to_have_value("2")

            page.locator("#donTao [data-don-ship-fee]").fill("30000")
            page.locator("#donTao [data-don-ship-disc]").fill("5000")
            page.locator("#donTao [data-don-tinh-baogia]").click()
            expect(page.locator("#donTao .dh-baogia-hop.is-valid")).to_be_visible(timeout=15000)
            expect(page.locator("#donTao .dh-baogia-hop")).to_contain_text("440.000")
            expect(page.locator("#donTao .dh-baogia-hop")).to_contain_text("465.000")
            page.screenshot(path=str(shots_dir / "wp_cm_08_p3_03_tao_don_bao_gia_song_desktop.png"))
            assert _doc_ton_erp(erp, sku_a)["reserved_stock"] == 0

            page.locator(f'#donTao [data-don-sl-tang="{sku_a}"]').click()
            expect(page.locator("#donTao .dh-baogia-hop.is-stale")).to_be_visible()
            page.locator(f'#donTao [data-don-sl-giam="{sku_a}"]').click()
            page.locator("#donTao [data-don-tinh-baogia]").click()
            expect(page.locator("#donTao .dh-baogia-hop.is-valid")).to_be_visible(timeout=15000)

            page.locator("#donTao [data-don-ghichu-xacnhan]").fill("Khách đồng ý chốt báo giá 2 hộp kem dưỡng qua chat")
            page.locator('#donTao [data-don-luu="cho_duyet"]').click()
            expect(page.locator("#donTao")).to_be_hidden(timeout=15000)
            expect(page.locator("#orderDetail")).to_be_visible(timeout=15000)
            expect(page.locator("#orderDetail")).to_contain_text("Chưa giữ hàng", timeout=15000)
            ma_don_1 = page.locator("#orderDetailTitle").inner_text().strip()
            assert _doc_ton_erp(erp, sku_a)["reserved_stock"] == 0

            page.locator("#orderDetail [data-odong]").first.click()
            expect(page.locator("#orderDetail")).to_be_hidden()
            page.locator("#orderSearch").fill(ma_don_1)
            expect(page.locator("#orders .dh-tr")).to_have_count(1, timeout=10000)
            assert page.locator("#orders .dh-table thead th").count() == 9
            assert page.locator("#orders .dh-tr > td .btn--halt").count() == 0
            page.screenshot(path=str(shots_dir / "wp_cm_08_p3_01_danh_sach_don_desktop_light.png"))

            # 4. Phê duyệt đơn chờ duyệt -> lập Sales Order + giữ 100% SRE + đối chiếu liên thông Kho <-> Đơn hàng
            page.locator("#orders .dh-tr [data-dh-xem]").first.click()
            expect(page.locator("#orderDetail")).to_be_visible()
            page.locator("#orderDetail [data-dh-ct-duyet]").click()
            expect(page.locator("#congHoi")).not_to_have_class("cong cong--hop is-off")
            page.locator("#hoiNut").click()
            expect(page.locator("#orderDetail")).to_contain_text("Đã giữ 100% (SRE)", timeout=20000)
            assert _doc_ton_erp(erp, sku_a)["reserved_stock"] == 2
            page.screenshot(path=str(shots_dir / "wp_cm_08_p3_04_chi_tiet_don_3_tab_desktop.png"))

            page.locator(f'#orderDetail [data-dh-mo-kho="{sku_a}"]').click()
            expect(page.locator("#khoModalChiTiet")).to_be_visible(timeout=15000)
            expect(page.locator("#khoModalChiTiet")).to_contain_text(sku_a)
            page.locator('#khoModalChiTiet [data-kho-ct-tab="don_giu"]').click()
            expect(page.locator("#khoModalChiTiet")).to_contain_text(ma_don_1, timeout=10000)
            page.locator(f'#khoModalChiTiet [data-kho-mo-don="{ma_don_1}"]').click()
            expect(page.locator("#orderDetail")).to_be_visible(timeout=15000)
            expect(page.locator("#orderDetailTitle")).to_have_text(ma_don_1)

            # 5. Chỉnh sửa đơn tại chỗ (In-place trong #orderDetail)
            page.locator("#orderDetail [data-dh-ct-sua]").click()
            expect(page.locator("#orderDetail")).to_contain_text("Chỉnh sửa đơn hàng")
            page.locator('#orderDetail [name="khach_dia_chi"]').fill("99 Lê Duẩn, Phường Bến Nghé, Quận 1, TP Hồ Chí Minh")
            page.locator('#orderDetail [data-don-truong="amendReason"]').fill("Khách nhờ đổi địa chỉ nhận tại văn phòng")
            page.locator('#orderDetail [data-don-luu="sua_giao_hang"]').click()
            expect(page.locator('#orderDetail [data-otab="tong_quan"]')).to_be_visible(timeout=20000)
            expect(page.locator("#orderDetail")).to_contain_text("99 Lê Duẩn", timeout=15000)
            assert _doc_ton_erp(erp, sku_a)["reserved_stock"] == 2

            page.locator("#orderDetail [data-dh-ct-sua]").click()
            page.locator(f'#orderDetail [data-don-sl-tang="{sku_a}"]').click()
            page.locator("#orderDetail [data-don-ship-fee]").fill("20000")
            page.locator("#orderDetail [data-don-tinh-baogia]").click()
            expect(page.locator("#orderDetail .dh-so-sanh-luoi")).to_be_visible(timeout=15000)
            expect(page.locator("#orderDetail .dh-so-sanh-luoi")).to_contain_text("Trước chỉnh sửa")
            expect(page.locator("#orderDetail .dh-so-sanh-luoi")).to_contain_text("Sau báo giá mới")
            page.locator('#orderDetail [data-don-truong="amendReason"]').fill("Khách đặt tăng lên 3 hộp và ưu đãi phí ship")
            page.locator("#orderDetail [data-don-ghichu-xacnhan]").fill("Khách xác nhận tăng số lượng lên 3 hộp tổng 675.000đ")
            page.screenshot(path=str(shots_dir / "wp_cm_08_p3_05_sua_don_tai_cho_so_sanh_desktop.png"))
            page.locator('#orderDetail [data-don-luu="sua_san_pham"]').click()
            expect(page.locator('#orderDetail [data-otab="tong_quan"]')).to_be_visible(timeout=25000)
            expect(page.locator("#orderDetail")).to_contain_text("675.000", timeout=20000)
            assert _doc_ton_erp(erp, sku_a)["reserved_stock"] == 3

            # 6. Ghi nhận thanh toán một phần & toàn bộ phần còn lại
            page.locator("#orderDetail [data-dh-ct-thu-tien]").click()
            expect(page.locator("#dhModalThanhToan")).to_be_visible()
            page.locator("#dhModalThanhToan [data-tt-sotien]").fill("200000")
            expect(page.locator("#dhModalThanhToan [data-tt-dukien]")).to_contain_text("Thanh toán một phần")
            page.locator("#dhModalThanhToan [data-tt-thamchieu]").fill(f"UNC-{tag}-01")
            page.screenshot(path=str(shots_dir / "wp_cm_08_p3_06_ghi_nhan_thanh_toan_desktop.png"))
            page.locator("#dhModalThanhToan [data-tt-xacnhan]").click()
            expect(page.locator("#dhModalThanhToan")).to_be_hidden(timeout=15000)
            expect(page.locator("#orderDetail")).to_contain_text("Thanh toán một phần")

            page.locator("#orderDetail [data-dh-ct-thu-tien]").click()
            expect(page.locator("#dhModalThanhToan")).to_be_visible()
            page.locator("#dhModalThanhToan [data-tt-dien-het]").click()
            expect(page.locator("#dhModalThanhToan [data-tt-sotien]")).to_have_value("475000")
            page.locator("#dhModalThanhToan [data-tt-xacnhan]").click()
            expect(page.locator("#dhModalThanhToan")).to_be_hidden(timeout=15000)
            expect(page.locator("#orderDetail")).to_contain_text("Đã thanh toán")

            # 7. Hủy đơn hàng đã thu tiền trước bàn giao -> nhả 100% SRE & ghi Cần hoàn tiền
            page.locator("#orderDetail [data-dh-ct-huy]").click()
            expect(page.locator("#dhModalHuyDon")).to_be_visible()
            expect(page.locator("#dhModalHuyDon")).to_contain_text("Cần hoàn tiền")
            page.locator("#dhModalHuyDon [data-huy-lydo]").select_option("Lý do khác")
            page.locator("#dhModalHuyDon [data-huy-mota]").fill("Khách đổi kế hoạch công tác nên xin hủy trước khi gửi hãng")
            page.screenshot(path=str(shots_dir / "wp_cm_08_p3_07_huy_don_va_nghia_vu_hoan_tien_desktop.png"))
            page.locator("#dhModalHuyDon [data-huy-xacnhan]").click()
            expect(page.locator("#dhModalHuyDon")).to_be_hidden(timeout=20000)
            expect(page.locator("#orderDetail")).to_contain_text("Đã hủy")
            expect(page.locator("#orderDetail")).to_contain_text("Cần hoàn tiền")
            assert _doc_ton_erp(erp, sku_a)["reserved_stock"] == 0
            page.locator("#orderDetail [data-odong]").first.click()

            # 8. Mở từ màn Hội thoại (+ Tạo đơn khóa khách & hội thoại) -> Xác nhận trực tiếp -> Xuất kho bàn giao -> Sổ SLE Kho
            page.goto(f"{base_url}/#/hoithoai?conv={fx['conv_2']}")
            page.locator("#btn-chitiet-ht").wait_for(timeout=15000)
            page.locator("#btn-chitiet-ht").click()
            page.locator("[data-tao-don-ht]").wait_for(timeout=10000)
            page.locator("[data-tao-don-ht]").click()
            expect(page.locator("#donTao")).to_be_visible()
            expect(page.locator("#donTao")).to_contain_text("Đã khóa")
            page.locator('#donTao [name="khach_dia_chi"]').fill("88 Đồng Khởi, Phường Bến Nghé, Quận 1, TP Hồ Chí Minh")

            page.locator("#donTaoTimSp").fill(sku_b)
            page.locator(f'#donTao [data-don-chon-sp="{sku_b}"]').click()
            page.locator("#donTao [data-don-tinh-baogia]").click()
            expect(page.locator("#donTao .dh-baogia-hop.is-valid")).to_be_visible(timeout=15000)
            page.locator("#donTao [data-don-ghichu-xacnhan]").fill("Khách chốt nhanh 1 chai tinh chất từ màn hội thoại")
            page.locator("#donTaoGui").click()
            expect(page.locator("#donTao")).to_be_hidden(timeout=20000)
            assert _doc_ton_erp(erp, sku_b)["reserved_stock"] == 1

            page.locator("#convo-drawer-don-list [data-open-order]").first.wait_for(timeout=10000)
            oid_2 = page.locator("#convo-drawer-don-list [data-open-order]").first.get_attribute("data-open-order")
            page.locator("#convo-drawer-don-list [data-open-order]").first.click()
            expect(page.locator("#orderDetail")).to_be_visible(timeout=15000)
            expect(page.locator('#orderDetail [data-otab="tong_quan"]')).to_be_visible(timeout=15000)
            ma_don_2 = page.locator("#orderDetailTitle").inner_text().strip()

            page.locator("#orderDetail [data-dh-ct-ban-giao]").click()
            expect(page.locator("#dhModalBanGiao")).to_be_visible()
            page.locator("#dhModalBanGiao [data-bg-ma]").fill(f"BB-HANDOFF-{tag}")
            page.locator("#dhModalBanGiao [data-bg-xacnhan]").click()
            expect(page.locator("#dhModalBanGiao")).to_be_hidden(timeout=20000)
            expect(page.locator("#orderDetail")).to_contain_text("Đã xuất kho")
            assert page.locator("#orderDetail [data-dh-ct-sua]").count() == 0
            assert page.locator("#orderDetail [data-dh-ct-huy]").count() == 0

            page.evaluate("document.documentElement.dataset.theme = 'dark'")
            page.locator('#orderDetail [data-otab="lich_su"]').click()
            page.evaluate(
                """(info) => {
                    dhLuuLenhTreo({
                      idempotency_key: 'idem-demo-' + info.tag,
                      order_id: info.oid,
                      ma_don: info.ma,
                      command_type: 'deliver_order'
                    });
                }""",
                {"tag": tag, "oid": oid_2, "ma": ma_don_2},
            )
            ss_raw = page.evaluate("sessionStorage.getItem('cskh_don_lenh_treo')")
            assert "0903456789" not in ss_raw and "0919888777" not in ss_raw and "Chị Mai" not in ss_raw
            page.screenshot(path=str(shots_dir / "wp_cm_08_p3_08_khoi_phuc_doi_soat_va_lich_su_dark.png"))
            page.locator("#orderDetail [data-odong]").first.click()
            expect(page.locator("#dhBannerDoiSoat")).to_be_visible()
            page.locator("#dhBannerDoiSoat [data-dh-kiem-lenh-treo]").click()
            expect(page.locator("#dhBannerDoiSoat")).to_be_hidden(timeout=10000)

            page.locator('button[data-view="kho"]').click()
            page.locator('[data-ktab="bien_dong"]').click()
            expect(page.locator("#khoTabBienDong")).to_be_visible()
            page.locator("#khoBdSearch").fill(sku_b)
            expect(page.locator("#khoSo")).to_contain_text("Xuất bàn giao đơn", timeout=15000)
            page.locator("#khoSo .kho-bd-table [data-kho-bd-xem]").first.click()
            expect(page.locator("#khoModalBienDong")).to_be_visible()
            expect(page.locator("#khoModalBienDong")).to_contain_text(ma_don_2)
            page.locator("#khoModalBienDong [data-kho-bd-dong]").first.click()

            # 9. Mobile 390x844 Dark cho cả Kho và Đơn hàng
            page.set_viewport_size({"width": 390, "height": 844})
            page.locator('[data-ktab="ton_kho"]').click()
            expect(page.locator("#khoTabTon .dh-cards")).to_be_visible(timeout=10000)
            assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1")
            page.screenshot(path=str(shots_dir / "wp_cm_08_p3_10_kho_mobile_390x844_dark.png"))

            page.locator("#railMo").click()
            page.locator('button[data-view="donhang"]').click()
            page.locator("#orderReset").click()
            expect(page.locator("#orders .dh-cards")).to_be_visible(timeout=10000)
            assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1")
            page.screenshot(path=str(shots_dir / "wp_cm_08_p3_09_don_hang_mobile_390x844_dark.png"))

            # 10. Kiểm chứng RBAC chặt cho 3 tài khoản: don.doc, chỉ don.sua (không được tạo đơn mới!), và don.tao (không được duyệt đơn!)
            for role_key in ("doc", "sua", "tao"):
                c_sub = browser.new_context(viewport={"width": 1440, "height": 900})
                p_sub = c_sub.new_page()
                _dang_nhap(p_sub, expect, base_url, fx["usernames"][role_key], ephemeral_pw)
                p_sub.locator('button[data-view="donhang"]').click()
                expect(p_sub.locator("#orderKpi")).to_be_visible(timeout=15000)

                if role_key == "doc":
                    expect(p_sub.locator("#dhNutTaoDon")).to_be_hidden()
                    assert p_sub.locator("#orders [data-dh-sua]").count() == 0
                elif role_key == "sua":
                    expect(p_sub.locator("#dhNutTaoDon")).to_be_hidden()
                    r_403_bg = p_sub.request.post(
                        f"{base_url}/api/don-hang-thuong-mai/bao-gia",
                        data=json.dumps({"conversation_id": fx["conv_1"], "items": [{"item_code": sku_b, "qty": 1}]}),
                        headers={"Content-Type": "application/json"},
                    )
                    assert r_403_bg.status == 403
                    r_403_pend = p_sub.request.post(
                        f"{base_url}/api/don-hang-thuong-mai/yeu-cau-cho-duyet",
                        data=json.dumps(
                            {
                                "quote_token": "qt_khong_duoc_phep",
                                "khach_ten": "Test",
                                "khach_sdt": "0901234567",
                                "khach_dia_chi": "12 Lê Lợi, Phường Bến Thành, Quận 1, TP HCM",
                            }
                        ),
                        headers={"Content-Type": "application/json"},
                    )
                    assert r_403_pend.status == 403
                elif role_key == "tao":
                    expect(p_sub.locator("#dhNutTaoDon")).to_be_visible()
                    p_sub.locator("#dhNutTaoDon").click()
                    p_sub.locator("#donTao [data-don-nut-tim-ngucanh]").click()
                    expect(p_sub.locator("#donTao [data-don-chon-khach]")).to_be_visible(timeout=10000)
                    p_sub.locator("#donTao [data-don-chon-khach]").select_option(fx["contact_id"])
                    p_sub.wait_for_timeout(250)
                    if p_sub.locator("#donTao [data-don-chon-conv]").count() > 0:
                        p_sub.locator("#donTao [data-don-chon-conv]").select_option(fx["conv_1"])
                    p_sub.locator('#donTao [name="khach_sdt"]').fill("0903456789")
                    p_sub.locator('#donTao [name="khach_dia_chi"]').fill(
                        "18 Đồng Khởi, Phường Bến Nghé, Quận 1, TP Hồ Chí Minh"
                    )
                    p_sub.locator("#donTaoTimSp").fill(sku_b)
                    p_sub.locator(f'#donTao [data-don-chon-sp="{sku_b}"]').click()
                    p_sub.locator("#donTao [data-don-tinh-baogia]").click()
                    expect(p_sub.locator("#donTao .dh-baogia-hop.is-valid")).to_be_visible(timeout=15000)
                    p_sub.locator("#donTao [data-don-ghichu-xacnhan]").fill("Nhân viên bán hàng gửi yêu cầu chờ duyệt")
                    p_sub.locator('#donTao [data-don-luu="cho_duyet"]').click()
                    expect(p_sub.locator("#orderDetail")).to_be_visible(timeout=15000)
                    expect(p_sub.locator('#orderDetail [data-otab="tong_quan"]')).to_be_visible(timeout=15000)
                    assert p_sub.locator("#orderDetail [data-dh-ct-duyet]").count() == 0
                c_sub.close()

            assert not js_errors, f"Phát hiện lỗi JS trên trình duyệt: {js_errors}"
            browser.close()

        async def _verify_c360() -> dict[str, Any]:
            conn = await asyncpg.connect(dsn)
            try:
                r = await conn.fetchrow("SELECT display_name, phone FROM contacts WHERE id = $1::uuid", fx["contact_id"])
                return dict(r)
            finally:
                await conn.close()

        c360_after = asyncio.run(_verify_c360())
        assert c360_after["display_name"] == fx["contact_name"]
        assert c360_after["phone"] == "0903456789"

        ton_pg_after = asyncio.run(_pg_ton_kho_snapshot(dsn))
        assert ton_pg_after == ton_pg_before, f"Bảng ton_kho bị thay đổi: {ton_pg_before} != {ton_pg_after}"
    finally:
        server.should_exit = True
        thread.join(timeout=5)
        sock.close()
        asyncio.run(_cleanup_pg_users(dsn, fx))
