"""
Số liệu màn Kho: tồn từng mã ghép với danh mục.
"""
from __future__ import annotations

from typing import Any

from agent import db
from agent.commerce import kho


async def so_lieu_kho() -> dict:
    """Tồn kho từng mã, kèm tên, giá và ảnh từ danh mục."""
    from agent.ai_agent.tools import _anh_san_pham, _catalog

    # Hàng ngừng bán vẫn có thể còn trong kho: không đọc tên của nó thì màn Kho
    # hiện "(không có trong danh mục)" cho một món cửa hàng biết rõ.
    _dm = await _catalog()
    danh_muc = {p["ma"]: p for p in [*_dm.get("ngung_ban", []), *_dm.get("san_pham", [])]}
    ton = await db.fetch("SELECT ma, so_luong, cap_nhat_luc FROM ton_kho ORDER BY ma")

    # Giá của mã KHÔNG nằm trong danh mục thì hỏi ERP.
    #
    # `san_pham` cố ý chỉ chứa hàng ĐANG BÁN — đó là thứ agent được phép
    # tư vấn, và nhồi hàng ngừng bán vào đó là agent bắt đầu chào bán chúng.
    # Nhưng màn Kho trả lời một câu hỏi KHÁC: "trong kho còn gì, đáng bao
    # nhiêu". Đo được 14.09.2026: 22 trong 35 dòng tồn kho là hàng thật đã
    # ngừng bán, còn 1.088 đơn vị, có giá đầy đủ ở ERPNext — và ô "Giá trị
    # tồn" bỏ sót toàn bộ, riêng một mã đã 28 triệu.
    #
    # Hỏi SONG SONG và chỉ hỏi mã còn thiếu: mỗi lời gọi là một vòng mạng,
    # và cổng đã có cache giá TTL dài nên lần sau gần như miễn phí.
    thieu_gia = [x["ma"] for x in ton if x["ma"] not in danh_muc]
    gia_erp: dict[str, int | None] = {}
    if thieu_gia:
        import asyncio as _asyncio

        from agent import cau_hinh_dong as _cd
        from agent.erp import nha_may as _nha_may

        _co_erp = True
        try:
            await _nha_may.dong_bo_neu_can()
        except _cd.LoiDocCauHinhCSDL:
            _co_erp = False
        if _co_erp:
            _cong = _nha_may.cong()

            async def _hoi_gia(ma: str):
                try:
                    g = await _cong.gia(ma)
                except Exception:  # noqa: BLE001 — ERP sập không được làm mất bảng
                    return ma, None
                return ma, (g.gia_ban if g and g.gia_ban else None)

            for ma, g in await _asyncio.gather(*(_hoi_gia(m) for m in thieu_gia)):
                gia_erp[ma] = g

    ra: list[dict[str, Any]] = []
    for t in ton:
        sp = danh_muc.get(t["ma"], {})
        # None = CHƯA TRA ĐƯỢC, khác hẳn 0. Gộp hai thứ là nói dối một cách
        # tự tin: cộng thêm 0 vào "giá trị tồn" trông y hệt như món ấy không
        # đáng gì, trong khi sự thật là chưa biết.
        gia = sp.get("gia") if t["ma"] in danh_muc else gia_erp.get(t["ma"])
        ra.append({
            "ma": t["ma"],
            "ten": sp.get("ten", "(không có trong danh mục)"),
            "loai": sp.get("loai", ""),
            "gia": gia,
            "so_luong": int(t["so_luong"]),
            "sap_het": int(t["so_luong"]) <= kho.NGUONG_SAP_HET,
            "cap_nhat_luc": t["cap_nhat_luc"].isoformat(),
            # Người trực cần thấy ẢNH để đối chiếu khi khách mô tả sản phẩm
            # bằng lời — "cái chai xanh xanh ấy" — thay vì mở thư mục ra tìm.
            "co_anh": _anh_san_pham(t["ma"]) is not None,
            "dung_tich": sp.get("dung_tich", ""),
            "da_phu_hop": sp.get("da_phu_hop", []),
            "van_de_ho_tro": sp.get("van_de_ho_tro", []),
        })
    het = [x for x in ra if x["so_luong"] == 0]
    sap = [x for x in ra if 0 < x["so_luong"] <= kho.NGUONG_SAP_HET]
    return {
        "san_pham": ra,
        "tong_ma": len(ra),
        "het_hang": len(het),
        "sap_het": len(sap),
        "nguong_sap_het": kho.NGUONG_SAP_HET,
        "gia_tri_ton": sum(x["so_luong"] * (x["gia"] or 0) for x in ra),
        # Đếm ra chứ không giấu: không có con số này thì người đọc tưởng
        # tổng đã đủ, trong khi vài mã còn chưa tra được giá.
        "so_ma_chua_biet_gia": sum(1 for x in ra if x["gia"] is None),
    }
