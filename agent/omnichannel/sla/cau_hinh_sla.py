"""
Đọc cấu hình SLA: lịch làm việc chung và ngưỡng cảnh báo từng mục tiêu.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from agent import cau_hinh_dong, db
from agent.operations import lich_lam_viec
from agent.omnichannel.sla import sla_muc_tieu


async def _cau_hinh() -> dict[str, Any]:
    lich = lich_lam_viec.hien_hanh()
    bay_gio = datetime.now(timezone.utc)
    mo = lich.lan_mo_ke_tiep(bay_gio)
    gio_rieng = await db.fetch(
        "SELECT p.id, p.account_id, p.priority, p.business_hours, ca.display_name "
        "FROM sla_policies p LEFT JOIN channel_accounts ca ON ca.id = p.account_id "
        "WHERE p.active AND p.business_hours <> '{}'::jsonb ORDER BY p.account_id, p.priority")
    return {
        "lich": lich_lam_viec.mo_ta(lich),
        "lich_env": lich_lam_viec.mo_ta(lich_lam_viec.lich_env()),
        "trang_thai": {
            "dang_trong_gio": lich.dang_mo(bay_gio),
            "mo_ke_tiep": mo.isoformat() if mo is not None else None,
        },
        "muc_tieu": sla_muc_tieu.mo_ta(),
        "che_do": sla_muc_tieu.CHE_DO,
        "nguong_chung": sla_muc_tieu.nguong_chung(),
        # Việc làm khi trễ — để tab Cảnh báo hiện hai lựa chọn bằng lời thay
        # cho mã kỹ thuật `bao` / `bao_va_nang_uu_tien` (UX-15-05). Ghi vẫn
        # đi qua `/api/cai-dat-api` (quyền `cau_hinh.sua`): một đường lưu.
        "khi_tre": cau_hinh_dong.lay("SLA_KHI_TRE") or "bao",
        # Giờ riêng của chính sách chỉ còn tác dụng khi lịch lui về .env —
        # nói ra, đừng để người quản trị tin giờ 9–18 của kênh X đang chạy.
        "gio_rieng_chinh_sach": {
            "con_tac_dung": lich.gio_rieng,
            "ds": [{"id": str(r["id"]),
                    "kenh": r["display_name"] or ("mọi kênh" if r["account_id"] is None
                                                  else "kênh đã xoá"),
                    "uu_tien": r["priority"], "gio": r["business_hours"]} for r in gio_rieng],
        },
    }
