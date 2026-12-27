"""Kiểm thử giao diện Tạo & Chỉnh sửa Đơn hàng B1-Lean (BA-DH-01.2 & WP-CM-08 GĐ3)
— BIẾN THỂ ERPNext của dashboard.

VÌ SAO LÀ TỆP RIÊNG
-------------------
Dashboard có hai biến thể (xem `tests/unit/dashboard/test_hai_bien_the_giao_dien.py`).
Tệp `test_ba_dh_01_2_tao_don_ui.py` cạnh đây canh Drawer tạo đơn của biến thể mặc
định (kho Postgres: `index.html` + `src/thuong-mai/05c-don-tao.js`). Tệp này canh
Modal Tạo/Sửa đơn 5 nhóm của biến thể ERPNext (`index-erpnext.html` +
`src/thuong-mai-erpnext/`). Hai bộ mã khai trùng tên hàm với nghĩa khác nhau
(`hienNutTaoDonHT`, `donTaoKhung`…), nên gộp chung một tệp test là bộ này đè
khẳng định của bộ kia mà không ai thấy. Test trình duyệt bật `ERP_LOAI=erpnext`
để máy chủ thử phục vụ đúng `index-erpnext.html`.

Gồm hai lớp:
  1. Unit test JS (`node`) luôn chạy: điều kiện hiển thị nút tạo đơn trên cả màn
     Hội thoại (`hoi_thoai.doc` + `don.tao` + `kho.doc`, chặn nhóm & Phòng thử) và
     màn Đơn hàng (`#dhNutTaoDon` yêu cầu `don.tao` + `kho.doc`, chặn tài khoản chỉ có
     `don.sua`), tìm kiếm không dấu, gộp dòng trùng SKU, hủy hiệu lực báo giá ngay khi
     sửa dữ liệu thương mại, và phân biệt sửa giao hàng vs sửa thương mại.
  2. Playwright E2E thật trên `kiemthu` (bật bằng `RUN_BROWSER_E2E=1` hoặc
     `RUN_ORDER_UI_BROWSER=1`): mở Modal Tạo đơn 5 nhóm từ màn Hội thoại (gắn khách
     & hội thoại theo ngữ cảnh) và từ màn Đơn hàng (autocomplete khách hàng, tự điền
     họ tên/SĐT/địa chỉ, nút Tạo đơn trực tiếp `Xác nhận đơn hàng`), và kiểm tra Mobile
     390x844 không tràn ngang.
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
import sys
import threading
import time
from urllib.parse import urlsplit
import uuid

import asyncpg
import pytest

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("GCP_PROJECT_ID", "test")

from tests.conftest import co_bat_trinh_duyet  # noqa: E402
from tests.node_tam import chay_node  # noqa: E402

SRC_NEN = (ROOT / "dashboard" / "src" / "nen/01-nen.js").read_text(encoding="utf-8")
SRC_05 = (ROOT / "dashboard" / "src" / "thuong-mai-erpnext/05-don-kho.js").read_text(encoding="utf-8")
SRC_05C = (ROOT / "dashboard" / "src" / "thuong-mai-erpnext/05c-don-tao.js").read_text(encoding="utf-8")
# Tệp dùng chung cho cả hai biến thể: khu vực Đơn hàng trong ngăn Chi tiết hội thoại.
SRC_19 = (ROOT / "dashboard" / "src" / "hoi-thoai/19-trach-nhiem.js").read_text(encoding="utf-8")
HTML = (ROOT / "dashboard" / "index-erpnext.html").read_text(encoding="utf-8")


def _chay_node(script: str) -> dict:
    node = shutil.which("node")
    assert node, "Cần node để chạy kiểm thử logic JS"
    r = chay_node(node, script, capture_output=True, text=True, encoding="utf-8", timeout=15)
    assert r.returncode == 0, f"Node lỗi:\n{r.stderr}"
    return json.loads(r.stdout)


# ══ 1 · Unit test JS: phân quyền, loại hội thoại, gộp SKU & hủy hiệu lực báo giá ══

def test_quyen_va_loai_hoi_thoai_hien_nut_tao_don():
    # Màn Đơn hàng (#view-donhang) có nút + Tạo đơn hàng (#dhNutTaoDon) ẩn mặc định chờ kiểm quyền don.tao + kho.doc
    vung_don = HTML[HTML.index('<section class="view" data-view="donhang"'):HTML.index('<section class="view" data-view="sanpham"')]
    assert 'id="dhNutTaoDon"' in vung_don and "+ Tạo đơn hàng" in vung_don

    phan_quyen = SRC_05C[:SRC_05C.index("/* ---------------- vòng đời Modal")]
    phan_toolbar = SRC_05[SRC_05.index("function dhCapNhatQuyenToolbar"):SRC_05.index("function dhCapNhatChieuCaoToolbar")]
    phan_don_ht = SRC_19[SRC_19.index("function _veDongDonHT"):SRC_19.index('/* "Giao cho…"')]
    script = (
        """
        const state = { toiQuyen: new Set(), donHT: {}, toiId: "u1", moChiTietHT: "c1" };
        const fakeList = { innerHTML: "" };
        const fakeNutTaoDon = { hidden: true };
        const $ = (s) => (s === "#convo-drawer-don-list" ? fakeList : (s === "#dhNutTaoDon" ? fakeNutTaoDon : null));
        function coQuyen(q) { return Boolean(state.toiQuyen && state.toiQuyen.has(q)); }
        function esc(s) { return String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c])); }
        function laNhom(c) { return Number(c && c.thread_type) === 1; }
        function clock() { return "vừa xong"; }
        const ORDER_LABEL = { da_chot: "Đã chốt", cho_duyet: "Chờ duyệt", cho_dong_bo: "Chờ đồng bộ kho" };
        const ORDER_TONE = { da_chot: "chot", cho_duyet: "duyet", cho_dong_bo: "duyet" };
        function vnd(n) { return Number(n || 0).toLocaleString("vi-VN") + "đ"; }
        """
        + phan_quyen
        + phan_toolbar
        + phan_don_ht
        + """
        const htThuong = { id: "c1", channel: "webchat", thread_type: 0 };
        const htNhom = { id: "c2", channel: "zalo_personal", thread_type: 1 };
        const htPhongThu = { id: "c3", channel: "phong_thu", thread_type: 0 };
        const htSandbox = { id: "c4", channel: "webchat", la_phong_thu: true };

        state.toiQuyen = new Set(["hoi_thoai.doc", "don.tao", "kho.doc", "don.doc"]);
        state.donHT = { c1: { daTai: true, items: [] } };
        dhCapNhatQuyenToolbar();
        const duQuyen = {
          nutToolbarAn: fakeNutTaoDon.hidden,
          thuong: hienNutTaoDonHT(htThuong),
          nhom: hienNutTaoDonHT(htNhom),
          phongThu: hienNutTaoDonHT(htPhongThu),
          sandbox: hienNutTaoDonHT(htSandbox),
          htmlThuong: veMucDonHangHT(htThuong),
          htmlNhom: veMucDonHangHT(htNhom),
          htmlPhongThu: veMucDonHangHT(htPhongThu),
        };

        // Tài khoản chỉ có don.sua (không có don.tao) -> KHÔNG được thấy nút tạo đơn mới
        state.toiQuyen = new Set(["hoi_thoai.doc", "don.doc", "don.sua", "kho.doc"]);
        dhCapNhatQuyenToolbar();
        const chiCoDonSua = {
          nutToolbarAn: fakeNutTaoDon.hidden,
          nutHt: hienNutTaoDonHT(htThuong),
          htmlHt: veMucDonHangHT(htThuong),
        };

        state.toiQuyen = new Set(["hoi_thoai.doc", "don.tao"]);
        dhCapNhatQuyenToolbar();
        const thieuKho = { nutToolbarAn: fakeNutTaoDon.hidden, nut: hienNutTaoDonHT(htThuong), html: veMucDonHangHT(htThuong) };

        state.toiQuyen = new Set(["hoi_thoai.doc", "don.doc", "kho.doc"]);
        dhCapNhatQuyenToolbar();
        const thieuTao = { nutToolbarAn: fakeNutTaoDon.hidden, nut: hienNutTaoDonHT(htThuong), html: veMucDonHangHT(htThuong) };

        // Không có don.doc nhưng có don.tao + kho.doc: taiDonHoiThoai vẫn vẽ ngay đơn vừa tạo.
        state.toiQuyen = new Set(["hoi_thoai.doc", "don.tao", "kho.doc"]);
        state.donHT = { c1: { vuaTao: { ma_don: "DH-VUA-TAO", trang_thai: "cho_duyet", tong_tien: 280000, payable_total_vnd: 280000 } } };
        taiDonHoiThoai("c1", true);

        console.log(JSON.stringify({ duQuyen, chiCoDonSua, thieuKho, thieuTao, khongDonDocHtml: fakeList.innerHTML }));
        """
    )
    out = _chay_node(script)
    assert out["duQuyen"]["nutToolbarAn"] is False
    assert out["duQuyen"]["thuong"] is True
    assert out["duQuyen"]["nhom"] is False
    assert out["duQuyen"]["phongThu"] is False
    assert out["duQuyen"]["sandbox"] is False
    assert "+ Tạo đơn" in out["duQuyen"]["htmlThuong"]
    assert out["duQuyen"]["htmlNhom"] == ""
    assert out["duQuyen"]["htmlPhongThu"] == ""

    assert out["chiCoDonSua"]["nutToolbarAn"] is True
    assert out["chiCoDonSua"]["nutHt"] is False
    assert "+ Tạo đơn" not in out["chiCoDonSua"]["htmlHt"]

    assert out["thieuKho"]["nutToolbarAn"] is True
    assert out["thieuKho"]["nut"] is False
    assert "+ Tạo đơn" not in out["thieuKho"]["html"]
    assert "kho.doc" in out["thieuKho"]["html"]

    assert out["thieuTao"]["nutToolbarAn"] is True
    assert out["thieuTao"]["nut"] is False
    assert "+ Tạo đơn" not in out["thieuTao"]["html"]
    assert "DH-VUA-TAO" in out["khongDonDocHtml"]


def test_tim_kiem_gop_sku_tinh_tong_va_van_tay_idempotency():
    # Bản gốc của nhánh tính năng cắt từ `function _boDauTiengViet`. Khi gộp, hàm
    # ấy nhường chỗ cho `khongDau` dùng chung ở nen/01-nen.js (một bộ bỏ dấu cho
    # cả dashboard), nên ghép phần nền vào trước rồi cắt từ khai báo `donForm`.
    phan_logic = (SRC_NEN[SRC_NEN.index("function khongDau"):SRC_NEN.index("async function api")]
                  + SRC_05C[SRC_05C.index("const donForm = {"):SRC_05C.index("/* ---------------- Tính báo giá sống")])
    phan_vt = SRC_05C[SRC_05C.index("function _donVanTayLenh"):SRC_05C.index("async function _donGuiLuu")]
    script = (
        """
        const toasts = [];
        function toast(m) { toasts.push(m); }
        function num(n) { return String(n); }
        function coQuyen() { return true; }
        function _donVeGiaoDienHienHanh() {}
        """
        + phan_logic
        + phan_vt
        + """
        donForm.danhMucSp = [
          { item_code: "SKU-01", item_name: "Kem dưỡng ẩm Blanica", trang_thai_kinh_doanh: "dang_ban", co_gia: true, gia_ban_vnd: 250000, co_bin: true, available_for_sale: 8, hold_active: false },
          { item_code: "SKU-02", item_name: "Serum phục hồi", trang_thai_kinh_doanh: "dang_ban", co_gia: true, gia_ban_vnd: 350000, co_bin: true, available_for_sale: 4, hold_active: false },
          { item_code: "SKU-HOLD", item_name: "Mặt nạ khóa tồn", trang_thai_kinh_doanh: "dang_ban", co_gia: true, gia_ban_vnd: 120000, co_bin: true, available_for_sale: 5, hold_active: true },
        ];
        const timKhongDau = _donLocGoiYSp("kem duong").map((x) => x.item_code);
        const timSku = _donLocGoiYSp("sku-02").map((x) => x.item_code);

        // Chọn trùng SKU-01 hai lần -> tăng số lượng trên dòng cũ, không tạo dòng trùng
        _donThemHoacTangSp("SKU-01");
        donForm.quote = { quote_token: "qt_test_1" };
        donForm.quoteDaXacNhan = true;
        _donThemHoacTangSp("SKU-01");
        const quoteBiHuyKhiTangSl = donForm.quote === null && donForm.quoteBiHuyDoSua === true && donForm.quoteDaXacNhan === false;

        _donThemHoacTangSp("SKU-02");
        // SKU đang bị khóa kiểm kê (Stock Hold) bị chặn thêm vào đơn
        _donThemHoacTangSp("SKU-HOLD");

        // Kiểm tra phát hiện sửa thông tin giao hàng vs sửa dữ liệu thương mại
        donForm.cheDo = "edit";
        donForm.banGocSua = { chuoiThuongMai: _donChuoiThuongMaiHienTai(), soLuongTheoSku: { "SKU-01": 2, "SKU-02": 1 } };
        donForm.khachDiaChi = "99 Nguyễn Huệ, Quận 1";
        const chiSuaGiaoHang = _donCoThayDoiThuongMaiKhiSua() === false;
        donForm.shippingFeeVnd = 30000;
        const doiPhiShipLaThuongMai = _donCoThayDoiThuongMaiKhiSua() === true;

        // Kiểm tra vân tay idempotency giữ nguyên khi payload không đổi và xoay mới khi đổi báo giá / địa chỉ
        donForm.quote = { quote_token: "qt_a" };
        const fp1 = _donVanTayLenh("cho_duyet", "Chị Lan", "0901234567", "12 Lê Lợi");
        const fp2 = _donVanTayLenh("cho_duyet", "Chị Lan", "0901234567", "12 Lê Lợi");
        const fp3 = _donVanTayLenh("cho_duyet", "Chị Lan", "0901234567", "99 Nguyễn Huệ");
        donForm.quote = { quote_token: "qt_b" };
        const fp4 = _donVanTayLenh("cho_duyet", "Chị Lan", "0901234567", "12 Lê Lợi");

        console.log(JSON.stringify({
          timKhongDau,
          timSku,
          items: donForm.items,
          quoteBiHuyKhiTangSl,
          chiSuaGiaoHang,
          doiPhiShipLaThuongMai,
          sameFp: fp1 === fp2,
          diffAddrFp: fp1 !== fp3,
          diffQuoteFp: fp1 !== fp4,
          toasts,
        }));
        """
    )
    out = _chay_node(script)
    assert out["timKhongDau"] == ["SKU-01"]
    assert out["timSku"] == ["SKU-02"]
    assert len(out["items"]) == 2
    assert out["items"][0]["item_code"] == "SKU-01" and out["items"][0]["qty"] == 2
    assert out["items"][1]["item_code"] == "SKU-02" and out["items"][1]["qty"] == 1
    assert out["quoteBiHuyKhiTangSl"] is True
    assert out["chiSuaGiaoHang"] is True
    assert out["doiPhiShipLaThuongMai"] is True
    assert out["sameFp"] is True
    assert out["diffAddrFp"] is True
    assert out["diffQuoteFp"] is True
    assert any("Stock Hold" in t for t in out["toasts"])


# ══ 2 · Playwright E2E trên kiemthu ══════════════════════════════════════════

@pytest.mark.skipif(
    not co_bat_trinh_duyet("RUN_ORDER_UI_BROWSER"),
    reason="Opt-in Playwright E2E (đặt RUN_BROWSER_E2E=1 hoặc RUN_ORDER_UI_BROWSER=1)",
)
def test_tao_don_thu_cong_playwright_kiemthu(monkeypatch, tmp_path):
    import uvicorn
    from playwright.sync_api import expect, sync_playwright
    from agent import db
    from agent.api.routes import TEN_COOKIE
    from agent.config import settings
    from agent.security.xac_thuc import bam_token
    from agent.main import app

    dsn = dsn_kiemthu_trinh_duyet()
    assert urlsplit(dsn).path == "/kiemthu", "Tuyệt đối không chạy fixture UI trên production"

    marker = "CM08-HT-" + uuid.uuid4().hex[:6].upper()
    uid = uuid.uuid4()
    token = uuid.uuid4().hex + uuid.uuid4().hex
    acc_id = uuid.uuid4()
    ct_a, ct_b, ct_g = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    cp_a, cp_b, cp_g = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    cv_a, cv_b, cv_g = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()

    async def setup():
        c = await asyncpg.connect(dsn)
        await c.set_type_codec("jsonb", encoder=json.dumps, decoder=json.loads, schema="pg_catalog")
        async with c.transaction():
            await c.execute(
                "INSERT INTO nguoi_dung (id, ten_dang_nhap, mat_khau_bam, ho_ten, vai_tro) "
                "VALUES ($1, $2, 'x', 'NV Tạo Đơn B1', 'quan_tri')",
                uid, marker,
            )
            await c.execute(
                "INSERT INTO nguoi_dung_vai_tro (nguoi_dung_id, vai_tro_id) "
                "SELECT $1, id FROM vai_tro WHERE ten = 'Quản trị'",
                uid,
            )
            await c.execute(
                "INSERT INTO phien (token, nguoi_dung_id, het_han) VALUES ($1, $2, now() + interval '1 hour')",
                bam_token(token), uid,
            )
            await c.execute(
                "INSERT INTO channel_accounts (id, channel, display_name, external_account_id, status, agent_bat) "
                "VALUES ($1, 'webchat', $2, $3, 'active', true)",
                acc_id, f"Webchat {marker}", f"ext-{marker}",
            )
            await c.execute(
                "INSERT INTO account_memberships (account_id, user_id, role) VALUES ($1, $2, 'owner')",
                acc_id, uid,
            )
            for cid_k, ten_k, sdt_k, prof_k in [
                (ct_a, f"Chị Lan {marker}", "0912345678", {"dia_chi": "12 Lê Lợi, Phường Bến Thành, Quận 1, TP Hồ Chí Minh"}),
                (ct_b, f"Anh Minh {marker}", "0987654321", {}),
                (ct_g, f"Nhóm Sỉ {marker}", None, {}),
            ]:
                await c.execute(
                    "INSERT INTO contacts (id, display_name, phone, profile) VALUES ($1, $2, $3, $4)",
                    cid_k, ten_k, sdt_k, prof_k,
                )
            for cp_id, cid_k, ext_u in [
                (cp_a, ct_a, f"u-a-{marker}"),
                (cp_b, ct_b, f"u-b-{marker}"),
                (cp_g, ct_g, f"group:{marker}"),
            ]:
                await c.execute(
                    "INSERT INTO contact_points (id, contact_id, channel_account_id, external_user_id) VALUES ($1, $2, $3, $4)",
                    cp_id, cid_k, acc_id, ext_u,
                )
            for cv_id, cid_k, cp_id, ten_k, tt_v, ref_u in [
                (cv_a, ct_a, cp_a, f"Chị Lan {marker}", 0, f"u-a-{marker}"),
                (cv_b, ct_b, cp_b, f"Anh Minh {marker}", 0, f"u-b-{marker}"),
                (cv_g, ct_g, cp_g, f"Nhóm Sỉ {marker}", 1, f"group:{marker}"),
            ]:
                await c.execute(
                    "INSERT INTO conversations (id, account_id, contact_id, contact_point_id, channel, nen_tang, external_id, customer_name, customer_ref, mode, status, state, thread_type, assigned_to, updated_at) "
                    "VALUES ($1, $2, $3, $4, 'webchat', 'webchat', $5, $6, $5, 'human', 'escalated', 'open', $7, $8, now() + interval '10 years')",
                    cv_id, acc_id, cid_k, cp_id, ref_u, ten_k, tt_v, uid,
                )
        await c.close()

    async def cleanup():
        c = await asyncpg.connect(dsn)
        try:
            ds_cv = [cv_a, cv_b, cv_g]
            await c.execute("DELETE FROM order_items WHERE order_id IN (SELECT id FROM orders WHERE conversation_id = ANY($1::uuid[]))", ds_cv)
            await c.execute("DELETE FROM quote_snapshots WHERE conversation_id = ANY($1::uuid[])", ds_cv)
            await c.execute("DELETE FROM orders WHERE conversation_id = ANY($1::uuid[])", ds_cv)
            await c.execute("DELETE FROM conversation_reads WHERE conversation_id = ANY($1::uuid[])", ds_cv)
            await c.execute("DELETE FROM messages WHERE conversation_id = ANY($1::uuid[])", ds_cv)
            await c.execute("DELETE FROM conversations WHERE id = ANY($1::uuid[])", ds_cv)
            await c.execute("DELETE FROM contact_points WHERE id = ANY($1::uuid[])", [cp_a, cp_b, cp_g])
            await c.execute("DELETE FROM contacts WHERE id = ANY($1::uuid[])", [ct_a, ct_b, ct_g])
            await c.execute("DELETE FROM account_memberships WHERE account_id = $1", acc_id)
            await c.execute("DELETE FROM channel_accounts WHERE id = $1", acc_id)
            await c.execute("DELETE FROM phien WHERE nguoi_dung_id = $1", uid)
            await c.execute("DELETE FROM nguoi_dung_vai_tro WHERE nguoi_dung_id = $1", uid)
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
    monkeypatch.setattr(settings, "erp_loai", "erpnext")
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
            errors: list[str] = []
            console_errors: list[str] = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.on("console", lambda m: console_errors.append(m.text) if m.type == "error" else None)

            # 1. Hội thoại nhóm: tuyệt đối không hiện nút + Tạo đơn trên header hay trong ngăn Chi tiết.
            page.goto(f"{base}/#/hoithoai?conv={cv_g}")
            page.locator(f'#convdetail[data-conv-id="{cv_g}"]').wait_for(timeout=15000)
            assert page.locator("#btn-tao-don-ht").count() == 0
            page.locator("#btn-chitiet-ht").click()
            page.locator("#convo-drawer").wait_for(timeout=5000)
            assert page.locator("[data-tao-don-ht]").count() == 0
            page.locator("#btn-dong-chitiet-ht").click()

            # 2. Hội thoại khách A: không thêm nút trên thanh tiêu đề, bảo toàn tin nhắn đang soạn, tự điền từ Customer 360.
            page.locator(f'#convlist [data-conv="{cv_a}"]').click()
            page.locator(f'#convdetail[data-conv-id="{cv_a}"]').wait_for(timeout=10000)
            assert page.locator("#btn-tao-don-ht").count() == 0
            page.locator('#replyform [name="text"]').fill("Chị đợi em lên đơn ngay nhé")
            page.locator("#btn-chitiet-ht").click()
            page.locator("[data-tao-don-ht]").wait_for(timeout=10000)
            page.locator("[data-tao-don-ht]").click()
            expect(page.locator("#donTao")).to_be_visible()
            expect(page.locator("#donTao")).to_contain_text("Đã gắn theo ngữ cảnh")
            expect(page.locator("#donTao")).to_contain_text("Hội thoại Web chat")
            for nhom_tieu_de in (
                "1. Khách hàng",
                "2. Thông tin giao nhận",
                "3. Sản phẩm đặt mua",
                "4. Vận chuyển và ghi chú giao hàng",
                "5. Thanh toán, khuyến mãi và voucher",
            ):
                expect(page.locator("#donTao")).to_contain_text(nhom_tieu_de)
            don_tao_txt = page.locator("#donTao").inner_text()
            assert str(ct_a) not in don_tao_txt and str(cv_a) not in don_tao_txt
            expect(page.locator("#donTao")).to_contain_text("Chưa có sản phẩm nào")
            assert page.locator("#donTao .dh-sp-bang").count() == 0
            assert page.locator('#donTao [data-don-luu="cho_duyet"]').count() == 0
            assert page.locator("#donTao [data-don-ship-disc]").count() == 0
            expect(page.locator("#donTaoGui")).to_have_text("Xác nhận đơn hàng")
            expect(page.locator('#donTao [name="khach_ten"]')).to_have_value(f"Chị Lan {marker}")
            expect(page.locator('#donTao [name="khach_sdt"]')).to_have_value("0912345678")
            expect(page.locator('#donTao [name="khach_dia_chi"]')).to_have_value(
                "12 Lê Lợi, Phường Bến Thành, Quận 1, TP Hồ Chí Minh"
            )

            # Đóng khi chưa nhập dữ liệu đơn -> đóng ngay không hỏi thừa, tin nhắn đang soạn còn nguyên vẹn.
            page.locator("#donTao [data-don-tao-dong]").first.click()
            expect(page.locator("#donTao")).to_be_hidden()
            expect(page.locator('#replyform [name="text"]')).to_have_value("Chị đợi em lên đơn ngay nhé")

            # 3. Nhập dữ liệu ở khách A -> đóng sẽ hiện hộp xác nhận #congHoi, bỏ đơn không rò sang khách B.
            page.locator("[data-tao-don-ht]").click()
            expect(page.locator("#donTao")).to_be_visible()
            page.locator("#donTao [data-don-voucher]").fill("BLANICA10")
            if page.locator("#donTao [data-don-bat-phi-thu-cong]").count() > 0:
                page.locator("#donTao [data-don-bat-phi-thu-cong]").click()
            page.locator("#donTao [data-don-ship-fee]").fill("25000")
            page.locator("#donTao [data-don-tao-dong]").first.click()
            expect(page.locator("#congHoi")).to_be_visible()
            page.locator("#hoiNut").click()
            expect(page.locator("#donTao")).to_be_hidden()

            page.locator(f'#convlist [data-conv="{cv_b}"]').click()
            page.locator(f'#convdetail[data-conv-id="{cv_b}"]').wait_for(timeout=10000)
            page.locator("#btn-chitiet-ht").click()
            page.locator("[data-tao-don-ht]").wait_for(timeout=10000)
            page.locator("[data-tao-don-ht]").click()
            expect(page.locator("#donTao")).to_be_visible()
            expect(page.locator('#donTao [name="khach_ten"]')).to_have_value(f"Anh Minh {marker}")
            expect(page.locator('#donTao [name="khach_sdt"]')).to_have_value("0987654321")
            expect(page.locator("#donTao [data-don-voucher]")).to_have_value("")
            if page.locator("#donTao [data-don-ship-fee]").count() > 0:
                expect(page.locator("#donTao [data-don-ship-fee]")).to_have_value("")
            else:
                expect(page.locator("#donTao .dh-ship-fee-row")).to_contain_text("Chưa tính")
            page.locator("#donTao [data-don-tao-dong]").first.click()
            expect(page.locator("#donTao")).to_be_hidden()

            # 3b. Mở từ màn Đơn hàng -> autocomplete khách hàng không cần nút Tìm / dropdown C360, tự điền SĐT & địa chỉ.
            page.goto(f"{base}/#/donhang")
            page.locator("#dhNutTaoDon").wait_for(timeout=15000)
            page.locator("#dhNutTaoDon").click()
            expect(page.locator("#donTao")).to_be_visible()
            assert page.locator("#donTao [data-don-tim-ngucanh]").count() == 0
            assert page.locator("#donTao [data-don-nut-tim-ngucanh]").count() == 0
            assert page.locator("#donTao [data-don-chon-khach]").count() == 0
            assert page.locator("#donTao [data-don-chon-conv]").count() == 0
            page.locator("#donTaoTimKhach").fill(f"Anh Minh {marker}")
            page.locator(f'#donTao [data-don-chon-khach-item="{ct_b}"]').wait_for(timeout=10000)
            page.locator(f'#donTao [data-don-chon-khach-item="{ct_b}"]').click()
            expect(page.locator('#donTao [name="khach_ten"]')).to_have_value(f"Anh Minh {marker}")
            expect(page.locator('#donTao [name="khach_sdt"]')).to_have_value("0987654321")
            page.locator("#donTao [data-don-bo-khach]").click()
            page.locator("#donTaoTimKhach").fill("0912345678")
            page.locator(f'#donTao [data-don-chon-khach-item="{ct_a}"]').wait_for(timeout=10000)
            page.locator(f'#donTao [data-don-chon-khach-item="{ct_a}"]').click()
            expect(page.locator('#donTao [name="khach_ten"]')).to_have_value(f"Chị Lan {marker}")
            expect(page.locator('#donTao [name="khach_sdt"]')).to_have_value("0912345678")
            expect(page.locator('#donTao [name="khach_dia_chi"]')).to_have_value(
                "12 Lê Lợi, Phường Bến Thành, Quận 1, TP Hồ Chí Minh"
            )

            # 4. Mobile 390x844: z-index nằm trên cùng (không bị phần tử khác đè lên) & không tràn ngang.
            page.set_viewport_size({"width": 390, "height": 844})
            page.wait_for_timeout(200)
            top_el = page.evaluate(
                """() => {
                  const r = document.querySelector('#donTao .cong__form').getBoundingClientRect();
                  const el = document.elementFromPoint(r.left + r.width / 2, r.top + 80);
                  return Boolean(el && el.closest('#donTao'));
                }"""
            )
            assert top_el, "Modal Tạo đơn bị phần tử khác che trên mobile 390px"
            assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 2")
            page.locator("#donTao [data-don-tao-dong]").first.click()
            expect(page.locator("#donTao")).to_be_hidden()

            assert not errors, f"JS errors: {errors}"
            real_console_errs = [
                c for c in console_errors
                if not any(code in c for code in ("503", "Failed to load resource", "ERR_FAILED"))
            ]
            assert not real_console_errs, f"Lỗi console không mong đợi: {real_console_errs}"
            browser.close()
    finally:
        server.should_exit = True
        thread.join(timeout=5)
        asyncio.run(cleanup())
