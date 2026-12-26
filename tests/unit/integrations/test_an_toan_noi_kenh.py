"""
Ba lỗ hổng ở luồng nối kênh, tìm ra trong lượt rà bảo mật 14.12.2026.

1. Đổi mã OAuth của Meta thất bại thì ngoại lệ httpx kèm URL ĐẦY ĐỦ, và URL
   ấy mang `client_secret` (hoặc token người dùng). Chuỗi đi thẳng vào bảng
   `events` — sống lâu hơn một dòng log và theo cả vào bản sao lưu. Bộ che
   của màn nhật ký không cứu được: nó che lúc HIỆN, dữ liệu gốc vẫn còn.
2. Các đường Zalo cá nhân chỉ hỏi "có quyền không", không hỏi "kênh này có
   giao cho người này không".
3. Tên Zalo OA do người ngoài đặt, được ghép thẳng vào HTML trên origin của
   dashboard — nơi trình duyệt đang giữ phiên đăng nhập.

Không đường nào nổ ra lỗi, nên không có test thì không ai biết.
"""
from __future__ import annotations

import asyncio
import inspect
import json
from types import SimpleNamespace
from uuid import UUID, uuid4

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from agent.api.integrations import channel_accounts as ca
from agent.api.integrations import oauth_meta as om
from agent.api.integrations import oauth_zalo_oa as oz
from agent.api.phu_thuoc import nguoi_da_dang_nhap
from agent.omnichannel.accounts.accounts import Channel
from tests.conftest import nguoi_thu

UID = "00000000-0000-0000-0000-000000000001"
# Chuỗi giả, dựng lúc chạy để bộ quét bí mật không tưởng là khoá thật.
KHOA_GIA = "khoa-ung-dung-" + "s" * 20
TOKEN_GIA = "token-nguoi-dung-" + "t" * 60
MA_GIA = "ma-cap-quyen-" + "c" * 20


# ---------------- 1. bí mật không vào bảng events ----------------

def _goi_callback_meta(monkeypatch, tra_loi) -> list[tuple[str, dict]]:
    """Chạy callback thật với Graph giả, trả các sự kiện đã ghi."""
    su_kien: list[tuple[str, dict]] = []

    async def _ghi(kind, **kw):
        su_kien.append((kind, kw))

    async def _dong_bo(**_kw):
        return None

    that = httpx.AsyncClient
    monkeypatch.setattr(om.db, "log_event", _ghi)
    monkeypatch.setattr(om.cau_hinh_dong, "dong_bo", _dong_bo)
    monkeypatch.setattr(om, "_app_id_va_secret", lambda: ("123", KHOA_GIA))
    monkeypatch.setattr(om, "_dia_chi_quay_ve", lambda: "https://x.vn/cb")
    monkeypatch.setattr(
        om.httpx, "AsyncClient",
        lambda **kw: that(transport=httpx.MockTransport(tra_loi), **kw))

    app = FastAPI()
    app.include_router(om.router)
    tra = TestClient(app).get(
        "/api/connect/meta/callback",
        params={"code": MA_GIA, "state": om._KHO_STATE.tao(UID)})
    assert "Không lấy được danh sách Trang" in tra.text
    for bi_mat in (KHOA_GIA, TOKEN_GIA, MA_GIA):
        assert bi_mat not in tra.text
    return su_kien


def _tu_choi_doi_ma(request: httpx.Request) -> httpx.Response:
    return httpx.Response(400, json={"error": {"code": 101, "message": "x"}})


def _tu_choi_danh_sach(request: httpx.Request) -> httpx.Response:
    if request.url.path.endswith("/oauth/access_token"):
        return httpx.Response(200, json={"access_token": TOKEN_GIA})
    return httpx.Response(403, json={"error": {"code": 190}})


@pytest.mark.parametrize(("tra_loi", "ma_http", "ma_graph"), [
    (_tu_choi_doi_ma, "400", "101"), (_tu_choi_danh_sach, "403", "190"),
])
def test_meta_tu_choi_thi_nhat_ky_khong_co_bi_mat(monkeypatch, tra_loi, ma_http, ma_graph):
    (kind, chi_tiet), = _goi_callback_meta(monkeypatch, tra_loi)
    assert kind == "oauth.meta.loi"
    chuoi = json.dumps(chi_tiet, ensure_ascii=False)
    # Kiểm cả MẨU đầu: bản cũ cắt 200 ký tự, nên bí mật lọt ra có thể cụt.
    for bi_mat in (KHOA_GIA, TOKEN_GIA, MA_GIA):
        assert bi_mat[:16] not in chuoi
    # Che mà mất luôn lý do thì người vận hành lại phải đoán.
    assert ma_http in chuoi and ma_graph in chuoi


def test_mo_ta_loi_van_giu_ly_do_khi_khong_phai_loi_http():
    assert om._mo_ta_loi(ValueError("Meta không trả access_token")) == (
        "ValueError: Meta không trả access_token")


def test_mo_ta_loi_che_ca_chuoi_la():
    ra = om._mo_ta_loi(RuntimeError(f"hỏng ở https://g/x?access_token={TOKEN_GIA}"))
    assert TOKEN_GIA[:16] not in ra and "RuntimeError" in ra


def test_doc_dang_ky_webhook_that_bai_khong_lo_khoa_app(monkeypatch):
    """Lệnh `noi_lai_facebook` chạy tay: ngoại lệ lọt ra là in lên terminal."""
    from agent.channels import webhook_app_meta as wa

    monkeypatch.setattr(wa, "_app_id_va_secret", lambda: ("123", KHOA_GIA))

    async def _chay():
        async with httpx.AsyncClient(transport=httpx.MockTransport(_tu_choi_doi_ma)) as c:
            await wa.doc_hien_tai(c)

    with pytest.raises(RuntimeError) as loi:
        asyncio.run(_chay())
    assert KHOA_GIA not in str(loi.value) and "400" in str(loi.value)


# ---------------- 2. đường Zalo cá nhân theo phạm vi kênh ----------------

class _Kho:
    """`get` thấy mọi kênh; `list_for_user` chỉ trả kênh được giao."""

    def __init__(self, tai_khoan, duoc_giao: bool) -> None:
        self.tai_khoan, self.duoc_giao = tai_khoan, duoc_giao

    async def get(self, _id):
        return self.tai_khoan

    async def list_for_user(self, user_id, *, is_admin):
        assert user_id == UUID(UID)
        return [self.tai_khoan] if (is_admin or self.duoc_giao) else []


DUONG = [("post", "zalo-personal/qr", "kenh.noi"),
         ("post", "zalo-personal/restore", "kenh.noi"),
         ("get", "zalo-personal/status", "kenh.doc"),
         ("get", "co-xoa-duoc", "kenh.doc")]


def _goi_kenh(monkeypatch, cach, duong, *quyen, duoc_giao):
    tk = SimpleNamespace(id=uuid4(), channel=Channel.ZALO_PERSONAL)
    da_cham: list[str] = []

    class _Adapter:
        async def start_qr(self):
            da_cham.append("qr")
            return {"ok": True}

        async def restore_session(self, _phien):
            da_cham.append("restore")
            return {"ok": True}

        async def status(self):
            da_cham.append("status")
            return {"ok": True}

        async def aclose(self):
            return None

    class _Nap:
        def __init__(self, *_a):
            pass

        async def load(self, _id):
            return {"session": {"a": 1}}

    async def _dang_giu(_id):
        da_cham.append("dang_giu")
        return []

    monkeypatch.setattr(ca, "parse_master_keys", lambda _k: {})
    monkeypatch.setattr(ca, "CredentialVault", lambda *_a, **_k: None)
    monkeypatch.setattr(ca, "VaultCredentialLoader", _Nap)
    monkeypatch.setattr(ca, "bo_sung_bi_mat_may_chu", lambda _k, c: c)
    monkeypatch.setattr(ca, "ZaloPersonalAdapter", lambda **_k: _Adapter())
    monkeypatch.setattr(ca, "_dang_giu", _dang_giu)

    app = FastAPI()
    app.include_router(ca.router)
    app.dependency_overrides[nguoi_da_dang_nhap] = lambda: nguoi_thu(*quyen, id=UID)
    app.dependency_overrides[ca.get_account_repository] = lambda: _Kho(tk, duoc_giao)
    tra = getattr(TestClient(app), cach)(f"/api/channel-accounts/{tk.id}/{duong}")
    return tra, da_cham


@pytest.mark.parametrize(("cach", "duong", "quyen"), DUONG)
def test_kenh_khong_duoc_giao_la_404_va_khong_cham_sidecar(monkeypatch, cach, duong, quyen):
    """404 chứ không 403: 403 là xác nhận mã tài khoản đó có thật."""
    tra, da_cham = _goi_kenh(monkeypatch, cach, duong, quyen, duoc_giao=False)
    assert tra.status_code == 404
    assert da_cham == []


@pytest.mark.parametrize(("cach", "duong", "quyen"), DUONG)
def test_kenh_duoc_giao_van_dung_duoc(monkeypatch, cach, duong, quyen):
    tra, da_cham = _goi_kenh(monkeypatch, cach, duong, quyen, duoc_giao=True)
    assert tra.status_code in (200, 202) and len(da_cham) == 1


@pytest.mark.parametrize(("cach", "duong", "quyen"), DUONG)
def test_nguoi_quan_ly_kenh_khong_can_duoc_giao(monkeypatch, cach, duong, quyen):
    """Người có `kenh.sua` vừa tạo kênh xong phải quét được QR ngay."""
    tra, da_cham = _goi_kenh(monkeypatch, cach, duong, quyen, "kenh.sua", duoc_giao=False)
    assert tra.status_code in (200, 202) and len(da_cham) == 1


def test_moi_route_zalo_ca_nhan_deu_qua_chot_pham_vi():
    """Route thêm sau mà mở thẳng adapter là lỗ hổng cũ quay lại."""
    cac_route = [r.endpoint for r in ca.router.routes if "zalo-personal" in r.path]
    assert len(cac_route) >= 3
    for ham in cac_route:
        nguon = inspect.getsource(ham)
        assert "_zalo_personal_cho_nguoi(" in nguon, ham.__name__
        assert "_zalo_personal_adapter(" not in nguon, ham.__name__


def test_viec_nen_goi_dung_chu_ky():
    """
    Bộ giữ phiên trong `main.py` gọi từ một hàm không chú thích kiểu nên mypy
    bỏ qua. Lệch chữ ký là phiên Zalo đứt mà không ai dựng lại.
    """
    inspect.signature(ca._zalo_personal_adapter).bind(uuid4(), object())


# ---------------- 3. tên OA không thành mã chạy ----------------

@pytest.mark.parametrize("moi", [True, False])
def test_ten_oa_duoc_thoat_truoc_khi_vao_trang(monkeypatch, moi):
    ten_doc = "<img src=x onerror=alert(1)>\"'"

    async def _tra(gt):
        return gt

    monkeypatch.setattr(oz, "_app_id_va_secret", lambda: ("a", "b"))
    monkeypatch.setattr(oz, "_goc_cong_khai", lambda: "https://x.vn")
    monkeypatch.setattr(oz.cau_hinh_dong, "dong_bo", lambda **_k: _tra(None))
    monkeypatch.setattr(oz, "_doi_token", lambda *_a: _tra(
        {"access_token": "at", "refresh_token": "rt"}))
    monkeypatch.setattr(oz, "_ho_so_oa", lambda _t: _tra({"oa_id": "1", "name": ten_doc}))
    monkeypatch.setattr(oz, "_luu_tai_khoan", lambda **_k: _tra((uuid4(), moi)))
    monkeypatch.setattr(oz.db, "log_event", lambda *_a, **_k: _tra(None))

    from agent.api import phu_thuoc

    app = FastAPI()
    app.include_router(oz.router)
    # Trang kết quả chỉ hiện cho đúng người đã bắt đầu lượt nối.
    app.dependency_overrides[phu_thuoc.nguoi_neu_co] = lambda: {"id": UID}
    state, _ = oz._KHO.tao(UID)
    tra = TestClient(app).get("/api/connect/zalo-oa/callback",
                              params={"code": "c", "state": state})
    assert tra.status_code == 200
    assert "<img" not in tra.text
    assert "&lt;img src=x onerror=alert(1)&gt;" in tra.text
