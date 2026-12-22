"""
Bộ đăng ký kênh — một chỗ duy nhất biết hệ thống đang nối vào những đâu.

Trước khi có file này, `main.py` giữ đúng một adapter ZaloCRM. Thêm kênh
thứ hai mà không có lớp này thì mọi chỗ gửi tin phải viết `if channel ==
"zalocrm" ... elif ...`, và mỗi kênh mới lại thêm một nhánh nữa ở bốn năm
chỗ khác nhau.

Giờ chỉ cần: `await registry.get(conv["channel"]).send_text(...)`.

Các kênh cũ còn đăng ký ở đây (`zalo_oa`, `messenger`) đều nhận tin qua
webhook; các kênh native hiện chạy qua `get_for_account` / `AccountAdapterFactory`.
"""
from __future__ import annotations

from agent import cau_hinh_dong
from agent.omnichannel.accounts.account_repository import PostgresAccountRepository
from agent.omnichannel.accounts.account_service import dang_ky_sau_doi_khoa
from agent.omnichannel.accounts.credential_loader import VaultCredentialLoader
from agent.security.credential_vault import CredentialVault, parse_master_keys

from agent.channels.base import ChannelAdapter
from agent.channels.factory import AccountAdapterFactory
from agent.channels.messenger import MessengerAdapter
from agent.channels.zalo_oa import ZaloOAAdapter

_ADAPTERS: dict[str, ChannelAdapter] = {}
_ACCOUNT_ADAPTERS: dict[str, ChannelAdapter] = {}


def _dung() -> dict[str, ChannelAdapter]:
    if not _ADAPTERS:
        # Zalo OA dựng sẵn nhưng chưa có khoá: `dang_bat()` không liệt kê
        # nó, nên dashboard không hiện và không có gì gọi tới. Vẫn đăng ký ở
        # đây để `/webhook/zalo_oa` tồn tại sẵn — lúc nối OA chỉ cần điền
        # khoá vào .env, không phải sửa mã và triển khai lại.
        _ADAPTERS["zalo_oa"] = ZaloOAAdapter()
        # Messenger đi THẲNG Meta Graph API. Cũng tắt cho tới khi có Page token.
        _ADAPTERS["messenger"] = MessengerAdapter()
    return _ADAPTERS


class KenhKhongTonTai(KeyError):
    """Tên kênh không có trong bộ đăng ký."""


def get(name: str) -> ChannelAdapter:
    """
    Adapter cho một kênh. Tên lạ thì NÉM, không đoán.

    Bản trước trả ZaloCRM cho mọi tên lạ, với lý do "hội thoại lịch sử
    không được làm sập màn hình". Nhưng hội thoại đi qua `get_for_account`
    từ lâu rồi; chỗ duy nhất còn đưa tên tuỳ ý vào đây là `/webhook/{kenh}`
    với `kenh` lấy thẳng từ URL. Đoán bừa ở đó nghĩa là POST tới
    `/webhook/webchat` được parse bằng adapter ZaloCRM và gán vào tài khoản
    ZaloCRM: tin sai chỗ hoặc biến mất, không lỗi, không nhật ký.
    """
    try:
        return _dung()[name]
    except KeyError:
        raise KenhKhongTonTai(name) from None


async def get_for_account(account_id) -> ChannelAdapter:
    """Resolve nghiêm ngặt theo account; ID sai không rơi về nick mặc định."""
    key = str(account_id)
    if key not in _ACCOUNT_ADAPTERS:
        repository = PostgresAccountRepository()
        credential_loader = None
        try:
            from agent.config import settings

            credential_loader = VaultCredentialLoader(
                repository,
                CredentialVault(
                    parse_master_keys(settings.credential_master_keys),
                    active_version=settings.credential_active_key_version,
                ),
            )
        except ValueError:
            # Legacy account không cần vault; native account sẽ fail closed
            # trong factory thay vì rơi về token dùng chung.
            credential_loader = None
        factory = AccountAdapterFactory(repository, credential_loader)
        _ACCOUNT_ADAPTERS[key] = await factory.create(account_id)
    return _ACCOUNT_ADAPTERS[key]


def quen_tai_khoan(account_id) -> None:
    """
    Bỏ adapter đang giữ của một tài khoản, để lần dùng sau đọc lại kho khoá.

    Không có bước này thì nối lại Trang xong, hàng gửi vẫn cầm token ĐÃ CHẾT
    tới lúc khởi động lại app: màn hình báo "Đã nối", tin khách vào đủ, còn
    mọi câu trả lời chết trong outbox.

    Không đóng client cũ: outbox có thể đang gửi dở bằng chính nó.
    """
    _ACCOUNT_ADAPTERS.pop(str(account_id), None)


dang_ky_sau_doi_khoa(quen_tai_khoan)


def tat_ca() -> dict[str, ChannelAdapter]:
    return dict(_dung())


def dang_bat() -> list[str]:
    """Kênh đã cấu hình đủ để dùng — dashboard hiển thị danh sách này."""
    bat = []
    for ten in ("zalo_oa", "messenger"):
        ad = _dung()[ten]
        if getattr(ad, "cau_hinh_du", lambda: False)():
            bat.append(ten)
    return bat


def xoa_cache_legacy() -> None:
    """Xoá cache adapter legacy khi cấu hình ứng dụng nền tảng đổi (KN-02.2)."""
    _ADAPTERS.clear()


cau_hinh_dong.dang_ky_huy_cache(
    "kenh", lambda: xoa_cache_legacy(),
    khoa=("META_APP_ID", "META_APP_SECRET", "ZALO_OA_APP_ID", "ZALO_OA_SECRET_KEY"))


async def dong_tat_ca() -> None:
    for ad in [*_dung().values(), *_ACCOUNT_ADAPTERS.values()]:
        await ad.aclose()
    _ADAPTERS.clear()
    _ACCOUNT_ADAPTERS.clear()
