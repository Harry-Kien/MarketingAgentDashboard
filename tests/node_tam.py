"""Chạy mã JS kiểm thử qua TỆP TẠM thay vì `node -e`.

Vì sao: mã kiểm thử nhúng nguyên một tệp `dashboard/src/**/*.js` (hay cả
`app.js`) vào chuỗi. Windows giới hạn dòng lệnh 32.767 ký tự — tệp JS lớn
dần qua mỗi đợt, tới ngày vượt ngưỡng thì `node -e` nổ WinError 206 dù mã
không sai gì. Linux/CI giới hạn cao hơn nhiều nên lỗi chỉ hiện trên máy dev.
"""
from __future__ import annotations

import os
import subprocess
import tempfile
from typing import Any


def chay_node(node: str, ma: str, *doi_so: str, **kw: Any) -> subprocess.CompletedProcess:
    """Như `subprocess.run([node, "-e", ma, *doi_so], **kw)` nhưng qua tệp tạm.

    `process.argv` KHÔNG giống `node -e`: chạy tệp thì argv[1] là đường dẫn
    tệp, đối số thêm bắt đầu từ argv[2]. Mã đọc argv phải tự chỉnh.
    """
    with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False, encoding="utf-8") as f:
        f.write(ma)
        duong = f.name
    try:
        return subprocess.run([node, duong, *doi_so], **kw)
    finally:
        os.unlink(duong)
