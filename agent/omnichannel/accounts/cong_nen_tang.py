"""
Phía CỬA HÀNG của cổng nền tảng (`agent/cong_nen_tang/`).

Khi mặt phẳng điều khiển nối cửa hàng vào cổng, Facebook / Instagram / Zalo OA
dùng ứng dụng của NHÀ CUNG CẤP: chủ cửa hàng chỉ bấm đăng nhập. Đổi lại, hai
thứ không còn là của riêng cửa hàng nữa:

- địa chỉ quay về sau đăng nhập là của cổng (nền tảng chỉ nhận địa chỉ đã
  khai trước, không thể khai từng tên miền cửa hàng);
- webhook của ứng dụng trỏ về cổng, nên cửa hàng phải KHAI với cổng những
  Trang/OA mình đang giữ thì tin mới được dẫn về.

Cửa hàng tự ghi App ID của mình vào Thiết lập nền tảng thì kênh ấy quay lại
đường cũ (webhook và đăng nhập về thẳng cửa hàng) — xem `dung_cho`.

Cổng KHÔNG tin lời khai suông: Trang/OA chưa có tuyến thì cửa hàng phải nộp
token của chính Trang/OA ấy để cổng hỏi nền tảng — xem `khai_tuyen`.
"""
from __future__ import annotations

import asyncio
import logging
import re
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any
from uuid import UUID

import httpx

from agent import cau_hinh_dong
from agent.config import settings
from agent.core.tls import ngu_canh_tls
from agent.omnichannel.accounts.accounts import AccountStatus, Channel

logger = logging.getLogger(__name__)

_MA = re.compile(r"^[a-z0-9]{3,20}$")
# Nhóm ứng dụng -> khoá cấu hình nói ứng dụng ấy của ai.
_KHOA_UNG_DUNG = {"meta": "META_APP_ID", "zalo-oa": "ZALO_OA_APP_ID"}
_NHOM_CUA_KENH = {Channel.FACEBOOK: "meta", Channel.INSTAGRAM: "meta", Channel.ZALO_OA: "zalo-oa"}
# Chỉ tài khoản ĐANG nhận tin mới giữ tuyến — đúng tập mà webhook của cửa hàng
# chịu nhận. Giữ tuyến cho tài khoản đã tắt là chặn cửa hàng khác vô cớ.
_GIU_TUYEN = frozenset({AccountStatus.ACTIVE, AccountStatus.DEGRADED})
# Webhook Zalo OA của cửa hàng vẫn nhận tin khi token GỬI đã hết hạn, và Zalo
# không có đường lấy bù tin: nhả tuyến lúc ấy là tin khách mất hẳn.
_GIU_TUYEN_ZALO_OA = _GIU_TUYEN | {AccountStatus.REAUTH_REQUIRED}
CHU_KY_KHAI_GIAY = 120.0
# Quá ngần này mà chưa khai lại được thì coi như không còn biết cổng nghĩ gì.
_KHAI_CU_GIAY = CHU_KY_KHAI_GIAY * 4

LietKe = Callable[[], Awaitable[list[Any]]]
BangChung = Callable[[Any], Awaitable[str]]
Gui = Callable[[str, dict[str, str], dict[str, Any]], Awaitable[tuple[int, dict[str, Any]]]]


def bat() -> bool:
    """Đủ cả bốn giá trị mới coi là có cổng; thiếu một cái thì chạy như chưa từng có."""
    return bool(
        settings.cong_nen_tang_url.lower().startswith("https://")
        and settings.cong_nen_tang_noi_bo
        and settings.cong_nen_tang_khoa
        and _MA.match(settings.ma_cua_hang)
    )


def ung_dung_chung(nhom: str) -> bool:
    """
    App ID đang dùng cho `nhom` ("meta" | "zalo-oa") có phải ứng dụng dùng chung không.

    So GIÁ TRỊ với cờ mặt phẳng điều khiển đặt, không đoán theo nguồn cấu
    hình: chép App ID chung từ `.env` vào CSDL bằng một cú bấm trên dashboard
    không biến nó thành ứng dụng riêng, và ứng dụng riêng nằm sẵn trong `.env`
    (cửa hàng chuyển từ máy cũ) không thành ứng dụng chung.
    """
    co = {"meta": settings.cong_meta_app_id, "zalo-oa": settings.cong_zalo_oa_app_id}[nhom]
    return bool(co) and cau_hinh_dong.lay(_KHOA_UNG_DUNG[nhom]) == co


def dung_cho(nhom: str) -> bool:
    """Kênh thuộc `nhom` có đi qua cổng không: cổng đã bật VÀ đang dùng ứng dụng chung."""
    return bat() and ung_dung_chung(nhom)


def dia_chi_quay_ve(nhom: str) -> str:
    return f"{settings.cong_nen_tang_url.rstrip('/')}/noi/{nhom}/callback"


def boc_state(state: str) -> str:
    """Gắn mã cửa hàng vào đầu `state`: cổng đọc nó để biết đưa trình duyệt về đâu."""
    return f"{settings.ma_cua_hang}.{state}"


def mo_state(state: str) -> str:
    dau = f"{settings.ma_cua_hang}."
    return state[len(dau):] if settings.ma_cua_hang and state.startswith(dau) else state


@dataclass(frozen=True)
class KetQuaKhai:
    ok: bool
    loi: str = ""
    so_tuyen: int = 0                    # số Trang/OA cổng ĐANG dẫn về cửa hàng này
    xung_dot: tuple[str, ...] = ()       # tên hiển thị của Trang/OA đang thuộc cửa hàng khác
    chua_chung_minh: tuple[str, ...] = ()  # tên Trang/OA cổng chưa chịu nhận vì thiếu bằng chứng
    luc: float = 0.0


_GAN_NHAT: KetQuaKhai | None = None


async def _liet_ke_that() -> list[Any]:
    from agent.omnichannel.accounts.account_repository import PostgresAccountRepository

    return await PostgresAccountRepository().list_for_user(UUID(int=0), is_admin=True)


async def _gui_that(url: str, dau: dict[str, str], than: dict[str, Any]) -> tuple[int, dict[str, Any]]:
    async with httpx.AsyncClient(verify=ngu_canh_tls(), timeout=10.0) as http:
        r = await http.put(url, headers=dau, json=than)
        try:
            du_lieu = r.json()
        except ValueError:
            du_lieu = {}
        return r.status_code, du_lieu if isinstance(du_lieu, dict) else {}


async def _bang_chung_that(tk: Any) -> str:
    """
    Token của chính Trang/OA — thứ chỉ người quản trị nó mới có.

    Zalo OA: token gửi sống khoảng một giờ nên phải xin adapter bản còn hạn;
    Meta: token Trang đang cất trong kho bí mật (Instagram dùng token của
    Trang liên kết).
    """
    from agent.channels import registry
    from agent.omnichannel.accounts.account_repository import PostgresAccountRepository

    if tk.channel == Channel.ZALO_OA:
        adapter = await registry.get_for_account(tk.id)
        lay = getattr(adapter, "access_token_con_han", None)
        return str(await lay()) if lay else ""
    kho = registry._kho_khoa(PostgresAccountRepository())
    khoa = (await kho.load(tk.id)) if kho else None
    return str((khoa or {}).get("access_token") or "")


def _giu_tuyen(tk: Any) -> bool:
    if tk.channel not in _NHOM_CUA_KENH or not tk.external_account_id:
        return False
    hop_le = _GIU_TUYEN_ZALO_OA if tk.channel == Channel.ZALO_OA else _GIU_TUYEN
    return tk.status in hop_le and dung_cho(_NHOM_CUA_KENH[tk.channel])


def _khoa(tk: Any) -> tuple[str, str]:
    return tk.channel.value, str(tk.external_account_id)


def _bo_ma(tra: dict[str, Any], truong: str) -> set[tuple[str, str]]:
    return {(str(x.get("kenh")), str(x.get("ma_ngoai"))) for x in tra.get(truong) or []
            if isinstance(x, dict)}


async def _kem_bang_chung(giu: list[Any], can: set[tuple[str, str]],
                          bang_chung: BangChung) -> dict[tuple[str, str], str]:
    """Token cho ĐÚNG những Trang cổng đòi. Lấy hỏng một cái không chặn cái khác."""
    ra: dict[tuple[str, str], str] = {}
    for tk in giu:
        if _khoa(tk) not in can:
            continue
        try:
            token = await bang_chung(tk)
        except Exception as exc:  # noqa: BLE001 — không in `exc`: có thể mang token
            logger.warning("cổng nền tảng: không lấy được token của %s (%s)",
                           tk.display_name, type(exc).__name__)
            continue
        if token:
            ra[_khoa(tk)] = token
    return ra


def _duong(tk: Any) -> str:
    if tk.channel == Channel.ZALO_OA:
        return f"/webhook/native/zalo-oa/{tk.id}"
    return "/webhook/native/meta"


def _ghi(kq: KetQuaKhai) -> KetQuaKhai:
    global _GAN_NHAT
    _GAN_NHAT = kq
    return kq


async def khai_tuyen(*, liet_ke: LietKe | None = None, gui: Gui | None = None,
                     bang_chung: BangChung | None = None) -> KetQuaKhai:
    """
    Khai với cổng TOÀN BỘ Trang/OA cửa hàng đang nhận tin. Không bao giờ ném.

    Gọi lặp lại vô hại, nên cùng một hàm dùng cho: lúc khởi động, vòng nền,
    ngay sau khi nối và sau khi gỡ một tài khoản.

    Hai lượt: lượt đầu không mang token nào. Cổng trả về những Trang/OA nó
    chưa có tuyến và đòi bằng chứng; chỉ token của ĐÚNG những Trang ấy đi ở
    lượt hai. Bình thường (mọi tuyến đã giữ) không token nào rời kho bí mật.
    """
    try:
        ds = await (liet_ke or _liet_ke_that)()
    except Exception as exc:  # noqa: BLE001
        # KHÔNG gửi gì: lời khai là toàn bộ, danh sách rỗng nghĩa là "đã gỡ hết".
        return _ghi(KetQuaKhai(False, f"không đọc được tài khoản kênh ({type(exc).__name__})",
                               luc=time.time()))
    giu = [tk for tk in ds if _giu_tuyen(tk)]

    async def gui_loi_khai(token: dict[tuple[str, str], str]) -> tuple[int, dict[str, Any]]:
        than = {"tuyen": [
            {"kenh": tk.channel.value, "ma_ngoai": str(tk.external_account_id), "duong": _duong(tk)}
            | ({"bang_chung": token[_khoa(tk)]} if _khoa(tk) in token else {})
            for tk in giu]}
        return await (gui or _gui_that)(
            settings.cong_nen_tang_noi_bo.rstrip("/") + "/tuyen",
            {"x-cua-hang": settings.ma_cua_hang, "x-khoa-cong": settings.cong_nen_tang_khoa}, than)

    try:
        ma, tra = await gui_loi_khai({})
        can = _bo_ma(tra, "can_bang_chung") if ma == 200 else set()
        if can:
            token = await _kem_bang_chung(giu, can, bang_chung or _bang_chung_that)
            if token:
                ma, tra = await gui_loi_khai(token)
    except Exception as exc:  # noqa: BLE001
        return _ghi(KetQuaKhai(False, f"không gọi được cổng ({type(exc).__name__})", luc=time.time()))
    if ma != 200:
        ly_do = {401: "cổng không nhận khoá của cửa hàng", 422: "cổng từ chối lời khai tuyến",
                 503: "cổng chưa sẵn sàng"}
        return _ghi(KetQuaKhai(False, ly_do.get(ma, f"cổng trả mã {ma}"), luc=time.time()))

    bi_giu, thieu = _bo_ma(tra, "xung_dot"), _bo_ma(tra, "can_bang_chung")

    def ten(nhom: set[tuple[str, str]]) -> tuple[str, ...]:
        return tuple(sorted(str(tk.display_name) for tk in giu if _khoa(tk) in nhom))

    return _ghi(KetQuaKhai(True, so_tuyen=sum(1 for tk in giu if _khoa(tk) not in bi_giu | thieu),
                           xung_dot=ten(bi_giu), chua_chung_minh=ten(thieu), luc=time.time()))


def dieu_kien() -> dict[str, str] | None:
    """Một dòng cho bảng điều kiện ở màn Kết nối kênh; None khi không dùng cổng."""
    if not bat():
        return None
    kq = _GAN_NHAT
    ten = "Cổng nền tảng (Facebook, Instagram, Zalo OA)"
    if kq is None:
        return {"ten": ten, "muc": "vang", "viec": "Đang khai tuyến nhận tin với cổng…"}
    if not kq.ok or time.time() - kq.luc > _KHAI_CU_GIAY:
        return {"ten": ten, "muc": "do",
                "viec": "Chưa khai được tuyến nhận tin với cổng nền tảng"
                        + (f" — {kq.loi}" if not kq.ok else " trong vài phút qua")
                        + ". Tin khách từ Facebook, Instagram và Zalo OA có thể không về; "
                          "báo cho nhà cung cấp dịch vụ."}
    if kq.xung_dot:
        return {"ten": ten, "muc": "do",
                "viec": "Đang được một cửa hàng khác nhận tin: " + ", ".join(kq.xung_dot)
                        + ". Tin của các tài khoản này KHÔNG về đây — báo cho nhà cung cấp dịch vụ."}
    if kq.chua_chung_minh:
        return {"ten": ten, "muc": "do",
                "viec": "Chưa chứng minh được quyền quản trị với: " + ", ".join(kq.chua_chung_minh)
                        + ". Tin của các tài khoản này CHƯA về đây — đăng nhập lại kênh ấy ở "
                          "màn Kết nối."}
    return {"ten": ten, "muc": "xanh",
            "viec": f"Tin của {kq.so_tuyen} Trang/OA được dẫn về cửa hàng này."}


def khai_tuyen_nen() -> None:
    """Khai lại ngay mà không bắt người gọi chờ; không dùng cổng thì không làm gì."""
    if not bat():
        return
    try:
        asyncio.get_running_loop().create_task(khai_tuyen())
    except RuntimeError:
        pass          # không có vòng lặp (lệnh CLI): vòng nền của app sẽ khai


async def _ghi_su_kien_loi(loi: str) -> None:
    from agent import db

    await db.log_event("cong_nen_tang.khai_loi", error=loi)


async def vong_khai_tuyen(
    *, moi_giay: float = CHU_KY_KHAI_GIAY,
    log_error: Callable[[str], Awaitable[None]] | None = None,
    so_vong: int | None = None,
) -> None:
    """
    Khai lại theo chu kỳ. Bảng tuyến của cổng chỉ là bản chép lời khai, nên
    chính vòng này làm nó tự lành sau khi cổng mất dữ liệu hay cửa hàng được
    phục hồi từ sao lưu.
    """
    if not bat():
        return
    log_error = log_error or _ghi_su_kien_loi
    truoc: tuple[bool, str, tuple[str, ...], tuple[str, ...]] | None = None
    lan = 0
    while so_vong is None or lan < so_vong:
        lan += 1
        kq = await khai_tuyen()
        dau = (kq.ok, kq.loi, kq.xung_dot, kq.chua_chung_minh)
        # Chỉ ghi khi ĐỔI trạng thái: hai phút một dòng lỗi giống hệt nhau là
        # thứ nhật ký người ta thôi đọc.
        if dau != truoc and (not kq.ok or kq.xung_dot or kq.chua_chung_minh):
            loi = kq.loi or "; ".join(x for x in (
                kq.xung_dot and "tuyến đang thuộc cửa hàng khác: " + ", ".join(kq.xung_dot),
                kq.chua_chung_minh and "chưa chứng minh được quyền với: " + ", ".join(kq.chua_chung_minh),
            ) if x)
            logger.error("cổng nền tảng: %s", loi)
            try:
                await log_error(loi[:500])
            except Exception:  # noqa: BLE001 — báo lỗi hỏng không được giết vòng
                pass
        truoc = dau
        if so_vong is None or lan < so_vong:
            await asyncio.sleep(moi_giay)
