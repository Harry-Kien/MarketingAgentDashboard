"""
Dấu vết AI của MỘT tin nhắn — trả lời được câu "vì sao AI nói câu này?".

Ghi vào `messages.dau_vet_ai` (migration 0053) ở cả hai đường: tin AI tự
gửi và bản nháp chờ duyệt. Dashboard vẽ nó thành nút "Vì sao?" dưới tin.

VÌ SAO CẦN
----------
Phòng thử có dấu vết đầy đủ, khách thật thì không. Khi khách khiếu nại "AI
bảo tôi dùng được khi mang thai", câu hỏi đầu tiên là: hồ sơ agent nào,
ngưỡng bao nhiêu, đã tra tài liệu phiên bản nào, lưới nào im lặng. Trước bản
này không câu nào trả lời được từ dữ liệu — chỉ đoán.

HAI RÀNG BUỘC, CẢ HAI CANH BẰNG TEST
-----------------------------------
1. KHÔNG thêm dữ liệu cá nhân thô. Tham số công cụ trong `Reply.cong_cu` là
   bản đã MỞ che (số điện thoại thật để lên đơn), không phải bản model thấy.
   Ở đây che LẠI bằng một `MatNa` mới — luôn che, bất kể công tắc
   `CHE_DU_LIEU_GUI_MODEL` — rồi ẩn hẳn các trường mang danh tính theo tên
   khoá (họ tên, địa chỉ: `MatNa` cố ý không che địa chỉ vì không có khuôn).
   Dấu vết sống lâu và được đọc bởi nhiều người hơn câu trả lời; nó không
   được là một bản sao thứ hai của hồ sơ khách.
2. KÍCH THƯỚC CÓ TRẦN. `tim_kien_thuc` trả tám đoạn tài liệu, `goi_y_san_pham`
   trả cả danh mục; ghi nguyên vào mỗi tin là mỗi tin vài chục KB nhân với
   mọi tin AI từng gửi. Trần nằm ở `TRAN_BYTE`, và vượt trần thì bỏ dần phần
   ít quan trọng nhất (kết quả công cụ, rồi tham số) chứ không cắt JSON giữa
   chừng — dấu vết hỏng cú pháp là dấu vết không đọc được.

PHIÊN BẢN 2 — BỐN TẦNG (BA-AI-05)
---------------------------------
Bản 1 trả lời được "AI đã đọc tài liệu nào, gọi công cụ nào", nhưng ba câu
người soát hỏi tiếp thì không: dữ liệu ấy đến từ ERPNext sống hay tệp mẫu?
lượt này có LÀM gì thật không (lên đơn, đề xuất, bị chặn)? và lưới nào đã
chạy — không chỉ lưới nào bắt? Điểm "tin cậy" khi ấy chỉ là điểm khớp RAG
cao nhất (hoặc 0,8 cứng khi có dữ liệu công cụ), nên một câu bị lưới chặn
vẫn mang 0,8 — số đọc như "khá chắc" trên đúng câu hệ thống vừa chặn.

Bản 2 giữ MỌI khoá của bản 1 (đọc cũ không vỡ) và thêm bốn tầng:
  (a) `tri_thuc`     — thêm nguồn/loại nguồn/hiệu lực nếu kho có, đoạn nào
                       thực sự được dùng (`duoc_dung`), lần tra nào;
  (b) `du_lieu_song` — công cụ ĐỌC dữ liệu kinh doanh: nguồn, tóm tắt, lỗi;
  (c) `giao_dich`    — thao tác thật: mã, trạng thái, thành công hay không,
                       và quyết định uỷ quyền đã áp;
  (d) `kiem_soat`    — sáu lớp lưới (chạy/bắt/bỏ qua/tắt), rào thương mại,
                       uỷ quyền, chuyển người, kết cục của lượt;
cộng `tin_cay` tính TỪ bốn tầng ấy bằng công thức tất định có giải thích
từng thành phần (`tinh_tin_cay`). Dấu vết cũ đọc qua `doc()`: tầng nào suy
được từ dữ liệu cũ thì suy, điểm tin cậy thì KHÔNG bịa — ghi rõ "chưa tính".
"""
from __future__ import annotations

import json
import re
import unicodedata
from types import SimpleNamespace
from typing import Any

from agent.core import che_du_lieu

PHIEN_BAN = 2
# Công thức điểm tin cậy có phiên bản RIÊNG: đổi trọng số là đổi nghĩa của
# điểm — so điểm hai thời kỳ mà không biết công thức đổi là so táo với cam.
CONG_THUC_TIN_CAY = 1
# 12 KB → 16 KB: bốn tầng mới thêm khoảng 2–3 KB mỗi lượt. Không nâng thì
# `gioi_han` bỏ kết quả công cụ ở cả những lượt bình thường.
TRAN_BYTE = 16_000
_TOI_DA_CONG_CU = 8
_TOI_DA_TRI_THUC = 10
_TOI_DA_TANG = 10
_CAT_CHUOI = 300

# Trường mang DANH TÍNH, ẩn theo tên khoá. Danh sách đóng, không đoán: thêm
# khoá mơ hồ ("ten") là ẩn luôn tên sản phẩm — dấu vết mất đúng thứ cần đọc.
_KHOA_DANH_TINH = frozenset({
    "khach_ten", "khach_sdt", "khach_dia_chi", "khach_email",
    "ten_khach", "ho_ten", "dia_chi", "sdt", "so_dien_thoai", "email",
    "cccd", "nguoi_nhan", "ten_nguoi_nhan",
})
AN = "[đã ẩn]"


def _cat(x: Any, mat_na: che_du_lieu.MatNa) -> Any:
    """Che + ẩn danh tính + cắt ngắn, đệ quy. Nói RÕ chỗ đã cắt."""
    if isinstance(x, str):
        s = mat_na.che(x)
        return s if len(s) <= _CAT_CHUOI else s[:_CAT_CHUOI] + "…"
    if isinstance(x, dict):
        return {str(k): (AN if str(k).lower() in _KHOA_DANH_TINH and v not in (None, "")
                         else _cat(v, mat_na))
                for k, v in list(x.items())[:30]}
    if isinstance(x, (list, tuple)):
        ra = [_cat(v, mat_na) for v in list(x)[:10]]
        if len(x) > 10:
            ra.append(f"… ({len(x) - 10} mục nữa)")
        return ra
    if isinstance(x, (int, float, bool)) or x is None:
        return x
    return _cat(str(x), mat_na)


def _nhan_luoi(ma: str | None) -> tuple[str, bool]:
    """(nhãn cho người đọc, có phải LỚP LƯỚI không). Import muộn: tránh vòng."""
    if not ma:
        return "", False
    from agent.core.agent import LOP_LUOI, MA_CHUYEN_KHAC

    if ma in LOP_LUOI:
        return LOP_LUOI[ma], True
    return MA_CHUYEN_KHAC.get(ma, ma), False


# ══ PHÂN LOẠI CĂN CỨ CỦA MỘT BẢN NHÁP (phiếu việc mục 16) ══════════════
#
# Bốn trạng thái, tính TỪ KẾT QUẢ TRA CỨU THẬT của lượt (đoạn tài liệu lấy
# được, kết quả công cụ) — KHÔNG từ lời tự đánh giá của model, và KHÔNG hiện
# phần trăm: "87%" đọc như xác suất câu trả lời đúng, mà nó chỉ là điểm khớp.
#
#   mau_thuan  hai nguồn nói khác nhau về cùng một thứ — KHÔNG chọn giùm,
#              người trực phải kiểm. Đứng đầu: thấy mâu thuẫn mà vẫn gắn "đủ
#              căn cứ" là xanh giả nguy hiểm nhất.
#   khong_co   không tài liệu, không dữ liệu hệ thống nào — không được khẳng
#              định nghiệp vụ; chỉ gợi ý một câu chờ trung lập, ghi rõ là thế.
#   chua_du    có căn cứ nhưng hở chỗ nào thì nói chỗ ấy.
#   du         còn lại.
#
# Chặn trả lời thiếu căn cứ KHÔNG nằm ở đây: lưới ③ `tin_cay_thap` trong
# agent.py chuyển người khi căn cứ yếu HOẶC nguồn mâu thuẫn chưa phân xử được
# (gọi `_mau_thuan` bên dưới), và tin bị chuyển người không bao giờ tự gửi.
# Đây là NHÃN cho người duyệt — để họ không phải mở "Xem căn cứ" mới biết bản
# nháp đứng trên cái gì.
TRANG_THAI_CAN_CU = {
    "du": "Đủ căn cứ",
    "chua_du": "Căn cứ chưa đầy đủ",
    "khong_co": "Không có căn cứ",
    "mau_thuan": "Nguồn mâu thuẫn",
    "khong_can": "Không yêu cầu căn cứ",
}
CAU_CHO_TRUNG_LAP = (
    "Dạ em đã nhận được câu hỏi của anh/chị. Em kiểm tra lại thông tin chính "
    "xác rồi phản hồi mình ngay ạ."
)
# Công cụ TRA CỨU: tra hụt là căn cứ hở. Công cụ ghi/chuyển người không tính.
_CONG_CU_TRA = frozenset({
    "tim_kien_thuc", "tra_cuu_san_pham", "goi_y_san_pham",
    "tra_cuu_don_hang", "tra_cuu_van_chuyen",
})
_NHAN_CONG_CU = {
    "tim_kien_thuc": "tài liệu cửa hàng", "tra_cuu_san_pham": "sản phẩm",
    "goi_y_san_pham": "gợi ý sản phẩm", "tra_cuu_don_hang": "đơn hàng",
    "tra_cuu_van_chuyen": "vận chuyển",
}
_KHOA_SO_SANH = ("gia", "con_hang", "ton_kho", "trang_thai", "tong_tien")
# BUG-16-03: đơn vị tiền phải kết thúc ranh giới chữ cái `(?![^\W\d_])` để
# không bắt nhầm chữ "đ" ở đầu từ tiếng Việt ("1 đổi 1", "2026 được", "100 điểm"),
# đồng thời nhận đủ các định dạng giá hợp lệ (100đ, 100 đ, 100.000đ, 100.000 VNĐ,
# 100 nghìn đồng...).
_SO_TIEN = re.compile(
    r"(?<![^\W\d_])"
    r"(\d{1,3}(?:[.,]\d{3})+|\d+(?:[.,]\d+)?)"
    r"\s*"
    r"(?:₫|(?:vnđ|vnd|đ|k|(?:nghìn|ngàn|triệu)(?:\s*(?:đồng|vnđ|vnd|đ))?"
    r"|đồng(?!\s+(?:hồ|ý|nghiệp|bộ|thời|loạt|nhất)))(?![^\W\d_]))",
    re.IGNORECASE,
)
_SO_THOI_HAN = re.compile(
    r"\b(\d+)\s*(ngày|tháng|tuần|giờ|năm|%)\b", re.IGNORECASE)
_DON_VI_KHANG_DINH = re.compile(
    r"\b\d+\s*(?:ngày|tháng|tuần|giờ|năm|%|đ|₫|vnđ|vnd|đồng|k|nghìn|ngàn|ml|mg|kg|g|hộp|chai|lọ|cái|chiếc)\b",
    re.IGNORECASE,
)

# Cụm giao tiếp / làm rõ / chào hỏi không phải khẳng định nghiệp vụ.
_CUM_GIAO_TIEP = (
    "em chua ro y",
    "chua ro y",
    "noi them giup",
    "noi ro hon giup",
    "chia se them giup",
    "cho em hoi them",
    "cho em xin them thong tin",
    "cho em xin ma don",
    "cho em xin so dien thoai",
    "anh chi can ho tro gi",
    "anh/chi can ho tro gi",
    "anh chi dang quan tam",
    "ban can ho tro gi",
    "can tim san pham nao",
    "vui long cung cap",
    "xin chao",
    "chao anh",
    "chao chi",
    "chao ban",
    "chao quy khach",
    "em chao",
    "shop chao",
    "cam on",
    "rat vui duoc ho tro",
    "hen gap lai",
    "chuc anh",
    "chuc chi",
    "chuc ban",
    "em da nhan duoc cau hoi",
    "em kiem tra lai thong tin",
)
_TU_NGHIEP_VU_KHANG_DINH = (
    "chinh sach", "bao hanh", "doi tra", "hoan tien", "ton kho",
    "con hang", "het hang", "phi ship", "mien phi", "giao hang",
    "thanh phan", "cong dung", "cach dung", "huong dan su dung",
    "duoc doi", "khong duoc", "ma don", "trang thai don", "tong tien",
    "dang giao", "da giao", "da huy", "gia ban", "khuyen mai",
    "giam gia", "chi nhanh", "dia chi",
)
_TU_CHAO_HOI_DON_THUAN = frozenset({
    "xin", "chao", "hi", "hello", "hey", "alo", "cam", "on", "thanks", "thank",
    "ok", "oke", "okay", "vang", "da", "a", "em", "anh", "chi", "ban", "shop",
    "ad", "admin", "nha", "nhe", "hen", "gap", "lai", "chuc", "ngu", "ngon",
    "buoi", "sang", "trua", "chieu", "toi",
})
_TU_DEM_CAN_CU = frozenset({
    "da", "vang", "a", "nha", "nhe", "em", "anh", "chi", "ban", "shop", "ben",
    "minh", "khach", "hang", "quy", "vui", "long", "giup", "xin", "chao", "cam",
    "on", "duoc", "co", "khong", "chua", "ro", "y", "noi", "them", "bi", "gio",
    "se", "la", "cua", "cho", "voi", "va", "hoac", "thi", "ma", "nhung", "de",
    "trong", "ngoai", "tren", "duoi", "khi", "neu", "theo", "ve", "tu", "den",
    "sau", "truoc", "lai", "nua", "nhieu", "it", "tot", "lam", "rat", "hoi",
    "thong", "tin", "ho", "tro", "van", "kiem", "tra", "nhat", "hien", "tai", "nay", "kia", "ay", "do", "day", "the", "nao", "sao",
    "vi", "nen", "cung", "qua", "moi", "cu", "dang", "phai", "can", "muon", "biet", "xem", "gui", "nhan", "san", "pham",
})


def _fold_vi(chuoi: str) -> str:
    """Bỏ dấu tiếng Việt và chuẩn hoá khoảng trắng để so khớp deterministic."""
    s = unicodedata.normalize("NFD", str(chuoi or "").lower().replace("đ", "d").replace("Đ", "d"))
    s = "".join(ch for ch in s if unicodedata.category(ch) != "Mn")
    return re.sub(r"\s+", " ", s).strip()


def _trich_tu_khoa_nghia(chuoi: str) -> list[str]:
    """Tách các từ nội dung (bỏ từ đệm giao tiếp) theo thứ tự xuất hiện."""
    folded = _fold_vi(chuoi)
    tokens = re.findall(r"[a-z0-9]{2,}", folded)
    return [t for t in tokens if t not in _TU_DEM_CAN_CU]


_TU_MO_DAU_GIAO_TIEP = frozenset({"chao", "hi", "hello", "hey", "cam", "thanks", "thank", "hen", "chuc"})


def la_cau_giao_tiep(van_ban: str) -> bool:
    """
    Trả True khi câu trả lời thuần giao tiếp / chào hỏi / làm rõ ý khách,
    không đưa ra khẳng định nghiệp vụ về giá, đơn hàng, chính sách hay công dụng.
    """
    raw = str(van_ban or "").strip()
    if not raw:
        return False
    if _SO_TIEN.search(raw) or _DON_VI_KHANG_DINH.search(raw):
        return False
    folded = _fold_vi(raw)
    if any(k in folded for k in _TU_NGHIEP_VU_KHANG_DINH):
        return False
    if any(c in folded for c in _CUM_GIAO_TIEP):
        return True
    tokens = re.findall(r"[a-z0-9]+", folded)
    return (
        bool(tokens)
        and len(tokens) <= 10
        and any(t in _TU_MO_DAU_GIAO_TIEP for t in tokens)
        and all(t in _TU_CHAO_HOI_DON_THUAN for t in tokens)
    )


def la_cau_hoi_nghiep_vu(cau_hoi: str) -> bool:
    """
    Trả True khi câu hỏi khách KHÔNG chỉ là chào hỏi/cảm ơn đơn thuần mà là
    câu hỏi sản phẩm, giá, đơn hàng, vận chuyển hoặc chính sách.
    """
    raw = str(cau_hoi or "").strip()
    if not raw:
        return False
    folded = _fold_vi(raw)
    tokens = re.findall(r"[a-z0-9]+", folded)
    if not tokens:
        return False
    if all(t in _TU_CHAO_HOI_DON_THUAN for t in tokens):
        return False
    return True


def can_cu_ho_tro_cau_tra_loi(
    van_ban: str,
    tri_thuc: list[dict],
    cong_cu: list[dict],
    *,
    co_du_lieu: bool = False,
) -> tuple[bool, list[str]]:
    """
    Kiểm tra xem `tri_thuc` / dữ liệu công cụ có THỰC SỰ hỗ trợ nội dung
    trong `van_ban` hay không — tránh gắn `Đủ căn cứ` chỉ vì `bool(passages)`.
    """
    du_lieu_that = co_du_lieu or any(
        c.get("ten") != "tim_kien_thuc" and _co_du_lieu(c.get("ket_qua"))
        for c in cong_cu
    )
    if du_lieu_that:
        return True, []
    if not tri_thuc:
        return False, ["Không có đoạn tài liệu hoặc dữ liệu công cụ nào"]

    kho_tai_lieu = " ".join(
        f"{t.get('title') or ''} {t.get('trich') or t.get('content') or ''}"
        for t in tri_thuc
    )
    kho_folded = _fold_vi(kho_tai_lieu)
    kho_tokens = set(_trich_tu_khoa_nghia(kho_tai_lieu))

    # 1) Kiểm số liệu thời hạn / tỷ lệ (VD: 7 ngày, 30 ngày, 10%) nêu trong câu trả lời
    for so_luong, don_vi in _SO_THOI_HAN.findall(str(van_ban or "")):
        dv_fold = _fold_vi(don_vi)
        if f"{so_luong} {dv_fold}" not in kho_folded and so_luong not in kho_folded:
            return False, [
                f"Số liệu «{so_luong} {don_vi}» trong câu trả lời không có trong tài liệu truy xuất"
            ]

    # 2) So khớp từ nội dung giữa câu trả lời và đoạn tài liệu đã truy xuất
    tu_tra_loi = list(dict.fromkeys(_trich_tu_khoa_nghia(van_ban)))
    if not tu_tra_loi:
        # Câu khẳng định quá chung ("Dạ được ạ", "Dạ có ạ") không tự chứng minh được bằng từ khoá
        return False, ["Câu trả lời ngắn/khẳng định chung chưa thể hiện đối chiếu với tài liệu"]

    khop = [t for t in tu_tra_loi if t in kho_tokens]
    ty_le = len(khop) / len(tu_tra_loi)
    if len(tu_tra_loi) >= 3 and (len(khop) < 2 or ty_le < 0.25):
        return False, ["Nội dung tài liệu truy xuất không liên quan hoặc không đủ hỗ trợ câu trả lời"]
    if len(tu_tra_loi) < 3 and len(khop) < 1:
        return False, ["Nội dung tài liệu truy xuất không hỗ trợ trực tiếp câu trả lời"]
    return True, []


def _so(chuoi: str) -> int:
    return int(re.sub(r"\D", "", chuoi) or 0)


def _co_du_lieu(kq: Any) -> bool:
    from agent.core.agent import _co_du_lieu_that

    return _co_du_lieu_that(kq)


def _la_nguon_erp_tin_cay(kq: dict[str, Any]) -> bool:
    """Dữ liệu thương mại sống từ ERPNext là nguồn sự thật ưu tiên hơn tài liệu RAG cũ (KD-01)."""
    return str(kq.get("nguon_thuong_mai") or kq.get("nguon") or "").strip().lower() == "erpnext"


def _co_ket_qua_giao_dich_hop_le(cong_cu: list[dict]) -> bool:
    """Lượt vừa phát sinh kết quả giao dịch thương mại thật (chốt/đề xuất/tiếp nhận/chưa rõ).

    Khi công cụ giao dịch đã trả kết quả, `BR-CROSS-06` và `BR-GC-06` kiểm soát trung thực
    nội dung thông báo; không để một đoạn RAG cũ ghi giá khác làm gắn nhầm `mau_thuan`
    hoặc che giấu kết quả giao dịch thật của khách.
    """
    from agent.core import kiem_soat_giao_dich

    for c in cong_cu:
        hd = kiem_soat_giao_dich.phan_tich_ket_qua_cong_cu(
            str(c.get("ten") or ""), c.get("ket_qua")
        )
        if hd is not None and hd.trang_thai_ket_qua in (
            "thanh_cong_xac_thuc",
            "cho_phe_duyet",
            "da_tiep_nhan",
            "dang_xu_ly",
            "chua_ro_ket_qua",
        ):
            return True
    return False


def _mau_thuan(cong_cu: list[dict], tri_thuc: list[dict], *, van_ban: str = "") -> list[str]:
    ra: list[str] = []
    # (a) Cùng công cụ, cùng tham số, hai kết quả khác nhau trong MỘT lượt.
    da_thay: dict[str, dict] = {}
    for c in cong_cu:
        kq = c.get("ket_qua")
        if not isinstance(kq, dict) or not _co_du_lieu(kq):
            continue
        khoa = f"{c.get('ten')}|{json.dumps(c.get('tham_so'), sort_keys=True, default=str)}"
        cu = da_thay.get(khoa)
        if cu is not None:
            for k in _KHOA_SO_SANH:
                if k in cu and k in kq and cu[k] != kq[k]:
                    ra.append(f"«{_NHAN_CONG_CU.get(str(c.get('ten')), c.get('ten'))}» trả hai giá "
                              f"trị khác nhau cho «{k}» ({cu[k]} / {kq[k]})")
        da_thay[khoa] = kq
    # (b) Đơn: trạng thái ở tra đơn khác trạng thái ở tra vận chuyển.
    don = {str(c["ket_qua"].get("ma_don")): c["ket_qua"].get("trang_thai")
           for c in cong_cu if c.get("ten") == "tra_cuu_don_hang"
           and isinstance(c.get("ket_qua"), dict) and c["ket_qua"].get("tim_thay")}
    for c in cong_cu:
        kq = c.get("ket_qua")
        if c.get("ten") == "tra_cuu_van_chuyen" and isinstance(kq, dict) and kq.get("tim_thay"):
            tt = don.get(str(kq.get("ma_don")))
            if tt is not None and kq.get("trang_thai_don") not in (None, tt):
                ra.append(f"Đơn {kq.get('ma_don')}: sổ đơn ghi «{tt}», tra vận chuyển "
                          f"ghi «{kq.get('trang_thai_don')}»")
    # (c) Giá danh mục khác giá trong tài liệu nói về CHÍNH sản phẩm ấy.
    # Phân biệt nguồn thương mại ERPNext đáng tin cậy (KD-01 / ADR-KN05.2-001) với
    # nguồn tĩnh chưa phân xử: nếu dữ liệu đến từ ERPNext sống và câu trả lời tuân thủ
    # đúng giá ERPNext (không trích nhầm giá cũ trong RAG) thì ERPNext thắng hợp lệ;
    # ngược lại nếu AI trích nhầm giá cũ từ RAG hoặc nguồn chưa có ERPNext phân xử thì báo mâu thuẫn.
    if not _co_ket_qua_giao_dich_hop_le(cong_cu):
        so_van_ban = [
            _so(m.group(1))
            for m in _SO_TIEN.finditer(str(van_ban or ""))
            if _so(m.group(1)) >= 1000
        ]
        for c in cong_cu:
            kq = c.get("ket_qua")
            if c.get("ten") != "tra_cuu_san_pham" or not isinstance(kq, dict) or not kq.get("tim_thay"):
                continue
            ten, gia = str(kq.get("ten") or "").strip().lower(), kq.get("gia")
            if not ten or not isinstance(gia, (int, float)):
                continue
            la_erp_tin_cay = _la_nguon_erp_tin_cay(kq)
            for t in tri_thuc:
                trich = str(t.get("trich") or "").lower()
                vt = trich.find(ten)
                if vt < 0:
                    continue
                so = [_so(m.group(1)) for m in _SO_TIEN.finditer(trich[vt:vt + len(ten) + 80])]
                so = [s for s in so if s >= 1000]
                if so and int(gia) not in so:
                    if la_erp_tin_cay:
                        so_lech = next((s for s in so if s in so_van_ban and s != int(gia)), None)
                        if so_lech is not None:
                            ra.append(
                                f"Giá «{kq.get('ten')}»: ERPNext hiện hành {int(gia):,}đ, nhưng bản trả lời "
                                f"nêu giá cũ {so_lech:,}đ từ tài liệu «{t.get('title') or 'không tên'}»".replace(",", ".")
                            )
                    else:
                        ra.append(f"Giá «{kq.get('ten')}»: danh mục {int(gia):,}đ, tài liệu "
                                  f"«{t.get('title') or 'không tên'}» ghi {so[0]:,}đ".replace(",", "."))
    return list(dict.fromkeys(ra))


def phan_loai_can_cu(reply: Any, *, nguong: float) -> dict[str, Any]:
    """
    Trạng thái căn cứ của một câu AI soạn. Hàm THUẦN — kiểm bằng Reply dựng tay.
    """
    cong_cu = [c for c in (getattr(reply, "cong_cu", None) or []) if isinstance(c, dict)]
    tri_thuc = [t for t in (getattr(reply, "tri_thuc", None) or []) if isinstance(t, dict)]
    van_ban = str(getattr(reply, "text", "") or "")
    du_lieu = [c for c in cong_cu
               if c.get("ten") != "tim_kien_thuc" and _co_du_lieu(c.get("ket_qua"))]
    mt = _mau_thuan(cong_cu, tri_thuc, van_ban=van_ban)
    if mt:
        return {"ma": "mau_thuan", "nhan": TRANG_THAI_CAN_CU["mau_thuan"], "mau_thuan": mt,
                "thieu": [], "huong_dan": "Không chọn giùm nguồn nào — kiểm lại hai nguồn "
                                           "rồi mới trả lời khách."}
    if not du_lieu and la_cau_giao_tiep(van_ban):
        return {"ma": "khong_can", "nhan": TRANG_THAI_CAN_CU["khong_can"], "mau_thuan": [],
                "thieu": [], "huong_dan": "Câu chào hỏi hoặc làm rõ ý khách — không yêu cầu trích căn cứ."}
    if not tri_thuc and not du_lieu:
        return {"ma": "khong_co", "nhan": TRANG_THAI_CAN_CU["khong_co"], "mau_thuan": [],
                "thieu": ["Không có đoạn tài liệu nào và không công cụ nào trả dữ liệu"],
                "huong_dan": "Không gửi như một câu trả lời nghiệp vụ. Có thể dùng câu chờ "
                             "trung lập dưới đây rồi tự kiểm.",
                "cau_cho": CAU_CHO_TRUNG_LAP}
    thieu: list[str] = []
    diem = float(getattr(reply, "confidence", 0.0) or 0.0)
    if tri_thuc and not du_lieu:
        if diem < nguong:
            thieu.append("Đoạn tài liệu tìm được khớp yếu với câu hỏi")
        ho_tro_du, ly_do_ho_tro = can_cu_ho_tro_cau_tra_loi(
            van_ban, tri_thuc, cong_cu, co_du_lieu=False
        )
        if not ho_tro_du:
            thieu.extend(ly_do_ho_tro)
    for c in cong_cu:
        if c.get("ten") in _CONG_CU_TRA and not _co_du_lieu(c.get("ket_qua")):
            thieu.append(f"Tra «{_NHAN_CONG_CU[c['ten']]}» không ra dữ liệu")
    co_tra_gia = any(c.get("ten") in ("tra_cuu_san_pham", "goi_y_san_pham",
                                      "tra_cuu_don_hang", "tao_don_hang")
                     and _co_du_lieu(c.get("ket_qua")) for c in cong_cu)
    if _SO_TIEN.search(van_ban) and not co_tra_gia:
        thieu.append("Câu trả lời nêu số tiền nhưng lượt này không tra danh mục hay đơn hàng")
    thieu = list(dict.fromkeys(thieu))
    if thieu:
        return {"ma": "chua_du", "nhan": TRANG_THAI_CAN_CU["chua_du"], "mau_thuan": [],
                "thieu": thieu, "huong_dan": "Kiểm phần còn thiếu trước khi gửi."}
    return {"ma": "du", "nhan": TRANG_THAI_CAN_CU["du"], "mau_thuan": [], "thieu": [],
            "huong_dan": ""}


def _phan_loai_an_toan(reply: Any, ho_so: Any) -> dict[str, Any]:
    """Phân loại hỏng không được làm mất CẢ dấu vết — nhưng phải nói là hỏng."""
    try:
        return phan_loai_can_cu(
            reply, nguong=float(getattr(ho_so, "nguong_tu_tin", 0.0) or 0.0))
    except Exception as exc:  # noqa: BLE001
        return {"ma": None, "nhan": "Chưa phân loại được căn cứ", "mau_thuan": [],
                "thieu": [], "loi": f"{type(exc).__name__}: {exc}"[:200]}


# ══ BỐN TẦNG DẤU VẾT (phiên bản 2) ═══════════════════════════════════════

NHAN_CONG_CU = {
    "tim_kien_thuc": "Tra tài liệu cửa hàng",
    "tra_cuu_san_pham": "Tra sản phẩm",
    "goi_y_san_pham": "Gợi ý sản phẩm",
    "gui_anh_san_pham": "Gửi ảnh sản phẩm",
    "tra_cuu_don_hang": "Tra đơn hàng",
    "tra_cuu_van_chuyen": "Tra vận chuyển",
    "tao_don_hang": "Tạo đơn hàng",
    "de_xuat_sua_don": "Đề xuất sửa đơn",
    "xin_huy_don": "Xin huỷ đơn",
    "xin_doi_tra": "Xin đổi trả",
    "tao_van_don": "Tạo vận đơn",
    "tao_cong_viec": "Tạo công việc nội bộ",
    "chuyen_nhan_vien": "Chuyển nhân viên",
}

NHAN_NGUON = {
    "erpnext": "ERPNext (dữ liệu sống)",
    "danh_muc": "Danh mục sản phẩm của hệ thống",
    "so_don": "Sổ đơn của hệ thống",
    "van_chuyen": "Sổ vận đơn / hãng vận chuyển",
    "ky_nang": "Kỹ năng cắm thêm",
    "khac": "Nguồn khác",
}
_NGUON_MAC_DINH = {
    "tra_cuu_san_pham": "danh_muc", "goi_y_san_pham": "danh_muc",
    "gui_anh_san_pham": "danh_muc", "tra_cuu_don_hang": "so_don",
    "tra_cuu_van_chuyen": "van_chuyen",
}

# Khoá đáng đọc trong một kết quả công cụ, theo thứ tự hiện. Danh sách ĐÓNG:
# tóm tắt là chữ cho người trực, không phải bản sao kết quả — bản đầy đủ đã
# có ở `cong_cu[].ket_qua` (phần Kỹ thuật).
_KHOA_TOM_TAT = (
    ("ten", "tên"), ("ma", "mã"), ("ma_don", "mã đơn"), ("ma_van_don", "mã vận đơn"),
    ("gia", "giá"), ("ton_kho", "tồn"), ("con_hang", "còn hàng"),
    ("trang_thai", "trạng thái"), ("trang_thai_don", "trạng thái đơn"),
    ("tong_tien", "tổng tiền"), ("so_luong", "số lượng"), ("phi_ship", "phí ship"),
)
# Khoá kết quả giao dịch phía ERP/hàng đợi (hợp đồng INT-02, WP-CM-10): có
# thì chép sang, không có thì thôi — không phụ thuộc cứng vào nhánh chưa gộp.
_KHOA_GIAO_DICH_TUY_CHON = ("command_id", "so_name", "sync_status", "trang_thai_dong_bo")
# Trường tài liệu tuỳ chọn (BA-AI-01 thêm vào `documents`): có thì hiện.
_KHOA_TRI_THUC = ("document_id", "version_id", "version", "chunk_id", "title",
                  "published_at", "diem")
_KHOA_TRI_THUC_TUY_CHON = ("nguon", "loai_nguon", "nhan_phien_ban", "hieu_luc_tu",
                           "hieu_luc_den", "pham_vi", "lan_tra", "duoc_dung", "tu_khop")

NHAN_KET_QUA_GIAO_DICH = {
    "thanh_cong": "Thành công (đã xác thực)",
    "cho_duyet": "Chờ nhân viên duyệt",
    "da_tiep_nhan": "Đã tiếp nhận, chưa xử lý xong",
    "dang_xu_ly": "Đang xử lý / chờ đồng bộ",
    "chua_ro": "Chưa rõ kết quả — cần đối soát",
    "that_bai": "Không thực hiện được",
    "bi_chan": "Bị chặn",
    "mo_phong": "Chỉ mô phỏng (phòng thử)",
}
_KQ_TU_TRANG_THAI = {
    "thanh_cong_xac_thuc": "thanh_cong", "cho_phe_duyet": "cho_duyet",
    "da_tiep_nhan": "da_tiep_nhan", "dang_xu_ly": "dang_xu_ly",
    "chua_ro_ket_qua": "chua_ro", "tu_choi_hoac_loi": "that_bai",
}
NHAN_UY_QUYEN = {
    "tu_thuc_hien": "AI tự thực hiện trong phạm vi được uỷ quyền",
    "cho_duyet": "Tạo đề xuất — chờ nhân viên duyệt",
    "bi_chan": "Chính sách uỷ quyền không cho AI làm — đã chuyển người",
    "cam_cung": "Bị cấm cứng theo chính sách — đã chuyển người",
    "lap_lai": "Gọi lặp trong cùng lượt — không làm lần hai",
    "loi": "Thực hiện lỗi",
    "mo_phong": "Phòng thử — chỉ mô phỏng, không ghi gì",
    "khong_ro": "Không còn lưu chi tiết (dấu vết đã rút gọn)",
}

KET_QUA_LUOI = {
    "bat": "Đã bắt — phải can thiệp",
    "qua": "Đã kiểm, không vi phạm",
    "bo_qua": "Không xét — lượt đã chuyển người trước đó",
    "tat": "Đang tắt (chỉ trong bộ đo)",
    "khong_chay": "Chưa tới lớp này — lượt dừng sớm",
    "khong_ro": "Không ghi nhận (dấu vết cũ)",
}
# Rào thương mại chạy SAU sáu lớp (INT-02). Mã trùng `MA_CHUYEN_KHAC`.
RAO_THUONG_MAI = {
    "hua_giam_gia": ("BR-GC-06", "Chặn AI tự hứa giảm giá / ưu đãi ngoài chính sách"),
    "bao_thanh_cong_gia": ("BR-CROSS-06", "Chặn AI báo giao dịch hoàn tất khi chưa có bằng chứng"),
}
KET_CUC = {
    "tu_gui": "AI tự gửi cho khách",
    "ban_nhap": "AI soạn nháp — chờ người duyệt",
    "chuyen_nguoi": "Chuyển cho nhân viên — không tự gửi câu trả lời",
    "bo_loi_thoi": "Bỏ câu trả lời vì lỗi thời (khách nhắn thêm hoặc nhân viên đã nhận)",
    "chan_luc_xep_hang": "Không gửi — nhân viên tiếp quản lúc đang xếp hàng gửi",
    "dung_do_tat": "Dừng — AI bị tắt hoặc hội thoại đổi chủ giữa lượt",
}
NHAN_NHU_CAU = {
    "gia": "giá", "ton_kho": "tồn kho", "don_hang": "đơn hàng",
    "van_chuyen": "vận chuyển", "khuyen_mai": "khuyến mãi",
}
# Từ khoá (đã bỏ dấu) cho câu hỏi CẦN dữ liệu sống. Danh sách đóng và thận
# trọng: bắt hụt chỉ làm mất một thành phần trừ điểm; bắt thừa thì trừ điểm
# câu không đáng trừ — nên chỉ dùng cụm rõ nghĩa.
_NHU_CAU_DU_LIEU_SONG = {
    "gia": re.compile(r"(?<!tham )(?<!giam )\bgia\b(?! (?:dinh|han|tri|vi|cong|truyen))"
                      r"|bao nhieu tien|may tien|het bao nhieu"),
    "ton_kho": re.compile(r"con hang|het hang|ton kho|con san|co san hang|con khong a"),
    "don_hang": re.compile(r"don hang|ma don|trang thai don|don cua (?:em|toi|minh|chi|anh)"),
    "van_chuyen": re.compile(r"van don|van chuyen|giao toi dau|bao gio (?:nhan|toi|den)|ship toi dau"),
    "khuyen_mai": re.compile(r"khuyen mai|giam gia|voucher|ma giam|uu dai"),
}


def nhu_cau_du_lieu_song(cau_hoi: str) -> list[str]:
    """Câu hỏi khách cần LOẠI dữ liệu sống nào. Chỉ trả mã loại — không chép câu."""
    s = _fold_vi(cau_hoi)
    return [ma for ma, mau in _NHU_CAU_DU_LIEU_SONG.items() if mau.search(s)]


def doan_duoc_dung(van_ban: str, noi_dung: str, tieu_de: str = "") -> tuple[bool, int]:
    """
    Đoạn tài liệu có THỰC SỰ góp vào câu trả lời không — đối chiếu từ khoá.

    Không phải chứng minh: model có thể diễn đạt lại bằng từ khác. Nhưng là
    đối chiếu TẤT ĐỊNH với chính câu đã gửi, tốt hơn "có truy xuất = có dùng"
    — năm đoạn đầu lượt thường chỉ một hai đoạn liên quan. Số liệu thời hạn
    ("7 ngày") trùng khớp tính là dùng: đó là thứ đáng truy nhất.
    """
    tu_tra_loi = list(dict.fromkeys(_trich_tu_khoa_nghia(van_ban)))
    if not tu_tra_loi:
        return False, 0
    kho = f"{tieu_de} {noi_dung}"
    kho_tu = set(_trich_tu_khoa_nghia(kho))
    kho_fold = _fold_vi(kho)
    so_khop = sum(1 for t in tu_tra_loi if t in kho_tu)
    for so_luong, don_vi in _SO_THOI_HAN.findall(str(van_ban or "")):
        if f"{so_luong} {_fold_vi(don_vi)}" in kho_fold:
            return True, so_khop
    if len(tu_tra_loi) < 3:
        return so_khop >= 1, so_khop
    return so_khop >= 2 and so_khop / len(tu_tra_loi) >= 0.15, so_khop


def _la_tra_tai_lieu(ten: str) -> bool:
    from agent.core.agent import _la_tra_tai_lieu as la

    return la(ten)


def nhom_cong_cu(ten: str, ket_qua: Any = None) -> str:
    """
    `tra_tai_lieu` | `doc_du_lieu` | `giao_dich` | `chuyen_nguoi`.

    Xếp theo DANH MỤC có sẵn (công cụ có tác dụng phụ, hành động uỷ quyền,
    hợp đồng giao dịch), không theo tên đoán: công cụ ghi mà bị xếp nhầm vào
    "đọc" là một lần lên đơn biến mất khỏi tầng giao dịch — im lặng.
    """
    from agent.core import kiem_soat_giao_dich, thu_nghiem, uy_quyen

    if ten == "chuyen_nhan_vien":
        return "chuyen_nguoi"
    if _la_tra_tai_lieu(ten):
        return "tra_tai_lieu"
    if (ten in thu_nghiem.CO_TAC_DUNG_PHU or ten in uy_quyen.CONG_CU_HANH_DONG
            or ten in uy_quyen.CONG_CU_CHUYEN_NGUOI):
        return "giao_dich"
    if kiem_soat_giao_dich.phan_tich_ket_qua_cong_cu(ten, ket_qua) is not None:
        return "giao_dich"
    if isinstance(ket_qua, dict) and isinstance(ket_qua.get("_hop_dong_giao_dich"), dict):
        return "giao_dich"
    try:
        from agent.core import tools

        if tools._loai_cua(ten) in ("ghi", "mcp_ghi"):
            return "giao_dich"
    except Exception:  # noqa: BLE001 — bộ đệm kỹ năng hỏng: coi như công cụ đọc
        pass
    return "doc_du_lieu"


def _co_erpnext(x: Any, tang: int = 0) -> bool:
    if tang > 3:
        return False
    if isinstance(x, dict):
        if _la_nguon_erp_tin_cay(x):
            return True
        return any(_co_erpnext(v, tang + 1) for v in list(x.values())[:30])
    if isinstance(x, list):
        return any(_co_erpnext(v, tang + 1) for v in x[:20])
    return False


def _nguon_du_lieu(ten: str, kq: Any) -> str:
    if _co_erpnext(kq):
        return "erpnext"
    if ten in _NGUON_MAC_DINH:
        return _NGUON_MAC_DINH[ten]
    try:
        from agent.core import tools

        if tools._loai_cua(ten):
            return "ky_nang"
    except Exception:  # noqa: BLE001
        pass
    return "khac"


def _gia_tri_ngan(v: Any) -> str:
    if isinstance(v, bool):
        return "có" if v else "không"
    if isinstance(v, int) and v >= 1000:
        return f"{v:,}".replace(",", ".")
    return str(v)


def _ket_qua_rong(kq: Any) -> bool:
    """Kết quả không còn lưu (dấu vết đã rút gọn) — KHÔNG được đoán có/không dữ liệu."""
    return kq is None or kq == AN


def tom_tat_ket_qua(kq: Any, mat_na: che_du_lieu.MatNa) -> str:
    """Một dòng cho người trực: tìm thấy gì, hay lỗi gì. Đã che."""
    if _ket_qua_rong(kq):
        return "Không còn lưu chi tiết kết quả"
    if isinstance(kq, list):
        return f"{len(kq)} mục"
    if not isinstance(kq, dict):
        return mat_na.che(str(kq))[:200]
    if kq.get("loi"):
        return mat_na.che(f"Lỗi: {kq['loi']}")[:200]
    if kq.get("bi_chan"):
        return mat_na.che(f"Bị chặn: {kq.get('ly_do') or ''}")[:200]
    if kq.get("tim_thay") is False:
        return "Không tìm thấy dữ liệu"
    if kq.get("so_luong") == 0:
        return "Không có kết quả nào"
    phan = [f"{nhan} {_gia_tri_ngan(kq[k])}" for k, nhan in _KHOA_TOM_TAT
            if k in kq and isinstance(kq[k], (str, int, float, bool)) and kq[k] != ""]
    for k, v in kq.items():
        if isinstance(v, list) and v and k not in ("doan",):
            phan.append(f"{len(v)} mục «{k}»")
            break
    return mat_na.che(" · ".join(phan))[:200] or "Có dữ liệu"


def _loi_cong_cu(kq: Any, mat_na: che_du_lieu.MatNa) -> str | None:
    if not isinstance(kq, dict):
        return None
    if kq.get("loi"):
        return mat_na.che(str(kq["loi"]))[:200]
    if kq.get("bi_chan"):
        return mat_na.che(str(kq.get("ly_do") or "bị chặn"))[:200]
    return None


def _tang_du_lieu_song(cong_cu: list[dict], mat_na: che_du_lieu.MatNa) -> list[dict]:
    """Tầng (b): công cụ ĐỌC dữ liệu kinh doanh sống."""
    ra: list[dict] = []
    for i, c in enumerate(cong_cu):
        ten = str(c.get("ten") or "")
        kq = c.get("ket_qua")
        if nhom_cong_cu(ten, kq) != "doc_du_lieu":
            continue
        nguon = _nguon_du_lieu(ten, kq)
        ra.append({
            "stt": i + 1, "ten": ten, "nhan": NHAN_CONG_CU.get(ten, ten),
            "tham_so": _cat(c.get("tham_so"), mat_na),
            "nguon": nguon, "nhan_nguon": NHAN_NGUON.get(nguon, nguon),
            # None = không còn biết (dấu vết cũ đã rút gọn), KHÁC False.
            "co_du_lieu": None if _ket_qua_rong(kq) else bool(_co_du_lieu(kq)),
            "tom_tat": tom_tat_ket_qua(kq, mat_na),
            "loi": _loi_cong_cu(kq, mat_na),
            "ms": c.get("ms"),
        })
    return ra[:_TOI_DA_TANG]


def _quyet_dinh_uy_quyen(kq: Any) -> str:
    if _ket_qua_rong(kq):
        return "khong_ro"
    if not isinstance(kq, dict):
        return "loi"
    if kq.get("thu_nghiem"):
        return "mo_phong"
    if kq.get("bi_cam_cung"):
        return "cam_cung"
    if kq.get("da_chan_lap"):
        return "lap_lai"
    if kq.get("bi_chan"):
        return "bi_chan"
    if kq.get("da_de_xuat"):
        return "cho_duyet"
    if kq.get("loi"):
        return "loi"
    return "tu_thuc_hien"


def _tang_giao_dich(cong_cu: list[dict], mat_na: che_du_lieu.MatNa) -> list[dict]:
    """Tầng (c): thao tác thật của lượt — kể cả bị chặn, chờ duyệt, lỗi."""
    from agent.core import kiem_soat_giao_dich as ksgd

    ra: list[dict] = []
    for i, c in enumerate(cong_cu):
        ten = str(c.get("ten") or "")
        kq = c.get("ket_qua")
        if nhom_cong_cu(ten, kq) != "giao_dich":
            continue
        hd = ksgd.phan_tich_ket_qua_cong_cu(ten, kq)
        d = kq if isinstance(kq, dict) else {}
        if hd is not None:
            tt, loai, ma_ref = hd.trang_thai_ket_qua, hd.loai_giao_dich, hd.ma_tham_chieu
            bang_chung = list(hd.bang_chung_xac_thuc)
        else:
            loai, bang_chung = ten, []
            if _ket_qua_rong(kq):
                tt = "chua_ro_ket_qua"
            elif d.get("loi") or d.get("bi_chan"):
                tt = "tu_choi_hoac_loi"
            elif d.get("da_de_xuat"):
                tt = "cho_phe_duyet"
            elif d.get("da_tao_viec") or d.get("da_ghi_nhan"):
                tt = "da_tiep_nhan"
            else:
                tt = "chua_ro_ket_qua"
            ma_ref = None
        ma_ref = ma_ref or next((str(d[k]) for k in ("ma_don", "ma_van_don", "cong_viec_id",
                                                     "de_xuat_id") if d.get(k)), None)
        quyet = _quyet_dinh_uy_quyen(kq)
        ket_qua = _KQ_TU_TRANG_THAI.get(tt, "chua_ro")
        if quyet == "mo_phong":
            ket_qua = "mo_phong"
        elif ket_qua == "that_bai" and quyet in ("bi_chan", "cam_cung"):
            ket_qua = "bi_chan"
        muc: dict[str, Any] = {
            "stt": i + 1, "ten": ten, "nhan": NHAN_CONG_CU.get(ten, ten),
            "loai_giao_dich": loai, "trang_thai": tt,
            "nhan_trang_thai": ksgd.NHAN_TRANG_THAI_GIAO_DICH.get(tt, tt),
            "ket_qua": ket_qua, "nhan_ket_qua": NHAN_KET_QUA_GIAO_DICH.get(ket_qua, ket_qua),
            "thanh_cong": tt == "thanh_cong_xac_thuc" and quyet != "mo_phong",
            "ma_tham_chieu": _cat(ma_ref, mat_na) if ma_ref else None,
            "de_xuat_id": str(d["de_xuat_id"]) if d.get("de_xuat_id") else None,
            "bang_chung": _cat(bang_chung[:5], mat_na),
            "uy_quyen": {"quyet_dinh": quyet, "nhan": NHAN_UY_QUYEN.get(quyet, quyet),
                         "ly_do": _cat(str(d.get("ly_do") or ""), mat_na) if quyet in
                         ("bi_chan", "cam_cung") else ""},
            "loi": _loi_cong_cu(kq, mat_na),
        }
        for k in _KHOA_GIAO_DICH_TUY_CHON:
            if d.get(k) not in (None, ""):
                muc[k] = _cat(d[k], mat_na)
        ra.append(muc)
    return ra[:_TOI_DA_TANG]


def _ket_qua_luoi(reply: Any) -> tuple[list[dict], list[dict]]:
    """
    (sáu lớp lưới, hai rào thương mại) — mỗi mục một kết quả.

    Ưu tiên `reply.kiem_soat` (agent.py ghi từng lớp ở chặng 5). Thiếu nó —
    lượt dừng ở chặng 1, hoặc Reply/dấu vết cũ — thì suy từ `luoi_bat`, và
    chỗ nào không suy được thì ghi `khong_ro`, không đoán "qua".
    """
    from agent.core.agent import LOP_LUOI

    ghi = {str(k.get("ma")): k for k in (getattr(reply, "kiem_soat", None) or [])
           if isinstance(k, dict)}
    bat = getattr(reply, "luoi_bat", None)
    thu_tu = list(LOP_LUOI)
    dung_som = {"tran_hoi_thoai": 0, "tran_ngay": 1, "injection": 1}
    lop: list[dict] = []
    for i, ma in enumerate(thu_tu):
        if ma in ghi:
            kq = str(ghi[ma].get("ket_qua") or "khong_ro")
        elif bat in dung_som:
            # Dừng ở chặng 1: lớp trước điểm dừng đã qua, sau điểm dừng chưa chạy.
            vt = dung_som[bat]
            kq = "bat" if ma == bat else "qua" if i < vt else "khong_chay"
        else:
            kq = "bat" if ma == bat else "khong_ro"
        lop.append({"thu_tu": i + 1, "ma": ma, "nhan": LOP_LUOI[ma], "ket_qua": kq,
                    "nhan_ket_qua": KET_QUA_LUOI.get(kq, kq)})
    rao: list[dict] = []
    for ma, (luat, nhan) in RAO_THUONG_MAI.items():
        g = ghi.get(ma)
        if g is not None:
            kq = str(g.get("ket_qua") or "khong_ro")
        elif bat in dung_som:
            kq = "khong_chay"
        else:
            kq = "bat" if bat == ma else "khong_ro"
        rao.append({"ma": ma, "ma_luat": luat, "nhan": nhan, "ket_qua": kq,
                    "nhan_ket_qua": KET_QUA_LUOI.get(kq, kq),
                    "ly_do": str((g or {}).get("ly_do") or "")[:300]})
    return lop, rao


def _tang_kiem_soat(reply: Any, *, che_do_chung: str, duyet_rieng: bool, tu_gui: bool,
                    ket_cuc: str | None, giao_dich: list[dict],
                    mat_na: che_du_lieu.MatNa) -> dict[str, Any]:
    """Tầng (d): lưới, rào thương mại, uỷ quyền, chuyển người, kết cục."""
    lop, rao = _ket_qua_luoi(reply)
    ma_luoi = getattr(reply, "luoi_bat", None)
    nhan, la_luoi = _nhan_luoi(ma_luoi)
    escalate = bool(getattr(reply, "escalate", False))
    kc = ket_cuc or ("chuyen_nguoi" if escalate else "tu_gui" if tu_gui else "ban_nhap")
    dem: dict[str, int] = {}
    for g in giao_dich:
        q = (g.get("uy_quyen") or {}).get("quyet_dinh") or ""
        dem[q] = dem.get(q, 0) + 1
    tin_hieu = getattr(reply, "tin_hieu", None) or {}
    return {
        "lop_luoi": lop,
        "rao_thuong_mai": rao,
        "uy_quyen": {
            "che_do": che_do_chung,
            "nhan_che_do": "AI tự gửi" if che_do_chung == "auto" else "AI soạn, người duyệt",
            "duyet_rieng": bool(duyet_rieng), "tu_gui": bool(tu_gui),
            "so_tu_thuc_hien": dem.get("tu_thuc_hien", 0),
            "so_cho_duyet": dem.get("cho_duyet", 0),
            "so_bi_chan": dem.get("bi_chan", 0) + dem.get("cam_cung", 0),
        },
        "chuyen_nguoi": {"co": escalate, "ma": ma_luoi if escalate else None,
                         "nhan": nhan if escalate else "", "la_luoi": la_luoi,
                         "ly_do": _cat(getattr(reply, "escalate_reason", "") or "", mat_na)},
        "ket_cuc": {"ma": kc, "nhan": KET_CUC.get(kc, kc)},
        # Tín hiệu lưới ③ đã dùng — số đo, không chữ khách.
        "tin_hieu": {k: tin_hieu[k] for k in (
            "diem_khop", "nguong", "co_du_lieu", "ho_tro_du", "la_giao_tiep",
            "co_ket_qua_giao_dich", "thieu_can_cu", "mau_thuan_nguon",
            "can_du_lieu_song", "so_doan_dau_luot") if k in tin_hieu},
    }


# ══ ĐIỂM TIN CẬY THEO BẰNG CHỨNG (công thức 1) ═════════════════════════════
#
# Điểm cũ = điểm khớp RAG cao nhất, hoặc 0,8 CỨNG khi có dữ liệu công cụ. Nó
# không biết lưới đã chặn, giao dịch đã lỗi, hay căn cứ mâu thuẫn — nên một
# câu bị chặn vẫn mang 0,8. Điểm này tính TỪ bốn tầng, tất định, và ghi từng
# thành phần để trả lời được "vì sao điểm như vậy".
#
# Ba kiểu thành phần:
#   nen   — điểm nền theo phân loại căn cứ (`can_cu.ma`, INT-02);
#   cong/tru — cộng/trừ theo bằng chứng có hoặc thiếu;
#   tran  — chặn trên: lưới bắt, rào chặn, giao dịch chưa rõ, chuyển người.
#           Trần đứng SAU cộng trừ: không thành phần cộng nào kéo được một
#           câu bị lưới bắt lên quá trần của nó.
#
# KHÔNG dùng điểm này để quyết chuyển người: lưới ③ giữ nguyên điều kiện cũ
# (điểm khớp so ngưỡng, căn cứ hỗ trợ, mâu thuẫn nguồn). Điểm này là NHÃN
# cho người đọc — nhưng nó luôn ≤ 0,30 ở mọi lượt lưới đã bắt, nên không bao
# giờ hiện "cao" trên một câu hệ thống đã chặn.
NEN_CAN_CU = {"du": 0.85, "khong_can": 0.80, "chua_du": 0.50, "khong_co": 0.20,
              "mau_thuan": 0.10}
NEN_KHONG_PHAN_LOAI = 0.30
CONG_ERPNEXT = 0.10
CONG_DU_LIEU_HE_THONG = 0.05
TRU_KHOP_YEU = 0.15
TRU_TRA_HUT = 0.10
TRU_TRA_HUT_TOI_DA = 0.30
TRU_THIEU_DU_LIEU_SONG = 0.25
TRU_GIAO_DICH_LOI = 0.20
CONG_GIAO_DICH_XAC_THUC = 0.05
TRAN_LUOI_BAT = 0.30
TRAN_RAO_BAT = 0.20
TRAN_GIAO_DICH_CHUA_RO = 0.40
TRAN_CHUYEN_NGUOI = 0.40
MUC_CAO = 0.75
MUC_TRUNG_BINH = 0.50
NHAN_MUC = {"cao": "Cao", "trung_binh": "Trung bình", "thap": "Thấp"}


def muc_tin_cay(diem: float) -> str:
    return "cao" if diem >= MUC_CAO else "trung_binh" if diem >= MUC_TRUNG_BINH else "thap"


def tinh_tin_cay(*, can_cu: dict, diem_khop: float, nguong: float, so_doan: int,
                 du_lieu_song: list[dict], giao_dich: list[dict], lop_luoi: list[dict],
                 rao_thuong_mai: list[dict], chuyen_nguoi: bool,
                 can_du_lieu_song: list[str] | None = None) -> dict[str, Any]:
    """Hàm THUẦN: bốn tầng -> điểm + các thành phần giải thích."""
    tp: list[dict[str, Any]] = []
    ma = can_cu.get("ma")
    nen = NEN_CAN_CU.get(str(ma), NEN_KHONG_PHAN_LOAI)
    tp.append({"ma": "nen_can_cu", "kieu": "nen", "gia_tri": nen,
               "ly_do": f"Căn cứ: {can_cu.get('nhan') or 'chưa phân loại được'}"})

    co_song = [d for d in du_lieu_song if d.get("co_du_lieu")]
    if co_song and ma != "mau_thuan":
        if any(d.get("nguon") == "erpnext" for d in co_song):
            tp.append({"ma": "du_lieu_erpnext", "kieu": "cong", "gia_tri": CONG_ERPNEXT,
                       "ly_do": "Có dữ liệu sống từ ERPNext cho lượt này"})
        else:
            tp.append({"ma": "du_lieu_he_thong", "kieu": "cong", "gia_tri": CONG_DU_LIEU_HE_THONG,
                       "ly_do": "Có dữ liệu từ hệ thống (danh mục / sổ đơn), không phải ERPNext sống"})

    if (so_doan > 0 and not co_song and ma not in ("khong_can", "mau_thuan")
            and nguong > 0 and diem_khop < nguong):
        tp.append({"ma": "khop_tai_lieu_yeu", "kieu": "tru", "gia_tri": -TRU_KHOP_YEU,
                   "ly_do": f"Chỉ dựa vào tài liệu mà điểm khớp {diem_khop:.2f} dưới ngưỡng "
                            f"{nguong:.2f}".replace(".", ",")})

    hut = [d for d in du_lieu_song if d.get("co_du_lieu") is False]
    if hut:
        tp.append({"ma": "tra_cuu_hut_hoac_loi", "kieu": "tru",
                   "gia_tri": -min(TRU_TRA_HUT * len(hut), TRU_TRA_HUT_TOI_DA),
                   "ly_do": "Tra không ra dữ liệu hoặc lỗi: "
                            + ", ".join(str(d.get("nhan") or d.get("ten")) for d in hut[:4])})

    gd_co_du_lieu = any(g.get("ket_qua") in ("thanh_cong", "cho_duyet", "dang_xu_ly",
                                             "da_tiep_nhan") for g in giao_dich)
    if can_du_lieu_song and not co_song and not gd_co_du_lieu:
        tp.append({"ma": "thieu_du_lieu_song", "kieu": "tru", "gia_tri": -TRU_THIEU_DU_LIEU_SONG,
                   "ly_do": "Khách hỏi " + ", ".join(NHAN_NHU_CAU.get(x, x) for x in can_du_lieu_song)
                            + " nhưng lượt này không có dữ liệu sống nào"})

    if any(g.get("ket_qua") == "that_bai" for g in giao_dich):
        tp.append({"ma": "giao_dich_loi", "kieu": "tru", "gia_tri": -TRU_GIAO_DICH_LOI,
                   "ly_do": "Có thao tác không thực hiện được trong lượt"})
    elif any(g.get("thanh_cong") for g in giao_dich):
        tp.append({"ma": "giao_dich_xac_thuc", "kieu": "cong", "gia_tri": CONG_GIAO_DICH_XAC_THUC,
                   "ly_do": "Thao tác thật có mã tham chiếu xác thực"})

    bat = [lp for lp in lop_luoi if lp.get("ket_qua") == "bat"]
    rao_bat = [r for r in rao_thuong_mai if r.get("ket_qua") == "bat"]
    if bat:
        tp.append({"ma": "luoi_bat", "kieu": "tran", "gia_tri": TRAN_LUOI_BAT,
                   "ly_do": "Lớp lưới phải can thiệp: " + "; ".join(str(x.get("nhan")) for x in bat)})
    if rao_bat:
        tp.append({"ma": "rao_thuong_mai_bat", "kieu": "tran", "gia_tri": TRAN_RAO_BAT,
                   "ly_do": "Rào thương mại đã chặn: " + "; ".join(
                       f"{x.get('ma_luat')} {x.get('nhan')}" for x in rao_bat)})
    if any(g.get("ket_qua") == "chua_ro" for g in giao_dich):
        tp.append({"ma": "giao_dich_chua_ro", "kieu": "tran", "gia_tri": TRAN_GIAO_DICH_CHUA_RO,
                   "ly_do": "Có thao tác chưa rõ kết quả — cần đối soát"})
    if chuyen_nguoi and not bat and not rao_bat:
        tp.append({"ma": "chuyen_nguoi", "kieu": "tran", "gia_tri": TRAN_CHUYEN_NGUOI,
                   "ly_do": "Lượt kết thúc bằng chuyển người — câu trả lời không phải lời giải cuối"})

    tong = sum(float(t["gia_tri"]) for t in tp if t["kieu"] != "tran")
    diem = max(0.0, min(1.0, tong))
    for t in tp:
        if t["kieu"] == "tran":
            diem = min(diem, float(t["gia_tri"]))
    diem = round(diem, 2)
    muc = muc_tin_cay(diem)
    return {"diem": diem, "muc": muc, "nhan_muc": NHAN_MUC[muc],
            "cong_thuc": CONG_THUC_TIN_CAY, "thanh_phan": tp}


def dung(reply: Any, *, ho_so: Any, che_do_chung: str, duyet_rieng: bool,
         tu_gui: bool, luot: dict[str, str] | None = None,
         ket_cuc: str | None = None) -> dict[str, Any]:
    """
    Dựng dấu vết từ `Reply` + những gì chỉ tầng kênh biết (hồ sơ, chế độ).

    Hàm THUẦN: không CSDL, không mạng — kiểm được bằng một Reply dựng tay.
    """
    mat_na = che_du_lieu.MatNa()
    nhan, la_luoi = _nhan_luoi(getattr(reply, "luoi_bat", None))
    cong_cu = [c for c in (getattr(reply, "cong_cu", None) or []) if isinstance(c, dict)]
    tri_thuc = [r for r in (getattr(reply, "tri_thuc", None) or []) if isinstance(r, dict)]
    nguong = float(getattr(ho_so, "nguong_tu_tin", 0.0) or 0.0)
    diem_khop = float(getattr(reply, "confidence", 0.0) or 0.0)
    # Tính TRƯỚC khi cắt: phân loại đọc kết quả công cụ đầy đủ của lượt.
    can_cu = _phan_loai_an_toan(reply, ho_so)
    du_lieu_song = _tang_du_lieu_song(cong_cu, mat_na)
    giao_dich = _tang_giao_dich(cong_cu, mat_na)
    kiem_soat = _tang_kiem_soat(reply, che_do_chung=che_do_chung, duyet_rieng=duyet_rieng,
                                tu_gui=tu_gui, ket_cuc=ket_cuc, giao_dich=giao_dich,
                                mat_na=mat_na)
    tin_hieu = getattr(reply, "tin_hieu", None) or {}
    tin_cay = tinh_tin_cay(
        can_cu=can_cu, diem_khop=diem_khop, nguong=nguong, so_doan=len(tri_thuc),
        du_lieu_song=du_lieu_song, giao_dich=giao_dich,
        lop_luoi=kiem_soat["lop_luoi"], rao_thuong_mai=kiem_soat["rao_thuong_mai"],
        chuyen_nguoi=bool(getattr(reply, "escalate", False)),
        can_du_lieu_song=list(tin_hieu.get("can_du_lieu_song") or []))
    dv: dict[str, Any] = {
        "phien_ban": PHIEN_BAN,
        "ho_so": {"id": getattr(ho_so, "id", None),
                  "ten": getattr(ho_so, "ten", "") or "Mặc định"},
        "che_do": {"chung": che_do_chung, "duyet_rieng": bool(duyet_rieng),
                   "tu_gui": bool(tu_gui)},
        # `diem` từ bản 2 là điểm THEO BẰNG CHỨNG; điểm khớp RAG cũ ở `diem_khop`
        # (cũng là cột `messages.confidence` — hợp đồng cũ của hộp thư).
        "tin_cay": {**tin_cay, "diem_khop": diem_khop, "nguong": nguong,
                    "co_can_cu": bool(getattr(reply, "grounded", False))},
        "luoi": ({"ma": reply.luoi_bat, "nhan": nhan, "la_luoi": la_luoi}
                 if getattr(reply, "luoi_bat", None) else None),
        "chuyen_nguoi": {"co": bool(getattr(reply, "escalate", False)),
                         "ly_do": _cat(getattr(reply, "escalate_reason", "") or "", mat_na)},
        "cong_cu": [
            {"ten": str(c.get("ten", "")), "vong": c.get("vong"), "ms": c.get("ms"),
             "nhom": nhom_cong_cu(str(c.get("ten", "")), c.get("ket_qua")),
             "tham_so": _cat(c.get("tham_so"), mat_na),
             "ket_qua": _cat(c.get("ket_qua"), mat_na)}
            for c in cong_cu[:_TOI_DA_CONG_CU]
        ],
        "cong_cu_bo_bot": max(0, len(cong_cu) - _TOI_DA_CONG_CU),
        # Trích đoạn tài liệu CỬA HÀNG (không phải dữ liệu khách) để người
        # duyệt đọc được câu AI dựa vào — nút "Xem căn cứ". Vẫn đi qua `_cat`
        # để cắt ngắn và phòng tài liệu lỡ chứa số điện thoại của ai đó.
        "tri_thuc": [
            {**{k: r.get(k) for k in _KHOA_TRI_THUC},
             **{k: _cat(r[k], mat_na) for k in _KHOA_TRI_THUC_TUY_CHON
                if r.get(k) not in (None, "")},
             "trich": _cat(r.get("trich") or "", mat_na)}
            for r in tri_thuc[:_TOI_DA_TRI_THUC]
        ],
        "tri_thuc_bo_bot": max(0, len(tri_thuc) - _TOI_DA_TRI_THUC),
        "du_lieu_song": du_lieu_song,
        "giao_dich": giao_dich,
        "kiem_soat": kiem_soat,
        "nguon": list(getattr(reply, "sources", None) or [])[:_TOI_DA_TRI_THUC],
        "goi_ky_nang": list(getattr(reply, "goi_ky_nang", None) or [])[:10],
        "model": getattr(reply, "model", "") or "",
        "cost_usd": float(getattr(reply, "cost_usd", 0.0) or 0.0),
        "tokens_in": int(getattr(reply, "tokens_in", 0) or 0),
        "tokens_out": int(getattr(reply, "tokens_out", 0) or 0),
        "latency_ms": int(getattr(reply, "latency_ms", 0) or 0),
        "so_vong": len(getattr(reply, "vong", None) or []),
        "can_cu": can_cu,
        # Đề xuất hành động lượt này sinh ra — thẻ trong hội thoại trỏ về đây.
        "de_xuat": [str(c["ket_qua"]["de_xuat_id"]) for c in cong_cu
                    if isinstance(c.get("ket_qua"), dict) and c["ket_qua"].get("de_xuat_id")][:5],
    }
    # Mã lượt (agent/core/luot_ai.py): nối tin này với MỌI dòng nhật ký của
    # cùng lượt — tin khách, tra tài liệu, công cụ, đơn đã lên — để màn Nhật
    # ký mở được cả lượt từ một tin, và ngược lại.
    if luot:
        dv["luot_id"] = luot.get("luot_id")
        if luot.get("tin_vao_id"):
            dv["tin_vao_id"] = luot["tin_vao_id"]
    return gioi_han(dv)


def doi_ket_cuc(dv: dict[str, Any] | None, ma: str) -> dict[str, Any] | None:
    """Bản sao dấu vết với kết cục đã đổi — dấu vết phải nói điều ĐÃ xảy ra."""
    if not isinstance(dv, dict):
        return dv
    ks = dict(dv.get("kiem_soat") or {})
    ks["ket_cuc"] = {"ma": ma, "nhan": KET_CUC.get(ma, ma)}
    return {**dv, "kiem_soat": ks}


def tom_tat(dv: dict[str, Any] | None) -> dict[str, Any] | None:
    """
    Bản GỌN cho dòng nhật ký của lượt KHÔNG để lại tin nhắn (bỏ vì lỗi
    thời, dừng vì tắt AI). Lượt ấy vẫn có thể đã lên đơn hay tạo đề xuất —
    không có bản này thì việc AI đã làm chỉ còn trong những dòng `cong_cu.goi`
    rời rạc, không ai nối lại.
    """
    if not isinstance(dv, dict):
        return None
    tc = dv.get("tin_cay") or {}
    ks = dv.get("kiem_soat") or {}
    return {
        "phien_ban": dv.get("phien_ban"),
        "ket_cuc": ks.get("ket_cuc"),
        "tin_cay": {k: tc.get(k) for k in ("diem", "muc", "nhan_muc", "diem_khop", "nguong")},
        "can_cu": {k: (dv.get("can_cu") or {}).get(k) for k in ("ma", "nhan")},
        "luoi": dv.get("luoi"),
        "chuyen_nguoi": dv.get("chuyen_nguoi"),
        "cong_cu": [c.get("ten") for c in dv.get("cong_cu") or []],
        "du_lieu_song": [{k: d.get(k) for k in ("ten", "nhan", "nguon", "nhan_nguon",
                                                "co_du_lieu", "tom_tat", "loi")}
                         for d in dv.get("du_lieu_song") or []],
        "giao_dich": [{k: g.get(k) for k in ("ten", "nhan", "ket_qua", "nhan_ket_qua",
                                             "thanh_cong", "ma_tham_chieu", "de_xuat_id",
                                             "uy_quyen")}
                      for g in dv.get("giao_dich") or []],
        "tri_thuc": [r.get("title") for r in dv.get("tri_thuc") or []],
    }


def doc(gia_tri: Any) -> dict[str, Any] | None:
    """
    Đọc `messages.dau_vet_ai` ở MỌI dạng đã từng ghi.

    - chuỗi JSON (dữ liệu ghi trước khi có codec jsonb) -> `json.loads`;
    - bản 1 -> thêm các tầng SUY ĐƯỢC từ chính dữ liệu cũ (công cụ, lưới),
      đánh dấu `ban_cu`. Điểm tin cậy theo bằng chứng thì KHÔNG suy: bản 1
      không ghi lưới nào đã chạy, công cụ nào lỗi trước khi rút gọn — tính
      ra một con số từ dữ liệu thiếu là xanh giả. Ghi rõ "chưa tính";
    - bản 2 trở lên -> trả nguyên.
    """
    if isinstance(gia_tri, (bytes, bytearray)):
        gia_tri = gia_tri.decode("utf-8", errors="replace")
    if isinstance(gia_tri, str):
        try:
            gia_tri = json.loads(gia_tri)
        except ValueError:
            return None
    if not isinstance(gia_tri, dict):
        return None
    try:
        pb = int(gia_tri.get("phien_ban") or 1)
    except (TypeError, ValueError):
        pb = 1
    if pb >= 2:
        return gia_tri
    mat_na = che_du_lieu.MatNa()
    cong_cu = [c for c in gia_tri.get("cong_cu") or [] if isinstance(c, dict)]
    tc = gia_tri.get("tin_cay") if isinstance(gia_tri.get("tin_cay"), dict) else {}
    luoi = gia_tri.get("luoi") if isinstance(gia_tri.get("luoi"), dict) else {}
    cn = gia_tri.get("chuyen_nguoi") if isinstance(gia_tri.get("chuyen_nguoi"), dict) else {}
    che = gia_tri.get("che_do") if isinstance(gia_tri.get("che_do"), dict) else {}

    reply_cu = SimpleNamespace(luoi_bat=luoi.get("ma"), escalate=bool(cn.get("co")),
                               escalate_reason=str(cn.get("ly_do") or ""),
                               kiem_soat=[], tin_hieu={})
    giao_dich = _tang_giao_dich(cong_cu, mat_na)
    ra = dict(gia_tri)
    ra["ban_cu"] = True
    ra["du_lieu_song"] = _tang_du_lieu_song(cong_cu, mat_na)
    ra["giao_dich"] = giao_dich
    ra["kiem_soat"] = _tang_kiem_soat(
        reply_cu, che_do_chung=str(che.get("chung") or ""),
        duyet_rieng=bool(che.get("duyet_rieng")), tu_gui=bool(che.get("tu_gui")),
        ket_cuc=None, giao_dich=giao_dich, mat_na=mat_na)
    ra["tin_cay"] = {
        "diem": None, "muc": None, "nhan_muc": None, "chua_tinh": True,
        "thanh_phan": [], "cong_thuc": None,
        "diem_khop": tc.get("diem"), "nguong": tc.get("nguong"),
        "co_can_cu": tc.get("co_can_cu"),
        "giai_thich": "Tin ghi trước khi có điểm tin cậy theo bằng chứng — chỉ còn điểm "
                      "khớp tài liệu.",
    }
    return ra


def _co(dv: dict) -> int:
    return len(json.dumps(dv, ensure_ascii=False, default=str).encode("utf-8"))


def gioi_han(dv: dict[str, Any]) -> dict[str, Any]:
    """
    Ép dưới `TRAN_BYTE` bằng cách bỏ dần phần ít quan trọng, ghi lại đã bỏ gì.

    Thứ tự bỏ: chi tiết thô của công cụ -> tham số tầng (b) -> trích đoạn tài
    liệu -> chỉ còn tên. `giao_dich`, `kiem_soat`, `tin_cay`, `can_cu` KHÔNG
    bao giờ bị bỏ: đó là phần trả lời "AI đã làm gì, ai đã chặn" — và chúng
    nhỏ, có trần số mục riêng.
    """
    if _co(dv) <= TRAN_BYTE:
        return dv
    for khoa in ("ket_qua", "tham_so"):
        for c in dv.get("cong_cu", []):
            c[khoa] = AN if c.get(khoa) not in (None, AN) else c.get(khoa)
        dv["da_rut_gon"] = [*dv.get("da_rut_gon", []), khoa]
        if _co(dv) <= TRAN_BYTE:
            return dv
    for d in dv.get("du_lieu_song", []):
        d["tham_so"] = AN if d.get("tham_so") not in (None, AN) else d.get("tham_so")
    dv["da_rut_gon"] = [*dv.get("da_rut_gon", []), "tham_so_du_lieu_song"]
    if _co(dv) <= TRAN_BYTE:
        return dv
    for r in dv.get("tri_thuc", []):
        t = str(r.get("trich") or "")
        r["trich"] = t if len(t) <= 80 else t[:80] + "…"
    dv["da_rut_gon"] = [*dv.get("da_rut_gon", []), "trich_doan"]
    if _co(dv) <= TRAN_BYTE:
        return dv
    # Nấc cuối: chỉ còn TÊN — vẫn trả lời được "đã gọi gì, đã đọc gì".
    dv["cong_cu"] = [{"ten": c.get("ten", "")} for c in dv.get("cong_cu", [])]
    dv["tri_thuc"] = [{"title": str(r.get("title") or "")[:_CAT_CHUOI],
                       **({"duoc_dung": r["duoc_dung"]} if "duoc_dung" in r else {})}
                      for r in dv.get("tri_thuc", [])]
    dv["du_lieu_song"] = [{k: d.get(k) for k in ("ten", "nhan", "nguon", "nhan_nguon",
                                                 "co_du_lieu", "loi")}
                          for d in dv.get("du_lieu_song", [])]
    dv["nguon"] = [str(n)[:_CAT_CHUOI] for n in dv.get("nguon", [])]
    dv["da_rut_gon"] = [*dv.get("da_rut_gon", []), "chi_con_ten"]
    return dv
