"""
Hợp đồng chung cho mọi đơn vị vận chuyển (GHN, GHTK, Viettel Post, Mock).

Lớp AI và dashboard không cần biết đang nói chuyện với hãng nào.

VÌ SAO CHỈ BỐN TRẠNG THÁI
-------------------------
Mỗi hãng có cả chục mã riêng: đã lấy hàng, đang trung chuyển, đang giao,
giao không thành, lưu kho, chờ xử lý... Đưa hết vào hệ thống là bắt dashboard,
agent và người trực học từ vựng của từng hãng.

Bốn trạng thái là đủ để trả lời câu khách hỏi, và không phụ thuộc hãng nào.
Chúng khai ở `models.InternalShippingStatus`.
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from datetime import datetime, timezone
from typing import Any, ClassVar

from agent.shipping.models import (
    CancelWaybillResult,
    ClientCodeLookupResult,
    CreateWaybillRequest,
    CreateWaybillResult,
    InternalShippingStatus,
    ShippingFeeRequest,
    ShippingFeeResult,
    TrackingResult,
    WebhookEventResult,
)

# Bảng mã của các hãng -> trạng thái nội bộ. KHỚP CHÍNH XÁC, không khớp
# chuỗi con.
#
# Khớp chuỗi con nghe linh hoạt hơn nhưng sai ở đúng chỗ nguy hiểm nhất:
# "return_transporting" chứa "return", nên hàng MỚI TRÊN ĐƯỜNG quay về sẽ bị
# đọc thành ĐÃ VỀ KHO. Xem chú thích RETURNED bên dưới.
#
# Mã lạ rơi ra ngoài bảng này -> `None` -> người xem. Đó là chủ ý.
_BANG_MA: dict[str, InternalShippingStatus] = {}


def _nap(trang_thai: InternalShippingStatus, *ma: str) -> None:
    for m in ma:
        _BANG_MA[m] = trang_thai


# Chờ lấy hàng — đã tạo vận đơn nhưng shipper chưa lấy, hàng chưa rời kho.
_nap(InternalShippingStatus.READY_TO_PICK,
     "ready_to_pick", "picking", "money_collect_picking",
     "lay_hang", "dang_lay_hang")

# Đang đi — hàng đã bàn giao hãng vận chuyển và đang trên đường tới khách.
_nap(InternalShippingStatus.DELIVERING,
     "picked", "pickup", "storing", "transporting", "sorting",
     "delivering", "in_transit", "dang_giao")

# Đã tới tay khách.
_nap(InternalShippingStatus.DELIVERED,
     "delivered", "delivery_success", "success", "finish", "completed",
     "da_giao", "giao_thanh_cong", "thanh_cong")

# Hãng xác nhận đã hoàn hàng về tới kho shop.
# Lưu ý (BUG-17-04): KHÔNG tự động cộng tồn kho — hệ thống sinh việc kiểm tra
# số lượng và tình trạng/nguyên seal hàng hoàn trước khi nhập kho thủ công.
_nap(InternalShippingStatus.RETURNED,
     "returned", "return_complete", "da_hoan", "hoan_ve", "da_ve_kho")

# Hàng đang trên đường hoàn về shop (chưa về tới kho -> tuyệt đối không cộng kho).
_nap(InternalShippingStatus.RETURNING,
     "waiting_to_return", "return", "returning", "return_transporting",
     "return_sorting", "return_fail")

# Hãng xác nhận đã huỷ vận đơn.
_nap(InternalShippingStatus.CANCELLED,
     "cancel", "cancelled")

# Cần người xử lý: giao không thành công, hẹn giao lại, hư hỏng hoặc thất lạc.
# Không tự động cộng tồn kho — người kiểm tra rồi mới quyết.
_nap(InternalShippingStatus.DELIVERY_FAILED,
     "delivery_fail", "delivery_failed", "failed", "fail", "exception",
     "damage", "lost", "khach_hen_lai", "that_bai", "khong_giao_duoc")


def doc_thoi_gian_webhook(raw_time: Any) -> datetime:
    """Đọc mốc thời gian từ payload webhook hãng (fallback UTC hiện tại nếu thiếu/sai định dạng)."""
    if raw_time:
        try:
            parsed = datetime.fromisoformat(str(raw_time).strip().replace("Z", "+00:00"))
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=timezone.utc)
            return parsed
        except (TypeError, ValueError):
            pass
    return datetime.now(timezone.utc)


def anh_xa_trang_thai(ma_hang: str) -> tuple[InternalShippingStatus | None, str]:
    """
    Mã trạng thái của hãng -> (trạng thái nội bộ, mã gốc).

    MÃ LẠ KHÔNG BỊ NUỐT IM LẶNG — TRẢ None, KHÔNG ĐOÁN
    ---------------------------------------------------
    Bản của cộng sự trả `DELIVERING` cho mọi mã không nhận ra. Nghĩa là một
    kiện `lost` hoặc một mã GHN vừa thêm sẽ hiện "đang giao" mãi mãi: khách
    hỏi "đơn tới đâu rồi", agent trả lời "đang giao" cho kiện hàng đã mất, và
    không gì trong hệ thống biết mình đang nói sai.

    Trả `None` buộc chỗ gọi phải quyết: giữ nguyên trạng thái cũ, ghi nhật ký
    cho người xem, và KHÔNG nói bừa với khách.

    Đây là bài học đã trả giá ở lớp outbox trong chính dự án này: một trạng
    thái không ánh xạ được đã làm job kẹt vĩnh viễn mà lý do thật bị rollback
    mất.

    Giữ mã gốc để người vận hành đọc được hãng đang nói gì, và để bổ sung vào
    `_BANG_MA` khi thấy nó lặp lại.
    """
    thap = str(ma_hang or "").strip().lower()
    return _BANG_MA.get(thap), str(ma_hang or "")


class BaseShippingProvider(ABC):
    """
    Hợp đồng trừu tượng cho đối tác vận chuyển.

    Mọi hãng đều phải hiện thực đủ các phương thức này.
    """

    # Mã RIÊNG của hãng, tra TRƯỚC bảng chung. GHTK nói bằng số ("5" là đã
    # giao) — đổ số vào bảng chung là "5" của hãng sau mặc nhiên cũng thành
    # "đã giao". Hãng KHAI bảng, không ghi đè `map_status`: lưới "mã lạ thì
    # None, không đoán" phải nằm ở một chỗ (test_nha_xe_KHONG_duoc_tu_ghi_de_map_status).
    BANG_MA_RIENG: ClassVar[dict[str, InternalShippingStatus]] = {}
    # Mã hãng NHẬN RA nhưng KHÔNG phải trạng thái chính thức (shipper tự báo,
    # đối soát công nợ). Ghi nhật ký, không đổi đơn, không nhắn khách, không
    # đụng kho. Khác mã lạ ở chỗ: không gọi người — người không có gì để làm.
    MA_CHI_THONG_TIN: ClassVar[frozenset[str]] = frozenset()

    @property
    @abstractmethod
    def code(self) -> str:
        """Mã định danh của hãng (ví dụ: 'ghn', 'ghtk', 'mock')."""

    @property
    @abstractmethod
    def name(self) -> str:
        """Tên hiển thị (ví dụ: 'Giao Hàng Nhanh')."""

    @abstractmethod
    async def tao_van_don(self, req: CreateWaybillRequest) -> CreateWaybillResult:
        """
        Gọi API hãng tạo vận đơn mới.

        HÀNH ĐỘNG KHÔNG ĐẢO NGƯỢC: tốn phí ship, hàng rời kho, huỷ phải gọi
        điện. Mọi chốt kiểm nằm ở `service.tao_van_don_cho_don`, không nằm ở
        adapter — adapter chỉ biết nói chuyện với hãng.
        """

    @abstractmethod
    async def tra_cuu(self, ma_van_don: str) -> TrackingResult:
        """Tra trạng thái và lộ trình theo mã vận đơn."""

    @abstractmethod
    def parse_webhook(
        self, body: dict[str, Any], headers: dict[str, Any]
    ) -> WebhookEventResult:
        """
        Đọc webhook của hãng.

        Xác thực KHÔNG làm ở đây: nó là việc của lớp HTTP, và làm ở đây thì
        mỗi hãng lại tự nghĩ ra một kiểu — đúng cách một lỗ hổng ra đời.
        Xem `service.kiem_bi_mat_webhook`.
        """

    def map_status(self, carrier_status: str) -> InternalShippingStatus | None:
        """
        Mặc định dùng bộ ánh xạ chung. Ghi đè khi hãng có mã đặc thù.

        Trả `None` nghĩa là KHÔNG NHẬN RA — chỗ gọi phải xử lý, không được
        coi như "đang giao".
        """
        thap = str(carrier_status or "").strip().lower()
        if thap in self.BANG_MA_RIENG:
            return self.BANG_MA_RIENG[thap]
        trang_thai, _goc = anh_xa_trang_thai(carrier_status)
        return trang_thai

    def chi_thong_tin(self, carrier_status: str) -> bool:
        return str(carrier_status or "").strip().lower() in self.MA_CHI_THONG_TIN

    async def tinh_phi(self, req: ShippingFeeRequest) -> ShippingFeeResult:
        """Tính phí vận chuyển dự kiến trực tiếp từ API hãng (chỉ ghi đè nếu hãng hỗ trợ)."""
        return ShippingFeeResult(
            ok=False,
            don_vi=self.code,
            loi="Hãng này chưa hỗ trợ tính phí vận chuyển qua API",
        )

    async def huy_van_don(self, ma_van_don: str) -> tuple[bool, str]:
        """Mặc định: hãng không cho huỷ qua API. Ghi đè nếu hãng hỗ trợ."""
        return False, "Hãng này không cho huỷ vận đơn qua API"

    async def huy_van_don_chi_tiet(self, ma_van_don: str) -> CancelWaybillResult:
        """Hủy vận đơn có phân biệt rõ đã hủy / từ chối rõ / chưa rõ kết quả."""
        ok, loi = await self.huy_van_don(ma_van_don)
        return CancelWaybillResult(
            trang_thai="cancelled" if ok else "rejected",
            ok=ok,
            ma_van_don=str(ma_van_don or "").strip(),
            don_vi=self.code,
            loi=loi,
        )

    async def san_sang(self) -> tuple[bool, str]:
        """Dùng được chưa? Trả (được/không, lý do) — dashboard hiện lý do."""
        return True, ""

    async def tra_cuu_theo_ma_tham_chieu(
        self, client_order_code: str
    ) -> ClientCodeLookupResult:
        """
        Đối soát xem hãng đã tạo vận đơn cho `client_order_code` này hay chưa.

        Mặc định trả `unsupported`; hãng hỗ trợ (như GHN `detail-by-client-code`)
        ghi đè để phục vụ đối soát sau timeout/rớt mạng.
        """
        return ClientCodeLookupResult(
            trang_thai="unsupported",
            client_order_code=str(client_order_code or "").strip(),
            don_vi=self.code,
            loi=f"Hãng '{self.code}' chưa hỗ trợ tra cứu theo mã tham chiếu.",
        )
