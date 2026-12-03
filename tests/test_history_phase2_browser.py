"""Real HTTP + PostgreSQL kiemthu, all fixtures rolled back; no live workers.

RUN_HISTORY_BROWSER=1 DATABASE_URL=.../kiemthu pytest this_file -q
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
    not co_bat_trinh_duyet("RUN_HISTORY_BROWSER"),
    reason="Opt-in Playwright E2E (đặt RUN_BROWSER_E2E=1 hoặc RUN_HISTORY_BROWSER=1)",
)


def test_history_phase2_desktop_mobile_rbac(monkeypatch, tmp_path):
    import uvicorn
    from playwright.sync_api import sync_playwright, expect
    from agent import db
    from agent.config import settings
    from agent.core.xac_thuc import bam_token
    from agent.main import app
    from agent.api.routes import TEN_COOKIE

    dsn = os.getenv("TEST_DATABASE_URL") or os.getenv("DATABASE_URL") or "postgresql://agent:agent@127.0.0.1:5433/kiemthu"
    assert urlsplit(dsn).path == '/kiemthu'
    admin, limited, kid, oid, role = [uuid4() for _ in range(5)]
    token, lowtoken = uuid4().hex + uuid4().hex, uuid4().hex + uuid4().hex
    marker = 'LSUI-' + uuid4().hex[:8]
    evidence = {}
    shots = tmp_path / 'uat_evidence_history_phase2'
    shots.mkdir(exist_ok=True)

    @asynccontextmanager
    async def lifespan(_):
        c = await asyncpg.connect(dsn)
        await c.set_type_codec('jsonb', encoder=json.dumps, decoder=json.loads, schema='pg_catalog')
        protected = await c.fetchval("SELECT to_jsonb(o)::text FROM orders o WHERE ma_don='AS2611262000164YS'")
        tx = c.transaction()
        await tx.start()
        lock = asyncio.Lock()

        class TransactionPool:
            def __getattr__(self, name):
                if name not in {'fetch', 'fetchrow', 'fetchval', 'execute', 'executemany'}:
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
            for uid, tok, suffix in ((admin,token,'admin'),(limited,lowtoken,'limited')):
                await c.execute("INSERT INTO nguoi_dung(id,ten_dang_nhap,mat_khau_bam,ho_ten,vai_tro) VALUES($1,$2,'x',$2,'nhan_vien')",uid,marker+suffix)
                await c.execute("INSERT INTO phien(token,nguoi_dung_id,het_han) VALUES($1,$2,now()+interval '1 hour')",bam_token(tok),uid)
            await c.execute("INSERT INTO nguoi_dung_vai_tro(nguoi_dung_id,vai_tro_id) SELECT $1,id FROM vai_tro WHERE ten='Quản trị'",admin)
            await c.execute("INSERT INTO channel_accounts(id,channel,display_name,external_account_id,status) VALUES($1,'webchat','Kênh kiểm thử lịch sử',$2,'active')",kid,marker)
            long_added = ['don.doc','don.sua','kho.doc','kho.sua','khach.doc','khach.sua','hoi_thoai.doc','hoi_thoai.tra_loi','cong_viec.doc','cong_viec.sua','bao_cao.doc','cau_hinh.doc']
            for i in range(25):
                for kind, ref, detail in [
                    ('vai_tro.sua',role,{'ten':'Vai trò lưu vết đã xóa','truoc':{'ten':'Vai trò lưu vết đã xóa','quyen':['don.doc','kenh.doc']},'sau':{'ten':'Vai trò lưu vết đã xóa','quyen':long_added},'them':long_added[1:],'bot':['kenh.doc']}),
                    ('nguoi_dung.vai_tro',limited,{'ten_dang_nhap':'Nhân viên kiểm thử','truoc':['Nhân viên'],'sau':['Điều phối'],'quyen_them':['kho.doc'],'quyen_bot':['don.doc']}),
                ]:
                    await c.execute("INSERT INTO events(kind,actor,ref_id,detail) VALUES($1,'Quản trị kiểm thử',$2,$3)",kind,ref,detail)
                for service, account in [('ghn',None),('webchat',kid)]:
                    await c.execute("INSERT INTO lich_su_ket_noi(dich_vu,truong,hanh_dong,bi_mat,sua_boi,account_id,doi_tuong,sua_luc) VALUES($1,'GHN_TOKEN','dat',true,'Quản trị kiểm thử',$2,$3,now()+$4*interval '1 second')",service,account,f'Đối tượng kiểm thử {i}',i)
            await c.execute("INSERT INTO orders(id,ma_don,channel,khach_ten,khach_sdt,khach_dia_chi,items,tong_tien,trang_thai) VALUES($1,$2,'webchat','Khách kiểm thử','','','[]',0,'da_chot')",oid,marker)
            await c.execute("INSERT INTO events(kind,actor,ref_id,detail) VALUES('order.duyet','Quản trị kiểm thử',$1,$2)",oid,{'ma_don':marker})
            yield
        finally:
            await tx.rollback()
            assert protected == await c.fetchval("SELECT to_jsonb(o)::text FROM orders o WHERE ma_don='AS2611262000164YS'")
            evidence['test17_unchanged'] = True
            db._pool = None
            await c.close()

    monkeypatch.setattr(settings,'database_url',dsn)
    monkeypatch.setattr(app.router,'lifespan_context',lifespan)
    sock = socket.socket()
    sock.bind(('127.0.0.1',0))
    base = f'http://127.0.0.1:{sock.getsockname()[1]}'
    server = uvicorn.Server(uvicorn.Config(app,log_level='error',timeout_graceful_shutdown=2))
    thread = threading.Thread(target=lambda:server.run(sockets=[sock]),daemon=True)
    thread.start()
    try:
        for _ in range(100):
            if server.started:
                break
            time.sleep(.05)
        assert server.started
        with sync_playwright() as p:
            browser=p.chromium.launch()
            context=browser.new_context(viewport={'width':1440,'height':900})
            context.add_cookies([{'name':TEN_COOKIE,'value':token,'url':base}])
            page=context.new_page()
            failures=[]
            page.on('pageerror',lambda e:failures.append(str(e)))
            page.route('**/*',lambda r:r.continue_() if r.request.url.startswith(base+'/') and r.request.method in ('GET','HEAD') else r.abort())
            page.goto(base)
            page.wait_for_function("state.toiQuyen && state.toiQuyen.has('nguoi_dung.doc')")

            # 1. Desktop Lịch sử Kết nối & Tích hợp: 2 cột + cuộn độc lập + Việt hoá trường
            page.evaluate("doiMan('cc-ket-noi')")
            page.locator('[data-kn-phan-nut="lich-su"]').click()
            page.locator('#kn-dtg-tk').select_option(str(kid))
            expect(page.locator('#kn-ls-o [data-buoc="1"]')).to_be_enabled()
            expect(page.locator('#kn-dtg-o .ls-cuon')).to_contain_text('token Giao Hàng Nhanh')
            expect(page.locator('#kn-ls-o .ls-cuon')).not_to_contain_text('GHN_TOKEN')
            # Vùng danh sách cuộn độc lập, phân trang nằm ngoài vùng cuộn
            scroll_metrics = page.evaluate("""() => {
              const dtg = document.querySelector('#kn-dtg-o .ls-cuon');
              const ls = document.querySelector('#kn-ls-o .ls-cuon');
              const pager = document.querySelector('#kn-ls-o .ls-trang');
              const kn = document.querySelector('#kn-phan-lich-su');
              return {
                dtgScroll: dtg.scrollHeight > dtg.clientHeight,
                dtgH: dtg.getBoundingClientRect().height,
                lsScroll: ls.scrollHeight > ls.clientHeight,
                lsH: ls.getBoundingClientRect().height,
                pagerBelow: pager.getBoundingClientRect().top >= ls.getBoundingClientRect().bottom - 1,
                knH: kn.getBoundingClientRect().height,
                docH: document.documentElement.scrollHeight
              };
            }""")
            assert scroll_metrics['dtgScroll'] and scroll_metrics['lsScroll'], scroll_metrics
            assert scroll_metrics['dtgH'] <= 580 and scroll_metrics['lsH'] <= 580 and scroll_metrics['pagerBelow'], scroll_metrics
            assert scroll_metrics['knH'] <= 850, scroll_metrics
            page.locator('#kn-ls-o [data-buoc="1"]').click()
            expect(page.locator('#kn-ls-o .ls-trang')).to_contain_text('Trang 2')
            expect(page.locator('#kn-dtg-o .ls-trang')).to_contain_text('Trang 1')
            page.locator('#kn-ls-o [data-buoc="-1"]').click()
            expect(page.locator('#kn-ls-o .ls-trang')).to_contain_text('Trang 1')
            panels=page.locator('#kn-phan-lich-su > .panel')
            assert panels.nth(1).bounding_box()['x'] > panels.nth(0).bounding_box()['x']
            page.evaluate('window.scrollTo(0, 0)')
            page.screenshot(path=str(shots/'desktop-connections.png'))
            page.evaluate('window.scrollTo(0, 300)')
            assert page.locator('.masthead').bounding_box()['y'] == 0
            page.screenshot(path=str(shots/'desktop-connections-scrolled.png'))

            # 2. Desktop Lịch sử Nhân sự & Phân quyền + Modal chi tiết quyền
            page.evaluate('window.scrollTo(0, 0)')
            page.evaluate("doiMan('ns-lich-su')")
            expect(page.locator('[data-ls-next="vai_tro"]')).to_be_enabled()
            expect(page.locator('[data-ls-rows="vai_tro"].ls-cuon')).to_be_visible()
            ns_metrics = page.evaluate("""() => {
              const r = document.querySelector('[data-ls-rows="vai_tro"].ls-cuon');
              const p = document.querySelector('[data-ls-pager="vai_tro"]');
              const g = document.querySelector('#ns-lich-su .ls-hai-cot');
              return { canScroll: r.scrollHeight > r.clientHeight, h: r.getBoundingClientRect().height,
                       pagerBelow: p.getBoundingClientRect().top >= r.getBoundingClientRect().bottom - 1,
                       gridH: g.getBoundingClientRect().height,
                       docH: document.documentElement.scrollHeight };
            }""")
            assert ns_metrics['canScroll'] and ns_metrics['h'] <= 580 and ns_metrics['pagerBelow'], ns_metrics
            assert ns_metrics['gridH'] <= 850, ns_metrics
            page.locator('[data-ls-next="vai_tro"]').click()
            expect(page.locator('[data-ls-pager="vai_tro"]')).to_contain_text('Trang 2')
            expect(page.locator('[data-ls-pager="nguoi_dung"]')).to_contain_text('Trang 1')
            page.locator('[data-ls-prev="vai_tro"]').click()
            expect(page.locator('[data-ls-pager="vai_tro"]')).to_contain_text('Trang 1')
            assert page.locator('[data-ls-rows] .pill').count()==0
            page.screenshot(path=str(shots/'desktop-personnel.png'))
            page.locator('[data-ls-kind="vai_tro"]').first.click()
            expect(page.locator('dialog[open] [data-ls-close]')).to_be_visible()
            expect(page.locator('dialog[open]')).to_contain_text('Quyền được cấp (11)')
            expect(page.locator('dialog[open]')).to_contain_text('Quyền bị thu hồi (1)')
            page.screenshot(path=str(shots/'desktop-permissions.png'))
            page.locator('dialog[open] [data-ls-close]').click()
            expect(page.locator('dialog[open]')).to_have_count(0)

            # 3. Nhật ký hệ thống: bộ lọc nâng cao mặc định thu gọn + đồng bộ mô tả mức độ
            page.evaluate("doiMan('ht-nhat-ky')")
            expect(page.locator('.nk-loc-nangcao')).not_to_have_attribute('open', '')
            page.locator('[data-nk-loc] [name="q"]').fill(marker)
            page.locator('[data-nk-loc] [name="loai_doi_tuong"]').select_option('don_hang')
            page.locator('[data-nk-loc] button[type=submit]').click()
            expect(page.locator('[data-nk-ds]')).to_contain_text(marker)
            expect(page.locator('[data-nk-hien-ghi]')).to_contain_text('toàn bộ mức sự kiện')
            page.screenshot(path=str(shots/'desktop-audit.png'))
            page.locator(f'[data-nk-lk="don_hang|{oid}"]').first.click()
            expect(page.locator('#orderDetailTitle')).to_contain_text(marker)
            page.keyboard.press('Escape')

            # 4. Mobile: tab con 2 nhóm bảo toàn bộ lọc/trang + không ngắt chữ số ngày giờ
            page.set_viewport_size({'width':390,'height':844})
            page.evaluate('window.scrollTo(0, 0)')
            page.evaluate("doiMan('cc-ket-noi')")
            page.locator('[data-kn-phan-nut="lich-su"]').click()
            page.wait_for_timeout(300)
            expect(page.locator('#kn-dtg-panel')).to_be_visible()
            expect(page.locator('#kn-ls-panel')).to_be_hidden()
            page.screenshot(path=str(shots/'mobile-connections.png'))
            page.locator('[data-kn-ls-tab="dich_vu"]').click()
            expect(page.locator('#kn-ls-panel')).to_be_visible()
            expect(page.locator('#kn-dtg-panel')).to_be_hidden()
            page.locator('#kn-ls-o [data-buoc="1"]').click()
            expect(page.locator('#kn-ls-o .ls-trang')).to_contain_text('Trang 2')
            page.locator('[data-kn-ls-tab="kenh"]').click()
            page.locator('[data-kn-ls-tab="dich_vu"]').click()
            expect(page.locator('#kn-ls-o .ls-trang')).to_contain_text('Trang 2')
            assert page.evaluate('document.documentElement.scrollWidth <= innerWidth+1')
            page.screenshot(path=str(shots/'mobile-connections-services.png'))

            page.evaluate("doiMan('ns-lich-su')")
            page.wait_for_timeout(300)
            expect(page.locator('[data-ls-cot="nguoi_dung"]')).to_be_visible()
            expect(page.locator('[data-ls-cot="vai_tro"]')).to_be_hidden()
            page.screenshot(path=str(shots/'mobile-personnel.png'))
            page.locator('[data-ls-subtab="vai_tro"]').click()
            expect(page.locator('[data-ls-cot="vai_tro"]')).to_be_visible()
            expect(page.locator('[data-ls-cot="nguoi_dung"]')).to_be_hidden()
            page.locator('[data-ls-next="vai_tro"]').click()
            expect(page.locator('[data-ls-pager="vai_tro"]')).to_contain_text('Trang 2')
            page.locator('[data-ls-subtab="nguoi_dung"]').click()
            page.locator('[data-ls-subtab="vai_tro"]').click()
            expect(page.locator('[data-ls-pager="vai_tro"]')).to_contain_text('Trang 2')
            assert page.evaluate('document.documentElement.scrollWidth <= innerWidth+1')
            page.locator('[data-ls-kind="vai_tro"]').first.click()
            expect(page.locator('dialog[open]')).to_be_visible()
            page.screenshot(path=str(shots/'mobile-permissions.png'))
            page.locator('dialog[open] [data-ls-close]').click()

            page.evaluate("doiMan('ht-nhat-ky')")
            page.wait_for_timeout(300)
            assert page.evaluate('document.documentElement.scrollWidth <= innerWidth+1')
            page.screenshot(path=str(shots/'mobile-audit.png'))

            limited_context=browser.new_context()
            limited_context.add_cookies([{'name':TEN_COOKIE,'value':lowtoken,'url':base}])
            for path in ['/api/nhat-ky?q=UX','/api/nhan-su/lich-su','/api/ket-noi/lich-su']:
                assert limited_context.request.get(base+path).status==403
            assert not failures, failures
            evidence['js_errors']=failures
            browser.close()
    finally:
        server.should_exit=True
        thread.join(timeout=15)
        sock.close()
    assert evidence.get('test17_unchanged')


# =====================================================================
#  BA-LS-01 Playwright Desktop/Mobile & lọc quyền (từ test_ba_ls_01_browser.py)
# =====================================================================

def test_ba_ls_01_desktop_mobile_and_permission_filters(monkeypatch, tmp_path):
    import asyncpg
    import uvicorn
    from playwright.sync_api import expect, sync_playwright
    from agent import db
    from agent.api.routes import TEN_COOKIE
    from agent.config import settings
    from agent.core.xac_thuc import bam_token
    from agent.main import app

    dsn = os.getenv('TEST_DATABASE_URL', 'postgresql://agent:agent@127.0.0.1:5433/kiemthu')
    assert urlsplit(dsn).path == '/kiemthu'
    marker = 'LS01-' + uuid4().hex[:8]
    admin, employee, role = uuid4(), uuid4(), uuid4()
    kids = [uuid4(), uuid4()]
    users = {k: (uuid4(), uuid4().hex + uuid4().hex) for k in ('channel', 'config_read', 'journal', 'none')}
    token = uuid4().hex + uuid4().hex
    username = marker + '-employee'
    actor = marker + '-admin'
    event_ids = {}
    shots = tmp_path / 'uat_evidence_ba_ls_01'
    shots.mkdir(exist_ok=True)
    rolled_back = []

    @asynccontextmanager
    async def lifespan(_):
        c = await asyncpg.connect(dsn)
        await c.set_type_codec('jsonb', encoder=json.dumps, decoder=json.loads, schema='pg_catalog')
        tx = c.transaction()
        await tx.start()
        lock = asyncio.Lock()

        class TransactionPool:
            def __getattr__(self, name):
                if name not in {'fetch', 'fetchrow', 'fetchval', 'execute', 'executemany'}:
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
            for uid, name, full in [(admin, actor, 'Trần Người Thực Hiện'),
                                    (employee, username, 'Nguyễn Nhân Viên')]:
                await c.execute("INSERT INTO nguoi_dung(id,ten_dang_nhap,ho_ten,mat_khau_bam,vai_tro) "
                                "VALUES($1,$2,$3,'x','nhan_vien')", uid, name, full)
            await c.execute("INSERT INTO nguoi_dung_vai_tro(nguoi_dung_id,vai_tro_id) "
                            "SELECT $1,id FROM vai_tro WHERE ten='Quản trị'", admin)
            await c.execute("INSERT INTO phien(token,nguoi_dung_id,het_han) VALUES($1,$2,now()+interval '1 hour')",
                            bam_token(token), admin)
            for kid in kids:
                await c.execute("INSERT INTO channel_accounts(id,channel,display_name,external_account_id,status) "
                                "VALUES($1,'webchat',$2,$3,'active')", kid, marker + str(kid)[:4], str(kid))
            for kind, (uid, tok) in users.items():
                vid = uuid4()
                await c.execute("INSERT INTO nguoi_dung(id,ten_dang_nhap,ho_ten,mat_khau_bam,vai_tro) "
                                "VALUES($1,$2,$2,'x','nhan_vien')", uid, marker + kind)
                await c.execute("INSERT INTO vai_tro(id,ten) VALUES($1,$2)", vid, marker + kind)
                perms = ['hoi_thoai.doc'] if kind == 'none' else ['kenh.doc']
                perms += {'config_read': ['cau_hinh.doc'], 'journal': ['nhat_ky.doc']}.get(kind, [])
                for perm in perms:
                    await c.execute("INSERT INTO vai_tro_quyen(vai_tro_id,quyen) VALUES($1,$2)", vid, perm)
                await c.execute("INSERT INTO nguoi_dung_vai_tro(nguoi_dung_id,vai_tro_id) VALUES($1,$2)", uid, vid)
                await c.execute("INSERT INTO phien(token,nguoi_dung_id,het_han) VALUES($1,$2,now()+interval '1 hour')",
                                bam_token(tok), uid)
                if kind != 'none':
                    await c.execute("INSERT INTO account_memberships(account_id,user_id,role) VALUES($1,$2,'viewer')",
                                    kids[0], uid)
            cases = {
                'auth.tao_nguoi_dung': {'sau': {'vai_tro': ['Nhân viên'], 'phai_doi_mat_khau': True}, 'them': ['Nhân viên']},
                'nguoi_dung.sua': {'truoc': {'ho_ten': 'Tên Nhân Viên Cũ', 'email': 'old@example.test'},
                                  'sau': {'ho_ten': 'Nguyễn Nhân Viên', 'email': 'new@example.test'}},
                'auth.khoa_nguoi_dung': {'sau': {'khoa': True}, 'de_lai_viec': {'so_hoi_thoai': 2, 'so_cong_viec': 3}},
                'nguoi_dung.dat_lai_mat_khau': {'tu_sinh': True, 'so_phien_thu_hoi': 4, 'password': 'SECRET-LS01-BROWSER'},
                'nguoi_dung.chuyen_viec': {'so_hoi_thoai': 5, 'so_cong_viec': 6, 'sau': {'nguoi': 'nguoi_nhan'}, 'khong_chuyen_duoc': 1},
                'nguoi_dung.vai_tro': {'truoc': ['Cũ'], 'sau': ['Mới'], 'quyen_them': ['kho.doc'], 'quyen_bot': ['don.doc']},
            }
            for kind, detail in cases.items():
                event_ids[kind] = await c.fetchval("INSERT INTO events(kind,actor,ref_id,detail) VALUES($1,$2,$3,$4) RETURNING id",
                                                 kind, actor, employee, {'ten_dang_nhap': username, **detail})
            await c.execute("INSERT INTO events(kind,actor,ref_id,detail) VALUES('vai_tro.sua',$1,$2,$3)", actor, role,
                            {'ten': marker + ' đã xóa', 'truoc': {'ten': marker + ' tên cũ', 'quyen': ['don.doc']},
                             'sau': {'ten': marker + ' đã xóa', 'quyen': ['kho.doc']}})
            await c.execute("INSERT INTO events(kind,actor,ref_id,detail) VALUES('vai_tro.sua',$1,$2,$3)", actor, role,
                            {'ten': marker + ' đổi tên', 'truoc': {'ten': 'Cũ', 'quyen': ['don.doc']},
                             'sau': {'ten': marker + ' đổi tên', 'quyen': ['don.doc']}, 'them': [], 'bot': []})
            for service, account in [('ghn', None), ('webchat', kids[0])]:
                for i in range(25):
                    await c.execute("INSERT INTO lich_su_ket_noi(dich_vu,truong,hanh_dong,sua_boi,account_id,doi_tuong) "
                                    "VALUES($1,'URL','dat',$2,$3,$4)", service, actor, account, marker + str(i))
            yield
        finally:
            await tx.rollback()
            assert not await c.fetchval('SELECT 1 FROM nguoi_dung WHERE id=$1', admin)
            rolled_back.append(True)
            db._pool = None
            await c.close()

    monkeypatch.setattr(settings, 'database_url', dsn)
    monkeypatch.setattr(app.router, 'lifespan_context', lifespan)
    sock = socket.socket()
    sock.bind(('127.0.0.1', 0))
    base = f'http://127.0.0.1:{sock.getsockname()[1]}'
    server = uvicorn.Server(uvicorn.Config(app, log_level='error', timeout_graceful_shutdown=2))
    thread = threading.Thread(target=lambda: server.run(sockets=[sock]), daemon=True)
    thread.start()
    errors = []
    try:
        for _ in range(200):
            if server.started:
                break
            time.sleep(.05)
        assert server.started
        with sync_playwright() as pw:
            browser = pw.chromium.launch()

            def open_page(tok, width):
                context = browser.new_context(viewport={'width': width, 'height': 900 if width > 500 else 844})
                context.add_cookies([{'name': TEN_COOKIE, 'value': tok, 'url': base}])
                p = context.new_page()
                p.on('pageerror', lambda e: errors.append(str(e)))
                p.route('**/*', lambda r: r.continue_() if r.request.url.startswith(base + '/') and
                        r.request.method in ('GET', 'HEAD') else r.abort())
                p.goto(base)
                p.wait_for_function('state.toiQuyen !== null')
                return p

            for width in (1440, 390):
                page = open_page(token, width)
                page.wait_for_function("state.toiQuyen?.has('nguoi_dung.doc')")
                page.evaluate("doiMan('ns-lich-su')")
                employee_form = page.locator('[data-ls-loc="nguoi_dung"]')
                expect(employee_form.locator('select option')).to_have_text(['Tất cả', 'Tên nhân viên', 'Người thực hiện'])
                employee_form.locator('input').fill(username)
                employee_form.locator('select').select_option('doi_tuong')
                rows = page.locator('[data-ls-rows="nguoi_dung"]')
                expect(rows.locator('.row')).to_have_count(6)
                expect(rows.locator('[data-ls-detail]')).to_have_count(1)
                select_box = employee_form.locator('select').bounding_box()
                input_box = employee_form.locator('input').bounding_box()
                assert select_box['height'] <= 50 and abs(select_box['height'] - input_box['height']) < 2
                for text in ('Đã tạo tài khoản nhân viên', 'Vai trò: Nhân viên', 'Họ tên:', 'Đã cập nhật email',
                             'để lại 2 hội thoại, 3 việc', 'đăng xuất 4 phiên', '5 hội thoại, 6 việc → nguoi_nhan'):
                    expect(rows).to_contain_text(text)
                expect(rows).not_to_contain_text('SECRET-LS01-BROWSER')
                page.screenshot(path=str(shots / f'personnel-{width}.png'))
                for q, scope, count in [('Nguyễn Nhân Viên', 'doi_tuong', 6),
                                        ('Tên Nhân Viên Cũ', 'doi_tuong', 1),
                                        ('Trần Người Thực Hiện', 'nguoi_thuc_hien', 6),
                                        (actor, 'doi_tuong', 0), (actor, 'nguoi_thuc_hien', 6)]:
                    employee_form.locator('input').fill(q)
                    employee_form.locator('select').select_option(scope)
                    employee_form.locator('button').click()
                    expect(rows.locator('.row')).to_have_count(count)
                # Guard also applies to programmatic detail requests.
                page.evaluate("lsMoQuyen({loai:'nguoi_dung.dat_lai_mat_khau',chi_tiet:{}})")
                expect(page.locator('dialog[open]')).to_have_count(0)
                rows.locator('[data-ls-detail]').click()
                expect(page.locator('dialog[open]')).to_contain_text('Quyền được cấp (1)')
                page.keyboard.press('Escape')
                if width < 500:
                    page.locator('[data-ls-subtab="vai_tro"]').click()
                    expect(page.locator('[data-ls-cot="nguoi_dung"]')).to_be_hidden()
                else:
                    a = page.locator('[data-ls-cot="nguoi_dung"]').bounding_box()
                    b = page.locator('[data-ls-cot="vai_tro"]').bounding_box()
                    assert b['x'] > a['x'] and abs(b['y'] - a['y']) < 2
                rf = page.locator('[data-ls-loc="vai_tro"]')
                expect(rf.locator('select option')).to_have_text(['Tất cả', 'Tên vai trò', 'Người thực hiện'])
                rf.locator('input').fill(marker + ' tên cũ')
                rf.locator('select').select_option('doi_tuong')
                expect(page.locator('[data-ls-rows="vai_tro"] .row')).to_have_count(1)
                rf.locator('input').fill(marker + ' đổi tên')
                rf.locator('button').click()
                expect(page.locator('[data-ls-rows="vai_tro"] .row')).to_have_count(1)
                expect(page.locator('[data-ls-rows="vai_tro"] [data-ls-detail]')).to_have_count(0)
                expect(page.locator('[data-ls-rows="vai_tro"]')).to_contain_text('Tên: Cũ →')
                page.screenshot(path=str(shots / f'roles-{width}.png'))

                page.evaluate("doiMan('cc-ket-noi')")
                page.locator('[data-kn-phan-nut="lich-su"]').click()
                accounts = page.context.request.get(base + '/api/channel-accounts').json()
                expect(page.locator('#kn-dtg-tk')).to_have_value(accounts[0]['id'])
                expect(page.locator('#kn-dtg-loc [name="ngay"]')).to_have_value('7')
                expect(page.locator('#kn-ls-loc [name="ngay"]')).to_have_value('7')
                expect(page.locator('#kn-dtg-loc [name="loai"] option')).to_have_count(4)
                expect(page.locator('#kn-ls-dv option')).to_have_count(6)
                values = page.locator('#kn-ls-dv option').evaluate_all('(xs) => xs.map(x=>x.value)')
                assert set(values) == {'', 'erpnext', 'ghn', 'ghtk', 'ai', 'thong_bao_ai'}
                page.locator('#kn-dtg-tk').select_option(str(kids[1]))
                page.evaluate('knLsMo()')
                expect(page.locator('#kn-dtg-tk')).to_have_value(str(kids[1]))
                # Selection becoming invalid and an empty account scope.
                page.route('**/api/channel-accounts', lambda r, *, first=accounts[0]: r.fulfill(json=[first]))
                page.evaluate('knDtgDanhSach()')
                expect(page.locator('#kn-dtg-tk')).to_have_value(accounts[0]['id'])
                page.unroute('**/api/channel-accounts')
                page.route('**/api/channel-accounts', lambda r: r.fulfill(json=[]))
                page.evaluate('knDtgDanhSach()')
                expect(page.locator('#kn-dtg-tk')).to_have_value('')
                expect(page.locator('#kn-dtg-tk')).to_contain_text('Chưa có tài khoản')
                page.unroute('**/api/channel-accounts')
                page.evaluate('knLsMo()')
                page.screenshot(path=str(shots / f'connections-{width}.png'))
                if width < 500:
                    page.locator('[data-kn-ls-tab="dich_vu"]').click()
                    expect(page.locator('#kn-dtg-panel')).to_be_hidden()
                else:
                    assert page.locator('#kn-ls-panel').bounding_box()['x'] > page.locator('#kn-dtg-panel').bounding_box()['x']
                page.locator('#kn-ls-dv').select_option('ghn')
                expect(page.locator('#kn-ls-o [data-buoc="1"]')).to_be_enabled()
                page.locator('#kn-ls-o [data-buoc="1"]').click()
                expect(page.locator('#kn-ls-o .ls-trang')).to_contain_text('Trang 2')
                expect(page.locator('#kn-dtg-o .ls-trang')).to_contain_text('Trang 1')
                assert page.evaluate('document.documentElement.scrollWidth <= innerWidth + 1')
                page.screenshot(path=str(shots / f'services-{width}.png'))
                page.context.close()

            for kind, (_, tok) in users.items():
                page = open_page(tok, 390)
                page.wait_for_function("state.toiQuyen?.has('hoi_thoai.doc') || state.toiQuyen?.has('kenh.doc')")
                for path in ('/api/ket-noi/lich-su/dich-vu', '/api/ket-noi/lich-su', '/api/nhan-su/lich-su'):
                    assert page.context.request.get(base + path).status == 403
                if kind != 'none':
                    page.evaluate("doiMan('cc-ket-noi')")
                    page.locator('[data-kn-phan-nut="lich-su"]').click()
                    expect(page.locator('#kn-dtg-tk')).to_have_value(str(kids[0]))
                    expect(page.locator('#kn-dtg-loc [name="loai"] option[value="cau_hinh"]')).to_have_count(0)
                    timeline = page.context.request.get(base + f'/api/ket-noi/kenh/{kids[0]}/dong-thoi-gian?loai=cau_hinh').json()
                    assert timeline['su_kien'] == [] and 'cau_hinh' not in timeline['loai']
                    assert page.context.request.get(base + f'/api/ket-noi/kenh/{kids[1]}/dong-thoi-gian').status == 404
                    page.locator('[data-kn-ls-tab="dich_vu"]').click()
                    expect(page.locator('#kn-ls-dv')).to_be_disabled()
                    expect(page.locator('#kn-ls-o')).to_contain_text('Cần quyền sửa cấu hình')
                page.context.close()
            assert errors == []
            browser.close()
    finally:
        server.should_exit = True
        thread.join(timeout=15)
        sock.close()
    assert rolled_back == [True]
