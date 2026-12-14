"""
Đóng gói JavaScript theo `dashboard/nguon.json` -> `dashboard/app.js`.

    python -m scripts.development.dong_goi_dashboard          ghi lại app.js
    python -m scripts.development.dong_goi_dashboard --kiem   chỉ kiểm, mã thoát 1 nếu app.js đã cũ

VÌ SAO NỐI TỆP, KHÔNG DÙNG ES MODULE HAY BUNDLER
------------------------------------------------
`app.js` từng là MỘT tệp 7.100 dòng — không ai đọc hết được, và mỗi lần sửa
là mở một tệp 340 KB. Nay mã nằm ở `dashboard/src/`, mỗi tệp một miền màn
hình (hội thoại, khách hàng, kỹ năng...), vài trăm dòng.

Trình duyệt vẫn tải đúng MỘT `app.js`, và đó là các tệp trong `src/` nối lại
NGUYÊN VĂN theo thứ tự trong `nguon.json`. Chọn cách này thay vì
`<script type="module">` vì:

  · ES module đổi ngữ nghĩa: hàm không còn là biến toàn cục, mà
    `index.html` gọi chúng thẳng qua `onclick="..."` ở hàng trăm chỗ.
    Đổi sang module là sửa cả hai phía cùng lúc, và chỗ nào sót thì nút
    bấm chết im lặng.
  · Nhiều thẻ `<script>` rời: hàm khai báo ở tệp sau không dùng được trong
    mã CHẠY NGAY của tệp trước (hoisting chỉ trong một tệp) — lỗi chỉ lộ
    ra lúc chạy, trên trình duyệt.
  · Bundler (esbuild, webpack) là một chuỗi công cụ Node chỉ để làm đúng
    việc nối chuỗi này.

Nối nguyên văn thì byte trình duyệt nhận KHÔNG ĐỔI — tách tệp không thể làm
hỏng gì lúc chạy. `tests/unit/dashboard/test_dong_goi_dashboard.py` đỏ khi `app.js` lệch
với `src/` — cùng khuôn với tài liệu sinh ra (`sinh_so_do --ghi`).
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

GOC = Path(__file__).resolve().parents[2]
SRC = GOC / "dashboard" / "src"
MANIFEST = GOC / "dashboard" / "nguon.json"
DICH = GOC / "dashboard" / "app.js"

DAU_TEP = (
    "/* TỆP SINH RA — ĐỪNG SỬA TAY. Mã nguồn ở dashboard/src/; thứ tự: dashboard/nguon.json.\n"
    "   chạy: python -m scripts.dong_goi_dashboard */\n"
)


def cac_tep() -> list[Path]:
    try:
        ten = json.loads(MANIFEST.read_text(encoding="utf-8"))
    except (OSError, ValueError) as loi:
        raise SystemExit(f"Không đọc được danh sách nguồn {MANIFEST}: {loi}") from loi
    if not isinstance(ten, list) or not ten or not all(isinstance(t, str) for t in ten):
        raise SystemExit("Danh sách nguồn phải là mảng không rỗng chứa đường dẫn JavaScript")
    if len(ten) != len(set(ten)):
        raise SystemExit("Danh sách nguồn có đường dẫn trùng")
    tep = [SRC / t for t in ten]
    for p in tep:
        if not p.resolve().is_relative_to(SRC.resolve()) or p.suffix != ".js":
            raise SystemExit(f"Đường dẫn nguồn không hợp lệ: {p}")
        if not p.is_file():
            raise SystemExit(f"Thiếu tệp nguồn: {p}")
    # Thêm tệp mà quên khai báo thì tính năng không tới trình duyệt; báo đỏ
    # ngay thay vì đóng gói thành công một bundle thiếu mã.
    da_khai = {p.resolve() for p in tep}
    chua_khai = sorted(p for p in SRC.rglob("*.js") if p.resolve() not in da_khai)
    if chua_khai:
        raise SystemExit(f"Tệp chưa khai trong dashboard/nguon.json: {chua_khai}")
    if len(da_khai) != len(tep):
        raise SystemExit("Danh sách nguồn trỏ nhiều lần tới cùng một tệp")
    return tep


def dong_goi() -> str:
    return DAU_TEP + "".join(p.read_text(encoding="utf-8") for p in cac_tep())


def main(argv: list[str]) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    moi = dong_goi()
    cu = DICH.read_text(encoding="utf-8") if DICH.exists() else ""
    if "--kiem" in argv:
        if moi != cu:
            print("dashboard/app.js ĐÃ CŨ so với dashboard/src/ — chạy: "
                  "python -m scripts.development.dong_goi_dashboard")
            return 1
        print(f"dashboard/app.js khớp {len(cac_tep())} tệp nguồn")
        return 0
    DICH.write_text(moi, encoding="utf-8", newline="\n")
    print(f"Đã ghi dashboard/app.js từ {len(cac_tep())} tệp ({len(moi)} ký tự)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
