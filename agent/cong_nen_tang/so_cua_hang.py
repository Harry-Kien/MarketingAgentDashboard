"""
Sổ cửa hàng của cổng: mã -> tên miền, địa chỉ nội bộ, dấu của khoá.

Sổ là một TỆP do mặt phẳng điều khiển (`scripts.deployment.cua_hang`) sinh,
gắn vào cổng ở chế độ chỉ đọc. Cổng không tự ghi sổ và cửa hàng không tự
khai tên miền của mình: đích chuyển hướng sau đăng nhập mà lấy từ lời cửa
hàng tự khai thì một cửa hàng bị chiếm đưa được mã cấp quyền đi nơi khác.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import logging
import re
from dataclasses import dataclass
from pathlib import Path

from agent.cong_nen_tang.nhat_ky_thua import NhatKyThua

logger = logging.getLogger(__name__)

MA_HOP_LE = re.compile(r"^[a-z0-9]{3,20}$")


@dataclass(frozen=True)
class CuaHang:
    ma: str
    ten_mien: str
    noi_bo: str
    khoa_sha256: str
    # Tạm dừng: vẫn là cửa hàng của dịch vụ (giữ tuyến), nhưng không có
    # container để nhận. Khác hẳn "đã xoá" — cửa hàng đã xoá không còn trong sổ.
    dang_chay: bool = True


class SoCuaHang:
    def __init__(self, tep: Path) -> None:
        self._tep = Path(tep)
        self._dau: tuple[int, int, int] | None = None
        self._ds: dict[str, CuaHang] = {}
        # Sổ được hỏi vài lần cho MỖI webhook. Lỗi đọc mà ghi mỗi lần hỏi một
        # dòng thì chính sự cố mất sổ làm đầy đĩa.
        self._nk = NhatKyThua(logger)
        self._loi: tuple[str, str] | None = None

    def _bao_loi(self, kieu: str, exc: Exception, thong_diep: str) -> None:
        self._loi = (kieu, type(exc).__name__)
        self._nk.ghi(logging.ERROR, self._loi, thong_diep, self._tep, type(exc).__name__)

    def _nap(self) -> dict[str, CuaHang]:
        """
        Đọc lại khi tệp đổi. Thêm cửa hàng là ghi lại tệp, không khởi động
        lại cổng — khởi động lại là vài giây webhook của MỌI cửa hàng rơi.
        """
        try:
            st = self._tep.stat()
            # Cả ctime: `chmod`/`chown` không đổi mtime hay kích thước. Thiếu nó,
            # sổ vừa bị đổi quyền vẫn được báo "đọc được" từ bản nhớ cho tới
            # lần khởi động lại — lúc mọi webhook nhận 503 mà không ai vừa đổi gì.
            dau = (st.st_mtime_ns, st.st_size, st.st_ctime_ns)
            if dau == self._dau:
                return self._ds
            tho_byte = self._tep.read_bytes()
        except OSError as exc:
            # Tệp mất, hoặc CÓ ĐÓ mà không đọc được (sai quyền sau một lần ghi
            # lại, thư mục gắn nhầm): với cổng là một việc — không biết ai là
            # ai. Chỉ bắt lỗi `stat` thì lỗi lúc đọc thành 500 kèm traceback
            # cho từng webhook, trong khi đường 503 "gửi lại sau" đã có sẵn.
            self._bao_loi("mat", exc, "cổng: không đọc được sổ cửa hàng %s (%s) — mọi webhook "
                                      "và lượt khai tuyến bị trả 503 cho tới khi đọc lại được")
            self._dau, self._ds = None, {}
            return self._ds
        try:
            tho = json.loads(tho_byte.decode("utf-8")).get("cua_hang") or {}
            moi = {
                ma: CuaHang(ma=ma, ten_mien=str(c["ten_mien"]), noi_bo=str(c["noi_bo"]).rstrip("/"),
                            khoa_sha256=str(c["khoa_sha256"]),
                            dang_chay=c.get("dang_chay", True) is not False)
                for ma, c in tho.items() if MA_HOP_LE.match(str(ma))
            }
        except (ValueError, KeyError, TypeError, AttributeError) as exc:
            # Tệp đang ghi dở hoặc hỏng: giữ bản đang dùng. Xoá trắng sổ vì một
            # lần đọc lỗi là cắt webhook của mọi cửa hàng cùng lúc.
            self._bao_loi("hong", exc, "cổng: sổ cửa hàng %s hỏng (%s) — giữ bản đang dùng")
            return self._ds
        if self._loi is not None:
            # Quên để lần hỏng SAU được ghi ngay, và nói rõ sự cố đã hết: không
            # có dòng này thì nhật ký chỉ có lúc hỏng, không có lúc lành.
            self._nk.quen(self._loi)
            self._loi = None
            logger.info("cổng: đã đọc lại được sổ cửa hàng %s (%d cửa hàng)", self._tep, len(moi))
        self._dau, self._ds = dau, moi
        return self._ds

    def tim(self, ma: str) -> CuaHang | None:
        return self._nap().get(str(ma or ""))

    def dem(self) -> int:
        return len(self._nap())

    def doc_duoc(self) -> bool:
        """
        Có một bản sổ dùng được không. Chưa từng đọc được, hoặc tệp biến mất,
        thì cổng KHÔNG biết ai là ai — người gọi phải báo nền tảng gửi lại
        chứ không được coi mọi Trang là "không ai nhận".
        """
        self._nap()
        return self._dau is not None

    def xac_thuc(self, ma: str, khoa: str) -> bool:
        ch = self.tim(ma)
        if ch is None or not khoa or not ch.khoa_sha256:
            return False
        return hmac.compare_digest(hashlib.sha256(khoa.encode()).hexdigest().encode(),
                                   ch.khoa_sha256.encode())
