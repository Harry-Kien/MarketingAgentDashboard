"""
API nguồn tri thức Google (BA-AI-01): thêm/sửa/xoá nguồn, đồng bộ ngay.

Quyền dùng lại đúng cặp của kho tri thức (`cau_hinh.doc` / `cau_hinh.sua`)
và đúng chốt phạm vi tài khoản (`tri_thuc_api._account_scope`): nguồn là
một cách NẠP tài liệu vào kho, không phải một kho thứ hai — tách quyền ra
là người không sửa được kho vẫn đổ được tài liệu vào kho qua cửa này.

Prefix `/api/nguon-tri-thuc`, KHÔNG `/api/knowledge/sources`: route
`/api/knowledge/{document_id}` (UUID) đăng ký trước sẽ nuốt mất "sources"
và trả 422 thay vì tới đây.
"""
from __future__ import annotations

from datetime import datetime
from typing import Literal
from uuid import UUID

import asyncpg
from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field

from agent import db
from agent.operations.lich_lam_viec import VN
from agent.tri_thuc import dong_bo_google, google_api

from agent.api.phu_thuoc import can_quyen
from agent.api.knowledge.tri_thuc_api import _account_scope, _actor

router = APIRouter(prefix="/api/nguon-tri-thuc")


class NguonBody(BaseModel):
    account_id: UUID
    ten: str = Field(min_length=1, max_length=200)
    lien_ket: str = Field(min_length=10, max_length=500)
    loai: Literal["google_docs", "google_sheets", "google_drive"] | None = None
    che_do_xuat_ban: Literal["tu_dong", "can_duyet"] = "can_duyet"
    audience_scope: Literal["customer_public", "internal_only"] = "customer_public"
    item_codes: list[str] = Field(default_factory=list, max_length=200)
    effective_from: datetime | None = None
    effective_to: datetime | None = None
    chu_ky_phut: int = Field(default=60, ge=5, le=10080)
    pham_vi_sheet: str | None = Field(default=None, max_length=200)
    bat: bool = True


def _gio(t: datetime | None) -> datetime | None:
    """Ngày giờ không múi -> giờ Việt Nam. Ô ngày của trình duyệt không mang múi."""
    if t is None or t.tzinfo is not None:
        return t
    return t.replace(tzinfo=VN)


def _chuan_hoa(body: NguonBody) -> dict:
    try:
        loai, ma = google_api.phan_tich_lien_ket(body.lien_ket, body.loai)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    tu, den = _gio(body.effective_from), _gio(body.effective_to)
    if tu and den and den <= tu:
        raise HTTPException(422, "Ngày hết hiệu lực phải sau ngày bắt đầu hiệu lực")
    ma_hang = [m.strip() for m in body.item_codes if m.strip()]
    return {
        "ten": body.ten.strip(), "loai": loai, "ma_ngoai": ma,
        "url_goc": body.lien_ket.strip() if body.lien_ket.strip().startswith("http") else None,
        "pham_vi_sheet": (body.pham_vi_sheet or "").strip() or None,
        "che_do_xuat_ban": body.che_do_xuat_ban, "audience_scope": body.audience_scope,
        "item_codes": ma_hang, "effective_from": tu, "effective_to": den,
        "chu_ky_phut": body.chu_ky_phut, "bat": body.bat,
    }


def _ra(r: dict) -> dict:
    return {
        "id": str(r["id"]),
        "account_id": str(r["account_id"]) if r["account_id"] else None,
        "ten": r["ten"], "loai": r["loai"], "ma_ngoai": r["ma_ngoai"],
        "url_goc": r["url_goc"], "pham_vi_sheet": r["pham_vi_sheet"],
        "che_do_xuat_ban": r["che_do_xuat_ban"], "audience_scope": r["audience_scope"],
        "item_codes": list(r["item_codes"] or []),
        "effective_from": r["effective_from"].isoformat() if r["effective_from"] else None,
        "effective_to": r["effective_to"].isoformat() if r["effective_to"] else None,
        "bat": r["bat"], "chu_ky_phut": r["chu_ky_phut"],
        "trang_thai": r["trang_thai"], "loi_cuoi": r["loi_cuoi"],
        "ket_qua_cuoi": r["ket_qua_cuoi"] or {},
        "dong_bo_luc": r["dong_bo_luc"].isoformat() if r["dong_bo_luc"] else None,
        "dong_bo_xong_luc": r["dong_bo_xong_luc"].isoformat() if r["dong_bo_xong_luc"] else None,
        "so_tai_lieu": int(r.get("so_tai_lieu") or 0),
    }


async def _nguon_trong_pham_vi(nguon_id: UUID, account_id: UUID, user: dict) -> tuple[dict, UUID | None]:
    scope = await _account_scope(account_id, user)
    row = await db.fetchrow(
        "SELECT * FROM nguon_tri_thuc WHERE id=$1 AND account_id IS NOT DISTINCT FROM $2",
        nguon_id, scope,
    )
    if row is None:
        raise HTTPException(404, "Không tìm thấy nguồn tri thức trong tài khoản")
    return row, scope


@router.get("")
async def liet_ke_nguon(
    account_id: UUID = Query(...),
    user: dict = Depends(can_quyen("cau_hinh.doc")),
) -> dict:
    scope = await _account_scope(account_id, user)
    rows = await db.fetch(
        """
        SELECT n.*, (
            SELECT count(*) FROM documents d
            WHERE d.nguon_tri_thuc_id=n.id AND d.lifecycle_status <> 'archived'
        ) AS so_tai_lieu
        FROM nguon_tri_thuc n
        WHERE n.account_id IS NOT DISTINCT FROM $1
        ORDER BY n.tao_luc DESC
        """,
        scope,
    )
    nhip = await db.fetchrow(
        "SELECT last_seen_at FROM worker_heartbeats WHERE worker_name=$1",
        dong_bo_google.WORKER,
    )
    return {
        "google": google_api.trang_thai_cau_hinh(),
        "vong_nen_luc": nhip["last_seen_at"].isoformat() if nhip else None,
        "nguon": [_ra(r) for r in rows],
    }


@router.post("", status_code=status.HTTP_201_CREATED)
async def them_nguon(
    body: NguonBody,
    user: dict = Depends(can_quyen("cau_hinh.sua")),
) -> dict:
    scope = await _account_scope(body.account_id, user)
    d = _chuan_hoa(body)
    actor, _ = _actor(user)
    try:
        row = await db.fetchrow(
            """
            INSERT INTO nguon_tri_thuc (
                account_id, ten, loai, ma_ngoai, url_goc, pham_vi_sheet,
                che_do_xuat_ban, audience_scope, item_codes, effective_from,
                effective_to, chu_ky_phut, bat, tao_boi
            ) VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,$13,$14)
            RETURNING *
            """,
            scope, d["ten"], d["loai"], d["ma_ngoai"], d["url_goc"], d["pham_vi_sheet"],
            d["che_do_xuat_ban"], d["audience_scope"], d["item_codes"], d["effective_from"],
            d["effective_to"], d["chu_ky_phut"], d["bat"], actor,
        )
    except asyncpg.UniqueViolationError as exc:
        raise HTTPException(409, "Tệp/thư mục Google này đã là một nguồn của kho") from exc
    assert row is not None
    await db.log_event("tri_thuc.nguon_them", actor=actor, ref_id=row["id"],
                       loai=d["loai"], che_do=d["che_do_xuat_ban"], audience=d["audience_scope"])
    return _ra(row)


@router.put("/{nguon_id}")
async def sua_nguon(
    nguon_id: UUID,
    body: NguonBody,
    user: dict = Depends(can_quyen("cau_hinh.sua")),
) -> dict:
    cu, scope = await _nguon_trong_pham_vi(nguon_id, body.account_id, user)
    d = _chuan_hoa(body)
    if (d["loai"], d["ma_ngoai"]) != (cu["loai"], cu["ma_ngoai"]):
        # Đổi tệp gốc của một nguồn là một nguồn KHÁC: tài liệu cũ mang
        # source_ref của tệp cũ, giữ chung nguồn là lần đồng bộ sau lưu trữ
        # sạch chúng như "đã mất". Bắt người ta xoá rồi thêm cho rõ ràng.
        raise HTTPException(422, "Không đổi được tệp gốc của nguồn — xoá nguồn rồi thêm nguồn mới")
    actor, _ = _actor(user)
    row = await db.fetchrow(
        """
        UPDATE nguon_tri_thuc
        SET ten=$2, url_goc=coalesce($3, url_goc), pham_vi_sheet=$4,
            che_do_xuat_ban=$5, audience_scope=$6, item_codes=$7,
            effective_from=$8, effective_to=$9, chu_ky_phut=$10, bat=$11,
            sua_luc=now()
        WHERE id=$1 RETURNING *
        """,
        nguon_id, d["ten"], d["url_goc"], d["pham_vi_sheet"], d["che_do_xuat_ban"],
        d["audience_scope"], d["item_codes"], d["effective_from"], d["effective_to"],
        d["chu_ky_phut"], d["bat"],
    )
    assert row is not None
    await dong_bo_google.ap_meta_nguon(nguon_id)
    await db.log_event("tri_thuc.nguon_sua", actor=actor, ref_id=nguon_id,
                       che_do=d["che_do_xuat_ban"], audience=d["audience_scope"], bat=d["bat"])
    return _ra(row)


class TaiKhoanBody(BaseModel):
    account_id: UUID


@router.post("/{nguon_id}/dong-bo")
async def dong_bo_ngay(
    nguon_id: UUID,
    body: TaiKhoanBody,
    user: dict = Depends(can_quyen("cau_hinh.sua")),
) -> dict:
    await _nguon_trong_pham_vi(nguon_id, body.account_id, user)
    cau_hinh = google_api.trang_thai_cau_hinh()
    if not cau_hinh["san_sang"]:
        raise HTTPException(409, cau_hinh["ly_do"])
    actor, _ = _actor(user)
    kq = await dong_bo_google.dong_bo_nguon(nguon_id, actor=actor)
    if kq.get("dang_chay"):
        raise HTTPException(409, "Nguồn này đang được đồng bộ — đợi lượt đang chạy xong")
    return kq


@router.delete("/{nguon_id}")
async def xoa_nguon(
    nguon_id: UUID,
    account_id: UUID = Query(...),
    user: dict = Depends(can_quyen("cau_hinh.sua")),
) -> dict:
    """Gỡ nguồn: tài liệu của nó thôi làm căn cứ NGAY (lưu trữ), lịch sử còn nguyên."""
    await _nguon_trong_pham_vi(nguon_id, account_id, user)
    actor, _ = _actor(user)
    async with db.pool().acquire() as conn:
        async with conn.transaction():
            rows = await conn.fetch(
                """
                UPDATE documents
                SET lifecycle_status='archived', luu_tru_ly_do='nguon_go', updated_at=now()
                WHERE nguon_tri_thuc_id=$1 AND lifecycle_status <> 'archived'
                RETURNING id
                """,
                nguon_id,
            )
            await conn.execute("DELETE FROM nguon_tri_thuc WHERE id=$1", nguon_id)
            await db.log_event("tri_thuc.nguon_xoa", actor=actor, ref_id=nguon_id,
                               conn=conn, so_tai_lieu_luu_tru=len(rows))
    return {"ok": True, "so_tai_lieu_luu_tru": len(rows)}
