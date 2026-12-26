"""
Băm và kiểm mật khẩu bằng scrypt của thư viện chuẩn — chậm có chủ đích.

Dùng chung cho đăng nhập (`xac_thuc`) và mã dự phòng hai bước (`hai_buoc`).
"""
from __future__ import annotations

import hashlib
import secrets

from agent.security.so_bi_mat import bang_nhau


# scrypt: chậm và tốn bộ nhớ có chủ đích. Tham số theo khuyến nghị OWASP
# cho ứng dụng tương tác — đủ chậm để dò mật khẩu không kinh tế, đủ nhanh
# để đăng nhập không thấy trễ.
_N, _R, _P = 2 ** 14, 8, 1


_DAI_KHOA = 32


def bam_mat_khau(mat_khau: str) -> str:
    """
    Băm mật khẩu kèm muối ngẫu nhiên. Trả chuỗi tự chứa đủ để kiểm lại.

    Muối riêng cho từng người: hai người đặt cùng mật khẩu vẫn ra hai bản
    băm khác nhau, nên lộ một bản không suy ra được bản kia.
    """
    muoi = secrets.token_bytes(16)
    khoa = hashlib.scrypt(mat_khau.encode(), salt=muoi, n=_N, r=_R, p=_P,
                          dklen=_DAI_KHOA)
    return f"scrypt${_N}${_R}${_P}${muoi.hex()}${khoa.hex()}"


def kiem_mat_khau(mat_khau: str, bam: str) -> bool:
    """
    So sánh bằng compare_digest — thời gian không phụ thuộc nội dung.

    So bằng `==` để lộ độ dài tiền tố đúng qua thời gian phản hồi; với đủ
    lần thử, đó là một đường dò mật khẩu.
    """
    try:
        thuat, n, r, p, muoi_hex, khoa_hex = bam.split("$")
        if thuat != "scrypt":
            return False
        khoa = hashlib.scrypt(
            mat_khau.encode(), salt=bytes.fromhex(muoi_hex),
            n=int(n), r=int(r), p=int(p), dklen=len(khoa_hex) // 2,
        )
    except (ValueError, TypeError):
        return False
    return bang_nhau(khoa.hex(), khoa_hex)
