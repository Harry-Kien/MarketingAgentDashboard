"""
Dịch vụ truy vấn Tồn kho tổng quan, 4 thẻ KPI toàn tập và Chi tiết tồn kho theo SKU (`WP-CM-08` — Mục 4.1).

NGUYÊN TẮC BẤT BIẾN (`TK-01`, `TK-02`, `TK-03`, `DS-02`, `INV-11`, `INV-14`, `INV-18`)
-------------------------------------------------------------------------------------
1. Đọc 100% tồn kho thực tế, giữ hàng (`SRE`), khóa kiểm kê (`Stock Hold`) và giá bán hiệu lực từ
   ERPNext qua `NguonErpNext` — tuyệt đối KHÔNG đọc bảng `ton_kho` PostgreSQL cũ và KHÔNG fallback
   sang `data/catalog.json` khi ERPNext lỗi hoặc mất kết nối (`503` fail-closed).
2. 4 thẻ KPI của module Kho luôn được tính trên TOÀN BỘ TẬP DỮ LIỆU tại kho bán hàng chuẩn `WH_MAIN`
   (không tính trên riêng trang hiện tại và tuyệt đối không cộng tồn kho hàng hỏng `WH_DAMAGED`):
   - `tong_sku_kho`: Tổng mặt hàng quản lý tồn kho (`is_stock_item = 1`).
   - `het_kha_dung`: Mặt hàng `dang_ban`, đã có `Bin`, KHÔNG đang `Stock Hold`, và `available_for_sale == 0`
     (tách bạch với `so_sku_chua_co_bin` để không nhầm lẫn chưa phát sinh `Bin` với tồn `0`).
   - `dang_khoa_ton`: Mặt hàng đang bật `Stock Hold` (`hold_active == True`) tại `WH_MAIN`.
   - `gia_tri_ton_uoc_tinh_vnd`: `SUM(actual_qty * gia_ban_vnd)` tại `WH_MAIN` cho các SKU có giá bán hợp lệ;
     tách riêng `so_sku_chua_co_gia` và `so_sku_co_ton_chua_co_gia`, tuyệt đối không mặc định thiếu giá thành `0đ`.
3. Không giữ giao dịch PostgreSQL qua bất kỳ lời gọi HTTP nào tới ERPNext (`D-02`).
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from agent.commerce.service import (
    LoiNghiepVuThuongMai,
    _giao_dich_pg_ngan,
    khang_dinh_khong_giu_pg_tx_qua_http,
    lay_nguon_erpnext_v2,
)
from agent.core import xac_thuc
from agent.erp.loi_v2 import LoiPhanLoaiERP
from agent.erp.thuong_mai_v2 import CHUA_GAN_THUONG_HIEU


def _kiem_quyen_doc_kho(
    nguoi: Mapping[str, Any] | None,
    *,
    caller_type: str,
) -> None:
    if caller_type == "staff":
        if not nguoi or not xac_thuc.duoc_phep(dict(nguoi), "kho.doc"):
            raise LoiNghiepVuThuongMai(
                403,
                "PERMISSION_DENIED",
                "Tài khoản không có quyền xem dữ liệu tồn kho (kho.doc).",
                chi_tiet={"required_permission": "kho.doc"},
            )
    elif caller_type not in {"system", "ai_tool"}:
        raise LoiNghiepVuThuongMai(403, "INVALID_CALLER_TYPE", f"caller_type không hợp lệ: {caller_type!r}")


def _chuyen_loi_erp_kho(exc: LoiPhanLoaiERP) -> LoiNghiepVuThuongMai:
    ma_http = int(exc.http_status or 503)
    if exc.ket_qua_chua_xac_dinh:
        ma_http = 504
    elif ma_http < 400:
        ma_http = 503
    return LoiNghiepVuThuongMai(
        ma_http,
        exc.ma_loi,
        exc.thong_diep,
        trang_thai_giao_dich=exc.sang_trang_thai_giao_dich(),
        chi_tiet=exc.sang_dict(),
    )


def _chuan_tap_chuoi(ds: Sequence[str] | str | None) -> list[str]:
    if ds is None:
        return []
    nguon = [ds] if isinstance(ds, str) else list(ds)
    out: list[str] = []
    seen: set[str] = set()
    for x in nguon:
        for phan in str(x or "").split(","):
            s = phan.strip()
            if s and s not in seen:
                seen.add(s)
                out.append(s)
    return out


def _tinh_4_kpi_toan_tap(items_wh_main: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """Tính 4 thẻ KPI tồn kho trên toàn bộ tập mặt hàng `is_stock_item=1` tại `WH_MAIN` (`TK-02`)."""
    tong_sku_kho = len(items_wh_main)
    het_kha_dung = 0
    dang_khoa_ton = 0
    so_sku_chua_co_bin = 0
    so_sku_chua_co_gia = 0
    so_sku_co_ton_chua_co_gia = 0
    so_sku_dang_giu_hang = 0
    gia_tri_ton_uoc_tinh_vnd = 0

    for sp in items_wh_main:
        co_bin = bool(sp.get("co_bin"))
        co_gia = bool(sp.get("co_gia")) and sp.get("gia_ban_vnd") is not None
        hold_active = bool(sp.get("hold_active"))
        dang_ban = str(sp.get("trang_thai_kinh_doanh") or "") == "dang_ban"
        actual_qty = float(sp.get("actual_qty") or 0.0)
        reserved_qty = float(sp.get("reserved_stock") or 0.0)
        avail_qty = float(sp.get("available_for_sale") or 0.0)

        if not co_bin:
            so_sku_chua_co_bin += 1
        if not co_gia:
            so_sku_chua_co_gia += 1
            if co_bin and actual_qty > 0:
                so_sku_co_ton_chua_co_gia += 1

        if hold_active:
            dang_khoa_ton += 1
        if reserved_qty > 0:
            so_sku_dang_giu_hang += 1

        # Mặt hàng hết khả dụng: đang kinh doanh, đã có Bin, không bị khóa kiểm kê, nhưng tồn khả dụng = 0
        if dang_ban and co_bin and not hold_active and avail_qty <= 0.0:
            het_kha_dung += 1

        # Giá trị tồn ước tính theo giá bán lẻ: chỉ cộng SKU tại WH_MAIN có Bin, actual_qty > 0 và có giá hợp lệ
        if co_bin and actual_qty > 0 and co_gia:
            gia_ban = int(sp["gia_ban_vnd"])
            gia_tri_ton_uoc_tinh_vnd += int(round(actual_qty * gia_ban))

    return {
        "tong_sku_kho": tong_sku_kho,
        "het_kha_dung": het_kha_dung,
        "dang_khoa_ton": dang_khoa_ton,
        "gia_tri_ton_uoc_tinh_vnd": gia_tri_ton_uoc_tinh_vnd,
        "so_sku_chua_co_gia": so_sku_chua_co_gia,
        "so_sku_co_ton_chua_co_gia": so_sku_co_ton_chua_co_gia,
        "so_sku_chua_co_bin": so_sku_chua_co_bin,
        "so_sku_dang_giu_hang": so_sku_dang_giu_hang,
        "cong_thuc_gia_tri_ton": "SUM(actual_qty * gia_ban_vnd) tại WH_MAIN cho các SKU có giá bán hợp lệ",
    }


def _khop_bo_loc_kho(
    sp: Mapping[str, Any],
    *,
    tu_khoa_thuong: str,
    tap_nhom: set[str],
    tap_thuong_hieu: set[str],
    tap_kinh_doanh: set[str],
    tap_ton: set[str],
    tap_gia: set[str],
) -> bool:
    if tu_khoa_thuong:
        ma = str(sp.get("item_code") or "").lower()
        ten = str(sp.get("item_name") or "").lower()
        if tu_khoa_thuong not in ma and tu_khoa_thuong not in ten:
            return False

    if tap_nhom and str(sp.get("item_group") or "") not in tap_nhom:
        return False

    if tap_thuong_hieu:
        brand = str(sp.get("brand") or "").strip()
        chon_rong = CHUA_GAN_THUONG_HIEU in tap_thuong_hieu
        chon_cu_the = tap_thuong_hieu - {CHUA_GAN_THUONG_HIEU}
        if not ((chon_rong and not brand) or (bool(brand) and brand in chon_cu_the)):
            return False

    if tap_kinh_doanh and str(sp.get("trang_thai_kinh_doanh") or "") not in tap_kinh_doanh:
        return False

    if tap_gia:
        tt_gia = "co_gia" if bool(sp.get("co_gia")) else "chua_co_gia"
        if tt_gia not in tap_gia:
            return False

    if tap_ton:
        co_bin = bool(sp.get("co_bin"))
        hold = bool(sp.get("hold_active"))
        avail = float(sp.get("available_for_sale") or 0.0)
        res = float(sp.get("reserved_stock") or 0.0)
        nhan: set[str] = set()
        if hold:
            nhan.add("dang_khoa_kiem_ke")
        if not co_bin:
            nhan.add("chua_co_bin")
        else:
            if not hold and avail > 0:
                nhan.add("con_hang")
                if 1 <= int(round(avail)) <= 10:
                    nhan.add("sap_het")
            if not hold and avail <= 0:
                nhan.add("het_hang")
        if res > 0:
            nhan.add("dang_giu_hang")
        if not (nhan & tap_ton):
            return False

    return True


async def lay_bo_chon_kho(
    *,
    nguoi_thuc_hien: Mapping[str, Any] | None = None,
    caller_type: str = "staff",
    adapter: Any = None,
) -> dict[str, Any]:
    """Đọc danh sách kho hoạt động & danh mục bộ lọc cho module Kho (`TK-01`)."""
    _kiem_quyen_doc_kho(nguoi_thuc_hien, caller_type=caller_type)
    erp = await lay_nguon_erpnext_v2(adapter)
    khang_dinh_khong_giu_pg_tx_qua_http("lay_bo_chon_kho")

    try:
        kho_hong = await erp.lay_kho_hang_hong()
    except LoiPhanLoaiERP:
        kho_hong = erp._ma_kho_hong or ""

    try:
        ds_kho = await erp.danh_sach_kho(chi_kho_la=True)
        ds_nhom = await erp.danh_sach_nhom_san_pham()
        ds_th = await erp.danh_sach_thuong_hieu(limit=200)
    except LoiPhanLoaiERP as exc:
        raise _chuyen_loi_erp_kho(exc) from exc

    kho_chinh = erp._ma_kho
    out_kho: list[dict[str, Any]] = []
    for w in ds_kho:
        ten = str(w.get("name") or "")
        la_hong = bool((kho_hong and ten == kho_hong) or str(w.get("warehouse_name") or "") == "WH_DAMAGED")
        out_kho.append(
            {
                "name": ten,
                "warehouse_name": str(w.get("warehouse_name") or ten),
                "company": str(w.get("company") or ""),
                "is_main_sellable": ten == kho_chinh,
                "is_damaged": la_hong,
                "read_only": la_hong,
                "allow_normal_receipt": ten == kho_chinh and not la_hong,
                "allow_stocktake": not la_hong,
            }
        )

    return {
        "ok": True,
        "default_warehouse": kho_chinh,
        "damaged_warehouse": kho_hong or None,
        "price_list": erp._pricelist,
        "warehouses": out_kho,
        "item_groups": [
            {
                "name": str(g.get("name") or ""),
                "item_group_name": str(g.get("item_group_name") or g.get("name") or ""),
                "is_group": bool(int(g.get("is_group") or 0)),
            }
            for g in ds_nhom
            if g.get("name")
        ],
        "brands": [str(b.get("name") or b.get("brand") or "") for b in ds_th if b.get("name") or b.get("brand")],
    }


async def lay_danh_sach_ton_kho(
    *,
    tu_khoa: str = "",
    warehouse: str | None = None,
    price_list: str | None = None,
    item_groups: Sequence[str] | str | None = None,
    brands: Sequence[str] | str | None = None,
    trang_thai_kinh_doanh: Sequence[str] | str | None = None,
    tinh_trang_ton: Sequence[str] | str | None = None,
    tinh_trang_gia: Sequence[str] | str | None = None,
    limit: int = 20,
    offset: int = 0,
    nguoi_thuc_hien: Mapping[str, Any] | None = None,
    caller_type: str = "staff",
    adapter: Any = None,
) -> dict[str, Any]:
    """Danh sách tồn kho phân trang phía server kèm 4 thẻ KPI tính trên toàn tập tại `WH_MAIN` (`TK-01`, `TK-02`)."""
    _kiem_quyen_doc_kho(nguoi_thuc_hien, caller_type=caller_type)
    if isinstance(limit, bool) or limit < 1 or limit > 200:
        raise LoiNghiepVuThuongMai(422, "INVALID_PAGINATION_LIMIT", "Tham số limit phải nằm trong khoảng 1..200.")
    if isinstance(offset, bool) or offset < 0:
        raise LoiNghiepVuThuongMai(422, "INVALID_PAGINATION_OFFSET", "Tham số offset không được âm.")

    tap_nhom = set(_chuan_tap_chuoi(item_groups))
    tap_th = set(_chuan_tap_chuoi(brands))
    tap_kd = {x.lower() for x in _chuan_tap_chuoi(trang_thai_kinh_doanh)}
    tap_ton = {x.lower() for x in _chuan_tap_chuoi(tinh_trang_ton)}
    tap_gia = {x.lower() for x in _chuan_tap_chuoi(tinh_trang_gia)}

    for v in tap_kd:
        if v not in {"dang_ban", "ngung_ban"}:
            raise LoiNghiepVuThuongMai(422, "INVALID_BUSINESS_STATUS_FILTER", f"Trạng thái kinh doanh không hợp lệ: {v!r}.")
    for v in tap_ton:
        if v not in {"con_hang", "sap_het", "het_hang", "dang_giu_hang", "dang_khoa_kiem_ke", "chua_co_bin"}:
            raise LoiNghiepVuThuongMai(422, "INVALID_STOCK_STATE_FILTER", f"Bộ lọc tồn kho không hợp lệ: {v!r}.")
    for v in tap_gia:
        if v not in {"co_gia", "chua_co_gia"}:
            raise LoiNghiepVuThuongMai(422, "INVALID_PRICE_STATE_FILTER", f"Bộ lọc tình trạng giá không hợp lệ: {v!r}.")

    erp = await lay_nguon_erpnext_v2(adapter)
    kho_chinh = erp._ma_kho
    kho_xem = (warehouse or kho_chinh).strip()
    bang_gia = (price_list or erp._pricelist).strip()

    khang_dinh_khong_giu_pg_tx_qua_http("lay_danh_sach_ton_kho")
    try:
        tong_quan_xem = await erp.doc_tong_quan_ton_kho_v2(warehouse=kho_xem, price_list=bang_gia)
        if kho_xem == kho_chinh:
            tong_quan_chinh = tong_quan_xem
        else:
            # Khi người vận hành chuyển sang đối soát kho hàng hỏng WH_DAMAGED, 4 thẻ KPI vẫn cố định
            # trên toàn bộ kho bán hàng WH_MAIN để tuyệt đối không cộng hàng hỏng vào giá trị tồn bán được.
            tong_quan_chinh = await erp.doc_tong_quan_ton_kho_v2(warehouse=kho_chinh, price_list=bang_gia)
    except LoiPhanLoaiERP as exc:
        raise _chuyen_loi_erp_kho(exc) from exc

    kpis = _tinh_4_kpi_toan_tap(tong_quan_chinh["items"])
    tk_thuong = (tu_khoa or "").strip().lower()
    khop = [
        sp
        for sp in tong_quan_xem["items"]
        if _khop_bo_loc_kho(
            sp,
            tu_khoa_thuong=tk_thuong,
            tap_nhom=tap_nhom,
            tap_thuong_hieu=tap_th,
            tap_kinh_doanh=tap_kd,
            tap_ton=tap_ton,
            tap_gia=tap_gia,
        )
    ]

    trang = khop[offset : offset + limit]
    items_out: list[dict[str, Any]] = []
    for sp in trang:
        co_bin = bool(sp.get("co_bin"))
        co_gia = bool(sp.get("co_gia")) and sp.get("gia_ban_vnd") is not None
        actual_qty = sp["actual_qty"]
        gia_ban = sp["gia_ban_vnd"]
        gia_tri_dong = (
            int(round(float(actual_qty) * int(gia_ban)))
            if (co_bin and not sp["is_damaged_warehouse"] and co_gia and float(actual_qty) > 0)
            else None
        )
        items_out.append(
            {
                **sp,
                # Hiển thị tường minh chưa có Bin vs tồn 0; không trả ước tính tiền khi thiếu giá hoặc ở kho hỏng
                "gia_tri_ton_dong_vnd": gia_tri_dong,
            }
        )

    return {
        "ok": True,
        "warehouse": tong_quan_xem["warehouse"],
        "main_warehouse": kho_chinh,
        "is_damaged_warehouse": bool(tong_quan_xem["is_damaged_warehouse"]),
        "read_only_warehouse": bool(tong_quan_xem["is_damaged_warehouse"]),
        "price_list": bang_gia,
        "as_of_date": tong_quan_xem["as_of_date"],
        "kpis": kpis,
        "items": items_out,
        "total": len(khop),
        "limit": limit,
        "offset": offset,
    }


async def lay_chi_tiet_ton_kho_sku(
    item_code: str,
    *,
    warehouse: str | None = None,
    price_list: str | None = None,
    sle_limit: int = 20,
    nguoi_thuc_hien: Mapping[str, Any] | None = None,
    caller_type: str = "staff",
    adapter: Any = None,
) -> dict[str, Any]:
    """Chi tiết tồn kho theo SKU (`TK-03`, `D-INV-04`): 3 chỉ số `WH_MAIN`, tồn `WH_DAMAGED`, `SRE` theo đơn, `Stock Hold` và `SLE`."""
    from agent.commerce.kho_bien_dong import truy_van_so_bien_dong_kho

    _kiem_quyen_doc_kho(nguoi_thuc_hien, caller_type=caller_type)
    ma = (item_code or "").strip()
    if not ma:
        raise LoiNghiepVuThuongMai(422, "MISSING_ITEM_CODE", "Thiếu mã sản phẩm (item_code).")

    erp = await lay_nguon_erpnext_v2(adapter)
    kho_chinh = (warehouse or erp._ma_kho).strip()
    bang_gia = (price_list or erp._pricelist).strip()

    khang_dinh_khong_giu_pg_tx_qua_http(f"lay_chi_tiet_ton_kho_sku({ma})")
    try:
        sp_doc = await erp.chi_tiet_san_pham_v2(
            ma,
            warehouse=kho_chinh,
            price_list=bang_gia,
            bao_gom_tu_van_sp10=False,
        )
        ton_chinh = await erp.get_sellable_stock(ma, warehouse=kho_chinh)
        bin_chinh = await erp.doc_bin_chi_tiet(ma, warehouse=kho_chinh)
        ds_sre = await erp.danh_sach_giu_hang_sre(item_code=ma, warehouse=kho_chinh, chi_dang_hieu_luc=True)

        kho_hong = ""
        bin_hong: dict[str, Any] | None = None
        try:
            kho_hong = await erp.lay_kho_hang_hong()
            if kho_hong:
                bin_hong = await erp.doc_bin_chi_tiet(ma, warehouse=kho_hong)
        except LoiPhanLoaiERP:
            kho_hong = ""

        su_kien_hold: dict[str, Any] | None = None
        if ton_chinh.get("hold_active") and ton_chinh.get("hold_event_name"):
            su_kien_hold = await erp.doc_su_kien_chenh_lech_kho_v2(str(ton_chinh["hold_event_name"]))
    except LoiPhanLoaiERP as exc:
        raise _chuyen_loi_erp_kho(exc) from exc

    # Làm giàu danh sách SRE với mã đơn CSKH & lấy bằng chứng kiểm kê hợp lệ mới nhất từ PostgreSQL (1 PG TX ngắn)
    so_names = sorted({str(s.get("voucher_no") or "") for s in ds_sre if s.get("voucher_no")})
    map_don_theo_so: dict[str, dict[str, Any]] = {}
    bang_chung_hop_le: dict[str, Any] | None = None

    async with _giao_dich_pg_ngan() as conn:
        if so_names:
            rows_rev = await conn.fetch(
                """
                SELECT r.sales_order_name, o.id AS order_id, o.ma_don,
                       o.trang_thai_thuong_mai, o.trang_thai_giu_hang, o.trang_thai_van_chuyen,
                       o.khach_ten, o.created_at
                FROM order_erp_revisions r
                JOIN orders o ON o.id = r.order_id
                WHERE r.sales_order_name = ANY($1::text[])
                ORDER BY r.is_active DESC, r.revision_no DESC
                """,
                so_names,
            )
            for rr in rows_rev:
                so_k = str(rr["sales_order_name"])
                if so_k not in map_don_theo_so:
                    map_don_theo_so[so_k] = {
                        "order_id": str(rr["order_id"]),
                        "ma_don": str(rr["ma_don"]),
                        "trang_thai_thuong_mai": str(rr["trang_thai_thuong_mai"]),
                        "trang_thai_giu_hang": str(rr["trang_thai_giu_hang"]),
                        "trang_thai_van_chuyen": str(rr["trang_thai_van_chuyen"]),
                        "khach_ten": rr["khach_ten"],
                        "created_at": rr["created_at"].isoformat() if rr["created_at"] else None,
                    }
            con_thieu = [s for s in so_names if s not in map_don_theo_so]
            if con_thieu:
                rows_ord = await conn.fetch(
                    """
                    SELECT id AS order_id, ma_don, erp_ma_don,
                           trang_thai_thuong_mai, trang_thai_giu_hang, trang_thai_van_chuyen,
                           khach_ten, created_at
                    FROM orders
                    WHERE erp_ma_don = ANY($1::text[])
                    """,
                    con_thieu,
                )
                for ro in rows_ord:
                    map_don_theo_so[str(ro["erp_ma_don"])] = {
                        "order_id": str(ro["order_id"]),
                        "ma_don": str(ro["ma_don"]),
                        "trang_thai_thuong_mai": str(ro["trang_thai_thuong_mai"]),
                        "trang_thai_giu_hang": str(ro["trang_thai_giu_hang"]),
                        "trang_thai_van_chuyen": str(ro["trang_thai_van_chuyen"]),
                        "khach_ten": ro["khach_ten"],
                        "created_at": ro["created_at"].isoformat() if ro["created_at"] else None,
                    }

        ev_row = await conn.fetchrow(
            """
            SELECT evidence_ref, verified_counted_qty, reserved_stock_at_check, delta_qty,
                   movement_voucher_created, erp_doc_type, erp_doc_name,
                   hold_active_context, hold_event_name_context, latest_sle_name,
                   reason, actor, created_at
            FROM stocktake_evidences
            WHERE item_code = $1 AND warehouse = $2 AND status = 'valid'
            ORDER BY created_at DESC
            LIMIT 1
            """,
            ma,
            kho_chinh,
        )
        if ev_row is not None:
            bang_chung_hop_le = {
                "evidence_ref": str(ev_row["evidence_ref"]),
                "verified_counted_qty": int(ev_row["verified_counted_qty"]),
                "reserved_stock_at_check": int(ev_row["reserved_stock_at_check"]),
                "delta_qty": int(ev_row["delta_qty"]),
                "movement_voucher_created": bool(ev_row["movement_voucher_created"]),
                "erp_doc_type": ev_row["erp_doc_type"],
                "erp_doc_name": ev_row["erp_doc_name"],
                "hold_active_context": bool(ev_row["hold_active_context"]),
                "hold_event_name_context": ev_row["hold_event_name_context"],
                "latest_sle_name": ev_row["latest_sle_name"],
                "reason": ev_row["reason"],
                "actor": ev_row["actor"],
                "created_at": ev_row["created_at"].isoformat(),
            }

    sre_chi_tiet: list[dict[str, Any]] = []
    for s in ds_sre:
        so_no = str(s.get("voucher_no") or "")
        don_info = map_don_theo_so.get(so_no)
        con_giu = max(0.0, float(s.get("reserved_qty") or 0.0) - float(s.get("delivered_qty") or 0.0))
        sre_chi_tiet.append(
            {
                "sre_name": str(s.get("name") or ""),
                "sales_order": so_no,
                "reserved_qty": int(round(float(s.get("reserved_qty") or 0.0))),
                "delivered_qty": int(round(float(s.get("delivered_qty") or 0.0))),
                "active_reserved_qty": int(round(con_giu)),
                "status": str(s.get("status") or ""),
                "creation": str(s.get("creation") or ""),
                "cskh_order": don_info,
            }
        )

    lich_su_sle = await truy_van_so_bien_dong_kho(
        item_code=ma,
        limit=max(1, min(int(sle_limit), 100)),
        offset=0,
        nguoi_thuc_hien=nguoi_thuc_hien,
        caller_type=caller_type,
        adapter=erp,
    )

    damaged_actual = float(bin_hong.get("actual_qty") or 0.0) if bin_hong is not None else 0.0
    return {
        "ok": True,
        "item": {
            "item_code": ma,
            "item_name": sp_doc["item_name"],
            "item_group": sp_doc["item_group"],
            "brand": sp_doc["brand"],
            "stock_uom": sp_doc["stock_uom"],
            "image": sp_doc["image"],
            "disabled": sp_doc["disabled"],
            "is_sales_item": sp_doc["is_sales_item"],
            "co_gia": sp_doc["co_gia"],
            "gia_ban_vnd": sp_doc["gia_ban_vnd"],
            "bang_gia": sp_doc["bang_gia"],
            "trang_thai_thuong_mai": sp_doc["trang_thai_thuong_mai"],
            "canh_bao_thuong_mai": sp_doc["canh_bao_thuong_mai"],
        },
        "main_warehouse_stock": {
            "warehouse": kho_chinh,
            "co_bin": bin_chinh is not None,
            "actual_qty": int(round(float(ton_chinh["actual_qty"]))),
            "reserved_stock": int(round(float(ton_chinh["reserved_stock"]))),
            "available_for_sale": int(round(float(ton_chinh["available_for_sale"]))),
            "valuation_rate": float(bin_chinh.get("valuation_rate") or 0.0) if bin_chinh is not None else None,
            "sellable": bool(ton_chinh["sellable"]),
            "stock_state": str(ton_chinh["stock_state"]),
            "hold_active": bool(ton_chinh["hold_active"]),
            "hold_event_name": ton_chinh.get("hold_event_name"),
        },
        "damaged_warehouse_stock": {
            "warehouse": kho_hong or None,
            "co_bin": bin_hong is not None,
            "actual_qty": int(round(damaged_actual)),
            "available_for_sale": 0,
            "sellable": False,
            "read_only": True,
        },
        "active_reservations": sre_chi_tiet,
        "stock_hold_detail": su_kien_hold,
        "latest_valid_stocktake_evidence": bang_chung_hop_le,
        "recent_movements": lich_su_sle["entries"],
        "recent_movements_total": lich_su_sle["total"],
    }
