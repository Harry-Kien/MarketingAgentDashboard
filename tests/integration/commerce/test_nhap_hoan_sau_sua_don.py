"""
Trên Postgres thật: sửa đơn rồi hoàn hàng, và huỷ đơn mà bước trả kho hỏng.

Hai chỗ sổ kho có thể lệch mà KHÔNG nổ:

  1. Trần nhập hàng hoàn bỏ qua dòng `sua_don` — đơn 3 chai sửa còn 1 vẫn cho
     nhập hoàn 3 (kho thừa 2 chai không có trên kệ); đơn 1 sửa lên 3 chỉ cho
     nhập hoàn 1 (2 chai có thật không vào lại được kho).
  2. `huy_don` đặt `da_huy` rồi mới trả kho, ngoài giao dịch. Trả kho ném lỗi
     thì lần bấm lại thấy "đã huỷ từ trước" và trả ok — hàng bị giữ vĩnh viễn
     cho một đơn đã huỷ.

Bản không cần CSDL (đồ giả): tests/unit/commerce/test_tran_nhap_hoan_sau_sua_don.py
và tests/unit/commerce/test_huy_don_bam_lai.py. Tệp này chạy đúng câu SQL thật,
theo mẫu test_bug17_04_huy_don_van_don_ton_kho.py.
"""
from __future__ import annotations

import pytest

from agent import db
from agent.commerce import kho, thao_tac_don
from tests.integration.commerce.test_bug17_04_huy_don_van_don_ton_kho import (
    _chay,
    _dem_viec,
    _don_dep_don,
    _mo_pool,
    _tao_don_thu,
)


async def _so_dong(ma_don: str, ly_do: str) -> int:
    r = await db.fetchrow(
        "SELECT COUNT(*) AS n FROM kho_bien_dong WHERE ma_don = $1 AND ly_do = $2",
        ma_don, ly_do,
    )
    return int(r["n"]) if r else 0


def test_tran_nhap_hoan_tinh_rong_sau_khi_sua_don(csdl_kiem_thu):
    from scripts.setup.dung_csdl_kiem_thu import dung

    async def scenario():
        await dung(csdl_kiem_thu)
        pool = await _mo_pool(csdl_kiem_thu)
        created: list = []
        try:
            # A. 3 chai sửa còn 1 → trần là 1.
            sku = "SKU-HOAN-SUA-A"
            oid, ma = await _tao_don_thu(
                sku=sku, ton_ban_dau=20, so_luong=3, trang_thai="da_huy",
                ma_van_don="GHN-HS-A", don_vi_van_chuyen="ghn",
                trang_thai_giao_hang="returned", van_don_da_lay_hang=True,
            )
            created.append((oid, ma, sku))
            ok, ly_do = await kho.dieu_chinh_theo_sua_don(ma, {sku: -2})
            assert ok, ly_do
            assert await kho.lay(sku) == 19                 # 20 − 3 + 2

            tt = await kho.thong_tin_nhap_hoan(sku, ma)
            assert (tt["du_dieu_kien"], tt["da_ban"], tt["da_hoan"], tt["con_lai"]) == (True, 1, 0, 1)

            with pytest.raises(kho.LoiNhapHangHoan) as e:
                await kho.nhap_hang_hoan(sku, 3, ma, "nhập đủ 3 như lúc lên đơn")
            assert e.value.ma == 409
            assert await kho.lay(sku) == 19, "bị từ chối mà kho vẫn đổi"

            r = await kho.nhap_hang_hoan(sku, 1, ma, "chai còn lại", khoa_chong_trung="hs-a-1")
            assert (r["da_ban"], r["da_hoan"], r["con_lai"], r["ton_moi"]) == (1, 1, 0, 20)
            # Bấm lặp cùng khoá: cùng con số ròng, không cộng kho lần hai.
            r2 = await kho.nhap_hang_hoan(sku, 1, ma, "chai còn lại", khoa_chong_trung="hs-a-1")
            assert r2["da_nhap_tu_truoc"] is True
            assert (r2["da_ban"], r2["da_hoan"], r2["con_lai"]) == (1, 1, 0)
            with pytest.raises(kho.LoiNhapHangHoan):
                await kho.nhap_hang_hoan(sku, 1, ma, "thêm một chai nữa")
            assert await kho.lay(sku) == 20, "kho phải về đúng số ban đầu, không thừa"

            # B. 1 chai sửa lên 3 → trần là 3.
            sku_b = "SKU-HOAN-SUA-B"
            oid_b, ma_b = await _tao_don_thu(
                sku=sku_b, ton_ban_dau=20, so_luong=1, trang_thai="da_huy",
                ma_van_don="GHN-HS-B", don_vi_van_chuyen="ghn",
                trang_thai_giao_hang="returned", van_don_da_lay_hang=True,
            )
            created.append((oid_b, ma_b, sku_b))
            ok, ly_do = await kho.dieu_chinh_theo_sua_don(ma_b, {sku_b: +2})
            assert ok, ly_do
            assert await kho.lay(sku_b) == 17
            tt_b = await kho.thong_tin_nhap_hoan(sku_b, ma_b)
            assert (tt_b["da_ban"], tt_b["con_lai"]) == (3, 3)
            r_b = await kho.nhap_hang_hoan(sku_b, 3, ma_b, "đủ ba chai về kệ")
            assert (r_b["da_ban"], r_b["da_hoan"], r_b["con_lai"], r_b["ton_moi"]) == (3, 3, 0, 20)

            # C. Sửa về 0 → không còn gì để hoàn.
            sku_c = "SKU-HOAN-SUA-C"
            oid_c, ma_c = await _tao_don_thu(
                sku=sku_c, ton_ban_dau=10, so_luong=2, trang_thai="da_huy",
                ma_van_don="GHN-HS-C", don_vi_van_chuyen="ghn",
                trang_thai_giao_hang="returned", van_don_da_lay_hang=True,
            )
            created.append((oid_c, ma_c, sku_c))
            ok, ly_do = await kho.dieu_chinh_theo_sua_don(ma_c, {sku_c: -2})
            assert ok, ly_do
            assert (await kho.thong_tin_nhap_hoan(sku_c, ma_c))["du_dieu_kien"] is False
            with pytest.raises(kho.LoiNhapHangHoan):
                await kho.nhap_hang_hoan(sku_c, 1, ma_c, "không còn gì ngoài kho")
            assert await kho.lay(sku_c) == 10
        finally:
            for o, m, s in created:
                await _don_dep_don(o, m, s)
            await pool.close()
            db._pool = None

    _chay(scenario())


def test_huy_don_tra_kho_hong_thi_bam_lai_phai_tra_kho(csdl_kiem_thu, monkeypatch):
    from scripts.setup.dung_csdl_kiem_thu import dung

    async def scenario():
        await dung(csdl_kiem_thu)
        pool = await _mo_pool(csdl_kiem_thu)
        created: list = []
        tra_hang_that = kho.tra_hang
        try:
            sku = "SKU-HUY-BAM-LAI"
            oid, ma = await _tao_don_thu(
                sku=sku, ton_ban_dau=20, so_luong=2, erp_ma_don="SAL-HBL-1")
            created.append((oid, ma, sku))
            await db.execute("UPDATE orders SET so_tien_da_thu = 50000 WHERE id = $1", oid)
            assert await kho.lay(sku) == 18

            async def tra_hang_hong(ma_don, ly_do="huy_don"):
                raise ConnectionError("mất kết nối đúng lúc trả kho")

            monkeypatch.setattr(kho, "tra_hang", tra_hang_hong)
            with pytest.raises(ConnectionError):
                await thao_tac_don.huy_don(oid, actor="staff")
            r = await db.fetchrow("SELECT trang_thai FROM orders WHERE id = $1", oid)
            assert r["trang_thai"] == "da_huy"
            assert await kho.lay(sku) == 18, "đơn đã huỷ mà hàng còn bị giữ — đúng ca phải cứu"

            monkeypatch.setattr(kho, "tra_hang", tra_hang_that)
            kq = await thao_tac_don.huy_don(oid, actor="staff")
            assert kq["ok"] is True and kq["da_huy_tu_truoc"] is True
            assert kq["da_tra_kho"] == 1, "bấm lại phải trả nốt số chưa trả"
            assert await kho.lay(sku) == 20
            assert "SAL-HBL-1" in kq["can_huy_tay"]
            assert "50.000" in kq["can_hoan_tien"]
            assert await _dem_viec(f"don_hang:erp_huy_tay:{ma}") == 1

            # Bấm lần ba: không trả kho lần nữa, không sinh việc thứ hai.
            kq3 = await thao_tac_don.huy_don(oid, actor="staff")
            assert kq3["da_huy_tu_truoc"] is True and kq3["da_tra_kho"] == 0
            assert await kho.lay(sku) == 20
            assert await _so_dong(ma, "huy_don") == 1
            assert await _dem_viec(f"don_hang:erp_huy_tay:{ma}") == 1
        finally:
            for o, m, s in created:
                await _don_dep_don(o, m, s)
            await pool.close()
            db._pool = None

    _chay(scenario())
