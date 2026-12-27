"""
Điểm đăng ký để tầng thương mại gọi được "huỷ vận đơn ở hãng" mà không nhập
`agent.shipping.service`.

VÌ SAO PHẢI ĐẢO CHIỀU
---------------------
Vận chuyển đứng TRÊN thương mại: giao thành công thì `agent.shipping` gọi
`ban_giao_xuat_kho`, ghi nhận COD, dùng chung các chốt quyền của đơn. Nhưng huỷ
một đơn đã có vận đơn lại buộc thương mại gọi ngược lên: phải huỷ vận đơn ở
hãng TRƯỚC rồi mới huỷ đơn trên ERPNext. Viết `from agent.shipping import
service` trong `huy_don_truoc_ban_giao` là hai phân hệ nhập lẫn nhau — vòng phụ
thuộc mà `tests/unit/architecture/test_ranh_gioi_phu_thuoc.py` cấm, kể cả khi
giấu trong thân hàm. Ở đây phía vận chuyển TỰ ĐĂNG KÝ hàm của mình lúc được
nạp; thương mại chỉ biết tới mô-đun lá này.

VÌ SAO THIẾU ĐĂNG KÝ THÌ NỔ, KHÔNG BỎ QUA
-----------------------------------------
Bỏ qua bước này là huỷ đơn trên ERPNext trong khi hãng vẫn tới lấy hàng: kho đã
nhả giữ chỗ, shipper vẫn nhận kiện, không ai biết. `lay_ham_huy_van_don_o_hang`
được gọi NGAY TRONG giao dịch khoá đơn, trước khi ghi trạng thái
`cancel_pending` — thiếu đăng ký thì `RuntimeError` làm cả giao dịch lùi lại,
đơn và vận đơn còn nguyên.

Ai đăng ký: `agent/shipping/service.py`, ở cuối tệp. `agent/shipping/__init__.py`
nạp `service`, nên bất kỳ ai đã nhập một mô-đun trong `agent.shipping` đều đã
đăng ký xong; `agent.main` nạp nó qua các router. Có test canh ở
`tests/unit/architecture/test_ranh_gioi_phu_thuoc.py`.
"""
from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any

HamHuyVanDonOHang = Callable[..., Awaitable[dict[str, Any]]]

_HAM_HUY_VAN_DON_O_HANG: HamHuyVanDonOHang | None = None


def dang_ky_huy_van_don_o_hang(ham: HamHuyVanDonOHang) -> None:
    """Phía vận chuyển trao hàm huỷ vận đơn ở hãng (cùng chữ ký `goi_hang_huy_van_don_truoc_huy_don`)."""
    global _HAM_HUY_VAN_DON_O_HANG
    _HAM_HUY_VAN_DON_O_HANG = ham


def lay_ham_huy_van_don_o_hang() -> HamHuyVanDonOHang:
    """Hàm đã đăng ký; chưa ai đăng ký thì NỔ — không bao giờ trả một hàm rỗng."""
    if _HAM_HUY_VAN_DON_O_HANG is None:
        raise RuntimeError(
            "THIEU_DANG_KY_CONG_VAN_CHUYEN: chưa có hàm huỷ vận đơn ở hãng — "
            "`agent.shipping.service` chưa được nạp. Không huỷ đơn có vận đơn khi "
            "chưa huỷ được vận đơn ở hãng; nhập `agent.shipping.service` ở điểm vào của tiến trình."
        )
    return _HAM_HUY_VAN_DON_O_HANG
