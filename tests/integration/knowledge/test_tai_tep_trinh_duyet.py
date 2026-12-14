"""
Cả đường đi của một tệp trên Chromium thật: tải lên -> soát -> Lưu Draft ->
Publish -> tra được. CSDL tạm riêng, embedding giả, không gọi ra mạng.

RUN_BROWSER_E2E=1 pytest tests/integration/knowledge/test_tai_tep_trinh_duyet.py -q
"""
from __future__ import annotations

import asyncio
import io
import json
import re
import socket
import threading
import time
import uuid
from contextlib import asynccontextmanager

import asyncpg
import openpyxl
import pytest

from agent.tri_thuc import rag
from tests.conftest import co_bat_trinh_duyet
from tests.integration.knowledge.test_knowledge_lifecycle import _fake_vectors, _prepare

pytestmark = pytest.mark.skipif(
    not co_bat_trinh_duyet("RUN_KNOWLEDGE_BROWSER"),
    reason="Opt-in Playwright E2E (đặt RUN_BROWSER_E2E=1 hoặc RUN_KNOWLEDGE_BROWSER=1)",
)


def _xlsx() -> bytes:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(["SKU", "Tên", "Giá bán", "Cách dùng"])
    ws.append(["SR01", "Serum <b>cấp ẩm</b>", 350000, "Thoa buổi tối trước kem dưỡng"])
    ra = io.BytesIO()
    wb.save(ra)
    return ra.getvalue()


def test_tai_tep_soat_luu_nhap_roi_xuat_ban(csdl_kiem_thu, monkeypatch, tmp_path):
    import uvicorn
    from playwright.sync_api import expect, sync_playwright

    from agent import db
    from agent.api.routes import TEN_COOKIE
    from agent.main import app
    from agent.security.xac_thuc import bam_token

    uid, token = uuid.uuid4(), uuid.uuid4().hex * 2

    async def dung():
        pool, *_ = await _prepare(csdl_kiem_thu)
        async with pool.acquire() as c:
            await c.execute("INSERT INTO nguoi_dung (id,ten_dang_nhap,mat_khau_bam,ho_ten,vai_tro) "
                            "VALUES ($1,'kt-tep','x','Kiểm thử','quan_tri')", uid)
            await c.execute("INSERT INTO nguoi_dung_vai_tro (nguoi_dung_id,vai_tro_id) "
                            "SELECT $1,id FROM vai_tro WHERE ten='Quản trị'", uid)
            await c.execute("INSERT INTO phien (token,nguoi_dung_id,het_han) "
                            "VALUES ($1,$2,now()+interval '1 hour')", bam_token(token), uid)
        await pool.close()

    @asynccontextmanager
    async def vong_doi(_):
        async def codec(c):
            await c.set_type_codec("jsonb", encoder=json.dumps, decoder=json.loads, schema="pg_catalog")
        db._pool = await asyncpg.create_pool(csdl_kiem_thu, min_size=1, max_size=4, init=codec)
        try:
            yield
        finally:
            await db._pool.close()
            db._pool = None

    asyncio.run(dung())
    monkeypatch.setattr(rag, "embed", _fake_vectors)
    monkeypatch.setattr(app.router, "lifespan_context", vong_doi)
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    goc = f"http://127.0.0.1:{sock.getsockname()[1]}"
    may = uvicorn.Server(uvicorn.Config(app, log_level="error"))
    luong = threading.Thread(target=lambda: may.run(sockets=[sock]), daemon=True)
    luong.start()
    try:
        for _ in range(200):
            if may.started:
                break
            time.sleep(.05)
        assert may.started
        with sync_playwright() as p:
            trinh = p.chromium.launch()
            ngu_canh = trinh.new_context(viewport={"width": 1440, "height": 1000})
            ngu_canh.add_cookies([{"name": TEN_COOKIE, "value": token, "url": goc}])
            trang = ngu_canh.new_page()
            loi: list[str] = []
            trang.on("pageerror", lambda e: loi.append(str(e)))
            trang.goto(goc)
            trang.locator('button[data-view="cauhinhai"]').first.evaluate("b => b.click()")
            trang.locator('[data-tab="ai-tri-thuc"], [aria-controls="ai-tri-thuc"]').first.click()
            expect(trang.locator("#knowledge-account option").first).to_be_attached()

            noi_dung = trang.locator('#docform [name="text"]')
            hop = trang.locator("#doc-tep-ketqua")

            # Tệp không đọc được: nói lý do, không điền gì.
            trang.set_input_files("#doc-tep", {"name": "cu.doc", "mimeType": "application/msword", "buffer": b"x" * 99})
            expect(hop).to_contain_text(".docx")
            expect(noi_dung).to_have_value("")

            tep = {"name": "Hướng dẫn <i>dùng</i>.xlsx", "mimeType": "application/octet-stream", "buffer": _xlsx()}
            trang.set_input_files("#doc-tep", tep)
            expect(hop).to_contain_text("Giá bán")
            assert hop.evaluate("h => [...h.querySelectorAll('*')].every(e => e.scrollWidth <= e.clientWidth + 1)"), (
                "cảnh báo bị cắt bằng dấu … — phần bị giấu chính là phần cần đọc")
            assert hop.locator("b, i").count() == 0, "tên tệp/nội dung chèn được HTML"
            assert "Cách dùng: Thoa buổi tối" in noi_dung.input_value()
            assert "350000" not in noi_dung.input_value()
            expect(trang.locator('#docform [name="item_codes"]')).to_have_value("SR01")
            expect(trang.locator("#docs")).to_contain_text("Chưa có tài liệu")   # chưa lưu gì
            hop.scroll_into_view_if_needed()
            trang.screenshot(path=str(tmp_path / "tai-tep.png"))

            # Đang có chữ mà chọn tệp khác: bấm Huỷ thì chữ đang soát còn nguyên.
            noi_dung.fill("Nội dung người dùng đang sửa dở, không được mất.")
            trang.once("dialog", lambda d: d.dismiss())
            trang.set_input_files("#doc-tep", tep)
            expect(noi_dung).to_have_value("Nội dung người dùng đang sửa dở, không được mất.")
            trang.once("dialog", lambda d: d.accept())
            trang.set_input_files("#doc-tep", tep)
            expect(noi_dung).to_have_value(re.compile("Thoa buổi tối"))

            trang.locator("#docsave").click()
            expect(trang.locator("#docs .tag").first).to_have_text("Draft")
            expect(hop).to_be_empty()
            trang.locator("[data-doc-publish]").click()
            expect(trang.locator("#docs .tag").first).to_contain_text("Published v1")
            trang.locator('#probeform [name="question"]').fill("cách dùng serum cấp ẩm")
            trang.locator("#probeform button[type=submit]").click()
            expect(trang.locator("#probe")).to_contain_text("Thoa buổi tối")

            trang.set_viewport_size({"width": 390, "height": 844})
            trang.locator("#doc-tep").scroll_into_view_if_needed()
            assert trang.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")
            trang.screenshot(path=str(tmp_path / "tai-tep-dien-thoai.png"))
            trinh.close()
        assert loi == []
    finally:
        may.should_exit = True
        luong.join(10)
