"""
Triển khai kết nối API Giao Hàng Nhanh (GHN Open API v2).
Tài liệu tham khảo: https://api.ghn.vn/home/docs/detail
"""
from __future__ import annotations

import logging
import re
import time
import unicodedata
from contextvars import ContextVar
from datetime import datetime, timezone
from typing import Any

import httpx

from agent.core.tls import ngu_canh_tls
from agent import cau_hinh_dong
from agent.shipping.base import BaseShippingProvider, doc_thoi_gian_webhook
from agent.shipping.models import (
    CancelWaybillResult,
    ClientCodeLookupResult,
    CreateWaybillRequest,
    CreateWaybillResult,
    InternalShippingStatus,
    ShippingFeeRequest,
    ShippingFeeResult,
    TrackingResult,
    TrackingTimelineItem,
    WebhookEventResult,
)

logger = logging.getLogger(__name__)

_DISTRICTS_CACHE: list[dict[str, Any]] | None = None
_WARDS_CACHE: dict[int, list[dict[str, Any]]] = {}
_SHOP_ORIGIN_CACHE: dict[tuple[int, str, str], tuple[int, str]] = {}
# Mốc thế hệ đệm: tăng mỗi khi đổi GHN_API_URL để phản hồi in-flight cũ
# không ghi đè ngược vào cache sau khi đã chuyển môi trường (KN-08).
_CACHE_EPOCH: int = 0
_GHN_PHIEN_CHUP: ContextVar[tuple[str, str] | None] = ContextVar(
    "ghn_phien_chup", default=None
)


def xoa_cache_dia_chi() -> None:
    """Xoá đệm quận/phường khi đổi GHN_API_URL giữa Sandbox và Production."""
    global _DISTRICTS_CACHE, _CACHE_EPOCH
    _CACHE_EPOCH += 1
    _DISTRICTS_CACHE = None
    _WARDS_CACHE.clear()
    _SHOP_ORIGIN_CACHE.clear()


cau_hinh_dong.dang_ky_huy_cache("ghn", lambda: xoa_cache_dia_chi(), khoa=("GHN_API_URL",))


# Tiền tố hành chính cần bỏ khi so khớp. Phải khớp NGUYÊN TỪ.
#
# Bản trước dùng `.replace("quan", "")` — cắt mọi chỗ có ba chữ đó, kể cả khi
# nằm giữa một từ khác. Đo được:
#     "TP Ha Long, Quang Ninh"  ->  "ha long, g ninh"
#     "TP Tam Ky, Quang Nam"    ->  "tam ky, g nam"
# Năm tỉnh Quảng — Ninh, Nam, Bình, Trị, Ngãi — bị băm nát, nên không bao giờ
# khớp được quận, rồi rơi vào mặc định "Quận 1 TP.HCM" ở dưới. Hàng đi sai
# tỉnh mà không ai biết.
_TIEN_TO = ("thanh pho", "tinh", "quan", "huyen", "phuong", "xa", "thi tran",
            "thi xa", "tp", "q", "p", "h", "tt")

_TACH_TU = re.compile(r"[^a-z0-9]+")


def _norm(s: str) -> str:
    """Bỏ dấu, bỏ tiền tố hành chính — nhưng chỉ khi nó là MỘT TỪ RIÊNG."""
    s = unicodedata.normalize("NFD", str(s or "")).encode("ascii", "ignore").decode("utf-8")
    tu = [t for t in _TACH_TU.split(s.lower()) if t]
    return " ".join(t for t in tu if t not in _TIEN_TO)


def _doc_phan_hoi_tao_don(
    data: dict[str, Any], client_code: str, resp: httpx.Response,
) -> CreateWaybillResult:
    """Không chắc GHN đã tạo hay chưa thì nói CHƯA RÕ, không nói từ chối — từ chối là tạo lại, và thành hai vận đơn."""
    if not isinstance(data, dict):
        return CreateWaybillResult(
            ok=False,
            khong_ro_ket_qua=True,
            client_order_code=client_code,
            don_vi="ghn",
            loi=f"GHN phản hồi cấu trúc không hợp lệ (HTTP {resp.status_code}, cần đối soát)",
        )

    if resp.status_code == 408 or resp.status_code >= 500:
        msg = data.get("message") or data.get("code_message_value") or resp.text
        return CreateWaybillResult(
            ok=False,
            khong_ro_ket_qua=True,
            client_order_code=client_code,
            don_vi="ghn",
            loi=f"GHN trả HTTP {resp.status_code} (chưa rõ kết quả, cần đối soát): {msg}",
        )

    if resp.status_code != 200 or data.get("code") != 200:
        msg = data.get("message") or data.get("code_message_value") or resp.text
        if "FROM_ADDRESS_CONVERT_FAIL" in str(msg) or "SHOP_INFO_ERROR" in str(msg):
            msg += " (Vui lòng cập nhật đầy đủ Địa chỉ kho lấy hàng của shop trên trang quản lý GHN)"
        return CreateWaybillResult(
            ok=False,
            khong_ro_ket_qua=False,
            client_order_code=client_code,
            don_vi="ghn",
            loi=f"GHN từ chối tạo đơn: {msg}",
        )

    res_data = data.get("data") or {}
    if not isinstance(res_data, dict):
        res_data = {}
    tracking_code = str(res_data.get("order_code") or "").strip()
    if not tracking_code:
        return CreateWaybillResult(
            ok=False,
            khong_ro_ket_qua=True,
            client_order_code=client_code,
            don_vi="ghn",
            thong_tin_them=data,
            loi="GHN trả 200 nhưng thiếu order_code trong phản hồi (cần đối soát)",
        )

    total_fee = int(res_data.get("total_fee") or 0)
    expected_delivery = None
    if res_data.get("expected_delivery_time"):
        try:
            expected_delivery = datetime.fromisoformat(
                str(res_data["expected_delivery_time"]).replace("Z", "+00:00")
            )
        except Exception:
            pass

    return CreateWaybillResult(
        ok=True,
        ma_van_don=tracking_code,
        don_vi="ghn",
        phi_van_chuyen=total_fee,
        ngay_du_kien_giao=expected_delivery,
        trang_thai_noi_bo=InternalShippingStatus.READY_TO_PICK,
        thong_tin_them=res_data,
        client_order_code=client_code,
    )


class GHNShippingProvider(BaseShippingProvider):
    def __init__(
        self,
        api_url: str | None = None,
        token: str | None = None,
        shop_id: str | None = None,
    ) -> None:
        self._lay = cau_hinh_dong.lay
        self._api_url_co_dinh = api_url.rstrip("/") if api_url is not None else None
        self._token_co_dinh = token
        self._shop_id_co_dinh = shop_id

    # Đọc khoá và API URL MỖI LẦN gọi, không chụp lúc dựng — provider được cache
    # suốt đời tiến trình (service._PROVIDERS), nên đổi trên dashboard phải có
    # hiệu lực ngay trên tiến trình hiện tại.
    @property
    def _api_url(self) -> str:
        if self._api_url_co_dinh is not None:
            return self._api_url_co_dinh
        return str(self._lay("GHN_API_URL") or "").rstrip("/")
    @property
    def _token(self) -> str:
        if self._token_co_dinh is not None:
            return self._token_co_dinh
        return str(self._lay("GHN_TOKEN") or "")

    @property
    def _shop_id(self) -> str:
        if self._shop_id_co_dinh is not None:
            return self._shop_id_co_dinh
        return str(self._lay("GHN_SHOP_ID") or "")

    @property
    def code(self) -> str:
        return "ghn"

    @property
    def name(self) -> str:
        return "Giao Hàng Nhanh (GHN)"

    def _headers(self) -> dict[str, str]:
        """
        Header cho lời gọi thuộc về một cửa hàng cụ thể.

        `ShopId` KHÔNG còn tuỳ chọn: nó cho GHN biết lấy hàng ở kho nào, và
        thiếu nó thì mọi lời gọi tạo vận đơn đều bị từ chối. Bỏ header đi khi
        trống chỉ đẩy lỗi sang phía GHN, nơi thông báo nói bằng từ vựng của
        họ chứ không nói "bạn quên điền GHN_SHOP_ID".
        """
        return {
            "Content-Type": "application/json",
            "Token": self._token,
            "ShopId": str(self._shop_id),
        }

    async def _resolve_address(self, dia_chi: str) -> tuple[int | None, str | None]:
        """Tự động phân tích địa chỉ để lấy to_district_id và to_ward_code từ GHN."""
        global _DISTRICTS_CACHE, _WARDS_CACHE
        chup = _GHN_PHIEN_CHUP.get()
        goc = (chup[0] if chup is not None else self._api_url).rstrip("/")
        tok = chup[1] if chup is not None else self._token
        if not tok:
            return None, None

        addr_clean = _norm(dia_chi)
        epoch = _CACHE_EPOCH

        try:
            async with httpx.AsyncClient(verify=ngu_canh_tls(), timeout=10.0) as client:
                districts = _DISTRICTS_CACHE
                if districts is None:
                    res = await client.get(
                        f"{goc.replace('/v2', '')}/master-data/district",
                        headers={"Token": tok},
                    )
                    districts = (res.json().get("data") or []) if res.status_code == 200 else []
                    # Chỉ đệm danh sách THẬT. Đệm `[]` của một lần GHN trả
                    # 401/5xx thì nó sống tới khi đổi cấu hình: từ đó MỌI vận
                    # đơn báo "không xác định được quận", agent hỏi lại địa chỉ
                    # khách mãi, và không ai biết lỗi nằm ở GHN.
                    if not districts:
                        logger.warning("ghn: không lấy được danh sách quận/huyện (HTTP %s)",
                                       res.status_code)
                        return None, None
                    if _CACHE_EPOCH == epoch:
                        _DISTRICTS_CACHE = districts

                # 1. Tìm District
                matched_dist_id = None
                if districts:
                    for d in districts:
                        d_name = _norm(d.get("DistrictName", ""))
                        if d_name and (f" {d_name} " in f" {addr_clean} " or addr_clean.endswith(f" {d_name}")):
                            matched_dist_id = d.get("DistrictID")
                            break
                        # Kiểm tra name extension (ví dụ: Q1, Q.1)
                        for ext in d.get("NameExtension", []) or []:
                            ext_clean = _norm(ext)
                            if ext_clean and f" {ext_clean} " in f" {addr_clean} ":
                                matched_dist_id = d.get("DistrictID")
                                break
                        if matched_dist_id:
                            break

                # KHÔNG đoán. Không khớp được quận thì DỪNG.
                #
                # Bản trước mặc định về 1442 (Quận 1 TP.HCM). GHN định tuyến
                # theo `to_district_id`, KHÔNG theo chữ trong `to_address` —
                # nên vận đơn ghi địa chỉ Hạ Long mà kiện hàng đi Sài Gòn.
                # Shop trả phí giao lẫn phí hoàn, khách không nhận được hàng,
                # và không ai biết cho tới khi khách kêu.
                #
                # Hỏi lại khách một câu rẻ hơn nhiều so với gửi sai một tỉnh.
                if not matched_dist_id:
                    return None, None

                # 2. Tìm Ward
                matched_ward_code = None
                wards = _WARDS_CACHE.get(matched_dist_id)
                if wards is None:
                    res_w = await client.post(
                        f"{goc.replace('/v2', '')}/master-data/ward",
                        headers={"Token": tok},
                        json={"district_id": matched_dist_id},
                    )
                    wards = (res_w.json().get("data") or []) if res_w.status_code == 200 else []
                    # Cùng lý do như danh sách quận: không đệm kết quả hỏng.
                    if not wards:
                        logger.warning("ghn: không lấy được phường/xã của quận %s (HTTP %s)",
                                       matched_dist_id, res_w.status_code)
                        return None, None
                    if _CACHE_EPOCH == epoch:
                        _WARDS_CACHE[matched_dist_id] = wards

                for w in wards:
                    w_name = _norm(w.get("WardName", ""))
                    if w_name and (f" {w_name} " in f" {addr_clean} " or addr_clean.endswith(f" {w_name}")):
                        matched_ward_code = str(w.get("WardCode", ""))
                        break
                    for ext in w.get("NameExtension", []) or []:
                        ext_clean = _norm(ext)
                        if ext_clean and f" {ext_clean} " in f" {addr_clean} ":
                            matched_ward_code = str(w.get("WardCode", ""))
                            break
                    if matched_ward_code:
                        break

                # Lấy bừa phường đầu tiên trong quận cũng là đoán — chỉ
                # sai nhỏ hơn. Vẫn dừng.
                if not matched_ward_code:
                    return None, None

                return matched_dist_id, matched_ward_code
        except Exception as exc:  # noqa: BLE001
            # Mạng hỏng KHÔNG được biến thành "gửi về Quận 1". Trả None để
            # lớp trên báo lỗi và chuyển người — nhưng ghi lại: lớp trên chỉ
            # thấy "địa chỉ không rõ", nhìn vào đó không đoán được là GHN hỏng.
            logger.warning("ghn: không phân giải được địa chỉ (%s: %s)",
                           type(exc).__name__, exc)
            return None, None

    async def _lay_dia_chi_shop(
        self,
        *,
        api_url: str,
        token: str,
        shop_id: str,
    ) -> tuple[int | None, str | None, str, bool]:
        """Lấy `(from_district_id, from_ward_code)` của shop từ `shop/all` để tính phí chuẩn GHN."""
        epoch = _CACHE_EPOCH
        cache_key = (epoch, api_url, str(shop_id))
        cached = _SHOP_ORIGIN_CACHE.get(cache_key)
        if cached is not None:
            return cached[0], cached[1], "", False

        try:
            async with httpx.AsyncClient(verify=ngu_canh_tls(), timeout=15.0) as client:
                resp = await client.post(
                    f"{api_url}/shop/all",
                    headers={"Token": token, "Content-Type": "application/json"},
                    json={"offset": 0, "limit": 50},
                )
        except Exception as exc:  # noqa: BLE001
            return None, None, f"Lỗi mạng khi đọc địa chỉ kho GHN: {type(exc).__name__}: {exc}", True

        try:
            data = resp.json()
        except Exception as exc:  # noqa: BLE001
            return None, None, f"GHN shop/all trả HTTP {resp.status_code} không phải JSON: {exc}", True

        if not isinstance(data, dict):
            return None, None, "GHN shop/all phản hồi không hợp lệ.", True
        if resp.status_code in (408, 429) or resp.status_code >= 500:
            msg = data.get("message") or resp.text[:120]
            return None, None, f"GHN tạm gián đoạn khi đọc shop/all (HTTP {resp.status_code}): {msg}", True
        if resp.status_code != 200 or data.get("code") != 200:
            msg = data.get("message") or resp.text[:120]
            return None, None, f"GHN từ chối đọc thông tin shop ({shop_id}): {msg}", False

        shops = ((data.get("data") or {}).get("shops") or []) if isinstance(data.get("data"), dict) else []
        matched = next((s for s in shops if isinstance(s, dict) and str(s.get("_id")) == str(shop_id)), None)
        if matched is None:
            return None, None, f"Shop ID {shop_id} không thuộc tài khoản GHN hiện tại.", False

        from_dist_raw = matched.get("district_id")
        from_ward = str(matched.get("ward_code") or "").strip()
        try:
            from_dist = int(from_dist_raw) if from_dist_raw else None
        except (TypeError, ValueError):
            from_dist = None

        if (not from_dist or not from_ward) and str(matched.get("address") or "").strip():
            res_dist, res_ward = await self._resolve_address(str(matched.get("address") or ""))
            from_dist = from_dist or res_dist
            from_ward = from_ward or (res_ward or "")

        if not from_dist or not from_ward:
            return (
                None,
                None,
                "Không xác định được quận/phường kho lấy hàng của shop từ GHN; "
                "vui lòng kiểm tra địa chỉ cửa hàng trên cổng GHN.",
                False,
            )

        if _CACHE_EPOCH == epoch:
            _SHOP_ORIGIN_CACHE[cache_key] = (int(from_dist), str(from_ward))
        return int(from_dist), str(from_ward), "", False

    async def tinh_phi(self, req: ShippingFeeRequest) -> ShippingFeeResult:
        """Tính phí vận chuyển dự kiến trực tiếp từ GHN Open API v2 (`available-services` + `shipping-order/fee`)."""
        api_url = self._api_url
        token = self._token
        shop_id = self._shop_id
        thieu = [ten for ten, gia_tri in (("GHN_TOKEN", token), ("GHN_SHOP_ID", shop_id)) if not str(gia_tri or "").strip()]
        if thieu:
            return ShippingFeeResult(
                ok=False,
                don_vi="ghn",
                can_nguoi_xac_nhan=True,
                loi="Chưa cấu hình " + " và ".join(thieu) + " để tính phí GHN.",
            )

        if not str(req.khach_dia_chi or "").strip():
            return ShippingFeeResult(
                ok=False,
                don_vi="ghn",
                can_nguoi_xac_nhan=True,
                loi="Thiếu địa chỉ người nhận để tính phí GHN.",
            )

        tok_ctx = _GHN_PHIEN_CHUP.set((api_url, token))
        try:
            from_dist, from_ward, err_origin, origin_indet = await self._lay_dia_chi_shop(
                api_url=api_url,
                token=token,
                shop_id=shop_id,
            )
            if not from_dist or not from_ward:
                return ShippingFeeResult(
                    ok=False,
                    don_vi="ghn",
                    can_nguoi_xac_nhan=not origin_indet,
                    khong_ro_ket_qua=origin_indet,
                    loi=err_origin,
                )
            to_dist, to_ward = await self._resolve_address(req.khach_dia_chi)
        finally:
            _GHN_PHIEN_CHUP.reset(tok_ctx)

        if not to_dist or not to_ward:
            return ShippingFeeResult(
                ok=False,
                don_vi="ghn",
                can_nguoi_xac_nhan=True,
                loi=(
                    "Không xác định được quận/huyện và phường/xã từ địa chỉ: "
                    f"'{req.khach_dia_chi}'. Cần địa chỉ chi tiết hơn để hỏi giá cước GHN."
                ),
            )

        chosen_service_id = req.service_id
        chosen_service_type = int(req.service_type_id or 2)
        chosen_service_name = ""

        try:
            async with httpx.AsyncClient(verify=ngu_canh_tls(), timeout=20.0) as client:
                if chosen_service_id is None:
                    loi_svc, chosen_service_id, chosen_service_type, chosen_service_name = (
                        await self._chon_goi_dich_vu(
                            client, api_url=api_url, token=token, shop_id=shop_id,
                            from_dist=from_dist, to_dist=to_dist,
                            chosen_service_type=chosen_service_type,
                        )
                    )
                    if loi_svc is not None:
                        return loi_svc

                fee_payload: dict[str, Any] = {
                    "service_id": int(chosen_service_id),
                    "service_type_id": int(chosen_service_type),
                    "insurance_value": max(0, int(req.gia_tri_don_vnd or 0)),
                    "from_district_id": int(from_dist),
                    "from_ward_code": str(from_ward),
                    "to_district_id": int(to_dist),
                    "to_ward_code": str(to_ward),
                    "weight": max(1, int(req.tong_khoi_luong_gram or 500)),
                }
                if str(req.coupon or "").strip():
                    fee_payload["coupon"] = str(req.coupon).strip()
                resp = await client.post(
                    f"{api_url}/shipping-order/fee",
                    headers={
                        "Content-Type": "application/json",
                        "Token": token,
                        "ShopId": str(shop_id),
                    },
                    json=fee_payload,
                )
        except Exception as exc:  # noqa: BLE001
            return ShippingFeeResult(
                ok=False,
                don_vi="ghn",
                khong_ro_ket_qua=True,
                loi=f"Lỗi mạng/timeout khi tính phí GHN: {type(exc).__name__}: {exc}",
            )

        return self._doc_phan_hoi_tinh_phi(
            resp, chosen_service_id=chosen_service_id, chosen_service_name=chosen_service_name,
        )

    async def _chon_goi_dich_vu(
        self, client: httpx.AsyncClient, *, api_url: str, token: str, shop_id: Any,
        from_dist: Any, to_dist: Any, chosen_service_type: int,
    ) -> tuple[ShippingFeeResult | None, int, int, str]:
        """
        Hỏi GHN các gói dịch vụ khả dụng cho tuyến rồi chọn một gói.

        Trả (lỗi, service_id, service_type_id, tên gói); lỗi khác None thì ba
        giá trị sau không dùng. Ưu tiên gói đúng loại được yêu cầu, không có
        thì lấy gói đầu tiên GHN đưa ra — còn hơn báo "không tính được phí"
        cho một tuyến vẫn giao được.
        """
        svc_body = {
            "shop_id": int(shop_id) if str(shop_id).strip().isdigit() else shop_id,
            "from_district": int(from_dist),
            "to_district": int(to_dist),
        }
        svc_resp = await client.post(
            f"{api_url}/shipping-order/available-services",
            headers={"Content-Type": "application/json", "Token": token},
            json=svc_body,
        )
        try:
            svc_data = svc_resp.json()
        except Exception as exc:  # noqa: BLE001
            return ShippingFeeResult(
                ok=False,
                don_vi="ghn",
                khong_ro_ket_qua=True,
                loi=f"GHN available-services HTTP {svc_resp.status_code} JSON không hợp lệ: {exc}",
            ), 0, 0, ""
        if svc_resp.status_code in (408, 429) or svc_resp.status_code >= 500:
            return ShippingFeeResult(
                ok=False,
                don_vi="ghn",
                khong_ro_ket_qua=True,
                loi=f"GHN tạm gián đoạn khi lấy gói dịch vụ (HTTP {svc_resp.status_code}).",
                du_lieu_goc=svc_data if isinstance(svc_data, dict) else {},
            ), 0, 0, ""
        if not isinstance(svc_data, dict) or svc_resp.status_code != 200 or svc_data.get("code") != 200:
            msg = svc_data.get("message") if isinstance(svc_data, dict) else svc_resp.text[:160]
            return ShippingFeeResult(
                ok=False,
                don_vi="ghn",
                loi=f"GHN không lấy được dịch vụ vận chuyển khả dụng: {msg}",
                du_lieu_goc=svc_data if isinstance(svc_data, dict) else {},
            ), 0, 0, ""
        ds_svc = [s for s in (svc_data.get("data") or []) if isinstance(s, dict) and s.get("service_id")]
        if not ds_svc:
            return ShippingFeeResult(
                ok=False,
                don_vi="ghn",
                loi="GHN không có gói dịch vụ vận chuyển khả dụng cho tuyến địa chỉ này.",
                du_lieu_goc=svc_data,
            ), 0, 0, ""
        svc_chon = next(
            (s for s in ds_svc if int(s.get("service_type_id") or 0) == chosen_service_type),
            ds_svc[0],
        )
        return (
            None,
            int(svc_chon["service_id"]),
            int(svc_chon.get("service_type_id") or chosen_service_type),
            str(svc_chon.get("short_name") or ""),
        )

    @staticmethod
    def _doc_phan_hoi_tinh_phi(
        resp: httpx.Response, *, chosen_service_id: int | None, chosen_service_name: str,
    ) -> ShippingFeeResult:
        """
        Đọc phản hồi `shipping-order/fee`.

        Phân biệt "GHN từ chối" (sai tuyến, sai gói — hỏi lại cũng vậy) với
        "không rõ" (408/429/5xx, JSON hỏng — thử lại được): nơi gọi
        (`service.tinh_phi_van_chuyen`) trả 504 cho loại sau, 409 cho loại trước.
        """
        try:
            data = resp.json()
        except Exception as exc:  # noqa: BLE001
            return ShippingFeeResult(
                ok=False,
                don_vi="ghn",
                khong_ro_ket_qua=True,
                loi=f"GHN tính phí trả HTTP {resp.status_code} JSON không hợp lệ: {exc}",
            )

        if not isinstance(data, dict):
            return ShippingFeeResult(
                ok=False,
                don_vi="ghn",
                khong_ro_ket_qua=True,
                loi=f"GHN tính phí phản hồi cấu trúc không hợp lệ (HTTP {resp.status_code}).",
            )
        if resp.status_code in (408, 429) or resp.status_code >= 500:
            msg = data.get("message") or data.get("code_message_value") or resp.text[:160]
            return ShippingFeeResult(
                ok=False,
                don_vi="ghn",
                khong_ro_ket_qua=True,
                loi=f"GHN tạm gián đoạn khi tính phí (HTTP {resp.status_code}): {msg}",
                du_lieu_goc=data,
            )
        if resp.status_code != 200 or data.get("code") != 200:
            msg = data.get("message") or data.get("code_message_value") or resp.text[:160]
            return ShippingFeeResult(
                ok=False,
                don_vi="ghn",
                loi=f"GHN từ chối tính phí: {msg}",
                du_lieu_goc=data,
            )

        res_data = data.get("data") or {}
        if not isinstance(res_data, dict):
            return ShippingFeeResult(
                ok=False,
                don_vi="ghn",
                khong_ro_ket_qua=True,
                loi="GHN trả 200 nhưng thiếu chi tiết cước phí.",
                du_lieu_goc=data,
            )
        service_fee = max(0, int(res_data.get("service_fee") or 0))
        total_fee = max(0, int(res_data.get("total") or service_fee))
        insurance_fee = max(0, int(res_data.get("insurance_fee") or 0))
        cod_fee = max(0, int(res_data.get("cod_fee") or 0))
        return ShippingFeeResult(
            ok=True,
            don_vi="ghn",
            phi_van_chuyen_vnd=total_fee,
            phi_dich_vu_vnd=service_fee,
            phi_bao_hiem_vnd=insurance_fee,
            phi_cod_vnd=cod_fee,
            dich_vu_ap_dung=chosen_service_name or f"GHN #{chosen_service_id}",
            du_lieu_goc=res_data,
        )

    async def huy_van_don_chi_tiet(self, ma_van_don: str) -> CancelWaybillResult:
        """Hủy vận đơn GHN qua `POST /switch-status/cancel` và kiểm tra kết quả từng mã."""
        ma_sach = str(ma_van_don or "").strip()
        if not ma_sach:
            return CancelWaybillResult(
                trang_thai="rejected",
                ok=False,
                ma_van_don="",
                don_vi="ghn",
                loi="Thiếu mã vận đơn GHN để hủy.",
            )
        api_url = self._api_url
        token = self._token
        shop_id = self._shop_id
        if not str(token or "").strip() or not str(shop_id or "").strip():
            return CancelWaybillResult(
                trang_thai="indeterminate",
                ok=False,
                ma_van_don=ma_sach,
                don_vi="ghn",
                loi="Chưa cấu hình đầy đủ GHN_TOKEN hoặc GHN_SHOP_ID để gọi hủy vận đơn.",
            )

        try:
            async with httpx.AsyncClient(verify=ngu_canh_tls(), timeout=20.0) as client:
                resp = await client.post(
                    f"{api_url}/switch-status/cancel",
                    headers={
                        "Content-Type": "application/json",
                        "Token": token,
                        "ShopId": str(shop_id),
                    },
                    json={"order_codes": [ma_sach]},
                )
        except Exception as exc:  # noqa: BLE001
            return CancelWaybillResult(
                trang_thai="indeterminate",
                ok=False,
                ma_van_don=ma_sach,
                don_vi="ghn",
                loi=f"Lỗi mạng/timeout khi hủy vận đơn GHN: {type(exc).__name__}: {exc}",
            )

        try:
            data = resp.json()
        except Exception as exc:  # noqa: BLE001
            return CancelWaybillResult(
                trang_thai="indeterminate",
                ok=False,
                ma_van_don=ma_sach,
                don_vi="ghn",
                loi=f"GHN hủy vận đơn HTTP {resp.status_code} JSON không hợp lệ: {exc}",
            )

        if not isinstance(data, dict):
            return CancelWaybillResult(
                trang_thai="indeterminate",
                ok=False,
                ma_van_don=ma_sach,
                don_vi="ghn",
                loi=f"GHN phản hồi cấu trúc không hợp lệ khi hủy vận đơn (HTTP {resp.status_code}).",
            )

        if resp.status_code in (408, 429) or resp.status_code >= 500:
            msg = data.get("message") or data.get("code_message_value") or resp.text[:160]
            return CancelWaybillResult(
                trang_thai="indeterminate",
                ok=False,
                ma_van_don=ma_sach,
                don_vi="ghn",
                loi=f"GHN trả HTTP {resp.status_code} khi hủy vận đơn (chưa rõ kết quả): {msg}",
                du_lieu_goc=data,
            )

        if resp.status_code != 200 or data.get("code") != 200:
            msg = data.get("message") or data.get("code_message_value") or resp.text[:160]
            return CancelWaybillResult(
                trang_thai="rejected",
                ok=False,
                ma_van_don=ma_sach,
                don_vi="ghn",
                loi=f"GHN không hủy được vận đơn {ma_sach}: {msg}",
                du_lieu_goc=data,
            )

        items = data.get("data")
        if not isinstance(items, list) or not items:
            return CancelWaybillResult(
                trang_thai="indeterminate",
                ok=False,
                ma_van_don=ma_sach,
                don_vi="ghn",
                loi="GHN trả 200 nhưng thiếu danh sách kết quả hủy vận đơn.",
                du_lieu_goc=data,
            )

        matched = next(
            (
                it for it in items
                if isinstance(it, dict) and str(it.get("order_code") or "").strip() == ma_sach
            ),
            items[0] if len(items) == 1 and isinstance(items[0], dict) and not str(items[0].get("order_code") or "").strip() else None,
        )
        if not isinstance(matched, dict):
            return CancelWaybillResult(
                trang_thai="indeterminate",
                ok=False,
                ma_van_don=ma_sach,
                don_vi="ghn",
                loi=f"GHN không trả về trạng thái hủy khớp với mã {ma_sach}.",
                du_lieu_goc=data,
            )

        if matched.get("result") is True:
            return CancelWaybillResult(
                trang_thai="cancelled",
                ok=True,
                ma_van_don=ma_sach,
                don_vi="ghn",
                du_lieu_goc=data,
            )

        err_msg = str(matched.get("message") or data.get("message") or "Hãng từ chối hủy vận đơn").strip()
        return CancelWaybillResult(
            trang_thai="rejected",
            ok=False,
            ma_van_don=ma_sach,
            don_vi="ghn",
            loi=f"GHN từ chối hủy vận đơn {ma_sach}: {err_msg}",
            du_lieu_goc=data,
        )

    async def huy_van_don(self, ma_van_don: str) -> tuple[bool, str]:
        kq = await self.huy_van_don_chi_tiet(ma_van_don)
        return kq.ok, kq.loi

    async def tao_van_don(self, req: CreateWaybillRequest) -> CreateWaybillResult:
        client_code = str(req.client_order_code or req.ma_don).strip()
        # Chụp trọn bộ endpoint + credential MỘT LẦN ở đầu lời gọi để không
        # trộn URL cũ với Token/ShopId mới nếu cấu hình đồng bộ giữa chừng (KN-08).
        api_url = self._api_url
        token = self._token
        shop_id = self._shop_id
        thieu = [ten for ten, gia_tri in (
            ("GHN_TOKEN", token), ("GHN_SHOP_ID", shop_id),
        ) if not str(gia_tri or "").strip()]
        if thieu:
            return CreateWaybillResult(
                ok=False,
                can_nguoi_xac_nhan=True,
                client_order_code=client_code,
                don_vi="ghn",
                loi=(
                    "Chưa cấu hình " + " và ".join(thieu) + " trong .env. "
                    "Lấy ở GHN → Quản lý cửa hàng: Token nằm ở mục API, "
                    "ShopId là mã cửa hàng. Không có ShopId thì GHN không "
                    "biết lấy hàng ở kho nào."
                ),
            )

        url = f"{api_url}/shipping-order/create"
        headers = {
            "Content-Type": "application/json",
            "Token": token,
            "ShopId": str(shop_id),
        }

        items_payload = [
            {
                "name": it.ten,
                "code": it.ma,
                "quantity": it.so_luong,
                "price": it.don_gia,
                "weight": it.khoi_luong_gram,
            }
            for it in req.items
        ]

        tok_ctx = _GHN_PHIEN_CHUP.set((api_url, token))
        try:
            dist_id, ward_code = await self._resolve_address(req.khach_dia_chi)
        finally:
            _GHN_PHIEN_CHUP.reset(tok_ctx)
        if not dist_id or not ward_code:
            return CreateWaybillResult(
                ok=False,
                can_nguoi_xac_nhan=True,
                client_order_code=client_code,
                don_vi="ghn",
                loi=(
                    "Không xác định được quận/huyện và phường/xã từ địa chỉ: "
                    f"'{req.khach_dia_chi}'. KHÔNG tạo vận đơn để tránh gửi "
                    "sai nơi. Hỏi lại khách địa chỉ đầy đủ gồm số nhà, đường, "
                    "phường/xã, quận/huyện, tỉnh/thành — hoặc để nhân viên "
                    "tạo vận đơn tay trên trang GHN."
                ),
            )

        payload: dict[str, Any] = {
            "payment_type_id": 2,
            "note": req.ghi_chu or "Mỹ phẩm, xin nhẹ tay",
            "required_note": req.yeu_cau_giao or "KHONGCHOXEMHANG",
            "client_order_code": client_code,
            "to_name": req.khach_ten,
            "to_phone": req.khach_sdt,
            "to_address": req.khach_dia_chi,
            "to_district_id": dist_id,
            "to_ward_code": ward_code,
            "weight": req.tong_khoi_luong_gram,
            "cod_amount": req.thu_ho_cod,
            "service_type_id": 2,
            "items": items_payload,
        }

        try:
            async with httpx.AsyncClient(verify=ngu_canh_tls(), timeout=30.0) as client:
                resp = await client.post(url, headers=headers, json=payload)
        except Exception as exc:
            return CreateWaybillResult(
                ok=False,
                khong_ro_ket_qua=True,
                client_order_code=client_code,
                don_vi="ghn",
                loi=(
                    "Chưa rõ GHN đã tạo vận đơn hay chưa (timeout/lỗi kết nối): "
                    f"{type(exc).__name__}: {exc}"
                ),
            )

        try:
            data = resp.json()
        except Exception as exc:
            return CreateWaybillResult(
                ok=False,
                khong_ro_ket_qua=True,
                client_order_code=client_code,
                don_vi="ghn",
                loi=(
                    f"GHN phản hồi HTTP {resp.status_code} không đọc được JSON "
                    f"(chưa rõ kết quả): {type(exc).__name__}: {exc}"
                ),
            )

        return _doc_phan_hoi_tao_don(data, client_code, resp)

    def _doc_van_don_tra_ve(self, data: dict[str, Any], client_code: str) -> ClientCodeLookupResult:
        """Chỉ nhận đúng MỘT vận đơn khớp mã tham chiếu; còn lại là chưa kết luận được."""
        raw = data.get("data")
        if isinstance(raw, list):
            matches = [
                it for it in raw
                if isinstance(it, dict)
                and str(it.get("order_code") or "").strip()
                and (
                    not str(it.get("client_order_code") or "").strip()
                    or str(it.get("client_order_code")).strip() == client_code
                )
            ]
            distinct_codes = {str(it.get("order_code")).strip() for it in matches}
            if len(distinct_codes) > 1:
                return ClientCodeLookupResult(
                    trang_thai="indeterminate",
                    client_order_code=client_code,
                    don_vi="ghn",
                    loi="GHN có nhiều hơn một vận đơn trùng client_order_code; cần nhân viên đối soát thủ công.",
                    du_lieu_goc={"matches": matches},
                )
            if len(matches) == 1:
                raw = matches[0]
            elif len(raw) == 0:
                return ClientCodeLookupResult(
                    trang_thai="not_found",
                    client_order_code=client_code,
                    don_vi="ghn",
                    loi="GHN trả danh sách rỗng cho client_order_code.",
                    du_lieu_goc=data,
                )
            else:
                return ClientCodeLookupResult(
                    trang_thai="indeterminate",
                    client_order_code=client_code,
                    don_vi="ghn",
                    loi="Phản hồi GHN không khớp client_order_code.",
                    du_lieu_goc=data,
                )

        if not isinstance(raw, dict):
            return ClientCodeLookupResult(
                trang_thai="indeterminate",
                client_order_code=client_code,
                don_vi="ghn",
                loi="GHN trả 200 nhưng data không chứa thông tin vận đơn.",
                du_lieu_goc=data,
            )

        ret_client = str(raw.get("client_order_code") or "").strip()
        if ret_client and ret_client != client_code:
            return ClientCodeLookupResult(
                trang_thai="indeterminate",
                client_order_code=client_code,
                don_vi="ghn",
                loi=f"GHN trả client_order_code lệch ({ret_client} != {client_code}).",
                du_lieu_goc=raw,
            )

        order_code = str(raw.get("order_code") or "").strip()
        if not order_code:
            return ClientCodeLookupResult(
                trang_thai="indeterminate",
                client_order_code=client_code,
                don_vi="ghn",
                loi="GHN trả 200 nhưng thiếu order_code.",
                du_lieu_goc=raw,
            )

        status_raw = str(raw.get("status") or "").strip()
        internal_status = self.map_status(status_raw) if status_raw else None
        total_fee = int(raw.get("total_fee") or raw.get("cod_fee") or 0)
        expected_delivery = None
        if raw.get("expected_delivery_time") or raw.get("leadtime"):
            ts = raw.get("expected_delivery_time") or raw.get("leadtime")
            try:
                expected_delivery = datetime.fromisoformat(str(ts).replace("Z", "+00:00"))
            except Exception:
                pass
        return ClientCodeLookupResult(
            trang_thai="found",
            ma_van_don=order_code,
            client_order_code=client_code,
            don_vi="ghn",
            phi_van_chuyen=total_fee,
            ngay_du_kien_giao=expected_delivery,
            trang_thai_noi_bo=internal_status,
            trang_thai_goc=status_raw,
            du_lieu_goc=raw,
        )

    async def tra_cuu_theo_ma_tham_chieu(
        self, client_order_code: str
    ) -> ClientCodeLookupResult:
        """
        Tra cứu đơn GHN theo `client_order_code` qua API chính thức v2:
        `GET /shiip/public-api/v2/shipping-order/detail-by-client-code`.

        Chính sách an toàn:
        - Lỗi mạng, timeout, HTTP >= 500, JSON lỗi, mismatch client_order_code,
          hoặc nhiều vận đơn trùng một client_order_code => `indeterminate`.
        - Chỉ trả `not_found` khi GHN xác nhận rõ đơn không tồn tại.
        """
        client_code = str(client_order_code or "").strip()
        if not client_code or not str(self._token or "").strip() or not str(self._shop_id or "").strip():
            return ClientCodeLookupResult(
                trang_thai="indeterminate",
                client_order_code=client_code,
                don_vi="ghn",
                loi="Thiếu GHN_TOKEN, GHN_SHOP_ID hoặc client_order_code để đối soát.",
            )

        url = f"{self._api_url}/shipping-order/detail-by-client-code"
        try:
            async with httpx.AsyncClient(verify=ngu_canh_tls(), timeout=20.0) as client:
                resp = await client.get(
                    url,
                    headers=self._headers(),
                    params={"client_order_code": client_code},
                )
        except Exception as exc:
            return ClientCodeLookupResult(
                trang_thai="indeterminate",
                client_order_code=client_code,
                don_vi="ghn",
                loi=f"Lỗi mạng/timeout khi đối soát GHN: {type(exc).__name__}: {exc}",
            )

        try:
            data = resp.json()
        except Exception as exc:
            return ClientCodeLookupResult(
                trang_thai="indeterminate",
                client_order_code=client_code,
                don_vi="ghn",
                loi=f"GHN đối soát HTTP {resp.status_code} JSON không hợp lệ: {exc}",
            )

        if not isinstance(data, dict):
            return ClientCodeLookupResult(
                trang_thai="indeterminate",
                client_order_code=client_code,
                don_vi="ghn",
                loi=f"GHN đối soát phản hồi không đúng dạng JSON object (HTTP {resp.status_code}).",
            )

        if resp.status_code >= 500 or resp.status_code in (401, 403, 408, 429):
            msg = str(data.get("message") or data.get("code_message_value") or resp.text)
            return ClientCodeLookupResult(
                trang_thai="indeterminate",
                client_order_code=client_code,
                don_vi="ghn",
                loi=f"GHN chưa kết luận được khi đối soát (HTTP {resp.status_code}): {msg}",
                du_lieu_goc=data,
            )

        if resp.status_code == 200 and data.get("code") == 200:
            return self._doc_van_don_tra_ve(data, client_code)

        msg = str(data.get("message") or data.get("code_message_value") or "").strip()
        code_val = str(data.get("code_message_value") or "").upper()
        lower_msg = msg.lower()
        not_found_markers = ("ORDER_NOT_FOUND", "NOT_FOUND", "NOT FOUND")
        if (
            any(m in code_val or m in msg.upper() for m in not_found_markers)
            or "không tìm thấy" in lower_msg
            or "không tồn tại" in lower_msg
            or resp.status_code == 404
        ):
            return ClientCodeLookupResult(
                trang_thai="not_found",
                client_order_code=client_code,
                don_vi="ghn",
                loi=msg or "GHN xác nhận không tìm thấy vận đơn theo client_order_code.",
                du_lieu_goc=data,
            )

        return ClientCodeLookupResult(
            trang_thai="indeterminate",
            client_order_code=client_code,
            don_vi="ghn",
            loi=f"GHN đối soát phản hồi không rõ: {msg or resp.text[:160]}",
            du_lieu_goc=data,
        )

    async def tra_cuu(self, ma_van_don: str) -> TrackingResult:
        if not self._token:
            return TrackingResult(
                ok=False,
                ma_van_don=ma_van_don,
                don_vi="ghn",
                trang_thai_noi_bo=InternalShippingStatus.DELIVERING,
                trang_thai_goc="unknown",
                loi="Chưa cấu hình GHN_TOKEN trong .env",
            )

        url = f"{self._api_url}/shipping-order/detail"
        payload = {"order_code": ma_van_don}

        try:
            async with httpx.AsyncClient(verify=ngu_canh_tls(), timeout=20.0) as client:
                resp = await client.post(url, headers=self._headers(), json=payload)
                data = resp.json()

            if resp.status_code != 200 or data.get("code") != 200:
                msg = data.get("message") or resp.text
                return TrackingResult(
                    ok=False,
                    ma_van_don=ma_van_don,
                    don_vi="ghn",
                    trang_thai_noi_bo=InternalShippingStatus.DELIVERING,
                    trang_thai_goc="error",
                    loi=f"Không tra cứu được đơn GHN: {msg}",
                )

            d = data.get("data", {})
            carrier_status = str(d.get("status") or "")
            internal_status = self.map_status(carrier_status)
            station = str(d.get("station_name") or d.get("to_address") or "")

            timeline = []
            for log in d.get("log", []):
                t_str = log.get("updated_date")
                t_dt = datetime.now(timezone.utc)
                if t_str:
                    try:
                        t_dt = datetime.fromisoformat(t_str.replace("Z", "+00:00"))
                    except Exception:
                        pass
                st = str(log.get("status", ""))
                st_noi_bo = self.map_status(st)
                if st_noi_bo is None:
                    # Mốc lịch sử mang mã lạ: bỏ mốc đó, không gán bừa
                    # "đang giao" — hợp đồng của `map_status`.
                    continue
                timeline.append(
                    TrackingTimelineItem(
                        thoi_gian=t_dt,
                        trang_thai_hang=st,
                        trang_thai_noi_bo=st_noi_bo,
                        dia_diem=str(log.get("station", "")),
                        mo_ta=str(log.get("status_name", "")),
                    )
                )

            if internal_status is None:
                # Mã hiện tại lạ: KHÔNG được báo `ok` — `tra_cuu_van_don` sẽ
                # ghi trạng thái xuống đơn, và trước 23.10.2026 nó gọi
                # `.value` trên None rồi nổ ngay giữa lượt tra cứu của khách.
                # `ok=False` thì không ghi gì; trạng thái đi kèm chỉ là chỗ
                # giữ như các nhánh lỗi khác, người đọc `loi` biết phải kiểm.
                return TrackingResult(
                    ok=False,
                    ma_van_don=ma_van_don,
                    don_vi="ghn",
                    trang_thai_noi_bo=InternalShippingStatus.DELIVERING,
                    trang_thai_goc=carrier_status,
                    vi_tri_hien_tai=station,
                    lich_su=timeline,
                    loi=f"GHN trả trạng thái chưa nhận ra: {carrier_status!r} — cần người kiểm",
                )

            return TrackingResult(
                ok=True,
                ma_van_don=ma_van_don,
                don_vi="ghn",
                trang_thai_noi_bo=internal_status,
                trang_thai_goc=carrier_status,
                vi_tri_hien_tai=station,
                lich_su=timeline,
            )
        except Exception as exc:
            return TrackingResult(
                ok=False,
                ma_van_don=ma_van_don,
                don_vi="ghn",
                trang_thai_noi_bo=InternalShippingStatus.DELIVERING,
                trang_thai_goc="network_error",
                loi=f"Lỗi mạng khi tra cứu GHN: {exc}",
            )

    def parse_webhook(
        self, body: dict[str, Any], headers: dict[str, Any]
    ) -> WebhookEventResult:
        # KHÔNG xác thực ở đây — xem `service.kiem_bi_mat_webhook`.
        #
        # Bản trước tự kiểm chữ ký tại chỗ và có hai lỗ hổng chồng nhau:
        #   `if secret:` -> chưa cấu hình thì bỏ qua toàn bộ
        #   `if sig:`    -> kẻ gọi chỉ cần KHÔNG gửi header là đi thẳng qua
        # Và nó ký trên `str(body)` — chuỗi repr của dict Python, không phải
        # body thô — nên kể cả khi có chữ ký thật cũng không bao giờ khớp.
        #
        # Ngoài ra GHN KHÔNG ký webhook: tài liệu của họ chỉ có "điền URL
        # callback". Bảo vệ đúng cách là bí mật nằm trong chính URL, kiểm ở
        # lớp HTTP cho mọi hãng — một chỗ, không phải mỗi hãng một kiểu.

        order_code = str(body.get("OrderCode") or body.get("order_code") or "")
        client_code = str(body.get("ClientOrderCode") or body.get("client_order_code") or "")
        status = str(body.get("Status") or body.get("status") or "")
        desc = str(body.get("Description") or body.get("description") or "")
        thoi_gian = doc_thoi_gian_webhook(body.get("Time") or body.get("time"))

        return WebhookEventResult(
            hop_le=True,
            ma_don=client_code,
            ma_van_don=order_code,
            don_vi="ghn",
            trang_thai_goc=status,
            trang_thai_noi_bo=self.map_status(status),
            mo_ta=desc,
            thoi_gian=thoi_gian,
            du_lieu_goc=body,
        )


async def kiem_ket_noi(
    *, token: str, shop_id: str, api_url: str | None = None,
    client: httpx.AsyncClient | None = None,
) -> tuple[bool, str, int]:
    """
    Token có sống và shop id có thuộc tài khoản này không. CHỈ ĐỌC.

    `shop/all` là lời gọi rẻ nhất cần token mà không tạo gì. Tách riêng khỏi
    `GHNShippingProvider` để dashboard kiểm bằng giá trị CHƯA LƯU.
    """
    goc = (api_url or cau_hinh_dong.lay("GHN_API_URL")).rstrip("/")
    t0 = time.perf_counter()
    dong = client is None
    client = client or httpx.AsyncClient(verify=ngu_canh_tls(), timeout=15.0)
    try:
        r = await client.post(
            f"{goc}/shop/all",
            headers={"Token": token, "Content-Type": "application/json"},
            json={"offset": 0, "limit": 50},
        )
    except httpx.HTTPError as exc:
        return False, f"{type(exc).__name__}: không nối được GHN", int((time.perf_counter() - t0) * 1000)
    finally:
        if dong:
            await client.aclose()
    ms = int((time.perf_counter() - t0) * 1000)
    if r.status_code in (401, 403):
        return False, "GHN từ chối token", ms
    if r.status_code >= 400:
        return False, f"GHN {r.status_code}: {r.text[:120]}", ms
    try:
        du_lieu = r.json()
        shops = ((du_lieu.get("data") or {}).get("shops") or []) if isinstance(du_lieu, dict) else None
    except ValueError:
        shops = None
    if shops is None:
        # 200 mà thân không phải JSON/đối tượng: GHN đổi hình dạng, hoặc một
        # proxy chen vào. Hàm này là phép kiểm cho dashboard — phải TRẢ LỜI,
        # không được ném.
        return False, "GHN trả về 200 nhưng thân không phải JSON như mong đợi", ms
    ids = {str(s.get("_id")) for s in shops}
    if shop_id and str(shop_id) not in ids:
        return False, f"token đúng nhưng shop id {shop_id} không thuộc tài khoản này", ms
    return True, f"{len(shops)} shop · {ms}ms", ms
