"""Route tải tệp: đúng quyền, đúng trần dung lượng, và KHÔNG tự lưu gì."""
from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from agent import db
from agent.api.knowledge import tri_thuc_api
from agent.api.routes import nguoi_da_dang_nhap
from agent.tri_thuc import rag, tach_tep
from tests.conftest import nguoi_thu

NOI_DUNG = "Khách được đổi trả trong bảy ngày kể từ khi nhận hàng.".encode()


def _khach(*quyen: str) -> TestClient:
    app = FastAPI()
    app.include_router(tri_thuc_api.router)
    app.dependency_overrides[nguoi_da_dang_nhap] = lambda: nguoi_thu(*quyen)
    return TestClient(app)


def _gui(khach: TestClient, ten: str = "Đổi trả.txt", du_lieu: bytes = NOI_DUNG):
    return khach.post("/api/knowledge/tach-tep", files={"tep": (ten, du_lieu)})


def test_tra_noi_dung_de_xem_truoc_ma_khong_luu_khong_embedding(monkeypatch: pytest.MonkeyPatch):
    async def cam(*_a, **_k):
        raise AssertionError("tách tệp không được chạm CSDL hay embedding")

    monkeypatch.setattr(rag, "save_draft", cam)
    monkeypatch.setattr(rag, "embed", cam)
    monkeypatch.setattr(db, "fetchrow", cam)
    r = _gui(_khach("cau_hinh.sua"))
    assert r.status_code == 200, r.text
    assert r.json() == {"ten": "Đổi trả", "van_ban": NOI_DUNG.decode(), "canh_bao": [], "item_codes": []}


def test_thieu_quyen_thi_403():
    assert _gui(_khach("bao_cao.doc")).status_code == 403


def test_qua_dung_luong_thi_413_va_khong_mo_tep(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(tach_tep, "TEP_TOI_DA", 10)
    monkeypatch.setattr(tach_tep, "tach_rieng", lambda *_a: pytest.fail("đã mở tệp quá cỡ"))
    assert _gui(_khach("cau_hinh.sua")).status_code == 413


def test_tep_khong_doc_duoc_thi_422_kem_ly_do():
    r = _gui(_khach("cau_hinh.sua"), "a.doc")
    assert r.status_code == 422
    assert ".docx" in r.json()["detail"]
