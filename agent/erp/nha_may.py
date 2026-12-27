"""
Dựng cổng theo cấu hình. Một chỗ duy nhất biết `ERP_LOAI` nghĩa là gì.

VÌ SAO NÉM KHI `ERP_LOAI` LẠ
----------------------------
Cám dỗ là rơi về `tep` cho "an toàn". Nhưng gõ sai `ERP_LOAI=odooo` rồi lặng
lẽ đọc file là chạy suốt tháng với giá cũ mà tưởng đang nối ERP — hỏng im
lặng, đúng khuôn đã cắn repo này bốn lần. Nổ to lúc khởi động rẻ hơn nhiều.
"""
from __future__ import annotations

from agent import cau_hinh_dong
from agent.config import settings
from agent.erp.cong import Cong
from agent.erp.hop_dong import NguonERP

# Thêm "mcp" khi có ERP nào ship sẵn máy chủ MCP.
_LOAI_HOP_LE = ("tep", "erpnext", "odoo")

_cong: Cong | None = None


def tao_nguon() -> NguonERP:
    from agent.commerce import kho

    kho.kiem_tra_khong_ha_cap_single_sor_sau_cutover()
    loai = (settings.erp_loai or "tep").strip().lower()
    if loai == "tep":
        from agent.erp.tep import NguonTep

        return NguonTep()
    if loai == "erpnext":
        from agent.erp.erpnext import NguonErpNext

        # Adapter tự kiểm cấu hình và NÉM ngay lúc dựng nếu thiếu. Để nó nổ
        # ở đây, lúc khởi động, chứ không bắt lại thành đường lui im lặng.
        return NguonErpNext()
    if loai == "odoo":
        from agent.erp.odoo import NguonOdoo

        return NguonOdoo()
    raise ValueError(
        f"ERP_LOAI={loai!r} không nhận ra. Hợp lệ: {', '.join(_LOAI_HOP_LE)}"
    )


def cong() -> Cong:
    global _cong
    if _cong is None:
        _cong = Cong(
            tao_nguon(),
            ttl_gia=settings.erp_ttl_gia,
            ttl_ton=settings.erp_ttl_ton,
            ngat_mach_so_lan=settings.erp_ngat_mach_so_lan,
            ngat_mach_giay=settings.erp_ngat_mach_giay,
            cache_toi_da=settings.erp_cache_toi_da,
            han_cho_giay=settings.erp_han_cho_giay,
            so_lan_thu=settings.erp_so_lan_thu,
        )
    return _cong


def dat_lai() -> None:
    """Chỉ dùng trong test."""
    global _cong
    _cong = None


def bo_cong_sau_doi_cau_hinh() -> None:
    """Đổi URL/khoá ERPNext trên dashboard thì lần gọi kế dựng cổng MỚI.

    `NguonErpNext` chụp URL và khoá lúc dựng, còn cổng sống suốt đời tiến
    trình. Không bỏ cổng cũ thì dashboard báo "có hiệu lực ngay" trong khi
    giá và tồn kho vẫn hỏi ERP bằng khoá cũ tới lần khởi động lại.

    Mất cache giá/tồn và trạng thái ngắt mạch là chủ ý: chúng thuộc về bộ
    khoá cũ. Client HTTP cũ không đóng tay — lời gọi đang chạy dở vẫn cần
    nó; nó tự đóng khi không còn ai giữ.
    """
    global _cong
    _cong = None


cau_hinh_dong.dang_ky_huy_cache(
    "erp", lambda: bo_cong_sau_doi_cau_hinh(), tien_to=("ERPNEXT_", "ERP_"))


async def dong_bo_neu_can() -> None:
    """Đồng bộ cấu hình ERPNext từ CSDL ở đầu nghiệp vụ ERP (KN-08)."""
    if (settings.erp_loai or "tep").strip().lower() != "erpnext":
        return
    await cau_hinh_dong.dong_bo(nhom="erp")


def kiem_loi_neu_can() -> None:
    """Kiểm lỗi đọc/giải mã ERPNext trong RAM (0 truy vấn) sau khi lượt cha đã đồng bộ."""
    if (settings.erp_loai or "tep").strip().lower() != "erpnext":
        return
    cau_hinh_dong.kiem_loi(nhom="erp")
