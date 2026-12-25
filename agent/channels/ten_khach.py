"""
Lấy tên thật của khách từ Meta, thay cho chữ "Khách" chung chung.

VÌ SAO CẦN
----------
Webhook Meta CHỈ gửi mã người dùng (PSID), không gửi tên. Muốn có tên phải
gọi Graph API riêng.

Người trực nhìn danh sách hội thoại thấy bốn dòng "Khách" thì không phân
biệt được ai với ai — phải mở từng cái ra đọc. Và gọi đúng tên khách là
khác biệt giữa một quầy dịch vụ và một cái máy.

VÌ SAO KHÔNG GỌI MỖI TIN
------------------------
Mỗi lượt gọi Graph là thêm một chặng mạng nằm trên đường trả lời khách, và
đốt hạn mức API. Tên người thì gần như không đổi — lấy một lần là đủ.
"""
from __future__ import annotations

from collections.abc import Mapping

# Những giá trị các adapter đặt khi chưa biết tên. Khớp bằng danh sách chứ
# không đoán theo tiền tố "Khách": khách tên thật là "Khách" (hiếm nhưng có)
# thì cũng chỉ tốn một lượt gọi thừa, không sai gì.
#
# MỘT danh sách cho cả hệ thống. Trước đây `identity.py` giữ bản riêng viết
# tay trong SQL, thiếu "Khách Facebook" — nên khách Messenger mà Graph hỏng
# một lần là tên thật trong hồ sơ bị "Khách Facebook" đè mất. Thêm adapter
# mới có tên mặc định mới thì thêm ĐÚNG MỘT chỗ ở đây (có test canh).
TEN_MAC_DINH = frozenset({
    "", "Khách", "Khách Zalo", "Khách Instagram", "Khách WhatsApp",
    "Khách Facebook", "Khách website", "Khách Telegram",
})

# Tên dự phòng của nhóm Zalo khi sidecar không lấy được tên thật. Dấu "…"
# làm nó khác hẳn mọi tên nhóm người ta đặt, để `la_ten_mac_dinh` nhận ra và
# không để nó đè tên thật đã biết.
TIEN_TO_NHOM_DU_PHONG = "Nhóm Zalo …"


# Cùng mẹo ấy cho nhóm Telegram không có tiêu đề (hiếm, nhưng Bot API cho phép).
TIEN_TO_NHOM_DU_PHONG_KHAC = ("Nhóm Telegram …",)


def ten_nhom_du_phong(thread_id: str, nen_tang: str = "Zalo") -> str:
    return f"Nhóm {nen_tang} …{str(thread_id)[-6:]}"


def la_ten_mac_dinh(ten: str | None) -> bool:
    """Tên này chỉ là chỗ giữ chỗ, không được đè lên một tên thật đã biết."""
    gon = str(ten or "").strip()
    return gon in TEN_MAC_DINH or gon.startswith((TIEN_TO_NHOM_DU_PHONG, *TIEN_TO_NHOM_DU_PHONG_KHAC))


def can_lay_ten(ten_hien_tai: str) -> bool:
    """Có cần gọi Graph để lấy tên không."""
    return str(ten_hien_tai or "").strip() in TEN_MAC_DINH


def ghep_ten(ho_so: Mapping[str, object]) -> str:
    """
    Lấy tên hiển thị của khách từ hồ sơ Graph trả về.

    ƯU TIÊN `name` — ĐÚNG TÊN FACEBOOK
    ----------------------------------
    `name` là tên khách tự đặt và Facebook đang hiển thị, đã xếp đúng thứ tự
    theo ngôn ngữ của họ. Dùng lại nó thì tên trong hội thoại khớp y hệt tên
    khách nhìn thấy trên Messenger — người trực đối chiếu được ngay.

    Tự ghép từ `first_name`/`last_name` là ta ĐOÁN quy ước đặt tên: người
    Việt đọc họ trước, người Mỹ đọc tên trước, và không ít người để cả biệt
    danh hoặc emoji trong `first_name`. Facebook đã giải quyết chuyện đó rồi.

    VẪN GIỮ ĐƯỜNG GHÉP LÀM DỰ PHÒNG
    -------------------------------
    Vài hồ sơ không trả `name` (tuỳ quyền đã cấp và loại tài khoản). Rơi về
    ghép tay theo thứ tự Việt Nam — họ trước — còn hơn để trống thành "Khách".

    TRẢ RỖNG KHI KHÔNG CÓ GÌ, KHÔNG TRẢ "Khách"
    -------------------------------------------
    Chỗ gọi sẽ giữ nguyên tên đang có. Trả một giá trị mặc định ở đây là ghi
    đè mất tên thật đã lấy được lần trước — Graph hỏng một lần là khách mất
    tên vĩnh viễn.
    """
    ten_fb = str(ho_so.get("name") or "").strip()
    if ten_fb:
        return ten_fb

    ten = str(ho_so.get("first_name") or "").strip()
    ho = str(ho_so.get("last_name") or "").strip()
    return " ".join(phan for phan in (ho, ten) if phan)


async def lam_giau_ten(adapter, messages: list) -> None:
    """
    Thay chữ "Khách" mặc định bằng tên thật, hỏi từ chính kênh đó.

    VÌ SAO Ở ĐƯỜNG WEBHOOK, KHÔNG PHẢI SAU
    --------------------------------------
    Làm sau khi tin đã vào InboxService thì hội thoại đã được tạo với tên
    mặc định, và sửa lại là thêm một đường ghi nữa — phức tạp hơn mà kết quả
    kém hơn.

    VÌ SAO CHỈ GỌI KHI TÊN CÒN MẶC ĐỊNH
    -----------------------------------
    Mỗi lượt hỏi là một chặng mạng nằm trên đường trả lời khách. Tên người
    gần như không đổi — lấy một lần là đủ.

    MỘT BẢN DÙNG CHUNG CHO MỌI KÊNH
    -------------------------------
    Trước đây hàm này nằm riêng trong đường webhook của Meta, nên Zalo OA
    không có — và khách Zalo OA hiện toàn "Khách" trên dashboard. Kênh nào
    có `lay_ten_khach()` thì được làm giàu; kênh nào không có thì bỏ qua,
    không cần sửa hàm này nữa.

    Hỏng thì im lặng bỏ qua: tên chỉ để hiển thị, tin nhắn mới là việc
    chính. `lay_ten_khach` của mỗi adapter đã tự nuốt lỗi và trả rỗng.
    """
    lay = getattr(adapter, "lay_ten_khach", None)
    if lay is None:
        return
    # Một khách gửi nhiều tin liền là chuyện thường; hỏi một lần cho mỗi
    # người thay vì mỗi tin.
    da_hoi: dict[str, str] = {}
    for msg in messages:
        if not can_lay_ten(getattr(msg, "customer_name", "")):
            continue
        ref = str(getattr(msg, "customer_ref", "") or "")
        if not ref:
            continue
        if ref not in da_hoi:
            da_hoi[ref] = await lay(ref)
        if da_hoi[ref]:
            msg.customer_name = da_hoi[ref]
