"""
Đổi sang CSDL khác thì cấu hình nạp từ CSDL cũ phải bị gỡ — LẦN NÀO cũng vậy.

Bản cũ nhận ra "kho khác" bằng `id()`, tức địa chỉ ô nhớ. Pool cũ bị dọn thì
pool mới có thể nhận đúng địa chỉ ấy, và cấu hình của CSDL cũ ở lại. CI đỏ vì
thế ngày 16.12.2026, một trong hai job chạy cùng một bộ test.
"""
from __future__ import annotations

import pytest

from agent import cau_hinh_dong, db


class _Pool:
    pass


@pytest.fixture(autouse=True)
def _tra_lai(monkeypatch):
    monkeypatch.setattr(db, "_pool", None)
    cau_hinh_dong._dong_bo_kho()
    yield
    for kho in (cau_hinh_dong._raw_da_nap, cau_hinh_dong._gia_tri):
        kho.pop("GHN_API_URL", None)


def test_pool_moi_trung_dia_chi_o_nho_van_bi_coi_la_kho_khac():
    db._pool = _Pool()
    cau_hinh_dong._dong_bo_kho()
    for lan in range(50):
        cau_hinh_dong._raw_da_nap["GHN_API_URL"] = (1, b"", b"")
        cau_hinh_dong._gia_tri["GHN_API_URL"] = "https://cua-hang-cu.example"
        db._pool = None          # pool cũ được dọn, ô nhớ trống ra
        db._pool = _Pool()       # pool mới thường nhận đúng ô ấy
        cau_hinh_dong._dong_bo_kho()
        assert "GHN_API_URL" not in cau_hinh_dong._gia_tri, f"lần {lan}: còn cấu hình của CSDL cũ"
        assert not cau_hinh_dong._raw_da_nap


def test_cung_mot_pool_thi_giu_nguyen():
    db._pool = _Pool()
    cau_hinh_dong._dong_bo_kho()
    cau_hinh_dong._raw_da_nap["GHN_API_URL"] = (1, b"", b"")
    cau_hinh_dong._dong_bo_kho()
    assert "GHN_API_URL" in cau_hinh_dong._raw_da_nap


def test_trang_thai_ai_khong_nham_dong_bi_xoa_khi_sang_csdl_khac(monkeypatch):
    """Nhầm thì chế độ AI đang đặt bị trả về mặc định mà không ai bấm gì."""
    from agent import runtime

    monkeypatch.setattr(runtime, "STATE", dict(runtime.STATE))
    monkeypatch.setattr(runtime, "_GIA_TRI_CSDL", {})
    khac_mac_dinh = "hybrid" if runtime.MAC_DINH["mode"] != "hybrid" else "auto"
    db._pool = _Pool()
    for lan in range(50):
        runtime._ap_dung_dong_csdl([{"khoa": "mode", "gia_tri": khac_mac_dinh}])
        db._pool = None
        db._pool = _Pool()
        runtime._ap_dung_dong_csdl([])
        assert runtime.STATE["mode"] == khac_mac_dinh, f"lần {lan}"
