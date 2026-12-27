"""
Chốt chế độ cho bộ route thương mại của luồng "ERPNext là nguồn duy nhất".

VÌ SAO LÀ MỘT CHỐT Ở CỬA ROUTER
-------------------------------
Kho Postgres là chế độ mặc định của hệ thống; `/api/kho-quan-tri/*` và
`/api/don-hang-thuong-mai/*` chỉ có nghĩa khi cửa hàng dùng ERPNext. Dựa vào
việc thân nghiệp vụ "rồi sẽ gọi `lay_nguon_erpnext_v2()`" là cơ chế hỏng-MỞ:
route nào ghi trước khi hỏi ERP — hoặc không hỏi ERP — thì chạy được trên
đơn của kho Postgres. Đã có ba route như thế (huỷ đơn gọi hãng huỷ vận đơn
thật rồi mới vấp 503; ghi nhận thanh toán ghi đè `so_tien_da_thu`; tra cứu
vận đơn đổi trạng thái giao mà không chạy hậu kỳ).

Gắn ở `APIRouter(dependencies=[...])` thì route thêm sau tự được khoá, và
chốt chạy TRƯỚC xác thực lẫn mọi phụ thuộc đọc CSDL — không lệnh ghi nào kịp
xảy ra. Có test canh cả hai điều ấy
(`tests/unit/commerce/test_route_erpnext_khoa_o_che_do_mac_dinh.py`).

VÌ SAO KHÔNG ĐỒNG BỘ CẤU HÌNH TỪ CSDL Ở ĐÂY
-------------------------------------------
`ERP_LOAI` không phải khoá cấu hình động: nó chỉ đổi khi khởi động lại. Chốt
đọc đúng cái `agent/giao_dien.py` đọc để chọn biến thể dashboard, nên giao
diện và máy chủ không bao giờ trả lời khác nhau cho câu "cửa hàng này có
dùng ERPNext không".
"""
from __future__ import annotations

from fastapi import HTTPException

from agent.commerce import kho

MA_LOI = "ERPNEXT_MODE_REQUIRED"


def can_che_do_erpnext() -> None:
    """Ném 503 khi cửa hàng không dùng ERPNext. Không đọc CSDL, không gọi mạng."""
    if kho.la_che_do_single_sor_erpnext():
        return
    raise HTTPException(
        status_code=503,
        detail={
            "ok": False,
            "ma_http": 503,
            "ma_loi": MA_LOI,
            "thong_diep": (
                "Chức năng này chỉ dùng khi cửa hàng lấy ERPNext làm nguồn kho và đơn hàng. "
                "Cửa hàng đang dùng kho của hệ thống: thao tác ở màn Đơn hàng / Kho."
            ),
            "trang_thai_giao_dich": "tu_choi_hoac_loi",
            "chi_tiet": {},
        },
    )
