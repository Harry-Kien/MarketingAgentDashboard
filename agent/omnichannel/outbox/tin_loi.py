"""
Tin gửi lỗi trong phạm vi kênh của người xem — nguồn chung cho màn Outbox và Tổng quan ca.
"""
from __future__ import annotations

from typing import Any
from uuid import UUID

from agent import db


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
