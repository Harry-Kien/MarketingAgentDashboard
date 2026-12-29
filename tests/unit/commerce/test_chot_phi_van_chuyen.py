"""
Chốt «nhập phí ship tay» — phần thuần, chạy không cần Postgres hay ERPNext.

Các ca qua `tao_bao_gia_song` thật nằm ở
`tests/integration/commerce/test_chot_phi_van_chuyen_bao_gia.py`. Ở đây canh những thứ mà
bài tích hợp không tới được: AI không bao giờ có ngoại lệ, điểm đăng ký của phân hệ vận
chuyển, và việc cờ gửi giao diện đọc CÙNG điều kiện với chốt.
"""
from __future__ import annotations

import ast
import asyncio
from pathlib import Path
from typing import Any

import pytest

from agent.commerce import chot_phi_van_chuyen as chot
from agent.commerce.nen_giao_dich import LoiNghiepVuThuongMai
from tests.conftest import nguoi_thu

GOC = Path(__file__).resolve().parents[3]
DIA_CHI = "18 Đồng Khởi, Phường Bến Nghé, Quận 1, TP Hồ Chí Minh"
GIO = [{"item_code": "SRM-01", "qty": 2, "warehouse": "WH-MAIN"}]


class _Hang:
    def __init__(self, *, san_sang: bool = True, phi: Any = 31_000, ok: Any = True) -> None:
        self.san_sang, self.phi, self.ok = san_sang, phi, ok
        self.luot_doc = 0
        self.luot_tinh: list[dict[str, Any]] = []

    async def doc_cau_hinh(self) -> dict[str, Any]:
        self.luot_doc += 1
        return {"san_sang_tinh_phi": self.san_sang}

    async def tinh_phi(self, **tham_so: Any) -> dict[str, Any]:
        self.luot_tinh.append(tham_so)
        return {"ok": self.ok, "don_vi": "ghn", "phi_van_chuyen_vnd": self.phi}


@pytest.fixture
def hang(monkeypatch):
    h = _Hang()
    monkeypatch.setattr(chot, "_HAM_DOC_CAU_HINH", h.doc_cau_hinh)
    monkeypatch.setattr(chot, "_HAM_TINH_PHI", h.tinh_phi)
    return h


def _kiem(**them: Any) -> chot.PhieuDoiChieuPhi | None:
    tham_so: dict[str, Any] = {
        "caller_type": "staff",
        "nguoi": nguoi_thu("don.tao"),
        "phi_vnd": 31_000,
        "giam_vnd": 0,
        "items": GIO,
        "khach_dia_chi": DIA_CHI,
        "don_sua": None,
    }
    tham_so.update(them)
    return asyncio.run(chot.kiem_phi_ship_tu_khai(**tham_so))


def _doi_chieu(phieu: chot.PhieuDoiChieuPhi | None, **bao_gia: Any) -> None:
    asyncio.run(chot.doi_chieu_phi_voi_hang(phieu, items=GIO, bao_gia=bao_gia or {"subtotal_vnd": 240_000}))


def test_dieu_kien_ngoai_le_la_don_duyet_hoac_cau_hinh_sua():
    assert chot.QUYEN_NGOAI_LE_PHI_THU_CONG == ("don.duyet", "cau_hinh.sua")
    assert chot.co_ngoai_le_phi_thu_cong(nguoi_thu("don.duyet"))
    assert chot.co_ngoai_le_phi_thu_cong(nguoi_thu("cau_hinh.sua"))
    assert not chot.co_ngoai_le_phi_thu_cong(nguoi_thu("don.tao", "don.sua", "van_chuyen.tao"))
    assert not chot.co_ngoai_le_phi_thu_cong(None)
    assert chot.cho_phep_nhap_phi_thu_cong(nguoi_thu("don.tao"), san_sang_tinh_phi=False)
    assert not chot.cho_phep_nhap_phi_thu_cong(nguoi_thu("don.tao"), san_sang_tinh_phi=True)
    assert chot.cho_phep_nhap_phi_thu_cong(nguoi_thu("don.duyet"), san_sang_tinh_phi=True)


def test_nguoi_co_ngoai_le_va_tien_trinh_noi_bo_khong_cham_toi_hang(hang):
    assert _kiem(nguoi=nguoi_thu("don.tao", "don.duyet"), phi_vnd=0, giam_vnd=0, khach_dia_chi=None) is None
    assert _kiem(caller_type="system", nguoi=None, phi_vnd=0, khach_dia_chi=None) is None
    assert hang.luot_doc == 0


def test_ai_khong_bao_gio_co_ngoai_le_ke_ca_khi_kem_nguoi_co_quyen(hang):
    """Mô hình tự khai phí ship cũng là phí tự khai; quyền của người đứng cạnh không phải quyền của AI."""
    with pytest.raises(LoiNghiepVuThuongMai) as loi:
        _kiem(caller_type="ai_tool", nguoi=nguoi_thu("don.duyet", "cau_hinh.sua"), giam_vnd=1)
    assert loi.value.ma_loi == chot.MA_GIAM_PHI_CAN_QUYEN
    with pytest.raises(LoiNghiepVuThuongMai) as loi:
        _kiem(caller_type="ai_tool", nguoi=None, khach_dia_chi=None)
    assert loi.value.ma_loi == chot.MA_THIEU_DIA_CHI_DOI_CHIEU
    phieu = _kiem(caller_type="ai_tool", nguoi=None, phi_vnd=0)
    assert phieu == chot.PhieuDoiChieuPhi(khach_dia_chi=DIA_CHI, phi_gui_len_vnd=0, ten_nguoi_goi="agent")
    with pytest.raises(LoiNghiepVuThuongMai) as loi:
        _doi_chieu(phieu)
    assert loi.value.ma_loi == chot.MA_PHI_KHONG_KHOP_HANG


def test_hang_chua_san_sang_thi_khong_doi_chieu(hang):
    hang.san_sang = False
    assert _kiem(phi_vnd=0, giam_vnd=0, khach_dia_chi=None) is None
    assert _kiem(caller_type="ai_tool", nguoi=None, phi_vnd=5, giam_vnd=5, khach_dia_chi=None) is None


def test_phieu_doi_chieu_khop_thi_qua_lech_thi_tu_choi_va_neu_ca_hai_so(hang):
    phieu = _kiem()
    assert phieu is not None and phieu.phi_gui_len_vnd == 31_000
    _doi_chieu(phieu, subtotal_vnd=None, goods_subtotal_vnd=500_000)
    assert hang.luot_tinh[-1]["gia_tri_don_vnd"] == 500_000
    assert hang.luot_tinh[-1]["items"] == [{"item_code": "SRM-01", "qty": 2}]

    hang.phi = 45_000
    with pytest.raises(LoiNghiepVuThuongMai) as loi:
        _doi_chieu(phieu)
    assert loi.value.ma_http == 409
    assert loi.value.chi_tiet == {"phi_gui_len_vnd": 31_000, "phi_hang_tinh_vnd": 45_000, "don_vi": "ghn"}
    assert "31,000" in loi.value.thong_diep and "45,000" in loi.value.thong_diep


@pytest.mark.parametrize("ket_qua", [{"ok": False, "phi": 31_000}, {"ok": True, "phi": None}, {"ok": True, "phi": "x"}])
def test_hang_tra_ket_qua_khong_dung_duoc_thi_hong_dong(hang, ket_qua):
    """Kết quả thiếu / sai kiểu mà coi là «khớp» thì chốt thành cho qua hết."""
    hang.ok, hang.phi = ket_qua["ok"], ket_qua["phi"]
    with pytest.raises(LoiNghiepVuThuongMai) as loi:
        _doi_chieu(_kiem())
    assert (loi.value.ma_loi, loi.value.ma_http) == (chot.MA_KHONG_DOI_CHIEU_DUOC, 503)


def test_khong_co_phieu_thi_khong_goi_hang(hang):
    _doi_chieu(None)
    assert hang.luot_tinh == []


def test_phi_ke_thua_cua_don_chi_tinh_khi_dia_chi_va_gio_hang_giu_nguyen(hang):
    don = {
        "phi_van_chuyen": 20_000,
        "shipping_fee_discount_vnd": 5_000,
        "khach_dia_chi": DIA_CHI,
        "items": [{"ma": "SRM-01", "so_luong": 2}],
    }
    assert _kiem(don_sua=don, phi_vnd=20_000, giam_vnd=5_000, khach_dia_chi=None) is None
    # Khác hoa thường / khoảng trắng không phải đổi địa chỉ.
    assert _kiem(don_sua=don, phi_vnd=20_000, khach_dia_chi=f"  {DIA_CHI.upper()} ") is None
    # Bớt giảm phí không cho khách thêm lợi nên không cần quyền.
    assert _kiem(don_sua=don, phi_vnd=20_000, giam_vnd=0) is None

    assert _kiem(don_sua=don, phi_vnd=19_999) is not None
    assert _kiem(don_sua=don, phi_vnd=20_000, items=[{"item_code": "SRM-01", "qty": 3}]) is not None
    assert _kiem(don_sua=don, phi_vnd=20_000, khach_dia_chi="5 Trần Phú, Hà Giang") is not None
    # Giỏ của đơn không đọc được thì không dám coi là «giữ nguyên».
    assert _kiem(don_sua={**don, "items": "khong-phai-json"}, phi_vnd=20_000) is not None
    assert _kiem(don_sua={**don, "items": [{"ma": "SRM-01", "so_luong": "2"}]}, phi_vnd=20_000) is not None
    with pytest.raises(LoiNghiepVuThuongMai) as loi:
        _kiem(don_sua=don, phi_vnd=20_000, giam_vnd=5_001)
    assert loi.value.ma_loi == chot.MA_GIAM_PHI_CAN_QUYEN


def test_phan_he_van_chuyen_tu_dang_ky_va_thieu_dang_ky_thi_no(monkeypatch):
    from agent.shipping import service as shipping_service

    doc, tinh = chot._lay_cong()
    assert doc is shipping_service._doc_cau_hinh_cho_chot_phi
    assert tinh is shipping_service._tinh_phi_cho_chot_phi

    # Đăng ký phải gọi qua tên mô-đun lúc GỌI: test và mã vá `shipping_service.*` sau khi nạp vẫn tới nơi.
    async def _gia() -> dict[str, Any]:
        return {"san_sang_tinh_phi": "da-va"}

    monkeypatch.setattr(shipping_service, "cau_hinh_van_chuyen_hien_tai", _gia)
    assert asyncio.run(doc()) == {"san_sang_tinh_phi": "da-va"}

    monkeypatch.setattr(chot, "_HAM_TINH_PHI", None)
    with pytest.raises(RuntimeError, match="THIEU_DANG_KY_CONG_PHI_VAN_CHUYEN"):
        _kiem()


def _ham(tep: str, ten: str) -> ast.AST:
    cay = ast.parse((GOC / tep).read_text(encoding="utf-8"))
    return next(n for n in ast.walk(cay) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name == ten)


def test_bao_gia_goi_ca_hai_buoc_chot_va_buoc_doi_chieu_dung_truoc_khi_luu():
    """Gỡ một trong hai lời gọi là mở lại lỗ; đối chiếu sau khi đã INSERT thì báo giá sai vẫn nằm lại."""
    than = ast.get_source_segment(
        (GOC / "agent/commerce/service.py").read_text(encoding="utf-8"), _ham("agent/commerce/service.py", "tao_bao_gia_song")
    )
    assert than is not None
    vt_truoc = than.index("chot_phi_van_chuyen.kiem_phi_ship_tu_khai(")
    vt_erp = than.index("erp.quote_order(")
    vt_sau = than.index("chot_phi_van_chuyen.doi_chieu_phi_voi_hang(")
    vt_luu = than.index("INSERT INTO quote_snapshots")
    assert vt_truoc < vt_erp < vt_sau < vt_luu


def test_co_gui_giao_dien_doc_cung_dieu_kien_voi_chot():
    """Route tự viết lại `duoc_phep(...)` là hai nơi giữ một quy tắc — đúng kiểu lệch đã sinh ra lỗ này."""
    nguon = (GOC / "agent/api/commerce/don_hang_thuong_mai.py").read_text(encoding="utf-8")
    than = ast.get_source_segment(nguon, _ham("agent/api/commerce/don_hang_thuong_mai.py", "api_cau_hinh_van_chuyen_hien_tai"))
    assert than is not None
    assert "chot_phi_van_chuyen.co_ngoai_le_phi_thu_cong(" in than
    assert "chot_phi_van_chuyen.cho_phep_nhap_phi_thu_cong(" in than
    assert "duoc_phep(" not in than


def test_cau_hinh_van_chuyen_doc_hong_thi_chot_dong_chu_khong_coi_nhu_chua_co_hang(monkeypatch):
    """
    Bộ đọc THẬT của phân hệ vận chuyển, không phải bộ giả ở trên.

    `cau_hinh_van_chuyen_hien_tai` đồng bộ cấu hình với `nem_loi=False` (nó phục
    vụ form — form không được nổ). Nên khi dòng SHIPPING_PROVIDER trong CSDL
    không giải mã được, nó trả «chưa kích hoạt hãng» và chốt phí hiểu là «không
    có gì để đối chiếu» — tức là phí tự khai đi qua đúng lúc cấu hình hỏng.
    Chốt phải đóng: không đọc được cấu hình thì 503, không phải cho qua.
    """
    from agent import cau_hinh_dong
    from agent.shipping import service as van_chuyen

    async def _khong_dong_bo(**_: Any) -> None:
        return None

    monkeypatch.setattr(cau_hinh_dong, "dong_bo", _khong_dong_bo)
    monkeypatch.setattr(van_chuyen, "hang_van_chuyen_dang_su_dung", lambda: None)
    monkeypatch.setattr(cau_hinh_dong, "_loi_doc", {"SHIPPING_PROVIDER": "không giải mã được"})
    monkeypatch.setattr(chot, "_HAM_DOC_CAU_HINH", van_chuyen._doc_cau_hinh_cho_chot_phi)

    with pytest.raises(LoiNghiepVuThuongMai) as loi:
        _kiem()
    assert (loi.value.ma_http, loi.value.ma_loi) == (503, chot.MA_KHONG_DOI_CHIEU_DUOC)

    # Cấu hình đọc được và thật sự chưa có hãng: vẫn cho nhập tay như cũ.
    monkeypatch.setattr(cau_hinh_dong, "_loi_doc", {})
    assert _kiem() is None
