"""
Kiểm thử KN-05.1 — Hoàn thiện quản lý đơn vị vận chuyển.

Bao phủ các ca yêu cầu ở Mục 11:
1. Lưu/đọc SHIPPING_PROVIDER từ CSDL, ưu tiên CSDL hơn .env, trạng thái 'none'
   không fallback về .env, lỗi giải mã hỏng-đóng, chặn đường vòng /api/cai-dat-api.
2. Sử dụng GHN, chuyển sang GHTK, ngừng sử dụng (giữ nguyên Token/Shop ID).
3. Chặn kích hoạt khi thiếu cấu hình, chưa kiểm tra thành công, hoặc đang trỏ Sandbox/Staging.
4. Không tự chuyển cấu hình Sandbox cũ sang Production lúc nâng cấp; chỉ chuyển khi quản trị
   viên chủ động lưu Production và phải kiểm tra lại Production mới cho kích hoạt.
5. Chặn API tạo vận đơn bằng hãng khác hãng đang sử dụng (VanDonIn.hang) hoặc khi đang ngừng sử dụng.
6. Bảo toàn vận đơn lịch sử & webhook của hãng trước đó khi chuyển hãng hoặc ngừng sử dụng.
7. Bảo toàn yêu cầu đang đối soát & đơn đang giao: chặn đổi API URL / Shop ID / xóa khóa hãng đang dùng;
   yêu cầu xác nhận khi xoay token có đơn đang giao.
8. Kiểm soát thay đổi cấu hình đồng thời với tạo vận đơn (`van_tay_van_hanh` lệch -> 409 yêu cầu xác nhận lại)
   và kiểm tra hàm tái sử dụng `service.tao_van_don_van_hanh()` cho AI Agent sau này.
9. Phân quyền RBAC cho cấu hình vận chuyển và tạo vận đơn.
10. Kiểm chứng giao diện Dashboard (22-ket-noi-tich-hop.js & 05-don-kho.js) bằng Node.
"""
from __future__ import annotations

import asyncio
import json
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from agent import cau_hinh_dong as cd, ket_noi_tich_hop as kn
from agent.api.administration import cai_dat_api
from agent.api.commerce import don_kho
from agent.api.integrations import ket_noi_tich_hop as api_kn
from agent.api import routes
from agent.config import settings
from agent.security.credential_vault import CredentialVault
from agent.shipping import service as shipping_service
from agent.shipping.models import CreateWaybillResult, InternalShippingStatus, TrackingResult
from tests.node_tam import chay_node  # noqa: E402

ROOT = Path(__file__).resolve().parents[3]


class _KhoGia:
    def __init__(self) -> None:
        self.dong: dict[str, dict] = {}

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

    async def ghi_kiem(self, khoa: str, ket_qua: str) -> None:
        if khoa in self.dong:
            self.dong[khoa]["kiem_ket_qua"] = ket_qua


@pytest.fixture
def env_vc(monkeypatch):
    vault = CredentialVault({1: b"\x07" * 32}, active_version=1)
    kho = _KhoGia()
    monkeypatch.setattr(cd, "_kho", kho)
    monkeypatch.setattr(cd, "_vault", lambda: vault)
    monkeypatch.setattr(cd.db, "log_event", AsyncMock())
    monkeypatch.setattr(api_kn.db, "log_event", AsyncMock())
    cd._gia_tri.clear()
    cd._meta.clear()
    cd._loi_doc.clear()
    cd._raw_da_nap.clear()
    cd._loi_nap_csdl = None

    # Khởi tạo .env mặc định giống môi trường cài mới: mock + Sandbox/Staging
    monkeypatch.setattr(settings, "shipping_provider", "mock")
    monkeypatch.setattr(settings, "ghn_api_url", cd.GHN_API_URLS[0])
    monkeypatch.setattr(settings, "ghn_token", "")
    monkeypatch.setattr(settings, "ghn_shop_id", "")
    monkeypatch.setattr(settings, "ghtk_api_url", cd.GHTK_API_URLS[0])
    monkeypatch.setattr(settings, "ghtk_token", "")
    monkeypatch.setattr(settings, "ghtk_ma_doi_tac", "")
    monkeypatch.setattr(settings, "ghtk_kho_id", "")
    monkeypatch.setattr(settings, "shipping_webhook_secret", "wh_sec_kn051_test_999999")

    so_kiem: dict[str, dict] = {}
    lich_su: list[dict] = []

    async def _doc_kiem():
        return dict(so_kiem)

    async def _ghi_kiem(ma, *, ok, chi_tiet, ms, van_tay, boi):
        so_kiem[ma] = {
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
    monkeypatch.setattr(api_kn, "_dem_don_van_chuyen_csdl", AsyncMock(return_value=(0, 0)))

    yield SimpleNamespace(kho=kho, vault=vault, so_kiem=so_kiem, lich_su=lich_su)

    cd._gia_tri.clear()
    cd._meta.clear()
    cd._loi_doc.clear()
    cd._raw_da_nap.clear()
    cd._loi_nap_csdl = None


def _client(quyen: tuple[str, ...] = ("cau_hinh.doc", "cau_hinh.sua", "don.doc", "don.sua")) -> TestClient:
    app = FastAPI()
    app.include_router(api_kn.router)
    app.include_router(cai_dat_api.router)
    app.include_router(don_kho.router)
    app.dependency_overrides[routes.nguoi_da_dang_nhap] = lambda: {
        "id": str(uuid4()),
        "ten_dang_nhap": "admin_kn051",
        "quyen": list(quyen),
    }
    return TestClient(app)


# ------------------------------------------------------------------ 1. Lưu/đọc/tương thích .env & không fallback khi 'none'


def test_01_luu_doc_shipping_provider_uu_tien_csdl_va_none_khong_fallback_env(env_vc, monkeypatch):
    """CSDL ưu tiên hơn .env; lưu 'none' không tự quay về .env; lỗi giải mã hỏng-đóng; chặn /cai-dat-api."""
    monkeypatch.setattr(settings, "shipping_provider", "ghn")
    c = _client()

    # Chưa có bản ghi CSDL -> tương thích .env cũ
    assert shipping_service.hang_van_chuyen_hien_hanh() == "ghn"
    assert cd.nguon("SHIPPING_PROVIDER") == "env"

    # Chặn đường vòng /api/cai-dat-api/SHIPPING_PROVIDER
    assert c.put("/api/cai-dat-api/SHIPPING_PROVIDER", json={"gia_tri": "ghtk"}).status_code == 422
    assert c.delete("/api/cai-dat-api/SHIPPING_PROVIDER").status_code == 422

    # Ngừng sử dụng từ Dashboard -> hỏi xác nhận (409), xác nhận -> lưu 'none' vào CSDL
    r_hoi = c.put("/api/ket-noi/van-chuyen/su-dung", json={"hang": "none"})
    assert r_hoi.status_code == 409 and r_hoi.json()["detail"]["loai"] == "ngung_su_dung"
    r_ok = c.put("/api/ket-noi/van-chuyen/su-dung", json={"hang": "none", "xac_nhan": True})
    assert r_ok.status_code == 200 and r_ok.json()["hang"] == "none"

    # Kể cả khi .env vẫn là 'ghn', trạng thái 'none' trong CSDL KHÔNG fallback về .env
    assert cd.nguon("SHIPPING_PROVIDER") == "csdl"
    assert cd.lay("SHIPPING_PROVIDER") == "none"
    assert shipping_service.hang_van_chuyen_hien_hanh() == "none"
    assert shipping_service.hang_van_chuyen_dang_su_dung() is None

    # Sống qua khởi động lại (nap lại từ kho mã hóa)
    cd._gia_tri.clear()
    cd._meta.clear()
    asyncio.run(cd.nap())
    assert shipping_service.hang_van_chuyen_hien_hanh() == "none"

    # Lỗi giải mã bản ghi SHIPPING_PROVIDER trong CSDL -> hỏng-đóng, không bật nhầm 'ghn' từ .env
    env_vc.kho.dong["SHIPPING_PROVIDER"]["ciphertext"] = b"corrupted"
    asyncio.run(cd.nap())
    assert cd.loi_doc("SHIPPING_PROVIDER") is not None
    assert cd.lay("SHIPPING_PROVIDER") == ""
    assert shipping_service.hang_van_chuyen_dang_su_dung() is None


# ------------------------------------------------------------------ 2. Vòng đời: Sandbox upgrade, kích hoạt GHN, chuyển GHTK, ngừng sử dụng


def test_02_khong_tu_chuyen_sandbox_len_production_va_vong_doi_su_dung_chuyen_ngung(env_vc, monkeypatch):
    """Sandbox cũ bị chặn kích hoạt; chủ động lưu Production + kiểm tra OK -> kích hoạt GHN -> chuyển GHTK -> ngừng sử dụng."""
    c = _client()
    kiem_url_da_goi: list[tuple[str, str]] = []

    async def _mock_kiem_dv(ma, ghi_de):
        url_dung = ghi_de.get("GHN_API_URL" if ma == "ghn" else "GHTK_API_URL") or cd.lay(
            "GHN_API_URL" if ma == "ghn" else "GHTK_API_URL"
        )
        kiem_url_da_goi.append((ma, url_dung))
        return True, f"{ma.upper()} OK ({url_dung})", 12

    monkeypatch.setattr(api_kn, "kiem_dich_vu", _mock_kiem_dv)

    # 1) Chưa đủ cấu hình -> chặn 422
    assert c.put("/api/ket-noi/van-chuyen/su-dung", json={"hang": "ghn", "xac_nhan": True}).status_code == 422

    # 2) Giả lập cấu hình cũ đang ở Sandbox (không có ap_dung_production) -> KHÔNG tự đổi sang Production
    assert c.put(
        "/api/ket-noi/dich-vu/ghn",
        json={"gia_tri": {"GHN_TOKEN": "ghn_sandbox_tok_1111", "GHN_SHOP_ID": "111222"}},
    ).status_code == 200
    assert cd.lay("GHN_API_URL") == cd.GHN_API_URLS[0], "Không được tự chuyển Sandbox sang Production"

    # Kiểm tra kết nối trên Sandbox thành công, nhưng kích hoạt vẫn BỊ CHẶN vì chưa phải Production
    r_k_sb = c.post("/api/ket-noi/dich-vu/ghn/kiem-tra", json={"gia_tri": {}}).json()
    assert r_k_sb["ok"] is True and r_k_sb["da_ghi"] is True
    r_act_sb = c.put("/api/ket-noi/van-chuyen/su-dung", json={"hang": "ghn", "xac_nhan": True})
    assert r_act_sb.status_code == 422 and "Sandbox/Staging" in r_act_sb.text

    # Kiểm tra bằng chế độ Production trên Dashboard khi CSDL vẫn đang Sandbox -> KHÔNG đóng dấu xanh (dung_gia_tri_luu=False)
    r_k_prod_chua_luu = c.post(
        "/api/ket-noi/dich-vu/ghn/kiem-tra",
        json={"gia_tri": {}, "ap_dung_production": True},
    ).json()
    assert r_k_prod_chua_luu["ok"] is True and r_k_prod_chua_luu["dung_gia_tri_luu"] is False
    assert kiem_url_da_goi[-1] == ("ghn", cd.GHN_API_URL_PRODUCTION)

    # 3) Quản trị viên lưu thông tin Production từ Dashboard (ap_dung_production=True) -> URL lên Production, chưa kiểm tra lại -> vẫn CHẶN 422
    assert c.put(
        "/api/ket-noi/dich-vu/ghn",
        json={"gia_tri": {"GHN_TOKEN": "ghn_prod_tok_9999", "GHN_SHOP_ID": "999000"}, "ap_dung_production": True},
    ).status_code == 200
    assert cd.lay("GHN_API_URL") == cd.GHN_API_URL_PRODUCTION
    assert c.put("/api/ket-noi/van-chuyen/su-dung", json={"hang": "ghn", "xac_nhan": True}).status_code == 422

    # 4) Kiểm tra kết nối Production thành công -> KHÔNG tự kích hoạt, nhưng mở khoá nút Sử dụng
    r_k_prod = c.post("/api/ket-noi/dich-vu/ghn/kiem-tra", json={"gia_tri": {}, "ap_dung_production": True}).json()
    assert r_k_prod["ok"] is True and r_k_prod["dung_gia_tri_luu"] is True
    assert shipping_service.hang_van_chuyen_dang_su_dung() is None, "Kiểm tra OK không được tự bật hãng"

    # Chủ động bấm Sử dụng GHN -> 409 cảnh báo Production -> xác nhận -> 200
    r_hoi_ghn = c.put("/api/ket-noi/van-chuyen/su-dung", json={"hang": "ghn"})
    assert r_hoi_ghn.status_code == 409 and r_hoi_ghn.json()["detail"]["loai"] == "kich_hoat"
    assert "Production" in r_hoi_ghn.json()["detail"]["thong_diep"]
    r_bat_ghn = c.put("/api/ket-noi/van-chuyen/su-dung", json={"hang": "ghn", "xac_nhan": True})
    assert r_bat_ghn.status_code == 200 and shipping_service.hang_van_chuyen_dang_su_dung() == "ghn"

    # 5) Cấu hình Production GHTK + kiểm tra OK -> chuyển sang GHTK (409 xác nhận chuyển hãng -> 200)
    assert c.put(
        "/api/ket-noi/dich-vu/ghtk",
        json={"gia_tri": {"GHTK_TOKEN": "ghtk_prod_tok_8888", "GHTK_KHO_ID": "KHO-HCM-01"}, "ap_dung_production": True},
    ).status_code == 200
    assert c.post("/api/ket-noi/dich-vu/ghtk/kiem-tra", json={"gia_tri": {}, "ap_dung_production": True}).json()["ok"] is True
    r_hoi_chuyen = c.put("/api/ket-noi/van-chuyen/su-dung", json={"hang": "ghtk"})
    assert r_hoi_chuyen.status_code == 409 and r_hoi_chuyen.json()["detail"]["loai"] == "chuyen_hang"
    r_chuyen = c.put("/api/ket-noi/van-chuyen/su-dung", json={"hang": "ghtk", "xac_nhan": True})
    assert r_chuyen.status_code == 200 and shipping_service.hang_van_chuyen_dang_su_dung() == "ghtk"

    # 6) Ngừng sử dụng -> không xóa Token/Shop ID GHN hay GHTK
    assert c.put("/api/ket-noi/van-chuyen/su-dung", json={"hang": "none", "xac_nhan": True}).status_code == 200
    assert shipping_service.hang_van_chuyen_dang_su_dung() is None
    assert cd.lay("GHN_TOKEN") == "ghn_prod_tok_9999" and cd.lay("GHN_SHOP_ID") == "999000"
    assert cd.lay("GHTK_TOKEN") == "ghtk_prod_tok_8888" and cd.lay("GHTK_KHO_ID") == "KHO-HCM-01"


# ------------------------------------------------------------------ 3. Chặn tạo vận đơn sai hãng / ngừng sử dụng / lệch vân tay


def test_03_chan_tao_van_don_sai_hang_ngung_su_dung_va_doi_cau_hinh_dong_thoi(env_vc, monkeypatch):
    """Backend chặn tạo vận đơn khi ngừng sử dụng, khi body.hang khác hãng đang dùng, hoặc cấu hình đổi lúc mở hộp thoại."""
    c = _client()
    oid = str(uuid4())
    monkeypatch.setattr(don_kho, "_kiem_don_ghi_duoc", AsyncMock())
    monkeypatch.setattr(don_kho.db, "fetchrow", AsyncMock(return_value={"ma_don": "DH-KN051-01"}))

    class _ConnGia:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def fetchval(self, *_a):
            return True

        async def execute(self, *_a):
            return None

    class _PoolGia:
        def acquire(self):
            return _ConnGia()

    monkeypatch.setattr(don_kho.db, "pool", lambda: _PoolGia())
    monkeypatch.setattr(shipping_service.db, "pool", lambda: _PoolGia())

    da_goi: list[tuple[str, str]] = []

    async def _tao_gia(ma_don, hang):
        da_goi.append((ma_don, hang))
        return CreateWaybillResult(ok=True, ma_van_don=f"{hang.upper()}-001", don_vi=hang)

    monkeypatch.setattr(shipping_service, "tao_van_don_cho_don", _tao_gia)

    # 1) Đang ngừng sử dụng (mock / none) -> CHẶN 409 (kể cả khi client cố truyền hang="ghn")
    assert c.post(f"/api/orders/{oid}/van-don", json={}).status_code == 409
    assert c.post(f"/api/orders/{oid}/van-don", json={"hang": "ghn"}).status_code == 409
    assert da_goi == []

    # 2) Kích hoạt GHN
    asyncio.run(cd.dat_nhom({
        "SHIPPING_PROVIDER": "ghn",
        "GHN_API_URL": cd.GHN_API_URL_PRODUCTION,
        "GHN_TOKEN": "ghn_tok_active_1111",
        "GHN_SHOP_ID": "123456",
    }, sua_boi="qt"))

    # Lấy cấu hình chi tiết cho màn Đơn hàng
    cf = c.get("/api/van-chuyen/cau-hinh?chi_tiet=1").json()
    assert cf["hang"] == "ghn" and cf["that"] is True and cf["san_sang"] is True
    assert "Shop ID 123456" in cf["tai_khoan_tom_tat"]
    assert "ghn_tok_active_1111" not in json.dumps(cf)
    vt_ghn = cf["van_tay_van_hanh"]
    assert len(vt_ghn) == 16

    # Truyền hang="ghtk" để vượt cấu hình đang dùng GHN -> CHẶN 409 sai_hang_van_chuyen
    r_sai_hang = c.post(f"/api/orders/{oid}/van-don", json={"hang": "ghtk"})
    assert r_sai_hang.status_code == 409
    assert r_sai_hang.json()["detail"]["ma_loi"] == "sai_hang_van_chuyen"
    assert da_goi == []

    # Nhân viên mở hộp thoại xác nhận lúc Shop ID 123456 (vt_ghn), quản trị viên vừa đổi sang Shop ID 654321
    asyncio.run(cd.dat("GHN_SHOP_ID", "654321", sua_boi="qt"))
    r_doi = c.post(f"/api/orders/{oid}/van-don", json={"hang": "ghn", "van_tay_van_hanh": vt_ghn})
    assert r_doi.status_code == 409
    assert r_doi.json()["detail"]["ma_loi"] == "cau_hinh_van_chuyen_da_doi"
    assert "654321" in r_doi.json()["detail"]["cau_hinh_moi"]["tai_khoan_tom_tat"]
    assert da_goi == []

    # Xác nhận lại với vân tay mới -> tạo thành công đúng hãng GHN
    vt_moi = r_doi.json()["detail"]["cau_hinh_moi"]["van_tay_van_hanh"]
    r_ok = c.post(f"/api/orders/{oid}/van-don", json={"hang": "ghn", "van_tay_van_hanh": vt_moi})
    assert r_ok.status_code == 200 and r_ok.json()["ma_van_don"] == "GHN-001"
    assert da_goi == [("DH-KN051-01", "ghn")]

    # Kiểm tra hàm tái sử dụng cho AI Agent sau này (`tao_van_don_van_hanh`)
    res_ai_sai = asyncio.run(shipping_service.tao_van_don_van_hanh("DH-KN051-01", hang_yeu_cau="ghtk"))
    assert res_ai_sai.ok is False and res_ai_sai.thong_tin_them["ma_loi"] == "sai_hang_van_chuyen"
    res_ai_ok = asyncio.run(shipping_service.tao_van_don_van_hanh("DH-KN051-01"))
    assert res_ai_ok.ok is True and res_ai_ok.ma_van_don == "GHN-001"


# ------------------------------------------------------------------ 4. Bảo toàn vận đơn lịch sử, webhook & đối soát


def test_04_bao_toan_van_don_lich_su_webhook_va_chan_doi_khong_an_toan(env_vc, monkeypatch):
    """Chuyển sang GHTK hoặc none vẫn tra cứu & nhận webhook GHN cũ; chặn đổi URL/Shop ID/xóa khi có đơn đang giao/đối soát."""
    c = _client()
    asyncio.run(cd.dat_nhom({
        "SHIPPING_PROVIDER": "ghtk",
        "GHN_API_URL": cd.GHN_API_URL_PRODUCTION,
        "GHN_TOKEN": "ghn_lich_su_tok_1234",
        "GHN_SHOP_ID": "777888",
        "GHTK_API_URL": cd.GHTK_API_URL_PRODUCTION,
        "GHTK_TOKEN": "ghtk_tok_9999",
        "GHTK_KHO_ID": "KHO-01",
    }, sua_boi="qt"))

    # 1) Tra cứu vận đơn GHN cũ khi hệ thống đã chuyển sang GHTK -> vẫn gọi GHN provider
    don_ghn = {
        "id": uuid4(),
        "ma_don": "DH-GHN-CU",
        "ma_van_don": "GHN-OLD-999",
        "don_vi_van_chuyen": "ghn",
        "trang_thai": "da_chot",
    }
    monkeypatch.setattr(shipping_service.db, "fetchrow", AsyncMock(return_value=don_ghn))
    monkeypatch.setattr(shipping_service.db, "execute", AsyncMock())
    tra_cuu_ghn = AsyncMock(return_value=TrackingResult(
        ok=True, ma_van_don="GHN-OLD-999", don_vi="ghn",
        trang_thai_noi_bo=InternalShippingStatus.DELIVERING, trang_thai_goc="delivering",
    ))
    monkeypatch.setattr(shipping_service.get_provider("ghn"), "tra_cuu", tra_cuu_ghn)

    kq_tra = asyncio.run(shipping_service.tra_cuu_van_don("GHN-OLD-999"))
    assert kq_tra.ok is True and kq_tra.don_vi == "ghn" and tra_cuu_ghn.await_count == 1

    # 2) Webhook GHN cũ khi hệ thống đã NGỪNG SỬ DỤNG ('none') -> vẫn cập nhật được đơn GHN cũ
    asyncio.run(cd.dat("SHIPPING_PROVIDER", "none", sua_boi="qt"))
    monkeypatch.setattr(shipping_service.db, "log_event", AsyncMock())
    monkeypatch.setattr(shipping_service.db, "fetchrow", AsyncMock(side_effect=[don_ghn, {**don_ghn, "trang_thai_giao_hang": "delivering"}]))
    wh_res = asyncio.run(shipping_service.xu_ly_webhook_van_chuyen(
        "ghn",
        {"OrderCode": "GHN-OLD-999", "ClientOrderCode": "DH-GHN-CU", "Status": "delivering"},
        {},
        query_token="wh_sec_kn051_test_999999",
    ))
    assert wh_res["ok"] is True and wh_res["trang_thai_noi_bo"] == "delivering"

    # 3) Đang có yêu cầu chờ đối soát trên GHN (dang_doi_soat=1) -> CHẶN CỨNG 409 đổi URL/Token/Shop ID
    monkeypatch.setattr(api_kn, "_dem_don_van_chuyen_csdl", AsyncMock(return_value=(1, 0)))
    r_ds = c.put(
        "/api/ket-noi/dich-vu/ghn",
        json={"gia_tri": {"GHN_TOKEN": "ghn_tok_moi_2222"}, "xac_nhan_anh_huong": True},
    )
    assert r_ds.status_code == 409 and r_ds.json()["detail"]["ma_loi"] == "chan_doi_cau_hinh_van_chuyen"

    # 4) Không có đơn đối soát nhưng còn 2 vận đơn đang giao trên GHN (dang_giao=2):
    #    - Đổi Shop ID hoặc API URL -> CHẶN CỨNG 409
    #    - Xoay Token -> yêu cầu xác nhận 409 -> có xac_nhan_anh_huong=True thì cho lưu
    monkeypatch.setattr(api_kn, "_dem_don_van_chuyen_csdl", AsyncMock(return_value=(0, 2)))
    r_shop = c.put(
        "/api/ket-noi/dich-vu/ghn",
        json={"gia_tri": {"GHN_SHOP_ID": "999999"}, "xac_nhan_anh_huong": True},
    )
    assert r_shop.status_code == 409 and r_shop.json()["detail"]["ma_loi"] == "chan_doi_cau_hinh_van_chuyen"

    r_url = c.put(
        "/api/ket-noi/dich-vu/ghn",
        json={"gia_tri": {"GHN_API_URL": cd.GHN_API_URLS[0]}, "xac_nhan_anh_huong": True},
    )
    assert r_url.status_code == 409 and r_url.json()["detail"]["ma_loi"] == "chan_doi_cau_hinh_van_chuyen"

    r_tok_hoi = c.put("/api/ket-noi/dich-vu/ghn", json={"gia_tri": {"GHN_TOKEN": "ghn_tok_xoay_3333"}})
    assert r_tok_hoi.status_code == 409 and r_tok_hoi.json()["detail"]["ma_loi"] == "can_xac_nhan_anh_huong"
    r_tok_ok = c.put(
        "/api/ket-noi/dich-vu/ghn",
        json={"gia_tri": {"GHN_TOKEN": "ghn_tok_xoay_3333"}, "xac_nhan_anh_huong": True},
    )
    assert r_tok_ok.status_code == 200 and cd.lay("GHN_TOKEN") == "ghn_tok_xoay_3333"

    # 5) Xóa khóa bắt buộc khi hãng ĐANG sử dụng -> CHẶN CỨNG 409 chan_xoa_khi_dang_su_dung
    asyncio.run(cd.dat("SHIPPING_PROVIDER", "ghn", sua_boi="qt"))
    monkeypatch.setattr(api_kn, "_dem_don_van_chuyen_csdl", AsyncMock(return_value=(0, 0)))
    r_xoa_active = c.delete("/api/ket-noi/dich-vu/ghn/GHN_TOKEN?xac_nhan_anh_huong=true")
    assert r_xoa_active.status_code == 409 and r_xoa_active.json()["detail"]["ma_loi"] == "chan_xoa_khi_dang_su_dung"


# ------------------------------------------------------------------ 5. Phân quyền RBAC & Giao diện JS (Node)


def test_05_phan_quyen_rbac_va_render_giao_dien_kn05_1(env_vc):
    """Phân quyền cho /ket-noi/van-chuyen/su-dung, /van-chuyen/cau-hinh, /van-don; và render JS không có Sandbox/Mock."""
    nv_don = _client(("don.doc", "don.sua"))
    nv_xem = _client(("cau_hinh.doc", "don.doc"))

    assert nv_don.put("/api/ket-noi/van-chuyen/su-dung", json={"hang": "ghn", "xac_nhan": True}).status_code == 403
    assert nv_xem.put("/api/ket-noi/van-chuyen/su-dung", json={"hang": "none", "xac_nhan": True}).status_code == 403
    assert nv_xem.get("/api/van-chuyen/cau-hinh?chi_tiet=1").status_code == 200
    assert nv_xem.post(f"/api/orders/{uuid4()}/van-don", json={}).status_code == 403

    # Render JS bằng Node với payload thật từ /api/ket-noi (GHN Production OK + Đang sử dụng, GHTK chưa cấu hình)
    node = shutil.which("node")
    assert node, "Cần node"
    admin = _client()
    asyncio.run(cd.dat_nhom({
        "SHIPPING_PROVIDER": "ghn",
        "GHN_API_URL": cd.GHN_API_URL_PRODUCTION,
        "GHN_TOKEN": "ghn_ui_tok_1234",
        "GHN_SHOP_ID": "112233",
    }, sua_boi="qt"))
    env_vc.so_kiem["ghn"] = {
        "ok": True, "chi_tiet": "1 shop · 12ms", "ms": 12,
        "dau_van_tay": kn.dau_van_tay("ghn"), "kiem_boi": "qt", "kiem_luc": None,
    }
    payload = admin.get("/api/ket-noi").json()

    src22 = (ROOT / "dashboard" / "src" / "ket-noi/22-ket-noi-tich-hop.js").read_text(encoding="utf-8")
    src05 = (ROOT / "dashboard" / "src" / "thuong-mai/05-don-kho.js").read_text(encoding="utf-8")
    ma = (
        "const window = { GAN_TAB: {} };\n"
        "const esc = (s) => String(s ?? '').replace(/[&<>\"']/g, (c) => ({'&':'&amp;','<':'&lt;','>':'&gt;','\"':'&quot;',\"'\":'&#39;'}[c]));\n"
        + src22[:src22.index("function knttKenhCu")]
        + f"\nconst d = {json.dumps(payload, ensure_ascii=False)};\n"
        + "console.log(JSON.stringify({ tq: knttTongQuanVanHanh(d.van_hanh), ghn: knttTheDichVu(d.dich_vu[1]), ghtk: knttTheDichVu(d.dich_vu[2]) }));\n"
    )
    r = chay_node(node, ma, capture_output=True, text=True, encoding="utf-8", timeout=15)
    assert r.returncode == 0, r.stderr
    out = json.loads(r.stdout)

    assert "Đơn vị vận chuyển" in out["tq"] and "Vận chuyển mặc định" not in out["tq"]
    assert "Giao Hàng Nhanh (GHN)" in out["tq"]
    assert "Ngừng sử dụng" in out["ghn"] and 'data-kntt-vc-dung="none"' in out["ghn"]
    assert 'data-kntt-khoa="GHN_API_URL"' not in out["ghn"]
    assert "Sử dụng" in out["ghtk"] and "disabled" in out["ghtk"]
    assert 'data-kntt-khoa="GHTK_API_URL"' not in out["ghtk"]
    # Màn Đơn hàng: có hộp thoại xác nhận kèm tên hãng và vân tay, không có bộ chọn hãng theo đơn
    assert "van_tay_van_hanh" in src05 and "Xác nhận tạo vận đơn" in src05
    assert "cau_hinh_van_chuyen_da_doi" in src05
