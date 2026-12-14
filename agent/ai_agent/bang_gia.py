"""
Bảng giá model — DỮ LIỆU thuần, không phụ thuộc gì trong `agent`.

Tách khỏi `llm.py` vì `cau_hinh_dong` phải soi bảng này để từ chối tên model
gõ sai, trong khi `llm.py` lại đọc khoá API từ `cau_hinh_dong`: chung một
tệp là hai module phụ thuộc vòng vào nhau.
"""
from __future__ import annotations


# Giá niêm yết USD / 1 triệu token (input, output).
# Claude: giá chính thức. Gemini: xấp xỉ — kiểm tra lại trên bảng giá GCP.
PRICING: dict[str, tuple[float, float]] = {
    "claude-opus-5": (5.00, 25.00),
    "claude-opus-4-8": (5.00, 25.00),
    "claude-sonnet-5": (3.00, 15.00),
    "claude-sonnet-4-6": (3.00, 15.00),
    "claude-haiku-4-5": (1.00, 5.00),
    "gemini-2.5-pro": (1.25, 10.00),
    "gemini-2.5-flash": (0.30, 2.50),
    "gemini-2.5-flash-lite": (0.10, 0.40),
    "gpt-4o": (2.50, 10.00),
    "gpt-4o-mini": (0.15, 0.60),
    "gpt-4-turbo": (10.00, 30.00),
    "gpt-3.5-turbo": (0.50, 1.50),
}
