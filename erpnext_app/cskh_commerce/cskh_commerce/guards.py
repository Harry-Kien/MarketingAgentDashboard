"""Lớp phòng thủ nhiều tầng của `cskh_commerce` (OPS-01, TI-F03, GATE0-08, DA-06).

Kế thừa và nâng cấp từ prototype `gate0_commerce/guards.py`:
1. Danh tính dịch vụ tách khỏi `Administrator`, cấu hình theo site qua `site_config.json`
   (`cskh_commerce_api_users`) kết hợp vai trò quyền tối thiểu `CSKH Commerce API`.
2. Khóa cứng 5 DocType giao dịch (`Sales Order`, `Stock Reservation Entry`, `Stock Entry`,
   `Delivery Note`, `Stock Reconciliation`) và 4 DocType khuyến mãi (`Pricing Rule`,
   `Coupon Code`, `CSKH Promotion Policy`, `CSKH Coupon Usage`) trên đủ 8 sự kiện
   (`before_insert`, `validate`, `before_submit`, `before_cancel`, `before_update_after_submit`,
   `on_update_after_submit`, `on_trash`, `before_rename`).
3. Bảo vệ thao tác ghi qua Native REST trên `Item` và `Item Price` bằng cùng cơ chế khóa
   `tabItem -> tabBin -> tabItem Price FOR UPDATE` với giao dịch thương mại, kèm kiểm tra
   `modified` tươi chống ghi đè mất dữ liệu (lost update) và kiểm tra giá nguyên VND.
4. Chặn đường vòng qua Desk Bulk Edit, Data Import, Bulk Delete, Rename và 8 core whitelisted
   methods của ERPNext (0 sửa core ERPNext/Frappe).
5. Cơ chế break-glass `DA-06` tường minh, chỉ dành cho `Administrator`, có thời hạn tự động hết
   hiệu lực (tối đa 30 phút), bắt buộc lý do + mã phiếu và ghi nhật ký kiểm toán trên MariaDB.
"""
from __future__ import annotations

import contextlib
import contextvars
import json
import secrets
from collections.abc import Iterator
from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any

import frappe
from frappe.utils import get_datetime, now_datetime

from cskh_commerce.locks import (
    TABLE_BREAK_GLASS_AUDIT,
    ensure_break_glass_audit_table,
    lock_item_and_bins_shared,
    lock_item_price_shared,
)

API_ROLE = "CSKH Commerce API"
STAFF_DESK_ROLE = "CSKH Staff Desk"

# 5 DocType giao dịch thương mại & kho: bắt buộc đi qua RPC có kiểm soát của cskh_commerce
TRANSACTIONAL_DOCTYPES = frozenset(
    {
        "Sales Order",
        "Stock Reservation Entry",
        "Stock Entry",
        "Delivery Note",
        "Stock Reconciliation",
    }
)

# DocType khuyến mãi & kiểm kê nội bộ (gồm DocType gốc ERPNext + Custom DocType của cskh_commerce)
PROMO_DOCTYPES = frozenset(
    {
        "Pricing Rule",
        "Coupon Code",
        "CSKH Promotion Policy",
        "CSKH Coupon Usage",
        "CSKH Promo Target Item",
        "CSKH Promo Target Group",
        "CSKH Stock Discrepancy Event",
    }
)

RPC_ONLY_DOCTYPES = TRANSACTIONAL_DOCTYPES | PROMO_DOCTYPES

# Master data được phép ghi qua Native REST bởi API Role nhưng BẮT BUỘC đi qua khóa dùng chung + validate
SHARED_LOCK_MASTER_DOCTYPES = frozenset({"Item", "Item Price"})

# Toàn bộ DocType bị chặn ghi qua Data Import, Bulk Edit, Bulk Delete và Rename
ALL_GUARDED_DOCTYPES = RPC_ONLY_DOCTYPES | SHARED_LOCK_MASTER_DOCTYPES

MAX_BREAK_GLASS_TTL_MINUTES = 30

# ContextVar trong tiến trình Python: không thể giả mạo từ HTTP payload hay frappe.flags bên ngoài
_ACTIVE_RPC_CTX: contextvars.ContextVar[dict[str, Any] | None] = contextvars.ContextVar(
    "cskh_active_rpc_ctx", default=None
)
_LOCAL_BREAK_GLASS_CTX: contextvars.ContextVar[dict[str, Any] | None] = contextvars.ContextVar(
    "cskh_local_break_glass_ctx", default=None
)


def get_configured_api_users() -> set[str]:
    """Đọc danh sách service users hợp lệ từ `site_config.json` (fail-closed nếu chưa cấu hình)."""
    raw = frappe.conf.get("cskh_commerce_api_users")
    if isinstance(raw, str):
        return {u.strip() for u in raw.split(",") if u.strip()}
    if isinstance(raw, (list, tuple, set)):
        return {str(u).strip() for u in raw if str(u).strip()}
    return set()


def is_authorized_api_user(user: str | None = None) -> bool:
    """Xác minh tài khoản có đúng vai trò quyền tối thiểu `CSKH Commerce API` và thuộc allow-list site."""
    actor = user or frappe.session.user
    if not actor or actor in {"Guest", "Administrator"}:
        return False
    allowed_users = get_configured_api_users()
    if not allowed_users or actor not in allowed_users:
        return False
    roles = set(frappe.get_roles(actor))
    return API_ROLE in roles


def require_rpc_caller() -> str:
    """Kiểm tra chặt quyền & danh tính gọi RPC `cskh_commerce` ở cửa vào (từ chối Administrator mặc định)."""
    user = frappe.session.user
    if not user or user == "Guest":
        frappe.throw("Yêu cầu xác thực để gọi RPC cskh_commerce.", frappe.PermissionError)
    if not is_authorized_api_user(user):
        frappe.throw(
            f"RPC_ACCESS_DENIED: Tài khoản '{user}' không được ủy quyền gọi RPC cskh_commerce "
            f"(yêu cầu vai trò '{API_ROLE}' nằm trong cskh_commerce_api_users, không dùng Administrator).",
            frappe.PermissionError,
        )
    return user


def require_administrator_only() -> str:
    """Chỉ cho phép đúng tài khoản `Administrator` vận hành cửa break-glass khẩn cấp (DA-06)."""
    user = frappe.session.user
    if user != "Administrator":
        frappe.throw(
            f"BREAK_GLASS_ADMIN_ONLY: Tài khoản '{user}' không có quyền mở/đóng break-glass DA-06.",
            frappe.PermissionError,
        )
    return user


@contextlib.contextmanager
def authorized_rpc_context(
    scope: str,
    locked_bins: set[tuple[str, str]] | None = None,
) -> Iterator[dict[str, Any]]:
    """Mở ngữ cảnh thực thi RPC được ủy quyền (kèm nonce trong bộ nhớ tiến trình)."""
    user = require_rpc_caller()
    ctx: dict[str, Any] = {
        "nonce": secrets.token_hex(16),
        "scope": scope,
        "user": user,
        "locked_bins": set(locked_bins or ()),
        "internal_elevated": False,
    }
    token = _ACTIVE_RPC_CTX.set(ctx)
    try:
        yield ctx
    finally:
        _ACTIVE_RPC_CTX.reset(token)


@contextlib.contextmanager
def elevated_internal_erp_call() -> Iterator[None]:
    """Nâng quyền nội bộ ngắn hạn CHỈ hợp lệ khi đang nằm trong `authorized_rpc_context`."""
    ctx = _ACTIVE_RPC_CTX.get()
    if ctx is None or not ctx.get("nonce"):
        frappe.throw(
            "Không thể nâng quyền nội bộ ngoài ngữ cảnh RPC hợp lệ của cskh_commerce.",
            frappe.PermissionError,
        )
    prev_user = frappe.session.user
    ctx["internal_elevated"] = True
    try:
        frappe.set_user("Administrator")
        yield
    finally:
        ctx["internal_elevated"] = False
        frappe.set_user(prev_user)


def _has_active_rpc_context(user: str) -> bool:
    ctx = _ACTIVE_RPC_CTX.get()
    if ctx is None or not ctx.get("nonce"):
        return False
    return bool(ctx.get("user") == user or (ctx.get("internal_elevated") and user == "Administrator"))


# ==============================================================================
# DA-06: Break-Glass có kiểm soát, tự hết hạn và ghi kiểm toán append-only
# ==============================================================================


def begin_break_glass_session(
    *,
    reason: str,
    ticket_ref: str,
    ttl_minutes: int = 15,
) -> dict[str, Any]:
    """Mở phiên break-glass DA-06 cho `Administrator` có thời hạn và mã phiếu bắt buộc."""
    actor = require_administrator_only()
    clean_reason = str(reason or "").strip()
    clean_ticket = str(ticket_ref or "").strip()
    if len(clean_reason) < 10:
        frappe.throw("DA-06 yêu cầu ghi rõ lý do break-glass (tối thiểu 10 ký tự).", frappe.ValidationError)
    if len(clean_ticket) < 3:
        frappe.throw("DA-06 yêu cầu mã phiếu sự cố/bảo trì (ticket_ref).", frappe.ValidationError)
    ttl = int(ttl_minutes)
    if ttl < 1 or ttl > MAX_BREAK_GLASS_TTL_MINUTES:
        frappe.throw(
            f"DA-06 giới hạn thời lượng break-glass trong khoảng 1..{MAX_BREAK_GLASS_TTL_MINUTES} phút.",
            frappe.ValidationError,
        )

    ensure_break_glass_audit_table()
    session_id = f"BG-{secrets.token_hex(8)}"
    now_dt = now_datetime()
    expires_dt = now_dt + timedelta(minutes=ttl)

    frappe.db.sql(
        f"""
        INSERT INTO `{TABLE_BREAK_GLASS_AUDIT}`
            (session_id, event_type, actor, reason, ticket_ref, expires_at, created_at)
        VALUES (%s, 'OPEN', %s, %s, %s, %s, %s)
        """,
        (session_id, actor, clean_reason[:500], clean_ticket[:140], expires_dt, now_dt),
    )
    frappe.db.commit()
    return {
        "ok": True,
        "session_id": session_id,
        "actor": actor,
        "reason": clean_reason,
        "ticket_ref": clean_ticket,
        "expires_at": expires_dt.isoformat(),
    }


def end_break_glass_session(
    *,
    session_id: str,
    reconciliation_note: str,
) -> dict[str, Any]:
    """Đóng phiên break-glass DA-06 và ghi nhận kết quả đối soát trước khi mở lại vận hành."""
    actor = require_administrator_only()
    sid = str(session_id or "").strip()
    note = str(reconciliation_note or "").strip()
    if not sid:
        frappe.throw("Thiếu session_id break-glass cần đóng.", frappe.ValidationError)
    if len(note) < 5:
        frappe.throw("DA-06 yêu cầu ghi chú đối soát (reconciliation_note) khi đóng break-glass.", frappe.ValidationError)

    ensure_break_glass_audit_table()
    open_rows = frappe.db.sql(
        f"""
        SELECT session_id, reason, ticket_ref
        FROM `{TABLE_BREAK_GLASS_AUDIT}`
        WHERE session_id = %s AND event_type = 'OPEN'
        LIMIT 1
        """,
        (sid,),
        as_dict=True,
    )
    if not open_rows:
        frappe.throw(f"Không tìm thấy phiên break-glass '{sid}'.", frappe.DoesNotExistError)

    closed = frappe.db.sql(
        f"""
        SELECT id FROM `{TABLE_BREAK_GLASS_AUDIT}`
        WHERE session_id = %s AND event_type = 'CLOSE'
        LIMIT 1
        """,
        (sid,),
    )
    if not closed:
        frappe.db.sql(
            f"""
            INSERT INTO `{TABLE_BREAK_GLASS_AUDIT}`
                (session_id, event_type, actor, reason, ticket_ref, reconciliation_note, created_at)
            VALUES (%s, 'CLOSE', %s, %s, %s, %s, %s)
            """,
            (sid, actor, open_rows[0]["reason"], open_rows[0]["ticket_ref"], note[:500], now_datetime()),
        )
        frappe.db.commit()
    return {"ok": True, "session_id": sid, "closed": True, "reconciliation_note": note}


def get_active_break_glass_session(user: str | None = None) -> dict[str, Any] | None:
    """Kiểm tra `Administrator` hiện có phiên break-glass DA-06 còn hiệu lực hay không."""
    actor = user or frappe.session.user
    if actor != "Administrator":
        return None

    local_ctx = _LOCAL_BREAK_GLASS_CTX.get()
    if local_ctx is not None:
        exp = local_ctx.get("expires_at")
        if exp is None or now_datetime() <= exp:
            return local_ctx

    if not frappe.db.sql("SHOW TABLES LIKE %s", (TABLE_BREAK_GLASS_AUDIT,)):
        return None

    rows = frappe.db.sql(
        f"""
        SELECT o.session_id, o.actor, o.reason, o.ticket_ref, o.expires_at
        FROM `{TABLE_BREAK_GLASS_AUDIT}` o
        WHERE o.event_type = 'OPEN'
          AND o.actor = 'Administrator'
          AND o.expires_at > %s
          AND NOT EXISTS (
              SELECT 1 FROM `{TABLE_BREAK_GLASS_AUDIT}` c
              WHERE c.session_id = o.session_id AND c.event_type = 'CLOSE'
          )
        ORDER BY o.id DESC
        LIMIT 1
        """,
        (now_datetime(),),
        as_dict=True,
    )
    return rows[0] if rows else None


def record_break_glass_mutation(
    session: dict[str, Any],
    *,
    doctype: str,
    docname: str | None,
    method: str | None,
) -> None:
    """Ghi nhật ký mọi thao tác ghi phát sinh trong phiên break-glass DA-06 (trong cùng MariaDB TX)."""
    if not frappe.db.sql("SHOW TABLES LIKE %s", (TABLE_BREAK_GLASS_AUDIT,)):
        return
    frappe.db.sql(
        f"""
        INSERT INTO `{TABLE_BREAK_GLASS_AUDIT}`
            (session_id, event_type, actor, reason, ticket_ref,
             target_doctype, target_name, hook_method, created_at)
        VALUES (%s, 'MUTATION', %s, %s, %s, %s, %s, %s, %s)
        """,
        (
            str(session["session_id"]),
            "Administrator",
            str(session.get("reason") or "")[:500],
            str(session.get("ticket_ref") or "")[:140],
            str(doctype)[:140],
            str(docname or "")[:190],
            str(method or "")[:64],
            now_datetime(),
        ),
    )


@contextlib.contextmanager
def break_glass_context(reason: str, ticket_ref: str, ttl_minutes: int = 10) -> Iterator[dict[str, Any]]:
    """Ngữ cảnh break-glass nội bộ dùng cho script bảo trì CLI của `Administrator` (tự đóng khi thoát)."""
    info = begin_break_glass_session(reason=reason, ticket_ref=ticket_ref, ttl_minutes=ttl_minutes)
    local_payload = {
        "session_id": info["session_id"],
        "actor": "Administrator",
        "reason": info["reason"],
        "ticket_ref": info["ticket_ref"],
        "expires_at": get_datetime(info["expires_at"]),
    }
    token = _LOCAL_BREAK_GLASS_CTX.set(local_payload)
    try:
        yield local_payload
    finally:
        _LOCAL_BREAK_GLASS_CTX.reset(token)
        end_break_glass_session(
            session_id=info["session_id"],
            reconciliation_note="Đóng tự động sau khi kết thúc ngữ cảnh bảo trì CLI.",
        )


# ==============================================================================
# Hooks phòng thủ đa sự kiện (doc_events)
# ==============================================================================


def enforce_rpc_only_guard(doc: Any, method: str | None = None) -> None:
    """Chặn tuyệt đối mọi đường ghi trực tiếp ngoài RPC trên 5 DocType giao dịch & DocType khuyến mãi."""
    if doc.doctype not in RPC_ONLY_DOCTYPES:
        return

    user = frappe.session.user
    if _has_active_rpc_context(user):
        return

    bg_session = get_active_break_glass_session(user)
    if bg_session is not None:
        record_break_glass_mutation(
            bg_session,
            doctype=doc.doctype,
            docname=getattr(doc, "name", None),
            method=method,
        )
        return

    frappe.throw(
        f"DIRECT_WRITE_BLOCKED: Không được ghi trực tiếp '{doc.doctype}' (sự kiện '{method}') "
        f"bằng tài khoản '{user}'. Mọi giao dịch đơn hàng/tồn kho/khuyến mãi phải đi qua RPC cskh_commerce.",
        frappe.PermissionError,
    )


def _check_fresh_modified_conflict(doc: Any, fresh_modified: Any) -> None:
    """Phát hiện ghi đè đồng thời (lost update) sau khi đã chiếm khóa `FOR UPDATE` trên MariaDB."""
    if doc.is_new() or getattr(doc.flags, "_cskh_modified_checked", False):
        return
    orig = getattr(doc, "_original_modified", None)
    if orig is None or fresh_modified is None:
        return
    orig_dt: datetime = get_datetime(orig)
    fresh_dt: datetime = get_datetime(fresh_modified)
    # Bỏ qua sai lệch nhỏ hơn 1 microsecond; nếu DB đã đổi sau khi doc được nạp -> 409/TimestampMismatchError
    if orig_dt != fresh_dt:
        frappe.throw(
            f"CONCURRENT_MODIFICATION_CONFLICT: '{doc.doctype}' '{doc.name}' đã thay đổi bởi giao dịch khác "
            f"(snapshot={orig_dt.isoformat()}, current={fresh_dt.isoformat()}). Vui lòng tải lại trước khi ghi.",
            frappe.TimestampMismatchError,
        )
    doc.flags._cskh_modified_checked = True


def _authorize_master_rest_write(doc: Any, method: str | None) -> dict[str, Any] | None:
    """Xác thực đường ghi master data (`Item`, `Item Price`): chỉ API Role, RPC context hoặc DA-06 break-glass."""
    user = frappe.session.user
    if _has_active_rpc_context(user):
        return None
    if is_authorized_api_user(user):
        # Xóa và đổi mã khóa chính (rename) bị cấm trên đường API thường để tránh đứt liên kết đơn hàng/RAG
        if method in {"on_trash", "before_rename"}:
            frappe.throw(
                f"MASTER_DESTRUCTIVE_WRITE_BLOCKED: Không cho phép '{method}' trên '{doc.doctype}' qua API thường "
                "(hãy dùng trạng thái disabled hoặc thay thế giá thay vì xóa/đổi mã).",
                frappe.PermissionError,
            )
        return None

    bg_session = get_active_break_glass_session(user)
    if bg_session is not None:
        record_break_glass_mutation(
            bg_session,
            doctype=doc.doctype,
            docname=getattr(doc, "name", None),
            method=method,
        )
        return bg_session

    frappe.throw(
        f"DIRECT_WRITE_BLOCKED: Tài khoản '{user}' không được phép ghi '{doc.doctype}' (sự kiện '{method}') "
        f"ngoài vai trò '{API_ROLE}' hoặc quy trình break-glass DA-06.",
        frappe.PermissionError,
    )
    return None


def guard_item_write(doc: Any, method: str | None = None) -> None:
    """Bảo vệ tạo/cập nhật/tắt bán `Item` qua Native REST bằng RBAC + khóa chung `tabItem -> tabBin`."""
    if doc.doctype != "Item":
        return

    _authorize_master_rest_write(doc, method)

    # Không cho phép bơm tồn đầu kỳ qua Native REST Item (tồn kho phải đi qua RPC kho nguyên tử)
    if method in {"before_insert", "validate"} and doc.is_new():
        opening = float(getattr(doc, "opening_stock", 0) or 0)
        if opening != 0:
            frappe.throw(
                "OPENING_STOCK_VIA_REST_BLOCKED: Không được truyền opening_stock khác 0 khi tạo Item qua REST; "
                "mọi nhập tồn kho phải thực hiện qua RPC kho nguyên tử của cskh_commerce.",
                frappe.PermissionError,
            )

    if method in {"before_insert", "validate", "on_trash", "before_rename"} and not doc.is_new():
        item_code = getattr(doc, "item_code", None) or getattr(doc, "name", None)
        if item_code:
            locked = lock_item_and_bins_shared(str(item_code))
            if locked["item"] is not None and method == "validate":
                _check_fresh_modified_conflict(doc, locked["item"]["modified"])


def _resolve_price_currency(doc: Any) -> str:
    currency = str(getattr(doc, "currency", "") or "").strip().upper()
    if currency:
        return currency
    pl = getattr(doc, "price_list", None)
    if pl:
        pl_cur = frappe.db.get_value("Price List", pl, "currency")
        if pl_cur:
            return str(pl_cur).strip().upper()
    return ""


def _validate_item_price_value(doc: Any) -> None:
    """Chặn giá âm và chặn số lẻ thập phân đối với đơn vị tiền tệ VND (BR-GC-02 / TI-01a)."""
    raw_rate = getattr(doc, "price_list_rate", None)
    if raw_rate is None:
        frappe.throw("Giá bán (price_list_rate) không được để trống.", frappe.ValidationError)
    try:
        dec_rate = Decimal(str(raw_rate))
    except InvalidOperation:
        frappe.throw(f"Giá bán không hợp lệ: {raw_rate!r}.", frappe.ValidationError)
    if dec_rate < 0:
        frappe.throw("Giá bán (price_list_rate) không được nhỏ hơn 0.", frappe.ValidationError)
    if _resolve_price_currency(doc) == "VND" and dec_rate != dec_rate.to_integral_value():
        frappe.throw(
            f"INVALID_VND_PRICE: Giá bán VND phải là số nguyên (nhận được {raw_rate}).",
            frappe.ValidationError,
        )


def guard_item_price_write(doc: Any, method: str | None = None) -> None:
    """Bảo vệ tạo/sửa `Item Price` qua Native REST bằng RBAC + giá nguyên VND + khóa `tabItem -> tabBin -> tabItem Price`."""
    if doc.doctype != "Item Price":
        return

    _authorize_master_rest_write(doc, method)

    if method in {"before_insert", "validate"}:
        _validate_item_price_value(doc)

    item_code = str(getattr(doc, "item_code", "") or "").strip()
    price_list = str(getattr(doc, "price_list", "") or "").strip()
    if not item_code or not price_list:
        return

    locked = lock_item_price_shared(
        item_code,
        price_list,
        price_name=None if doc.is_new() else getattr(doc, "name", None),
    )

    if doc.is_new() and method in {"before_insert", "validate"}:
        # Chống 2 POST đồng thời tạo trùng Item Price dưới REPEATABLE-READ bằng current read vừa khóa
        target_uom = str(getattr(doc, "uom", "") or "")
        target_batch = str(getattr(doc, "batch_no", "") or "")
        target_selling = int(bool(getattr(doc, "selling", 0)))
        target_buying = int(bool(getattr(doc, "buying", 0)))
        target_vf = str(getattr(doc, "valid_from", "") or "")
        target_vu = str(getattr(doc, "valid_upto", "") or "")
        for existing in locked["price_rows"]:
            if existing["name"] == getattr(doc, "name", None):
                continue
            if (
                int(bool(existing.get("selling", 0))) == target_selling
                and int(bool(existing.get("buying", 0))) == target_buying
                and str(existing.get("uom") or "") == target_uom
                and str(existing.get("batch_no") or "") == target_batch
                and str(existing.get("valid_from") or "") == target_vf
                and str(existing.get("valid_upto") or "") == target_vu
            ):
                frappe.throw(
                    f"DUPLICATE_ITEM_PRICE_CONFLICT: Đã tồn tại bản ghi giá '{existing['name']}' cho "
                    f"({item_code}, {price_list}). Vui lòng cập nhật bản ghi hiện có hoặc dùng set_item_price_atomic.",
                    frappe.DuplicateEntryError,
                )
    elif not doc.is_new() and method == "validate" and locked["target_row"] is not None:
        _check_fresh_modified_conflict(doc, locked["target_row"]["modified"])


def guard_data_import_and_bulk_update(doc: Any, method: str | None = None) -> None:
    """Chặn tạo hoặc chạy Data Import / Bulk Update nhắm vào bất kỳ DocType thương mại/kho/giá nào (OPS-01)."""
    target_dt = None
    if doc.doctype == "Data Import":
        target_dt = getattr(doc, "reference_doctype", None)
    elif doc.doctype == "Bulk Update":
        target_dt = getattr(doc, "document_type", None)

    if target_dt in ALL_GUARDED_DOCTYPES:
        frappe.throw(
            f"OPS01_BULK_OR_IMPORT_BLOCKED: Không được sử dụng '{doc.doctype}' để ghi dữ liệu cho "
            f"'{target_dt}'. Mọi thao tác phải đi qua Dashboard CSKH / cskh_commerce.",
            frappe.PermissionError,
        )


# ==============================================================================
# Override whitelisted methods chặn đường vòng bỏ qua RPC/Hooks (0 sửa core)
# ==============================================================================


@frappe.whitelist()
def reject_direct_whitelisted_write(*args: Any, **kwargs: Any) -> None:
    """Chặn các core whitelisted method (update_child_qty_rate, create/cancel SRE, make_delivery_note...)."""
    user = frappe.session.user
    frappe.throw(
        f"WHITELISTED_DIRECT_WRITE_BLOCKED: Tài khoản '{user}' không được gọi trực tiếp "
        "whitelisted method lõi ERPNext bỏ qua RPC cskh_commerce.",
        frappe.PermissionError,
    )


@frappe.whitelist(methods=["POST"])
def guarded_submit_cancel_or_update_docs(
    doctype: str,
    docnames: str | list[str],
    action: str = "submit",
    data: str | dict[str, Any] | None = None,
    task_id: str | None = None,
) -> Any:
    """Chặn Desk Bulk Edit/Submit/Cancel trên toàn bộ DocType bảo vệ; chuyển tiếp bình thường cho DocType khác."""
    if doctype in ALL_GUARDED_DOCTYPES:
        frappe.throw(
            f"OPS01_BULK_UPDATE_BLOCKED: Không được dùng Bulk Edit/Action ('{action}') trên '{doctype}'.",
            frappe.PermissionError,
        )
    from frappe.desk.doctype.bulk_update.bulk_update import submit_cancel_or_update_docs

    return submit_cancel_or_update_docs(
        doctype=doctype,
        docnames=docnames,
        action=action,
        data=data,
        task_id=task_id,
    )


@frappe.whitelist(methods=["POST", "PUT"])
def guarded_client_bulk_update(docs: str) -> Any:
    """Chặn `frappe.client.bulk_update` nếu payload chứa bất kỳ DocType bảo vệ nào."""
    parsed = json.loads(docs) if isinstance(docs, str) else list(docs or [])
    for item in parsed:
        dt = item.get("doctype") if isinstance(item, dict) else None
        if dt in ALL_GUARDED_DOCTYPES:
            frappe.throw(
                f"OPS01_BULK_UPDATE_BLOCKED: `frappe.client.bulk_update` bị cấm trên '{dt}'.",
                frappe.PermissionError,
            )
    from frappe.client import bulk_update

    return bulk_update(docs=docs)


@frappe.whitelist()
def guarded_form_start_import(data_import: str) -> Any:
    """Chặn chạy Data Import trên mọi DocType bảo vệ ngay tại cửa API."""
    ref_dt = frappe.db.get_value("Data Import", data_import, "reference_doctype")
    if ref_dt in ALL_GUARDED_DOCTYPES:
        frappe.throw(
            f"OPS01_DATA_IMPORT_BLOCKED: Không được chạy Data Import cho '{ref_dt}'.",
            frappe.PermissionError,
        )
    from frappe.core.doctype.data_import.data_import import form_start_import

    return form_start_import(data_import=data_import)


@frappe.whitelist(methods=["POST", "DELETE"])
def guarded_delete_items() -> Any:
    """Chặn xóa hàng loạt từ Desk List View (`frappe.desk.reportview.delete_items`) trên DocType bảo vệ."""
    doctype = frappe.form_dict.get("doctype")
    if doctype in ALL_GUARDED_DOCTYPES:
        frappe.throw(
            f"OPS01_BULK_DELETE_BLOCKED: Không được xóa hàng loạt bản ghi '{doctype}' từ Desk/API.",
            frappe.PermissionError,
        )
    from frappe.desk.reportview import delete_items

    return delete_items()


@frappe.whitelist(methods=["POST", "PUT"])
def guarded_client_rename_doc(
    doctype: str,
    old_name: str,
    new_name: str,
    merge: bool = False,
) -> Any:
    """Chặn đổi tên/gộp mã khóa chính qua `frappe.client.rename_doc` trên DocType bảo vệ."""
    if doctype in ALL_GUARDED_DOCTYPES:
        frappe.throw(
            f"OPS01_RENAME_BLOCKED: Không được đổi tên/gộp trực tiếp '{doctype}'.",
            frappe.PermissionError,
        )
    from frappe.client import rename_doc

    return rename_doc(doctype=doctype, old_name=old_name, new_name=new_name, merge=merge)


@frappe.whitelist(methods=["POST", "PUT"])
def guarded_update_document_title(
    doctype: str,
    docname: str,
    title: str | None = None,
    name: str | None = None,
    enqueue: bool = False,
    **kwargs: Any,
) -> Any:
    """Chặn đổi mã định danh qua `update_document_title` trên DocType bảo vệ."""
    if doctype in ALL_GUARDED_DOCTYPES:
        frappe.throw(
            f"OPS01_RENAME_BLOCKED: Không được đổi mã định danh trực tiếp trên '{doctype}'.",
            frappe.PermissionError,
        )
    from frappe.model.rename_doc import update_document_title

    return update_document_title(
        doctype=doctype,
        docname=docname,
        title=title,
        name=name,
        enqueue=enqueue,
        **kwargs,
    )
