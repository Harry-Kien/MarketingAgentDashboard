"""Kiểm thử rà soát BA-TB-01 — Phân biệt Chưa đọc và Cần xử lý trong popup chuông.

Chạy:
  DATABASE_URL=postgresql://agent:agent@127.0.0.1:5433/kiemthu \\
  TEST_DATABASE_URL=postgresql://agent:agent@127.0.0.1:5433/kiemthu \\
  PYTHONPATH=. .venv/bin/pytest -v tests/test_ba_tb_01_trang_thai_thong_bao.py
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
from uuid import UUID, uuid4

import asyncpg
import pytest

from tests.test_nghiem_thu_saas import (
    _kenh_webchat,
    _khach_nhan,
    _nhan_vien_moi,
    _quan_tri_vao,
)
from tests.test_thong_bao_noi_bo import (
    _chay,
    _cid_moi_nhat,
    _ghi_bao,
    _mot,
    _tb,
)


def test_ba_tb_01_giao_lai_hoi_thoai_va_doc_tat_ca_giu_nguyen_can_xu_ly(app_that, monkeypatch):
    """
    1) Giao hội thoại Lan -> Lan đọc -> chuyển Minh -> giao lại Lan: lượt cũ không hồi sinh.
    2) Đánh dấu tất cả đã đọc không làm mất dòng Cần xử lý.
    3) Nhân viên khác duyệt đơn / hoàn thành việc -> người chưa đọc tự hết Cần xử lý nhưng giữ chưa đọc.
    """
    _ghi_bao(monkeypatch)
    qt = _quan_tri_vao(app_that)
    tk = _kenh_webchat(qt)

    r_vt = qt.post("/api/vai-tro", json={
        "ten": "NV TB01", "quyen": ["hoi_thoai.doc", "hoi_thoai.nhan", "don.doc", "don.sua"],
    })
    assert r_vt.status_code == 201, r_vt.text
    vt = r_vt.json()["id"]
    lan_id, lan = _nhan_vien_moi(qt, "lan_tb01", vai_tro=None)
    minh_id, minh = _nhan_vien_moi(qt, "minh_tb01", vai_tro=None)
    for uid in (lan_id, minh_id):
        assert qt.put(f"/api/nguoi-dung/{uid}/vai-tro", json={"vai_tro": [vt]}).status_code == 200
        _mot(app_that, "INSERT INTO account_memberships(account_id, user_id) VALUES($1::uuid, $2::uuid) RETURNING account_id", tk, uid)

    _khach_nhan(app_that, tk, "Chị Hoa TB01", "cần hỗ trợ")
    cid = _cid_moi_nhat(app_that, tk)

    # Giao Lan lần 1
    v1 = _mot(app_that, "SELECT version FROM conversations WHERE id = $1::uuid", cid)["version"]
    r1 = qt.post(f"/api/inbox/conversations/{cid}/takeover",
                 json={"expected_version": v1, "reason": "Giao Lan", "assignee_id": lan_id})
    assert r1.status_code == 200
    d_lan1 = _tb(lan)
    # 1 ai_chuyen_giao (da_xu_ly vì đã takeover, vẫn chưa đọc) + 1 duoc_giao_hoi_thoai (can_xu_ly, chưa đọc)
    assert d_lan1["can_xu_ly"] == 1 and d_lan1["chua_doc"] == 2
    tb_lan_cu_id = [x["id"] for x in d_lan1["thong_bao"] if x["loai"] == "duoc_giao_hoi_thoai"][0]

    # Lan đọc thông báo duoc_giao_hoi_thoai nhưng chưa xử lý hội thoại -> vẫn Cần xử lý = 1
    assert lan.post(f"/api/toi/thong-bao/{tb_lan_cu_id}/da-doc").status_code == 200
    d_sau_doc = _tb(lan)
    assert d_sau_doc["chua_doc"] == 1 and d_sau_doc["can_xu_ly"] == 1

    # Chuyển sang Minh -> Lan hết Cần xử lý
    r2 = qt.post(f"/api/inbox/conversations/{cid}/takeover",
                 json={"expected_version": r1.json()["version"], "reason": "Chuyển Minh", "assignee_id": minh_id})
    assert r2.status_code == 200
    assert _tb(lan)["can_xu_ly"] == 0

    # Giao NGƯỢC LẠI cho Lan lần 2 -> CHỈ có 1 dòng Cần xử lý mới (lượt cũ không hồi sinh)
    r3 = qt.post(f"/api/inbox/conversations/{cid}/takeover",
                 json={"expected_version": r2.json()["version"], "reason": "Giao lại Lan", "assignee_id": lan_id})
    assert r3.status_code == 200
    d_lan2 = _tb(lan)
    giao_lan = [x for x in d_lan2["thong_bao"] if x["loai"] == "duoc_giao_hoi_thoai"]
    assert len(giao_lan) == 2
    assert d_lan2["can_xu_ly"] == 1, f"Không được hồi sinh lượt cũ: {giao_lan}"
    cu_item = [x for x in giao_lan if x["id"] == tb_lan_cu_id][0]
    moi_item = [x for x in giao_lan if x["id"] != tb_lan_cu_id][0]
    assert cu_item["nhom"] == "da_xu_ly" and moi_item["nhom"] == "can_xu_ly"

    # Tạo đơn chờ duyệt (từ ERP bỏ cuộc danh_dau_bo_cuoc) -> cả Lan (được giao HT) và Quản trị thấy hoặc chỉ Lan
    from agent.erp.vong_dong_bo import PostgresKhoDon

    oid = str(uuid4())
    _mot(
        app_that,
        "INSERT INTO orders (id, ma_don, channel, khach_ten, khach_sdt, khach_dia_chi, items, tong_tien, trang_thai, conversation_id) "
        "VALUES ($1::uuid, 'DH-TB01-ERP', 'webchat', 'Chị Hoa TB01', '0909222333', 'HCM', '[]', 350000, 'cho_dong_bo', $2::uuid) RETURNING id",
        oid, cid,
    )
    _chay(app_that, PostgresKhoDon().danh_dau_bo_cuoc, UUID(oid), "ERP timeout")
    assert _tb(lan)["can_xu_ly"] == 2
    assert _tb(lan)["chua_doc"] == 3

    # Bấm Đánh dấu tất cả đã đọc -> chua_doc = 0, can_xu_ly VẪN = 2!
    assert lan.post("/api/toi/thong-bao/da-doc-het").status_code == 200
    sau_doc_het = _tb(lan)
    assert sau_doc_het["chua_doc"] == 0
    assert sau_doc_het["can_xu_ly"] == 2

    # Quản trị (người khác) duyệt đơn thành công -> thông báo đơn chuyển da_xu_ly cho Lan
    # Chú ý không gọi ERP thật nên patch day_don_da_luu
    from types import SimpleNamespace
    from agent.erp import day_don

    async def _erp_ok(*a, **kw):
        return SimpleNamespace(ket_cuc="thanh_cong", erp_ma_don="SO-TEST-01", ly_do="")

    monkeypatch.setattr(day_don, "day_don_da_luu", _erp_ok)
    r_app = qt.post(f"/api/orders/{oid}/approve")
    assert r_app.status_code == 200, r_app.text
    assert r_app.json()["erp"] == "thanh_cong"

    sau_duyet = _tb(lan)
    assert sau_duyet["can_xu_ly"] == 1
    don_tb = [x for x in sau_duyet["thong_bao"] if x["loai"] == "can_duyet"][0]
    assert don_tb["nhom"] == "da_xu_ly"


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
