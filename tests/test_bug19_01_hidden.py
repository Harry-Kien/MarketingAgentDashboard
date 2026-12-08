"""
Regression BUG-19-01: thuộc tính hidden phải thắng display component.

Các ca về nút "Xem thêm" của chuông và luật `[hidden]` toàn cục đã gom vào
`test_thong_bao_noi_bo.py`. Ở đây chỉ còn ca canh việc VÁ LẠI từng component.
"""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_khong_va_hidden_rieng_tung_component():
    """
    Luật `[hidden] { display: none !important }` toàn cục đã thắng mọi
    `display` của component. Một luật `.x[hidden] { display: none }` riêng là
    bản vá thừa — 13 cái như vậy đã được dọn 06.12.2026; đừng thêm lại.
    """
    css = (ROOT / "dashboard" / "app.css").read_text(encoding="utf-8")
    thua = [m.group(1).strip() for m in re.finditer(
        r"(?m)^([^\n{}/]*\[hidden\][^\n{]*(?:,\n[^\n{]*)*)\{([^}]*)\}", css)
        if m.group(1).strip() != "[hidden]"
        and " ".join(m.group(2).split()) in ("display: none;", "display: none !important;")]
    assert not thua, f"luật [hidden] riêng thừa: {thua}"
