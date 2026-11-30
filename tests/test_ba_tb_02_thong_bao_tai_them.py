"""Kiểm thử BA-TB-02 — Chuẩn hóa nút 'Tải thêm thông báo' và phân trang chuông.

Chạy:
  DATABASE_URL=postgresql://agent:agent@127.0.0.1:5433/kiemthu \\
  TEST_DATABASE_URL=postgresql://agent:agent@127.0.0.1:5433/kiemthu \\
  PYTHONPATH=. .venv/bin/pytest -v tests/test_ba_tb_02_thong_bao_tai_them.py
"""
from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
import json
import os
import socket
import threading
import time
from urllib.parse import urlsplit
from uuid import uuid4

import asyncpg
import pytest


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
