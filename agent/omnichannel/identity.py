"""Customer 360: resolve danh tính bảo thủ, merge có version, undo LIFO và đồng bộ voucher ngoài PG TX."""
from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import datetime
import json
from typing import Any, Protocol
from uuid import UUID, uuid4

from agent import db
from agent.channels.ten_khach import la_ten_mac_dinh


class IdentityError(RuntimeError):
    """Lỗi nghiệp vụ Customer 360 an toàn để chuyển thành HTTP response."""


class ContactNotFound(IdentityError):
    pass


class ContactConflict(IdentityError):
    pass


class InvalidMerge(IdentityError):
    pass


@dataclass(frozen=True, slots=True)
class ContactPointResolution:
    contact_id: UUID
    contact_point_id: UUID


@dataclass(frozen=True, slots=True)
class MergeResult:
    merge_id: UUID
    source_contact_id: UUID
    target_contact_id: UUID
    status: str


class IdentityTransaction(Protocol):
    async def resolve_contact_point(self, **kwargs) -> Mapping[str, Any]: ...

    async def lock_contacts(
        self, contact_ids: list[UUID]
    ) -> Mapping[UUID, Mapping[str, Any]]: ...

    async def snapshot_contact_refs(self, source_id: UUID) -> dict[str, list[UUID]]: ...

    async def apply_merge(self, **kwargs) -> None: ...

    async def lock_merge(self, merge_id: UUID) -> Mapping[str, Any] | None: ...

    async def apply_unmerge(self, **kwargs) -> None: ...


class IdentityRepository(Protocol):
    def transaction(self): ...


def _giai_ma_dict(raw: Any) -> dict[str, Any]:
    if raw is None:
        return {}
    if isinstance(raw, str):
        try:
            parsed = json.loads(raw)
        except ValueError:
            return {}
        return dict(parsed) if isinstance(parsed, Mapping) else {}
    if isinstance(raw, Mapping):
        return dict(raw)
    return {}


def _chuan_hoa_json(gt: Any) -> Any:
    if isinstance(gt, UUID):
        return str(gt)
    if isinstance(gt, datetime):
        return gt.isoformat()
    if isinstance(gt, Mapping):
        return {str(k): _chuan_hoa_json(v) for k, v in gt.items()}
    if isinstance(gt, (list, tuple, set)):
        return [_chuan_hoa_json(v) for v in gt]
    return gt


_MUC_HAN_CHE_DONG_THUAN: dict[str, int] = {
    "withdrawn": 3,
    "denied": 2,
    "granted": 1,
}


async def dong_bo_voucher_gop_khach_ngoai_tx(
    merge_id: UUID,
    *,
    action: str,
    source_id: UUID,
    target_id: UUID,
    pool_provider: Callable[[], Any] = db.pool,
    adapter: Any = None,
) -> dict[str, Any]:
    """Đồng bộ sổ cái `CSKH Coupon Usage` sang ERPNext bên ngoài giao dịch PostgreSQL (`PG0-03`, `0` HTTP trong PG TX).

    - `action='merge'`: chuyển lượt dùng voucher từ `source_id` sang `target_id` (giữ `original_cskh_contact_id`).
    - `action='unmerge'`: khôi phục lượt dùng voucher của `source_id` (và các hồ sơ con đang gộp vào `source_id`
      trong chuỗi LIFO `A -> B -> C`) về lại `source_id`.
    """
    from agent.core import kho

    if getattr(db, "_pool", None) is None:
        return {"synced": True, "skipped": True}

    if not kho.la_che_do_single_sor_erpnext():
        async with pool_provider().acquire() as conn:
            co_cot = await conn.fetchval(
                "SELECT 1 FROM information_schema.columns "
                "WHERE table_name = 'contact_merges' AND column_name = 'voucher_sync_status'"
            )
            if co_cot:
                await conn.execute(
                    "UPDATE contact_merges SET voucher_sync_status = 'not_required', voucher_sync_error = NULL WHERE id = $1",
                    merge_id,
                )
        return {"synced": True, "skipped": True}

    from agent.commerce import service as commerce_service

    commerce_service.khang_dinh_khong_giu_pg_tx_qua_http(f"sync_coupon_usage_contact_merge:{action}")

    # Nếu hoàn tác một bước chuỗi LIFO (ví dụ `A -> B -> C`, hoàn tác `B <- C`), tìm các hồ sơ con đang `merged` vào `source_id` (`B`)
    # để tách các lượt dùng của `A` khỏi `C` và gắn lại vào `B` mà không làm đổi mã nguồn ERPNext.
    child_source_ids: list[str] = []
    if action == "unmerge":
        async with pool_provider().acquire() as conn_read:
            child_rows = await conn_read.fetch(
                """
                WITH RECURSIVE sub_sources AS (
                    SELECT c.id, 1 AS depth
                    FROM contacts c
                    WHERE c.merged_into = $1 AND c.status = 'merged'
                    UNION
                    SELECT c2.id, ss.depth + 1
                    FROM contacts c2
                    JOIN sub_sources ss ON c2.merged_into = ss.id
                    WHERE c2.status = 'merged' AND ss.depth < 16
                )
                SELECT id FROM sub_sources ORDER BY id ASC
                """,
                source_id,
            )
            child_source_ids = [str(r["id"]) for r in child_rows]

    try:
        erp = await commerce_service.lay_nguon_erpnext_v2(adapter)
        resp = await erp.sync_coupon_usage_contact_merge(
            {
                "idempotency_key": f"c360-{action}:{merge_id}",
                "action": action,
                "source_contact_id": str(source_id),
                "target_contact_id": str(target_id),
            }
        )
        for child_cid in child_source_ids:
            await erp.sync_coupon_usage_contact_merge(
                {
                    "idempotency_key": f"c360-unmerge-sub-rel:{merge_id}:{child_cid}",
                    "action": "unmerge",
                    "source_contact_id": child_cid,
                    "target_contact_id": str(target_id),
                }
            )
            await erp.sync_coupon_usage_contact_merge(
                {
                    "idempotency_key": f"c360-unmerge-sub-rebind:{merge_id}:{child_cid}",
                    "action": "merge",
                    "source_contact_id": child_cid,
                    "target_contact_id": str(source_id),
                }
            )

        async with pool_provider().acquire() as conn_ok:
            await conn_ok.execute(
                """
                UPDATE contact_merges
                SET voucher_sync_status = 'synced',
                    voucher_sync_error = NULL,
                    voucher_synced_at = now()
                WHERE id = $1
                """,
                merge_id,
            )
        return {"synced": True, "skipped": False, "erp_response": resp}
    except Exception as exc:  # noqa: BLE001
        err_msg = f"{type(exc).__name__}: {exc}"[:500]
        async with pool_provider().acquire() as conn_err:
            await conn_err.execute(
                """
                UPDATE contact_merges
                SET voucher_sync_status = 'failed',
                    voucher_sync_error = $2
                WHERE id = $1
                """,
                merge_id,
                err_msg,
            )
        return {"synced": False, "skipped": False, "error": err_msg}


async def bao_dam_dong_bo_voucher_lien_quan_ngoai_tx(
    contact_ids: Sequence[UUID],
    *,
    pool_provider: Callable[[], Any] = db.pool,
    adapter: Any = None,
    fail_closed: bool = True,
) -> None:
    """Đối soát/đồng bộ bù mọi bản ghi `contact_merges` còn `pending`/`failed` của cụm hồ sơ trước khi báo giá, chốt đơn hoặc gộp/tách mới (`PG0-03`)."""
    from agent.core import kho

    cids = [cid for cid in contact_ids if cid is not None]
    if not cids or getattr(db, "_pool", None) is None or not kho.la_che_do_single_sor_erpnext():
        return

    async with pool_provider().acquire() as conn:
        co_cot = await conn.fetchval(
            "SELECT 1 FROM information_schema.columns "
            "WHERE table_name = 'contact_merges' AND column_name = 'voucher_sync_status'"
        )
        if not co_cot:
            return
        pending_rows = await conn.fetch(
            """
            WITH RECURSIVE related_contacts AS (
                SELECT unnest($1::uuid[]) AS cid, 0 AS depth
                UNION
                SELECT c.id, rc.depth + 1
                FROM contacts c
                JOIN related_contacts rc ON c.merged_into = rc.cid
                WHERE rc.depth < 16
            )
            SELECT m.id, m.source_contact_id, m.target_contact_id, m.status
            FROM contact_merges m
            WHERE m.voucher_sync_status IN ('pending', 'failed')
              AND (
                  m.source_contact_id IN (SELECT cid FROM related_contacts)
                  OR m.target_contact_id IN (SELECT cid FROM related_contacts)
              )
            ORDER BY COALESCE(m.reverted_at, m.created_at) ASC, m.id ASC
            """,
            cids,
        )

    for row in pending_rows:
        act = "unmerge" if str(row["status"]) == "reverted" else "merge"
        kq = await dong_bo_voucher_gop_khach_ngoai_tx(
            UUID(str(row["id"])),
            action=act,
            source_id=UUID(str(row["source_contact_id"])),
            target_id=UUID(str(row["target_contact_id"])),
            pool_provider=pool_provider,
            adapter=adapter,
        )
        if not kq.get("synced") and fail_closed:
            raise ContactConflict(
                f"Chưa đồng bộ được sổ cái hạn mức voucher ERPNext cho lịch sử gộp/tách khách ({row['id']}); "
                f"tạm chặn thao tác để bảo vệ hạn mức voucher theo khách hàng (PG0-03): {kq.get('error')}"
            )


class IdentityService:
    def __init__(self, repository: IdentityRepository):
        self._repository = repository

    async def resolve_contact_point(
        self,
        *,
        account_id: UUID,
        external_user_id: str,
        display_name: str = "",
        metadata: Mapping[str, Any] | None = None,
    ) -> ContactPointResolution:
        external = external_user_id.strip()
        if not external:
            raise ValueError("external_user_id không được rỗng")
        async with self._repository.transaction() as tx:
            row = await tx.resolve_contact_point(
                account_id=account_id,
                external_user_id=external,
                display_name=display_name.strip()[:200],
                metadata=dict(metadata or {}),
            )
        return ContactPointResolution(
            contact_id=UUID(str(row["contact_id"])),
            contact_point_id=UUID(str(row["id"])),
        )

    async def merge_contacts(
        self,
        *,
        source_id: UUID,
        target_id: UUID,
        actor_id: UUID,
        reason: str,
        expected_source_version: int,
        expected_target_version: int,
    ) -> MergeResult:
        reason = reason.strip()
        if source_id == target_id:
            raise InvalidMerge("không thể merge một contact vào chính nó")
        if not reason:
            raise InvalidMerge("merge contact bắt buộc có lý do")
        if expected_source_version < 1 or expected_target_version < 1:
            raise InvalidMerge("version contact không hợp lệ")

        if hasattr(self._repository, "before_merge_reconcile_vouchers"):
            await self._repository.before_merge_reconcile_vouchers([source_id, target_id])

        merge_id = uuid4()
        async with self._repository.transaction() as tx:
            contacts = await tx.lock_contacts(sorted([source_id, target_id], key=str))
            if source_id not in contacts or target_id not in contacts:
                raise ContactNotFound("không tìm thấy contact nguồn hoặc đích")
            source = contacts[source_id]
            target = contacts[target_id]
            if source["status"] != "active" or target["status"] != "active":
                raise InvalidMerge("chỉ merge được hai contact đang active")
            # Nhóm Zalo không phải một người (mục 9.7). Gộp nhóm vào hồ sơ
            # một thành viên là trộn lịch sử cả nhóm vào trí nhớ riêng của
            # họ. Chặn ở dịch vụ: route nào gọi tới cũng không lọt.
            if source.get("la_nhom") or target.get("la_nhom"):
                raise InvalidMerge(
                    "nhóm Zalo không phải một khách hàng — không gộp được")
            if (
                int(source["version"]) != expected_source_version
                or int(target["version"]) != expected_target_version
            ):
                raise ContactConflict("contact đã thay đổi; tải lại preview trước khi merge")

            snapshot = await tx.snapshot_contact_refs(source_id)
            await tx.apply_merge(
                merge_id=merge_id,
                source_id=source_id,
                target_id=target_id,
                actor_id=actor_id,
                reason=reason,
                source_version=expected_source_version,
                target_version=expected_target_version,
                snapshot=snapshot,
            )

        if hasattr(self._repository, "after_merge_sync_vouchers"):
            await self._repository.after_merge_sync_vouchers(
                merge_id=merge_id,
                source_id=source_id,
                target_id=target_id,
            )
        return MergeResult(merge_id, source_id, target_id, "active")

    async def unmerge_contact(
        self,
        *,
        merge_id: UUID,
        actor_id: UUID,
        reason: str,
    ) -> MergeResult:
        reason = reason.strip()
        if not reason:
            raise InvalidMerge("unmerge bắt buộc có lý do")

        if hasattr(self._repository, "before_unmerge_reconcile_vouchers"):
            await self._repository.before_unmerge_reconcile_vouchers(merge_id)

        async with self._repository.transaction() as tx:
            merge = await tx.lock_merge(merge_id)
            if merge is None:
                raise ContactNotFound("không tìm thấy lịch sử merge")
            if merge["status"] != "active":
                raise InvalidMerge("merge này đã được hoàn tác")
            source_id = UUID(str(merge["source_contact_id"]))
            target_id = UUID(str(merge["target_contact_id"]))
            contacts = await tx.lock_contacts(sorted([source_id, target_id], key=str))
            if source_id not in contacts or target_id not in contacts:
                raise ContactNotFound("contact của merge không còn tồn tại")
            source = contacts[source_id]
            target = contacts[target_id]
            if source["status"] != "merged" or source.get("merged_into") != target_id:
                raise ContactConflict("trạng thái contact không còn khớp snapshot merge")
            if target.get("status", "active") != "active":
                raise ContactConflict(
                    "hồ sơ đích của lần gộp này không còn ở trạng thái hoạt động — bắt buộc hoàn tác theo thứ tự LIFO từ lần gộp mới nhất"
                )
            await tx.apply_unmerge(merge=merge, actor_id=actor_id, reason=reason)

        if hasattr(self._repository, "after_unmerge_sync_vouchers"):
            await self._repository.after_unmerge_sync_vouchers(
                merge_id=merge_id,
                source_id=source_id,
                target_id=target_id,
            )
        return MergeResult(merge_id, source_id, target_id, "reverted")


class PostgresIdentityTransaction:
    def __init__(self, connection):
        self._connection = connection

    async def resolve_contact_point(
        self,
        *,
        account_id: UUID,
        external_user_id: str,
        display_name: str,
        metadata: Mapping[str, Any],
    ) -> Mapping[str, Any]:
        lock_key = f"contact-point:{account_id}:{external_user_id}"
        await self._connection.execute(
            "SELECT pg_advisory_xact_lock(hashtextextended($1, 0))", lock_key
        )
        row = await self._connection.fetchrow(
            """
            SELECT point.id, point.contact_id
            FROM contact_points point
            WHERE point.channel_account_id = $1 AND point.external_user_id = $2
            FOR UPDATE
            """,
            account_id,
            external_user_id,
        )
        if row is None:
            co_ten_that = not la_ten_mac_dinh(display_name)
            meta_goc = dict(metadata)
            if co_ten_that and display_name:
                meta_goc.setdefault("platform_display_name", display_name)
            contact = await self._connection.fetchrow(
                """
                INSERT INTO contacts (display_name, profile)
                VALUES ($1, $2) RETURNING id
                """,
                display_name or "Khách",
                {"created_from": "inbound"},
            )
            row = await self._connection.fetchrow(
                """
                INSERT INTO contact_points (
                    contact_id, channel_account_id, external_user_id,
                    handle, metadata
                ) VALUES ($1,$2,$3,$4,$5)
                RETURNING id, contact_id
                """,
                contact["id"],
                account_id,
                external_user_id,
                display_name or None,
                meta_goc,
            )
        else:
            # Tên giữ chỗ ("Khách Zalo", "Nhóm Zalo …ab12") KHÔNG đè tên đã
            # biết — ở cả handle lẫn hồ sơ. Danh sách lấy từ `ten_khach`, một
            # chỗ cho cả hệ thống: bản viết tay trong SQL trước đây thiếu
            # "Khách Facebook", và handle thì bị đè bởi bất cứ chuỗi khác rỗng.
            # QD-01 (WP-CM-04): Khi nhân viên đã chủ động sửa tên trên Customer 360
            # (`display_name_manual = TRUE`), webhook tin nhắn đến tuyệt đối KHÔNG ghi đè
            # `contacts.display_name`, nhưng vẫn lưu tên hiển thị từ nền tảng tại
            # `contact_points.handle` và `contact_points.metadata.platform_display_name`.
            co_ten_that = not la_ten_mac_dinh(display_name)
            meta_cap_nhat = dict(metadata)
            if co_ten_that and display_name:
                meta_cap_nhat["platform_display_name"] = display_name
            await self._connection.execute(
                """
                UPDATE contact_points
                SET handle = CASE WHEN $5 THEN $3 ELSE handle END,
                    metadata = metadata || $4::jsonb,
                    last_seen = now(), updated_at = now()
                WHERE id = $1 AND channel_account_id = $2
                """,
                row["id"],
                account_id,
                display_name,
                meta_cap_nhat,
                co_ten_that,
            )
            # F-04: Chỉ tăng `contacts.version` và `updated_at` khi `display_name` thực sự thay đổi;
            # tin nhắn đến chỉ cập nhật `last_seen` tuyệt đối không làm nhảy version khiến nhân viên đang sửa hồ sơ bị lỗi 409 giả.
            await self._connection.execute(
                """
                UPDATE contacts
                SET display_name = CASE
                        WHEN NOT COALESCE(display_name_manual, FALSE) AND $3 THEN $2
                        ELSE display_name
                    END,
                    version = CASE
                        WHEN NOT COALESCE(display_name_manual, FALSE) AND $3 AND display_name IS DISTINCT FROM $2
                            THEN version + 1
                        ELSE version
                    END,
                    updated_at = CASE
                        WHEN NOT COALESCE(display_name_manual, FALSE) AND $3 AND display_name IS DISTINCT FROM $2
                            THEN now()
                        ELSE updated_at
                    END,
                    last_seen = now()
                WHERE id = $1
                """,
                row["contact_id"],
                display_name,
                co_ten_that,
            )
        return row

    async def lock_contacts(self, contact_ids: list[UUID]):
        from agent.core.lien_he_nhom import sql_la_nhom

        rows = await self._connection.fetch(
            f"SELECT *, {sql_la_nhom('contacts')} AS la_nhom FROM contacts "
            "WHERE id = ANY($1::uuid[]) ORDER BY id FOR UPDATE",
            contact_ids,
        )
        return {row["id"]: dict(row) for row in rows}

    async def snapshot_contact_refs(self, source_id: UUID) -> dict[str, list[UUID]]:
        point_rows = await self._connection.fetch(
            "SELECT id FROM contact_points WHERE contact_id = $1 ORDER BY id FOR UPDATE",
            source_id,
        )
        conversation_rows = await self._connection.fetch(
            "SELECT id FROM conversations WHERE contact_id = $1 ORDER BY id FOR UPDATE",
            source_id,
        )
        return {
            "contact_point_ids": [row["id"] for row in point_rows],
            "conversation_ids": [row["id"] for row in conversation_rows],
        }

    @staticmethod
    def _json_snapshot(snapshot: Mapping[str, Any]) -> dict[str, Any]:
        return _chuan_hoa_json(dict(snapshot))

    async def _chan_neu_co_giao_dich_don_dang_bay(self, contact_ids: list[UUID]) -> None:
        """Chặn gộp/tách khi khách đang có lệnh thương mại đang xử lý hoặc chờ đối soát ERPNext (`PG0-03`)."""
        co_cmd_bang = await self._connection.fetchval(
            "SELECT to_regclass('public.commerce_commands') IS NOT NULL"
        )
        if not co_cmd_bang:
            return
        dang_bay = await self._connection.fetchrow(
            """
            SELECT COALESCE(o.ma_don, cc.cskh_order_id, cc.id::text) AS ma_don,
                   COALESCE(cc.status, o.trang_thai_dong_bo) AS tt
            FROM commerce_commands cc
            LEFT JOIN orders o ON o.id = cc.order_id
            WHERE cc.status IN ('dispatched', 'in_flight', 'unknown_timeout', 'pending_reconcile')
              AND (
                  cc.contact_id = ANY($1::uuid[])
                  OR o.contact_id = ANY($1::uuid[])
                  OR EXISTS (
                      SELECT 1 FROM conversations cv
                      WHERE cv.id = COALESCE(cc.conversation_id, o.conversation_id)
                        AND cv.contact_id = ANY($1::uuid[])
                  )
              )
            UNION ALL
            SELECT o2.ma_don, o2.trang_thai_dong_bo AS tt
            FROM orders o2
            WHERE (
                o2.contact_id = ANY($1::uuid[])
                OR EXISTS (
                    SELECT 1 FROM conversations cv2
                    WHERE cv2.id = o2.conversation_id AND cv2.contact_id = ANY($1::uuid[])
                )
            )
              AND COALESCE(o2.trang_thai_dong_bo, '') IN ('dang_xu_ly', 'chua_ro_ket_qua', 'cho_doi_soat')
            LIMIT 1
            """,
            contact_ids,
        )
        if dang_bay is not None:
            raise ContactConflict(
                f"Khách hàng đang có đơn hàng «{dang_bay['ma_don']}» đang xử lý hoặc chờ đối soát ERPNext "
                f"({dang_bay['tt']}); vui lòng hoàn tất đối soát trước khi gộp hoặc hoàn tác gộp."
            )

    async def apply_merge(
        self,
        *,
        merge_id: UUID,
        source_id: UUID,
        target_id: UUID,
        actor_id: UUID,
        reason: str,
        source_version: int,
        target_version: int,
        snapshot: Mapping[str, Any],
    ) -> None:
        from agent.core import ho_so_khach, khach_hang_360, kho, lien_ket_erp_khach, truong_khach

        await self._chan_neu_co_giao_dich_don_dang_bay([source_id, target_id])

        src_row = await self._connection.fetchrow(
            "SELECT * FROM contacts WHERE id = $1 FOR UPDATE",
            source_id,
        )
        dst_row = await self._connection.fetchrow(
            "SELECT * FROM contacts WHERE id = $1 FOR UPDATE",
            target_id,
        )
        if src_row is None or dst_row is None:
            raise ContactNotFound("không tìm thấy contact nguồn hoặc đích")

        # 1. Nhãn khách đi theo HỒ SƠ (0056): chỉ chép nhãn đích chưa có để hoàn tác gỡ đúng phần chép thêm.
        nhan_them = await self._connection.fetch(
            "INSERT INTO khach_gan_nhan (contact_id, nhan_id, gan_boi, gan_luc) "
            "SELECT $2, nhan_id, gan_boi, gan_luc FROM khach_gan_nhan "
            "WHERE contact_id = $1 ON CONFLICT DO NOTHING RETURNING nhan_id",
            source_id,
            target_id,
        )

        # 2. Đơn hàng & Báo giá (`orders.contact_id`, `quote_snapshots.contact_id`)
        #    Tuyệt đối KHÔNG thay đổi `orders.erp_customer_id`, `orders.erp_ma_don` hay chứng từ kế toán!
        moved_orders = await self._connection.fetch(
            "SELECT id, erp_customer_id, applied_policy_code, applied_voucher_code "
            "FROM orders WHERE contact_id = $1 ORDER BY id FOR UPDATE",
            source_id,
        )
        moved_order_ids = [r["id"] for r in moved_orders]
        moved_orders_meta = {
            str(r["id"]): {
                "had_voucher": bool(r.get("applied_policy_code") or r.get("applied_voucher_code")),
                "erp_customer_id_before": str(r.get("erp_customer_id") or "").strip() or None,
            }
            for r in moved_orders
        }

        co_bang_quote = bool(
            await self._connection.fetchval("SELECT to_regclass('public.quote_snapshots') IS NOT NULL")
        )
        moved_quote_tokens: list[str] = []
        if co_bang_quote:
            q_rows = await self._connection.fetch(
                "SELECT quote_token FROM quote_snapshots WHERE contact_id = $1 ORDER BY quote_token FOR UPDATE",
                source_id,
            )
            moved_quote_tokens = [str(r["quote_token"]) for r in q_rows]

        # 3. Ghi chú nội bộ (`contact_notes`) — chỉ lưu UUID & mốc `updated_at` vào snapshot, không lưu nội dung `body`!
        note_rows = await self._connection.fetch(
            "SELECT id, updated_at FROM contact_notes WHERE contact_id = $1 ORDER BY id FOR UPDATE",
            source_id,
        )
        notes_step = [
            {
                "note_id": str(r["id"]),
                "updated_at_before": r["updated_at"].isoformat() if r.get("updated_at") else None,
            }
            for r in note_rows
        ]

        # 4. Sổ địa chỉ (`contact_addresses` — tái sử dụng helper Phase 1 `chuan_bi_snapshot_gop_dia_chi`)
        co_bang_addr = bool(
            await self._connection.fetchval("SELECT to_regclass('public.contact_addresses') IS NOT NULL")
        )
        addr_step: dict[str, Any] = {"merge_id": str(merge_id), "moved_addresses": []}
        if co_bang_addr:
            src_addrs = [
                dict(r)
                for r in await self._connection.fetch(
                    "SELECT * FROM contact_addresses WHERE contact_id = $1 ORDER BY is_default DESC, created_at ASC, id ASC FOR UPDATE",
                    source_id,
                )
            ]
            dst_addrs = [
                dict(r)
                for r in await self._connection.fetch(
                    "SELECT * FROM contact_addresses WHERE contact_id = $1 ORDER BY is_default DESC, created_at ASC, id ASC FOR UPDATE",
                    target_id,
                )
            ]
            addr_step = khach_hang_360.chuan_bi_snapshot_gop_dia_chi(
                merge_id=merge_id,
                source_contact_id=source_id,
                target_contact_id=target_id,
                source_addresses=src_addrs,
                target_addresses=dst_addrs,
            )

        # 5. Liên kết ERPNext `1:N` (`contact_erp_links` — tái sử dụng helper Phase 1 `chuan_bi_snapshot_gop_lien_ket_erp`)
        co_bang_erp = bool(
            await self._connection.fetchval("SELECT to_regclass('public.contact_erp_links') IS NOT NULL")
        )
        erp_step: dict[str, Any] = {"merge_id": str(merge_id), "moved_links": [], "target_primary_before": None}
        effective_primary_erp: str | None = None
        if co_bang_erp:
            src_links = [
                dict(r)
                for r in await self._connection.fetch(
                    "SELECT * FROM contact_erp_links WHERE contact_id = $1 AND status = 'active' "
                    "ORDER BY is_primary DESC, created_at ASC, id ASC FOR UPDATE",
                    source_id,
                )
            ]
            dst_links = [
                dict(r)
                for r in await self._connection.fetch(
                    "SELECT * FROM contact_erp_links WHERE contact_id = $1 AND status = 'active' "
                    "ORDER BY is_primary DESC, created_at ASC, id ASC FOR UPDATE",
                    target_id,
                )
            ]
            erp_step = lien_ket_erp_khach.chuan_bi_snapshot_gop_lien_ket_erp(
                merge_id=merge_id,
                source_contact_id=source_id,
                target_contact_id=target_id,
                source_active_links=src_links,
                target_active_links=dst_links,
            )
            effective_primary_erp = erp_step.get("target_primary_before") or next(
                (
                    str(item["erp_customer_id"])
                    for item in erp_step.get("moved_links", ())
                    if item.get("is_primary_after_merge")
                ),
                None,
            )

        # 6. Trường tùy chỉnh `contacts.profile` & trường cơ bản `phone`/`email` còn trống (tái sử dụng helper Phase 1)
        dinh_nghia_truong = [
            dict(r)
            for r in await self._connection.fetch("SELECT ma, nhan, kieu FROM truong_khach ORDER BY thu_tu, ma")
        ]
        src_prof = _giai_ma_dict(src_row.get("profile"))
        dst_prof = _giai_ma_dict(dst_row.get("profile"))
        co_cot_fver = "profile_field_versions" in dst_row
        src_fver = (
            {str(k): int(v) for k, v in _giai_ma_dict(src_row.get("profile_field_versions")).items()}
            if co_cot_fver
            else {}
        )
        dst_fver = (
            {str(k): int(v) for k, v in _giai_ma_dict(dst_row.get("profile_field_versions")).items()}
            if co_cot_fver
            else {}
        )
        target_ver_after = int(target_version) + 1
        prof_plan = truong_khach.chuan_bi_gop_profile_truong_khach(
            src_prof,
            dst_prof,
            dinh_nghia_truong,
            merge_id=str(merge_id),
            source_contact_id=str(source_id),
            target_contact_id=str(target_id),
            source_version=int(source_version),
            target_version_after_merge=target_ver_after,
            source_field_versions=src_fver,
            target_field_versions=dst_fver,
        )
        merged_target_profile = dict(prof_plan["merged_target_profile"])
        if effective_primary_erp:
            merged_target_profile["erp_customer_id"] = effective_primary_erp

        phone_copied = (not dst_row.get("phone")) and bool(src_row.get("phone"))
        email_copied = (not dst_row.get("email")) and bool(src_row.get("email"))
        new_target_phone = src_row["phone"] if phone_copied else dst_row.get("phone")
        new_target_email = src_row["email"] if email_copied else dst_row.get("email")
        basic_fields_step = {
            "phone_copied": phone_copied,
            "email_copied": email_copied,
            "target_version_after_merge": target_ver_after,
        }

        # 7. Đồng thuận dữ liệu (`contact_consents` — quy tắc bảo thủ hai chiều: KHÔNG TỰ MỞ RỘNG QUYỀN KHAI THÁC!)
        src_acc_rows = await self._connection.fetch(
            "SELECT DISTINCT channel_account_id FROM contact_points WHERE contact_id = $1",
            source_id,
        )
        dst_acc_rows = await self._connection.fetch(
            "SELECT DISTINCT channel_account_id FROM contact_points WHERE contact_id = $1",
            target_id,
        )
        src_account_ids = [r["channel_account_id"] for r in src_acc_rows if r.get("channel_account_id")]
        dst_account_ids = [r["channel_account_id"] for r in dst_acc_rows if r.get("channel_account_id")]

        src_consents = [
            dict(r)
            for r in await self._connection.fetch(
                "SELECT * FROM contact_consents WHERE contact_id = $1 ORDER BY id FOR UPDATE",
                source_id,
            )
        ]
        dst_consents = [
            dict(r)
            for r in await self._connection.fetch(
                "SELECT * FROM contact_consents WHERE contact_id = $1 ORDER BY id FOR UPDATE",
                target_id,
            )
        ]
        src_by_key: dict[tuple[str | None, str], dict[str, Any]] = {
            (str(r["account_id"]) if r.get("account_id") else None, str(r["purpose"])): r
            for r in src_consents
        }
        dst_by_key: dict[tuple[str | None, str], dict[str, Any]] = {
            (str(r["account_id"]) if r.get("account_id") else None, str(r["purpose"])): r
            for r in dst_consents
        }
        moved_consent_ids: list[str] = []
        target_overridden_consents: list[dict[str, Any]] = []
        inserted_restrictive_ids: list[dict[str, Any]] = []
        target_narrowed_null_consents: list[dict[str, Any]] = []

        for sc in src_consents:
            acc_key = str(sc["account_id"]) if sc.get("account_id") else None
            purp = str(sc["purpose"])
            sc_status = str(sc["status"])
            tc = dst_by_key.get((acc_key, purp))

            if acc_key is not None:
                if tc is None:
                    await self._connection.execute(
                        "UPDATE contact_consents SET contact_id = $2 WHERE id = $1",
                        sc["id"],
                        target_id,
                    )
                    moved_consent_ids.append(str(sc["id"]))
                else:
                    tc_status = str(tc["status"])
                    if _MUC_HAN_CHE_DONG_THUAN.get(sc_status, 0) > _MUC_HAN_CHE_DONG_THUAN.get(tc_status, 0):
                        upd_ts = await self._connection.fetchval(
                            "UPDATE contact_consents SET status = $2, updated_at = now() WHERE id = $1 RETURNING updated_at",
                            tc["id"],
                            sc_status,
                        )
                        target_overridden_consents.append(
                            {
                                "consent_id": str(tc["id"]),
                                "prev_status": tc_status,
                                "applied_status": sc_status,
                                "updated_at_at_merge": upd_ts.isoformat() if upd_ts else None,
                            }
                        )
            else:
                # Consent cấp toàn hồ sơ (`account_id IS NULL`) của `source`:
                # - Nếu `source` là `granted`, KHÔNG tự chép sang `target` (tránh mở rộng đồng thuận sang kênh chưa xin phép).
                # - Nếu `source` đã rút lại/từ chối (`withdrawn`/`denied`), bắt buộc áp mức hạn chế lên `target` để bảo vệ dữ liệu đã gộp.
                if sc_status in ("withdrawn", "denied"):
                    if tc is None:
                        ins_row = await self._connection.fetchrow(
                            """
                            INSERT INTO contact_consents (
                                contact_id, account_id, purpose, status, source, evidence, captured_by
                            ) VALUES ($1, NULL, $2, $3, 'merge_restrictive_guard', '{}'::jsonb, $4)
                            RETURNING id, updated_at
                            """,
                            target_id,
                            purp,
                            sc_status,
                            actor_id,
                        )
                        inserted_restrictive_ids.append(
                            {
                                "consent_id": str(ins_row["id"]),
                                "status_at_merge": sc_status,
                                "source_tag": "merge_restrictive_guard",
                                "updated_at_at_merge": ins_row["updated_at"].isoformat() if ins_row["updated_at"] else None,
                            }
                        )
                        dst_by_key[(None, purp)] = {"id": ins_row["id"], "status": sc_status}
                    else:
                        tc_status = str(tc["status"])
                        if _MUC_HAN_CHE_DONG_THUAN.get(sc_status, 0) > _MUC_HAN_CHE_DONG_THUAN.get(tc_status, 0):
                            upd_ts = await self._connection.fetchval(
                                "UPDATE contact_consents SET status = $2, updated_at = now() WHERE id = $1 RETURNING updated_at",
                                tc["id"],
                                sc_status,
                            )
                            target_overridden_consents.append(
                                {
                                    "consent_id": str(tc["id"]),
                                    "prev_status": tc_status,
                                    "applied_status": sc_status,
                                    "updated_at_at_merge": upd_ts.isoformat() if upd_ts else None,
                                }
                            )
                            tc["status"] = sc_status

        # Chiều đối xứng: nếu `target` đang có consent `granted` cấp `account_id IS NULL`, nhưng `source` thiếu consent
        # (hoặc không `granted` đủ trên các kênh mới gộp vào), thu hẹp `granted` của `target` về đúng các `channel_account_id`
        # ban đầu của `target` để phép gộp KHÔNG tự động mở rộng đồng thuận sang các kênh của `source`!
        for tc in dst_consents:
            if tc.get("account_id") is not None or str(tc.get("status") or "") != "granted":
                continue
            purp = str(tc["purpose"])
            sc_null = src_by_key.get((None, purp))
            source_all_granted = (sc_null is not None and str(sc_null.get("status")) == "granted") or (
                bool(src_account_ids)
                and all(
                    str((src_by_key.get((str(s_acc), purp)) or {}).get("status") or "") == "granted"
                    for s_acc in src_account_ids
                )
            )
            if source_all_granted:
                continue
            narrowed_acc_cids: list[dict[str, Any]] = []
            for d_acc in dst_account_ids:
                d_acc_str = str(d_acc)
                if (d_acc_str, purp) not in dst_by_key:
                    ins_d = await self._connection.fetchrow(
                        """
                        INSERT INTO contact_consents (
                            contact_id, account_id, purpose, status, source, evidence, captured_by
                        ) VALUES ($1, $2, $3, 'granted', 'merge_scope_narrowed', '{}'::jsonb, $4)
                        RETURNING id, updated_at
                        """,
                        target_id,
                        d_acc,
                        purp,
                        actor_id,
                    )
                    narrowed_acc_cids.append(
                        {
                            "consent_id": str(ins_d["id"]),
                            "updated_at_at_merge": ins_d["updated_at"].isoformat() if ins_d["updated_at"] else None,
                        }
                    )
                    dst_by_key[(d_acc_str, purp)] = {"id": ins_d["id"], "status": "granted"}
            await self._connection.execute("DELETE FROM contact_consents WHERE id = $1", tc["id"])
            target_narrowed_null_consents.append(
                {
                    "purpose": purp,
                    "prev_source": str(tc.get("source") or "manual"),
                    "narrowed_account_consents": narrowed_acc_cids,
                }
            )

        consents_step = {
            "moved_consent_ids": moved_consent_ids,
            "target_overridden": target_overridden_consents,
            "inserted_restrictive": inserted_restrictive_ids,
            "target_narrowed_null_consents": target_narrowed_null_consents,
        }

        # 8. Trí nhớ AI đa kênh (`ho_so_khach`)
        ai_memory_step = await ho_so_khach.gop_ghi_nho_khach_trong_tx(
            self._connection,
            merge_id=merge_id,
            source_id=source_id,
            target_id=target_id,
        )

        # Tổng hợp snapshot bước merge (0 lưu PII địa chỉ / SĐT / email / nội dung ghi chú)
        full_snapshot = {
            **dict(snapshot),
            "khach_nhan_ids": [row["nhan_id"] for row in nhan_them],
            "moved_order_ids": moved_order_ids,
            "moved_orders_meta": moved_orders_meta,
            "moved_quote_tokens": moved_quote_tokens,
            "notes_step": notes_step,
            "addresses_step": addr_step,
            "erp_links_step": erp_step,
            "custom_fields_step": prof_plan["snapshot"],
            "basic_fields_step": basic_fields_step,
            "consents_step": consents_step,
            "ai_memory_step": ai_memory_step,
        }

        co_cot_voucher_sync = bool(
            await self._connection.fetchval(
                "SELECT 1 FROM information_schema.columns "
                "WHERE table_name = 'contact_merges' AND column_name = 'voucher_sync_status'"
            )
        )
        voucher_sync_init = "pending" if kho.la_che_do_single_sor_erpnext() else "not_required"
        snap_json_str = json.dumps(self._json_snapshot(full_snapshot), ensure_ascii=False)

        if co_cot_voucher_sync:
            await self._connection.execute(
                """
                INSERT INTO contact_merges (
                    id, source_contact_id, target_contact_id, actor_id, reason,
                    expected_source_version, expected_target_version, snapshot, voucher_sync_status
                ) VALUES ($1,$2,$3,$4,$5,$6,$7,$8::text::jsonb,$9)
                """,
                merge_id,
                source_id,
                target_id,
                actor_id,
                reason,
                source_version,
                target_version,
                snap_json_str,
                voucher_sync_init,
            )
        else:
            await self._connection.execute(
                """
                INSERT INTO contact_merges (
                    id, source_contact_id, target_contact_id, actor_id, reason,
                    expected_source_version, expected_target_version, snapshot
                ) VALUES ($1,$2,$3,$4,$5,$6,$7,$8::text::jsonb)
                """,
                merge_id,
                source_id,
                target_id,
                actor_id,
                reason,
                source_version,
                target_version,
                snap_json_str,
            )

        # Thực thi cập nhật các bảng con sang `target_id`
        await self._connection.execute(
            "UPDATE contact_points SET contact_id = $2, updated_at = now() "
            "WHERE id = ANY($1::uuid[]) AND contact_id = $3",
            list(snapshot["contact_point_ids"]),
            target_id,
            source_id,
        )
        await self._connection.execute(
            "UPDATE conversations SET contact_id = $2, updated_at = now() "
            "WHERE id = ANY($1::uuid[]) AND contact_id = $3",
            list(snapshot["conversation_ids"]),
            target_id,
            source_id,
        )
        if moved_order_ids:
            await self._connection.execute(
                "UPDATE orders SET contact_id = $2, updated_at = now() "
                "WHERE id = ANY($1::uuid[]) AND contact_id = $3",
                moved_order_ids,
                target_id,
                source_id,
            )
        if co_bang_quote and moved_quote_tokens:
            await self._connection.execute(
                "UPDATE quote_snapshots SET contact_id = $2, updated_at = now() "
                "WHERE quote_token = ANY($1::text[]) AND contact_id = $3",
                moved_quote_tokens,
                target_id,
                source_id,
            )
        if note_rows:
            await self._connection.execute(
                "UPDATE contact_notes SET contact_id = $2 WHERE id = ANY($1::uuid[]) AND contact_id = $3",
                [r["id"] for r in note_rows],
                target_id,
                source_id,
            )
        if co_bang_addr:
            for item in addr_step.get("moved_addresses", ()):
                meta_patch = json.dumps(
                    {
                        "origin_contact_id": item["origin_contact_id"],
                        "source_merge_id": str(merge_id),
                    },
                    ensure_ascii=False,
                )
                await self._connection.execute(
                    """
                    UPDATE contact_addresses
                    SET contact_id = $2,
                        is_default = $3,
                        version = $4,
                        metadata = COALESCE(metadata, '{}'::jsonb) || $5::text::jsonb,
                        updated_at = now()
                    WHERE id = $1 AND contact_id = $6
                    """,
                    UUID(str(item["address_id"])),
                    target_id,
                    bool(item["is_default_after_merge"]),
                    int(item["version_after_merge"]),
                    meta_patch,
                    source_id,
                )
        if co_bang_erp:
            for item in erp_step.get("moved_links", ()):
                await self._connection.execute(
                    """
                    UPDATE contact_erp_links
                    SET contact_id = $2,
                        is_primary = $3,
                        source_merge_id = $4,
                        link_source = 'contact_merge',
                        updated_at = now()
                    WHERE id = $1 AND contact_id = $5
                    """,
                    UUID(str(item["link_id"])),
                    target_id,
                    bool(item["is_primary_after_merge"]),
                    merge_id,
                    source_id,
                )

        await self._connection.execute(
            """
            UPDATE contacts SET status = 'merged', merged_into = $2,
                version = version + 1, updated_at = now()
            WHERE id = $1
            """,
            source_id,
            target_id,
        )
        if co_cot_fver:
            await self._connection.execute(
                """
                UPDATE contacts
                SET phone = $2,
                    email = $3,
                    profile = $4::text::jsonb,
                    profile_field_versions = $5::text::jsonb,
                    version = version + 1,
                    updated_at = now()
                WHERE id = $1
                """,
                target_id,
                new_target_phone,
                new_target_email,
                json.dumps(merged_target_profile, ensure_ascii=False),
                json.dumps(prof_plan["merged_target_field_versions"], ensure_ascii=False),
            )
        else:
            await self._connection.execute(
                """
                UPDATE contacts
                SET phone = $2,
                    email = $3,
                    profile = $4::text::jsonb,
                    version = version + 1,
                    updated_at = now()
                WHERE id = $1
                """,
                target_id,
                new_target_phone,
                new_target_email,
                json.dumps(merged_target_profile, ensure_ascii=False),
            )

        await self._connection.execute(
            "INSERT INTO events (kind, actor, ref_id, detail) "
            "VALUES ('contact.merged',$1,$2,$3::text::jsonb)",
            str(actor_id),
            merge_id,
            json.dumps(
                {
                    "source_id": str(source_id),
                    "target_id": str(target_id),
                    "reason": reason,
                    "nhan_chep": [str(row["nhan_id"]) for row in nhan_them],
                    "moved_orders": len(moved_order_ids),
                    "moved_addresses": len(addr_step.get("moved_addresses", ())),
                    "moved_erp_links": len(erp_step.get("moved_links", ())),
                    "moved_ai_memory_rows": len(ai_memory_step.get("moved_rows", ())),
                },
                ensure_ascii=False,
            ),
        )

    async def lock_merge(self, merge_id: UUID):
        row = await self._connection.fetchrow(
            "SELECT * FROM contact_merges WHERE id = $1 FOR UPDATE", merge_id
        )
        return dict(row) if row else None

    async def apply_unmerge(
        self,
        *,
        merge: Mapping[str, Any],
        actor_id: UUID,
        reason: str,
    ) -> None:
        from agent.core import ho_so_khach, khach_hang_360, kho, lien_ket_erp_khach, truong_khach

        merge_id = UUID(str(merge["id"]))
        source_id = UUID(str(merge["source_contact_id"]))
        target_id = UUID(str(merge["target_contact_id"]))
        snapshot = _giai_ma_dict(merge["snapshot"])
        merge_created_at = merge.get("created_at")

        await self._chan_neu_co_giao_dich_don_dang_bay([source_id, target_id])

        src_row = await self._connection.fetchrow(
            "SELECT * FROM contacts WHERE id = $1 FOR UPDATE",
            source_id,
        )
        dst_row = await self._connection.fetchrow(
            "SELECT * FROM contacts WHERE id = $1 FOR UPDATE",
            target_id,
        )
        if src_row is None or dst_row is None:
            raise ContactNotFound("contact của merge không còn tồn tại")

        point_ids = [UUID(str(value)) for value in snapshot.get("contact_point_ids", [])]
        conversation_ids = [UUID(str(value)) for value in snapshot.get("conversation_ids", [])]

        current_points = await self._connection.fetch(
            "SELECT id FROM contact_points WHERE id = ANY($1::uuid[]) AND contact_id = $2",
            point_ids,
            target_id,
        )
        if {row["id"] for row in current_points} != set(point_ids):
            raise ContactConflict("một số danh tính kênh đã đổi sau merge — cần đối soát thủ công")

        # Nếu có hội thoại trong snapshot bị gắn sang contact thứ ba khác `target_id` -> chặn đối soát;
        # còn nếu hội thoại đã bị xóa theo thời hạn lưu trữ (`deleted`), không khóa cứng unmerge.
        stray_conversations = await self._connection.fetch(
            "SELECT id FROM conversations WHERE id = ANY($1::uuid[]) AND contact_id IS DISTINCT FROM $2",
            conversation_ids,
            target_id,
        )
        if stray_conversations:
            raise ContactConflict("một số hội thoại đã đổi hồ sơ sở hữu sau merge — cần đối soát thủ công")

        # Thu thập cả các hội thoại phát sinh sau merge trên các `contact_point` của `source_id`
        post_merge_src_convs = await self._connection.fetch(
            "SELECT id FROM conversations WHERE contact_id = $1 AND contact_point_id = ANY($2::uuid[]) FOR UPDATE",
            target_id,
            point_ids,
        )
        all_source_conv_ids = sorted(
            set(conversation_ids) | {r["id"] for r in post_merge_src_convs},
            key=str,
        )

        # 1. Tính kế hoạch khôi phục liên kết ERP `1:N` (`contact_erp_links`) & chặn xung đột phức tạp
        co_bang_erp = bool(
            await self._connection.fetchval("SELECT to_regclass('public.contact_erp_links') IS NOT NULL")
        )
        erp_plan: dict[str, Any] = {"restore_to_source": [], "kept_on_target": [], "manual_review_required": []}
        if co_bang_erp and snapshot.get("erp_links_step"):
            cur_dst_links = [
                dict(r)
                for r in await self._connection.fetch(
                    "SELECT * FROM contact_erp_links WHERE contact_id = $1 AND status = 'active' "
                    "ORDER BY is_primary DESC, created_at ASC, id ASC FOR UPDATE",
                    target_id,
                )
            ]
            cur_src_links = [
                dict(r)
                for r in await self._connection.fetch(
                    "SELECT * FROM contact_erp_links WHERE contact_id = $1 AND status = 'active' "
                    "ORDER BY is_primary DESC, created_at ASC, id ASC FOR UPDATE",
                    source_id,
                )
            ]
            erp_plan = lien_ket_erp_khach.chuan_bi_hoan_tac_lien_ket_erp(
                merge_step_snapshot=_giai_ma_dict(snapshot["erp_links_step"]),
                source_status=str(src_row["status"]),
                target_status=str(dst_row["status"]),
                current_target_links=cur_dst_links,
                current_source_links=cur_src_links,
            )
            if erp_plan["manual_review_required"]:
                raise ContactConflict(
                    "Liên kết ERPNext của hồ sơ đã có thay đổi/đối soát thủ công sau khi gộp; "
                    "chặn hoàn tác tự động để tránh lệch chứng từ — vui lòng đối soát thủ công."
                )

        erp_ids_to_source = {str(x["erp_customer_id"]) for x in erp_plan["restore_to_source"]}
        erp_ids_on_target = {str(x["erp_customer_id"]) for x in erp_plan["kept_on_target"]}

        # 2. Tính kế hoạch khôi phục sổ địa chỉ (`contact_addresses`)
        co_bang_addr = bool(
            await self._connection.fetchval("SELECT to_regclass('public.contact_addresses') IS NOT NULL")
        )
        addr_plan: dict[str, Any] = {"restore_to_source": [], "kept_on_target": [], "manual_review_required": []}
        if co_bang_addr and snapshot.get("addresses_step"):
            cur_dst_addrs = [
                dict(r)
                for r in await self._connection.fetch(
                    "SELECT * FROM contact_addresses WHERE contact_id = $1 "
                    "ORDER BY is_default DESC, created_at ASC, id ASC FOR UPDATE",
                    target_id,
                )
            ]
            cur_src_addrs = [
                dict(r)
                for r in await self._connection.fetch(
                    "SELECT * FROM contact_addresses WHERE contact_id = $1 "
                    "ORDER BY is_default DESC, created_at ASC, id ASC FOR UPDATE",
                    source_id,
                )
            ]
            addr_plan = khach_hang_360.chuan_bi_hoan_tac_dia_chi(
                merge_step_snapshot=_giai_ma_dict(snapshot["addresses_step"]),
                source_status=str(src_row["status"]),
                target_status=str(dst_row["status"]),
                current_target_addresses=cur_dst_addrs,
                current_source_addresses=cur_src_addrs,
            )
            # Các địa chỉ trong `addr_plan["manual_review_required"]` (đã được nhân viên sửa sau khi gộp)
            # được `chuan_bi_hoan_tac_dia_chi` giữ nguyên an toàn ở `kept_on_target` (không làm mất sửa đổi)
            # và ghi nhận vào sự kiện kiểm toán `contact.unmerged` để nhân viên rà soát thủ công khi cần.

        # 3. Kiểm tra an toàn đơn hàng & voucher phát sinh sau khi gộp (`PG0-03` & Mục 2)
        moved_order_set = {UUID(str(v)) for v in snapshot.get("moved_order_ids", [])}
        moved_orders_meta = _giai_ma_dict(snapshot.get("moved_orders_meta"))
        point_set = set(point_ids)
        orders_on_target = await self._connection.fetch(
            """
            SELECT o.id, o.ma_don, o.conversation_id, o.erp_customer_id,
                   o.applied_policy_code, o.applied_voucher_code, o.trang_thai, o.created_at,
                   cv.contact_point_id
            FROM orders o
            LEFT JOIN conversations cv ON cv.id = o.conversation_id
            WHERE o.contact_id = $1
            FOR UPDATE OF o
            """,
            target_id,
        )
        orders_to_restore: set[UUID] = set()
        for ord_row in orders_on_target:
            oid = ord_row["id"]
            la_don_hieu_luc = str(ord_row.get("trang_thai") or "") != "da_huy"
            co_dung_voucher = bool(ord_row.get("applied_policy_code") or ord_row.get("applied_voucher_code"))
            ord_erp_cid = str(ord_row.get("erp_customer_id") or "").strip() or None

            if oid in moved_order_set:
                prev_ord_meta = _giai_ma_dict(moved_orders_meta.get(str(oid)))
                if prev_ord_meta:
                    if la_don_hieu_luc and co_dung_voucher and not bool(prev_ord_meta.get("had_voucher")):
                        raise ContactConflict(
                            f"Đơn hàng «{ord_row['ma_don']}» của hồ sơ nguồn đã được sửa đổi áp dụng voucher sau khi gộp; "
                            "chặn hoàn tác tự động để bảo vệ hạn mức voucher (PG0-03) — cần đối soát thủ công."
                        )
                    prev_erp_cid = str(prev_ord_meta.get("erp_customer_id_before") or "").strip() or None
                    if la_don_hieu_luc and ord_erp_cid and ord_erp_cid in erp_ids_on_target and ord_erp_cid != prev_erp_cid:
                        raise ContactConflict(
                            f"Đơn hàng «{ord_row['ma_don']}» của hồ sơ nguồn đã chuyển sang ERP Customer «{ord_erp_cid}» "
                            "của hồ sơ đích sau khi gộp; chặn hoàn tác tự động — cần đối soát thủ công."
                        )
                orders_to_restore.add(oid)
                continue

            if merge_created_at is not None and ord_row["created_at"] < merge_created_at:
                continue

            pt_id = ord_row.get("contact_point_id")

            if pt_id in point_set or (ord_row.get("conversation_id") in set(all_source_conv_ids)):
                # Đơn phát sinh sau merge trên kênh của `source`:
                # Chặn nếu đơn hiệu lực đã dùng voucher dưới danh nghĩa hồ sơ gộp hoặc đã hạch toán vào ERP Customer của `target`!
                if la_don_hieu_luc and co_dung_voucher:
                    raise ContactConflict(
                        f"Đơn hàng «{ord_row['ma_don']}» phát sinh sau khi gộp trên kênh nguồn có sử dụng voucher; "
                        "chặn hoàn tác tự động để bảo vệ hạn mức voucher (PG0-03) — cần đối soát thủ công."
                    )
                if la_don_hieu_luc and ord_erp_cid and ord_erp_cid in erp_ids_on_target:
                    raise ContactConflict(
                        f"Đơn hàng «{ord_row['ma_don']}» phát sinh sau khi gộp trên kênh nguồn đã gắn ERP Customer "
                        f"«{ord_erp_cid}» của hồ sơ đích; chặn hoàn tác tự động — cần đối soát thủ công."
                    )
                orders_to_restore.add(oid)
            elif ord_row.get("conversation_id") is None:
                # Đơn trực tiếp phát sinh sau merge không gắn kênh: chặn nếu dùng voucher hoặc gắn ERP Customer của `source`
                if la_don_hieu_luc and (co_dung_voucher or (ord_erp_cid and ord_erp_cid in erp_ids_to_source)):
                    raise ContactConflict(
                        f"Đơn hàng trực tiếp «{ord_row['ma_don']}» phát sinh sau khi gộp không thể tự động phân định "
                        "chủ sở hữu voucher/ERP Customer an toàn; chặn hoàn tác tự động — cần đối soát thủ công."
                    )
            else:
                # Đơn phát sinh trên kênh của `target` nhưng lại hạch toán vào ERP Customer đang trả về `source`
                if la_don_hieu_luc and ord_erp_cid and ord_erp_cid in erp_ids_to_source:
                    raise ContactConflict(
                        f"Đơn hàng «{ord_row['ma_don']}» trên kênh đích đã hạch toán vào ERP Customer «{ord_erp_cid}» "
                        "của hồ sơ nguồn; chặn hoàn tác tự động — cần đối soát thủ công."
                    )

        # 4. Kiểm tra ghi chú chuyển từ `source` có bị sửa chéo sau khi gộp hay không
        notes_step_list = snapshot.get("notes_step") or []
        note_ids_to_restore: list[UUID] = []
        if notes_step_list:
            note_meta_map = {
                UUID(str(item["note_id"])): item.get("updated_at_before")
                for item in notes_step_list
                if isinstance(item, Mapping) and item.get("note_id")
            }
            cur_moved_notes = await self._connection.fetch(
                "SELECT id, updated_at FROM contact_notes WHERE id = ANY($1::uuid[]) AND contact_id = $2 FOR UPDATE",
                list(note_meta_map.keys()),
                target_id,
            )
            for nr in cur_moved_notes:
                before_iso = note_meta_map.get(nr["id"])
                cur_iso = nr["updated_at"].isoformat() if nr.get("updated_at") else None
                if cur_iso != before_iso:
                    raise ContactConflict(
                        "Ghi chú chuyển từ hồ sơ nguồn đã được chỉnh sửa sau khi gộp; "
                        "chặn hoàn tác tự động để không làm mất chỉnh sửa của nhân viên."
                    )
                note_ids_to_restore.append(nr["id"])

        # 5. Thực thi khôi phục `contact_points`, `conversations`, `orders`, `quote_snapshots`, `khach_gan_nhan`, `contact_notes`
        await self._connection.execute(
            "UPDATE contact_points SET contact_id = $2, updated_at = now() "
            "WHERE id = ANY($1::uuid[])",
            point_ids,
            source_id,
        )
        if all_source_conv_ids:
            await self._connection.execute(
                "UPDATE conversations SET contact_id = $2, updated_at = now() "
                "WHERE id = ANY($1::uuid[])",
                all_source_conv_ids,
                source_id,
            )
        if orders_to_restore:
            await self._connection.execute(
                "UPDATE orders SET contact_id = $2, updated_at = now() "
                "WHERE id = ANY($1::uuid[]) AND contact_id = $3",
                sorted(orders_to_restore, key=str),
                source_id,
                target_id,
            )

        co_bang_quote = bool(
            await self._connection.fetchval("SELECT to_regclass('public.quote_snapshots') IS NOT NULL")
        )
        if co_bang_quote:
            moved_quotes = [str(x) for x in snapshot.get("moved_quote_tokens", [])]
            await self._connection.execute(
                """
                UPDATE quote_snapshots
                SET contact_id = $1, updated_at = now()
                WHERE contact_id = $2
                  AND (
                      quote_token = ANY($3::text[])
                      OR conversation_id = ANY($4::uuid[])
                  )
                """,
                source_id,
                target_id,
                moved_quotes,
                all_source_conv_ids,
            )

        nhan_chep = [UUID(str(value)) for value in snapshot.get("khach_nhan_ids", [])]
        if nhan_chep:
            await self._connection.execute(
                "DELETE FROM khach_gan_nhan WHERE contact_id = $1 AND nhan_id = ANY($2::uuid[])",
                target_id,
                nhan_chep,
            )
        if note_ids_to_restore:
            await self._connection.execute(
                "UPDATE contact_notes SET contact_id = $2 WHERE id = ANY($1::uuid[]) AND contact_id = $3",
                note_ids_to_restore,
                source_id,
                target_id,
            )

        # 6. Khôi phục `contact_addresses` và bảo đảm tối đa/ít nhất 1 địa chỉ mặc định hợp lệ trên mỗi bên
        if co_bang_addr and addr_plan["restore_to_source"]:
            for item in addr_plan["restore_to_source"]:
                aid = UUID(str(item["address_id"]))
                prev_merge = item.get("restore_source_merge_id")
                if prev_merge:
                    await self._connection.execute(
                        """
                        UPDATE contact_addresses
                        SET contact_id = $2,
                            is_default = $3,
                            metadata = jsonb_set(
                                jsonb_set(COALESCE(metadata, '{}'::jsonb), '{origin_contact_id}', to_jsonb($4::text)),
                                '{source_merge_id}',
                                to_jsonb($5::text)
                            ),
                            updated_at = now()
                        WHERE id = $1 AND contact_id = $6
                        """,
                        aid,
                        source_id,
                        bool(item["restore_is_default"]),
                        str(item["origin_contact_id"]),
                        str(prev_merge),
                        target_id,
                    )
                else:
                    await self._connection.execute(
                        """
                        UPDATE contact_addresses
                        SET contact_id = $2,
                            is_default = $3,
                            metadata = (COALESCE(metadata, '{}'::jsonb) - 'source_merge_id')
                                       || jsonb_build_object('origin_contact_id', $4::text),
                            updated_at = now()
                        WHERE id = $1 AND contact_id = $5
                        """,
                        aid,
                        source_id,
                        bool(item["restore_is_default"]),
                        str(item["origin_contact_id"]),
                        target_id,
                    )
            # Nếu `target` còn địa chỉ nhưng vừa trả lại địa chỉ mặc định duy nhất về `source`, đôn địa chỉ còn lại làm mặc định
            dst_has_def = await self._connection.fetchval(
                "SELECT 1 FROM contact_addresses WHERE contact_id = $1 AND is_default = TRUE LIMIT 1",
                target_id,
            )
            if not dst_has_def:
                next_dst_addr = await self._connection.fetchval(
                    "SELECT id FROM contact_addresses WHERE contact_id = $1 ORDER BY updated_at DESC, created_at DESC LIMIT 1",
                    target_id,
                )
                if next_dst_addr is not None:
                    await self._connection.execute(
                        "UPDATE contact_addresses SET is_default = TRUE, updated_at = now() WHERE id = $1",
                        next_dst_addr,
                    )

        # 7. Khôi phục `contact_erp_links` và đồng bộ `contacts.profile->>'erp_customer_id'`
        if co_bang_erp and erp_plan["restore_to_source"]:
            for item in erp_plan["restore_to_source"]:
                prev_merge_uuid = (
                    UUID(str(item["restore_source_merge_id"]))
                    if item.get("restore_source_merge_id")
                    else None
                )
                await self._connection.execute(
                    """
                    UPDATE contact_erp_links
                    SET contact_id = $2,
                        is_primary = $3,
                        source_merge_id = $4,
                        link_source = $5,
                        updated_at = now()
                    WHERE id = $1 AND contact_id = $6
                    """,
                    UUID(str(item["link_id"])),
                    source_id,
                    bool(item["restore_is_primary"]),
                    prev_merge_uuid,
                    str(item["restore_link_source"]),
                    target_id,
                )
            # Nếu `target` còn liên kết ERP active nhưng chưa có `is_primary = TRUE`, đôn liên kết sớm nhất lên chính
            dst_has_pri = await self._connection.fetchval(
                "SELECT 1 FROM contact_erp_links WHERE contact_id = $1 AND status = 'active' AND is_primary = TRUE LIMIT 1",
                target_id,
            )
            if not dst_has_pri:
                next_dst_lk = await self._connection.fetchval(
                    "SELECT id FROM contact_erp_links WHERE contact_id = $1 AND status = 'active' ORDER BY created_at ASC, id ASC LIMIT 1",
                    target_id,
                )
                if next_dst_lk is not None:
                    await self._connection.execute(
                        "UPDATE contact_erp_links SET is_primary = TRUE, updated_at = now() WHERE id = $1",
                        next_dst_lk,
                    )

        # 8. Khôi phục trường tùy chỉnh `contacts.profile` & trường cơ bản (bảo toàn mọi chỉnh sửa hợp lệ sau khi gộp!)
        cur_src_prof = _giai_ma_dict(src_row.get("profile"))
        cur_dst_prof = _giai_ma_dict(dst_row.get("profile"))
        co_cot_fver = "profile_field_versions" in dst_row
        cur_src_fver = (
            {str(k): int(v) for k, v in _giai_ma_dict(src_row.get("profile_field_versions")).items()}
            if co_cot_fver
            else None
        )
        cur_dst_fver = (
            {str(k): int(v) for k, v in _giai_ma_dict(dst_row.get("profile_field_versions")).items()}
            if co_cot_fver
            else None
        )

        next_src_prof = dict(cur_src_prof)
        next_dst_prof = dict(cur_dst_prof)
        next_src_fver = dict(cur_src_fver or {})
        next_dst_fver = dict(cur_dst_fver or {})

        if snapshot.get("custom_fields_step"):
            prof_undo = truong_khach.chuan_bi_hoan_tac_profile_truong_khach(
                cur_dst_prof,
                _giai_ma_dict(snapshot["custom_fields_step"]),
                current_target_field_versions=cur_dst_fver,
                source_status=str(src_row["status"]),
                target_status=str(dst_row["status"]),
            )
            sys_src = {k: v for k, v in cur_src_prof.items() if k in truong_khach.MA_HE_THONG_DAT_TRUOC}
            next_src_prof = {**sys_src, **prof_undo["restored_source_profile"]}
            next_src_fver = dict(prof_undo["restored_source_field_versions"])
            next_dst_prof = dict(prof_undo["updated_target_profile"])
            next_dst_fver = dict(prof_undo["updated_target_field_versions"])

        if co_bang_erp:
            src_pri_erp = await lien_ket_erp_khach.lay_erp_chinh_cua_contact(self._connection, source_id)
            dst_pri_erp = await lien_ket_erp_khach.lay_erp_chinh_cua_contact(self._connection, target_id)
            if src_pri_erp:
                next_src_prof["erp_customer_id"] = src_pri_erp
            else:
                next_src_prof.pop("erp_customer_id", None)
            if dst_pri_erp:
                next_dst_prof["erp_customer_id"] = dst_pri_erp
            else:
                next_dst_prof.pop("erp_customer_id", None)

        basic_step = _giai_ma_dict(snapshot.get("basic_fields_step"))
        next_dst_phone = dst_row.get("phone")
        next_dst_email = dst_row.get("email")
        if basic_step.get("phone_copied") and next_dst_phone and next_dst_phone == src_row.get("phone"):
            # Chỉ gỡ SĐT tự động bù sang `target` nếu `target` vẫn giữ nguyên số của `source` và không được sửa sang số khác
            if int(dst_row["version"]) == int(basic_step.get("target_version_after_merge") or 0):
                next_dst_phone = None
        if basic_step.get("email_copied") and next_dst_email and next_dst_email == src_row.get("email"):
            if int(dst_row["version"]) == int(basic_step.get("target_version_after_merge") or 0):
                next_dst_email = None

        # 9. Khôi phục đồng thuận (`contact_consents`) nhưng tôn trọng cập nhật mới sau khi gộp
        consents_step = _giai_ma_dict(snapshot.get("consents_step"))
        moved_c_ids = [UUID(str(x)) for x in (consents_step.get("moved_consent_ids") or ()) if x]
        if moved_c_ids:
            await self._connection.execute(
                "UPDATE contact_consents SET contact_id = $2 WHERE id = ANY($1::uuid[]) AND contact_id = $3",
                moved_c_ids,
                source_id,
                target_id,
            )
        for ins_item in consents_step.get("inserted_restrictive") or ():
            if not isinstance(ins_item, Mapping) or not ins_item.get("consent_id"):
                continue
            cid_ins = UUID(str(ins_item["consent_id"]))
            expected_src_tag = str(ins_item.get("source_tag") or "merge_restrictive_guard")
            cur_c = await self._connection.fetchrow(
                "SELECT id, status, source, updated_at FROM contact_consents WHERE id = $1 AND contact_id = $2 FOR UPDATE",
                cid_ins,
                target_id,
            )
            if (
                cur_c is not None
                and str(cur_c.get("source") or "") == expected_src_tag
                and (
                    not ins_item.get("updated_at_at_merge")
                    or (cur_c.get("updated_at") and cur_c["updated_at"].isoformat() == ins_item["updated_at_at_merge"])
                )
            ):
                await self._connection.execute("DELETE FROM contact_consents WHERE id = $1", cid_ins)

        for nar_item in consents_step.get("target_narrowed_null_consents") or ():
            if not isinstance(nar_item, Mapping) or not nar_item.get("purpose"):
                continue
            purp_nar = str(nar_item["purpose"])
            co_sua_tay = False
            nar_cids: list[UUID] = []
            for sub_c in nar_item.get("narrowed_account_consents") or ():
                if not isinstance(sub_c, Mapping) or not sub_c.get("consent_id"):
                    continue
                scid = UUID(str(sub_c["consent_id"]))
                cur_sc = await self._connection.fetchrow(
                    "SELECT id, status, source, updated_at FROM contact_consents WHERE id = $1 AND contact_id = $2 FOR UPDATE",
                    scid,
                    target_id,
                )
                if (
                    cur_sc is None
                    or str(cur_sc.get("source") or "") != "merge_scope_narrowed"
                    or str(cur_sc.get("status") or "") != "granted"
                    or (
                        sub_c.get("updated_at_at_merge")
                        and cur_sc.get("updated_at")
                        and cur_sc["updated_at"].isoformat() != sub_c["updated_at_at_merge"]
                    )
                ):
                    co_sua_tay = True
                else:
                    nar_cids.append(scid)
            cur_null = await self._connection.fetchrow(
                "SELECT id FROM contact_consents WHERE contact_id = $1 AND account_id IS NULL AND purpose = $2 FOR UPDATE",
                target_id,
                purp_nar,
            )
            if not co_sua_tay and cur_null is None:
                if nar_cids:
                    await self._connection.execute(
                        "DELETE FROM contact_consents WHERE id = ANY($1::uuid[])",
                        nar_cids,
                    )
                await self._connection.execute(
                    """
                    INSERT INTO contact_consents (
                        contact_id, account_id, purpose, status, source, evidence, captured_by
                    ) VALUES ($1, NULL, $2, 'granted', $3, '{}'::jsonb, $4)
                    """,
                    target_id,
                    purp_nar,
                    str(nar_item.get("prev_source") or "manual"),
                    actor_id,
                )

        for ov_item in consents_step.get("target_overridden") or ():
            if not isinstance(ov_item, Mapping) or not ov_item.get("consent_id"):
                continue
            cid_ov = UUID(str(ov_item["consent_id"]))
            cur_c = await self._connection.fetchrow(
                "SELECT id, status, updated_at FROM contact_consents WHERE id = $1 AND contact_id = $2 FOR UPDATE",
                cid_ov,
                target_id,
            )
            if (
                cur_c is not None
                and str(cur_c.get("status") or "") == str(ov_item.get("applied_status") or "")
                and (
                    not ov_item.get("updated_at_at_merge")
                    or (cur_c.get("updated_at") and cur_c["updated_at"].isoformat() == ov_item["updated_at_at_merge"])
                )
            ):
                await self._connection.execute(
                    "UPDATE contact_consents SET status = $2, updated_at = now() WHERE id = $1",
                    cid_ov,
                    str(ov_item["prev_status"]),
                )

        # 10. Tách lại Trí nhớ AI (`ho_so_khach`) — AI trên `target` dừng dùng ngay trí nhớ của `source`
        await ho_so_khach.hoan_tac_gop_ghi_nho_khach_trong_tx(
            self._connection,
            merge_id=merge_id,
            source_id=source_id,
            target_id=target_id,
            source_point_ids=point_ids,
            ai_memory_step=_giai_ma_dict(snapshot.get("ai_memory_step")),
        )

        if co_cot_fver:
            await self._connection.execute(
                """
                UPDATE contacts
                SET status = 'active',
                    merged_into = NULL,
                    profile = $2::text::jsonb,
                    profile_field_versions = $3::text::jsonb,
                    version = version + 1,
                    updated_at = now()
                WHERE id = $1
                """,
                source_id,
                json.dumps(next_src_prof, ensure_ascii=False),
                json.dumps(next_src_fver, ensure_ascii=False),
            )
            await self._connection.execute(
                """
                UPDATE contacts
                SET phone = $2,
                    email = $3,
                    profile = $4::text::jsonb,
                    profile_field_versions = $5::text::jsonb,
                    version = version + 1,
                    updated_at = now()
                WHERE id = $1
                """,
                target_id,
                next_dst_phone,
                next_dst_email,
                json.dumps(next_dst_prof, ensure_ascii=False),
                json.dumps(next_dst_fver, ensure_ascii=False),
            )
        else:
            await self._connection.execute(
                """
                UPDATE contacts
                SET status = 'active',
                    merged_into = NULL,
                    profile = $2::text::jsonb,
                    version = version + 1,
                    updated_at = now()
                WHERE id = $1
                """,
                source_id,
                json.dumps(next_src_prof, ensure_ascii=False),
            )
            await self._connection.execute(
                """
                UPDATE contacts
                SET phone = $2,
                    email = $3,
                    profile = $4::text::jsonb,
                    version = version + 1,
                    updated_at = now()
                WHERE id = $1
                """,
                target_id,
                next_dst_phone,
                next_dst_email,
                json.dumps(next_dst_prof, ensure_ascii=False),
            )

        co_cot_voucher_sync = bool(
            await self._connection.fetchval(
                "SELECT 1 FROM information_schema.columns "
                "WHERE table_name = 'contact_merges' AND column_name = 'voucher_sync_status'"
            )
        )
        voucher_sync_init = "pending" if kho.la_che_do_single_sor_erpnext() else "not_required"
        if co_cot_voucher_sync:
            await self._connection.execute(
                """
                UPDATE contact_merges
                SET status = 'reverted',
                    reverted_by = $2,
                    reverted_at = now(),
                    revert_reason = $3,
                    voucher_sync_status = $4
                WHERE id = $1 AND status = 'active'
                """,
                merge_id,
                actor_id,
                reason,
                voucher_sync_init,
            )
        else:
            await self._connection.execute(
                """
                UPDATE contact_merges SET status = 'reverted', reverted_by = $2,
                    reverted_at = now(), revert_reason = $3
                WHERE id = $1 AND status = 'active'
                """,
                merge_id,
                actor_id,
                reason,
            )

        await self._connection.execute(
            "INSERT INTO events (kind, actor, ref_id, detail) "
            "VALUES ('contact.unmerged',$1,$2,$3::text::jsonb)",
            str(actor_id),
            merge_id,
            json.dumps(
                {
                    "source_id": str(source_id),
                    "target_id": str(target_id),
                    "reason": reason,
                    "restored_orders": len(orders_to_restore),
                    "restored_addresses": len(addr_plan["restore_to_source"]),
                    "manual_review_addresses": [
                        str(x["address_id"]) for x in addr_plan["manual_review_required"]
                    ],
                    "restored_erp_links": len(erp_plan["restore_to_source"]),
                },
                ensure_ascii=False,
            ),
        )


class PostgresIdentityRepository:
    def __init__(self, pool_provider: Callable[[], Any] = db.pool):
        self._pool_provider = pool_provider

    @asynccontextmanager
    async def transaction(self):
        async with self._pool_provider().acquire() as connection:
            async with connection.transaction():
                yield PostgresIdentityTransaction(connection)

    async def before_merge_reconcile_vouchers(self, contact_ids: list[UUID]) -> None:
        await bao_dam_dong_bo_voucher_lien_quan_ngoai_tx(
            contact_ids,
            pool_provider=self._pool_provider,
            fail_closed=True,
        )

    async def before_unmerge_reconcile_vouchers(self, merge_id: UUID) -> None:
        if getattr(db, "_pool", None) is None:
            return
        async with self._pool_provider().acquire() as conn:
            row = await conn.fetchrow(
                "SELECT source_contact_id, target_contact_id FROM contact_merges WHERE id = $1",
                merge_id,
            )
        if row is not None:
            await bao_dam_dong_bo_voucher_lien_quan_ngoai_tx(
                [UUID(str(row["source_contact_id"])), UUID(str(row["target_contact_id"]))],
                pool_provider=self._pool_provider,
                fail_closed=True,
            )

    async def after_merge_sync_vouchers(
        self,
        *,
        merge_id: UUID,
        source_id: UUID,
        target_id: UUID,
    ) -> dict[str, Any]:
        return await dong_bo_voucher_gop_khach_ngoai_tx(
            merge_id,
            action="merge",
            source_id=source_id,
            target_id=target_id,
            pool_provider=self._pool_provider,
        )

    async def after_unmerge_sync_vouchers(
        self,
        *,
        merge_id: UUID,
        source_id: UUID,
        target_id: UUID,
    ) -> dict[str, Any]:
        return await dong_bo_voucher_gop_khach_ngoai_tx(
            merge_id,
            action="unmerge",
            source_id=source_id,
            target_id=target_id,
            pool_provider=self._pool_provider,
        )
