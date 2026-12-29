"""Màn khuyến mãi của cửa hàng không dùng ERPNext: đúng giờ Việt Nam, khó gõ sai."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from tests.unit.dashboard.test_bo_cuc_va_trang_thai_rong import _node

ROOT = Path(__file__).resolve().parents[3]
TEP = "thuong-mai/05f-khuyen-mai-nha.js"
_NEN = "const window = { GAN_TAB: {} }; const document = {};\n"


def _src() -> str:
    return (ROOT / "dashboard" / "src" / TEP).read_text(encoding="utf-8")


def _kiem(**doi) -> dict:
    o = {"ten": "Tết", "bat_dau": "2099-01-01T08:00:00+07:00", "ket_thuc": "2099-01-05T08:00:00+07:00",
         "bac": [{"mua_tu": "1", "giam": "5"}], "san_pham": [], "chon_mon": False, **doi}
    return _node(_NEN + _src() + f"console.log(JSON.stringify(window.knKiemForm({json.dumps(o)})));")


def test_chi_nam_trong_goi_mac_dinh_va_dung_sau_man_erpnext():
    mac_dinh = json.loads((ROOT / "dashboard/nguon.json").read_text(encoding="utf-8"))
    assert mac_dinh.index(TEP) > mac_dinh.index("thuong-mai/30-khuyen-mai.js")
    assert TEP not in json.loads((ROOT / "dashboard/nguon-erpnext.json").read_text(encoding="utf-8"))


def test_gio_nhap_la_gio_viet_nam():
    """Máy đặt múi giờ khác thì chương trình vẫn chạy đúng giờ đã chọn."""
    d = _node(_NEN + _src() + """console.log(JSON.stringify([window.knTuO("2026-12-31T08:00"),
      window.knSangO(Date.parse("2026-12-31T01:00:00Z")), window.knTuO("")]));""")
    assert d == ["2026-12-31T08:00:00+07:00", "2026-12-31T08:00", ""]


@pytest.mark.parametrize("doi, o_loi", [
    ({}, []), ({"ten": " "}, ["ten"]), ({"ket_thuc": "2098-01-01T08:00:00+07:00"}, ["ket_thuc"]),
    ({"bat_dau": "2020-01-01T08:00:00+07:00", "ket_thuc": "2020-01-02T08:00:00+07:00"}, ["ket_thuc"]),
    ({"bac": [{"mua_tu": "1", "giam": "abc"}]}, ["bac"]), ({"bac": [{"mua_tu": "1", "giam": "95"}]}, ["bac"]),
    ({"bac": [{"mua_tu": "1", "giam": "10"}, {"mua_tu": "2", "giam": "5"}]}, ["bac"]),
    # 50 thay vì 5 là lỗi gõ đắt nhất ở đây: hỏi lại một lần.
    ({"bac": [{"mua_tu": "1", "giam": "50"}]}, ["giam_sau"]), ({"chon_mon": True}, ["san_pham"])])
def test_kiem_form(doi, o_loi):
    assert list(_kiem(**doi)["loi"]) == o_loi


def test_don_hien_ly_do_gia_thap_hon_niem_yet():
    src = (ROOT / "dashboard/src/thuong-mai/05a-don-chi-tiet.js").read_text(encoding="utf-8")
    assert "it.khuyen_mai" in src and "it.gia_goc" in src


def test_dien_thoai_thay_du_ngay_ket_thuc():
    """`.dh-sub` cắt chữ ở 175px: ngày kết thúc biến mất đúng trên màn hẹp."""
    css = (ROOT / "dashboard/app.css").read_text(encoding="utf-8")
    assert "kn-ds" in _src()
    assert "white-space: normal" in css.split(".kn-ds .dh-sub {", 1)[1].split("}", 1)[0]


def test_go_lai_so_thi_bo_cau_bao_cu():
    """Đã sửa 60 thành 10 mà câu "Có mức giảm 60%" còn đó là báo sai."""
    assert 'f.addEventListener("input"' in _src()


def test_gui_kem_moc_sua_de_khong_ghi_de_nguoi_khac():
    assert _src().count("sua_luc") >= 2
