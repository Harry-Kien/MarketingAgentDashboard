"""
TEST-17-01: lên đơn -> sửa đơn qua đề xuất đã duyệt -> huỷ, trên ERPNext TEST THẬT.

CHỈ CHẠY KHI `ERPNEXT_E2E=1`
---------------------------
Test này GHI vào ERPNext: tạo Sales Order, sửa nó bằng "Update Items", huỷ
nó. Chủ dự án chốt (03.12.2026) rằng ERPNext trên máy phát triển là bản
TEST, ghi được. Máy khác, CI, hay một ERPNext thật của cửa hàng thì KHÔNG —
nên mặc định bỏ qua, với lý do in rõ trong báo cáo pytest (`-rs`), không im.

Chạy trên máy có ERPNext test:

    ERPNEXT_E2E=1 ERPNEXT_E2E_ENV_FILE=<đường tới .env có ERPNEXT_*> \\
        python -m pytest -q -rs -s tests/integration/commerce/test_sua_don_erp_e2e.py

`ERPNEXT_E2E_ENV_FILE` để trống thì đọc cấu hình đang nạp (`.env` của repo,
biến môi trường). Khoá API chỉ được nạp vào tiến trình, không bao giờ in.

DỌN DẸP VÀ PHẠM VI
------------------
  * CSDL: dựng `kt_erp_e2e` riêng trên cùng máy chủ Postgres kiểm thử (mọi
    bảng qua đúng schema.sql + migration như app thật), xoá khi xong. Tên
    khác `kt_erp_e2e` thì test từ chối chạy — không bao giờ chạm
    `marketing_agent`.
  * ERPNext: chỉ dùng mã hàng `KIEMTHU-SP-A`, `KIEMTHU-SP-B` và khách
    `KIEMTHU …` (tự dựng nếu chưa có). Sales Order tạo ra bị huỷ ở cuối, kể
    cả khi test hỏng giữa chừng; hai mã hàng bị VÔ HIỆU HOÁ lại để không lọt
    vào danh mục agent tư vấn cho khách thật.
"""
from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
from unittest.mock import AsyncMock
from uuid import uuid4

import asyncpg
import httpx
import pytest

TEN_CSDL = "kt_erp_e2e"
MA_A, MA_B = "KIEMTHU-SP-A", "KIEMTHU-SP-B"
HANG = {MA_A: ("KIEMTHU Sữa rửa mặt thử nghiệm A", 150000),
        MA_B: ("KIEMTHU Toner thử nghiệm B", 90000)}
SDT_KHACH = "0900170017"

pytestmark = pytest.mark.skipif(
    os.getenv("ERPNEXT_E2E") != "1",
    reason="TEST-17-01 ghi vào ERPNext thật — chỉ chạy khi ERPNEXT_E2E=1 trên máy có ERPNext TEST",
)


def _cau_hinh() -> dict[str, str]:
    """Cấu hình ERPNext cho test: tệp env chỉ định, rồi tới settings đang nạp."""
    from agent.config import settings

    tu_tep: dict[str, str] = {}
    duong = os.getenv("ERPNEXT_E2E_ENV_FILE")
    if duong:
        from dotenv import dotenv_values

        tu_tep = {k: v or "" for k, v in dotenv_values(duong).items()}
    ch = {
        "url": tu_tep.get("ERPNEXT_URL") or settings.erpnext_url,
        "key": tu_tep.get("ERPNEXT_API_KEY") or settings.erpnext_api_key,
        "secret": tu_tep.get("ERPNEXT_API_SECRET") or settings.erpnext_api_secret,
        "kho": tu_tep.get("ERP_MA_KHO") or settings.erp_ma_kho,
        "bang_gia": tu_tep.get("ERP_PRICELIST") or settings.erp_pricelist,
    }
    thieu = [k for k, v in ch.items() if not v]
    if thieu:
        pytest.skip(f"ERPNEXT_E2E=1 nhưng thiếu cấu hình ERPNext: {', '.join(thieu)}")
    return ch


class ErpThang:
    """Gọi REST ERPNext trực tiếp — chỉ để DỰNG dữ liệu thử và KIỂM chứng.

    Không đi qua adapter của hệ thống: bằng chứng phải đọc bằng một đường
    khác với đường đang bị kiểm, kẻo adapter sai và tự xác nhận cái sai.
    """

    def __init__(self, ch: dict[str, str]):
        self.ch = ch
        self.c = httpx.Client(base_url=ch["url"], timeout=60, headers={
            "Authorization": f"token {ch['key']}:{ch['secret']}"})

    def get(self, path: str, **params) -> httpx.Response:
        return self.c.get(path, params={k: json.dumps(v) if not isinstance(v, str | int) else v
                                        for k, v in params.items()})

    def so(self, ten: str) -> dict:
        r = self.c.get(f"/api/resource/Sales Order/{ten}")
        r.raise_for_status()
        return r.json()["data"]

    def giu_cho(self, ma: str) -> float:
        r = self.get("/api/resource/Bin", filters=[["item_code", "=", ma],
                                                   ["warehouse", "=", self.ch["kho"]]],
                     fields=["reserved_qty"])
        d = r.json()["data"]
        return float(d[0]["reserved_qty"]) if d else 0.0

    def chuan_bi(self) -> None:
        """Mã hàng KIEMTHU có giá, có tồn, ĐANG BẬT. Idempotent."""
        nhom = self.get("/api/resource/Item Group", filters=[["is_group", "=", 0]],
                        fields=["name"]).json()["data"][0]["name"]
        cong_ty = self.get("/api/resource/Company", fields=["name"]).json()["data"][0]["name"]
        for ma, (ten, gia) in HANG.items():
            r = self.c.get(f"/api/resource/Item/{ma}")
            if r.status_code == 404:
                self.c.post("/api/resource/Item", json={
                    "item_code": ma, "item_name": ten, "item_group": nhom, "stock_uom": "Unit",
                    "is_stock_item": 1, "is_sales_item": 1}).raise_for_status()
            else:
                self.c.put(f"/api/resource/Item/{ma}", json={"disabled": 0}).raise_for_status()
            if not self.get("/api/resource/Item Price", filters=[
                    ["item_code", "=", ma], ["price_list", "=", self.ch["bang_gia"]]]).json()["data"]:
                self.c.post("/api/resource/Item Price", json={
                    "item_code": ma, "price_list": self.ch["bang_gia"],
                    "price_list_rate": gia}).raise_for_status()
            b = self.get("/api/resource/Bin", filters=[["item_code", "=", ma],
                                                       ["warehouse", "=", self.ch["kho"]]],
                         fields=["actual_qty", "reserved_qty"]).json()["data"]
            if not b or float(b[0]["actual_qty"]) - float(b[0]["reserved_qty"]) < 20:
                se = self.c.post("/api/resource/Stock Entry", json={
                    "stock_entry_type": "Material Receipt", "company": cong_ty,
                    "items": [{"item_code": ma, "qty": 50, "t_warehouse": self.ch["kho"],
                               "basic_rate": 50000}]})
                se.raise_for_status()
                self.c.put(f"/api/resource/Stock Entry/{se.json()['data']['name']}",
                           json={"docstatus": 1}).raise_for_status()

    def huy(self, ten: str) -> None:
        self.c.post("/api/method/frappe.client.cancel",
                    data={"doctype": "Sales Order", "name": ten}).raise_for_status()

    def tat_hang(self) -> None:
        for ma in HANG:
            self.c.put(f"/api/resource/Item/{ma}", json={"disabled": 1})


def test_tao_sua_huy_don_tren_erpnext_that(monkeypatch):
    ch = _cau_hinh()
    erp = ErpThang(ch)
    try:
        erp.c.get("/api/method/ping").raise_for_status()
    except httpx.HTTPError as exc:
        pytest.skip(f"ERPNEXT_E2E=1 nhưng không gọi được ERPNext: {type(exc).__name__}")

    from agent import db
    from agent.api import phu_thuoc
    from agent.api.ai import uy_quyen_ai as api
    from agent.config import settings
    from agent.commerce import kho, thao_tac_don
    from agent.operations import thong_bao_noi_bo
    from agent.ai_agent import tools, uy_quyen
    from agent.erp import nha_may
    from fastapi import FastAPI

    goc = os.getenv("ERPNEXT_E2E_PG", "postgresql://agent:agent@127.0.0.1:5433")
    url = f"{goc}/{TEN_CSDL}"
    assert url.rpartition("/")[2] == TEN_CSDL  # không bao giờ là marketing_agent

    for k, v in {"database_url": url, "erp_loai": "erpnext", "erp_ghi_don": True,
                 "erp_submit_don": True, "erp_ma_kho": ch["kho"], "erp_pricelist": ch["bang_gia"],
                 "erpnext_url": ch["url"], "erpnext_api_key": ch["key"],
                 "erpnext_api_secret": ch["secret"]}.items():
        monkeypatch.setattr(settings, k, v)
    monkeypatch.setattr(thong_bao_noi_bo, "bao_can_duyet_de_xuat", AsyncMock())
    monkeypatch.setattr(api, "chan_neu_ngoai_kenh", AsyncMock())  # phạm vi kênh: test riêng
    bang_chung: dict = {}
    so_ten: list[str] = []

    async def csdl(lenh: str) -> None:
        conn = await asyncpg.connect(f"{goc}/postgres")
        try:
            await conn.execute("SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                               "WHERE datname = $1 AND pid <> pg_backend_pid()", TEN_CSDL)
            await conn.execute(f'DROP DATABASE IF EXISTS "{TEN_CSDL}"')
            if lenh == "tao":
                await conn.execute(f'CREATE DATABASE "{TEN_CSDL}"')
        finally:
            await conn.close()

    async def run() -> None:
        db._pool = None
        nha_may.dat_lai()
        uy_quyen.xoa_dem()
        await db.init_db()   # schema.sql + MỌI migration, đúng như app
        erp.chuan_bi()
        uid = uuid4()
        tk = await db.fetchrow_chac(
            "INSERT INTO channel_accounts (channel, display_name, status) "
            "VALUES ('webchat', 'KIEMTHU Web', 'active') RETURNING id")
        kh = await db.fetchrow_chac(
            "INSERT INTO contacts (display_name) VALUES ('KIEMTHU Khách E2E') RETURNING id")
        diem = await db.fetchrow_chac(
            "INSERT INTO contact_points (contact_id, channel_account_id, external_user_id) "
            "VALUES ($1, $2, 'kiemthu-e2e') RETURNING id", kh["id"], tk["id"])
        cid = (await db.fetchrow_chac(
            "INSERT INTO conversations (account_id, channel, external_id, customer_ref, "
            "customer_name, contact_id, contact_point_id) VALUES ($1, 'webchat', 'kiemthu-e2e', "
            "'kiemthu-e2e', 'KIEMTHU Khách E2E', $2, $3) RETURNING id",
            tk["id"], kh["id"], diem["id"]))["id"]
        await db.execute("INSERT INTO nguoi_dung(id, ten_dang_nhap, mat_khau_bam, ho_ten) "
                         "VALUES ($1, 'kiemthu_duyet', 'x', 'KIEMTHU Người duyệt')", uid)
        await db.execute("INSERT INTO ton_kho(ma, so_luong) VALUES ($1, 40), ($2, 40)", MA_A, MA_B)
        giu_a0, giu_b0 = erp.giu_cho(MA_A), erp.giu_cho(MA_B)

        # ---- 1. LÊN ĐƠN: đúng đường AI dùng (`_tao_don_hang`) ----
        catalog = await tools._catalog_song()
        kq = await tools._tao_don_hang({
            "khach_da_xac_nhan": True, "khach_ten": "KIEMTHU Khách E2E",
            "khach_sdt": SDT_KHACH, "khach_dia_chi": "12 Đường Thử Nghiệm, Phường Bến Nghé, Quận 1, TP Hồ Chí Minh",
            "items": [{"ten_san_pham": HANG[MA_A][0], "so_luong": 1},
                      {"ten_san_pham": HANG[MA_B][0], "so_luong": 2}],
            "ghi_chu": "KIEMTHU TEST-17-01",
        }, catalog.get("san_pham", []), cid, ep_da_chot=True)
        assert kq["tao_duoc"] is True and kq["trang_thai"] == "da_chot", kq
        don = await db.fetchrow("SELECT * FROM orders WHERE ma_don = $1", kq["ma_don"])
        assert don["erp_ma_don"], don["erp_loi"]
        so_ten.append(don["erp_ma_don"])
        so1 = erp.so(don["erp_ma_don"])
        assert so1["docstatus"] == 1 and so1["status"] == "To Deliver and Bill"
        assert {i["item_code"]: i["qty"] for i in so1["items"]} == {MA_A: 1, MA_B: 2}
        assert so1["grand_total"] == 330000
        assert erp.giu_cho(MA_A) == giu_a0 + 1 and erp.giu_cho(MA_B) == giu_b0 + 2
        bang_chung["tao"] = {k: so1[k] for k in ("name", "docstatus", "status", "grand_total", "modified")}

        # ---- 2. AI ĐỀ XUẤT sửa, NGƯỜI duyệt qua API ----
        dx = await thao_tac_don.de_xuat_sua_don({
            "ma_don": kq["ma_don"], "ma_san_pham": MA_A, "so_luong": 3,
            "ly_do": "KIEMTHU khách lấy thêm 2"}, cid)
        assert dx["da_de_xuat"] and dx["da_sua"] is False, dx
        assert erp.so(don["erp_ma_don"])["modified"] == so1["modified"]   # đề xuất KHÔNG ghi ERP

        app = FastAPI()
        app.include_router(api.router)
        nguoi = dict(id=uid, ten_dang_nhap="kiemthu_duyet", quyen=["ai.duyet", "don.sua"])
        app.dependency_overrides[phu_thuoc.nguoi_da_dang_nhap] = lambda: nguoi
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                                     base_url="http://test") as client:
            r = await client.post(f"/api/ai-de-xuat/{dx['de_xuat_id']}/duyet")
            assert r.status_code == 200, r.text
            assert r.json()["ok"] and r.json()["trang_thai"] == "da_thuc_hien", r.json()
            so2 = erp.so(don["erp_ma_don"])
            # Bấm lại: 409, ERP không đổi thêm.
            assert (await client.post(f"/api/ai-de-xuat/{dx['de_xuat_id']}/duyet")).status_code == 409
        assert erp.so(don["erp_ma_don"])["modified"] == so2["modified"]
        assert so2["name"] == so1["name"] and so2["docstatus"] == 1   # sửa TẠI CHỖ, không amend
        assert {i["item_code"]: i["qty"] for i in so2["items"]} == {MA_A: 3, MA_B: 2}
        assert so2["grand_total"] == 630000
        assert erp.giu_cho(MA_A) == giu_a0 + 3 and erp.giu_cho(MA_B) == giu_b0 + 2
        don2 = await db.fetchrow("SELECT * FROM orders WHERE id = $1", don["id"])
        assert {i["ma"]: i["so_luong"] for i in don2["items"]} == {MA_A: 3, MA_B: 2}
        assert don2["tong_tien"] == 630000
        assert await kho.lay(MA_A) == 37 and await kho.lay(MA_B) == 38
        ev = await db.fetch("SELECT kind, actor FROM events WHERE kind IN "
                            "('don.sua', 'ai.de_xuat.thuc_hien', 'ai.de_xuat.duyet')")
        assert sorted(e["kind"] for e in ev) == ["ai.de_xuat.duyet", "ai.de_xuat.thuc_hien", "don.sua"]
        bang_chung["sua"] = {k: so2[k] for k in ("name", "docstatus", "status", "grand_total", "modified")}

        # ---- 3. HUỶ: hệ thống huỷ sổ đơn + trả kho RÒNG; bên ERP là việc tay ----
        kq_huy = await thao_tac_don.huy_don(don["id"], actor="kiemthu_duyet", conversation_id=cid)
        assert kq_huy["da_tra_kho"] == 2 and don["erp_ma_don"] in kq_huy["can_huy_tay"]
        assert await kho.lay(MA_A) == 40 and await kho.lay(MA_B) == 40
        erp.huy(don["erp_ma_don"])   # bước "huỷ tay bên ERP" mà huy_don yêu cầu
        so3 = erp.so(don["erp_ma_don"])
        assert so3["docstatus"] == 2 and so3["status"] == "Cancelled"
        assert erp.giu_cho(MA_A) == giu_a0 and erp.giu_cho(MA_B) == giu_b0
        assert (await db.fetchrow("SELECT trang_thai FROM orders WHERE id = $1",
                                  don["id"]))["trang_thai"] == "da_huy"
        bang_chung["huy"] = {k: so3[k] for k in ("name", "docstatus", "status", "grand_total", "modified")}
        print("\nTEST-17-01 bằng chứng ERPNext:", json.dumps(bang_chung, ensure_ascii=False))
        duong = os.getenv("ERPNEXT_E2E_BANG_CHUNG")
        if duong:
            Path(duong).write_text(json.dumps(bang_chung, ensure_ascii=False, indent=2),
                                   encoding="utf-8")

    async def chinh() -> None:
        # MỘT vòng sự kiện cho cả dựng, chạy và dọn: pool asyncpg dựng ở
        # vòng này thì phải đóng ở chính vòng này.
        await csdl("tao")
        try:
            await run()
        finally:
            # Dọn ERP kể cả khi hỏng giữa chừng: không để Sales Order sống giữ
            # chỗ hàng KIEMTHU, không để mã KIEMTHU bật trong danh mục.
            for ten in so_ten:
                try:
                    if erp.so(ten)["docstatus"] == 1:
                        erp.huy(ten)
                except httpx.HTTPError:
                    pass
            erp.tat_hang()
            await db.close_db()
            nha_may.dat_lai()
            await csdl("xoa")

    asyncio.run(chinh())
