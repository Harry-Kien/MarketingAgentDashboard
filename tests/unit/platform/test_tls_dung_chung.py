"""
Mọi `httpx.AsyncClient` trong `agent/` phải dùng ngữ cảnh TLS chung.

Quên `verify=` thì không có gì hỏng: lời gọi vẫn đúng, chỉ là vòng lặp sự
kiện đứng ~95 ms mỗi lần và cả máy chủ chậm đi mà không ai thấy nguyên nhân.
"""
from __future__ import annotations

import ast
import ssl
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]


def test_moi_client_http_dung_chung_tls():
    thieu, thay = [], 0
    for p in (ROOT / "agent").rglob("*.py"):
        for n in ast.walk(ast.parse(p.read_text(encoding="utf-8"))):
            if (isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
                    and n.func.attr == "AsyncClient"):
                thay += 1
                if not any(k.arg == "verify" for k in n.keywords):
                    thieu.append(f"{p.relative_to(ROOT)}:{n.lineno}")
    assert thay > 20, "bộ dò không còn thấy client nào — nó hỏng, không phải mã sạch"
    assert not thieu, thieu


def test_van_kiem_chung_chi():
    from agent.core.tls import ngu_canh_tls

    assert ngu_canh_tls() is ngu_canh_tls()
    assert ngu_canh_tls().verify_mode == ssl.CERT_REQUIRED
    assert ngu_canh_tls().check_hostname
