"""
Chữ ký webhook Meta ở cổng: kiểm lúc vào, ký lại lúc chuyển đi.

Cổng TÁCH một lô của Meta thành từng phần cho từng cửa hàng, nên thân chuyển
đi khác byte với thân Meta đã ký. Ký lại bằng chính bí mật ứng dụng thì cửa
hàng giữ nguyên phép kiểm chữ ký của nó — và vì cổng ký thay, phép kiểm lúc
VÀO là thứ duy nhất ngăn người lạ mượn cổng ký một tin bịa.
"""
from __future__ import annotations

import hashlib
import hmac


def ky_meta(bi_mat: str, than: bytes) -> str:
    return "sha256=" + hmac.new(bi_mat.encode(), than, hashlib.sha256).hexdigest()


def chu_ky_meta_hop_le(bi_mat: str, than: bytes, chu_ky: str) -> bool:
    # Chưa đặt bí mật thì TỪ CHỐI: HMAC với khoá rỗng ai cũng tính được.
    if not bi_mat or not chu_ky:
        return False
    return hmac.compare_digest(ky_meta(bi_mat, than).encode(), chu_ky.encode())
