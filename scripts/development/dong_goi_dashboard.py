"""
Đóng gói JavaScript của dashboard thành HAI gói, mỗi gói một danh sách nguồn:

    dashboard/nguon.json          -> dashboard/app.js          (mặc định: kho Postgres)
    dashboard/nguon-erpnext.json  -> dashboard/app-erpnext.js  (cửa hàng dùng ERPNext)

    python -m scripts.development.dong_goi_dashboard          ghi lại cả hai gói
    python -m scripts.development.dong_goi_dashboard --kiem   chỉ kiểm, mã thoát 1 nếu có gói đã cũ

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

VÌ SAO HAI GÓI
--------------
Màn Đơn / Kho có hai bộ mã: bộ kho Postgres (`src/thuong-mai/05*.js`, mặc
định) và bộ ERPNext (`src/thuong-mai-erpnext/`, có thêm màn Vận chuyển). Hai
bộ khai TRÙNG tên hàm toàn cục (`loadOrders`, `loadKho`, `dhState`...) nên
không nối chung vào một tệp được: bộ đứng sau sẽ lặng lẽ đè bộ đứng trước.
Máy chủ chọn gói theo `ERP_LOAI` ở từng yêu cầu (`agent/giao_dien.py`).

Phần CHUNG của hai danh sách phải giống hệt nhau, cùng thứ tự — thêm một tệp
vào gói này mà quên gói kia là một màn hình chết im lặng ở đúng một chế độ.
`kiem_phan_chung()` chặn chuyện ấy ngay lúc đóng gói.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import NamedTuple

GOC = Path(__file__).resolve().parents[2]
SRC = GOC / "dashboard" / "src"
MANIFEST = GOC / "dashboard" / "nguon.json"
DICH = GOC / "dashboard" / "app.js"
MANIFEST_ERPNEXT = GOC / "dashboard" / "nguon-erpnext.json"
DICH_ERPNEXT = GOC / "dashboard" / "app-erpnext.js"

# Tiền tố (tính từ `src/`) của các tệp CHỈ thuộc một gói. Khai theo quy tắc
# chứ không suy ra từ hiệu hai danh sách: suy từ hiệu thì một tệp dùng chung
# bị quên ở một gói sẽ được coi là "tệp riêng của gói kia" và lọt lưới.
RIENG_MAC_DINH = ("thuong-mai/05",)
RIENG_ERPNEXT = ("thuong-mai-erpnext/",)

DAU_TEP = (
    "/* TỆP SINH RA — ĐỪNG SỬA TAY. Mã nguồn ở dashboard/src/; thứ tự: dashboard/nguon.json.\n"
    "   chạy: python -m scripts.development.dong_goi_dashboard */\n"
)
DAU_TEP_ERPNEXT = DAU_TEP.replace("dashboard/nguon.json", "dashboard/nguon-erpnext.json")


class Goi(NamedTuple):
    ten: str
    manifest: Path
    dich: Path
    dau_tep: str
    rieng: tuple[str, ...]            # tiền tố tệp chỉ gói NÀY có
    rieng_goi_khac: tuple[str, ...]   # tiền tố tệp chỉ gói KIA có


def cac_goi() -> list[Goi]:
    """Hai gói phải đóng. Đọc biến mô-đun lúc GỌI, không chốt lúc import —
    test thay `MANIFEST`, `DICH`... bằng tệp tạm và hàm này phải thấy giá trị
    đã thay."""
    return [
        Goi("mặc định", MANIFEST, DICH, DAU_TEP, RIENG_MAC_DINH, RIENG_ERPNEXT),
        Goi("ERPNext", MANIFEST_ERPNEXT, DICH_ERPNEXT, DAU_TEP_ERPNEXT, RIENG_ERPNEXT, RIENG_MAC_DINH),
    ]


def _goi_theo_manifest(manifest: Path | None) -> Goi:
    manifest = MANIFEST if manifest is None else manifest
    for goi in cac_goi():
        if goi.manifest == manifest:
            return goi
    raise SystemExit(f"Không có gói nào dùng danh sách nguồn {manifest}")


def _ten_trong_src(p: Path) -> str:
    return p.resolve().relative_to(SRC.resolve()).as_posix()


def cac_tep(manifest: Path | None = None) -> list[Path]:
    goi = _goi_theo_manifest(manifest)
    manifest, rieng_goi_khac = goi.manifest, goi.rieng_goi_khac
    try:
        ten = json.loads(manifest.read_text(encoding="utf-8"))
    except (OSError, ValueError) as loi:
        raise SystemExit(f"Không đọc được danh sách nguồn {manifest}: {loi}") from loi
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
    # ngay thay vì đóng gói thành công một bundle thiếu mã. Tệp riêng của gói
    # KHÁC thì được phép vắng — và KHÔNG được có mặt: nối cả hai bộ Đơn/Kho
    # vào một gói là bộ sau đè tên hàm của bộ trước, không lỗi nào báo.
    da_khai = {p.resolve() for p in tep}
    lac_goi = sorted(t for t in map(_ten_trong_src, tep) if t.startswith(rieng_goi_khac))
    if lac_goi:
        raise SystemExit(f"Tệp riêng của gói khác nằm trong dashboard/{manifest.name}: {lac_goi}")
    chua_khai = sorted(
        p for p in SRC.rglob("*.js")
        if p.resolve() not in da_khai and not _ten_trong_src(p).startswith(rieng_goi_khac))
    if chua_khai:
        raise SystemExit(f"Tệp chưa khai trong dashboard/{manifest.name}: {chua_khai}")
    if len(da_khai) != len(tep):
        raise SystemExit("Danh sách nguồn trỏ nhiều lần tới cùng một tệp")
    return tep


def dong_goi(manifest: Path | None = None) -> str:
    return _goi_theo_manifest(manifest).dau_tep + "".join(p.read_text(encoding="utf-8") for p in cac_tep(manifest))


def kiem_phan_chung() -> None:
    """Bỏ tệp riêng của từng gói đi thì hai danh sách phải là MỘT, cùng thứ tự."""
    chung = []
    for goi in cac_goi():
        chung.append([t for t in map(_ten_trong_src, cac_tep(goi.manifest))
                      if not t.startswith(goi.rieng)])
    if any(c != chung[0] for c in chung[1:]):
        lech = sorted(set(chung[0]).symmetric_difference(*chung[1:])) or "khác thứ tự"
        raise SystemExit(
            "Phần dùng chung của dashboard/nguon.json và dashboard/nguon-erpnext.json "
            f"lệch nhau: {lech}")


def main(argv: list[str]) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    kiem = "--kiem" in argv
    kiem_phan_chung()
    ma = 0
    for goi in cac_goi():
        manifest, dich = goi.manifest, goi.dich
        moi = dong_goi(manifest)
        ten = f"dashboard/{dich.name}"
        if kiem:
            cu = dich.read_text(encoding="utf-8") if dich.exists() else ""
            if moi != cu:
                print(f"{ten} ĐÃ CŨ so với dashboard/src/ — chạy: "
                      "python -m scripts.development.dong_goi_dashboard")
                ma = 1
            else:
                print(f"{ten} khớp {len(cac_tep(manifest))} tệp nguồn")
            continue
        dich.write_text(moi, encoding="utf-8", newline="\n")
        print(f"Đã ghi {ten} từ {len(cac_tep(manifest))} tệp ({len(moi)} ký tự)")
    return ma


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
