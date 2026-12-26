"""
Bảng tuyến của cổng: (kênh, mã Trang/OA) -> cửa hàng nào nhận, ở đường nào.

SQLite chứ không phải Postgres dùng chung: bảng này chỉ là BẢN CHÉP lời khai
của các cửa hàng. Mỗi cửa hàng khai lại toàn bộ tuyến của mình theo chu kỳ,
nên mất tệp thì vài phút sau bảng tự đầy lại — không cần thêm một role, một
CSDL và một đường sao lưu cho thứ dựng lại được.
"""
from __future__ import annotations

import re
import sqlite3
import threading
from collections.abc import Callable, Collection
from datetime import datetime, timezone
from pathlib import Path

# Kênh nào đi qua cổng, và cổng được phép gõ vào đường nào của cửa hàng. Cửa
# hàng tự khai đường, nên không khoá ở đây thì cổng thành cái cớ để gọi bất kỳ
# đường nội bộ nào của một cửa hàng khác.
DUONG_HOP_LE = {
    "facebook": re.compile(r"^/webhook/native/meta$"),
    "instagram": re.compile(r"^/webhook/native/meta$"),
    "zalo_oa": re.compile(r"^/webhook/native/zalo-oa/[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$"),
}
MA_NGOAI_HOP_LE = re.compile(r"^[A-Za-z0-9_.-]{1,64}$")
TOI_DA_TUYEN = 2000

Tuyen = tuple[str, str, str]          # (kênh, mã ngoài, đường)


def tuyen_hop_le(kenh: str, ma_ngoai: str, duong: str) -> bool:
    mau = DUONG_HOP_LE.get(kenh)
    return bool(mau and mau.match(duong) and MA_NGOAI_HOP_LE.match(ma_ngoai))


class BangTuyen:
    def __init__(self, tep: Path) -> None:
        Path(tep).parent.mkdir(parents=True, exist_ok=True)
        # Một kết nối + một khoá: FastAPI chạy handler đồng bộ ở luồng khác
        # nhau, còn bảng chỉ vài trăm dòng — không đáng một pool.
        self._db = sqlite3.connect(str(tep), check_same_thread=False, isolation_level=None)
        self._khoa = threading.Lock()
        self._db.execute("PRAGMA journal_mode=WAL")
        self._db.execute(
            "CREATE TABLE IF NOT EXISTS tuyen ("
            " kenh TEXT NOT NULL, ma_ngoai TEXT NOT NULL, cua_hang TEXT NOT NULL,"
            " duong TEXT NOT NULL, khai_luc TEXT NOT NULL,"
            " PRIMARY KEY (kenh, ma_ngoai))")

    def khai(self, cua_hang: str, cac_tuyen: list[Tuyen], *,
             da_chung_minh: Collection[tuple[str, str]] = (),
             con_ton_tai: Callable[[str], bool] = lambda ma: True,
             ) -> tuple[list[tuple[str, str]], list[tuple[str, str]]]:
        """
        Ghi TOÀN BỘ tuyến của một cửa hàng. Trả `(xung_dot, can_bang_chung)`:
        tuyến đang thuộc cửa hàng khác, và tuyến chưa có chủ mà chưa chứng minh.

        Khai toàn bộ chứ không thêm/bớt từng cái: lời gọi lặp lại vô hại, và
        cửa hàng gỡ một Trang thì lần khai sau tự nhả tuyến — không có lệnh
        "xoá" nào để quên gọi.

        Tuyến của cửa hàng khác KHÔNG bị ghi đè. Ai khai trước giữ: đổi chủ
        im lặng là tin của khách cửa hàng này chảy sang cửa hàng kia. Ngoại lệ
        duy nhất: chủ cũ không còn tồn tại (`con_ton_tai` trả False — cửa hàng
        đã bị xoá khỏi dịch vụ), nếu không Trang của nó bị khoá vĩnh viễn.

        Tuyến CHƯA thuộc cửa hàng này chỉ được ghi khi nằm trong `da_chung_minh`
        (người gọi đã hỏi nền tảng). Phép xét ấy nằm TRONG giao dịch ghi: xét
        ở ngoài rồi mới ghi là để hở khoảng giữa — chủ cũ nhả tuyến đúng lúc đó
        thì tuyến vào tay kẻ chưa chứng minh gì.
        """
        luc = datetime.now(timezone.utc).isoformat(timespec="seconds")
        xung_dot: list[tuple[str, str]] = []
        can_bang_chung: list[tuple[str, str]] = []
        with self._khoa:
            self._db.execute("BEGIN IMMEDIATE")
            try:
                giu: set[tuple[str, str]] = set()
                for kenh, ma_ngoai, duong in cac_tuyen:
                    chu = self._db.execute(
                        "SELECT cua_hang FROM tuyen WHERE kenh = ? AND ma_ngoai = ?",
                        (kenh, ma_ngoai)).fetchone()
                    if chu and chu[0] != cua_hang and con_ton_tai(chu[0]):
                        xung_dot.append((kenh, ma_ngoai))
                        continue
                    if (not chu or chu[0] != cua_hang) and (kenh, ma_ngoai) not in da_chung_minh:
                        can_bang_chung.append((kenh, ma_ngoai))
                        continue
                    self._db.execute(
                        "INSERT INTO tuyen (kenh, ma_ngoai, cua_hang, duong, khai_luc)"
                        " VALUES (?, ?, ?, ?, ?)"
                        " ON CONFLICT (kenh, ma_ngoai) DO UPDATE SET cua_hang = excluded.cua_hang,"
                        " duong = excluded.duong, khai_luc = excluded.khai_luc",
                        (kenh, ma_ngoai, cua_hang, duong, luc))
                    giu.add((kenh, ma_ngoai))
                for kenh, ma_ngoai in self._db.execute(
                        "SELECT kenh, ma_ngoai FROM tuyen WHERE cua_hang = ?", (cua_hang,)).fetchall():
                    if (kenh, ma_ngoai) not in giu:
                        self._db.execute("DELETE FROM tuyen WHERE kenh = ? AND ma_ngoai = ?",
                                         (kenh, ma_ngoai))
                self._db.execute("COMMIT")
            except BaseException:
                self._db.execute("ROLLBACK")
                raise
        return xung_dot, can_bang_chung

    def tim(self, kenh: str, ma_ngoai: str) -> tuple[str, str] | None:
        with self._khoa:
            dong = self._db.execute(
                "SELECT cua_hang, duong FROM tuyen WHERE kenh = ? AND ma_ngoai = ?",
                (kenh, ma_ngoai)).fetchone()
        return (dong[0], dong[1]) if dong else None

    def dem(self) -> int:
        with self._khoa:
            return int(self._db.execute("SELECT count(*) FROM tuyen").fetchone()[0])
