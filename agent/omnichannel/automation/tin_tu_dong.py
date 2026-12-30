"""
Tin nhắn tự động (BA-AI-06) — bốn loại câu cố định máy tự gửi cho khách.

    chao_mung   tin ĐẦU TIÊN của khách trong hội thoại
    ngoai_gio   khách nhắn ngoài giờ làm việc (lịch SLA & Giờ làm việc) hoặc
                trong khung thời gian tùy chỉnh
    vang_mat    hội thoại chờ nhân viên mà X phút chưa ai trả lời (vòng nền)
    tu_khoa     tin khách chứa từ khóa → câu trả lời soạn sẵn

PHỐI HỢP AI AGENT (chốt BA-AI-06)
---------------------------------
Công tắc AI toàn cục (`runtime.enabled()`, nguồn PostgreSQL `cau_hinh_agent`):

  * AI Agent BẬT  → tạm ngừng TOÀN BỘ tin nhắn tự động (cả 4 loại, vòng nền
                    Vắng mặt và hủy các job `ttd:*` đang chờ trong outbox),
                    kể cả hội thoại đã chuyển nhân viên hoặc kênh tắt AI riêng.
                    Trạng thái bật/tắt đã lưu của từng mẫu được giữ nguyên.
  * AI Agent TẮT  → tự khôi phục theo cấu hình đã lưu; KHÔNG gửi bù tin đã
                    bỏ qua trong lúc AI bật (cả tin vào lẫn lượt chờ vắng mặt).
  * Không còn tùy chọn «Trả lời thay AI».

THỨ TỰ ƯU TIÊN (cố định trong mã)
---------------------------------
Mỗi tin khách nhận TỐI ĐA MỘT tin tự động. Nhiều loại cùng khớp thì:

    1. tu_khoa   — trả lời đúng điều khách hỏi
    2. ngoai_gio — cho khách biết khung giờ phục vụ
    3. chao_mung — câu chung nhất

Cùng loại thì theo `thu_tu` (nhỏ trước), rồi lúc tạo, rồi id. Câu bị bỏ vì
ĐÃ GỬI theo tần suất (chống gửi trùng) thì câu kế tiếp được xét.

KHÔNG CẮT NGANG NHÂN VIÊN & LOẠI TRỪ TUYỆT ĐỐI
----------------------------------------------
  * Nhân viên vừa nhắn khách trong 30 phút qua → KHÔNG loại nào gửi.
  * Hội thoại đã có nhân viên trò chuyện trước đó → chỉ gửi báo vắng
    (`ngoai_gio`, `vang_mat`), không tự gửi trả lời nội dung (`chao_mung`,
    `tu_khoa`).
  * Không bao giờ gửi vào: nhóm Zalo, Phòng thử, bình luận dưới bài đăng,
    hội thoại bật «Duyệt trước khi gửi», hội thoại đã giải quyết/đóng, lúc
    AI đang soạn câu, hoặc khi khách vừa nhận câu báo chuyển người.

ĐƯỜNG GỬI
---------
Chỉ qua `OutboundService.queue_text` (outbox), vai `system` — KHÔNG tính là
phản hồi thật trong SLA (`phan_hoi_that.py`); khoá idempotency `ttd:<loai>:…`
và chỉ mục duy nhất trên `tin_tu_dong_lan_gui.khoa` chống gửi trùng; kiểm cửa
sổ 24 giờ của nền tảng và soi cụm cấm quảng cáo mỹ phẩm lúc lưu lẫn lúc gửi.
"""
from __future__ import annotations

import asyncio
import logging
import re
import uuid
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from typing import Any

from agent.core.tim_chu import bo_dau
from agent.omnichannel.accounts.accounts import Channel

logger = logging.getLogger(__name__)

LOAI = ("chao_mung", "ngoai_gio", "vang_mat", "tu_khoa")
TEN_LOAI = {
    "chao_mung": "Chào mừng",
    "ngoai_gio": "Ngoài giờ làm việc",
    "vang_mat": "Vắng mặt",
    "tu_khoa": "Từ khóa",
}
KENH = tuple(c.value for c in Channel)

# Thứ tự ưu tiên giữa các loại do TIN KHÁCH kích hoạt. Vắng mặt chạy ở vòng nền.
UU_TIEN_TIN_VAO = ("tu_khoa", "ngoai_gio", "chao_mung")
# Trả lời NỘI DUNG — không tự nói đè khi nhân viên đã vào trò chuyện.
LOAI_NOI_DUNG = frozenset({"tu_khoa", "chao_mung"})

DOI_TUONG = ("tat_ca", "khach_moi", "khach_cu")
TEN_DOI_TUONG = {
    "tat_ca": "Tất cả khách hàng",
    "khach_moi": "Khách hàng mới",
    "khach_cu": "Khách hàng cũ",
}
DOI_TUONG_THEO_LOAI: dict[str, tuple[str, ...]] = {
    "chao_mung": ("tat_ca", "khach_moi"),
    "ngoai_gio": DOI_TUONG,
    "vang_mat": DOI_TUONG,
    "tu_khoa": DOI_TUONG,
}

KHUNG_GIO = ("moi_luc", "trong_gio", "ngoai_gio", "tuy_chinh")
TEN_KHUNG_GIO = {
    "moi_luc": "Luôn trả lời",
    "trong_gio": "Trong giờ làm việc",
    "ngoai_gio": "Ngoài giờ làm việc",
    "tuy_chinh": "Khung thời gian tùy chỉnh",
}
KHUNG_GIO_THEO_LOAI: dict[str, tuple[str, ...]] = {
    "chao_mung": ("moi_luc", "ngoai_gio", "tuy_chinh"),
    "ngoai_gio": ("ngoai_gio", "tuy_chinh"),
    "vang_mat": ("trong_gio", "tuy_chinh"),
    "tu_khoa": ("moi_luc", "ngoai_gio", "tuy_chinh"),
}
KHUNG_GIO_MAC_DINH: dict[str, str] = {
    "chao_mung": "moi_luc",
    "ngoai_gio": "ngoai_gio",
    "vang_mat": "trong_gio",
    "tu_khoa": "moi_luc",
}

TAN_SUAT = (
    "mot_lan_khach",
    "mot_lan_hoi_thoai",
    "mot_lan_24h",
    "moi_dot_nghi",
    "moi_luot_cho",
)
TEN_TAN_SUAT = {
    "mot_lan_khach": "1 lần duy nhất mỗi khách",
    "mot_lan_hoi_thoai": "1 lần mỗi hội thoại",
    "mot_lan_24h": "1 lần mỗi 24 giờ",
    "moi_dot_nghi": "1 lần mỗi đợt ngoài giờ",
    "moi_luot_cho": "1 lần mỗi lượt chờ nhân viên",
}
TAN_SUAT_THEO_LOAI: dict[str, tuple[str, ...]] = {
    "chao_mung": ("mot_lan_khach", "mot_lan_hoi_thoai", "mot_lan_24h"),
    "ngoai_gio": ("moi_dot_nghi", "mot_lan_24h", "mot_lan_hoi_thoai", "mot_lan_khach"),
    "vang_mat": ("moi_luot_cho", "mot_lan_hoi_thoai", "mot_lan_24h", "mot_lan_khach"),
    "tu_khoa": ("mot_lan_24h", "mot_lan_hoi_thoai", "mot_lan_khach"),
}
TAN_SUAT_MAC_DINH: dict[str, str] = {
    "chao_mung": "mot_lan_khach",
    "ngoai_gio": "moi_dot_nghi",
    "vang_mat": "moi_luot_cho",
    "tu_khoa": "mot_lan_24h",
}

NGAY_TRONG_TUAN = (0, 1, 2, 3, 4, 5, 6)
TEN_NGAY_NGAN = ("T2", "T3", "T4", "T5", "T6", "T7", "CN")

PHUT_NHAN_VIEN_DANG_TRO_CHUYEN = 30
GIO_LAP_24H = 24
GIO_LAP_TU_KHOA = GIO_LAP_24H  # giữ tương thích tên cũ cho test/caller
# Vắng mặt chỉ gửi cho lượt chờ còn "mới": vòng nền chết vài tiếng rồi sống
# lại không được gửi "nhân viên đang bận" cho khách nhắn từ sáng.
PHUT_CUA_SO_VANG_MAT = 120
TIEN_TO_KHOA = "ttd:"
TOI_DA_TU_KHOA = 30

_GIO_RE = re.compile(r"^([01][0-9]|2[0-3]):([0-5][0-9])$")


class TinTuDongHong(ValueError):
    """Cấu hình tin tự động không hợp lệ — thông báo đọc được cho người vận hành."""


# ---------------------------------------------------------------- dữ liệu (thuần)

@dataclass(frozen=True)
class MucTin:
    id: str
    loai: str
    ten: str
    noi_dung: str
    thu_tu: int = 100
    tu_khoa: tuple[str, ...] = ()
    kenh: tuple[str, ...] = ()
    doi_tuong: str = "tat_ca"
    khung_gio: str = ""
    gio_bat_dau: str | None = None
    gio_ket_thuc: str | None = None
    ngay_trong_tuan: tuple[int, ...] = ()
    tan_suat: str = ""
    so_phut: int = 10
    tao_luc: str = ""

    def __post_init__(self) -> None:
        if not self.khung_gio:
            object.__setattr__(self, "khung_gio", KHUNG_GIO_MAC_DINH.get(self.loai, "moi_luc"))
        if not self.tan_suat:
            object.__setattr__(self, "tan_suat", TAN_SUAT_MAC_DINH.get(self.loai, "mot_lan_24h"))

    @classmethod
    def tu_dong_csdl(cls, r: Mapping[str, Any]) -> MucTin:
        loai = str(r["loai"])
        khung = str(r.get("khung_gio") or KHUNG_GIO_MAC_DINH.get(loai, "moi_luc"))
        # Bảo vệ các dòng chèn thẳng bằng SQL (hoặc tái chạy migration 0078 cũ):
        # không để `ngoai_gio` hay `vang_mat` mang `moi_luc` chạy sai bản chất.
        if loai == "ngoai_gio" and khung not in ("ngoai_gio", "tuy_chinh"):
            khung = "ngoai_gio"
        elif loai == "vang_mat" and khung not in ("trong_gio", "tuy_chinh"):
            khung = "trong_gio"
        tan_suat = str(r.get("tan_suat") or TAN_SUAT_MAC_DINH.get(loai, "mot_lan_24h"))
        if tan_suat not in TAN_SUAT_THEO_LOAI.get(loai, TAN_SUAT):
            tan_suat = TAN_SUAT_MAC_DINH.get(loai, "mot_lan_24h")
        doi_tuong = str(r.get("doi_tuong") or "tat_ca")
        if doi_tuong not in DOI_TUONG_THEO_LOAI.get(loai, DOI_TUONG):
            doi_tuong = "tat_ca"
        ngay_raw = r.get("ngay_trong_tuan") or ()
        ngay = tuple(sorted({int(x) for x in ngay_raw if 0 <= int(x) <= 6}))
        return cls(
            id=str(r["id"]),
            loai=loai,
            ten=str(r["ten"]),
            noi_dung=str(r["noi_dung"]),
            thu_tu=int(r.get("thu_tu", 100)),
            tu_khoa=tuple(r.get("tu_khoa") or ()),
            kenh=tuple(r.get("kenh") or ()),
            doi_tuong=doi_tuong,
            khung_gio=khung,
            gio_bat_dau=str(r["gio_bat_dau"]) if r.get("gio_bat_dau") else None,
            gio_ket_thuc=str(r["gio_ket_thuc"]) if r.get("gio_ket_thuc") else None,
            ngay_trong_tuan=ngay,
            tan_suat=tan_suat,
            so_phut=int(r.get("so_phut", 10)),
            tao_luc=str(r.get("tao_luc") or ""),
        )


@dataclass(frozen=True)
class NguCanhTin:
    """Mọi thứ quyết định cần biết về MỘT tin khách — không có IO."""
    conversation_id: str
    kenh: str
    van_ban: str
    trong_gio: bool
    tin_dau: bool
    ai_phu_trach: bool = False
    ai_toan_cuc_bat: bool = False
    cho_nguoi: bool = False
    nhan_vien_vua_nhan: bool = False
    la_khach_cu: bool = False
    loai_tru: str | None = None
    contact_id: str | None = None
    tin_khach_id: str | None = None
    dot_nghi: str = ""
    bay_gio: datetime | None = None
    da_gui: frozenset[str] = frozenset()
    gui_24h_gan_day: frozenset[str] = frozenset()


@dataclass
class QuyetDinh:
    gui: MucTin | None = None
    khoa: str | None = None
    # (câu, lý do, khoá) — câu đã khớp mà không gửi, để ghi nhật ký.
    bo_qua: list[tuple[MucTin, str, str]] = field(default_factory=list)


@dataclass
class KetQua:
    da_gui: bool = False
    ten: str | None = None
    loai: str | None = None


def sap_xep(ds: Iterable[MucTin]) -> list[MucTin]:
    """Thứ tự khách thật sự gặp: loại theo `UU_TIEN_TIN_VAO`, rồi thu_tu, lúc tạo, id."""
    hang = {loai: i for i, loai in enumerate((*UU_TIEN_TIN_VAO, "vang_mat"))}
    return sorted(ds, key=lambda m: (hang.get(m.loai, 99), m.thu_tu, m.tao_luc, m.id))


def _hop_kenh(m: MucTin, kenh: str) -> bool:
    return not m.kenh or kenh in m.kenh


def _hop_doi_tuong(m: MucTin, la_khach_cu: bool) -> bool:
    if m.doi_tuong == "khach_moi":
        return not la_khach_cu
    if m.doi_tuong == "khach_cu":
        return la_khach_cu
    return True


def _phut_tu_gio(gio: str | None) -> int | None:
    if not gio:
        return None
    m = _GIO_RE.match(gio.strip())
    if not m:
        return None
    return int(m.group(1)) * 60 + int(m.group(2))


def khop_khung_tuy_chinh(
    gio_bat_dau: str | None,
    gio_ket_thuc: str | None,
    ngay_trong_tuan: Iterable[int],
    bay_gio: datetime | None = None,
) -> bool:
    """
    Kiểm tra thời điểm hiện tại (UTC+7 `Asia/Ho_Chi_Minh`) có nằm trong khung
    thời gian tùy chỉnh hay không. Hỗ trợ cả khung cùng ngày (`08:00` → `17:30`)
    và khung qua nửa đêm (`22:00` → `07:00`: buổi tối thuộc các ngày đã chọn và
    rạng sáng hôm sau nối tiếp từ ngày hôm trước nằm trong danh sách chọn).
    """
    from agent.operations import lich_lam_viec

    bd = _phut_tu_gio(gio_bat_dau)
    kt = _phut_tu_gio(gio_ket_thuc)
    ngay = {int(x) for x in ngay_trong_tuan if 0 <= int(x) <= 6}
    if bd is None or kt is None or bd == kt or not ngay:
        return False
    t = lich_lam_viec.gio_vn(bay_gio)
    phut = t.hour * 60 + t.minute
    thu = t.weekday()
    if bd < kt:
        return thu in ngay and bd <= phut < kt
    # Khung qua nửa đêm: phần [bd, 24:00) thuộc ngày `thu`,
    # phần [00:00, kt) là phần nối tiếp của ca bắt đầu từ hôm qua `(thu - 1) % 7`.
    return (thu in ngay and phut >= bd) or (((thu - 1) % 7) in ngay and phut < kt)


def dot_tuy_chinh(
    gio_bat_dau: str | None,
    gio_ket_thuc: str | None,
    bay_gio: datetime | None = None,
) -> str:
    """
    Định danh một ca của khung tùy chỉnh để chống gửi lặp theo `moi_dot_nghi`.
    Ca qua nửa đêm (vd. 22:00 → 07:00) neo theo NGÀY BẮT ĐẦU ca nên 23:00 hôm
    nay và 02:00 rạng sáng mai mang cùng một khoá.
    """
    from agent.operations import lich_lam_viec

    t = lich_lam_viec.gio_vn(bay_gio)
    bd = _phut_tu_gio(gio_bat_dau)
    kt = _phut_tu_gio(gio_ket_thuc)
    ngay_bd = t.date()
    if bd is not None and kt is not None and bd > kt:
        if (t.hour * 60 + t.minute) < kt:
            ngay_bd = ngay_bd - timedelta(days=1)
    return f"tc:{ngay_bd.isoformat()}:{gio_bat_dau or ''}-{gio_ket_thuc or ''}"


def _hop_khung(m: MucTin, trong_gio: bool, bay_gio: datetime | None = None) -> bool:
    if m.khung_gio == "moi_luc":
        return True
    if m.khung_gio == "trong_gio":
        return trong_gio
    if m.khung_gio == "ngoai_gio":
        return not trong_gio
    if m.khung_gio == "tuy_chinh":
        return khop_khung_tuy_chinh(
            m.gio_bat_dau, m.gio_ket_thuc, m.ngay_trong_tuan, bay_gio,
        )
    return False


def khop_tu_khoa(tu_khoa: Iterable[str], van_ban: str) -> bool:
    vb = bo_dau(van_ban)
    return any(bo_dau(t).strip() and bo_dau(t).strip() in vb for t in tu_khoa)


def _khop_so_bo_tin_vao(m: MucTin, nc: NguCanhTin) -> bool:
    """Khớp trước khi đọc hồ sơ hội thoại (chưa xét đối tượng khách cũ/mới)."""
    if m.loai not in UU_TIEN_TIN_VAO or not _hop_kenh(m, nc.kenh):
        return False
    if not _hop_khung(m, nc.trong_gio, nc.bay_gio):
        return False
    if m.loai == "ngoai_gio":
        return True
    if m.loai == "chao_mung":
        return nc.tin_dau
    return khop_tu_khoa(m.tu_khoa, nc.van_ban)


def khop_tin_vao(m: MucTin, nc: NguCanhTin) -> bool:
    """Câu này có được TIN KHÁCH này kích hoạt không (chưa xét nhường / chống lặp)."""
    return _khop_so_bo_tin_vao(m, nc) and _hop_doi_tuong(m, nc.la_khach_cu)


def khoa(m: MucTin, nc: NguCanhTin) -> str:
    """
    Khoá idempotency — cũng là khoá outbox. Luôn bắt đầu bằng `ttd:<loai>:` để
    nhận diện nhãn tin tự động và hủy job chờ khi AI Agent bật.
    """
    if m.tan_suat == "mot_lan_khach":
        if m.loai == "chao_mung":
            return f"{TIEN_TO_KHOA}chao_mung:{nc.contact_id or nc.conversation_id}"
        return f"{TIEN_TO_KHOA}{m.loai}:{m.id}:khach:{nc.contact_id or nc.conversation_id}"
    if m.tan_suat == "mot_lan_hoi_thoai":
        return f"{TIEN_TO_KHOA}{m.loai}:{m.id}:ht:{nc.conversation_id}"
    if m.tan_suat == "moi_dot_nghi":
        dot = (
            dot_tuy_chinh(m.gio_bat_dau, m.gio_ket_thuc, nc.bay_gio)
            if m.khung_gio == "tuy_chinh"
            else nc.dot_nghi
        )
        return f"{TIEN_TO_KHOA}ngoai_gio:{nc.conversation_id}:{dot}"
    return f"{TIEN_TO_KHOA}{m.loai}:{m.id}:{nc.conversation_id}:{nc.tin_khach_id or ''}"


def khoa_vang_mat(conversation_id: Any, tin_dau_luot_cho: Any) -> str:
    return f"{TIEN_TO_KHOA}vang_mat:{conversation_id}:{tin_dau_luot_cho}"


def khoa_vang_mat_muc(
    m: MucTin,
    *,
    conversation_id: Any,
    contact_id: Any,
    tin_dau_luot_cho: Any,
) -> str:
    if m.tan_suat == "mot_lan_khach":
        return f"{TIEN_TO_KHOA}vang_mat:{m.id}:khach:{contact_id or conversation_id}"
    if m.tan_suat == "mot_lan_hoi_thoai":
        return f"{TIEN_TO_KHOA}vang_mat:{m.id}:ht:{conversation_id}"
    if m.tan_suat == "mot_lan_24h":
        return f"{TIEN_TO_KHOA}vang_mat:{m.id}:{conversation_id}:{tin_dau_luot_cho}"
    return khoa_vang_mat(conversation_id, tin_dau_luot_cho)


def loai_tu_khoa_idempotency(k: Any) -> str | None:
    """Tin trong hội thoại này là tin tự động loại nào (đọc từ khoá idempotency)."""
    if not isinstance(k, str) or not k.startswith(TIEN_TO_KHOA):
        return None
    loai = k[len(TIEN_TO_KHOA):].split(":", 1)[0]
    return loai if loai in LOAI else None


def quyet_dinh(ds: Iterable[MucTin], nc: NguCanhTin) -> QuyetDinh:
    """
    Câu nào gửi cho tin khách này, câu nào bỏ qua và vì sao. Thuần.
    Câu bị bỏ vì ĐÃ GỬI (chống lặp) không ghi lý do để tránh nhiễu nhật ký.
    """
    kq = QuyetDinh()
    for m in sap_xep(x for x in ds if khop_tin_vao(x, nc)):
        k = khoa(m, nc)
        if k in nc.da_gui or (m.tan_suat == "mot_lan_24h" and m.id in nc.gui_24h_gan_day):
            continue
        ly_do = ly_do_khong_gui(m, nc)
        if ly_do is None and kq.gui is not None:
            ly_do = (
                f"khách đã nhận tin tự động «{kq.gui.ten}» cho tin này "
                "(mỗi tin khách tối đa một tin tự động)"
            )
        if ly_do is not None:
            kq.bo_qua.append((m, ly_do, k))
            continue
        kq.gui, kq.khoa = m, k
    return kq


def ly_do_khong_gui(m: MucTin, nc: NguCanhTin) -> str | None:
    """Luật nhường AI / nhân viên cho một câu đã khớp. None = được gửi."""
    if nc.loai_tru:
        return nc.loai_tru
    if nc.ai_toan_cuc_bat or nc.ai_phu_trach:
        return "tạm ngừng — AI Agent đang bật"
    if nc.nhan_vien_vua_nhan:
        return (
            f"nhân viên đang trò chuyện với khách (đã nhắn trong "
            f"{PHUT_NHAN_VIEN_DANG_TRO_CHUYEN} phút qua)"
        )
    if nc.cho_nguoi and m.loai in LOAI_NOI_DUNG:
        return "hội thoại đã có nhân viên tiếp nhận — không tự trả lời nội dung"
    return None


def chon_vang_mat(
    ds: Iterable[MucTin],
    kenh: str,
    phut_cho: float,
    *,
    trong_gio: bool = True,
    la_khach_cu: bool = False,
    bay_gio: datetime | None = None,
) -> MucTin | None:
    """Câu vắng mặt đầu tiên (theo thu_tu) hợp kênh, đối tượng, thời gian và đủ phút chờ."""
    for m in sap_xep(x for x in ds if x.loai == "vang_mat"):
        if (
            _hop_kenh(m, kenh)
            and _hop_doi_tuong(m, la_khach_cu)
            and _hop_khung(m, trong_gio, bay_gio)
            and phut_cho >= m.so_phut
        ):
            return m
    return None


# ---------------------------------------------------------------- kiểm lúc lưu (thuần)

def chuan_tu_khoa(ds: Any) -> list[str]:
    if ds is None:
        return []
    if not isinstance(ds, list) or not all(isinstance(x, str) for x in ds):
        raise TinTuDongHong("từ khóa phải là danh sách chữ")
    ra = list(dict.fromkeys(" ".join(x.split()) for x in ds if x.strip()))
    if len(ra) > TOI_DA_TU_KHOA:
        raise TinTuDongHong(f"tối đa {TOI_DA_TU_KHOA} từ khóa")
    if any(len(x) > 60 for x in ra):
        raise TinTuDongHong("mỗi từ khóa tối đa 60 ký tự")
    return ra


def _chuan_gio(gt: Any, nhan: str) -> str:
    s = str(gt or "").strip()
    m = re.match(r"^(\d{1,2}):(\d{2})$", s)
    if not m:
        raise TinTuDongHong(f"{nhan} cần đúng định dạng HH:MM (ví dụ 22:00)")
    gio, phut = int(m.group(1)), int(m.group(2))
    if not (0 <= gio <= 23 and 0 <= phut <= 59):
        raise TinTuDongHong(f"{nhan} không hợp lệ (00:00–23:59)")
    return f"{gio:02d}:{phut:02d}"


def _chuan_ngay_tuan(ds: Any) -> list[int]:
    if not isinstance(ds, list):
        raise TinTuDongHong("các ngày trong tuần phải là danh sách số từ 0 (T2) đến 6 (CN)")
    ra: set[int] = set()
    for x in ds:
        if isinstance(x, bool):
            raise TinTuDongHong("ngày trong tuần không hợp lệ")
        try:
            n = int(x)
        except (TypeError, ValueError):
            raise TinTuDongHong("ngày trong tuần phải là số nguyên 0–6") from None
        if n not in NGAY_TRONG_TUAN:
            raise TinTuDongHong("ngày trong tuần phải nằm trong 0 (T2) đến 6 (CN)")
        ra.add(n)
    if not ra:
        raise TinTuDongHong("khung thời gian tùy chỉnh cần chọn ít nhất một ngày trong tuần")
    return sorted(ra)


def chuan_hoa(d: Mapping[str, Any], *, kenh_hop_le: Iterable[str] = KENH) -> dict[str, Any]:
    """
    Kiểm và chuẩn hoá một câu trước khi lưu (thuần).
    Chặn mọi cấu hình mâu thuẫn với điều kiện kích hoạt của từng loại tin nhắn.
    """
    from agent.evaluation.cham_mot_luot import tu_cam_hai_dang

    loai = str(d.get("loai") or "")
    if loai not in LOAI:
        raise TinTuDongHong(f"loại phải là một trong: {', '.join(LOAI)}")

    if d.get("tra_loi_thay_ai"):
        raise TinTuDongHong(
            "tùy chọn «Trả lời thay AI» đã được loại bỏ — khi AI Agent bật, "
            "toàn bộ tin nhắn tự động tạm ngừng"
        )

    ten = " ".join(str(d.get("ten") or "").split())
    if not 1 <= len(ten) <= 80:
        raise TinTuDongHong("tên cần 1–80 ký tự")

    nd = str(d.get("noi_dung") or "").strip()
    if not 1 <= len(nd) <= 2000:
        raise TinTuDongHong("nội dung cần 1–2000 ký tự")

    bat = bool(d.get("bat", True))
    cum = tu_cam_hai_dang(nd)
    if cum:
        raise TinTuDongHong("nội dung chứa cụm bị cấm trong quảng cáo mỹ phẩm: " + ", ".join(cum))

    kenh = d.get("kenh") or []
    if not isinstance(kenh, list) or not all(isinstance(x, str) for x in kenh):
        raise TinTuDongHong("kênh phải là danh sách")
    kenh = list(dict.fromkeys(x.strip() for x in kenh if x.strip()))
    la = set(kenh) - set(kenh_hop_le)
    if la:
        raise TinTuDongHong(f"kênh không có: {', '.join(sorted(la))}")

    tu_khoa = chuan_tu_khoa(d.get("tu_khoa")) if loai == "tu_khoa" else []
    if loai == "tu_khoa" and bat and not tu_khoa:
        raise TinTuDongHong("tin từ khóa đang bật cần ít nhất một từ khóa")

    doi_tuong = str(d.get("doi_tuong") or "tat_ca")
    if doi_tuong not in DOI_TUONG:
        raise TinTuDongHong(f"đối tượng nhận phải là một trong: {', '.join(DOI_TUONG)}")
    if doi_tuong not in DOI_TUONG_THEO_LOAI[loai]:
        raise TinTuDongHong(
            f"tin {TEN_LOAI[loai]} không thể áp dụng cho «{TEN_DOI_TUONG[doi_tuong]}»"
        )

    khung_raw = d.get("khung_gio")
    khung = str(khung_raw) if khung_raw else KHUNG_GIO_MAC_DINH[loai]
    if khung not in KHUNG_GIO:
        raise TinTuDongHong(f"thời gian trả lời phải là một trong: {', '.join(KHUNG_GIO)}")
    if khung not in KHUNG_GIO_THEO_LOAI[loai]:
        hop = ", ".join(TEN_KHUNG_GIO[x] for x in KHUNG_GIO_THEO_LOAI[loai])
        raise TinTuDongHong(
            f"tin {TEN_LOAI[loai]} không thể dùng «{TEN_KHUNG_GIO[khung]}» — chỉ hỗ trợ: {hop}"
        )

    gio_bat_dau: str | None = None
    gio_ket_thuc: str | None = None
    ngay_trong_tuan: list[int] = []
    if khung == "tuy_chinh":
        gio_bat_dau = _chuan_gio(d.get("gio_bat_dau"), "giờ bắt đầu")
        gio_ket_thuc = _chuan_gio(d.get("gio_ket_thuc"), "giờ kết thúc")
        if gio_bat_dau == gio_ket_thuc:
            raise TinTuDongHong("giờ bắt đầu và giờ kết thúc không được trùng nhau")
        ngay_trong_tuan = _chuan_ngay_tuan(d.get("ngay_trong_tuan"))

    tan_suat_raw = d.get("tan_suat")
    tan_suat = str(tan_suat_raw) if tan_suat_raw else TAN_SUAT_MAC_DINH[loai]
    if tan_suat not in TAN_SUAT:
        raise TinTuDongHong(f"tần suất gửi phải là một trong: {', '.join(TAN_SUAT)}")
    if tan_suat not in TAN_SUAT_THEO_LOAI[loai]:
        hop = ", ".join(TEN_TAN_SUAT[x] for x in TAN_SUAT_THEO_LOAI[loai])
        raise TinTuDongHong(
            f"tin {TEN_LOAI[loai]} không thể dùng tần suất «{TEN_TAN_SUAT[tan_suat]}» — "
            f"chỉ hỗ trợ: {hop}"
        )

    try:
        sp = d.get("so_phut")
        so_phut = int(sp) if sp is not None else 10
    except (TypeError, ValueError):
        raise TinTuDongHong("số phút phải là số nguyên") from None
    if not 1 <= so_phut <= 1440:
        raise TinTuDongHong("số phút chờ cần 1–1440")

    try:
        tt = d.get("thu_tu")
        thu_tu = int(tt) if tt is not None else 100
    except (TypeError, ValueError):
        raise TinTuDongHong("thứ tự phải là số nguyên") from None
    if not 0 <= thu_tu <= 10000:
        raise TinTuDongHong("thứ tự cần 0–10000")

    return {
        "loai": loai,
        "ten": ten,
        "noi_dung": nd,
        "bat": bat,
        "thu_tu": thu_tu,
        "tu_khoa": tu_khoa,
        "kenh": kenh,
        "doi_tuong": doi_tuong,
        "khung_gio": khung,
        "gio_bat_dau": gio_bat_dau,
        "gio_ket_thuc": gio_ket_thuc,
        "ngay_trong_tuan": ngay_trong_tuan,
        "tan_suat": tan_suat,
        "so_phut": so_phut if loai == "vang_mat" else 10,
        "tra_loi_thay_ai": False,
    }


# ---------------------------------------------------------------- IO

def _uuid(x: Any) -> uuid.UUID | None:
    try:
        return x if isinstance(x, uuid.UUID) else uuid.UUID(str(x))
    except (TypeError, ValueError):
        return None


async def ai_toan_cuc_dang_bat() -> bool:
    """
    Trạng thái công tắc AI toàn cục (đồng bộ từ PostgreSQL khi có kết nối CSDL).
    Khi AI bật: toàn bộ tin nhắn tự động tạm ngừng (tin vào, vòng nền, outbox).
    """
    from agent import runtime

    if runtime.co_nguon_csdl():
        try:
            await runtime.dong_bo()
        except Exception:  # noqa: BLE001 — không ném chặn tin khách
            logger.warning(
                "tin_tu_dong: không đồng bộ được trạng thái AI toàn cục từ CSDL",
                exc_info=True,
            )
    return runtime.enabled()


async def _moc_tat_ai(db) -> datetime | None:
    """
    Thời điểm gần nhất công tắc AI toàn cục được chuyển sang TẮT (`enabled=false`).
    Vòng nền Vắng mặt chỉ xét lượt chờ phát sinh từ mốc này trở đi để không gửi bù
    các lượt chờ đã bỏ qua trong lúc AI đang bật.
    """
    try:
        r = await db.fetchrow(
            "SELECT sua_luc FROM cau_hinh_agent "
            "WHERE khoa = 'enabled' AND (gia_tri = 'false'::jsonb OR gia_tri::text IN ('false', '\"false\"'))"
        )
        return r["sua_luc"] if r else None
    except Exception:  # noqa: BLE001
        logger.warning("tin_tu_dong: không đọc được mốc tắt AI", exc_info=True)
        return None


async def huy_tin_cho_gui_khi_bat_ai(conn: Any = None) -> int:
    """
    Hủy ngay các job tin nhắn tự động (`ttd:%`) đang ở trạng thái chờ gửi trong
    `outbox_jobs` khi AI Agent bật. Không đụng tới thông báo nghiệp vụ bắt buộc,
    thông báo chuyển giao hay tin của nhân viên/AI.
    """
    from agent import db

    async def _thuc_thi(c) -> int:
        rows = await c.fetch(
            """
            UPDATE outbox_jobs
            SET status = 'cancelled',
                locked_at = NULL,
                locked_by = NULL,
                last_error = 'ai_agent_enabled',
                updated_at = now()
            WHERE idempotency_key LIKE 'ttd:%'
              AND status IN ('pending', 'retry')
            RETURNING id, account_id, conversation_id, message_id
            """
        )
        for r in rows:
            if r["message_id"] is not None:
                await c.execute(
                    "UPDATE messages SET delivery_status = 'cancelled', delivered = false "
                    "WHERE id = $1",
                    r["message_id"],
                )
                await c.execute(
                    "UPDATE tin_tu_dong_lan_gui "
                    "SET ket_qua = 'bo_qua', "
                    "    ly_do = 'tạm ngừng — AI Agent đang bật (hủy tin chờ gửi)' "
                    "WHERE message_id = $1 AND ket_qua = 'da_gui'",
                    r["message_id"],
                )
            if r["conversation_id"] is not None:
                await c.execute(
                    "INSERT INTO inbox_events (account_id, topic, ref_id, payload) "
                    "VALUES ($1, 'outbox.cancelled', $2, $3)",
                    r["account_id"],
                    r["conversation_id"],
                    {
                        "job_id": str(r["id"]),
                        "message_id": str(r["message_id"]) if r["message_id"] else None,
                        "reason": "ai_agent_enabled",
                    },
                )
        return len(rows)

    if conn is not None:
        return await _thuc_thi(conn)
    if getattr(db, "_pool", None) is None:
        return 0
    async with db.pool().acquire() as c, c.transaction():
        return await _thuc_thi(c)


async def _ghi(
    db, m: MucTin, cid: Any, tin_khach_id: Any, ket_qua: str, ly_do: str | None,
    k: str | None, message_id: Any = None,
) -> None:
    """Ghi một lần gửi / bỏ qua / hỏng. Hỏng khi ghi thì chỉ log — không ném."""
    try:
        if ket_qua == "da_gui":
            await db.execute(
                "INSERT INTO tin_tu_dong_lan_gui (tin_tu_dong_id, loai, conversation_id, "
                "tin_khach_id, ket_qua, ly_do, khoa, message_id) "
                "VALUES ($1,$2,$3,$4,'da_gui',$5,$6,$7) "
                "ON CONFLICT (khoa) WHERE ket_qua = 'da_gui' DO NOTHING",
                _uuid(m.id), m.loai, _uuid(cid), _uuid(tin_khach_id), ly_do, k, _uuid(message_id),
            )
        else:
            await db.execute(
                "INSERT INTO tin_tu_dong_lan_gui (tin_tu_dong_id, loai, conversation_id, "
                "tin_khach_id, ket_qua, ly_do, khoa) VALUES ($1,$2,$3,$4,$5,$6,$7)",
                _uuid(m.id), m.loai, _uuid(cid), _uuid(tin_khach_id), ket_qua,
                (ly_do or "")[:500], k,
            )
    except Exception:  # noqa: BLE001
        logger.exception("tin_tu_dong: không ghi được lần gửi của «%s»", m.ten)


async def _bao_hong(db, cid: Any, m: MucTin, loi: str) -> None:
    logger.warning("tin_tu_dong: «%s» hỏng: %s", m.ten, loi)
    try:
        await db.log_event(
            "tin_tu_dong.loi", ref_id=_uuid(cid), tin=m.ten[:80],
            loai=m.loai, loi=loi[:300],
        )
    except Exception:  # noqa: BLE001
        logger.exception("tin_tu_dong: không ghi được sự kiện lỗi")


async def gui(
    db, m: MucTin, *, cid: Any, account_id: Any, conversation_ref: str, k: str,
    tin_khach_id: Any = None,
) -> bool:
    """
    Gửi MỘT câu qua outbox — cùng đường chuẩn với mọi tin máy nói.
    True = đã xếp hàng. Mọi kết quả đều được ghi lại.
    """
    from agent.channels import registry as channels
    from agent.evaluation.cham_mot_luot import tu_cam_hai_dang
    from agent.omnichannel.outbox.outbound_service import (
        OutboundBlocked,
        OutboundService,
        PostgresOutboundRepository,
    )

    if await ai_toan_cuc_dang_bat():
        await _ghi(db, m, cid, tin_khach_id, "bo_qua", "tạm ngừng — AI Agent đang bật", k)
        return False

    cum = tu_cam_hai_dang(m.noi_dung)
    if cum:
        # Nội dung bị sửa thẳng trong CSDL thành câu cấm, lọt qua API.
        loi = f"nội dung chứa cụm cấm quảng cáo: {', '.join(cum)}"
        await _ghi(db, m, cid, tin_khach_id, "hong", loi, k)
        await _bao_hong(db, cid, m, loi)
        return False
    try:
        adapter = await channels.get_for_account(account_id)
        if not await adapter.can_send_now(conversation_ref):
            await _ghi(
                db, m, cid, tin_khach_id, "bo_qua",
                "ngoài cửa sổ gửi của nền tảng (24 giờ)", k,
            )
            return False
        q = await OutboundService(PostgresOutboundRepository()).queue_text(
            conversation_id=_uuid(cid) or cid, role="system", text=m.noi_dung,
            idempotency_key=k, metadata={"tin_tu_dong": m.loai},
        )
    except OutboundBlocked as exc:
        await _ghi(db, m, cid, tin_khach_id, "bo_qua", f"outbox chặn: {exc}", k)
        return False
    except Exception as exc:  # noqa: BLE001 — hỏng không chặn tin khách
        loi = f"{type(exc).__name__}: {exc}"[:300]
        await _ghi(db, m, cid, tin_khach_id, "hong", loi, k)
        await _bao_hong(db, cid, m, loi)
        return False
    await _ghi(db, m, cid, tin_khach_id, "da_gui", None, k, q.message_id)
    return True


async def _ds_bat(db, loai: Iterable[str]) -> list[MucTin]:
    rows = await db.fetch(
        "SELECT * FROM tin_tu_dong WHERE bat AND loai = ANY($1::text[]) "
        "ORDER BY thu_tu, tao_luc, id",
        list(loai),
    )
    return [MucTin.tu_dong_csdl(dict(r)) for r in rows]


def _dot_nghi(bay_gio: datetime | None = None) -> str:
    """Định danh ĐỢT NGHỈ hiện tại = lúc mở cửa kế tiếp theo lịch chung."""
    from agent.operations import lich_lam_viec

    t = lich_lam_viec.gio_vn(bay_gio)
    try:
        mo = lich_lam_viec.hien_hanh().lan_mo_ke_tiep(t)
    except Exception:  # noqa: BLE001
        mo = None
    if mo is not None and mo > t:
        return mo.isoformat(timespec="minutes")
    return "ngay:" + t.date().isoformat()


async def _lam_moi_lich() -> None:
    from agent.operations import lich_lam_viec

    try:
        await lich_lam_viec.lam_moi_neu_cu()
    except Exception:  # noqa: BLE001 — lịch cũ vẫn dùng được
        logger.warning("tin_tu_dong: không làm mới được lịch làm việc", exc_info=True)


async def _loai_tru(
    db, msg: Any, c: Mapping[str, Any], cid: Any, cau_bao_chuyen_nguoi: bool,
) -> str | None:
    from agent import runtime
    from agent.channels.base import THREAD_NHOM

    if getattr(msg, "la_nhom", False) or c.get("thread_type") == THREAD_NHOM:
        return "hội thoại nhóm — máy không nói vào nhóm"
    if c.get("phong_thu"):
        return "hội thoại Phòng thử"
    if str(c.get("external_id") or "").startswith("cmt:") or \
            (getattr(msg, "meta", None) or {}).get("loai") == "binh_luan":
        return "bình luận dưới bài đăng — không gửi tin riêng tự động"
    if c.get("duyet_truoc_khi_gui"):
        return "hội thoại đang bật «Duyệt trước khi gửi»"
    if c.get("state") in ("resolved", "closed") or c.get("status") == "closed":
        return "hội thoại đã giải quyết"
    if cau_bao_chuyen_nguoi:
        return "khách đã / sắp nhận câu báo chuyển người cho tin này"
    if runtime.is_busy(cid):
        return "AI đang soạn câu trả lời cho hội thoại này"
    return None


_SQL_HOI_THOAI = """
    SELECT c.mode, c.status, c.state, c.thread_type, c.duyet_truoc_khi_gui,
           c.contact_id, c.external_id, c.account_id, c.channel,
           {phong_thu} AS phong_thu,
           EXISTS (SELECT 1 FROM messages m WHERE m.conversation_id = c.id
                   AND m.role = 'staff'
                   AND m.created_at > now() - make_interval(mins => $2)) AS nv_vua_nhan,
           EXISTS (SELECT 1 FROM messages m WHERE m.conversation_id = c.id
                   AND m.role = 'staff') AS da_co_nv_nhan,
           CASE
               WHEN c.contact_id IS NULL THEN false
               ELSE EXISTS (
                   SELECT 1 FROM conversations c2
                   WHERE c2.contact_id = c.contact_id
                     AND c2.id <> c.id
                     AND coalesce(c2.thread_type, 0) <> {nhom}
                     AND {khong_phong_thu_c2}
               )
           END AS la_khach_cu
    FROM conversations c WHERE c.id = $1
"""


async def chay_tin_khach(
    msg: Any, cid: Any, *, ai_phu_trach: bool = False,
    cau_bao_chuyen_nguoi: bool = False,
    tin_khach_id: Any = None,
    bay_gio: datetime | None = None,
) -> KetQua:
    """
    Gọi đúng MỘT chỗ: `xu_ly_tin_vao.handle_inbound`, sau quy tắc tự động và
    sau khi biết AI có bật hay không. Không bao giờ ném.

    Khi AI Agent toàn cục đang bật → tạm ngừng toàn bộ tin nhắn tự động ngay
    lập tức (không ghi nhiễu nhật ký, không đổi cờ bật/tắt đã lưu).
    """
    from agent import db
    from agent.channels.base import THREAD_NHOM
    from agent.core import nen_tang
    from agent.operations import gio_lam_viec

    kq = KetQua()
    try:
        # Đặt `ai_phu_trach` trước để không phát sinh thêm truy vấn `cau_hinh_agent`
        # trên mỗi lượt AI thông thường (cửa vào `agent_duoc_tra_loi` vừa đồng bộ xong).
        if ai_phu_trach or await ai_toan_cuc_dang_bat():
            return kq
        ds = await _ds_bat(db, UU_TIEN_TIN_VAO)
        if not ds:
            return kq
        await _lam_moi_lich()
        trong_gio = gio_lam_viec.dang_trong_gio(bay_gio)
        tin_dau = False
        if any(m.loai == "chao_mung" for m in ds):
            r = await db.fetchrow(
                "SELECT count(*) n FROM messages "
                "WHERE conversation_id = $1 AND role = 'customer'", cid,
            )
            tin_dau = (r["n"] if r else 0) <= 1
        nc = NguCanhTin(
            conversation_id=str(cid),
            kenh=str(getattr(msg, "channel", "") or ""),
            van_ban=str(getattr(msg, "text", "") or ""),
            trong_gio=trong_gio,
            tin_dau=tin_dau,
            ai_phu_trach=False,
            ai_toan_cuc_bat=False,
            cho_nguoi=False,
            tin_khach_id=str(tin_khach_id) if tin_khach_id else None,
            dot_nghi="" if trong_gio else _dot_nghi(bay_gio),
            bay_gio=bay_gio,
        )
        so_bo = [m for m in ds if _khop_so_bo_tin_vao(m, nc)]
        if not so_bo:
            return kq
        c = await db.fetchrow(
            _SQL_HOI_THOAI.format(
                phong_thu=nen_tang.sql_la_hoi_thoai_phong_thu("c"),
                nhom=int(THREAD_NHOM),
                khong_phong_thu_c2=nen_tang.sql_khong_phai_hoi_thoai_phong_thu("c2"),
            ),
            cid, PHUT_NHAN_VIEN_DANG_TRO_CHUYEN,
        )
        c = dict(c) if c else {}
        nc = replace(
            nc,
            # Khi AI tắt, mọi hội thoại đều sang `mode='human'` để nhân viên trực;
            # chỉ coi là nhân viên đã tiếp nhận trả lời nội dung khi nhân viên
            # đã thật sự gửi tin trong hội thoại (tránh khóa Từ khóa ở tin thứ 2).
            cho_nguoi=bool(c.get("da_co_nv_nhan")),
            nhan_vien_vua_nhan=bool(c.get("nv_vua_nhan")),
            la_khach_cu=bool(c.get("la_khach_cu")),
            loai_tru=await _loai_tru(db, msg, c, cid, cau_bao_chuyen_nguoi),
            contact_id=str(c["contact_id"]) if c.get("contact_id") else None,
        )
        ung_vien = [m for m in so_bo if _hop_doi_tuong(m, nc.la_khach_cu)]
        if not ung_vien:
            return kq
        cac_khoa = [khoa(m, nc) for m in ung_vien]
        da = await db.fetch(
            "SELECT khoa FROM tin_tu_dong_lan_gui "
            "WHERE ket_qua = 'da_gui' AND khoa = ANY($1::text[])",
            cac_khoa,
        )
        gan = await db.fetch(
            "SELECT DISTINCT tin_tu_dong_id::text AS id FROM tin_tu_dong_lan_gui "
            "WHERE conversation_id = $1 AND ket_qua = 'da_gui' "
            "AND tin_tu_dong_id IS NOT NULL "
            f"AND luc > now() - interval '{GIO_LAP_24H} hours'",
            cid,
        )
        nc = replace(
            nc,
            da_gui=frozenset(str(r["khoa"]) for r in da),
            gui_24h_gan_day=frozenset(str(r["id"]) for r in gan),
        )
    except Exception as exc:  # noqa: BLE001 — bảng chưa có / CSDL lỗi: báo, không chặn tin
        logger.exception("tin_tu_dong: không đọc được cấu hình / hội thoại %s", cid)
        try:
            await db.log_event(
                "tin_tu_dong.loi", ref_id=_uuid(cid),
                loi=f"{type(exc).__name__}: {exc}"[:300],
            )
        except Exception:  # noqa: BLE001
            pass
        return kq

    qd = quyet_dinh(ung_vien, nc)
    for m, ly_do, k in qd.bo_qua:
        await _ghi(db, m, cid, tin_khach_id, "bo_qua", ly_do, k)
    if qd.gui is None or qd.khoa is None:
        return kq
    da_gui = await gui(
        db, qd.gui, cid=cid, account_id=c.get("account_id") or msg.account_id,
        conversation_ref=str(c.get("external_id") or msg.conversation_ref),
        k=qd.khoa, tin_khach_id=tin_khach_id,
    )
    if da_gui:
        kq.da_gui, kq.ten, kq.loai = True, qd.gui.ten, qd.gui.loai
    return kq


# ---------------------------------------------------------------- vắng mặt (vòng nền)

_SQL_CHO = """
    WITH cho AS (
        SELECT c.id, c.account_id, c.external_id, c.channel, c.contact_id,
               (SELECT max(m.created_at) FROM messages m WHERE m.conversation_id = c.id
                  AND m.role IN ('staff', 'agent')) AS tra_loi_cuoi,
               (SELECT max(m.created_at) FROM messages m WHERE m.conversation_id = c.id
                  AND m.role = 'staff') AS nv_cuoi,
               CASE
                   WHEN c.contact_id IS NULL THEN false
                   ELSE EXISTS (
                       SELECT 1 FROM conversations c2
                       WHERE c2.contact_id = c.contact_id
                         AND c2.id <> c.id
                         AND coalesce(c2.thread_type, 0) <> {nhom}
                         AND {khong_phong_thu_c2}
                   )
               END AS la_khach_cu
        FROM conversations c
        WHERE (c.mode = 'human' OR c.status = 'escalated')
          AND c.status <> 'closed'
          AND coalesce(c.state, '') NOT IN ('resolved', 'closed')
          AND coalesce(c.thread_type, 0) <> {nhom}
          AND NOT coalesce(c.duyet_truoc_khi_gui, false)
          AND coalesce(c.external_id, '') NOT LIKE 'cmt:%'
          AND {khong_phong_thu}
          AND EXISTS (SELECT 1 FROM messages m WHERE m.conversation_id = c.id
                      AND m.role = 'customer'
                      AND m.created_at > now() - make_interval(mins => $2 + {cua_so}))
    )
    SELECT cho.id, cho.account_id, cho.external_id, cho.channel, cho.contact_id,
           cho.la_khach_cu, t.id AS tin_id,
           extract(epoch FROM now() - t.created_at) / 60.0 AS phut_cho
    FROM cho
    JOIN LATERAL (
        SELECT m.id, m.created_at FROM messages m
        WHERE m.conversation_id = cho.id AND m.role = 'customer'
          AND (cho.tra_loi_cuoi IS NULL OR m.created_at > cho.tra_loi_cuoi)
        ORDER BY m.created_at, m.id LIMIT 1
    ) t ON true
    WHERE t.created_at <= now() - make_interval(mins => $1)
      AND t.created_at > now() - make_interval(mins => $2 + {cua_so})
      AND ($3::timestamptz IS NULL OR t.created_at >= $3)
      AND (cho.nv_cuoi IS NULL OR cho.nv_cuoi < now() - make_interval(mins => {nv_phut}))
      AND NOT EXISTS (SELECT 1 FROM tin_tu_dong_lan_gui l
                      WHERE l.loai = 'vang_mat'
                        AND l.conversation_id = cho.id
                        AND l.tin_khach_id = t.id)
    ORDER BY t.created_at
    LIMIT 200
"""


async def quet_vang_mat(*, bay_gio: datetime | None = None) -> int:
    """
    Một lượt: khi AI Agent toàn cục đang TẮT, tìm hội thoại chờ nhân viên mà
    khách đã chờ đủ X phút, chưa ai trả lời và nhân viên không nhắn gì trong
    30 phút → gửi câu vắng mặt phù hợp (kênh, đối tượng, thời gian, tần suất).

    Khi AI Agent toàn cục đang BẬT → tạm ngừng hoàn toàn (trả 0).
    Khi AI vừa chuyển sang TẮT → không gửi bù các lượt chờ cũ phát sinh trước
    mốc tắt AI (`moc_tat_ai`).
    """
    from agent import db, runtime
    from agent.channels.base import THREAD_NHOM
    from agent.core import nen_tang
    from agent.operations import gio_lam_viec

    if await ai_toan_cuc_dang_bat():
        return 0
    ds = await _ds_bat(db, ("vang_mat",))
    if not ds:
        return 0
    await _lam_moi_lich()
    trong_gio = gio_lam_viec.dang_trong_gio(bay_gio)
    ds_hop_gio = [m for m in ds if _hop_khung(m, trong_gio, bay_gio)]
    if not ds_hop_gio:
        return 0
    moc_tat_ai = await _moc_tat_ai(db)
    phut = [m.so_phut for m in ds_hop_gio]
    sql = _SQL_CHO.format(
        nhom=int(THREAD_NHOM),
        cua_so=PHUT_CUA_SO_VANG_MAT,
        nv_phut=PHUT_NHAN_VIEN_DANG_TRO_CHUYEN,
        khong_phong_thu=nen_tang.sql_khong_phai_hoi_thoai_phong_thu("c"),
        khong_phong_thu_c2=nen_tang.sql_khong_phai_hoi_thoai_phong_thu("c2"),
    )
    rows = await db.fetch(sql, min(phut), max(phut), moc_tat_ai)
    so = 0
    for r in rows:
        if runtime.is_busy(r["id"]):
            continue
        kenh = str(r["channel"] or "")
        phut_cho = float(r["phut_cho"])
        la_khach_cu = bool(r["la_khach_cu"])
        ung_vien = [
            m for m in sap_xep(ds_hop_gio)
            if _hop_kenh(m, kenh)
            and _hop_doi_tuong(m, la_khach_cu)
            and phut_cho >= m.so_phut
        ]
        if not ung_vien:
            continue
        cac_khoa = [
            khoa_vang_mat_muc(
                m,
                conversation_id=r["id"],
                contact_id=r["contact_id"],
                tin_dau_luot_cho=r["tin_id"],
            )
            for m in ung_vien
        ]
        da_rows = await db.fetch(
            "SELECT khoa FROM tin_tu_dong_lan_gui "
            "WHERE ket_qua = 'da_gui' AND khoa = ANY($1::text[])",
            cac_khoa,
        )
        da_set = {str(x["khoa"]) for x in da_rows}
        gan_rows = await db.fetch(
            "SELECT DISTINCT tin_tu_dong_id::text AS id FROM tin_tu_dong_lan_gui "
            "WHERE conversation_id = $1 AND ket_qua = 'da_gui' "
            "AND tin_tu_dong_id IS NOT NULL "
            f"AND luc > now() - interval '{GIO_LAP_24H} hours'",
            r["id"],
        )
        gan_set = {str(x["id"]) for x in gan_rows}
        chon: tuple[MucTin, str] | None = None
        for m, k in zip(ung_vien, cac_khoa, strict=True):
            if k in da_set or (m.tan_suat == "mot_lan_24h" and m.id in gan_set):
                continue
            chon = (m, k)
            break
        if chon is None:
            continue
        m_gui, k_gui = chon
        if await gui(
            db, m_gui, cid=r["id"], account_id=r["account_id"],
            conversation_ref=str(r["external_id"]), k=k_gui, tin_khach_id=r["tin_id"],
        ):
            so += 1
    return so


async def vang_mat_loop(*, moi_giay: float = 60.0, log_error=None) -> None:
    """Vòng nền: mỗi `moi_giay` một lượt. Không bao giờ chết vì một lượt hỏng."""
    from agent import db

    while True:
        try:
            ai_bat = await ai_toan_cuc_dang_bat()
            so = 0 if ai_bat else await quet_vang_mat()
            await db.execute(
                "INSERT INTO worker_heartbeats (worker_name, worker_id, last_seen_at, detail) "
                "VALUES ('tin-tu-dong-vang-mat', 'tin-tu-dong-vang-mat', now(), $1) "
                "ON CONFLICT (worker_name) DO UPDATE SET last_seen_at = excluded.last_seen_at, "
                "detail = excluded.detail",
                {"da_gui": so, "tam_ngung_ai": ai_bat},
            )
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 — vòng nền phải tự hồi phục
            if log_error is not None:
                await log_error(f"{type(exc).__name__}: {exc}"[:500])
        await asyncio.sleep(moi_giay)


async def doi_bat_csdl(tin_id: uuid.UUID, bat: bool) -> dict[str, Any] | None:
    """Đổi cờ `bat` của một tin tự động tại tầng miền, giữ nguyên cấu hình đã lưu."""
    from agent import db

    cu = await db.fetchrow("SELECT * FROM tin_tu_dong WHERE id=$1", tin_id)
    if cu is None:
        return None
    if bat and cu["loai"] == "tu_khoa" and not (cu["tu_khoa"] or []):
        raise TinTuDongHong("Tin từ khóa đang bật cần ít nhất một từ khóa.")
    r = await db.fetchrow(
        "UPDATE tin_tu_dong SET bat=$2, sua_luc=now() WHERE id=$1 RETURNING *",
        tin_id, bat,
    )
    return dict(r) if r is not None else None


# Đăng ký móc hủy tin tự động chờ gửi khi AI Agent toàn cục bật — giữ phụ thuộc
# một chiều tin_tu_dong -> runtime (không tạo vòng lặp runtime <-> tin_tu_dong).
from agent import runtime as _runtime  # noqa: E402

_runtime.dang_ky_khi_bat_ai("tin_tu_dong", huy_tin_cho_gui_khi_bat_ai)
