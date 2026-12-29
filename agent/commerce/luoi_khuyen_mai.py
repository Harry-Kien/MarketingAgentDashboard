"""
Đối chiếu mức giảm AI vừa nói với khuyến mãi thật.

So mỗi con số là không đủ: 10% có thật nhưng của món khác, hoặc chỉ khi mua 2,
thì nói ra vẫn là hứa sai. Nên mỗi mức gắn với sản phẩm, số món và loại số.
"""
from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class Muc:
    mua_tu: int            # mua từ mấy món mới được
    phan_tram: int
    gia: int               # giá mỗi món SAU giảm
    bot: int               # số tiền được bớt mỗi món


# Tên sản phẩm → các mức của nó. Món không giảm vẫn có mặt với danh sách rỗng,
# để câu nhắc tên nó không mượn được mức của món khác.
MucTheoMon = Mapping[str, Sequence[Muc]]

_CONG_THEM = re.compile(r"\b(thêm|riêng)\b", re.IGNORECASE)
_CONG_THEM_SAU = re.compile(
    r"^\s*(?:nữa|thêm|riêng)\b|^[^,;]*\b(?:cộng|thêm)\s+(?:thêm\s+)?\d[\d.,]*\s*(?:%|phần\s*trăm)", re.IGNORECASE)
_CHU_SO = {"một": 1, "hai": 2, "ba": 3, "bốn": 4, "năm": 5}
_SO_MON = re.compile(
    r"(?:\b(?P<dt>mua|lấy|đặt|chốt|từ|đủ)\s+(?P<them>thêm\s+)?(?:từ\s+)?)?"
    r"(?<![\d.,])(?P<n>\d{1,3}|(?<=\s)(?:một|hai|ba|bốn|năm))\b(?![.,]\d)"
    r"(?!\s*(?:%|phần|k\b|đ\b|đồng|vn|nghìn|ngàn|triệu|ml|g\b|kg|ngày|giờ|tháng|năm\b))"
    r"(?P<dv>\s*(?:món|sản\s*phẩm|sp\b|cái|thỏi|hộp|chai|tuýp|hũ|lọ|cây|bộ|son|kem|tuýp))?", re.IGNORECASE)
_DIEU_KIEN_SAU = re.compile(r"^\s*(?:ạ\s+)?(?:khi|nếu|cho|với|từ)\b[^,;]*", re.IGNORECASE)


def chuan(s: Any) -> str:
    return re.sub(r"\s+", " ", unicodedata.normalize("NFC", str(s or ""))).strip().lower()


def so_mon(doan: str) -> int | None:
    """Tổng số món nhắc trong đoạn. None = không nói, hoặc chỉ nói "mua thêm"."""
    tong = 0
    for m in _SO_MON.finditer(doan):
        if m["them"]:
            return None
        if m["dt"] or m["dv"]:
            tong += _CHU_SO.get(m["n"].lower()) or int(m["n"])
    return tong or None


def tu_cong_cu(cong_cu: Iterable[Mapping[str, Any]]) -> dict[str, list[Muc]]:
    """Các mức công cụ đã trả trong lượt này, theo từng sản phẩm."""
    ra: dict[str, list[Muc]] = {}

    def quet(x: Any) -> None:
        if isinstance(x, Mapping):
            gia = x.get("gia") if isinstance(x.get("gia"), int) else x.get("don_gia")
            if isinstance(gia, int):
                muc = ra.setdefault(chuan(x.get("ten")), [])
                bac = x["khuyen_mai"].get("bac") if isinstance(x.get("khuyen_mai"), Mapping) else None
                muc.extend(Muc(int(b["mua_tu"]), int(b["giam_phan_tram"]), int(b["gia_moi_mon_sau_giam"]),
                               int(b["tiet_kiem_moi_mon"])) for b in bac or ())
                # Dòng của đơn đã lên: đã được giảm rồi, không còn điều kiện số món.
                if isinstance(x.get("giam_phan_tram"), int) and isinstance(x.get("gia_goc"), int):
                    muc.append(Muc(1, x["giam_phan_tram"], gia, x["gia_goc"] - gia))
            for con in x.values():
                quet(con)
        elif isinstance(x, (list, tuple)):
            for con in x:
                quet(con)

    for cc in cong_cu:
        quet(cc.get("ket_qua"))
    return ra


def _ten_trong(doan: str, ten: Iterable[str]) -> list[tuple[int, int, str]]:
    """(chỗ kết thúc, độ dài, tên), xếp theo chỗ xuất hiện; trùng chỗ thì tên dài hơn đứng sau."""
    return sorted((m.end(), len(t), t) for t in ten if t for m in re.finditer(re.escape(t), doan))


def _mon_dang_noi(truoc: str, sau: str, muc: MucTheoMon, ngu_canh: Sequence[str]) -> list[str]:
    """Món mà mức giảm đang nói tới. Không rõ món nào thì trả HẾT: phải đúng cho mọi món."""
    if gan := _ten_trong(chuan(truoc), muc):
        return [gan[-1][2]]
    if gan := _ten_trong(chuan(sau), muc):
        return [min(gan, key=lambda x: (x[0] - x[1], -x[1]))[2]]
    for tin in reversed(ngu_canh):
        if co := {t for _, _, t in _ten_trong(chuan(tin), muc)}:
            return sorted(co)
    return list(muc)


def _khop(muc: Muc, loai: str, so: int, mon: int | None) -> bool:
    if mon is not None and mon < muc.mua_tu:
        return False
    if loai == "phan_tram":
        return so == muc.phan_tram
    don_vi = muc.gia if loai == "gia" else muc.bot
    return so == don_vi or (mon is not None and so == don_vi * mon)


@dataclass(frozen=True)
class LoiHua:
    """Một con số AI vừa nói, kèm chữ quanh nó."""
    cum: str
    loai: str              # phan_tram | bot | gia
    so: int | None
    truoc: str             # từ đầu câu trả lời tới cụm này
    truoc_gan: str         # từ lời hứa liền trước trong câu tới cụm này
    sau: str               # từ cụm này tới lời hứa kế tiếp, hoặc hết câu


def dung_khuyen_mai(h: LoiHua, nguon: Iterable[tuple[MucTheoMon, Sequence[str]]]) -> bool:
    """Lời hứa có đúng một mức đang áp dụng không. Mập mờ thì trả False."""
    if h.so is None or _CONG_THEM.search(h.cum) or _CONG_THEM_SAU.search(h.sau):
        return False
    dk = _DIEU_KIEN_SAU.match(h.sau)
    mon = so_mon(dk.group(0)) if dk else None
    if mon is None:
        mon = so_mon(h.truoc_gan)
    for muc, ngu_canh in nguon:
        ten = _mon_dang_noi(h.truoc, h.sau, muc, ngu_canh)
        if ten and all(any(_khop(m, h.loai, h.so, mon) for m in muc[t]) for t in ten):
            return True
    return False
