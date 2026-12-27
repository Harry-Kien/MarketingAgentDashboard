"""
Mảnh dùng chung của các màn Kho B1-Lean: kiểm quyền đọc, đổi lỗi ERP, chuẩn hoá bộ lọc.

VÌ SAO LÀ MỘT MÔ-ĐUN RIÊNG
--------------------------
Ba hàm này vốn nằm trong `kho_ton`, và `kho_bien_dong` nhập chúng từ đó —
trong khi `kho_ton` (chi tiết một mã) lại gọi sang `kho_bien_dong` để lấy sổ
biến động. Hai mô-đun nhập lẫn nhau là một vòng phụ thuộc, loại mà
`tests/unit/architecture/test_ranh_gioi_phu_thuoc.py` cấm kể cả khi giấu bằng
import trong thân hàm. Đặt phần dùng chung xuống một mô-đun lá thì cả hai
cùng nhập về một hướng.
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from agent.commerce.service import LoiNghiepVuThuongMai
from agent.erp.loi_v2 import LoiPhanLoaiERP
from agent.security import xac_thuc


def _kiem_quyen_doc_kho(
    nguoi: Mapping[str, Any] | None,
    *,
    caller_type: str,
) -> None:
    if caller_type == "staff":
        if not nguoi or not xac_thuc.duoc_phep(dict(nguoi), "kho.doc"):
            raise LoiNghiepVuThuongMai(
                403,
                "PERMISSION_DENIED",
                "Tài khoản không có quyền xem dữ liệu tồn kho (kho.doc).",
                chi_tiet={"required_permission": "kho.doc"},
            )
    elif caller_type not in {"system", "ai_tool"}:
        raise LoiNghiepVuThuongMai(403, "INVALID_CALLER_TYPE", f"caller_type không hợp lệ: {caller_type!r}")


def _chuyen_loi_erp_kho(exc: LoiPhanLoaiERP) -> LoiNghiepVuThuongMai:
    ma_http = int(exc.http_status or 503)
    if exc.ket_qua_chua_xac_dinh:
        ma_http = 504
    elif ma_http < 400:
        ma_http = 503
    return LoiNghiepVuThuongMai(
        ma_http,
        exc.ma_loi,
        exc.thong_diep,
        trang_thai_giao_dich=exc.sang_trang_thai_giao_dich(),
        chi_tiet=exc.sang_dict(),
    )


def _chuan_tap_chuoi(ds: Sequence[str] | str | None) -> list[str]:
    if ds is None:
        return []
    nguon = [ds] if isinstance(ds, str) else list(ds)
    out: list[str] = []
    seen: set[str] = set()
    for x in nguon:
        for phan in str(x or "").split(","):
            s = phan.strip()
            if s and s not in seen:
                seen.add(s)
                out.append(s)
    return out
