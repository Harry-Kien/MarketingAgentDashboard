"""
API cho dashboard — điểm gộp.

Trước 23.10.2026 toàn bộ 92 route nằm trong tệp này (2800 dòng). Giờ mỗi miền
một module; tệp này chỉ còn GỘP router của chúng và XUẤT LẠI tên cũ, để mã và
test đang gọi `routes.X` không vỡ — và để `dependency_overrides[
routes.nguoi_da_dang_nhap]` vẫn trỏ đúng MỘT đối tượng (phu_thuoc.py).

THỨ TỰ GỘP giữ đúng thứ tự route cũ trong từng miền; các miền không có
đường dẫn chồng nhau, nên thứ tự giữa miền không đổi kết quả khớp route.
"""
from __future__ import annotations

from fastapi import APIRouter

from agent.api.phu_thuoc import TEN_COOKIE, _nguoi_id, _num, _xem_tat_ca_kenh, _xet_cua_so_hoac_409, bat_buoc_dang_nhap, can_quyen, chan_neu_khong_duoc_tra_loi, chan_neu_ngoai_kenh, nguoi_da_dang_nhap, nguoi_hien_tai  # noqa: F401 -- facade tương thích cho caller hiện có
from agent.api.administration import tai_khoan as _tai_khoan  # noqa: F401 -- facade tương thích cho caller hiện có
from agent.api.administration.tai_khoan import DangNhapIn, DoiMatKhauIn, TaoNguoiDungIn, dang_nhap, dang_xuat, toi, doi_mat_khau, MaHaiBuocIn, TatHaiBuocIn, hai_buoc_trang_thai, hai_buoc_bat_dau, hai_buoc_xac_nhan, hai_buoc_tat, danh_sach_nguoi_dung, them_nguoi_dung, khoa_nguoi_dung  # noqa: F401 -- facade tương thích cho caller hiện có
from agent.api.operations import tong_quan as _tong_quan  # noqa: F401 -- facade tương thích cho caller hiện có
from agent.api.operations.tong_quan import he_thong, suc_khoe, overview, RuntimeBody, set_runtime, recent_events, list_channels, cost_report, analytics_khach  # noqa: F401 -- facade tương thích cho caller hiện có
from agent.api.omnichannel import hoi_thoai_cu as _hoi_thoai_cu  # noqa: F401 -- facade tương thích cho caller hiện có
from agent.api.omnichannel.hoi_thoai_cu import list_conversations, conversation_detail, SendBody, _queue_staff_reply, staff_send, DAI_TOI_DA_BAN_NHAP, LoiSuaNhap, CanXacNhanQuangCao, kiem_sua_nhap, _queue_approved_draft, DuyetBody, approve_draft, takeover, release, _MIME_THEO_DUOI, attachment_file, MIME_GUI_DUOC, TOI_DA_BYTE_GUI, THU_MUC_TAI_LEN, _ten_file_an_toan, staff_send_file  # noqa: F401 -- facade tương thích cho caller hiện có
from agent.api.commerce import don_kho as _don_kho  # noqa: F401 -- facade tương thích cho caller hiện có
from agent.api.commerce.don_kho import anh_san_pham_file, list_orders, approve_order, cancel_order, NhapKhoIn, KiemKeIn, kho_tong_quan, kho_bien_dong, kho_nhap, kho_kiem_ke  # noqa: F401 -- facade tương thích cho caller hiện có
from agent.api.knowledge import tri_thuc_api as _tri_thuc_api  # noqa: F401 -- facade tương thích cho caller hiện có
from agent.api.knowledge.tri_thuc_api import list_documents, DocBody, add_document, delete_document, ProbeBody, probe  # noqa: F401 -- facade tương thích cho caller hiện có
from agent.api.knowledge import nguon_tri_thuc_api as _nguon_tri_thuc_api  # noqa: F401 -- facade tương thích cho caller hiện có
from agent.api.ai import ky_nang_api as _ky_nang_api  # noqa: F401 -- facade tương thích cho caller hiện có
from agent.api.ai.ky_nang_api import liet_ke_ky_nang, BatTatBody, bat_tat_ky_nang, luu_ky_nang_plugin, xoa_ky_nang_plugin, lich_su_ky_nang_plugin, khoi_phuc_ky_nang_plugin, ThuPluginBody, thu_ky_nang_plugin, liet_ke_ung_dung, UngDungBody, luu_ung_dung, xoa_ung_dung, thu_ung_dung  # noqa: F401 -- facade tương thích cho caller hiện có
from agent.api.administration import cau_hinh_api as _cau_hinh_api  # noqa: F401 -- facade tương thích cho caller hiện có
from agent.api.administration.cau_hinh_api import _MO_TA_CAU_HINH, doc_cau_hinh, lich_su_cau_hinh, dat_lai_cau_hinh, doc_xac_nhan_bang_gia, ghi_xac_nhan_bang_gia, go_xac_nhan_bang_gia  # noqa: F401 -- facade tương thích cho caller hiện có
from agent.api.administration import pdpd_api as _pdpd_api  # noqa: F401 -- facade tương thích cho caller hiện có
from agent.api.administration.pdpd_api import XoaDuLieuIn, XinDuyetXoaIn, pdpd_tra_cuu, pdpd_xin_duyet, pdpd_xoa, pdpd_tong_quan, pdpd_don  # noqa: F401 -- facade tương thích cho caller hiện có

# Mã cũ vá `routes.db` trong test: giữ tên để monkeypatch trúng đúng module.
from agent import db  # noqa: E402,F401

router = APIRouter()
router.include_router(_tai_khoan.router)
router.include_router(_tong_quan.router)
router.include_router(_hoi_thoai_cu.router)
router.include_router(_don_kho.router)
router.include_router(_tri_thuc_api.router)
router.include_router(_nguon_tri_thuc_api.router)
router.include_router(_ky_nang_api.router)
router.include_router(_cau_hinh_api.router)
router.include_router(_pdpd_api.router)
