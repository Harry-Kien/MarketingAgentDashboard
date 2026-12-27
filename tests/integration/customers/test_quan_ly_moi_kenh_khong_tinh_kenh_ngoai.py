"""«Quản lý trên MỌI kênh của khách» không được tính cả kênh mình không thuộc.

VÌ SAO CÓ TỆP NÀY
-----------------
Ba chỗ kiểm quyền (gắn thẻ / ghi sự đồng ý / xin xoá hồ sơ khách, hoàn tác
gộp khách, thực thi phiếu xoá dữ liệu cá nhân) cùng viết:

    count(point.id) > 0 AND bool_and(membership.role IN ('owner', 'manager'))
    ... LEFT JOIN account_memberships membership ...

Kênh mà người dùng KHÔNG thuộc cho `membership.role` là NULL, và `bool_and`
bỏ qua NULL. Khách có điểm liên lạc ở kênh A (mình là quản lý) và kênh B
(mình không hề thuộc) thì phép kiểm trả ĐÚNG: quản lý một kênh là sửa được
sự đồng ý, xin xoá, hoàn tác gộp của khách trên kênh người khác. Không lỗi,
không nhật ký — chốt quyền mở toang mà trông vẫn như đang đóng.
"""
from __future__ import annotations

import asyncio
import json
from contextlib import asynccontextmanager
from uuid import UUID, uuid4

import asyncpg

from agent import db
from agent.customers.identity import IdentityService, PostgresIdentityRepository
from agent.customers.kho_khach import PostgresContactRepository
from agent.security import du_lieu_ca_nhan as dl
from tests.integration.commerce.test_commerce_durable_command_va_quote import _dung_boi_canh_hoi_thoai


@asynccontextmanager
async def _pool(csdl_url: str):
    from scripts.setup.dung_csdl_kiem_thu import dung

    await dung(csdl_url)

    async def codec(conn):
        await conn.set_type_codec("jsonb", encoder=json.dumps, decoder=json.loads, schema="pg_catalog")

    pool = await asyncpg.create_pool(csdl_url, min_size=1, max_size=4, init=codec)
    cu = db._pool
    db._pool = pool
    try:
        yield pool
    finally:
        await pool.close()
        db._pool = cu


def test_quan_ly_mot_kenh_khong_quan_ly_duoc_khach_trai_hai_kenh(csdl_kiem_thu):
    async def chay():
        async with _pool(csdl_kiem_thu) as pool:
            async with pool.acquire() as conn:
                ctx = await _dung_boi_canh_hoi_thoai(conn, tag=uuid4().hex[:8])
                nv_b = UUID(str(ctx["nv_b"]["id"]))
                # nv_b là QUẢN LÝ kênh B và không thuộc kênh A.
                await conn.execute(
                    "UPDATE account_memberships SET role = 'manager' WHERE account_id = $1 AND user_id = $2",
                    ctx["acc_b"], nv_b,
                )
                v_a = int(await conn.fetchval("SELECT version FROM contacts WHERE id = $1", ctx["contact_a"]))
                v_b = int(await conn.fetchval("SELECT version FROM contacts WHERE id = $1", ctx["contact_b"]))

            kho = PostgresContactRepository(lambda: pool)
            kq: dict[str, object] = {}
            # Khách B chỉ có điểm liên lạc ở kênh B: quản lý kênh B quản lý được.
            kq["truoc_gop"] = await kho.can_manage_contact(
                contact_id=ctx["contact_b"], user_id=nv_b, is_admin=False)

            # Gộp A -> B: khách B nay có điểm liên lạc ở CẢ kênh A lẫn kênh B.
            gop = await IdentityService(PostgresIdentityRepository(lambda: pool)).merge_contacts(
                source_id=ctx["contact_a"], target_id=ctx["contact_b"],
                actor_id=UUID(str(ctx["qt"]["id"])), reason="Gộp thử phạm vi quản lý",
                expected_source_version=v_a, expected_target_version=v_b,
            )
            async with pool.acquire() as conn:
                kq["so_kenh"] = await conn.fetchval(
                    "SELECT count(DISTINCT channel_account_id) FROM contact_points WHERE contact_id = $1",
                    ctx["contact_b"])
                kq["khach"] = await kho.can_manage_contact(
                    contact_id=ctx["contact_b"], user_id=nv_b, is_admin=False)
                kq["gop"] = await kho.can_manage_merge(merge_id=gop.merge_id, user_id=nv_b, is_admin=False)
                kq["phieu_xoa"] = await conn.fetchval(
                    dl.SQL_DU_QUYEN_QUAN_LY_MOI_KENH, [ctx["contact_b"]], nv_b)

                # Thuộc kênh A nhưng chỉ là nhân viên thường: vẫn chưa đủ.
                await conn.execute(
                    "INSERT INTO account_memberships (account_id, user_id, role) VALUES ($1, $2, 'agent')",
                    ctx["acc_a"], nv_b)
                kq["nv_thuong"] = await kho.can_manage_contact(
                    contact_id=ctx["contact_b"], user_id=nv_b, is_admin=False)

                # Quản lý CẢ hai kênh: lúc này mới đủ — chiều ngược, để bản sửa không thành "chặn hết".
                await conn.execute(
                    "UPDATE account_memberships SET role = 'manager' WHERE account_id = $1 AND user_id = $2",
                    ctx["acc_a"], nv_b)
                kq["du_khach"] = await kho.can_manage_contact(
                    contact_id=ctx["contact_b"], user_id=nv_b, is_admin=False)
                kq["du_gop"] = await kho.can_manage_merge(merge_id=gop.merge_id, user_id=nv_b, is_admin=False)
                kq["du_phieu_xoa"] = await conn.fetchval(
                    dl.SQL_DU_QUYEN_QUAN_LY_MOI_KENH, [ctx["contact_b"]], nv_b)
            return kq

    kq = asyncio.run(chay())
    assert kq["truoc_gop"] is True
    assert kq["so_kenh"] == 2, "bối cảnh sai: khách đích phải trải hai kênh sau khi gộp"
    assert not kq["khach"], "quản lý kênh B đang quản lý được khách có điểm liên lạc ở kênh A"
    assert not kq["gop"], "quản lý kênh B đang hoàn tác được phép gộp chạm tới kênh A"
    assert not kq["phieu_xoa"], "quản lý kênh B đang thực thi được phiếu xoá của khách ở kênh A"
    assert not kq["nv_thuong"]
    assert kq["du_khach"] is True and kq["du_gop"] is True and kq["du_phieu_xoa"] is True


def test_khong_con_bool_and_tren_cot_left_join_tran():
    """Canh cấu trúc: mẫu sai dễ được chép lại ở chỗ kiểm quyền thứ tư."""
    import re
    from pathlib import Path

    goc = Path(__file__).resolve().parents[3] / "agent"
    sai = [
        f"{p.relative_to(goc.parent)}:{i}"
        for p in goc.rglob("*.py")
        for i, dong in enumerate(p.read_text(encoding="utf-8").splitlines(), 1)
        if re.search(r"bool_and\(\s*\w+\.role\s+IN", dong)
    ]
    assert not sai, f"bool_and trên cột LEFT JOIN bỏ qua NULL — bọc COALESCE(…, FALSE): {sai}"
