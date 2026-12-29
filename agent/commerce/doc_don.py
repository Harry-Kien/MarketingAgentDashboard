"""
Đọc một đơn hàng kèm phần hiển thị cho dashboard.
"""
from __future__ import annotations

import uuid

from agent import db


_SQL_FROM_DON = (
    "FROM orders o "
    "LEFT JOIN conversations cv_ord ON cv_ord.id = o.conversation_id "
    "LEFT JOIN channel_accounts cv_acc ON cv_acc.id = cv_ord.account_id "
    "LEFT JOIN shipping_waybill_requests r ON r.order_id = o.id "
)


_SQL_SELECT_DON_CO_BAN = (
    "SELECT o.*, "
    "cv_ord.nen_tang AS nen_tang, "
    "cv_ord.channel AS cv_channel, "
    "cv_acc.channel AS acc_channel, "
    "r.trang_thai AS van_don_trang_thai_yeucau, "
    "r.client_order_code AS van_don_client_order_code, "
    "r.ly_do_chan AS van_don_ly_do_chan, "
    "r.so_lan_doi_soat AS van_don_so_lan_doi_soat, "
    "r.loi_cuoi AS van_don_loi_cuoi "
    + _SQL_FROM_DON
)


_TRUONG_PHU_DON = (
    "yeu_cau_huy_luc", "yeu_cau_huy_ly_do",
    "yeu_cau_doi_tra_luc", "yeu_cau_doi_tra_loai", "yeu_cau_doi_tra_ly_do",
    "erp_ma_don", "erp_loi", "erp_so_lan_thu",
    # Hàng chờ đẩy sang ERPNext (chế độ adapter): NULL / cho_day / da_day /
    # khong_nhan. Màn chi tiết đơn đọc nó để vẽ nút «Đẩy lại sang ERPNext».
    "erp_day_trang_thai",
    "ma_van_don", "don_vi_van_chuyen", "trang_thai_giao_hang",
    "van_don_da_lay_hang",
    # Tiền khách đã trả trước (VietQR). Màn hình hiện "Đã thu Xđ" — thiếu ở
    # đây là người đóng gói không biết đơn đã trả, và vận đơn thu hộ lần hai.
    "so_tien_da_thu", "da_thu_luc", "phi_van_chuyen",
    "erp_van_chuyen_trang_thai", "erp_van_chuyen_so_lan_thu",
    "erp_van_chuyen_thu_lai_luc", "erp_van_chuyen_loi",
    "erp_van_chuyen_dong_bo_luc",
)


def _dong_don_api(r: dict) -> dict:
    return {
        "id": str(r["id"]),
        "ma_don": r["ma_don"],
        "khach_ten": r["khach_ten"],
        "khach_sdt": r["khach_sdt"],
        "khach_dia_chi": r["khach_dia_chi"],
        "items": _items(r.get("items")),
        "tong_tien": int(r["tong_tien"]),
        "trang_thai": r["trang_thai"],
        "tao_boi": r.get("tao_boi") or "agent",
        "channel": r["channel"],
        "nen_tang": r.get("nen_tang"),
        "cv_channel": r.get("cv_channel"),
        "acc_channel": r.get("acc_channel"),
        "ghi_chu": r["ghi_chu"],
        "conversation_id": str(r["conversation_id"]) if r.get("conversation_id") else None,
        "created_at": _iso(r["created_at"]),
        "updated_at": _iso(r.get("updated_at")),
        **{k: _iso(r.get(k)) for k in _TRUONG_PHU_DON},
        "van_don_trang_thai_yeucau": r.get("van_don_trang_thai_yeucau")
        or ("confirmed" if str(r.get("ma_van_don") or "").strip() else "not_sent"),
        "van_don_client_order_code": r.get("van_don_client_order_code") or r["ma_don"],
        "van_don_ly_do_chan": r.get("van_don_ly_do_chan"),
        "van_don_so_lan_doi_soat": int(r.get("van_don_so_lan_doi_soat") or 0),
        "van_don_loi_cuoi": r.get("van_don_loi_cuoi"),
    }


async def _doc_don_theo_id_cho_api(order_id: uuid.UUID) -> dict | None:
    r = await db.fetchrow(f"{_SQL_SELECT_DON_CO_BAN} WHERE o.id = $1", order_id)
    return _dong_don_api(dict(r)) if r is not None else None


async def ma_don_neu_la_b1_lean(order_id: uuid.UUID) -> str | None:
    """
    Mã đơn nếu đơn thuộc chế độ giao dịch B1-Lean (ERPNext giữ chứng từ), còn lại None.

    Đặt ở đây chứ không trong route: tầng API có trần số câu truy vấn chỉ
    được giảm (`test_sql_trong_tang_api_chi_duoc_giam`), và mọi endpoint cũ
    cần cùng một câu hỏi này trước khi ghi lên đơn.
    """
    dong = await db.fetchrow(
        "SELECT ma_don, che_do_giao_dich FROM orders WHERE id = $1", order_id)
    if dong is not None and str(dong.get("che_do_giao_dich") or "legacy") == "b1_lean":
        return str(dong["ma_don"])
    return None


def _iso(v):
    return v.isoformat() if hasattr(v, "isoformat") else v


def _items(gia_tri) -> list[dict]:
    if isinstance(gia_tri, str):
        import json

        try:
            gia_tri = json.loads(gia_tri)
        except ValueError:
            return []
    return list(gia_tri or [])
