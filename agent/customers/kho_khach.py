"""
Truy vấn hồ sơ khách (Customer 360) trong phạm vi tầm nhìn của người xem.

Mệnh đề phạm vi nằm ở đây, không nằm ở route: mọi đường đọc khách dùng chung
một câu, nên không có đường nào quên lọc mà vẫn chạy.
"""
from __future__ import annotations

from collections.abc import AsyncIterator, Callable, Mapping
from contextlib import asynccontextmanager
from typing import Any
from uuid import UUID

from agent import db
from agent.customers import ho_so_khach, khach_hang_360, lien_ket_erp_khach
from agent.customers.nen_khach_hang import mask_email as _mask_email
from agent.customers.nen_khach_hang import mask_phone as _mask_phone
from agent.operations import nhan as nhan_loi
from agent.security import pham_vi
from agent.security.xac_thuc import duoc_phep
from agent.omnichannel.inbox.lien_he_nhom import sql_khong_phai_nhom
from agent.core.nen_tang import (
    sql_khong_phai_diem_phong_thu,
    sql_khong_phai_don_phong_thu,
    sql_khong_phai_hoi_thoai_phong_thu,
    sql_khong_phai_khach_phong_thu,
    xac_dinh_nen_tang,
)


def _co_quyen_xem_erp(user: Mapping[str, Any]) -> bool:
    """Quyền xem liên kết ERPNext của hồ sơ khách hàng (`F-02`: `don.doc` hoặc `khach.sua`)."""
    return duoc_phep(user, "don.doc") or duoc_phep(user, "khach.sua")


def mask_contact_pii(contact: Mapping[str, Any]) -> dict[str, Any]:
    public = dict(contact)
    public.pop("phone_normalized", None)
    public.pop("profile_field_versions", None)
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
                   NULLIF(point.metadata->>'platform_display_name', ''),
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


async def _diem_lien_lac_toi_thieu(
    connection: Any, contact_id: UUID, user_id: UUID, is_admin: bool,
) -> list[Any]:
    """Chỉ đủ để vẽ huy hiệu kênh: không định danh, không tên nền tảng, không metadata."""
    return await connection.fetch(
        f"""
        SELECT point.id, point.channel_account_id, account.channel,
               account.display_name AS account_name,
               point.first_seen, point.last_seen
        FROM contact_points point
        JOIN channel_accounts account ON account.id = point.channel_account_id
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


async def _nhan_cua_khach(connection: Any, contact_id: UUID) -> list[Any]:
    """Nhãn danh mục của khách — hiện ở đầu hồ sơ, không chứa chữ tự do."""
    # Nhãn khách từ danh mục (0056), kể cả nhãn đã ngừng — hiện xám.
    # `contact_tags` cũ thôi được đọc: nó là ảnh chụp lúc chuyển đổi.
    return await connection.fetch(
        "SELECT n.id, n.ten, n.mau, n.mo_ta, n.dang_dung, g.gan_luc "
        "FROM khach_gan_nhan g JOIN nhan n ON n.id = g.nhan_id "
        "WHERE g.contact_id = $1 ORDER BY n.thu_tu, lower(n.ten)",
        contact_id,
    )


async def _dong_y_cua_khach(connection: Any, contact_id: UUID, xem_pii: bool) -> list[Any]:
    """Các lần đồng ý của khách; bằng chứng chỉ ra khi được xem PII."""
    return await connection.fetch(
        """
        SELECT id, account_id, purpose, status, source,
               CASE WHEN $2 THEN evidence ELSE '{}'::jsonb END AS evidence,
               captured_at, updated_at
        FROM contact_consents
        WHERE contact_id = $1
        ORDER BY purpose, account_id NULLS FIRST
        """,
        contact_id,
        xem_pii,
    )


def _nhan_cong_khai(nhan: list[Any]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """(`nhan`, `tags`) — `tags` là hình dạng cũ cho mã đọc trước 0056."""
    return (
        [{**dict(row), "id": str(row["id"]), "mau_chu": nhan_loi.mau_chu(row["mau"])} for row in nhan],
        [{"tag": row["ten"], "created_at": row["gan_luc"]} for row in nhan],
    )


def _ho_so_an_noi_dung(contact: Any, points_min: list[Any], nhan: list[Any]) -> dict[str, Any]:
    """
    Hồ sơ của khách do người KHÁC phụ trách, ở mức `an_noi_dung` (`F-05`).

    Mọi phần mang nội dung trả RỖNG ngay tại đây chứ không để route lọc sau:
    route quên một khoá là khoá ấy lộ, còn ở đây thì bảng con không hề được đọc.
    """
    result = dict(contact)
    result["can_view_pii"] = False
    result["an_noi_dung"] = True
    result["profile"] = {}
    result["contact_points"] = [
        {
            "id": row["id"],
            "channel_account_id": row["channel_account_id"],
            "channel": row["channel"],
            "account_name": row["account_name"],
            "external_user_id": None,
            "handle": None,
            "nen_tang": None,
            "conv_channel": None,
            "platform_name": None,
            "verified_fields": {},
            "metadata": {},
            "first_seen": row["first_seen"],
            "last_seen": row["last_seen"],
            "nen_tang_chuan": xac_dinh_nen_tang(None, row.get("channel"), None),
        }
        for row in points_min
    ]
    result["conversations"] = []
    result["nhan"], result["tags"] = _nhan_cong_khai(nhan)
    result["notes"] = []
    result["addresses"] = []
    result["erp_links"] = []
    result["primary_erp_customer_id"] = None
    result["consents"] = []
    result["ai_memory"] = []
    result["orders"] = []
    result["orders_total"] = 0
    result["can_view_orders"] = False
    result["retention_jobs"] = []
    return result


async def _lien_ket_erp_cua_khach(
    connection: Any, contact_id: UUID, user_id: UUID, *, co_quyen_don_doc: bool, xem_tat_ca_don: bool,
) -> tuple[list[dict[str, Any]], str | None]:
    """Liên kết ERPNext đang hiệu lực và mã khách chính. Cửa hàng không dùng ERPNext thì bảng rỗng → `([], None)`."""
    erp_links = await lien_ket_erp_khach.danh_sach_lien_ket_erp_cua_contact(
        connection,
        contact_id,
        chi_active=True,
        user_id_xem_don=user_id,
        co_quyen_don_doc=co_quyen_don_doc,
        xem_tat_ca_don=xem_tat_ca_don,
    )
    primary = next(
        (lk["erp_customer_id"] for lk in erp_links if lk.get("is_primary")),
        erp_links[0]["erp_customer_id"] if erp_links else None,
    )
    return erp_links, primary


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

    @asynccontextmanager
    async def ket_noi(self) -> AsyncIterator[Any]:
        """
        Cho route mượn một kết nối từ CÙNG pool với kho này.

        Route Customer 360 chỉ chuyển tham số xuống `khach_hang_360` /
        `ho_so_khach`; câu SQL nằm ở đó. Mượn kết nối qua kho (thay vì gọi
        thẳng `db.pool()` trong route) thì test tiêm pool nào, mọi bước của
        cùng một yêu cầu chạy trên đúng pool ấy.
        """
        async with self._pool_provider().acquire() as connection:
            yield connection

    async def list_paginated(
        self,
        *,
        user_id: UUID,
        is_admin: bool,
        query: str = "",
        account_id: UUID | None = None,
        account_ids: list[UUID] | None = None,
        channels: list[str] | None = None,
        owners: list[str] | None = None,
        nhan_id: UUID | None = None,
        nhan_ids: list[UUID] | None = None,
        chi_da_kenh: bool = False,
        limit: int = 50,
        offset: int = 0,
        nguoi: dict[str, Any] | None = None,
        muc: str = pham_vi.MUC_MAC_DINH,
        tinh_kpi: bool = True,
    ) -> dict[str, Any]:
        # Mệnh đề phạm vi đến từ MỘT chỗ duy nhất — xem `agent/security/pham_vi.py`;
        # câu truy vấn nằm ở `khach_hang_360.truy_van_danh_sach_khach_hang`.
        nguoi_ctx = nguoi or {
            "id": user_id,
            "quyen": frozenset({"khach.xem_tat_ca"} if is_admin else ()),
        }
        async with self._pool_provider().acquire() as connection:
            return await khach_hang_360.truy_van_danh_sach_khach_hang(
                connection,
                user_id=user_id,
                is_admin=is_admin,
                nguoi=nguoi_ctx,
                muc=muc,
                query=query,
                account_id=account_id,
                account_ids=account_ids,
                channels=channels,
                owners=owners,
                nhan_id=nhan_id,
                nhan_ids=nhan_ids,
                chi_da_kenh=chi_da_kenh,
                limit=limit,
                offset=offset,
                tinh_kpi=tinh_kpi,
                co_quyen_xem_erp=_co_quyen_xem_erp(nguoi_ctx),
            )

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
        offset: int = 0,
        account_ids: list[UUID] | None = None,
        channels: list[str] | None = None,
        owners: list[str] | None = None,
        chi_da_kenh: bool = False,
    ) -> list[dict[str, Any]]:
        kq = await self.list_paginated(
            user_id=user_id,
            is_admin=is_admin,
            query=query,
            account_id=account_id,
            account_ids=account_ids,
            channels=channels,
            owners=owners,
            nhan_id=nhan_id,
            nhan_ids=nhan_ids,
            chi_da_kenh=chi_da_kenh,
            limit=max(1, min(int(limit), 200)),
            offset=max(0, int(offset)),
            nguoi=nguoi,
            muc=muc,
            tinh_kpi=False,
        )
        return list(kq["items"])

    async def get_access_context(
        self,
        *,
        contact_id: UUID,
        user_id: UUID,
        is_admin: bool,
    ) -> dict[str, Any] | None:
        """Chỉ kiểm tra dòng `contacts` + phạm vi kênh + `can_view_pii`, không chạy truy vấn bảng con (`F-05`)."""
        async with self._pool_provider().acquire() as connection:
            row = await _ho_so_thay_duoc(connection, contact_id, user_id, is_admin)
            return dict(row) if row is not None else None

    async def get_visible(
        self,
        *,
        contact_id: UUID,
        user_id: UUID,
        is_admin: bool,
        include_orders: bool = False,
        include_all_orders: bool = False,
        include_erp_links: bool = False,
        include_retention: bool = False,
        muc: str = pham_vi.MUC_MAC_DINH,
        nguoi: Mapping[str, Any] | None = None,
    ) -> dict[str, Any] | None:
        nguoi_ctx = (
            dict(nguoi)
            if nguoi is not None
            else {
                "id": user_id,
                "quyen": frozenset({"khach.xem_tat_ca"} if is_admin else ()),
            }
        )
        async with self._pool_provider().acquire() as connection:
            contact = await _ho_so_thay_duoc(connection, contact_id, user_id, is_admin)
            if contact is None:
                return None
            # F-05: Mức `an` với hồ sơ do nhân viên khác phụ trách -> thoát ngay 404,
            # không truy vấn bất kỳ bảng con nào.
            if (
                muc == "an"
                and not is_admin
                and contact.get("owner_user_id")
                and str(contact["owner_user_id"]) != str(user_id)
            ):
                return None

            xem_nd = pham_vi.duoc_xem_noi_dung(nguoi_ctx, dict(contact), muc=muc)
            # Nhãn danh mục hiển thị ở đầu hồ sơ / danh sách (không chứa PII tự do).
            nhan = await _nhan_cua_khach(connection, contact_id)
            if not xem_nd:
                # F-05: Mức `an_noi_dung` trên khách của người khác -> chỉ lấy badge kênh tối thiểu,
                # KHÔNG truy vấn conversations, notes, addresses, erp_links, consents, AI memory, orders, retention.
                points_min = await _diem_lien_lac_toi_thieu(connection, contact_id, user_id, is_admin)
                return _ho_so_an_noi_dung(contact, points_min, nhan)

            return await self._chi_tiet_day_du(
                connection, contact, nhan,
                contact_id=contact_id, user_id=user_id, is_admin=is_admin,
                include_orders=include_orders, include_all_orders=include_all_orders,
                include_erp_links=include_erp_links, include_retention=include_retention,
            )

    async def _chi_tiet_day_du(
        self,
        connection: Any,
        contact: Any,
        nhan: list[Any],
        *,
        contact_id: UUID,
        user_id: UUID,
        is_admin: bool,
        include_orders: bool,
        include_all_orders: bool,
        include_erp_links: bool,
        include_retention: bool,
    ) -> dict[str, Any]:
        """Hồ sơ đầy đủ cho người ĐƯỢC xem nội dung; PII vẫn che theo vai trò trên kênh."""
        xem_pii = bool(contact["can_view_pii"])
        xem_tat_ca_don = bool(is_admin or include_all_orders)
        points = await _diem_lien_lac_thay_duoc(connection, contact_id, user_id, is_admin)
        conversations = await _hoi_thoai_thay_duoc(connection, contact_id, user_id, is_admin)
        notes = await khach_hang_360.liet_ke_ghi_chu_khach(
            connection,
            contact_id=contact_id,
            la_quan_ly_ghi_chu=xem_pii,
            duoc_xem_noi_dung=True,
            can_view_pii=xem_pii,
        )
        addresses = await khach_hang_360.liet_ke_dia_chi_khach(
            connection,
            contact_id=contact_id,
            can_view_pii=xem_pii,
            duoc_xem_noi_dung=True,
        )
        erp_links: list[dict[str, Any]] = []
        primary_erp_customer_id: str | None = None
        if include_erp_links:
            erp_links, primary_erp_customer_id = await _lien_ket_erp_cua_khach(
                connection, contact_id, user_id,
                co_quyen_don_doc=bool(include_orders), xem_tat_ca_don=xem_tat_ca_don,
            )
        ma_truong_pii, ma_truong_an_toan = await khach_hang_360.lay_chinh_sach_truong_pii(connection)
        consents = await _dong_y_cua_khach(connection, contact_id, xem_pii)
        # Trí nhớ AI Agent (`ho_so_khach` — `KH-26`, `CR-KN05.2-12c`): hợp nhất xuyên kênh theo `contact_id`,
        # áp dụng tombstone chống khôi phục mẩu đã xóa và che PII fail-closed khi người xem không có quyền PII.
        ai_memory = await ho_so_khach.liet_ke_ghi_nho_cua_contact(
            connection,
            contact_id=contact_id,
            points=points,
            conversations=conversations,
            can_view_pii=xem_pii,
        )

        # KH-20 & F-02: Đơn hàng dùng chung chính sách phạm vi với WP-CM-08.
        orders_list: list[dict[str, Any]] = []
        orders_total = 0
        if include_orders:
            orders_res = await khach_hang_360.truy_van_lich_su_don_khach(
                connection,
                contact_id=contact_id,
                user_id=user_id,
                xem_tat_ca_don=xem_tat_ca_don,
                limit=50,
                offset=0,
            )
            orders_list = list(orders_res["items"])
            orders_total = int(orders_res["total"])

        retention_jobs: list[dict[str, Any]] = []
        if include_retention:
            retention_jobs = await _yeu_cau_luu_tru(connection, contact_id)

        result = dict(contact)
        result["profile"] = khach_hang_360.loc_profile_cong_khai(
            result.get("profile"),
            can_view_pii=xem_pii,
            duoc_xem_noi_dung=True,
            co_quyen_xem_erp=include_erp_links,
            ma_truong_pii=ma_truong_pii,
            ma_truong_an_toan=ma_truong_an_toan,
        )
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
        result["nhan"], result["tags"] = _nhan_cong_khai(nhan)
        result["notes"] = notes
        result["addresses"] = addresses
        result["erp_links"] = erp_links
        result["primary_erp_customer_id"] = primary_erp_customer_id
        result["consents"] = [dict(row) for row in consents]
        result["ai_memory"] = ai_memory
        result["orders"] = orders_list
        result["orders_total"] = orders_total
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
                          AND {sql_khong_phai_hoi_thoai_phong_thu("conversation")}) AS conversation_count,
                       CASE WHEN to_regclass('public.contact_addresses') IS NULL THEN 0 ELSE (
                           SELECT count(*) FROM contact_addresses ca_cnt
                           WHERE ca_cnt.contact_id = contact.id
                       ) END AS address_count,
                       (SELECT count(*) FROM contact_notes cn_cnt
                        WHERE cn_cnt.contact_id = contact.id) AS note_count,
                       (SELECT count(*) FROM orders o_cnt
                        WHERE (
                            o_cnt.contact_id = contact.id
                            OR EXISTS (
                                SELECT 1 FROM conversations cv_o
                                WHERE cv_o.id = o_cnt.conversation_id
                                  AND cv_o.contact_id = contact.id
                            )
                        )
                          AND {sql_khong_phai_don_phong_thu("o_cnt")}) AS order_count,
                       CASE WHEN to_regclass('public.contact_erp_links') IS NULL THEN 0 ELSE (
                           SELECT count(*) FROM contact_erp_links el_cnt
                           WHERE el_cnt.contact_id = contact.id AND el_cnt.status = 'active'
                       ) END AS erp_link_count,
                       CASE WHEN EXISTS (
                           SELECT 1 FROM information_schema.columns
                           WHERE table_name = 'ho_so_khach' AND column_name = 'contact_id'
                       ) THEN (
                           SELECT COALESCE(sum(jsonb_array_length(h_cnt.ghi_nho)), 0)
                           FROM ho_so_khach h_cnt
                           WHERE h_cnt.contact_id = contact.id
                             AND lower(btrim(COALESCE(h_cnt.channel, ''))) <> 'phong_thu'
                             AND jsonb_typeof(h_cnt.ghi_nho) = 'array'
                       ) ELSE 0 END AS ai_memory_count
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
        # `COALESCE(…, FALSE)` trong hai câu dưới đây không phải trang trí: kênh mình
        # không thuộc cho `membership.role` là NULL và `bool_and` bỏ qua NULL — xem
        # `du_lieu_ca_nhan.SQL_DU_QUYEN_QUAN_LY_MOI_KENH`.
        async with self._pool_provider().acquire() as connection:
            return bool(
                await connection.fetchval(
                    f"""
                    SELECT count(point.id) > 0
                       AND bool_and(COALESCE(membership.role IN ('owner', 'manager'), FALSE))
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
                       AND bool_and(COALESCE(membership.role IN ('owner', 'manager'), FALSE))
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
                await db.log_event(
                    "contact.consent_changed",
                    actor=str(actor_id),
                    ref_id=contact_id,
                    conn=connection,
                    purpose=purpose,
                    status=status,
                    account_id=str(account_id) if account_id else None,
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
                await db.log_event(
                    "contact.retention_requested",
                    actor=str(actor_id),
                    ref_id=row["id"],
                    conn=connection,
                    contact_id=str(contact_id),
                    # Tham số vị trí đầu của `db.log_event` cũng tên `kind`, nên
                    # truyền loại yêu cầu lưu trữ bằng `job_kind` để tránh TypeError.
                    job_kind=kind,
                    dry_run=dry_run,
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
    cot_co = {
        str(r["column_name"])
        for r in await db.fetch(
            "SELECT column_name FROM information_schema.columns "
            "WHERE table_name = 'truong_khach' "
            "  AND column_name IN ('la_du_lieu_ca_nhan', 'da_phan_loai_pii')"
        )
    }
    sql_pii = (
        "COALESCE(la_du_lieu_ca_nhan, FALSE) AS la_du_lieu_ca_nhan"
        if "la_du_lieu_ca_nhan" in cot_co
        else "FALSE AS la_du_lieu_ca_nhan"
    )
    sql_da_pl = (
        "COALESCE(da_phan_loai_pii, FALSE) AS da_phan_loai_pii"
        if "da_phan_loai_pii" in cot_co
        else "FALSE AS da_phan_loai_pii"
    )
    ds = await db.fetch(
        f"SELECT ma, nhan, kieu, goi_y, bat_buoc, lua_chon, hien_danh_sach, "
        f"       thu_tu, {sql_pii}, {sql_da_pl} FROM truong_khach ORDER BY thu_tu, ma")
    for d in ds:
        # Codec JSONB đã giải mã; dữ liệu cũ có thể còn là chuỗi JSON.
        if isinstance(d["lua_chon"], str):
            import json
            d["lua_chon"] = json.loads(d["lua_chon"])
    return ds
