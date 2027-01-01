"""Không có hàng khớp thì AI phải biết shop ĐANG bán gì, không mời món không có.

Phòng thử 01.01.2027: shop chỉ bán đồ tẩy lông, khách hỏi sữa rửa mặt, AI mời "tham
khảo sản phẩm làm sạch khác". Công cụ trả kết quả rỗng kèm câu "hỏi thêm khách để thu
hẹp" nên mô hình làm đúng lời dặn. Khách đáp "có" là AI không còn gì để đưa ra.
"""
from __future__ import annotations

import asyncio

import pytest

from agent.ai_agent import tools

HANG = [
    {"ma": "1", "ten": "Kem tẩy lông", "loai": "Tẩy lông", "gia": 189000, "ton_kho": 5, "da_phu_hop": ["da dầu"]},
    {"ma": "2", "ten": "Gel dịu da", "loai": "Chăm sóc sau tẩy", "gia": 149000, "ton_kho": 3, "da_phu_hop": ["da khô"]},
    {"ma": "3", "ten": "Kem tẩy lông nam", "loai": "Tẩy lông", "gia": 209000, "ton_kho": 2},
    {"ma": "4", "ten": "Son", "loai": "Trang điểm", "gia": 99000, "ton_kho": 0},
    {"ma": "5", "ten": "Toner", "loai": "Nước hoa hồng", "gia": 99000, "ton_kho": 4, "duoc_gioi_thieu": False},
    {"ma": "6", "ten": "Quà", "gia": 1000, "ton_kho": 4},
]


def _hoi(args, hang):
    return asyncio.run(tools._goi_y_san_pham(args, hang))


@pytest.mark.parametrize("nguon", ["tep", "erpnext"])
def test_khong_khop_thi_noi_ro_shop_dang_ban_nhom_nao(nguon):
    r = _hoi({"nhom": "Làm sạch"}, [{**h, "nguon_thuong_mai": nguon} for h in HANG])
    assert r["so_luong"] == 0
    # Hết hàng và chưa đủ hồ sơ tư vấn thì mời ra cũng không bán được.
    assert r["nhom_hang_dang_ban"] == ["Chăm sóc sau tẩy", "Tẩy lông"]
    assert "KHÔNG mời" in r["ghi_chu"] and "nhom_hang_dang_ban" in r["ghi_chu"]


def test_khong_con_gi_de_moi_thi_danh_sach_rong_chu_khong_bia():
    r = _hoi({"nhom": "Làm sạch"}, [HANG[3]])
    assert r["so_luong"] == 0 and r["nhom_hang_dang_ban"] == []


def test_co_hang_khop_thi_khong_doi_gi():
    from agent.commerce import khuyen_mai_nha

    async def khong():
        return []

    cu, khuyen_mai_nha.dang_chay_de_tu_van = khuyen_mai_nha.dang_chay_de_tu_van, khong
    try:
        r = _hoi({"nhom": "Tẩy lông"}, HANG)
    finally:
        khuyen_mai_nha.dang_chay_de_tu_van = cu
    assert r["so_luong"] == 2 and "nhom_hang_dang_ban" not in r


def test_tra_ten_khong_thay_cung_noi_ro_dang_ban_nhom_nao(monkeypatch):
    """Cùng lỗi ở đường tra theo tên: "Mình có muốn tham khảo các sản phẩm khác không ạ?"."""
    async def danh_muc():
        return {"san_pham": HANG}

    monkeypatch.setattr(tools, "_catalog_song", danh_muc)
    r = asyncio.run(tools.run_tool("tra_cuu_san_pham", {"ten_san_pham": "Máy giặt cửa ngang"}, None))
    assert r["tim_thay"] is False
    assert r["nhom_hang_dang_ban"] == ["Chăm sóc sau tẩy", "Tẩy lông"] and "KHÔNG mời" in r["ghi_chu"]


def test_co_nhom_nhung_vuot_gia_thi_khong_bao_shop_khong_ban():
    """Khách đặt trần 50k: shop CÓ bán đồ tẩy lông, chỉ là không có món nào dưới mức ấy."""
    r = _hoi({"nhom": "Tẩy lông", "gia_toi_da": 50000}, HANG)
    assert r["so_luong"] == 0 and "Tẩy lông" in r["nhom_hang_dang_ban"]
    assert "đừng nói shop không bán" in r["ghi_chu"]
    # Nhóm hết hàng không có trong danh sách, nên danh sách không phải "tất cả những gì shop bán".
    assert "CHỈ bán" not in r["ghi_chu"]
