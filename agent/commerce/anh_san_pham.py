"""
Ảnh sản phẩm: tìm tệp và quyết ảnh nào được gửi cho khách.

Nằm ở miền bán hàng, không ở bộ công cụ của AI: trang Sức khoẻ cũng đếm ảnh
bằng ĐÚNG hàm mà công cụ gửi ảnh dùng để chọn, và nó không được phải nhập cả
bộ công cụ AI chỉ để đếm tệp.
"""
from __future__ import annotations

import json
import pathlib

from agent.config import ROOT


ANH_DIR = ROOT / "data" / "products"


def _nguon_anh(ma: str) -> str:
    """
    Nguồn gốc ảnh theo `manifest.json`: `chup`, `sinh`, hay khác.

    Thiếu manifest hoặc manifest hỏng thì trả `""` — coi như KHÔNG BIẾT, và
    không biết thì không gửi. Đường lui im lặng ở đây là đường lui gửi cho
    khách một tấm ảnh không ai biết nó là gì.
    """
    p = ANH_DIR / ma / "manifest.json"
    if not p.is_file():
        return ""
    try:
        return str(json.loads(p.read_text(encoding="utf-8")).get("nguon") or "")
    except (ValueError, OSError):
        return ""


def _duoc_gui_anh(nguon: str, du_lieu_mau: bool) -> tuple[bool, str]:
    """
    Ảnh nguồn này có được gửi cho khách không.

    VÌ SAO CẦN CHỐT NÀY
    -------------------
    Trong `data/products/` từng có một thư mục chứa không phải ảnh sản
    phẩm mà là BANNER QUẢNG CÁO: huy hiệu GMP / FDA / ISO, dòng "đạt chuẩn
    xuất khẩu Hoa Kỳ" và "đảm bảo thành phần tuyệt đối an toàn".

    `gui_anh_san_pham` gửi thẳng tệp trong thư mục cho khách, nên gửi tấm
    đó đi là phát ngôn quảng cáo có huy hiệu chứng nhận — thứ NĐ 181/2013
    và TT 06/2011 siết.

    Sáu lớp lưới trong `agent/ai_agent/agent.py` KHÔNG bắt được: cả sáu đều soi
    CHỮ agent viết ra. Đây là tuyên bố nằm trong ẢNH. Nên chốt phải đặt ở
    đúng chỗ ảnh đi ra.

    VÌ SAO ẢNH `sinh` PHỤ THUỘC `du_lieu_mau`, KHÔNG CẤM THẲNG
    ----------------------------------------------------------
    Ảnh `sinh` là ảnh model vẽ cho bộ dữ liệu mẫu (bộ sinh ảnh đã gỡ cùng
    tính năng video ngày 19.11.2026, ảnh cũ vẫn còn trong kho). Dùng cho
    bản nháp thì được, nhưng khi bán hàng thật, ảnh chụp sản phẩm thật
    phải thay vào — khách nhận hàng khác với hình đã xem là chuyện không
    sửa được bằng lời xin lỗi.

    Dùng lại chính cờ `du_lieu_mau` mà `scripts/maintenance/san_sang.py` dùng thay vì
    thêm một biến cấu hình mới: khi danh mục còn là dữ liệu mẫu thì đây là
    bản demo, ảnh sinh gửi được; ngày cửa hàng thay bằng hàng thật, ảnh
    sinh TỰ ĐỘNG ngừng đi ra. Không ai phải nhớ bật chốt.
    """
    if nguon == "chup":
        return True, ""
    if nguon == "sinh":
        if du_lieu_mau:
            return True, ""
        return False, (
            "Ảnh này do model sinh, không phải ảnh chụp sản phẩm thật, mà "
            "danh mục đã là hàng thật. Khách nhận hàng khác hình đã xem là "
            "chuyện không sửa được. Mô tả bằng lời thay vì gửi ảnh."
        )
    if not nguon:
        return False, (
            "Không biết ảnh này từ đâu ra (thiếu manifest hoặc manifest "
            "hỏng). Không gửi thứ mình không biết là gì. Mô tả bằng lời."
        )
    return False, (
        f"Ảnh này được đánh dấu nguồn {nguon!r}, không phải ảnh chụp sản "
        "phẩm. Có thể là ảnh quảng cáo hoặc chưa có ảnh. Mô tả bằng lời."
    )


def _anh_san_pham(ma: str) -> pathlib.Path | None:
    """
    Ảnh đầu tiên của một mã sản phẩm, hoặc None.

    Chỉ trả ĐƯỜNG DẪN. Việc ảnh có được phép gửi hay không do
    `_duoc_gui_anh` quyết, để chỗ này không phải biết về danh mục.
    """
    thu_muc = ANH_DIR / ma
    if not thu_muc.is_dir():
        return None
    for ten in sorted(thu_muc.glob("img_*.jpg")):
        if ten.is_file() and ten.stat().st_size > 0:
            return ten
    return None
