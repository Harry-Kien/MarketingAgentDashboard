"""
Vỏ REST của cổng kho/ERP. CHỈ ĐỌC.

VÌ SAO KHÔNG CÓ ENDPOINT NÀO GHI
--------------------------------
Cùng lý do đã ghi trong docstring của `agent/mcp_server.py`: thứ gọi vào đây
là một hệ khác. Nó không đi qua năm lớp lưới tuân thủ trong
`agent/ai_agent/agent.py`, không có trần chi phí, không có lưới an toàn chuyển
người. Cho nó quyền tạo đơn hay trừ kho là giao chìa khoá cho một người lạ.

Muốn lên đơn thì đi qua agent, hoặc qua dashboard nơi có người thật bấm nút.

VÌ SAO 503 CHỨ KHÔNG PHẢI 200 KÈM SỐ CŨ
---------------------------------------
Cổng trả `None` nghĩa là "chưa tra được". Dịch nó thành 200 kèm con số lần
trước là để client tin tưởng một con số đã chết — và client thì không có
cách nào biết. 503 nói đúng sự thật.

`/suc-khoe` là ngoại lệ có chủ ý: nó LUÔN trả 200, vì nó là bộ đo chứ không
phải bộ phục vụ dữ liệu. Trả 503 ở đó thì bộ giám sát bên ngoài không phân
biệt được "ERP chết" với "chính API này chết".
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException

from agent import cau_hinh_dong
from agent.erp import nha_may
from agent.erp.hop_dong import LoiERP
from agent.erp.loi_v2 import LoiPhanLoaiERP
from agent.erp.thuong_mai_v2 import TapPhuongThucErpNextV2

from agent.api.phu_thuoc import can_quyen

router = APIRouter(prefix="/api/erp", tags=["erp"])


@router.get("/san-pham")
async def danh_sach_san_pham(_nguoi: dict = Depends(can_quyen("kho.doc"))) -> dict:
    try:
        await nha_may.dong_bo_neu_can()
        data = await nha_may.cong().danh_muc()
    except (LoiERP, LoiPhanLoaiERP, cau_hinh_dong.LoiDocCauHinhCSDL) as exc:
        raise HTTPException(503, f"Chưa lấy được danh mục: {exc}") from exc
    return {"san_pham": data.get("san_pham", [])}


@router.get("/san-pham/{ma}")
async def mot_san_pham(
    ma: str, _nguoi: dict = Depends(can_quyen("kho.doc"))
) -> dict:
    try:
        await nha_may.dong_bo_neu_can()
        data = await nha_may.cong().danh_muc()
    except (LoiERP, LoiPhanLoaiERP, cau_hinh_dong.LoiDocCauHinhCSDL) as exc:
        raise HTTPException(503, f"Chưa lấy được danh mục: {exc}") from exc
    for sp in data.get("san_pham", []):
        if sp.get("ma") == ma:
            return sp
    raise HTTPException(404, f"Không có sản phẩm {ma}")


@router.get("/ton-kho/{ma}")
async def ton_kho(ma: str, _nguoi: dict = Depends(can_quyen("kho.doc"))) -> dict:
    # `bo_qua_cache=True`: ai gọi thẳng endpoint này là đang cần con số ngay
    # lúc này — thường để quyết định có bán hay không.
    try:
        await nha_may.dong_bo_neu_can()
        cong = nha_may.cong()
        if isinstance(cong.nguon, TapPhuongThucErpNextV2):
            song = await cong.ton_kho_song(ma)
            ban_duoc = 0 if song.get("hold_active") else max(0, int(float(song.get("available_for_sale") or 0)))
            return {
                "ma": ma,
                "ban_duoc": ban_duoc,
                "ma_kho": str(song.get("warehouse") or ""),
                "hold_active": bool(song.get("hold_active")),
                "stock_state": str(song.get("stock_state") or ""),
            }
    except HTTPException:
        raise
    except (LoiERP, LoiPhanLoaiERP, cau_hinh_dong.LoiDocCauHinhCSDL) as exc:
        status_http = getattr(exc, "http_status", 503)
        raise HTTPException(404 if status_http == 404 else 503, str(exc)) from exc
    t = await cong.ton_kho(ma, bo_qua_cache=True)
    if t is None:
        raise HTTPException(503, f"Chưa tra được tồn kho của {ma}")
    return {"ma": ma, "ban_duoc": t.ban_duoc, "ma_kho": t.ma_kho}


@router.get("/suc-khoe")
async def suc_khoe(_nguoi: dict = Depends(can_quyen("kho.doc"))) -> dict:
    try:
        await nha_may.dong_bo_neu_can()
    except cau_hinh_dong.LoiDocCauHinhCSDL as exc:
        return {"nguon": "erpnext", "song": False, "loi": str(exc)}
    cong = nha_may.cong()
    return {**cong.trang_thai(), "song": await cong.suc_khoe()}


@router.post("/kiem-ket-noi")
async def kiem_ket_noi_endpoint(
    _nguoi: dict = Depends(can_quyen("cau_hinh.doc")),
) -> dict:
    """Chạy toàn bộ phép kiểm kết nối và trả báo cáo cho dashboard.

    VÌ SAO POST DÙ NÓ CHỈ ĐỌC
    -------------------------
    Nó GỌI THẬT ra ERP — sáu lượt gọi. Để là GET thì trình duyệt, trình quét
    liên kết, bộ nhớ đệm và nút "mở lại tab" đều có thể tự kích hoạt, và
    hạn mức gọi ERP của cửa hàng bị đốt vì những thứ không ai bấm.

    POST ở đây KHÔNG có nghĩa là ghi. Toàn bộ phép kiểm nằm ở
    `agent/erp/kiem_ket_noi.py`, và có test quét mã nguồn canh rằng nó không
    chứa lời gọi ghi nào.

    LUÔN 200
    --------
    Kể cả khi ERP chết. Người vận hành cần một BÁO CÁO nói mình thiếu chỗ
    nào, không phải một trang lỗi 500 không nói gì cả.
    """
    from agent.erp import kiem_ket_noi

    return await kiem_ket_noi.kiem_tat_ca()
