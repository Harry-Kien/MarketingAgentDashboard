"""
Dịch vụ tra cứu Sổ biến động kho chuẩn ERPNext `Stock Ledger Entry` có làm giàu kiểm toán (`WP-CM-08` — Mục 4.5, `TK-11`, `D-INV-03`).

NGUYÊN TẮC BẤT BIẾN
-------------------
1. Đọc 100% lịch sử biến động tồn kho từ `Stock Ledger Entry` (`SLE`) của ERPNext — KHÔNG tạo API giao diện
   mới đọc từ bảng `kho_bien_dong` cũ trên PostgreSQL.
2. Tính chính xác `ton_truoc`, `thay_doi`, `ton_sau` (`ton_truoc = ton_sau - thay_doi`), khớp với `SLE`.
3. Phân loại rõ 4 nghiệp vụ chuẩn: `nhap_kho`, `kiem_ke`, `xuat_ban_giao`, `nhap_hang_hoan` (và `dieu_chinh_khac`
   nếu phát sinh chứng từ ngoài 4 nhóm chính).
4. Làm giàu theo lô (`0` N+1 query) từ chứng từ ERPNext (`Stock Entry`, `Delivery Note`, `Stock Reconciliation`)
   kết hợp nhật ký kiểm toán PostgreSQL (`inventory_commands`, `commerce_commands`, `order_erp_revisions`, `orders`).
5. CHỐNG BỊA DỮ LIỆU: Nếu chứng từ lịch sử không có bản ghi tác nhân/lý do bên CSKH, trả tường minh
   `nguoi_thuc_hien_cskh = None` và `erp_owner = sle.owner` (`nguon_nguoi_thuc_hien = 'erp_owner'`), tuyệt đối
   không tự gán tên nhân viên CSKH hoặc lý do giả tạo.
"""
from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from datetime import date
from typing import Any

from agent.commerce.kho_chung import _chuan_tap_chuoi, _chuyen_loi_erp_kho, _kiem_quyen_doc_kho
from agent.commerce.service import (
    LoiNghiepVuThuongMai,
    _giao_dich_pg_ngan,
    khang_dinh_khong_giu_pg_tx_qua_http,
    lay_nguon_erpnext_v2,
)
from agent.erp.loi_v2 import LoiPhanLoaiERP

TAP_LOAI_BIEN_DONG_HOP_LE = frozenset(
    {
        "nhap_kho",
        "kiem_ke",
        "xuat_ban_giao",
        "nhap_hang_hoan",
        "dieu_chinh_khac",
    }
)

NHAN_LOAI_BIEN_DONG: dict[str, str] = {
    "nhap_kho": "Nhập kho",
    "kiem_ke": "Kiểm kê kho",
    "xuat_ban_giao": "Xuất bàn giao đơn",
    "nhap_hang_hoan": "Nhập hàng hoàn",
    "dieu_chinh_khac": "Điều chỉnh khác",
}

_NGAY_ISO_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _kiem_ngay_iso_tuy_chon(gia_tri: str, *, ten_truong: str) -> str:
    s = (gia_tri or "").strip()
    if not s:
        return ""
    if not _NGAY_ISO_RE.match(s):
        raise LoiNghiepVuThuongMai(
            422,
            f"INVALID_{ten_truong.upper()}",
            f"Trường '{ten_truong}' phải theo định dạng YYYY-MM-DD (nhận {gia_tri!r}).",
        )
    try:
        date.fromisoformat(s)
    except ValueError as exc:
        raise LoiNghiepVuThuongMai(
            422,
            f"INVALID_{ten_truong.upper()}",
            f"Ngày '{gia_tri}' không hợp lệ.",
        ) from exc
    return s


def _lam_tron_so_luong(val: float) -> int | float:
    return int(round(val)) if abs(val - round(val)) <= 1e-6 else round(val, 6)


def _phan_loai_dong_sle(
    entry: Mapping[str, Any],
    *,
    se_doc: Mapping[str, Any] | None,
    dn_doc: Mapping[str, Any] | None,
    inv_cmd: Mapping[str, Any] | None,
) -> str:
    vtype = str(entry.get("voucher_type") or "").strip()
    thay_doi = float(entry.get("actual_qty") or 0.0)

    if vtype == "Stock Reconciliation":
        return "kiem_ke"

    if vtype == "Delivery Note":
        if dn_doc is not None and int(bool(dn_doc.get("is_return", 0))) == 1:
            return "nhap_hang_hoan"
        if thay_doi > 0:
            return "nhap_hang_hoan"
        return "xuat_ban_giao"

    if vtype == "Stock Entry":
        if inv_cmd is not None and str(inv_cmd.get("command_type") or "") == "stocktake":
            return "kiem_ke"
        remarks = str((se_doc or {}).get("remarks") or "").strip()
        if remarks.startswith("Kiểm kê kho CSKH"):
            return "kiem_ke"
        se_type = str((se_doc or {}).get("stock_entry_type") or (se_doc or {}).get("purpose") or "").strip()
        if se_type == "Material Receipt":
            return "nhap_kho"
        return "dieu_chinh_khac"

    return "dieu_chinh_khac"


async def _tai_metadata_kiem_toan_pg_cho_vouchers(
    voucher_nos: Sequence[str],
    cskh_order_codes_from_dn: Sequence[str],
) -> dict[str, Any]:
    """Batch đọc metadata kiểm toán trên PostgreSQL trong đúng 1 giao dịch đọc ngắn (`0` N+1)."""
    if not voucher_nos and not cskh_order_codes_from_dn:
        return {
            "inv_cmds": {},
            "comm_cmds": {},
            "revs_by_dn": {},
            "orders_by_code": {},
            "return_events_by_dn": {},
        }

    v_list = list(dict.fromkeys(v for v in voucher_nos if v))
    o_codes = list(dict.fromkeys(c for c in cskh_order_codes_from_dn if c))

    inv_map: dict[str, dict[str, Any]] = {}
    comm_map: dict[str, dict[str, Any]] = {}
    rev_map: dict[str, dict[str, Any]] = {}
    ord_code_map: dict[str, dict[str, Any]] = {}
    ret_ev_map: dict[str, dict[str, Any]] = {}

    async with _giao_dich_pg_ngan() as conn:
        if v_list:
            rows_inv = await conn.fetch(
                """
                SELECT id, command_type, erp_doc_name, reason, actor, created_at
                FROM inventory_commands
                WHERE erp_doc_name = ANY($1::text[])
                ORDER BY created_at DESC
                """,
                v_list,
            )
            for r in rows_inv:
                dn_k = str(r["erp_doc_name"])
                if dn_k not in inv_map:
                    inv_map[dn_k] = dict(r)

            rows_comm = await conn.fetch(
                """
                SELECT id, command_type, order_id, cskh_order_id, erp_doc_name, actor, canonical_payload, created_at
                FROM commerce_commands
                WHERE erp_doc_name = ANY($1::text[])
                ORDER BY created_at DESC
                """,
                v_list,
            )
            for r in rows_comm:
                dn_k = str(r["erp_doc_name"])
                if dn_k not in comm_map:
                    comm_map[dn_k] = dict(r)

            rows_rev = await conn.fetch(
                """
                SELECT delivery_note_name, order_id, cskh_order_id, sales_order_name, actor, reason, created_at
                FROM order_erp_revisions
                WHERE delivery_note_name = ANY($1::text[])
                ORDER BY revision_no DESC
                """,
                v_list,
            )
            for r in rows_rev:
                dn_k = str(r["delivery_note_name"])
                if dn_k not in rev_map:
                    rev_map[dn_k] = dict(r)

            rows_ev = await conn.fetch(
                """
                SELECT actor, detail, created_at
                FROM events
                WHERE kind IN ('kho.nhap_hoan', 'shipping.restocked')
                  AND (detail->>'return_delivery_note') = ANY($1::text[])
                ORDER BY created_at DESC
                """,
                v_list,
            )
            for r in rows_ev:
                pl = r["detail"] if isinstance(r["detail"], Mapping) else json.loads(str(r["detail"] or "{}"))
                rdn_k = str(pl.get("return_delivery_note") or "")
                if rdn_k and rdn_k not in ret_ev_map:
                    ret_ev_map[rdn_k] = {
                        "actor": r["actor"],
                        "ly_do": pl.get("ly_do") or pl.get("note") or pl.get("inspection_note"),
                        "ma_don": pl.get("ma_don") or pl.get("cskh_order_id"),
                    }

        all_codes = sorted(
            set(o_codes)
            | {str(x["cskh_order_id"]) for x in comm_map.values() if x.get("cskh_order_id")}
            | {str(x["cskh_order_id"]) for x in rev_map.values() if x.get("cskh_order_id")}
        )
        if all_codes:
            rows_ord = await conn.fetch(
                """
                SELECT id, ma_don, erp_ma_don, handoff_evidence_ref, handoff_verified_by
                FROM orders
                WHERE ma_don = ANY($1::text[])
                """,
                all_codes,
            )
            for r in rows_ord:
                ord_code_map[str(r["ma_don"])] = dict(r)

    return {
        "inv_cmds": inv_map,
        "comm_cmds": comm_map,
        "revs_by_dn": rev_map,
        "orders_by_code": ord_code_map,
        "return_events_by_dn": ret_ev_map,
    }


def _lam_giau_danh_sach_sle(
    entries: Sequence[Mapping[str, Any]],
    *,
    erp_docs: Mapping[str, Mapping[str, dict[str, Any]]],
    pg_meta: Mapping[str, Any],
    kho_hong: str,
) -> list[dict[str, Any]]:
    items_map = erp_docs["items"]
    se_map = erp_docs["stock_entries"]
    dn_map = erp_docs["delivery_notes"]
    inv_cmds = pg_meta["inv_cmds"]
    comm_cmds = pg_meta["comm_cmds"]
    revs_by_dn = pg_meta["revs_by_dn"]
    orders_by_code = pg_meta["orders_by_code"]
    return_events_by_dn = pg_meta["return_events_by_dn"]

    out: list[dict[str, Any]] = []
    for e in entries:
        ic = str(e.get("item_code") or "")
        wh = str(e.get("warehouse") or "")
        vtype = str(e.get("voucher_type") or "")
        vno = str(e.get("voucher_no") or "")

        thay_doi_raw = float(e.get("actual_qty") or 0.0)
        ton_sau_raw = float(e.get("qty_after_transaction") or 0.0)
        ton_truoc_raw = ton_sau_raw - thay_doi_raw

        it_doc = items_map.get(ic) or {}
        se_doc = se_map.get(vno) if vtype == "Stock Entry" else None
        dn_doc = dn_map.get(vno) if vtype == "Delivery Note" else None
        inv_cmd = inv_cmds.get(vno)
        comm_cmd = comm_cmds.get(vno)
        rev_dn = revs_by_dn.get(vno)
        ret_ev = return_events_by_dn.get(vno)

        loai = _phan_loai_dong_sle(e, se_doc=se_doc, dn_doc=dn_doc, inv_cmd=inv_cmd)

        # Phân giải mã đơn CSKH có thật (không suy diễn nếu chứng từ không gắn đơn)
        ma_don: str | None = None
        order_id_str: str | None = None
        if dn_doc and dn_doc.get("custom_cskh_order_id"):
            ma_don = str(dn_doc["custom_cskh_order_id"])
        elif comm_cmd and comm_cmd.get("cskh_order_id"):
            ma_don = str(comm_cmd["cskh_order_id"])
        elif rev_dn and rev_dn.get("cskh_order_id"):
            ma_don = str(rev_dn["cskh_order_id"])
        elif ret_ev and ret_ev.get("ma_don"):
            ma_don = str(ret_ev["ma_don"])

        if ma_don and ma_don in orders_by_code:
            order_id_str = str(orders_by_code[ma_don]["id"])
        elif comm_cmd and comm_cmd.get("order_id"):
            order_id_str = str(comm_cmd["order_id"])
        elif rev_dn and rev_dn.get("order_id"):
            order_id_str = str(rev_dn["order_id"])

        # Phân giải người thực hiện & lý do trung thực (tuyệt đối không bịa nếu không có dấu vết CSKH)
        actor_cskh: str | None = None
        ly_do: str | None = None
        if inv_cmd is not None:
            actor_cskh = str(inv_cmd["actor"])
            ly_do = str(inv_cmd["reason"])
        elif comm_cmd is not None:
            actor_cskh = str(comm_cmd["actor"])
            if rev_dn and rev_dn.get("reason"):
                ly_do = str(rev_dn["reason"])
            elif ma_don and ma_don in orders_by_code and orders_by_code[ma_don].get("handoff_evidence_ref"):
                ly_do = f"Bàn giao xuất kho ({orders_by_code[ma_don]['handoff_evidence_ref']})"
        elif rev_dn is not None:
            actor_cskh = str(rev_dn["actor"]) if rev_dn.get("actor") else None
            ly_do = str(rev_dn["reason"]) if rev_dn.get("reason") else None
        elif ret_ev is not None:
            actor_cskh = str(ret_ev["actor"]) if ret_ev.get("actor") else None
            ly_do = str(ret_ev["ly_do"]) if ret_ev.get("ly_do") else None

        if ly_do is None and se_doc is not None:
            rmk = str(se_doc.get("remarks") or "").strip()
            if rmk and rmk != "CSKH Controlled Stock Entry":
                ly_do = rmk

        erp_owner = str(
            e.get("owner")
            or (se_doc or {}).get("owner")
            or (dn_doc or {}).get("owner")
            or ""
        ).strip() or None

        la_kho_hong = bool((kho_hong and wh == kho_hong) or "WH_DAMAGED" in wh)
        out.append(
            {
                "sle_name": str(e.get("name") or ""),
                "posting_datetime": str(e.get("posting_datetime") or ""),
                "posting_date": str(e.get("posting_date") or ""),
                "posting_time": str(e.get("posting_time") or ""),
                "item_code": ic,
                "item_name": str(it_doc.get("item_name") or ic),
                "stock_uom": str(it_doc.get("stock_uom") or ""),
                "warehouse": wh,
                "is_damaged_warehouse": la_kho_hong,
                "loai_bien_dong": loai,
                "nhan_loai_bien_dong": NHAN_LOAI_BIEN_DONG.get(loai, loai),
                "ton_truoc": _lam_tron_so_luong(ton_truoc_raw),
                "thay_doi": _lam_tron_so_luong(thay_doi_raw),
                "ton_sau": _lam_tron_so_luong(ton_sau_raw),
                "valuation_rate": float(e.get("valuation_rate") or 0.0) if e.get("valuation_rate") is not None else None,
                "voucher_type": vtype,
                "voucher_no": vno,
                "ma_don": ma_don,
                "order_id": order_id_str,
                "return_against_delivery_note": str(dn_doc.get("return_against") or "") or None if dn_doc else None,
                "nguoi_thuc_hien_cskh": actor_cskh,
                "erp_owner": erp_owner,
                "nguon_nguoi_thuc_hien": "cskh_audit" if actor_cskh else ("erp_owner" if erp_owner else "unknown"),
                "ly_do": ly_do,
            }
        )
    return out


async def truy_van_so_bien_dong_kho(
    *,
    tu_khoa: str = "",
    item_code: str = "",
    warehouse: str = "",
    loai_bien_dong: Sequence[str] | str | None = None,
    chieu_bien_dong: str = "",
    tu_ngay: str = "",
    den_ngay: str = "",
    limit: int = 50,
    offset: int = 0,
    nguoi_thuc_hien: Mapping[str, Any] | None = None,
    caller_type: str = "staff",
    adapter: Any = None,
) -> dict[str, Any]:
    """Tra cứu Sổ biến động kho `SLE` phía server với tìm kiếm, lọc đa chiều và phân trang chính xác (`TK-11`, `D-INV-03`)."""
    _kiem_quyen_doc_kho(nguoi_thuc_hien, caller_type=caller_type)
    if isinstance(limit, bool) or limit < 1 or limit > 200:
        raise LoiNghiepVuThuongMai(422, "INVALID_PAGINATION_LIMIT", "Tham số limit phải nằm trong khoảng 1..200.")
    if isinstance(offset, bool) or offset < 0:
        raise LoiNghiepVuThuongMai(422, "INVALID_PAGINATION_OFFSET", "Tham số offset không được âm.")

    ngay_tu = _kiem_ngay_iso_tuy_chon(tu_ngay, ten_truong="tu_ngay")
    ngay_den = _kiem_ngay_iso_tuy_chon(den_ngay, ten_truong="den_ngay")
    if ngay_tu and ngay_den and ngay_den < ngay_tu:
        raise LoiNghiepVuThuongMai(422, "INVALID_DATE_RANGE", "Ngày kết thúc không được nhỏ hơn ngày bắt đầu.")

    tap_loai = {x.lower() for x in _chuan_tap_chuoi(loai_bien_dong)}
    for lv in tap_loai:
        if lv not in TAP_LOAI_BIEN_DONG_HOP_LE:
            raise LoiNghiepVuThuongMai(
                422,
                "INVALID_MOVEMENT_TYPE_FILTER",
                f"Loại biến động kho không hợp lệ: {lv!r}.",
            )

    chieu_sach = (chieu_bien_dong or "").strip().lower()
    if chieu_sach in {"all", "tat_ca"}:
        chieu_sach = ""
    if chieu_sach not in {"", "tang", "giam", "in", "out"}:
        raise LoiNghiepVuThuongMai(
            422,
            "INVALID_MOVEMENT_DIRECTION_FILTER",
            f"Chiều biến động không hợp lệ: {chieu_bien_dong!r} (chỉ nhận 'tang'/'giam' hoặc 'in'/'out').",
        )

    erp = await lay_nguon_erpnext_v2(adapter)
    try:
        kho_hong = await erp.lay_kho_hang_hong()
    except LoiPhanLoaiERP:
        kho_hong = erp._ma_kho_hong or ""

    tk = (tu_khoa or "").strip()
    ic_exact = (item_code or "").strip()
    wh_exact = (warehouse or "").strip()

    # Tối ưu thu hẹp voucher_types trên ERPNext khi lọc theo loại biến động
    voucher_types_filter: list[str] | None = None
    if tap_loai and "dieu_chinh_khac" not in tap_loai:
        vts: set[str] = set()
        if "nhap_kho" in tap_loai:
            vts.add("Stock Entry")
        if "kiem_ke" in tap_loai:
            vts.update({"Stock Reconciliation", "Stock Entry"})
        if "xuat_ban_giao" in tap_loai or "nhap_hang_hoan" in tap_loai:
            vts.add("Delivery Note")
        voucher_types_filter = sorted(vts)

    # Nếu có từ khóa (SKU, tên sản phẩm, mã chứng từ, mã đơn) hoặc lọc theo phân loại nghiệp vụ con
    # (vd `Stock Entry` vừa có `nhap_kho` vừa có `kiem_ke`, `Delivery Note` vừa có `xuat_ban_giao` vừa có `nhap_hang_hoan`),
    # cần đọc tập SLE khớp điều kiện cơ sở rồi làm giàu & lọc chính xác trước khi cắt trang để `total` luôn đúng 100%.
    can_loc_sau_lam_giau = bool(tk or tap_loai or chieu_sach)

    khang_dinh_khong_giu_pg_tx_qua_http("truy_van_so_bien_dong_kho")
    try:
        sle_kq = await erp.tra_cuu_bien_dong_kho_sle_v2(
            item_code=ic_exact,
            warehouse=wh_exact,
            voucher_types=voucher_types_filter,
            tu_ngay=ngay_tu,
            den_ngay=ngay_den,
            fetch_all=can_loc_sau_lam_giau,
            limit=limit,
            offset=offset,
        )
        raw_entries = sle_kq["entries"]
        erp_docs = await erp.doc_chung_tu_goc_cho_sle_hang_loat_v2(raw_entries)
    except LoiPhanLoaiERP as exc:
        raise _chuyen_loi_erp_kho(exc) from exc

    vnos = [str(e.get("voucher_no") or "") for e in raw_entries if e.get("voucher_no")]
    dn_order_codes = [
        str(d.get("custom_cskh_order_id") or "")
        for d in erp_docs["delivery_notes"].values()
        if d.get("custom_cskh_order_id")
    ]
    pg_meta = await _tai_metadata_kiem_toan_pg_cho_vouchers(vnos, dn_order_codes)
    enriched = _lam_giau_danh_sach_sle(
        raw_entries,
        erp_docs=erp_docs,
        pg_meta=pg_meta,
        kho_hong=kho_hong,
    )

    if not can_loc_sau_lam_giau:
        return {
            "ok": True,
            "entries": enriched,
            "total": int(sle_kq["total"]),
            "limit": limit,
            "offset": offset,
        }

    tk_low = tk.lower()
    filtered: list[dict[str, Any]] = []
    for row in enriched:
        if tap_loai and row["loai_bien_dong"] not in tap_loai:
            continue
        if chieu_sach in {"tang", "in"} and float(row["thay_doi"] or 0) <= 0:
            continue
        if chieu_sach in {"giam", "out"} and float(row["thay_doi"] or 0) >= 0:
            continue
        if tk_low:
            haystack = " ".join(
                str(x or "")
                for x in (
                    row["item_code"],
                    row["item_name"],
                    row["voucher_no"],
                    row["ma_don"],
                    row["ly_do"],
                )
            ).lower()
            if tk_low not in haystack:
                continue
        filtered.append(row)

    return {
        "ok": True,
        "entries": filtered[offset : offset + limit],
        "total": len(filtered),
        "limit": limit,
        "offset": offset,
    }
