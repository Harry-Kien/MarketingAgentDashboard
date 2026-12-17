"""
Việc một nhân viên đang giữ — thứ phải hỏi trước khi khoá hay chuyển người.
"""
from __future__ import annotations

from typing import Any
from uuid import UUID

from agent import db
from agent.core.tim_chu import mau_tim, sql_chua
from agent.core.nen_tang import (
    sql_khong_phai_cong_viec_phong_thu,
    sql_khong_phai_hoi_thoai_phong_thu,
)
import json


# Hội thoại một người ĐANG GIỮ: cùng định nghĩa với
# `routing.nguoi_dang_giu` — được giao VÀ đang ở tay người. Hội thoại AI
# đang tự xử lý mà `assigned_to` trỏ vào người này thì không bị gián đoạn
# khi họ bị khoá (AI vẫn trả lời, bộ định tuyến bỏ qua người đã khoá).
_SQL_HOI_THOAI_DANG_GIU = (
    "SELECT id, version, assigned_team_id, customer_name, channel, updated_at "
    "FROM conversations "
    "WHERE assigned_to = $1 AND mode = 'human' "
    f"  AND {sql_khong_phai_hoi_thoai_phong_thu('conversations')} "
    "  AND state NOT IN ('resolved', 'closed') "
    "ORDER BY updated_at DESC"
)


_SQL_VIEC_CHUA_XONG = (
    "SELECT id, tieu_de, trang_thai, han FROM cong_viec "
    "WHERE nguoi_nhan = $1 AND trang_thai IN ('moi', 'dang_lam') "
    f"  AND {sql_khong_phai_cong_viec_phong_thu('cong_viec')} "
    "ORDER BY han NULLS LAST, tao_luc"
)


async def viec_dang_giu(conn, nguoi_dung_id: UUID) -> dict[str, Any]:
    """Hội thoại đang giữ + việc chưa xong của một người, kèm tổng."""
    hoi_thoai = await conn.fetch(_SQL_HOI_THOAI_DANG_GIU, nguoi_dung_id)
    viec = await conn.fetch(_SQL_VIEC_CHUA_XONG, nguoi_dung_id)
    return {
        "so_hoi_thoai": len(hoi_thoai),
        "so_cong_viec": len(viec),
        "tong": len(hoi_thoai) + len(viec),
        # Cắt 50 dòng cho màn hình; con số tổng ở trên luôn đúng.
        "hoi_thoai": [{"id": str(r["id"]), "khach": r["customer_name"] or "",
                       "kenh": r["channel"]} for r in hoi_thoai[:50]],
        "cong_viec": [{"id": str(r["id"]), "tieu_de": r["tieu_de"],
                       "trang_thai": r["trang_thai"],
                       "han": r["han"].isoformat() if r["han"] else None}
                      for r in viec[:50]],
    }


async def _version_moi_nhat(conversation_id: UUID) -> int:
    """
    `version` MỚI NHẤT ngay trước khi giao: danh sách đọc ở đầu lượt có thể
    đã cũ (khách vừa nhắn thêm), và takeover với version cũ là 409 oan.
    """
    r = await db.fetchrow(
        "SELECT version FROM conversations WHERE id = $1", conversation_id)
    return int(r["version"]) if r else 0


# Các loại sự kiện màn Lịch sử nhân sự đọc, kèm nhãn hiện trên màn hình.
# Khai TƯỜNG MINH, không lọc theo tiền tố `vai_tro.%`: thêm một loại sự kiện
# mới mà quên khai ở đây thì nó vắng khỏi màn Lịch sử — có test bắt mọi
# `ghi_lich_su(` trong mã phải có loại nằm trong bảng này.
LOAI_LICH_SU: dict[str, str] = {
    "vai_tro.tao": "Tạo vai trò",
    "vai_tro.sua": "Sửa vai trò",
    "vai_tro.xoa": "Xoá vai trò",
    "vai_tro.ngung_dung": "Ngừng dùng vai trò",
    "vai_tro.dung_lai": "Dùng lại vai trò",
    "nguoi_dung.vai_tro": "Đổi vai trò của nhân viên",
    "auth.tao_nguoi_dung": "Tạo tài khoản",
    "nguoi_dung.sua": "Sửa thông tin nhân viên",
    "auth.khoa_nguoi_dung": "Khoá / mở khoá tài khoản",
    "nguoi_dung.chuyen_viec": "Chuyển việc sang người khác",
    "nguoi_dung.dat_lai_mat_khau": "Đặt lại mật khẩu",
}


async def lich_su_phan_quyen(
    *, loai: str, ref_id: UUID | None, limit: int, truoc: int | None, q: str, tim_theo: str,
) -> dict[str, Any]:
    """Nhật ký đổi nhân viên, vai trò và quyền, phân trang theo con trỏ."""
    loai_ds = [k for k in LOAI_LICH_SU
               if loai == "tat_ca"
               or (loai == "vai_tro" and k.startswith("vai_tro."))
               or (loai == "nguoi_dung" and not k.startswith("vai_tro."))]
    khop_chi_tiet = " OR ".join(sql_chua(f"e.detail->{duong}", "$5") for duong in (
        ">'ten'", ">'ten_dang_nhap'", ">'ten_moi'", ">'ho_ten'",
        "'truoc'->>'ten'", "'sau'->>'ten'", "'truoc'->>'ho_ten'", "'sau'->>'ho_ten'"))
    rows = await db.fetch(
        "SELECT e.id, e.kind, e.actor, e.ref_id, e.detail, e.created_at FROM events e "
        "WHERE e.kind = ANY($1::text[]) AND ($2::uuid IS NULL OR e.ref_id = $2) "
        "AND ($4::bigint IS NULL OR e.id < $4) "
        f"AND ($5 = '' OR ($6 IN ('tat_ca', 'nguoi_thuc_hien') AND ({sql_chua('e.actor', '$5')} "
        "OR EXISTS (SELECT 1 FROM nguoi_dung a WHERE (a.ten_dang_nhap = e.actor OR a.id::text = e.actor) "
        f"AND ({sql_chua('a.ho_ten', '$5')} OR {sql_chua('a.ten_dang_nhap', '$5')})))) "
        f"OR ($6 IN ('tat_ca', 'doi_tuong') AND ({khop_chi_tiet} "
        "OR EXISTS (SELECT 1 FROM nguoi_dung n WHERE n.id = e.ref_id AND e.kind NOT LIKE 'vai_tro.%' "
        f"AND ({sql_chua('n.ho_ten', '$5')} OR {sql_chua('n.ten_dang_nhap', '$5')}))))) "
        "ORDER BY e.id DESC LIMIT $3",
        loai_ds, ref_id, limit + 1, truoc, mau_tim(q.strip()), tim_theo)
    ra = []
    for r in rows[:limit]:
        ct = r["detail"]
        # Dòng cũ có thể bị mã hoá hai lần (chuỗi JSON trong JSONB) — xem
        # ghi chú codec ở `agent/db.py`. Không giải thì màn Lịch sử hiện một
        # chuỗi `{"ten": ...}` thô ở đúng chỗ cần đọc.
        if isinstance(ct, str):
            try:
                ct = json.loads(ct)
            except ValueError:
                ct = {"ghi_chu": ct}
        ra.append({
            "id": r["id"], "loai": r["kind"], "nhan": LOAI_LICH_SU[r["kind"]],
            "nguoi_lam": r["actor"],
            "ref_id": str(r["ref_id"]) if r["ref_id"] else None,
            "luc": r["created_at"].isoformat(),
            "chi_tiet": _lich_su_an_bi_mat(ct) if isinstance(ct, dict) else {},
        })
    return {"lich_su": ra, "next_cursor": ra[-1]['id'] if len(rows) > limit and ra else None}


def _lich_su_an_bi_mat(ct: dict) -> dict:
    """Che bí mật cả trong dữ liệu lịch sử cũ; giữ thông tin nhân sự theo RBAC.

    Các cờ nghiệp vụ về mật khẩu là boolean, không phải giá trị mật khẩu.
    Không dùng bộ ẩn danh khách hàng vì ở đây cần đọc họ tên nhân viên.
    """
    from agent.audit.nhat_ky_kiem_toan import CHE, _KHOA_BI_MAT, _HINH_BI_MAT, _bi_mat_dang_cau_hinh
    from agent.nhat_ky import che

    bi_mat = _bi_mat_dang_cau_hinh()

    def sach(x):
        if isinstance(x, dict):
            return {k: (v if k == "phai_doi_mat_khau" and isinstance(v, bool) else
                        CHE if _KHOA_BI_MAT.search(k) else sach(v)) for k, v in x.items()}
        if isinstance(x, list):
            return [sach(v) for v in x]
        if isinstance(x, str):
            return _HINH_BI_MAT.sub(CHE, che(x, bi_mat))
        return x

    return sach(ct)
