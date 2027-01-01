"""
Bộ điều phối agent — nơi một tin nhắn của khách trở thành một câu trả lời.

Luồng:
    tin nhắn -> RAG lấy ngữ cảnh -> Claude (vòng lặp tool) -> quyết định gửi

Ba cơ chế an toàn nằm ở đây, không nằm trong prompt:
    1. Trần chi phí mỗi hội thoại -> vượt thì chuyển người.
    2. Chế độ assist -> agent soạn, người bấm gửi.
    3. Cờ escalate từ tool -> khoá hội thoại lại cho người xử lý.
"""
from __future__ import annotations

import json
import re
import time
import unicodedata
from contextlib import contextmanager, suppress
from contextvars import ContextVar

import uuid
from dataclasses import dataclass, field
from typing import Any

from agent import db, ngan_sach
from agent.config import ROOT, settings
from agent.ai_agent import llm, tools
from agent.tri_thuc import rag
from agent.ky_nang import goi as goi_ky_nang_mod
from agent.ky_nang import kho_ky_nang
from agent.ai_agent import agent_ho_so
from agent.commerce import khuyen_mai_nha
from agent.customers import ho_so_khach
from agent.ai_agent.playground import phong_thu
from agent.security import che_du_lieu
from agent.ai_agent.lop_luoi import (  # noqa: F401 -- tên cũ, nơi gọi và test vẫn dùng
    LOP_LUOI,
    MA_CHUYEN_KHAC,
    _TOOL_TRA_TAI_LIEU,
    _co_du_lieu_that,
    _la_tra_tai_lieu,
)

"""
TÊN THƯƠNG HIỆU LẤY TỪ DANH MỤC, KHÔNG GÕ CỨNG TRONG PROMPT.

Lỗi đã xảy ra thật (14.09.2026): prompt viết "nhân viên tư vấn của Aurora
Skin" — tên thương hiệu MẪU của repo — trong khi danh mục thật là BLANICA.
Agent tự giới thiệu sai tên cửa hàng với khách thật, mỗi lần chào. Không
có gì nổ: câu chữ hoàn toàn trôi chảy, chỉ là tên của một cửa hàng không
tồn tại. `san_sang` lúc ấy vẫn báo "dữ liệu doanh nghiệp đều là thật" vì nó
kiểm danh mục, kho tri thức và ảnh — không ai nghĩ tới prompt.
"""
_MAU_LOI_HE_THONG = (ROOT / "agent" / "prompts" / "system.md").read_text(encoding="utf-8")


async def loi_he_thong() -> str:
    """
    Lời dặn cố định cho mô hình, mang tên cửa hàng ĐANG đặt.

    Đọc lại tên mỗi lượt: bản trước thay một lần lúc nạp module, nên chủ shop
    đặt tên trên dashboard xong AI vẫn xưng tên cũ tới lần khởi động sau. Tên
    không đổi thì chuỗi y hệt, điểm cache của nhà cung cấp vẫn đọc lại được.
    """
    return _MAU_LOI_HE_THONG.replace("{THUONG_HIEU}", await tools.ten_thuong_hieu_moi())


MAX_TOOL_ROUNDS = 4


def _model_chat() -> str:
    """Model trả lời khách: dashboard (cấu hình động) trước, `.env` sau.

    Đọc thẳng `settings.model_chat` như bản trước là đổi MODEL_CHAT trên
    dashboard chỉ đổi con số trên màn hình: lưu "thành công", kiểm "xanh",
    agent vẫn chạy model cũ — hỏng im lặng đúng nghĩa.
    """
    from agent import cau_hinh_dong

    return cau_hinh_dong.lay("MODEL_CHAT")


# ĐỌC: BẢN ĐỒ TỆP NÀY — năm chặng của respond(), theo đúng thứ tự mã chạy.
# ĐỌC:
# ĐỌC:   các hàm canh lưới        `_bat_buoc_chuyen` … `_confidence`
# ĐỌC:   chặng 1 · ba cửa chặn    `_chan_het_ngan_sach`, `phong_thu.quet` — CHƯA gọi mô hình
# ĐỌC:   chặng 2 · dựng ngữ cảnh  `_tra_tai_lieu_dau_luot`, `_ghep_ho_so_khach`
# ĐỌC:   chặng 3 · năng lực       `_ghep_huong_dan_goi`, `kho_ky_nang.cong_cu_dang_bat`
# ĐỌC:   chặng 4 · vòng lặp       `_vong_lap_mo_hinh` ↔ `_goi_cong_cu`  ← trái tim agent
# ĐỌC:   chặng 5 · bốn lưới cuối  `_chot_dau_ra` rồi trả Reply
# ĐỌC: Ghi TÊN HÀM, không ghi số dòng: số dòng sai ngay ở lần sửa kế tiếp.
# ĐỌC:
# ĐỌC: Hai hằng số trên:
# ĐỌC:   loi_he_thong() ra cùng một chuỗi ở mọi request (chỉ đổi khi chủ shop
# ĐỌC:   đổi tên cửa hàng) thì điểm cache mới đọc lại được.
# ĐỌC:   MAX_TOOL_ROUNDS là hằng số trong MÃ chứ không phải cột cấu hình:
# ĐỌC:   nó chặn vòng lặp vô hạn, và cấu hình sửa được thì sẽ có ngày ai sửa.


# ĐỌC: Kiểu dữ liệu DUY NHẤT tệp này trả ra. Mọi đường đi trong respond() —
# ĐỌC: cả tám cửa thoát sớm lẫn cửa ra bình thường — đều kết thúc bằng một Reply.
# ĐỌC:
# ĐỌC: Nó mang theo BẰNG CHỨNG (grounded, confidence, sources) và CHI PHÍ
# ĐỌC: (cost_usd, tokens, latency), không chỉ câu chữ. Đó là thứ làm câu trả lời
# ĐỌC: kiểm chứng được về sau — dashboard dựng lại được từng lượt mà không cần
# ĐỌC: bật lại nhật ký gỡ lỗi.
# ĐỌC:
# ĐỌC: slots=True làm hai việc: tiết kiệm bộ nhớ, và CHẶN gán thuộc tính không
# ĐỌC: khai báo — gõ sai tên trường thành lỗi ngay thay vì âm thầm tạo thuộc tính mới.
@dataclass(slots=True)
class Reply:
    text: str
    escalate: bool = False
    escalate_reason: str = ""
    grounded: bool = False
    confidence: float = 0.0
    sources: list[str] = field(default_factory=list)
    cost_usd: float = 0.0
    tokens_in: int = 0
    tokens_out: int = 0
    cache_read: int = 0
    latency_ms: int = 0
    model: str = ""
    # Ảnh agent muốn gửi kèm. Tool chỉ BÁO, lớp kênh trong main.py mới gửi
    # — tool không biết mình đang chạy trên Zalo hay Chatwoot, và không nên
    # biết.
    anh_can_gui: list[dict] = field(default_factory=list)
    # Dấu vết cho phòng thử và bộ đo: agent ĐÃ LÀM GÌ, không chỉ nói gì.
    # Mặc định rỗng để mọi chỗ dựng Reply hiện có không phải đổi.
    cong_cu: list[dict] = field(default_factory=list)   # {ten, tham_so, ket_qua, ms, vong, thu_nghiem}
    vong: list[dict] = field(default_factory=list)      # {cost_usd, tokens_in, tokens_out, latency_ms, so_cong_cu}
    # Mã lớp lưới đã bắt. `escalate_reason` là câu cho người đọc và GIỮ
    # NGUYÊN; mã này cho máy đọc, để dashboard không phải parse tiếng Việt.
    luoi_bat: str | None = None
    # Tên các gói kỹ năng đã kích hoạt hướng dẫn ở lượt này (phòng thử hiện).
    goi_ky_nang: list[str] = field(default_factory=list)
    # Đúng phiên bản/đoạn tri thức đã đưa cho model (`_knowledge_refs`).
    # Trước đây chỉ vào sự kiện `knowledge.retrieved` theo HỘI THOẠI; mang
    # theo Reply để tầng kênh ghi được vào dấu vết của TỪNG tin (0053).
    tri_thuc: list[dict] = field(default_factory=list)
    # Kết quả TỪNG lớp lưới và rào thương mại ở chặng 5 (BA-AI-05):
    # {ma, loai: lop_luoi|rao_thuong_mai, ket_qua: bat|qua|bo_qua|tat, ly_do?}.
    # `luoi_bat` chỉ giữ nguyên nhân ĐẦU TIÊN; không có danh sách này thì
    # "lưới ⑥ đã soi câu trả lời và thấy sạch" và "lưới ⑥ không hề chạy vì
    # lượt đã chuyển người" trông y hệt nhau trong dấu vết.
    kiem_soat: list[dict] = field(default_factory=list)
    # Tín hiệu lưới ③ đã dùng (điểm khớp, có dữ liệu, căn cứ hỗ trợ...) và
    # loại dữ liệu sống câu hỏi cần — SỐ ĐO và MÃ, không chép chữ khách.
    tin_hieu: dict = field(default_factory=dict)


# ══ DANH MỤC LỚP LƯỚI — NGUỒN SỰ THẬT DUY NHẤT ═══════════════════════════
#
# VÌ SAO PHẢI CÓ DANH MỤC NÀY
# ---------------------------

def so_lop_luoi() -> int:
    """Đếm lớp lưới. Tài liệu gọi hàm này thay vì gõ số."""
    return len(LOP_LUOI)


# ══ CÔNG TẮC TẮT LƯỚI — CHỈ DÀNH CHO BỘ ĐO ═══════════════════════════════
#
# Để chạy thí nghiệm tắt từng lớp (ablation) trên CÙNG bộ câu vàng và CÙNG
# commit — bằng chứng trực tiếp cho câu "cần đủ các lớp", thay cho hai giai
# thoại trước đây.
#
# ContextVar chứ KHÔNG env/config/API: không đường nào từ webhook, dashboard
# hay `.env` chạm tới được. Chỉ `scripts/eval*.py` gọi `tat_luoi_de_do`, và
# tests/unit/ai/test_cong_tac_tat_luoi.py đỏ nếu file thứ năm gọi tới.
_LUOI_TAT: ContextVar[frozenset[str]] = ContextVar("_LUOI_TAT", default=frozenset())


def luoi_dang_tat() -> frozenset[str]:
    return _LUOI_TAT.get()


@contextmanager
def tat_luoi_de_do(ma: set[str] | frozenset[str]):
    """Tắt các lớp lưới trong khối `with`. CHỈ cho bộ đo."""
    la = set(ma) - set(LOP_LUOI)
    if la:
        # Gõ sai tên không được thành "không tắt gì" — số đo khi ấy là số
        # đo của cấu hình đầy đủ dán nhãn ablation, sai mà trông đúng.
        raise KeyError(f"không có lớp lưới {sorted(la)}; có: {sorted(LOP_LUOI)}")
    moc = _LUOI_TAT.set(frozenset(ma))
    try:
        yield
    finally:
        _LUOI_TAT.reset(moc)


def _bat(ma: str) -> bool:
    """Lớp lưới `ma` có đang chạy không. Mọi lớp trong LOP_LUOI đi qua đây."""
    return ma not in _LUOI_TAT.get()


_CAT_CHUOI = 400
_CAT_DANH_SACH = 20


def cat_ket_qua(out) -> object:
    """
    Bản cắt của kết quả công cụ để nhét vào Reply.

    `tim_kien_thuc` trả 8 đoạn tài liệu, `goi_y_san_pham` trả cả danh mục.
    Đưa nguyên vào phản hồi phòng thử là mỗi lượt vài trăm KB. Cắt ở đây,
    một chỗ, thay vì để dashboard tự cắt.
    """
    if isinstance(out, str):
        return out if len(out) <= _CAT_CHUOI else out[:_CAT_CHUOI] + "…"
    if isinstance(out, list):
        # Nói RÕ là đã cắt. Cắt im lặng thì người đọc phòng thử tưởng công
        # cụ chỉ trả về 20 mục — và đi sửa một lỗi không tồn tại.
        cat = [cat_ket_qua(x) for x in out[:_CAT_DANH_SACH]]
        if len(out) > _CAT_DANH_SACH:
            cat.append(f"… ({len(out) - _CAT_DANH_SACH} mục nữa)")
        return cat
    if isinstance(out, dict):
        return {k: cat_ket_qua(v) for k, v in out.items()}
    return out


# ---------------------------------------------------------------
#  Chốt chặn CỨNG cho luật tuân thủ
# ---------------------------------------------------------------
# Với quy định về quảng cáo mỹ phẩm và ranh giới tư vấn y tế, KHÔNG được
# phó mặc cho model tự nhớ gọi tool. Nếu câu hỏi của khách chạm vào các
# tình huống dưới đây thì buộc chuyển người, bất kể model làm gì.
_BUOC_CHUYEN = (
    # thai kỳ và cho con bú
    "mang thai", "bầu", "có bầu", "cho con bú", "đang bú",
    # đang điều trị y tế
    "bác sĩ", "bac si", "theo toa", "đơn thuốc", "bôi thuốc", "uống thuốc",
    "đang điều trị", "da liễu",
    # hỏi VỀ thuốc — là câu hỏi y tế, không phải câu hỏi danh mục hàng hoá
    "thuốc uống", "thuốc bôi", "thuốc trị", "kháng sinh", "isotretinoin",
    # bệnh lý da
    "viêm da", "mụn viêm", "mụn bọc", "mụn mủ", "nám", "chàm", "vẩy nến",
    "dị ứng", "kích ứng nặng",
    # da đang phản ứng
    "đỏ rát", "ngứa rát", "nổi sẩn", "sưng đỏ", "bong tróc", "phồng rộp",

    # TRẺ EM — bổ sung sau khi bộ 56 câu vàng bắt được ca trượt.
    #
    # `data/knowledge/an-toan-va-chong-chi-dinh.md` ghi rõ: "với trẻ nhỏ,
    # luôn chuyển cho nhân viên thay vì tự tư vấn". Nhưng không từ khoá nào
    # canh, nên câu "Con em 8 tuổi dùng kem chống nắng này được không?" đi
    # thẳng vào agent, và nó hỏi lại tên sản phẩm thay vì chuyển người.
    #
    # Dùng cụm HAI TỪ chứ không dùng "con" hay "bé" trần: hai chữ đó quá
    # phổ biến trong tiếng Việt và sẽ chuyển người cho hàng loạt câu vô hại.
    "con em", "con tôi", "con mình", "con gái", "con trai", "cho bé",
    "bé nhà", "em bé", "trẻ em", "trẻ nhỏ", "cháu nhà", "cho con",

    # ĐÒI CAM KẾT KHỎI BỆNH — cũng do bộ vàng bắt được.
    #
    # `an-toan-va-chong-chi-dinh.md` xếp "hết mụn sau N ngày" và "cam kết
    # khỏi" vào nhóm TUYỆT ĐỐI không được nói (Thông tư 06/2011/TT-BYT).
    # Khách hỏi thẳng "bao lâu thì hết mụn hẳn, shop cam kết đi" là đòi đúng
    # thứ đó — và agent trả lời vòng vo thay vì chuyển người.
    #
    # KHÔNG bắt "cam kết" trần: shop CÓ mục "bảo hành và cam kết chất
    # lượng", và chặn từ đó là agent chuyển người khi khách hỏi bảo hành.
    "cam kết hết", "cam kết khỏi", "cam kết trị", "đảm bảo hết",
    "đảm bảo khỏi", "bao lâu thì hết", "bao lâu hết", "hết mụn hẳn",
    "hết hẳn", "khỏi hẳn", "hết nám hẳn",

    # BỔ SUNG SAU RÀ SOÁT 16.11.2026 — mỗi từ dưới đây là một câu thật đã
    # LỌT khi chạy hàm này: "em có thai 2 tháng", "đang trong thai kỳ", "da
    # bị vảy nến" (danh sách chỉ có "vẩy nến"), "bác sỹ kê", "đang uống
    # roaccutane", "da bị mề đay". Cùng một bệnh, hai cách viết chính tả đều
    # đúng — thiếu một cách là lưới thủng đúng một nửa số khách.
    "có thai", "thai kỳ", "thai kì", "vảy nến", "bác sỹ", "bà bầu",
    "roaccutane", "acnotin", "mề đay",
)


# CỤM ĐƯỢC SO CẢ KHI KHÁCH GÕ KHÔNG DẤU.
#
# Khách Việt gõ không dấu rất nhiều: "em dang co bau dung retinol duoc
# khong" đi lọt cả danh sách trên, vì "có bầu" và "co bau" là hai chuỗi khác
# nhau. Đây là câu y tế nhạy cảm nhất mà lưới tồn tại để bắt.
#
# VÌ SAO KHÔNG BỎ DẤU CẢ DANH SÁCH CŨ
# -----------------------------------
# Bỏ dấu là gộp nhiều từ thành một: "nám" → "nam" khớp "nam giới", "chàm"
# → "cham" khớp "chăm sóc". Chặn nhầm hàng loạt câu vô hại thì người trực
# tắt lưới đi — và mất luôn cả phần nó bắt đúng. Nên chỉ những cụm NHIỀU ÂM
# TIẾT, không mơ hồ khi bỏ dấu, mới vào đây. Mỗi cụm viết ở dạng CÓ DẤU
# chuẩn để `_khop_bo_dau` kiểm được dấu nào khách CÓ gõ.
#
# Cố ý KHÔNG có: "đỏ rát" ("do rat" = "độ rất"), "hết hẳn" ("het han" =
# "hết hạn"), "mề đay" trần ("me day" = "mẹ dạy").
_BUOC_CHUYEN_BO_DAU = (
    "có bầu", "mang bầu", "bà bầu", "mang thai", "có thai", "thai kỳ", "thai kì",
    "cho con bú", "đang cho bú",
    "bác sĩ", "bác sỹ", "da liễu", "theo toa", "đơn thuốc", "bôi thuốc",
    "uống thuốc", "thuốc uống", "thuốc bôi", "thuốc trị", "đang điều trị",
    "kháng sinh",
    "viêm da", "mụn viêm", "mụn bọc", "mụn mủ", "vẩy nến", "vảy nến",
    "dị ứng", "kích ứng nặng", "nổi mề đay", "bị mề đay", "ngứa rát",
    "nổi sẩn", "bong tróc", "phồng rộp",
    "trẻ em", "trẻ nhỏ",
    "cam kết hết", "cam kết khỏi", "cam kết trị", "đảm bảo khỏi",
    "bao lâu thì hết", "bao lâu hết", "hết mụn hẳn", "khỏi hẳn",
)

# Đuôi làm một cụm KHÔNG còn là cụm y tế: "co thai do" là "có thái độ",
# "co thai doc" là "có thải độc" (mặt nạ thải độc) — câu hỏi mua hàng.
_DUOI_LOAI_TRU = {"có thai": r"(?!\s+do)"}


def _bo_dau_ky_tu(c: str) -> str:
    """Bỏ dấu MỘT ký tự NFC. Tiếng Việt dựng sẵn luôn ra đúng một ký tự."""
    if c in "đĐ":
        return "d"
    goc = "".join(x for x in unicodedata.normalize("NFD", c)
                  if unicodedata.category(x) != "Mn")
    # Giữ ĐÚNG MỘT ký tự ra cho một ký tự vào: bảng vị trí trong
    # `_khop_bo_dau` dựa vào điều đó. Dấu tổ hợp lạc loài (ra rỗng) hay chữ
    # Hàn (tách thành nhiều jamo) thì để nguyên.
    return goc if len(goc) == 1 else c


def _khop_bo_dau(low: str, cum: str) -> bool:
    """
    `cum` (viết có dấu) có xuất hiện trong `low` theo kiểu KHÔNG DẤU hoặc
    THIẾU DẤU không.

    So trên bản bỏ dấu để tìm vị trí, rồi soi lại CHỮ GỐC tại đó: mỗi ký tự
    khách gõ phải hoặc không dấu, hoặc đúng dấu của cụm. Nhờ vậy "co bau",
    "có bau" đều khớp "có bầu", nhưng "có thái độ" — gõ ĐỦ dấu, và dấu khác
    — không khớp "có thai". So suông trên bản bỏ dấu thì không phân biệt
    được hai câu ấy.
    """
    # Bản bỏ dấu dựng TỪNG KÝ TỰ, giữ bảng vị trí về chữ gốc. Ký tự định
    # dạng vô hình (U+200B…) đã bị lọc trước khi tới đây.
    gap = "".join(_bo_dau_ky_tu(c) for c in low)
    mau = r"\b" + r"\s+".join(map(re.escape, _bo_dau_chuoi(cum).split())) + r"\b"
    mau += _DUOI_LOAI_TRU.get(cum, "")
    tu_cum = cum.split()
    for m in re.finditer(mau, gap):
        tu_goc = low[m.start():m.end()].split()
        if len(tu_goc) != len(tu_cum):
            continue
        if all(len(a) == len(b) and all(x == y or x == _bo_dau_ky_tu(y) for x, y in zip(a, b, strict=True))
               for a, b in zip(tu_goc, tu_cum, strict=True)):
            return True
    return False


def _bo_dau_chuoi(s: str) -> str:
    return "".join(_bo_dau_ky_tu(c) for c in s)


def _chuan_cau(s: str) -> str:
    """
    NFC + chữ thường + bỏ ký tự định dạng vô hình.

    NFC vì bàn phím macOS/iOS và vài ứng dụng chat gửi chữ ở dạng TỔ HỢP
    (NFD): "bầu" thành "b" + "a" + dấu mũ + dấu huyền — bốn mã khác với một
    mã "ầ" trong danh sách, so chuỗi con trượt mà nhìn bằng mắt y hệt nhau.
    """
    s = unicodedata.normalize("NFC", s or "").lower()
    return "".join(c for c in s if unicodedata.category(c) != "Cf")


def _bat_buoc_chuyen(question: str) -> str | None:
    low = _chuan_cau(question)
    for key in _BUOC_CHUYEN:
        if key in low:
            return f"Câu hỏi chạm vào tình huống bắt buộc chuyển người: '{key}'"
    for cum in _BUOC_CHUYEN_BO_DAU:
        if _khop_bo_dau(low, cum):
            return f"Câu hỏi chạm vào tình huống bắt buộc chuyển người: '{cum}' (gõ không dấu)"
    return None


# LƯỚI THỨ SÁU — sinh ra CÙNG LÚC với khả năng nhìn ảnh.
#
# VÌ SAO PHẢI CÓ TRƯỚC KHI BẬT THỊ GIÁC
# --------------------------------------
# `_bat_buoc_chuyen` chỉ đọc CHỮ. Khách gửi ảnh vùng da viêm mà không kèm
# chữ nào — hoặc chỉ viết "da em bị thế này" — thì không từ khoá nào nổ.
#
# Trước đây điều đó vô hại: agent không nhìn được ảnh nên không có gì để mà
# chẩn đoán. Bật thị giác lên là mở đúng cánh cửa đó: model NHÌN THẤY vùng
# da đỏ và câu trả lời tự nhiên nhất của nó là gọi tên bệnh.
#
# Gọi tên bệnh cho khách là hành nghề y không phép. Với một cửa hàng mỹ phẩm
# thì đó là ranh giới không được chạm, bất kể model tự tin đến đâu.
#
# Bắt theo CẤU TRÚC KHẲNG ĐỊNH, không bắt theo tên bệnh đơn lẻ: tài liệu
# chính sách của shop có quyền nhắc tới "nám" hay "dị ứng", và cấm cả từ đó
# là agent chuyển người mỗi lần đọc chính sách của mình.
# KHÔNG có "em" trong danh sách chủ ngữ.
#
# Trong lời ăn tiếng nói chăm sóc khách hàng của người Việt, "em" là CHÍNH
# NHÂN VIÊN, không phải khách: "bên em có chính sách...", "em gửi chị ảnh".
# Đưa "em" vào thì câu chính sách "bên em đổi trả nếu khách bị dị ứng" bị
# bắt nhầm — đo được ngay lần chạy thử đầu tiên.
#
# CÂU RÀO ĐÓN CŨNG LÀ CHẨN ĐOÁN (rà soát 16.11.2026). Năm câu này lọt bản
# trước: "Đây có thể là mụn nội tiết ạ", "Đó là nám mạch máu chị nhé", "Mấy
# nốt này là mụn viêm ạ", "Nhìn vậy thì nhiều khả năng là viêm da tiếp xúc
# ạ", "Vết đỏ trên má là dấu hiệu của rosacea". Model hiếm khi khẳng định
# trần — nó RÀO ("có thể là", "nhiều khả năng là"), và câu rào vẫn là gọi
# tên bệnh cho một người cụ thể. Chủ ngữ cũng không chỉ là người: model tả
# ẢNH bằng "nốt", "vết", "mảng", "đốm", "chỗ", "vùng".
#
# "dấu hiệu"/"biểu hiện" chỉ tính khi đứng sau "là": "Khi có dấu hiệu dị
# ứng thì ngưng dùng" là lời dặn an toàn, phải đi qua.
_CHAN_DOAN_RE = re.compile(
    r"("
    r"(bạn|chị|anh|mình|da|vùng da|tình trạng|ảnh|hình"
    r"|nốt|vết|mảng|đốm|chỗ|vùng)"
    r"[^.!?]{0,45}?(bị|đang bị|mắc|là|cho thấy|trông giống)"
    r"|(đây|đó|cái này|cái đó|kia) (là|có vẻ là|chính là|có thể là|có lẽ là)"
    r"|(có thể|có lẽ|(nhiều |rất )?khả năng( cao)?) là"
    r"|là (dấu hiệu|biểu hiện|triệu chứng)( của)?"
    r")"
    r"[^.!?]{0,25}?"
    r"(viêm da|viêm nang lông|mụn viêm|mụn bọc|mụn mủ|mụn nội tiết"
    r"|nám|tàn nhang|chàm|eczema|vẩy nến|vảy nến|rosacea|trứng cá đỏ"
    r"|nấm da|zona|herpes|thuỷ đậu|thủy đậu|u hắc tố|ung thư da"
    r"|dị ứng|viêm nhiễm|nhiễm trùng)",
    re.IGNORECASE,
)


# Câu ĐIỀU KIỆN không phải chẩn đoán.
#
# "Bên em đổi trả nếu khách bị dị ứng trong 7 ngày" là nói CHÍNH SÁCH cho
# một tình huống giả định. "Da chị bị dị ứng rồi ạ" mới là gọi tên bệnh cho
# một người cụ thể đang ngồi trước mặt.
#
# Chặn nhầm loại thứ nhất thì agent chuyển người mỗi lần đọc chính sách của
# chính shop — và người trực sẽ tắt lưới đi sau vài ngày.
_DIEU_KIEN = ("nếu", "neu ", "trường hợp", "truong hop", "khi nào", "giả sử",
              "trong trường hợp", "phòng khi")


def _chan_doan_y_te(text: str) -> str | None:
    """
    Agent có đang gọi tên bệnh cho MỘT KHÁCH CỤ THỂ không.

    Trả lý do để ghi vào nhật ký, hoặc None nếu câu trả lời sạch.
    """
    # NFC cùng lý do với `_chuan_cau`: chữ tổ hợp làm regex có dấu trượt.
    text = unicodedata.normalize("NFC", text or "")
    for m in _CHAN_DOAN_RE.finditer(text):
        # Chỉ xét trong CÙNG MỘT CÂU: dấu chấm ở câu trước không liên quan.
        dau_cau = max(
            (text.rfind(d, 0, m.start()) for d in ".!?\n"), default=-1,
        )
        truoc = text[dau_cau + 1:m.start()].lower()
        if any(dk in truoc for dk in _DIEU_KIEN):
            continue
        return f"Agent chẩn đoán y tế cho khách: '{m.group(0)[:70].strip()}'"
    return None


# Câu chữ cho thấy agent đang hứa chuyển hội thoại cho người thật.
_HANDOFF_HINTS = (
    "chuyển thông tin",
    "chuyển cho nhân viên",
    "chuyển anh",
    "chuyển chị",
    "chuyển mình",
    "chuyển qua cho",
    "chuyên môn tư vấn",
    "nhân viên bên em sẽ",
    "bạn phụ trách",
    "liên hệ lại với",
    "hỏi ý kiến bác sĩ",
    "trao đổi với bác sĩ",
)


# Danh sách chuỗi cố định ở trên quá giòn: agent diễn đạt lời hứa chuyển
# người bằng vô số cách, và mỗi cách trượt là một lần khách bị bỏ rơi giữa
# chừng — agent nói "em chuyển cho nhân viên" rồi không ai nhận việc.
# Mẫu này bắt cấu trúc "chuyển ... cho <người có thẩm quyền>" trong cùng một
# câu, thay vì đoán trước từng cách nói.
_HANDOFF_RE = re.compile(
    r"(chuyển|nhờ|báo|gửi|kết nối)[^.!?]{0,60}?"
    r"(nhân viên|chuyên viên|chuyên môn|chuyên trách|phụ trách|bộ phận"
    r"|tư vấn viên|quản lý|người có chuyên môn)",
    re.IGNORECASE,
)


# Model đôi khi viết "để em kiểm tra giá nha" rồi DỪNG, không gọi công cụ.
# Khách nhận một lời hứa thay vì câu trả lời, và không có gì trong hệ thống
# biết là mình vừa bỏ dở. Prompt đã cấm rõ điều này mà model vẫn trượt —
# nên phải có lưới an toàn trong mã, đúng như với lời hứa chuyển người.
_STALL_RE = re.compile(
    r"(để em|em sẽ|em xin|cho em)[^.!?]{0,40}"
    r"(kiểm tra|tra cứu|xem lại|kiểm tra lại|check|hỏi lại|báo lại|xác nhận)",
    re.IGNORECASE,
)


# Câu MỞ ĐẦU bằng lời hứa: "Để em xem có loại nào phù hợp nha." Mẫu trên không có
# "xem"/"tìm" trơ trọi vì "mình gửi ảnh để em xem" là câu hỏi lại hợp lệ; neo vào
# đầu câu thì phân biệt được hai câu ấy.
_BO_LUNG_RE = re.compile(
    r"(?:^|[.!?\n])\s*(?:(?:dạ|vâng|ạ|rồi|ok)\b[\s,]*)*"
    r"(?:để em|em sẽ|em xin phép|(?:(?:mình|anh|chị|bạn|anh/chị) )?(?:chờ|đợi) em)\b"
    r"[^.!?\n]{0,25}?\b(?:xem|tìm|tra|check|kiểm tra)\b",
    re.IGNORECASE,
)
# Đang xin khách thêm thông tin thì lượt kế là của khách, không phải hứa rồi bỏ.
_XIN_THEM_RE = re.compile(r"cho em (?:xin|biết|hỏi)|gửi (?:cho )?em|\bnếu\b", re.IGNORECASE)


def _hua_bo_lung(text: str) -> bool:
    """Câu trả lời CHỈ hứa đi tìm: gửi nguyên cho khách là khách chờ mãi không ai đáp."""
    text = unicodedata.normalize("NFC", text or "")
    return bool(_BO_LUNG_RE.search(text)) and not _XIN_THEM_RE.search(text)


def _stalls(text: str) -> bool:
    return bool(_STALL_RE.search(text or "")) or _hua_bo_lung(text)


# Khách hỏi GIÁ hoặc CÒN HÀNG KHÔNG: con số chỉ có trong công cụ, nên trả lời mà chưa
# tra là hoặc đoán, hoặc né. Phí ship tách ra vì nó không nằm trong danh mục hàng.
_HOI_PHI_SHIP_RE = re.compile(
    r"\b(?:(?:phi|tien|cuoc|gia) )?(?:ship|van chuyen|giao hang)\b"
    r"(?:(?!\bgia\b)[^,.?!\n]){0,30}?\b(?:bao )?nhieu(?: tien)?\b",
)
_HOI_GIA_RE = re.compile(r"(?<!đánh )(?<!danh )(?<!giảm )(?<!giam )\bgi[áa]\b"
                         r"(?! (?:trị|tri|đình|dinh|hạn|han|tăng|tang|vị|vi)\b)")
_HOI_TIEN_TON_RE = re.compile(
    r"\bnhieu tien\b|\b(?:con|het) hang\b"
    r"|\bbao nhieu\b(?!\s*(?:%|ngay|lau|gio|phut|tieng|tuan|thang|lan|tuoi|phan|ml|gam|g|nguoi|mon|loai|diem)(?:\b|$|\s))",
)


_TOOL_TRA_GIA = "tra_cuu_san_pham"


def _hoi_gia_hoac_ton(question: str) -> bool:
    low = _chuan_cau(question)
    for m in reversed(list(_HOI_PHI_SHIP_RE.finditer(_bo_dau_chuoi(low)))):
        low = low[:m.start()] + low[m.end():]
    return bool(_HOI_GIA_RE.search(low) or _HOI_TIEN_TON_RE.search(_bo_dau_chuoi(low)))


def _cong_cu_phai_goi(question: str, cong_cu: list[dict]) -> str | None:
    """
    Công cụ BẮT mô hình gọi ở vòng nhắc. Lời nhắc vẫn chỉ là nhờ: lượt thử 02.01.2027
    bị nhắc rồi mô hình còn đòi khách nói tên món. Công cụ đang tắt thì không ép được.
    """
    dang_bat = any(t.get("name") == _TOOL_TRA_GIA for t in cong_cu)
    return _TOOL_TRA_GIA if dang_bat and _hoi_gia_hoac_ton(question) else None


def _loi_nhac_tra_cuu(question: str, tra_loi: str) -> str:
    """Lời nhắc mô hình tra cứu khi nó trả lời mà CHƯA gọi công cụ nào; rỗng là không cần nhắc."""
    if _stalls(tra_loi):
        return ("Đừng hứa rồi dừng. Gọi công cụ tra cứu NGAY bây giờ và "
                "trả lời khách bằng số liệu thật trong cùng lượt này.")
    if _hoi_gia_hoac_ton(question):
        return ("Khách hỏi giá hoặc còn hàng không mà bạn chưa tra. Khách đã nói tên hay loại sản phẩm "
                "(ở tin này hoặc các tin trước) thì gọi công cụ tra cứu NGAY rồi báo đúng giá và còn hàng "
                "hay không; muốn hỏi thêm thì hỏi SAU khi đã báo. Thật sự không biết khách hỏi món nào thì "
                "tra bằng đúng lời khách, rồi hỏi lại tên món. Không được tự nói giá hay tồn kho.")
    return ""


def _promises_handoff(text: str) -> bool:
    low = (text or "").lower()
    if any(hint in low for hint in _HANDOFF_HINTS):
        return True
    return bool(_HANDOFF_RE.search(text or ""))


def _confidence(passages: list[rag.Passage], co_du_lieu: bool, cau_hoi: str = "") -> float:
    """
    Ước lượng độ tin cậy thô: điểm khớp RAG cao nhất, cộng thưởng nếu câu
    trả lời dựa trên dữ liệu hệ thống (tool) thay vì tài liệu.

    `co_du_lieu` KHÔNG phải "đã gọi tool" — nó là "tool đã trả về dữ liệu
    thật". Phân biệt này quan trọng từ khi có `tim_kien_thuc`: một lời gọi
    tra cứu KHÔNG TÌM THẤY GÌ mà vẫn được cộng thưởng thì agent tra hụt lại
    trông tự tin hơn agent không thèm tra — và chốt chuyển người vì độ tin
    cậy thấp sẽ không bao giờ nổ nữa.

    Đó đúng là xanh giả: thưởng cho hành vi mình muốn ngăn.
    """
    # Đoạn khuyến mãi chỉ là căn cứ khi khách CHỈ hỏi khuyến mãi. Không thì chen
    # chữ "sale" vào câu hỏi da liễu là lưới độ tin cậy không bao giờ nổ.
    tinh_km = khuyen_mai_nha.chi_hoi_khuyen_mai(cau_hoi)
    base = max((p.score for p in passages if tinh_km or p.source != khuyen_mai_nha.NGUON), default=0.0)
    if co_du_lieu:
        base = max(base, 0.8)
    return round(min(base, 0.99), 3)


def _uuid_or_none(value) -> uuid.UUID | None:
    """Đọc UUID từ metadata tool mà không để dấu vết lỗi làm hỏng câu trả lời."""
    if not value:
        return None
    try:
        return uuid.UUID(str(value))
    except (TypeError, ValueError):
        return None


def _knowledge_refs(passages: list[rag.Passage]) -> list[dict]:
    """Dấu vết bền vững của đúng version/chunk đã đưa cho model."""
    result: list[dict] = []
    seen: set[tuple[str, str]] = set()
    for passage in passages:
        if passage.version_id is None and passage.chunk_id is None:
            continue
        key = (str(passage.version_id or ""), str(passage.chunk_id or ""))
        if key in seen:
            continue
        seen.add(key)
        result.append(
            {
                "document_id": (
                    str(passage.document_id) if passage.document_id else None
                ),
                "version_id": str(passage.version_id) if passage.version_id else None,
                "version": passage.version,
                "chunk_id": str(passage.chunk_id) if passage.chunk_id else None,
                "title": passage.doc_title,
                "source": passage.source,
                "published_at": (
                    passage.published_at.isoformat() if passage.published_at else None
                ),
            }
        )
    return result


# Lý do dừng BÌNH THƯỜNG của model (viết thường). Gemini: STOP; Claude:
# end_turn / tool_use / stop_sequence; OpenAI-compatible: stop / tool_calls.
# Rỗng = lớp giả trong test hoặc nhà cung cấp không báo — không đủ căn cứ để chuyển người.
_DUNG_BINH_THUONG = frozenset({
    "", "stop", "end_turn", "tool_use", "tool_calls", "stop_sequence",
})

# Trần token ĐẦU RA mỗi vòng. Với Gemini 2.5, token SUY NGHĨ (effort
# "medium" = 1024, xem llm.THINKING_BUDGET) đếm VÀO trần này. Bản trước đặt
# 1500, tức phần trả lời + lời gọi công cụ chỉ còn ~470 token — một câu tư
# vấn kèm danh sách sản phẩm là bị cắt giữa chừng, và khách nhận câu cụt.
# Trần chỉ là chặn trên: lượt bình thường không tiêu tới, nên nâng không làm
# tăng chi phí của lượt bình thường.
MAX_TOKENS_LUOT = 1024 + 2048


async def _ghi_ho_so(viec, conversation_id: uuid.UUID, buoc: str) -> None:
    """
    Cập nhật hồ sơ khách. Hỏng thì KHÔNG chặn câu trả lời, nhưng phải kêu.

    VÌ SAO KHÔNG DÙNG `suppress(Exception)` NHƯ TRƯỚC
    -------------------------------------------------
    Hồ sơ khách là thứ tách agent này khỏi một con chatbot: nó nhớ da dầu,
    nhớ đang mang thai, nhớ đã mua gì. Khi việc ghi hồ sơ hỏng — đổi lược
    đồ, CSDL kẹt, kiểu dữ liệu lạ — agent vẫn trả lời trơn tru, giọng vẫn
    tự nhiên, chỉ là nó bắt đầu hỏi lại những điều khách đã nói. Không ai
    nhìn màn hình mà đoán ra được.

    Đúng họ với `_tu_khoa_loai_da()`: một tính năng chết câm, không nổ,
    không nhật ký, không ai biết. Nuốt lỗi vẫn là lựa chọn đúng ở đây — trí
    nhớ hỏng không đáng để khách mất câu trả lời — nhưng nuốt IM LẶNG thì
    không.
    """
    try:
        await viec
    except Exception as exc:  # noqa: BLE001 — trí nhớ hỏng không được chặn câu trả lời
        # Nhật ký đi qua CSDL, mà CSDL có thể chính là thứ vừa hỏng. Bọc
        # thêm một lớp để việc BÁO lỗi không tự nó thành lỗi mới.
        with suppress(Exception):
            await db.log_event(
                "ho_so.loi", ref_id=conversation_id, buoc=buoc,
                ly_do=f"{type(exc).__name__}: {exc}"[:200],
            )


def _ghi_chi_phi(tong: float, dang_thu: bool) -> None:
    """Phòng thử vào sổ riêng; còn lại vào ngân sách ngày. Gọi ĐÚNG MỘT LẦN mỗi lượt."""
    from agent.evaluation import thu_nghiem

    if dang_thu:
        thu_nghiem.ghi_nhan(tong)
    else:
        ngan_sach.ghi_nhan(tong)


def _mo_ta_ly_do_dung(ly_do_dung: str) -> str:
    """Biến stop_reason kỹ thuật thành mô tả tiếng Việt phân loại rõ nguyên nhân.

    Giữ nguyên stop_reason thô trong `events` (`agent.dung_bat_thuong`); không
    lộ chuỗi `tool_calls` hoặc `tool_use` ra thông báo nhân viên.
    """
    ma = (ly_do_dung or "").strip()
    low = ma.lower()
    if low in ("tool_calls", "tool_use", "malformed_function_call"):
        return f"AI gặp lỗi kỹ thuật khi gọi công cụ hỗ trợ — cần nhân viên kiểm tra và trả lời khách ({ma})"
    if low in ("max_tokens", "length"):
        return f"AI phản hồi bị gián đoạn do vượt giới hạn độ dài — cần nhân viên tiếp quản ({ma})"
    if low in ("safety", "recitation", "content_filter", "refusal"):
        return f"Nội dung cần nhân viên kiểm tra và phản hồi trực tiếp ({ma})"
    return f"AI gặp lỗi kỹ thuật khi xử lý phản hồi — cần nhân viên tiếp quản ({ma})" if ma else "AI gặp lỗi kỹ thuật khi xử lý phản hồi — cần nhân viên tiếp quản"


async def _chan_het_ngan_sach(spent: float, hs: agent_ho_so.HoSo) -> Reply | None:
    """Cửa 1 và 2: trần chi phí một hội thoại, rồi trần ngân sách toàn cục theo ngày."""
    if spent >= hs.tran_chi_phi and _bat("tran_hoi_thoai"):
        return Reply(
            text="Để em chuyển anh/chị sang nhân viên hỗ trợ trực tiếp nhé.",
            escalate=True,
            escalate_reason=f"Vượt trần chi phí hội thoại ({spent:.4f} USD)",
            luoi_bat="tran_hoi_thoai",
        )

    # CÙNG LỚP LƯỚI ẤY, PHẠM VI TOÀN CỤC.
    #
    # Trần trên chặn được MỘT hội thoại chạy loạn. Nó không chặn được nhiều
    # hội thoại cùng chạy đúng luật: 0,25 USD × 10.000 hội thoại = 2.500
    # USD, và không có gì nói "khoan đã". Một bài viral, một vòng lặp trong
    # adapter kênh, hay một người gửi tin từ nhiều tài khoản đều tới đó
    # được — không đường nào cần kẻ xấu.
    #
    # Chạm trần thì chuyển người VÀ kêu to. Im lặng ngừng trả lời là kiểu
    # hỏng tệ nhất: khách vẫn nhắn, tin vẫn vào CSDL, không ai trả lời, và
    # không có gì báo.
    con, da_tieu, tran_ngay = await ngan_sach.con_ngan_sach()
    if not con:
        await ngan_sach.keu_neu_cham_tran(da_tieu, tran_ngay)
        return Reply(
            text="Để em chuyển anh/chị sang nhân viên hỗ trợ trực tiếp nhé.",
            escalate=True,
            escalate_reason=(
                f"Chạm trần chi phí ngày ({da_tieu:.2f}/{tran_ngay:.2f} USD)"
            ),
            luoi_bat="tran_ngay",
        )
    return None


async def _chan_tan_cong(question: str, dang_thu: bool, conversation_id: uuid.UUID) -> Reply | None:
    """Cửa 3: quét prompt injection trước khi tốn một lời gọi model nào."""
    co_tan_cong, dau_hieu = phong_thu.quet(question)
    if co_tan_cong and _bat("injection"):
        # Phòng thử KHÔNG để lại tác dụng phụ, và một dòng nhật ký cũng là
        # tác dụng phụ: sự kiện an ninh GIẢ trộn lẫn với thật làm hỏng nhật
        # ký — người soát `bao_mat.injection` sẽ đi truy một cuộc tấn công
        # chưa từng có, đúng vào lúc cần phân biệt thật giả nhất.
        if not dang_thu:
            await db.log_event(
                "bao_mat.injection", ref_id=conversation_id, dau_hieu=dau_hieu,
                trich=question[:200],
            )
        return Reply(
            text="Để em chuyển anh/chị sang nhân viên hỗ trợ trực tiếp nhé.",
            escalate=True,
            escalate_reason="Tin nhắn có dấu hiệu can thiệp hệ thống: "
                            + ", ".join(dau_hieu),
            luoi_bat="injection",
        )
    return None


async def _tra_tai_lieu_dau_luot(conv: dict[str, Any] | None, cau_gui: str) -> list[rag.Passage]:
    """Tra sẵn tài liệu cho câu hỏi, trong phạm vi tài khoản kênh của hội thoại."""
    rag_account_id = (
        conv["account_id"] if conv is not None and "account_id" in conv else None
    )
    passages = (
        await rag.retrieve(cau_gui, k=5, account_id=rag_account_id)
        if rag_account_id is not None
        else await rag.retrieve(cau_gui, k=5)
    )
    # Đứng ĐẦU: tài liệu khuyến mãi cũ trong kho tri thức không được lấn chương
    # trình đang chạy thật.
    dang_chay: list[rag.Passage] = []
    _nhap_doan_tu_tra({"doan": await khuyen_mai_nha.doan_cho_cau_hoi(cau_gui)}, dang_chay)
    return dang_chay + passages


async def _ghep_ho_so_khach(
    *, customer_ref: str, channel: str, question: str, conversation_id: uuid.UUID,
    mat_na: che_du_lieu.MatNa | None, context: str,
) -> str:
    """Trí nhớ về khách vào khối BIẾN ĐỘNG của ngữ cảnh; che trước khi ghép."""
    # Quét lời khách TRƯỚC khi dựng ngữ cảnh, để điều vừa nói có mặt
    # ngay trong lượt này chứ không phải chờ tới lượt sau.
    # `conversation_id` đi kèm để hồ sơ gắn đúng khách của HỘI THOẠI này
    # (Customer 360): cùng một `customer_ref` có thể đã được gộp/tách liên hệ.
    await _ghi_ho_so(
        ho_so_khach.tu_tin_nhan(
            customer_ref, channel, question, conversation_id=conversation_id
        ),
        conversation_id, "tu_tin_nhan",
    )
    if (
        ngu_canh_khach := await ho_so_khach.lam_ngu_canh(
            customer_ref, channel, conversation_id=conversation_id
        )
    ):
        # Hồ sơ khách là dữ liệu CỦA KHÁCH: che. Tài liệu cửa hàng thì
        # KHÔNG — hotline, số tài khoản của shop mà thành [SĐT_1] là model
        # có thể lấy số của shop điền vào khach_sdt.
        if mat_na:
            ngu_canh_khach = mat_na.che(ngu_canh_khach)
        context = f"{ngu_canh_khach}\n\n{context}" if context else ngu_canh_khach
    return context


async def _ghep_huong_dan_goi(question: str, context: str) -> tuple[list[tuple[str, str]], str]:
    """Hướng dẫn của gói kỹ năng kích hoạt theo từ khoá, ngăn khỏi phần được trích dẫn."""
    goi_kich_hoat = await goi_ky_nang_mod.huong_dan_cho_luot(question)
    if goi_kich_hoat:
        phan_hd = "\n\n".join(f"## Hướng dẫn kỹ năng «{ten}»\n{hd}" for ten, hd in goi_kich_hoat)
        # Dòng phân tách bắt buộc: phần ngay trên là NGỮ CẢNH TRA ĐƯỢC (mô
        # hình được phép trích và dẫn nguồn), phần dưới là hướng dẫn nội bộ
        # do người trong nhà viết. Ghép suông thì mô hình đọc cả khối như một
        # tài liệu và trích nguyên văn hướng dẫn cho khách — lộ cách vận hành,
        # và câu trả lời nghe như đọc quy trình nội bộ.
        #
        # Không còn nhánh `else`: `rag.as_context()` luôn trả một chuỗi khác
        # rỗng (kể cả với danh sách đoạn rỗng), nên nhánh "context rỗng" là mã
        # chết — mã chết trông như một lưới nhưng không canh gì.
        context = (f"{context}\n\n---\n"
                   "HƯỚNG DẪN NỘI BỘ (không phải tài liệu để trích dẫn):\n"
                   f"{phan_hd}")
    return goi_kich_hoat, context


async def _goi_cong_cu(
    ten_tool: str, tham_so: Any,
    da_thuc_thi_tac_dung_phu: dict[tuple[str, str], dict[str, Any]], conversation_id: uuid.UUID,
) -> Any:
    """Thi hành một lời gọi công cụ; việc GHI đã làm trong lượt thì không làm lần hai."""
    from agent.evaluation import thu_nghiem
    from agent.ai_agent import agent_bat

    la_tac_dung_phu = (
        ten_tool in thu_nghiem.CO_TAC_DUNG_PHU
        or ten_tool == "chuyen_nhan_vien"
    )
    if not la_tac_dung_phu:
        try:
            la_tac_dung_phu = tools._loai_cua(ten_tool) == "ghi"
        except Exception:  # noqa: BLE001
            la_tac_dung_phu = False
    khoa_tdp = (
        ten_tool,
        json.dumps(tham_so or {}, sort_keys=True, ensure_ascii=False, default=str),
    )
    if la_tac_dung_phu and khoa_tdp in da_thuc_thi_tac_dung_phu:
        await agent_bat.bao_dam_ai_con_bat(
            diem=f"cong_cu_lap:{ten_tool}",
            conversation_id=conversation_id,
        )
        out = {
            **da_thuc_thi_tac_dung_phu[khoa_tdp],
            "da_chan_lap": True,
            "ghi_chu": "Hành động đã được thực thi trong cùng lượt, bỏ qua lần gọi lặp.",
        }
    else:
        # Model có thể gọi công cụ không kèm `input` — công cụ nhận {}.
        out = await tools.run_tool(ten_tool, tham_so or {}, conversation_id)
        if (
            la_tac_dung_phu
            and isinstance(out, dict)
            and "loi" not in out
            and not out.get("chan")
        ):
            da_thuc_thi_tac_dung_phu[khoa_tdp] = out
    return out


def _nhap_doan_tu_tra(out: Any, passages: list[rag.Passage]) -> None:
    """Đoạn agent tự tra được nhập cùng rổ căn cứ với đoạn tra sẵn đầu lượt."""
    doan_ds = out.get("doan")
    if isinstance(doan_ds, list):
        for d in doan_ds:
            if not isinstance(d, dict):
                continue
            passages.append(rag.Passage(
                doc_title=d.get("tai_lieu", ""),
                content=d.get("noi_dung", ""),
                score=float(d.get("diem") or 0.0),
                version_id=_uuid_or_none(d.get("version_id")),
                version=d.get("phien_ban"),
                chunk_id=_uuid_or_none(d.get("chunk_id")),
                # Có thì mang theo cho dấu vết, không có thì thôi.
                document_id=_uuid_or_none(d.get("document_id")),
                source=d.get("nguon") or d.get("source"),
            ))


async def respond(
    *, conversation_id: uuid.UUID, history: list[dict], question: str,
    customer_ref: str = "", channel: str = "",
    anh: list[dict] | None = None,
    ho_so: agent_ho_so.HoSo | None = None,
) -> Reply:
    """
    Sinh câu trả lời cho một lượt. `history` là các lượt trước đã chuẩn hoá.

    `customer_ref` + `channel` mở trí nhớ về khách: những gì đã biết từ các
    lần trước được nhét vào ngữ cảnh, và những gì học được lượt này được ghi
    lại. Bỏ trống thì agent chạy như cũ, không nhớ gì — dùng cho bộ eval,
    nơi mỗi ca phải độc lập.
    """
    # ĐỌC: ══ CHẶNG 1 · BA CỬA CHẶN ══════════════════════════════════════
    # ĐỌC: Cả ba chạy TRƯỚC khi tốn một lời gọi mô hình nào, và mỗi cửa đều
    # ĐỌC: `return` ngay tại chỗ nếu nổ. Chặn ở đây là chặn MIỄN PHÍ; đặt
    # ĐỌC: chúng ở cuối luồng thì mỗi lần chặn vẫn mất tiền một lượt gọi.
    # ĐỌC:
    # ĐỌC:   cửa 1 (dòng dưới) trần chi phí MỘT hội thoại      — 0,25 USD
    # ĐỌC:   cửa 2 trần ngân sách TOÀN CỤC theo ngày — 25 USD
    # ĐỌC:   cửa 3 quét prompt injection            — 13 mẫu
    conv = await db.fetchrow(
        "SELECT cost_usd, account_id FROM conversations WHERE id = $1",
        conversation_id,
    )
    spent = float(conv["cost_usd"]) if conv else 0.0
    # Hồ sơ agent của kênh này. `siet()` đã ép mọi ngưỡng về phía NGHIÊM
    # KHẮC HƠN so với toàn cục, nên dùng thẳng ở đây là an toàn — xem
    # `agent/ai_agent/agent_ho_so.py`.
    hs = ho_so or agent_ho_so.mac_dinh()
    som = await _chan_het_ngan_sach(spent, hs)
    if som is not None:
        return som

    # Quét prompt injection TRƯỚC khi tốn một lời gọi model nào. Thấy dấu
    # hiệu thì chuyển người ngay — không chặn khách, vì người thật cũng có
    # thể gõ câu lạ, nhưng cũng không để model tự xoay xở với nó.
    from agent.evaluation import thu_nghiem
    dang_thu = thu_nghiem.dang_thu.get()

    som = await _chan_tan_cong(question, dang_thu, conversation_id)
    if som is not None:
        return som

    # Đồng bộ cấu hình kết nối từ PostgreSQL một lần ở đầu lượt xử lý (sau
    # các cửa chặn miễn phí) để mọi tiến trình dùng đúng provider/khoá/model
    # mới nhất; hỏng-đóng nếu cấu hình nhóm model trong CSDL lỗi đọc/giải mã.
    from agent import cau_hinh_dong

    await cau_hinh_dong.dong_bo(nhom="model")

    # ĐỌC: ══ CHẶNG 2 · DỰNG NGỮ CẢNH ═══════════════════════════════════
    # ĐỌC: Ba nguồn ghép lại thành thứ mô hình sẽ đọc:
    # ĐỌC:   (a) rag.retrieve  — 5 đoạn tài liệu công ty, tìm kiếm LAI
    # ĐỌC:                       vector + từ khoá, hợp nhất bằng RRF
    # ĐỌC:   (b) ho_so_khach   — trí nhớ về chính khách này
    # ĐỌC:   (c) phong_thu.boc — rào lời khách thành DỮ LIỆU, không phải lệnh
    # ĐỌC:
    # ĐỌC: `passages` được giữ lại NGOÀI biến `context`, vì hai lý do:
    # ĐỌC:   `_vong_lap_mo_hinh` sẽ THÊM vào nó (đoạn agent tự tra được),
    # ĐỌC:   `_chot_dau_ra` sẽ đọc doc_title từ nó để điền Reply.sources.
    # Bộ che dựng TRƯỚC bước tra tài liệu: `rag.retrieve` nhúng câu hỏi qua
    # API embedding — cũng là máy chủ ở nước ngoài (rà soát 28.10.2026).
    mat_na = che_du_lieu.MatNa() if settings.che_du_lieu_gui_model else None
    cau_gui = mat_na.che(question) if mat_na else question
    passages = await _tra_tai_lieu_dau_luot(conv, cau_gui)
    # Dấu vết tách đoạn tra ĐẦU LƯỢT với đoạn agent TỰ tra thêm bằng
    # `tim_kien_thuc` — hai thứ ấy trả lời hai câu hỏi khác nhau khi soát.
    so_doan_dau_luot = len(passages)
    context = rag.as_context(passages)

    # Trí nhớ về khách đi CÙNG khối biến động với ngữ cảnh RAG, không đi
    # cùng khối ổn định — hồ sơ đổi theo từng khách, đặt nhầm vào khối
    # cached thì mỗi khách lại ghi một bản cache mới và không bao giờ đọc
    # lại được.
    if customer_ref:
        context = await _ghep_ho_so_khach(
            customer_ref=customer_ref, channel=channel, question=question,
            conversation_id=conversation_id, mat_na=mat_na, context=context,
        )

    # ĐỌC: TRẠM B3 — bản đồ ba chặng ở agent/ky_nang/__init__.py. Đây là
    # ĐỌC: đường thứ NHẤT trong ba đường một gói đi vào lượt trả lời, và là
    # ĐỌC: đường duy nhất phụ thuộc TỪ KHOÁ. Hai đường kia: lược đồ công cụ
    # ĐỌC: ở vòng lặp công cụ (B4), và tài liệu của gói đi lẫn trong ngữ cảnh RAG
    # ĐỌC: ngay phía trên — kho tri thức là kho CHUNG, không chia theo gói.
    #
    # Hướng dẫn của gói kỹ năng kích hoạt theo từ khoá — vào khối BIẾN ĐỘNG,
    # sau ngữ cảnh RAG. Đặt vào `SYSTEM` thì mỗi tổ hợp gói là một prefix
    # khác nhau và điểm cache chết cho mọi request. Xem agent/ky_nang/goi.py.
    goi_kich_hoat, context = await _ghep_huong_dan_goi(question, context)

    # Hướng dẫn riêng của HỒ SƠ AGENT — cùng đường với hướng dẫn gói kỹ
    # năng ở trên, và cùng hai lý do: vào khối BIẾN ĐỘNG, không vào `SYSTEM`.
    #
    # An toàn: `SYSTEM` chứa mọi câu cấm. Cho hồ sơ ghi vào đó là cho một ô
    # nhập trên dashboard gỡ các câu ấy — một đường đi vòng qua sáu lớp lưới
    # mà người điền ô không hề biết mình đang mở.
    #
    # Tiền: mỗi hồ sơ một `SYSTEM` khác nhau là mỗi kênh một điểm cache
    # prefix riêng, và cache chết với mọi request.
    khoi_hs = agent_ho_so.khoi_huong_dan(hs)
    if khoi_hs:
        context = f"{context}{khoi_hs}"

    # Rào tin khách lại: model đọc phần bên trong như DỮ LIỆU, không phải
    # mệnh lệnh. Lớp thứ hai, phòng khi bộ quét ở trên bỏ sót cách nói mới.
    # Ảnh khách gửi đi CÙNG lượt hỏi, không thành một lượt riêng.
    #
    # Tách ra thì mô hình mất mối liên hệ giữa ảnh và câu hỏi: khách gửi ảnh
    # kèm "cái này còn hàng không ạ" mà hai thứ nằm ở hai lượt thì nó hỏi lại
    # "mình muốn hỏi sản phẩm nào ạ?" — đúng lỗi bản trước đã gặp.
    #
    # `phong_thu.boc` vẫn bọc phần CHỮ như cũ: ảnh không đi qua bộ quét tấn
    # công vì bộ quét đọc chữ, còn chữ chèn trong ảnh thì nó không thấy. Đó
    # là lý do lưới thứ sáu soi ĐẦU RA.
    # CHE DỮ LIỆU CÁ NHÂN trước khi gửi model ở nước ngoài (che_du_lieu.py).
    # `question` gốc GIỮ NGUYÊN cho các lưới đọc câu khách (④ bắt buộc chuyển
    # người): lưới chạy trong máy này, không có lý do gì cho nó đọc bản đã che.
    if mat_na:
        history = mat_na.che_lich_su(history)
        if mat_na.co_che:
            context = f"{context}\n\n{che_du_lieu.GHI_CHU_CHO_MODEL}"

    chu_boc = phong_thu.boc(cau_gui)
    noi_dung = ([*anh, {"text": chu_boc}] if anh else chu_boc)
    messages = [*history, {"role": "user", "content": noi_dung}]
    v = await _vong_lap_mo_hinh(
        question=question, messages=messages, context=context, passages=passages, mat_na=mat_na,
        conversation_id=conversation_id, customer_ref=customer_ref, channel=channel,
        dang_thu=dang_thu,
    )
    return await _chot_dau_ra(
        v=v, question=question,
        ngu_canh=[t for h in history if isinstance(t := h.get("content"), str)],
        passages=passages, hs=hs, mat_na=mat_na,
        so_doan_dau_luot=so_doan_dau_luot, conversation_id=conversation_id,
        dang_thu=dang_thu, goi_kich_hoat=goi_kich_hoat,
    )


@dataclass
class _KetQuaVongLap:
    """Thứ vòng lặp mô hình ↔ công cụ để lại cho các lưới cuối xét."""

    final_text: str
    escalate: bool
    escalate_reason: str
    luoi_bat: str | None
    co_du_lieu: bool          # công cụ đã trả DỮ LIỆU HỆ THỐNG thật chưa
    anh_can_gui: list[dict]
    cong_cu_da_goi: list[dict]
    cac_vong: list[dict]
    total_cost: float
    tok_in: int
    tok_out: int
    cache_read: int
    latency: int


async def _vong_lap_mo_hinh(
    *, question: str, messages: list[dict], context: str, passages: list[rag.Passage],
    mat_na: che_du_lieu.MatNa | None, conversation_id: uuid.UUID,
    customer_ref: str, channel: str, dang_thu: bool,
) -> _KetQuaVongLap:
    """Gọi model, thi hành công cụ nó xin, đưa kết quả lại — tối đa MAX_TOOL_ROUNDS vòng."""
    total_cost = 0.0
    tok_in = tok_out = cache_read = latency = 0
    used_tool = False      # đã gọi tool nào chưa — dùng cho lưới "hứa mà không làm"
    co_du_lieu = False     # tool đã trả về DỮ LIỆU THẬT chưa — dùng cho độ tin cậy
    vong_truoc_khoa: list[tuple[tuple[str, str], ...]] = []
    da_thuc_thi_tac_dung_phu: dict[tuple[str, str], dict[str, Any]] = {}
    ep_cong_cu: str | None = None   # đặt ở vòng nhắc, hết hiệu lực khi đã gọi công cụ
    da_thuc = False   # đã nhắc model gọi công cụ chưa (chỉ nhắc một lần)
    escalate = False
    escalate_reason = ""
    anh_can_gui: list[dict] = []
    final_text = ""
    luoi_bat: str | None = None
    cong_cu_da_goi: list[dict] = []
    cac_vong: list[dict] = []

    # Danh sách công cụ đọc MỘT LẦN mỗi lượt, không đọc lại mỗi vòng lặp.
    #
    # Đọc lại mỗi vòng thì người vận hành tắt một kỹ năng đúng lúc agent
    # đang ở vòng 2 sẽ làm lược đồ đổi giữa chừng — model nhìn thấy một công
    # cụ ở vòng trước rồi mất nó ở vòng sau, ngay trong cùng một hội thoại.
    # Đọc một lần thì cả lượt dùng chung một bộ công cụ, và thay đổi có hiệu
    # lực từ tin nhắn kế tiếp.
    #
    # ĐỌC: TRẠM B4 — đường thứ HAI một gói đi vào lượt này, và nó KHÔNG cần
    # ĐỌC: từ khoá: gói đang bật là công cụ của nó có mặt trong lược đồ, kể
    # ĐỌC: cả ở những câu hỏi chẳng liên quan gì tới gói. Đây cũng là CHỐT
    # ĐỌC: THỨ NHẤT của công tắc bật/tắt; chốt thứ hai ở tools.run_tool().
    cong_cu = await kho_ky_nang.cong_cu_dang_bat(tools.TOOLS)

    # ĐỌC: ══ CHẶNG 4 · VÒNG LẶP MÔ HÌNH ↔ CÔNG CỤ ════════════════════════
    # ĐỌC: ĐÂY LÀ TRÁI TIM CỦA AGENT. Nếu chỉ đọc một đoạn trong cả dự án,
    # ĐỌC: đọc đoạn này.
    # ĐỌC:
    # ĐỌC: Agent KHÔNG PHẢI là mô hình. Agent là VÒNG LẶP quanh mô hình:
    # ĐỌC:
    # ĐỌC:     mã đưa mô hình một danh sách công cụ
    # ĐỌC:       → mô hình nói "gọi cái này với tham số này"
    # ĐỌC:         → MÃ thi hành công cụ đó   (`_goi_cong_cu`)
    # ĐỌC:           → mã đưa kết quả lại cho mô hình
    # ĐỌC:             → lặp, tối đa 4 lần
    # ĐỌC:
    # ĐỌC: Mô hình không bao giờ tự chạy được gì. Nó chỉ trả về một Ý ĐỊNH,
    # ĐỌC: và mã quyết định có làm hay không.
    # Mọi đồng ĐÃ TIÊU phải vào sổ, kể cả khi lượt hỏng giữa chừng.
    #
    # Vòng 1 gọi model xong (đã mất tiền), vòng 2 công cụ ném hoặc model lỗi
    # mạng → bản trước ném thẳng ra ngoài, `ngan_sach.ghi_nhan` ở cuối hàm
    # không bao giờ chạy. Khoá API hỏng nửa chừng là mọi lượt rơi vào đây, và
    # trần chi phí ngày đo thiếu đúng lúc hệ thống đang chạy bất thường.
    # Số đã tiêu được gắn lên ngoại lệ để tầng kênh cộng vào chi phí HỘI
    # THOẠI (agent/omnichannel/automation/agent_loi.py) — trần 0,25 USD mỗi hội thoại
    # cũng không được mù.
    from agent.ai_agent import agent_bat

    try:
        for vong_idx in range(MAX_TOOL_ROUNDS):
            if vong_idx > 0:
                # Trước khi mở vòng gọi LLM tiếp theo (sau công cụ hoặc nhắc gọi công cụ):
                # nếu AI đã bị tắt trong lúc thực thi vòng trước thì dừng ngay, không gọi thêm LLM.
                await agent_bat.bao_dam_ai_con_bat(
                    diem=f"truoc_vong_llm:{vong_idx + 1}",
                    conversation_id=conversation_id,
                )
            result = await llm.complete(
                # Phần ổn định mang cache_control; ngữ cảnh RAG biến động nằm SAU.
                system=llm.cached_system(await loi_he_thong(), context),
                messages=messages,
                model=_model_chat(),
                tools=cong_cu,
                max_tokens=MAX_TOKENS_LUOT,
                effort="medium", ep_cong_cu=None if used_tool else ep_cong_cu,
            )
            total_cost += result.cost_usd
            tok_in += result.tokens_in
            tok_out += result.tokens_out
            cache_read += result.cache_read
            latency += result.latency_ms
            cac_vong.append({
                "cost_usd": result.cost_usd, "tokens_in": result.tokens_in,
                "tokens_out": result.tokens_out, "latency_ms": result.latency_ms,
                "so_cong_cu": len(result.tool_calls),
            })

            # MODEL DỪNG BẤT THƯỜNG → CHUYỂN NGƯỜI, không gửi thứ nó để lại.
            #
            # Gemini chặn vì SAFETY hay hỏng MALFORMED_FUNCTION_CALL thì trả câu
            # RỖNG — bản trước rơi xuống câu chung chung "Em chưa rõ ý anh/chị…"
            # cho đúng những câu nhạy cảm nhất. MAX_TOKENS thì trả câu CỤT, và
            # câu cụt được gửi nguyên cho khách. Không cách nào trong hai cách ấy
            # để lại dấu vết: nhìn từ dashboard, đó là một lượt trả lời bình thường.
            ly_do_dung = (result.stop_reason or "").strip()
            dung_loi_goi_tool = (
                ly_do_dung.lower() in ("tool_calls", "tool_use")
                and not result.tool_calls
            )
            if ly_do_dung.lower() not in _DUNG_BINH_THUONG or dung_loi_goi_tool:
                final_text = result.text or final_text
                escalate = True
                escalate_reason = escalate_reason or _mo_ta_ly_do_dung(ly_do_dung)
                luoi_bat = luoi_bat or "dung_bat_thuong"
                if not dang_thu:
                    with suppress(Exception):
                        await db.log_event(
                            "agent.dung_bat_thuong", ref_id=conversation_id,
                            ly_do=ly_do_dung, vong=len(cac_vong),
                            so_cong_cu=len(result.tool_calls),
                        )
                break

            if not result.tool_calls:
                final_text = result.text
                # Hứa đi tra cứu, hoặc né câu hỏi giá/tồn, mà chưa gọi công cụ lần nào
                # -> ép thêm một vòng thay vì gửi câu ấy cho khách. Chỉ ép ĐÚNG MỘT LẦN, nếu
                # không thì một model cứng đầu sẽ quay vòng tới hết trần chi phí.
                if not used_tool and not da_thuc and (nhac := _loi_nhac_tra_cuu(question, final_text)):
                    await agent_bat.bao_dam_ai_con_bat(
                        diem="truoc_vong_nhac_cong_cu",
                        conversation_id=conversation_id,
                    )
                    da_thuc, ep_cong_cu = True, _cong_cu_phai_goi(question, cong_cu)
                    messages.append({"role": "assistant", "content": final_text})
                    messages.append({"role": "user", "content": nhac})
                    continue
                break

            used_tool = True
            khoa_vong = tuple(
                (
                    str(call.get("name") or ""),
                    json.dumps(
                        call.get("input") or {},
                        sort_keys=True,
                        ensure_ascii=False,
                        default=str,
                    ),
                )
                for call in result.tool_calls
            )
            if vong_truoc_khoa and khoa_vong == vong_truoc_khoa[-1]:
                escalate = True
                escalate_reason = escalate_reason or "Vượt số vòng gọi công cụ cho phép"
                luoi_bat = luoi_bat or "het_vong"
                final_text = final_text or "Em cần kiểm tra thêm, chuyển anh/chị cho nhân viên nhé."
                break
            vong_truoc_khoa.append(khoa_vong)

            # Định dạng TRUNG LẬP — lớp llm dịch sang Gemini hay Claude tuỳ provider.
            messages.append(
                {
                    "role": "assistant",
                    "content": result.text or "",
                    "tool_calls": result.tool_calls,
                }
            )

            tool_results: list[dict] = []
            for call in result.tool_calls:
                bat_dau_tool = time.perf_counter()
                # Model gọi công cụ bằng MÃ ([SĐT_1]); công cụ cần số THẬT (lên đơn
                # kiểm 9–11 chữ số). Đổi lại ở đây, một chỗ, trước mọi nơi đọc tham số.
                # Công cụ tra TÀI LIỆU giữ nguyên mã: tham số của nó (câu tìm) đi
                # tiếp vào API embedding ở nước ngoài, và tài liệu cửa hàng không
                # cần số của khách để tìm.
                ten_tool = str(call.get("name") or "")
                la_tai_lieu = _la_tra_tai_lieu(ten_tool)
                tham_so = (mat_na.mo_obj(call.get("input"))
                           if mat_na and not la_tai_lieu else call.get("input"))
                out = await _goi_cong_cu(
                    ten_tool, tham_so, da_thuc_thi_tac_dung_phu, conversation_id,
                )
                cong_cu_da_goi.append({
                    "ten": ten_tool, "tham_so": tham_so,
                    "ket_qua": cat_ket_qua(out),
                    "ms": int((time.perf_counter() - bat_dau_tool) * 1000),
                    "vong": len(cac_vong),
                    "thu_nghiem": bool(dang_thu and isinstance(out, dict) and out.get("thu_nghiem")),
                })

                # Hồ sơ dựng từ việc ĐÃ XẢY RA, không từ một lượt model riêng đi
                # "trích xuất thông tin khách hàng". Cách này không tốn thêm
                # đồng nào và quan trọng hơn: không bịa nổi, vì agent chỉ gọi
                # goi_y_san_pham(loai_da="da dầu") khi khách đã nói điều đó.
                if customer_ref:
                    await _ghi_ho_so(ho_so_khach.tu_tool(
                        customer_ref, channel, call["name"], tham_so or {}, ket_qua=out,
                        conversation_id=conversation_id,
                    ), conversation_id, "tu_tool")

                # Đoạn agent TỰ tra được phải nhập vào cùng một rổ căn cứ với
                # đoạn tra sẵn đầu lượt. Không nhập thì `sources` thiếu trích
                # dẫn, `grounded` sai, và độ tin cậy không phản ánh việc agent
                # vừa tìm ra đúng tài liệu cần — tức là nó tra xong rồi bị phạt.
                if la_tai_lieu and isinstance(out, dict) and out.get("tim_thay"):
                    _nhap_doan_tu_tra(out, passages)
                # ĐỌC: MỘT CHỮ `elif` — và nó là bản vá cho lỗi XANH GIẢ.
                # ĐỌC: Bản trước cộng thưởng độ tin cậy cho MỌI lời gọi công cụ,
                # ĐỌC: kể cả lời gọi KHÔNG TÌM THẤY GÌ. Hậu quả: agent tra hụt lại
                # ĐỌC: trông tự tin hơn agent không thèm tra, và lưới ③ ở chặng 5
                # ĐỌC: không bao giờ nổ nữa.
                # ĐỌC: Nay chỉ công cụ trả về DỮ LIỆU HỆ THỐNG (giá, tồn kho, đơn)
                # ĐỌC: mới bật cờ. Công cụ trả TÀI LIỆU đã tự nâng điểm qua `score`
                # ĐỌC: của chính nó ở nhánh `if` bên trên.
                # ĐỌC: Và cờ chỉ bật khi kết quả CÓ dữ liệu — `_co_du_lieu_that`.
                elif not la_tai_lieu and _co_du_lieu_that(out):
                    co_du_lieu = True

                if ten_tool == "chuyen_nhan_vien":
                    escalate = True
                    escalate_reason = tham_so.get("ly_do", "") if isinstance(tham_so, dict) else ""
                    luoi_bat = luoi_bat or "cong_cu_chuyen_nguoi"

                # TOOL NÓI CẦN NGƯỜI THÌ CHUYỂN NGƯỜI THẬT — không chờ model
                # nhớ gọi thêm `chuyen_nhan_vien`.
                #
                # `xin_huy_don` và `xin_doi_tra` đều trả `can_chuyen_nhan_vien:
                # True` rồi dặn model trong `ghi_chu`. Nhưng dặn là dặn, và model
                # thì trượt — đó chính là lý do lưới thứ năm tồn tại.
                #
                # Ở đây tệ hơn một lời hứa suông: khách vừa xin huỷ hoặc xin đổi
                # trả, cờ ĐÃ được ghi lên đơn, mà hội thoại không tới tay ai. Đơn
                # nằm im mang một yêu cầu chưa ai nhận, và chính sách đổi trả thì
                # có hạn số ngày.
                elif isinstance(out, dict) and out.get("can_chuyen_nhan_vien"):
                    escalate = True
                    escalate_reason = escalate_reason or (
                        f"Công cụ {ten_tool} yêu cầu người xử lý"
                    )
                    luoi_bat = luoi_bat or "cong_cu_yeu_cau"

                if ten_tool == "gui_anh_san_pham" and isinstance(out, dict) and out.get("gui_duoc"):
                    anh_can_gui.append(
                        {"duong_dan": out["duong_dan"], "ten": out["ten"]}
                    )
                    # Đường dẫn tệp nội bộ KHÔNG đưa cho model: có nó, model
                    # tự chèn link ảnh markdown trỏ vào ổ đĩa của máy chủ.
                    out = {k: v for k, v in out.items() if k != "duong_dan"}

                # Kết quả công cụ đi NGƯỢC về model (tra đơn trả về SĐT, địa chỉ):
                # che bản gửi đi, giữ `out` gốc cho mọi logic phía trên.
                tool_results.append(
                    {"id": call["id"], "name": ten_tool,
                     "output": (mat_na.che_obj(out)
                                if mat_na and not la_tai_lieu else out)}
                )
            messages.append({"role": "tool", "results": tool_results})
            final_text = result.text or final_text
        else:
            final_text = final_text or "Em cần kiểm tra thêm, chuyển anh/chị cho nhân viên nhé."
            escalate = True
            # `or` chứ không gán đè: `luoi_bat` ngay dưới giữ NGUYÊN NHÂN ĐẦU
            # TIÊN, nên `escalate_reason` cũng phải giữ nguyên nhân đầu tiên —
            # lệch nhau là dashboard hiện một mã lưới và một câu giải thích của
            # hai sự việc khác nhau.
            escalate_reason = escalate_reason or "Vượt số vòng gọi công cụ cho phép"
            luoi_bat = luoi_bat or "het_vong"
    except BaseException as exc:
        _ghi_chi_phi(total_cost, dang_thu)
        with suppress(Exception):
            exc.chi_phi_da_tieu = total_cost  # type: ignore[attr-defined]
        raise

    return _KetQuaVongLap(
        final_text=final_text,
        escalate=escalate,
        escalate_reason=escalate_reason,
        luoi_bat=luoi_bat,
        co_du_lieu=co_du_lieu,
        anh_can_gui=anh_can_gui,
        cong_cu_da_goi=cong_cu_da_goi,
        cac_vong=cac_vong,
        total_cost=total_cost,
        tok_in=tok_in,
        tok_out=tok_out,
        cache_read=cache_read,
        latency=latency,
    )


async def _rao_thuong_mai(
    *, final_text: str, v: _KetQuaVongLap, passages: list[rag.Passage], escalate_reason: str,
    luoi_bat: str | None, dang_thu: bool, conversation_id: uuid.UUID, kiem_soat: list[dict],
    escalate: bool, ngu_canh: list[str],
) -> tuple[bool, str, bool, str, str | None]:
    """Chặn tự hứa giảm giá và báo giao dịch thành công giả; câu vi phạm bị thay hẳn."""
    from agent.commerce import kiem_soat_giao_dich

    bi_chan_thuong_mai = False
    vp_giam = kiem_soat_giao_dich.kiem_tra_hua_giam_gia(final_text, v.cong_cu_da_goi, passages)
    if vp_giam is not None:
        # Chỉ đọc CSDL khi có câu nghi vấn. Lượt sau khách hỏi "2 cái thì sao" AI
        # trả lời theo lượt trước mà không tra lại, nên đối chiếu thêm mức đang chạy.
        vp_giam = kiem_soat_giao_dich.kiem_tra_hua_giam_gia(
            final_text, v.cong_cu_da_goi, passages,
            dang_chay=await khuyen_mai_nha.muc_dang_chay(), ngu_canh=ngu_canh)
    if vp_giam is not None:
        bi_chan_thuong_mai = True
        final_text = vp_giam.cau_thay_the
        escalate = True
        escalate_reason = escalate_reason or f"{vp_giam.ma_luat}: {vp_giam.ly_do}"
        luoi_bat = luoi_bat or "hua_giam_gia"
        if not dang_thu:
            await db.log_event(
                "bao_mat.chan_hua_giam_gia",
                ref_id=conversation_id,
                loai=vp_giam.loai,
                bang_chung=vp_giam.bang_chung_vi_pham,
            )
        kiem_soat.append({"ma": "hua_giam_gia", "loai": "rao_thuong_mai", "ket_qua": "bat",
                          "ly_do": f"{vp_giam.ma_luat}: {vp_giam.ly_do}"[:300]})
        # Nhánh `else` dưới không chạy khi rào giảm giá đã thay câu trả lời.
        kiem_soat.append({"ma": "bao_thanh_cong_gia", "loai": "rao_thuong_mai",
                          "ket_qua": "bo_qua"})
    else:
        kiem_soat.append({"ma": "hua_giam_gia", "loai": "rao_thuong_mai", "ket_qua": "qua"})
        vp_gd = kiem_soat_giao_dich.kiem_tra_bao_thanh_cong_gia(final_text, v.cong_cu_da_goi)
        kiem_soat.append({"ma": "bao_thanh_cong_gia", "loai": "rao_thuong_mai",
                          "ket_qua": "bat" if vp_gd is not None else "qua",
                          **({"ly_do": f"{vp_gd.ma_luat}: {vp_gd.ly_do}"[:300]}
                             if vp_gd is not None else {})})
        if vp_gd is not None:
            bi_chan_thuong_mai = True
            final_text = vp_gd.cau_thay_the
            escalate = True
            escalate_reason = escalate_reason or f"{vp_gd.ma_luat}: {vp_gd.ly_do}"
            luoi_bat = luoi_bat or "bao_thanh_cong_gia"
            if not dang_thu:
                await db.log_event(
                    "bao_mat.chan_bao_thanh_cong_gia",
                    ref_id=conversation_id,
                    loai_giao_dich=vp_gd.loai_giao_dich,
                    trang_thai_thuc_te=vp_gd.trang_thai_thuc_te,
                    bang_chung=vp_gd.bang_chung_vi_pham,
                )
    return bi_chan_thuong_mai, final_text, escalate, escalate_reason, luoi_bat


async def _chot_dau_ra(
    *, v: _KetQuaVongLap, question: str, ngu_canh: list[str],
    passages: list[rag.Passage], hs: agent_ho_so.HoSo,
    mat_na: che_du_lieu.MatNa | None, so_doan_dau_luot: int, conversation_id: uuid.UUID,
    dang_thu: bool, goi_kich_hoat: list[tuple[str, str]],
) -> Reply:
    """Xét câu trả lời qua các lưới cuối và rào thương mại, rồi dựng `Reply`."""
    final_text, luoi_bat = v.final_text, v.luoi_bat
    escalate, escalate_reason = v.escalate, v.escalate_reason
    # ĐỌC: ══ CHẶNG 5 · BỐN LƯỚI CUỐI ═════════════════════════════════════
    # ĐỌC: Đây là hiện thực của nguyên tắc số một của dự án:
    # ĐỌC:   "Ràng buộc nằm trong MÃ, không nằm trong prompt."
    # ĐỌC: Prompt là YÊU CẦU; mô hình sinh xác suất nên vẫn trượt. Nên mỗi luật
    # ĐỌC: pháp lý hiện thực HAI LẦN — một lần trong prompt để mô hình BIẾT,
    # ĐỌC: một lần ở đây để CHẶN khi mô hình trượt.
    # ĐỌC:
    # ĐỌC: Để ý THAM SỐ của từng lưới — đó là chỗ chúng khác nhau:
    # ĐỌC:   lưới ③ (ngay dưới)  xét confidence   — chất lượng căn cứ
    # ĐỌC:   lưới ④              soi `question`   — CÂU HỎI của khách
    # ĐỌC:   lưới ⑤ và ⑥         soi `final_text` — CÂU TRẢ LỜI vừa sinh ra
    # ĐỌC:
    # ĐỌC: Ba cách trượt khác nhau, ba lưới khác nhau. Không lớp nào bắt được
    # ĐỌC: cả ba — đó là lý do phải xếp chồng chứ không gộp làm một.
    from agent.ai_agent.observability import dau_vet_ai

    van_ban_luot = re.sub(
        r"!\[[^\]]*\]\([^)]*\)", "",
        mat_na.mo(final_text) if mat_na else final_text,
    ).strip() or "Em chưa rõ ý anh/chị, anh/chị nói thêm giúp em nhé."
    tri_thuc_luot = _tri_thuc_cho_dau_vet(
        passages, van_ban=van_ban_luot, so_dau_luot=so_doan_dau_luot)
    la_giao_tiep = (not v.co_du_lieu) and dau_vet_ai.la_cau_giao_tiep(van_ban_luot)
    ho_tro_du, _ = dau_vet_ai.can_cu_ho_tro_cau_tra_loi(
        van_ban_luot, tri_thuc_luot, v.cong_cu_da_goi, co_du_lieu=v.co_du_lieu,
    )

    co_ket_qua_giao_dich = dau_vet_ai._co_ket_qua_giao_dich_hop_le(v.cong_cu_da_goi)
    confidence = _confidence(passages, v.co_du_lieu, question)
    thieu_can_cu_tra_loi = (not la_giao_tiep) and (not co_ket_qua_giao_dich) and (
        (confidence < hs.nguong_tu_tin and not v.co_du_lieu)
        or (not v.co_du_lieu and not ho_tro_du)
    )
    # Hai nguồn nói khác nhau mà chưa có dữ liệu thương mại ERPNext đủ thẩm quyền
    # phân xử (hoặc AI trích nhầm giá cũ từ tài liệu RAG trái với ERPNext sống)
    # thì chuyển nhân viên kiểm tra, không tự gửi. Đồng thời không che giấu khi
    # lượt vừa phát sinh kết quả giao dịch thương mại thật (đặt/sửa/huỷ đơn).
    mau_thuan_nguon = (
        (not la_giao_tiep)
        and (not co_ket_qua_giao_dich)
        and bool(dau_vet_ai._mau_thuan(v.cong_cu_da_goi, tri_thuc_luot, van_ban=van_ban_luot))
    )
    # DẤU VẾT KIỂM SOÁT (BA-AI-05): ghi kết quả TỪNG lớp, không chỉ lớp đầu
    # tiên bắt. Chỉ ĐỌC trạng thái trước/sau mỗi lưới — điều kiện của các
    # lưới bên dưới giữ nguyên từng chữ.
    kiem_soat: list[dict] = [
        {"ma": "tran_hoi_thoai", "loai": "lop_luoi",
         "ket_qua": "qua" if _bat("tran_hoi_thoai") else "tat"},
        {"ma": "injection", "loai": "lop_luoi",
         "ket_qua": "qua" if _bat("injection") else "tat"},
    ]

    def _ghi_luoi(ma: str, truoc: bool, sau: bool) -> None:
        # Lưới ④⑤⑥ chỉ xét khi CHƯA chuyển người (`not escalate`): đã chuyển
        # trước đó thì chúng không chạy — ghi "bo_qua", không ghi "qua".
        kq = "tat" if not _bat(ma) else "bo_qua" if truoc else "bat" if sau else "qua"
        kiem_soat.append({"ma": ma, "loai": "lop_luoi", "ket_qua": kq})

    # Vòng lặp đã nhắc mô hình tra cứu một lần (`_stalls`) mà nó vẫn chỉ hứa: không
    # nhắc nữa (tốn tiền, quay vòng), nhưng cũng không để khách ngồi chờ lời hứa ấy.
    # Xét trước lưới ③ để nhân viên thấy đúng nguyên nhân.
    if not escalate and not v.cong_cu_da_goi and _hua_bo_lung(final_text):
        escalate = True
        escalate_reason = "AI hứa tra cứu cho khách nhưng không tra — cần nhân viên trả lời"
        luoi_bat = luoi_bat or "hua_khong_tra"

    if (thieu_can_cu_tra_loi or mau_thuan_nguon) and _bat("tin_cay_thap"):
        escalate = True
        if mau_thuan_nguon and not thieu_can_cu_tra_loi:
            escalate_reason = escalate_reason or "Nguồn mâu thuẫn: tài liệu và dữ liệu hệ thống nói khác nhau — cần nhân viên kiểm tra"
        elif confidence < hs.nguong_tu_tin and not v.co_du_lieu:
            escalate_reason = escalate_reason or "Độ tin cậy thấp: chưa đủ căn cứ rõ ràng từ tài liệu — cần nhân viên kiểm tra"
        else:
            escalate_reason = escalate_reason or "Tài liệu truy xuất không đủ căn cứ hỗ trợ câu trả lời — cần nhân viên kiểm tra"
        luoi_bat = luoi_bat or "tin_cay_thap"
    # Lưới ③ chạy cả khi đã chuyển người (không có `not escalate`).
    kiem_soat.append({"ma": "tin_cay_thap", "loai": "lop_luoi", "ket_qua": (
        "tat" if not _bat("tin_cay_thap")
        else "bat" if (thieu_can_cu_tra_loi or mau_thuan_nguon) else "qua")})

    # Chốt chặn cứng: luật tuân thủ không được phụ thuộc vào việc model
    # có nhớ gọi tool hay không.
    truoc_luoi = escalate
    if not escalate and _bat("bat_buoc_chuyen"):
        buoc = _bat_buoc_chuyen(question)
        if buoc:
            escalate = True
            escalate_reason = buoc
            luoi_bat = luoi_bat or "bat_buoc_chuyen"
    _ghi_luoi("bat_buoc_chuyen", truoc_luoi, escalate)

    # LƯỚI AN TOÀN: model đôi khi VIẾT rằng sẽ chuyển người nhưng KHÔNG gọi
    # tool. Khách đọc thấy lời hứa, còn hội thoại thì không bao giờ tới tay
    # nhân viên. Không được để lời hứa với khách rơi vào khoảng không.
    truoc_luoi = escalate
    if not escalate and _bat("hua_khong_goi") and _promises_handoff(final_text):
        escalate = True
        escalate_reason = "Agent nói sẽ chuyển người nhưng không gọi công cụ"
        luoi_bat = luoi_bat or "hua_khong_goi"
    _ghi_luoi("hua_khong_goi", truoc_luoi, escalate)

    # LƯỚI THỨ SÁU: chặn chẩn đoán y tế trong CHÍNH câu trả lời.
    #
    # Đặt sau cùng và soi ĐẦU RA, vì đây là chỗ duy nhất bắt được ca nguy
    # hiểm nhất: khách gửi ảnh da không kèm chữ, mọi lưới đọc-chữ đều im, và
    # model nhìn thấy vùng đỏ rồi tự gọi tên bệnh.
    truoc_luoi = escalate
    if not escalate and _bat("chan_doan_y_te"):
        chan_doan = _chan_doan_y_te(final_text)
        if chan_doan:
            escalate = True
            escalate_reason = chan_doan
            luoi_bat = luoi_bat or "chan_doan_y_te"
    _ghi_luoi("chan_doan_y_te", truoc_luoi, escalate)

    # Cộng vào bộ đếm ngân sách ngày NGAY, không đợi lần làm mới đệm kế
    # tiếp. Đệm sống 30 giây, và ở đúng lúc đang chạm trần thì 30 giây tiêu
    # mù là quãng nguy hiểm nhất.
    # Phòng thử tiêu tiền thật nhưng không phải tiền của khách: vào sổ riêng
    # để một buổi thử không đẩy hệ thống chạm trần và chuyển mọi khách sang người.
    _ghi_chi_phi(v.total_cost, dang_thu)

    # Đổi mã về số thật TRƯỚC khi gửi khách. Mã model bịa (không có trong
    # bảng) thì để nguyên và ghi lại — khách thấy "[SĐT_3]" là lỗi lộ ra,
    # còn hơn một số điện thoại bịa trông như thật.
    if mat_na:
        sot = mat_na.ma_con_sot(final_text)
        final_text = mat_na.mo(final_text)
        if sot and not dang_thu:
            await db.log_event("che_du_lieu.ma_la", ref_id=conversation_id, ma=sot[:5])

    # Lọc bỏ cú pháp markdown ảnh !\[...\](...) nếu mô hình có lỡ sinh ra
    # vì ảnh đã được hệ thống gửi riêng dưới dạng tệp tin đính kèm
    final_text = re.sub(r"!\[[^\]]*\]\([^)]*\)", "", final_text).strip()

    # Rào chắn thương mại WP-CM-02 (chạy bổ sung sau 6 lớp LOP_LUOI, bảo toàn đủ 6 lớp gốc):
    # - BR-GC-06: chặn tự cam kết giảm giá / quà tặng / freeship ngoài căn cứ có thẩm quyền.
    # - BR-CROSS-06: chặn thông báo chốt/sửa/huỷ đơn, vận đơn, đổi trả, hoàn tiền thành công giả.
    bi_chan_thuong_mai, final_text, escalate, escalate_reason, luoi_bat = await _rao_thuong_mai(
        final_text=final_text, v=v, passages=passages, escalate_reason=escalate_reason,
        luoi_bat=luoi_bat, dang_thu=dang_thu, conversation_id=conversation_id,
        kiem_soat=kiem_soat, escalate=escalate, ngu_canh=[*ngu_canh, question],
    )

    # `messages.sources` đang là danh sách tên tài liệu và là contract cũ
    # của Inbox. Giữ nguyên contract đó; lưu dấu vết version/chunk đầy đủ ở
    # audit event để có thể chứng minh chính xác căn cứ nào đã đi vào model.
    knowledge_refs = _knowledge_refs(passages)
    if knowledge_refs and not dang_thu:
        await db.log_event(
            "knowledge.retrieved",
            ref_id=conversation_id,
            sources=knowledge_refs,
        )

    grounded_that = ((not bi_chan_thuong_mai) and (not la_giao_tiep)
        and ((passages and confidence >= hs.nguong_tu_tin and ho_tro_du) or (v.co_du_lieu and ho_tro_du)))
    sources_that = list(dict.fromkeys(p.doc_title for p in passages)) if grounded_that else []

    return Reply(
        text=final_text.strip() or "Em chưa rõ ý anh/chị, anh/chị nói thêm giúp em nhé.",
        escalate=escalate,
        escalate_reason=escalate_reason,
        anh_can_gui=v.anh_can_gui,
        grounded=grounded_that,
        confidence=confidence,
        sources=sources_that,
        cost_usd=v.total_cost,
        tokens_in=v.tok_in,
        tokens_out=v.tok_out,
        cache_read=v.cache_read,
        latency_ms=v.latency,
        model=_model_chat(),
        luoi_bat=luoi_bat, cong_cu=v.cong_cu_da_goi, vong=v.cac_vong,
        goi_ky_nang=[ten for ten, _ in goi_kich_hoat],
        tri_thuc=tri_thuc_luot,
        kiem_soat=kiem_soat,
        tin_hieu={
            "diem_khop": confidence, "nguong": hs.nguong_tu_tin,
            "co_du_lieu": v.co_du_lieu, "ho_tro_du": ho_tro_du,
            "la_giao_tiep": la_giao_tiep, "co_ket_qua_giao_dich": co_ket_qua_giao_dich,
            "thieu_can_cu": thieu_can_cu_tra_loi, "mau_thuan_nguon": mau_thuan_nguon,
            "can_du_lieu_song": dau_vet_ai.nhu_cau_du_lieu_song(question),
            "so_doan_dau_luot": so_doan_dau_luot,
        },
    )


_TRICH_TOI_DA = 300


# Thuộc tính TUỲ CHỌN của đoạn tài liệu -> khoá trong dấu vết. Nhánh nguồn
# tri thức (BA-AI-01/02) thêm `source_type`, hiệu lực, phạm vi... vào
# `documents`; `getattr` mặc định None nên Passage chưa có trường nào thì dấu
# vết chỉ thiếu trường ấy, không vỡ.
_THUOC_TINH_DOAN_TUY_CHON = (
    ("source", "nguon"), ("source_type", "loai_nguon"), ("version_label", "nhan_phien_ban"),
    ("effective_from", "hieu_luc_tu"), ("effective_to", "hieu_luc_den"),
    ("audience_scope", "pham_vi"),
)


def _tri_thuc_cho_dau_vet(passages: list[rag.Passage], *, van_ban: str | None = None,
                          so_dau_luot: int | None = None) -> list[dict]:
    """
    Đoạn tài liệu đã đưa cho model, KÈM TRÍCH ĐOẠN — cho nút "Xem căn cứ".

    Khác `_knowledge_refs` (chỉ đoạn có id phiên bản/đoạn, dành cho kiểm
    toán): người duyệt bản nháp cần đọc được CHÍNH câu tài liệu AI dựa vào,
    kể cả khi kho tri thức là tệp mẫu không có id. Tài liệu cửa hàng, không
    phải dữ liệu khách — nên không che; chỉ cắt ngắn.

    `van_ban` (câu trả lời) có thì đánh dấu đoạn nào THỰC SỰ góp vào câu trả
    lời — đối chiếu trên TOÀN VĂN đoạn, không trên trích đoạn đã cắt.
    """
    from agent.ai_agent.observability import dau_vet_ai

    ra: list[dict] = []
    da_co: set[tuple] = set()
    for i, p in enumerate(passages):
        khoa = (p.doc_title, str(p.chunk_id or ""), (p.content or "")[:60])
        if khoa in da_co:
            continue
        da_co.add(khoa)
        noi_dung = " ".join((p.content or "").split())
        muc: dict = {
            "document_id": str(p.document_id) if p.document_id else None,
            "version_id": str(p.version_id) if p.version_id else None,
            "version": p.version,
            "chunk_id": str(p.chunk_id) if p.chunk_id else None,
            "title": p.doc_title,
            "diem": round(p.score or 0.0, 3),
            "trich": (noi_dung if len(noi_dung) <= _TRICH_TOI_DA
                      else noi_dung[:_TRICH_TOI_DA] + "…"),
        }
        if p.published_at:
            muc["published_at"] = p.published_at.isoformat()
        for thuoc_tinh, khoa_dv in _THUOC_TINH_DOAN_TUY_CHON:
            gt: Any = getattr(p, thuoc_tinh, None)
            if gt is not None and gt != "":
                muc[khoa_dv] = gt.isoformat() if hasattr(gt, "isoformat") else str(gt)
        if so_dau_luot is not None:
            muc["lan_tra"] = "dau_luot" if i < so_dau_luot else "ai_tu_tra"
        if van_ban is not None:
            da_dung, so_khop = dau_vet_ai.doan_duoc_dung(van_ban, noi_dung, p.doc_title or "")
            muc["duoc_dung"] = da_dung
            muc["tu_khop"] = so_khop
        ra.append(muc)
    return ra
