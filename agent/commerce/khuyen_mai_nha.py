"""
Khuyến mãi theo số lượng của cửa hàng KHÔNG dùng ERPNext.

Chủ shop đặt "mua 1 giảm 5%, mua 2 giảm 10%" trong một khoảng thời gian. AI báo
cho khách khi khách hỏi sản phẩm, và đơn trừ đúng số ấy. Cả hai đọc từ MỘT phép
tính ở đây (`gia_sau_giam`): báo một số mà thu một số khác là hứa suông.

Hai luật cố định trong mã:
  * đếm TỔNG số món thuộc chương trình trong đơn, không đếm riêng từng loại;
  * nhiều chương trình trùng nhau thì mỗi món lấy mức cao nhất, KHÔNG cộng dồn.
    Cộng dồn là hai chương trình 30% vô tình thành bán lỗ.

Giờ so bằng `now()` của CSDL ngay lúc đọc, không bộ đệm: hết giờ là lượt trả lời
kế tiếp thôi báo giảm.
"""
from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from datetime import datetime
from itertools import pairwise
from typing import Any
from uuid import UUID

from agent import db
from agent.commerce import danh_muc
from agent.commerce.luoi_khuyen_mai import Muc, chuan
from agent.core.tim_chu import bo_dau

GIAM_TOI_DA = 90
_HOI_KHUYEN_MAI = re.compile(
    r"\b(khuyen mai|giam gia|uu dai|sale|voucher|ma giam|chiet khau|(?:co|dang|chuong trinh) km)\b")


# Nhãn nguồn của đoạn khuyến mãi, để độ tin cậy biết nó không phải tài liệu.
NGUON = "khuyen_mai_nha"


class LoiKhuyenMai(ValueError):
    def __init__(self, ma_http: int, cau: str) -> None:
        super().__init__(cau)
        self.ma_http = ma_http


# ---------------------------------------------------------------- phép tính (thuần)

def gia_sau_giam(gia: int, phan_tram: int) -> int:
    """Làm tròn XUỐNG tới đồng: lẻ thì khách được lợi, không bao giờ thu quá số đã báo."""
    return int(gia) * (100 - int(phan_tram)) // 100


def _gom(ct: Mapping[str, Any], ma: str) -> bool:
    return not ct["san_pham"] or ma in ct["san_pham"]


def _muc(ct: Mapping[str, Any], so_mon: int) -> int:
    return max((int(b["giam"]) for b in ct["bac"] if so_mon >= int(b["mua_tu"])), default=0)


def ap_dung(lines: Sequence[dict[str, Any]], ds: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """
    Trừ khuyến mãi vào từng dòng đơn.

    `don_gia` thành giá SAU giảm, giá niêm yết chuyển sang `gia_goc`: mọi nơi đọc
    đơn (vận đơn, sửa đơn, in đơn) đều dựa vào `don_gia × so_luong = thanh_tien`.
    """
    muc = [(ct, _muc(ct, sum(int(ln["so_luong"]) for ln in lines if _gom(ct, ln["ma"])))) for ct in ds]
    ra = []
    for ln in lines:
        ct, giam = max(((c, m) for c, m in muc if m and _gom(c, ln["ma"])),
                       key=lambda x: x[1], default=(None, 0))
        if ct is None:
            ra.append(dict(ln))
            continue
        gia = gia_sau_giam(ln["don_gia"], giam)
        ra.append({**ln, "gia_goc": ln["don_gia"], "don_gia": gia, "thanh_tien": gia * int(ln["so_luong"]),
                   "giam_phan_tram": giam, "khuyen_mai": ct["ten"]})
    return ra


def _gio(t: datetime) -> str:
    from agent.operations.lich_lam_viec import gio_vn

    return gio_vn(t).strftime("%H:%M ngày %d/%m/%Y")


def cho_san_pham(sp: Mapping[str, Any], ds: Iterable[Mapping[str, Any]]) -> dict[str, Any] | None:
    """Phần khuyến mãi đi kèm kết quả tra sản phẩm của AI. None = món này không giảm."""
    gia = int(sp.get("gia") or 0)
    hop = [ct for ct in ds if _gom(ct, str(sp.get("ma")))]
    if not gia or not hop:
        return None
    bac: list[dict[str, Any]] = []
    dung: list[Mapping[str, Any]] = []
    for tu in sorted({int(b["mua_tu"]) for ct in hop for b in ct["bac"]}):
        ct = max(hop, key=lambda c: _muc(c, tu))
        giam = _muc(ct, tu)
        if bac and giam <= bac[-1]["giam_phan_tram"]:
            continue
        sau = gia_sau_giam(gia, giam)
        dung.append(ct)
        bac.append({"mua_tu": tu, "giam_phan_tram": giam, "gia_moi_mon_sau_giam": sau,
                    "tiet_kiem_moi_mon": gia - sau,
                    # Theo TỪNG mức: chương trình toàn shop đếm cả đơn, chương trình riêng thì không.
                    "cach_dem": "chỉ đếm các món thuộc chương trình" if ct["san_pham"]
                                else "tổng số món trong đơn"})
    return {
        "ten": ", ".join(dict.fromkeys(ct["ten"] for ct in dung)),
        "bac": bac,
        "ket_thuc": _gio(min(ct["ket_thuc"] for ct in dung)),
        "ghi_chu": "Báo khách ngắn gọn mức giảm và hạn. Chỉ nói đúng các số ở đây, không cộng dồn, "
                   "không hứa thêm. Hệ thống tự trừ khi lên đơn.",
    }


def chuan_bac(bac: Sequence[Mapping[str, int]]) -> list[dict[str, int]]:
    ra = sorted(({"mua_tu": int(b["mua_tu"]), "giam": int(b["giam"])} for b in bac),
                key=lambda b: b["mua_tu"])
    for truoc, sau in pairwise(ra):
        if truoc["mua_tu"] == sau["mua_tu"]:
            raise LoiKhuyenMai(422, f"Có hai dòng cùng ghi mua từ {sau['mua_tu']} món.")
        if sau["giam"] <= truoc["giam"]:
            raise LoiKhuyenMai(422, f"Mua từ {sau['mua_tu']} món phải giảm nhiều hơn mua từ {truoc['mua_tu']} món.")
    return ra


# ---------------------------------------------------------------- CSDL

def _chan_nguon_ngoai() -> None:
    if danh_muc.dung_erp_ngoai():
        raise LoiKhuyenMai(409, "Cửa hàng đang lấy giá từ ERP. Hãy tạo khuyến mãi bên ERP.")


async def dang_chay() -> list[dict[str, Any]]:
    """Chương trình đang bật và đang trong giờ. Cửa hàng dùng ERP: luôn rỗng."""
    if danh_muc.dung_erp_ngoai():
        return []
    return [dict(r) for r in await db.fetch(
        "SELECT * FROM khuyen_mai_nha WHERE bat AND bat_dau <= now() AND now() < ket_thuc "
        "ORDER BY tao_luc, id")]


async def dang_chay_de_tu_van() -> list[dict[str, Any]]:
    """Như `dang_chay`, nhưng đọc hỏng thì coi như không có: AI báo giá thường, không báo giảm."""
    try:
        return await dang_chay()
    except Exception as exc:  # noqa: BLE001 — mất khuyến mãi không được làm mất câu trả lời giá
        await db.log_event("khuyen_mai.doc_loi", loi=f"{type(exc).__name__}: {exc}"[:200])
        return []


async def doan_cho_cau_hoi(cau: str) -> list[dict[str, Any]]:
    """
    Khách hỏi thẳng "có khuyến mãi không": trả như một đoạn tài liệu của cửa hàng.

    Đi đường tài liệu để câu trả lời có căn cứ như mọi câu khác, không phải mở
    thêm ngoại lệ ở lưới độ tin cậy.
    """
    if not _HOI_KHUYEN_MAI.search(bo_dau(cau or "")):
        return []
    if danh_muc.dung_erp_ngoai():
        return []
    try:
        ds = await dang_chay()
    except Exception as exc:  # noqa: BLE001 — không biết thì im, không được nói là "không có"
        await db.log_event("khuyen_mai.doc_loi", loi=f"{type(exc).__name__}: {exc}"[:200])
        return []
    if not ds:
        # Phải nói rõ. Để trống thì tài liệu khuyến mãi cũ trong kho tri thức
        # được đọc cho khách như còn hạn.
        return [{"tai_lieu": "Khuyến mãi đang chạy", "diem": 0.95, "nguon": NGUON,
                 "noi_dung": "Hiện không có chương trình giảm giá nào đang chạy. Tài liệu nào nói về "
                             "đợt giảm giá theo thời gian thì đợt đó đã hết."}]
    ten = {sp.get("ma"): sp.get("ten") for sp in await _hang_de_tu_van()} if any(ct["san_pham"] for ct in ds) else {}
    dong = []
    for ct in ds:
        mon = ", ".join(str(ten.get(m) or m) for m in ct["san_pham"]) or "tất cả sản phẩm"
        muc = "; ".join(f"mua từ {b['mua_tu']} món giảm {b['giam']}%" for b in ct["bac"])
        dong.append(f"Khuyến mãi «{ct['ten']}», áp dụng cho {mon}: {muc}. Hết hạn lúc {_gio(ct['ket_thuc'])}.")
    return [{"tai_lieu": "Khuyến mãi đang chạy", "diem": 0.95, "nguon": NGUON,
             "noi_dung": "\n".join(dong) + "\nCác chương trình không cộng dồn, mỗi món lấy mức cao nhất."}]


def muc_theo_mon(san_pham: Iterable[Mapping[str, Any]], ds: Sequence[Mapping[str, Any]]) -> dict[str, list[Muc]]:
    """Mức giảm của TỪNG món, kể cả món không giảm (danh sách rỗng)."""
    ra: dict[str, list[Muc]] = {}
    for sp in san_pham:
        gia = int(sp.get("gia") or 0)
        if gia:
            ra[chuan(sp.get("ten"))] = [
                Muc(int(b["mua_tu"]), int(b["giam"]), sau, gia - sau)
                for ct in ds if _gom(ct, str(sp.get("ma"))) for b in ct["bac"]
                for sau in (gia_sau_giam(gia, b["giam"]),)]
    return ra


async def _hang_de_tu_van() -> list[dict[str, Any]]:
    """Danh mục hỏng thì trả rỗng: khách vẫn được trả lời, lưới lời hứa thì chặn hết."""
    try:
        return (await danh_muc.lay_song()).get("san_pham", [])
    except Exception as exc:  # noqa: BLE001
        await db.log_event("khuyen_mai.doc_loi", loi=f"danh mục: {type(exc).__name__}: {exc}"[:200])
        return []


async def muc_dang_chay() -> dict[str, list[Muc]]:
    ds = await dang_chay_de_tu_van()
    return muc_theo_mon(await _hang_de_tu_van(), ds) if ds else {}


def chi_hoi_khuyen_mai(cau: str) -> bool:
    """
    Cả câu chỉ hỏi khuyến mãi, không kèm chuyện khác.

    Đoạn khuyến mãi khớp chắc chắn, nhưng nó chỉ là căn cứ cho phần khuyến mãi.
    "Có sale không, da em viêm dùng được không" thì vế sau vẫn chưa có căn cứ.
    """
    ve = [v for v in re.split(r"[,.;!?\n]+|\bva\b|\bvoi lai\b|\bcon\b", bo_dau(cau or "")) if v.strip()]
    hoi = [v for v in ve if _HOI_KHUYEN_MAI.search(v)]
    return bool(hoi) and all(len(v.split()) <= (12 if v in hoi else 3) for v in ve)


def _hien(r: Mapping[str, Any]) -> dict[str, Any]:
    return {"id": str(r["id"]), "ten": r["ten"], "bat_dau": r["bat_dau"].isoformat(),
            "ket_thuc": r["ket_thuc"].isoformat(), "bac": r["bac"], "san_pham": list(r["san_pham"]),
            "bat": r["bat"], "sua_luc": r["sua_luc"].isoformat(), "trang_thai": r["trang_thai"]}


async def danh_sach() -> list[dict[str, Any]]:
    _chan_nguon_ngoai()
    return [_hien(r) for r in await db.fetch(
        "SELECT *, CASE WHEN now() >= ket_thuc THEN 'da_het' WHEN NOT bat THEN 'dang_tat' "
        "WHEN now() < bat_dau THEN 'chua_bat_dau' ELSE 'dang_chay' END AS trang_thai "
        "FROM khuyen_mai_nha ORDER BY (now() >= ket_thuc), bat_dau DESC, id")]


async def luu(d: Mapping[str, Any], ma: UUID | None = None) -> UUID:
    """Tạo (`ma` rỗng) hoặc sửa một chương trình."""
    _chan_nguon_ngoai()
    if d["ket_thuc"] <= d["bat_dau"]:
        raise LoiKhuyenMai(422, "Giờ kết thúc phải sau giờ bắt đầu.")
    san_pham = list(dict.fromkeys(d["san_pham"]))
    co = {str(sp.get("ma")) for sp in (await danh_muc.lay_song()).get("san_pham", [])}
    if la := [m for m in san_pham if m not in co]:
        raise LoiKhuyenMai(422, f"Không có sản phẩm mang mã: {', '.join(la[:5])}. Hãy chọn lại.")
    gia_tri = (d["ten"], d["bat_dau"], d["ket_thuc"], chuan_bac(d["bac"]), san_pham, d["bat"])
    if ma is None:
        r = await db.fetchrow(
            "INSERT INTO khuyen_mai_nha (ten, bat_dau, ket_thuc, bac, san_pham, bat) "
            "VALUES ($1,$2,$3,$4,$5,$6) RETURNING id", *gia_tri)
    else:
        r = await db.fetchrow(
            "UPDATE khuyen_mai_nha SET ten=$1, bat_dau=$2, ket_thuc=$3, bac=$4, san_pham=$5, bat=$6, "
            "sua_luc=clock_timestamp() WHERE id=$7 AND ($8::timestamptz IS NULL OR sua_luc=$8) RETURNING id",
            *gia_tri, ma, d.get("sua_luc"))
        if r is None and await db.fetchrow("SELECT 1 FROM khuyen_mai_nha WHERE id=$1", ma):
            raise LoiKhuyenMai(409, "Chương trình này vừa được sửa bởi người khác. Hãy tải lại rồi sửa.")
    if r is None:
        raise LoiKhuyenMai(404, "Không tìm thấy chương trình này.")
    return r["id"]


async def xoa(ma: UUID) -> str:
    """Đơn cũ không đổi: tên và mức giảm đã chép vào từng dòng đơn."""
    _chan_nguon_ngoai()
    r = await db.fetchrow("DELETE FROM khuyen_mai_nha WHERE id=$1 RETURNING ten", ma)
    if r is None:
        raise LoiKhuyenMai(404, "Không tìm thấy chương trình này.")
    return r["ten"]
