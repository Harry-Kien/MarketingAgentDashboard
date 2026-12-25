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

import asyncio
import time
from uuid import UUID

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
# Tài khoản -> (dấu khoá lúc dựng adapter, lúc kiểm gần nhất). Xem `_con_dung_duoc`.
_DAU_KHOA_DA_THAY: dict[str, tuple[bytes | None, float]] = {}
_DANG_DONG: set[asyncio.Task] = set()
# Một truy vấn theo khoá chính, tối đa mỗi 15 giây một tài khoản — không phải
# mỗi lần gửi. Đổi token xong, chậm nhất 15 giây là lệnh gửi dùng token mới.
KIEM_KHOA_SAU_GIAY = 15.0
TRE_DONG_GIAY = 120.0
_dong_ho = time.monotonic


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


def _kho_khoa(repository: PostgresAccountRepository) -> VaultCredentialLoader | None:
    try:
        from agent.config import settings

        return VaultCredentialLoader(
            repository,
            CredentialVault(
                parse_master_keys(settings.credential_master_keys),
                active_version=settings.credential_active_key_version,
            ),
        )
    except ValueError:
        # Legacy account không cần vault; native account sẽ fail closed
        # trong factory thay vì rơi về token dùng chung.
        return None


async def tao_adapter(account_id) -> ChannelAdapter:
    """Dựng adapter MỚI cho một tài khoản, không qua bộ đệm. Người gọi tự đóng."""
    repository = PostgresAccountRepository()
    return await AccountAdapterFactory(repository, _kho_khoa(repository)).create(account_id)


async def _dau_khoa(account_id) -> bytes | None:
    """
    Dấu của khoá đang nằm trong kho — đổi mỗi lần khoá được ghi lại.

    Dùng `nonce` của bản mã: mỗi lần niêm phong sinh nonce mới, nên không cần
    thêm cột phiên bản nào, và so được mà không phải giải mã.
    """
    niem_phong = await PostgresAccountRepository().get_credentials(UUID(str(account_id)))
    return bytes(niem_phong.nonce) if niem_phong is not None else None


async def _dong_sau(adapter: ChannelAdapter, tre_giay: float) -> None:
    # Không đóng ngay: một lệnh gửi có thể đang chạy dở trên adapter cũ.
    await asyncio.sleep(tre_giay)
    try:
        await adapter.aclose()
    except Exception:  # noqa: BLE001 — đóng hỏng chỉ là rò một kết nối
        pass


async def _con_dung_duoc(key: str, adapter: ChannelAdapter) -> bool:
    """
    False khi khoá trong kho đã đổi kể từ lúc dựng adapter này.

    LỖI CÓ TỪ TRƯỚC, lộ ra khi làm kênh Telegram: adapter được nhớ lại VÔ
    THỜI HẠN. Dán token mới cho một Trang Facebook thì nút "Kiểm tra kết nối"
    báo xanh (nó dựng adapter mới), còn outbox vẫn gửi bằng token cũ tới khi
    khởi động lại — tin nhân viên chết sau tám lần thử, không ai hiểu vì sao.

    Bổ sung cho `quen_tai_khoan` chứ không thay nó: móc ấy xoá bộ đệm NGAY,
    nhưng chỉ trong tiến trình vừa lưu khoá. API và vòng nền có thể là HAI
    tiến trình (`nen_chay_vong_nen`) — xoá ở bên này không tới được bên kia,
    nên bên kia phải tự hỏi kho.
    """
    if not adapter.DUNG_LAI_KHI_DOI_KHOA:
        return True
    dau_cu, luc_kiem = _DAU_KHOA_DA_THAY.get(key, (None, 0.0))
    bay_gio = _dong_ho()
    if bay_gio - luc_kiem < KIEM_KHOA_SAU_GIAY:
        return True
    try:
        dau_moi = await _dau_khoa(key)
    except Exception:  # noqa: BLE001 — phép kiểm hỏng không được thành gửi hỏng
        return True
    _DAU_KHOA_DA_THAY[key] = (dau_moi, bay_gio)
    return dau_moi == dau_cu


async def get_for_account(account_id) -> ChannelAdapter:
    """Resolve nghiêm ngặt theo account; ID sai không rơi về nick mặc định."""
    key = str(account_id)
    cu = _ACCOUNT_ADAPTERS.get(key)
    if cu is not None and not await _con_dung_duoc(key, cu):
        # `get` rồi mới `pop`: giữa hai lần await, lời gọi khác có thể đã thay.
        if _ACCOUNT_ADAPTERS.get(key) is cu:
            del _ACCOUNT_ADAPTERS[key]
        tac_vu = asyncio.create_task(_dong_sau(cu, TRE_DONG_GIAY))
        _DANG_DONG.add(tac_vu)
        tac_vu.add_done_callback(_DANG_DONG.discard)
    if key not in _ACCOUNT_ADAPTERS:
        # Dấu đọc TRƯỚC khi dựng. Đọc sau thì một lần đổi khoá rơi vào giữa hai
        # bước sẽ ghi dấu MỚI cho adapter mang khoá CŨ: từ đó phép so luôn bằng
        # nhau, adapter cũ sống tới khi khởi động lại. Đọc trước thì trường hợp
        # xấu nhất chỉ là dựng lại thừa một lần.
        try:
            dau: tuple[bytes | None, float] | None = (await _dau_khoa(key), _dong_ho())
        except Exception:  # noqa: BLE001 — lần kiểm sau sẽ ghi lại
            dau = None
        adapter = await tao_adapter(account_id)
        # `setdefault`: hai lời gọi cùng dựng thì dùng chung bản tới trước.
        if _ACCOUNT_ADAPTERS.setdefault(key, adapter) is adapter:
            if dau is not None and adapter.DUNG_LAI_KHI_DOI_KHOA:
                _DAU_KHOA_DA_THAY[key] = dau
            else:
                _DAU_KHOA_DA_THAY.pop(key, None)
        else:
            # Bản tới sau không ai dùng: không đóng là rò một kết nối mỗi lần đua.
            try:
                await adapter.aclose()
            except Exception:  # noqa: BLE001 — đóng hỏng chỉ là rò một kết nối
                pass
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
    _DAU_KHOA_DA_THAY.pop(str(account_id), None)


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
    _DAU_KHOA_DA_THAY.clear()
