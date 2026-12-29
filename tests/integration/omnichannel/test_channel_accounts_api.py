"""API quản trị kết nối đa tài khoản."""
from __future__ import annotations

from uuid import UUID, uuid4

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from agent.api.integrations.channel_accounts import get_connection_verifier, get_account_repository, get_account_service, router
from agent.channels.base import ConnectionCheck
from agent.api.routes import nguoi_da_dang_nhap
from tests.conftest import nguoi_thu
from agent.omnichannel.accounts.account_service import ChannelAccountService
from agent.omnichannel.accounts.accounts import AccountStatus, Channel, ChannelAccount
from agent.security.credential_vault import CredentialVault, SealedCredential


class _Repository:
    def __init__(self):
        self.accounts: dict[UUID, ChannelAccount] = {}
        self.secrets: dict[UUID, SealedCredential] = {}

    async def find_by_external(self, channel, external_account_id):
        return next(
            (
                account
                for account in self.accounts.values()
                if account.channel == channel
                and account.external_account_id == external_account_id
            ),
            None,
        )

    async def create(self, account, sealed, *, actor_id):
        self.accounts[account.id] = account
        if sealed:
            self.secrets[account.id] = sealed
        return account

    async def get(self, account_id):
        return self.accounts.get(account_id)

    async def list_for_user(self, user_id, *, is_admin):
        return list(self.accounts.values()) if is_admin else []

    async def has_credentials(self, account_id):
        return account_id in self.secrets

    async def store_credentials(self, account_id, sealed, *, actor_id, trang_thai_moi=None):
        if trang_thai_moi is not None:
            await self.update_status(account_id, trang_thai_moi, actor_id=actor_id)
        self.secrets[account_id] = sealed

    async def update_status(self, account_id, status, *, actor_id):
        old = self.accounts[account_id]
        updated = ChannelAccount(
            id=old.id,
            channel=old.channel,
            display_name=old.display_name,
            external_account_id=old.external_account_id,
            status=status,
            capabilities=old.capabilities,
            metadata=old.metadata,
            is_legacy=old.is_legacy,
        )
        self.accounts[account_id] = updated
        return updated

    async def latest_health(self, account_id):
        return None


def _app(*, logged_in: bool, admin: bool = True):
    app = FastAPI()
    app.include_router(router)
    repository = _Repository()
    vault = CredentialVault({1: bytes.fromhex("01" * 32)}, active_version=1)
    service = ChannelAccountService(repository, vault)
    app.dependency_overrides[get_account_repository] = lambda: repository
    app.dependency_overrides[get_account_service] = lambda: service
    if logged_in:
        # Nhân viên ĐỌC được tài khoản kênh nhưng không sửa, không nối —
        # đúng tập quyền vai trò `Nhân viên` được nạp sẵn ở migration 0019.
        quyen = (("kenh.doc", "kenh.sua", "kenh.noi") if admin
                 else ("kenh.doc",))
        user = nguoi_thu(*quyen, ten="admin" if admin else "staff",
                         id=uuid4(),
                         vai_tro="quan_tri" if admin else "nhan_vien")
        app.dependency_overrides[nguoi_da_dang_nhap] = lambda: user
    return app, repository


def _payload():
    return {
        "channel": "zalo_oa",
        "display_name": "OA Hà Nội",
        "external_account_id": "oa-1",
        "capabilities": {"send_text": True},
        "metadata": {},
        "credentials": {"access_token": "secret-token"},
    }


def test_list_accounts_bat_buoc_dang_nhap():
    app, _ = _app(logged_in=False)

    response = TestClient(app).get("/api/channel-accounts")

    assert response.status_code == 401


def test_admin_tao_account_ma_response_khong_echo_secret():
    app, _ = _app(logged_in=True)

    response = TestClient(app).post("/api/channel-accounts", json=_payload())

    assert response.status_code == 201
    assert response.json()["has_credentials"] is True
    assert "credentials" not in response.json()
    assert "secret-token" not in response.text


def test_nhan_vien_khong_duoc_tao_account():
    app, _ = _app(logged_in=True, admin=False)

    response = TestClient(app).post("/api/channel-accounts", json=_payload())

    assert response.status_code == 403


def test_list_chi_tra_account_repository_cho_phep():
    app, repository = _app(logged_in=True, admin=False)
    repository.accounts[uuid4()] = ChannelAccount(
        id=uuid4(),
        channel=Channel.FACEBOOK,
        display_name="Page không được gán",
        external_account_id="page-1",
        status=AccountStatus.ACTIVE,
        capabilities={},
        metadata={},
        is_legacy=False,
    )

    response = TestClient(app).get("/api/channel-accounts")

    assert response.status_code == 200
    assert response.json() == []


def test_rotate_enable_disable_khong_tra_secret():
    app, _ = _app(logged_in=True)
    client = TestClient(app)
    created = client.post("/api/channel-accounts", json=_payload()).json()
    account_id = created["id"]

    rotated = client.put(
        f"/api/channel-accounts/{account_id}/credentials",
        json={"credentials": {"access_token": "new-secret-token"}},
    )
    enabled = client.post(f"/api/channel-accounts/{account_id}/enable")
    disabled = client.post(f"/api/channel-accounts/{account_id}/disable")

    assert rotated.status_code == 204
    assert "new-secret-token" not in rotated.text
    assert enabled.json()["status"] == "active"
    assert disabled.json()["status"] == "disabled"


def test_health_chua_co_mau_do_tra_null_ro_rang():
    app, _ = _app(logged_in=True)
    client = TestClient(app)
    created = client.post("/api/channel-accounts", json=_payload()).json()

    response = client.get(f"/api/channel-accounts/{created['id']}/health")

    assert response.status_code == 200
    assert response.json() == {"latest": None}


def test_disable_account_khong_co_secret_khong_duoc_bao_co():
    app, _ = _app(logged_in=True)
    client = TestClient(app)
    payload = _payload()
    payload["credentials"] = None
    created = client.post("/api/channel-accounts", json=payload).json()

    response = client.post(f"/api/channel-accounts/{created['id']}/disable")

    assert response.status_code == 200
    assert response.json()["has_credentials"] is False


def test_verify_provider_moi_duoc_bao_san_sang():
    app, _ = _app(logged_in=True)
    client = TestClient(app)
    account_id = client.post("/api/channel-accounts", json=_payload()).json()["id"]

    class Verifier:
        async def verify(self, requested_id, *, actor_id):
            assert str(requested_id) == account_id
            assert actor_id
            return ConnectionCheck(True, "provider.ok", "oa-verified", {"name": "OA Hà Nội"})

    app.dependency_overrides[get_connection_verifier] = lambda: Verifier()
    response = client.post(f"/api/channel-accounts/{account_id}/verify")

    assert response.status_code == 200
    assert response.json() == {
        "ok": True,
        "code": "provider.ok",
        "external_account_id": "oa-verified",
        "detail": {"name": "OA Hà Nội"},
    }


# ------------------------------------------------------------------ lời giải thích đi kèm lần kiểm hỏng
def test_verify_hong_tra_loi_giai_thich_dung_theo_kenh():
    """
    Toast sau "Kiểm tra kết nối" từng ghép câu từ một bảng ở giao diện không
    biết kênh: Telegram mất mạng được bảo đi kiểm "dịch vụ trung gian
    (sidecar)" — thứ chỉ Zalo cá nhân mới có.
    """
    app, _ = _app(logged_in=True)
    client = TestClient(app)
    payload = _payload() | {"channel": "telegram", "external_account_id": None,
                            "credentials": {"bot_token": "123456:AAtoken"}}
    account_id = client.post("/api/channel-accounts", json=payload).json()["id"]

    class Verifier:
        async def verify(self, requested_id, *, actor_id):
            return ConnectionCheck(False, "provider.unreachable",
                                   detail={"error_type": "ConnectTimeout"})

    app.dependency_overrides[get_connection_verifier] = lambda: Verifier()
    d = client.post(f"/api/channel-accounts/{account_id}/verify").json()

    assert d["ok"] is False and d["code"] == "provider.unreachable"
    g = d["giai_thich"]
    assert g["ma"] == "provider.unreachable" and g["tieu_de"]
    assert "sidecar" not in f"{g['nguyen_nhan']} {g['cach_sua']}".lower()
    assert "api.telegram.org" in g["cach_sua"]


# ------------------------------------------------------------------ kênh web: địa chỉ website phải là địa chỉ thật
def _tao_web(goc):
    app, _ = _app(logged_in=True)
    return TestClient(app).post("/api/channel-accounts", json={
        "channel": "webchat", "display_name": "Web", "capabilities": {}, "metadata": {},
        "credentials": {"widget_secret": "x" * 43, "allowed_origins": goc}})


@pytest.mark.parametrize("goc", [
    ["https://thu%20khong%20co%20that%20!!"],   # đúng chuỗi người kiểm thử tạo ra được
    ["https://khongcothat"], ["https://abc!!"], ["https://-shop.vn"], ["https://shop..vn"],
    ["ftp://shop.vn"], ["shop.vn"], ["https://shop.vn/san-pham"], ["https://shop.vn?a=1"],
    ["https://blanica.vn", "rác"], [], "", [""], [123],
])
def test_kenh_web_tu_choi_dia_chi_khong_phai_ten_mien(goc):
    """
    Kênh web chỉ mở trên đúng website khai ở đây. Nhận một chuỗi rác là tạo
    ra kênh "Hoạt động" màu xanh mà không trình duyệt nào khớp được Origin —
    khung chat không bao giờ mở, và không dòng nào báo.
    """
    r = _tao_web(goc)
    assert r.status_code == 422, (goc, r.text)
    assert "website" in r.json()["detail"].lower()


@pytest.mark.parametrize("goc", [
    ["https://blanica.vn"], ["https://shop.com.vn:8443"], ["https://shop.test"],
    ["http://localhost:3000"], ["http://127.0.0.1:8000"], ["http://[::1]:3000"],
    ["https://xn--ca-hng-rta.vn"], ["https://blanica.vn", "https://www.blanica.vn"],
    "https://blanica.vn",
])
def test_kenh_web_nhan_ten_mien_va_dia_chi_thu_noi_bo(goc):
    assert _tao_web(goc).status_code == 201, goc


def test_doi_khoa_kenh_web_cung_kiem_dia_chi_website():
    """Đường sửa khoá là đường người ta dùng để SỬA địa chỉ gõ nhầm — không kiểm thì nhầm lần hai."""
    app, _ = _app(logged_in=True)
    client = TestClient(app)
    tk = client.post("/api/channel-accounts", json={
        "channel": "webchat", "display_name": "Web", "capabilities": {}, "metadata": {},
        "credentials": {"widget_secret": "x" * 43, "allowed_origins": ["https://blanica.vn"]}}).json()["id"]
    r = client.put(f"/api/channel-accounts/{tk}/credentials", json={
        "credentials": {"widget_secret": "x" * 43, "allowed_origins": ["https://khong co that"]}})
    assert r.status_code == 422


# ------------------------------------------------------------------ địa chỉ đích không nhận từ người dùng
@pytest.mark.parametrize("khoa", ["api_base", "oauth_url", "sidecar_url"])
def test_tao_tai_khoan_khong_nhan_dia_chi_dich_trong_credential(khoa):
    """
    Adapter đọc `api_base` / `oauth_url` từ credential để ghim máy giả lúc thử.
    Nhận chúng qua API là cho người có quyền nối kênh trỏ adapter sang máy của
    mình: lần gọi kế tiếp mang theo access token, và lượt làm mới Zalo OA mang
    theo BÍ MẬT ỨNG DỤNG trong header `secret_key` — với ứng dụng dùng chung,
    đó là bí mật của mọi cửa hàng.
    """
    app, _ = _app(logged_in=True)
    r = TestClient(app).post("/api/channel-accounts", json={
        "channel": "zalo_oa", "display_name": "OA", "capabilities": {}, "metadata": {},
        "credentials": {"refresh_token": "r" * 40, khoa: "https://ke-xau.example"}})

    assert r.status_code == 422, r.text
    assert khoa in r.text and "máy chủ" in r.text


@pytest.mark.parametrize("giu", [False, True])
def test_doi_khoa_khong_nhan_dia_chi_dich_ke_ca_khi_giu_phan_con_lai(giu):
    """
    `giu_phan_con_lai` gộp với khoá ĐANG LƯU. Không chặn thì chỉ cần gửi mỗi
    `api_base` là giữ nguyên token cũ (thứ người gửi không đọc được) và đổi nơi
    nó được gửi tới.
    """
    app, _ = _app(logged_in=True)
    client = TestClient(app)
    tk = client.post("/api/channel-accounts", json={
        "channel": "webchat", "display_name": "Web", "capabilities": {}, "metadata": {},
        "credentials": {"widget_secret": "x" * 43, "allowed_origins": ["https://blanica.vn"]}}).json()["id"]

    r = client.put(f"/api/channel-accounts/{tk}/credentials", json={
        "credentials": {"api_base": "https://ke-xau.example"}, "giu_phan_con_lai": giu})

    assert r.status_code == 422, r.text
    assert "api_base" in r.text
