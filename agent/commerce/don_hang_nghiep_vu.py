"""
Dịch vụ điều phối nghiệp vụ Đơn hàng thương mại trên Dashboard (`WP-CM-08` — Mục 5.2, 5.3, 5.4).

NGUYÊN TẮC TÁI SỬ DỤNG & BẤT BIẾN (`code-quality.md`, `ADR-KN05.2-001`)
-----------------------------------------------------------------------
1. Tái sử dụng 100% lõi giao dịch đã nghiệm thu tại `agent.commerce.service` và `agent.commerce.reconcile_worker`
   (`tao_bao_gia_song`, `gan_bang_chung_xac_nhan_khach`, `tao_order_request_cho_duyet`, `duyet_va_xac_nhan_don`,
   `sua_don_truoc_ban_giao`, `huy_don_truoc_ban_giao`, `ban_giao_xuat_kho`, `claim_lenh_can_doi_soat`).
2. Cưỡng chế bất biến nhận diện đơn khi sửa đơn (`Mục 5.3`): cấm thay đổi `contact_id`, `conversation_id` hoặc `ma_don`;
   bắt buộc có `amend_reason` tối thiểu 3 ký tự để lưu vào `order_erp_revisions` và nhật ký kiểm toán.
3. Khi sửa đơn chỉ đổi phí vận chuyển (mà người dùng muốn làm gọn qua báo giá sửa đơn mới hoặc trực tiếp trên API),
   đều đi qua `Quote Snapshot` xác thực + `amend_sales_order_atomic` để đồng bộ nhất quán giữa PostgreSQL và `Sales Order` ERPNext.
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any
from uuid import UUID

from agent.commerce.reconcile_worker import claim_lenh_can_doi_soat, thuc_thi_doi_soat_lenh_da_claim
from agent.commerce.service import (
    LoiNghiepVuThuongMai,
    _ep_uuid,
    _giao_dich_pg_ngan,
    _kiem_pham_vi_don_hien_hanh,
    _kiem_quyen_nhan_vien,
    _phan_giai_ngu_canh_hoi_thoai_va_khach,
    _ten_nguoi_thuc_hien,
    ban_giao_xuat_kho,
    duyet_va_xac_nhan_don,
    gan_bang_chung_xac_nhan_khach,
    huy_don_truoc_ban_giao,
    sua_don_truoc_ban_giao,
    tao_bao_gia_song,
    tao_order_request_cho_duyet,
)
from agent.commerce import thao_tac_don
from agent.security import xac_thuc

_TRUONG_DINH_DANH_BAT_BIEN_KHI_SUA = frozenset(
    {
        "contact_id",
        "cskh_contact_id",
        "customer_id",
        "conversation_id",
        "ma_don",
        "cskh_order_id",
    }
)


def _chan_doi_dinh_danh_don_khi_sua(raw_args: Mapping[str, Any] | None) -> None:
    """Chặn cứng nỗ lực đổi khách hàng gốc (`contact_id`), hội thoại gốc (`conversation_id`) hoặc `ma_don` khi sửa đơn (`Mục 5.3`)."""
    if not isinstance(raw_args, Mapping):
        return
    vi_pham = sorted(k for k in _TRUONG_DINH_DANH_BAT_BIEN_KHI_SUA if k in raw_args and raw_args.get(k) is not None)
    if vi_pham:
        raise LoiNghiepVuThuongMai(
            422,
            "IMMUTABLE_ORDER_IDENTITY_FIELD",
            f"Không được phép thay đổi định danh gốc của đơn hàng khi sửa đơn ({', '.join(vi_pham)}). "
            "Nếu chọn nhầm khách hàng, hãy hủy đơn hiện tại và tạo đơn mới cho đúng khách hàng.",
            chi_tiet={"forbidden_fields": vi_pham},
        )


def _kiem_ly_do_sua_don(amend_reason: str) -> str:
    ly_do = (amend_reason or "").strip()
    if len(ly_do) < 3:
        raise LoiNghiepVuThuongMai(
            422,
            "AMEND_REASON_REQUIRED",
            "Bắt buộc nhập lý do sửa đơn tối thiểu 3 ký tự để lưu kiểm toán.",
        )
    return ly_do


async def bao_gia_don_hang_dashboard(
    *,
    items: Sequence[Mapping[str, Any]],
    conversation_id: UUID | str | None = None,
    contact_id: UUID | str | None = None,
    target_order_id: UUID | str | None = None,
    voucher_code: str | None = None,
    shipping_fee_vnd: int | None = None,
    shipping_discount_vnd: int | None = None,
    prepaid_vnd: int | None = None,
    ttl_seconds: int | None = None,
    nguoi_thuc_hien: Mapping[str, Any],
    raw_args: Mapping[str, Any] | None = None,
    adapter: Any = None,
    khach_dia_chi: str | None = None,
) -> dict[str, Any]:
    """Tạo báo giá sống trực tiếp từ ERPNext cho form tạo đơn hoặc sửa đơn (`0` giữ hàng, `0` tiêu thụ voucher).

    `khach_dia_chi` chỉ để máy chủ hỏi lại hãng khi kiểm phí ship người gọi gửi lên
    (`agent/commerce/chot_phi_van_chuyen.py`); báo giá không lưu địa chỉ.
    """
    if target_order_id is not None:
        _kiem_quyen_nhan_vien(nguoi_thuc_hien, ("don.sua",), hanh_dong_mo_ta="báo giá sửa đơn hàng hiện có")
    else:
        _kiem_quyen_nhan_vien(nguoi_thuc_hien, ("don.tao", "don.duyet"), hanh_dong_mo_ta="báo giá tạo đơn hàng mới")

    if target_order_id is not None and contact_id is None and conversation_id is None:
        # Tự động nạp contact_id & conversation_id tin cậy từ đơn đích để nhân viên không phải truyền lại và không lệch khách!
        oid = _ep_uuid(target_order_id, ten_truong="target_order_id")
        async with _giao_dich_pg_ngan() as conn:
            don = await _kiem_pham_vi_don_hien_hanh(
                conn,
                oid,
                caller_type="staff",
                nguoi=nguoi_thuc_hien,
            )
            contact_id = don.get("contact_id")
            conversation_id = don.get("conversation_id")

    return await tao_bao_gia_song(
        items=items,
        conversation_id=conversation_id,
        contact_id=contact_id,
        target_order_id=target_order_id,
        voucher_code=voucher_code,
        shipping_fee_vnd=shipping_fee_vnd,
        shipping_discount_vnd=shipping_discount_vnd,
        prepaid_vnd=prepaid_vnd,
        ttl_seconds=ttl_seconds,
        caller_type="staff",
        nguoi_thuc_hien=nguoi_thuc_hien,
        raw_args=raw_args,
        adapter=adapter,
        khach_dia_chi=khach_dia_chi,
    )


async def xac_nhan_bao_gia_dashboard(
    *,
    quote_token: str,
    confirmation_message_id: UUID | str | None = None,
    manual_confirmation_note: str | None = None,
    conversation_id: UUID | str | None = None,
    nguoi_thuc_hien: Mapping[str, Any],
    raw_args: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Gắn bằng chứng xác nhận báo giá của khách (`messages.id` thật hoặc ghi chú xác nhận thủ công `>= 5` ký tự)."""
    qt = (quote_token or "").strip()
    if qt:
        async with _giao_dich_pg_ngan() as conn:
            snap = await conn.fetchrow("SELECT target_order_id FROM quote_snapshots WHERE quote_token = $1", qt)
            if snap is not None and snap.get("target_order_id") is not None:
                _kiem_quyen_nhan_vien(nguoi_thuc_hien, ("don.sua",), hanh_dong_mo_ta="xác nhận báo giá sửa đơn hàng")
            else:
                # Báo giá đơn hàng mới (`target_order_id IS NULL`) thuộc miền tạo đơn, không mở cho tài khoản chỉ có `don.sua`
                _kiem_quyen_nhan_vien(
                    nguoi_thuc_hien,
                    ("don.tao", "don.duyet"),
                    hanh_dong_mo_ta="xác nhận báo giá tạo đơn hàng mới",
                )
    return await gan_bang_chung_xac_nhan_khach(
        quote_token=quote_token,
        confirmation_message_id=confirmation_message_id,
        staff_manual_note=manual_confirmation_note,
        conversation_id=conversation_id,
        caller_type="staff",
        nguoi_thuc_hien=nguoi_thuc_hien,
        raw_args=raw_args,
    )


async def tao_yeu_cau_dat_hang_dashboard(
    *,
    quote_token: str,
    khach_ten: str,
    khach_sdt: str,
    khach_dia_chi: str,
    ghi_chu: str | None = None,
    conversation_id: UUID | str | None = None,
    idempotency_key: str | None = None,
    nguoi_thuc_hien: Mapping[str, Any],
    raw_args: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Tạo `Order Request` chờ duyệt (`cho_duyet`, `0` giữ hàng `SRE`, `0` trừ lượt voucher)."""
    return await tao_order_request_cho_duyet(
        quote_token=quote_token,
        khach_ten=khach_ten,
        khach_sdt=khach_sdt,
        khach_dia_chi=khach_dia_chi,
        ghi_chu=ghi_chu,
        conversation_id=conversation_id,
        caller_type="staff",
        nguoi_thuc_hien=nguoi_thuc_hien,
        raw_args=raw_args,
    )


async def tao_va_xac_nhan_don_truc_tiep_dashboard(
    *,
    quote_token: str,
    khach_ten: str,
    khach_sdt: str,
    khach_dia_chi: str,
    ghi_chu: str | None = None,
    conversation_id: UUID | str | None = None,
    idempotency_key: str | None = None,
    send_notification: bool = True,
    nguoi_thuc_hien: Mapping[str, Any],
    raw_args: Mapping[str, Any] | None = None,
    adapter: Any = None,
) -> dict[str, Any]:
    """Tạo và xác nhận ngay đơn thương mại từ `Quote Snapshot` đã có bằng chứng xác nhận (`don.tao` / `don.duyet`, `DH-04`, `DH-08`)."""
    _kiem_quyen_nhan_vien(nguoi_thuc_hien, ("don.tao", "don.duyet"), hanh_dong_mo_ta="tạo và xác nhận đơn hàng mới")
    qt = (quote_token or "").strip()
    idem_eff = (idempotency_key or "").strip() or (f"cmd:direct_confirm:{qt}" if qt else "")

    if qt:
        async with _giao_dich_pg_ngan() as conn:
            snap = await conn.fetchrow(
                "SELECT status, consumed_order_id FROM quote_snapshots WHERE quote_token = $1",
                qt,
            )
            if snap is not None and str(snap["status"]) == "order_request_pending":
                if not xac_thuc.duoc_phep(dict(nguoi_thuc_hien), "don.duyet"):
                    raise LoiNghiepVuThuongMai(
                        403,
                        "PERMISSION_DENIED",
                        "Báo giá này đã gắn với đơn hàng đang chờ duyệt; bắt buộc có quyền phê duyệt (don.duyet).",
                        chi_tiet={
                            "required_permission": "don.duyet",
                            "pending_order_id": str(snap["consumed_order_id"]) if snap.get("consumed_order_id") else None,
                        },
                    )
                raise LoiNghiepVuThuongMai(
                    409,
                    "ORDER_REQUEST_REQUIRES_APPROVAL_ENDPOINT",
                    "Báo giá này đã tạo Order Request chờ duyệt; vui lòng phê duyệt qua endpoint /{order_id}/duyet để tránh tạo trùng.",
                    chi_tiet={
                        "order_id": str(snap["consumed_order_id"]) if snap.get("consumed_order_id") else None,
                    },
                )

    return await duyet_va_xac_nhan_don(
        quote_token=quote_token,
        khach_ten=khach_ten,
        khach_sdt=khach_sdt,
        khach_dia_chi=khach_dia_chi,
        ghi_chu=ghi_chu,
        conversation_id=conversation_id,
        idempotency_key=idem_eff,
        send_notification=send_notification,
        caller_type="staff",
        nguoi_thuc_hien=nguoi_thuc_hien,
        raw_args=raw_args,
        adapter=adapter,
    )


async def duyet_don_cho_duyet_dashboard(
    *,
    order_id: UUID | str,
    idempotency_key: str | None = None,
    send_notification: bool = True,
    nguoi_thuc_hien: Mapping[str, Any],
    raw_args: Mapping[str, Any] | None = None,
    adapter: Any = None,
) -> dict[str, Any]:
    """Phê duyệt `Order Request` chờ duyệt sang `Sales Order` giữ hàng `100%` `SRE` (`don.duyet`, `DH-08`)."""
    _kiem_quyen_nhan_vien(nguoi_thuc_hien, ("don.duyet",), hanh_dong_mo_ta="phê duyệt đơn hàng chờ duyệt")
    return await duyet_va_xac_nhan_don(
        order_id=order_id,
        idempotency_key=idempotency_key,
        send_notification=send_notification,
        caller_type="staff",
        nguoi_thuc_hien=nguoi_thuc_hien,
        raw_args=raw_args,
        adapter=adapter,
    )


async def sua_thong_tin_giao_hang_don_dashboard(
    *,
    order_id: UUID | str,
    expected_revision: int,
    receiver_info: Mapping[str, Any],
    amend_reason: str,
    idempotency_key: str | None = None,
    send_notification: bool = True,
    nguoi_thuc_hien: Mapping[str, Any],
    raw_args: Mapping[str, Any] | None = None,
    adapter: Any = None,
) -> dict[str, Any]:
    """Sửa thông tin người nhận / địa chỉ trước bàn giao (Nhánh 1 `shipping_info`), giữ nguyên `SRE` & phí vận chuyển hiện có (`DH-05`)."""
    _chan_doi_dinh_danh_don_khi_sua(raw_args)
    ly_do = _kiem_ly_do_sua_don(amend_reason)
    return await sua_don_truoc_ban_giao(
        order_id=order_id,
        expected_revision=expected_revision,
        mode="shipping_info",
        receiver_info=receiver_info,
        amend_reason=ly_do,
        idempotency_key=idempotency_key,
        send_notification=send_notification,
        caller_type="staff",
        nguoi_thuc_hien=nguoi_thuc_hien,
        raw_args=raw_args,
        adapter=adapter,
    )


async def sua_san_pham_uu_dai_phi_ship_don_dashboard(
    *,
    order_id: UUID | str,
    expected_revision: int,
    quote_token: str,
    amend_reason: str,
    receiver_info: Mapping[str, Any] | None = None,
    force_cancel_amend: bool = False,
    idempotency_key: str | None = None,
    send_notification: bool = True,
    nguoi_thuc_hien: Mapping[str, Any],
    raw_args: Mapping[str, Any] | None = None,
    adapter: Any = None,
) -> dict[str, Any]:
    """Sửa sản phẩm / số lượng / voucher / phí vận chuyển trước bàn giao qua `Quote Snapshot` đã xác nhận (`DH-06`, `DH-07`, `DH-11`)."""
    _chan_doi_dinh_danh_don_khi_sua(raw_args)
    ly_do = _kiem_ly_do_sua_don(amend_reason)
    qt = (quote_token or "").strip()
    if not qt:
        raise LoiNghiepVuThuongMai(422, "QUOTE_TOKEN_REQUIRED_FOR_AMEND", "Bắt buộc truyền quote_token của báo giá sửa đơn đã xác nhận.")

    oid = _ep_uuid(order_id, ten_truong="order_id")
    async with _giao_dich_pg_ngan() as conn:
        snap = await conn.fetchrow(
            "SELECT quote_token, target_order_id FROM quote_snapshots WHERE quote_token = $1",
            qt,
        )
        if snap is None:
            raise LoiNghiepVuThuongMai(404, "QUOTE_NOT_FOUND", f"Không tìm thấy báo giá '{qt}'.")
        if snap["target_order_id"] is not None and UUID(str(snap["target_order_id"])) != oid:
            raise LoiNghiepVuThuongMai(
                409,
                "QUOTE_TARGET_ORDER_MISMATCH",
                "Báo giá này được tạo cho một đơn hàng khác, không khớp đơn đang sửa.",
            )

    return await sua_don_truoc_ban_giao(
        order_id=oid,
        expected_revision=expected_revision,
        mode="items_or_promo",
        quote_token=qt,
        receiver_info=receiver_info,
        amend_reason=ly_do,
        force_cancel_amend=force_cancel_amend,
        idempotency_key=idempotency_key,
        send_notification=send_notification,
        caller_type="staff",
        nguoi_thuc_hien=nguoi_thuc_hien,
        raw_args=raw_args,
        adapter=adapter,
    )


async def huy_don_truoc_ban_giao_dashboard(
    *,
    order_id: UUID | str,
    cancel_reason: str,
    expected_revision: int | None = None,
    idempotency_key: str | None = None,
    send_notification: bool = True,
    nguoi_thuc_hien: Mapping[str, Any],
    raw_args: Mapping[str, Any] | None = None,
    adapter: Any = None,
    shipping_provider: Any = None,
) -> dict[str, Any]:
    """Hủy đơn trước bàn giao (`DH-09`, `DH-10`): hủy vận đơn trước nếu có (`D-1`), giải phóng `SRE` + hoàn lượt voucher."""
    return await huy_don_truoc_ban_giao(
        order_id=order_id,
        cancel_reason=cancel_reason,
        expected_revision=expected_revision,
        idempotency_key=idempotency_key,
        send_notification=send_notification,
        caller_type="staff",
        nguoi_thuc_hien=nguoi_thuc_hien,
        raw_args=raw_args,
        adapter=adapter,
        shipping_provider=shipping_provider,
    )


async def xuat_kho_ban_giao_don_dashboard(
    *,
    order_id: UUID | str,
    expected_revision: int,
    bang_chung_ban_giao: Mapping[str, Any] | None = None,
    idempotency_key: str | None = None,
    send_notification: bool = True,
    nguoi_thuc_hien: Mapping[str, Any],
    raw_args: Mapping[str, Any] | None = None,
    adapter: Any = None,
) -> dict[str, Any]:
    """Xác nhận bàn giao xuất kho `100%` đơn qua `deliver_order_atomic` (`van_chuyen.ban_giao`, hỗ trợ retry sau gỡ `Stock Hold`)."""
    return await ban_giao_xuat_kho(
        order_id=order_id,
        expected_revision=expected_revision,
        bang_chung_ban_giao=bang_chung_ban_giao,
        idempotency_key=idempotency_key,
        send_notification=send_notification,
        caller_type="staff",
        nguoi_thuc_hien=nguoi_thuc_hien,
        raw_args=raw_args,
        adapter=adapter,
    )


def _phan_loai_trang_thai_lenh_cho_ui(status: str) -> dict[str, Any]:
    """Chuẩn hóa cờ trạng thái lệnh cho frontend khôi phục giao dịch (`V07`)."""
    st = str(status or "")
    if st == "succeeded":
        return {
            "outcome_state": "committed",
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
    if st == "manual_required":
        return {
            "outcome_state": "manual_required",
            "tx_committed": False,
            "tx_rolled_back": False,
            "indeterminate": True,
            "allow_same_key_replay": False,
            "allow_new_key": False,
        }
    return {
        "outcome_state": "indeterminate",
        "tx_committed": False,
        "tx_rolled_back": False,
        "indeterminate": True,
        "allow_same_key_replay": True,
        "allow_new_key": False,
    }


def _kiem_quyen_theo_loai_lenh_don(
    *,
    cmd_row: Mapping[str, Any],
    don_row: Mapping[str, Any],
    nguoi_thuc_hien: Mapping[str, Any],
) -> None:
    """Áp đúng quyền RBAC của loại lệnh gốc trước khi cho phép phát lại / đối soát (`V02`)."""
    cmd_type = str(cmd_row["command_type"])
    snap_before = thao_tac_don._dict_tu_json(cmd_row.get("order_snapshot_before"))
    if cmd_type == "confirm_order":
        la_tao_truc_tiep = (
            bool(snap_before.get("created_for_direct_confirm"))
            and str(don_row.get("trang_thai_phe_duyet") or "khong_can") == "khong_can"
        )
        if la_tao_truc_tiep:
            _kiem_quyen_nhan_vien(
                nguoi_thuc_hien,
                ("don.tao", "don.duyet"),
                hanh_dong_mo_ta="đối soát lệnh xác nhận đơn hàng trực tiếp",
            )
        else:
            _kiem_quyen_nhan_vien(
                nguoi_thuc_hien,
                ("don.duyet",),
                hanh_dong_mo_ta="đối soát lệnh phê duyệt đơn hàng chờ duyệt",
            )
    elif cmd_type in ("amend_order", "cancel_order"):
        _kiem_quyen_nhan_vien(
            nguoi_thuc_hien,
            ("don.sua",),
            hanh_dong_mo_ta=f"đối soát lệnh {cmd_type}",
        )
    elif cmd_type == "deliver_order":
        _kiem_quyen_nhan_vien(
            nguoi_thuc_hien,
            ("van_chuyen.ban_giao",),
            hanh_dong_mo_ta="đối soát lệnh bàn giao xuất kho",
        )
    else:
        _kiem_quyen_nhan_vien(
            nguoi_thuc_hien,
            ("don.duyet",),
            hanh_dong_mo_ta="đối soát lệnh giao dịch đơn hàng",
        )


async def tra_cuu_trang_thai_lenh_don_dashboard(
    *,
    idempotency_key: str,
    nguoi_thuc_hien: Mapping[str, Any],
) -> dict[str, Any]:
    """Tra cứu CHỈ ĐỌC trạng thái `commerce_commands` theo `idempotency_key` (`0` gọi ERPNext, `0` replay — `V02`, `V07`)."""
    _kiem_quyen_nhan_vien(nguoi_thuc_hien, ("don.doc",), hanh_dong_mo_ta="xem trạng thái lệnh đơn hàng")
    idem = (idempotency_key or "").strip()
    if not idem:
        raise LoiNghiepVuThuongMai(422, "MISSING_IDEMPOTENCY_KEY", "Thiếu idempotency_key cần tra cứu.")

    async with _giao_dich_pg_ngan() as conn:
        cmd_row = await conn.fetchrow("SELECT * FROM commerce_commands WHERE idempotency_key = $1", idem)
        if cmd_row is None:
            raise LoiNghiepVuThuongMai(404, "COMMERCE_COMMAND_NOT_FOUND", "Không tìm thấy lệnh giao dịch đơn hàng.")
        don_row = await _kiem_pham_vi_don_hien_hanh(
            conn,
            UUID(str(cmd_row["order_id"])),
            caller_type="staff",
            nguoi=nguoi_thuc_hien,
        )

    co = _phan_loai_trang_thai_lenh_cho_ui(str(cmd_row["status"]))
    return {
        "ok": str(cmd_row["status"]) == "succeeded",
        "read_only": True,
        "command_id": str(cmd_row["id"]),
        "idempotency_key": str(cmd_row["idempotency_key"]),
        "command_type": str(cmd_row["command_type"]),
        "status": str(cmd_row["status"]),
        **co,
        "order_id": str(don_row["id"]),
        "ma_don": str(don_row["ma_don"]),
        "erp_ma_don": don_row.get("erp_ma_don") or cmd_row.get("erp_doc_name"),
        "erp_order_revision": int(don_row.get("erp_order_revision") or 0),
        "error_code": cmd_row.get("error_code"),
        "error_message": cmd_row.get("error_message"),
        "reconcile_endpoint": f"/api/don-hang-thuong-mai/{don_row['id']}/doi-soat-lenh",
    }


async def tra_cuu_trang_thai_bao_gia_dashboard(
    *,
    quote_token: str,
    nguoi_thuc_hien: Mapping[str, Any],
) -> dict[str, Any]:
    """Tra cứu CHỈ ĐỌC trạng thái `Quote Snapshot` và đơn/lệnh liên kết để khôi phục sau mất response (`V07`)."""
    _kiem_quyen_nhan_vien(nguoi_thuc_hien, ("don.doc",), hanh_dong_mo_ta="xem trạng thái báo giá đơn hàng")
    qt = (quote_token or "").strip()
    if not qt:
        raise LoiNghiepVuThuongMai(422, "MISSING_QUOTE_TOKEN", "Thiếu quote_token cần tra cứu.")

    async with _giao_dich_pg_ngan() as conn:
        snap = await conn.fetchrow("SELECT * FROM quote_snapshots WHERE quote_token = $1", qt)
        if snap is None:
            raise LoiNghiepVuThuongMai(404, "QUOTE_NOT_FOUND", f"Không tìm thấy báo giá '{qt}'.")

        await _phan_giai_ngu_canh_hoi_thoai_va_khach(
            conn,
            conversation_id=snap.get("conversation_id"),
            contact_id=snap.get("contact_id"),
            caller_type="staff",
            nguoi=nguoi_thuc_hien,
            bo_qua_pham_vi_khach_truc_tiep=(snap.get("conversation_id") is None),
        )
        bay_gio = await conn.fetchval("SELECT now()")
        don_row = None
        if snap.get("consumed_order_id") is not None:
            don_row = await conn.fetchrow("SELECT * FROM orders WHERE id = $1", snap["consumed_order_id"])
        cmd_row = None
        if snap.get("claimed_by_command_id") is not None:
            cmd_row = await conn.fetchrow("SELECT * FROM commerce_commands WHERE id = $1", snap["claimed_by_command_id"])

    active_cmd = None
    if cmd_row is not None:
        active_cmd = {
            "command_id": str(cmd_row["id"]),
            "idempotency_key": str(cmd_row["idempotency_key"]),
            "command_type": str(cmd_row["command_type"]),
            "status": str(cmd_row["status"]),
            **_phan_loai_trang_thai_lenh_cho_ui(str(cmd_row["status"])),
            "erp_doc_name": cmd_row.get("erp_doc_name"),
            "error_code": cmd_row.get("error_code"),
        }

    return {
        "ok": True,
        "read_only": True,
        "quote_token": str(snap["quote_token"]),
        "quote_hash": str(snap["quote_hash"]),
        "status": str(snap["status"]),
        "is_expired": bool(snap["expires_at"] <= bay_gio or snap["status"] == "expired"),
        "expires_at": snap["expires_at"].isoformat(),
        "confirmation_source": snap.get("confirmation_source"),
        "target_order_id": str(snap["target_order_id"]) if snap.get("target_order_id") else None,
        "consumed_order_id": str(don_row["id"]) if don_row else (str(snap["consumed_order_id"]) if snap.get("consumed_order_id") else None),
        "ma_don": str(don_row["ma_don"]) if don_row else None,
        "order_axes": (
            {
                "phe_duyet": don_row.get("trang_thai_phe_duyet"),
                "thuong_mai": don_row.get("trang_thai_thuong_mai"),
                "giu_hang": don_row.get("trang_thai_giu_hang"),
                "dong_bo": don_row.get("trang_thai_dong_bo"),
            }
            if don_row
            else None
        ),
        "active_command": active_cmd,
    }


async def doi_soat_lenh_don_hang_dashboard(
    *,
    order_id: UUID | str,
    command_id: UUID | str | None = None,
    nguoi_thuc_hien: Mapping[str, Any],
    adapter: Any = None,
) -> dict[str, Any]:
    """Kích hoạt đối soát an toàn cho lệnh `commerce_commands` đang `unknown_timeout`/`pending_reconcile` của đơn (`DA-04`, `V02`)."""
    oid = _ep_uuid(order_id, ten_truong="order_id")
    actor_name = _ten_nguoi_thuc_hien(nguoi_thuc_hien, caller_type="staff")

    async with _giao_dich_pg_ngan() as conn:
        don_row = await _kiem_pham_vi_don_hien_hanh(conn, oid, caller_type="staff", nguoi=nguoi_thuc_hien)
        if command_id is not None:
            cid = _ep_uuid(command_id, ten_truong="command_id")
            cmd_row = await conn.fetchrow(
                "SELECT * FROM commerce_commands WHERE id = $1 AND order_id = $2",
                cid,
                oid,
            )
        else:
            cmd_row = await conn.fetchrow(
                """
                SELECT * FROM commerce_commands
                WHERE order_id = $1
                  AND status IN ('dispatched', 'in_flight', 'unknown_timeout', 'pending_reconcile')
                ORDER BY created_at DESC
                LIMIT 1
                """,
                oid,
            )
        if cmd_row is None:
            raise LoiNghiepVuThuongMai(
                404,
                "NO_RECONCILABLE_COMMAND",
                "Không tìm thấy lệnh giao dịch nào của đơn đang cần đối soát.",
            )

        # Kiểm cứng quyền theo đúng loại lệnh gốc TRƯỚC KHI chạm lease hay gọi ERPNext!
        _kiem_quyen_theo_loai_lenh_don(
            cmd_row=cmd_row,
            don_row=don_row,
            nguoi_thuc_hien=nguoi_thuc_hien,
        )

        if cmd_row["status"] in {"succeeded", "rejected", "manual_required"}:
            return {
                "ok": cmd_row["status"] == "succeeded",
                "outcome": "already_terminal",
                "command_id": str(cmd_row["id"]),
                "command_type": str(cmd_row["command_type"]),
                "status": str(cmd_row["status"]),
                **_phan_loai_trang_thai_lenh_cho_ui(str(cmd_row["status"])),
                "erp_doc_name": cmd_row["erp_doc_name"],
            }
        # Cho phép nhân viên bấm đối soát ngay cả khi next_retry_at chưa tới, NHƯNG vẫn tôn trọng lease đang chạy!
        await conn.execute(
            """
            UPDATE commerce_commands
            SET next_retry_at = now()
            WHERE id = $1 AND (lease_expires_at IS NULL OR lease_expires_at <= now())
            """,
            cmd_row["id"],
        )
        target_cid = cmd_row["id"]

    claimed = await claim_lenh_can_doi_soat(
        worker_id=f"manual:{actor_name}",
        limit=1,
        only_command_id=target_cid,
    )
    if not claimed:
        raise LoiNghiepVuThuongMai(
            409,
            "COMMAND_RECONCILE_IN_PROGRESS",
            "Lệnh giao dịch này đang được một worker khác nắm lease đối soát; vui lòng đợi giây lát.",
        )

    kq = await thuc_thi_doi_soat_lenh_da_claim(
        claimed[0],
        worker_id=f"manual:{actor_name}",
        adapter=adapter,
    )
    return {
        "ok": kq.get("status") == "succeeded",
        **kq,
    }
