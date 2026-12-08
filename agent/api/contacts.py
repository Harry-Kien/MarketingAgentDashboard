"""API Customer 360: account-scoped, PII theo role và merge có preview."""
from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any
from uuid import UUID

import asyncpg
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from agent import db
from agent.omnichannel.identity import (
    ContactConflict,
    ContactNotFound,
    IdentityError,
    IdentityService,
    InvalidMerge,
    PostgresIdentityRepository,
)

from agent.commerce.service import nguoi_co_quyen_xem_tat_ca_don
from agent.core import ho_so_khach, khach_hang_360, lien_ket_erp_khach, pham_vi, truong_khach
from agent.core import nhan as nhan_loi
from agent.core.lien_he_nhom import sql_khong_phai_nhom
from agent.core.xac_thuc import duoc_phep
from agent.core.nen_tang import (
    sql_khong_phai_diem_phong_thu,
    sql_khong_phai_don_phong_thu,
    sql_khong_phai_hoi_thoai_phong_thu,
    sql_khong_phai_khach_phong_thu,
    xac_dinh_nen_tang,
)

from .routes import can_quyen


router = APIRouter(prefix="/api/contacts", tags=["customer-360"])


_mask_phone = khach_hang_360.mask_phone
_mask_email = khach_hang_360.mask_email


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


def _raise_khach_hang(exc: khach_hang_360.LoiNghiepVuKhachHang) -> None:
    raise HTTPException(status_code=exc.http_status, detail=exc.thong_bao) from exc


class MergeContactsIn(BaseModel):
    source_id: UUID
    target_id: UUID
    reason: str = Field(min_length=3, max_length=500)
    expected_source_version: int = Field(ge=1)
    expected_target_version: int = Field(ge=1)


class UnmergeContactIn(BaseModel):
    reason: str = Field(min_length=3, max_length=500)


class ContactTagIn(BaseModel):
    tag: str = Field(min_length=1, max_length=80)


class ContactNoteIn(BaseModel):
    body: str = Field(min_length=1, max_length=5000)
    visibility: str = Field(default="team", pattern="^(team|manager)$")


class ContactNoteUpdateIn(BaseModel):
    body: str | None = Field(default=None, min_length=1, max_length=5000)
    visibility: str | None = Field(default=None, pattern="^(team|manager)$")


class ContactProfileUpdateIn(BaseModel):
    display_name: str = Field(min_length=1, max_length=160)
    phone: str | None = Field(default=None, max_length=40)
    email: str | None = Field(default=None, max_length=254)
    expected_version: int = Field(ge=1)


class ContactAddressIn(BaseModel):
    label: str = Field(default="Nhà riêng", min_length=1, max_length=80)
    receiver_name: str = Field(min_length=1, max_length=160)
    receiver_phone: str = Field(min_length=3, max_length=40)
    province_name: str = Field(min_length=1, max_length=120)
    ward_name: str = Field(min_length=1, max_length=120)
    district_name: str | None = Field(default=None, max_length=120)
    street_address: str = Field(min_length=1, max_length=300)
    is_default: bool = False


class ContactAddressUpdateIn(BaseModel):
    label: str | None = Field(default=None, min_length=1, max_length=80)
    receiver_name: str | None = Field(default=None, min_length=1, max_length=160)
    receiver_phone: str | None = Field(default=None, min_length=3, max_length=40)
    province_name: str | None = Field(default=None, min_length=1, max_length=120)
    ward_name: str | None = Field(default=None, min_length=1, max_length=120)
    district_name: str | None = Field(default=None, max_length=120)
    street_address: str | None = Field(default=None, min_length=1, max_length=300)
    is_default: bool | None = None
    expected_version: int | None = Field(default=None, ge=1)


class ContactConsentIn(BaseModel):
    status: str = Field(pattern="^(granted|denied|withdrawn)$")
    source: str = Field(min_length=2, max_length=300)
    account_id: UUID | None = None
    evidence: dict[str, Any] = Field(default_factory=dict)


class RetentionRequestIn(BaseModel):
    kind: str = Field(pattern="^(export|delete|retention)$")
    reason: str = Field(min_length=3, max_length=500)
    dry_run: bool = True


class ContactAiMemoryUpdateIn(BaseModel):
    noi_dung: str = Field(min_length=1, max_length=500)


class PostgresContactRepository:
    def __init__(self, pool_provider: Callable[[], Any] = db.pool):
        self._pool_provider = pool_provider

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

    async def _fetch_contact_row(
        self,
        connection: Any,
        *,
        contact_id: UUID,
        user_id: UUID,
        is_admin: bool,
    ) -> Any:
        return await connection.fetchrow(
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

    async def get_access_context(
        self,
        *,
        contact_id: UUID,
        user_id: UUID,
        is_admin: bool,
    ) -> dict[str, Any] | None:
        """Chỉ kiểm tra dòng `contacts` + phạm vi kênh + `can_view_pii`, không chạy truy vấn bảng con (`F-05`)."""
        async with self._pool_provider().acquire() as connection:
            row = await self._fetch_contact_row(
                connection,
                contact_id=contact_id,
                user_id=user_id,
                is_admin=is_admin,
            )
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
            contact = await self._fetch_contact_row(
                connection,
                contact_id=contact_id,
                user_id=user_id,
                is_admin=is_admin,
            )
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
            can_view_pii_eff = bool(contact["can_view_pii"]) and xem_nd

            # Nhãn danh mục hiển thị ở đầu hồ sơ / danh sách (không chứa PII tự do).
            nhan = await connection.fetch(
                "SELECT n.id, n.ten, n.mau, n.mo_ta, n.dang_dung, g.gan_luc "
                "FROM khach_gan_nhan g JOIN nhan n ON n.id = g.nhan_id "
                "WHERE g.contact_id = $1 ORDER BY n.thu_tu, lower(n.ten)",
                contact_id,
            )

            if not xem_nd:
                # F-05: Mức `an_noi_dung` trên khách của người khác -> chỉ lấy badge kênh tối thiểu,
                # KHÔNG truy vấn conversations, notes, addresses, erp_links, consents, AI memory, orders, retention.
                points_min = await connection.fetch(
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
                result["nhan"] = [
                    {**dict(row), "id": str(row["id"]), "mau_chu": nhan_loi.mau_chu(row["mau"])}
                    for row in nhan
                ]
                result["tags"] = [{"tag": row["ten"], "created_at": row["gan_luc"]} for row in nhan]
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
            notes = await khach_hang_360.liet_ke_ghi_chu_khach(
                connection,
                contact_id=contact_id,
                la_quan_ly_ghi_chu=can_view_pii_eff,
                duoc_xem_noi_dung=True,
                can_view_pii=can_view_pii_eff,
            )
            addresses = await khach_hang_360.liet_ke_dia_chi_khach(
                connection,
                contact_id=contact_id,
                can_view_pii=can_view_pii_eff,
                duoc_xem_noi_dung=True,
            )
            erp_links: list[dict[str, Any]] = []
            primary_erp_customer_id: str | None = None
            if include_erp_links:
                erp_links = await lien_ket_erp_khach.danh_sach_lien_ket_erp_cua_contact(
                    connection,
                    contact_id,
                    chi_active=True,
                    user_id_xem_don=user_id,
                    co_quyen_don_doc=bool(include_orders),
                    xem_tat_ca_don=bool(is_admin or include_all_orders),
                )
                primary_erp_customer_id = next(
                    (lk["erp_customer_id"] for lk in erp_links if lk.get("is_primary")),
                    erp_links[0]["erp_customer_id"] if erp_links else None,
                )
            ma_truong_pii, ma_truong_an_toan = await khach_hang_360.lay_chinh_sach_truong_pii(
                connection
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
                can_view_pii_eff,
            )
            # Trí nhớ AI Agent (`ho_so_khach` — `KH-26`, `CR-KN05.2-12c`): hợp nhất xuyên kênh theo `contact_id`,
            # áp dụng tombstone chống khôi phục mẩu đã xóa và che PII fail-closed khi người xem không có quyền PII.
            ai_memory = await ho_so_khach.liet_ke_ghi_nho_cua_contact(
                connection,
                contact_id=contact_id,
                points=points,
                conversations=conversations,
                can_view_pii=can_view_pii_eff,
            )

            # KH-20 & F-02: Đơn hàng dùng chung chính sách phạm vi với WP-CM-08.
            orders_list: list[dict[str, Any]] = []
            orders_total = 0
            if include_orders:
                orders_res = await khach_hang_360.truy_van_lich_su_don_khach(
                    connection,
                    contact_id=contact_id,
                    user_id=user_id,
                    xem_tat_ca_don=bool(is_admin or include_all_orders),
                    limit=50,
                    offset=0,
                )
                orders_list = list(orders_res["items"])
                orders_total = int(orders_res["total"])

            retention_jobs: list[dict[str, Any]] = []
            if include_retention:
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

        result = dict(contact)
        result["profile"] = khach_hang_360.loc_profile_cong_khai(
            result.get("profile"),
            can_view_pii=can_view_pii_eff,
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
        result["nhan"] = [
            {**dict(row), "id": str(row["id"]), "mau_chu": nhan_loi.mau_chu(row["mau"])}
            for row in nhan
        ]
        # Hình dạng cũ (`tag`, `created_at`) cho mã đọc `tags` trước 0056.
        result["tags"] = [{"tag": row["ten"], "created_at": row["gan_luc"]} for row in nhan]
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


def get_contact_repository() -> PostgresContactRepository:
    return PostgresContactRepository()


def get_identity_service() -> IdentityService:
    return IdentityService(PostgresIdentityRepository())


async def get_muc_tam_nhin() -> str:
    """
    Mức tầm nhìn đang đặt, dưới dạng dependency.

    Gọi thẳng `pham_vi.doc_muc()` trong thân endpoint cũng chạy được, nhưng
    khi ấy mọi test dùng kho giả đều phải dựng một CSDL thật chỉ để đọc một
    thiết lập — và cách rẻ hơn mà người ta sẽ chọn là cho `doc_muc()` nuốt
    lỗi "chưa có pool" rồi trả mặc định. Nuốt lỗi ở đó là biến "CSDL chưa
    sẵn sàng" thành "mọi người thấy mọi khách", im lặng.

    Là dependency thì test ghi đè một dòng, và mã thật vẫn nổ khi mất CSDL.
    """
    return await pham_vi.doc_muc()


def _scope(user: Mapping[str, Any]) -> tuple[UUID, bool]:
    """
    (id người dùng, có thấy khách của MỌI kênh không).

    Cờ thứ hai đi thẳng vào mệnh đề WHERE của `list_visible` và quyết định
    cả ba việc: thấy khách ngoài kênh mình là thành viên, thấy PII, và tìm
    được theo số điện thoại.

    `khach.xem_tat_ca` KHÔNG nằm trong tập vai trò `Nhân viên` nạp sẵn, nên
    ngữ nghĩa lọc giữ nguyên hệt trước bản này. Gộp nó vào `khach.doc` là
    mở toàn bộ danh bạ cho mọi nhân viên — không có gì hỏng để ai nhận ra.
    """
    return UUID(str(user["id"])), duoc_phep(user, "khach.xem_tat_ca")


async def _chan_neu_khong_thay(
    repository: PostgresContactRepository,
    contact_id: UUID,
    user: dict,
    *,
    muc: str = "tat",
    doi_quyen_sua: bool = False,
) -> dict[str, Any]:
    """
    Chốt phạm vi kênh (`account_memberships`) và tầm nhìn phụ trách (`muc`) cho Customer 360.

    - Ngoài phạm vi kênh hoặc ở mức `an` với khách của người khác -> 404 (không tiết lộ sự tồn tại).
    - Khi `doi_quyen_sua=True` ở mức `an_noi_dung` / `chi_doc` với khách do nhân viên khác phụ trách -> 403.
    """
    user_id, is_admin = _scope(user)
    if is_admin:
        if hasattr(repository, "_pool_provider"):
            async with repository._pool_provider().acquire() as conn:
                await _khach_ton_tai(conn, contact_id)
        return {"id": contact_id, "can_view_pii": True, "owner_user_id": None}
    if isinstance(repository, PostgresContactRepository):
        contact = await repository.get_access_context(
            contact_id=contact_id, user_id=user_id, is_admin=False
        )
    else:
        contact = await repository.get_visible(
            contact_id=contact_id, user_id=user_id, is_admin=False
        )
    if contact is None:
        raise HTTPException(404, "Không tìm thấy contact")
    if (
        muc == "an"
        and contact.get("owner_user_id")
        and str(contact["owner_user_id"]) != str(user_id)
    ):
        raise HTTPException(404, "Không tìm thấy contact")
    if doi_quyen_sua and not pham_vi.duoc_tra_loi(user, contact, muc=muc):
        raise HTTPException(
            403,
            "Khách đang do nhân viên khác phụ trách — bạn không có quyền chỉnh sửa hồ sơ này.",
        )
    return contact


def _raise_identity(exc: IdentityError) -> None:
    if isinstance(exc, ContactNotFound):
        raise HTTPException(404, str(exc)) from exc
    if isinstance(exc, ContactConflict):
        raise HTTPException(409, str(exc)) from exc
    if isinstance(exc, InvalidMerge):
        raise HTTPException(422, str(exc)) from exc
    raise exc


def _chuan_hoa_dong_danh_sach_cong_khai(
    row: Mapping[str, Any],
    *,
    user: dict[str, Any],
    muc: str,
) -> dict[str, Any]:
    # Hai cờ đi KÈM từng khách, không phải một cờ chung cho cả danh sách:
    # cùng một màn hình có thể vừa có khách của mình (trả lời được) vừa
    # có khách của người khác (không). Một cờ chung thì hoặc khoá nhầm,
    # hoặc mở nhầm.
    cong_khai = mask_contact_pii(row)
    cong_khai["duoc_tra_loi"] = pham_vi.duoc_tra_loi(user, dict(row), muc=muc)
    if not _co_quyen_xem_erp(user):
        cong_khai["primary_erp_customer_id"] = None
        cong_khai["erp_link_count"] = 0
        if isinstance(cong_khai.get("profile"), dict) and "erp_customer_id" in cong_khai["profile"]:
            cong_khai["profile"] = {
                k: v for k, v in cong_khai["profile"].items() if k != "erp_customer_id"
            }
    if not pham_vi.duoc_xem_noi_dung(user, dict(row), muc=muc):
        cong_khai["phone"] = _mask_phone(cong_khai.get("phone"))
        cong_khai["email"] = _mask_email(cong_khai.get("email"))
        cong_khai["profile"] = {}
        cong_khai["primary_erp_customer_id"] = None
        cong_khai["erp_link_count"] = 0
        cong_khai["pii_masked"] = True
        cong_khai["an_noi_dung"] = True
    return cong_khai


@router.get("")
async def list_contacts(
    q: str = Query("", max_length=120),
    account_id: UUID | None = None,
    account_ids: list[UUID] = Query(default=[]),
    channels: list[str] = Query(default=[]),
    owners: list[str] = Query(default=[]),
    chi_da_kenh: bool = False,
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    nhan_id: UUID | None = None,
    nhan_ids: list[UUID] = Query(default=[]),
    user: dict = Depends(can_quyen("khach.doc")),
    repository: PostgresContactRepository = Depends(get_contact_repository),
    muc: str = Depends(get_muc_tam_nhin),
) -> list[dict[str, Any]]:
    user_id, is_admin = _scope(user)
    extra_kw: dict[str, Any] = {}
    if offset:
        extra_kw["offset"] = offset
    if account_ids:
        extra_kw["account_ids"] = account_ids
    if channels:
        extra_kw["channels"] = channels
    if owners:
        extra_kw["owners"] = owners
    if chi_da_kenh:
        extra_kw["chi_da_kenh"] = chi_da_kenh
    try:
        rows = await repository.list_visible(
            user_id=user_id,
            is_admin=is_admin,
            query=q.strip(),
            account_id=account_id,
            limit=limit,
            nguoi=user,
            muc=muc,
            nhan_id=nhan_id,
            nhan_ids=nhan_ids or None,
            **extra_kw,
        )
    except khach_hang_360.LoiNghiepVuKhachHang as exc:
        _raise_khach_hang(exc)
    return [_chuan_hoa_dong_danh_sach_cong_khai(row, user=user, muc=muc) for row in rows]


@router.get("/bang")
async def list_contacts_bang(
    q: str = Query("", max_length=120),
    account_id: UUID | None = None,
    account_ids: list[UUID] = Query(default=[]),
    channels: list[str] = Query(default=[]),
    owners: list[str] = Query(default=[]),
    chi_da_kenh: bool = False,
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    nhan_id: UUID | None = None,
    nhan_ids: list[UUID] = Query(default=[]),
    user: dict = Depends(can_quyen("khach.doc")),
    repository: PostgresContactRepository = Depends(get_contact_repository),
    muc: str = Depends(get_muc_tam_nhin),
) -> dict[str, Any]:
    """Danh sách khách hàng phân trang server-side kèm tổng số bản ghi và 4 thẻ KPI (`KH-01`, `KH-02`)."""
    user_id, is_admin = _scope(user)
    try:
        kq = await repository.list_paginated(
            user_id=user_id,
            is_admin=is_admin,
            query=q.strip(),
            account_id=account_id,
            account_ids=account_ids or None,
            channels=channels or None,
            owners=owners or None,
            chi_da_kenh=chi_da_kenh,
            limit=limit,
            offset=offset,
            nguoi=user,
            muc=muc,
            nhan_id=nhan_id,
            nhan_ids=nhan_ids or None,
            tinh_kpi=True,
        )
    except khach_hang_360.LoiNghiepVuKhachHang as exc:
        _raise_khach_hang(exc)
    return {
        "items": [_chuan_hoa_dong_danh_sach_cong_khai(row, user=user, muc=muc) for row in kq["items"]],
        "total": int(kq["total"]),
        "limit": int(kq["limit"]),
        "offset": int(kq["offset"]),
        "has_more": bool(kq["has_more"]),
        "kpi": dict(kq["kpi"]),
        "kenh_co": list(kq.get("kenh_co") or []),
    }


@router.get("/merge/preview")
async def preview_contact_merge(
    source_id: UUID,
    target_id: UUID,
    user: dict = Depends(can_quyen("khach.gop")),
    repository: PostgresContactRepository = Depends(get_contact_repository),
) -> dict[str, Any]:
    user_id, is_admin = _scope(user)
    preview = await repository.merge_preview(
        source_id=source_id,
        target_id=target_id,
        user_id=user_id,
        is_admin=is_admin,
    )
    if preview is None:
        raise HTTPException(404, "Không tìm thấy đủ hai contact trong phạm vi quyền")
    return preview


@router.get("/{contact_id}")
async def contact_detail(
    contact_id: UUID,
    user: dict = Depends(can_quyen("khach.doc")),
    repository: PostgresContactRepository = Depends(get_contact_repository),
    muc: str = Depends(get_muc_tam_nhin),
) -> dict[str, Any]:
    user_id, is_admin = _scope(user)
    co_erp = _co_quyen_xem_erp(user)
    kw: dict[str, Any] = {
        "contact_id": contact_id,
        "user_id": user_id,
        "is_admin": is_admin,
    }
    if isinstance(repository, PostgresContactRepository):
        kw["include_orders"] = duoc_phep(user, "don.doc")
        kw["include_all_orders"] = nguoi_co_quyen_xem_tat_ca_don(user)
        kw["include_erp_links"] = co_erp
        kw["include_retention"] = duoc_phep(user, "khach.xoa") or duoc_phep(user, "khach.pii")
        kw["muc"] = muc
        kw["nguoi"] = user
    contact = await repository.get_visible(**kw)
    if contact is None:
        raise HTTPException(404, "Không tìm thấy contact")
    if muc == "an" and not is_admin and contact.get("owner_user_id") and str(contact["owner_user_id"]) != str(user_id):
        raise HTTPException(404, "Không tìm thấy contact")
    cong_khai = mask_contact_pii(contact)
    if not co_erp:
        cong_khai["erp_links"] = []
        cong_khai["primary_erp_customer_id"] = None
        if isinstance(cong_khai.get("profile"), dict) and "erp_customer_id" in cong_khai["profile"]:
            cong_khai["profile"] = {
                k: v for k, v in cong_khai["profile"].items() if k != "erp_customer_id"
            }
    if not pham_vi.duoc_xem_noi_dung(user, contact, muc=muc):
        cong_khai["phone"] = _mask_phone(cong_khai.get("phone"))
        cong_khai["email"] = _mask_email(cong_khai.get("email"))
        cong_khai["profile"] = {}
        cong_khai["pii_masked"] = True
        cong_khai["an_noi_dung"] = True
        cong_khai["conversations"] = []
        cong_khai["consents"] = []
        cong_khai["retention_jobs"] = []
        cong_khai["ai_memory"] = []
        cong_khai["orders"] = []
        cong_khai["orders_total"] = 0
        cong_khai["can_view_orders"] = False
        cong_khai["notes"] = []
        cong_khai["addresses"] = []
        cong_khai["erp_links"] = []
        cong_khai["primary_erp_customer_id"] = None
    return cong_khai


@router.patch("/{contact_id}")
async def update_contact_profile(
    contact_id: UUID,
    body: ContactProfileUpdateIn,
    user: dict = Depends(can_quyen("khach.sua")),
    repository: PostgresContactRepository = Depends(get_contact_repository),
    muc: str = Depends(get_muc_tam_nhin),
) -> dict[str, Any]:
    """Chỉnh sửa thông tin hồ sơ cơ bản (`display_name`, `phone`, `email`) theo `KH-06`, `QD-01`, `QD-02`."""
    contact_vis = await _chan_neu_khong_thay(
        repository, contact_id, user, muc=muc, doi_quyen_sua=True
    )
    user_id, is_admin = _scope(user)
    can_view_pii = bool(contact_vis.get("can_view_pii")) and pham_vi.duoc_xem_noi_dung(
        user, contact_vis, muc=muc
    )
    fields_set = set(body.model_fields_set)
    async with db.pool().acquire() as conn:
        try:
            return await khach_hang_360.cap_nhat_ho_so_co_ban_khach(
                conn,
                contact_id=contact_id,
                display_name=body.display_name,
                co_gui_phone="phone" in fields_set,
                phone_raw=body.phone,
                co_gui_email="email" in fields_set,
                email_raw=body.email,
                expected_version=body.expected_version,
                can_view_pii=can_view_pii,
                user_id=user_id,
                actor_username=str(user.get("ten_dang_nhap") or str(user_id)),
                is_admin=is_admin,
                nguoi=user,
                muc=muc,
            )
        except khach_hang_360.LoiNghiepVuKhachHang as exc:
            _raise_khach_hang(exc)


@router.get("/{contact_id}/addresses")
async def list_contact_addresses(
    contact_id: UUID,
    user: dict = Depends(can_quyen("khach.doc")),
    repository: PostgresContactRepository = Depends(get_contact_repository),
    muc: str = Depends(get_muc_tam_nhin),
) -> dict[str, Any]:
    contact_vis = await _chan_neu_khong_thay(repository, contact_id, user, muc=muc)
    xem_nd = pham_vi.duoc_xem_noi_dung(user, contact_vis, muc=muc)
    can_view_pii = bool(contact_vis.get("can_view_pii")) and xem_nd
    async with db.pool().acquire() as conn:
        items = await khach_hang_360.liet_ke_dia_chi_khach(
            conn,
            contact_id=contact_id,
            can_view_pii=can_view_pii,
            duoc_xem_noi_dung=xem_nd,
        )
    return {"items": items}


@router.post("/{contact_id}/addresses", status_code=201)
async def create_contact_address(
    contact_id: UUID,
    body: ContactAddressIn,
    user: dict = Depends(can_quyen("khach.sua")),
    repository: PostgresContactRepository = Depends(get_contact_repository),
    muc: str = Depends(get_muc_tam_nhin),
) -> dict[str, Any]:
    contact_vis = await _chan_neu_khong_thay(
        repository, contact_id, user, muc=muc, doi_quyen_sua=True
    )
    user_id, _ = _scope(user)
    can_view_pii = bool(contact_vis.get("can_view_pii")) and pham_vi.duoc_xem_noi_dung(
        user, contact_vis, muc=muc
    )
    async with db.pool().acquire() as conn:
        try:
            return await khach_hang_360.them_dia_chi_khach(
                conn,
                contact_id=contact_id,
                label=body.label,
                receiver_name=body.receiver_name,
                receiver_phone=body.receiver_phone,
                province_name=body.province_name,
                ward_name=body.ward_name,
                district_name=body.district_name,
                street_address=body.street_address,
                is_default=body.is_default,
                actor_id=user_id,
                actor_username=str(user.get("ten_dang_nhap") or str(user_id)),
                can_view_pii=can_view_pii,
            )
        except khach_hang_360.LoiNghiepVuKhachHang as exc:
            _raise_khach_hang(exc)


@router.patch("/{contact_id}/addresses/{address_id}")
async def update_contact_address(
    contact_id: UUID,
    address_id: UUID,
    body: ContactAddressUpdateIn,
    user: dict = Depends(can_quyen("khach.sua")),
    repository: PostgresContactRepository = Depends(get_contact_repository),
    muc: str = Depends(get_muc_tam_nhin),
) -> dict[str, Any]:
    contact_vis = await _chan_neu_khong_thay(
        repository, contact_id, user, muc=muc, doi_quyen_sua=True
    )
    user_id, _ = _scope(user)
    can_view_pii = bool(contact_vis.get("can_view_pii")) and pham_vi.duoc_xem_noi_dung(
        user, contact_vis, muc=muc
    )
    updates = {
        k: getattr(body, k)
        for k in body.model_fields_set
        if k != "expected_version"
    }
    async with db.pool().acquire() as conn:
        try:
            return await khach_hang_360.cap_nhat_dia_chi_khach(
                conn,
                contact_id=contact_id,
                address_id=address_id,
                updates=updates,
                expected_version=body.expected_version,
                actor_id=user_id,
                actor_username=str(user.get("ten_dang_nhap") or str(user_id)),
                can_view_pii=can_view_pii,
            )
        except khach_hang_360.LoiNghiepVuKhachHang as exc:
            _raise_khach_hang(exc)


@router.post("/{contact_id}/addresses/{address_id}/default")
async def set_default_contact_address(
    contact_id: UUID,
    address_id: UUID,
    user: dict = Depends(can_quyen("khach.sua")),
    repository: PostgresContactRepository = Depends(get_contact_repository),
    muc: str = Depends(get_muc_tam_nhin),
) -> dict[str, Any]:
    contact_vis = await _chan_neu_khong_thay(
        repository, contact_id, user, muc=muc, doi_quyen_sua=True
    )
    user_id, _ = _scope(user)
    can_view_pii = bool(contact_vis.get("can_view_pii")) and pham_vi.duoc_xem_noi_dung(
        user, contact_vis, muc=muc
    )
    async with db.pool().acquire() as conn:
        try:
            return await khach_hang_360.dat_dia_chi_mac_dinh_khach(
                conn,
                contact_id=contact_id,
                address_id=address_id,
                actor_id=user_id,
                actor_username=str(user.get("ten_dang_nhap") or str(user_id)),
                can_view_pii=can_view_pii,
            )
        except khach_hang_360.LoiNghiepVuKhachHang as exc:
            _raise_khach_hang(exc)


@router.delete("/{contact_id}/addresses/{address_id}")
async def delete_contact_address(
    contact_id: UUID,
    address_id: UUID,
    user: dict = Depends(can_quyen("khach.sua")),
    repository: PostgresContactRepository = Depends(get_contact_repository),
    muc: str = Depends(get_muc_tam_nhin),
) -> dict[str, Any]:
    contact_vis = await _chan_neu_khong_thay(
        repository, contact_id, user, muc=muc, doi_quyen_sua=True
    )
    user_id, _ = _scope(user)
    can_view_pii = bool(contact_vis.get("can_view_pii")) and pham_vi.duoc_xem_noi_dung(
        user, contact_vis, muc=muc
    )
    async with db.pool().acquire() as conn:
        try:
            return await khach_hang_360.xoa_dia_chi_khach(
                conn,
                contact_id=contact_id,
                address_id=address_id,
                actor_id=user_id,
                actor_username=str(user.get("ten_dang_nhap") or str(user_id)),
                can_view_pii=can_view_pii,
            )
        except khach_hang_360.LoiNghiepVuKhachHang as exc:
            _raise_khach_hang(exc)


@router.get("/{contact_id}/erp-links")
async def list_contact_erp_links(
    contact_id: UUID,
    include_inactive: bool = False,
    user: dict = Depends(can_quyen("khach.doc")),
    repository: PostgresContactRepository = Depends(get_contact_repository),
    muc: str = Depends(get_muc_tam_nhin),
) -> dict[str, Any]:
    contact_vis = await _chan_neu_khong_thay(repository, contact_id, user, muc=muc)
    if not _co_quyen_xem_erp(user):
        raise HTTPException(
            403,
            "Cần quyền xem đơn hàng (don.doc) hoặc chỉnh sửa khách hàng (khach.sua) để tra cứu liên kết ERPNext.",
        )
    if not pham_vi.duoc_xem_noi_dung(user, contact_vis, muc=muc):
        return {"items": [], "primary_erp_customer_id": None}
    user_id, _ = _scope(user)
    async with db.pool().acquire() as conn:
        items = await lien_ket_erp_khach.danh_sach_lien_ket_erp_cua_contact(
            conn,
            contact_id,
            chi_active=not include_inactive,
            user_id_xem_don=user_id,
            co_quyen_don_doc=duoc_phep(user, "don.doc"),
            xem_tat_ca_don=nguoi_co_quyen_xem_tat_ca_don(user),
        )
    primary_id = next(
        (lk["erp_customer_id"] for lk in items if lk.get("is_primary") and lk.get("status") == "active"),
        None,
    )
    return {"items": items, "primary_erp_customer_id": primary_id}


@router.get("/{contact_id}/orders")
async def list_contact_orders(
    contact_id: UUID,
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    user: dict = Depends(can_quyen("khach.doc")),
    repository: PostgresContactRepository = Depends(get_contact_repository),
    muc: str = Depends(get_muc_tam_nhin),
) -> dict[str, Any]:
    # Chốt anti-oracle 404 trước khi kiểm tra `don.doc` (`F-14`).
    contact_vis = await _chan_neu_khong_thay(repository, contact_id, user, muc=muc)
    if not duoc_phep(user, "don.doc"):
        raise HTTPException(403, "Cần quyền xem đơn hàng (don.doc).")
    if not pham_vi.duoc_xem_noi_dung(user, contact_vis, muc=muc):
        return {"items": [], "total": 0, "limit": limit, "offset": offset, "has_more": False}
    user_id, _ = _scope(user)
    xem_tat_ca_don = nguoi_co_quyen_xem_tat_ca_don(user)
    async with db.pool().acquire() as conn:
        try:
            return await khach_hang_360.truy_van_lich_su_don_khach(
                conn,
                contact_id=contact_id,
                user_id=user_id,
                xem_tat_ca_don=xem_tat_ca_don,
                limit=limit,
                offset=offset,
            )
        except khach_hang_360.LoiNghiepVuKhachHang as exc:
            _raise_khach_hang(exc)


@router.post("/merge")
async def merge_contacts(
    body: MergeContactsIn,
    user: dict = Depends(can_quyen("khach.gop")),
    repository: PostgresContactRepository = Depends(get_contact_repository),
    identity: IdentityService = Depends(get_identity_service),
) -> dict[str, Any]:
    user_id, is_admin = _scope(user)
    preview = await repository.merge_preview(
        source_id=body.source_id,
        target_id=body.target_id,
        user_id=user_id,
        is_admin=is_admin,
    )
    if preview is None:
        raise HTTPException(404, "Không tìm thấy đủ hai contact trong phạm vi quyền")
    if not preview["can_manage"]:
        raise HTTPException(403, "Cần quyền manager trên mọi account liên quan")
    try:
        result = await identity.merge_contacts(
            source_id=body.source_id,
            target_id=body.target_id,
            actor_id=user_id,
            reason=body.reason,
            expected_source_version=body.expected_source_version,
            expected_target_version=body.expected_target_version,
        )
    except IdentityError as exc:
        _raise_identity(exc)
    return {
        "merge_id": str(result.merge_id),
        "source_contact_id": str(result.source_contact_id),
        "target_contact_id": str(result.target_contact_id),
        "status": result.status,
    }


@router.post("/merges/{merge_id}/undo")
async def unmerge_contact(
    merge_id: UUID,
    body: UnmergeContactIn,
    user: dict = Depends(can_quyen("khach.gop")),
    repository: PostgresContactRepository = Depends(get_contact_repository),
    identity: IdentityService = Depends(get_identity_service),
) -> dict[str, Any]:
    user_id, is_admin = _scope(user)
    if not await repository.can_manage_merge(
        merge_id=merge_id, user_id=user_id, is_admin=is_admin
    ):
        raise HTTPException(403, "Không có quyền hoàn tác merge này")
    try:
        result = await identity.unmerge_contact(
            merge_id=merge_id, actor_id=user_id, reason=body.reason
        )
    except IdentityError as exc:
        _raise_identity(exc)
    return {
        "merge_id": str(result.merge_id),
        "source_contact_id": str(result.source_contact_id),
        "target_contact_id": str(result.target_contact_id),
        "status": result.status,
    }


async def _require_contact_manager(
    contact_id: UUID,
    user: Mapping[str, Any],
    repository: PostgresContactRepository,
) -> UUID:
    user_id, is_admin = _scope(user)
    if not await repository.can_manage_contact(
        contact_id=contact_id, user_id=user_id, is_admin=is_admin
    ):
        raise HTTPException(403, "Cần quyền manager trên mọi account liên quan")
    return user_id


@router.post("/{contact_id}/tags", status_code=201)
async def add_contact_tag(
    contact_id: UUID,
    body: ContactTagIn,
    user: dict = Depends(can_quyen("khach.sua")),
    repository: PostgresContactRepository = Depends(get_contact_repository),
) -> dict[str, Any]:
    actor_id = await _require_contact_manager(contact_id, user, repository)
    tag = body.tag.strip()
    try:
        await repository.add_tag(contact_id=contact_id, tag=tag, actor_id=actor_id)
    except (nhan_loi.NhanKhongThay, nhan_loi.NhanHong) as exc:
        raise HTTPException(422, str(exc)) from exc
    return {"contact_id": str(contact_id), "tag": tag}


class NhanKhachIn(BaseModel):
    nhan_id: UUID


@router.post("/{contact_id}/nhan", status_code=201)
async def gan_nhan_khach(
    contact_id: UUID,
    body: NhanKhachIn,
    user: dict = Depends(can_quyen("khach.sua")),
    repository: PostgresContactRepository = Depends(get_contact_repository),
    muc: str = Depends(get_muc_tam_nhin),
) -> dict[str, Any]:
    """
    Gắn nhãn khách (chỉ ở Customer 360 — nhãn khách đi theo HỒ SƠ, không theo
    từng hội thoại).

    Chốt kênh như `dat_truong_khach`: ngoài kênh thì 404, không xác nhận
    khách tồn tại. Không dùng chốt "quản lý mọi kênh" của đường `/tags` cũ:
    nhãn là việc của người chăm khách hằng ngày, cùng tầm với trường thông
    tin khách — đòi vai trò quản lý là nhân viên không gắn được nhãn nào.
    """
    await _chan_neu_khong_thay(
        repository, contact_id, user, muc=muc, doi_quyen_sua=True
    )
    async with db.pool().acquire() as conn:
        async with conn.transaction():
            await _khach_ton_tai(conn, contact_id)
            try:
                n, moi = await nhan_loi.gan_khach(
                    conn, contact_id=contact_id, nhan_id=body.nhan_id,
                    gan_boi=UUID(str(user["id"])),
                    actor=str(user.get("ten_dang_nhap") or "?"))
            except nhan_loi.NhanKhongThay as exc:
                raise HTTPException(404, str(exc)) from exc
            except nhan_loi.NhanHong as exc:
                raise HTTPException(422, str(exc)) from exc
    return {"contact_id": str(contact_id), "nhan_id": str(n["id"]), "ten": n["ten"],
            "mau": n["mau"], "moi_gan": moi}


@router.delete("/{contact_id}/nhan/{nhan_id}", status_code=204)
async def go_nhan_khach(
    contact_id: UUID,
    nhan_id: UUID,
    user: dict = Depends(can_quyen("khach.sua")),
    repository: PostgresContactRepository = Depends(get_contact_repository),
    muc: str = Depends(get_muc_tam_nhin),
) -> None:
    await _chan_neu_khong_thay(
        repository, contact_id, user, muc=muc, doi_quyen_sua=True
    )
    async with db.pool().acquire() as conn:
        async with conn.transaction():
            await _khach_ton_tai(conn, contact_id)
            await nhan_loi.go_khach(conn, contact_id=contact_id, nhan_id=nhan_id,
                                    actor=str(user.get("ten_dang_nhap") or "?"))


@router.get("/{contact_id}/notes")
async def list_contact_notes(
    contact_id: UUID,
    user: dict = Depends(can_quyen("khach.doc")),
    repository: PostgresContactRepository = Depends(get_contact_repository),
    muc: str = Depends(get_muc_tam_nhin),
) -> dict[str, Any]:
    contact_vis = await _chan_neu_khong_thay(repository, contact_id, user, muc=muc)
    _, is_admin = _scope(user)
    xem_nd = pham_vi.duoc_xem_noi_dung(user, contact_vis, muc=muc)
    la_quan_ly = (is_admin or bool(contact_vis.get("can_view_pii"))) and xem_nd
    async with db.pool().acquire() as conn:
        items = await khach_hang_360.liet_ke_ghi_chu_khach(
            conn,
            contact_id=contact_id,
            la_quan_ly_ghi_chu=la_quan_ly,
            duoc_xem_noi_dung=xem_nd,
            can_view_pii=la_quan_ly,
        )
    return {"items": items}


@router.post("/{contact_id}/notes", status_code=201)
async def add_contact_note(
    contact_id: UUID,
    body: ContactNoteIn,
    user: dict = Depends(can_quyen("khach.sua")),
    repository: PostgresContactRepository = Depends(get_contact_repository),
    muc: str = Depends(get_muc_tam_nhin),
) -> dict[str, Any]:
    contact_vis = await _chan_neu_khong_thay(
        repository, contact_id, user, muc=muc, doi_quyen_sua=True
    )
    user_id, is_admin = _scope(user)
    la_quan_ly = (is_admin or bool(contact_vis.get("can_view_pii"))) and pham_vi.duoc_xem_noi_dung(
        user, contact_vis, muc=muc
    )
    async with db.pool().acquire() as conn:
        try:
            return await khach_hang_360.them_ghi_chu_khach(
                conn,
                contact_id=contact_id,
                body=body.body,
                visibility=body.visibility,
                actor_id=user_id,
                actor_username=str(user.get("ten_dang_nhap") or str(user_id)),
                la_quan_ly_ghi_chu=la_quan_ly,
                can_view_pii=la_quan_ly,
            )
        except khach_hang_360.LoiNghiepVuKhachHang as exc:
            _raise_khach_hang(exc)


@router.patch("/{contact_id}/notes/{note_id}")
async def update_contact_note(
    contact_id: UUID,
    note_id: UUID,
    body: ContactNoteUpdateIn,
    user: dict = Depends(can_quyen("khach.sua")),
    repository: PostgresContactRepository = Depends(get_contact_repository),
    muc: str = Depends(get_muc_tam_nhin),
) -> dict[str, Any]:
    contact_vis = await _chan_neu_khong_thay(
        repository, contact_id, user, muc=muc, doi_quyen_sua=True
    )
    user_id, is_admin = _scope(user)
    la_quan_ly = (is_admin or bool(contact_vis.get("can_view_pii"))) and pham_vi.duoc_xem_noi_dung(
        user, contact_vis, muc=muc
    )
    if not body.model_fields_set:
        raise HTTPException(422, "Cần truyền ít nhất một trường cần cập nhật (body hoặc visibility).")
    async with db.pool().acquire() as conn:
        try:
            return await khach_hang_360.cap_nhat_ghi_chu_khach(
                conn,
                contact_id=contact_id,
                note_id=note_id,
                body=body.body if "body" in body.model_fields_set else None,
                visibility=body.visibility if "visibility" in body.model_fields_set else None,
                actor_id=user_id,
                actor_username=str(user.get("ten_dang_nhap") or str(user_id)),
                la_quan_ly_ghi_chu=la_quan_ly,
                can_view_pii=la_quan_ly,
            )
        except khach_hang_360.LoiNghiepVuKhachHang as exc:
            _raise_khach_hang(exc)


@router.delete("/{contact_id}/notes/{note_id}")
async def delete_contact_note(
    contact_id: UUID,
    note_id: UUID,
    user: dict = Depends(can_quyen("khach.sua")),
    repository: PostgresContactRepository = Depends(get_contact_repository),
    muc: str = Depends(get_muc_tam_nhin),
) -> dict[str, Any]:
    contact_vis = await _chan_neu_khong_thay(
        repository, contact_id, user, muc=muc, doi_quyen_sua=True
    )
    user_id, is_admin = _scope(user)
    la_quan_ly = (is_admin or bool(contact_vis.get("can_view_pii"))) and pham_vi.duoc_xem_noi_dung(
        user, contact_vis, muc=muc
    )
    async with db.pool().acquire() as conn:
        try:
            return await khach_hang_360.xoa_ghi_chu_khach(
                conn,
                contact_id=contact_id,
                note_id=note_id,
                actor_id=user_id,
                actor_username=str(user.get("ten_dang_nhap") or str(user_id)),
                la_quan_ly_ghi_chu=la_quan_ly,
                can_view_pii=la_quan_ly,
            )
        except khach_hang_360.LoiNghiepVuKhachHang as exc:
            _raise_khach_hang(exc)


@router.get("/{contact_id}/ai-memory")
async def list_contact_ai_memory(
    contact_id: UUID,
    user: dict = Depends(can_quyen("khach.doc")),
    repository: PostgresContactRepository = Depends(get_contact_repository),
    muc: str = Depends(get_muc_tam_nhin),
) -> dict[str, Any]:
    """Liệt kê trí nhớ AI đã hợp nhất theo `contact_id` (`KH-26`, `CR-KN05.2-12c`)."""
    contact_vis = await _chan_neu_khong_thay(repository, contact_id, user, muc=muc)
    xem_nd = pham_vi.duoc_xem_noi_dung(user, contact_vis, muc=muc)
    if not xem_nd:
        return {
            "items": [],
            "ai_memory_enabled": False,
            "processing_basis": "scope_restricted",
        }
    can_view_pii = bool(contact_vis.get("can_view_pii")) and xem_nd
    async with db.pool().acquire() as conn:
        items = await ho_so_khach.liet_ke_ghi_nho_cua_contact(
            conn,
            contact_id=contact_id,
            can_view_pii=can_view_pii,
        )
        enabled = await ho_so_khach.khach_cho_phep_ghi_nho_ai(conn, contact_id=contact_id)
        basis = await ho_so_khach.xac_dinh_can_cu_xu_ly_ghi_nho_ai(conn, contact_id=contact_id)
    return {"items": items, "ai_memory_enabled": enabled, "processing_basis": basis}


@router.patch("/{contact_id}/ai-memory/{memory_id}")
async def update_contact_ai_memory(
    contact_id: UUID,
    memory_id: str,
    body: ContactAiMemoryUpdateIn,
    user: dict = Depends(can_quyen("khach.sua")),
    repository: PostgresContactRepository = Depends(get_contact_repository),
    muc: str = Depends(get_muc_tam_nhin),
) -> dict[str, Any]:
    """Nhân viên chỉnh sửa và xác nhận mẩu trí nhớ AI (`KH-26`)."""
    contact_vis = await _chan_neu_khong_thay(
        repository, contact_id, user, muc=muc, doi_quyen_sua=True
    )
    user_id, _ = _scope(user)
    can_view_pii = bool(contact_vis.get("can_view_pii")) and pham_vi.duoc_xem_noi_dung(
        user, contact_vis, muc=muc
    )
    async with db.pool().acquire() as conn:
        try:
            return await ho_so_khach.cap_nhat_mau_ghi_nho_khach(
                conn,
                contact_id=contact_id,
                memory_id=memory_id,
                noi_dung_moi=body.noi_dung,
                actor_id=user_id,
                actor_username=str(user.get("ten_dang_nhap") or str(user_id)),
                can_view_pii=can_view_pii,
            )
        except khach_hang_360.LoiNghiepVuKhachHang as exc:
            _raise_khach_hang(exc)


@router.delete("/{contact_id}/ai-memory/{memory_id}")
async def delete_contact_ai_memory(
    contact_id: UUID,
    memory_id: str,
    user: dict = Depends(can_quyen("khach.sua")),
    repository: PostgresContactRepository = Depends(get_contact_repository),
    muc: str = Depends(get_muc_tam_nhin),
) -> dict[str, Any]:
    """Nhân viên xóa một mẩu trí nhớ AI và chặn tự khôi phục từ lịch sử hội thoại cũ (`KH-26`)."""
    contact_vis = await _chan_neu_khong_thay(
        repository, contact_id, user, muc=muc, doi_quyen_sua=True
    )
    user_id, _ = _scope(user)
    can_view_pii = bool(contact_vis.get("can_view_pii")) and pham_vi.duoc_xem_noi_dung(
        user, contact_vis, muc=muc
    )
    async with db.pool().acquire() as conn:
        try:
            return await ho_so_khach.xoa_mau_ghi_nho_khach(
                conn,
                contact_id=contact_id,
                memory_id=memory_id,
                actor_id=user_id,
                actor_username=str(user.get("ten_dang_nhap") or str(user_id)),
                can_view_pii=can_view_pii,
            )
        except khach_hang_360.LoiNghiepVuKhachHang as exc:
            _raise_khach_hang(exc)


@router.put("/{contact_id}/consents/{purpose}")
async def set_contact_consent(
    contact_id: UUID,
    purpose: str,
    body: ContactConsentIn,
    user: dict = Depends(can_quyen("khach.sua")),
    repository: PostgresContactRepository = Depends(get_contact_repository),
) -> dict[str, Any]:
    actor_id = await _require_contact_manager(contact_id, user, repository)
    consent = await repository.set_consent(
        contact_id=contact_id,
        purpose=purpose.strip()[:80],
        status=body.status,
        source=body.source.strip(),
        account_id=body.account_id,
        evidence=body.evidence,
        actor_id=actor_id,
    )
    if consent is None:
        raise HTTPException(422, "Account consent không thuộc contact")
    return consent


@router.post("/{contact_id}/retention-jobs", status_code=202)
async def request_contact_retention(
    contact_id: UUID,
    body: RetentionRequestIn,
    user: dict = Depends(can_quyen("khach.xoa")),
    repository: PostgresContactRepository = Depends(get_contact_repository),
) -> dict[str, Any]:
    actor_id = await _require_contact_manager(contact_id, user, repository)
    if (
        isinstance(repository, PostgresContactRepository)
        and body.kind == "delete"
        and not body.dry_run
    ):
        from agent.core import du_lieu_ca_nhan

        nghia_vu = await du_lieu_ca_nhan.kiem_tra_nghia_vu_chua_hoan_tat_theo_contacts(
            [contact_id]
        )
        if nghia_vu:
            ma_ds = ", ".join(str(x["ma_don"]) for x in nghia_vu[:5])
            raise HTTPException(
                409,
                f"Khách hàng đang còn đơn hàng hoặc nghĩa vụ chưa hoàn tất ({ma_ds}); "
                "không thể tạo lệnh xóa thực tế cho tới khi hoàn tất hoặc hủy đơn.",
            )
    return await repository.request_retention(
        contact_id=contact_id,
        kind=body.kind,
        reason=body.reason.strip(),
        dry_run=body.dry_run,
        actor_id=actor_id,
    )


# =====================================================================
#  Giao khách cho nhân viên
# =====================================================================
# Ba thứ phải ghi CÙNG một giao dịch: cột chủ, dòng lịch sử, nhật ký kiểm
# toán. Ghi cột mà mất lịch sử thì sáu tháng sau không ai trả lời được "ai
# giao khách này cho Thảo, và lúc nào" — và câu hỏi ấy luôn được hỏi vào
# đúng lúc có chuyện.

class ChuSoHuuIn(BaseModel):
    owner_user_id: UUID
    ly_do: str = Field(min_length=3, max_length=500)


async def _khach_ton_tai(conn, contact_id: UUID) -> None:
    co = await conn.fetchval(
        "SELECT 1 FROM contacts WHERE id = $1 AND status <> 'deleted' "
        f"AND {sql_khong_phai_nhom('contacts')} "
        f"AND {sql_khong_phai_khach_phong_thu('contacts')}",
        contact_id)
    if not co:
        raise HTTPException(404, "Không tìm thấy khách hàng")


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


@router.put("/{contact_id}/chu-so-huu")
async def giao_khach(
    contact_id: UUID,
    body: ChuSoHuuIn,
    user: dict = Depends(can_quyen("khach.giao")),
    repository: PostgresContactRepository = Depends(get_contact_repository),
) -> dict[str, Any]:
    """
    Giao khách cho một nhân viên.

    Chặn giao cho người KHÔNG có `hoi_thoai.tra_loi`. Không chặn thì khách
    ấy chết câm: có chủ nên người khác thấy "đã có người phụ trách" và không
    vào, mà chủ thì không gửi được tin. Nó không hỏng — nó chỉ im, và triệu
    chứng duy nhất là một khách hàng thôi nhắn lại.
    """
    await _chan_neu_khong_thay(repository, contact_id, user)
    async with db.pool().acquire() as connection:
        async with connection.transaction():
            await _khach_ton_tai(connection, contact_id)
            ten_khach = await connection.fetchval(
                "SELECT display_name FROM contacts WHERE id = $1", contact_id) or ""

            nhan = await connection.fetchrow(
                "SELECT nd.ho_ten, nd.ten_dang_nhap, nd.khoa, "
                "       COALESCE(bool_or(vq.quyen = 'hoi_thoai.tra_loi' "
                "               OR (vt.he_thong AND vt.ten = 'Quản trị')), "
                "                false) AS tra_loi_duoc "
                "FROM nguoi_dung nd "
                "LEFT JOIN nguoi_dung_vai_tro ndvt ON ndvt.nguoi_dung_id = nd.id "
                "LEFT JOIN vai_tro vt ON vt.id = ndvt.vai_tro_id AND vt.dang_dung "
                "LEFT JOIN vai_tro_quyen vq ON vq.vai_tro_id = vt.id "
                "WHERE nd.id = $1 GROUP BY nd.id",
                body.owner_user_id)
            if nhan is None:
                raise HTTPException(404, "Không tìm thấy nhân viên")
            if nhan["khoa"]:
                raise HTTPException(422, (
                    "Tài khoản này đang bị khoá — giao khách cho họ là khách "
                    "không có ai trả lời."))
            if not nhan["tra_loi_duoc"]:
                raise HTTPException(422, (
                    f"“{nhan['ho_ten'] or nhan['ten_dang_nhap']}” không có "
                    "quyền hoi_thoai.tra_loi. Giao khách cho họ là khách có "
                    "chủ nhưng không ai trả lời được — người khác thấy đã có "
                    "người phụ trách nên cũng không vào."))

            await _ghi_chu_so_huu(connection, contact_id=contact_id,
                                  chu=body.owner_user_id, actor=user,
                                  ly_do=body.ly_do.strip())

    await db.log_event("khach.giao", actor=user.get("ten_dang_nhap", "?"),
                       ref_id=contact_id, owner=str(body.owner_user_id),
                       ly_do=body.ly_do.strip())
    from agent.core import thong_bao_noi_bo

    await thong_bao_noi_bo.bao_duoc_giao_khach(
        contact_id, body.owner_user_id, boi=user.get("id"),
        ten_khach=ten_khach, ly_do=body.ly_do.strip())
    return {"contact_id": str(contact_id),
            "owner_user_id": str(body.owner_user_id),
            "owner_ho_ten": nhan["ho_ten"] or nhan["ten_dang_nhap"]}


@router.delete("/{contact_id}/chu-so-huu")
async def thu_hoi_khach(
    contact_id: UUID,
    ly_do: str = Query(min_length=3, max_length=500),
    user: dict = Depends(can_quyen("khach.giao")),
    repository: PostgresContactRepository = Depends(get_contact_repository),
) -> dict[str, Any]:
    """
    Thu hồi: khách quay về trạng thái của chung.

    Vẫn ghi lịch sử với `owner_user_id = NULL`. Thu hồi là một sự kiện thật;
    không ghi thì khoảng trống giữa hai lần giao trở nên vô hình, và "từ lúc
    nào khách này không còn ai phụ trách" là câu hỏi không trả lời được.
    """
    await _chan_neu_khong_thay(repository, contact_id, user)
    async with db.pool().acquire() as connection:
        async with connection.transaction():
            await _khach_ton_tai(connection, contact_id)
            await _ghi_chu_so_huu(connection, contact_id=contact_id, chu=None,
                                  actor=user, ly_do=ly_do.strip())

    await db.log_event("khach.thu_hoi", actor=user.get("ten_dang_nhap", "?"),
                       ref_id=contact_id, ly_do=ly_do.strip())
    return {"contact_id": str(contact_id), "owner_user_id": None}


class GiaoHangLoatIn(BaseModel):
    contact_ids: list[UUID] = Field(min_length=1, max_length=200)
    # None = thu hồi hàng loạt: khách quay về của chung.
    owner_user_id: UUID | None = None
    ly_do: str = Field(min_length=3, max_length=500)


@router.put("/chu-so-huu/hang-loat")
async def giao_khach_hang_loat(
    body: GiaoHangLoatIn,
    user: dict = Depends(can_quyen("khach.giao")),
    repository: PostgresContactRepository = Depends(get_contact_repository),
) -> dict[str, Any]:
    """
    Giao (hoặc thu hồi) NHIỀU khách cho một người trong MỘT giao dịch.

    Vì sao không để dashboard gọi endpoint đơn 40 lần: giữa lần thứ 17 và
    18 mạng rớt là 17 khách có chủ, 23 khách không, và người bấm không biết
    dừng ở đâu. Một giao dịch thì hoặc cả 40, hoặc không ai — và lịch sử
    từng khách vẫn ghi đủ như giao lẻ, cùng một lý do.

    Cùng chốt với giao lẻ: người nhận phải trả lời được (`hoi_thoai.tra_loi`)
    và không bị khoá — kiểm MỘT lần cho cả lượt, không phải mỗi khách một lần.
    """
    ids = list(dict.fromkeys(body.contact_ids))     # bỏ trùng, giữ thứ tự
    for cid in ids:
        await _chan_neu_khong_thay(repository, cid, user)
    ly_do = body.ly_do.strip()
    ten_nhan = None
    async with db.pool().acquire() as connection:
        async with connection.transaction():
            if body.owner_user_id is not None:
                nhan = await connection.fetchrow(
                    "SELECT nd.ho_ten, nd.ten_dang_nhap, nd.khoa, "
                    "       COALESCE(bool_or(vq.quyen = 'hoi_thoai.tra_loi' "
                    "               OR (vt.he_thong AND vt.ten = 'Quản trị')), "
                    "                false) AS tra_loi_duoc "
                    "FROM nguoi_dung nd "
                    "LEFT JOIN nguoi_dung_vai_tro ndvt ON ndvt.nguoi_dung_id = nd.id "
                    "LEFT JOIN vai_tro vt ON vt.id = ndvt.vai_tro_id AND vt.dang_dung "
                    "LEFT JOIN vai_tro_quyen vq ON vq.vai_tro_id = vt.id "
                    "WHERE nd.id = $1 GROUP BY nd.id",
                    body.owner_user_id)
                if nhan is None:
                    raise HTTPException(404, "Không tìm thấy nhân viên")
                if nhan["khoa"]:
                    raise HTTPException(422, "Tài khoản này đang bị khoá — giao "
                                             "khách cho họ là khách không có ai trả lời.")
                if not nhan["tra_loi_duoc"]:
                    raise HTTPException(422, (
                        f"“{nhan['ho_ten'] or nhan['ten_dang_nhap']}” không có "
                        "quyền hoi_thoai.tra_loi — giao khách cho họ là khách có "
                        "chủ nhưng không ai trả lời được."))
                ten_nhan = nhan["ho_ten"] or nhan["ten_dang_nhap"]

            for cid in ids:
                await _khach_ton_tai(connection, cid)
                await _ghi_chu_so_huu(connection, contact_id=cid,
                                      chu=body.owner_user_id, actor=user,
                                      ly_do=ly_do)

    await db.log_event(
        "khach.giao_hang_loat" if body.owner_user_id else "khach.thu_hoi_hang_loat",
        actor=user.get("ten_dang_nhap", "?"), so_khach=len(ids),
        owner=str(body.owner_user_id) if body.owner_user_id else None, ly_do=ly_do)
    if body.owner_user_id is not None:
        from agent.core import thong_bao_noi_bo

        if len(ids) == 1:
            row_k = await db.fetchrow("SELECT display_name FROM contacts WHERE id = $1", ids[0])
            ten_k = (row_k["display_name"] if row_k else None) or ""
            await thong_bao_noi_bo.bao_duoc_giao_khach(
                ids[0], body.owner_user_id, boi=user.get("id"),
                ten_khach=ten_k, ly_do=ly_do)
        else:
            await thong_bao_noi_bo.bao_duoc_giao_khach(
                None, body.owner_user_id, boi=user.get("id"),
                ly_do=ly_do, so_luong=len(ids), contact_ids=ids)
    return {"so_khach": len(ids),
            "owner_user_id": str(body.owner_user_id) if body.owner_user_id else None,
            "owner_ho_ten": ten_nhan}


@router.get("/{contact_id}/chu-so-huu/lich-su")
async def lich_su_chu_so_huu(
    contact_id: UUID,
    _q: dict = Depends(can_quyen("khach.doc")),
    repository: PostgresContactRepository = Depends(get_contact_repository),
    muc: str = Depends(get_muc_tam_nhin),
) -> dict[str, Any]:
    # Cùng chốt kênh & tầm nhìn với `contact_detail`: lịch sử giao khách nói ai
    # phụ trách khách nào, kèm lý do — không thấy khách thì không thấy lịch sử.
    # 404, không 403: 403 xác nhận khách tồn tại.
    contact_vis = await _chan_neu_khong_thay(repository, contact_id, _q, muc=muc)
    xem_noi_dung = pham_vi.duoc_xem_noi_dung(_q, contact_vis, muc=muc)
    ds = await db.fetch(
        "SELECT ls.id, ls.owner_user_id, ls.ly_do, ls.luc, "
        "       chu.ho_ten AS owner_ho_ten, "
        "       ai.ten_dang_nhap AS actor_ten_dang_nhap "
        "FROM contact_owner_history ls "
        "LEFT JOIN nguoi_dung chu ON chu.id = ls.owner_user_id "
        "LEFT JOIN nguoi_dung ai ON ai.id = ls.actor_id "
        "WHERE ls.contact_id = $1 ORDER BY ls.luc DESC, ls.id DESC LIMIT 100",
        contact_id)
    for d in ds:
        d["owner_user_id"] = (str(d["owner_user_id"])
                              if d["owner_user_id"] else None)
        if not xem_noi_dung:
            d["ly_do"] = ""
        d["luc"] = d["luc"].isoformat()
    return {"lich_su": ds}


_NHAN_SU_KIEN_KHACH = {
    "khach.cap_nhat_ho_so": "Cập nhật thông tin hồ sơ",
    "khach.dia_chi_them": "Thêm địa chỉ giao hàng",
    "khach.dia_chi_sua": "Cập nhật địa chỉ giao hàng",
    "khach.dia_chi_mac_dinh": "Đặt địa chỉ mặc định",
    "khach.dia_chi_xoa": "Xóa địa chỉ giao hàng",
    "khach.truong": "Cập nhật trường thông tin",
    "contact.note_added": "Thêm ghi chú nội bộ",
    "contact.note_updated": "Chỉnh sửa ghi chú nội bộ",
    "contact.note_deleted": "Xóa ghi chú nội bộ",
    "contact.ai_memory_updated": "Cập nhật trí nhớ AI",
    "contact.ai_memory_deleted": "Xóa thông tin trí nhớ AI",
    "contact.consent_changed": "Cập nhật sự đồng ý dữ liệu",
    "nhan.gan_khach": "Gắn nhãn khách hàng",
    "nhan.go_khach": "Gỡ nhãn khách hàng",
}


@router.get("/{contact_id}/lich-su")
async def lich_su_khach_tong_hop(
    contact_id: UUID,
    user: dict = Depends(can_quyen("khach.doc")),
    repository: PostgresContactRepository = Depends(get_contact_repository),
    muc: str = Depends(get_muc_tam_nhin),
) -> dict[str, Any]:
    """Dòng thời gian tổng hợp từ dữ liệu thật: phân công, hợp nhất/hoàn tác và sự kiện cập nhật."""
    contact = await _chan_neu_khong_thay(repository, contact_id, user, muc=muc)
    user_id, is_admin = _scope(user)
    xem_noi_dung = pham_vi.duoc_xem_noi_dung(user, contact, muc=muc)
    xem_pii = (bool(contact.get("can_view_pii")) or is_admin) and xem_noi_dung
    co_gop = duoc_phep(user, "khach.gop")
    su_kien: list[dict[str, Any]] = []

    async with db.pool().acquire() as conn:
        # 1. Lịch sử phân công
        phan_cong = await conn.fetch(
            "SELECT ls.id, ls.owner_user_id, ls.ly_do, ls.luc, "
            "       chu.ho_ten AS owner_ho_ten, "
            "       COALESCE(ai.ho_ten, ai.ten_dang_nhap) AS actor_ten "
            "FROM contact_owner_history ls "
            "LEFT JOIN nguoi_dung chu ON chu.id = ls.owner_user_id "
            "LEFT JOIN nguoi_dung ai ON ai.id = ls.actor_id "
            "WHERE ls.contact_id = $1 ORDER BY ls.luc DESC, ls.id DESC LIMIT 50",
            contact_id,
        )
        for r in phan_cong:
            mo_ta = (
                f"Giao cho {r['owner_ho_ten']}"
                if r["owner_ho_ten"]
                else "Thu hồi về chưa phân công"
            )
            if xem_noi_dung and r["ly_do"]:
                mo_ta += f" · {r['ly_do']}"
            su_kien.append({
                "id": f"pc:{r['id']}",
                "loai": "phan_cong",
                "tieu_de": "Phân công phụ trách" if r["owner_user_id"] else "Thu hồi phụ trách",
                "mo_ta": mo_ta,
                "nguoi_thuc_hien": r["actor_ten"] or "Hệ thống",
                "luc": r["luc"].isoformat(),
            })

        if xem_noi_dung:
            # 2. Lịch sử hợp nhất & hoàn tác
            merges = await conn.fetch(
                "SELECT m.id, m.source_contact_id, m.target_contact_id, m.reason, m.status, "
                "       m.created_at, m.reverted_at, m.revert_reason, "
                "       src.display_name AS source_name, dst.display_name AS target_name, "
                "       COALESCE(ai.ho_ten, ai.ten_dang_nhap) AS actor_ten, "
                "       COALESCE(rv.ho_ten, rv.ten_dang_nhap) AS revert_ten "
                "FROM contact_merges m "
                "LEFT JOIN contacts src ON src.id = m.source_contact_id "
                "LEFT JOIN contacts dst ON dst.id = m.target_contact_id "
                "LEFT JOIN nguoi_dung ai ON ai.id = m.actor_id "
                "LEFT JOIN nguoi_dung rv ON rv.id = m.reverted_by "
                "WHERE m.source_contact_id = $1 OR m.target_contact_id = $1 "
                "ORDER BY m.created_at DESC LIMIT 30",
                contact_id,
            )
            for m in merges:
                can_undo = False
                if co_gop and m["status"] == "active":
                    can_undo = await repository.can_manage_merge(
                        merge_id=m["id"], user_id=user_id, is_admin=is_admin,
                    )
                su_kien.append({
                    "id": f"mg:{m['id']}",
                    "loai": "hop_nhat",
                    "tieu_de": "Hợp nhất khách hàng",
                    "mo_ta": f"Gộp «{m['source_name'] or 'Khách'}» vào «{m['target_name'] or 'Khách'}» · {m['reason']}",
                    "nguoi_thuc_hien": m["actor_ten"] or "Hệ thống",
                    "luc": m["created_at"].isoformat(),
                    "merge_id": str(m["id"]),
                    "merge_status": m["status"],
                    "can_undo": can_undo,
                })
                if m["status"] == "reverted" and m["reverted_at"]:
                    su_kien.append({
                        "id": f"rv:{m['id']}",
                        "loai": "hop_nhat",
                        "tieu_de": "Hoàn tác hợp nhất",
                        "mo_ta": f"Tách lại «{m['source_name'] or 'Khách'}» và «{m['target_name'] or 'Khách'}»"
                        + (f" · {m['revert_reason']}" if m["revert_reason"] else ""),
                        "nguoi_thuc_hien": m["revert_ten"] or "Hệ thống",
                        "luc": m["reverted_at"].isoformat(),
                    })

            # 3. Sự kiện cập nhật hồ sơ từ bảng events hiện có
            evs = await conn.fetch(
                "SELECT id, kind, actor, detail, created_at "
                "FROM events "
                "WHERE ref_id = $1 "
                "  AND kind = ANY($2::text[]) "
                "ORDER BY created_at DESC, id DESC LIMIT 50",
                contact_id,
                list(_NHAN_SU_KIEN_KHACH),
            )
            for ev in evs:
                detail = ev["detail"] or {}
                if isinstance(detail, str):
                    import json as _json
                    try:
                        detail = _json.loads(detail)
                    except ValueError:
                        detail = {}
                kind = ev["kind"]
                if (
                    kind in ("contact.note_added", "contact.note_updated", "contact.note_deleted")
                    and detail.get("visibility") == "manager"
                    and not xem_pii
                ):
                    continue
                mo_ta = ""
                if kind == "khach.cap_nhat_ho_so":
                    ds_cf = detail.get("changed_fields") or []
                    mo_ta = (
                        f"Cập nhật: {', '.join(str(x) for x in ds_cf)}"
                        if ds_cf
                        else "Cập nhật thông tin cơ bản"
                    )
                elif kind in ("khach.dia_chi_them", "khach.dia_chi_sua", "khach.dia_chi_mac_dinh", "khach.dia_chi_xoa"):
                    # F-11: Không bao giờ phản hồi nhãn tự do vào timeline bất biến.
                    loai_nhan = str(detail.get("label_type") or "").strip()
                    if loai_nhan == "preset":
                        mo_ta = "Nhãn chuẩn"
                    elif loai_nhan == "custom":
                        mo_ta = "Nhãn tùy chỉnh"
                    else:
                        mo_ta = ""
                elif kind == "khach.truong":
                    ds_tr = detail.get("truong") or []
                    mo_ta = f"Cập nhật các trường: {', '.join(str(x) for x in ds_tr)}" if ds_tr else "Cập nhật trường thông tin"
                elif kind in ("contact.note_added", "contact.note_updated", "contact.note_deleted"):
                    vis = "Quản lý" if detail.get("visibility") == "manager" else "Cả đội"
                    mo_ta = f"Phạm vi xem: {vis}"
                elif kind == "contact.ai_memory_updated":
                    mo_ta = "Nhân viên xác nhận thông tin trí nhớ AI"
                elif kind == "contact.ai_memory_deleted":
                    mo_ta = "Đã xóa và chặn tự khôi phục mẩu trí nhớ AI"
                elif kind == "contact.consent_changed":
                    tt_map = {"granted": "Đồng ý", "denied": "Từ chối", "withdrawn": "Rút lại"}
                    tt = tt_map.get(str(detail.get("status") or ""), str(detail.get("status") or ""))
                    mo_ta = f"Mục đích «{detail.get('purpose') or '?'}» → {tt}"
                elif kind in ("nhan.gan_khach", "nhan.go_khach"):
                    mo_ta = f"Nhãn «{detail.get('ten') or detail.get('nhan_id') or '?'}»"
                su_kien.append({
                    "id": f"ev:{ev['id']}",
                    "loai": "cap_nhat",
                    "tieu_de": _NHAN_SU_KIEN_KHACH[kind],
                    "mo_ta": mo_ta,
                    "nguoi_thuc_hien": ev["actor"] or "Hệ thống",
                    "luc": ev["created_at"].isoformat(),
                })

    su_kien.sort(key=lambda x: x["luc"], reverse=True)
    return {"su_kien": su_kien[:100]}


# Router thứ hai, prefix `/api` chứ không `/api/contacts`.
#
# Không nhét `/vo-chu` vào router trên được: `/{contact_id}` đã khai ở phía
# trước, và FastAPI khớp theo THỨ TỰ KHAI — nên `/api/contacts/vo-chu` sẽ
# rơi vào `contact_detail` với `contact_id="vo-chu"`, trả 422 về kiểu UUID.
# Một lỗi 422 khó hiểu ở một đường vừa thêm là thứ mất nửa ngày để tìm.
router_vo_chu = APIRouter(prefix="/api", tags=["customer-360"])


# =====================================================================
#  Trường thông tin khách do người vận hành tự thêm
# =====================================================================

class TruongIn(BaseModel):
    ma: str
    nhan: str = Field(min_length=1, max_length=80)
    kieu: str
    goi_y: str = Field("", max_length=300)
    bat_buoc: bool = False
    lua_chon: list[str] = Field(default_factory=list)
    hien_danh_sach: bool = False
    thu_tu: int = 100
    la_du_lieu_ca_nhan: bool = False


class TruongSuaIn(BaseModel):
    """
    Sửa được mọi thứ TRỪ `ma` và `kieu`.

    `ma` là khoá trong `contacts.profile` — đổi nó là mọi giá trị đã lưu
    thành mồ côi, vô hình trên màn hình và không ai gỡ được.

    `kieu` thì tệ hơn: đổi `chu` sang `so` không làm cho các giá trị đã lưu
    trở thành số. Chúng nằm nguyên đó dưới dạng chuỗi, và từ đó mỗi lần đọc
    là một lần kiểu nói một đằng dữ liệu một nẻo. Muốn đổi kiểu thì xoá
    trường rồi tạo lại — và lúc ấy hệ thống sẽ hỏi rõ về số giá trị sắp mất.
    """
    nhan: str = Field(min_length=1, max_length=80)
    goi_y: str = Field("", max_length=300)
    bat_buoc: bool = False
    lua_chon: list[str] = Field(default_factory=list)
    hien_danh_sach: bool = False
    thu_tu: int = 100
    la_du_lieu_ca_nhan: bool = False


class HoSoIn(BaseModel):
    gia_tri: dict[str, Any]
    expected_version: int | None = Field(default=None, ge=1)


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


@router_vo_chu.get("/truong-khach")
async def liet_ke_truong(
    _q: dict = Depends(can_quyen("khach.doc")),
) -> dict[str, Any]:
    return {
        "truong": await _danh_sach_truong(),
        "kieu": [{"ma": k, "nhan": truong_khach.NHAN_KIEU[k]}
                 for k in truong_khach.KIEU],
        "toi_da": truong_khach.SO_TRUONG_TOI_DA,
    }


@router_vo_chu.post("/truong-khach", status_code=201)
async def them_truong(
    body: TruongIn,
    nguoi: dict = Depends(can_quyen("cau_hinh.sua")),
) -> dict[str, Any]:
    try:
        ma = truong_khach.kiem_ma(body.ma)
    except truong_khach.TruongHong as exc:
        raise HTTPException(422, str(exc)) from exc
    if body.kieu not in truong_khach.KIEU:
        raise HTTPException(422, f"Kiểu không hợp lệ: {body.kieu!r}")
    if body.kieu in ("chon", "nhieu_chon") and not body.lua_chon:
        raise HTTPException(422, (
            "Kiểu chọn phải có ít nhất một lựa chọn — không thì đó là một ô "
            "người dùng không chọn được gì, và nó trông hệt một ô đang tải."))

    async with db.pool().acquire() as conn:
        async with conn.transaction():
            so = await conn.fetchval("SELECT count(*) FROM truong_khach")
            if so >= truong_khach.SO_TRUONG_TOI_DA:
                raise HTTPException(409, (
                    f"Đã đủ {truong_khach.SO_TRUONG_TOI_DA} trường. Một hồ sơ "
                    "khách dài hơn thế thì không ai điền hết, và ô trống thì "
                    "không phân biệt được với 'chưa hỏi'."))
            da_pl = ("la_du_lieu_ca_nhan" in body.model_fields_set) or bool(body.la_du_lieu_ca_nhan)
            try:
                await conn.execute(
                    "INSERT INTO truong_khach (ma, nhan, kieu, goi_y, "
                    "bat_buoc, lua_chon, hien_danh_sach, thu_tu, la_du_lieu_ca_nhan, da_phan_loai_pii) "
                    "VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10)",
                    ma, body.nhan.strip(), body.kieu, body.goi_y.strip(),
                    body.bat_buoc, body.lua_chon, body.hien_danh_sach,
                    body.thu_tu, body.la_du_lieu_ca_nhan, da_pl)
            except asyncpg.UniqueViolationError as exc:
                raise HTTPException(
                    409, f"Đã có trường mã “{ma}”.") from exc

    await db.log_event("truong_khach.them", actor=nguoi.get("ten_dang_nhap", "?"),
                       ma=ma, kieu=body.kieu)
    return {"ma": ma, **body.model_dump(exclude={"ma"}), "da_phan_loai_pii": da_pl}


@router_vo_chu.put("/truong-khach/{ma}")
async def sua_truong(
    ma: str,
    body: TruongSuaIn,
    nguoi: dict = Depends(can_quyen("cau_hinh.sua")),
) -> dict[str, Any]:
    async with db.pool().acquire() as conn:
        async with conn.transaction():
            cu = await conn.fetchrow(
                "SELECT kieu, lua_chon, "
                "       COALESCE(la_du_lieu_ca_nhan, FALSE) AS la_du_lieu_ca_nhan, "
                "       COALESCE(da_phan_loai_pii, FALSE) AS da_phan_loai_pii "
                "FROM truong_khach WHERE ma = $1 FOR UPDATE", ma)
            if cu is None:
                raise HTTPException(404, "Không tìm thấy trường")
            if cu["kieu"] in ("chon", "nhieu_chon") and not body.lua_chon:
                raise HTTPException(422, "Kiểu chọn phải có ít nhất một lựa chọn.")
            if "la_du_lieu_ca_nhan" in body.model_fields_set:
                la_pii_moi = bool(body.la_du_lieu_ca_nhan)
                da_pl_moi = True
            else:
                la_pii_moi = bool(cu["la_du_lieu_ca_nhan"])
                da_pl_moi = bool(cu["da_phan_loai_pii"])
            await conn.execute(
                "UPDATE truong_khach SET nhan=$2, goi_y=$3, bat_buoc=$4, "
                "lua_chon=$5, hien_danh_sach=$6, thu_tu=$7, "
                "la_du_lieu_ca_nhan=$8, da_phan_loai_pii=$9, sua_luc=now() "
                "WHERE ma = $1",
                ma, body.nhan.strip(), body.goi_y.strip(), body.bat_buoc,
                body.lua_chon, body.hien_danh_sach, body.thu_tu,
                la_pii_moi, da_pl_moi)

    await db.log_event("truong_khach.sua", actor=nguoi.get("ten_dang_nhap", "?"),
                       ma=ma)
    return {
        "ma": ma,
        **body.model_dump(),
        "la_du_lieu_ca_nhan": la_pii_moi,
        "da_phan_loai_pii": da_pl_moi,
    }


@router_vo_chu.delete("/truong-khach/{ma}")
async def xoa_truong(
    ma: str,
    xoa_ca_gia_tri: bool = Query(False),
    nguoi: dict = Depends(can_quyen("cau_hinh.sua")),
) -> dict[str, Any]:
    """
    Xoá một trường.

    Nếu còn hồ sơ khách đang giữ giá trị của trường ấy thì TỪ CHỐI, và nói
    ra con số — trừ khi người dùng khẳng định `xoa_ca_gia_tri=true`.

    Vì sao không lặng lẽ để giá trị nằm lại: đó là dữ liệu cá nhân không
    còn hiện ở đâu trên màn hình, không ai gỡ được, và không ai biết mình
    đang giữ (Luật Bảo vệ dữ liệu cá nhân 91/2025/QH15). "Xoá định nghĩa" mà dữ liệu vẫn nằm
    trong CSDL là đúng nghĩa giữ dữ liệu quá hạn trong im lặng.
    """
    async with db.pool().acquire() as conn:
        async with conn.transaction():
            co = await conn.fetchval(
                "SELECT 1 FROM truong_khach WHERE ma = $1 FOR UPDATE", ma)
            if not co:
                raise HTTPException(404, "Không tìm thấy trường")

            so_ho_so = await conn.fetchval(
                "SELECT count(*) FROM contacts WHERE profile ? $1", ma)
            if so_ho_so and not xoa_ca_gia_tri:
                raise HTTPException(409, (
                    f"{so_ho_so} hồ sơ khách đang có giá trị ở trường này. "
                    "Xoá trường sẽ xoá luôn các giá trị ấy — gọi lại với "
                    "xoa_ca_gia_tri=true nếu đúng là bạn muốn vậy."))

            if so_ho_so:
                await conn.execute(
                    "UPDATE contacts SET profile = profile - $1, "
                    "profile_field_versions = COALESCE(profile_field_versions, '{}'::jsonb) - $1, "
                    "updated_at = now() WHERE profile ? $1", ma)
            await conn.execute("DELETE FROM truong_khach WHERE ma = $1", ma)

    await db.log_event("truong_khach.xoa", actor=nguoi.get("ten_dang_nhap", "?"),
                       ma=ma, so_ho_so_mat_gia_tri=so_ho_so)
    return {"ma": ma, "so_ho_so_da_xoa_gia_tri": so_ho_so}


@router.put("/{contact_id}/truong")
async def dat_truong_khach(
    contact_id: UUID,
    body: HoSoIn,
    user: dict = Depends(can_quyen("khach.sua")),
    repository: PostgresContactRepository = Depends(get_contact_repository),
    muc: str = Depends(get_muc_tam_nhin),
) -> dict[str, Any]:
    """
    Ghi giá trị các trường tuỳ biến cho một khách.

    Kiểm kiểu ở MÃ, không chỉ ở giao diện — xem
    `agent/core/truong_khach.py`. Chỉ gộp những khoá gửi lên; khoá không
    gửi thì giữ nguyên, để sửa một ô không xoá mất các ô còn lại.

    Chốt kênh TRƯỚC khi ghi: bản cũ chỉ kiểm `khach.sua`, nên nhân viên kênh
    A sửa được hồ sơ khách kênh B chỉ bằng id — và đọc lại toàn bộ `profile`
    trong câu trả lời.
    """
    contact_vis = await _chan_neu_khong_thay(
        repository, contact_id, user, muc=muc, doi_quyen_sua=True
    )
    can_view_pii = bool(contact_vis.get("can_view_pii")) and pham_vi.duoc_xem_noi_dung(
        user, contact_vis, muc=muc
    )
    dinh_nghia = await _danh_sach_truong()
    try:
        sach = truong_khach.kiem_ho_so(dinh_nghia, body.gia_tri)
    except truong_khach.TruongHong as exc:
        raise HTTPException(422, str(exc)) from exc

    tap_pii_explicit = {str(d["ma"]) for d in dinh_nghia if d.get("la_du_lieu_ca_nhan")}
    tap_chua_phan_loai = {
        str(d["ma"])
        for d in dinh_nghia
        if not d.get("la_du_lieu_ca_nhan") and not d.get("da_phan_loai_pii")
    }
    tap_an_toan = {
        str(d["ma"])
        for d in dinh_nghia
        if not d.get("la_du_lieu_ca_nhan") and d.get("da_phan_loai_pii")
    }
    tap_can_che = tap_pii_explicit | tap_chua_phan_loai
    # Khoá gửi lên với giá trị rỗng nghĩa là XOÁ ô ấy — `kiem_ho_so` đã bỏ
    # chúng khỏi `sach`, nên phải trừ riêng, không thì ô rỗng không xoá được.
    xoa = [k for k in body.gia_tri if k not in sach]

    import json
    async with db.pool().acquire() as conn:
        async with conn.transaction():
            hien_tai = await conn.fetchrow(
                f"SELECT id, status, version, profile FROM contacts "
                f"WHERE id = $1 AND status <> 'deleted' "
                f"AND {sql_khong_phai_nhom('contacts')} "
                f"AND {sql_khong_phai_khach_phong_thu('contacts')} FOR UPDATE",
                contact_id,
            )
            if hien_tai is None:
                raise HTTPException(404, "Không tìm thấy khách hàng")
            if hien_tai["status"] != "active":
                raise HTTPException(409, "Hồ sơ khách hàng không ở trạng thái hoạt động để cập nhật.")
            if body.expected_version is not None and int(hien_tai["version"]) != int(body.expected_version):
                raise HTTPException(
                    409,
                    f"Hồ sơ vừa được cập nhật bởi phiên khác (version hiện tại: {hien_tai['version']}, "
                    f"gửi lên: {body.expected_version}).",
                )
            if not can_view_pii:
                prof_cu = hien_tai["profile"]
                if isinstance(prof_cu, str):
                    prof_cu = json.loads(prof_cu)
                prof_cu = dict(prof_cu or {})
                for k_gui, v_gui in body.gia_tri.items():
                    if k_gui in tap_pii_explicit:
                        raise HTTPException(
                            403,
                            "Bạn không có quyền xem dữ liệu định danh (PII) trên kênh này nên không thể thêm, sửa hoặc xóa trường thông tin cá nhân.",
                        )
                    v_cu = prof_cu.get(k_gui)
                    if isinstance(v_cu, str) and v_cu.strip() and khach_hang_360.co_kha_nang_chua_pii_van_ban(v_cu):
                        raise HTTPException(
                            403,
                            "Trường này đang chứa dữ liệu định danh (PII); cần quyền PII trên kênh để chỉnh sửa hoặc xóa.",
                        )
                    if isinstance(v_gui, str) and v_gui.strip() and khach_hang_360.co_kha_nang_chua_pii_van_ban(v_gui):
                        raise HTTPException(
                            403,
                            "Bạn không có quyền PII trên kênh này nên không thể lưu dữ liệu định danh vào trường tùy chỉnh.",
                        )
            ver_moi = int(hien_tai["version"]) + 1
            cap_nhat_ver = {str(k): ver_moi for k in body.gia_tri}
            moi = await conn.fetchval(
                "UPDATE contacts SET profile = (profile - $2::text[]) || $3, "
                "profile_field_versions = COALESCE(profile_field_versions, '{}'::jsonb) || $4::jsonb, "
                "version = version + 1, updated_at = now() WHERE id = $1 RETURNING profile",
                contact_id, xoa, sach, cap_nhat_ver)
            await db.log_event(
                "khach.truong",
                actor=user.get("ten_dang_nhap", "?"),
                ref_id=contact_id,
                conn=conn,
                truong=sorted(body.gia_tri),
            )

    prof_out = json.loads(moi) if isinstance(moi, str) else moi
    return {
        "profile": khach_hang_360.loc_profile_cong_khai(
            prof_out,
            can_view_pii=can_view_pii,
            duoc_xem_noi_dung=True,
            co_quyen_xem_erp=_co_quyen_xem_erp(user),
            ma_truong_pii=tap_can_che,
            ma_truong_an_toan=tap_an_toan,
        )
    }


class TamNhinIn(BaseModel):
    muc: str


# Nhãn và HỆ QUẢ của từng mức, gửi kèm cho dashboard.
#
# Một ô chọn bốn giá trị mà không giải thích thì người ta chọn bừa, rồi
# không hiểu vì sao nhân viên kêu mất khách. Câu giải thích phải đi cùng
# lựa chọn, không nằm trong tài liệu ở đâu đó.
MO_TA_MUC = {
    "tat": ("Không áp dụng",
            "Mọi nhân viên thấy và trả lời được mọi khách trong kênh của "
            "mình, hệt như trước. Giao khách vẫn ghi nhận, chỉ là chưa dùng "
            "để hạn chế ai."),
    "an_noi_dung": ("Thấy tên, không đọc được",
                    "Nhân viên thấy khách của người khác trong danh sách và "
                    "biết ai phụ trách, nhưng không đọc tin nhắn, không thấy "
                    "số điện thoại và email."),
    "chi_doc": ("Đọc được, không trả lời được",
                "Nhân viên đọc đủ hội thoại của khách người khác — tiện bàn "
                "giao ca — nhưng nút gửi bị khoá."),
    "an": ("Ẩn hẳn",
           "Khách của người khác biến mất khỏi danh sách, không mở được, "
           "tìm cũng không ra. Chặt nhất, và cũng là mức dễ làm người trực "
           "tưởng hệ thống mất dữ liệu nhất."),
}


@router_vo_chu.get("/tam-nhin-khach")
async def doc_tam_nhin(
    _q: dict = Depends(can_quyen("cau_hinh.doc")),
) -> dict[str, Any]:
    dang_dat = await pham_vi.doc_muc()
    return {
        "muc": dang_dat,
        "mac_dinh": pham_vi.MUC_MAC_DINH,
        "cac_muc": [
            {"ma": m, "nhan": MO_TA_MUC[m][0], "he_qua": MO_TA_MUC[m][1]}
            for m in pham_vi.MUC_TAM_NHIN
        ],
    }


@router_vo_chu.put("/tam-nhin-khach")
async def dat_tam_nhin(
    body: TamNhinIn,
    nguoi: dict = Depends(can_quyen("nguoi_dung.sua")),
) -> dict[str, Any]:
    """
    Đổi mức tầm nhìn.

    Quyền `nguoi_dung.sua` chứ không `cau_hinh.sua`: đây là một chính sách
    về AI THẤY GÌ, cùng họ với gán vai trò — không phải một tham số vận
    hành như ngưỡng tự tin hay trần chi phí.
    """
    if body.muc not in pham_vi.MUC_TAM_NHIN:
        raise HTTPException(422, (
            f"Mức không hợp lệ: {body.muc!r}. "
            f"Chỉ nhận: {', '.join(pham_vi.MUC_TAM_NHIN)}"))
    await db.execute(
        "INSERT INTO cau_hinh_agent (khoa, gia_tri, sua_boi, sua_luc) "
        "VALUES ($1, $2, $3, now()) "
        "ON CONFLICT (khoa) DO UPDATE SET gia_tri = $2, sua_boi = $3, "
        "sua_luc = now()",
        pham_vi.KHOA_CAU_HINH, body.muc, nguoi.get("ten_dang_nhap", "?"))
    await db.log_event("tam_nhin_khach.dat",
                       actor=nguoi.get("ten_dang_nhap", "?"), muc=body.muc)
    return {"muc": body.muc}


@router_vo_chu.get("/khach-vo-chu")
async def khach_vo_chu(
    limit: int = Query(50, ge=1, le=200),
    _q: dict = Depends(can_quyen("khach.doc")),
) -> dict[str, Any]:
    """
    Khách chưa được giao cho ai.

    Chủ dự án chọn "mọi người thấy, không tự gán chủ", nên khách vô chủ sẽ
    TÍCH LẠI — đó là hệ quả đã biết trước. Chặn bằng mã chứ không bằng lời
    nhắc: endpoint này nuôi một chỉ số thường trực trên trang Ca trực.

    Số đếm và danh sách dùng CHUNG một mệnh đề. Hai định nghĩa "vô chủ" lệch
    nhau là con số nói một đằng, danh sách hiện một nẻo — rồi người ta thôi
    tin cả hai, và thôi nhìn cả hai.
    """
    user_id, is_admin = _scope(_q)
    # Nhóm Zalo không có "chủ" theo nghĩa khách hàng — đếm nó là phình hàng
    # chờ bằng những dòng không ai giao được.
    dieu_kien = ("owner_user_id IS NULL AND status = 'active' AND "
                 + sql_khong_phai_nhom("contacts") + " AND "
                 + sql_khong_phai_khach_phong_thu("contacts"))
    if is_admin:
        tong = await db.fetchrow_chac(
            f"SELECT count(*) AS so, min(first_seen) AS lau_nhat "  # noqa: S608
            f"FROM contacts WHERE {dieu_kien}")
        ds = await db.fetch(
            f"SELECT id, display_name, first_seen, last_seen "      # noqa: S608
            f"FROM contacts WHERE {dieu_kien} "
            f"ORDER BY first_seen LIMIT $1", limit)
    else:
        loc_kenh = (
            " AND EXISTS (SELECT 1 FROM contact_points pt "
            "JOIN account_memberships am ON am.account_id = pt.channel_account_id "
            "AND am.user_id = $1 WHERE pt.contact_id = contacts.id AND "
            + sql_khong_phai_diem_phong_thu("pt") + ")"
        )
        tong = await db.fetchrow_chac(
            f"SELECT count(*) AS so, min(first_seen) AS lau_nhat "  # noqa: S608
            f"FROM contacts WHERE {dieu_kien}{loc_kenh}", user_id)
        ds = await db.fetch(
            f"SELECT id, display_name, first_seen, last_seen "      # noqa: S608
            f"FROM contacts WHERE {dieu_kien}{loc_kenh} "
            f"ORDER BY first_seen LIMIT $2", user_id, limit)
    for d in ds:
        d["id"] = str(d["id"])
        for k in ("first_seen", "last_seen"):
            d[k] = d[k].isoformat()
    lau_nhat = tong["lau_nhat"]
    return {
        "so": tong["so"],
        "ngay_lau_nhat": lau_nhat.isoformat() if lau_nhat else None,
        "khach": ds,
    }
