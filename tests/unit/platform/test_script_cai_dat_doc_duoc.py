"""`scripts/cai_dat.ps1` phải đọc được trên Windows PowerShell 5.1.

Đo được 29.12.2026: tệp lưu UTF-8 KHÔNG BOM. PowerShell 5.1 — bản có sẵn trên
mọi máy Windows, tức đúng máy mà script «cài từ đầu trên một máy trống» phục
vụ — đọc tệp không BOM theo bảng mã ANSI. Chữ tiếng Việt trong chuỗi vỡ thành
byte mang dấu nháy lạc, và bộ phân tích dừng với bốn lỗi cú pháp trước khi
chạy được dòng nào. PowerShell 7 đọc UTF-8 mặc định nên người viết không thấy.

CI chạy Linux, không có PowerShell 5.1 để phân tích thật; phép canh ở đây là
điều kiện ĐỦ đã kiểm tay: có BOM thì 5.1 đọc đúng UTF-8.
"""
from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
BOM = b"\xef\xbb\xbf"


def _co_chuoi_ngoai_ascii(noi_dung: bytes) -> bool:
    """Có dòng MÃ (không phải dòng chú thích) mang byte ngoài ASCII không."""
    for dong in noi_dung.splitlines():
        if dong.lstrip().startswith(b"#"):
            continue
        if any(b > 0x7F for b in dong):
            return True
    return False


def test_script_cai_dat_co_bom():
    noi_dung = (ROOT / "scripts" / "cai_dat.ps1").read_bytes()
    assert _co_chuoi_ngoai_ascii(noi_dung.removeprefix(BOM)), (
        "script không còn chuỗi tiếng Việt — phép canh này hết lý do tồn tại, gỡ nó đi"
    )
    assert noi_dung.startswith(BOM), (
        "scripts/cai_dat.ps1 có chuỗi tiếng Việt nhưng không có BOM: Windows PowerShell 5.1 "
        "sẽ đọc nó theo ANSI và không phân tích được. Lưu lại dạng «UTF-8 with BOM»."
    )


def test_moi_script_powershell_co_chuoi_tieng_viet_deu_co_bom():
    """Script .ps1 nào về sau thêm chuỗi tiếng Việt cũng phải theo cùng quy tắc."""
    thieu = []
    for p in sorted(ROOT.glob("*.ps1")) + sorted((ROOT / "scripts").rglob("*.ps1")):
        noi_dung = p.read_bytes()
        if _co_chuoi_ngoai_ascii(noi_dung.removeprefix(BOM)) and not noi_dung.startswith(BOM):
            thieu.append(p.relative_to(ROOT).as_posix())
    assert not thieu, "script PowerShell có chuỗi ngoài ASCII mà thiếu BOM: " + ", ".join(thieu)
