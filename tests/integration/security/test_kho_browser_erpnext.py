"""Opt-in Chromium acceptance cho module Quản lý Kho B1-Lean (WP-CM-08 GĐ2) trên kiemthu + erpnext-kiemthu:8081
— BIẾN THỂ ERPNext của dashboard.

RUN_KHO_BROWSER=1 DATABASE_URL=postgresql://agent:agent@127.0.0.1:5433/kiemthu pytest tests/integration/security/test_kho_browser_erpnext.py -v
Tuyệt đối không đụng CSDL production marketing_agent, ERPNext :8080 hay bằng chứng TEST-17-01.

VÌ SAO LÀ TỆP RIÊNG: `test_kho_browser.py` cạnh đây canh màn Kho của biến thể
mặc định (kho Postgres, `index.html`). Màn Kho B1-Lean ở đây chỉ được phục vụ
khi `ERP_LOAI=erpnext` (`index-erpnext.html` + `/api/kho-quan-tri/*`), và CẦN
sandbox ERPNext đang chạy ở :8081 — không có thì `assert_poc_isolation` làm test
ĐỎ chứ không bỏ qua, kể cả khi chỉ đặt `RUN_BROWSER_E2E=1`.
"""
from __future__ import annotations

from tests.conftest import dsn_kiemthu_trinh_duyet
import asyncio
from contextlib import asynccontextmanager
import json
import os
import socket
import sys
import threading
import time
from urllib.parse import urlsplit
import uuid

import asyncpg
import pytest

from tests.conftest import co_bat_trinh_duyet

pytestmark = pytest.mark.skipif(
    not co_bat_trinh_duyet("RUN_KHO_BROWSER"),
    reason="Opt-in Playwright E2E (đặt RUN_BROWSER_E2E=1 hoặc RUN_KHO_BROWSER=1)",
)


def test_kho_erpnext_desktop_mobile(monkeypatch, tmp_path):
    import uvicorn
    from playwright.sync_api import expect, sync_playwright
    from agent import cau_hinh_dong, db
    from agent.api.routes import TEN_COOKIE
    from agent.config import settings
    from agent.security.xac_thuc import bam_token
    from agent.main import app
    from scripts.evaluation.chay_uat_kiemthu import POC_DIR, _doc_cap_khoa, _tim_tep_token

    if str(POC_DIR) not in sys.path:
        sys.path.insert(0, str(POC_DIR))
    from poc_safety import EXPECTED_SITE, EXPECTED_URL, assert_poc_isolation  # noqa: PLC0415

    assert_poc_isolation(
        url=EXPECTED_URL,
        site=EXPECTED_SITE,
        docker_project="erpnext-kiemthu",
        require_site_ready=True,
        expected_company="POC Cosmetics Co",
    )
    api_key, api_secret = _doc_cap_khoa(_tim_tep_token(None))

    dsn = dsn_kiemthu_trinh_duyet()
    assert urlsplit(dsn).path == "/kiemthu", "Never run UI fixtures on production"
    marker = "UXKHO-B1-" + uuid.uuid4().hex[:6].upper()
    uid, token = uuid.uuid4(), uuid.uuid4().hex + uuid.uuid4().hex
    shots = tmp_path / "uat_evidence_kho_b1"
    shots.mkdir(exist_ok=True)

    async def setup():
        c = await asyncpg.connect(dsn)
        try:
            protected = await c.fetchval("SELECT to_jsonb(o)::text FROM orders o WHERE ma_don='AS2611262000164YS'")
            ton_md5 = await c.fetchval(
                "SELECT md5(COALESCE(string_agg(ma || ':' || so_luong::text, '|' ORDER BY ma), '')) FROM ton_kho"
            )
            async with c.transaction():
                await c.execute(
                    "INSERT INTO nguoi_dung (id,ten_dang_nhap,mat_khau_bam,ho_ten,vai_tro) VALUES ($1,$2,'x','Kho UI B1 Test','quan_tri')",
                    uid, marker,
                )
                await c.execute(
                    "INSERT INTO nguoi_dung_vai_tro (nguoi_dung_id,vai_tro_id) SELECT $1,id FROM vai_tro WHERE ten='Quản trị'",
                    uid,
                )
                await c.execute(
                    "INSERT INTO phien (token,nguoi_dung_id,het_han) VALUES ($1,$2,now()+interval '1 hour')",
                    bam_token(token), uid,
                )
            return protected, ton_md5
        finally:
            await c.close()

    async def cleanup(protected, ton_md5_before):
        c = await asyncpg.connect(dsn)
        try:
            after = await c.fetchval("SELECT to_jsonb(o)::text FROM orders o WHERE ma_don='AS2611262000164YS'")
            assert after == protected, "TEST-17-01 evidence changed"
            ton_md5_after = await c.fetchval(
                "SELECT md5(COALESCE(string_agg(ma || ':' || so_luong::text, '|' ORDER BY ma), '')) FROM ton_kho"
            )
            assert ton_md5_after == ton_md5_before, "Bảng legacy ton_kho bị thay đổi!"
        finally:
            await c.execute("DELETE FROM phien WHERE nguoi_dung_id=$1", uid)
            await c.execute("DELETE FROM nguoi_dung_vai_tro WHERE nguoi_dung_id=$1", uid)
            await c.execute("DELETE FROM nguoi_dung WHERE id=$1", uid)
            await c.close()

    @asynccontextmanager
    async def test_lifespan(_):
        async def codec(c):
            await c.set_type_codec("jsonb", encoder=json.dumps, decoder=json.loads, schema="pg_catalog")
        pool = await asyncpg.create_pool(dsn, min_size=1, max_size=4, init=codec)
        db._pool = pool
        await cau_hinh_dong.nap()
        try:
            yield
        finally:
            await pool.close()
            db._pool = None

    protected, ton_md5_before = asyncio.run(setup())
    if not getattr(settings, "credential_master_keys", ""):
        monkeypatch.setattr(settings, "credential_master_keys", "1:MDEyMzQ1Njc4OWFiY2RlZjAxMjM0NTY3ODlhYmNkZWY=")
    monkeypatch.setattr(settings, "database_url", dsn)
    monkeypatch.setattr(settings, "erp_loai", "erpnext")
    monkeypatch.setattr(settings, "erpnext_url", "http://127.0.0.1:8081")
    monkeypatch.setattr(settings, "erpnext_api_key", api_key)
    monkeypatch.setattr(settings, "erpnext_api_secret", api_secret)
    monkeypatch.setattr(settings, "erp_ma_kho", "WH_MAIN - POC")
    monkeypatch.setattr(settings, "erp_pricelist", "POC-PL-RETAIL")
    monkeypatch.setattr(app.router, "lifespan_context", test_lifespan)

    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    base = f"http://127.0.0.1:{sock.getsockname()[1]}"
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
            browser = p.chromium.launch()
            context = browser.new_context(viewport={"width": 1440, "height": 900})
            context.add_cookies([{"name": TEN_COOKIE, "value": token, "url": base}])
            page = context.new_page()
            failures: list[str] = []
            page.on("pageerror", lambda e: failures.append(str(e)))
            # Chỉ cho phép request nội bộ tới app server (FastAPI phía server kết nối ERPNext :8081)
            page.route("**/*", lambda route: route.continue_() if route.request.url.startswith(base + "/") else route.abort())

            page.goto(base)
            # Máy chủ thử phải phục vụ đúng biến thể ERPNext; không thì mọi bộ chọn dưới đây trượt vì lý do sai.
            assert page.locator('script[src="/app-erpnext.js"]').count() == 1, "máy chủ thử không phục vụ index-erpnext.html"
            page.locator('button[data-view="kho"]').click()
            expect(page.locator(".kho-table")).to_be_visible(timeout=15000)
            expect(page.locator("#khoCards .readout__cell")).to_have_count(4)

            cards_txt = page.locator("#khoCards").inner_text()
            for kpi_lbl in ("Tổng SKU kho", "Hết khả dụng", "Đang khóa tồn", "Giá trị tồn ước tính"):
                assert kpi_lbl in cards_txt
            assert "tồn sống" not in cards_txt and "số sống" not in page.locator("#khoTabTon").inner_text()
            assert page.locator(".kho-table thead th").count() == 8
            assert page.locator(".kho-table thead th").first.evaluate("e => getComputedStyle(e).position") == "sticky"
            page.screenshot(path=str(shots / "desktop-kho-ton.png"), full_page=True)

            # Bảo đảm hộp thoại dùng chung hoiHop() của các module khác không bị ảnh hưởng
            other_ok = page.evaluate(
                """async () => {
                    const p = hoiHop({ tieu_de: 'Khác Kho', nut: 'Xác nhận' });
                    const ok = document.getElementById('hoiDongBtn').hidden
                        && document.getElementById('hoiHuyBtn').hidden
                        && !document.getElementById('hoiHuy').closest('.cong__note').hidden;
                    hoiDong(null);
                    await p;
                    return ok;
                }"""
            )
            assert other_ok is True

            # Bộ lọc Accordion ngay cạnh ô tìm kiếm (bao gồm tình trạng sap_het)
            page.locator("#khoNutLoc").click()
            expect(page.locator("#khoPopLoc")).to_be_visible()
            expect(page.locator("#khoPopLoc")).to_contain_text("Tình trạng tồn")
            page.locator('#khoPopLoc [data-sp-loc-acc="tinh_trang_ton"]').click()
            expect(page.locator('#khoPopLoc input[data-sp-loc-val="sap_het"]')).to_be_visible()
            page.locator("#khoNutLoc").click()
            expect(page.locator("#khoPopLoc")).to_be_hidden()

            # Modal Chi tiết tồn kho 3 tab
            page.locator(".kho-table [data-kho-xem]").first.click()
            expect(page.locator("#khoModalChiTiet")).to_be_visible()
            for tab_k in ("tong_quan", "don_giu", "lich_su"):
                page.locator(f'#khoModalChiTiet [data-kho-ct-tab="{tab_k}"]').click()
            page.locator("#khoModalChiTiet [data-kho-ct-dong]").first.click()
            expect(page.locator("#khoModalChiTiet")).to_have_class("cong cong--hop sp-modal-hop sp-modal-hop--kho-lon is-off")

            # Modal Nhập kho nhiều SKU & Modal Kiểm kê 3 trường mặc định
            page.locator("#khoNutNhapKho").click()
            expect(page.locator("#khoModalNhapKho")).to_be_visible()
            page.locator("#khoModalNhapKho [data-kho-nhap-dong]").first.click()

            page.locator("#khoNutKiemKe").click()
            expect(page.locator("#khoModalKiemKe")).to_be_visible()
            page.locator("#khoModalKiemKe [data-kho-kk-dong]").first.click()

            # Tab 2: Sổ biến động kho 6 cột
            page.locator('[data-ktab="bien_dong"]').click()
            expect(page.locator("#khoTabBienDong")).to_be_visible()
            expect(page.locator(".kho-bd-table")).to_be_visible(timeout=15000)
            assert page.locator(".kho-bd-table thead th").count() == 6

            # Mobile 390x844 Light & Dark: bố cục 4 thẻ KPI (3 thẻ nhỏ hàng 1 + Giá trị tồn hàng 2), hit-test card, modal & sổ biến động không tràn ngang
            page.set_viewport_size({"width": 390, "height": 844})
            page.locator('[data-ktab="ton_kho"]').click()
            expect(page.locator("#khoTabTon .dh-table-wrap")).to_be_hidden()
            expect(page.locator("#khoTabTon .dh-cards")).to_be_visible()
            kpi_boxes = page.evaluate(
                """() => [...document.querySelectorAll('#khoCards .readout__cell')]
                    .map(e => { const r = e.getBoundingClientRect(); return { y: Math.round(r.y), w: Math.round(r.width) }; })"""
            )
            assert len(kpi_boxes) == 4
            assert abs(kpi_boxes[0]["y"] - kpi_boxes[1]["y"]) <= 2 and abs(kpi_boxes[1]["y"] - kpi_boxes[2]["y"]) <= 2
            assert kpi_boxes[3]["y"] > kpi_boxes[0]["y"] and kpi_boxes[3]["w"] > kpi_boxes[0]["w"] * 2
            assert page.evaluate(
                """() => {
                    const c = document.querySelector('#khoRows .dh-card');
                    if (!c) return false;
                    c.scrollIntoView({ block: 'center' });
                    const r = c.getBoundingClientRect();
                    const hit = document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2);
                    return Boolean(hit && hit.closest('.dh-card'));
                }"""
            )
            assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1")
            page.screenshot(path=str(shots / "mobile-kho-ton-light.png"))

            page.locator("#khoNutKiemKe").click()
            expect(page.locator("#khoModalKiemKe")).to_be_visible()
            assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1")
            page.locator("#khoModalKiemKe [data-kho-kk-dong]").first.click()

            page.locator('[data-ktab="bien_dong"]').click()
            expect(page.locator("#khoSo .dh-cards")).to_be_visible()
            assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1")

            page.locator('[data-ktab="ton_kho"]').click()
            page.evaluate("document.documentElement.dataset.theme = 'dark'")
            assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1")
            page.screenshot(path=str(shots / "mobile-kho-ton-dark.png"))

            assert not failures, f"JS errors: {failures}"
            browser.close()
    finally:
        server.should_exit = True
        thread.join(timeout=5)
        asyncio.run(cleanup(protected, ton_md5_before))
