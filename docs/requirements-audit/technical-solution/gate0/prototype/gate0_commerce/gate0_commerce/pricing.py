"""Promotion Engine duy nhất & thuật toán tiền tệ VND chính xác (OPEN-01, OPEN-02, OPEN-07, TI-F02).

- Dùng hoàn toàn Decimal + ROUND_HALF_UP + Largest Remainder.
- Không chia thô line_discount / qty về 2 chữ số gây lệch 290,001đ.
- Chỉ 1 Promotion Engine có thẩm quyền (không trộn native Pricing Rule / Coupon Code).
- Quote hash xác định (không chứa timestamp/random).
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime
from decimal import Decimal, ROUND_HALF_UP
from typing import Any
from zoneinfo import ZoneInfo

import frappe

VN_TZ = ZoneInfo("Asia/Ho_Chi_Minh")


def now_vn() -> datetime:
    return datetime.now(VN_TZ).replace(tzinfo=None)


def round_vnd(val: Decimal) -> int:
    return int(val.quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def largest_remainder_allocate(total_vnd: int, weights: list[tuple[str, int]]) -> dict[str, int]:
    """Phân bổ số nguyên VND xác định bằng Largest Remainder, đảm bảo tổng phân bổ == total_vnd."""
    if total_vnd <= 0 or not weights:
        return {k: 0 for k, _ in weights}
    total_weight = sum(w for _, w in weights)
    if total_weight <= 0:
        return {k: 0 for k, _ in weights}

    floors: dict[str, int] = {}
    rems: list[tuple[Decimal, str]] = []
    allocated_sum = 0
    for key, w in weights:
        if w <= 0:
            floors[key] = 0
            rems.append((Decimal("0"), key))
            continue
        exact = (Decimal(total_vnd) * Decimal(w)) / Decimal(total_weight)
        fl = int(exact)  # non-negative integer floor
        floors[key] = fl
        allocated_sum += fl
        rems.append((exact - Decimal(fl), key))

    leftover = total_vnd - allocated_sum
    # Phân xử phần dư xác định: phần thập phân lớn nhất trước, bằng nhau theo key tăng dần
    rems.sort(key=lambda pair: (-pair[0], pair[1]))
    for idx in range(leftover):
        _, key = rems[idx]
        floors[key] += 1
    return floors


def compute_unit_values_6dp(price_list_rate_vnd: int, qty: int, line_discount_vnd: int) -> tuple[float, float, int]:
    """Tính rate & discount_amount 6 chữ số thập phân sao cho round(rate * qty, 2) == net_line_total_vnd.

    Đảm bảo khớp 0đ tuyệt đối cho mọi qty nguyên 1 <= qty <= 9,999 với precision trường rate = 6
    (cột MariaDB decimal(21,9)), đồng thời bảo toàn nguyên price_list_rate gốc.
    """
    if qty <= 0:
        raise ValueError("qty phải > 0")
    gross_vnd = price_list_rate_vnd * qty
    if line_discount_vnd < 0 or line_discount_vnd > gross_vnd:
        raise ValueError(f"line_discount_vnd={line_discount_vnd} vượt quá gross={gross_vnd}")
    net_line_vnd = gross_vnd - line_discount_vnd
    rate_dec = (Decimal(net_line_vnd) / Decimal(qty)).quantize(Decimal("0.000001"), rounding=ROUND_HALF_UP)
    disc_dec = (Decimal(price_list_rate_vnd) - rate_dec).quantize(Decimal("0.000001"), rounding=ROUND_HALF_UP)
    # Kiểm chứng cứng không sai dù 0.01đ
    recalc_amount = (rate_dec * Decimal(qty)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    if recalc_amount != Decimal(net_line_vnd):
        raise ValueError(
            f"VND_PRECISION_DRIFT: qty={qty}, net={net_line_vnd}, rate={rate_dec}, recalc={recalc_amount}"
        )
    return float(rate_dec), float(disc_dec), net_line_vnd


def compute_partial_return_refund_vnd(
    net_line_total_vnd: int,
    ordered_qty: int,
    already_returned_qty: int,
    return_qty: int,
) -> int:
    """Tính tiền hoàn cho trả một phần theo OPEN-07 bằng Largest Remainder tích lũy xác định.

    Ví dụ: 290,000đ cho 3 sp -> đơn vị 1: 96,667đ, đơn vị 2: 96,667đ, đơn vị 3: 96,666đ (tổng 290,000đ).
    """
    if return_qty <= 0 or already_returned_qty < 0 or already_returned_qty + return_qty > ordered_qty:
        raise ValueError("Số lượng trả không hợp lệ so với số lượng đã giao.")
    base = net_line_total_vnd // ordered_qty
    rem = net_line_total_vnd % ordered_qty
    # Các đơn vị đầu tiên [0..rem-1] nhận base + 1, các đơn vị sau nhận base
    total = 0
    for idx in range(already_returned_qty, already_returned_qty + return_qty):
        total += base + (1 if idx < rem else 0)
    return total


def fetch_effective_item_price_vnd(item_code: str, price_list: str, as_of_date: str) -> int:
    """Đọc giá gốc Item Price còn hiệu lực theo ngày VN (bảo toàn giá gốc trong Item Price)."""
    rows = frappe.db.sql(
        """
        SELECT price_list_rate
        FROM `tabItem Price`
        WHERE item_code = %s
          AND price_list = %s
          AND selling = 1
          AND (valid_from IS NULL OR valid_from <= %s)
          AND (valid_upto IS NULL OR valid_upto >= %s)
        ORDER BY COALESCE(valid_from, '1900-01-01') DESC, modified DESC
        LIMIT 1
        """,
        (item_code, price_list, as_of_date, as_of_date),
        as_dict=True,
    )
    if not rows:
        frappe.throw(
            f"ITEM_PRICE_NOT_FOUND: Không có giá bán hiệu lực cho SKU '{item_code}' trên bảng giá '{price_list}'.",
            frappe.ValidationError,
        )
    rate_dec = Decimal(str(rows[0]["price_list_rate"]))
    if rate_dec < 0:
        frappe.throw(f"ITEM_PRICE_NEGATIVE: Giá bán âm cho SKU '{item_code}'.", frappe.ValidationError)
    return round_vnd(rate_dec)


def _policy_eligible_discount(
    policy: dict[str, Any],
    lines: list[dict[str, Any]],
    subtotal_vnd: int,
    cskh_contact_id: str,
    now_dt: datetime,
    exclude_sales_order: str | None = None,
) -> tuple[bool, str | None, int, dict[str, int]]:
    """Kiểm tra điều kiện & tính tiền giảm + phân bổ từng dòng cho 1 Promotion Policy."""
    if not int(policy.get("enabled") or 0):
        return False, "POLICY_DISABLED", 0, {}
    if policy.get("valid_from") and now_dt < policy["valid_from"]:
        return False, "POLICY_NOT_STARTED", 0, {}
    if policy.get("valid_upto") and now_dt > policy["valid_upto"]:
        return False, "POLICY_EXPIRED", 0, {}

    min_amt = int(policy.get("min_order_amount_vnd") or 0)
    if subtotal_vnd < min_amt:
        return False, "PROMO_MIN_ORDER_NOT_MET", 0, {}

    # Bất biến #1: max_total_uses == 0 hoặc max_per_customer == 0 mang nghĩa KHÔNG GIỚI HẠN!
    # Bất biến #2: khi sửa đơn vẫn giữ voucher cũ, loại trừ chính đơn hiện tại khỏi bộ đếm sử dụng!
    max_total = int(policy.get("max_total_uses") or 0)
    max_per_cust = int(policy.get("max_per_customer") or 0)

    if max_total > 0:
        if exclude_sales_order:
            active_total = frappe.db.sql(
                """
                SELECT COUNT(*) FROM `tabGate0 Coupon Usage`
                WHERE policy_code = %s AND status = 'active' AND sales_order != %s
                """,
                (policy["policy_code"], exclude_sales_order),
            )[0][0]
        else:
            active_total = int(policy.get("used_count") or 0)
        if int(active_total) >= max_total:
            return False, "VOUCHER_TOTAL_LIMIT_REACHED", 0, {}

    if max_per_cust > 0:
        if exclude_sales_order:
            cust_used = frappe.db.sql(
                """
                SELECT COUNT(*) FROM `tabGate0 Coupon Usage`
                WHERE policy_code = %s AND cskh_contact_id = %s
                  AND status = 'active' AND sales_order != %s
                """,
                (policy["policy_code"], cskh_contact_id, exclude_sales_order),
            )[0][0]
        else:
            cust_used = frappe.db.sql(
                """
                SELECT COUNT(*) FROM `tabGate0 Coupon Usage`
                WHERE policy_code = %s AND cskh_contact_id = %s AND status = 'active'
                """,
                (policy["policy_code"], cskh_contact_id),
            )[0][0]
        if int(cust_used) >= max_per_cust:
            return False, "VOUCHER_CUSTOMER_LIMIT_REACHED", 0, {}

    scope = str(policy.get("discount_scope") or "order")
    eligible_set: set[str] | None = None
    if policy.get("eligible_items_json"):
        raw = json.loads(policy["eligible_items_json"])
        if raw:
            eligible_set = set(raw)

    if scope == "item" and eligible_set is not None:
        eligible_lines = [ln for ln in lines if ln["item_code"] in eligible_set]
    elif eligible_set is not None:
        eligible_lines = [ln for ln in lines if ln["item_code"] in eligible_set]
    else:
        eligible_lines = list(lines)

    eligible_base_vnd = sum(ln["gross_vnd"] for ln in eligible_lines)
    if eligible_base_vnd <= 0:
        return False, "PROMO_NO_ELIGIBLE_ITEMS", 0, {}

    disc_type = str(policy.get("discount_type") or "fixed")
    disc_val = Decimal(str(policy.get("discount_value") or 0))
    if disc_type == "percent":
        raw_disc = round_vnd(Decimal(eligible_base_vnd) * disc_val / Decimal("100"))
    else:
        raw_disc = round_vnd(disc_val)

    max_cap = int(policy.get("max_discount_vnd") or 0)
    if max_cap > 0 and raw_disc > max_cap:
        raw_disc = max_cap
    if raw_disc > eligible_base_vnd:
        raw_disc = eligible_base_vnd
    if raw_disc <= 0:
        return False, "PROMO_ZERO_DISCOUNT", 0, {}

    # Chỉ phân bổ vào các dòng ĐỦ ĐIỀU KIỆN — SKU không thuộc chương trình nhận đúng 0đ (TI-F02)
    weights = [(ln["line_key"], ln["gross_vnd"]) for ln in eligible_lines]
    alloc = largest_remainder_allocate(raw_disc, weights)
    full_alloc = {ln["line_key"]: alloc.get(ln["line_key"], 0) for ln in lines}
    return True, None, raw_disc, full_alloc


def compute_canonical_quote(
    *,
    cskh_contact_id: str,
    price_list: str,
    items: list[dict[str, Any]],
    voucher_code: str | None = None,
    shipping_fee_vnd: int = 0,
    shipping_discount_vnd: int = 0,
    prepaid_vnd: int = 0,
    override_discount_vnd: int = 0,
    exclude_sales_order: str | None = None,
    locked_policies: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Tính báo giá VND chính xác, chọn tối đa 1 KM theo OPEN-01 và sinh quote_hash xác định."""
    if not items:
        frappe.throw("Giỏ hàng trống.", frappe.ValidationError)

    now_dt = now_vn()
    as_of_date = now_dt.strftime("%Y-%m-%d")

    # Chuẩn hóa & xác minh trạng thái SKU còn kinh doanh + giá gốc sống
    norm_lines: list[dict[str, Any]] = []
    for idx, it in enumerate(items):
        item_code = str(it["item_code"])
        warehouse = str(it["warehouse"])
        qty = int(it["qty"])
        if qty <= 0:
            frappe.throw(f"Số lượng không hợp lệ cho '{item_code}'.", frappe.ValidationError)
        item_row = frappe.db.get_value(
            "Item", item_code, ["name", "disabled", "is_sales_item", "is_stock_item"], as_dict=True
        )
        if not item_row:
            frappe.throw(f"ITEM_NOT_FOUND: Không tồn tại SKU '{item_code}'.", frappe.ValidationError)
        if int(item_row.disabled or 0) == 1 or int(item_row.is_sales_item or 0) == 0:
            frappe.throw(
                f"ITEM_NOT_SELLABLE: SKU '{item_code}' đã ngừng kinh doanh hoặc bị khóa.",
                frappe.ValidationError,
            )
        price_vnd = fetch_effective_item_price_vnd(item_code, price_list, as_of_date)
        gross_vnd = price_vnd * qty
        norm_lines.append(
            {
                "line_key": f"{item_code}::{warehouse}::{idx}",
                "item_code": item_code,
                "warehouse": warehouse,
                "qty": qty,
                "price_list_rate_vnd": price_vnd,
                "gross_vnd": gross_vnd,
            }
        )

    subtotal_vnd = sum(ln["gross_vnd"] for ln in norm_lines)
    applied_policy_code: str | None = None
    applied_voucher_code: str | None = None
    applied_policy_version: int | None = None
    promo_discount_vnd = 0
    line_alloc: dict[str, int] = {ln["line_key"]: 0 for ln in norm_lines}

    # Giả định thiết kế (chốt 1 ưu đãi/đơn): override discount thay thế KM thường (không cộng dồn)
    if override_discount_vnd and int(override_discount_vnd) > 0:
        ov = min(int(override_discount_vnd), subtotal_vnd)
        promo_discount_vnd = ov
        applied_policy_code = "OVERRIDE_APPROVED"
        line_alloc = largest_remainder_allocate(ov, [(ln["line_key"], ln["gross_vnd"]) for ln in norm_lines])
    elif voucher_code:
        # Tra policy theo voucher_code (ưu tiên bản đã khóa nếu có)
        pol = None
        if locked_policies:
            for p in locked_policies.values():
                if p.get("voucher_code") == voucher_code:
                    pol = p
                    break
        if pol is None:
            rows = frappe.db.sql(
                "SELECT * FROM `tabGate0 Promotion Policy` WHERE voucher_code = %s",
                (voucher_code,),
                as_dict=True,
            )
            pol = rows[0] if rows else None
        if pol is None:
            frappe.throw(f"VOUCHER_NOT_FOUND: Mã '{voucher_code}' không tồn tại.", frappe.ValidationError)
        ok, err_code, disc, alloc = _policy_eligible_discount(
            pol, norm_lines, subtotal_vnd, cskh_contact_id, now_dt, exclude_sales_order=exclude_sales_order
        )
        if not ok:
            frappe.throw(
                f"{err_code}: Mã '{voucher_code}' không đủ điều kiện áp dụng.",
                frappe.ValidationError,
            )
        applied_policy_code = pol["policy_code"]
        applied_voucher_code = pol.get("voucher_code")
        applied_policy_version = int(pol.get("version") or 1)
        promo_discount_vnd = disc
        line_alloc = alloc
    else:
        # OPEN-01: Chọn 1 chương trình tự động có lợi nhất cho khách -> priority ASC -> policy_code ASC
        if locked_policies is not None:
            auto_rows = [p for p in locked_policies.values() if p.get("policy_type") == "auto"]
        else:
            auto_rows = frappe.db.sql(
                "SELECT * FROM `tabGate0 Promotion Policy` WHERE policy_type = 'auto' AND enabled = 1",
                as_dict=True,
            )
        candidates: list[tuple[int, int, str, dict[str, Any], int, dict[str, int]]] = []
        for pol in auto_rows:
            ok, _, disc, alloc = _policy_eligible_discount(
                pol, norm_lines, subtotal_vnd, cskh_contact_id, now_dt, exclude_sales_order=exclude_sales_order
            )
            if ok and disc > 0:
                candidates.append(
                    (-disc, int(pol.get("priority") or 100), str(pol["policy_code"]), pol, disc, alloc)
                )
        if candidates:
            candidates.sort(key=lambda t: (t[0], t[1], t[2]))
            _, _, _, best_pol, best_disc, best_alloc = candidates[0]
            applied_policy_code = best_pol["policy_code"]
            applied_policy_version = int(best_pol.get("version") or 1)
            promo_discount_vnd = best_disc
            line_alloc = best_alloc

    # Tính rate 6dp & net_line_total_vnd từng dòng
    out_items: list[dict[str, Any]] = []
    for ln in norm_lines:
        ld = int(line_alloc.get(ln["line_key"], 0))
        rate_6dp, disc_6dp, net_line_vnd = compute_unit_values_6dp(
            ln["price_list_rate_vnd"], ln["qty"], ld
        )
        out_items.append(
            {
                "item_code": ln["item_code"],
                "warehouse": ln["warehouse"],
                "qty": ln["qty"],
                "price_list_rate_vnd": ln["price_list_rate_vnd"],
                "gross_vnd": ln["gross_vnd"],
                "line_discount_vnd": ld,
                "net_line_total_vnd": net_line_vnd,
                "erp_rate_6dp": rate_6dp,
                "erp_discount_amount_6dp": disc_6dp,
            }
        )

    goods_net_total_vnd = sum(x["net_line_total_vnd"] for x in out_items)
    assert goods_net_total_vnd == subtotal_vnd - promo_discount_vnd

    ship_fee = max(0, int(shipping_fee_vnd or 0))
    ship_disc = min(ship_fee, max(0, int(shipping_discount_vnd or 0)))
    ship_final = ship_fee - ship_disc
    grand_total_vnd = goods_net_total_vnd + ship_final
    prepaid = max(0, int(prepaid_vnd or 0))
    cod_amount_vnd = max(0, grand_total_vnd - prepaid)

    # Bất biến #6: quote_hash xác định hoàn toàn (không timestamp, không random)
    hash_basis = {
        "cskh_contact_id": cskh_contact_id,
        "price_list": price_list,
        "applied_policy_code": applied_policy_code,
        "applied_policy_version": applied_policy_version,
        "subtotal_vnd": subtotal_vnd,
        "promo_discount_vnd": promo_discount_vnd,
        "goods_net_total_vnd": goods_net_total_vnd,
        "shipping_fee_final_vnd": ship_final,
        "grand_total_vnd": grand_total_vnd,
        "items": sorted(
            [
                {
                    "item_code": x["item_code"],
                    "warehouse": x["warehouse"],
                    "qty": x["qty"],
                    "price_list_rate_vnd": x["price_list_rate_vnd"],
                    "line_discount_vnd": x["line_discount_vnd"],
                    "net_line_total_vnd": x["net_line_total_vnd"],
                }
                for x in out_items
            ],
            key=lambda r: (r["item_code"], r["warehouse"]),
        ),
    }
    quote_hash = hashlib.sha256(
        json.dumps(hash_basis, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    ).hexdigest()

    return {
        "cskh_contact_id": cskh_contact_id,
        "price_list": price_list,
        "applied_policy_code": applied_policy_code,
        "applied_voucher_code": applied_voucher_code,
        "applied_policy_version": applied_policy_version,
        "subtotal_vnd": subtotal_vnd,
        "promo_discount_vnd": promo_discount_vnd,
        "goods_net_total_vnd": goods_net_total_vnd,
        "shipping_fee_vnd": ship_fee,
        "shipping_discount_vnd": ship_disc,
        "shipping_fee_final_vnd": ship_final,
        "grand_total_vnd": grand_total_vnd,
        "prepaid_vnd": prepaid,
        "cod_amount_vnd": cod_amount_vnd,
        "items": out_items,
        "quote_hash": quote_hash,
    }
