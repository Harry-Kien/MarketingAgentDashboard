"""
Mock Shipping Provider phục vụ kiểm thử và môi trường phát triển offline.
"""
from __future__ import annotations

import time
from datetime import datetime, timedelta, timezone
from typing import Any

from agent.shipping.base import BaseShippingProvider, doc_thoi_gian_webhook
from agent.shipping.models import (
    CancelWaybillResult,
    ClientCodeLookupResult,
    CreateWaybillRequest,
    CreateWaybillResult,
    InternalShippingStatus,
    ShippingFeeRequest,
    ShippingFeeResult,
    TRANG_THAI_DA_LAY_HANG,
    TrackingResult,
    TrackingTimelineItem,
    WebhookEventResult,
)


class MockShippingProvider(BaseShippingProvider):
    def __init__(self, code: str = "mock", name: str = "Mock Carrier") -> None:
        self._code = code
        self._name = name
        self._storage: dict[str, dict[str, Any]] = {}
        self._by_client_code: dict[str, str] = {}

    @property
    def code(self) -> str:
        return self._code

    @property
    def name(self) -> str:
        return self._name

    async def tao_van_don(self, req: CreateWaybillRequest) -> CreateWaybillResult:
        tracking_code = f"MOCK-{self._code.upper()}-{int(time.time())}-{req.ma_don}"
        now = datetime.now(timezone.utc)
        eta = now + timedelta(days=2)

        data = {
            "ma_don": req.ma_don,
            "ma_van_don": tracking_code,
            "khach_ten": req.khach_ten,
            "khach_sdt": req.khach_sdt,
            "khach_dia_chi": req.khach_dia_chi,
            "tong_tien": req.tong_tien,
            "thu_ho_cod": req.thu_ho_cod,
            "trang_thai_goc": "picking",
            "trang_thai_noi_bo": InternalShippingStatus.READY_TO_PICK,
            "phi_van_chuyen": 25000,
            "ngay_du_kien_giao": eta,
            "created_at": now,
            "lich_su": [
                {
                    "thoi_gian": now,
                    "trang_thai_hang": "picking",
                    "trang_thai_noi_bo": InternalShippingStatus.READY_TO_PICK,
                    "dia_diem": "Kho cửa hàng (mô phỏng)",
                    "mo_ta": "Đã tiếp nhận yêu cầu lấy hàng từ người gửi.",
                }
            ],
        }
        client_code = str(req.client_order_code or req.ma_don).strip()
        self._storage[tracking_code] = data
        if client_code:
            self._by_client_code[client_code] = tracking_code

        return CreateWaybillResult(
            ok=True,
            ma_van_don=tracking_code,
            don_vi=self._code,
            phi_van_chuyen=25000,
            ngay_du_kien_giao=eta,
            trang_thai_noi_bo=InternalShippingStatus.READY_TO_PICK,
            thong_tin_them={"note": "Đơn thử nghiệm Mock Carrier"},
            client_order_code=client_code,
        )

    async def tinh_phi(self, req: ShippingFeeRequest) -> ShippingFeeResult:
        addr = str(req.khach_dia_chi or "").strip()
        if len(addr) < 5:
            return ShippingFeeResult(
                ok=False,
                don_vi=self._code,
                can_nguoi_xac_nhan=True,
                loi="Địa chỉ giao hàng quá ngắn để tính phí vận chuyển.",
            )
        weight = max(1, int(req.tong_khoi_luong_gram or 500))
        extra_steps = max(0, (weight - 500 + 499) // 500)
        ship_fee = 25000 + extra_steps * 5000
        return ShippingFeeResult(
            ok=True,
            don_vi=self._code,
            phi_van_chuyen_vnd=ship_fee,
            phi_dich_vu_vnd=ship_fee,
            phi_bao_hiem_vnd=0,
            phi_cod_vnd=0,
            dich_vu_ap_dung="Chuẩn Mock",
            du_lieu_goc={"weight_gram": weight, "transport": req.transport},
        )

    async def huy_van_don_chi_tiet(self, ma_van_don: str) -> CancelWaybillResult:
        ma_sach = str(ma_van_don or "").strip()
        if not ma_sach:
            return CancelWaybillResult(
                trang_thai="rejected",
                ok=False,
                ma_van_don="",
                don_vi=self._code,
                loi="Thiếu mã vận đơn để hủy.",
            )
        data = self._storage.get(ma_sach)
        if data is not None:
            st = data.get("trang_thai_noi_bo")
            if st in TRANG_THAI_DA_LAY_HANG:
                return CancelWaybillResult(
                    trang_thai="rejected",
                    ok=False,
                    ma_van_don=ma_sach,
                    don_vi=self._code,
                    loi="Vận đơn mock đã bàn giao lấy hàng, không thể hủy.",
                    du_lieu_goc=dict(data),
                )
            now = datetime.now(timezone.utc)
            data["trang_thai_goc"] = "cancel"
            data["trang_thai_noi_bo"] = InternalShippingStatus.CANCELLED
            lich_su = list(data.get("lich_su") or [])
            lich_su.append(
                {
                    "thoi_gian": now,
                    "trang_thai_hang": "cancel",
                    "trang_thai_noi_bo": InternalShippingStatus.CANCELLED,
                    "dia_diem": "Kho cửa hàng (mô phỏng)",
                    "mo_ta": "Đã hủy vận đơn theo yêu cầu trước bàn giao.",
                }
            )
            data["lich_su"] = lich_su
        return CancelWaybillResult(
            trang_thai="cancelled",
            ok=True,
            ma_van_don=ma_sach,
            don_vi=self._code,
            du_lieu_goc={"order_code": ma_sach, "cancelled": True},
        )

    async def huy_van_don(self, ma_van_don: str) -> tuple[bool, str]:
        kq = await self.huy_van_don_chi_tiet(ma_van_don)
        return kq.ok, kq.loi

    async def tra_cuu_theo_ma_tham_chieu(
        self, client_order_code: str
    ) -> ClientCodeLookupResult:
        client_code = str(client_order_code or "").strip()
        tracking_code = self._by_client_code.get(client_code, "")
        if not tracking_code or tracking_code not in self._storage:
            return ClientCodeLookupResult(
                trang_thai="not_found",
                client_order_code=client_code,
                don_vi=self._code,
                loi="Không tìm thấy vận đơn mock cho mã tham chiếu này.",
            )
        data = self._storage[tracking_code]
        return ClientCodeLookupResult(
            trang_thai="found",
            ma_van_don=tracking_code,
            client_order_code=client_code,
            don_vi=self._code,
            phi_van_chuyen=int(data.get("phi_van_chuyen") or 0),
            ngay_du_kien_giao=data.get("ngay_du_kien_giao"),
            trang_thai_noi_bo=data.get("trang_thai_noi_bo"),
            trang_thai_goc=str(data.get("trang_thai_goc") or ""),
            du_lieu_goc=data,
        )

    async def tra_cuu(self, ma_van_don: str) -> TrackingResult:
        data = self._storage.get(ma_van_don)
        now = datetime.now(timezone.utc)
        if not data:
            # Sinh dữ liệu mẫu hợp lý nếu tra cứu mã mới
            return TrackingResult(
                ok=True,
                ma_van_don=ma_van_don,
                don_vi=self._code,
                trang_thai_noi_bo=InternalShippingStatus.DELIVERING,
                trang_thai_goc="delivering",
                vi_tri_hien_tai="Bưu cục trung tâm Quận 1",
                ngay_du_kien_giao=now + timedelta(hours=6),
                lich_su=[
                    TrackingTimelineItem(
                        thoi_gian=now - timedelta(hours=4),
                        trang_thai_hang="picking",
                        trang_thai_noi_bo=InternalShippingStatus.DELIVERING,
                        dia_diem="Kho xuất hàng",
                        mo_ta="Bưu tá đã lấy hàng từ shop",
                    ),
                    TrackingTimelineItem(
                        thoi_gian=now,
                        trang_thai_hang="delivering",
                        trang_thai_noi_bo=InternalShippingStatus.DELIVERING,
                        dia_diem="Bưu cục Quận 1",
                        mo_ta="Bưu tá đang trên đường đi giao đến người nhận",
                    ),
                ],
            )

        timeline = [
            TrackingTimelineItem(
                thoi_gian=item["thoi_gian"],
                trang_thai_hang=item["trang_thai_hang"],
                trang_thai_noi_bo=item["trang_thai_noi_bo"],
                dia_diem=item.get("dia_diem", ""),
                mo_ta=item.get("mo_ta", ""),
            )
            for item in data.get("lich_su", [])
        ]
        return TrackingResult(
            ok=True,
            ma_van_don=ma_van_don,
            don_vi=self._code,
            trang_thai_noi_bo=data["trang_thai_noi_bo"],
            trang_thai_goc=data["trang_thai_goc"],
            vi_tri_hien_tai="Kho hàng",
            ngay_du_kien_giao=data.get("ngay_du_kien_giao"),
            lich_su=timeline,
        )

    def parse_webhook(
        self, body: dict[str, Any], headers: dict[str, Any]
    ) -> WebhookEventResult:
        ma_van_don = str(body.get("OrderCode") or body.get("tracking_code") or body.get("ma_van_don") or "")
        ma_don = str(body.get("ClientOrderCode") or body.get("order_id") or body.get("ma_don") or "")
        carrier_status = str(body.get("Status") or body.get("status") or body.get("trang_thai") or "delivering")
        internal_status = self.map_status(carrier_status)

        return WebhookEventResult(
            hop_le=True,
            ma_don=ma_don,
            ma_van_don=ma_van_don,
            don_vi=self._code,
            trang_thai_goc=carrier_status,
            trang_thai_noi_bo=internal_status,
            mo_ta=str(body.get("Description") or body.get("mo_ta") or ""),
            thoi_gian=doc_thoi_gian_webhook(body.get("Time") or body.get("time") or body.get("action_time")),
            du_lieu_goc=body,
        )
