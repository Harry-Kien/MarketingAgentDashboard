"""Form thêm sản phẩm của cửa hàng không dùng ERPNext: ít ô, khó gõ sai."""
from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from tests.unit.dashboard.test_bo_cuc_va_trang_thai_rong import _node

ROOT = Path(__file__).resolve().parents[3]
TEP = "thuong-mai/05e-san-pham-nha.js"
_NEN = 'const window = { GAN_TAB: {} }; const document = {};\n'


def _src() -> str:
    return (ROOT / "dashboard" / "src" / TEP).read_text(encoding="utf-8")


def test_chi_nam_trong_goi_mac_dinh_va_dung_sau_man_erpnext():
    """Đứng trước là bị màn ERPNext đè lại, nút Thêm sản phẩm khoá như cũ."""
    mac_dinh = json.loads((ROOT / "dashboard/nguon.json").read_text(encoding="utf-8"))
    assert mac_dinh.index(TEP) > mac_dinh.index("thuong-mai/29a-san-pham-danh-sach.js")
    assert TEP not in json.loads((ROOT / "dashboard/nguon-erpnext.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize("go, ra", [
    ("120000", 120000), ("120.000", 120000), ("1,250,000đ", 1250000), ("120k", 120000),
    ("1tr2", None), ("1.5k", None), ("-5", None), ("", None), ("abc", None), ("0", None)])
def test_doc_gia_nguoi_go(go, ra):
    assert _node(_NEN + _src() + f"console.log(JSON.stringify({{ x: window.snDocGia({json.dumps(go)}) }}));")["x"] == ra


def test_chi_ten_va_gia_la_bat_buoc():
    d = _node(_NEN + _src() + """
      const l = (o) => Object.keys(window.snKiemForm(o));
      console.log(JSON.stringify([l({ ten: "", gia: "", so_luong: "" }), l({ ten: "Son", gia: "120k", so_luong: "" }),
        l({ ten: "Son", gia: "120k", so_luong: "1,5" }), l({ ten: "Son", gia: "120", so_luong: "1" })]));""")
    assert d == [["ten", "gia"], [], ["so_luong"], ["gia_thap"]]


def test_ma_nguon_doc_duoc():
    subprocess.run(["node", "--check", str(ROOT / "dashboard/src" / TEP)], check=True, timeout=30)


def test_phim_enter_la_luu_khong_phai_them_tiep():
    """Trình duyệt chạy nút submit ĐẦU TIÊN khi gõ Enter. Thêm nút submit thứ
    hai đứng trước là gõ Enter xong thấy form trống, tưởng chưa lưu."""
    assert _src().count('type="submit" class=') == 1


def test_mon_chua_co_gia_khong_hien_0_dong():
    """Tệp cũ ghi giá "liên hệ" thì chuyển sang với giá trống. Hiện "0đ" kèm "AI
    chỉ báo giá" là nói ngược: AI đang KHÔNG chào món ấy, và chủ shop cần biết."""
    d = _node(_NEN + _src() + """
      const h = window.snTrangThaiBan;
      console.log(JSON.stringify([h({ gia: null }), h({ gia: 1000 }), h({ gia: 1000, du_tu_van: true })]));""")
    assert d == ["AI chưa chào món này, cần nhập giá", "AI chỉ báo giá, cần thêm chi tiết", ""]
    assert "vnd0(x.gia)" not in _src().replace('x.gia == null ? "Chưa có giá" : vnd0(x.gia)', "")
