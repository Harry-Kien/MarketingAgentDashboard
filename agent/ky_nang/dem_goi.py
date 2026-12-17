"""
Đếm lượt gọi công cụ 7 ngày qua, cho bảng kỹ năng, bảng gói và bảng MCP.
"""
from __future__ import annotations

import logging

from agent import db

_log = logging.getLogger("agent.ky_nang.goi")


async def dem_goi_7_ngay() -> dict[str, dict]:
    """
    Số lần gọi và số lỗi mỗi công cụ trong 7 ngày, trừ lượt phòng thử.

    `events.detail` là JSONB ghi qua codec (db.log_event), nên bool thành
    JSON true/false và `detail->>'ok'` là chuỗi 'true'/'false'.

    `GROUP BY 1` CHỈ theo tên công cụ — không theo "goi" nữa. Một công cụ
    đổi gói giữa tuần (cài lại dưới gói khác) từng ra HAI dòng cùng tên với
    "goi" khác nhau; dict trả về ở cuối hàm giữ key là "ten" nên dòng sau
    âm thầm ĐÈ dòng trước, số liệu của dòng bị đè biến mất không báo gì.
    `max(detail->>'goi')` lấy gói gần nhất trong 7 ngày cho dòng gộp đó.
    """
    rows = await db.fetch(
        """
        SELECT detail->>'ten' AS ten, max(detail->>'goi') AS goi,
               count(*) AS so_lan,
               count(*) FILTER (WHERE (detail->>'ok') = 'false') AS so_loi
        FROM events
        WHERE kind = 'cong_cu.goi' AND created_at > now() - interval '7 days'
          AND coalesce(detail->>'thu_nghiem', 'false') <> 'true'
        GROUP BY 1
        """
    )
    return {r["ten"]: {"so_lan": int(r["so_lan"]), "so_loi": int(r["so_loi"]), "goi": r["goi"]} for r in rows}


async def dem_an_toan() -> dict[str, dict]:
    """
    `dem_goi_7_ngay()` nhưng số đo hỏng không làm chết bảng — trả {} và NÓI ra.

    Tách thành hàm riêng để một màn hình dùng chung MỘT kết quả đếm cho cả
    bảng kỹ năng lẫn bảng gói: mỗi lời gọi công cụ thêm một dòng `events`, và
    dashboard làm mới 6 giây một lần — quét hai lần cho cùng một màn hình là
    nhân đôi công việc nặng nhất của trang này.
    """
    try:
        return await dem_goi_7_ngay()
    except Exception as exc:  # noqa: BLE001 — số đo hỏng không được làm chết bảng gói
        _log.warning("không đếm được lượt gọi 7 ngày của gói: %s", exc)
        return {}
