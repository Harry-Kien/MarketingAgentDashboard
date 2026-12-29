"""
Danh mục sản phẩm nằm trong PostgreSQL; tệp `catalog.json` cũ được chuyển sang MỘT lần.

Điều nguy nhất khi đổi nơi lưu giá là còn hai nguồn: chỗ nào quên đọc nguồn mới
thì báo giá cũ mà không lỗi nào hiện. Các test ở đây canh đúng chuyện ấy.
"""
from __future__ import annotations

import asyncio
import json

import pytest

from tests.integration.ai.test_nghiem_thu_saas import _quan_tri_vao, _sql
from tests.integration.commerce.test_san_pham_nha import URL, _them, tep_danh_muc  # noqa: F401 — fixture

THAT = {
    "thuong_hieu": "Tiệm Mây",
    "san_pham": [
        {"ma": "Z-1", "ten": "Món Z", "gia": 90000, "ton_kho": 7, "so_cong_bo": "1/25/CBMP",
         "da_phu_hop": ["da mốc"]},
        {"ma": "A-1", "ten": "Món A", "gia": 50000, "ton_kho": 3},
    ],
    "ngung_ban": [{"ma": "CU-1", "ten": "Món cũ", "gia": 10000}],
    "don_hang": [],
}


def _dat_tep(tep, d) -> None:
    tep.write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")


def _doc(app):
    from agent.commerce import bang_san_pham

    return _sql(app, bang_san_pham.doc)


def test_tep_cu_chuyen_sang_nguyen_ven_ca_thu_tu_va_truong_la(app_that, tep_danh_muc):  # noqa: F811
    _dat_tep(tep_danh_muc, THAT)
    d = _doc(app_that)
    assert d["thuong_hieu"] == "Tiệm Mây" and d["san_pham"] == THAT["san_pham"]
    assert d["ngung_ban"] == THAT["ngung_ban"] and not d.get("du_lieu_mau")
    assert tep_danh_muc.exists(), "tệp cũ phải còn làm bản đối chiếu"


def test_da_chuyen_roi_thi_khong_ngo_toi_tep_nua(app_that, tep_danh_muc):  # noqa: F811
    from agent.commerce import danh_muc

    _dat_tep(tep_danh_muc, THAT)
    _doc(app_that)
    _dat_tep(tep_danh_muc, {**THAT, "san_pham": [{**THAT["san_pham"][0], "gia": 1}]})
    assert [x["gia"] for x in _sql(app_that, danh_muc.lay_song)["san_pham"]] == [90000, 50000]
    tep_danh_muc.unlink()
    assert len(_doc(app_that)["san_pham"]) == 2


def test_hai_tien_trinh_cung_chuyen_thi_chi_mot_lan(app_that, tep_danh_muc):  # noqa: F811
    from agent import db
    from agent.commerce import bang_san_pham

    _dat_tep(tep_danh_muc, THAT)

    async def cung_luc():
        return await asyncio.gather(*(bang_san_pham.doc() for _ in range(4)))

    truoc = _sql(app_that, db.fetchrow, "SELECT count(*) n FROM events WHERE kind='danh_muc.chuyen_tu_tep'")["n"]
    kq = _sql(app_that, cung_luc)
    assert all(k["san_pham"] == THAT["san_pham"] for k in kq)
    sau = _sql(app_that, db.fetchrow, "SELECT count(*) n FROM events WHERE kind='danh_muc.chuyen_tu_tep'")["n"]
    assert sau == truoc + 1


@pytest.mark.parametrize("hong", [
    "{hỏng",
    json.dumps({"thuong_hieu": "x"}),
])
def test_tep_cu_hong_thi_bao_loi_khong_chuyen_nua_voi(app_that, tep_danh_muc, hong):  # noqa: F811
    from agent import db

    qt = _quan_tri_vao(app_that)
    tep_danh_muc.write_text(hong, encoding="utf-8")
    assert qt.get(URL).status_code == 503
    assert _them(qt).status_code == 503, "thêm món mới lúc này là bỏ rơi cả danh mục cũ"
    assert _sql(app_that, db.fetchrow, "SELECT count(*) n FROM san_pham_nha")["n"] == 0
    assert _sql(app_that, db.fetchrow, "SELECT 1 FROM danh_muc_nha") is None


def test_ngung_ban_het_khong_lam_hang_mau_song_lai(app_that, tep_danh_muc):  # noqa: F811
    from agent.commerce import danh_muc

    qt = _quan_tri_vao(app_that)
    ma = _them(qt).json()["san_pham"]["ma"]
    qt.post(f"{URL}/{ma}/trang-thai", json={"ngung_ban": True})
    assert _sql(app_that, danh_muc.lay_song)["san_pham"] == []
    assert qt.get(URL).json()["la_hang_mau"] is False


def test_gia_doi_o_tien_trinh_khac_thi_ai_thay_ngay(app_that, tep_danh_muc):  # noqa: F811
    """Sửa thẳng CSDL = một tiến trình khác vừa lưu: ở đây không ai xoá bộ đệm giúp."""
    from agent import db
    from agent.commerce import danh_muc
    from agent.erp import nha_may

    qt = _quan_tri_vao(app_that)
    ma = _them(qt).json()["san_pham"]["ma"]
    assert _sql(app_that, danh_muc.lay_song)["san_pham"][0]["gia"] == 120000
    assert _sql(app_that, nha_may.cong().gia, ma).gia_ban == 120000
    _sql(app_that, db.execute, "UPDATE san_pham_nha SET gia = 99000 WHERE ma = $1", ma)
    assert _sql(app_that, danh_muc.lay_song)["san_pham"][0]["gia"] == 99000
    assert _sql(app_that, nha_may.cong().gia, ma).gia_ban == 99000


def test_csdl_loi_thi_khong_dem_hang_mau_ra_tu_van(app_that, tep_danh_muc, monkeypatch):  # noqa: F811
    from agent.ai_agent import tools
    from agent.commerce import bang_san_pham

    async def hong(*_a, **_k):
        raise OSError("CSDL rớt")

    monkeypatch.setattr(bang_san_pham, "_doc_bang", hong)
    kq = _sql(app_that, tools.run_tool, "tra_cuu_san_pham", {"ten": "kem"})
    assert kq.get("can_chuyen_nhan_vien") is True and not kq.get("san_pham"), kq


def test_ten_cua_hang_moi_vao_loi_ai_khong_can_khoi_dong_lai(app_that, tep_danh_muc):  # noqa: F811
    from agent.ai_agent import agent

    qt = _quan_tri_vao(app_that)
    assert _them(qt, ten_cua_hang="Tiệm Mây").status_code == 201
    assert "Tiệm Mây" in _sql(app_that, agent.loi_he_thong)


def test_hai_nguoi_them_cung_luc_khong_mat_mon_nao(app_that, tep_danh_muc):  # noqa: F811
    from agent.commerce import san_pham_nha

    async def cung_luc():
        return await asyncio.gather(*(
            san_pham_nha.tao({"ten": f"Son {i}", "gia": 1000}, ma="", so_luong=1, ten_cua_hang="")
            for i in range(5)))

    assert len({x["ma"] for x in _sql(app_that, cung_luc)}) == 5
    assert len(_doc(app_that)["san_pham"]) == 5


def test_mot_mon_sai_khong_chan_ca_danh_muc(app_that, tep_danh_muc):  # noqa: F811
    """Ô giá ghi "liên hệ" mà cả cửa hàng ngừng bán sau khi lên bản mới là hỏng nặng hơn chính ô ấy."""
    from agent import db
    from agent.commerce import danh_muc

    _dat_tep(tep_danh_muc, {"thuong_hieu": "x", "san_pham": [
        {"ma": "A", "ten": "a", "gia": 1000, "ton_kho": 1}, {"ma": "A", "ten": "trùng", "gia": 2, "ton_kho": 1},
        {"ma": "B", "ten": "b", "gia": "liên hệ", "ton_kho": 1}]})
    song = _sql(app_that, danh_muc.lay_song)["san_pham"]
    assert [(x["ma"], x["gia"]) for x in song] == [("A", 1000)], "món chưa rõ giá không được đưa ra"
    b = next(x for x in _doc(app_that)["san_pham"] if x["ma"] == "B")
    assert b["gia"] is None and b["gia_khong_doc_duoc"] == "liên hệ"
    nk = _sql(app_that, db.fetchrow,
              "SELECT detail FROM events WHERE kind='danh_muc.chuyen_tu_tep' ORDER BY id DESC LIMIT 1")
    assert len(nk["detail"]["can_xem_lai"]) == 2


def test_nhieu_nguoi_luu_hon_so_ket_noi_thi_khong_cho_nhau_mai(app_that, tep_danh_muc):  # noqa: F811
    from agent import db
    from agent.commerce import san_pham_nha

    async def cung_luc():
        so = db.pool().get_max_size() + 3
        await asyncio.wait_for(asyncio.gather(*(
            san_pham_nha.tao({"ten": f"Kem {i}", "gia": 1000}, ma="", so_luong=1, ten_cua_hang="")
            for i in range(so))), 20)
        return so

    so = _sql(app_that, cung_luc)
    assert len(_doc(app_that)["san_pham"]) == so


def test_nap_excel_giu_phan_tu_van_va_ngung_ban_mon_khong_con(app_that, tep_danh_muc):  # noqa: F811
    from agent import db
    from scripts.data.nap_catalog_tu_excel import ghi_danh_muc

    _dat_tep(tep_danh_muc, THAT)
    _doc(app_that)

    async def nap():
        async with db.pool().acquire() as conn, conn.transaction():
            return await ghi_danh_muc(conn, [{"ma": "Z-1", "ten": "Món Z", "gia": 95000, "ton_kho": 9},
                                             {"ma": "N-1", "ten": "Mới", "gia": 1000, "ton_kho": 2}], "")

    assert _sql(app_that, nap) == ["A-1"]
    d = _doc(app_that)
    assert d["thuong_hieu"] == "Tiệm Mây", "tệp không ghi thương hiệu thì giữ tên đang có"
    z = d["san_pham"][0]
    assert (z["ma"], z["gia"], z["so_cong_bo"]) == ("Z-1", 95000, "1/25/CBMP")
    assert [x["ma"] for x in d["san_pham"]] == ["Z-1", "N-1"]
    assert {x["ma"] for x in d["ngung_ban"]} == {"CU-1", "A-1"}


def test_dong_la_trong_tep_cu_khong_chan_viec_chuyen(app_that, tep_danh_muc):  # noqa: F811
    """`null` lẫn trong danh sách, giá lẻ, giá `true`: bỏ hoặc để trống, KHÔNG đoán thành một mức giá."""
    _dat_tep(tep_danh_muc, {"san_pham": [
        None, "x", {"ma": "A", "ten": "a", "gia": 1000.0}, {"ma": "B", "ten": "b", "gia": True},
        {"ma": "C", "ten": "c", "gia": 1999.5}, {"ma": "D", "ten": "d", "gia": -1}], "ngung_ban": [3]})
    assert [(x["ma"], x["gia"]) for x in _doc(app_that)["san_pham"]] == [
        ("A", 1000), ("B", None), ("C", None), ("D", None)]


def test_mon_khong_ghi_ton_van_duoc_dua_ra_theo_ton_song(app_that, tep_danh_muc):  # noqa: F811
    from agent import db
    from agent.commerce import danh_muc

    _dat_tep(tep_danh_muc, {"san_pham": [{"ma": "KT-1", "ten": "a", "gia": 1000}]})
    _doc(app_that)
    _sql(app_that, db.execute, "INSERT INTO ton_kho (ma, so_luong) VALUES ('KT-1', 6) "
                               "ON CONFLICT (ma) DO UPDATE SET so_luong = 6")
    assert [(x["ma"], x["ton_kho"]) for x in _sql(app_that, danh_muc.lay_song)["san_pham"]] == [("KT-1", 6)]


def test_excel_trung_ma_hang_mau_khong_thua_huong_ton_cua_mau(app_that, tep_danh_muc):  # noqa: F811
    from agent import db
    from agent.commerce import kho
    from scripts.data.nap_catalog_tu_excel import ghi_danh_muc

    ma = _doc(app_that)["san_pham"][0]["ma"]
    _sql(app_that, db.execute, "DELETE FROM kho_bien_dong WHERE ma = $1", ma)
    _sql(app_that, db.execute, "INSERT INTO ton_kho (ma, so_luong) VALUES ($1, 777) "
                               "ON CONFLICT (ma) DO UPDATE SET so_luong = 777", ma)

    async def nap():
        async with db.pool().acquire() as conn, conn.transaction():
            await ghi_danh_muc(conn, [{"ma": ma, "ten": "Hàng thật", "gia": 1000, "ton_kho": 2}], "Tiệm")

    _sql(app_that, nap)
    assert _sql(app_that, kho.lay, ma) == 2


def test_tep_cu_khong_mo_duoc_thi_503_khong_phai_500(app_that, tep_danh_muc):  # noqa: F811
    qt = _quan_tri_vao(app_that)
    tep_danh_muc.mkdir()          # có mặt nhưng không đọc được, trên mọi hệ điều hành
    assert qt.get(URL).status_code == 503
