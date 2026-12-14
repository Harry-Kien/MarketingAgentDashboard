"""
Vòng nền của media: tải tệp đang chờ, rồi dọn tệp quá hạn mỗi ngày.

Đứng trên cả `media` (tải) lẫn `media_don` (dọn) — hai module ấy không cần
biết nhau có một vòng lặp chung.
"""
from __future__ import annotations

import asyncio

from agent import db
from agent.omnichannel.media import media_don
from agent.omnichannel.media.media import WORKER, _den_luot_don, tai_mot_luot


async def media_loop(*, worker_id: str, moi_giay: float = 10.0, log_error=None) -> None:
    """
    Vòng nền: tải media đang chờ mỗi `moi_giay`; dọn theo thời hạn mỗi ngày.

    Hỏi "đến lượt dọn chưa" từ BẢNG `media_lan_don`, không từ đồng hồ tiến
    trình: người canh dựng lại app vài lần một ngày, đếm từ lúc khởi động
    thì lượt dọn có thể không bao giờ tới.
    """
    lan = 0
    while True:
        try:
            await tai_mot_luot()
            if lan % 60 == 30 and await _den_luot_don():     # ~5 phút sau khi lên, rồi mỗi 10 phút hỏi lại
                await media_don.don(nguon="tu_dong")
            await db.execute(
                "INSERT INTO worker_heartbeats (worker_name, worker_id, last_seen_at, detail) "
                "VALUES ($2, $1, now(), '{}') ON CONFLICT (worker_name) DO UPDATE "
                "SET worker_id = excluded.worker_id, last_seen_at = excluded.last_seen_at",
                worker_id, WORKER)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 — vòng nền phải tự hồi phục
            if log_error is not None:
                await log_error(f"{type(exc).__name__}: {exc}"[:500])
        lan += 1
        await asyncio.sleep(moi_giay)
