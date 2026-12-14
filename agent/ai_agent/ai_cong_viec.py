"""
Công cụ `tao_cong_viec` của AI (GAP-17-02, mục 14.3 và 17.5).

KHI NÀO AI TẠO VIỆC — VÀ KHI NÀO KHÔNG
--------------------------------------
Mục 14.3: AI tạo (hoặc đề xuất tạo) việc khi phát hiện tình huống cần NGƯỜI
làm một việc ngoài nhắn tin — gọi lại khách, kiểm hàng thật trên kệ, đối
chiếu chuyển khoản. Mục 14.2: KHÔNG tự tạo việc cho mọi lần chuyển hội
thoại — chuyển người là thông báo, không phải hạng mục phải đóng. Nên công
cụ này không bao giờ được gọi từ đường chuyển người; chỉ model chủ động gọi,
và mã chặn thêm ba cách trượt mà dặn trong mô tả công cụ không đủ:

  * việc "trả lời khách" / "chuyển nhân viên" — chính là việc 14.2 đã bỏ,
    chỉ đổi tên: từ chối, chỉ đường sang `chuyen_nhan_vien`;
  * trùng tiêu đề với một việc đang mở trên hội thoại — trả việc cũ (chỉ
    mục CSDL `idx_cong_viec_ai_mot_tieu_de` quyết, không phải câu SELECT);
  * quá `TOI_DA_VIEC_MO` việc AI đang mở trên một hội thoại — model lặp
    mỗi lượt một tiêu đề hơi khác là màn Công việc đầy dòng không ai đọc.

Đơn gắn kèm (tuỳ chọn) phải thuộc CHÍNH hội thoại: mã đơn đoán được.

KHÔNG HỨA: kết quả luôn nói việc CHƯA làm — tạo việc là giao cho người,
không phải làm xong.
"""
from __future__ import annotations

import hashlib
import unicodedata
from typing import Any
from uuid import UUID

from agent import db
from agent.operations import cong_viec as cv

HANH_DONG = "tao_cong_viec"
TOI_DA_VIEC_MO = 3
_DAI_MO_TA_TOI_THIEU = 10

# Tiêu đề (bỏ dấu, thường) chứa cụm nào là việc "trả lời khách" trá hình —
# đúng thứ mục 14.2 đã gỡ khỏi đường chuyển người.
_VIEC_CHUYEN_NGUOI = (
    "tra loi khach", "phan hoi khach", "chuyen nhan vien", "chuyen nguoi",
    "tiep nhan hoi thoai", "khach can nguoi",
)


def _bo_dau(s: str) -> str:
    s = unicodedata.normalize("NFD", s.lower()).replace("đ", "d")
    return "".join(c for c in s if unicodedata.category(c) != "Mn")


def la_viec_chuyen_nguoi(tieu_de: str) -> bool:
    t = " ".join(_bo_dau(tieu_de).split())
    return any(cum in t for cum in _VIEC_CHUYEN_NGUOI)


def _uuid(x: Any) -> UUID | None:
    if isinstance(x, UUID):
        return x
    try:
        return UUID(str(x)) if x else None
    except (TypeError, ValueError):
        return None


def _khong_tao(ghi_chu: str, **them: Any) -> dict:
    return {"da_tao_viec": False, "viec_da_xong": False, "ghi_chu": ghi_chu, **them}


async def tao_cong_viec(args: dict, conversation_id: Any, quyet: Any = None) -> dict:
    from agent.ai_agent import uy_quyen

    if quyet is None:
        quyet = await uy_quyen.quyet_dinh(HANH_DONG, conversation_id)
    if quyet.bi_cam:
        return await uy_quyen.chan_chuyen_nguoi(
            HANH_DONG, "Chính sách ủy quyền: AI không được «Tạo công việc»",
            conversation_id, hanh_dong=HANH_DONG, muc_uy_quyen=quyet.muc)

    cid = _uuid(conversation_id)
    tieu_de = cv.chuan_tieu_de(args.get("tieu_de"))
    mo_ta = str(args.get("mo_ta") or "").strip()
    uu_tien = str(args.get("uu_tien") or "thuong").strip()
    ma_don = str(args.get("ma_don") or "").strip()
    if cid is None or len(tieu_de) < 3 or len(mo_ta) < _DAI_MO_TA_TOI_THIEU \
            or uu_tien not in cv.UU_TIEN:
        return _khong_tao(
            "Thiếu tiêu đề hoặc mô tả việc cần làm (mô tả phải đủ để người nhận làm "
            "được mà không hỏi lại), hoặc mức ưu tiên lạ. Không tự bịa nội dung.")
    if la_viec_chuyen_nguoi(tieu_de):
        return _khong_tao(
            "Đây là việc chuyển hội thoại cho người, không phải công việc nội bộ — "
            "KHÔNG tạo việc cho nó (mục 14.2). Cần người thì gọi chuyen_nhan_vien.")

    order_id = None
    if ma_don:
        don = await db.fetchrow(
            "SELECT id FROM orders WHERE ma_don = $1 AND conversation_id = $2", ma_don, cid)
        if don is None:
            # Không phân biệt "không có" với "của người khác" — cùng luật
            # với tra cứu đơn.
            return await uy_quyen.chan_chuyen_nguoi(
                HANH_DONG, "Không thấy đơn này trong hội thoại đang chat — không gắn việc vào đơn",
                conversation_id, hanh_dong=HANH_DONG, muc_uy_quyen=quyet.muc)
        order_id = don["id"]

    cu = await db.fetchrow(
        "SELECT id FROM cong_viec WHERE conversation_id = $1 AND ai_chu_dong "
        "AND trang_thai IN ('moi', 'dang_lam') AND lower(tieu_de) = lower($2)", cid, tieu_de)
    if cu is not None:
        return await _trung(cid, quyet, str(cu["id"]), tieu_de)
    dem = await db.fetchrow(
        "SELECT count(*) AS n FROM cong_viec WHERE conversation_id = $1 AND ai_chu_dong "
        "AND trang_thai IN ('moi', 'dang_lam')", cid)
    if int((dem or {}).get("n") or 0) >= TOI_DA_VIEC_MO:
        return await uy_quyen.chan_chuyen_nguoi(
            HANH_DONG, f"Hội thoại đã có {TOI_DA_VIEC_MO} việc AI tạo đang mở — không tạo thêm",
            conversation_id, hanh_dong=HANH_DONG, muc_uy_quyen=quyet.muc)

    if quyet.can_duyet:
        return await _de_xuat(cid, quyet, tieu_de, mo_ta, uu_tien, order_id, ma_don)

    try:
        vid, moi = await cv.tao_viec_ai(conversation_id=cid, tieu_de=tieu_de, mo_ta=mo_ta,
                                        uu_tien=uu_tien, order_id=order_id)
    except Exception as exc:  # noqa: BLE001 — không tạo được: nói ra, chuyển người
        await db.log_event("ai.hanh_dong.loi", actor="agent", ref_id=cid, hanh_dong=HANH_DONG,
                           muc_uy_quyen=quyet.muc, conversation_id=str(cid),
                           ly_do=f"{type(exc).__name__}: {exc}"[:300])
        return {"loi": "Không tạo được công việc", "da_tao_viec": False,
                "viec_da_xong": False, "can_chuyen_nhan_vien": True,
                "ghi_chu": "Không tạo được việc. KHÔNG nói với khách là đã ghi nhận việc — "
                           "hội thoại đã chuyển cho nhân viên."}
    if not moi:
        return await _trung(cid, quyet, str(vid), tieu_de)
    await db.log_event("ai.hanh_dong.tu_dong", actor="agent", ref_id=cid, hanh_dong=HANH_DONG,
                       muc_uy_quyen=quyet.muc, conversation_id=str(cid),
                       order_id=str(order_id) if order_id else None,
                       ket_qua={"cong_viec_id": vid, "tieu_de": tieu_de, "uu_tien": uu_tien})
    return {
        "da_tao_viec": True, "viec_da_xong": False, "cong_viec_id": vid,
        "ghi_chu": ("Đã tạo công việc nội bộ cho nhân viên. Việc CHƯA được làm — TUYỆT "
                    "ĐỐI không nói với khách là đã xong hay hứa giờ xong. Nói đúng: đã ghi "
                    "nhận, nhân viên sẽ xử lý và liên hệ lại."),
    }


async def _trung(cid: UUID, quyet: Any, vid: str, tieu_de: str) -> dict:
    await db.log_event("ai.hanh_dong.trung", actor="agent", ref_id=cid, hanh_dong=HANH_DONG,
                       muc_uy_quyen=quyet.muc, conversation_id=str(cid),
                       cong_viec_id=vid, tieu_de=tieu_de)
    return _khong_tao(
        "Đã có công việc đang mở cùng nội dung này — không tạo thêm. Việc CHƯA xong; "
        "nói với khách là nhân viên đang xử lý, không hứa giờ xong.",
        da_co_san=True, cong_viec_id=vid)


async def _de_xuat(cid: UUID, quyet: Any, tieu_de: str, mo_ta: str, uu_tien: str,
                   order_id: Any, ma_don: str) -> dict:
    from agent.ai_agent import uy_quyen

    bam = hashlib.sha256(tieu_de.lower().encode()).hexdigest()[:24]
    try:
        did, _moi = await uy_quyen.tao_de_xuat(
            conversation_id=cid, quyet=quyet, ly_do_can_duyet=quyet.ly_do_duyet(),
            tham_so={"tieu_de": tieu_de, "mo_ta": mo_ta, "uu_tien": uu_tien,
                     "order_id": str(order_id) if order_id else None, "ma_don": ma_don or None},
            de_xuat={"tieu_de": f"Tạo công việc: {tieu_de}", "ly_do": mo_ta[:500],
                     "truoc": {"ghi_chu": "Chưa có công việc này."},
                     "sau": {"trang_thai": "Công việc mới · Chưa phân công",
                             "ghi_chu": f"Ưu tiên {cv.NHAN_UU_TIEN.get(uu_tien, uu_tien)}"
                                        + (f" · đơn {ma_don}" if ma_don else "")}},
            can_cu={"nguon": [{"ten": "Hội thoại", "chi_tiet": "việc gắn đúng hội thoại này"}],
                    "rui_ro": [], "thieu": []},
            # KHÔNG gắn `order_id` lên thẻ: `dong_theo_don` đóng mọi thẻ chờ của
            # đơn khi đơn bị huỷ, mà việc "gọi lại khách về đơn này" vẫn có thể
            # cần làm. Đơn nằm trong `tham_so`, kiểm lại lúc duyệt.
            khoa_trung=f"tao_cong_viec:{cid}:{bam}",
        )
    except Exception as exc:  # noqa: BLE001
        await db.log_event("ai.de_xuat.loi_tao", ref_id=cid, hanh_dong=HANH_DONG,
                           ly_do=f"{type(exc).__name__}: {exc}"[:200])
        return {"loi": "Không tạo được đề xuất", "da_tao_viec": False, "viec_da_xong": False,
                "can_chuyen_nhan_vien": True,
                "ghi_chu": "Không tạo được đề xuất việc — hội thoại đã chuyển cho nhân viên."}
    return _khong_tao(
        "Đã gửi ĐỀ XUẤT tạo công việc cho nhân viên duyệt. Việc CHƯA được tạo và CHƯA "
        "làm — nói với khách là đã ghi nhận, nhân viên sẽ liên hệ lại.",
        da_de_xuat=True, de_xuat_id=str(did), can_chuyen_nhan_vien=False)


async def thi_hanh_de_xuat(dx: dict, actor: str) -> tuple[bool, dict, str | None]:
    """Đề xuất «Tạo công việc» vừa được duyệt: kiểm lại đơn, rồi tạo việc."""
    ts = dx.get("tham_so") or {}
    cid = dx.get("conversation_id")
    order_id = _uuid(ts.get("order_id"))
    if order_id is not None:
        don = await db.fetchrow("SELECT conversation_id FROM orders WHERE id = $1", order_id)
        if don is None or str(don["conversation_id"]) != str(cid):
            return False, {}, "Đơn gắn kèm không còn thuộc hội thoại của đề xuất."
    try:
        vid, moi = await cv.tao_viec_ai(
            conversation_id=cid, tieu_de=str(ts.get("tieu_de") or ""),
            mo_ta=str(ts.get("mo_ta") or ""), uu_tien=str(ts.get("uu_tien") or "thuong"),
            order_id=order_id)
    except cv.CongViecHong as exc:
        return False, {}, str(exc)
    if not moi:
        return False, {"cong_viec_id": vid}, "Đã có công việc đang mở cùng tiêu đề — không tạo thêm."
    return True, {"cong_viec_id": vid, "tieu_de": cv.chuan_tieu_de(ts.get("tieu_de")),
                  "boi": actor}, None
