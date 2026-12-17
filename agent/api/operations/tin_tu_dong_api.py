"""
API màn «Tin nhắn tự động» (agent/omnichannel/automation/tin_tu_dong.py) — BA-AI-06.

Quyền dùng lại `dinh_tuyen.doc` / `dinh_tuyen.sua`, cùng lý do với quy tắc
tự động (agent/api/operations/tu_dong_api.py): người được sửa định tuyến là người
được sửa ai nhận tin gì. Thêm cặp quyền riêng là thêm một ô quản trị viên
phải nhớ cấp — quên cấp thì không ai bật được tin chào mừng.

Kiểm ở MÁY CHỦ bằng `tin_tu_dong.chuan_hoa` (thuần, có test): cụm cấm
quảng cáo mỹ phẩm, câu từ khoá đang bật mà không có từ khoá, kênh lạ — tất
cả 422 ngay lúc lưu, không đợi tới lúc gửi khách mới hỏng.

Danh sách trả kèm BẢNG NHƯỜNG và CHÍNH SÁCH lấy thẳng từ mã: dashboard vẽ
đúng thứ mã chạy, không có bản giải thích viết tay nào để lệch.
"""
from __future__ import annotations

from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from agent import db
from agent.operations import gio_lam_viec
from agent.omnichannel.automation import tin_tu_dong, tu_dong

from agent.api.phu_thuoc import can_quyen

router = APIRouter(prefix="/api/tin-tu-dong", tags=["tin-tu-dong"])


class TinIn(BaseModel):
    loai: str
    ten: str = Field(min_length=1, max_length=80)
    noi_dung: str = Field(min_length=1, max_length=2000)
    bat: bool = True
    thu_tu: int | None = Field(default=None, ge=0, le=10000)
    tu_khoa: list[str] = Field(default_factory=list, max_length=tin_tu_dong.TOI_DA_TU_KHOA)
    kenh: list[str] = Field(default_factory=list, max_length=20)
    khung_gio: str = "moi_luc"
    so_phut: int = Field(default=10, ge=1, le=1440)
    tra_loi_thay_ai: bool = False


def _chuan(body: TinIn) -> dict[str, Any]:
    try:
        return tin_tu_dong.chuan_hoa(body.model_dump(), kenh_hop_le=tu_dong.KENH)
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
    return d


def _ai(nguoi: dict) -> str:
    return str(nguoi.get("ten_dang_nhap") or "?")


@router.get("")
async def danh_sach(_q: dict = Depends(can_quyen("dinh_tuyen.doc"))) -> dict[str, Any]:
    rows = await db.fetch(
        "SELECT * FROM tin_tu_dong ORDER BY "
        "array_position(ARRAY['tu_khoa','ngoai_gio','chao_mung','vang_mat'], loai), "
        "thu_tu, tao_luc, id")
    # Đếm 7 ngày theo từng câu: câu bật mà 0 lần gửi suốt tuần là câu
    # người ta tưởng đang chạy — hiện số ra để thấy, đừng để tin.
    dem = await db.fetch(
        "SELECT tin_tu_dong_id, ket_qua, count(*) AS n FROM tin_tu_dong_lan_gui "
        "WHERE luc > now() - interval '7 days' AND tin_tu_dong_id IS NOT NULL "
        "GROUP BY tin_tu_dong_id, ket_qua")
    theo: dict[str, dict[str, int]] = {}
    for r in dem:
        theo.setdefault(str(r["tin_tu_dong_id"]), {})[r["ket_qua"]] = int(r["n"])
    ra = []
    for r in rows:
        d = _dong(r)
        d["dem_7_ngay"] = theo.get(d["id"], {})
        ra.append(d)
    return {
        "tin": ra,
        "loai": [{"ma": m, "ten": tin_tu_dong.TEN_LOAI[m]} for m in tin_tu_dong.LOAI],
        "uu_tien": list(tin_tu_dong.UU_TIEN_TIN_VAO),
        "khung_gio": list(tin_tu_dong.KHUNG_GIO),
        "kenh": list(tu_dong.KENH),
        "bang_nhuong": tin_tu_dong.BANG_NHUONG,
        "chinh_sach": list(tin_tu_dong.CHINH_SACH),
        "trong_gio": gio_lam_viec.dang_trong_gio(),
    }


@router.post("", status_code=201)
async def tao(body: TinIn, nguoi: dict = Depends(can_quyen("dinh_tuyen.sua"))) -> dict[str, Any]:
    d = _chuan(body)
    if body.thu_tu is None:
        # Câu mới xuống CUỐI nhóm cùng loại — thêm một câu không được lặng
        # lẽ chen lên trên câu người ta đã xếp.
        r0 = await db.fetchrow(
            "SELECT coalesce(max(thu_tu), 90) + 10 AS n FROM tin_tu_dong WHERE loai=$1",
            d["loai"])
        d["thu_tu"] = min(int(r0["n"]) if r0 else 100, 10000)
    r = await db.fetchrow_chac(
        "INSERT INTO tin_tu_dong (loai, ten, noi_dung, bat, thu_tu, tu_khoa, kenh, khung_gio, "
        "so_phut, tra_loi_thay_ai, tao_boi) "
        "VALUES ($1,$2,$3,$4,$5,$6::text[],$7::text[],$8,$9,$10,$11) RETURNING *",
        d["loai"], d["ten"], d["noi_dung"], d["bat"], d["thu_tu"], d["tu_khoa"], d["kenh"],
        d["khung_gio"], d["so_phut"], d["tra_loi_thay_ai"], UUID(str(nguoi["id"])))
    await db.log_event("tin_tu_dong.tao", ref_id=str(r["id"]), actor=_ai(nguoi),
                       loai=d["loai"], ten=d["ten"])
    return _dong(r)


@router.put("/{tin_id}")
async def sua(tin_id: UUID, body: TinIn,
              nguoi: dict = Depends(can_quyen("dinh_tuyen.sua"))) -> dict[str, Any]:
    d = _chuan(body)
    r = await db.fetchrow(
        "UPDATE tin_tu_dong SET loai=$2, ten=$3, noi_dung=$4, bat=$5, "
        "thu_tu=coalesce($6, thu_tu), tu_khoa=$7::text[], kenh=$8::text[], khung_gio=$9, "
        "so_phut=$10, tra_loi_thay_ai=$11, sua_luc=now() WHERE id=$1 RETURNING *",
        tin_id, d["loai"], d["ten"], d["noi_dung"], d["bat"], body.thu_tu, d["tu_khoa"],
        d["kenh"], d["khung_gio"], d["so_phut"], d["tra_loi_thay_ai"])
    if r is None:
        raise HTTPException(404, "Không thấy tin tự động.")
    await db.log_event("tin_tu_dong.sua", ref_id=str(tin_id), actor=_ai(nguoi),
                       loai=d["loai"], ten=d["ten"], bat=d["bat"])
    return _dong(r)


@router.delete("/{tin_id}")
async def xoa(tin_id: UUID, nguoi: dict = Depends(can_quyen("dinh_tuyen.sua"))) -> dict[str, Any]:
    # Nhật ký lần gửi giữ lại (FK SET NULL): xoá câu không được xoá dấu vết
    # khách đã nhận gì.
    r = await db.fetchrow("DELETE FROM tin_tu_dong WHERE id=$1 RETURNING loai, ten", tin_id)
    if r is None:
        raise HTTPException(404, "Không thấy tin tự động.")
    await db.log_event("tin_tu_dong.xoa", ref_id=str(tin_id), actor=_ai(nguoi),
                       loai=r["loai"], ten=r["ten"])
    return {"ok": True}


class SapXepIn(BaseModel):
    ids: list[UUID] = Field(min_length=1, max_length=1000)


@router.post("/sap-xep")
async def sap_xep(body: SapXepIn,
                  nguoi: dict = Depends(can_quyen("dinh_tuyen.sua"))) -> dict[str, Any]:
    """Đặt thứ tự theo đúng danh sách gửi lên (10, 20, 30…) — nút ↑ ↓."""
    ids = list(dict.fromkeys(body.ids))
    async with db.pool().acquire() as conn, conn.transaction():
        co = {r["id"] for r in await conn.fetch(
            "SELECT id FROM tin_tu_dong WHERE id = ANY($1::uuid[])", ids)}
        thieu = [str(i) for i in ids if i not in co]
        if thieu:
            raise HTTPException(404, f"Không thấy tin tự động: {', '.join(thieu[:5])}")
        for i, tid in enumerate(ids):
            await conn.execute("UPDATE tin_tu_dong SET thu_tu=$2, sua_luc=now() WHERE id=$1",
                               tid, min((i + 1) * 10, 10000))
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
        gioi_han, ket_qua)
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
