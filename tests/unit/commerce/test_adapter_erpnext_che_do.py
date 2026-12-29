"""
Chế độ ADAPTER: kho của hệ thống là chính, ERPNext chỉ NHẬN đơn — phần cấu hình.

CHUYỆN GÌ
---------
`ERP_LOAI` là NGUỒN ĐỌC (danh mục / giá / tồn). Chủ dự án muốn giữ kho riêng
(Postgres + catalog) làm chính và nối ERPNext vào như một đích đẩy: Sales
Order, mã vận đơn, lệnh ẩn danh khách. Nên có MỘT cấu hình thứ hai, tách khỏi
nguồn đọc: `ERP_DICH_DAY_DON=erpnext`, đi cùng `ERP_LOAI=tep`.

Ba thứ canh ở đây, đều không cần Postgres:
  * cấu hình vô nghĩa phải NỔ kèm cách sửa, không lặng lẽ chọn hộ;
  * mọi đường ĐỌC và mọi chốt chế độ cũ không đổi (adapter không phải Single SoR);
  * đường GHI có nguồn riêng, và cấu hình ERPNext hỏng không lan sang đường đọc.

Phần chạy câu SQL thật: tests/integration/commerce/test_adapter_erpnext_hang_cho_day.py.
"""
from __future__ import annotations

import inspect

import pytest

from agent import cau_hinh_dong
from agent.config import Settings, settings
from agent.erp import day_don, nha_may
from agent.erp.cong import Cong
from agent.erp.day_don import KetQuaDay
from agent.erp.tep import NguonTep
from tests.erp_gia import NguonGia, chay


@pytest.fixture(autouse=True)
def _sach():
    nha_may.dat_lai()
    yield
    nha_may.dat_lai()


def _adapter(monkeypatch, *, ghi_don: bool = True) -> None:
    """Đúng tổ hợp chủ dự án muốn: nguồn đọc là kho của mình, đích đẩy là ERPNext."""
    monkeypatch.setattr(settings, "erp_loai", "tep")
    monkeypatch.setattr(settings, "erp_dich_day_don", "erpnext")
    monkeypatch.setattr(settings, "single_sor_cutover_locked", False)
    monkeypatch.setattr(settings, "erp_ghi_don", ghi_don)


def _erpnext_da_khai(monkeypatch) -> None:
    """Đủ năm khoá `NguonErpNext` đòi lúc dựng. Dựng không gọi mạng."""
    monkeypatch.setattr(settings, "erpnext_url", "http://erp.kiemthu.invalid")
    monkeypatch.setattr(settings, "erpnext_api_key", "khoa")
    monkeypatch.setattr(settings, "erpnext_api_secret", "bi-mat")
    monkeypatch.setattr(settings, "erp_ma_kho", "Kho Chinh - KT")
    monkeypatch.setattr(settings, "erp_pricelist", "Ban Le")


# --- Cấu hình -----------------------------------------------------------

def test_mac_dinh_rong_va_khong_nam_trong_cau_hinh_dong():
    # Rỗng = «theo ERP_LOAI như trước giờ». Cập nhật mã không được tự bật adapter.
    assert Settings.model_fields["erp_dich_day_don"].default == ""
    # Cùng khuôn ERP_LOAI: đổi đích đẩy là đổi nơi dữ liệu của khách đi tới —
    # chỉ qua `.env` + khởi động lại, không qua một ô trên dashboard.
    assert "ERP_DICH_DAY_DON" not in cau_hinh_dong.DANH_MUC


def test_mac_dinh_khong_phai_adapter(monkeypatch):
    monkeypatch.setattr(settings, "erp_dich_day_don", "")
    for loai in ("tep", "erpnext", "odoo"):
        monkeypatch.setattr(settings, "erp_loai", loai)
        assert nha_may.dich_day_don() == ""
        assert nha_may.la_adapter_erpnext() is False


def test_tep_cong_dich_day_erpnext_la_adapter_chuan_hoa_chu_hoa_khoang_trang(monkeypatch):
    _adapter(monkeypatch)
    monkeypatch.setattr(settings, "erp_dich_day_don", "  ERPNext ")
    assert nha_may.dich_day_don() == "erpnext"
    assert nha_may.la_adapter_erpnext() is True


def test_dich_day_la_thi_no_neu_gia_tri_hop_le(monkeypatch):
    # Gõ sai `erpnxt` rồi lặng lẽ coi như «không đẩy» là chạy cả tháng tưởng
    # đơn đang sang ERPNext.
    _adapter(monkeypatch)
    monkeypatch.setattr(settings, "erp_dich_day_don", "erpnxt")
    with pytest.raises(ValueError) as loi:
        nha_may.dich_day_don()
    assert "erpnxt" in str(loi.value) and "erpnext" in str(loi.value)
    with pytest.raises(ValueError):
        nha_may.la_adapter_erpnext()


@pytest.mark.parametrize("loai, phai_noi", [
    ("erpnext", "nguồn duy nhất"),
    ("odoo", "odoo"),
])
def test_to_hop_vo_nghia_voi_erp_loai_thi_no_kem_cach_sua(monkeypatch, loai, phai_noi):
    _adapter(monkeypatch)
    monkeypatch.setattr(settings, "erp_loai", loai)
    with pytest.raises(ValueError) as loi:
        nha_may.la_adapter_erpnext()
    cau = str(loi.value)
    assert phai_noi in cau.lower(), cau
    # Câu lỗi phải chỉ ra BIẾN nào cần sửa, không chỉ nói «sai».
    assert "ERP_DICH_DAY_DON" in cau and "ERP_LOAI" in cau


def test_chot_cutover_bat_thi_adapter_bi_tu_choi_khong_lang_le_thang(monkeypatch):
    _adapter(monkeypatch)
    monkeypatch.setattr(settings, "single_sor_cutover_locked", True)
    with pytest.raises(ValueError) as loi:
        nha_may.la_adapter_erpnext()
    assert "SINGLE_SOR_CUTOVER_LOCKED" in str(loi.value)


def test_loi_cau_hinh_lo_luc_khoi_dong(monkeypatch):
    # Nạp ứng dụng TRƯỚC khi dựng cấu hình sai: chính chốt đang được kiểm sẽ
    # (đúng) chặn việc nạp `agent.main` dưới một cấu hình vô nghĩa.
    import agent.main as main

    _adapter(monkeypatch)
    nha_may.kiem_cau_hinh_khoi_dong()          # tổ hợp đúng: không ném
    monkeypatch.setattr(settings, "erp_loai", "erpnext")
    with pytest.raises(ValueError):
        nha_may.kiem_cau_hinh_khoi_dong()
    # Và phép kiểm ấy phải ĐƯỢC GỌI lúc nạp ứng dụng, cạnh chốt quyền route —
    # viết ra mà không ai gọi là lỗi chỉ lộ ở đơn đầu tiên.
    ma = inspect.getsource(main)
    assert "kiem_cau_hinh_khoi_dong()" in ma
    assert ma.index("kiem_moi_route_co_quyen(app)") < ma.index("kiem_cau_hinh_khoi_dong()")


@pytest.mark.parametrize("loai, dich, mong", [
    ("tep", "", "khong_erp"),
    ("tep", "erpnext", "adapter_erpnext"),
    ("erpnext", "", "nguon_duy_nhat_erpnext"),
    ("odoo", "", "odoo"),
])
def test_ten_che_do_mot_cho_hoi(monkeypatch, loai, dich, mong):
    monkeypatch.setattr(settings, "erp_loai", loai)
    monkeypatch.setattr(settings, "erp_dich_day_don", dich)
    monkeypatch.setattr(settings, "single_sor_cutover_locked", False)
    assert nha_may.che_do_erp() == mong
    assert nha_may.NHAN_CHE_DO[mong]


# --- Mọi chốt chế độ cũ không đổi ------------------------------------------

def test_adapter_khong_phai_single_sor_va_khong_phai_erp_ngoai(monkeypatch):
    from agent.commerce import kho, thao_tac_don
    from agent.giao_dien import GOI_MAC_DINH, ten_goi

    _adapter(monkeypatch)
    # Kho Postgres vẫn giữ hàng, AI vẫn lên đơn, gói giao diện mặc định.
    assert kho.la_che_do_single_sor_erpnext() is False
    assert thao_tac_don.dung_erp_ngoai() is False
    assert ten_goi(kho.la_che_do_single_sor_erpnext()) == GOI_MAC_DINH
    # Nguồn ĐỌC vẫn là tệp: adapter không đọc giá/tồn/danh mục từ ERPNext.
    assert isinstance(nha_may.tao_nguon(), NguonTep)
    assert isinstance(nha_may.cong().nguon, NguonTep)


# --- Nguồn GHI ---------------------------------------------------------------

def test_nguon_ghi_o_adapter_la_erpnext_con_lai_theo_nguon_doc(monkeypatch):
    from agent.erp.erpnext import NguonErpNext

    _adapter(monkeypatch)
    _erpnext_da_khai(monkeypatch)
    assert isinstance(nha_may.tao_nguon_ghi(), NguonErpNext)

    monkeypatch.setattr(settings, "erp_dich_day_don", "")
    assert isinstance(nha_may.tao_nguon_ghi(), NguonTep), "tep thuần: hành vi cũ"


def test_nguon_ghi_thieu_cau_hinh_thi_no_khong_lui_ve_tep(monkeypatch):
    # Lùi về `tep` ở đây là «đẩy xong» vào hư không.
    _adapter(monkeypatch)
    for k in ("erpnext_url", "erpnext_api_key", "erpnext_api_secret"):
        monkeypatch.setattr(settings, k, "")
    with pytest.raises(ValueError, match="ERPNEXT_URL"):
        nha_may.tao_nguon_ghi()


def test_cong_ghi_co_bo_dem_rieng_va_bi_bo_khi_doi_cau_hinh(monkeypatch):
    from agent.erp.erpnext import NguonErpNext

    _adapter(monkeypatch)
    _erpnext_da_khai(monkeypatch)
    doc, ghi = nha_may.cong(), nha_may.cong_ghi()
    assert isinstance(ghi, Cong) and isinstance(ghi.nguon, NguonErpNext)
    assert ghi is not doc and isinstance(doc.nguon, NguonTep)
    assert nha_may.cong_ghi() is ghi, "cổng ghi sống suốt tiến trình như cổng đọc"

    # Đổi URL/khoá ERPNext trên dashboard: lần gọi kế phải dựng cổng ghi MỚI,
    # nếu không đơn vẫn đẩy bằng khoá cũ tới lần khởi động lại.
    nha_may.bo_cong_sau_doi_cau_hinh()
    assert nha_may.cong_ghi() is not ghi
    ghi2 = nha_may.cong_ghi()
    nha_may.dat_lai()
    assert nha_may.cong_ghi() is not ghi2


def test_ngoai_adapter_cong_ghi_chinh_la_cong_doc(monkeypatch):
    monkeypatch.setattr(settings, "erp_loai", "tep")
    monkeypatch.setattr(settings, "erp_dich_day_don", "")
    assert nha_may.cong_ghi() is nha_may.cong()


def test_dong_bo_cau_hinh_ghi_chay_o_adapter_con_duong_doc_thi_khong(monkeypatch):
    """
    URL/khoá ERPNext nằm ở cấu hình động nhóm `erp`: đường GHI phải đồng bộ
    trước khi dùng. Đường ĐỌC thì KHÔNG — nguồn đọc là kho của hệ thống, và
    một khoá ERPNext giải mã hỏng không được phép làm hỏng tra tồn hay tạo đơn.
    """
    goi: list[str] = []

    async def dong_bo(**kw):
        goi.append(f"dong_bo:{kw.get('nhom')}")
        return set()

    monkeypatch.setattr(cau_hinh_dong, "dong_bo", dong_bo)
    monkeypatch.setattr(cau_hinh_dong, "kiem_loi", lambda **kw: goi.append(f"kiem_loi:{kw.get('nhom')}"))

    _adapter(monkeypatch)
    chay(nha_may.dong_bo_neu_can())
    nha_may.kiem_loi_neu_can()
    assert goi == [], "đường đọc ở adapter không được đụng cấu hình ERPNext"

    chay(nha_may.dong_bo_ghi_neu_can())
    nha_may.kiem_loi_ghi_neu_can()
    assert goi == ["dong_bo:erp", "kiem_loi:erp"]

    # Tep thuần: không đường nào đụng.
    goi.clear()
    monkeypatch.setattr(settings, "erp_dich_day_don", "")
    chay(nha_may.dong_bo_ghi_neu_can())
    nha_may.kiem_loi_ghi_neu_can()
    assert goi == []

    # ERPNext là nguồn duy nhất: cả hai như trước giờ.
    monkeypatch.setattr(settings, "erp_loai", "erpnext")
    chay(nha_may.dong_bo_neu_can())
    chay(nha_may.dong_bo_ghi_neu_can())
    assert goi == ["dong_bo:erp", "dong_bo:erp"]


# --- day_don: kết cục thứ tư ---------------------------------------------------

def test_xep_hang_duoc_noi_da_chot_con_cho_lai_thi_van_khong():
    # Ở adapter đơn đã chốt Ở KHO CỦA MÌNH; ERPNext chỉ là bản sao hạ nguồn,
    # nên khách được nghe «đã chốt» ngay cả khi ERPNext chưa nhận.
    assert KetQuaDay(ket_cuc="xep_hang").duoc_noi_da_chot is True
    assert KetQuaDay(ket_cuc="cho_lai").duoc_noi_da_chot is False
    assert KetQuaDay(ket_cuc="tu_choi").duoc_noi_da_chot is False


def _day(**kw):
    return chay(day_don.day_don(
        ma_don="AS-ADAPTER-1", khach_ten="Chị Lan", khach_sdt="0912345678",
        khach_dia_chi="12 Lê Lợi", items=[{"ma": "SP1", "so_luong": 1, "don_gia": 100000}],
        **kw))


def test_day_don_khong_truyen_nguon_thi_dung_nguon_ghi(monkeypatch):
    from tests.unit.commerce.test_day_don_erp import NguonGhiGia

    _adapter(monkeypatch)
    nguon = NguonGhiGia()
    da_dong_bo: list[str] = []

    async def dong_bo_ghi():
        da_dong_bo.append("ghi")

    monkeypatch.setattr(nha_may, "dong_bo_ghi_neu_can", dong_bo_ghi)
    monkeypatch.setattr(nha_may, "tao_nguon_ghi", lambda: nguon)
    monkeypatch.setattr(
        nha_may, "tao_nguon",
        lambda: pytest.fail("adapter mà đẩy đơn qua NGUỒN ĐỌC là đẩy vào tệp"))

    kq = _day()
    assert kq.ket_cuc == "xong" and kq.erp_ma_don == "SO-1"
    assert nguon.da_goi == ["tim_don", "bao_dam_khach", "tao_don"]
    assert da_dong_bo == ["ghi"]


def test_nguon_khong_ghi_duoc_thi_cau_loi_nhac_ca_bien_dich_day(monkeypatch):
    monkeypatch.setattr(settings, "erp_loai", "tep")
    monkeypatch.setattr(settings, "erp_dich_day_don", "")
    monkeypatch.setattr(settings, "erp_ghi_don", True)
    kq = _day(nguon=NguonGia())
    assert kq.ket_cuc == "tu_choi"
    assert "ERP_DICH_DAY_DON" in kq.ly_do and "ERP_LOAI" in kq.ly_do


def test_chinh_sach_lui_dan_cua_hang_cho_khop_vong_thu_lai_cu():
    # Hai mô-đun khai riêng (nhập lẫn nhau là vòng phụ thuộc) — test này là
    # thứ giữ chúng không lệch nhau.
    from agent.erp import hang_cho_day, vong_dong_bo

    assert hang_cho_day.SO_LAN_TOI_DA == vong_dong_bo.SO_LAN_TOI_DA
    for n in range(0, 14):
        assert hang_cho_day.tre_lan_sau(n) == vong_dong_bo.tre_lan_sau(n), n


def test_ba_chu_thich_khong_con_noi_erp_loai_doi_duoc_luc_dang_chay():
    """`ERP_LOAI` chỉ đổi qua `.env` + khởi động lại; chú thích nói ngược là bẫy cho người sửa sau."""
    import agent.giao_dien as giao_dien
    import agent.main as main

    for mo_dun in (giao_dien, main):
        ma = inspect.getsource(mo_dun)
        assert "ERP_LOAI đổi được lúc đang chạy" not in ma, mo_dun.__name__
        assert "`ERP_LOAI` đổi được lúc đang chạy" not in ma, mo_dun.__name__
        assert "đổi `ERP_LOAI` trên dashboard" not in ma, mo_dun.__name__
