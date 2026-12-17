"""
Luật nền của công việc mà mọi bước đều dựa vào: việc nào còn mở, ai được
thấy, và ghi ngữ cảnh cho lịch sử.

Nằm dưới cả `cong_viec` (tạo việc, rồi gọi bộ phân công) lẫn `giao_viec`
(phân công, đọc luật của việc) — để hai module ấy không nhập vòng lẫn nhau.
"""
from __future__ import annotations

from typing import Any


CHUA_XONG = ("moi", "dang_lam")


# Hai CTE dùng chung cho "ai làm được / ai điều phối được việc $1": `viec`
# (hội thoại, kênh của việc) và `quyen` (quyền HIỆU LỰC của từng người không
# bị khoá — vai trò đang dùng, Quản trị có mọi quyền, cùng luật với
# `thong_bao_noi_bo._SQL_CO_QUYEN`). Một bản cho cả phân công tự động lẫn
# chuông người điều phối: hai bản là hai luật "ai thấy được việc này" lệch nhau.
SQL_VIEC_VA_QUYEN = """
    WITH viec AS (
        SELECT v.conversation_id, c.account_id
        FROM cong_viec v LEFT JOIN conversations c ON c.id = v.conversation_id
        WHERE v.id = $1
    ), quyen AS (
        SELECT n.id,
               coalesce(bool_or(vq.quyen = 'cong_viec.doc' OR vt.qt), false) AS doc,
               coalesce(bool_or(vq.quyen = 'cong_viec.sua' OR vt.qt), false) AS sua,
               coalesce(bool_or(vq.quyen = 'cong_viec.giao' OR vt.qt), false) AS giao,
               coalesce(bool_or(vq.quyen IN ('hoi_thoai.xem_tat_ca', 'cong_viec.xem_tat_ca')
                                OR vt.qt), false) AS moi_kenh
        FROM nguoi_dung n
        JOIN nguoi_dung_vai_tro x ON x.nguoi_dung_id = n.id
        JOIN (SELECT id, (he_thong AND ten = 'Quản trị') AS qt FROM vai_tro
              WHERE dang_dung) vt ON vt.id = x.vai_tro_id
        LEFT JOIN vai_tro_quyen vq ON vq.vai_tro_id = vt.id
        WHERE NOT n.khoa
        GROUP BY n.id
    )
"""


# Người này thấy được việc gắn hội thoại của kênh ấy không (dùng sau hai CTE).
SQL_CUNG_KENH = (
    "(viec.conversation_id IS NULL OR q.moi_kenh OR EXISTS ("
    " SELECT 1 FROM account_memberships m"
    " WHERE m.user_id = q.id AND m.account_id = viec.account_id))"
)


async def dat_ngu_canh(conn: Any, *, nguoi_id: Any = None, ghi_chu: str = "",
                       tu_dong_giao: bool = False) -> None:
    """
    Nói cho trigger lịch sử (0061) AI vừa làm và VÌ SAO, cho đúng giao dịch này.

    `set_config(..., true)` = chỉ sống tới hết giao dịch, nên PHẢI gọi trong
    `conn.transaction()`. Gọi ngoài giao dịch thì biến chết ngay sau câu
    SELECT này, câu UPDATE sau đó ghi lịch sử với người thao tác "hệ thống"
    — sai mà không lỗi. Nên hàm này tự kiểm và NỔ.
    """
    if not conn.is_in_transaction():
        raise RuntimeError("dat_ngu_canh phải chạy trong conn.transaction()")
    await conn.execute(
        "SELECT set_config('cong_viec.nguoi_id', $1, true), "
        "       set_config('cong_viec.ghi_chu', $2, true), "
        "       set_config('cong_viec.tu_dong_giao', $3, true)",
        str(nguoi_id) if nguoi_id else "", (ghi_chu or "")[:2000],
        "1" if tu_dong_giao else "")
