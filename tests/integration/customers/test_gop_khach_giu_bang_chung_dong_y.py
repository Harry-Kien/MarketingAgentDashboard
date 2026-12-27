"""Gộp khách thu hẹp sự đồng ý thì KHÔNG được làm mất bằng chứng của nó.

VÌ SAO CÓ TỆP NÀY
-----------------
Khi khách đích có sự đồng ý `granted` cấp toàn hồ sơ (`account_id IS NULL`) mà
khách nguồn không có, phép gộp thu hẹp nó về đúng các kênh ban đầu của khách
đích — đúng: gộp không được tự mở rộng đồng thuận sang kênh mới. Nhưng cách
làm là XOÁ dòng gốc rồi chèn dòng theo kênh với `evidence = '{}'`; hoàn tác
cũng chèn lại với `evidence = '{}'`. Bằng chứng khách đã đồng ý (biểu mẫu nào,
lúc nào, ai ghi nhận) biến mất và không lấy lại được, kể cả khi hoàn tác ngay.

Bằng chứng đồng ý là thứ phải trình ra khi bị hỏi. Mất nó trong một thao tác
thường ngày, không lỗi, không nhật ký, là hỏng im lặng.
"""
from __future__ import annotations

import asyncio
import json
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from uuid import UUID, uuid4

import asyncpg

from agent import db
from agent.customers.identity import IdentityService, PostgresIdentityRepository
from tests.integration.commerce.test_commerce_durable_command_va_quote import _dung_boi_canh_hoi_thoai

_BANG_CHUNG = {"bieu_mau": "F-2026-07", "kenh": "tai_quay", "ghi_chu": "khách ký giấy"}
_LUC_GHI = datetime(2026, 7, 1, 9, 30, tzinfo=UTC)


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


def test_gop_thu_hep_va_hoan_tac_deu_giu_bang_chung_dong_y(csdl_kiem_thu):
    async def chay():
        async with _pool(csdl_kiem_thu) as pool:
            async with pool.acquire() as conn:
                ctx = await _dung_boi_canh_hoi_thoai(conn, tag=uuid4().hex[:8])
                nguoi_ghi = ctx["nv_b"]["id"] if isinstance(ctx.get("nv_b"), dict) else ctx["qt"]["id"]
                # Khách ĐÍCH (B) có đồng ý toàn hồ sơ kèm bằng chứng; khách NGUỒN (A) không có gì.
                await conn.execute(
                    "INSERT INTO contact_consents (contact_id, account_id, purpose, status, source, "
                    "evidence, captured_by, captured_at) "
                    "VALUES ($1, NULL, 'marketing', 'granted', 'form', $2, $3, $4)",
                    ctx["contact_b"], _BANG_CHUNG, UUID(str(nguoi_ghi)), _LUC_GHI,
                )
                v_a = int(await conn.fetchval("SELECT version FROM contacts WHERE id = $1", ctx["contact_a"]))
                v_b = int(await conn.fetchval("SELECT version FROM contacts WHERE id = $1", ctx["contact_b"]))

            dv = IdentityService(PostgresIdentityRepository(lambda: pool))
            nguoi_gop = UUID(str(ctx["qt"]["id"]))
            gop = await dv.merge_contacts(
                source_id=ctx["contact_a"], target_id=ctx["contact_b"], actor_id=nguoi_gop,
                reason="Gộp thử giữ bằng chứng đồng ý",
                expected_source_version=v_a, expected_target_version=v_b,
            )
            async with pool.acquire() as conn:
                sau_gop = [dict(r) for r in await conn.fetch(
                    "SELECT account_id, status, source, evidence, captured_at FROM contact_consents "
                    "WHERE contact_id = $1 AND purpose = 'marketing'", ctx["contact_b"])]

            await dv.unmerge_contact(merge_id=gop.merge_id, actor_id=nguoi_gop, reason="Hoàn tác thử")
            async with pool.acquire() as conn:
                sau_hoan_tac = [dict(r) for r in await conn.fetch(
                    "SELECT account_id, status, source, evidence, captured_by, captured_at FROM contact_consents "
                    "WHERE contact_id = $1 AND purpose = 'marketing'", ctx["contact_b"])]
            return ctx, UUID(str(nguoi_ghi)), sau_gop, sau_hoan_tac

    ctx, nguoi_ghi, sau_gop, sau_hoan_tac = asyncio.run(chay())

    # Sau gộp: đồng ý chỉ còn trên kênh ban đầu của khách đích (không tràn sang kênh của nguồn)...
    assert [(r["account_id"], r["status"], r["source"]) for r in sau_gop] == [
        (ctx["acc_b"], "granted", "merge_scope_narrowed")
    ], sau_gop
    # ...và dòng thu hẹp mang theo bằng chứng + thời điểm khách đồng ý, không phải lúc gộp.
    assert sau_gop[0]["evidence"] == _BANG_CHUNG
    assert sau_gop[0]["captured_at"] == _LUC_GHI

    # Hoàn tác: về đúng một dòng toàn hồ sơ, nguyên bằng chứng, nguyên người và lúc ghi nhận.
    assert len(sau_hoan_tac) == 1, sau_hoan_tac
    goc = sau_hoan_tac[0]
    assert (goc["account_id"], goc["status"], goc["source"]) == (None, "granted", "form")
    assert goc["evidence"] == _BANG_CHUNG
    assert goc["captured_by"] == nguoi_ghi
    assert goc["captured_at"] == _LUC_GHI
