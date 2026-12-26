"""
Nhật ký thưa: cùng một việc lặp lại thì ghi MỘT dòng mỗi khoảng, kèm số lần đã gộp.

Cổng phải để lại dấu vết mỗi khi từ chối (chữ ký sai, khoá sai, mất sổ) —
không có thì "mọi webhook đang bị 401" trông y hệt "không ai nhắn". Nhưng
những đường ấy không cần đăng nhập: mỗi yêu cầu một dòng là ai quét cổng cũng
làm đầy đĩa của máy giữ webhook của mọi cửa hàng.

Con số ĐÚNG nằm ở bộ đếm (`/trang-thai`). Nhật ký chỉ cần nói CÓ chuyện, từ
lúc nào, và còn tiếp diễn không.

Khoá gộp do người gọi chọn và PHẢI nằm trong một tập hữu hạn (loại việc, mã
cửa hàng CÓ trong sổ). Khoá lấy từ thứ người lạ gõ vào là mỗi giá trị lạ một
dòng — và một mục trong bộ nhớ — tức là không còn thưa nữa.
"""
from __future__ import annotations

import logging
import time
from collections.abc import Callable, Hashable

KHOANG_GIAY = 60.0


class NhatKyThua:
    def __init__(self, logger: logging.Logger, *, khoang_giay: float = KHOANG_GIAY,
                 dong_ho: Callable[[], float] = time.monotonic) -> None:
        self._logger = logger
        self._khoang = khoang_giay
        self._dong_ho = dong_ho
        # khoá -> (lúc ghi dòng gần nhất, số lần đã nuốt từ dòng ấy)
        self._da_ghi: dict[Hashable, tuple[float, int]] = {}

    def ghi(self, muc: int, khoa: Hashable, thong_diep: str, *tham_so: object) -> None:
        luc_nay = self._dong_ho()
        cu = self._da_ghi.get(khoa)
        if cu is not None and luc_nay - cu[0] < self._khoang:
            self._da_ghi[khoa] = (cu[0], cu[1] + 1)
            return
        self._da_ghi[khoa] = (luc_nay, 0)
        if cu is not None and cu[1]:
            # Gộp mà không nói đã gộp thì một dòng trông như một lần.
            thong_diep += " (và %d lần nữa từ dòng trước, không ghi riêng)"
            tham_so = (*tham_so, cu[1])
        self._logger.log(muc, thong_diep, *tham_so)

    def quen(self, khoa: Hashable) -> None:
        """Việc đã hết: lần tái diễn sau phải được ghi NGAY, không chờ hết khoảng."""
        self._da_ghi.pop(khoa, None)
