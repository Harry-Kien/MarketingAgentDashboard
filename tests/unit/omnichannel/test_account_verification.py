from __future__ import annotations

import asyncio
from dataclasses import replace
from uuid import uuid4

from agent.channels.base import ConnectionCheck
from agent.omnichannel.accounts.account_verification import NativeConnectionVerifier
from agent.omnichannel.accounts.accounts import AccountStatus, Channel, ChannelAccount


class _Repository:
    def __init__(self, account):
        self.account = account
        self.health = []
        self.identities = []
        self.statuses = []

    async def get(self, account_id):
        return self.account if account_id == self.account.id else None

    async def record_health(self, account_id, **kwargs):
        self.health.append((account_id, kwargs))

    async def bind_external_identity(self, account_id, external_id, *, actor_id):
        self.identities.append((account_id, external_id, actor_id))

    async def update_status(self, account_id, status, *, actor_id):
        self.statuses.append((account_id, status, actor_id))
        self.account = replace(self.account, status=status)
        return self.account

    async def update_status_tru_khi_da_tat(self, account_id, status, *, actor_id):
        # Như câu UPDATE thật: điều kiện xét trên trạng thái HIỆN TẠI của kho,
        # không phải bản người gọi đã đọc từ trước.
        if self.account.status == AccountStatus.DISABLED:
            return None
        return await self.update_status(account_id, status, actor_id=actor_id)


class _Adapter:
    def __init__(self, result):
        self.result = result
        self.closed = False

    async def verify_connection(self):
        return self.result

    async def aclose(self):
        self.closed = True


def _account():
    return ChannelAccount(
        id=uuid4(), channel=Channel.FACEBOOK, display_name="Page Hà Nội",
        external_account_id="pending:test", status=AccountStatus.PENDING,
        capabilities={}, metadata={}, is_legacy=False,
    )


def test_verify_thanh_cong_moi_bind_identity_va_active():
    account = _account()
    repository = _Repository(account)
    adapter = _Adapter(ConnectionCheck(True, "provider.ok", "page-123", {"name": "Page"}))
    actor = uuid4()
    verifier = NativeConnectionVerifier(repository, lambda _account: adapter)

    result = asyncio.run(verifier.verify(account.id, actor_id=actor))

    assert result.ok is True
    assert repository.identities == [(account.id, "page-123", actor)]
    assert repository.statuses[-1][1] == AccountStatus.ACTIVE
    assert repository.health[-1][1]["status"] == AccountStatus.ACTIVE
    assert adapter.closed is True


def test_verify_that_bai_degraded_va_khong_bind_identity():
    account = _account()
    repository = _Repository(account)
    adapter = _Adapter(ConnectionCheck(False, "provider.unauthorized", None, {}))
    verifier = NativeConnectionVerifier(repository, lambda _account: adapter)

    result = asyncio.run(verifier.verify(account.id, actor_id=uuid4()))

    assert result.ok is False
    assert repository.identities == []
    assert repository.statuses[-1][1] == AccountStatus.REAUTH_REQUIRED
    assert repository.health[-1][1]["code"] == "provider.unauthorized"
    assert adapter.closed is True


def test_chuong_bao_kenh_can_xac_thuc_noi_loi_nguoi_doc_duoc_khong_chi_ma_tho(monkeypatch):
    """
    Chuông là thứ nhân viên trực nhìn thấy đầu tiên khi một kênh rớt. Thân
    chuông từng là nguyên cái mã (`provider.unauthorized`) — không ai ngoài
    người viết mã biết phải làm gì, và kênh cứ thế nằm chết.
    """
    from agent import db
    from agent.operations import thong_bao_noi_bo

    da_bao: list[dict] = []

    async def bao(account_id, **kw):
        da_bao.append(kw)
        return 1

    monkeypatch.setattr(db, "_pool", object())
    monkeypatch.setattr(thong_bao_noi_bo, "bao_kenh_can_xac_thuc", bao)
    account = replace(_account(), channel=Channel.WHATSAPP, status=AccountStatus.ACTIVE,
                      external_account_id="wa-1")
    repository = _Repository(account)
    adapter = _Adapter(ConnectionCheck(False, "provider.unauthorized", None, {}))
    verifier = NativeConnectionVerifier(repository, lambda _account: adapter)

    asyncio.run(verifier.verify(account.id, actor_id=uuid4()))

    assert repository.statuses[-1][1] == AccountStatus.REAUTH_REQUIRED
    ly_do = da_bao[-1]["ly_do"]
    assert ly_do != "provider.unauthorized", "thân chuông chỉ là cái mã"
    # Lời đúng theo KÊNH: WhatsApp không đăng nhập Facebook, nó dán lại token.
    assert "access token" in ly_do.lower() and "đăng nhập facebook" not in ly_do.lower()
    assert "provider.unauthorized" in ly_do, "mã vẫn phải còn ở cuối để người hỗ trợ tra"


def test_goi_y_cua_chuong_dung_theo_kenh():
    from agent.operations import thong_bao_noi_bo as tb

    wa = tb.huong_dan_thong_bao("kenh_can_xac_thuc", "whatsapp")
    zalo = tb.huong_dan_thong_bao("kenh_can_xac_thuc", "zalo_personal")

    # Một câu chung "xác thực lại hoặc quét QR" bảo người dùng WhatsApp đi tìm
    # một mã QR không tồn tại.
    assert "access token" in wa and "QR" not in wa
    assert "QR" in zalo
    assert tb.huong_dan_thong_bao("viec_qua_han", "whatsapp") == tb._HUONG_DAN["viec_qua_han"]
    assert tb.huong_dan_thong_bao("kenh_can_xac_thuc", None)      # không rõ kênh vẫn có lời


# ------------------------------------------------ kênh ĐÃ TẮT thì vẫn tắt

def _da_tat():
    return replace(_account(), status=AccountStatus.DISABLED, external_account_id="page-123")


def test_kiem_tra_ket_noi_KHONG_bat_lai_kenh_da_tat():
    """
    "Kiểm tra kết nối" là phép ĐO, không phải lệnh bật. Trước đây đo xong là
    ghi luôn trạng thái mới: kênh quản trị đã tắt chạy lại sau một cú bấm, và
    hạn mức gói vượt được bằng tắt A → tạo C → kiểm tra A (đường Bật thì có
    hỏi hạn mức, đường này thì không).
    """
    account = _da_tat()
    repository = _Repository(account)
    verifier = NativeConnectionVerifier(
        repository, lambda _a: _Adapter(ConnectionCheck(True, "provider.ok", "page-123", {})))

    result = asyncio.run(verifier.verify(account.id, actor_id=uuid4()))

    assert result.ok is True
    assert repository.statuses == [], "kênh đã tắt bị bật lại bằng phép kiểm tra"
    # Kết quả đo vẫn được ghi: lúc quản trị bấm Bật, `enable_account` đọc nó.
    assert repository.health[-1][1]["status"] == AccountStatus.ACTIVE


def test_kiem_tra_ket_noi_hong_cung_khong_doi_trang_thai_kenh_da_tat():
    """`degraded`/`reauth_required` cũng là "không tắt" — vẫn tính vào hạn mức."""
    account = _da_tat()
    repository = _Repository(account)
    verifier = NativeConnectionVerifier(
        repository, lambda _a: _Adapter(ConnectionCheck(False, "provider.unauthorized", None, {})))

    asyncio.run(verifier.verify(account.id, actor_id=uuid4()))

    assert repository.statuses == []
    assert repository.health[-1][1]["status"] == AccountStatus.REAUTH_REQUIRED


def test_sidecar_bao_song_KHONG_bat_lai_tai_khoan_zalo_da_tat(monkeypatch):
    """Nhịp `health` của sidecar chạy mỗi phút: nó không được là công tắc bật kênh."""
    import json
    from types import SimpleNamespace

    from agent.api.integrations import zalo_personal_webhook as zw

    account = replace(_da_tat(), channel=Channel.ZALO_PERSONAL)
    repository = _Repository(account)

    class _Loader:
        async def load(self, account_id):
            return {"sidecar_secret": "s" * 32}

    class _Req:
        url = SimpleNamespace(path="/webhook/native/zalo-personal/x")
        headers: dict = {}

        async def body(self):
            return json.dumps({"event": "health",
                               "data": {"status": "connected", "own_id": "page-123"}}).encode()

    da_ghi_ket_noi_lai: list = []

    async def _khong_ghi(*a, **k):
        da_ghi_ket_noi_lai.append(k)
        return True

    monkeypatch.setattr(zw, "PostgresAccountRepository", lambda: repository)
    monkeypatch.setattr(zw, "_vault_loader", lambda _r: _Loader())
    monkeypatch.setattr(zw, "bo_sung_bi_mat_may_chu", lambda _kenh, c: c)
    monkeypatch.setattr(zw, "verify_sidecar_callback", lambda *a: True)
    monkeypatch.setattr(zw, "_ghi_su_kien_ket_noi_lai", _khong_ghi)
    monkeypatch.setattr(zw.db, "_pool", None, raising=False)

    kq = asyncio.run(zw.zalo_personal_callback(account.id, _Req(), SimpleNamespace()))

    assert kq["ok"] is True
    assert repository.statuses == [], "tài khoản Zalo đã tắt bị nhịp sức khoẻ bật lại"
    # Nhật ký không được nói "đã kết nối lại, trạng thái active" cho một tài
    # khoản vẫn đang tắt — người rà sự cố đọc nhật ký sẽ tin kênh đang chạy.
    assert da_ghi_ket_noi_lai == [] and kq["reconnected_logged"] is False
    assert repository.health[-1][1]["status"] == AccountStatus.ACTIVE


def test_quan_tri_tat_kenh_GIUA_luc_dang_kiem_tra_thi_kenh_van_tat():
    """
    Phép kiểm gọi ra nhà cung cấp mất vài giây. Quản trị bấm Tắt trong lúc ấy:
    bản tài khoản phép kiểm đang cầm vẫn ghi `pending`, và ghi kết quả theo
    bản ấy là bật lại kênh vừa tắt. Chốt phải xét trạng thái lúc GHI.
    """
    account = _account()
    repository = _Repository(account)

    class _AdapterCham(_Adapter):
        async def verify_connection(self):
            repository.account = replace(repository.account, status=AccountStatus.DISABLED)
            return self.result

    adapter = _AdapterCham(ConnectionCheck(True, "provider.ok", "page-123", {}))
    verifier = NativeConnectionVerifier(repository, lambda _a: adapter)

    asyncio.run(verifier.verify(account.id, actor_id=uuid4()))

    assert repository.account.status == AccountStatus.DISABLED
    assert repository.statuses == []


def test_verify_zalo_reauth_khong_ha_ve_degraded_khi_sidecar_chi_bao_not_connected():
    account = ChannelAccount(
        id=uuid4(), channel=Channel.ZALO_PERSONAL, display_name="Hoài Bảo",
        external_account_id="139362973678682022", status=AccountStatus.REAUTH_REQUIRED,
        capabilities={}, metadata={}, is_legacy=False,
    )
    repository = _Repository(account)
    adapter = _Adapter(ConnectionCheck(False, "provider.not_connected", None, {"status": "disconnected"}))
    verifier = NativeConnectionVerifier(repository, lambda _account: adapter)

    result = asyncio.run(verifier.verify(account.id, actor_id=uuid4()))

    assert result.ok is False
    assert repository.account.status == AccountStatus.REAUTH_REQUIRED
    assert repository.health[-1][1]["status"] == AccountStatus.REAUTH_REQUIRED
    assert repository.health[-1][1]["code"] == "zalo_personal.can_quet_lai"


def test_callback_message_va_session_bo_qua_khi_tai_khoan_zalo_da_tat(monkeypatch):
    """Tài khoản đã chủ động tạm ngắt không nhận tin khách và không bị ghi đè phiên trong Vault."""
    import json
    from types import SimpleNamespace

    from agent.api.integrations import zalo_personal_webhook as zw

    account = replace(_da_tat(), channel=Channel.ZALO_PERSONAL)
    repository = _Repository(account)
    stored: list = []

    class _Loader:
        async def load(self, account_id):
            return {"sidecar_secret": "s" * 32, "session": {"cookie": "cu"}}

        async def store_rotated(self, account_id, creds):
            stored.append(creds)

    def _req(payload: dict):
        class _R:
            url = SimpleNamespace(path="/webhook/native/zalo-personal/x")
            headers: dict = {}

            async def body(self):
                return json.dumps(payload).encode()
        return _R()

    monkeypatch.setattr(zw, "PostgresAccountRepository", lambda: repository)
    monkeypatch.setattr(zw, "_vault_loader", lambda _r: _Loader())
    monkeypatch.setattr(zw, "bo_sung_bi_mat_may_chu", lambda _kenh, c: c)
    monkeypatch.setattr(zw, "verify_sidecar_callback", lambda *a: True)

    kq_msg = asyncio.run(zw.zalo_personal_callback(
        account.id, _req({"event": "message", "data": {"msg_id": "1", "text": "hi"}}), SimpleNamespace(),
    ))
    kq_ses = asyncio.run(zw.zalo_personal_callback(
        account.id, _req({"event": "session", "data": {"cookie": "moi"}}), SimpleNamespace(),
    ))
    assert kq_msg == {"ok": True, "skipped": "disabled"}
    assert kq_ses == {"ok": True, "ignored": "disabled"}
    assert stored == []
    assert repository.statuses == []
