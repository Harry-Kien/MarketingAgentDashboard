"""
Telegram được NỐI vào hệ thống ở mọi chỗ một kênh phải có mặt.

Adapter viết đúng mà quên một chỗ nối thì kênh hỏng im lặng: quên vòng nền là
không tin nào vào; quên bộ xác minh là nút "Kiểm tra kết nối" luôn đỏ; quên
bảng giải thích là người trực nhận một mã kỹ thuật. Tệp này giữ từng chỗ nối.

Hai ca cuối canh một lỗi CÓ TỪ TRƯỚC, lộ ra khi làm kênh này: adapter của
tài khoản được nhớ lại vô thời hạn, nên dán token mới xong hệ thống vẫn GỬI
bằng token cũ tới khi khởi động lại — trong khi nút xác minh (dựng adapter
mới) thì báo xanh.
"""
from __future__ import annotations

import asyncio
import re
import uuid
from pathlib import Path

import pytest

from agent.channels import factory, registry
from agent.channels.telegram import TelegramAdapter
from agent.omnichannel.accounts.accounts import AccountStatus, Channel, ChannelAccount

ROOT = Path(__file__).resolve().parents[3]
TOKEN = "123456789:AAExampleTokenKhongCoThat_abcdefghijklmno"


def _tai_khoan(kenh: Channel = Channel.TELEGRAM) -> ChannelAccount:
    return ChannelAccount(
        id=uuid.uuid4(), channel=kenh, display_name="Bot thử",
        external_account_id="pending:x", status=AccountStatus.ACTIVE,
        capabilities={}, metadata={}, is_legacy=False)


class _Kho:
    def __init__(self, tk):
        self.tk = tk

    async def get(self, account_id):
        return self.tk


class _KhoKhoa:
    def __init__(self, gia_tri):
        self.gia_tri = gia_tri

    async def load(self, account_id):
        return self.gia_tri

    async def store_rotated(self, account_id, payload):
        return None


# ------------------------------------------------------------------ dựng adapter

def test_kenh_telegram_co_trong_danh_muc_va_bo_tao_adapter():
    assert Channel("telegram") is Channel.TELEGRAM
    assert factory._NATIVE_ADAPTERS[Channel.TELEGRAM] is TelegramAdapter


def test_bo_tao_dung_adapter_telegram_tu_tai_khoan():
    tk = _tai_khoan()
    ad = asyncio.run(factory.AccountAdapterFactory(
        _Kho(tk), _KhoKhoa({"bot_token": TOKEN})).create(tk.id))
    assert isinstance(ad, TelegramAdapter) and ad.account_id == tk.id


@pytest.mark.parametrize("kenh", list(factory._NATIVE_ADAPTERS), ids=lambda k: k.value)
def test_bo_xac_minh_dung_duoc_moi_kenh_ma_bo_tao_dung_duoc(kenh, monkeypatch):
    """
    Trước đây hai nơi này giữ HAI danh sách kênh chép tay. Thêm kênh vào một
    nơi mà quên nơi kia là kênh gửi nhận được nhưng nút xác minh luôn báo
    "connector này không hỗ trợ" — hoặc ngược lại.
    """
    from agent.omnichannel.accounts.account_verification import NativeVerificationAdapterFactory

    monkeypatch.setattr(factory, "bo_sung_bi_mat_may_chu", lambda kenh, gia_tri: dict(gia_tri))
    tk = _tai_khoan(kenh)
    khoa = {"bot_token": TOKEN, "access_token": "T", "app_secret": "S", "app_id": "1",
            "secret_key": "K", "refresh_token": "R", "sidecar_url": "http://127.0.0.1:3210",
            "sidecar_secret": "x" * 32}
    ad = asyncio.run(NativeVerificationAdapterFactory(_KhoKhoa(khoa))(tk))
    try:
        assert type(ad) is factory._NATIVE_ADAPTERS[kenh]
    finally:
        asyncio.run(ad.aclose())


def test_vong_keo_tin_duoc_dung_luc_khoi_dong():
    """Không có dòng này thì kênh nối xong, xác minh xanh, và không tin nào vào."""
    ma = (ROOT / "agent" / "main.py").read_text(encoding="utf-8")
    assert re.search(r"_nen\(\s*vong_nhan_tin_telegram\(", ma)


# ------------------------------------------------------------------ nhãn và lời giải thích

def test_telegram_co_ten_o_moi_bang_nhan():
    from agent.api.integrations.ket_noi_tich_hop import PLUGIN_MO_TA
    from agent.core import nen_tang
    from agent.operations import thong_bao_noi_bo

    assert nen_tang.TEN_NEN_TANG["telegram"] == "Telegram"
    assert "telegram" in nen_tang.THU_TU_NEN_TANG
    assert nen_tang.chuan_hoa_nen_tang("Telegram") == "telegram"
    assert thong_bao_noi_bo.TEN_KENH["telegram"] == "Telegram"
    mo_ta = PLUGIN_MO_TA["telegram"]
    assert "BotFather" in mo_ta["cach_noi"]
    # Kéo tin: không có địa chỉ webhook nào để người dùng phải dán.
    assert mo_ta["webhook"]() is None


@pytest.mark.parametrize("ma", [
    "telegram.token_sai_dang", "telegram.trung_nguoi_nhan", "telegram.ready"])
def test_ma_suc_khoe_cua_telegram_co_loi_giai_thich_rieng(ma):
    from agent.omnichannel.accounts import giai_thich_loi_kenh as g

    assert ma in g.BANG, f"{ma} chưa có lời giải thích — người trực chỉ thấy mã kỹ thuật"


def test_token_hong_thi_chi_dung_cho_lay_token_moi():
    from agent.omnichannel.accounts import giai_thich_loi_kenh as g

    cach = g.tra("provider.unauthorized", kenh="telegram").cach_sua
    assert "BotFather" in cach


def test_su_kien_cua_vong_keo_tin_co_ten_tieng_viet():
    from agent.audit import nhat_ky_nhan

    ma = (ROOT / "agent/omnichannel/accounts/telegram_nhan_tin.py").read_text(encoding="utf-8")
    cac_loai = set(re.findall(r"['\"](telegram\.[a-z_]+)['\"]", ma)) - {
        "telegram.ready", "telegram.trung_nguoi_nhan",
        "telegram.vong_keo_vo"}                              # mã sức khoẻ, không phải sự kiện
    assert cac_loai >= {"telegram.token_hong", "telegram.tin_bi_bo", "telegram.nhan_tin_loi"}
    for loai in cac_loai:
        assert loai in nhat_ky_nhan.SU_KIEN, loai


# ------------------------------------------------------------------ token không rò

def test_bo_che_nhat_ky_che_token_nam_trong_duong_dan():
    from agent import nhat_ky

    ra = nhat_ky.che(f"HTTP Request: POST https://api.telegram.org/bot{TOKEN}/getUpdates")
    assert TOKEN not in ra and TOKEN.split(":")[1] not in ra
    assert "/getUpdates" in ra, "che bí mật, giữ phần nói được nó gọi đi đâu"
    # Chữ thường có "bot" không được bị che nhầm.
    assert nhat_ky.che("robot 12345: xin chào") == "robot 12345: xin chào"


def test_link_tai_tep_ghi_nhat_ky_khong_mang_token():
    from agent.omnichannel.media import media

    ra = media.an_url(f"https://api.telegram.org/file/bot{TOKEN}/photos/file_1.jpg")
    assert TOKEN.split(":")[1] not in ra
    assert ra.endswith("/photos/file_1.jpg")


# ------------------------------------------------------------------ đổi token

class _AdapterGia:
    DUNG_LAI_KHI_DOI_KHOA = True

    def __init__(self):
        self.da_dong = False

    async def aclose(self):
        self.da_dong = True


@pytest.fixture
def bo_dem(monkeypatch):
    """Bộ đệm adapter sạch, đồng hồ và dấu khoá do test điều khiển."""
    trang = {"dau": b"cu", "gio": 1000.0, "da_tao": [], "lop": _AdapterGia, "hoi": 0}

    async def tao(account_id):
        ad = trang["lop"]()
        trang["da_tao"].append(ad)
        return ad

    async def dau(account_id):
        trang["hoi"] += 1
        if isinstance(trang["dau"], Exception):
            raise trang["dau"]
        return trang["dau"]

    monkeypatch.setattr(registry, "tao_adapter", tao)
    monkeypatch.setattr(registry, "_dau_khoa", dau)
    monkeypatch.setattr(registry, "_dong_ho", lambda: trang["gio"])
    monkeypatch.setattr(registry, "TRE_DONG_GIAY", 0)
    monkeypatch.setattr(registry, "_ACCOUNT_ADAPTERS", {})
    monkeypatch.setattr(registry, "_DAU_KHOA_DA_THAY", {})
    return trang


def test_doi_token_xong_thi_lan_gui_sau_dung_adapter_moi(bo_dem):
    ma = uuid.uuid4()

    async def chay():
        a1 = await registry.get_for_account(ma)
        assert await registry.get_for_account(ma) is a1, "khoá chưa đổi thì dùng lại"
        bo_dem["dau"] = b"moi"                       # người dùng dán token mới
        bo_dem["gio"] += registry.KIEM_KHOA_SAU_GIAY + 1
        a2 = await registry.get_for_account(ma)
        await asyncio.sleep(0.01)
        return a1, a2

    a1, a2 = asyncio.run(chay())
    assert a2 is not a1 and a1.da_dong and not a2.da_dong


def test_khong_hoi_csdl_o_moi_lan_gui(bo_dem):
    ma = uuid.uuid4()

    async def chay():
        for _ in range(20):
            await registry.get_for_account(ma)

    asyncio.run(chay())
    assert bo_dem["hoi"] == 1 and len(bo_dem["da_tao"]) == 1


def test_khong_kiem_duoc_khoa_thi_van_gui_bang_adapter_dang_co(bo_dem):
    """Phép kiểm hỏng (CSDL chập chờn) không được biến thành gửi hỏng."""
    ma = uuid.uuid4()

    async def chay():
        a1 = await registry.get_for_account(ma)
        bo_dem["dau"] = ConnectionError("CSDL rớt")
        bo_dem["gio"] += registry.KIEM_KHOA_SAU_GIAY + 1
        return a1, await registry.get_for_account(ma)

    a1, a2 = asyncio.run(chay())
    assert a2 is a1 and not a1.da_dong


def test_kenh_tu_xoay_khoa_khong_bi_dung_lai(bo_dem):
    """
    Zalo OA tự xoay refresh token và tự ghi vào kho; Zalo cá nhân giữ trạng
    thái thread trong bộ nhớ. Dựng lại hai adapter ấy mỗi lần kho đổi là phá
    đúng thứ đang chạy tốt — nên phép dựng lại là thứ kênh phải TỰ KHAI.
    """
    class _TuLo(_AdapterGia):
        DUNG_LAI_KHI_DOI_KHOA = False

    bo_dem["lop"] = _TuLo
    ma = uuid.uuid4()

    async def chay():
        a1 = await registry.get_for_account(ma)
        bo_dem["dau"] = b"moi"
        bo_dem["gio"] += registry.KIEM_KHOA_SAU_GIAY + 1
        return a1, await registry.get_for_account(ma)

    a1, a2 = asyncio.run(chay())
    # Đúng MỘT lần đọc dấu, lúc dựng (khi ấy chưa biết adapter thuộc loại nào);
    # sau đó kho đổi bao nhiêu lần cũng không hỏi lại, không dựng lại.
    assert a2 is a1 and bo_dem["hoi"] == 1


def test_chi_kenh_giu_khoa_tinh_moi_khai_dung_lai():
    from agent.channels.zalo_oa import ZaloOAAdapter
    from agent.channels.zalo_personal import ZaloPersonalAdapter

    khai = {k.value for k, lop in factory._NATIVE_ADAPTERS.items() if lop.DUNG_LAI_KHI_DOI_KHOA}
    assert khai == {"facebook", "instagram", "whatsapp", "telegram"}
    assert not ZaloOAAdapter.DUNG_LAI_KHI_DOI_KHOA and not ZaloPersonalAdapter.DUNG_LAI_KHI_DOI_KHOA


# ------------------------------------------------------------------ sức khoẻ kênh

def test_token_hong_thi_suc_khoe_chi_dung_nut_dan_token_moi():
    """
    Câu chung "kết nối lại tài khoản này" + nút "Xác minh lại" là vòng lặp:
    xác minh lại bằng token đã chết thì vẫn chết. Phải dẫn tới đúng việc cần làm.
    """
    from agent.omnichannel.accounts import suc_khoe_kenh as sk

    d = sk.danh_gia(channel="telegram", status="reauth_required")
    assert d.muc == sk.DO and d.hanh_dong == "doi_token"
    assert "token" in d.viec.lower()
    assert sk.trang_thai_ket_noi(status="reauth_required", muc=d.muc,
                                 hanh_dong=d.hanh_dong) == sk.CAN_XAC_THUC


def test_telegram_khong_bi_nhac_webhook():
    """Kênh kéo tin: chưa có tin nào không có nghĩa là webhook sai."""
    from agent.omnichannel.accounts import suc_khoe_kenh as sk

    d = sk.danh_gia(channel="telegram", status="active", tin_vao_gan_nhat=None)
    assert d.muc == sk.XANH


def test_giao_dien_co_nut_cho_hanh_dong_doi_token():
    src = (ROOT / "dashboard/src/ket-noi/18-ket-noi-kenh.js").read_text(encoding="utf-8")
    assert re.search(r'doi_token:\s*"Dán bot token mới"', src)
    assert re.search(r'lam === "doi_token"[^\n]*knDoiTokenTelegram', src)


def test_doi_khoa_dung_luc_dang_dung_adapter_thi_khong_ghim_khoa_cu(bo_dem, monkeypatch):
    """
    Dấu khoá phải đọc TRƯỚC khi dựng adapter. Đọc sau thì một lần đổi khoá rơi
    vào giữa hai bước sẽ ghi dấu MỚI cho adapter mang khoá CŨ — và từ đó phép
    so luôn bằng nhau, adapter cũ sống tới khi khởi động lại.
    """
    ma = uuid.uuid4()
    tao_goc = registry.tao_adapter

    async def tao_cham(account_id):
        ad = await tao_goc(account_id)
        bo_dem["dau"] = b"moi"          # người dùng lưu khoá mới ngay sau khi adapter đọc khoá cũ
        return ad

    monkeypatch.setattr(registry, "tao_adapter", tao_cham)

    async def chay():
        a1 = await registry.get_for_account(ma)
        monkeypatch.setattr(registry, "tao_adapter", tao_goc)
        bo_dem["gio"] += registry.KIEM_KHOA_SAU_GIAY + 1
        return a1, await registry.get_for_account(ma)

    a1, a2 = asyncio.run(chay())
    assert a2 is not a1


def test_vong_keo_vo_lien_tuc_co_loi_giai_thich():
    from agent.omnichannel.accounts import giai_thich_loi_kenh as g

    assert "telegram.vong_keo_vo" in g.BANG
