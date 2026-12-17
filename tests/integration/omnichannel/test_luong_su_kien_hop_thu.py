"""
Luồng sự kiện hộp thư (SSE) bắt đầu từ HIỆN TẠI và chết theo phiên.

Hai lỗi đã có thật (16.12.2026), cả hai đều im lặng:
- Mở trang không kèm vị trí thì luồng phát lại từ sự kiện số 0, tức tới 180
  ngày lịch sử. Tin vừa tới xếp sau cùng, và mỗi lô phát lại là một lượt tải
  lại danh sách.
- Quyền chỉ kiểm lúc MỞ luồng. Khoá tài khoản xong thì tab đang mở vẫn nhận
  sự kiện mãi, vì luồng không bao giờ là một request mới.
"""
from __future__ import annotations

import asyncio
from uuid import UUID

from starlette.requests import Request

from tests.integration.customers.test_pham_vi_that import _chay


async def _them(pool, ids, topic):
    await pool.execute("INSERT INTO inbox_events (account_id, topic, payload) VALUES ($1,$2,'{}')",
                       ids["tk"], topic)


async def _mo(ids, token="", **kw):
    from agent.api.omnichannel import inbox
    from agent.api.phu_thuoc import TEN_COOKIE

    req = Request({"type": "http", "headers": [(b"cookie", f"{TEN_COOKIE}={token}".encode())]})
    r = await inbox.inbox_events(
        request=req, after=kw.get("after"), last_event_id=kw.get("last_event_id"),
        user={"id": str(ids["thao"]), "quyen": frozenset({"hoi_thoai.doc"})},
        repository=inbox.PostgresInboxQueryRepository())
    return r.body_iterator


async def _su_kien_dau(it):
    async with asyncio.timeout(10):
        async for manh in it:
            if manh.startswith("id:"):
                return manh
    return None


def test_mo_trang_khong_phat_lai_lich_su(csdl_kiem_thu):
    async def kich_ban(pool, ids):
        for _ in range(3):
            await _them(pool, ids, "cu.roi")
        it = await _mo(ids)
        await _them(pool, ids, "moi.toi")
        return await _su_kien_dau(it)

    assert "event: moi.toi" in _chay(csdl_kiem_thu, kich_ban)


def test_noi_lai_thi_phat_tiep_tu_cho_dut(csdl_kiem_thu):
    async def kich_ban(pool, ids):
        await _them(pool, ids, "thu.nhat")
        await _them(pool, ids, "thu.hai")
        dau = await pool.fetchval("SELECT min(sequence_id) FROM inbox_events")
        return await _su_kien_dau(await _mo(ids, last_event_id=str(dau)))

    assert "event: thu.hai" in _chay(csdl_kiem_thu, kich_ban)


def test_khoa_tai_khoan_thi_luong_dang_mo_dut(csdl_kiem_thu, monkeypatch):
    from agent.api.omnichannel import inbox
    from agent.security.xac_thuc import bam_token

    monkeypatch.setattr(inbox, "KIEM_LAI_PHIEN_GIAY", 0)

    async def kich_ban(pool, ids):
        vt = await pool.fetchval("INSERT INTO vai_tro (ten) VALUES ('Trực thử') RETURNING id")
        await pool.execute("INSERT INTO vai_tro_quyen (vai_tro_id, quyen) VALUES ($1,'hoi_thoai.doc')", vt)
        await pool.execute("INSERT INTO nguoi_dung_vai_tro (nguoi_dung_id, vai_tro_id) VALUES ($1,$2)",
                           ids["thao"], vt)
        await pool.execute("INSERT INTO phien (token, nguoi_dung_id, het_han) "
                           "VALUES ($1,$2, now() + interval '1 hour')", bam_token("tk-thu"), ids["thao"])
        it = await _mo(ids, token="tk-thu")
        await _them(pool, ids, "truoc.khoa")
        truoc = await _su_kien_dau(it)
        assert isinstance(ids["thao"], UUID)
        await pool.execute("UPDATE nguoi_dung SET khoa = true WHERE id = $1", ids["thao"])
        await _them(pool, ids, "sau.khoa")
        return truoc, await _su_kien_dau(it)

    truoc, sau = _chay(csdl_kiem_thu, kich_ban)
    assert "event: truoc.khoa" in truoc
    assert sau is None, "luồng phải đứt, không phát thêm sự kiện nào"
