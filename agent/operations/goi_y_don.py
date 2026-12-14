"""
Gợi ý đơn hàng liên quan khi tạo công việc từ một hội thoại.
"""
from __future__ import annotations

from typing import Any
from uuid import UUID

from agent.security.xac_thuc import duoc_phep
from agent import db
from agent.core.nen_tang import sql_khong_phai_don_phong_thu
from agent.operations import thong_bao_noi_bo
from agent.core.nen_tang import sql_khong_phai_hoi_thoai_phong_thu, sql_khong_phai_khach_phong_thu


def _co(nguoi: dict, quyen: str) -> bool:
    return duoc_phep(nguoi, quyen)


def _xem_moi_don(nguoi: dict) -> bool:
    """Cùng luật với `GET /api/orders` (don_kho.list_orders) — xem chú thích ở đó."""
    return _co(nguoi, "khach.xem_tat_ca") or _co(nguoi, "hoi_thoai.xem_tat_ca")


def _don_thay_duoc(bi_danh: str, n_moi: int, n_uid: int) -> str:
    """
    Đơn `bi_danh` người hỏi thấy được: xem mọi kênh, hoặc là thành viên kênh
    của hội thoại sinh ra đơn. Đơn mồ côi chỉ người xem-mọi-kênh thấy.

    MỘT luật cho cả gợi ý mã đơn lẫn lúc tạo việc bằng mã đơn: chặn ở gợi ý
    mà không chặn lúc tạo thì gõ tay mã đơn kênh khác vẫn gắn được — rồi tên
    khách kênh ấy hiện trên màn Công việc.
    """
    return (f"(${n_moi}::bool OR EXISTS (SELECT 1 FROM conversations dk "
            f"JOIN account_memberships dm ON dm.account_id = dk.account_id "
            f"WHERE dk.id = {bi_danh}.conversation_id AND dm.user_id = ${n_uid}::uuid))")


async def _goi_y_don(nguoi: dict, *, q: str = "", contact_id: UUID | None = None,
                     limit: int = 8) -> list[dict[str, Any]]:
    ts: list[Any] = [_xem_moi_don(nguoi), str(nguoi["id"])]
    dk = [sql_khong_phai_don_phong_thu("o"), _don_thay_duoc("o", 1, 2)]
    if contact_id is not None:
        ts.append(contact_id)
        dk.append(f"EXISTS (SELECT 1 FROM conversations kk WHERE kk.id = o.conversation_id "
                  f"AND kk.contact_id = ${len(ts)})")
    tu = q.strip()
    if tu:
        thuong = tu.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        ts.append(thuong)
        menh_de = f"o.ma_don ILIKE '%' || ${len(ts)} || '%'"
        so = "".join(ch for ch in tu if ch.isdigit())
        # Tra bằng SĐT chỉ khi gõ đủ dài: ba chữ số trùng trong gần như mọi
        # số điện thoại, gợi ý ra cả danh bạ. SĐT chỉ dùng để KHỚP, không
        # trả về — ô gợi ý không cần nó để người ta chọn đúng đơn.
        if len(so) >= 6:
            ts.append(so)
            menh_de += f" OR regexp_replace(o.khach_sdt, '\\D', '', 'g') LIKE '%' || ${len(ts)} || '%'"
        dk.append(f"({menh_de})")
    ts.append(limit)
    rows = await db.fetch(
        "SELECT o.id, o.ma_don, o.trang_thai, o.tong_tien, o.created_at, o.khach_ten, "
        "       o.conversation_id "
        f"FROM orders o WHERE {' AND '.join(dk)} "   # noqa: S608
        f"ORDER BY o.created_at DESC LIMIT ${len(ts)}", *ts)
    return [{"id": str(r["id"]), "ma_don": r["ma_don"], "trang_thai": r["trang_thai"],
             "tong_tien": int(r["tong_tien"] or 0), "khach_ten": r["khach_ten"],
             "conversation_id": str(r["conversation_id"]) if r["conversation_id"] else None,
             "tao_luc": r["created_at"].isoformat()} for r in rows]


def _ht_thay_duoc(bi_danh: str, n_moi: int, n_uid: int) -> str:
    return (
        f"(${n_moi}::bool OR EXISTS (SELECT 1 FROM account_memberships m "
        f"WHERE m.account_id = {bi_danh}.account_id AND m.user_id = ${n_uid}::uuid))"
    )


def _khach_thay_duoc(bi_danh: str, n_moi: int, n_uid: int) -> str:
    return (
        f"(${n_moi}::bool OR EXISTS (SELECT 1 FROM conversations c2 "
        f"JOIN account_memberships m2 ON m2.account_id = c2.account_id "
        f"WHERE c2.contact_id = {bi_danh}.id AND m2.user_id = ${n_uid}::uuid) "
        f"OR EXISTS (SELECT 1 FROM contact_points p2 "
        f"JOIN account_memberships m3 ON m3.account_id = p2.channel_account_id "
        f"WHERE p2.contact_id = {bi_danh}.id AND m3.user_id = ${n_uid}::uuid))"
    )


async def goi_y_hoi_thoai_khach(nguoi: dict, q: str, limit: int) -> dict[str, Any]:
    """Gợi ý hội thoại và khách cho ô tìm khi tạo việc, trong phạm vi người tạo."""
    moi_kenh = (
        _co(nguoi, "hoi_thoai.xem_tat_ca")
        or _co(nguoi, "khach.xem_tat_ca")
        or _co(nguoi, "cong_viec.xem_tat_ca")
    )
    ts: list[Any] = [moi_kenh, str(nguoi["id"])]
    dk_ht = [
        sql_khong_phai_hoi_thoai_phong_thu("c"),
        _ht_thay_duoc("c", 1, 2),
        "coalesce(c.state, 'open') NOT IN ('resolved', 'closed')",
    ]
    dk_kh = [sql_khong_phai_khach_phong_thu("ct"), _khach_thay_duoc("ct", 1, 2)]
    tu = q.strip()
    if tu:
        th = tu.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        ts.append(th)
        p = f"${len(ts)}"
        dk_ht.append(
            f"(coalesce(ct.display_name, c.customer_name, '') ILIKE '%' || {p} || '%' "
            f"OR coalesce(ct.phone, '') ILIKE '%' || {p} || '%' "
            f"OR coalesce(ca.display_name, c.channel, '') ILIKE '%' || {p} || '%')"
        )
        dk_kh.append(
            f"(coalesce(ct.display_name, '') ILIKE '%' || {p} || '%' "
            f"OR coalesce(ct.phone, '') ILIKE '%' || {p} || '%')"
        )
    ts.append(limit)
    p_lim = f"${len(ts)}"
    ht_rows = await db.fetch(
        "SELECT c.id, c.contact_id, coalesce(ct.display_name, c.customer_name, 'Khách') AS khach_ten, "
        "       ca.channel AS kenh, ca.display_name AS kenh_ten, c.updated_at, c.state "
        "FROM conversations c "
        "LEFT JOIN contacts ct ON ct.id = c.contact_id "
        "LEFT JOIN channel_accounts ca ON ca.id = c.account_id "
        f"WHERE {' AND '.join(dk_ht)} "  # noqa: S608
        f"ORDER BY c.updated_at DESC NULLS LAST LIMIT {p_lim}",
        *ts,
    )
    kh_rows = await db.fetch(
        "SELECT ct.id, coalesce(ct.display_name, 'Khách') AS ten, ct.phone "
        "FROM contacts ct "
        f"WHERE {' AND '.join(dk_kh)} "  # noqa: S608
        f"ORDER BY ct.created_at DESC LIMIT {p_lim}",
        *ts,
    )
    return {
        "hoi_thoai": [
            {
                "id": str(r["id"]),
                "contact_id": str(r["contact_id"]) if r["contact_id"] else None,
                "khach_ten": r["khach_ten"],
                "kenh": thong_bao_noi_bo.TEN_KENH.get(r["kenh"] or "", r["kenh"] or "Kênh"),
                "kenh_ten": r["kenh_ten"] or "",
                "trang_thai": r["state"] or "open",
            }
            for r in ht_rows
        ],
        "khach": [
            {
                "id": str(r["id"]),
                "ten": r["ten"],
                "sdt_duoi": (str(r["phone"])[-4:] if r["phone"] and len(str(r["phone"])) >= 4 else ""),
            }
            for r in kh_rows
        ],
    }
