"""Quy ước mã đơn và cửa sổ chống trùng dùng chung cho mọi lối tạo đơn."""
import time

CUA_SO_CHONG_TRUNG_GIAY = 600
_KY_TU_MA_DON = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"


def _sinh_ma_don() -> str:
    """
    "AS" + thời điểm tới giây + 3 ký tự ngẫu nhiên.

    Bản trước chỉ có thời điểm tới giây: hai khách chốt cùng giây thì
    `ma_don UNIQUE` hất một người ra, và nhánh `except` bắt "duplicate" báo
    người đó "đơn đã ghi nhận" — khách mất đơn mà vẫn tin là có đơn.

    Phần ngẫu nhiên toàn chữ in/số liền khối với phần đầu: bộ che số điện
    thoại (`che_du_lieu`) bỏ qua chuỗi số dính vào chữ, nên mã đơn không bị
    che nhầm thành [SĐT_n].
    """
    import secrets

    duoi = "".join(secrets.choice(_KY_TU_MA_DON) for _ in range(3))
    return "AS" + time.strftime("%y%m%d%H%M%S") + duoi
