"""Màn "Bắt đầu": nói đúng cửa hàng còn thiếu gì trước khi nhận khách thật.

Điều nguy nhất ở đây là XANH GIẢ: báo "xong" cho thứ chưa xong thì chủ cửa hàng
mở cửa với hàng mẫu, không khoá AI, hoặc lời hứa đổi trả chưa ai viết.
"""
from __future__ import annotations

import asyncio

from agent.operations import bat_dau
from agent.security.quyen import QUYEN

DU = {
    "san_pham": {"la_mau": False, "dang_ban": 3, "co_gia": 3, "du_tu_van": 3, "tu_erp": False},
    "ai_thieu": "",
    "kenh": [{"channel": "facebook", "total": 1}],
    "dia_chi": "https://shop.example.com",
    "tai_lieu": [("Chính sách đổi trả", "7 ngày"), ("Giao hàng", "2-4 ngày")],
    "da_thu": True,
    "van_chuyen": {"san_sang": True, "ten_hang": "GHN", "ly_do_chua_san_sang": None},
}


def _b(ma: str, **doi) -> dict:
    return {b["ma"]: b for b in bat_dau.xep_buoc({**DU, **doi})["buoc"]}[ma]


def test_du_het_thi_xong_het():
    d = bat_dau.xep_buoc(DU)
    assert d["xong_het"] is True and d["con_lai"] == 0
    assert all(b["xong"] is True for b in d["buoc"])


def test_buoc_nao_cung_dan_toi_mot_cho_va_quyen_co_that():
    from tests.unit.security.test_cay_menu import TAB

    tab = {t for ds in TAB.values() for t in ds}
    for b in bat_dau.xep_buoc(DU)["buoc"]:
        assert b["toi"] in tab, b
        assert b["ten"] and b["vi_sao"] and b["nut"]
        assert all(q in QUYEN for q in b["quyen"]), b


def test_hang_mau_khong_phai_san_pham_that():
    b = _b("san_pham", san_pham={**DU["san_pham"], "la_mau": True})
    assert b["xong"] is False and "hàng mẫu" in b["ghi_chu"].lower()
    assert _b("san_pham", san_pham={**DU["san_pham"], "dang_ban": 0, "co_gia": 0})["xong"] is False


def test_san_pham_chua_co_gia_thi_chua_ban_duoc():
    b = _b("san_pham", san_pham={**DU["san_pham"], "co_gia": 0})
    assert b["xong"] is False and "giá" in b["ghi_chu"]


def test_dung_erp_thi_chi_sang_erp():
    b = _b("san_pham", san_pham={"la_mau": False, "dang_ban": 0, "co_gia": 0, "du_tu_van": 0, "tu_erp": True})
    assert b["xong"] is False and "ERP" in b["ghi_chu"]


def test_thieu_khoa_ai_noi_ro_thieu_gi():
    b = _b("ai", ai_thieu="Chưa đặt GCP_PROJECT_ID cho nhà cung cấp gemini")
    assert b["xong"] is False and "GCP_PROJECT_ID" in b["ghi_chu"]


def test_chua_co_kenh_thi_nhac_dia_chi_cong_khai():
    b = _b("kenh", kenh=[], dia_chi="http://localhost:8000")
    assert b["xong"] is False and "HTTPS" in b["ghi_chu"]
    assert "HTTPS" not in _b("kenh", kenh=[])["ghi_chu"]


def test_chinh_sach_nhac_thoang_qua_khong_tinh():
    """Tài liệu bán hàng nhắc "đổi trả" một câu không phải chính sách đổi trả."""
    b = _b("chinh_sach", tai_lieu=[("Xử lý tình huống bán hàng", "Khách hỏi đổi trả thì xin lỗi trước."),
                                    ("giao-hang", "2 ngày")])
    assert b["xong"] is False and "đổi trả" in b["ghi_chu"] and "giao hàng" not in b["ghi_chu"]


def test_chinh_sach_nhan_ten_tep_va_tieu_de_trong_bai():
    assert _b("chinh_sach", tai_lieu=[("van-chuyen-doi-tra", "x")])["xong"] is True
    assert _b("chinh_sach", tai_lieu=[("Quy định", "# ĐỔI TRẢ\n7 ngày\n## Vận chuyển\n2 ngày")])["xong"] is True


def test_chinh_sach_con_cho_trong_thi_chua_xong():
    b = _b("chinh_sach", tai_lieu=[("van-chuyen-doi-tra", "Đổi trong [CẦN NGƯỜI ĐIỀN: bao nhiêu ngày?]")])
    assert b["xong"] is False and "chỗ trống" in b["ghi_chu"]


def test_tai_lieu_trong_khong_phai_chinh_sach():
    assert _b("chinh_sach", tai_lieu=[("van-chuyen-doi-tra", "  \n")])["xong"] is False


def test_hang_van_chuyen_thieu_khoa_thi_noi_ro_thieu_gi():
    b = _b("van_chuyen", van_chuyen={"san_sang": False, "ten_hang": "GHN", "ly_do_chua_san_sang": "GHN thiếu Token."})
    assert b["xong"] is False and "thiếu Token" in b["ghi_chu"]


def test_ho_so_tu_van_nam_o_kho_tri_thuc_thi_khong_doi_dien_o_san_pham():
    """ERPNext không mang trường tư vấn: đòi điền là giao cho chủ shop một việc không làm được."""
    ma = [b["ma"] for b in bat_dau.xep_buoc({**DU, "san_pham": {**DU["san_pham"], "tu_van_o_tri_thuc": True}})["buoc"]]
    assert "chi_tiet" not in ma and "san_pham" in ma


def test_gia_khong_dong_van_la_co_gia(monkeypatch):
    from agent.commerce import bang_san_pham

    async def doc():
        return {"san_pham": [{"ma": "Q", "ten": "Quà", "gia": 0}, {"ma": "R", "ten": "Chưa giá", "gia": None}]}

    monkeypatch.setattr(bat_dau.settings, "erp_loai", "tep")
    monkeypatch.setattr(bang_san_pham, "doc", doc)
    assert asyncio.run(bat_dau._san_pham())["co_gia"] == 1


def test_khong_kiem_duoc_thi_khong_bao_xong():
    d = bat_dau.xep_buoc({**DU, "kenh": bat_dau.LOI, "da_thu": bat_dau.LOI})
    b = {x["ma"]: x for x in d["buoc"]}
    assert b["kenh"]["xong"] is None and b["thu"]["xong"] is None
    assert d["xong_het"] is False and d["con_lai"] == 2


def test_viec_nen_lam_khong_chan_mo_cua():
    d = bat_dau.xep_buoc({**DU, "san_pham": {**DU["san_pham"], "du_tu_van": 1},
                           "van_chuyen": {"san_sang": False, "ten_hang": "Ngừng", "ly_do_chua_san_sang": "Đang ngừng."}})
    b = {x["ma"]: x for x in d["buoc"]}
    assert b["van_chuyen"]["xong"] is False and b["chi_tiet"]["xong"] is False
    assert "2" in b["chi_tiet"]["ghi_chu"]
    assert d["xong_het"] is True


def test_mot_nguon_hong_hay_treo_khong_keo_do_ca_man(monkeypatch):
    async def hong():
        raise RuntimeError("postgres://mat-khau")

    async def treo():
        await asyncio.sleep(60)

    monkeypatch.setattr(bat_dau, "CHO_TOI_DA", 0.05)
    monkeypatch.setattr(bat_dau, "_NGUON", {**{k: _tra(v) for k, v in DU.items()}, "kenh": hong, "da_thu": treo})
    d = asyncio.run(bat_dau.doc())
    b = {x["ma"]: x for x in d["buoc"]}
    assert b["kenh"]["xong"] is None and b["thu"]["xong"] is None and b["ai"]["xong"] is True
    assert "mat-khau" not in str(d)


def _tra(v):
    async def f():
        return v
    return f


def test_erp_hong_thi_khong_dem_hang_trong_he_thong(monkeypatch):
    """Đường đọc của AI lui về danh mục trong hệ thống khi ERP hỏng; ở đây lui là báo xong bằng hàng mẫu."""
    from agent.erp import nha_may

    async def yen():
        return None

    class CongHong:
        async def danh_muc(self):
            raise RuntimeError("ERP tắt")

    monkeypatch.setattr(bat_dau.settings, "erp_loai", "odoo")
    monkeypatch.setattr(nha_may, "dong_bo_neu_can", yen)
    monkeypatch.setattr(nha_may, "cong", CongHong)
    monkeypatch.setattr(bat_dau, "_NGUON", {**{k: _tra(v) for k, v in DU.items()}, "san_pham": bat_dau._san_pham})
    d = asyncio.run(bat_dau.doc())
    assert {b["ma"]: b["xong"] for b in d["buoc"]}["san_pham"] is None
