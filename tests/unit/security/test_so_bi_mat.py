"""
So bí mật phải TRẢ LỜI ĐƯỢC với mọi đầu vào, không ném lỗi.

`compare_digest` trên chuỗi NÉM `TypeError` khi gặp ký tự ngoài ASCII, mà
header HTTP giải mã latin-1 nên một byte 0xE9 là đủ. Người chưa xác thực gửi
nó thì nhận 500 thay vì 401: hãng gửi lại mãi, và nhật ký đầy lỗi giả che mất
lỗi thật. Bảy chỗ cùng kiểu này (26.12.2026).
"""
from __future__ import annotations

import ast
import time
from pathlib import Path
from uuid import uuid4

import pytest

GOC = Path(__file__).resolve().parents[3]
LA = "é\udc80١"      # latin-1, surrogate lẻ, chữ số Ả Rập


def test_ham_chung():
    from agent.security.so_bi_mat import bang_nhau
    assert bang_nhau("abc", "abc") and not bang_nhau("abc", "abd")
    assert bang_nhau("mật-khẩu", "mật-khẩu")
    assert not bang_nhau("abc", LA)


def test_ham_chung_khong_thoat_som():
    """So thường dừng ở ký tự sai đầu tiên: đo thời gian là dò được bí mật."""
    import inspect

    from agent.security.so_bi_mat import bang_nhau
    assert "hmac.compare_digest(" in inspect.getsource(bang_nhau)


def test_chu_ky_webchat():
    from agent.api.integrations import webchat as w
    tk, k = uuid4(), uuid4()
    ve = w.issue_widget_token(secret="s", account_id=tk, visitor_id=k, origin="https://a.vn")
    with pytest.raises(ValueError):
        w.verify_widget_token(ve + LA, secret="s", account_id=tk, origin="https://a.vn")
    assert w.visitor_hop_le(secret="s", account_id=tk, visitor_id=k, chu_ky=LA) is False


def test_chu_ky_zalo_ca_nhan():
    from agent.api.integrations import zalo_personal_webhook as z
    ham = next(getattr(z, n) for n in dir(z) if n.startswith("verify"))
    dau = {"x-sidecar-timestamp": str(int(time.time())), "x-sidecar-nonce": "n",
           "x-sidecar-signature": LA}
    assert ham("s", "/duong", b"{}", dau, {}) is False


def test_chu_ky_meta():
    from agent.channels import messenger
    assert messenger.kiem_chu_ky(b"{}", LA, "bi-mat") is False


def test_bi_mat_van_chuyen(monkeypatch):
    from agent.shipping import service
    monkeypatch.setattr(service.settings, "shipping_webhook_secret", "bi-mat")
    assert service.kiem_bi_mat_webhook({}, LA)[0] is False


def test_ma_hai_buoc_bang_chu_so_nuoc_khac():
    from agent.security import hai_buoc
    assert hai_buoc._buoc_khop("JBSWY3DPEHPK3PXP", "١٢٣٤٥٦") is None


def test_webhook_chung_tra_401(monkeypatch):
    from fastapi.testclient import TestClient

    from agent import main
    monkeypatch.setattr(main.settings, "webhook_secret", "bi-mat")
    r = TestClient(main.app, raise_server_exceptions=False).post(
        "/webhook/zalo", content=b"{}", params={"token": "é"})
    assert r.status_code == 401


def test_khong_cho_nao_goi_thang_compare_digest_tren_chuoi():
    """Chỗ mới gọi thẳng thì phải đưa BYTE, hoặc dùng `bang_nhau`."""
    sai = []
    for tep in (GOC / "agent").rglob("*.py"):
        for n in ast.walk(ast.parse(tep.read_text(encoding="utf-8"))):
            if isinstance(n, ast.Call) and getattr(n.func, "attr", "") == "compare_digest" \
                    and not all(".encode(" in ast.unparse(a) for a in n.args):
                sai.append(f"{tep.relative_to(GOC).as_posix()}:{n.lineno}")
    assert sai == []
