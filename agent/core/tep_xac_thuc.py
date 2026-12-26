"""
Tệp xác thực quyền sở hữu tên miền — MỘT chỗ kiểm cho mọi tiến trình phục vụ nó.

Zalo (và Meta, Google) xác thực tên miền bằng cách tải một tệp đặt ở GỐC tên
miền. Hai tiến trình phải trả tệp ấy: app cửa hàng
(`agent/api/integrations/xac_thuc_domain.py`) cho tên miền cửa hàng, và cổng
nền tảng (`agent/api/cong_nen_tang.py`) cho tên miền của cổng.

VÌ SAO NẰM Ở ĐÂY

Đường này phơi ra Internet KHÔNG CẦN ĐĂNG NHẬP — bắt buộc, vì nền tảng tải tệp
khi chưa có phiên nào. Mỗi tiến trình tự viết phép kiểm tên là hai phép kiểm
lệch nhau dần, và cái lỏng hơn quyết định. Mô-đun thuần (không cấu hình, không
HTTP) vì cổng cố ý không nạp `agent.config`: nó chạy không có `.env` cửa hàng nào.

CÁC CHỐT, THEO THỨ TỰ

  · `..` và gạch chéo bị chặn TRƯỚC khi regex chạy, trước khi chạm đĩa
  · tên phải khớp một danh sách ĐÓNG các mẫu đã biết
  · tệp phải nằm THẲNG trong thư mục — không thư mục con, không liên kết ra ngoài
  · đọc có trần kích thước

Thiếu chốt nào thì đây là một lỗ đọc tệp tuỳ ý, phơi công khai.
"""
from __future__ import annotations

import re
from pathlib import Path

# Danh sách ĐÓNG — thêm nền tảng là phải sửa mã và viết test, đúng như ý đồ.
#
# Mở rộng thành "mọi tệp .html" là biến thư mục này thành nơi phục vụ tệp tuỳ ý
# ở gốc tên miền, không đăng nhập. Ai ghi được vào thư mục là đăng được một
# trang mang tên miền của cửa hàng.
_ZALO = r"zalo_verifier[A-Za-z0-9_-]{4,64}\.html"
_GOOGLE = r"google[0-9a-f]{16}\.html"                 # Google Search Console
_TXT = r"[A-Za-z0-9_-]{1,64}\.txt"                    # Meta / xác thực dạng txt


def _dong(*cac_mau: str) -> re.Pattern[str]:
    # `\Z` chứ không `$`: `$` còn khớp ngay trước dấu xuống dòng cuối chuỗi.
    return re.compile(r"\A(?:" + "|".join(cac_mau) + r")\Z")


MAU_CUA_HANG = _dong(_ZALO, _GOOGLE, _TXT)
# Cổng chỉ cần Zalo (Meta không đòi tệp cho webhook). Hẹp hơn hẳn có chủ ý: tên
# miền của cổng là nơi mã cấp quyền OAuth của MỌI cửa hàng đi qua, và mẫu `.txt`
# nhận gần như mọi tên tệp văn bản.
MAU_CONG = _dong(_ZALO)

TEN_DAI_NHAT = 128


class TepQuaLon(Exception):
    """Tệp vượt trần kích thước — không phải tệp xác thực."""


def ten_hop_le(ten: str, mau: re.Pattern[str]) -> bool:
    """
    Tên có phải tệp xác thực hợp lệ theo `mau` không.

    Tách riêng để test được mà không cần dựng request, và để mọi chốt nằm ở
    MỘT chỗ — hai chỗ kiểm thì cái lỏng hơn quyết định.
    """
    if not ten or len(ten) > TEN_DAI_NHAT:
        return False
    # Chặn TRƯỚC khi regex chạy: `..` và gạch chéo không bao giờ hợp lệ, và
    # dựa vào regex một mình là dựa vào việc mình viết regex không sót.
    if "/" in ten or "\\" in ten or ".." in ten:
        return False
    return bool(mau.match(ten))


def tim_tep(thu_muc: Path, ten: str, mau: re.Pattern[str]) -> Path | None:
    """Đường dẫn thật của tệp xác thực, hoặc None khi không được phép trả nó."""
    if not ten_hop_le(ten, mau):
        return None
    # `resolve()` rồi đối chiếu cha: chốt cuối chống đường dẫn vượt thư mục
    # (kể cả liên kết tượng trưng trỏ ra ngoài), phòng khi các chốt trên có kẽ
    # hở nào chưa nghĩ ra.
    try:
        that = (thu_muc / ten).resolve()
        if that.parent != thu_muc.resolve() or not that.is_file():
            return None
    except OSError:
        return None
    return that


def doc_co_gioi_han(tep: Path, toi_da_byte: int) -> bytes:
    """
    Đọc tệp, ném `TepQuaLon` nếu nó dài hơn `toi_da_byte`.

    Đọc tối đa trần + 1 byte rồi mới xét, thay vì `stat` trước: giữa `stat` và
    `read` tệp có thể đã đổi, và đường không đăng nhập không phải chỗ nạp cả
    một tệp to vào bộ nhớ theo yêu cầu của người lạ.
    """
    with tep.open("rb") as f:
        than = f.read(toi_da_byte + 1)
    if len(than) > toi_da_byte:
        raise TepQuaLon(tep.name)
    return than
