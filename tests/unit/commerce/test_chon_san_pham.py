"""
Chọn ĐÚNG MỘT sản phẩm cho cái tên khách gõ — hoặc không chọn gì.

Lỗi đo được trên danh mục thật (12.2026): "kem tẩy lông" là chuỗi con của bốn
tên hàng giá khác nhau, cả bốn được 1.0 điểm, và mã lấy món ĐỨNG ĐẦU danh mục.
Ở `tra_cuu_san_pham` đó là báo nhầm giá; ở `tao_don_hang` đó là chốt nhầm món,
nhầm tiền, mà không dòng nhật ký nào ghi lại vì với mã thì mọi thứ đều "khớp".

Hàm thuần, không CSDL, không model.
"""
from __future__ import annotations

import inspect
import json
from pathlib import Path

import pytest

from agent.commerce import tim_san_pham as t

ROOT = Path(__file__).resolve().parents[3]

TOAN_THAN = {"ma": "KTL01", "ten": "Kem tẩy lông toàn thân Silk Touch", "gia": 189000}
NHAY_CAM = {"ma": "KTL02", "ten": "Kem tẩy lông vùng nhạy cảm Gentle Care", "gia": 229000}
SERUM = {"ma": "SR01", "ten": "Serum làm chậm mọc lông", "gia": 259000}


def test_mot_mon_khop_thi_nhan_mon_do():
    sp, ung_vien = t.chon_san_pham("serum", [TOAN_THAN, NHAY_CAM, SERUM])
    assert sp is SERUM and ung_vien == []


def test_hai_mon_cung_diem_tuyet_doi_la_mo_ho():
    """Chính ca "kem tẩy lông": chuỗi con của cả hai tên, cả hai đều 1.0 điểm."""
    sp, ung_vien = t.chon_san_pham("kem tẩy lông", [TOAN_THAN, NHAY_CAM, SERUM])
    assert sp is None, "hoà điểm mà vẫn chọn = lấy món đứng đầu danh mục"
    assert ung_vien == [TOAN_THAN, NHAY_CAM]


def test_khong_dau_van_mo_ho_nhu_co_dau():
    sp, ung_vien = t.chon_san_pham("kem tay long", [TOAN_THAN, NHAY_CAM])
    assert sp is None and len(ung_vien) == 2


def test_hoa_diem_duoi_tuyet_doi_cung_la_mo_ho():
    a = {"ma": "A1", "ten": "Serum Vitamin C 10%", "gia": 1}
    b = {"ma": "B1", "ten": "Serum Vitamin C 15%", "gia": 2}
    sp, ung_vien = t.chon_san_pham("serum vitamin c 20%", [a, b])
    assert sp is None and ung_vien == [a, b]


def test_ten_khop_chinh_xac_thang_mon_chi_chua_no():
    """
    "Kem tẩy lông" là TÊN ĐẦY ĐỦ của một món và là chuỗi con của món kia. Coi
    là mơ hồ thì món tên ngắn không bao giờ đặt được: gõ đúng từng chữ vẫn bị
    hỏi lại, mãi mãi.
    """
    ngan = {"ma": "K1", "ten": "Kem tẩy lông", "gia": 150000}
    dai = {"ma": "K2", "ten": "Kem tẩy lông vùng kín", "gia": 220000}
    for danh_muc in ([ngan, dai], [dai, ngan]):          # không phụ thuộc thứ tự
        sp, ung_vien = t.chon_san_pham("kem tay long", danh_muc)
        assert sp is ngan and ung_vien == []


def test_ma_khop_chinh_xac_thang_ma_chi_chua_no():
    a = {"ma": "SR1", "ten": "Serum A", "gia": 1}
    b = {"ma": "SR10", "ten": "Serum B", "gia": 2}
    sp, _ = t.chon_san_pham("sr1", [b, a])
    assert sp is a


def test_hai_mon_trung_ten_thi_ten_chinh_xac_cung_khong_cuu_duoc():
    a = {"ma": "A1", "ten": "Kem tẩy lông", "gia": 150000}
    b = {"ma": "B1", "ten": "Kem tẩy lông", "gia": 190000}
    sp, ung_vien = t.chon_san_pham("Kem tẩy lông", [a, b])
    assert sp is None and ung_vien == [a, b]
    # Mã thì vẫn phân biệt được — đó là lối thoát của model khi tên trùng.
    assert t.chon_san_pham("B1", [a, b])[0] is b


@pytest.mark.parametrize("cau_hoi", ["nước hoa", "", "   ", "a"])
def test_khong_khop_thi_khong_chon_va_khong_co_ung_vien(cau_hoi):
    assert t.chon_san_pham(cau_hoi, [TOAN_THAN, NHAY_CAM, SERUM]) == (None, [])


def test_duoi_nguong_thi_khong_phai_ung_vien():
    """Một từ trùng trong ba không phải "mơ hồ" — nó là không tìm thấy."""
    assert t.chon_san_pham("kem dưỡng ẩm", [TOAN_THAN, NHAY_CAM]) == (None, [])
    assert t.NGUONG_KHOP == 0.5


def test_danh_muc_rong():
    assert t.chon_san_pham("serum", []) == (None, [])


@pytest.mark.parametrize("cau_hoi,so_mon", [("serum", 4), ("kem chống nắng", 2)])
def test_tren_danh_muc_mau_di_theo_repo(cau_hoi, so_mon):
    """Số đo lúc rà lỗi — danh mục mẫu đổi thì sửa con số, không gỡ test."""
    san_pham = json.loads(
        (ROOT / "data" / "catalog.example.json").read_text(encoding="utf-8"))["san_pham"]
    sp, ung_vien = t.chon_san_pham(cau_hoi, san_pham)
    assert sp is None and len(ung_vien) == so_mon
    assert len({u["gia"] for u in ung_vien}) > 1, "ứng viên khác giá — chọn bừa là sai tiền"
    # Gõ tên đầy đủ của TỪNG ứng viên thì phải ra đúng món ấy.
    for u in ung_vien:
        assert t.chon_san_pham(u["ten"], san_pham)[0] is u
        assert t.chon_san_pham(u["ma"], san_pham)[0] is u


def test_ba_cong_cu_dung_chung_mot_ham_chon():
    """
    Ba bản sao của cùng một luật thì bản ít người đọc nhất sẽ mục — đúng như
    đã xảy ra: chỉ `tra_cuu_san_pham` xét hoà điểm, và chỉ xét dưới 1.0.
    """
    from agent.ai_agent import tools

    for ham in (tools._tra_cuu_san_pham, tools._gui_anh_san_pham, tools._tao_don_hang):
        nguon = inspect.getsource(ham)
        assert "chon_san_pham(" in nguon, ham.__name__
        assert "_score(" not in nguon and "ranked" not in nguon, (
            f"{ham.__name__} tự xếp hạng lấy — lại một bản sao luật chọn")
