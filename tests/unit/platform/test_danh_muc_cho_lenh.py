"""Các lệnh dữ liệu khi chưa dùng được CSDL: chạy tiếp bằng hàng mẫu, nhưng không giả làm hàng thật."""
from __future__ import annotations

import asyncio

import asyncpg
import pytest

from agent import db
from scripts.data import danh_muc_cua_hang, sinh_tai_lieu_san_pham


@pytest.mark.parametrize("loi", [ConnectionRefusedError("x"), asyncpg.InvalidPasswordError("x"),
                                 asyncpg.InvalidCatalogNameError("x")])
def test_khong_vao_duoc_csdl_thi_hang_mau_va_noi_ra(monkeypatch, capsys, loi):
    async def hong():
        raise loi

    monkeypatch.setattr(db, "init_db", hong)
    assert asyncio.run(danh_muc_cua_hang.doc())["du_lieu_mau"] is True
    assert "HÀNG MẪU" in capsys.readouterr().out


def test_loi_khac_thi_van_nem(monkeypatch):
    async def hong():
        raise RuntimeError("migration hỏng")

    monkeypatch.setattr(db, "init_db", hong)
    with pytest.raises(RuntimeError):
        asyncio.run(danh_muc_cua_hang.doc())


def test_khong_sinh_tai_lieu_tri_thuc_tu_hang_mau(monkeypatch, tmp_path):
    """AI trích nguyên văn tài liệu này cho khách: sinh từ hàng mẫu là tư vấn món cửa hàng không bán."""
    async def mau():
        return {"du_lieu_mau": True, "san_pham": [{"ma": "M", "ten": "Mẫu"}]}

    monkeypatch.setattr(danh_muc_cua_hang, "doc", mau)
    monkeypatch.setattr(sinh_tai_lieu_san_pham, "RA", tmp_path / "ra.md")
    assert sinh_tai_lieu_san_pham.main() == 1
    assert not (tmp_path / "ra.md").exists()


def test_import_bo_sinh_cau_hoi_khong_mo_csdl_khong_ghi_tep(monkeypatch, tmp_path):
    """Lối vào cũ và test đều import module này: mở CSDL lúc ấy là nâng cấp lược đồ máy đang chạy thật."""
    import runpy

    async def cam():
        raise AssertionError("đã mở CSDL khi chỉ import")

    monkeypatch.setattr(db, "init_db", cam)
    monkeypatch.setenv("BO_CAU_VANG_DICH", str(tmp_path / "x.jsonl"))
    runpy.run_module("scripts.evaluation.sinh_bo_cau_vang", run_name="chi_import")
    assert not (tmp_path / "x.jsonl").exists()
