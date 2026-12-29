"""
Khuyến mãi theo số lượng cho cửa hàng không dùng ERPNext.

Chủ shop đặt "mua 1 giảm 5%, mua 2 giảm 10%" trong một khoảng thời gian; AI báo
cho khách khi khách hỏi sản phẩm, và ĐƠN trừ đúng số đã báo. Hai vế đi cùng nhau:
báo mà đơn không trừ là hứa suông với khách.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from tests.integration.ai.test_nghiem_thu_saas import _nhan_vien_moi, _quan_tri_vao, _sql
from tests.integration.commerce.test_don_hang_tien_erp import _hoi_thoai
from tests.integration.commerce.test_san_pham_nha import tep_danh_muc  # noqa: F401 — fixture

URL = "/api/khuyen-mai-nha"
BAC = [{"mua_tu": 1, "giam": 5}, {"mua_tu": 2, "giam": 10}]
HANG = [{"ma": "SON", "ten": "Son dưỡng Mật Ong", "gia": 129000, "van_de_ho_tro": ["khô môi"]},
        {"ma": "KEM", "ten": "Kem tay Oải Hương", "gia": 90000, "van_de_ho_tro": ["khô tay"]}]


def _luc(gio: float) -> str:
    return (datetime.now(timezone.utc) + timedelta(hours=gio)).isoformat()


def _than(**doi) -> dict:
    return {"ten": "Tết sale", "bat_dau": _luc(-1), "ket_thuc": _luc(24), "bac": BAC, "san_pham": [], **doi}


@pytest.fixture
def qt(app_that, tep_danh_muc):  # noqa: F811
    qt = _quan_tri_vao(app_that)
    for sp in HANG:
        assert qt.post("/api/san-pham-nha", json={**sp, "so_luong": 50}).status_code == 201
    return qt


def _hang(app):
    from agent.commerce import danh_muc
    return _sql(app, danh_muc.lay_song)["san_pham"]


def _tra(app, ten="Son dưỡng Mật Ong"):
    from agent.ai_agent import tools
    return _sql(app, tools._tra_cuu_san_pham, {"ten_san_pham": ten}, _hang(app))


def _dat(app, *mon, **them):
    """Lên đơn bằng đúng công cụ của AI."""
    from agent.ai_agent import tools

    cid = _hoi_thoai(app)
    return _sql(app, tools._tao_don_hang, {
        "khach_da_xac_nhan": True, "khach_ten": "Nguyễn An", "khach_sdt": "0901234567",
        "khach_dia_chi": "12 Lê Lợi, phường Bến Nghé, Thành phố Hồ Chí Minh",
        "items": [{"ten_san_pham": t, "so_luong": n} for t, n in mon], **them}, _hang(app), cid)


def test_ai_thay_khuyen_mai_khi_tra_san_pham(app_that, qt):
    assert "khuyen_mai" not in _tra(app_that)
    assert qt.post(URL, json=_than()).status_code == 201
    km = _tra(app_that)["khuyen_mai"]
    assert km["ten"] == "Tết sale" and km["ket_thuc"]
    assert [(b["mua_tu"], b["giam_phan_tram"], b["gia_moi_mon_sau_giam"]) for b in km["bac"]] == [
        (1, 5, 122550), (2, 10, 116100)]


def test_goi_y_cung_kem_khuyen_mai(app_that, qt):
    from agent.ai_agent import tools

    qt.post(URL, json=_than())
    r = _sql(app_that, tools._goi_y_san_pham, {"nhu_cau": "khô môi"}, _hang(app_that))
    assert r["san_pham"][0]["khuyen_mai"]["bac"][1]["giam_phan_tram"] == 10


@pytest.mark.parametrize("doi", [
    {"bat_dau": _luc(1)}, {"bat_dau": _luc(-5), "ket_thuc": _luc(-1)}, {"bat": False}])
def test_ngoai_thoi_gian_hoac_dang_tat_thi_ai_khong_biet_va_don_khong_giam(app_that, qt, doi):
    assert qt.post(URL, json=_than(**doi)).status_code == 201
    assert "khuyen_mai" not in _tra(app_that)
    assert _dat(app_that, ("Son dưỡng Mật Ong", 2))["tong_tien"] == 258000


@pytest.mark.parametrize("mon, tong", [
    ([("Son dưỡng Mật Ong", 1)], 122550),
    ([("Son dưỡng Mật Ong", 2)], 232200),
    ([("Son dưỡng Mật Ong", 5)], 580500),
    # Đếm tổng số món trong đơn, không phải từng loại.
    ([("Son dưỡng Mật Ong", 1), ("Kem tay Oải Hương", 1)], 116100 + 81000)])
def test_don_tru_dung_so_da_bao(app_that, qt, mon, tong):
    from agent import db

    qt.post(URL, json=_than())
    kq = _dat(app_that, *mon)
    assert kq["tao_duoc"] and kq["tong_tien"] == tong
    don = _sql(app_that, db.fetchrow, "SELECT items, tong_tien FROM orders WHERE ma_don = $1", kq["ma_don"])
    assert don["tong_tien"] == tong == sum(x["thanh_tien"] for x in don["items"])
    dong = don["items"][0]
    assert dong["don_gia"] * dong["so_luong"] == dong["thanh_tien"]
    assert dong["gia_goc"] == 129000 and dong["khuyen_mai"] == "Tết sale"


def test_chi_giam_mon_duoc_chon(app_that, qt):
    qt.post(URL, json=_than(san_pham=["SON"]))
    assert "khuyen_mai" not in _tra(app_that, "Kem tay Oải Hương")
    # Kem không thuộc chương trình nên không được đếm vào "mua 2".
    assert _dat(app_that, ("Son dưỡng Mật Ong", 1), ("Kem tay Oải Hương", 3))["tong_tien"] == 122550 + 270000


def test_hai_chuong_trinh_thi_lay_muc_cao_hon_khong_cong_don(app_that, qt):
    qt.post(URL, json=_than())
    qt.post(URL, json=_than(ten="Riêng son", san_pham=["SON"], bac=[{"mua_tu": 1, "giam": 20}]))
    assert _dat(app_that, ("Son dưỡng Mật Ong", 2))["tong_tien"] == 2 * 103200
    assert [b["giam_phan_tram"] for b in _tra(app_that)["khuyen_mai"]["bac"]] == [20]


def test_khach_hoi_thang_co_khuyen_mai_khong(app_that, qt):
    from agent.commerce import khuyen_mai_nha as km

    # Nói rõ là KHÔNG có, để tài liệu khuyến mãi cũ trong kho không bị đọc như còn hạn.
    [khong] = _sql(app_that, km.doan_cho_cau_hoi, "shop có khuyến mãi gì không")
    assert "không có chương trình giảm giá nào đang chạy" in khong["noi_dung"].lower()
    qt.post(URL, json=_than(san_pham=["SON"]))
    doan = _sql(app_that, km.doan_cho_cau_hoi, "shop co giam gia khong a")
    assert len(doan) == 1
    for chu in ("Tết sale", "Son dưỡng Mật Ong", "5%", "10%"):
        assert chu in doan[0]["noi_dung"]
    assert _sql(app_that, km.doan_cho_cau_hoi, "kem này giảm mụn không") == []


def test_kho_khong_doc_duoc_khuyen_mai_thi_khong_len_don_gia_day_du(app_that, qt, monkeypatch):
    """Vừa báo giảm 10% mà chốt nguyên giá là thu quá tiền của khách."""
    from agent.commerce import khuyen_mai_nha as km

    async def hong():
        raise RuntimeError("CSDL rớt")
    monkeypatch.setattr(km, "dang_chay", hong)
    kq = _dat(app_that, ("Son dưỡng Mật Ong", 1))
    assert kq["tao_duoc"] is False and kq["can_chuyen_nhan_vien"]


def test_nhan_vien_len_don_tay_cung_duoc_giam(app_that, qt):
    from agent.commerce import thao_tac_don

    qt.post(URL, json=_than())
    dong = [{"ma": "SON", "so_luong": 2, "don_gia_xac_nhan": 129000}]
    with pytest.raises(thao_tac_don.LoiThaoTacDon) as e:
        _sql(app_that, thao_tac_don._tinh_gia_va_kiem_ton_thu_cong, dong, 258000)
    assert "Tết sale" in str(e.value) and e.value.chi_tiet["tong_tien_hien_hanh"] == 232200
    dong[0]["don_gia_xac_nhan"] = 116100
    assert _sql(app_that, thao_tac_don._tinh_gia_va_kiem_ton_thu_cong, dong, 232200)[1] == 232200


@pytest.mark.parametrize("doi", [
    {"bac": []}, {"bac": [{"mua_tu": 1, "giam": 0}]}, {"bac": [{"mua_tu": 1, "giam": 95}]},
    {"bac": [{"mua_tu": 1, "giam": 5}, {"mua_tu": 1, "giam": 10}]},
    {"bac": [{"mua_tu": 1, "giam": 10}, {"mua_tu": 2, "giam": 5}]},
    {"ket_thuc": _luc(-2)}, {"san_pham": ["KHONG-CO"]}, {"ten": " "},
    {"bat_dau": "2026-12-29T08:00:00"}])
def test_nhap_sai_bi_tu_choi(app_that, qt, doi):
    assert qt.post(URL, json=_than(**doi)).status_code == 422


def test_sua_tat_xoa_va_trang_thai(app_that, qt):
    ma = qt.post(URL, json=_than()).json()["id"]
    assert qt.get(URL).json()["chuong_trinh"][0]["trang_thai"] == "dang_chay"
    assert qt.put(f"{URL}/{ma}", json=_than(bat=False)).status_code == 200
    assert qt.get(URL).json()["chuong_trinh"][0]["trang_thai"] == "dang_tat"
    assert qt.delete(f"{URL}/{ma}").status_code == 200
    assert qt.get(URL).json()["chuong_trinh"] == []
    assert qt.put(f"{URL}/{ma}", json=_than()).status_code == 404


def test_nhan_vien_khong_co_quyen_thi_khong_tao_duoc(app_that, qt):
    _, nv = _nhan_vien_moi(qt, "lan")
    assert nv.post(URL, json=_than()).status_code == 403


def test_cua_hang_dung_erp_thi_khoa(app_that, qt, monkeypatch):
    """Hai nơi cùng giữ khuyến mãi thì không biết đơn tính theo nơi nào."""
    from agent.commerce import danh_muc, khuyen_mai_nha as km

    qt.post(URL, json=_than())
    monkeypatch.setattr(danh_muc, "dung_erp_ngoai", lambda: True)
    assert qt.post(URL, json=_than()).status_code == 409
    assert _sql(app_that, km.dang_chay) == []


CC = [{"ten": "tra_cuu_san_pham", "ket_qua": {"tim_thay": True, "gia": 129000, "khuyen_mai": {
    "ten": "Tết sale", "bac": [{"mua_tu": 2, "giam_phan_tram": 10, "gia_moi_mon_sau_giam": 116100,
                                "tiet_kiem_moi_mon": 12900}]}}}]


@pytest.mark.parametrize("cau, chan", [
    ("Mua 2 sản phẩm giảm 10% ạ", False), ("Giá giảm còn 116.100đ mỗi thỏi ạ", False),
    ("Mỗi thỏi giảm 12.900đ ạ", False),
    ("Mua 2 sản phẩm giảm 30% ạ", True), ("Mua 2 giảm 10%, em giảm thêm 50% cho chị", True),
    ("Giảm còn 90.000đ ạ", True), ("Em tặng kèm quà cho chị", True)])
def test_luoi_chi_mo_dung_muc_shop_da_cai(cau, chan):
    from agent.commerce import kiem_soat_giao_dich as ks

    assert (ks.kiem_tra_hua_giam_gia(cau, CC) is not None) is chan


def _hong(loi="CSDL rớt"):
    async def f(*_a, **_k):
        raise RuntimeError(loi)
    return f


def test_het_khuyen_mai_giua_luc_bao_va_luc_chot_thi_hoi_lai_khach(app_that, qt):
    """Khách đồng ý 232.200đ thì không được lặng lẽ lên đơn 258.000đ."""
    from agent import db

    kq = _dat(app_that, ("Son dưỡng Mật Ong", 2), tong_da_bao=232200)
    assert kq["tao_duoc"] is False and kq["tong_tien_dung"] == 258000
    assert _sql(app_that, db.fetch, "SELECT id FROM orders") == []
    # Khách được lợi hơn lúc báo thì cứ lên đơn.
    qt.post(URL, json=_than())
    assert _dat(app_that, ("Son dưỡng Mật Ong", 2), tong_da_bao=258000)["tong_tien"] == 232200


def test_doc_hong_thi_khong_noi_la_het_khuyen_mai(app_that, qt, monkeypatch):
    from agent.commerce import khuyen_mai_nha as km

    monkeypatch.setattr(km, "dang_chay", _hong())
    assert _sql(app_that, km.doan_cho_cau_hoi, "có khuyến mãi không") == []


def test_danh_muc_hong_thi_van_tra_loi_khuyen_mai(app_that, qt, monkeypatch):
    from agent.commerce import danh_muc, khuyen_mai_nha as km

    qt.post(URL, json=_than(san_pham=["SON"]))
    monkeypatch.setattr(danh_muc, "lay_song", _hong())
    assert "SON" in _sql(app_that, km.doan_cho_cau_hoi, "có khuyến mãi không")[0]["noi_dung"]
    assert _sql(app_that, km.muc_dang_chay) == {}


def test_don_tay_khi_khong_doc_duoc_khuyen_mai_thi_bao_ro(app_that, qt, monkeypatch):
    from agent.commerce import khuyen_mai_nha as km, thao_tac_don

    monkeypatch.setattr(km, "dang_chay", _hong())
    with pytest.raises(thao_tac_don.LoiThaoTacDon) as e:
        _sql(app_that, thao_tac_don._tinh_gia_va_kiem_ton_thu_cong,
             [{"ma": "SON", "so_luong": 1, "don_gia_xac_nhan": None}], None)
    assert e.value.ma == 503 and "khuyến mãi" in str(e.value)


def test_hai_nguoi_cung_sua_thi_nguoi_sau_khong_ghi_de(app_that, qt):
    qt.post(URL, json=_than())
    [ct] = qt.get(URL).json()["chuong_trinh"]
    duong = f"{URL}/{ct['id']}"
    assert qt.put(duong, json=_than(ten="Người một", sua_luc=ct["sua_luc"])).status_code == 200
    r = qt.put(duong, json=_than(ten="Người hai", sua_luc=ct["sua_luc"]))
    assert r.status_code == 409 and "vừa được sửa" in r.json()["detail"]
    assert qt.get(URL).json()["chuong_trinh"][0]["ten"] == "Người một"


def test_han_va_cach_dem_dung_cho_tung_muc():
    """Hai chương trình trùng tên, khác hạn: lấy hạn gần hơn. Mỗi mức giữ cách đếm của nó."""
    from agent.commerce import khuyen_mai_nha as km

    som, muon = (datetime(2099, 1, d, tzinfo=timezone.utc) for d in (1, 9))
    kq = km.cho_san_pham({"ma": "SON", "gia": 100000}, [
        {"id": 1, "ten": "Sale", "san_pham": [], "bac": [{"mua_tu": 1, "giam": 5}], "ket_thuc": som},
        {"id": 2, "ten": "Sale", "san_pham": ["SON"], "bac": [{"mua_tu": 2, "giam": 20}], "ket_thuc": muon}])
    assert "01/01/2099" in kq["ket_thuc"] and kq["ten"] == "Sale"
    assert [b["cach_dem"] for b in kq["bac"]] == ["tổng số món trong đơn", "chỉ đếm các món thuộc chương trình"]


def test_chi_tiet_don_chuan_hoa_giu_ly_do_giam():
    from agent.commerce import don_hang_truy_van as dh

    [d] = dh._chuan_hoa_dong_san_pham_don([{"ma": "SON", "so_luong": 1, "don_gia": 95, "thanh_tien": 95,
                                          "gia_goc": 100, "giam_phan_tram": 5, "khuyen_mai": "Sale"}])
    assert (d["gia_goc"], d["giam_phan_tram"], d["khuyen_mai"]) == (100, 5, "Sale")
