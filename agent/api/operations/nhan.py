"""
Danh mục nhãn — Cài đặt & Quản trị → Cấu hình chung → "Quản lý nhãn".

Quản lý danh mục là `cau_hinh.sua` (đọc: `cau_hinh.doc`): nhãn là bộ từ
vựng chung của cả cửa hàng, đổi tên một nhãn là đổi nó ở mọi khách và mọi
hội thoại cùng lúc — cùng tầm với một tham số cấu hình, không phải việc của
từng nhân viên trực.

Ô chọn nhãn trên màn nghiệp vụ đọc qua HAI đường riêng theo loại —
`/hoi-thoai` cần `hoi_thoai.doc`, `/khach` cần `khach.doc` — để người trực
hội thoại không cần quyền cấu hình chỉ để thấy danh sách nhãn. Hai đường
chỉ trả nhãn ĐANG DÙNG: nhãn đã ngừng không gắn mới được, đưa nó vào ô
chọn là mời người ta bấm vào một lỗi 422.

Gắn/gỡ nhãn KHÔNG nằm ở đây: nhãn hội thoại ở `hoi_thoai_nhan.py` (chốt
kênh của hội thoại), nhãn khách ở `contacts.py` (chốt kênh của khách).

Trên giao diện hai loại mang tên "Thẻ hội thoại" và "Thẻ khách hàng" (kiểu
"Phân loại" của Zalo); mã nội bộ giữ `hoi_thoai`/`khach`.
"""
from __future__ import annotations

from typing import Any
from uuid import UUID

import asyncpg
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from agent import db
from agent.operations import nhan as nhan_loi
from agent.security import pham_vi
from agent.omnichannel.inbox.lien_he_nhom import sql_khong_phai_nhom
from agent.security.xac_thuc import duoc_phep

from agent.api.customers.contacts import get_muc_tam_nhin
from agent.api.phu_thuoc import can_quyen
from agent.operations.dem_nhan import (
    _dang_dung,
)

router = APIRouter(prefix="/api/nhan", tags=["nhan"])


class NhanTaoIn(BaseModel):
    loai: str
    ten: str = Field(min_length=1, max_length=200)
    mau: str | None = None
    mo_ta: str = Field("", max_length=nhan_loi.MO_TA_TOI_DA)
    # Bỏ trống = đứng cuối danh sách đã xếp.
    thu_tu: int | None = Field(None, ge=0, le=10000)


class ThuTuIn(BaseModel):
    """Thứ tự MỚI của TOÀN BỘ thẻ một loại, từ trên xuống."""
    loai: str
    ids: list[UUID] = Field(min_length=1, max_length=500)


class BoGoiYIn(BaseModel):
    loai: str


class NhanSuaIn(BaseModel):
    """
    Trường bỏ trống = GIỮ NGUYÊN (bảo toàn mô tả và thứ tự hiện có khi form
    đơn giản hoá chỉ gửi loại/tên/màu). Chỉ cho phép đổi `loai` khi thẻ chưa
    được gắn ở hội thoại hay khách hàng — khoá ngoại hai cột `(nhan_id, loai)`
    của migration 0056 là chốt chặn thứ hai ở CSDL.
    """
    loai: str | None = None
    ten: str | None = Field(None, min_length=1, max_length=200)
    mau: str | None = None
    mo_ta: str | None = Field(None, max_length=nhan_loi.MO_TA_TOI_DA)
    thu_tu: int | None = Field(None, ge=0, le=10000)


def _actor(nguoi: dict) -> str:
    return str(nguoi.get("ten_dang_nhap") or "?")


def _loi(exc: Exception) -> HTTPException:
    if isinstance(exc, nhan_loi.NhanKhongThay):
        return HTTPException(404, str(exc))
    return HTTPException(422, str(exc))


# Số chỗ đang dùng một nhãn — hiện ở màn quản lý để người ta biết ngừng
# một nhãn là đụng tới bao nhiêu khách / hội thoại.
_SQL_DANH_MUC = """
    SELECT n.*,
           (SELECT count(*) FROM hoi_thoai_gan_nhan g WHERE g.nhan_id = n.id) AS so_hoi_thoai,
           -- "Đang mở" là con số người quản lý cần khi đổi tên hay ngừng
           -- một thẻ: bao nhiêu vụ việc CÒN chạy đang mang nó.
           (SELECT count(*) FROM hoi_thoai_gan_nhan g
              JOIN conversations cv ON cv.id = g.conversation_id
             WHERE g.nhan_id = n.id AND cv.state IN ('open', 'pending')) AS so_hoi_thoai_mo,
           (SELECT count(*) FROM khach_gan_nhan g WHERE g.nhan_id = n.id) AS so_khach,
           -- Quy tắc tự động đã gỡ (BA-AI-06): giữ bảng lịch sử `quy_tac_tu_dong`
           -- nhưng không còn tính vào ràng buộc chặn xóa/đổi loại/ngừng thẻ.
           0 AS so_quy_tac
    FROM nhan n
"""


@router.get("")
async def danh_muc(
    loai: str | None = Query(None),
    _q: dict = Depends(can_quyen("cau_hinh.doc")),
) -> dict[str, Any]:
    """Toàn bộ danh mục, CẢ nhãn đã ngừng, kèm số chỗ đang dùng."""
    if loai is not None and loai not in nhan_loi.LOAI:
        raise HTTPException(422, f"loai phải là một trong: {', '.join(nhan_loi.LOAI)}")
    rows = await db.fetch(
        _SQL_DANH_MUC + " WHERE $1::text IS NULL OR n.loai = $1 "
        "ORDER BY n.loai, NOT n.dang_dung, n.thu_tu, lower(n.ten)", loai)
    return {
        "nhan": [nhan_loi.dong(r) for r in rows],
        "loai": [{"ma": k, "ten": nhan_loi.TEN_LOAI[k]} for k in nhan_loi.LOAI],
        "bang_mau": list(nhan_loi.BANG_MAU),
        "bang_mau_chon": [{"ten": t, "mau": m} for t, m in nhan_loi.BANG_MAU_CHON],
        "bo_goi_y": {k: [t for t, _ in v] for k, v in nhan_loi.BO_GOI_Y.items()},
    }


def _cai_dat(nguoi: dict, loai: str) -> dict[str, Any]:
    """
    Tuỳ chọn thẻ người trực CẦN BIẾT để vẽ đúng — đọc được bằng quyền đọc
    hội thoại/khách, không đòi `cau_hinh.doc`. `duoc_tao` tính bằng chính
    hàm máy chủ dùng để chặn (`duoc_tao_khi_gan`).
    """
    return {
        "duoc_tao": nhan_loi.duoc_tao_khi_gan(nguoi.get("quyen"), loai),
        "toi_da_hoi_thoai": nhan_loi.toi_da_hoi_thoai(),
        "hien_the_khach": nhan_loi.hien_the_khach(),
        "bang_mau_chon": [{"ten": t, "mau": m} for t, m in nhan_loi.BANG_MAU_CHON],
    }


@router.get("/hoi-thoai")
async def nhan_hoi_thoai_dang_dung(
    nguoi: dict = Depends(can_quyen("hoi_thoai.doc")),
) -> dict[str, Any]:
    return {"nhan": await _dang_dung("hoi_thoai"), "cai_dat": _cai_dat(nguoi, "hoi_thoai")}


@router.get("/khach")
async def nhan_khach_dang_dung(
    nguoi: dict = Depends(can_quyen("khach.doc")),
    muc: str = Depends(get_muc_tam_nhin),
) -> dict[str, Any]:
    """
    Thẻ khách đang dùng, kèm `so` = số khách NGƯỜI NÀY THẤY mang thẻ — nuôi
    ô lọc của màn Khách hàng. Đếm toàn cửa hàng là để nhân viên thấy "VIP
    (40)", bấm vào ra 3 dòng, và nghĩ bộ lọc hỏng.
    """
    xem_het = duoc_phep(nguoi, "khach.xem_tat_ca")
    loc, them = pham_vi.dieu_kien_khach(nguoi=nguoi, muc=muc, so_tham_so=3,
                                        bi_danh="contact")
    rows = await db.fetch(
        f"""
        SELECT n.id, n.loai, n.ten, n.mau, n.mo_ta, n.dang_dung, n.thu_tu,
               (SELECT count(*) FROM khach_gan_nhan g
                  JOIN contacts contact ON contact.id = g.contact_id
                 WHERE g.nhan_id = n.id AND contact.status <> 'deleted'
                   AND {loc} AND {sql_khong_phai_nhom("contact")}
                   AND EXISTS (
                       SELECT 1 FROM contact_points vp
                       LEFT JOIN account_memberships vm
                         ON vm.account_id = vp.channel_account_id AND vm.user_id = $2
                       WHERE vp.contact_id = contact.id
                         AND ($3 OR vm.user_id IS NOT NULL))) AS so
        FROM nhan n
        WHERE n.loai = $1 AND n.dang_dung
        ORDER BY n.thu_tu, lower(n.ten)
        """, "khach", UUID(str(nguoi["id"])), xem_het, *them)
    return {"nhan": [nhan_loi.dong(r) for r in rows], "cai_dat": _cai_dat(nguoi, "khach")}


@router.patch("/thu-tu")
async def sap_xep_nhan(body: ThuTuIn,
                       nguoi: dict = Depends(can_quyen("cau_hinh.sua"))) -> dict[str, Any]:
    """
    Xếp lại thứ tự hiển thị của MỘT loại thẻ (kéo thả / ↑↓ ở Quản lý thẻ).

    Chỉ đổi `thu_tu` — id giữ nguyên, nên quy tắc tự động (tham chiếu id)
    không gãy. Đòi ĐỦ mọi thẻ của loại ấy: gửi thiếu nghĩa là màn hình đang
    cầm danh sách cũ (người khác vừa thêm thẻ) — xếp theo nó là đẩy thẻ mới
    về một chỗ không ai chọn. 409 để tải lại, không đoán.
    """
    if body.loai not in nhan_loi.LOAI:
        raise HTTPException(422, f"loai phải là một trong: {', '.join(nhan_loi.LOAI)}")
    if len(set(body.ids)) != len(body.ids):
        raise HTTPException(422, "Danh sách thứ tự có thẻ lặp lại.")
    async with db.pool().acquire() as conn:
        async with conn.transaction():
            cu = await conn.fetch(
                "SELECT id, ten, thu_tu FROM nhan WHERE loai = $1 "
                "ORDER BY thu_tu, lower(ten) FOR UPDATE", body.loai)
            if {r["id"] for r in cu} != set(body.ids):
                raise HTTPException(409, "Danh sách thẻ vừa thay đổi — tải lại rồi xếp lại.")
            ten = {r["id"]: r["ten"] for r in cu}
            await conn.executemany(
                "UPDATE nhan SET thu_tu = $2, sua_luc = now() WHERE id = $1",
                [(i, min(10000, (k + 1) * 10)) for k, i in enumerate(body.ids)])
            await nhan_loi.ghi_su_kien(conn, "nhan.sap_xep", _actor(nguoi), None, {
                "loai": body.loai,
                "truoc": [r["ten"] for r in cu],
                "sau": [ten[i] for i in body.ids],
            })
    return {"nhan": await _dang_dung(body.loai)}


@router.post("/bo-goi-y", status_code=201)
async def tao_bo_goi_y(body: BoGoiYIn,
                       nguoi: dict = Depends(can_quyen("cau_hinh.sua"))) -> dict[str, Any]:
    """
    Thêm bộ thẻ gợi ý cho CSKH. Chỉ tạo tên CHƯA có (không phân biệt hoa
    thường, tính cả thẻ đang ngừng) — bấm lần hai không tạo gì, và "vip"
    sẵn có không thành hai thẻ "VIP"/"vip".
    """
    if body.loai not in nhan_loi.LOAI:
        raise HTTPException(422, f"loai phải là một trong: {', '.join(nhan_loi.LOAI)}")
    tao_moi: list[dict[str, Any]] = []
    async with db.pool().acquire() as conn:
        async with conn.transaction():
            # Khoá theo loại: hai quản trị bấm cùng lúc thì người sau thấy
            # tên đã có, không đâm vào chỉ mục duy nhất giữa chừng.
            await conn.execute("SELECT pg_advisory_xact_lock(hashtextextended($1, 56))",
                               "nhan.bo_goi_y." + body.loai)
            co = {str(r["t"]) for r in await conn.fetch(
                "SELECT lower(ten) AS t FROM nhan WHERE loai = $1", body.loai)}
            thu_tu = await nhan_loi.thu_tu_cuoi(conn, body.loai)
            for ten, mau in nhan_loi.BO_GOI_Y[body.loai]:
                if ten.lower() in co:
                    continue
                r = await nhan_loi.tao(
                    conn, loai=body.loai, ten=ten, mau=mau, mo_ta="", thu_tu=thu_tu,
                    tao_boi=UUID(str(nguoi["id"])), actor=_actor(nguoi), nguon="bo_goi_y")
                thu_tu = min(10000, thu_tu + 10)
                tao_moi.append(nhan_loi.dong(r))
    return {"tao": tao_moi, "bo_qua": len(nhan_loi.BO_GOI_Y[body.loai]) - len(tao_moi)}


async def _trung_ten(conn, loai: str, ten: str, tru_id: UUID | None = None) -> None:
    cu = await conn.fetchrow(
        "SELECT id, ten, dang_dung FROM nhan WHERE loai = $1 AND lower(ten) = lower($2) "
        "AND ($3::uuid IS NULL OR id <> $3)", loai, ten, tru_id)
    if cu is None:
        return
    if not cu["dang_dung"]:
        # Nói đường ra: tạo bản thứ hai là tách lịch sử của cùng một nhãn
        # làm hai.
        raise HTTPException(409, f"Đã có nhãn «{cu['ten']}» (đang ngừng sử dụng) — "
                                 "bấm «Dùng lại» thay vì tạo mới.")
    raise HTTPException(409, f"Đã có nhãn «{cu['ten']}».")


@router.post("", status_code=201)
async def tao_nhan(body: NhanTaoIn,
                   nguoi: dict = Depends(can_quyen("cau_hinh.sua"))) -> dict[str, Any]:
    if body.loai not in nhan_loi.LOAI:
        raise HTTPException(422, f"loai phải là một trong: {', '.join(nhan_loi.LOAI)}")
    try:
        ten = nhan_loi.chuan_ten(body.ten)
        mau = nhan_loi.chuan_mau(body.mau) if body.mau else None
    except nhan_loi.NhanHong as exc:
        raise _loi(exc) from exc
    async with db.pool().acquire() as conn:
        async with conn.transaction():
            await _trung_ten(conn, body.loai, ten)
            if mau is None:
                so = await conn.fetchval("SELECT count(*) FROM nhan WHERE loai = $1", body.loai)
                mau = nhan_loi.BANG_MAU[int(so) % len(nhan_loi.BANG_MAU)]
            thu_tu = (body.thu_tu if body.thu_tu is not None
                      else await nhan_loi.thu_tu_cuoi(conn, body.loai))
            try:
                r = await nhan_loi.tao(
                    conn, loai=body.loai, ten=ten, mau=mau, mo_ta=body.mo_ta.strip(),
                    thu_tu=thu_tu, tao_boi=UUID(str(nguoi["id"])), actor=_actor(nguoi))
            except asyncpg.UniqueViolationError as exc:
                # Hai người tạo cùng lúc: kiểm ở trên không thấy, chỉ mục bắt.
                raise HTTPException(409, f"Đã có nhãn «{ten}».") from exc
    return nhan_loi.dong(r)


@router.put("/{nhan_id}")
async def sua_nhan(nhan_id: UUID, body: NhanSuaIn,
                   nguoi: dict = Depends(can_quyen("cau_hinh.sua"))) -> dict[str, Any]:
    if body.loai is not None and body.loai not in nhan_loi.LOAI:
        raise HTTPException(422, f"loai phải là một trong: {', '.join(nhan_loi.LOAI)}")
    try:
        ten = nhan_loi.chuan_ten(body.ten) if body.ten is not None else None
        mau = nhan_loi.chuan_mau(body.mau) if body.mau is not None else None
    except nhan_loi.NhanHong as exc:
        raise _loi(exc) from exc
    async with db.pool().acquire() as conn:
        async with conn.transaction():
            cu = await conn.fetchrow(_SQL_DANH_MUC + " WHERE n.id = $1 FOR UPDATE OF n", nhan_id)
            if cu is None:
                raise HTTPException(404, "Không có nhãn này.")
            loai_moi = body.loai if body.loai is not None else cu["loai"]
            if loai_moi != cu["loai"]:
                dung = int(cu["so_hoi_thoai"]) + int(cu["so_khach"])
                if dung:
                    raise HTTPException(409, (
                        f"Thẻ «{cu['ten']}» đang được sử dụng ({cu['so_khach']} khách, "
                        f"{cu['so_hoi_thoai']} hội thoại) — "
                        "không thể đổi loại thẻ đang được sử dụng."))
            ten = ten if ten is not None else cu["ten"]
            await _trung_ten(conn, loai_moi, ten, nhan_id)
            if body.thu_tu is not None:
                thu_tu_moi = body.thu_tu
            elif loai_moi != cu["loai"]:
                thu_tu_moi = await nhan_loi.thu_tu_cuoi(conn, loai_moi)
            else:
                thu_tu_moi = cu["thu_tu"]
            try:
                r = await conn.fetchrow(
                    "UPDATE nhan SET loai=$2, ten=$3, mau=$4, mo_ta=$5, thu_tu=$6, sua_luc=now() "
                    "WHERE id=$1 RETURNING *",
                    nhan_id, loai_moi, ten, mau if mau is not None else cu["mau"],
                    body.mo_ta.strip() if body.mo_ta is not None else cu["mo_ta"],
                    thu_tu_moi)
            except asyncpg.UniqueViolationError as exc:
                raise HTTPException(409, f"Đã có nhãn «{ten}».") from exc
            except asyncpg.ForeignKeyViolationError as exc:
                raise HTTPException(
                    409, f"Thẻ «{cu['ten']}» vừa được gắn ở nơi khác — không thể đổi loại thẻ đang được sử dụng."
                ) from exc
            # Ghi CẢ giá trị cũ: "nhãn này trước kia tên gì / loại gì" là câu hỏi
            # duy nhất nhật ký trả lời được sau khi chỉnh sửa.
            doi = {k: {"cu": cu[k], "moi": r[k]} for k in ("loai", "ten", "mau", "mo_ta", "thu_tu")
                   if cu[k] != r[k]}
            await nhan_loi.ghi_su_kien(conn, "nhan.sua", _actor(nguoi), nhan_id,
                                        {"loai": loai_moi, "ten": ten, "doi": doi})
    return nhan_loi.dong(r)


async def _doi_trang_thai(nhan_id: UUID, dang_dung: bool, nguoi: dict) -> dict[str, Any]:
    async with db.pool().acquire() as conn:
        async with conn.transaction():
            r = await conn.fetchrow(
                "UPDATE nhan SET dang_dung = $2, sua_luc = now() WHERE id = $1 RETURNING *",
                nhan_id, dang_dung)
            if r is None:
                raise HTTPException(404, "Không có nhãn này.")
            await nhan_loi.ghi_su_kien(
                conn, "nhan.dung_lai" if dang_dung else "nhan.ngung", _actor(nguoi),
                nhan_id, {"loai": r["loai"], "ten": r["ten"]})
            dem = await conn.fetchrow(_SQL_DANH_MUC + " WHERE n.id = $1", nhan_id)
    return nhan_loi.dong(dem)


@router.post("/{nhan_id}/ngung")
async def ngung_nhan(nhan_id: UUID,
                     nguoi: dict = Depends(can_quyen("cau_hinh.sua"))) -> dict[str, Any]:
    """Ngừng sử dụng: ẩn khỏi ô chọn, chỗ đã gắn GIỮ NGUYÊN (hiện xám)."""
    return await _doi_trang_thai(nhan_id, False, nguoi)


@router.post("/{nhan_id}/dung-lai")
async def dung_lai_nhan(nhan_id: UUID,
                        nguoi: dict = Depends(can_quyen("cau_hinh.sua"))) -> dict[str, Any]:
    return await _doi_trang_thai(nhan_id, True, nguoi)


@router.delete("/{nhan_id}", status_code=204)
async def xoa_nhan(nhan_id: UUID,
                   nguoi: dict = Depends(can_quyen("cau_hinh.sua"))) -> None:
    """
    Chỉ xoá được nhãn CHƯA TỪNG dùng (tạo nhầm). Đã gắn ở đâu, hoặc quy tắc
    nào nhắc tới, thì 409 kèm con số — dùng «Ngừng sử dụng».

    Khoá ngoại RESTRICT ở bảng gắn là chốt thứ hai: kể cả khi kiểm ở đây sót
    một đường, CSDL vẫn không cho xoá nhãn đang gắn.
    """
    async with db.pool().acquire() as conn:
        async with conn.transaction():
            r = await conn.fetchrow(_SQL_DANH_MUC + " WHERE n.id = $1 FOR UPDATE OF n", nhan_id)
            if r is None:
                raise HTTPException(404, "Không có nhãn này.")
            dung = int(r["so_hoi_thoai"]) + int(r["so_khach"])
            if dung:
                raise HTTPException(409, (
                    f"Nhãn «{r['ten']}» đang được dùng ({r['so_khach']} khách, "
                    f"{r['so_hoi_thoai']} hội thoại) — "
                    "không xoá được nhãn đã dùng, vì lịch sử sẽ mất tên. Hãy "
                    "«Ngừng sử dụng»."))
            try:
                await conn.execute("DELETE FROM nhan WHERE id = $1", nhan_id)
            except asyncpg.ForeignKeyViolationError as exc:
                raise HTTPException(409, "Nhãn vừa được gắn ở đâu đó — hãy «Ngừng sử dụng».") from exc
            await nhan_loi.ghi_su_kien(conn, "nhan.xoa", _actor(nguoi), nhan_id,
                                        {"loai": r["loai"], "ten": r["ten"]})
