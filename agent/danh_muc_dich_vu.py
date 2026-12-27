"""
Danh mục dịch vụ ngoài mà hệ thống nối tới — DỮ LIỆU, không gọi mạng.

Đứng riêng vì hai tầng cùng hỏi nó: `ket_noi_tich_hop` (hiển thị, kiểm kết
nối) và `cau_hinh_dong` (khoá vừa đổi thuộc dịch vụ nào để ghi lịch sử).
"""
from __future__ import annotations

from dataclasses import dataclass, field

from agent.omnichannel.accounts.accounts import Channel


@dataclass(frozen=True, slots=True)
class WebhookVao:
    """Webhook mà dịch vụ ngoài GỌI VÀO hệ thống này."""

    duong: str                       # đường dẫn, KHÔNG kèm bí mật
    xac_minh: str                    # cách hệ thống biết lời gọi là thật
    su_kien: tuple[str, ...]
    bi_mat_url: bool = False         # URL phải mang ?token=<bí mật>


@dataclass(frozen=True, slots=True)
class DichVu:
    ma: str
    ten: str
    mo_ta: str
    khoa: tuple[str, ...]            # khoá trong cau_hinh_dong.DANH_MUC
    kiem_duoc: bool = True
    webhook: WebhookVao | None = None
    # Giá trị `.env` ngoài DANH_MUC mà phép kiểm phụ thuộc: đổi chúng cũng
    # làm kết quả kiểm cũ hết giá trị, nên phải vào dấu vân tay.
    env_lien_quan: tuple[str, ...] = field(default_factory=tuple)


_SU_KIEN_VAN_CHUYEN = ("Cập nhật trạng thái vận đơn",)


_XAC_MINH_VAN_CHUYEN = ("Bí mật trong URL (?token=SHIPPING_WEBHOOK_SECRET). Hãng không ký "
                        "webhook nên bí mật trong URL là cách duy nhất; chưa đặt thì mọi "
                        "lời gọi bị từ chối.")


DICH_VU: dict[str, DichVu] = {d.ma: d for d in (
    DichVu("ai", "Nhà cung cấp AI",
           "Model trả lời khách. Đổi có hiệu lực từ tin nhắn kế tiếp.",
           ("LLM_PROVIDER", "GEMINI_API_KEY", "ANTHROPIC_API_KEY", "OPENAI_API_KEY",
            "OPENAI_BASE_URL", "MODEL_CHAT", "MODEL_HARD", "MODEL_CHEAP"),
           env_lien_quan=("gcp_project_id", "gcp_region")),
    DichVu("erpnext", "ERPNext",
           "Giá, tồn kho, đơn hàng. Đổi thông tin tự đồng bộ ở lượt nghiệp vụ tiếp theo, không cần khởi động lại.",
           ("ERPNEXT_URL", "ERPNEXT_API_KEY", "ERPNEXT_API_SECRET", "ERP_MA_KHO", "ERP_PRICELIST")),
    DichVu("ghn", "Giao Hàng Nhanh (GHN)",
           "Tạo vận đơn, tra phí, nhận trạng thái giao.",
           ("GHN_API_URL", "GHN_TOKEN", "GHN_SHOP_ID"),
           webhook=WebhookVao("/webhook/shipping/ghn", _XAC_MINH_VAN_CHUYEN,
                              _SU_KIEN_VAN_CHUYEN, bi_mat_url=True)),
    DichVu("ghtk", "Giao Hàng Tiết Kiệm (GHTK)",
           "Tạo vận đơn, nhận trạng thái giao. Cần mã kho HOẶC đủ địa chỉ lấy hàng.",
           ("GHTK_API_URL", "GHTK_TOKEN", "GHTK_MA_DOI_TAC", "GHTK_KHO_ID", "GHTK_LAY_TEN",
            "GHTK_LAY_SDT", "GHTK_LAY_DIA_CHI", "GHTK_LAY_TINH", "GHTK_LAY_HUYEN",
            "GHTK_LAY_PHUONG"),
           webhook=WebhookVao("/webhook/shipping/ghtk", _XAC_MINH_VAN_CHUYEN,
                              _SU_KIEN_VAN_CHUYEN, bi_mat_url=True)),
    DichVu("thong_bao_ai", "Thông báo minh bạch AI",
           "Câu báo khách đang nói với trợ lý AI và cách gặp nhân viên.",
           ("THONG_BAO_AI", "TIN_THONG_BAO_AI"), kiem_duoc=False),
    DichVu("dia_chi_cong_khai", "Địa chỉ công khai",
           "Địa chỉ HTTPS công khai dùng cho OAuth Callback, Webhook và mã nhúng Webchat.",
           ("PUBLIC_BASE_URL",)),
    DichVu("ung_dung_meta", "Ứng dụng Meta",
           "Thông tin ứng dụng dùng chung để kết nối Facebook và Instagram qua OAuth.",
           ("META_APP_ID", "META_APP_SECRET"),
           env_lien_quan=("messenger_app_id", "messenger_app_secret")),
    DichVu("ung_dung_zalo_oa", "Ứng dụng Zalo OA",
           "Thông tin ứng dụng dùng chung để cấp quyền và kết nối Zalo OA qua OAuth.",
           ("ZALO_OA_APP_ID", "ZALO_OA_SECRET_KEY")),
)}


DICH_VU_LICH_SU_KET_NOI: frozenset[str] = (
    frozenset(DICH_VU) | {c.value for c in Channel} | {"kenh", "van_chuyen"}
)


def dich_vu_ket_noi_cua_khoa(khoa: str) -> str | None:
    """Khoá thuộc dịch vụ Kết nối & Tích hợp nào; khoá nghiệp vụ (SLA, CSAT...) trả None."""
    if khoa in ("SHIPPING_PROVIDER", "SHIPPING_WEBHOOK_SECRET"):
        return "van_chuyen"
    for d in DICH_VU.values():
        if khoa in d.khoa:
            return d.ma
    return None


def lay_dich_vu(ma: str) -> DichVu:
    d = DICH_VU.get(ma)
    if d is None:
        raise KeyError(f"dịch vụ không có: {ma!r}")
    return d
