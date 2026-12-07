"""Promotion Engine duy nhất & thuật toán tiền tệ nguyên VND cho `cskh_commerce` (WP-PE-03).

Kế thừa trực tiếp từ `gate0_commerce/pricing.py` (đã qua Gate 0) và chuẩn hóa sang hệ bảng/DocType
chính thức của WP-PE-02 (`CSKH Promotion Policy`, `CSKH Promo Target Item`, `CSKH Promo Target Group`,
`CSKH Coupon Usage`).

Các bất biến tài chính & khuyến mãi bắt buộc trong mã:
- Một nguồn giá bán gốc duy nhất: `Item Price` chuẩn ERPNext lọc theo ngày hiệu lực `Asia/Ho_Chi_Minh`.
- Chỉ triển khai 4 loại khuyến mãi phạm vi Must (`KM-01`: giảm %, `KM-02`: giảm tiền cố định,
  `KM-03`: giảm theo sản phẩm / nhóm sản phẩm, `KM-04`: giảm theo giá trị đơn hàng).
- Tuyệt đối không chấp nhận đơn giá hay số tiền giảm do AI/client tự truyền làm dữ liệu có thẩm quyền.
- Làm tròn nguyên VND theo `ROUND_HALF_UP` (`OPEN-02`) + phân bổ `Largest Remainder` chỉ vào đúng tập
  dòng đủ điều kiện (`0đ` rò rỉ sang SKU không đủ điều kiện) + đơn giá 6 chữ số thập phân (`TD-01`)
  khớp `0đ` tuyệt đối giữa Báo giá, `Sales Order`, `Sales Order Item` và `Delivery Note` (`PG0-06`).
- Chọn tối đa 1 ưu đãi/đơn (`OPEN-01` / `DA-02`): nếu có `voucher_code` chỉ xét đúng mã đó; nếu không
  nhập mã thì chọn 1 chương trình `auto` theo `(-discount_vnd, priority ASC, policy_code ASC)`.
- Kiểm tra giới hạn lượt dùng dựa trên `CSKH Coupon Usage` (`0 = không giới hạn`), phát hiện lệch
  `used_count` không clamp che giấu (`INV-05`), loại trừ chính đơn đang sửa để không tự đếm trùng,
  và đối chiếu cả `cskh_contact_id` hiện hành lẫn `original_cskh_contact_id` (`PG0-03`).
- Chứa định nghĩa duy nhất của `compute_partial_return_refund_vnd` (`OPEN-07`), dùng chung cho cả
  `inventory_rpc.py` (WP-PE-04) và `order_rpc.py` (WP-PE-03).
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any
from zoneinfo import ZoneInfo

import frappe
from frappe.utils import get_datetime

from cskh_commerce.locks import TABLE_PROMO_POLICY, TABLE_STOCK_HOLD, resolve_configured_warehouses

VN_TZ = ZoneInfo("Asia/Ho_Chi_Minh")
MUST_DISCOUNT_SCOPES = frozenset({"order", "item", "category"})
MUST_DISCOUNT_TYPES = frozenset({"percent", "fixed"})
MUST_POLICY_TYPES = frozenset({"voucher", "auto"})

# Các khóa cấm client/AI tự truyền để áp đặt giá bán hoặc số tiền giảm trái thẩm quyền
FORBIDDEN_CLIENT_PRICING_TOP_KEYS = frozenset(
    {
        "override_discount_vnd",
        "manual_discount_vnd",
        "discount_amount",
        "discount_percentage",
        "custom_discount_vnd",
        "authoritative_total_vnd",
        "override_approval_id",
    }
)
FORBIDDEN_CLIENT_PRICING_LINE_KEYS = frozenset(
    {
        "rate",
        "price",
        "unit_price",
        "price_list_rate",
        "discount_amount",
        "discount_percentage",
        "net_amount",
    }
)


def now_vn() -> datetime:
    """Trả về thời điểm hiện tại theo múi giờ `Asia/Ho_Chi_Minh` (naive datetime khớp MariaDB Frappe)."""
    return datetime.now(VN_TZ).replace(tzinfo=None)


def parse_vn_datetime(val: Any) -> datetime | None:
    """Chuẩn hóa giá trị thời gian về naive `Asia/Ho_Chi_Minh`."""
    if val is None or str(val).strip() == "":
        return None
    if isinstance(val, datetime):
        if val.tzinfo is not None:
            return val.astimezone(VN_TZ).replace(tzinfo=None)
        return val
    dt = get_datetime(str(val).strip())
    if dt.tzinfo is not None:
        return dt.astimezone(VN_TZ).replace(tzinfo=None)
    return dt


def _parse_non_negative_vnd_int(val: Any, *, field_name: str, error_code: str) -> int:
    """Ràng buộc số tiền VND không âm, số nguyên chặt chẽ (cấm bool, số âm và phần thập phân lẻ)."""
    if val is None or str(val).strip() == "":
        return 0
    if isinstance(val, bool):
        frappe.throw(f"{error_code}: Trường '{field_name}' không hợp lệ ({val!r}).", frappe.ValidationError)
    try:
        dec = Decimal(str(val).strip())
    except InvalidOperation:
        frappe.throw(f"{error_code}: Trường '{field_name}' không phải số hợp lệ ({val!r}).", frappe.ValidationError)
    if not dec.is_finite() or dec < 0 or dec != dec.to_integral_value():
        frappe.throw(
            f"{error_code}: Trường '{field_name}' phải là số nguyên VND >= 0 (nhận {val!r}).",
            frappe.ValidationError,
        )
    return int(dec)


def round_vnd(val: Decimal) -> int:
    """Làm tròn số nguyên VND theo `ROUND_HALF_UP` (`OPEN-02`)."""
    return int(val.quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def largest_remainder_allocate(total_vnd: int, weights: list[tuple[str, int]]) -> dict[str, int]:
    """Phân bổ số nguyên VND tất định bằng Largest Remainder, bảo đảm `sum == total_vnd`."""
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
        fl = int(exact)
        floors[key] = fl
        allocated_sum += fl
        rems.append((exact - Decimal(fl), key))

    leftover = total_vnd - allocated_sum
    # Tie-break tất định: phần dư thập phân giảm dần, nếu bằng nhau xét key từ điển tăng dần
    rems.sort(key=lambda pair: (-pair[0], pair[1]))
    for idx in range(leftover):
        _, key = rems[idx]
        floors[key] += 1
    return floors


def compute_unit_values_6dp(price_list_rate_vnd: int, qty: int, line_discount_vnd: int) -> tuple[float, float, int]:
    """Tính `rate` & `discount_amount` 6 chữ số thập phân (`TD-01`) khớp `0đ` với `net_line_total_vnd`."""
    if qty <= 0:
        raise ValueError("qty phải > 0")
    gross_vnd = price_list_rate_vnd * qty
    if line_discount_vnd < 0 or line_discount_vnd > gross_vnd:
        raise ValueError(f"line_discount_vnd={line_discount_vnd} vượt quá gross={gross_vnd}")
    net_line_vnd = gross_vnd - line_discount_vnd
    rate_dec = (Decimal(net_line_vnd) / Decimal(qty)).quantize(Decimal("0.000001"), rounding=ROUND_HALF_UP)
    disc_dec = (Decimal(price_list_rate_vnd) - rate_dec).quantize(Decimal("0.000001"), rounding=ROUND_HALF_UP)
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
    """Hàm chuẩn duy nhất tính tiền hoàn nguyên VND cho trả một phần theo `OPEN-07` (Largest Remainder lũy kế).

    Ví dụ: `net_line_total_vnd = 290_000`, `ordered_qty = 3`:
      - đơn vị 0: `96_667đ`
      - đơn vị 1: `96_667đ`
      - đơn vị 2: `96_666đ`
      -> tổng các đợt trả lũy kế = `290_000đ` tuyệt đối, không sinh hai bản logic tính tiền khác nhau.
    """
    if (
        ordered_qty <= 0
        or return_qty <= 0
        or already_returned_qty < 0
        or already_returned_qty + return_qty > ordered_qty
    ):
        raise ValueError("Số lượng trả không hợp lệ so với số lượng đã giao.")
    base = net_line_total_vnd // ordered_qty
    rem = net_line_total_vnd % ordered_qty
    total = 0
    for idx in range(already_returned_qty, already_returned_qty + return_qty):
        total += base + (1 if idx < rem else 0)
    return total


def reject_untrusted_client_pricing_fields(data: dict[str, Any], items: list[Any]) -> None:
    """Chặn cứng mọi nỗ lực từ AI/client truyền trực tiếp đơn giá hoặc số tiền giảm làm dữ liệu có thẩm quyền."""
    bad_top = sorted(k for k in FORBIDDEN_CLIENT_PRICING_TOP_KEYS if k in data and data.get(k) not in (None, ""))
    if bad_top:
        frappe.throw(
            f"CLIENT_AUTHORITATIVE_PRICE_OR_DISCOUNT_REJECTED: Không chấp nhận trường giá/giảm giá do client truyền ({bad_top}).",
            frappe.ValidationError,
        )
    if "ai_confirmed" in data or "customer_confirmed_boolean" in data:
        frappe.throw(
            "UNTRUSTED_CLIENT_CONFIRMATION_BOOLEAN: Không chấp nhận boolean xác nhận trực tiếp từ AI/client.",
            frappe.ValidationError,
        )
    for row in items:
        if isinstance(row, dict):
            bad_line = sorted(
                k for k in FORBIDDEN_CLIENT_PRICING_LINE_KEYS if k in row and row.get(k) not in (None, "")
            )
            if bad_line:
                frappe.throw(
                    f"CLIENT_AUTHORITATIVE_PRICE_OR_DISCOUNT_REJECTED: Dòng hàng chứa trường giá/giảm giá trái thẩm quyền ({bad_line}).",
                    frappe.ValidationError,
                )


def fetch_effective_item_price_vnd(item_code: str, price_list: str, as_of_date: str) -> int:
    """Đọc giá gốc `Item Price` còn hiệu lực theo ngày `Asia/Ho_Chi_Minh` (`BR-GC-01`, `BR-GC-02`)."""
    pl_row = frappe.db.get_value("Price List", price_list, ["name", "enabled", "selling", "currency"], as_dict=True)
    if not pl_row:
        frappe.throw(f"PRICE_LIST_NOT_FOUND: Không tồn tại bảng giá '{price_list}'.", frappe.ValidationError)
    if int(pl_row.get("enabled") or 0) != 1 or int(pl_row.get("selling") or 0) != 1:
        frappe.throw(f"PRICE_LIST_DISABLED: Bảng giá '{price_list}' không ở trạng thái bán hàng hoạt động.", frappe.ValidationError)

    # Dùng LOCK IN SHARE MODE để buộc InnoDB thực hiện current read thay vì đọc snapshot MVCC cũ
    # nếu giao dịch trước đó đã mở read-view rồi mới chờ khóa tabItem FOR UPDATE (TI-F03).
    rows = frappe.db.sql(
        """
        SELECT price_list_rate, currency
        FROM `tabItem Price`
        WHERE item_code = %s
          AND price_list = %s
          AND selling = 1
          AND (batch_no IS NULL OR batch_no = '')
          AND (valid_from IS NULL OR valid_from <= %s)
          AND (valid_upto IS NULL OR valid_upto >= %s)
        ORDER BY COALESCE(valid_from, '1900-01-01') DESC, modified DESC
        LIMIT 1
        LOCK IN SHARE MODE
        """,
        (item_code, price_list, as_of_date, as_of_date),
        as_dict=True,
    )
    if not rows:
        frappe.throw(
            f"ITEM_PRICE_NOT_FOUND: Không có giá bán hiệu lực cho SKU '{item_code}' trên bảng giá '{price_list}'.",
            frappe.ValidationError,
        )
    try:
        rate_dec = Decimal(str(rows[0]["price_list_rate"]))
    except InvalidOperation:
        frappe.throw(f"INVALID_VND_PRICE: Giá bán lỗi định dạng cho SKU '{item_code}'.", frappe.ValidationError)
    if rate_dec < 0:
        frappe.throw(f"ITEM_PRICE_NEGATIVE: Giá bán âm cho SKU '{item_code}'.", frappe.ValidationError)
    cur = str(rows[0].get("currency") or pl_row.get("currency") or "VND").strip().upper()
    if cur != "VND" or rate_dec != rate_dec.to_integral_value():
        frappe.throw(
            f"INVALID_VND_PRICE: Giá bán VND của '{item_code}' phải là số nguyên VND (nhận {rows[0]['price_list_rate']}).",
            frappe.ValidationError,
        )
    return int(rate_dec)


def _fetch_item_group_ancestors(item_group: str) -> set[str]:
    """Lấy tập nhóm sản phẩm của SKU bao gồm cả các nhóm cha trên cây `Item Group` của ERPNext."""
    grp = str(item_group or "").strip()
    if not grp:
        return set()
    bounds = frappe.db.get_value("Item Group", grp, ["lft", "rgt"], as_dict=True)
    if not bounds or bounds.get("lft") is None or bounds.get("rgt") is None:
        return {grp}
    rows = frappe.db.sql(
        "SELECT name FROM `tabItem Group` WHERE lft <= %s AND rgt >= %s",
        (int(bounds["lft"]), int(bounds["rgt"])),
    )
    return {str(r[0]) for r in rows if r and r[0]} | {grp}


def load_policy_targets(policy: dict[str, Any]) -> tuple[set[str], set[str]]:
    """Đọc tập SKU & nhóm sản phẩm mục tiêu từ cả child table lẫn JSON dự phòng của `CSKH Promotion Policy`."""
    p_code = str(policy["policy_code"])
    items_set: set[str] = set()
    groups_set: set[str] = set()

    if policy.get("eligible_items_json"):
        for x in json.loads(str(policy["eligible_items_json"])):
            if str(x).strip():
                items_set.add(str(x).strip())
    if policy.get("eligible_categories_json"):
        for x in json.loads(str(policy["eligible_categories_json"])):
            if str(x).strip():
                groups_set.add(str(x).strip())

    item_rows = frappe.db.sql(
        "SELECT item_code FROM `tabCSKH Promo Target Item` WHERE parent = %s AND parenttype = 'CSKH Promotion Policy' LOCK IN SHARE MODE",
        (p_code,),
    )
    for r in item_rows:
        if r and r[0]:
            items_set.add(str(r[0]).strip())

    grp_rows = frappe.db.sql(
        "SELECT item_group FROM `tabCSKH Promo Target Group` WHERE parent = %s AND parenttype = 'CSKH Promotion Policy' LOCK IN SHARE MODE",
        (p_code,),
    )
    for r in grp_rows:
        if r and r[0]:
            groups_set.add(str(r[0]).strip())

    return items_set, groups_set


def verify_policy_counter_integrity(policy: dict[str, Any]) -> int:
    """Đối chiếu nghiêm ngặt `used_count` với sổ cái `CSKH Coupon Usage` (`status='active'`) — cấm clamp che lệch (`INV-05`).

    Bắt buộc dùng `LOCK IN SHARE MODE` (current read) để khớp tuyệt đối với `used_count` vừa đọc
    bằng `SELECT ... FOR UPDATE` trên `tabCSKH Promotion Policy` dưới cô lập `REPEATABLE-READ`.
    """
    p_code = str(policy["policy_code"])
    recorded = int(policy.get("used_count") or 0)
    live_active = int(
        frappe.db.sql(
            "SELECT COUNT(*) FROM `tabCSKH Coupon Usage` WHERE policy_code = %s AND status = 'active' LOCK IN SHARE MODE",
            (p_code,),
        )[0][0]
        or 0
    )
    if recorded < 0 or recorded != live_active:
        frappe.throw(
            f"COUPON_COUNTER_DRIFT_DETECTED: Chính sách '{p_code}' có used_count={recorded} lệch với "
            f"sổ cái CSKH Coupon Usage đang active={live_active}. Cần đối soát trước khi giao dịch.",
            frappe.ValidationError,
        )
    return live_active


def _count_effective_policy_usages(
    policy: dict[str, Any],
    *,
    cskh_contact_id: str,
    exclude_sales_order: str | None = None,
    exclude_cskh_order_id: str | None = None,
) -> tuple[int, int]:
    """Đếm tổng lượt và lượt theo khách từ `CSKH Coupon Usage` (hỗ trợ nhóm nhận diện C360 `PG0-03` & sửa đơn `INV-05`)."""
    p_code = str(policy["policy_code"])
    verify_policy_counter_integrity(policy)

    excl_clauses = ""
    excl_params: list[Any] = []
    if exclude_sales_order:
        excl_clauses += " AND sales_order != %s"
        excl_params.append(str(exclude_sales_order))
    if exclude_cskh_order_id:
        excl_clauses += " AND cskh_order_id != %s"
        excl_params.append(str(exclude_cskh_order_id))

    total_used = int(
        frappe.db.sql(
            f"SELECT COUNT(*) FROM `tabCSKH Coupon Usage` WHERE policy_code = %s AND status = 'active'{excl_clauses} LOCK IN SHARE MODE",
            tuple([p_code, *excl_params]),
        )[0][0]
        or 0
    )

    # PG0-03: Kiểm tra cả cskh_contact_id hiện hành (sau merge) lẫn original_cskh_contact_id bất biến lúc chốt đơn
    cust_used = int(
        frappe.db.sql(
            f"""
            SELECT COUNT(*) FROM `tabCSKH Coupon Usage`
            WHERE policy_code = %s
              AND status = 'active'
              AND (cskh_contact_id = %s OR original_cskh_contact_id = %s)
              {excl_clauses}
            LOCK IN SHARE MODE
            """,
            tuple([p_code, cskh_contact_id, cskh_contact_id, *excl_params]),
        )[0][0]
        or 0
    )
    return total_used, cust_used


def evaluate_policy_discount(
    policy: dict[str, Any],
    lines: list[dict[str, Any]],
    subtotal_vnd: int,
    cskh_contact_id: str,
    now_dt: datetime,
    *,
    exclude_sales_order: str | None = None,
    exclude_cskh_order_id: str | None = None,
) -> tuple[bool, str | None, int, dict[str, int]]:
    """Đánh giá đầy đủ điều kiện `KM-01..04` và tính phân bổ giảm giá nguyên VND cho 1 `CSKH Promotion Policy`."""
    status = str(policy.get("status") or "active").strip().lower()
    enabled = int(policy.get("enabled") or 0)
    if status == "draft":
        return False, "POLICY_DRAFT", 0, {}
    if status == "archived":
        return False, "POLICY_ARCHIVED", 0, {}
    if status == "expired":
        return False, "POLICY_EXPIRED", 0, {}
    if enabled != 1 or status != "active":
        return False, "POLICY_DISABLED", 0, {}

    vf = parse_vn_datetime(policy.get("valid_from"))
    vu = parse_vn_datetime(policy.get("valid_upto"))
    if vf is not None and now_dt < vf:
        return False, "POLICY_NOT_STARTED", 0, {}
    if vu is not None and now_dt > vu:
        return False, "POLICY_EXPIRED", 0, {}

    scope = str(policy.get("discount_scope") or "order").strip().lower()
    disc_type = str(policy.get("discount_type") or "fixed").strip().lower()
    if scope not in MUST_DISCOUNT_SCOPES:
        return False, "UNSUPPORTED_PROMO_SCOPE_MUST_ONLY", 0, {}
    if disc_type not in MUST_DISCOUNT_TYPES:
        return False, "INVALID_DISCOUNT_TYPE", 0, {}

    # Bất biến INV-05: kiểm tra tính nguyên vẹn bộ đếm & giới hạn (0 = không giới hạn)
    max_total = int(policy.get("max_total_uses") or 0)
    max_per_cust = int(policy.get("max_per_customer") or 0)
    total_used, cust_used = _count_effective_policy_usages(
        policy,
        cskh_contact_id=cskh_contact_id,
        exclude_sales_order=exclude_sales_order,
        exclude_cskh_order_id=exclude_cskh_order_id,
    )
    if max_total > 0 and total_used >= max_total:
        return False, "VOUCHER_TOTAL_LIMIT_REACHED", 0, {}
    if max_per_cust > 0 and cust_used >= max_per_cust:
        return False, "VOUCHER_CUSTOMER_LIMIT_REACHED", 0, {}

    min_amt = int(policy.get("min_order_amount_vnd") or 0)
    if subtotal_vnd < min_amt:
        return False, "PROMO_MIN_ORDER_NOT_MET", 0, {}

    target_items, target_groups = load_policy_targets(policy)
    if scope == "item":
        if not target_items:
            return False, "PROMO_NO_ELIGIBLE_ITEMS", 0, {}
        eligible_lines = [ln for ln in lines if ln["item_code"] in target_items]
    elif scope == "category":
        if not target_groups:
            return False, "PROMO_NO_ELIGIBLE_ITEMS", 0, {}
        eligible_lines = [ln for ln in lines if bool(ln["item_group_ancestors"] & target_groups)]
    else:
        if target_items or target_groups:
            eligible_lines = [
                ln
                for ln in lines
                if (ln["item_code"] in target_items) or bool(ln["item_group_ancestors"] & target_groups)
            ]
        else:
            eligible_lines = list(lines)

    eligible_base_vnd = sum(ln["gross_vnd"] for ln in eligible_lines)
    if not eligible_lines or eligible_base_vnd <= 0:
        return False, "PROMO_NO_ELIGIBLE_ITEMS", 0, {}

    min_qty = float(policy.get("min_item_qty") or 0.0)
    eligible_qty = sum(float(ln["qty"]) for ln in eligible_lines)
    if min_qty > 0 and eligible_qty + 1e-6 < min_qty:
        return False, "PROMO_MIN_QTY_NOT_MET", 0, {}

    disc_val = Decimal(str(policy.get("discount_value") or 0))
    if disc_val <= 0:
        return False, "PROMO_ZERO_DISCOUNT", 0, {}
    if disc_type == "percent":
        if disc_val > Decimal("100"):
            return False, "INVALID_PERCENT_DISCOUNT", 0, {}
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

    weights = [(ln["line_key"], ln["gross_vnd"]) for ln in eligible_lines]
    alloc = largest_remainder_allocate(raw_disc, weights)
    full_alloc = {ln["line_key"]: alloc.get(ln["line_key"], 0) for ln in lines}
    return True, None, raw_disc, full_alloc


def get_candidate_policy_codes(voucher_code: str | None) -> list[str]:
    """Lấy danh sách `policy_code` ứng viên để khóa theo thứ tự từ điển tăng dần ở Tầng 6 (`TI-F03`)."""
    norm_vc = str(voucher_code or "").strip().upper()
    if norm_vc:
        rows = frappe.db.sql(
            f"SELECT policy_code FROM `{TABLE_PROMO_POLICY}` WHERE UPPER(voucher_code) = %s ORDER BY policy_code ASC",
            (norm_vc,),
        )
        return [str(r[0]) for r in rows if r and r[0]]
    rows = frappe.db.sql(
        f"SELECT policy_code FROM `{TABLE_PROMO_POLICY}` WHERE policy_type = 'auto' ORDER BY policy_code ASC"
    )
    return [str(r[0]) for r in rows if r and r[0]]


def _verify_in_memory_erp_sales_order_totals(
    *,
    company: str,
    customer: str | None,
    price_list: str,
    out_items: list[dict[str, Any]],
    expected_goods_net_vnd: int,
) -> None:
    """Khởi tạo `Sales Order` trong bộ nhớ (`0` ghi DB) để kiểm chứng `calculate_taxes_and_totals()` khớp `0đ`."""
    cust = customer or frappe.db.get_value("Customer", {"disabled": 0}, "name")
    if not cust:
        return
    today = now_vn().strftime("%Y-%m-%d")
    so = frappe.new_doc("Sales Order")
    so.company = company
    so.customer = cust
    so.currency = "VND"
    so.selling_price_list = price_list
    so.transaction_date = today
    so.delivery_date = today
    so.ignore_pricing_rule = 1
    so.disable_rounded_total = 1
    for it in out_items:
        so.append(
            "items",
            {
                "item_code": it["item_code"],
                "warehouse": it["warehouse"],
                "qty": it["qty"],
                "delivery_date": today,
                "price_list_rate": it["price_list_rate_vnd"],
                "discount_percentage": 0,
                "discount_amount": it["erp_discount_amount_6dp"],
                "rate": it["erp_rate_6dp"],
            },
        )
    so.discount_amount = 0
    so.calculate_taxes_and_totals()
    for row, it in zip(so.items, out_items, strict=True):
        if abs(float(row.net_amount) - float(it["net_line_total_vnd"])) > 1e-6:
            frappe.throw(
                f"VND_LINE_MISMATCH: In-memory ERP net_amount={row.net_amount} != {it['net_line_total_vnd']} ({it['item_code']}).",
                frappe.ValidationError,
            )
    if abs(float(so.grand_total) - float(expected_goods_net_vnd)) > 1e-6:
        frappe.throw(
            f"VND_TOTAL_MISMATCH: In-memory ERP grand_total={so.grand_total} != {expected_goods_net_vnd}.",
            frappe.ValidationError,
        )


def compute_canonical_quote(
    *,
    cskh_contact_id: str,
    price_list: str,
    items: list[dict[str, Any]],
    company: str,
    customer: str | None = None,
    voucher_code: str | None = None,
    shipping_fee_vnd: Any = 0,
    shipping_discount_vnd: Any = 0,
    prepaid_vnd: Any = 0,
    exclude_sales_order: str | None = None,
    exclude_cskh_order_id: str | None = None,
    locked_policies: dict[str, dict[str, Any]] | None = None,
    check_live_stock: bool = True,
    verify_in_memory_so: bool = False,
) -> dict[str, Any]:
    """Tính báo giá nguyên VND chính xác, kiểm tra tồn/Stock Hold, chọn tối đa 1 KM (`OPEN-01`/`DA-02`) và sinh `quote_hash`."""
    contact_id = str(cskh_contact_id or "").strip()
    if not contact_id:
        frappe.throw("MISSING_CSKH_CONTACT_ID: Thiếu cskh_contact_id bắt buộc.", frappe.ValidationError)
    if not items:
        frappe.throw("EMPTY_CART: Giỏ hàng trống.", frappe.ValidationError)

    configured_whs = resolve_configured_warehouses(company)
    default_wh = str(configured_whs.get("WH_MAIN") or "").strip()
    damaged_wh = str(configured_whs.get("WH_DAMAGED") or "").strip()

    now_dt = now_vn()
    as_of_date = now_dt.strftime("%Y-%m-%d")

    norm_lines: list[dict[str, Any]] = []
    req_qty_by_pair: dict[tuple[str, str], int] = {}

    for idx, it in enumerate(items):
        if not isinstance(it, dict):
            frappe.throw("INVALID_CART_LINE: Mỗi dòng giỏ hàng phải là JSON object.", frappe.ValidationError)
        item_code = str(it.get("item_code") or "").strip()
        warehouse = str(it.get("warehouse") or default_wh).strip()
        if not item_code:
            frappe.throw("MISSING_ITEM_CODE: Thiếu item_code trên dòng hàng.", frappe.ValidationError)
        if not warehouse:
            frappe.throw(f"MISSING_WAREHOUSE: Thiếu kho bán hàng cho SKU '{item_code}'.", frappe.ValidationError)

        if isinstance(it.get("qty"), bool):
            frappe.throw(f"INVALID_ITEM_QTY: Số lượng không hợp lệ cho '{item_code}'.", frappe.ValidationError)
        try:
            raw_qty = Decimal(str(it.get("qty")))
        except (InvalidOperation, TypeError):
            frappe.throw(f"INVALID_ITEM_QTY: Số lượng không hợp lệ cho '{item_code}'.", frappe.ValidationError)
        if not raw_qty.is_finite() or raw_qty <= 0 or raw_qty != raw_qty.to_integral_value():
            frappe.throw(
                f"INVALID_ITEM_QTY: Số lượng đặt hàng phải là số nguyên dương cho '{item_code}' (nhận {it.get('qty')}).",
                frappe.ValidationError,
            )
        qty = int(raw_qty)
        if qty > 9999:
            frappe.throw(f"QTY_EXCEEDS_MAX_BOUND: Số lượng dòng vượt ngưỡng 9.999 cho '{item_code}'.", frappe.ValidationError)

        wh_row = frappe.db.get_value(
            "Warehouse", warehouse, ["name", "warehouse_name", "company", "is_group", "disabled"], as_dict=True
        )
        if not wh_row:
            frappe.throw(f"WAREHOUSE_NOT_FOUND: Không tồn tại kho '{warehouse}'.", frappe.ValidationError)
        if int(wh_row.get("is_group") or 0) == 1 or int(wh_row.get("disabled") or 0) == 1:
            frappe.throw(f"WAREHOUSE_NOT_SELLABLE: Kho '{warehouse}' không hợp lệ để bán hàng.", frappe.ValidationError)
        if (damaged_wh and warehouse == damaged_wh) or str(wh_row.get("warehouse_name") or "") == "WH_DAMAGED":
            frappe.throw(
                f"DAMAGED_WAREHOUSE_NOT_SELLABLE: Cấm bán hàng từ kho hư hỏng '{warehouse}' (INV-11).",
                frappe.ValidationError,
            )

        item_rows = frappe.db.sql(
            "SELECT name, disabled, is_sales_item, is_stock_item, item_group FROM `tabItem` WHERE name = %s LIMIT 1 LOCK IN SHARE MODE",
            (item_code,),
            as_dict=True,
        )
        item_row = item_rows[0] if item_rows else None
        if not item_row:
            frappe.throw(f"ITEM_NOT_FOUND: Không tồn tại SKU '{item_code}'.", frappe.ValidationError)
        if (
            int(item_row.get("disabled") or 0) == 1
            or int(item_row.get("is_sales_item") or 0) == 0
            or int(item_row.get("is_stock_item") or 0) == 0
        ):
            frappe.throw(
                f"ITEM_NOT_SELLABLE: SKU '{item_code}' đã ngừng kinh doanh hoặc không phải hàng bán tồn kho.",
                frappe.ValidationError,
            )

        price_vnd = fetch_effective_item_price_vnd(item_code, price_list, as_of_date)
        gross_vnd = price_vnd * qty
        pair = (item_code, warehouse)
        req_qty_by_pair[pair] = req_qty_by_pair.get(pair, 0) + qty

        norm_lines.append(
            {
                "line_key": f"{item_code}::{warehouse}::{idx}",
                "item_code": item_code,
                "item_group": str(item_row.get("item_group") or ""),
                "item_group_ancestors": _fetch_item_group_ancestors(str(item_row.get("item_group") or "")),
                "warehouse": warehouse,
                "qty": qty,
                "price_list_rate_vnd": price_vnd,
                "gross_vnd": gross_vnd,
            }
        )

    # Kiểm tra Stock Hold và tồn khả dụng khi gọi báo giá độc lập (0 ghi DB, INV-01)
    if check_live_stock:
        for (ic, wh), needed_qty in sorted(req_qty_by_pair.items()):
            hold_rows = frappe.db.sql(
                f"SELECT status, latest_event_name FROM `{TABLE_STOCK_HOLD}` WHERE item_code = %s AND warehouse = %s LIMIT 1",
                (ic, wh),
                as_dict=True,
            )
            if hold_rows and hold_rows[0].get("status") == "ACTIVE":
                frappe.throw(
                    f"SKU_ON_STOCK_DISCREPANCY_HOLD: SKU '{ic}' tại kho '{wh}' đang bị khóa bán kiểm kê.",
                    frappe.ValidationError,
                )
            bin_actual = float(
                frappe.db.get_value("Bin", {"item_code": ic, "warehouse": wh}, "actual_qty") or 0.0
            )
            sre_excl = ""
            sre_params: list[Any] = [ic, wh]
            if exclude_sales_order:
                sre_excl = " AND voucher_no != %s"
                sre_params.append(exclude_sales_order)
            active_sre = float(
                frappe.db.sql(
                    f"""
                    SELECT COALESCE(SUM(reserved_qty - delivered_qty), 0)
                    FROM `tabStock Reservation Entry`
                    WHERE item_code = %s AND warehouse = %s
                      AND docstatus = 1 AND status NOT IN ('Delivered', 'Cancelled')
                      {sre_excl}
                    """,
                    tuple(sre_params),
                )[0][0]
                or 0.0
            )
            avail = bin_actual - active_sre
            if avail + 1e-6 < needed_qty:
                frappe.throw(
                    f"INSUFFICIENT_STOCK: SKU '{ic}' tại '{wh}' không đủ tồn khả dụng ({avail} < {needed_qty}).",
                    frappe.ValidationError,
                )

    subtotal_vnd = sum(ln["gross_vnd"] for ln in norm_lines)
    applied_policy_code: str | None = None
    applied_voucher_code: str | None = None
    applied_policy_scope: str | None = None
    applied_policy_type: str | None = None
    applied_policy_version: int | None = None
    promo_discount_vnd = 0
    line_alloc: dict[str, int] = {ln["line_key"]: 0 for ln in norm_lines}

    norm_voucher = str(voucher_code or "").strip().upper()
    if norm_voucher:
        pol = None
        if locked_policies is not None:
            for p in locked_policies.values():
                if str(p.get("voucher_code") or "").strip().upper() == norm_voucher:
                    pol = p
                    break
        else:
            rows = frappe.db.sql(
                f"SELECT * FROM `{TABLE_PROMO_POLICY}` WHERE UPPER(voucher_code) = %s LIMIT 1",
                (norm_voucher,),
                as_dict=True,
            )
            pol = rows[0] if rows else None

        if pol is None or str(pol.get("policy_type") or "") != "voucher":
            frappe.throw(f"VOUCHER_NOT_FOUND: Mã voucher '{norm_voucher}' không tồn tại.", frappe.ValidationError)

        ok, err_code, disc, alloc = evaluate_policy_discount(
            pol,
            norm_lines,
            subtotal_vnd,
            contact_id,
            now_dt,
            exclude_sales_order=exclude_sales_order,
            exclude_cskh_order_id=exclude_cskh_order_id,
        )
        if not ok:
            frappe.throw(
                f"{err_code}: Mã voucher '{norm_voucher}' không đủ điều kiện áp dụng.",
                frappe.ValidationError,
            )
        applied_policy_code = str(pol["policy_code"])
        applied_voucher_code = str(pol.get("voucher_code") or norm_voucher).upper()
        applied_policy_scope = str(pol.get("discount_scope") or "order")
        applied_policy_type = "voucher"
        applied_policy_version = int(pol.get("version") or 1)
        promo_discount_vnd = disc
        line_alloc = alloc
    else:
        # OPEN-01 / DA-02: Chọn tối đa 1 chương trình tự động lợi nhất -> priority ASC -> policy_code ASC
        if locked_policies is not None:
            auto_rows = [p for p in locked_policies.values() if str(p.get("policy_type") or "") == "auto"]
        else:
            auto_rows = frappe.db.sql(
                f"SELECT * FROM `{TABLE_PROMO_POLICY}` WHERE policy_type = 'auto'",
                as_dict=True,
            )
        candidates: list[tuple[int, int, str, dict[str, Any], int, dict[str, int]]] = []
        for pol in auto_rows:
            # Nếu chính sách tự động đang tắt/nháp/hết hạn thì bỏ qua; nhưng nếu bị lệch bộ đếm thì ném lỗi ngay!
            ok, _, disc, alloc = evaluate_policy_discount(
                pol,
                norm_lines,
                subtotal_vnd,
                contact_id,
                now_dt,
                exclude_sales_order=exclude_sales_order,
                exclude_cskh_order_id=exclude_cskh_order_id,
            )
            if ok and disc > 0:
                candidates.append(
                    (-disc, int(pol.get("priority") or 100), str(pol["policy_code"]), pol, disc, alloc)
                )
        if candidates:
            candidates.sort(key=lambda t: (t[0], t[1], t[2]))
            _, _, _, best_pol, best_disc, best_alloc = candidates[0]
            applied_policy_code = str(best_pol["policy_code"])
            applied_policy_scope = str(best_pol.get("discount_scope") or "order")
            applied_policy_type = "auto"
            applied_policy_version = int(best_pol.get("version") or 1)
            promo_discount_vnd = best_disc
            line_alloc = best_alloc

    out_items: list[dict[str, Any]] = []
    for ln in norm_lines:
        ld = int(line_alloc.get(ln["line_key"], 0))
        rate_6dp, disc_6dp, net_line_vnd = compute_unit_values_6dp(
            ln["price_list_rate_vnd"], ln["qty"], ld
        )
        is_order_scope = applied_policy_scope == "order"
        out_items.append(
            {
                "item_code": ln["item_code"],
                "item_group": ln["item_group"],
                "warehouse": ln["warehouse"],
                "qty": ln["qty"],
                "price_list_rate_vnd": ln["price_list_rate_vnd"],
                "gross_vnd": ln["gross_vnd"],
                "line_discount_vnd": ld,
                "line_promo_discount_vnd": 0 if is_order_scope else ld,
                "allocated_order_discount_vnd": ld if is_order_scope else 0,
                "net_line_total_vnd": net_line_vnd,
                "erp_rate_6dp": rate_6dp,
                "erp_discount_amount_6dp": disc_6dp,
            }
        )

    goods_net_total_vnd = sum(x["net_line_total_vnd"] for x in out_items)
    if goods_net_total_vnd != subtotal_vnd - promo_discount_vnd:
        frappe.throw("VND_ALLOCATION_SUM_MISMATCH: Tổng phân bổ giảm giá không khớp mức giảm toàn đơn.", frappe.ValidationError)

    if verify_in_memory_so:
        _verify_in_memory_erp_sales_order_totals(
            company=company,
            customer=customer,
            price_list=price_list,
            out_items=out_items,
            expected_goods_net_vnd=goods_net_total_vnd,
        )

    ship_fee = _parse_non_negative_vnd_int(
        shipping_fee_vnd, field_name="shipping_fee_vnd", error_code="INVALID_SHIPPING_FEE"
    )
    ship_disc = _parse_non_negative_vnd_int(
        shipping_discount_vnd, field_name="shipping_discount_vnd", error_code="INVALID_SHIPPING_FEE"
    )
    if ship_disc > ship_fee:
        frappe.throw(
            f"SHIPPING_DISCOUNT_EXCEEDS_FEE: Giảm giá phí vận chuyển ({ship_disc}) không được vượt quá phí vận chuyển gốc ({ship_fee}).",
            frappe.ValidationError,
        )
    ship_final = ship_fee - ship_disc
    grand_total_vnd = goods_net_total_vnd + ship_final
    prepaid = _parse_non_negative_vnd_int(
        prepaid_vnd, field_name="prepaid_vnd", error_code="INVALID_PREPAID_AMOUNT"
    )
    cod_amount_vnd = max(0, grand_total_vnd - prepaid)

    # Quote hash tất định hoàn toàn (không timestamp, không random)
    hash_basis = {
        "cskh_contact_id": contact_id,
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
        "cskh_contact_id": contact_id,
        "price_list": price_list,
        "applied_policy_code": applied_policy_code,
        "applied_voucher_code": applied_voucher_code,
        "applied_policy_scope": applied_policy_scope,
        "applied_policy_type": applied_policy_type,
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
        "stock_reserved": False,
        "voucher_consumed": False,
        "items": out_items,
        "quote_hash": quote_hash,
    }
