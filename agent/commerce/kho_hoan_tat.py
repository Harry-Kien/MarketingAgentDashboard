"""
Bước chốt kết quả lệnh kho vào PostgreSQL sau khi ERPNext đã commit: kiểm kê và mở khoá tồn.

VÌ SAO LÀ MỘT MÔ-ĐUN RIÊNG
--------------------------
Hai hàm này vốn nằm trong `kho_kiem_ke`. `kho_nhap.doi_soat_lenh_kho` (đối
soát lệnh bị timeout) phải gọi chúng để khôi phục kết quả, còn `kho_kiem_ke`
lại gọi `doi_soat_lenh_kho` khi gặp lệnh cũ chưa rõ kết cục — hai mô-đun nhập
lẫn nhau, đúng loại vòng phụ thuộc mà
`tests/unit/architecture/test_ranh_gioi_phu_thuoc.py` cấm kể cả khi giấu bằng
import trong thân hàm. Tách bước chốt xuống đây thì chiều nhập chỉ còn một:
`kho_kiem_ke` → `kho_nhap` → `kho_hoan_tat`.
"""
from __future__ import annotations

import secrets
from collections.abc import Mapping
from typing import Any
from uuid import UUID

from agent import db
from agent.commerce import thao_tac_don
from agent.commerce.service import _giao_dich_pg_ngan
from agent.erp.loi_v2 import tinh_request_hash_chuan


async def _hoan_tat_ket_qua_kiem_ke_trong_pg(
    *,
    cmd_row: Mapping[str, Any],
    erp_resp: Mapping[str, Any] | None,
    hold_committed_payload: Mapping[str, Any] | None,
    recovery_source: str | None = None,
) -> dict[str, Any]:
    """Lưu kết quả kiểm kê (Nhánh A/B thành công kèm bằng chứng hoặc Nhánh C Stock Hold đã commit) vào PostgreSQL."""
    cmd_id = UUID(str(cmd_row["id"]))
    idem = str(cmd_row["idempotency_key"])
    ma_sp = str(cmd_row["item_code"])
    kho = str(cmd_row["warehouse"])
    ly_do = str(cmd_row["reason"])
    actor_name = str(cmd_row["actor"])
    actor_uid = cmd_row.get("actor_user_id")

    if hold_committed_payload is not None:
        ev_name = str(hold_committed_payload.get("event_name") or "")
        async with _giao_dich_pg_ngan() as conn:
            # Khi phát sinh sự kiện Stock Hold mới, mọi bằng chứng kiểm kê cũ của cặp (item_code, warehouse) hết hiệu lực
            await conn.execute(
                """
                UPDATE stocktake_evidences
                SET status = 'superseded'
                WHERE item_code = $1 AND warehouse = $2 AND status = 'valid'
                """,
                ma_sp,
                kho,
            )
            await conn.execute(
                """
                UPDATE inventory_commands
                SET status = 'committed_hold',
                    erp_doc_type = 'CSKH Stock Discrepancy Event',
                    erp_doc_name = $2,
                    tx_committed = TRUE,
                    tx_rolled_back = FALSE,
                    error_code = 'STOCKTAKE_BELOW_RESERVED_HOLD_APPLIED',
                    error_message = $3,
                    response_json = $4,
                    completed_at = now(),
                    updated_at = now()
                WHERE id = $1
                """,
                cmd_id,
                ev_name or None,
                str(hold_committed_payload.get("message") or "")[:1000],
                dict(hold_committed_payload),
            )
            await db.log_event(
                "commerce.inventory.stock_hold_committed",
                actor=actor_name,
                ref_id=cmd_id,
                conn=conn,
                item_code=ma_sp,
                warehouse=kho,
                idempotency_key=idem,
                event_name=ev_name,
                counted_qty=hold_committed_payload.get("counted_qty"),
                reserved_stock=hold_committed_payload.get("reserved_stock"),
                shortage=hold_committed_payload.get("shortage"),
                ly_do=ly_do,
                tx_committed=True,
                tx_rolled_back=False,
                recovery_source=recovery_source,
            )
            await db.log_event(
                "kho.kiem_ke",
                actor=actor_name,
                ref_id=cmd_id,
                conn=conn,
                item_code=ma_sp,
                warehouse=kho,
                counted_qty=hold_committed_payload.get("counted_qty"),
                reserved_stock=hold_committed_payload.get("reserved_stock"),
                ket_qua="stock_hold_committed",
                event_name=ev_name,
                ly_do=ly_do,
            )

        return {
            "ok": False,
            "trang_thai_giao_dich": "tu_choi_hoac_loi",
            "outcome_class": "business_error_with_committed_side_effect",
            "http_status": 409,
            "ma_loi": "STOCKTAKE_BELOW_RESERVED_HOLD_APPLIED",
            "thong_diep": str(
                hold_committed_payload.get("message")
                or "Tồn kiểm kê thấp hơn lượng đang giữ cho đơn hàng; đã bật khóa bán SKU bền vững."
            ),
            "tx_committed": True,
            "tx_rolled_back": False,
            "hold_active": True,
            "orders_auto_cancelled": False,
            "command_id": str(cmd_id),
            "idempotency_key": idem,
            "item_code": ma_sp,
            "warehouse": kho,
            "ly_do": ly_do,
            "hold_details": dict(hold_committed_payload),
            "recovery_source": recovery_source,
        }

    assert erp_resp is not None
    snap = thao_tac_don._dict_tu_json(erp_resp.get("stocktake_snapshot"))
    counted_int = int(round(float(erp_resp.get("new_actual_qty") or snap.get("verified_counted_qty") or 0)))
    prev_int = int(round(float(erp_resp.get("previous_actual_qty") or 0)))
    res_int = int(round(float(erp_resp.get("reserved_stock") or snap.get("reserved_stock") or 0)))
    delta_int = counted_int - prev_int
    erp_branch = str(erp_resp.get("branch") or "stock_reconciliation_native")
    erp_doc_type = str(erp_resp.get("erp_doc_type") or "") or None
    erp_doc_name = str(erp_resp.get("erp_doc_name") or "") or None
    movement_created = bool(erp_doc_name)
    hold_ctx = bool(snap.get("hold_active", False))
    hold_ev_ctx = str(snap.get("hold_event_name") or "") or None
    latest_sle = str(snap.get("latest_sle_name") or "") or None
    erp_fp = str(snap.get("erp_state_fingerprint") or "")
    if not erp_fp:
        # Phòng vệ cho phản hồi replay cũ chưa có fingerprint
        erp_fp = tinh_request_hash_chuan(
            {
                "item_code": ma_sp,
                "warehouse": kho,
                "actual_qty": counted_int,
                "reserved_stock": res_int,
                "latest_sle_name": latest_sle,
                "hold_active": hold_ctx,
                "hold_event_name": hold_ev_ctx,
            }
        )

    async with _giao_dich_pg_ngan() as conn:
        ev_existing = await conn.fetchrow(
            "SELECT * FROM stocktake_evidences WHERE idempotency_key = $1",
            idem,
        )
        if ev_existing is not None:
            evidence_ref = str(ev_existing["evidence_ref"])
        else:
            await conn.execute(
                """
                UPDATE stocktake_evidences
                SET status = 'superseded'
                WHERE item_code = $1 AND warehouse = $2 AND status = 'valid'
                """,
                ma_sp,
                kho,
            )
            evidence_ref = f"ste_{secrets.token_hex(12)}"
            await conn.execute(
                """
                INSERT INTO stocktake_evidences (
                    evidence_ref, inventory_command_id, idempotency_key,
                    item_code, warehouse, verified_counted_qty,
                    system_actual_before, system_actual_after, reserved_stock_at_check, delta_qty,
                    erp_branch, movement_voucher_created, erp_doc_type, erp_doc_name,
                    hold_active_context, hold_event_name_context, latest_sle_name, erp_state_fingerprint,
                    reason, actor, actor_user_id, status
                ) VALUES (
                    $1, $2, $3,
                    $4, $5, $6,
                    $7, $8, $9, $10,
                    $11, $12, $13, $14,
                    $15, $16, $17, $18,
                    $19, $20, (SELECT id FROM nguoi_dung WHERE id = $21), 'valid'
                )
                """,
                evidence_ref,
                cmd_id,
                idem,
                ma_sp,
                kho,
                counted_int,
                prev_int,
                counted_int,
                res_int,
                delta_int,
                erp_branch,
                movement_created,
                erp_doc_type,
                erp_doc_name,
                hold_ctx,
                hold_ev_ctx,
                latest_sle,
                erp_fp,
                ly_do,
                actor_name,
                actor_uid,
            )

        resp_luu = {
            **dict(erp_resp),
            "stocktake_evidence_ref": evidence_ref,
            "movement_voucher_created": movement_created,
        }
        await conn.execute(
            """
            UPDATE inventory_commands
            SET status = 'succeeded',
                erp_doc_type = $2,
                erp_doc_name = $3,
                tx_committed = TRUE,
                tx_rolled_back = FALSE,
                response_json = $4,
                error_code = NULL,
                error_message = NULL,
                completed_at = now(),
                updated_at = now()
            WHERE id = $1
            """,
            cmd_id,
            erp_doc_type,
            erp_doc_name,
            resp_luu,
        )
        await db.log_event(
            "kho.kiem_ke",
            actor=actor_name,
            ref_id=cmd_id,
            conn=conn,
            item_code=ma_sp,
            warehouse=kho,
            previous_actual_qty=prev_int,
            counted_qty=counted_int,
            reserved_stock=res_int,
            delta_qty=delta_int,
            erp_branch=erp_branch,
            erp_doc_type=erp_doc_type,
            erp_doc_name=erp_doc_name,
            movement_voucher_created=movement_created,
            stocktake_evidence_ref=evidence_ref,
            hold_active=hold_ctx,
            ly_do=ly_do,
            recovery_source=recovery_source,
        )

    return {
        "ok": True,
        "trang_thai_giao_dich": "thanh_cong_xac_thuc",
        "outcome_class": "committed_success",
        "tx_committed": True,
        "tx_rolled_back": False,
        "idempotent_replay": bool(erp_resp.get("idempotent_replay")),
        "command_id": str(cmd_id),
        "idempotency_key": idem,
        "item_code": ma_sp,
        "warehouse": kho,
        "previous_actual_qty": prev_int,
        "new_actual_qty": counted_int,
        "reserved_stock": res_int,
        "available_for_sale": int(round(float(erp_resp.get("available_for_sale") or 0.0))),
        "delta_qty": delta_int,
        "branch": erp_branch,
        "movement_voucher_created": movement_created,
        "erp_doc_type": erp_doc_type,
        "erp_doc_name": erp_doc_name,
        "hold_active": hold_ctx,
        "stocktake_evidence_ref": evidence_ref,
        "ly_do": ly_do,
        "actor": actor_name,
        "recovery_source": recovery_source,
    }


async def _hoan_tat_ket_qua_mo_khoa_trong_pg(
    *,
    cmd_row: Mapping[str, Any],
    erp_resp: Mapping[str, Any],
    recovery_source: str | None = None,
) -> dict[str, Any]:
    """Đánh dấu bằng chứng kiểm kê đã tiêu thụ (`consumed`) và lưu kiểm toán mở khóa tồn."""
    cmd_id = UUID(str(cmd_row["id"]))
    ma_sp = str(cmd_row["item_code"])
    kho = str(cmd_row["warehouse"])
    ly_do = str(cmd_row["reason"])
    actor_name = str(cmd_row["actor"])
    ev_ref = str(cmd_row.get("evidence_ref") or erp_resp.get("stocktake_evidence_ref") or "")

    async with _giao_dich_pg_ngan() as conn:
        if ev_ref:
            await conn.execute(
                """
                UPDATE stocktake_evidences
                SET status = 'consumed',
                    consumed_at = COALESCE(consumed_at, now()),
                    consumed_by_command_id = COALESCE(consumed_by_command_id, $2)
                WHERE evidence_ref = $1
                """,
                ev_ref,
                cmd_id,
            )
        await conn.execute(
            """
            UPDATE inventory_commands
            SET status = 'succeeded',
                erp_doc_type = 'CSKH Stock Hold',
                erp_doc_name = $2,
                tx_committed = TRUE,
                tx_rolled_back = FALSE,
                response_json = $3,
                error_code = NULL,
                error_message = NULL,
                completed_at = now(),
                updated_at = now()
            WHERE id = $1
            """,
            cmd_id,
            f"{ma_sp}::{kho}",
            dict(erp_resp),
        )
        await db.log_event(
            "kho.mo_khoa",
            actor=actor_name,
            ref_id=cmd_id,
            conn=conn,
            item_code=ma_sp,
            warehouse=kho,
            stocktake_evidence_ref=ev_ref or None,
            verified_counted_qty=erp_resp.get("verified_counted_qty"),
            actual_qty=erp_resp.get("actual_qty"),
            reserved_stock=erp_resp.get("reserved_stock"),
            available_for_sale=erp_resp.get("available_for_sale"),
            ly_do=ly_do,
            recovery_source=recovery_source,
        )

    return {
        "ok": True,
        "trang_thai_giao_dich": "thanh_cong_xac_thuc",
        "idempotent_replay": bool(erp_resp.get("idempotent_replay")),
        "command_id": str(cmd_id),
        "idempotency_key": str(cmd_row["idempotency_key"]),
        "item_code": ma_sp,
        "warehouse": kho,
        "hold_status": "RELEASED",
        "stocktake_evidence_ref": ev_ref or None,
        "verified_counted_qty": int(round(float(erp_resp.get("verified_counted_qty") or erp_resp.get("actual_qty") or 0))),
        "actual_qty": int(round(float(erp_resp.get("actual_qty") or 0))),
        "reserved_stock": int(round(float(erp_resp.get("reserved_stock") or 0))),
        "available_for_sale": int(round(float(erp_resp.get("available_for_sale") or 0))),
        "released_by": erp_resp.get("released_by") or actor_name,
        "released_at": erp_resp.get("released_at"),
        "ly_do": ly_do,
        "recovery_source": recovery_source,
    }
