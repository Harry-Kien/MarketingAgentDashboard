"""Kiểm thử BA-UX-02 — Hash Routing & Browser History (Node unit + Playwright Desktop/Mobile).

Chạy:
  TEST_DATABASE_URL=postgresql://agent:agent@127.0.0.1:5433/kiemthu \\
    PYTHONPATH=. .venv/bin/pytest -q tests/integration/security/test_ba_ux_02_dieu_huong.py
"""
from __future__ import annotations

from tests.conftest import dsn_kiemthu_trinh_duyet
import asyncio
from contextlib import asynccontextmanager
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import threading
import time
from urllib.parse import urlsplit
from uuid import uuid4

import asyncpg
import pytest

from tests.conftest import co_bat_trinh_duyet
from tests.node_tam import chay_node  # noqa: E402

ROOT = Path(__file__).resolve().parents[3]
JS_NAV = (ROOT / "dashboard" / "src" / "nen/01b-dieu-huong.js").read_text(encoding="utf-8")


def _ham_dh_tab_tu_hash() -> str:
    """Nguyên văn `dhTabTuHash` của gói ERPNext — chạy mã thật, không chép lại ở đây."""
    ma = (ROOT / "dashboard" / "src" / "thuong-mai-erpnext" / "05a-don-chi-tiet.js").read_text(encoding="utf-8")
    dau = ma.index("function dhTabTuHash(")
    return ma[dau:ma.index("\n}\n", dau) + 2]


def test_node_hash_routing_parser_va_chong_trung():
    """Unit test Node: _giaiMaHash, MAN_CU, _dongBoUrl không push trùng, chặn popstate đẩy thêm."""
    node = shutil.which("node")
    assert node, "Cần node"
    script = (
        """
        const pushed = [];
        const replaced = [];
        const toasts = [];
        const domMap = {
          hoithoai: { view: "hoithoai", tabs: [] },
          khachhang: { view: "khachhang", tabs: [] },
          donhang: { view: "donhang", tabs: [] },
          kho: { view: "kho", tabs: [] },
          congviec: { view: "congviec", tabs: ["cv-ca-truc", "cv-danh-sach"] },
          cauhinhai: { view: "cauhinhai", tabs: ["ai-co-ban", "ai-tri-thuc"] },
          hethong: { view: "hethong", tabs: ["ht-suc-khoe", "ht-nhat-ky"] },
          cauhinhchung: { view: "cauhinhchung", tabs: ["cc-ket-noi"] },
        };
        const state = { view: "hoithoai", tab: {}, openConv: null, openContact: null, toiQuyen: new Set(["hoi_thoai.doc","don.doc","kho.doc","cong_viec.doc","cau_hinh.doc","nhat_ky.doc","kenh.doc"]) };
        const khoState = { tab: "ton_kho" };
        const dhState = { openId: null, tab: "tong_quan" };
        const cvx = { moId: null };
        function $(sel) {
          let m = sel.match(/view\\[data-view="([^"]+)"\\]/);
          if (m && domMap[m[1]]) return { dataset: { view: m[1] }, children: domMap[m[1]].tabs.map(id => ({ id, classList: { contains: c => c === "tabpanel" } })) };
          if (sel === "#cong" || sel === "#congMk") return { classList: { contains: c => c === "is-off", add: () => {}, remove: () => {} } };
          return null;
        }
        function $$(sel) { return []; }
        const document = {
          getElementById(id) {
            for (const [v, info] of Object.entries(domMap)) {
              if (info.tabs.includes(id)) return { id, classList: { contains: c => c === "tabpanel" }, closest: () => ({ dataset: { view: v } }) };
            }
            return null;
          }
        };
        const location = { pathname: "/", search: "", hash: "" };
        const listeners = {};
        const history = {
          state: null,
          pushState(s, _t, u) { pushed.push(u); history.state = s; location.hash = u.slice(u.indexOf("#")); },
          replaceState(s, _t, u) { replaced.push(u); history.state = s; location.hash = u.slice(u.indexOf("#")); },
          back() {},
        };
        const window = {
          _baUxNavGan: false,
          addEventListener(k, fn) { listeners[k] = fn; },
          history,
        };
        function toast(m, err) { toasts.push([m, !!err]); }
        function refresh() {}
        function veTab(v) { const t = tabCuaMan(v); if (t) state.tab[v] = t; }
        function moNhomCaiDat() {}
        function dongMenuDiDong() {}
        function khoChuyenTab(t) { khoState.tab = t; }
        var dhTabTuHash;   // gói mặc định không khai hàm này; phần ERPNext gán ở cuối
        """
        + JS_NAV.split('$$(".rail__item").forEach((btn)')[0]
        + "\n"
        + JS_NAV[JS_NAV.index("/* ---------------- Hash Routing"):]
        + """
        khoiPhucDieuHuongTuUrl();
        const rCu = _giaiMaHash("#/ca");
        const rTabCu = _giaiMaHash("#/nhatky");
        const rSai = _giaiMaHash("#/khong-ton-tai/abc");
        const rRongId = _giaiMaHash("#/donhang?order=");
        // Gói mặc định (kho Postgres): chi tiết đơn có tab tong_quan / van_chuyen / erp.
        const rHopLe = _giaiMaHash("#/donhang?order=12345&otab=van_chuyen");
        const rTabLa = _giaiMaHash("#/donhang?order=12345&otab=lich_su");

        // TC-NAV-12: gọi doiMan cùng màn 2 lần chỉ push 1 lần
        const pTruoc = pushed.length;
        doiMan("donhang");
        doiMan("donhang");
        const pSau = pushed.length - pTruoc;

        // TC-NAV-18: hashchange trùng với hash hiện tại không xử lý lại
        const hcTruoc = replaced.length;
        listeners.hashchange();
        const hcSau = replaced.length - hcTruoc;

        const hashCuoi = location.hash;
        // Gói ERPNext tự khai bộ tab của nó (tong_quan / lich_su) qua dhTabTuHash.
        dhTabTuHash = (function () { """ + _ham_dh_tab_tu_hash() + """; return dhTabTuHash; })();
        const rErp = _giaiMaHash("#/donhang?order=12345&otab=lich_su");
        const rErpTabCu = _giaiMaHash("#/donhang?order=12345&otab=van_chuyen");
        const rErpTabErp = _giaiMaHash("#/donhang?order=12345&otab=erp");

        console.log(JSON.stringify({ rCu, rTabCu, rSai, rRongId, rHopLe, rTabLa, rErp, rErpTabCu, rErpTabErp, pSau, hcSau, hash: hashCuoi }));
        """
    )
    r = chay_node(node, script, capture_output=True, text=True, encoding="utf-8", timeout=20)
    assert r.returncode == 0, r.stderr
    out = json.loads(r.stdout)
    assert out["rCu"] == {"view": "congviec", "tab": "cv-ca-truc", "conv": "", "contact": "", "order": "", "otab": "tong_quan", "task": ""}
    assert out["rTabCu"] == {"view": "hethong", "tab": "ht-nhat-ky", "conv": "", "contact": "", "order": "", "otab": "tong_quan", "task": ""}
    assert out["rSai"] == {"invalid": True}
    assert out["rRongId"] == {"invalid": True}
    assert out["rHopLe"]["order"] == "12345" and out["rHopLe"]["otab"] == "van_chuyen"
    assert out["rTabLa"]["otab"] == "tong_quan", "tab của gói ERPNext không được lọt vào gói mặc định"
    assert out["rErp"]["order"] == "12345" and out["rErp"]["otab"] == "lich_su"
    assert out["rErpTabCu"]["otab"] == "tong_quan"
    assert out["rErpTabErp"]["otab"] == "lich_su", "liên kết cũ otab=erp phải về Lịch sử ở gói ERPNext"
    assert out["pSau"] == 1
    assert out["hcSau"] == 0
    assert out["hash"] == "#/donhang"


@pytest.mark.skipif(
    not co_bat_trinh_duyet("RUN_UX02_BROWSER"),
    reason="Opt-in Playwright E2E (đặt RUN_BROWSER_E2E=1 hoặc RUN_UX02_BROWSER=1)",
)
def test_ba_ux_02_playwright_desktop_mobile(monkeypatch):
    """Kiểm thử E2E Playwright Desktop & Mobile đầy đủ TC-NAV-01..18 trên CSDL kiemthu."""
    dsn = dsn_kiemthu_trinh_duyet()
    if urlsplit(dsn).path != "/kiemthu":
        pytest.skip("Cần Postgres kiemthu để chạy kiểm thử trình duyệt BA-UX-02")

    import uvicorn
    from playwright.sync_api import expect, sync_playwright
    from agent import db
    from agent.api.routes import TEN_COOKIE
    from agent.config import settings
    from agent.security.xac_thuc import bam_mat_khau, bam_token
    from agent.main import app

    assert urlsplit(dsn).path == "/kiemthu"

    admin_id, limited_id, force_id = uuid4(), uuid4(), uuid4()
    acc_a, acc_b = uuid4(), uuid4()
    ct_a, cp_a, conv_a, conv_b, ct_b, cp_b, conv_accb = uuid4(), uuid4(), uuid4(), uuid4(), uuid4(), uuid4(), uuid4()
    ord_a, ord_b, task_a = uuid4(), uuid4(), uuid4()
    limited_role_id = uuid4()
    tok_admin = uuid4().hex + uuid4().hex
    tok_mob = uuid4().hex + uuid4().hex
    tok_limited = uuid4().hex + uuid4().hex
    marker = "UXNAV-" + uuid4().hex[:8]
    u_login = f"uxnav_login_{marker.lower()}"
    u_force = f"uxnav_force_{marker.lower()}"
    pw_init = "MatKhauTam123!"
    pw_new = "MatKhauMoi456!"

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
            # Admin user (loginable + cookie)
            await c.execute(
                "INSERT INTO nguoi_dung(id,ten_dang_nhap,mat_khau_bam,ho_ten,vai_tro) VALUES($1,$2,$3,$4,'quan_tri')",
                admin_id, u_login, bam_mat_khau(pw_init), f"Quản trị {marker}",
            )
            await c.execute(
                "INSERT INTO nguoi_dung_vai_tro(nguoi_dung_id,vai_tro_id) SELECT $1,id FROM vai_tro WHERE ten='Quản trị'",
                admin_id,
            )
            await c.execute(
                "INSERT INTO phien(token,nguoi_dung_id,het_han) VALUES($1,$2,now()+interval '2 hours')",
                bam_token(tok_admin), admin_id,
            )
            await c.execute(
                "INSERT INTO phien(token,nguoi_dung_id,het_han) VALUES($1,$2,now()+interval '2 hours')",
                bam_token(tok_mob), admin_id,
            )

            # Force-password-change user
            await c.execute(
                "INSERT INTO nguoi_dung(id,ten_dang_nhap,mat_khau_bam,ho_ten,vai_tro,phai_doi_mat_khau) "
                "VALUES($1,$2,$3,$4,'quan_tri',true)",
                force_id, u_force, bam_mat_khau(pw_init), f"Đổi MK {marker}",
            )
            await c.execute(
                "INSERT INTO nguoi_dung_vai_tro(nguoi_dung_id,vai_tro_id) SELECT $1,id FROM vai_tro WHERE ten='Quản trị'",
                force_id,
            )

            # Limited RBAC user: only hoi_thoai.doc + don.doc on acc_a (NO cau_hinh.doc, NO nguoi_dung.doc, NO acc_b)
            await c.execute(
                "INSERT INTO nguoi_dung(id,ten_dang_nhap,mat_khau_bam,ho_ten,vai_tro) VALUES($1,$2,'x',$3,'nhan_vien')",
                limited_id, f"lim_{marker.lower()}", f"Giới hạn {marker}",
            )
            await c.execute("INSERT INTO vai_tro(id,ten,he_thong,dang_dung) VALUES($1,$2,false,true)", limited_role_id, f"Role_{marker}")
            for q in ("hoi_thoai.doc", "don.doc"):
                await c.execute("INSERT INTO vai_tro_quyen(vai_tro_id,quyen) VALUES($1,$2)", limited_role_id, q)
            await c.execute("INSERT INTO nguoi_dung_vai_tro(nguoi_dung_id,vai_tro_id) VALUES($1,$2)", limited_id, limited_role_id)
            await c.execute(
                "INSERT INTO phien(token,nguoi_dung_id,het_han) VALUES($1,$2,now()+interval '2 hours')",
                bam_token(tok_limited), limited_id,
            )

            # Accounts, contacts, conversations, orders, task, notification, audit event
            await c.execute(
                "INSERT INTO channel_accounts(id,channel,display_name,external_account_id,status) VALUES($1,'webchat',$2,$3,'active')",
                acc_a, f"Kênh A {marker}", f"ext-a-{marker}",
            )
            await c.execute(
                "INSERT INTO channel_accounts(id,channel,display_name,external_account_id,status) VALUES($1,'webchat',$2,$3,'active')",
                acc_b, f"Kênh B {marker}", f"ext-b-{marker}",
            )
            await c.execute("INSERT INTO account_memberships(account_id,user_id) VALUES($1,$2)", acc_a, limited_id)

            await c.execute("INSERT INTO contacts(id,display_name,phone) VALUES($1,$2,'0909111222')", ct_a, f"Khách {marker}")
            await c.execute("INSERT INTO contacts(id,display_name,phone) VALUES($1,$2,'0909333444')", ct_b, f"Khách B {marker}")
            await c.execute(
                "INSERT INTO contact_points(id,contact_id,channel_account_id,external_user_id) VALUES($1,$2,$3,$4)",
                cp_a, ct_a, acc_a, f"u-{marker}",
            )
            await c.execute(
                "INSERT INTO contact_points(id,contact_id,channel_account_id,external_user_id) VALUES($1,$2,$3,$4)",
                cp_b, ct_b, acc_b, f"ub-{marker}",
            )
            await c.execute(
                "INSERT INTO conversations(id,account_id,contact_id,contact_point_id,channel,external_id,customer_name,customer_ref,mode,status,state) "
                "VALUES($1,$2,$3,$4,'webchat',$5,$6,$5,'assist','assist','open')",
                conv_a, acc_a, ct_a, cp_a, f"c1-{marker}", f"Khách 1 {marker}",
            )
            await c.execute(
                "INSERT INTO conversations(id,account_id,contact_id,contact_point_id,channel,external_id,customer_name,customer_ref,mode,status,state) "
                "VALUES($1,$2,$3,$4,'webchat',$5,$6,$5,'auto','auto','open')",
                conv_b, acc_a, ct_a, cp_a, f"c2-{marker}", f"Khách 2 {marker}",
            )
            await c.execute(
                "INSERT INTO conversations(id,account_id,contact_id,contact_point_id,channel,external_id,customer_name,customer_ref,mode,status,state) "
                "VALUES($1,$2,$3,$4,'webchat',$5,$6,$5,'auto','auto','open')",
                conv_accb, acc_b, ct_b, cp_b, f"cb-{marker}", f"Khách B {marker}",
            )
            await c.execute(
                "INSERT INTO orders(id,ma_don,conversation_id,channel,khach_ten,khach_sdt,khach_dia_chi,items,tong_tien,trang_thai) "
                "VALUES($1,$2,$3,'webchat',$4,'0909111222','12 Lê Lợi','[]',250000,'cho_duyet')",
                ord_a, f"ORD-A-{marker}", conv_a, f"Khách Đơn A {marker}",
            )
            await c.execute(
                "INSERT INTO orders(id,ma_don,conversation_id,channel,khach_ten,khach_sdt,khach_dia_chi,items,tong_tien,trang_thai) "
                "VALUES($1,$2,$3,'webchat',$4,'0909333444','99 Kênh B','[]',450000,'da_chot')",
                ord_b, f"ORD-B-{marker}", conv_accb, f"Khách Đơn B {marker}",
            )
            await c.execute(
                "INSERT INTO cong_viec(id,tieu_de,mo_ta,trang_thai,uu_tien,nguon,nguoi_nhan,contact_id,conversation_id,order_id) "
                "VALUES($1,$2,'Chi tiết test nav','moi','cao','nguoi',$3,$4,$5,$6)",
                task_a, f"Việc {marker}", admin_id, ct_a, conv_a, ord_a,
            )
            await c.execute(
                "INSERT INTO thong_bao(nguoi_nhan_id,loai,tieu_de,noi_dung,order_id,khoa_chong_trung) "
                "VALUES($1,'can_duyet',$2,'Kiểm tra đơn',$3,$4)",
                admin_id, f"Duyệt đơn {marker}", ord_a, f"uxnav:order:{ord_a}",
            )
            await c.execute(
                "INSERT INTO events(kind,actor,ref_id,detail) VALUES('order.duyet',$1,$2,$3)",
                f"Tester {marker}", ord_a, {"ma_don": f"ORD-A-{marker}"},
            )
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

        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            # ---------------- Desktop suite ----------------
            ctx = browser.new_context(viewport={"width": 1440, "height": 900})
            ctx.add_cookies([{"name": TEN_COOKIE, "value": tok_admin, "url": base}])
            page = ctx.new_page()
            page_errs = []
            console_errs = []
            page.on("pageerror", lambda e: page_errs.append("pageerror: " + (e.stack or str(e))))
            page.on("console", lambda m: console_errs.append(f"console.{m.type}: {m.text}") if m.type == "error" else None)

            page.goto(base, wait_until="load")
            page.wait_for_function("() => typeof _NAV !== 'undefined' && _NAV.sanSang === true")
            assert page.evaluate("location.hash") == "#/hoithoai", (
                f"nav={page.evaluate('_NAV')} errs={console_errs} da={page.evaluate('_daDangNhap()')}"
            )

            # TC-NAV-01 + TC-NAV-12: menu & sub-tab navigation, duplicate click does not push
            h0 = page.evaluate("history.length")
            page.click('button.rail__item[data-view="donhang"]')
            page.wait_for_function("() => location.hash === '#/donhang'")
            h1 = page.evaluate("history.length")
            assert h1 == h0 + 1
            page.click('button.rail__item[data-view="donhang"]')
            assert page.evaluate("history.length") == h1, "TC-NAV-12: bấm trùng menu không được push"

            page.click('button.rail__item[data-view="kho"]')
            page.wait_for_function("() => location.hash === '#/kho/ton_kho'")
            page.click('[data-ktab="bien_dong"]')
            page.wait_for_function("() => location.hash === '#/kho/bien_dong'")

            page.click("#railCaiDatNut")
            page.click('button.rail__item[data-view="cauhinhai"]')
            page.wait_for_function("() => location.hash.startsWith('#/cauhinhai/')")
            page.click('button.tabbar__nut[data-tab="ai-tri-thuc"]')
            page.wait_for_function("() => location.hash === '#/cauhinhai/ai-tri-thuc'")

            # Back steps match exact navigation: ai-tri-thuc -> ai-co-ban -> kho/bien_dong -> kho/ton_kho -> donhang -> hoithoai
            page.go_back()
            page.wait_for_function("() => location.hash === '#/cauhinhai/ai-co-ban'")
            page.go_back()
            page.wait_for_function("() => location.hash === '#/kho/bien_dong'")
            page.go_back()
            page.wait_for_function("() => location.hash === '#/kho/ton_kho'")
            page.go_back()
            page.wait_for_function("() => location.hash === '#/donhang'")
            page.go_back()
            page.wait_for_function("() => location.hash === '#/hoithoai'")
            assert base in page.url

            # Forward back to donhang
            page.go_forward()
            page.wait_for_function("() => location.hash === '#/donhang'")

            # TC-NAV-13 + TC-NAV-03 + TC-NAV-10: Back rồi chuyển menu khác cắt nhánh forward;
            # Hội thoại / Khách hàng Back/Forward & giữ nháp qua refresh không push history
            page.go_back()
            page.wait_for_function("() => location.hash === '#/hoithoai'")
            page.locator(f'#convlist [data-conv="{conv_a}"]').click()
            page.wait_for_function(f"() => location.hash === '#/hoithoai?conv={conv_a}'")
            page.wait_for_function(f"() => typeof state !== 'undefined' && state.convDangMo && state.convDangMo.id === '{conv_a}'")
            page.fill('#replyform [name="text"]', "Nháp tin nhắn không mất khi refresh")
            h_conv = page.evaluate("_NAV.idx")
            page.evaluate("refresh()")
            page.wait_for_timeout(300)
            assert page.evaluate("_NAV.idx") == h_conv
            assert page.input_value('#replyform [name="text"]') == "Nháp tin nhắn không mất khi refresh"
            page.go_back()
            page.wait_for_function("() => location.hash === '#/hoithoai'")
            page.go_forward()
            page.wait_for_function(f"() => location.hash === '#/hoithoai?conv={conv_a}'")
            page.go_back()
            page.wait_for_function("() => location.hash === '#/hoithoai'")

            page.click('button.rail__item[data-view="khachhang"]')
            page.wait_for_function("() => location.hash === '#/khachhang'")
            assert page.evaluate("() => _NAV.hashes.slice(0, _NAV.idx + 1)") == ["#/hoithoai", "#/khachhang"]
            page.locator(f'#contactlist [data-contact="{ct_a}"]').click()
            page.wait_for_function(f"() => location.hash === '#/khachhang?contact={ct_a}'")
            expect(page.locator("#contactdetail")).to_contain_text(f"Khách {marker}")
            page.go_back()
            page.wait_for_function("() => location.hash === '#/khachhang'")

            # TC-NAV-02 + TC-NAV-16: Order detail + Escape + Task detail Back/Forward & Close without loop
            page.click('button.rail__item[data-view="donhang"]')
            page.wait_for_function("() => location.hash === '#/donhang'")
            page.locator(f'#orders tr[data-orow="{ord_a}"]').click()
            page.wait_for_function(f"() => location.hash === '#/donhang?order={ord_a}'")
            expect(page.locator("#orderDetail")).to_be_visible()

            page.go_back()
            page.wait_for_function("() => location.hash === '#/donhang'")
            expect(page.locator("#orderDetail")).to_be_hidden()

            page.go_forward()
            page.wait_for_function(f"() => location.hash === '#/donhang?order={ord_a}'")
            expect(page.locator("#orderDetail")).to_be_visible()

            # Close via [data-odong]: pops back to #/donhang, next Back goes to #/khachhang (NOT reopen order!)
            page.click("#orderDetail [data-odong]")
            page.wait_for_function("() => location.hash === '#/donhang'")
            expect(page.locator("#orderDetail")).to_be_hidden()
            page.go_back()
            page.wait_for_function("() => location.hash === '#/khachhang'")
            expect(page.locator("#orderDetail")).to_be_hidden()

            # Re-open order & test Escape close also cleans URL without loop
            page.click('button.rail__item[data-view="donhang"]')
            page.wait_for_function("() => location.hash === '#/donhang'")
            page.locator(f'#orders tr[data-orow="{ord_a}"]').click()
            page.wait_for_function(f"() => location.hash === '#/donhang?order={ord_a}'")
            page.keyboard.press("Escape")
            page.wait_for_function("() => location.hash === '#/donhang'")
            expect(page.locator("#orderDetail")).to_be_hidden()
            page.go_back()
            page.wait_for_function("() => location.hash === '#/khachhang'")
            expect(page.locator("#orderDetail")).to_be_hidden()

            # TC-NAV-08: Filters, search, dropdown, modal do NOT push history
            h_before_filter = page.evaluate("_NAV.idx")
            page.click("#btn-loc-khach")
            page.click("#khachLocKhung [data-sp-loc-apply]")
            page.fill('#contactsearch [name="q"]', "Test")
            page.click("#gopMo")
            page.click("#gopDong")
            assert page.evaluate("_NAV.idx") == h_before_filter

            # TC-NAV-04: Notification bell & Audit Log deep-link creates ONLY 1 entry
            page.click("#chuongNut")
            page.locator("#chuongDs .chuong__dong", has_text=f"Duyệt đơn {marker}").click()
            page.wait_for_function(f"() => location.hash === '#/donhang?order={ord_a}'")
            expect(page.locator("#orderDetail")).to_be_visible()
            # One Back goes straight back to #/khachhang (not intermediate #/donhang!)
            page.go_back()
            page.wait_for_function("() => location.hash === '#/khachhang'")

            # Close drawer from notification flow stays on list (replaceState, no loop)
            page.go_forward()
            page.wait_for_function(f"() => location.hash === '#/donhang?order={ord_a}'")
            page.click("#orderDetail [data-odong]")
            page.wait_for_function("() => location.hash === '#/donhang'")
            expect(page.locator("#orderDetail")).to_be_hidden()

            # Audit log -> order detail (filter without pushing history, then click link)
            page.evaluate("doiMan('ht-nhat-ky')")
            page.wait_for_function("() => location.hash === '#/hethong/ht-nhat-ky'")
            h_nk = page.evaluate("_NAV.idx")
            page.locator('#ht-nhat-ky [data-nk-loc] [name="q"]').fill(f"ORD-A-{marker}")
            page.locator('#ht-nhat-ky [data-nk-loc] [name="loai_doi_tuong"]').select_option("don_hang")
            page.locator('#ht-nhat-ky [data-nk-loc] button[type="submit"]').click()
            assert page.evaluate("_NAV.idx") == h_nk
            page.locator(f'#ht-nhat-ky [data-nk-lk="don_hang|{ord_a}"]').first.click()
            page.wait_for_function(f"() => location.hash === '#/donhang?order={ord_a}'")
            page.go_back()
            page.wait_for_function("() => location.hash === '#/hethong/ht-nhat-ky'")

            # TC-NAV-05 + TC-NAV-02 Task detail: F5 reload restores deep URL (tab + detail)
            page.goto(f"{base}/#/donhang?order={ord_a}&otab=van_chuyen", wait_until="load")
            page.wait_for_function(f"() => typeof dhState !== 'undefined' && dhState.openId === '{ord_a}'")
            expect(page.locator('#orderDetail .dh-tab[data-otab="van_chuyen"]')).to_have_class(
                __import__("re").compile(r"is-on")
            )
            page.reload(wait_until="load")
            page.wait_for_function(f"() => typeof dhState !== 'undefined' && dhState.openId === '{ord_a}'")
            assert page.evaluate("location.hash") == f"#/donhang?order={ord_a}&otab=van_chuyen"

            page.goto(f"{base}/#/congviec/cv-danh-sach", wait_until="load")
            page.wait_for_function("() => typeof cvx !== 'undefined' && location.hash === '#/congviec/cv-danh-sach'")
            page.locator(f'#cv-danh-sach [data-cvx-mo="{task_a}"]').first.click()
            page.wait_for_function(f"() => location.hash === '#/congviec/cv-danh-sach?task={task_a}'")
            expect(page.locator("#cvxCt")).to_be_visible()
            page.click("#cvxCt [data-cvx-dong]")
            page.wait_for_function("() => location.hash === '#/congviec/cv-danh-sach'")
            expect(page.locator("#cvxCt")).to_be_hidden()
            page.go_back()
            page.wait_for_function("() => location.hash !== '#/congviec/cv-danh-sach?task=' + '" + str(task_a) + "'")

            page.goto(f"{base}/#/congviec/cv-danh-sach?task={task_a}", wait_until="load")
            page.wait_for_function(f"() => typeof cvx !== 'undefined' && cvx.moId === '{task_a}'")
            expect(page.locator("#cvxCt")).to_be_visible()

            page.goto(f"{base}/#/khachhang?contact={ct_a}", wait_until="load")
            page.wait_for_function(f"() => typeof state !== 'undefined' && state.openContact === '{ct_a}'")
            page.reload(wait_until="load")
            page.wait_for_function(f"() => typeof state !== 'undefined' && state.openContact === '{ct_a}'")
            expect(page.locator("#contactdetail")).to_contain_text(f"Khách {marker}")

            # TC-NAV-09: Legacy hash routes map through MAN_CU and normalize
            page.goto(f"{base}/#/ca", wait_until="load")
            page.wait_for_function("() => location.hash === '#/congviec/cv-ca-truc'")
            page.goto(f"{base}/#/nhatky", wait_until="load")
            page.wait_for_function("() => location.hash === '#/hethong/ht-nhat-ky'")

            # TC-NAV-11: Invalid hash / invalid object id
            assert page_errs == [] and console_errs == []
            page.goto(f"{base}/#/khong-ton-tai/abc", wait_until="load")
            page.wait_for_function("() => location.hash === '#/hoithoai'")
            page.goto(f"{base}/#/donhang?order=00000000-0000-0000-0000-000000000000", wait_until="load")
            page.wait_for_function("() => location.hash === '#/donhang'")
            expect(page.locator("#orderDetail")).to_be_hidden()
            assert all("404" in e for e in console_errs), console_errs
            console_errs.clear()

            # TC-NAV-15: Rapid view switching while order detail API is delayed
            def delay_order(route):
                time.sleep(0.45)
                route.continue_()

            page.route(f"**/api/orders/{ord_a}", delay_order)
            page.click('button.rail__item[data-view="donhang"]')
            page.wait_for_function("() => location.hash === '#/donhang'")
            page.locator(f'#orders tr[data-orow="{ord_a}"]').click()
            page.click('button.rail__item[data-view="hoithoai"]')
            page.wait_for_function("() => location.hash === '#/hoithoai'")
            time.sleep(0.6)
            assert page.evaluate("state.view") == "hoithoai"
            expect(page.locator("#orderDetail")).to_be_hidden()
            page.unroute(f"**/api/orders/{ord_a}")

            # TC-NAV-18: Rapid Back/Forward bursts stay consistent without duplicate fetch/error
            api_hits = []
            page.on("request", lambda r: api_hits.append(r.url) if "/api/orders" in r.url else None)
            page.click('button.rail__item[data-view="donhang"]')
            page.click('button.rail__item[data-view="kho"]')
            page.go_back()
            page.go_back()
            page.go_forward()
            page.wait_for_function("() => location.hash === '#/donhang'")
            assert page.evaluate("window._baUxNavGan === true")
            assert len([u for u in api_hits if u.endswith("/api/orders") or "/api/orders?" in u]) <= 2, api_hits
            assert page_errs == [] and console_errs == []

            # TC-NAV-14: Logout then press Back must NOT expose old session data
            page.click('button.rail__item[data-view="hoithoai"]')
            page.locator(f'#convlist [data-conv="{conv_a}"]').click()
            page.wait_for_function(f"() => location.hash === '#/hoithoai?conv={conv_a}'")
            with page.expect_navigation(wait_until="load"):
                page.click("#railTaiKhoanNut")
                page.click("#logout")
            page.wait_for_function("() => !document.getElementById('cong').classList.contains('is-off')")
            assert page.evaluate("location.hash") == ""
            page.go_back()
            page.wait_for_timeout(300)
            assert not page.evaluate("document.getElementById('cong').classList.contains('is-off')")
            assert f"Khách 1 {marker}" not in (page.locator("#convdetail").inner_text() or "")
            ctx.close()

            # ---------------- TC-NAV-06: Limited RBAC ----------------
            ctx_lim = browser.new_context(viewport={"width": 1440, "height": 900})
            ctx_lim.add_cookies([{"name": TEN_COOKIE, "value": tok_limited, "url": base}])
            p_lim = ctx_lim.new_page()
            p_lim.goto(f"{base}/#/nhansu/ns-vai-tro", wait_until="load")
            p_lim.wait_for_function("() => typeof _NAV !== 'undefined' && _NAV.sanSang === true")
            assert p_lim.evaluate("state.view") in ("hoithoai", "donhang")
            assert p_lim.evaluate("location.hash") != "#/nhansu/ns-vai-tro"
            p_lim.goto(f"{base}/#/donhang?order={ord_b}", wait_until="load")
            p_lim.wait_for_function("() => location.hash === '#/donhang'")
            expect(p_lim.locator("#orderDetail")).to_be_hidden()
            ctx_lim.close()

            # ---------------- TC-NAV-07 & TC-NAV-17: Login + Force Password Change restore URL ----------------
            ctx_login = browser.new_context(viewport={"width": 1440, "height": 900})
            p_in = ctx_login.new_page()
            p_in.goto(f"{base}/#/donhang?order={ord_a}", wait_until="load")
            p_in.wait_for_function("() => !document.getElementById('cong').classList.contains('is-off')")
            p_in.fill('#loginform [name="ten_dang_nhap"]', u_login)
            p_in.fill('#loginform [name="mat_khau"]', pw_init)
            p_in.click('#loginform button[type="submit"]')
            p_in.wait_for_function(f"() => typeof dhState !== 'undefined' && dhState.openId === '{ord_a}'")
            expect(p_in.locator("#orderDetail")).to_be_visible()
            ctx_login.close()

            ctx_force = browser.new_context(viewport={"width": 1440, "height": 900})
            p_fc = ctx_force.new_page()
            p_fc.goto(f"{base}/#/cauhinhai/ai-tri-thuc", wait_until="load")
            p_fc.wait_for_function("() => !document.getElementById('cong').classList.contains('is-off')")
            p_fc.fill('#loginform [name="ten_dang_nhap"]', u_force)
            p_fc.fill('#loginform [name="mat_khau"]', pw_init)
            p_fc.click('#loginform button[type="submit"]')
            p_fc.wait_for_function("() => !document.getElementById('congMk').classList.contains('is-off')")
            assert p_fc.evaluate("location.hash") == "#/cauhinhai/ai-tri-thuc"
            p_fc.fill('#mkform [name="mat_khau_cu"]', pw_init)
            p_fc.fill('#mkform [name="mat_khau_moi"]', pw_new)
            p_fc.fill('#mkform [name="nhac_lai"]', pw_new)
            p_fc.click('#mkform button[type="submit"]')
            p_fc.wait_for_function("() => !document.getElementById('cong').classList.contains('is-off')", timeout=10000)
            p_fc.fill('#loginform [name="ten_dang_nhap"]', u_force)
            p_fc.fill('#loginform [name="mat_khau"]', pw_new)
            p_fc.click('#loginform button[type="submit"]')
            p_fc.wait_for_function("() => typeof _NAV !== 'undefined' && _NAV.sanSang === true && location.hash === '#/cauhinhai/ai-tri-thuc'")
            ctx_force.close()

            # ---------------- TC-NAV-03: Mobile (390x844) Back in Conversation & Menu Drawer ----------------
            ctx_mob = browser.new_context(viewport={"width": 390, "height": 844})
            ctx_mob.add_cookies([{"name": TEN_COOKIE, "value": tok_mob, "url": base}])
            p_mob = ctx_mob.new_page()
            mob_page_errs = []
            p_mob.on("pageerror", lambda e: mob_page_errs.append(e.stack or str(e)))
            p_mob.goto(base, wait_until="load")
            p_mob.wait_for_function("() => typeof _NAV !== 'undefined' && _NAV.sanSang === true")
            p_mob.locator(f'#convlist [data-conv="{conv_a}"]').click()
            p_mob.wait_for_function(f"() => location.hash === '#/hoithoai?conv={conv_a}'")
            expect(p_mob.locator(".convo")).to_have_class(__import__("re").compile(r"is-chat-active"))
            p_mob.go_back()
            p_mob.wait_for_function("() => location.hash === '#/hoithoai'")
            assert not p_mob.evaluate("document.querySelector('.convo').classList.contains('is-chat-active')")
            p_mob.locator(f'#convlist [data-conv="{conv_b}"]').click()
            p_mob.wait_for_function(f"() => location.hash === '#/hoithoai?conv={conv_b}'")
            p_mob.click("#btn-convo-back")
            p_mob.wait_for_function("() => location.hash === '#/hoithoai'")
            assert not p_mob.evaluate("document.querySelector('.convo').classList.contains('is-chat-active')")

            # Mobile drawer navigation + Order detail Back/Forward
            p_mob.click("#railMo")
            assert p_mob.evaluate("document.getElementById('rail').classList.contains('is-mo')")
            p_mob.click('button.rail__item[data-view="donhang"]')
            p_mob.wait_for_function("() => location.hash === '#/donhang'")
            assert not p_mob.evaluate("document.getElementById('rail').classList.contains('is-mo')")
            p_mob.locator(f'#orders article.dh-card[data-orow="{ord_a}"]').click()
            p_mob.wait_for_function(f"() => location.hash === '#/donhang?order={ord_a}'")
            expect(p_mob.locator("#orderDetail")).to_be_visible()
            p_mob.go_back()
            p_mob.wait_for_function("() => location.hash === '#/donhang'")
            expect(p_mob.locator("#orderDetail")).to_be_hidden()
            assert mob_page_errs == []
            ctx_mob.close()

            browser.close()
    finally:
        server.should_exit = True
        thread.join(timeout=5)
        try:
            sock.close()
        except OSError:
            pass
