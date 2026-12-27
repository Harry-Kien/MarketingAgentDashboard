"""
Nền giao dịch dùng chung của tầng thương mại B1-Lean: lỗi nghiệp vụ chuẩn hoá,
giao dịch PostgreSQL ngắn, chốt cấm giữ giao dịch qua lời gọi HTTP, và cửa lấy
adapter ERPNext v2.

VÌ SAO LÀ MỘT MÔ-ĐUN RIÊNG
--------------------------
Các mảnh này vốn nằm đầu `agent.commerce.service`. Phần đồng bộ voucher khi
gộp/tách khách (nay ở `agent.commerce.dong_bo_voucher_khach`, trước nằm trong
`agent.customers.identity`) cần đúng hai hàm trong số đó, còn `service` lại
gọi phần đồng bộ ấy trước khi báo giá — nhập thẳng `service` là hai mô-đun
nhập lẫn nhau, loại vòng phụ thuộc mà
`tests/unit/architecture/test_ranh_gioi_phu_thuoc.py` cấm kể cả khi giấu bằng
import trong thân hàm. Đặt phần nền xuống một mô-đun lá thì ai cần nền cũng
nhập được mà không kéo cả `service` theo. `service` nhập lại toàn bộ các tên
này nên mọi chỗ đang viết `from agent.commerce.service import ...` vẫn chạy.

`_SO_GIAO_DICH_PG_DANG_MO` phải chỉ có MỘT bản: hai bản là chốt "đang giữ
giao dịch khi gọi HTTP" đếm sai mà không nổ.
"""
from __future__ import annotations

from collections.abc import Mapping
from contextlib import asynccontextmanager
from contextvars import ContextVar
from typing import Any

from agent import db
from agent.commerce import kiem_soat_giao_dich
from agent.config import settings
from agent.erp import nha_may

# Bộ đếm giao dịch PostgreSQL đang mở trong task asyncio hiện hành để chặn giữ TX qua HTTP.
_SO_GIAO_DICH_PG_DANG_MO: ContextVar[int] = ContextVar("commerce_open_pg_tx_depth", default=0)


class LoiNghiepVuThuongMai(Exception):
    """Ngoại lệ nghiệp vụ chuẩn hóa của tầng Business Services thương mại (`BR-CROSS-06`)."""

    def __init__(
        self,
        ma_http: int,
        ma_loi: str,
        thong_diep: str,
        *,
        trang_thai_giao_dich: str = "tu_choi_hoac_loi",
        chi_tiet: Mapping[str, Any] | None = None,
    ) -> None:
        super().__init__(thong_diep)
        self.ma_http = int(ma_http)
        self.ma_loi = str(ma_loi or "COMMERCE_ERROR").strip()
        self.thong_diep = str(thong_diep or self.ma_loi).strip()
        self.trang_thai_giao_dich = (
            trang_thai_giao_dich
            if trang_thai_giao_dich in kiem_soat_giao_dich.TRANG_THAI_GIAO_DICH
            else "tu_choi_hoac_loi"
        )
        self.chi_tiet: dict[str, Any] = dict(chi_tiet or {})

    def sang_dict(self) -> dict[str, Any]:
        return {
            "ok": False,
            "ma_http": self.ma_http,
            "ma_loi": self.ma_loi,
            "thong_diep": self.thong_diep,
            "trang_thai_giao_dich": self.trang_thai_giao_dich,
            "chi_tiet": dict(self.chi_tiet),
        }


# ==============================================================================
# Hạ tầng giao dịch PostgreSQL ngắn & chốt cấm giữ TX qua HTTP (D-02 / TI-F01)
# ==============================================================================


@asynccontextmanager
async def _giao_dich_pg_ngan():
    """Mở một giao dịch PostgreSQL ngắn từ pool và nhả kết nối ngay khi ra khỏi khối."""
    muc_truoc = _SO_GIAO_DICH_PG_DANG_MO.get()
    tok = _SO_GIAO_DICH_PG_DANG_MO.set(muc_truoc + 1)
    try:
        async with db.pool().acquire() as conn:
            async with conn.transaction():
                yield conn
    finally:
        _SO_GIAO_DICH_PG_DANG_MO.reset(tok)


def khang_dinh_khong_giu_pg_tx_qua_http(ngu_canh: str) -> None:
    """Nổ ngay nếu có bất kỳ giao dịch PostgreSQL nào đang mở khi chuẩn bị gọi HTTP."""
    dang_mo = _SO_GIAO_DICH_PG_DANG_MO.get()
    if dang_mo > 0:
        raise RuntimeError(
            f"VI_PHAM_KIEN_TRUC_D02: Đang giữ {dang_mo} giao dịch PostgreSQL mở khi gọi HTTP ({ngu_canh})."
        )


def so_giao_dich_pg_dang_mo_trong_task() -> int:
    """Cho phép kiểm thử xác minh độ sâu giao dịch PG tại đúng thời điểm gọi HTTP."""
    return _SO_GIAO_DICH_PG_DANG_MO.get()


async def lay_nguon_erpnext_v2(adapter: Any = None) -> Any:
    """Trả về Adapter ERPNext v2 có thẩm quyền; cấm fallback sang `catalog.json` (`INV-18`)."""
    if adapter is not None:
        if not hasattr(adapter, "quote_order") or not hasattr(adapter, "confirm_sales_order_atomic"):
            raise LoiNghiepVuThuongMai(
                503,
                "LEGACY_CATALOG_FALLBACK_FORBIDDEN",
                "Adapter được truyền không hỗ trợ giao thức thương mại v2 của ERPNext (cấm fallback catalog.json).",
            )
        return adapter

    khang_dinh_khong_giu_pg_tx_qua_http("đồng bộ cấu hình kết nối ERPNext")
    await nha_may.dong_bo_neu_can()
    if (settings.erp_loai or "tep").strip().lower() != "erpnext":
        raise LoiNghiepVuThuongMai(
            503,
            "LEGACY_CATALOG_FALLBACK_FORBIDDEN",
            "Luồng giao dịch thương mại B1-Lean bắt buộc kết nối ERPNext; không fallback sang catalog.json.",
        )
    nguon = nha_may.tao_nguon()
    if not hasattr(nguon, "quote_order"):
        raise LoiNghiepVuThuongMai(
            503,
            "LEGACY_CATALOG_FALLBACK_FORBIDDEN",
            "Nguồn ERP hiện hành không hỗ trợ RPC cskh_commerce.",
        )
    return nguon
