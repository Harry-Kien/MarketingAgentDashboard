"""
Báo cáo hiệu suất theo nhân viên + xuất Excel.

MỖI CON SỐ ĐO GÌ — VÀ VÌ SAO ĐO ĐÚNG THẾ
-----------------------------------------
- **Hội thoại được giao**: số hội thoại có lượt giao (`conversation_
  assignments`) cho người này bắt đầu trong khoảng ngày.
- **Tin đã gửi**: tin `messages.gui_boi = người này` (0030). Tin do agent
  soạn rồi người bấm duyệt KHÔNG tính — đó là việc duyệt, không phải việc
  viết, và gộp vào là thưởng cho người chỉ bấm nút.
- **Phản hồi đầu (trung vị, p90)**: từ lúc ĐƯỢC GIAO tới tin đầu tiên
  CHÍNH NGƯỜI ẤY gửi trong hội thoại đó. Không dùng
  `conversations.first_responded_at`: cột ấy tính cả tin agent, nên nhân
  viên nhận hội thoại agent đã trả lời sẽ có "phản hồi 0 giây" không công.
  Trung vị + p90 chứ không trung bình: một ca để quên qua đêm kéo trung bình
  lên vài tiếng và che mất cả ngày làm nhanh.
- **Chưa phản hồi**: lượt giao mà người ấy chưa gửi tin nào sau đó — con số
  quản lý cần nhìn đầu tiên.
- **Đơn từ hội thoại được giao**: đơn (trừ đã huỷ) tạo SAU lúc giao, trong
  hội thoại được giao. Là chỉ báo "chốt đơn", không phải quy công tuyệt đối:
  agent có thể đã tư vấn trước đó.
- **Trễ SLA**: sự kiện `*_breached` trên hội thoại được giao.
- **CSAT**: điểm 1–5 khách chấm sau khi giải quyết, quy cho người phụ trách
  LÚC giải quyết (ghi cứng ở `csat.nguoi_xu_ly`). Kèm số phản hồi: trung
  bình của 2 phiếu không nói được gì.

Ngày tính theo giờ Việt Nam: "hôm nay" của chủ shop là 0h–24h giờ VN, không
phải giờ UTC (lệch 7 tiếng, cắt đôi ca tối).
"""
from __future__ import annotations

import io
import uuid
from datetime import date, timedelta
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import StreamingResponse

from agent import db

from agent.api.phu_thuoc import _xem_tat_ca_kenh, can_quyen
from agent.operations.bao_cao_nhan_vien import (  # noqa: F401 -- tên cũ, nơi gọi và test vẫn dùng
    HP_BAO_CAO,
    MUI_GIO,
    _so,
    dong_hieu_suat,
    sql_hieu_suat,
)

router = APIRouter(prefix="/api/bao-cao", tags=["bao-cao"])

TOI_DA_NGAY = 366

_SQL_PHAM_VI = sql_hieu_suat(pham_vi=HP_BAO_CAO, loc_nguoi="AND ($7::uuid IS NULL OR id = $7)")


def kiem_ho_so(ho_so: str | None) -> str | None:
    if not ho_so:
        return None
    if ho_so == "mac_dinh":
        return ho_so
    try:
        return str(uuid.UUID(ho_so))
    except ValueError as exc:
        raise HTTPException(422, "Hồ sơ AI không hợp lệ.") from exc


def _hom_nay_vn() -> date:
    from agent.operations.lich_lam_viec import gio_vn

    # UTC+7 cố định, không zoneinfo: Windows không có dữ liệu múi giờ IANA.
    return gio_vn().date()


def _khoang(tu: date | None, den: date | None) -> tuple[date, date]:
    den = den or _hom_nay_vn()
    tu = tu or den - timedelta(days=6)
    if tu > den:
        raise HTTPException(422, "Ngày bắt đầu phải trước ngày kết thúc.")
    if (den - tu).days > TOI_DA_NGAY:
        raise HTTPException(422, f"Khoảng tối đa {TOI_DA_NGAY} ngày.")
    return tu, den


async def _lay(
    tu: date, den: date, *, xem_het: bool, nguoi_id: uuid.UUID,
    account_id: uuid.UUID | None = None, kenh: str | None = None,
    nhan_vien: uuid.UUID | None = None, ho_so: str | None = None,
) -> list[dict[str, Any]]:
    ts = (tu, den, xem_het, nguoi_id, account_id, kenh or None, nhan_vien, ho_so)
    return dong_hieu_suat(await db.fetch(_SQL_PHAM_VI, *ts))


@router.get("/nhan-vien")
async def bao_cao_nhan_vien(
    tu: date | None = Query(None), den: date | None = Query(None),
    account_id: uuid.UUID | None = Query(None),
    kenh: str | None = Query(None, max_length=40),
    nhan_vien: uuid.UUID | None = Query(None),
    ho_so: str | None = Query(None, max_length=40),
    nguoi: dict = Depends(can_quyen("bao_cao.doc")),
) -> dict[str, Any]:
    tu, den = _khoang(tu, den)
    hs = kiem_ho_so(ho_so)
    ds = await _lay(tu, den, xem_het=_xem_tat_ca_kenh(nguoi),
                    nguoi_id=uuid.UUID(str(nguoi["id"])), account_id=account_id,
                    kenh=kenh, nhan_vien=nhan_vien, ho_so=hs)
    return {
        "tu": tu.isoformat(), "den": den.isoformat(),
        "bo_loc": {"account_id": str(account_id) if account_id else None, "kenh": kenh or None,
                   "nhan_vien": str(nhan_vien) if nhan_vien else None, "ho_so": hs},
        "nhan_vien": ds,
    }


COT = [("Nhân viên", "ho_ten"), ("Tên đăng nhập", "ten_dang_nhap"),
       ("Hội thoại được giao", "hoi_thoai"), ("Tin đã gửi", "tin_gui"),
       ("Phản hồi đầu — trung vị (giây)", "phan_hoi_trung_vi_giay"),
       ("Phản hồi đầu — p90 (giây)", "phan_hoi_p90_giay"),
       ("Chưa phản hồi", "chua_phan_hoi"), ("Đơn từ hội thoại được giao", "don"),
       ("Trễ SLA", "tre_sla"), ("CSAT trung bình (1–5)", "csat_tb"),
       ("Số phản hồi CSAT", "csat_so")]


@router.get("/nhan-vien.xlsx")
async def xuat_excel(
    tu: date | None = Query(None), den: date | None = Query(None),
    account_id: uuid.UUID | None = Query(None),
    kenh: str | None = Query(None, max_length=40),
    nhan_vien: uuid.UUID | None = Query(None),
    ho_so: str | None = Query(None, max_length=40),
    nguoi: dict = Depends(can_quyen("bao_cao.doc")),
) -> StreamingResponse:
    from openpyxl import Workbook
    from openpyxl.styles import Font

    tu, den = _khoang(tu, den)
    hs = kiem_ho_so(ho_so)
    dong = await _lay(tu, den, xem_het=_xem_tat_ca_kenh(nguoi),
                      nguoi_id=uuid.UUID(str(nguoi["id"])), account_id=account_id,
                      kenh=kenh, nhan_vien=nhan_vien, ho_so=hs)
    wb = Workbook()
    ws = wb.active
    ws.title = "Hiệu suất nhân viên"
    ws.append([f"Hiệu suất nhân viên {tu.isoformat()} → {den.isoformat()} (giờ Việt Nam)"])
    ws["A1"].font = Font(bold=True)
    ghi_chu = "Đơn từ hội thoại được giao: đơn không hủy tạo sau thời điểm giao hội thoại trong kỳ (không quy công thành doanh số cá nhân)."
    ws.append([ghi_chu])
    ws.append([t for t, _ in COT])
    for o in ws[3]:
        o.font = Font(bold=True)
    for d in dong:
        ws.append([d[k] for _, k in COT])
    for i, (t, _) in enumerate(COT, start=1):
        ws.column_dimensions[ws.cell(row=3, column=i).column_letter].width = max(14, len(t) + 2)
    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    await db.log_event("bao_cao.xuat_excel", actor=nguoi.get("ten_dang_nhap") or "?",
                       loai="nhan_vien", tu=tu.isoformat(), den=den.isoformat())
    ten = f"hieu-suat-nhan-vien_{tu.isoformat()}_{den.isoformat()}.xlsx"
    return StreamingResponse(
        buf, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{ten}"'})
