"""
Luật chữ của câu báo "đang nói với AI" và của lời khách đòi gặp người.

Chỉ xử lý chuỗi, không chạm CSDL hay cấu hình. Nhờ vậy `cau_hinh_dong` kiểm
được câu quản trị viên vừa soạn mà không phải nhập cả luồng gửi tin
(`thong_bao_ai`), vốn lại đọc câu ấy từ `cau_hinh_dong`.
"""
from __future__ import annotations

import re
import unicodedata


# So khớp trên chữ đã bỏ dấu, chữ thường. Cụm NHIỀU từ: "người" trần hay
# "nhân viên" trần quá phổ biến ("nhân viên giao hàng chưa tới").
#
# MỌI cụm phải có ĐỘNG TỪ Ý ĐỊNH (gặp, nói chuyện với, chuyển, gọi). Cụm trần
# như "người thật", "nhân viên thật", "không phải bot" khớp nhầm sau khi bỏ
# dấu: "có ảnh feedback người thật không", "nhân viên thật nhiệt tình",
# "không phải bột đúng không" (bột → bot) — mỗi câu là một khách bị đẩy sang
# người vĩnh viễn giữa lúc đang hỏi mua (rà soát 28.10.2026).
CUM_GAP_NGUOI = (
    "gap nhan vien", "gap nguoi", "gap admin", "gap chu shop", "gap quan ly",
    "noi chuyen voi nhan vien", "noi chuyen voi nguoi", "noi chuyen truc tiep voi",
    "chuyen cho nhan vien", "chuyen sang nhan vien", "goi nhan vien",
    "khong muon noi chuyen voi bot", "khong muon chat voi bot",
    # Rà soát 16.11.2026: ba cách nói thật này không khớp cụm nào ở trên —
    # "chuyển nhân viên giúp em" (không có "cho"/"sang"), "gặp nv" (viết
    # tắt), "gặp tư vấn viên". Vẫn giữ đủ động từ ý định: "nv" trần hay "tư
    # vấn viên" trần thì "tư vấn viên bên shop nhiệt tình" bị chuyển nhầm.
    "chuyen nhan vien", "chuyen nv", "chuyen cho nv", "chuyen sang nv",
    "gap nv", "goi nv", "noi chuyen voi nv",
    "gap tu van vien", "chuyen tu van vien", "noi chuyen voi tu van vien",
)


_KHONG_MUON_MAY = re.compile(
    r"(?i:không|ko|k|hông)\s+(?i:muốn|thích)\s+(?i:nói chuyện|chat|nhắn)\s+(?i:với|vs)\s+"
    r"(?:AI|(?i:máy|bot|robot|trợ lý ảo))\b")


def _chuan(s: str) -> str:
    """Bỏ dấu, chữ thường, mọi ký tự không phải chữ/số thành khoảng trắng."""
    s = unicodedata.normalize("NFD", (s or "").lower()).replace("đ", "d")
    s = "".join(c if c.isalnum() else " " for c in s if unicodedata.category(c) != "Mn")
    return " ".join(s.split())


def khach_doi_gap_nguoi(van_ban: str) -> bool:
    # So theo RANH GIỚI TỪ: "gặp người" khớp, "gặp người yêu" cũng khớp (cụm
    # đứng đầu) — chấp nhận được, chuyển người thừa còn hơn giữ khách lại
    # với máy khi họ đã đòi gặp người.
    t = f" {_chuan(van_ban)} "
    if any(f" {c} " in t for c in CUM_GAP_NGUOI):
        return True
    # "nói chuyện với AI / máy / bot" — so trên câu GỐC: bỏ dấu thì "AI" trùng
    # "ai" (= ai đó), nên chỉ nhận AI VIẾT HOA.
    return bool(_KHONG_MUON_MAY.search(van_ban or ""))


DO_DAI_TOI_DA = 600


_NGOAC_KEP = re.compile(r"[\"“”«»]([^\"“”«»]{2,60})[\"“”«»]")


# "AI" phân biệt hoa thường: "ai" thường là đại từ ("ai cũng được") — khớp
# nó là cho qua một câu không hề nói tới trí tuệ nhân tạo.
_NOI_AI = re.compile(r"\bAI\b|(?i:trợ lý ảo|chatbot)")


def kiem_noi_dung(van_ban: str) -> str:
    """Lỗi của một câu thông báo do quản trị viên soạn; chuỗi rỗng = hợp lệ.

    Bốn luật, mỗi luật canh một cách hỏng IM LẶNG:

    1. `{ten}` là chỗ giữ chỗ DUY NHẤT. `{ten_shop}` hay `{` lẻ làm
       `str.format` nổ — trong `gui_neu_chua`, nơi lỗi bị nuốt để không chặn
       câu trả lời, tức là khách không bao giờ được báo và chẳng ai biết.
    2. Phải nói là AI — đó là mục đích của câu (NĐ 356 Điều 10 khoản 3).
    3. Cụm gọi người đặt trong ngoặc kép phải là cụm MÃ nhận ra
       (`khach_doi_gap_nguoi`). Viết `nhắn "gặp người thật"` thì khách làm
       đúng hướng dẫn mà vẫn nói chuyện với máy.
    4. Phải nhắc dữ liệu nhạy cảm (NĐ 356 Điều 6 khoản 4), và không hứa
       "24/7" — ở chế độ Gợi ý ban đêm không ai duyệt.
    """
    s = (van_ban or "").strip()
    if not s:
        return "nội dung trống"
    if len(s) > DO_DAI_TOI_DA:
        return f"dài quá {DO_DAI_TOI_DA} ký tự — khách đọc trên điện thoại"
    try:
        s.format(ten="BLANICA")
    except (KeyError, IndexError, ValueError):
        return "chỉ được dùng {ten} (tên thương hiệu); muốn viết dấu ngoặc nhọn thì gõ {{ }}"
    if not _NOI_AI.search(s):
        return "phải nói rõ khách đang nói chuyện với trợ lý AI (có chữ \"AI\")"
    cum = [c for c in _NGOAC_KEP.findall(s) if khach_doi_gap_nguoi(c)]
    if not cum:
        return ("phải hướng dẫn cách gặp người bằng một cụm trong ngoặc kép mà hệ thống "
                "nhận ra, ví dụ \"gặp nhân viên\" hoặc \"chuyển nhân viên\"")
    if "nhạy cảm" not in s.lower():
        return "phải nhắc ảnh/thông tin về da là dữ liệu nhạy cảm (NĐ 356 Điều 6 khoản 4)"
    if "24/7" in s:
        return "không hứa \"24/7\" — ở chế độ Gợi ý, ban đêm không ai duyệt câu trả lời"
    return ""
