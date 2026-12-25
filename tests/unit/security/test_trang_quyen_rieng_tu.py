"""
Trang /quyen-rieng-tu — công khai, vì Meta và Zalo đòi một địa chỉ mở được mà
không cần đăng nhập khi duyệt ứng dụng, và khách của shop có quyền đọc.

Trang chỉ được nói điều hệ thống THẬT SỰ làm: thời hạn lấy từ cấu hình đang
chạy, không gõ tay — gõ tay là lời hứa pháp lý sai ngay lần đổi cấu hình đầu.
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from agent.api.administration import quyen_rieng_tu as qrt
from agent.main import app


@pytest.fixture
def khach(monkeypatch):
    monkeypatch.setattr(qrt.tools, "ten_thuong_hieu", lambda: "Shop <b>A</b> & Co")
    monkeypatch.setattr(qrt.settings, "luu_hoi_thoai_ngay", 123)
    monkeypatch.setattr(qrt.settings, "tu_dong_don_du_lieu", True)
    monkeypatch.setattr(qrt.media, "luu_ngay", lambda: 45)
    monkeypatch.setattr(qrt.settings, "lien_he_rieng_tu", "")
    return TestClient(app)


def test_mo_duoc_khong_can_dang_nhap(khach):
    r = khach.get("/quyen-rieng-tu")
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/html")


def test_ten_shop_duoc_thoat_html(khach):
    s = khach.get("/quyen-rieng-tu").text
    assert "Shop &lt;b&gt;A&lt;/b&gt; &amp; Co" in s and "<b>A</b>" not in s


def test_thoi_han_lay_tu_cau_hinh_dang_chay(khach, monkeypatch):
    s = khach.get("/quyen-rieng-tu").text
    assert "123 ngày" in s and "45 ngày" in s
    monkeypatch.setattr(qrt.settings, "tu_dong_don_du_lieu", False)
    s = khach.get("/quyen-rieng-tu").text
    assert "123 ngày" not in s and "không tự xoá" in s


def test_co_muc_xoa_du_lieu_va_noi_ro_ai_va_ben_thu_ba(khach):
    s = khach.get("/quyen-rieng-tu").text
    assert 'id="xoa-du-lieu"' in s           # URL hướng dẫn xoá dữ liệu mà Meta đòi
    assert "trợ lý AI" in s and "ngoài Việt Nam" in s
    assert "10 năm" in s                      # đơn hàng ẩn danh, không xoá hẳn


def test_lien_he_trong_thi_chi_ve_kenh_nhan_tin(khach, monkeypatch):
    assert "nhắn cho cửa hàng" in khach.get("/quyen-rieng-tu").text
    monkeypatch.setattr(qrt.settings, "lien_he_rieng_tu", "rieng-tu@shop.vn")
    assert "rieng-tu@shop.vn" in khach.get("/quyen-rieng-tu").text
