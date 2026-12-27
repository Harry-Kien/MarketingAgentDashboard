"""
Kết nối Giao Hàng Tiết Kiệm (GHTK Open API).

Tài liệu (đọc 27.10.2026):
  · tạo đơn   https://api.ghtk.vn/en/docs/submit-order/submit-order-express/
  · webhook   https://api.ghtk.vn/en/docs/submit-order/webhook
  · tra, huỷ  https://pro-docs.ghtk.vn/3-shipping_api/

BA CHỖ KHÁC GHN, VÀ CẢ BA LÀ CHỖ DỄ HỎNG IM LẶNG
------------------------------------------------
1. GHTK định tuyến theo CHỮ tỉnh/quận/phường, không theo mã. Không có bước
   tra mã nào để thất bại — nên phải tự từ chối khi không tách được địa chỉ
   rõ ràng, thay vì gửi bừa một chuỗi rồi để GHTK đoán.
2. Webhook gửi dạng FORM (`application/x-www-form-urlencoded`), không phải
   JSON. Cổng webhook chỉ nhận JSON là trả 400 cho MỌI cập nhật — và GHTK
   chỉ gửi lại MỘT lần (tài liệu webhook), rồi bỏ.
3. Có mã "shipper báo đã giao" (45) bên cạnh "đã giao" (5). Tài liệu nói rõ
   mã shipper chỉ để tham khảo. Đọc 45 thành đã giao là đóng đơn và nhắn
   cảm ơn khách trước khi hàng thật sự tới.
"""
from __future__ import annotations

import re
import time
from datetime import datetime, timedelta, timezone
from typing import Any

from urllib.parse import quote

import httpx

from agent.core.tls import ngu_canh_tls
from agent.shipping.base import BaseShippingProvider
from agent.core.tim_chu import bo_dau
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

_D = InternalShippingStatus
_VN = timezone(timedelta(hours=7))

# Khoá GHTK lấy từ cấu hình động (dashboard) — cùng chỗ với GHN.
KHOA_LAY_HANG = ("GHTK_LAY_TEN", "GHTK_LAY_SDT", "GHTK_LAY_DIA_CHI",
                 "GHTK_LAY_TINH", "GHTK_LAY_HUYEN")


def _bo_dau(s: str) -> str:
    return bo_dau(s).strip()


# "Xa lộ Hà Nội" là tên ĐƯỜNG, không phải xã.
_DAU_PHUONG = re.compile(r"^(?!xa lo\b)(phuong|xa|thi tran|p\.?|tt\.?)(\s|\d|$)")
_DAU_QUAN = re.compile(r"^(quan|huyen|thi xa|thanh pho|tp\.?|q\.?|h\.?|tx\.?)(\s|\d|$)")


# `...T12:18:39 07:00`: dấu `+` của múi giờ đã bị bộ giải mã form đổi thành
# dấu cách (xem `_gio_su_kien`). Múi giờ âm giữ nguyên dấu `-` nên không cần.
_MUI_GIO_MAT_DAU_CONG = re.compile(r"(?<=\d) (?=\d{2}:?\d{2}$)")


def _gio_su_kien(tho: Any) -> datetime:
    """
    Giờ GHTK nói sự kiện XẢY RA (`action_time`), không phải giờ ta nhận.

    Chốt "sự kiện cũ" của `service._cap_nhat_trang_thai_giao` so đúng giá trị
    này với `cap_nhat_van_chuyen_luc`. Gán giờ nhận cho mọi webhook là chốt ấy
    vô hiệu: GHTK phát lại "đang giao" sau khi đơn đã "đã giao" thì trạng
    thái lùi, và khách nhận tin báo giao cho món đã cầm trên tay.

    Ba ca lui về giờ nhận (hành vi cũ), không ca nào được làm mất webhook:
      · thiếu hoặc không phân tích được;
      · KHÔNG có múi giờ — GHTK ở +07 còn GHN ghi UTC, đoán bên nào cũng có
        thể lệch bảy tiếng mà không ai biết;
      · ở TƯƠNG LAI — mốc ấy ghi xuống đơn là mọi webhook thật đến sau đều
        bị coi là cũ, trạng thái giao đứng im vĩnh viễn.
    """
    bay_gio = datetime.now(timezone.utc)
    if not isinstance(tho, str) or not tho.strip():
        return bay_gio
    # Webhook GHTK là form urlencoded: `+07:00` gửi không mã hoá tới nơi thành
    # ` 07:00`. Không trả lại dấu cộng thì bản vá nằm im trên đúng đường GHTK
    # dùng thật.
    chuoi = _MUI_GIO_MAT_DAU_CONG.sub("+", tho.strip()).replace("Z", "+00:00")
    try:
        gio = datetime.fromisoformat(chuoi)
    except ValueError:
        return bay_gio
    if gio.tzinfo is None or gio > bay_gio:
        return bay_gio
    return gio


def tach_dia_chi(dia_chi: str) -> dict[str, str] | None:
    """
    "12 Lê Lợi, Phường Bến Nghé, Quận 1, TP Hồ Chí Minh"
        -> {address, ward, district, province}

    Trả None khi KHÔNG CHẮC. Đòi đủ bốn phần cách nhau bằng dấu phẩy, phần
    áp chót bắt đầu bằng quận/huyện/thị xã/thành phố và phần trước nó bằng
    phường/xã/thị trấn. Lỏng hơn là đoán: "Hẻm 5, 123 Lê Lợi, Q1, HCM" tách
    thẳng thành phường "123 Lê Lợi" — GHTK nhận tên phường bằng chữ, và một
    tên phường sai là kiện hàng đi tìm một phường không có.

    Địa chỉ hai cấp sau sáp nhập 2025 (không có quận/huyện) cũng bị trả
    None: tài liệu tạo đơn GHTK vẫn ghi `district` là bắt buộc. Hỏi lại
    khách, hoặc tạo tay trên trang GHTK — rẻ hơn một kiện hàng đi lạc.
    """
    phan = [p.strip() for p in str(dia_chi or "").split(",") if p.strip()]
    # "…, TP Hồ Chí Minh, Việt Nam": bỏ tên nước. Để nguyên là quận = "TP Hồ
    # Chí Minh", tỉnh = "Việt Nam" — tách sai mà vẫn qua (rà soát 28.10.2026).
    while phan and _bo_dau(phan[-1]) in ("viet nam", "vietnam", "vn"):
        phan.pop()
    if len(phan) < 4:
        return None
    phuong, quan, tinh = phan[-3], phan[-2], phan[-1]
    if not _DAU_PHUONG.match(_bo_dau(phuong)) or not _DAU_QUAN.match(_bo_dau(quan)):
        return None
    if _DAU_PHUONG.match(_bo_dau(tinh)) or re.match(r"^(quan|huyen)\b", _bo_dau(tinh)):
        return None
    return {"address": ", ".join(phan[:-3]), "ward": phuong, "district": quan, "province": tinh}


def _ngay_du_kien(chu: Any) -> datetime | None:
    """GHTK trả "Chiều 2017-07-01" — lấy phần ngày, bỏ phần buổi."""
    m = re.search(r"(\d{4})-(\d{2})-(\d{2})", str(chu or ""))
    if not m:
        return None
    try:
        return datetime(int(m[1]), int(m[2]), int(m[3]), 12, tzinfo=_VN)
    except ValueError:
        return None


def _so(v: Any) -> int:
    try:
        return int(float(v))
    except (TypeError, ValueError):
        return 0


class GHTKShippingProvider(BaseShippingProvider):
    # status_id theo tài liệu webhook GHTK (BUG-17-04):
    # - 1, 2, 12 : chưa lấy hàng (cửa sổ cho phép huỷ trên GHTK).
    # - 3, 4, 8, 30, 31, 91 : đã lấy hàng / đang trung chuyển / đang giao.
    # - 5, 6 : đã giao thành công.
    # - 20, 26 : đang hoàn hàng về shop (chưa về kệ).
    # - 21 : đã trả hàng về shop (sinh việc kiểm tra hàng hoàn, không tự cộng kho).
    # - -1 : đã huỷ vận đơn trên GHTK.
    # - 7, 9, 10, 13 : giao thất bại / hẹn giao lại / bồi hoàn mất hàng.
    BANG_MA_RIENG = {
        **dict.fromkeys(("1", "2", "12"), _D.READY_TO_PICK),
        **dict.fromkeys(("3", "4", "8", "30", "31", "91"), _D.DELIVERING),
        **dict.fromkeys(("5", "6"), _D.DELIVERED),
        **dict.fromkeys(("20", "26"), _D.RETURNING),
        "21": _D.RETURNED,
        "-1": _D.CANCELLED,
        **dict.fromkeys(("7", "9", "10", "13"), _D.DELIVERY_FAILED),
    }
    # 11 = đối soát công nợ đơn hoàn: việc kế toán, không phải hàng đã về.
    # Xếp vào RETURNED là hoàn kho theo một bút toán. Còn lại là mã shipper
    # tự báo — tài liệu: chỉ để tham khảo, không phải trạng thái chính thức.
    MA_CHI_THONG_TIN = frozenset({"11", "45", "49", "123", "127", "128", "410"})

    def __init__(self, api_url: str | None = None, token: str | None = None) -> None:
        from agent import cau_hinh_dong

        self._lay = cau_hinh_dong.lay
        self._api_url_co_dinh = api_url.rstrip("/") if api_url is not None else None
        self._token_co_dinh = token

    @property
    def _api_url(self) -> str:
        if self._api_url_co_dinh is not None:
            return self._api_url_co_dinh
        return str(self._lay("GHTK_API_URL") or "").rstrip("/")

    @property
    def code(self) -> str:
        return "ghtk"

    @property
    def name(self) -> str:
        return "Giao Hàng Tiết Kiệm (GHTK)"

    # Đọc khoá MỖI LẦN gọi, không giữ từ lúc dựng: provider được cache suốt
    # đời tiến trình (service._PROVIDERS), và người vận hành đổi token trên
    # dashboard thì lần gọi kế phải dùng token mới — không phải đợi khởi động lại.
    def _k(self, khoa: str) -> str:
        if khoa == "GHTK_TOKEN" and self._token_co_dinh is not None:
            return self._token_co_dinh
        return str(self._lay(khoa) or "").strip()

    def _headers(self) -> dict[str, str]:
        h = {"Token": self._k("GHTK_TOKEN"), "Content-Type": "application/json"}
        if self._k("GHTK_MA_DOI_TAC"):
            h["X-Client-Source"] = self._k("GHTK_MA_DOI_TAC")
        return h

    def _thieu_cau_hinh(self) -> str:
        if not self._k("GHTK_TOKEN"):
            return ("Chưa cấu hình GHTK_TOKEN. Lấy ở trang khách hàng GHTK → "
                    "Thông tin cửa hàng → API Token.")
        if self._k("GHTK_KHO_ID"):
            return ""
        thieu = [k for k in KHOA_LAY_HANG if not self._k(k)]
        if thieu:
            return ("Chưa cấu hình nơi lấy hàng: điền GHTK_KHO_ID (mã kho trên "
                    "trang GHTK → Sửa thông tin cửa hàng), hoặc đủ "
                    + ", ".join(thieu) + ". Không có thì GHTK không biết lấy hàng ở đâu.")
        return ""

    def _lay_hang(self) -> dict[str, Any]:
        ra: dict[str, Any] = {}
        if self._k("GHTK_KHO_ID"):
            ra["pick_address_id"] = self._k("GHTK_KHO_ID")
        for khoa, truong in zip(
            KHOA_LAY_HANG + ("GHTK_LAY_PHUONG",),
            ("pick_name", "pick_tel", "pick_address", "pick_province",
             "pick_district", "pick_ward"),
            strict=True,
        ):
            if self._k(khoa):
                ra[truong] = self._k(khoa)
        return ra

    async def san_sang(self) -> tuple[bool, str]:
        loi = self._thieu_cau_hinh()
        return (not loi), loi

    async def tinh_phi(self, req: ShippingFeeRequest) -> ShippingFeeResult:
        """Tính phí vận chuyển dự kiến trực tiếp từ API GHTK (`GET /services/shipment/fee`)."""
        loi = self._thieu_cau_hinh()
        if loi:
            return ShippingFeeResult(
                ok=False,
                don_vi="ghtk",
                can_nguoi_xac_nhan=True,
                loi=loi,
            )
        dc = tach_dia_chi(req.khach_dia_chi)
        if dc is None:
            return ShippingFeeResult(
                ok=False,
                don_vi="ghtk",
                can_nguoi_xac_nhan=True,
                loi=(
                    "Không tách được địa chỉ thành số nhà/đường, phường/xã, quận/huyện, tỉnh/thành: "
                    f"'{req.khach_dia_chi}'. Cần địa chỉ chuẩn để tính phí GHTK."
                ),
            )

        api_url = self._api_url
        headers = self._headers()
        lay_hang = self._lay_hang()
        params: dict[str, Any] = {
            "province": dc["province"],
            "district": dc["district"],
            "ward": dc["ward"],
            "address": dc["address"],
            "weight": max(1, int(req.tong_khoi_luong_gram or 500)),
            "value": max(0, int(req.gia_tri_don_vnd or 0)),
            "transport": str(req.transport or "road"),
        }
        for khoa in ("pick_address_id", "pick_province", "pick_district", "pick_ward", "pick_address"):
            if lay_hang.get(khoa):
                params[khoa] = lay_hang[khoa]
        if str(req.deliver_option or "").strip():
            params["deliver_option"] = str(req.deliver_option).strip()

        try:
            async with httpx.AsyncClient(verify=ngu_canh_tls(), timeout=20.0) as client:
                resp = await client.get(
                    f"{api_url}/services/shipment/fee",
                    headers=headers,
                    params=params,
                )
        except Exception as exc:  # noqa: BLE001
            return ShippingFeeResult(
                ok=False,
                don_vi="ghtk",
                khong_ro_ket_qua=True,
                loi=f"Lỗi mạng/timeout khi tính phí GHTK: {type(exc).__name__}: {exc}",
            )

        try:
            data = resp.json()
        except Exception as exc:  # noqa: BLE001
            return ShippingFeeResult(
                ok=False,
                don_vi="ghtk",
                khong_ro_ket_qua=True,
                loi=f"GHTK tính phí trả HTTP {resp.status_code} JSON không hợp lệ: {exc}",
            )

        if not isinstance(data, dict):
            return ShippingFeeResult(
                ok=False,
                don_vi="ghtk",
                khong_ro_ket_qua=True,
                loi=f"GHTK tính phí phản hồi cấu trúc không hợp lệ (HTTP {resp.status_code}).",
            )
        if resp.status_code in (408, 429) or resp.status_code >= 500:
            msg = data.get("message") or resp.text[:160]
            return ShippingFeeResult(
                ok=False,
                don_vi="ghtk",
                khong_ro_ket_qua=True,
                loi=f"GHTK tạm gián đoạn khi tính phí (HTTP {resp.status_code}): {msg}",
                du_lieu_goc=data,
            )
        if not data.get("success"):
            msg = data.get("message") or resp.text[:160]
            return ShippingFeeResult(
                ok=False,
                don_vi="ghtk",
                loi=f"GHTK từ chối tính phí: {msg}",
                du_lieu_goc=data,
            )

        fee_obj = data.get("fee") or {}
        if not isinstance(fee_obj, dict):
            return ShippingFeeResult(
                ok=False,
                don_vi="ghtk",
                khong_ro_ket_qua=True,
                loi="GHTK trả success nhưng thiếu thông tin fee.",
                du_lieu_goc=data,
            )
        if fee_obj.get("delivery") is False:
            return ShippingFeeResult(
                ok=False,
                don_vi="ghtk",
                loi="GHTK hiện chưa hỗ trợ giao tới khu vực của địa chỉ này.",
                du_lieu_goc=data,
            )
        ship_only = max(0, _so(fee_obj.get("ship_fee_only")))
        total_fee = max(0, _so(fee_obj.get("fee")) or ship_only)
        insurance_fee = max(0, _so(fee_obj.get("insurance_fee")))
        return ShippingFeeResult(
            ok=True,
            don_vi="ghtk",
            phi_van_chuyen_vnd=total_fee,
            phi_dich_vu_vnd=ship_only or total_fee,
            phi_bao_hiem_vnd=insurance_fee,
            phi_cod_vnd=0,
            dich_vu_ap_dung=str(fee_obj.get("name") or params["transport"]),
            du_lieu_goc=fee_obj,
        )

    def _doc_phan_hoi_tao_don(
        self, data: Any, client_code: str, resp: httpx.Response,
    ) -> CreateWaybillResult:
        """Không chắc GHTK đã tạo hay chưa thì nói CHƯA RÕ, không nói từ chối."""
        if not isinstance(data, dict):
            return CreateWaybillResult(
                ok=False,
                khong_ro_ket_qua=True,
                client_order_code=client_code,
                don_vi="ghtk",
                loi=f"GHTK trả {resp.status_code}, thân không phải JSON (chưa rõ kết quả, cần đối soát)",
            )

        if not data.get("success"):
            loi_ghtk = data.get("error") or {}
            if isinstance(loi_ghtk, dict) and loi_ghtk.get("code") == "ORDER_ID_EXIST":
                nhan = str(loi_ghtk.get("ghtk_label") or "")
                # Mã đơn đã có trên GHTK — lần gọi trước đã thành công mà ta
                # không biết (đứt mạng, hoặc ghi CSDL hỏng sau đó). Nhận lại
                # mã cũ thay vì báo lỗi: báo lỗi là nhân viên tạo tay một vận
                # đơn THỨ HAI. Trừ khi đơn cũ đã huỷ — khi ấy phải có người quyết.
                if nhan and str(loi_ghtk.get("status")) != "-1":
                    return CreateWaybillResult(
                        ok=True,
                        ma_van_don=nhan,
                        don_vi="ghtk",
                        trang_thai_noi_bo=self.map_status(str(loi_ghtk.get("status"))) or _D.READY_TO_PICK,
                        thong_tin_them={"da_co_san": True, "ghtk": loi_ghtk},
                        client_order_code=client_code,
                    )
                return CreateWaybillResult(
                    ok=False,
                    can_nguoi_xac_nhan=True,
                    khong_ro_ket_qua=False,
                    client_order_code=client_code,
                    don_vi="ghtk",
                    loi=(f"Mã đơn {client_code} đã có trên GHTK ({nhan or 'không rõ mã'}) "
                         "và đơn đó đã huỷ. GHTK không cho dùng lại mã đơn — tạo tay trên trang GHTK."),
                )
            if resp.status_code == 408 or resp.status_code >= 500:
                return CreateWaybillResult(
                    ok=False,
                    khong_ro_ket_qua=True,
                    client_order_code=client_code,
                    don_vi="ghtk",
                    loi=(
                        f"GHTK trả HTTP {resp.status_code} (chưa rõ kết quả, cần đối soát): "
                        f"{data.get('message') or resp.text[:200]}"
                    ),
                )
            return CreateWaybillResult(
                ok=False,
                khong_ro_ket_qua=False,
                client_order_code=client_code,
                don_vi="ghtk",
                loi=f"GHTK từ chối tạo đơn: {data.get('message') or resp.text[:200]}",
            )

        o = data.get("order") or {}
        nhan = str(o.get("label") or "")
        if not nhan:
            return CreateWaybillResult(
                ok=False,
                khong_ro_ket_qua=True,
                client_order_code=client_code,
                don_vi="ghtk",
                thong_tin_them=data,
                loi="GHTK báo thành công nhưng không trả mã vận đơn — cần người kiểm trên trang GHTK",
            )
        return CreateWaybillResult(
            ok=True,
            ma_van_don=nhan,
            don_vi="ghtk",
            phi_van_chuyen=_so(o.get("fee")) + _so(o.get("insurance_fee")),
            ngay_du_kien_giao=_ngay_du_kien(o.get("estimated_deliver_time")),
            trang_thai_noi_bo=_D.READY_TO_PICK,
            thong_tin_them=o,
            client_order_code=client_code,
        )

    async def tao_van_don(self, req: CreateWaybillRequest) -> CreateWaybillResult:
        client_code = str(req.client_order_code or req.ma_don).strip()
        loi = self._thieu_cau_hinh()
        if loi:
            return CreateWaybillResult(
                ok=False,
                can_nguoi_xac_nhan=True,
                client_order_code=client_code,
                don_vi="ghtk",
                loi=loi,
            )

        dc = tach_dia_chi(req.khach_dia_chi)
        if dc is None:
            return CreateWaybillResult(
                ok=False,
                can_nguoi_xac_nhan=True,
                client_order_code=client_code,
                don_vi="ghtk",
                loi=("Không tách được địa chỉ thành số nhà/đường, phường/xã, "
                     f"quận/huyện, tỉnh/thành: '{req.khach_dia_chi}'. KHÔNG tạo "
                     "vận đơn để tránh gửi sai nơi. Hỏi lại khách địa chỉ dạng "
                     "'12 Lê Lợi, Phường Bến Nghé, Quận 1, TP Hồ Chí Minh' — hoặc "
                     "để nhân viên tạo vận đơn tay trên trang GHTK."),
            )

        products = [{
            "name": it.ten[:120],
            "product_code": it.ma,
            "quantity": it.so_luong,
            "price": it.don_gia,
            # weight_option=gram: khối lượng MỘT đơn vị, không phải cả dòng.
            "weight": max(1, it.khoi_luong_gram // max(1, it.so_luong)),
        } for it in req.items]

        # Chụp đồng thời cấu hình gửi đi trước khi gọi HTTP để đổi cấu hình
        # đồng thời ở tiến trình/yêu cầu khác không trộn URL, token và kho lấy hàng.
        api_url = self._api_url
        headers = self._headers()
        lay_hang = self._lay_hang()

        order: dict[str, Any] = {
            "id": client_code,
            **lay_hang,
            "name": req.khach_ten,
            "tel": req.khach_sdt,
            "address": dc["address"],
            "ward": dc["ward"],
            "district": dc["district"],
            "province": dc["province"],
            "hamlet": "Khác",
            # 0 = khách trả cả tiền hàng lẫn phí ship — cùng cách tính với
            # GHN (`payment_type_id: 2`), để đổi hãng không đổi giá khách trả.
            "is_freeship": 0,
            "pick_money": req.thu_ho_cod,
            "value": req.tong_tien,
            # GHTK cắt ghi chú ở 120 ký tự từ 24.02.2020.
            "note": (req.ghi_chu or "Mỹ phẩm, xin nhẹ tay")[:120],
            "weight_option": "gram",
            "total_weight": req.tong_khoi_luong_gram,
            "transport": "road",
            "pick_option": "cod",
        }

        try:
            async with httpx.AsyncClient(verify=ngu_canh_tls(), timeout=30.0) as client:
                resp = await client.post(f"{api_url}/services/shipment/order/?ver=1.5",
                                         headers=headers,
                                         json={"products": products, "order": order})
        except Exception as exc:  # noqa: BLE001
            # Đứt mạng / timeout giữa chừng: GHTK có thể ĐÃ tạo vận đơn.
            # Phải bật `khong_ro_ket_qua=True` để khoá `unknown_timeout` trong
            # `shipping_waybill_requests`, chặn tạo lại trùng trước khi đối soát.
            return CreateWaybillResult(
                ok=False,
                khong_ro_ket_qua=True,
                client_order_code=client_code,
                don_vi="ghtk",
                loi=f"Lỗi mạng khi gọi GHTK (chưa rõ kết quả, cần đối soát): {type(exc).__name__}: {exc}",
            )

        try:
            data = resp.json()
        except Exception as exc:  # noqa: BLE001
            return CreateWaybillResult(
                ok=False,
                khong_ro_ket_qua=True,
                client_order_code=client_code,
                don_vi="ghtk",
                loi=(
                    f"GHTK trả HTTP {resp.status_code}, thân không phải JSON "
                    f"(chưa rõ kết quả, cần đối soát): {type(exc).__name__}"
                ),
            )
        return self._doc_phan_hoi_tao_don(data, client_code, resp)

    async def tra_cuu_theo_ma_tham_chieu(
        self, client_order_code: str
    ) -> ClientCodeLookupResult:
        """Tra cứu vận đơn GHTK theo mã đối tác (`partner_id:{client_order_code}`).

        Chính sách an toàn (D-04 / VC-16):
        - Timeout, lỗi mạng, HTTP 401/403/408/429/5xx, phản hồi không phải JSON,
          lệch `partner_id`, thiếu `label_id` hoặc đơn đã huỷ (`-1`) => `indeterminate`
          để giữ khoá chống tạo vận đơn trùng.
        - Chỉ trả `not_found` khi GHTK phản hồi rõ ràng đơn không tồn tại.
        """
        client_code = str(client_order_code or "").strip()
        if not client_code or not self._k("GHTK_TOKEN"):
            return ClientCodeLookupResult(
                trang_thai="indeterminate",
                client_order_code=client_code,
                don_vi="ghtk",
                loi="Thiếu GHTK_TOKEN hoặc client_order_code để đối soát.",
            )

        api_url = self._api_url
        headers = self._headers()
        ma_ma_hoa = quote(client_code, safe="")
        try:
            async with httpx.AsyncClient(verify=ngu_canh_tls(), timeout=20.0) as client:
                resp = await client.get(
                    f"{api_url}/services/shipment/v2/partner_id:{ma_ma_hoa}",
                    headers=headers,
                )
        except Exception as exc:  # noqa: BLE001
            return ClientCodeLookupResult(
                trang_thai="indeterminate",
                client_order_code=client_code,
                don_vi="ghtk",
                loi=f"Lỗi mạng khi đối soát GHTK: {type(exc).__name__}: {exc}",
            )

        try:
            data = resp.json()
        except Exception as exc:  # noqa: BLE001
            return ClientCodeLookupResult(
                trang_thai="indeterminate",
                client_order_code=client_code,
                don_vi="ghtk",
                loi=f"GHTK trả HTTP {resp.status_code} không phải JSON khi đối soát: {type(exc).__name__}",
            )

        if not isinstance(data, dict):
            return ClientCodeLookupResult(
                trang_thai="indeterminate",
                client_order_code=client_code,
                don_vi="ghtk",
                loi=f"GHTK trả cấu trúc không hợp lệ (HTTP {resp.status_code}) khi đối soát.",
            )

        if resp.status_code in (401, 403, 408, 429) or resp.status_code >= 500:
            return ClientCodeLookupResult(
                trang_thai="indeterminate",
                client_order_code=client_code,
                don_vi="ghtk",
                du_lieu_goc=data,
                loi=(
                    f"GHTK trả HTTP {resp.status_code} khi đối soát: "
                    f"{data.get('message') or resp.text[:160]}"
                ),
            )

        if not data.get("success"):
            if resp.status_code in (200, 400, 404, 422):
                return ClientCodeLookupResult(
                    trang_thai="not_found",
                    client_order_code=client_code,
                    don_vi="ghtk",
                    du_lieu_goc=data,
                    loi=str(data.get("message") or "GHTK báo không tìm thấy đơn theo partner_id."),
                )
            return ClientCodeLookupResult(
                trang_thai="indeterminate",
                client_order_code=client_code,
                don_vi="ghtk",
                du_lieu_goc=data,
                loi=f"GHTK trả HTTP {resp.status_code}: {data.get('message') or ''}",
            )

        o = data.get("order") or {}
        if not isinstance(o, dict):
            return ClientCodeLookupResult(
                trang_thai="indeterminate",
                client_order_code=client_code,
                don_vi="ghtk",
                du_lieu_goc=data,
                loi="Phản hồi đối soát GHTK thiếu trường order hợp lệ.",
            )

        partner_id = str(o.get("partner_id") or "").strip()
        if partner_id and partner_id != client_code:
            return ClientCodeLookupResult(
                trang_thai="indeterminate",
                client_order_code=client_code,
                don_vi="ghtk",
                du_lieu_goc=o,
                loi=f"GHTK trả partner_id '{partner_id}' lệch với '{client_code}'.",
            )

        nhan = str(o.get("label_id") or o.get("label") or "").strip()
        if not nhan:
            return ClientCodeLookupResult(
                trang_thai="indeterminate",
                client_order_code=client_code,
                don_vi="ghtk",
                du_lieu_goc=o,
                loi="GHTK trả success=true nhưng thiếu mã vận đơn (label_id/label).",
            )

        goc = str(
            o.get("status")
            if o.get("status") is not None
            else (o.get("status_id") if o.get("status_id") is not None else "")
        ).strip()
        if goc == "-1":
            return ClientCodeLookupResult(
                trang_thai="indeterminate",
                client_order_code=client_code,
                don_vi="ghtk",
                du_lieu_goc=o,
                loi=(
                    f"Đơn đối tác '{client_code}' đã tồn tại trên GHTK ({nhan}) ở trạng thái đã huỷ (-1); "
                    "cần người vận hành kiểm tra thủ công."
                ),
            )

        phi_ship = _so(o.get("ship_money") if o.get("ship_money") is not None else o.get("fee"))
        phi_bao_hiem = _so(
            o.get("insurance") if o.get("insurance") is not None else o.get("insurance_fee")
        )
        return ClientCodeLookupResult(
            trang_thai="found",
            ma_van_don=nhan,
            client_order_code=client_code,
            don_vi="ghtk",
            phi_van_chuyen=phi_ship + phi_bao_hiem,
            ngay_du_kien_giao=_ngay_du_kien(o.get("deliver_date") or o.get("estimated_deliver_time")),
            trang_thai_noi_bo=self.map_status(goc) or _D.READY_TO_PICK,
            trang_thai_goc=goc,
            du_lieu_goc=o,
        )

    async def tra_cuu(self, ma_van_don: str) -> TrackingResult:
        def hong(loi: str, goc: str = "error") -> TrackingResult:
            return TrackingResult(ok=False, ma_van_don=ma_van_don, don_vi="ghtk",
                                  trang_thai_noi_bo=_D.DELIVERING, trang_thai_goc=goc, loi=loi)

        if not self._k("GHTK_TOKEN"):
            return hong("Chưa cấu hình GHTK_TOKEN", "unknown")
        try:
            async with httpx.AsyncClient(verify=ngu_canh_tls(), timeout=20.0) as client:
                resp = await client.get(f"{self._api_url}/services/shipment/v2/{ma_van_don}",
                                        headers=self._headers())
            data = resp.json()
        except Exception as exc:  # noqa: BLE001
            return hong(f"Lỗi mạng khi tra GHTK: {type(exc).__name__}", "network_error")
        if not isinstance(data, dict) or not data.get("success"):
            msg = data.get("message") if isinstance(data, dict) else resp.text[:120]
            return hong(f"Không tra được đơn GHTK: {msg}")

        o = data.get("order") or {}
        goc = str(o.get("status") or "")
        mo_ta = str(o.get("status_text") or "")
        st = self.map_status(goc)
        if st is None or self.chi_thong_tin(goc):
            # ok=False: `tra_cuu_van_don` chỉ ghi trạng thái xuống đơn khi ok.
            # Mã lạ hoặc mã chỉ-thông-tin không được ghi đè trạng thái đã biết.
            r = hong(f"GHTK báo «{mo_ta or goc}» — giữ nguyên trạng thái đơn, người kiểm nếu cần", goc)
            r.vi_tri_hien_tai = mo_ta
            return r
        return TrackingResult(ok=True, ma_van_don=ma_van_don, don_vi="ghtk",
                              trang_thai_noi_bo=st, trang_thai_goc=goc,
                              vi_tri_hien_tai=mo_ta,
                              ngay_du_kien_giao=_ngay_du_kien(o.get("deliver_date")))

    async def huy_van_don_chi_tiet(self, ma_van_don: str) -> CancelWaybillResult:
        """Hủy vận đơn GHTK, phân biệt rõ lỗi mạng/timeout (chưa rõ) vs hãng từ chối."""
        ma_sach = str(ma_van_don or "").strip()
        if not ma_sach:
            return CancelWaybillResult(
                trang_thai="rejected",
                ok=False,
                ma_van_don="",
                don_vi="ghtk",
                loi="Thiếu mã vận đơn GHTK để huỷ.",
            )
        if not self._k("GHTK_TOKEN"):
            return CancelWaybillResult(
                trang_thai="indeterminate",
                ok=False,
                ma_van_don=ma_sach,
                don_vi="ghtk",
                loi="Chưa cấu hình GHTK_TOKEN",
            )
        try:
            async with httpx.AsyncClient(verify=ngu_canh_tls(), timeout=20.0) as client:
                resp = await client.post(
                    f"{self._api_url}/services/shipment/cancel/{ma_sach}",
                    headers=self._headers(),
                )
        except Exception as exc:  # noqa: BLE001
            return CancelWaybillResult(
                trang_thai="indeterminate",
                ok=False,
                ma_van_don=ma_sach,
                don_vi="ghtk",
                loi=f"Lỗi mạng khi huỷ trên GHTK: {type(exc).__name__}",
            )

        try:
            data = resp.json()
        except Exception as exc:  # noqa: BLE001
            return CancelWaybillResult(
                trang_thai="indeterminate",
                ok=False,
                ma_van_don=ma_sach,
                don_vi="ghtk",
                loi=f"GHTK trả HTTP {resp.status_code} không phải JSON khi huỷ: {type(exc).__name__}",
            )

        if not isinstance(data, dict):
            return CancelWaybillResult(
                trang_thai="indeterminate",
                ok=False,
                ma_van_don=ma_sach,
                don_vi="ghtk",
                loi=f"GHTK phản hồi không hợp lệ khi huỷ (HTTP {resp.status_code}).",
            )

        if resp.status_code in (408, 429) or resp.status_code >= 500:
            msg = data.get("message") or resp.text[:120]
            return CancelWaybillResult(
                trang_thai="indeterminate",
                ok=False,
                ma_van_don=ma_sach,
                don_vi="ghtk",
                loi=f"GHTK trả HTTP {resp.status_code} khi huỷ (chưa rõ kết quả): {msg}",
                du_lieu_goc=data,
            )

        if data.get("success"):
            return CancelWaybillResult(
                trang_thai="cancelled",
                ok=True,
                ma_van_don=ma_sach,
                don_vi="ghtk",
                du_lieu_goc=data,
            )
        # GHTK chỉ cho huỷ khi đơn ở trạng thái 1, 2, 12 (chưa lấy hàng).
        msg = data.get("message") or resp.text[:120]
        return CancelWaybillResult(
            trang_thai="rejected",
            ok=False,
            ma_van_don=ma_sach,
            don_vi="ghtk",
            loi=f"GHTK không huỷ được: {msg}",
            du_lieu_goc=data,
        )

    async def huy_van_don(self, ma_van_don: str) -> tuple[bool, str]:
        kq = await self.huy_van_don_chi_tiet(ma_van_don)
        return kq.ok, kq.loi

    def parse_webhook(self, body: dict[str, Any], headers: dict[str, Any]) -> WebhookEventResult:
        # Xác thực ở lớp HTTP (service.kiem_bi_mat_webhook) — GHTK không ký
        # webhook; bí mật nằm trong URL khai với GHTK.
        nhan = str(body.get("label_id") or "").strip()
        ma_don = str(body.get("partner_id") or "").strip()
        goc = str(body.get("status_id") if body.get("status_id") is not None else "").strip()
        if not (nhan or ma_don) or not goc:
            return WebhookEventResult(hop_le=False, don_vi="ghtk",
                                      loi="webhook GHTK thiếu label_id/partner_id hoặc status_id",
                                      du_lieu_goc=body)
        return WebhookEventResult(
            hop_le=True, ma_don=ma_don, ma_van_don=nhan, don_vi="ghtk",
            trang_thai_goc=goc,
            trang_thai_noi_bo=None if self.chi_thong_tin(goc) else self.map_status(goc),
            chi_thong_tin=self.chi_thong_tin(goc),
            mo_ta=str(body.get("reason") or ""),
            # `time`: một số bản webhook GHTK cũ không có `action_time`. Vẫn qua
            # `_gio_su_kien` để mốc thiếu múi giờ hay ở tương lai lui về giờ nhận.
            thoi_gian=_gio_su_kien(body.get("action_time") or body.get("time")),
            du_lieu_goc=body,
        )


async def kiem_ket_noi(*, token: str, ma_doi_tac: str = "", api_url: str | None = None,
                       client: httpx.AsyncClient | None = None) -> tuple[bool, str, int]:
    """
    Token có sống không. CHỈ ĐỌC: danh sách giải pháp của shop là lời gọi rẻ
    nhất cần token mà không tạo gì. Tách khỏi provider để dashboard kiểm bằng
    giá trị CHƯA LƯU.
    """
    from agent import cau_hinh_dong

    goc = (api_url or cau_hinh_dong.lay("GHTK_API_URL")).rstrip("/")
    h = {"Token": token}
    if ma_doi_tac:
        h["X-Client-Source"] = ma_doi_tac
    t0 = time.perf_counter()
    dong = client is None
    client = client or httpx.AsyncClient(verify=ngu_canh_tls(), timeout=15.0)
    try:
        r = await client.get(f"{goc}/open/api/v1/shop/solution/list", headers=h)
    except httpx.HTTPError as exc:
        return False, f"{type(exc).__name__}: không nối được GHTK", int((time.perf_counter() - t0) * 1000)
    finally:
        if dong:
            await client.aclose()
    ms = int((time.perf_counter() - t0) * 1000)
    if r.status_code in (401, 403):
        return False, "GHTK từ chối token", ms
    try:
        du_lieu = r.json()
    except ValueError:
        return False, f"GHTK trả {r.status_code}, thân không phải JSON", ms
    if not isinstance(du_lieu, dict) or not du_lieu.get("success"):
        msg = du_lieu.get("message") if isinstance(du_lieu, dict) else ""
        return False, f"GHTK từ chối: {str(msg)[:120] or r.status_code}", ms
    return True, f"token hợp lệ · {ms}ms", ms
