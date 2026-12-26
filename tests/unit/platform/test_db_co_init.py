"""
Container Postgres phải chạy với `init: true`.

VÌ SAO
------
Thiếu nó thì postgres là tiến trình số 1, và mọi tiến trình mồ côi trong
container được giao cho nó dọn. Một `pg_isready` của healthcheck bị bỏ rơi
lúc máy tải nặng thoát với mã 2 là đủ để postgres tưởng tiến trình con của
mình chết bất thường, rồi ngắt mọi kết nối và khởi động lại.

Đo được 25.12.2026: hai lần trong năm phút, mỗi lần 2–3 phút. Dòng cấu hình
này trông vô thưởng vô phạt nên rất dễ bị gỡ trong một lần dọn dẹp.
"""
from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]


def test_postgres_chay_voi_init():
    compose = (ROOT / "docker-compose.yml").read_text(encoding="utf-8")
    khoi = re.search(r"(?ms)^  db:\n(.*?)(?=^  \S|^\S|\Z)", compose)
    assert khoi, "không thấy dịch vụ db trong docker-compose.yml"
    assert re.search(r"(?m)^    init: true\s*$", khoi.group(1)), (
        "dịch vụ db thiếu `init: true` — tiến trình mồ côi của healthcheck "
        "sẽ làm Postgres tự khởi động lại"
    )
