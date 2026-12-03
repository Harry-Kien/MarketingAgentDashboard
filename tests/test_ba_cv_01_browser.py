"""Opt-in Chromium acceptance on kiemthu for BA-CV-01 (TC-CV-22..TC-CV-26).

RUN_CV_BROWSER=1 DATABASE_URL=postgresql://agent:agent@127.0.0.1:5433/kiemthu \
  .venv/bin/python -m pytest tests/test_ba_cv_01_browser.py -q
Creates only uniquely named local fixtures and deletes them in cleanup().
"""
from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
import os
from pathlib import Path
import socket
import threading
import time
from urllib.parse import urlsplit
import uuid

import asyncpg
import pytest

from conftest import co_bat_trinh_duyet

pytestmark = pytest.mark.skipif(
    not co_bat_trinh_duyet("RUN_CV_BROWSER"),
    reason="Opt-in Playwright E2E (đặt RUN_BROWSER_E2E=1 hoặc RUN_CV_BROWSER=1)",
)


def test_ba_cv_01_desktop_mobile(monkeypatch, tmp_path):
    import json
    import uvicorn
    from playwright.sync_api import sync_playwright, expect
    from agent import db
    from agent.config import settings
    from agent.core.xac_thuc import bam_token
    from agent.api.routes import TEN_COOKIE
    from agent.main import app

    dsn = os.getenv("TEST_DATABASE_URL") or os.getenv("DATABASE_URL") or "postgresql://agent:agent@127.0.0.1:5433/kiemthu"
    assert urlsplit(dsn).path == "/kiemthu", "Never run UI fixtures on production"

    marker = "CV01-" + uuid.uuid4().hex[:8]
    uid = uuid.uuid4()
    acc_id = uuid.uuid4()
    kh_id = uuid.uuid4()
    pt_id = uuid.uuid4()
    conv_id = uuid.uuid4()
    order_id = uuid.uuid4()
    cskh_task_id = uuid.uuid4()
    legacy_task_id = uuid.uuid4()
    outbox_id = uuid.uuid4()
    token = uuid.uuid4().hex + uuid.uuid4().hex

    shots = tmp_path / "uat_evidence_ba_cv_01_tinh_chinh"
    shots.mkdir(parents=True, exist_ok=True)

    async def setup():
        c = await asyncpg.connect(dsn)
        try:
            await c.execute(
                "INSERT INTO nguoi_dung (id, ten_dang_nhap, mat_khau_bam, ho_ten, vai_tro) "
                "VALUES ($1, $2, 'x', 'UI Tester BA-CV-01', 'quan_tri')",
                uid, marker,
            )
            await c.execute(
                "INSERT INTO nguoi_dung_vai_tro (nguoi_dung_id, vai_tro_id) "
                "SELECT $1, id FROM vai_tro WHERE ten = 'Quản trị'",
                uid,
            )
            await c.execute(
                "INSERT INTO phien (token, nguoi_dung_id, het_han) "
                "VALUES ($1, $2, now() + interval '1 hour')",
                bam_token(token), uid,
            )
            await c.execute(
                "INSERT INTO channel_accounts (id, channel, display_name, status, external_account_id) "
                "VALUES ($1, 'webchat', $2, 'active', $2)",
                acc_id, f"{marker}-ACC",
            )
            await c.execute(
                "INSERT INTO contacts (id, display_name, phone) VALUES ($1, $2, '0909888777')",
                kh_id, f"Khách {marker}",
            )
            await c.execute(
                "INSERT INTO contact_points (id, contact_id, channel_account_id, external_user_id) "
                "VALUES ($1, $2, $3, $4)",
                pt_id, kh_id, acc_id, f"pt-{marker}",
            )
            await c.execute(
                "INSERT INTO conversations (id, account_id, channel, external_id, customer_ref, "
                "customer_name, contact_id, contact_point_id, state, status, mode) "
                "VALUES ($1, $2, 'webchat', $3, $3, $4, $5, $6, 'open', 'assist', 'human')",
                conv_id, acc_id, f"conv-{marker}", f"Khách {marker}", kh_id, pt_id,
            )
            await c.execute(
                "INSERT INTO orders (id, ma_don, conversation_id, channel, khach_ten, khach_sdt, "
                "khach_dia_chi, items, tong_tien, trang_thai) "
                "VALUES ($1, $2, $3, 'webchat', $4, '0909888777', 'HN', $5::jsonb, 250000, 'moi')",
                order_id, f"DH-{marker}", conv_id, f"Khách {marker}",
                json.dumps([{"ma": "SP-CV", "ten": "Kem chống nắng", "so_luong": 1, "don_gia": 250000, "thanh_tien": 250000}]),
            )
            await c.execute(
                "INSERT INTO cong_viec (id, tieu_de, mo_ta, nhom_viec, uu_tien, trang_thai, "
                "conversation_id, contact_id, nguoi_giao, nguon) "
                "VALUES ($1, $2, 'Gọi xác nhận khung giờ nhận hàng', 'cskh', 'cao', 'moi', $3, $4, $5, 'nguoi')",
                cskh_task_id, f"[{marker}] Gọi lại tư vấn", conv_id, kh_id, uid,
            )
            await c.execute(
                "INSERT INTO cong_viec (id, tieu_de, uu_tien, trang_thai, nguoi_giao, nguon) "
                "VALUES ($1, $2, 'thap', 'moi', $3, 'nguoi')",
                legacy_task_id, f"[{marker}] Việc cũ không đối tượng", uid,
            )
            await c.execute(
                "INSERT INTO outbox_jobs (id, account_id, conversation_id, kind, idempotency_key, status, last_error) "
                "VALUES ($1, $2, $3, 'send_message', $4, 'dead', 'Demo lỗi gửi BA-CV-01')",
                outbox_id, acc_id, conv_id, f"dead-{marker}",
            )
        finally:
            await c.close()

    async def cleanup():
        c = await asyncpg.connect(dsn)
        try:
            await c.execute("DELETE FROM outbox_jobs WHERE id = $1", outbox_id)
            await c.execute("DELETE FROM thong_bao WHERE cong_viec_id IN (SELECT id FROM cong_viec WHERE tieu_de LIKE $1)", f"%{marker}%")
            await c.execute("DELETE FROM cong_viec WHERE id = ANY($1::uuid[]) OR tieu_de LIKE $2", [cskh_task_id, legacy_task_id], f"%{marker}%")
            await c.execute("DELETE FROM orders WHERE id = $1", order_id)
            await c.execute("DELETE FROM conversations WHERE id = $1", conv_id)
            await c.execute("DELETE FROM contact_points WHERE id = $1", pt_id)
            await c.execute("DELETE FROM contacts WHERE id = $1", kh_id)
            await c.execute("DELETE FROM channel_accounts WHERE id = $1", acc_id)
            await c.execute("DELETE FROM phien WHERE nguoi_dung_id = $1", uid)
            await c.execute("DELETE FROM nguoi_dung WHERE id = $1", uid)
        finally:
            await c.close()

    @asynccontextmanager
    async def test_lifespan(_):
        async def codec(c):
            await c.set_type_codec("jsonb", encoder=json.dumps, decoder=json.loads, schema="pg_catalog")
        pool = await asyncpg.create_pool(dsn, min_size=1, max_size=4, init=codec)
        db._pool = pool
        try:
            yield
        finally:
            await pool.close()
            db._pool = None

    asyncio.run(setup())
    monkeypatch.setattr(settings, "database_url", dsn)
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

            page_errors: list[str] = []
            console_errors: list[str] = []
            api_errors: list[str] = []
            page.on("pageerror", lambda e: page_errors.append(str(e)))
            page.on("console", lambda m: console_errors.append(m.text) if m.type == "error" else None)
            page.on(
                "response",
                lambda r: api_errors.append(f"{r.status} {r.url}")
                if r.url.startswith(base + "/api/") and r.status >= 400
                else None,
            )

            def guard(route):
                if not route.request.url.startswith(base + "/"):
                    route.fulfill(status=204, body="")
                else:
                    route.continue_()

            page.route("**/*", guard)

            # TC-CV-22: Desktop Tab 1 — Tổng quan ca trực
            page.goto(f"{base}/#/congviec/cv-ca-truc", wait_until="networkidle")
            expect(page.locator("#cv-ca-truc")).to_be_visible()
            expect(page.locator("#caCuaToi")).to_be_visible()
            expect(page.locator("#readout .readout__cell")).to_have_count(4)
            expect(page.locator("#cvCanChuY")).to_be_visible()
            expect(page.locator("#cvTrongCaPanel")).to_be_visible()
            expect(page.locator("#cvSuCoPanel")).to_be_visible()
            assert page.locator("#cvCanChuY .row").count() <= 5
            assert page.locator("#dsChet .row").count() <= 5
            assert page.locator("#dsChet [data-guilai]").count() >= 1
            assert page.locator("#dsChet [data-bochet]").count() >= 1
            assert "Chưa xếp ca" not in page.locator("#cvTrongCa").inner_text()
            assert page.locator("#pnVoChu").count() == 0
            assert page.locator("#queue").count() == 0
            assert page.locator('[data-gan="cv-ca-truc-viec"]').count() == 0
            assert "Hội thoại 24 giờ" not in page.locator("#readout").inner_text()

            # Đồng bộ bộ đếm: menu Công việc (#c-ca), tab Danh sách (#c-congviec), KPI ca trực
            kpi_cv = page.locator('[data-tq-di="cong_viec"] .readout__value').inner_text().strip()
            assert page.locator("#c-ca").inner_text().strip() == kpi_cv
            assert page.locator("#c-congviec").inner_text().strip() == kpi_cv
            page.screenshot(path=str(shots / "desktop-ca-truc.png"), full_page=True)

            # Click ô chỉ số "Công việc cần xử lý" -> chuyển sang Danh sách công việc lọc Cần xử lý
            page.locator('[data-tq-di="cong_viec"]').click()
            expect(page.locator("#cv-danh-sach")).to_be_visible()
            expect(page.locator("#cvxNhom")).to_be_visible()
            expect(page.locator("#cvxThanhLoc")).to_be_visible()
            expect(page.locator("#cvxDs")).to_be_visible()
            assert page.locator("#cvxNhanh").count() == 0
            nhom_chips = page.locator("#cvxNhom [data-cvx-nhom]")
            assert nhom_chips.count() == 3
            assert "Dữ liệu cũ" not in page.locator("#cvxNhom").inner_text()

            # Mở dropdown Bộ lọc, kiểm tra đầy đủ 5 tiêu chí + lọc dữ liệu cũ rồi đặt lại mặc định
            page.locator("#cvxBtnLoc").click()
            expect(page.locator("#cvxLocKhung")).to_be_visible()
            expect(page.locator("#cvxLocTrangThai")).to_be_visible()
            expect(page.locator("#cvxLocPhuTrach")).to_be_visible()
            expect(page.locator("#cvxUuTien")).to_be_visible()
            expect(page.locator("#cvxLocQuaHan")).to_be_visible()
            expect(page.locator("#cvxLocDuLieuCu")).to_be_visible()
            assert page.locator("#cvxLocTrangThai").input_value() == "can_xu_ly"

            page.locator("#cvxLocDuLieuCu").check()
            page.wait_for_timeout(350)
            expect(page.locator(f'#cvxDs [data-cv="{legacy_task_id}"]')).to_be_visible()
            page.screenshot(path=str(shots / "desktop-danh-sach-loc.png"), full_page=True)
            page.locator('[data-cvx-xoa-loc]').first.click()
            page.wait_for_timeout(350)
            expect(page.locator("#cvxLocKhung")).to_be_hidden()

            # TC-CV-23: Desktop Tab 2 — Tìm theo marker, Chi tiết & Form tạo
            page.locator("#cvxTim").fill(marker)
            page.wait_for_timeout(450)
            expect(page.locator(f'#cvxDs [data-cv="{cskh_task_id}"]')).to_be_visible()
            expect(page.locator(f'#cvxDs [data-cv="{legacy_task_id}"]')).to_be_visible()
            assert "Chưa cập nhật tiến độ" not in page.locator("#cvxDs").inner_text()
            page.screenshot(path=str(shots / "desktop-danh-sach.png"), full_page=True)

            # Mở chi tiết công việc CSKH
            page.locator(f'#cvxDs [data-cv="{cskh_task_id}"]').click()
            expect(page.locator("#cvxCt")).to_be_visible()
            expect(page.locator("#cvxCtTen")).to_contain_text(f"[{marker}] Gọi lại tư vấn")
            ct_txt = page.locator("#cvxCt").inner_text()
            assert "Khẩn cấp" in ct_txt
            assert "Cập nhật tiến độ" not in ct_txt
            assert "Tự phân công" not in ct_txt
            page.screenshot(path=str(shots / "desktop-chi-tiet.png"), full_page=True)

            # Mở Form Tạo việc (7 trường), chọn Đơn hàng & tạo task gắn DH-{marker}
            page.locator("#cvxThem").click()
            expect(page.locator("#cvxTao")).to_be_visible()
            page.locator('#cvxTaoForm label.cvx-ut-chon:has(input[name="nhom_viec"][value="don_hang"])').click()
            expect(page.locator("#cvxTaoHopDon")).to_be_visible()
            page.locator("#cvxTaoDon").fill(f"DH-{marker}")
            page.locator('#cvxTaoForm [name="tieu_de"]').fill(f"[{marker}] Kiểm đơn mới từ UI")
            page.locator('#cvxTaoForm [name="mo_ta"]').fill("Kiểm tra xác nhận COD")
            page.screenshot(path=str(shots / "desktop-tao-viec.png"), full_page=True)
            page.locator("#cvxTaoGui").click()
            expect(page.locator("#cvxTao")).to_be_hidden()
            expect(page.locator("#cvxCtTen")).to_contain_text(f"[{marker}] Kiểm đơn mới từ UI")

            # TC-CV-24 & TC-CV-26: Đơn hàng & Kho vẫn nguyên giao diện/CSS
            page.goto(f"{base}/#/donhang", wait_until="networkidle")
            expect(page.locator("#orderKpi .readout__cell")).to_have_count(4)
            page.locator("#orderSearch").fill(f"DH-{marker}")
            page.wait_for_timeout(450)
            page.locator("#orders [data-orow]").first.click()
            expect(page.locator("#orderDetailTitle")).to_contain_text(f"DH-{marker}")
            expect(page.locator(f'[data-don-tao-viec="{order_id}"]')).to_be_visible()
            page.screenshot(path=str(shots / "desktop-don-hang.png"))

            # Bấm "+ Tạo việc" từ Chi tiết đơn hàng -> form mở sẵn nhóm Đơn hàng + mã đơn
            page.locator(f'[data-don-tao-viec="{order_id}"]').click()
            expect(page.locator("#cvxTao")).to_be_visible()
            expect(page.locator("#cvxTaoLienKet")).to_contain_text(f"DH-{marker}")
            page.locator("[data-cvx-tao-dong]").first.click()
            expect(page.locator("#cvxTao")).to_be_hidden()

            page.goto(f"{base}/#/kho", wait_until="networkidle")
            expect(page.locator("#khoCards .readout__cell")).to_have_count(4)

            # TC-CV-25: Mobile 390x844 & 375x844 (Ca trực + Danh sách + Bộ lọc + Chi tiết overlay)
            for w in (390, 375):
                page.set_viewport_size({"width": w, "height": 844})
                page.goto(f"{base}/#/congviec/cv-ca-truc", wait_until="networkidle")
                expect(page.locator("#cv-ca-truc")).to_be_visible()
                assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1"), f"Overflow {w}px ca-truc"
                if w == 390:
                    page.screenshot(path=str(shots / "mobile-ca-truc.png"), full_page=True)

                page.goto(f"{base}/#/congviec/cv-danh-sach", wait_until="networkidle")
                page.locator("#cvxTim").fill(marker)
                page.wait_for_timeout(450)
                assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1"), f"Overflow {w}px danh-sach"
                if w == 390:
                    page.screenshot(path=str(shots / "mobile-danh-sach.png"), full_page=True)
                else:
                    page.locator("#cvxBtnLoc").click()
                    expect(page.locator("#cvxLocKhung")).to_be_visible()
                    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1"), "Overflow 375px filter open"
                    page.screenshot(path=str(shots / "mobile-375-danh-sach-loc.png"), full_page=True)
                    page.locator('[data-cvx-dong-loc]').click()

            page.locator(f'#cvxDs [data-cv="{cskh_task_id}"]').click()
            expect(page.locator("#cvxCt")).to_be_visible()
            page.wait_for_function(
                "() => getComputedStyle(document.querySelector('#cvxCt')).opacity === '1'"
            )
            assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1")
            page.screenshot(path=str(shots / "mobile-chi-tiet.png"))
            page.locator('#cvxCt [data-cvx-dong]').click()
            expect(page.locator("#cvxCt")).to_be_hidden()

            assert not page_errors, f"Page errors: {page_errors}"
            assert not console_errors, f"Console errors: {console_errors}"
            assert not api_errors, f"API errors: {api_errors}"
            browser.close()
    finally:
        server.should_exit = True
        thread.join(timeout=10)
        sock.close()
        asyncio.run(cleanup())
