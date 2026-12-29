"""
Dựng cổng theo cấu hình. Một chỗ duy nhất biết `ERP_LOAI` nghĩa là gì.

VÌ SAO NÉM KHI `ERP_LOAI` LẠ
----------------------------
Cám dỗ là rơi về `tep` cho "an toàn". Nhưng gõ sai `ERP_LOAI=odooo` rồi lặng
lẽ đọc file là chạy suốt tháng với giá cũ mà tưởng đang nối ERP — hỏng im
lặng, đúng khuôn đã cắn repo này bốn lần. Nổ to lúc khởi động rẻ hơn nhiều.

HAI CẤU HÌNH, HAI CÂU HỎI
-------------------------
`ERP_LOAI` trả lời «ĐỌC giá, tồn, danh mục ở đâu». `ERP_DICH_DAY_DON` trả lời
«đơn đã chốt được ĐẨY đi đâu». Trước đây một biến gánh cả hai, nên muốn đẩy
đơn sang ERPNext thì buộc phải giao luôn cả kho cho nó.

    ERP_LOAI=tep                              không ERP — kho của hệ thống
    ERP_LOAI=tep + ERP_DICH_DAY_DON=erpnext   ADAPTER — kho của hệ thống là chính,
                                              ERPNext chỉ NHẬN đơn / mã vận đơn /
                                              lệnh ẩn danh khách
    ERP_LOAI=erpnext                          ERPNext là nguồn duy nhất
    ERP_LOAI=odoo                             Odoo

Mọi tổ hợp khác NÉM kèm cách sửa (`la_adapter_erpnext`). Vì thế có HAI cổng:
`cong()` cho đường đọc, `cong_ghi()` cho đường ghi và đường đọc CHỨNG TỪ đã
đẩy (Sales Order). Ngoài adapter hai cổng là một.
"""
from __future__ import annotations

from agent import cau_hinh_dong
from agent.config import settings
from agent.erp.cong import Cong
from agent.erp.hop_dong import NguonERP

# Thêm "mcp" khi có ERP nào ship sẵn máy chủ MCP.
_LOAI_HOP_LE = ("tep", "erpnext", "odoo")
# Rỗng = «đẩy theo ERP_LOAI như trước giờ». Thêm đích mới thì thêm ở đây.
_DICH_HOP_LE = ("", "erpnext")

# Tên chế độ → câu cho NGƯỜI đọc. Một chỗ, để sức khoẻ, màn Kết nối, màn Hệ
# thống và `san_sang` không mỗi nơi tự đặt một cách gọi.
NHAN_CHE_DO = {
    "khong_erp": "Không ERP — kho của hệ thống",
    "adapter_erpnext": "ERPNext nhận đơn — kho của hệ thống là chính",
    "nguon_duy_nhat_erpnext": "ERPNext là nguồn duy nhất",
    "odoo": "Odoo",
}

_cong: Cong | None = None
_cong_ghi: Cong | None = None


def _loai_doc() -> str:
    return (settings.erp_loai or "tep").strip().lower()


def dich_day_don() -> str:
    """Đích đẩy đã chuẩn hoá. Giá trị lạ thì NÉM — gõ sai mà coi như «không đẩy» là hỏng im lặng."""
    dich = (settings.erp_dich_day_don or "").strip().lower()
    if dich not in _DICH_HOP_LE:
        raise ValueError(
            f"ERP_DICH_DAY_DON={dich!r} không nhận ra. Hợp lệ: để trống (đẩy theo "
            "ERP_LOAI như trước giờ) hoặc 'erpnext' (đi cùng ERP_LOAI=tep)."
        )
    return dich


def la_adapter_erpnext() -> bool:
    """
    Kho của hệ thống là chính, ERPNext chỉ nhận đơn?

    Đúng MỘT tổ hợp trả `True`: `ERP_LOAI=tep` + `ERP_DICH_DAY_DON=erpnext`.
    Tổ hợp vô nghĩa thì ném thay vì chọn hộ: chọn hộ nghĩa là hệ thống chạy ở
    một chế độ mà người cấu hình không hề yêu cầu.
    """
    if dich_day_don() != "erpnext":
        return False
    loai = _loai_doc()
    if bool(getattr(settings, "single_sor_cutover_locked", False)):
        raise ValueError(
            "SINGLE_SOR_CUTOVER_LOCKED=true nghĩa là ERPNext đã là nguồn duy nhất và "
            "không được lùi về kho của hệ thống — không dùng được cùng "
            "ERP_DICH_DAY_DON=erpnext. Bỏ ERP_DICH_DAY_DON (giữ ERP_LOAI=erpnext), "
            "hoặc gỡ khoá cutover nếu thật sự muốn kho của hệ thống là chính."
        )
    if loai == "erpnext":
        raise ValueError(
            "ERP_LOAI=erpnext đã là chế độ «ERPNext là nguồn duy nhất»: đơn vốn được "
            "ghi thẳng vào ERPNext, đặt thêm ERP_DICH_DAY_DON=erpnext là vô nghĩa. "
            "Muốn kho của hệ thống là chính: đặt ERP_LOAI=tep và giữ "
            "ERP_DICH_DAY_DON=erpnext. Muốn ERPNext là nguồn duy nhất: bỏ ERP_DICH_DAY_DON."
        )
    if loai == "odoo":
        raise ValueError(
            "ERP_LOAI=odoo không đi cùng ERP_DICH_DAY_DON=erpnext được: đọc giá/tồn ở "
            "Odoo mà đẩy đơn sang ERPNext là hai sổ cái lệch nhau. Bỏ ERP_DICH_DAY_DON, "
            "hoặc đặt ERP_LOAI=tep để kho của hệ thống là chính."
        )
    if loai != "tep":
        raise ValueError(
            f"ERP_LOAI={loai!r} không nhận ra. Hợp lệ: {', '.join(_LOAI_HOP_LE)} "
            "(ERP_DICH_DAY_DON=erpnext chỉ đi cùng ERP_LOAI=tep)."
        )
    return True


def che_do_erp() -> str:
    """Tên chế độ đang chạy — khoá của `NHAN_CHE_DO`. Ném khi cấu hình vô nghĩa."""
    if la_adapter_erpnext():
        return "adapter_erpnext"
    loai = _loai_doc()
    if loai == "erpnext" or bool(getattr(settings, "single_sor_cutover_locked", False)):
        return "nguon_duy_nhat_erpnext"
    return {"tep": "khong_erp", "odoo": "odoo"}.get(loai, loai)


def kiem_cau_hinh_khoi_dong() -> None:
    """
    Gọi lúc nạp ứng dụng: cấu hình đích đẩy vô nghĩa thì máy chủ KHÔNG lên.

    Không có chốt này lỗi chỉ lộ ở đơn đầu tiên được chốt — tức là sau khi
    khách đã được báo «đã chốt» — hoặc tệ hơn, ở vòng nền không ai nhìn.
    Cùng lý do với `quyen.kiem_moi_route_co_quyen`.
    """
    la_adapter_erpnext()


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


def tao_nguon_ghi() -> NguonERP:
    """
    Nguồn để GHI ra ngoài: Sales Order, mã vận đơn, ẩn danh khách.

    Ở adapter đó là ERPNext dù nguồn đọc là tệp. Thiếu URL/khoá thì
    `NguonErpNext` ném ngay lúc dựng — KHÔNG lùi về `tep`: lùi ở đây là «đẩy
    xong» vào hư không. Ngoài adapter: đúng nguồn đọc, như trước giờ.
    """
    if la_adapter_erpnext():
        from agent.erp.erpnext import NguonErpNext

        return NguonErpNext()
    return tao_nguon()


def _dung_cong(nguon: NguonERP) -> Cong:
    # Danh mục của chính ta: đọc lại rẻ, còn nhớ giá thì một tiến trình khác vừa
    # sửa giá mà tiến trình này báo giá cũ tới 15 phút.
    cua_ta = nguon.ten == "tep"
    return Cong(
        nguon,
        ttl_gia=0 if cua_ta else settings.erp_ttl_gia,
        ttl_ton=0 if cua_ta else settings.erp_ttl_ton,
        ngat_mach_so_lan=settings.erp_ngat_mach_so_lan,
        ngat_mach_giay=settings.erp_ngat_mach_giay,
        cache_toi_da=settings.erp_cache_toi_da,
        han_cho_giay=settings.erp_han_cho_giay,
        so_lan_thu=settings.erp_so_lan_thu,
    )


def cong() -> Cong:
    global _cong
    if _cong is None:
        _cong = _dung_cong(tao_nguon())
    return _cong


def cong_ghi() -> Cong:
    """
    Cổng quanh NGUỒN GHI — cũng là nơi đọc lại chứng từ đã đẩy (`doc_don`) và
    hỏi sức khoẻ của ERPNext ở adapter.

    Cổng riêng, không dùng chung `cong()`: ngắt mạch của ERPNext không được
    phép chặn đường đọc kho của hệ thống, và ngược lại. Ngoài adapter trả
    chính `cong()` — một nguồn, một cổng, hành vi cũ.
    """
    global _cong_ghi
    if not la_adapter_erpnext():
        return cong()
    if _cong_ghi is None:
        _cong_ghi = _dung_cong(tao_nguon_ghi())
    return _cong_ghi


def dat_lai() -> None:
    """Chỉ dùng trong test."""
    global _cong, _cong_ghi
    _cong = None
    _cong_ghi = None


def bo_cong_sau_doi_cau_hinh() -> None:
    """Đổi URL/khoá ERPNext trên dashboard thì lần gọi kế dựng cổng MỚI.

    `NguonErpNext` chụp URL và khoá lúc dựng, còn cổng sống suốt đời tiến
    trình. Không bỏ cổng cũ thì dashboard báo "có hiệu lực ngay" trong khi
    giá và tồn kho vẫn hỏi ERP bằng khoá cũ tới lần khởi động lại.

    Mất cache giá/tồn và trạng thái ngắt mạch là chủ ý: chúng thuộc về bộ
    khoá cũ. Client HTTP cũ không đóng tay — lời gọi đang chạy dở vẫn cần
    nó; nó tự đóng khi không còn ai giữ.
    """
    global _cong, _cong_ghi
    _cong = None
    _cong_ghi = None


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


# --- Đường GHI -----------------------------------------------------------
#
# Tách khỏi hai hàm trên có chủ ý. `dong_bo_neu_can` nằm trên cả đường ĐỌC
# (tra tồn, tính giá lúc tạo đơn). Ở adapter nguồn đọc là kho của hệ thống;
# nếu hai hàm ấy cũng đồng bộ cấu hình ERPNext thì một khoá ERPNext giải mã
# hỏng sẽ làm hỏng luôn việc tạo đơn — đúng điều adapter sinh ra để tránh.

#
# Ngoài adapter chúng GỌI LẠI đúng hai hàm trên (một nguồn, một cách đồng bộ),
# nên ba chế độ cũ không đổi một bước nào.

async def dong_bo_ghi_neu_can() -> None:
    """Đồng bộ cấu hình ERPNext trước khi GHI (đẩy đơn, vận đơn, ẩn danh) hoặc đọc chứng từ."""
    if la_adapter_erpnext():
        await cau_hinh_dong.dong_bo(nhom="erp")
        return
    await dong_bo_neu_can()


def kiem_loi_ghi_neu_can() -> None:
    """Bản của `kiem_loi_neu_can` cho đường ghi."""
    if la_adapter_erpnext():
        cau_hinh_dong.kiem_loi(nhom="erp")
        return
    kiem_loi_neu_can()
