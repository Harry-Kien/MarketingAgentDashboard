"""
API màn «Tin nhắn tự động» (agent/omnichannel/automation/tin_tu_dong.py) — BA-AI-06.

Quyền dùng lại `dinh_tuyen.doc` / `dinh_tuyen.sua` (cùng nhóm quyền vận hành
Cấu hình chung: Tin nhắn tự động, SLA và Điều phối hội thoại).

Mọi cấu hình lưu vào đều qua `tin_tu_dong.chuan_hoa` (HTTP 422): chặn cụm cấm
quảng cáo mỹ phẩm, từ khóa rỗng khi đang bật, tùy chọn Trả lời thay AI đã bỏ,
khung giờ tùy chỉnh sai định dạng và mọi cặp mâu thuẫn giữa loại tin nhắn với
đối tượng nhận, thời gian trả lời hoặc tần suất gửi.
"""
from __future__ import annotations

from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from agent import db
from agent.api.phu_thuoc import can_quyen
from agent.omnichannel.automation import tin_tu_dong
from agent.operations import gio_lam_viec

router = APIRouter(prefix="/api/tin-tu-dong", tags=["tin-tu-dong"])


class TinIn(BaseModel):
    loai: str
    ten: str = Field(min_length=1, max_length=80)
    noi_dung: str = Field(min_length=1, max_length=2000)
    bat: bool = True
    thu_tu: int | None = Field(default=None, ge=0, le=10000)
    tu_khoa: list[str] = Field(default_factory=list, max_length=tin_tu_dong.TOI_DA_TU_KHOA)
    kenh: list[str] = Field(default_factory=list, max_length=20)
    doi_tuong: str = "tat_ca"
    khung_gio: str | None = None
    gio_bat_dau: str | None = None
    gio_ket_thuc: str | None = None
    ngay_trong_tuan: list[int] = Field(default_factory=list, max_length=7)
    tan_suat: str | None = None
    so_phut: int = Field(default=10, ge=1, le=1440)
    tra_loi_thay_ai: bool = False


class BatIn(BaseModel):
    bat: bool


class SapXepIn(BaseModel):
    ids: list[UUID] = Field(min_length=1, max_length=1000)


def _chuan(body: TinIn) -> dict[str, Any]:
    try:
        return tin_tu_dong.chuan_hoa(body.model_dump(), kenh_hop_le=tin_tu_dong.KENH)
    except tin_tu_dong.TinTuDongHong as exc:
        raise HTTPException(422, str(exc)) from exc


def _dong(r) -> dict[str, Any]:
    d = dict(r)
    for k in ("id", "tao_boi", "nguon_quy_tac_id"):
        if d.get(k) is not None:
            d[k] = str(d[k])
    for k in ("tao_luc", "sua_luc"):
        if d.get(k) is not None:
            d[k] = d[k].isoformat()
    d["tu_khoa"] = list(d.get("tu_khoa") or [])
    d["kenh"] = list(d.get("kenh") or [])
    d["ngay_trong_tuan"] = [int(x) for x in (d.get("ngay_trong_tuan") or [])]
    d["doi_tuong"] = str(d.get("doi_tuong") or "tat_ca")
    loai = str(d.get("loai") or "")
    d["tan_suat"] = str(d.get("tan_suat") or tin_tu_dong.TAN_SUAT_MAC_DINH.get(loai, "mot_lan_24h"))
    d.pop("tra_loi_thay_ai", None)
    return d


def _ai(nguoi: dict) -> str:
    return str(nguoi.get("ten_dang_nhap") or "?")


@router.get("")
async def danh_sach(_q: dict = Depends(can_quyen("dinh_tuyen.doc"))) -> dict[str, Any]:
    rows = await db.fetch(
        "SELECT * FROM tin_tu_dong ORDER BY "
        "array_position(ARRAY['chao_mung','ngoai_gio','vang_mat','tu_khoa'], loai), "
        "thu_tu, tao_luc, id"
    )
    dem = await db.fetch(
        "SELECT tin_tu_dong_id, ket_qua, count(*) AS n FROM tin_tu_dong_lan_gui "
        "WHERE luc > now() - interval '7 days' AND tin_tu_dong_id IS NOT NULL "
        "GROUP BY tin_tu_dong_id, ket_qua"
    )
    theo: dict[str, dict[str, int]] = {}
    for r in dem:
        theo.setdefault(str(r["tin_tu_dong_id"]), {})[r["ket_qua"]] = int(r["n"])
    ra = []
    for r in rows:
        d = _dong(r)
        d["dem_7_ngay"] = theo.get(d["id"], {})
        ra.append(d)
    ai_dang_bat = await tin_tu_dong.ai_toan_cuc_dang_bat()
    return {
        "tin": ra,
        "loai": [{"ma": m, "ten": tin_tu_dong.TEN_LOAI[m]} for m in tin_tu_dong.LOAI],
        "doi_tuong": [{"ma": m, "ten": tin_tu_dong.TEN_DOI_TUONG[m]} for m in tin_tu_dong.DOI_TUONG],
        "doi_tuong_theo_loai": {k: list(v) for k, v in tin_tu_dong.DOI_TUONG_THEO_LOAI.items()},
        "khung_gio": [{"ma": m, "ten": tin_tu_dong.TEN_KHUNG_GIO[m]} for m in tin_tu_dong.KHUNG_GIO],
        "khung_gio_theo_loai": {k: list(v) for k, v in tin_tu_dong.KHUNG_GIO_THEO_LOAI.items()},
        "tan_suat": [{"ma": m, "ten": tin_tu_dong.TEN_TAN_SUAT[m]} for m in tin_tu_dong.TAN_SUAT],
        "tan_suat_theo_loai": {k: list(v) for k, v in tin_tu_dong.TAN_SUAT_THEO_LOAI.items()},
        "kenh": list(tin_tu_dong.KENH),
        "trong_gio": gio_lam_viec.dang_trong_gio(),
        "ai_dang_bat": ai_dang_bat,
    }


@router.post("", status_code=201)
async def tao(body: TinIn, nguoi: dict = Depends(can_quyen("dinh_tuyen.sua"))) -> dict[str, Any]:
    d = _chuan(body)
    if body.thu_tu is None:
        r0 = await db.fetchrow(
            "SELECT coalesce(max(thu_tu), 90) + 10 AS n FROM tin_tu_dong WHERE loai=$1",
            d["loai"],
        )
        d["thu_tu"] = min(int(r0["n"]) if r0 else 100, 10000)
    r = await db.fetchrow_chac(
        "INSERT INTO tin_tu_dong (loai, ten, noi_dung, bat, thu_tu, tu_khoa, kenh, "
        "doi_tuong, khung_gio, gio_bat_dau, gio_ket_thuc, ngay_trong_tuan, tan_suat, "
        "so_phut, tra_loi_thay_ai, tao_boi) "
        "VALUES ($1,$2,$3,$4,$5,$6::text[],$7::text[],$8,$9,$10,$11,$12::smallint[],$13,$14,false,$15) "
        "RETURNING *",
        d["loai"], d["ten"], d["noi_dung"], d["bat"], d["thu_tu"], d["tu_khoa"], d["kenh"],
        d["doi_tuong"], d["khung_gio"], d["gio_bat_dau"], d["gio_ket_thuc"],
        d["ngay_trong_tuan"], d["tan_suat"], d["so_phut"], UUID(str(nguoi["id"])),
    )
    await db.log_event(
        "tin_tu_dong.tao", ref_id=str(r["id"]), actor=_ai(nguoi),
        loai=d["loai"], ten=d["ten"],
    )
    return _dong(r)


@router.put("/{tin_id}")
async def sua(
    tin_id: UUID, body: TinIn,
    nguoi: dict = Depends(can_quyen("dinh_tuyen.sua")),
) -> dict[str, Any]:
    d = _chuan(body)
    r = await db.fetchrow(
        "UPDATE tin_tu_dong SET loai=$2, ten=$3, noi_dung=$4, bat=$5, "
        "thu_tu=coalesce($6, thu_tu), tu_khoa=$7::text[], kenh=$8::text[], "
        "doi_tuong=$9, khung_gio=$10, gio_bat_dau=$11, gio_ket_thuc=$12, "
        "ngay_trong_tuan=$13::smallint[], tan_suat=$14, so_phut=$15, "
        "tra_loi_thay_ai=false, sua_luc=now() WHERE id=$1 RETURNING *",
        tin_id, d["loai"], d["ten"], d["noi_dung"], d["bat"], body.thu_tu, d["tu_khoa"],
        d["kenh"], d["doi_tuong"], d["khung_gio"], d["gio_bat_dau"], d["gio_ket_thuc"],
        d["ngay_trong_tuan"], d["tan_suat"], d["so_phut"],
    )
    if r is None:
        raise HTTPException(404, "Không thấy tin tự động.")
    await db.log_event(
        "tin_tu_dong.sua", ref_id=str(tin_id), actor=_ai(nguoi),
        loai=d["loai"], ten=d["ten"], bat=d["bat"],
    )
    return _dong(r)


@router.patch("/{tin_id}/bat")
async def doi_bat(
    tin_id: UUID, body: BatIn,
    nguoi: dict = Depends(can_quyen("dinh_tuyen.sua")),
) -> dict[str, Any]:
    """Đổi trạng thái bật/tắt của một mẫu mà không làm lệch cấu hình khác đã lưu."""
    try:
        r = await tin_tu_dong.doi_bat_csdl(tin_id, body.bat)
    except tin_tu_dong.TinTuDongHong as exc:
        raise HTTPException(422, str(exc)) from exc
    if r is None:
        raise HTTPException(404, "Không thấy tin tự động.")
    await db.log_event(
        "tin_tu_dong.sua", ref_id=str(tin_id), actor=_ai(nguoi),
        loai=r["loai"], ten=r["ten"], bat=body.bat,
    )
    return _dong(r)


@router.delete("/{tin_id}")
async def xoa(tin_id: UUID, nguoi: dict = Depends(can_quyen("dinh_tuyen.sua"))) -> dict[str, Any]:
    # Nhật ký lần gửi giữ lại (FK SET NULL): xoá câu không được xoá dấu vết
    # khách đã nhận gì.
    r = await db.fetchrow("DELETE FROM tin_tu_dong WHERE id=$1 RETURNING loai, ten", tin_id)
    if r is None:
        raise HTTPException(404, "Không thấy tin tự động.")
    await db.log_event(
        "tin_tu_dong.xoa", ref_id=str(tin_id), actor=_ai(nguoi),
        loai=r["loai"], ten=r["ten"],
    )
    return {"ok": True}


@router.post("/sap-xep")
async def sap_xep(
    body: SapXepIn,
    nguoi: dict = Depends(can_quyen("dinh_tuyen.sua")),
) -> dict[str, Any]:
    """Đặt thứ tự theo đúng danh sách gửi lên (10, 20, 30…)."""
    ids = list(dict.fromkeys(body.ids))
    async with db.pool().acquire() as conn, conn.transaction():
        co = {r["id"] for r in await conn.fetch(
            "SELECT id FROM tin_tu_dong WHERE id = ANY($1::uuid[])", ids)}
        thieu = [str(i) for i in ids if i not in co]
        if thieu:
            raise HTTPException(404, f"Không thấy tin tự động: {', '.join(thieu[:5])}")
        for i, tid in enumerate(ids):
            await conn.execute(
                "UPDATE tin_tu_dong SET thu_tu=$2, sua_luc=now() WHERE id=$1",
                tid, min((i + 1) * 10, 10000),
            )
    await db.log_event("tin_tu_dong.sap_xep", actor=_ai(nguoi), so=len(ids))
    return {"ok": True, "so": len(ids)}


@router.get("/lan-gui")
async def lan_gui(
    gioi_han: int = Query(default=100, ge=1, le=500),
    ket_qua: str | None = Query(default=None, pattern="^(da_gui|bo_qua|hong)$"),
    _q: dict = Depends(can_quyen("dinh_tuyen.doc")),
) -> dict[str, Any]:
    """Nhật ký gửi/bỏ qua kèm lý do — trả lời câu «sao khách này không nhận tin chào»."""
    rows = await db.fetch(
        "SELECT g.id, g.tin_tu_dong_id, g.loai, g.conversation_id, g.ket_qua, g.ly_do, "
        "g.luc, t.ten AS ten_tin, c.customer_name "
        "FROM tin_tu_dong_lan_gui g "
        "LEFT JOIN tin_tu_dong t ON t.id = g.tin_tu_dong_id "
        "LEFT JOIN conversations c ON c.id = g.conversation_id "
        "WHERE ($2::text IS NULL OR g.ket_qua = $2) "
        "ORDER BY g.luc DESC, g.id DESC LIMIT $1",
        gioi_han, ket_qua,
    )
    ra = []
    for r in rows:
        d = dict(r)
        for k in ("tin_tu_dong_id", "conversation_id"):
            if d.get(k) is not None:
                d[k] = str(d[k])
        d["luc"] = d["luc"].isoformat()
        d["ten_loai"] = tin_tu_dong.TEN_LOAI.get(d["loai"], d["loai"])
        ra.append(d)
    return {"lan_gui": ra}
