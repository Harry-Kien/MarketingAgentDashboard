"""
Truy vấn lịch ca trực: khoảng trống chưa ai trực, ca của một người.
"""
from __future__ import annotations

from typing import Any
from uuid import UUID

from agent import db
from agent.operations.lich_lam_viec import gio_vn
from agent.core.nen_tang import sql_khong_phai_hoi_thoai_phong_thu
from agent.security.xac_thuc import duoc_phep


TEN_THU = {1: "Thứ 2", 2: "Thứ 3", 3: "Thứ 4", 4: "Thứ 5", 5: "Thứ 6", 6: "Thứ 7", 7: "Chủ nhật"}


def gio(p: int) -> str:
    return f"{p // 60:02d}:{p % 60:02d}"


def _ca(r) -> dict[str, Any]:
    return {"thu": r["thu"], "ten_thu": TEN_THU[r["thu"]], "bat_dau": gio(r["bat_dau"]),
            "ket_thuc": gio(r["ket_thuc"]), "qua_dem": r["bat_dau"] > r["ket_thuc"]}


def _nghi(r) -> dict[str, Any]:
    return {"id": str(r["id"]), "nguoi_dung_id": str(r["nguoi_dung_id"]),
            "tu_luc": r["tu_luc"].isoformat(), "den_luc": r["den_luc"].isoformat(),
            "ly_do": r["ly_do"]}


async def _canh_bao_doi_trong() -> list[dict[str, Any]]:
    """
    Đội có luật định tuyến đang chạy mà LÚC NÀY không ai sẵn sàng trong ca.

    Khi ấy bộ định tuyến không tìm được ai, hội thoại mới nằm chờ người tự
    nhận — đúng như trước khi có định tuyến, nhưng người quản lý tưởng nó
    đang chia việc. Nói ra ở đây, cạnh chỗ xếp ca, là chỗ sửa được.
    """
    rows = await db.fetch(
        "SELECT t.id, t.name, count(tm.user_id) FILTER ("
        "  WHERE tm.is_available AND NOT nd.khoa AND dang_trong_ca(tm.user_id, now())) AS so "
        "FROM teams t JOIN routing_rules r ON r.team_id = t.id AND r.active "
        "LEFT JOIN team_members tm ON tm.team_id = t.id "
        "LEFT JOIN nguoi_dung nd ON nd.id = tm.user_id "
        "WHERE t.status = 'active' GROUP BY t.id, t.name")
    return [{"doi": r["name"], "ghi": f"Đội «{r['name']}» có luật định tuyến nhưng lúc này "
             "không ai trong ca — hội thoại mới sẽ nằm chờ người tự nhận."}
            for r in rows if not r["so"]]


async def _lay_ca_cua_toi(uid: UUID, *, kem_nghi: bool = False) -> dict[str, Any]:
    """Đọc trạng thái ca và lịch ca của một nhân viên, dùng chung cho Lịch ca & Tổng quan ca."""
    tt_ca = await db.fetchrow(
        "SELECT dang_trong_ca($1, now()) AS trong_ca, "
        "       EXISTS (SELECT 1 FROM ca_truc WHERE nguoi_dung_id = $1) AS co_lich, "
        "       EXISTS (SELECT 1 FROM ca_nghi WHERE nguoi_dung_id = $1 "
        "               AND now() >= tu_luc AND now() < den_luc) AS dang_nghi",
        uid,
    )
    ca_list = [
        _ca(c) for c in await db.fetch(
            "SELECT * FROM ca_truc WHERE nguoi_dung_id = $1 ORDER BY thu, bat_dau", uid
        )
    ]
    ket_qua: dict[str, Any] = {
        "trong_ca_db": bool(tt_ca and tt_ca["trong_ca"]),
        "co_lich": bool(tt_ca and tt_ca["co_lich"]),
        "dang_nghi": bool(tt_ca and tt_ca["dang_nghi"]),
        "ca": ca_list,
    }
    if kem_nghi:
        nghi_rows = await db.fetch(
            "SELECT * FROM ca_nghi WHERE nguoi_dung_id = $1 AND den_luc > now() ORDER BY tu_luc",
            uid,
        )
        ket_qua["nghi"] = [_nghi(n) for n in nghi_rows]
    return ket_qua


async def so_lieu_ca_truc(nguoi: dict) -> dict[str, Any]:
    """Năm khu vực vận hành của ca hiện tại, theo quyền và phạm vi của người xem."""
    from agent.operations import cong_viec as cv
    from agent.operations import thong_bao_noi_bo as tb_nb

    from agent.omnichannel.accounts.truy_van_tai_khoan import lay_kenh_can_xac_thuc
    from agent.omnichannel.inbox.truy_van_hop_thu import sla_qua_han_sql
    from agent.omnichannel.outbox.tin_loi import lay_tin_loi_pham_vi

    uid = UUID(str(nguoi["id"]))
    xem_ht = duoc_phep(nguoi, "hoi_thoai.doc")
    xem_moi_ht = duoc_phep(nguoi, "hoi_thoai.xem_tat_ca") or duoc_phep(nguoi, "cong_viec.xem_tat_ca")
    sla_sql = sla_qua_han_sql("c")

    # A. Ca trực của tôi (dùng chung `_lay_ca_cua_toi`)
    ca_toi = await _lay_ca_cua_toi(uid)
    thu_hom_nay = gio_vn().isoweekday()
    co_lich = ca_toi["co_lich"]
    dang_nghi = ca_toi["dang_nghi"]
    trong_ca_that = bool(ca_toi["trong_ca_db"] and co_lich and not dang_nghi)
    if dang_nghi:
        ma_tt, nhan_tt = "dang_nghi", "Đang nghỉ"
    elif not co_lich:
        ma_tt, nhan_tt = "chua_co_lich", "Chưa có lịch ca"
    elif trong_ca_that:
        ma_tt, nhan_tt = "trong_ca", "Đang trong ca"
    else:
        ma_tt, nhan_tt = "ngoai_ca", "Ngoài ca"

    ca_cua_toi = {
        "trang_thai": ma_tt,
        "nhan_trang_thai": nhan_tt,
        "trong_ca": trong_ca_that,
        "co_lich": co_lich,
        "dang_nghi": dang_nghi,
        "hom_nay": [c for c in ca_toi["ca"] if c["thu"] == thu_hom_nay],
        "ca": ca_toi["ca"],
    }

    # B1, B2 & C. Hội thoại trong ca (tối đa 5 hội thoại ưu tiên nhất + tổng số thực tế)
    hoi_thoai_chua_tiep_nhan: int | None = None
    hoi_thoai_qua_han_sla: int | None = None
    so_hoi_thoai_can_chu_y: int | None = None
    hoi_thoai_can_chu_y: list[dict[str, Any]] = []
    pham_vi_ht = (
        "($1::bool OR EXISTS (SELECT 1 FROM account_memberships am "
        "WHERE am.account_id = c.account_id AND am.user_id = $2::uuid))"
    )
    dk_chu_y = f"(c.assigned_to IS NULL OR c.status IN ('assist', 'escalated') OR {sla_sql})"
    if xem_ht:
        dem_ht = await db.fetchrow(
            "SELECT "
            "  count(*) FILTER (WHERE c.state IN ('open', 'pending') "
            "    AND c.assigned_to IS NULL)::int AS chua_tiep_nhan, "
            f" count(*) FILTER (WHERE {sla_sql})::int AS qua_han_sla, "  # noqa: S608
            f" count(*) FILTER (WHERE c.state IN ('open', 'pending') AND {dk_chu_y})::int AS can_chu_y "
            f"FROM conversations c WHERE c.channel <> 'phong_thu' "
            f"AND {sql_khong_phai_hoi_thoai_phong_thu('c')} AND {pham_vi_ht}",
            xem_moi_ht, uid,
        )
        hoi_thoai_chua_tiep_nhan = int(dem_ht["chua_tiep_nhan"] or 0) if dem_ht else 0
        hoi_thoai_qua_han_sla = int(dem_ht["qua_han_sla"] or 0) if dem_ht else 0
        so_hoi_thoai_can_chu_y = int(dem_ht["can_chu_y"] or 0) if dem_ht else 0

        ht_rows = await db.fetch(
            "SELECT c.id, c.channel, c.nen_tang, c.status, c.mode, c.assigned_to, "
            "       nd.ho_ten AS phu_trach_ten, ca.display_name AS kenh_ten, "
            "       coalesce(ct.display_name, c.customer_name, 'Khách') AS khach_ten, "
            f"      c.updated_at, {sla_sql} AS sla_qua_han, "
            "       (c.assigned_to IS NULL) AS chua_tiep_nhan, "
            "       (c.status IN ('assist', 'escalated') OR c.mode = 'human') AS cho_nguoi "
            "FROM conversations c "
            "LEFT JOIN contacts ct ON ct.id = c.contact_id "
            "LEFT JOIN nguoi_dung nd ON nd.id = c.assigned_to "
            "LEFT JOIN channel_accounts ca ON ca.id = c.account_id "
            f"WHERE c.channel <> 'phong_thu' AND {sql_khong_phai_hoi_thoai_phong_thu('c')} "
            "AND c.state IN ('open', 'pending') "  # noqa: S608
            f"  AND {pham_vi_ht} AND {dk_chu_y} "
            f"ORDER BY {sla_sql} DESC, (c.status = 'escalated') DESC, "
            "         (c.assigned_to IS NULL) DESC, c.updated_at ASC "
            "LIMIT 5",
            xem_moi_ht, uid,
        )
        for r in ht_rows:
            ly_do = [
                nhan for co_dk, nhan in (
                    (r["sla_qua_han"], "Quá hạn SLA"),
                    (r["chua_tiep_nhan"], "Chưa tiếp nhận"),
                    (r["cho_nguoi"], "Chờ nhân viên trả lời"),
                ) if co_dk
            ]
            kenh_ma = r["nen_tang"] or r["channel"] or "kenh"
            hoi_thoai_can_chu_y.append({
                "id": str(r["id"]),
                "khach_ten": r["khach_ten"],
                "kenh": kenh_ma,
                "kenh_nhan": tb_nb.TEN_KENH.get(kenh_ma, r["kenh_ten"] or kenh_ma),
                "kenh_ten": r["kenh_ten"] or "",
                "phu_trach": r["phu_trach_ten"],
                "sla_qua_han": bool(r["sla_qua_han"]),
                "ly_do": ly_do,
                "cap_nhat_luc": r["updated_at"].isoformat() if r["updated_at"] else None,
            })

    # B3. Công việc cần xử lý (dùng chung `cong_viec.dem_theo_pham_vi`)
    dem_cv = await cv.dem_theo_pham_vi(nguoi)

    # B4 & E. Nhân viên ĐANG TRONG CA (không liệt kê người chưa xếp ca hoặc ngoài ca)
    nv_rows = await db.fetch(
        "SELECT nd.id, coalesce(nd.ho_ten, nd.ten_dang_nhap) AS ten, "
        "       (SELECT count(*)::int FROM conversations c "
        "        WHERE c.assigned_to = nd.id AND c.channel <> 'phong_thu' "
        f"         AND {sql_khong_phai_hoi_thoai_phong_thu('c')} "
        f"         AND c.state IN ('open', 'pending') AND {pham_vi_ht}) AS hoi_thoai_mo "  # noqa: S608
        "FROM nguoi_dung nd "
        "WHERE NOT nd.khoa "
        "  AND EXISTS (SELECT 1 FROM ca_truc ct WHERE ct.nguoi_dung_id = nd.id) "
        "  AND dang_trong_ca(nd.id, now()) "
        "  AND NOT EXISTS (SELECT 1 FROM ca_nghi cn WHERE cn.nguoi_dung_id = nd.id "
        "                  AND now() >= cn.tu_luc AND now() < cn.den_luc) "
        "  AND ($1::bool OR nd.id = $2::uuid "
        "       OR EXISTS (SELECT 1 FROM account_memberships am1 "
        "                  JOIN account_memberships am2 ON am2.account_id = am1.account_id "
        "                  WHERE am1.user_id = nd.id AND am2.user_id = $2::uuid)) "
        "ORDER BY ten",
        xem_moi_ht, uid,
    )
    nhan_vien_ds = [
        {
            "id": str(r["id"]),
            "ten": r["ten"],
            "dang_trong_ca": True,
            "dang_nghi": False,
            "co_lich": True,
            "trang_thai_ca": "Đang trong ca",
            "hoi_thoai_dang_mo": int(r["hoi_thoai_mo"] or 0) if xem_ht else None,
        }
        for r in nv_rows
    ]

    # D. Sự cố cần chú ý (dùng chung helper từ `outbox` và `channel_accounts`, tối đa 5 mục/nhóm)
    tin_nhan_loi = (
        await lay_tin_loi_pham_vi(xem_moi=xem_moi_ht, uid=uid, limit=5)
        if duoc_phep(nguoi, "outbox.doc") else None
    )
    kq_kenh = (
        await lay_kenh_can_xac_thuc(
            uid, is_admin=(duoc_phep(nguoi, "kenh.sua") or xem_moi_ht), limit=5
        )
        if duoc_phep(nguoi, "kenh.doc") else None
    )

    return {
        "ca_cua_toi": ca_cua_toi,
        "chi_so": {
            "hoi_thoai_chua_tiep_nhan": hoi_thoai_chua_tiep_nhan,
            "hoi_thoai_qua_han_sla": hoi_thoai_qua_han_sla,
            "cong_viec_can_xu_ly": int(dem_cv["can_xu_ly"]),
            "cong_viec_qua_han": int(dem_cv["qua_han"]),
            "nhan_vien_trong_ca": len(nhan_vien_ds),
        },
        "so_hoi_thoai_can_chu_y": so_hoi_thoai_can_chu_y,
        "hoi_thoai_can_chu_y": hoi_thoai_can_chu_y,
        "su_co": {
            "tin_nhan_loi": tin_nhan_loi,
            "kenh_can_xac_thuc": kq_kenh["muc"] if kq_kenh is not None else None,
            "so_kenh_can_xac_thuc": kq_kenh["so_luong"] if kq_kenh is not None else None,
        },
        "nhan_vien_trong_ca": nhan_vien_ds,
    }
