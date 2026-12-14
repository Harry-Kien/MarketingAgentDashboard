"""
Các phương thức Native REST v2 và Custom RPC Client (`cskh_commerce`) cho `NguonErpNext` (WP-PE-06).

NGUYÊN TẮC THIẾT KẾ (B1-Lean)
-----------------------------
1. Gắn trực tiếp làm mixin của `NguonErpNext` để toàn hệ thống dùng chung ĐÚNG MỘT
   lớp Adapter ERPNext, cùng `httpx.AsyncClient`, cùng header xác thực và cấu hình động.
2. Không âm thầm loại bỏ SKU thiếu `Item Price` hoặc thiếu `Bin` khỏi danh sách sản phẩm
   (`DS-02`); phân biệt tường minh `chua_co_gia`, `chua_co_bin`, `het_hang`,
   `dang_khoa_kiem_ke`, `ngung_ban` và `con_hang`; không bao giờ bịa giá `0đ` hoặc tồn `0`.
3. Không tự tính lại giá/khuyến mãi ở Adapter, không nhận đơn giá/chiết khấu/cờ xác nhận
   từ client/AI (`BR-GC-06`), không tự điền `handoff_verified` hoặc `inspection_verified`.
4. Không giữ transaction PostgreSQL trong lúc chờ HTTP và không tự động retry thao tác ghi.
"""
from __future__ import annotations

import asyncio
import json
from collections.abc import Mapping, Sequence
from datetime import datetime as _datetime
from datetime import timedelta, timezone
from decimal import Decimal, InvalidOperation
from pathlib import PurePosixPath, PureWindowsPath
from typing import Any
from urllib.parse import quote

import httpx

from agent.erp.hop_dong import Gia
from agent.erp.loi_v2 import (
    LoiPhanLoaiERP,
    LoiTuChoiNghiepVuERP,
    PhanLoaiLoiERP,
    chan_tham_so_gia_uu_dai_khong_tin_cay,
    chuyen_loi_mang_erp,
    kiem_va_boc_phan_hoi_erp,
    tinh_request_hash_chuan,
)

# UTC+7 cố định, KHÔNG zoneinfo: máy chủ Windows không có dữ liệu múi giờ
# IANA, và hằng này chạy lúc import — thiếu `tzdata` là cả mô-đun ERP không nạp được.
MUI_GIO_VN = timezone(timedelta(hours=7))

# 6 Custom Fields tư vấn mỹ phẩm chuẩn SP-10 trên DocType Item (WP-PE-02)
TRUONG_TU_VAN_SP10: tuple[str, ...] = (
    "custom_skin_type",
    "custom_ingredients",
    "custom_benefits",
    "custom_usage_guide",
    "custom_contraindications",
    "custom_advisory_faq",
)

TRUONG_ITEM_CO_BAN_V2: list[str] = [
    "name",
    "item_code",
    "item_name",
    "item_group",
    "brand",
    "stock_uom",
    "description",
    "image",
    "disabled",
    "is_sales_item",
    "is_stock_item",
    "modified",
]

TRUONG_ITEM_V2: list[str] = [
    *TRUONG_ITEM_CO_BAN_V2,
    *TRUONG_TU_VAN_SP10,
]

TRUONG_GIA_V2: list[str] = [
    "name",
    "item_code",
    "price_list",
    "price_list_rate",
    "currency",
    "selling",
    "valid_from",
    "valid_upto",
    "batch_no",
    "uom",
    "modified",
]

TRUONG_BIN_V2: list[str] = [
    "name",
    "item_code",
    "warehouse",
    "actual_qty",
    "reserved_qty",
    "reserved_stock",
    "valuation_rate",
    "modified",
]

DUNG_LUONG_ANH_TOI_DA_BYTES = 5 * 1024 * 1024
CHUA_GAN_THUONG_HIEU = "__NONE__"
DINH_DANG_ANH_CHO_PHEP: dict[str, str] = {
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".webp": "image/webp",
}

_SONG_SONG_TRANG_TOI_DA = 8
_KICH_THUOC_LO_MA_SKU = 50


def ngay_hom_nay_vn() -> str:
    """Ngày hiện tại theo múi giờ chuẩn `Asia/Ho_Chi_Minh` (`YYYY-MM-DD`)."""
    return _datetime.now(MUI_GIO_VN).date().isoformat()


def kiem_gia_nguyen_vnd(gia_tri: Any, *, ten_truong: str = "price_list_rate") -> int:
    """Xác thực giá nguyên VND `>= 0` (`BR-GC-02`); từ chối bool, số âm và phần thập phân lẻ."""
    if isinstance(gia_tri, bool) or gia_tri is None or str(gia_tri).strip() == "":
        raise LoiTuChoiNghiepVuERP(
            f"Trường '{ten_truong}' không hợp lệ ({gia_tri!r}).",
            phan_loai=PhanLoaiLoiERP.DU_LIEU_KHONG_HOP_LE,
            ma_loi="INVALID_VND_PRICE",
            http_status=422,
            tx_rolled_back=True,
        )
    try:
        dec = Decimal(str(gia_tri))
    except InvalidOperation as exc:
        raise LoiTuChoiNghiepVuERP(
            f"Trường '{ten_truong}' không phải số hợp lệ ({gia_tri!r}).",
            phan_loai=PhanLoaiLoiERP.DU_LIEU_KHONG_HOP_LE,
            ma_loi="INVALID_VND_PRICE",
            http_status=422,
            tx_rolled_back=True,
        ) from exc
    if dec < 0 or dec != dec.to_integral_value():
        raise LoiTuChoiNghiepVuERP(
            f"Giá VND '{ten_truong}' phải là số nguyên không âm (nhận {gia_tri!r}).",
            phan_loai=PhanLoaiLoiERP.DU_LIEU_KHONG_HOP_LE,
            ma_loi="INVALID_VND_PRICE",
            http_status=422,
            tx_rolled_back=True,
        )
    return int(dec)


def chon_ban_ghi_gia_hieu_luc(
    rows: Sequence[Mapping[str, Any]],
    *,
    ngay_vn: str | None = None,
    mac_dinh_pricelist: str = "",
) -> Gia | None:
    """Chọn đúng bản ghi `Item Price` đang có hiệu lực tại ngày `Asia/Ho_Chi_Minh`.

    Sửa lỗi legacy `rows[0]` (vốn có thể bốc nhầm giá đã hết hạn hoặc giá theo lô):
    - Bỏ qua bản ghi gắn riêng `batch_no`.
    - Kiểm tra `valid_from <= ngay_vn <= valid_upto`.
    - Ưu tiên `valid_from` mới nhất, sau đó `modified` mới nhất.
    """
    hom_nay = (ngay_vn or ngay_hom_nay_vn()).strip()[:10]
    ung_vien: list[Mapping[str, Any]] = []
    for r in rows:
        if r.get("batch_no"):
            continue
        if int(bool(r.get("selling", 1))) != 1:
            continue
        tu = str(r.get("valid_from") or "").strip()[:10]
        den = str(r.get("valid_upto") or "").strip()[:10]
        if tu and tu > hom_nay:
            continue
        if den and den < hom_nay:
            continue
        if r.get("price_list_rate") is None:
            continue
        ung_vien.append(r)

    if not ung_vien:
        return None

    ung_vien.sort(
        key=lambda x: (
            str(x.get("valid_from") or "1900-01-01")[:10],
            str(x.get("modified") or ""),
        ),
        reverse=True,
    )
    chon = ung_vien[0]
    don_vi = str(chon.get("currency") or "VND").strip().upper()
    raw_rate = chon.get("price_list_rate")
    if don_vi == "VND":
        muc_gia = kiem_gia_nguyen_vnd(raw_rate, ten_truong="price_list_rate")
    else:
        muc_gia = round(float(raw_rate or 0))

    return Gia(
        gia_ban=muc_gia,
        don_vi=don_vi,
        nguon=str(chon.get("price_list") or mac_dinh_pricelist),
        hieu_luc_den=str(chon["valid_upto"])[:10] if chon.get("valid_upto") else None,
    )


def _kiem_chu_ky_tep_anh(duoi: str, noi_dung: bytes) -> bool:
    """Đối chiếu magic bytes của ảnh thực tế với phần mở rộng tệp để chặn giả mạo MIME."""
    if duoi in (".jpg", ".jpeg"):
        return len(noi_dung) >= 3 and noi_dung[:3] == b"\xff\xd8\xff"
    if duoi == ".png":
        return len(noi_dung) >= 8 and noi_dung[:8] == b"\x89PNG\r\n\x1a\n"
    if duoi == ".webp":
        return len(noi_dung) >= 12 and noi_dung[:4] == b"RIFF" and noi_dung[8:12] == b"WEBP"
    return False


def _kiem_ten_va_noi_dung_anh(
    ten_tep: str,
    noi_dung: bytes | bytearray,
    *,
    dung_luong_toi_da_bytes: int = DUNG_LUONG_ANH_TOI_DA_BYTES,
) -> tuple[str, str]:
    """Chặn path traversal, phần mở rộng nguy hiểm (`.svg`, `.html`, `.exe`...) và ảnh rỗng/quá cỡ."""
    ten_goc = (ten_tep or "").strip()
    if (
        not ten_goc
        or "\x00" in ten_goc
        or "/" in ten_goc
        or "\\" in ten_goc
        or ".." in ten_goc
        or ten_goc.startswith(".")
        or PurePosixPath(ten_goc).name != ten_goc
        or PureWindowsPath(ten_goc).name != ten_goc
    ):
        raise LoiTuChoiNghiepVuERP(
            f"Tên tệp ảnh không an toàn hoặc chứa đường dẫn lùi: {ten_tep!r}",
            phan_loai=PhanLoaiLoiERP.DU_LIEU_KHONG_HOP_LE,
            ma_loi="INVALID_IMAGE_FILENAME",
            http_status=422,
            tx_rolled_back=True,
        )

    duoi = PurePosixPath(ten_goc).suffix.lower()
    mime_chuan = DINH_DANG_ANH_CHO_PHEP.get(duoi)
    if mime_chuan is None:
        raise LoiTuChoiNghiepVuERP(
            f"Định dạng ảnh '{duoi or '(không đuôi)'}' không được phép "
            f"(chỉ chấp nhận {', '.join(sorted(DINH_DANG_ANH_CHO_PHEP))}).",
            phan_loai=PhanLoaiLoiERP.DU_LIEU_KHONG_HOP_LE,
            ma_loi="UNSUPPORTED_IMAGE_EXTENSION",
            http_status=422,
            tx_rolled_back=True,
        )

    if not isinstance(noi_dung, (bytes, bytearray)) or len(noi_dung) == 0:
        raise LoiTuChoiNghiepVuERP(
            "Nội dung tệp ảnh rỗng.",
            phan_loai=PhanLoaiLoiERP.DU_LIEU_KHONG_HOP_LE,
            ma_loi="EMPTY_IMAGE_CONTENT",
            http_status=422,
            tx_rolled_back=True,
        )

    if len(noi_dung) > dung_luong_toi_da_bytes:
        raise LoiTuChoiNghiepVuERP(
            f"Kích thước ảnh ({len(noi_dung)} bytes) vượt trần cho phép ({dung_luong_toi_da_bytes} bytes).",
            phan_loai=PhanLoaiLoiERP.DU_LIEU_KHONG_HOP_LE,
            ma_loi="IMAGE_FILE_TOO_LARGE",
            http_status=422,
            tx_rolled_back=True,
        )

    if not _kiem_chu_ky_tep_anh(duoi, bytes(noi_dung)):
        raise LoiTuChoiNghiepVuERP(
            f"Nội dung nhị phân của tệp '{ten_goc}' không khớp chữ ký ảnh {duoi}.",
            phan_loai=PhanLoaiLoiERP.DU_LIEU_KHONG_HOP_LE,
            ma_loi="INVALID_IMAGE_MAGIC_BYTES",
            http_status=422,
            tx_rolled_back=True,
        )

    return ten_goc, mime_chuan


def _chan_gia_tri_loc_la(tap_kd: list[str], tap_ton: list[str], tap_gia: list[str]) -> None:
    """Giá trị lọc lạ thì từ chối, không lặng lẽ bỏ qua rồi trả cả danh mục."""
    for v in tap_kd:
        if v not in {"dang_ban", "ngung_ban"}:
            raise LoiTuChoiNghiepVuERP(
                f"Bộ lọc trạng thái kinh doanh không hợp lệ: {v!r}.",
                phan_loai=PhanLoaiLoiERP.DU_LIEU_KHONG_HOP_LE,
                ma_loi="INVALID_BUSINESS_STATUS_FILTER",
                http_status=422,
                tx_rolled_back=True,
            )
    for v in tap_ton:
        if v not in {"con_hang", "het_hang", "chua_co_bin", "dang_khoa_kiem_ke"}:
            raise LoiTuChoiNghiepVuERP(
                f"Bộ lọc tình trạng tồn kho không hợp lệ: {v!r}.",
                phan_loai=PhanLoaiLoiERP.DU_LIEU_KHONG_HOP_LE,
                ma_loi="INVALID_STOCK_STATE_FILTER",
                http_status=422,
                tx_rolled_back=True,
            )
    for v in tap_gia:
        if v not in {"co_gia", "chua_co_gia"}:
            raise LoiTuChoiNghiepVuERP(
                f"Bộ lọc tình trạng giá không hợp lệ: {v!r}.",
                phan_loai=PhanLoaiLoiERP.DU_LIEU_KHONG_HOP_LE,
                ma_loi="INVALID_PRICE_STATE_FILTER",
                http_status=422,
                tx_rolled_back=True,
            )


def _dieu_kien_loc_item(
    *, tap_nhom: list[str], tap_th: list[str], disabled: int | None, tap_kd: list[str],
    tu_khoa: str,
) -> tuple[dict[str, Any], bool]:
    """Dịch bộ lọc sang tham số `filters`/`or_filters` của Frappe."""
    loc: list[list[Any]] = []
    if len(tap_nhom) == 1:
        loc.append(["item_group", "=", tap_nhom[0]])
    elif len(tap_nhom) > 1:
        loc.append(["item_group", "in", tap_nhom])

    co_chon_th_rong = CHUA_GAN_THUONG_HIEU in tap_th
    if tap_th and not co_chon_th_rong:
        if len(tap_th) == 1:
            loc.append(["brand", "=", tap_th[0]])
        else:
            loc.append(["brand", "in", tap_th])

    if disabled is not None:
        loc.append(["disabled", "=", 1 if disabled else 0])
    elif tap_kd == ["dang_ban"]:
        loc.append(["disabled", "=", 0])
        loc.append(["is_sales_item", "=", 1])

    or_loc: list[list[Any]] = []
    tk = tu_khoa.strip()
    if tk:
        mau = f"%{tk}%"
        or_loc = [
            ["item_code", "like", mau],
            ["item_name", "like", mau],
        ]

    tham_so_goc: dict[str, Any] = {
        "filters": json.dumps(loc),
        "order_by": "item_code asc",
    }
    if or_loc:
        tham_so_goc["or_filters"] = json.dumps(or_loc)
    return tham_so_goc, co_chon_th_rong


class TapPhuongThucErpNextV2:
    """Mixin cung cấp toàn bộ Native REST v2 & Custom RPC Client trên `NguonErpNext`."""

    _goc: str
    _ma_kho: str
    _ma_kho_hong: str
    _pricelist: str
    _company: str
    _client: httpx.AsyncClient
    _headers: dict[str, str]
    _han_cho_doc: float
    _han_cho_ghi: float
    _dem_company: str
    _dem_kho_chuan: dict[str, str]

    # ------------------------------------------------------------------
    #  Hạ tầng HTTP có phân loại lỗi & kiểm soát tài khoản tích hợp (3.1)
    # ------------------------------------------------------------------

    def _timeout_theo_loai(self, *, la_thao_tac_ghi: bool, timeout: float | None = None) -> httpx.Timeout:
        han = timeout if timeout is not None else (self._han_cho_ghi if la_thao_tac_ghi else self._han_cho_doc)
        ket_noi = min(5.0, han)
        return httpx.Timeout(connect=ket_noi, read=han, write=han, pool=ket_noi)

    async def _request_v2(
        self,
        method: str,
        path: str,
        *,
        ngu_canh: str,
        la_thao_tac_ghi: bool,
        params: Mapping[str, Any] | None = None,
        json_body: Mapping[str, Any] | None = None,
        data: Mapping[str, Any] | None = None,
        files: Mapping[str, Any] | None = None,
        idempotency_key: str | None = None,
        timeout: float | None = None,
    ) -> dict[str, Any]:
        """Thực thi đúng MỘT lượt HTTP tới ERPNext (0 giữ DB TX, 0 auto-retry thao tác ghi)."""
        headers = dict(self._headers)
        if json_body is not None and files is None:
            headers["content-type"] = "application/json"

        try:
            res = await self._client.request(
                method.upper(),
                path,
                params=params,
                json=json_body,
                data=data,
                files=files,
                headers=headers,
                timeout=self._timeout_theo_loai(la_thao_tac_ghi=la_thao_tac_ghi, timeout=timeout),
            )
        except (httpx.HTTPError, asyncio.TimeoutError) as exc:
            raise chuyen_loi_mang_erp(
                exc,
                ngu_canh=ngu_canh,
                la_thao_tac_ghi=la_thao_tac_ghi,
                idempotency_key=idempotency_key,
            ) from exc

        return kiem_va_boc_phan_hoi_erp(
            res,
            ngu_canh=ngu_canh,
            la_thao_tac_ghi=la_thao_tac_ghi,
            idempotency_key=idempotency_key,
        )

    async def _goi_rpc_cskh(
        self,
        duong_method: str,
        payload: Mapping[str, Any] | None = None,
        *,
        ngu_canh: str,
        la_thao_tac_ghi: bool,
        http_method: str = "POST",
        gan_client_hash: bool = False,
        timeout: float | None = None,
    ) -> dict[str, Any]:
        """Gọi whitelisted method của `cskh_commerce` qua `/api/method/<duong_method>`."""
        than_goc = dict(payload or {})
        idem_key = str(than_goc.get("idempotency_key") or "").strip() or None

        if gan_client_hash:
            # Nếu caller chưa tự đặt client_request_hash thì tính SHA-256 chuẩn từ payload sạch.
            if "client_request_hash" not in than_goc:
                than_goc["client_request_hash"] = tinh_request_hash_chuan(than_goc)

        path = f"/api/method/{duong_method}"
        if http_method.upper() == "GET":
            goi = await self._request_v2(
                "GET",
                path,
                ngu_canh=ngu_canh,
                la_thao_tac_ghi=False,
                params=than_goc or None,
                idempotency_key=idem_key,
                timeout=timeout,
            )
        else:
            # Gói trong {"payload": ...} để `_extract_payload` bên Frappe nhận dict sạch 100%,
            # không bị trộn thêm khóa định tuyến `cmd` của `frappe.form_dict` làm lệch SHA-256.
            body = {"payload": than_goc} if duong_method not in {
                "cskh_commerce.api.set_item_status_atomic",
                "cskh_commerce.api.set_item_price_atomic",
                "cskh_commerce.api.health_check",
            } else than_goc
            goi = await self._request_v2(
                "POST",
                path,
                ngu_canh=ngu_canh,
                la_thao_tac_ghi=la_thao_tac_ghi,
                json_body=body,
                idempotency_key=idem_key,
                timeout=timeout,
            )

        msg = goi.get("message")
        if isinstance(msg, Mapping):
            return dict(msg)
        return {"ok": True, "message": msg}

    async def kiem_tra_suc_khoe_thuong_mai(self) -> dict[str, Any]:
        """Xác minh kết nối, vai trò tối thiểu `CSKH Commerce API` và schema `cskh_commerce` (OPS-01)."""
        user_goi = await self._request_v2(
            "GET",
            "/api/method/frappe.auth.get_logged_user",
            ngu_canh="xác minh danh tính tài khoản tích hợp ERPNext",
            la_thao_tac_ghi=False,
        )
        logged_user = str(user_goi.get("message") or "").strip()
        if not logged_user or logged_user == "Guest":
            raise LoiTuChoiNghiepVuERP(
                "Tài khoản tích hợp ERPNext chưa xác thực (Guest).",
                phan_loai=PhanLoaiLoiERP.KHONG_CO_QUYEN,
                ma_loi="RPC_ACCESS_DENIED",
                http_status=401,
                tx_rolled_back=True,
            )
        if logged_user == "Administrator":
            raise LoiTuChoiNghiepVuERP(
                "Cấm dùng tài khoản Administrator làm tài khoản tích hợp thương mại CSKH (OPS-01).",
                phan_loai=PhanLoaiLoiERP.KHONG_CO_QUYEN,
                ma_loi="ADMINISTRATOR_INTEGRATION_FORBIDDEN",
                http_status=403,
                tx_rolled_back=True,
                du_lieu={"logged_user": logged_user},
            )

        hc = await self._goi_rpc_cskh(
            "cskh_commerce.api.health_check",
            ngu_canh="kiểm tra sức khỏe cskh_commerce",
            la_thao_tac_ghi=False,
            http_method="GET",
        )
        if str(hc.get("caller") or "") == "Administrator":
            raise LoiTuChoiNghiepVuERP(
                "cskh_commerce.health_check phát hiện caller là Administrator (OPS-01).",
                phan_loai=PhanLoaiLoiERP.KHONG_CO_QUYEN,
                ma_loi="ADMINISTRATOR_INTEGRATION_FORBIDDEN",
                http_status=403,
                tx_rolled_back=True,
            )
        whs = hc.get("warehouses")
        if isinstance(whs, Mapping):
            self._dem_kho_chuan = {str(k): str(v) for k, v in whs.items() if v}
        return hc

    async def lay_company_mac_dinh(self) -> str:
        """Lấy Company cấu hình hoặc tự phân giải an toàn từ ERPNext (fail-closed nếu mơ hồ)."""
        if self._company:
            return self._company
        if self._dem_company:
            return self._dem_company
        goi = await self._request_v2(
            "GET",
            "/api/resource/Company",
            ngu_canh="đọc danh sách Company trên ERPNext",
            la_thao_tac_ghi=False,
            params={"fields": json.dumps(["name"]), "limit_page_length": "10"},
        )
        ds = [str(r["name"]) for r in (goi.get("data") or []) if isinstance(r, Mapping) and r.get("name")]
        if not ds:
            raise LoiTuChoiNghiepVuERP(
                "Không tìm thấy Company nào trên ERPNext.",
                phan_loai=PhanLoaiLoiERP.KHONG_TIM_THAY,
                ma_loi="COMPANY_NOT_FOUND",
                http_status=404,
                tx_rolled_back=True,
            )
        if len(ds) > 1:
            raise LoiTuChoiNghiepVuERP(
                f"ERPNext có nhiều Company ({ds}); bắt buộc cấu hình tường minh ERP_COMPANY.",
                phan_loai=PhanLoaiLoiERP.DU_LIEU_KHONG_HOP_LE,
                ma_loi="COMPANY_REQUIRED",
                http_status=422,
                tx_rolled_back=True,
            )
        self._dem_company = ds[0]
        return self._dem_company

    async def lay_kho_hang_hong(self) -> str:
        """Trả tên kho hàng hỏng (`WH_DAMAGED`) từ cấu hình hoặc `cskh_commerce.health_check`."""
        if self._ma_kho_hong:
            return self._ma_kho_hong
        if "WH_DAMAGED" not in self._dem_kho_chuan:
            await self.kiem_tra_suc_khoe_thuong_mai()
        kho_hong = (self._dem_kho_chuan.get("WH_DAMAGED") or "").strip()
        if not kho_hong:
            raise LoiTuChoiNghiepVuERP(
                "Chưa xác định được kho hàng hỏng (WH_DAMAGED) trên ERPNext.",
                phan_loai=PhanLoaiLoiERP.DU_LIEU_KHONG_HOP_LE,
                ma_loi="DAMAGED_WAREHOUSE_NOT_CONFIGURED",
                http_status=422,
                tx_rolled_back=True,
            )
        return kho_hong

    # ------------------------------------------------------------------
    #  3.2. Native REST — Sản phẩm, SP-10, Danh mục, Thương hiệu, Ảnh, Giá, Kho/Đơn
    # ------------------------------------------------------------------

    @staticmethod
    def _tong_hop_trang_thai_thuong_mai_sku(
        *,
        disabled: int,
        is_sales_item: int,
        co_gia: bool,
        co_bin: bool,
        sellable_info: Mapping[str, Any] | None,
    ) -> tuple[str, list[str], bool]:
        """Phân loại trạng thái thương mại tường minh (`DS-02`), không che giấu dữ liệu thiếu."""
        ngung_ban = disabled == 1 or is_sales_item == 0
        hold_active = bool(sellable_info and sellable_info.get("hold_active"))
        avail = float(sellable_info.get("available_for_sale", 0.0)) if sellable_info is not None else 0.0

        canh_bao: list[str] = []
        if ngung_ban:
            canh_bao.append("ngung_ban")
        if hold_active:
            canh_bao.append("dang_khoa_kiem_ke")
        if not co_gia:
            canh_bao.append("chua_co_gia")
        if not co_bin:
            canh_bao.append("chua_co_bin")
        elif avail <= 0.0 and not hold_active and not ngung_ban:
            canh_bao.append("het_hang")

        if ngung_ban:
            chinh = "ngung_ban"
        elif hold_active:
            chinh = "dang_khoa_kiem_ke"
        elif not co_gia:
            chinh = "chua_co_gia"
        elif not co_bin:
            chinh = "chua_co_bin"
        elif avail <= 0.0:
            chinh = "het_hang"
        else:
            chinh = "con_hang"

        san_sang_ban = (
            not ngung_ban
            and not hold_active
            and co_gia
            and co_bin
            and avail > 0.0
        )
        return chinh, canh_bao, san_sang_ban

    async def _lam_giau_danh_sach_item_v2(
        self,
        item_rows: Sequence[Mapping[str, Any]],
        *,
        warehouse: str,
        price_list: str,
        ngay_vn: str | None = None,
        bao_gom_tu_van_sp10: bool = True,
    ) -> list[dict[str, Any]]:
        """Ghép giá hiệu lực, sự tồn tại `Bin` và 3 chỉ số `get_sellable_stock` mà KHÔNG rơi rớt SKU."""
        if not item_rows:
            return []

        codes = [str(r.get("item_code") or r.get("name") or "") for r in item_rows if r.get("item_code") or r.get("name")]
        hom_nay = ngay_vn or ngay_hom_nay_vn()

        # 1. Batch đọc Item Price theo từng cụm tối đa 50 SKU để không vượt trần 4094 byte URL của Gunicorn
        nhom_gia: dict[str, list[Mapping[str, Any]]] = {}
        for i in range(0, len(codes), _KICH_THUOC_LO_MA_SKU):
            cum = codes[i : i + _KICH_THUOC_LO_MA_SKU]
            goi_gia = await self._request_v2(
                "GET",
                "/api/resource/Item Price",
                ngu_canh="đọc danh sách Item Price cho trang sản phẩm",
                la_thao_tac_ghi=False,
                params={
                    "filters": json.dumps(
                        [
                            ["item_code", "in", cum],
                            ["price_list", "=", price_list],
                            ["selling", "=", 1],
                        ]
                    ),
                    "fields": json.dumps(TRUONG_GIA_V2),
                    "limit_page_length": "0",
                },
            )
            for pr in goi_gia.get("data") or []:
                if isinstance(pr, Mapping) and pr.get("item_code"):
                    nhom_gia.setdefault(str(pr["item_code"]), []).append(pr)

        # 2. Batch kiểm tra bản ghi Bin thực sự tồn tại theo cụm tối đa 50 SKU
        map_bin: dict[str, Mapping[str, Any]] = {}
        for i in range(0, len(codes), _KICH_THUOC_LO_MA_SKU):
            cum = codes[i : i + _KICH_THUOC_LO_MA_SKU]
            goi_bin = await self._request_v2(
                "GET",
                "/api/resource/Bin",
                ngu_canh="đọc danh sách Bin cho trang sản phẩm",
                la_thao_tac_ghi=False,
                params={
                    "filters": json.dumps(
                        [
                            ["item_code", "in", cum],
                            ["warehouse", "=", warehouse],
                        ]
                    ),
                    "fields": json.dumps(TRUONG_BIN_V2),
                    "limit_page_length": "0",
                },
            )
            for b in goi_bin.get("data") or []:
                if isinstance(b, Mapping) and b.get("item_code"):
                    map_bin[str(b["item_code"])] = b

        # 3. Gọi get_sellable_stock có giới hạn song song để giữ đúng Stock Hold & 3 chỉ số chuẩn
        chan = asyncio.Semaphore(_SONG_SONG_TRANG_TOI_DA)

        async def _doc_ton_mot_ma(ma: str) -> tuple[str, dict[str, Any]]:
            async with chan:
                kq = await self.get_sellable_stock(ma, warehouse=warehouse)
                return ma, kq

        cap_ton = await asyncio.gather(*(_doc_ton_mot_ma(ma) for ma in codes))
        map_ton = dict(cap_ton)

        ket_qua: list[dict[str, Any]] = []
        for r in item_rows:
            ma = str(r.get("item_code") or r.get("name") or "")
            if not ma:
                continue
            gia_obj = chon_ban_ghi_gia_hieu_luc(
                nhom_gia.get(ma, ()),
                ngay_vn=hom_nay,
                mac_dinh_pricelist=price_list,
            )
            co_gia = gia_obj is not None
            co_bin = ma in map_bin
            ton_info = map_ton.get(ma)
            disabled = int(bool(r.get("disabled", 0)))
            is_sales_item = int(bool(r.get("is_sales_item", 1)))

            trang_thai_chinh, canh_bao, san_sang_ban = self._tong_hop_trang_thai_thuong_mai_sku(
                disabled=disabled,
                is_sales_item=is_sales_item,
                co_gia=co_gia,
                co_bin=co_bin,
                sellable_info=ton_info,
            )

            tu_van = (
                {fn: str(r.get(fn) or "") for fn in TRUONG_TU_VAN_SP10}
                if bao_gom_tu_van_sp10
                else {}
            )
            ket_qua.append(
                {
                    "item_code": ma,
                    "item_name": str(r.get("item_name") or ma),
                    "item_group": str(r.get("item_group") or ""),
                    "brand": str(r.get("brand") or ""),
                    "stock_uom": str(r.get("stock_uom") or ""),
                    "description": str(r.get("description") or ""),
                    "image": str(r.get("image") or ""),
                    "disabled": disabled,
                    "is_sales_item": is_sales_item,
                    "is_stock_item": int(bool(r.get("is_stock_item", 1))),
                    "modified": str(r.get("modified") or ""),
                    **tu_van,
                    "co_gia": co_gia,
                    # TUYỆT ĐỐI trả None khi chưa có giá (không trả 0đ giả)
                    "gia_ban_vnd": gia_obj.gia_ban if gia_obj is not None else None,
                    "bang_gia": gia_obj.nguon if gia_obj is not None else price_list,
                    "gia_hieu_luc_den": gia_obj.hieu_luc_den if gia_obj is not None else None,
                    "co_bin": co_bin,
                    # Khi chưa có Bin, actual_qty_bin là None để phân biệt rõ với Bin có actual_qty = 0
                    "actual_qty_bin": float(map_bin[ma].get("actual_qty") or 0.0) if co_bin else None,
                    "actual_qty": float(ton_info["actual_qty"]) if ton_info is not None else None,
                    "reserved_stock": float(ton_info["reserved_stock"]) if ton_info is not None else 0.0,
                    "available_for_sale": float(ton_info["available_for_sale"]) if ton_info is not None else None,
                    "warehouse": warehouse,
                    "hold_active": bool(ton_info.get("hold_active")) if ton_info else False,
                    "stock_state": str(ton_info.get("stock_state") or "") if ton_info else "",
                    "trang_thai_thuong_mai": trang_thai_chinh,
                    "canh_bao_thuong_mai": canh_bao,
                    "san_sang_ban": san_sang_ban,
                }
            )
        return ket_qua

    @staticmethod
    def _chuan_hoa_tap_chuoi(ds: Sequence[str] | None) -> list[str]:
        if not ds:
            return []
        ket_qua: list[str] = []
        da_thay: set[str] = set()
        for pt in ds:
            s = (pt or "").strip()
            if s and s not in da_thay:
                da_thay.add(s)
                ket_qua.append(s)
        return ket_qua

    @staticmethod
    def _khop_bo_loc_san_pham_v2(
        sp: Mapping[str, Any],
        *,
        tap_nhom: Sequence[str],
        tap_thuong_hieu: Sequence[str],
        tap_kinh_doanh: Sequence[str],
        tap_ton: Sequence[str],
        tap_gia: Sequence[str],
        loc_trang_thai_cu: str,
    ) -> bool:
        if tap_nhom and str(sp.get("item_group") or "") not in tap_nhom:
            return False

        if tap_thuong_hieu:
            th = str(sp.get("brand") or "").strip()
            chon_rong = CHUA_GAN_THUONG_HIEU in tap_thuong_hieu
            chon_cu_the = {b for b in tap_thuong_hieu if b != CHUA_GAN_THUONG_HIEU}
            khop_th = (chon_rong and not th) or (bool(th) and th in chon_cu_the)
            if not khop_th:
                return False

        if tap_kinh_doanh:
            ngung = int(sp.get("disabled") or 0) == 1 or int(sp.get("is_sales_item", 1)) == 0
            tt_kd = "ngung_ban" if ngung else "dang_ban"
            if tt_kd not in tap_kinh_doanh:
                return False

        if tap_gia:
            tt_gia = "co_gia" if bool(sp.get("co_gia")) else "chua_co_gia"
            if tt_gia not in tap_gia:
                return False

        if tap_ton:
            hold = bool(sp.get("hold_active"))
            co_bin = bool(sp.get("co_bin"))
            avail = float(sp.get("available_for_sale") or 0.0) if sp.get("available_for_sale") is not None else 0.0
            nhan_ton: set[str] = set()
            if hold:
                nhan_ton.add("dang_khoa_kiem_ke")
            if not co_bin:
                nhan_ton.add("chua_co_bin")
            elif avail <= 0.0 and not hold:
                nhan_ton.add("het_hang")
            elif avail > 0.0 and not hold:
                nhan_ton.add("con_hang")
            if not (nhan_ton & set(tap_ton)):
                return False

        if loc_trang_thai_cu:
            canh_bao = sp.get("canh_bao_thuong_mai") or ()
            if sp.get("trang_thai_thuong_mai") != loc_trang_thai_cu and loc_trang_thai_cu not in canh_bao:
                return False

        return True

    async def _trang_loc_sau_lam_giau(
        self, *, tham_so_goc: dict[str, Any], ds_truong_item: Sequence[str], kho: str,
        bang_gia: str, bao_gom_tu_van_sp10: bool, tap_nhom: list[str], tap_th: list[str],
        tap_kd: list[str], tap_ton: list[str], tap_gia: list[str], loc_trang_thai: str,
        offset: int, limit: int,
    ) -> dict[str, Any]:
        """Trạng thái tổng hợp chỉ biết sau khi làm giàu, nên lọc rồi mới cắt trang."""
        # Khi lọc theo trạng thái tổng hợp (vd: chua_co_gia / chua_co_bin / dang_khoa_kiem_ke / __NONE__),
        # cần làm giàu tập khớp rồi cắt trang để tổng số và phân trang chính xác.
        goi_tat = await self._request_v2(
            "GET",
            "/api/resource/Item",
            ngu_canh="đọc sản phẩm để lọc trạng thái thương mại",
            la_thao_tac_ghi=False,
            params={
                **tham_so_goc,
                "fields": json.dumps(ds_truong_item),
                "limit_page_length": "0",
            },
        )
        lam_giau = await self._lam_giau_danh_sach_item_v2(
            goi_tat.get("data") or [],
            warehouse=kho,
            price_list=bang_gia,
            bao_gom_tu_van_sp10=bao_gom_tu_van_sp10,
        )
        khop = [
            sp
            for sp in lam_giau
            if self._khop_bo_loc_san_pham_v2(
                sp,
                tap_nhom=tap_nhom,
                tap_thuong_hieu=tap_th,
                tap_kinh_doanh=tap_kd,
                tap_ton=tap_ton,
                tap_gia=tap_gia,
                loc_trang_thai_cu=loc_trang_thai,
            )
        ]
        trang = khop[offset : offset + limit]
        return {
            "items": trang,
            "total": len(khop),
            "limit": limit,
            "offset": offset,
            "warehouse": kho,
            "price_list": bang_gia,
        }

    async def danh_sach_san_pham_phan_trang(
        self,
        *,
        tu_khoa: str = "",
        item_group: str = "",
        brand: str = "",
        disabled: int | None = None,
        trang_thai_thuong_mai: str | None = None,
        item_groups: Sequence[str] | None = None,
        brands: Sequence[str] | None = None,
        trang_thai_kinh_doanh: Sequence[str] | None = None,
        tinh_trang_ton: Sequence[str] | None = None,
        tinh_trang_gia: Sequence[str] | None = None,
        limit: int = 20,
        offset: int = 0,
        warehouse: str | None = None,
        price_list: str | None = None,
        bao_gom_tu_van_sp10: bool = True,
    ) -> dict[str, Any]:
        """Danh sách sản phẩm phân trang v2 (`SP-01`, `SP-04`, `SP-10`, `DS-02`).

        Giữ nguyên mọi SKU khớp bộ lọc kể cả khi chưa tạo `Item Price` hoặc chưa phát sinh `Bin`.
        Hỗ trợ chọn nhiều giá trị theo nhóm lọc của Filter Popover và sentinel `__NONE__` cho SKU chưa gắn Brand.
        """
        if limit < 1 or limit > 200:
            raise LoiTuChoiNghiepVuERP(
                "Tham số limit phải nằm trong khoảng 1..200.",
                phan_loai=PhanLoaiLoiERP.DU_LIEU_KHONG_HOP_LE,
                ma_loi="INVALID_PAGINATION_LIMIT",
                http_status=422,
                tx_rolled_back=True,
            )
        if offset < 0:
            raise LoiTuChoiNghiepVuERP(
                "Tham số offset không được âm.",
                phan_loai=PhanLoaiLoiERP.DU_LIEU_KHONG_HOP_LE,
                ma_loi="INVALID_PAGINATION_OFFSET",
                http_status=422,
                tx_rolled_back=True,
            )

        kho = (warehouse or self._ma_kho).strip()
        bang_gia = (price_list or self._pricelist).strip()

        tap_nhom = self._chuan_hoa_tap_chuoi([*(item_groups or ()), *([item_group] if item_group.strip() else [])])
        tap_th = self._chuan_hoa_tap_chuoi([*(brands or ()), *([brand] if brand.strip() else [])])
        tap_kd = [s.lower() for s in self._chuan_hoa_tap_chuoi(trang_thai_kinh_doanh)]
        tap_ton = [s.lower() for s in self._chuan_hoa_tap_chuoi(tinh_trang_ton)]
        tap_gia = [s.lower() for s in self._chuan_hoa_tap_chuoi(tinh_trang_gia)]

        _chan_gia_tri_loc_la(tap_kd, tap_ton, tap_gia)

        tham_so_goc, co_chon_th_rong = _dieu_kien_loc_item(
            tap_nhom=tap_nhom, tap_th=tap_th, disabled=disabled, tap_kd=tap_kd, tu_khoa=tu_khoa,
        )

        ds_truong_item = TRUONG_ITEM_V2 if bao_gom_tu_van_sp10 else TRUONG_ITEM_CO_BAN_V2
        loc_trang_thai = (trang_thai_thuong_mai or "").strip().lower()
        can_loc_sau_lam_giau = bool(
            loc_trang_thai
            or tap_ton
            or tap_gia
            or co_chon_th_rong
            or (tap_kd and tap_kd != ["dang_ban"])
        )
        if can_loc_sau_lam_giau:
            return await self._trang_loc_sau_lam_giau(
                tham_so_goc=tham_so_goc, ds_truong_item=ds_truong_item, kho=kho,
                bang_gia=bang_gia, bao_gom_tu_van_sp10=bao_gom_tu_van_sp10, tap_nhom=tap_nhom,
                tap_th=tap_th, tap_kd=tap_kd, tap_ton=tap_ton, tap_gia=tap_gia,
                loc_trang_thai=loc_trang_thai, offset=offset, limit=limit,
            )

        goi_dem = await self._request_v2(
            "GET",
            "/api/resource/Item",
            ngu_canh="đếm tổng số sản phẩm khớp bộ lọc",
            la_thao_tac_ghi=False,
            params={
                **tham_so_goc,
                "fields": json.dumps(["name"]),
                "limit_page_length": "0",
            },
        )
        tong_so = len(goi_dem.get("data") or [])

        goi_trang = await self._request_v2(
            "GET",
            "/api/resource/Item",
            ngu_canh="đọc trang danh sách sản phẩm từ ERPNext",
            la_thao_tac_ghi=False,
            params={
                **tham_so_goc,
                "fields": json.dumps(ds_truong_item),
                "limit_start": str(offset),
                "limit_page_length": str(limit),
            },
        )
        items = await self._lam_giau_danh_sach_item_v2(
            goi_trang.get("data") or [],
            warehouse=kho,
            price_list=bang_gia,
            bao_gom_tu_van_sp10=bao_gom_tu_van_sp10,
        )
        return {
            "items": items,
            "total": tong_so,
            "limit": limit,
            "offset": offset,
            "warehouse": kho,
            "price_list": bang_gia,
        }

    async def chi_tiet_san_pham_v2(
        self,
        item_code: str,
        *,
        warehouse: str | None = None,
        price_list: str | None = None,
        bao_gom_tu_van_sp10: bool = True,
    ) -> dict[str, Any]:
        """Xem chi tiết sản phẩm gồm giá hiệu lực, 3 chỉ số tồn kho và (tùy chọn) trường tư vấn `SP-10`."""
        ma = (item_code or "").strip()
        if not ma:
            raise LoiTuChoiNghiepVuERP(
                "Thiếu mã sản phẩm (item_code).",
                phan_loai=PhanLoaiLoiERP.DU_LIEU_KHONG_HOP_LE,
                ma_loi="MISSING_ITEM_CODE",
                http_status=422,
                tx_rolled_back=True,
            )
        goi = await self._request_v2(
            "GET",
            f"/api/resource/Item/{quote(ma, safe='')}",
            ngu_canh=f"đọc chi tiết sản phẩm {ma}",
            la_thao_tac_ghi=False,
        )
        doc = goi.get("data")
        if not isinstance(doc, Mapping):
            raise LoiTuChoiNghiepVuERP(
                f"Không tìm thấy dữ liệu sản phẩm '{ma}'.",
                phan_loai=PhanLoaiLoiERP.KHONG_TIM_THAY,
                ma_loi="ITEM_NOT_FOUND",
                http_status=404,
                tx_rolled_back=True,
            )
        kho = (warehouse or self._ma_kho).strip()
        bang_gia = (price_list or self._pricelist).strip()
        ds = await self._lam_giau_danh_sach_item_v2(
            [doc],
            warehouse=kho,
            price_list=bang_gia,
            bao_gom_tu_van_sp10=bao_gom_tu_van_sp10,
        )
        return ds[0]

    @staticmethod
    def _kiem_payload_ghi_item(
        payload: Mapping[str, Any],
        *,
        la_tao_moi: bool,
    ) -> dict[str, Any]:
        """Chặn bơm tồn đầu kỳ (`opening_stock`), giá chuẩn ngầm (`standard_rate`) và trường giá/tồn tĩnh."""
        cam_tuyet_doi = {"custom_price", "custom_stock", "gia_ban", "ton_kho"}
        vi_pham = sorted(k for k in payload if k.strip().lower() in cam_tuyet_doi)
        if vi_pham:
            raise LoiTuChoiNghiepVuERP(
                f"Không được ghi trường giá/tồn tĩnh trên Item ({', '.join(vi_pham)}) theo KD-01/KD-02.",
                phan_loai=PhanLoaiLoiERP.DU_LIEU_KHONG_HOP_LE,
                ma_loi="STATIC_PRICE_OR_STOCK_ON_ITEM_FORBIDDEN",
                http_status=422,
                tx_rolled_back=True,
            )

        if float(payload.get("opening_stock") or 0) != 0:
            raise LoiTuChoiNghiepVuERP(
                "Không được truyền opening_stock khác 0 khi tạo/sửa sản phẩm qua REST; "
                "mọi nhập tồn phải đi qua post_stock_entry_atomic.",
                phan_loai=PhanLoaiLoiERP.KHONG_CO_QUYEN,
                ma_loi="OPENING_STOCK_VIA_REST_BLOCKED",
                http_status=403,
                tx_rolled_back=True,
            )

        if float(payload.get("standard_rate") or 0) != 0:
            raise LoiTuChoiNghiepVuERP(
                "Không truyền standard_rate trực tiếp trên Item; giá bán phải quản lý qua Item Price.",
                phan_loai=PhanLoaiLoiERP.DU_LIEU_KHONG_HOP_LE,
                ma_loi="ITEM_STANDARD_RATE_DIRECT_SET_FORBIDDEN",
                http_status=422,
                tx_rolled_back=True,
            )

        cho_phep = {
            "item_name",
            "item_group",
            "stock_uom",
            "brand",
            "description",
            "image",
            "disabled",
            "is_sales_item",
            "is_stock_item",
            "valuation_rate",
            *TRUONG_TU_VAN_SP10,
        }
        sach: dict[str, Any] = {}
        if la_tao_moi:
            ma = str(payload.get("item_code") or "").strip()
            ten = str(payload.get("item_name") or "").strip()
            nhom = str(payload.get("item_group") or "").strip()
            uom = str(payload.get("stock_uom") or "").strip()
            if not ma or not ten or not nhom or not uom:
                raise LoiTuChoiNghiepVuERP(
                    "Tạo sản phẩm bắt buộc đủ item_code, item_name, item_group và stock_uom.",
                    phan_loai=PhanLoaiLoiERP.DU_LIEU_KHONG_HOP_LE,
                    ma_loi="MISSING_REQUIRED_ITEM_FIELDS",
                    http_status=422,
                    tx_rolled_back=True,
                )
            sach["item_code"] = ma
            sach["is_stock_item"] = int(bool(payload.get("is_stock_item", 1)))
            sach["is_sales_item"] = int(bool(payload.get("is_sales_item", 1)))
            sach["opening_stock"] = 0
        else:
            if "item_code" in payload or "name" in payload:
                raise LoiTuChoiNghiepVuERP(
                    "Không được đổi mã định danh sản phẩm (item_code) sau khi tạo.",
                    phan_loai=PhanLoaiLoiERP.KHONG_CO_QUYEN,
                    ma_loi="MASTER_DESTRUCTIVE_WRITE_BLOCKED",
                    http_status=403,
                    tx_rolled_back=True,
                )

        for k, v in payload.items():
            if k in cho_phep and v is not None:
                sach[k] = v
        return sach

    async def tao_san_pham_v2(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        """Tạo sản phẩm mới qua Native REST (`SP-02`, `SP-10`), khóa `opening_stock=0`."""
        than = self._kiem_payload_ghi_item(payload, la_tao_moi=True)
        goi = await self._request_v2(
            "POST",
            "/api/resource/Item",
            ngu_canh=f"tạo sản phẩm {than['item_code']}",
            la_thao_tac_ghi=True,
            json_body=than,
        )
        return dict(goi.get("data") or {})

    async def cap_nhat_san_pham_v2(
        self,
        item_code: str,
        payload: Mapping[str, Any],
        *,
        expected_modified: str | None = None,
    ) -> dict[str, Any]:
        """Cập nhật thông tin thương mại & 6 trường tư vấn `SP-10` của sản phẩm (`SP-03`, `SP-10`).

        Khi truyền `expected_modified`, đối chiếu mốc cập nhật hiện hành của `Item` trước khi ghi
        để chặn ghi đè thay đổi đồng thời (`409 CONCURRENT_MODIFICATION_CONFLICT`).
        Các trường không nằm trong `payload` (bao gồm 6 trường `SP-10`) được Frappe giữ nguyên vẹn.
        """
        ma = (item_code or "").strip()
        if not ma:
            raise LoiTuChoiNghiepVuERP(
                "Thiếu mã sản phẩm (item_code) cần cập nhật.",
                phan_loai=PhanLoaiLoiERP.DU_LIEU_KHONG_HOP_LE,
                ma_loi="MISSING_ITEM_CODE",
                http_status=422,
                tx_rolled_back=True,
            )
        than = self._kiem_payload_ghi_item(payload, la_tao_moi=False)
        if not than:
            raise LoiTuChoiNghiepVuERP(
                "Không có trường hợp lệ nào để cập nhật sản phẩm.",
                phan_loai=PhanLoaiLoiERP.DU_LIEU_KHONG_HOP_LE,
                ma_loi="EMPTY_UPDATE_PAYLOAD",
                http_status=422,
                tx_rolled_back=True,
            )
        moc_ky_vong = (expected_modified or "").strip()
        if moc_ky_vong:
            goi_hien_tai = await self._request_v2(
                "GET",
                f"/api/resource/Item/{quote(ma, safe='')}",
                ngu_canh=f"kiểm tra phiên bản sản phẩm {ma} trước khi cập nhật",
                la_thao_tac_ghi=False,
            )
            doc_ht = goi_hien_tai.get("data")
            if not isinstance(doc_ht, Mapping):
                raise LoiTuChoiNghiepVuERP(
                    f"Không tìm thấy dữ liệu sản phẩm '{ma}'.",
                    phan_loai=PhanLoaiLoiERP.KHONG_TIM_THAY,
                    ma_loi="ITEM_NOT_FOUND",
                    http_status=404,
                    tx_rolled_back=True,
                )
            moc_hien_tai = str(doc_ht.get("modified") or "").strip()
            if moc_hien_tai != moc_ky_vong:
                raise LoiTuChoiNghiepVuERP(
                    f"Sản phẩm '{ma}' vừa được người khác cập nhật; vui lòng tải lại trước khi lưu.",
                    phan_loai=PhanLoaiLoiERP.REVISION_HOAC_TRANG_THAI_XUNG_DOT,
                    ma_loi="CONCURRENT_MODIFICATION_CONFLICT",
                    http_status=409,
                    tx_rolled_back=True,
                    du_lieu={
                        "item_code": ma,
                        "expected_modified": moc_ky_vong,
                        "current_modified": moc_hien_tai,
                    },
                )
        goi = await self._request_v2(
            "PUT",
            f"/api/resource/Item/{quote(ma, safe='')}",
            ngu_canh=f"cập nhật sản phẩm {ma}",
            la_thao_tac_ghi=True,
            json_body=than,
        )
        return dict(goi.get("data") or {})

    async def dat_trang_thai_ban_san_pham(
        self,
        item_code: str,
        *,
        ngung_ban: bool,
    ) -> dict[str, Any]:
        """Ngừng bán (`ngung_ban=True`) hoặc mở bán lại (`ngung_ban=False`) nguyên tử dưới khóa `tabItem -> tabBin`."""
        ma = (item_code or "").strip()
        if not ma:
            raise LoiTuChoiNghiepVuERP(
                "Thiếu mã sản phẩm (item_code).",
                phan_loai=PhanLoaiLoiERP.DU_LIEU_KHONG_HOP_LE,
                ma_loi="MISSING_ITEM_CODE",
                http_status=422,
                tx_rolled_back=True,
            )
        return await self._goi_rpc_cskh(
            "cskh_commerce.api.set_item_status_atomic",
            {"item_code": ma, "disabled": 1 if ngung_ban else 0},
            ngu_canh=f"đổi trạng thái bán sản phẩm {ma}",
            la_thao_tac_ghi=True,
        )

    # --- Danh mục (Item Group), Thương hiệu (chỉ đọc) & Tải ảnh (File) ---

    async def danh_sach_nhom_san_pham(
        self,
        *,
        tu_khoa: str = "",
        parent_item_group: str = "",
    ) -> list[dict[str, Any]]:
        """Đọc danh sách `Item Group` chuẩn ERPNext (`SP-07`)."""
        loc: list[list[Any]] = []
        if parent_item_group.strip():
            loc.append(["parent_item_group", "=", parent_item_group.strip()])
        if tu_khoa.strip():
            loc.append(["item_group_name", "like", f"%{tu_khoa.strip()}%"])
        goi = await self._request_v2(
            "GET",
            "/api/resource/Item Group",
            ngu_canh="đọc danh sách Item Group",
            la_thao_tac_ghi=False,
            params={
                "filters": json.dumps(loc),
                "fields": json.dumps(["name", "item_group_name", "parent_item_group", "is_group", "lft", "rgt"]),
                "order_by": "lft asc, name asc",
                "limit_page_length": "0",
            },
        )
        return [dict(r) for r in (goi.get("data") or []) if isinstance(r, Mapping)]

    async def cay_nhom_san_pham(self) -> list[dict[str, Any]]:
        """Dựng cây phân cấp danh mục từ NestedSet native của `Item Group` (`SP-07`)."""
        ds = await self.danh_sach_nhom_san_pham()
        nut_map: dict[str, dict[str, Any]] = {}
        for r in ds:
            ten = str(r.get("name") or "")
            if ten:
                nut_map[ten] = {**r, "children": []}
        goc: list[dict[str, Any]] = []
        for nut in nut_map.values():
            cha = str(nut.get("parent_item_group") or "")
            if cha and cha in nut_map and cha != nut["name"]:
                nut_map[cha]["children"].append(nut)
            else:
                goc.append(nut)
        return goc

    async def tao_nhom_san_pham(
        self,
        *,
        item_group_name: str,
        parent_item_group: str,
        is_group: bool = False,
    ) -> dict[str, Any]:
        """Tạo nhóm sản phẩm mới trên cây `Item Group` native ERPNext (`SP-07`), có kiểm tra cha hợp lệ."""
        ten = (item_group_name or "").strip()
        cha = (parent_item_group or "").strip()
        if not ten or not cha:
            raise LoiTuChoiNghiepVuERP(
                "Tạo Item Group bắt buộc có item_group_name và parent_item_group.",
                phan_loai=PhanLoaiLoiERP.DU_LIEU_KHONG_HOP_LE,
                ma_loi="MISSING_ITEM_GROUP_FIELDS",
                http_status=422,
                tx_rolled_back=True,
            )
        ds_nhom = await self.danh_sach_nhom_san_pham()
        map_nhom = {str(r.get("name") or ""): r for r in ds_nhom if r.get("name")}
        if ten in map_nhom:
            raise LoiTuChoiNghiepVuERP(
                f"Danh mục '{ten}' đã tồn tại trên ERPNext.",
                phan_loai=PhanLoaiLoiERP.REVISION_HOAC_TRANG_THAI_XUNG_DOT,
                ma_loi="DUPLICATE_ITEM_GROUP",
                http_status=409,
                tx_rolled_back=True,
            )
        nut_cha = map_nhom.get(cha)
        if nut_cha is None:
            raise LoiTuChoiNghiepVuERP(
                f"Danh mục cha '{cha}' không tồn tại.",
                phan_loai=PhanLoaiLoiERP.KHONG_TIM_THAY,
                ma_loi="PARENT_ITEM_GROUP_NOT_FOUND",
                http_status=404,
                tx_rolled_back=True,
            )
        if int(bool(nut_cha.get("is_group", 0))) != 1:
            raise LoiTuChoiNghiepVuERP(
                f"Danh mục cha '{cha}' không phải nhóm nhánh (is_group=0), không thể chứa danh mục con.",
                phan_loai=PhanLoaiLoiERP.DU_LIEU_KHONG_HOP_LE,
                ma_loi="INVALID_PARENT_NOT_GROUP",
                http_status=422,
                tx_rolled_back=True,
            )
        goi = await self._request_v2(
            "POST",
            "/api/resource/Item Group",
            ngu_canh=f"tạo nhóm sản phẩm {ten}",
            la_thao_tac_ghi=True,
            json_body={
                "item_group_name": ten,
                "parent_item_group": cha,
                "is_group": 1 if is_group else 0,
            },
        )
        return dict(goi.get("data") or {})

    async def cap_nhat_nhom_san_pham(
        self,
        name: str,
        payload: Mapping[str, Any],
    ) -> dict[str, Any]:
        """Cập nhật thông tin nhóm sản phẩm trong phạm vi Must (`parent_item_group`, `is_group`), chặn vòng lặp cây."""
        ma = (name or "").strip()
        if not ma:
            raise LoiTuChoiNghiepVuERP(
                "Thiếu định danh nhóm sản phẩm (Item Group name).",
                phan_loai=PhanLoaiLoiERP.DU_LIEU_KHONG_HOP_LE,
                ma_loi="MISSING_ITEM_GROUP_NAME",
                http_status=422,
                tx_rolled_back=True,
            )
        if "item_group_name" in payload and str(payload.get("item_group_name") or "").strip() not in ("", ma):
            raise LoiTuChoiNghiepVuERP(
                "Không hỗ trợ đổi tên định danh Item Group (OPS-01 chặn rename_doc để bảo toàn liên kết SKU & chính sách KM).",
                phan_loai=PhanLoaiLoiERP.KHONG_CO_QUYEN,
                ma_loi="OPS01_RENAME_BLOCKED",
                http_status=403,
                tx_rolled_back=True,
            )
        cho_phep = {"parent_item_group", "is_group"}
        than = {k: (1 if bool(v) else 0) if k == "is_group" else str(v or "").strip() for k, v in payload.items() if k in cho_phep}
        if not than:
            raise LoiTuChoiNghiepVuERP(
                "Không có trường hợp lệ để cập nhật Item Group.",
                phan_loai=PhanLoaiLoiERP.DU_LIEU_KHONG_HOP_LE,
                ma_loi="EMPTY_UPDATE_PAYLOAD",
                http_status=422,
                tx_rolled_back=True,
            )

        ds_nhom = await self.danh_sach_nhom_san_pham()
        map_nhom = {str(r.get("name") or ""): r for r in ds_nhom if r.get("name")}
        hien_tai = map_nhom.get(ma)
        if hien_tai is None:
            raise LoiTuChoiNghiepVuERP(
                f"Không tìm thấy danh mục '{ma}'.",
                phan_loai=PhanLoaiLoiERP.KHONG_TIM_THAY,
                ma_loi="ITEM_GROUP_NOT_FOUND",
                http_status=404,
                tx_rolled_back=True,
            )

        if "parent_item_group" in than:
            cha_moi = str(than["parent_item_group"])
            if not cha_moi:
                if str(hien_tai.get("parent_item_group") or "").strip():
                    raise LoiTuChoiNghiepVuERP(
                        "Không được xóa trống danh mục cha của một danh mục con.",
                        phan_loai=PhanLoaiLoiERP.DU_LIEU_KHONG_HOP_LE,
                        ma_loi="INVALID_PARENT_ITEM_GROUP",
                        http_status=422,
                        tx_rolled_back=True,
                    )
            else:
                if cha_moi == ma:
                    raise LoiTuChoiNghiepVuERP(
                        f"Không thể chọn chính danh mục '{ma}' làm danh mục cha.",
                        phan_loai=PhanLoaiLoiERP.DU_LIEU_KHONG_HOP_LE,
                        ma_loi="CATEGORY_CYCLE_DETECTED",
                        http_status=422,
                        tx_rolled_back=True,
                    )
                nut_cha = map_nhom.get(cha_moi)
                if nut_cha is None:
                    raise LoiTuChoiNghiepVuERP(
                        f"Danh mục cha '{cha_moi}' không tồn tại.",
                        phan_loai=PhanLoaiLoiERP.KHONG_TIM_THAY,
                        ma_loi="PARENT_ITEM_GROUP_NOT_FOUND",
                        http_status=404,
                        tx_rolled_back=True,
                    )
                if int(bool(nut_cha.get("is_group", 0))) != 1:
                    raise LoiTuChoiNghiepVuERP(
                        f"Danh mục cha '{cha_moi}' không phải nhóm nhánh (is_group=0).",
                        phan_loai=PhanLoaiLoiERP.DU_LIEU_KHONG_HOP_LE,
                        ma_loi="INVALID_PARENT_NOT_GROUP",
                        http_status=422,
                        tx_rolled_back=True,
                    )
                # Lần ngược chuỗi tổ tiên từ cha_moi để chặn tạo chu trình cha - con
                duyet = cha_moi
                da_qua: set[str] = set()
                while duyet and duyet not in da_qua:
                    if duyet == ma:
                        raise LoiTuChoiNghiepVuERP(
                            f"Không thể chuyển '{ma}' vào danh mục con cháu '{cha_moi}' (gây vòng lặp cây).",
                            phan_loai=PhanLoaiLoiERP.DU_LIEU_KHONG_HOP_LE,
                            ma_loi="CATEGORY_CYCLE_DETECTED",
                            http_status=422,
                            tx_rolled_back=True,
                        )
                    da_qua.add(duyet)
                    duyet = str((map_nhom.get(duyet) or {}).get("parent_item_group") or "").strip()

        if "is_group" in than and int(than["is_group"]) == 0:
            co_con = any(str(r.get("parent_item_group") or "") == ma for r in ds_nhom)
            if co_con:
                raise LoiTuChoiNghiepVuERP(
                    f"Không thể bỏ thuộc tính nhóm của '{ma}' khi danh mục này đang có danh mục con.",
                    phan_loai=PhanLoaiLoiERP.REVISION_HOAC_TRANG_THAI_XUNG_DOT,
                    ma_loi="CATEGORY_HAS_CHILDREN",
                    http_status=409,
                    tx_rolled_back=True,
                )

        goi = await self._request_v2(
            "PUT",
            f"/api/resource/Item%20Group/{quote(ma, safe='')}",
            ngu_canh=f"cập nhật nhóm sản phẩm {ma}",
            la_thao_tac_ghi=True,
            json_body=than,
        )
        return dict(goi.get("data") or {})

    async def danh_sach_don_vi_tinh(
        self,
        *,
        tu_khoa: str = "",
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        """Đọc danh sách đơn vị tính `UOM` đang bật từ ERPNext (0 hardcode trên form sản phẩm)."""
        loc: list[list[Any]] = [["enabled", "=", 1]]
        if tu_khoa.strip():
            loc.append(["name", "like", f"%{tu_khoa.strip()}%"])
        goi = await self._request_v2(
            "GET",
            "/api/resource/UOM",
            ngu_canh="đọc danh sách đơn vị tính UOM",
            la_thao_tac_ghi=False,
            params={
                "filters": json.dumps(loc),
                "fields": json.dumps(["name", "uom_name", "enabled", "must_be_whole_number"]),
                "order_by": "name asc",
                "limit_page_length": str(max(1, min(limit, 200))),
            },
        )
        return [dict(r) for r in (goi.get("data") or []) if isinstance(r, Mapping)]

    async def tai_noi_dung_anh_san_pham(self, file_url: str) -> tuple[bytes, str]:
        """Đọc nhị phân ảnh công khai `/files/...` của sản phẩm từ ERPNext để proxy qua FastAPI (0 lộ secret/host)."""
        duong = (file_url or "").strip()
        if (
            not duong.startswith("/files/")
            or ".." in duong
            or "\\" in duong
            or "\x00" in duong
            or duong.startswith("//")
        ):
            raise LoiTuChoiNghiepVuERP(
                "Đường dẫn ảnh sản phẩm không hợp lệ hoặc không thuộc thư mục /files/.",
                phan_loai=PhanLoaiLoiERP.DU_LIEU_KHONG_HOP_LE,
                ma_loi="INVALID_PRODUCT_IMAGE_PATH",
                http_status=422,
                tx_rolled_back=True,
            )
        duoi = PurePosixPath(duong).suffix.lower()
        mime_mac_dinh = DINH_DANG_ANH_CHO_PHEP.get(duoi)
        if mime_mac_dinh is None:
            raise LoiTuChoiNghiepVuERP(
                f"Đuôi tệp ảnh '{duoi or '(trống)'}' không được hỗ trợ hiển thị.",
                phan_loai=PhanLoaiLoiERP.DU_LIEU_KHONG_HOP_LE,
                ma_loi="UNSUPPORTED_IMAGE_EXTENSION",
                http_status=422,
                tx_rolled_back=True,
            )
        try:
            res = await self._client.get(
                duong,
                headers=dict(self._headers),
                timeout=self._timeout_theo_loai(la_thao_tac_ghi=False),
            )
        except (httpx.HTTPError, asyncio.TimeoutError) as exc:
            raise chuyen_loi_mang_erp(
                exc,
                ngu_canh=f"tải ảnh sản phẩm {duong}",
                la_thao_tac_ghi=False,
            ) from exc
        if res.status_code == 404:
            raise LoiTuChoiNghiepVuERP(
                "Không tìm thấy tệp ảnh sản phẩm trên ERPNext.",
                phan_loai=PhanLoaiLoiERP.KHONG_TIM_THAY,
                ma_loi="PRODUCT_IMAGE_NOT_FOUND",
                http_status=404,
                tx_rolled_back=True,
            )
        if res.status_code >= 400:
            raise LoiPhanLoaiERP(
                f"ERPNext trả mã {res.status_code} khi đọc ảnh sản phẩm.",
                phan_loai=PhanLoaiLoiERP.LOI_KET_NOI_HOAC_HE_THONG,
                ma_loi=f"ERPNEXT_IMAGE_HTTP_{res.status_code}",
                http_status=503,
            )
        noi_dung = res.content
        if not noi_dung or len(noi_dung) > DUNG_LUONG_ANH_TOI_DA_BYTES:
            raise LoiTuChoiNghiepVuERP(
                "Nội dung ảnh sản phẩm rỗng hoặc vượt kích thước an toàn.",
                phan_loai=PhanLoaiLoiERP.DU_LIEU_KHONG_HOP_LE,
                ma_loi="INVALID_IMAGE_CONTENT",
                http_status=422,
                tx_rolled_back=True,
            )
        return noi_dung, mime_mac_dinh

    async def danh_sach_thuong_hieu(
        self,
        *,
        tu_khoa: str = "",
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        """Chỉ đọc danh sách `Brand` hiện có phục vụ tìm kiếm/lọc sản phẩm (không mở CRUD thương hiệu)."""
        loc: list[list[Any]] = []
        if tu_khoa.strip():
            loc.append(["brand", "like", f"%{tu_khoa.strip()}%"])
        goi = await self._request_v2(
            "GET",
            "/api/resource/Brand",
            ngu_canh="đọc danh sách thương hiệu Brand",
            la_thao_tac_ghi=False,
            params={
                "filters": json.dumps(loc),
                "fields": json.dumps(["name", "brand", "description"]),
                "order_by": "name asc",
                "limit_page_length": str(max(1, min(limit, 200))),
            },
        )
        return [dict(r) for r in (goi.get("data") or []) if isinstance(r, Mapping)]

    async def tai_anh_san_pham(
        self,
        item_code: str,
        *,
        ten_tep: str,
        noi_dung: bytes | bytearray,
        la_rieng_tu: bool = False,
        gan_anh_dai_dien: bool = True,
        dung_luong_toi_da_bytes: int = DUNG_LUONG_ANH_TOI_DA_BYTES,
    ) -> dict[str, Any]:
        """Tải ảnh sản phẩm qua cơ chế `File` native ERPNext (`/api/method/upload_file`) có kiểm tra an toàn."""
        ma = (item_code or "").strip()
        if not ma:
            raise LoiTuChoiNghiepVuERP(
                "Thiếu mã sản phẩm (item_code) khi tải ảnh.",
                phan_loai=PhanLoaiLoiERP.DU_LIEU_KHONG_HOP_LE,
                ma_loi="MISSING_ITEM_CODE",
                http_status=422,
                tx_rolled_back=True,
            )

        ten_sach, mime_chuan = _kiem_ten_va_noi_dung_anh(
            ten_tep,
            noi_dung,
            dung_luong_toi_da_bytes=dung_luong_toi_da_bytes,
        )

        # Kiểm tra sản phẩm tồn tại trước khi đính kèm tệp lên ERPNext
        await self._request_v2(
            "GET",
            f"/api/resource/Item/{quote(ma, safe='')}",
            ngu_canh=f"kiểm tra sản phẩm {ma} trước khi tải ảnh",
            la_thao_tac_ghi=False,
        )

        goi = await self._request_v2(
            "POST",
            "/api/method/upload_file",
            ngu_canh=f"tải ảnh sản phẩm {ma}",
            la_thao_tac_ghi=True,
            data={
                "doctype": "Item",
                "docname": ma,
                "is_private": "1" if la_rieng_tu else "0",
            },
            files={"file": (ten_sach, bytes(noi_dung), mime_chuan)},
        )
        msg = goi.get("message")
        if not isinstance(msg, Mapping) or not msg.get("file_url"):
            raise LoiPhanLoaiERP(
                f"ERPNext không trả về file_url sau khi tải ảnh cho {ma}.",
                phan_loai=PhanLoaiLoiERP.LOI_KET_NOI_HOAC_HE_THONG,
                ma_loi="UPLOAD_FILE_MISSING_URL",
                http_status=500,
            )

        file_url = str(msg["file_url"])
        if gan_anh_dai_dien and not la_rieng_tu:
            await self.cap_nhat_san_pham_v2(ma, {"image": file_url})

        return {
            "ok": True,
            "item_code": ma,
            "file_name": str(msg.get("file_name") or ten_sach),
            "file_url": file_url,
            "is_private": int(bool(msg.get("is_private", 1 if la_rieng_tu else 0))),
            "file_doc_name": str(msg.get("name") or ""),
        }

    # --- Giá bán (Item Price — nguyên VND, hiệu lực theo Asia/Ho_Chi_Minh, khóa chung) ---

    async def doc_gia_hieu_luc(
        self,
        item_code: str,
        *,
        price_list: str | None = None,
        ngay_vn: str | None = None,
    ) -> Gia | None:
        """Đọc giá bán lẻ hiệu lực trực tiếp từ ERPNext (0 cache, 0 trả `0đ` giả khi thiếu giá)."""
        ma = (item_code or "").strip()
        if not ma:
            raise LoiTuChoiNghiepVuERP(
                "Thiếu mã sản phẩm (item_code) khi tra giá.",
                phan_loai=PhanLoaiLoiERP.DU_LIEU_KHONG_HOP_LE,
                ma_loi="MISSING_ITEM_CODE",
                http_status=422,
                tx_rolled_back=True,
            )
        bang_gia = (price_list or self._pricelist).strip()
        goi = await self._request_v2(
            "GET",
            "/api/resource/Item Price",
            ngu_canh=f"đọc giá hiệu lực của {ma}",
            la_thao_tac_ghi=False,
            params={
                "filters": json.dumps(
                    [
                        ["item_code", "=", ma],
                        ["price_list", "=", bang_gia],
                        ["selling", "=", 1],
                    ]
                ),
                "fields": json.dumps(TRUONG_GIA_V2),
                "limit_page_length": "0",
            },
        )
        rows = [r for r in (goi.get("data") or []) if isinstance(r, Mapping)]
        return chon_ban_ghi_gia_hieu_luc(
            rows,
            ngay_vn=ngay_vn,
            mac_dinh_pricelist=bang_gia,
        )

    async def luu_gia_ban_nguyen_tu(
        self,
        item_code: str,
        gia_ban_vnd: int | Decimal | str,
        *,
        price_list: str | None = None,
        currency: str = "VND",
    ) -> dict[str, Any]:
        """Tạo/cập nhật `Item Price` nguyên VND qua Thin RPC `set_item_price_atomic` (khóa chung chống tạo trùng)."""
        ma = (item_code or "").strip()
        if not ma:
            raise LoiTuChoiNghiepVuERP(
                "Thiếu mã sản phẩm (item_code) khi lưu giá bán.",
                phan_loai=PhanLoaiLoiERP.DU_LIEU_KHONG_HOP_LE,
                ma_loi="MISSING_ITEM_CODE",
                http_status=422,
                tx_rolled_back=True,
            )
        don_vi = (currency or "VND").strip().upper()
        if don_vi != "VND":
            raise LoiTuChoiNghiepVuERP(
                f"Phạm vi Must chỉ hỗ trợ bảng giá bán lẻ VND (nhận '{don_vi}').",
                phan_loai=PhanLoaiLoiERP.DU_LIEU_KHONG_HOP_LE,
                ma_loi="UNSUPPORTED_CURRENCY",
                http_status=422,
                tx_rolled_back=True,
            )
        muc_gia = kiem_gia_nguyen_vnd(gia_ban_vnd, ten_truong="price_list_rate")
        bang_gia = (price_list or self._pricelist).strip()
        return await self._goi_rpc_cskh(
            "cskh_commerce.api.set_item_price_atomic",
            {
                "item_code": ma,
                "price_list": bang_gia,
                "price_list_rate": muc_gia,
                "currency": "VND",
                "selling": 1,
            },
            ngu_canh=f"lưu giá bán nguyên tử cho {ma}",
            la_thao_tac_ghi=True,
        )

    # --- Đọc dữ liệu kho & chứng từ (Warehouse, Bin, SLE, SRE, Sales Order) ---

    async def danh_sach_kho(
        self,
        *,
        company: str | None = None,
        chi_kho_la: bool = True,
    ) -> list[dict[str, Any]]:
        """Đọc danh sách `Warehouse` trên ERPNext (`TK-01`, chỉ đọc)."""
        loc: list[list[Any]] = [["disabled", "=", 0]]
        if chi_kho_la:
            loc.append(["is_group", "=", 0])
        if company and company.strip():
            loc.append(["company", "=", company.strip()])
        goi = await self._request_v2(
            "GET",
            "/api/resource/Warehouse",
            ngu_canh="đọc danh sách kho Warehouse",
            la_thao_tac_ghi=False,
            params={
                "filters": json.dumps(loc),
                "fields": json.dumps(["name", "warehouse_name", "company", "is_group", "disabled", "parent_warehouse"]),
                "order_by": "name asc",
                "limit_page_length": "0",
            },
        )
        return [dict(r) for r in (goi.get("data") or []) if isinstance(r, Mapping)]

    async def doc_bin_chi_tiet(
        self,
        item_code: str,
        *,
        warehouse: str | None = None,
    ) -> dict[str, Any] | None:
        """Đọc bản ghi `Bin` thô (trả `None` nếu SKU chưa từng phát sinh `Bin` tại kho)."""
        ma = (item_code or "").strip()
        kho = (warehouse or self._ma_kho).strip()
        goi = await self._request_v2(
            "GET",
            "/api/resource/Bin",
            ngu_canh=f"đọc Bin ({ma}, {kho})",
            la_thao_tac_ghi=False,
            params={
                "filters": json.dumps([["item_code", "=", ma], ["warehouse", "=", kho]]),
                "fields": json.dumps(TRUONG_BIN_V2),
                "limit_page_length": "1",
            },
        )
        ds = goi.get("data") or []
        return dict(ds[0]) if ds and isinstance(ds[0], Mapping) else None

    async def lich_su_bien_dong_kho_sle(
        self,
        *,
        item_code: str = "",
        warehouse: str = "",
        voucher_type: str = "",
        voucher_no: str = "",
        tu_ngay: str = "",
        den_ngay: str = "",
        limit: int = 50,
        offset: int = 0,
    ) -> dict[str, Any]:
        """Tra cứu lịch sử biến động kho `Stock Ledger Entry` có phân trang (`TK-11`)."""
        loc: list[list[Any]] = [["is_cancelled", "=", 0]]
        if item_code.strip():
            loc.append(["item_code", "=", item_code.strip()])
        if warehouse.strip():
            loc.append(["warehouse", "=", warehouse.strip()])
        if voucher_type.strip():
            loc.append(["voucher_type", "=", voucher_type.strip()])
        if voucher_no.strip():
            loc.append(["voucher_no", "=", voucher_no.strip()])
        if tu_ngay.strip():
            loc.append(["posting_date", ">=", tu_ngay.strip()])
        if den_ngay.strip():
            loc.append(["posting_date", "<=", den_ngay.strip()])

        truong = [
            "name",
            "item_code",
            "warehouse",
            "actual_qty",
            "qty_after_transaction",
            "voucher_type",
            "voucher_no",
            "posting_date",
            "posting_time",
            "posting_datetime",
            "creation",
        ]
        goi = await self._request_v2(
            "GET",
            "/api/resource/Stock Ledger Entry",
            ngu_canh="tra cứu lịch sử biến động kho SLE",
            la_thao_tac_ghi=False,
            params={
                "filters": json.dumps(loc),
                "fields": json.dumps(truong),
                "order_by": "posting_datetime desc, creation desc",
                "limit_start": str(max(0, offset)),
                "limit_page_length": str(max(1, min(limit, 200))),
            },
        )
        entries = [dict(r) for r in (goi.get("data") or []) if isinstance(r, Mapping)]
        return {
            "entries": entries,
            "limit": max(1, min(limit, 200)),
            "offset": max(0, offset),
        }

    async def danh_sach_giu_hang_sre(
        self,
        *,
        item_code: str = "",
        warehouse: str = "",
        sales_order: str = "",
        chi_dang_hieu_luc: bool = True,
    ) -> list[dict[str, Any]]:
        """Đọc danh sách chứng từ giữ hàng `Stock Reservation Entry` (`TK-03`)."""
        loc: list[list[Any]] = [["docstatus", "=", 1]]
        if chi_dang_hieu_luc:
            loc.append(["status", "not in", ["Delivered", "Cancelled"]])
        if item_code.strip():
            loc.append(["item_code", "=", item_code.strip()])
        if warehouse.strip():
            loc.append(["warehouse", "=", warehouse.strip()])
        if sales_order.strip():
            loc.append(["voucher_no", "=", sales_order.strip()])
        truong = [
            "name",
            "item_code",
            "warehouse",
            "voucher_type",
            "voucher_no",
            "reserved_qty",
            "delivered_qty",
            "status",
            "creation",
            "modified",
        ]
        goi = await self._request_v2(
            "GET",
            "/api/resource/Stock Reservation Entry",
            ngu_canh="đọc danh sách giữ hàng SRE",
            la_thao_tac_ghi=False,
            params={
                "filters": json.dumps(loc),
                "fields": json.dumps(truong),
                "order_by": "creation asc",
                "limit_page_length": "0",
            },
        )
        return [dict(r) for r in (goi.get("data") or []) if isinstance(r, Mapping)]

    async def chi_tiet_don_hang_erp_v2(
        self,
        ma_don_hoac_so_name: str,
    ) -> dict[str, Any]:
        """Tra cứu chi tiết `Sales Order` kèm `Delivery Note`, `Return Delivery Note` và `SRE` liên quan (`DH-03`)."""
        ma = (ma_don_hoac_so_name or "").strip()
        if not ma:
            raise LoiTuChoiNghiepVuERP(
                "Thiếu mã Sales Order hoặc cskh_order_id cần tra cứu.",
                phan_loai=PhanLoaiLoiERP.DU_LIEU_KHONG_HOP_LE,
                ma_loi="MISSING_ORDER_ID",
                http_status=422,
                tx_rolled_back=True,
            )

        so_name = ma
        try:
            goi_so = await self._request_v2(
                "GET",
                f"/api/resource/Sales%20Order/{quote(so_name, safe='')}",
                ngu_canh=f"đọc Sales Order {so_name}",
                la_thao_tac_ghi=False,
            )
            so_doc = dict(goi_so.get("data") or {})
        except LoiTuChoiNghiepVuERP as exc:
            if exc.phan_loai != PhanLoaiLoiERP.KHONG_TIM_THAY:
                raise
            # Cho phép tra theo custom_cskh_order_id (ưu tiên bản ghi đang hiệu lực docstatus=1 trước)
            tim = await self._request_v2(
                "GET",
                "/api/resource/Sales Order",
                ngu_canh=f"tìm Sales Order theo cskh_order_id={ma}",
                la_thao_tac_ghi=False,
                params={
                    "filters": json.dumps([["custom_cskh_order_id", "=", ma]]),
                    "fields": json.dumps(["name", "docstatus", "creation"]),
                    "order_by": "docstatus asc, creation desc",
                    "limit_page_length": "5",
                },
            )
            ung_vien = [r for r in (tim.get("data") or []) if isinstance(r, Mapping) and r.get("name")]
            if not ung_vien:
                raise LoiTuChoiNghiepVuERP(
                    f"Không tìm thấy Sales Order cho mã '{ma}'.",
                    phan_loai=PhanLoaiLoiERP.KHONG_TIM_THAY,
                    ma_loi="SALES_ORDER_NOT_FOUND",
                    http_status=404,
                    tx_rolled_back=True,
                ) from exc
            so_name = str(ung_vien[0]["name"])
            goi_so = await self._request_v2(
                "GET",
                f"/api/resource/Sales%20Order/{quote(so_name, safe='')}",
                ngu_canh=f"đọc Sales Order {so_name}",
                la_thao_tac_ghi=False,
            )
            so_doc = dict(goi_so.get("data") or {})

        goi_dn = await self._request_v2(
            "GET",
            "/api/resource/Delivery Note",
            ngu_canh=f"đọc Delivery Note liên kết với {so_name}",
            la_thao_tac_ghi=False,
            params={
                "filters": json.dumps(
                    [
                        ["Delivery Note Item", "against_sales_order", "=", so_name],
                        ["docstatus", "=", 1],
                    ]
                ),
                "fields": json.dumps(
                    [
                        "name",
                        "status",
                        "is_return",
                        "return_against",
                        "posting_date",
                        "grand_total",
                        "custom_cskh_order_id",
                        "custom_cskh_return_request_id",
                    ]
                ),
                "limit_page_length": "0",
            },
        )
        # Lọc trùng tên Delivery Note khi đơn có nhiều dòng hàng cùng trỏ về against_sales_order
        # (không truyền order_by="creation asc" trên query join child table vì MariaDB báo mơ hồ cột creation).
        seen_dn: set[str] = set()
        delivery_notes: list[dict[str, Any]] = []
        return_delivery_notes: list[dict[str, Any]] = []
        ds_dn_tho = [
            dict(dn)
            for dn in (goi_dn.get("data") or [])
            if isinstance(dn, Mapping) and dn.get("name")
        ]
        ds_dn_tho.sort(key=lambda r: (str(r.get("posting_date") or ""), str(r.get("name") or "")))
        for dn in ds_dn_tho:
            dn_name = str(dn["name"])
            if dn_name in seen_dn:
                continue
            seen_dn.add(dn_name)
            if int(bool(dn.get("is_return", 0))) == 1:
                return_delivery_notes.append(dn)
            else:
                delivery_notes.append(dn)

        sres = await self.danh_sach_giu_hang_sre(sales_order=so_name, chi_dang_hieu_luc=False)
        return {
            "sales_order": so_doc,
            "delivery_notes": delivery_notes,
            "return_delivery_notes": return_delivery_notes,
            "stock_reservations": sres,
        }

    # ------------------------------------------------------------------
    #  3.3. Custom RPC khuyến mãi & sổ cái Voucher (`cskh_commerce.promo_rpc.*`)
    # ------------------------------------------------------------------

    async def create_promotion_policy(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        if not str(payload.get("idempotency_key") or "").strip():
            raise LoiTuChoiNghiepVuERP(
                "Thiếu idempotency_key khi tạo chính sách khuyến mãi.",
                phan_loai=PhanLoaiLoiERP.DU_LIEU_KHONG_HOP_LE,
                ma_loi="MISSING_IDEMPOTENCY_KEY",
                http_status=422,
                tx_rolled_back=True,
            )
        return await self._goi_rpc_cskh(
            "cskh_commerce.promo_rpc.create_promotion_policy",
            payload,
            ngu_canh="tạo chính sách khuyến mãi",
            la_thao_tac_ghi=True,
            gan_client_hash=True,
        )

    async def update_promotion_policy(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        if not str(payload.get("idempotency_key") or "").strip():
            raise LoiTuChoiNghiepVuERP(
                "Thiếu idempotency_key khi cập nhật chính sách khuyến mãi.",
                phan_loai=PhanLoaiLoiERP.DU_LIEU_KHONG_HOP_LE,
                ma_loi="MISSING_IDEMPOTENCY_KEY",
                http_status=422,
                tx_rolled_back=True,
            )
        return await self._goi_rpc_cskh(
            "cskh_commerce.promo_rpc.update_promotion_policy",
            payload,
            ngu_canh="cập nhật chính sách khuyến mãi",
            la_thao_tac_ghi=True,
            gan_client_hash=True,
        )

    async def set_promotion_policy_status(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        if not str(payload.get("idempotency_key") or "").strip():
            raise LoiTuChoiNghiepVuERP(
                "Thiếu idempotency_key khi đổi trạng thái chính sách khuyến mãi.",
                phan_loai=PhanLoaiLoiERP.DU_LIEU_KHONG_HOP_LE,
                ma_loi="MISSING_IDEMPOTENCY_KEY",
                http_status=422,
                tx_rolled_back=True,
            )
        return await self._goi_rpc_cskh(
            "cskh_commerce.promo_rpc.set_promotion_policy_status",
            payload,
            ngu_canh="đổi trạng thái chính sách khuyến mãi",
            la_thao_tac_ghi=True,
            gan_client_hash=True,
        )

    async def get_promotion_policy(self, policy_code: str) -> dict[str, Any]:
        ma = (policy_code or "").strip()
        if not ma:
            raise LoiTuChoiNghiepVuERP(
                "Thiếu policy_code cần tra cứu.",
                phan_loai=PhanLoaiLoiERP.DU_LIEU_KHONG_HOP_LE,
                ma_loi="MISSING_POLICY_CODE",
                http_status=422,
                tx_rolled_back=True,
            )
        return await self._goi_rpc_cskh(
            "cskh_commerce.promo_rpc.get_promotion_policy",
            {"policy_code": ma},
            ngu_canh=f"tra cứu chính sách khuyến mãi {ma}",
            la_thao_tac_ghi=False,
            http_method="GET",
        )

    async def list_promotion_policies(
        self,
        payload: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        return await self._goi_rpc_cskh(
            "cskh_commerce.promo_rpc.list_promotion_policies",
            payload or {},
            ngu_canh="đọc danh sách chính sách khuyến mãi",
            la_thao_tac_ghi=False,
        )

    async def sync_coupon_usage_contact_merge(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        if not str(payload.get("idempotency_key") or "").strip():
            raise LoiTuChoiNghiepVuERP(
                "Thiếu idempotency_key khi đồng bộ sổ cái voucher sau gộp/tách khách hàng.",
                phan_loai=PhanLoaiLoiERP.DU_LIEU_KHONG_HOP_LE,
                ma_loi="MISSING_IDEMPOTENCY_KEY",
                http_status=422,
                tx_rolled_back=True,
            )
        return await self._goi_rpc_cskh(
            "cskh_commerce.promo_rpc.sync_coupon_usage_contact_merge",
            payload,
            ngu_canh="đồng bộ lượt dùng voucher theo C360",
            la_thao_tac_ghi=True,
            gan_client_hash=True,
        )

    async def reconcile_coupon_usage(self, policy_prefix: str = "") -> dict[str, Any]:
        return await self._goi_rpc_cskh(
            "cskh_commerce.promo_rpc.reconcile_coupon_usage",
            {"policy_prefix": (policy_prefix or "").strip()},
            ngu_canh="đối soát sổ cái voucher",
            la_thao_tac_ghi=False,
            http_method="GET",
        )

    # ------------------------------------------------------------------
    #  3.4. Custom RPC đơn hàng (`cskh_commerce.order_rpc.*`)
    # ------------------------------------------------------------------

    def _bo_sung_ngu_canh_kho_gia_don(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        """Điền kho bán hàng & bảng giá từ cấu hình Adapter nếu caller chưa chỉ định (0 hardcode)."""
        than = dict(payload)
        if not str(than.get("warehouse") or "").strip():
            than["warehouse"] = self._ma_kho
        if not str(than.get("price_list") or "").strip():
            than["price_list"] = self._pricelist
        if self._company and not str(than.get("company") or "").strip():
            than["company"] = self._company
        return than

    async def quote_order(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        """Báo giá stateless trực tiếp từ ERPNext (`INV-01`, `INV-18`: 0 cache, 0 tự tính giá tại Adapter)."""
        chan_tham_so_gia_uu_dai_khong_tin_cay(
            payload,
            ngu_canh="quote_order",
            cho_phep_override_da_duyet=bool(payload.get("override_approval_id")),
        )
        than = self._bo_sung_ngu_canh_kho_gia_don(payload)
        kq = await self._goi_rpc_cskh(
            "cskh_commerce.order_rpc.quote_order",
            than,
            ngu_canh="báo giá đơn hàng quote_order",
            la_thao_tac_ghi=False,
        )
        quote_obj = kq.get("quote")
        if isinstance(quote_obj, Mapping) and "quote_hash" in quote_obj and "quote_hash" not in kq:
            kq["quote_hash"] = quote_obj["quote_hash"]
        return kq

    async def confirm_sales_order_atomic(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        """Xác nhận đơn hàng nguyên tử kèm `SRE` & `CSKH Coupon Usage` (`INV-03`, `INV-04`, `INV-05`, `INV-13`)."""
        chan_tham_so_gia_uu_dai_khong_tin_cay(
            payload,
            ngu_canh="confirm_sales_order_atomic",
            cho_phep_override_da_duyet=bool(payload.get("override_approval_id")),
        )
        for bat_buoc in (
            "idempotency_key",
            "cskh_order_id",
            "cskh_contact_id",
            "customer",
            "expected_quote_hash",
        ):
            if not str(payload.get(bat_buoc) or "").strip():
                raise LoiTuChoiNghiepVuERP(
                    f"Thiếu trường bắt buộc '{bat_buoc}' khi xác nhận đơn hàng.",
                    phan_loai=PhanLoaiLoiERP.DU_LIEU_KHONG_HOP_LE,
                    ma_loi=f"MISSING_{bat_buoc.upper()}",
                    http_status=422,
                    tx_rolled_back=True,
                )
        than = self._bo_sung_ngu_canh_kho_gia_don(payload)
        return await self._goi_rpc_cskh(
            "cskh_commerce.order_rpc.confirm_sales_order_atomic",
            than,
            ngu_canh=f"xác nhận đơn hàng {than['cskh_order_id']}",
            la_thao_tac_ghi=True,
            gan_client_hash=True,
        )

    async def amend_sales_order_atomic(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        """Sửa đơn hàng 3 nhánh trước bàn giao với `expected_revision` (`INV-06`, `OPEN-03`, `OPEN-09`)."""
        chan_tham_so_gia_uu_dai_khong_tin_cay(
            payload,
            ngu_canh="amend_sales_order_atomic",
            cho_phep_override_da_duyet=bool(payload.get("override_approval_id")),
        )
        for bat_buoc in ("idempotency_key", "cskh_order_id"):
            if not str(payload.get(bat_buoc) or "").strip():
                raise LoiTuChoiNghiepVuERP(
                    f"Thiếu trường bắt buộc '{bat_buoc}' khi sửa đơn hàng.",
                    phan_loai=PhanLoaiLoiERP.DU_LIEU_KHONG_HOP_LE,
                    ma_loi=f"MISSING_{bat_buoc.upper()}",
                    http_status=422,
                    tx_rolled_back=True,
                )
        if payload.get("expected_revision") is None:
            raise LoiTuChoiNghiepVuERP(
                "Thiếu expected_revision khi sửa đơn hàng.",
                phan_loai=PhanLoaiLoiERP.DU_LIEU_KHONG_HOP_LE,
                ma_loi="MISSING_EXPECTED_REVISION",
                http_status=422,
                tx_rolled_back=True,
            )
        than = self._bo_sung_ngu_canh_kho_gia_don(payload)
        return await self._goi_rpc_cskh(
            "cskh_commerce.order_rpc.amend_sales_order_atomic",
            than,
            ngu_canh=f"sửa đơn hàng {than['cskh_order_id']}",
            la_thao_tac_ghi=True,
            gan_client_hash=True,
        )

    async def cancel_sales_order_atomic(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        """Hủy đơn trước bàn giao, giải phóng `SRE` và hoàn lượt voucher (`INV-07`, `INV-08`)."""
        for bat_buoc in ("idempotency_key", "cskh_order_id"):
            if not str(payload.get(bat_buoc) or "").strip():
                raise LoiTuChoiNghiepVuERP(
                    f"Thiếu trường bắt buộc '{bat_buoc}' khi hủy đơn hàng.",
                    phan_loai=PhanLoaiLoiERP.DU_LIEU_KHONG_HOP_LE,
                    ma_loi=f"MISSING_{bat_buoc.upper()}",
                    http_status=422,
                    tx_rolled_back=True,
                )
        if payload.get("expected_revision") is None:
            raise LoiTuChoiNghiepVuERP(
                "Thiếu expected_revision khi hủy đơn hàng.",
                phan_loai=PhanLoaiLoiERP.DU_LIEU_KHONG_HOP_LE,
                ma_loi="MISSING_EXPECTED_REVISION",
                http_status=422,
                tx_rolled_back=True,
            )
        return await self._goi_rpc_cskh(
            "cskh_commerce.order_rpc.cancel_sales_order_atomic",
            payload,
            ngu_canh=f"hủy đơn hàng {payload['cskh_order_id']}",
            la_thao_tac_ghi=True,
            gan_client_hash=True,
        )

    # ------------------------------------------------------------------
    #  3.5. Custom RPC kho (`cskh_commerce.inventory_rpc.*`)
    # ------------------------------------------------------------------

    async def get_sellable_stock(
        self,
        item_code: str,
        *,
        warehouse: str | None = None,
        company: str | None = None,
    ) -> dict[str, Any]:
        """Tra cứu 3 chỉ số tồn chuẩn (`actual_qty`, `reserved_stock`, `available_for_sale`) + `Stock Hold`."""
        ma = (item_code or "").strip()
        if not ma:
            raise LoiTuChoiNghiepVuERP(
                "Thiếu mã sản phẩm (item_code) khi tra cứu tồn khả dụng.",
                phan_loai=PhanLoaiLoiERP.DU_LIEU_KHONG_HOP_LE,
                ma_loi="MISSING_ITEM_CODE",
                http_status=422,
                tx_rolled_back=True,
            )
        tham_so: dict[str, Any] = {
            "item_code": ma,
            "warehouse": (warehouse or self._ma_kho).strip(),
        }
        cty = (company or self._company).strip()
        if cty:
            tham_so["company"] = cty
        return await self._goi_rpc_cskh(
            "cskh_commerce.inventory_rpc.get_sellable_stock",
            tham_so,
            ngu_canh=f"tra cứu tồn bán được ({ma}, {tham_so['warehouse']})",
            la_thao_tac_ghi=False,
            http_method="GET",
        )

    async def post_stock_entry_atomic(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        """Lập phiếu nhập/xuất/chuyển kho nguyên tử qua `Stock Entry` chuẩn ERPNext."""
        if not str(payload.get("idempotency_key") or "").strip():
            raise LoiTuChoiNghiepVuERP(
                "Thiếu idempotency_key khi lập phiếu kho.",
                phan_loai=PhanLoaiLoiERP.DU_LIEU_KHONG_HOP_LE,
                ma_loi="MISSING_IDEMPOTENCY_KEY",
                http_status=422,
                tx_rolled_back=True,
            )
        than = dict(payload)
        if self._company and not str(than.get("company") or "").strip():
            than["company"] = self._company
        return await self._goi_rpc_cskh(
            "cskh_commerce.inventory_rpc.post_stock_entry_atomic",
            than,
            ngu_canh="lập phiếu kho post_stock_entry_atomic",
            la_thao_tac_ghi=True,
            gan_client_hash=True,
        )

    async def deliver_order_atomic(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        """Xuất kho bàn giao `Delivery Note` nguyên tử (`INV-09`).

        Bất biến Mục 3.5: Adapter KHÔNG tự điền `handoff_verified=True` hay bằng chứng
        bàn giao nếu tầng dịch vụ có thẩm quyền chưa truyền vào.
        """
        for bat_buoc in ("idempotency_key", "cskh_order_id"):
            if not str(payload.get(bat_buoc) or "").strip():
                raise LoiTuChoiNghiepVuERP(
                    f"Thiếu '{bat_buoc}' khi xuất kho bàn giao đơn.",
                    phan_loai=PhanLoaiLoiERP.DU_LIEU_KHONG_HOP_LE,
                    ma_loi=f"MISSING_{bat_buoc.upper()}",
                    http_status=422,
                    tx_rolled_back=True,
                )
        if payload.get("handoff_verified") is not True:
            raise LoiTuChoiNghiepVuERP(
                "Adapter từ chối tự xác nhận bàn giao: tầng dịch vụ phải truyền tường minh "
                "handoff_verified=True kèm bằng chứng bàn giao hợp lệ.",
                phan_loai=PhanLoaiLoiERP.DU_LIEU_KHONG_HOP_LE,
                ma_loi="HANDOFF_VERIFICATION_REQUIRED",
                http_status=422,
                tx_rolled_back=True,
            )
        return await self._goi_rpc_cskh(
            "cskh_commerce.inventory_rpc.deliver_order_atomic",
            payload,
            ngu_canh=f"xuất kho bàn giao đơn {payload['cskh_order_id']}",
            la_thao_tac_ghi=True,
            gan_client_hash=True,
        )

    async def return_goods_atomic(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        """Nhập kho hàng hoàn `Return Delivery Note` sau kiểm hàng (`INV-10`, `INV-11`).

        Bất biến Mục 3.5: Adapter KHÔNG tự điền `inspection_verified=True` nếu chưa có
        kết quả kiểm tra chất lượng hàng hoàn từ tầng dịch vụ có thẩm quyền.
        """
        for bat_buoc in ("idempotency_key", "cskh_order_id", "original_delivery_note"):
            if not str(payload.get(bat_buoc) or "").strip():
                raise LoiTuChoiNghiepVuERP(
                    f"Thiếu '{bat_buoc}' khi nhập kho hàng hoàn.",
                    phan_loai=PhanLoaiLoiERP.DU_LIEU_KHONG_HOP_LE,
                    ma_loi=f"MISSING_{bat_buoc.upper()}",
                    http_status=422,
                    tx_rolled_back=True,
                )
        if payload.get("inspection_verified") is not True:
            raise LoiTuChoiNghiepVuERP(
                "Adapter từ chối tự xác nhận kiểm hàng hoàn: tầng dịch vụ phải truyền tường minh "
                "inspection_verified=True kèm người kiểm và phân loại kho đích.",
                phan_loai=PhanLoaiLoiERP.DU_LIEU_KHONG_HOP_LE,
                ma_loi="RETURN_INSPECTION_REQUIRED",
                http_status=422,
                tx_rolled_back=True,
            )
        return await self._goi_rpc_cskh(
            "cskh_commerce.inventory_rpc.return_goods_atomic",
            payload,
            ngu_canh=f"nhập hàng hoàn cho đơn {payload['cskh_order_id']}",
            la_thao_tac_ghi=True,
            gan_client_hash=True,
        )

    async def reconcile_stock_controlled(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        """Kiểm kê điều chỉnh tồn kho 3 nhánh; ném `LoiStockHoldDaCommitERP` nếu chạm Nhánh C (`counted < SRE`)."""
        for bat_buoc in ("idempotency_key", "item_code"):
            if not str(payload.get(bat_buoc) or "").strip():
                raise LoiTuChoiNghiepVuERP(
                    f"Thiếu '{bat_buoc}' khi kiểm kê kho.",
                    phan_loai=PhanLoaiLoiERP.DU_LIEU_KHONG_HOP_LE,
                    ma_loi=f"MISSING_{bat_buoc.upper()}",
                    http_status=422,
                    tx_rolled_back=True,
                )
        than = dict(payload)
        if not str(than.get("warehouse") or "").strip():
            than["warehouse"] = self._ma_kho
        if self._company and not str(than.get("company") or "").strip():
            than["company"] = self._company
        return await self._goi_rpc_cskh(
            "cskh_commerce.inventory_rpc.reconcile_stock_controlled",
            than,
            ngu_canh=f"kiểm kê kho ({than['item_code']}, {than['warehouse']})",
            la_thao_tac_ghi=True,
            gan_client_hash=True,
        )

    async def release_stock_hold_controlled(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        """Gỡ khóa bán `Stock Hold` có kiểm soát khi `actual_qty >= active_sre`."""
        than = dict(payload)
        if not str(than.get("warehouse") or "").strip():
            than["warehouse"] = self._ma_kho
        co_idem = bool(str(than.get("idempotency_key") or "").strip())
        return await self._goi_rpc_cskh(
            "cskh_commerce.inventory_rpc.release_stock_hold_controlled",
            than,
            ngu_canh=f"gỡ khóa bán Stock Hold ({than.get('item_code')}, {than['warehouse']})",
            la_thao_tac_ghi=True,
            gan_client_hash=co_idem,
        )

    async def lookup_idempotency(self, idempotency_key: str) -> dict[str, Any]:
        """Tra cứu trạng thái `idempotency_key` đã commit; gắn cờ cảnh báo tường minh khi `NOT_FOUND` (Mục 3.6)."""
        khoa = (idempotency_key or "").strip()
        if not khoa:
            raise LoiTuChoiNghiepVuERP(
                "Thiếu idempotency_key cần tra cứu.",
                phan_loai=PhanLoaiLoiERP.DU_LIEU_KHONG_HOP_LE,
                ma_loi="MISSING_IDEMPOTENCY_KEY",
                http_status=422,
                tx_rolled_back=True,
            )
        kq = await self._goi_rpc_cskh(
            "cskh_commerce.inventory_rpc.lookup_idempotency",
            {"idempotency_key": khoa},
            ngu_canh=f"tra cứu idempotency_key {khoa}",
            la_thao_tac_ghi=False,
            http_method="GET",
        )
        da_commit = bool(kq.get("found") and kq.get("status") == "COMMITTED")
        # Bất biến Mục 3.6: NOT_FOUND KHÔNG chứng minh giao dịch trước đã rollback (có thể đang IN_PROGRESS),
        # nên tuyệt đối không cho phép sinh idempotency_key mới để retry mù.
        kq["outcome_certain"] = da_commit
        kq["rollback_confirmed"] = False
        kq["safe_to_generate_new_key"] = False
        return kq

    async def reconcile_bin_vs_sle_sre(self, item_prefix: str = "") -> dict[str, Any]:
        """Đối soát toàn vẹn chỉ đọc `Bin == SLE`, `reserved_stock == active SRE` và `Policy == Usage`."""
        return await self._goi_rpc_cskh(
            "cskh_commerce.inventory_rpc.reconcile_bin_vs_sle_sre",
            {"item_prefix": (item_prefix or "").strip()},
            ngu_canh="đối soát toàn vẹn Bin / SLE / SRE",
            la_thao_tac_ghi=False,
            http_method="GET",
        )
