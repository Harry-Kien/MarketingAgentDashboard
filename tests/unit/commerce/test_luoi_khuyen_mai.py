"""Lưới lời hứa: mức giảm AI nói phải đúng SẢN PHẨM, đúng SỐ MÓN, đúng LOẠI số."""
from __future__ import annotations

from datetime import datetime, timezone

import pytest

from agent.ai_agent import agent as ag
from agent.commerce import khuyen_mai_nha as km
from agent.commerce import kiem_soat_giao_dich as ks
from agent.tri_thuc import rag

SON = {"ma": "SON", "ten": "Son Mật Ong", "gia": 129000}
KEM = {"ma": "KEM", "ten": "Kem Oải Hương", "gia": 90000}


def _ct(san_pham=(), bac=((1, 5), (2, 10)), ten="Ưu đãi Tết") -> dict:
    return {"ten": ten, "san_pham": list(san_pham), "bac": [{"mua_tu": m, "giam": g} for m, g in bac],
            "ket_thuc": datetime(2099, 1, 1, tzinfo=timezone.utc)}


def _tra(*sp, ds=None) -> list[dict]:
    ds = [_ct()] if ds is None else ds
    return [{"ten": "goi_y_san_pham", "ket_qua": {"san_pham": [
        {**s, **({"khuyen_mai": k} if (k := km.cho_san_pham(s, ds)) else {})} for s in sp]}}]


def _chan(cau, cc=(), **kw) -> bool:
    return ks.kiem_tra_hua_giam_gia(cau, cc, **kw) is not None


@pytest.mark.parametrize("cau", [
    "Son Mật Ong mua 1 giảm 5%, mua 2 giảm 10% ạ",
    "Giảm 5% khi mua 1 món, giảm 10% khi mua 2 món ạ",
    "Mua 1 son và 1 kem thì giảm 10% ạ", "Chị mua thêm 1 món nữa là được giảm 10% ạ",
    "Mua 3 món cũng giảm 10% ạ", "Mua 2 thỏi thì giảm còn 116.100đ mỗi thỏi ạ",
    "Mua 2 thỏi thì mỗi thỏi giảm 12.900đ ạ", "Mua 2 thỏi thì tổng giảm 25.800đ ạ"])
def test_noi_dung_thi_cho_qua(cau):
    assert not _chan(cau, _tra(SON))


@pytest.mark.parametrize("cau", [
    # Giá thật đứng trước không được che cho giá bịa đứng sau.
    "Son giảm còn 116.100đ, riêng chị giảm còn 50.000đ",
    "Giảm thêm 10% cho chị ạ", "Em giảm riêng 10% ạ", "Mua 2 giảm 10%, em bớt thêm 10%",
    "Mua 2 giảm 10% nữa ạ", "Mua 2 giảm 10% cộng thêm 10% ạ",
    # 12.900 là tiền ĐƯỢC BỚT, không phải giá bán. 116.100 thì ngược lại.
    "Giảm còn 12.900đ ạ", "Giảm ngay 116.100đ ạ",
    "Mua 1 món giảm 10% ạ", "Giảm 10% khi mua 1 món ạ", "Mua 1 thỏi giảm còn 116.100đ ạ"])
def test_noi_sai_thi_chan(cau):
    assert _chan(cau, _tra(SON))


def test_muc_giam_cua_mon_nay_khong_noi_cho_mon_khac():
    cc = _tra(SON, KEM, ds=[_ct(["SON"])])
    assert not _chan("Son Mật Ong mua 2 giảm 10%, còn Kem Oải Hương giá thường ạ", cc)
    assert _chan("Kem Oải Hương mua 2 giảm 10% ạ", cc)
    assert _chan("Mua 2 món bất kỳ giảm 10% ạ", cc)


def test_luot_sau_khong_tra_lai_thi_doi_chieu_theo_mon_dang_noi():
    muc = km.muc_theo_mon([SON, KEM], [_ct(["SON"])])
    cau = "Dạ mua 2 thì giảm 10% ạ"
    assert _chan(cau)
    assert not _chan(cau, dang_chay=muc, ngu_canh=["Son Mật Ong giá 129.000đ", "2 cái thì sao"])
    assert _chan(cau, dang_chay=muc, ngu_canh=["Son Mật Ong giá 129.000đ", "Kem Oải Hương thì sao"])
    assert _chan(cau, dang_chay=muc)
    assert not _chan(cau, dang_chay=km.muc_theo_mon([SON, KEM], [_ct()]))


def test_liet_ke_hai_chuong_trinh():
    muc = km.muc_theo_mon([SON, KEM], [_ct(["SON"]), _ct(["KEM"], ((1, 20),), "Xả kho")])
    assert not _chan("Son Mật Ong:\n- mua 2 giảm 10%\nKem Oải Hương:\n- giảm 20%", dang_chay=muc)
    assert _chan("Son Mật Ong:\n- mua 2 giảm 20%", dang_chay=muc)


def _doan(diem, nguon=None):
    return rag.Passage(doc_title="x", content="y", score=diem, source=nguon)


@pytest.mark.parametrize("cau, diem", [
    ("Shop ơi, có khuyến mãi không ạ?", 0.95), ("Son này có giảm giá không", 0.95),
    # Chen chữ "khuyến mãi" không được làm câu y tế thành "có căn cứ".
    ("Có khuyến mãi không, da em đang viêm nặng dùng được không", 0.2),
    ("Shop có sale không và em bị dị ứng cồn thì dùng được không", 0.2)])
def test_doan_khuyen_mai_khong_nang_do_tin_cay_cho_cau_khac(cau, diem):
    ds = [_doan(0.95, km.NGUON), _doan(0.2)]
    assert ag._confidence(ds, False, cau) == diem


def test_km_la_ki_lo_met_thi_khong_phai_hoi_khuyen_mai():
    assert km._HOI_KHUYEN_MAI.search("shop co km khong")
    assert not km._HOI_KHUYEN_MAI.search("nha em cach shop 5 km")
