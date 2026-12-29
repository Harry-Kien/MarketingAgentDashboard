"""
Đơn luồng cũ kẹt `cho_dong_bo` ở chế độ ERPNext phải LỘ RA — trên Postgres thật.

CHUYỆN GÌ
---------
`vong_dong_bo_loop` đứng yên khi cửa hàng chạy ERPNext Single SoR: đó là
quyết định kiến trúc (một nguồn sự thật, đơn đi qua lệnh bền vững), test này
KHÔNG đòi bật lại vòng cũ. Nhưng đơn luồng cũ (`che_do_giao_dich='legacy'`)
đang `cho_dong_bo` đúng lúc chuyển chế độ thì không còn ai đẩy: không lỗi,
không cảnh báo, khách đã được báo «đã ghi nhận» và chờ mãi.

Ba chỗ phải nói ra, cả ba chạy câu SQL THẬT ở đây:
  * `vong_dong_bo.don_cu_ket_cho_dong_bo()` — đếm + liệt kê;
  * `san_sang.kiem_don_cu_ket()` — mục cảnh báo của phép kiểm sẵn sàng;
  * `vong_dong_bo_loop()` — một dòng WARNING ngay nhịp đầu sau khởi động.

Và chiều ngược: không có đơn kẹt thì sạch; chế độ kho PostgreSQL mặc định
thì KHÔNG báo (ở đó vòng cũ vẫn tự thử lại — báo là vàng oan).
"""
from __future__ import annotations

import asyncio
import logging
import uuid
from contextlib import asynccontextmanager

import pytest

from agent import db
from agent.config import settings
from agent.erp import vong_dong_bo
from scripts.maintenance import san_sang
from tests.integration.commerce.test_bug17_04_huy_don_van_don_ton_kho import _mo_pool

TEN_LOG = "agent.erp.vong_dong_bo"


class _DungVong(Exception):
    """Vòng nền chạy mãi; test cắt nó ở lần ngủ cuối nhịp."""


@asynccontextmanager
async def _csdl(dsn: str):
    from scripts.setup.dung_csdl_kiem_thu import dung

    await dung(dsn)
    pool = await _mo_pool(dsn)
    try:
        yield
    finally:
        await pool.close()
        db._pool = None


async def _them_don(trang_thai: str, *, phut_truoc: int = 0) -> str:
    """Đơn luồng cũ tối thiểu — cột `che_do_giao_dich` lấy mặc định `legacy` của migration."""
    oid = uuid.uuid4()
    ma_don = f"KET-{oid.hex[:8].upper()}"
    items = [{"ma": "SP-KET", "ten": "Serum", "don_gia": 150000, "so_luong": 1, "thanh_tien": 150000}]
    await db.execute(
        """
        INSERT INTO orders (id, ma_don, channel, khach_ten, khach_sdt, khach_dia_chi,
                            items, tong_tien, trang_thai, created_at)
        VALUES ($1, $2, 'webchat', 'Khách kẹt', '0909123456', '12 Lê Lợi, Quận 1',
                $3::jsonb, 150000, $4, now() - make_interval(mins => $5))
        """,
        oid, ma_don, items, trang_thai, phut_truoc,
    )
    return ma_don


async def _mot_nhip_vong_nen(monkeypatch) -> None:
    """Chạy `vong_dong_bo_loop` THẬT đúng một nhịp rồi cắt ở lần ngủ cuối nhịp."""
    ngu_that = asyncio.sleep

    async def ngu(giay, *a, **k):
        if giay == vong_dong_bo.MOI_GIAY:
            raise _DungVong
        return await ngu_that(giay, *a, **k)

    monkeypatch.setattr(vong_dong_bo.asyncio, "sleep", ngu)
    with pytest.raises(_DungVong):
        await vong_dong_bo.vong_dong_bo_loop()


def _canh_bao(caplog) -> list[logging.LogRecord]:
    return [r for r in caplog.records if r.name == TEN_LOG and r.levelno >= logging.WARNING]


def _dat_che_do(monkeypatch, loai: str) -> None:
    monkeypatch.setattr(settings, "erp_loai", loai)
    monkeypatch.setattr(settings, "single_sor_cutover_locked", False, raising=False)
    # Tắt hẳn phần đẩy đơn của vòng cũ: test này chỉ canh việc BÁO, không được
    # vô tình gọi ERP ở chế độ mặc định.
    monkeypatch.setattr(settings, "erp_ghi_don", False)


def test_co_don_ket_o_erpnext_thi_ham_dem_san_sang_va_vong_nen_deu_bao(
        csdl_kiem_thu, monkeypatch, caplog):
    async def kich_ban():
        async with _csdl(csdl_kiem_thu):
            # Đơn được ghi lúc cửa hàng còn chạy luồng cũ…
            cu = await _them_don("cho_dong_bo", phut_truoc=190)
            moi = await _them_don("cho_dong_bo", phut_truoc=5)
            await _them_don("da_chot")          # không kẹt: không được đếm
            await _them_don("cho_duyet")
            # …rồi cửa hàng chuyển sang ERPNext.
            _dat_che_do(monkeypatch, "erpnext")

            ket = await vong_dong_bo.don_cu_ket_cho_dong_bo()
            assert ket["so_don"] == 2
            assert ket["ma_don"] == [cu, moi], "liệt kê đơn kẹt LÂU NHẤT trước"
            assert 189 <= ket["lau_nhat_phut"] <= 192
            # «Mồ côi» = ĐÚNG tập đơn vòng cũ từng nhận đẩy, trên câu SQL thật.
            cua_vong_cu = await vong_dong_bo.PostgresKhoDon().don_cho_dong_bo()
            assert [d["ma_don"] for d in cua_vong_cu] == ket["ma_don"]

            muc = await san_sang.kiem_don_cu_ket()
            assert muc["muc"] == san_sang.CANH_BAO, muc
            assert "2 đơn" in muc["ghi"] and cu in muc["ghi"] and "ERPNext" in muc["ghi"]
            assert muc["sua"], "cảnh báo mà không nói làm gì tiếp là cảnh báo bỏ đó"

            with caplog.at_level(logging.INFO, logger=TEN_LOG):
                await _mot_nhip_vong_nen(monkeypatch)
            (dong,) = _canh_bao(caplog)
            assert "2 đơn" in dong.getMessage() and cu in dong.getMessage()

            # Đơn B1-Lean không thuộc vòng cũ: lệnh bền vững lo, không tính là kẹt.
            await db.execute("UPDATE orders SET che_do_giao_dich='b1_lean' WHERE ma_don=$1", moi)
            ket2 = await vong_dong_bo.don_cu_ket_cho_dong_bo()
            assert ket2["so_don"] == 1 and ket2["ma_don"] == [cu]

            # Giới hạn liệt kê không được làm sai con số: 1 mã, vẫn đếm đủ.
            await db.execute("UPDATE orders SET che_do_giao_dich='legacy' WHERE ma_don=$1", moi)
            ket3 = await vong_dong_bo.don_cu_ket_cho_dong_bo(gioi_han=1)
            assert ket3["so_don"] == 2 and ket3["ma_don"] == [cu]
    asyncio.run(kich_ban())


def test_khong_co_don_ket_o_erpnext_thi_sach(csdl_kiem_thu, monkeypatch, caplog):
    async def kich_ban():
        async with _csdl(csdl_kiem_thu):
            await _them_don("da_chot")
            await _them_don("da_huy")
            _dat_che_do(monkeypatch, "erpnext")

            ket = await vong_dong_bo.don_cu_ket_cho_dong_bo()
            assert ket == {"so_don": 0, "ma_don": [], "lau_nhat_phut": 0}
            muc = await san_sang.kiem_don_cu_ket()
            assert muc["muc"] == san_sang.DU, muc

            with caplog.at_level(logging.INFO, logger=TEN_LOG):
                await _mot_nhip_vong_nen(monkeypatch)
            assert _canh_bao(caplog) == []
    asyncio.run(kich_ban())


@pytest.mark.parametrize("loai", ["tep", "odoo"])
def test_che_do_mac_dinh_co_don_cho_dong_bo_cung_khong_bao(csdl_kiem_thu, monkeypatch, caplog, loai):
    """Chế độ kho PostgreSQL: đơn `cho_dong_bo` là việc của vòng cũ — mục này không vàng oan."""
    async def kich_ban():
        async with _csdl(csdl_kiem_thu):
            await _them_don("cho_dong_bo", phut_truoc=300)
            _dat_che_do(monkeypatch, loai)

            da_hoi: list[int] = []
            dem_that = vong_dong_bo.don_cu_ket_cho_dong_bo

            async def soi(*a, **k):
                da_hoi.append(1)
                return await dem_that(*a, **k)
            monkeypatch.setattr(vong_dong_bo, "don_cu_ket_cho_dong_bo", soi)

            muc = await san_sang.kiem_don_cu_ket()
            assert muc["muc"] == san_sang.DU, muc
            if loai == "tep":
                # Chỉ `tep` chạy vòng thật: với `odoo` nhịp đầu của vòng đi đối
                # soát tồn kho qua mạng tới một Odoo không tồn tại — treo test
                # vì một việc không liên quan gì tới mục đang canh.
                with caplog.at_level(logging.INFO, logger=TEN_LOG):
                    await _mot_nhip_vong_nen(monkeypatch)
                assert _canh_bao(caplog) == []
            assert da_hoi == [], "chế độ mặc định không cần và không được hỏi mục này"
    asyncio.run(kich_ban())
