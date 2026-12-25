"""
Chủ shop phải thấy gói của mình: mức đã dùng, hạn, và điều gì xảy ra tiếp.

Trước 26.12.2026 dashboard không nói gì về gói: chủ shop chỉ biết mình hết
lượt AI khi thấy hội thoại dồn về cho người.
"""
from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from agent import goi_cuoc
from agent.main import app
from agent.security.quyen import moi_route

GOC = Path(__file__).resolve().parents[3]


def _js() -> str:
    return (GOC / "dashboard" / "src" / "quan-tri" / "26-goi-cuoc.js").read_text(encoding="utf-8")


@pytest.fixture
def tom_tat(monkeypatch):
    import asyncio

    async def dang_dung():
        return {"kenh": 2, "nhan_vien": 1, "hoi_thoai_ai_thang": 190}
    monkeypatch.setattr(goi_cuoc, "dang_dung", dang_dung)
    monkeypatch.setattr(goi_cuoc, "hom_nay", lambda: date(2026, 12, 26))
    for k, v in {"goi_cuoc": "dung_thu", "gioi_han_kenh": 2, "gioi_han_nhan_vien": 0,
                 "gioi_han_hoi_thoai_ai_thang": 200, "goi_het_han": date(2026, 12, 30)}.items():
        monkeypatch.setattr(goi_cuoc.settings, k, v)
    return lambda: asyncio.run(goi_cuoc.tom_tat())


def test_tom_tat_du_so_cho_man_hinh(tom_tat):
    d = tom_tat()
    assert d["goi"] == "dung_thu" and d["het_han"] == "2026-12-30"
    assert d["con_ngay"] == 4 and d["trang_thai"] == "sap_het"
    assert d["muc"]["kenh"] == {"da_dung": 2, "toi_da": 2}
    assert d["muc"]["nhan_vien"] == {"da_dung": 1, "toi_da": 0}      # 0 = không giới hạn
    assert d["muc"]["hoi_thoai_ai_thang"] == {"da_dung": 190, "toi_da": 200}


def test_route_goi_cuoc_doi_quyen_va_doi_dang_nhap():
    import inspect
    r = next(r for r in moi_route(app.routes) if getattr(r, "path", "") == "/api/goi-cuoc")
    assert 'can_quyen("cau_hinh.doc")' in inspect.getsource(r.endpoint)
    assert TestClient(app).get("/api/goi-cuoc").status_code == 401


def test_dashboard_co_khung_goi_va_dai_nhac_han():
    html = (GOC / "dashboard" / "index.html").read_text(encoding="utf-8")
    assert 'data-gan="ht-goi-cuoc"' in html and 'id="goi-nhac"' in html
    js = _js()
    assert 'GAN_TAB["ht-goi-cuoc"]' in js
    assert "nhacHanGoi()" in (GOC / "dashboard/src/nen/10-vong-lam-moi.js").read_text(encoding="utf-8")
    # Hết hạn thì phải nói rõ AI đã ngừng — không để người trực tự đoán.
    assert "AI đã ngừng" in js


def test_khong_hien_khung_loi_cho_nguoi_thieu_quyen():
    assert 'coQuyen("cau_hinh.doc")' in _js()
