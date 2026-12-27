"""
Chọn biến thể giao diện dashboard theo chế độ kho — hàm thuần, không HTTP.

Dashboard có HAI biến thể đi kèm hai gói JavaScript:

    index.html          + app.js           mặc định: kho Postgres của hệ thống
    index-erpnext.html  + app-erpnext.js   cửa hàng dùng ERPNext làm nguồn kho

VÌ SAO KHÔNG GỘP LÀM MỘT
------------------------
Màn Đơn / Kho của hai chế độ gọi hai bộ API khác nhau, và bộ API của ERPNext
trả 503 khi cửa hàng không dùng ERPNext. Hai bộ mã lại khai trùng tên hàm
toàn cục (`loadOrders`, `loadKho`...), nên nối chung một tệp là bộ sau lặng lẽ
đè bộ trước. Xem `scripts/development/dong_goi_dashboard.py`.

VÌ SAO CHỈ ĐỔI TRANG GỐC, KHÔNG ĐỔI `app.js`
-------------------------------------------
Máy chủ chỉ quyết MỘT thứ: yêu cầu trang gốc nhận tệp HTML nào. Trang ấy tự
nạp đúng gói của nó bằng tên riêng (`/app.js` hoặc `/app-erpnext.js`). Phương
án kia — phục vụ gói ERPNext dưới cùng tên `/app.js` — có hai chỗ hỏng im
lặng:

  · HTML và JS là hai yêu cầu rời. Chế độ đổi giữa hai yêu cầu ấy thì trình
    duyệt ghép khung của biến thể này với mã của biến thể kia: nút bấm chết,
    không lỗi nào báo.
  · Mọi bộ đệm khoá theo URL (trình duyệt, proxy, tunnel) thấy MỘT địa chỉ
    mang HAI nội dung. `_GiaoDienLuonHoiLai` buộc trình duyệt hỏi lại, nhưng
    bộ đệm trung gian thì không ai buộc được.

Tách tên thì mỗi URL chỉ có đúng một nội dung; thứ duy nhất đổi theo chế độ
là trang gốc, vốn luôn được hỏi lại (`Cache-Control: no-cache` + ETag khác
nhau giữa hai tệp).

VÌ SAO QUYẾT THEO TỪNG YÊU CẦU
------------------------------
`ERP_LOAI` đổi được lúc đang chạy (cấu hình động trên dashboard). Chốt lúc
khởi động thì đổi chế độ xong phải khởi động lại máy chủ mới thấy màn hình
đúng — và trong lúc chưa khởi động lại, giao diện gọi bộ API đã bị khoá.

Mô-đun này cố ý KHÔNG đọc cấu hình: nơi gọi (`agent/main.py`) truyền vào kết
quả của `agent.commerce.kho.la_che_do_single_sor_erpnext()` — đúng cái chốt
mà tầng API dùng để mở/khoá bộ route ERPNext, để giao diện và máy chủ không
bao giờ trả lời khác nhau cho câu "cửa hàng này có dùng ERPNext không".
"""
from __future__ import annotations

TRANG_MAC_DINH = "index.html"
TRANG_ERPNEXT = "index-erpnext.html"

# `StaticFiles.get_path` chuẩn hoá đường dẫn gốc "/" thành "."; chuỗi rỗng để
# phòng phiên bản Starlette khác.
_TRANG_GOC = frozenset({"", ".", TRANG_MAC_DINH, TRANG_ERPNEXT})


def trang_goc(dung_erpnext: bool) -> str:
    """Tên tệp HTML của trang gốc ứng với chế độ hiện tại."""
    return TRANG_ERPNEXT if dung_erpnext else TRANG_MAC_DINH


def chon_tep(duong: str, dung_erpnext: bool) -> str:
    """
    Đổi đường dẫn tệp tĩnh được xin thành tệp thực sự phục vụ.

    Chỉ trang gốc đổi theo chế độ. Gọi thẳng tên biến thể KIA cũng trả biến
    thể của chế độ hiện tại: một dấu trang cũ tới `/index-erpnext.html` sau khi
    cửa hàng quay về kho Postgres không được dựng lên màn hình mà mọi nút đều
    nhận 503. Mọi tệp khác (`app.js`, `app-erpnext.js`, `app.css`...) giữ
    nguyên — xem lý do ở đầu tệp.
    """
    return trang_goc(dung_erpnext) if duong in _TRANG_GOC else duong
