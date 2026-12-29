"""
Thêm, sửa sản phẩm trong danh mục CỦA HỆ THỐNG (cửa hàng không dùng ERPNext).

VÌ SAO GHI `data/catalog.json` CHỨ KHÔNG LẬP BẢNG MỚI
-----------------------------------------------------
Tệp ấy đã là nguồn tên, giá, thành phần cho AI, màn Kho, lên đơn và trang Sức
khoẻ (xem `kho.py`). Thêm một bảng song song là có hai nơi cùng nói giá, và nơi
nào quên đọc bảng mới thì báo giá cũ mà không lỗi nào hiện. Tồn kho vẫn ở bảng
`ton_kho` như trước.

NGỪNG BÁN LÀ CHUYỂN SANG DANH SÁCH `ngung_ban`, KHÔNG PHẢI ĐẶT CỜ
----------------------------------------------------------------
`san_pham` xưa nay chỉ chứa hàng đang bán, và hơn chục chỗ đọc nó tin như vậy.
Đặt cờ thì chỗ nào quên lọc là AI chào món đã ngừng. Chuyển danh sách thì mọi
chỗ đúng sẵn; chỉ màn cần tên hàng cũ (Kho) mới đọc thêm danh sách kia.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import os
import re
import shutil
from typing import Any

from agent.config import settings
from agent.commerce import anh_san_pham, danh_muc, kho
from agent.core.tim_chu import bo_dau
from agent.erp import ho_so

# Mã thành tên thư mục ảnh và một đoạn URL, nên chỉ nhận ký tự an toàn.
MAU_MA = re.compile(r"[A-Z0-9][A-Z0-9_-]{0,59}")
ANH_TOI_DA = 5 * 1024 * 1024
TRUONG_SUA = ("ten", "gia", "loai", "dung_tich", "da_phu_hop", "van_de_ho_tro",
              "thanh_phan_chinh", "cach_dung", "luu_y")

# Đọc–sửa–ghi một tệp: hai người lưu cùng lúc mà không khoá thì món lưu trước
# biến mất. API chỉ chạy ở một tiến trình nên khoá trong tiến trình là đủ.
_khoa = asyncio.Lock()


class LoiSanPham(ValueError):
    def __init__(self, ma_http: int, thong_diep: str) -> None:
        super().__init__(thong_diep)
        self.ma_http = ma_http


def _chan_nguon_ngoai() -> None:
    """Giá do ERP giữ thì sản phẩm ghi vào tệp mang một mức giá không ai dùng."""
    if (settings.erp_loai or "tep").strip().lower() != "tep":
        raise LoiSanPham(409, "Cửa hàng đang lấy sản phẩm từ ERP: thêm và sửa sản phẩm ở bên ERP.")


def _doc() -> tuple[dict, bool]:
    """Trả (danh mục, có phải hàng mẫu đi kèm phần mềm không)."""
    try:
        d = danh_muc.doc_tu_tep(danh_muc.CATALOG_PATH, danh_muc.CATALOG_MAU)
        if not isinstance(d, dict) or not isinstance(d.get("san_pham"), list):
            raise ValueError("thiếu danh sách san_pham")
    except (OSError, ValueError) as exc:
        # Không coi là danh mục rỗng: lần lưu kế tiếp sẽ xoá sạch hàng cũ.
        raise LoiSanPham(503, "Tệp danh mục đang hỏng nên chưa lưu được. "
                              "Báo người kỹ thuật phục hồi data/catalog.json.") from exc
    # Tệp có thật vẫn là hàng mẫu nếu người dựng đã khai cờ `du_lieu_mau`.
    return d, d.get("du_lieu_mau") is True or not danh_muc.CATALOG_PATH.exists()


def _ghi(d: dict) -> None:
    """Ghi nguyên tử, giữ bản liền trước: mất điện giữa chừng không để lại tệp cụt."""
    dich = danh_muc.CATALOG_PATH
    dich.parent.mkdir(parents=True, exist_ok=True)
    if dich.exists():
        shutil.copyfile(dich, dich.with_name(dich.name + ".bak"))
    tam = dich.with_name(dich.name + ".tam")
    with tam.open("w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False, indent=2)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tam, dich)


def _xoa_bo_dem(ma: str) -> None:
    from agent.erp import nha_may

    # Cổng nhớ giá nhiều phút; không xoá thì AI còn báo giá cũ sau khi đã sửa.
    nha_may.cong().xoa_cache(ma)


def _phien_ban(sp: dict) -> str:
    return hashlib.sha256(json.dumps(sp, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:16]


def _chuan(s: Any) -> str:
    return " ".join(bo_dau(str(s or "")).lower().split())


def _sinh_ma(ten: str, da_dung: set[str]) -> str:
    """"Son dưỡng Mật Ong" -> SDMO-01. Người nhập không phải nghĩ mã."""
    chu = "".join(w[0] for w in re.findall(r"[a-z0-9]+", _chuan(ten)))[:8].upper() or "SP"
    so = 1
    while f"{chu}-{so:02d}" in da_dung:
        so += 1
    return f"{chu}-{so:02d}"


def _hien(sp: dict, ton: dict[str, int], ngung: bool) -> dict:
    ma = str(sp.get("ma") or "")
    ra = {k: sp.get(k) or ([] if k in ("da_phu_hop", "van_de_ho_tro", "thanh_phan_chinh") else "")
          for k in TRUONG_SUA}
    return {**ra, "ma": ma, "du_tu_van": ho_so.du_tu_van(sp), "gia": sp.get("gia"), "ton": ton.get(ma), "ngung_ban": ngung,
            "co_anh": anh_san_pham._anh_san_pham(ma) is not None,
            "anh_gui_duoc": anh_san_pham._nguon_anh(ma) == "chup", "phien_ban": _phien_ban(sp)}


async def danh_sach() -> dict:
    _chan_nguon_ngoai()
    d, la_mau = _doc()
    ton = await kho.lay_tat_ca()
    sp = [_hien(x, ton, False) for x in d["san_pham"]] + [_hien(x, ton, True) for x in d.get("ngung_ban", [])]
    return {"la_hang_mau": la_mau,
            "ten_cua_hang": "" if la_mau else str(d.get("thuong_hieu") or ""),
            "nhom": sorted({x["loai"] for x in sp if x["loai"]} if not la_mau else set()),
            "san_pham": sp}


def _tim(d: dict, ma: str) -> tuple[list, int]:
    for ds in (d["san_pham"], d.get("ngung_ban", [])):
        for i, x in enumerate(ds):
            if x.get("ma") == ma:
                return ds, i
    raise LoiSanPham(404, f"Không có sản phẩm mã {ma}.")


def _chan_trung_ten(d: dict, moi: dict) -> None:
    # Hai món trùng tên và quy cách thì AI không biết khách hỏi món nào.
    khoa = (_chuan(moi["ten"]), _chuan(moi.get("dung_tich")))
    for x in [*d["san_pham"], *d.get("ngung_ban", [])]:
        if x.get("ma") != moi["ma"] and (_chuan(x.get("ten")), _chuan(x.get("dung_tich"))) == khoa:
            raise LoiSanPham(409, f"Sản phẩm này đã có, mã {x.get('ma')}. "
                                  "Nếu là loại khác, hãy ghi thêm quy cách để phân biệt.")


async def tao(du_lieu: dict, *, ma: str, so_luong: int, ten_cua_hang: str) -> dict:
    _chan_nguon_ngoai()
    async with _khoa:
        d, la_mau = _doc()
        ma_mau: list[str] = []
        if la_mau:
            # Món thật đầu tiên thay toàn bộ hàng mẫu: để lẫn thì AI chào khách
            # những món cửa hàng không có.
            ma_mau = [str(x.get("ma")) for x in d["san_pham"]]
            d = {"san_pham": [], "don_hang": []}
        if ten_cua_hang:
            d["thuong_hieu"] = ten_cua_hang
        # Tính cả mã mẫu và mã còn dòng tồn: dùng lại là món mới thừa hưởng số tồn
        # không phải của nó.
        da_dung = {str(x.get("ma")) for x in [*d["san_pham"], *d.get("ngung_ban", [])]}
        da_dung |= set(ma_mau) | set(await kho.lay_tat_ca())
        if ma and ma in da_dung:
            raise LoiSanPham(409, f"Mã {ma} đã dùng rồi. Để trống ô mã, hệ thống tự đặt.")
        sp = {"ma": ma or _sinh_ma(du_lieu["ten"], da_dung), **du_lieu, "ton_kho": 0}
        _chan_trung_ten(d, sp)
        d["san_pham"].append(sp)
        tep = danh_muc.CATALOG_PATH
        cu = tep.read_bytes() if tep.exists() else None
        if la_mau and cu is not None:
            # Cất riêng, không dùng `.bak`: bản ấy bị ghi đè ngay ở lần lưu sau.
            tep.with_name("catalog.hang-mau.json").write_bytes(cu)
        _ghi(d)
        try:
            await kho.dong_bo_tu_danh_muc([sp])
            if so_luong:
                await kho.nhap_hang(sp["ma"], so_luong, "Tồn ban đầu khi thêm sản phẩm")
        except Exception as exc:
            # Trả tệp về như cũ. Để lại món nửa vời thì người nhập thấy báo lỗi,
            # bấm lại bị báo trùng tên, và số lượng vừa gõ mất không dấu vết.
            if cu is None:
                tep.unlink(missing_ok=True)
            else:
                tep.write_bytes(cu)
            raise LoiSanPham(503, "Chưa lưu được sản phẩm vì kho đang lỗi. Hãy bấm Lưu lại sau ít phút.") from exc
        finally:
            _xoa_bo_dem(sp["ma"])
        if ma_mau:
            await kho.don_hang_mau(ma_mau)
    return _hien(sp, await kho.lay_tat_ca(), False)


async def sua(ma: str, du_lieu: dict, phien_ban: str, *, duoc_doi_gia: bool) -> tuple[dict, bool]:
    """Trả (sản phẩm, giá có đổi không). Trường không có trên form được giữ nguyên."""
    _chan_nguon_ngoai()
    async with _khoa:
        d, la_mau = _doc()
        if la_mau:
            raise LoiSanPham(409, "Đây là hàng mẫu. Hãy thêm sản phẩm thật đầu tiên, hàng mẫu sẽ tự biến mất.")
        ds, i = _tim(d, ma)
        cu = ds[i]
        if _phien_ban(cu) != phien_ban:
            raise LoiSanPham(409, "Có người vừa sửa sản phẩm này. Đóng form và mở lại để xem bản mới.")
        doi_gia = cu.get("gia") != du_lieu["gia"]
        if doi_gia and not duoc_doi_gia:
            raise LoiSanPham(403, "Tài khoản của bạn không có quyền đổi giá bán.")
        moi = {**cu, **du_lieu}
        _chan_trung_ten(d, moi)
        ds[i] = moi
        _ghi(d)
    _xoa_bo_dem(ma)
    return _hien(moi, await kho.lay_tat_ca(), ds is not d["san_pham"]), doi_gia


async def doi_trang_thai(ma: str, ngung_ban: bool) -> dict:
    _chan_nguon_ngoai()
    async with _khoa:
        d, la_mau = _doc()
        if la_mau:
            raise LoiSanPham(409, "Đây là hàng mẫu, không cần ngừng bán.")
        ds, i = _tim(d, ma)
        sp = ds.pop(i)
        d.setdefault("ngung_ban", [])
        (d["ngung_ban"] if ngung_ban else d["san_pham"]).append(sp)
        _ghi(d)
    _xoa_bo_dem(ma)
    return _hien(sp, await kho.lay_tat_ca(), ngung_ban)


async def luu_anh(ma: str, noi_dung: bytes, la_anh_that: bool) -> None:
    """Dashboard đã đổi ảnh sang JPEG; máy chủ không có thư viện ảnh nên chỉ nhận JPEG."""
    _chan_nguon_ngoai()
    if len(noi_dung) > ANH_TOI_DA:
        raise LoiSanPham(413, "Ảnh lớn hơn 5 MB.")
    if not noi_dung.startswith(b"\xff\xd8\xff"):
        raise LoiSanPham(422, "Tệp này không phải ảnh JPEG.")
    async with _khoa:
        d, la_mau = _doc()
        _tim(d, ma)
        if la_mau or not MAU_MA.fullmatch(ma.upper()):
            raise LoiSanPham(409, "Không thêm ảnh cho sản phẩm này được.")
        thu_muc = anh_san_pham.ANH_DIR / ma
        thu_muc.mkdir(parents=True, exist_ok=True)
        # Bỏ nguồn cũ TRƯỚC khi đổi ảnh: đứt giữa chừng thì thành "không rõ
        # nguồn" và không gửi, thay vì ảnh mới mang nhãn "ảnh thật" của ảnh cũ.
        tam = thu_muc / "anh.tam"
        tam.write_bytes(noi_dung)
        manifest = thu_muc / "manifest.json"
        manifest.unlink(missing_ok=True)
        os.replace(tam, thu_muc / "img_00.jpg")
        for cu in thu_muc.glob("img_*.jpg"):
            if cu.name != "img_00.jpg":
                cu.unlink()
        manifest.write_text(json.dumps(
            {"ma": ma, "nguon": "chup" if la_anh_that else "minh_hoa", "anh": ["img_00.jpg"]},
            ensure_ascii=False), encoding="utf-8")
