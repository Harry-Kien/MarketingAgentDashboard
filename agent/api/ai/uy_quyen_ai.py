"""
Ủy quyền thực thi của AI (mục 17): chính sách theo hành động, và thẻ đề xuất
chờ duyệt trong hội thoại.

QUYỀN — VÀ VÌ SAO
-----------------
  xem chính sách    `cau_hinh.doc`      cùng quyền mở tab Cấu hình AI Agent
  sửa chính sách    `agent.dieu_khien`  cùng họ với đổi chế độ Gợi ý/Tự động
                                        và ngưỡng: đều là "AI được tự làm tới
                                        đâu". `cau_hinh.sua` là kho tri thức
                                        và cấu hình chung — người sửa tài liệu
                                        không vì thế mà được nới quyền của AI.
  xem thẻ đề xuất   `hoi_thoai.doc` + thuộc kênh của hội thoại
  duyệt / từ chối   `ai.duyet` + QUYỀN NGHIỆP VỤ của hành động (`don.sua` cho
                    tạo/huỷ đơn và vận đơn, `cong_viec.sua` cho tạo việc) +
                    thuộc kênh. Duyệt không được là đường vòng để làm qua AI
                    việc mình không được làm tay.

THI HÀNH KIỂM LẠI TỪ ĐẦU
------------------------
Đề xuất là ảnh chụp lúc AI soạn. Lúc người bấm Duyệt, tồn kho, giá, trạng
thái đơn có thể đã khác. Mỗi đường thi hành dưới đây (bảng `THI_HANH`) chạy
lại ĐÚNG hàm mà người làm tay sẽ chạy (lên đơn, duyệt đơn, huỷ đơn, tạo vận
đơn, tạo việc), với đủ chốt của hàm ấy — không tin `tham_so` là còn đúng.
"""
from __future__ import annotations

import uuid
from collections.abc import Awaitable, Callable
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from agent import db
from agent.ai_agent import uy_quyen
from agent.security import xac_thuc

from agent.api.phu_thuoc import can_quyen, chan_neu_ngoai_kenh

router = APIRouter(prefix="/api", tags=["uy-quyen-ai"])


def _uuid(x: str, ten: str = "id") -> uuid.UUID:
    try:
        return uuid.UUID(str(x))
    except ValueError as exc:
        raise HTTPException(404, f"Không có {ten} này") from exc


def _ten(nguoi: dict) -> str:
    return str(nguoi.get("ten_dang_nhap") or "?")


# ---------------------------------------------------------------- chính sách

@router.get("/ai-uy-quyen")
async def xem_chinh_sach(_q: dict = Depends(can_quyen("cau_hinh.doc"))) -> dict:
    return await uy_quyen.mo_ta_chinh_sach()


class MucIn(BaseModel):
    muc: str = Field(max_length=20)
    nguong_vnd: int | None = Field(default=None, ge=0, le=10_000_000_000)


class ChinhSachIn(BaseModel):
    hanh_dong: dict[str, MucIn] = Field(default_factory=dict)
    han_gio: int | None = Field(default=None, ge=1, le=uy_quyen.HAN_TOI_DA_GIO)


@router.put("/ai-uy-quyen")
async def sua_chinh_sach(body: ChinhSachIn,
                         nguoi: dict = Depends(can_quyen("agent.dieu_khien"))) -> dict:
    """
    Kiểm HẾT rồi mới ghi: một dòng sai không được để nửa trên đã lưu, nửa
    dưới không — màn hình khi ấy nói "lỗi" trong khi một nửa chính sách đã đổi.
    """
    loi = []
    for ma, m in body.hanh_dong.items():
        hd = uy_quyen.DANH_MUC.get(ma)
        if hd is None:
            loi.append(f"Không có hành động {ma!r}")
        elif not uy_quyen.cho_phep_doi_muc(hd):
            loi.append(f"«{hd.ten}» không đổi được mức")
        elif m.muc not in uy_quyen.MUC:
            loi.append(f"Mức không hợp lệ cho «{hd.ten}»: {m.muc!r}")
        elif m.muc not in hd.muc_cho_phep:
            loi.append(f"«{hd.ten}» không đặt được mức {uy_quyen.NHAN_MUC[m.muc]}")
        elif m.nguong_vnd is not None and not hd.co_nguong:
            loi.append(f"«{hd.ten}» không có ngưỡng giá trị")
    if loi:
        raise HTTPException(422, "; ".join(loi))
    for ma, m in body.hanh_dong.items():
        await uy_quyen.luu_chinh_sach(ma, m.muc, nguong_vnd=m.nguong_vnd, boi=_ten(nguoi))
    if body.han_gio is not None:
        await uy_quyen.luu_han_gio(body.han_gio, boi=_ten(nguoi))
    return await uy_quyen.mo_ta_chinh_sach()


# ------------------------------------------------------------- thẻ đề xuất

@router.get("/ai-de-xuat")
async def ds_de_xuat(hoi_thoai: str,
                     nguoi: dict = Depends(can_quyen("hoi_thoai.doc"))) -> dict:
    cid = _uuid(hoi_thoai, "hội thoại")
    await chan_neu_ngoai_kenh(cid, nguoi)
    return {"de_xuat": await uy_quyen.liet_ke(cid, nguoi=nguoi)}


async def _kiem_quyen_de_xuat(de_xuat_id: uuid.UUID, nguoi: dict) -> dict:
    dong = await db.fetchrow(
        "SELECT conversation_id, hanh_dong, order_id FROM ai_de_xuat WHERE id = $1", de_xuat_id)
    if dong is None:
        raise HTTPException(404, "Không có đề xuất này")
    await chan_neu_ngoai_kenh(dong["conversation_id"], nguoi)
    hd = uy_quyen.DANH_MUC.get(dong["hanh_dong"])
    if hd and hd.quyen_thi_hanh and not xac_thuc.duoc_phep(nguoi, hd.quyen_thi_hanh):
        raise HTTPException(403, f"Thiếu quyền: {hd.quyen_thi_hanh} — duyệt «{hd.ten}» "
                                 "cần cả quyền làm việc ấy bằng tay")
    return dong


KetQuaThiHanh = tuple[bool, dict, str | None, Any]


async def _thi_hanh_sua_don(dx: dict, nguoi: dict) -> KetQuaThiHanh:
    # Luật sửa đơn (khi nào tự động trên ERPNext, khi nào xử lý tay) nằm MỘT
    # chỗ: agent/commerce/thuc_thi_sua_don.py.
    from agent.commerce import thuc_thi_sua_don

    ok, kq, loi = await thuc_thi_sua_don.thuc_hien(dx, actor=_ten(nguoi))
    return ok, kq, loi, None


async def _thi_hanh_tao_don(dx: dict, nguoi: dict) -> KetQuaThiHanh:
    from agent.ai_agent import tools

    ts = dx.get("tham_so") or {}
    cid = dx["conversation_id"]
    if dx.get("order_id"):
        # Đơn đã ghi ở `cho_duyet` (Tự động vượt ngưỡng / Có phê duyệt):
        # duyệt = chính nút Duyệt của màn Đơn hàng, đủ chốt trạng thái + ERP.
        from agent.api.commerce import don_kho

        try:
            kq = await don_kho.approve_order(str(dx["order_id"]), nguoi)
        except HTTPException as exc:
            return False, {}, str(exc.detail), None
        if not kq.get("ok"):
            return False, kq, f"ERP từ chối đơn: {kq.get('erp_loi') or ''}".strip(), None
        return True, kq, None, None
    if ts.get("order_id"):
        # Đề xuất gắn một đơn đã ghi, nhưng đơn ấy không còn (cột về NULL do
        # xoá): KHÔNG rơi xuống nhánh lên đơn mới dưới đây.
        return False, {}, "Đơn của đề xuất không còn trong sổ.", None
    # Chế độ Gợi ý: đơn chưa từng được ghi. Chạy lại TOÀN BỘ đường lên
    # đơn — xác nhận, thông tin, địa giới, giá danh mục, tồn sống, chống
    # trùng, giữ hàng, ERP — chỉ khác là người đã duyệt nên chốt luôn.
    catalog = await tools._catalog_song()
    tham_so = {k: v for k, v in ts.items() if k != "tong_tien"}
    kq = await tools._tao_don_hang(
        tham_so, catalog.get("san_pham", []), cid,
        ep_da_chot=True, tong_phai_bang=ts.get("tong_tien"),
        actor="agent", nguoi_phe_duyet=_ten(nguoi),
        nguon_thuc_thi="phe_duyet_de_xuat_ai")
    if kq.get("tao_duoc") is not True:
        return False, kq, str(kq.get("ly_do") or "Không lên được đơn"), None
    moi = await db.fetchrow("SELECT id FROM orders WHERE ma_don = $1", kq.get("ma_don"))
    return True, kq, None, (moi["id"] if moi else None)


async def _thi_hanh_huy_don(dx: dict, nguoi: dict) -> KetQuaThiHanh:
    from agent.commerce import thao_tac_don

    ts = dx.get("tham_so") or {}
    oid = uuid.UUID(str(ts.get("order_id") or dx.get("order_id")))
    try:
        kq = await thao_tac_don.huy_don(oid, actor=_ten(nguoi), conversation_id=dx["conversation_id"])
    except thao_tac_don.LoiThaoTacDon as exc:
        return False, {}, exc.thong_diep, None
    # Đơn đã huỷ từ trước mà lần này KHÔNG bù được gì thì đúng là không thi
    # hành. Nhưng `huy_don` chạy lại phần hậu huỷ: nếu lần trước hỏng giữa
    # chừng, lần này vừa trả nốt hàng về kho — báo "không thi hành" khi ấy là
    # nói ngược việc vừa xảy ra.
    if kq.get("da_huy_tu_truoc") and not kq.get("da_tra_kho"):
        return False, kq, "Đơn đã huỷ từ trước — không thi hành lần nữa.", None
    # Đề xuất khác còn chờ trên chính đơn này (vd. duyệt đơn) hết nghĩa.
    await uy_quyen.dong_theo_don(oid, "huy", boi=_ten(nguoi))
    return True, kq, None, None


async def _thi_hanh_tao_van_don(dx: dict, nguoi: dict) -> KetQuaThiHanh:
    from agent.ai_agent import ai_van_don

    ok, kq, loi = await ai_van_don.thi_hanh_de_xuat(dx, _ten(nguoi))
    return ok, kq, loi, None


async def _thi_hanh_tao_cong_viec(dx: dict, nguoi: dict) -> KetQuaThiHanh:
    from agent.ai_agent import ai_cong_viec

    ok, kq, loi = await ai_cong_viec.thi_hanh_de_xuat(dx, _ten(nguoi))
    return ok, kq, loi, None


# BẢNG THI HÀNH theo hành động — đường DUY NHẤT từ nút Duyệt tới dữ liệu.
# Bảng chứ không chuỗi `if`: test đối chiếu bảng với `uy_quyen.DANH_MUC` —
# hành động nào đặt được "Có phê duyệt" mà không có dòng ở đây thì test đỏ,
# thay vì người duyệt bấm Duyệt rồi mới thấy "Không có đường thi hành".
THI_HANH: dict[str, Callable[[dict, dict], Awaitable[KetQuaThiHanh]]] = {
    "sua_don": _thi_hanh_sua_don,
    "tao_don": _thi_hanh_tao_don,
    "huy_don": _thi_hanh_huy_don,
    "tao_van_don": _thi_hanh_tao_van_don,
    "tao_cong_viec": _thi_hanh_tao_cong_viec,
}


async def _thi_hanh(dx: dict, nguoi: dict) -> KetQuaThiHanh:
    """(ok, kết quả, lỗi, order_id mới). Kiểm lại điều kiện nghiệp vụ TỪ ĐẦU."""
    from agent.commerce import kho

    hanh_dong = dx["hanh_dong"]
    if kho.la_che_do_single_sor_erpnext() and hanh_dong in ("tao_don", "huy_don"):
        return (
            False,
            {"ma_loi": "B1_LEAN_LEGACY_AI_PROPOSAL_BLOCKED"},
            (
                f"Luồng thi hành đề xuất AI legacy ({hanh_dong}) đã khóa trên chế độ Single SoR ERPNext B1-Lean "
                "(chờ đấu nối Business Service tại WP-CM-10, cấm ghi ton_kho PostgreSQL). "
                "Vui lòng xử lý trực tiếp trên màn hình Đơn hàng B1-Lean."
            ),
            None,
        )
    hd = uy_quyen.DANH_MUC.get(dx["hanh_dong"])
    if hd is None or not hd.ho_tro:
        # Đề xuất cũ của một hành động nay khai `ho_tro=False` (hoặc đã gỡ):
        # chặn trước khi chạm dữ liệu, kể cả khi bảng còn dòng.
        return (False, {}, "Dịch vụ nghiệp vụ tương ứng chưa được triển khai — "
                "chặn thực thi an toàn.", None)
    ham = THI_HANH.get(dx["hanh_dong"])
    if ham is None:
        return False, {}, f"Không có đường thi hành cho {dx['hanh_dong']!r}", None
    return await ham(dx, nguoi)


class TuChoiIn(BaseModel):
    ly_do: str = Field(default="", max_length=500)


class HoanTatThuCongIn(BaseModel):
    ghi_chu: str = Field(min_length=3, max_length=1000)
    ma_tham_chieu: str = Field(default="", max_length=120)


@router.post("/ai-de-xuat/{de_xuat_id}/duyet")
async def duyet_de_xuat(de_xuat_id: str,
                        nguoi: dict = Depends(can_quyen("ai.duyet"))) -> dict:
    did = _uuid(de_xuat_id, "đề xuất")
    thong_tin = await _kiem_quyen_de_xuat(did, nguoi)
    if thong_tin["hanh_dong"] == "sua_don" and thong_tin.get("order_id"):
        # Khoá đơn TRƯỚC khi nhận duyệt: đơn đang bị một đề xuất sửa khác
        # ghi thì trả 409 và đề xuất này vẫn `cho_duyet` — bấm lại sau là
        # được, không "tiêu" mất đề xuất vào trạng thái lỗi.
        from agent.commerce import thuc_thi_sua_don

        async with thuc_thi_sua_don.khoa_don(thong_tin["order_id"]) as co_khoa:
            if not co_khoa:
                raise HTTPException(409, "Đơn đang được sửa bởi một đề xuất khác — thử lại sau ít giây.")
            return await _duyet_va_thi_hanh(did, nguoi)
    return await _duyet_va_thi_hanh(did, nguoi)


async def _duyet_va_thi_hanh(did: uuid.UUID, nguoi: dict) -> dict:
    try:
        dx = await uy_quyen.nhan_duyet(did, nguoi)
    except uy_quyen.LoiDeXuat as exc:
        raise HTTPException(exc.ma, exc.thong_diep) from exc
    try:
        ok, ket_qua, loi, order_moi = await _thi_hanh(dx, nguoi)
    except Exception as exc:  # noqa: BLE001 — không để đề xuất kẹt ở "đã duyệt"
        ok, ket_qua, loi, order_moi = False, {}, f"Lỗi hệ thống: {type(exc).__name__}", None
    if order_moi is not None:
        await db.execute("UPDATE ai_de_xuat SET order_id = $2 WHERE id = $1", did, order_moi)
    sau = await uy_quyen.ghi_ket_qua(did, ok=ok, ket_qua=ket_qua, loi=loi, actor=_ten(nguoi))
    return {"ok": ok, "trang_thai": sau["trang_thai"],
            "nhan_trang_thai": uy_quyen.NHAN_TRANG_THAI[sau["trang_thai"]],
            "ket_qua": ket_qua, "loi": loi}


@router.post("/ai-de-xuat/{de_xuat_id}/tu-choi")
async def tu_choi_de_xuat(de_xuat_id: str, body: TuChoiIn | None = None,
                          nguoi: dict = Depends(can_quyen("ai.duyet"))) -> dict:
    did = _uuid(de_xuat_id, "đề xuất")
    thong_tin = await _kiem_quyen_de_xuat(did, nguoi)
    if thong_tin["hanh_dong"] == "sua_don" and (body is None or not body.ly_do.strip()):
        raise HTTPException(422, "Cần lý do từ chối đề xuất sửa đơn.")
    try:
        dx = await uy_quyen.tu_choi(did, nguoi, body.ly_do if body else "")
    except uy_quyen.LoiDeXuat as exc:
        raise HTTPException(exc.ma, exc.thong_diep) from exc
    kq: dict = {"ok": True, "trang_thai": "tu_choi"}
    if dx["hanh_dong"] == "tao_don" and dx.get("order_id"):
        from agent.commerce import kho, thao_tac_don

        # Chỉ khi cửa hàng dùng ERPNext (Single SoR): đơn chờ duyệt không giữ
        # tồn ở PostgreSQL nên không có gì để trả kho ở đây.
        if kho.la_che_do_single_sor_erpnext():
            kq["canh_bao"] = (
                "Đơn chờ duyệt trên chế độ Single SoR ERPNext B1-Lean không giữ tồn kho PostgreSQL; "
                "nếu cần hủy yêu cầu đặt hàng, vui lòng hủy trên màn hình Đơn hàng B1-Lean."
            )
            return kq

        # Từ chối duyệt một đơn ĐÃ giữ hàng = huỷ đơn ấy và trả kho. Để nó
        # nằm `cho_duyet` là hàng bị giữ cho một đơn không ai duyệt nữa.
        hien =await db.fetchrow("SELECT trang_thai FROM orders WHERE id = $1", dx["order_id"])
        if hien and hien["trang_thai"] == "cho_duyet":
            try:
                kq["huy_don"] = await thao_tac_don.huy_don(dx["order_id"], actor=_ten(nguoi))
            except thao_tac_don.LoiThaoTacDon as exc:
                kq["canh_bao"] = f"Chưa huỷ được đơn chờ duyệt: {exc.thong_diep}"
    return kq


@router.post("/ai-de-xuat/{de_xuat_id}/hoan-tat-thu-cong")
async def hoan_tat_thu_cong_de_xuat(
    de_xuat_id: str,
    body: HoanTatThuCongIn,
    nguoi: dict = Depends(can_quyen("ai.duyet")),
) -> dict:
    """
    Xác nhận một đề xuất `cho_xu_ly_thu_cong` đã được nhân viên xử lý tay xong.
    Chỉ ĐỌC đơn hàng & ERP để kiểm bằng chứng; KHÔNG tự động sửa ERPNext.
    """
    from agent.commerce import thao_tac_don

    did = _uuid(de_xuat_id, "đề xuất")
    await _kiem_quyen_de_xuat(did, nguoi)
    ghi_chu = body.ghi_chu.strip()
    if len(ghi_chu) < 3:
        raise HTTPException(422, "Cần ghi chú xác nhận xử lý thủ công tối thiểu 3 ký tự.")
    dx = await db.fetchrow("SELECT * FROM ai_de_xuat WHERE id = $1", did)
    if dx is None:
        raise HTTPException(404, "Không có đề xuất này")
    if dx["hanh_dong"] != "sua_don":
        raise HTTPException(409, "Chỉ đề xuất sửa đơn mới dùng xác nhận xử lý thủ công.")
    if dx["trang_thai"] != "cho_xu_ly_thu_cong":
        raise HTTPException(
            409,
            "Đề xuất không ở trạng thái chờ xử lý thủ công: "
            + uy_quyen.NHAN_TRANG_THAI.get(dx["trang_thai"], dx["trang_thai"]),
        )
    try:
        bang_chung = await thao_tac_don.kiem_tra_bang_chung_thu_cong(
            dict(dx), ma_tham_chieu=body.ma_tham_chieu
        )
    except thao_tac_don.LoiThaoTacDon as exc:
        raise HTTPException(exc.ma, exc.thong_diep) from exc

    ma_ref = body.ma_tham_chieu.strip()[:120] or None
    ket_qua = {
        "qua": "xu_ly_thu_cong",
        "xu_ly_thu_cong": True,
        "tu_dong": False,
        "can_xu_ly_thu_cong": False,
        "da_sua": True,
        "ma_don": bang_chung.get("ma_don"),
        "boi": _ten(nguoi),
        "ghi_chu": ghi_chu,
        "ma_tham_chieu": ma_ref,
        "bang_chung": bang_chung,
    }
    try:
        sau = await uy_quyen.hoan_tat_thu_cong(
            did, nguoi=nguoi, ket_qua=ket_qua, ghi_chu=ghi_chu
        )
    except uy_quyen.LoiDeXuat as exc:
        raise HTTPException(exc.ma, exc.thong_diep) from exc
    return {
        "ok": True,
        "trang_thai": sau["trang_thai"],
        "nhan_trang_thai": "Đã xử lý thủ công",
        "ket_qua": ket_qua,
    }


# ---------------------------------------------------- từ chối BẢN NHÁP AI

@router.post("/messages/{message_id}/tu-choi")
async def tu_choi_ban_nhap(message_id: str, body: TuChoiIn | None = None,
                           nguoi: dict = Depends(can_quyen("ai.duyet"))) -> dict:
    """
    Từ chối một bản nháp AI (chế độ Gợi ý): bản nháp thành `cancelled`, không
    bao giờ gửi được nữa. Trước đây chỉ có Duyệt — bản nháp sai nằm mãi trong
    luồng như một việc chưa xong, và lịch sử không phân biệt được "chưa ai
    xem" với "người đã xem và bác".

    Cùng chốt với Duyệt: phạm vi kênh + mức tầm nhìn khách. Điều kiện
    `delivery_status = 'draft'` trong câu UPDATE là chốt chống đua với nút
    Duyệt (đường duyệt cũng chỉ nhận bản nháp).
    """
    from agent.api.phu_thuoc import chan_neu_khong_duoc_tra_loi

    mid = _uuid(message_id, "tin nhắn")
    dong = await db.fetchrow("SELECT conversation_id FROM messages WHERE id = $1", mid)
    if dong is None:
        raise HTTPException(404, "Không thấy tin nhắn")
    await chan_neu_khong_duoc_tra_loi(dong["conversation_id"], nguoi)
    ly_do = ((body.ly_do if body else "") or "").strip()[:500]
    sau = await db.fetchrow(
        "UPDATE messages SET delivery_status = 'cancelled' "
        "WHERE id = $1 AND role = 'agent' AND delivery_status = 'draft' "
        "RETURNING conversation_id", mid)
    if sau is None:
        raise HTTPException(409, "Chỉ từ chối được bản nháp AI chưa gửi.")
    await db.log_event(
        "ai.ban_nhap.tu_choi", actor=_ten(nguoi), ref_id=sau["conversation_id"],
        message_id=str(mid), conversation_id=str(sau["conversation_id"]),
        nguoi_tu_choi_id=str(nguoi.get("id") or ""), ly_do=ly_do or None,
        muc_uy_quyen=None)
    from agent.operations import thong_bao_noi_bo

    await thong_bao_noi_bo.ket_thuc_duyet_nhap(None, sau["conversation_id"])
    return {"ok": True, "trang_thai": "cancelled"}
