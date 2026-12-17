"""Route màn Phân tích: kiểm quyền, đọc bộ lọc. Định nghĩa số liệu ở agent/operations/phan_tich.py."""
from __future__ import annotations

import uuid
from datetime import date
from typing import Any

from fastapi import APIRouter, Depends, Query

from agent import db
from agent.core.nen_tang import (
    THU_TU_NEN_TANG,
    TEN_NEN_TANG,
    sql_khong_phai_don_phong_thu,
    sql_khong_phai_hoi_thoai_phong_thu,
    sql_khong_phai_tai_khoan_phong_thu,
)

from agent.api.operations.bao_cao_nhan_vien import _khoang, kiem_ho_so as _kiem_ho_so
from agent.api.phu_thuoc import _xem_tat_ca_kenh, can_quyen
from agent.operations.phan_tich import (  # noqa: F401 -- tên cũ, nơi gọi và test vẫn dùng
    _SQL_NT_CONV,
    _SQL_NT_DON_NGOAI,
    co_nguoi_can_thiep,
    tinh,
)

router = APIRouter(prefix="/api/phan-tich", tags=["phan-tich"])


@router.get("")
async def phan_tich(
    tu: date | None = Query(None), den: date | None = Query(None),
    account_id: uuid.UUID | None = Query(None),
    kenh: str | None = Query(None, max_length=40),
    nhan_vien: uuid.UUID | None = Query(None),
    ho_so: str | None = Query(None, max_length=40),
    nguoi: dict = Depends(can_quyen("bao_cao.doc")),
) -> dict[str, Any]:
    tu, den = _khoang(tu, den)
    return await tinh(tu, den, xem_het=_xem_tat_ca_kenh(nguoi),
                      nguoi_id=uuid.UUID(str(nguoi["id"])), account_id=account_id,
                      kenh=kenh, nhan_vien=nhan_vien, ho_so=_kiem_ho_so(ho_so))


@router.get("/bo-loc")
async def bo_loc(nguoi: dict = Depends(can_quyen("bao_cao.doc"))) -> dict[str, Any]:
    """Lựa chọn cho các ô lọc — kênh chỉ gồm kênh người hỏi được thấy."""
    xem_het = _xem_tat_ca_kenh(nguoi)
    nid = uuid.UUID(str(nguoi["id"]))
    tai_khoan = await db.fetch(
        f"SELECT tk.id, tk.display_name, tk.channel FROM channel_accounts tk "
        f"WHERE {sql_khong_phai_tai_khoan_phong_thu('tk')} "
        "AND ($1 OR EXISTS (SELECT 1 FROM account_memberships am "
        "                    WHERE am.account_id = tk.id AND am.user_id = $2)) "
        "ORDER BY tk.display_name", xem_het, nid)
    nen_tang = await db.fetch(
        f"SELECT DISTINCT kenh FROM ("
        f"  SELECT {_SQL_NT_CONV} AS kenh FROM conversations c "
        "  LEFT JOIN channel_accounts tk ON tk.id = c.account_id "
        f"  WHERE c.channel <> 'phong_thu' AND {sql_khong_phai_hoi_thoai_phong_thu('c')} "
        "    AND ($1 OR EXISTS (SELECT 1 FROM account_memberships am "
        "        WHERE am.account_id = c.account_id AND am.user_id = $2)) "
        "  UNION "
        f"  SELECT {_SQL_NT_DON_NGOAI} AS kenh FROM orders o "
        f"  WHERE o.channel <> 'phong_thu' AND {sql_khong_phai_don_phong_thu('o')} "
        "    AND o.conversation_id IS NULL AND $1"
        ") x", xem_het, nid)
    thu_tu_nt = {m: i for i, m in enumerate(THU_TU_NEN_TANG)}
    ds_kenh = sorted(
        {r["kenh"] for r in nen_tang if r["kenh"] and r["kenh"] != "phong_thu"},
        key=lambda x: (thu_tu_nt.get(x, 99), TEN_NEN_TANG.get(x, x)),
    )
    nhan_vien = await db.fetch(
        "SELECT id, coalesce(nullif(ho_ten, ''), ten_dang_nhap) AS ten, khoa FROM nguoi_dung "
        "ORDER BY khoa, 2")
    ho_so = await db.fetch("SELECT id, ten, bat FROM agent_ho_so ORDER BY ten")
    return {
        "tai_khoan": [{"id": str(r["id"]), "ten": r["display_name"], "kenh": r["channel"]}
                      for r in tai_khoan],
        "kenh": ds_kenh,
        "nhan_vien": [{"id": str(r["id"]), "ten": r["ten"], "khoa": r["khoa"]} for r in nhan_vien],
        "ho_so": [{"id": "mac_dinh", "ten": "Mặc định"}]
                 + [{"id": str(r["id"]), "ten": r["ten"], "bat": r["bat"]} for r in ho_so],
    }
