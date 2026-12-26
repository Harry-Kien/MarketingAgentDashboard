"""
Tệp tải lên (.docx .pdf .xlsx .txt .md) -> chữ để NGƯỜI soát trước khi nạp kho.

CHỈ TÁCH CHỮ, KHÔNG LƯU
-----------------------
Kết quả đổ vào form "Nạp tài liệu" chứ không thành bản nháp ngay. Tách chữ là
phép đoán: PDF không biết đâu là bảng, tệp Word cũ mất dấu tiếng Việt. Chỉ mắt
người thấy được chỗ sai, và họ chỉ nhìn khi chữ nằm sẵn trong ô sửa được. Từ
đó trở đi vẫn là đường Nháp -> Xuất bản cũ, không có đường nạp thứ hai.

ĐỌC THIẾU THÌ PHẢI NÓI
----------------------
Trang quét ảnh, công thức chưa tính, trang tính ẩn, cột giá bị bỏ: mỗi thứ một
dòng `canh_bao`. Không cứu được thì từ chối cả tệp — không bao giờ cắt cụt rồi
trả về như đủ.

CHẠY Ở TIẾN TRÌNH CON (`tach_rieng`)
------------------------------------
Không phải vì nhanh. Một PDF dựng khéo làm bộ đọc chạy hàng phút; ở luồng phụ
thì không dừng được và GIL của nó làm chậm cả việc trả lời khách. Tiến trình
con thì giết được đúng hạn, và không mang biến môi trường nào của hệ thống —
tệp lạ có khai thác được thư viện đọc cũng không thấy khoá. Vì vậy module này
KHÔNG được import `agent.config` hay `agent.db`.
"""
from __future__ import annotations

import io
import json
import os
import re
import subprocess
import sys
import unicodedata
import zipfile
from collections.abc import Iterator
from dataclasses import asdict, dataclass, field
from datetime import date, datetime, time
from pathlib import Path, PurePosixPath
from typing import Any

from agent.tri_thuc import kd01

TEP_TOI_DA = 10 * 1024 * 1024
GIAI_NEN_TOI_DA = 100 * 1024 * 1024
TRANG_PDF_TOI_DA = 300
KY_TU_TOI_DA = 200_000
# Khớp TOI_THIEU của form nạp tài liệu (`DocBody.text`).
KY_TU_TOI_THIEU = 20
# Bằng `size` của `rag.chunk_text`. Hàm ấy nay tự cắt đoạn dài bằng cùng phép
# cắt (để đường dán tay và đồng bộ Google cũng được bảo vệ); cắt trước ở đây
# để bản xem trước trên form cho thấy đúng các đoạn sẽ vào kho. Hai nơi phải
# cùng ngưỡng — có test canh (`test_chia_doan.py`).
DOAN_TOI_DA = 900
# Trần của `DocBody.item_codes` và của ô nhập trên form.
MA_HANG_TOI_DA = 200

HAN_GIAY = 30
LENH_CON: tuple[str, ...] = ("-m", "agent.tri_thuc.tach_tep")
_GOC = Path(__file__).resolve().parents[2]

_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_FALLBACK = "{http://schemas.openxmlformats.org/markup-compatibility/2006}Fallback"
_OLE = b"\xd0\xcf\x11\xe0"


class LoiTep(ValueError):
    """Không nạp được tệp; thông điệp viết cho người tải tệp đọc."""


@dataclass(slots=True)
class KetQuaTach:
    ten: str
    van_ban: str
    canh_bao: list[str] = field(default_factory=list)
    item_codes: list[str] = field(default_factory=list)


# ---------------- Chung ----------------

def _ten_tai_lieu(ten_tep: str) -> str:
    ten = PurePosixPath(ten_tep.replace("\\", "/")).stem
    ten = unicodedata.normalize("NFC", re.sub(r"[_\s]+", " ", ten)).strip()
    return ten[:200] or "Tài liệu tải lên"


def _mo_zip(du_lieu: bytes, phai_co: str, loai: str) -> zipfile.ZipFile:
    if du_lieu.startswith(_OLE):
        raise LoiTep(f"Tệp {loai} này có mật khẩu hoặc ở định dạng cũ. "
                     "Gỡ mật khẩu hoặc lưu lại theo định dạng mới rồi tải lên.")
    try:
        z = zipfile.ZipFile(io.BytesIO(du_lieu))
        cac_tep = z.infolist()
    except zipfile.BadZipFile as exc:
        raise LoiTep(f"Không đọc được: tệp hỏng hoặc không phải tệp {loai}.") from exc
    # Kích thước khai gian cũng không qua được: `zipfile` dừng đọc ở đúng số khai.
    if sum(t.file_size for t in cac_tep) > GIAI_NEN_TOI_DA:
        raise LoiTep(f"Tệp giải nén ra quá lớn (trên {GIAI_NEN_TOI_DA // 1024 // 1024} MB), không mở.")
    if phai_co not in z.namelist():
        raise LoiTep(f"Không đọc được: tệp hỏng hoặc không phải tệp {loai}.")
    return z


def _cat_doan(doan: str) -> Iterator[str]:
    """Cắt đoạn quá dài ở xuống dòng, rồi hết câu, rồi khoảng trắng."""
    doan = doan.strip()
    while len(doan) > DOAN_TOI_DA:
        khuc = doan[:DOAN_TOI_DA]
        cho = khuc.rfind("\n")
        if cho < DOAN_TOI_DA // 3:
            cau = [m.end() for m in re.finditer(r"[.!?;:…](?=\s)", khuc)]
            cho = cau[-1] if cau else khuc.rfind(" ")
        if cho <= 0:
            cho = DOAN_TOI_DA
        yield doan[:cho].strip()
        doan = doan[cho:].strip()
    if doan:
        yield doan


def _don_chu(van_ban: str) -> str:
    # NFC: PDF và máy Mac lưu dấu rời; để nguyên thì tìm theo từ khoá không
    # khớp câu khách gõ. Ký tự điều khiển: Postgres từ chối \x00.
    van_ban = unicodedata.normalize("NFC", van_ban).replace("\r\n", "\n").replace("\r", "\n")
    van_ban = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\ufeff\u00ad\u200b]", "", van_ban)
    van_ban = re.sub(r"[ \t\u00a0]+", " ", van_ban)
    cac_doan = re.split(r"\n\s*\n", van_ban)
    return "\n\n".join(khuc for d in cac_doan for khuc in _cat_doan(d))


def _la_chu_tcvn3(van_ban: str) -> bool:
    """Chữ gõ bằng phông .VnTime đọc ra "hµng", "s¸ch". Đòi ba ký hiệu KHÁC
    nhau nằm sát chữ cái: một mình "BLANICA®" lặp nhiều lần là chữ bình thường."""
    dau = "«®¸µ¶·¹¨¾¼½¬§"
    sat = re.findall(rf"(?<=[^\W\d_])[{dau}]|[{dau}](?=[^\W\d_])", van_ban)
    return len(set(sat)) >= 3


# ---------------- Word ----------------

def _chu_trong(nut: Any) -> str:
    """Chữ của một đoạn Word, kể cả trong liên kết, ô nội dung và hộp chữ."""
    ra: list[str] = []
    for con in nut:
        if con.tag == _FALLBACK:          # bản sao cho Word đời cũ của cùng hộp chữ
            continue
        if con.tag == f"{_W}t":
            ra.append(con.text or "")
        elif con.tag == f"{_W}tab":
            ra.append(" ")
        elif con.tag in (f"{_W}br", f"{_W}cr"):
            ra.append("\n")
        else:
            ra.append(_chu_trong(con))
    return "".join(ra)


def _gan_nhat(nut: Any, the: str) -> Iterator[Any]:
    """Như `iter` nhưng không chui vào phần tử đã khớp: bảng lồng trong ô đã
    được đọc cùng ô ấy, duyệt thêm lần nữa là lặp chữ."""
    for con in nut:
        if con.tag == the:
            yield con
        else:
            yield from _gan_nhat(con, the)


def _chu_o(o: Any) -> str:
    return " ".join(" ".join(_khoi_word(o)).split())


def _bang_word(bang: Any) -> Iterator[str]:
    hang = []
    for tr in _gan_nhat(bang, f"{_W}tr"):
        o = [_chu_o(tc) for tc in _gan_nhat(tr, f"{_W}tc")]
        if any(o):
            hang.append(o)
    if not hang:
        return
    rong = len(hang[0])
    if rong >= 3 and len(hang) > 1:
        # Mỗi hàng mang theo tên cột để còn nghĩa khi bị cắt rời khỏi tiêu đề.
        for h in hang[1:]:
            if len(h) == rong:
                yield "\n".join(f"{td}: {o}" if td else o for td, o in zip(hang[0], h, strict=True) if o)
            else:
                yield " | ".join(o for o in h if o)
        return
    # Bảng hai cột thường KHÔNG có hàng tiêu đề ("Giờ mở cửa | 8h-21h"); coi
    # hàng đầu là tiêu đề thì mọi dòng sau mang nhãn sai.
    yield from (": ".join(o for o in h if o) for h in hang)


def _khoi_word(nut: Any) -> Iterator[str]:
    for con in nut:
        if con.tag == f"{_W}p":
            chu = _chu_trong(con).strip()
            if chu:
                muc = con.find(f"{_W}pPr/{_W}numPr") is not None
                yield f"- {chu}" if muc else chu
        elif con.tag == f"{_W}tbl":
            yield from _bang_word(con)
        elif con.tag != _FALLBACK:
            yield from _khoi_word(con)


def _tu_docx(du_lieu: bytes) -> KetQuaTach:
    from defusedxml import DefusedXmlException
    from defusedxml.ElementTree import ParseError, fromstring

    z = _mo_zip(du_lieu, "word/document.xml", "Word (.docx)")
    try:
        goc = fromstring(z.read("word/document.xml"), forbid_dtd=True)
    except (DefusedXmlException, ParseError, zipfile.BadZipFile, RuntimeError) as exc:
        raise LoiTep("Không đọc được: nội dung tệp Word hỏng hoặc không an toàn.") from exc
    canh_bao = []
    so_anh = sum(t.startswith("word/media/") for t in z.namelist())
    if so_anh:
        canh_bao.append(f"Tệp có {so_anh} ảnh. Chữ nằm trong ảnh không đọc được, cần gõ thêm nếu quan trọng.")
    return KetQuaTach("", "\n\n".join(_khoi_word(goc)), canh_bao)


# ---------------- PDF ----------------

_DAU_MUC = re.compile(r"^(?:[-•●▪*–+]|\d+[.)]|[a-zđ][.)]|[IVX]+[.)])\s*")


def _noi_dong(trang: str) -> str:
    """PDF xuống dòng theo bề rộng trang, không theo câu. Nối lại để mỗi đoạn
    là một ý, nếu không chunk cắt giữa câu."""
    ra: list[str] = []
    dai_dong_truoc = 0
    for dong in (d.strip() for d in trang.splitlines()):
        if not dong:
            dai_dong_truoc = 0
            continue
        noi = (
            ra and dai_dong_truoc
            and not re.search(r"[.!?;:…]$", ra[-1])
            and not _DAU_MUC.match(dong)
            and (dong[0].islower() or dai_dong_truoc >= 60)
        )
        if noi:
            ra[-1] = f"{ra[-1]} {dong}"
        else:
            ra.append(dong)
        dai_dong_truoc = len(dong)
    return "\n\n".join(ra)


def _liet_ke_trang(trang: list[int]) -> str:
    return ", ".join(map(str, trang[:15])) + ("…" if len(trang) > 15 else "")


def _tu_pdf(du_lieu: bytes) -> KetQuaTach:
    from pypdf import PdfReader

    if b"%PDF-" not in du_lieu[:1024]:
        raise LoiTep("Không đọc được: tệp hỏng hoặc không phải tệp PDF.")
    doc = PdfReader(io.BytesIO(du_lieu))
    if doc.is_encrypted and not doc.decrypt(""):
        raise LoiTep("PDF này có mật khẩu. Gỡ mật khẩu rồi tải lại.")
    so_trang = len(doc.pages)
    if so_trang > TRANG_PDF_TOI_DA:
        raise LoiTep(f"PDF có {so_trang} trang, quá {TRANG_PDF_TOI_DA}. Hãy chia thành nhiều tệp.")
    phan: list[str] = []
    trong: list[int] = []
    tong = 0
    for i, trang in enumerate(doc.pages, 1):
        chu = trang.extract_text() or ""
        if len("".join(chu.split())) < 3:
            trong.append(i)
            continue
        phan.append(_noi_dong(chu))
        tong += len(chu)
        if tong > KY_TU_TOI_DA * 2:       # chắc chắn quá trần: thôi đọc tiếp
            break
    if not phan:
        raise LoiTep("PDF này chỉ có ảnh quét, không có chữ để đọc. "
                     "Hãy dùng bản PDF xuất từ Word, hoặc gõ lại nội dung.")
    canh_bao = []
    if trong:
        canh_bao.append(f"Không đọc được chữ ở trang {_liet_ke_trang(trong)} / {so_trang} "
                        "(trang trống hoặc ảnh quét).")
    return KetQuaTach("", "\n\n".join(phan), canh_bao)


# ---------------- Excel ----------------

def _o_excel(o: Any) -> str:
    """Giá trị ô như người mở Excel nhìn thấy."""
    v = o.value
    if v is None:
        return ""
    if isinstance(v, bool):
        return "Có" if v else "Không"
    if isinstance(v, (int, float)):
        if "%" in (o.number_format or ""):
            return f"{v * 100:.10g}%"
        return f"{v:.15g}"
    if isinstance(v, datetime):
        return v.strftime("%d/%m/%Y" if v.time() == time(0) else "%d/%m/%Y %H:%M")
    if isinstance(v, date):
        return v.strftime("%d/%m/%Y")
    if isinstance(v, time):
        return v.strftime("%H:%M")
    # Dòng trống trong ô sẽ bị hiểu là hết đoạn, tách câu trả lời khỏi tên cột.
    return re.sub(r"\n\s*\n+", "\n", str(v)).strip()


def _tach_dau_bang(hang: list[list[str]]) -> tuple[list[str], list[list[str]]]:
    """
    (chữ phía trên bảng, bảng bắt đầu từ hàng tiêu đề).

    Bảng tự kẻ hay có tên cửa hàng, ngày lập ở trên cùng. Hàng tiêu đề là hàng
    đầu tiên kín ít nhất nửa bề rộng bảng.
    """
    hang = [h for h in hang if any(h)]
    rong = max((sum(map(bool, h)) for h in hang), default=0)
    if rong < 2:
        return [" ".join(filter(None, h)) for h in hang], []
    for i, h in enumerate(hang):
        if sum(map(bool, h)) >= max(2, rong / 2):
            return [" ".join(filter(None, t)) for t in hang[:i]], hang[i:]
    return [], hang


def _tu_xlsx(du_lieu: bytes) -> KetQuaTach:
    import openpyxl

    _mo_zip(du_lieu, "xl/workbook.xml", "Excel (.xlsx)")
    # Hai lượt: `data_only` cho kết quả Excel đã tính; lượt kia để biết ô nào
    # là công thức mà CHƯA có kết quả — ô ấy đọc ra rỗng, y như ô trống thật.
    gia_tri = openpyxl.load_workbook(io.BytesIO(du_lieu), read_only=True, data_only=True)
    cong_thuc = openpyxl.load_workbook(io.BytesIO(du_lieu), read_only=True)
    phan: list[str] = []
    da_bo: list[str] = []
    ma_hang: list[str] = []
    an: list[str] = []
    chua_tinh = loi = tong = 0
    for ws in gia_tri.worksheets:
        if ws.sheet_state != "visible":
            an.append(ws.title)
            continue
        ws_ct = cong_thuc[ws.title]
        # Kích thước ghi trong tệp do phần mềm khác xuất ra có thể sai, và
        # openpyxl tin nó: khai "A1" là chỉ đọc được một ô.
        ws.reset_dimensions()
        ws_ct.reset_dimensions()
        hang: list[list[str]] = []
        for h, h_ct in zip(ws.iter_rows(), ws_ct.iter_rows(), strict=True):
            dong = []
            for o, o_ct in zip(h, h_ct, strict=True):
                if o.value is None and o_ct.data_type == "f":
                    chua_tinh += 1
                chu = _o_excel(o)
                if o.data_type == "e":
                    loi += 1
                    chu = ""
                dong.append(chu)
                tong += len(chu)
            hang.append(dong)
            if tong > KY_TU_TOI_DA * 2:
                raise LoiTep(_QUA_DAI)
        dau, bang = _tach_dau_bang(hang)
        loc = kd01.loc_bang(ws.title, bang)
        phan += [p for p in ("\n\n".join(dau), loc.van_ban) if p]
        da_bo += loc.da_bo
        ma_hang += [m for m in loc.item_codes if m not in ma_hang]
    canh_bao = []
    if da_bo:
        canh_bao.append(
            f"Đã bỏ {len(da_bo)} cột/ô có giá, tồn kho hoặc khuyến mãi: {_vi_du(da_bo)}. "
            "AI lấy các số này từ danh mục và kho, không lấy từ tài liệu.")
    if an:
        canh_bao.append(f"Bỏ qua trang tính đang ẩn: {_vi_du(an)}.")
    if chua_tinh:
        canh_bao.append(f"{chua_tinh} ô công thức chưa có kết quả nên bị trống. "
                        "Mở tệp bằng Excel, lưu lại rồi tải lên.")
    if loi:
        canh_bao.append(f"{loi} ô đang báo lỗi trong Excel (như #N/A) nên bị bỏ trống.")
    if not phan:
        raise LoiTep(" ".join(["Không có nội dung nào dùng được trong tệp Excel.", *canh_bao]))
    if len(ma_hang) > MA_HANG_TOI_DA or len(", ".join(ma_hang)) > 2000:
        canh_bao.append(f"Có {len(ma_hang)} mã sản phẩm, quá nhiều để gắn vào một tài liệu nên để trống ô mã.")
        ma_hang = []
    return KetQuaTach("", "\n\n".join(phan), canh_bao, ma_hang)


# ---------------- Văn bản ----------------

def _tu_van_ban(du_lieu: bytes) -> KetQuaTach:
    bang_ma = "utf-16" if du_lieu[:2] in (b"\xff\xfe", b"\xfe\xff") else "utf-8-sig"
    try:
        return KetQuaTach("", du_lieu.decode(bang_ma))
    except UnicodeDecodeError as exc:
        raise LoiTep("Tệp chữ không ở bảng mã UTF-8 nên dấu tiếng Việt sẽ hỏng. "
                     "Mở bằng Notepad, chọn Lưu thành, mã hoá UTF-8 rồi tải lại.") from exc


_BO_DOC = {".docx": _tu_docx, ".pdf": _tu_pdf, ".xlsx": _tu_xlsx, ".txt": _tu_van_ban, ".md": _tu_van_ban}
_DOI_CU = {".doc": ".docx", ".docm": ".docx", ".xls": ".xlsx", ".xlsm": ".xlsx"}
_QUA_DAI = f"Tệp có hơn {KY_TU_TOI_DA:,} ký tự. Hãy chia thành nhiều tệp nhỏ theo chủ đề.".replace(",", ".")


def _vi_du(muc: list[str], toi_da: int = 5) -> str:
    return "; ".join(m[:120] for m in muc[:toi_da]) + (f"; và {len(muc) - toi_da} mục nữa" if len(muc) > toi_da else "")


def tach(ten_tep: str, du_lieu: bytes) -> KetQuaTach:
    """Tách chữ ngay trong tiến trình này. Máy chủ gọi `tach_rieng`, không gọi thẳng."""
    duoi = PurePosixPath(ten_tep.replace("\\", "/")).suffix.lower()
    if duoi in _DOI_CU:
        raise LoiTep(f"Chưa đọc được tệp {duoi}. Mở tệp, chọn Lưu thành {_DOI_CU[duoi]} rồi tải lại.")
    if duoi not in _BO_DOC:
        raise LoiTep("Chỉ nhận tệp " + ", ".join(_BO_DOC) + ".")
    if not du_lieu:
        raise LoiTep("Tệp rỗng.")
    try:
        kq = _BO_DOC[duoi](du_lieu)
    except LoiTep:
        raise
    except Exception as exc:  # noqa: BLE001 — thư viện đọc ném đủ loại lỗi trên tệp hỏng
        raise LoiTep(f"Không đọc được tệp {duoi}: tệp hỏng hoặc có cấu trúc lạ ({type(exc).__name__}).") from exc
    kq.ten = _ten_tai_lieu(ten_tep)
    kq.van_ban = _don_chu(kq.van_ban)
    if len(kq.van_ban) < KY_TU_TOI_THIEU:
        raise LoiTep("Tệp gần như không có chữ nào đọc được.")
    if len(kq.van_ban) > KY_TU_TOI_DA:
        raise LoiTep(_QUA_DAI)
    if _la_chu_tcvn3(kq.van_ban):
        kq.canh_bao.append("Chữ có vẻ gõ bằng phông chữ cũ (.VnTime/TCVN3) nên dấu bị sai. "
                           "Hãy chuyển tệp sang Unicode trước khi nạp.")
    if "\ufffd" in kq.van_ban:
        kq.canh_bao.append("Có ký tự không đọc được (hiện là \ufffd). Hãy soát và sửa lại.")
    # `kd01` cố ý bắt thừa vì ở đó nó chặn; đây chỉ nhắc, mà nhắc nhầm mọi dòng
    # có "đánh giá" thì người ta thôi đọc cả lời nhắc đúng.
    gia = [d for d in kd01.vi_pham(kq.van_ban)
           if kd01.la_dong_thuong_mai(re.sub("đánh giá", "", d, flags=re.IGNORECASE))]
    if gia:
        kq.canh_bao.append(
            f"Có {len(gia)} dòng nhắc tới giá, tồn kho hoặc khuyến mãi: {_vi_du(gia, 3)}. "
            "Nếu là giá sản phẩm thì nên xoá, vì AI sẽ nói lại đúng số này kể cả khi giá đã đổi.")
    return kq


# ---------------- Tiến trình con ----------------

def moi_truong_con() -> dict[str, str]:
    giu = ("SYSTEMROOT", "PATH", "TEMP", "TMP", "LANG")   # tối thiểu để Python khởi động
    return {k: os.environ[k] for k in giu if k in os.environ} | {"PYTHONUTF8": "1"}


def tach_rieng(ten_tep: str, du_lieu: bytes) -> KetQuaTach:
    """Như `tach`, ở tiến trình con có hạn giờ. Hàm CHẶN — gọi qua `asyncio.to_thread`."""
    try:
        chay = subprocess.run(
            [sys.executable, *LENH_CON],
            input=json.dumps(ten_tep).encode() + b"\n" + du_lieu,
            capture_output=True, timeout=HAN_GIAY, cwd=_GOC, env=moi_truong_con(), check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise LoiTep(f"Đọc tệp quá lâu (trên {HAN_GIAY} giây) nên đã dừng. Hãy chia nhỏ tệp.") from exc
    try:
        ra = json.loads(chay.stdout)
    except ValueError as exc:
        # Lỗi của TA hoặc tiến trình con bị giết — không đổ cho tệp của người dùng.
        cuoi = chay.stderr.decode("utf-8", "replace").strip().splitlines()[-1:]
        raise RuntimeError(f"Tiến trình đọc tệp dừng bất thường (mã {chay.returncode}): {cuoi}") from exc
    if "loi" in ra:
        raise LoiTep(ra["loi"])
    return KetQuaTach(**ra)


def _chay_con() -> None:
    dau, _, du_lieu = sys.stdin.buffer.read().partition(b"\n")
    try:
        ra = asdict(tach(json.loads(dau), du_lieu))
    except LoiTep as exc:
        ra = {"loi": str(exc)}
    sys.stdout.buffer.write(json.dumps(ra).encode())


if __name__ == "__main__":
    _chay_con()
