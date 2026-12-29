"""
Chủ cửa hàng tự thêm sản phẩm trên dashboard khi KHÔNG dùng ERPNext.

Trước bản này nút "+ Thêm sản phẩm" chỉ gọi API của ERPNext: ở chế độ mặc định
nó trả 503, và cách duy nhất để có hàng là sửa `data/catalog.json` bằng tay trên
máy chủ. Các test đi qua API thật, CSDL thật.
"""
from __future__ import annotations

import json

import pytest

from tests.integration.ai.test_nghiem_thu_saas import _nhan_vien_moi, _quan_tri_vao, _sql

URL = "/api/san-pham-nha"
JPEG = b"\xff\xd8\xff\xe0" + b"0" * 200


@pytest.fixture
def tep_danh_muc(app_that, tmp_path, monkeypatch):
    """
    Cửa hàng chưa nhập món nào. Trả đường dẫn tệp của BẢN CŨ (chưa tồn tại).

    Bảng danh mục là chung cho cả bộ test nên phải dọn trước và sau.
    """
    from agent import db
    from agent.commerce import anh_san_pham, bang_san_pham
    from agent.erp import nha_may

    def don():
        _sql(app_that, db.execute, "TRUNCATE san_pham_nha, danh_muc_nha")
        nha_may.cong().xoa_cache()

    tep = tmp_path / "catalog.json"
    monkeypatch.setattr(bang_san_pham, "CATALOG_PATH", tep)
    monkeypatch.setattr(anh_san_pham, "ANH_DIR", tmp_path / "products")
    don()
    yield tep
    don()


def _so_mon(app) -> int:
    from agent import db

    return _sql(app, db.fetchrow, "SELECT count(*) n FROM san_pham_nha")["n"]


def _them(qt, **doi):
    than = {"ten": "Son dưỡng Mật Ong", "gia": 120000, "so_luong": 15, **doi}
    return qt.post(URL, json=than)


def test_them_mot_san_pham_chi_can_ten_va_gia(app_that, tep_danh_muc):
    from agent.commerce import danh_muc, kho

    qt = _quan_tri_vao(app_that)
    r = _them(qt)
    assert r.status_code == 201, r.text
    sp = r.json()["san_pham"]
    assert sp["ma"] and sp["ma"].isascii(), "mã phải tự sinh, không bắt người nhập nghĩ"
    # AI đọc được ngay: đúng đường công cụ của AI dùng để tra hàng.
    song = _sql(app_that, danh_muc.lay_song)["san_pham"]
    assert [(x["ten"], x["gia"], x["ton_kho"]) for x in song] == [("Son dưỡng Mật Ong", 120000, 15)]
    # Kho có tồn và sổ biến động có dòng nhập.
    assert _sql(app_that, kho.lay, sp["ma"]) == 15
    assert _sql(app_that, kho.so_bien_dong, sp["ma"], 10)[0]["thay_doi"] == 15


def test_hang_mau_bien_mat_khi_co_hang_that(app_that, tep_danh_muc):
    from agent import db

    qt = _quan_tri_vao(app_that)
    truoc = qt.get(URL).json()
    assert truoc["la_hang_mau"] and truoc["san_pham"]
    mau = truoc["san_pham"][0]["ma"]
    _sql(app_that, db.execute,
         "INSERT INTO ton_kho (ma, so_luong) VALUES ($1, 9) ON CONFLICT (ma) DO NOTHING", mau)
    assert _them(qt, ten_cua_hang="Tiệm Mây").status_code == 201
    sau = qt.get(URL).json()
    assert not sau["la_hang_mau"] and sau["ten_cua_hang"] == "Tiệm Mây"
    assert [x["ten"] for x in sau["san_pham"]] == ["Son dưỡng Mật Ong"]
    assert _sql(app_that, db.fetchrow, "SELECT 1 FROM ton_kho WHERE ma = $1", mau) is None


def test_trung_ten_bi_chan_nen_bam_hai_lan_khong_ra_hai_mon(app_that, tep_danh_muc):
    qt = _quan_tri_vao(app_that)
    assert _them(qt).status_code == 201
    r = _them(qt, ten="son duong mat ong")
    assert r.status_code == 409 and "đã có" in r.json()["detail"]
    assert _them(qt, dung_tich="10g").status_code == 201, "khác quy cách là món khác"
    ma = [x["ma"] for x in qt.get(URL).json()["san_pham"]]
    assert len(set(ma)) == 2


@pytest.mark.parametrize("doi", [{"ten": "  "}, {"gia": 0}, {"gia": -5}, {"so_luong": -1}, {"ma": "../x"}])
def test_nhap_sai_bi_tu_choi(app_that, tep_danh_muc, doi):
    qt = _quan_tri_vao(app_that)
    assert _them(qt, **doi).status_code == 422
    assert _so_mon(app_that) == 0


def test_sua_giu_nguyen_truong_la_va_chan_de_len_nhau(app_that, tep_danh_muc):
    from agent import db
    from agent.commerce import bang_san_pham

    qt = _quan_tri_vao(app_that)
    ma = _them(qt).json()["san_pham"]["ma"]
    _sql(app_that, db.execute, "UPDATE san_pham_nha SET thong_tin = thong_tin || $1", {"so_cong_bo": "123/25/CBMP"})
    sp = qt.get(URL).json()["san_pham"][0]
    than = {"ten": sp["ten"], "gia": 135000, "phien_ban": sp["phien_ban"], "thanh_phan_chinh": ["Mật ong"]}
    assert qt.put(f"{URL}/{ma}", json=than).status_code == 200
    con = _sql(app_that, bang_san_pham.doc)["san_pham"][0]
    assert con["gia"] == 135000 and con["so_cong_bo"] == "123/25/CBMP"
    assert con["thanh_phan_chinh"] == ["Mật ong"]
    # Người thứ hai còn mở bản cũ: không được lặng lẽ ghi đè.
    assert qt.put(f"{URL}/{ma}", json={**than, "gia": 1000}).status_code == 409


def test_gia_moi_toi_ai_ngay_khong_cho_het_bo_dem(app_that, tep_danh_muc):
    from agent.commerce import danh_muc

    qt = _quan_tri_vao(app_that)
    sp = _them(qt).json()["san_pham"]
    assert _sql(app_that, danh_muc.lay_song)["san_pham"][0]["gia"] == 120000
    qt.put(f"{URL}/{sp['ma']}", json={"ten": sp["ten"], "gia": 99000, "phien_ban": sp["phien_ban"]})
    assert _sql(app_that, danh_muc.lay_song)["san_pham"][0]["gia"] == 99000


def test_ngung_ban_thi_ai_khong_thay_ma_kho_van_biet_ten(app_that, tep_danh_muc):
    from agent.commerce import danh_muc

    qt = _quan_tri_vao(app_that)
    ma = _them(qt).json()["san_pham"]["ma"]
    assert qt.post(f"{URL}/{ma}/trang-thai", json={"ngung_ban": True}).status_code == 200
    assert _sql(app_that, danh_muc.lay_song)["san_pham"] == []
    assert next(x for x in qt.get("/api/kho").json()["san_pham"] if x["ma"] == ma)["ten"] == "Son dưỡng Mật Ong"
    assert qt.get(URL).json()["san_pham"][0]["ngung_ban"] is True
    assert qt.post(f"{URL}/{ma}/trang-thai", json={"ngung_ban": False}).status_code == 200
    assert _sql(app_that, danh_muc.lay_song)["san_pham"][0]["ma"] == ma


@pytest.mark.parametrize("that, gui_duoc", [("true", True), ("false", False)])
def test_anh_chi_gui_khach_khi_nguoi_tai_noi_la_anh_that(app_that, tep_danh_muc, that, gui_duoc):
    from agent.commerce import anh_san_pham as a

    qt = _quan_tri_vao(app_that)
    ma = _them(qt).json()["san_pham"]["ma"]
    r = app_that.post(f"{URL}/{ma}/anh", files={"file": ("a.jpg", JPEG, "image/jpeg")},
                      data={"la_anh_that": that}, cookies=_cookie(qt))
    assert r.status_code == 200, r.text
    assert a._anh_san_pham(ma).read_bytes() == JPEG
    assert a._duoc_gui_anh(a._nguon_anh(ma), False)[0] is gui_duoc
    assert qt.get(f"/api/san-pham/{ma}/anh").status_code == 200


def test_tep_khong_phai_jpeg_bi_tu_choi(app_that, tep_danh_muc):
    qt = _quan_tri_vao(app_that)
    ma = _them(qt).json()["san_pham"]["ma"]
    for noi_dung in (b"<html>", b"\xff\xd8\xff" + b"0" * (5 * 1024 * 1024)):
        r = app_that.post(f"{URL}/{ma}/anh", files={"file": ("a.jpg", noi_dung, "image/jpeg")},
                          data={"la_anh_that": "true"}, cookies=_cookie(qt))
        assert r.status_code in (413, 422)


def test_nhan_vien_thuong_xem_duoc_khong_them_duoc(app_that, tep_danh_muc):
    qt = _quan_tri_vao(app_that)
    _, nv = _nhan_vien_moi(qt, "lan")
    assert nv.get(URL).status_code == 200
    assert _them(nv).status_code == 403


def test_danh_muc_hong_thi_bao_loi_khong_ghi_de(app_that, tep_danh_muc):
    qt = _quan_tri_vao(app_that)
    tep_danh_muc.write_text("{hỏng", encoding="utf-8")
    assert _them(qt).status_code == 503
    assert tep_danh_muc.read_text(encoding="utf-8") == "{hỏng"


@pytest.mark.parametrize("nguon", ["erpnext", "odoo"])
def test_cua_hang_lay_gia_tu_erp_thi_khoa(app_that, tep_danh_muc, monkeypatch, nguon):
    """Giá do ERP giữ: nhận sản phẩm vào tệp là nhận một mức giá không ai dùng."""
    from agent.config import settings

    qt = _quan_tri_vao(app_that)
    monkeypatch.setattr(settings, "erp_loai", nguon)
    assert _them(qt).status_code == 409
    assert qt.get(URL).status_code == 409
    assert _so_mon(app_that) == 0


def test_danh_muc_mang_co_du_lieu_mau_cung_la_hang_mau(app_that, tep_danh_muc):
    """Tệp catalog.json có thật nhưng mang cờ mẫu: thêm món thật mà giữ lại thì
    AI chào khách những món cửa hàng không có. Tệp ấy để nguyên trên đĩa."""
    mau = {"du_lieu_mau": True, "thuong_hieu": "Mẫu", "san_pham": [{"ma": "M-1", "ten": "Món mẫu", "gia": 1000}]}
    tep_danh_muc.write_text(json.dumps(mau), encoding="utf-8")
    qt = _quan_tri_vao(app_that)
    assert _them(qt).status_code == 201
    assert _them(qt, ten="Món hai").status_code == 201
    d = qt.get(URL).json()
    assert not d["la_hang_mau"] and [x["ten"] for x in d["san_pham"]] == ["Son dưỡng Mật Ong", "Món hai"]
    assert json.loads(tep_danh_muc.read_text(encoding="utf-8")) == mau


def test_khong_dung_lai_ma_hang_mau(app_that, tep_danh_muc):
    """Trùng mã mẫu là món mới thừa hưởng số tồn bịa của hàng mẫu."""
    qt = _quan_tri_vao(app_that)
    mau = qt.get(URL).json()["san_pham"][0]["ma"]
    assert _them(qt, ma=mau).status_code == 409


@pytest.mark.parametrize("da_co", [False, True])
def test_loi_kho_thi_khong_de_lai_san_pham_nua_voi(app_that, tep_danh_muc, monkeypatch, da_co):
    """Lưu tên mà hỏng tồn kho: người nhập thấy lỗi, bấm lại thì bị báo trùng."""
    from agent.commerce import bang_san_pham, kho

    qt = _quan_tri_vao(app_that)
    if da_co:
        assert _them(qt, ten="Món cũ").status_code == 201
    truoc = _sql(app_that, bang_san_pham.doc)

    async def hong(*a, **k):
        raise RuntimeError("CSDL rớt")

    with monkeypatch.context() as m:
        m.setattr(kho, "nhap_hang", hong)
        r = _them(qt)
        assert r.status_code == 503 and "chưa lưu" in r.json()["detail"].lower()
    assert _sql(app_that, bang_san_pham.doc) == truoc
    r = _them(qt)
    assert r.status_code == 201 and r.json()["san_pham"]["ton"] == 15


def test_sua_thieu_truong_khong_xoa_chi_tiet_cu(app_that, tep_danh_muc):
    qt = _quan_tri_vao(app_that)
    sp = _them(qt, cach_dung="Thoa mỏng").json()["san_pham"]
    r = qt.put(f"{URL}/{sp['ma']}", json={"ten": sp["ten"], "gia": 1000, "phien_ban": sp["phien_ban"]})
    assert r.json()["san_pham"]["cach_dung"] == "Thoa mỏng"


def test_doi_anh_hong_giua_chung_thi_con_anh_cu(app_that, tep_danh_muc, monkeypatch):
    from agent.commerce import anh_san_pham as a, san_pham_nha

    qt = _quan_tri_vao(app_that)
    ma = _them(qt).json()["san_pham"]["ma"]
    _sql(app_that, san_pham_nha.luu_anh, ma, JPEG, True)

    def hong(*_a):
        raise OSError("đĩa đầy")

    monkeypatch.setattr(san_pham_nha.os, "replace", hong)
    with pytest.raises(OSError):
        _sql(app_that, san_pham_nha.luu_anh, ma, JPEG + b"moi", True)
    assert a._anh_san_pham(ma).read_bytes() == JPEG


def test_chi_co_ten_va_gia_thi_ai_bao_gia_nhung_khong_tu_goi_y(app_that, tep_danh_muc):
    """Biết tên và giá mà đem khuyên khách là khuyên không có căn cứ."""
    from agent.ai_agent import tools
    from agent.commerce import danh_muc

    qt = _quan_tri_vao(app_that)
    sp = _them(qt).json()["san_pham"]
    assert sp["du_tu_van"] is False
    ds = _sql(app_that, danh_muc.lay_song)["san_pham"]
    assert _sql(app_that, tools._goi_y_san_pham, {"nhu_cau": "son dưỡng"}, ds)["so_luong"] == 0
    r = qt.put(f"{URL}/{sp['ma']}", json={"ten": sp["ten"], "gia": sp["gia"], "phien_ban": sp["phien_ban"],
                                          "van_de_ho_tro": ["khô môi"]})
    assert r.json()["san_pham"]["du_tu_van"] is True
    ds = _sql(app_that, danh_muc.lay_song)["san_pham"]
    assert _sql(app_that, tools._goi_y_san_pham, {"nhu_cau": "son dưỡng"}, ds)["so_luong"] == 1


def test_ngung_ban_co_dong_nhat_ky_rieng(app_that, tep_danh_muc):
    from agent import db

    qt = _quan_tri_vao(app_that)
    ma = _them(qt).json()["san_pham"]["ma"]
    qt.post(f"{URL}/{ma}/trang-thai", json={"ngung_ban": True})
    assert _sql(app_that, db.fetchrow, "SELECT 1 FROM events WHERE kind='san_pham.doi_trang_thai'")


def _cookie(ng) -> dict:
    from agent.api.routes import TEN_COOKIE

    return {TEN_COOKIE: ng.token}
