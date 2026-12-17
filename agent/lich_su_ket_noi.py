"""
Ghi lịch sử đổi kết nối (`lich_su_ket_noi`).

Nằm dưới cả `cau_hinh_dong` lẫn `ket_noi_tich_hop`: module nào đổi cấu hình
cũng ghi được mà không phải nhập toàn bộ màn Kết nối & Tích hợp.
"""
from __future__ import annotations

import logging
from typing import Any
from uuid import UUID

from agent import db

_log = logging.getLogger("agent.ket_noi_tich_hop")


HANH_DONG = frozenset({"dat", "xoa", "doi_credential", "bat", "tat", "doi_tuy_chon",
                       "tao", "xoa_tai_khoan"})


_LOI_GHI_LICH_SU: list[dict[str, Any]] = []


def lay_loi_ghi_lich_su_gan_day() -> list[dict[str, Any]]:
    """Trả danh sách lỗi ghi lịch sử kết nối gần đây để kiểm chứng/cảnh báo."""
    return list(_LOI_GHI_LICH_SU)


async def ghi_lich_su(*, dich_vu: str, truong: str, hanh_dong: str, sua_boi: str,
                      bi_mat: bool = False, account_id: UUID | None = None,
                      doi_tuong: str | None = None, conn: Any = None,
                      bat_buoc: bool = False) -> bool:
    """Ghi MỘT dòng lịch sử. Không bao giờ nhận giá trị — chữ ký hàm không có chỗ.

    Nếu có `conn`, chạy trong cùng giao dịch của caller (thất bại sẽ rollback
    đồng bộ). Khi `conn=None`, nếu lỗi sẽ ghi log, lưu vào bộ đếm kiểm chứng
    và phát sự kiện cảnh báo thay vì bỏ qua âm thầm.
    """
    if hanh_dong not in HANH_DONG:
        raise ValueError(f"hành động lịch sử lạ: {hanh_dong!r}")
    if conn is not None:
        await conn.execute(
            "INSERT INTO lich_su_ket_noi (dich_vu, truong, hanh_dong, bi_mat, account_id, "
            "doi_tuong, sua_boi) VALUES ($1,$2,$3,$4,$5,$6,$7)",
            dich_vu[:40], truong[:300], hanh_dong, bi_mat, account_id,
            (doi_tuong or None) and str(doi_tuong)[:120], (sua_boi or "?")[:120],
        )
        return True
    if db._pool is None:
        # Chỉ xảy ra trong test đơn vị không có CSDL; tiến trình thật luôn có
        # pool trước khi nhận request.
        return True
    try:
        await db.execute(
            "INSERT INTO lich_su_ket_noi (dich_vu, truong, hanh_dong, bi_mat, account_id, "
            "doi_tuong, sua_boi) VALUES ($1,$2,$3,$4,$5,$6,$7)",
            dich_vu[:40], truong[:300], hanh_dong, bi_mat, account_id,
            (doi_tuong or None) and str(doi_tuong)[:120], (sua_boi or "?")[:120],
        )
        return True
    except Exception as exc:  # noqa: BLE001
        thong_tin = {
            "dich_vu": dich_vu[:40],
            "truong": truong[:120],
            "hanh_dong": hanh_dong,
            "account_id": str(account_id) if account_id else None,
            "loi": f"{type(exc).__name__}: {exc}"[:200],
        }
        _LOI_GHI_LICH_SU.append(thong_tin)
        if len(_LOI_GHI_LICH_SU) > 100:
            del _LOI_GHI_LICH_SU[:len(_LOI_GHI_LICH_SU) - 100]
        _log.error("KHÔNG ghi được lịch sử kết nối %s/%s: %s: %s",
                   dich_vu, truong, type(exc).__name__, exc)
        try:
            await db.log_event(
                "lich_su_ket_noi.ghi_loi",
                actor="system",
                ref_id=account_id,
                **thong_tin,
            )
        except Exception:  # noqa: BLE001
            pass
        if bat_buoc:
            raise
        return False
