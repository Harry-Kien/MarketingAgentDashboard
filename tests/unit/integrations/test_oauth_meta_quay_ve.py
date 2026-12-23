"""
Nối fanpage Facebook từ dashboard mở ở địa chỉ NỘI BỘ.

Đo 21.12.2026: dashboard mở ở 127.0.0.1, Meta quay về tên miền tunnel. Cookie
phiên thuộc 127.0.0.1 nên không có mặt ở tên miền tunnel, và nút "Kết nối
những Trang đã chọn" nhận 401 — đăng nhập xong hết mà không Trang nào vào.
Cùng ngày: tunnel đã chết mà nút đăng nhập vẫn mở, người ta đăng nhập xong
thì rơi vào trang lỗi của trình duyệt.
"""
from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from agent.api.integrations import oauth_meta as om
from agent.api.phu_thuoc import nguoi_da_dang_nhap

UID = "00000000-0000-0000-0000-000000000001"
UID_KHAC = "00000000-0000-0000-0000-000000000002"
CONG_KHAI = "https://shop.test"
TOKEN_TRANG = "token-trang-" + "p" * 30


@pytest.fixture
def mt(monkeypatch):
    """App thật của router, Graph giả, người dùng `nguoi["id"]` đang đăng nhập."""
    nguoi = {"id": UID, "quyen": {"kenh.noi"}}
    su_kien: list[str] = []

    async def _ghi(kind, **_kw):
        su_kien.append(kind)

    def _graph(req: httpx.Request) -> httpx.Response:
        if req.url.path.endswith("/oauth/access_token"):
            return httpx.Response(200, json={"access_token": "u"})
        return httpx.Response(200, json={"data": [
            {"id": "11", "name": "Trang A", "access_token": TOKEN_TRANG, "tasks": ["MESSAGING"]}]})

    that = httpx.AsyncClient
    monkeypatch.setattr(om.httpx, "AsyncClient",
                        lambda **kw: that(transport=httpx.MockTransport(_graph)))
    monkeypatch.setattr(om.db, "log_event", _ghi)
    monkeypatch.setattr(om.cau_hinh_dong, "dong_bo", AsyncMock())
    monkeypatch.setattr(om.cau_hinh_dong, "kiem_loi", lambda **_k: None)
    monkeypatch.setattr(om.cau_hinh_dong, "lay", lambda k: {
        "PUBLIC_BASE_URL": CONG_KHAI, "META_APP_ID": "1", "META_APP_SECRET": "s"}.get(k, ""))
    monkeypatch.setattr(om, "_cong_khai_tra_loi", AsyncMock(return_value=True))

    app = FastAPI()
    app.include_router(om.router)
    app.dependency_overrides[nguoi_da_dang_nhap] = lambda: nguoi

    def khach(goc: str) -> TestClient:
        return TestClient(app, base_url=goc, follow_redirects=False)

    return khach, nguoi, su_kien


def _quay_ve(khach, goc_dashboard: str) -> httpx.Response:
    url = khach(goc_dashboard).get("/api/connect/meta/start").json()["url"]
    state = httpx.URL(url).params["state"]
    # Meta luôn quay về tên miền CÔNG KHAI, bất kể dashboard mở ở đâu.
    return khach(CONG_KHAI).get("/api/connect/meta/callback",
                                params={"code": "c", "state": state})


@pytest.mark.parametrize("goc", ["http://127.0.0.1:8000", "http://localhost:8000"])
def test_dashboard_noi_bo_duoc_dua_ve_dung_noi_co_phien(mt, goc):
    khach, _, _ = mt
    r = _quay_ve(khach, goc)
    assert r.status_code == 303
    dich = r.headers["location"]
    assert dich.startswith(goc + "/api/connect/meta/chon?phieu=")
    assert TOKEN_TRANG not in dich, "token không bao giờ được vào URL"

    trang = khach(goc).get(dich)
    assert "Trang A" in trang.text and TOKEN_TRANG not in trang.text


def test_dashboard_mo_o_ten_mien_cong_khai_thi_hien_luon(mt):
    khach, _, _ = mt
    r = _quay_ve(khach, CONG_KHAI)
    assert r.status_code == 200 and "Trang A" in r.text


def test_ten_mien_la_khong_thanh_noi_chuyen_huong(mt):
    """Host lạ mà được ghi nhớ thì callback thành đường chuyển hướng mở."""
    khach, _, _ = mt
    r = _quay_ve(khach, "http://ke-xau.test")
    assert r.status_code == 200 and "location" not in r.headers


def test_phieu_chi_nguoi_bat_dau_dung_duoc_va_khong_bi_dot(mt, monkeypatch):
    khach, nguoi, _ = mt
    tao = AsyncMock(return_value=(["Trang A"], [], []))
    monkeypatch.setattr(om, "_tao_tai_khoan_tu_danh_sach", tao)
    monkeypatch.setattr(om, "_khai_dia_chi_nhan_tin", AsyncMock(return_value=(True, "")))
    goc = "http://127.0.0.1:8000"
    dich = _quay_ve(khach, goc).headers["location"]
    form = {"phieu": dich.split("phieu=")[1], "trang": "11"}

    nguoi["id"] = UID_KHAC
    assert "Trang A" not in khach(goc).get(dich).text
    assert "người khác" in khach(goc).post("/api/connect/meta/chon", data=form).text
    tao.assert_not_awaited()

    nguoi["id"] = UID
    assert "Đã nối 1 Trang" in khach(goc).post("/api/connect/meta/chon", data=form).text
    tao.assert_awaited_once()


@pytest.mark.parametrize(("khai", "co_canh_bao"), [((True, "ok"), False), ((False, "lý do X"), True)])
def test_noi_xong_tu_khai_dia_chi_nhan_tin_va_noi_ra_khi_hong(mt, monkeypatch, khai, co_canh_bao):
    khach, _, su_kien = mt
    goi = AsyncMock(return_value=khai)
    monkeypatch.setattr("agent.channels.webhook_app_meta.dang_ky_cho_he_thong", goi)
    monkeypatch.setattr(om, "_tao_tai_khoan_tu_danh_sach",
                        AsyncMock(return_value=(["Trang A"], [], [])))
    phieu = om._kho_chon.tao(UID, [{"id": "11", "name": "Trang A", "access_token": TOKEN_TRANG}])
    r = khach(CONG_KHAI).post("/api/connect/meta/chon", data={"phieu": phieu, "trang": "11"})
    goi.assert_awaited_once()
    assert ("lý do X" in r.text) is co_canh_bao
    assert ("oauth.meta.khai_webhook_loi" in su_kien) is co_canh_bao


def test_khai_dia_chi_no_thi_khong_mat_ket_qua_noi_trang(mt, monkeypatch):
    khach, _, su_kien = mt
    monkeypatch.setattr("agent.channels.webhook_app_meta.dang_ky_cho_he_thong",
                        AsyncMock(side_effect=RuntimeError("đứt mạng")))
    ok, ly_do = asyncio.run(om._khai_dia_chi_nhan_tin())
    assert ok is False and ly_do


def test_cong_khai_chet_thi_khong_mo_dang_nhap(mt, monkeypatch):
    khach, _, _ = mt
    monkeypatch.setattr(om, "_cong_khai_tra_loi", AsyncMock(return_value=False))
    r = khach("http://127.0.0.1:8000").get("/api/connect/meta/start")
    assert r.status_code == 503
    assert "không trả lời" in r.json()["detail"] and "noi_lai_facebook" in r.json()["detail"]


def test_trang_noi_sau_dung_lai_verify_token_dang_co(monkeypatch):
    """Meta nhận MỘT verify token cho cả app: token mới cho Trang thứ hai là
    webhook không khai được nữa cho mọi Trang."""
    class _D:
        def __init__(self, bo):
            self.bo = bo

        async def verify_tokens_dang_dung(self):
            return self.bo

    monkeypatch.setattr(om.settings, "messenger_verify_token", "")
    monkeypatch.setattr("agent.channels.webhook_meta._dispatcher", lambda: _D({"dang-dung"}))
    assert asyncio.run(om._chon_verify_token()) == "dang-dung"
    monkeypatch.setattr("agent.channels.webhook_meta._dispatcher", lambda: _D(set()))
    assert len(asyncio.run(om._chon_verify_token())) >= 20
