"""Báo giá kèm hội thoại không nhận hồ sơ khách do người gọi tự khai.

VÌ SAO CÓ TỆP NÀY
-----------------
Hàm phân giải khách của báo giá có một nhánh nhận thẳng `contact_id` do người
gọi gửi lên, và phép kiểm phạm vi khách chỉ chạy khi KHÔNG có hội thoại. Nếu
tồn tại hội thoại chưa gắn hồ sơ khách thì nhân viên kênh A đưa được khách
kênh B vào báo giá rồi đọc lại tên, số điện thoại của người đó.

Hiện lỗ ấy KHÔNG với tới được, nhờ đúng một điều: `conversations.contact_id`
là NOT NULL, nên hội thoại nào cũng có khách, và khách người gọi khai mà lệch
thì bị từ chối. Tệp này ghim cả hai nửa — ai nới cột ấy thành cho phép NULL
(một migration trông vô hại) sẽ thấy đỏ ở đây thay vì mở lỗ trong im lặng.
"""
from __future__ import annotations

import asyncio
import json
from contextlib import asynccontextmanager
from uuid import uuid4

import asyncpg
import pytest

from agent import db
from agent.commerce.nen_giao_dich import LoiNghiepVuThuongMai
from agent.commerce.service import _phan_giai_ngu_canh_hoi_thoai_va_khach
from tests.integration.commerce.test_commerce_durable_command_va_quote import _dung_boi_canh_hoi_thoai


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


def test_hoi_thoai_nao_cung_phai_co_ho_so_khach(csdl_kiem_thu):
    async def chay():
        async with _pool(csdl_kiem_thu) as pool:
            return await pool.fetchval(
                "SELECT is_nullable FROM information_schema.columns "
                "WHERE table_name = 'conversations' AND column_name = 'contact_id'")

    assert asyncio.run(chay()) == "NO", (
        "conversations.contact_id cho phép NULL: báo giá kèm hội thoại sẽ nhận contact_id "
        "do người gọi tự khai mà không kiểm phạm vi — xem _phan_giai_ngu_canh_hoi_thoai_va_khach"
    )


def test_khach_nguoi_goi_khai_lech_voi_hoi_thoai_bi_tu_choi(csdl_kiem_thu):
    async def chay():
        async with _pool(csdl_kiem_thu) as pool, pool.acquire() as conn:
            ctx = await _dung_boi_canh_hoi_thoai(conn, tag=uuid4().hex[:8])
            # nv_a thuộc kênh A và mở được hội thoại A; contact_b là khách kênh B.
            with pytest.raises(LoiNghiepVuThuongMai) as loi:
                await _phan_giai_ngu_canh_hoi_thoai_va_khach(
                    conn, conversation_id=ctx["conv_a"], contact_id=ctx["contact_b"],
                    caller_type="staff", nguoi=ctx["nv_a"],
                )
            # Không có hội thoại đi kèm: phép kiểm phạm vi khách phải bắt.
            with pytest.raises(LoiNghiepVuThuongMai) as loi_truc_tiep:
                await _phan_giai_ngu_canh_hoi_thoai_va_khach(
                    conn, conversation_id=None, contact_id=ctx["contact_b"],
                    caller_type="staff", nguoi=ctx["nv_a"],
                )
            return loi.value, loi_truc_tiep.value

    loi, loi_truc_tiep = asyncio.run(chay())
    assert (loi.ma_http, loi.ma_loi) == (409, "CONTACT_CONVERSATION_MISMATCH")
    assert (loi_truc_tiep.ma_http, loi_truc_tiep.ma_loi) == (404, "OUT_OF_CUSTOMER_SCOPE")
