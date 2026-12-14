"""
Đọc nội dung đơn đã lưu (JSONB) và vân tay sản phẩm của nó — hàm thuần.

Lớp uỷ quyền AI so đề xuất với đơn đã có bằng chính vân tay này; để ở đây thì
nó không phải nhập ngược cả bộ thao tác đơn, vốn lại hỏi chính sách uỷ quyền.
"""
from __future__ import annotations

import hashlib
import json
from typing import Any


def _items_tu_json(gia_tri: Any) -> list[dict[str, Any]]:
    if isinstance(gia_tri, str):
        try:
            gia_tri = json.loads(gia_tri)
        except ValueError:
            return []
    return [it for it in (gia_tri or []) if isinstance(it, dict)]


def _dict_tu_json(gia_tri: Any) -> dict[str, Any]:
    """Giải mã trường JSONB dạng dict (kể cả dòng cũ lưu chuỗi JSON)."""
    if isinstance(gia_tri, str):
        try:
            gia_tri = json.loads(gia_tri)
        except ValueError:
            return {}
    return gia_tri if isinstance(gia_tri, dict) else {}


def van_tay_san_pham(items: list[dict[str, Any]]) -> str:
    """
    Vân tay ổn định theo (mã SKU, tổng số lượng), không phụ thuộc thứ tự dòng.

    Dùng chung giữa AI (`tools._luu_don_moi`) và nhân viên (`tao_don_thu_cong`)
    để cả hai luồng chia sẻ cùng một khoá `pg_advisory_xact_lock` và nhận diện
    trùng yêu cầu đặt hàng kể cả khi thứ tự sản phẩm khác nhau.
    """
    gop: dict[str, int] = {}
    for it in items:
        ma = str(it.get("ma") or "").strip()
        if not ma:
            continue
        try:
            sl = int(it.get("so_luong") or 0)
        except (TypeError, ValueError):
            sl = 0
        gop[ma] = gop.get(ma, 0) + sl
    chuan = sorted(gop.items())
    return hashlib.md5(
        json.dumps(chuan, sort_keys=True, ensure_ascii=False).encode("utf-8")
    ).hexdigest()
