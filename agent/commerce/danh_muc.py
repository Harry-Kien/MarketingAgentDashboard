"""Danh mục dùng chung cho AI và nhân viên; miền thương mại không phụ thuộc AI tools."""
from agent.commerce import bang_san_pham
from agent.config import settings


def dung_erp_ngoai() -> bool:
    """
    Tồn và giá có đang do một ERP NGOÀI (ERPNext, Odoo) giữ không.

    Chế độ `tep` thì không: cổng `tep` đáp bằng `ton_kho` TĨNH của danh mục,
    còn số sống nằm ở bảng `ton_kho` — nên ở chế độ ấy không lối tạo đơn
    nào được hỏi tồn qua cổng, mà để `kho.giu_hang` (khoá dòng) quyết.

    MỘT chỗ hỏi cho cả lối AI lẫn lối thủ công. Trước bản này chỉ lối thủ
    công biết bỏ cổng: AI vừa tư vấn "còn hàng" bằng số CSDL thì chính công
    cụ lên đơn của nó báo "hết hàng" bằng số trong tệp.
    """
    return (settings.erp_loai or "tep").strip().lower() != "tep"


async def lay_song(*, doc_du_phong=bang_san_pham.doc) -> dict:
    """
    Danh mục kèm TỒN KHO SỐNG từ bảng `ton_kho`.

    Bảng `san_pham_nha` giữ dữ liệu tham chiếu (tên, giá, thành phần) vốn ít
    đổi. Số tồn đổi mỗi lần bán nên nằm riêng ở `ton_kho`, chồng lên ở đây.
    Không chồng thì agent đọc con số của ngày món được nhập và xác nhận đơn
    cho món đã hết từ lâu.
    """
    from agent.commerce import kho
    from agent.erp import nha_may
    from agent.erp.hop_dong import LoiERP

    # CHỈ khi cửa hàng dùng ERPNext làm nguồn duy nhất (Single SoR): đọc
    # thẳng qua cổng và ĐỂ LỖI NỔI LÊN. Không lui về danh mục của hệ thống,
    # không chồng bảng `ton_kho` — ở chế độ ấy chúng là ảnh chụp cũ, đem ra tư vấn là báo giá và
    # tồn của một ngày khác. Chỗ gọi (công cụ của AI) tự đổi lỗi thành "chưa
    # tra được, chuyển nhân viên". Mọi chế độ còn lại đi tiếp đường mặc định
    # ở dưới: danh mục và kho trong PostgreSQL, chưa có thì hàng mẫu.
    if kho.la_che_do_single_sor_erpnext():
        await nha_may.dong_bo_neu_can()
        return await nha_may.cong().danh_muc()

    try:
        data = await nha_may.cong().danh_muc()
    except LoiERP:
        if not dung_erp_ngoai():
            # Nguồn chính là CSDL của ta: không còn nơi nào khác để lui về.
            raise
        # Cổng ERP hỏng hoàn toàn thì rơi về danh mục trong hệ thống. Ở ĐÂY thì
        # được, vì đây là nửa tham chiếu (tên, thành phần) — giá và tồn đã bị cổng chặn ở tầng
        # dưới nếu quá hạn mà gọi không được, nên không có số cũ nào lọt lên.
        data = await doc_du_phong()
    # CHỈ chồng tồn kho nội bộ khi nguồn là danh mục của hệ thống.
    #
    # Với nguồn `tep`, bảng `ton_kho` chính là số sống — danh mục chỉ giữ
    # con số của ngày món được nhập.
    #
    # Với ERP thật thì ngược hẳn: ERP là SỔ CÁI, và bảng nội bộ chỉ còn vai
    # giữ chỗ tạm (thiết kế mục 7.2). Chồng nó lên là xoá mất số vừa lấy về
    # từ ERP — và lỗi đó không nổ, nó LỆCH: agent tư vấn bằng số nội bộ rồi
    # chốt đơn bằng số ERP, nên khách xác nhận xong mới bị báo hết hàng.
    if dung_erp_ngoai():
        return data

    try:
        song = await kho.lay_tat_ca()
    except Exception:  # noqa: BLE001
        return data
    if song:
        for sp in data.get("san_pham", []):
            if sp.get("ma") in song:
                sp["ton_kho"] = song[sp["ma"]]
    return data
