"""RPC quản lý Chính sách Khuyến mãi (`KM-01..04`) và Sổ cái / Đối soát Voucher (`CSKH Coupon Usage`, `PG0-03`).

Phạm vi Must (`GC-07..14`, `KM-01..04`, `INV-05`, `PG0-03`):
- Tạo mới (`create_promotion_policy`), cập nhật (`update_promotion_policy`), bật/tắt trạng thái
  (`set_promotion_policy_status`), xem danh sách (`list_promotion_policies`) và chi tiết (`get_promotion_policy`).
- Mọi thao tác ghi tuân thủ khóa `lock_policies([policy_code])` (`FOR UPDATE`), idempotency key và deadlock retry (`DA-04`).
- Bảo toàn quy ước giới hạn `0` = không giới hạn (`max_total_uses`, `max_per_customer`, `max_discount_vnd`).
- Tuyệt đối cấm chỉnh sửa trực tiếp `used_count` và cấm giảm `max_total_uses` xuống thấp hơn `used_count` hiện hành.
- Không mở rộng ngoài phạm vi Must (chặn `shipping`/freeship, combo, quà tặng, tích điểm).
- Cung cấp hợp đồng đồng bộ nhóm nhận diện Customer 360 sau merge/unmerge (`sync_coupon_usage_contact_merge`,
  giữ nguyên `original_cskh_contact_id` bất biến) và đối soát nghiêm ngặt sổ cái voucher (`reconcile_coupon_usage`).
"""
from __future__ import annotations

import json
import re
from decimal import Decimal, InvalidOperation
from typing import Any

import frappe

from cskh_commerce.guards import authorized_rpc_context, elevated_internal_erp_call, require_rpc_caller
from cskh_commerce.inventory_rpc import _as_list, _extract_payload, _fail, _verify_client_hash_if_present
from cskh_commerce.locks import (
    TABLE_PROMO_POLICY,
    acquire_idempotency_slot,
    begin_fresh_tx,
    compute_request_hash,
    finalize_idempotency_slot,
    lock_policies,
    run_with_deadlock_retry,
)
from cskh_commerce.pricing import (
    MUST_DISCOUNT_SCOPES,
    MUST_DISCOUNT_TYPES,
    MUST_POLICY_TYPES,
    load_policy_targets,
    parse_vn_datetime,
    verify_policy_counter_integrity,
)

POLICY_CODE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{2,80}$")
VOUCHER_CODE_RE = re.compile(r"^[A-Z0-9][A-Z0-9_-]{2,40}$")
ALLOWED_POLICY_STATUSES = frozenset({"draft", "active", "paused", "expired", "archived"})


def _parse_non_negative_int(val: Any, field_name: str) -> int:
    try:
        dec = Decimal(str(val if val is not None else 0))
    except InvalidOperation:
        frappe.throw(f"INVALID_INT_FIELD: Trường '{field_name}' không hợp lệ ({val!r}).", frappe.ValidationError)
    if dec < 0 or dec != dec.to_integral_value():
        frappe.throw(
            f"INVALID_INT_FIELD: Trường '{field_name}' phải là số nguyên >= 0 (nhận {val!r}).",
            frappe.ValidationError,
        )
    return int(dec)


def _validate_and_normalize_policy_input(
    data: dict[str, Any],
    *,
    existing: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Kiểm tra toàn diện dữ liệu chính sách khuyến mãi phạm vi Must (`KM-01..04`)."""
    # Tuyệt đối không cho phép client/admin sửa trực tiếp bộ đếm used_count (GATE0-08 REM-03 / INV-05)
    if "used_count" in data:
        frappe.throw(
            "DIRECT_USED_COUNT_EDIT_FORBIDDEN: Cấm chỉnh sửa trực tiếp bộ đếm lượt sử dụng used_count.",
            frappe.ValidationError,
        )

    policy_code = str(data.get("policy_code") or (existing["policy_code"] if existing else "")).strip()
    if not policy_code or not POLICY_CODE_RE.match(policy_code):
        frappe.throw(
            "INVALID_POLICY_CODE: policy_code bắt buộc dài 3..81 ký tự gồm chữ/số/'-'/'_'.",
            frappe.ValidationError,
        )

    title = str(data.get("title") if "title" in data else (existing.get("title") if existing else "")).strip()
    if not title:
        frappe.throw("MISSING_POLICY_TITLE: Thiếu tên chương trình khuyến mãi (title).", frappe.ValidationError)

    policy_type = str(
        data.get("policy_type") if "policy_type" in data else (existing.get("policy_type") if existing else "voucher")
    ).strip().lower()
    if policy_type not in MUST_POLICY_TYPES:
        frappe.throw(
            f"INVALID_POLICY_TYPE: policy_type='{policy_type}' không hợp lệ (chỉ hỗ trợ voucher|auto).",
            frappe.ValidationError,
        )

    raw_vc = (
        data.get("voucher_code")
        if "voucher_code" in data
        else (existing.get("voucher_code") if existing else None)
    )
    voucher_code = str(raw_vc or "").strip().upper() or None
    if policy_type == "voucher":
        if not voucher_code or not VOUCHER_CODE_RE.match(voucher_code):
            frappe.throw(
                "INVALID_VOUCHER_CODE: Chính sách voucher bắt buộc có voucher_code hợp lệ (3..41 ký tự A-Z, 0-9, '-', '_').",
                frappe.ValidationError,
            )
    elif voucher_code is not None:
        frappe.throw(
            "AUTO_POLICY_CANNOT_HAVE_VOUCHER_CODE: Khuyến mãi tự động không được gắn mã voucher.",
            frappe.ValidationError,
        )

    discount_scope = str(
        data.get("discount_scope")
        if "discount_scope" in data
        else (existing.get("discount_scope") if existing else "order")
    ).strip().lower()
    if discount_scope not in MUST_DISCOUNT_SCOPES:
        frappe.throw(
            f"UNSUPPORTED_PROMO_SCOPE_MUST_ONLY: Phạm vi '{discount_scope}' nằm ngoài Must KM-01..04 "
            f"(chỉ hỗ trợ {sorted(MUST_DISCOUNT_SCOPES)}; không triển khai freeship/combo/quà tặng/tích điểm).",
            frappe.ValidationError,
        )

    discount_type = str(
        data.get("discount_type")
        if "discount_type" in data
        else (existing.get("discount_type") if existing else "fixed")
    ).strip().lower()
    if discount_type not in MUST_DISCOUNT_TYPES:
        frappe.throw(
            f"INVALID_DISCOUNT_TYPE: Kiểu giảm giá '{discount_type}' không hợp lệ (chỉ hỗ trợ percent|fixed).",
            frappe.ValidationError,
        )

    raw_dv = data.get("discount_value") if "discount_value" in data else (existing.get("discount_value") if existing else None)
    try:
        dec_dv = Decimal(str(raw_dv))
    except (InvalidOperation, TypeError):
        frappe.throw(f"INVALID_DISCOUNT_VALUE: Giá trị giảm không hợp lệ ({raw_dv!r}).", frappe.ValidationError)
    if dec_dv <= 0:
        frappe.throw("INVALID_DISCOUNT_VALUE: Giá trị giảm (discount_value) phải > 0.", frappe.ValidationError)
    if discount_type == "percent":
        if dec_dv > Decimal("100"):
            frappe.throw("INVALID_PERCENT_DISCOUNT: Mức giảm phần trăm không được vượt quá 100%.", frappe.ValidationError)
        discount_value = float(dec_dv)
    else:
        if dec_dv != dec_dv.to_integral_value():
            frappe.throw("INVALID_FIXED_DISCOUNT: Mức giảm cố định VND phải là số nguyên.", frappe.ValidationError)
        discount_value = float(int(dec_dv))

    max_discount_vnd = _parse_non_negative_int(
        data.get("max_discount_vnd", existing.get("max_discount_vnd", 0) if existing else 0),
        "max_discount_vnd",
    )
    min_order_amount_vnd = _parse_non_negative_int(
        data.get("min_order_amount_vnd", existing.get("min_order_amount_vnd", 0) if existing else 0),
        "min_order_amount_vnd",
    )
    max_total_uses = _parse_non_negative_int(
        data.get("max_total_uses", existing.get("max_total_uses", 0) if existing else 0),
        "max_total_uses",
    )
    max_per_customer = _parse_non_negative_int(
        data.get("max_per_customer", existing.get("max_per_customer", 0) if existing else 0),
        "max_per_customer",
    )
    if max_total_uses > 0 and max_per_customer > max_total_uses:
        frappe.throw(
            f"PER_CUSTOMER_EXCEEDS_TOTAL_LIMIT: max_per_customer ({max_per_customer}) không được lớn hơn max_total_uses ({max_total_uses}).",
            frappe.ValidationError,
        )

    raw_min_qty = data.get("min_item_qty", existing.get("min_item_qty", 0) if existing else 0)
    try:
        min_item_qty = float(raw_min_qty or 0.0)
    except (TypeError, ValueError):
        frappe.throw("INVALID_MIN_ITEM_QTY: min_item_qty không hợp lệ.", frappe.ValidationError)
    if min_item_qty < 0:
        frappe.throw("INVALID_MIN_ITEM_QTY: min_item_qty không được âm.", frappe.ValidationError)

    priority = _parse_non_negative_int(
        data.get("priority", existing.get("priority", 100) if existing else 100),
        "priority",
    )

    status = str(data.get("status", existing.get("status", "active") if existing else "active")).strip().lower()
    if status not in ALLOWED_POLICY_STATUSES:
        frappe.throw(f"INVALID_POLICY_STATUS: Trạng thái '{status}' không hợp lệ.", frappe.ValidationError)

    if "enabled" in data:
        enabled = 1 if int(bool(data["enabled"])) else 0
    elif existing is not None:
        enabled = 1 if (status == "active" and int(existing.get("enabled") or 0) == 1) else (1 if status == "active" else 0)
    else:
        enabled = 1 if status == "active" else 0
    if status != "active":
        enabled = 0

    vf = parse_vn_datetime(data.get("valid_from") if "valid_from" in data else (existing.get("valid_from") if existing else None))
    vu = parse_vn_datetime(data.get("valid_upto") if "valid_upto" in data else (existing.get("valid_upto") if existing else None))
    if vf is not None and vu is not None and vu <= vf:
        frappe.throw(
            "INVALID_VALIDITY_WINDOW: Thời điểm kết thúc (valid_upto) phải lớn hơn thời điểm bắt đầu (valid_from).",
            frappe.ValidationError,
        )

    # Danh sách SKU & nhóm sản phẩm mục tiêu
    if "applicable_items" in data or "eligible_items" in data:
        raw_items = _as_list(data.get("applicable_items") if "applicable_items" in data else data.get("eligible_items"))
        target_items = sorted(
            {
                str(x.get("item_code") if isinstance(x, dict) else x).strip()
                for x in raw_items
                if str(x.get("item_code") if isinstance(x, dict) else x).strip()
            }
        )
    elif existing is not None:
        ex_items, _ = load_policy_targets(existing)
        target_items = sorted(ex_items)
    else:
        target_items = []

    if "applicable_categories" in data or "eligible_categories" in data:
        raw_cats = _as_list(
            data.get("applicable_categories") if "applicable_categories" in data else data.get("eligible_categories")
        )
        target_categories = sorted(
            {
                str(x.get("item_group") if isinstance(x, dict) else x).strip()
                for x in raw_cats
                if str(x.get("item_group") if isinstance(x, dict) else x).strip()
            }
        )
    elif existing is not None:
        _, ex_cats = load_policy_targets(existing)
        target_categories = sorted(ex_cats)
    else:
        target_categories = []

    if discount_scope == "item" and not target_items:
        frappe.throw(
            "MISSING_TARGET_ITEMS: Chính sách phạm vi 'item' (KM-03) bắt buộc chỉ định ít nhất 1 SKU áp dụng.",
            frappe.ValidationError,
        )
    if discount_scope == "category" and not target_categories:
        frappe.throw(
            "MISSING_TARGET_CATEGORIES: Chính sách phạm vi 'category' (KM-03) bắt buộc chỉ định ít nhất 1 nhóm sản phẩm.",
            frappe.ValidationError,
        )

    for ic in target_items:
        if not frappe.db.exists("Item", ic):
            frappe.throw(f"TARGET_ITEM_NOT_FOUND: SKU áp dụng '{ic}' không tồn tại.", frappe.ValidationError)
    for grp in target_categories:
        if not frappe.db.exists("Item Group", grp):
            frappe.throw(f"TARGET_CATEGORY_NOT_FOUND: Nhóm sản phẩm '{grp}' không tồn tại.", frappe.ValidationError)

    return {
        "policy_code": policy_code,
        "title": title,
        "status": status,
        "enabled": enabled,
        "policy_type": policy_type,
        "voucher_code": voucher_code,
        "discount_scope": discount_scope,
        "discount_type": discount_type,
        "discount_value": discount_value,
        "max_discount_vnd": max_discount_vnd,
        "min_order_amount_vnd": min_order_amount_vnd,
        "min_item_qty": min_item_qty,
        "priority": priority,
        "max_total_uses": max_total_uses,
        "max_per_customer": max_per_customer,
        "valid_from": vf,
        "valid_upto": vu,
        "target_items": target_items,
        "target_categories": target_categories,
        "cskh_actor_username": str(data.get("cskh_actor") or data.get("cskh_actor_username") or "").strip(),
    }


def _serialize_policy_row(row: dict[str, Any]) -> dict[str, Any]:
    target_items, target_categories = load_policy_targets(row)
    return {
        "policy_code": row["policy_code"],
        "title": row.get("title"),
        "status": row.get("status"),
        "enabled": int(row.get("enabled") or 0),
        "policy_type": row.get("policy_type"),
        "voucher_code": row.get("voucher_code") or None,
        "discount_scope": row.get("discount_scope"),
        "discount_type": row.get("discount_type"),
        "discount_value": float(row.get("discount_value") or 0),
        "max_discount_vnd": int(row.get("max_discount_vnd") or 0),
        "min_order_amount_vnd": int(row.get("min_order_amount_vnd") or 0),
        "min_item_qty": float(row.get("min_item_qty") or 0),
        "priority": int(row.get("priority") or 100),
        "max_total_uses": int(row.get("max_total_uses") or 0),
        "max_per_customer": int(row.get("max_per_customer") or 0),
        "used_count": int(row.get("used_count") or 0),
        "version": int(row.get("version") or 1),
        "valid_from": row["valid_from"].isoformat() if hasattr(row.get("valid_from"), "isoformat") else row.get("valid_from"),
        "valid_upto": row["valid_upto"].isoformat() if hasattr(row.get("valid_upto"), "isoformat") else row.get("valid_upto"),
        "applicable_items": sorted(target_items),
        "applicable_categories": sorted(target_categories),
        "cskh_actor_username": row.get("cskh_actor_username") or None,
    }


@frappe.whitelist(methods=["POST"])
def create_promotion_policy(payload: Any = None, **kwargs: Any) -> dict[str, Any]:
    """Tạo mới `CSKH Promotion Policy` phạm vi Must (`GC-08`, `GC-11..14`, `KM-01..04`)."""
    api_caller = require_rpc_caller()
    data = _extract_payload(payload, **kwargs)
    idem_key = str(data.get("idempotency_key") or "").strip()
    if not idem_key:
        return _fail(422, "MISSING_IDEMPOTENCY_KEY", "Thiếu idempotency_key bắt buộc.", do_rollback=False)

    server_hash = compute_request_hash(data)
    mismatch = _verify_client_hash_if_present(data, server_hash)
    if mismatch:
        return mismatch

    def _tx(_attempt: int) -> dict[str, Any]:
        begin_fresh_tx()
        slot_state, replay_resp = acquire_idempotency_slot(idem_key, "create_promo_policy", server_hash)
        if slot_state == "MISMATCH":
            return _fail(409, "IDEMPOTENCY_PAYLOAD_MISMATCH", f"Key '{idem_key}' đã dùng với payload khác.")
        if slot_state == "REPLAY":
            frappe.db.rollback()
            out = dict(replay_resp or {})
            out["idempotent_replay"] = True
            return out

        try:
            norm = _validate_and_normalize_policy_input(data, existing=None)
        except frappe.ValidationError as exc:
            msg = str(exc)
            code = msg.split(":")[0] if ":" in msg else "INVALID_POLICY_PAYLOAD"
            return _fail(422, code, msg)

        locked = lock_policies([norm["policy_code"]])
        if norm["policy_code"] in locked:
            return _fail(409, "POLICY_ALREADY_EXISTS", f"Chính sách '{norm['policy_code']}' đã tồn tại.")

        if norm["voucher_code"]:
            dup_vc = frappe.db.sql(
                f"SELECT policy_code FROM `{TABLE_PROMO_POLICY}` WHERE UPPER(voucher_code) = %s FOR UPDATE",
                (norm["voucher_code"],),
            )
            if dup_vc:
                return _fail(
                    409,
                    "DUPLICATE_VOUCHER_CODE",
                    f"Mã voucher '{norm['voucher_code']}' đã được gắn cho chính sách '{dup_vc[0][0]}'.",
                )

        try:
            with authorized_rpc_context("create_promo_policy"):
                with elevated_internal_erp_call():
                    doc = frappe.new_doc("CSKH Promotion Policy")
                    doc.policy_code = norm["policy_code"]
                    doc.title = norm["title"]
                    doc.status = norm["status"]
                    doc.enabled = norm["enabled"]
                    doc.policy_type = norm["policy_type"]
                    doc.voucher_code = norm["voucher_code"]
                    doc.discount_scope = norm["discount_scope"]
                    doc.discount_type = norm["discount_type"]
                    doc.discount_value = norm["discount_value"]
                    doc.max_discount_vnd = norm["max_discount_vnd"]
                    doc.min_order_amount_vnd = norm["min_order_amount_vnd"]
                    doc.min_item_qty = norm["min_item_qty"]
                    doc.priority = norm["priority"]
                    doc.max_total_uses = norm["max_total_uses"]
                    doc.max_per_customer = norm["max_per_customer"]
                    doc.used_count = 0
                    doc.version = 1
                    doc.valid_from = norm["valid_from"]
                    doc.valid_upto = norm["valid_upto"]
                    doc.cskh_actor_username = norm["cskh_actor_username"] or api_caller
                    doc.eligible_items_json = json.dumps(norm["target_items"], ensure_ascii=False)
                    doc.eligible_categories_json = json.dumps(norm["target_categories"], ensure_ascii=False)
                    for ic in norm["target_items"]:
                        doc.append("applicable_items", {"item_code": ic})
                    for grp in norm["target_categories"]:
                        doc.append("applicable_categories", {"item_group": grp})
                    doc.flags.ignore_permissions = True
                    doc.insert(ignore_permissions=True)
        except frappe.DuplicateEntryError as exc:
            return _fail(409, "DUPLICATE_POLICY_OR_VOUCHER", str(exc))

        saved_row = frappe.db.sql(
            f"SELECT * FROM `{TABLE_PROMO_POLICY}` WHERE policy_code = %s",
            (norm["policy_code"],),
            as_dict=True,
        )[0]
        resp = {
            "ok": True,
            "action": "created",
            "policy": _serialize_policy_row(saved_row),
            "idempotent_replay": False,
        }
        finalize_idempotency_slot(idem_key, "CSKH Promotion Policy", norm["policy_code"], resp)
        frappe.db.commit()
        return resp

    return run_with_deadlock_retry(_tx)


@frappe.whitelist(methods=["POST"])
def update_promotion_policy(payload: Any = None, **kwargs: Any) -> dict[str, Any]:
    """Cập nhật `CSKH Promotion Policy` dưới khóa `FOR UPDATE` (`GC-09`, bảo toàn `used_count`, tăng `version`)."""
    api_caller = require_rpc_caller()
    data = _extract_payload(payload, **kwargs)
    idem_key = str(data.get("idempotency_key") or "").strip()
    policy_code = str(data.get("policy_code") or "").strip()
    if not idem_key:
        return _fail(422, "MISSING_IDEMPOTENCY_KEY", "Thiếu idempotency_key bắt buộc.", do_rollback=False)
    if not policy_code:
        return _fail(422, "MISSING_POLICY_CODE", "Thiếu policy_code cần cập nhật.", do_rollback=False)

    server_hash = compute_request_hash(data)
    mismatch = _verify_client_hash_if_present(data, server_hash)
    if mismatch:
        return mismatch

    def _tx(_attempt: int) -> dict[str, Any]:
        begin_fresh_tx()
        slot_state, replay_resp = acquire_idempotency_slot(idem_key, "update_promo_policy", server_hash)
        if slot_state == "MISMATCH":
            return _fail(409, "IDEMPOTENCY_PAYLOAD_MISMATCH", f"Key '{idem_key}' đã dùng với payload khác.")
        if slot_state == "REPLAY":
            frappe.db.rollback()
            out = dict(replay_resp or {})
            out["idempotent_replay"] = True
            return out

        locked = lock_policies([policy_code])
        existing = locked.get(policy_code)
        if existing is None:
            return _fail(404, "POLICY_NOT_FOUND", f"Không tìm thấy chính sách '{policy_code}'.")

        raw_exp_ver = (
            data.get("expected_version")
            if data.get("expected_version") is not None
            else data.get("expected_revision")
        )
        if raw_exp_ver is not None and str(raw_exp_ver).strip() != "":
            try:
                exp_ver = _parse_non_negative_int(raw_exp_ver, "expected_version")
            except frappe.ValidationError as exc:
                return _fail(422, "INVALID_EXPECTED_VERSION", str(exc))
            actual_ver = int(existing.get("version") or 1)
            if exp_ver != actual_ver:
                return _fail(
                    409,
                    "POLICY_VERSION_CONFLICT",
                    f"Chính sách '{policy_code}' đã thay đổi phiên bản (kỳ vọng {exp_ver}, hiện tại {actual_ver}).",
                    extra={"expected_version": exp_ver, "current_version": actual_ver},
                )

        try:
            current_used = verify_policy_counter_integrity(existing)
            norm = _validate_and_normalize_policy_input(data, existing=existing)
        except frappe.ValidationError as exc:
            msg = str(exc)
            code = msg.split(":")[0] if ":" in msg else "INVALID_POLICY_UPDATE"
            status_code = 409 if code == "COUPON_COUNTER_DRIFT_DETECTED" else 422
            return _fail(status_code, code, msg)

        # Cấm giảm tổng lượt cho phép xuống thấp hơn số lượt đã sử dụng (0 = không giới hạn vẫn hợp lệ)
        if norm["max_total_uses"] > 0 and norm["max_total_uses"] < current_used:
            return _fail(
                409,
                "MAX_TOTAL_USES_BELOW_USED_COUNT",
                f"Không được giảm max_total_uses ({norm['max_total_uses']}) xuống thấp hơn số lượt đã dùng ({current_used}).",
                extra={"max_total_uses": norm["max_total_uses"], "used_count": current_used},
            )

        # Nếu đã có lượt dùng thực tế trong sổ cái, không cho phép đổi loại sang auto hoặc xóa/đổi mã voucher gốc
        old_vc = str(existing.get("voucher_code") or "").strip().upper() or None
        if current_used > 0 and old_vc and norm["voucher_code"] != old_vc:
            return _fail(
                409,
                "VOUCHER_CODE_IMMUTABLE_AFTER_USAGE",
                f"Mã voucher '{old_vc}' đã phát sinh {current_used} lượt dùng, không được đổi mã.",
            )

        if norm["voucher_code"] and norm["voucher_code"] != old_vc:
            dup_vc = frappe.db.sql(
                f"SELECT policy_code FROM `{TABLE_PROMO_POLICY}` WHERE UPPER(voucher_code) = %s AND policy_code != %s FOR UPDATE",
                (norm["voucher_code"], policy_code),
            )
            if dup_vc:
                return _fail(
                    409,
                    "DUPLICATE_VOUCHER_CODE",
                    f"Mã voucher '{norm['voucher_code']}' đã thuộc về chính sách '{dup_vc[0][0]}'.",
                )

        new_version = int(existing.get("version") or 1) + 1
        with authorized_rpc_context("update_promo_policy"):
            with elevated_internal_erp_call():
                doc = frappe.get_doc("CSKH Promotion Policy", policy_code)
                doc.title = norm["title"]
                doc.status = norm["status"]
                doc.enabled = norm["enabled"]
                doc.policy_type = norm["policy_type"]
                doc.voucher_code = norm["voucher_code"]
                doc.discount_scope = norm["discount_scope"]
                doc.discount_type = norm["discount_type"]
                doc.discount_value = norm["discount_value"]
                doc.max_discount_vnd = norm["max_discount_vnd"]
                doc.min_order_amount_vnd = norm["min_order_amount_vnd"]
                doc.min_item_qty = norm["min_item_qty"]
                doc.priority = norm["priority"]
                doc.max_total_uses = norm["max_total_uses"]
                doc.max_per_customer = norm["max_per_customer"]
                # Bảo toàn tuyệt đối used_count từ bản ghi đã khóa FOR UPDATE (không ghi đè từ ORM cũ/client)
                doc.used_count = current_used
                doc.version = new_version
                doc.valid_from = norm["valid_from"]
                doc.valid_upto = norm["valid_upto"]
                doc.cskh_actor_username = norm["cskh_actor_username"] or doc.cskh_actor_username or api_caller
                doc.eligible_items_json = json.dumps(norm["target_items"], ensure_ascii=False)
                doc.eligible_categories_json = json.dumps(norm["target_categories"], ensure_ascii=False)
                doc.applicable_items = []
                for ic in norm["target_items"]:
                    doc.append("applicable_items", {"item_code": ic})
                doc.applicable_categories = []
                for grp in norm["target_categories"]:
                    doc.append("applicable_categories", {"item_group": grp})
                doc.flags.ignore_permissions = True
                doc.save(ignore_permissions=True)

        saved_row = frappe.db.sql(
            f"SELECT * FROM `{TABLE_PROMO_POLICY}` WHERE policy_code = %s",
            (policy_code,),
            as_dict=True,
        )[0]
        resp = {
            "ok": True,
            "action": "updated",
            "policy": _serialize_policy_row(saved_row),
            "idempotent_replay": False,
        }
        finalize_idempotency_slot(idem_key, "CSKH Promotion Policy", policy_code, resp)
        frappe.db.commit()
        return resp

    return run_with_deadlock_retry(_tx)


@frappe.whitelist(methods=["POST"])
def set_promotion_policy_status(payload: Any = None, **kwargs: Any) -> dict[str, Any]:
    """Kích hoạt / tạm ngừng / lưu trữ chính sách khuyến mãi nguyên tử dưới khóa `lock_policies` (`GC-10`)."""
    api_caller = require_rpc_caller()
    data = _extract_payload(payload, **kwargs)
    idem_key = str(data.get("idempotency_key") or "").strip()
    policy_code = str(data.get("policy_code") or "").strip()
    if not idem_key:
        return _fail(422, "MISSING_IDEMPOTENCY_KEY", "Thiếu idempotency_key bắt buộc.", do_rollback=False)
    if not policy_code:
        return _fail(422, "MISSING_POLICY_CODE", "Thiếu policy_code bắt buộc.", do_rollback=False)

    if "status" in data and data.get("status") is not None:
        target_status = str(data["status"]).strip().lower()
        if target_status not in ALLOWED_POLICY_STATUSES:
            return _fail(422, "INVALID_POLICY_STATUS", f"Trạng thái '{target_status}' không hợp lệ.", do_rollback=False)
        target_enabled = 1 if target_status == "active" else 0
    elif "enabled" in data and data.get("enabled") is not None:
        target_enabled = 1 if int(bool(data["enabled"])) else 0
        target_status = "active" if target_enabled else "paused"
    else:
        return _fail(422, "MISSING_STATUS_OR_ENABLED", "Cần truyền 'status' hoặc 'enabled'.", do_rollback=False)

    server_hash = compute_request_hash(data)
    mismatch = _verify_client_hash_if_present(data, server_hash)
    if mismatch:
        return mismatch

    def _tx(_attempt: int) -> dict[str, Any]:
        begin_fresh_tx()
        slot_state, replay_resp = acquire_idempotency_slot(idem_key, "set_promo_policy_status", server_hash)
        if slot_state == "MISMATCH":
            return _fail(409, "IDEMPOTENCY_PAYLOAD_MISMATCH", f"Key '{idem_key}' đã dùng với payload khác.")
        if slot_state == "REPLAY":
            frappe.db.rollback()
            out = dict(replay_resp or {})
            out["idempotent_replay"] = True
            return out

        locked = lock_policies([policy_code])
        existing = locked.get(policy_code)
        if existing is None:
            return _fail(404, "POLICY_NOT_FOUND", f"Không tìm thấy chính sách '{policy_code}'.")

        raw_exp_ver = (
            data.get("expected_version")
            if data.get("expected_version") is not None
            else data.get("expected_revision")
        )
        if raw_exp_ver is not None and str(raw_exp_ver).strip() != "":
            try:
                exp_ver = _parse_non_negative_int(raw_exp_ver, "expected_version")
            except frappe.ValidationError as exc:
                return _fail(422, "INVALID_EXPECTED_VERSION", str(exc))
            actual_ver = int(existing.get("version") or 1)
            if exp_ver != actual_ver:
                return _fail(
                    409,
                    "POLICY_VERSION_CONFLICT",
                    f"Chính sách '{policy_code}' đã thay đổi phiên bản (kỳ vọng {exp_ver}, hiện tại {actual_ver}).",
                    extra={"expected_version": exp_ver, "current_version": actual_ver},
                )

        try:
            current_used = verify_policy_counter_integrity(existing)
        except frappe.ValidationError as exc:
            return _fail(409, "COUPON_COUNTER_DRIFT_DETECTED", str(exc))

        new_version = int(existing.get("version") or 1) + 1
        actor_name = str(data.get("cskh_actor") or existing.get("cskh_actor_username") or api_caller).strip()
        with authorized_rpc_context("set_promo_policy_status"):
            with elevated_internal_erp_call():
                doc = frappe.get_doc("CSKH Promotion Policy", policy_code)
                doc.status = target_status
                doc.enabled = target_enabled
                doc.used_count = current_used
                doc.version = new_version
                doc.cskh_actor_username = actor_name
                doc.flags.ignore_permissions = True
                doc.save(ignore_permissions=True)

        saved_row = frappe.db.sql(
            f"SELECT * FROM `{TABLE_PROMO_POLICY}` WHERE policy_code = %s",
            (policy_code,),
            as_dict=True,
        )[0]
        resp = {
            "ok": True,
            "policy_code": policy_code,
            "status": target_status,
            "enabled": target_enabled,
            "version": new_version,
            "policy": _serialize_policy_row(saved_row),
            "idempotent_replay": False,
        }
        finalize_idempotency_slot(idem_key, "CSKH Promotion Policy", policy_code, resp)
        frappe.db.commit()
        return resp

    return run_with_deadlock_retry(_tx)


@frappe.whitelist(methods=["GET", "POST"])
def get_promotion_policy(
    policy_code: str | None = None,
    payload: Any = None,
    **kwargs: Any,
) -> dict[str, Any]:
    """Đọc chi tiết 1 `CSKH Promotion Policy` kèm đối chiếu số lượt active trong `CSKH Coupon Usage`."""
    require_rpc_caller()
    begin_fresh_tx()
    data = _extract_payload(payload, **kwargs)
    code = str(policy_code if policy_code is not None else data.get("policy_code") or "").strip()
    if not code:
        return _fail(422, "MISSING_POLICY_CODE", "Thiếu policy_code.", do_rollback=False)

    rows = frappe.db.sql(f"SELECT * FROM `{TABLE_PROMO_POLICY}` WHERE policy_code = %s LIMIT 1", (code,), as_dict=True)
    if not rows:
        return _fail(404, "POLICY_NOT_FOUND", f"Không tìm thấy chính sách '{code}'.", do_rollback=False)

    row = rows[0]
    active_usages = int(
        frappe.db.sql(
            "SELECT COUNT(*) FROM `tabCSKH Coupon Usage` WHERE policy_code = %s AND status = 'active'",
            (code,),
        )[0][0]
        or 0
    )
    released_usages = int(
        frappe.db.sql(
            "SELECT COUNT(*) FROM `tabCSKH Coupon Usage` WHERE policy_code = %s AND status = 'released'",
            (code,),
        )[0][0]
        or 0
    )
    out = _serialize_policy_row(row)
    out["active_usages_count"] = active_usages
    out["released_usages_count"] = released_usages
    out["counter_drift"] = int(row.get("used_count") or 0) != active_usages
    return {"ok": True, "policy": out}


@frappe.whitelist(methods=["GET", "POST"])
def list_promotion_policies(payload: Any = None, **kwargs: Any) -> dict[str, Any]:
    """Liệt kê danh sách chương trình khuyến mãi có lọc theo trạng thái / loại / mã voucher (`GC-07`)."""
    require_rpc_caller()
    begin_fresh_tx()
    data = _extract_payload(payload, **kwargs)

    clauses: list[str] = ["1=1"]
    params: list[Any] = []
    if data.get("status"):
        clauses.append("status = %s")
        params.append(str(data["status"]).strip().lower())
    if data.get("policy_type"):
        clauses.append("policy_type = %s")
        params.append(str(data["policy_type"]).strip().lower())
    if data.get("voucher_code"):
        clauses.append("UPPER(voucher_code) = %s")
        params.append(str(data["voucher_code"]).strip().upper())
    if data.get("enabled") is not None and str(data.get("enabled")).strip() != "":
        clauses.append("enabled = %s")
        params.append(1 if int(bool(data["enabled"])) else 0)
    if data.get("policy_prefix"):
        clauses.append("policy_code LIKE %s")
        params.append(f"{str(data['policy_prefix']).strip()}%")

    limit = max(1, min(int(data.get("limit") or 100), 500))
    rows = frappe.db.sql(
        f"""
        SELECT * FROM `{TABLE_PROMO_POLICY}`
        WHERE {' AND '.join(clauses)}
        ORDER BY priority ASC, policy_code ASC
        LIMIT %s
        """,
        tuple([*params, limit]),
        as_dict=True,
    )
    return {
        "ok": True,
        "count": len(rows),
        "policies": [_serialize_policy_row(r) for r in rows],
    }


@frappe.whitelist(methods=["POST"])
def sync_coupon_usage_contact_merge(payload: Any = None, **kwargs: Any) -> dict[str, Any]:
    """Hợp đồng đồng bộ nhóm nhận diện Customer 360 khi merge / unmerge hồ sơ (`PG0-03`).

    - `action='merge'`: chuyển `cskh_contact_id` từ `source_contact_id` sang `target_contact_id`,
      bảo toàn bất biến `original_cskh_contact_id` và lưu vết vào `merged_from_contact_ids_json`.
    - `action='unmerge'`: khôi phục `cskh_contact_id = original_cskh_contact_id` cho các bản ghi gốc
      của `source_contact_id` đang gắn vào `target_contact_id`.
    """
    require_rpc_caller()
    data = _extract_payload(payload, **kwargs)
    idem_key = str(data.get("idempotency_key") or "").strip()
    action = str(data.get("action") or "").strip().lower()
    source_cid = str(data.get("source_contact_id") or "").strip()
    target_cid = str(data.get("target_contact_id") or "").strip()

    if not idem_key:
        return _fail(422, "MISSING_IDEMPOTENCY_KEY", "Thiếu idempotency_key bắt buộc.", do_rollback=False)
    if action not in {"merge", "unmerge"}:
        return _fail(422, "INVALID_MERGE_ACTION", "action chỉ hỗ trợ 'merge' hoặc 'unmerge'.", do_rollback=False)
    if not source_cid or not target_cid or source_cid == target_cid:
        return _fail(
            422,
            "INVALID_CONTACT_IDS",
            "Bắt buộc truyền source_contact_id và target_contact_id khác nhau.",
            do_rollback=False,
        )

    server_hash = compute_request_hash(data)
    mismatch = _verify_client_hash_if_present(data, server_hash)
    if mismatch:
        return mismatch

    def _tx(_attempt: int) -> dict[str, Any]:
        begin_fresh_tx()
        slot_state, replay_resp = acquire_idempotency_slot(idem_key, "sync_c360_coupon_merge", server_hash)
        if slot_state == "MISMATCH":
            return _fail(409, "IDEMPOTENCY_PAYLOAD_MISMATCH", f"Key '{idem_key}' đã dùng với payload khác.")
        if slot_state == "REPLAY":
            frappe.db.rollback()
            out = dict(replay_resp or {})
            out["idempotent_replay"] = True
            return out

        if action == "merge":
            pol_codes = [
                str(r[0])
                for r in frappe.db.sql(
                    "SELECT DISTINCT policy_code FROM `tabCSKH Coupon Usage` WHERE cskh_contact_id = %s",
                    (source_cid,),
                )
                if r and r[0]
            ]
            lock_policies(pol_codes)
            rows = frappe.db.sql(
                """
                SELECT name, cskh_contact_id, original_cskh_contact_id, merged_from_contact_ids_json
                FROM `tabCSKH Coupon Usage`
                WHERE cskh_contact_id = %s
                FOR UPDATE
                """,
                (source_cid,),
                as_dict=True,
            )
            for r in rows:
                history = json.loads(r["merged_from_contact_ids_json"]) if r.get("merged_from_contact_ids_json") else []
                if source_cid not in history:
                    history.append(source_cid)
                frappe.db.sql(
                    """
                    UPDATE `tabCSKH Coupon Usage`
                    SET cskh_contact_id = %s,
                        merged_from_contact_ids_json = %s,
                        modified = NOW()
                    WHERE name = %s
                    """,
                    (target_cid, json.dumps(history, ensure_ascii=False), r["name"]),
                )
            updated_count = len(rows)
        else:
            pol_codes = [
                str(r[0])
                for r in frappe.db.sql(
                    """
                    SELECT DISTINCT policy_code FROM `tabCSKH Coupon Usage`
                    WHERE cskh_contact_id = %s AND original_cskh_contact_id = %s
                    """,
                    (target_cid, source_cid),
                )
                if r and r[0]
            ]
            lock_policies(pol_codes)
            rows = frappe.db.sql(
                """
                SELECT name, original_cskh_contact_id, merged_from_contact_ids_json
                FROM `tabCSKH Coupon Usage`
                WHERE cskh_contact_id = %s AND original_cskh_contact_id = %s
                FOR UPDATE
                """,
                (target_cid, source_cid),
                as_dict=True,
            )
            for r in rows:
                history = json.loads(r["merged_from_contact_ids_json"]) if r.get("merged_from_contact_ids_json") else []
                history = [x for x in history if x != source_cid]
                frappe.db.sql(
                    """
                    UPDATE `tabCSKH Coupon Usage`
                    SET cskh_contact_id = original_cskh_contact_id,
                        merged_from_contact_ids_json = %s,
                        modified = NOW()
                    WHERE name = %s
                    """,
                    (json.dumps(history, ensure_ascii=False), r["name"]),
                )
            updated_count = len(rows)

        resp = {
            "ok": True,
            "action": action,
            "source_contact_id": source_cid,
            "target_contact_id": target_cid,
            "updated_usage_rows": updated_count,
            "idempotent_replay": False,
        }
        finalize_idempotency_slot(idem_key, "CSKH Coupon Usage", f"{action}:{source_cid}->{target_cid}", resp)
        frappe.db.commit()
        return resp

    return run_with_deadlock_retry(_tx)


@frappe.whitelist(methods=["GET", "POST"])
def reconcile_coupon_usage(
    policy_prefix: str = "",
    payload: Any = None,
    **kwargs: Any,
) -> dict[str, Any]:
    """Đối soát chỉ đọc toàn bộ sổ cái `CSKH Coupon Usage` với `CSKH Promotion Policy` & `Sales Order` (`INV-05`)."""
    require_rpc_caller()
    begin_fresh_tx()
    data = _extract_payload(payload, **kwargs)
    prefix = str(policy_prefix if policy_prefix != "" else data.get("policy_prefix") or "").strip()

    where_sql = "WHERE p.policy_code LIKE %s" if prefix else ""
    params = (f"{prefix}%",) if prefix else ()

    counter_drifts = frappe.db.sql(
        f"""
        SELECT p.policy_code,
               p.used_count,
               p.max_total_uses,
               COALESCE(SUM(CASE WHEN u.status = 'active' THEN 1 ELSE 0 END), 0) AS active_usages
        FROM `{TABLE_PROMO_POLICY}` p
        LEFT JOIN `tabCSKH Coupon Usage` u ON u.policy_code = p.policy_code
        {where_sql}
        GROUP BY p.policy_code, p.used_count, p.max_total_uses
        HAVING p.used_count != active_usages
            OR p.used_count < 0
            OR (p.max_total_uses > 0 AND active_usages > p.max_total_uses)
        """,
        params,
        as_dict=True,
    )

    duplicate_so_usages = frappe.db.sql(
        """
        SELECT sales_order, COUNT(*) AS active_cnt
        FROM `tabCSKH Coupon Usage`
        WHERE status = 'active'
        GROUP BY sales_order
        HAVING COUNT(*) > 1
        """,
        as_dict=True,
    )

    orphan_cancelled_so_usages = frappe.db.sql(
        """
        SELECT u.name AS usage_name, u.policy_code, u.sales_order, so.docstatus
        FROM `tabCSKH Coupon Usage` u
        LEFT JOIN `tabSales Order` so ON so.name = u.sales_order
        WHERE u.status = 'active' AND (so.name IS NULL OR so.docstatus != 1)
        """,
        as_dict=True,
    )

    missing_orig_contact = frappe.db.sql(
        """
        SELECT name, policy_code, sales_order
        FROM `tabCSKH Coupon Usage`
        WHERE original_cskh_contact_id IS NULL OR original_cskh_contact_id = ''
        """,
        as_dict=True,
    )

    return {
        "ok": True,
        "policy_prefix": prefix,
        "counter_drifts": counter_drifts,
        "duplicate_so_usages": duplicate_so_usages,
        "orphan_cancelled_so_usages": orphan_cancelled_so_usages,
        "missing_orig_contact": missing_orig_contact,
        "clean": not (
            counter_drifts or duplicate_so_usages or orphan_cancelled_so_usages or missing_orig_contact
        ),
    }
