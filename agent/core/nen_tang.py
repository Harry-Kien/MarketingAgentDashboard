"""Chuẩn hóa và xác định nền tảng giao tiếp dùng chung (BA-KENH-01.1).

Tách bạch nền tảng giao tiếp với khách hàng (`Zalo`, `Zalo OA`, `Facebook`,
`Instagram`, `WhatsApp`, `Web chat`) khỏi adapter kỹ thuật (`zalocrm`,
`chatwoot`), tài khoản kết nối (`channel_accounts`) và nguồn tạo đơn
(`orders.channel`, `khong_ro`). Không mặc định dữ liệu legacy thiếu căn cứ
là `zalo_personal` hay `webchat`.
"""
from __future__ import annotations

import re

_BI_DANH = re.compile(r"^[a-z_][a-z0-9_]*$")


def _kiem_bi_danh(bi_danh: str) -> str:
    if not _BI_DANH.match(bi_danh):
        raise ValueError(f"Bí danh bảng không hợp lệ: {bi_danh!r}")
    return bi_danh

THU_TU_NEN_TANG = (
    "zalo_personal",
    "zalo_oa",
    "facebook",
    "instagram",
    "whatsapp",
    "webchat",
    "telegram",
    "khong_ro",
)

TEN_NEN_TANG: dict[str, str] = {
    "zalo_personal": "Zalo",
    "zalo_oa": "Zalo OA",
    "facebook": "Facebook",
    "instagram": "Instagram",
    "whatsapp": "WhatsApp",
    "webchat": "Web chat",
    "telegram": "Telegram",
    "khong_ro": "Chưa xác định",
}

BI_DANH_NEN_TANG: dict[str, tuple[str, ...]] = {
    "zalo_personal": ("zalo_personal",),
    "zalo_oa": ("zalo_oa",),
    "facebook": ("facebook", "messenger", "facebookpage", "facebook_comment"),
    "instagram": ("instagram",),
    "whatsapp": ("whatsapp",),
    "webchat": ("webchat", "web", "webwidget"),
    "telegram": ("telegram",),
    "khong_ro": ("khong_ro",),
}

ADAPTER_CU = frozenset({"zalocrm", "chatwoot"})

_BO_QUA_TRONG_LOC = ADAPTER_CU | frozenset({"phong_thu"})


def chuan_hoa_nen_tang(raw: str | None) -> str | None:
    """Chuẩn hóa một giá trị kênh/nền tảng về mã nền tảng giao tiếp.

    Trả `None` khi rỗng, là kênh thử `phong_thu`, hoặc chỉ là tên adapter kỹ
    thuật (`zalocrm`, `chatwoot`) chưa đủ căn cứ xác định nền tảng thật.
    """
    s = (raw or "").strip().lower()
    if not s or s in _BO_QUA_TRONG_LOC:
        return None
    for ma, nhom in BI_DANH_NEN_TANG.items():
        if s in nhom:
            return ma
    return s


def xac_dinh_nen_tang(
    *ung_vien: str | None,
    mac_dinh: str | None = "khong_ro",
) -> str | None:
    """Xác định nền tảng đáng tin cậy theo thứ tự ưu tiên các ứng viên.

    Bỏ qua `zalocrm`, `chatwoot`, `khong_ro` khi còn ứng viên kế tiếp đáng
    tin cậy hơn; nếu có dấu hiệu kênh thử `phong_thu` thì trả `None` để không
    bao giờ gán nhầm thành `webchat` hoặc `Chưa xác định` (`khong_ro`).
    """
    for raw in ung_vien:
        if (raw or "").strip().lower() == "phong_thu":
            return None
    for raw in ung_vien:
        ma = chuan_hoa_nen_tang(raw)
        if ma and ma != "khong_ro":
            return ma
    return mac_dinh


def ten_nen_tang(
    *ung_vien: str | None,
    mac_dinh: str | None = "khong_ro",
) -> str:
    """Tên hiển thị tiếng Việt thống nhất của nền tảng giao tiếp."""
    ma = xac_dinh_nen_tang(*ung_vien, mac_dinh=mac_dinh)
    if not ma:
        return ""
    return TEN_NEN_TANG.get(ma, ma)


def sap_xep_nen_tang(ds: set[str] | list[str]) -> list[dict[str, str]]:
    """Sắp xếp danh sách mã nền tảng theo thứ tự chuẩn và gắn nhãn hiển thị."""
    thu_tu = {m: i for i, m in enumerate(THU_TU_NEN_TANG)}
    sach = sorted(
        {m for m in ds if m},
        key=lambda x: (thu_tu.get(x, 99), TEN_NEN_TANG.get(x, x)),
    )
    return [{"ma": m, "ten": TEN_NEN_TANG.get(m, m)} for m in sach]


def sql_nen_tang_tin_cay(*bieu_thuc: str) -> str:
    """Biểu thức SQL CASE xác định nền tảng chuẩn theo thứ tự ứng viên tin cậy.

    Ưu tiên nhận diện `'phong_thu'` trước để dữ liệu Phòng thử không bao giờ
    rơi sang `'webchat'` hay `'khong_ro'`. Các ứng viên còn lại chuẩn hóa
    thường/trim qua `BI_DANH_NEN_TANG`, bỏ qua `zalocrm`, `chatwoot`, `khong_ro`.
    """
    nhanh: list[str] = []
    for expr in bieu_thuc:
        norm = f"lower(trim(coalesce({expr}, '')))"
        nhanh.append(f"WHEN {norm} = 'phong_thu' THEN 'phong_thu'")
    for expr in bieu_thuc:
        norm = f"lower(trim(coalesce({expr}, '')))"
        for ma, bi_danh in BI_DANH_NEN_TANG.items():
            if ma == "khong_ro":
                continue
            ds_sql = ", ".join(f"'{v}'" for v in bi_danh)
            nhanh.append(f"WHEN {norm} IN ({ds_sql}) THEN '{ma}'")
        nhanh.append(
            f"WHEN {norm} NOT IN ('', 'zalocrm', 'chatwoot', 'phong_thu', 'khong_ro') "
            f"THEN {norm}"
        )
    return "CASE " + " ".join(nhanh) + " ELSE 'khong_ro' END"


# ---------------- Cách ly dữ liệu Phòng thử (BA-KENH-01.2) ----------------


def sql_la_tai_khoan_phong_thu(bi_danh: str = "account") -> str:
    """Biểu thức SQL đúng khi tài khoản kênh là tài khoản giả của Phòng thử."""
    b = _kiem_bi_danh(bi_danh)
    return (
        f"(lower(trim(coalesce({b}.channel, ''))) = 'phong_thu' "
        f"OR lower(trim(coalesce({b}.external_account_id, ''))) = 'phong-thu')"
    )


def sql_khong_phai_tai_khoan_phong_thu(bi_danh: str = "account") -> str:
    return f"NOT {sql_la_tai_khoan_phong_thu(bi_danh)}"


def sql_la_hoi_thoai_phong_thu(bi_danh: str = "conversation") -> str:
    """Biểu thức SQL đúng khi hội thoại thuộc Phòng thử Agent."""
    b = _kiem_bi_danh(bi_danh)
    return (
        f"(lower(trim(coalesce({b}.channel, ''))) = 'phong_thu' "
        f"OR lower(trim(coalesce({b}.nen_tang, ''))) = 'phong_thu' "
        f"OR EXISTS (SELECT 1 FROM channel_accounts acc_pt "
        f"WHERE acc_pt.id = {b}.account_id "
        f"AND {sql_la_tai_khoan_phong_thu('acc_pt')}))"
    )


def sql_khong_phai_hoi_thoai_phong_thu(bi_danh: str = "conversation") -> str:
    return f"NOT {sql_la_hoi_thoai_phong_thu(bi_danh)}"


def sql_la_diem_phong_thu(bi_danh: str = "point") -> str:
    """Biểu thức SQL đúng khi điểm danh tính thuộc Phòng thử Agent."""
    b = _kiem_bi_danh(bi_danh)
    return (
        f"(lower(trim(coalesce({b}.external_user_id, ''))) = 'phong-thu' "
        f"OR EXISTS (SELECT 1 FROM channel_accounts acc_pt "
        f"WHERE acc_pt.id = {b}.channel_account_id "
        f"AND {sql_la_tai_khoan_phong_thu('acc_pt')}) "
        f"OR (EXISTS (SELECT 1 FROM conversations cv_pt_any "
        f"WHERE cv_pt_any.contact_point_id = {b}.id) "
        f"AND NOT EXISTS (SELECT 1 FROM conversations cv_pt_real "
        f"WHERE cv_pt_real.contact_point_id = {b}.id "
        f"AND {sql_khong_phai_hoi_thoai_phong_thu('cv_pt_real')})))"
    )


def sql_khong_phai_diem_phong_thu(bi_danh: str = "point") -> str:
    return f"NOT {sql_la_diem_phong_thu(bi_danh)}"


def sql_la_khach_phong_thu(bi_danh: str = "contact") -> str:
    """Biểu thức SQL đúng khi hồ sơ khách CHỈ có dữ liệu Phòng thử.

    Khách có ít nhất một danh tính thật hoặc hội thoại vận hành không bao giờ
    khớp điều kiện này — chỉ phần dữ liệu thử của họ mới bị lọc riêng ở
    các truy vấn chi tiết.
    """
    b = _kiem_bi_danh(bi_danh)
    return (
        f"((EXISTS (SELECT 1 FROM contact_points pt_pt "
        f"WHERE pt_pt.contact_id = {b}.id AND {sql_la_diem_phong_thu('pt_pt')}) "
        f"OR EXISTS (SELECT 1 FROM conversations cv_pt "
        f"WHERE cv_pt.contact_id = {b}.id AND {sql_la_hoi_thoai_phong_thu('cv_pt')})) "
        f"AND NOT EXISTS (SELECT 1 FROM contact_points pt_that "
        f"WHERE pt_that.contact_id = {b}.id AND {sql_khong_phai_diem_phong_thu('pt_that')}) "
        f"AND NOT EXISTS (SELECT 1 FROM conversations cv_that "
        f"WHERE cv_that.contact_id = {b}.id AND {sql_khong_phai_hoi_thoai_phong_thu('cv_that')}))"
    )


def sql_khong_phai_khach_phong_thu(bi_danh: str = "contact") -> str:
    return f"NOT {sql_la_khach_phong_thu(bi_danh)}"


def sql_la_don_phong_thu(bi_danh: str = "o") -> str:
    """Biểu thức SQL đúng khi đơn hàng gắn với Phòng thử."""
    b = _kiem_bi_danh(bi_danh)
    return (
        f"(lower(trim(coalesce({b}.channel, ''))) = 'phong_thu' "
        f"OR ({b}.conversation_id IS NOT NULL AND EXISTS ("
        f"SELECT 1 FROM conversations cv_o_pt "
        f"WHERE cv_o_pt.id = {b}.conversation_id "
        f"AND {sql_la_hoi_thoai_phong_thu('cv_o_pt')})))"
    )


def sql_khong_phai_don_phong_thu(bi_danh: str = "o") -> str:
    return f"NOT {sql_la_don_phong_thu(bi_danh)}"


def sql_la_cong_viec_phong_thu(bi_danh: str = "cong_viec") -> str:
    """Biểu thức SQL đúng khi công việc gắn hội thoại, đơn hoặc khách chỉ thử."""
    b = _kiem_bi_danh(bi_danh)
    return (
        f"(({b}.conversation_id IS NOT NULL AND EXISTS ("
        f"SELECT 1 FROM conversations cv_v_pt "
        f"WHERE cv_v_pt.id = {b}.conversation_id "
        f"AND {sql_la_hoi_thoai_phong_thu('cv_v_pt')})) "
        f"OR ({b}.order_id IS NOT NULL AND EXISTS ("
        f"SELECT 1 FROM orders o_v_pt "
        f"WHERE o_v_pt.id = {b}.order_id "
        f"AND {sql_la_don_phong_thu('o_v_pt')})) "
        f"OR ({b}.contact_id IS NOT NULL AND EXISTS ("
        f"SELECT 1 FROM contacts ct_v_pt "
        f"WHERE ct_v_pt.id = {b}.contact_id "
        f"AND {sql_la_khach_phong_thu('ct_v_pt')})))"
    )


def sql_khong_phai_cong_viec_phong_thu(bi_danh: str = "cong_viec") -> str:
    return f"NOT {sql_la_cong_viec_phong_thu(bi_danh)}"
