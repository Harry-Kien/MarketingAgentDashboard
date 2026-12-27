"""
Dòng thời gian tổng hợp của một khách.

Nơi gọi quyết định người xem được thấy gì (`xem_pii`, `xem_noi_dung`); ở đây
chỉ áp quyết định ấy lên từng dòng.
"""
from __future__ import annotations

from typing import Any
from uuid import UUID

from agent import db
from agent.customers.kho_khach import PostgresContactRepository


_NHAN_SU_KIEN_KHACH = {
    "khach.cap_nhat_ho_so": "Cập nhật thông tin hồ sơ",
    "khach.dia_chi_them": "Thêm địa chỉ giao hàng",
    "khach.dia_chi_sua": "Cập nhật địa chỉ giao hàng",
    "khach.dia_chi_mac_dinh": "Đặt địa chỉ mặc định",
    "khach.dia_chi_xoa": "Xóa địa chỉ giao hàng",
    "khach.truong": "Cập nhật trường thông tin",
    "contact.note_added": "Thêm ghi chú nội bộ",
    "contact.note_updated": "Chỉnh sửa ghi chú nội bộ",
    "contact.note_deleted": "Xóa ghi chú nội bộ",
    "contact.ai_memory_updated": "Cập nhật trí nhớ AI",
    "contact.ai_memory_deleted": "Xóa thông tin trí nhớ AI",
    "contact.consent_changed": "Cập nhật sự đồng ý dữ liệu",
    "nhan.gan_khach": "Gắn nhãn khách hàng",
    "nhan.go_khach": "Gỡ nhãn khách hàng",
}

_SU_KIEN_GHI_CHU = ("contact.note_added", "contact.note_updated", "contact.note_deleted")
_SU_KIEN_DIA_CHI = (
    "khach.dia_chi_them", "khach.dia_chi_sua", "khach.dia_chi_mac_dinh", "khach.dia_chi_xoa",
)


def _mo_ta_su_kien(kind: str, detail: dict[str, Any]) -> str:
    """Một dòng mô tả cho sự kiện cập nhật hồ sơ; không bao giờ chép chữ tự do vào dòng thời gian."""
    if kind == "khach.cap_nhat_ho_so":
        ds_cf = detail.get("changed_fields") or []
        return (
            f"Cập nhật: {', '.join(str(x) for x in ds_cf)}"
            if ds_cf
            else "Cập nhật thông tin cơ bản"
        )
    if kind in _SU_KIEN_DIA_CHI:
        # F-11: Không bao giờ phản hồi nhãn tự do vào timeline bất biến.
        loai_nhan = str(detail.get("label_type") or "").strip()
        return {"preset": "Nhãn chuẩn", "custom": "Nhãn tùy chỉnh"}.get(loai_nhan, "")
    if kind == "khach.truong":
        ds_tr = detail.get("truong") or []
        return f"Cập nhật các trường: {', '.join(str(x) for x in ds_tr)}" if ds_tr else "Cập nhật trường thông tin"
    if kind in _SU_KIEN_GHI_CHU:
        vis = "Quản lý" if detail.get("visibility") == "manager" else "Cả đội"
        return f"Phạm vi xem: {vis}"
    if kind == "contact.ai_memory_updated":
        return "Nhân viên xác nhận thông tin trí nhớ AI"
    if kind == "contact.ai_memory_deleted":
        return "Đã xóa và chặn tự khôi phục mẩu trí nhớ AI"
    if kind == "contact.consent_changed":
        tt_map = {"granted": "Đồng ý", "denied": "Từ chối", "withdrawn": "Rút lại"}
        tt = tt_map.get(str(detail.get("status") or ""), str(detail.get("status") or ""))
        return f"Mục đích «{detail.get('purpose') or '?'}» → {tt}"
    if kind in ("nhan.gan_khach", "nhan.go_khach"):
        return f"Nhãn «{detail.get('ten') or detail.get('nhan_id') or '?'}»"
    return ""


async def lich_su_khach(
    *, contact_id: UUID, xem_noi_dung: bool, co_gop: bool,
    repository: PostgresContactRepository, user_id: UUID, is_admin: bool, xem_pii: bool,
) -> dict[str, Any]:
    """Dòng thời gian của một khách: giao việc, gộp hồ sơ, đơn, hội thoại — che theo quyền."""
    su_kien: list[dict[str, Any]] = []

    async with db.pool().acquire() as conn:
        # 1. Lịch sử phân công
        phan_cong = await conn.fetch(
            "SELECT ls.id, ls.owner_user_id, ls.ly_do, ls.luc, "
            "       chu.ho_ten AS owner_ho_ten, "
            "       COALESCE(ai.ho_ten, ai.ten_dang_nhap) AS actor_ten "
            "FROM contact_owner_history ls "
            "LEFT JOIN nguoi_dung chu ON chu.id = ls.owner_user_id "
            "LEFT JOIN nguoi_dung ai ON ai.id = ls.actor_id "
            "WHERE ls.contact_id = $1 ORDER BY ls.luc DESC, ls.id DESC LIMIT 50",
            contact_id,
        )
        for r in phan_cong:
            mo_ta = (
                f"Giao cho {r['owner_ho_ten']}"
                if r["owner_ho_ten"]
                else "Thu hồi về chưa phân công"
            )
            if xem_noi_dung and r["ly_do"]:
                mo_ta += f" · {r['ly_do']}"
            su_kien.append({
                "id": f"pc:{r['id']}",
                "loai": "phan_cong",
                "tieu_de": "Phân công phụ trách" if r["owner_user_id"] else "Thu hồi phụ trách",
                "mo_ta": mo_ta,
                "nguoi_thuc_hien": r["actor_ten"] or "Hệ thống",
                "luc": r["luc"].isoformat(),
            })

        if xem_noi_dung:
            # 2. Lịch sử hợp nhất & hoàn tác
            merges = await conn.fetch(
                "SELECT m.id, m.source_contact_id, m.target_contact_id, m.reason, m.status, "
                "       m.created_at, m.reverted_at, m.revert_reason, "
                "       src.display_name AS source_name, dst.display_name AS target_name, "
                "       COALESCE(ai.ho_ten, ai.ten_dang_nhap) AS actor_ten, "
                "       COALESCE(rv.ho_ten, rv.ten_dang_nhap) AS revert_ten "
                "FROM contact_merges m "
                "LEFT JOIN contacts src ON src.id = m.source_contact_id "
                "LEFT JOIN contacts dst ON dst.id = m.target_contact_id "
                "LEFT JOIN nguoi_dung ai ON ai.id = m.actor_id "
                "LEFT JOIN nguoi_dung rv ON rv.id = m.reverted_by "
                "WHERE m.source_contact_id = $1 OR m.target_contact_id = $1 "
                "ORDER BY m.created_at DESC LIMIT 30",
                contact_id,
            )
            for m in merges:
                can_undo = False
                if co_gop and m["status"] == "active":
                    can_undo = await repository.can_manage_merge(
                        merge_id=m["id"], user_id=user_id, is_admin=is_admin,
                    )
                su_kien.append({
                    "id": f"mg:{m['id']}",
                    "loai": "hop_nhat",
                    "tieu_de": "Hợp nhất khách hàng",
                    "mo_ta": f"Gộp «{m['source_name'] or 'Khách'}» vào «{m['target_name'] or 'Khách'}» · {m['reason']}",
                    "nguoi_thuc_hien": m["actor_ten"] or "Hệ thống",
                    "luc": m["created_at"].isoformat(),
                    "merge_id": str(m["id"]),
                    "merge_status": m["status"],
                    "can_undo": can_undo,
                })
                if m["status"] == "reverted" and m["reverted_at"]:
                    su_kien.append({
                        "id": f"rv:{m['id']}",
                        "loai": "hop_nhat",
                        "tieu_de": "Hoàn tác hợp nhất",
                        "mo_ta": f"Tách lại «{m['source_name'] or 'Khách'}» và «{m['target_name'] or 'Khách'}»"
                        + (f" · {m['revert_reason']}" if m["revert_reason"] else ""),
                        "nguoi_thuc_hien": m["revert_ten"] or "Hệ thống",
                        "luc": m["reverted_at"].isoformat(),
                    })

            # 3. Sự kiện cập nhật hồ sơ từ bảng events hiện có
            evs = await conn.fetch(
                "SELECT id, kind, actor, detail, created_at "
                "FROM events "
                "WHERE ref_id = $1 "
                "  AND kind = ANY($2::text[]) "
                "ORDER BY created_at DESC, id DESC LIMIT 50",
                contact_id,
                list(_NHAN_SU_KIEN_KHACH),
            )
            for ev in evs:
                detail = ev["detail"] or {}
                if isinstance(detail, str):
                    import json as _json
                    try:
                        detail = _json.loads(detail)
                    except ValueError:
                        detail = {}
                kind = ev["kind"]
                if kind in _SU_KIEN_GHI_CHU and detail.get("visibility") == "manager" and not xem_pii:
                    continue
                su_kien.append({
                    "id": f"ev:{ev['id']}",
                    "loai": "cap_nhat",
                    "tieu_de": _NHAN_SU_KIEN_KHACH[kind],
                    "mo_ta": _mo_ta_su_kien(kind, detail),
                    "nguoi_thuc_hien": ev["actor"] or "Hệ thống",
                    "luc": ev["created_at"].isoformat(),
                })

    su_kien.sort(key=lambda x: x["luc"], reverse=True)
    return {"su_kien": su_kien[:100]}
