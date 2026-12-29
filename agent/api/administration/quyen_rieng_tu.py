"""
Trang quyền riêng tư CÔNG KHAI của cửa hàng: `/quyen-rieng-tu`.

Meta đòi một URL chính sách và một URL hướng dẫn xoá dữ liệu mới duyệt ứng
dụng; cửa hàng tự viết thì hay chép mẫu, hứa điều hệ thống không làm. Trang
này chỉ nói điều mã đang làm, và lấy thời hạn từ cấu hình ĐANG CHẠY.

Đây là bản khởi đầu, không thay luật sư: cửa hàng có trang riêng thì khai
trang ấy với Meta.
"""
from __future__ import annotations

from html import escape

from fastapi import APIRouter
from fastapi.responses import HTMLResponse

from agent.ai_agent import tools
from agent.config import settings
from agent.omnichannel.media import media

router = APIRouter(tags=["quyen-rieng-tu"])

_KIEU = """
body{max-width:44rem;margin:0 auto;padding:2rem 1.25rem 4rem;font:1rem/1.65 system-ui,sans-serif;
color:#1f2430;background:#fff}h1{font-size:1.7rem;line-height:1.25}h2{font-size:1.15rem;margin-top:2rem}
li{margin:.35rem 0}@media(prefers-color-scheme:dark){body{color:#e6e8ee;background:#14161c}}
"""


def _trang() -> str:
    ten = escape(tools.ten_thuong_hieu())
    lien_he = escape(settings.lien_he_rieng_tu.strip())
    # Cùng phép `max(1, …)` với vòng dọn (du_lieu_ca_nhan.don_theo_thoi_han).
    ngay = max(1, int(settings.luu_hoi_thoai_ngay))
    if settings.tu_dong_don_du_lieu:
        giu = f"Hội thoại và hồ sơ khách không còn hoạt động được tự xoá hoặc ẩn danh sau {ngay} ngày."
    else:
        giu = ("Hệ thống không tự xoá hội thoại; cửa hàng xoá theo định kỳ của mình "
               "hoặc khi bạn yêu cầu.")
    gap = "nhắn cho cửa hàng ngay trong cuộc trò chuyện bạn đang dùng"
    if lien_he:
        gap += f", hoặc liên hệ {lien_he}"
    return f"""<!doctype html>
<html lang="vi"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Quyền riêng tư — {ten}</title><style>{_KIEU}</style></head><body>
<h1>Quyền riêng tư khi nhắn tin với {ten}</h1>
<p>Trang này nói cửa hàng lưu gì khi bạn nhắn tin, dùng vào việc gì và cách yêu cầu xoá.</p>
<h2>Dữ liệu được lưu</h2>
<ul><li>Tên hiển thị và mã người dùng do nền tảng nhắn tin (Facebook, Instagram, WhatsApp, Zalo,
Telegram hoặc khung chat trên web) cung cấp.</li>
<li>Nội dung tin nhắn, ảnh và tệp bạn gửi.</li>
<li>Số điện thoại, địa chỉ và thông tin đơn hàng khi bạn đặt mua.</li></ul>
<h2>Dùng vào việc gì</h2>
<p>Trả lời câu hỏi, tư vấn sản phẩm, lên đơn, giao hàng và xử lý đổi trả.</p>
<h2>Trợ lý AI và bên xử lý khác</h2>
<p>Một phần tin nhắn do trợ lý AI trả lời. Nội dung trò chuyện, kể cả ảnh, được gửi tới nhà cung
cấp mô hình AI, có thể đặt máy chủ ngoài Việt Nam; số điện thoại và email được che trước khi gửi.
Bạn có thể yêu cầu gặp nhân viên bất cứ lúc nào. Thông tin giao hàng được chuyển cho hãng vận chuyển.</p>
<h2>Giữ trong bao lâu</h2>
<p>{giu} Ảnh và tệp bạn gửi được giữ {media.luu_ngay()} ngày. Chứng từ đơn hàng phải giữ tối thiểu
10 năm theo Luật Kế toán.</p>
<h2 id="xoa-du-lieu">Xem, sửa hoặc xoá dữ liệu của bạn</h2>
<p>Hãy {gap}, ghi rõ yêu cầu và số điện thoại đã dùng. Cửa hàng xác minh rồi xoá hội thoại và hồ sơ
của bạn. Đơn hàng không xoá được vì là chứng từ kế toán, nhưng tên, số điện thoại và địa chỉ trên đơn
được thay bằng dấu ẩn danh.</p>
</body></html>"""


# Ngoài `/api` nên không qua chốt đăng nhập — có chủ ý: người duyệt của Meta
# và khách của shop không có tài khoản. Trang không chạm dữ liệu khách nào.
@router.get("/quyen-rieng-tu", response_class=HTMLResponse, include_in_schema=False)
async def quyen_rieng_tu() -> HTMLResponse:
    await tools.ten_thuong_hieu_moi()
    return HTMLResponse(_trang())
