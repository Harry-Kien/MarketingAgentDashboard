"""
Truy vấn sức khoẻ tài khoản kênh và số việc kênh đang giữ.
"""
from __future__ import annotations

from typing import Any
from uuid import UUID

from agent import db
from agent.omnichannel.accounts.account_repository import PostgresAccountRepository


async def _tai_du_lieu_suc_khoe_kenh(
    accounts: list[Any], *, can_tin_vao: bool = True
) -> tuple[dict[str, str], dict[str, str], dict[str, Any], dict[str, dict[str, Any]]]:
    """Đọc lỗi sức khỏe gần nhất và sự kiện token Meta dùng chung cho Kết nối & Ca trực."""
    ids = [a.id for a in accounts]
    ly_do: dict[str, str] = {}
    ma_loi: dict[str, str] = {}
    tin_vao: dict[str, Any] = {}
    token: dict[str, dict[str, Any]] = {}
    if not ids:
        return ly_do, ma_loi, tin_vao, token
    for r in await db.fetch(
        "SELECT DISTINCT ON (account_id) account_id, code, detail "
        "FROM account_health_events WHERE account_id = ANY($1) AND status <> 'active' "
        "ORDER BY account_id, observed_at DESC",
        ids,
    ):
        ct = r["detail"] if isinstance(r["detail"], dict) else {}
        ly_do[str(r["account_id"])] = str(ct.get("ly_do") or r["code"] or "")[:200]
        ma_loi[str(r["account_id"])] = str(r["code"] or "")
    if can_tin_vao:
        for r in await db.fetch(
            "SELECT c.account_id, max(m.created_at) AS luc "
            "FROM messages m JOIN conversations c ON c.id = m.conversation_id "
            "WHERE c.account_id = ANY($1) AND m.role = 'customer' GROUP BY c.account_id",
            ids,
        ):
            tin_vao[str(r["account_id"])] = r["luc"]
    theo_ten = {str(a.display_name or "")[:80]: str(a.id) for a in accounts}
    for r in await db.fetch(
        "SELECT kind, created_at, detail FROM events "
        "WHERE kind IN ('meta.token_sap_het', 'meta.token_chet') "
        "  AND created_at > now() - interval '2 days' ORDER BY created_at"
    ):
        ct = r["detail"] if isinstance(r["detail"], dict) else {}
        aid = str(ct.get("account_id") or theo_ten.get(str(ct.get("tai_khoan") or ""), ""))
        if aid:
            token[aid] = {
                "kind": r["kind"],
                "luc": r["created_at"],
                "ngay_con_lai": ct.get("ngay_con_lai"),
            }
    return ly_do, ma_loi, tin_vao, token


# Bảng giữ dấu vết của KHÁCH. Xoá tài khoản kênh không được đụng tới chúng,
# và lược đồ đã canh việc đó bằng `ON DELETE RESTRICT`.
#
#   conversations        hội thoại đã diễn ra
#   contact_points       danh tính khách trên kênh đó
#   outbox_jobs          tin đang chờ gửi
#   webhook_deliveries   webhook đã nhận, dùng để chống trùng
#
# Ta hỏi TRƯỚC thay vì để Postgres ném lỗi ràng buộc, vì thông điệp của
# Postgres nói tên constraint chứ không nói "còn 12 hội thoại". Người vận
# hành cần biết CÁI GÌ đang giữ, để chọn giữa xoá và tạm ngắt.
_BANG_GIU = (
    ("conversations", "account_id", "hội thoại"),
    ("contact_points", "channel_account_id", "danh tính khách"),
    ("outbox_jobs", "account_id", "tin đang chờ gửi"),
    ("webhook_deliveries", "account_id", "webhook đã nhận"),
)


async def _dang_giu(account_id: UUID) -> list[str]:
    """Những gì đang giữ tài khoản này lại, viết bằng tiếng người."""
    giu: list[str] = []
    for bang, cot, nhan in _BANG_GIU:
        r = await db.fetchrow(
            f"SELECT count(*) AS n FROM {bang} WHERE {cot} = $1", account_id
        )
        n = int(r["n"]) if r else 0
        if n:
            giu.append(f"{n} {nhan}")
    return giu


async def lay_kenh_can_xac_thuc(
    uid: UUID, *, is_admin: bool, limit: int = 5
) -> dict[str, Any]:
    """Lấy danh sách tài khoản kênh cần kết nối lại hoặc sắp hết hạn token Meta."""
    from agent.operations import thong_bao_noi_bo as tb_nb

    accounts = await PostgresAccountRepository().list_for_user(uid, is_admin=is_admin)
    ly_do, _ma_loi, _tin_vao, token = await _tai_du_lieu_suc_khoe_kenh(
        accounts, can_tin_vao=False
    )
    muc: list[dict[str, Any]] = []
    for a in accounts:
        aid = str(a.id)
        st = a.status.value
        tk_ev = token.get(aid)
        la_sap_het = bool(tk_ev and tk_ev["kind"] == "meta.token_sap_het")
        la_chet = bool(tk_ev and tk_ev["kind"] == "meta.token_chet")
        if st not in ("reauth_required", "degraded") and not la_sap_het and not la_chet:
            continue
        muc_tt = "chet" if (st == "reauth_required" or la_chet) else "canh_bao"
        ly_do_k = ly_do.get(aid) or (
            "Cần kết nối/xác thực lại kênh."
            if st in ("reauth_required", "degraded")
            else (
                f"Token còn {tk_ev['ngay_con_lai']} ngày"
                if la_sap_het and tk_ev and tk_ev.get("ngay_con_lai") is not None
                else "Token cần gia hạn lại"
            )
        )
        muc.append({
            "id": aid,
            "channel": a.channel.value,
            "kenh_nhan": tb_nb.TEN_KENH.get(a.channel.value, a.channel.value),
            "display_name": a.display_name,
            "status": st,
            "muc": muc_tt,
            "ly_do": ly_do_k,
        })
    return {"so_luong": len(muc), "muc": muc[: max(1, min(limit, 50))]}
