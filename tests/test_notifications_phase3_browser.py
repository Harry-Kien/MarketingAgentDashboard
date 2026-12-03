"""Playwright Chromium E2E trên kiemthu cho popup Chuông Thông báo (Giai đoạn 3).

RUN_NOTIF_BROWSER=1 DATABASE_URL=postgresql://agent:agent@127.0.0.1:5433/kiemthu .venv/bin/python -m pytest tests/test_notifications_phase3_browser.py -v --tb=short
"""
import asyncio
from contextlib import asynccontextmanager
import json
import os
from pathlib import Path
import socket
import threading
import time
from urllib.parse import urlsplit
from uuid import uuid4

import asyncpg
import pytest

from conftest import co_bat_trinh_duyet

pytestmark = pytest.mark.skipif(
    not co_bat_trinh_duyet("RUN_NOTIF_BROWSER"),
    reason="Opt-in Playwright E2E (đặt RUN_BROWSER_E2E=1 hoặc RUN_NOTIF_BROWSER=1)",
)


def test_notifications_phase3_desktop_and_mobile(monkeypatch, tmp_path):
    import uvicorn
    from playwright.sync_api import sync_playwright
    from agent import db
    from agent.api.routes import TEN_COOKIE
    from agent.config import settings
    from agent.core.xac_thuc import bam_token
    from agent.main import app
    from agent.migrations.runner import apply_all

    dsn = os.getenv("TEST_DATABASE_URL") or os.getenv("DATABASE_URL") or "postgresql://agent:agent@127.0.0.1:5433/kiemthu"
    assert urlsplit(dsn).path == "/kiemthu"

    admin_id = uuid4()
    limited_id = uuid4()
    acc_id = uuid4()
    acc_other_id = uuid4()
    contact_id = uuid4()
    cp_id = uuid4()
    conv_id = uuid4()
    conv_other_id = uuid4()
    order_id = uuid4()
    job_id = uuid4()

    token = uuid4().hex + uuid4().hex
    low_token = uuid4().hex + uuid4().hex
    marker = "TB3-" + uuid4().hex[:6]
    ma_don_test = f"DH-{marker}"
    shots = tmp_path / "uat_evidence_notifications_phase3"
    shots.mkdir(exist_ok=True)

    @asynccontextmanager
    async def lifespan(_):
        c = await asyncpg.connect(dsn)
        await c.set_type_codec("jsonb", encoder=json.dumps, decoder=json.loads, schema="pg_catalog")
        await apply_all(c)
        protected = await c.fetchval(
            "SELECT to_jsonb(o)::text FROM orders o WHERE ma_don='AS2611262000164YS'"
        )
        tx = c.transaction()
        await tx.start()
        lock = asyncio.Lock()

        class TransactionPool:
            def __getattr__(self, name):
                if name not in {"fetch", "fetchrow", "fetchval", "execute", "executemany"}:
                    raise AttributeError(name)

                async def call(*args, **kwargs):
                    async with lock:
                        return await getattr(c, name)(*args, **kwargs)

                return call

            @asynccontextmanager
            async def acquire(self):
                async with lock:
                    yield c

        db._pool = TransactionPool()
        try:
            for uid, tok, suffix in ((admin_id, token, "qt"), (limited_id, low_token, "nv")):
                await c.execute(
                    "INSERT INTO nguoi_dung(id, ten_dang_nhap, mat_khau_bam, ho_ten, vai_tro) "
                    "VALUES($1, $2, 'x', $3, 'nhan_vien')",
                    uid, marker + suffix, "Kiểm thử " + suffix.upper(),
                )
                await c.execute(
                    "INSERT INTO phien(token, nguoi_dung_id, het_han) VALUES($1, $2, now() + interval '1 hour')",
                    bam_token(tok), uid,
                )
            await c.execute(
                "INSERT INTO nguoi_dung_vai_tro(nguoi_dung_id, vai_tro_id) "
                "SELECT $1, id FROM vai_tro WHERE ten = 'Quản trị'",
                admin_id,
            )
            await c.execute(
                "INSERT INTO nguoi_dung_vai_tro(nguoi_dung_id, vai_tro_id) "
                "SELECT $1, id FROM vai_tro WHERE ten = 'Nhân viên'",
                limited_id,
            )
            await c.execute(
                "INSERT INTO channel_accounts(id, channel, display_name, external_account_id, status) "
                "VALUES($1, 'webchat', 'Web UAT TB3', $2, 'active')",
                acc_id, marker + "-1",
            )
            await c.execute(
                "INSERT INTO channel_accounts(id, channel, display_name, external_account_id, status) "
                "VALUES($1, 'zalo_personal', 'Zalo Ngoài Phạm Vi', $2, 'reauth_required')",
                acc_other_id, marker + "-2",
            )
            await c.execute("INSERT INTO contacts(id, display_name) VALUES($1, 'Chị Lan UAT')", contact_id)
            await c.execute(
                "INSERT INTO contact_points(id, contact_id, channel_account_id, external_user_id) "
                "VALUES($1, $2, $3, $4)",
                cp_id, contact_id, acc_id, marker + "-u1",
            )
            await c.execute(
                "INSERT INTO conversations(id, account_id, channel, external_id, customer_ref, customer_name, "
                "contact_id, contact_point_id, mode, status, state) "
                "VALUES($1, $2, 'webchat', $3, $3, 'Chị Lan UAT', $4, $5, 'human', 'escalated', 'open')",
                conv_id, acc_id, marker + "-c1", contact_id, cp_id,
            )
            # Hội thoại đã giải quyết để tạo thông báo ở trạng thái Đã xử lý
            cp2_id = uuid4()
            await c.execute(
                "INSERT INTO contact_points(id, contact_id, channel_account_id, external_user_id) "
                "VALUES($1, $2, $3, $4)",
                cp2_id, contact_id, acc_other_id, marker + "-u2",
            )
            await c.execute(
                "INSERT INTO conversations(id, account_id, channel, external_id, customer_ref, customer_name, "
                "contact_id, contact_point_id, mode, status, state, resolved_at) "
                "VALUES($1, $2, 'zalo_personal', $3, $3, 'Khách Đã Xong', $4, $5, 'human', 'resolved', 'resolved', now())",
                conv_other_id, acc_other_id, marker + "-c2", contact_id, cp2_id,
            )
            await c.execute(
                "INSERT INTO orders(id, ma_don, channel, khach_ten, khach_sdt, khach_dia_chi, items, tong_tien, trang_thai, conversation_id) "
                "VALUES($1, $2, 'webchat', 'Chị Lan UAT', '0909888777', '123 Lê Lợi, Q1', '[]', 450000, 'cho_duyet', $3)",
                order_id, ma_don_test, conv_id,
            )
            await c.execute(
                "INSERT INTO cong_viec(id, tieu_de, mo_ta, nguon, uu_tien, trang_thai, nguoi_nhan, conversation_id) "
                "VALUES($1, 'Gọi xác nhận đơn UAT', 'Xác nhận địa chỉ giao', 'don_hang', 'cao', 'moi', $2, $3)",
                job_id, admin_id, conv_id,
            )

            # Seed 22 thông báo cho Quản trị để kiểm tra phân trang "Xem thêm", các bộ lọc & điều hướng
            await c.execute(
                "INSERT INTO thong_bao(nguoi_nhan_id, loai, tieu_de, noi_dung, conversation_id, order_id, tao_luc) "
                "VALUES($1, 'can_duyet', $2, 'AI đã lên đơn vượt ngưỡng tự chốt — cần người duyệt.', $3, $4, now())",
                admin_id, f"Đơn {ma_don_test} chờ duyệt", conv_id, order_id,
            )
            await c.execute(
                "INSERT INTO thong_bao(nguoi_nhan_id, loai, tieu_de, noi_dung, conversation_id, tao_luc) "
                "VALUES($1, 'ai_chuyen_giao', 'AI chuyển hội thoại cho nhân viên', 'Khách hỏi thành phần sản phẩm.', $2, now() - interval '1 minute')",
                admin_id, conv_id,
            )
            await c.execute(
                "INSERT INTO thong_bao(nguoi_nhan_id, loai, tieu_de, noi_dung, cong_viec_id, tao_luc) "
                "VALUES($1, 'duoc_giao_viec', 'Bạn được giao một việc', 'Gọi xác nhận đơn UAT', $2, now() - interval '2 minute')",
                admin_id, job_id,
            )
            await c.execute(
                "INSERT INTO thong_bao(nguoi_nhan_id, loai, tieu_de, noi_dung, contact_id, da_doc_luc, tao_luc) "
                "VALUES($1, 'duoc_giao_khach', 'Bạn được giao phụ trách khách Chị Lan UAT', 'Phân công chăm sóc VIP', $2, now(), now() - interval '3 minute')",
                admin_id, contact_id,
            )
            await c.execute(
                "INSERT INTO thong_bao(nguoi_nhan_id, loai, tieu_de, noi_dung, conversation_id, da_doc_luc, tao_luc) "
                "VALUES($1, 'ai_chuyen_giao', 'AI chuyển hội thoại (đã xử lý)', 'Ca đã hoàn tất giải quyết.', $2, now(), now() - interval '4 minute')",
                admin_id, conv_other_id,
            )
            await c.execute(
                "INSERT INTO thong_bao(nguoi_nhan_id, loai, tieu_de, noi_dung, account_id, tao_luc) "
                "VALUES($1, 'kenh_can_xac_thuc', 'Kênh Zalo cá nhân cần xác thực lại', 'Mất phiên đăng nhập — cần quét QR lại.', $2, now() - interval '5 minute')",
                admin_id, acc_other_id,
            )
            for idx in range(18):
                await c.execute(
                    "INSERT INTO thong_bao(nguoi_nhan_id, loai, tieu_de, noi_dung, conversation_id, da_doc_luc, tao_luc) "
                    "VALUES($1, 'ai_chuyen_giao', $2, 'Lịch sử chuyển giao cũ đã xong.', $3, now(), now() - make_interval(mins => $4))",
                    admin_id, f"Lịch sử ca #{idx + 1}", conv_other_id, 10 + idx,
                )

            # Seed cho nhân viên thường ngoài phạm vi acc_other_id để kiểm RBAC
            await c.execute(
                "INSERT INTO thong_bao(nguoi_nhan_id, loai, tieu_de, noi_dung, conversation_id, tao_luc) "
                "VALUES($1, 'ai_chuyen_giao', 'AI chuyển hội thoại kênh ngoài', 'Cần xử lý', $2, now())",
                limited_id, conv_other_id,
            )
            yield
        finally:
            await tx.rollback()
            assert protected == await c.fetchval(
                "SELECT to_jsonb(o)::text FROM orders o WHERE ma_don='AS2611262000164YS'"
            )
            db._pool = None
            await c.close()

    monkeypatch.setattr(settings, "database_url", dsn)
    monkeypatch.setattr(app.router, "lifespan_context", lifespan)
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    base = f"http://127.0.0.1:{sock.getsockname()[1]}"
    server = uvicorn.Server(uvicorn.Config(app, log_level="error", timeout_graceful_shutdown=2))
    thread = threading.Thread(target=lambda: server.run(sockets=[sock]), daemon=True)
    thread.start()
    for _ in range(100):
        try:
            s = socket.create_connection(("127.0.0.1", sock.getsockname()[1]), timeout=0.2)
            s.close()
            break
        except OSError:
            time.sleep(0.05)

    try:
        with sync_playwright() as p:
            browser = p.chromium.launch()
            ctx = browser.new_context(viewport={"width": 1440, "height": 900})
            ctx.add_cookies([{
                "name": TEN_COOKIE, "value": token, "domain": "127.0.0.1",
                "path": "/", "httpOnly": True, "sameSite": "Lax",
            }])
            page = ctx.new_page()
            errs = []
            page.on("pageerror", lambda e: errs.append(str(e)))
            page.on("response", lambda r: errs.append(f"{r.status} {r.url}") if r.status >= 500 else None)

            page.goto(base, wait_until="domcontentloaded")
            page.wait_for_selector("#chuongNut")
            page.wait_for_function("() => Number(document.querySelector('#chuongSo')?.textContent || '0') === 4")

            # 1) Mở popup chuông trên desktop
            page.click("#chuongNut")
            page.wait_for_selector("#chuongKhung:not([hidden])")
            page.wait_for_selector("#chuongDs .chuong__dong")
            items_count = page.locator("#chuongDs .chuong__dong").count()
            assert items_count == 20
            assert page.locator("#chuongThem").is_visible()
            page.screenshot(path=str(shots / "desktop-bell-open.png"))

            # Bấm Xem thêm để tải nốt 4 dòng còn lại
            page.click("#chuongThem")
            page.wait_for_function("() => document.querySelectorAll('#chuongDs .chuong__dong').length === 24")

            # Lọc "Cần xử lý"
            page.click('[data-chuong-loc="can_xu_ly"]')
            page.wait_for_function("() => document.querySelectorAll('#chuongDs .chuong__dong').length === 4")
            page.screenshot(path=str(shots / "desktop-bell-can-xu-ly.png"))

            # 2) BUG-TB-02: Bấm thông báo đơn hàng -> chuyển sang màn Đơn hàng và mở thẳng side panel chi tiết đơn
            page.locator("#chuongDs .chuong__dong", has_text=ma_don_test).click()
            page.wait_for_selector('[data-view="donhang"].view.is-active')
            page.wait_for_selector("#orderDetail:not([hidden])")
            page.wait_for_function(
                f"() => (document.querySelector('#orderDetail')?.textContent || '').includes({json.dumps(ma_don_test)})"
            )
            page.screenshot(path=str(shots / "desktop-bell-order-panel.png"))

            # 3) Bấm thông báo hội thoại -> mở thẳng hội thoại
            page.click("#chuongNut")
            page.wait_for_selector("#chuongKhung:not([hidden])")
            page.click('[data-chuong-loc=""]')
            page.wait_for_selector("#chuongDs .chuong__dong")
            page.locator("#chuongDs .chuong__dong", has_text="Khách hỏi thành phần sản phẩm").click()
            page.wait_for_selector('[data-view="hoithoai"].view.is-active')
            page.wait_for_function(
                "() => (document.querySelector('#convdetail')?.textContent || '').includes('Chị Lan UAT')"
            )

            # 4) Bấm thông báo công việc -> mở thẳng chi tiết công việc
            page.click("#chuongNut")
            page.wait_for_selector("#chuongKhung:not([hidden])")
            page.locator("#chuongDs .chuong__dong", has_text="Gọi xác nhận đơn UAT").click()
            page.wait_for_selector('[data-tab="cv-danh-sach"].is-active, #cvxCt:not([hidden])')
            page.wait_for_function(
                "() => (document.querySelector('#cvxCt')?.textContent || '').includes('Gọi xác nhận đơn UAT')"
            )

            # 5) Mobile 390x844: kiểm tra popup chuông & điều hướng đơn hàng không tràn ngang
            mob = browser.new_context(viewport={"width": 390, "height": 844})
            mob.add_cookies([{
                "name": TEN_COOKIE, "value": token, "domain": "127.0.0.1",
                "path": "/", "httpOnly": True, "sameSite": "Lax",
            }])
            mp = mob.new_page()
            mp.on("pageerror", lambda e: errs.append(str(e)))
            mp.goto(base, wait_until="domcontentloaded")
            mp.wait_for_selector("#chuongNut")
            mp.click("#chuongNut")
            mp.wait_for_selector("#chuongKhung:not([hidden])")
            mp.wait_for_selector("#chuongDs .chuong__dong")
            ov = mp.evaluate("() => ({sw: document.documentElement.scrollWidth, iw: window.innerWidth, box: document.querySelector('#chuongKhung').getBoundingClientRect()})")
            assert ov["sw"] <= ov["iw"], ov
            assert ov["box"]["left"] >= 0 and ov["box"]["right"] <= 390.5, ov
            mp.screenshot(path=str(shots / "mobile-bell-open.png"))

            mp.locator("#chuongDs .chuong__dong", has_text=ma_don_test).click()
            mp.wait_for_selector("#orderDetail:not([hidden])")
            mp.wait_for_function(
                f"() => (document.querySelector('#orderDetail')?.textContent || '').includes({json.dumps(ma_don_test)}) "
                "&& getComputedStyle(document.querySelector('#orderDetail')).opacity === '1'"
            )
            mp.screenshot(path=str(shots / "mobile-bell-order-panel.png"))

            # 6) Kiểm tra tài khoản bị mất quyền không mở được thông báo ngoài phạm vi
            low = browser.new_context(viewport={"width": 1440, "height": 900})
            low.add_cookies([{
                "name": TEN_COOKIE, "value": low_token, "domain": "127.0.0.1",
                "path": "/", "httpOnly": True, "sameSite": "Lax",
            }])
            lp = low.new_page()
            lp.on("pageerror", lambda e: errs.append(str(e)))
            lp.goto(base, wait_until="domcontentloaded")
            lp.wait_for_selector("#chuongNut")
            lp.wait_for_function("() => Number(document.querySelector('#chuongSo')?.textContent || '0') === 0")
            lp.click("#chuongNut")
            lp.wait_for_selector("#chuongDs .chuong__dong.chuong__dong--khoa")
            khoa_text = lp.locator("#chuongDs .chuong__dong.chuong__dong--khoa").first.inner_text()
            assert "AI chuyển hội thoại kênh ngoài" not in khoa_text
            assert "Ngoài phạm vi" in khoa_text
            lp.locator("#chuongDs .chuong__dong.chuong__dong--khoa").first.click()
            lp.wait_for_function(
                "() => (document.querySelector('#toast')?.textContent || '').includes('không còn quyền')"
            )

            assert not errs, errs
            browser.close()
    finally:
        server.should_exit = True
        thread.join(timeout=5)


# =====================================================================
#  BA-TB-01 Playwright popup bộ đếm & bộ lọc (từ test_ba_tb_01_trang_thai_thong_bao.py)
# =====================================================================

from datetime import datetime, timedelta, timezone


def test_ba_tb_01_playwright_popup_bo_dem_va_bo_loc(monkeypatch):
    """Playwright thực tế trên kiemthu kiểm chứng badge, bộ lọc Cần xử lý vs Chưa đọc và Đã đọc hết."""
    dsn = (
        os.getenv("TEST_DATABASE_URL")
        or os.getenv("DATABASE_URL")
        or "postgresql://agent:agent@127.0.0.1:5433/kiemthu"
    )
    if urlsplit(dsn).path != "/kiemthu":
        pytest.skip("Cần Postgres kiemthu để chạy kiểm thử BA-TB-01")

    import uvicorn
    from playwright.sync_api import sync_playwright
    from agent import db
    from agent.api.routes import TEN_COOKIE
    from agent.config import settings
    from agent.core.xac_thuc import bam_token
    from agent.main import app

    uid = uuid4()
    ord_open = uuid4()
    ord_done = uuid4()
    tok = uuid4().hex + uuid4().hex
    marker = "TB01-" + uuid4().hex[:8]
    base_time = datetime(2026, 11, 21, 9, 0, 0, tzinfo=timezone.utc)

    @asynccontextmanager
    async def lifespan(_):
        c = await asyncpg.connect(dsn)
        await c.set_type_codec("jsonb", encoder=json.dumps, decoder=json.loads, schema="pg_catalog")
        protected = await c.fetchval("SELECT to_jsonb(o)::text FROM orders o WHERE ma_don='AS2611262000164YS'")
        tx = c.transaction()
        await tx.start()
        lock = asyncio.Lock()

        class TransactionPool:
            def __getattr__(self, name):
                if name not in {"fetch", "fetchrow", "fetchval", "execute", "executemany"}:
                    raise AttributeError(name)

                async def call(*args, **kwargs):
                    async with lock:
                        return await getattr(c, name)(*args, **kwargs)

                return call

            @asynccontextmanager
            async def acquire(self):
                async with lock:
                    yield c

        db._pool = TransactionPool()
        try:
            await c.execute(
                "INSERT INTO nguoi_dung(id,ten_dang_nhap,mat_khau_bam,ho_ten,vai_tro) VALUES($1,$2,'x',$3,'quan_tri')",
                uid, f"tb01_{marker.lower()}", f"Quản trị {marker}",
            )
            await c.execute(
                "INSERT INTO nguoi_dung_vai_tro(nguoi_dung_id,vai_tro_id) SELECT $1,id FROM vai_tro WHERE ten='Quản trị'",
                uid,
            )
            await c.execute(
                "INSERT INTO phien(token,nguoi_dung_id,het_han) VALUES($1,$2,now()+interval '2 hours')",
                bam_token(tok), uid,
            )
            await c.execute(
                "INSERT INTO orders(id,ma_don,channel,khach_ten,khach_sdt,khach_dia_chi,items,tong_tien,trang_thai) "
                "VALUES($1,$2,'webchat',$3,'0909111222','HCM','[]',100000,'cho_duyet')",
                ord_open, f"ORD-OPEN-{marker}", f"Khách Open {marker}",
            )
            await c.execute(
                "INSERT INTO orders(id,ma_don,channel,khach_ten,khach_sdt,khach_dia_chi,items,tong_tien,trang_thai) "
                "VALUES($1,$2,'webchat',$3,'0909111333','HCM','[]',100000,'da_chot')",
                ord_done, f"ORD-DONE-{marker}", f"Khách Done {marker}",
            )

            # 22 thông báo chưa đọc & cần xử lý (ord_open)
            for i in range(22):
                await c.execute(
                    "INSERT INTO thong_bao(nguoi_nhan_id,loai,tieu_de,noi_dung,order_id,tao_luc,khoa_chong_trung) "
                    "VALUES($1,'can_duyet',$2,'Cần duyệt',$3,$4,$5)",
                    uid, f"Đơn chờ duyệt {marker} #{i:02d}", ord_open,
                    base_time + timedelta(minutes=i), f"tb01:open:{i}",
                )
            # 1 thông báo ĐÃ XỬ LÝ nhưng CHƯA ĐỌC (ord_done)
            await c.execute(
                "INSERT INTO thong_bao(nguoi_nhan_id,loai,tieu_de,noi_dung,order_id,tao_luc,khoa_chong_trung) "
                "VALUES($1,'can_duyet',$2,'Đã duyệt rồi',$3,$4,$5)",
                uid, f"Đơn đã duyệt {marker}", ord_done,
                base_time + timedelta(minutes=30), "tb01:done",
            )
            # 1 thông báo THÔNG TIN (viec_huy) nhưng CHƯA ĐỌC
            await c.execute(
                "INSERT INTO thong_bao(nguoi_nhan_id,loai,tieu_de,noi_dung,tao_luc,khoa_chong_trung) "
                "VALUES($1,'viec_huy',$2,'Việc bị hủy',$3,$4)",
                uid, f"Thông tin hủy việc {marker}",
                base_time + timedelta(minutes=31), "tb01:info",
            )
            # Tổng: 24 thông báo; chua_doc = 24; can_xu_ly = 22.
            yield
        finally:
            await tx.rollback()
            assert protected == await c.fetchval("SELECT to_jsonb(o)::text FROM orders o WHERE ma_don='AS2611262000164YS'")
            db._pool = None
            await c.close()

    monkeypatch.setattr(settings, "database_url", dsn)
    monkeypatch.setattr(app.router, "lifespan_context", lifespan)
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    base = f"http://127.0.0.1:{sock.getsockname()[1]}"
    server = uvicorn.Server(uvicorn.Config(app, log_level="error", timeout_graceful_shutdown=2))
    thread = threading.Thread(target=lambda: server.run(sockets=[sock]), daemon=True)
    thread.start()
    try:
        for _ in range(100):
            if server.started:
                break
            time.sleep(0.05)

        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            ctx = browser.new_context(viewport={"width": 1440, "height": 900})
            ctx.add_cookies([{"name": TEN_COOKIE, "value": tok, "url": base}])
            page = ctx.new_page()
            errs = []
            page.on("pageerror", lambda e: errs.append(e.stack or str(e)))

            page.goto(base, wait_until="load")
            page.wait_for_function("() => Number(document.getElementById('chuongSo')?.textContent || '0') === 24")

            page.click("#chuongNut")
            page.wait_for_selector("#chuongKhung:not([hidden])")
            page.wait_for_function("() => document.querySelectorAll('#chuongDs .chuong__dong').length === 20")

            # Bộ đếm 2 tab độc lập: Cần xử lý = 22, Chưa đọc = 24
            assert page.locator('[data-chuong-so="can_xu_ly"]').inner_text().strip() == "22"
            assert page.locator('[data-chuong-so="chua_doc"]').inner_text().strip() == "24"

            # Dòng Thông tin không có nhãn Cần xử lý & không có chuong__huongdan
            info_row = page.locator("#chuongDs .chuong__dong", has_text=f"Thông tin hủy việc {marker}")
            assert "Thông tin" in info_row.inner_text()
            assert "Cần xử lý" not in info_row.inner_text()
            assert info_row.locator(".chuong__huongdan").count() == 0

            # Dòng đơn đã duyệt (da_xu_ly nhưng chưa đọc) có .is-moi và nhãn Đã xử lý
            done_row = page.locator("#chuongDs .chuong__dong", has_text=f"Đơn đã duyệt {marker}")
            assert "is-moi" in (done_row.get_attribute("class") or "")
            assert "Đã xử lý" in done_row.inner_text()

            # Bấm "Đã đọc hết" -> Chưa đọc về 0 (badge ẩn), Cần xử lý VẪN = 22
            page.click("#chuongDocHet")
            page.wait_for_function("() => document.getElementById('chuongSo').hidden === true")
            assert page.locator('[data-chuong-so="chua_doc"]').is_hidden()
            assert page.locator('[data-chuong-so="can_xu_ly"]').inner_text().strip() == "22"

            # Lọc Chưa đọc -> rỗng
            page.click('[data-chuong-loc="chua_doc"]')
            page.wait_for_function(
                "() => (document.getElementById('chuongDs')?.textContent || '').includes('Không có thông báo chưa đọc')"
            )
            assert page.locator("#chuongDs .chuong__dong").count() == 0

            # Lọc Cần xử lý -> vẫn tải đủ 20 + 2 = 22 dòng đã đọc nhưng chưa xử lý!
            page.click('[data-chuong-loc="can_xu_ly"]')
            page.wait_for_function("() => document.querySelectorAll('#chuongDs .chuong__dong').length === 20")
            page.click("#chuongThem")
            page.wait_for_function("() => document.querySelectorAll('#chuongDs .chuong__dong').length === 22")
            assert page.locator("#chuongThem").is_hidden()

            assert errs == []
            ctx.close()
            browser.close()
    finally:
        server.should_exit = True
        thread.join(timeout=5)
        try:
            sock.close()
        except OSError:
            pass


# =====================================================================
#  BA-TB-02 Playwright phân trang Tải thêm thông báo (từ test_ba_tb_02_thong_bao_tai_them.py)
# =====================================================================

def test_ba_tb_02_playwright_desktop_mobile_va_phan_trang(monkeypatch):
    """Kiểm tra toàn bộ luồng Tải thêm thông báo: 3 bộ lọc, keyset không trùng/sót,
    chống double-click, lỗi API giữ danh sách & thử lại, đổi bộ lọc giữa chừng,
    Desktop (1440x900) & Mobile (390x844), và không ảnh hưởng BA-UX-02."""
    dsn = (
        os.getenv("TEST_DATABASE_URL")
        or os.getenv("DATABASE_URL")
        or "postgresql://agent:agent@127.0.0.1:5433/kiemthu"
    )
    if urlsplit(dsn).path != "/kiemthu":
        pytest.skip("Cần Postgres kiemthu để chạy kiểm thử BA-TB-02")

    import uvicorn
    from playwright.sync_api import expect, sync_playwright
    from agent import db
    from agent.api.routes import TEN_COOKIE
    from agent.config import settings
    from agent.core.xac_thuc import bam_token
    from agent.main import app

    assert urlsplit(dsn).path == "/kiemthu"

    uid = uuid4()
    uid2 = uuid4()
    ord_id = uuid4()
    tok_desk = uuid4().hex + uuid4().hex
    tok_mob = uuid4().hex + uuid4().hex
    tok_sender = uuid4().hex + uuid4().hex
    marker = "TB02-" + uuid4().hex[:8]
    base_time = datetime(2026, 11, 20, 8, 0, 0, tzinfo=timezone.utc)

    # Giữ tập ID kiểm chứng keyset & chống trùng/sót
    all_ids: list[str] = []
    unread_ids: list[str] = []
    action_ids: list[str] = []
    page1_read_target_id: list[str] = []

    @asynccontextmanager
    async def lifespan(_):
        c = await asyncpg.connect(dsn)
        await c.set_type_codec("jsonb", encoder=json.dumps, decoder=json.loads, schema="pg_catalog")
        protected = await c.fetchval("SELECT to_jsonb(o)::text FROM orders o WHERE ma_don='AS2611262000164YS'")
        tx = c.transaction()
        await tx.start()
        lock = asyncio.Lock()

        class TransactionPool:
            def __getattr__(self, name):
                if name not in {"fetch", "fetchrow", "fetchval", "execute", "executemany"}:
                    raise AttributeError(name)

                async def call(*args, **kwargs):
                    async with lock:
                        return await getattr(c, name)(*args, **kwargs)

                return call

            @asynccontextmanager
            async def acquire(self):
                async with lock:
                    yield c

        db._pool = TransactionPool()
        try:
            await c.execute(
                "INSERT INTO nguoi_dung(id,ten_dang_nhap,mat_khau_bam,ho_ten,vai_tro) VALUES($1,$2,'x',$3,'quan_tri')",
                uid, f"tb02_{marker.lower()}", f"Quản trị {marker}",
            )
            await c.execute(
                "INSERT INTO nguoi_dung(id,ten_dang_nhap,mat_khau_bam,ho_ten,vai_tro) VALUES($1,$2,'x',$3,'quan_tri')",
                uid2, f"tb02_s_{marker.lower()}", f"Người gửi {marker}",
            )
            await c.execute(
                "INSERT INTO nguoi_dung_vai_tro(nguoi_dung_id,vai_tro_id) SELECT $1,id FROM vai_tro WHERE ten='Quản trị'",
                uid,
            )
            await c.execute(
                "INSERT INTO nguoi_dung_vai_tro(nguoi_dung_id,vai_tro_id) SELECT $1,id FROM vai_tro WHERE ten='Quản trị'",
                uid2,
            )
            await c.execute(
                "INSERT INTO phien(token,nguoi_dung_id,het_han) VALUES($1,$2,now()+interval '2 hours')",
                bam_token(tok_desk), uid,
            )
            await c.execute(
                "INSERT INTO phien(token,nguoi_dung_id,het_han) VALUES($1,$2,now()+interval '2 hours')",
                bam_token(tok_mob), uid,
            )
            await c.execute(
                "INSERT INTO phien(token,nguoi_dung_id,het_han) VALUES($1,$2,now()+interval '2 hours')",
                bam_token(tok_sender), uid2,
            )
            await c.execute(
                "INSERT INTO orders(id,ma_don,channel,khach_ten,khach_sdt,khach_dia_chi,items,tong_tien,trang_thai) "
                "VALUES($1,$2,'webchat',$3,'0909000111','1 Nguyễn Huệ','[]',120000,'cho_duyet')",
                ord_id, f"ORD-{marker}", f"Khách {marker}",
            )

            # Seed 24 thông báo:
            # - 24 dòng cho "Tất cả"
            # - 22 dòng chưa đọc (2 dòng cũ nhất đã đọc)
            # - 23 dòng cần xử lý (can_duyet trỏ ord_id ở trạng thái cho_duyet; 1 dòng thông tin viec_huy)
            for i in range(24):
                tid = uuid4()
                ts = base_time + timedelta(minutes=i)
                is_action = i > 0  # dòng 0 (cũ nhất) là viec_huy (thong_tin), 1..23 là can_duyet
                is_read = i < 2    # dòng 0..1 đã đọc, 2..23 chưa đọc (22 dòng)
                loai = "can_duyet" if is_action else "viec_huy"
                tieu_de = f"TB {marker} #{i:02d}"
                await c.execute(
                    "INSERT INTO thong_bao(id,nguoi_nhan_id,loai,tieu_de,noi_dung,order_id,tao_luc,da_doc_luc,khoa_chong_trung) "
                    "VALUES($1,$2,$3,$4,'Chi tiết kiểm thử',$5,$6,$7,$8)",
                    tid, uid, loai, tieu_de, ord_id if is_action else None, ts,
                    ts if is_read else None, f"tb02:{marker}:{i}",
                )
                all_ids.append(str(tid))
                if not is_read:
                    unread_ids.append(str(tid))
                if is_action:
                    action_ids.append(str(tid))
                if i == 15:
                    page1_read_target_id.append(str(tid))

            yield
        finally:
            await tx.rollback()
            assert protected == await c.fetchval("SELECT to_jsonb(o)::text FROM orders o WHERE ma_don='AS2611262000164YS'")
            db._pool = None
            await c.close()

    monkeypatch.setattr(settings, "database_url", dsn)
    monkeypatch.setattr(app.router, "lifespan_context", lifespan)
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    base = f"http://127.0.0.1:{port}"
    server = uvicorn.Server(uvicorn.Config(app, log_level="error", timeout_graceful_shutdown=2))
    thread = threading.Thread(target=lambda: server.run(sockets=[sock]), daemon=True)
    thread.start()
    try:
        for _ in range(100):
            if server.started:
                break
            time.sleep(0.05)

        # Kiểm tra API keyset + con_nua chính xác bằng httpx/requests trực tiếp với DB transaction đang chạy
        with sync_playwright() as pw:
            browser = pw.chromium.launch()

            # 1) Desktop 1440x900
            ctx = browser.new_context(viewport={"width": 1440, "height": 900})
            ctx.add_cookies([{"name": TEN_COOKIE, "value": tok_desk, "url": base}])
            page = ctx.new_page()
            page_errs = []
            page.on("pageerror", lambda e: page_errs.append(e.stack or str(e)))

            # Kiểm tra API trực tiếp qua request context: exact 20 items không báo con_nua giả nếu gioi_han=24
            r_exact = ctx.request.get(f"{base}/api/toi/thong-bao?gioi_han=24&bo_qua=0")
            assert r_exact.status == 200
            d_exact = r_exact.json()
            assert len(d_exact["thong_bao"]) == 24 and d_exact["con_nua"] is False

            page.goto(base, wait_until="load")
            page.wait_for_function("() => typeof _NAV !== 'undefined' && _NAV.sanSang === true")
            h_before = page.evaluate("_NAV.idx")

            # Mở popup chuông -> hiển thị 20 dòng gần nhất và nút "Tải thêm thông báo"
            page.click("#chuongNut")
            page.wait_for_selector("#chuongKhung:not([hidden])")
            page.wait_for_function("() => document.querySelectorAll('#chuongDs .chuong__dong').length === 20")
            assert page.locator("#chuongThem").is_visible()
            assert page.locator("#chuongThem").inner_text().strip() == "Tải thêm thông báo"

            # Gọi lỗi API ở lần bấm "Tải thêm thông báo" -> phải giữ nguyên 20 dòng, hiện lỗi & nút thử lại
            fail_once = {"hit": False}

            def fail_load_more(route):
                if "truoc_id=" in route.request.url and not fail_once["hit"]:
                    fail_once["hit"] = True
                    route.fulfill(status=500, content_type="application/json", body='{"detail":"Lỗi mạng tạm thời"}')
                else:
                    route.continue_()

            page.route("**/api/toi/thong-bao*", fail_load_more)
            page.click("#chuongThem")
            page.wait_for_selector("#chuongLoi:not([hidden])")
            assert page.locator("#chuongDs .chuong__dong").count() == 20
            assert page.locator("#chuongThem").is_visible() and page.locator("#chuongThem").is_enabled()
            assert "Tải thêm thông báo" in page.locator("#chuongThem").inner_text()
            page.unroute("**/api/toi/thong-bao*")

            # Chặn spam double-click + kiểm tra trạng thái "Đang tải…" + sinh thông báo MỚI ngay trong lúc tải thêm
            slow_calls = []

            def slow_load_more(route):
                if "truoc_id=" in route.request.url:
                    slow_calls.append(route.request.url)
                    time.sleep(0.35)
                route.continue_()

            # Sinh 1 thông báo MỚI thật sự (uid2 giao việc cho uid) NGAY TRONG LÚC ĐANG MỞ TRANG 1 (20 dòng):
            # nếu dùng OFFSET thuần, dòng cuối trang 1 bị đẩy sang trang 2 và hiển thị trùng!
            ctx_sender = browser.new_context()
            ctx_sender.add_cookies([{"name": TEN_COOKIE, "value": tok_sender, "url": base}])
            r_new = ctx_sender.request.post(
                f"{base}/api/cong-viec",
                data=json.dumps({"tieu_de": f"Việc mới đến {marker}", "nguoi_nhan": str(uid)}),
                headers={"content-type": "application/json"},
            )
            assert r_new.status == 201
            ctx_sender.close()

            page.route("**/api/toi/thong-bao*", slow_load_more)
            page.evaluate("""() => {
              const b = document.getElementById('chuongThem');
              b.click(); b.click(); b.click();
            }""")
            expect(page.locator("#chuongThem")).to_be_disabled()
            assert "Đang tải" in page.locator("#chuongThem").inner_text()
            page.wait_for_function("() => document.querySelectorAll('#chuongDs .chuong__dong').length === 24")
            assert len(slow_calls) == 1, f"Spam click chỉ được gửi 1 request: {slow_calls}"
            assert page.locator("#chuongThem").is_hidden()
            assert page.locator("#chuongLoi").is_hidden()
            ids_after_all = page.evaluate("() => [...document.querySelectorAll('#chuongDs [data-tb]')].map(e => e.dataset.tb)")
            assert set(ids_after_all) == set(all_ids) and len(ids_after_all) == 24
            page.unroute("**/api/toi/thong-bao*")

            # Tải thêm KHÔNG làm thay đổi trạng thái đọc hay cần xử lý (22 dòng ban đầu chưa đọc -> vẫn đúng 22)
            assert page.evaluate("() => document.querySelectorAll('#chuongDs .chuong__dong.is-moi').length") == 22

            # Chuyển sang "Cần xử lý" (23 dòng seed + 1 việc mới giao = 24 dòng): đặt lại phân trang 20 -> Tải thêm -> 24 -> ẩn nút
            page.click('[data-chuong-loc="can_xu_ly"]')
            page.wait_for_function("() => document.querySelectorAll('#chuongDs .chuong__dong').length === 20")
            assert page.locator("#chuongThem").is_visible()
            page.click("#chuongThem")
            page.wait_for_function("() => document.querySelectorAll('#chuongDs .chuong__dong').length === 24")
            assert page.locator("#chuongThem").is_hidden()
            ids_action = page.evaluate("() => [...document.querySelectorAll('#chuongDs [data-tb]')].map(e => e.dataset.tb)")
            assert set(action_ids).issubset(set(ids_action)) and len(ids_action) == 24

            # Chuyển sang "Chưa đọc" (22 dòng seed + 1 việc mới giao = 23 dòng): đánh dấu đã đọc 1 dòng ở trang 1 trong lúc đang xem, rồi bấm Tải thêm!
            # Nhờ keyset cursor (truoc_luc, truoc_id), trang 2 KHÔNG bị nhảy cóc mất 1 dòng ở ranh giới trang 1-2!
            page.click('[data-chuong-loc="chua_doc"]')
            page.wait_for_function("() => document.querySelectorAll('#chuongDs .chuong__dong').length === 20")
            assert page.locator("#chuongThem").is_visible()
            r_read = ctx.request.post(f"{base}/api/toi/thong-bao/{page1_read_target_id[0]}/da-doc")
            assert r_read.status == 200
            page.click("#chuongThem")
            page.wait_for_function("() => document.querySelectorAll('#chuongDs .chuong__dong').length === 23")
            assert page.locator("#chuongThem").is_hidden()
            ids_unread_loaded = page.evaluate("() => [...document.querySelectorAll('#chuongDs [data-tb]')].map(e => e.dataset.tb)")
            assert set(unread_ids).issubset(set(ids_unread_loaded)) and len(ids_unread_loaded) == 23

            # Đổi bộ lọc trong lúc một request Tải thêm của bộ lọc cũ đang chậm -> không bị response cũ ghi đè
            page.click('[data-chuong-loc=""]')
            page.wait_for_function("() => document.querySelectorAll('#chuongDs .chuong__dong').length === 20")

            def delay_all_more(route):
                if "truoc_id=" in route.request.url:
                    time.sleep(0.45)
                route.continue_()

            page.route("**/api/toi/thong-bao*", delay_all_more)
            page.click("#chuongThem")
            page.click('[data-chuong-loc="can_xu_ly"]')
            page.wait_for_function("() => document.querySelectorAll('#chuongDs .chuong__dong').length === 20")
            time.sleep(0.55)
            # Sau khi request Tải thêm cũ của Tất cả kết thúc, danh sách vẫn phải là 20 của Cần xử lý (không bị 25 của Tất cả ghi đè)
            assert page.locator("#chuongDs .chuong__dong").count() == 20
            assert page.evaluate("() => chuong.loc === 'can_xu_ly'")
            page.unroute("**/api/toi/thong-bao*")

            # Bảo toàn Hash Routing BA-UX-02: lọc & Tải thêm không làm thay đổi lịch sử trình duyệt; bấm dòng can_duyet vẫn đi tới đơn + 1 Back về đúng cũ
            assert page.evaluate("_NAV.idx") == h_before
            page.locator("#chuongDs .chuong__dong", has_text=f"TB {marker}").first.click()
            page.wait_for_function(f"() => location.hash === '#/donhang?order={ord_id}'")
            expect(page.locator("#orderDetail")).to_be_visible()
            page.go_back()
            page.wait_for_function("() => location.hash === '#/hoithoai'")
            assert page_errs == []
            ctx.close()

            # 2) Mobile 390x844 (có 25 dòng: 24 seed + 1 việc mới)
            ctx_mob = browser.new_context(viewport={"width": 390, "height": 844})
            ctx_mob.add_cookies([{"name": TEN_COOKIE, "value": tok_mob, "url": base}])
            p_mob = ctx_mob.new_page()
            mob_errs = []
            p_mob.on("pageerror", lambda e: mob_errs.append(e.stack or str(e)))
            p_mob.goto(base, wait_until="load")
            p_mob.wait_for_function("() => typeof _NAV !== 'undefined' && _NAV.sanSang === true")
            p_mob.click("#chuongNut")
            p_mob.wait_for_selector("#chuongKhung:not([hidden])")
            p_mob.wait_for_function("() => document.querySelectorAll('#chuongDs .chuong__dong').length === 20")
            assert p_mob.evaluate("document.getElementById('chuongKhung').getBoundingClientRect().right <= window.innerWidth + 1")
            assert p_mob.locator("#chuongThem").inner_text().strip() == "Tải thêm thông báo"
            p_mob.click("#chuongThem")
            p_mob.wait_for_function("() => document.querySelectorAll('#chuongDs .chuong__dong').length === 25")
            assert p_mob.locator("#chuongThem").is_hidden()
            assert mob_errs == []
            ctx_mob.close()

            browser.close()
    finally:
        server.should_exit = True
        thread.join(timeout=5)
        try:
            sock.close()
        except OSError:
            pass
