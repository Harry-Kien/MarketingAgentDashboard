"""
Nhãn và ghi chú nội bộ theo hội thoại.

Mọi route đi qua `chan_neu_ngoai_kenh`: hội thoại của kênh không được giao
thì 404 — gắn nhãn hay đọc ghi chú bàn giao cũng là nhìn vào hội thoại ấy.

NHÃN chọn từ danh mục (migration 0056, `agent/operations/nhan.py`), không gõ chữ
tự do nữa. Đường cũ nhận TÊN nhãn (`{"nhan": "chờ hàng"}`) vẫn chạy, nhưng
chỉ tra tên trong danh mục — tên chưa có thì 422 chỉ đường sang Quản lý
nhãn, không tự tạo: tự tạo là quay lại đúng mớ "VIP"/"vip " cũ.

Ghi chú KHÔNG BAO GIỜ đi ra kênh. File này không import gì của outbox, và
test canh rằng tạo ghi chú không sinh `outbox_jobs` nào.
"""
from __future__ import annotations

from typing import Any
from uuid import UUID

import asyncpg
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from agent import db
from agent.operations import nhan as nhan_loi
from agent.security.xac_thuc import duoc_phep

from agent.api.phu_thuoc import can_quyen, chan_neu_ngoai_kenh

router = APIRouter(prefix="/api/inbox", tags=["inbox"])


class NhanIn(BaseModel):
    nhan_id: UUID | None = None
    # Đường cũ: tên nhãn. Chỉ tra danh mục, không tạo.
    nhan: str | None = Field(None, min_length=1, max_length=nhan_loi.TEN_TOI_DA)


class GhiChuIn(BaseModel):
    noi_dung: str = Field(min_length=1, max_length=5000)


def _actor(nguoi: dict) -> str:
    return str(nguoi.get("ten_dang_nhap") or "?")


async def _tim_id(conn, khoa: str | UUID | None, ten: str | None) -> UUID:
    """id nhãn hội thoại từ id, hoặc từ tên (đường cũ)."""
    if isinstance(khoa, UUID):
        return khoa
    if khoa:
        try:
            return UUID(str(khoa))
        except ValueError:
            ten = str(khoa)
    if not ten:
        raise HTTPException(422, "Cần nhan_id (chọn nhãn trong danh mục).")
    try:
        n = await nhan_loi.tim_theo_ten(conn, "hoi_thoai", ten)
    except nhan_loi.NhanHong as exc:
        raise HTTPException(422, str(exc)) from exc
    if n is None:
        raise HTTPException(422, (
            f"Chưa có nhãn hội thoại «{ten.strip()}» trong danh mục — tạo ở "
            "Cấu hình → Quản lý nhãn rồi chọn lại."))
    return UUID(str(n["id"]))


class TaoVaGanIn(BaseModel):
    ten: str = Field(min_length=1, max_length=200)
    mau: str | None = None


# Hội thoại người này THẤY — cùng mệnh đề với danh sách hộp thư
# (`inbox.py::list_conversations`). Đếm rộng hơn danh sách là "Khiếu nại (9)"
# mà bấm vào ra 2 dòng: người trực nghĩ bộ lọc hỏng.
_SQL_THAY = ("($1 OR EXISTS (SELECT 1 FROM account_memberships am "
             "WHERE am.account_id = cv.account_id AND am.user_id = $2))")
_SQL_MO = "cv.state IN ('open', 'pending')"


def _dong_loc(r: Any) -> dict[str, Any]:
    # `nhan` (tên) giữ cho mã cũ đọc chip lọc theo tên.
    return {"id": str(r["id"]), "nhan": r["ten"], "ten": r["ten"], "mau": r["mau"],
            "mo_ta": r["mo_ta"], "mau_chu": nhan_loi.mau_chu(r["mau"]),
            "dang_dung": r["dang_dung"], "so": int(r["so"]), "so_mo": int(r["so_mo"])}


@router.get("/nhan")
async def liet_ke_nhan(nguoi: dict = Depends(can_quyen("hoi_thoai.doc"))) -> dict[str, Any]:
    """
    Nuôi ô "Phân loại ▾" của hộp thư: mọi THẺ HỘI THOẠI đang dùng (kể cả
    chưa gắn đâu — Zalo cũng liệt kê đủ, chọn rồi thấy 0 là thông tin), cộng
    thẻ đã ngừng mà còn gắn (vẫn lọc được). `so` = mọi hội thoại người này
    thấy mang thẻ, `so_mo` = trong đó còn mở. Theo THỨ TỰ danh mục, không
    theo số đếm: thứ tự người quản lý đã kéo là thứ tự ở mọi nơi.

    `nhan_khach`: thẻ KHÁCH HÀNG, đếm hội thoại (người này thấy) của khách
    mang thẻ. Chỉ có khi có `khach.doc` — tên thẻ khách là thông tin về con
    người, cùng hàng rào với Customer 360.
    """
    xem_het = duoc_phep(nguoi, "hoi_thoai.xem_tat_ca")
    uid = UUID(str(nguoi["id"]))
    rows = await db.fetch(
        f"""
        SELECT n.id, n.ten, n.mau, n.mo_ta, n.dang_dung, n.thu_tu,
               count(cv.id) AS so, count(cv.id) FILTER (WHERE {_SQL_MO}) AS so_mo
        FROM nhan n
        LEFT JOIN hoi_thoai_gan_nhan g ON g.nhan_id = n.id
        LEFT JOIN conversations cv ON cv.id = g.conversation_id AND {_SQL_THAY}
        WHERE n.loai = 'hoi_thoai'
        GROUP BY n.id
        HAVING n.dang_dung OR count(cv.id) > 0
        ORDER BY n.thu_tu, lower(n.ten) LIMIT 200
        """, xem_het, uid)
    ra: dict[str, Any] = {"nhan": [_dong_loc(r) for r in rows]}
    if duoc_phep(nguoi, "khach.doc"):
        rows = await db.fetch(
            f"""
            SELECT n.id, n.ten, n.mau, n.mo_ta, n.dang_dung, n.thu_tu,
                   count(cv.id) AS so, count(cv.id) FILTER (WHERE {_SQL_MO}) AS so_mo
            FROM nhan n
            LEFT JOIN khach_gan_nhan g ON g.nhan_id = n.id
            LEFT JOIN conversations cv ON cv.contact_id = g.contact_id AND {_SQL_THAY}
            WHERE n.loai = 'khach'
            GROUP BY n.id
            HAVING n.dang_dung OR count(cv.id) > 0
            ORDER BY n.thu_tu, lower(n.ten) LIMIT 200
            """, xem_het, uid)
        ra["nhan_khach"] = [_dong_loc(r) for r in rows]
    return ra


@router.get("/conversations/{conversation_id}/nhan")
async def nhan_cua_hoi_thoai(conversation_id: UUID,
                             nguoi: dict = Depends(can_quyen("hoi_thoai.doc"))) -> dict[str, Any]:
    await chan_neu_ngoai_kenh(conversation_id, nguoi)
    ds = await db.fetchrow(
        "SELECT " + nhan_loi.sql_nhan_da_gan("hoi_thoai_gan_nhan", "conversation_id", "$1")
        + " AS ds", conversation_id)
    return {"nhan": (ds or {}).get("ds") or []}


@router.post("/conversations/{conversation_id}/nhan", status_code=201)
async def gan_nhan(conversation_id: UUID, body: NhanIn,
                   nguoi: dict = Depends(can_quyen("hoi_thoai.ghi_chu"))) -> dict[str, Any]:
    await chan_neu_ngoai_kenh(conversation_id, nguoi)
    async with db.pool().acquire() as conn:
        async with conn.transaction():
            if not await conn.fetchval("SELECT 1 FROM conversations WHERE id = $1",
                                       conversation_id):
                raise HTTPException(404, "Không thấy hội thoại")
            nid = await _tim_id(conn, body.nhan_id, body.nhan)
            try:
                n, moi = await nhan_loi.gan_hoi_thoai(
                    conn, conversation_id=conversation_id, nhan_id=nid,
                    gan_boi=UUID(str(nguoi["id"])), actor=_actor(nguoi))
            except nhan_loi.NhanKhongThay as exc:
                raise HTTPException(404, str(exc)) from exc
            except nhan_loi.NhanHong as exc:
                raise HTTPException(422, str(exc)) from exc
    return {"nhan_id": str(n["id"]), "nhan": n["ten"], "ten": n["ten"], "mau": n["mau"],
            "moi_gan": moi}


@router.post("/conversations/{conversation_id}/nhan/tao", status_code=201)
async def tao_va_gan_nhan(conversation_id: UUID, body: TaoVaGanIn,
                          nguoi: dict = Depends(can_quyen("hoi_thoai.ghi_chu"))) -> dict[str, Any]:
    """
    "+ Thêm phân loại" trong ô Phân loại: tạo THẺ HỘI THOẠI rồi gắn luôn,
    MỘT giao dịch — hai lời gọi rời thì hỏng ở giữa là có thẻ mồ côi trong
    danh mục mà hội thoại không mang.

    Ai được tạo: `nhan.duoc_tao_khi_gan` (cấu hình, hoặc công tắc
    NHAN_NV_TAO_THE). Tên đã có (đang dùng) thì GẮN thẻ sẵn có — người trực
    gõ "khiếu nại" khi đã có "Khiếu nại" là muốn gắn nó, không phải 409.
    """
    if not nhan_loi.duoc_tao_khi_gan(nguoi.get("quyen"), "hoi_thoai"):
        raise HTTPException(403, "Chỉ người có quyền sửa cấu hình tạo được thẻ mới "
                                 "(hoặc bật «Cho nhân viên tạo thẻ» ở Thẻ phân loại).")
    try:
        ten = nhan_loi.chuan_ten(body.ten)
        mau = nhan_loi.chuan_mau(body.mau) if body.mau else nhan_loi.BANG_MAU[0]
    except nhan_loi.NhanHong as exc:
        raise HTTPException(422, str(exc)) from exc
    await chan_neu_ngoai_kenh(conversation_id, nguoi)
    async with db.pool().acquire() as conn:
        async with conn.transaction():
            if not await conn.fetchval("SELECT 1 FROM conversations WHERE id = $1",
                                       conversation_id):
                raise HTTPException(404, "Không thấy hội thoại")
            cu = await nhan_loi.tim_theo_ten(conn, "hoi_thoai", ten)
            moi_tao = cu is None
            if cu is None:
                try:
                    cu = await nhan_loi.tao(
                        conn, loai="hoi_thoai", ten=ten, mau=mau, mo_ta="",
                        thu_tu=await nhan_loi.thu_tu_cuoi(conn, "hoi_thoai"),
                        tao_boi=UUID(str(nguoi["id"])), actor=_actor(nguoi), nguon="khi_gan")
                except asyncpg.UniqueViolationError as exc:
                    raise HTTPException(409, f"Vừa có người tạo thẻ «{ten}» — thử lại.") from exc
            try:
                n, moi = await nhan_loi.gan_hoi_thoai(
                    conn, conversation_id=conversation_id, nhan_id=UUID(str(cu["id"])),
                    gan_boi=UUID(str(nguoi["id"])), actor=_actor(nguoi))
            except nhan_loi.NhanHong as exc:
                # Gồm cả "đã ngừng dùng" (tên trùng một thẻ đang ngừng) và
                # vượt giới hạn — giao dịch huỷ, thẻ vừa tạo không ở lại.
                raise HTTPException(422, str(exc)) from exc
    ra = nhan_loi.dong({k: n[k] for k in ("id", "loai", "ten", "mau", "mo_ta", "dang_dung",
                                          "thu_tu")})
    return {**ra, "moi_tao": moi_tao, "moi_gan": moi}


@router.delete("/conversations/{conversation_id}/nhan/{khoa}", status_code=204)
async def go_nhan(conversation_id: UUID, khoa: str,
                  nguoi: dict = Depends(can_quyen("hoi_thoai.ghi_chu"))) -> None:
    """`khoa` là id nhãn; tên nhãn (đường cũ) cũng nhận."""
    await chan_neu_ngoai_kenh(conversation_id, nguoi)
    async with db.pool().acquire() as conn:
        async with conn.transaction():
            nid = await _tim_id(conn, khoa, None)
            await nhan_loi.go_hoi_thoai(conn, conversation_id=conversation_id,
                                        nhan_id=nid, actor=_actor(nguoi))


@router.get("/conversations/{conversation_id}/ghi-chu")
async def doc_ghi_chu(conversation_id: UUID,
                      nguoi: dict = Depends(can_quyen("hoi_thoai.doc"))) -> dict[str, Any]:
    await chan_neu_ngoai_kenh(conversation_id, nguoi)
    rows = await db.fetch(
        "SELECT g.id, g.noi_dung, g.tao_luc, n.ho_ten FROM hoi_thoai_ghi_chu g "
        "LEFT JOIN nguoi_dung n ON n.id = g.tao_boi "
        "WHERE g.conversation_id = $1 ORDER BY g.tao_luc DESC LIMIT 100", conversation_id)
    return {"ghi_chu": [{"id": str(r["id"]), "noi_dung": r["noi_dung"],
                         "tao_luc": r["tao_luc"].isoformat(), "nguoi": r["ho_ten"] or ""}
                        for r in rows]}


@router.post("/conversations/{conversation_id}/ghi-chu", status_code=201)
async def them_ghi_chu(conversation_id: UUID, body: GhiChuIn,
                       nguoi: dict = Depends(can_quyen("hoi_thoai.ghi_chu"))) -> dict[str, Any]:
    await chan_neu_ngoai_kenh(conversation_id, nguoi)
    r = await db.fetchrow_chac(
        "INSERT INTO hoi_thoai_ghi_chu (conversation_id, noi_dung, tao_boi) "
        "VALUES ($1,$2,$3) RETURNING id, tao_luc",
        conversation_id, body.noi_dung.strip(), UUID(str(nguoi["id"])))
    return {"id": str(r["id"]), "tao_luc": r["tao_luc"].isoformat()}


@router.post("/conversations/{conversation_id}/giai-quyet")
async def giai_quyet_hoi_thoai(
    conversation_id: UUID,
    nguoi: dict = Depends(can_quyen("hoi_thoai.nhan")),
) -> dict[str, Any]:
    """
    Đánh dấu ĐÃ GIẢI QUYẾT: ghi `resolved_at` (SLA giải quyết đo được), kết
    thúc lượt giao, và hỏi CSAT nếu bật. Khách nhắn tiếp thì tự mở lại.
    Xem agent/omnichannel/handover/giai_quyet.py.
    """
    from fastapi import HTTPException

    from agent.omnichannel.handover import giai_quyet

    await chan_neu_ngoai_kenh(conversation_id, nguoi)
    if await db.fetchrow("SELECT 1 FROM conversations WHERE id = $1", conversation_id) is None:
        raise HTTPException(404, "Không thấy hội thoại")
    try:
        return await giai_quyet.giai_quyet(
            conversation_id, UUID(str(nguoi["id"]))
        )
    except giai_quyet.ConversationHasPendingTasksError as exc:
        raise HTTPException(status_code=409, detail=exc.api_detail()) from exc


@router.post("/conversations/{conversation_id}/mo-lai")
async def mo_lai_hoi_thoai(
    conversation_id: UUID,
    nguoi: dict = Depends(can_quyen("hoi_thoai.nhan")),
) -> dict[str, Any]:
    """
    Mở lại TAY một hội thoại đã giải quyết.

    Trước bản này chỉ KHÁCH mở lại được (nhắn thêm). Hội thoại đã đóng mà
    cửa hàng cần nhắn tiếp — báo hàng về, hẹn giao lại — thì người trực
    không có nút nào: thanh thông tin chỉ hiện chữ "Đã giải quyết". Đi CHUNG
    đường với khách mở lại (`mo_lai_neu_da_giai_quyet`): cùng luật chu kỳ
    SLA, cùng sự kiện `conversation.reopened` mà màn Phân tích đếm — hai
    đường mở lại lệch luật là số "mở lại" nói dối.
    """
    from agent.omnichannel.handover import giai_quyet

    await chan_neu_ngoai_kenh(conversation_id, nguoi)
    if await db.fetchrow("SELECT 1 FROM conversations WHERE id = $1", conversation_id) is None:
        raise HTTPException(404, "Không thấy hội thoại")
    da_mo = await giai_quyet.mo_lai_neu_da_giai_quyet(conversation_id)
    if da_mo:
        # Ai mở — sự kiện chung `conversation.reopened` không mang người làm.
        await db.log_event("conversation.mo_lai_tay", ref_id=conversation_id,
                           actor=_actor(nguoi))
    return {"da_mo": da_mo}
