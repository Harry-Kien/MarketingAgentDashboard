"""So hai bí mật: thời gian không phụ thuộc nội dung, và không bao giờ ném lỗi."""
from __future__ import annotations

import hmac


def bang_nhau(mong_doi: str, nhan_duoc: str) -> bool:
    # So BYTE: `compare_digest` trên chuỗi NÉM `TypeError` khi có ký tự ngoài
    # ASCII — 500 cho một yêu cầu chưa ai xác thực. "surrogatepass" vì chuỗi
    # từ JSON có thể mang surrogate lẻ mà UTF-8 thường không mã hoá được.
    return hmac.compare_digest(mong_doi.encode("utf-8", "surrogatepass"),
                               nhan_duoc.encode("utf-8", "surrogatepass"))
