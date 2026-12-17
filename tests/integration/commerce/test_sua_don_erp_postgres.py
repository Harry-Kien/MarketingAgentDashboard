"""
GAP-17-01 trên Postgres THẬT (CSDL `kiemthu`, schema ngẫu nhiên) — ERP giả.

Bản giả lập `db` không thấy được ba thứ test này canh:
  * khoá dòng của `nhan_duyet` + khoá tư vấn theo đơn: hai người bấm Duyệt
    cùng lúc thì ĐÚNG MỘT lần sửa ERP;
  * sổ kho: sửa đơn ghi `sua_don`, rồi huỷ đơn trả đúng số RÒNG — không trả
    theo số lúc lên đơn;
  * CHECK của migration 0070 chặn `sua_don = tu_dong` ngay ở CSDL.

Không chạy lifespan, worker, mô hình hay ERP thật.
"""
import asyncio
import json
import os
from pathlib import Path
from unittest.mock import AsyncMock
from urllib.parse import urlparse
from uuid import UUID, uuid4

import asyncpg
import httpx
import pytest
from fastapi import FastAPI

from agent import db
from agent.api import phu_thuoc
from agent.api.ai import uy_quyen_ai as api
from agent.config import settings
from agent.commerce import kho, thao_tac_don
from agent.operations import thong_bao_noi_bo
from agent.ai_agent import uy_quyen
from agent.erp import nha_may
from agent.erp.hop_dong import Gia, TonKho

MIG = Path(__file__).parents[3] / "agent/migrations/versions"


class CongGia:
    ho_tro_sua_don = True

    def __init__(self):
        self.so = {"name": "SO-PG", "docstatus": 1, "status": "To Deliver and Bill",
                   "modified": "m1", "per_delivered": 0, "per_billed": 0, "advance_paid": 0,
                   "grand_total": 330000,
                   "items": [{"name": "r-a", "item_code": "SP-A", "qty": 1.0, "rate": 150000.0,
                              "delivered_qty": 0, "billed_amt": 0, "uom": "Unit", "conversion_factor": 1},
                             {"name": "r-b", "item_code": "SP-B", "qty": 2.0, "rate": 90000.0,
                              "delivered_qty": 0, "billed_amt": 0, "uom": "Unit", "conversion_factor": 1}]}
        self.so_lan_ghi = 0

    async def doc_don(self, ma):
        return {k: self.so[k] for k in ("name", "docstatus", "status", "modified")}

    async def doc_don_day_du(self, ma):
        return json.loads(json.dumps(self.so))

    async def chung_tu_phu_thuoc(self, ma):
        return {"phieu_giao": [], "hoa_don": []}

    async def gia(self, ma, bo_qua_cache=False):
        return Gia(gia_ban={"SP-A": 150000, "SP-B": 90000}[ma])

    async def ton_kho(self, ma, bo_qua_cache=False):
        return TonKho(ban_duoc=50)

    async def sua_dong_don(self, ma, dong):
        self.so_lan_ghi += 1
        await asyncio.sleep(0.05)   # cho lượt Duyệt thứ hai kịp chen vào
        self.so["items"] = [dict(it, qty=float(next(d["qty"] for d in dong
                                                     if d["item_code"] == it["item_code"])))
                            for it in self.so["items"]]
        self.so["modified"] = f"m{self.so_lan_ghi + 1}"


def test_sua_don_erp_tren_postgres_that(monkeypatch):
    url = os.getenv("KIEMTHU_URL", "postgresql://agent:agent@127.0.0.1:5433/kiemthu")
    assert urlparse(url).path == "/kiemthu", "Chỉ được dùng CSDL kiểm thử kiemthu"

    async def run():
        try:
            admin = await asyncpg.connect(url, timeout=3)
        except (OSError, asyncpg.PostgresError):
            pytest.skip("CSDL kiemthu chưa khả dụng; không thử CSDL khác")
        assert await admin.fetchval("SELECT current_database()") == "kiemthu"
        schema = "test_sua_erp_" + uuid4().hex
        await admin.execute(f'CREATE SCHEMA "{schema}"')
        pool = None
        try:
            async def setup(conn):
                await conn.set_type_codec("jsonb", schema="pg_catalog",
                                          encoder=json.dumps, decoder=json.loads)
            pool = await asyncpg.create_pool(url, min_size=1, max_size=6,
                                             server_settings={"search_path": schema}, init=setup)
            monkeypatch.setattr(db, "_pool", pool)
            await db.execute("""
                CREATE TABLE conversations(id uuid PRIMARY KEY, duyet_truoc_khi_gui boolean DEFAULT false,
                    channel text, nen_tang text, account_id uuid);
                CREATE TABLE channel_accounts(id uuid PRIMARY KEY, channel text, display_name text, external_account_id text,
                    metadata jsonb DEFAULT '{}');
                CREATE TABLE messages(id uuid PRIMARY KEY);
                CREATE TABLE shipping_waybill_requests(order_id uuid PRIMARY KEY, trang_thai text,
                    ma_van_don text);
                CREATE TABLE nguoi_dung(id uuid PRIMARY KEY, ho_ten text);
                CREATE TABLE orders(id uuid PRIMARY KEY, conversation_id uuid, ma_don text,
                    trang_thai text, items jsonb, tong_tien bigint DEFAULT 0,
                    updated_at timestamptz DEFAULT now(), erp_ma_don text, ma_van_don text,
                    trang_thai_giao_hang text, yeu_cau_huy_luc timestamptz,
                    so_tien_da_thu bigint DEFAULT 0, don_vi_van_chuyen text,
                    van_don_da_lay_hang boolean, erp_van_chuyen_trang_thai text, channel text);
                CREATE TABLE events(id bigserial, kind text, actor text, ref_id uuid, detail jsonb);
                CREATE TABLE ton_kho(ma text PRIMARY KEY, so_luong int NOT NULL CHECK (so_luong >= 0),
                    cap_nhat_luc timestamptz DEFAULT now());
                CREATE TABLE kho_bien_dong(id bigserial PRIMARY KEY, ma text, thay_doi int,
                    ly_do text, ma_don text, ghi_chu text, luc timestamptz DEFAULT now());
            """)
            for ten in ("0065_uy_quyen_ai.sql", "0066_de_xuat_sua_don_thu_cong.sql",
                        "0070_sua_don_khong_tu_dong.sql"):
                await db.execute((MIG / ten).read_text(encoding="utf-8"))
            # CHECK 0070: CSDL tự chặn, kể cả câu SQL tay.
            with pytest.raises(asyncpg.CheckViolationError):
                await db.execute("INSERT INTO ai_uy_quyen(hanh_dong, muc) VALUES ('sua_don','tu_dong')")

            uy_quyen.xoa_dem()
            monkeypatch.setattr(settings, "erp_loai", "erpnext")
            monkeypatch.setattr(uy_quyen, "han_gio", AsyncMock(return_value=24))
            monkeypatch.setattr(thong_bao_noi_bo, "bao_can_duyet_de_xuat", AsyncMock())
            cong = CongGia()
            monkeypatch.setattr(nha_may, "cong", lambda: cong)
            # Đồng bộ cấu hình cổng ERP từ CSDL (bảng cấu hình không có trong
            # lược đồ dựng tay ở đây) — cổng giả đã cắm sẵn.
            monkeypatch.setattr(nha_may, "dong_bo_neu_can", AsyncMock())

            cid, oid, uid = uuid4(), uuid4(), uuid4()
            await db.execute("INSERT INTO conversations(id) VALUES($1)", cid)
            await db.execute("INSERT INTO nguoi_dung VALUES($1,'Người duyệt')", uid)
            items = [{"ma": "SP-A", "ten": "A", "so_luong": 1, "don_gia": 150000, "thanh_tien": 150000},
                     {"ma": "SP-B", "ten": "B", "so_luong": 2, "don_gia": 90000, "thanh_tien": 180000}]
            await db.execute(
                "INSERT INTO orders(id,conversation_id,ma_don,trang_thai,items,tong_tien,erp_ma_don) "
                "VALUES($1,$2,'DH-PG','da_chot',$3,330000,'SO-PG')", oid, cid, items)
            await db.execute("INSERT INTO ton_kho VALUES('SP-A', 10), ('SP-B', 10)")
            ok, _ = await kho.giu_hang(items, "DH-PG")   # đúng đường lên đơn
            assert ok

            args = dict(ma_don="DH-PG", ma_san_pham="SP-A", so_luong=3, ly_do="Khách lấy thêm 2")
            dx1 = await thao_tac_don.de_xuat_sua_don(args, cid)
            dx2 = await thao_tac_don.de_xuat_sua_don(dict(args, so_luong=4), cid)
            assert dx1["da_de_xuat"] and dx2["da_de_xuat"] and dx1["de_xuat_id"] != dx2["de_xuat_id"]

            app = FastAPI()
            app.include_router(api.router)
            user = dict(id=uid, ten_dang_nhap="nv_duyet", quyen=["ai.duyet", "don.sua"])
            app.dependency_overrides[phu_thuoc.nguoi_da_dang_nhap] = lambda: user
            ngoai_kenh = AsyncMock()
            monkeypatch.setattr(api, "chan_neu_ngoai_kenh", ngoai_kenh)
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                                         base_url="http://test") as client:
                p1 = f"/api/ai-de-xuat/{dx1['de_xuat_id']}/duyet"
                # Quyền: thiếu một trong hai, hoặc ngoài kênh -> 403, không ghi gì.
                for q in ("ai.duyet", "don.sua"):
                    user["quyen"].remove(q)
                    assert (await client.post(p1)).status_code == 403
                    user["quyen"].append(q)
                ngoai_kenh.side_effect = api.HTTPException(403, "ngoài kênh")
                assert (await client.post(p1)).status_code == 403
                ngoai_kenh.side_effect = None
                assert cong.so_lan_ghi == 0

                # Hai người bấm Duyệt cùng lúc: đúng MỘT lần ghi ERP.
                r = await asyncio.gather(client.post(p1), client.post(p1))
                assert sorted(x.status_code for x in r) == [200, 409]
                kq = next(x.json() for x in r if x.status_code == 200)
                assert kq["ok"] and kq["trang_thai"] == "da_thuc_hien", kq
                assert cong.so_lan_ghi == 1
                assert (await client.post(p1)).status_code == 409
                assert cong.so_lan_ghi == 1

                # Đề xuất thứ hai được viết theo đơn CŨ: không thi hành.
                r2 = await client.post(f"/api/ai-de-xuat/{dx2['de_xuat_id']}/duyet")
                assert r2.status_code == 200 and r2.json()["trang_thai"] == "loi"
                assert "đề xuất mới" in r2.json()["loi"] and cong.so_lan_ghi == 1

            don = await db.fetchrow("SELECT * FROM orders WHERE id=$1", oid)
            assert [i["so_luong"] for i in don["items"]] == [3, 2] and don["tong_tien"] == 630000
            assert await kho.lay("SP-A") == 7          # 10 - 1 (lên đơn) - 2 (sửa)
            so = await db.fetch("SELECT ma, thay_doi, ly_do FROM kho_bien_dong ORDER BY id")
            assert [(s["ma"], s["thay_doi"], s["ly_do"]) for s in so][-1] == ("SP-A", -2, "sua_don")
            luu = await db.fetchrow("SELECT * FROM ai_de_xuat WHERE id=$1", UUID(dx1["de_xuat_id"]))
            assert luu["trang_thai"] == "da_thuc_hien" and luu["duyet_boi"] == uid
            assert luu["ket_qua"]["qua"] == uy_quyen.QUA_SUA_ERP and luu["ket_qua"]["erp_ma_don"] == "SO-PG"
            ev = await db.fetch("SELECT kind, actor, ref_id, detail FROM events")
            sua = [e for e in ev if e["kind"] == "don.sua"]
            assert len(sua) == 1 and sua[0]["actor"] == "nv_duyet" and sua[0]["ref_id"] == oid
            assert sua[0]["detail"]["truoc"]["tong_tien"] == 330000
            assert sua[0]["detail"]["sau"]["tong_tien"] == 630000
            assert sum(e["kind"] == "ai.de_xuat.thuc_hien" for e in ev) == 1
            assert sum(e["kind"] == "ai.de_xuat.duyet" for e in ev) == 2   # dx1 + dx2
            nhan = {d["id"]: d["nhan_trang_thai"] for d in await uy_quyen.liet_ke(cid)}
            assert nhan[dx1["de_xuat_id"]] == "Đã sửa đơn trên ERPNext"

            # Huỷ đơn sau khi sửa: trả kho số RÒNG (3 SP-A, 2 SP-B), không phải số lúc lên đơn.
            kq_huy = await thao_tac_don.huy_don(oid, actor="nv_duyet")
            assert kq_huy["da_tra_kho"] == 2 and "can_huy_tay" in kq_huy
            assert await kho.lay("SP-A") == 10 and await kho.lay("SP-B") == 10
            # Đơn đã trả kho thì sửa đơn không giữ thêm được.
            ok, ly_do = await kho.dieu_chinh_theo_sua_don("DH-PG", {"SP-A": 1})
            assert not ok and "đã trả hàng" in ly_do
        finally:
            if pool:
                await pool.close()
            await admin.execute(f'DROP SCHEMA "{schema}" CASCADE')
            await admin.close()
    asyncio.run(run())
