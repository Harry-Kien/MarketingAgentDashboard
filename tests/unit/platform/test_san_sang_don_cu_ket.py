"""
Mục «Đơn cũ chờ đồng bộ» của phép kiểm sẵn sàng — phần không cần Postgres.

Bản chạy câu SQL thật: tests/integration/commerce/test_don_cu_ket_cho_dong_bo_erpnext.py.

Mục này sinh ra để một tình trạng IM LẶNG lộ ra (đơn luồng cũ kẹt `cho_dong_bo`
sau khi cửa hàng chuyển sang ERPNext, không vòng nào đẩy nữa). Hai cách nó
tự biến thành vô dụng, đều canh ở đây:
  * vàng oan ở chế độ mặc định — bảng vàng oan là bảng người ta thôi đọc;
  * xanh giả khi không hỏi được CSDL — «không biết» mà báo «đủ».
"""
from __future__ import annotations

import asyncio
import inspect

import pytest

from agent import db
from agent.config import settings
from agent.erp import vong_dong_bo
from scripts.maintenance import san_sang as ss

KET = {"so_don": 3, "ma_don": ["DH-1", "DH-2", "DH-3"], "lau_nhat_phut": 200}


def test_co_don_ket_o_single_sor_la_canh_bao_noi_ro_don_nao_va_lam_gi():
    muc = ss.doc_don_cu_ket(True, KET)
    assert muc["ten"] == "Đơn cũ chờ đồng bộ" and muc["muc"] == ss.CANH_BAO
    assert "3 đơn" in muc["ghi"] and "DH-1" in muc["ghi"] and "3 giờ" in muc["ghi"]
    assert "ERPNext" in muc["ghi"]
    assert "KHÔNG tự đẩy lại" in muc["sua"] and "Sales Order" in muc["sua"]


def test_khong_don_ket_o_single_sor_la_du():
    for ket in ({"so_don": 0, "ma_don": [], "lau_nhat_phut": 0}, {}):
        muc = ss.doc_don_cu_ket(True, ket)
        assert muc["muc"] == ss.DU and "không đơn" in muc["ghi"]


def test_che_do_mac_dinh_la_du_ke_ca_khi_co_don_cho_dong_bo():
    """Chế độ kho PostgreSQL: vòng cũ còn chạy, đơn chờ là việc của nó — không vàng oan."""
    muc = ss.doc_don_cu_ket(False, KET)
    assert muc["muc"] == ss.DU and "không áp dụng" in muc["ghi"]


def test_danh_sach_bi_cat_thi_con_so_van_la_tong_that():
    ket = {"so_don": 40, "ma_don": [f"DH-{i}" for i in range(20)], "lau_nhat_phut": 45}
    cau = vong_dong_bo.mo_ta_don_cu_ket(ket)
    assert cau.startswith("40 đơn") and "DH-0" in cau and "…" in cau and "45 phút" in cau
    assert "DH-7" not in cau, "liệt kê cả 20 mã vào một dòng bảng là dòng không ai đọc"
    assert "…" not in vong_dong_bo.mo_ta_don_cu_ket({"so_don": 1, "ma_don": ["DH-X"], "lau_nhat_phut": 1})


@pytest.mark.parametrize("hong_o", ["mo", "doc"])
def test_single_sor_mat_csdl_thi_canh_bao_khong_xanh_gia_khong_lo_bi_mat(monkeypatch, hong_o):
    async def mo():
        if hong_o == "mo":
            raise ConnectionRefusedError("postgresql://user:BI_MAT@db")

    async def doc(*a, **k):
        raise TimeoutError("postgresql://user:BI_MAT@db")

    monkeypatch.setattr(settings, "erp_loai", "erpnext")
    monkeypatch.setattr(db, "init_db", mo)
    monkeypatch.setattr(db, "fetch", doc)
    muc = asyncio.run(ss.kiem_don_cu_ket())
    assert muc["muc"] == ss.CANH_BAO and "CSDL" in muc["ghi"]
    assert "BI_MAT" not in str(muc)


def test_che_do_mac_dinh_khong_mo_csdl(monkeypatch):
    """Mục không áp dụng thì không được vàng vì CSDL đang tắt."""
    async def no(*a, **k):
        raise AssertionError("chế độ mặc định mà vẫn chạm CSDL")

    monkeypatch.setattr(settings, "erp_loai", "tep")
    monkeypatch.setattr(settings, "single_sor_cutover_locked", False, raising=False)
    monkeypatch.setattr(db, "init_db", no)
    monkeypatch.setattr(db, "fetch", no)
    assert asyncio.run(ss.kiem_don_cu_ket())["muc"] == ss.DU


def test_muc_co_trong_bang_san_sang():
    # Viết phép kiểm rồi quên nối vào `chay()` là mã chết đội lốt tính năng.
    assert "await kiem_don_cu_ket()" in inspect.getsource(ss.chay)
