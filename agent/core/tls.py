"""
Một ngữ cảnh TLS dùng chung cho mọi lời gọi HTTP ngắn.

VÌ SAO CẦN
----------
`httpx.AsyncClient()` không có `verify=` thì tự đọc lại cả bộ chứng chỉ gốc,
đo được khoảng 95 ms CPU mỗi lần (16.12.2026). Đó là việc ĐỒNG BỘ: trong lúc
ấy vòng lặp sự kiện đứng, mọi người dùng khác cùng chờ. Màn Sức khoẻ tạo năm
client một lúc là nửa giây cả máy chủ không trả lời ai.

Vẫn kiểm chứng chỉ đầy đủ như mặc định của httpx; chỉ là đọc MỘT lần.
"""
from __future__ import annotations

import ssl
from functools import lru_cache

import httpx


@lru_cache(maxsize=1)
def ngu_canh_tls() -> ssl.SSLContext:
    return httpx.create_ssl_context()
