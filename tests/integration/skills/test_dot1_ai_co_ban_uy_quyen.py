"""Kiểm thử hồi quy Đợt 1 — Cấu hình cơ bản và tab Ủy quyền.

Bao gồm:
  1. Backend thật (`app_that` trên `kiemthu`):
     - `/api/ai-uy-quyen` trả kèm `ai_bat`, `che_do_chung`, `cong_cu`, `cong_cu_bat`.
     - Tắt/bật công cụ `tao_don_hang` phản ánh vào `cong_cu_bat` của `tao_don`.
     - Chuyển `POST /api/runtime` (enabled / mode) không ghi đè `ai_uy_quyen`.
     - Phân quyền RBAC (`cau_hinh.doc` chỉ xem, thiếu `agent.dieu_khien` bị 403).
     - Validation `han_gio` (1..168) và `nguong_vnd` (>= 0).
     - Luồng huỷ đơn `xin_huy_don` theo 3 mức (`khong_su_dung`, `co_phe_duyet`, `tu_dong`).
  2. Unit test JS (`node`) cho bảng logic Quyền hiệu lực `dxTinhQuyenHieuLuc`.
  3. Playwright E2E trên `kiemthu` (bật bằng `RUN_BROWSER_E2E=1`): desktop (light/dark),
     mobile 375px, đồng bộ `#aiBat` <-> `#killswitch`, reload giữ trạng thái, API lỗi
     không hiển thị sai, RBAC chỉ đọc, 3 tab Tri thức/Kỹ năng/Phòng thử bình thường.
"""
from __future__ import annotations

from tests.conftest import dsn_kiemthu_trinh_duyet
import asyncio
from contextlib import asynccontextmanager
import json
import os
from pathlib import Path
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
from urllib.parse import urlsplit
from uuid import uuid4

import asyncpg
import pytest

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("GCP_PROJECT_ID", "test")

from tests.conftest import co_bat_trinh_duyet  # noqa: E402
from tests.integration.commerce.test_don_hang_tien_erp import SP, _hoi_thoai, _ton, chot_duoc  # noqa: E402,F401
from tests.integration.commerce.test_hoan_thien_luong import _dong  # noqa: E402
from tests.integration.ai.test_nghiem_thu_saas import _nhan_vien_moi, _quan_tri_vao, _sql, _them_thanh_vien
from tests.node_tam import chay_node  # noqa: E402

JS_SRC28 = (ROOT / "dashboard" / "src" / "ai/28-uy-quyen-ai.js").read_text(encoding="utf-8")

DON_SAMPLE = {
    "khach_da_xac_nhan": True,
    "khach_ten": "Chị Mai",
    "khach_sdt": "0912345678",
    "khach_dia_chi": "12 Lê Lợi, Phường Bến Thành, TP Hồ Chí Minh",
    "items": [{"ten_san_pham": SP["ten"], "so_luong": 1}],
}


# ══ 1 · Logic Quyền hiệu lực (JS unit via Node) ═══════════════════════════

def test_logic_quyen_hieu_luc_khop_bang_chuan():
    node = shutil.which("node")
    assert node, "Cần node để kiểm tra JS"
    dau = JS_SRC28.index("function dxTinhQuyenHieuLuc(")
    cuoi = JS_SRC28.index("function dxDongHanhDong(")
    ham = JS_SRC28[dau:cuoi]
    script = (
        ham
        + """
        const tao = { ma: "tao_don", cong_cu: "tao_don_hang", cong_cu_bat: true };
        const taoTat = { ma: "tao_don", cong_cu: "tao_don_hang", cong_cu_bat: false };
        const huy = { ma: "huy_don", cong_cu: "xin_huy_don", cong_cu_bat: true };
        const kq = {
          goi_y_tu_dong: dxTinhQuyenHieuLuc(tao, "tu_dong", true, "assist").nhan,
          goi_y_duyet: dxTinhQuyenHieuLuc(tao, "co_phe_duyet", true, "assist").nhan,
          tu_dong_tu_dong: dxTinhQuyenHieuLuc(tao, "tu_dong", true, "auto").nhan,
          tu_dong_duyet: dxTinhQuyenHieuLuc(tao, "co_phe_duyet", true, "auto").nhan,
          khong_su_dung_auto: dxTinhQuyenHieuLuc(huy, "khong_su_dung", true, "auto").nhan,
          khong_su_dung_assist: dxTinhQuyenHieuLuc(huy, "khong_su_dung", true, "assist").nhan,
          ai_tat: dxTinhQuyenHieuLuc(tao, "tu_dong", false, "auto").nhan,
          cong_cu_tat: dxTinhQuyenHieuLuc(taoTat, "tu_dong", true, "auto").nhan,
        };
        console.log(JSON.stringify(kq));
        """
    )
    r = chay_node(node, script, capture_output=True, text=True, encoding="utf-8", timeout=15)
    assert r.returncode == 0, r.stderr
    out = json.loads(r.stdout)
    assert out["goi_y_tu_dong"] == "Chờ phê duyệt"
    assert out["goi_y_duyet"] == "Chờ phê duyệt"
    assert out["tu_dong_tu_dong"] == "Tự động có điều kiện"
    assert out["tu_dong_duyet"] == "Chờ phê duyệt"
    assert out["khong_su_dung_auto"] == "Không tự thực hiện"
    assert out["khong_su_dung_assist"] == "Không tự thực hiện"
    assert "Tạm ngừng" in out["ai_tat"]
    assert "Công cụ đang tắt" in out["cong_cu_tat"]


# ══ 2 · Backend API, RBAC, Validation & Luồng Hủy Đơn (CSDL thật) ═════════

@pytest.mark.usefixtures("chot_duoc")
def test_uy_quyen_api_runtime_cong_cu_va_luong_huy_don(app_that, monkeypatch):
    from agent import runtime
    from agent.ai_agent import tools, uy_quyen
    from agent.ky_nang import kho_ky_nang

    async def catalog():
        return {"san_pham": [SP]}

    monkeypatch.setattr(tools, "_catalog_song", catalog)
    uy_quyen.xoa_dem()
    kho_ky_nang.xoa_dem()

    qt = _quan_tri_vao(app_that)
    ten_vt = f"ViewerUQ-{uuid4().hex[:6]}"
    r_vt = qt.post("/api/vai-tro", json={"ten": ten_vt, "quyen": ["cau_hinh.doc", "agent.doc"]})
    assert r_vt.status_code in (200, 201), r_vt.text
    _, nv_chi_doc = _nhan_vien_moi(qt, f"viewer_uq_{uuid4().hex[:6]}", vai_tro=ten_vt)

    # 1. Người chỉ có cau_hinh.doc xem được GET /api/ai-uy-quyen nhưng 403 khi sửa
    r_xem = nv_chi_doc.get("/api/ai-uy-quyen")
    assert r_xem.status_code == 200
    assert nv_chi_doc.put(
        "/api/ai-uy-quyen", json={"hanh_dong": {"tao_don": {"muc": "co_phe_duyet"}}}
    ).status_code == 403
    assert nv_chi_doc.post("/api/runtime", json={"enabled": False}).status_code == 403

    # 2. Trạng thái công cụ tao_don_hang bật/tắt phản ánh vào cong_cu_bat
    body0 = qt.get("/api/ai-uy-quyen").json()
    assert "ai_bat" in body0 and "che_do_chung" in body0
    ds0 = {h["ma"]: h for h in body0["hanh_dong"]}
    assert ds0["tao_don"]["cong_cu"] == "tao_don_hang"
    assert ds0["tao_don"]["cong_cu_bat"] is True
    assert ds0["huy_don"]["cong_cu"] == "xin_huy_don"
    assert ds0["huy_don"]["cong_cu_bat"] is True

    assert qt.post("/api/ky-nang/bat-tat", json={"ten": "tao_don_hang", "bat": False}).status_code == 200
    ds1 = {h["ma"]: h for h in qt.get("/api/ai-uy-quyen").json()["hanh_dong"]}
    assert ds1["tao_don"]["cong_cu_bat"] is False
    assert ds1["huy_don"]["cong_cu_bat"] is True
    assert qt.post("/api/ky-nang/bat-tat", json={"ten": "tao_don_hang", "bat": True}).status_code == 200

    # 3. Validation hạn giờ (1..168) và ngưỡng (>= 0)
    assert qt.put("/api/ai-uy-quyen", json={"han_gio": 0}).status_code == 422
    assert qt.put("/api/ai-uy-quyen", json={"han_gio": 169}).status_code == 422
    assert qt.put("/api/ai-uy-quyen", json={"hanh_dong": {"tao_don": {"muc": "tu_dong", "nguong_vnd": -1}}}).status_code == 422

    # 4. Lưu cấu hình tạo đơn & huỷ đơn, rồi đổi runtime -> quyền đã lưu không bị ghi đè
    assert qt.put(
        "/api/ai-uy-quyen",
        json={
            "hanh_dong": {
                "tao_don": {"muc": "tu_dong", "nguong_vnd": 350000},
                "huy_don": {"muc": "tu_dong"},
            },
            "han_gio": 48,
        },
    ).status_code == 200

    monkeypatch.setitem(runtime.STATE, "enabled", runtime.STATE["enabled"])
    monkeypatch.setitem(runtime.STATE, "mode", runtime.STATE["mode"])
    assert qt.post("/api/runtime", json={"enabled": False, "mode": "assist"}).status_code == 200
    sau_rt = qt.get("/api/ai-uy-quyen").json()
    assert sau_rt["ai_bat"] is False and sau_rt["che_do_chung"] == "assist"
    ds_sau = {h["ma"]: h for h in sau_rt["hanh_dong"]}
    assert ds_sau["tao_don"]["muc"] == "tu_dong"
    assert ds_sau["tao_don"]["nguong_vnd"] == 350000
    assert ds_sau["huy_don"]["muc"] == "tu_dong"
    assert sau_rt["han_gio"] == 48

    # 5. Xác minh luồng xin_huy_don ở cả 3 mức thực thi
    assert qt.post("/api/runtime", json={"enabled": True, "mode": "auto"}).status_code == 200
    _ton(app_that, so=20)
    conv = _hoi_thoai(app_that)

    async def _tao_don_cho_test():
        return await tools._tao_don_hang(dict(DON_SAMPLE), [SP], conv)

    async def _goi_huy(ma):
        return await tools.run_tool("xin_huy_don", {"ma_don": ma, "ly_do": "Khách đổi ý"}, conv)

    # 5a. Chế độ auto + huy_don = tu_dong -> huỷ thật ngay trong thao_tac_don.huy_don và trả kho
    d1 = _sql(app_that, _tao_don_cho_test)
    assert d1["tao_duoc"] is True
    kq1 = _sql(app_that, _goi_huy, d1["ma_don"])
    assert kq1["da_huy"] is True and kq1["da_ghi_nhan"] is True
    assert _dong(app_that, "SELECT trang_thai FROM orders WHERE ma_don=$1", d1["ma_don"])["trang_thai"] == "da_huy"
    assert _dong(app_that, "SELECT so_luong FROM ton_kho WHERE ma=$1", SP["ma"])["so_luong"] == 20

    # 5b. Chế độ assist + huy_don = tu_dong -> tạo thẻ đề xuất chờ duyệt, chưa huỷ đơn
    assert qt.post("/api/runtime", json={"mode": "assist"}).status_code == 200
    d2 = _sql(app_that, _tao_don_cho_test)
    kq2 = _sql(app_that, _goi_huy, d2["ma_don"])
    assert kq2["da_de_xuat"] is True and kq2["da_huy"] is False
    assert _dong(app_that, "SELECT trang_thai FROM orders WHERE ma_don=$1", d2["ma_don"])["trang_thai"] == "da_chot"

    # 5c. huy_don = khong_su_dung -> chỉ ghi nhận yêu cầu + chuyển nhân viên
    assert qt.put("/api/ai-uy-quyen", json={"hanh_dong": {"huy_don": {"muc": "khong_su_dung"}}}).status_code == 200
    assert qt.post("/api/runtime", json={"mode": "auto"}).status_code == 200
    d3 = _sql(app_that, _tao_don_cho_test)
    kq3 = _sql(app_that, _goi_huy, d3["ma_don"])
    assert kq3["da_ghi_nhan"] is True and kq3["da_huy"] is False and kq3["can_chuyen_nhan_vien"] is True
    assert _dong(app_that, "SELECT trang_thai FROM orders WHERE ma_don=$1", d3["ma_don"])["trang_thai"] == "da_chot"


# ══ 3 · Playwright E2E Desktop (Light/Dark) + Mobile ═════════════════════

@pytest.mark.skipif(
    not co_bat_trinh_duyet(),
    reason="Opt-in Playwright E2E (đặt RUN_BROWSER_E2E=1)",
)
def test_dot1_playwright_desktop_mobile_light_dark(monkeypatch):
    dsn = dsn_kiemthu_trinh_duyet()
    if urlsplit(dsn).path != "/kiemthu":
        pytest.skip("Cần Postgres kiemthu để chạy kiểm thử trình duyệt Đợt 1")

    import uvicorn
    from playwright.sync_api import expect, sync_playwright
    from agent import db, runtime
    from agent.api.routes import TEN_COOKIE
    from agent.ai_agent import uy_quyen
    from agent.security.xac_thuc import bam_token
    from agent.ky_nang import kho_ky_nang
    from agent.main import app

    admin_id, viewer_id, viewer_role_id = uuid4(), uuid4(), uuid4()
    tok_admin = uuid4().hex + uuid4().hex
    tok_viewer = uuid4().hex + uuid4().hex
    marker = "DOT1-" + uuid4().hex[:8]

    rt_backup = dict(runtime.STATE)
    uy_quyen.xoa_dem()
    kho_ky_nang.xoa_dem()

    @asynccontextmanager
    async def lifespan(_):
        c = await asyncpg.connect(dsn)
        await c.set_type_codec("jsonb", encoder=json.dumps, decoder=json.loads, schema="pg_catalog")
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
                admin_id, f"d1_admin_{marker.lower()}", f"Admin {marker}",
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
                "INSERT INTO nguoi_dung(id,ten_dang_nhap,mat_khau_bam,ho_ten,vai_tro) VALUES($1,$2,'x',$3,'nhan_vien')",
                viewer_id, f"d1_view_{marker.lower()}", f"Viewer {marker}",
            )
            await c.execute("INSERT INTO vai_tro(id,ten,he_thong,dang_dung) VALUES($1,$2,false,true)", viewer_role_id, f"Role_{marker}")
            for q in ("hoi_thoai.doc", "cau_hinh.doc", "agent.doc", "ky_nang.doc", "phong_thu.dung"):
                await c.execute("INSERT INTO vai_tro_quyen(vai_tro_id,quyen) VALUES($1,$2)", viewer_role_id, q)
            await c.execute("INSERT INTO nguoi_dung_vai_tro(nguoi_dung_id,vai_tro_id) VALUES($1,$2)", viewer_id, viewer_role_id)
            await c.execute(
                "INSERT INTO phien(token,nguoi_dung_id,het_han) VALUES($1,$2,now()+interval '2 hours')",
                bam_token(tok_viewer), viewer_id,
            )

            await c.execute("DELETE FROM ai_uy_quyen")
            await c.execute("DELETE FROM cau_hinh_agent")
            runtime.STATE["enabled"] = True
            runtime.STATE["mode"] = "auto"
            yield
        finally:
            uy_quyen.xoa_dem()
            kho_ky_nang.xoa_dem()
            runtime.STATE.clear()
            runtime.STATE.update(rt_backup)
            db._pool = None
            await tx.rollback()
            await c.close()

    monkeypatch.setattr(app.router, "lifespan_context", lifespan)

    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    th = threading.Thread(target=server.run, daemon=True)
    th.start()
    for _ in range(80):
        if server.started:
            break
        time.sleep(0.05)
    assert server.started

    base = f"http://127.0.0.1:{port}"
    shot_dir = os.getenv("DOT1_SHOT_DIR")
    try:
        with sync_playwright() as p:
            br = p.chromium.launch(headless=True)
            console_errors: list[str] = []

            # ---- Desktop (1280x800, Light + Dark) Admin ----
            ctx = br.new_context(viewport={"width": 1280, "height": 800})
            ctx.add_cookies([{"name": TEN_COOKIE, "value": tok_admin, "url": base}])
            page = ctx.new_page()
            dang_gia_lap_loi = False

            def on_console(m):
                if m.type == "error" and not dang_gia_lap_loi:
                    console_errors.append(f"console:{m.text}")

            page.on("pageerror", lambda e: console_errors.append(f"pageerror:{e}"))
            page.on("console", on_console)

            page.goto(f"{base}/#/cauhinhai/ai-co-ban", wait_until="networkidle")
            tab_cb = page.locator("#ai-co-ban")
            expect(tab_cb).to_be_visible()
            assert tab_cb.locator("#aiBat").count() == 0
            assert tab_cb.locator("[data-mode]").count() == 0
            expect(tab_cb.locator("#cauhinh-ds")).to_be_visible()
            expect(tab_cb.locator("#cauhinh-ds input[data-ch='confidence_floor']")).to_be_visible()
            if shot_dir:
                page.screenshot(path=f"{shot_dir}/dot1_co_ban_desktop.png")

            # Tên tab đổi thành "Ủy quyền"
            tab_btn = page.locator('.tabbar__nut[data-tab="ai-chinh-sach"]')
            expect(tab_btn).to_have_text("Ủy quyền")
            tab_btn.click()

            tab_uq = page.locator("#ai-chinh-sach")
            expect(tab_uq).to_be_visible()
            expect(tab_uq.locator("#aiBat")).to_be_visible()
            expect(tab_uq.locator("#aiBatNhan")).to_have_text("AI xử lý hội thoại")
            expect(tab_uq.locator("#aiCheDoKhung")).to_contain_text("Chế độ tự hành")
            assert tab_uq.locator("#aiBatTag").count() == 0
            assert tab_uq.locator(".row__flag").count() == 0

            # Chỉ có đúng 2 hành động cấu hình được, gộp Thời hạn đề xuất nghiệp vụ vào cùng panel
            rows = tab_uq.locator("[data-dx-dong]")
            expect(rows).to_have_count(2)
            expect(tab_uq.locator('[data-dx-dong="tao_don"]')).to_be_visible()
            expect(tab_uq.locator('[data-dx-dong="huy_don"]')).to_be_visible()
            expect(tab_uq).to_contain_text("Thời hạn đề xuất nghiệp vụ")
            ui_text = tab_uq.inner_text()
            for an in (
                "Cấu hình phê duyệt", "Sửa đơn đã xác nhận", "Hoàn tiền",
                "Giảm giá ngoài chính sách", "Tạo vận đơn", "Tạo công việc",
                "Đang bật", "Đang tắt", "don.sua", "agent.dieu_khien",
            ):
                assert an not in ui_text

            # Quyền hiệu lực & mô tả nằm trong tooltip (?) — kiểm tra click, Escape và focus bàn phím
            tip_tao = tab_uq.locator('[data-dx-dong="tao_don"] [data-sla-tip]').first
            tip_tao.click()
            expect(tab_uq.locator('[data-dx-hieu-luc="tao_don"]')).to_be_visible()
            expect(tab_uq.locator('[data-dx-hieu-luc="tao_don"]')).to_contain_text("Tự động có điều kiện")
            if shot_dir:
                page.wait_for_timeout(200)
                page.screenshot(path=f"{shot_dir}/dot1_uy_quyen_tooltip_open.png", full_page=True)
            tip_huy = tab_uq.locator('[data-dx-dong="huy_don"] [data-sla-tip]').first
            tip_huy.click()
            expect(tab_uq.locator('[data-dx-hieu-luc="huy_don"]')).to_contain_text("Chờ phê duyệt")
            page.keyboard.press("Escape")
            expect(tab_uq.locator('[data-dx-hieu-luc="huy_don"]')).to_be_hidden()
            tip_huy.focus()
            expect(tab_uq.locator('[data-dx-hieu-luc="huy_don"]')).to_be_visible()
            page.keyboard.press("Escape")

            # Chuyển sang Gợi ý -> Quyền hiệu lực tao_don trong tooltip thành Chờ phê duyệt, select vẫn giữ "tu_dong"
            tab_uq.locator('.modeswitch__opt[data-mode="assist"]').click()
            expect(tab_uq.locator('.modeswitch__opt[data-mode="assist"]')).to_have_class(re.compile(r"\bis-on\b"))
            expect(tab_uq.locator('[data-dx-muc="tao_don"]')).to_have_value("tu_dong")
            tip_tao.click()
            expect(tab_uq.locator('[data-dx-hieu-luc="tao_don"]')).to_contain_text("Chờ phê duyệt")

            # Đồng bộ 2 chiều #aiBat <-> #killswitch (khi AI tắt vẫn đọc rõ chế độ đã lưu và xem tooltip)
            tab_uq.locator("#aiBat").click()
            expect(page.locator("#killswitch")).to_have_class(re.compile(r"\bis-off\b"))
            expect(page.locator("#killswitch-label")).to_have_text("Đã ngắt")
            tab_uq.locator('#aiCheDoKhung [data-sla-tip]').click()
            expect(tab_uq.locator("#aiCheDoTamTat")).to_be_visible()
            expect(tab_uq.locator('#aiCheDoKhung .modeswitch__opt[data-mode="assist"]')).to_have_class(re.compile(r"\bis-on\b"))
            expect(tab_uq.locator('#aiCheDoKhung .modeswitch__opt[data-mode="assist"]')).to_be_disabled()
            tip_tao.click()
            expect(tab_uq.locator('[data-dx-hieu-luc="tao_don"]')).to_contain_text("Tạm ngừng")

            page.locator("#killswitch").click()
            expect(tab_uq.locator("#aiBat")).to_be_checked()
            tip_tao.click()
            expect(tab_uq.locator('[data-dx-hieu-luc="tao_don"]')).to_contain_text("Chờ phê duyệt")
            page.keyboard.press("Escape")

            # Lưu mức huy_don = tu_dong, nguong = 400000, han_gio = 48 -> reload giữ nguyên
            tab_uq.locator('.modeswitch__opt[data-mode="auto"]').click()
            tab_uq.locator('[data-dx-muc="huy_don"]').select_option("tu_dong")
            tab_uq.locator('[data-dx-nguong="tao_don"]').fill("400000")
            tab_uq.locator("[data-dx-han]").fill("48")
            box_luu = tab_uq.locator("[data-dx-luu]").bounding_box()
            box_cuoi = tab_uq.locator(".dx-cuoi").bounding_box()
            assert box_luu and box_cuoi and box_luu["x"] > box_cuoi["x"] + box_cuoi["width"] * 0.5
            tab_uq.locator("[data-dx-luu]").click()
            expect(tab_uq.locator("[data-dx-kq]")).to_be_hidden()

            page.reload(wait_until="networkidle")
            tab_uq = page.locator("#ai-chinh-sach")
            expect(tab_uq).to_be_visible()
            expect(tab_uq.locator('.modeswitch__opt[data-mode="auto"]')).to_have_class(re.compile(r"\bis-on\b"))
            expect(tab_uq.locator('[data-dx-muc="huy_don"]')).to_have_value("tu_dong")
            expect(tab_uq.locator('[data-dx-nguong="tao_don"]')).to_have_value("400000")
            expect(tab_uq.locator("[data-dx-han]")).to_have_value("48")
            tab_uq.locator('[data-dx-dong="huy_don"] [data-sla-tip]').first.click()
            expect(tab_uq.locator('[data-dx-hieu-luc="huy_don"]')).to_contain_text("Tự động có điều kiện")
            page.keyboard.press("Escape")

            if shot_dir:
                page.mouse.move(10, 10)
                page.wait_for_timeout(200)
                page.screenshot(path=f"{shot_dir}/dot1_uy_quyen_desktop_light.png", full_page=True)
                page.locator("#themetoggle").click()
                page.mouse.move(10, 10)
                page.wait_for_timeout(200)
                page.screenshot(path=f"{shot_dir}/dot1_uy_quyen_desktop_dark.png", full_page=True)
                page.locator("#themetoggle").click()

            # ---- Mobile (375x812) trước khi test lỗi giả lập ----
            page.set_viewport_size({"width": 375, "height": 812})
            page.locator('.tabbar__nut[data-tab="ai-chinh-sach"]').click()
            expect(tab_uq.locator("#aiBat")).to_be_visible()
            overflow_w = page.evaluate("() => document.documentElement.scrollWidth - window.innerWidth")
            assert overflow_w <= 1, f"Tràn ngang mobile: {overflow_w}px"
            if shot_dir:
                page.screenshot(path=f"{shot_dir}/dot1_uy_quyen_mobile.png", full_page=True)

            # Kiểm tra 3 tab còn lại hoạt động bình thường
            page.set_viewport_size({"width": 1280, "height": 800})
            for tid in ("ai-tri-thuc", "ai-ky-nang", "ai-phong-thu"):
                page.locator(f'.tabbar__nut[data-tab="{tid}"]').click()
                expect(page.locator(f"#{tid}")).to_be_visible()

            # Tắt công cụ tao_don_hang thật -> quay lại tab Ủy quyền thấy cảnh báo Công cụ đang tắt trong tooltip
            r_tat = ctx.request.post(f"{base}/api/ky-nang/bat-tat", data={"ten": "tao_don_hang", "bat": False})
            assert r_tat.status == 200
            page.locator('.tabbar__nut[data-tab="ai-chinh-sach"]').click()
            tab_uq.locator('[data-dx-dong="tao_don"] [data-sla-tip]').first.click()
            expect(tab_uq.locator('[data-dx-hieu-luc="tao_don"]')).to_contain_text("Công cụ đang tắt")
            assert ctx.request.post(f"{base}/api/ky-nang/bat-tat", data={"ten": "tao_don_hang", "bat": True}).status == 200
            page.locator('.tabbar__nut[data-tab="ai-tri-thuc"]').click()
            page.locator('.tabbar__nut[data-tab="ai-chinh-sach"]').click()
            tab_uq.locator('[data-dx-dong="tao_don"] [data-sla-tip]').first.click()
            expect(tab_uq.locator('[data-dx-hieu-luc="tao_don"]')).to_contain_text("Tự động có điều kiện")

            # Giả lập API lỗi khi bấm tắt AI & Lưu ủy quyền -> UI hiển thị lỗi trực tiếp, không ẩn
            dang_gia_lap_loi = True

            def chan_runtime(route):
                route.fulfill(status=500, content_type="application/json", body='{"detail":"Lỗi máy chủ thử"}')

            page.route("**/api/runtime", chan_runtime)
            tab_uq.locator("#aiBat").click()
            expect(tab_uq.locator("#aiBat")).to_be_checked()
            expect(tab_uq.locator("#aiBatTrangThai")).to_be_visible()
            expect(tab_uq.locator("#aiBatTrangThai")).to_contain_text("Lưu thất bại")
            page.unroute("**/api/runtime")

            def chan_put_uq(route):
                if route.request.method == "PUT":
                    route.fulfill(status=500, content_type="application/json", body='{"detail":"Lỗi lưu thử"}')
                else:
                    route.continue_()

            page.route("**/api/ai-uy-quyen", chan_put_uq)
            tab_uq.locator("[data-dx-luu]").click()
            expect(tab_uq.locator("[data-dx-kq]")).to_be_visible()
            expect(tab_uq.locator("[data-dx-kq]")).to_contain_text("Lưu thất bại")
            page.unroute("**/api/ai-uy-quyen")
            dang_gia_lap_loi = False
            ctx.close()

            # ---- RBAC chỉ đọc (không có agent.dieu_khien) ----
            ctx_v = br.new_context(viewport={"width": 1280, "height": 800})
            ctx_v.add_cookies([{"name": TEN_COOKIE, "value": tok_viewer, "url": base}])
            pv = ctx_v.new_page()
            pv.on("pageerror", lambda e: console_errors.append(f"viewer_pageerror:{e}"))
            pv.goto(f"{base}/#/cauhinhai/ai-chinh-sach", wait_until="networkidle")
            tuq = pv.locator("#ai-chinh-sach")
            expect(tuq.locator("#aiBat")).to_be_disabled()
            expect(pv.locator("#killswitch")).to_be_disabled()
            expect(tuq.locator('[data-dx-muc="tao_don"]')).to_be_disabled()
            expect(tuq.locator("[data-dx-han]")).to_be_disabled()
            assert tuq.locator("[data-dx-luu]").count() == 0
            expect(tuq).to_contain_text("chỉ có quyền xem")
            ctx_v.close()

            br.close()
            assert console_errors == [], console_errors
    finally:
        server.should_exit = True
        th.join(timeout=5)
