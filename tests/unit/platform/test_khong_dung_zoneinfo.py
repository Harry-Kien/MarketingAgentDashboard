"""
Mã chạy trên máy chủ KHÔNG dùng `zoneinfo.ZoneInfo(...)`.

Máy chủ production là Windows: không có cơ sở dữ liệu múi giờ IANA, và venv
không cài `tzdata`. `ZoneInfo("Asia/Ho_Chi_Minh")` khi ấy ném
`ZoneInfoNotFoundError` — ở `agent/erp/thuong_mai_v2.py` nó chạy ngay lúc
import, tức cả mô-đun ERP không nạp được. Bắt gặp khi gộp nhánh 06.12.2026:
bốn chỗ như vậy, test chạy trên máy có `tzdata` thì vẫn xanh.

Việt Nam UTC+7 cố định, không giờ mùa hè: dùng `lich_lam_viec.VN` /
`lich_lam_viec.gio_vn()`. Lý do đầy đủ ở đầu `agent/operations/gio_lam_viec.py`.
"""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
MAU = re.compile(r"\bZoneInfo\(")


def test_khong_goi_zoneinfo_trong_agent():
    vi_pham = []
    for f in sorted((ROOT / "agent").rglob("*.py")):
        for i, dong in enumerate(f.read_text(encoding="utf-8").splitlines(), 1):
            ma = dong.split("#", 1)[0]
            if MAU.search(ma) and "`" not in ma:
                vi_pham.append(f"{f.relative_to(ROOT)}:{i}: {dong.strip()}")
    assert not vi_pham, "Dùng lich_lam_viec.VN / gio_vn() thay ZoneInfo:\n" + "\n".join(vi_pham)


def test_mau_bat_duoc():
    assert MAU.search('MUI_GIO_VN = ZoneInfo("Asia/Ho_Chi_Minh")')
    assert not MAU.search("MUI_GIO_VN = timezone(timedelta(hours=7))")
