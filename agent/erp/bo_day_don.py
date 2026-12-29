"""
Bộ đẩy nền của chế độ ADAPTER: lấy đơn khỏi hàng chờ, đẩy sang ERPNext.

`vong_dong_bo_loop` gọi `quet_hang_cho()` mỗi nhịp khi cửa hàng chạy
`ERP_LOAI=tep` + `ERP_DICH_DAY_DON=erpnext`. Hàng chờ và mọi câu SQL của nó
nằm ở `agent/erp/hang_cho_day.py`; việc gọi ERPNext (kèm bốn lưới chống đơn
trùng) vẫn là `day_don.day_don` — tệp này chỉ nối hai thứ đó và quyết định
NÓI VỚI AI khi một đơn không sang được.

NGUYÊN TẮC
----------
ERPNext hỏng kiểu gì thì đơn vẫn nguyên, và NGƯỜI phải biết.

  * Không kết cục nào ở đây đổi `trang_thai`, huỷ đơn hay trả hàng về kho.
  * `khong_nhan` luôn kèm MỘT VIỆC cho người (màn Công việc) và một sự kiện
    nhật ký — một cột đổi giá trị mà không ai được báo là hỏng im lặng.
  * Lỗi của CẤU HÌNH (thiếu URL/khoá, khoá giải mã hỏng) không phải lỗi của
    từng đơn: không đơn nào bị trừ lượt thử vì nó. Chuyện ấy lộ ra ở nhật ký
    và ở mục «Kho / ERP» của sức khoẻ.
"""
from __future__ import annotations

import time
import uuid
from typing import Any

from agent import db
from agent.config import settings
from agent.erp import day_don, hang_cho_day

# Cùng một lỗi cấu hình lặp lại mỗi phút thì nhật ký chỉ cần nói lại sau
# chừng này giây — 1.440 dòng giống nhau mỗi ngày là cách chôn dòng thứ 1.441.
_BAO_LOI_LAI_SAU_GIAY = 1800.0
_LOI_DA_BAO: dict[str, float] = {}


async def quet_hang_cho(nguon: Any = None, *, gioi_han: int = 20) -> dict:
    """
    Một lượt đẩy. Trả thống kê; có khoá `loi` khi lượt không chạy được.

    `nguon` chỉ để test tiêm ERPNext giả. Chạy thật thì dựng NGUỒN GHI một lần
    cho cả lượt (một phiên HTTP), đóng lại khi xong.
    """
    dem: dict[str, Any] = {
        "da_xet": 0, "da_day": 0, "cho_lai": 0, "khong_nhan": 0,
        "bo_vi_huy": 0, "huy_giua_chung": 0,
    }
    if not settings.erp_ghi_don:
        # Công tắc là nút TẠM DỪNG: đơn ở nguyên trong hàng, không gọi mạng.
        # Sức khoẻ nói ra chuyện đang tạm dừng — xem `agent/suc_khoe.py`.
        return dem

    dem["bo_vi_huy"] = await _go_don_da_huy()

    tu_tao = None
    if nguon is None:
        try:
            nguon = tu_tao = await _dung_nguon_ghi()
        except Exception as exc:  # noqa: BLE001 — cấu hình sai không được làm chết vòng nền
            dem["loi"] = f"{type(exc).__name__}: {exc}"[:300]
            await _bao_loi_cau_hinh(dem["loi"])
            return dem
    _LOI_DA_BAO.clear()

    khoa = uuid.uuid4().hex
    try:
        for _ in range(max(0, gioi_han)):
            viec = await hang_cho_day.nhan_viec(khoa)
            if viec is None:
                break
            dem["da_xet"] += 1
            dem[await _day_mot_don(viec, khoa, nguon)] += 1
    finally:
        if tu_tao is not None:
            await _dong_nguon(tu_tao)
    return dem


async def _dung_nguon_ghi() -> Any:
    from agent.erp import nha_may

    await nha_may.dong_bo_ghi_neu_can()
    nha_may.kiem_loi_ghi_neu_can()
    return nha_may.tao_nguon_ghi()


async def _dong_nguon(nguon: Any) -> None:
    aclose = getattr(getattr(nguon, "_client", None), "aclose", None)
    if callable(aclose):
        try:
            await aclose()
        except Exception:  # noqa: BLE001 — đóng phiên hỏng không phải việc của đơn nào
            pass


async def _bao_loi_cau_hinh(loi: str) -> None:
    bay_gio = time.monotonic()
    lan_truoc = _LOI_DA_BAO.get(loi)
    if lan_truoc is not None and bay_gio - lan_truoc < _BAO_LOI_LAI_SAU_GIAY:
        return
    _LOI_DA_BAO.clear()
    _LOI_DA_BAO[loi] = bay_gio
    await db.log_event("erp.hang_cho_day_loi", error=loi)


async def _go_don_da_huy() -> int:
    """Gỡ đơn đã huỷ khỏi hàng chờ; đơn nào ERPNext CÓ THỂ đã có thì sinh việc tra."""
    from agent.operations import cong_viec

    da_go = await hang_cho_day.don_dep()
    for don in da_go:
        ma_don = str(don["ma_don"])
        da_thu = int(don.get("erp_so_lan_thu") or 0)
        await db.log_event("erp.don_go_khoi_hang_cho", ref_id=don["id"],
                           ma_don=ma_don, so_lan_da_thu=da_thu)
        if da_thu > 0:
            # Đã gọi ERPNext ít nhất một lần mà không biết kết quả: Sales Order
            # có thể đang sống bên đó cho một đơn đã huỷ bên này.
            await cong_viec.tao_tu_don_hang(
                ma_don,
                tieu_de=f"Kiểm tra & huỷ đơn {ma_don} trên ERPNext (đang chờ đồng bộ)",
                mo_ta=(
                    f"Đơn {ma_don} bị huỷ khi đang chờ đẩy sang ERPNext, sau {da_thu} "
                    f"lần thử chưa rõ kết quả. Tra Sales Order theo po_no={ma_don} "
                    "trên ERPNext; nếu đã tạo thì huỷ tay."
                ),
                khoa=f"don_hang:erp_huy_tay:{ma_don}",
                conversation_id=don.get("conversation_id"),
            )
    return len(da_go)


async def _day_mot_don(viec: dict, khoa: str, nguon: Any) -> str:
    """Đẩy một đơn đã nhận. Trả tên ô thống kê. Không ném."""
    so_lan_moi = int(viec.get("erp_so_lan_thu") or 0) + 1
    try:
        kq = await day_don.day_don(
            ma_don=str(viec["ma_don"]), khach_ten=viec["khach_ten"],
            khach_sdt=viec["khach_sdt"], khach_dia_chi=viec["khach_dia_chi"],
            items=day_don.items_cua_don(viec["items"]),
            ghi_chu=viec.get("ghi_chu") or "", nguon=nguon,
        )
    except Exception as exc:  # noqa: BLE001 — `day_don` hứa không ném; nếu nó thất hứa thì cũng không được im
        kq = day_don.KetQuaDay(ket_cuc="cho_lai", ly_do=f"{type(exc).__name__}: {exc}"[:300])

    if kq.ket_cuc == "xong" and kq.erp_ma_don:
        return await _ghi_da_day(viec, kq)
    if kq.ket_cuc == "tat":
        # Công tắc bị tắt đúng giữa lượt: trả việc về hàng, không tính lượt thử.
        await hang_cho_day.nha_khoa(viec["id"], khoa)
        return "cho_lai"

    tu_choi = kq.ket_cuc == "tu_choi"
    ly_do = kq.ly_do or ("ERP báo xong nhưng không trả mã đơn" if kq.ket_cuc == "xong" else "")
    bo_cuoc = tu_choi or so_lan_moi >= hang_cho_day.SO_LAN_TOI_DA
    dong = await hang_cho_day.ghi_chua_xong(
        viec["id"], khoa, ly_do, so_lan_moi=so_lan_moi, bo_cuoc=bo_cuoc)
    if dong is None:
        # Người vừa huỷ đơn: hàng chờ đã gỡ, `huy_don` đã lo lời nhắc tra ERPNext.
        return "huy_giua_chung"
    if not bo_cuoc:
        return "cho_lai"
    await _bao_khong_nhan(dong, ly_do, tu_choi=tu_choi, ref_id=viec["id"])
    return "khong_nhan"


async def _ghi_da_day(viec: dict, kq: day_don.KetQuaDay) -> str:
    try:
        dong = await hang_cho_day.ghi_da_day(viec["id"], kq.erp_ma_don, kq.ly_do)
    except Exception as exc:  # noqa: BLE001
        # ERPNext ĐÃ có đơn mà bên này không ghi được mã (CSDL chớp, mã trùng
        # đơn khác…). Lượt sau `tim_don` theo po_no sẽ nhận lại đúng đơn ấy —
        # không tạo đơn thứ hai — nhưng chuyện này phải có dấu vết.
        await db.log_event("erp.hang_cho_day_loi", ref_id=viec["id"],
                           ma_don=str(viec["ma_don"]), erp_ma_don=kq.erp_ma_don,
                           error=f"không ghi được mã ERP: {type(exc).__name__}: {exc}"[:300])
        return "cho_lai"
    ma_don = str(viec["ma_don"])
    if dong is not None and dong["trang_thai"] == "da_huy":
        await day_don.bao_don_huy_con_song_ben_erp(
            ma_don, kq.erp_ma_don, dong.get("conversation_id"))
        return "huy_giua_chung"
    if kq.ly_do:
        await day_don.bao_don_chua_submit(
            ma_don, kq.erp_ma_don, kq.ly_do, (dong or {}).get("conversation_id"))
    return "da_day"


def _ma_hang(items: Any) -> str:
    ds = [str(it.get("ma") or "").strip() for it in day_don.items_cua_don(items)]
    return ", ".join(m for m in ds if m) or "(không đọc được dòng hàng)"


async def _bao_khong_nhan(dong: dict, ly_do: str, *, tu_choi: bool, ref_id: Any) -> None:
    """
    ERPNext không nhận: sự kiện + VIỆC cho người. Đơn vẫn nguyên.

    Việc phải nói đủ để người làm được ngay mà không cần hỏi ai: đơn bên này
    không sao, ERPNext nói gì, ca hay gặp nhất là gì, sửa ở đâu, bấm gì.
    """
    from agent.operations import cong_viec

    ma_don = str(dong["ma_don"])
    so_lan = int(dong.get("erp_so_lan_thu") or 0)
    await db.log_event(
        "erp.don_khong_nhan", ref_id=ref_id, ma_don=ma_don, so_lan=so_lan,
        kieu="tu_choi" if tu_choi else "qua_so_lan", ly_do=(ly_do or "")[:300],
    )
    dau = (
        f"Đơn {ma_don} ĐÃ CHỐT và vẫn nguyên ở hệ thống (kho đã giữ hàng, không "
        "huỷ, không đổi trạng thái) — chỉ là chưa có Sales Order bên ERPNext. "
    )
    if tu_choi:
        giua = (
            f"ERPNext từ chối: {(ly_do or '(không nêu lý do)')[:400]}. "
            "Ca hay gặp nhất: mã hàng chưa có bên ERPNext — hệ thống KHÔNG tự đẩy "
            "sản phẩm sang, nên mỗi mã trong đơn phải có sẵn một Item với "
            f"item_code TRÙNG mã hàng. Mã trong đơn này: {_ma_hang(dong.get('items'))}. "
            "Ngoài ra kiểm kho (ERP_MA_KHO), bảng giá (ERP_PRICELIST) và quyền của "
            "tài khoản API. "
        )
    else:
        giua = (
            f"Đã thử {so_lan} lần đều không tới nơi (lần cuối: "
            f"{(ly_do or 'không rõ')[:300]}). KHÔNG BIẾT ERPNext đã ghi đơn hay chưa: "
            f"tra Sales Order theo po_no={ma_don} trước. Kiểm ERPNext có đang chạy và "
            "mục «Kho / ERP» ở màn Sức khoẻ. "
        )
    cuoi = (
        "Sửa xong thì mở đơn → tab «Đồng bộ ERP» → «Đẩy lại sang ERPNext». Đẩy lại "
        "an toàn: hệ thống tra po_no trước khi tạo nên không sinh Sales Order thứ hai."
    )
    await cong_viec.tao_tu_don_hang(
        ma_don,
        tieu_de=f"ERPNext không nhận đơn {ma_don}",
        mo_ta=(dau + giua + cuoi)[:1500],
        # Kèm số lần NGƯỜI đã đẩy lại: khoá chống trùng là duy nhất kể cả với
        # việc đã đóng, nên hỏng lần nữa sau khi đẩy lại phải ra việc MỚI.
        khoa=f"don_hang:erp_khong_nhan:{ma_don}:{int(dong.get('erp_day_lan_tay') or 0)}",
        conversation_id=dong.get("conversation_id"),
    )
