"""
Tin nhắn tự động (BA-AI-06) — bốn loại câu cố định máy tự gửi cho khách.

    chào mừng   tin ĐẦU TIÊN của khách trong hội thoại — một lần mỗi khách
    ngoài giờ   khách nhắn lúc ngoài giờ làm việc — một lần mỗi đợt nghỉ
    vắng mặt    hội thoại chờ nhân viên mà X phút chưa ai trả lời — một lần
                mỗi lượt chờ (vòng nền, không do tin vào kích hoạt)
    từ khoá     tin khách chứa từ khoá → câu trả lời soạn sẵn — tối đa một
                lần mỗi 24 giờ cho mỗi câu trong một hội thoại

Thay cho hành động "gửi mẫu" của quy tắc KHI–NẾU–THÌ (agent/omnichannel/
tu_dong.py): quy tắc giờ chỉ gắn nhãn, tạo việc, chuyển người. Migration
0078 đã chép nội dung các quy tắc gửi mẫu sang đây.

THỨ TỰ ƯU TIÊN (cố định trong mã, không cấu hình)
-------------------------------------------------
Mỗi tin khách nhận TỐI ĐA MỘT tin tự động. Nhiều loại cùng khớp thì:

    1. từ khoá   — trả lời đúng điều khách hỏi, có ích nhất
    2. ngoài giờ — cho khách biết bao giờ có người
    3. chào mừng — câu chung nhất

Cùng loại thì theo `thu_tu` (nhỏ trước), rồi lúc tạo, rồi id. Câu đứng
trước bị bỏ vì ĐÃ GỬI rồi (chào mừng một lần mỗi khách…) thì câu kế tiếp
được xét — im lặng không phải là thắng.

NHƯỜNG AI VÀ NHÂN VIÊN — tránh khách nhận hai câu cho một tin
--------------------------------------------------------------
`ai_phu_trach` = AI sẽ trả lời tin này (công tắc AI bật, AI bật cho kênh,
hội thoại chưa chuyển người, còn lượt AI của gói). Do `handle_inbound`
quyết định bằng chính `agent_bat.agent_duoc_tra_loi` — không đoán lại.

  * AI phụ trách          → chào mừng, ngoài giờ NHƯỜNG AI (AI tự chào, AI
                            trực cả đêm — báo "ngoài giờ" rồi AI trả lời là
                            hai lời mâu thuẫn). Từ khoá nhường AI, TRỪ câu bật
                            «Trả lời thay AI»: câu ấy gửi và AI bỏ qua CHÍNH
                            tin đó (tin sau AI trả lời bình thường).
  * Chờ nhân viên         → hội thoại `mode='human'` hoặc `escalated`: chỉ
                            còn hai loại BÁO VẮNG (ngoài giờ, vắng mặt). Chào
                            mừng / từ khoá là trả lời NỘI DUNG — việc của
                            người đã nhận hội thoại, máy không nói đè.
  * Nhân viên đang trò    → nhân viên nhắn trong 30 phút gần nhất: KHÔNG loại
    chuyện                  nào gửi, kể cả vắng mặt. Đó là cắt ngang người.
  * Chưa ai phụ trách     → (AI tắt toàn hệ thống / tắt cho kênh, hội thoại
                            chưa chuyển người) mọi loại gửi theo thứ tự trên.

Công tắc AI chỉ tắt AI: tin tự động có công tắc riêng từng câu.

KHÔNG BAO GIỜ GỬI (loại trừ tuyệt đối)
--------------------------------------
Hội thoại NHÓM Zalo, hội thoại Phòng thử, bình luận dưới bài đăng (Meta chỉ
cho một tin riêng mỗi bình luận), hội thoại bật «Duyệt trước khi gửi», hội
thoại đã giải quyết, lúc AI đang soạn câu cho hội thoại này (khoá điều phối
lượt), và tin mà khách đã/sắp nhận câu báo chuyển người (quy tắc chuyển
người, khách đòi gặp nhân viên, ảnh không kèm chữ).

ĐƯỜNG GỬI
---------
Chỉ qua `OutboundService.queue_text` (outbox): vai `system` — không tính là
phản hồi đầu SLA (phan_hoi_that.py), outbox chặn thêm lần nữa vào nhóm;
khoá idempotency `ttd:<loại>:…` là chốt chống gửi lặp thứ nhất, chỉ mục
duy nhất trên `tin_tu_dong_lan_gui.khoa` là chốt thứ hai. Kiểm cửa sổ gửi
24 giờ của nền tảng (`adapter.can_send_now`) và soi lại cụm cấm quảng cáo
LÚC GỬI (nội dung có thể đã bị sửa thẳng trong CSDL).

HỎNG KHÔNG IM
-------------
Mỗi lần một câu đáng lẽ được gửi đều để lại một dòng `tin_tu_dong_lan_gui`
(đã gửi / bỏ qua + lý do / hỏng + lỗi). Hỏng còn ghi `events`
(`tin_tu_dong.loi`). Không bao giờ ném ra ngoài: tin của khách đi tiếp.
"""
from __future__ import annotations

import asyncio
import logging
import uuid
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field, replace
from datetime import datetime
from typing import Any

from agent.omnichannel.automation.tu_dong import bo_dau

logger = logging.getLogger(__name__)

LOAI = ("chao_mung", "ngoai_gio", "vang_mat", "tu_khoa")
TEN_LOAI = {"chao_mung": "Chào mừng", "ngoai_gio": "Ngoài giờ làm việc",
            "vang_mat": "Vắng mặt", "tu_khoa": "Từ khoá"}
# Thứ tự ưu tiên giữa các loại do TIN KHÁCH kích hoạt. Vắng mặt chạy ở vòng nền.
UU_TIEN_TIN_VAO = ("tu_khoa", "ngoai_gio", "chao_mung")
# Trả lời NỘI DUNG — không gửi khi hội thoại đã chuyển cho nhân viên.
LOAI_NOI_DUNG = frozenset({"tu_khoa", "chao_mung"})
KHUNG_GIO = ("moi_luc", "trong_gio", "ngoai_gio")
PHUT_NHAN_VIEN_DANG_TRO_CHUYEN = 30
GIO_LAP_TU_KHOA = 24
# Vắng mặt chỉ gửi cho lượt chờ còn "mới": vòng nền chết vài tiếng rồi sống
# lại không được gửi "nhân viên đang bận" cho khách nhắn từ sáng.
PHUT_CUA_SO_VANG_MAT = 120
TIEN_TO_KHOA = "ttd:"
TOI_DA_TU_KHOA = 30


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
    khung_gio: str = "moi_luc"
    so_phut: int = 10
    tra_loi_thay_ai: bool = False
    tao_luc: str = ""

    @classmethod
    def tu_dong_csdl(cls, r: Mapping[str, Any]) -> MucTin:
        return cls(id=str(r["id"]), loai=str(r["loai"]), ten=str(r["ten"]),
                   noi_dung=str(r["noi_dung"]), thu_tu=int(r["thu_tu"]),
                   tu_khoa=tuple(r["tu_khoa"] or ()), kenh=tuple(r["kenh"] or ()),
                   khung_gio=str(r["khung_gio"]), so_phut=int(r["so_phut"]),
                   tra_loi_thay_ai=bool(r["tra_loi_thay_ai"]),
                   tao_luc=str(r.get("tao_luc") or ""))


@dataclass(frozen=True)
class NguCanhTin:
    """Mọi thứ quyết định cần biết về MỘT tin khách — không có IO."""
    conversation_id: str
    kenh: str
    van_ban: str
    trong_gio: bool
    tin_dau: bool
    ai_phu_trach: bool
    cho_nguoi: bool
    nhan_vien_vua_nhan: bool = False
    loai_tru: str | None = None
    contact_id: str | None = None
    tin_khach_id: str | None = None
    dot_nghi: str = ""
    da_gui: frozenset[str] = frozenset()
    tu_khoa_gan_day: frozenset[str] = frozenset()


@dataclass
class QuyetDinh:
    gui: MucTin | None = None
    khoa: str | None = None
    ai_nhuong: bool = False
    # (câu, lý do, khoá) — câu đã khớp mà không gửi, để ghi nhật ký.
    bo_qua: list[tuple[MucTin, str, str]] = field(default_factory=list)


@dataclass
class KetQua:
    da_gui: bool = False
    ai_nhuong: bool = False
    ten: str | None = None
    loai: str | None = None


def sap_xep(ds: Iterable[MucTin]) -> list[MucTin]:
    """Thứ tự khách thật sự gặp: loại theo `UU_TIEN_TIN_VAO`, rồi thu_tu, lúc tạo, id."""
    hang = {l: i for i, l in enumerate((*UU_TIEN_TIN_VAO, "vang_mat"))}
    return sorted(ds, key=lambda m: (hang.get(m.loai, 99), m.thu_tu, m.tao_luc, m.id))


def _hop_kenh(m: MucTin, kenh: str) -> bool:
    return not m.kenh or kenh in m.kenh


def _hop_khung(m: MucTin, trong_gio: bool) -> bool:
    return (m.khung_gio == "moi_luc" or (m.khung_gio == "trong_gio") == trong_gio)


def khop_tu_khoa(tu_khoa: Iterable[str], van_ban: str) -> bool:
    vb = bo_dau(van_ban)
    return any(bo_dau(t).strip() and bo_dau(t).strip() in vb for t in tu_khoa)


def khop_tin_vao(m: MucTin, nc: NguCanhTin) -> bool:
    """Câu này có được TIN KHÁCH này kích hoạt không (chưa xét nhường / chống lặp)."""
    if m.loai not in UU_TIEN_TIN_VAO or not _hop_kenh(m, nc.kenh):
        return False
    if m.loai == "ngoai_gio":
        return not nc.trong_gio
    if not _hop_khung(m, nc.trong_gio):
        return False
    if m.loai == "chao_mung":
        return nc.tin_dau
    return khop_tu_khoa(m.tu_khoa, nc.van_ban)


def khoa(m: MucTin, nc: NguCanhTin) -> str:
    """
    Khoá idempotency — cũng là khoá outbox. Định nghĩa "một lần":
      chào mừng  một lần mỗi KHÁCH (hồ sơ khách; chưa có hồ sơ thì hội thoại)
      ngoài giờ  một lần mỗi hội thoại mỗi ĐỢT NGHỈ (lúc mở cửa kế tiếp)
      từ khoá    một lần mỗi câu mỗi TIN KHÁCH (thêm chặn 24 giờ ở quyết định)
    """
    if m.loai == "chao_mung":
        return f"{TIEN_TO_KHOA}chao_mung:{nc.contact_id or nc.conversation_id}"
    if m.loai == "ngoai_gio":
        return f"{TIEN_TO_KHOA}ngoai_gio:{nc.conversation_id}:{nc.dot_nghi}"
    return f"{TIEN_TO_KHOA}{m.loai}:{m.id}:{nc.conversation_id}:{nc.tin_khach_id or ''}"


def khoa_vang_mat(conversation_id: Any, tin_dau_luot_cho: Any) -> str:
    return f"{TIEN_TO_KHOA}vang_mat:{conversation_id}:{tin_dau_luot_cho}"


def loai_tu_khoa_idempotency(k: Any) -> str | None:
    """Tin trong hội thoại này là tin tự động loại nào (đọc từ khoá idempotency)."""
    if not isinstance(k, str) or not k.startswith(TIEN_TO_KHOA):
        return None
    loai = k[len(TIEN_TO_KHOA):].split(":", 1)[0]
    return loai if loai in LOAI else None


def quyet_dinh(ds: Iterable[MucTin], nc: NguCanhTin) -> QuyetDinh:
    """
    Câu nào gửi cho tin khách này, câu nào bỏ qua và vì sao. Thuần — đọc
    chính sách ở đầu mô-đun. Câu bị bỏ vì ĐÃ GỬI (chống lặp) không ghi lý
    do: đó là hành vi đúng, ghi ra là mỗi tin khách một dòng nhiễu.
    """
    kq = QuyetDinh()
    for m in sap_xep(x for x in ds if khop_tin_vao(x, nc)):
        k = khoa(m, nc)
        if k in nc.da_gui or (m.loai == "tu_khoa" and m.id in nc.tu_khoa_gan_day):
            continue
        ly_do = ly_do_khong_gui(m, nc)
        if ly_do is None and kq.gui is not None:
            ly_do = (f"khách đã nhận tin tự động «{kq.gui.ten}» cho tin này "
                     "(mỗi tin khách tối đa một tin tự động)")
        if ly_do is not None:
            kq.bo_qua.append((m, ly_do, k))
            continue
        kq.gui, kq.khoa = m, k
        kq.ai_nhuong = nc.ai_phu_trach
    return kq


def ly_do_khong_gui(m: MucTin, nc: NguCanhTin) -> str | None:
    """Luật nhường AI / nhân viên cho một câu đã khớp. None = được gửi."""
    if nc.loai_tru:
        return nc.loai_tru
    if nc.nhan_vien_vua_nhan:
        return (f"nhân viên đang trò chuyện với khách (đã nhắn trong "
                f"{PHUT_NHAN_VIEN_DANG_TRO_CHUYEN} phút qua)")
    if nc.cho_nguoi and m.loai in LOAI_NOI_DUNG:
        return "hội thoại đã chuyển cho nhân viên — trả lời nội dung là việc của người"
    if nc.ai_phu_trach and not (m.loai == "tu_khoa" and m.tra_loi_thay_ai):
        return "nhường AI — AI đang trả lời hội thoại này"
    return None


def chon_vang_mat(ds: Iterable[MucTin], kenh: str, phut_cho: float) -> MucTin | None:
    """Câu vắng mặt đầu tiên (theo thu_tu) hợp kênh và đã tới số phút chờ."""
    for m in sap_xep(x for x in ds if x.loai == "vang_mat"):
        if _hop_kenh(m, kenh) and phut_cho >= m.so_phut:
            return m
    return None


# ---------------------------------------------------------------- kiểm lúc lưu (thuần)

def chuan_tu_khoa(ds: Any) -> list[str]:
    if ds is None:
        return []
    if not isinstance(ds, list) or not all(isinstance(x, str) for x in ds):
        raise TinTuDongHong("từ khoá phải là danh sách chữ")
    ra = list(dict.fromkeys(" ".join(x.split()) for x in ds if x.strip()))
    if len(ra) > TOI_DA_TU_KHOA:
        raise TinTuDongHong(f"tối đa {TOI_DA_TU_KHOA} từ khoá")
    if any(len(x) > 60 for x in ra):
        raise TinTuDongHong("mỗi từ khoá tối đa 60 ký tự")
    return ra


# Bảng nhường cho người vận hành — dashboard vẽ ĐÚNG bảng này (không tự
# viết lại), nên lời giải thích trên màn hình và luật trong mã là một.
# Đổi `ly_do_khong_gui` thì đổi bảng này; test canh hai bên khớp nhau.
BANG_NHUONG: dict[str, dict[str, str]] = {
    "tu_khoa": {"ai": "Nhường AI — trừ khi bật «Trả lời thay AI»: khi ấy gửi, AI bỏ qua chính tin đó",
                "cho_nguoi": "Không gửi — nhân viên trả lời nội dung",
                "chua_ai": "Gửi"},
    "ngoai_gio": {"ai": "Nhường AI — AI trực cả ngoài giờ",
                  "cho_nguoi": "Gửi (một lần mỗi đợt nghỉ)",
                  "chua_ai": "Gửi (một lần mỗi đợt nghỉ)"},
    "chao_mung": {"ai": "Nhường AI — AI tự chào",
                  "cho_nguoi": "Không gửi — nhân viên trả lời nội dung",
                  "chua_ai": "Gửi (một lần mỗi khách)"},
    "vang_mat": {"ai": "Không áp dụng — AI đang trả lời thì không ai vắng",
                 "cho_nguoi": "Gửi sau X phút chưa ai trả lời (trong giờ làm việc)",
                 "chua_ai": "Không áp dụng"},
}
CHINH_SACH = (
    "Mỗi tin khách nhận tối đa MỘT tin tự động. Nhiều loại cùng khớp thì ưu tiên: "
    "Từ khoá → Ngoài giờ → Chào mừng; cùng loại thì câu xếp trên trước.",
    f"Nhân viên vừa nhắn khách trong {PHUT_NHAN_VIEN_DANG_TRO_CHUYEN} phút qua thì không "
    "loại nào gửi — máy không cắt ngang người.",
    "Không bao giờ gửi vào nhóm Zalo, Phòng thử, bình luận, hội thoại bật «Duyệt trước khi "
    "gửi», hội thoại đã giải quyết, lúc AI đang soạn câu, hoặc khi khách vừa nhận câu báo "
    "chuyển người.",
    "Tin tự động đi qua hàng gửi chuẩn (outbox), tôn trọng cửa sổ 24 giờ của nền tảng, "
    "và hiện trong hội thoại với nhãn «Tin tự động».",
    "Quy tắc tự động (Khi – Nếu – Thì) không còn gửi tin: chỉ gắn thẻ, tạo việc, chuyển người.",
)


def chuan_hoa(d: Mapping[str, Any], *, kenh_hop_le: Iterable[str]) -> dict[str, Any]:
    """
    Kiểm và chuẩn hoá một câu trước khi lưu (thuần). Trường không thuộc loại
    thì về mặc định — một câu chào mừng mang từ khoá cũ trông như lọc theo
    từ khoá mà không lọc gì.
    """
    from agent.evaluation.cham_mot_luot import tu_cam_hai_dang

    loai = str(d.get("loai") or "")
    if loai not in LOAI:
        raise TinTuDongHong(f"loại phải là một trong: {', '.join(LOAI)}")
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
        raise TinTuDongHong("câu từ khoá đang bật cần ít nhất một từ khoá — không có từ nào là "
                            "trả lời MỌI tin, chồng lên AI")
    khung = str(d.get("khung_gio") or "moi_luc")
    if khung not in KHUNG_GIO:
        raise TinTuDongHong(f"khung giờ phải là một trong: {', '.join(KHUNG_GIO)}")
    if loai not in LOAI_NOI_DUNG:
        khung = "moi_luc"
    try:
        so_phut = int(d.get("so_phut") or 10)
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
    return {"loai": loai, "ten": ten, "noi_dung": nd, "bat": bat, "thu_tu": thu_tu,
            "tu_khoa": tu_khoa, "kenh": kenh, "khung_gio": khung,
            "so_phut": so_phut if loai == "vang_mat" else 10,
            "tra_loi_thay_ai": bool(d.get("tra_loi_thay_ai")) and loai == "tu_khoa"}


# ---------------------------------------------------------------- IO

def _uuid(x: Any) -> uuid.UUID | None:
    try:
        return x if isinstance(x, uuid.UUID) else uuid.UUID(str(x))
    except (TypeError, ValueError):
        return None


async def _ghi(db, m: MucTin, cid: Any, tin_khach_id: Any, ket_qua: str, ly_do: str | None,
               k: str | None, message_id: Any = None) -> None:
    """Ghi một lần gửi / bỏ qua / hỏng. Hỏng khi ghi thì chỉ log — không ném."""
    try:
        if ket_qua == "da_gui":
            await db.execute(
                "INSERT INTO tin_tu_dong_lan_gui (tin_tu_dong_id, loai, conversation_id, "
                "tin_khach_id, ket_qua, ly_do, khoa, message_id) "
                "VALUES ($1,$2,$3,$4,'da_gui',$5,$6,$7) "
                "ON CONFLICT (khoa) WHERE ket_qua = 'da_gui' DO NOTHING",
                _uuid(m.id), m.loai, _uuid(cid), _uuid(tin_khach_id), ly_do, k, _uuid(message_id))
        else:
            await db.execute(
                "INSERT INTO tin_tu_dong_lan_gui (tin_tu_dong_id, loai, conversation_id, "
                "tin_khach_id, ket_qua, ly_do, khoa) VALUES ($1,$2,$3,$4,$5,$6,$7)",
                _uuid(m.id), m.loai, _uuid(cid), _uuid(tin_khach_id), ket_qua,
                (ly_do or "")[:500], k)
    except Exception:  # noqa: BLE001
        logger.exception("tin_tu_dong: không ghi được lần gửi của «%s»", m.ten)


async def _bao_hong(db, cid: Any, m: MucTin, loi: str) -> None:
    logger.warning("tin_tu_dong: «%s» hỏng: %s", m.ten, loi)
    try:
        await db.log_event("tin_tu_dong.loi", ref_id=_uuid(cid), tin=m.ten[:80],
                           loai=m.loai, loi=loi[:300])
    except Exception:  # noqa: BLE001
        logger.exception("tin_tu_dong: không ghi được sự kiện lỗi")


async def gui(db, m: MucTin, *, cid: Any, account_id: Any, conversation_ref: str, k: str,
              tin_khach_id: Any = None) -> bool:
    """
    Gửi MỘT câu qua outbox — cùng đường chuẩn với mọi tin máy nói.
    True = đã xếp hàng. Mọi kết quả đều được ghi lại.
    """
    from agent.channels import registry as channels
    from agent.evaluation.cham_mot_luot import tu_cam_hai_dang
    from agent.omnichannel.outbox.outbound_service import OutboundBlocked, OutboundService, PostgresOutboundRepository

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
            await _ghi(db, m, cid, tin_khach_id, "bo_qua",
                       "ngoài cửa sổ gửi của nền tảng (24 giờ)", k)
            return False
        q = await OutboundService(PostgresOutboundRepository()).queue_text(
            conversation_id=_uuid(cid) or cid, role="system", text=m.noi_dung,
            idempotency_key=k, metadata={"tin_tu_dong": m.loai})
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
        "ORDER BY thu_tu, tao_luc, id", list(loai))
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
    # Lịch nói "đang mở" mà người gọi nói ngoài giờ (hai nguồn lệch nhau một
    # khoảnh khắc): một lần mỗi ngày, không phải mỗi phút.
    return "ngay:" + t.date().isoformat()


async def _lam_moi_lich() -> None:
    from agent.operations import lich_lam_viec

    try:
        await lich_lam_viec.lam_moi_neu_cu()
    except Exception:  # noqa: BLE001 — lịch cũ vẫn dùng được
        logger.warning("tin_tu_dong: không làm mới được lịch làm việc", exc_info=True)


async def _loai_tru(db, msg: Any, c: Mapping[str, Any], cid: Any,
                    cau_bao_chuyen_nguoi: bool) -> str | None:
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
                   AND m.created_at > now() - make_interval(mins => $2)) AS nv_vua_nhan
    FROM conversations c WHERE c.id = $1
"""


async def chay_tin_khach(msg: Any, cid: Any, *, ai_phu_trach: bool,
                         cau_bao_chuyen_nguoi: bool = False,
                         tin_khach_id: Any = None) -> KetQua:
    """
    Gọi đúng MỘT chỗ: `xu_ly_tin_vao.handle_inbound`, sau quy tắc tự động
    và sau khi biết AI có trả lời tin này không. Không bao giờ ném.

    `cau_bao_chuyen_nguoi`: tin này khách đã (quy tắc chuyển người) hoặc sắp
    (đòi gặp người, ảnh không chữ) nhận câu báo chuyển người — đó là tin máy
    duy nhất cho tin này.
    """
    from agent import db
    from agent.operations import gio_lam_viec
    from agent.core import nen_tang

    kq = KetQua()
    try:
        ds = await _ds_bat(db, UU_TIEN_TIN_VAO)
        if not ds:
            return kq
        await _lam_moi_lich()
        trong_gio = gio_lam_viec.dang_trong_gio()
        tin_dau = False
        if any(m.loai == "chao_mung" for m in ds):
            r = await db.fetchrow("SELECT count(*) n FROM messages "
                                  "WHERE conversation_id = $1 AND role = 'customer'", cid)
            tin_dau = (r["n"] if r else 0) <= 1
        nc = NguCanhTin(conversation_id=str(cid), kenh=str(getattr(msg, "channel", "") or ""),
                        van_ban=str(getattr(msg, "text", "") or ""), trong_gio=trong_gio,
                        tin_dau=tin_dau, ai_phu_trach=ai_phu_trach, cho_nguoi=False,
                        tin_khach_id=str(tin_khach_id) if tin_khach_id else None,
                        dot_nghi="" if trong_gio else _dot_nghi())
        ung_vien = [m for m in ds if khop_tin_vao(m, nc)]
        if not ung_vien:
            return kq
        # Chỉ đọc hội thoại khi CÓ câu khớp: cửa hàng không dùng tin tự động
        # thì tin thường không tốn thêm truy vấn nào.
        c = await db.fetchrow(
            _SQL_HOI_THOAI.format(phong_thu=nen_tang.sql_la_hoi_thoai_phong_thu("c")),
            cid, PHUT_NHAN_VIEN_DANG_TRO_CHUYEN)
        c = dict(c) if c else {}
        nc = replace(
            nc, cho_nguoi=c.get("mode") == "human" or c.get("status") == "escalated",
            nhan_vien_vua_nhan=bool(c.get("nv_vua_nhan")),
            loai_tru=await _loai_tru(db, msg, c, cid, cau_bao_chuyen_nguoi),
            contact_id=str(c["contact_id"]) if c.get("contact_id") else None)
        cac_khoa = [khoa(m, nc) for m in ung_vien]
        da = await db.fetch(
            "SELECT khoa FROM tin_tu_dong_lan_gui WHERE ket_qua = 'da_gui' AND khoa = ANY($1::text[])",
            cac_khoa)
        gan = await db.fetch(
            "SELECT DISTINCT tin_tu_dong_id::text AS id FROM tin_tu_dong_lan_gui "
            "WHERE conversation_id = $1 AND loai = 'tu_khoa' AND ket_qua = 'da_gui' "
            "AND tin_tu_dong_id IS NOT NULL "
            f"AND luc > now() - interval '{GIO_LAP_TU_KHOA} hours'", cid)
        nc = replace(nc, da_gui=frozenset(str(r["khoa"]) for r in da),
                     tu_khoa_gan_day=frozenset(str(r["id"]) for r in gan))
    except Exception as exc:  # noqa: BLE001 — bảng chưa có / CSDL lỗi: báo, không chặn tin
        logger.exception("tin_tu_dong: không đọc được cấu hình / hội thoại %s", cid)
        try:
            await db.log_event("tin_tu_dong.loi", ref_id=_uuid(cid),
                               loi=f"{type(exc).__name__}: {exc}"[:300])
        except Exception:  # noqa: BLE001
            pass
        return kq

    qd = quyet_dinh(ung_vien, nc)
    for m, ly_do, k in qd.bo_qua:
        await _ghi(db, m, cid, tin_khach_id, "bo_qua", ly_do, k)
    if qd.gui is None or qd.khoa is None:
        return kq
    da_gui = await gui(db, qd.gui, cid=cid, account_id=c.get("account_id") or msg.account_id,
                       conversation_ref=str(c.get("external_id") or msg.conversation_ref),
                       k=qd.khoa, tin_khach_id=tin_khach_id)
    if da_gui:
        kq.da_gui, kq.ten, kq.loai = True, qd.gui.ten, qd.gui.loai
        kq.ai_nhuong = qd.ai_nhuong
    return kq


# ---------------------------------------------------------------- vắng mặt (vòng nền)

_SQL_CHO = """
    WITH cho AS (
        SELECT c.id, c.account_id, c.external_id, c.channel,
               (SELECT max(m.created_at) FROM messages m WHERE m.conversation_id = c.id
                  AND m.role IN ('staff', 'agent')) AS tra_loi_cuoi,
               (SELECT max(m.created_at) FROM messages m WHERE m.conversation_id = c.id
                  AND m.role = 'staff') AS nv_cuoi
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
    SELECT cho.id, cho.account_id, cho.external_id, cho.channel, t.id AS tin_id,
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
      AND (cho.nv_cuoi IS NULL OR cho.nv_cuoi < now() - make_interval(mins => {nv_phut}))
      AND NOT EXISTS (SELECT 1 FROM tin_tu_dong_lan_gui l
                      WHERE l.khoa = '{tien_to}vang_mat:' || cho.id::text || ':' || t.id::text)
    ORDER BY t.created_at
    LIMIT 200
"""


async def quet_vang_mat() -> int:
    """
    Một lượt: hội thoại đang chờ nhân viên mà khách đã chờ đủ X phút, chưa
    ai trả lời, nhân viên không nhắn gì trong 30 phút → gửi câu vắng mặt.
    Chỉ trong giờ làm việc (ngoài giờ là việc của câu ngoài giờ). Trả số câu đã gửi.

    Mỗi lượt chờ (tính từ tin khách đầu tiên sau câu trả lời cuối của người
    hoặc AI) nhận tối đa một câu — kể cả khi bị bỏ qua: dòng nhật ký nào có
    khoá ấy là lượt đó đã xét xong, không xét lại mỗi phút.
    """
    from agent import db, runtime
    from agent.channels.base import THREAD_NHOM
    from agent.operations import gio_lam_viec
    from agent.core import nen_tang

    ds = await _ds_bat(db, ("vang_mat",))
    if not ds:
        return 0
    await _lam_moi_lich()
    if not gio_lam_viec.dang_trong_gio():
        return 0
    phut = [m.so_phut for m in ds]
    sql = _SQL_CHO.format(nhom=int(THREAD_NHOM), cua_so=PHUT_CUA_SO_VANG_MAT,
                          nv_phut=PHUT_NHAN_VIEN_DANG_TRO_CHUYEN, tien_to=TIEN_TO_KHOA,
                          khong_phong_thu=nen_tang.sql_khong_phai_hoi_thoai_phong_thu("c"))
    rows = await db.fetch(sql, min(phut), max(phut))
    so = 0
    for r in rows:
        m = chon_vang_mat(ds, str(r["channel"] or ""), float(r["phut_cho"]))
        if m is None or runtime.is_busy(r["id"]):
            continue
        k = khoa_vang_mat(r["id"], r["tin_id"])
        if await gui(db, m, cid=r["id"], account_id=r["account_id"],
                     conversation_ref=str(r["external_id"]), k=k, tin_khach_id=r["tin_id"]):
            so += 1
    return so


async def vang_mat_loop(*, moi_giay: float = 60.0, log_error=None) -> None:
    """Vòng nền: mỗi `moi_giay` một lượt. Không bao giờ chết vì một lượt hỏng.

    Ghi nhịp tim mỗi lượt: vòng này canh sự IM LẶNG của nhân viên, nên nếu
    chính nó chết thì cũng im lặng — câu vắng mặt bật trên dashboard mà không
    bao giờ gửi. Nhịp tim cũ trong `worker_heartbeats` là dấu hiệu để biết."""
    from agent import db

    while True:
        try:
            so = await quet_vang_mat()
            await db.execute(
                "INSERT INTO worker_heartbeats (worker_name, worker_id, last_seen_at, detail) "
                "VALUES ('tin-tu-dong-vang-mat', 'tin-tu-dong-vang-mat', now(), $1) "
                "ON CONFLICT (worker_name) DO UPDATE SET last_seen_at = excluded.last_seen_at, "
                "detail = excluded.detail",
                {"da_gui": so},
            )
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 — vòng nền phải tự hồi phục
            if log_error is not None:
                await log_error(f"{type(exc).__name__}: {exc}"[:500])
        await asyncio.sleep(moi_giay)
