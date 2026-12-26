"""
So khớp tên sản phẩm khách gõ với danh mục — hàm thuần, không đọc gì.

Bộ công cụ AI và phòng thử dùng CHUNG một cách chấm điểm: lệch nhau là phòng
thử nhận một sản phẩm mà bản thật từ chối.
"""
from __future__ import annotations

import unicodedata
from typing import Any


def _norm(s: str) -> str:
    """
    Chuẩn hoá để so khớp: bỏ dấu tiếng Việt.

    Khách Việt rất hay gõ không dấu ("combo phuc hoi da yeu"). Nếu so khớp
    có phân biệt dấu thì agent sẽ báo "không tìm thấy" cho sản phẩm có thật
    — mất đơn vì lý do hoàn toàn kỹ thuật.
    """
    # pyrefly: ignore[unnecessary-type-conversion]
    text = unicodedata.normalize("NFD", str(s).lower())
    text = "".join(ch for ch in text if unicodedata.category(ch) != "Mn")
    return " ".join(text.replace("đ", "d").split())


# Từ có ở mọi sản phẩm nên không giúp phân biệt.
_STOPWORDS = {"aurora", "skin", "cua", "của", "cai", "cái", "loai", "loại", "san", "sản", "pham", "phẩm"}


def _score(query: str, product: dict) -> float:
    """
    Chấm độ khớp bằng tỉ lệ từ trùng, rồi chọn CAO NHẤT.

    Không được lấy cái đầu tiên khớp một phần: mọi sản phẩm đều chứa
    'Aurora' nên khớp lỏng sẽ trả nhầm sản phẩm — tức agent báo giá món
    khác. Đó là lỗi tệ hơn nhiều so với trả lời không tìm thấy.
    """
    # Tự chuẩn hoá thay vì tin người gọi đã làm. Trước đây hàm ngầm đòi
    # tham số đã qua _norm; gọi bằng chuỗi thô thì nó IM LẶNG trả điểm sai
    # chứ không báo lỗi — loại phụ thuộc ẩn dễ gây trả nhầm sản phẩm nhất.
    # _norm là luỹ đẳng nên gọi hai lần vô hại.
    query = _norm(query)
    hay = _norm(product.get("ten", "")) + " " + _norm(product.get("ma", ""))
    hay_words = set(hay.split())
    q_words = [w for w in query.split() if len(w) > 1 and w not in _STOPWORDS]
    if not q_words:
        return 0.0
    if query and query in hay:
        return 1.0
    return sum(1 for w in q_words if w in hay_words) / len(q_words)


# Dưới mức này là khách nói tới thứ không có trong danh mục, không phải "mơ hồ".
NGUONG_KHOP = 0.5


def chon_san_pham(query: str, products: list[dict]) -> tuple[dict | None, list[dict]]:
    """
    Chọn ĐÚNG MỘT sản phẩm cho cái tên khách gõ — hoặc không chọn gì.

    Trả `(sản phẩm, [])` khi chắc, `(None, [ứng viên...])` khi MƠ HỒ (nhiều món
    cùng điểm cao nhất, theo thứ tự danh mục), `(None, [])` khi không khớp gì.

    VÌ SAO KHÔNG LẤY MÓN ĐIỂM CAO NHẤT ĐỨNG ĐẦU
    -------------------------------------------
    `_score` cho 1.0 hễ câu hỏi là chuỗi con của tên, nên "kem tẩy lông" được
    1.0 với cả bốn loại kem tẩy lông giá khác nhau. Lấy món đứng đầu là để
    THỨ TỰ TRONG TỆP DANH MỤC quyết định khách mua gì: báo nhầm giá, gửi nhầm
    ảnh, và ở `tao_don_hang` là chốt nhầm món, nhầm tiền — không lỗi, không
    nhật ký, vì với mã thì mọi thứ đều "khớp".

    Hoà điểm chỉ được phá bằng một bằng chứng KHÔNG phụ thuộc thứ tự: đúng một
    món có tên hoặc mã (đã chuẩn hoá) BẰNG ĐÚNG câu hỏi. Thiếu luật này thì món
    tên ngắn ("Kem tẩy lông") không bao giờ gọi được khi có món tên dài chứa
    nó — gõ đúng từng chữ vẫn bị hỏi lại, mãi mãi.

    MỘT hàm cho mọi công cụ nhận tên sản phẩm từ model. Trước bản này mỗi công
    cụ tự xếp hạng lấy, và chỉ `tra_cuu_san_pham` xét hoà điểm (lại chỉ xét
    dưới 1.0) — ba bản sao của một luật, lệch nhau đúng ở chỗ tốn tiền nhất.
    """
    q = _norm(query)
    cham = [(_score(q, sp), sp) for sp in products]
    cao_nhat = max((diem for diem, _ in cham), default=0.0)
    if cao_nhat < NGUONG_KHOP:
        return None, []
    dung_dau = [sp for diem, sp in cham if diem == cao_nhat]
    if len(dung_dau) == 1:
        return dung_dau[0], []
    chinh_xac = [
        sp for sp in dung_dau
        if q in (_norm(sp.get("ten") or ""), _norm(sp.get("ma") or ""))
    ]
    if len(chinh_xac) == 1:
        return chinh_xac[0], []
    return None, dung_dau


# Tên một chữ ("kem") có thể khớp nửa danh mục. Đổ hết vào kết quả công cụ là
# nhồi danh mục vào ngữ cảnh model ở mỗi lượt hỏi lại; `so_ung_vien` giữ con số
# thật để model không nói "bên em có 8 loại" khi thật ra có 20.
UNG_VIEN_TOI_DA = 8


def ung_vien_cho_model(ung_vien: list[dict]) -> dict:
    """
    Ứng viên của một cái tên mơ hồ, kèm GIÁ THẬT từ danh mục.

    Có giá để model hỏi lại được một câu có căn cứ ("loại A giá X, loại B giá
    Y, chị lấy loại nào") thay vì tự nhớ giá. Có mã để vòng hỏi lại khép được
    cả khi hai món trùng tên: gọi lại bằng mã là khớp chính xác đúng một món.
    """
    return {
        "ung_vien": [
            {"ma": p.get("ma"), "ten": p.get("ten"), "gia": p.get("gia")}
            for p in ung_vien[:UNG_VIEN_TOI_DA]
        ],
        "so_ung_vien": len(ung_vien),
    }


def so_luong_dat(tho: Any) -> int | None:
    """
    Số lượng đặt nếu là số NGUYÊN DƯƠNG, ngược lại None. Không ném, không đoán.

    Bản trước viết `max(1, int(tho or 1))`: chuỗi lạ làm cả lượt AI nổ
    `ValueError`, còn 0, số âm và ô trống lặng lẽ thành 1 — một đơn một chai,
    có mã đơn, có trừ kho, cho một số lượng khách chưa hề nói. `bool` bị loại
    riêng vì `True == 1` trong Python; 2.0 và "3" được nhận vì model hay viết
    số nguyên ở hai dạng ấy.
    """
    if isinstance(tho, bool):
        return None
    if isinstance(tho, int):
        return tho if tho > 0 else None
    if isinstance(tho, float):
        return int(tho) if tho.is_integer() and tho > 0 else None
    if isinstance(tho, str):
        chu = tho.strip()
        # `isdecimal()` nhận cả chữ số ngoài ASCII (như "٣"); `isascii()` chặn chúng.
        return int(chu) if chu.isascii() and chu.isdecimal() and int(chu) > 0 else None
    return None
