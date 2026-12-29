"""
Chế độ ADAPTER — người vận hành phải THẤY đúng chế độ, ở mọi màn nói về ERP.

Trước adapter, mọi nơi hiển thị chỉ biết hai trạng thái: `ERP_LOAI=tep` nghĩa
là «CHƯA nối ERP», còn lại là «đang nối». Giữ nguyên thì cửa hàng chạy adapter
(đúng cấu hình, ERPNext đang nhận đơn) sẽ thấy sức khoẻ vàng «CHƯA nối ERP
thật», màn Kết nối nói «CHƯA dùng ERPNext», bộ kiểm kết nối CHẶN «ERP_LOAI vẫn
là tep» — ba lời nói dối cùng lúc, và người đọc quen dần với việc bỏ qua.

Chiều ngược cũng canh: `tep` thuần không được đổi một chữ.

Không Postgres, không mạng. Phần đếm đơn kẹt chạy SQL thật nằm ở
tests/integration/commerce/test_adapter_erpnext_hang_cho_day.py.
"""
from __future__ import annotations

import pytest

from agent import he_thong, suc_khoe
from agent.config import settings
from agent.erp import kiem_ket_noi, nha_may
from agent.erp.cong import Cong
from agent.erp.hop_dong import SanPhamERP
from agent.security import du_lieu_ca_nhan
from scripts.maintenance import san_sang
from tests.erp_gia import NguonGia, chay

NHAN = "ERPNext nhận đơn — kho của hệ thống là chính"


@pytest.fixture(autouse=True)
def _sach():
    nha_may.dat_lai()
    yield
    nha_may.dat_lai()


def _adapter(monkeypatch, *, ghi_don: bool = True) -> None:
    monkeypatch.setattr(settings, "erp_loai", "tep")
    monkeypatch.setattr(settings, "erp_dich_day_don", "erpnext")
    monkeypatch.setattr(settings, "single_sor_cutover_locked", False)
    monkeypatch.setattr(settings, "erp_ghi_don", ghi_don)
    monkeypatch.setattr(settings, "erpnext_url", "http://erp.kiemthu.invalid")


class ErpNextGia(NguonGia):
    """ERPNext giả cho đường GHI: đọc được danh mục Item, ẩn danh được khách."""

    ten = "erpnext"

    def __init__(self, ma_item: tuple[str, ...] = (), hong: bool = False):
        super().__init__(san_pham=[SanPhamERP(ma=m, ten=m) for m in ma_item], hong=hong)
        self.da_an_danh: list[str] = []

    async def tim_don(self, khoa):
        return None

    async def bao_dam_khach(self, ten, sdt, dia_chi):
        return "KH-1"

    async def tao_don(self, khoa, khach_id, dong, ghi_chu=""):
        raise AssertionError("màn hiển thị / ẩn danh không được tạo đơn")

    async def trang_thai_giao(self, erp_ma_don):
        return None

    async def an_danh_khach(self, sdt: str) -> int:
        self._dem("an_danh_khach")
        self.da_an_danh.append(sdt)
        return 1


def _cong_ghi(monkeypatch, nguon) -> Cong:
    """Tiêm cổng GHI giả; cổng ĐỌC bị cấm để lộ ra nơi nào hỏi nhầm cổng."""
    c = Cong(nguon, ttl_ton=0.0, ngat_mach_so_lan=1, ngat_mach_giay=30.0)
    monkeypatch.setattr(nha_may, "_cong_ghi", c)
    monkeypatch.setattr(nha_may, "tao_nguon_ghi", lambda: nguon)

    async def khong_dong_bo():
        return None

    monkeypatch.setattr(nha_may, "dong_bo_ghi_neu_can", khong_dong_bo)
    monkeypatch.setattr(nha_may, "kiem_loi_ghi_neu_can", lambda: None)
    return c


# --- Sức khoẻ: mục «Kho / ERP» ---------------------------------------------

def test_suc_khoe_adapter_song_thi_tot_va_noi_dung_che_do(monkeypatch):
    _adapter(monkeypatch)
    nguon = ErpNextGia()
    _cong_ghi(monkeypatch, nguon)
    m = chay(suc_khoe._kiem_erp())
    assert m["trang_thai"] == suc_khoe.TOT, m
    assert "kho của hệ thống là chính" in m["ghi_chu"] and "ERPNext" in m["ghi_chu"]
    assert "CHƯA nối ERP" not in m["ghi_chu"]
    assert nguon.so_lan_goi.get("suc_khoe") == 1, "phải hỏi sức khoẻ của ERPNext (cổng GHI), không phải của tệp"


def test_suc_khoe_adapter_erpnext_chet_thi_canh_bao_va_noi_don_van_nguyen(monkeypatch):
    # KHÔNG «Tốt» (xanh giả), và cũng KHÔNG «Hỏng»: ở adapter ERPNext chết
    # không làm cửa hàng ngừng phục vụ — đơn vẫn chốt, chỉ xếp hàng chờ đẩy.
    # Đỏ ở đây là đỏ oan, và bảng đỏ oan là bảng người ta thôi đọc.
    _adapter(monkeypatch)
    _cong_ghi(monkeypatch, ErpNextGia(hong=True))
    m = chay(suc_khoe._kiem_erp())
    assert m["trang_thai"] == suc_khoe.CANH_BAO, m
    assert "ERPNext" in m["ghi_chu"] and "đơn vẫn" in m["ghi_chu"].lower()


def test_suc_khoe_adapter_ma_tam_dung_ghi_don_thi_canh_bao(monkeypatch):
    # Bật adapter mà quên công tắc: không đơn nào sang ERPNext, không lỗi nào báo.
    _adapter(monkeypatch, ghi_don=False)
    _cong_ghi(monkeypatch, ErpNextGia())
    m = chay(suc_khoe._kiem_erp())
    assert m["trang_thai"] == suc_khoe.CANH_BAO, m
    assert "ERP_GHI_DON" in m["ghi_chu"]


def test_suc_khoe_adapter_thieu_cau_hinh_erpnext_thi_hong(monkeypatch):
    # Khác ERPNext chết tạm: thiếu URL/khoá thì KHÔNG BAO GIỜ tự hồi, hàng chờ
    # chỉ dài ra. Phải có người sửa cấu hình → đỏ.
    _adapter(monkeypatch)

    def thieu():
        raise ValueError("Thiếu ERPNEXT_URL")

    monkeypatch.setattr(nha_may, "cong_ghi", thieu)
    m = chay(suc_khoe._kiem_erp())
    assert m["trang_thai"] == suc_khoe.HONG, m
    assert "ERPNEXT_URL" in m["ghi_chu"]


def test_suc_khoe_cau_hinh_vo_nghia_thi_hong_kem_cach_sua(monkeypatch):
    _adapter(monkeypatch)
    monkeypatch.setattr(settings, "erp_loai", "odoo")
    m = chay(suc_khoe._kiem_erp())
    assert m["trang_thai"] == suc_khoe.HONG and "ERP_DICH_DAY_DON" in m["ghi_chu"]


# --- Màn Hệ thống ---------------------------------------------------------

def test_he_thong_adapter_khong_noi_chua_noi_erp_va_mo_duoc_erpnext(monkeypatch):
    _adapter(monkeypatch)
    d = he_thong.muc_erp()
    assert NHAN in d["mo_ta"] and "CHƯA nối ERP" not in d["mo_ta"]
    assert d["url"] == "http://erp.kiemthu.invalid" and d["can_dang_nhap"] is True

    # Chiều ngược: tep thuần giữ nguyên câu cũ.
    monkeypatch.setattr(settings, "erp_dich_day_don", "")
    assert "CHƯA nối ERP" in he_thong.muc_erp()["mo_ta"]


# --- Bộ kiểm kết nối (màn Kho → «Thử kết nối», scripts.integrations.thu_erp) -----

def _muc(bc: dict, ten: str) -> dict | None:
    return next((m for m in bc["muc"] if m["ten"] == ten), None)


def test_kiem_ket_noi_adapter_khong_chan_vi_erp_loai_tep(monkeypatch):
    from agent.erp import tep

    _adapter(monkeypatch)
    _cong_ghi(monkeypatch, ErpNextGia(ma_item=("SP1", "SP2")))

    async def danh_muc(self, chi_ban_duoc=True):
        return [SanPhamERP(ma=m, ten=m) for m in ("SP1", "SP2", "SP3")]

    monkeypatch.setattr(tep.NguonTep, "danh_sach_san_pham", danh_muc)

    bc = chay(kiem_ket_noi.kiem_tat_ca())
    assert bc["che_do"] == "adapter_erpnext" and bc["erp_loai"] == "tep"
    assert all("ERP_LOAI vẫn là 'tep'" not in m["ghi_chu"] for m in bc["muc"]), bc["muc"]
    assert NHAN in _muc(bc, "Chế độ")["ghi_chu"]
    assert _muc(bc, "Kết nối")["trang_thai"] == kiem_ket_noi.TOT
    assert bc["san_sang"] is True

    # Ca hỏng hay gặp nhất của adapter, bắt TRƯỚC khi có đơn bị từ chối: mã
    # hàng của hệ thống chưa có Item bên ERPNext.
    ma = _muc(bc, "Mã hàng bên ERPNext")
    assert ma["trang_thai"] == kiem_ket_noi.CANH_BAO and "SP3" in ma["ghi_chu"]
    assert "item_code" in ma["goi_y"]


def test_kiem_ket_noi_adapter_erpnext_khong_xac_thuc_duoc_thi_chan(monkeypatch):
    _adapter(monkeypatch)
    _cong_ghi(monkeypatch, ErpNextGia(hong=True))
    bc = chay(kiem_ket_noi.kiem_tat_ca())
    assert bc["san_sang"] is False
    assert _muc(bc, "Kết nối")["trang_thai"] == kiem_ket_noi.CHAN


def test_kiem_ket_noi_adapter_tam_dung_thi_canh_bao(monkeypatch):
    _adapter(monkeypatch, ghi_don=False)
    _cong_ghi(monkeypatch, ErpNextGia(ma_item=("SP1",)))
    bc = chay(kiem_ket_noi.kiem_tat_ca())
    m = _muc(bc, "Đẩy đơn")
    assert m["trang_thai"] == kiem_ket_noi.CANH_BAO and "ERP_GHI_DON" in m["ghi_chu"]


# --- Màn Kết nối tích hợp ----------------------------------------------------

def test_man_ket_noi_noi_erpnext_dang_duoc_dung_de_nhan_don(monkeypatch):
    from agent.api.integrations import ket_noi_tich_hop as api_kn

    _adapter(monkeypatch)
    erp = api_kn._che_do_van_hanh()["erp"]
    assert erp["nhan"] == NHAN
    # `ma` vẫn là NGUỒN ĐỌC: giá/tồn đọc từ kho của hệ thống, không đổi nghĩa khoá cũ.
    assert erp["ma"] == "tep" and erp["dich_day_don"] == "erpnext"

    sd = api_kn._trang_thai_su_dung("erpnext")
    assert sd["dang_dung"] is True and sd["ma"] == "dang_su_dung"
    assert "nhận đơn" in sd["giai_thich"] and "nguồn giá" not in sd["giai_thich"]

    ghi_chu = " ".join(api_kn._ghi_chu("erpnext"))
    assert "CHƯA dùng ERPNext" not in ghi_chu

    # Chiều ngược — tep thuần: đúng các câu cũ.
    monkeypatch.setattr(settings, "erp_dich_day_don", "")
    erp0 = api_kn._che_do_van_hanh()["erp"]
    assert erp0["nhan"] == "Dữ liệu nội bộ" and erp0["dich_day_don"] == ""
    assert api_kn._trang_thai_su_dung("erpnext")["dang_dung"] is False
    assert "CHƯA dùng ERPNext" in " ".join(api_kn._ghi_chu("erpnext"))


# --- san_sang -----------------------------------------------------------------

def test_san_sang_noi_che_do_dang_chay_bang_mot_dong():
    doc = san_sang.doc_che_do_erp
    for che_do, phai_co in (
        ("khong_erp", "Không ERP"),
        ("nguon_duy_nhat_erpnext", "nguồn duy nhất"),
        ("odoo", "Odoo"),
    ):
        m = doc(che_do)
        assert m["muc"] == san_sang.DU and phai_co in m["ghi"], m

    hang = {"cho_day": 2, "khong_nhan": 0, "cho_lau_nhat_phut": 1, "ma_khong_nhan": []}
    m = doc("adapter_erpnext", ghi_don=True, hang_cho=hang)
    assert m["muc"] == san_sang.DU and NHAN in m["ghi"] and "2 đơn" in m["ghi"]


def test_san_sang_bat_cau_hinh_nua_voi():
    doc = san_sang.doc_che_do_erp
    # Cấu hình vô nghĩa: CHẶN, và câu lỗi của nhà máy (đã kèm cách sửa) hiện nguyên.
    m = doc("", loi_cau_hinh="ERP_LOAI=odoo không đi cùng ERP_DICH_DAY_DON=erpnext được")
    assert m["muc"] == san_sang.CHAN and "ERP_DICH_DAY_DON" in m["ghi"]

    # Adapter mà quên công tắc: không đơn nào sang ERPNext.
    m = doc("adapter_erpnext", ghi_don=False,
            hang_cho={"cho_day": 0, "khong_nhan": 0, "cho_lau_nhat_phut": 0, "ma_khong_nhan": []})
    assert m["muc"] == san_sang.CANH_BAO and "ERP_GHI_DON" in m["ghi"] + m["sua"]

    # Không đếm được hàng chờ thì KHÔNG được báo «đủ».
    m = doc("adapter_erpnext", ghi_don=True, hang_cho=None)
    assert m["muc"] == san_sang.CANH_BAO

    # Bật ghi đơn mà KHÔNG có đích đẩy nào (tep thuần): ở chế độ này mỗi đơn
    # chốt bị «ERP từ chối» rồi HUỶ. Đây là nửa-cấu-hình nguy hiểm nhất của
    # người định bật adapter mà quên ERP_DICH_DAY_DON.
    m = doc("khong_erp", ghi_don=True)
    assert m["muc"] == san_sang.CHAN and "ERP_DICH_DAY_DON" in m["sua"]
    assert doc("khong_erp", ghi_don=False)["muc"] == san_sang.DU


# --- Ẩn danh khách (PDPL) ------------------------------------------------------

def test_an_danh_o_adapter_di_qua_nguon_ghi_ke_ca_khi_dang_tam_dung(monkeypatch):
    """
    Ở adapter ERP_GHI_DON là nút TẠM DỪNG, không phải «chưa từng bật»: ERPNext
    có thể đang giữ tên và số điện thoại của khách từ trước lúc tạm dừng. Báo
    «ERP chưa từng nhận dữ liệu khách nào» ở đó là một bản ghi SAI SỰ THẬT về
    nghĩa vụ xoá dữ liệu.
    """
    _adapter(monkeypatch, ghi_don=False)
    nguon = ErpNextGia()
    _cong_ghi(monkeypatch, nguon)
    monkeypatch.setattr(
        nha_may, "tao_nguon",
        lambda: pytest.fail("ẩn danh ở adapter mà hỏi NGUỒN ĐỌC (tệp) là không ẩn danh gì cả"))

    kq = chay(du_lieu_ca_nhan.an_danh_ben_erp("0912 345 678"))
    assert kq["ap_dung"] is True and kq["da_lam"] is True and kq["so_ban_ghi"] == 1
    assert nguon.da_an_danh == [du_lieu_ca_nhan.chuan_hoa_sdt("0912 345 678")]


def test_an_danh_o_adapter_erpnext_khong_voi_toi_thi_noi_chua_lam(monkeypatch):
    _adapter(monkeypatch)
    _cong_ghi(monkeypatch, ErpNextGia(hong=True))
    kq = chay(du_lieu_ca_nhan.an_danh_ben_erp("0912345678"))
    assert kq["ap_dung"] is True and kq["da_lam"] is False
    assert "CHƯA" in kq["ghi_chu"]


def test_san_sang_erp_khong_tra_loi_o_adapter_la_canh_bao_khong_chan(monkeypatch):
    # Ở «nguồn duy nhất» ERP chết là giá/tồn thành số cũ → CHẶN. Ở adapter
    # giá/tồn nằm ở hệ thống, ERPNext chết chỉ làm đơn dồn lại — cửa hàng vẫn
    # bán được, nên bảng sẵn sàng không được đỏ vì nó. Nhưng cũng không được
    # nói «không dùng ERP» như chế độ tệp thuần: đó là xanh giả.
    from scripts.maintenance import san_sang as ss

    song = ss.doc_erp_song_adapter(None)
    assert song["muc"] == ss.DU and "ERPNext" in song["ghi"]
    chet = ss.doc_erp_song_adapter("ConnectError")
    assert chet["muc"] == ss.CANH_BAO
    assert "ConnectError" in chet["ghi"] and "đơn vẫn chốt" in chet["ghi"]
    assert chet["sua"]

    _adapter(monkeypatch)

    async def chet_han():
        return "ConnectError"

    monkeypatch.setattr(ss, "_erpnext_dich_day_tra_loi", chet_han)
    m = chay(ss.kiem_erp_song())
    assert m["muc"] == ss.CANH_BAO and "không dùng ERP" not in m["ghi"]
