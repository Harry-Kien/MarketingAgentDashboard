"""
Thao tác ghi lên đơn dùng chung cho NGƯỜI (màn Đơn hàng) và cho đề xuất AI
đã được duyệt / mức Tự động (agent/ai_agent/uy_quyen.py).

VÌ SAO TÁCH RA KHỎI ROUTE
-------------------------
Huỷ đơn có ba luật không được lệch: không huỷ đơn ĐÃ GIAO, không trả kho hai
lần, và nói rõ phần phải huỷ tay bên ERP/hãng. Đề xuất "Huỷ đơn" của AI phải
chịu ĐÚNG ba luật ấy lúc thi hành. Hai bản sao của cùng một việc thì bản ít
người đọc hơn sẽ mục — nên một bản, hai lối gọi.
"""
from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from typing import Any
from uuid import UUID

from agent import db, runtime
from agent.commerce import danh_muc, kho, khuyen_mai_nha
from agent.commerce.danh_muc import dung_erp_ngoai
from agent.commerce.don_hang import CUA_SO_CHONG_TRUNG_GIAY, _sinh_ma_don
from agent.omnichannel.inbox.lien_he_nhom import sql_la_nhom
from agent.core.nen_tang import (
    sql_khong_phai_don_phong_thu,
    sql_khong_phai_hoi_thoai_phong_thu,
)
from agent.commerce.noi_dung_don import (
    _dict_tu_json,
    _items_tu_json,
    van_tay_san_pham,
)


class LoiThaoTacDon(Exception):
    """Điều kiện nghiệp vụ không thoả. `ma` là mã HTTP tầng API trả."""

    def __init__(
        self,
        ma: int,
        thong_diep: str,
        *,
        ma_loi: str = "",
        chi_tiet: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(thong_diep)
        self.ma = ma
        self.thong_diep = thong_diep
        self.ma_loi = ma_loi
        self.chi_tiet = chi_tiet


def kiem_tra_thong_tin_giao_hang(
    khach_ten: Any, khach_sdt: Any, khach_dia_chi: Any,
) -> tuple[str, str, str, list[str], str | None]:
    """
    Xác thực thông tin người nhận dùng chung cho cả AI và nhân viên tạo đơn.

    Trả về `(ten, sdt_chu_so, dia_chi, thieu, loi_dia_gioi)`.
    Không tự điền hoặc suy đoán; địa giới chỉ báo khi phát hiện mâu thuẫn chắc chắn.
    """
    ten = str(khach_ten or "").strip()
    sdt_tho = str(khach_sdt or "").strip()
    dia_chi = str(khach_dia_chi or "").strip()

    thieu: list[str] = []
    if not ten:
        thieu.append("họ tên")
    if not sdt_tho:
        thieu.append("số điện thoại")
    if not dia_chi:
        thieu.append("địa chỉ")

    sdt = "".join(ch for ch in sdt_tho if ch.isdigit())
    if len(sdt) < 9:
        thieu.append("số điện thoại hợp lệ")
    if len(dia_chi) < 12:
        thieu.append("địa chỉ đầy đủ")

    if thieu:
        return ten, sdt, dia_chi, thieu, None

    from agent.core import dia_gioi

    loi_dia_gioi = dia_gioi.mau_thuan(dia_chi)
    return ten, sdt, dia_chi, [], loi_dia_gioi


async def kiem_tra_ton_song_erp(
    cong_erp: Any,
    ma: str,
    so_luong: int,
) -> tuple[str | None, int | None]:
    """
    Đọc tồn kho sống từ cổng ERP (`bo_qua_cache=True`) và đối chiếu số lượng đặt.

    Dùng chung cho cả AI (`tools._tao_don_hang`) và nhân viên (`tao_don_thu_cong`);
    mỗi luồng tự ánh xạ mã kết quả sang định dạng phản hồi/lỗi riêng.

    Trả về `(ma_khong_du, ton_ban_duoc)`:
    - `(None, ton)`: đủ hàng để chốt.
    - `("khong_tra_duoc", None)`: cổng ERP không trả được tồn kho sống.
    - `("het_hang", 0)`: hết hàng (`ban_duoc <= 0`).
    - `("khong_du", ton)`: còn hàng nhưng ít hơn `so_luong`.
    """
    ton_song = await cong_erp.ton_kho(ma, bo_qua_cache=True)
    if ton_song is None:
        return "khong_tra_duoc", None
    ton = ton_song.ban_duoc
    if ton <= 0:
        return "het_hang", 0
    if so_luong > ton:
        return "khong_du", ton
    return None, ton


async def tim_don_trung_gan_day(
    conn,
    cid: UUID,
    lines: list[dict[str, Any]],
    *,
    cua_so_giay: int,
) -> dict[str, Any] | None:
    """
    Tìm đơn chưa huỷ cùng hội thoại và cùng sản phẩm/số lượng trong cửa sổ gần đây.

    So khớp bằng `van_tay_san_pham` để phát hiện trùng giữa đơn AI và đơn thủ công
    kể cả khi thứ tự sản phẩm hoặc số dòng trùng SKU khác nhau.
    """
    van_tay = van_tay_san_pham(lines)
    rows = await conn.fetch(
        "SELECT id, ma_don, trang_thai, tao_boi, tong_tien, items, created_at "
        "FROM orders "
        "WHERE conversation_id = $1 "
        "  AND trang_thai <> 'da_huy' "
        "  AND created_at > now() - make_interval(secs => $2) "
        "ORDER BY created_at DESC LIMIT 20",
        cid,
        float(cua_so_giay),
    )
    for r in rows:
        if van_tay_san_pham(_items_tu_json(r.get("items"))) == van_tay:
            return dict(r)
    return None


async def insert_don_trong_tx(
    conn,
    *,
    conversation_id: UUID,
    khach_ten: str,
    khach_sdt: str,
    khach_dia_chi: str,
    lines: list[dict[str, Any]],
    tong: int,
    trang_thai: str,
    ghi_chu: str | None,
    tao_boi: str,
    sinh_ma_don: Callable[[], str],
) -> tuple[dict[str, Any], str]:
    """
    Đọc nguồn `conversations.channel` và INSERT đơn vào `orders` trong transaction hiện hành.

    Bảo toàn ràng buộc BA-KENH-01.3: mọi đơn tạo mới phải gắn hội thoại tồn tại
    và lấy nguyên nguồn `conversations.channel` trong cùng giao dịch, không rơi về
    `'khong_ro'` và không nhận `channel` do client gửi.
    """
    import asyncpg

    kenh_ht = await conn.fetchval(
        "SELECT channel FROM conversations WHERE id = $1",
        conversation_id,
    )
    kenh = str(kenh_ht).strip() if kenh_ht is not None else ""
    if not kenh:
        raise LookupError(
            "Hội thoại không tồn tại" if kenh_ht is None else "Hội thoại thiếu channel"
        )
    for _ in range(5):
        ma_don = sinh_ma_don()
        try:
            # Savepoint: trùng `ma_don` ngẫu nhiên không được làm hỏng giao dịch
            # đang giữ khoá chống trùng.
            async with conn.transaction():
                row = await conn.fetchrow(
                    """
                    INSERT INTO orders (ma_don, conversation_id, channel, khach_ten,
                                        khach_sdt, khach_dia_chi, items,
                                        tong_tien, trang_thai, tao_boi, ghi_chu)
                    VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11) RETURNING id, ma_don
                    """,
                    ma_don,
                    conversation_id,
                    kenh,
                    khach_ten,
                    khach_sdt,
                    khach_dia_chi,
                    lines,
                    tong,
                    trang_thai,
                    tao_boi,
                    ghi_chu,
                )
            return dict(row), kenh
        except asyncpg.UniqueViolationError as exc:
            if getattr(exc, "constraint_name", None) == "orders_ma_don_key":
                continue
            raise
    raise RuntimeError("sinh 5 mã đơn liền đều trùng")


async def bang_chung_sua_don(ma_don: str, conversation_id: Any) -> dict:
    """Snapshot scoped to conversation; ERP is authoritative when linked.

    This is evidence for manual review, NOT permission to mutate a Sales Order.
    No stock reservation or ERP write is performed here.
    """
    don = await db.fetchrow(
        "SELECT id, ma_don, trang_thai, items, updated_at, erp_ma_don, "
        "ma_van_don, trang_thai_giao_hang, yeu_cau_huy_luc "
        "FROM orders WHERE ma_don=$1 AND conversation_id=$2",
        ma_don, UUID(str(conversation_id)),
    )
    if not don:
        raise LoiThaoTacDon(404, "Không tìm thấy đơn thuộc hội thoại này; hỏi lại mã đơn.")
    if (don["trang_thai"] != "da_chot" or don.get("ma_van_don")
            or don.get("yeu_cau_huy_luc")
            or don.get("trang_thai_giao_hang") not in (None, "", "pending")):
        raise LoiThaoTacDon(409, "Đơn không đủ điều kiện đề xuất sửa; cần nhân viên kiểm tra.")
    erp = None
    if don.get("erp_ma_don"):
        from agent.erp import nha_may

        # Cổng GHI: ở chế độ adapter Sales Order nằm bên ERPNext trong khi
        # cổng đọc là tệp (không có `doc_don`). Ngoài adapter hai cổng là một.
        try:
            await nha_may.dong_bo_ghi_neu_can()
            erp = await nha_may.cong_ghi().doc_don(don["erp_ma_don"])
        except Exception as exc:
            raise LoiThaoTacDon(503, "Chưa xác minh được ERP; chưa sửa đơn, cần đối soát.") from exc
        if (not erp or erp.get("name") != don["erp_ma_don"]
                or (erp.get("docstatus"), erp.get("status")) not in (
                    (0, "Draft"), (1, "To Deliver and Bill"), (1, "To Deliver"))
                or not erp.get("modified")):
            raise LoiThaoTacDon(409, "Trạng thái ERP không đủ điều kiện; cần xử lý thủ công.")
        erp = {k: erp[k] for k in ("name", "docstatus", "status", "modified")}
    items = don["items"]
    if isinstance(items, str):
        items = json.loads(items)
    return {
        "order_id": str(don["id"]), "ma_don": don["ma_don"],
        "trang_thai": don["trang_thai"], "items": items,
        "updated_at": str(don["updated_at"]), "erp": erp,
    }


def van_tay(bang_chung: dict) -> str:
    """Vân tay của đơn lúc đề xuất: sổ đơn (dòng, trạng thái, `updated_at`)
    và Sales Order (`docstatus`, `status`, `modified`).

    Lúc duyệt tính lại và SO KHỚP mới thi hành. Đơn đã bị ai đó sửa trong
    lúc đề xuất nằm chờ — nhân viên khác, ERP, một đề xuất khác vừa chạy —
    thì người duyệt đã duyệt một bức ảnh cũ; thi hành là ghi đè thay đổi
    của người kia mà không ai biết.
    """
    return hashlib.sha256(json.dumps(
        bang_chung, sort_keys=True, ensure_ascii=False, default=str).encode()).hexdigest()


# Đề xuất tạo TRƯỚC bản sửa-đơn-tự-động không mang vân tay: nó được viết ra với
# lời hứa "nhân viên xử lý tay", nên duyệt nó vẫn đi đường tay.
PHIEN_BAN_DE_XUAT_SUA = 2


async def de_xuat_sua_don(args: dict, conversation_id: Any, quyet: Any = None) -> dict:
    from agent.ai_agent import uy_quyen

    # Gọi qua `tools.run_tool` thì chốt ủy quyền ở đó đã quyết và chặn mức
    # Không sử dụng. Gọi thẳng (test, mã khác) thì tự quyết ở đây — không có
    # lối nào tạo đề xuất mà bỏ qua chính sách.
    if quyet is None:
        quyet = await uy_quyen.quyet_dinh("sua_don", conversation_id)
    if quyet.bi_cam:
        return await uy_quyen.chan_chuyen_nguoi(
            "de_xuat_sua_don", "Chính sách ủy quyền: AI không được «Sửa đơn đã xác nhận»",
            conversation_id, hanh_dong="sua_don", muc_uy_quyen=quyet.muc)

    ma = str(args.get("ma_don") or "").strip()
    sp = str(args.get("ma_san_pham") or "").strip()
    ly_do = str(args.get("ly_do") or "").strip()
    sl = args.get("so_luong")
    if (not ma or not sp or not ly_do or not conversation_id
            or type(sl) is not int or not 1 <= sl <= 999
            or set(args) - {"ma_don", "ma_san_pham", "ly_do", "so_luong"}):
        return {"da_de_xuat": False, "da_sua": False,
                "ghi_chu": "Hỏi lại mã đơn, mã sản phẩm, số lượng mới (1–999) và lý do. "
                           "Chỉ hỗ trợ đề xuất sửa số lượng; không tự suy đoán."}
    try:
        truoc = await bang_chung_sua_don(ma, conversation_id)
    except (LoiThaoTacDon, ValueError) as exc:
        return {"da_de_xuat": False, "da_sua": False, "can_chuyen_nhan_vien": True,
                "ghi_chu": str(exc)}
    dong = [it for it in truoc["items"] if it.get("ma") == sp]
    if len(dong) != 1 or dong[0].get("so_luong") == sl:
        return {"da_de_xuat": False, "da_sua": False,
                "ghi_chu": "Sản phẩm không xác định duy nhất hoặc số lượng không đổi; hỏi lại khách."}
    sau_items = [dict(it, so_luong=sl, thanh_tien=int(it.get("don_gia") or 0) * sl)
                 if it.get("ma") == sp else dict(it) for it in truoc["items"]]
    sau = {"items": sau_items,
           "tong_tien": sum(int(it.get("don_gia") or 0) * int(it.get("so_luong") or 0)
                            for it in sau_items),
           "ghi_chu": "Khách yêu cầu — CHƯA sửa. Duyệt thì hệ thống kiểm lại giá danh mục, "
                      "tồn kho, trạng thái giao/hoá đơn rồi mới sửa."}
    tham_so = {"ma_don": ma, "ma_san_pham": sp, "so_luong": sl, "ly_do": ly_do[:500],
               "van_tay": van_tay(truoc), "phien_ban": PHIEN_BAN_DE_XUAT_SUA}
    digest = hashlib.sha256(json.dumps(
        [truoc, tham_so], sort_keys=True, default=str).encode()).hexdigest()
    # Đề xuất giữ đơn giá đã giảm, mà mức giảm phụ thuộc số món: đổi số lượng
    # là có thể đổi mức. Người duyệt phải biết để tính lại.
    ten_km = sorted({str(it["khuyen_mai"]) for it in truoc["items"] if it.get("khuyen_mai")})
    nhac_km = [f"Đơn đang được giảm theo «{', '.join(ten_km)}». Đổi số lượng có thể đổi "
               "mức giảm: tính lại trước khi sửa"] if ten_km else []
    did, _ = await uy_quyen.tao_de_xuat(
        conversation_id=conversation_id,
        quyet=quyet,
        ly_do_can_duyet=(quyet.ly_do_duyet()
                         or "Sửa đơn đã xác nhận luôn cần người có thẩm quyền duyệt"),
        tham_so=tham_so,
        de_xuat={"tieu_de": f"Đề xuất sửa đơn {ma}", "ly_do": ly_do[:500],
                 "truoc": truoc, "sau": sau, "tao_boi": "agent"},
        can_cu={"nguon": ["Sổ đơn cùng hội thoại; ERP đọc sống nếu đã liên kết"],
                "thieu": ["Giá danh mục, tồn kho và chứng từ giao/hoá đơn được kiểm LẠI lúc duyệt"],
                "rui_ro": ["Đơn đổi sau lúc đề xuất thì không thi hành — cần đề xuất mới",
                           "Đơn đã có vận đơn, phiếu giao hay hoá đơn thì chuyển xử lý tay",
                           *nhac_km]},
        khoa_trung=f"sua_don:{digest}", order_id=truoc["order_id"],
    )
    return {"da_de_xuat": True, "da_sua": False, "de_xuat_id": str(did),
            "ghi_chu": "Đã gửi đề xuất chờ duyệt. Đơn CHƯA sửa; nhân viên sẽ kiểm tra và xử lý."}


async def kiem_tra_bang_chung_thu_cong(dx: dict, *, ma_tham_chieu: str = "") -> dict:
    """
    Kiểm tra lại đơn hàng và đối soát bằng chứng xử lý thủ công trước khi đóng
    đề xuất `cho_xu_ly_thu_cong`. Chỉ ĐỌC sổ đơn và ERPNext, không tự ghi/sửa ERP.

    Bắt buộc đối chiếu số lượng thực tế của đúng `ma_san_pham` sau khi sửa với
    `so_luong` khách yêu cầu — không cho đóng chỉ vì `updated_at`, trạng thái
    hay trường không liên quan thay đổi.
    """
    oid = dx.get("order_id")
    cid = dx.get("conversation_id")
    if not oid or not cid:
        raise LoiThaoTacDon(409, "Đề xuất thiếu liên kết đơn hàng hoặc hội thoại; không thể đóng.")
    don = await db.fetchrow(
        "SELECT id, ma_don, trang_thai, items, updated_at, erp_ma_don, "
        "ma_van_don, trang_thai_giao_hang, yeu_cau_huy_luc "
        "FROM orders WHERE id = $1 AND conversation_id = $2",
        UUID(str(oid)),
        UUID(str(cid)),
    )
    if not don:
        raise LoiThaoTacDon(409, "Đơn hàng không còn tồn tại trong hội thoại; không thể xác nhận.")
    if don["trang_thai"] == "da_huy":
        raise LoiThaoTacDon(409, "Đơn hàng đã bị huỷ; không thể xác nhận đã sửa số lượng.")

    truoc = (dx.get("de_xuat") or {}).get("truoc") or {}
    ts = dx.get("tham_so") or {}
    items = don["items"]
    if isinstance(items, str):
        items = json.loads(items)
    items = items or []

    truoc_items = truoc.get("items") or []
    sp = str(ts.get("ma_san_pham") or "").strip()
    sl_moi = ts.get("so_luong")
    if not sp or type(sl_moi) is not int:
        raise LoiThaoTacDon(409, "Dữ liệu đề xuất thiếu mã sản phẩm hoặc số lượng yêu cầu.")

    dong_cu = [it for it in truoc_items if str(it.get("ma") or "") == sp]
    sl_cu = dong_cu[0].get("so_luong") if len(dong_cu) == 1 else None

    dong_sp = [it for it in items if str(it.get("ma") or "") == sp]
    if len(dong_sp) != 1:
        raise LoiThaoTacDon(
            409,
            f"Không tìm thấy duy nhất dòng sản phẩm «{sp}» trên đơn hiện tại; chưa thể đóng đề xuất.",
        )
    sl_thuc_te = dong_sp[0].get("so_luong")
    if sl_cu is not None and sl_thuc_te == sl_cu:
        raise LoiThaoTacDon(
            409,
            f"Chưa có bằng chứng sửa đơn: số lượng sản phẩm «{sp}» vẫn là {sl_thuc_te} "
            f"(khách yêu cầu {sl_moi}).",
        )
    if sl_thuc_te != sl_moi:
        raise LoiThaoTacDon(
            409,
            f"Số lượng thực tế của sản phẩm «{sp}» ({sl_thuc_te}) không khớp số lượng "
            f"khách yêu cầu ({sl_moi}); chưa thể đóng đề xuất.",
        )

    erp_changed = False
    erp_hien: dict[str, Any] | None = None
    truoc_erp = truoc.get("erp") or {}
    if don.get("erp_ma_don"):
        from agent.erp import nha_may

        try:
            await nha_may.dong_bo_ghi_neu_can()
            erp_hien = await nha_may.cong_ghi().doc_don(don["erp_ma_don"])
        except Exception as exc:
            raise LoiThaoTacDon(
                503,
                "Chưa đọc được ERPNext để đối soát bằng chứng xử lý; chưa đóng đề xuất.",
            ) from exc
        if not erp_hien or erp_hien.get("name") != don["erp_ma_don"]:
            raise LoiThaoTacDon(409, "ERPNext không trả về Sales Order khớp với đơn hàng.")
        if (
            int(erp_hien.get("docstatus") or 0) == 2
            or str(erp_hien.get("status") or "").strip().lower() in {"cancelled", "canceled", "closed"}
        ):
            raise LoiThaoTacDon(
                409,
                "Sales Order trên ERPNext đã huỷ/đóng; không thể xác nhận đã sửa số lượng.",
            )
        erp_changed = (
            str(erp_hien.get("modified") or "") != str(truoc_erp.get("modified") or "")
            or (erp_hien.get("docstatus"), erp_hien.get("status"))
            != (truoc_erp.get("docstatus"), truoc_erp.get("status"))
        )
        if not erp_changed:
            raise LoiThaoTacDon(
                409,
                "Chưa có bằng chứng Sales Order ERPNext đã được cập nhật so với lúc đề xuất; "
                "cần xử lý trên ERPNext trước khi xác nhận.",
            )
        if isinstance(erp_hien.get("items"), list):
            dong_erp = [
                it for it in erp_hien["items"]
                if str(it.get("item_code") or it.get("ma") or "") == sp
            ]
            if len(dong_erp) != 1 or int(dong_erp[0].get("qty") or dong_erp[0].get("so_luong") or 0) != sl_moi:
                raise LoiThaoTacDon(
                    409,
                    f"Số lượng sản phẩm «{sp}» trên ERPNext không khớp yêu cầu ({sl_moi}); chưa thể đóng đề xuất.",
                )

    bang_chung: dict[str, Any] = {
        "ma_don": don["ma_don"],
        "trang_thai_don": don["trang_thai"],
        "updated_at": str(don["updated_at"]),
        "ma_san_pham": sp,
        "so_luong_truoc": sl_cu,
        "so_luong_yeu_cau": sl_moi,
        "so_luong_thuc_te": sl_thuc_te,
        "da_khop_so_luong_yeu_cau": True,
        "thay_doi_noi_bo": True,
    }
    if don.get("erp_ma_don") and erp_hien is not None:
        bang_chung["erp_ma_don"] = don["erp_ma_don"]
        bang_chung["erp_truoc_modified"] = str(truoc_erp.get("modified") or "")
        bang_chung["erp_sau"] = {k: erp_hien.get(k) for k in ("name", "docstatus", "status", "modified")}
        bang_chung["thay_doi_erp"] = erp_changed
    if ma_tham_chieu.strip():
        bang_chung["ma_tham_chieu"] = ma_tham_chieu.strip()[:120]
    return bang_chung


_TRANG_THAI_DOI_SOAT_VD_CHAN = frozenset({
    "sending", "unknown_timeout", "reconciling", "manual_required",
})


def _chan_huy_theo_van_don(ma_vd: str, tt_giao: str) -> None:
    """Vận đơn chưa được hãng xác nhận huỷ hay hoàn thì không cho huỷ đơn."""
    if ma_vd:
        if tt_giao == "delivered":
            raise LoiThaoTacDon(
                409,
                f"Vận đơn {ma_vd} đã giao thành công — không huỷ được. "
                        "Xử lý như đổi trả: nhận hàng về rồi nhập kho (Kho → Nhập).",
            )
        if tt_giao == "ready_to_pick":
            raise LoiThaoTacDon(
                409,
                f"Đơn đã có vận đơn {ma_vd} (chờ lấy hàng) — cần huỷ vận đơn "
                        "trên cổng hãng vận chuyển trước. Khi hãng xác nhận huỷ vận "
                        "đơn, hệ thống sẽ tự cập nhật đơn.",
            )
        if tt_giao in ("delivering", "delivery_failed", "returning"):
            nhan_tt = {
                "delivering": "đang giao hàng",
                "delivery_failed": "giao thất bại",
                "returning": "đang hoàn hàng về kho",
            }[tt_giao]
            raise LoiThaoTacDon(
                409,
                f"Đơn đã có vận đơn {ma_vd} ({nhan_tt}) — hàng đã rời kho nên "
                        "không thể huỷ trực tiếp và không được cộng tồn kho. Liên hệ "
                        "hãng hoàn hàng; khi hãng xác nhận đã hoàn về kho, nhân viên "
                        "kiểm tra thực tế rồi nhập lại kho (Kho → Nhập).",
            )
        if tt_giao not in ("cancelled", "returned"):
            raise LoiThaoTacDon(
                409,
                f"Đơn đã có vận đơn {ma_vd} nhưng chưa xác định rõ trạng thái "
                        "lấy hàng/hoàn hàng — chặn huỷ tự động để tránh cộng tồn kho "
                        "sai. Kiểm tra vận đơn trên cổng hãng trước.",
            )


async def _tra_kho_hoac_giao_viec_kiem(
    *, ma_vd_sau: str, ma_don: str, tt_giao_sau: str, da_lay_hang: bool | None,
    don: dict[str, Any],
) -> tuple[int, bool]:
    """Chỉ tự cộng kho khi chắc chắn hàng chưa rời kho; còn lại sinh việc kiểm tay."""
    from agent.operations import cong_viec

    so_dong = 0
    can_kiem_kho = False
    if not ma_vd_sau:
        so_dong = await kho.tra_hang(ma_don, ly_do="huy_don")
    elif tt_giao_sau == "cancelled" and da_lay_hang is False:
        so_dong = await kho.tra_hang(ma_don, ly_do="huy_don")
    elif tt_giao_sau == "returned":
        can_kiem_kho = True
        await cong_viec.tao_tu_don_hang(
            ma_don,
            tieu_de=f"Kiểm tra hàng hoàn đơn {ma_don}",
            mo_ta=(
                f"Đơn {ma_don} (vận đơn {ma_vd_sau}) đã hoàn về kho. Kiểm tra "
                "số lượng và tình trạng/nguyên seal sản phẩm trước khi nhập lại "
                "kho thủ công (Kho → Nhập). Hệ thống KHÔNG tự động cộng tồn kho."
            )[:1000],
            khoa=f"don_hang:kiem_hang_hoan:{ma_don}",
            conversation_id=don.get("conversation_id"),
            uu_tien="cao",
        )
    elif tt_giao_sau == "cancelled":
        can_kiem_kho = True
        await cong_viec.tao_tu_don_hang(
            ma_don,
            tieu_de=f"Kiểm tra tồn kho đơn {ma_don} (vận đơn đã huỷ)",
            mo_ta=(
                f"Đơn {ma_don} (vận đơn {ma_vd_sau}) đã huỷ nhưng không đủ bằng "
                "chứng hàng chưa rời kho (đơn cũ hoặc đã lấy hàng). Kiểm tra hàng "
                "thực tế tại kho trước khi nhập lại kho thủ công (Kho → Nhập)."
            )[:1000],
            khoa=f"don_hang:kiem_kho_huy_vd:{ma_don}",
            conversation_id=don.get("conversation_id"),
            uu_tien="cao",
        )
    return so_dong, can_kiem_kho


async def _go_hang_cho_day_erp(oid: UUID) -> bool:
    """
    Chế độ adapter: gỡ đơn vừa huỷ khỏi hàng chờ đẩy sang ERPNext. Trả `True`
    khi ERPNext CÓ THỂ đã có Sales Order — khi ấy người phải tra theo `po_no`,
    đúng như đơn bị huỷ lúc `cho_dong_bo` ở luồng cũ. Luật «có thể» nằm ở
    `hang_cho_day.co_the_da_sang`. Ngoài adapter: không làm gì, không một
    truy vấn.

    Không bao giờ ném: huỷ đơn là việc của khách và của kho, một cấu hình ERP
    vô nghĩa (đã bị chặn lúc khởi động) không được biến nó thành lỗi 500.
    """
    from agent.erp import hang_cho_day, nha_may

    try:
        if not nha_may.la_adapter_erpnext():
            return False
    except ValueError:
        return False
    return hang_cho_day.co_the_da_sang(await hang_cho_day.go_khi_huy(oid))


async def _nhac_huy_tay_ben_erp(
    *, don: dict[str, Any], ma_don: str, cu: str, kq: dict, actor: str, oid: UUID,
    ma_vd_sau: str, ghi_nhat_ky: bool = True,
) -> None:
    """
    Huỷ ở đây không huỷ bên ERP: ghi vào kết quả và tạo việc để nhân viên xử lý.

    `ghi_nhat_ky=False` cho lần BẤM LẠI không bù được gì: lời nhắc vẫn hiện và
    việc vẫn được bảo đảm (CSDL chống trùng theo `khoa`), nhưng không thêm một
    dòng `order.cancel_can_huy_tay` cho mỗi lần bấm thừa.
    """
    from agent.operations import cong_viec

    # Huỷ ở đây KHÔNG huỷ bên ERP. Nói thẳng lúc bấm và tạo việc chống trùng
    # để nhân viên xử lý chứng từ bên ERPNext.
    cho_day_co_the_da_sang = await _go_hang_cho_day_erp(oid)
    ben = []
    if don.get("erp_ma_don"):
        ben.append(f"ERP (đơn {don['erp_ma_don']})")
        await cong_viec.tao_tu_don_hang(
            ma_don,
            tieu_de=f"Huỷ Sales Order {don['erp_ma_don']} trên ERPNext cho đơn {ma_don}",
            mo_ta=(
                f"Đơn nội bộ {ma_don} đã bị huỷ. Kiểm tra và huỷ Sales Order "
                f"{don['erp_ma_don']} trên ERPNext để tránh lệch số liệu kho/kế toán."
            )[:1000],
            khoa=f"don_hang:erp_huy_tay:{ma_don}",
            conversation_id=don.get("conversation_id"),
            uu_tien="cao",
        )
    elif cu == "cho_dong_bo" or cho_day_co_the_da_sang:
        ben.append(
            f"ERP (đơn đang chờ đồng bộ — tra ERP theo mã {ma_don}, có thì huỷ)"
        )
        await cong_viec.tao_tu_don_hang(
            ma_don,
            tieu_de=f"Kiểm tra & huỷ đơn {ma_don} trên ERPNext (đang chờ đồng bộ)",
            mo_ta=(
                f"Đơn {ma_don} bị huỷ khi đang chờ đồng bộ ERPNext. Tra Sales Order "
                f"theo po_no={ma_don} trên ERPNext; nếu đã tạo thì huỷ tay."
            )[:1000],
            khoa=f"don_hang:erp_huy_tay:{ma_don}",
            conversation_id=don.get("conversation_id"),
            uu_tien="cao",
        )
    if ben:
        kq["can_huy_tay"] = (
            "Đơn đã có bên " + " và ".join(ben)
            + ": vào đó huỷ tay, hệ thống không tự huỷ hộ."
        )
        if ghi_nhat_ky:
            await db.log_event(
                "order.cancel_can_huy_tay",
                actor=actor,
                ref_id=oid,
                ma_don=ma_don,
                erp_ma_don=don.get("erp_ma_don"),
                ma_van_don=ma_vd_sau or None,
                trang_thai_cu=cu,
            )


async def huy_don(oid: UUID, *, actor: str, conversation_id: Any = None) -> dict:
    """
    Huỷ đơn theo nguyên tắc toàn vẹn tồn kho & vận đơn (BUG-17-04):

    - Chặn huỷ (`409`) khi:
      1. Đơn đã giao thành công (`da_giao` hoặc vận đơn `delivered`).
      2. Đơn đang treo đối soát tạo vận đơn (`sending`, `unknown_timeout`,
         `reconciling`, `manual_required`).
      3. Đơn đã có mã vận đơn nhưng hãng chưa xác nhận huỷ (`cancelled`) hoặc
         chưa hoàn hàng về kho (`returned`) — kể cả đơn cũ không rõ trạng thái
         lấy hàng (`trang_thai_giao_hang` rỗng).
    - Chỉ tự động trả kho (`kho.tra_hang`) khi chắc chắn hàng chưa rời kho:
      1. Chưa tạo vận đơn và không có yêu cầu tạo vận đơn đang treo, HOẶC
      2. Vận đơn đã được hãng xác nhận `cancelled` và `van_don_da_lay_hang IS FALSE`.
    - Khi vận đơn ở trạng thái `returned` hoặc `cancelled` nhưng thiếu bằng chứng
      chưa lấy hàng (đơn cũ `van_don_da_lay_hang IS NULL` hoặc đã lấy `TRUE`):
      KHÔNG tự động cộng tồn kho — sinh công việc kiểm tra thực tế trước khi
      nhập kho thủ công (Kho → Nhập), chống trùng theo `khoa_chong_trung`.
    - Khoá dòng theo cùng thứ tự (`orders` → `shipping_waybill_requests`) với
      `tao_van_don_cho_don` để chống race condition và deadlock.
    """

    # Chỉ khi cửa hàng dùng ERPNext (Single SoR): huỷ ở đây sẽ hoàn tồn vào
    # `ton_kho` PostgreSQL trong khi tồn thật do ERPNext giữ — nên đường này
    # bị khoá và việc huỷ đi qua dịch vụ thương mại có kiểm soát. Chế độ kho
    # PostgreSQL mặc định không chạm nhánh này.
    if kho.la_che_do_single_sor_erpnext():
        raise LoiThaoTacDon(
            409,
            "Hệ thống đang vận hành Single SoR trên ERPNext B1-Lean — bắt buộc hủy đơn qua dịch vụ "
            "thương mại có kiểm soát (Durable Command / cancel_sales_order_atomic), cấm hoàn tồn vào bảng ton_kho PostgreSQL.",
            ma_loi="B1_LEAN_LEGACY_CANCEL_BLOCKED",
        )

    don: Any = None
    don_da_huy: dict[str, Any] | None = None
    async with db.pool().acquire() as conn:
        async with conn.transaction():
            hien = await conn.fetchrow(
                f"""
                SELECT trang_thai, conversation_id, ma_don, erp_ma_don,
                       ma_van_don, don_vi_van_chuyen, trang_thai_giao_hang,
                       van_don_da_lay_hang, so_tien_da_thu, che_do_giao_dich
                FROM orders
                WHERE id = $1
                  AND {sql_khong_phai_don_phong_thu("orders")}
                FOR UPDATE
                """,
                oid,
            )
            if hien is None:
                raise LoiThaoTacDon(404, "Không có đơn này")
            if str(hien.get("che_do_giao_dich") or "legacy") == "b1_lean":
                raise LoiThaoTacDon(
                    409,
                    "Đơn hàng thuộc chế độ giao dịch B1-Lean — bắt buộc hủy qua dịch vụ thương mại "
                    "có kiểm soát (Durable Command), không hủy qua đường legacy hay hoàn tồn PostgreSQL.",
                    ma_loi="B1_LEAN_LEGACY_CANCEL_BLOCKED",
                )
            if conversation_id is not None and str(hien["conversation_id"]) != str(conversation_id):
                raise LoiThaoTacDon(409, "Đơn không thuộc hội thoại của đề xuất.")
            cu = str(hien["trang_thai"] or "")
            if cu == "da_huy":
                # KHÔNG trả `ok` ngay ở đây — xem `_hau_huy`. Cũng không chạy
                # hậu huỷ TRONG giao dịch này: nó đang giữ khoá dòng `orders`,
                # còn `kho.nhap_hang_hoan` khoá theo thứ tự ngược lại (khoá
                # `tra_hang:<mã đơn>` rồi mới tới `orders`) — gọi `tra_hang`
                # khi còn cầm khoá dòng là tự dựng deadlock.
                don_da_huy = dict(hien)
            if cu == "da_giao":
                raise LoiThaoTacDon(
                    409,
                    "Đơn đã giao — không huỷ được: hàng đang ở chỗ khách, huỷ là "
                    "cộng kho một món không có trên kệ. Xử lý như đổi trả: nhận "
                    "hàng về rồi nhập kho (Kho → Nhập).",
                )

            if don_da_huy is None:
                yc_vd = await conn.fetchrow(
                    "SELECT trang_thai, ma_van_don FROM shipping_waybill_requests "
                    "WHERE order_id = $1 FOR UPDATE",
                    oid,
                )
                tt_yc = str((yc_vd or {}).get("trang_thai") or "")
                if tt_yc in _TRANG_THAI_DOI_SOAT_VD_CHAN:
                    raise LoiThaoTacDon(
                        409,
                        f"Đơn đang chờ đối soát tạo vận đơn ({tt_yc}) — không thể huỷ "
                        "lúc này. Hoàn tất đối soát với hãng vận chuyển trước để tránh "
                        "vừa tạo vận đơn vừa trả kho.",
                    )

                ma_vd = str(hien.get("ma_van_don") or (yc_vd or {}).get("ma_van_don") or "").strip()
                tt_giao = str(hien.get("trang_thai_giao_hang") or "").strip()

                _chan_huy_theo_van_don(ma_vd, tt_giao)

                don = await conn.fetchrow(
                    "UPDATE orders SET trang_thai='da_huy', updated_at=now() "
                    "WHERE id=$1 AND trang_thai <> 'da_huy' "
                    "RETURNING ma_don, erp_ma_don, ma_van_don, don_vi_van_chuyen, "
                    "trang_thai_giao_hang, van_don_da_lay_hang, so_tien_da_thu, conversation_id",
                    oid,
                )
    if don is None:
        # Đã huỷ từ trước (hoặc UPDATE không đổi dòng nào): làm nốt hậu huỷ.
        return await _hau_huy(
            don_da_huy or dict(hien), oid=oid, cu="da_huy", actor=actor, bam_lai=True)
    return await _hau_huy(dict(don), oid=oid, cu=cu, actor=actor, bam_lai=False)


async def _hau_huy(
    don: dict[str, Any], *, oid: UUID, cu: str, actor: str, bam_lai: bool,
) -> dict:
    """
    Mọi việc phải làm SAU khi `da_huy` đã commit: trả kho, chốt chuông duyệt,
    nhắc phần phải huỷ tay bên ERP, nhắc hoàn tiền.

    VÌ SAO LẦN BẤM LẠI CŨNG CHẠY QUA ĐÂY (`bam_lai=True`)
    ----------------------------------------------------
    Các bước này nằm NGOÀI giao dịch đặt `da_huy`. Mất kết nối hay tiến trình
    bị khởi động lại đúng khoảng giữa thì đơn đã huỷ mà hàng còn bị giữ. Bản
    trước, lần bấm lại thấy `da_huy` và trả `ok` ngay — hàng nằm trong sổ giữ
    của một đơn không còn sống, vĩnh viễn, và không dòng nhật ký nào nói thế.

    Chạy lại được vì từng bước luỹ đẳng: `kho.tra_hang` tự chống trùng theo sổ
    (mọi lý do hoàn cộng lại, có khoá theo mã đơn) nên đơn đã trả kho thì nhận
    0; việc nhắc có `khoa_chong_trung` duy nhất trong CSDL; chốt chuông duyệt
    là một câu UPDATE có `coalesce`. Luật BUG-17-04 giữ nguyên vì vẫn đi qua
    `_tra_kho_hoac_giao_viec_kiem`: hàng có thể đã rời kho thì KHÔNG tự cộng.

    Lỗi ở đây KHÔNG được nuốt: nuốt là quay lại đúng lỗi cũ. Người bấm thấy
    lỗi thì bấm lại, và lần bấm lại làm nốt.

    Một thứ lần bấm lại KHÔNG khôi phục được: trạng thái trước lúc huỷ (`cu`).
    Đơn bị huỷ khi đang `cho_dong_bo` mà lần đầu hỏng thì lời nhắc "tra ERP
    theo mã đơn" không dựng lại được — chỉ còn nhắc khi đơn đã có `erp_ma_don`.
    """
    from agent.operations import thong_bao_noi_bo

    ma_don = str(don["ma_don"])
    ma_vd_sau = str(don.get("ma_van_don") or "").strip()
    tt_giao_sau = str(don.get("trang_thai_giao_hang") or "").strip()
    da_lay_hang = don.get("van_don_da_lay_hang")

    so_dong, can_kiem_kho = await _tra_kho_hoac_giao_viec_kiem(
        ma_vd_sau=ma_vd_sau, ma_don=ma_don, tt_giao_sau=tt_giao_sau, da_lay_hang=da_lay_hang,
        don=don,
    )

    # Lần bấm lại chỉ ghi nhật ký khi VỪA BÙ được hàng về kho: dòng `huy_don`
    # mới trong sổ kho phải có một sự kiện nói ai bấm và vì sao (sổ biến động
    # dò tác nhân theo `order.cancel`), còn bấm thừa trên đơn đã huỷ trọn vẹn
    # thì không được làm sổ kiểm toán nói đơn bị huỷ nhiều lần.
    da_bu = bam_lai and so_dong > 0
    if not bam_lai or da_bu:
        await db.log_event(
            "order.cancel",
            actor=actor,
            ref_id=oid,
            ma_don=ma_don,
            so_mat_hang_tra_kho=so_dong,
            trang_thai_cu=cu,
            can_kiem_kho=can_kiem_kho,
            **({"bu_hau_huy": True} if da_bu else {}),
        )

    await thong_bao_noi_bo.ket_thuc_duyet_don(None, oid)
    kq: dict = {
        "ok": True,
        "ma_don": ma_don,
        "da_tra_kho": so_dong,
        "can_kiem_kho": can_kiem_kho,
    }
    if bam_lai:
        kq["da_huy_tu_truoc"] = True
        kq["ghi_chu"] = (
            f"Đơn đã huỷ từ trước nhưng kho CHƯA được trả — vừa trả nốt {so_dong} "
            "mặt hàng về kho."
            if da_bu else "Đơn đã huỷ từ trước, không trả kho lần nữa."
        )
    await _nhac_huy_tay_ben_erp(
        don=don, ma_don=ma_don, cu=cu, kq=kq, actor=actor, oid=oid, ma_vd_sau=ma_vd_sau,
        ghi_nhat_ky=not bam_lai or da_bu,
    )
    if int(don.get("so_tien_da_thu") or 0) > 0:
        kq["can_hoan_tien"] = (
            f"Khách đã trả trước {int(don['so_tien_da_thu']):,}đ".replace(",", ".")
            + " — nhớ hoàn tiền cho khách."
        )
    return kq


# =====================================================================
#  Tạo đơn hàng thủ công từ hội thoại (BA-DH-01.1)
# =====================================================================

_SO_LUONG_TOI_DA_DONG = 999


def _chuan_hoa_items_thu_cong(
    items_in: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """
    Validate và gộp nhất quán các dòng trùng SKU.

    Gộp trước khi tra giá/tồn để:
    - Hai dòng cùng SKU được kiểm tổng số lượng so với tồn kho ngay lập tức.
    - Phát hiện mâu thuẫn nếu hai dòng cùng SKU khai báo `don_gia_xac_nhan` khác nhau.
    - Giữ thứ tự xuất hiện đầu tiên và tránh lưu danh sách dòng trùng SKU vào `orders.items`.
    """
    if not items_in:
        raise LoiThaoTacDon(
            422, "Chưa có sản phẩm nào trong đơn.", ma_loi="THIEU_SAN_PHAM"
        )
    gop: dict[str, dict[str, Any]] = {}
    thu_tu: list[str] = []
    for idx, it in enumerate(items_in, start=1):
        if not isinstance(it, dict):
            raise LoiThaoTacDon(
                422, f"Dòng sản phẩm thứ {idx} không hợp lệ.", ma_loi="SAN_PHAM_KHONG_HOP_LE"
            )
        ma = str(it.get("ma") or "").strip()
        if not ma:
            raise LoiThaoTacDon(
                422, f"Dòng sản phẩm thứ {idx} thiếu mã SKU.", ma_loi="SAN_PHAM_KHONG_HOP_LE"
            )
        sl = it.get("so_luong")
        if type(sl) is not int or not 1 <= sl <= _SO_LUONG_TOI_DA_DONG:
            raise LoiThaoTacDon(
                422,
                f"Số lượng của sản phẩm «{ma}» phải là số nguyên từ 1 đến {_SO_LUONG_TOI_DA_DONG}.",
                ma_loi="SO_LUONG_KHONG_HOP_LE",
            )
        gia_xn = it.get("don_gia_xac_nhan")
        if gia_xn is not None and (type(gia_xn) is not int or gia_xn < 0):
            raise LoiThaoTacDon(
                422,
                f"Đơn giá xác nhận của sản phẩm «{ma}» không hợp lệ.",
                ma_loi="GIA_XAC_NHAN_KHONG_HOP_LE",
            )
        if ma in gop:
            cu = gop[ma]
            if (
                cu["don_gia_xac_nhan"] is not None
                and gia_xn is not None
                and cu["don_gia_xac_nhan"] != gia_xn
            ):
                raise LoiThaoTacDon(
                    422,
                    f"Các dòng trùng mã «{ma}» có đơn giá xác nhận khác nhau.",
                    ma_loi="GIA_XAC_NHAN_KHONG_NHAT_QUAN",
                )
            tong_sl = cu["so_luong"] + sl
            if tong_sl > _SO_LUONG_TOI_DA_DONG:
                raise LoiThaoTacDon(
                    422,
                    f"Tổng số lượng của sản phẩm «{ma}» vượt quá {_SO_LUONG_TOI_DA_DONG}.",
                    ma_loi="SO_LUONG_KHONG_HOP_LE",
                )
            cu["so_luong"] = tong_sl
            if cu["don_gia_xac_nhan"] is None and gia_xn is not None:
                cu["don_gia_xac_nhan"] = gia_xn
        else:
            gop[ma] = {"ma": ma, "so_luong": sl, "don_gia_xac_nhan": gia_xn}
            thu_tu.append(ma)
    return [gop[m] for m in thu_tu]


async def _tim_de_xuat_tao_don_trung(
    conn,
    cid: UUID,
    van_tay_sp: str,
) -> dict[str, Any] | None:
    """Tìm đề xuất AI `tao_don` đang `cho_duyet` trùng tập (SKU, số lượng) và trả bản tóm tắt sẵn."""
    rows = await conn.fetch(
        "SELECT id, order_id, tao_luc, de_xuat "
        "FROM ai_de_xuat "
        "WHERE conversation_id = $1 "
        "  AND hanh_dong = 'tao_don' "
        "  AND trang_thai = 'cho_duyet' "
        "  AND het_han_luc > now() "
        "ORDER BY tao_luc DESC LIMIT 20",
        cid,
    )
    for r in rows:
        dx = _dict_tu_json(r.get("de_xuat"))
        sau = _dict_tu_json(dx.get("sau"))
        items_dx = _items_tu_json(sau.get("items"))
        if items_dx and van_tay_san_pham(items_dx) == van_tay_sp:
            return {
                "id": str(r["id"]),
                "order_id": str(r["order_id"]) if r.get("order_id") else None,
                "tieu_de": dx.get("tieu_de"),
                "tong_tien": sau.get("tong_tien"),
                "tao_luc": r["tao_luc"].isoformat() if r.get("tao_luc") else None,
            }
    return None


async def _tim_idempotency_da_luu(
    nguon_db,
    khoa_idem_pham_vi: str,
    van_tay_yeu_cau: str,
) -> UUID | None:
    """
    Kiểm tra khoá idempotency đã tạo đơn trước đó chưa.

    Nếu payload khớp -> trả `order_id` để replay không tạo đơn/trừ kho lần hai.
    Nếu payload khác -> ném 409 `IDEMPOTENCY_XUNG_DOT`.
    Nếu đơn trước đã bị ERP từ chối (`da_huy` + `erp_loi`) -> ném 422 `ERP_TU_CHOI`.
    """
    da_co = await nguon_db.fetchrow(
        "SELECT e.ref_id AS order_id, e.detail, o.ma_don, o.trang_thai, o.erp_loi "
        "FROM events e "
        "JOIN orders o ON o.id = e.ref_id "
        "WHERE e.kind = 'order.created' "
        "  AND e.detail ->> 'khoa_chong_trung_pham_vi' = $1 "
        "ORDER BY e.id DESC LIMIT 1",
        khoa_idem_pham_vi,
    )
    if da_co is None:
        return None
    ev_detail = _dict_tu_json(da_co.get("detail"))
    vt_cu = ev_detail.get("van_tay_yeu_cau")
    if vt_cu and vt_cu != van_tay_yeu_cau:
        raise LoiThaoTacDon(
            409,
            "Khóa chống trùng đã được sử dụng cho một yêu cầu tạo đơn khác.",
            ma_loi="IDEMPOTENCY_XUNG_DOT",
        )
    if da_co["trang_thai"] == "da_huy" and da_co.get("erp_loi"):
        raise LoiThaoTacDon(
            422,
            f"Đơn {da_co['ma_don']} trước đó đã bị ERP từ chối: {da_co['erp_loi']}",
            ma_loi="ERP_TU_CHOI",
            chi_tiet={
                "order_id": str(da_co["order_id"]),
                "ma_don": da_co["ma_don"],
                "trang_thai": da_co["trang_thai"],
                "erp_loi": da_co["erp_loi"],
            },
        )
    return UUID(str(da_co["order_id"]))


def _ket_qua_replay(order_id: UUID) -> dict[str, Any]:
    return {
        "order_id": order_id,
        "idempotent_replay": True,
        "erp": None,
        "erp_loi": None,
    }


async def _xac_thuc_hoi_thoai_tao_don_thu_cong(conversation_id: UUID) -> dict[str, Any]:
    """
    Xác thực hội thoại (loại Phòng thử & hội thoại nhóm) và quyền xử lý AI/nhân viên.

    Đọc trạng thái AI ba cấp từ PostgreSQL qua `runtime.dong_bo()` để không tin RAM cũ;
    tuyệt đối không âm thầm đổi trạng thái hội thoại khi AI đang phụ trách.
    """
    conv = await db.fetchrow(
        f"""
        SELECT c.id, c.account_id, c.contact_id, c.channel, c.nen_tang,
               c.mode, c.status, c.state, c.thread_type,
               ca.agent_bat AS account_agent_bat,
               ({sql_khong_phai_hoi_thoai_phong_thu("c")}) AS khong_phai_phong_thu,
               (c.thread_type = 1 OR (ct.id IS NOT NULL AND {sql_la_nhom("ct")})) AS la_nhom
        FROM conversations c
        LEFT JOIN channel_accounts ca ON ca.id = c.account_id
        LEFT JOIN contacts ct ON ct.id = c.contact_id
        WHERE c.id = $1
        """,
        conversation_id,
    )
    if conv is None:
        raise LoiThaoTacDon(
            404, "Không tìm thấy hội thoại.", ma_loi="HOI_THOAI_KHONG_TON_TAI"
        )
    if not conv["khong_phai_phong_thu"]:
        raise LoiThaoTacDon(
            422,
            "Không được tạo đơn hàng từ hội thoại Phòng thử.",
            ma_loi="HOI_THOAI_PHONG_THU",
        )
    if conv["la_nhom"]:
        raise LoiThaoTacDon(
            422,
            "Không được tạo đơn hàng từ hội thoại nhóm.",
            ma_loi="HOI_THOAI_NHOM",
        )
    kenh_ht = str(conv.get("channel") or "").strip()
    if not kenh_ht or kenh_ht.lower() == "phong_thu":
        raise LoiThaoTacDon(
            422,
            "Hội thoại thiếu thông tin kênh hợp lệ để gắn nguồn đơn hàng.",
            ma_loi="HOI_THOAI_THIEU_KENH",
        )

    if runtime.co_nguon_csdl():
        try:
            await runtime.dong_bo()
        except Exception as exc:  # noqa: BLE001
            raise LoiThaoTacDon(
                503,
                "Không xác minh được trạng thái hoạt động của AI từ cơ sở dữ liệu — thử lại sau.",
                ma_loi="LOI_DOC_TRANG_THAI_AI",
            ) from exc
    da_tiep_quan = conv.get("mode") == "human" or conv.get("status") == "escalated"
    ai_toan_cuc_bat = runtime.enabled()
    ai_kenh_bat = (
        bool(conv["account_agent_bat"])
        if conv.get("account_id") is not None and conv.get("account_agent_bat") is not None
        else True
    )
    if not da_tiep_quan and ai_toan_cuc_bat and ai_kenh_bat:
        raise LoiThaoTacDon(
            409,
            "Hội thoại đang do AI phụ trách. Vui lòng tiếp quản hội thoại trước khi tạo đơn hàng thủ công.",
            ma_loi="CAN_TIEP_QUAN",
        )
    return dict(conv)


async def _tinh_gia_va_kiem_ton_thu_cong(
    dong_chuan: list[dict[str, Any]],
    tong_tien_xac_nhan: int | None,
) -> tuple[list[dict[str, Any]], int]:
    """
    Đối chiếu SKU trên danh mục chính thức, tính giá hiện hành, bắt lệch giá
    (`GIA_THAY_DOI`) và kiểm tra tồn kho sống ERP nếu đang dùng cổng ERP ngoài.
    """
    from agent.erp import nha_may

    await nha_may.dong_bo_neu_can()
    catalog = await danh_muc.lay_song()
    theo_ma = {
        str(sp.get("ma") or "").strip(): sp
        for sp in catalog.get("san_pham", [])
        if str(sp.get("ma") or "").strip()
    }
    cong_erp = nha_may.cong() if dung_erp_ngoai() else None

    lines: list[dict[str, Any]] = []
    lech_gia: list[dict[str, Any]] = []
    for d in dong_chuan:
        ma = d["ma"]
        sl = d["so_luong"]
        sp = theo_ma.get(ma)
        if sp is None or sp.get("ngung_ban"):
            raise LoiThaoTacDon(
                422,
                f"Sản phẩm «{ma}» không tồn tại trong danh mục hoặc đã ngừng bán.",
                ma_loi="SAN_PHAM_KHONG_HOP_LE",
                chi_tiet={"ma": ma},
            )
        if cong_erp is not None:
            gia_song = await cong_erp.gia(ma, bo_qua_cache=True)
            if gia_song is None or gia_song.gia_ban <= 0:
                raise LoiThaoTacDon(
                    503,
                    f"Chưa tra được giá hiện hành của «{sp['ten']}» từ ERP.",
                    ma_loi="KHONG_TRA_DUOC_GIA",
                    chi_tiet={"ma": ma},
                )
            don_gia = gia_song.gia_ban
        else:
            gia_raw = sp.get("gia")
            if gia_raw is None or int(gia_raw) <= 0:
                raise LoiThaoTacDon(
                    422,
                    f"Sản phẩm «{sp['ten']}» chưa có giá bán hợp lệ trong danh mục.",
                    ma_loi="SAN_PHAM_KHONG_HOP_LE",
                    chi_tiet={"ma": ma},
                )
            don_gia = int(gia_raw)

        ten_sp = str(sp.get("ten") or ma)
        lines.append({
            "ma": ma,
            "ten": ten_sp,
            "don_gia": don_gia,
            "so_luong": sl,
            "thanh_tien": don_gia * sl,
        })

    # Cùng phép trừ với đơn do AI lên. So giá SAU khuyến mãi: form tạo đơn điền giá
    # niêm yết, nên lần gửi đầu nhân viên thấy giá đã giảm rồi mới xác nhận với khách.
    try:
        lines = khuyen_mai_nha.ap_dung(lines, await khuyen_mai_nha.dang_chay())
    except Exception as exc:
        await db.log_event("khuyen_mai.doc_loi", loi=f"{type(exc).__name__}: {exc}"[:200])
        raise LoiThaoTacDon(503, "Chưa đọc được khuyến mãi nên chưa tính được đúng tổng tiền. "
                                 "Đơn chưa được tạo, hãy thử lại.", ma_loi="KHUYEN_MAI_DOC_LOI") from exc
    tong = sum(ln["thanh_tien"] for ln in lines)
    for d, ln in zip(dong_chuan, lines, strict=True):
        ma, ten_sp, don_gia, sl = ln["ma"], ln["ten"], ln["don_gia"], ln["so_luong"]
        if d["don_gia_xac_nhan"] is not None and d["don_gia_xac_nhan"] != don_gia:
            lech_gia.append({
                "ma": ma,
                "ten": ten_sp,
                "so_luong": sl,
                "don_gia_xac_nhan": d["don_gia_xac_nhan"],
                "don_gia_hien_hanh": don_gia,
                "thanh_tien_hien_hanh": ln["thanh_tien"],
            })

    if lech_gia or (tong_tien_xac_nhan is not None and tong != tong_tien_xac_nhan):
        ten_km = ", ".join(dict.fromkeys(ln["khuyen_mai"] for ln in lines if ln.get("khuyen_mai")))
        raise LoiThaoTacDon(
            409,
            (f"Đang có khuyến mãi «{ten_km}», giá đã tính lại theo số lượng. Hãy báo khách giá mới rồi xác nhận."
             if ten_km else
             "Giá bán sản phẩm đã thay đổi so với lúc xác nhận. Vui lòng kiểm tra giá hiện hành và xác nhận lại với khách."),
            ma_loi="GIA_THAY_DOI",
            chi_tiet={
                "tong_tien_xac_nhan": tong_tien_xac_nhan,
                "tong_tien_hien_hanh": tong,
                "items_hien_hanh": [
                    {
                        "ma": ln["ma"],
                        "ten": ln["ten"],
                        "so_luong": ln["so_luong"],
                        "don_gia_hien_hanh": ln["don_gia"],
                        "thanh_tien_hien_hanh": ln["thanh_tien"],
                    }
                    for ln in lines
                ],
                "items_lech_gia": lech_gia,
            },
        )

    if cong_erp is not None:
        for ln in lines:
            loi_ton, ton = await kiem_tra_ton_song_erp(cong_erp, ln["ma"], ln["so_luong"])
            if loi_ton == "khong_tra_duoc":
                raise LoiThaoTacDon(
                    503,
                    f"Chưa tra được tồn kho sống của «{ln['ten']}» từ ERP.",
                    ma_loi="KHONG_TRA_DUOC_TON_KHO",
                    chi_tiet={"ma": ln["ma"]},
                )
            if loi_ton in ("het_hang", "khong_du"):
                thong_diep = (
                    f"{ln['ten']} đang hết hàng, không thể tạo đơn."
                    if loi_ton == "het_hang"
                    else f"{ln['ten']} chỉ còn {ton} sản phẩm, không đủ {ln['so_luong']}."
                )
                raise LoiThaoTacDon(
                    409,
                    thong_diep,
                    ma_loi="KHONG_DU_TON_KHO",
                    chi_tiet={
                        "ma": ln["ma"],
                        "ton_kho": ton,
                        "so_luong_yeu_cau": ln["so_luong"],
                    },
                )
    return lines, tong


async def _kiem_tra_de_xuat_ai_thay_the(
    conversation_id: UUID,
    de_xuat_ai_id: UUID | None,
) -> None:
    """Làm sạch đề xuất AI quá hạn và xác minh `de_xuat_ai_id` nếu nhân viên tạo đơn thay thế."""
    from agent.ai_agent import uy_quyen

    await uy_quyen.het_han_qua_han(conversation_id)
    if de_xuat_ai_id is None:
        return

    dx_row = await db.fetchrow(
        "SELECT id, conversation_id, hanh_dong, trang_thai, order_id "
        "FROM ai_de_xuat WHERE id = $1",
        de_xuat_ai_id,
    )
    if (
        dx_row is None
        or str(dx_row["conversation_id"]) != str(conversation_id)
        or dx_row["hanh_dong"] != "tao_don"
    ):
        raise LoiThaoTacDon(
            404,
            "Không tìm thấy đề xuất tạo đơn AI hợp lệ trong hội thoại này.",
            ma_loi="DE_XUAT_KHONG_TON_TAI",
        )
    if dx_row["trang_thai"] != "cho_duyet":
        raise LoiThaoTacDon(
            409,
            "Đề xuất AI này không còn ở trạng thái chờ duyệt.",
            ma_loi="DE_XUAT_KHONG_CHO_DUYET",
        )
    if dx_row.get("order_id") is not None:
        raise LoiThaoTacDon(
            409,
            "Đề xuất AI này đã gắn với một đơn hàng chờ duyệt — hãy duyệt hoặc huỷ đơn đó thay vì tạo đơn mới.",
            ma_loi="DE_XUAT_DA_CO_DON",
            chi_tiet={"order_id": str(dx_row["order_id"])},
        )


def _chan_thieu_thong_tin_giao(thieu: list[str], loi_dia_gioi: str | None) -> None:
    """Thiếu hoặc mâu thuẫn thông tin giao hàng thì báo rõ thiếu gì."""
    if thieu:
        raise LoiThaoTacDon(
            422,
            "Thiếu thông tin giao hàng: " + ", ".join(thieu) + ".",
            ma_loi="THIEU_THONG_TIN_GIAO_HANG",
            chi_tiet={"thieu_thong_tin": thieu},
        )
    if loi_dia_gioi:
        raise LoiThaoTacDon(
            422,
            loi_dia_gioi,
            ma_loi="DIA_CHI_MAU_THUAN",
            chi_tiet={"thieu_thong_tin": ["địa chỉ đúng"]},
        )


def _van_tay_yeu_cau_tao_don(
    *, conversation_id: UUID, dong_chuan: list[dict[str, Any]], ten: str, sdt: str,
    dia_chi: str, ghi_chu_sach: str | None, de_xuat_ai_id: UUID | None,
) -> str:
    """Vân tay nội dung yêu cầu, để phân biệt gửi lại với đơn khác dùng lại khoá."""
    van_tay_yeu_cau = hashlib.sha256(
        json.dumps(
            {
                "conversation_id": str(conversation_id),
                "items": [{"ma": d["ma"], "so_luong": d["so_luong"]} for d in dong_chuan],
                "khach_ten": ten,
                "khach_sdt": sdt,
                "khach_dia_chi": dia_chi,
                "ghi_chu": ghi_chu_sach or "",
                "de_xuat_ai_id": str(de_xuat_ai_id) if de_xuat_ai_id else None,
            },
            sort_keys=True,
            ensure_ascii=False,
        ).encode("utf-8")
    ).hexdigest()
    return van_tay_yeu_cau


async def _chan_trung_de_xuat_ai(
    *, de_xuat_ai_id: UUID | None, xac_nhan_dat_them: bool, conn: Any, conversation_id: UUID,
    van_tay_sp: str,
) -> None:
    """AI đang có đề xuất cùng sản phẩm chờ duyệt: bắt chọn một, không tạo đôi."""
    if de_xuat_ai_id is None and not xac_nhan_dat_them:
        dx_trung = await _tim_de_xuat_tao_don_trung(
            conn, conversation_id, van_tay_sp
        )
        if dx_trung is not None:
            raise LoiThaoTacDon(
                409,
                "Hội thoại đang có đề xuất tạo đơn của AI chờ duyệt với cùng sản phẩm. "
                                "Hãy duyệt/từ chối đề xuất đó, chọn tạo đơn thay thế đề xuất (de_xuat_ai_id), "
                                "hoặc xác nhận đặt thêm đơn mới.",
                ma_loi="TRUNG_DE_XUAT_AI",
                chi_tiet={"de_xuat_trung": dx_trung},
            )


async def _ghi_su_kien_tao_don(
    *, row: dict[str, Any], tong: int, conversation_id: UUID, conv: dict[str, Any],
    actor_sach: str, nguoi_id: UUID | None, khoa_idem_pham_vi: str | None,
    khoa_idem: str | None, van_tay_yeu_cau: str, de_xuat_ai_id: UUID | None, conn: Any,
) -> None:
    """Sự kiện `order.created` trong cùng giao dịch, mang dấu chống trùng."""
    detail_ev: dict[str, Any] = {
        "ma_don": row["ma_don"],
        "tong_tien": tong,
        "trang_thai": "da_chot",
        "hoi_thoai_id": str(conversation_id),
        "conversation_id": str(conversation_id),
        "account_id": str(conv["account_id"]) if conv.get("account_id") else None,
        "contact_id": str(conv["contact_id"]) if conv.get("contact_id") else None,
        "nguoi_khoi_tao": actor_sach,
        "nguoi_tao_id": str(nguoi_id) if nguoi_id else None,
        "nguoi_phe_duyet": None,
        "nguon_thuc_thi": "thu_cong",
    }
    if khoa_idem_pham_vi is not None:
        detail_ev["khoa_chong_trung"] = khoa_idem
        detail_ev["khoa_chong_trung_pham_vi"] = khoa_idem_pham_vi
        detail_ev["van_tay_yeu_cau"] = van_tay_yeu_cau
    if de_xuat_ai_id is not None:
        detail_ev["de_xuat_ai_id"] = str(de_xuat_ai_id)
    await conn.execute(
        "INSERT INTO events (kind, actor, ref_id, detail) "
        "VALUES ('order.created', $1, $2, $3)",
        actor_sach,
        row["id"],
        detail_ev,
    )


async def _dong_bo_erp_sau_khi_luu(
    *, row: dict[str, Any], ten: str, sdt: str, dia_chi: str, lines: list[dict[str, Any]],
    ghi_chu_sach: str | None,
) -> dict[str, Any]:
    """Đơn đã lưu xong mới đẩy ERP; ERP từ chối thì báo rõ, ERP chậm thì đơn vào hàng chờ."""
    from agent.erp import day_don

    # 5. Đồng bộ ERPNext và trả kết quả.
    kq_erp = await day_don.day_don_da_luu(
        row["id"],
        ma_don=row["ma_don"],
        khach_ten=ten,
        khach_sdt=sdt,
        khach_dia_chi=dia_chi,
        items=lines,
        ghi_chu=ghi_chu_sach or "",
    )
    if kq_erp.ket_cuc == "tu_choi":
        raise LoiThaoTacDon(
            422,
            f"ERP từ chối đơn {row['ma_don']}: {kq_erp.ly_do}",
            ma_loi="ERP_TU_CHOI",
            chi_tiet={
                "order_id": str(row["id"]),
                "ma_don": row["ma_don"],
                "trang_thai": "da_huy",
                "erp_loi": kq_erp.ly_do,
            },
        )
    return {
        "order_id": row["id"],
        "ma_don": row["ma_don"],
        "idempotent_replay": False,
        "erp": kq_erp.ket_cuc,
        "erp_loi": kq_erp.ly_do or None,
    }


async def tao_don_thu_cong(
    *,
    conversation_id: UUID,
    items: list[dict[str, Any]],
    khach_ten: str,
    khach_sdt: str,
    khach_dia_chi: str,
    khach_da_xac_nhan: bool,
    actor: str,
    nguoi_id: UUID | None = None,
    ghi_chu: str | None = None,
    tong_tien_xac_nhan: int | None = None,
    khoa_chong_trung: str | None = None,
    xac_nhan_dat_them: bool = False,
    de_xuat_ai_id: UUID | None = None,
) -> dict[str, Any]:
    """
    Nhân viên trực tiếp tạo đơn hàng từ hội thoại khách hàng (BA-DH-01.1).

    Tách rạch ròi với luồng AI (`tools._tao_don_hang`):
    - Không đi qua LLM, không áp dụng công tắc AI, chế độ Gợi ý/Tự động,
      hạn mức tự chốt hay chính sách phê duyệt dành riêng cho AI.
    - Xác minh hội thoại hợp lệ (loại Phòng thử và hội thoại nhóm) và trạng thái
      phân định quyền xử lý giữa AI và nhân viên từ PostgreSQL.
    - Giá bán luôn lấy từ danh mục chính thức; phát hiện lệch giá nếu client
      gửi giá/tổng tiền đã xác nhận.
    - Lưu đơn + trừ kho (`kho.giu_hang`) + ghi sự kiện `order.created` (kèm
      dấu idempotency) trong MỘT giao dịch nguyên tử; lỗi hoặc thiếu tồn sẽ
      rollback sạch không để lại đơn rác hay lệch kho.
    - Sau commit tái sử dụng `agent.erp.day_don.day_don_da_luu`.
    """

    # Chỉ khi cửa hàng dùng ERPNext (Single SoR) — xem `huy_don`. Chế độ kho
    # PostgreSQL mặc định đi tiếp như cũ.
    if kho.la_che_do_single_sor_erpnext():
        raise LoiThaoTacDon(
            409,
            "Hệ thống đang vận hành Single SoR trên ERPNext B1-Lean — bắt buộc tạo đơn qua Quote Snapshot "
            "& Durable Command (/api/don-hang-thuong-mai/*), cấm tạo đơn 1 chiều hoặc trừ bảng ton_kho PostgreSQL.",
            ma_loi="B1_LEAN_LEGACY_ORDER_CREATE_BLOCKED",
        )

    # 1. Xác thực yêu cầu, hội thoại và quyền xử lý.
    if khach_da_xac_nhan is not True:
        raise LoiThaoTacDon(
            422,
            "Khách chưa xác nhận đặt đơn. Vui lòng xác nhận đầy đủ thông tin đơn hàng với khách trước khi tạo đơn.",
            ma_loi="CHUA_XAC_NHAN_KHACH",
        )

    ten, sdt, dia_chi, thieu, loi_dia_gioi = kiem_tra_thong_tin_giao_hang(
        khach_ten, khach_sdt, khach_dia_chi
    )
    _chan_thieu_thong_tin_giao(thieu, loi_dia_gioi)

    dong_chuan = _chuan_hoa_items_thu_cong(items)
    conv = await _xac_thuc_hoi_thoai_tao_don_thu_cong(conversation_id)

    # 2. Chuẩn hóa dữ liệu đơn và kiểm tra idempotency.
    ghi_chu_sach = (ghi_chu.strip()[:500] or None) if ghi_chu is not None else None
    khoa_idem = ((khoa_chong_trung or "").strip()[:120] or None)
    actor_sach = (actor or "").strip() or "staff"
    khoa_idem_pham_vi = f"tao_don_thu_cong:{conversation_id}:{khoa_idem}" if khoa_idem else None
    van_tay_yeu_cau = _van_tay_yeu_cau_tao_don(
        conversation_id=conversation_id, dong_chuan=dong_chuan, ten=ten, sdt=sdt,
        dia_chi=dia_chi, ghi_chu_sach=ghi_chu_sach, de_xuat_ai_id=de_xuat_ai_id,
    )

    # Kiểm tra nhanh idempotency trước bước đọc tồn kho/giá: nếu lần gửi trước
    # đã tạo đơn và trừ sạch món cuối trong kho, retry kỹ thuật vẫn trả lại
    # đúng đơn đã tạo thay vì báo hết hàng hay đổi giá oan.
    if khoa_idem_pham_vi is not None:
        da_tao_id = await _tim_idempotency_da_luu(db, khoa_idem_pham_vi, van_tay_yeu_cau)
        if da_tao_id is not None:
            return _ket_qua_replay(da_tao_id)

    # 3. Xác định giá, tồn kho sống ERP và đề xuất AI thay thế (nếu có).
    lines, tong = await _tinh_gia_va_kiem_ton_thu_cong(dong_chuan, tong_tien_xac_nhan)
    await _kiem_tra_de_xuat_ai_thay_the(conversation_id, de_xuat_ai_id)

    # 4. Kiểm tra trùng nghiệp vụ và lưu đơn trong transaction nguyên tử.
    van_tay_sp = van_tay_san_pham(lines)
    don_trung_de_ghi_log: str | None = None
    row: dict[str, Any] | None = None
    replay_order_id: UUID | None = None

    try:
        async with db.pool().acquire() as conn:
            async with conn.transaction():
                # Đồ thị khoá 1 chiều chống deadlock: idem -> sp -> ton_kho (sorted).
                if khoa_idem_pham_vi is not None:
                    await conn.execute(
                        "SELECT pg_advisory_xact_lock(hashtext($1))",
                        khoa_idem_pham_vi,
                    )
                    replay_order_id = await _tim_idempotency_da_luu(
                        conn, khoa_idem_pham_vi, van_tay_yeu_cau
                    )

                if replay_order_id is None:
                    await conn.execute(
                        "SELECT pg_advisory_xact_lock(hashtext($1))",
                        f"tao_don:{conversation_id}:{van_tay_sp}",
                    )
                    await _chan_trung_de_xuat_ai(
                        de_xuat_ai_id=de_xuat_ai_id, xac_nhan_dat_them=xac_nhan_dat_them,
                        conn=conn, conversation_id=conversation_id, van_tay_sp=van_tay_sp,
                    )
                    if not xac_nhan_dat_them:
                        don_trung = await tim_don_trung_gan_day(
                            conn,
                            conversation_id,
                            lines,
                            cua_so_giay=CUA_SO_CHONG_TRUNG_GIAY,
                        )
                        if don_trung is not None:
                            don_trung_de_ghi_log = str(don_trung["ma_don"])
                            raise LoiThaoTacDon(
                                409,
                                f"Đơn {don_trung['ma_don']} với đúng các sản phẩm này vừa được tạo trong hội thoại. "
                                "Kiểm tra lại đơn hiện có hoặc bật xác nhận đặt thêm nếu khách mua đơn mới.",
                                ma_loi="TRUNG_DON_GAN_DAY",
                                chi_tiet={
                                    "don_trung": {
                                        "id": str(don_trung["id"]),
                                        "ma_don": don_trung["ma_don"],
                                        "trang_thai": don_trung["trang_thai"],
                                        "tao_boi": don_trung.get("tao_boi") or "agent",
                                        "tong_tien": int(don_trung.get("tong_tien") or 0),
                                        "created_at": don_trung["created_at"].isoformat() if don_trung.get("created_at") else None,
                                    }
                                },
                            )

                    row, _kenh = await insert_don_trong_tx(
                        conn,
                        conversation_id=conversation_id,
                        khach_ten=ten,
                        khach_sdt=sdt,
                        khach_dia_chi=dia_chi,
                        lines=lines,
                        tong=tong,
                        trang_thai="da_chot",
                        ghi_chu=ghi_chu_sach,
                        tao_boi=actor_sach,
                        sinh_ma_don=_sinh_ma_don,
                    )
                    du_hang, ly_do_kho = await kho.giu_hang(lines, row["ma_don"], conn=conn)
                    if not du_hang:
                        raise LoiThaoTacDon(
                            409, ly_do_kho, ma_loi="KHONG_DU_TON_KHO"
                        )

                    await _ghi_su_kien_tao_don(
                        row=row, tong=tong, conversation_id=conversation_id, conv=conv,
                        actor_sach=actor_sach, nguoi_id=nguoi_id,
                        khoa_idem_pham_vi=khoa_idem_pham_vi, khoa_idem=khoa_idem,
                        van_tay_yeu_cau=van_tay_yeu_cau, de_xuat_ai_id=de_xuat_ai_id, conn=conn,
                    )
    except LoiThaoTacDon:
        if don_trung_de_ghi_log:
            await db.log_event(
                "order.trung_bo_qua",
                actor=actor_sach,
                ref_id=conversation_id,
                ma_don=don_trung_de_ghi_log,
                hoi_thoai_id=str(conversation_id),
                nguon_thuc_thi="thu_cong",
            )
        raise
    except LookupError as exc:
        raise LoiThaoTacDon(404, str(exc), ma_loi="HOI_THOAI_KHONG_TON_TAI") from exc
    except Exception as exc:  # noqa: BLE001
        await db.log_event(
            "order.luu_that_bai",
            actor=actor_sach,
            ref_id=conversation_id,
            hoi_thoai_id=str(conversation_id),
            loi=f"{type(exc).__name__}: {exc}"[:300],
            rang_buoc=getattr(exc, "constraint_name", None),
        )
        raise LoiThaoTacDon(
            500,
            f"Lỗi hệ thống khi lưu đơn hàng ({type(exc).__name__}). Đơn chưa được ghi nhận.",
            ma_loi="LOI_LUU_DON",
        ) from exc

    if replay_order_id is not None:
        return _ket_qua_replay(replay_order_id)

    assert row is not None
    return await _dong_bo_erp_sau_khi_luu(
        row=row, ten=ten, sdt=sdt, dia_chi=dia_chi, lines=lines, ghi_chu_sach=ghi_chu_sach,
    )
