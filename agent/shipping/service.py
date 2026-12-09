"""
Bộ điều phối nghiệp vụ vận chuyển: 4 chốt kiểm duyệt, xử lý Webhook và tra cứu Real-time.
"""
from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping, Sequence
from contextlib import suppress
from contextvars import ContextVar
import hashlib
import hmac
import uuid
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urlsplit

from agent import db
from agent.config import settings
from agent.core import cong_viec, kho
from agent.core.thao_tac_don import _items_tu_json
from . import doi_soat
from .base import BaseShippingProvider
from .ghn import GHNShippingProvider
from .ghtk import GHTKShippingProvider
from .mock import MockShippingProvider
from .models import (
    CreateWaybillRequest,
    CreateWaybillResult,
    InternalShippingStatus,
    ShippingFeeRequest,
    ShippingItem,
    TRANG_THAI_DA_LAY_HANG,
    TrackingResult,
    WebhookEventResult,
)

_jsonb = doi_soat._jsonb
YEU_CAU_GIAO_HOP_LE = frozenset({"KHONGCHOXEMHANG", "CHOXEMHANGKHONGTHU", "CHOTHUHANG"})


_PROVIDERS: dict[str, BaseShippingProvider] = {}
HANG_THAT = ("ghn", "ghtk")
NHAN_HANG_VAN_CHUYEN: dict[str, str] = {
    "ghn": "Giao Hàng Nhanh (GHN)",
    "ghtk": "Giao Hàng Tiết Kiệm (GHTK)",
    "none": "Không sử dụng dịch vụ vận chuyển",
}
_VAN_TAY_XAC_NHAN: ContextVar[str] = ContextVar("shipping_van_tay_xac_nhan", default="")


def hang_van_chuyen_hien_hanh() -> str:
    """Giá trị SHIPPING_PROVIDER hiện hành (ưu tiên CSDL, dự phòng .env).

    Chuẩn hoá rỗng / 'khong' / 'khong_dung' về 'none'. Giữ nguyên 'mock' nếu
    chỉ cấu hình trong .env (phục vụ kiểm thử kỹ thuật), còn nghiệp vụ vận hành
    luôn kiểm `in HANG_THAT`. Hỏng-đóng trả 'none' khi CSDL lỗi đọc/giải mã.
    """
    from agent import cau_hinh_dong

    if cau_hinh_dong.loi_doc("SHIPPING_PROVIDER"):
        return "none"
    raw = (cau_hinh_dong.lay("SHIPPING_PROVIDER") or "").strip().lower()
    if raw in ("", "none", "khong", "khong_dung"):
        return "none"
    return raw


def hang_van_chuyen_dang_su_dung() -> str | None:
    """Hãng vận chuyển thật đang được kích hoạt sử dụng (`ghn` / `ghtk`), hoặc None."""
    hang = hang_van_chuyen_hien_hanh()
    return hang if hang in HANG_THAT else None


def moi_truong_hang(hang: str) -> str | None:
    """Xác định môi trường (`production` / `sandbox` / None) từ URL chính thức của hãng."""
    from agent import cau_hinh_dong

    ma = (hang or "").strip().lower()
    if ma == "ghn":
        host = (urlsplit(cau_hinh_dong.lay("GHN_API_URL") or "").hostname or "").lower()
        if host == "dev-online-gateway.ghn.vn" or (
            host.endswith(".ghn.vn")
            and any(tu in host for tu in ("dev-online", "sandbox", "staging"))
        ):
            return "sandbox"
        if host in {"online-gateway.ghn.vn", "fe-online-gateway.ghn.vn"}:
            return "production"
        return None
    if ma == "ghtk":
        host = (urlsplit(cau_hinh_dong.lay("GHTK_API_URL") or "").hostname or "").lower()
        if host in {"services-staging.ghtklab.com", "khachhang-staging.ghtklab.com"} or (
            host.endswith((".ghtklab.com", ".giaohangtietkiem.vn", ".ghtk.vn"))
            and any(tu in host for tu in ("staging", "sandbox"))
        ):
            return "sandbox"
        if host in {"services.giaohangtietkiem.vn", "services.ghtk.vn"}:
            return "production"
        return None
    return None


def tom_tat_tai_khoan_hang(hang: str) -> str:
    """Tóm tắt KHÔNG bí mật của tài khoản/kho đang cấu hình để hiển thị khi xác nhận tạo vận đơn."""
    from agent import cau_hinh_dong

    ma = (hang or "").strip().lower()
    if ma == "ghn":
        shop = (cau_hinh_dong.lay("GHN_SHOP_ID") or "").strip()
        return f"Shop ID {shop}" if shop else ""
    if ma == "ghtk":
        phan = []
        kho_id = (cau_hinh_dong.lay("GHTK_KHO_ID") or "").strip()
        doi_tac = (cau_hinh_dong.lay("GHTK_MA_DOI_TAC") or "").strip()
        if kho_id:
            phan.append(f"Mã kho {kho_id}")
        elif cau_hinh_dong.lay("GHTK_LAY_TEN"):
            phan.append(f"Kho lấy hàng: {cau_hinh_dong.lay('GHTK_LAY_TEN').strip()[:40]}")
        if doi_tac:
            phan.append(f"Đối tác {doi_tac}")
        return " · ".join(phan)
    return ""


def van_tay_van_hanh(hang: str | None = None) -> str:
    """Vân tay cấu hình vận hành (hãng + URL + tài khoản + băm token) để chống lệch khi xác nhận."""
    from agent import cau_hinh_dong

    ma = (hang if hang is not None else hang_van_chuyen_hien_hanh()).strip().lower()
    h = hashlib.sha256()
    h.update(f"SHIPPING_PROVIDER={ma}\n".encode())
    for k in sorted(_KHOA_THEO_HANG.get(ma, ())):
        h.update(f"{k}={cau_hinh_dong.lay(k)}\n".encode())
    return h.hexdigest()[:16]


async def thong_tin_van_hanh_van_chuyen(*, dong_bo: bool = True) -> dict[str, Any]:
    """Trạng thái vận hành vận chuyển dùng chung cho Dashboard Đơn hàng, Backend và AI sau này."""
    from agent import cau_hinh_dong, ket_noi_tich_hop as kn

    loi_csdl = None
    if dong_bo:
        try:
            await cau_hinh_dong.dong_bo(nhom="van_chuyen")
        except cau_hinh_dong.LoiDocCauHinhCSDL as exc:
            loi_csdl = str(exc)

    if loi_csdl or cau_hinh_dong.loi_doc("SHIPPING_PROVIDER"):
        ly_do = loi_csdl or str(cau_hinh_dong.loi_doc("SHIPPING_PROVIDER"))
        return {
            "hang": "none",
            "hang_goc": "none",
            "ten_hang": NHAN_HANG_VAN_CHUYEN["none"],
            "that": False,
            "san_sang": False,
            "ly_do_chua_san_sang": f"Lỗi đọc/giải mã cấu hình vận chuyển: {ly_do}",
            "moi_truong": None,
            "van_tay_van_hanh": "",
            "tai_khoan_tom_tat": "",
            "nguon": cau_hinh_dong.nguon("SHIPPING_PROVIDER"),
        }

    hang_goc = hang_van_chuyen_hien_hanh()
    hang_dung = hang_goc if hang_goc in HANG_THAT else None
    hang_hien = hang_dung or "none"
    san_sang = False
    ly_do_chua: str | None = None
    mt = moi_truong_hang(hang_dung) if hang_dung else None

    if hang_dung is None:
        ly_do_chua = (
            "Hiện đang ngừng sử dụng dịch vụ vận chuyển. Kích hoạt GHN hoặc GHTK "
            "trong Kết nối & Tích hợp → Tích hợp hệ thống ngoài trước khi tạo vận đơn."
        )
    else:
        loi_hang = kn.loi_csdl_dich_vu(hang_dung)
        thieu_hang = kn.thieu(hang_dung)
        if loi_hang:
            ly_do_chua = loi_hang[0]
        elif thieu_hang:
            ly_do_chua = f"{NHAN_HANG_VAN_CHUYEN[hang_dung]} thiếu cấu hình: {', '.join(thieu_hang)}."
        else:
            san_sang = True

    return {
        "hang": hang_hien,
        "hang_goc": hang_goc,
        "ten_hang": NHAN_HANG_VAN_CHUYEN.get(hang_hien, hang_hien.upper()),
        "that": hang_dung is not None,
        "san_sang": san_sang,
        "ly_do_chua_san_sang": ly_do_chua,
        "moi_truong": mt,
        "van_tay_van_hanh": van_tay_van_hanh(hang_dung) if hang_dung else "",
        "tai_khoan_tom_tat": tom_tat_tai_khoan_hang(hang_dung) if hang_dung else "",
        "nguon": cau_hinh_dong.nguon("SHIPPING_PROVIDER"),
    }


def get_provider(name: str | None = None) -> BaseShippingProvider:
    global _PROVIDERS
    if name is None:
        from agent import cau_hinh_dong

        key = (cau_hinh_dong.lay("SHIPPING_PROVIDER") or "").strip().lower()
    else:
        key = (name or "").strip().lower()
    if key not in {"ghn", "ghtk", "mock"}:
        raise ValueError("Chưa chọn hãng vận chuyển hợp lệ (ghn/ghtk); mock chỉ dùng diễn tập.")
    if key not in _PROVIDERS:
        if key == "ghn":
            _PROVIDERS[key] = GHNShippingProvider()
        elif key == "ghtk":
            _PROVIDERS[key] = GHTKShippingProvider()
        else:
            _PROVIDERS[key] = MockShippingProvider(code=key, name="Mock Shipping Partner")
    return _PROVIDERS[key]


async def _bao_khach(conversation_id, text: str, khoa: str) -> dict[str, Any]:
    """
    Gửi tin thông báo vận chuyển cho khách QUA OUTBOX (VC-29/30). Không bao giờ gọi thẳng adapter.

    - Kiểm tra hội thoại hợp lệ (không phải phòng thử, không phải nhóm, có `account_id`).
    - Tôn trọng điều kiện cửa sổ gửi tin của kênh (`cua_so_gui.xet_tin_nhan_vien`), gắn thẻ
      `HUMAN_AGENT` khi kênh hỗ trợ, không xếp hàng tin chắc chắn bị nền tảng từ chối.
    - Luôn dùng mục đích giao dịch (`purpose="transactional"`), tách biệt hoàn toàn với `BA-AI-06`.
    - Lỗi gửi tin KHÔNG được làm hỏng giao dịch vận đơn nhưng luôn được ghi nhật ký.
    """
    if not conversation_id:
        return {"queued": False, "reason": "no_conversation"}
    from agent.channels.base import THREAD_NHOM, TIEN_TO_NHOM
    from agent.core.nen_tang import sql_khong_phai_hoi_thoai_phong_thu
    from agent.omnichannel.cua_so_gui import xet_tin_nhan_vien
    from agent.omnichannel.outbound_service import (
        OutboundService, PostgresOutboundRepository,
    )

    try:
        cv = await db.fetchrow(
            f"SELECT id, account_id, thread_type, external_id FROM conversations "
            f"WHERE id = $1 AND {sql_khong_phai_hoi_thoai_phong_thu('conversations')}",
            conversation_id,
        )
        if (
            cv is None
            or cv.get("account_id") is None
            or cv.get("thread_type") == THREAD_NHOM
            or str(cv.get("external_id") or "").startswith(TIEN_TO_NHOM)
        ):
            await db.log_event(
                "shipping.bao_khach_bo_qua",
                khoa=khoa[:80],
                conversation_id=str(conversation_id),
            )
            return {"queued": False, "reason": "unroutable_or_group"}

        qd = await xet_tin_nhan_vien(cv["id"], loai="chu")
        if not qd.duoc:
            await db.log_event(
                "shipping.bao_khach_ngoai_cua_so",
                khoa=khoa[:80],
                conversation_id=str(cv["id"]),
                ly_do=qd.ly_do[:200],
            )
            return {"queued": False, "reason": "outside_channel_window", "ly_do": qd.ly_do}

        queued = await OutboundService(PostgresOutboundRepository()).queue_text(
            conversation_id=cv["id"],
            role="system",
            text=text,
            idempotency_key=khoa,
            purpose="transactional",
            the=qd.the,
        )
        return {"queued": True, "reason": "queued", "job_id": str(queued.job_id), "idempotency_key": khoa}
    except Exception as exc:  # noqa: BLE001
        await db.log_event(
            "shipping.bao_khach_that_bai", khoa=khoa[:80],
            error=f"{type(exc).__name__}: {exc}"[:200],
        )
        return {"queued": False, "reason": "error", "error": f"{type(exc).__name__}: {exc}"[:200]}


def _noi_dung_thong_bao_van_chuyen(
    moc: InternalShippingStatus | str,
    *,
    ma_don: str,
    ma_van_don: str,
    ten_hang: str = "",
    trang_thai_goc: str = "",
    mo_ta: str = "",
) -> tuple[str, str] | None:
    """Mẫu thông báo giao dịch xác định sẵn cho khách theo VC-29/30 (không gọi LLM, không hứa ngày giao)."""
    if not ma_van_don:
        return None
    hang_hien = ten_hang or "đơn vị vận chuyển"
    if moc == "created":
        return (
            f"Dạ đơn {ma_don} của mình đã được tạo vận đơn qua {hang_hien} rồi ạ.\n\n"
            f"Mã vận đơn: {ma_van_don}\n"
            "Mình tra mã này trên ứng dụng của hãng để theo dõi hành trình nha. "
            "Có gì cần hỗ trợ mình cứ nhắn em ạ.",
            f"vandon-tao:{ma_van_don}",
        )
    if moc == InternalShippingStatus.DELIVERING:
        return (
            f"Dạ đơn {ma_don} (mã vận đơn {ma_van_don} - {hang_hien}) đã được bàn giao cho "
            "đơn vị vận chuyển và đang trên đường giao tới mình ạ.",
            f"vandon-danggiao:{ma_van_don}",
        )
    if moc == InternalShippingStatus.DELIVERED:
        return (
            f"Dạ đơn {ma_don} đã giao thành công tới mình rồi ạ. "
            "Cảm ơn mình đã tin tưởng shop nha. Sản phẩm có gì cần hỗ trợ "
            "mình cứ nhắn em ạ.",
            f"vandon-dagiao:{ma_van_don}",
        )
    if moc == InternalShippingStatus.DELIVERY_FAILED:
        ly_do = f" ({mo_ta.strip()[:120]})" if (mo_ta or "").strip() else ""
        ma_goc = (trang_thai_goc or "failed").strip()[:40]
        return (
            f"Dạ đơn {ma_don} (mã vận đơn {ma_van_don}) vừa giao chưa thành công{ly_do}. "
            "Nhân viên shop sẽ liên hệ hỗ trợ mình hẹn lại thời gian giao phù hợp ạ.",
            f"vandon-giaothatbai:{ma_van_don}:{ma_goc}",
        )
    if moc == InternalShippingStatus.RETURNING:
        return (
            f"Dạ đơn {ma_don} (mã vận đơn {ma_van_don}) hiện đang trên đường hoàn về kho shop. "
            "Nếu mình vẫn muốn nhận lại đơn, mình nhắn em hỗ trợ ngay nha.",
            f"vandon-danghoan:{ma_van_don}",
        )
    if moc == InternalShippingStatus.RETURNED:
        return (
            f"Dạ đơn {ma_don} (mã vận đơn {ma_van_don}) đã hoàn về tới kho shop rồi ạ. "
            "Shop sẽ kiểm tra và liên hệ hỗ trợ mình các bước tiếp theo nha.",
            f"vandon-dahoan:{ma_van_don}",
        )
    return None


async def _gui_thong_bao_tao_van_don(
    order: Mapping[str, Any],
    *,
    ma_van_don: str,
    ten_hang: str,
) -> dict[str, Any]:
    """Gửi thông báo VC-29 (mã vận đơn) qua Outbox, chống trùng theo `vandon-tao:{ma_van_don}`."""
    mau = _noi_dung_thong_bao_van_chuyen(
        "created",
        ma_don=str(order.get("ma_don") or ""),
        ma_van_don=ma_van_don,
        ten_hang=ten_hang,
    )
    if mau is None:
        return {"queued": False, "reason": "missing_waybill"}
    noi_dung, khoa = mau
    return await _bao_khach(order.get("conversation_id"), noi_dung, khoa)


def tien_thu_ho(order: dict) -> int:
    """
    Tiền shipper thu hộ (COD).

    - Với đơn `b1_lean`: dùng đúng `cod_yeu_cau_thu_ho_vnd` (hoặc `payable_total_vnd - so_tien_da_thu`),
      tuyệt đối không dùng `tong_tien` cũ vì thiếu phí ship/voucher đơn hàng.
    - Với đơn `legacy`: `max(0, tong_tien - so_tien_da_thu)`.
    """
    if str(order.get("che_do_giao_dich") or "legacy") == "b1_lean":
        if order.get("cod_yeu_cau_thu_ho_vnd") is not None:
            return max(0, int(order["cod_yeu_cau_thu_ho_vnd"]))
        tong_b1 = int(order.get("payable_total_vnd") or order.get("tong_tien") or 0)
        da_thu_b1 = int(order.get("so_tien_da_thu") or 0)
        return max(0, tong_b1 - da_thu_b1)
    tong = int(order.get("tong_tien") or 0)
    da_thu = int(order.get("so_tien_da_thu") or 0)
    return max(0, tong - da_thu)


_KHOA_THEO_HANG: dict[str, tuple[str, ...]] = {
    "ghn": ("GHN_API_URL", "GHN_TOKEN", "GHN_SHOP_ID"),
    "ghtk": (
        "GHTK_API_URL", "GHTK_TOKEN", "GHTK_MA_DOI_TAC", "GHTK_KHO_ID",
        "GHTK_LAY_TEN", "GHTK_LAY_SDT", "GHTK_LAY_DIA_CHI",
        "GHTK_LAY_TINH", "GHTK_LAY_HUYEN", "GHTK_LAY_PHUONG",
    ),
}


async def _dong_bo_cau_hinh_hang(ma_hang: str) -> None:
    """Đồng bộ cấu hình của đúng hãng vận chuyển + SHIPPING_PROVIDER từ CSDL ở đầu thao tác (KN-08 / KN-05.1)."""
    from agent import cau_hinh_dong

    khoa = _KHOA_THEO_HANG.get((ma_hang or "").strip().lower())
    if not khoa:
        await cau_hinh_dong.dong_bo(khoa=("SHIPPING_PROVIDER",))
        return
    await cau_hinh_dong.dong_bo(khoa=("SHIPPING_PROVIDER",) + khoa)


def _iso_vn(gt: Any) -> str | None:
    """Định dạng thời điểm theo giờ Việt Nam, tái sử dụng helper ở `commerce.thanh_toan`."""
    if gt is None or isinstance(gt, str):
        return gt
    from agent.commerce.thanh_toan import _dinh_dang_iso_vn

    return _dinh_dang_iso_vn(gt)


def _dong_goi_shipping_items(
    raw_items: Any,
    order_items_rows: Sequence[Mapping[str, Any]] = (),
) -> tuple[list[ShippingItem], int]:
    """Chuẩn hóa danh sách sản phẩm (`orders.items` / `order_items` / đầu vào báo giá) sang `ShippingItem`."""
    nguon: list[Mapping[str, Any]] = _items_tu_json(raw_items)
    if not nguon and order_items_rows:
        nguon = list(order_items_rows)

    out: list[ShippingItem] = []
    tong_gram = 0
    for it in nguon:
        ma = str(it.get("item_code") or it.get("ma") or "SKU").strip() or "SKU"
        ten = str(it.get("item_name") or it.get("ten") or "Sản phẩm").strip() or "Sản phẩm"
        qty = max(1, int(it.get("qty") or it.get("so_luong") or 1))
        if it.get("net_line_total_vnd") is not None:
            don_gia = max(0, int(round(int(it["net_line_total_vnd"]) / qty)))
        elif it.get("thanh_tien") is not None and int(it.get("thanh_tien") or 0) > 0:
            don_gia = max(0, int(round(int(it["thanh_tien"]) / qty)))
        else:
            don_gia = max(
                0,
                int(it.get("price_list_rate_vnd") or it.get("don_gia") or it.get("gia") or 0),
            )
        gram_raw = it.get("khoi_luong_gram") if it.get("khoi_luong_gram") is not None else it.get("weight_gram")
        gram = max(1, int(gram_raw)) if gram_raw is not None else qty * 200
        tong_gram += gram
        out.append(
            ShippingItem(
                ma=ma,
                ten=ten,
                so_luong=qty,
                don_gia=don_gia,
                khoi_luong_gram=gram,
            )
        )
    return out, (max(300, tong_gram) if out else 0)


def _kiem_thong_tin_giao_nhan(
    don: Mapping[str, Any],
    order_items_rows: Sequence[Mapping[str, Any]] = (),
) -> tuple[str, str, str, list[ShippingItem], int, list[str]]:
    """Kiểm tra người nhận, SĐT, địa chỉ và danh sách sản phẩm — dùng chung cho mọi luồng tạo vận đơn."""
    khach_ten = str(don.get("khach_ten") or "").strip()
    khach_sdt = "".join(c for c in str(don.get("khach_sdt") or "") if c.isdigit())
    khach_dia_chi = str(don.get("khach_dia_chi") or "").strip()
    shipping_items, tong_gram = _dong_goi_shipping_items(don.get("items"), order_items_rows)

    thieu: list[str] = []
    if not khach_ten:
        thieu.append("Tên người nhận")
    if len(khach_sdt) < 9 or len(khach_sdt) > 11:
        thieu.append("Số điện thoại hợp lệ (9-11 số)")
    if len(khach_dia_chi) < 10:
        thieu.append("Địa chỉ chi tiết (tối thiểu 10 ký tự)")
    if not shipping_items:
        thieu.append("Danh sách sản phẩm trong đơn")
    return khach_ten, khach_sdt, khach_dia_chi, shipping_items, tong_gram, thieu


async def phan_giai_hang_van_hanh(
    *,
    hang_yeu_cau: str = "",
    van_tay_xac_nhan: str = "",
    provider: BaseShippingProvider | None = None,
    lay_provider: bool = True,
) -> tuple[BaseShippingProvider | None, str, str, dict[str, Any] | None]:
    """
    Điểm phân giải duy nhất hãng vận chuyển vận hành: đồng bộ cấu hình động, kiểm tra hãng
    đang kích hoạt, chống truyền lệch hãng và đối chiếu vân tay xác nhận.
    """
    req_hang = (hang_yeu_cau or "").strip().lower()
    if provider is not None:
        if req_hang and req_hang != provider.code:
            return None, provider.code, "", {
                "http_status": 409,
                "ma_loi_legacy": "sai_hang_van_chuyen",
                "ma_loi_tm": "CARRIER_MISMATCH",
                "loi": f"Không thể dùng hãng '{req_hang}' khi hệ thống đang cấu hình '{provider.code}'.",
                "chi_tiet": {"hang_hien_hanh": provider.code, "hang_yeu_cau": req_hang},
            }
        return provider, provider.code, "", None

    from agent import cau_hinh_dong

    try:
        await cau_hinh_dong.dong_bo(nhom="van_chuyen")
    except cau_hinh_dong.LoiDocCauHinhCSDL as exc:
        return None, "", "", {
            "http_status": 503,
            "ma_loi_legacy": "loi_cau_hinh_csdl",
            "ma_loi_tm": "SHIPPING_CONFIG_UNAVAILABLE",
            "loi": str(exc),
            "chi_tiet": {},
        }

    hang_dung = hang_van_chuyen_dang_su_dung()
    if hang_dung is None:
        hang_goc = hang_van_chuyen_hien_hanh()
        return None, "", "", {
            "http_status": 409,
            "ma_loi_legacy": "chua_su_dung_van_chuyen",
            "ma_loi_tm": "SHIPPING_PROVIDER_NOT_ACTIVE",
            "loi": (
                f"Chưa kích hoạt hãng vận chuyển thật (SHIPPING_PROVIDER đang là '{hang_goc}'). "
                "Vào Kết nối & Tích hợp → Tích hợp hệ thống ngoài để cấu hình và chọn Sử dụng GHN hoặc GHTK."
            ),
            "chi_tiet": {"hang_hien_hanh": hang_goc},
        }

    if req_hang and req_hang != hang_dung:
        return None, hang_dung, "", {
            "http_status": 409,
            "ma_loi_legacy": "sai_hang_van_chuyen",
            "ma_loi_tm": "CARRIER_MISMATCH",
            "loi": (
                f"Không thể tạo vận đơn bằng hãng '{req_hang}' vì hệ thống đang cấu hình sử dụng "
                f"{NHAN_HANG_VAN_CHUYEN[hang_dung]} (SHIPPING_PROVIDER='{hang_dung}')."
            ),
            "chi_tiet": {
                "hang_hien_hanh": hang_dung,
                "ten_hang_hien_hanh": NHAN_HANG_VAN_CHUYEN[hang_dung],
                "hang_yeu_cau": req_hang,
            },
        }

    vt_hien = van_tay_van_hanh(hang_dung)
    vt_xn = (van_tay_xac_nhan or "").strip()
    if vt_xn and vt_xn != vt_hien:
        return None, hang_dung, vt_hien, {
            "http_status": 409,
            "ma_loi_legacy": "cau_hinh_van_chuyen_da_doi",
            "ma_loi_tm": "SHIPPING_CONFIG_CHANGED",
            "loi": (
                "Cấu hình đơn vị vận chuyển hoặc tài khoản vừa thay đổi sau khi mở xác nhận. "
                f"Hệ thống hiện sử dụng {NHAN_HANG_VAN_CHUYEN[hang_dung]} — vui lòng xác nhận lại trước khi tạo vận đơn."
            ),
            "chi_tiet": {
                "hang_hien_hanh": hang_dung,
                "ten_hang_hien_hanh": NHAN_HANG_VAN_CHUYEN[hang_dung],
                "van_tay_van_hanh": vt_hien,
                "tai_khoan_tom_tat": tom_tat_tai_khoan_hang(hang_dung),
            },
        }

    if not lay_provider:
        return None, hang_dung, vt_hien, None

    try:
        prov = get_provider(hang_dung)
    except ValueError as exc:
        return None, hang_dung, vt_hien, {
            "http_status": 409,
            "ma_loi_legacy": "chua_su_dung_van_chuyen",
            "ma_loi_tm": "SHIPPING_PROVIDER_NOT_ACTIVE",
            "loi": str(exc),
            "chi_tiet": {"hang_hien_hanh": hang_dung},
        }

    try:
        await _dong_bo_cau_hinh_hang(prov.code)
    except cau_hinh_dong.LoiDocCauHinhCSDL as exc:
        return None, prov.code, vt_hien, {
            "http_status": 503,
            "ma_loi_legacy": "loi_cau_hinh_csdl",
            "ma_loi_tm": "SHIPPING_CONFIG_UNAVAILABLE",
            "loi": str(exc),
            "chi_tiet": {},
        }
    return prov, prov.code, vt_hien, None


async def tao_van_don_van_hanh(
    ma_don: str,
    *,
    hang_yeu_cau: str = "",
    van_tay_xac_nhan: str = "",
) -> CreateWaybillResult:
    """Điểm gọi chuẩn hoá để tạo vận đơn theo hãng vận hành đang thiết lập (KN-05.1 mục 10)."""
    _prov, hang_dung, vt_hien, loi = await phan_giai_hang_van_hanh(
        hang_yeu_cau=hang_yeu_cau,
        van_tay_xac_nhan=van_tay_xac_nhan,
        lay_provider=False,
    )
    if loi is not None:
        return CreateWaybillResult(
            ok=False,
            don_vi=hang_dung,
            thong_tin_them={"ma_loi": loi["ma_loi_legacy"], **(loi.get("chi_tiet") or {})},
            loi=loi["loi"],
        )

    kq = await tao_van_don_co_khoa(ma_don, hang_dung, (van_tay_xac_nhan or "").strip() or vt_hien)
    if kq is None:
        return CreateWaybillResult(
            ok=False,
            khong_ro_ket_qua=True,
            don_vi=hang_dung,
            thong_tin_them={"ma_loi": "dang_tao_van_don"},
            loi="Đang tạo vận đơn cho đơn này — đợi vài giây rồi tải lại.",
        )
    return kq


async def _dong_bo_erp_sau_luu(
    order: dict[str, Any],
    result: CreateWaybillResult,
    *,
    erp_adapter: Any = None,
    _da_dong_bo: bool = False,
) -> None:
    """Thử riêng bước ERP; lỗi ERP không được làm mất kết quả GHN."""
    if not order.get("erp_ma_don"):
        result.thong_tin_them["erp_sync"] = {
            "ok": False, "trang_thai": "not_required",
            "loi": "Đơn chưa có liên kết Sales Order ERPNext",
        }
        return
    from agent.erp.dong_bo_van_don import dong_bo_b1_lean_ngay, dong_bo_ngay

    try:
        if str(order.get("che_do_giao_dich") or "legacy") == "b1_lean":
            result.thong_tin_them["erp_sync"] = await dong_bo_b1_lean_ngay(
                str(order["ma_don"]), nguon=erp_adapter, _da_dong_bo=_da_dong_bo
            )
        else:
            result.thong_tin_them["erp_sync"] = await dong_bo_ngay(
                str(order["ma_don"]), nguon=erp_adapter, _da_dong_bo=_da_dong_bo
            )
    except Exception as exc:  # noqa: BLE001 - mã GHN vẫn phải được trả về
        result.thong_tin_them["erp_sync"] = {
            "ok": False, "trang_thai": "retry",
            "loi": f"{type(exc).__name__}: {exc}"[:300],
        }
        await db.log_event(
            "shipping.erp_sync_dispatch_failed", ref_id=order.get("id"),
            ma_don=order.get("ma_don"), ma_van_don=result.ma_van_don,
        )


def hang_cau_hinh() -> str:
    """Hãng đang dùng — CSDL trước, `.env` sau (`hang_van_chuyen_hien_hanh`)."""
    return hang_van_chuyen_hien_hanh()


async def tao_van_don_co_khoa(ma_don: str, hang: str,
                              van_tay_xac_nhan: str = "") -> CreateWaybillResult | None:
    """
    `tao_van_don_cho_don` dưới khoá advisory theo mã đơn. None = đang có
    tiến trình khác tạo vận đơn cho đơn này.

    Chốt "chưa có mã vận đơn" chỉ ĐỌC: hai lời gọi cùng lúc (hai tab, nút
    của người cùng lúc AI chạy) đều thấy chưa có. MỘT bản khoá cho mọi lối
    gọi — nút của nhân viên, công cụ AI, `tao_van_don_van_hanh` — hai bản
    thì bản ít người đọc hơn sẽ mục.

    `van_tay_xac_nhan` rỗng = không đối chiếu cấu hình hãng lúc claim.
    """
    tok = _VAN_TAY_XAC_NHAN.set(van_tay_xac_nhan)
    try:
        async with db.pool().acquire() as conn:
            if not await conn.fetchval(
                    "SELECT pg_try_advisory_lock(hashtext('van_don:' || $1))", ma_don):
                return None
            try:
                return await tao_van_don_cho_don(ma_don, hang)
            finally:
                await conn.execute(
                    "SELECT pg_advisory_unlock(hashtext('van_don:' || $1))", ma_don)
    finally:
        _VAN_TAY_XAC_NHAN.reset(tok)


def _st_giao_tu_don(order: dict[str, Any] | None) -> InternalShippingStatus:
    """Đọc trạng thái giao hàng thực tế trên đơn, tránh gán cứng DELIVERING."""
    raw = str((order or {}).get("trang_thai_giao_hang") or "").strip()
    if raw:
        try:
            return InternalShippingStatus(raw)
        except ValueError:
            pass
    return InternalShippingStatus.READY_TO_PICK


async def _dong_bo_van_don_san_co(
    don: Mapping[str, Any],
    *,
    ma_van_don: str,
    don_vi: str,
    client_order_code: str = "",
    erp_adapter: Any = None,
    _da_dong_bo: bool = False,
    bo_qua_neu_da_dong_bo: bool = False,
) -> CreateWaybillResult:
    """Trả kết quả vận đơn đã tồn tại và thử lại riêng bước đồng bộ ERPNext nếu còn pending/retry."""
    result = CreateWaybillResult(
        ok=True,
        ma_van_don=ma_van_don,
        don_vi=don_vi,
        phi_van_chuyen=int(don.get("phi_van_chuyen") or 0),
        ngay_du_kien_giao=don.get("ngay_du_kien_giao"),
        trang_thai_noi_bo=_st_giao_tu_don(dict(don)),
        client_order_code=client_order_code or str(don.get("ma_don") or ""),
        thong_tin_them={"da_co_san": True, "ghi_chu": "Vận đơn đã được tạo trước đó."},
    )
    tt_erp = str(don.get("erp_van_chuyen_trang_thai") or "")
    if don.get("erp_ma_don") and tt_erp not in ("synced", "skipped_cancelled"):
        await db.execute(
            "UPDATE orders SET erp_van_chuyen_trang_thai='pending', "
            "erp_van_chuyen_thu_lai_luc=now() WHERE id=$1 "
            "AND erp_van_chuyen_trang_thai NOT IN ('processing', 'skipped_cancelled')",
            don["id"],
        )
    if tt_erp == "skipped_cancelled":
        result.thong_tin_them["erp_sync"] = {
            "ok": True,
            "trang_thai": "skipped_cancelled",
            "loi": don.get("erp_van_chuyen_loi"),
        }
    elif bo_qua_neu_da_dong_bo and (not don.get("erp_ma_don") or tt_erp == "synced"):
        result.thong_tin_them["erp_sync"] = {"ok": True, "trang_thai": tt_erp or "synced"}
    else:
        await _dong_bo_erp_sau_luu(dict(don), result, erp_adapter=erp_adapter, _da_dong_bo=_da_dong_bo)
    return result


async def _claim_gui_van_don_trong_tx(
    conn: Any,
    *,
    don_tx: Mapping[str, Any],
    provider_code: str,
    claim_token: str,
    actor: str = "system",
    chan_thay_the_sau_huy: bool = False,
    truoc_khi_claim: Callable[[], Awaitable[dict[str, Any] | None]] | None = None,
) -> dict[str, Any]:
    """Khóa 1:1 và nhận claim `'sending'` trên `shipping_waybill_requests` trong TX ngắn đã khóa `orders FOR UPDATE`."""
    order_id = don_tx["id"]
    ma_don = str(don_tx["ma_don"])
    ma_vd_hien = str(don_tx.get("ma_van_don") or "").strip()
    tt_vc = str(don_tx.get("trang_thai_van_chuyen") or "")

    req_existing = await conn.fetchrow(
        "SELECT * FROM shipping_waybill_requests WHERE order_id = $1 FOR UPDATE", order_id
    )
    if chan_thay_the_sau_huy:
        st_ex = str(req_existing["trang_thai"]) if req_existing is not None else ""
        if st_ex in ("cancelled", "cancel_pending") or tt_vc == "da_huy_van_don":
            return {
                "action": "replacement_forbidden",
                "req_row": dict(req_existing) if req_existing is not None else None,
                "client_order_code": str(req_existing["client_order_code"]) if req_existing is not None else ma_don,
                "trang_thai_yeu_cau": st_ex or "cancelled",
                "ma_van_don": ma_vd_hien or (req_existing.get("ma_van_don") if req_existing is not None else None),
            }

    if ma_vd_hien:
        req_dict = dict(req_existing) if req_existing is not None else None
        return {
            "action": "already_exists",
            "req_row": req_dict,
            "client_order_code": str((req_dict or {}).get("client_order_code") or ma_don),
            "ma_van_don": ma_vd_hien,
        }

    if req_existing is None:
        await conn.execute(
            "INSERT INTO shipping_waybill_requests (order_id, ma_don, provider, client_order_code, trang_thai) "
            "VALUES ($1, $2, $3, $4, 'not_sent') ON CONFLICT (order_id) DO NOTHING",
            order_id, ma_don, provider_code, ma_don,
        )
        req_existing = await conn.fetchrow(
            "SELECT * FROM shipping_waybill_requests WHERE order_id = $1 FOR UPDATE", order_id
        )

    req_row = dict(req_existing)
    waybill_request_id = req_row["id"]
    claimed_client_code = str(req_row["client_order_code"])
    st_req = str(req_row["trang_thai"])

    if st_req in ("confirmed", "reconciled") and str(req_row.get("ma_van_don") or "").strip():
        return {"action": "recover_local", "req_row": req_row, "waybill_request_id": waybill_request_id, "client_order_code": claimed_client_code}

    if st_req == "sending":
        khoa_luc = req_row.get("khoa_luc")
        da_qua_han = khoa_luc is not None and (datetime.now(timezone.utc) - khoa_luc).total_seconds() >= doi_soat.KHOA_GUI_QUA_HAN_GIAY
        if da_qua_han:
            ly_do = "Phiên gửi tạo vận đơn trước bị ngắt giữa chừng; chuyển sang đối soát với hãng trước khi cho tạo lại."
            await conn.execute(
                "UPDATE shipping_waybill_requests SET trang_thai = 'unknown_timeout', khoa_luc = NULL, khoa_boi = NULL, "
                "doi_soat_tiep_luc = now(), ly_do_chan = $2, updated_at = now() WHERE id = $1",
                waybill_request_id, ly_do,
            )
            st_req = "unknown_timeout"
        else:
            ly_do = "Đang có tiến trình khác gửi yêu cầu tạo vận đơn đến hãng — chặn gửi trùng."
        return {
            "action": "blocked", "req_row": req_row, "waybill_request_id": waybill_request_id,
            "client_order_code": claimed_client_code, "trang_thai_yeu_cau": st_req,
            "ly_do": ly_do, "la_sending": True, "can_nguoi_xac_nhan": False,
        }

    if st_req in ("unknown_timeout", "reconciling", "manual_required"):
        ly_do = str(req_row.get("ly_do_chan") or "").strip() or (
            f"Yêu cầu tạo vận đơn đang ở trạng thái '{st_req}'; phải đối soát hoặc xác nhận thủ công trước khi tạo lại."
        )
        return {
            "action": "blocked", "req_row": req_row, "waybill_request_id": waybill_request_id,
            "client_order_code": claimed_client_code, "trang_thai_yeu_cau": st_req,
            "ly_do": ly_do, "la_sending": False, "can_nguoi_xac_nhan": (st_req == "manual_required"),
        }

    cod_luu: int | None = None
    gram_luu: int | None = None
    if truoc_khi_claim is not None:
        ket_truoc = await truoc_khi_claim()
        if ket_truoc is not None:
            if ket_truoc.get("abort"):
                return {
                    "action": "aborted", "req_row": req_row, "waybill_request_id": waybill_request_id,
                    "client_order_code": claimed_client_code, "ket_qua": ket_truoc.get("ket_qua"),
                }
            cod_luu = ket_truoc.get("cod_vnd")
            gram_luu = ket_truoc.get("tong_gram")

    await conn.execute(
        """
        UPDATE shipping_waybill_requests
        SET trang_thai = 'sending', provider = $2, so_lan_gui = so_lan_gui + 1,
            khoa_luc = now(), khoa_boi = $3, gui_luc = now(), ly_do_chan = NULL, loi_cuoi = NULL,
            tien_thu_ho_vnd = COALESCE($4::bigint, tien_thu_ho_vnd),
            khoi_luong_gram = COALESCE($5::int, khoi_luong_gram), updated_at = now()
        WHERE id = $1
        """,
        waybill_request_id, provider_code, claim_token, cod_luu, gram_luu,
    )
    if str(don_tx.get("che_do_giao_dich") or "legacy") == "b1_lean":
        await conn.execute(
            "UPDATE orders SET trang_thai_van_chuyen = 'cho_doi_soat_van_don', updated_at = now() WHERE id = $1",
            order_id,
        )
        cod_hien = int(cod_luu or 0)
        await doi_soat.ghi_su_kien_van_chuyen(
            conn, order_id=order_id, waybill_request_id=waybill_request_id, ma_don=ma_don,
            provider=provider_code, event_type="waybill_creating", client_order_code=claimed_client_code,
            description=f"Gửi yêu cầu tạo vận đơn {provider_code.upper()} (COD {cod_hien:,}đ)".replace(",", "."),
            actor=actor, payload={"cod_vnd": cod_hien, "weight_gram": int(gram_luu or 0)},
        )

    return {
        "action": "claimed", "req_row": req_row, "waybill_request_id": waybill_request_id,
        "client_order_code": claimed_client_code, "cod_vnd": cod_luu, "tong_gram": gram_luu,
    }


async def _thuc_thi_gui_van_don_sau_claim(
    *,
    claim: Mapping[str, Any],
    don_snapshot: Mapping[str, Any],
    provider: BaseShippingProvider,
    claim_token: str,
    req_payload: CreateWaybillRequest | None,
    la_don_thuong_mai: bool,
    actor: str = "system",
    erp_adapter: Any = None,
    _da_dong_bo_erp: bool = False,
) -> dict[str, Any]:
    """
    Lõi thực thi duy nhất sau bước claim 1:1 (dùng chung cho cả luồng cũ và đơn thương mại):
    xử lý replay/recovery/chặn đối soát, gọi HTTP ra hãng, lưu kết quả, xử lý lỗi sau tạo và đồng bộ ERPNext.
    """
    oid = don_snapshot["id"]
    ma_don = str(don_snapshot["ma_don"])
    action = str(claim["action"])
    claimed_client_code = str(claim["client_order_code"])
    req_row = claim.get("req_row")

    if action == "already_exists":
        res_dup = await _dong_bo_van_don_san_co(
            don_snapshot,
            ma_van_don=str(claim["ma_van_don"]),
            don_vi=str(don_snapshot.get("don_vi_van_chuyen") or (req_row or {}).get("provider") or provider.code),
            client_order_code=claimed_client_code,
            erp_adapter=erp_adapter,
            _da_dong_bo=_da_dong_bo_erp,
            bo_qua_neu_da_dong_bo=la_don_thuong_mai,
        )
        return {"loai": "ok", "idempotent_replay": True, "don": don_snapshot, "req_row": req_row, "result": res_dup}

    if action == "recover_local":
        assert req_row is not None
        ma_vd_rec = str(req_row["ma_van_don"]).strip()
        prov_rec = str(req_row.get("provider") or provider.code)
        order_saved = await doi_soat.chot_luu_van_don_thanh_cong(
            order_id=oid, ma_don=ma_don, ma_van_don=ma_vd_rec, provider_code=prov_rec,
            phi_van_chuyen=int(req_row.get("phi_van_chuyen") or 0),
            ngay_du_kien_giao=req_row.get("ngay_du_kien_giao"),
            du_lieu_phan_hoi=req_row.get("du_lieu_phan_hoi") or {},
            trang_thai_yeu_cau="reconciled",
            xac_nhan_boi=actor if la_don_thuong_mai else "local_req_recovery",
        )
        res_rec = await _dong_bo_van_don_san_co(
            order_saved, ma_van_don=ma_vd_rec, don_vi=prov_rec,
            client_order_code=claimed_client_code, erp_adapter=erp_adapter,
            _da_dong_bo=_da_dong_bo_erp, bo_qua_neu_da_dong_bo=la_don_thuong_mai,
        )
        res_rec.thong_tin_them["khoi_phuc_tu_yeu_cau"] = True
        return {"loai": "ok", "idempotent_replay": True, "don": order_saved, "req_row": req_row, "result": res_rec}

    if action == "aborted":
        kq_ab = claim["ket_qua"]
        await db.log_event(
            "shipping.create_blocked_reconcile", ref_id=oid, actor=actor, ma_don=ma_don,
            client_order_code=claimed_client_code,
            trang_thai=(kq_ab.thong_tin_them or {}).get("trang_thai_yeu_cau"),
            ly_do=(kq_ab.loi or "")[:300],
        )
        return {"loai": "aborted", "result": kq_ab}

    if action == "blocked":
        st_req = str(claim["trang_thai_yeu_cau"])
        ly_do = str(claim["ly_do"])
        await db.log_event(
            "shipping.create_blocked_reconcile", ref_id=oid, actor=actor, ma_don=ma_don,
            client_order_code=claimed_client_code, trang_thai=st_req, ly_do=ly_do[:300],
        )
        res_blk = CreateWaybillResult(
            ok=False, khong_ro_ket_qua=True, can_nguoi_xac_nhan=bool(claim.get("can_nguoi_xac_nhan")),
            don_vi=str((req_row or {}).get("provider") or provider.code),
            client_order_code=claimed_client_code,
            thong_tin_them={"trang_thai_yeu_cau": st_req, "client_order_code": claimed_client_code, "ly_do_chan": ly_do},
            loi=ly_do,
        )
        return {"loai": "blocked", "result": res_blk, "la_sending": bool(claim.get("la_sending")), "trang_thai_yeu_cau": st_req}

    assert req_payload is not None
    req_payload.client_order_code = claimed_client_code
    if la_don_thuong_mai:
        from agent.commerce.service import khang_dinh_khong_giu_pg_tx_qua_http

        khang_dinh_khong_giu_pg_tx_qua_http("tao_van_don_don_hang")

    result = await provider.tao_van_don(req_payload)
    if not result.client_order_code:
        result.client_order_code = claimed_client_code

    if result.ok and result.ma_van_don:
        try:
            order_saved = await doi_soat.chot_luu_van_don_thanh_cong(
                order_id=oid, ma_don=ma_don, ma_van_don=result.ma_van_don, provider_code=provider.code,
                phi_van_chuyen=result.phi_van_chuyen, ngay_du_kien_giao=result.ngay_du_kien_giao,
                trang_thai_noi_bo=result.trang_thai_noi_bo, du_lieu_phan_hoi=result.thong_tin_them,
                trang_thai_yeu_cau="confirmed",
                xac_nhan_boi=actor if la_don_thuong_mai else "ghn_create",
                tien_thu_ho_vnd=claim.get("cod_vnd"), khoi_luong_gram=claim.get("tong_gram"),
            )
        except doi_soat.DonKhongConChot as exc_don:
            with suppress(Exception):
                await db.execute(
                    "UPDATE shipping_waybill_requests SET trang_thai = 'manual_required', ma_van_don = $2, "
                    "khoa_luc = NULL, khoa_boi = NULL, ly_do_chan = 'Đơn bị huỷ trong lúc chờ hãng; cần huỷ vận đơn bên hãng', "
                    "updated_at = now() WHERE order_id = $1 AND khoa_boi = $3",
                    oid, result.ma_van_don, claim_token,
                )
            await db.log_event(
                "shipping.van_don_cho_don_da_huy", ref_id=oid, ma_don=ma_don,
                ma_van_don=result.ma_van_don, carrier=provider.code,
            )
            await cong_viec.tao_tu_van_chuyen(
                ma_don,
                tieu_de=f"Huỷ vận đơn {result.ma_van_don} bên {provider.name}",
                mo_ta=(
                    f"Vận đơn {result.ma_van_don} được tạo cho đơn {ma_don}, nhưng đơn đã bị huỷ (hoặc đổi trạng thái) "
                    "trong lúc chờ hãng trả lời. Vào trang hãng huỷ vận đơn này, kẻo shipper vẫn tới lấy hàng."
                ),
                khoa=f"van_chuyen:huy_tay:{result.ma_van_don}",
                conversation_id=None if la_don_thuong_mai else don_snapshot.get("conversation_id"),
            )
            ly_do_don = (
                f"Đơn {ma_don} không còn ở trạng thái đã chốt (vừa bị huỷ?) "
                f"nhưng hãng ĐÃ tạo vận đơn {result.ma_van_don}. Vào trang hãng huỷ tay vận đơn này — đã sinh việc nhắc."
            )
            return {"loai": "don_khong_con_chot", "exc": exc_don, "result": CreateWaybillResult(ok=False, ma_van_don=result.ma_van_don, loi=ly_do_don)}
        except Exception as db_exc:  # noqa: BLE001 — hãng đã tạo vận đơn nhưng lưu DB thất bại
            ly_do_db = (
                f"Hãng đã trả mã vận đơn '{result.ma_van_don}' nhưng lưu CSDL thất bại "
                f"({type(db_exc).__name__}); tạm khoá tạo lại để đối soát khôi phục."
            )
            with suppress(Exception):
                await db.execute(
                    """
                    UPDATE shipping_waybill_requests
                    SET trang_thai = 'unknown_timeout',
                        ma_van_don = COALESCE(NULLIF(TRIM(ma_van_don), ''), $2),
                        phi_van_chuyen = COALESCE(NULLIF($3::bigint, 0), phi_van_chuyen),
                        doi_soat_tiep_luc = now(), khoa_luc = NULL, khoa_boi = NULL,
                        ly_do_chan = $4, loi_cuoi = $5, updated_at = now()
                    WHERE order_id = $1 AND khoa_boi = $6
                    """,
                    oid, result.ma_van_don, result.phi_van_chuyen or 0,
                    ly_do_db, f"{type(db_exc).__name__}: {db_exc}"[:500], claim_token,
                )
            with suppress(Exception):
                await db.log_event(
                    "shipping.save_after_create_failed", ref_id=oid, ma_don=ma_don,
                    ma_van_don=result.ma_van_don, client_order_code=claimed_client_code,
                    loi=f"{type(db_exc).__name__}: {db_exc}"[:300],
                )
            res_db = CreateWaybillResult(
                ok=False, khong_ro_ket_qua=True, ma_van_don=result.ma_van_don, don_vi=provider.code,
                phi_van_chuyen=result.phi_van_chuyen, ngay_du_kien_giao=result.ngay_du_kien_giao,
                client_order_code=claimed_client_code,
                thong_tin_them={**(result.thong_tin_them or {}), "db_save_failed": True, "trang_thai_yeu_cau": "unknown_timeout", "client_order_code": claimed_client_code},
                loi=ly_do_db,
            )
            return {"loai": "db_save_failed", "result": res_db}

        await db.log_event(
            "shipping.created", ref_id=oid, actor=actor, ma_don=ma_don,
            ma_van_don=result.ma_van_don, carrier=provider.code,
            phi=result.phi_van_chuyen, client_order_code=claimed_client_code,
        )
        await _dong_bo_erp_sau_luu(order_saved, result, erp_adapter=erp_adapter, _da_dong_bo=_da_dong_bo_erp)
        req_after = (
            await db.fetchrow("SELECT * FROM shipping_waybill_requests WHERE order_id = $1", oid)
            if la_don_thuong_mai else None
        )
        return {
            "loai": "ok", "idempotent_replay": False, "don": order_saved,
            "req_row": dict(req_after) if req_after else None, "result": result,
        }

    # Các nhánh thất bại / timeout từ phía hãng — dùng chung một TX ngắn cập nhật `shipping_waybill_requests`.
    if result.khong_ro_ket_qua:
        ly_do_treo = (
            f"Chưa xác định được kết quả tạo vận đơn phía {provider.code.upper()} "
            "(timeout/mất kết nối); đang chờ đối soát trước khi cho phép tạo lại."
        )
        async with db.pool().acquire() as conn2:
            async with conn2.transaction():
                await conn2.execute(
                    "UPDATE shipping_waybill_requests SET trang_thai = 'unknown_timeout', doi_soat_tiep_luc = now(), "
                    "khoa_luc = NULL, khoa_boi = NULL, ly_do_chan = $2, loi_cuoi = $3, "
                    "du_lieu_phan_hoi = $4::jsonb, updated_at = now() WHERE order_id = $1 AND khoa_boi = $5",
                    oid, ly_do_treo, (result.loi or ly_do_treo)[:500], _jsonb(result.thong_tin_them or {}), claim_token,
                )
                if la_don_thuong_mai:
                    await doi_soat.ghi_su_kien_van_chuyen(
                        conn2, order_id=oid, waybill_request_id=claim.get("waybill_request_id"),
                        ma_don=ma_don, provider=provider.code, event_type="waybill_unknown_timeout",
                        client_order_code=claimed_client_code, description=result.loi or ly_do_treo,
                        actor=actor, payload=result.thong_tin_them or {},
                    )
        await db.log_event(
            "shipping.create_unknown_timeout", ref_id=oid, actor=actor, ma_don=ma_don,
            carrier=provider.code, client_order_code=claimed_client_code, loi=(result.loi or "")[:300],
        )
        result.thong_tin_them["trang_thai_yeu_cau"] = "unknown_timeout"
        result.thong_tin_them["client_order_code"] = claimed_client_code
        result.thong_tin_them["ly_do_chan"] = ly_do_treo
        return {"loai": "unknown_timeout", "result": result, "ly_do_treo": ly_do_treo}

    la_not_sent = bool(result.can_nguoi_xac_nhan)
    async with db.pool().acquire() as conn2:
        async with conn2.transaction():
            if la_not_sent:
                await conn2.execute(
                    "UPDATE shipping_waybill_requests SET trang_thai = 'not_sent', so_lan_gui = GREATEST(0, so_lan_gui - 1), "
                    "khoa_luc = NULL, khoa_boi = NULL, loi_cuoi = $2, updated_at = now() WHERE order_id = $1 AND khoa_boi = $3",
                    oid, (result.loi or "")[:500], claim_token,
                )
            else:
                await conn2.execute(
                    "UPDATE shipping_waybill_requests SET trang_thai = 'rejected', khoa_luc = NULL, khoa_boi = NULL, "
                    "ly_do_chan = NULL, loi_cuoi = $2, du_lieu_phan_hoi = $3::jsonb, updated_at = now() "
                    "WHERE order_id = $1 AND khoa_boi = $4",
                    oid, (result.loi or "")[:500], _jsonb(result.thong_tin_them or {}), claim_token,
                )
            if la_don_thuong_mai:
                await conn2.execute(
                    "UPDATE orders SET trang_thai_van_chuyen = 'chua_tao_van_don', updated_at = now() "
                    "WHERE id = $1 AND ma_van_don IS NULL",
                    oid,
                )
                if not la_not_sent:
                    await doi_soat.ghi_su_kien_van_chuyen(
                        conn2, order_id=oid, waybill_request_id=claim.get("waybill_request_id"),
                        ma_don=ma_don, provider=provider.code, event_type="waybill_create_rejected",
                        client_order_code=claimed_client_code, description=result.loi or "Hãng từ chối tạo vận đơn",
                        actor=actor, payload=result.thong_tin_them or {},
                    )
    if not la_not_sent:
        await db.log_event(
            "shipping.create_rejected", ref_id=oid, actor=actor, ma_don=ma_don,
            carrier=provider.code, client_order_code=claimed_client_code, loi=(result.loi or "")[:300],
        )
    return {"loai": "not_sent" if la_not_sent else "rejected", "result": result}


async def tao_van_don_cho_don(
    ma_don: str, provider_name: str | None = None
) -> CreateWaybillResult:
    """Tạo vận đơn cho đơn hàng luồng cũ với 4 chốt kiểm duyệt + claim 1:1 dùng chung."""
    from agent import cau_hinh_dong

    if kho.la_che_do_single_sor_erpnext():
        return CreateWaybillResult(
            ok=False,
            loi=(
                f"Đơn hàng '{ma_don}' đang ở chế độ Single SoR ERPNext B1-Lean — chưa mở đường tạo vận đơn legacy "
                "trước WP-CM-05 (shipments 1:N) và cấm trừ kho PostgreSQL."
            ),
            thong_tin_them={"ma_loi": "B1_LEAN_LEGACY_SHIPPING_BLOCKED"},
        )

    if provider_name is None:
        try:
            await cau_hinh_dong.dong_bo(khoa=("SHIPPING_PROVIDER",))
        except cau_hinh_dong.LoiDocCauHinhCSDL as exc:
            return CreateWaybillResult(ok=False, loi=str(exc))
    try:
        provider = get_provider(provider_name)
    except ValueError as exc:
        return CreateWaybillResult(ok=False, loi=str(exc))
    try:
        await _dong_bo_cau_hinh_hang(provider.code)
    except cau_hinh_dong.LoiDocCauHinhCSDL as exc:
        return CreateWaybillResult(ok=False, don_vi=provider.code, loi=str(exc))

    order = await db.fetchrow("SELECT * FROM orders WHERE ma_don = $1", ma_don)
    if not order:
        return CreateWaybillResult(ok=False, loi=f"Không tìm thấy đơn hàng mã '{ma_don}' trong CSDL.")
    if str(order.get("che_do_giao_dich") or "legacy") == "b1_lean" or kho.la_che_do_single_sor_erpnext():
        return CreateWaybillResult(
            ok=False,
            loi=(
                f"Đơn hàng '{ma_don}' đang ở chế độ Single SoR ERPNext B1-Lean — chưa mở đường tạo vận đơn legacy "
                "trước WP-CM-05 (shipments 1:N) và cấm trừ kho PostgreSQL."
            ),
            thong_tin_them={"ma_loi": "B1_LEAN_LEGACY_SHIPPING_BLOCKED"},
        )

    # Chốt 1: trạng thái đơn hợp lệ
    trang_thai = str(order.get("trang_thai", ""))
    if trang_thai in ("da_huy", "huy"):
        return CreateWaybillResult(ok=False, loi=f"Đơn hàng '{ma_don}' đã bị huỷ, không thể tạo vận đơn.")
    if trang_thai == "cho_duyet":
        return CreateWaybillResult(
            ok=False, can_nguoi_xac_nhan=True,
            loi=f"Đơn '{ma_don}' đang chờ người duyệt. Duyệt đơn trên dashboard trước, rồi mới tạo vận đơn.",
        )
    if trang_thai != "da_chot":
        return CreateWaybillResult(ok=False, loi=f"Đơn hàng đang ở trạng thái '{trang_thai}', chưa đủ điều kiện xuất kho.")

    # Chốt 4: chống tạo trùng sớm
    ma_van_don_cu = str(order.get("ma_van_don") or "").strip()
    if ma_van_don_cu:
        return await _dong_bo_van_don_san_co(
            order, ma_van_don=ma_van_don_cu, don_vi=str(order.get("don_vi_van_chuyen") or "ghn"),
        )

    # Chốt 2: thông tin giao nhận
    khach_ten, khach_sdt, khach_dia_chi, shipping_items, tong_gram, thieu = _kiem_thong_tin_giao_nhan(order)
    if thieu:
        return CreateWaybillResult(
            ok=False, loi=f"Thiếu thông tin giao hàng: {', '.join(thieu)}. Vui lòng bổ sung trước khi đẩy vận đơn.",
        )

    # Chốt 3: tồn kho luồng cũ
    raw_items = _items_tu_json(order.get("items"))
    if not await db.fetchrow("SELECT 1 FROM kho_bien_dong WHERE ma_don = $1 AND ly_do = 'ban' LIMIT 1", ma_don):
        ok_kho, ly_do_kho = await kho.giu_hang(raw_items, ma_don)
        if not ok_kho:
            return CreateWaybillResult(ok=False, loi=f"Không thể xuất kho: {ly_do_kho}")

    provider = get_provider(provider_name)
    claim_token = uuid.uuid4().hex

    async def _kiem_van_tay_truoc_claim() -> dict[str, Any] | None:
        vt_xn = _VAN_TAY_XAC_NHAN.get()
        if not vt_xn:
            return None
        hang_dang_dung = hang_van_chuyen_dang_su_dung()
        if hang_dang_dung == provider.code and van_tay_van_hanh(provider.code) == vt_xn:
            return None
        return {
            "abort": True,
            "ket_qua": CreateWaybillResult(
                ok=False, don_vi=hang_dang_dung or "",
                thong_tin_them={
                    "ma_loi": "cau_hinh_van_chuyen_da_doi",
                    "hang_hien_hanh": hang_dang_dung or "none",
                    "ten_hang_hien_hanh": NHAN_HANG_VAN_CHUYEN.get(hang_dang_dung or "none", ""),
                    "van_tay_van_hanh": van_tay_van_hanh(hang_dang_dung) if hang_dang_dung else "",
                    "tai_khoan_tom_tat": tom_tat_tai_khoan_hang(hang_dang_dung) if hang_dang_dung else "",
                },
                loi="Cấu hình đơn vị vận chuyển vừa thay đổi trong lúc chuẩn bị tạo vận đơn. Vui lòng tải lại và xác nhận đúng hãng hiện hành.",
            ),
        }

    # Chốt 5: khóa nguyên tử + claim 1:1
    async with db.pool().acquire() as conn:
        async with conn.transaction():
            order_locked = await conn.fetchrow("SELECT * FROM orders WHERE id = $1 FOR UPDATE", order["id"])
            if not order_locked:
                return CreateWaybillResult(ok=False, loi=f"Không tìm thấy đơn hàng mã '{ma_don}' trong CSDL.")
            tt_locked = str(order_locked.get("trang_thai") or "")
            if tt_locked != "da_chot":
                return CreateWaybillResult(
                    ok=False,
                    loi=f"Đơn hàng '{ma_don}' không còn ở trạng thái đã chốt ('{tt_locked}'), không thể tạo vận đơn.",
                )
            claim = await _claim_gui_van_don_trong_tx(
                conn, don_tx=order_locked, provider_code=provider.code,
                claim_token=claim_token, truoc_khi_claim=_kiem_van_tay_truoc_claim,
            )

    req_payload = CreateWaybillRequest(
        ma_don=ma_don, khach_ten=khach_ten, khach_sdt=khach_sdt, khach_dia_chi=khach_dia_chi,
        items=shipping_items, tong_tien=int(order.get("tong_tien") or 0), thu_ho_cod=tien_thu_ho(order),
        tong_khoi_luong_gram=max(300, tong_gram), ghi_chu=str(order.get("ghi_chu") or ""),
        client_order_code=str(claim["client_order_code"]),
    )
    kq_gui = await _thuc_thi_gui_van_don_sau_claim(
        claim=claim, don_snapshot=order_locked, provider=provider, claim_token=claim_token,
        req_payload=req_payload, la_don_thuong_mai=False, _da_dong_bo_erp=(provider.code in _KHOA_THEO_HANG),
    )
    res_cuoi: CreateWaybillResult = kq_gui["result"]
    if kq_gui["loai"] == "ok" and not kq_gui.get("idempotent_replay") and res_cuoi.ma_van_don:
        mau_vc29 = _noi_dung_thong_bao_van_chuyen(
            "created", ma_don=ma_don, ma_van_don=res_cuoi.ma_van_don, ten_hang=provider.name,
        )
        if mau_vc29 is not None:
            await _bao_khach(
                kq_gui["don"].get("conversation_id"), mau_vc29[0], f"vandon-tao:{res_cuoi.ma_van_don}",
            )
    return res_cuoi


def _cho_phep_chuyen_trang_thai_giao(
    cu_raw: str | None,
    moi: InternalShippingStatus,
    *,
    da_lay_hang_hien_tai: bool = False,
) -> tuple[bool, str]:
    """Chặn chuyển trạng thái vận chuyển trùng lặp, lùi mốc hoặc ghi đè trạng thái kết thúc."""
    raw = str(cu_raw or "").strip()
    if not raw:
        return True, ""
    try:
        cu = InternalShippingStatus(raw)
    except ValueError:
        return True, ""
    if cu == moi:
        return False, "duplicate"
    if cu == InternalShippingStatus.DELIVERED:
        return False, "terminal_delivered"
    if cu == InternalShippingStatus.RETURNED:
        return False, "terminal_returned"
    if cu == InternalShippingStatus.CANCELLED:
        return False, "terminal_cancelled"
    if moi == InternalShippingStatus.READY_TO_PICK and (da_lay_hang_hien_tai or cu in TRANG_THAI_DA_LAY_HANG):
        return False, "rewind_ready_to_pick"
    if cu == InternalShippingStatus.RETURNING and moi in (
        InternalShippingStatus.READY_TO_PICK,
        InternalShippingStatus.DELIVERING,
        InternalShippingStatus.DELIVERY_FAILED,
    ):
        return False, "rewind_returning"
    return True, ""


def _doc_so_tien_nguyen_khong_am(val: Any) -> int | None:
    if val is None or isinstance(val, bool) or str(val).strip() == "":
        return None
    try:
        so = int(round(float(val)))
        return so if so >= 0 else None
    except (TypeError, ValueError):
        return None


def _trich_so_tien_cod_xac_nhan_tu_hang(
    payload: Mapping[str, Any] | None,
    *,
    carrier_code: str = "",
    trang_thai_goc: str = "",
) -> int | None:
    """
    Chỉ trích số tiền COD khi payload từ hãng có dữ liệu xác nhận thực thu / đối soát COD.

    - Không bao giờ fallback sang COD yêu cầu trên đơn (`cod_yeu_cau_thu_ho_vnd`).
    - GHN: `CODAmount` chỉ là số tiền cấu hình cần thu hộ; chỉ coi là hãng xác nhận thu/đối soát
      khi kèm `CODTransferDate` (mốc GHN chuyển tiền COD) không rỗng.
    - GHTK: `pick_money` là số tiền cần thu hộ; `status_id = 5` mới là "Đã giao / Chưa đối soát",
      chỉ khi `status_id = 6` ("Đã đối soát") mới có xác nhận COD từ hãng.
    """
    if not isinstance(payload, Mapping):
        return None

    for key in ("cod_collected_vnd", "cod_collected_amount", "actual_cod_amount"):
        so = _doc_so_tien_nguyen_khong_am(payload.get(key))
        if so is not None:
            return so

    hang = (carrier_code or "").strip().lower()
    if hang == "ghn":
        transfer_date = payload.get("CODTransferDate")
        if transfer_date is None:
            transfer_date = payload.get("cod_transfer_date")
        has_transfer = (
            transfer_date is not None
            and not isinstance(transfer_date, bool)
            and str(transfer_date).strip().lower() not in ("", "null", "none")
        )
        if has_transfer:
            for key in ("CODAmount", "cod_amount"):
                so = _doc_so_tien_nguyen_khong_am(payload.get(key))
                if so is not None:
                    return so
        return None

    if hang == "ghtk":
        status_id = str(trang_thai_goc or payload.get("status_id") or "").strip()
        if status_id == "6":
            return _doc_so_tien_nguyen_khong_am(payload.get("pick_money"))
        return None

    return None


async def _xu_ly_cod_sau_giao_thanh_cong(
    don: Mapping[str, Any],
    *,
    carrier_code: str,
    ma_van_don: str,
    trang_thai_goc: str = "",
    payload: Mapping[str, Any] | None = None,
    actor: str = "system",
) -> dict[str, Any] | None:
    """
    Ghi nhận COD sau khi giao thành công: chỉ cập nhật `cod_hang_bao_da_thu_vnd` khi hãng có dữ liệu
    xác nhận COD thực thu/đối soát; nếu thiếu dữ liệu thì giữ chưa xác nhận (`NULL` + `cho_thu_ho`)
    và tuyệt đối không tự đánh dấu đã thanh toán.
    """
    oid = don["id"]
    ma_don = str(don["ma_don"])
    cod_yeu_cau = tien_thu_ho(dict(don))
    cod_bao = _trich_so_tien_cod_xac_nhan_tu_hang(
        payload,
        carrier_code=carrier_code,
        trang_thai_goc=trang_thai_goc,
    )

    if cod_bao is None:
        if cod_yeu_cau > 0:
            await db.execute(
                """
                UPDATE orders
                SET trang_thai_doi_soat_cod = 'cho_thu_ho',
                    updated_at = now()
                WHERE id = $1
                  AND trang_thai_doi_soat_cod IN ('khong_ap_dung', 'chua_thu_ho')
                """,
                oid,
            )
            await db.log_event(
                "shipping.cod_unconfirmed_pending_reconcile",
                ref_id=oid,
                actor=actor,
                ma_don=ma_don,
                ma_van_don=ma_van_don,
                carrier=carrier_code,
                trang_thai_goc=trang_thai_goc,
                cod_yeu_cau_vnd=cod_yeu_cau,
            )
            return {
                "ok": True,
                "confirmed": False,
                "payment_auto_marked": False,
                "cod_hang_bao_da_thu_vnd": None,
                "trang_thai_doi_soat_cod": str(don.get("trang_thai_doi_soat_cod") or "")
                if str(don.get("trang_thai_doi_soat_cod") or "")
                in ("hang_bao_da_thu_cho_doi_soat", "da_doi_soat", "lech_doi_soat")
                else "cho_thu_ho",
                "reason": "missing_carrier_cod_confirmation",
            }
        return None

    if not ma_van_don or (cod_bao == 0 and cod_yeu_cau <= 0):
        return None

    from agent.commerce.thanh_toan import cap_nhat_thong_bao_cod_tu_hang_van_chuyen

    ket_qua = await cap_nhat_thong_bao_cod_tu_hang_van_chuyen(
        order_id=oid,
        cod_reported_vnd=cod_bao,
        carrier_waybill_ref=ma_van_don,
        actor=actor,
    )
    if cod_yeu_cau > 0 and cod_bao != cod_yeu_cau:
        if cod_bao == 0:
            await db.execute(
                """
                UPDATE orders
                SET trang_thai_doi_soat_cod = 'lech_doi_soat',
                    updated_at = now()
                WHERE id = $1
                  AND trang_thai_doi_soat_cod <> 'da_doi_soat'
                """,
                oid,
            )
            if ket_qua.get("trang_thai_doi_soat_cod") != "da_doi_soat":
                ket_qua["trang_thai_doi_soat_cod"] = "lech_doi_soat"
        await db.log_event(
            "shipping.cod_discrepancy",
            ref_id=oid,
            actor=actor,
            ma_don=ma_don,
            ma_van_don=ma_van_don,
            cod_yeu_cau_vnd=cod_yeu_cau,
            cod_hang_bao_vnd=cod_bao,
        )
        await cong_viec.tao_tu_don_hang(
            ma_don,
            tieu_de=f"Lệch tiền COD đơn {ma_don} ({ma_van_don})",
            mo_ta=(
                f"Đơn {ma_don} yêu cầu thu hộ {cod_yeu_cau:,}đ nhưng hãng {carrier_code.upper()} "
                f"báo thu {cod_bao:,}đ cho vận đơn {ma_van_don}. Đối soát công nợ COD trước khi chốt thanh toán."
            ).replace(",", ".")[:1000],
            khoa=f"don_hang:lech_cod:{ma_don}",
            conversation_id=don.get("conversation_id"),
            uu_tien="cao",
        )
    return ket_qua


async def _cap_nhat_trang_thai_van_chuyen_don(
    don: Mapping[str, Any],
    st_enum: InternalShippingStatus,
    *,
    carrier_code: str,
    ma_van_don: str,
    trang_thai_goc: str = "",
    mo_ta: str = "",
    event_time: datetime | None = None,
    ngay_du_kien_giao: datetime | None = None,
    timeline_items: Sequence[Any] = (),
    req_row: Mapping[str, Any] | None = None,
    actor: str = "system",
    payload: dict[str, Any] | None = None,
    nguon: str = "tracking",
    kiem_thu_tu_thoi_gian: bool = False,
    ghi_su_kien: bool = False,
    ghi_su_kien_neu_khong_doi: bool = False,
) -> dict[str, Any]:
    """
    Cập nhật trạng thái & lịch sử vận chuyển nguyên tử trong TX ngắn — dùng chung cho
    webhook, tra cứu chủ động và đối soát (`orders`, `shipping_waybill_requests`, `shipping_events`).
    """
    oid = don["id"]
    ts = event_time or datetime.now(timezone.utc)
    da_lay = st_enum in TRANG_THAI_DA_LAY_HANG
    timeline_json = (
        _jsonb([
            {
                "time": _iso_vn(it.thoi_gian),
                "status": it.trang_thai_hang,
                "internal_status": it.trang_thai_noi_bo.value,
                "location": it.dia_diem,
                "description": it.mo_ta,
                "carrier": carrier_code,
            }
            for it in timeline_items
        ])
        if timeline_items
        else None
    )
    append_item_json = (
        _jsonb([{
            "time": ts.isoformat(),
            "status": trang_thai_goc or st_enum.value,
            "internal_status": st_enum.value,
            "description": (mo_ta or "")[:300],
            "carrier": carrier_code,
        }])
        if timeline_json is None
        else None
    )
    payload_luu = {"source": nguon, **(payload or {})}

    ev_rows: list[Any] = []
    changed = False
    reason = ""
    reconciled_from_pending = False
    don_cuoi: dict[str, Any] = dict(don)

    async with db.pool().acquire() as conn:
        async with conn.transaction():
            don_tx = await conn.fetchrow("SELECT * FROM orders WHERE id = $1 FOR UPDATE", oid)
            if don_tx is None:
                return {"changed": False, "reason": "missing_order", "don": None, "ev_rows": []}
            don_cuoi = dict(don_tx)
            la_don_tm = str(don_tx.get("che_do_giao_dich") or "legacy") == "b1_lean"
            ma_vd_cu = str(don_tx.get("ma_van_don") or "").strip()
            ma_vd_chuan = ma_vd_cu or str(ma_van_don or "").strip()

            ts_cu = don_tx.get("cap_nhat_van_chuyen_luc")
            if kiem_thu_tu_thoi_gian and ts_cu is not None and ts < ts_cu:
                return {"changed": False, "reason": "stale_timestamp", "don": don_cuoi, "ev_rows": []}

            hop_le, ly_do_chan = _cho_phep_chuyen_trang_thai_giao(
                don_tx.get("trang_thai_giao_hang"),
                st_enum,
                da_lay_hang_hien_tai=bool(don_tx.get("van_don_da_lay_hang")),
            )
            can_gan_ma_vd = (not ma_vd_cu) and bool(ma_vd_chuan)

            if hop_le or (ly_do_chan == "duplicate" and can_gan_ma_vd):
                st_vc = doi_soat._VAN_CHUYEN_THEO_NOI_BO.get(
                    st_enum, str(don_tx.get("trang_thai_van_chuyen") or "cho_lay_hang")
                )
                updated_don = await conn.fetchrow(
                    """
                    UPDATE orders
                    SET trang_thai_giao_hang = $2,
                        trang_thai_van_chuyen = CASE
                            WHEN che_do_giao_dich = 'b1_lean' THEN $3
                            ELSE trang_thai_van_chuyen END,
                        van_don_da_lay_hang = CASE
                            WHEN van_don_da_lay_hang IS TRUE OR $4 THEN TRUE
                            ELSE van_don_da_lay_hang END,
                        ma_van_don = COALESCE(NULLIF(TRIM(ma_van_don), ''), $5),
                        don_vi_van_chuyen = COALESCE(NULLIF(TRIM(don_vi_van_chuyen), ''), $6),
                        ngay_du_kien_giao = COALESCE($7, ngay_du_kien_giao),
                        lich_su_giao_hang = CASE
                            WHEN $8::jsonb IS NOT NULL AND jsonb_array_length($8::jsonb) > 0 THEN $8::jsonb
                            WHEN $9::jsonb IS NOT NULL THEN COALESCE(lich_su_giao_hang, '[]'::jsonb) || $9::jsonb
                            ELSE lich_su_giao_hang END,
                        cap_nhat_van_chuyen_luc = $10,
                        erp_van_chuyen_trang_thai = CASE
                            WHEN erp_ma_don IS NOT NULL
                             AND erp_van_chuyen_trang_thai <> 'skipped_cancelled'
                             AND (trang_thai_giao_hang IS DISTINCT FROM $2 OR ma_van_don IS NULL)
                            THEN 'pending' ELSE erp_van_chuyen_trang_thai END,
                        erp_van_chuyen_thu_lai_luc = CASE
                            WHEN erp_ma_don IS NOT NULL
                             AND erp_van_chuyen_trang_thai <> 'skipped_cancelled'
                             AND (trang_thai_giao_hang IS DISTINCT FROM $2 OR ma_van_don IS NULL)
                            THEN now() ELSE erp_van_chuyen_thu_lai_luc END,
                        erp_van_chuyen_loi = CASE
                            WHEN erp_ma_don IS NOT NULL
                             AND erp_van_chuyen_trang_thai <> 'skipped_cancelled'
                             AND (trang_thai_giao_hang IS DISTINCT FROM $2 OR ma_van_don IS NULL)
                            THEN NULL ELSE erp_van_chuyen_loi END,
                        updated_at = now()
                    WHERE id = $1
                    RETURNING *
                    """,
                    oid,
                    st_enum.value,
                    st_vc,
                    da_lay,
                    ma_vd_chuan or None,
                    carrier_code or None,
                    ngay_du_kien_giao,
                    timeline_json,
                    append_item_json,
                    ts,
                )
                if updated_don is not None:
                    don_cuoi = dict(updated_don)
                changed = True

                if st_enum == InternalShippingStatus.CANCELLED and la_don_tm:
                    await conn.execute(
                        """
                        UPDATE shipping_waybill_requests
                        SET trang_thai = 'cancelled',
                            trang_thai_truoc_huy = NULL,
                            huy_luc = COALESCE(huy_luc, now()),
                            huy_boi = COALESCE(huy_boi, $2),
                            huy_ly_do = COALESCE(huy_ly_do, $3),
                            khoa_luc = NULL,
                            khoa_boi = NULL,
                            updated_at = now()
                        WHERE order_id = $1 AND trang_thai <> 'cancelled'
                        """,
                        oid,
                        actor,
                        (mo_ta or "Hãng vận chuyển báo hủy vận đơn")[:500],
                    )
                elif ma_vd_chuan:
                    rec_wb = await conn.fetchrow(
                        """
                        UPDATE shipping_waybill_requests
                        SET trang_thai = 'reconciled',
                            ma_van_don = COALESCE(NULLIF(TRIM(ma_van_don), ''), $2),
                            khoa_luc = NULL,
                            khoa_boi = NULL,
                            doi_soat_tiep_luc = NULL,
                            ly_do_chan = NULL,
                            xac_nhan_luc = COALESCE(xac_nhan_luc, now()),
                            xac_nhan_boi = COALESCE(xac_nhan_boi, $3),
                            updated_at = now()
                        WHERE order_id = $1
                          AND trang_thai IN ('not_sent', 'sending', 'unknown_timeout', 'reconciling', 'manual_required')
                        RETURNING id
                        """,
                        oid,
                        ma_vd_chuan,
                        actor,
                    )
                    reconciled_from_pending = rec_wb is not None
            else:
                reason = ly_do_chan
                if ghi_su_kien_neu_khong_doi and (timeline_json is not None or ngay_du_kien_giao is not None):
                    updated_tl = await conn.fetchrow(
                        """
                        UPDATE orders
                        SET ngay_du_kien_giao = COALESCE($2, ngay_du_kien_giao),
                            lich_su_giao_hang = CASE
                                WHEN $3::jsonb IS NOT NULL AND jsonb_array_length($3::jsonb) > 0 THEN $3::jsonb
                                ELSE lich_su_giao_hang END,
                            cap_nhat_van_chuyen_luc = GREATEST(COALESCE(cap_nhat_van_chuyen_luc, $4), $4),
                            updated_at = now()
                        WHERE id = $1
                        RETURNING *
                        """,
                        oid,
                        ngay_du_kien_giao,
                        timeline_json,
                        ts,
                    )
                    if updated_tl is not None:
                        don_cuoi = dict(updated_tl)

            if ghi_su_kien and (changed or ghi_su_kien_neu_khong_doi):
                req_id = req_row["id"] if req_row else await conn.fetchval(
                    "SELECT id FROM shipping_waybill_requests WHERE order_id = $1", oid
                )
                client_code = (
                    str(req_row["client_order_code"])
                    if req_row and req_row.get("client_order_code")
                    else str(don_cuoi["ma_don"])
                )
                ev_type = (
                    "waybill_cancelled"
                    if changed and st_enum == InternalShippingStatus.CANCELLED
                    else ("waybill_reconciled" if reconciled_from_pending else "tracking_checked")
                )
                await doi_soat.ghi_su_kien_van_chuyen(
                    conn,
                    order_id=oid,
                    waybill_request_id=req_id,
                    ma_don=str(don_cuoi["ma_don"]),
                    provider=carrier_code,
                    event_type=ev_type,
                    ma_van_don=ma_vd_chuan or None,
                    client_order_code=client_code,
                    carrier_status=trang_thai_goc or st_enum.value,
                    internal_status=st_enum.value,
                    description=(mo_ta or f"Cập nhật trạng thái {st_enum.value}")[:500],
                    actor=actor,
                    payload=payload_luu,
                    occurred_at=ts,
                )
                ev_rows = list(
                    await conn.fetch(
                        """
                        SELECT id, event_type, provider, ma_van_don, client_order_code,
                               carrier_status, internal_status, description, actor, occurred_at
                        FROM shipping_events
                        WHERE order_id = $1
                        ORDER BY occurred_at DESC, created_at DESC
                        LIMIT 50
                        """,
                        oid,
                    )
                )

    return {
        "changed": changed,
        "reason": reason,
        "reconciled_from_pending": reconciled_from_pending,
        "don": don_cuoi,
        "ev_rows": ev_rows,
    }


async def _kich_hoat_ban_giao_neu_can(
    don: Mapping[str, Any],
    *,
    carrier_code: str,
    ma_van_don: str,
    erp_adapter: Any = None,
    actor: str = "shipping_webhook",
) -> dict[str, Any]:
    """Kích hoạt xuất kho bàn giao đúng 1 lần qua `ban_giao_xuat_kho` -> `deliver_order_atomic` (bên ngoài PG TX)."""
    if str(don.get("che_do_giao_dich") or "legacy") != "b1_lean":
        return {"triggered": False, "reason": "not_commercial_order"}
    if don.get("erp_delivery_note") or str(don.get("trang_thai_giu_hang") or "") == "da_xuat_kho":
        return {
            "triggered": False,
            "already_handed_off": True,
            "erp_delivery_note": don.get("erp_delivery_note"),
        }
    if str(don.get("trang_thai_giu_hang") or "") == "cho_xuat_kho_ban_giao":
        return {
            "triggered": False,
            "handoff_pending": True,
            "trang_thai_dong_bo": don.get("trang_thai_dong_bo"),
        }
    if (
        str(don.get("trang_thai_thuong_mai") or "") != "da_xac_nhan"
        or str(don.get("trang_thai_giu_hang") or "") != "da_giu_du"
        or not str(don.get("erp_ma_don") or "").strip()
        or int(don.get("erp_order_revision") or 0) < 1
    ):
        return {
            "triggered": False,
            "reason": f"order_not_eligible:{don.get('trang_thai_thuong_mai')}:{don.get('trang_thai_giu_hang')}",
        }

    from agent.commerce.service import (
        LoiNghiepVuThuongMai,
        ban_giao_xuat_kho,
        lay_nguon_erpnext_v2,
    )

    try:
        erp_v2 = await lay_nguon_erpnext_v2(erp_adapter)
    except LoiNghiepVuThuongMai as exc:
        await db.log_event(
            "shipping.webhook_handoff_failed",
            ref_id=don["id"],
            actor=actor,
            ma_don=str(don["ma_don"]),
            ma_van_don=ma_van_don,
            ma_loi=exc.ma_loi,
            loi=exc.thong_diep[:300],
        )
        return {"triggered": False, "ok": False, "ma_loi": exc.ma_loi, "loi": exc.thong_diep}
    if not hasattr(erp_v2, "deliver_order_atomic"):
        return {"triggered": False, "ok": False, "ma_loi": "ERP_DELIVER_RPC_UNSUPPORTED"}

    exp_rev = int(don["erp_order_revision"])
    try:
        kq = await ban_giao_xuat_kho(
            order_id=don["id"],
            expected_revision=exp_rev,
            bang_chung_ban_giao={
                "handoff_source": "carrier_webhook_picked",
                "handoff_ref": f"{carrier_code}:{ma_van_don}",
            },
            idempotency_key=f"cmd:deliver:{don['id']}:r{exp_rev}",
            send_notification=False,
            caller_type="system",
            adapter=erp_v2,
        )
    except LoiNghiepVuThuongMai as exc:
        if exc.ma_loi in ("ALREADY_HANDED_OFF", "CONCURRENT_ORDER_COMMAND_IN_FLIGHT"):
            return {
                "triggered": False,
                "already_handed_off": exc.ma_loi == "ALREADY_HANDED_OFF",
                "in_flight": exc.ma_loi == "CONCURRENT_ORDER_COMMAND_IN_FLIGHT",
                "ma_loi": exc.ma_loi,
            }
        await db.log_event(
            "shipping.webhook_handoff_failed",
            ref_id=don["id"],
            actor=actor,
            ma_don=str(don["ma_don"]),
            ma_van_don=ma_van_don,
            ma_loi=exc.ma_loi,
            loi=exc.thong_diep[:300],
        )
        await cong_viec.tao_tu_don_hang(
            str(don["ma_don"]),
            tieu_de=f"Kiểm tra xuất kho bàn giao đơn {don['ma_don']} ({exc.ma_loi})",
            mo_ta=(
                f"Hãng {carrier_code.upper()} đã xác nhận lấy vận đơn {ma_van_don}, "
                f"nhưng bước xuất kho trên ERPNext chưa hoàn tất ({exc.ma_loi}: {exc.thong_diep}). "
                "Kiểm tra chứng từ / Stock Hold và hoàn tất xuất kho bàn giao."
            )[:1000],
            khoa=f"don_hang:xuat_kho_van_chuyen:{don['ma_don']}",
            conversation_id=don.get("conversation_id"),
            uu_tien="cao",
        )
        return {"triggered": True, "ok": False, "ma_loi": exc.ma_loi, "loi": exc.thong_diep, "chi_tiet": exc.chi_tiet}

    if kq.get("trang_thai_giao_dich") == "chua_ro_ket_qua":
        await db.log_event(
            "shipping.webhook_handoff_failed",
            ref_id=don["id"],
            actor=actor,
            ma_don=str(don["ma_don"]),
            ma_van_don=ma_van_don,
            khong_ro_ket_qua=True,
            command_id=kq.get("command_id"),
        )
        return {
            "triggered": True,
            "ok": False,
            "khong_ro_ket_qua": True,
            "trang_thai_giao_dich": "chua_ro_ket_qua",
            "command_id": kq.get("command_id"),
        }

    await db.log_event(
        "shipping.webhook_handoff_triggered",
        ref_id=don["id"],
        actor=actor,
        ma_don=str(don["ma_don"]),
        ma_van_don=ma_van_don,
        erp_delivery_note=kq.get("erp_delivery_note"),
        idempotent_replay=bool(kq.get("idempotent_replay")),
    )
    return {
        "triggered": True,
        "ok": True,
        "idempotent_replay": bool(kq.get("idempotent_replay")),
        "erp_delivery_note": kq.get("erp_delivery_note"),
    }


async def _xu_ly_nghiep_vu_sau_cap_nhat_van_chuyen(
    don: Mapping[str, Any],
    st_noi_bo: InternalShippingStatus,
    *,
    carrier_code: str,
    provider_name_hien: str,
    ma_van_don: str,
    trang_thai_goc: str = "",
    mo_ta: str = "",
    payload: Mapping[str, Any] | None = None,
    actor: str = "system",
    erp_adapter: Any = None,
) -> dict[str, Any]:
    """
    Điều phối các nghiệp vụ sau khi cập nhật trạng thái đơn thương mại (dùng chung cho
    webhook, tra cứu chủ động và đối soát): xuất kho bàn giao, COD, công việc sự cố/hoàn/hủy
    và thông báo Outbox VC-30.
    """
    ma_don = str(don["ma_don"])
    oid = don["id"]
    da_huy_don = str(don.get("trang_thai") or "") == "da_huy" or str(don.get("trang_thai_thuong_mai") or "") == "da_huy"
    ket_qua: dict[str, Any] = {"handoff": None, "cod": None, "notification": None}

    # 1. Đã lấy hàng -> xuất kho bàn giao đúng 1 lần trên ERPNext (`ban_giao_xuat_kho`).
    if st_noi_bo in TRANG_THAI_DA_LAY_HANG and not da_huy_don:
        ket_qua["handoff"] = await _kich_hoat_ban_giao_neu_can(
            don,
            carrier_code=carrier_code,
            ma_van_don=ma_van_don,
            erp_adapter=erp_adapter,
            actor=actor,
        )

    # 2. Xử lý từng mốc trạng thái nghiệp vụ.
    if st_noi_bo == InternalShippingStatus.DELIVERED:
        if da_huy_don:
            await db.log_event(
                "shipping.giao_don_da_huy",
                ref_id=oid,
                ma_don=ma_don,
                ma_van_don=ma_van_don,
                carrier=carrier_code,
            )
            await cong_viec.tao_tu_don_hang(
                ma_don,
                tieu_de=f"Hãng báo ĐÃ GIAO đơn đã huỷ {ma_don}",
                mo_ta=(
                    f"Đơn {ma_don} đã huỷ nhưng {carrier_code.upper()} báo đã giao vận đơn {ma_van_don}. "
                    "Liên hệ khách để thu tiền hoặc thu hồi hàng và đối chiếu chứng từ ERPNext."
                )[:1000],
                khoa=f"don_hang:giao_don_da_huy:{ma_van_don or ma_don}",
                conversation_id=don.get("conversation_id"),
                uu_tien="cao",
            )
            ket_qua["can_nguoi_xem"] = True
            return ket_qua

        await db.execute(
            "UPDATE orders SET trang_thai = 'da_giao', updated_at = now() "
            "WHERE id = $1 AND trang_thai <> 'da_huy'",
            oid,
        )
        ket_qua["cod"] = await _xu_ly_cod_sau_giao_thanh_cong(
            don,
            carrier_code=carrier_code,
            ma_van_don=ma_van_don,
            trang_thai_goc=trang_thai_goc,
            payload=payload,
            actor=actor,
        )

    elif st_noi_bo == InternalShippingStatus.CANCELLED:
        # Hãng báo hủy vận đơn ngoài luồng hủy đơn hàng: KHÔNG tự hủy đơn, KHÔNG giải phóng tồn/voucher.
        if not da_huy_don:
            await db.log_event(
                "shipping.carrier_cancelled_outside_order_cancel",
                ref_id=oid,
                actor=actor,
                ma_don=ma_don,
                ma_van_don=ma_van_don,
                carrier=carrier_code,
                da_lay_hang=bool(don.get("van_don_da_lay_hang")),
            )
            nhac_erp = f" ({don['erp_ma_don']})" if don.get("erp_ma_don") else ""
            await cong_viec.tao_tu_don_hang(
                ma_don,
                tieu_de=f"Hãng báo hủy vận đơn {ma_van_don} ngoài luồng hủy đơn ({ma_don})",
                mo_ta=(
                    f"Hãng {carrier_code.upper()} báo vận đơn {ma_van_don} của đơn {ma_don}{nhac_erp} đã hủy "
                    f"ngoài luồng hủy đơn hàng (lý do: {mo_ta or 'không ghi'}). Hệ thống CHỈ ghi nhận trạng thái "
                    "vận chuyển, KHÔNG tự hủy đơn, KHÔNG giải phóng tồn giữ hoặc hoàn voucher — nhân viên cần kiểm tra và xử lý."
                )[:1000],
                khoa=f"don_hang:van_don_huy_ngoai_luong:{ma_don}",
                conversation_id=don.get("conversation_id"),
                uu_tien="cao",
            )
            ket_qua["can_nguoi_xem"] = True
        return ket_qua

    elif st_noi_bo == InternalShippingStatus.DELIVERY_FAILED:
        await db.log_event(
            "shipping.delivery_alert",
            ref_id=oid,
            ma_don=ma_don,
            ma_van_don=ma_van_don,
            ly_do=mo_ta or "Giao hàng không thành công",
        )
        await cong_viec.tao_tu_van_chuyen(
            ma_don,
            tieu_de=f"Gọi khách hẹn giao lại đơn {ma_don}",
            mo_ta=(
                f"Hãng {carrier_code.upper()} báo giao không thành công (mã {trang_thai_goc or 'failed'}). "
                f"Lý do hãng ghi: {mo_ta or 'không ghi'}. Gọi khách hẹn giao lại trước khi hãng hoàn hàng."
            )[:1000],
            khoa=f"van_chuyen:that_bai:{ma_van_don}:{trang_thai_goc or 'failed'}",
            conversation_id=don.get("conversation_id"),
        )

    elif st_noi_bo == InternalShippingStatus.RETURNING:
        await db.log_event(
            "shipping.returning",
            ref_id=oid,
            ma_don=ma_don,
            ma_van_don=ma_van_don,
            carrier=carrier_code,
            st_goc=trang_thai_goc,
        )
        await cong_viec.tao_tu_don_hang(
            ma_don,
            tieu_de=f"Theo dõi đơn đang hoàn về kho {ma_don}",
            mo_ta=(
                f"Hãng {carrier_code.upper()} báo vận đơn {ma_van_don} đang trên đường hoàn về kho "
                f"(mã {trang_thai_goc or 'returning'}). Chưa tác động tồn kho hoặc hoàn tiền."
            )[:1000],
            khoa=f"don_hang:dang_hoan:{ma_don}",
            conversation_id=don.get("conversation_id"),
            uu_tien="thuong",
        )

    elif st_noi_bo == InternalShippingStatus.RETURNED:
        # Không tự nhập lại tồn kho hay hoàn tiền (thuộc CM-06).
        await db.log_event(
            "shipping.returned_cho_kiem_hang",
            ref_id=oid,
            ma_don=ma_don,
            ma_van_don=ma_van_don,
            carrier=carrier_code,
        )
        nhac_erp = f" Chứng từ ERPNext: {don['erp_ma_don']}." if don.get("erp_ma_don") else ""
        await cong_viec.tao_tu_don_hang(
            ma_don,
            tieu_de=f"Kiểm tra hàng hoàn đơn {ma_don}",
            mo_ta=(
                f"Hãng {carrier_code.upper()} xác nhận đã hoàn vận đơn {ma_van_don} về kho. "
                "Kiểm tra hàng thực tế và xử lý hoàn hàng/hoàn tiền theo quy trình đổi trả — hệ thống "
                f"KHÔNG tự nhập lại tồn kho hay hoàn tiền.{nhac_erp}"
            )[:1000],
            khoa=f"don_hang:kiem_hang_hoan:{ma_don}",
            conversation_id=don.get("conversation_id"),
            uu_tien="cao",
        )

    # 3. Thông báo khách hàng qua Outbox theo mốc VC-30 (xác định sẵn, chống trùng theo `ma_van_don`).
    mau_vc30 = _noi_dung_thong_bao_van_chuyen(
        st_noi_bo,
        ma_don=ma_don,
        ma_van_don=ma_van_don,
        ten_hang=provider_name_hien or NHAN_HANG_VAN_CHUYEN.get(carrier_code, carrier_code.upper()),
        trang_thai_goc=trang_thai_goc,
        mo_ta=mo_ta,
    )
    if mau_vc30 is not None:
        ket_qua["notification"] = await _bao_khach(don.get("conversation_id"), mau_vc30[0], mau_vc30[1])

    return ket_qua


async def tra_cuu_van_don(ma_tra_cuu: str) -> TrackingResult:
    """Tra cứu thời gian thực theo mã đơn hoặc mã vận đơn."""
    ma_sach = ma_tra_cuu.strip()
    order = await db.fetchrow(
        "SELECT * FROM orders WHERE ma_don = $1 OR ma_van_don = $1", ma_sach
    )
    if not order:
        from agent import cau_hinh_dong

        try:
            await cau_hinh_dong.dong_bo(khoa=("SHIPPING_PROVIDER",))
        except cau_hinh_dong.LoiDocCauHinhCSDL as exc:
            return TrackingResult(ok=False, ma_van_don=ma_sach, don_vi="",
                                  trang_thai_noi_bo=InternalShippingStatus.DELIVERING,
                                  trang_thai_goc="loi_cau_hinh_csdl", loi=str(exc))
        try:
            provider = get_provider()
        except ValueError as exc:
            return TrackingResult(ok=False, ma_van_don=ma_sach, don_vi="",
                                  trang_thai_noi_bo=InternalShippingStatus.DELIVERING,
                                  trang_thai_goc="khong_tra_duoc", loi=str(exc))
        try:
            await _dong_bo_cau_hinh_hang(provider.code)
        except cau_hinh_dong.LoiDocCauHinhCSDL as exc:
            return TrackingResult(ok=False, ma_van_don=ma_sach, don_vi=provider.code,
                                  trang_thai_noi_bo=InternalShippingStatus.DELIVERING,
                                  trang_thai_goc="loi_cau_hinh_csdl", loi=str(exc))
        return await provider.tra_cuu(ma_sach)

    ma_van_don = str(order.get("ma_van_don") or "").strip()
    if not ma_van_don:
        return TrackingResult(
            ok=True,
            ma_van_don="",
            don_vi=str(order.get("don_vi_van_chuyen") or "ghn"),
            trang_thai_noi_bo=InternalShippingStatus.DELIVERING,
            trang_thai_goc="chua_tao_van_don",
            vi_tri_hien_tai="Kho hàng shop (Đang chuẩn bị đóng gói)",
            loi="Đơn hàng đang được chuẩn bị tại kho, chưa bàn giao cho bưu tá.",
        )

    provider_name = str(order.get("don_vi_van_chuyen") or "mock")
    try:
        provider = get_provider(provider_name)
    except ValueError as exc:
        return TrackingResult(ok=False, ma_van_don=ma_van_don, don_vi=provider_name,
                              trang_thai_noi_bo=InternalShippingStatus.DELIVERING,
                              trang_thai_goc="khong_tra_duoc", loi=str(exc))
    from agent import cau_hinh_dong

    try:
        await _dong_bo_cau_hinh_hang(provider.code)
    except cau_hinh_dong.LoiDocCauHinhCSDL as exc:
        return TrackingResult(ok=False, ma_van_don=ma_van_don, don_vi=provider.code,
                              trang_thai_noi_bo=InternalShippingStatus.DELIVERING,
                              trang_thai_goc="loi_cau_hinh_csdl", loi=str(exc))
    result = await provider.tra_cuu(ma_van_don)
    if result.ok:
        await _cap_nhat_trang_thai_van_chuyen_don(
            order,
            result.trang_thai_noi_bo,
            carrier_code=provider.code,
            ma_van_don=ma_van_don,
            trang_thai_goc=result.trang_thai_goc,
            mo_ta=result.vi_tri_hien_tai,
            ngay_du_kien_giao=result.ngay_du_kien_giao,
            timeline_items=result.lich_su,
            nguon="tracking",
            ghi_su_kien=False,
        )
    return result


def _dinh_dang_phan_hoi_tao_van_don_don_hang(
    *,
    don: Mapping[str, Any],
    req_row: Mapping[str, Any] | None,
    idempotent_replay: bool,
    erp_sync: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return {
        "ok": True,
        "http_status": 200,
        "idempotent_replay": idempotent_replay,
        "order_id": str(don["id"]),
        "ma_don": str(don["ma_don"]),
        "erp_ma_don": don.get("erp_ma_don"),
        "ma_van_don": str(don.get("ma_van_don") or (req_row or {}).get("ma_van_don") or ""),
        "don_vi": str(don.get("don_vi_van_chuyen") or (req_row or {}).get("provider") or ""),
        "client_order_code": str((req_row or {}).get("client_order_code") or don["ma_don"]),
        "phi_van_chuyen_hang_vnd": int((req_row or {}).get("phi_van_chuyen") or don.get("phi_van_chuyen") or 0),
        "phi_van_chuyen_don_vnd": int(don.get("phi_van_chuyen") or 0),
        "payable_total_vnd": int(don.get("payable_total_vnd") or 0),
        "thu_ho_cod_vnd": tien_thu_ho(dict(don)),
        "trang_thai_giao_hang": str(don.get("trang_thai_giao_hang") or "ready_to_pick"),
        "trang_thai_van_chuyen": str(don.get("trang_thai_van_chuyen") or "cho_lay_hang"),
        "ngay_du_kien_giao": _iso_vn(don.get("ngay_du_kien_giao")),
        "erp_sync": erp_sync,
    }


async def tinh_phi_van_chuyen(
    *,
    order_id: uuid.UUID | str | None = None,
    khach_dia_chi: str | None = None,
    items: Sequence[Mapping[str, Any]] | None = None,
    tong_khoi_luong_gram: int | None = None,
    gia_tri_don_vnd: int | None = None,
    thu_ho_cod_vnd: int | None = None,
    service_id: int | None = None,
    service_type_id: int = 2,
    coupon: str = "",
    transport: str = "road",
    deliver_option: str = "",
    hang_yeu_cau: str = "",
    nguoi_thuc_hien: Mapping[str, Any] | None = None,
    caller_type: str = "staff",
    provider: BaseShippingProvider | None = None,
) -> dict[str, Any]:
    """Tính phí vận chuyển dự kiến cho đơn hàng hoặc địa chỉ báo giá trực tiếp từ API hãng."""
    from agent.commerce.service import (
        LoiNghiepVuThuongMai,
        _ep_uuid,
        _giao_dich_pg_ngan,
        _kiem_pham_vi_don_hien_hanh,
        _kiem_quyen_nhan_vien,
        _ten_nguoi_thuc_hien,
        khang_dinh_khong_giu_pg_tx_qua_http,
    )

    if caller_type == "staff":
        _kiem_quyen_nhan_vien(
            nguoi_thuc_hien,
            ("van_chuyen.doc", "van_chuyen.tao", "don.tao", "don.sua"),
            hanh_dong_mo_ta="tính phí vận chuyển",
        )

    actor_name = _ten_nguoi_thuc_hien(nguoi_thuc_hien, caller_type=caller_type)
    don_info: dict[str, Any] | None = None
    order_items_rows: list[dict[str, Any]] = []
    if order_id is not None:
        oid = _ep_uuid(order_id, ten_truong="order_id")
        async with _giao_dich_pg_ngan() as conn:
            don_info = await _kiem_pham_vi_don_hien_hanh(
                conn, oid, caller_type=caller_type, nguoi=nguoi_thuc_hien, khoa_dong=False
            )
            order_items_rows = [
                dict(r)
                for r in await conn.fetch(
                    "SELECT * FROM order_items WHERE order_id = $1 ORDER BY line_no ASC",
                    oid,
                )
            ]

    dia_chi = str(khach_dia_chi if khach_dia_chi is not None else (don_info or {}).get("khach_dia_chi") or "").strip()
    if not dia_chi:
        raise LoiNghiepVuThuongMai(
            422,
            "SHIPPING_ADDRESS_REQUIRED",
            "Bắt buộc có địa chỉ giao hàng để tính phí vận chuyển từ hãng.",
        )

    src_items = items if items is not None else (don_info or {}).get("items")
    ship_items, gram_tu_items = _dong_goi_shipping_items(src_items, order_items_rows)
    weight_gram = max(1, int(tong_khoi_luong_gram)) if tong_khoi_luong_gram is not None else (gram_tu_items or 500)

    if gia_tri_don_vnd is not None:
        gia_tri = max(0, int(gia_tri_don_vnd))
    elif don_info is not None:
        gia_tri = max(
            0,
            int(don_info.get("goods_net_total_vnd") or don_info.get("payable_total_vnd") or don_info.get("tong_tien") or 0),
        )
    else:
        gia_tri = sum(it.don_gia * it.so_luong for it in ship_items)

    if thu_ho_cod_vnd is not None:
        cod_vnd = max(0, int(thu_ho_cod_vnd))
    elif don_info is not None:
        cod_vnd = tien_thu_ho(don_info)
    else:
        cod_vnd = gia_tri

    prov, code_hang, vt_hien, loi = await phan_giai_hang_van_hanh(
        hang_yeu_cau=hang_yeu_cau,
        provider=provider,
    )
    if loi is not None or prov is None:
        raise LoiNghiepVuThuongMai(
            int((loi or {}).get("http_status", 409)),
            str((loi or {}).get("ma_loi_tm", "SHIPPING_PROVIDER_NOT_ACTIVE")),
            str((loi or {}).get("loi", "Hãng vận chuyển chưa sẵn sàng.")),
            chi_tiet=(loi or {}).get("chi_tiet") or {},
        )

    khang_dinh_khong_giu_pg_tx_qua_http("tinh_phi_van_chuyen")
    kq = await prov.tinh_phi(
        ShippingFeeRequest(
            khach_dia_chi=dia_chi,
            tong_khoi_luong_gram=weight_gram,
            gia_tri_don_vnd=gia_tri,
            thu_ho_cod_vnd=cod_vnd,
            service_id=service_id,
            service_type_id=int(service_type_id or 2),
            coupon=(coupon or "").strip(),
            transport=(transport or "road").strip() or "road",
            deliver_option=(deliver_option or "").strip(),
        )
    )
    if not kq.ok:
        if kq.khong_ro_ket_qua:
            raise LoiNghiepVuThuongMai(
                504,
                "CARRIER_FEE_INDETERMINATE",
                kq.loi or f"Hãng {code_hang.upper()} tạm gián đoạn khi tính phí vận chuyển.",
                chi_tiet={"don_vi": code_hang},
            )
        if kq.can_nguoi_xac_nhan:
            raise LoiNghiepVuThuongMai(
                422,
                "SHIPPING_ADDRESS_OR_CONFIG_INVALID",
                kq.loi or "Địa chỉ hoặc cấu hình hãng chưa đủ điều kiện tính phí.",
                chi_tiet={"don_vi": code_hang},
            )
        raise LoiNghiepVuThuongMai(
            409,
            "CARRIER_FEE_REJECTED",
            kq.loi or f"Hãng {code_hang.upper()} từ chối tính phí vận chuyển.",
            chi_tiet={"don_vi": code_hang},
        )

    await db.log_event(
        "shipping.b1_lean_fee_calculated",
        ref_id=don_info["id"] if don_info else None,
        actor=actor_name,
        ma_don=(don_info or {}).get("ma_don"),
        carrier=code_hang,
        phi_van_chuyen_vnd=kq.phi_van_chuyen_vnd,
        weight_gram=weight_gram,
    )
    return {
        "ok": True,
        "order_id": str(don_info["id"]) if don_info else None,
        "ma_don": str(don_info["ma_don"]) if don_info else None,
        "don_vi": code_hang,
        "ten_hang": NHAN_HANG_VAN_CHUYEN.get(code_hang, prov.name),
        "phi_van_chuyen_vnd": int(kq.phi_van_chuyen_vnd),
        "phi_dich_vu_vnd": int(kq.phi_dich_vu_vnd),
        "phi_bao_hiem_vnd": int(kq.phi_bao_hiem_vnd),
        "phi_cod_vnd": int(kq.phi_cod_vnd),
        "dich_vu_ap_dung": kq.dich_vu_ap_dung,
        "tong_khoi_luong_gram": weight_gram,
        "gia_tri_don_vnd": gia_tri,
        "thu_ho_cod_vnd": cod_vnd,
        "van_tay_van_hanh": vt_hien,
        "chi_tiet_hang": kq.du_lieu_goc,
    }


async def tao_van_don_don_hang(
    *,
    order_id: uuid.UUID | str,
    hang_yeu_cau: str = "",
    van_tay_xac_nhan: str = "",
    yeu_cau_giao: str = "KHONGCHOXEMHANG",
    ghi_chu: str | None = None,
    nguoi_thuc_hien: Mapping[str, Any] | None = None,
    caller_type: str = "staff",
    provider: BaseShippingProvider | None = None,
    erp_adapter: Any = None,
) -> dict[str, Any]:
    """Tạo vận đơn 1:1 cho đơn thương mại (Single SoR, không đụng tồn kho PG, không giữ TX qua HTTP)."""
    from agent.commerce.service import (
        LoiNghiepVuThuongMai,
        _ep_uuid,
        _giao_dich_pg_ngan,
        _khoa_tu_van_don_trong_tx,
        _kiem_pham_vi_don_hien_hanh,
        _kiem_quyen_nhan_vien,
        _ten_nguoi_thuc_hien,
    )

    if caller_type == "staff":
        _kiem_quyen_nhan_vien(
            nguoi_thuc_hien,
            ("van_chuyen.tao",),
            hanh_dong_mo_ta="tạo vận đơn cho đơn hàng",
        )
    elif caller_type not in ("system", "worker"):
        raise LoiNghiepVuThuongMai(403, "INVALID_CALLER_TYPE", f"caller_type không hợp lệ: {caller_type!r}")

    yc_giao = str(yeu_cau_giao or "KHONGCHOXEMHANG").strip().upper()
    if yc_giao not in YEU_CAU_GIAO_HOP_LE:
        raise LoiNghiepVuThuongMai(422, "INVALID_REQUIRED_NOTE", f"yeu_cau_giao không hợp lệ: {yc_giao!r}.")

    oid = _ep_uuid(order_id, ten_truong="order_id")
    actor_name = _ten_nguoi_thuc_hien(nguoi_thuc_hien, caller_type=caller_type)
    prov, code_hang, _vt, loi = await phan_giai_hang_van_hanh(
        hang_yeu_cau=hang_yeu_cau,
        van_tay_xac_nhan=van_tay_xac_nhan,
        provider=provider,
    )
    if loi is not None or prov is None:
        raise LoiNghiepVuThuongMai(
            int((loi or {}).get("http_status", 409)),
            str((loi or {}).get("ma_loi_tm", "SHIPPING_PROVIDER_NOT_ACTIVE")),
            str((loi or {}).get("loi", "Hãng vận chuyển chưa sẵn sàng.")),
            chi_tiet=(loi or {}).get("chi_tiet") or {},
        )

    claim_token = uuid.uuid4().hex
    req_payload: CreateWaybillRequest | None = None
    don_snapshot: dict[str, Any] = {}
    ma_don = ""

    # PG TX 1 ngắn: xác minh đơn thương mại đã giữ đủ hàng trên ERPNext và nhận claim 1:1 trước HTTP.
    async with _giao_dich_pg_ngan() as conn:
        await _khoa_tu_van_don_trong_tx(conn, oid)
        don_tx = await _kiem_pham_vi_don_hien_hanh(
            conn, oid, caller_type=caller_type, nguoi=nguoi_thuc_hien, khoa_dong=True
        )
        don_snapshot = dict(don_tx)
        ma_don = str(don_tx["ma_don"])

        if str(don_tx.get("che_do_giao_dich") or "legacy") != "b1_lean":
            raise LoiNghiepVuThuongMai(
                409,
                "ORDER_NOT_B1_LEAN",
                f"Đơn {ma_don} thuộc luồng cũ, không tạo vận đơn qua luồng đơn thương mại.",
            )

        tt_don = str(don_tx.get("trang_thai") or "")
        tt_tm = str(don_tx.get("trang_thai_thuong_mai") or "")
        tt_duyet = str(don_tx.get("trang_thai_phe_duyet") or "")
        tt_giu = str(don_tx.get("trang_thai_giu_hang") or "")
        tt_db = str(don_tx.get("trang_thai_dong_bo") or "")

        if tt_don in ("da_huy", "huy") or tt_tm == "da_huy":
            raise LoiNghiepVuThuongMai(409, "ORDER_ALREADY_CANCELLED", f"Đơn hàng {ma_don} đã hủy, không thể tạo vận đơn.")
        if tt_duyet == "cho_duyet":
            raise LoiNghiepVuThuongMai(
                409, "ORDER_PENDING_APPROVAL", f"Đơn hàng {ma_don} đang chờ phê duyệt, chưa được phép tạo vận đơn."
            )
        if (
            tt_don != "da_chot"
            or tt_tm != "da_xac_nhan"
            or not str(don_tx.get("erp_ma_don") or "").strip()
            or int(don_tx.get("erp_order_revision") or 0) <= 0
            or tt_giu != "da_giu_du"
        ):
            raise LoiNghiepVuThuongMai(
                409,
                "ORDER_NOT_CONFIRMED_IN_ERP",
                (
                    f"Đơn hàng {ma_don} chưa ở trạng thái đã xác nhận và giữ đủ hàng trên ERPNext "
                    f"(thuong_mai={tt_tm}, giu_hang={tt_giu})."
                ),
            )
        if tt_db in ("dang_xu_ly", "chua_ro_ket_qua", "cho_doi_soat", "can_xu_ly_thu_cong"):
            raise LoiNghiepVuThuongMai(
                409,
                "ORDER_COMMAND_RECONCILE_PENDING",
                f"Đơn hàng {ma_don} đang có giao dịch ERPNext chưa ngã ngũ ({tt_db}), chưa thể tạo vận đơn.",
            )
        in_flight = await conn.fetchval(
            """
            SELECT 1 FROM commerce_commands
            WHERE order_id = $1
              AND status IN ('dispatched', 'in_flight', 'unknown_timeout', 'pending_reconcile')
            LIMIT 1
            """,
            oid,
        )
        if in_flight:
            raise LoiNghiepVuThuongMai(
                409,
                "ORDER_COMMAND_RECONCILE_PENDING",
                f"Đơn hàng {ma_don} đang có lệnh thương mại chưa hoàn tất, chưa thể tạo vận đơn.",
            )

        async def _chuan_bi_payload_truoc_claim() -> dict[str, Any]:
            nonlocal req_payload
            order_items_rows = [
                dict(r)
                for r in await conn.fetch(
                    "SELECT * FROM order_items WHERE order_id = $1 ORDER BY line_no ASC",
                    oid,
                )
            ]
            khach_ten, khach_sdt, khach_dia_chi, ship_items, tong_g, thieu = _kiem_thong_tin_giao_nhan(
                don_tx, order_items_rows
            )
            if thieu:
                raise LoiNghiepVuThuongMai(
                    422,
                    "SHIPPING_INFO_INCOMPLETE",
                    f"Thiếu thông tin giao nhận: {', '.join(thieu)}. Vui lòng bổ sung trước khi tạo vận đơn.",
                    chi_tiet={"thieu": thieu},
                )
            cod_val = tien_thu_ho(don_tx)
            tong_hang = max(
                0,
                int(don_tx.get("goods_net_total_vnd") or don_tx.get("payable_total_vnd") or don_tx.get("tong_tien") or 0),
            )
            ghi_chu_sach = str(ghi_chu if ghi_chu is not None else (don_tx.get("ghi_chu") or "")).strip()
            req_payload = CreateWaybillRequest(
                ma_don=ma_don,
                khach_ten=khach_ten,
                khach_sdt=khach_sdt,
                khach_dia_chi=khach_dia_chi,
                items=ship_items,
                tong_tien=tong_hang,
                thu_ho_cod=cod_val,
                tong_khoi_luong_gram=tong_g,
                ghi_chu=ghi_chu_sach,
                yeu_cau_giao=yc_giao,
                client_order_code=ma_don,
            )
            return {"cod_vnd": cod_val, "tong_gram": tong_g}

        claim = await _claim_gui_van_don_trong_tx(
            conn,
            don_tx=don_tx,
            provider_code=code_hang,
            claim_token=claim_token,
            actor=actor_name,
            chan_thay_the_sau_huy=True,
            truoc_khi_claim=_chuan_bi_payload_truoc_claim,
        )

    claimed_client_code = str(claim["client_order_code"])
    if claim["action"] == "replacement_forbidden":
        st_req = claim["trang_thai_yeu_cau"]
        raise LoiNghiepVuThuongMai(
            409,
            "WAYBILL_REPLACEMENT_FORBIDDEN",
            (
                f"Vận đơn của đơn {ma_don} đang hủy hoặc đã hủy ({st_req}); "
                "hệ thống 1:1 không hỗ trợ tạo vận đơn thay thế (D-1/D-2)."
            ),
            chi_tiet={"trang_thai_yeu_cau": st_req, "ma_van_don": claim.get("ma_van_don")},
        )

    kq_gui = await _thuc_thi_gui_van_don_sau_claim(
        claim=claim,
        don_snapshot=don_snapshot,
        provider=prov,
        claim_token=claim_token,
        req_payload=req_payload,
        la_don_thuong_mai=True,
        actor=actor_name,
        erp_adapter=erp_adapter,
        _da_dong_bo_erp=(provider is None),
    )
    loai = kq_gui["loai"]
    res_gui: CreateWaybillResult = kq_gui["result"]

    if loai == "ok":
        if not kq_gui.get("idempotent_replay") and res_gui.ma_van_don:
            await _gui_thong_bao_tao_van_don(
                kq_gui["don"], ma_van_don=res_gui.ma_van_don, ten_hang=prov.name,
            )
        return _dinh_dang_phan_hoi_tao_van_don_don_hang(
            don=kq_gui["don"],
            req_row=kq_gui.get("req_row"),
            idempotent_replay=bool(kq_gui.get("idempotent_replay")),
            erp_sync=res_gui.thong_tin_them.get("erp_sync"),
        )
    if loai == "blocked":
        out_block: dict[str, Any] = {
            "ok": False,
            "http_status": 504,
            "khong_ro_ket_qua": True,
            "ma_loi": "WAYBILL_CREATION_IN_FLIGHT_OR_TIMEOUT" if kq_gui.get("la_sending") else "WAYBILL_RECONCILE_REQUIRED",
            "order_id": str(oid),
            "ma_don": ma_don,
            "don_vi": res_gui.don_vi or code_hang,
            "client_order_code": claimed_client_code,
            "trang_thai_yeu_cau": kq_gui["trang_thai_yeu_cau"],
            "thong_diep": res_gui.loi,
        }
        if not kq_gui.get("la_sending"):
            out_block["can_nguoi_xac_nhan"] = bool(res_gui.can_nguoi_xac_nhan)
        return out_block
    if loai == "don_khong_con_chot":
        raise LoiNghiepVuThuongMai(
            409,
            "ORDER_STATUS_CHANGED_DURING_WAYBILL_CREATE",
            res_gui.loi,
            chi_tiet={"ma_van_don": res_gui.ma_van_don},
        ) from kq_gui.get("exc")
    if loai in ("db_save_failed", "unknown_timeout"):
        out_indet: dict[str, Any] = {
            "ok": False,
            "http_status": 504,
            "khong_ro_ket_qua": True,
            "ma_loi": "WAYBILL_DB_SAVE_INDETERMINATE" if loai == "db_save_failed" else "WAYBILL_CREATE_INDETERMINATE",
            "order_id": str(oid),
            "ma_don": ma_don,
            "don_vi": code_hang,
            "client_order_code": claimed_client_code,
            "trang_thai_yeu_cau": "unknown_timeout",
            "thong_diep": res_gui.loi or kq_gui.get("ly_do_treo") or "",
        }
        if res_gui.ma_van_don:
            out_indet["ma_van_don"] = res_gui.ma_van_don
        return out_indet
    if loai == "not_sent":
        raise LoiNghiepVuThuongMai(
            422,
            "SHIPPING_ADDRESS_OR_CONFIG_REQUIRES_CONFIRMATION",
            res_gui.loi or "Địa chỉ hoặc cấu hình vận chuyển chưa hợp lệ.",
            chi_tiet={"don_vi": code_hang, "client_order_code": claimed_client_code},
        )
    raise LoiNghiepVuThuongMai(
        409,
        "CARRIER_WAYBILL_REJECTED",
        res_gui.loi or f"Hãng {code_hang.upper()} từ chối tạo vận đơn.",
        chi_tiet={"don_vi": code_hang, "client_order_code": claimed_client_code},
    )


async def cau_hinh_van_chuyen_hien_tai() -> dict[str, Any]:
    """Đọc trạng thái hãng vận chuyển đang kích hoạt cho form tạo đơn (không lộ bí mật)."""
    from agent import cau_hinh_dong

    await cau_hinh_dong.dong_bo(nhom="van_chuyen", nem_loi=False)
    hang_thuc = hang_van_chuyen_dang_su_dung()
    # Phải kiểm tra `hang_thuc is None` trước để đồng nhất với `phan_giai_hang_van_hanh()`:
    # nếu `.env` để mặc định `SHIPPING_PROVIDER=mock` chưa bật chế độ mock UAT hoặc chưa
    # chọn GHN/GHTK thật, form không được khóa nhập phí thủ công rồi gọi `/tinh-phi` bị 409.
    if hang_thuc is None:
        return {
            "ok": True,
            "hang": "none",
            "ten_hang": "Chưa kích hoạt hãng vận chuyển",
            "san_sang_tinh_phi": False,
            "moi_truong": "none",
        }
    if hang_thuc == "mock":
        return {
            "ok": True,
            "hang": "mock",
            "ten_hang": NHAN_HANG_VAN_CHUYEN.get("mock", "Hãng vận chuyển mô phỏng (Mock)"),
            "san_sang_tinh_phi": True,
            "moi_truong": "mock",
        }
    url_key = "GHN_API_URL" if hang_thuc == "ghn" else "GHTK_API_URL"
    url_val = (cau_hinh_dong.lay(url_key) or "").strip().lower()
    la_prod = (
        url_val == cau_hinh_dong.GHN_API_URL_PRODUCTION.lower()
        if hang_thuc == "ghn"
        else url_val == cau_hinh_dong.GHTK_API_URL_PRODUCTION.lower()
    )
    return {
        "ok": True,
        "hang": hang_thuc,
        "ten_hang": NHAN_HANG_VAN_CHUYEN.get(hang_thuc, hang_thuc.upper()),
        "san_sang_tinh_phi": True,
        "moi_truong": "production" if la_prod else "sandbox",
    }


async def tra_cuu_van_don_don_hang(
    *,
    order_id: uuid.UUID | str,
    refresh: bool = False,
    nguoi_thuc_hien: Mapping[str, Any] | None = None,
    caller_type: str = "staff",
    provider: BaseShippingProvider | None = None,
    erp_adapter: Any = None,
) -> dict[str, Any]:
    """Tra cứu thông tin vận đơn, lịch sử CSKH và làm mới hành trình từ hãng khi `refresh=True`."""
    from agent import cau_hinh_dong
    from agent.commerce.service import (
        LoiNghiepVuThuongMai,
        _ep_uuid,
        _giao_dich_pg_ngan,
        _kiem_pham_vi_don_hien_hanh,
        _kiem_quyen_nhan_vien,
        _ten_nguoi_thuc_hien,
        khang_dinh_khong_giu_pg_tx_qua_http,
    )

    if caller_type == "staff":
        _kiem_quyen_nhan_vien(
            nguoi_thuc_hien,
            ("van_chuyen.doc",),
            hanh_dong_mo_ta="tra cứu vận đơn của đơn hàng",
        )
    oid = _ep_uuid(order_id, ten_truong="order_id")
    actor_name = _ten_nguoi_thuc_hien(nguoi_thuc_hien, caller_type=caller_type)

    async with _giao_dich_pg_ngan() as conn:
        don = await _kiem_pham_vi_don_hien_hanh(
            conn, oid, caller_type=caller_type, nguoi=nguoi_thuc_hien, khoa_dong=False
        )
        req_row = await conn.fetchrow("SELECT * FROM shipping_waybill_requests WHERE order_id = $1", oid)
        ev_rows = list(
            await conn.fetch(
                """
                SELECT id, event_type, provider, ma_van_don, client_order_code,
                       carrier_status, internal_status, description, actor, occurred_at
                FROM shipping_events
                WHERE order_id = $1
                ORDER BY occurred_at DESC, created_at DESC
                LIMIT 50
                """,
                oid,
            )
        )

    ma_vd = str(don.get("ma_van_don") or (req_row or {}).get("ma_van_don") or "").strip()
    carrier_code = str(don.get("don_vi_van_chuyen") or (req_row or {}).get("provider") or "").strip().lower()
    live_tracking: dict[str, Any] | None = None

    if refresh and ma_vd and carrier_code:
        prov = provider
        if prov is None:
            try:
                await _dong_bo_cau_hinh_hang(carrier_code)
                prov = get_provider(carrier_code)
            except (cau_hinh_dong.LoiDocCauHinhCSDL, ValueError) as exc:
                raise LoiNghiepVuThuongMai(503, "CARRIER_NOT_READY_FOR_TRACKING", str(exc)) from exc

        khang_dinh_khong_giu_pg_tx_qua_http("tra_cuu_van_don_don_hang")
        tr = await prov.tra_cuu(ma_vd)
        live_tracking = {
            "ok": bool(tr.ok),
            "trang_thai_goc": tr.trang_thai_goc,
            "trang_thai_noi_bo": tr.trang_thai_noi_bo.value if tr.ok else None,
            "vi_tri_hien_tai": tr.vi_tri_hien_tai,
            "ngay_du_kien_giao": _iso_vn(tr.ngay_du_kien_giao),
            "loi": tr.loi or None,
            "lich_su": [
                {
                    "thoi_gian": _iso_vn(it.thoi_gian),
                    "trang_thai_hang": it.trang_thai_hang,
                    "trang_thai_noi_bo": it.trang_thai_noi_bo.value,
                    "dia_diem": it.dia_diem,
                    "mo_ta": it.mo_ta,
                }
                for it in tr.lich_su
            ],
        }
        if tr.ok:
            cap_nhat = await _cap_nhat_trang_thai_van_chuyen_don(
                don,
                tr.trang_thai_noi_bo,
                carrier_code=carrier_code,
                ma_van_don=ma_vd,
                trang_thai_goc=tr.trang_thai_goc,
                mo_ta=tr.vi_tri_hien_tai,
                ngay_du_kien_giao=tr.ngay_du_kien_giao,
                timeline_items=tr.lich_su,
                req_row=dict(req_row) if req_row else None,
                actor=actor_name,
                payload=live_tracking,
                nguon="tracking",
                ghi_su_kien=True,
                ghi_su_kien_neu_khong_doi=True,
            )
            updated_don = cap_nhat.get("don")
            ev_rows = cap_nhat.get("ev_rows") or ev_rows
            if updated_don is not None:
                don = updated_don
                if cap_nhat.get("changed") and str(don.get("che_do_giao_dich") or "legacy") == "b1_lean":
                    await _xu_ly_nghiep_vu_sau_cap_nhat_van_chuyen(
                        don,
                        tr.trang_thai_noi_bo,
                        carrier_code=carrier_code,
                        provider_name_hien=prov.name,
                        ma_van_don=ma_vd,
                        trang_thai_goc=tr.trang_thai_goc,
                        mo_ta=tr.vi_tri_hien_tai,
                        payload=live_tracking,
                        actor=actor_name,
                        erp_adapter=erp_adapter,
                    )
                    don_refresh = await db.fetchrow("SELECT * FROM orders WHERE id = $1", oid)
                    if don_refresh is not None:
                        don = dict(don_refresh)
                if don.get("erp_ma_don") and don.get("erp_van_chuyen_trang_thai") == "pending":
                    res_sync = CreateWaybillResult(
                        ok=True,
                        ma_van_don=ma_vd,
                        don_vi=carrier_code,
                        trang_thai_noi_bo=tr.trang_thai_noi_bo,
                        client_order_code=str((req_row or {}).get("client_order_code") or don["ma_don"]),
                    )
                    await _dong_bo_erp_sau_luu(don, res_sync, erp_adapter=erp_adapter, _da_dong_bo=(provider is None))

        await db.log_event(
            "shipping.b1_lean_tracking_checked",
            ref_id=oid,
            actor=actor_name,
            ma_don=don["ma_don"],
            ma_van_don=ma_vd,
            carrier=carrier_code,
            ok=tr.ok,
            st_noi_bo=tr.trang_thai_noi_bo.value if tr.ok else None,
        )

    from agent.commerce.thanh_toan import tom_tat_tai_chinh_va_cod_don

    cod_summary = tom_tat_tai_chinh_va_cod_don(dict(don))
    phi_ship_don = int(don.get("phi_van_chuyen") or 0)
    giam_phi_ship = int(don.get("shipping_fee_discount_vnd") or 0)
    req_status = str((req_row or {}).get("trang_thai") or "")

    return {
        "ok": True,
        "order_id": str(don["id"]),
        "ma_don": str(don["ma_don"]),
        "erp_ma_don": don.get("erp_ma_don"),
        "ma_van_don": ma_vd or None,
        "don_vi_van_chuyen": carrier_code or None,
        "ten_hang": NHAN_HANG_VAN_CHUYEN.get(carrier_code, carrier_code.upper()) if carrier_code else "",
        "trang_thai_giao_hang": don.get("trang_thai_giao_hang"),
        "trang_thai_van_chuyen": str(don.get("trang_thai_van_chuyen") or "chua_tao_van_don"),
        "van_don_da_lay_hang": bool(don.get("van_don_da_lay_hang")),
        "ngay_du_kien_giao": _iso_vn(don.get("ngay_du_kien_giao") or (req_row or {}).get("ngay_du_kien_giao")),
        "cap_nhat_van_chuyen_luc": _iso_vn(don.get("cap_nhat_van_chuyen_luc")),
        "phi_van_chuyen_don_vnd": phi_ship_don,
        "giam_phi_van_chuyen_vnd": giam_phi_ship,
        "phi_van_chuyen_thuc_thu_vnd": max(0, phi_ship_don - giam_phi_ship),
        "khoi_luong_gram": int((req_row or {}).get("khoi_luong_gram") or 0),
        "thu_ho_cod_vnd": tien_thu_ho(dict(don)),
        "receiver_info": {
            "receiver_name": str(don.get("khach_ten") or ""),
            "receiver_phone": str(don.get("khach_sdt") or ""),
            "shipping_address": str(don.get("khach_dia_chi") or ""),
            "shipping_note": don.get("ghi_chu"),
        },
        "handoff": {
            "evidence_ref": don.get("handoff_evidence_ref"),
            "verified_by": don.get("handoff_verified_by"),
            "verified_at": _iso_vn(don.get("handoff_verified_at")),
            "erp_delivery_note": don.get("erp_delivery_note"),
        },
        "cod": {
            "cod_yeu_cau_thu_ho_vnd": cod_summary["cod_yeu_cau_thu_ho_vnd"],
            "cod_hang_bao_da_thu_vnd": (
                int(don["cod_hang_bao_da_thu_vnd"])
                if don.get("cod_hang_bao_da_thu_vnd") is not None
                else None
            ),
            "actual_received_vnd": cod_summary["actual_received_vnd"],
            "trang_thai_doi_soat_cod": cod_summary["trang_thai_doi_soat_cod"],
            "trang_thai_thanh_toan": cod_summary["trang_thai_thanh_toan"],
            "payable_total_vnd": cod_summary["payable_total_vnd"],
        },
        "can_reconcile": req_status in {"unknown_timeout", "reconciling", "manual_required"},
        "erp_van_chuyen_trang_thai": don.get("erp_van_chuyen_trang_thai"),
        "waybill_request": doi_soat._chuan_hoa_trang_thai_row(dict(req_row) if req_row else None),
        "tracking_timeline": list(don["lich_su_giao_hang"]) if isinstance(don.get("lich_su_giao_hang"), list) else [],
        "events": [
            {
                "id": str(r["id"]),
                "event_type": r["event_type"],
                "provider": r["provider"],
                "ma_van_don": r["ma_van_don"],
                "client_order_code": r["client_order_code"],
                "carrier_status": r["carrier_status"],
                "internal_status": r["internal_status"],
                "description": r["description"],
                "actor": r["actor"],
                "occurred_at": _iso_vn(r["occurred_at"]),
            }
            for r in ev_rows
        ],
        "live_tracking": live_tracking,
    }


async def goi_hang_huy_van_don_truoc_huy_don(
    *,
    order_id: uuid.UUID,
    ma_don: str,
    ma_van_don: str,
    provider_code: str,
    was_cancel_pending: bool,
    trang_thai_truoc_huy: str,
    waybill_request_id: uuid.UUID | None,
    ly_do_huy: str,
    actor_name: str,
    claim_token: str,
    shipping_provider: BaseShippingProvider | None = None,
) -> dict[str, Any]:
    """Thực thi hủy vận đơn phía hãng bên ngoài PG TX và ghi kết quả bền vững trước khi hủy ERPNext (D-1)."""
    from agent import cau_hinh_dong
    from agent.commerce.service import LoiNghiepVuThuongMai, khang_dinh_khong_giu_pg_tx_qua_http

    khang_dinh_khong_giu_pg_tx_qua_http("goi_hang_huy_van_don_truoc_huy_don")

    prov = shipping_provider
    if prov is None:
        try:
            await _dong_bo_cau_hinh_hang(provider_code)
            prov = get_provider(provider_code)
        except (cau_hinh_dong.LoiDocCauHinhCSDL, ValueError) as exc:
            msg = str(exc)
            await doi_soat.cap_nhat_ket_qua_huy_van_don(
                order_id=order_id,
                ma_don=ma_don,
                ma_van_don=ma_van_don,
                provider_code=provider_code,
                waybill_request_id=waybill_request_id,
                che_do="nha_khoa_loi",
                mo_ta=msg,
                actor=actor_name,
                claim_token=claim_token,
            )
            raise LoiNghiepVuThuongMai(
                503,
                "WAYBILL_CARRIER_UNAVAILABLE_ON_CANCEL",
                f"Không thể kết nối cấu hình hãng {provider_code.upper()} để hủy vận đơn {ma_van_don}: {msg}",
            ) from exc

    if was_cancel_pending:
        tr = await prov.tra_cuu(ma_van_don)
        if tr.ok and tr.trang_thai_noi_bo in TRANG_THAI_DA_LAY_HANG:
            await doi_soat.cap_nhat_ket_qua_huy_van_don(
                order_id=order_id,
                ma_don=ma_don,
                ma_van_don=ma_van_don,
                provider_code=provider_code,
                waybill_request_id=waybill_request_id,
                che_do="da_lay_hang",
                mo_ta=f"Hãng báo kiện hàng đã lấy/đang giao ({tr.trang_thai_noi_bo.value}).",
                actor=actor_name,
                trang_thai_giao_hang=tr.trang_thai_noi_bo.value,
                trang_thai_van_chuyen=doi_soat._VAN_CHUYEN_THEO_NOI_BO.get(tr.trang_thai_noi_bo, "dang_giao"),
            )
            raise LoiNghiepVuThuongMai(
                409,
                "ALREADY_HANDED_OFF",
                f"Vận đơn {ma_van_don} đã được hãng lấy hàng ({tr.trang_thai_noi_bo.value}), không thể hủy đơn trước bàn giao.",
            )
        if tr.ok and tr.trang_thai_noi_bo == InternalShippingStatus.CANCELLED:
            return {
                "cancelled": True,
                "du_lieu_goc": {"reconciled_from_tracking": True, "trang_thai_goc": tr.trang_thai_goc},
            }

    cancel_res = await prov.huy_van_don_chi_tiet(ma_van_don)
    if cancel_res.trang_thai == "cancelled":
        return {"cancelled": True, "du_lieu_goc": cancel_res.du_lieu_goc}

    if cancel_res.trang_thai == "rejected":
        await doi_soat.cap_nhat_ket_qua_huy_van_don(
            order_id=order_id,
            ma_don=ma_don,
            ma_van_don=ma_van_don,
            provider_code=provider_code,
            waybill_request_id=waybill_request_id,
            che_do="tu_choi",
            mo_ta=cancel_res.loi or "Hãng từ chối hủy vận đơn.",
            actor=actor_name,
            claim_token=claim_token,
            trang_thai_truoc_huy=trang_thai_truoc_huy,
            payload=cancel_res.du_lieu_goc or {},
        )
        raise LoiNghiepVuThuongMai(
            409,
            "WAYBILL_CANCEL_FAILED",
            f"Hãng vận chuyển từ chối hủy vận đơn {ma_van_don}: {cancel_res.loi}",
            chi_tiet={"ma_van_don": ma_van_don, "provider": provider_code},
        )

    await doi_soat.cap_nhat_ket_qua_huy_van_don(
        order_id=order_id,
        ma_don=ma_don,
        ma_van_don=ma_van_don,
        provider_code=provider_code,
        waybill_request_id=waybill_request_id,
        che_do="khong_ro",
        mo_ta=cancel_res.loi or "Chưa rõ kết quả hủy vận đơn từ hãng.",
        actor=actor_name,
        claim_token=claim_token,
        payload=cancel_res.du_lieu_goc or {},
    )
    raise LoiNghiepVuThuongMai(
        504,
        "WAYBILL_CANCEL_INDETERMINATE",
        f"Chưa xác định được kết quả hủy vận đơn {ma_van_don} ({cancel_res.loi}); chưa hủy đơn hàng.",
        chi_tiet={
            "ma_van_don": ma_van_don,
            "provider": provider_code,
            "trang_thai_van_chuyen": "cho_doi_soat_van_don",
        },
    )


def kiem_bi_mat_webhook(headers: dict[str, Any], query_token: str = "") -> tuple[bool, str]:
    """
    Cổng duy nhất canh webhook vận chuyển. Trả (cho qua, lý do từ chối).

    VÌ SAO BÍ MẬT NẰM TRONG URL, KHÔNG PHẢI CHỮ KÝ HMAC
    ----------------------------------------------------
    GHN KHÔNG ký webhook — tài liệu của họ chỉ có ô "điền URL callback".
    Không có gì để mà kiểm chữ ký. Cách bảo vệ đúng với thực tế đó là đặt
    một bí mật dài trong chính URL, và chỉ khai URL ấy cho hãng.

    VÌ SAO CHƯA CẤU HÌNH THÌ TỪ CHỐI, KHÔNG PHẢI CHO QUA
    -----------------------------------------------------
    Bản trước viết `if secret:` rồi `if sig:` — hai lớp bỏ qua chồng nhau.
    Chưa đặt bí mật thì không kiểm gì; đặt rồi mà kẻ gọi không gửi header thì
    cũng không kiểm gì. Tức là `POST /webhook/shipping` mở toang cho mọi
    người trên Internet.

    Ai biết mã đơn đều có thể đánh dấu đơn "đã giao", hoặc "hoàn về" — mà
    hoàn về sẽ CỘNG HÀNG LẠI VÀO KHO dù hàng chưa quay lại, và GỬI TIN cho
    khách. Kho sai số, khách nhận tin sai, không dấu vết.

    Repo này đã giải đúng bài đó ở `agent/api/native_webhooks.py`: danh sách
    token rỗng thì TỪ CHỐI, không phải chấp nhận tất cả. Cùng nguyên tắc.
    """
    from agent import cau_hinh_dong

    bi_mat = (cau_hinh_dong.lay("SHIPPING_WEBHOOK_SECRET") or settings.shipping_webhook_secret or "").strip()
    if not bi_mat:
        return False, (
            "SHIPPING_WEBHOOK_SECRET chưa cấu hình. Từ chối mọi webhook vận "
            "chuyển cho tới khi đặt bí mật — sinh bằng: "
            "python -m scripts.sinh_token SHIPPING_WEBHOOK_SECRET"
        )

    gui_len = str(
        query_token
        or headers.get("x-shipping-token")
        or headers.get("X-Shipping-Token")
        or ""
    ).strip()
    if not gui_len:
        return False, "Webhook không kèm bí mật"

    # compare_digest: so sánh thường thoát sớm ở byte đầu khác nhau, đủ để
    # dò từng ký tự bằng cách đo thời gian.
    if not hmac.compare_digest(gui_len, bi_mat):
        return False, "Bí mật webhook không đúng"
    return True, ""


async def xu_ly_webhook_van_chuyen(
    provider_name: str,
    payload: dict[str, Any],
    headers: dict[str, Any],
    query_token: str = "",
    *,
    erp_adapter: Any = None,
) -> dict[str, Any]:
    """
    Xử lý Webhook từ hãng vận chuyển gửi sang:
      1. Xác thực bí mật webhook và parse sự kiện từ adapter hãng.
      2. Lọc mã chỉ thông tin và mã lạ (giữ nguyên trạng thái đơn).
      3. Cập nhật trạng thái + lịch sử chống trùng/sai thứ tự; với đơn thương mại
         nối xuất kho bàn giao (`ban_giao_xuat_kho`), COD, công việc và Outbox VC-30.
    """
    from agent import cau_hinh_dong

    await cau_hinh_dong.dong_bo(khoa=("SHIPPING_WEBHOOK_SECRET",), nem_loi=False)
    cho_qua, ly_do_chan = kiem_bi_mat_webhook(headers, query_token)
    if not cho_qua:
        await db.log_event(
            "shipping.webhook_tu_choi", carrier=provider_name, ly_do=ly_do_chan,
        )
        return {"ok": False, "error": ly_do_chan, "http_status": 401}

    try:
        provider = get_provider(provider_name)
    except ValueError as exc:
        return {"ok": False, "error": str(exc), "http_status": 400}
    event: WebhookEventResult = provider.parse_webhook(payload, headers)

    if not event.hop_le:
        await db.log_event("shipping.webhook_invalid", carrier=provider_name, loi=event.loi)
        return {"ok": False, "error": event.loi}

    # Tìm đơn hàng tương ứng theo ma_van_don hoặc ma_don
    order = None
    if event.ma_van_don:
        order = await db.fetchrow("SELECT * FROM orders WHERE ma_van_don = $1", event.ma_van_don)
    if not order and event.ma_don:
        order = await db.fetchrow("SELECT * FROM orders WHERE ma_don = $1", event.ma_don)

    if not order:
        await db.log_event(
            "shipping.webhook_orphan",
            carrier=provider_name,
            ma_van_don=event.ma_van_don,
            ma_don=event.ma_don,
        )
        return {"ok": True, "note": "Không tìm thấy đơn hàng trong hệ thống"}

    st_noi_bo = event.trang_thai_noi_bo

    # Mã hãng NHẬN RA nhưng không phải trạng thái chính thức (GHTK: shipper
    # tự báo "đã giao", đối soát công nợ). Ghi lại để tra cứu, KHÔNG đổi đơn,
    # không nhắn khách, không đụng kho — và không gọi người như mã lạ, vì
    # người chẳng có gì để làm. Đọc "shipper báo đã giao" thành đã giao là
    # nhắn cảm ơn khách trước khi hàng tới.
    if event.chi_thong_tin:
        await db.log_event(
            "shipping.thong_tin", carrier=provider_name,
            ma_don=str(order.get("ma_don") or ""), ma_van_don=event.ma_van_don,
            trang_thai_goc=event.trang_thai_goc, mo_ta=event.mo_ta[:200],
        )
        return {"ok": True, "chi_thong_tin": True}

    # Mã hãng không nhận ra: chỉ tạo công việc nếu đơn đang giao thực sự cần nghiệp vụ theo dõi;
    # nếu là lỗi kỹ thuật/đơn đã kết thúc (da_giao/da_huy, thiếu mã vận đơn, hoặc mã trạng thái rỗng)
    # thì chỉ ghi event + cảnh báo kỹ thuật, KHÔNG tạo cong_viec.
    if st_noi_bo is None:
        st_don = str(order.get("trang_thai") or order.get("status") or "").strip().lower()
        co_van_don = bool(str(event.ma_van_don or order.get("ma_van_don") or "").strip())
        co_ma_trang_thai = bool((event.trang_thai_goc or "").strip())
        la_loi_ky_thuat_hoac_ket_thuc = (
            st_don in ("da_giao", "da_huy")
            or not co_van_don
            or not co_ma_trang_thai
        )
        await db.log_event(
            "shipping.trang_thai_la", carrier=provider_name,
            ma_don=str(order.get("ma_don") or ""),
            ma_van_don=event.ma_van_don,
            trang_thai_goc=event.trang_thai_goc,
            chi_canh_bao_ky_thuat=la_loi_ky_thuat_hoac_ket_thuc,
        )
        if la_loi_ky_thuat_hoac_ket_thuc:
            from agent import canh_gac

            await canh_gac.bao_dong(
                tieu_de=f"Webhook {provider_name} gửi mã trạng thái lạ",
                muc_do="canh_bao",
                chi_tiet=(
                    f"Đơn {order.get('ma_don')} (trạng thái={st_don or '?'}, "
                    f"vận đơn={event.ma_van_don or order.get('ma_van_don') or 'chưa có'}) "
                    f"nhận mã lạ '{event.trang_thai_goc or 'rỗng'}' — chỉ ghi nhận kỹ thuật, "
                    "không tạo công việc."
                ),
            )
            return {
                "ok": True,
                "can_nguoi_xem": False,
                "note": (
                    f"Ghi nhận sự kiện kỹ thuật từ {provider_name} "
                    "(không tạo công việc vì đơn đã kết thúc hoặc thiếu thông tin vận đơn)."
                ),
            }
        await cong_viec.tao_tu_van_chuyen(
            str(order.get("ma_don") or ""),
            tieu_de=f"Kiểm vận đơn {event.ma_van_don or order.get('ma_don')}: "
                    f"{provider_name} báo mã lạ",
            mo_ta=(f"Hãng {provider_name} gửi mã trạng thái "
                   f"'{event.trang_thai_goc}' mà hệ thống không nhận ra. Trạng "
                   "thái đơn GIỮ NGUYÊN, khách chưa được báo gì. Tra mã vận đơn "
                   f"trên trang hãng để biết kiện đang ở đâu. {event.mo_ta or ''}").strip()[:1000],
            khoa=f"van_chuyen:la:{event.ma_van_don or order.get('ma_don')}:{event.trang_thai_goc}",
            conversation_id=order.get("conversation_id"), uu_tien="thuong",
        )
        return {
            "ok": True,
            "can_nguoi_xem": True,
            "note": (
                f"Không nhận ra mã trạng thái '{event.trang_thai_goc}' của "
                f"{provider_name}. Giữ nguyên trạng thái đơn, cần người kiểm."
            ),
        }

    ma_don = str(order["ma_don"])
    ma_van_don = str(order.get("ma_van_don") or event.ma_van_don or "").strip()
    event_time = event.thoi_gian or datetime.now(timezone.utc)

    # Đơn thương mại: dùng chung lõi cập nhật trạng thái + tích hợp bàn giao xuất kho, COD, Outbox VC-30.
    if str(order.get("che_do_giao_dich") or "legacy") == "b1_lean":
        ma_vd_tren_don = str(order.get("ma_van_don") or "").strip()
        ma_vd_su_kien = str(event.ma_van_don or "").strip()
        if ma_vd_tren_don and ma_vd_su_kien and ma_vd_tren_don != ma_vd_su_kien:
            await db.log_event(
                "shipping.webhook_ignored",
                ref_id=order["id"],
                ma_don=ma_don,
                ma_van_don=ma_vd_su_kien,
                ly_do="waybill_mismatch",
            )
            return {
                "ok": True,
                "ignored": True,
                "ly_do": "waybill_mismatch",
                "note": "Mã vận đơn trong webhook không khớp vận đơn gắn trên đơn hàng",
            }
        actor_wh = f"webhook:{provider_name}"
        da_huy_don = str(order.get("trang_thai") or "") == "da_huy" or str(order.get("trang_thai_thuong_mai") or "") == "da_huy"
        if da_huy_don and st_noi_bo == InternalShippingStatus.DELIVERED:
            kq_anom = await _xu_ly_nghiep_vu_sau_cap_nhat_van_chuyen(
                order,
                st_noi_bo,
                carrier_code=provider_name,
                provider_name_hien=provider.name,
                ma_van_don=ma_van_don,
                trang_thai_goc=event.trang_thai_goc,
                mo_ta=event.mo_ta,
                payload=event.du_lieu_goc,
                actor=actor_wh,
                erp_adapter=erp_adapter,
            )
            return {
                "ok": True,
                "can_nguoi_xem": True,
                "ma_don": ma_don,
                "ma_van_don": ma_van_don,
                "note": "Đơn đã huỷ mà hãng báo đã giao — giữ trạng thái, đã sinh việc.",
                **kq_anom,
            }

        cap_nhat = await _cap_nhat_trang_thai_van_chuyen_don(
            order,
            st_noi_bo,
            carrier_code=provider_name,
            ma_van_don=ma_van_don,
            trang_thai_goc=event.trang_thai_goc,
            mo_ta=event.mo_ta,
            event_time=event_time,
            actor=actor_wh,
            payload=event.du_lieu_goc,
            nguon="webhook",
            kiem_thu_tu_thoi_gian=True,
            ghi_su_kien=True,
        )
        if not cap_nhat["changed"]:
            don_hien = cap_nhat.get("don") or order
            # Trường hợp đơn đã chuyển `delivered` trước đó (chưa có xác nhận COD) và hãng gửi tiếp
            # webhook xác nhận đối soát/chuyển tiền COD (VD: GHN kèm CODTransferDate, GHTK status_id=6).
            if (
                cap_nhat["reason"] == "duplicate"
                and st_noi_bo == InternalShippingStatus.DELIVERED
                and not da_huy_don
                and don_hien.get("cod_hang_bao_da_thu_vnd") is None
                and _trich_so_tien_cod_xac_nhan_tu_hang(
                    event.du_lieu_goc,
                    carrier_code=provider_name,
                    trang_thai_goc=event.trang_thai_goc,
                )
                is not None
            ):
                cod_res = await _xu_ly_cod_sau_giao_thanh_cong(
                    don_hien,
                    carrier_code=provider_name,
                    ma_van_don=ma_van_don,
                    trang_thai_goc=event.trang_thai_goc,
                    payload=event.du_lieu_goc,
                    actor=actor_wh,
                )
                await doi_soat.ghi_su_kien_van_chuyen(
                    db.pool(),
                    order_id=don_hien["id"],
                    ma_don=ma_don,
                    provider=provider_name,
                    event_type="tracking_checked",
                    ma_van_don=ma_van_don or None,
                    client_order_code=ma_don,
                    carrier_status=event.trang_thai_goc or st_noi_bo.value,
                    internal_status=st_noi_bo.value,
                    description=(event.mo_ta or "Hãng xác nhận đối soát COD")[:500],
                    actor=actor_wh,
                    payload=dict(event.du_lieu_goc or {}),
                    occurred_at=event_time,
                )
                return {
                    "ok": True,
                    "ignored": False,
                    "ly_do": "cod_confirmation_recorded",
                    "ma_don": ma_don,
                    "ma_van_don": ma_van_don,
                    "trang_thai_noi_bo": st_noi_bo.value,
                    "trang_thai_van_chuyen": don_hien.get("trang_thai_van_chuyen"),
                    "cod": cod_res,
                }
            # Trường hợp trạng thái đã cập nhật trước đó nhưng xuất kho chưa từng được phát lệnh (chưa có DN).
            if (
                cap_nhat["reason"] == "duplicate"
                and st_noi_bo in TRANG_THAI_DA_LAY_HANG
                and not da_huy_don
                and str(don_hien.get("trang_thai_giu_hang") or "") == "da_giu_du"
                and not don_hien.get("erp_delivery_note")
            ):
                handoff_retry = await _kich_hoat_ban_giao_neu_can(
                    don_hien,
                    carrier_code=provider_name,
                    ma_van_don=ma_van_don,
                    erp_adapter=erp_adapter,
                    actor=actor_wh,
                )
                return {
                    "ok": True,
                    "ignored": True,
                    "ly_do": "duplicate_status_handoff_checked",
                    "ma_don": ma_don,
                    "ma_van_don": ma_van_don,
                    "handoff": handoff_retry,
                }
            await db.log_event(
                "shipping.webhook_ignored",
                ref_id=order["id"],
                ma_don=ma_don,
                ma_van_don=ma_van_don,
                ly_do=cap_nhat["reason"] or "duplicate_or_stale",
                event_time=event_time.isoformat(),
            )
            return {
                "ok": True,
                "ignored": True,
                "ly_do": cap_nhat["reason"],
                "note": "Webhook trùng, cũ hoặc chuyển trạng thái không hợp lệ",
            }

        don_sau = cap_nhat["don"]
        await db.log_event(
            "shipping.status_changed",
            ref_id=order["id"],
            ma_don=ma_don,
            ma_van_don=ma_van_don,
            st_goc=event.trang_thai_goc,
            st_noi_bo=st_noi_bo.value,
        )
        kq_nv = await _xu_ly_nghiep_vu_sau_cap_nhat_van_chuyen(
            don_sau,
            st_noi_bo,
            carrier_code=provider_name,
            provider_name_hien=provider.name,
            ma_van_don=ma_van_don,
            trang_thai_goc=event.trang_thai_goc,
            mo_ta=event.mo_ta,
            payload=event.du_lieu_goc,
            actor=actor_wh,
            erp_adapter=erp_adapter,
        )
        return {
            "ok": True,
            "ma_don": ma_don,
            "ma_van_don": ma_van_don,
            "trang_thai_noi_bo": st_noi_bo.value,
            "trang_thai_van_chuyen": don_sau.get("trang_thai_van_chuyen"),
            **kq_nv,
        }

    da_lay_hang = st_noi_bo in TRANG_THAI_DA_LAY_HANG

    # Chỉ sự kiện mới hơn mới được đổi trạng thái. UPDATE nguyên tử cũng là
    # chốt chống webhook lặp: không có dòng RETURNING thì không chạy các tác
    # dụng phụ (nhắn khách, hoàn kho, tạo công việc) lần nữa.
    updated = await db.fetchrow(
        """
        UPDATE orders
        SET trang_thai_giao_hang = $1,
            van_don_da_lay_hang = CASE
                WHEN van_don_da_lay_hang IS TRUE OR $8 THEN TRUE
                ELSE van_don_da_lay_hang END,
            ma_van_don = COALESCE(ma_van_don, $4),
            don_vi_van_chuyen = COALESCE(don_vi_van_chuyen, $7),
            cap_nhat_van_chuyen_luc = $3,
            lich_su_giao_hang = COALESCE(lich_su_giao_hang, '[]'::jsonb)
                || jsonb_build_array(jsonb_build_object(
                    'time', $3, 'status', $5::text, 'description', $6::text,
                    'carrier', $7::text)),
            erp_van_chuyen_trang_thai = CASE
                WHEN erp_ma_don IS NOT NULL
                 AND erp_van_chuyen_trang_thai <> 'skipped_cancelled'
                    THEN 'pending'
                ELSE erp_van_chuyen_trang_thai END,
            erp_van_chuyen_thu_lai_luc = CASE
                WHEN erp_ma_don IS NOT NULL
                 AND erp_van_chuyen_trang_thai <> 'skipped_cancelled'
                    THEN now()
                ELSE erp_van_chuyen_thu_lai_luc END,
            erp_van_chuyen_loi = CASE
                WHEN erp_ma_don IS NOT NULL
                 AND erp_van_chuyen_trang_thai <> 'skipped_cancelled'
                    THEN NULL
                ELSE erp_van_chuyen_loi END,
            updated_at = now()
        WHERE id = $2
          AND $3 >= COALESCE(cap_nhat_van_chuyen_luc, '-infinity'::timestamptz)
          AND (trang_thai_giao_hang IS DISTINCT FROM $1
               OR ma_van_don IS NULL)
        RETURNING *
        """,
        st_noi_bo.value,
        order["id"],
        event_time,
        event.ma_van_don or None,
        event.trang_thai_goc,
        event.mo_ta[:300],
        provider_name,
        da_lay_hang,
    )
    if updated is None:
        await db.log_event(
            "shipping.webhook_ignored", ref_id=order["id"],
            ma_don=ma_don, ma_van_don=ma_van_don,
            ly_do="duplicate_or_stale", event_time=event_time.isoformat(),
        )
        return {"ok": True, "ignored": True, "note": "Webhook trùng hoặc cũ"}
    order = updated

    if ma_van_don:
        await db.execute(
            """
            UPDATE shipping_waybill_requests
            SET trang_thai = 'reconciled',
                ma_van_don = COALESCE(NULLIF(TRIM(ma_van_don), ''), $2),
                khoa_luc = NULL,
                khoa_boi = NULL,
                doi_soat_tiep_luc = NULL,
                ly_do_chan = NULL,
                xac_nhan_luc = COALESCE(xac_nhan_luc, now()),
                xac_nhan_boi = COALESCE(xac_nhan_boi, 'webhook'),
                updated_at = now()
            WHERE order_id = $1
              AND trang_thai IN ('not_sent', 'sending', 'unknown_timeout', 'reconciling', 'manual_required')
            """,
            order["id"],
            ma_van_don,
        )

    await db.log_event(
        "shipping.status_changed",
        ma_don=ma_don,
        ma_van_don=ma_van_don,
        st_goc=event.trang_thai_goc,
        st_noi_bo=st_noi_bo.value,
    )

    # Xử lý theo từng trạng thái cốt lõi:
    # 1. ĐÃ GIAO (DELIVERED): Đóng đơn hàng thành công & Nhắn tin cảm ơn khách
    if st_noi_bo == InternalShippingStatus.DELIVERED:
        # Đơn ĐÃ HUỶ bên này (hàng đã cộng lại vào kho) mà hãng báo đã giao:
        # KHÔNG đổi sang `da_giao`. Bản trước đổi — kho vẫn đếm món đang ở
        # nhà khách, và đơn huỷ "sống lại" không ai biết. Hàng thật đã đi:
        # người phải quyết thu tiền hay thu hồi, và trừ lại kho.
        if order.get("trang_thai") == "da_huy":
            await db.log_event(
                "shipping.giao_don_da_huy", ma_don=ma_don, ma_van_don=ma_van_don,
                carrier=provider_name,
            )
            await cong_viec.tao_tu_don_hang(
                ma_don,
                tieu_de=f"Hãng báo ĐÃ GIAO đơn đã huỷ {ma_don}",
                mo_ta=(f"Đơn {ma_don} đã huỷ (hàng đã cộng lại kho), nhưng "
                       f"{provider_name} báo đã giao vận đơn {ma_van_don}. Liên hệ "
                       "khách để thu tiền hoặc thu hồi hàng, rồi kiểm kê lại kho "
                       "(Kho → Kiểm kê) — hệ thống KHÔNG tự trừ kho."),
                khoa=f"don_hang:giao_don_da_huy:{ma_van_don or ma_don}",
                conversation_id=order.get("conversation_id"),
            )
            return {
                "ok": True,
                "can_nguoi_xem": True,
                "ma_don": ma_don,
                "note": "Đơn đã huỷ mà hãng báo đã giao — giữ trạng thái, đã sinh việc.",
            }
        await db.execute(
            "UPDATE orders SET trang_thai = 'da_giao', updated_at = now() "
            "WHERE id = $1 AND trang_thai <> 'da_huy'",
            order["id"],
        )
        # Khoá gắn theo MÃ VẬN ĐƠN và trạng thái: GHN phát lại webhook là
        # chuyện thường, và lần phát thứ hai không được sinh tin thứ hai.
        await _bao_khach(
            order.get("conversation_id"),
            f"Dạ đơn {ma_don} đã giao thành công tới mình rồi ạ. "
            "Cảm ơn mình đã tin tưởng shop nha. Sản phẩm có gì cần hỗ trợ "
            "mình cứ nhắn em ạ.",
            f"vandon-dagiao:{ma_van_don}",
        )

    # 2. ĐÃ HOÀN HÀNG VỀ KHO (RETURNED):
    # Theo nghiệp vụ BUG-17-04: webhook `returned` chỉ xác nhận hãng đã hoàn
    # kiện về shop, KHÔNG tự động cộng tồn kho (mỹ phẩm cần kiểm tra số lượng,
    # tình trạng và nguyên seal trước khi nhập lại qua Kho → Nhập).
    elif st_noi_bo == InternalShippingStatus.RETURNED:
        await db.execute(
            "UPDATE orders SET trang_thai = 'da_huy', updated_at = now() "
            "WHERE id = $1 AND trang_thai NOT IN ('da_huy', 'da_giao')",
            order["id"],
        )
        await db.log_event(
            "shipping.returned_cho_kiem_hang",
            ref_id=order["id"],
            ma_don=ma_don,
            ma_van_don=ma_van_don,
            carrier=provider_name,
        )
        nhac_erp = (
            f" Đồng thời kiểm tra/xử lý chứng từ ERPNext ({order['erp_ma_don']})."
            if order.get("erp_ma_don")
            else ""
        )
        await cong_viec.tao_tu_don_hang(
            ma_don,
            tieu_de=f"Kiểm tra hàng hoàn đơn {ma_don}",
            mo_ta=(
                f"Hãng {provider_name.upper()} xác nhận đã hoàn vận đơn "
                f"{ma_van_don} về kho. Kiểm tra số lượng và tình trạng/nguyên "
                "seal sản phẩm trước khi nhập lại kho (Kho → Nhập). Hệ thống "
                f"KHÔNG tự động cộng tồn kho.{nhac_erp}"
            )[:1000],
            khoa=f"don_hang:kiem_hang_hoan:{ma_don}",
            conversation_id=order.get("conversation_id"),
            uu_tien="cao",
        )

    # 3. ĐANG HOÀN HÀNG (RETURNING): Hàng đang quay về, chưa về kệ -> không đụng kho
    elif st_noi_bo == InternalShippingStatus.RETURNING:
        await db.log_event(
            "shipping.returning",
            ref_id=order["id"],
            ma_don=ma_don,
            ma_van_don=ma_van_don,
            carrier=provider_name,
            st_goc=event.trang_thai_goc,
        )

    # 4. ĐÃ HUỶ VẬN ĐƠN TRÊN HÃNG (CANCELLED):
    # - Chỉ tự động cộng tồn kho khi `van_don_da_lay_hang IS FALSE` (bằng chứng
    #   rõ ràng shipper chưa từng lấy hàng rời kho).
    # - Đơn cũ (`van_don_da_lay_hang IS NULL`) hoặc đã qua bước lấy hàng (`TRUE`):
    #   KHÔNG tự động hoàn tồn -> sinh việc kiểm tra kho thực tế.
    elif st_noi_bo == InternalShippingStatus.CANCELLED:
        await db.execute(
            "UPDATE orders SET trang_thai = 'da_huy', updated_at = now() "
            "WHERE id = $1 AND trang_thai NOT IN ('da_huy', 'da_giao')",
            order["id"],
        )
        if order.get("van_don_da_lay_hang") is False and not kho.la_che_do_single_sor_erpnext():
            so_mon_hoan = await kho.tra_hang(ma_don, ly_do="huy_don")
            await db.log_event(
                "shipping.cancelled_restocked",
                ref_id=order["id"],
                ma_don=ma_don,
                ma_van_don=ma_van_don,
                carrier=provider_name,
                so_san_pham=so_mon_hoan,
            )
        else:
            await db.log_event(
                "shipping.cancelled_cho_kiem_kho",
                ref_id=order["id"],
                ma_don=ma_don,
                ma_van_don=ma_van_don,
                carrier=provider_name,
                da_lay_hang=order.get("van_don_da_lay_hang"),
            )
            await cong_viec.tao_tu_don_hang(
                ma_don,
                tieu_de=f"Kiểm tra tồn kho đơn {ma_don} (vận đơn đã huỷ)",
                mo_ta=(
                    f"Hãng {provider_name.upper()} báo vận đơn {ma_van_don} đã huỷ, "
                    "nhưng hệ thống không đủ bằng chứng hàng chưa rời kho (đơn cũ "
                    "hoặc đã ghi nhận bước lấy hàng). Kiểm tra hàng thực tế tại kho "
                    "trước khi nhập lại kho thủ công (Kho → Nhập)."
                )[:1000],
                khoa=f"don_hang:kiem_kho_huy_vd:{ma_don}",
                conversation_id=order.get("conversation_id"),
                uu_tien="cao",
            )
        if order.get("erp_ma_don"):
            await cong_viec.tao_tu_don_hang(
                ma_don,
                tieu_de=f"Huỷ Sales Order {order['erp_ma_don']} trên ERPNext cho đơn {ma_don}",
                mo_ta=(
                    f"Vận đơn {ma_van_don} của đơn {ma_don} đã huỷ trên "
                    f"{provider_name.upper()} và đơn nội bộ đã chuyển sang đã huỷ. "
                    f"Kiểm tra và huỷ chứng từ {order['erp_ma_don']} trên ERPNext."
                )[:1000],
                khoa=f"don_hang:erp_huy_tay:{ma_don}",
                conversation_id=order.get("conversation_id"),
                uu_tien="cao",
            )

    # 5. GIAO THẤT BẠI (DELIVERY_FAILED): Báo động cho nhân viên
    elif st_noi_bo == InternalShippingStatus.DELIVERY_FAILED:
        await db.log_event(
            "shipping.delivery_alert",
            ma_don=ma_don,
            ma_van_don=ma_van_don,
            ly_do=event.mo_ta or "Giao hàng không thành công",
        )
        # "Báo động" chỉ là nhật ký thì không ai báo cả. Giao hỏng cần một
        # người gọi khách hẹn giao lại TRƯỚC khi hãng thử lần cuối rồi hoàn
        # hàng — shop chịu phí hoàn (rà soát 29.10.2026).
        await cong_viec.tao_tu_van_chuyen(
            ma_don,
            tieu_de=f"Gọi khách hẹn giao lại đơn {ma_don}",
            mo_ta=(f"Hãng báo giao không thành công (mã {event.trang_thai_goc}). "
                   f"Lý do hãng ghi: {event.mo_ta or 'không ghi'}. Gọi khách hẹn "
                   "lại, rồi báo hãng trên trang của họ.")[:1000],
            khoa=f"van_chuyen:that_bai:{ma_van_don}:{event.trang_thai_goc}",
            conversation_id=order.get("conversation_id"),
        )

    return {
        "ok": True,
        "ma_don": ma_don,
        "ma_van_don": ma_van_don,
        "trang_thai_noi_bo": st_noi_bo.value,
    }
