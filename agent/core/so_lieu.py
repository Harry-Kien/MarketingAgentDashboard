"""
Đọc số từ CSDL: cột rỗng là 0, không phải lỗi.
"""
from __future__ import annotations


def _num(v) -> float:
    return float(v or 0)
