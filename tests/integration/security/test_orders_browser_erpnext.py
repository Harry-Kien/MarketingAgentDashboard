"""Opt-in Chromium acceptance cho module Đơn hàng thương mại B1-Lean (WP-CM-08 GĐ3) trên kiemthu
— BIẾN THỂ ERPNext của dashboard.

RUN_ORDER_BROWSER=1 DATABASE_URL=postgresql://agent:agent@127.0.0.1:5433/kiemthu pytest tests/integration/security/test_orders_browser_erpnext.py -q
Chỉ tạo fixture đơn hàng cục bộ theo marker riêng và dọn sạch 100% sau khi chạy; bảo toàn TEST-17-01.

VÌ SAO LÀ TỆP RIÊNG: `test_orders_browser.py` cạnh đây canh màn Đơn hàng của biến
thể mặc định (`index.html`, route `/api/orders/bang`). Màn ở đây — bảng 9 cột, bộ
lọc `#dhPopLoc`, modal chi tiết 2 tab, route `/api/don-hang-thuong-mai` — chỉ
được phục vụ khi `ERP_LOAI=erpnext` (`index-erpnext.html`). Chung một tệp thì bộ
chọn của màn này đè lên khẳng định của màn kia.
"""
from __future__ import annotations

from tests.conftest import dsn_kiemthu_trinh_duyet
import asyncio
from contextlib import asynccontextmanager
import json
import os
import socket
import threading
import time
from urllib.parse import urlsplit
import uuid

import asyncpg
import pytest

from tests.conftest import co_bat_trinh_duyet

pytestmark = pytest.mark.skipif(
    not co_bat_trinh_duyet("RUN_ORDER_BROWSER"),
    reason="Opt-in Playwright E2E (đặt RUN_BROWSER_E2E=1 hoặc RUN_ORDER_BROWSER=1)",
)


def test_orders_erpnext_desktop_mobile(monkeypatch, tmp_path):
    import uvicorn
    from playwright.sync_api import expect, sync_playwright
    from agent import db
    from agent.api.routes import TEN_COOKIE
    from agent.config import settings
    from agent.security.xac_thuc import bam_token
    from agent.main import app

    dsn = dsn_kiemthu_trinh_duyet()
    assert urlsplit(dsn).path == "/kiemthu", "Never run UI fixtures on production"
    marker = "UX-ORD-B1-" + uuid.uuid4().hex[:6].upper()
    uid, token = uuid.uuid4(), uuid.uuid4().hex + uuid.uuid4().hex
    ids = [uuid.uuid4() for _ in range(23)]
    shots = tmp_path / "uat_evidence_orders_b1"
    shots.mkdir(exist_ok=True)

    async def setup():
        c = await asyncpg.connect(dsn)
        tx = c.transaction()
        await tx.start()
        try:
            protected = await c.fetchval("SELECT to_jsonb(o)::text FROM orders o WHERE ma_don='AS2611262000164YS'")
            await c.execute(
                "INSERT INTO nguoi_dung (id,ten_dang_nhap,mat_khau_bam,ho_ten,vai_tro) VALUES ($1,$2,'x','Order UI B1 Test','quan_tri')",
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
            for i, oid in enumerate(ids):
                await c.execute(
                    """
                    INSERT INTO orders (
                        id, ma_don, channel, khach_ten, khach_sdt, khach_dia_chi, items,
                        tong_tien, phi_van_chuyen, goods_subtotal_vnd, goods_net_total_vnd, payable_total_vnd,
                        che_do_giao_dich, erp_ma_don, erp_order_revision,
                        trang_thai, trang_thai_phe_duyet, trang_thai_thuong_mai, trang_thai_giu_hang,
                        trang_thai_van_chuyen, trang_thai_thanh_toan, trang_thai_doi_tra,
                        trang_thai_hoan_tien, trang_thai_dong_bo,
                        ma_van_don, don_vi_van_chuyen, trang_thai_giao_hang, created_at
                    ) VALUES (
                        $1, $2, 'webchat', 'Khách kiểm thử B1', '0901234567', '12 Lê Lợi, Phường Bến Thành, Quận 1, TP HCM', $3::jsonb,
                        200000, 25000, 200000, 200000, 225000,
                        'b1_lean', 'SAL-ORD-' || $2, 1,
                        'da_chot', 'khong_can', 'da_xac_nhan', 'da_giu_du',
                        'giao_that_bai', 'chua_thanh_toan', 'khong_co',
                        'khong_can', 'da_dong_bo',
                        'GHN-' || $2, 'ghn', 'delivery_failed', now() + $4 * interval '1 second'
                    )
                    """,
                    oid,
                    f"{marker}-{i:02d}",
                    json.dumps([{"item_code": "UX-SP", "item_name": "Sản phẩm kiểm thử", "qty": 2, "price_list_rate_vnd": 100000, "net_line_total_vnd": 200000}]),
                    i,
                )
            await tx.commit()
            return protected
        except BaseException:
            await tx.rollback()
            raise
        finally:
            await c.close()

    async def cleanup(protected):
        c = await asyncpg.connect(dsn)
        try:
            after = await c.fetchval("SELECT to_jsonb(o)::text FROM orders o WHERE ma_don='AS2611262000164YS'")
            assert after == protected, "TEST-17-01 evidence changed"
        finally:
            await c.execute("DELETE FROM orders WHERE id=ANY($1::uuid[])", ids)
            await c.execute("DELETE FROM phien WHERE nguoi_dung_id=$1", uid)
            await c.execute("DELETE FROM nguoi_dung_vai_tro WHERE nguoi_dung_id=$1", uid)
            await c.execute("DELETE FROM nguoi_dung WHERE id=$1", uid)
            await c.close()

    @asynccontextmanager
    async def readonly_lifespan(_):
        async def codec(c):
            await c.set_type_codec("jsonb", encoder=json.dumps, decoder=json.loads, schema="pg_catalog")
        pool = await asyncpg.create_pool(
            dsn, min_size=1, max_size=4, init=codec,
            server_settings={"default_transaction_read_only": "on"},
        )
        db._pool = pool
        try:
            yield
        finally:
            await pool.close()
            db._pool = None

    protected = asyncio.run(setup())
    monkeypatch.setattr(settings, "database_url", dsn)
    monkeypatch.setattr(settings, "erp_loai", "erpnext")
    monkeypatch.setattr(app.router, "lifespan_context", readonly_lifespan)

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
            page.route(
                "**/*",
                lambda route: route.continue_()
                if (route.request.url.startswith(base + "/") and route.request.method in ("GET", "HEAD"))
                else route.abort(),
            )

            page.goto(base)
            # Máy chủ thử phải phục vụ đúng biến thể ERPNext; không thì mọi bộ chọn dưới đây trượt vì lý do sai.
            assert page.locator('script[src="/app-erpnext.js"]').count() == 1, "máy chủ thử không phục vụ index-erpnext.html"
            page.locator('button[data-view="donhang"]').click()
            expect(page.locator("#orderKpi .readout__cell")).to_have_count(4)
            assert page.locator("#orderKpi .readout__label").all_inner_texts() == [
                "Tổng đơn",
                "Đã xác nhận",
                "Đã giao hàng",
                "Cần xử lý",
            ]
            page.locator("#orderSearch").fill(marker)
            expect(page.locator("#orderSummary")).to_have_text("23 đơn khớp điều kiện lọc", timeout=10000)
            expect(page.locator("#orders")).to_have_attribute("aria-busy", "false")
            expect(page.locator("#orders .dh-table")).to_be_visible()
            assert page.locator("#orders .dh-table thead th").count() == 9
            assert page.locator("#orderToolbar").evaluate("e => getComputedStyle(e).position") == "sticky"
            assert page.locator("#orders .dh-table thead th").first.evaluate("e => getComputedStyle(e).position") == "sticky"
            expect(page.locator("#orders .dh-tr")).to_have_count(20)
            # Không đặt nút đỏ Hủy đơn trực tiếp ngoài dòng bảng
            assert page.locator("#orders .dh-tr > td .btn--halt").count() == 0
            page.screenshot(path=str(shots / "desktop-orders-list.png"), full_page=True)

            # Phân trang trang 2 -> còn 3 đơn
            page.locator('[data-opage="2"]').first.click()
            expect(page.locator("#orders .dh-tr")).to_have_count(3)
            page.locator('[data-opage="1"]').first.click()
            expect(page.locator("#orders .dh-tr")).to_have_count(20)

            # Bộ lọc Accordion 8 trục + Kênh
            page.locator("#dhNutLoc").click()
            expect(page.locator("#dhPopLoc")).to_be_visible()
            page.locator('#dhPopLoc [data-sp-loc-acc="thanh_toan"]').click()
            page.locator('#dhPopLoc input[data-sp-loc-val="da_thanh_toan"]').check()
            page.locator("#dhPopLoc [data-sp-loc-apply]").click()
            expect(page.locator("#orders")).to_contain_text("Không có đơn hàng")
            page.locator("#orderReset").click()
            page.locator("#orderSearch").fill(marker)
            expect(page.locator("#orderSummary")).to_have_text("23 đơn khớp điều kiện lọc")

            # Khoảng ngày không hợp lệ (Từ ngày > Đến ngày) -> chặn ngay tại client kèm thông báo rõ & phục hồi sạch khi Đặt lại
            page.locator("#orderFrom").fill("2099-12-31")
            page.locator("#orderFrom").dispatch_event("change")
            page.locator("#orderTo").fill("2099-01-01")
            page.locator("#orderTo").dispatch_event("change")
            expect(page.locator("#toast")).to_contain_text("Ngày bắt đầu không được lớn hơn ngày kết thúc")
            expect(page.locator("#orderTo")).to_have_value("")
            page.locator("#orderReset").click()
            page.locator("#orderSearch").fill(marker)
            expect(page.locator("#orderSummary")).to_have_text("23 đơn khớp điều kiện lọc")

            # Modal lớn Chi tiết đơn hàng đặt giữa 2 tab (Tổng quan + accordion Vận chuyển, Lịch sử)
            page.locator("#orders .dh-tr button.dh-act-icon[data-dh-xem]").first.click()
            expect(page.locator("#orderDetail")).to_be_visible()
            expect(page.locator("#orderDetailTitle")).to_be_visible()
            form_box = page.locator("#orderDetail .cong__form").bounding_box()
            assert form_box is not None and abs((form_box["x"] + form_box["width"] / 2) - 720) <= 24
            expect(page.locator('#orderDetail [data-otab]')).to_have_count(2, timeout=10000)
            page.locator('#orderDetail [data-dh-ship-acc] summary').click()
            expect(page.locator('#orderDetail [data-dh-ship-acc]')).to_contain_text("Thông tin vận đơn")
            for tab in ("tong_quan", "lich_su"):
                page.locator(f'#orderDetail [data-otab="{tab}"]').click()
                expect(page.locator(f'#orderDetail [data-otab="{tab}"]')).to_have_attribute("aria-selected", "true")
                page.screenshot(path=str(shots / f"desktop-order-{tab}.png"))
            page.keyboard.press("Escape")
            expect(page.locator("#orderDetail")).to_be_hidden()

            # Mobile 390x844 Light & Dark: hit-test card, chuyển đủ 2 tab chi tiết không tràn ngang
            page.set_viewport_size({"width": 390, "height": 844})
            expect(page.locator("#orders .dh-table-wrap")).to_be_hidden()
            expect(page.locator("#orders .dh-cards")).to_be_visible()
            expect(page.locator("#orders .dh-card")).to_have_count(20)
            assert page.evaluate(
                """() => {
                    const c = document.querySelector('#orders .dh-card');
                    if (!c) return false;
                    c.scrollIntoView({ block: 'center' });
                    const r = c.getBoundingClientRect();
                    const hit = document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2);
                    return Boolean(hit && hit.closest('.dh-card'));
                }"""
            )
            assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1")
            page.locator("#orders .dh-card [data-dh-xem]").first.click()
            expect(page.locator("#orderDetail")).to_be_visible()
            for tab in ("tong_quan", "lich_su"):
                page.locator(f'#orderDetail [data-otab="{tab}"]').click()
                expect(page.locator(f'#orderDetail [data-otab="{tab}"]')).to_have_attribute("aria-selected", "true")
            assert page.locator("#orderDetail .cong__form").evaluate("e => e.scrollWidth <= e.clientWidth + 1")
            assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1")
            page.evaluate("document.documentElement.dataset.theme = 'dark'")
            assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1")
            page.screenshot(path=str(shots / "mobile-order-detail-dark.png"))

            # Kiểm chứng đua bất đồng bộ (out-of-order responses), ẩn nút ghi khi chỉ có don.doc, và xử lý lỗi API [role=alert]
            races = page.evaluate(
                """async () => {
                    const original = api;
                    const detail = dhState.detail;
                    const checks = [];
                    try {
                        const savedPerms = state.toiQuyen;
                        state.toiQuyen = new Set(['don.doc']);
                        const footerReadOnly = dhVeChanChiTiet(detail);
                        checks.push(
                            !footerReadOnly.includes('data-dh-ct-huy')
                            && !footerReadOnly.includes('data-dh-ct-thu-tien')
                            && !footerReadOnly.includes('data-dh-ct-sua')
                            && !footerReadOnly.includes('data-dh-ct-duyet')
                        );
                        state.toiQuyen = savedPerms;

                        let pending = [];
                        api = () => new Promise(resolve => pending.push(resolve));
                        const a = dhTaiChiTiet('older', true, { lichSu: 'none' });
                        const b = dhTaiChiTiet('newer', true, { lichSu: 'none' });
                        pending[1]({ ...detail, order: { ...detail.order, id: 'newer', ma_don: 'NEWER' } });
                        await b;
                        pending[0]({ ...detail, order: { ...detail.order, id: 'older', ma_don: 'OLDER' } });
                        await a;
                        checks.push(dhState.openId === 'newer');

                        pending = [];
                        const closing = dhTaiChiTiet('closing', true, { lichSu: 'none' });
                        dhDongNgan({ lichSu: 'none' });
                        pending[0]({ ...detail, order: { ...detail.order, id: 'closing' } });
                        await closing;
                        checks.push(document.querySelector('#orderDetail').hidden === true);

                        pending = [];
                        api = (p) => {
                            if (String(p).startsWith('/don-hang-thuong-mai?')) {
                                return new Promise(resolve => pending.push(resolve));
                            }
                            return Promise.resolve({});
                        };
                        const first = loadOrders();
                        const second = loadOrders();
                        for (let i = 0; i < 10 && pending.length < 2; i++) {
                            await new Promise(r => setTimeout(r, 10));
                        }
                        pending[1]({ items: [], total: 2, kpis: detail.kpis || {} });
                        await second;
                        pending[0]({ items: [], total: 1, kpis: detail.kpis || {} });
                        await first;
                        checks.push(document.querySelector('#orderSummary').textContent === '2 đơn khớp điều kiện lọc');

                        api = async (p) => {
                            if (String(p).startsWith('/don-hang-thuong-mai?')) {
                                throw new Error('Lỗi kiểm thử kết nối');
                            }
                            return {};
                        };
                        await loadOrders();
                        checks.push(Boolean(document.querySelector('#orders [role=alert]')));
                        checks.push(document.querySelector('#orders').getAttribute('aria-busy') === 'false');
                    } finally {
                        api = original;
                    }
                    return checks;
                }"""
            )
            assert races == [True] * 6, f"Race/RBAC/error checks failed: {races}"

            assert not failures, f"JS errors: {failures}"
            browser.close()
    finally:
        server.should_exit = True
        thread.join(timeout=10)
        sock.close()
        asyncio.run(cleanup(protected))
