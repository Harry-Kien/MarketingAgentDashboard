"""
Chế độ ADAPTER (`ERP_LOAI=tep` + `ERP_DICH_DAY_DON=erpnext`) — hàng chờ đẩy đơn
trên Postgres thật.

NGUYÊN TẮC CANH Ở ĐÂY
---------------------
Kho của hệ thống là chính; ERPNext chỉ NHẬN. Nên ERPNext hỏng kiểu gì — chậm,
từ chối, sai cấu hình, tắt hẳn — thì ĐƠN VẪN NGUYÊN: `trang_thai` không đổi,
không huỷ, không trả hàng về kho. Và NGƯỜI phải biết: việc cho người, mục sức
khoẻ, nhật ký.

Máy trạng thái cũ (`da_chot → cho_dong_bo → da_huy/cho_duyet`) là của chế độ
ERP-là-sổ-cái; adapter không được rơi vào nó. Hàng chờ nằm ở MỘT cột riêng
(`orders.erp_day_trang_thai`, migration 0086), tách khỏi trạng thái đơn.

ERPNext ở đây là lớp GIẢ trong test (không mạng, không ERPNext thật): thứ được
chứng minh là hàng chờ và nơi gọi, KHÔNG phải ERPNext thật nhận đúng payload.
"""
from __future__ import annotations

import asyncio
import os
import sys
import uuid
from contextlib import asynccontextmanager
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("GCP_PROJECT_ID", "test")

from agent import db  # noqa: E402
from agent.config import settings  # noqa: E402
from agent.erp.hop_dong import KetQuaDon, LoiERP  # noqa: E402
from tests.integration.ai.test_nghiem_thu_saas import _quan_tri_vao, _sql  # noqa: E402
from tests.integration.commerce.test_bug17_04_huy_don_van_don_ton_kho import _mo_pool  # noqa: E402

SDT = "0909123456"


# ------------------------------------------------------------------ dụng cụ

def _adapter(monkeypatch, *, ghi_don: bool = True) -> None:
    monkeypatch.setattr(settings, "erp_loai", "tep")
    monkeypatch.setattr(settings, "erp_dich_day_don", "erpnext")
    monkeypatch.setattr(settings, "single_sor_cutover_locked", False)
    monkeypatch.setattr(settings, "erp_ghi_don", ghi_don)


def _tep_thuan(monkeypatch) -> None:
    monkeypatch.setattr(settings, "erp_loai", "tep")
    monkeypatch.setattr(settings, "erp_dich_day_don", "")
    monkeypatch.setattr(settings, "single_sor_cutover_locked", False)
    monkeypatch.setattr(settings, "erp_ghi_don", False)


@asynccontextmanager
async def _csdl(dsn: str):
    from scripts.setup.dung_csdl_kiem_thu import dung

    await dung(dsn)
    pool = await _mo_pool(dsn)
    try:
        yield
    finally:
        await pool.close()
        db._pool = None


async def _them_don(trang_thai: str = "da_chot", *, ma_sp: str = "SP-AD", **cot) -> tuple[uuid.UUID, str]:
    """Đơn luồng cũ tối thiểu, CHƯA vào hàng chờ (`erp_day_trang_thai` NULL như mọi đơn cũ)."""
    oid = uuid.uuid4()
    ma_don = f"AD-{oid.hex[:8].upper()}"
    items = [{"ma": ma_sp, "ten": "Serum", "don_gia": 150000, "so_luong": 2, "thanh_tien": 300000}]
    await db.execute(
        "INSERT INTO orders (id, ma_don, channel, khach_ten, khach_sdt, khach_dia_chi, "
        "items, tong_tien, trang_thai) "
        "VALUES ($1, $2, 'webchat', 'Chị Lan', $3, '12 Lê Lợi, Quận 1', $4::jsonb, 300000, $5)",
        oid, ma_don, SDT, items, trang_thai,
    )
    for k, v in cot.items():
        await db.execute(f"UPDATE orders SET {k} = $2 WHERE id = $1", oid, v)
    return oid, ma_don


async def _gia_tri(sql: str, *args):
    """Một giá trị đơn. `agent.db` cố ý không có `fetchval`; đi thẳng qua pool."""
    return await db.pool().fetchval(sql, *args)


async def _don(oid) -> dict:
    return dict(await db.fetchrow("SELECT * FROM orders WHERE id = $1", oid))


async def _viec(ma_don: str) -> list[dict]:
    rows = await db.fetch(
        "SELECT tieu_de, mo_ta, khoa_chong_trung FROM cong_viec "
        "WHERE nguon = 'don_hang' AND (tieu_de LIKE '%' || $1 || '%' OR mo_ta LIKE '%' || $1 || '%') "
        "ORDER BY tao_luc", ma_don)
    return [dict(r) for r in rows]


async def _so_su_kien(loai: str) -> int:
    return int(await _gia_tri("SELECT count(*) FROM events WHERE kind = $1", loai))


async def _xep(oid, ma_don: str):
    from agent.erp import day_don

    return await day_don.day_don_da_luu(
        oid, ma_don=ma_don, khach_ten="Chị Lan", khach_sdt=SDT,
        khach_dia_chi="12 Lê Lợi, Quận 1",
        items=[{"ma": "SP-AD", "so_luong": 2, "don_gia": 150000}],
    )


class ErpNextGia:
    """
    ERPNext giả, đủ hợp đồng `NguonGhiERP`. `kich_ban[mã đơn]` quyết định nó
    đáp gì: "ok" | "tu_choi" | "mat_mang" | "nhap" (tạo được, chưa submit).
    """

    ten = "erpnext_gia"

    def __init__(self, kich_ban: dict[str, str] | None = None, *, tre: float = 0.0, luc_tao=None):
        self.kich_ban = kich_ban or {}
        self.tre = tre
        self.luc_tao = luc_tao           # coroutine chạy GIỮA lời gọi ERP — dựng race
        self.da_tao: list[str] = []
        self.da_tim: list[str] = []
        self.da_dong = 0

    async def tim_don(self, khoa: str):
        self.da_tim.append(khoa)
        return None

    async def bao_dam_khach(self, ten: str, sdt: str, dia_chi: str) -> str:
        return "KH-GIA-1"

    async def an_danh_khach(self, sdt: str) -> int:
        return 0

    async def trang_thai_giao(self, erp_ma_don: str):
        return None

    async def tao_don(self, khoa, khach_id, dong, ghi_chu=""):
        self.da_tao.append(khoa)
        if self.tre:
            await asyncio.sleep(self.tre)
        if self.luc_tao is not None:
            await self.luc_tao(khoa)
        kieu = self.kich_ban.get(khoa, "ok")
        if kieu == "mat_mang":
            raise LoiERP("ERPNext giả: mất kết nối")
        if kieu == "tu_choi":
            return KetQuaDon(thanh_cong=False, ly_do="Item SP-AD not found")
        if kieu == "nhap":
            return KetQuaDon(thanh_cong=True, erp_ma_don=f"SO-{khoa}",
                             ly_do="đơn đã tạo nhưng CHƯA submit — kho chưa giữ chỗ")
        return KetQuaDon(thanh_cong=True, erp_ma_don=f"SO-{khoa}")


def _cam_dung_nguon(monkeypatch) -> list[str]:
    """Mọi lối dựng nguồn ERP đều ghi lại — để khẳng định «không gọi ERP nội tuyến»."""
    from agent.erp import nha_may

    goi: list[str] = []

    def cam(ten):
        def _f():
            goi.append(ten)
            raise AssertionError(f"không được dựng nguồn ERP ở đây ({ten})")
        return _f

    monkeypatch.setattr(nha_may, "tao_nguon_ghi", cam("tao_nguon_ghi"))
    monkeypatch.setattr(nha_may, "tao_nguon", cam("tao_nguon"))
    return goi


# ====================================================================== 1. lược đồ

def test_migration_0086_them_cot_hang_cho_va_khong_tu_xep_hang_don_cu(csdl_kiem_thu):
    import asyncpg

    async def kich_ban():
        async with _csdl(csdl_kiem_thu):
            oid, _ = await _them_don("da_chot")
            # NULL = không thuộc hàng chờ. Bật adapter mà hệ thống tự tạo hàng loạt
            # Sales Order lịch sử bên ERPNext là việc không đảo lại được.
            assert (await _don(oid))["erp_day_trang_thai"] is None
            for hop_le in ("cho_day", "da_day", "khong_nhan", None):
                await db.execute("UPDATE orders SET erp_day_trang_thai=$2 WHERE id=$1", oid, hop_le)
            with pytest.raises(asyncpg.CheckViolationError):
                await db.execute("UPDATE orders SET erp_day_trang_thai='cho_dong_bo' WHERE id=$1", oid)
            chi_muc = await _gia_tri(
                "SELECT indexdef FROM pg_indexes WHERE tablename='orders' "
                "AND indexdef LIKE '%erp_day_trang_thai%' AND indexdef LIKE '%cho_day%'")
            assert chi_muc and "WHERE" in chi_muc, "hàng chờ cần chỉ mục BỘ PHẬN, không quét cả bảng đơn"

    asyncio.run(kich_ban())


# ====================================================================== 2. xếp hàng

def test_chot_don_o_adapter_chi_xep_hang_khong_goi_erp_noi_tuyen(csdl_kiem_thu, monkeypatch):
    async def kich_ban():
        async with _csdl(csdl_kiem_thu):
            goi = _cam_dung_nguon(monkeypatch)

            # (a) adapter + công tắc bật: xếp hàng, đơn vẫn `da_chot`.
            _adapter(monkeypatch, ghi_don=True)
            oid, ma = await _them_don("da_chot")
            kq = await _xep(oid, ma)
            assert kq.ket_cuc == "xep_hang" and kq.duoc_noi_da_chot is True
            d = await _don(oid)
            assert d["erp_day_trang_thai"] == "cho_day" and d["trang_thai"] == "da_chot"
            assert d["erp_ma_don"] is None and int(d["erp_so_lan_thu"]) == 0
            assert goi == [], "chốt đơn ở adapter KHÔNG được chờ ERPNext"

            # (b) gọi lại (bấm đôi, thử lại): vẫn một dòng trong hàng, không lỗi.
            assert (await _xep(oid, ma)).ket_cuc == "xep_hang"

            # (c) đơn CHƯA chốt (chờ duyệt) không được vào hàng chờ.
            oid_cd, ma_cd = await _them_don("cho_duyet")
            kq_cd = await _xep(oid_cd, ma_cd)
            assert kq_cd.ket_cuc != "xep_hang"
            assert (await _don(oid_cd))["erp_day_trang_thai"] is None

            # (d) công tắc tạm dừng: `tat` như cũ, không xếp hàng.
            _adapter(monkeypatch, ghi_don=False)
            oid2, ma2 = await _them_don("da_chot")
            assert (await _xep(oid2, ma2)).ket_cuc == "tat"
            assert (await _don(oid2))["erp_day_trang_thai"] is None

            # (e) CHIỀU NGƯỢC — tep thuần: không cột nào của hàng chờ bị đụng.
            _tep_thuan(monkeypatch)
            oid3, ma3 = await _them_don("da_chot")
            assert (await _xep(oid3, ma3)).ket_cuc == "tat"
            d3 = await _don(oid3)
            assert d3["erp_day_trang_thai"] is None and d3["trang_thai"] == "da_chot"
            assert goi == []

    asyncio.run(kich_ban())


# ====================================================================== 3. bộ đẩy: ba kết cục

def test_bo_day_ba_ket_cuc_khong_bao_gio_doi_trang_thai_don(csdl_kiem_thu, monkeypatch):
    from agent import canh_gac
    from agent.erp import bo_day_don, hang_cho_day

    monkeypatch.setattr(canh_gac, "bao_nhan_vien_nen", lambda *a, **k: None)

    async def kich_ban():
        async with _csdl(csdl_kiem_thu):
            _adapter(monkeypatch)
            await db.execute("INSERT INTO ton_kho (ma, so_luong) VALUES ('SP-AD', 40)")
            don = {}
            for ten in ("ok", "nhap", "tu_choi", "mat_mang"):
                oid, ma = await _them_don("da_chot")
                assert (await _xep(oid, ma)).ket_cuc == "xep_hang"
                don[ten] = (oid, ma)
            erp = ErpNextGia({ma: ten for ten, (_, ma) in don.items()})
            so_bien_dong = await _gia_tri("SELECT count(*) FROM kho_bien_dong")

            dem = await bo_day_don.quet_hang_cho(erp)
            assert dem["da_xet"] == 4 and dem["da_day"] == 2
            assert dem["khong_nhan"] == 1 and dem["cho_lai"] == 1

            # xong → mã Sales Order + `da_day`.
            d_ok = await _don(don["ok"][0])
            assert d_ok["erp_day_trang_thai"] == "da_day"
            assert d_ok["erp_ma_don"] == f"SO-{don['ok'][1]}" and d_ok["erp_dong_bo_luc"] is not None
            assert await _viec(don["ok"][1]) == []

            # xong nhưng ERPNext còn giữ bản NHÁP → vẫn `da_day`, kèm việc submit tay.
            d_nhap = await _don(don["nhap"][0])
            assert d_nhap["erp_day_trang_thai"] == "da_day" and d_nhap["erp_ma_don"]
            (v_nhap,) = await _viec(don["nhap"][1])
            assert "Submit tay" in v_nhap["tieu_de"]

            # tu_choi → `khong_nhan` + lý do + VIỆC cho người. KHÔNG huỷ, KHÔNG trả kho.
            d_tc = await _don(don["tu_choi"][0])
            assert d_tc["erp_day_trang_thai"] == "khong_nhan"
            assert "not found" in d_tc["erp_loi"] and d_tc["erp_ma_don"] is None
            (v_tc,) = await _viec(don["tu_choi"][1])
            assert "ERPNext" in v_tc["tieu_de"] and don["tu_choi"][1] in v_tc["tieu_de"]
            # Ca hay gặp nhất là thiếu mã hàng bên ERPNext — việc phải nói đúng điều đó.
            assert "item_code" in v_tc["mo_ta"] and "SP-AD" in v_tc["mo_ta"]
            assert "Đẩy lại" in v_tc["mo_ta"]

            # cho_lai → vẫn trong hàng, đếm lần thử, hẹn giờ thử lại; CHƯA có việc.
            d_mm = await _don(don["mat_mang"][0])
            assert d_mm["erp_day_trang_thai"] == "cho_day" and int(d_mm["erp_so_lan_thu"]) == 1
            assert "mất kết nối" in d_mm["erp_loi"] and d_mm["erp_day_thu_lai_luc"] is not None
            assert d_mm["erp_day_khoa_boi"] is None, "khoá nhận việc phải được nhả"
            assert await _viec(don["mat_mang"][1]) == []

            # Điều quan trọng nhất: KHÔNG đơn nào đổi trạng thái, kho không nhúc nhích.
            for oid, _ in don.values():
                assert (await _don(oid))["trang_thai"] == "da_chot"
            assert await _gia_tri("SELECT so_luong FROM ton_kho WHERE ma='SP-AD'") == 40
            assert await _gia_tri("SELECT count(*) FROM kho_bien_dong") == so_bien_dong

            # Lùi dần: quét lại NGAY thì đơn mất mạng chưa tới lượt — ERPNext đang ốm
            # mà đập mỗi phút là làm nó ốm thêm.
            so_goi = len(erp.da_tao)
            dem2 = await bo_day_don.quet_hang_cho(erp)
            assert dem2["da_xet"] == 0 and len(erp.da_tao) == so_goi

            # Quá số lần → bỏ cuộc CÓ TIẾNG: `khong_nhan` + việc + sự kiện. Đơn vẫn nguyên.
            await db.execute(
                "UPDATE orders SET erp_so_lan_thu=$2, erp_day_thu_lai_luc=now() - interval '1 second' "
                "WHERE id=$1", don["mat_mang"][0], hang_cho_day.SO_LAN_TOI_DA - 1)
            truoc = await _so_su_kien("erp.don_khong_nhan")
            dem3 = await bo_day_don.quet_hang_cho(erp)
            assert dem3["da_xet"] == 1 and dem3["khong_nhan"] == 1
            d_mm = await _don(don["mat_mang"][0])
            assert d_mm["erp_day_trang_thai"] == "khong_nhan" and d_mm["trang_thai"] == "da_chot"
            assert int(d_mm["erp_so_lan_thu"]) == hang_cho_day.SO_LAN_TOI_DA
            (v_mm,) = await _viec(don["mat_mang"][1])
            assert "po_no" in v_mm["mo_ta"], "không biết ERPNext đã ghi chưa — việc phải bảo người TRA trước"
            assert await _so_su_kien("erp.don_khong_nhan") == truoc + 1
            assert await _gia_tri("SELECT so_luong FROM ton_kho WHERE ma='SP-AD'") == 40

    asyncio.run(kich_ban())


def test_van_don_tao_truoc_khi_erpnext_nhan_don_van_duoc_dong_bo_sau(csdl_kiem_thu, monkeypatch):
    # ERPNext ốm không được chặn việc giao hàng, nên đơn có thể đã có mã vận
    # đơn trong lúc còn chờ đẩy. Tầng vận chuyển chỉ bật «cần đồng bộ mã vận
    # đơn» khi đơn ĐÃ có Sales Order — không vá ở đây thì mã vận đơn ấy đứng ở
    # `not_required` mãi và không bao giờ sang ERPNext, không lỗi nào báo.
    from agent.erp import bo_day_don

    async def kich_ban():
        async with _csdl(csdl_kiem_thu):
            _adapter(monkeypatch)
            co_vd, ma_co = await _them_don("da_chot")
            khong_vd, ma_khong = await _them_don("da_chot")
            for oid, ma in ((co_vd, ma_co), (khong_vd, ma_khong)):
                assert (await _xep(oid, ma)).ket_cuc == "xep_hang"
            await db.execute(
                "UPDATE orders SET ma_van_don='GHN-TRUOC-1', don_vi_van_chuyen='ghn' WHERE id=$1",
                co_vd)
            assert (await _don(co_vd))["erp_van_chuyen_trang_thai"] == "not_required"

            dem = await bo_day_don.quet_hang_cho(ErpNextGia({ma_co: "ok", ma_khong: "ok"}))
            assert dem["da_day"] == 2

            d = await _don(co_vd)
            assert d["erp_day_trang_thai"] == "da_day" and d["erp_ma_don"]
            assert d["erp_van_chuyen_trang_thai"] == "pending"
            assert d["erp_van_chuyen_thu_lai_luc"] is not None
            # Đơn chưa có vận đơn thì không có gì để đồng bộ.
            assert (await _don(khong_vd))["erp_van_chuyen_trang_thai"] == "not_required"

    asyncio.run(kich_ban())


# ====================================================================== 4. huỷ đơn

def test_don_da_huy_thi_roi_hang_cho_va_huy_giua_chung_thi_sinh_viec(csdl_kiem_thu, monkeypatch):
    from agent import canh_gac
    from agent.commerce import thao_tac_don
    from agent.erp import bo_day_don

    monkeypatch.setattr(canh_gac, "bao_nhan_vien_nen", lambda *a, **k: None)

    async def kich_ban():
        async with _csdl(csdl_kiem_thu):
            _adapter(monkeypatch)

            # (a) Người huỷ đơn còn chờ đẩy, CHƯA thử lần nào → gỡ khỏi hàng chờ ngay,
            #     không nhắc gì về ERPNext (ERPNext chắc chắn chưa có đơn này).
            oid_a, ma_a = await _them_don("da_chot")
            await _xep(oid_a, ma_a)
            kq_a = await thao_tac_don.huy_don(oid_a, actor="kiemthu")
            assert kq_a["ok"] is True and "can_huy_tay" not in kq_a
            d_a = await _don(oid_a)
            assert d_a["trang_thai"] == "da_huy" and d_a["erp_day_trang_thai"] is None

            # (b) Đã thử ít nhất một lần mà chưa biết kết quả → ERPNext CÓ THỂ đã có
            #     Sales Order: phải nhắc người tra theo po_no.
            oid_b, ma_b = await _them_don("da_chot")
            await _xep(oid_b, ma_b)
            await db.execute("UPDATE orders SET erp_so_lan_thu=2 WHERE id=$1", oid_b)
            kq_b = await thao_tac_don.huy_don(oid_b, actor="kiemthu")
            assert "ERP" in kq_b["can_huy_tay"] and ma_b in kq_b["can_huy_tay"]
            assert (await _don(oid_b))["erp_day_trang_thai"] is None
            assert any("po_no" in v["mo_ta"] for v in await _viec(ma_b))

            # (c) Đơn bị huỷ bằng đường KHÁC `huy_don` (không gỡ hàng chờ): bộ đẩy tự
            #     bỏ ra, không đẩy một đơn đã huỷ sang ERPNext.
            oid_c, ma_c = await _them_don("da_chot")
            await _xep(oid_c, ma_c)
            await db.execute("UPDATE orders SET trang_thai='da_huy' WHERE id=$1", oid_c)
            # (d) Đơn bị huỷ ĐÚNG lúc đang đẩy, và ERPNext đã nhận.
            oid_d, ma_d = await _them_don("da_chot")
            await _xep(oid_d, ma_d)

            async def huy_giua_chung(khoa):
                if khoa == ma_d:
                    await thao_tac_don.huy_don(oid_d, actor="kiemthu")

            erp = ErpNextGia(luc_tao=huy_giua_chung)
            dem = await bo_day_don.quet_hang_cho(erp)
            assert ma_c not in erp.da_tao and ma_c not in erp.da_tim
            assert dem["bo_vi_huy"] == 1
            assert (await _don(oid_c))["erp_day_trang_thai"] is None

            d_d = await _don(oid_d)
            assert d_d["trang_thai"] == "da_huy", "bộ đẩy không được làm đơn đã huỷ sống lại"
            assert d_d["erp_ma_don"] == f"SO-{ma_d}", "mã ERP là SỰ THẬT — người huỷ tay cần biết mã nào"
            assert d_d["erp_day_trang_thai"] == "da_day"
            assert any("Huỷ tay đơn ERP" in v["tieu_de"] for v in await _viec(ma_d))

            # (e) Đơn ĐÃ đẩy xong rồi mới huỷ → lời nhắc huỷ Sales Order sẵn có.
            oid_e, ma_e = await _them_don("da_chot")
            await _xep(oid_e, ma_e)
            await bo_day_don.quet_hang_cho(ErpNextGia())
            kq_e = await thao_tac_don.huy_don(oid_e, actor="kiemthu")
            assert f"SO-{ma_e}" in kq_e["can_huy_tay"]
            assert (await _don(oid_e))["erp_day_trang_thai"] == "da_day"

    asyncio.run(kich_ban())


def test_huy_don_erpnext_khong_nhan_chi_nhac_tra_khi_khong_biet_ket_qua(csdl_kiem_thu, monkeypatch):
    # Hai kiểu `khong_nhan` khác hẳn nhau lúc huỷ:
    #   * ERPNext TỪ CHỐI — nó đã trả lời «không», và lưới tra po_no chạy ngay
    #     trước đó không thấy đơn: bên ấy không có gì để huỷ;
    #   * thử ĐỦ SỐ LẦN mà không tới nơi — không ai biết lần nào đã lọt. Huỷ
    #     im ở đây là để lại một Sales Order sống cho đơn đã huỷ.
    from agent import canh_gac
    from agent.commerce import thao_tac_don
    from agent.erp import hang_cho_day

    monkeypatch.setattr(canh_gac, "bao_nhan_vien_nen", lambda *a, **k: None)

    async def kich_ban():
        async with _csdl(csdl_kiem_thu):
            _adapter(monkeypatch)
            oid_tc, ma_tc = await _them_don(
                "da_chot", erp_day_trang_thai="khong_nhan", erp_so_lan_thu=1)
            kq_tc = await thao_tac_don.huy_don(oid_tc, actor="kiemthu")
            assert kq_tc["ok"] is True and "can_huy_tay" not in kq_tc

            oid_ql, ma_ql = await _them_don(
                "da_chot", erp_day_trang_thai="khong_nhan",
                erp_so_lan_thu=hang_cho_day.SO_LAN_TOI_DA)
            kq_ql = await thao_tac_don.huy_don(oid_ql, actor="kiemthu")
            assert "ERP" in kq_ql["can_huy_tay"] and ma_ql in kq_ql["can_huy_tay"]
            assert any("po_no" in v["mo_ta"] and "huỷ" in v["tieu_de"].lower()
                       for v in await _viec(ma_ql))
            # Dấu «ERPNext không nhận» là lịch sử của đơn — huỷ không xoá nó.
            d = await _don(oid_ql)
            assert d["trang_thai"] == "da_huy" and d["erp_day_trang_thai"] == "khong_nhan"

    asyncio.run(kich_ban())


# ====================================================================== 5. hai tiến trình

def test_hai_bo_day_chay_cung_luc_khong_day_trung_mot_don(csdl_kiem_thu, monkeypatch):
    from agent.erp import bo_day_don

    async def kich_ban():
        async with _csdl(csdl_kiem_thu):
            _adapter(monkeypatch)
            ma_ds = []
            for _ in range(5):
                oid, ma = await _them_don("da_chot")
                await _xep(oid, ma)
                ma_ds.append(ma)
            erp = ErpNextGia(tre=0.05)
            a, b = await asyncio.gather(bo_day_don.quet_hang_cho(erp), bo_day_don.quet_hang_cho(erp))
            assert sorted(erp.da_tao) == sorted(ma_ds), "mỗi đơn đúng MỘT Sales Order"
            assert a["da_day"] + b["da_day"] == 5
            assert await _gia_tri(
                "SELECT count(*) FROM orders WHERE erp_day_trang_thai='da_day'") == 5

    asyncio.run(kich_ban())


# ====================================================================== 6. tạm dừng / sai cấu hình

def test_tam_dung_va_sai_cau_hinh_khong_dot_luot_thu_cua_don(csdl_kiem_thu, monkeypatch):
    from agent.erp import bo_day_don, nha_may

    async def kich_ban():
        async with _csdl(csdl_kiem_thu):
            _adapter(monkeypatch)
            oid, ma = await _them_don("da_chot")
            await _xep(oid, ma)

            # Công tắc tạm dừng: không nhận việc nào, đơn ở nguyên trong hàng.
            _adapter(monkeypatch, ghi_don=False)
            erp = ErpNextGia()
            dem = await bo_day_don.quet_hang_cho(erp)
            assert dem["da_xet"] == 0 and erp.da_tao == []

            # Thiếu URL/khoá ERPNext là lỗi của CẤU HÌNH, không phải của từng đơn:
            # không đơn nào bị trừ lượt thử, và chuyện ấy phải vào nhật ký.
            _adapter(monkeypatch, ghi_don=True)

            async def khong_dong_bo():
                return None

            def thieu():
                raise ValueError("Thiếu ERPNEXT_URL")

            monkeypatch.setattr(nha_may, "dong_bo_ghi_neu_can", khong_dong_bo)
            monkeypatch.setattr(nha_may, "tao_nguon_ghi", thieu)
            truoc = await _so_su_kien("erp.hang_cho_day_loi")
            # Sổ «đã báo lỗi này rồi» sống theo tiến trình; xoá để test không phụ
            # thuộc việc test khác đã báo cùng câu lỗi trong 30 phút vừa rồi.
            bo_day_don._LOI_DA_BAO.clear()
            dem2 = await bo_day_don.quet_hang_cho()
            assert dem2["da_xet"] == 0 and "ERPNEXT_URL" in dem2["loi"]
            d = await _don(oid)
            assert d["erp_day_trang_thai"] == "cho_day" and int(d["erp_so_lan_thu"]) == 0
            assert d["trang_thai"] == "da_chot"
            assert await _so_su_kien("erp.hang_cho_day_loi") == truoc + 1

    asyncio.run(kich_ban())


# ====================================================================== 7. vòng nền

class _DungVong(Exception):
    """Vòng nền chạy mãi; test cắt nó ở lần ngủ cuối nhịp."""


def test_vong_nen_o_adapter_chay_bo_day_va_van_don_khong_chay_may_trang_thai_cu(
        csdl_kiem_thu, monkeypatch):
    from agent.erp import bo_day_don, dong_bo_van_don, vong_dong_bo

    async def kich_ban():
        async with _csdl(csdl_kiem_thu):
            _adapter(monkeypatch)
            da_chay: list[str] = []

            async def bo_day(*a, **k):
                da_chay.append("bo_day")
                return {"da_xet": 0}

            async def van_don(*a, **k):
                da_chay.append("van_don")
                return {"da_xet": 0}

            async def cam(*a, **k):
                raise AssertionError("adapter không được chạy máy trạng thái cũ / đối soát tồn với ERP")

            monkeypatch.setattr(bo_day_don, "quet_hang_cho", bo_day)
            monkeypatch.setattr(dong_bo_van_don, "quet_dong_bo_van_don", van_don)
            monkeypatch.setattr(vong_dong_bo, "quet_mot_luot", cam)
            monkeypatch.setattr(vong_dong_bo, "doi_soat_ton_kho", cam)
            monkeypatch.setattr(vong_dong_bo, "keo_trang_thai_giao", cam)

            ngu_that = asyncio.sleep

            async def ngu(giay, *a, **k):
                if giay == vong_dong_bo.MOI_GIAY:
                    raise _DungVong
                return await ngu_that(giay, *a, **k)

            monkeypatch.setattr(vong_dong_bo.asyncio, "sleep", ngu)
            with pytest.raises(_DungVong):
                await vong_dong_bo.vong_dong_bo_loop()
            assert da_chay == ["bo_day", "van_don"]
            assert await _so_su_kien("erp.vong_dong_bo_loi") == 0

            # Công tắc tạm dừng thì vòng đứng yên — không gọi ERPNext.
            da_chay.clear()
            _adapter(monkeypatch, ghi_don=False)
            with pytest.raises(_DungVong):
                await vong_dong_bo.vong_dong_bo_loop()
            assert da_chay == []

    asyncio.run(kich_ban())


# ====================================================================== 8. sức khoẻ + sẵn sàng

def test_suc_khoe_va_san_sang_dem_don_erpnext_khong_nhan(csdl_kiem_thu, monkeypatch):
    from agent import suc_khoe
    from scripts.maintenance import san_sang

    async def kich_ban():
        async with _csdl(csdl_kiem_thu):
            _adapter(monkeypatch)

            async def khong_mo_lai():
                return None

            monkeypatch.setattr(db, "init_db", khong_mo_lai)

            sach = await suc_khoe._kiem_don_ket_erp()
            assert sach["trang_thai"] == suc_khoe.TOT, sach
            assert (await san_sang.kiem_che_do_erp())["muc"] == san_sang.DU

            oid, ma = await _them_don("da_chot", erp_day_trang_thai="khong_nhan",
                                      erp_loi="Item SP-AD not found")
            m = await suc_khoe._kiem_don_ket_erp()
            assert m["trang_thai"] == suc_khoe.CANH_BAO, m
            assert "1 đơn" in m["ghi_chu"] and "ERPNext không nhận" in m["ghi_chu"]

            ss = await san_sang.kiem_che_do_erp()
            assert ss["muc"] == san_sang.CANH_BAO and "1 đơn" in ss["ghi"] and ma in ss["ghi"]
            assert ss["sua"], "cảnh báo mà không nói làm gì tiếp là cảnh báo bỏ đó"

            # Đơn chờ đẩy QUÁ LÂU cũng phải lộ ra (ERPNext tắt, bộ đẩy không chạy…).
            await db.execute("UPDATE orders SET erp_day_trang_thai='da_day' WHERE id=$1", oid)
            oid2, _ = await _them_don("da_chot", erp_day_trang_thai="cho_day")
            assert (await suc_khoe._kiem_don_ket_erp())["trang_thai"] == suc_khoe.TOT, \
                "đơn vừa xếp hàng chưa phải sự cố"
            await db.execute(
                "UPDATE orders SET created_at = now() - interval '3 hours' WHERE id=$1", oid2)
            m2 = await suc_khoe._kiem_don_ket_erp()
            assert m2["trang_thai"] == suc_khoe.CANH_BAO and "chờ đẩy" in m2["ghi_chu"]

            # CHIỀU NGƯỢC: tep thuần không đếm, không vàng oan vì cột của chế độ khác.
            _tep_thuan(monkeypatch)
            assert (await suc_khoe._kiem_don_ket_erp())["trang_thai"] == suc_khoe.TOT

    asyncio.run(kich_ban())


# ====================================================================== 9. API + màn Đơn hàng

def _them_don_app(app, trang_thai: str = "da_chot", **cot) -> tuple[str, str]:
    async def tao():
        oid, ma = await _them_don(trang_thai, **cot)
        return str(oid), ma
    return _sql(app, tao)


def _dong(app, oid: str) -> dict:
    async def doc():
        return await _don(uuid.UUID(oid))
    return _sql(app, doc)


def test_api_day_lai_chi_cho_don_erpnext_khong_nhan(app_that, monkeypatch):
    _adapter(monkeypatch)
    qt = _quan_tri_vao(app_that)

    oid, ma = _them_don_app(app_that, erp_day_trang_thai="khong_nhan", erp_so_lan_thu=8,
                            erp_loi="Item SP-AD not found")
    # API đơn phải trả cột hàng chờ — màn chi tiết đọc nó để vẽ nút «Đẩy lại».
    assert qt.get(f"/api/orders/{oid}").json()["erp_day_trang_thai"] == "khong_nhan"
    ds = qt.get("/api/orders").json()
    assert next(o for o in ds if o["id"] == oid)["erp_day_trang_thai"] == "khong_nhan"

    r = qt.post(f"/api/orders/{oid}/erp-day-lai")
    assert r.status_code == 200, r.text
    assert r.json()["erp_day_trang_thai"] == "cho_day" and r.json()["ma_don"] == ma
    d = _dong(app_that, oid)
    assert d["erp_day_trang_thai"] == "cho_day" and int(d["erp_so_lan_thu"]) == 0
    assert d["erp_loi"] is None and d["trang_thai"] == "da_chot"
    assert int(d["erp_day_lan_tay"]) == 1

    async def su_kien():
        return await _so_su_kien("erp.don_day_lai_thu_cong")
    assert _sql(app_that, su_kien) == 1, "ai bấm đẩy lại phải có dấu vết"

    # Bấm lần hai khi đơn đang chờ: 409, không đặt lại bộ đếm của một lượt đang chạy.
    r2 = qt.post(f"/api/orders/{oid}/erp-day-lai")
    assert r2.status_code == 409 and r2.json()["detail"]["ma_loi"] == "ERP_DAY_LAI_SAI_TRANG_THAI"

    # Đã có Sales Order / đã huỷ / chưa từng vào hàng chờ → 409.
    for cot in (
        {"erp_day_trang_thai": "da_day", "erp_ma_don": "SO-X1"},
        {"erp_day_trang_thai": "khong_nhan", "trang_thai": "da_huy"},
        {},
    ):
        tt = cot.pop("trang_thai", "da_chot")
        o2, _ = _them_don_app(app_that, tt, **cot)
        rr = qt.post(f"/api/orders/{o2}/erp-day-lai")
        assert rr.status_code == 409, (cot, rr.text)
        assert rr.json()["detail"]["ma_loi"] == "ERP_DAY_LAI_SAI_TRANG_THAI"

    assert qt.post(f"/api/orders/{uuid.uuid4()}/erp-day-lai").status_code == 404

    # Ngoài adapter: 409 có mã lỗi rõ, đơn không bị đụng.
    o3, _ = _them_don_app(app_that, erp_day_trang_thai="khong_nhan")
    _tep_thuan(monkeypatch)
    r3 = qt.post(f"/api/orders/{o3}/erp-day-lai")
    assert r3.status_code == 409 and r3.json()["detail"]["ma_loi"] == "ERP_ADAPTER_REQUIRED"
    assert _dong(app_that, o3)["erp_day_trang_thai"] == "khong_nhan"


def test_api_day_lai_can_quyen_duyet_don(app_that, monkeypatch):
    import agent.main as main
    from agent.api import routes
    from scripts.reporting.sinh_bang_yeu_cau import _route_quyen
    from tests.conftest import nguoi_thu

    assert _route_quyen()[("POST", "/api/orders/{order_id}/erp-day-lai")] == "`don.duyet`"

    _adapter(monkeypatch)
    oid, _ = _them_don_app(app_that, erp_day_trang_thai="khong_nhan")
    # Có quyền sửa đơn nhưng KHÔNG có quyền duyệt: không được tạo chứng từ bên ERPNext.
    # Phiên THẬT (lớp chặn «chưa đăng nhập» đứng trước mọi dependency), còn
    # quyền thì ghi đè ở điểm ghi đè duy nhất của `can_quyen`.
    qt = _quan_tri_vao(app_that)
    main.app.dependency_overrides[routes.nguoi_da_dang_nhap] = lambda: nguoi_thu("don.doc", "don.sua")
    try:
        r = qt.post(f"/api/orders/{oid}/erp-day-lai")
        assert r.status_code == 403, r.text
    finally:
        main.app.dependency_overrides.pop(routes.nguoi_da_dang_nhap, None)
    assert _dong(app_that, oid)["erp_day_trang_thai"] == "khong_nhan"


def test_duyet_don_o_adapter_tra_da_chot_va_xep_hang(app_that, monkeypatch):
    goi = _cam_dung_nguon(monkeypatch)
    _adapter(monkeypatch)
    qt = _quan_tri_vao(app_that)
    oid, ma = _them_don_app(app_that, "cho_duyet")
    r = qt.post(f"/api/orders/{oid}/approve")
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["ok"] is True and d["trang_thai"] == "da_chot" and d["erp"] == "xep_hang"
    dong = _dong(app_that, oid)
    assert dong["trang_thai"] == "da_chot" and dong["erp_day_trang_thai"] == "cho_day"
    assert goi == [], "bấm Duyệt không được chờ ERPNext trả lời"
