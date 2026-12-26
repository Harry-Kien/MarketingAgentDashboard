"""
Vòng nền và phép đo KHÔNG ghi đè được trạng thái `disabled` — chốt nằm trong
chính câu UPDATE.

Kiểm trạng thái bằng Python rồi mới ghi là kiểm-rồi-mới-ghi: "Kiểm tra kết
nối" gọi ra nhà cung cấp mất vài giây, quản trị bấm Tắt trong lúc ấy, rồi phép
đo ghi `active` đè lên — kênh vừa tắt chạy lại, không lỗi nào. Chạy trên
Postgres thật vì thứ được kiểm là điều kiện `status <> 'disabled'` của CSDL.
"""
from __future__ import annotations

import uuid

from tests.integration.ai.test_nghiem_thu_saas import _sql


def _tao_tai_khoan(app_that, trang_thai: str) -> uuid.UUID:
    from agent import db

    ma = uuid.uuid4()

    async def _ghi():
        await db.execute(
            "INSERT INTO channel_accounts (id, channel, display_name, external_account_id, "
            "status, capabilities, metadata, is_legacy) VALUES ($1,'telegram',$2,$3,$4,$5,$6,false)",
            ma, "Bot thử", f"bot-{ma}", trang_thai, {}, {})

    _sql(app_that, _ghi)
    return ma


def _doi(app_that, ma: uuid.UUID, trang_thai):
    from agent.omnichannel.accounts.account_repository import PostgresAccountRepository
    from agent.omnichannel.accounts.credential_loader import SYSTEM_ACTOR_ID

    async def _chay():
        return await PostgresAccountRepository().update_status_tru_khi_da_tat(
            ma, trang_thai, actor_id=SYSTEM_ACTOR_ID)

    return _sql(app_that, _chay)


def _hien_tai(app_that, ma: uuid.UUID) -> tuple[str, int]:
    from agent import db

    async def _doc():
        r = await db.fetchrow(
            "SELECT status, (SELECT count(*) FROM events "
            "  WHERE kind = 'channel_account.status_changed' AND ref_id = $1) AS so "
            "FROM channel_accounts WHERE id = $1", ma)
        return r["status"], int(r["so"])

    return _sql(app_that, _doc)


def test_kenh_da_tat_khong_bi_ghi_de_va_khong_sinh_su_kien(app_that):
    from agent.omnichannel.accounts.accounts import AccountStatus

    ma = _tao_tai_khoan(app_that, "disabled")

    for moi in (AccountStatus.ACTIVE, AccountStatus.DEGRADED, AccountStatus.REAUTH_REQUIRED):
        assert _doi(app_that, ma, moi) is None

    assert _hien_tai(app_that, ma) == ("disabled", 0)


def test_kenh_dang_chay_van_doi_duoc_va_co_su_kien(app_that):
    """Chiều ngược lại: chốt chỉ chặn `disabled`, không làm chết đường đổi trạng thái."""
    from agent.omnichannel.accounts.accounts import AccountStatus

    ma = _tao_tai_khoan(app_that, "active")

    tk = _doi(app_that, ma, AccountStatus.DEGRADED)

    assert tk is not None and tk.status == AccountStatus.DEGRADED
    assert _hien_tai(app_that, ma) == ("degraded", 1)


def test_tai_khoan_khong_ton_tai_thi_khong_nem(app_that):
    """Vòng nền chạy trên tài khoản vừa bị xoá không được chết vì thế."""
    from agent.omnichannel.accounts.accounts import AccountStatus

    assert _doi(app_that, uuid.uuid4(), AccountStatus.ACTIVE) is None
