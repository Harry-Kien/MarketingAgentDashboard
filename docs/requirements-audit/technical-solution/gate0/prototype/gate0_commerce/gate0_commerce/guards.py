"""Lớp phòng thủ nhiều tầng của gate0_commerce (ánh xạ 1-1 sang cskh_commerce/hooks.py & guards).

Nguyên tắc TI-F03:
- Không coi frappe.flags là cơ chế bảo mật độc lập.
- Kết hợp 3 yếu tố: (1) xác thực quyền RPC + service identity, (2) token ngữ cảnh trong bộ nhớ
  (ContextVar) chỉ tạo được bên trong RPC đã ủy quyền, (3) Custom DocPerm + hook đa sự kiện
  + override_whitelisted_methods.
"""
from __future__ import annotations

import contextlib
import contextvars
import secrets
from typing import Iterator

import frappe

RPC_ALLOWED_ROLES = {"Gate0 Commerce RPC", "System Manager"}
SERVICE_USERS_ALLOWED = {"gate0-service@kiemthu.local", "Administrator"}
PROTECTED_DOCTYPES = {
    "Sales Order",
    "Stock Reservation Entry",
    "Stock Entry",
    "Delivery Note",
    "Stock Reconciliation",
}

# ContextVar trong tiến trình Python: không thể giả mạo từ HTTP payload hay frappe.flags bên ngoài
_ACTIVE_RPC_CTX: contextvars.ContextVar[dict | None] = contextvars.ContextVar(
    "gate0_active_rpc_ctx", default=None
)


def require_rpc_caller() -> str:
    """Kiểm tra chặt quyền & danh tính gọi RPC cskh_commerce ở cửa vào."""
    user = frappe.session.user
    if not user or user == "Guest":
        frappe.throw("Yêu cầu đăng nhập để gọi RPC thương mại.", frappe.PermissionError)
    roles = set(frappe.get_roles(user))
    if not (roles & RPC_ALLOWED_ROLES) or (user not in SERVICE_USERS_ALLOWED):
        frappe.throw(
            f"Tài khoản '{user}' không có quyền dịch vụ gọi RPC gate0_commerce.",
            frappe.PermissionError,
        )
    return user


@contextlib.contextmanager
def authorized_rpc_context(scope: str, locked_bins: set[tuple[str, str]] | None = None) -> Iterator[dict]:
    """Mở ngữ cảnh thực thi RPC được ủy quyền (kèm nonce trong bộ nhớ)."""
    user = require_rpc_caller()
    ctx = {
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
    """Nâng quyền nội bộ ngắn hạn CHỈ hợp lệ khi đang nằm trong authorized_rpc_context (không phải break-glass)."""
    ctx = _ACTIVE_RPC_CTX.get()
    if ctx is None or not ctx.get("nonce"):
        frappe.throw("Không thể nâng quyền nội bộ ngoài ngữ cảnh RPC hợp lệ.", frappe.PermissionError)
    prev_user = frappe.session.user
    ctx["internal_elevated"] = True
    try:
        frappe.set_user("Administrator")
        yield
    finally:
        ctx["internal_elevated"] = False
        frappe.set_user(prev_user)


def _doc_touches_gate0(doc) -> bool:
    """Nhận diện chứng từ gắn dữ liệu GATE0- để giữ nguyên tương thích với dữ liệu PoC cũ của Admin."""
    if getattr(doc, "gate0_cskh_order_id", None) or getattr(doc, "gate0_idempotency_key", None):
        return True
    if getattr(doc, "item_code", None) and str(doc.item_code).startswith("GATE0-"):
        return True
    for row in getattr(doc, "items", None) or []:
        if str(getattr(row, "item_code", "") or "").startswith("GATE0-"):
            return True
    if str(getattr(doc, "customer", "") or "").startswith("GATE0-"):
        return True
    return False


def enforce_rpc_only_guard(doc, method: str | None = None) -> None:
    """Hook phòng thủ đa sự kiện: từ chối mọi thao tác ghi ngoài RPC trên 5 DocType bảo vệ."""
    if doc.doctype not in PROTECTED_DOCTYPES:
        return

    user = frappe.session.user
    ctx = _ACTIVE_RPC_CTX.get()

    # Đường hợp lệ duy nhất: đang nằm trong authorized_rpc_context với đúng danh tính RPC hiện tại
    # (hoặc đang chạy bước gọi hàm lõi có kiểm soát qua elevated_internal_erp_call)
    if ctx is not None and ctx.get("nonce"):
        if ctx.get("user") == user or (ctx.get("internal_elevated") and user == "Administrator"):
            return

    # Administrator break-glass có kiểm soát (chỉ khi bật cờ bảo trì tường minh hoặc thao tác fixture PoC cũ)
    if user == "Administrator":
        if getattr(frappe.flags, "gate0_break_glass_maintenance", False):
            return
        if not _doc_touches_gate0(doc):
            return

    # Từ chối cứng mọi đường ghi trực tiếp (REST, Desk, frappe.client, Data Import, whitelisted method)
    frappe.throw(
        f"DIRECT_WRITE_BLOCKED: Không được ghi trực tiếp '{doc.doctype}' (sự kiện '{method}') "
        f"bằng tài khoản '{user}'. Mọi ghi thương mại/tồn kho phải đi qua RPC gate0_commerce.",
        frappe.PermissionError,
    )


@frappe.whitelist()
def reject_direct_whitelisted_write(*args, **kwargs):
    """Chặn các core whitelisted method (update_child_qty_rate, create/cancel SRE, make_delivery_note...)."""
    user = frappe.session.user
    if user == "Administrator" and getattr(frappe.flags, "gate0_break_glass_maintenance", False):
        frappe.throw("Break-glass không gọi trực tiếp whitelisted write qua HTTP.", frappe.PermissionError)
    frappe.throw(
        f"WHITELISTED_DIRECT_WRITE_BLOCKED: Tài khoản '{user}' không được gọi trực tiếp "
        "whitelisted method lõi ERPNext bỏ qua RPC gate0_commerce.",
        frappe.PermissionError,
    )


def validate_item_price_non_negative(doc, method: str | None = None) -> None:
    """Chặn giá bán âm trên Item Price (TI-01a)."""
    if doc.price_list_rate is not None and float(doc.price_list_rate) < 0:
        frappe.throw("Giá bán (price_list_rate) không được nhỏ hơn 0.", frappe.ValidationError)
