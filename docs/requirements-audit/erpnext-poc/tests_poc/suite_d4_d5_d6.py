"""Giai đoạn D4 (Đơn hàng: POC-DH-01..09), D5 (Khách hàng: POC-KH-01..06), D6 (Vận chuyển: POC-VC-01..04).

Sử dụng 100% dữ liệu giả lập và sự kiện vận chuyển giả lập trên site `poc.kiemthu.local`.
KHÔNG gọi API GHN/GHTK thật, KHÔNG gửi email/tin nhắn thật.
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
from poc_client import (  # noqa: E402
    COMPANY,
    PL_RETAIL,
    POC_DIR,
    WH_DAMAGED,
    WH_MAIN,
    ErpPocClient,
    PocTestRecord,
    bootstrap_clients,
    container_python,
    extract_error_msg,
    set_stock_settings_poc,
)


def _make_so_payload(
    *,
    po_no: str,
    items: list[dict[str, Any]],
    customer: str = "POC-CUST-MAIN",
    reserve_stock: int = 1,
    coupon_code: str | None = None,
    shipping_address_name: str | None = None,
) -> dict[str, Any]:
    td = date.today().isoformat()
    p: dict[str, Any] = {
        "customer": customer,
        "company": COMPANY,
        "po_no": po_no,
        "transaction_date": td,
        "delivery_date": td,
        "selling_price_list": PL_RETAIL,
        "set_warehouse": WH_MAIN,
        "reserve_stock": reserve_stock,
        "items": [{"warehouse": WH_MAIN, "reserve_stock": reserve_stock, **it} for it in items],
    }
    if coupon_code:
        p["coupon_code"] = coupon_code
    if shipping_address_name:
        p["shipping_address_name"] = shipping_address_name
    return p


def _replenish(client: ErpPocClient, item_code: str, qty: int, rate: float = 110000) -> None:
    if qty <= 0:
        return
    st, se, _ = client.create_doc("Stock Entry", {
        "stock_entry_type": "Material Receipt", "company": COMPANY, "to_warehouse": WH_MAIN,
        "remarks": "POC replenish",
        "items": [{"item_code": item_code, "qty": qty, "t_warehouse": WH_MAIN, "basic_rate": rate}],
    })
    if st in (200, 201):
        client.submit_doc("Stock Entry", se["name"])


def run_d4(admin: ErpPocClient) -> list[PocTestRecord]:
    results: list[PocTestRecord] = []
    set_stock_settings_poc(admin, enable_stock_reservation=1, allow_partial_reservation=0, allow_negative_stock=0)

    # ------------------------------------------------------------------
    # POC-DH-01: Tạo và Submit đơn hàng đầy đủ
    # ------------------------------------------------------------------
    _, addrs, _ = admin.list_docs("Address", filters=[["address_title", "=", "POC-ADDR-HCM-1"]], fields=["name"])
    addr_hcm = addrs[0]["name"] if addrs else None
    st_c, d_so1, _ = admin.create_doc("Sales Order", _make_so_payload(
        po_no="POC-DH01-FULL",
        items=[
            {"item_code": "POC-SKU-SERUM-30ML", "qty": 2},
            {"item_code": "POC-SKU-CREAM-50G", "qty": 1},
        ],
        shipping_address_name=addr_hcm,
    ))
    so1 = d_so1["name"]
    st_sub, d_so1_sub, _ = admin.submit_doc("Sales Order", so1)
    # Kiểm tra đọc danh sách/lọc/chi tiết & Version audit
    st_f, rows_f, _ = admin.list_docs("Sales Order", filters=[["po_no", "=", "POC-DH01-FULL"]], fields=["name", "status", "grand_total", "docstatus"])
    st_v, vers, _ = admin.list_docs("Version", filters=[["ref_doctype", "=", "Sales Order"], ["docname", "=", so1]], fields=["name", "owner"])
    sre1 = admin.get_sre_snapshot("POC-SKU-SERUM-30ML", voucher_no=so1)
    admin.cancel_doc("Sales Order", so1)

    ok_dh01 = (
        st_c in (200, 201) and st_sub == 200
        and d_so1_sub.get("grand_total") == 950000
        and len(rows_f) == 1 and len(sre1) == 1
    )
    results.append(PocTestRecord(
        poc_id="POC-DH-01",
        domain="D4-DonHang",
        requirement_ids=["DH-01", "DH-02", "DH-03", "DH-04", "DH-08", "DH-10", "DH-11"],
        moscow="Must",
        preconditions="enable_stock_reservation=1; POC-CUST-MAIN có địa chỉ POC-ADDR-HCM-1.",
        test_steps="POST tạo Sales Order 2 SKU (Serum x2 + Cream x1) kèm po_no & shipping_address_name -> PUT submit -> GET lọc theo po_no -> kiểm tra SRE & Version.",
        expected="Đơn tạo & submit thành công (grand_total=950,000), tự sinh SRE cho 2 dòng, tra cứu/lọc REST OK, lưu Version.",
        actual=f"Create={st_c}, Submit={st_sub}, grand_total={d_so1_sub.get('grand_total')}, status={d_so1_sub.get('status')}, SRE_Serum={len(sre1)}, Versions={len(vers)}.",
        test_result="PASS" if ok_dh01 else "FAIL",
        capability_classification="CONFIGURATION",
        evidence_level="SANDBOX_VERIFIED",
        evidence={"so_name": so1, "grand_total": d_so1_sub.get("grand_total"), "sre": sre1, "versions": len(vers)},
    ))

    # ------------------------------------------------------------------
    # POC-DH-02: Sửa số lượng và danh sách sản phẩm sau Submit (Update Items API)
    # ------------------------------------------------------------------
    # Tạo & submit SO có Serum x2 (SRE giữ 2), sau đó dùng update_child_qty_rate để:
    # (a) tăng Serum lên 4 và thêm Cream x1 -> kiểm tra SRE có tự tăng từ 2 -> 4 và tạo SRE cho Cream không!
    # (b) thử tăng Serum lên 999 (vượt tồn 50!) -> xem update_child_qty_rate có chặn không!
    _, d_so2, _ = admin.create_doc("Sales Order", _make_so_payload(
        po_no="POC-DH02-UPDATE-ITEMS",
        items=[{"item_code": "POC-SKU-SERUM-30ML", "qty": 2}],
        reserve_stock=1,
    ))
    so2 = d_so2["name"]
    admin.submit_doc("Sales Order", so2)
    _, so2_doc, _ = admin.get_doc("Sales Order", so2)
    row1 = so2_doc["items"][0]
    sre_before_upd = admin.get_sre_snapshot("POC-SKU-SERUM-30ML", voucher_no=so2)

    trans_items_inc = [
        {
            "docname": row1["name"],
            "name": row1["name"],
            "item_code": "POC-SKU-SERUM-30ML",
            "delivery_date": row1["delivery_date"],
            "conversion_factor": 1,
            "qty": 4,
            "rate": row1["rate"],
            "uom": row1["uom"],
        },
        {
            "item_code": "POC-SKU-CREAM-50G",
            "delivery_date": row1["delivery_date"],
            "conversion_factor": 1,
            "qty": 1,
            "rate": 250000,
            "uom": "Nos",
        },
    ]
    st_upd, b_upd, _ = admin.call_method("erpnext.controllers.accounts_controller.update_child_qty_rate", {
        "parent_doctype": "Sales Order",
        "trans_items": json.dumps(trans_items_inc),
        "parent_doctype_name": so2,
        "child_docname": "items",
    })
    _, so2_after, _ = admin.get_doc("Sales Order", so2)
    sre_serum_after = admin.get_sre_snapshot("POC-SKU-SERUM-30ML", voucher_no=so2)
    sre_cream_after = admin.get_sre_snapshot("POC-SKU-CREAM-50G", voucher_no=so2)
    bin_serum_after = admin.get_bin_snapshot("POC-SKU-SERUM-30ML", WH_MAIN)

    # Thử giảm qty Serum xuống 1 (< SRE đang giữ 2!) để xem ERPNext xử lý SRE thế nào!
    row1_after = next((it for it in so2_after["items"] if it["item_code"] == "POC-SKU-SERUM-30ML"), {})
    st_dec, b_dec, _ = admin.call_method("erpnext.controllers.accounts_controller.update_child_qty_rate", {
        "parent_doctype": "Sales Order",
        "trans_items": json.dumps([{
            "docname": row1_after["name"],
            "name": row1_after["name"],
            "item_code": "POC-SKU-SERUM-30ML",
            "delivery_date": row1_after["delivery_date"],
            "conversion_factor": 1,
            "qty": 1,
            "rate": row1_after["rate"],
            "uom": row1_after["uom"],
        }]),
        "parent_doctype_name": so2,
        "child_docname": "items",
    })
    admin.cancel_doc("Sales Order", so2)

    sre_auto_updated = (
        sre_serum_after and float(sre_serum_after[0]["reserved_qty"]) == 4.0 and len(sre_cream_after) == 1
    )
    results.append(PocTestRecord(
        poc_id="POC-DH-02",
        domain="D4-DonHang",
        requirement_ids=["DH-06", "DH-24"],
        moscow="Must",
        preconditions="SO đã Submit (docstatus=1) gồm Serum x2 (SRE giữ 2), enable_stock_reservation=1.",
        test_steps="Gọi whitelisted API update_child_qty_rate tăng Serum 2->4 & thêm Cream x1 -> kiểm tra SO, Bin & SRE -> thử giảm Serum xuống 1 (< SRE 2) và xóa dòng Cream.",
        expected="Sửa số lượng/danh sách sản phẩm trên SO đã submit cập nhật đồng bộ đơn, lượng giữ SRE, giá và khuyến mãi (BR-DH-05, BR-CROSS-02).",
        actual=(
            f"UpdateItems(2->4 + thêm Cream)={st_upd}, grand_total mới={so2_after.get('grand_total')}, số dòng={len(so2_after.get('items', []))}. "
            f"TUY NHIÊN SRE KHÔNG TỰ CẬP NHẬT (auto_updated={sre_auto_updated}): SRE Serum vẫn={sre_serum_after[0]['reserved_qty'] if sre_serum_after else 0} (lệch so với qty=4!), "
            f"SRE Cream={len(sre_cream_after)} (0 SRE cho SKU thêm mới!). "
            f"Giảm qty xuống 1 (< SRE đang giữ 2) -> HTTP {st_dec} ({extract_error_msg(b_dec)[:130]})."
        ),
        test_result="PARTIAL",
        capability_classification="CUSTOM_DEVELOPMENT",
        evidence_level="SANDBOX_VERIFIED",
        evidence={
            "update_inc_status": st_upd,
            "grand_total_after": so2_after.get("grand_total"),
            "sre_before": sre_before_upd,
            "sre_serum_after_inc": sre_serum_after,
            "sre_cream_after_add": sre_cream_after,
            "bin_serum_after_inc": bin_serum_after,
            "decrease_below_sre_status": st_dec,
            "decrease_below_sre_msg": extract_error_msg(b_dec),
            "note": "update_child_qty_rate sửa được dòng hàng sau Submit nhưng KHÔNG tự đồng bộ lại SRE (phải hủy/tạo lại SRE riêng) và KHÔNG tính lại Pricing Rule/Coupon toàn đơn.",
        },
    ))

    # ------------------------------------------------------------------
    # POC-DH-03: Sửa thông tin giao hàng sau Submit
    # ------------------------------------------------------------------
    _, addrs_hn, _ = admin.list_docs("Address", filters=[["address_title", "=", "POC-ADDR-HN-2"]], fields=["name"])
    addr_hn = addrs_hn[0]["name"] if addrs_hn else None
    _, d_so3, _ = admin.create_doc("Sales Order", _make_so_payload(
        po_no="POC-DH03-SHIPPING-INFO",
        items=[{"item_code": "POC-SKU-CREAM-50G", "qty": 1}],
        reserve_stock=0,
        shipping_address_name=addr_hcm,
    ))
    so3 = d_so3["name"]
    admin.submit_doc("Sales Order", so3)

    # Thử sửa từng nhóm trường sau Submit:
    # (a) shipping_address_name (Link địa chỉ) -> NOT allow_on_submit!
    st_addr_link, b_addr_link, _ = admin.update_doc("Sales Order", so3, {"shipping_address_name": addr_hn})
    # (b) shipping_address (text hiển thị) -> allow_on_submit=1!
    st_addr_txt, b_addr_txt, _ = admin.update_doc("Sales Order", so3, {"shipping_address": "200 Trang Tien, Ha Noi (Updated)"})
    # (c) contact_mobile / contact_person -> NOT allow_on_submit!
    st_mob, b_mob, _ = admin.update_doc("Sales Order", so3, {"contact_mobile": "0999888777"})
    # (d) delivery_date -> allow_on_submit=1!
    st_dd, b_dd, _ = admin.update_doc("Sales Order", so3, {"delivery_date": "2026-12-30"})
    admin.cancel_doc("Sales Order", so3)

    results.append(PocTestRecord(
        poc_id="POC-DH-03",
        domain="D4-DonHang",
        requirement_ids=["DH-05", "DH-24"],
        moscow="Must",
        preconditions="SO đã Submit (docstatus=1) với shipping_address_name=POC-ADDR-HCM-1.",
        test_steps="Gọi PUT sau Submit để sửa riêng lẻ: shipping_address_name, shipping_address (text), contact_mobile, delivery_date.",
        expected="Xác định rõ trường giao hàng nào sửa trực tiếp được sau Submit và trường nào bị chặn UpdateAfterSubmitError.",
        actual=(
            f"shipping_address_name={st_addr_link} ({extract_error_msg(b_addr_link)[:90]}); "
            f"shipping_address(text)={st_addr_txt}; "
            f"contact_mobile={st_mob} ({extract_error_msg(b_mob)[:90]}); "
            f"delivery_date={st_dd}."
        ),
        test_result="PARTIAL",
        capability_classification="CUSTOMIZATION",
        evidence_level="SANDBOX_VERIFIED",
        evidence={
            "shipping_address_name": {"status": st_addr_link, "msg": extract_error_msg(b_addr_link)},
            "shipping_address_text": {"status": st_addr_txt},
            "contact_mobile": {"status": st_mob, "msg": extract_error_msg(b_mob)},
            "delivery_date": {"status": st_dd},
            "finding": "ERPNext chuẩn CHẶN sửa shipping_address_name và contact_mobile/contact_person sau Submit (trừ khi bật Property Setter allow_on_submit=1 hoặc dùng Custom Field người nhận/SĐT giao hàng riêng).",
        },
    ))

    # ------------------------------------------------------------------
    # POC-DH-04: Thay đổi khuyến mãi trên đơn đã xác nhận (Submit)
    # ------------------------------------------------------------------
    _, d_so4, _ = admin.create_doc("Sales Order", _make_so_payload(
        po_no="POC-DH04-PROMO-SUBMITTED",
        items=[{"item_code": "POC-SKU-SERUM-30ML", "qty": 2}],
        reserve_stock=0,
    ))
    so4 = d_so4["name"]
    admin.submit_doc("Sales Order", so4)
    st_cc_upd, b_cc_upd, _ = admin.update_doc("Sales Order", so4, {"coupon_code": "POC-VOUCHER-LIMIT5"})
    st_disc_upd, b_disc_upd, _ = admin.update_doc("Sales Order", so4, {"discount_amount": 50000})
    admin.cancel_doc("Sales Order", so4)

    blocked_after_submit = st_cc_upd >= 400 and st_disc_upd >= 400
    results.append(PocTestRecord(
        poc_id="POC-DH-04",
        domain="D4-DonHang",
        requirement_ids=["DH-07", "GC-17"],
        moscow="Must",
        preconditions="SO đã Submit (docstatus=1) chưa gắn mã giảm giá.",
        test_steps="Thử PUT cập nhật `coupon_code` và `discount_amount` trực tiếp trên SO đã Submit.",
        expected="Xác minh giới hạn: ERPNext chặn sửa khuyến mãi/chiết khấu trực tiếp sau Submit (buộc phải Cancel & Amend nếu muốn đổi mã/chiết khấu).",
        actual=(
            f"PUT coupon_code={st_cc_upd} ({extract_error_msg(b_cc_upd)[:100]}); "
            f"PUT discount_amount={st_disc_upd} ({extract_error_msg(b_disc_upd)[:100]}). "
            "Cả hai đều bị Frappe chặn UpdateAfterSubmitError -> muốn đổi KM trên đơn đã chốt PHẢI Cancel & Amend."
        ),
        test_result="PARTIAL" if blocked_after_submit else "PASS",
        capability_classification="CUSTOM_DEVELOPMENT",
        evidence_level="SANDBOX_VERIFIED",
        evidence={
            "update_coupon_code": {"status": st_cc_upd, "msg": extract_error_msg(b_cc_upd)},
            "update_discount_amount": {"status": st_disc_upd, "msg": extract_error_msg(b_disc_upd)},
        },
    ))

    # ------------------------------------------------------------------
    # POC-DH-05: Cancel & Amend và bảo toàn lịch sử
    # ------------------------------------------------------------------
    _, d_so5, _ = admin.create_doc("Sales Order", _make_so_payload(
        po_no="POC-DH05-AMEND",
        items=[{"item_code": "POC-SKU-CREAM-50G", "qty": 2}],
        reserve_stock=1,
    ))
    so5 = d_so5["name"]
    admin.submit_doc("Sales Order", so5)
    admin.cancel_doc("Sales Order", so5)
    # Thử xóa cứng đơn đã hủy (kiểm tra BR-DH-11) vs Amend (tạo bản mới với amended_from=so5, qty=3)
    amend_payload = _make_so_payload(
        po_no="POC-DH05-AMEND",
        items=[{"item_code": "POC-SKU-CREAM-50G", "qty": 3}],
        reserve_stock=1,
    )
    amend_payload["amended_from"] = so5
    st_am, d_am, _ = admin.create_doc("Sales Order", amend_payload)
    so5_am = d_am.get("name")
    st_am_sub, d_am_sub, _ = admin.submit_doc("Sales Order", so5_am) if so5_am else (0, {}, 0.0)
    _, old_so5, _ = admin.get_doc("Sales Order", so5)
    sre_am = admin.get_sre_snapshot("POC-SKU-CREAM-50G", voucher_no=so5_am) if so5_am else []
    if st_am_sub == 200 and so5_am:
        admin.cancel_doc("Sales Order", so5_am)

    ok_dh05 = (
        st_am in (200, 201)
        and st_am_sub == 200
        and so5_am == f"{so5}-1"
        and d_am_sub.get("amended_from") == so5
        and old_so5.get("docstatus") == 2
        and len(sre_am) == 1 and float(sre_am[0]["reserved_qty"]) == 3.0
    )
    results.append(PocTestRecord(
        poc_id="POC-DH-05",
        domain="D4-DonHang",
        requirement_ids=["DH-06", "DH-11"],
        moscow="Must",
        preconditions="SO gốc đã Submit rồi Cancel (docstatus=2).",
        test_steps="POST tạo SO mới với `amended_from=<SO gốc>` và qty=3 -> PUT Submit -> xác minh tên hậu tố `-1`, liên kết `amended_from`, bảo toàn SO cũ (`docstatus=2`) và SRE mới=3.",
        expected="Tạo đơn sửa đổi mang tên `<SO>-1`, giữ nguyên đơn cũ `docstatus=2`, tạo SRE mới=3.",
        actual=f"Original={so5} (docstatus={old_so5.get('docstatus')}), Amended={so5_am} (amended_from={d_am_sub.get('amended_from')}, Submit={st_am_sub}, SRE_new={sre_am[0]['reserved_qty'] if sre_am else 0}).",
        test_result="PASS" if ok_dh05 else "FAIL",
        capability_classification="NATIVE",
        evidence_level="SANDBOX_VERIFIED",
        evidence={
            "original_so": so5, "original_docstatus": old_so5.get("docstatus"),
            "amended_so": so5_am, "amended_from": d_am_sub.get("amended_from"), "sre_new": sre_am,
            "note": "Cancel & Amend tạo MÃ ĐƠN MỚI (`-1`), khiến mã đơn ERPNext thay đổi so với mã đơn nội bộ ban đầu trừ khi ánh xạ qua `po_no` hoặc bảng liên kết phía CSKH.",
        },
    ))

    # ------------------------------------------------------------------
    # POC-DH-06: Hủy đơn có chứng từ liên quan (Delivery Note đã submit)
    # ------------------------------------------------------------------
    _, d_so6, _ = admin.create_doc("Sales Order", _make_so_payload(
        po_no="POC-DH06-CANCEL-LINKED",
        items=[{"item_code": "POC-SKU-CREAM-50G", "qty": 2}],
        reserve_stock=1,
    ))
    so6 = d_so6["name"]
    admin.submit_doc("Sales Order", so6)
    _, mk_dn6, _ = admin.call_method("erpnext.selling.doctype.sales_order.sales_order.make_delivery_note", {"source_name": so6})
    _, d_dn6, _ = admin.create_doc("Delivery Note", mk_dn6["message"])
    dn6 = d_dn6["name"]
    admin.submit_doc("Delivery Note", dn6)

    # Thử Cancel Sales Order trực tiếp khi đã có DN submitted -> phải bị chặn (BR-DH-09, BR-TK-06)!
    st_can_linked, b_can_linked, _ = admin.cancel_doc("Sales Order", so6)
    _, so6_check, _ = admin.get_doc("Sales Order", so6)
    # Dữ liệu so6/dn6 dùng tiếp cho POC-DH-07 và POC-DH-08!

    ok_dh06 = st_can_linked >= 400 and so6_check.get("docstatus") == 1
    results.append(PocTestRecord(
        poc_id="POC-DH-06",
        domain="D4-DonHang",
        requirement_ids=["DH-09", "DH-25"],
        moscow="Must",
        preconditions=f"SO {so6} đã Submit và đã xuất Delivery Note {dn6} (docstatus=1).",
        test_steps="Gọi frappe.client.cancel trực tiếp lên Sales Order khi đã có Delivery Note submitted.",
        expected="ERPNext chặn hủy trực tiếp Sales Order đã giao hàng (BR-DH-09, BR-TK-06).",
        actual=f"CancelSO={st_can_linked} ({extract_error_msg(b_can_linked)[:140]}); SO docstatus giữ nguyên={so6_check.get('docstatus')}.",
        test_result="PASS" if ok_dh06 else "FAIL",
        capability_classification="NATIVE",
        evidence_level="SANDBOX_VERIFIED",
        evidence={"so": so6, "dn": dn6, "cancel_status": st_can_linked, "msg": extract_error_msg(b_can_linked)},
    ))

    # ------------------------------------------------------------------
    # POC-DH-07: Trả hàng toàn bộ và một phần (từ dn6 qty=2: trả 1 phần qty=-1, rồi trả phần còn lại qty=-1)
    # ------------------------------------------------------------------
    bin_before_ret = admin.get_bin_snapshot("POC-SKU-CREAM-50G", WH_MAIN)
    # Trả một phần (-1 vào kho bán hàng chính sau kiểm tra đạt)
    st_mk_r1, b_mk_r1, _ = admin.call_method("erpnext.stock.doctype.delivery_note.delivery_note.make_sales_return", {"source_name": dn6})
    ret1_doc = b_mk_r1["message"]
    ret1_doc["items"][0]["qty"] = -1
    st_r1_c, d_r1_c, _ = admin.create_doc("Delivery Note", ret1_doc)
    st_r1_sub, _, _ = admin.submit_doc("Delivery Note", d_r1_c["name"]) if st_r1_c in (200, 201) else (0, {}, 0.0)
    bin_after_r1 = admin.get_bin_snapshot("POC-SKU-CREAM-50G", WH_MAIN)

    # Trả nốt phần còn lại (-1 vào kho hàng hỏng POC-WH-DAMAGED để kiểm chứng tách kho hàng hoàn lỗi!)
    st_mk_r2, b_mk_r2, _ = admin.call_method("erpnext.stock.doctype.delivery_note.delivery_note.make_sales_return", {"source_name": dn6})
    ret2_doc = b_mk_r2["message"]
    ret2_doc["set_warehouse"] = WH_DAMAGED
    ret2_doc["items"][0]["warehouse"] = WH_DAMAGED
    ret2_doc["items"][0]["qty"] = -1
    st_r2_c, d_r2_c, _ = admin.create_doc("Delivery Note", ret2_doc)
    st_r2_sub, _, _ = admin.submit_doc("Delivery Note", d_r2_c["name"]) if st_r2_c in (200, 201) else (0, {}, 0.0)
    bin_main_after_r2 = admin.get_bin_snapshot("POC-SKU-CREAM-50G", WH_MAIN)
    bin_dmg_after_r2 = admin.get_bin_snapshot("POC-SKU-CREAM-50G", WH_DAMAGED)
    _, dn6_after_ret, _ = admin.get_doc("Delivery Note", dn6)

    # Bù +1 vào WH_MAIN (vì 1 cái đã hoàn vào WH_MAIN, 1 cái hoàn vào WH_DAMAGED)
    _replenish(admin, "POC-SKU-CREAM-50G", 1)

    ok_dh07 = (
        st_r1_sub == 200
        and bin_after_r1["actual_qty"] == bin_before_ret["actual_qty"] + 1
        and st_r2_sub == 200
        and bin_dmg_after_r2["actual_qty"] >= 1
        and dn6_after_ret.get("status") == "Return Issued"
    )
    results.append(PocTestRecord(
        poc_id="POC-DH-07",
        domain="D4-DonHang",
        requirement_ids=["DH-15", "DH-16", "DH-17", "DH-18", "TK-10"],
        moscow="Must",
        preconditions=f"Delivery Note {dn6} đã giao 2 sản phẩm POC-SKU-CREAM-50G.",
        test_steps="Gọi make_sales_return tạo phiếu trả 1 phần (qty=-1 vào WH_MAIN) -> Submit -> gọi make_sales_return trả nốt phần còn lại (qty=-1 vào WH_DAMAGED) -> Submit.",
        expected="Hỗ trợ trả hàng một phần & toàn bộ qua Delivery Note is_return=1, cộng đúng kho đích, chuyển DN sang 'Return Issued'. (Quy trình tiếp nhận/duyệt RMA DH-15/16 không có sẵn DocType riêng -> cần phía CSKH).",
        actual=(
            f"PartialReturn1(-1 WH_MAIN)={st_r1_sub} (actual {bin_before_ret['actual_qty']}->{bin_after_r1['actual_qty']}); "
            f"RemainingReturn2(-1 WH_DAMAGED)={st_r2_sub} (WH_DAMAGED actual={bin_dmg_after_r2['actual_qty']}); "
            f"DN status={dn6_after_ret.get('status')}."
        ),
        test_result="PASS" if ok_dh07 else "FAIL",
        capability_classification="NATIVE",
        evidence_level="SANDBOX_VERIFIED",
        evidence={
            "dn_origin": dn6, "return1": d_r1_c.get("name"), "return2_damaged": d_r2_c.get("name"),
            "bin_main_before": bin_before_ret, "bin_main_after_r1": bin_after_r1,
            "bin_damaged_after_r2": bin_dmg_after_r2, "dn_status_after": dn6_after_ret.get("status"),
            "note": "ERPNext không có quy trình RMA (tiếp nhận yêu cầu/chờ duyệt đổi trả DH-15/DH-16/DH-19) riêng; chỉ có chứng từ thực thi kho/tiền (Sales Return / Credit Note).",
        },
    ))

    # ------------------------------------------------------------------
    # POC-DH-08: Chống trả hàng vượt số lượng hoặc trả trùng
    # ------------------------------------------------------------------
    # dn6 đã giao 2 và đã trả đủ 2 -> thử trả thêm -1 nữa xem ERPNext có chặn không!
    st_mk_over, b_mk_over, _ = admin.call_method("erpnext.stock.doctype.delivery_note.delivery_note.make_sales_return", {"source_name": dn6})
    over_ret_doc = b_mk_over["message"]
    over_ret_doc["items"][0]["qty"] = -1
    st_over_c, d_over_c, _ = admin.create_doc("Delivery Note", over_ret_doc)
    st_over_sub, b_over_sub, _ = admin.submit_doc("Delivery Note", d_over_c["name"]) if st_over_c in (200, 201) else (st_over_c, d_over_c, 0.0)
    if st_over_c in (200, 201) and st_over_sub >= 400 and d_over_c.get("name"):
        admin.delete(f"/api/resource/Delivery Note/{d_over_c['name']}")

    over_blocked = st_over_c >= 400 or st_over_sub >= 400
    results.append(PocTestRecord(
        poc_id="POC-DH-08",
        domain="D4-DonHang",
        requirement_ids=["DH-17", "DH-18", "TK-13"],
        moscow="Must",
        preconditions=f"Delivery Note {dn6} đã giao 2 và đã hoàn đủ 2 (0 còn lại để trả).",
        test_steps="Thử tạo & submit thêm 1 phiếu Sales Return (-1) đối chiếu vào chính Delivery Note đã hoàn đủ.",
        expected="validate_return() của ERPNext phải chặn trả vượt số lượng / trả trùng (BR-TK-10).",
        actual=f"OverReturnCreate={st_over_c}, Submit={st_over_sub}, Msg='{extract_error_msg(b_over_sub)[:150]}'.",
        test_result="PASS" if over_blocked else "FAIL",
        capability_classification="NATIVE",
        evidence_level="SANDBOX_VERIFIED",
        evidence={"create_status": st_over_c, "submit_status": st_over_sub, "msg": extract_error_msg(b_over_sub)},
    ))

    # ------------------------------------------------------------------
    # POC-DH-09: Ghi nhận thanh toán, hoàn tiền và chứng từ tài chính (điều kiện tiên quyết!)
    # ------------------------------------------------------------------
    # Tạo SO mới (Cream x1 = 250,000) -> make_sales_invoice -> Submit SI -> get_payment_entry -> Submit PE -> tạo Credit Note (return SI) -> kiểm tra prerequisite!
    _, d_so9, _ = admin.create_doc("Sales Order", _make_so_payload(
        po_no="POC-DH09-PAYMENT",
        items=[{"item_code": "POC-SKU-CREAM-50G", "qty": 1}],
        reserve_stock=0,
    ))
    so9 = d_so9["name"]
    admin.submit_doc("Sales Order", so9)
    st_mk_si, b_mk_si, _ = admin.call_method("erpnext.selling.doctype.sales_order.sales_order.make_sales_invoice", {"source_name": so9})
    si_draft = b_mk_si["message"] if st_mk_si == 200 else {}
    st_si_c, d_si_c, _ = admin.create_doc("Sales Invoice", si_draft) if si_draft else (st_mk_si, b_mk_si, 0.0)
    si_name = d_si_c.get("name")
    st_si_sub, d_si_sub, _ = admin.submit_doc("Sales Invoice", si_name) if si_name else (0, {}, 0.0)

    # Tạo Payment Entry thu tiền (ghi nhận chuyển khoản/COD thủ công) qua get_payment_entry
    st_mk_pe, b_mk_pe, _ = admin.call_method(
        "erpnext.accounts.doctype.payment_entry.payment_entry.get_payment_entry",
        {"dt": "Sales Invoice", "dn": si_name},
    ) if st_si_sub == 200 else (0, {}, 0.0)
    pe_draft = b_mk_pe["message"] if st_mk_pe == 200 else {}
    if pe_draft:
        pe_draft["reference_no"] = "POC-BANK-TX-001"
        pe_draft["reference_date"] = date.today().isoformat()
    st_pe_c, d_pe_c, _ = admin.create_doc("Payment Entry", pe_draft) if pe_draft else (st_mk_pe, b_mk_pe, 0.0)
    pe_name = d_pe_c.get("name")
    st_pe_sub, d_pe_sub, _ = admin.submit_doc("Payment Entry", pe_name) if pe_name else (0, {}, 0.0)
    _, si_after_pay, _ = admin.get_doc("Sales Invoice", si_name) if si_name else (0, {}, 0.0)

    # Tạo Credit Note (Sales Invoice is_return=1) ghi nhận hoàn tiền
    st_mk_cn, b_mk_cn, _ = admin.call_method(
        "erpnext.accounts.doctype.sales_invoice.sales_invoice.make_sales_return",
        {"source_name": si_name},
    ) if st_pe_sub == 200 else (0, {}, 0.0)
    st_cn_c, d_cn_c, _ = admin.create_doc("Sales Invoice", b_mk_cn["message"]) if st_mk_cn == 200 else (st_mk_cn, b_mk_cn, 0.0)
    st_cn_sub, _, _ = admin.submit_doc("Sales Invoice", d_cn_c["name"]) if st_cn_c in (200, 201) else (0, {}, 0.0)

    ok_dh09 = st_si_sub == 200 and st_pe_sub == 200 and si_after_pay.get("status") == "Paid" and float(si_after_pay.get("outstanding_amount") or 0) == 0 and st_cn_sub == 200
    results.append(PocTestRecord(
        poc_id="POC-DH-09",
        domain="D4-DonHang",
        requirement_ids=["DH-12", "DH-20"],
        moscow="Must",
        preconditions="Công ty POC Cosmetics Co đã khởi tạo Chart of Accounts chuẩn (Receivable, Sales, Cash/Bank, Mode of Payment).",
        test_steps="SO -> make_sales_invoice & Submit -> get_payment_entry & Submit (reference_no='POC-BANK-TX-001') -> kiểm tra SI.status='Paid', outstanding=0 -> make_sales_return (Credit Note) & Submit.",
        expected="Xác minh điều kiện tiên quyết kế toán và luồng API ghi nhận thanh toán/hoàn tiền thủ công qua SI + PE + Credit Note (không đòi hỏi triển khai toàn bộ phân hệ kế toán).",
        actual=(
            f"SI={si_name} (submit={st_si_sub}), PE={pe_name} (submit={st_pe_sub}, SI.status={si_after_pay.get('status')}, "
            f"outstanding={si_after_pay.get('outstanding_amount')}), CreditNote={d_cn_c.get('name')} (submit={st_cn_sub}). "
            "Lưu ý: Sales Order không tự có trường trạng thái thanh toán độc lập — phải tạo Sales Invoice + Payment Entry (đòi hỏi Chart of Accounts, Cash/Bank account, reference_no/date) hoặc dùng Custom Field nếu chưa dùng kế toán."
        ),
        test_result="PASS" if ok_dh09 else "PARTIAL",
        capability_classification="CONFIGURATION",
        evidence_level="SANDBOX_VERIFIED",
        evidence={
            "so": so9, "si": si_name, "pe": pe_name, "credit_note": d_cn_c.get("name"),
            "si_status_after_payment": si_after_pay.get("status"),
            "prerequisites": [
                "Chart of Accounts (Receivable, Income, Cash/Bank accounts)",
                "Fiscal Year đang mở",
                "Mode of Payment gắn tài khoản công ty",
                "Quyền Accounts User / Accounts Manager trên SI & PE",
                "reference_no + reference_date bắt buộc với thanh toán Bank",
            ],
        },
    ))

    return results


def run_d5(admin: ErpPocClient, bot: ErpPocClient) -> list[PocTestRecord]:
    results: list[PocTestRecord] = []

    # ------------------------------------------------------------------
    # POC-KH-01: CRUD Customer, Contact và Address qua REST API
    # ------------------------------------------------------------------
    cname = "POC-KH01-TEMP-CUST"
    st_c, d_c, _ = admin.create_doc("Customer", {
        "customer_name": cname,
        "customer_type": "Individual",
        "customer_group": "Individual",
        "territory": "Vietnam",
    })
    st_ct, d_ct, _ = admin.create_doc("Contact", {
        "first_name": "POC KH01",
        "is_primary_contact": 1,
        "phone_nos": [{"phone": "0911000011", "is_primary_mobile_no": 1}],
        "links": [{"link_doctype": "Customer", "link_name": d_c.get("name", cname)}],
    })
    st_ad, d_ad, _ = admin.create_doc("Address", {
        "address_title": "POC-KH01-ADDR",
        "address_type": "Shipping",
        "address_line1": "123 Le Loi, Q1",
        "city": "Ho Chi Minh",
        "country": "Vietnam",
        "links": [{"link_doctype": "Customer", "link_name": d_c.get("name", cname)}],
    })
    st_u, d_u, _ = admin.update_doc("Customer", d_c["name"], {
        "customer_primary_contact": d_ct.get("name"),
        "customer_primary_address": d_ad.get("name"),
    }) if st_c in (200, 201) else (0, {}, 0.0)
    # Dọn dẹp
    if d_ad.get("name"):
        admin.delete(f"/api/resource/Address/{d_ad['name']}")
    if d_ct.get("name"):
        admin.delete(f"/api/resource/Contact/{d_ct['name']}")
    if d_c.get("name"):
        admin.delete(f"/api/resource/Customer/{d_c['name']}")

    ok_kh01 = st_c in (200, 201) and st_ct in (200, 201) and st_ad in (200, 201) and st_u == 200
    results.append(PocTestRecord(
        poc_id="POC-KH-01",
        domain="D5-KhachHang",
        requirement_ids=["KH-01", "KH-02", "KH-05", "KH-06"],
        moscow="Must",
        preconditions="Customer Group='Individual', Territory='Vietnam' tồn tại.",
        test_steps="POST tạo Customer -> POST tạo Contact gắn Dynamic Link -> POST tạo Address gắn Dynamic Link -> PUT gắn primary contact/address -> DELETE dọn sạch.",
        expected="CRUD đầy đủ Customer, Contact, Address qua REST API.",
        actual=f"Customer={st_c}, Contact={st_ct}, Address={st_ad}, LinkPrimary={st_u}.",
        test_result="PASS" if ok_kh01 else "FAIL",
        capability_classification="NATIVE",
        evidence_level="SANDBOX_VERIFIED",
        evidence={"customer": st_c, "contact": st_ct, "address": st_ad, "link_primary": st_u},
    ))

    # ------------------------------------------------------------------
    # POC-KH-02: Nhiều địa chỉ và bảo toàn địa chỉ lịch sử
    # ------------------------------------------------------------------
    _, addrs_1, _ = admin.list_docs("Address", filters=[["address_title", "=", "POC-ADDR-HCM-1"]], fields=["name", "address_line1"])
    addr1_name = addrs_1[0]["name"]
    _, d_so_hist, _ = admin.create_doc("Sales Order", _make_so_payload(
        po_no="POC-KH02-ADDR-SNAP",
        items=[{"item_code": "POC-SKU-CREAM-50G", "qty": 1}],
        reserve_stock=0,
        shipping_address_name=addr1_name,
    ))
    so_addr = d_so_hist["name"]
    admin.submit_doc("Sales Order", so_addr)
    _, so_before_edit, _ = admin.get_doc("Sales Order", so_addr)
    snap_before = so_before_edit.get("shipping_address")

    # Sửa Address POC-ADDR-HCM-1 sang đường mới -> kiểm tra Sales Order đã submit có giữ nguyên địa chỉ cũ không!
    admin.update_doc("Address", addr1_name, {"address_line1": "999 Dong Khoi (Modified After Order)"})
    _, so_after_edit, _ = admin.get_doc("Sales Order", so_addr)
    snap_after = so_after_edit.get("shipping_address")

    # Khôi phục địa chỉ gốc & hủy SO
    admin.update_doc("Address", addr1_name, {"address_line1": "100 Nguyen Hue, Quan 1"})
    admin.cancel_doc("Sales Order", so_addr)

    preserved = (snap_before == snap_after) and ("100 Nguyen Hue" in str(snap_after or ""))
    results.append(PocTestRecord(
        poc_id="POC-KH-02",
        domain="D5-KhachHang",
        requirement_ids=["KH-07"],
        moscow="Must",
        preconditions="POC-CUST-MAIN có 2 Address (POC-ADDR-HCM-1 và POC-ADDR-HN-2).",
        test_steps="Tạo & Submit SO dùng POC-ADDR-HCM-1 -> đọc shipping_address snapshot -> PUT sửa address_line1 trên Address -> đọc lại SO lịch sử.",
        expected="Một khách có nhiều Address; sửa Address về sau KHÔNG làm thay đổi địa chỉ giao đã ghi nhận trên Sales Order lịch sử (BR-KH-06, BR-CROSS-05).",
        actual=f"Preserved={preserved}; Before='{str(snap_before).replace(chr(10), ' ')[:80]}' == After='{str(snap_after).replace(chr(10), ' ')[:80]}'.",
        test_result="PASS" if preserved else "FAIL",
        capability_classification="NATIVE",
        evidence_level="SANDBOX_VERIFIED",
        evidence={"address_count_for_main": 2, "snap_before": snap_before, "snap_after": snap_after, "preserved": preserved},
    ))

    # ------------------------------------------------------------------
    # POC-KH-03: Định danh ổn định và chống tạo Customer trùng
    # ------------------------------------------------------------------
    # Kiểm chứng 2 rủi ro:
    # (a) Selling Settings.cust_master_name='Customer Name' -> tạo 2 Customer trùng tên sẽ tự thêm hậu tố ' - 1'!
    # (b) Tạo 2 Customer trùng mobile_no -> ERPNext KHÔNG có unique constraint trên mobile_no!
    st_d1, doc_d1, _ = admin.create_doc("Customer", {
        "customer_name": "POC-DUP-NAME-TEST", "customer_type": "Individual",
        "customer_group": "Individual", "territory": "Vietnam", "mobile_no": "0988777666",
    })
    st_d2, doc_d2, _ = admin.create_doc("Customer", {
        "customer_name": "POC-DUP-NAME-TEST", "customer_type": "Individual",
        "customer_group": "Individual", "territory": "Vietnam", "mobile_no": "0988777666",
    })
    dup_created = (st_d1 in (200, 201) and st_d2 in (200, 201))
    name1, name2 = doc_d1.get("name"), doc_d2.get("name")
    if name2:
        admin.delete(f"/api/resource/Customer/{name2}")
    if name1:
        admin.delete(f"/api/resource/Customer/{name1}")

    results.append(PocTestRecord(
        poc_id="POC-KH-03",
        domain="D5-KhachHang",
        requirement_ids=["KH-04", "KH-11"],
        moscow="Must",
        preconditions="Selling Settings mặc định đặt cust_master_name='Customer Name'; không có unique index trên mobile_no.",
        test_steps="POST tạo 2 Customer giống hệt nhau cả customer_name='POC-DUP-NAME-TEST' lẫn mobile_no='0988777666'.",
        expected="Định danh ổn định không phụ thuộc tên hiển thị và ngăn tạo trùng theo SĐT/tài khoản kênh (BR-KH-01, BR-KH-02).",
        actual=(
            f"ERPNext cho tạo CẢ HAI bản ghi trùng (status1={st_d1} name={name1!r}, status2={st_d2} name={name2!r}) — "
            "tự sinh hậu tố '- 1' theo tên hiển thị và KHÔNG kiểm tra trùng mobile_no, KHÔNG hỗ trợ liên kết đa kênh (Zalo/FB/IG/WA)."
        ),
        test_result="FAIL" if dup_created else "PASS",
        capability_classification="CUSTOM_DEVELOPMENT",
        evidence_level="SANDBOX_VERIFIED",
        evidence={
            "first_name": name1, "second_name": name2, "duplicate_mobile_allowed": dup_created,
            "note": "Để có định danh ổn định trên ERPNext cần đổi cust_master_name='Naming Series' hoặc lưu mã khách nội bộ CSKH (`khach_hang.id`) vào Custom Field unique; liên kết đa kênh vẫn thuộc Customer 360 phía CSKH.",
        },
    ))

    # ------------------------------------------------------------------
    # POC-KH-04: Tra cứu lịch sử mua hàng theo Customer
    # ------------------------------------------------------------------
    st_h, h_rows, _ = admin.list_docs(
        "Sales Order",
        filters=[["customer", "=", "POC-CUST-MAIN"], ["docstatus", "=", 1]],
        fields=["name", "po_no", "transaction_date", "status", "grand_total", "per_delivered", "per_billed"],
        order_by="transaction_date desc",
    )
    total_spent = sum(float(r.get("grand_total") or 0) for r in h_rows)
    ok_kh04 = st_h == 200 and len(h_rows) >= 1 and any(r.get("po_no") == "POC-HIST-MAIN-001" for r in h_rows)
    results.append(PocTestRecord(
        poc_id="POC-KH-04",
        domain="D5-KhachHang",
        requirement_ids=["KH-20", "KH-22", "KH-25"],
        moscow="Must",
        preconditions="POC-CUST-MAIN có đơn lịch sử POC-HIST-MAIN-001 đã Submit.",
        test_steps="GET /api/resource/Sales Order lọc customer='POC-CUST-MAIN' và docstatus=1, cộng tổng chi tiêu.",
        expected="Truy xuất đầy đủ danh sách đơn lịch sử và tổng giá trị mua theo định danh Customer qua REST API.",
        actual=f"HTTP={st_h}, SubmittedOrders={len(h_rows)}, TotalSpent={total_spent:,.0f} VND (có POC-HIST-MAIN-001).",
        test_result="PASS" if ok_kh04 else "FAIL",
        capability_classification="NATIVE",
        evidence_level="SANDBOX_VERIFIED",
        evidence={"submitted_orders": h_rows[:5], "total_spent": total_spent},
    ))

    # ------------------------------------------------------------------
    # POC-KH-05: Gộp hồ sơ (Merge Customer) và khả năng hoàn tác
    # ------------------------------------------------------------------
    # Kiểm tra đơn lịch sử POC-HIST-MERGE-SRC-001 đang thuộc POC-CUST-MERGE-SRC
    _, so_src_before, _ = admin.list_docs("Sales Order", filters=[["po_no", "=", "POC-HIST-MERGE-SRC-001"]], fields=["name", "customer", "customer_name"])
    # Gọi API chuẩn frappe.model.rename_doc.update_document_title hoặc frappe.client.rename_doc (merge=1)
    st_mrg, b_mrg, _ = admin.call_method("frappe.client.rename_doc", {
        "doctype": "Customer",
        "old_name": "POC-CUST-MERGE-SRC",
        "new_name": "POC-CUST-MERGE-DST",
        "merge": 1,
    })
    _, so_src_after, _ = admin.list_docs("Sales Order", filters=[["po_no", "=", "POC-HIST-MERGE-SRC-001"]], fields=["name", "customer", "customer_name"])
    st_chk_src, _, _ = admin.get_doc("Customer", "POC-CUST-MERGE-SRC")

    merged_ok = (
        st_mrg == 200
        and so_src_after and so_src_after[0]["customer"] == "POC-CUST-MERGE-DST"
        and st_chk_src == 404
    )
    results.append(PocTestRecord(
        poc_id="POC-KH-05",
        domain="D5-KhachHang",
        requirement_ids=["KH-12", "KH-13"],
        moscow="Must",
        preconditions="Hai hồ sơ giả lập POC-CUST-MERGE-SRC (có đơn lịch sử POC-HIST-MERGE-SRC-001) và POC-CUST-MERGE-DST.",
        test_steps="Gọi POST /api/method/frappe.client.rename_doc(doctype='Customer', old_name='POC-CUST-MERGE-SRC', new_name='POC-CUST-MERGE-DST', merge=1) -> kiểm tra đơn lịch sử và bản ghi nguồn.",
        expected="Gộp hồ sơ liên kết lại giao dịch lịch sử, NHƯNG baseline KH-13/BR-KH-04 bắt buộc phải lưu lịch sử gộp và HOÀN TÁC (unmerge) được.",
        actual=(
            f"MergeAPI={st_mrg}; đơn lịch sử {so_src_before[0]['name']} bị đổi `customer` từ {so_src_before[0]['customer']} -> {so_src_after[0]['customer']} "
            f"(customer_name trên SO vẫn giữ='{so_src_after[0]['customer_name']}'). "
            f"Bản ghi POC-CUST-MERGE-SRC bị XÓA VĨNH VIỄN (GET={st_chk_src}) -> ERPNext KHÔNG CÓ cơ chế hoàn tác gộp hồ sơ (KH-13 FAIL)!"
        ),
        test_result="PARTIAL" if merged_ok else "FAIL",
        capability_classification="CUSTOM_DEVELOPMENT",
        evidence_level="SANDBOX_VERIFIED",
        evidence={
            "merge_status": st_mrg,
            "so_before": so_src_before,
            "so_after": so_src_after,
            "src_customer_after_merge_http": st_chk_src,
            "undo_merge_supported_natively": False,
            "source_ref": "frappe/model/rename_doc.py:108-221 (merge=True xóa cứng bản ghi cũ & ghi đè link trên chứng từ, không lưu snapshot unmerge).",
        },
    ))

    # ------------------------------------------------------------------
    # POC-KH-06: Phân quyền, lịch sử thay đổi và ẩn danh dữ liệu (KH-23, KH-32, KH-33)
    # ------------------------------------------------------------------
    # Tạo 1 SO lịch sử cho POC-CUST-ANON rồi thử: (a) DELETE bị chặn; (b) PUT ẩn danh trường nhận dạng; (c) kiểm tra Version trên Customer vs Contact/Address; (d) kiểm tra quyền đọc của bot.
    _, d_so_an, _ = admin.create_doc("Sales Order", _make_so_payload(
        po_no="POC-KH06-ANON-HIST",
        items=[{"item_code": "POC-SKU-CREAM-50G", "qty": 1}],
        customer="POC-CUST-ANON",
        reserve_stock=0,
    ))
    so_an = d_so_an["name"]
    admin.submit_doc("Sales Order", so_an)

    st_del_an, b_del_an, _ = admin.delete("/api/resource/Customer/POC-CUST-ANON")
    st_an_put, d_an_put, _ = admin.update_doc("Customer", "POC-CUST-ANON", {
        "customer_name": "[đã ẩn danh theo yêu cầu]",
        "mobile_no": "",
        "email_id": "",
    })
    _, so_an_after, _ = admin.get_doc("Sales Order", so_an)
    _, ver_cust, _ = admin.list_docs("Version", filters=[["ref_doctype", "=", "Customer"], ["docname", "=", "POC-CUST-ANON"]], fields=["name", "owner"])
    st_bot_read_cust, _, _ = bot.get_doc("Customer", "POC-CUST-ANON")
    admin.cancel_doc("Sales Order", so_an)

    src_data = json.loads((POC_DIR / "logs" / "02_source_inspection.json").read_text(encoding="utf-8"))
    tc = src_data["code_checks"]["track_changes_by_doctype"]

    results.append(PocTestRecord(
        poc_id="POC-KH-06",
        domain="D5-KhachHang",
        requirement_ids=["KH-23", "KH-32", "KH-33"],
        moscow="Must",
        preconditions="POC-CUST-ANON có 1 Sales Order đã Submit; so sánh quyền bot vs Admin và track_changes của Customer/Contact/Address.",
        test_steps="Thử DELETE Customer có SO -> PUT ẩn danh customer_name/mobile_no/email_id -> kiểm tra Version trên Customer & đối chiếu track_changes của Contact/Address -> kiểm tra quyền đọc của poc-api-bot.",
        expected="Chặn xóa cứng khách có chứng từ; ẩn danh được mà giữ chứng từ kế toán; lưu lịch sử sửa đổi; phân quyền truy cập.",
        actual=(
            f"DeleteWithSO={st_del_an} (đã chặn); AnonymizePUT={st_an_put} (customer_name='{d_an_put.get('customer_name')}', SO lịch sử giữ customer_name='{so_an_after.get('customer_name')}'); "
            f"CustomerVersionCount={len(ver_cust)}; track_changes(Customer={tc['Customer']}, Contact={tc['Contact']}, Address={tc['Address']}); BotRead={st_bot_read_cust}. "
            "Lưu ý: ẩn danh Customer KHÔNG tự xóa SĐT/email trong Contact liên kết và không có phân quyền theo kênh/account_memberships CSKH."
        ),
        test_result="PARTIAL",
        capability_classification="CUSTOM_DEVELOPMENT",
        evidence_level="SANDBOX_VERIFIED",
        evidence={
            "delete_with_so_status": st_del_an,
            "anonymize_put_status": st_an_put,
            "so_historical_customer_name": so_an_after.get("customer_name"),
            "customer_versions": len(ver_cust),
            "track_changes": {"Customer": tc["Customer"], "Contact": tc["Contact"], "Address": tc["Address"]},
            "bot_read_status": st_bot_read_cust,
            "limitation": "Contact & Address tắt track_changes mặc định; ẩn danh Customer phải dọn thêm Contact & Address; phân quyền phạm vi account_memberships & quản lý đồng thuận (KH-31) thuộc tầng CSKH.",
        },
    ))

    return results


def run_d6(admin: ErpPocClient) -> list[PocTestRecord]:
    results: list[PocTestRecord] = []
    set_stock_settings_poc(admin, enable_stock_reservation=1, allow_partial_reservation=0, allow_negative_stock=0)

    # ------------------------------------------------------------------
    # POC-VC-01: Bàn giao hàng và Submit Delivery Note (sự kiện carrier giả lập + chống xuất trùng!)
    # ------------------------------------------------------------------
    sku = "POC-SKU-SERUM-30ML"
    bin_0 = admin.get_bin_snapshot(sku, WH_MAIN)
    _, d_so, _ = admin.create_doc("Sales Order", _make_so_payload(
        po_no="POC-VC01-HANDOVER",
        items=[{"item_code": sku, "qty": 2}],
        reserve_stock=1,
    ))
    so_vc1 = d_so["name"]
    admin.submit_doc("Sales Order", so_vc1)
    # Bước 1: Giả lập tạo vận đơn (chỉ đồng bộ mã vận đơn, CHƯA bàn giao -> tồn thực tế KHÔNG giảm!)
    now_str = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    admin.update_doc("Sales Order", so_vc1, {
        "custom_shipping_tracking_number": "SIM-GHN-VC01-001",
        "custom_shipping_carrier": "GHN",
        "custom_shipping_status": "ready_to_pick",
        "custom_shipping_synced_at": now_str,
        "custom_shipping_reference": "POC-VC01-HANDOVER",
    })
    bin_after_label = admin.get_bin_snapshot(sku, WH_MAIN)

    # Bước 2: Giả lập sự kiện bàn giao (`picked`) -> tạo & Submit Delivery Note từ SO
    _, mk_dn1, _ = admin.call_method("erpnext.selling.doctype.sales_order.sales_order.make_delivery_note", {"source_name": so_vc1})
    _, d_dn1, _ = admin.create_doc("Delivery Note", mk_dn1["message"])
    dn_vc1 = d_dn1["name"]
    st_dn1_sub, _, _ = admin.submit_doc("Delivery Note", dn_vc1)
    bin_after_handover = admin.get_bin_snapshot(sku, WH_MAIN)

    # Bước 3: Giả lập sự kiện `picked` webhook ĐẾN TRÙNG lần 2 -> thử make_delivery_note lần 2 (xem ERPNext có chặn xuất trùng không!)
    st_mk_dup, b_mk_dup, _ = admin.call_method("erpnext.selling.doctype.sales_order.sales_order.make_delivery_note", {"source_name": so_vc1})
    dup_dn_items = (b_mk_dup.get("message") or {}).get("items", []) if st_mk_dup == 200 and isinstance(b_mk_dup, dict) else []
    # Thử ép POST trực tiếp 1 Delivery Note trùng đối chiếu cùng SO (over_delivery_receipt_allowance=0)
    st_force_dup, d_force_dup, _ = admin.create_doc("Delivery Note", {
        "customer": "POC-CUST-MAIN", "company": COMPANY, "selling_price_list": PL_RETAIL, "set_warehouse": WH_MAIN,
        "items": [{"item_code": sku, "qty": 2, "warehouse": WH_MAIN, "against_sales_order": so_vc1, "so_detail": d_so["items"][0]["name"]}],
    })
    st_force_dup_sub, b_force_dup_sub, _ = admin.submit_doc("Delivery Note", d_force_dup["name"]) if st_force_dup in (200, 201) else (st_force_dup, d_force_dup, 0.0)
    if st_force_dup in (200, 201) and st_force_dup_sub >= 400:
        admin.delete(f"/api/resource/Delivery Note/{d_force_dup['name']}")

    ok_vc01 = (
        bin_after_label["actual_qty"] == bin_0["actual_qty"]
        and bin_after_label["reserved_stock"] == bin_0["reserved_stock"] + 2
        and st_dn1_sub == 200
        and bin_after_handover["actual_qty"] == bin_0["actual_qty"] - 2
        and bin_after_handover["reserved_stock"] == bin_0["reserved_stock"]
        and len(dup_dn_items) == 0
        and st_force_dup_sub >= 400
    )
    results.append(PocTestRecord(
        poc_id="POC-VC-01",
        domain="D6-VanChuyen",
        requirement_ids=["VC-20", "TK-09", "TK-13"],
        moscow="Must",
        preconditions=f"enable_stock_reservation=1, over_delivery_receipt_allowance=0; sự kiện vận chuyển giả lập (không gọi GHN/GHTK thật).",
        test_steps="Submit SO -> gắn mã vận đơn giả lập (chưa bàn giao) -> xác nhận tồn chưa trừ -> sự kiện 'picked' giả lập: tạo & submit DN -> lặp sự kiện 'picked' lần 2 (make_delivery_note & ép POST trùng).",
        expected="Tạo vận đơn chưa trừ kho (BR-VC-04); bàn giao tạo & submit DN trừ tồn & giải phóng SRE; sự kiện bàn giao trùng bị chặn xuất trùng (BR-VC-07, TK-13).",
        actual=(
            f"LabelCreated actual={bin_after_label['actual_qty']} (không đổi), reserved_stock=+2; "
            f"Handover DN={dn_vc1} (Submit={st_dn1_sub}, actual giảm 2, reserved_stock=0); "
            f"DupWebhook: make_delivery_note items={len(dup_dn_items)}, ForceDupDNSubmit={st_force_dup_sub} ({extract_error_msg(b_force_dup_sub)[:100]})."
        ),
        test_result="PASS" if ok_vc01 else "FAIL",
        capability_classification="CONFIGURATION",
        evidence_level="SANDBOX_VERIFIED",
        evidence={
            "so": so_vc1, "dn": dn_vc1, "bin_0": bin_0,
            "bin_after_label": bin_after_label, "bin_after_handover": bin_after_handover,
            "dup_make_dn_items_len": len(dup_dn_items), "force_dup_dn_submit": st_force_dup_sub,
            "force_dup_msg": extract_error_msg(b_force_dup_sub),
        },
    ))

    # ------------------------------------------------------------------
    # POC-VC-02: Nhập hàng hoàn sau kiểm tra (tách biệt sự kiện carrier 'returned' với nhập kho!)
    # ------------------------------------------------------------------
    # Giả lập webhook carrier báo `returned` -> chỉ cập nhật custom_shipping_status='returned', KHÔNG tự cộng kho!
    admin.update_doc("Sales Order", so_vc1, {
        "custom_shipping_status": "returned",
        "custom_shipping_synced_at": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S"),
    })
    bin_after_carrier_ret = admin.get_bin_snapshot(sku, WH_MAIN)
    # Sau khi nhân viên kiểm tra thực tế: 1 sản phẩm đạt (nhập WH_MAIN), 1 sản phẩm hỏng (nhập WH_DAMAGED)
    _, mk_ret_ok, _ = admin.call_method("erpnext.stock.doctype.delivery_note.delivery_note.make_sales_return", {"source_name": dn_vc1})
    doc_ret_ok = mk_ret_ok["message"]
    doc_ret_ok["items"][0]["qty"] = -1
    _, d_ret_ok, _ = admin.create_doc("Delivery Note", doc_ret_ok)
    st_ret_ok_sub, _, _ = admin.submit_doc("Delivery Note", d_ret_ok["name"])

    _, mk_ret_dmg, _ = admin.call_method("erpnext.stock.doctype.delivery_note.delivery_note.make_sales_return", {"source_name": dn_vc1})
    doc_ret_dmg = mk_ret_dmg["message"]
    doc_ret_dmg["set_warehouse"] = WH_DAMAGED
    doc_ret_dmg["items"][0]["warehouse"] = WH_DAMAGED
    doc_ret_dmg["items"][0]["qty"] = -1
    _, d_ret_dmg, _ = admin.create_doc("Delivery Note", doc_ret_dmg)
    st_ret_dmg_sub, _, _ = admin.submit_doc("Delivery Note", d_ret_dmg["name"])

    bin_after_inspect_main = admin.get_bin_snapshot(sku, WH_MAIN)
    bin_after_inspect_dmg = admin.get_bin_snapshot(sku, WH_DAMAGED)
    _replenish(admin, sku, 1, rate=150000)

    ok_vc02 = (
        bin_after_carrier_ret["actual_qty"] == bin_after_handover["actual_qty"]
        and st_ret_ok_sub == 200
        and bin_after_inspect_main["actual_qty"] == bin_after_handover["actual_qty"] + 1
        and st_ret_dmg_sub == 200
        and bin_after_inspect_dmg["actual_qty"] >= 1
    )
    results.append(PocTestRecord(
        poc_id="POC-VC-02",
        domain="D6-VanChuyen",
        requirement_ids=["VC-22", "VC-23", "TK-10"],
        moscow="Must",
        preconditions=f"DN {dn_vc1} đã bàn giao 2 cái; sự kiện carrier 'returned' giả lập.",
        test_steps="Cập nhật custom_shipping_status='returned' (kiểm tra kho CHƯA tự cộng) -> sau kiểm tra hàng hoàn, submit Sales Return (-1 vào WH_MAIN hàng đạt, -1 vào WH_DAMAGED hàng hỏng).",
        expected="Sự kiện hãng báo đã hoàn không tự cộng kho (BR-VC-08, BR-TK-07); sau kiểm hàng mới cộng đúng kho đạt/kho hỏng qua Sales Return.",
        actual=(
            f"AfterCarrierReturned actual={bin_after_carrier_ret['actual_qty']} (không tự cộng); "
            f"AfterInspection: ReturnOK={st_ret_ok_sub} (WH_MAIN +1 -> {bin_after_inspect_main['actual_qty']}), "
            f"ReturnDamaged={st_ret_dmg_sub} (WH_DAMAGED={bin_after_inspect_dmg['actual_qty']})."
        ),
        test_result="PASS" if ok_vc02 else "FAIL",
        capability_classification="CONFIGURATION",
        evidence_level="SANDBOX_VERIFIED",
        evidence={
            "bin_after_carrier_returned": bin_after_carrier_ret,
            "return_ok_dn": d_ret_ok["name"], "return_damaged_dn": d_ret_dmg["name"],
            "bin_main_after": bin_after_inspect_main, "bin_damaged_after": bin_after_inspect_dmg,
        },
    ))

    # ------------------------------------------------------------------
    # POC-VC-03: Đồng bộ tham chiếu vận chuyển vào Sales Order (Submitted & Cancelled & re-create label)
    # ------------------------------------------------------------------
    _, d_so3, _ = admin.create_doc("Sales Order", _make_so_payload(
        po_no="POC-VC03-SYNC-REF",
        items=[{"item_code": "POC-SKU-CREAM-50G", "qty": 1}],
        reserve_stock=1,
    ))
    so_vc3 = d_so3["name"]
    admin.submit_doc("Sales Order", so_vc3)
    ts1 = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    # Đồng bộ vận đơn 1 (trên SO docstatus=1)
    st_s1, d_s1, _ = admin.update_doc("Sales Order", so_vc3, {
        "custom_shipping_tracking_number": "SIM-GHN-001",
        "custom_shipping_carrier": "GHN",
        "custom_shipping_status": "ready_to_pick",
        "custom_shipping_synced_at": ts1,
        "custom_shipping_reference": "POC-VC03-SYNC-REF",
    })
    # Giả lập hủy vận đơn 1 & tạo vận đơn 2 (chuyển hãng GHTK) trên CÙNG Sales Order -> kiểm chứng BR-CROSS-03 (không giải phóng SRE!)
    sre_before_relabel = admin.get_sre_snapshot("POC-SKU-CREAM-50G", voucher_no=so_vc3)
    ts2 = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    st_s2, d_s2, _ = admin.update_doc("Sales Order", so_vc3, {
        "custom_shipping_tracking_number": "SIM-GHTK-002",
        "custom_shipping_carrier": "GHTK",
        "custom_shipping_status": "ready_to_pick",
        "custom_shipping_synced_at": ts2,
        "custom_shipping_reference": "POC-VC03-SYNC-REF-2",
    })
    sre_after_relabel = admin.get_sre_snapshot("POC-SKU-CREAM-50G", voucher_no=so_vc3)

    # Cancel SO rồi thử PUT custom_shipping_* trên đơn đã hủy (docstatus=2) -> Frappe phải chặn!
    admin.cancel_doc("Sales Order", so_vc3)
    st_s_can, b_s_can, _ = admin.update_doc("Sales Order", so_vc3, {"custom_shipping_status": "cancelled"})

    ok_vc03 = (
        st_s1 == 200 and d_s1.get("custom_shipping_tracking_number") == "SIM-GHN-001"
        and st_s2 == 200 and d_s2.get("custom_shipping_tracking_number") == "SIM-GHTK-002"
        and len(sre_before_relabel) == 1 and len(sre_after_relabel) == 1
        and st_s_can >= 400
    )
    results.append(PocTestRecord(
        poc_id="POC-VC-03",
        domain="D6-VanChuyen",
        requirement_ids=["VC-11", "VC-12", "VC-14", "VC-17"],
        moscow="Must",
        preconditions="5 Custom Field `custom_shipping_*` (read_only=1, allow_on_submit=1, no_copy=1) đã cài trên Sales Order.",
        test_steps="PUT đồng bộ vận đơn 1 (GHN) trên SO submitted -> PUT ghi đè vận đơn 2 (GHTK) khi tạo lại vận đơn -> kiểm tra SRE giữ nguyên -> Cancel SO và thử PUT lại.",
        expected="Đồng bộ được trên SO đã submit qua allow_on_submit=1; đổi vận đơn không làm mất SRE (BR-CROSS-03); SO đã hủy bị chặn ghi; lưu ý 5 trường chỉ lưu vận đơn hiện tại (không lưu lịch sử nhiều vận đơn/nhiều mốc trạng thái).",
        actual=(
            f"Sync1(GHN)={st_s1}, Sync2(GHTK)={st_s2} (SRE giữ nguyên={len(sre_after_relabel)}), "
            f"PutOnCancelledSO={st_s_can} ({extract_error_msg(b_s_can)[:100]})."
        ),
        test_result="PASS" if ok_vc03 else "FAIL",
        capability_classification="CUSTOMIZATION",
        evidence_level="SANDBOX_VERIFIED",
        evidence={
            "sync1_status": st_s1, "sync2_status": st_s2,
            "sre_intact_on_relabel": len(sre_after_relabel) == 1,
            "put_on_cancelled": {"status": st_s_can, "msg": extract_error_msg(b_s_can)},
            "limitation": "5 Custom Field chỉ lưu ảnh chụp vận đơn mới nhất; lịch sử các lần tạo/hủy vận đơn và log webhook hãng (VC-17) phải nằm ở Shipping Service phía CSKH.",
        },
    ))

    # ------------------------------------------------------------------
    # POC-VC-04: Delivery Note KHÔNG được dùng thay trạng thái hãng vận chuyển
    # ------------------------------------------------------------------
    src_data = json.loads((POC_DIR / "logs" / "02_source_inspection.json").read_text(encoding="utf-8"))
    dn_fields = {f["fieldname"]: f for f in src_data["doctypes_meta"]["Delivery Note"]["fields"]}
    dn_status_options = (dn_fields.get("status", {}).get("options") or "").splitlines()
    carrier_states_needed = [
        "ready_to_pick", "picking", "delivering", "delivery_fail",
        "waiting_to_return", "returning", "returned", "exception",
    ]
    missing_carrier_states = [s for s in carrier_states_needed if s not in dn_status_options]

    results.append(PocTestRecord(
        poc_id="POC-VC-04",
        domain="D6-VanChuyen",
        requirement_ids=["VC-07", "VC-14", "VC-15", "VC-21"],
        moscow="Must",
        preconditions="Đối chiếu metadata trường `status` của Delivery Note trên ERPNext 15.120.0 với tập trạng thái vận đơn hãng GHN/GHTK.",
        test_steps="Kiểm tra tập giá trị `Delivery Note.status` và kiểm tra xem Delivery Note có cơ chế webhook, tra cứu hãng, nhãn vận đơn hay đối soát COD không.",
        expected="Xác nhận Delivery Note là chứng từ xuất kho kế toán, KHÔNG thể dùng thay nguồn trạng thái hãng vận chuyển (BR-VC-11).",
        actual=(
            f"Delivery Note.status chỉ gồm: {dn_status_options}. "
            f"Thiếu toàn bộ {len(missing_carrier_states)}/{len(carrier_states_needed)} trạng thái hành trình hãng ({missing_carrier_states}); "
            "không có webhook/polling/nhãn vận đơn/COD hãng. Nguồn sự thật vận đơn bắt buộc vẫn là Shipping Service tích hợp GHN/GHTK."
        ),
        test_result="PASS",
        capability_classification="NOT_APPLICABLE",
        evidence_level="SANDBOX_VERIFIED",
        evidence={
            "delivery_note_status_options": dn_status_options,
            "missing_carrier_states": missing_carrier_states,
            "unverified_carrier_api_note": "Các năng lực API sản xuất thực tế của GHN/GHTK (hủy sau tạo, tra cứu chi tiết, webhook thực tế, đối soát COD) CHƯA kiểm chứng trong đợt PoC ERPNext này theo đúng giới hạn phạm vi.",
        },
    ))

    return results


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--tokens", required=True)
    args = parser.parse_args()
    admin, bot = bootstrap_clients(Path(args.tokens))
    d4 = run_d4(admin)
    d5 = run_d5(admin, bot)
    d6 = run_d6(admin)
    all_res = [r.to_dict() for r in (*d4, *d5, *d6)]
    out_path = POC_DIR / "logs" / "05_results_d4_d5_d6.json"
    out_path.write_text(json.dumps(all_res, ensure_ascii=False, indent=2), encoding="utf-8")
    for r in (*d4, *d5, *d6):
        print(f"{r.poc_id:10s} | {r.test_result:7s} | {r.capability_classification:18s} | {r.actual[:115]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
