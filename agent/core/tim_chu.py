"""
So khớp chữ tiếng Việt cho mọi ô tìm: không dấu, không hoa thường.

VÌ SAO GOM VỀ MỘT CHỖ
---------------------
Mỗi màn từng tự viết câu tìm của mình. Hộp thư bỏ dấu ở cả hai phía, còn
khách hàng, đơn, công việc, kho và nhật ký nhân sự thì không: gõ "nguyen" ra
danh sách RỖNG. Nó không báo lỗi, nên nhân viên kết luận "khách này chưa từng
mua" và tạo thêm một hồ sơ trùng. Canh: tests/integration/platform/test_tim_khong_dau.py
"""
from __future__ import annotations

import unicodedata


def bo_dau(s: str | None) -> str:
    """
    Bỏ dấu và hạ chữ thường, cùng cách `public.bo_dau` + `lower` trong CSDL.

    `đ` phải đổi riêng vì NFD không tách nó. Từng thiếu bước này ở một bản
    chép: bảng có dòng "Đà Nẵng", khách gõ "ship ve da nang", hai bên lệch
    nhau và agent nói chưa có thông tin cho một dòng CÓ thật.
    """
    s = unicodedata.normalize("NFD", str(s or "").lower()).replace("đ", "d")
    return "".join(c for c in s if unicodedata.category(c) != "Mn")


def mau_tim(q: str) -> str:
    """
    Chuỗi tìm cho `LIKE`, đã thoát ký tự đại diện.

    Không thoát thì gõ "%" là khớp MỌI dòng, và gõ "_" là khớp mọi ký tự —
    người trực tưởng tìm được, thật ra là đang xem cả danh sách.
    """
    return q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def sql_chua(bieu_thuc: str, tham_so: str) -> str:
    """
    Mệnh đề "`bieu_thuc` có chứa `tham_so`". Tham số phải qua `mau_tim` trước.

    `bieu_thuc` là SQL do MÃ viết; chữ người dùng gõ chỉ được đi qua `tham_so`.
    """
    return (f"lower(public.bo_dau(coalesce({bieu_thuc}, ''))) "
            f"LIKE '%' || lower(public.bo_dau({tham_so}::text)) || '%'")
