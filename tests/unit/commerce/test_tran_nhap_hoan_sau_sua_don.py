"""
Trần nhập hàng hoàn phải tính số RÒNG đơn đang giữ — `ban` cộng `sua_don`.

Lỗi: ba chỗ tính "đã bán" bằng tổng |`ban`| và bỏ qua dòng `sua_don`, trong khi
`kho.tra_hang` (hoàn tự động khi huỷ) đã tính ròng. Hai nửa của cùng một sổ đếm
hai kiểu:

  · đơn 3 chai sửa còn 1 (2 chai ĐÃ về kho lúc sửa) rồi khách trả hàng → trần
    vẫn là 3: nhập hoàn đủ 3 là kho thừa 2 chai không có trên kệ;
  · đơn 1 chai sửa lên 3 rồi hoàn về → trần chỉ là 1: 2 chai có thật trên kệ
    không nhập lại được, kho thiếu vĩnh viễn.

Không lỗi nào nổ. Kho lệch, và sổ thì nói mọi thứ đều khớp.

Ở đây KHÔNG có Postgres: sổ `kho_bien_dong` là một danh sách trong bộ nhớ, và
đồ giả chỉ hiểu đúng ba dạng câu hỏi mà `kho.py` đặt ra — câu lạ thì nổ. Bản
chạy câu SQL thật: tests/integration/commerce/test_nhap_hoan_sau_sua_don.py.
"""
from __future__ import annotations

import asyncio
import re

import pytest

from agent.commerce import kho

MA_DON, MA = "DH-SUA-1", "SP-A"
LY_DO_HOAN = sorted(kho.LY_DO_HOAN)


class SoGia:
    """`kho_bien_dong` + `ton_kho` + `orders` giả, vừa đủ cho ba hàm nhập hoàn."""

    def __init__(self, dong: list[tuple[int, str]], *, don: dict | None = None, ton: int = 10):
        self.dong = dong                  # [(thay_doi, ly_do)] của (MA_DON, MA)
        self.don = don
        self.ton = ton

    async def fetchrow(self, sql: str, *a):
        if "FROM ton_kho" in sql:
            return {"so_luong": self.ton}
        if "FROM orders" in sql:
            return self.don
        assert "FROM kho_bien_dong" in sql and a[:2] == (MA_DON, MA), sql
        if len(a) >= 3:
            ly_do = set(a[2])
        else:
            (mot,) = re.findall(r"ly_do = '(\w+)'", sql)
            ly_do = {mot}
        chon = [td for td, ld in self.dong if ld in ly_do]
        if "ABS(thay_doi)" in sql:
            return {"n": sum(abs(td) for td in chon)}
        if "-SUM(thay_doi)" in sql:
            return {"n": -sum(chon)}
        assert "SUM(thay_doi)" in sql, sql
        return {"n": sum(chon)}


def chay(coro):
    return asyncio.run(coro)


def _con_duoc_hoan(so: SoGia, so_luong: int):
    return chay(kho._con_duoc_hoan(
        conn=so, ma_don_sach=MA_DON, ma=MA, ly_do_tinh=LY_DO_HOAN, so_luong=so_luong))


BA_SUA_CON_MOT = [(-3, "ban"), (+2, "sua_don")]       # giữ ròng 1
MOT_SUA_LEN_BA = [(-1, "ban"), (-2, "sua_don")]       # giữ ròng 3
DON_HOAN_VE = {"id": 1, "ma_don": MA_DON, "trang_thai": "da_huy",
               "trang_thai_giao_hang": "returned", "van_don_da_lay_hang": True,
               "yeu_cau_doi_tra_luc": None}


def test_don_ba_sua_con_mot_chi_duoc_nhap_hoan_mot():
    with pytest.raises(kho.LoiNhapHangHoan) as e:
        _con_duoc_hoan(SoGia(BA_SUA_CON_MOT), 3)
    assert e.value.ma == 409 and "1/1" in e.value.thong_diep
    with pytest.raises(kho.LoiNhapHangHoan):
        _con_duoc_hoan(SoGia(BA_SUA_CON_MOT), 2)
    assert _con_duoc_hoan(SoGia(BA_SUA_CON_MOT), 1) == (1, 0)


def test_don_mot_sua_len_ba_duoc_nhap_hoan_du_ba():
    """Chiều ngược của cùng lỗi: hàng có thật trên kệ mà không nhập lại được."""
    assert _con_duoc_hoan(SoGia(MOT_SUA_LEN_BA), 3) == (3, 0)
    with pytest.raises(kho.LoiNhapHangHoan):
        _con_duoc_hoan(SoGia(MOT_SUA_LEN_BA), 4)


def test_da_hoan_mot_phan_thi_tran_la_phan_rong_con_lai():
    so = SoGia([(-5, "ban"), (+2, "sua_don"), (+1, "hoan_hang")])     # giữ 3, đã hoàn 1
    assert _con_duoc_hoan(so, 2) == (3, 1)
    with pytest.raises(kho.LoiNhapHangHoan) as e:
        _con_duoc_hoan(so, 3)
    assert "2/3" in e.value.thong_diep


def test_sua_ve_khong_thi_khong_con_gi_de_hoan():
    with pytest.raises(kho.LoiNhapHangHoan) as e:
        _con_duoc_hoan(SoGia([(-2, "ban"), (+2, "sua_don")]), 1)
    assert e.value.ma == 409


def test_don_khong_sua_van_tinh_nhu_cu():
    assert _con_duoc_hoan(SoGia([(-3, "ban")]), 3) == (3, 0)


def test_man_kiem_tra_truoc_khi_nhap_bao_cung_con_so_voi_luc_nhap(monkeypatch):
    """`thong_tin_nhap_hoan` (màn hình) và `_con_duoc_hoan` (lúc ghi) lệch nhau là người bấm bị 409 khó hiểu."""
    so = SoGia(BA_SUA_CON_MOT, don=DON_HOAN_VE)
    monkeypatch.setattr(kho.db, "fetchrow", so.fetchrow)
    tt = chay(kho.thong_tin_nhap_hoan(MA, MA_DON))
    assert (tt["du_dieu_kien"], tt["da_ban"], tt["da_hoan"], tt["con_lai"]) == (True, 1, 0, 1)

    so_len = SoGia(MOT_SUA_LEN_BA, don=DON_HOAN_VE)
    monkeypatch.setattr(kho.db, "fetchrow", so_len.fetchrow)
    tt = chay(kho.thong_tin_nhap_hoan(MA, MA_DON))
    assert (tt["da_ban"], tt["con_lai"]) == (3, 3)


def test_bam_lap_cung_khoa_tra_lai_con_so_rong():
    so = SoGia(BA_SUA_CON_MOT + [(+1, "hoan_hang")], ton=8)
    kq = chay(kho._ket_qua_lan_nhap_truoc(
        cu={"id": 7, "ma": MA, "ma_don": MA_DON, "thay_doi": 1},
        ma=MA, ma_don_sach=MA_DON, conn=so, ly_do_tinh=LY_DO_HOAN))
    assert (kq["da_ban"], kq["da_hoan"], kq["con_lai"]) == (1, 1, 0)
    assert kq["da_nhap_tu_truoc"] is True and kq["ton_moi"] == 8


def test_ba_cho_va_tra_hang_dung_chung_mot_tap_ly_do_giu():
    """Thêm một lý do giữ hàng mới mà chỉ một nửa biết thì hai nửa lại đếm hai kiểu."""
    import inspect

    assert kho.LY_DO_GIU == {"ban", "sua_don"}
    nguon = inspect.getsource(kho)
    assert "ly_do = 'ban'" not in nguon, "còn chỗ tính 'đã bán' chỉ bằng dòng `ban`"
    for ham in (kho._con_duoc_hoan, kho._ket_qua_lan_nhap_truoc, kho.thong_tin_nhap_hoan):
        assert "_da_giu_rong(" in inspect.getsource(ham), ham.__name__
    assert "LY_DO_GIU" in inspect.getsource(kho._da_giu_rong)
    assert "LY_DO_GIU" in inspect.getsource(kho.tra_hang)
