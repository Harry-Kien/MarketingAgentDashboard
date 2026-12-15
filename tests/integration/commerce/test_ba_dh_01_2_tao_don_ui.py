"""BA-DH-01.2 — Kiểm thử giao diện tạo đơn hàng thủ công từ màn hình Hội thoại.

Gồm hai lớp:
  1. Unit test JS (`node`) luôn chạy: điều kiện hiển thị theo quyền (`don.tao` +
     `hoi_thoai.doc` + `kho.doc`) và loại hội thoại (chặn nhóm & Phòng thử),
     không thêm nút ở module Đơn hàng, tìm kiếm/gộp SKU/tính tổng, khóa idempotency.
  2. Playwright E2E thật trên `kiemthu` (bật bằng `RUN_BROWSER_E2E=1` hoặc
     `RUN_ORDER_UI_BROWSER=1`): mở Drawer, bảo toàn tin nhắn đang soạn, chống rò
     dữ liệu khi đổi hội thoại, validation, toàn bộ mã lỗi nghiệp vụ, chống gửi
     kép, tạo đơn thật qua `POST /api/orders`, cập nhật panel Đơn hàng, Light/Dark
     và Desktop/Mobile. Tuyệt đối không đụng `marketing_agent`.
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

SRC_03 = (ROOT / "dashboard" / "src" / "hoi-thoai/03-hoi-thoai.js").read_text(encoding="utf-8")
SRC_03B = (ROOT / "dashboard" / "src" / "hoi-thoai/03b-thanh-hoi-thoai.js").read_text(encoding="utf-8")
SRC_05C = (ROOT / "dashboard" / "src" / "thuong-mai/05c-don-tao.js").read_text(encoding="utf-8")
SRC_19 = (ROOT / "dashboard" / "src" / "hoi-thoai/19-trach-nhiem.js").read_text(encoding="utf-8")
HTML = (ROOT / "dashboard" / "index.html").read_text(encoding="utf-8")


def _chay_node(script: str) -> dict:
    node = shutil.which("node")
    assert node, "Cần node để chạy kiểm thử logic JS"
    r = chay_node(node, script, capture_output=True, text=True, encoding="utf-8", timeout=15)
    assert r.returncode == 0, f"Node lỗi:\n{r.stderr}"
    return json.loads(r.stdout)


# ══ 1 · Unit test JS: phân quyền, loại hội thoại, tìm kiếm & idempotency ══════

def test_quyen_va_loai_hoi_thoai_hien_nut_tao_don():
    # Không bổ sung nút tạo đơn độc lập trong module Đơn hàng (#view-donhang).
    vung_don = HTML[HTML.index('data-view="donhang"'):HTML.index('data-view="kho"')]
    assert "Tạo đơn" not in vung_don and "btn-tao-don" not in vung_don

    phan_quyen = SRC_05C[:SRC_05C.index("/* ---------------- vòng đời Drawer")]
    phan_don_ht = SRC_19[SRC_19.index("function _veDongDonHT"):SRC_19.index("/* \"Giao cho…\"")]
    script = (
        """
        const state = { toiQuyen: new Set(), donHT: {}, toiId: "u1", moChiTietHT: "c1" };
        const fakeList = { innerHTML: "" };
        const $ = (s) => (s === "#convo-drawer-don-list" ? fakeList : null);
        function esc(s) { return String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c])); }
        function laNhom(c) { return Number(c && c.thread_type) === 1; }
        function clock() { return "vừa xong"; }
        const ORDER_LABEL = { da_chot: "Đã chốt", cho_dong_bo: "Chờ đồng bộ kho" };
        const ORDER_TONE = { da_chot: "chot", cho_dong_bo: "duyet" };
        function vnd(n) { return Number(n || 0).toLocaleString("vi-VN") + "đ"; }
        """
        + phan_quyen
        + phan_don_ht
        + """
        const htThuong = { id: "c1", channel: "webchat", thread_type: 0 };
        const htNhom = { id: "c2", channel: "zalo_personal", thread_type: 1 };
        const htPhongThu = { id: "c3", channel: "phong_thu", thread_type: 0 };
        const htSandbox = { id: "c4", channel: "webchat", la_phong_thu: true };

        state.toiQuyen = new Set(["hoi_thoai.doc", "don.tao", "kho.doc", "don.doc"]);
        state.donHT = { c1: { daTai: true, items: [] } };
        const duQuyen = {
          thuong: hienNutTaoDonHT(htThuong),
          nhom: hienNutTaoDonHT(htNhom),
          phongThu: hienNutTaoDonHT(htPhongThu),
          sandbox: hienNutTaoDonHT(htSandbox),
          htmlThuong: veMucDonHangHT(htThuong),
          htmlNhom: veMucDonHangHT(htNhom),
          htmlPhongThu: veMucDonHangHT(htPhongThu),
        };

        state.toiQuyen = new Set(["hoi_thoai.doc", "don.tao"]);
        const thieuKho = { nut: hienNutTaoDonHT(htThuong), html: veMucDonHangHT(htThuong) };

        state.toiQuyen = new Set(["hoi_thoai.doc", "don.doc", "kho.doc"]);
        const thieuTao = { nut: hienNutTaoDonHT(htThuong), html: veMucDonHangHT(htThuong) };

        // Không có don.doc nhưng có don.tao + kho.doc: taiDonHoiThoai vẫn vẽ ngay đơn vừa tạo.
        state.toiQuyen = new Set(["hoi_thoai.doc", "don.tao", "kho.doc"]);
        state.donHT = { c1: { vuaTao: { ma_don: "DH-VUA-TAO", trang_thai: "da_chot", tong_tien: 250000 } } };
        taiDonHoiThoai("c1", true);

        console.log(JSON.stringify({ duQuyen, thieuKho, thieuTao, khongDonDocHtml: fakeList.innerHTML }));
        """
    )
    out = _chay_node(script)
    assert out["duQuyen"]["thuong"] is True
    assert out["duQuyen"]["nhom"] is False
    assert out["duQuyen"]["phongThu"] is False
    assert out["duQuyen"]["sandbox"] is False
    assert "+ Tạo đơn" in out["duQuyen"]["htmlThuong"]
    assert out["duQuyen"]["htmlNhom"] == ""
    assert out["duQuyen"]["htmlPhongThu"] == ""

    assert out["thieuKho"]["nut"] is False
    assert "+ Tạo đơn" not in out["thieuKho"]["html"]
    assert "kho.doc" in out["thieuKho"]["html"]

    assert out["thieuTao"]["nut"] is False
    assert "+ Tạo đơn" not in out["thieuTao"]["html"]
    assert "DH-VUA-TAO" in out["khongDonDocHtml"]


def test_tim_kiem_gop_sku_tinh_tong_va_van_tay_idempotency():
    nen = (ROOT / "dashboard/src/nen/01-nen.js").read_text(encoding="utf-8")
    phan_dau = (nen[nen.index("function khongDau"):nen.index("async function api")]
                + SRC_05C[:SRC_05C.index("function donTaoKhung")])
    phan_sp = SRC_05C[SRC_05C.index("function _donTaoTongHop"):SRC_05C.index("function _donTaoVeForm")]
    phan_vt = SRC_05C[SRC_05C.index("function _sinhKhoaIdemDon"):SRC_05C.index("function _xuLyLoiTaoDon")]
    script = (
        """
        const state = { toiQuyen: new Set(["don.tao", "hoi_thoai.doc", "kho.doc"]) };
        const $ = () => null;
        function esc(s) { return String(s ?? ""); }
        function toast() {}
        function vnd(n) { return Number(n || 0) + "đ"; }
        const document = { activeElement: null };
        """
        + phan_dau
        + phan_sp
        + phan_vt
        + """
        donTao.danhMuc = [
          { ma: "SKU-01", ten: "Kem dưỡng ẩm Blanica", loai: "Dưỡng ẩm", gia: 250000, ton_kho: 8 },
          { ma: "SKU-02", ten: "Serum phục hồi", loai: "Tinh chất", gia: 350000, ton_kho: 4 },
        ];
        const timKhongDau = _donTaoLocSp("kem duong").map((x) => x.ma);
        const timSku = _donTaoLocSp("sku-02").map((x) => x.ma);
        _donTaoThemSp("SKU-01");
        _donTaoThemSp("SKU-01");
        _donTaoThemSp("SKU-02");
        _doiSoLuongSp("SKU-02", 1);
        _doiSoLuongSp("SKU-01", -1);
        const tong = _donTaoTongHop();
        const p1 = {
          conversation_id: "c1", items: [{ ma: "SKU-01", so_luong: 1, don_gia_xac_nhan: 250000 }],
          khach_ten: "A", khach_sdt: "0901234567", khach_dia_chi: "12 Le Loi, Q1",
          ghi_chu: "", xac_nhan_dat_them: false, de_xuat_ai_id: null,
        };
        const p2 = { ...p1 };
        const p3 = { ...p1, xac_nhan_dat_them: true };
        console.log(JSON.stringify({
          timKhongDau, timSku, items: donTao.items, tong,
          sameFp: _vanTayPayloadDon(p1) === _vanTayPayloadDon(p2),
          diffFp: _vanTayPayloadDon(p1) !== _vanTayPayloadDon(p3),
        }));
        """
    )
    out = _chay_node(script)
    assert out["timKhongDau"] == ["SKU-01"]
    assert out["timSku"] == ["SKU-02"]
    assert len(out["items"]) == 2  # SKU-01 đã gộp, không tạo 2 dòng
    assert out["items"][0]["so_luong"] == 1
    assert out["items"][1]["so_luong"] == 2
    assert out["tong"] == {"tongSl": 3, "tongTien": 950000}
    assert out["sameFp"] is True
    assert out["diffFp"] is True


# ══ 2 · Playwright E2E thật trên kiemthu ══════════════════════════════════════

@pytest.mark.skipif(
    not co_bat_trinh_duyet("RUN_ORDER_UI_BROWSER"),
    reason="Opt-in Playwright E2E (đặt RUN_BROWSER_E2E=1 hoặc RUN_ORDER_UI_BROWSER=1)",
)
def test_tao_don_thu_cong_playwright_kiemthu(monkeypatch, tmp_path):
    import uvicorn
    from playwright.sync_api import sync_playwright, expect
    from agent import db, runtime
    from agent.api.routes import TEN_COOKIE
    from agent.config import settings
    from agent.ai_agent import tools
    from agent.security.xac_thuc import bam_token
    from agent.erp import nha_may
    from agent.erp.hop_dong import KetQuaDon, LoiERP, NguonGhiERP, TuChoiERP
    from agent.main import app

    dsn = dsn_kiemthu_trinh_duyet()
    assert urlsplit(dsn).path == "/kiemthu", "Tuyệt đối không chạy fixture UI trên production"

    marker = "BA-DH012-" + uuid.uuid4().hex[:8]
    uid = uuid.uuid4()
    token = uuid.uuid4().hex + uuid.uuid4().hex
    acc_id = uuid.uuid4()
    ct_a, ct_b, ct_g = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    cp_a, cp_b, cp_g = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    cv_a, cv_b, cv_g = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    dx_id = uuid.uuid4()
    sku_a, sku_b = f"{marker}-SP1", f"{marker}-SP2"
    shots_dir = Path(os.getenv("BA_DH_01_2_SHOTS_DIR") or (tmp_path / "shots"))
    shots_dir.mkdir(parents=True, exist_ok=True)
    runtime_cu: list[dict] = []

    async def setup():
        c = await asyncpg.connect(dsn)
        await c.set_type_codec("jsonb", encoder=json.dumps, decoder=json.loads, schema="pg_catalog")
        async with c.transaction():
            for r_rt in await c.fetch("SELECT khoa, gia_tri, sua_boi FROM cau_hinh_agent WHERE khoa IN ('enabled', 'mode')"):
                runtime_cu.append(dict(r_rt))
            for k_rt, v_rt in [("enabled", True), ("mode", "auto")]:
                await c.execute(
                    "INSERT INTO cau_hinh_agent (khoa, gia_tri, sua_boi) VALUES ($1, $2::jsonb, $3) "
                    "ON CONFLICT (khoa) DO UPDATE SET gia_tri = EXCLUDED.gia_tri, sua_boi = EXCLUDED.sua_boi",
                    k_rt, v_rt, marker,
                )
            await c.execute(
                "INSERT INTO nguoi_dung (id, ten_dang_nhap, mat_khau_bam, ho_ten, vai_tro) "
                "VALUES ($1, $2, 'x', 'NV Tạo Đơn UI', 'quan_tri')",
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
                "INSERT INTO channel_accounts (id, channel, display_name, external_account_id, status, agent_bat) "
                "VALUES ($1, 'webchat', $2, $3, 'active', true)",
                acc_id, f"Webchat {marker}", f"ext-{marker}",
            )
            await c.execute(
                "INSERT INTO account_memberships (account_id, user_id, role) VALUES ($1, $2, 'owner')",
                acc_id, uid,
            )
            for cid_k, ten_k, sdt_k, prof_k in [
                (ct_a, f"Chị Lan {marker}", "0912345678", {"dia_chi": "12 Lê Lợi, Phường Bến Thành, TP Hồ Chí Minh"}),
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
                    "INSERT INTO contact_points (id, contact_id, channel_account_id, external_user_id) "
                    "VALUES ($1, $2, $3, $4)",
                    cp_id, cid_k, acc_id, ext_u,
                )
            # cv_b ở chế độ auto để kiểm chứng CAN_TIEP_QUAN -> takeover thật.
            for cv_id, cid_k, cp_id, ten_k, mode_v, status_v, tt_v, ref_u in [
                (cv_a, ct_a, cp_a, f"Chị Lan {marker}", "human", "escalated", 0, f"u-a-{marker}"),
                (cv_b, ct_b, cp_b, f"Anh Minh {marker}", "auto", "auto", 0, f"u-b-{marker}"),
                (cv_g, ct_g, cp_g, f"Nhóm Sỉ {marker}", "human", "escalated", 1, f"group:{marker}"),
            ]:
                await c.execute(
                    "INSERT INTO conversations "
                    "(id, channel, external_id, customer_ref, customer_name, account_id, contact_id, contact_point_id, "
                    " status, mode, state, thread_type, assigned_to, updated_at) "
                    "VALUES ($1, 'webchat', $2, $2, $3, $4, $5, $6, $7, $8, 'open', $9, $10, now() + interval '10 years')",
                    cv_id, ref_u, ten_k, acc_id, cid_k, cp_id, status_v, mode_v, tt_v, uid,
                )
                await c.execute(
                    "INSERT INTO messages (conversation_id, role, content) VALUES ($1, 'customer', $2)",
                    cv_id, f"Em lên đơn giúp chị nhé ({marker})",
                )
            # Đề xuất AI tao_don chờ duyệt trên cv_a cho 1x sku_b.
            await c.execute(
                "INSERT INTO ai_de_xuat (id, conversation_id, hanh_dong, che_do_ai, muc_uy_quyen, "
                "ly_do_can_duyet, tham_so, de_xuat, can_cu, khoa_trung, het_han_luc) "
                "VALUES ($1, $2, 'tao_don', 'goi_y', 'co_phe_duyet', 'Chế độ Gợi ý', $3, $4, $5, $6, now() + interval '1 hour')",
                dx_id, cv_a,
                {"items": [{"ma": sku_b, "so_luong": 1}]},
                {"tieu_de": "Đề xuất AI 350.000đ", "sau": {"items": [{"ma": sku_b, "so_luong": 1}], "tong_tien": 350000}},
                {}, f"dx-ui-{marker}",
            )
            for ma_sp, sl_sp in [(sku_a, 10), (sku_b, 5)]:
                await c.execute(
                    "INSERT INTO ton_kho (ma, so_luong) VALUES ($1, $2) "
                    "ON CONFLICT (ma) DO UPDATE SET so_luong = EXCLUDED.so_luong",
                    ma_sp, sl_sp,
                )
        await c.close()

    async def cleanup():
        c = await asyncpg.connect(dsn)
        await c.set_type_codec("jsonb", encoder=json.dumps, decoder=json.loads, schema="pg_catalog")
        try:
            await c.execute("DELETE FROM cau_hinh_agent WHERE khoa IN ('enabled', 'mode')")
            for r_rt in runtime_cu:
                await c.execute(
                    "INSERT INTO cau_hinh_agent (khoa, gia_tri, sua_boi) VALUES ($1, $2::jsonb, $3)",
                    r_rt["khoa"], r_rt["gia_tri"], r_rt["sua_boi"],
                )
            await c.execute("DELETE FROM cong_viec WHERE conversation_id = ANY($1::uuid[])", [cv_a, cv_b, cv_g])
            await c.execute("DELETE FROM ai_de_xuat WHERE conversation_id = ANY($1::uuid[])", [cv_a, cv_b, cv_g])
            await c.execute("DELETE FROM kho_bien_dong WHERE ma = ANY($1::text[])", [sku_a, sku_b])
            await c.execute("DELETE FROM orders WHERE conversation_id = ANY($1::uuid[])", [cv_a, cv_b, cv_g])
            await c.execute("DELETE FROM ton_kho WHERE ma = ANY($1::text[])", [sku_a, sku_b])
            await c.execute("DELETE FROM conversation_reads WHERE conversation_id = ANY($1::uuid[])", [cv_a, cv_b, cv_g])
            await c.execute("DELETE FROM messages WHERE conversation_id = ANY($1::uuid[])", [cv_a, cv_b, cv_g])
            await c.execute("DELETE FROM conversations WHERE id = ANY($1::uuid[])", [cv_a, cv_b, cv_g])
            await c.execute("DELETE FROM contact_points WHERE id = ANY($1::uuid[])", [cp_a, cp_b, cp_g])
            await c.execute("DELETE FROM contacts WHERE id = ANY($1::uuid[])", [ct_a, ct_b, ct_g])
            await c.execute("DELETE FROM account_memberships WHERE account_id = $1", acc_id)
            await c.execute("DELETE FROM channel_accounts WHERE id = $1", acc_id)
            await c.execute("DELETE FROM phien WHERE nguoi_dung_id = $1", uid)
            await c.execute("DELETE FROM nguoi_dung WHERE id = $1", uid)
        finally:
            await c.close()

    ds_sp_mau = [
        {"ma": sku_a, "ten": "Kem dưỡng ẩm Blanica UI", "loai": "Dưỡng ẩm", "dung_tich": "50ml", "gia": 250000, "ton_kho": 10},
        {"ma": sku_b, "ten": "Serum phục hồi Blanica UI", "loai": "Tinh chất", "dung_tich": "30ml", "gia": 350000, "ton_kho": 5},
    ]
    erp_mode = {"v": "off"}

    class _ErpCongGia(NguonGhiERP):
        ten = "erpnext"

        def trang_thai(self):
            return {"nguon": "tep", "mach_mo": False, "hong_lien_tiep": 0, "theo_thao_tac": {}, "so_o_cache": {}}

        async def danh_muc(self):
            return {"san_pham": [dict(x) for x in ds_sp_mau]}

        async def danh_sach_san_pham(self, chi_ban_duoc: bool = True):
            return []

        async def gia(self, ma: str):
            return None

        async def ton_kho(self, ma: str):
            return None

        async def suc_khoe(self) -> bool:
            return True

        async def tim_don(self, ma_don: str) -> str | None:
            return None

        async def bao_dam_khach(self, ten: str, sdt: str, dia_chi: str) -> str:
            return "CUST-UI-01"

        async def tao_don(self, ma_don: str, khach_id: str, items, ghi_chu: str = "") -> KetQuaDon:
            if erp_mode["v"] == "cho_lai":
                raise LoiERP("ERPNext tạm thời gián đoạn")
            if erp_mode["v"] == "tu_choi":
                raise TuChoiERP("Khách bị khóa công nợ bên ERP")
            return KetQuaDon(thanh_cong=True, erp_ma_don=f"SO-UI-{ma_don[-4:]}")

    cong_gia = _ErpCongGia()

    async def _catalog_song_gia():
        return {"thuong_hieu": "BLANICA", "san_pham": [dict(x) for x in ds_sp_mau]}

    @asynccontextmanager
    async def test_lifespan(_):
        async def codec(conn):
            await conn.set_type_codec("jsonb", encoder=json.dumps, decoder=json.loads, schema="pg_catalog")
        pool = await asyncpg.create_pool(dsn, min_size=1, max_size=4, init=codec)
        db._pool = pool
        runtime.STATE["enabled"] = True
        runtime.STATE["mode"] = "auto"
        try:
            yield
        finally:
            await pool.close()
            db._pool = None

    async def _db_scalar(sql_q: str, *args):
        c = await asyncpg.connect(dsn)
        try:
            return await c.fetchval(sql_q, *args)
        finally:
            await c.close()

    def _db_val(sql_q: str, *args):
        out: list = []
        err: list = []

        def _w():
            try:
                out.append(asyncio.run(_db_scalar(sql_q, *args)))
            except Exception as e:
                err.append(e)

        th = threading.Thread(target=_w)
        th.start()
        th.join(timeout=10)
        if err:
            raise err[0]
        return out[0]

    asyncio.run(setup())
    monkeypatch.setattr(settings, "database_url", dsn)
    monkeypatch.setattr(settings, "erp_loai", "tep")
    monkeypatch.setattr(settings, "erp_ghi_don", False)
    monkeypatch.setattr(tools, "_catalog_song", _catalog_song_gia)
    monkeypatch.setattr(nha_may, "cong", lambda: cong_gia)
    monkeypatch.setattr(nha_may, "tao_nguon", lambda: cong_gia)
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
            page.on("pageerror", lambda e: page_errors.append(str(e)))
            page.on("console", lambda m: console_errors.append(m.text) if m.type == "error" else None)

            page.goto(base + "/", wait_until="domcontentloaded")
            page.locator(f'#convlist [data-conv="{cv_g}"]').wait_for(timeout=15000)

            # 1. Hội thoại nhóm: không hiện nút + Tạo đơn.
            page.locator(f'#convlist [data-conv="{cv_g}"]').click()
            page.locator(f'#convdetail[data-conv-id="{cv_g}"]').wait_for(timeout=10000)
            assert page.locator("#btn-tao-don-ht").count() == 0
            page.locator("#btn-chitiet-ht").click()
            page.locator("#convo-drawer").wait_for(timeout=5000)
            assert page.locator('[data-tao-don-ht]').count() == 0
            page.locator("#btn-dong-chitiet-ht").click()

            # 2. Hội thoại khách A: không có nút trên thanh tiêu đề, giữ nguyên tin đang soạn & mở Drawer từ khu vực Đơn hàng.
            page.locator(f'#convlist [data-conv="{cv_a}"]').click()
            page.locator(f'#convdetail[data-conv-id="{cv_a}"]').wait_for(timeout=10000)
            assert page.locator("#btn-tao-don-ht").count() == 0
            page.locator('#replyform [name="text"]').fill("Chị đợi em lên đơn ngay nhé")
            page.locator("#btn-chitiet-ht").click()
            page.locator('[data-tao-don-ht]').wait_for(timeout=5000)
            page.locator('[data-tao-don-ht]').click()
            expect(page.locator("#donTao")).to_be_visible()

            # Tự điền tên + SĐT + địa chỉ (contacts.profile) từ Customer 360.
            expect(page.locator('#donTaoForm [name="khach_ten"]')).to_have_value(f"Chị Lan {marker}")
            expect(page.locator('#donTaoForm [name="khach_sdt"]')).to_have_value("0912345678")
            expect(page.locator('#donTaoForm [name="khach_dia_chi"]')).to_have_value(
                "12 Lê Lợi, Phường Bến Thành, TP Hồ Chí Minh"
            )

            # Đóng khi chưa sửa -> không hỏi thừa, tin đang soạn vẫn nguyên vẹn.
            page.locator('#donTaoForm [data-don-tao-dong]').first.click()
            expect(page.locator("#donTao")).to_be_hidden()
            expect(page.locator('#replyform [name="text"]')).to_have_value("Chị đợi em lên đơn ngay nhé")

            # 3. Nhập dữ liệu ở khách A -> kiểm tra cảnh báo khi đóng + không rò sang khách B.
            page.locator('[data-tao-don-ht]').click()
            expect(page.locator("#donTao")).to_be_visible()
            page.locator('#donTaoForm [name="khach_ten"]').fill("Người nhận tạm A")
            page.locator('#donTaoForm [data-don-tao-dong]').first.click()
            expect(page.locator("#congHoi")).to_be_visible()
            page.locator("#hoiNut").click()
            expect(page.locator("#donTao")).to_be_hidden()

            # 4. Khách B (mode='auto', AI bật): kiểm chứng tích hợp BACKEND THẬT:
            #    CAN_TIEP_QUAN -> takeover thật -> GIA_THAY_DOI -> KHONG_DU_TON_KHO
            #    -> retry timeout idempotent_replay (200) -> TRUNG_DON_GAN_DAY -> xac_nhan_dat_them (201).
            page.locator(f'#convlist [data-conv="{cv_b}"]').click()
            page.locator(f'#convdetail[data-conv-id="{cv_b}"]').wait_for(timeout=10000)
            assert page.locator("#btn-tao-don-ht").count() == 0
            page.locator("#btn-chitiet-ht").click()
            page.locator('[data-tao-don-ht]').wait_for(timeout=5000)
            page.locator('[data-tao-don-ht]').click()
            expect(page.locator('#donTaoForm [name="khach_ten"]')).to_have_value(f"Anh Minh {marker}")
            expect(page.locator('#donTaoForm [name="khach_sdt"]')).to_have_value("0987654321")
            page.locator('#donTaoForm [name="khach_dia_chi"]').fill("24 Nguyễn Huệ, Phường Bến Nghé, TP Hồ Chí Minh")

            tim = page.locator("#donTaoTimSp")
            tim.click()
            tim.fill("kem duong")
            page.locator(f'[data-don-sp-chon="{sku_a}"]').click()
            # Validation: chưa tích xác nhận khách.
            page.locator("#donTaoGui").click()
            expect(page.locator("#donTaoLoi")).to_contain_text("Khách hàng đã xác nhận đặt hàng")
            page.locator("#donTaoXacNhan").check()

            # 4a. CAN_TIEP_QUAN thật từ Backend (không tự đổi mode).
            page.locator("#donTaoGui").click()
            expect(page.locator("#donTaoCanhBao")).to_contain_text("Tiếp quản hội thoại", timeout=10000)
            assert _db_val("SELECT mode FROM conversations WHERE id=$1", cv_b) == "auto"

            # 4b. Nhân viên chủ động bấm Tiếp quản -> gọi POST /api/inbox/conversations/{cv_b}/takeover thật.
            page.locator('[data-don-tao-tiep-quan]').click()
            expect(page.locator("#donTaoCanhBao")).to_be_hidden(timeout=10000)
            assert _db_val("SELECT mode FROM conversations WHERE id=$1", cv_b) == "human"

            # 4c. GIA_THAY_DOI thật từ Backend -> tự cập nhật giá/tổng mới & bỏ tích xác nhận.
            ds_sp_mau[0]["gia"] = 280000
            page.locator("#donTaoGui").click()
            expect(page.locator("#donTaoCanhBao")).to_contain_text("Giá sản phẩm đã thay đổi", timeout=10000)
            expect(page.locator("#donTaoTongTien")).to_have_text("280.000đ")
            expect(page.locator("#donTaoXacNhan")).not_to_be_checked()
            page.locator("#donTaoXacNhan").check()

            # 4d. KHONG_DU_TON_KHO thật từ Backend -> giữ nguyên form.
            page.locator(f'[data-don-sp-sl="{sku_a}"]').fill("15")
            page.locator("#donTaoGui").click()
            expect(page.locator("#donTaoCanhBao")).to_contain_text("Không đủ tồn kho", timeout=10000)
            expect(page.locator('#donTaoForm [name="khach_dia_chi"]')).to_have_value(
                "24 Nguyễn Huệ, Phường Bến Nghé, TP Hồ Chí Minh"
            )
            page.locator(f'[data-don-sp-sl="{sku_a}"]').fill("1")

            # 4e. Retry timeout thật: POST lần 1 chạm Backend & commit 201 nhưng rớt mạng lúc trả về
            #     -> lần 2 gửi lại cùng Idempotency-Key -> Backend thật trả 200 idempotent_replay=true.
            idem_keys: list[str] = []
            dropped = {"done": False}

            def _drop_after_commit(route):
                if route.request.method != "POST":
                    route.continue_()
                    return
                idem_keys.append(route.request.headers.get("idempotency-key", ""))
                if not dropped["done"]:
                    dropped["done"] = True
                    resp = route.fetch()
                    assert resp.status == 201, resp.text()
                    route.abort("failed")
                    return
                resp = route.fetch()
                assert resp.status == 200, resp.text()
                assert resp.json().get("idempotent_replay") is True
                route.fulfill(response=resp)

            page.route("**/api/orders", _drop_after_commit)
            page.locator("#donTaoGui").click()
            expect(page.locator("#donTaoCanhBao")).to_contain_text("lỗi mạng", timeout=10000)
            page.locator("#donTaoGui").click()
            expect(page.locator("#donTao")).to_be_hidden(timeout=10000)
            page.unroute("**/api/orders")
            assert len(idem_keys) == 2 and idem_keys[0] and idem_keys[0] == idem_keys[1]
            assert _db_val("SELECT count(*) FROM orders WHERE conversation_id=$1", cv_b) == 1
            assert _db_val("SELECT so_luong FROM ton_kho WHERE ma=$1", sku_a) == 9

            # 4f. TRUNG_DON_GAN_DAY thật -> bật xac_nhan_dat_them -> Backend thật trả 201 tạo đơn thứ 2.
            ds_sp_mau[0]["gia"] = 250000
            page.locator('[data-tao-don-ht]').click()
            expect(page.locator("#donTao")).to_be_visible()
            page.locator('#donTaoForm [name="khach_dia_chi"]').fill("24 Nguyễn Huệ, Phường Bến Nghé, TP Hồ Chí Minh")
            tim = page.locator("#donTaoTimSp")
            tim.click()
            tim.fill(sku_a)
            page.locator(f'[data-don-sp-chon="{sku_a}"]').click()
            page.locator("#donTaoXacNhan").check()
            page.locator("#donTaoGui").click()
            expect(page.locator("#donTaoCanhBao")).to_contain_text("Phát hiện đơn hàng trùng gần đây", timeout=10000)
            page.locator('[data-don-tao-dat-them]').click()
            expect(page.locator("#donTaoCheDoPhu")).to_contain_text("Khách đặt thêm đơn mới")
            page.locator("#donTaoGui").click()
            expect(page.locator("#donTao")).to_be_hidden(timeout=10000)
            assert _db_val("SELECT count(*) FROM orders WHERE conversation_id=$1", cv_b) == 2
            assert _db_val("SELECT so_luong FROM ton_kho WHERE ma=$1", sku_a) == 8

            # 5. Khách A: kiểm chứng TRUNG_DE_XUAT_AI thật -> chọn de_xuat_ai_id -> 201,
            #    đề xuất AI vẫn cho_duyet & duyệt bị chặn 409; gộp SKU + Light/Dark screenshots.
            page.locator(f'#convlist [data-conv="{cv_a}"]').click()
            page.locator(f'#convdetail[data-conv-id="{cv_a}"]').wait_for(timeout=10000)
            page.locator("#btn-chitiet-ht").click()
            page.locator('[data-tao-don-ht]').wait_for(timeout=5000)
            page.locator('[data-tao-don-ht]').click()
            expect(page.locator('#donTaoForm [name="khach_sdt"]')).to_have_value("0912345678")

            # Gộp SKU + đơn giá chỉ đọc + Light/Dark screenshots.
            tim = page.locator("#donTaoTimSp")
            tim.click()
            tim.fill("kem duong")
            page.locator(f'[data-don-sp-chon="{sku_a}"]').click()
            tim.click()
            tim.fill(sku_a)
            page.locator(f'[data-don-sp-chon="{sku_a}"]').click()
            assert page.locator(".don-tao__sp").count() == 1
            expect(page.locator(f'[data-don-sp-sl="{sku_a}"]')).to_have_value("2")
            tim.click()
            tim.fill("serum")
            page.locator(f'[data-don-sp-chon="{sku_b}"]').click()
            assert page.locator(".don-tao__sp").count() == 2
            expect(page.locator("#donTaoTongSl")).to_have_text("3 sản phẩm")
            expect(page.locator("#donTaoTongTien")).to_have_text("850.000đ")
            assert page.locator(".don-tao__sp input").count() == 2
            page.locator('#donTaoForm [name="khach_ten"]').fill("Chị Lan Nhận Hộ")
            page.locator('#donTaoForm [name="ghi_chu"]').fill("Giao giờ hành chính")
            page.screenshot(path=str(shots_dir / "ba_dh_01_2_drawer_desktop_light.png"))
            page.evaluate('document.documentElement.setAttribute("data-theme", "dark")')
            page.screenshot(path=str(shots_dir / "ba_dh_01_2_drawer_desktop_dark.png"))
            page.evaluate('document.documentElement.setAttribute("data-theme", "light")')

            # Xóa sku_a để còn 1x sku_b trùng đúng đề xuất AI -> Backend thật trả 409 TRUNG_DE_XUAT_AI.
            page.locator(f'[data-don-sp-xoa="{sku_a}"]').click()
            page.locator("#donTaoXacNhan").check()
            page.locator("#donTaoGui").click()
            expect(page.locator("#donTaoCanhBao")).to_contain_text("đề xuất tạo đơn của AI", timeout=10000)
            page.locator('[data-don-tao-thay-dx]').click()
            expect(page.locator("#donTaoCheDoPhu")).to_contain_text("Thay thế đề xuất AI")
            page.locator("#donTaoGui").click()
            expect(page.locator("#donTao")).to_be_hidden(timeout=10000)
            expect(page.locator("#convo-drawer-don-list")).to_contain_text("Đã chốt", timeout=10000)
            expect(page.locator("#convo-drawer-don-list")).to_contain_text("350.000đ")
            assert _db_val("SELECT trang_thai FROM ai_de_xuat WHERE id=$1", dx_id) == "cho_duyet"
            r_duyet_dx = page.request.post(f"{base}/api/ai-de-xuat/{dx_id}/duyet")
            assert r_duyet_dx.status == 409, r_duyet_dx.text()

            # 6. Tích hợp ERPNext thật qua Backend (mock cổng ERP): cho_lai -> cho_dong_bo & tu_choi -> 422 hoàn kho.
            monkeypatch.setattr(settings, "erp_ghi_don", True)
            erp_mode["v"] = "cho_lai"
            page.locator('[data-tao-don-ht]').click()
            tim = page.locator("#donTaoTimSp")
            tim.click()
            tim.fill(sku_a)
            page.locator(f'[data-don-sp-chon="{sku_a}"]').click()
            page.locator("#donTaoXacNhan").check()
            page.locator("#donTaoGui").click()
            expect(page.locator("#donTao")).to_be_hidden(timeout=10000)
            expect(page.locator("#convo-drawer-don-list")).to_contain_text("Chờ đồng bộ kho", timeout=10000)
            expect(page.locator("#convo-drawer-don-list")).to_contain_text("đang chờ đồng bộ ERPNext")

            ton_truoc_tu_choi = _db_val("SELECT so_luong FROM ton_kho WHERE ma=$1", sku_a)
            erp_mode["v"] = "tu_choi"
            page.locator('[data-tao-don-ht]').click()
            tim = page.locator("#donTaoTimSp")
            tim.click()
            tim.fill(sku_a)
            page.locator(f'[data-don-sp-chon="{sku_a}"]').click()
            page.locator(f'[data-don-sp-tang="{sku_a}"]').click()
            page.locator("#donTaoXacNhan").check()
            page.locator("#donTaoGui").click()
            expect(page.locator("#donTaoCanhBao")).to_contain_text("đã chuyển Đã huỷ", timeout=10000)
            assert _db_val("SELECT so_luong FROM ton_kho WHERE ma=$1", sku_a) == ton_truoc_tu_choi
            page.locator('#donTaoForm [data-don-tao-dong]').first.click()
            expect(page.locator("#congHoi")).to_be_visible()
            page.locator("#hoiNut").click()
            expect(page.locator("#donTao")).to_be_hidden()
            monkeypatch.setattr(settings, "erp_ghi_don", False)
            erp_mode["v"] = "off"

            page.screenshot(path=str(shots_dir / "ba_dh_01_2_convo_orders_desktop_light.png"))

            # 7. Hiển thị đồng bộ ở Customer 360, Nhật ký kiểm toán, module Đơn hàng + Huỷ đơn hoàn kho.
            oid_lan = _db_val(
                "SELECT id::text FROM orders WHERE conversation_id=$1 AND khach_ten='Chị Lan Nhận Hộ' LIMIT 1", cv_a
            )
            ma_lan = _db_val("SELECT ma_don FROM orders WHERE id=$1::uuid", oid_lan)
            assert oid_lan and ma_lan

            # 7a. Customer 360 hiển thị đơn thủ công vừa tạo.
            page.locator("#btn-dong-chitiet-ht").click()
            page.locator("#open-contact").click()
            page.locator('#contactdetail [data-khtab="don_hang"]').click()
            expect(page.locator("#contactdetail")).to_contain_text(ma_lan, timeout=10000)

            # 7b. Nhật ký kiểm toán ghi đúng tác nhân nhân viên + nguon_thuc_thi='thu_cong'.
            r_nk = page.request.get(f"{base}/api/nhat-ky?hoi_thoai_id={cv_a}&kind=order.created")
            assert r_nk.status == 200, r_nk.text()
            ev_lan = next((e for e in r_nk.json()["items"] if (e.get("chi_tiet") or {}).get("ma_don") == ma_lan), None)
            assert ev_lan is not None
            assert ev_lan["tac_nhan"]["loai"] == "nhan_vien"
            assert ev_lan["chi_tiet"]["nguon_thuc_thi"] == "thu_cong"

            # 7c. Mở chi tiết đơn từ panel Hội thoại -> Huỷ đơn qua UI -> hoàn tồn kho & cập nhật lại panel Hội thoại.
            page.locator('.rail__item[data-view="hoithoai"]').click()
            page.locator(f'#convlist [data-conv="{cv_a}"]').wait_for(timeout=10000)
            page.locator("#btn-chitiet-ht").click()
            page.locator(f'#convo-drawer-don-list [data-open-order="{oid_lan}"]').click()
            expect(page.locator("#orderDetail")).to_be_visible(timeout=10000)
            expect(page.locator("#orderDetail")).to_contain_text("Chị Lan Nhận Hộ")
            page.locator(f'#orders tr[data-orow="{oid_lan}"]').wait_for(timeout=10000)
            page.wait_for_timeout(400)

            ton_b_truoc_huy = _db_val("SELECT so_luong FROM ton_kho WHERE ma=$1", sku_b)
            page.locator("#orderDetail details.hd-them > summary").click()
            page.locator(f'#orderDetail [data-ocancel="{oid_lan}"]').click()
            expect(page.locator("#orderDetail")).to_contain_text("Đã huỷ", timeout=10000)
            assert _db_val("SELECT so_luong FROM ton_kho WHERE ma=$1", sku_b) == ton_b_truoc_huy + 1

            # Quay lại Hội thoại -> đóng mở lại panel Chi tiết để xác nhận tự làm mới trạng thái Đã huỷ.
            page.locator('.rail__item[data-view="hoithoai"]').click()
            page.locator(f'#convlist [data-conv="{cv_a}"]').wait_for(timeout=10000)
            page.locator("#btn-dong-chitiet-ht").click()
            page.locator("#btn-chitiet-ht").click()
            expect(page.locator("#convo-drawer-don-list")).to_contain_text("Đã huỷ", timeout=10000)

            # 8. Mobile 390x844 (z-index & không tràn ngang).
            page.set_viewport_size({"width": 390, "height": 844})
            page.locator(f'#convlist [data-conv="{cv_a}"]').click()
            page.locator('[data-tao-don-ht]').wait_for(timeout=10000)
            page.locator('[data-tao-don-ht]').click()
            expect(page.locator("#donTao")).to_be_visible()
            page.wait_for_timeout(350)
            top_el = page.evaluate("""() => {
              const r = document.querySelector('#donTao .don-tao__ngan').getBoundingClientRect();
              const el = document.elementFromPoint(r.left + r.width / 2, r.top + 80);
              return !!(el && el.closest('#donTao'));
            }""")
            assert top_el, "Drawer tạo đơn bị phần tử khác đè lên trên mobile 390px"
            overflow = page.evaluate("document.documentElement.scrollWidth > window.innerWidth + 2")
            assert not overflow, "Tràn ngang trên mobile 390px"
            page.screenshot(path=str(shots_dir / "ba_dh_01_2_drawer_mobile_light.png"))
            page.locator('#donTaoForm [data-don-tao-dong]').first.click()

            assert not page_errors, f"Lỗi JS trên trang: {page_errors}"
            real_console_errs = [
                c for c in console_errors
                if not any(code in c for code in ("409", "422", "503", "500", "Failed to load resource", "ERR_FAILED"))
            ]
            assert not real_console_errs, f"Lỗi console không mong đợi: {real_console_errs}"
            browser.close()

        # Xác minh Customer 360 của khách A KHÔNG bị ghi đè khi sửa tên người nhận trên đơn.
        async def _check_c360():
            c = await asyncpg.connect(dsn)
            try:
                row = await c.fetchrow("SELECT display_name, phone FROM contacts WHERE id = $1", ct_a)
                return dict(row)
            finally:
                await c.close()

        ct_sau = asyncio.run(_check_c360())
        assert ct_sau["display_name"] == f"Chị Lan {marker}"
        assert ct_sau["phone"] == "0912345678"
    finally:
        server.should_exit = True
        thread.join(timeout=5)
        asyncio.run(cleanup())
