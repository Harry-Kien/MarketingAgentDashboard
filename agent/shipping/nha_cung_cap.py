"""
Chọn hãng vận chuyển và đồng bộ cấu hình của đúng hãng ấy từ CSDL.

Dùng chung cho luồng tạo vận đơn (`service`) và luồng đối soát (`doi_soat`).
"""
from __future__ import annotations

from agent import cau_hinh_dong
from agent.shipping.base import BaseShippingProvider
from agent.shipping.ghn import GHNShippingProvider
from agent.shipping.ghtk import GHTKShippingProvider
from agent.shipping.mock import MockShippingProvider


_PROVIDERS: dict[str, BaseShippingProvider] = {}

# Tên hãng hiện cho người. Nằm ở đây (không ở `service`) để các mô-đun lá —
# `sau_cap_nhat`, `doi_soat` — dùng được mà không nhập ngược `service`.
NHAN_HANG_VAN_CHUYEN: dict[str, str] = {
    "ghn": "Giao Hàng Nhanh (GHN)",
    "ghtk": "Giao Hàng Tiết Kiệm (GHTK)",
    "none": "Không sử dụng dịch vụ vận chuyển",
}


def get_provider(name: str | None = None) -> BaseShippingProvider:
    global _PROVIDERS
    if name is None:
        key = (cau_hinh_dong.lay("SHIPPING_PROVIDER") or "").strip().lower()
    else:
        key = (name or "").strip().lower()
    if key not in {"ghn", "ghtk", "mock"}:
        raise ValueError("Chưa chọn hãng vận chuyển hợp lệ (ghn/ghtk); mock chỉ dùng diễn tập.")
    if key not in _PROVIDERS:
        if key == "ghn":
            _PROVIDERS[key] = GHNShippingProvider()
        elif key == "ghtk":
            _PROVIDERS[key] = GHTKShippingProvider()
        else:
            _PROVIDERS[key] = MockShippingProvider(code=key, name="Mock Shipping Partner")
    return _PROVIDERS[key]


_KHOA_THEO_HANG: dict[str, tuple[str, ...]] = {
    "ghn": ("GHN_API_URL", "GHN_TOKEN", "GHN_SHOP_ID"),
    "ghtk": (
        "GHTK_API_URL", "GHTK_TOKEN", "GHTK_MA_DOI_TAC", "GHTK_KHO_ID",
        "GHTK_LAY_TEN", "GHTK_LAY_SDT", "GHTK_LAY_DIA_CHI",
        "GHTK_LAY_TINH", "GHTK_LAY_HUYEN", "GHTK_LAY_PHUONG",
    ),
}


async def _dong_bo_cau_hinh_hang(ma_hang: str) -> None:
    """Đồng bộ cấu hình của đúng hãng vận chuyển + SHIPPING_PROVIDER từ CSDL ở đầu thao tác (KN-08 / KN-05.1)."""
    khoa = _KHOA_THEO_HANG.get((ma_hang or "").strip().lower())
    if not khoa:
        await cau_hinh_dong.dong_bo(khoa=("SHIPPING_PROVIDER",))
        return
    await cau_hinh_dong.dong_bo(khoa=("SHIPPING_PROVIDER",) + khoa)
