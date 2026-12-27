"""
Đồng bộ sổ cái lượt dùng voucher (`CSKH Coupon Usage`) sang ERPNext khi gộp/tách
hồ sơ khách — chạy NGOÀI giao dịch PostgreSQL (`PG0-03`).

VÌ SAO NẰM Ở PHÍA THƯƠNG MẠI
----------------------------
Hai hàm này vốn nằm trong `agent.customers.identity`. `agent.commerce.service`
phải gọi `bao_dam_dong_bo_voucher_lien_quan_ngoai_tx` trước khi báo giá, chốt
đơn và sửa đơn, còn `identity` lại cần tầng thương mại để lấy adapter ERPNext —
hai mô-đun nhập lẫn nhau, đúng loại vòng mà
`tests/unit/architecture/test_ranh_gioi_phu_thuoc.py` cấm kể cả khi giấu bằng
import trong thân hàm. Hạn mức voucher theo khách là sổ cái của THƯƠNG MẠI;
đặt phần đồng bộ ở đây thì `identity` gọi xuống một chiều, còn `service` không
phải biết tới `identity`. Thân hàm dời nguyên văn (27.12.2026); `identity`
nhập lại hai tên nên nơi gọi cũ không phải đổi.

ĐIỂM PATCH TRONG TEST
---------------------
Hai lời gọi nền đi qua `nen_giao_dich.<tên>` (thuộc tính mô-đun) để test thay
được ở MỘT chỗ: `agent.commerce.nen_giao_dich.lay_nguon_erpnext_v2`. Thay
`agent.commerce.service.lay_nguon_erpnext_v2` KHÔNG tới được đây.
"""
from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import Any
from uuid import UUID

from agent import db
from agent.commerce import kho, nen_giao_dich
from agent.customers.nen_khach_hang import ContactConflict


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

    nen_giao_dich.khang_dinh_khong_giu_pg_tx_qua_http(f"sync_coupon_usage_contact_merge:{action}")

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
        erp = await nen_giao_dich.lay_nguon_erpnext_v2(adapter)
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
