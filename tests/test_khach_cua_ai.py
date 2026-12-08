"""
Canh ranh giới Phương án C tại Customer 360.

Chủ dự án chốt đơn giản hóa Customer 360 (Phương án C):
- Bỏ hoàn toàn nghiệp vụ/giao diện phân công khách hàng lâu dài khỏi màn vận
  hành (`chuKhach`, chip `data-chuloc`, KPI "Tôi phụ trách" / "Chưa phân công",
  bộ lọc người phụ trách, menu `data-kh-giao`, `#tamnhin`).
- Quản lý khách hàng dùng chung theo RBAC và phạm vi kênh.
- Giữ `state.toiId = nguoi.id` (cho Inbox/ghi chú tác giả), `.pill--toi` (dùng
  cho badge "Mặc định" ở sổ địa chỉ) và giữ tương thích Backend API/lịch sử.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

HTML = (ROOT / "dashboard" / "index.html").read_text(encoding="utf-8")
JS = (ROOT / "dashboard" / "app.js").read_text(encoding="utf-8")
KH_JS = (ROOT / "dashboard" / "src" / "04-khach-hang.js").read_text(encoding="utf-8")
CT_JS = (ROOT / "dashboard" / "src" / "04b-khach-chi-tiet.js").read_text(encoding="utf-8")
CSS = (ROOT / "dashboard" / "app.css").read_text(encoding="utf-8")


def test_khach_cua_minh_khac_mau_khong_chi_khac_ten():
    # Phương án C: không còn hàm/nhãn `chuKhach`, nhưng giữ `.pill--toi` cho địa chỉ mặc định.
    assert "function chuKhach" not in JS
    assert ".pill--toi {" in CSS


def test_ba_trang_thai_deu_co_nhan_rieng():
    # Đảm bảo không còn rò rỉ nhãn hay menu phân công khách trên Customer 360.
    assert 'data-kh-giao' not in JS
    for src in (KH_JS, CT_JS):
        assert "Bạn phụ trách" not in src
        assert "Chưa phân công" not in src


def test_chip_loc_hien_so_luong():
    for loc in ("tat_ca", "cua_toi", "vo_chu"):
        assert f'data-chuloc="{loc}"' not in HTML
    assert 'id="tamnhin"' not in HTML and "loadTamNhin" not in JS


def test_loc_khach_cua_toi_so_voi_id_that():
    """`state.toiId` lấy từ /api/toi lúc đăng nhập vẫn phải giữ cho Inbox & tác giả ghi chú."""
    assert "state.toiId = nguoi.id;" in JS


def test_man_hinh_noi_ro_loc_rong_nghia_la_gi():
    """Rỗng khi lọc trên bảng khách vẫn phải giải thích rõ và có nút đặt lại."""
    doan = JS[JS.index("async function loadContacts"):]
    doan = doan[:doan.index("\n}\n")]
    assert "Không có khách hàng khớp từ khóa hoặc bộ lọc hiện tại." in doan
    assert "data-kh-xoa-loc" in doan
