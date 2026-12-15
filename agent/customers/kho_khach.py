"""
Truy vấn hồ sơ khách (Customer 360) trong phạm vi tầm nhìn của người xem.

Mệnh đề phạm vi nằm ở đây, không nằm ở route: mọi đường đọc khách dùng chung
một câu, nên không có đường nào quên lọc mà vẫn chạy.
"""
from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any
from uuid import UUID

from agent import db
from agent.operations import nhan as nhan_loi
from agent.core.tim_chu import mau_tim, sql_chua
from agent.security import pham_vi
from agent.omnichannel.inbox.lien_he_nhom import sql_khong_phai_nhom
from agent.core.nen_tang import (
    sql_khong_phai_diem_phong_thu,
    sql_khong_phai_don_phong_thu,
    sql_khong_phai_hoi_thoai_phong_thu,
    sql_khong_phai_khach_phong_thu,
    sql_nen_tang_tin_cay,
    xac_dinh_nen_tang,
)


_SQL_NEN_TANG_KH = sql_nen_tang_tin_cay(
    "cv_ch.nen_tang", "acc_ch.channel", "cv_ch.channel"
)


def _mask_phone(value: str | None) -> str | None:
    if not value:
        return value
    return "*" * max(0, len(value) - 3) + value[-3:]


def _mask_email(value: str | None) -> str | None:
    if not value or "@" not in value:
        return "***" if value else value
    local, domain = value.rsplit("@", 1)
    return (local[:1] or "*") + "***@" + domain


def mask_contact_pii(contact: Mapping[str, Any]) -> dict[str, Any]:
    public = dict(contact)
    can_view = bool(public.pop("can_view_pii", False))
    if not can_view:
        public["phone"] = _mask_phone(public.get("phone"))
        public["email"] = _mask_email(public.get("email"))
    public["pii_masked"] = not can_view
    return public


async def _ho_so_thay_duoc(connection: Any, contact_id: UUID, user_id: UUID, is_admin: bool) -> Any:
    """Hồ sơ khách trong phạm vi kênh của người xem; nhóm và phòng thử không phải khách."""
    contact = await connection.fetchrow(
        f"""
        SELECT contact.*,
               chu.ho_ten AS owner_ho_ten,
               chu.ten_dang_nhap AS owner_ten_dang_nhap,
               ($3 OR EXISTS (
                   SELECT 1 FROM contact_points point
                   JOIN account_memberships membership
                     ON membership.account_id = point.channel_account_id
                    AND membership.user_id = $2
                    AND membership.role IN ('owner', 'manager')
                   WHERE point.contact_id = contact.id
                     AND {sql_khong_phai_diem_phong_thu("point")}
               )) AS can_view_pii
        FROM contacts contact
        LEFT JOIN nguoi_dung chu ON chu.id = contact.owner_user_id
        WHERE contact.id = $1
          AND contact.status <> 'deleted'
          -- Mở thẳng id một nhóm cũng 404: Customer 360 của một
          -- NHÓM là hồ sơ khách không có người thật nào đứng sau.
          AND {sql_khong_phai_nhom("contact")}
          AND {sql_khong_phai_khach_phong_thu("contact")}
          AND EXISTS (
              SELECT 1 FROM contact_points point
              LEFT JOIN account_memberships membership
                ON membership.account_id = point.channel_account_id
               AND membership.user_id = $2
              WHERE point.contact_id = contact.id
                AND {sql_khong_phai_diem_phong_thu("point")}
                AND ($3 OR membership.user_id IS NOT NULL)
          )
        """,
        contact_id,
        user_id,
        is_admin,
    )
    return contact


async def _diem_lien_lac_thay_duoc(
    connection: Any, contact_id: UUID, user_id: UUID, is_admin: bool,
) -> list[Any]:
    """Danh tính theo từng kênh mà người xem là thành viên."""
    points = await connection.fetch(
        f"""
        SELECT point.id, point.channel_account_id, account.channel,
               account.display_name AS account_name,
               point.external_user_id, point.handle,
               cv_n.nen_tang AS nen_tang,
               cv_n.channel AS conv_channel,
               COALESCE(
                   NULLIF(point.metadata->>'display_name', ''),
                   NULLIF(point.metadata->>'name', ''),
                   NULLIF(point.metadata->>'customer_name', ''),
                   NULLIF(cv_n.customer_name, ''),
                   NULLIF(point.handle, '')
               ) AS platform_name,
               point.verified_fields, point.metadata,
               point.first_seen, point.last_seen
        FROM contact_points point
        JOIN channel_accounts account ON account.id = point.channel_account_id
        LEFT JOIN LATERAL (
            SELECT cv_l.customer_name, cv_l.nen_tang, cv_l.channel
            FROM conversations cv_l
            WHERE cv_l.contact_point_id = point.id
              AND {sql_khong_phai_hoi_thoai_phong_thu("cv_l")}
            ORDER BY cv_l.updated_at DESC
            LIMIT 1
        ) cv_n ON TRUE
        LEFT JOIN account_memberships membership
          ON membership.account_id = point.channel_account_id
         AND membership.user_id = $2
        WHERE point.contact_id = $1
          AND {sql_khong_phai_diem_phong_thu("point")}
          AND ($3 OR membership.user_id IS NOT NULL)
        ORDER BY point.last_seen DESC
        """,
        contact_id,
        user_id,
        is_admin,
    )
    return points


async def _hoi_thoai_thay_duoc(
    connection: Any, contact_id: UUID, user_id: UUID, is_admin: bool,
) -> list[Any]:
    """Hội thoại của khách trong các kênh người xem là thành viên."""
    conversations = await connection.fetch(
        f"""
        SELECT conversation.id, conversation.account_id,
               conversation.status, conversation.mode, conversation.state,
               conversation.outcome, conversation.thread_type,
               conversation.assigned_to,
               COALESCE(nv.ho_ten, nv.ten_dang_nhap) AS assigned_to_ten,
               conversation.nen_tang, conversation.channel AS conv_channel,
               conversation.customer_ref,
               conversation.updated_at, account.channel,
               account.display_name AS account_name,
               EXISTS (
                   SELECT 1 FROM messages dm
                   WHERE dm.conversation_id = conversation.id
                     AND dm.delivery_status = 'draft'
               ) AS co_ban_nhap_cho_duyet
        FROM conversations conversation
        JOIN channel_accounts account ON account.id = conversation.account_id
        LEFT JOIN nguoi_dung nv ON nv.id = conversation.assigned_to
        LEFT JOIN account_memberships membership
          ON membership.account_id = conversation.account_id
         AND membership.user_id = $2
        WHERE conversation.contact_id = $1
          AND {sql_khong_phai_hoi_thoai_phong_thu("conversation")}
          AND ($3 OR membership.user_id IS NOT NULL)
        ORDER BY conversation.updated_at DESC
        LIMIT 100
        """,
        contact_id,
        user_id,
        is_admin,
    )
    return conversations


async def _nhan_ghi_chu_dong_y(
    connection: Any, contact_id: UUID, contact: Any,
) -> tuple[list[Any], list[Any], list[Any]]:
    """Nhãn, ghi chú và đồng ý; ghi chú riêng và bằng chứng chỉ ra khi được xem PII."""
    # Nhãn khách từ danh mục (0056), kể cả nhãn đã ngừng — hiện xám.
    # `contact_tags` cũ thôi được đọc: nó là ảnh chụp lúc chuyển đổi.
    nhan = await connection.fetch(
        "SELECT n.id, n.ten, n.mau, n.mo_ta, n.dang_dung, g.gan_luc "
        "FROM khach_gan_nhan g JOIN nhan n ON n.id = g.nhan_id "
        "WHERE g.contact_id = $1 ORDER BY n.thu_tu, lower(n.ten)",
        contact_id,
    )
    notes = await connection.fetch(
        """
        SELECT id, body, visibility, created_by, created_at, updated_at
        FROM contact_notes
        WHERE contact_id = $1
          AND (visibility = 'team' OR $2)
        ORDER BY created_at DESC
        LIMIT 100
        """,
        contact_id,
        bool(contact["can_view_pii"]),
    )
    consents = await connection.fetch(
        """
        SELECT id, account_id, purpose, status, source,
               CASE WHEN $2 THEN evidence ELSE '{}'::jsonb END AS evidence,
               captured_at, updated_at
        FROM contact_consents
        WHERE contact_id = $1
        ORDER BY purpose, account_id NULLS FIRST
        """,
        contact_id,
        bool(contact["can_view_pii"]),
    )
    return nhan, notes, consents


async def _tri_nho_ai(
    points: list[Any], conversations: list[Any], connection: Any,
) -> list[dict[str, Any]]:
    """Trí nhớ AI ghép theo đúng cặp (customer_ref, channel) trong phạm vi kênh."""
    # Trí nhớ AI Agent (`ho_so_khach`): chỉ ghép theo đúng cặp (customer_ref, channel)
    # của các danh tính / hội thoại nằm trong phạm vi account_memberships.
    cap_ref: set[tuple[str, str]] = set()
    for pt in points:
        if pt.get("external_user_id") and pt.get("channel") and str(pt["channel"]).strip().lower() != "phong_thu":
            cap_ref.add((str(pt["external_user_id"]), str(pt["channel"])))
    for cv in conversations:
        if cv.get("customer_ref") and cv.get("channel") and str(cv["channel"]).strip().lower() != "phong_thu":
            cap_ref.add((str(cv["customer_ref"]), str(cv["channel"])))
    ai_memory: list[dict[str, Any]] = []
    if cap_ref:
        refs = [r for r, _ in cap_ref]
        chs = [c for _, c in cap_ref]
        hs_rows = await connection.fetch(
            """
            SELECT h.channel, h.ghi_nho, h.lan_dau, h.lan_cuoi
            FROM ho_so_khach h
            JOIN unnest($1::text[], $2::text[]) AS k(ref, ch)
              ON h.customer_ref = k.ref AND h.channel = k.ch
            WHERE lower(trim(coalesce(h.channel, ''))) <> 'phong_thu'
            ORDER BY h.lan_cuoi DESC
            """,
            refs,
            chs,
        )
        seen_mem: set[str] = set()
        for hs in hs_rows:
            ghi_nho = hs["ghi_nho"] or []
            if isinstance(ghi_nho, str):
                import json as _json
                ghi_nho = _json.loads(ghi_nho)
            for mau in ghi_nho:
                nd = str(mau.get("noi_dung") or "").strip()
                if not nd:
                    continue
                key = nd.lower()
                if key in seen_mem:
                    continue
                seen_mem.add(key)
                nt_mem = xac_dinh_nen_tang(
                    hs["channel"],
                    *(
                        [pt.get("nen_tang") for pt in points if pt.get("external_user_id") and pt.get("channel") == hs["channel"]]
                        + [cv.get("nen_tang") for cv in conversations if cv.get("customer_ref") and cv.get("channel") == hs["channel"]]
                    ),
                )
                ai_memory.append({
                    "noi_dung": nd,
                    "nguon": str(mau.get("nguon") or "agent_ghi"),
                    "luc": mau.get("luc"),
                    "so_lan": int(mau.get("so_lan") or 1),
                    "channel": hs["channel"],
                    "nen_tang_chuan": nt_mem,
                })
        ai_memory.sort(key=lambda m: str(m.get("luc") or ""), reverse=True)
    return ai_memory


async def _don_cua_khach(
    connection: Any, contact_id: UUID, user_id: UUID, is_admin: bool,
) -> list[dict[str, Any]]:
    """Đơn nối qua hội thoại của khách, không ghép theo tên hay SĐT."""
    order_rows = await connection.fetch(
        f"""
        SELECT o.id, o.ma_don, o.created_at, o.tong_tien,
               o.trang_thai, o.trang_thai_giao_hang, o.ma_van_don,
               o.channel, o.conversation_id,
               cv.nen_tang AS cv_nen_tang, cv.channel AS cv_channel,
               cv_acc.channel AS cv_acc_channel,
               r.trang_thai AS van_don_trang_thai_yeucau
        FROM orders o
        JOIN conversations cv ON cv.id = o.conversation_id
        LEFT JOIN channel_accounts cv_acc ON cv_acc.id = cv.account_id
        LEFT JOIN shipping_waybill_requests r ON r.order_id = o.id
        LEFT JOIN account_memberships am
          ON am.account_id = cv.account_id
         AND am.user_id = $2
        WHERE cv.contact_id = $1
          AND {sql_khong_phai_don_phong_thu("o")}
          AND {sql_khong_phai_hoi_thoai_phong_thu("cv")}
          AND ($3 OR am.user_id IS NOT NULL)
        ORDER BY o.created_at DESC
        LIMIT 50
        """,
        contact_id,
        user_id,
        is_admin,
    )
    orders_list = [
        {
            "id": str(r["id"]),
            "ma_don": r["ma_don"],
            "created_at": r["created_at"].isoformat() if r["created_at"] else None,
            "tong_tien": int(r["tong_tien"] or 0),
            "trang_thai": r["trang_thai"],
            "trang_thai_giao_hang": r["trang_thai_giao_hang"],
            "ma_van_don": r["ma_van_don"],
            "van_don_trang_thai_yeucau": r["van_don_trang_thai_yeucau"]
            or ("confirmed" if str(r["ma_van_don"] or "").strip() else "not_sent"),
            "channel": r["channel"],
            "nen_tang_chuan": xac_dinh_nen_tang(
                r["cv_nen_tang"], r["cv_acc_channel"], r["cv_channel"], r["channel"]
            ),
            "conversation_id": str(r["conversation_id"]) if r["conversation_id"] else None,
        }
        for r in order_rows
    ]
    return orders_list


async def _yeu_cau_luu_tru(connection: Any, contact_id: UUID) -> list[dict[str, Any]]:
    """Các yêu cầu lưu trữ/xoá dữ liệu gần đây của khách."""
    rj_rows = await connection.fetch(
        """
        SELECT id, kind, status, dry_run, reason, requested_at, approved_at
        FROM data_retention_jobs
        WHERE contact_id = $1
        ORDER BY requested_at DESC
        LIMIT 20
        """,
        contact_id,
    )
    retention_jobs = [
        {
            "id": str(r["id"]),
            "kind": r["kind"],
            "status": r["status"],
            "dry_run": bool(r["dry_run"]),
            "reason": r["reason"],
            "requested_at": r["requested_at"].isoformat() if r["requested_at"] else None,
            "approved_at": r["approved_at"].isoformat() if r["approved_at"] else None,
        }
        for r in rj_rows
    ]
    return retention_jobs


class PostgresContactRepository:
    def __init__(self, pool_provider: Callable[[], Any] = db.pool):
        self._pool_provider = pool_provider

    async def list_visible(
        self,
        *,
        user_id: UUID,
        is_admin: bool,
        query: str,
        account_id: UUID | None,
        limit: int,
        nguoi: dict[str, Any] | None = None,
        muc: str = pham_vi.MUC_MAC_DINH,
        nhan_id: UUID | None = None,
        nhan_ids: list[UUID] | None = None,
    ) -> list[dict[str, Any]]:
        # Mệnh đề phạm vi đến từ MỘT chỗ duy nhất — xem `agent/security/pham_vi.py`.
        # Viết tay ở đây là bản sao thứ hai của bốn nhánh lọc, và bản sao sẽ
        # lệch mà không nổ.
        ds_nhan: list[UUID] = list(
            dict.fromkeys(([nhan_id] if nhan_id else []) + (nhan_ids or []))
        )
        loc, tham_so_pham_vi = pham_vi.dieu_kien_khach(
            nguoi=nguoi or {"id": user_id, "quyen": frozenset()},
            muc=muc, so_tham_so=6, bi_danh="contact",
        )
        async with self._pool_provider().acquire() as connection:
            rows = await connection.fetch(
                f"""
                SELECT contact.id, contact.display_name, contact.phone,
                       contact.email, contact.profile, contact.status,
                       contact.version, contact.first_seen, contact.last_seen,
                       contact.owner_user_id,
                       chu.ho_ten AS owner_ho_ten,
                       chu.ten_dang_nhap AS owner_ten_dang_nhap,
                       ($2 OR EXISTS (
                           SELECT 1 FROM contact_points pii_point
                           JOIN account_memberships pii_membership
                             ON pii_membership.account_id = pii_point.channel_account_id
                            AND pii_membership.user_id = $1
                            AND pii_membership.role IN ('owner', 'manager')
                           WHERE pii_point.contact_id = contact.id
                             AND {sql_khong_phai_diem_phong_thu("pii_point")}
                       )) AS can_view_pii,
                       (
                           SELECT count(*) FROM contact_points count_point
                           WHERE count_point.contact_id = contact.id
                             AND {sql_khong_phai_diem_phong_thu("count_point")}
                       ) AS contact_point_count,
                       (
                           SELECT count(*) FROM conversations count_conversation
                           WHERE count_conversation.contact_id = contact.id
                             AND {sql_khong_phai_hoi_thoai_phong_thu("count_conversation")}
                       ) AS conversation_count,
                       COALESCE((
                           SELECT array_agg(sub_ch.ch ORDER BY sub_ch.mx DESC)
                           FROM (
                               SELECT {_SQL_NEN_TANG_KH} AS ch,
                                      max(pt_ch.last_seen) AS mx
                               FROM contact_points pt_ch
                               JOIN channel_accounts acc_ch
                                 ON acc_ch.id = pt_ch.channel_account_id
                               LEFT JOIN LATERAL (
                                   SELECT c2.nen_tang, c2.channel
                                   FROM conversations c2
                                   WHERE c2.contact_point_id = pt_ch.id
                                     AND {sql_khong_phai_hoi_thoai_phong_thu("c2")}
                                   ORDER BY c2.updated_at DESC
                                   LIMIT 1
                               ) cv_ch ON TRUE
                               LEFT JOIN account_memberships mem_ch
                                 ON mem_ch.account_id = pt_ch.channel_account_id
                                AND mem_ch.user_id = $1
                               WHERE pt_ch.contact_id = contact.id
                                 AND {sql_khong_phai_diem_phong_thu("pt_ch")}
                                 AND ($2 OR mem_ch.user_id IS NOT NULL)
                               GROUP BY {_SQL_NEN_TANG_KH}
                           ) sub_ch
                       ), ARRAY[]::text[]) AS channels,
                       {nhan_loi.sql_nhan_da_gan("khach_gan_nhan", "contact_id", "contact.id")}
                           AS nhan
                FROM contacts contact
                LEFT JOIN nguoi_dung chu ON chu.id = contact.owner_user_id
                WHERE contact.status <> 'deleted'
                  AND {loc}
                  -- Nhóm Zalo không phải một khách hàng (mục 9.7): không vào
                  -- danh sách, không tìm ra — xem agent/omnichannel/inbox/lien_he_nhom.py.
                  AND {sql_khong_phai_nhom("contact")}
                  AND {sql_khong_phai_khach_phong_thu("contact")}
                  AND (cardinality($6::uuid[]) = 0 OR EXISTS (
                      SELECT 1 FROM khach_gan_nhan loc_nhan
                      WHERE loc_nhan.contact_id = contact.id
                        AND loc_nhan.nhan_id = ANY($6::uuid[])
                  ))
                  AND EXISTS (
                      SELECT 1 FROM contact_points visible_point
                      LEFT JOIN account_memberships visible_membership
                        ON visible_membership.account_id = visible_point.channel_account_id
                       AND visible_membership.user_id = $1
                      WHERE visible_point.contact_id = contact.id
                        AND {sql_khong_phai_diem_phong_thu("visible_point")}
                        AND ($2 OR visible_membership.user_id IS NOT NULL)
                        AND ($4::uuid IS NULL OR visible_point.channel_account_id = $4)
                  )
                  AND (
                      $3 = '' OR {sql_chua("contact.display_name", "$3")}
                      OR (($2 OR EXISTS (
                          SELECT 1 FROM contact_points pii_s_pt
                          JOIN account_memberships pii_s_mem
                            ON pii_s_mem.account_id = pii_s_pt.channel_account_id
                           AND pii_s_mem.user_id = $1
                           AND pii_s_mem.role IN ('owner', 'manager')
                          WHERE pii_s_pt.contact_id = contact.id
                            AND {sql_khong_phai_diem_phong_thu("pii_s_pt")}
                      )) AND (
                          contact.phone LIKE '%' || $3 || '%'
                          OR {sql_chua("contact.email", "$3")}
                      ))
                  )
                ORDER BY contact.last_seen DESC, contact.id DESC
                LIMIT $5
                """,
                user_id,
                is_admin,
                mau_tim(query),
                account_id,
                max(1, min(limit, 100)),
                ds_nhan,
                *tham_so_pham_vi,
            )
        return [dict(row) for row in rows]

    async def get_visible(
        self,
        *,
        contact_id: UUID,
        user_id: UUID,
        is_admin: bool,
        include_orders: bool = False,
        include_retention: bool = False,
    ) -> dict[str, Any] | None:
        async with self._pool_provider().acquire() as connection:
            contact = await _ho_so_thay_duoc(connection, contact_id, user_id, is_admin)
            if contact is None:
                return None
            points = await _diem_lien_lac_thay_duoc(connection, contact_id, user_id, is_admin)
            conversations = await _hoi_thoai_thay_duoc(connection, contact_id, user_id, is_admin)
            nhan, notes, consents = await _nhan_ghi_chu_dong_y(connection, contact_id, contact)
            ai_memory = await _tri_nho_ai(points, conversations, connection)

            # Đơn hàng liên kết trực tiếp qua orders.conversation_id -> conversations.contact_id.
            # Tuyệt đối không ghép theo tên hay SĐT.
            orders_list: list[dict[str, Any]] = []
            if include_orders:
                orders_list = await _don_cua_khach(connection, contact_id, user_id, is_admin)

            retention_jobs: list[dict[str, Any]] = []
            if include_retention:
                retention_jobs = await _yeu_cau_luu_tru(connection, contact_id)

        result = dict(contact)
        result["contact_points"] = [
            {
                **dict(row),
                "nen_tang_chuan": xac_dinh_nen_tang(
                    row.get("nen_tang"), row.get("channel"), row.get("conv_channel")
                ),
            }
            for row in points
        ]
        result["conversations"] = [
            {
                **{k: v for k, v in dict(row).items() if k != "customer_ref"},
                "nen_tang_chuan": xac_dinh_nen_tang(
                    row.get("nen_tang"), row.get("channel"), row.get("conv_channel")
                ),
            }
            for row in conversations
        ]
        result["nhan"] = [
            {**dict(row), "id": str(row["id"]), "mau_chu": nhan_loi.mau_chu(row["mau"])}
            for row in nhan
        ]
        # Hình dạng cũ (`tag`, `created_at`) cho mã đọc `tags` trước 0056.
        result["tags"] = [{"tag": row["ten"], "created_at": row["gan_luc"]} for row in nhan]
        result["notes"] = [dict(row) for row in notes]
        result["consents"] = [dict(row) for row in consents]
        result["ai_memory"] = ai_memory
        result["orders"] = orders_list
        result["can_view_orders"] = bool(include_orders)
        result["retention_jobs"] = retention_jobs
        return result

    async def merge_preview(
        self,
        *,
        source_id: UUID,
        target_id: UUID,
        user_id: UUID,
        is_admin: bool,
    ) -> dict[str, Any] | None:
        async with self._pool_provider().acquire() as connection:
            rows = await connection.fetch(
                f"""
                SELECT contact.id, contact.display_name, contact.status,
                       contact.version,
                       count(point.id) AS point_count,
                       count(point.id) FILTER (
                           WHERE $3 OR membership.user_id IS NOT NULL
                       ) AS visible_count,
                       count(point.id) FILTER (
                           WHERE $3 OR membership.role IN ('owner', 'manager')
                       ) AS manageable_count,
                       (SELECT count(*) FROM conversations conversation
                        WHERE conversation.contact_id = contact.id
                          AND {sql_khong_phai_hoi_thoai_phong_thu("conversation")}) AS conversation_count
                FROM contacts contact
                LEFT JOIN contact_points point
                  ON point.contact_id = contact.id
                 AND {sql_khong_phai_diem_phong_thu("point")}
                -- `$2` là user_id, `$3` là cờ is_admin.
                --
                -- Dòng này từng viết `$3`, tức so một cột uuid với một cờ
                -- boolean. Postgres suy ra $3 là uuid từ phép so ấy, rồi
                -- `WHERE $3 OR ...` ở trên nổ: "argument of OR must be type
                -- boolean, not type uuid".
                --
                -- Nghĩa là `merge/preview` CHƯA BAO GIỜ chạy được. Không ai
                -- biết vì không màn hình nào gọi tới, và test duy nhất của
                -- nó dùng kho GIẢ nên truy vấn thật không hề được chạy.
                LEFT JOIN account_memberships membership
                  ON membership.account_id = point.channel_account_id
                 AND membership.user_id = $2
                WHERE contact.id = ANY($1::uuid[])
                  AND {sql_khong_phai_nhom("contact")}
                  AND {sql_khong_phai_khach_phong_thu("contact")}
                GROUP BY contact.id
                """,
                [source_id, target_id],
                user_id,
                is_admin,
            )
        by_id = {row["id"]: dict(row) for row in rows}
        if source_id not in by_id or target_id not in by_id:
            return None
        source = by_id[source_id]
        target = by_id[target_id]
        if not source["visible_count"] or not target["visible_count"]:
            return None
        can_manage = all(
            int(item["point_count"]) == int(item["manageable_count"])
            for item in (source, target)
        )
        return {"source": source, "target": target, "can_manage": can_manage}

    async def can_manage_merge(
        self,
        *,
        merge_id: UUID,
        user_id: UUID,
        is_admin: bool,
    ) -> bool:
        if is_admin:
            return True
        async with self._pool_provider().acquire() as connection:
            return bool(
                await connection.fetchval(
                    f"""
                    SELECT count(point.id) > 0
                       AND bool_and(membership.role IN ('owner', 'manager'))
                    FROM contact_merges merge_row
                    JOIN contact_points point
                      ON point.contact_id = merge_row.target_contact_id
                    LEFT JOIN account_memberships membership
                      ON membership.account_id = point.channel_account_id
                     AND membership.user_id = $2
                    WHERE merge_row.id = $1 AND merge_row.status = 'active'
                      AND {sql_khong_phai_diem_phong_thu("point")}
                    """,
                    merge_id,
                    user_id,
                )
            )

    async def can_manage_contact(
        self,
        *,
        contact_id: UUID,
        user_id: UUID,
        is_admin: bool,
    ) -> bool:
        async with self._pool_provider().acquire() as connection:
            if is_admin:
                return bool(
                    await connection.fetchval(
                        f"""
                        SELECT 1 FROM contacts contact
                        WHERE contact.id = $1
                          AND contact.status <> 'deleted'
                          AND {sql_khong_phai_nhom("contact")}
                          AND {sql_khong_phai_khach_phong_thu("contact")}
                        """,
                        contact_id,
                    )
                )
            return bool(
                await connection.fetchval(
                    f"""
                    SELECT count(point.id) > 0
                       AND bool_and(membership.role IN ('owner', 'manager'))
                    FROM contacts contact
                    JOIN contact_points point
                      ON point.contact_id = contact.id
                    LEFT JOIN account_memberships membership
                      ON membership.account_id = point.channel_account_id
                     AND membership.user_id = $2
                    WHERE contact.id = $1
                      AND contact.status <> 'deleted'
                      AND {sql_khong_phai_nhom("contact")}
                      AND {sql_khong_phai_khach_phong_thu("contact")}
                      AND {sql_khong_phai_diem_phong_thu("point")}
                    """,
                    contact_id,
                    user_id,
                )
            )

    async def add_tag(
        self, *, contact_id: UUID, tag: str, actor_id: UUID
    ) -> None:
        """
        Đường cũ nhận TÊN nhãn: tra danh mục nhãn khách, KHÔNG tạo mới —
        tự tạo là quay lại đúng mớ "VIP"/"vip " mà danh mục 0056 dọn đi.
        Tên chưa có thì `NhanKhongThay` (route trả 422 chỉ đường).
        """
        async with self._pool_provider().acquire() as connection:
            async with connection.transaction():
                n = await nhan_loi.tim_theo_ten(connection, "khach", tag)
                if n is None:
                    raise nhan_loi.NhanKhongThay(
                        f"Chưa có nhãn khách «{tag}» trong danh mục — tạo ở "
                        "Cấu hình → Quản lý nhãn rồi chọn lại.")
                await nhan_loi.gan_khach(
                    connection, contact_id=contact_id, nhan_id=n["id"],
                    gan_boi=actor_id, actor=str(actor_id))

    async def add_note(
        self,
        *,
        contact_id: UUID,
        body: str,
        visibility: str,
        actor_id: UUID,
    ) -> dict[str, Any]:
        async with self._pool_provider().acquire() as connection:
            async with connection.transaction():
                row = await connection.fetchrow(
                    """
                    INSERT INTO contact_notes (
                        contact_id, body, visibility, created_by
                    ) VALUES ($1,$2,$3,$4)
                    RETURNING id, contact_id, body, visibility, created_by, created_at
                    """,
                    contact_id,
                    body,
                    visibility,
                    actor_id,
                )
                await connection.execute(
                    "INSERT INTO events (kind, actor, ref_id, detail) "
                    "VALUES ('contact.note_added',$1,$2,$3)",
                    str(actor_id),
                    contact_id,
                    {"note_id": str(row["id"]), "visibility": visibility},
                )
        return dict(row)

    async def set_consent(
        self,
        *,
        contact_id: UUID,
        purpose: str,
        status: str,
        source: str,
        account_id: UUID | None,
        evidence: Mapping[str, Any],
        actor_id: UUID,
    ) -> dict[str, Any] | None:
        async with self._pool_provider().acquire() as connection:
            async with connection.transaction():
                row = await connection.fetchrow(
                    """
                    INSERT INTO contact_consents (
                        contact_id, account_id, purpose, status, source,
                        evidence, captured_by
                    )
                    SELECT $1,$2,$3,$4,$5,$6,$7
                    WHERE $2::uuid IS NULL OR EXISTS (
                        SELECT 1 FROM contact_points
                        WHERE contact_id = $1 AND channel_account_id = $2
                    )
                    ON CONFLICT (contact_id, account_id, purpose) DO UPDATE
                    SET status = EXCLUDED.status, source = EXCLUDED.source,
                        evidence = EXCLUDED.evidence,
                        captured_by = EXCLUDED.captured_by,
                        captured_at = now(), updated_at = now()
                    RETURNING id, contact_id, account_id, purpose, status,
                              source, captured_at, updated_at
                    """,
                    contact_id,
                    account_id,
                    purpose,
                    status,
                    source,
                    dict(evidence),
                    actor_id,
                )
                if row is None:
                    return None
                await connection.execute(
                    "INSERT INTO events (kind, actor, ref_id, detail) "
                    "VALUES ('contact.consent_changed',$1,$2,$3)",
                    str(actor_id),
                    contact_id,
                    {
                        "purpose": purpose,
                        "status": status,
                        "account_id": str(account_id) if account_id else None,
                    },
                )
        return dict(row)

    async def request_retention(
        self,
        *,
        contact_id: UUID,
        kind: str,
        reason: str,
        dry_run: bool,
        actor_id: UUID,
    ) -> dict[str, Any]:
        async with self._pool_provider().acquire() as connection:
            async with connection.transaction():
                row = await connection.fetchrow(
                    """
                    INSERT INTO data_retention_jobs (
                        contact_id, kind, requested_by, reason, dry_run
                    ) VALUES ($1,$2,$3,$4,$5)
                    RETURNING id, contact_id, kind, status, dry_run, requested_at
                    """,
                    contact_id,
                    kind,
                    actor_id,
                    reason,
                    dry_run,
                )
                await connection.execute(
                    "INSERT INTO events (kind, actor, ref_id, detail) "
                    "VALUES ('contact.retention_requested',$1,$2,$3)",
                    str(actor_id),
                    row["id"],
                    {"contact_id": str(contact_id), "kind": kind, "dry_run": dry_run},
                )
        return dict(row)


async def _ghi_chu_so_huu(conn, *, contact_id: UUID, chu: UUID | None,
                          actor: dict, ly_do: str) -> None:
    await conn.execute(
        "UPDATE contacts SET owner_user_id = $2, updated_at = now() "
        "WHERE id = $1", contact_id, chu)
    await conn.execute(
        "INSERT INTO contact_owner_history "
        "(contact_id, owner_user_id, actor_id, ly_do) VALUES ($1,$2,$3,$4)",
        contact_id, chu,
        UUID(str(actor["id"])) if actor.get("id") else None, ly_do)


async def _danh_sach_truong() -> list[dict[str, Any]]:
    ds = await db.fetch(
        "SELECT ma, nhan, kieu, goi_y, bat_buoc, lua_chon, hien_danh_sach, "
        "       thu_tu FROM truong_khach ORDER BY thu_tu, ma")
    for d in ds:
        # Codec JSONB đã giải mã; dữ liệu cũ có thể còn là chuỗi JSON.
        if isinstance(d["lua_chon"], str):
            import json
            d["lua_chon"] = json.loads(d["lua_chon"])
    return ds
