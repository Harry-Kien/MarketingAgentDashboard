"""Kiểm thử Playwright E2E toàn diện cho WP-CM-08 Giai đoạn 3/3 — Giao diện Đơn hàng B1-Lean & Tích hợp Liên module.

Môi trường chạy cô lập (không chạm CSDL production `marketing_agent` hay ERPNext `:8080`):
- PostgreSQL kiểm thử: `postgresql://agent:agent@127.0.0.1:5433/kiemthu` (`TEST_DATABASE_URL`).
- ERPNext sandbox: `http://127.0.0.1:8081` (`site=poc.kiemthu.local`, bảo vệ bởi `assert_poc_isolation`).

Câu lệnh thực thi:
    RUN_BROWSER_E2E=1 python -m pytest -q tests/integration/security/test_wp_cm_08_don_hang_e2e_browser.py

Giao diện Đơn/Kho B1-Lean chỉ có ở biến thể ERPNext của dashboard (`index-erpnext.html` +
`app-erpnext.js`); máy chủ chọn trang gốc theo từng yêu cầu bằng
`agent.commerce.kho.la_che_do_single_sor_erpnext()`. Test đặt `settings.erp_loai = "erpnext"`
qua `monkeypatch` TRƯỚC khi dựng uvicorn (cùng tiến trình, cùng đối tượng `settings`) nên máy chủ
thử phục vụ đúng biến thể ấy dù `tests/conftest.py` đặt mặc định `ERP_LOAI=tep`; hết test
`monkeypatch` trả chế độ về như cũ.
"""
from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
import json
import os
from pathlib import Path
import secrets
import socket
import sys
import threading
import time
from typing import Any
from urllib.parse import urlsplit
from uuid import uuid4

import asyncpg
import pytest

from tests.conftest import (
    bo_qua_neu_khong_co_erpnext_kiemthu,
    co_bat_trinh_duyet,
    dsn_kiemthu_trinh_duyet,
)

# Tệp nằm ở tests/integration/security/ (cạnh các `*_browser.py` khác) nên gốc
# repo cách ba tầng.
ROOT = Path(__file__).resolve().parents[3]
POC_DIR = ROOT / "docs" / "requirements-audit" / "erpnext-poc"
for _p in (ROOT, POC_DIR, POC_DIR / "tests_poc"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

pytestmark = pytest.mark.skipif(
    not co_bat_trinh_duyet("RUN_ORDER_BROWSER", "RUN_WP_CM_08_BROWSER"),
    reason="Opt-in Playwright E2E (đặt RUN_BROWSER_E2E=1 hoặc RUN_WP_CM_08_BROWSER=1)",
)

WH_MAIN = "WH_MAIN - POC"


def _lay_dsn_kiemthu() -> str:
    # Một chỗ đọc duy nhất (`tests/conftest.py`): không bao giờ rơi về
    # `DATABASE_URL` — trên máy cửa hàng đó là CSDL production.
    dsn = dsn_kiemthu_trinh_duyet()
    assert urlsplit(dsn).path == "/kiemthu" and "marketing_agent" not in dsn, (
        "Tuyệt đối không chạy Playwright E2E trên CSDL production marketing_agent"
    )
    return dsn


def _call_erp(client: Any, method: str, payload: dict[str, Any] | None = None) -> tuple[int, dict[str, Any]]:
    st, raw, _ = client.call_method(method, payload)
    if isinstance(raw, dict) and isinstance(raw.get("message"), dict):
        return st, raw["message"]
    return st, (raw if isinstance(raw, dict) else {"raw": raw})


def _tao_sku_sandbox(erp: Any, company: str, pl_retail: str, item_code: str, ten: str, gia_ban: int, sl_nhap: int) -> str:
    st_c, res_c, _ = erp.create_doc(
        "Item",
        {
            "item_code": item_code,
            "item_name": ten,
            "item_group": "All Item Groups",
            "stock_uom": "Nos",
            "is_stock_item": 1,
            "is_sales_item": 1,
            "disabled": 0,
        },
    )
    assert st_c in (200, 201), f"Create Item failed: {st_c} {res_c}"

    st_p, res_p = _call_erp(
        erp,
        "cskh_commerce.api.set_item_price_atomic",
        {
            "item_code": item_code,
            "price_list": pl_retail,
            "price_list_rate": gia_ban,
            "currency": "VND",
        },
    )
    assert st_p == 200 and res_p.get("ok") is True, f"Set Item Price failed: {st_p} {res_p}"

    st_r, msg_r = _call_erp(
        erp,
        "cskh_commerce.inventory_rpc.post_stock_entry_atomic",
        {
            "idempotency_key": f"seed-{item_code}-{uuid4().hex[:6]}",
            "stock_entry_type": "Material Receipt",
            "company": company,
            "items": [{"item_code": item_code, "qty": sl_nhap, "t_warehouse": WH_MAIN, "basic_rate": 80000}],
        },
    )
    assert st_r == 200 and msg_r.get("ok") is True, f"Receipt seed failed: {st_r} {msg_r}"
    return item_code


def _doc_ton_erp(erp: Any, item_code: str) -> dict[str, Any]:
    st, msg = _call_erp(
        erp,
        "cskh_commerce.inventory_rpc.get_sellable_stock",
        {"item_code": item_code, "warehouse": WH_MAIN},
    )
    assert st == 200, f"get_sellable_stock failed: {st} {msg}"
    return msg


async def _pg_ton_kho_snapshot(dsn: str) -> dict[str, Any]:
    conn = await asyncpg.connect(dsn)
    try:
        row = await conn.fetchrow(
            "SELECT count(*)::int AS cnt, coalesce(sum(so_luong), 0)::bigint AS sum_qty, "
            "md5(coalesce((SELECT string_agg(row_to_json(t)::text, '|' ORDER BY t.ma) FROM ton_kho t), '')) AS hash_all "
            "FROM ton_kho"
        )
        return {"cnt": row["cnt"], "sum_qty": row["sum_qty"], "hash_all": row["hash_all"]}
    finally:
        await conn.close()


async def _setup_pg_fixtures(dsn: str, tag: str, ephemeral_pw: str, sku_b: str = "") -> dict[str, Any]:
    from agent.security import xac_thuc

    conn = await asyncpg.connect(dsn)
    await conn.set_type_codec("jsonb", encoder=json.dumps, decoder=json.loads, schema="pg_catalog")
    try:
        protected = await conn.fetchval("SELECT to_jsonb(o)::text FROM orders o WHERE ma_don='AS2611262000164YS'")
        pw_hash = xac_thuc.bam_mat_khau(ephemeral_pw)
        acc_id = uuid4()
        ct_id = uuid4()
        cp_1, cp_2 = uuid4(), uuid4()
        conv_1, conv_2 = uuid4(), uuid4()
        user_admin = "e2e_sandbox_admin"

        roles = {
            "doc": (uuid4(), f"vt_dondoc_{tag}", ("don.doc",)),
            "sua": (uuid4(), f"vt_donsua_{tag}", ("don.doc", "don.sua", "kho.doc", "hoi_thoai.doc")),
            "tao": (uuid4(), f"vt_dontao_{tag}", ("don.doc", "don.tao", "kho.doc", "hoi_thoai.doc", "khach.doc")),
        }
        users = {
            "doc": (uuid4(), f"e2e_dondoc_{tag.lower()}"),
            "sua": (uuid4(), f"e2e_donsua_{tag.lower()}"),
            "tao": (uuid4(), f"e2e_dontao_{tag.lower()}"),
        }

        async with conn.transaction():
            u_admin_id = await conn.fetchval(
                """
                INSERT INTO nguoi_dung (id, ten_dang_nhap, ho_ten, mat_khau_bam, vai_tro, khoa, phai_doi_mat_khau, hai_buoc_bat)
                VALUES ($1, $2, 'Quản trị Đơn E2E', $3, 'quan_tri', false, false, false)
                ON CONFLICT (ten_dang_nhap) DO UPDATE
                    SET mat_khau_bam = EXCLUDED.mat_khau_bam,
                        vai_tro = 'quan_tri',
                        khoa = false,
                        phai_doi_mat_khau = false,
                        hai_buoc_bat = false
                RETURNING id
                """,
                uuid4(),
                user_admin,
                pw_hash,
            )
            await conn.execute(
                "INSERT INTO nguoi_dung_vai_tro (nguoi_dung_id, vai_tro_id) "
                "SELECT $1, id FROM vai_tro WHERE ten = 'Quản trị' "
                "ON CONFLICT DO NOTHING",
                u_admin_id,
            )
            await conn.execute(
                "INSERT INTO channel_accounts (id, channel, display_name, external_account_id, status, agent_bat) "
                "VALUES ($1, 'webchat', $2, $3, 'active', true)",
                acc_id,
                f"Webchat E2E {tag}",
                f"ext-e2e-{tag}",
            )
            await conn.execute(
                "INSERT INTO account_memberships (account_id, user_id, role) VALUES ($1, $2, 'owner') ON CONFLICT DO NOTHING",
                acc_id,
                u_admin_id,
            )
            for key, (vt_id, vt_ten, ds_q) in roles.items():
                await conn.execute(
                    "INSERT INTO vai_tro (id, ten, mo_ta, he_thong) VALUES ($1, $2, 'Role E2E Order', false)",
                    vt_id,
                    vt_ten,
                )
                for q in ds_q:
                    await conn.execute("INSERT INTO vai_tro_quyen (vai_tro_id, quyen) VALUES ($1, $2)", vt_id, q)
                u_id, u_name = users[key]
                await conn.execute(
                    "INSERT INTO nguoi_dung (id, ten_dang_nhap, ho_ten, mat_khau_bam, vai_tro, khoa, phai_doi_mat_khau, hai_buoc_bat) "
                    "VALUES ($1, $2, $3, $4, 'nhan_vien', false, false, false)",
                    u_id,
                    u_name,
                    f"E2E {key.upper()}",
                    pw_hash,
                )
                await conn.execute(
                    "INSERT INTO nguoi_dung_vai_tro (nguoi_dung_id, vai_tro_id) VALUES ($1, $2)",
                    u_id,
                    vt_id,
                )
                await conn.execute(
                    "INSERT INTO account_memberships (account_id, user_id, role) VALUES ($1, $2, 'agent')",
                    acc_id,
                    u_id,
                )

            await conn.execute(
                "INSERT INTO contacts (id, display_name, phone, email, profile) VALUES ($1, $2, $3, $4, $5)",
                ct_id,
                f"Chị Mai E2E {tag}",
                "0903456789",
                f"mai.{tag.lower()}@example.com",
                {"dia_chi": "18 Đồng Khởi, Phường Bến Nghé, Quận 1, TP Hồ Chí Minh"},
            )
            for cp_id, cv_id, suffix in [(cp_1, conv_1, "A"), (cp_2, conv_2, "B")]:
                await conn.execute(
                    "INSERT INTO contact_points (id, contact_id, channel_account_id, external_user_id) VALUES ($1, $2, $3, $4)",
                    cp_id,
                    ct_id,
                    acc_id,
                    f"usr-{tag}-{suffix}",
                )
                await conn.execute(
                    "INSERT INTO conversations (id, account_id, contact_id, contact_point_id, channel, nen_tang, external_id, customer_name, customer_ref, mode) "
                    "VALUES ($1, $2, $3, $4, 'webchat', 'webchat', $5, $6, $5, 'human')",
                    cv_id,
                    acc_id,
                    ct_id,
                    cp_id,
                    f"cv-{tag}-{suffix}",
                    f"Chị Mai E2E {tag}",
                )

            dx_id = uuid4()
            if sku_b:
                await conn.execute(
                    """
                    INSERT INTO ai_de_xuat (
                        id, conversation_id, hanh_dong, che_do_ai, muc_uy_quyen,
                        ly_do_can_duyet, trang_thai, tham_so, de_xuat, can_cu,
                        khoa_trung, het_han_luc
                    ) VALUES (
                        $1, $2, 'tao_don', 'goi_y', 'co_phe_duyet',
                        'Đề xuất tạo đơn cần nhân viên kiểm tra trước khi xác nhận', 'cho_duyet',
                        $3, $4, $5, $6, now() + interval '24 hours'
                    )
                    """,
                    dx_id,
                    conv_2,
                    {
                        "khach_ten": f"Chị Mai E2E {tag}",
                        "khach_sdt": "0903456789",
                        "khach_dia_chi": "88 Đồng Khởi, Phường Bến Nghé, Quận 1, TP Hồ Chí Minh",
                        "items": [{"item_code": sku_b, "ten": f"Tinh Chất Cấp Ẩm {tag}", "qty": 1, "don_gia": 180_000}],
                        "phi_van_chuyen": 35_000,
                        "tong_tien": 215_000,
                    },
                    {
                        "tieu_de": f"Tạo đơn 1 Tinh Chất {tag}",
                        "ly_do": "Khách yêu cầu lên đơn qua chat",
                        "sau": {
                            "nguoi_nhan": f"Chị Mai E2E {tag}",
                            "sdt": "0903456789",
                            "dia_chi": "88 Đồng Khởi, Phường Bến Nghé, Quận 1, TP Hồ Chí Minh",
                            "phi_van_chuyen": 35_000,
                            "items": [{"item_code": sku_b, "ten": f"Tinh Chất Cấp Ẩm {tag}", "qty": 1, "don_gia": 180_000}],
                        },
                    },
                    {"nguon": [f"Tồn kho khả dụng {sku_b} đủ bán"], "rui_ro": [], "thieu": []},
                    f"dx-e2e-{tag}",
                )

        return {
            "protected": protected,
            "acc_id": str(acc_id),
            "contact_id": str(ct_id),
            "contact_name": f"Chị Mai E2E {tag}",
            "conv_1": str(conv_1),
            "conv_2": str(conv_2),
            "dx_id": str(dx_id),
            "roles": [str(v[0]) for v in roles.values()],
            "u_admin_id": str(u_admin_id),
            "sub_user_ids": [str(v[0]) for v in users.values()],
            "user_admin": user_admin,
            "usernames": {k: v[1] for k, v in users.items()},
        }
    finally:
        await conn.close()


async def _cleanup_pg_users(dsn: str, fx: dict[str, Any]) -> None:
    conn = await asyncpg.connect(dsn)
    try:
        after = await conn.fetchval("SELECT to_jsonb(o)::text FROM orders o WHERE ma_don='AS2611262000164YS'")
        assert after == fx["protected"], "Bằng chứng TEST-17-01 bị thay đổi!"
    finally:
        sub_uids = fx["sub_user_ids"]
        all_uids = [fx["u_admin_id"], *sub_uids]
        await conn.execute("DELETE FROM ai_de_xuat WHERE id = $1::uuid", fx["dx_id"])
        await conn.execute("DELETE FROM phien WHERE nguoi_dung_id = ANY($1::uuid[])", all_uids)
        await conn.execute("DELETE FROM account_memberships WHERE account_id = $1::uuid", fx["acc_id"])
        await conn.execute("DELETE FROM nguoi_dung_vai_tro WHERE nguoi_dung_id = ANY($1::uuid[])", sub_uids)
        await conn.execute("DELETE FROM nguoi_dung WHERE id = ANY($1::uuid[])", sub_uids)
        # Giữ bản ghi tham chiếu FK cho sổ chỉ-thêm payment_transactions nhưng vô hiệu hóa mật khẩu và khóa tài khoản ngay sau test
        await conn.execute("UPDATE nguoi_dung SET khoa = true, mat_khau_bam = 'x' WHERE id = $1::uuid", fx["u_admin_id"])
        await conn.execute("DELETE FROM vai_tro_quyen WHERE vai_tro_id = ANY($1::uuid[])", fx["roles"])
        await conn.execute("DELETE FROM vai_tro WHERE id = ANY($1::uuid[])", fx["roles"])
        await conn.close()


def _dang_nhap(page: Any, expect_fn: Any, base_url: str, username: str, password: str) -> None:
    page.goto(base_url)
    page.locator('#loginform input[name="ten_dang_nhap"]').wait_for(timeout=15000)
    page.locator('#loginform input[name="ten_dang_nhap"]').fill(username)
    page.locator('#loginform input[name="mat_khau"]').fill(password)
    page.locator('#loginform button[type="submit"]').click()
    expect_fn(page.locator("#cong")).to_have_class("cong is-off", timeout=15000)


def test_wp_cm_08_don_hang_e2e_playwright(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    import uvicorn
    from playwright.sync_api import expect, sync_playwright
    from poc_client import COMPANY, PL_RETAIL, ErpPocClient
    from poc_safety import EXPECTED_SITE, EXPECTED_URL, assert_poc_isolation

    from agent import cau_hinh_dong, db
    from agent.config import settings
    from agent.erp import nha_may
    from agent.main import app
    from agent.shipping import nha_cung_cap, service as shipping_service
    from agent.shipping.mock import MockShippingProvider
    from scripts.evaluation.chay_uat_kiemthu import _doc_cap_khoa, _tim_tep_token

    # Bật RUN_BROWSER_E2E=1 trên máy không có sandbox ERPNext thì BỎ QUA kèm
    # cảnh báo đỏ cuối lượt, không đỏ vì thiếu môi trường. Container có mà chốt
    # cô lập không đạt thì `assert_poc_isolation` vẫn làm test đỏ.
    bo_qua_neu_khong_co_erpnext_kiemthu()
    assert_poc_isolation(
        url=EXPECTED_URL,
        site=EXPECTED_SITE,
        docker_project="erpnext-kiemthu",
        require_site_ready=True,
        expected_company=COMPANY,
    )
    api_key, api_secret = _doc_cap_khoa(_tim_tep_token(None))
    erp = ErpPocClient(api_key, api_secret)
    dsn = _lay_dsn_kiemthu()

    shots_dir = Path(os.getenv("WP_CM_08_SCREENSHOT_DIR") or (tmp_path / "wp_cm_08_p3_shots"))
    shots_dir.mkdir(parents=True, exist_ok=True)

    tag = uuid4().hex[:6].upper()
    ephemeral_pw = secrets.token_urlsafe(18)
    ton_pg_before = asyncio.run(_pg_ton_kho_snapshot(dsn))

    sku_a = _tao_sku_sandbox(erp, COMPANY, PL_RETAIL, f"CM08P3-{tag}-A", f"Kem Dưỡng Phục Hồi {tag}", 220_000, 20)
    sku_b = _tao_sku_sandbox(erp, COMPANY, PL_RETAIL, f"CM08P3-{tag}-B", f"Tinh Chất Cấp Ẩm {tag}", 180_000, 15)
    fx = asyncio.run(_setup_pg_fixtures(dsn, tag, ephemeral_pw, sku_b=sku_b))

    @asynccontextmanager
    async def test_lifespan(_: Any):
        async def codec(c: Any) -> None:
            await c.set_type_codec("jsonb", encoder=json.dumps, decoder=json.loads, schema="pg_catalog")

        pool = await asyncpg.create_pool(dsn, min_size=1, max_size=6, init=codec)
        db._pool = pool
        await cau_hinh_dong.nap()
        try:
            yield
        finally:
            await pool.close()
            db._pool = None

    if not getattr(settings, "credential_master_keys", ""):
        monkeypatch.setattr(settings, "credential_master_keys", "1:MDEyMzQ1Njc4OWFiY2RlZjAxMjM0NTY3ODlhYmNkZWY=")
    monkeypatch.setenv("SHIPPING_PROVIDER", "mock")
    monkeypatch.setattr(settings, "shipping_provider", "mock")
    mock_ship = MockShippingProvider(code="mock", name="Hãng vận chuyển mô phỏng (Mock)")
    # Sổ hãng nay định nghĩa ở `agent.shipping.nha_cung_cap` (cả `service` lẫn
    # `doi_soat` đều tra `get_provider` ở đó) — vá đúng nơi định nghĩa.
    monkeypatch.setitem(nha_cung_cap._PROVIDERS, "mock", mock_ship)
    _orig_hang_dang_dung = shipping_service.hang_van_chuyen_dang_su_dung
    monkeypatch.setattr(shipping_service, "hang_van_chuyen_dang_su_dung", lambda: _orig_hang_dang_dung() or "mock")
    monkeypatch.setattr(settings, "database_url", dsn)
    monkeypatch.setattr(settings, "cookie_bao_mat", False)
    monkeypatch.setattr(settings, "erp_loai", "erpnext")
    monkeypatch.setattr(settings, "erpnext_url", EXPECTED_URL)
    monkeypatch.setattr(settings, "erpnext_api_key", api_key)
    monkeypatch.setattr(settings, "erpnext_api_secret", api_secret)
    monkeypatch.setattr(settings, "erp_company", COMPANY)
    monkeypatch.setattr(settings, "erp_ma_kho", WH_MAIN)
    monkeypatch.setattr(settings, "erp_ma_kho_hong", "WH_DAMAGED - POC")
    monkeypatch.setattr(settings, "erp_pricelist", PL_RETAIL)
    monkeypatch.setattr(app.router, "lifespan_context", test_lifespan)
    # Cổng ERP (`nha_may._cong`) sống suốt đời tiến trình, ngoài tầm `monkeypatch`:
    # cổng `tep` do test trước dựng nằm sẵn thì máy chủ thử vẫn hỏi tệp dù
    # `erp_loai` đã là "erpnext"; bỏ nó để lần gọi đầu dựng cổng ERPNext.
    nha_may.dat_lai()

    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    base_url = f"http://127.0.0.1:{sock.getsockname()[1]}"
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
            browser = p.chromium.launch(headless=True)
            ctx = browser.new_context(viewport={"width": 1440, "height": 900})
            page = ctx.new_page()
            js_errors: list[str] = []
            page.on("pageerror", lambda e: js_errors.append(str(e)))

            # 1. Đăng nhập tài khoản quản trị tạm -> Kiểm chứng Sản phẩm (0 regression) & Kho (KPI Giá trị tồn ước tính)
            _dang_nhap(page, expect, base_url, fx["user_admin"], ephemeral_pw)

            page.locator('button[data-view="sanpham"]').click()
            expect(page.locator("#sp-danh-sach")).to_be_visible(timeout=15000)
            page.locator("#sp-danh-sach .nhan-loc__nut").click()
            expect(page.locator("#sp-danh-sach .sp-loc-pop")).to_be_visible()
            page.locator("#sp-danh-sach .nhan-loc__nut").click()

            page.locator('button[data-view="kho"]').click()
            expect(page.locator(".kho-table")).to_be_visible(timeout=15000)
            r_kho_api = page.request.get(f"{base_url}/api/kho-quan-tri/ton-kho?limit=5&offset=0")
            assert r_kho_api.status == 200
            gia_tri_api = int(r_kho_api.json()["kpis"]["gia_tri_ton_uoc_tinh_vnd"])
            cards_kho_txt = page.locator("#khoCards").inner_text()
            assert f"{gia_tri_api:,}".replace(",", ".") in cards_kho_txt

            # 2. Mở màn Đơn hàng: 4 KPI mới, placeholder rút gọn, bảng 9 cột (eye icon), bộ lọc Accordion 8 trục + Kênh
            page.locator('button[data-view="donhang"]').click()
            expect(page.locator("#orderKpi .readout__cell")).to_have_count(4, timeout=15000)
            kpi_labels = page.locator("#orderKpi .readout__label").all_inner_texts()
            assert kpi_labels == ["Tổng đơn", "Đã xác nhận", "Đã giao hàng", "Cần xử lý"], f"Sai KPI: {kpi_labels}"
            expect(page.locator("#orderSearch")).to_have_attribute("placeholder", "Tìm mã đơn, khách hàng...")
            header_don = page.locator('.view[data-view="donhang"] .panel__head').inner_text()
            assert "8 trục trạng thái" not in header_don
            expect(page.locator("#dhNutTaoDon")).to_be_visible()

            page.locator("#dhNutLoc").click()
            expect(page.locator("#dhPopLoc")).to_be_visible()
            for ten_nhom in (
                "Kênh tiếp nhận",
                "Phê duyệt",
                "Đơn thương mại",
                "Giữ hàng ERP",
                "Vận chuyển",
                "Thanh toán",
                "Đổi trả",
                "Hoàn tiền",
                "Đồng bộ ERP",
            ):
                expect(page.locator("#dhPopLoc")).to_contain_text(ten_nhom)
            page.locator('#dhPopLoc [data-sp-loc-acc="giu_hang"]').click()
            page.screenshot(path=str(shots_dir / "wp_cm_08_p3_02_bo_loc_accordion_8_truc_desktop.png"))
            page.locator("#dhNutLoc").click()

            # 3. Form 5 nhóm: autocomplete khách/SP -> tính phí hãng API -> hủy hiệu lực khi đổi SL -> xác nhận đơn trực tiếp
            assert _doc_ton_erp(erp, sku_a)["reserved_stock"] == 0

            page.locator("#dhNutTaoDon").click()
            expect(page.locator("#donTao")).to_be_visible()
            expect(page.locator("#donTao .sp-modal__tieu-de")).to_have_text("Tạo đơn hàng")
            for nhom in (
                "1. Khách hàng",
                "2. Thông tin giao nhận",
                "3. Sản phẩm đặt mua",
                "4. Vận chuyển và ghi chú giao hàng",
                "5. Thanh toán, khuyến mãi và voucher",
            ):
                expect(page.locator("#donTao")).to_contain_text(nhom)
            assert page.locator("#donTao [data-don-tim-ngucanh]").count() == 0
            assert page.locator("#donTao [data-don-chon-khach]").count() == 0
            assert page.locator("#donTao [data-don-ship-disc]").count() == 0
            assert page.locator('#donTao [data-don-luu="cho_duyet"]').count() == 0
            expect(page.locator("#donTaoGui")).to_have_text("Xác nhận đơn hàng")

            page.locator("#donTaoTimKhach").fill(fx["contact_name"])
            page.locator(f'#donTao [data-don-chon-khach-item="{fx["contact_id"]}"]').wait_for(timeout=10000)
            page.locator(f'#donTao [data-don-chon-khach-item="{fx["contact_id"]}"]').click()
            expect(page.locator('#donTao [name="khach_sdt"]')).to_have_value("0903456789")

            page.locator('#donTao [name="khach_ten"]').fill(f"Người Nhận Hộ {tag}")
            page.locator('#donTao [name="khach_sdt"]').fill("0919888777")
            page.locator('#donTao [name="khach_dia_chi"]').fill("25 Nguyễn Huệ, Phường Bến Nghé, Quận 1, TP Hồ Chí Minh")

            page.locator("#donTaoTimSp").fill(sku_a)
            page.locator(f'#donTao [data-don-chon-sp="{sku_a}"]').wait_for(timeout=10000)
            page.locator(f'#donTao [data-don-chon-sp="{sku_a}"]').click()
            page.locator("#donTaoTimSp").fill(sku_a)
            page.locator(f'#donTao [data-don-chon-sp="{sku_a}"]').wait_for(timeout=10000)
            page.locator(f'#donTao [data-don-chon-sp="{sku_a}"]').click()
            expect(page.locator(f'#donTao [data-don-sl-nhap="{sku_a}"]')).to_have_value("2")

            page.locator("#donTao [data-don-tinh-phi-ship]").click()
            expect(page.locator("#donTao .dh-ship-fee-row")).to_contain_text("đ", timeout=15000)
            assert "Chưa tính" not in page.locator("#donTao .dh-ship-fee-row").inner_text()

            page.locator("#donTao [data-don-tinh-baogia]").click()
            expect(page.locator("#donTao .dh-baogia-hop.is-valid")).to_be_visible(timeout=15000)
            expect(page.locator("#donTao .dh-baogia-hop")).to_contain_text("440.000")
            page.screenshot(path=str(shots_dir / "wp_cm_08_p3_03_tao_don_bao_gia_song_desktop.png"))
            assert _doc_ton_erp(erp, sku_a)["reserved_stock"] == 0

            # Đổi số lượng làm mất hiệu lực cả phí vận chuyển đã tính lẫn báo giá
            page.locator(f'#donTao [data-don-sl-tang="{sku_a}"]').click()
            expect(page.locator("#donTao .dh-ship-fee-row")).to_contain_text("Không còn hợp lệ")
            expect(page.locator("#donTao .dh-baogia-hop.is-stale")).to_be_visible()
            page.locator(f'#donTao [data-don-sl-giam="{sku_a}"]').click()
            page.locator("#donTao [data-don-tinh-phi-ship]").click()
            expect(page.locator("#donTao .dh-ship-fee-row")).not_to_contain_text("Không còn hợp lệ", timeout=15000)
            page.locator("#donTao [data-don-tinh-baogia]").click()
            expect(page.locator("#donTao .dh-baogia-hop.is-valid")).to_be_visible(timeout=15000)

            page.locator("#donTao [data-don-ghichu-xacnhan]").fill("Khách đồng ý chốt đơn 2 hộp kem dưỡng qua chat")
            page.locator("#donTaoGui").click()
            expect(page.locator("#donTao")).to_be_hidden(timeout=20000)
            expect(page.locator("#orderDetail")).to_be_visible(timeout=15000)
            expect(page.locator("#orderDetail")).to_contain_text("Đã xác nhận", timeout=15000)
            assert "8 trục trạng thái độc lập" not in page.locator("#orderDetail").inner_text()
            assert page.locator('#orderDetail [data-otab]').count() == 2
            assert page.locator('#orderDetail [data-otab="van_chuyen"]').count() == 0
            ma_don_1 = page.locator("#orderDetailTitle").inner_text().strip()
            assert _doc_ton_erp(erp, sku_a)["reserved_stock"] == 2

            page.locator("#orderDetail [data-odong]").first.click()
            expect(page.locator("#orderDetail")).to_be_hidden()
            page.locator("#orderSearch").fill(ma_don_1)
            expect(page.locator("#orders .dh-tr")).to_have_count(1, timeout=10000)
            assert page.locator("#orders .dh-table thead th").count() == 9
            assert page.locator("#orders .dh-tr > td .btn--halt").count() == 0
            assert page.locator("#orders .dh-tr button.dh-act-icon[data-dh-xem]").count() == 1
            first_ma_cell = page.locator("#orders .dh-tr td:first-child").inner_text()
            assert "SAL-" not in first_ma_cell and "rev " not in first_ma_cell
            page.screenshot(path=str(shots_dir / "wp_cm_08_p3_01_danh_sach_don_desktop_light.png"))

            # 4. Accordion ERPNext + liên thông Kho <-> Đơn hàng + bảo toàn luồng duyệt đơn chờ duyệt cũ
            page.locator("#orders .dh-tr button.dh-act-icon[data-dh-xem]").first.click()
            expect(page.locator("#orderDetail")).to_be_visible()
            page.locator("#orderDetail [data-dh-erp-acc] summary").click()
            expect(page.locator("#orderDetail [data-dh-erp-acc]")).to_contain_text("Đã giữ 100% (SRE)", timeout=15000)
            page.screenshot(path=str(shots_dir / "wp_cm_08_p3_04_chi_tiet_don_3_tab_desktop.png"))

            page.locator(f'#orderDetail [data-dh-mo-kho="{sku_a}"]').click()
            expect(page.locator("#khoModalChiTiet")).to_be_visible(timeout=15000)
            expect(page.locator("#khoModalChiTiet")).to_contain_text(sku_a)
            page.locator('#khoModalChiTiet [data-kho-ct-tab="don_giu"]').click()
            expect(page.locator("#khoModalChiTiet")).to_contain_text(ma_don_1, timeout=10000)
            page.locator(f'#khoModalChiTiet [data-kho-mo-don="{ma_don_1}"]').click()
            expect(page.locator("#orderDetail")).to_be_visible(timeout=15000)
            expect(page.locator("#orderDetailTitle")).to_have_text(ma_don_1)

            # Bảo toàn API tạo yêu cầu chờ duyệt & duyệt đơn cũ: 0 SRE trước duyệt -> 1 SRE khi quản lý duyệt
            r_bg_leg = page.request.post(
                f"{base_url}/api/don-hang-thuong-mai/bao-gia",
                data=json.dumps({"contact_id": fx["contact_id"], "items": [{"item_code": sku_b, "qty": 1}]}),
                headers={"Content-Type": "application/json"},
            )
            assert r_bg_leg.status == 200, r_bg_leg.text()
            qt_leg = r_bg_leg.json()["quote_token"]
            r_cf_leg = page.request.post(
                f"{base_url}/api/don-hang-thuong-mai/bao-gia/{qt_leg}/xac-nhan",
                data=json.dumps({"manual_confirmation_note": "Tạo đơn chờ duyệt cũ để kiểm tra duyệt & bảo toàn"}),
                headers={"Content-Type": "application/json"},
            )
            assert r_cf_leg.status == 200
            r_pend_leg = page.request.post(
                f"{base_url}/api/don-hang-thuong-mai/yeu-cau-cho-duyet",
                data=json.dumps(
                    {
                        "quote_token": qt_leg,
                        "khach_ten": fx["contact_name"],
                        "khach_sdt": "0903456789",
                        "khach_dia_chi": "18 Đồng Khởi, Phường Bến Nghé, Quận 1, TP Hồ Chí Minh",
                    }
                ),
                headers={"Content-Type": "application/json"},
            )
            assert r_pend_leg.status == 200
            oid_leg = r_pend_leg.json()["order_id"]
            assert _doc_ton_erp(erp, sku_b)["reserved_stock"] == 0
            page.evaluate(f"dhTaiChiTiet('{oid_leg}')")
            expect(page.locator("#orderDetail")).to_contain_text("Chờ duyệt", timeout=15000)
            page.locator("#orderDetail [data-dh-ct-duyet]").click()
            expect(page.locator("#congHoi")).not_to_have_class("cong cong--hop is-off")
            page.locator("#hoiNut").click()
            expect(page.locator("#orderDetail")).to_contain_text("Đã xác nhận", timeout=20000)
            assert _doc_ton_erp(erp, sku_b)["reserved_stock"] == 1
            page.locator("#orderDetail [data-dh-ct-huy]").click()
            expect(page.locator("#dhModalHuyDon")).to_be_visible()
            page.locator("#dhModalHuyDon [data-huy-xacnhan]").click()
            expect(page.locator("#dhModalHuyDon")).to_be_hidden(timeout=20000)
            assert _doc_ton_erp(erp, sku_b)["reserved_stock"] == 0
            # Đóng modal đơn cũ và mở lại ma_don_1 qua ô tìm kiếm
            page.locator("#orderDetail [data-odong]").first.click()
            page.locator("#orderSearch").fill(ma_don_1)
            expect(page.locator("#orders .dh-tr")).to_have_count(1, timeout=10000)
            page.locator("#orders .dh-tr button.dh-act-icon[data-dh-xem]").first.click()
            expect(page.locator("#orderDetailTitle")).to_have_text(ma_don_1, timeout=15000)

            # 5. Chỉnh sửa đơn tại chỗ (In-place trong #orderDetail)
            page.locator("#orderDetail [data-dh-ct-sua]").click()
            expect(page.locator("#orderDetail")).to_contain_text("Chỉnh sửa đơn hàng")
            page.locator('#orderDetail [name="khach_dia_chi"]').fill("99 Lê Duẩn, Phường Bến Nghé, Quận 1, TP Hồ Chí Minh")
            page.locator('#orderDetail [data-don-truong="amendReason"]').fill("Khách nhờ đổi địa chỉ nhận tại văn phòng")
            page.locator('#orderDetail [data-don-luu="sua_giao_hang"]').click()
            expect(page.locator('#orderDetail [data-otab="tong_quan"]')).to_be_visible(timeout=20000)
            expect(page.locator("#orderDetail")).to_contain_text("99 Lê Duẩn", timeout=15000)
            assert _doc_ton_erp(erp, sku_a)["reserved_stock"] == 2

            page.locator("#orderDetail [data-dh-ct-sua]").click()
            page.locator(f'#orderDetail [data-don-sl-tang="{sku_a}"]').click()
            if page.locator("#orderDetail [data-don-bat-phi-thu-cong]").count() > 0:
                page.locator("#orderDetail [data-don-bat-phi-thu-cong]").click()
            page.locator("#orderDetail [data-don-ship-fee]").fill("20000")
            page.locator("#orderDetail [data-don-tinh-baogia]").click()
            expect(page.locator("#orderDetail .dh-so-sanh-luoi")).to_be_visible(timeout=15000)
            expect(page.locator("#orderDetail .dh-so-sanh-luoi")).to_contain_text("Trước chỉnh sửa")
            expect(page.locator("#orderDetail .dh-so-sanh-luoi")).to_contain_text("Sau chỉnh sửa")
            page.locator('#orderDetail [data-don-truong="amendReason"]').fill("Khách đặt tăng lên 3 hộp và phí ship 20.000đ")
            page.locator("#orderDetail [data-don-ghichu-xacnhan]").fill("Khách xác nhận tăng số lượng lên 3 hộp tổng 680.000đ")
            page.screenshot(path=str(shots_dir / "wp_cm_08_p3_05_sua_don_tai_cho_so_sanh_desktop.png"))
            page.locator('#orderDetail [data-don-luu="sua_san_pham"]').click()
            expect(page.locator('#orderDetail [data-otab="tong_quan"]')).to_be_visible(timeout=25000)
            expect(page.locator("#orderDetail")).to_contain_text("680.000", timeout=20000)
            assert _doc_ton_erp(erp, sku_a)["reserved_stock"] == 3

            # 6. Ghi nhận thanh toán một phần & toàn bộ phần còn lại
            page.locator("#orderDetail [data-dh-ct-thu-tien]").click()
            expect(page.locator("#dhModalThanhToan")).to_be_visible()
            page.locator("#dhModalThanhToan [data-tt-sotien]").fill("200000")
            expect(page.locator("#dhModalThanhToan [data-tt-dukien]")).to_contain_text("Thanh toán một phần")
            page.locator("#dhModalThanhToan [data-tt-thamchieu]").fill(f"UNC-{tag}-01")
            page.screenshot(path=str(shots_dir / "wp_cm_08_p3_06_ghi_nhan_thanh_toan_desktop.png"))
            page.locator("#dhModalThanhToan [data-tt-xacnhan]").click()
            expect(page.locator("#dhModalThanhToan")).to_be_hidden(timeout=15000)
            expect(page.locator("#orderDetail")).to_contain_text("Thanh toán một phần")

            page.locator("#orderDetail [data-dh-ct-thu-tien]").click()
            expect(page.locator("#dhModalThanhToan")).to_be_visible()
            page.locator("#dhModalThanhToan [data-tt-dien-het]").click()
            expect(page.locator("#dhModalThanhToan [data-tt-sotien]")).to_have_value("480000")
            page.locator("#dhModalThanhToan [data-tt-xacnhan]").click()
            expect(page.locator("#dhModalThanhToan")).to_be_hidden(timeout=15000)
            expect(page.locator("#orderDetail")).to_contain_text("Đã thanh toán")

            # 7. Tạo vận đơn Mock trong accordion -> Hủy đơn đã có vận đơn trước bàn giao (D-1) -> nhả 100% SRE & ghi Cần hoàn tiền
            page.locator("#orderDetail [data-dh-ct-tao-vd]").click()
            expect(page.locator("#congHoi")).not_to_have_class("cong cong--hop is-off")
            page.locator("#hoiNut").click()
            expect(page.locator("#orderDetail [data-dh-ship-acc]")).to_be_visible(timeout=15000)
            page.locator("#orderDetail [data-dh-ship-acc] summary").click()
            expect(page.locator("#orderDetail [data-dh-ship-acc]")).to_contain_text("Thông tin vận đơn")
            expect(page.locator("#orderDetail [data-dh-ship-acc]")).to_contain_text("Thu hộ COD")

            page.locator("#orderDetail [data-dh-ct-huy]").click()
            expect(page.locator("#dhModalHuyDon")).to_be_visible()
            expect(page.locator("#dhModalHuyDon")).to_contain_text("Đơn đã có vận đơn")
            expect(page.locator("#dhModalHuyDon")).to_contain_text("Cần hoàn tiền")
            page.locator("#dhModalHuyDon [data-huy-lydo]").select_option("Lý do khác")
            page.locator("#dhModalHuyDon [data-huy-mota]").fill("Khách đổi kế hoạch công tác nên xin hủy trước khi gửi hãng")
            page.screenshot(path=str(shots_dir / "wp_cm_08_p3_07_huy_don_va_nghia_vu_hoan_tien_desktop.png"))
            page.locator("#dhModalHuyDon [data-huy-xacnhan]").click()
            expect(page.locator("#dhModalHuyDon")).to_be_hidden(timeout=20000)
            expect(page.locator("#orderDetail")).to_contain_text("Đã hủy")
            expect(page.locator("#orderDetail")).to_contain_text("Cần hoàn tiền")
            assert page.locator("#orderDetail [data-dh-ct-tao-vd]").count() == 0
            assert _doc_ton_erp(erp, sku_a)["reserved_stock"] == 0
            page.locator("#orderDetail [data-odong]").first.click()

            # 8. Hội thoại (conv_2): Tiếp nhận đề xuất AI vào form dùng chung -> Tính phí API -> Xác nhận trực tiếp -> Module Vận chuyển -> Xuất kho bàn giao -> Tab Lịch sử tinh gọn -> Sổ SLE Kho
            page.goto(f"{base_url}/#/hoithoai?conv={fx['conv_2']}")
            btn_ai_form = page.locator(f'[data-dx-tiep-nhan-don="{fx["dx_id"]}"]')
            btn_ai_form.wait_for(timeout=15000)
            expect(page.locator(f'[data-dx-duyet="{fx["dx_id"]}"]')).to_be_visible()
            expect(page.locator(f'[data-dx-tu-choi="{fx["dx_id"]}"]')).to_be_visible()
            btn_ai_form.click()

            expect(page.locator("#donTao")).to_be_visible()
            expect(page.locator("#donTao")).to_contain_text("Tiếp nhận đề xuất đơn hàng từ AI")
            expect(page.locator("#donTao")).to_contain_text("35.000đ")
            expect(page.locator("#donTao")).to_contain_text("Đã gắn theo ngữ cảnh")
            expect(page.locator(f'#donTao [data-don-sl-nhap="{sku_b}"]')).to_have_value("1", timeout=15000)

            page.locator("#donTao [data-don-tinh-phi-ship]").click()
            expect(page.locator("#donTao .dh-ship-fee-row")).to_contain_text("đ", timeout=15000)
            expect(page.locator("#donTao .dh-ship-fee-row")).not_to_contain_text("Không còn hợp lệ")
            page.locator("#donTao [data-don-tinh-baogia]").click()
            expect(page.locator("#donTao .dh-baogia-hop.is-valid")).to_be_visible(timeout=15000)
            page.locator("#donTao [data-don-ghichu-xacnhan]").fill("Khách chốt nhanh 1 chai tinh chất từ đề xuất AI")
            page.locator("#donTaoGui").click()
            expect(page.locator("#donTao")).to_be_hidden(timeout=20000)
            assert _doc_ton_erp(erp, sku_b)["reserved_stock"] == 1

            page.locator("#btn-chitiet-ht").click()
            page.locator("#convo-drawer-don-list [data-open-order]").first.wait_for(timeout=10000)
            oid_2 = page.locator("#convo-drawer-don-list [data-open-order]").first.get_attribute("data-open-order")
            page.locator("#convo-drawer-don-list [data-open-order]").first.click()
            expect(page.locator("#orderDetail")).to_be_visible(timeout=15000)
            expect(page.locator('#orderDetail [data-otab="tong_quan"]')).to_be_visible(timeout=15000)
            ma_don_2 = page.locator("#orderDetailTitle").inner_text().strip()

            # Tạo vận đơn cho Đơn 2 -> Mở modal Chi tiết vận đơn 3 tab -> Kiểm tra module Vận chuyển -> Quay lại Đơn 2
            page.locator("#orderDetail [data-dh-ct-tao-vd]").click()
            expect(page.locator("#congHoi")).not_to_have_class("cong cong--hop is-off")
            page.locator("#hoiNut").click()
            expect(page.locator("#orderDetail [data-dh-ship-acc]")).to_be_visible(timeout=15000)
            page.locator("#orderDetail [data-dh-ship-acc] summary").click()
            page.locator("#orderDetail [data-dh-ct-xem-vd]").click()
            expect(page.locator("#waybillDetail")).to_be_visible(timeout=15000)
            for vc_tab in ("tong_quan", "hanh_trinh", "cod"):
                page.locator(f'#waybillDetail [data-vc-tab="{vc_tab}"]').click()
                expect(page.locator(f'#waybillDetail [data-vc-tab="{vc_tab}"]')).to_have_attribute("aria-selected", "true")
            page.locator("#waybillDetail [data-vc-dong]").first.click()
            expect(page.locator("#waybillDetail")).to_be_hidden()

            page.locator("#orderDetail [data-odong]").first.click()
            page.locator('button[data-view="vanchuyen"]').click()
            expect(page.locator("#vcKpi .readout__cell")).to_have_count(4, timeout=15000)
            page.locator("#vcSearch").fill(ma_don_2)
            expect(page.locator(f'#vcList [data-vc-mo-don="{oid_2}"]').first).to_be_visible(timeout=10000)
            page.locator(f'#vcList [data-vc-mo-don="{oid_2}"]').first.click()
            expect(page.locator("#orderDetail")).to_be_visible(timeout=15000)
            expect(page.locator("#orderDetailTitle")).to_have_text(ma_don_2)

            page.locator("#orderDetail [data-dh-ct-ban-giao]").click()
            expect(page.locator("#dhModalBanGiao")).to_be_visible()
            page.locator("#dhModalBanGiao [data-bg-ma]").fill(f"BB-HANDOFF-{tag}")
            page.locator("#dhModalBanGiao [data-bg-xacnhan]").click()
            expect(page.locator("#dhModalBanGiao")).to_be_hidden(timeout=20000)
            expect(page.locator("#orderDetail")).to_contain_text("Đã xuất kho")
            assert page.locator("#orderDetail [data-dh-ct-sua]").count() == 0
            assert page.locator("#orderDetail [data-dh-ct-huy]").count() == 0

            page.evaluate("document.documentElement.dataset.theme = 'dark'")
            page.locator('#orderDetail [data-otab="lich_su"]').click()
            expect(page.locator("#orderDetail")).to_contain_text("Lịch sử hoạt động")
            expect(page.locator("#orderDetail")).to_contain_text("Lịch sử thanh toán")
            expect(page.locator("#orderDetail [data-dh-tech-acc]")).to_be_visible()
            assert not page.locator("#orderDetail [data-dh-tech-acc]").evaluate("e => e.open")
            page.evaluate(
                """(info) => {
                    dhLuuLenhTreo({
                      idempotency_key: 'idem-demo-' + info.tag,
                      order_id: info.oid,
                      ma_don: info.ma,
                      command_type: 'deliver_order'
                    });
                }""",
                {"tag": tag, "oid": oid_2, "ma": ma_don_2},
            )
            ss_raw = page.evaluate("sessionStorage.getItem('cskh_don_lenh_treo')")
            assert "0903456789" not in ss_raw and "0919888777" not in ss_raw and "Chị Mai" not in ss_raw
            page.screenshot(path=str(shots_dir / "wp_cm_08_p3_08_khoi_phuc_doi_soat_va_lich_su_dark.png"))
            page.locator("#orderDetail [data-odong]").first.click()
            expect(page.locator("#dhBannerDoiSoat")).to_be_visible()
            page.locator("#dhBannerDoiSoat [data-dh-kiem-lenh-treo]").click()
            expect(page.locator("#dhBannerDoiSoat")).to_be_hidden(timeout=10000)

            page.locator('button[data-view="kho"]').click()
            page.locator('[data-ktab="bien_dong"]').click()
            expect(page.locator("#khoTabBienDong")).to_be_visible()
            page.locator("#khoBdSearch").fill(sku_b)
            expect(page.locator("#khoSo")).to_contain_text("Xuất bàn giao đơn", timeout=15000)
            page.locator("#khoSo .kho-bd-table [data-kho-bd-xem]").first.click()
            expect(page.locator("#khoModalBienDong")).to_be_visible()
            expect(page.locator("#khoModalBienDong")).to_contain_text(ma_don_2)
            page.locator("#khoModalBienDong [data-kho-bd-dong]").first.click()

            # 9. Mobile 390x844 Dark cho cả Kho và Đơn hàng
            page.set_viewport_size({"width": 390, "height": 844})
            page.locator('[data-ktab="ton_kho"]').click()
            expect(page.locator("#khoTabTon .dh-cards")).to_be_visible(timeout=10000)
            assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1")
            page.screenshot(path=str(shots_dir / "wp_cm_08_p3_10_kho_mobile_390x844_dark.png"))

            page.locator("#railMo").click()
            page.locator('button[data-view="donhang"]').click()
            page.locator("#orderReset").click()
            expect(page.locator("#orders .dh-cards")).to_be_visible(timeout=10000)
            assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1")
            page.screenshot(path=str(shots_dir / "wp_cm_08_p3_09_don_hang_mobile_390x844_dark.png"))

            # Admin tạo 1 đơn chờ duyệt cũ để xác nhận tài khoản `don.tao` không được duyệt đơn này hay duyệt đề xuất AI
            r_bg_rbac = page.request.post(
                f"{base_url}/api/don-hang-thuong-mai/bao-gia",
                data=json.dumps({"contact_id": fx["contact_id"], "items": [{"item_code": sku_b, "qty": 1}]}),
                headers={"Content-Type": "application/json"},
            )
            assert r_bg_rbac.status == 200
            qt_rbac = r_bg_rbac.json()["quote_token"]
            page.request.post(
                f"{base_url}/api/don-hang-thuong-mai/bao-gia/{qt_rbac}/xac-nhan",
                data=json.dumps({"manual_confirmation_note": "Đơn chờ duyệt để kiểm tra RBAC don.tao"}),
                headers={"Content-Type": "application/json"},
            )
            r_pend_rbac = page.request.post(
                f"{base_url}/api/don-hang-thuong-mai/yeu-cau-cho-duyet",
                data=json.dumps(
                    {
                        "quote_token": qt_rbac,
                        "khach_ten": fx["contact_name"],
                        "khach_sdt": "0903456789",
                        "khach_dia_chi": "18 Đồng Khởi, Phường Bến Nghé, Quận 1, TP Hồ Chí Minh",
                    }
                ),
                headers={"Content-Type": "application/json"},
            )
            assert r_pend_rbac.status == 200
            oid_pend_rbac = r_pend_rbac.json()["order_id"]

            # 10. Kiểm chứng RBAC chặt cho 3 tài khoản:
            #     don.doc, chỉ don.sua (không được tạo đơn!), và don.tao (xác nhận đơn trực tiếp NHƯNG không được duyệt đơn cũ/đề xuất AI/sửa phí tay!)
            for role_key in ("doc", "sua", "tao"):
                c_sub = browser.new_context(viewport={"width": 1440, "height": 900})
                p_sub = c_sub.new_page()
                _dang_nhap(p_sub, expect, base_url, fx["usernames"][role_key], ephemeral_pw)
                p_sub.locator('button[data-view="donhang"]').click()
                expect(p_sub.locator("#orderKpi")).to_be_visible(timeout=15000)

                if role_key == "doc":
                    expect(p_sub.locator("#dhNutTaoDon")).to_be_hidden()
                    assert p_sub.locator("#orders [data-dh-sua]").count() == 0
                elif role_key == "sua":
                    expect(p_sub.locator("#dhNutTaoDon")).to_be_hidden()
                    r_403_bg = p_sub.request.post(
                        f"{base_url}/api/don-hang-thuong-mai/bao-gia",
                        data=json.dumps({"conversation_id": fx["conv_1"], "items": [{"item_code": sku_b, "qty": 1}]}),
                        headers={"Content-Type": "application/json"},
                    )
                    assert r_403_bg.status == 403
                    r_403_pend = p_sub.request.post(
                        f"{base_url}/api/don-hang-thuong-mai/yeu-cau-cho-duyet",
                        data=json.dumps(
                            {
                                "quote_token": "qt_khong_duoc_phep",
                                "khach_ten": "Test",
                                "khach_sdt": "0901234567",
                                "khach_dia_chi": "12 Lê Lợi, Phường Bến Thành, Quận 1, TP HCM",
                            }
                        ),
                        headers={"Content-Type": "application/json"},
                    )
                    assert r_403_pend.status == 403
                    r_403_dir = p_sub.request.post(
                        f"{base_url}/api/don-hang-thuong-mai/xac-nhan-truc-tiep",
                        data=json.dumps(
                            {
                                "quote_token": "qt_khong_duoc_phep",
                                "khach_ten": "Test",
                                "khach_sdt": "0901234567",
                                "khach_dia_chi": "12 Lê Lợi, Phường Bến Thành, Quận 1, TP HCM",
                            }
                        ),
                        headers={"Content-Type": "application/json"},
                    )
                    assert r_403_dir.status == 403
                elif role_key == "tao":
                    expect(p_sub.locator("#dhNutTaoDon")).to_be_visible()
                    p_sub.locator("#dhNutTaoDon").click()
                    expect(p_sub.locator("#donTao")).to_be_visible()
                    p_sub.locator("#donTaoTimKhach").fill(fx["contact_name"])
                    p_sub.locator(f'#donTao [data-don-chon-khach-item="{fx["contact_id"]}"]').wait_for(timeout=10000)
                    p_sub.locator(f'#donTao [data-don-chon-khach-item="{fx["contact_id"]}"]').click()
                    # Nhân viên agent chưa sở hữu contact bị che PII trên C360 -> SĐT không điền chuỗi che "***", tự nhập SĐT khách xác nhận
                    expect(p_sub.locator('#donTao [name="khach_sdt"]')).to_have_value("")
                    p_sub.locator('#donTao [name="khach_sdt"]').fill("0903456789")
                    p_sub.locator('#donTao [name="khach_dia_chi"]').fill(
                        "18 Đồng Khởi, Phường Bến Nghé, Quận 1, TP Hồ Chí Minh"
                    )
                    p_sub.locator("#donTaoTimSp").fill(sku_b)
                    p_sub.locator(f'#donTao [data-don-chon-sp="{sku_b}"]').wait_for(timeout=10000)
                    p_sub.locator(f'#donTao [data-don-chon-sp="{sku_b}"]').click()
                    # Tài khoản chỉ có don.tao KHÔNG có nút ngoại lệ nhập phí vận chuyển thủ công
                    assert p_sub.locator("#donTao [data-don-bat-phi-thu-cong]").count() == 0
                    p_sub.locator("#donTao [data-don-tinh-phi-ship]").click()
                    expect(p_sub.locator("#donTao .dh-ship-fee-row")).to_contain_text("đ", timeout=15000)
                    p_sub.locator("#donTao [data-don-tinh-baogia]").click()
                    expect(p_sub.locator("#donTao .dh-baogia-hop.is-valid")).to_be_visible(timeout=15000)
                    p_sub.locator("#donTao [data-don-ghichu-xacnhan]").fill("Nhân viên bán hàng xác nhận đơn trực tiếp")
                    p_sub.locator("#donTaoGui").click()
                    expect(p_sub.locator("#donTao")).to_be_hidden(timeout=20000)
                    expect(p_sub.locator("#orderDetail")).to_be_visible(timeout=15000)
                    expect(p_sub.locator("#orderDetail")).to_contain_text("Đã xác nhận", timeout=15000)
                    p_sub.locator("#orderDetail [data-odong]").first.click()

                    # Không được duyệt đơn chờ duyệt cũ (cả UI lẫn API)
                    p_sub.goto(f"{base_url}/#/donhang?order={oid_pend_rbac}")
                    expect(p_sub.locator("#orderDetail")).to_be_visible(timeout=15000)
                    assert p_sub.locator("#orderDetail [data-dh-ct-duyet]").count() == 0
                    r_403_duyet = p_sub.request.post(f"{base_url}/api/don-hang-thuong-mai/{oid_pend_rbac}/duyet")
                    assert r_403_duyet.status == 403

                    # Không được phê duyệt đề xuất AI (cả UI lẫn API)
                    p_sub.goto(f"{base_url}/#/hoithoai?conv={fx['conv_2']}")
                    p_sub.locator(f'[data-dx-tiep-nhan-don="{fx["dx_id"]}"]').wait_for(timeout=15000)
                    assert p_sub.locator(f'[data-dx-duyet="{fx["dx_id"]}"]').count() == 0
                    r_403_ai = p_sub.request.post(f"{base_url}/api/ai-de-xuat/{fx['dx_id']}/duyet")
                    assert r_403_ai.status == 403
                c_sub.close()

            assert not js_errors, f"Phát hiện lỗi JS trên trình duyệt: {js_errors}"
            browser.close()

        async def _verify_c360() -> dict[str, Any]:
            conn = await asyncpg.connect(dsn)
            try:
                r = await conn.fetchrow("SELECT display_name, phone FROM contacts WHERE id = $1::uuid", fx["contact_id"])
                return dict(r)
            finally:
                await conn.close()

        c360_after = asyncio.run(_verify_c360())
        assert c360_after["display_name"] == fx["contact_name"]
        assert c360_after["phone"] == "0903456789"

        ton_pg_after = asyncio.run(_pg_ton_kho_snapshot(dsn))
        assert ton_pg_after == ton_pg_before, f"Bảng ton_kho bị thay đổi: {ton_pg_before} != {ton_pg_after}"
    finally:
        server.should_exit = True
        thread.join(timeout=5)
        sock.close()
        # Trả chế độ về như cũ: `monkeypatch` lo `settings.erp_loai`, còn cổng
        # ERPNext vừa dựng phải bỏ tay — để lại là test sau (chế độ `tep`) hỏi
        # giá/tồn qua sandbox ERPNext.
        nha_may.dat_lai()
        asyncio.run(_cleanup_pg_users(dsn, fx))
