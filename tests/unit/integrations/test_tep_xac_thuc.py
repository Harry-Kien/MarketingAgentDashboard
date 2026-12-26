"""
Chỗ kiểm tệp xác thực tên miền dùng CHUNG cho app cửa hàng và cổng nền tảng.

Hai tiến trình cùng phơi một thư mục ra Internet không cần đăng nhập. Mỗi nơi
tự viết phép kiểm tên là hai phép kiểm lệch nhau dần, và cái lỏng hơn quyết
định. Các ca dưới canh chỗ dùng chung ấy: thuần (cổng không được kéo theo cấu
hình cửa hàng), đóng, và không bước ra khỏi đúng một thư mục.
"""
from __future__ import annotations

import ast
import os
from pathlib import Path

import pytest

from agent.core import tep_xac_thuc as m

ROOT = Path(__file__).resolve().parents[3]
ZALO = "zalo_verifierAbC123.html"


def test_mo_dun_thuan_chi_dung_thu_vien_chuan():
    """
    Cổng nền tảng nhập mô-đun này. Lỡ nhập `agent.config` ở đây là cổng bắt
    đầu đọc biến môi trường của cửa hàng; lỡ nhập FastAPI là nghiệp vụ biết HTTP.
    """
    cay = ast.parse(Path(m.__file__).read_text(encoding="utf-8"))
    nhap = {a.name.split(".")[0] for n in ast.walk(cay) if isinstance(n, ast.Import) for a in n.names}
    nhap |= {(n.module or "").split(".")[0] for n in ast.walk(cay) if isinstance(n, ast.ImportFrom)}
    assert nhap <= {"__future__", "re", "pathlib"}, nhap


def test_mau_cua_cong_hep_hon_mau_cua_cua_hang():
    assert m.ten_hop_le(ZALO, m.MAU_CONG) is True
    for ten in ("google0123456789abcdef.html", "meta-domain-verification.txt"):
        assert m.ten_hop_le(ten, m.MAU_CUA_HANG) is True
        # Cổng chỉ cần Zalo. Nhận thêm `.txt` là nhận gần như mọi tên tệp văn bản
        # ở gốc tên miền nơi mã cấp quyền OAuth của mọi cửa hàng đi qua.
        assert m.ten_hop_le(ten, m.MAU_CONG) is False


@pytest.mark.parametrize("ten", [
    "../.env", "..\\.env", "a/" + ZALO, "a\\" + ZALO, "zalo_verifier../x.html",
    "zalo_verifier.html", "zalo_verifierABC.exe", "zalo_verifierAbC123.html\n",
    "zalo_verifierAb\x00C123.html", " " + ZALO, ZALO + " ", "", "   ",
    "zalo_verifier" + "a" * 200 + ".html",
])
@pytest.mark.parametrize("mau", ["MAU_CONG", "MAU_CUA_HANG"])
def test_ten_xau_bi_chan_o_ca_hai_mau(ten, mau):
    assert m.ten_hop_le(ten, getattr(m, mau)) is False


def test_chan_vuot_thu_muc_truoc_khi_regex_chay():
    """Mẫu rộng tới mức nhận mọi thứ thì `..` và gạch chéo vẫn không qua."""
    import re

    nhan_het = re.compile(r".*", re.DOTALL)
    assert m.ten_hop_le("binh-thuong", nhan_het) is True
    for ten in ("../x", "a/b", "a\\b", "..", "a..b"):
        assert m.ten_hop_le(ten, nhan_het) is False


def test_tim_tep_chi_tra_tep_nam_thang_trong_thu_muc(tmp_path):
    thu_muc = tmp_path / "xac_thuc"
    (thu_muc / "con").mkdir(parents=True)
    (thu_muc / ZALO).write_text("dung", encoding="utf-8")
    (thu_muc / "con" / ZALO).write_text("trong thu muc con", encoding="utf-8")
    (tmp_path / ZALO).write_text("o thu muc cha", encoding="utf-8")
    (thu_muc / "zalo_verifierLaThuMuc.html").mkdir()

    assert m.tim_tep(thu_muc, ZALO, m.MAU_CONG) == (thu_muc / ZALO).resolve()
    assert m.tim_tep(thu_muc, "zalo_verifierKhongCo.html", m.MAU_CONG) is None
    assert m.tim_tep(thu_muc, "zalo_verifierLaThuMuc.html", m.MAU_CONG) is None
    assert m.tim_tep(thu_muc, "../" + ZALO, m.MAU_CONG) is None
    assert m.tim_tep(thu_muc, "con/" + ZALO, m.MAU_CONG) is None
    assert m.tim_tep(tmp_path / "khong-co-thu-muc", ZALO, m.MAU_CONG) is None


def test_lien_ket_tro_ra_ngoai_thu_muc_khong_duoc_theo(tmp_path):
    thu_muc = tmp_path / "xac_thuc"
    thu_muc.mkdir()
    bi_mat = tmp_path / "bi_mat.txt"
    bi_mat.write_text("khong-duoc-tra-ra", encoding="utf-8")
    try:
        os.symlink(bi_mat, thu_muc / ZALO)
    except (OSError, NotImplementedError):
        pytest.skip("máy này không cho tạo liên kết tượng trưng")

    # Tên đúng mẫu, nằm đúng thư mục, nhưng trỏ ra ngoài: chốt `resolve()` rồi
    # so thư mục cha là thứ duy nhất bắt được ca này.
    assert m.tim_tep(thu_muc, ZALO, m.MAU_CONG) is None


def test_doc_co_gioi_han_khong_doc_qua_tran(tmp_path):
    tep = tmp_path / ZALO
    tep.write_bytes(b"a" * 100)
    assert m.doc_co_gioi_han(tep, 100) == b"a" * 100

    tep.write_bytes(b"a" * 101)
    with pytest.raises(m.TepQuaLon):
        m.doc_co_gioi_han(tep, 100)


def test_app_cua_hang_dung_dung_cho_kiem_chung():
    from agent.api.integrations import xac_thuc_domain as cua_hang

    nguon = Path(cua_hang.__file__).read_text(encoding="utf-8")
    assert "re.compile" not in nguon, "app cửa hàng tự viết mẫu riêng — hai chỗ kiểm sẽ lệch nhau"
    for ten in (ZALO, "google0123456789abcdef.html", "meta.txt", "../.env", "config.py", ""):
        assert cua_hang.hop_le(ten) is m.ten_hop_le(ten, m.MAU_CUA_HANG)
