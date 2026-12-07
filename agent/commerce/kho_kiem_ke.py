"""
Dịch vụ Kiểm kê kho có bằng chứng xác thực & Mở khóa tồn kho có kiểm soát (`WP-CM-08` — Mục 4.3 & 4.4).

NGUYÊN TẮC BẤT BIẾN (`TK-06`, `OPEN-04`, `TI-F06`, `D-INV-02`, `D-INV-05`)
--------------------------------------------------------------------------
1. Giữ nguyên 3 nhánh `reconcile_stock_controlled` đã nghiệm thu:
   - Nhánh A (`active_sre == 0`): `Stock Reconciliation` chuẩn (0 sinh chứng từ di chuyển nếu `delta == 0`).
   - Nhánh B (`active_sre > 0` và `counted_qty >= active_sre`): `Stock Entry` bù phần lệch (0 sinh chứng từ nếu `delta == 0`).
   - Nhánh C (`counted_qty < active_sre`): HTTP `409 STOCKTAKE_BELOW_RESERVED_HOLD_APPLIED` ĐÃ COMMIT bền vững
     `CSKH Stock Discrepancy Event` + `Stock Hold` (`tx_committed=True, tx_rolled_back=False`), tuyệt đối KHÔNG tự hủy
     `Sales Order` đang giữ hàng và tách biệt rõ với lỗi `409` rollback thông thường.
2. Kể cả khi `delta == 0` (`0` chứng từ kho mới), hệ thống vẫn lưu bền vững bản ghi bằng chứng kiểm kê bất biến
   (`stocktake_evidences`) kèm ảnh chụp `latest_sle_name`, `hold_event_name_context` và `erp_state_fingerprint`.
3. Mở khóa tồn kho (`mo_khoa_ton_kho_co_kiem_soat`) bắt buộc quyền riêng `kho.mo_khoa` (cấm AI `403`, không tự gán):
   - Nhân viên/quản lý chọn `stocktake_evidence_ref` đã kiểm kê xác nhận và nhập `ly_do >= 5` ký tự, KHÔNG nhập tay lại `counted_qty`.
   - ERPNext khóa dòng `lock_bins_and_holds` và đối chiếu trực tiếp `actual_qty == verified_counted_qty >= active_sre`
     cùng `expected_hold_event_name`, `expected_latest_sle_name` và `expected_erp_fingerprint`; nếu đã phát sinh biến động
     mới hoặc sự kiện `Stock Hold` mới sau thời điểm kiểm kê -> từ chối `409 STALE_STOCKTAKE_EVIDENCE` và yêu cầu kiểm kê lại.
"""
from __future__ import annotations

import secrets
from collections.abc import Mapping
from decimal import Decimal, InvalidOperation
from typing import Any
from uuid import UUID, uuid4

import asyncpg

from agent import db
from agent.commerce.kho_nhap import (
    _chuyen_loi_erp_sang_nghiep_vu_kho,
    _kiem_don_gia_von_dau_vao,
    doi_soat_lenh_kho,
)
from agent.commerce.service import (
    LoiNghiepVuThuongMai,
    _giao_dich_pg_ngan,
    _ten_nguoi_thuc_hien,
    khang_dinh_khong_giu_pg_tx_qua_http,
    lay_nguon_erpnext_v2,
    phan_loai_ket_qua_giao_dich_erp,
)
from agent.core import thao_tac_don, xac_thuc
from agent.erp.loi_v2 import (
    LoiChuaXacDinhKetQuaERP,
    LoiKetNoiHoacHeThongERP,
    LoiStockHoldDaCommitERP,
    LoiTuChoiNghiepVuERP,
    tinh_request_hash_chuan,
)


def _kiem_counted_qty_nguyen_khong_am(gia_tri: Any) -> int:
    """Ràng buộc số lượng kiểm kê thực tế là số nguyên không âm (`D-INV-02`)."""
    if isinstance(gia_tri, bool) or gia_tri is None or str(gia_tri).strip() == "":
        raise LoiNghiepVuThuongMai(422, "INVALID_COUNTED_QTY", "Số lượng kiểm kê thực tế (counted_qty) không hợp lệ.")
    try:
        dec = Decimal(str(gia_tri).strip())
    except InvalidOperation as exc:
        raise LoiNghiepVuThuongMai(422, "INVALID_COUNTED_QTY", f"counted_qty không phải số hợp lệ ({gia_tri!r}).") from exc
    if not dec.is_finite():
        raise LoiNghiepVuThuongMai(422, "INVALID_COUNTED_QTY", "counted_qty không hữu hạn.")
    if dec < 0:
        raise LoiNghiepVuThuongMai(422, "NEGATIVE_COUNTED_QTY", "Số lượng kiểm kê không được âm.")
    if dec != dec.to_integral_value():
        raise LoiNghiepVuThuongMai(
            422,
            "INVALID_COUNTED_QTY",
            f"Số lượng kiểm kê phải là số nguyên không âm (nhận {gia_tri!r}).",
        )
    return int(dec)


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


async def kiem_ke_kho_co_bang_chung(
    *,
    item_code: str,
    counted_qty: int,
    ly_do: str,
    idempotency_key: str,
    warehouse: str | None = None,
    valuation_rate: float | int | None = None,
    allow_zero_valuation: bool = False,
    zero_valuation_reason: str | None = None,
    nguoi_thuc_hien: Mapping[str, Any] | None = None,
    caller_type: str = "staff",
    adapter: Any = None,
) -> dict[str, Any]:
    """Thực thi kiểm kê kho 3 nhánh, ghi kiểm toán đầy đủ và sinh bằng chứng `stocktake_evidences` (`TK-06`)."""
    if caller_type == "ai_tool":
        await db.log_event(
            "commerce.security.blocked",
            actor="agent",
            ly_do="AI cố gọi kiem_ke_kho_co_bang_chung (cấm AI tự điều chỉnh kiểm kê kho)",
        )
        raise LoiNghiepVuThuongMai(
            403,
            "AI_STOCKTAKE_FORBIDDEN",
            "AI tuyệt đối không được thực hiện kiểm kê điều chỉnh tồn kho.",
        )
    if caller_type == "staff":
        if not nguoi_thuc_hien or not xac_thuc.duoc_phep(dict(nguoi_thuc_hien), "kho.sua"):
            raise LoiNghiepVuThuongMai(
                403,
                "PERMISSION_DENIED",
                "Tài khoản không có quyền thực hiện kiểm kê kho (kho.sua).",
                chi_tiet={"required_permission": "kho.sua"},
            )
    elif caller_type != "system":
        raise LoiNghiepVuThuongMai(403, "INVALID_CALLER_TYPE", f"caller_type không hợp lệ: {caller_type!r}")

    ma_sp = (item_code or "").strip()
    if not ma_sp:
        raise LoiNghiepVuThuongMai(422, "MISSING_ITEM_CODE", "Thiếu mã sản phẩm (item_code) cần kiểm kê.")

    idem = (idempotency_key or "").strip()
    if not idem:
        raise LoiNghiepVuThuongMai(422, "MISSING_IDEMPOTENCY_KEY", "Thiếu idempotency_key bắt buộc khi kiểm kê kho.")

    ly_do_sach = (ly_do or "").strip()
    if len(ly_do_sach) < 3:
        raise LoiNghiepVuThuongMai(
            422,
            "STOCKTAKE_REASON_REQUIRED",
            "Bắt buộc nhập lý do kiểm kê kho (tối thiểu 3 ký tự).",
        )

    counted_int = _kiem_counted_qty_nguyen_khong_am(counted_qty)
    zero_reason_sach = str(zero_valuation_reason or "").strip()
    parsed_val_rate = _kiem_don_gia_von_dau_vao(
        valuation_rate,
        item_code=ma_sp,
        allow_zero_valuation=bool(allow_zero_valuation is True),
        zero_valuation_reason=zero_reason_sach,
    )

    erp = await lay_nguon_erpnext_v2(adapter)
    kho = (warehouse or erp._ma_kho).strip()
    if (erp._ma_kho_hong and kho == erp._ma_kho_hong) or "WH_DAMAGED" in kho:
        raise LoiNghiepVuThuongMai(
            422,
            "DAMAGED_WAREHOUSE_READ_ONLY",
            "Kho hàng hỏng WH_DAMAGED chỉ đọc để đối soát, không thực hiện kiểm kê điều chỉnh trực tiếp.",
        )

    actor_name = _ten_nguoi_thuc_hien(nguoi_thuc_hien, caller_type=caller_type)
    actor_uid = UUID(str(nguoi_thuc_hien["id"])) if (nguoi_thuc_hien and nguoi_thuc_hien.get("id")) else None
    cty = await erp.lay_company_mac_dinh()

    canonical_payload: dict[str, Any] = {
        "idempotency_key": idem,
        "item_code": ma_sp,
        "warehouse": kho,
        "company": cty,
        "counted_qty": counted_int,
        "cskh_actor": actor_name,
        "reason": ly_do_sach,
    }
    if parsed_val_rate is not None:
        canonical_payload["valuation_rate"] = parsed_val_rate
    if allow_zero_valuation is True:
        canonical_payload["allow_zero_valuation"] = True
        canonical_payload["zero_valuation_reason"] = zero_reason_sach
    req_hash = tinh_request_hash_chuan(canonical_payload)

    # PG TX 1: Ghi ý định vào inventory_commands & xử lý replay idempotent
    cmd_id = uuid4()
    cmd_row_saved: dict[str, Any] | None = None
    can_doi_soat_cu = False

    async with _giao_dich_pg_ngan() as conn:
        existing = await conn.fetchrow(
            "SELECT * FROM inventory_commands WHERE idempotency_key = $1 FOR UPDATE",
            idem,
        )
        if existing is not None:
            if str(existing["command_type"]) != "stocktake" or str(existing["request_hash"]) != req_hash:
                raise LoiNghiepVuThuongMai(
                    409,
                    "IDEMPOTENCY_PAYLOAD_MISMATCH",
                    f"Idempotency key '{idem}' đã được sử dụng với dữ liệu kiểm kê khác.",
                )
            if existing["status"] == "succeeded":
                resp_cu = thao_tac_don._dict_tu_json(existing["response_json"])
                return {
                    "ok": True,
                    "trang_thai_giao_dich": "thanh_cong_xac_thuc",
                    "outcome_class": "committed_success",
                    "tx_committed": True,
                    "tx_rolled_back": False,
                    "idempotent_replay": True,
                    "command_id": str(existing["id"]),
                    "idempotency_key": idem,
                    "item_code": ma_sp,
                    "warehouse": kho,
                    "previous_actual_qty": int(round(float(resp_cu.get("previous_actual_qty") or 0))),
                    "new_actual_qty": int(round(float(resp_cu.get("new_actual_qty") or counted_int))),
                    "reserved_stock": int(round(float(resp_cu.get("reserved_stock") or 0))),
                    "available_for_sale": int(round(float(resp_cu.get("available_for_sale") or 0))),
                    "delta_qty": int(round(float(resp_cu.get("delta") or 0))),
                    "branch": resp_cu.get("branch"),
                    "movement_voucher_created": bool(resp_cu.get("movement_voucher_created")),
                    "erp_doc_type": existing["erp_doc_type"],
                    "erp_doc_name": existing["erp_doc_name"],
                    "stocktake_evidence_ref": resp_cu.get("stocktake_evidence_ref"),
                    "ly_do": str(existing["reason"]),
                    "actor": str(existing["actor"]),
                }
            if existing["status"] == "committed_hold":
                hold_cu = thao_tac_don._dict_tu_json(existing["response_json"])
                return {
                    "ok": False,
                    "trang_thai_giao_dich": "tu_choi_hoac_loi",
                    "outcome_class": "business_error_with_committed_side_effect",
                    "http_status": 409,
                    "ma_loi": "STOCKTAKE_BELOW_RESERVED_HOLD_APPLIED",
                    "thong_diep": str(existing["error_message"] or hold_cu.get("message") or ""),
                    "tx_committed": True,
                    "tx_rolled_back": False,
                    "hold_active": True,
                    "orders_auto_cancelled": False,
                    "idempotent_replay": True,
                    "command_id": str(existing["id"]),
                    "idempotency_key": idem,
                    "item_code": ma_sp,
                    "warehouse": kho,
                    "ly_do": str(existing["reason"]),
                    "hold_details": hold_cu,
                }
            if existing["status"] == "rejected":
                raise LoiNghiepVuThuongMai(
                    422,
                    str(existing["error_code"] or "PREVIOUSLY_REJECTED"),
                    str(existing["error_message"] or "Lệnh kiểm kê đã bị từ chối trước đó."),
                )
            can_doi_soat_cu = True
        else:
            try:
                row_ins = await conn.fetchrow(
                    """
                    INSERT INTO inventory_commands (
                        id, command_type, idempotency_key, warehouse, item_code,
                        items_payload, canonical_payload, request_hash, reason,
                        status, actor, actor_user_id, actor_type
                    ) VALUES (
                        $1, 'stocktake', $2, $3, $4,
                        $5, $6, $7, $8,
                        'dispatched', $9, (SELECT id FROM nguoi_dung WHERE id = $10), $11
                    )
                    RETURNING *
                    """,
                    cmd_id,
                    idem,
                    kho,
                    ma_sp,
                    [{"item_code": ma_sp, "warehouse": kho, "counted_qty": counted_int}],
                    canonical_payload,
                    req_hash,
                    ly_do_sach,
                    actor_name,
                    actor_uid,
                    "staff" if caller_type == "staff" else "system",
                )
                cmd_row_saved = dict(row_ins)
            except asyncpg.UniqueViolationError as exc:
                raise LoiNghiepVuThuongMai(
                    409,
                    "IDEMPOTENCY_PAYLOAD_MISMATCH",
                    f"Idempotency key '{idem}' đang được sử dụng đồng thời.",
                ) from exc

    if can_doi_soat_cu:
        return await doi_soat_lenh_kho(
            idempotency_key=idem,
            nguoi_thuc_hien=nguoi_thuc_hien,
            caller_type=caller_type,
            adapter=erp,
        )

    assert cmd_row_saved is not None

    # Ngoài PG TX: Gọi reconcile_stock_controlled
    khang_dinh_khong_giu_pg_tx_qua_http(f"reconcile_stock_controlled({ma_sp})")
    try:
        erp_resp = await erp.reconcile_stock_controlled(canonical_payload)
    except LoiStockHoldDaCommitERP as exc_hold:
        return await _hoan_tat_ket_qua_kiem_ke_trong_pg(
            cmd_row=cmd_row_saved,
            erp_resp=None,
            hold_committed_payload=dict(exc_hold.du_lieu or {}),
        )
    except LoiTuChoiNghiepVuERP as exc_rej:
        async with _giao_dich_pg_ngan() as conn2:
            await conn2.execute(
                """
                UPDATE inventory_commands
                SET status = 'rejected',
                    tx_committed = FALSE,
                    tx_rolled_back = TRUE,
                    error_code = $2,
                    error_message = $3,
                    response_json = $4,
                    completed_at = now(),
                    updated_at = now()
                WHERE id = $1
                """,
                cmd_id,
                exc_rej.ma_loi,
                exc_rej.thong_diep[:1000],
                exc_rej.du_lieu,
            )
        raise _chuyen_loi_erp_sang_nghiep_vu_kho(exc_rej) from exc_rej
    except (LoiChuaXacDinhKetQuaERP, LoiKetNoiHoacHeThongERP) as exc_unk:
        phan_loai = phan_loai_ket_qua_giao_dich_erp(exc_unk)
        async with _giao_dich_pg_ngan() as conn2:
            await conn2.execute(
                """
                UPDATE inventory_commands
                SET status = 'unknown_timeout',
                    error_code = $2,
                    error_message = $3,
                    updated_at = now()
                WHERE id = $1
                """,
                cmd_id,
                exc_unk.ma_loi,
                exc_unk.thong_diep[:1000],
            )
            await db.log_event(
                "kho.lenh_chua_ro_ket_qua",
                actor=actor_name,
                ref_id=cmd_id,
                conn=conn2,
                command_type="stocktake",
                item_code=ma_sp,
                warehouse=kho,
                idempotency_key=idem,
                ma_loi=exc_unk.ma_loi,
            )
        return {
            "ok": False,
            "trang_thai_giao_dich": "chua_ro_ket_qua",
            "cho_phep_bao_hoan_tat": False,
            "duoc_phep_retry_key_moi": False,
            **phan_loai,
            "command_id": str(cmd_id),
            "idempotency_key": idem,
            "ma_loi": exc_unk.ma_loi,
            "thong_diep": exc_unk.thong_diep,
        }

    return await _hoan_tat_ket_qua_kiem_ke_trong_pg(
        cmd_row=cmd_row_saved,
        erp_resp=erp_resp,
        hold_committed_payload=None,
    )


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


async def mo_khoa_ton_kho_co_kiem_soat(
    *,
    item_code: str,
    stocktake_evidence_ref: str,
    ly_do: str,
    idempotency_key: str,
    warehouse: str | None = None,
    nguoi_thuc_hien: Mapping[str, Any] | None = None,
    caller_type: str = "staff",
    raw_args: Mapping[str, Any] | None = None,
    adapter: Any = None,
) -> dict[str, Any]:
    """Mở khóa tồn kho (`Stock Hold`) có kiểm soát với quyền riêng `kho.mo_khoa` và bằng chứng kiểm kê bất biến (`Mục 4.4`)."""
    if caller_type == "ai_tool":
        await db.log_event(
            "commerce.security.blocked",
            actor="agent",
            ly_do="AI cố gọi mo_khoa_ton_kho_co_kiem_soat (cấm tuyệt đối AI gỡ Stock Hold)",
        )
        raise LoiNghiepVuThuongMai(
            403,
            "AI_STOCK_HOLD_RELEASE_FORBIDDEN",
            "AI tuyệt đối không được phép gỡ khóa bán tồn kho (Stock Hold).",
        )
    if caller_type != "staff":
        raise LoiNghiepVuThuongMai(
            403,
            "STAFF_ONLY_STOCK_HOLD_RELEASE",
            "Chỉ người dùng có quyền quản trị kho.mo_khoa mới được gỡ khóa tồn kho.",
        )
    if not nguoi_thuc_hien or not xac_thuc.duoc_phep(dict(nguoi_thuc_hien), "kho.mo_khoa"):
        raise LoiNghiepVuThuongMai(
            403,
            "PERMISSION_DENIED",
            "Tài khoản không có quyền gỡ khóa bán tồn kho (kho.mo_khoa).",
            chi_tiet={"required_permission": "kho.mo_khoa"},
        )

    # Mục 4.4: Cấm nhập lại tay counted_qty trên giao diện/API mở khóa — bắt buộc dùng bằng chứng kiểm kê đã lưu
    if raw_args and ("counted_qty" in raw_args or "verified_counted_qty" in raw_args):
        raise LoiNghiepVuThuongMai(
            422,
            "DIRECT_COUNTED_QTY_ON_UNLOCK_FORBIDDEN",
            "Mở khóa tồn kho không nhận nhập tay counted_qty; bắt buộc truyền stocktake_evidence_ref của phiên kiểm kê hợp lệ.",
        )

    ma_sp = (item_code or "").strip()
    ev_ref = (stocktake_evidence_ref or "").strip()
    idem = (idempotency_key or "").strip()
    ly_do_sach = (ly_do or "").strip()

    if not ma_sp:
        raise LoiNghiepVuThuongMai(422, "MISSING_ITEM_CODE", "Thiếu mã sản phẩm (item_code) cần mở khóa.")
    if not ev_ref:
        raise LoiNghiepVuThuongMai(
            422,
            "STOCKTAKE_EVIDENCE_REQUIRED",
            "Bắt buộc chọn mã bằng chứng kiểm kê hợp lệ (stocktake_evidence_ref) trước khi mở khóa tồn.",
        )
    if not idem:
        raise LoiNghiepVuThuongMai(422, "MISSING_IDEMPOTENCY_KEY", "Thiếu idempotency_key bắt buộc khi mở khóa tồn.")
    if len(ly_do_sach) < 5:
        raise LoiNghiepVuThuongMai(
            422,
            "RELEASE_AUDIT_NOTE_REQUIRED",
            "Bắt buộc nhập lý do mở khóa tồn kho tối thiểu 5 ký tự để lưu kiểm toán.",
        )

    erp = await lay_nguon_erpnext_v2(adapter)
    kho = (warehouse or erp._ma_kho).strip()
    actor_name = _ten_nguoi_thuc_hien(nguoi_thuc_hien, caller_type="staff")
    actor_uid = UUID(str(nguoi_thuc_hien["id"])) if nguoi_thuc_hien.get("id") else None

    # PG TX 1: Đọc & khóa bằng chứng kiểm kê + ghi ý định vào inventory_commands
    cmd_id = uuid4()
    cmd_row_saved: dict[str, Any] | None = None
    can_doi_soat_cu = False
    canonical_payload: dict[str, Any] = {}

    async with _giao_dich_pg_ngan() as conn:
        existing = await conn.fetchrow(
            "SELECT * FROM inventory_commands WHERE idempotency_key = $1 FOR UPDATE",
            idem,
        )
        if existing is not None:
            if str(existing["command_type"]) != "release_stock_hold":
                raise LoiNghiepVuThuongMai(
                    409,
                    "IDEMPOTENCY_PAYLOAD_MISMATCH",
                    f"Idempotency key '{idem}' đã được sử dụng cho loại lệnh khác.",
                )
            saved_pl = thao_tac_don._dict_tu_json(existing["canonical_payload"])
            if (
                str(saved_pl.get("item_code") or "") != ma_sp
                or str(saved_pl.get("warehouse") or "") != kho
                or str(saved_pl.get("stocktake_evidence_ref") or "") != ev_ref
                or str(saved_pl.get("release_note") or "") != ly_do_sach
            ):
                raise LoiNghiepVuThuongMai(
                    409,
                    "IDEMPOTENCY_PAYLOAD_MISMATCH",
                    f"Idempotency key '{idem}' đã dùng với nội dung mở khóa khác.",
                )
            if existing["status"] == "succeeded":
                resp_cu = thao_tac_don._dict_tu_json(existing["response_json"])
                return {
                    "ok": True,
                    "trang_thai_giao_dich": "thanh_cong_xac_thuc",
                    "idempotent_replay": True,
                    "command_id": str(existing["id"]),
                    "idempotency_key": idem,
                    "item_code": ma_sp,
                    "warehouse": kho,
                    "hold_status": "RELEASED",
                    "stocktake_evidence_ref": ev_ref,
                    "verified_counted_qty": int(round(float(resp_cu.get("verified_counted_qty") or resp_cu.get("actual_qty") or 0))),
                    "actual_qty": int(round(float(resp_cu.get("actual_qty") or 0))),
                    "reserved_stock": int(round(float(resp_cu.get("reserved_stock") or 0))),
                    "available_for_sale": int(round(float(resp_cu.get("available_for_sale") or 0))),
                    "released_by": resp_cu.get("released_by") or str(existing["actor"]),
                    "released_at": resp_cu.get("released_at"),
                    "ly_do": str(existing["reason"]),
                }
            if existing["status"] == "rejected":
                raise LoiNghiepVuThuongMai(
                    409,
                    str(existing["error_code"] or "PREVIOUSLY_REJECTED"),
                    str(existing["error_message"] or "Yêu cầu mở khóa đã bị từ chối trước đó."),
                )
            can_doi_soat_cu = True
        else:
            ev_row = await conn.fetchrow(
                "SELECT * FROM stocktake_evidences WHERE evidence_ref = $1 FOR UPDATE",
                ev_ref,
            )
            if ev_row is None:
                raise LoiNghiepVuThuongMai(
                    404,
                    "STOCKTAKE_EVIDENCE_NOT_FOUND",
                    f"Không tìm thấy bằng chứng kiểm kê '{ev_ref}'. Vui lòng thực hiện kiểm kê trước khi mở khóa.",
                )
            if str(ev_row["item_code"]) != ma_sp or str(ev_row["warehouse"]) != kho:
                raise LoiNghiepVuThuongMai(
                    422,
                    "STOCKTAKE_EVIDENCE_ITEM_MISMATCH",
                    f"Bằng chứng kiểm kê '{ev_ref}' thuộc ({ev_row['item_code']}, {ev_row['warehouse']}), "
                    f"không khớp ({ma_sp}, {kho}).",
                )
            if str(ev_row["status"]) != "valid":
                raise LoiNghiepVuThuongMai(
                    409,
                    "STALE_STOCKTAKE_EVIDENCE",
                    f"Bằng chứng kiểm kê '{ev_ref}' không còn hiệu lực (trạng thái '{ev_row['status']}'); "
                    "bắt buộc thực hiện kiểm kê xác nhận lại trước khi mở khóa.",
                )

            canonical_payload = {
                "idempotency_key": idem,
                "item_code": ma_sp,
                "warehouse": kho,
                "release_note": ly_do_sach,
                "cskh_actor": actor_name,
                "require_evidence_snapshot": True,
                "stocktake_evidence_ref": ev_ref,
                "verified_counted_qty": int(ev_row["verified_counted_qty"]),
                "expected_hold_event_name": ev_row["hold_event_name_context"],
                "expected_latest_sle_name": ev_row["latest_sle_name"],
                "expected_erp_fingerprint": str(ev_row["erp_state_fingerprint"]),
            }
            req_hash = tinh_request_hash_chuan(canonical_payload)
            try:
                row_ins = await conn.fetchrow(
                    """
                    INSERT INTO inventory_commands (
                        id, command_type, idempotency_key, warehouse, item_code,
                        items_payload, canonical_payload, request_hash, reason,
                        evidence_ref, status, actor, actor_user_id, actor_type
                    ) VALUES (
                        $1, 'release_stock_hold', $2, $3, $4,
                        $5, $6, $7, $8,
                        $9, 'dispatched', $10, (SELECT id FROM nguoi_dung WHERE id = $11), 'staff'
                    )
                    RETURNING *
                    """,
                    cmd_id,
                    idem,
                    kho,
                    ma_sp,
                    [{"item_code": ma_sp, "warehouse": kho, "stocktake_evidence_ref": ev_ref}],
                    canonical_payload,
                    req_hash,
                    ly_do_sach,
                    ev_ref,
                    actor_name,
                    actor_uid,
                )
                cmd_row_saved = dict(row_ins)
            except asyncpg.UniqueViolationError as exc:
                raise LoiNghiepVuThuongMai(
                    409,
                    "IDEMPOTENCY_PAYLOAD_MISMATCH",
                    f"Idempotency key '{idem}' đang được sử dụng đồng thời.",
                ) from exc

    if can_doi_soat_cu:
        return await doi_soat_lenh_kho(
            idempotency_key=idem,
            nguoi_thuc_hien=nguoi_thuc_hien,
            caller_type="staff",
            adapter=erp,
        )

    assert cmd_row_saved is not None

    # Ngoài PG TX: Gọi RPC release_stock_hold_controlled (kiểm chứng trực tiếp dưới lock_bins_and_holds trên ERPNext!)
    khang_dinh_khong_giu_pg_tx_qua_http(f"release_stock_hold_controlled({ma_sp})")
    try:
        erp_resp = await erp.release_stock_hold_controlled(canonical_payload)
    except LoiTuChoiNghiepVuERP as exc_rej:
        async with _giao_dich_pg_ngan() as conn2:
            if exc_rej.ma_loi in {"STALE_STOCKTAKE_EVIDENCE", "HOLD_RELEASE_INVARIANT_NOT_RESTORED"}:
                await conn2.execute(
                    "UPDATE stocktake_evidences SET status = 'invalidated' WHERE evidence_ref = $1 AND status = 'valid'",
                    ev_ref,
                )
            await conn2.execute(
                """
                UPDATE inventory_commands
                SET status = 'rejected',
                    tx_committed = FALSE,
                    tx_rolled_back = TRUE,
                    error_code = $2,
                    error_message = $3,
                    response_json = $4,
                    completed_at = now(),
                    updated_at = now()
                WHERE id = $1
                """,
                cmd_id,
                exc_rej.ma_loi,
                exc_rej.thong_diep[:1000],
                exc_rej.du_lieu,
            )
            await db.log_event(
                "kho.mo_khoa_tu_choi",
                actor=actor_name,
                ref_id=cmd_id,
                conn=conn2,
                item_code=ma_sp,
                warehouse=kho,
                stocktake_evidence_ref=ev_ref,
                ma_loi=exc_rej.ma_loi,
                ly_do=ly_do_sach,
            )
        raise _chuyen_loi_erp_sang_nghiep_vu_kho(exc_rej) from exc_rej
    except (LoiChuaXacDinhKetQuaERP, LoiKetNoiHoacHeThongERP) as exc_unk:
        async with _giao_dich_pg_ngan() as conn2:
            await conn2.execute(
                """
                UPDATE inventory_commands
                SET status = 'unknown_timeout',
                    error_code = $2,
                    error_message = $3,
                    updated_at = now()
                WHERE id = $1
                """,
                cmd_id,
                exc_unk.ma_loi,
                exc_unk.thong_diep[:1000],
            )
            await db.log_event(
                "kho.lenh_chua_ro_ket_qua",
                actor=actor_name,
                ref_id=cmd_id,
                conn=conn2,
                command_type="release_stock_hold",
                item_code=ma_sp,
                warehouse=kho,
                stocktake_evidence_ref=ev_ref,
                idempotency_key=idem,
                ma_loi=exc_unk.ma_loi,
            )
        return {
            "ok": False,
            "trang_thai_giao_dich": "chua_ro_ket_qua",
            "cho_phep_bao_hoan_tat": False,
            "duoc_phep_retry_key_moi": False,
            "command_id": str(cmd_id),
            "idempotency_key": idem,
            "ma_loi": exc_unk.ma_loi,
            "thong_diep": exc_unk.thong_diep,
        }

    return await _hoan_tat_ket_qua_mo_khoa_trong_pg(
        cmd_row=cmd_row_saved,
        erp_resp=erp_resp,
    )
