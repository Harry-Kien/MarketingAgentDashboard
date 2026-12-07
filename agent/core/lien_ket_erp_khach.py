"""
Quản lý bảng ánh xạ `contact_erp_links` (`1:N`) giữa Customer 360 (PostgreSQL) và ERPNext `Customer` (`DO-02`).

NGUYÊN TẮC BẤT BIẾN (ĐÃ HARDENING — F-01, F-03, F-04)
-----------------------------------------------------
1. PostgreSQL Customer 360 là nguồn sự thật của hồ sơ khách hàng; ERPNext là nguồn sự thật giao dịch thương mại.
2. Một `contact_id` đang `active` có thể liên kết với `1..N` bản ghi `Customer` trên ERPNext, trong đó có tối đa
   1 `erp_customer_id` được đánh dấu `is_primary = TRUE`. Tuyệt đối không gắn liên kết `active` mới vào hồ sơ
   đã `merged` hoặc `deleted`.
3. Một `erp_customer_id` đang `active` chỉ thuộc về DUY NHẤT 1 `contact_id` hiện hành; mọi xung đột (kể cả cạnh tranh
   đồng thời đụng `UniqueViolationError` trên `idx_contact_erp_links_active_erp_unique`) đều chuyển thành lỗi
   nghiệp vụ tường minh `LoiXungDotLienKetErpKhach` (`409 CUSTOMER_CONTACT_MISMATCH`).
4. Mọi hàm trong module này chỉ chạy giao dịch PostgreSQL ngắn, tuyệt đối không gọi HTTP bên trong giao dịch.
5. Hợp đồng Merge/Unmerge nhiều tầng (`A -> B -> C`, `F-01`):
   - `origin_contact_id` CHỈ dùng để truy vết nguồn gốc lịch sử (lineage), không bao giờ dùng làm đích trả dữ liệu khi Unmerge.
   - Khi Unmerge một bước `M`, chỉ khôi phục về `from_contact_id` (= `M.source_contact_id`) theo snapshot của chính bước `M`,
     bảo toàn `prev_source_merge_id`, `was_primary_before_merge`, tuân thủ thứ tự LIFO, giữ nguyên liên kết phát sinh mới
     trên `target` sau merge và tách riêng các trường hợp bị can thiệp thủ công sau merge sang danh sách cần đối soát.
"""
from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from typing import Any
from uuid import UUID

import asyncpg


class LoiXungDotLienKetErpKhach(RuntimeError):
    """Ném ra khi một `erp_customer_id` xung đột với hồ sơ khác hoặc hồ sơ không ở trạng thái `active`."""

    def __init__(
        self,
        *,
        erp_customer_id: str,
        contact_id_yeu_cau: UUID,
        contact_id_hien_hanh: UUID | None = None,
        ma_loi: str = "CUSTOMER_CONTACT_MISMATCH",
        thong_bao: str | None = None,
    ) -> None:
        self.erp_customer_id = erp_customer_id
        self.contact_id_yeu_cau = contact_id_yeu_cau
        self.contact_id_hien_hanh = contact_id_hien_hanh
        self.ma_loi = ma_loi
        self.http_status = 409
        super().__init__(
            thong_bao
            or (
                f"ERP Customer '{erp_customer_id}' đang liên kết với một hồ sơ khách hàng khác; "
                "không thể liên kết trùng sang hồ sơ hiện tại."
            )
        )


def _dinh_dang_dong_lien_ket(
    row: Mapping[str, Any],
    *,
    cho_phep_first_order_id: bool = True,
) -> dict[str, Any]:
    meta = row.get("metadata")
    if isinstance(meta, str):
        try:
            meta = json.loads(meta)
        except ValueError:
            meta = {}
    elif isinstance(meta, Mapping):
        meta = dict(meta)
    else:
        meta = {}
    first_oid = (
        str(row["first_order_id"])
        if (cho_phep_first_order_id and row.get("first_order_id"))
        else None
    )
    return {
        "id": str(row["id"]),
        "contact_id": str(row["contact_id"]),
        "erp_customer_id": str(row["erp_customer_id"]),
        "is_primary": bool(row["is_primary"]),
        "status": str(row["status"]),
        "origin_contact_id": str(row["origin_contact_id"]),
        "link_source": str(row["link_source"]),
        "source_merge_id": str(row["source_merge_id"]) if row.get("source_merge_id") else None,
        "first_order_id": first_oid,
        "metadata": meta,
        "created_at": row["created_at"].isoformat() if row.get("created_at") else None,
        "updated_at": row["updated_at"].isoformat() if row.get("updated_at") else None,
    }


async def co_bang_contact_erp_links(conn: Any) -> bool:
    return bool(await conn.fetchval("SELECT to_regclass('public.contact_erp_links') IS NOT NULL"))


async def lay_erp_chinh_cua_contact(conn: Any, contact_id: UUID) -> str | None:
    """Trả về `erp_customer_id` chính đang active của `contact_id` (hoặc `None` nếu chưa có)."""
    if not await co_bang_contact_erp_links(conn):
        return None
    val = await conn.fetchval(
        """
        SELECT el.erp_customer_id
        FROM contact_erp_links el
        JOIN contacts c ON c.id = el.contact_id
        WHERE el.contact_id = $1
          AND el.status = 'active'
          AND c.status = 'active'
        ORDER BY el.is_primary DESC, el.created_at ASC, el.erp_customer_id ASC
        LIMIT 1
        """,
        contact_id,
    )
    return str(val).strip() if val else None


async def danh_sach_lien_ket_erp_cua_contact(
    conn: Any,
    contact_id: UUID,
    *,
    chi_active: bool = True,
    user_id_xem_don: UUID | None = None,
    co_quyen_don_doc: bool = True,
    xem_tat_ca_don: bool = True,
) -> list[dict[str, Any]]:
    """Đọc danh sách liên kết ERPNext Customer (`1:N`) của một hồ sơ Customer 360.

    - Nếu người gọi không có `don.doc` hoặc đơn `first_order_id` nằm ngoài phạm vi đơn hàng CM-08 của người gọi,
      `first_order_id` được ẩn (`None`) để không làm lộ UUID đơn hàng ngoài quyền (`F-02`).
    """
    if not await co_bang_contact_erp_links(conn):
        return []
    rows = await conn.fetch(
        """
        SELECT el.id, el.contact_id, el.erp_customer_id, el.is_primary, el.status,
               el.origin_contact_id, el.link_source, el.source_merge_id, el.first_order_id,
               el.metadata, el.created_at, el.updated_at,
               CASE
                   WHEN el.first_order_id IS NULL THEN FALSE
                   WHEN $3::bool = FALSE THEN FALSE
                   WHEN $4::bool = TRUE THEN TRUE
                   ELSE EXISTS (
                       SELECT 1
                       FROM orders o_chk
                       LEFT JOIN conversations cv_chk ON cv_chk.id = o_chk.conversation_id
                       LEFT JOIN account_memberships am_chk
                         ON am_chk.account_id = cv_chk.account_id
                        AND am_chk.user_id = $5
                       WHERE o_chk.id = el.first_order_id
                         AND (o_chk.conversation_id IS NULL OR am_chk.user_id IS NOT NULL)
                   )
               END AS duoc_thay_first_order
        FROM contact_erp_links el
        WHERE el.contact_id = $1
          AND ($2::bool = FALSE OR el.status = 'active')
        ORDER BY (el.status = 'active') DESC, el.is_primary DESC, el.created_at ASC, el.erp_customer_id ASC
        """,
        contact_id,
        chi_active,
        co_quyen_don_doc,
        xem_tat_ca_don,
        user_id_xem_don,
    )
    return [
        _dinh_dang_dong_lien_ket(
            r,
            cho_phep_first_order_id=bool(r["duoc_thay_first_order"]),
        )
        for r in rows
    ]


async def kiem_xung_dot_erp_customer_khac_contact(
    conn: Any,
    *,
    contact_id: UUID,
    erp_customer_id: str,
) -> UUID | None:
    """Trả về `contact_id` khác đang giữ active `erp_customer_id`, hoặc `None` nếu không xung đột."""
    ma = (erp_customer_id or "").strip()
    if not ma or not await co_bang_contact_erp_links(conn):
        return None
    other = await conn.fetchval(
        """
        SELECT contact_id
        FROM contact_erp_links
        WHERE erp_customer_id = $1
          AND status = 'active'
          AND contact_id <> $2
        LIMIT 1
        """,
        ma,
        contact_id,
    )
    return UUID(str(other)) if other else None


async def ghi_nhan_lien_ket_erp_khach(
    conn: Any,
    *,
    contact_id: UUID,
    erp_customer_id: str,
    link_source: str = "jit_order_confirm",
    origin_contact_id: UUID | None = None,
    first_order_id: UUID | None = None,
    source_merge_id: UUID | None = None,
    dat_lam_chinh_neu_chua_co: bool = True,
    metadata: Mapping[str, Any] | None = None,
) -> dict[str, Any] | None:
    """Ghi nhận idempotent liên kết `contact_id <-> erp_customer_id` trong giao dịch PostgreSQL ngắn.

    - Nếu `contact_id` không tồn tại trong bảng `contacts` (UUID tổng hợp trong unit test cô lập): trả `None`.
    - Nếu `contact_id` đang ở trạng thái `merged` hoặc `deleted`: từ chối `409 CONTACT_NOT_ACTIVE` (`F-03`).
    - Nếu `erp_customer_id` đang gắn `active` với một `contact_id` khác (kể cả đua song song nổ `UniqueViolationError`
      trên `idx_contact_erp_links_active_erp_unique`): ném `LoiXungDotLienKetErpKhach` (`409`, `F-04`).
    - Bảo đảm tối đa 1 `is_primary = TRUE` cho mỗi `contact_id` và đồng bộ projection `contacts.profile['erp_customer_id']`.
    """
    ma = (erp_customer_id or "").strip()
    if not ma or not await co_bang_contact_erp_links(conn):
        return None

    contact_row = await conn.fetchrow(
        "SELECT id, status, profile FROM contacts WHERE id = $1 FOR UPDATE",
        contact_id,
    )
    if contact_row is None:
        return None
    if str(contact_row["status"]) != "active":
        raise LoiXungDotLienKetErpKhach(
            erp_customer_id=ma,
            contact_id_yeu_cau=contact_id,
            ma_loi="CONTACT_NOT_ACTIVE",
            thong_bao=(
                f"Hồ sơ khách hàng '{contact_id}' đang ở trạng thái '{contact_row['status']}', "
                f"không thể gắn liên kết ERP Customer active '{ma}'."
            ),
        )

    xung_dot = await conn.fetchval(
        """
        SELECT contact_id
        FROM contact_erp_links
        WHERE erp_customer_id = $1
          AND status = 'active'
          AND contact_id <> $2
        FOR UPDATE
        """,
        ma,
        contact_id,
    )
    if xung_dot is not None:
        raise LoiXungDotLienKetErpKhach(
            erp_customer_id=ma,
            contact_id_yeu_cau=contact_id,
            contact_id_hien_hanh=UUID(str(xung_dot)),
        )

    da_co_primary = bool(
        await conn.fetchval(
            """
            SELECT 1
            FROM contact_erp_links
            WHERE contact_id = $1
              AND status = 'active'
              AND is_primary = TRUE
            LIMIT 1
            """,
            contact_id,
        )
    )
    hien_co = await conn.fetchrow(
        """
        SELECT id, contact_id, erp_customer_id, is_primary, status,
               origin_contact_id, link_source, source_merge_id, first_order_id,
               metadata, created_at, updated_at
        FROM contact_erp_links
        WHERE contact_id = $1 AND erp_customer_id = $2
        FOR UPDATE
        """,
        contact_id,
        ma,
    )

    meta_moi = dict(metadata or {})
    try:
        if hien_co is not None:
            la_chinh = bool(hien_co["is_primary"]) or (not da_co_primary and dat_lam_chinh_neu_chua_co)
            row_out = await conn.fetchrow(
                """
                UPDATE contact_erp_links
                SET status = 'active',
                    is_primary = $2,
                    first_order_id = COALESCE(first_order_id, $3),
                    source_merge_id = CASE WHEN $4::uuid IS NOT NULL THEN $4 ELSE source_merge_id END,
                    metadata = COALESCE(metadata, '{}'::jsonb) || $5::text::jsonb,
                    updated_at = now()
                WHERE id = $1
                RETURNING id, contact_id, erp_customer_id, is_primary, status,
                          origin_contact_id, link_source, source_merge_id, first_order_id,
                          metadata, created_at, updated_at
                """,
                hien_co["id"],
                la_chinh,
                first_order_id,
                source_merge_id,
                json.dumps(meta_moi, ensure_ascii=False),
            )
        else:
            la_chinh = not da_co_primary and dat_lam_chinh_neu_chua_co
            row_out = await conn.fetchrow(
                """
                INSERT INTO contact_erp_links (
                    contact_id, erp_customer_id, is_primary, status,
                    origin_contact_id, link_source, source_merge_id,
                    first_order_id, metadata
                ) VALUES (
                    $1, $2, $3, 'active',
                    $4, $5, $6,
                    $7, $8::text::jsonb
                )
                RETURNING id, contact_id, erp_customer_id, is_primary, status,
                          origin_contact_id, link_source, source_merge_id, first_order_id,
                          metadata, created_at, updated_at
                """,
                contact_id,
                ma,
                la_chinh,
                origin_contact_id or contact_id,
                link_source,
                source_merge_id,
                first_order_id,
                json.dumps(meta_moi, ensure_ascii=False),
            )
    except asyncpg.UniqueViolationError as exc_uv:
        raise LoiXungDotLienKetErpKhach(
            erp_customer_id=ma,
            contact_id_yeu_cau=contact_id,
        ) from exc_uv

    # Đồng bộ projection `erp_customer_id` chính trên `contacts.profile`
    erp_chinh_hien_tai = ma if (row_out is not None and bool(row_out["is_primary"])) else await lay_erp_chinh_cua_contact(conn, contact_id)
    if erp_chinh_hien_tai:
        prof_raw = contact_row.get("profile")
        if isinstance(prof_raw, str):
            try:
                prof = json.loads(prof_raw)
            except ValueError:
                prof = {}
        elif isinstance(prof_raw, Mapping):
            prof = dict(prof_raw)
        else:
            prof = {}
        if prof.get("erp_customer_id") != erp_chinh_hien_tai:
            prof["erp_customer_id"] = erp_chinh_hien_tai
            await conn.execute(
                "UPDATE contacts SET profile = $2::text::jsonb, updated_at = now() WHERE id = $1",
                contact_id,
                json.dumps(prof, ensure_ascii=False),
            )

    return _dinh_dang_dong_lien_ket(row_out) if row_out is not None else None


async def phat_hien_lien_ket_erp_lich_su_mo_ho(conn: Any) -> list[dict[str, Any]]:
    """Đối soát toàn diện các liên kết `erp_customer_id` lịch sử mơ hồ hoặc mâu thuẫn (`F-03`).

    Kiểm tra đồng thời CẢ BA nguồn: `orders.erp_customer_id`, `contacts.profile->>'erp_customer_id'`
    và `contact_erp_links`, kèm giải tham chiếu chuỗi `contact_merges` đang `active`:
    - `multi_contact_conflict`: Cùng `erp_customer_id` trỏ tới > 1 hồ sơ `active` khác nhau.
    - `missing_contact_ownership`: Đơn hàng có `erp_customer_id` nhưng thiếu cả `contact_id` lẫn `conversations.contact_id`.
    - `inactive_or_broken_merge_contact`: Tham chiếu trỏ tới hồ sơ `deleted` hoặc hồ sơ `merged` không có bản ghi
      `contact_merges` đang `active` dẫn tới hồ sơ `active` hợp lệ.
    - `profile_vs_primary_link_mismatch`: Hồ sơ `active` có `profile->>'erp_customer_id'` lệch với liên kết `is_primary`
      đang `active` trong `contact_erp_links`.
    """
    co_bang_links = await co_bang_contact_erp_links(conn)
    sql_union_links = (
        """
        UNION ALL
        SELECT
            el.contact_id AS raw_cid,
            btrim(el.erp_customer_id) AS erp_cid,
            NULL::text AS ma_don,
            'contact_erp_links' AS src
        FROM contact_erp_links el
        WHERE el.status = 'active'
        """
        if co_bang_links
        else ""
    )

    rows_ambig = await conn.fetch(
        f"""
        WITH RECURSIVE merge_lineage AS (
            SELECT c.id AS raw_cid, c.id AS active_cid, 0 AS depth
            FROM contacts c
            WHERE c.status = 'active'

            UNION ALL

            SELECT c_src.id AS raw_cid, ml.active_cid, ml.depth + 1
            FROM contacts c_src
            JOIN merge_lineage ml ON c_src.merged_into = ml.raw_cid
            WHERE c_src.status = 'merged'
              AND ml.depth < 10
              AND EXISTS (
                  SELECT 1 FROM contact_merges cm
                  WHERE cm.source_contact_id = c_src.id
                    AND cm.target_contact_id = c_src.merged_into
                    AND cm.status = 'active'
              )
        ),
        resolved_lineage AS (
            SELECT
                raw_cid,
                (ARRAY_AGG(active_cid ORDER BY depth ASC))[1] AS resolved_cid,
                COUNT(DISTINCT active_cid) = 1 AS is_unique_lineage
            FROM merge_lineage
            GROUP BY raw_cid
        ),
        raw_candidates AS (
            SELECT
                COALESCE(o.contact_id, cv.contact_id) AS raw_cid,
                btrim(o.erp_customer_id) AS erp_cid,
                o.ma_don AS ma_don,
                'orders' AS src
            FROM orders o
            LEFT JOIN conversations cv ON cv.id = o.conversation_id
            WHERE o.erp_customer_id IS NOT NULL
              AND btrim(o.erp_customer_id) <> ''

            UNION ALL

            SELECT
                c.id AS raw_cid,
                btrim(c.profile->>'erp_customer_id') AS erp_cid,
                NULL::text AS ma_don,
                'contacts_profile' AS src
            FROM contacts c
            WHERE c.profile ? 'erp_customer_id'
              AND btrim(COALESCE(c.profile->>'erp_customer_id', '')) <> ''

            {sql_union_links}
        ),
        evaluated AS (
            SELECT
                rc.erp_cid,
                rc.raw_cid,
                rc.ma_don,
                rc.src,
                CASE WHEN rc.raw_cid IS NOT NULL AND rl.is_unique_lineage THEN rl.resolved_cid ELSE NULL END AS resolved_cid,
                (rc.raw_cid IS NULL) AS is_orphan_order,
                (rc.raw_cid IS NOT NULL AND (rl.resolved_cid IS NULL OR NOT COALESCE(rl.is_unique_lineage, FALSE))) AS is_broken_contact
            FROM raw_candidates rc
            LEFT JOIN resolved_lineage rl ON rl.raw_cid = rc.raw_cid
        )
        SELECT
            erp_cid AS erp_customer_id,
            COUNT(DISTINCT resolved_cid)::int AS distinct_contact_count,
            ARRAY_REMOVE(ARRAY_AGG(DISTINCT resolved_cid::text), NULL) AS resolved_contact_ids,
            ARRAY_REMOVE(ARRAY_AGG(DISTINCT raw_cid::text), NULL) AS raw_contact_ids,
            ARRAY_REMOVE(ARRAY_AGG(DISTINCT ma_don), NULL) AS order_codes,
            ARRAY_AGG(DISTINCT src) AS sources,
            BOOL_OR(is_orphan_order) AS has_orphan_order,
            BOOL_OR(is_broken_contact) AS has_broken_contact
        FROM evaluated
        GROUP BY erp_cid
        HAVING COUNT(DISTINCT resolved_cid) > 1
            OR BOOL_OR(is_orphan_order)
            OR BOOL_OR(is_broken_contact)
        ORDER BY erp_cid ASC
        """
    )

    out: list[dict[str, Any]] = []
    for r in rows_ambig:
        distinct_cnt = int(r["distinct_contact_count"] or 0)
        if distinct_cnt > 1:
            ly_do = "multi_contact_conflict"
        elif bool(r["has_orphan_order"]):
            ly_do = "missing_contact_ownership"
        else:
            ly_do = "inactive_or_broken_merge_contact"
        out.append(
            {
                "erp_customer_id": str(r["erp_customer_id"]),
                "reason": ly_do,
                "distinct_contact_count": distinct_cnt,
                "contact_ids": list(r["resolved_contact_ids"] or r["raw_contact_ids"] or []),
                "raw_contact_ids": list(r["raw_contact_ids"] or []),
                "order_codes": list(r["order_codes"] or []),
                "sources": list(r["sources"] or []),
            }
        )

    if co_bang_links:
        rows_mismatch = await conn.fetch(
            """
            SELECT
                c.id AS contact_id,
                btrim(c.profile->>'erp_customer_id') AS profile_erp_id,
                el.erp_customer_id AS primary_erp_id
            FROM contacts c
            JOIN contact_erp_links el
              ON el.contact_id = c.id
             AND el.status = 'active'
             AND el.is_primary = TRUE
            WHERE c.status = 'active'
              AND c.profile ? 'erp_customer_id'
              AND btrim(COALESCE(c.profile->>'erp_customer_id', '')) <> ''
              AND btrim(c.profile->>'erp_customer_id') <> el.erp_customer_id
            ORDER BY c.id ASC
            """
        )
        for rm in rows_mismatch:
            out.append(
                {
                    "erp_customer_id": str(rm["profile_erp_id"]),
                    "primary_erp_customer_id": str(rm["primary_erp_id"]),
                    "reason": "profile_vs_primary_link_mismatch",
                    "distinct_contact_count": 1,
                    "contact_ids": [str(rm["contact_id"])],
                    "raw_contact_ids": [str(rm["contact_id"])],
                    "order_codes": [],
                    "sources": ["contacts_profile", "contact_erp_links"],
                }
            )
    return out


# ============================================================================
# Hợp đồng chuẩn bị & hoàn tác liên kết ERP nhiều tầng A -> B -> C (F-01)
# ============================================================================


def chuan_bi_snapshot_gop_lien_ket_erp(
    *,
    merge_id: UUID,
    source_contact_id: UUID,
    target_contact_id: UUID,
    source_active_links: Sequence[Mapping[str, Any]],
    target_active_links: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    """Tạo snapshot theo từng bước merge cho `contact_erp_links` (`F-01`).

    - Giữ nguyên `origin_contact_id` làm metadata truy vết nguồn gốc ban đầu.
    - Ghi rõ `from_contact_id` (= `source_contact_id` của bước gộp hiện tại), `prev_source_merge_id`,
      `prev_link_source`, `was_primary_before_merge` để khi Unmerge bước `B -> C` dữ liệu quay về `B`
      (KHÔNG nhảy thẳng về `A` khi `A -> B` vẫn đang `active`).
    """
    target_has_primary = any(bool(lk.get("is_primary")) for lk in target_active_links)
    target_primary_before = next(
        (str(lk["erp_customer_id"]) for lk in target_active_links if lk.get("is_primary")),
        None,
    )
    moved_entries: list[dict[str, Any]] = []
    assigned_primary_from_source = False

    for lk in source_active_links:
        becomes_primary_on_target = False
        if not target_has_primary and not assigned_primary_from_source and bool(lk.get("is_primary")):
            becomes_primary_on_target = True
            assigned_primary_from_source = True
        moved_entries.append(
            {
                "link_id": str(lk["id"]),
                "erp_customer_id": str(lk["erp_customer_id"]),
                "from_contact_id": str(source_contact_id),
                "to_contact_id": str(target_contact_id),
                "origin_contact_id": str(lk.get("origin_contact_id") or source_contact_id),
                "was_primary_before_merge": bool(lk.get("is_primary")),
                "is_primary_after_merge": becomes_primary_on_target,
                "prev_source_merge_id": str(lk["source_merge_id"]) if lk.get("source_merge_id") else None,
                "prev_link_source": str(lk.get("link_source") or "jit_order_confirm"),
            }
        )

    return {
        "merge_id": str(merge_id),
        "from_contact_id": str(source_contact_id),
        "to_contact_id": str(target_contact_id),
        "target_primary_before": target_primary_before,
        "moved_links": moved_entries,
    }


def chuan_bi_hoan_tac_lien_ket_erp(
    *,
    merge_step_snapshot: Mapping[str, Any],
    source_status: str,
    target_status: str,
    current_target_links: Sequence[Mapping[str, Any]],
    current_source_links: Sequence[Mapping[str, Any]] = (),
) -> dict[str, Any]:
    """Tính kế hoạch khôi phục `contact_erp_links` khi Unmerge một bước theo LIFO (`F-01`).

    - Chặn cứng nếu `target_status != 'active'` hoặc `source_status != 'merged'` (vi phạm thứ tự LIFO).
    - Chỉ khôi phục các liên kết thuộc `moved_links` còn gắn với `merge_id` này về lại `from_contact_id`
      (tức `source` của bước merge đang hoàn tác, KHÔNG trả về `origin_contact_id` gốc!).
    - Liên kết phát sinh mới trực tiếp trên `target` sau thời điểm merge được bảo toàn ở `kept_on_target`.
    - Liên kết đã bị can thiệp thủ công sau merge (`link_source == 'manual_reconcile'` hoặc `source_merge_id`
      đã đổi sang lần gộp khác) được tách vào `manual_review_required`, tuyệt đối không tự ghi đè.
    """
    if source_status != "merged":
        raise ValueError("Hồ sơ nguồn không ở trạng thái 'merged'; không thể hoàn tác bước gộp này.")
    if target_status != "active":
        raise ValueError(
            "Hồ sơ đích không còn ở trạng thái 'active'; bắt buộc hoàn tác theo thứ tự LIFO từ lần gộp mới nhất."
        )

    merge_id_str = str(merge_step_snapshot["merge_id"])
    from_cid = str(merge_step_snapshot["from_contact_id"])
    moved_by_id = {str(item["link_id"]): dict(item) for item in (merge_step_snapshot.get("moved_links") or ())}
    source_already_has_primary = any(
        bool(lk.get("is_primary")) and str(lk.get("status") or "active") == "active"
        for lk in current_source_links
    )

    restore_to_source: list[dict[str, Any]] = []
    kept_on_target: list[dict[str, Any]] = []
    manual_review_required: list[dict[str, Any]] = []
    restored_primary = source_already_has_primary

    for cur in current_target_links:
        lid = str(cur["id"])
        snap_item = moved_by_id.get(lid)
        if snap_item is None:
            # Liên kết vốn có của target hoặc phát sinh mới trực tiếp trên target sau khi gộp -> bảo toàn trên target!
            kept_on_target.append(dict(cur))
            continue

        cur_merge_id = str(cur["source_merge_id"]) if cur.get("source_merge_id") else None
        cur_link_src = str(cur.get("link_source") or "")
        if cur_link_src == "manual_reconcile" or (cur_merge_id is not None and cur_merge_id != merge_id_str):
            manual_review_required.append(
                {
                    "link_id": lid,
                    "erp_customer_id": str(cur["erp_customer_id"]),
                    "reason": "post_merge_manual_or_chained_modification",
                    "current_contact_id": str(cur["contact_id"]),
                }
            )
            kept_on_target.append(dict(cur))
            continue

        want_primary = bool(snap_item.get("was_primary_before_merge")) and not restored_primary
        if bool(snap_item.get("was_primary_before_merge")) and restored_primary:
            manual_review_required.append(
                {
                    "link_id": lid,
                    "erp_customer_id": str(cur["erp_customer_id"]),
                    "reason": "source_already_has_active_primary",
                    "target_restore_contact_id": from_cid,
                }
            )
        if want_primary:
            restored_primary = True

        restore_to_source.append(
            {
                "link_id": lid,
                "erp_customer_id": str(cur["erp_customer_id"]),
                "restore_to_contact_id": from_cid,
                "origin_contact_id": str(snap_item["origin_contact_id"]),
                "restore_is_primary": want_primary,
                "restore_source_merge_id": snap_item.get("prev_source_merge_id"),
                "restore_link_source": str(snap_item.get("prev_link_source") or "jit_order_confirm"),
            }
        )

    return {
        "merge_id": merge_id_str,
        "from_contact_id": from_cid,
        "restore_to_source": restore_to_source,
        "kept_on_target": kept_on_target,
        "manual_review_required": manual_review_required,
    }
