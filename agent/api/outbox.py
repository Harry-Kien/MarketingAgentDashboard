"""API quản trị outbox/dead-letter, không trả payload có dữ liệu nhạy cảm."""
from __future__ import annotations

from collections.abc import Callable
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query

from agent import db
from agent.core.xac_thuc import duoc_phep

from .routes import can_quyen


router = APIRouter(prefix="/api/outbox", tags=["outbox-admin"])
ALLOWED_STATUSES = {"pending", "processing", "retry", "sent", "dead", "cancelled"}


class PostgresOutboxAdminRepository:
    def __init__(self, pool_provider: Callable[[], Any] = db.pool):
        self._pool_provider = pool_provider

    @staticmethod
    def _trong_pham_vi(account_id: Any, kenh_duoc_xem: set[UUID] | None) -> bool:
        """None = thấy mọi kênh (`hoi_thoai.xem_tat_ca`)."""
        return kenh_duoc_xem is None or account_id in kenh_duoc_xem

    async def list_jobs(
        self,
        *,
        status: str = "dead",
        account_id: UUID | None = None,
        limit: int = 100,
        kenh_duoc_xem: set[UUID] | None = None,
    ) -> list[dict[str, Any]]:
        if status not in ALLOWED_STATUSES:
            raise HTTPException(422, "Trạng thái outbox không hợp lệ")
        args: list[Any] = [status]
        clauses = ["job.status = $1"]
        if account_id is not None:
            args.append(account_id)
            clauses.append(f"job.account_id = ${len(args)}")
        if kenh_duoc_xem is not None:
            args.append(list(kenh_duoc_xem))
            clauses.append(f"job.account_id = ANY(${len(args)}::uuid[])")
        args.append(max(1, min(limit, 200)))
        sql = f"""
            SELECT job.id, job.account_id, account.display_name AS account_name,
                   account.channel, job.conversation_id, job.message_id,
                   job.kind, job.idempotency_key, job.status, job.attempts,
                   job.max_attempts, job.available_at, job.locked_at,
                   job.locked_by, job.last_error, job.created_at, job.updated_at
            FROM outbox_jobs job
            JOIN channel_accounts account ON account.id = job.account_id
            WHERE {" AND ".join(clauses)}
            ORDER BY job.updated_at DESC, job.id DESC
            LIMIT ${len(args)}
        """
        async with self._pool_provider().acquire() as connection:
            rows = await connection.fetch(sql, *args)
        return [dict(row) for row in rows]

    async def retry(
        self, job_id: UUID, *, actor: str, kenh_duoc_xem: set[UUID] | None = None,
    ) -> dict[str, Any]:
        async with self._pool_provider().acquire() as connection:
            async with connection.transaction():
                # Job chết TRƯỚC khi người thật tiếp quản thì bản thân nó
                # không mang thông tin ấy. Phải đọc trạng thái hội thoại ngay
                # lúc replay, khoá luôn cả hai dòng để takeover không chen
                # vào giữa lúc kiểm và lúc ghi.
                hien_trang = await connection.fetchrow(
                    """
                    SELECT job.id, job.conversation_id, job.account_id,
                           conv.mode, conv.status, message.role
                    FROM outbox_jobs job
                    LEFT JOIN conversations conv ON conv.id = job.conversation_id
                    LEFT JOIN messages message ON message.id = job.message_id
                    WHERE job.id = $1
                    FOR UPDATE OF job
                    """,
                    job_id,
                )
                if hien_trang is None or not self._trong_pham_vi(
                    hien_trang.get("account_id"), kenh_duoc_xem
                ):
                    raise HTTPException(404, "Không tìm thấy job")
                # Chỉ chặn tin của AI. Tin NHÂN VIÊN chết thì người tiếp quản
                # chính là người cần gửi lại nó — chặn luôn tin ấy (409 sai)
                # là để tin nhân viên chết hẳn, khách chờ mãi (rà soát
                # 16.11.2026). Job không gắn tin nhắn thì không biết của ai,
                # nên vẫn chặn: gửi trùng một câu AI lên câu của nhân viên tệ
                # hơn bắt người gõ lại.
                tin_ai = hien_trang.get("role") in (None, "agent")
                if tin_ai and (
                    hien_trang["mode"] == "human"
                    or hien_trang["status"] == "escalated"
                ):
                    raise HTTPException(
                        409,
                        "Người thật đang tiếp quản hội thoại này. Gửi lại tin "
                        "AI cũ sẽ chồng lên câu trả lời của nhân viên.",
                    )
                link = await connection.fetchrow(
                    """
                    UPDATE outbox_jobs
                    SET status = 'pending', attempts = 0, available_at = now(),
                        locked_at = NULL, locked_by = NULL, last_error = NULL,
                        updated_at = now()
                    WHERE id = $1 AND status = 'dead'
                    RETURNING id, account_id, conversation_id, message_id
                    """,
                    job_id,
                )
                if link is None:
                    raise HTTPException(409, "Job không ở trạng thái dead")
                if link["message_id"] is not None:
                    await connection.execute(
                        """
                        UPDATE messages
                        SET delivered = false, delivery_status = 'queued'
                        WHERE id = $1
                        """,
                        link["message_id"],
                    )
                if link["conversation_id"] is not None:
                    await connection.execute(
                        """
                        INSERT INTO inbox_events (account_id, topic, ref_id, payload)
                        VALUES ($1,'outbox.retried',$2,$3)
                        """,
                        link["account_id"],
                        link["conversation_id"],
                        {"job_id": str(job_id)},
                    )
                await connection.execute(
                    """
                    INSERT INTO events (kind, actor, ref_id, detail)
                    VALUES ('outbox.retried',$2,$1,$3)
                    """,
                    job_id,
                    actor,
                    {"account_id": str(link["account_id"])},
                )
                from agent.core import thong_bao_noi_bo

                await thong_bao_noi_bo.ket_thuc_tin_nhan_that_bai(connection, job_id)
        return dict(link)

    async def cancel(
        self, job_id: UUID, *, actor: str, kenh_duoc_xem: set[UUID] | None = None,
    ) -> dict[str, Any]:
        async with self._pool_provider().acquire() as connection:
            async with connection.transaction():
                link = await connection.fetchrow(
                    """
                    UPDATE outbox_jobs
                    SET status = 'cancelled', locked_at = NULL, locked_by = NULL,
                        updated_at = now()
                    WHERE id = $1 AND status IN ('pending', 'retry', 'dead')
                      AND ($2::uuid[] IS NULL OR account_id = ANY($2::uuid[]))
                    RETURNING id, account_id, conversation_id, message_id
                    """,
                    job_id,
                    list(kenh_duoc_xem) if kenh_duoc_xem is not None else None,
                )
                if link is None:
                    raise HTTPException(
                        409,
                        "Job đang xử lý, đã gửi hoặc không tồn tại; không thể huỷ an toàn",
                    )
                if link["message_id"] is not None:
                    await connection.execute(
                        """
                        UPDATE messages
                        SET delivered = false, delivery_status = 'cancelled'
                        WHERE id = $1
                        """,
                        link["message_id"],
                    )
                if link["conversation_id"] is not None:
                    await connection.execute(
                        """
                        INSERT INTO inbox_events (account_id, topic, ref_id, payload)
                        VALUES ($1,'outbox.cancelled',$2,$3)
                        """,
                        link["account_id"],
                        link["conversation_id"],
                        {"job_id": str(job_id)},
                    )
                await connection.execute(
                    """
                    INSERT INTO events (kind, actor, ref_id, detail)
                    VALUES ('outbox.cancelled',$2,$1,$3)
                    """,
                    job_id,
                    actor,
                    {"account_id": str(link["account_id"])},
                )
                from agent.core import thong_bao_noi_bo

                await thong_bao_noi_bo.ket_thuc_tin_nhan_that_bai(connection, job_id)
        return dict(link)


def get_outbox_admin_repository() -> PostgresOutboxAdminRepository:
    return PostgresOutboxAdminRepository()


async def _kenh_duoc_xem(nguoi: dict) -> set[UUID] | None:
    """
    Tài khoản kênh người này là thành viên; None = thấy mọi kênh.

    Danh sách tin chết chứa mã hội thoại và lỗi cuối của MỌI kênh — trước
    16.11.2026 không lọc, trong khi hộp thư đã lọc theo `account_memberships`
    từ lâu. Cùng ngữ nghĩa với `chan_neu_ngoai_kenh`.
    """
    if duoc_phep(nguoi, "hoi_thoai.xem_tat_ca"):
        return None
    rows = await db.fetch(
        "SELECT account_id FROM account_memberships WHERE user_id = $1",
        UUID(str(nguoi["id"])))
    return {r["account_id"] for r in rows}


@router.get("/jobs")
async def list_outbox_jobs(
    status: str = "dead",
    account_id: UUID | None = None,
    limit: int = Query(100, ge=1, le=200),
    user: dict = Depends(can_quyen("outbox.doc")),
    repository: PostgresOutboxAdminRepository = Depends(
        get_outbox_admin_repository
    ),
) -> dict[str, Any]:
    return {
        "items": await repository.list_jobs(
            status=status,
            account_id=account_id,
            limit=limit,
            kenh_duoc_xem=await _kenh_duoc_xem(user),
        )
    }


@router.post("/jobs/{job_id}/retry")
async def retry_outbox_job(
    job_id: UUID,
    user: dict = Depends(can_quyen("outbox.sua")),
    repository: PostgresOutboxAdminRepository = Depends(
        get_outbox_admin_repository
    ),
) -> dict[str, Any]:
    job = await repository.retry(job_id, actor=user["ten_dang_nhap"],
                                 kenh_duoc_xem=await _kenh_duoc_xem(user))
    return {"ok": True, "job": job}


@router.post("/jobs/{job_id}/cancel")
async def cancel_outbox_job(
    job_id: UUID,
    user: dict = Depends(can_quyen("outbox.sua")),
    repository: PostgresOutboxAdminRepository = Depends(
        get_outbox_admin_repository
    ),
) -> dict[str, Any]:
    job = await repository.cancel(job_id, actor=user["ten_dang_nhap"],
                                  kenh_duoc_xem=await _kenh_duoc_xem(user))
    return {"ok": True, "job": job}


async def lay_tin_loi_pham_vi(
    *, xem_moi: bool, uid: UUID, limit: int = 5
) -> dict[str, Any]:
    """Đếm tổng và lấy tối đa `limit` tin nhắn lỗi gửi (`dead`) trong phạm vi kênh."""
    pham_vi = (
        "($1::bool OR EXISTS (SELECT 1 FROM account_memberships am "
        "WHERE am.account_id = ob.account_id AND am.user_id = $2::uuid))"
    )
    so_luong = await db.pool().fetchval(
        f"SELECT count(*)::int FROM outbox_jobs ob WHERE ob.status = 'dead' AND {pham_vi}",  # noqa: S608
        xem_moi, uid,
    ) or 0
    rows = await db.fetch(
        "SELECT ob.id, ob.conversation_id, ob.last_error, ob.updated_at, "
        "       ca.channel, ca.display_name AS kenh_ten, c.customer_name "
        "FROM outbox_jobs ob "
        "JOIN channel_accounts ca ON ca.id = ob.account_id "
        "LEFT JOIN conversations c ON c.id = ob.conversation_id "
        f"WHERE ob.status = 'dead' AND {pham_vi} "  # noqa: S608
        "ORDER BY ob.updated_at DESC LIMIT $3",
        xem_moi, uid, max(1, min(limit, 50)),
    )
    return {
        "so_luong": int(so_luong),
        "muc": [
            {
                "id": str(r["id"]),
                "conversation_id": str(r["conversation_id"]) if r["conversation_id"] else None,
                "khach_ten": r["customer_name"] or "Khách",
                "kenh": r["channel"],
                "kenh_ten": r["kenh_ten"],
                "loi": r["last_error"] or "Gửi thất bại",
                "cap_nhat_luc": r["updated_at"].isoformat() if r["updated_at"] else None,
            }
            for r in rows
        ],
    }
