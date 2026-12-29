"""
GAP-17-01: thi hành đề xuất SỬA ĐƠN đã duyệt trên ERPNext — mọi nhánh, ERP giả.

Không gọi mô hình, không gọi ERP thật, không cần CSDL. Bản chạy trên Postgres
thật nằm ở tests/integration/commerce/test_sua_don_erp_postgres.py và
test_sua_don_erpnext_chuyen_thu_cong_postgres.py; bản chạy trên ERPNext TEST
thật ở tests/integration/commerce/test_sua_don_erp_e2e.py (chỉ khi ERPNEXT_E2E=1).

HAI MÔI TRƯỜNG, VÀ VÌ SAO KHÔNG ĐƯỢC GỘP
----------------------------------------
`moi_truong` — ĐÚNG như cửa hàng ERPNext đang chạy: `erp_loai=erpnext`, chốt
Single SoR THẬT, hàm kho `dieu_chinh_theo_sua_don` THẬT (chỉ bọc một lớp ghi
lại lời gọi rồi gọi tiếp hàm thật). Bản trước của tệp này đặt `erpnext` rồi
thay luôn hàm kho bằng hàm giả trả `(True, "")`: hàm giả không có chốt
`chan_ghi_kho_legacy_single_sor`, nên cả tệp xanh trong khi mã thật ở đúng
chế độ ấy ném `LoiViPhamSingleSoRKhoLegacy` và người duyệt nhận «Lỗi hệ
thống». Xanh giả kiểu đó che đúng cái ngõ cụt cần thấy.

`duong_tu_dong_ngu` — GỠ chốt Single SoR một cách TƯỜNG MINH và giả kho. Đây
là một cấu hình KHÔNG tồn tại ngoài test (`erp_loai=erpnext` luôn kéo theo
Single SoR), dùng để giữ cho bước 6–8 của `thuc_hien` (giữ kho → ghi ERP →
đọc lại → ghi sổ đơn) khỏi mục trong lúc chờ quyết định nối lại qua dịch vụ
thương mại hay xoá hẳn. Test dùng nó KHÔNG chứng minh «sửa đơn tự động đang
chạy» — điều ngược lại mới đúng, và nhóm 0 dưới đây canh điều ngược lại ấy.

Mỗi nhánh là một lý do người duyệt thấy trên thẻ — test canh để lần dọn dẹp
sau không gộp hai nhánh "xử lý tay" và "không thi hành" làm một: một bên là
việc người phải làm, một bên là việc KHÔNG được làm theo bức ảnh cũ.
"""
from __future__ import annotations

import asyncio
import json
import logging
from contextlib import asynccontextmanager
from copy import deepcopy
from unittest.mock import AsyncMock
from uuid import uuid4

import httpx
import pytest
from fastapi import HTTPException

from agent.api.ai import uy_quyen_ai as api
from agent.config import settings
from agent.commerce import kho, thao_tac_don, thuc_thi_sua_don as tt
from agent.ai_agent import uy_quyen
from agent.erp import nha_may
from agent.erp.cong import Cong
from agent.erp.erpnext import NguonErpNext
from agent.erp.hop_dong import Gia, LoiERP, TonKho, TuChoiERP

OID = uuid4()
CID = uuid4()


def _bang_chung(**doi) -> dict:
    bc = {
        "order_id": str(OID), "ma_don": "DH-SUA", "trang_thai": "da_chot",
        "items": [{"ma": "SP-A", "ten": "A", "so_luong": 1, "don_gia": 150000, "thanh_tien": 150000},
                  {"ma": "SP-B", "ten": "B", "so_luong": 2, "don_gia": 90000, "thanh_tien": 180000}],
        "updated_at": "2026-12-03 10:00:00+07:00",
        "erp": {"name": "SO-1", "docstatus": 1, "status": "To Deliver and Bill", "modified": "m1"},
    }
    bc.update(doi)
    return bc


def _so(**doi) -> dict:
    so = {
        "name": "SO-1", "docstatus": 1, "status": "To Deliver and Bill", "modified": "m1",
        "per_delivered": 0, "per_billed": 0, "advance_paid": 0, "grand_total": 330000,
        "items": [
            {"name": "row-a", "item_code": "SP-A", "qty": 1.0, "rate": 150000.0,
             "delivered_qty": 0, "billed_amt": 0, "uom": "Unit", "conversion_factor": 1},
            {"name": "row-b", "item_code": "SP-B", "qty": 2.0, "rate": 90000.0,
             "delivered_qty": 0, "billed_amt": 0, "uom": "Unit", "conversion_factor": 1},
        ],
    }
    so.update(doi)
    return so


class CongGia:
    """Cổng ERP giả có năng lực sửa; `ghi` áp dòng vào Sales Order giả."""

    ho_tro_sua_don = True

    def __init__(self):
        self.so = _so()
        self.phu = {"phieu_giao": [], "hoa_don": []}
        self.gia_ban = {"SP-A": 150000, "SP-B": 90000}
        self.ban_duoc = {"SP-A": 10, "SP-B": 10}
        self.loi_ghi: Exception | None = None
        self.ap_du_khi_loi = False
        self.lech_sau_ghi = False
        self.ghi: list[tuple[str, list[dict]]] = []

    async def doc_don_day_du(self, ma):
        return deepcopy(self.so)

    async def chung_tu_phu_thuoc(self, ma):
        return deepcopy(self.phu)

    async def gia(self, ma, bo_qua_cache=False):
        g = self.gia_ban.get(ma)
        return Gia(gia_ban=g) if g is not None else None

    async def ton_kho(self, ma, bo_qua_cache=False):
        b = self.ban_duoc.get(ma)
        return TonKho(ban_duoc=b) if b is not None else None

    def _ap(self, dong):
        self.so["items"] = [
            {"name": d.get("docname") or f"moi-{d['item_code']}", "item_code": d["item_code"],
             "qty": float(d["qty"] + (1 if self.lech_sau_ghi else 0)), "rate": float(d["rate"]),
             "delivered_qty": 0, "billed_amt": 0, "uom": "Unit", "conversion_factor": 1}
            for d in dong]
        self.so["modified"] = "m2"
        self.so["grand_total"] = sum(d["qty"] * d["rate"] for d in dong)

    async def sua_dong_don(self, ma, dong):
        self.ghi.append((ma, deepcopy(dong)))
        if self.loi_ghi is not None:
            if self.ap_du_khi_loi:
                self._ap(dong)
            raise self.loi_ghi
        self._ap(dong)


@pytest.fixture
def moi_truong(monkeypatch):
    """Cửa hàng ERPNext THẬT về chế độ: không gỡ chốt, không giả kho."""
    cong = CongGia()
    bc = {"v": _bang_chung()}

    async def bang_chung(ma_don, cid):
        assert ma_don == "DH-SUA"
        if str(cid) != str(CID):
            raise thao_tac_don.LoiThaoTacDon(404, "không thấy")
        if isinstance(bc["v"], Exception):
            raise bc["v"]
        return deepcopy(bc["v"])

    kho_goi: list[dict] = []
    kho_tra = {"v": (True, "")}
    kho_that = kho.dieu_chinh_theo_sua_don

    async def soi_kho(ma_don, thay_doi):
        # Ghi lại RỒI GỌI HÀM THẬT: chốt Single SoR của kho vẫn chạy. Mã mà
        # lỡ đi tới đây ở chế độ ERPNext thì test đỏ bằng đúng lỗi của hệ
        # thống thật, không được một hàm giả dễ dãi cứu.
        kho_goi.append(dict(thay_doi))
        return await kho_that(ma_don, thay_doi)

    so_don = {"ghi": [], "ok": True}

    async def ghi_so(oid, updated_at, items, tong):
        so_don["ghi"].append({"oid": oid, "updated_at": updated_at, "items": items, "tong": tong})
        return so_don["ok"]

    su_kien: list[tuple[str, dict]] = []

    async def log_event(kind, **kw):
        su_kien.append((kind, kw))

    monkeypatch.setattr(settings, "erp_loai", "erpnext")
    monkeypatch.setattr(settings, "single_sor_cutover_locked", False, raising=False)
    monkeypatch.setattr(nha_may, "cong", lambda: cong)
    monkeypatch.setattr(tt, "bang_chung_sua_don", bang_chung)
    monkeypatch.setattr(kho, "dieu_chinh_theo_sua_don", soi_kho)
    monkeypatch.setattr(tt, "_ghi_so_don", ghi_so)
    monkeypatch.setattr(tt, "_tien_da_thu", AsyncMock(return_value=0))
    monkeypatch.setattr(tt.db, "log_event", log_event)
    return type("MT", (), dict(cong=cong, bc=bc, kho_goi=kho_goi, kho_tra=kho_tra,
                               so_don=so_don, su_kien=su_kien))


@pytest.fixture
def duong_tu_dong_ngu(moi_truong, monkeypatch):
    """
    Cấu hình KHÔNG có ngoài test: `erpnext` mà chốt Single SoR bị gỡ tay.

    Chỉ để chạy bước 6–8 của `thuc_hien` — xem lời đầu tệp. Kho giả ở ĐÂY là
    hợp lệ vì chốt được gỡ công khai ngay dòng đầu thân hàm; giả kho mà không
    gỡ chốt (bản cũ) mới là che lỗi.
    """
    monkeypatch.setattr(kho, "la_che_do_single_sor_erpnext", lambda: False)

    async def dieu_chinh(ma_don, thay_doi):
        moi_truong.kho_goi.append(dict(thay_doi))
        return moi_truong.kho_tra["v"] if len(moi_truong.kho_goi) == 1 else (True, "")

    monkeypatch.setattr(kho, "dieu_chinh_theo_sua_don", dieu_chinh)
    return moi_truong


def _dx(**ts_doi) -> dict:
    bc = _bang_chung()
    ts = {"ma_don": "DH-SUA", "ma_san_pham": "SP-A", "so_luong": 3, "ly_do": "khách thêm",
          "van_tay": thao_tac_don.van_tay(bc), "phien_ban": thao_tac_don.PHIEN_BAN_DE_XUAT_SUA}
    ts.update(ts_doi)
    return {"id": uuid4(), "hanh_dong": "sua_don", "conversation_id": CID, "order_id": OID,
            "tham_so": ts, "de_xuat": {"truoc": bc}}


def chay(dx=None):
    return asyncio.run(tt.thuc_hien(dx or _dx(), actor="nv_duyet"))


# ══ 0 · Cửa hàng ERPNext THẬT: không tự sửa, giao người, có lý do ═════════

def _khong_cham_gi(mt) -> None:
    assert mt.kho_goi == [], "chế độ ERPNext mà vẫn gọi kho PostgreSQL"
    assert mt.cong.ghi == [], "chế độ ERPNext mà vẫn ghi thẳng Sales Order"
    assert mt.so_don["ghi"] == [], "chưa sửa gì mà sổ đơn đã bị ghi"


def test_o_erpnext_de_xuat_du_dieu_kien_chuyen_xu_ly_tay_khong_goi_kho(moi_truong, caplog):
    """
    Đề xuất qua HẾT các phép kiểm (đơn khớp, giá khớp, ERP đủ hàng) ở cửa hàng
    ERPNext: kết cục là việc của người — không phải «Lỗi hệ thống», không gọi
    kho PostgreSQL, không ghi Sales Order.
    """
    with caplog.at_level(logging.WARNING, logger="agent.thuc_thi_sua_don"):
        ok, kq, loi = chay()
    assert ok is False
    assert kq["can_xu_ly_thu_cong"] is True and kq["da_sua"] is False
    assert kq["ma_ly_do"] == tt.MA_LY_DO_SINGLE_SOR == "SINGLE_SOR_KHONG_TU_SUA_DON"
    assert kq["erp_ma_don"] == "SO-1" and kq["thay_doi"] == {"SP-A": 2}
    _khong_cham_gi(moi_truong)
    # Lý do ĐỌC ĐƯỢC bởi nhân viên: nói vì sao, sửa ở đâu, sửa thành gì, rồi làm gì.
    assert loi.startswith("CHƯA sửa đơn")
    for can in ("ERPNext", "SO-1", "SP-A", "từ 1 thành 3", "Xác nhận đã xử lý thủ công"):
        assert can in loi, (can, loi)
    for cam in ("LoiViPham", "Lỗi hệ thống", "INV-20", "ton_kho"):
        assert cam not in loi, (cam, loi)
    # Và có nhật ký — người vận hành thấy vì sao một đề xuất đã duyệt không tự chạy.
    dong = [r for r in caplog.records if r.name == "agent.thuc_thi_sua_don"]
    assert len(dong) == 1 and dong[0].levelno == logging.WARNING
    assert "DH-SUA" in dong[0].getMessage() and "SO-1" in dong[0].getMessage()


def test_o_erpnext_giam_so_luong_cung_chuyen_xu_ly_tay(moi_truong):
    ok, kq, loi = chay(_dx(ma_san_pham="SP-B", so_luong=1))
    assert not ok and kq["can_xu_ly_thu_cong"] and kq["ma_ly_do"] == tt.MA_LY_DO_SINGLE_SOR
    assert kq["thay_doi"] == {"SP-B": -1} and "SP-B từ 2 thành 1" in loi
    _khong_cham_gi(moi_truong)


def test_khoa_cutover_cung_la_single_sor_chuyen_xu_ly_tay(moi_truong, monkeypatch):
    """`SINGLE_SOR_CUTOVER_LOCKED` cũng bật chế độ ấy — hỏi đúng hàm chốt chung của kho."""
    monkeypatch.setattr(settings, "single_sor_cutover_locked", True, raising=False)
    ok, kq, _ = chay()
    assert not ok and kq["ma_ly_do"] == tt.MA_LY_DO_SINGLE_SOR
    _khong_cham_gi(moi_truong)


def test_o_erpnext_kho_that_van_khoa_neu_co_ai_goi_toi(moi_truong):
    """
    Chiều ngược của fixture: lớp soi KHÔNG nuốt chốt. Nếu dòng này xanh mà
    không ném thì `moi_truong` đã thành hàm giả dễ dãi như bản cũ.
    """
    with pytest.raises(kho.LoiViPhamSingleSoRKhoLegacy):
        asyncio.run(kho.dieu_chinh_theo_sua_don("DH-SUA", {"SP-A": 2}))
    assert moi_truong.kho_goi == [{"SP-A": 2}]


@pytest.mark.parametrize("loai", ["tep", "odoo", "erpnext"])
def test_khong_che_do_nao_tu_ghi_erp_hay_kho_khi_duyet_sua_don(moi_truong, monkeypatch, loai):
    """Sự thật hiện tại, nói thẳng: KHÔNG chế độ nào đi hết đường sửa tự động."""
    monkeypatch.setattr(settings, "erp_loai", loai)
    ok, kq, _ = chay()
    assert ok is False and kq["can_xu_ly_thu_cong"] is True and kq["da_sua"] is False
    _khong_cham_gi(moi_truong)


# ══ 1 · Đường tự động — ĐANG NGỦ (xem `duong_tu_dong_ngu`) ════════════════

def test_sua_thanh_cong_ghi_erp_so_don_kho_va_nhat_ky(duong_tu_dong_ngu):
    moi_truong = duong_tu_dong_ngu
    ok, kq, loi = chay()
    assert ok and loi is None
    assert kq["qua"] == uy_quyen.QUA_SUA_ERP and kq["da_sua"] and not kq["can_xu_ly_thu_cong"]
    # ERP: gửi ĐỦ mọi dòng, dòng cũ giữ `docname`, giá = giá trên đơn.
    (ma, dong), = moi_truong.cong.ghi
    assert ma == "SO-1"
    assert {d["docname"]: d["qty"] for d in dong} == {"row-a": 3, "row-b": 2}
    assert {d["item_code"]: d["rate"] for d in dong} == {"SP-A": 150000, "SP-B": 90000}
    # Kho nội bộ giữ thêm đúng phần chênh, và chỉ một lần.
    assert moi_truong.kho_goi == [{"SP-A": 2}]
    # Sổ đơn: số lượng, thành tiền, tổng mới; so theo updated_at lúc kiểm.
    (ghi,) = moi_truong.so_don["ghi"]
    assert ghi["updated_at"] == "2026-12-03 10:00:00+07:00"
    assert [(i["ma"], i["so_luong"], i["thanh_tien"]) for i in ghi["items"]] == [
        ("SP-A", 3, 450000), ("SP-B", 2, 180000)]
    assert ghi["tong"] == 630000
    assert kq["truoc"]["tong_tien"] == 330000 and kq["sau"]["tong_tien"] == 630000
    assert kq["sau"]["erp"]["modified"] == "m2"
    (kind, ct), = [s for s in moi_truong.su_kien if s[0] == "don.sua"]
    assert ct["actor"] == "nv_duyet" and ct["ref_id"] == OID and ct["erp_ma_don"] == "SO-1"
    assert ct["truoc"]["items"][0]["so_luong"] == 1 and ct["sau"]["items"][0]["so_luong"] == 3


def test_giam_so_luong_tra_bot_kho_khong_hoi_ton(duong_tu_dong_ngu):
    moi_truong = duong_tu_dong_ngu
    moi_truong.cong.ban_duoc = {}   # giảm thì không cần hỏi tồn
    ok, kq, _ = chay(_dx(ma_san_pham="SP-B", so_luong=1))
    assert ok and moi_truong.kho_goi == [{"SP-B": -1}]
    assert kq["sau"]["tong_tien"] == 240000


# ══ 2 · Không có đường tự động -> xử lý tay ═══════════════════════════════

@pytest.mark.parametrize("loai", ["tep", "odoo"])
def test_erp_khac_erpnext_xu_ly_tay(moi_truong, monkeypatch, loai):
    monkeypatch.setattr(settings, "erp_loai", loai)
    ok, kq, loi = chay()
    assert not ok and kq["can_xu_ly_thu_cong"] and loi.startswith("CHƯA sửa đơn")
    assert not moi_truong.cong.ghi and not moi_truong.kho_goi
    # Canh chiều ngược của nhánh Single SoR: chế độ kho PostgreSQL giữ NGUYÊN
    # kết quả và câu chữ cũ, không dính mã lý do của ERPNext.
    assert kq == {"can_xu_ly_thu_cong": True, "da_sua": False}
    assert loi == (f"CHƯA sửa đơn. ERP đang dùng ({loai}) không có đường sửa đơn tự động — "
                   "nhân viên sửa trên sổ đơn/ERP rồi xác nhận.")


def test_de_xuat_cu_khong_van_tay_xu_ly_tay(moi_truong):
    dx = _dx()
    dx["tham_so"].pop("van_tay")
    dx["tham_so"].pop("phien_ban")
    ok, kq, _ = chay(dx)
    assert not ok and kq["can_xu_ly_thu_cong"] and not moi_truong.cong.ghi


def test_don_chua_co_sales_order_xu_ly_tay(moi_truong):
    moi_truong.bc["v"] = _bang_chung(erp=None)
    ok, kq, _ = chay(_dx(van_tay=thao_tac_don.van_tay(_bang_chung(erp=None))))
    assert not ok and kq["can_xu_ly_thu_cong"] and not moi_truong.cong.ghi


def test_sales_order_nhap_xu_ly_tay(moi_truong):
    bc = _bang_chung(erp={"name": "SO-1", "docstatus": 0, "status": "Draft", "modified": "m1"})
    moi_truong.bc["v"] = bc
    ok, kq, loi = chay(_dx(van_tay=thao_tac_don.van_tay(bc)))
    assert not ok and kq["can_xu_ly_thu_cong"] and "Nháp" in loi


@pytest.mark.parametrize("doi,can_thay", [
    ({"status": "To Bill", "per_delivered": 100}, "đã giao"),
    ({"per_delivered": 50}, "đã giao"),
    ({"status": "To Deliver", "per_billed": 100}, "hoá đơn"),
    ({"advance_paid": 100000}, "trả trước"),
    ({"status": "On Hold"}, "On Hold"),
])
def test_sales_order_da_giao_lap_hoa_don_tra_truoc_xu_ly_tay(moi_truong, doi, can_thay):
    moi_truong.cong.so.update(doi)
    ok, kq, loi = chay()
    assert not ok and kq["can_xu_ly_thu_cong"] and can_thay in loi
    assert not moi_truong.cong.ghi and not moi_truong.kho_goi


@pytest.mark.parametrize("loai,ten", [("phieu_giao", "MAT-DN-1"), ("hoa_don", "ACC-SINV-1")])
def test_phieu_giao_hoac_hoa_don_ke_ca_nhap_xu_ly_tay(moi_truong, loai, ten):
    moi_truong.cong.phu[loai] = [ten]
    ok, kq, loi = chay()
    assert not ok and kq["can_xu_ly_thu_cong"] and ten in loi and not moi_truong.cong.ghi


def test_khach_da_tra_truoc_trong_so_xu_ly_tay(moi_truong, monkeypatch):
    monkeypatch.setattr(tt, "_tien_da_thu", AsyncMock(return_value=50000))
    ok, kq, _ = chay()
    assert not ok and kq["can_xu_ly_thu_cong"] and not moi_truong.cong.ghi


def test_da_co_van_don_xu_ly_tay(moi_truong):
    """Vận đơn GHN/GHTK đã tạo: `bang_chung_sua_don` từ chối (409) -> cần xử lý tay."""
    moi_truong.bc["v"] = thao_tac_don.LoiThaoTacDon(409, "Đơn không đủ điều kiện đề xuất sửa")
    ok, kq, loi = chay()
    assert not ok and kq["can_xu_ly_thu_cong"] and "Cần xử lý tay" in loi


def test_erp_va_so_don_lech_dong_xu_ly_tay(moi_truong):
    moi_truong.cong.so["items"][1]["qty"] = 5.0
    ok, kq, loi = chay()
    assert not ok and kq["can_xu_ly_thu_cong"] and "lệch" in loi and not moi_truong.cong.ghi


def test_gia_danh_muc_doi_xu_ly_tay(moi_truong):
    moi_truong.cong.gia_ban["SP-A"] = 160000
    ok, kq, loi = chay()
    assert not ok and kq["can_xu_ly_thu_cong"] and "Giá danh mục" in loi
    assert not moi_truong.cong.ghi and not moi_truong.kho_goi


def test_khong_tra_duoc_gia_xu_ly_tay(moi_truong):
    moi_truong.cong.gia_ban.pop("SP-A")
    ok, kq, _ = chay()
    assert not ok and kq["can_xu_ly_thu_cong"] and not moi_truong.cong.ghi


def test_erp_tu_choi_ghi_tra_lai_kho_va_xu_ly_tay(duong_tu_dong_ngu):
    moi_truong = duong_tu_dong_ngu
    moi_truong.cong.loi_ghi = TuChoiERP("Cannot set quantity less than delivered quantity")
    ok, kq, loi = chay()
    assert not ok and kq["can_xu_ly_thu_cong"] and "delivered" in loi
    assert moi_truong.kho_goi == [{"SP-A": 2}, {"SP-A": -2}]   # giữ rồi đảo
    assert not moi_truong.so_don["ghi"]


# ══ 3 · Không thi hành (loi) ══════════════════════════════════════════════

@pytest.mark.parametrize("doi", [{"updated_at": "khac"},
                                 {"erp": {"name": "SO-1", "docstatus": 1,
                                          "status": "To Deliver and Bill", "modified": "m9"}}])
def test_de_xuat_cu_bi_tu_choi_khong_ghi_gi(moi_truong, doi):
    """Đơn đổi sau lúc đề xuất (sổ đơn hoặc ERP): KHÔNG thi hành, KHÔNG giao việc tay."""
    moi_truong.bc["v"] = _bang_chung(**doi)
    ok, kq, loi = chay()
    assert not ok and not kq.get("can_xu_ly_thu_cong") and kq["het_hieu_luc"]
    assert "đề xuất mới" in loi
    assert not moi_truong.cong.ghi and not moi_truong.kho_goi and not moi_truong.so_don["ghi"]


def test_don_khong_thuoc_hoi_thoai_khong_thi_hanh(moi_truong):
    dx = _dx()
    dx["conversation_id"] = uuid4()
    ok, kq, _ = chay(dx)
    assert not ok and not kq.get("can_xu_ly_thu_cong") and not moi_truong.cong.ghi


def test_erp_khong_du_hang_khong_thi_hanh(moi_truong):
    moi_truong.cong.ban_duoc["SP-A"] = 1
    ok, kq, loi = chay()
    assert not ok and kq["het_hang"] and not kq.get("can_xu_ly_thu_cong") and "không đủ" in loi
    assert not moi_truong.cong.ghi and not moi_truong.kho_goi


def test_kho_noi_bo_khong_giu_duoc_thi_khong_cham_erp(duong_tu_dong_ngu):
    moi_truong = duong_tu_dong_ngu
    moi_truong.kho_tra["v"] = (False, "SP-A chỉ còn 1 sản phẩm")
    ok, kq, loi = chay()
    assert not ok and "Kho nội bộ" in loi and not moi_truong.cong.ghi


def test_so_luong_khong_doi_khong_thi_hanh(moi_truong):
    ok, kq, loi = chay(_dx(so_luong=1))
    assert not ok and "không có gì để sửa" in loi and not moi_truong.cong.ghi


# ══ 4 · Lời ghi ERP hỏng giữa chừng: đọc lại, không gửi lại mù ═══════════

def test_mat_mang_nhung_erp_da_ghi_thi_coi_la_xong(duong_tu_dong_ngu):
    moi_truong = duong_tu_dong_ngu
    moi_truong.cong.loi_ghi = LoiERP("timeout")
    moi_truong.cong.ap_du_khi_loi = True
    ok, kq, _ = chay()
    assert ok and len(moi_truong.cong.ghi) == 1        # KHÔNG gửi lại
    assert moi_truong.kho_goi == [{"SP-A": 2}] and moi_truong.so_don["ghi"]


def test_mat_mang_va_erp_chua_ghi_thi_dao_kho(duong_tu_dong_ngu):
    moi_truong = duong_tu_dong_ngu
    moi_truong.cong.loi_ghi = LoiERP("timeout")
    ok, kq, loi = chay()
    assert not ok and not kq.get("can_xu_ly_thu_cong") and "chưa đổi" in loi
    assert len(moi_truong.cong.ghi) == 1
    assert moi_truong.kho_goi == [{"SP-A": 2}, {"SP-A": -2}]


def test_mat_mang_va_khong_doc_lai_duoc_thi_doi_soat(duong_tu_dong_ngu, monkeypatch):
    moi_truong = duong_tu_dong_ngu
    moi_truong.cong.loi_ghi = LoiERP("timeout")
    # Lần đọc đầu (bước 3) chạy được; mọi lần đọc lại sau lời ghi hỏng đều hỏng.
    goc = CongGia.doc_don_day_du
    dem = {"n": 0}

    async def doc(ma):
        dem["n"] += 1
        if dem["n"] == 1:
            return await goc(moi_truong.cong, ma)
        raise LoiERP("vẫn mất mạng")
    monkeypatch.setattr(moi_truong.cong, "doc_don_day_du", doc)
    ok, kq, loi = chay()
    assert not ok and kq["can_xu_ly_thu_cong"] and kq["can_doi_soat"] and "đối soát" in loi
    assert any(k == "don.sua_can_doi_soat" for k, _ in moi_truong.su_kien)


def test_erp_bao_xong_ma_lech_thi_doi_soat(duong_tu_dong_ngu):
    moi_truong = duong_tu_dong_ngu
    moi_truong.cong.lech_sau_ghi = True
    ok, kq, _ = chay()
    assert not ok and kq["can_doi_soat"] and not moi_truong.so_don["ghi"]
    assert moi_truong.kho_goi == [{"SP-A": 2}, {"SP-A": -2}]


def test_so_don_doi_giua_chung_thi_doi_soat_khong_ghi_de(duong_tu_dong_ngu):
    moi_truong = duong_tu_dong_ngu
    moi_truong.so_don["ok"] = False
    ok, kq, loi = chay()
    assert not ok and kq["erp_da_sua"] and kq["can_doi_soat"] and "ĐÃ sửa" in loi
    assert any(k == "don.sua_can_doi_soat" for k, _ in moi_truong.su_kien)


# ══ 5 · Cửa API: khoá đơn, quyền ══════════════════════════════════════════

def test_api_don_dang_bi_sua_tra_409_khong_tieu_de_xuat(monkeypatch):
    monkeypatch.setattr(api, "_kiem_quyen_de_xuat", AsyncMock(return_value={
        "conversation_id": CID, "hanh_dong": "sua_don", "order_id": OID}))

    @asynccontextmanager
    async def ban(_oid):
        yield False
    monkeypatch.setattr(tt, "khoa_don", ban)
    nhan = AsyncMock()
    monkeypatch.setattr(uy_quyen, "nhan_duyet", nhan)
    with pytest.raises(HTTPException) as exc:
        asyncio.run(api.duyet_de_xuat(str(uuid4()), {"ten_dang_nhap": "a"}))
    assert exc.value.status_code == 409
    nhan.assert_not_awaited()


def test_api_sua_chinh_sach_tu_choi_sua_don_tu_dong(monkeypatch):
    luu = AsyncMock()
    monkeypatch.setattr(uy_quyen, "luu_chinh_sach", luu)
    body = api.ChinhSachIn(hanh_dong={"sua_don": api.MucIn(muc="tu_dong")})
    with pytest.raises(HTTPException) as exc:
        asyncio.run(api.sua_chinh_sach(body, {"ten_dang_nhap": "a"}))
    assert exc.value.status_code == 422
    luu.assert_not_awaited()


# ══ 6 · Adapter ERPNext và cổng ═══════════════════════════════════════════

def _nguon(xu_ly) -> NguonErpNext:
    client = httpx.AsyncClient(transport=httpx.MockTransport(xu_ly), base_url="http://erp")
    return NguonErpNext(goc="http://erp", api_key="k", api_secret="s", ma_kho="Stores",
                        pricelist="Standard Selling", client=client)


def test_adapter_goi_update_items_dung_tham_so():
    da_goi: list[httpx.Request] = []

    def xu_ly(req: httpx.Request) -> httpx.Response:
        da_goi.append(req)
        return httpx.Response(200, json={})

    dong = [{"docname": "row-a", "item_code": "SP-A", "qty": 3, "rate": 150000}]
    asyncio.run(_nguon(xu_ly).sua_dong_don("SAL-ORD-1", dong))
    (req,) = da_goi
    assert req.method == "POST"
    assert req.url.path == "/api/method/erpnext.controllers.accounts_controller.update_child_qty_rate"
    form = dict(httpx.QueryParams(req.content.decode()))
    assert form["parent_doctype"] == "Sales Order" and form["parent_doctype_name"] == "SAL-ORD-1"
    assert form["child_docname"] == "items" and json.loads(form["trans_items"]) == dong


@pytest.mark.parametrize("ma,loai", [(417, TuChoiERP), (404, TuChoiERP), (500, LoiERP), (429, LoiERP)])
def test_adapter_phan_loai_loi(ma, loai):
    def xu_ly(req):
        return httpx.Response(ma, json={"exception": "frappe.exceptions.ValidationError: x"})
    with pytest.raises(loai) as exc:
        asyncio.run(_nguon(xu_ly).sua_dong_don("SO", [{"item_code": "A", "qty": 1}]))
    if loai is LoiERP:
        assert not isinstance(exc.value, TuChoiERP)


def test_adapter_doc_don_day_du_va_chung_tu():
    def xu_ly(req: httpx.Request) -> httpx.Response:
        if req.url.path.startswith("/api/resource/Sales%20Order/") or "Sales Order/" in req.url.path:
            return httpx.Response(200, json={"data": _so()})
        loc = json.loads(req.url.params["filters"])
        if "Delivery Note" in req.url.path:
            assert loc[0] == ["Delivery Note Item", "against_sales_order", "=", "SO-1"]
            assert loc[1] == ["docstatus", "<", 2]   # KỂ CẢ NHÁP
            return httpx.Response(200, json={"data": [{"name": "DN-1"}, {"name": "DN-1"}]})
        return httpx.Response(200, json={"data": []})

    ng = _nguon(xu_ly)
    assert asyncio.run(ng.doc_don_day_du("SO-1"))["items"][0]["name"] == "row-a"
    assert asyncio.run(ng.chung_tu_phu_thuoc("SO-1")) == {"phieu_giao": ["DN-1"], "hoa_don": []}


def test_cong_ghi_dung_mot_lan_khong_thu_lai():
    dem = {"n": 0}

    def xu_ly(req):
        dem["n"] += 1
        return httpx.Response(502)
    cong = Cong(_nguon(xu_ly), so_lan_thu=3)
    assert cong.ho_tro_sua_don
    with pytest.raises(LoiERP):
        asyncio.run(cong.sua_dong_don("SO", [{"item_code": "A", "qty": 1}]))
    assert dem["n"] == 1


def test_cong_nguon_khong_co_nang_luc_sua():
    from agent.erp.tep import NguonTep

    cong = Cong(NguonTep())
    assert not cong.ho_tro_sua_don
    with pytest.raises(LoiERP):
        asyncio.run(cong.sua_dong_don("SO", [{"item_code": "A", "qty": 1}]))
