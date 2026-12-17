"""
Chốt "8 lần sai" phải đứng vững khi kẻ dò bắn SONG SONG.

Bản cũ kiểm số lần sai lúc vào, đọc CSDL, băm scrypt, RỒI mới ghi lần sai.
Bắn 40 lượt cùng lúc thì cả 40 đều thấy bộ đếm là 0 và đều được thử — chốt
chỉ chặn người gõ lần lượt, tức là người thật, còn máy dò thì không.
"""
from __future__ import annotations

import asyncio

import pytest

from agent.security import xac_thuc
from tests.integration.customers.test_pham_vi_that import _chay


@pytest.fixture(autouse=True)
def _sach():
    xac_thuc._that_bai.clear()
    yield
    xac_thuc._that_bai.clear()


def _dem_bam(monkeypatch):
    dem = []
    that = xac_thuc.kiem_mat_khau
    monkeypatch.setattr(xac_thuc, "kiem_mat_khau", lambda *a: (dem.append(1), that(*a))[1])
    return dem


def test_ban_song_song_chi_duoc_thu_toi_da_tam_lan(csdl_kiem_thu, monkeypatch):
    dem = _dem_bam(monkeypatch)

    async def kich_ban(pool, ids):
        await pool.execute("UPDATE nguoi_dung SET mat_khau_bam = $1", xac_thuc.bam_mat_khau("dung-roi"))
        return await asyncio.gather(*(xac_thuc.dang_nhap("thao", f"sai{i}") for i in range(40)))

    assert not any(_chay(csdl_kiem_thu, kich_ban))
    assert len(dem) <= xac_thuc.DANG_NHAP_TOI_DA


def test_dang_nhap_dung_khong_bi_tinh_la_sai(csdl_kiem_thu):
    async def kich_ban(pool, ids):
        await pool.execute("UPDATE nguoi_dung SET mat_khau_bam = $1", xac_thuc.bam_mat_khau("dung-roi"))
        return [await xac_thuc.dang_nhap("thao", "dung-roi", ip="1.2.3.4") for _ in range(10)]

    assert all(_chay(csdl_kiem_thu, kich_ban))
    assert not xac_thuc._that_bai, "đăng nhập đúng không được để lại lần sai, kể cả theo IP"


def test_csdl_loi_khong_tinh_la_go_sai(monkeypatch):
    """CSDL chập chờn mà tính là gõ sai thì khi nó sống lại, cả cửa hàng bị khoá 15 phút."""
    async def hong(*a):
        raise ConnectionError("CSDL chưa lên")

    monkeypatch.setattr(xac_thuc.db, "fetchrow", hong)
    with pytest.raises(ConnectionError):
        asyncio.run(xac_thuc.dang_nhap("thao", "x", ip="1.2.3.4"))
    assert not xac_thuc._that_bai
