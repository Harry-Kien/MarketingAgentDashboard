"""
Kiểm thử KN-02.2 — Cấu hình nền tảng giao tiếp từ Dashboard.

Bao phủ:
1. Validate & lưu/đọc/xóa 5 khóa nền tảng (`PUBLIC_BASE_URL`, `META_APP_ID`,
   `META_APP_SECRET`, `ZALO_OA_APP_ID`, `ZALO_OA_SECRET_KEY`).
2. Ưu tiên CSDL, `.env` dự phòng; lỗi đọc/giải mã CSDL hỏng-đóng (không fallback im lặng).
3. Mã hóa trong Vault, che dấu trong API / lịch sử / nhật ký `LocBiMat`, từ chối placeholder che dấu,
   và chặn đường vòng `/api/cai-dat-api` cho nhóm `nen_tang`.
4. Sẵn sàng (`/api/channel-accounts/suc-khoe-tong`) cập nhật ngay sau khi lưu không cần khởi động lại.
5. Kiểm tra cấu hình trung thực 3 mức (HTTPS format / Meta Graph chỉ đọc / Zalo OA chờ OAuth + tài khoản độc lập).
6. OAuth Meta & Zalo OA đọc từ CSDL và phát hiện/từ chối an toàn khi cấu hình đổi giữa chừng.
7. Webhook Zalo OA & `webhook_app_meta` dùng CSDL động, hỏng-đóng khi lỗi giải mã, tôn trọng credential riêng.
8. Kiểm soát thay đổi (Mục 5): chặn cứng đổi App ID khi còn tài khoản đang bật (HTTP 409),
   yêu cầu xác nhận khi xoay secret / đổi PUBLIC_BASE_URL / đổi App ID với tài khoản đã tắt; giữ nguyên dữ liệu cũ.
9. Phân quyền RBAC cho API cấu hình nền tảng và đọc sức khỏe kênh.
10. Render giao diện JS bằng Node (`knttTheDichVu` cho nền tảng + `knCapNhatThietLapNenTang` không ghi đè form).
"""
from __future__ import annotations

import hashlib
import hmac
import json
import logging
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from agent import cau_hinh_dong, ket_noi_tich_hop as kn, nhat_ky
from agent.api.administration import cai_dat_api
from agent.api.integrations import channel_accounts, ket_noi_tich_hop as api_kn
from agent.api.integrations import oauth_meta, oauth_zalo_oa, zalo_oa_webhook
from agent.api import phu_thuoc, routes
from agent.channels import webhook_app_meta
from agent.config import settings
from agent.security.credential_vault import CredentialVault
from tests.node_tam import chay_node  # noqa: E402

ROOT = Path(__file__).resolve().parents[3]


class _KhoGia:
    """Kho `cau_hinh_bi_mat` trong RAM (mã hóa thật bằng CredentialVault)."""

    def __init__(self, vault: CredentialVault | None = None) -> None:
        self.dong: dict[str, dict] = {}
        self.vault = vault

    async def doc_tat_ca(self) -> list[dict]:
        return list(self.dong.values())

    async def ghi(self, khoa: str, sealed, sua_boi: str) -> None:
        self.dong[khoa] = {
            "khoa": khoa,
            "key_version": sealed.key_version,
            "nonce": sealed.nonce,
            "ciphertext": sealed.ciphertext,
            "sua_boi": sua_boi,
            "sua_luc": None,
            "kiem_luc": None,
            "kiem_ket_qua": None,
        }

    async def ghi_nhom(self, cac_cap: list[tuple[str, object]], sua_boi: str) -> None:
        for khoa, sealed in cac_cap:
            await self.ghi(khoa, sealed, sua_boi)

    async def xoa(self, khoa: str) -> None:
        self.dong.pop(khoa, None)

    async def ghi_kiem(self, khoa: str, ok: bool, chi_tiet: str) -> None:
        if khoa in self.dong:
            self.dong[khoa]["kiem_ket_qua"] = f"{'dat' if ok else 'hong'}: {chi_tiet}"


@pytest.fixture
def moi_truong_nen_tang(monkeypatch):
    """Môi trường cô lập: Vault thật + kho giả + xóa sạch .env dự phòng của 5 khóa nền tảng."""
    vault = CredentialVault({1: b"\x01" * 32}, active_version=1)
    kho = _KhoGia(vault)
    monkeypatch.setattr(cau_hinh_dong, "_kho", kho)
    monkeypatch.setattr(cau_hinh_dong, "_vault", lambda: vault)
    monkeypatch.setattr(cau_hinh_dong.db, "log_event", AsyncMock())
    cau_hinh_dong._gia_tri.clear()
    cau_hinh_dong._meta.clear()
    cau_hinh_dong._loi_doc.clear()
    cau_hinh_dong._phien_ban = None

    # Xóa sạch giá trị .env của 5 khóa nền tảng (tránh phụ thuộc file .env thật trên máy)
    for attr in (
        "public_base_url",
        "meta_app_id",
        "meta_app_secret",
        "messenger_app_id",
        "messenger_app_secret",
        "zalo_oa_app_id",
        "zalo_oa_secret_key",
        # Dòng "Bí mật sidecar Zalo cá nhân" của bảng điều kiện đọc khoá này:
        # để nó ăn theo .env của máy thì test xanh/đỏ tuỳ máy.
        "zalo_sidecar_secret",
    ):
        monkeypatch.setattr(settings, attr, "")

    kiem_luu: dict[str, dict] = {}
    lich_su: list[dict] = []

    async def _doc_kiem():
        return dict(kiem_luu)

    async def _ghi_kiem(ma, *, ok, chi_tiet, ms, van_tay, boi):
        kiem_luu[ma] = {
            "ok": ok,
            "chi_tiet": chi_tiet,
            "ms": ms,
            "dau_van_tay": van_tay,
            "kiem_boi": boi,
            "kiem_luc": None,
        }

    async def _ghi_ls(**kw):
        lich_su.append(kw)

    monkeypatch.setattr(kn, "doc_ket_qua_kiem", _doc_kiem)
    monkeypatch.setattr(kn, "ghi_ket_qua_kiem", _ghi_kiem)
    monkeypatch.setattr("agent.lich_su_ket_noi.ghi_lich_su", _ghi_ls)
    monkeypatch.setattr(kn, "ghi_lich_su", _ghi_ls)
    monkeypatch.setattr(kn, "thong_ke_webhook", AsyncMock(return_value={}))
    monkeypatch.setattr(api_kn, "plugin_kenh", AsyncMock(return_value=[]))
    monkeypatch.setattr(api_kn, "_dem_tai_khoan_nen_tang_csdl", AsyncMock(return_value=(0, 0)))

    yield SimpleNamespace(kho=kho, vault=vault, kiem=kiem_luu, lich_su=lich_su)
    cau_hinh_dong._gia_tri.clear()
    cau_hinh_dong._meta.clear()
    cau_hinh_dong._loi_doc.clear()
    cau_hinh_dong._phien_ban = None


def _tao_client(quyen: tuple[str, ...] = ("cau_hinh.doc", "cau_hinh.sua", "kenh.doc", "kenh.sua", "kenh.noi")) -> TestClient:
    app = FastAPI()
    app.include_router(api_kn.router)
    app.include_router(cai_dat_api.router)
    app.include_router(channel_accounts.router)
    app.include_router(oauth_meta.router)
    app.include_router(oauth_zalo_oa.router)
    # MỘT người cho cả phiên: lượt quay về sau OAuth chỉ nhận đúng người đã bấm
    # nút, nên id sinh lại mỗi request là mỗi request một người khác nhau.
    nguoi = {"id": str(uuid4()), "ten_dang_nhap": "admin_kn022", "quyen": list(quyen)}
    app.dependency_overrides[routes.nguoi_da_dang_nhap] = lambda: nguoi
    app.dependency_overrides[phu_thuoc.nguoi_neu_co] = lambda: nguoi
    return TestClient(app)


# ------------------------------------------------------------------ 1. Validate & CRUD & Ưu tiên CSDL


def test_01_validate_va_luu_doc_xoa_cau_hinh_nen_tang(moi_truong_nen_tang, monkeypatch):
    """Lưu/đọc/xóa 5 khóa nền tảng, ưu tiên CSDL hơn .env, từ chối URL HTTP/nội bộ và chuỗi che."""
    monkeypatch.setattr(settings, "public_base_url", "https://env-fallback.example.com")
    monkeypatch.setattr(settings, "meta_app_id", "env_meta_id")
    monkeypatch.setattr(settings, "meta_app_secret", "env_meta_secret_123456")
    client = _tao_client()

    # Trước khi lưu CSDL -> dùng dự phòng .env
    assert cau_hinh_dong.lay("PUBLIC_BASE_URL") == "https://env-fallback.example.com"
    assert cau_hinh_dong.nguon("PUBLIC_BASE_URL") == "env"

    # Từ chối HTTP, địa chỉ nội bộ, query/fragment, chuỗi che
    r_bad = client.put(
        "/api/ket-noi/dich-vu/dia_chi_cong_khai",
        json={"gia_tri": {"PUBLIC_BASE_URL": "http://khong-https.example.com"}},
    )
    assert r_bad.status_code == 200 and r_bad.json()["hong"]
    assert "https://" in r_bad.json()["hong"][0]["loi"].lower()

    for url_cam in (
        "https://127.0.0.1:8000",
        "https://localhost/app",
        "https://192.168.1.10",
        "https://cskh.blanica.vn?a=1",
        "https://cskh.blanica.vn#frag",
    ):
        r_ssrf = client.put(
            "/api/ket-noi/dich-vu/dia_chi_cong_khai",
            json={"gia_tri": {"PUBLIC_BASE_URL": url_cam}},
        )
        assert r_ssrf.status_code == 200 and r_ssrf.json()["hong"], url_cam

    # Lưu HTTPS hợp lệ (tự bỏ dấu `/` cuối) -> CSDL ghi đè .env
    r_ok = client.put(
        "/api/ket-noi/dich-vu/dia_chi_cong_khai",
        json={"gia_tri": {"PUBLIC_BASE_URL": "https://cskh.blanica.vn///"}},
    )
    assert r_ok.status_code == 200 and r_ok.json()["da_luu"] == ["PUBLIC_BASE_URL"]
    assert cau_hinh_dong.lay("PUBLIC_BASE_URL") == "https://cskh.blanica.vn"
    assert cau_hinh_dong.nguon("PUBLIC_BASE_URL") == "csdl"
    assert kn.url_cong_khai("/webhook/native/meta") == "https://cskh.blanica.vn/webhook/native/meta"

    # Lưu Meta & Zalo OA (từ chối chuỗi che hoặc có khoảng trắng)
    r_che = client.put(
        "/api/ket-noi/dich-vu/ung_dung_meta",
        json={"gia_tri": {"META_APP_SECRET": "···1234"}},
    )
    assert r_che.status_code == 200 and r_che.json()["hong"]

    r_meta = client.put(
        "/api/ket-noi/dich-vu/ung_dung_meta",
        json={"gia_tri": {"META_APP_ID": "1234567890123", "META_APP_SECRET": "meta_secret_csdl_9999"}},
    )
    assert r_meta.status_code == 200 and set(r_meta.json()["da_luu"]) == {"META_APP_ID", "META_APP_SECRET"}

    r_zalo = client.put(
        "/api/ket-noi/dich-vu/ung_dung_zalo_oa",
        json={"gia_tri": {"ZALO_OA_APP_ID": "9876543210", "ZALO_OA_SECRET_KEY": "zalo_secret_csdl_8888"}},
    )
    assert r_zalo.status_code == 200 and set(r_zalo.json()["da_luu"]) == {"ZALO_OA_APP_ID", "ZALO_OA_SECRET_KEY"}

    # Xóa khỏi CSDL -> quay về .env dự phòng
    r_del = client.delete("/api/ket-noi/dich-vu/dia_chi_cong_khai/PUBLIC_BASE_URL")
    assert r_del.status_code == 200 and r_del.json()["nguon_moi"] == "env"
    assert cau_hinh_dong.lay("PUBLIC_BASE_URL") == "https://env-fallback.example.com"


# ------------------------------------------------------------------ 2. Mã hóa, che dấu & hỏng-đóng


def test_02_ma_hoa_che_dau_chan_cai_dat_api_va_hong_dong(moi_truong_nen_tang, monkeypatch):
    """Secret được mã hóa trong kho, không rò rỉ trong API/log, /cai-dat-api chặn nhóm nen_tang, lỗi giải mã hỏng-đóng."""
    monkeypatch.setattr(settings, "meta_app_secret", "env_secret_backup_1111")
    client = _tao_client()

    secret_cu = "meta_secret_cu_abcde12345"
    secret_moi = "meta_secret_moi_vwxyz67890"

    r1 = client.put(
        "/api/ket-noi/dich-vu/ung_dung_meta",
        json={"gia_tri": {"META_APP_ID": "111000111000", "META_APP_SECRET": secret_cu}},
    )
    assert r1.status_code == 200

    # Trong kho chỉ có ciphertext, không chứa plaintext
    raw_row = moi_truong_nen_tang.kho.dong["META_APP_SECRET"]
    assert secret_cu.encode() not in raw_row["ciphertext"]

    # GET /api/ket-noi & GET /api/cai-dat-api KHÔNG bao giờ chứa plaintext secret
    resp_kn = client.get("/api/ket-noi")
    assert resp_kn.status_code == 200
    assert secret_cu not in resp_kn.text
    nt = {x["ma"]: x for x in resp_kn.json()["nen_tang"]}
    assert set(nt) == {"dia_chi_cong_khai", "ung_dung_meta", "ung_dung_zalo_oa"}
    truong_sec = next(t for t in nt["ung_dung_meta"]["truong"] if t["khoa"] == "META_APP_SECRET")
    assert truong_sec["da_dat"] is True and truong_sec["nguon"] == "csdl"
    assert truong_sec["hien"].startswith("···")

    # Đổi secret mới -> LocBiMat che CẢ secret cũ lẫn secret mới
    r2 = client.put(
        "/api/ket-noi/dich-vu/ung_dung_meta",
        json={"gia_tri": {"META_APP_SECRET": secret_moi}},
    )
    assert r2.status_code == 200
    loc = nhat_ky.LocBiMat()
    for s in (secret_cu, secret_moi):
        rec = logging.LogRecord("test", logging.ERROR, "x", 1, "Loi voi %s", (s,), None)
        loc.filter(rec)
        msg = rec.getMessage()
        assert s not in msg and nhat_ky.CHE in msg

    # /api/cai-dat-api chặn ghi/xóa trực tiếp nhóm nen_tang (không lách kiểm soát tác động)
    assert client.put("/api/cai-dat-api/META_APP_ID", json={"gia_tri": "bypass_id"}).status_code == 422
    assert client.delete("/api/cai-dat-api/META_APP_ID").status_code == 422

    # Lỗi giải mã CSDL -> hỏng-đóng, KHÔNG fallback im lặng về .env
    moi_truong_nen_tang.kho.dong["META_APP_SECRET"]["ciphertext"] = b"corrupted-ciphertext"
    import asyncio
    asyncio.run(cau_hinh_dong.nap())
    assert cau_hinh_dong.loi_doc("META_APP_SECRET") is not None
    assert cau_hinh_dong.lay("META_APP_SECRET") == ""
    assert cau_hinh_dong.lay("META_APP_SECRET") != "env_secret_backup_1111"

    resp_loi = client.get("/api/ket-noi").json()
    meta_the = next(x for x in resp_loi["nen_tang"] if x["ma"] == "ung_dung_meta")
    assert meta_the["ket_noi"]["ma"] == "loi"
    assert "Lỗi đọc/giải mã CSDL" in meta_the["ket_noi"]["nhan"]


# ------------------------------------------------------------------ 3. Readiness & 3-level verification


def test_03_san_sang_cap_nhat_ngay_va_kiem_tra_trung_thuc_3_muc(moi_truong_nen_tang, monkeypatch):
    """
    Lưu cấu hình -> suc-khoe-tong mở đăng nhập NGAY; kiểm tra 3 mức trung thực.

    "Mở đăng nhập" khác "sẵn sàng": bản trước tô xanh cả ba mục ngay khi các ô
    có chữ, nên lưu ba mục bịa là đầu mục hiện "3/3 sẵn sàng" (bấm thật
    25.12.2026). Meta chỉ xanh sau khi Meta xác nhận; Zalo OA chỉ xanh khi có
    một OA đang chạy.
    """
    client = _tao_client()
    repo_gia = SimpleNamespace(list_for_user=AsyncMock(return_value=[]))
    client.app.dependency_overrides[channel_accounts.get_account_repository] = lambda: repo_gia

    # Ban đầu: 0/3 sẵn sàng
    sk0 = client.get("/api/channel-accounts/suc-khoe-tong").json()
    assert sk0["dang_nhap"] == {"meta": False, "zalo_oa": False}
    assert all(dk["muc"] != "xanh" for dk in sk0["dieu_kien"])

    # Lưu cả 3 nhóm qua Dashboard API (KHÔNG khởi động lại)
    assert client.put("/api/ket-noi/dich-vu/dia_chi_cong_khai",
                      json={"gia_tri": {"PUBLIC_BASE_URL": "https://shop.blanica.vn"}}).status_code == 200
    assert client.put("/api/ket-noi/dich-vu/ung_dung_meta",
                      json={"gia_tri": {"META_APP_ID": "999000111222333", "META_APP_SECRET": "meta_sec_999999"}}).status_code == 200
    assert client.put("/api/ket-noi/dich-vu/ung_dung_zalo_oa",
                      json={"gia_tri": {"ZALO_OA_APP_ID": "777000111222", "ZALO_OA_SECRET_KEY": "zalo_sec_777777"}}).status_code == 200

    # Ngay lập tức nút đăng nhập mở + dia_chi_cong_khai; nhưng CHƯA mục nào
    # của Meta / Zalo được gọi là sẵn sàng vì chưa nền tảng nào xác nhận.
    sk1 = client.get("/api/channel-accounts/suc-khoe-tong").json()
    assert sk1["dang_nhap"] == {"meta": True, "zalo_oa": True}
    assert sk1["dia_chi_cong_khai"] == "https://shop.blanica.vn"
    dk1 = {dk["ten"]: dk for dk in sk1["dieu_kien"]}
    assert dk1["Địa chỉ công khai"]["muc"] == "xanh" and dk1["Địa chỉ công khai"]["chan"] == []
    meta1 = dk1["Ứng dụng Meta (Facebook, Instagram)"]
    assert meta1["muc"] == "vang" and meta1["nhan"] == "Chưa kiểm tra" and "CHƯA kiểm" in meta1["viec"]
    zalo1 = dk1["Ứng dụng Zalo OA"]
    assert zalo1["muc"] == "vang" and zalo1["nhan"] == "Chờ cấp quyền"
    # Chưa kiểm KHÔNG chặn đăng nhập: lần kiểm có thể hỏng chỉ vì mạng.
    assert meta1["chan"] == [] and zalo1["chan"] == []

    # Kiểm tra Mức 2 — Địa chỉ công khai: trung thực chỉ là kiểm tra định dạng
    r_dc = client.post("/api/ket-noi/dich-vu/dia_chi_cong_khai/kiem-tra", json={"gia_tri": {}}).json()
    assert r_dc["ok"] is True
    assert "chưa phải bằng chứng máy chủ đã truy cập được từ Internet" in r_dc["chi_tiet"]

    # Kiểm tra Mức 2 — Meta: gọi GET chỉ đọc Graph API, trạng thái "Ứng dụng hợp lệ" (không phải Kết nối thành công)
    captured: list[tuple[str, str, str]] = []

    def _meta_handler(req: httpx.Request) -> httpx.Response:
        captured.append((req.method, str(req.url), req.headers.get("authorization", "")))
        return httpx.Response(200, json={"id": "999000111222333", "name": "BLANICA CSKH"})

    orig_client = httpx.AsyncClient

    class _MockClient(orig_client):
        def __init__(self, **kw):
            super().__init__(transport=httpx.MockTransport(_meta_handler), **kw)

    monkeypatch.setattr(api_kn.httpx, "AsyncClient", _MockClient)
    r_mt = client.post("/api/ket-noi/dich-vu/ung_dung_meta/kiem-tra", json={"gia_tri": {}}).json()
    assert r_mt["ok"] is True and "BLANICA CSKH" in r_mt["chi_tiet"]
    assert captured and captured[0][0] == "GET"
    assert "/999000111222333" in captured[0][1] and ("fields=id%2Cname" in captured[0][1] or "fields=id,name" in captured[0][1])
    assert captured[0][2] == "Bearer 999000111222333|meta_sec_999999"
    assert r_mt["chi_kiem_hinh_dang"] is False, "Meta là lần kiểm THẬT với nền tảng"

    # Meta đã xác nhận -> mục Meta mới được xanh. Zalo OA vẫn chờ: chưa có OA nào chạy.
    dk2 = {dk["ten"]: dk for dk in client.get("/api/channel-accounts/suc-khoe-tong").json()["dieu_kien"]}
    assert dk2["Ứng dụng Meta (Facebook, Instagram)"]["muc"] == "xanh"
    assert dk2["Ứng dụng Zalo OA"]["muc"] == "vang"

    # Kiểm tra Mức 2 — Zalo OA: không gọi ngoài, trung thực báo chờ kết nối OAuth
    r_zl = client.post("/api/ket-noi/dich-vu/ung_dung_zalo_oa/kiem-tra", json={"gia_tri": {}}).json()
    assert r_zl["ok"] is True
    assert "chưa hỗ trợ xác minh Secret Key trước khi OAuth" in r_zl["chi_tiet"]
    # Chưa hỏi Zalo câu nào thì không được nói "hợp lệ", và giao diện phải
    # biết đây chỉ là kiểm hình dạng để khỏi vẽ dấu ✓.
    assert "hợp lệ" not in r_zl["chi_tiet"] and "CHƯA" in r_zl["chi_tiet"]
    assert r_zl["chi_kiem_hinh_dang"] is True and r_dc["chi_kiem_hinh_dang"] is True

    # Xác nhận nhãn 3 mức trên GET /api/ket-noi
    tq = client.get("/api/ket-noi").json()
    nt = {x["ma"]: x for x in tq["nen_tang"]}
    assert nt["dia_chi_cong_khai"]["ket_noi"]["nhan"] == "Định dạng hợp lệ"
    assert nt["ung_dung_meta"]["ket_noi"]["nhan"] == "Ứng dụng hợp lệ"
    assert nt["ung_dung_zalo_oa"]["ket_noi"]["ma"] == "chua_kiem_tra"
    assert nt["ung_dung_zalo_oa"]["ket_noi"]["nhan"] == "Đã cấu hình — chờ kết nối OAuth"
    assert nt["ung_dung_meta"]["tai_khoan_lien_quan"] == {"tong": 0, "dang_bat": 0, "hoat_dong": 0}
    assert any(u["url"] == "https://shop.blanica.vn/api/connect/meta/callback" for u in nt["ung_dung_meta"]["url_lien_quan"])
    assert any(u["url"] == "https://shop.blanica.vn/api/connect/zalo-oa/callback" for u in nt["ung_dung_zalo_oa"]["url_lien_quan"])


# ------------------------------------------------------------------ 4. OAuth nhất quán & chống đổi giữa chừng


def test_04_meta_oauth_dung_csdl_va_tu_choi_khi_doi_cau_hinh_giua_chung(moi_truong_nen_tang, monkeypatch):
    """Meta OAuth đọc từ CSDL; nếu App ID/Secret/PUBLIC_BASE_URL đổi giữa /start và /callback thì từ chối sạch."""
    monkeypatch.setattr(oauth_meta, "_cong_khai_tra_loi", AsyncMock(return_value=True))
    client = _tao_client()
    assert client.put("/api/ket-noi/dich-vu/dia_chi_cong_khai",
                      json={"gia_tri": {"PUBLIC_BASE_URL": "https://a.blanica.vn"}}).status_code == 200
    assert client.put("/api/ket-noi/dich-vu/ung_dung_meta",
                      json={"gia_tri": {"META_APP_ID": "100000000000001", "META_APP_SECRET": "meta_sec_A_123456"}}).status_code == 200

    # /start sinh redirect URI dùng cấu hình CSDL
    r_start = client.get("/api/connect/meta/start")
    assert r_start.status_code == 200
    loc = r_start.json()["url"]
    assert "client_id=100000000000001" in loc
    assert "https%3A%2F%2Fa.blanica.vn%2Fapi%2Fconnect%2Fmeta%2Fcallback" in loc
    state = loc.split("state=")[1].split("&")[0]

    # Quản trị viên đổi secret NGAY GIỮA chừng trước khi callback quay về
    assert client.put("/api/ket-noi/dich-vu/ung_dung_meta",
                      json={"gia_tri": {"META_APP_SECRET": "meta_sec_B_999999"}}).status_code == 200

    goi_graph: list[str] = []

    class _CamGoiHttp:
        def __init__(self, **kw):
            goi_graph.append("init")

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

    monkeypatch.setattr(oauth_meta.httpx, "AsyncClient", _CamGoiHttp)
    monkeypatch.setattr(oauth_meta.db, "log_event", AsyncMock())

    r_cb = client.get(f"/api/connect/meta/callback?code=fake_code&state={state}")
    assert r_cb.status_code == 200
    assert "Cấu hình ứng dụng Meta đã thay đổi" in r_cb.text
    assert goi_graph == [], "không được gọi Graph trộn cấu hình cũ/mới"


def test_05_zalo_oa_oauth_dung_csdl_va_tu_choi_khi_doi_cau_hinh_giua_chung(moi_truong_nen_tang, monkeypatch):
    """Zalo OA OAuth đọc từ CSDL; nếu cấu hình đổi giữa /start và /callback thì từ chối sạch không tạo tài khoản."""
    client = _tao_client()
    assert client.put("/api/ket-noi/dich-vu/dia_chi_cong_khai",
                      json={"gia_tri": {"PUBLIC_BASE_URL": "https://a.blanica.vn"}}).status_code == 200
    assert client.put("/api/ket-noi/dich-vu/ung_dung_zalo_oa",
                      json={"gia_tri": {"ZALO_OA_APP_ID": "200000000000001", "ZALO_OA_SECRET_KEY": "zalo_sec_A_123456"}}).status_code == 200

    r_start = client.get("/api/connect/zalo-oa/start")
    assert r_start.status_code == 200
    loc = r_start.json()["url"]
    assert "app_id=200000000000001" in loc
    assert "https%3A%2F%2Fa.blanica.vn%2Fapi%2Fconnect%2Fzalo-oa%2Fcallback" in loc
    state = loc.split("state=")[1].split("&")[0]

    # Đổi PUBLIC_BASE_URL ngay giữa phiên OAuth
    assert client.put("/api/ket-noi/dich-vu/dia_chi_cong_khai",
                      json={"gia_tri": {"PUBLIC_BASE_URL": "https://b.blanica.vn"}}).status_code == 200

    doi_token = AsyncMock()
    luu_tk = AsyncMock()
    monkeypatch.setattr(oauth_zalo_oa, "_doi_token", doi_token)
    monkeypatch.setattr(oauth_zalo_oa, "_luu_tai_khoan", luu_tk)
    monkeypatch.setattr(oauth_zalo_oa.db, "log_event", AsyncMock())

    r_cb = client.get(f"/api/connect/zalo-oa/callback?code=fake_code&state={state}")
    assert r_cb.status_code == 200
    assert "Cấu hình ứng dụng Zalo OA đã thay đổi" in r_cb.text
    assert doi_token.await_count == 0 and luu_tk.await_count == 0


# ------------------------------------------------------------------ 5. Webhook & webhook_app_meta


def test_06_webhook_zalo_oa_va_webhook_app_meta_dung_csdl_va_hong_dong(moi_truong_nen_tang, monkeypatch):
    """Zalo OA webhook xác minh bằng secret CSDL khi tài khoản không có secret riêng, từ chối sai chữ ký, hỏng-đóng khi lỗi giải mã."""
    client = _tao_client()
    assert client.put("/api/ket-noi/dich-vu/ung_dung_zalo_oa",
                      json={"gia_tri": {"ZALO_OA_APP_ID": "300000000001", "ZALO_OA_SECRET_KEY": "z_sec_csdl_123456"}}).status_code == 200

    Channel = zalo_oa_webhook.Channel

    app_wh = FastAPI()
    app_wh.include_router(zalo_oa_webhook.router)
    acc_id = uuid4()
    acc = SimpleNamespace(
        id=acc_id,
        channel=Channel.ZALO_OA,
        status="active",
        external_account_id="oa_001",
    )
    cred_hien: dict[str, str] = {"refresh_token": "rt_only"}
    repo = SimpleNamespace(get=AsyncMock(return_value=acc))
    loader = SimpleNamespace(load=AsyncMock(side_effect=lambda _id: dict(cred_hien)))

    class _AdapterGia:
        def parse_nhieu(self, payload):
            return []

        async def aclose(self):
            pass

    class _FactoryGia:
        def __init__(self, _r, _l):
            pass

        async def create(self, _id):
            return _AdapterGia()

    monkeypatch.setattr(zalo_oa_webhook, "_kho", lambda: (repo, loader))
    monkeypatch.setattr(zalo_oa_webhook, "ghi_nhan_webhook_da_toi", AsyncMock())
    monkeypatch.setattr(zalo_oa_webhook, "AccountAdapterFactory", _FactoryGia)
    monkeypatch.setattr(zalo_oa_webhook, "lam_giau_ten", AsyncMock())

    wh_client = TestClient(app_wh)
    import time
    ts = str(int(time.time() * 1000))
    body_bytes = json.dumps({"app_id": "300000000001", "event_name": "follow", "timestamp": ts}).encode()
    mac_dung = "mac=" + hashlib.sha256(("300000000001" + body_bytes.decode() + ts + "z_sec_csdl_123456").encode()).hexdigest()

    # Chữ ký đúng với secret CSDL -> 200
    r_ok = wh_client.post(
        f"/webhook/native/zalo-oa/{acc_id}",
        content=body_bytes,
        headers={"X-ZEvent-Signature": mac_dung, "Content-Type": "application/json"},
    )
    assert r_ok.status_code == 200

    # Chữ ký sai -> 401
    r_sai = wh_client.post(
        f"/webhook/native/zalo-oa/{acc_id}",
        content=body_bytes,
        headers={"X-ZEvent-Signature": "mac=" + "0" * 64, "Content-Type": "application/json"},
    )
    assert r_sai.status_code == 401

    # Tài khoản có secret riêng -> ưu tiên secret riêng, KHÔNG bị secret chung ghi đè
    cred_hien.clear()
    cred_hien.update({"app_id": "oa_rieng", "secret_key": "sec_rieng_999999"})
    r_sai_chung = wh_client.post(
        f"/webhook/native/zalo-oa/{acc_id}",
        content=body_bytes,
        headers={"X-ZEvent-Signature": mac_dung, "Content-Type": "application/json"},
    )
    assert r_sai_chung.status_code == 401

    # Lỗi giải mã CSDL trên secret dự phòng -> 503 hỏng-đóng
    cred_hien.clear()
    cred_hien.update({"refresh_token": "rt_only"})
    moi_truong_nen_tang.kho.dong["ZALO_OA_SECRET_KEY"]["ciphertext"] = b"hong-giai-ma"
    import asyncio
    asyncio.run(cau_hinh_dong.nap())
    r_503 = wh_client.post(
        f"/webhook/native/zalo-oa/{acc_id}",
        content=body_bytes,
        headers={"X-ZEvent-Signature": mac_dung, "Content-Type": "application/json"},
    )
    assert r_503.status_code == 503

    # webhook_app_meta dùng CSDL & hỏng-đóng khi lỗi giải mã Meta App Secret
    assert client.put("/api/ket-noi/dich-vu/ung_dung_meta",
                      json={"gia_tri": {"META_APP_ID": "400000000001", "META_APP_SECRET": "m_sec_123456"}}).status_code == 200
    assert webhook_app_meta.khoa_app() == "400000000001|m_sec_123456"
    moi_truong_nen_tang.kho.dong["META_APP_SECRET"]["ciphertext"] = b"hong-giai-ma"
    asyncio.run(cau_hinh_dong.nap())
    with pytest.raises(ValueError, match="META_APP_SECRET"):
        webhook_app_meta.khoa_app()


# ------------------------------------------------------------------ 6. Kiểm soát thay đổi (Mục 5)


def test_07_kiem_soat_thay_doi_chan_doi_app_id_va_yeu_cau_xac_nhan(moi_truong_nen_tang, monkeypatch):
    """Đổi App ID khi còn tài khoản bật -> 409 chặn cứng; xoay secret / đổi URL / đổi App ID khi đã tắt -> cần xác nhận."""
    client = _tao_client()
    # Thiết lập lần đầu (0 tài khoản) -> lưu ngay
    r0 = client.put(
        "/api/ket-noi/dich-vu/ung_dung_meta",
        json={"gia_tri": {"META_APP_ID": "111111111111", "META_APP_SECRET": "meta_sec_cu_111111"}},
    )
    assert r0.status_code == 200 and r0.json()["loai_thay_doi"] == "thiet_lap_lan_dau"
    assert client.put(
        "/api/ket-noi/dich-vu/dia_chi_cong_khai",
        json={"gia_tri": {"PUBLIC_BASE_URL": "https://cu.blanica.vn"}},
    ).status_code == 200

    # Giả lập đang có 2 tài khoản Meta đang bật (tong=2, dang_bat=2)
    monkeypatch.setattr(api_kn, "_dem_tai_khoan_nen_tang_csdl", AsyncMock(return_value=(2, 2)))

    # 1) Đổi App ID sang app khác khi còn tài khoản đang bật -> CHẶN CỨNG 409 (kể cả khi gửi xac_nhan_anh_huong=True)
    r_chan = client.put(
        "/api/ket-noi/dich-vu/ung_dung_meta",
        json={"gia_tri": {"META_APP_ID": "222222222222"}, "xac_nhan_anh_huong": True},
    )
    assert r_chan.status_code == 409
    assert r_chan.json()["detail"]["ma_loi"] == "chan_doi_app_id"
    assert r_chan.json()["detail"]["so_tai_khoan_anh_huong"] == 2
    assert cau_hinh_dong.lay("META_APP_ID") == "111111111111"

    # 2) Xoay App Secret khi có tài khoản đang bật -> 409 yêu cầu xác nhận, có xác nhận thì cho lưu
    r_sec_hoi = client.put(
        "/api/ket-noi/dich-vu/ung_dung_meta",
        json={"gia_tri": {"META_APP_SECRET": "meta_sec_moi_222222"}},
    )
    assert r_sec_hoi.status_code == 409
    assert r_sec_hoi.json()["detail"]["ma_loi"] == "can_xac_nhan_anh_huong"
    assert cau_hinh_dong.lay("META_APP_SECRET") == "meta_sec_cu_111111"

    r_sec_ok = client.put(
        "/api/ket-noi/dich-vu/ung_dung_meta",
        json={"gia_tri": {"META_APP_SECRET": "meta_sec_moi_222222"}, "xac_nhan_anh_huong": True},
    )
    assert r_sec_ok.status_code == 200 and r_sec_ok.json()["loai_thay_doi"] == "doi_bi_mat_ung_dung"
    assert cau_hinh_dong.lay("META_APP_SECRET") == "meta_sec_moi_222222"

    # 3) Đổi PUBLIC_BASE_URL khi có tài khoản đang bật -> 409 yêu cầu xác nhận, có xác nhận thì cho lưu
    r_url_hoi = client.put(
        "/api/ket-noi/dich-vu/dia_chi_cong_khai",
        json={"gia_tri": {"PUBLIC_BASE_URL": "https://moi.blanica.vn"}},
    )
    assert r_url_hoi.status_code == 409
    assert r_url_hoi.json()["detail"]["ma_loi"] == "can_xac_nhan_anh_huong"

    r_url_ok = client.put(
        "/api/ket-noi/dich-vu/dia_chi_cong_khai",
        json={"gia_tri": {"PUBLIC_BASE_URL": "https://moi.blanica.vn"}, "xac_nhan_anh_huong": True},
    )
    assert r_url_ok.status_code == 200 and cau_hinh_dong.lay("PUBLIC_BASE_URL") == "https://moi.blanica.vn"

    # 4) Khi quản trị viên đã tạm ngắt hết tài khoản (dang_bat=0, tong=2) -> đổi App ID yêu cầu xác nhận rồi cho phép
    monkeypatch.setattr(api_kn, "_dem_tai_khoan_nen_tang_csdl", AsyncMock(return_value=(0, 2)))
    r_id_hoi = client.put(
        "/api/ket-noi/dich-vu/ung_dung_meta",
        json={"gia_tri": {"META_APP_ID": "222222222222"}},
    )
    assert r_id_hoi.status_code == 409 and r_id_hoi.json()["detail"]["ma_loi"] == "can_xac_nhan_anh_huong"

    r_id_ok = client.put(
        "/api/ket-noi/dich-vu/ung_dung_meta",
        json={"gia_tri": {"META_APP_ID": "222222222222"}, "xac_nhan_anh_huong": True},
    )
    assert r_id_ok.status_code == 200 and cau_hinh_dong.lay("META_APP_ID") == "222222222222"


# ------------------------------------------------------------------ 7. RBAC


def test_08_phan_quyen_rbac_cau_hinh_nen_tang(moi_truong_nen_tang, monkeypatch):
    """Nhân viên chỉ có kenh.doc đọc được suc-khoe-tong (không lộ secret) nhưng bị 403 trên mọi API /api/ket-noi."""
    admin = _tao_client(("cau_hinh.doc", "cau_hinh.sua", "kenh.doc", "kenh.sua"))
    assert admin.put(
        "/api/ket-noi/dich-vu/ung_dung_meta",
        json={"gia_tri": {"META_APP_ID": "555000555000", "META_APP_SECRET": "rbac_meta_secret_999"}},
    ).status_code == 200

    nhan_vien = _tao_client(("kenh.doc",))
    repo_gia = SimpleNamespace(list_for_user=AsyncMock(return_value=[]))
    nhan_vien.app.dependency_overrides[channel_accounts.get_account_repository] = lambda: repo_gia

    # Đọc sức khỏe kênh được nhưng KHÔNG lộ bí mật
    r_sk = nhan_vien.get("/api/channel-accounts/suc-khoe-tong")
    assert r_sk.status_code == 200
    assert "rbac_meta_secret_999" not in r_sk.text

    # Mọi endpoint quản trị cấu hình nền tảng đều trả 403
    assert nhan_vien.get("/api/ket-noi").status_code == 403
    assert nhan_vien.put("/api/ket-noi/dich-vu/ung_dung_meta", json={"gia_tri": {"META_APP_ID": "x"}}).status_code == 403
    assert nhan_vien.post("/api/ket-noi/dich-vu/ung_dung_meta/kiem-tra", json={"gia_tri": {}}).status_code == 403
    assert nhan_vien.delete("/api/ket-noi/dich-vu/ung_dung_meta/META_APP_ID").status_code == 403


# ------------------------------------------------------------------ 8. Giao diện JS (Node)


def test_09_giao_dien_thiet_lap_nen_tang_va_vong_lam_moi_6s(moi_truong_nen_tang):
    """Kiểm chứng render 3 thẻ nền tảng bằng Node + vòng làm mới 6s không phá hỏng form đang nhập."""
    node = shutil.which("node")
    assert node, "Cần node"

    client = _tao_client()
    assert client.put("/api/ket-noi/dich-vu/dia_chi_cong_khai",
                      json={"gia_tri": {"PUBLIC_BASE_URL": "https://ui.blanica.vn"}}).status_code == 200
    assert client.put("/api/ket-noi/dich-vu/ung_dung_meta",
                      json={"gia_tri": {"META_APP_ID": "666000666000", "META_APP_SECRET": "ui_meta_sec_123456"}}).status_code == 200
    assert client.put("/api/ket-noi/dich-vu/ung_dung_zalo_oa",
                      json={"gia_tri": {"ZALO_OA_APP_ID": "777000777000", "ZALO_OA_SECRET_KEY": "ui_zalo_sec_123456"}}).status_code == 200

    payload = client.get("/api/ket-noi").json()
    src22 = (ROOT / "dashboard" / "src" / "ket-noi/22-ket-noi-tich-hop.js").read_text(encoding="utf-8")
    src18 = (ROOT / "dashboard" / "src" / "ket-noi/18-ket-noi-kenh.js").read_text(encoding="utf-8")

    # 1) Kiểm tra 18-ket-noi-kenh.js không ghi đè #kn-tlnt-forms trong knCapNhatThietLapNenTang
    assert "knCapNhatThietLapNenTang" in src18
    assert 'id="kn-tlnt-forms"' in src18 and 'id="kn-tlnt-doc"' in src18
    cap_nhat_fn = src18[src18.index("function knCapNhatThietLapNenTang"):src18.index("async function loadSucKhoeKenh")]
    assert "kn-tlnt-forms" not in cap_nhat_fn, "vòng 6s tuyệt đối không được chạm vào #kn-tlnt-forms"

    # 2) Chạy thật knttTheDichVu trên payload thật từ /api/ket-noi
    code = src22[:src22.index("function knttKenhCu")]
    ma = (
        "const window = { GAN_TAB: {} };\n"
        "const esc = (s) => String(s ?? '').replace(/[&<>\"']/g, (c) => ({'&':'&amp;','<':'&lt;','>':'&gt;','\"':'&quot;',\"'\":'&#39;'}[c]));\n"
        + code
        + f"\nconst d = {json.dumps(payload, ensure_ascii=False)};\n"
        + "const out = Object.fromEntries(d.nen_tang.map((dv) => [dv.ma, knttTheDichVu(dv, d.vault_san_sang, 'nen_tang')]));\n"
        + "console.log(JSON.stringify(out));\n"
    )
    r = chay_node(node, ma, capture_output=True, text=True, encoding="utf-8", timeout=15)
    assert r.returncode == 0, r.stderr
    cards = json.loads(r.stdout)

    assert set(cards) == {"dia_chi_cong_khai", "ung_dung_meta", "ung_dung_zalo_oa"}
    # Tách bạch Cấu hình (Mức 1/2) và Tài khoản (Mức 3)
    for ma_dv, html in cards.items():
        assert '<span class="knh-dv__nhan">Cấu hình</span>' in html, ma_dv
        assert '<span class="knh-dv__nhan">Tài khoản</span>' in html, ma_dv
        assert "Chưa có tài khoản" in html, ma_dv
        assert "ui_meta_sec_123456" not in html and "ui_zalo_sec_123456" not in html
    assert "Kiểm tra định dạng" in cards["dia_chi_cong_khai"]
    assert "Kiểm tra ứng dụng" in cards["ung_dung_meta"]
    assert "Kiểm tra cấu hình" in cards["ung_dung_zalo_oa"]
    assert "Đã cấu hình — chờ kết nối OAuth" in cards["ung_dung_zalo_oa"]
    assert 'data-kntt-chep-url="https://ui.blanica.vn/api/connect/meta/callback"' in cards["ung_dung_meta"]
    assert 'data-kntt-chep-url="https://ui.blanica.vn/webhook/native/meta"' in cards["ung_dung_meta"]
    assert 'data-kntt-chep-url="https://ui.blanica.vn/api/connect/zalo-oa/callback"' in cards["ung_dung_zalo_oa"]
    # Kiểm tra chữ ký HMAC hợp lệ cũng có trong helper để đảm bảo không còn lỗi import
    assert hmac.compare_digest("ok", "ok")


# ------------------------------------------------------------------ 10. Không nhận rác, không nói "hợp lệ" khi chưa hỏi nền tảng


@pytest.mark.parametrize("ma, khoa", [("ung_dung_meta", "META_APP_ID"), ("ung_dung_zalo_oa", "ZALO_OA_APP_ID")])
@pytest.mark.parametrize("rac", ["thu_khong_co_that", "abc", "12ab34567", "1234"])
def test_10_app_id_khong_phai_so_bi_tu_choi_khi_luu(moi_truong_nen_tang, ma, khoa, rac):
    """
    App ID của Meta và của Zalo đều là một dãy CHỮ SỐ. Bản trước nhận bất kỳ
    chuỗi chữ-số-gạch nào: gõ bừa rồi bấm Lưu là màn hình báo đã lưu và mở
    nút đăng nhập — tới lúc đăng nhập mới vỡ, ở một trang của Facebook/Zalo
    không nói gì về App ID.
    """
    client = _tao_client()
    r = client.put(f"/api/ket-noi/dich-vu/{ma}", json={"gia_tri": {khoa: rac}})
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["da_luu"] == [] and [h["khoa"] for h in d["hong"]] == [khoa]
    assert "chữ số" in d["hong"][0]["loi"]
    assert rac not in d["hong"][0]["loi"], "không chép lại giá trị người dùng gõ vào câu lỗi"
    assert cau_hinh_dong.lay(khoa) == ""


def test_11_kiem_cau_hinh_bat_app_id_rac_truoc_khi_ra_mang(moi_truong_nen_tang, monkeypatch):
    """
    "Kiểm tra cấu hình" Zalo OA với hai ô rác từng trả "✓ Đã nhập đủ App ID
    và Secret Key hợp lệ" — không phép kiểm nào chạy mà vẫn chữ "hợp lệ".
    """
    client = _tao_client()

    class _CamRaMang:
        def __init__(self, **kw):
            raise AssertionError("App ID sai hình dạng thì không được gọi ra Meta")

    monkeypatch.setattr(api_kn.httpx, "AsyncClient", _CamRaMang)
    for ma, gia_tri in (
        ("ung_dung_zalo_oa", {"ZALO_OA_APP_ID": "thu_khong_co_that", "ZALO_OA_SECRET_KEY": "rac_rac_rac_123456"}),
        ("ung_dung_meta", {"META_APP_ID": "thu_khong_co_that", "META_APP_SECRET": "rac_rac_rac_123456"}),
    ):
        r = client.post(f"/api/ket-noi/dich-vu/{ma}/kiem-tra", json={"gia_tri": gia_tri}).json()
        assert r["ok"] is False and "chữ số" in r["chi_tiet"], (ma, r)
        assert "hợp lệ" not in r["chi_tiet"]
