"""
Dịch vụ truy vấn Danh sách đơn hàng 8 trục, 4 thẻ KPI và Chi tiết đơn hàng thương mại (`WP-CM-08` — Mục 5.1, `DH-01..03`).

NGUYÊN TẮC BẤT BIẾN
-------------------
1. Tôn trọng tuyệt đối phân quyền phạm vi kênh `account_memberships` (`hoi_thoai.xem_tat_ca` / `khach.xem_tat_ca`),
   loại trừ hoàn toàn kênh `phong_thu` và hội thoại nhóm (`core-architecture.md`).
2. Hiển thị tường minh mô hình 8 trục trạng thái độc lập (`phe_duyet`, `thuong_mai`, `giu_hang`, `van_chuyen`,
   `thanh_toan`, `doi_tra`, `hoan_tien`, `dong_bo`).
3. Quy tắc 4 thẻ KPI trên toàn tập dữ liệu trong phạm vi kênh:
   - `tong_don`: Tổng đơn hàng hợp lệ trong phạm vi kênh.
   - `cho_duyet`: Đơn yêu cầu đặt hàng đang chờ nhân viên phê duyệt (`trang_thai_phe_duyet = 'cho_duyet'`).
   - `da_chot`: Đơn đã xác nhận thương mại VÀ đồng bộ ổn định — TUYỆT ĐỐI KHÔNG đếm các đơn đang ở trạng thái
     `chua_ro_ket_qua`, `cho_doi_soat`, `can_xu_ly_thu_cong` hoặc có `commerce_commands` đang `unknown_timeout`/`pending_reconcile`.
   - `can_xu_ly`: Đơn chờ duyệt, chờ đối soát / chưa rõ kết quả, lỗi đồng bộ / cần xử lý thủ công, cần hoàn tiền,
     hoặc có yêu cầu hủy / đổi trả / sự cố giao hàng đang mở.
4. Mọi mốc thời gian trả về và khoảng ngày lọc đều chuẩn hóa theo múi giờ `Asia/Ho_Chi_Minh`.
"""
from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import UUID

from agent.channels.base import THREAD_NHOM, TIEN_TO_NHOM
from agent.commerce.kho_bien_dong import _kiem_ngay_iso_tuy_chon
from agent.commerce.kho_chung import _chuan_tap_chuoi
from agent.commerce.service import (
    MUI_GIO_VN,
    LoiNghiepVuThuongMai,
    _ep_uuid,
    _giao_dich_pg_ngan,
    _kiem_pham_vi_don_hien_hanh,
    _kiem_quyen_nhan_vien,
    nguoi_co_quyen_xem_tat_ca_don,
    sql_dieu_kien_pham_vi_don,
)
from agent.commerce.thanh_toan import _dinh_dang_iso_vn, lay_so_thanh_toan_don, tom_tat_tai_chinh_va_cod_don
from agent.audit import nhat_ky_nhan
from agent.commerce import thao_tac_don
from agent.customers import khach_hang_360
from agent.security import pham_vi, xac_thuc
from agent.omnichannel.inbox.lien_he_nhom import sql_khong_phai_nhom
from agent.core.nen_tang import (
    ADAPTER_CU,
    TEN_NEN_TANG,
    THU_TU_NEN_TANG,
    chuan_hoa_nen_tang,
    sql_khong_phai_don_phong_thu,
    sql_nen_tang_tin_cay,
)

_SQL_NEN_TANG_DON = sql_nen_tang_tin_cay(
    "cv_ord.nen_tang", "cv_acc.channel", "cv_ord.channel", "o.channel"
)

# Điều kiện SQL cho lệnh thương mại của đơn đang chưa rõ kết quả / chờ đối soát / cần xử lý thủ công
_SQL_CO_LENH_DANG_TREO_HOAC_LOI = """
EXISTS (
    SELECT 1 FROM commerce_commands cc_u
    WHERE cc_u.order_id = o.id
      AND cc_u.status IN ('unknown_timeout', 'pending_reconcile', 'manual_required')
)
"""

# Đơn ĐÃ CHỐT ổn định: đã xác nhận thương mại (hoặc đơn legacy đã chốt), KHÔNG nằm trong nhóm chờ đối soát / chưa rõ kết quả!
_SQL_DON_DA_CHOT_ON_DINH = f"""
(
    (
        (o.che_do_giao_dich = 'b1_lean' AND o.trang_thai_thuong_mai IN ('da_xac_nhan', 'dang_sua', 'da_ban_giao'))
        OR (COALESCE(o.che_do_giao_dich, 'legacy') <> 'b1_lean' AND o.trang_thai IN ('da_chot', 'da_giao'))
    )
    AND o.trang_thai <> 'da_huy'
    AND o.trang_thai_thuong_mai <> 'da_huy'
    AND o.trang_thai_dong_bo NOT IN ('chua_ro_ket_qua', 'cho_doi_soat', 'can_xu_ly_thu_cong', 'loi_nghiep_vu')
    AND NOT ({_SQL_CO_LENH_DANG_TREO_HOAC_LOI})
)
"""

_SQL_DON_CHO_DUYET = "(o.trang_thai_phe_duyet = 'cho_duyet' OR o.trang_thai = 'cho_duyet')"

_SQL_DON_DA_GIAO = (
    "(o.trang_thai_van_chuyen = 'giao_thanh_cong' OR o.trang_thai = 'da_giao')"
    " AND o.trang_thai <> 'da_huy'"
    " AND o.trang_thai_thuong_mai <> 'da_huy'"
)

_SQL_DON_CAN_XU_LY = f"""
(
    {_SQL_DON_CHO_DUYET}
    OR o.trang_thai = 'cho_dong_bo'
    OR o.trang_thai_dong_bo IN ('chua_ro_ket_qua', 'cho_doi_soat', 'can_xu_ly_thu_cong', 'loi_nghiep_vu')
    OR ({_SQL_CO_LENH_DANG_TREO_HOAC_LOI})
    OR o.trang_thai_hoan_tien = 'can_hoan_tien'
    OR (o.yeu_cau_huy_luc IS NOT NULL AND o.trang_thai NOT IN ('da_huy', 'da_giao') AND o.trang_thai_thuong_mai <> 'da_huy')
    OR (o.yeu_cau_doi_tra_luc IS NOT NULL AND o.trang_thai <> 'da_huy' AND o.trang_thai_thuong_mai <> 'da_huy')
    OR r.trang_thai IN ('sending', 'unknown_timeout', 'reconciling', 'manual_required')
    OR o.trang_thai_van_chuyen IN ('giao_that_bai', 'dang_hoan')
    OR o.trang_thai_giao_hang IN ('delivery_failed', 'returning')
)
"""


def _pham_vi_nguoi_xem_don(nguoi: Mapping[str, Any]) -> tuple[bool, UUID]:
    uid = _ep_uuid(nguoi["id"], ten_truong="nguoi_id")
    return nguoi_co_quyen_xem_tat_ca_don(nguoi), uid


async def _doc_muc_tam_nhin_khach(conn: Any) -> str:
    muc_dong = await conn.fetchrow("SELECT gia_tri FROM cau_hinh_agent WHERE khoa = $1", pham_vi.KHOA_CAU_HINH)
    muc_raw = muc_dong["gia_tri"] if muc_dong else pham_vi.MUC_MAC_DINH
    if isinstance(muc_raw, str) and muc_raw.startswith('"'):
        try:
            muc_raw = json.loads(muc_raw)
        except ValueError:
            return pham_vi.MUC_MAC_DINH
    return muc_raw if muc_raw in pham_vi.MUC_TAM_NHIN else pham_vi.MUC_MAC_DINH


def _quyen_c360_tren_don(
    *,
    nguoi: Mapping[str, Any] | None,
    uid: UUID | None,
    muc_kh: str,
    owner_user_id: Any,
    in_channel: bool,
    is_channel_mgr: bool,
) -> tuple[bool, bool]:
    """Trả `(duoc_xem_ho_so_c360, duoc_xem_pii_c360)` theo đúng quy tắc Customer 360 (`F-02`).

    Quyền xem đơn trực tiếp dùng chung (`don.doc`) KHÔNG mặc nhiên mở quyền xem hồ sơ hay PII Customer 360.
    """
    nd = dict(nguoi or {})
    xem_tat_ca_kh = xac_thuc.duoc_phep(nd, "khach.xem_tat_ca")
    if xem_tat_ca_kh:
        return True, True
    if not xac_thuc.duoc_phep(nd, "khach.doc") or not in_channel:
        return False, False
    if muc_kh == "an" and owner_user_id is not None and (uid is None or str(owner_user_id) != str(uid)):
        return False, False
    xem_nd = pham_vi.duoc_xem_noi_dung(nd, {"owner_user_id": owner_user_id}, muc=muc_kh)
    if not xem_nd:
        return False, False
    return True, bool(is_channel_mgr)


def _moc_dau_ngay_vn_sang_utc(ngay_iso: str) -> datetime:
    dt_vn = datetime.strptime(ngay_iso, "%Y-%m-%d").replace(tzinfo=MUI_GIO_VN)
    return dt_vn.astimezone(timezone.utc)


def _chuan_hoa_dong_san_pham_don(
    raw_items: Any,
    order_items_rows: Sequence[Mapping[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    if order_items_rows:
        return [
            {
                "line_no": int(r["line_no"]),
                "item_code": str(r["item_code"]),
                "item_name": str(r.get("item_name") or r["item_code"]),
                "warehouse": str(r["warehouse"]),
                "qty": int(round(float(r["qty"]))),
                "price_list_rate_vnd": int(r["price_list_rate_vnd"]),
                "gross_line_total_vnd": int(round(float(r["qty"]))) * int(r["price_list_rate_vnd"]),
                "line_promo_discount_vnd": int(r["line_promo_discount_vnd"]),
                "allocated_order_discount_vnd": int(r["allocated_order_discount_vnd"]),
                "line_discount_vnd": int(r["line_promo_discount_vnd"]) + int(r["allocated_order_discount_vnd"]),
                "net_line_total_vnd": int(r["net_line_total_vnd"]),
            }
            for r in order_items_rows
        ]

    ds = thao_tac_don._items_tu_json(raw_items)
    out: list[dict[str, Any]] = []
    for idx, it in enumerate(ds, start=1):
        ma = str(it.get("item_code") or it.get("ma") or "")
        sl = int(it.get("qty") or it.get("so_luong") or 0)
        don_gia = int(it.get("price_list_rate_vnd") or it.get("don_gia") or 0)
        gross = int(it.get("gross_vnd") or (don_gia * sl))
        giam_dong = int(it.get("line_discount_vnd") or it.get("giam_gia_dong") or 0)
        net = int(it.get("net_line_total_vnd") or it.get("thanh_tien") or max(0, gross - giam_dong))
        out.append(
            {
                "line_no": idx,
                "item_code": ma,
                "item_name": str(it.get("item_name") or it.get("ten") or ma),
                "warehouse": str(it.get("warehouse") or ""),
                "qty": sl,
                "price_list_rate_vnd": don_gia,
                "gross_line_total_vnd": gross,
                "line_promo_discount_vnd": int(it.get("line_promo_discount_vnd") or 0),
                "allocated_order_discount_vnd": int(it.get("allocated_order_discount_vnd") or 0),
                "line_discount_vnd": giam_dong,
                "net_line_total_vnd": net,
                # Khuyến mãi của shop: lý do đơn giá thấp hơn niêm yết.
                **{k: it[k] for k in ("gia_goc", "giam_phan_tram", "khuyen_mai") if k in it},
            }
        )
    return out


def _dinh_dang_don_danh_sach(
    r: Mapping[str, Any],
    *,
    nguoi: Mapping[str, Any] | None = None,
    uid: UUID | None = None,
    muc_kh: str = pham_vi.MUC_MAC_DINH,
) -> dict[str, Any]:
    tai_chinh = tom_tat_tai_chinh_va_cod_don(r)
    duoc_xem_c360, duoc_xem_pii_c360 = _quyen_c360_tren_don(
        nguoi=nguoi,
        uid=uid,
        muc_kh=muc_kh,
        owner_user_id=r.get("c360_owner_user_id"),
        in_channel=bool(r.get("c360_in_channel")),
        is_channel_mgr=bool(r.get("c360_is_mgr")),
    )
    sdt_c360 = (
        r.get("c360_phone")
        if duoc_xem_pii_c360
        else (khach_hang_360.mask_phone(r.get("c360_phone")) if duoc_xem_c360 else None)
    )
    items_norm = _chuan_hoa_dong_san_pham_don(r.get("items"))
    da_ban_giao = bool(
        r.get("erp_delivery_note")
        or r.get("trang_thai_giu_hang") in {"cho_xuat_kho_ban_giao", "da_xuat_kho"}
        or r.get("van_don_da_lay_hang")
    )
    co_van_don_hoat_dong = bool(
        str(r.get("ma_van_don") or "").strip()
        and str(r.get("trang_thai_giao_hang") or "").lower() not in {"cancelled", "cancel", "failed_create"}
    )
    co_lenh_treo = bool(r.get("has_pending_command"))
    da_huy = r.get("trang_thai") == "da_huy" or r.get("trang_thai_thuong_mai") == "da_huy"
    dang_cho_duyet = r.get("trang_thai_phe_duyet") == "cho_duyet" and not r.get("erp_ma_don")
    da_xac_nhan_on_dinh = (
        r.get("trang_thai_thuong_mai") == "da_xac_nhan"
        and bool(r.get("erp_ma_don"))
        and not da_ban_giao
        and not co_van_don_hoat_dong
        and not co_lenh_treo
        and not da_huy
    )
    co_the_ban_giao = (
        r.get("trang_thai_thuong_mai") == "da_xac_nhan"
        and bool(r.get("erp_ma_don"))
        and not r.get("erp_delivery_note")
        and r.get("trang_thai_giu_hang") != "da_xuat_kho"
        and not co_lenh_treo
        and not da_huy
    )
    return {
        "id": str(r["id"]),
        "ma_don": str(r["ma_don"]),
        "che_do_giao_dich": str(r.get("che_do_giao_dich") or "legacy"),
        "erp_ma_don": r.get("erp_ma_don"),
        "erp_delivery_note": r.get("erp_delivery_note"),
        "erp_order_revision": int(r.get("erp_order_revision") or 0),
        "contact_id": str(r["contact_id"]) if r.get("contact_id") else None,
        "conversation_id": str(r["conversation_id"]) if r.get("conversation_id") else None,
        "channel": r.get("channel"),
        "nen_tang": r.get("nen_tang_tin_cay") or r.get("nen_tang") or r.get("channel"),
        "receiver": {
            "receiver_name": str(r.get("khach_ten") or ""),
            "receiver_phone": str(r.get("khach_sdt") or ""),
            "shipping_address": str(r.get("khach_dia_chi") or ""),
            "shipping_note": r.get("ghi_chu"),
        },
        "customer_360": (
            {
                "contact_id": str(r["contact_id"]),
                "display_name": r.get("c360_display_name"),
                "primary_phone": sdt_c360,
            }
            if r.get("contact_id")
            else None
        ),
        "axes": {
            "phe_duyet": str(r["trang_thai_phe_duyet"]),
            "thuong_mai": str(r["trang_thai_thuong_mai"]),
            "giu_hang": str(r["trang_thai_giu_hang"]),
            "van_chuyen": str(r["trang_thai_van_chuyen"]),
            "thanh_toan": str(r["trang_thai_thanh_toan"]),
            "doi_tra": str(r["trang_thai_doi_tra"]),
            "hoan_tien": str(r["trang_thai_hoan_tien"]),
            "dong_bo": str(r["trang_thai_dong_bo"]),
        },
        "trang_thai_legacy": str(r["trang_thai"]),
        "applied_policy_code": r.get("applied_policy_code"),
        "applied_voucher_code": r.get("applied_voucher_code"),
        "financial": tai_chinh,
        "shipping": {
            "ma_van_don": r.get("ma_van_don"),
            "don_vi_van_chuyen": r.get("don_vi_van_chuyen"),
            "trang_thai_giao_hang": r.get("trang_thai_giao_hang"),
            "van_don_da_lay_hang": bool(r.get("van_don_da_lay_hang")),
            "handoff_evidence_ref": r.get("handoff_evidence_ref"),
            "waybill_request_status": r.get("van_don_trang_thai_yeucau")
            or ("confirmed" if str(r.get("ma_van_don") or "").strip() else "not_sent"),
        },
        "items_count": len(items_norm),
        "total_qty": sum(int(x["qty"]) for x in items_norm),
        "items_preview": items_norm[:3],
        "has_pending_command": co_lenh_treo,
        "allowed_actions": {
            "can_approve": bool(dang_cho_duyet and not da_huy),
            "can_amend": bool(da_xac_nhan_on_dinh),
            "can_cancel": bool((dang_cho_duyet or da_xac_nhan_on_dinh) and not da_huy),
            "can_record_payment": bool(
                not da_huy
                and not dang_cho_duyet
                and int(tai_chinh["remaining_payable_vnd"]) > 0
            ),
            "can_handoff_stock_out": bool(co_the_ban_giao),
            "can_reconcile_command": co_lenh_treo,
        },
        "erp_loi": r.get("erp_loi"),
        "yeu_cau_huy_luc": _dinh_dang_iso_vn(r.get("yeu_cau_huy_luc")),
        "yeu_cau_huy_ly_do": r.get("yeu_cau_huy_ly_do"),
        "tao_boi": r.get("tao_boi") or "agent",
        "created_at": _dinh_dang_iso_vn(r.get("created_at")),
        "updated_at": _dinh_dang_iso_vn(r.get("updated_at")),
    }


def _them_loc_kenh_va_tu_khoa(
    where_clauses: list[str],
    args: list[Any],
    *,
    kenh: Sequence[str] | str | None,
    tu_khoa: str,
) -> None:
    """Nối điều kiện lọc theo kênh và theo từ khoá vào `where_clauses`/`args` của danh sách đơn.

    Dời nguyên văn khỏi `danh_sach_don_hang_thuong_mai` (27.12.2026) để hàm ấy về
    dưới trần độ dài. Số thứ tự tham số `$n` tính theo `len(args)` ngay lúc nối,
    nên PHẢI được gọi đúng chỗ khối cũ từng đứng — sau các bộ lọc trạng thái,
    trước bộ lọc ngày.
    """
    ds_kenh = [x.lower() for x in _chuan_tap_chuoi(kenh) if x.lower() != "all"]
    if ds_kenh:
        chuan_nt = [chuan_hoa_nen_tang(c) or c for c in ds_kenh]
        co_adapter_cu = [c for c in ds_kenh if c in ADAPTER_CU]
        args.append(chuan_nt)
        idx_nt = len(args)
        if co_adapter_cu:
            args.append(co_adapter_cu)
            idx_cu = len(args)
            where_clauses.append(
                f"({_SQL_NEN_TANG_DON} = ANY(${idx_nt}::text[]) "
                f"OR LOWER(COALESCE(o.channel, '')) = ANY(${idx_cu}::text[]))"
            )
        else:
            where_clauses.append(f"{_SQL_NEN_TANG_DON} = ANY(${idx_nt}::text[])")

    tk = (tu_khoa or "").strip()
    if tk:
        escaped = tk.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        args.append(escaped)
        idx_q = len(args)
        digits = "".join(ch for ch in tk if ch.isdigit())
        if len(digits) >= 3:
            args.append(digits)
            idx_d = len(args)
            where_clauses.append(
                f"(o.ma_don ILIKE '%' || ${idx_q} || '%' "
                f"OR COALESCE(o.erp_ma_don, '') ILIKE '%' || ${idx_q} || '%' "
                f"OR COALESCE(o.ma_van_don, '') ILIKE '%' || ${idx_q} || '%' "
                f"OR o.khach_ten ILIKE '%' || ${idx_q} || '%' "
                f"OR o.khach_sdt ILIKE '%' || ${idx_q} || '%' "
                f"OR regexp_replace(COALESCE(o.khach_sdt, ''), '\\D', '', 'g') LIKE '%' || ${idx_d} || '%')"
            )
        else:
            where_clauses.append(
                f"(o.ma_don ILIKE '%' || ${idx_q} || '%' "
                f"OR COALESCE(o.erp_ma_don, '') ILIKE '%' || ${idx_q} || '%' "
                f"OR COALESCE(o.ma_van_don, '') ILIKE '%' || ${idx_q} || '%' "
                f"OR o.khach_ten ILIKE '%' || ${idx_q} || '%' "
                f"OR o.khach_sdt ILIKE '%' || ${idx_q} || '%')"
            )


async def danh_sach_don_hang_thuong_mai(
    *,
    tu_khoa: str = "",
    kenh: Sequence[str] | str | None = None,
    phe_duyet: Sequence[str] | str | None = None,
    thuong_mai: Sequence[str] | str | None = None,
    giu_hang: Sequence[str] | str | None = None,
    van_chuyen: Sequence[str] | str | None = None,
    thanh_toan: Sequence[str] | str | None = None,
    doi_tra: Sequence[str] | str | None = None,
    hoan_tien: Sequence[str] | str | None = None,
    dong_bo: Sequence[str] | str | None = None,
    chi_can_xu_ly: bool = False,
    contact_id: UUID | str | None = None,
    conversation_id: UUID | str | None = None,
    tu_ngay: str = "",
    den_ngay: str = "",
    limit: int = 20,
    offset: int = 0,
    nguoi_thuc_hien: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Danh sách đơn hàng 8 trục có phân trang, tìm kiếm, lọc đa chiều và 4 thẻ KPI chuẩn (`DH-01`, `DH-02`)."""
    _kiem_quyen_nhan_vien(nguoi_thuc_hien, ("don.doc",), hanh_dong_mo_ta="xem danh sách đơn hàng")
    assert nguoi_thuc_hien is not None

    if isinstance(limit, bool) or limit < 1 or limit > 200:
        raise LoiNghiepVuThuongMai(422, "INVALID_PAGINATION_LIMIT", "Tham số limit phải nằm trong khoảng 1..200.")
    if isinstance(offset, bool) or offset < 0:
        raise LoiNghiepVuThuongMai(422, "INVALID_PAGINATION_OFFSET", "Tham số offset không được âm.")

    ngay_tu = _kiem_ngay_iso_tuy_chon(tu_ngay, ten_truong="tu_ngay")
    ngay_den = _kiem_ngay_iso_tuy_chon(den_ngay, ten_truong="den_ngay")
    if ngay_tu and ngay_den and ngay_den < ngay_tu:
        raise LoiNghiepVuThuongMai(422, "INVALID_DATE_RANGE", "Ngày kết thúc không được nhỏ hơn ngày bắt đầu.")

    xem_tat_ca, uid = _pham_vi_nguoi_xem_don(nguoi_thuc_hien)
    from_sql = """
        FROM orders o
        LEFT JOIN conversations cv_ord ON cv_ord.id = o.conversation_id
        LEFT JOIN channel_accounts cv_acc ON cv_acc.id = cv_ord.account_id
        LEFT JOIN contacts c360 ON c360.id = o.contact_id
        LEFT JOIN shipping_waybill_requests r ON r.order_id = o.id
    """
    base_scope = f"""
        {sql_khong_phai_don_phong_thu("o")}
        AND (
            cv_ord.id IS NULL
            OR (
                (cv_ord.thread_type IS NULL OR cv_ord.thread_type <> {int(THREAD_NHOM)})
                AND COALESCE(cv_ord.external_id, '') NOT LIKE '{TIEN_TO_NHOM}%'
                AND COALESCE(cv_ord.customer_ref, '') NOT LIKE '{TIEN_TO_NHOM}%'
            )
        )
        AND (c360.id IS NULL OR {sql_khong_phai_nhom("c360")})
        AND {sql_dieu_kien_pham_vi_don("$1", "$2", alias_order="o")}
    """

    where_clauses: list[str] = [base_scope]
    args: list[Any] = [xem_tat_ca, uid]

    def _them_loc_tap(cot_sql: str, ds_raw: Sequence[str] | str | None) -> None:
        ds = [x for x in _chuan_tap_chuoi(ds_raw) if x.lower() != "all"]
        if ds:
            args.append(ds)
            where_clauses.append(f"{cot_sql} = ANY(${len(args)}::text[])")

    _them_loc_tap("o.trang_thai_phe_duyet", phe_duyet)
    _them_loc_tap("o.trang_thai_thuong_mai", thuong_mai)
    _them_loc_tap("o.trang_thai_giu_hang", giu_hang)
    _them_loc_tap("o.trang_thai_van_chuyen", van_chuyen)
    _them_loc_tap("o.trang_thai_thanh_toan", thanh_toan)
    _them_loc_tap("o.trang_thai_doi_tra", doi_tra)
    _them_loc_tap("o.trang_thai_hoan_tien", hoan_tien)
    _them_loc_tap("o.trang_thai_dong_bo", dong_bo)

    if chi_can_xu_ly:
        where_clauses.append(_SQL_DON_CAN_XU_LY)

    if contact_id is not None and str(contact_id).strip():
        args.append(_ep_uuid(contact_id, ten_truong="contact_id"))
        where_clauses.append(f"o.contact_id = ${len(args)}")

    if conversation_id is not None and str(conversation_id).strip():
        args.append(_ep_uuid(conversation_id, ten_truong="conversation_id"))
        where_clauses.append(f"o.conversation_id = ${len(args)}")

    _them_loc_kenh_va_tu_khoa(where_clauses, args, kenh=kenh, tu_khoa=tu_khoa)

    if ngay_tu:
        args.append(_moc_dau_ngay_vn_sang_utc(ngay_tu))
        where_clauses.append(f"o.created_at >= ${len(args)}")
    if ngay_den:
        args.append(_moc_dau_ngay_vn_sang_utc(ngay_den) + timedelta(days=1))
        where_clauses.append(f"o.created_at < ${len(args)}")

    where_sql = " AND ".join(where_clauses)

    async with _giao_dich_pg_ngan() as conn:
        muc_kh = await _doc_muc_tam_nhin_khach(conn)

        kpi_row = await conn.fetchrow(
            f"""
            SELECT
                COUNT(*)::int AS tong_don,
                COUNT(*) FILTER (WHERE {_SQL_DON_CHO_DUYET})::int AS cho_duyet,
                COUNT(*) FILTER (WHERE {_SQL_DON_DA_CHOT_ON_DINH})::int AS da_chot,
                COUNT(*) FILTER (WHERE {_SQL_DON_DA_GIAO})::int AS da_giao,
                COUNT(*) FILTER (WHERE {_SQL_DON_CAN_XU_LY})::int AS can_xu_ly,
                COUNT(*) FILTER (
                    WHERE o.trang_thai_dong_bo IN ('chua_ro_ket_qua', 'cho_doi_soat')
                       OR ({_SQL_CO_LENH_DANG_TREO_HOAC_LOI})
                )::int AS cho_doi_soat_lenh,
                COUNT(*) FILTER (WHERE o.trang_thai_hoan_tien = 'can_hoan_tien')::int AS can_hoan_tien
            {from_sql}
            WHERE {base_scope}
            """,
            xem_tat_ca,
            uid,
        )
        kenh_rows = await conn.fetch(
            f"SELECT DISTINCT {_SQL_NEN_TANG_DON} AS kenh {from_sql} WHERE {base_scope}",
            xem_tat_ca,
            uid,
        )
        total = int(
            await conn.fetchval(f"SELECT COUNT(*)::int {from_sql} WHERE {where_sql}", *args) or 0
        )

        args_page = [*args, limit, offset]
        idx_lim = len(args_page) - 1
        idx_off = len(args_page)
        rows = await conn.fetch(
            f"""
            SELECT o.*,
                   {_SQL_NEN_TANG_DON} AS nen_tang_tin_cay,
                   cv_ord.nen_tang AS nen_tang,
                   c360.display_name AS c360_display_name,
                   c360.phone AS c360_phone,
                   c360.owner_user_id AS c360_owner_user_id,
                   EXISTS (
                       SELECT 1 FROM contact_points cp_c360
                       JOIN account_memberships am_c360
                         ON am_c360.account_id = cp_c360.channel_account_id AND am_c360.user_id = $2
                       WHERE cp_c360.contact_id = c360.id
                   ) AS c360_in_channel,
                   EXISTS (
                       SELECT 1 FROM contact_points cp_c360
                       JOIN account_memberships am_c360
                         ON am_c360.account_id = cp_c360.channel_account_id
                        AND am_c360.user_id = $2
                        AND am_c360.role IN ('owner', 'manager')
                       WHERE cp_c360.contact_id = c360.id
                   ) AS c360_is_mgr,
                   r.trang_thai AS van_don_trang_thai_yeucau,
                   ({_SQL_CO_LENH_DANG_TREO_HOAC_LOI}) AS has_pending_command
            {from_sql}
            WHERE {where_sql}
            ORDER BY o.created_at DESC, o.id DESC
            LIMIT ${idx_lim} OFFSET ${idx_off}
            """,
            *args_page,
        )

    thu_tu_nt = {m: i for i, m in enumerate(THU_TU_NEN_TANG)}
    kenh_co = sorted(
        {str(r["kenh"]) for r in kenh_rows if r.get("kenh")},
        key=lambda x: (thu_tu_nt.get(x, 99), TEN_NEN_TANG.get(x, x)),
    )

    kr = dict(kpi_row or {})
    return {
        "ok": True,
        "kpis": {
            "tong_don": int(kr.get("tong_don") or 0),
            "cho_duyet": int(kr.get("cho_duyet") or 0),
            "da_chot": int(kr.get("da_chot") or 0),
            "da_giao": int(kr.get("da_giao") or 0),
            "can_xu_ly": int(kr.get("can_xu_ly") or 0),
            "cho_doi_soat_lenh": int(kr.get("cho_doi_soat_lenh") or 0),
            "can_hoan_tien": int(kr.get("can_hoan_tien") or 0),
        },
        "available_channels": kenh_co,
        "items": [
            _dinh_dang_don_danh_sach(dict(r), nguoi=nguoi_thuc_hien, uid=uid, muc_kh=muc_kh)
            for r in rows
        ],
        "total": total,
        "limit": limit,
        "offset": offset,
    }


async def chi_tiet_don_hang_thuong_mai(
    order_id: UUID | str,
    *,
    nguoi_thuc_hien: Mapping[str, Any] | None = None,
    caller_type: str = "staff",
    conversation_id: UUID | str | None = None,
) -> dict[str, Any]:
    """Chi tiết đầy đủ một đơn hàng thương mại B1-Lean: 8 trục, dòng hàng, C360 vs người nhận, revision, thanh toán & kiểm toán (`DH-03`)."""
    oid = _ep_uuid(order_id, ten_truong="order_id")
    conv_uuid = _ep_uuid(conversation_id, ten_truong="conversation_id") if conversation_id else None
    if caller_type == "staff":
        _kiem_quyen_nhan_vien(nguoi_thuc_hien, ("don.doc",), hanh_dong_mo_ta="xem chi tiết đơn hàng")

    uid_staff = (
        _ep_uuid((nguoi_thuc_hien or {})["id"], ten_truong="nguoi_id")
        if caller_type == "staff" and nguoi_thuc_hien and nguoi_thuc_hien.get("id")
        else None
    )
    async with _giao_dich_pg_ngan() as conn:
        muc_kh = await _doc_muc_tam_nhin_khach(conn)

        don = await _kiem_pham_vi_don_hien_hanh(
            conn,
            oid,
            caller_type=caller_type,
            nguoi=nguoi_thuc_hien,
            conversation_id_ngu_canh=conv_uuid,
        )
        c360_row = (
            await conn.fetchrow(
                """
                SELECT id, display_name, phone, email, owner_user_id, status, merged_into, profile, created_at,
                       EXISTS (
                           SELECT 1 FROM contact_points cp_c360
                           JOIN account_memberships am_c360
                             ON am_c360.account_id = cp_c360.channel_account_id AND am_c360.user_id = $2
                           WHERE cp_c360.contact_id = contacts.id
                       ) AS c360_in_channel,
                       EXISTS (
                           SELECT 1 FROM contact_points cp_c360
                           JOIN account_memberships am_c360
                             ON am_c360.account_id = cp_c360.channel_account_id
                            AND am_c360.user_id = $2
                            AND am_c360.role IN ('owner', 'manager')
                           WHERE cp_c360.contact_id = contacts.id
                       ) AS c360_is_mgr
                FROM contacts
                WHERE id = $1
                """,
                don["contact_id"],
                uid_staff,
            )
            if don.get("contact_id")
            else None
        )
        conv_row = (
            await conn.fetchrow(
                """
                SELECT cv.id, cv.channel, cv.nen_tang, cv.customer_name, cv.status,
                       ca.channel AS acc_channel, ca.display_name AS account_name
                FROM conversations cv
                LEFT JOIN channel_accounts ca ON ca.id = cv.account_id
                WHERE cv.id = $1
                """,
                don["conversation_id"],
            )
            if don.get("conversation_id")
            else None
        )
        order_items_rows = await conn.fetch(
            "SELECT * FROM order_items WHERE order_id = $1 ORDER BY line_no ASC",
            oid,
        )
        rev_rows = await conn.fetch(
            "SELECT * FROM order_erp_revisions WHERE order_id = $1 ORDER BY revision_no ASC",
            oid,
        )
        cmd_rows = await conn.fetch(
            """
            SELECT id, command_type, idempotency_key, quote_token, expected_revision,
                   status, fencing_token, attempt_count, max_attempts,
                   erp_doc_type, erp_doc_name, erp_revision, erp_branch,
                   error_code, error_classification, error_message, manual_reason,
                   tx_rolled_back, notification_outbox_job_id,
                   actor, actor_type, created_at, completed_at, updated_at
            FROM commerce_commands
            WHERE order_id = $1
            ORDER BY created_at DESC
            """,
            oid,
        )
        wb_req_row = await conn.fetchrow(
            "SELECT * FROM shipping_waybill_requests WHERE order_id = $1",
            oid,
        )
        ev_rows = await conn.fetch(
            """
            SELECT id, kind, actor, detail, created_at
            FROM events
            WHERE ref_id = $1
            ORDER BY created_at DESC, id DESC
            LIMIT 60
            """,
            oid,
        )

    so_thanh_toan = await lay_so_thanh_toan_don(
        oid,
        nguoi_thuc_hien=nguoi_thuc_hien,
        caller_type=caller_type,
        conversation_id=conv_uuid,
    )

    items_norm = _chuan_hoa_dong_san_pham_don(don.get("items"), [dict(r) for r in order_items_rows])
    da_ban_giao = bool(
        don.get("erp_delivery_note")
        or don.get("trang_thai_giu_hang") in {"cho_xuat_kho_ban_giao", "da_xuat_kho"}
        or don.get("van_don_da_lay_hang")
    )
    co_van_don_hoat_dong = bool(
        str(don.get("ma_van_don") or "").strip()
        and str(don.get("trang_thai_giao_hang") or "").lower() not in {"cancelled", "cancel", "failed_create"}
    )
    lenh_can_doi_soat = [
        str(c["id"])
        for c in cmd_rows
        if str(c["status"]) in {"dispatched", "in_flight", "unknown_timeout", "pending_reconcile"}
    ]
    da_huy = don.get("trang_thai") == "da_huy" or don.get("trang_thai_thuong_mai") == "da_huy"
    dang_cho_duyet = don.get("trang_thai_phe_duyet") == "cho_duyet" and not don.get("erp_ma_don")
    wb_trang_thai = str(wb_req_row["trang_thai"]) if wb_req_row is not None else ""
    dang_doi_soat_vd = wb_trang_thai in {"sending", "unknown_timeout", "reconciling", "manual_required", "cancel_pending"}
    da_xac_nhan_truoc_ban_giao = (
        don.get("trang_thai_thuong_mai") == "da_xac_nhan"
        and bool(don.get("erp_ma_don"))
        and not da_ban_giao
        and not lenh_can_doi_soat
        and not dang_doi_soat_vd
        and not da_huy
    )
    da_xac_nhan_on_dinh = da_xac_nhan_truoc_ban_giao and not co_van_don_hoat_dong

    c360_profile: dict[str, Any] = {}
    if c360_row is not None and c360_row.get("profile"):
        raw_p = c360_row["profile"]
        if isinstance(raw_p, Mapping):
            c360_profile = dict(raw_p)
        elif isinstance(raw_p, str):
            try:
                c360_profile = json.loads(raw_p)
            except ValueError:
                c360_profile = {}

    duoc_xem_c360, duoc_xem_pii_c360 = (
        _quyen_c360_tren_don(
            nguoi=nguoi_thuc_hien,
            uid=uid_staff,
            muc_kh=muc_kh,
            owner_user_id=c360_row.get("owner_user_id"),
            in_channel=bool(c360_row.get("c360_in_channel")),
            is_channel_mgr=bool(c360_row.get("c360_is_mgr")),
        )
        if (c360_row is not None and caller_type == "staff")
        else (False, False)
    )
    c360_phone_out = (
        c360_row["phone"]
        if (c360_row is not None and duoc_xem_pii_c360)
        else (khach_hang_360.mask_phone(c360_row["phone"]) if (c360_row is not None and duoc_xem_c360) else None)
    )
    c360_email_out = (
        c360_row["email"]
        if (c360_row is not None and duoc_xem_pii_c360)
        else (khach_hang_360.mask_email(c360_row["email"]) if (c360_row is not None and duoc_xem_c360) else None)
    )
    c360_dc_out = (
        (c360_profile.get("address") or c360_profile.get("shipping_address"))
        if duoc_xem_pii_c360
        else None
    )
    lich_su_kiem_toan: list[dict[str, Any]] = []
    for ev in ev_rows:
        kind = str(ev["kind"])
        ten_nhan = nhat_ky_nhan.nhan(kind)
        muc_do = nhat_ky_nhan.muc_do(kind)
        pl = ev["detail"] if isinstance(ev["detail"], Mapping) else json.loads(str(ev["detail"] or "{}"))
        lich_su_kiem_toan.append(
            {
                "id": int(ev["id"]),
                "kind": kind,
                "label": ten_nhan,
                "severity": muc_do,
                "actor": ev["actor"],
                "detail": dict(pl) if isinstance(pl, Mapping) else {},
                "created_at": _dinh_dang_iso_vn(ev["created_at"]),
            }
        )

    return {
        "ok": True,
        "order": {
            "id": str(don["id"]),
            "ma_don": str(don["ma_don"]),
            "che_do_giao_dich": str(don.get("che_do_giao_dich") or "legacy"),
            "erp_customer_id": don.get("erp_customer_id") or c360_profile.get("erp_customer_id"),
            "erp_ma_don": don.get("erp_ma_don"),
            "erp_delivery_note": don.get("erp_delivery_note"),
            "erp_order_revision": int(don.get("erp_order_revision") or 0),
            "quote_token_goc": don.get("quote_token_goc"),
            "applied_policy_code": don.get("applied_policy_code"),
            "applied_voucher_code": don.get("applied_voucher_code"),
            "tao_boi": don.get("tao_boi") or "agent",
            "duyet_boi": don.get("duyet_boi"),
            "duyet_luc": _dinh_dang_iso_vn(don.get("duyet_luc")),
            "huy_boi": don.get("huy_boi"),
            "huy_luc": _dinh_dang_iso_vn(don.get("huy_luc")),
            "ly_do_huy": don.get("ly_do_huy"),
            "yeu_cau_huy_luc": _dinh_dang_iso_vn(don.get("yeu_cau_huy_luc")),
            "yeu_cau_huy_ly_do": don.get("yeu_cau_huy_ly_do"),
            "erp_loi": don.get("erp_loi"),
            "created_at": _dinh_dang_iso_vn(don.get("created_at")),
            "updated_at": _dinh_dang_iso_vn(don.get("updated_at")),
        },
        "axes": {
            "phe_duyet": str(don["trang_thai_phe_duyet"]),
            "thuong_mai": str(don["trang_thai_thuong_mai"]),
            "giu_hang": str(don["trang_thai_giu_hang"]),
            "van_chuyen": str(don["trang_thai_van_chuyen"]),
            "thanh_toan": str(don["trang_thai_thanh_toan"]),
            "doi_tra": str(don["trang_thai_doi_tra"]),
            "hoan_tien": str(don["trang_thai_hoan_tien"]),
            "dong_bo": str(don["trang_thai_dong_bo"]),
        },
        # Tách biệt rõ hồ sơ gốc Customer 360 với thông tin người nhận trên đơn (Mục 5.1 & 5.2),
        # đồng thời tôn trọng phạm vi & quyền PII Customer 360 (`F-02`: quyền xem đơn không mặc nhiên mở PII C360).
        "customer_360": (
            {
                "contact_id": str(c360_row["id"]),
                "display_name": c360_row["display_name"],
                "phone": c360_phone_out,
                "email": c360_email_out,
                "default_address": c360_dc_out,
                "erp_customer_id": don.get("erp_customer_id") or (c360_profile.get("erp_customer_id") if duoc_xem_c360 else None),
            }
            if c360_row is not None
            else None
        ),
        "receiver_info": {
            "receiver_name": str(don.get("khach_ten") or ""),
            "receiver_phone": str(don.get("khach_sdt") or ""),
            "shipping_address": str(don.get("khach_dia_chi") or ""),
            "shipping_note": don.get("ghi_chu"),
        },
        "conversation": (
            {
                "id": str(conv_row["id"]),
                "channel": conv_row["channel"],
                "nen_tang": conv_row["nen_tang"] or conv_row["acc_channel"] or conv_row["channel"],
                "account_name": conv_row["account_name"],
                "customer_name": conv_row["customer_name"],
                "status": conv_row["status"],
            }
            if conv_row is not None
            else None
        ),
        "items": items_norm,
        "financial": so_thanh_toan["summary"],
        "payment_ledger": so_thanh_toan["transactions"],
        "shipping": {
            "ma_van_don": don.get("ma_van_don"),
            "don_vi_van_chuyen": don.get("don_vi_van_chuyen"),
            "ten_hang": (
                {
                    "ghn": "Giao Hàng Nhanh (GHN)",
                    "ghtk": "Giao Hàng Tiết Kiệm (GHTK)",
                    "mock": "Hãng vận chuyển mô phỏng (Mock)",
                }.get(str(don.get("don_vi_van_chuyen") or "").strip().lower())
                or (str(don.get("don_vi_van_chuyen") or "").strip().upper() if don.get("don_vi_van_chuyen") else "")
            ),
            "trang_thai_giao_hang": don.get("trang_thai_giao_hang"),
            "van_don_da_lay_hang": bool(don.get("van_don_da_lay_hang")),
            "ngay_du_kien_giao": _dinh_dang_iso_vn(
                don.get("ngay_du_kien_giao") or (wb_req_row["ngay_du_kien_giao"] if wb_req_row is not None else None)
            ),
            "cap_nhat_van_chuyen_luc": _dinh_dang_iso_vn(don.get("cap_nhat_van_chuyen_luc")),
            "khoi_luong_gram": int(wb_req_row["khoi_luong_gram"] or 0) if wb_req_row is not None else 0,
            "handoff_evidence_ref": don.get("handoff_evidence_ref"),
            "handoff_verified_by": don.get("handoff_verified_by"),
            "handoff_verified_at": _dinh_dang_iso_vn(don.get("handoff_verified_at")),
            "tracking_timeline": list(don["lich_su_giao_hang"])
            if isinstance(don.get("lich_su_giao_hang"), list)
            else [],
            "waybill_reconciliation": (
                {
                    "status": wb_req_row["trang_thai"],
                    "client_order_code": wb_req_row["client_order_code"],
                    "attempt_count": int(wb_req_row["so_lan_doi_soat"] or 0),
                    "last_error": wb_req_row["loi_cuoi"],
                }
                if wb_req_row is not None
                else None
            ),
        },
        "erp_revisions": [
            {
                "revision_no": int(r["revision_no"]),
                "sales_order_name": str(r["sales_order_name"]),
                "previous_sales_order_name": r["previous_sales_order_name"],
                "delivery_note_name": r["delivery_note_name"],
                "action_type": str(r["action_type"]),
                "erp_branch": r["erp_branch"],
                "is_active": bool(r["is_active"]),
                "applied_policy_code": r["applied_policy_code"],
                "applied_voucher_code": r["applied_voucher_code"],
                "coupon_usage_name": r["coupon_usage_name"],
                "erp_grand_total_vnd": int(r["erp_grand_total_vnd"]),
                "payable_total_vnd": int(r["payable_total_vnd"]),
                "sre_names": list(r["sre_names"] or []),
                "actor": str(r["actor"]),
                "reason": r["reason"],
                "created_at": _dinh_dang_iso_vn(r["created_at"]),
            }
            for r in rev_rows
        ],
        "commands": [
            {
                "id": str(c["id"]),
                "command_type": str(c["command_type"]),
                "idempotency_key": str(c["idempotency_key"]),
                "quote_token": c["quote_token"],
                "expected_revision": c["expected_revision"],
                "status": str(c["status"]),
                "fencing_token": int(c["fencing_token"]),
                "attempt_count": int(c["attempt_count"]),
                "max_attempts": int(c["max_attempts"]),
                "erp_doc_type": c["erp_doc_type"],
                "erp_doc_name": c["erp_doc_name"],
                "erp_revision": c["erp_revision"],
                "erp_branch": c["erp_branch"],
                "error_code": c["error_code"],
                "error_classification": c["error_classification"],
                "error_message": c["error_message"],
                "manual_reason": c["manual_reason"],
                "tx_rolled_back": bool(c["tx_rolled_back"]),
                "notification_outbox_job_id": (
                    str(c["notification_outbox_job_id"]) if c["notification_outbox_job_id"] else None
                ),
                "actor": str(c["actor"]),
                "actor_type": str(c["actor_type"]),
                "created_at": _dinh_dang_iso_vn(c["created_at"]),
                "completed_at": _dinh_dang_iso_vn(c["completed_at"]),
            }
            for c in cmd_rows
        ],
        "allowed_actions": {
            "can_approve": bool(dang_cho_duyet and not da_huy),
            "can_amend_shipping_info": bool(da_xac_nhan_on_dinh),
            "can_amend_items_or_promo": bool(da_xac_nhan_on_dinh),
            "can_cancel": bool((dang_cho_duyet or da_xac_nhan_truoc_ban_giao) and not da_huy),
            "can_create_waybill": bool(da_xac_nhan_on_dinh),
            "can_reconcile_waybill": bool(wb_trang_thai in {"unknown_timeout", "reconciling", "manual_required"}),
            "can_record_payment": bool(
                not da_huy
                and not dang_cho_duyet
                and int(so_thanh_toan["summary"]["remaining_payable_vnd"]) > 0
            ),
            "can_handoff_stock_out": bool(
                don.get("trang_thai_thuong_mai") == "da_xac_nhan"
                and bool(don.get("erp_ma_don"))
                and not don.get("erp_delivery_note")
                and don.get("trang_thai_giu_hang") != "da_xuat_kho"
                and not lenh_can_doi_soat
                and not da_huy
            ),
            "can_reconcile_command": len(lenh_can_doi_soat) > 0,
            "pending_command_ids": lenh_can_doi_soat,
        },
        "audit_history": lich_su_kiem_toan,
    }


_TEN_HANG_VAN_CHUYEN = {
    "ghn": "Giao Hàng Nhanh (GHN)",
    "ghtk": "Giao Hàng Tiết Kiệm (GHTK)",
    "mock": "Hãng vận chuyển mô phỏng (Mock)",
}

_SQL_VD_CAN_XU_LY = (
    "(o.trang_thai_van_chuyen IN ('cho_doi_soat_van_don', 'giao_that_bai', 'dang_hoan', 'da_hoan') "
    "OR r.trang_thai IN ('sending', 'unknown_timeout', 'reconciling', 'manual_required', 'cancel_pending'))"
)


async def danh_sach_van_don_thuong_mai(
    *,
    tu_khoa: str = "",
    trang_thai: Sequence[str] | None = None,
    kpi: str = "",
    limit: int = 20,
    offset: int = 0,
    nguoi_thuc_hien: Mapping[str, Any],
) -> dict[str, Any]:
    """Danh sách vận đơn (tối đa 1 vận đơn / đơn theo D-2), 4 KPI, tìm kiếm, lọc trạng thái và phân trang."""
    _kiem_quyen_nhan_vien(nguoi_thuc_hien, ("van_chuyen.doc",), hanh_dong_mo_ta="xem danh sách vận đơn")
    limit = max(1, min(int(limit), 200))
    offset = max(0, int(offset))

    xem_tat_ca, uid = _pham_vi_nguoi_xem_don(nguoi_thuc_hien)
    from_sql = """
        FROM orders o
        LEFT JOIN conversations cv_ord ON cv_ord.id = o.conversation_id
        LEFT JOIN channel_accounts cv_acc ON cv_acc.id = cv_ord.account_id
        LEFT JOIN contacts c360 ON c360.id = o.contact_id
        LEFT JOIN shipping_waybill_requests r ON r.order_id = o.id
    """
    base_scope = f"""
        {sql_khong_phai_don_phong_thu("o")}
        AND (
            cv_ord.id IS NULL
            OR (
                (cv_ord.thread_type IS NULL OR cv_ord.thread_type <> {int(THREAD_NHOM)})
                AND COALESCE(cv_ord.external_id, '') NOT LIKE '{TIEN_TO_NHOM}%'
                AND COALESCE(cv_ord.customer_ref, '') NOT LIKE '{TIEN_TO_NHOM}%'
            )
        )
        AND (c360.id IS NULL OR {sql_khong_phai_nhom("c360")})
        AND {sql_dieu_kien_pham_vi_don("$1", "$2", alias_order="o")}
        AND (NULLIF(TRIM(o.ma_van_don), '') IS NOT NULL OR r.id IS NOT NULL)
    """

    args: list[Any] = [xem_tat_ca, uid]
    where_clauses: list[str] = [base_scope]

    kpi_sach = (kpi or "").strip().lower()
    if kpi_sach == "cho_lay_hang":
        where_clauses.append("o.trang_thai_van_chuyen = 'cho_lay_hang'")
    elif kpi_sach == "dang_giao_hang":
        where_clauses.append("o.trang_thai_van_chuyen IN ('da_ban_giao_hang', 'dang_giao')")
    elif kpi_sach == "can_xu_ly":
        where_clauses.append(_SQL_VD_CAN_XU_LY)

    ds_tt = _chuan_tap_chuoi(trang_thai)
    if ds_tt:
        args.append(ds_tt)
        where_clauses.append(f"o.trang_thai_van_chuyen = ANY(${len(args)}::text[])")

    q_sach = (tu_khoa or "").strip()
    if q_sach:
        args.append(q_sach)
        idx_q = len(args)
        where_clauses.append(
            f"(COALESCE(o.ma_van_don, '') ILIKE '%' || ${idx_q} || '%' "
            f"OR COALESCE(r.ma_van_don, '') ILIKE '%' || ${idx_q} || '%' "
            f"OR o.ma_don ILIKE '%' || ${idx_q} || '%' "
            f"OR COALESCE(o.erp_ma_don, '') ILIKE '%' || ${idx_q} || '%' "
            f"OR o.khach_ten ILIKE '%' || ${idx_q} || '%' "
            f"OR o.khach_sdt ILIKE '%' || ${idx_q} || '%')"
        )

    where_sql = " AND ".join(where_clauses)

    async with _giao_dich_pg_ngan() as conn:
        kpi_row = await conn.fetchrow(
            f"""
            SELECT
                COUNT(*)::int AS tong_van_don,
                COUNT(*) FILTER (WHERE o.trang_thai_van_chuyen = 'cho_lay_hang')::int AS cho_lay_hang,
                COUNT(*) FILTER (WHERE o.trang_thai_van_chuyen IN ('da_ban_giao_hang', 'dang_giao'))::int AS dang_giao_hang,
                COUNT(*) FILTER (WHERE {_SQL_VD_CAN_XU_LY})::int AS can_xu_ly
            {from_sql}
            WHERE {base_scope}
            """,
            xem_tat_ca,
            uid,
        )
        total = int(
            await conn.fetchval(f"SELECT COUNT(*)::int {from_sql} WHERE {where_sql}", *args) or 0
        )
        args_page = [*args, limit, offset]
        idx_lim = len(args_page) - 1
        idx_off = len(args_page)
        rows = await conn.fetch(
            f"""
            SELECT o.id, o.ma_don, o.erp_ma_don, o.ma_van_don, o.don_vi_van_chuyen,
                   o.trang_thai_van_chuyen, o.trang_thai_giao_hang, o.van_don_da_lay_hang,
                   o.khach_ten, o.khach_sdt, o.khach_dia_chi,
                   o.payable_total_vnd, o.tong_tien, o.so_tien_da_thu,
                   o.cod_yeu_cau_thu_ho_vnd, o.cod_hang_bao_da_thu_vnd,
                   o.trang_thai_doi_soat_cod, o.trang_thai_thanh_toan,
                   o.phi_van_chuyen, o.shipping_fee_discount_vnd,
                   o.ngay_du_kien_giao, o.cap_nhat_van_chuyen_luc, o.updated_at, o.created_at,
                   r.trang_thai AS wb_status, r.provider AS wb_provider,
                   r.ma_van_don AS wb_ma_van_don, r.client_order_code AS wb_client_code,
                   r.so_lan_doi_soat AS wb_attempts, r.loi_cuoi AS wb_last_error,
                   r.khoi_luong_gram AS wb_weight_gram, r.updated_at AS wb_updated_at
            {from_sql}
            WHERE {where_sql}
            ORDER BY COALESCE(o.cap_nhat_van_chuyen_luc, r.updated_at, o.updated_at, o.created_at) DESC, o.id DESC
            LIMIT ${idx_lim} OFFSET ${idx_off}
            """,
            *args_page,
        )

    items: list[dict[str, Any]] = []
    for raw_r in rows:
        r = dict(raw_r)
        fin = tom_tat_tai_chinh_va_cod_don(r)
        hang = str(r.get("don_vi_van_chuyen") or r.get("wb_provider") or "").strip().lower()
        ma_vd = str(r.get("ma_van_don") or r.get("wb_ma_van_don") or "").strip()
        wb_st = str(r.get("wb_status") or "")
        cap_nhat_luc = r.get("cap_nhat_van_chuyen_luc") or r.get("wb_updated_at") or r.get("updated_at") or r.get("created_at")
        items.append(
            {
                "order_id": str(r["id"]),
                "ma_don": str(r["ma_don"]),
                "erp_ma_don": r.get("erp_ma_don"),
                "ma_van_don": ma_vd or None,
                "don_vi_van_chuyen": hang or None,
                "ten_hang": _TEN_HANG_VAN_CHUYEN.get(hang, hang.upper()) if hang else "",
                "trang_thai_van_chuyen": str(r.get("trang_thai_van_chuyen") or "chua_tao_van_don"),
                "trang_thai_giao_hang": r.get("trang_thai_giao_hang"),
                "van_don_da_lay_hang": bool(r.get("van_don_da_lay_hang")),
                "khach_ten": str(r.get("khach_ten") or ""),
                "khach_sdt": str(r.get("khach_sdt") or ""),
                "khach_dia_chi": str(r.get("khach_dia_chi") or ""),
                "cod_yeu_cau_thu_ho_vnd": fin["cod_yeu_cau_thu_ho_vnd"],
                "cod_hang_bao_da_thu_vnd": (
                    int(r["cod_hang_bao_da_thu_vnd"])
                    if r.get("cod_hang_bao_da_thu_vnd") is not None
                    else None
                ),
                "actual_received_vnd": fin["actual_received_vnd"],
                "trang_thai_doi_soat_cod": fin["trang_thai_doi_soat_cod"],
                "trang_thai_thanh_toan": fin["trang_thai_thanh_toan"],
                "phi_van_chuyen_vnd": int(r.get("phi_van_chuyen") or 0),
                "khoi_luong_gram": int(r.get("wb_weight_gram") or 0),
                "ngay_du_kien_giao": _dinh_dang_iso_vn(r.get("ngay_du_kien_giao")),
                "cap_nhat_gan_nhat": _dinh_dang_iso_vn(cap_nhat_luc),
                "can_reconcile": wb_st in {"unknown_timeout", "reconciling", "manual_required"},
                "waybill_request": (
                    {
                        "status": wb_st,
                        "client_order_code": r.get("wb_client_code"),
                        "attempt_count": int(r.get("wb_attempts") or 0),
                        "last_error": r.get("wb_last_error"),
                    }
                    if wb_st
                    else None
                ),
            }
        )

    kr = dict(kpi_row or {})
    return {
        "ok": True,
        "kpis": {
            "tong_van_don": int(kr.get("tong_van_don") or 0),
            "cho_lay_hang": int(kr.get("cho_lay_hang") or 0),
            "dang_giao_hang": int(kr.get("dang_giao_hang") or 0),
            "can_xu_ly": int(kr.get("can_xu_ly") or 0),
        },
        "items": items,
        "total": total,
        "limit": limit,
        "offset": offset,
    }
