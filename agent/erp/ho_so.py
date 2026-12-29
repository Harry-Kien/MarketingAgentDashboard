"""
Nửa TƯ VẤN của sản phẩm: da phù hợp, thành phần, pH, số công bố…

VÌ SAO LÀ MODULE RIÊNG
----------------------
Trước đây chỗ đọc danh mục sống trong `tep.py`, và `cong.py` phải mượn hằng
số của `tep.py` để đọc nửa tư vấn.

Đó là một đảo ngược lớp: `Cong` là cái cổng TỔNG QUÁT, nó không được biết
adapter `tep` có tồn tại hay không. Cắm Odoo vào thì `tep` vẫn bị kéo theo,
chỉ vì nó tình cờ giữ hai hằng số ấy.

Tách ra đây thì cả hai bên cùng phụ thuộc vào một module trung lập, và
`Cong` gỡ được một trách nhiệm.

VÌ SAO NỬA NÀY KHÔNG NẰM TRONG ERP
----------------------------------
Đối chiếu 14 trường của bản ghi sản phẩm với những gì Odoo/ERPNext cho sẵn:
chín trường không tồn tại bên ERP — và chín trường đó chính là toàn bộ chất
tư vấn. ERP kế toán không phải chỗ chứa văn bản tư vấn, và để chúng ở đây
thì đổi ERP không mất gì.
"""
from __future__ import annotations

import json
import logging
import pathlib

from agent.commerce import bang_san_pham

log = logging.getLogger(__name__)


async def doc_danh_muc(tep: pathlib.Path | None = None) -> dict:
    """
    Danh mục đầy đủ: từ `tep` nếu nơi gọi chỉ đích danh, không thì từ CSDL.

    Bỏ qua `tep` khi nó KHÔNG tồn tại là có chủ ý: đó là đường lui về danh mục
    của cửa hàng. Lỗi đọc thì NÉM — xem đầu `tep.py`.
    """
    if tep is not None and tep.exists():
        return json.loads(tep.read_text(encoding="utf-8"))
    return await bang_san_pham.doc()


def du_tu_van(sp: dict) -> bool:
    """Có căn cứ để AI CHỦ ĐỘNG khuyên khách dùng hay chưa.

    Chỉ có tên và giá thì trả lời giá được, nhưng đem khuyên là đoán công dụng
    từ cái tên.
    """
    return any(sp.get(k) for k in ("da_phu_hop", "van_de_ho_tro", "thanh_phan_chinh"))


async def doc(uu_tien: pathlib.Path | None = None) -> tuple[dict[str, dict], list]:
    """Trả `({mã: hồ sơ tư vấn}, đơn hàng mẫu)`.

    Đọc hỏng thì trả rỗng chứ không ném: thiếu nửa tư vấn làm agent nghèo
    đi, nhưng KHÔNG làm nó nói sai giá hay tồn kho. Hai mức nghiêm trọng
    khác nhau nên xử lý khác nhau — đường ĐỌC danh mục thì ném (xem
    `tep.py`), đường đọc hồ sơ thì chịu, và để lại một dòng nhật ký.
    """
    try:
        data = await doc_danh_muc(uu_tien)
        return ({sp["ma"]: sp for sp in data.get("san_pham", []) if sp.get("ma")},
                data.get("don_hang", []))
    except Exception as exc:  # noqa: BLE001
        log.warning("Không đọc được nửa tư vấn của danh mục: %s", type(exc).__name__)
        return {}, []
