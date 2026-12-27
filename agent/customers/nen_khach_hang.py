"""
Nền dùng chung của Customer 360: lỗi nghiệp vụ, che PII và nhận diện PII trong văn bản.

VÌ SAO TÁCH RIÊNG
-----------------
`ho_so_khach` (trí nhớ AI) cần đúng ba thứ ở đây để từ chối lưu PII và báo lỗi
cho route. Lấy chúng từ `khach_hang_360` thì trí nhớ AI kéo theo cả tầng đơn
hàng, và khép một vòng `ho_so_khach → khach_hang_360 → du_lieu_ca_nhan →
ho_so_khach`. Mô-đun này là LÁ: chỉ dùng thư viện chuẩn, không nhập gì của
`agent/`. `khach_hang_360` nhập lại các tên này nên nơi gọi cũ không phải đổi.
"""
from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any


class LoiNghiepVuKhachHang(RuntimeError):
    """Lỗi nghiệp vụ / phân quyền / xung đột phiên bản có mã HTTP rõ ràng cho Customer 360."""

    def __init__(
        self,
        http_status: int,
        ma_loi: str,
        thong_bao: str,
        *,
        chi_tiet: Mapping[str, Any] | None = None,
    ) -> None:
        self.http_status = int(http_status)
        self.ma_loi = str(ma_loi)
        self.thong_bao = str(thong_bao)
        self.chi_tiet = dict(chi_tiet or {})
        super().__init__(self.thong_bao)


# Bốn lỗi danh tính (gộp/tách hồ sơ) vốn nằm đầu `agent.customers.identity`. Đặt ở
# mô-đun lá vì `agent.commerce.dong_bo_voucher_khach` ném `ContactConflict` và
# `agent.commerce.service` bắt nó: lấy từ `identity` là thương mại nhập ngược lên
# tầng khách hàng và khép vòng phụ thuộc. `identity` nhập lại cả bốn tên — vẫn là
# CÙNG một lớp, nên `except identity.ContactConflict` ở nơi gọi cũ bắt đúng.
class IdentityError(RuntimeError):
    """Lỗi nghiệp vụ Customer 360 an toàn để chuyển thành HTTP response."""


class ContactNotFound(IdentityError):
    pass


class ContactConflict(IdentityError):
    pass


class InvalidMerge(IdentityError):
    pass


_MAU_EMAIL_TRONG_VAN_BAN = re.compile(r"[a-z0-9._%+-]+@[a-z0-9.-]+\.[a-z]{2,}", re.IGNORECASE)
_MAU_LIEN_KET_MXH_CA_NHAN = re.compile(
    r"(?:facebook\.com|fb\.com|zalo\.me|instagram\.com|tiktok\.com/@)\S+",
    re.IGNORECASE,
)
_MAU_CUM_SO_DINH_DANH = re.compile(r"(?:\+?\d[\d\s.\-()]{6,}\d)")
_MAU_TU_KHOA_DIA_CHI_HOAC_DINH_DANH = re.compile(
    r"(?:"
    r"\b(?:số\s+nhà|địa\s+chỉ|đ/c|cccd|cmnd|căn\s+cước|hộ\s+chiếu|ngày\s+sinh|sinh\s+nhật|"
    r"số\s+tài\s+khoản|stk|mã\s+số\s+thuế|mst|bệnh\s+lý|viêm\s+da|dị\s+ứng\s+thuốc|"
    r"điều\s+trị\s+da\s+liễu|đơn\s+thuốc)\b"
    r"|"
    r"(?:^|[\s,;:])(?:ngõ|ngách|hẻm|đường|phường|quận|chung\s+cư|tòa\s+nhà|khu\s+phố|ấp|thôn)\s+\S+"
    r")",
    re.IGNORECASE,
)


def co_kha_nang_chua_pii_van_ban(van_ban: str | None) -> bool:
    """Bộ phân loại đa tín hiệu bảo thủ phát hiện văn bản tự do có khả năng chứa PII / dữ liệu nhạy cảm (`F-09`, `F-10`).

    Không chỉ dựa vào regex SĐT: quét đồng thời email, liên kết trang cá nhân, dãy số định danh (SĐT/CCCD/STK >= 8 chữ số),
    từ khóa địa chỉ cư trú chi tiết, giấy tờ định danh/ngày sinh và thông tin bệnh lý/da liễu nhạy cảm.
    """
    s = (van_ban or "").strip()
    if not s:
        return False
    if _MAU_EMAIL_TRONG_VAN_BAN.search(s) or _MAU_LIEN_KET_MXH_CA_NHAN.search(s):
        return True
    if _MAU_TU_KHOA_DIA_CHI_HOAC_DINH_DANH.search(s):
        return True
    for m in _MAU_CUM_SO_DINH_DANH.finditer(s):
        digits = "".join(ch for ch in m.group(0) if ch.isdigit())
        if len(digits) >= 8:
            return True
    return False


def mask_phone(value: str | None) -> str | None:
    if not value:
        return value
    return "*" * max(0, len(value) - 3) + value[-3:]


def mask_email(value: str | None) -> str | None:
    if not value or "@" not in value:
        return "***" if value else value
    local, domain = value.rsplit("@", 1)
    return (local[:1] or "*") + "***@" + domain
