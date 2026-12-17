"""
Công cụ `tao_van_don` của AI (GAP-17-02, mục 17.5 "tạo vận đơn hợp lệ").

VÌ SAO KHÔNG GỌI THẲNG HÃNG
---------------------------
Nút «Tạo vận đơn» của nhân viên có bốn chốt trong
`shipping.service.tao_van_don_cho_don` (trạng thái đơn, thông tin người
nhận, kho, chống trùng) và một khoá theo mã đơn. AI đi ĐÚNG đường ấy
(`tao_van_don_co_khoa`) — một bản luật, hai lối gọi. Cái AI có thêm là hai
chốt mà nhân viên không cần vì họ đã chọn đơn bằng mắt:

  1. Đơn phải thuộc CHÍNH hội thoại đang chat. Mã đơn ngắn và đoán được;
     không chặn thì khách đọc mã của người khác lên là AI gửi hàng của
     người ta đi. Không thấy thì cũng KHÔNG nói "mã này của người khác".
  2. Chỉ hãng THẬT (GHN/GHTK). Hãng giả lập vẫn nhắn khách một mã vận đơn
     không tra được ở đâu.

Mức ủy quyền (Tự động / Có phê duyệt / Không sử dụng) do chốt ở
`tools._run_tool_that` quyết; ở đây chỉ chọn nhánh theo `quyet`.

KHÔNG HỨA: vận đơn tạo được thì hệ thống tự nhắn mã cho khách (outbox,
`service._bao_khach`). Chưa tạo được thì kết quả nói rõ CHƯA — và không
bao giờ có ngày giao: hệ thống không đọc vị trí kiện hàng.
"""
from __future__ import annotations

from typing import Any
from uuid import UUID

from agent import db

HANH_DONG = "tao_van_don"


def _uuid(x: Any) -> UUID | None:
    if isinstance(x, UUID):
        return x
    try:
        return UUID(str(x)) if x else None
    except (TypeError, ValueError):
        return None


async def _loi(conversation_id: Any, ly_do: str, *, ma_don: str = "",
               quyet: Any = None, ghi_chu: str = "") -> dict:
    """Không tạo được: ghi sự kiện, trả `loi` + chuyển người. Không bao giờ im."""
    cid = _uuid(conversation_id)
    await db.log_event("ai.hanh_dong.loi", actor="agent", ref_id=cid,
                       hanh_dong=HANH_DONG, muc_uy_quyen=getattr(quyet, "muc", None),
                       conversation_id=str(cid) if cid else None,
                       ma_don=ma_don or None, ly_do=ly_do[:300])
    return {
        "loi": ly_do, "da_tao_van_don": False, "can_chuyen_nhan_vien": True,
        "ghi_chu": ghi_chu or (
            f"{ly_do}. Vận đơn CHƯA được tạo — KHÔNG nói với khách là đã gửi hàng "
            "hay đã bàn giao. Nói đã ghi nhận, nhân viên sẽ kiểm tra và báo lại."),
    }


async def _don_cua_hoi_thoai(ma_don: str, conversation_id: Any) -> dict | None:
    r = await db.fetchrow(
        "SELECT id, ma_don, trang_thai, ma_van_don, don_vi_van_chuyen, tong_tien, items, "
        "khach_ten, khach_sdt, khach_dia_chi "
        "FROM orders WHERE ma_don = $1 AND conversation_id = $2", ma_don, _uuid(conversation_id))
    return dict(r) if r else None


async def tao_van_don(args: dict, conversation_id: Any, quyet: Any = None) -> dict:
    from agent.ai_agent import uy_quyen
    from agent.shipping import service

    if quyet is None:
        # Gọi thẳng (test, mã khác) thì tự quyết — không có lối bỏ qua chính sách.
        quyet = await uy_quyen.quyet_dinh(HANH_DONG, conversation_id)
    if quyet.bi_cam:
        return await uy_quyen.chan_chuyen_nguoi(
            HANH_DONG, "Chính sách ủy quyền: AI không được «Tạo vận đơn»",
            conversation_id, hanh_dong=HANH_DONG, muc_uy_quyen=quyet.muc)

    ma = str(args.get("ma_don") or "").strip()
    if not ma or _uuid(conversation_id) is None:
        return {"da_tao_van_don": False,
                "ghi_chu": "Thiếu mã đơn. Hỏi lại khách mã đơn, không tự đoán."}

    don = await _don_cua_hoi_thoai(ma, conversation_id)
    if don is None:
        # Không phân biệt "không có" với "của người khác" — câu ấy cũng là
        # một kênh rò rỉ (cùng luật với `tra_cuu_don_hang`).
        return await uy_quyen.chan_chuyen_nguoi(
            HANH_DONG, "Không thấy đơn này trong hội thoại đang chat — không tạo vận đơn",
            conversation_id, hanh_dong=HANH_DONG, muc_uy_quyen=quyet.muc)

    hang = service.hang_cau_hinh()
    if hang not in service.HANG_THAT:
        return await _loi(conversation_id,
                          f"Chưa nối hãng vận chuyển thật (đang là '{hang}')",
                          ma_don=ma, quyet=quyet)

    if don.get("ma_van_don"):
        await db.log_event("ai.hanh_dong.trung", actor="agent", ref_id=_uuid(conversation_id),
                           hanh_dong=HANH_DONG, muc_uy_quyen=quyet.muc,
                           conversation_id=str(conversation_id), ma_don=ma,
                           ma_van_don=don["ma_van_don"])
        return {"da_tao_van_don": False, "da_co_san": True, "ma_don": ma,
                "ma_van_don": don["ma_van_don"],
                "ghi_chu": (f"Đơn {ma} ĐÃ có vận đơn {don['ma_van_don']} từ trước — không "
                            "tạo thêm. Đưa mã cho khách tự tra trên ứng dụng của hãng, "
                            "KHÔNG hứa ngày giao.")}

    if don["trang_thai"] != "da_chot":
        # Đọc sớm cho câu báo rõ và để không đẻ thẻ đề xuất không bao giờ
        # chạy được. Chốt THẬT vẫn là chốt 1 trong `tao_van_don_cho_don`.
        return await _loi(conversation_id,
                          f"Đơn đang ở trạng thái «{don['trang_thai']}», chưa chốt — "
                          "chưa tạo vận đơn được", ma_don=ma, quyet=quyet)

    if quyet.can_duyet:
        return await _de_xuat(don, hang, conversation_id, quyet)

    kq = await service.tao_van_don_co_khoa(ma, hang)
    if kq is None:
        return await _loi(conversation_id, "Đang có người tạo vận đơn cho đơn này",
                          ma_don=ma, quyet=quyet)
    if not kq.ok:
        return await _loi(conversation_id, f"Không tạo được vận đơn: {kq.loi or 'hãng từ chối'}",
                          ma_don=ma, quyet=quyet)
    if (kq.thong_tin_them or {}).get("da_co_san"):
        # Ai đó vừa tạo giữa câu đọc ở trên và lúc giữ khoá.
        return {"da_tao_van_don": False, "da_co_san": True, "ma_don": ma,
                "ma_van_don": kq.ma_van_don,
                "ghi_chu": f"Đơn {ma} đã có vận đơn {kq.ma_van_don} — không tạo thêm."}
    await db.log_event("ai.hanh_dong.tu_dong", actor="agent", ref_id=_uuid(conversation_id),
                       hanh_dong=HANH_DONG, muc_uy_quyen=quyet.muc,
                       conversation_id=str(conversation_id), order_id=str(don["id"]),
                       ma_don=ma, ket_qua={"ma_van_don": kq.ma_van_don, "hang": hang})
    return {
        "da_tao_van_don": True, "ma_don": ma, "ma_van_don": kq.ma_van_don,
        "ghi_chu": (f"Đã tạo vận đơn {kq.ma_van_don} cho đơn {ma}; hệ thống ĐÃ tự nhắn mã "
                    "cho khách. Xác nhận ngắn gọn, đưa mã để khách tự tra trên ứng dụng "
                    "của hãng. KHÔNG hứa ngày giao, KHÔNG nói hàng đã tới."),
    }


async def _de_xuat(don: dict, hang: str, conversation_id: Any, quyet: Any) -> dict:
    import json

    from agent.ai_agent import uy_quyen

    items = don.get("items") or []
    if isinstance(items, str):
        items = json.loads(items)
    try:
        did, _moi = await uy_quyen.tao_de_xuat(
            conversation_id=conversation_id, quyet=quyet,
            ly_do_can_duyet=quyet.ly_do_duyet(),
            tham_so={"order_id": str(don["id"]), "ma_don": don["ma_don"], "hang": hang},
            de_xuat={
                "tieu_de": f"Tạo vận đơn {hang.upper()} cho đơn {don['ma_don']}",
                "ly_do": "AI đề xuất gửi đơn đã chốt sang hãng vận chuyển.",
                "truoc": {"trang_thai": "Chưa có vận đơn", "items": items,
                          "tong_tien": int(don.get("tong_tien") or 0),
                          "nguoi_nhan": don.get("khach_ten"), "sdt": don.get("khach_sdt"),
                          "dia_chi": don.get("khach_dia_chi")},
                "sau": {"trang_thai": f"Có vận đơn {hang.upper()}",
                        "ghi_chu": "Hệ thống nhắn mã vận đơn cho khách."},
            },
            can_cu={"nguon": [{"ten": "Sổ đơn của cửa hàng",
                               "chi_tiet": f"đơn {don['ma_don']} thuộc đúng hội thoại này"}],
                    "rui_ro": ["Vận đơn thật không xoá được — huỷ phải làm tay bên hãng."],
                    "thieu": ["Thông tin người nhận, kho và chống trùng được kiểm "
                                      "LẠI lúc duyệt (bốn chốt của nút «Tạo vận đơn»)"]},
            khoa_trung=f"tao_van_don:{don['id']}", order_id=don["id"],
        )
    except Exception as exc:  # noqa: BLE001 — không tạo được thẻ: chuyển người, không im
        return await _loi(conversation_id, f"Không tạo được đề xuất: {type(exc).__name__}",
                          ma_don=don["ma_don"], quyet=quyet)
    return {
        "da_tao_van_don": False, "da_de_xuat": True, "de_xuat_id": str(did),
        "can_chuyen_nhan_vien": False,
        "ghi_chu": ("Đã gửi ĐỀ XUẤT tạo vận đơn cho nhân viên duyệt. Vận đơn CHƯA tạo — "
                    "KHÔNG nói hàng đã gửi đi. Nói đúng: đã ghi nhận, nhân viên sẽ xác "
                    "nhận và hệ thống nhắn mã vận đơn khi có."),
    }


async def thi_hanh_de_xuat(dx: dict, actor: str) -> tuple[bool, dict, str | None]:
    """
    Đề xuất «Tạo vận đơn» vừa được duyệt: KIỂM LẠI từ đầu rồi chạy đúng hàm
    của nút người bấm. Không tin `tham_so` (đơn có thể đã đổi, hãng có thể
    đã đổi trong `.env` từ lúc đề xuất).
    """
    from agent.shipping import service

    ts = dx.get("tham_so") or {}
    oid = _uuid(ts.get("order_id") or dx.get("order_id"))
    if oid is None:
        return False, {}, "Đề xuất không gắn đơn nào."
    don = await db.fetchrow("SELECT ma_don, conversation_id FROM orders WHERE id = $1", oid)
    if don is None:
        return False, {}, "Đơn của đề xuất không còn trong sổ."
    if str(don["conversation_id"]) != str(dx.get("conversation_id")):
        return False, {}, "Đơn không thuộc hội thoại của đề xuất."
    hang = service.hang_cau_hinh()
    if hang not in service.HANG_THAT:
        return False, {}, f"Chưa nối hãng vận chuyển thật (đang là '{hang}')."
    kq = await service.tao_van_don_co_khoa(don["ma_don"], hang)
    if kq is None:
        return False, {}, "Đang có người tạo vận đơn cho đơn này — thử lại sau ít giây."
    if not kq.ok:
        return False, {"ma_don": don["ma_don"]}, kq.loi or "Hãng từ chối tạo vận đơn."
    if (kq.thong_tin_them or {}).get("da_co_san"):
        return False, {"ma_don": don["ma_don"], "ma_van_don": kq.ma_van_don}, \
            f"Đơn đã có vận đơn {kq.ma_van_don} từ trước — không tạo lần nữa."
    return True, {"ma_don": don["ma_don"], "ma_van_don": kq.ma_van_don, "hang": hang,
                  "phi_van_chuyen": kq.phi_van_chuyen, "boi": actor}, None
