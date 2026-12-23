"""
Vòng lấy bù tin Facebook: hỏi Trang có tin nào hệ thống chưa nhận không.

Lý do và cách đọc nằm ở `agent/channels/doc_lai_facebook.py`. Tệp này quyết
định tin nào ĐƯA CHO AI, tin nào chỉ LƯU cho người, tin nào BỎ QUA:

  chưa ai trả lời, trong hạn 24 giờ  -> như tin webhook, AI được trả lời
  chưa ai trả lời, quá hạn           -> lưu + chuyển người: Facebook chặn tin
                                        gửi ngoài cửa sổ, AI trả lời là tin chết
  Trang đã trả lời ngoài hệ thống    -> lưu, AI đứng ngoài (người đang phụ
                                        trách ở hộp thư Trang)
  Trang đã trả lời và đã quá hạn     -> bỏ qua, chuyện đã xong

Mọi tin đều qua `hop_thu_ben.nhan` như webhook: chống trùng một chỗ duy nhất.
"""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import UUID

from agent import db
from agent.channels import doc_lai_facebook as doc_lai
from agent.channels import registry as channels
from agent.channels.base import InboundMessage
from agent.omnichannel.accounts.account_repository import PostgresAccountRepository
from agent.omnichannel.accounts.accounts import Channel
from agent.omnichannel.inbox import hop_thu_ben

log = logging.getLogger("agent.lay_bu_facebook")

NHIN_LAI = timedelta(days=7)
# Chừa một giờ trước mốc 24 giờ của Facebook để AI soạn và hàng gửi kịp đi.
HAN_TRA_LOI = timedelta(hours=23)
# Trang đáp trong ngần này giây là câu chào tự động của Facebook, không phải người.
TU_DONG_TRONG = timedelta(seconds=15)
# Tin vừa gửi có thể là của CHÍNH TA mà chưa kịp ghi mã: chờ lượt sau.
CHO_GHI_MA = timedelta(seconds=60)
HOI_THOAI_MOI_LUOT = 60
NGHI_TOI_DA = 900.0

_viec_nen: set[asyncio.Task] = set()


def phan_loai(m: InboundMessage, tra_loi_ngoai: list[datetime], bay_gio: datetime) -> str:
    """'ai' | 'nguoi' | 'bo' cho một tin khách — bảng ở đầu tệp."""
    qua_han = bay_gio - m.received_at > HAN_TRA_LOI
    if any(t > m.received_at + TU_DONG_TRONG for t in tra_loi_ngoai):
        return "bo" if qua_han else "nguoi"
    return "nguoi" if qua_han or m.meta.get("standby") else "ai"


async def _ma_cua_ta(ma: list[str]) -> set[str]:
    rows = await db.fetch(
        "SELECT provider_message_id AS ma FROM messages WHERE provider_message_id = ANY($1::text[])",
        ma) if ma else []
    return {r["ma"] for r in rows}


async def quet_tai_khoan(account_id: UUID, moc: dict[str, str],
                         *, bay_gio: datetime | None = None) -> list[UUID]:
    """
    Một lượt cho một Trang. Trả id các dòng hộp thư VỪA ghi (đã COMMIT).

    `moc` nhớ mốc cập nhật của hội thoại đã đọc: lượt yên tĩnh chỉ tốn một
    lệnh gọi. Mất `moc` (khởi động lại) thì đọc lại từ đầu, chống trùng lo phần còn lại.
    """
    bay_gio = bay_gio or datetime.now(timezone.utc)
    tu_luc = bay_gio - NHIN_LAI
    adapter = await channels.get_for_account(account_id)
    moi: list[UUID] = []
    can_doc = [(ma, luc) for ma, luc in await doc_lai.cac_hoi_thoai(adapter, tu_luc)
               if moc.get(ma) != luc]
    for ma, luc in can_doc[:HOI_THOAI_MOI_LUOT]:
        ht = await doc_lai.tin_cua_hoi_thoai(adapter, ma, tu_luc)
        cua_ta = await _ma_cua_ta([m for m, _ in ht.tin_trang])
        ngoai = [t for m, t in ht.tin_trang if m not in cua_ta]
        if any(bay_gio - t < CHO_GHI_MA for t in ngoai):
            continue
        for m in ht.tin_khach:
            loai = phan_loai(m, ngoai, bay_gio)
            if loai == "bo":
                continue
            if loai == "nguoi":
                m.meta["standby"] = True
            if (id_ := await hop_thu_ben.nhan(m)) is not None:
                moi.append(id_)
        moc[ma] = luc
    return moi


async def _xu_ly(ids: list[UUID]) -> None:
    """
    Chạy các tin vừa lấy, tin sau cách tin trước một nhịp ngắn.

    Không chờ tin trước xong: khách nhắn ba tin liền thì tin sau phải kịp vào
    để lượt soạn cho tin trước tự bỏ, giống khi webhook đẩy tới. Hỏng thì dòng
    vẫn nằm ở `tin_vao` và `hop_thu_ben_loop` nhặt lại.
    """
    async def mot(id_: UUID, tre: float) -> None:
        await asyncio.sleep(tre)
        await hop_thu_ben.xu_ly_mot(id_)
    for kq in await asyncio.gather(*(mot(i, n * 0.3) for n, i in enumerate(ids)),
                                   return_exceptions=True):
        if isinstance(kq, Exception):
            log.warning("Xử lý tin lấy bù hỏng, vòng hộp thư sẽ thử lại: %s", type(kq).__name__)


class VongLayBu:
    """Trạng thái giữa các lượt: mốc đã đọc, và Trang nào đang phải nghỉ vì lỗi."""

    def __init__(self, moi_giay: float) -> None:
        self.moi_giay = moi_giay
        self.moc: dict[UUID, dict[str, str]] = {}
        self.hong: dict[UUID, tuple[int, datetime]] = {}

    async def mot_luot(self) -> dict[str, int]:
        bay_gio = datetime.now(timezone.utc)
        dem = {"so_trang": 0, "tin_moi": 0, "trang_hong": 0}
        for acc in await PostgresAccountRepository().list_active_by_channel(Channel.FACEBOOK):
            dem["so_trang"] += 1
            so_lan, nghi_toi = self.hong.get(acc.id, (0, bay_gio))
            if nghi_toi > bay_gio:
                dem["trang_hong"] += 1
                continue
            try:
                ids = await quet_tai_khoan(acc.id, self.moc.setdefault(acc.id, {}))
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 — Trang này hỏng không chặn Trang khác
                dem["trang_hong"] += 1
                nghi = min(self.moi_giay * 2 ** (so_lan + 1), NGHI_TOI_DA)
                self.hong[acc.id] = (so_lan + 1, bay_gio + timedelta(seconds=nghi))
                if so_lan == 0:     # chỉ lần đầu: 30 giây một dòng là nhật ký rác
                    await db.log_event("facebook.lay_tin_loi", ref_id=acc.id,
                                       trang=acc.display_name,
                                       error=f"{type(exc).__name__}: {exc}"[:200])
                continue
            if self.hong.pop(acc.id, None):
                await db.log_event("facebook.lay_tin_lai_duoc", ref_id=acc.id,
                                   trang=acc.display_name)
            if ids:
                dem["tin_moi"] += len(ids)
                await db.log_event("facebook.lay_bu", ref_id=acc.id,
                                   trang=acc.display_name, so_tin=len(ids))
                viec = asyncio.create_task(_xu_ly(ids))
                _viec_nen.add(viec)
                viec.add_done_callback(_viec_nen.discard)
        return dem


async def lay_bu_facebook_loop(*, worker_id: str, moi_giay: float, log_error=None) -> None:
    """Vòng nền. `moi_giay` <= 0 là tắt hẳn (chỉ còn webhook)."""
    if moi_giay <= 0:
        return
    vong = VongLayBu(moi_giay)
    while True:
        # Ngủ TRƯỚC: lúc khởi động webhook và hộp thư bền được đi trước.
        await asyncio.sleep(moi_giay)
        try:
            dem: dict[str, Any] = await vong.mot_luot()
            await db.execute(
                "INSERT INTO worker_heartbeats (worker_name, worker_id, last_seen_at, detail) "
                "VALUES ('facebook-lay-bu', $1, now(), $2) ON CONFLICT (worker_name) DO UPDATE "
                "SET worker_id = excluded.worker_id, last_seen_at = excluded.last_seen_at, "
                "detail = excluded.detail", worker_id, dem)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 — vòng nền phải tự hồi phục
            log.error("Vòng lấy bù Facebook hỏng: %s: %s", type(exc).__name__, exc)
            if log_error is not None:
                await log_error(f"{type(exc).__name__}: {exc}"[:500])
