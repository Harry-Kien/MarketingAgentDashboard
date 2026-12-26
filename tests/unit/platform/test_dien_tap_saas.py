"""Diễn tập SaaS: CI phải chạy nó, và nó không được đụng máy đang có cửa hàng."""
from __future__ import annotations

from pathlib import Path

import pytest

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


def _gia_docker(monkeypatch, *loi):
    from types import SimpleNamespace
    ra, goi = list(loi), []

    def chay(tham_so, **k):
        if tham_so[0] != "docker":
            return SimpleNamespace(returncode=0, stdout="", stderr="")
        goi.append(tham_so)
        e = ra.pop(0) if ra else ""
        return SimpleNamespace(returncode=1 if e else 0, stdout="", stderr=e)
    monkeypatch.setattr(dt.subprocess, "run", chay)
    monkeypatch.setattr(dt.time, "sleep", lambda s: None)
    return goi


def test_cong_dang_ban_thi_thu_lai(monkeypatch):
    """Máy CI thỉnh thoảng bận cổng 443 vài giây (26.12.2026): đỏ ngẫu nhiên
    thì người ta ngừng đọc CI."""
    goi = _gia_docker(monkeypatch, "443/tcp: address already in use")
    dt.dung_lop_nen()
    assert len(goi) == 2


def test_cong_ban_mai_thi_hong(monkeypatch):
    _gia_docker(monkeypatch, *["address already in use"] * 50)
    with pytest.raises(SystemExit):
        dt.dung_lop_nen()


def test_loi_khac_thi_hong_ngay(monkeypatch):
    goi = _gia_docker(monkeypatch, "pull access denied")
    with pytest.raises(SystemExit):
        dt.dung_lop_nen()
    assert len(goi) == 1
