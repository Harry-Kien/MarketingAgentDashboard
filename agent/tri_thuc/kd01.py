"""
KD-01: tài liệu đồng bộ từ Google KHÔNG BAO GIỜ là nguồn giá, tồn, khuyến
mãi hay trạng thái đơn.

VÌ SAO LÀ MÃ, KHÔNG CHỈ LÀ LỜI DẶN
---------------------------------
ERPNext là nguồn sự thật duy nhất cho bốn thứ ấy (hợp đồng INT-01). Một
bảng tính Google "Bảng giá tháng 11" chia sẻ nhầm vào thư mục tri thức sẽ
được băm thành đoạn, và `tim_kien_thuc` trả về "Serum X: 350.000đ" với điểm
khớp cao — agent đọc nó như CĂN CỨ. Giá đã đổi trên ERP từ tuần trước thì
khách nhận giá cũ, có trích nguồn đàng hoàng. Không gì nổ.

Hai chốt, cùng một hàm nhận diện:

  1. `loc_van_ban` / `loc_bang` — bộ đồng bộ LỌC BỎ dòng và cột thương mại
     trước khi băm, và ghi lại đã bỏ gì để dashboard hiện cảnh báo (người
     chủ nên gỡ giá khỏi tài liệu gốc).
  2. `rag.save_draft` gọi `vi_pham()` lần nữa cho mọi `source_type` Google và
     TỪ CHỐI nếu còn sót — lưới cho đường nạp nào đó quên gọi bước 1.

Nhận diện cố ý nghiêng về phía bắt thừa: lỡ bỏ một dòng "giảm 20% khi mua
combo" trong tài liệu tư vấn thì agent chuyển người ở câu đó; lỡ để lọt một
dòng giá thì agent báo giá sai mà không ai biết.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

# Số tiền có đơn vị: 350.000đ, 350,000 VND, 1.200.000 ₫, 350k, 2 triệu.
# `(?!\w)` thay cho `\b`: "₫" không phải ký tự chữ nên `\b` sau nó không khớp
# khi theo sau là khoảng trắng — đúng dạng phổ biến nhất.
_TIEN = re.compile(
    r"\d[\d.,\s]*\s*(?:đ|₫|vnđ|vnd|đồng|nghìn|ngàn|triệu|k)(?!\w)",
    re.IGNORECASE,
)

# Từ khoá thương mại — dòng nào có từ này KÈM một con số là dòng thương mại
# ("Tồn kho: 25", "Khuyến mãi giảm 20%", "Mã đơn DH123 đang giao").
# "giá trị" bị loại: "giá trị dưỡng ẩm" là nội dung tư vấn, không phải giá.
_TU_KHOA = re.compile(
    r"(?:\bgiá\b(?!\s*trị)|\bgia ban\b|\bgiá bán\b|\bprice\b|\bpricing\b"
    r"|tồn kho|ton kho|\bcòn hàng\b|\bhết hàng\b|\bstock\b|\binventory\b"
    r"|khuyến mãi|khuyen mai|\bvoucher\b|\bcoupon\b|mã giảm|ma giam|giảm giá"
    r"|giam gia|flash ?sale|\bdiscount\b|mã đơn|ma don|trạng thái đơn"
    r"|trang thai don|\border\b)",
    re.IGNORECASE,
)
_SO = re.compile(r"\d")

# Tiêu đề cột của bảng tính bị bỏ nguyên cột.
_COT_THUONG_MAI = re.compile(
    r"^(?:giá.*|gia.*|price.*|đơn giá|don gia|tồn.*|ton.*|stock.*|inventory.*"
    r"|số lượng.*|so luong.*|sl|qty|quantity|khuyến mãi.*|khuyen mai.*|km"
    r"|voucher.*|coupon.*|discount.*|giảm.*|giam.*|mã đơn.*|ma don.*"
    r"|order.*|trạng thái đơn.*|trang thai don.*)$",
    re.IGNORECASE,
)
# Cột mã hàng: lấy làm `item_codes` cho tài liệu (truy xuất đúng SKU).
_COT_MA_HANG = re.compile(
    r"^(?:sku|item_?code|ma|mã|ma_?sp|mã sp|mã sản phẩm|ma san pham|mã hàng|ma hang)$",
    re.IGNORECASE,
)


def la_dong_thuong_mai(dong: str) -> bool:
    """Một dòng văn bản có mang giá / tồn / khuyến mãi / đơn không."""
    if _TIEN.search(dong):
        return True
    return bool(_TU_KHOA.search(dong) and _SO.search(dong))


def vi_pham(van_ban: str) -> list[str]:
    """Các dòng thương mại còn trong văn bản. Rỗng = sạch."""
    return [d.strip() for d in van_ban.splitlines() if d.strip() and la_dong_thuong_mai(d)]


@dataclass(slots=True)
class KetQuaLoc:
    van_ban: str
    da_bo: list[str] = field(default_factory=list)
    item_codes: list[str] = field(default_factory=list)


def loc_van_ban(van_ban: str) -> KetQuaLoc:
    """Bỏ mọi dòng thương mại khỏi văn bản tài liệu (Docs, tệp văn bản)."""
    giu: list[str] = []
    bo: list[str] = []
    for dong in van_ban.splitlines():
        if dong.strip() and la_dong_thuong_mai(dong):
            bo.append(dong.strip())
        else:
            giu.append(dong)
    return KetQuaLoc(van_ban="\n".join(giu).strip(), da_bo=bo)


def loc_bang(ten_trang: str, hang: list[list[str]]) -> KetQuaLoc:
    """
    Bảng tính -> văn bản cho RAG, sau khi bỏ CỘT thương mại.

    Hàng đầu là tiêu đề. Mỗi hàng dữ liệu thành một đoạn "Tiêu đề: giá trị"
    — đoạn tự đứng được khi bị cắt rời, không như một dòng CSV mất tiêu đề.
    Sau khi bỏ cột, từng dòng vẫn qua `la_dong_thuong_mai` một lần nữa: ô
    "Ghi chú" viết "đang giảm còn 299k" không nằm trong cột nào tên "giá".
    """
    if not hang:
        return KetQuaLoc(van_ban="")
    tieu_de = [str(o).strip() for o in hang[0]]
    bo: list[str] = []
    giu_cot: list[int] = []
    cot_ma: list[int] = []
    for i, td in enumerate(tieu_de):
        if td and _COT_THUONG_MAI.match(td):
            bo.append(f"[{ten_trang}] cột '{td}'")
            continue
        giu_cot.append(i)
        if td and _COT_MA_HANG.match(td):
            cot_ma.append(i)
    doan: list[str] = []
    ma_hang: list[str] = []
    for h in hang[1:]:
        dong: list[str] = []
        for i in giu_cot:
            o = str(h[i]).strip() if i < len(h) else ""
            if not o:
                continue
            nhan = tieu_de[i] or f"Cột {i + 1}"
            cau = f"{nhan}: {o}"
            if la_dong_thuong_mai(cau):
                bo.append(f"[{ten_trang}] {cau}")
                continue
            dong.append(cau)
        for i in cot_ma:
            o = str(h[i]).strip() if i < len(h) else ""
            if o and o not in ma_hang:
                ma_hang.append(o)
        if dong:
            doan.append("\n".join(dong))
    van_ban = f"# {ten_trang}\n\n" + "\n\n".join(doan) if doan else ""
    return KetQuaLoc(van_ban=van_ban.strip(), da_bo=bo, item_codes=ma_hang)
