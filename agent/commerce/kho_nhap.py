"""
Dịch vụ Nhập kho nguyên tử nhiều dòng & Đối soát lệnh kho bền vững (`WP-CM-08` — Mục 4.2, `TK-04`, `D-INV-05`).

NGUYÊN TẮC BẤT BIẾN
-------------------
1. Mọi phiếu nhập hàng mới đi qua `post_stock_entry_atomic` (`Material Receipt`) vào kho bán hàng chuẩn `WH_MAIN`;
   tuyệt đối cấm nhập hàng mua mới vào `WH_DAMAGED` và cấm dùng `Material Receipt` thường để nhập hàng hoàn đơn đã giao.
2. Số lượng nhập bắt buộc là số nguyên dương (`D-INV-02`); lý do/ghi chú nhập kho bắt buộc có nội dung thực.
3. Không dùng fallback `50.000đ` giả định hoặc giá bán lẻ thay cho giá vốn (`D-INV-05`). Chỉ chấp nhận đơn giá nhập `> 0`,
   giá vốn có căn cứ trên ERPNext (`Bin`/`Item`/Bảng giá mua), hoặc xác nhận tường minh `allow_zero_valuation=True`
   kèm `zero_valuation_reason >= 5` ký tự có lưu kiểm toán.
4. Nếu một SKU trong phiếu nhiều dòng không hợp lệ hoặc thiếu giá vốn có căn cứ -> rollback nguyên tử toàn bộ phiếu.
5. Nhập kho bổ sung cho SKU đang `Stock Hold` KHÔNG tự động mở khóa bán (`hold_active` giữ nguyên).
6. Tách 2 giao dịch PostgreSQL ngắn trên `inventory_commands` (`0` giữ PG TX qua HTTP, phục hồi an toàn khi timeout).
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from decimal import Decimal, InvalidOperation
from typing import Any
from uuid import UUID, uuid4

import asyncpg

from agent import db
from agent.commerce.kho_hoan_tat import (
    _hoan_tat_ket_qua_kiem_ke_trong_pg,
    _hoan_tat_ket_qua_mo_khoa_trong_pg,
)
from agent.commerce.service import (
    LoiNghiepVuThuongMai,
    _giao_dich_pg_ngan,
    _ten_nguoi_thuc_hien,
    khang_dinh_khong_giu_pg_tx_qua_http,
    lay_nguon_erpnext_v2,
    phan_loai_ket_qua_giao_dich_erp,
)
from agent.commerce import thao_tac_don
from agent.security import xac_thuc
from agent.erp.loi_v2 import (
    LoiChuaXacDinhKetQuaERP,
    LoiKetNoiHoacHeThongERP,
    LoiPhanLoaiERP,
    LoiStockHoldDaCommitERP,
    LoiTuChoiNghiepVuERP,
    tinh_request_hash_chuan,
)


def kiem_so_nguyen_kho_chat(
    gia_tri: Any,
    *,
    cho_phep_khong: bool,
    ma_loi: str,
    ten_truong: str,
) -> int:
    """Ràng buộc số lượng kho là số nguyên chặt chẽ (`D-INV-02`: cấm bool, số âm và phần thập phân lẻ)."""
    if isinstance(gia_tri, bool) or gia_tri is None or str(gia_tri).strip() == "":
        raise LoiNghiepVuThuongMai(422, ma_loi, f"Trường '{ten_truong}' không hợp lệ ({gia_tri!r}).")
    try:
        dec = Decimal(str(gia_tri).strip())
    except InvalidOperation as exc:
        raise LoiNghiepVuThuongMai(422, ma_loi, f"Trường '{ten_truong}' không phải số hợp lệ ({gia_tri!r}).") from exc
    if not dec.is_finite() or dec != dec.to_integral_value():
        raise LoiNghiepVuThuongMai(
            422,
            ma_loi,
            f"Trường '{ten_truong}' bắt buộc là số nguyên trong phạm vi bán lẻ hiện tại (nhận {gia_tri!r}).",
        )
    ival = int(dec)
    if ival < 0:
        raise LoiNghiepVuThuongMai(422, ma_loi, f"Trường '{ten_truong}' không được âm ({gia_tri!r}).")
    if not cho_phep_khong and ival <= 0:
        raise LoiNghiepVuThuongMai(422, ma_loi, f"Trường '{ten_truong}' phải lớn hơn 0 ({gia_tri!r}).")
    return ival


def _kiem_don_gia_von_dau_vao(
    raw_rate: Any,
    *,
    item_code: str,
    allow_zero_valuation: bool,
    zero_valuation_reason: str,
) -> float | None:
    if raw_rate is None or str(raw_rate).strip() == "":
        if allow_zero_valuation and len(zero_valuation_reason) < 5:
            raise LoiNghiepVuThuongMai(
                422,
                "ZERO_VALUATION_REQUIRES_REASON",
                f"Xác nhận giá vốn 0đ cho '{item_code}' bắt buộc kèm lý do tối thiểu 5 ký tự.",
            )
        return None
    if isinstance(raw_rate, bool):
        raise LoiNghiepVuThuongMai(422, "INVALID_VALUATION_RATE", f"Đơn giá nhập không hợp lệ cho '{item_code}'.")
    try:
        dec = Decimal(str(raw_rate).strip())
    except InvalidOperation as exc:
        raise LoiNghiepVuThuongMai(422, "INVALID_VALUATION_RATE", f"Đơn giá nhập không hợp lệ cho '{item_code}'.") from exc
    if not dec.is_finite() or dec < 0:
        raise LoiNghiepVuThuongMai(422, "INVALID_VALUATION_RATE", f"Đơn giá nhập không được âm cho '{item_code}'.")
    val = float(dec)
    if val == 0.0:
        if not allow_zero_valuation or len(zero_valuation_reason) < 5:
            raise LoiNghiepVuThuongMai(
                422,
                "ZERO_VALUATION_REQUIRES_REASON",
                f"Đơn giá nhập 0đ cho '{item_code}' chỉ hợp lệ khi bật allow_zero_valuation=True kèm lý do tối thiểu 5 ký tự.",
            )
    return val


def _chuyen_loi_erp_sang_nghiep_vu_kho(exc: LoiPhanLoaiERP) -> LoiNghiepVuThuongMai:
    ma_http = int(exc.http_status or 422)
    if exc.ket_qua_chua_xac_dinh:
        ma_http = 504
    chi_tiet = dict(exc.sang_dict())
    du_lieu = dict(exc.du_lieu or {})
    if exc.ma_loi == "VALUATION_RATE_REQUIRED":
        chi_tiet.update(
            {
                "requires_valuation_input": True,
                "valuation_field": str(du_lieu.get("valuation_field") or "unit_cost_vnd"),
                "cho_phep_tao_khoa_moi": True,
                "item_code": du_lieu.get("item_code"),
                "warehouse": du_lieu.get("warehouse"),
                "current_actual_qty": du_lieu.get("current_actual_qty"),
                "counted_qty": du_lieu.get("counted_qty"),
                "positive_delta_qty": du_lieu.get("positive_delta_qty"),
            }
        )
    return LoiNghiepVuThuongMai(
        ma_http,
        exc.ma_loi,
        exc.thong_diep,
        trang_thai_giao_dich=exc.sang_trang_thai_giao_dich(),
        chi_tiet=chi_tiet,
    )


async def nhap_kho_nguyen_tu(
    *,
    items: Sequence[Mapping[str, Any]],
    ly_do: str,
    idempotency_key: str,
    warehouse: str | None = None,
    allow_zero_valuation: bool = False,
    zero_valuation_reason: str | None = None,
    nguoi_thuc_hien: Mapping[str, Any] | None = None,
    caller_type: str = "staff",
    raw_args: Mapping[str, Any] | None = None,
    adapter: Any = None,
) -> dict[str, Any]:
    """Lập phiếu nhập kho `Material Receipt` nhiều SKU nguyên tử vào `WH_MAIN` (`TK-04`, `D-INV-05`)."""
    if caller_type == "ai_tool":
        await db.log_event(
            "commerce.security.blocked",
            actor="agent",
            ly_do="AI cố gọi nhap_kho_nguyen_tu (chặn thao tác ghi tồn kho tự động)",
        )
        raise LoiNghiepVuThuongMai(
            403,
            "AI_STOCK_RECEIPT_FORBIDDEN",
            "AI tuyệt đối không được thực hiện lập phiếu nhập kho.",
        )
    if caller_type == "staff":
        if not nguoi_thuc_hien or not xac_thuc.duoc_phep(dict(nguoi_thuc_hien), "kho.sua"):
            raise LoiNghiepVuThuongMai(
                403,
                "PERMISSION_DENIED",
                "Tài khoản không có quyền lập phiếu nhập kho (kho.sua).",
                chi_tiet={"required_permission": "kho.sua"},
            )
    elif caller_type != "system":
        raise LoiNghiepVuThuongMai(403, "INVALID_CALLER_TYPE", f"caller_type không hợp lệ: {caller_type!r}")

    if raw_args and (
        raw_args.get("is_return_goods") is True
        or raw_args.get("return_request_id")
        or raw_args.get("original_delivery_note")
    ):
        raise LoiNghiepVuThuongMai(
            422,
            "RETURN_GOODS_VIA_STOCK_ENTRY_FORBIDDEN",
            "Không dùng chức năng nhập kho mới để nhập hàng hoàn của đơn đã giao; bắt buộc đi qua luồng kiểm hàng hoàn.",
        )

    idem = (idempotency_key or "").strip()
    if not idem:
        raise LoiNghiepVuThuongMai(422, "MISSING_IDEMPOTENCY_KEY", "Thiếu idempotency_key bắt buộc khi lập phiếu nhập kho.")

    ly_do_sach = (ly_do or "").strip()
    if len(ly_do_sach) < 3:
        raise LoiNghiepVuThuongMai(
            422,
            "RECEIPT_REASON_REQUIRED",
            "Bắt buộc nhập lý do / ghi chú nguồn nhập kho (tối thiểu 3 ký tự).",
        )

    if not items:
        raise LoiNghiepVuThuongMai(422, "EMPTY_STOCK_ITEMS", "Danh sách sản phẩm nhập kho không được trống.")

    erp = await lay_nguon_erpnext_v2(adapter)
    kho_chinh = erp._ma_kho
    kho_dich = (warehouse or kho_chinh).strip()
    if kho_dich != kho_chinh:
        raise LoiNghiepVuThuongMai(
            422,
            "INVALID_RECEIPT_WAREHOUSE",
            f"Phiếu nhập hàng mới chỉ được phép nhập vào kho bán hàng chuẩn '{kho_chinh}' (nhận '{kho_dich}').",
        )

    top_allow_zero = bool(allow_zero_valuation is True)
    top_zero_reason = str(zero_valuation_reason or "").strip()

    erp_items: list[dict[str, Any]] = []
    for raw_it in items:
        if not isinstance(raw_it, Mapping):
            raise LoiNghiepVuThuongMai(422, "INVALID_ITEM_ROW", "Mỗi dòng nhập kho phải là object hợp lệ.")
        ic = str(raw_it.get("item_code") or "").strip()
        if not ic:
            raise LoiNghiepVuThuongMai(422, "MISSING_ITEM_CODE", "Thiếu mã sản phẩm (item_code) trên dòng nhập kho.")
        line_wh = str(raw_it.get("t_warehouse") or raw_it.get("warehouse") or kho_dich).strip()
        if line_wh != kho_chinh:
            raise LoiNghiepVuThuongMai(
                422,
                "DIRECT_RECEIPT_TO_DAMAGED_FORBIDDEN"
                if (erp._ma_kho_hong and line_wh == erp._ma_kho_hong) or "WH_DAMAGED" in line_wh
                else "INVALID_RECEIPT_WAREHOUSE",
                f"Dòng '{ic}' chỉ được phép nhập vào kho bán hàng chuẩn '{kho_chinh}'.",
            )
        if raw_it.get("s_warehouse"):
            raise LoiNghiepVuThuongMai(
                422,
                "INVALID_WAREHOUSE_FOR_RECEIPT",
                "Phiếu nhập kho mới (Material Receipt) không được chứa kho xuất (s_warehouse).",
            )

        qty_int = kiem_so_nguyen_kho_chat(
            raw_it.get("qty"),
            cho_phep_khong=False,
            ma_loi="INVALID_STOCK_QTY",
            ten_truong=f"qty({ic})",
        )
        line_allow_zero = bool(raw_it.get("allow_zero_valuation") is True or top_allow_zero)
        line_zero_reason = str(raw_it.get("zero_valuation_reason") or top_zero_reason or "").strip()
        raw_rate = raw_it.get("unit_cost_vnd") if "unit_cost_vnd" in raw_it else raw_it.get("basic_rate")
        parsed_rate = _kiem_don_gia_von_dau_vao(
            raw_rate,
            item_code=ic,
            allow_zero_valuation=line_allow_zero,
            zero_valuation_reason=line_zero_reason,
        )

        row_payload: dict[str, Any] = {
            "item_code": ic,
            "t_warehouse": kho_chinh,
            "qty": qty_int,
        }
        if parsed_rate is not None:
            row_payload["basic_rate"] = parsed_rate
        if line_allow_zero:
            row_payload["allow_zero_valuation"] = True
            row_payload["zero_valuation_reason"] = line_zero_reason
        erp_items.append(row_payload)

    actor_name = _ten_nguoi_thuc_hien(nguoi_thuc_hien, caller_type=caller_type)
    actor_uid = UUID(str(nguoi_thuc_hien["id"])) if (nguoi_thuc_hien and nguoi_thuc_hien.get("id")) else None
    cty = await erp.lay_company_mac_dinh()

    canonical_payload: dict[str, Any] = {
        "idempotency_key": idem,
        "stock_entry_type": "Material Receipt",
        "company": cty,
        "items": erp_items,
        "remarks": f"Nhập kho CSKH ({actor_name}): {ly_do_sach}"[:450],
    }
    if top_allow_zero:
        canonical_payload["allow_zero_valuation"] = True
        canonical_payload["zero_valuation_reason"] = top_zero_reason
    req_hash = tinh_request_hash_chuan(canonical_payload)

    # PG TX 1: Kiểm tra idempotency / lệnh đang treo và ghi ý định vào inventory_commands
    cmd_id = uuid4()
    can_doi_soat_lenh_cu = False
    async with _giao_dich_pg_ngan() as conn:
        existing = await conn.fetchrow(
            "SELECT * FROM inventory_commands WHERE idempotency_key = $1 FOR UPDATE",
            idem,
        )
        if existing is not None:
            if str(existing["command_type"]) != "stock_receipt" or str(existing["request_hash"]) != req_hash:
                raise LoiNghiepVuThuongMai(
                    409,
                    "IDEMPOTENCY_PAYLOAD_MISMATCH",
                    f"Idempotency key '{idem}' đã được sử dụng với nội dung phiếu kho khác.",
                )
            if existing["status"] == "succeeded":
                resp_cu = thao_tac_don._dict_tu_json(existing["response_json"])
                return {
                    "ok": True,
                    "trang_thai_giao_dich": "thanh_cong_xac_thuc",
                    "idempotent_replay": True,
                    "command_id": str(existing["id"]),
                    "stock_entry": existing["erp_doc_name"] or resp_cu.get("stock_entry"),
                    "warehouse": kho_chinh,
                    "ly_do": str(existing["reason"]),
                    "actor": str(existing["actor"]),
                    "bins": resp_cu.get("bins") or [],
                    "valuation_details": resp_cu.get("valuation_details") or [],
                }
            if existing["status"] == "rejected":
                raise LoiNghiepVuThuongMai(
                    422,
                    str(existing["error_code"] or "PREVIOUSLY_REJECTED"),
                    str(existing["error_message"] or "Phiếu nhập kho với idempotency_key này đã bị từ chối trước đó."),
                )
            cmd_id = existing["id"]
            can_doi_soat_lenh_cu = True
        else:
            try:
                await conn.execute(
                    """
                    INSERT INTO inventory_commands (
                        id, command_type, idempotency_key, warehouse, item_code,
                        items_payload, canonical_payload, request_hash, reason,
                        status, actor, actor_user_id, actor_type
                    ) VALUES (
                        $1, 'stock_receipt', $2, $3, $4,
                        $5, $6, $7, $8,
                        'dispatched', $9, (SELECT id FROM nguoi_dung WHERE id = $10), $11
                    )
                    """,
                    cmd_id,
                    idem,
                    kho_chinh,
                    erp_items[0]["item_code"] if len(erp_items) == 1 else None,
                    erp_items,
                    canonical_payload,
                    req_hash,
                    ly_do_sach,
                    actor_name,
                    actor_uid,
                    "staff" if caller_type == "staff" else "system",
                )
            except asyncpg.UniqueViolationError as exc:
                raise LoiNghiepVuThuongMai(
                    409,
                    "IDEMPOTENCY_PAYLOAD_MISMATCH",
                    f"Idempotency key '{idem}' đang được sử dụng đồng thời.",
                ) from exc

    if can_doi_soat_lenh_cu:
        return await doi_soat_lenh_kho(
            idempotency_key=idem,
            nguoi_thuc_hien=nguoi_thuc_hien,
            caller_type=caller_type,
            adapter=erp,
        )

    # Ngoài PG TX: Gọi RPC nguyên tử post_stock_entry_atomic
    khang_dinh_khong_giu_pg_tx_qua_http("post_stock_entry_atomic(stock_receipt)")
    try:
        erp_resp = await erp.post_stock_entry_atomic(canonical_payload)
    except LoiTuChoiNghiepVuERP as exc:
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
                exc.ma_loi,
                exc.thong_diep[:1000],
                exc.du_lieu,
            )
        raise _chuyen_loi_erp_sang_nghiep_vu_kho(exc) from exc
    except (LoiChuaXacDinhKetQuaERP, LoiKetNoiHoacHeThongERP) as exc:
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
                exc.ma_loi,
                exc.thong_diep[:1000],
            )
            await db.log_event(
                "kho.lenh_chua_ro_ket_qua",
                actor=actor_name,
                ref_id=cmd_id,
                conn=conn2,
                command_type="stock_receipt",
                idempotency_key=idem,
                warehouse=kho_chinh,
                ma_loi=exc.ma_loi,
            )
        return {
            "ok": False,
            "trang_thai_giao_dich": "chua_ro_ket_qua",
            "cho_phep_bao_hoan_tat": False,
            "duoc_phep_retry_key_moi": False,
            "command_id": str(cmd_id),
            "idempotency_key": idem,
            "ma_loi": exc.ma_loi,
            "thong_diep": exc.thong_diep,
        }

    # PG TX 2: Ghi nhận thành công + kiểm toán đầy đủ
    se_name = str(erp_resp.get("stock_entry") or "")
    async with _giao_dich_pg_ngan() as conn2:
        await conn2.execute(
            """
            UPDATE inventory_commands
            SET status = 'succeeded',
                erp_doc_type = 'Stock Entry',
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
            se_name or None,
            dict(erp_resp),
        )
        await db.log_event(
            "kho.nhap",
            actor=actor_name,
            ref_id=cmd_id,
            conn=conn2,
            stock_entry=se_name,
            warehouse=kho_chinh,
            ly_do=ly_do_sach,
            so_dong=len(erp_items),
            items=erp_items,
            valuation_details=erp_resp.get("valuation_details") or [],
        )

    return {
        "ok": True,
        "trang_thai_giao_dich": "thanh_cong_xac_thuc",
        "idempotent_replay": bool(erp_resp.get("idempotent_replay")),
        "command_id": str(cmd_id),
        "stock_entry": se_name,
        "warehouse": kho_chinh,
        "ly_do": ly_do_sach,
        "actor": actor_name,
        "bins": erp_resp.get("bins") or [],
        "valuation_details": erp_resp.get("valuation_details") or [],
    }


def _phan_loai_lenh_kho_cho_ui(cmd: Mapping[str, Any]) -> dict[str, Any]:
    """Chuẩn hóa cờ trạng thái `inventory_commands` để UI phân biệt commit, rollback và chưa rõ kết quả (`V07`)."""
    st = str(cmd["status"])
    if st == "succeeded":
        return {
            "outcome_state": "committed",
            "tx_committed": True,
            "tx_rolled_back": False,
            "indeterminate": False,
            "allow_same_key_replay": True,
            "allow_new_key": False,
        }
    if st == "committed_hold":
        return {
            "outcome_state": "committed_hold",
            "tx_committed": True,
            "tx_rolled_back": False,
            "indeterminate": False,
            "allow_same_key_replay": True,
            "allow_new_key": False,
        }
    if st == "rejected":
        return {
            "outcome_state": "rolled_back",
            "tx_committed": False,
            "tx_rolled_back": True,
            "indeterminate": False,
            "allow_same_key_replay": False,
            "allow_new_key": True,
        }
    return {
        "outcome_state": "indeterminate",
        "tx_committed": False,
        "tx_rolled_back": False,
        "indeterminate": True,
        "allow_same_key_replay": True,
        "allow_new_key": False,
    }


async def tra_cuu_trang_thai_lenh_kho(
    *,
    idempotency_key: str | None = None,
    command_id: UUID | str | None = None,
    nguoi_thuc_hien: Mapping[str, Any] | None = None,
    caller_type: str = "staff",
) -> dict[str, Any]:
    """Tra cứu CHỈ ĐỌC trạng thái `inventory_commands` từ PostgreSQL (`kho.doc`, `0` gọi ERPNext, `0` replay — `V02`, `V07`)."""
    if caller_type == "ai_tool":
        raise LoiNghiepVuThuongMai(403, "AI_INVENTORY_LOOKUP_FORBIDDEN", "AI không truy cập bảng điều hành lệnh kho.")
    if caller_type == "staff":
        if not nguoi_thuc_hien or not xac_thuc.duoc_phep(dict(nguoi_thuc_hien), "kho.doc"):
            raise LoiNghiepVuThuongMai(
                403,
                "PERMISSION_DENIED",
                "Tài khoản không có quyền xem thông tin lệnh kho (kho.doc).",
                chi_tiet={"required_permission": "kho.doc"},
            )

    async with _giao_dich_pg_ngan() as conn:
        if command_id is not None:
            cid = UUID(str(command_id))
            cmd = await conn.fetchrow("SELECT * FROM inventory_commands WHERE id = $1", cid)
        elif idempotency_key and idempotency_key.strip():
            cmd = await conn.fetchrow(
                "SELECT * FROM inventory_commands WHERE idempotency_key = $1",
                idempotency_key.strip(),
            )
        else:
            raise LoiNghiepVuThuongMai(422, "MISSING_COMMAND_IDENTIFIER", "Cần truyền command_id hoặc idempotency_key.")

    if cmd is None:
        raise LoiNghiepVuThuongMai(404, "INVENTORY_COMMAND_NOT_FOUND", "Không tìm thấy lệnh giao dịch kho.")

    cmd_type = str(cmd["command_type"])
    co = _phan_loai_lenh_kho_cho_ui(cmd)
    resp_saved = thao_tac_don._dict_tu_json(cmd["response_json"])
    return {
        "ok": str(cmd["status"]) == "succeeded",
        "read_only": True,
        "command_id": str(cmd["id"]),
        "idempotency_key": str(cmd["idempotency_key"]),
        "command_type": cmd_type,
        "warehouse": str(cmd["warehouse"]),
        "item_code": cmd.get("item_code"),
        "status": str(cmd["status"]),
        **co,
        "required_reconcile_permission": "kho.mo_khoa" if cmd_type == "release_stock_hold" else "kho.sua",
        "erp_doc_type": cmd.get("erp_doc_type"),
        "erp_doc_name": cmd.get("erp_doc_name"),
        "error_code": cmd.get("error_code"),
        "error_message": cmd.get("error_message"),
        "response": resp_saved,
    }


async def doi_soat_lenh_kho(
    *,
    idempotency_key: str | None = None,
    command_id: UUID | str | None = None,
    nguoi_thuc_hien: Mapping[str, Any] | None = None,
    caller_type: str = "staff",
    adapter: Any = None,
) -> dict[str, Any]:
    """Đối soát & phục hồi an toàn lệnh kho (`stock_receipt`, `stocktake`, `release_stock_hold`) bị timeout (`INV-13`).

    Tuân thủ nghiêm ngặt 2 bước:
    1. Gọi `lookup_idempotency` trên ERPNext: nếu `COMMITTED`, khôi phục ngay kết quả & bằng chứng kiểm kê mà `0` ghi trùng.
    2. Nếu `NOT_FOUND` (chưa chứng minh đã rollback!), phát lại ĐÚNG `idempotency_key` + `canonical_payload` đã lưu.
    """
    if caller_type == "ai_tool":
        raise LoiNghiepVuThuongMai(403, "AI_INVENTORY_RECONCILE_FORBIDDEN", "AI không được thực thi đối soát lệnh kho.")

    async with _giao_dich_pg_ngan() as conn:
        if command_id is not None:
            cid = UUID(str(command_id))
            cmd = await conn.fetchrow("SELECT * FROM inventory_commands WHERE id = $1", cid)
        elif idempotency_key and idempotency_key.strip():
            cmd = await conn.fetchrow("SELECT * FROM inventory_commands WHERE idempotency_key = $1", idempotency_key.strip())
        else:
            raise LoiNghiepVuThuongMai(422, "MISSING_COMMAND_IDENTIFIER", "Cần truyền command_id hoặc idempotency_key.")

    if cmd is None:
        raise LoiNghiepVuThuongMai(404, "INVENTORY_COMMAND_NOT_FOUND", "Không tìm thấy lệnh giao dịch kho cần đối soát.")

    cmd_type = str(cmd["command_type"])
    if caller_type == "staff":
        quyen_can = "kho.mo_khoa" if cmd_type == "release_stock_hold" else "kho.sua"
        if not nguoi_thuc_hien or not xac_thuc.duoc_phep(dict(nguoi_thuc_hien), quyen_can):
            raise LoiNghiepVuThuongMai(
                403,
                "PERMISSION_DENIED",
                f"Tài khoản không có quyền đối soát lệnh kho này ({quyen_can}).",
                chi_tiet={"required_permission": quyen_can},
            )

    if cmd["status"] in {"succeeded", "committed_hold", "rejected"}:
        resp_saved = thao_tac_don._dict_tu_json(cmd["response_json"])
        co_da_chot = _phan_loai_lenh_kho_cho_ui(cmd)
        return {
            "ok": cmd["status"] == "succeeded",
            "trang_thai_giao_dich": "thanh_cong_xac_thuc" if cmd["status"] == "succeeded" else "tu_choi_hoac_loi",
            "outcome_class": (
                "business_error_with_committed_side_effect"
                if cmd["status"] == "committed_hold"
                else ("rolled_back_rejection" if cmd["status"] == "rejected" else "committed_success")
            ),
            "idempotent_replay": True,
            "recovery_source": "already_settled_pg",
            "command_id": str(cmd["id"]),
            "idempotency_key": str(cmd["idempotency_key"]),
            "command_type": cmd_type,
            "status": str(cmd["status"]),
            **co_da_chot,
            "erp_doc_name": cmd["erp_doc_name"],
            "error_code": cmd.get("error_code"),
            "error_message": cmd.get("error_message"),
            "response": resp_saved,
        }

    idem = str(cmd["idempotency_key"])
    canonical_payload = thao_tac_don._dict_tu_json(cmd["canonical_payload"])
    erp = await lay_nguon_erpnext_v2(adapter)

    khang_dinh_khong_giu_pg_tx_qua_http(f"lookup_idempotency({idem})")
    lookup = await erp.lookup_idempotency(idem)

    recovery_source = "lookup_idempotency"
    erp_resp: dict[str, Any] | None = None
    hold_committed_payload: dict[str, Any] | None = None

    if bool(lookup.get("found")) and str(lookup.get("status") or "") == "COMMITTED":
        phan_loai = phan_loai_ket_qua_giao_dich_erp(lookup)
        inner = thao_tac_don._dict_tu_json(lookup.get("response"))
        if phan_loai["outcome_class"] == "business_error_with_committed_side_effect":
            hold_committed_payload = inner
        else:
            erp_resp = inner
    else:
        recovery_source = "same_key_replay"
        khang_dinh_khong_giu_pg_tx_qua_http(f"replay inventory {cmd_type}({idem})")
        try:
            if cmd_type == "stock_receipt":
                erp_resp = await erp.post_stock_entry_atomic(canonical_payload)
            elif cmd_type == "stocktake":
                erp_resp = await erp.reconcile_stock_controlled(canonical_payload)
            elif cmd_type == "release_stock_hold":
                erp_resp = await erp.release_stock_hold_controlled(canonical_payload)
            else:
                raise ValueError(f"command_type kho không hỗ trợ: {cmd_type!r}")
        except LoiStockHoldDaCommitERP as exc_hold:
            hold_committed_payload = dict(exc_hold.du_lieu or {})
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
                    cmd["id"],
                    exc_rej.ma_loi,
                    exc_rej.thong_diep[:1000],
                    exc_rej.du_lieu,
                )
            raise _chuyen_loi_erp_sang_nghiep_vu_kho(exc_rej) from exc_rej

    if cmd_type == "stock_receipt" and erp_resp is not None:
        se_name = str(erp_resp.get("stock_entry") or "")
        async with _giao_dich_pg_ngan() as conn2:
            await conn2.execute(
                """
                UPDATE inventory_commands
                SET status = 'succeeded',
                    erp_doc_type = 'Stock Entry',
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
                cmd["id"],
                se_name or None,
                erp_resp,
            )
            await db.log_event(
                "kho.nhap",
                actor=str(cmd["actor"]),
                ref_id=cmd["id"],
                conn=conn2,
                stock_entry=se_name,
                warehouse=str(cmd["warehouse"]),
                ly_do=str(cmd["reason"]),
                recovery_source=recovery_source,
            )
        return {
            "ok": True,
            "trang_thai_giao_dich": "thanh_cong_xac_thuc",
            "recovery_source": recovery_source,
            "command_id": str(cmd["id"]),
            "command_type": cmd_type,
            "stock_entry": se_name,
            "response": erp_resp,
        }

    if cmd_type == "stocktake":
        return await _hoan_tat_ket_qua_kiem_ke_trong_pg(
            cmd_row=dict(cmd),
            erp_resp=erp_resp,
            hold_committed_payload=hold_committed_payload,
            recovery_source=recovery_source,
        )

    if cmd_type == "release_stock_hold" and erp_resp is not None:
        return await _hoan_tat_ket_qua_mo_khoa_trong_pg(
            cmd_row=dict(cmd),
            erp_resp=erp_resp,
            recovery_source=recovery_source,
        )

    raise LoiNghiepVuThuongMai(500, "UNEXPECTED_INVENTORY_RECONCILE_STATE", "Không xác định được trạng thái đối soát lệnh kho.")
