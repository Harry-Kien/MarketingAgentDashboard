"""Danh mục dùng chung cho AI và nhân viên; miền thương mại không phụ thuộc AI tools."""
import json
from agent.config import ROOT, settings

CATALOG_PATH = ROOT / "data" / "catalog.json"
CATALOG_MAU = ROOT / "data" / "catalog.example.json"

def doc_tu_tep(duong_that=CATALOG_PATH, duong_mau=CATALOG_MAU) -> dict:
    """
    Danh mục sản phẩm. Ưu tiên dữ liệu thật, không có thì dùng bản mẫu.

    Bản mẫu đi kèm repo để máy vừa clone về chạy được ngay: thiếu danh mục
    thì mọi tool tra cứu trả rỗng, agent không nói được giá nào và chuyển hết
    cho người — đúng thiết kế nhưng vô dụng, mà người mới cài thì tưởng hệ
    thống hỏng. Dữ liệu thật đặt ở `catalog.json`, file đó không lên repo.
    """
    duong_dan = duong_that if duong_that.exists() else duong_mau
    if not duong_dan.exists():
        return {"san_pham": [], "don_hang": []}
    return json.loads(duong_dan.read_text(encoding="utf-8"))


def dung_erp_ngoai() -> bool:
    """
    Tồn và giá có đang do một ERP NGOÀI (ERPNext, Odoo) giữ không.

    Chế độ `tep` thì không: cổng `tep` đáp bằng `ton_kho` TĨNH trong tệp danh
    mục, còn số sống nằm ở bảng `ton_kho` — nên ở chế độ ấy không lối tạo đơn
    nào được hỏi tồn qua cổng, mà để `kho.giu_hang` (khoá dòng) quyết.

    MỘT chỗ hỏi cho cả lối AI lẫn lối thủ công. Trước bản này chỉ lối thủ
    công biết bỏ cổng: AI vừa tư vấn "còn hàng" bằng số CSDL thì chính công
    cụ lên đơn của nó báo "hết hàng" bằng số trong tệp.
    """
    return (settings.erp_loai or "tep").strip().lower() != "tep"


async def lay_song(*, doc_du_phong=doc_tu_tep) -> dict:
    """
    Danh mục kèm TỒN KHO SỐNG từ bảng `ton_kho`.

    File JSON giữ dữ liệu tham chiếu (tên, giá, thành phần) vốn ít đổi.
    Số tồn thì đổi mỗi lần bán, nên nó nằm trong CSDL và được chồng lên ở
    đây. Không chồng thì agent đọc con số của ngày file được viết ra và
    xác nhận đơn cho món đã hết từ lâu.

    Hỏng đường CSDL thì rơi về số trong file — thà cũ còn hơn không có gì,
    và chốt tồn kho lúc chốt đơn vẫn chặn được bán quá.
    """
    from agent.commerce import kho
    from agent.erp import nha_may
    from agent.erp.hop_dong import LoiERP

    # CHỈ khi cửa hàng dùng ERPNext làm nguồn duy nhất (Single SoR): đọc
    # thẳng qua cổng và ĐỂ LỖI NỔI LÊN. Không lui về tệp, không chồng bảng
    # `ton_kho` — ở chế độ ấy tệp là ảnh chụp cũ, đem ra tư vấn là báo giá và
    # tồn của một ngày khác. Chỗ gọi (công cụ của AI) tự đổi lỗi thành "chưa
    # tra được, chuyển nhân viên". Mọi chế độ còn lại đi tiếp đường mặc định
    # ở dưới: kho PostgreSQL + `catalog.json`, thiếu thì bản `.example`.
    if kho.la_che_do_single_sor_erpnext():
        await nha_may.dong_bo_neu_can()
        return await nha_may.cong().danh_muc()

    try:
        data = await nha_may.cong().danh_muc()
    except LoiERP:
        # Cổng hỏng hoàn toàn thì rơi về file. Ở ĐÂY thì được, vì đây là nửa
        # tham chiếu (tên, thành phần) — giá và tồn đã bị cổng chặn ở tầng
        # dưới nếu quá hạn mà gọi không được, nên không có số cũ nào lọt lên.
        data = doc_du_phong()
    # CHỈ chồng tồn kho nội bộ khi nguồn là TỆP.
    #
    # Với nguồn `tep`, bảng `ton_kho` chính là số sống — file JSON chỉ giữ
    # con số của ngày ai đó sửa nó.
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
