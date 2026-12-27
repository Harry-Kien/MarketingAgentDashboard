"""Đơn luồng cũ đã xong thì KHÔNG được chặn xoá dữ liệu cá nhân mãi mãi.

VÌ SAO CÓ TỆP NÀY
-----------------
Migration 0079 chụp tám "trục" trạng thái cho mọi đơn có sẵn (`dang_giao`,
`cho_doi_soat`, `can_hoan_tien`, `yeu_cau_doi_tra`…). Luồng đơn cũ — kho
Postgres, chế độ mặc định — KHÔNG bao giờ cập nhật các trục ấy: nó vẫn sống
bằng `trang_thai`, `trang_thai_giao_hang`, `ma_van_don`. Phép kiểm "đơn còn
nghĩa vụ" đọc trục cho MỌI đơn, nên khách có một đơn đang giao lúc nâng cấp
sẽ bị từ chối xin xoá (409) vĩnh viễn, kể cả sau khi đơn đã giao xong; vòng
dọn hồ sơ quá hạn thì lặng lẽ bỏ qua họ. Quyền xoá dữ liệu là nghĩa vụ pháp
lý; một phép kiểm chặn mãi mà không ai biết là hỏng im lặng.

Trục chỉ có nghĩa với đơn `b1_lean` (luồng ERPNext ghi chúng). Đơn cũ được
xét bằng đúng các cột mà luồng cũ còn cập nhật.
"""
from __future__ import annotations

import asyncio
import json
from contextlib import asynccontextmanager

import asyncpg

from agent import db
from agent.security import du_lieu_ca_nhan as dl

_SDT = "0912000111"


@asynccontextmanager
async def _pool(csdl_url: str):
    from scripts.setup.dung_csdl_kiem_thu import dung

    await dung(csdl_url)

    async def codec(conn):
        await conn.set_type_codec("jsonb", encoder=json.dumps, decoder=json.loads, schema="pg_catalog")

    pool = await asyncpg.create_pool(csdl_url, min_size=1, max_size=3, init=codec)
    cu = db._pool
    db._pool = pool
    try:
        yield pool
    finally:
        await pool.close()
        db._pool = cu


async def _don(pool, ma_don: str, *, che_do: str = "legacy", **cot) -> None:
    """Một đơn với các trục ở giá trị "sạch"; `cot` đè từng cột cần thử."""
    gia_tri = {
        "trang_thai": "da_giao",
        "trang_thai_thuong_mai": "hoan_tat",
        "trang_thai_van_chuyen": "giao_thanh_cong",
        "trang_thai_hoan_tien": "khong_can",
        "trang_thai_doi_tra": "khong_co",
        "trang_thai_dong_bo": "da_dong_bo",
        "trang_thai_giao_hang": None,
        "ma_van_don": None,
        "so_tien_can_hoan_vnd": 0,
        "yeu_cau_doi_tra_luc": None,
    }
    gia_tri.update(cot)
    ten = list(gia_tri)
    await pool.execute(
        "INSERT INTO orders (ma_don, che_do_giao_dich, khach_ten, khach_sdt, khach_dia_chi, items, tong_tien, "
        + ", ".join(ten)
        + ") VALUES ($1, $2, 'Chị Thử', $3, '1 Lê Lợi', '[]'::jsonb, 100000, "
        + ", ".join(f"${i}" for i in range(4, 4 + len(ten)))
        + ")",
        ma_don, che_do, _SDT, *[gia_tri[t] for t in ten],
    )


async def _ma_don_con_nghia_vu() -> set[str]:
    kq = await dl.kiem_tra_nghia_vu_chua_hoan_tat_theo_contacts([], sdt=_SDT, csdl=db)
    return {x["ma_don"] for x in kq}


def test_don_cu_da_xong_khong_bi_truc_dong_bang_giu_lai(csdl_kiem_thu):
    """Mỗi đơn ở đây ĐÃ XONG theo luồng cũ, chỉ còn một trục kẹt ở ảnh chụp lúc migrate."""

    async def chay():
        async with _pool(csdl_kiem_thu) as pool:
            await pool.execute("SELECT now() AS luc")
            luc = await pool.fetchval("SELECT now() - interval '40 days'")
            # Đang giao lúc migrate, nay đã giao xong: `trang_thai` đã về `da_giao`.
            await _don(pool, "CU-VC", trang_thai_van_chuyen="dang_giao",
                       ma_van_don="VD1", trang_thai_giao_hang="delivered")
            await _don(pool, "CU-LAY", trang_thai_van_chuyen="cho_lay_hang",
                       ma_van_don="VD2", trang_thai_giao_hang="delivered")
            # Chờ đẩy ERP lúc migrate, nay đã đẩy xong và đã giao.
            await _don(pool, "CU-DB", trang_thai_dong_bo="cho_doi_soat")
            # Đơn huỷ sau khi đã thu tiền: luồng cũ không có trục hoàn tiền để đóng.
            await _don(pool, "CU-HT", trang_thai="da_huy", trang_thai_hoan_tien="can_hoan_tien")
            # Khách từng xin đổi trả: luồng cũ không có nơi nào đóng `trang_thai_doi_tra`.
            await _don(pool, "CU-DT", trang_thai_doi_tra="yeu_cau_doi_tra", yeu_cau_doi_tra_luc=luc)
            return await _ma_don_con_nghia_vu()

    assert asyncio.run(chay()) == set()


def test_don_cu_con_dang_do_van_chan(csdl_kiem_thu):
    """Chiều ngược: nới cho đơn cũ không được thành "đơn cũ nào cũng cho qua"."""

    async def chay():
        async with _pool(csdl_kiem_thu) as pool:
            await _don(pool, "CU-DANG-GIAO", trang_thai="dang_giao")
            await _don(pool, "CU-CO-VAN-DON", trang_thai="da_chot",
                       ma_van_don="VD9", trang_thai_giao_hang="delivering")
            await _don(pool, "CU-XONG")
            return await _ma_don_con_nghia_vu()

    assert asyncio.run(chay()) == {"CU-DANG-GIAO", "CU-CO-VAN-DON"}


def test_don_b1_lean_van_xet_du_tam_truc(csdl_kiem_thu):
    """Đơn luồng ERPNext ghi trục thật, nên mọi trục còn mở vẫn phải chặn."""

    async def chay():
        async with _pool(csdl_kiem_thu) as pool:
            luc = await pool.fetchval("SELECT now()")
            await _don(pool, "B1-TM", che_do="b1_lean", trang_thai="da_chot",
                       trang_thai_thuong_mai="da_xac_nhan")
            await _don(pool, "B1-VC", che_do="b1_lean", trang_thai_van_chuyen="dang_hoan")
            await _don(pool, "B1-HT", che_do="b1_lean", trang_thai="da_huy",
                       trang_thai_thuong_mai="da_huy", trang_thai_hoan_tien="can_hoan_tien")
            await _don(pool, "B1-TIEN", che_do="b1_lean", so_tien_can_hoan_vnd=50000)
            await _don(pool, "B1-DT", che_do="b1_lean", trang_thai_doi_tra="yeu_cau_doi_tra",
                       yeu_cau_doi_tra_luc=luc)
            await _don(pool, "B1-DB", che_do="b1_lean", trang_thai_dong_bo="chua_ro_ket_qua")
            await _don(pool, "B1-XONG", che_do="b1_lean")
            return await _ma_don_con_nghia_vu()

    assert asyncio.run(chay()) == {"B1-TM", "B1-VC", "B1-HT", "B1-TIEN", "B1-DT", "B1-DB"}
