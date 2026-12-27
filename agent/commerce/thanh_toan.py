"""
Dịch vụ Sổ thanh toán vận hành append-only & Hợp đồng đối soát COD (`WP-CM-08` — Mục 5.5, `DH-12`).

NGUYÊN TẮC BẤT BIẾN TÀI CHÍNH & PHÂN TÁCH TRỤC TRẠNG THÁI
---------------------------------------------------------
1. Bảng `payment_transactions` là sổ giao dịch **append-only** (cưỡng chế bởi cả trigger PostgreSQL
   `payment_transactions_chi_them` trong migration `0080` lẫn tầng dịch vụ: không `UPDATE`, không `DELETE`).
2. `amount_vnd` bắt buộc là số nguyên dương (`StrictInt > 0`); dưới khóa `orders FOR UPDATE`, kiểm tra cứng
   `amount_vnd <= remaining_payable_vnd` (`payable_total_vnd - actual_received_vnd`) để chặn tuyệt đối thu vượt
   tổng khách phải trả hoặc cộng trùng đồng thời.
3. Trạng thái thanh toán (`chua_thanh_toan`, `thanh_toan_mot_phan`, `da_thanh_toan`) luôn dẫn xuất nhất quán từ
   tổng lũy kế `payment_transactions` so với `payable_total_vnd`.
4. Phân tách rạch ròi 4 chỉ số tài chính / COD (hợp đồng bàn giao cho `WP-CM-05`):
   - `payable_total_vnd`: Tổng khách phải trả (`goods_net_total_vnd + shipping_fee_final_vnd`).
   - `actual_received_vnd` (`so_tien_da_thu`): Tổng thực thu đã xác thực trên `payment_transactions`.
   - `cod_yeu_cau_thu_ho_vnd`: Số tiền COD yêu cầu hãng vận chuyển thu hộ.
   - `cod_hang_bao_da_thu_vnd` & `trang_thai_doi_soat_cod`: Số tiền hãng vận chuyển báo đã thu & trạng thái đối soát
     (sự kiện giao thành công `delivered` của vận đơn KHÔNG tự động đánh dấu `da_thanh_toan`).
"""
from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from typing import Any
from uuid import UUID

import asyncpg

from agent import db
from agent.commerce.service import (
    MUI_GIO_VN,
    LoiNghiepVuThuongMai,
    _ep_uuid,
    _giao_dich_pg_ngan,
    _khoa_tu_van_don_trong_tx,
    _kiem_pham_vi_don_hien_hanh,
    _kiem_quyen_nhan_vien,
    _ten_nguoi_thuc_hien,
    _tinh_trang_thai_thanh_toan,
)

PHUONG_THUC_THANH_TOAN_HOP_LE = frozenset(
    {
        "bank_transfer",
        "vietqr",
        "cash",
        "cod_manual",
        "other",
    }
)

NHAN_PHUONG_THUC_THANH_TOAN: dict[str, str] = {
    "bank_transfer": "Chuyển khoản ngân hàng",
    "vietqr": "Chuyển khoản VietQR",
    "cash": "Tiền mặt",
    "cod_manual": "Thu hộ COD (đối soát thủ công)",
    "other": "Phương thức khác",
}

# Hợp đồng kỹ thuật bàn giao rõ cho WP-CM-05 (Vận chuyển & Đối soát COD)
HOP_DONG_DOI_SOAT_COD_WP_CM_05: dict[str, Any] = {
    "delivery_webhook_rule": (
        "Sự kiện webhook vận chuyển 'delivered' chỉ cập nhật trục vận chuyển và (nếu có COD) "
        "cập nhật orders.cod_hang_bao_da_thu_vnd + orders.trang_thai_doi_soat_cod = 'hang_bao_da_thu_cho_doi_soat'; "
        "TUYỆT ĐỐI KHÔNG tự ghi payment_transactions và KHÔNG tự chuyển trang_thai_thanh_toan = 'da_thanh_toan'."
    ),
    "cod_settlement_rule": (
        "Chỉ khi đối soát phiên trả tiền COD xác thực (hoặc nhân viên xác nhận đối soát COD gắn mã vận đơn), "
        "gọi hàm quyết toán với source_type='carrier_cod_reconciled', carrier_waybill_ref duy nhất và idempotency_key."
    ),
    "dedup_scope_and_limitations": (
        "1) idx_payment_tx_unique_carrier_waybill_settlement (UNIQUE order_id, carrier_waybill_ref WHERE carrier_waybill_ref IS NOT NULL) "
        "chặn trùng lặp giữa webhook và polling của cùng vận đơn, và giữa thủ công có gắn carrier_waybill_ref với luồng tự động. "
        "2) Trần payable_total_vnd dưới khóa orders FOR UPDATE chặn tổng thực thu vượt tổng phải trả (bảo vệ 100% đơn thuần COD 1 khoản). "
        "3) GIỚI HẠN CẦN LƯU Ý CHO WP-CM-05: các bút toán thủ công không có carrier_waybill_ref (carrier_waybill_ref IS NULL, ví dụ đơn "
        "vừa trả trước một phần vừa thu hộ COD mà phần trả trước chưa thu đủ) KHÔNG thể chống trùng cross-source tuyệt đối chỉ bằng unique index; "
        "WP-CM-05 bắt buộc đối chiếu số tiền quyết toán COD với cod_yeu_cau_thu_ho_vnd và kiểm tra các bút toán cod_manual không gắn mã vận đơn trước khi tự động ghi sổ."
    ),
}


def _kiem_so_tien_nguyen_duong(gia_tri: Any) -> int:
    if isinstance(gia_tri, bool) or gia_tri is None or str(gia_tri).strip() == "":
        raise LoiNghiepVuThuongMai(422, "INVALID_PAYMENT_AMOUNT", "Số tiền thanh toán không hợp lệ.")
    try:
        dec = Decimal(str(gia_tri).strip())
    except InvalidOperation as exc:
        raise LoiNghiepVuThuongMai(422, "INVALID_PAYMENT_AMOUNT", f"Số tiền thanh toán không phải số hợp lệ ({gia_tri!r}).") from exc
    if not dec.is_finite() or dec != dec.to_integral_value() or dec <= 0:
        raise LoiNghiepVuThuongMai(
            422,
            "INVALID_PAYMENT_AMOUNT",
            f"Số tiền thanh toán phải là số nguyên dương VND (> 0, nhận {gia_tri!r}).",
        )
    return int(dec)


def _chuan_hoa_paid_at(paid_at: datetime | str | None) -> datetime | None:
    """Chuẩn hóa thời điểm thu tiền theo `Asia/Ho_Chi_Minh`; từ chối mốc thời gian ở tương lai xa."""
    if paid_at is None or (isinstance(paid_at, str) and not paid_at.strip()):
        return None
    if isinstance(paid_at, datetime):
        dt = paid_at if paid_at.tzinfo is not None else paid_at.replace(tzinfo=MUI_GIO_VN)
    elif isinstance(paid_at, str):
        chuoi = paid_at.strip()
        if chuoi.endswith("Z"):
            chuoi = chuoi[:-1] + "+00:00"
        try:
            dt = datetime.fromisoformat(chuoi)
        except ValueError as exc:
            raise LoiNghiepVuThuongMai(
                422,
                "INVALID_PAID_AT",
                f"Thời điểm thanh toán (paid_at) không đúng định dạng ISO-8601 ({paid_at!r}).",
            ) from exc
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=MUI_GIO_VN)
    else:
        raise LoiNghiepVuThuongMai(422, "INVALID_PAID_AT", "Trường paid_at không hợp lệ.")

    now_utc = datetime.now(timezone.utc)
    if dt.astimezone(timezone.utc) > now_utc + timedelta(minutes=5):
        raise LoiNghiepVuThuongMai(
            422,
            "FUTURE_PAID_AT_FORBIDDEN",
            "Thời điểm thanh toán (paid_at) không được nằm ở tương lai.",
        )
    return dt.astimezone(MUI_GIO_VN)


def _dinh_dang_iso_vn(dt: datetime | None) -> str | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(MUI_GIO_VN).isoformat()


def _tong_phai_thu_cua_don(don: Mapping[str, Any]) -> int:
    if don.get("payable_total_vnd") is not None and str(don.get("che_do_giao_dich") or "legacy") == "b1_lean":
        return max(0, int(don["payable_total_vnd"]))
    if don.get("payable_total_vnd") is not None and int(don["payable_total_vnd"] or 0) > 0:
        return int(don["payable_total_vnd"])
    phi_ship_rong = max(0, int(don.get("phi_van_chuyen") or 0) - int(don.get("shipping_fee_discount_vnd") or 0))
    return max(0, int(don.get("tong_tien") or 0) + phi_ship_rong)


def tom_tat_tai_chinh_va_cod_don(don: Mapping[str, Any], *, actual_received_vnd: int | None = None) -> dict[str, Any]:
    """Chuẩn hóa 4 chỉ số tài chính & COD tách biệt cho chi tiết đơn và màn thanh toán (`Mục 5.5`)."""
    payable = _tong_phai_thu_cua_don(don)
    da_thu = int(don.get("so_tien_da_thu") or 0) if actual_received_vnd is None else int(actual_received_vnd)
    con_phai_thu = max(0, payable - da_thu)
    cod_yeu_cau = (
        int(don["cod_yeu_cau_thu_ho_vnd"])
        if don.get("cod_yeu_cau_thu_ho_vnd") is not None
        else con_phai_thu
    )
    cod_hang_bao = int(don.get("cod_hang_bao_da_thu_vnd") or 0)
    tt_doi_soat_cod = str(don.get("trang_thai_doi_soat_cod") or "khong_ap_dung")
    if tt_doi_soat_cod == "khong_ap_dung" and cod_yeu_cau > 0 and don.get("ma_van_don"):
        tt_doi_soat_cod = "chua_thu_ho"

    return {
        "goods_subtotal_vnd": int(don.get("goods_subtotal_vnd") or don.get("tong_tien") or 0),
        "promo_discount_vnd": int(don.get("promo_discount_vnd") or 0),
        "goods_net_total_vnd": int(don.get("goods_net_total_vnd") or don.get("tong_tien") or 0),
        "shipping_fee_vnd": int(don.get("phi_van_chuyen") or 0),
        "shipping_discount_vnd": int(don.get("shipping_fee_discount_vnd") or 0),
        "shipping_fee_final_vnd": max(
            0, int(don.get("phi_van_chuyen") or 0) - int(don.get("shipping_fee_discount_vnd") or 0)
        ),
        "payable_total_vnd": payable,
        "actual_received_vnd": da_thu,
        "remaining_payable_vnd": con_phai_thu,
        "so_tien_can_hoan_vnd": int(don.get("so_tien_can_hoan_vnd") or 0),
        "cod_yeu_cau_thu_ho_vnd": cod_yeu_cau,
        "cod_hang_bao_da_thu_vnd": cod_hang_bao,
        "trang_thai_doi_soat_cod": tt_doi_soat_cod,
        "trang_thai_thanh_toan": str(don.get("trang_thai_thanh_toan") or _tinh_trang_thai_thanh_toan(da_thu, payable)),
        "trang_thai_hoan_tien": str(don.get("trang_thai_hoan_tien") or "khong_can"),
    }


async def ghi_nhan_thanh_toan_don_hang(
    *,
    order_id: UUID | str,
    amount_vnd: int,
    payment_method: str = "bank_transfer",
    idempotency_key: str,
    reference_code: str | None = None,
    carrier_waybill_ref: str | None = None,
    note: str | None = None,
    paid_at: datetime | str | None = None,
    nguoi_thuc_hien: Mapping[str, Any] | None = None,
    caller_type: str = "staff",
) -> dict[str, Any]:
    """Ghi nhận bút toán thanh toán vận hành thủ công append-only (`DH-12`, `Mục 5.5`)."""
    oid = _ep_uuid(order_id, ten_truong="order_id")
    if caller_type == "ai_tool":
        await db.log_event(
            "commerce.security.blocked",
            actor="agent",
            ref_id=oid,
            ly_do="AI cố gọi ghi_nhan_thanh_toan_don_hang (chỉ nhân viên được ghi nhận thanh toán)",
        )
        raise LoiNghiepVuThuongMai(
            403,
            "STAFF_ONLY_PAYMENT_RECORDING",
            "AI không được phép ghi nhận giao dịch thanh toán (DH-12 / DH-28).",
        )
    if caller_type != "staff":
        raise LoiNghiepVuThuongMai(
            403,
            "STAFF_ONLY_PAYMENT_RECORDING",
            "Chỉ nhân viên có quyền mới được ghi nhận thanh toán thủ công (DH-12).",
        )
    uid = _kiem_quyen_nhan_vien(nguoi_thuc_hien, ("don.sua",), hanh_dong_mo_ta="ghi nhận thanh toán đơn hàng")

    idem = (idempotency_key or "").strip()
    if not idem:
        raise LoiNghiepVuThuongMai(422, "MISSING_IDEMPOTENCY_KEY", "Thiếu idempotency_key khi ghi nhận thanh toán.")

    so_tien = _kiem_so_tien_nguyen_duong(amount_vnd)
    pt = (payment_method or "").strip().lower()
    if pt not in PHUONG_THUC_THANH_TOAN_HOP_LE:
        raise LoiNghiepVuThuongMai(422, "INVALID_PAYMENT_METHOD", f"Phương thức thanh toán không hợp lệ: {pt!r}")

    moc_thu = _chuan_hoa_paid_at(paid_at)
    ma_tham_chieu = (reference_code or "").strip()[:120] or None
    wb_tham_chieu_in = (carrier_waybill_ref or "").strip()[:120] or None
    ghi_chu_sach = (note or "").strip()[:500] or None
    actor_name = _ten_nguoi_thuc_hien(nguoi_thuc_hien, caller_type="staff")

    async with _giao_dich_pg_ngan() as conn:
        await _khoa_tu_van_don_trong_tx(conn, oid)
        don = await _kiem_pham_vi_don_hien_hanh(conn, oid, caller_type="staff", nguoi=nguoi_thuc_hien, khoa_dong=True)

        existing_tx = await conn.fetchrow(
            "SELECT * FROM payment_transactions WHERE idempotency_key = $1",
            idem,
        )
        if existing_tx is not None:
            if (
                existing_tx["order_id"] != oid
                or int(existing_tx["amount_vnd"]) != so_tien
                or str(existing_tx["payment_method"]) != pt
            ):
                raise LoiNghiepVuThuongMai(
                    409,
                    "IDEMPOTENCY_PAYLOAD_MISMATCH",
                    f"Idempotency key thanh toán '{idem}' đã được sử dụng cho giao dịch khác.",
                )
            payable_rp = _tong_phai_thu_cua_don(don)
            da_thu_rp = int(don.get("so_tien_da_thu") or 0)
            return {
                "ok": True,
                "idempotent_replay": True,
                "payment_transaction_id": str(existing_tx["id"]),
                "order_id": str(oid),
                "ma_don": str(don["ma_don"]),
                "amount_vnd": int(existing_tx["amount_vnd"]),
                "payment_method": str(existing_tx["payment_method"]),
                "paid_at": _dinh_dang_iso_vn(existing_tx["paid_at"]),
                "so_tien_da_thu": da_thu_rp,
                "payable_total_vnd": payable_rp,
                "remaining_payable_vnd": max(0, payable_rp - da_thu_rp),
                "cod_con_lai_vnd": max(0, payable_rp - da_thu_rp),
                "trang_thai_thanh_toan": str(don["trang_thai_thanh_toan"]),
                "trang_thai_thuong_mai": str(don["trang_thai_thuong_mai"]),
                "financial_summary": tom_tat_tai_chinh_va_cod_don(don, actual_received_vnd=da_thu_rp),
            }

        if don.get("trang_thai") == "da_huy" or don.get("trang_thai_thuong_mai") == "da_huy":
            raise LoiNghiepVuThuongMai(
                409,
                "ORDER_ALREADY_CANCELLED",
                "Đơn hàng đã hủy — không được ghi nhận thanh toán mới trên đơn đã hủy.",
            )

        tt_tm = str(don.get("trang_thai_thuong_mai") or "")
        tt_db = str(don.get("trang_thai_dong_bo") or "")
        if str(don.get("che_do_giao_dich") or "legacy") == "b1_lean":
            if tt_tm in {"yeu_cau_dat_hang", "dang_xac_nhan", "tu_choi_nghiep_vu"} or (
                int(don.get("erp_order_revision") or 0) == 0
                and tt_db in {"dang_xu_ly", "chua_ro_ket_qua", "cho_doi_soat"}
            ):
                raise LoiNghiepVuThuongMai(
                    409,
                    "ORDER_NOT_CONFIRMED_FOR_PAYMENT",
                    "Đơn hàng chưa hoàn tất xác nhận trên ERPNext (đang chờ duyệt hoặc chờ đối soát); "
                    "chưa ghi nhận thanh toán để tránh thu tiền đơn chưa chốt.",
                )

        da_thu_hien_tai = int(
            await conn.fetchval(
                "SELECT COALESCE(SUM(amount_vnd), 0) FROM payment_transactions WHERE order_id = $1",
                oid,
            )
            or 0
        )
        payable = _tong_phai_thu_cua_don(don)
        con_phai_thu = max(0, payable - da_thu_hien_tai)

        if con_phai_thu <= 0:
            raise LoiNghiepVuThuongMai(
                409,
                "ORDER_ALREADY_FULLY_PAID",
                f"Đơn hàng {don['ma_don']} đã thu đủ {payable:,}đ; không thể ghi nhận thêm thanh toán.",
                chi_tiet={
                    "payable_total_vnd": payable,
                    "already_received_vnd": da_thu_hien_tai,
                    "remaining_payable_vnd": 0,
                },
            )
        if so_tien > con_phai_thu:
            raise LoiNghiepVuThuongMai(
                422,
                "PAYMENT_EXCEEDS_REMAINING_PAYABLE",
                f"Số tiền ghi nhận ({so_tien:,}đ) vượt quá số tiền còn phải thu ({con_phai_thu:,}đ / tổng {payable:,}đ).",
                chi_tiet={
                    "payable_total_vnd": payable,
                    "already_received_vnd": da_thu_hien_tai,
                    "remaining_payable_vnd": con_phai_thu,
                    "attempted_amount_vnd": so_tien,
                },
            )

        wb_hieu_luc = wb_tham_chieu_in
        if wb_hieu_luc is None and pt == "cod_manual":
            ma_vd_don = str(don.get("ma_van_don") or "").strip()
            tt_vc_don = str(don.get("trang_thai_van_chuyen") or "")
            if ma_vd_don and tt_vc_don != "da_huy_van_don":
                wb_hieu_luc = ma_vd_don[:120]

        try:
            tx_row = await conn.fetchrow(
                """
                INSERT INTO payment_transactions (
                    order_id, idempotency_key, amount_vnd, payment_method,
                    source_type, carrier_waybill_ref, reference_code, note, recorded_by, recorded_by_user_id,
                    paid_at
                ) VALUES (
                    $1, $2, $3, $4,
                    'manual_staff', $5, $6, $7, $8, (SELECT id FROM nguoi_dung WHERE id = $9),
                    COALESCE($10::timestamptz, now())
                )
                RETURNING *
                """,
                oid,
                idem,
                so_tien,
                pt,
                wb_hieu_luc,
                ma_tham_chieu,
                ghi_chu_sach,
                actor_name,
                uid,
                moc_thu,
            )
        except asyncpg.UniqueViolationError as exc_uq:
            cname = getattr(exc_uq, "constraint_name", "") or ""
            if "carrier_waybill" in cname or wb_hieu_luc is not None:
                raise LoiNghiepVuThuongMai(
                    409,
                    "COD_WAYBILL_ALREADY_SETTLED",
                    f"Vận đơn '{wb_hieu_luc}' của đơn {don['ma_don']} đã được ghi nhận quyết toán COD trước đó.",
                    chi_tiet={"order_id": str(oid), "carrier_waybill_ref": wb_hieu_luc},
                ) from exc_uq
            raise

        tong_but_toan = da_thu_hien_tai + so_tien
        tt_tt_moi = _tinh_trang_thai_thanh_toan(tong_but_toan, payable)
        cod_con_lai = max(0, payable - tong_but_toan)
        chua_co_van_don = not bool(str(don.get("ma_van_don") or "").strip())

        don_sau = await conn.fetchrow(
            """
            UPDATE orders
            SET so_tien_da_thu = $2,
                da_thu_luc = $3,
                da_thu_boi = (SELECT id FROM nguoi_dung WHERE id = $4),
                trang_thai_thanh_toan = $5,
                cod_yeu_cau_thu_ho_vnd = CASE
                    WHEN $6::bool THEN $7
                    ELSE COALESCE(cod_yeu_cau_thu_ho_vnd, $7)
                END,
                updated_at = now()
            WHERE id = $1
            RETURNING *
            """,
            oid,
            tong_but_toan,
            tx_row["paid_at"],
            uid,
            tt_tt_moi,
            chua_co_van_don,
            cod_con_lai,
        )

        await db.log_event(
            "commerce.payment.recorded",
            actor=actor_name,
            ref_id=oid,
            conn=conn,
            ma_don=don["ma_don"],
            payment_transaction_id=str(tx_row["id"]),
            amount_vnd=so_tien,
            so_tien_da_thu=tong_but_toan,
            payable_total_vnd=payable,
            remaining_payable_vnd=cod_con_lai,
            payment_method=pt,
            reference_code=ma_tham_chieu,
            paid_at=_dinh_dang_iso_vn(tx_row["paid_at"]),
            trang_thai_thanh_toan=tt_tt_moi,
        )

    return {
        "ok": True,
        "idempotent_replay": False,
        "payment_transaction_id": str(tx_row["id"]),
        "order_id": str(oid),
        "ma_don": str(don_sau["ma_don"]),
        "amount_vnd": so_tien,
        "payment_method": pt,
        "paid_at": _dinh_dang_iso_vn(tx_row["paid_at"]),
        "so_tien_da_thu": int(don_sau["so_tien_da_thu"]),
        "payable_total_vnd": payable,
        "remaining_payable_vnd": cod_con_lai,
        "cod_con_lai_vnd": cod_con_lai,
        "trang_thai_thanh_toan": str(don_sau["trang_thai_thanh_toan"]),
        "trang_thai_thuong_mai": str(don_sau["trang_thai_thuong_mai"]),
        "financial_summary": tom_tat_tai_chinh_va_cod_don(don_sau, actual_received_vnd=tong_but_toan),
    }


async def ghi_nhan_thanh_toan_thu_cong(
    *,
    order_id: UUID | str,
    amount_vnd: int,
    payment_method: str = "bank_transfer",
    idempotency_key: str,
    reference_code: str | None = None,
    note: str | None = None,
    paid_at: datetime | str | None = None,
    nguoi_thuc_hien: Mapping[str, Any] | None = None,
    caller_type: str = "staff",
) -> dict[str, Any]:
    """Tên cũ của `DH-12`: uỷ quyền sang Sổ thanh toán vận hành (`WP-CM-08` Mục 5.5)."""
    return await ghi_nhan_thanh_toan_don_hang(
        order_id=order_id,
        amount_vnd=amount_vnd,
        payment_method=payment_method,
        idempotency_key=idempotency_key,
        reference_code=reference_code,
        note=note,
        paid_at=paid_at,
        nguoi_thuc_hien=nguoi_thuc_hien,
        caller_type=caller_type,
    )


async def lay_so_thanh_toan_don(
    order_id: UUID | str,
    *,
    nguoi_thuc_hien: Mapping[str, Any] | None = None,
    caller_type: str = "staff",
    conversation_id: UUID | str | None = None,
) -> dict[str, Any]:
    """Đọc toàn bộ bút toán `payment_transactions` và 4 chỉ số tài chính / COD tách biệt của đơn (`DH-12`)."""
    oid = _ep_uuid(order_id, ten_truong="order_id")
    conv_uuid = _ep_uuid(conversation_id, ten_truong="conversation_id") if conversation_id else None
    if caller_type == "staff":
        _kiem_quyen_nhan_vien(nguoi_thuc_hien, ("don.doc",), hanh_dong_mo_ta="xem sổ thanh toán đơn hàng")

    async with _giao_dich_pg_ngan() as conn:
        don = await _kiem_pham_vi_don_hien_hanh(
            conn,
            oid,
            caller_type=caller_type,
            nguoi=nguoi_thuc_hien,
            conversation_id_ngu_canh=conv_uuid,
        )
        rows = await conn.fetch(
            """
            SELECT id, idempotency_key, amount_vnd, payment_method, source_type,
                   carrier_waybill_ref, reference_code, note, recorded_by, paid_at, created_at
            FROM payment_transactions
            WHERE order_id = $1
            ORDER BY paid_at ASC, created_at ASC
            """,
            oid,
        )

    tong_so_cai = sum(int(r["amount_vnd"]) for r in rows)
    da_thu_hieu_luc = tong_so_cai if rows else int(don.get("so_tien_da_thu") or 0)
    tom_tat = tom_tat_tai_chinh_va_cod_don(don, actual_received_vnd=da_thu_hieu_luc)

    return {
        "ok": True,
        "order_id": str(don["id"]),
        "ma_don": str(don["ma_don"]),
        "summary": tom_tat,
        "transactions": [
            {
                "id": str(r["id"]),
                "idempotency_key": str(r["idempotency_key"]),
                "amount_vnd": int(r["amount_vnd"]),
                "payment_method": str(r["payment_method"]),
                "payment_method_label": NHAN_PHUONG_THUC_THANH_TOAN.get(
                    str(r["payment_method"]), str(r["payment_method"])
                ),
                "source_type": str(r["source_type"] or "manual_staff"),
                "carrier_waybill_ref": r["carrier_waybill_ref"],
                "reference_code": r["reference_code"],
                "note": r["note"],
                "recorded_by": str(r["recorded_by"]),
                "paid_at": _dinh_dang_iso_vn(r["paid_at"]),
                "created_at": _dinh_dang_iso_vn(r["created_at"]),
            }
            for r in rows
        ],
        "cod_handoff_contract": HOP_DONG_DOI_SOAT_COD_WP_CM_05,
    }


async def cap_nhat_thong_bao_cod_tu_hang_van_chuyen(
    *,
    order_id: UUID | str,
    cod_reported_vnd: int,
    carrier_waybill_ref: str,
    actor: str = "shipping_webhook",
) -> dict[str, Any]:
    """Hàm bàn giao cho `WP-CM-05`: ghi nhận hãng vận chuyển báo đã thu COD mà KHÔNG tự đánh dấu `da_thanh_toan`."""
    oid = _ep_uuid(order_id, ten_truong="order_id")
    if isinstance(cod_reported_vnd, bool) or int(cod_reported_vnd) < 0:
        raise LoiNghiepVuThuongMai(422, "INVALID_COD_REPORTED_AMOUNT", "Số tiền COD hãng báo không được âm.")
    so_bao = int(cod_reported_vnd)
    wb_ref = (carrier_waybill_ref or "").strip()
    if not wb_ref:
        raise LoiNghiepVuThuongMai(422, "MISSING_CARRIER_WAYBILL_REF", "Thiếu mã vận đơn khi ghi nhận COD hãng báo.")

    async with _giao_dich_pg_ngan() as conn:
        await _khoa_tu_van_don_trong_tx(conn, oid)
        don = await conn.fetchrow("SELECT * FROM orders WHERE id = $1 FOR UPDATE", oid)
        if don is None:
            raise LoiNghiepVuThuongMai(404, "ORDER_NOT_FOUND", "Không tìm thấy đơn hàng.")

        tt_moi = (
            "da_doi_soat"
            if str(don.get("trang_thai_doi_soat_cod") or "") == "da_doi_soat"
            else ("hang_bao_da_thu_cho_doi_soat" if so_bao > 0 else "khong_ap_dung")
        )
        don_sau = await conn.fetchrow(
            """
            UPDATE orders
            SET cod_hang_bao_da_thu_vnd = $2,
                trang_thai_doi_soat_cod = $3,
                updated_at = now()
            WHERE id = $1
            RETURNING *
            """,
            oid,
            so_bao,
            tt_moi,
        )
        await db.log_event(
            "commerce.cod.carrier_reported",
            actor=actor,
            ref_id=oid,
            conn=conn,
            ma_don=don["ma_don"],
            carrier_waybill_ref=wb_ref,
            cod_reported_vnd=so_bao,
            trang_thai_doi_soat_cod=tt_moi,
            trang_thai_thanh_toan=don_sau["trang_thai_thanh_toan"],
        )

    return {
        "ok": True,
        "order_id": str(oid),
        "ma_don": str(don_sau["ma_don"]),
        "payment_auto_marked": False,
        "trang_thai_thanh_toan": str(don_sau["trang_thai_thanh_toan"]),
        "trang_thai_doi_soat_cod": str(don_sau["trang_thai_doi_soat_cod"]),
        "cod_hang_bao_da_thu_vnd": int(don_sau["cod_hang_bao_da_thu_vnd"]),
    }
