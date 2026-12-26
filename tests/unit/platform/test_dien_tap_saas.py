"""Diễn tập SaaS: CI phải chạy nó, và nó không được đụng máy đang có cửa hàng."""
from __future__ import annotations

from pathlib import Path

from scripts.development import dien_tap_saas as dt

GOC = Path(__file__).resolve().parents[3]


def test_ci_chay_dien_tap():
    ci = (GOC / ".github" / "workflows" / "kiem-thu.yml").read_text(encoding="utf-8")
    assert "python -m scripts.development.dien_tap_saas" in ci


def test_may_da_co_cua_hang_thi_dung_va_khong_xoa_gi(tmp_path, monkeypatch):
    (tmp_path / ".env.nen").write_text("POSTGRES_MAT_KHAU=that\n", encoding="utf-8")
    monkeypatch.setattr(dt.ch, "TRIEN_KHAI", tmp_path)

    def cam(*a, **k):
        raise AssertionError("không được chạy lệnh nào")
    monkeypatch.setattr(dt.subprocess, "run", cam)
    monkeypatch.setattr(dt, "don", cam)
    assert dt.main() == 2
    assert (tmp_path / ".env.nen").exists()


def test_con_container_cung_ten_cung_dung(tmp_path, monkeypatch):
    monkeypatch.setattr(dt.ch, "TRIEN_KHAI", tmp_path)
    monkeypatch.setattr(dt.ch, "THU_MUC", tmp_path / "cua_hang")
    monkeypatch.setattr(dt, "lenh", lambda *a, **k: "cskh-postgres\n" if "ps" in a else "")
    monkeypatch.setattr(dt, "don", lambda: (_ for _ in ()).throw(AssertionError("đã dọn")))
    assert dt.main() == 2
