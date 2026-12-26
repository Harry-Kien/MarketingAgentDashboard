"""
Vòng kéo tin Telegram (long-polling `getUpdates`).

Vì sao kéo chứ không dùng webhook: xem đầu tệp `agent/channels/telegram.py`.

HAI TẦNG
--------
`vong_nhan_tin_telegram` là bộ điều phối: cứ `moi_giay` nó hỏi CSDL "tài khoản
Telegram nào đang bật", dựng một vòng con cho tài khoản mới, dừng vòng con của
tài khoản vừa bị ngắt, và chạy lại vòng con khi bot token đổi hoặc khi nó chết.
`nhan_mai` là vòng con: một bot, một kết nối giữ mở tới Telegram.

KHÔNG MẤT TIN, KHÔNG LẶP TIN
----------------------------
Telegram giữ mỗi cập nhật tới khi nhận được `offset` lớn hơn mã của nó. Nên
`offset` chỉ được tăng SAU KHI tin đã nằm trong hộp thư bền (`tin_vao`, đã
COMMIT). App chết giữa chừng thì lượt sau Telegram gửi lại đúng tin ấy, và
khoá chống trùng `(account_id, dedupe_key)` của hộp thư bền lo phần còn lại.

HỎNG THÌ AI BIẾT
----------------
Vòng này không có request nào đứng chờ, nên mọi kiểu hỏng của nó mặc định là
im lặng. Mỗi kiểu có một đường báo ra — bảng ở `nhan_mai`.
Test: tests/unit/omnichannel/test_telegram_nhan_tin.py.
"""
from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable, Coroutine, Hashable
from typing import Any
from uuid import UUID

from agent.channels.telegram import LoiTelegram
from agent.omnichannel.accounts.accounts import AccountStatus

_log = logging.getLogger(__name__)

# Telegram giữ kết nối tối đa chừng này giây khi chưa có tin. Dài thì ít lượt
# gọi rỗng; ngắn hơn 30 để các proxy trung gian không cắt kết nối "treo".
CHO_GIAY = 25
NGHI_TOI_DA_GIAY = 60
# Mạng chập chờn một hai lượt là chuyện thường; ba lượt liền mới đáng báo.
NGUONG_BAO_LOI = 3
# Số lần thử ghi MỘT tin trước khi xét tới chuyện bỏ nó — xem `_xu_ly_lo`.
THU_GHI_TOI_DA = 5
_CHUA_KHAI: Any = object()

_tac_vu_xu_ly: set[asyncio.Task] = set()


def nghi_giay(lan_loi: int, thu_lai_sau: int = 0) -> int:
    """Nghỉ bao lâu sau lần lỗi liên tiếp thứ `lan_loi`: 2, 4, 8… có trần."""
    if thu_lai_sau > 0:
        # Telegram đã nói chờ bao lâu (429). Gọi sớm hơn chỉ kéo dài án phạt.
        return min(int(thu_lai_sau), 600)
    return min(2 ** min(max(lan_loi, 1), 10), NGHI_TOI_DA_GIAY)


# ------------------------------------------------------------ mặc định thật

async def _tao_adapter_that(account_id: UUID):
    # Adapter RIÊNG cho vòng kéo, không lấy bản cache của `channels`: kết nối
    # long-poll bị giữ suốt, dùng chung là lệnh gửi phải xếp hàng sau nó.
    from agent.channels.registry import tao_adapter

    return await tao_adapter(account_id)


async def _nhan_that(tin) -> None:
    from agent.omnichannel.inbox import hop_thu_ben

    id_ = await hop_thu_ben.nhan(tin)
    if id_ is None:
        return
    # Tin đã nằm trong hộp thư bền; xử lý ngay thay vì đợi vòng quét 15 giây.
    # Tác vụ này hỏng hay bị huỷ thì vòng quét vẫn nhặt lại dòng ấy.
    tac_vu = asyncio.create_task(hop_thu_ben.xu_ly_mot(id_))
    _tac_vu_xu_ly.add(tac_vu)
    tac_vu.add_done_callback(_xong_xu_ly)


def _xong_xu_ly(tac_vu: asyncio.Task) -> None:
    _tac_vu_xu_ly.discard(tac_vu)
    if not tac_vu.cancelled() and tac_vu.exception() is not None:
        _log.warning("telegram: xử lý tin lỗi %s — vòng hộp thư bền sẽ thử lại",
                     type(tac_vu.exception()).__name__)


async def _ghi_nhat_ky_that(kind: str, **kw: Any) -> None:
    from agent import db

    await db.log_event(kind, **kw)


async def _ghi_bo_tin_that(account_id: UUID, **chi_tiet: Any) -> None:
    """Ghi việc BỎ một tin. NÉM khi không ghi được — khác `log_event` (nuốt lỗi)."""
    from agent import db

    await db.execute(
        "INSERT INTO events (kind, actor, ref_id, detail) "
        "VALUES ('telegram.tin_bi_bo', 'system', $1, $2)", account_id, chi_tiet)


async def _bao_can_xac_thuc_that(account_id: UUID, **kw: Any) -> None:
    from agent.operations import thong_bao_noi_bo

    await thong_bao_noi_bo.bao_kenh_can_xac_thuc(account_id, **kw)


async def _liet_ke_that() -> dict[UUID, Hashable]:
    """Tài khoản Telegram đang bật -> dấu của bot token (đổi token là đổi dấu)."""
    from agent import db

    dong = await db.fetch(
        "SELECT a.id, s.updated_at FROM channel_accounts a "
        "LEFT JOIN credential_secrets s ON s.account_id = a.id "
        "WHERE a.channel = 'telegram' AND a.status IN ('active', 'degraded')")
    return {d["id"]: d["updated_at"] for d in dong}


# ------------------------------------------------------------ một tài khoản

async def nhan_mai(
    account_id: UUID,
    *,
    tao_adapter: Callable[[UUID], Awaitable[Any]] | None = None,
    kho: Any = None,
    nhan: Callable[[Any], Awaitable[None]] | None = None,
    ghi_nhat_ky: Callable[..., Awaitable[None]] | None = None,
    ghi_bo_tin: Callable[..., Awaitable[None]] | None = None,
    ngu: Callable[[float], Awaitable[None]] | None = None,
    bao_can_xac_thuc: Any = _CHUA_KHAI,
) -> str:
    """
    Kéo tin của MỘT bot cho tới khi bị huỷ. Trả "token_hong" khi phải dừng hẳn.

    | Hỏng kiểu gì                         | Ai biết, bằng cách nào                    |
    |--------------------------------------|-------------------------------------------|
    | token bị thu hồi / sai               | tài khoản → "cần xác thực lại" + thông báo |
    | bot còn webhook từ hệ khác           | tự gỡ một lần, ghi nhật ký                |
    | hai nơi cùng kéo một bot             | tài khoản → "gián đoạn" kèm lý do, NGAY   |
    | mạng / Telegram lỗi ≥ 3 lượt liền    | tài khoản → "gián đoạn"; sống lại tự xanh |
    | một tin CSDL không bao giờ nhận      | bỏ sau 5 lần, CHỈ KHI đã ghi lại việc bỏ  |
    """
    if kho is None:
        from agent.omnichannel.accounts.account_repository import PostgresAccountRepository

        kho = PostgresAccountRepository()
    tao_adapter = tao_adapter or _tao_adapter_that
    nhan = nhan or _nhan_that
    ghi_nhat_ky = ghi_nhat_ky or _ghi_nhat_ky_that
    ghi_bo_tin = ghi_bo_tin or _ghi_bo_tin_that
    ngu = ngu or asyncio.sleep
    if bao_can_xac_thuc is _CHUA_KHAI:
        bao_can_xac_thuc = _bao_can_xac_thuc_that

    adapter = await tao_adapter(account_id)
    offset: int | None = None
    loi_lien_tiep = 0
    # Cờ này từng chỉ sống trong bộ nhớ: app khởi động lại (hay đổi token) giữa
    # lúc gián đoạn là vòng mới không biết mình còn nợ một lần báo "sống lại",
    # kênh nhận tin bình thường mà dashboard đỏ mãi. Đọc lại từ trạng thái thật.
    da_bao_loi = await _trang_thai_la(account_id, kho, AccountStatus.DEGRADED)
    da_go_webhook = False
    lan_ghi_hong: dict[int, int] = {}
    try:
        while True:
            try:
                cap_nhat = await adapter.lay_cap_nhat(offset, cho_giay=CHO_GIAY)
            except LoiTelegram as exc:
                if exc.token_hong:
                    await _dung_vi_token(account_id, kho, ghi_nhat_ky, bao_can_xac_thuc)
                    return "token_hong"
                if exc.webhook_dang_bat and not da_go_webhook:
                    # Người dùng đã nối bot này vào ĐÂY. Webhook cũ còn đó thì
                    # mọi tin đi sang hệ kia, và ở đây không có gì báo. Gỡ MỘT
                    # lần; hệ kia đặt lại thì lần sau thành lỗi có báo ở dưới.
                    da_go_webhook = True
                    try:
                        await adapter.go_webhook()
                        await ghi_nhat_ky("telegram.go_webhook_cu", actor="system",
                                          ref_id=account_id)
                        continue
                    except LoiTelegram:
                        pass
                loi_lien_tiep += 1
                trung = exc.ma == 409
                # Đã báo rồi vẫn hỏi lại trạng thái: `getMe` vẫn thành công
                # khi hai nơi cùng kéo một bot, nên người trực bấm "Kiểm tra
                # kết nối" là tài khoản về xanh trong lúc không tin nào vào.
                if (trung or loi_lien_tiep >= NGUONG_BAO_LOI) and (
                        not da_bao_loi
                        or await _trang_thai_la(account_id, kho, AccountStatus.ACTIVE)):
                    da_bao_loi = True
                    await _bao_gian_doan(account_id, exc, kho, ghi_nhat_ky)
                await ngu(nghi_giay(loi_lien_tiep, exc.thu_lai_sau))
                continue

            loi_lien_tiep = 0
            if da_bao_loi:
                da_bao_loi = False
                await _bao_song_lai(account_id, kho, ghi_nhat_ky)
            offset, ket = await _xu_ly_lo(
                account_id, adapter, cap_nhat, offset, nhan, ghi_bo_tin, lan_ghi_hong)
            if ket:
                await ngu(nghi_giay(ket))
    finally:
        await adapter.aclose()


async def _xu_ly_lo(account_id, adapter, cap_nhat, offset, nhan, ghi_bo_tin,
                    lan_ghi_hong: dict[int, int]) -> tuple[int | None, int]:
    """
    Ghi từng tin của một lô. Trả (offset mới, số lần hỏng của tin đang kẹt).

    Tin không ghi được thì DỪNG lô ở đó: `offset` không vượt qua nó, lượt sau
    Telegram gửi lại. Nhưng một tin mà CSDL từ chối vĩnh viễn (ví dụ ký tự
    \\u0000, JSONB không nhận) thì thử lại mãi là chặn mọi tin đứng sau. Sau
    `THU_GHI_TOI_DA` lần, thử GHI LẠI việc bỏ tin: ghi được nghĩa là CSDL vẫn
    sống và lỗi nằm ở chính tin ấy → bỏ, đi tiếp. Không ghi được nghĩa là
    CSDL đang chết → giữ tin, thử tiếp; không tin nào bị bỏ mà không để dấu.
    """
    for u in cap_nhat:
        ma = u.get("update_id")
        try:
            tin = adapter.parse(u)
            if tin is not None:
                await nhan(tin)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 — vòng nền phải tự hồi phục
            if not isinstance(ma, int):
                continue        # không có mã thì không giữ lại được; bỏ qua
            lan = lan_ghi_hong[ma] = lan_ghi_hong.get(ma, 0) + 1
            _log.warning("telegram: không ghi được cập nhật %s (lần %s): %s",
                         ma, lan, type(exc).__name__)
            if lan < THU_GHI_TOI_DA:
                return offset, lan
            try:
                await ghi_bo_tin(account_id, update_id=ma, so_lan_thu=lan,
                                 loi=type(exc).__name__)
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001 — CSDL chết: giữ tin
                return offset, lan
        if isinstance(ma, int):
            lan_ghi_hong.pop(ma, None)
            offset = ma + 1
    return offset, 0


async def _trang_thai_la(account_id, kho, trang_thai: AccountStatus) -> bool:
    try:
        tk = await kho.get(account_id)
    except asyncio.CancelledError:
        raise
    except Exception:  # noqa: BLE001 — không đọc được thì coi như không phải; lượt sau hỏi lại
        return False
    return tk is not None and tk.status == trang_thai


async def _dung_vi_token(account_id, kho, ghi_nhat_ky, bao_can_xac_thuc) -> None:
    from agent.omnichannel.accounts.credential_loader import SYSTEM_ACTOR_ID

    tk = await kho.get(account_id)
    ten = getattr(tk, "display_name", "") or str(account_id)
    # Tài khoản quản trị ĐÃ TẮT (vòng kéo còn chạy dở lúc họ bấm Tắt): vẫn
    # ghi kết quả đo để lúc bật lại `enable_account` đọc được, nhưng KHÔNG đổi
    # trạng thái và không rung chuông. `reauth_required` là "không tắt" — ghi
    # đè lên là kênh quay lại bảng đang dùng và tính vào hạn mức gói mà không
    # ai bấm Bật.
    da_tat = tk is not None and tk.status == AccountStatus.DISABLED
    da_biet = da_tat or (tk is not None and tk.status == AccountStatus.REAUTH_REQUIRED)
    await kho.record_health(
        account_id, status=AccountStatus.REAUTH_REQUIRED, code="provider.unauthorized",
        detail={"ly_do": "Telegram không còn nhận bot token này."})
    if not da_tat:
        await kho.update_status_tru_khi_da_tat(account_id, AccountStatus.REAUTH_REQUIRED,
                                               actor_id=SYSTEM_ACTOR_ID)
    await ghi_nhat_ky("telegram.token_hong", actor="system", ref_id=account_id)
    if bao_can_xac_thuc is not None and not da_biet:
        await bao_can_xac_thuc(
            account_id, ten_tai_khoan=ten, kenh="telegram",
            ly_do=(f"Bot Telegram «{ten}» không còn nhận token — tin khách KHÔNG vào và "
                   "KHÔNG gửi được. Lấy token mới ở @BotFather rồi dán vào mục Kết nối."))


async def _bao_gian_doan(account_id, exc: LoiTelegram, kho, ghi_nhat_ky) -> None:
    from agent.omnichannel.accounts.credential_loader import SYSTEM_ACTOR_ID

    if exc.ma == 409:
        ma, ly_do = "telegram.trung_nguoi_nhan", (
            "Bot này đang được một nơi khác nhận tin cùng lúc (một bản khác của hệ thống, "
            "hoặc một phần mềm khác dùng chung token). Mỗi bot chỉ một nơi nhận được — "
            "tắt nơi kia, hoặc tạo bot riêng cho hệ thống này.")
    elif exc.ma == 0:
        ma, ly_do = "provider.unreachable", f"Không tới được api.telegram.org ({exc.mo_ta})."
    else:
        ma, ly_do = "provider.error", f"Telegram trả lỗi {exc.ma}: {exc.mo_ta}"[:300]
    tk = await kho.get(account_id)
    # Chỉ hạ từ "đang hoạt động": tài khoản người dùng đã ngắt hay đang chờ
    # xác thực lại thì trạng thái ấy là của họ, vòng nền không được ghi đè.
    if tk is not None and tk.status == AccountStatus.ACTIVE:
        await kho.update_status_tru_khi_da_tat(account_id, AccountStatus.DEGRADED, actor_id=SYSTEM_ACTOR_ID)
    await kho.record_health(account_id, status=AccountStatus.DEGRADED, code=ma,
                            detail={"ly_do": ly_do})
    await ghi_nhat_ky("telegram.nhan_tin_loi", actor="system", ref_id=account_id,
                      ma=ma, ly_do=ly_do)


async def _bao_song_lai(account_id, kho, ghi_nhat_ky) -> None:
    from agent.omnichannel.accounts.credential_loader import SYSTEM_ACTOR_ID

    tk = await kho.get(account_id)
    # Chỉ trả về xanh thứ chính vòng này đã hạ. Người trực "Tạm ngắt" kênh
    # trong lúc mạng hỏng thì mạng sống lại cũng không được bật lại hộ họ.
    if tk is not None and tk.status == AccountStatus.DEGRADED:
        await kho.update_status_tru_khi_da_tat(account_id, AccountStatus.ACTIVE, actor_id=SYSTEM_ACTOR_ID)
        await kho.record_health(account_id, status=AccountStatus.ACTIVE,
                                code="telegram.ready", detail={})
    await ghi_nhat_ky("telegram.nhan_tin_lai", actor="system", ref_id=account_id)


# ------------------------------------------------------------ điều phối

async def _dung(tac_vu: asyncio.Task) -> None:
    tac_vu.cancel()
    # `asyncio.wait`, không `await tac_vu` trong try/except CancelledError: cách
    # sau nuốt luôn lệnh huỷ của CHÍNH bộ điều phối nếu nó tới đúng lúc đang
    # chờ ở đây — và `await task` lúc tắt ứng dụng treo mãi.
    await asyncio.wait([tac_vu])
    if not tac_vu.cancelled():
        tac_vu.exception()      # đã xem: khỏi cảnh báo "exception was never retrieved"


VO_LIEN_TIEP_THI_BAO = 3


async def _bao_vo_that(account_id: UUID, loi: str) -> None:
    """Vòng con vỡ liên tục: tài khoản không được tiếp tục hiện xanh."""
    from agent.omnichannel.accounts.account_repository import PostgresAccountRepository
    from agent.omnichannel.accounts.credential_loader import SYSTEM_ACTOR_ID

    kho = PostgresAccountRepository()
    if await _trang_thai_la(account_id, kho, AccountStatus.ACTIVE):
        await kho.update_status_tru_khi_da_tat(account_id, AccountStatus.DEGRADED, actor_id=SYSTEM_ACTOR_ID)
    await kho.record_health(
        account_id, status=AccountStatus.DEGRADED, code="telegram.vong_keo_vo",
        detail={"ly_do": f"Vòng nhận tin của bot này dừng liên tục ({loi}) — "
                         "tin khách chưa vào được."[:300]})


async def vong_nhan_tin_telegram(
    *,
    moi_giay: float = 20.0,
    liet_ke: Callable[[], Awaitable[dict[UUID, Hashable]]] | None = None,
    chay: Callable[[UUID], Coroutine[Any, Any, Any]] | None = None,
    log_error: Callable[[str], Awaitable[None]] | None = None,
    bao_vo: Callable[[UUID, str], Awaitable[None]] | None = None,
    so_vong: int | None = None,
) -> None:
    """
    Giữ cho MỖI tài khoản Telegram đang bật có đúng một vòng kéo tin.

    `so_vong` chỉ dùng cho test; chạy thật là vô hạn.
    """
    liet_ke = liet_ke or _liet_ke_that
    chay = chay or nhan_mai
    bao_vo = bao_vo or _bao_vo_that
    dang_chay: dict[UUID, tuple[Hashable, asyncio.Task, float]] = {}
    # Tài khoản -> (dấu khoá lúc vỡ, số lần vỡ liên tiếp, chưa dựng lại trước lúc).
    hoan: dict[UUID, tuple[Hashable, int, float]] = {}
    dong_ho = asyncio.get_running_loop().time

    async def bao(loi: str) -> None:
        _log.warning("telegram: %s", loi)
        if log_error is not None:
            try:
                await log_error(loi[:500])
            except Exception:  # noqa: BLE001 — báo lỗi hỏng không được giết vòng
                pass

    lan = 0
    try:
        while so_vong is None or lan < so_vong:
            lan += 1
            try:
                can = await liet_ke()
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 — CSDL chưa lên: lượt sau thử lại
                await bao(f"không liệt kê được tài khoản Telegram: {type(exc).__name__}")
                can = None
            if can is not None:
                bay_gio = dong_ho()
                for ma, (dau, tac_vu, luc_bat) in list(dang_chay.items()):
                    if tac_vu.done():
                        # Vòng con tự kết thúc: hoặc token hỏng (tài khoản sẽ
                        # rời danh sách), hoặc vỡ vì lỗi chưa lường — phải nói.
                        loi = None if tac_vu.cancelled() else tac_vu.exception()
                        if loi is not None:
                            await bao(f"vòng kéo tin {ma} vỡ: {type(loi).__name__}: {loi}"[:400])
                        del dang_chay[ma]
                        # Chạy được lâu rồi mới vỡ thì coi như lần đầu; vỡ ngay
                        # sau khi dựng thì đếm tiếp, và chờ lâu dần: 0, 1, 3, 7…
                        # nhịp (trần 10 phút). Lần đầu dựng lại NGAY — phần lớn
                        # lỗi là thoáng qua, không đáng để kênh câm thêm 20 giây.
                        lan_vo = (1 if bay_gio - luc_bat > 10 * moi_giay
                                  else hoan.get(ma, (dau, 0, 0.0))[1] + 1)
                        hoan[ma] = (dau, lan_vo,
                                    bay_gio + min(moi_giay * (2 ** min(lan_vo - 1, 10) - 1), 600.0))
                        if loi is not None and lan_vo == VO_LIEN_TIEP_THI_BAO:
                            # Chỉ ghi nhật ký là kênh câm mà vẫn xanh. Vòng con
                            # chạy lại được thì tự trả về xanh ở lượt kéo đầu.
                            try:
                                await bao_vo(ma, type(loi).__name__)
                            except asyncio.CancelledError:
                                raise
                            except Exception as exc:  # noqa: BLE001
                                await bao(f"không hạ được trạng thái {ma}: {type(exc).__name__}")
                    elif ma not in can or can[ma] != dau:
                        await _dung(tac_vu)
                        del dang_chay[ma]
                for ma in list(hoan):
                    # Rời danh sách, hoặc người dùng vừa dán khoá mới: quên nợ cũ.
                    if ma not in can or can[ma] != hoan[ma][0]:
                        del hoan[ma]
                for ma, dau in can.items():
                    if ma not in dang_chay and bay_gio >= hoan.get(ma, (dau, 0, 0.0))[2]:
                        dang_chay[ma] = (dau, asyncio.create_task(chay(ma)), bay_gio)
            await asyncio.sleep(moi_giay)
    finally:
        for _dau, tac_vu, _luc in dang_chay.values():
            await _dung(tac_vu)
