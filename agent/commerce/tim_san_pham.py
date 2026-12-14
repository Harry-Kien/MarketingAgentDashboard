"""
So khớp tên sản phẩm khách gõ với danh mục — hàm thuần, không đọc gì.

Bộ công cụ AI và phòng thử dùng CHUNG một cách chấm điểm: lệch nhau là phòng
thử nhận một sản phẩm mà bản thật từ chối.
"""
from __future__ import annotations

import unicodedata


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
