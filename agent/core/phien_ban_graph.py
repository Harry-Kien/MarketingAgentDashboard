"""
Phiên bản Graph API của Meta — MỘT chỗ khai cho cả hệ thống.

Nằm ngoài `agent/config.py` vì cổng nền tảng (`agent/api/cong_nen_tang.py`) là
tiến trình riêng, không nạp cấu hình cửa hàng, nhưng vẫn phải gọi Meta bằng
đúng phiên bản các cửa hàng đang dùng. Hai nơi tự khai là hai nơi lệch nhau
vào đúng ngày nâng phiên bản.
"""
from __future__ import annotations

GRAPH_VERSION_MAC_DINH = "v23.0"
