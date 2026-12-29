"""
GAP-17-01 trên Postgres THẬT (CSDL `kiemthu`, schema ngẫu nhiên) — ERP giả.

Bản giả lập `db` không thấy được ba thứ test này canh:
  * khoá dòng của `nhan_duyet` + khoá tư vấn theo đơn: hai người bấm Duyệt
    cùng lúc thì ĐÚNG MỘT lượt thi hành;
  * sổ kho: sửa đơn ghi `sua_don`, rồi huỷ đơn trả đúng số RÒNG — không trả
    theo số lúc lên đơn;
  * CHECK của migration 0070 chặn `sua_don = tu_dong` ngay ở CSDL.

SAU LƯỢT GỘP KN05.2 (kho PostgreSQL là mặc định, ERPNext là Single SoR)
----------------------------------------------------------------------
Bản trước của test đặt `erp_loai=erpnext` rồi đi TRỌN đường sửa tự động:
`kho.giu_hang` → Duyệt → `kho.dieu_chinh_theo_sua_don` → ghi Sales Order →
ghi sổ đơn → `huy_don` trả kho. Ở ERPNext, ba mắt xích kho/huỷ ấy nay bị
khoá có chủ ý (cấm ghi `ton_kho` PostgreSQL khi ERPNext giữ tồn), còn ở
`tep`/`odoo` thì `thuc_thi_sua_don` chưa bao giờ có đường tự động (chỉ
`NguonErpNext` có năng lực `NguonSuaDonERP`). Tức là: KHÔNG CÒN CHẾ ĐỘ NÀO
đi hết được đường sửa đơn tự động. Test không được che điều đó bằng cách
giả kho (đó là xanh giả), nên tách hai:

  * chế độ kho PostgreSQL (`tep`, `odoo`): duyệt đề xuất sửa → chuyển xử lý
    tay, không ghi ERP; sổ kho `sua_don` và huỷ trả số RÒNG vẫn đúng trên
    Postgres thật; đề xuất viết theo đơn cũ không thi hành;
  * `erpnext`: ghim việc bị khoá — đúng lớp lỗi/mã lỗi, KHÔNG gọi ghi ERP,
    KHÔNG đổi `ton_kho`/`kho_bien_dong`/sổ đơn, và người duyệt THẤY lỗi
    (đề xuất không nằm lại ở "đang thực thi", không báo "đã sửa").

Không chạy lifespan, worker, mô hình hay ERP thật.
"""
import asyncio
import json
import os
from contextlib import asynccontextmanager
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


class MoiTruong:
    """Những thứ một lượt chạy cần cầm: cổng ERP giả, khoá của đơn, người duyệt."""

    def __init__(self, cong, cid, oid, uid, items):
        self.cong, self.cid, self.oid, self.uid, self.items = cong, cid, oid, uid, items
        self.user = dict(id=uid, ten_dang_nhap="nv_duyet", quyen=["ai.duyet", "don.sua"])
        self.ngoai_kenh = AsyncMock()

    @asynccontextmanager
    async def trinh_khach(self, monkeypatch):
        app = FastAPI()
        app.include_router(api.router)
        app.dependency_overrides[phu_thuoc.nguoi_da_dang_nhap] = lambda: self.user
        monkeypatch.setattr(api, "chan_neu_ngoai_kenh", self.ngoai_kenh)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                                     base_url="http://test") as client:
            yield client

    async def thieu_quyen_hoac_ngoai_kenh_deu_403(self, client, duong: str) -> None:
        """Quyền: thiếu một trong hai, hoặc ngoài kênh -> 403, không ghi gì."""
        for q in ("ai.duyet", "don.sua"):
            self.user["quyen"].remove(q)
            assert (await client.post(duong)).status_code == 403
            self.user["quyen"].append(q)
        self.ngoai_kenh.side_effect = api.HTTPException(403, "ngoài kênh")
        assert (await client.post(duong)).status_code == 403
        self.ngoai_kenh.side_effect = None
        assert self.cong.so_lan_ghi == 0


@asynccontextmanager
async def _csdl_tam(monkeypatch, loai: str):
    """
    Schema ngẫu nhiên trong CSDL `kiemthu`, đơn DH-PG đã chốt (1 SP-A, 2 SP-B),
    tồn 10/10, CHƯA giữ hàng — giữ thế nào là việc của từng chế độ.
    """
    url = os.getenv("KIEMTHU_URL", "postgresql://agent:agent@127.0.0.1:5433/kiemthu")
    assert urlparse(url).path == "/kiemthu", "Chỉ được dùng CSDL kiểm thử kiemthu"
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
        # `che_do_giao_dich`: cột của migration 0079 (lượt gộp KN05.2) —
        # `huy_don` và chốt B1-Lean của `thuc_thi_sua_don` đọc nó.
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
                van_don_da_lay_hang boolean, erp_van_chuyen_trang_thai text, channel text,
                che_do_giao_dich text NOT NULL DEFAULT 'legacy'
                    CHECK (che_do_giao_dich IN ('legacy', 'b1_lean')));
            CREATE TABLE events(id bigserial, kind text, actor text, ref_id uuid, detail jsonb);
            CREATE TABLE ton_kho(ma text PRIMARY KEY, so_luong int NOT NULL CHECK (so_luong >= 0),
                cap_nhat_luc timestamptz DEFAULT now());
            CREATE TABLE kho_bien_dong(id bigserial PRIMARY KEY, ma text, thay_doi int,
                ly_do text, ma_don text, ghi_chu text, luc timestamptz DEFAULT now());
        """)
        for ten in ("0065_uy_quyen_ai.sql", "0066_de_xuat_sua_don_thu_cong.sql",
                    "0070_sua_don_khong_tu_dong.sql"):
            await db.execute((MIG / ten).read_text(encoding="utf-8"))

        uy_quyen.xoa_dem()
        monkeypatch.setattr(settings, "erp_loai", loai)
        monkeypatch.setattr(settings, "single_sor_cutover_locked", False, raising=False)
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
        yield MoiTruong(cong, cid, oid, uid, items)
    finally:
        if pool:
            await pool.close()
        await admin.execute(f'DROP SCHEMA "{schema}" CASCADE')
        await admin.close()


async def _so_kho() -> list[tuple]:
    so = await db.fetch("SELECT ma, thay_doi, ly_do FROM kho_bien_dong ORDER BY id")
    return [(s["ma"], s["thay_doi"], s["ly_do"]) for s in so]


async def _loai_su_kien() -> list[str]:
    return [e["kind"] for e in await db.fetch("SELECT kind FROM events ORDER BY id")]


ARGS = dict(ma_don="DH-PG", ma_san_pham="SP-A", so_luong=3, ly_do="Khách lấy thêm 2")


@pytest.mark.parametrize("loai", ["tep", "odoo"])
def test_sua_don_erp_tren_postgres_that(monkeypatch, loai):
    """
    (Giữ tên cũ: `docs/architecture/v21/contracts.json` canh tên test không được mất.)

    Chế độ mặc định: duyệt đề xuất sửa = chuyển người xử lý tay (không adapter
    nào ngoài ERPNext sửa được Sales Order), và sổ kho PostgreSQL vẫn là sổ thật.
    """
    async def run():
        async with _csdl_tam(monkeypatch, loai) as mt:
            # CHECK 0070: CSDL tự chặn, kể cả câu SQL tay.
            with pytest.raises(asyncpg.CheckViolationError):
                await db.execute("INSERT INTO ai_uy_quyen(hanh_dong, muc) VALUES ('sua_don','tu_dong')")

            ok, _ = await kho.giu_hang(mt.items, "DH-PG")   # đúng đường lên đơn
            assert ok and await kho.lay("SP-A") == 9 and await kho.lay("SP-B") == 8

            dx1 = await thao_tac_don.de_xuat_sua_don(ARGS, mt.cid)
            dx2 = await thao_tac_don.de_xuat_sua_don(dict(ARGS, so_luong=4), mt.cid)
            assert dx1["da_de_xuat"] and dx2["da_de_xuat"] and dx1["de_xuat_id"] != dx2["de_xuat_id"]

            async with mt.trinh_khach(monkeypatch) as client:
                p1 = f"/api/ai-de-xuat/{dx1['de_xuat_id']}/duyet"
                await mt.thieu_quyen_hoac_ngoai_kenh_deu_403(client, p1)

                # Hai người bấm Duyệt cùng lúc: đúng MỘT lượt thi hành.
                r = await asyncio.gather(client.post(p1), client.post(p1))
                assert sorted(x.status_code for x in r) == [200, 409]
                kq = next(x.json() for x in r if x.status_code == 200)
                # Không có đường tự động ở chế độ này: việc về tay người, có lý do.
                assert kq["ok"] is False and kq["trang_thai"] == "cho_xu_ly_thu_cong", kq
                assert kq["ket_qua"]["can_xu_ly_thu_cong"] is True and kq["ket_qua"]["da_sua"] is False
                assert f"({loai})" in kq["loi"] and "không có đường sửa đơn tự động" in kq["loi"]
                assert (await client.post(p1)).status_code == 409
                # CHƯA có gì đổi: ERP, sổ đơn, kho.
                assert mt.cong.so_lan_ghi == 0
                don = await db.fetchrow("SELECT * FROM orders WHERE id=$1", mt.oid)
                assert [i["so_luong"] for i in don["items"]] == [1, 2] and don["tong_tien"] == 330000
                assert await kho.lay("SP-A") == 9
                assert (await _loai_su_kien()).count("ai.de_xuat.duyet") == 1
                assert "don.sua" not in await _loai_su_kien()

                # Nhân viên sửa tay: giữ thêm 2 SP-A qua đúng sổ `sua_don`, rồi ghi sổ đơn.
                ok, ly_do = await kho.dieu_chinh_theo_sua_don("DH-PG", {"SP-A": 2})
                assert ok, ly_do
                items_sau = [dict(mt.items[0], so_luong=3, thanh_tien=450000), mt.items[1]]
                await db.execute(
                    "UPDATE orders SET items=$2, tong_tien=630000, updated_at=now() WHERE id=$1",
                    mt.oid, items_sau)
                assert await kho.lay("SP-A") == 7          # 10 - 1 (lên đơn) - 2 (sửa)
                assert (await _so_kho())[-1] == ("SP-A", -2, "sua_don")

                # Đề xuất thứ hai được viết theo đơn CŨ: không thi hành, không thành việc tay.
                r2 = await client.post(f"/api/ai-de-xuat/{dx2['de_xuat_id']}/duyet")
                assert r2.status_code == 200 and r2.json()["trang_thai"] == "loi"
                assert "đề xuất mới" in r2.json()["loi"] and mt.cong.so_lan_ghi == 0

            luu = await db.fetchrow("SELECT * FROM ai_de_xuat WHERE id=$1", UUID(dx1["de_xuat_id"]))
            assert luu["trang_thai"] == "cho_xu_ly_thu_cong" and luu["duyet_boi"] == mt.uid
            ev = await _loai_su_kien()
            assert ev.count("ai.de_xuat.duyet") == 2 and ev.count("ai.de_xuat.thuc_hien") == 0

            # Huỷ đơn sau khi sửa: trả kho số RÒNG (3 SP-A, 2 SP-B), không phải số lúc lên đơn.
            kq_huy = await thao_tac_don.huy_don(mt.oid, actor="nv_duyet")
            assert kq_huy["da_tra_kho"] == 2 and "can_huy_tay" in kq_huy
            assert await kho.lay("SP-A") == 10 and await kho.lay("SP-B") == 10
            # Đơn đã trả kho thì sửa đơn không giữ thêm được.
            ok, ly_do = await kho.dieu_chinh_theo_sua_don("DH-PG", {"SP-A": 1})
            assert not ok and "đã trả hàng" in ly_do
    asyncio.run(run())


def test_sua_don_o_erpnext_bi_khoa_khong_ghi_erp_khong_ghi_kho_postgres(monkeypatch):
    """
    ERPNext là nguồn duy nhất: mọi mắt xích ghi `ton_kho` PostgreSQL của đường
    sửa đơn cũ bị khoá. Bị khoá thì phải (a) không để lại nửa việc nào — đặc
    biệt KHÔNG được ghi Sales Order rồi mới vấp chốt kho — và (b) nói ra.
    """
    async def run():
        async with _csdl_tam(monkeypatch, "erpnext") as mt:
            async def khong_doi_gi():
                assert mt.cong.so_lan_ghi == 0, "bị khoá mà Sales Order vẫn bị ghi"
                assert await kho.lay("SP-A") == 10 and await kho.lay("SP-B") == 10
                assert await _so_kho() == []
                don = await db.fetchrow("SELECT * FROM orders WHERE id=$1", mt.oid)
                assert don["trang_thai"] == "da_chot" and don["tong_tien"] == 330000
                assert [i["so_luong"] for i in don["items"]] == [1, 2]

            # Mắt xích 1 — giữ hàng lúc lên đơn.
            with pytest.raises(kho.LoiViPhamSingleSoRKhoLegacy) as loi:
                await kho.giu_hang(mt.items, "DH-PG")
            assert loi.value.thao_tac == "giu_hang" and loi.value.ma == 409
            assert loi.value.ma_loi == "SINGLE_SOR_LEGACY_PG_STOCK_WRITE_FORBIDDEN"
            # Mắt xích 2 — giữ thêm/trả bớt lúc sửa.
            with pytest.raises(kho.LoiViPhamSingleSoRKhoLegacy) as loi:
                await kho.dieu_chinh_theo_sua_don("DH-PG", {"SP-A": 2})
            assert loi.value.thao_tac == "dieu_chinh_theo_sua_don"
            await khong_doi_gi()

            # AI vẫn ghi được ĐỀ XUẤT (chỉ đọc sổ đơn + ERP) — việc tới tay người.
            dx1 = await thao_tac_don.de_xuat_sua_don(ARGS, mt.cid)
            assert dx1["da_de_xuat"] is True and dx1["da_sua"] is False

            async with mt.trinh_khach(monkeypatch) as client:
                p1 = f"/api/ai-de-xuat/{dx1['de_xuat_id']}/duyet"
                await mt.thieu_quyen_hoac_ngoai_kenh_deu_403(client, p1)

                r = await asyncio.gather(client.post(p1), client.post(p1))
                assert sorted(x.status_code for x in r) == [200, 409]
                kq = next(x.json() for x in r if x.status_code == 200)
                # Người duyệt THẤY là không sửa được, đề xuất không kẹt ở
                # "đang thực thi" và không báo "đã sửa". Kết cục là việc TAY có
                # lý do đọc được (trước đây là `loi` kèm tên lớp lỗi của chốt kho
                # — một ngõ cụt người duyệt không làm gì tiếp được). Các khẳng
                # định `khong_doi_gi` thì không được nới.
                assert kq["ok"] is False and kq["trang_thai"] == "cho_xu_ly_thu_cong", kq
                assert kq["ket_qua"]["ma_ly_do"] == "SINGLE_SOR_KHONG_TU_SUA_DON", kq
                assert "LoiViPham" not in kq["loi"], kq
                assert (await client.post(p1)).status_code == 409
                await khong_doi_gi()

            luu = await db.fetchrow("SELECT * FROM ai_de_xuat WHERE id=$1", UUID(dx1["de_xuat_id"]))
            assert luu["trang_thai"] == "cho_xu_ly_thu_cong" and luu["duyet_boi"] == mt.uid
            ev = await _loai_su_kien()
            assert "don.sua" not in ev and ev.count("ai.de_xuat.thuc_hien") == 0
            assert ev.count("ai.de_xuat.duyet") == 1

            # Mắt xích 3 — huỷ đơn (trả kho PostgreSQL) cũng khoá, đúng mã.
            with pytest.raises(thao_tac_don.LoiThaoTacDon) as loi_huy:
                await thao_tac_don.huy_don(mt.oid, actor="nv_duyet")
            assert loi_huy.value.ma == 409
            assert loi_huy.value.ma_loi == "B1_LEAN_LEGACY_CANCEL_BLOCKED"
            await khong_doi_gi()
            assert "order.cancel" not in await _loai_su_kien()
    asyncio.run(run())


def test_de_xuat_sua_don_b1_lean_bi_chan_dung_ma_truoc_khi_cham_erp(monkeypatch):
    """
    Đơn B1-Lean (`che_do_giao_dich = 'b1_lean'`): đề xuất sửa kiểu cũ bị chặn
    ngay đầu `thuc_hien` với mã riêng — trước mọi lời đọc/ghi ERP.
    """
    async def run():
        async with _csdl_tam(monkeypatch, "erpnext") as mt:
            await db.execute("UPDATE orders SET che_do_giao_dich='b1_lean' WHERE id=$1", mt.oid)
            mt.cong.doc_don_day_du = AsyncMock(side_effect=AssertionError("đã chặn mà vẫn đọc Sales Order"))
            dx = await thao_tac_don.de_xuat_sua_don(ARGS, mt.cid)
            assert dx["da_de_xuat"] is True
            async with mt.trinh_khach(monkeypatch) as client:
                kq = (await client.post(f"/api/ai-de-xuat/{dx['de_xuat_id']}/duyet")).json()
            assert kq["ok"] is False and kq["trang_thai"] == "loi", kq
            assert kq["ket_qua"]["ma_loi"] == "B1_LEAN_LEGACY_AI_PROPOSAL_BLOCKED"
            assert "B1-Lean" in kq["loi"]
            assert mt.cong.so_lan_ghi == 0 and await _so_kho() == []
            assert await kho.lay("SP-A") == 10
    asyncio.run(run())
