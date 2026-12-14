"""
Hình dạng khoá service account Google: đọc và kiểm, không ra mạng.

Tách khỏi `google_api` để `cau_hinh_dong` kiểm khoá NGAY lúc lưu mà không phụ
thuộc ngược vào bộ gọi Google — bộ ấy lấy chính khoá này từ `cau_hinh_dong`.
"""
from __future__ import annotations

import json
from dataclasses import dataclass


class GoogleChuaCauHinh(RuntimeError):
    """Chưa có khoá service account — tính năng tắt, không phải lỗi mạng."""


@dataclass(slots=True)
class KhoaDichVu:
    client_email: str
    private_key: str


def kiem_khoa(tho: str | None) -> KhoaDichVu:
    """Nội dung tệp khoá -> `KhoaDichVu`; thiếu hay hỏng thì nói rõ thiếu gì."""
    tho = (tho or "").strip()
    if not tho:
        raise GoogleChuaCauHinh(
            "Chưa cấu hình service account Google (GOOGLE_SERVICE_ACCOUNT_JSON). "
            "Dán tệp khoá JSON ở Trợ lý AI → Tri thức → Nguồn Google"
        )
    try:
        d = json.loads(tho)
    except ValueError as exc:
        raise GoogleChuaCauHinh("Khoá service account không phải JSON hợp lệ") from exc
    if not isinstance(d, dict) or d.get("type") != "service_account":
        raise GoogleChuaCauHinh("Tệp JSON không phải khoá service account (type khác 'service_account')")
    email = str(d.get("client_email") or "").strip()
    khoa = str(d.get("private_key") or "")
    if "@" not in email or "PRIVATE KEY" not in khoa:
        raise GoogleChuaCauHinh("Khoá service account thiếu client_email hoặc private_key")
    return KhoaDichVu(client_email=email, private_key=khoa)
