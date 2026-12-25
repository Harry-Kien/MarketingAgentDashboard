"""
Hạn dùng của gói cước — phần TÍNH NGÀY, không chạm Docker hay CSDL.

Tách khỏi `cua_hang.py` để mọi mốc đều thử được mà không dựng gì. Chỉ dùng
thư viện chuẩn: lệnh chạy bằng python3 của máy chủ, nơi không cài gói của app.

Ba nấc, theo thứ tự hại khách của cửa hàng ít nhất trước:

    sắp hết   báo người vận hành; chủ shop thấy dải nhắc trên dashboard
    hết hạn   AI ngừng nhận, NGƯỜI vẫn trả lời khách (agent/goi_cuoc.py)
    hết ân hạn  tạm dừng container — tin khách gửi tới lúc này không ai nhận

Không nấc nào xoá dữ liệu: quên đóng tiền một tuần không được là mất khách.
"""
from __future__ import annotations

import calendar
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone

NGAY_DUNG_THU = 14
NGAY_AN_HAN = 7
MOC_NHAC = (1, 3, 7)
_THANG_TOI_DA = 60


@dataclass(frozen=True)
class Viec:
    loai: str      # nhac | het_han | tam_dung
    moc: str       # dấu ghi lại để mỗi mốc chỉ báo một lần
    con: int       # số ngày còn lại, âm là đã quá


def hom_nay() -> date:
    # Máy chủ thường chạy giờ UTC; "hết hạn ngày 5" là ngày 5 của chủ shop.
    return datetime.now(timezone(timedelta(hours=7))).date()


def cong_thang(het_han: date | None, thang: int, nay: date) -> date:
    """Cộng tháng từ hạn CŨ nếu còn hạn — trả sớm không được mất ngày."""
    if not 1 <= thang <= _THANG_TOI_DA:
        raise ValueError(f"Số tháng phải từ 1 đến {_THANG_TOI_DA}.")
    goc = max(het_han, nay) if het_han else nay
    so = goc.year * 12 + goc.month - 1 + thang
    nam, th = divmod(so, 12)
    return date(nam, th + 1, min(goc.day, calendar.monthrange(nam, th + 1)[1]))


def viec_can_lam(het_han: date | None, da_nhac: str | None, nay: date) -> Viec | None:
    if het_han is None:
        return None
    con = (het_han - nay).days
    if con < -NGAY_AN_HAN:
        return Viec("tam_dung", "tam_dung", con)
    if con < 0:
        viec = Viec("het_han", "het_han", con)
    else:
        moc = next((m for m in MOC_NHAC if con <= m), None)
        if moc is None:
            return None
        viec = Viec("nhac", str(moc), con)
    return None if viec.moc == da_nhac else viec
