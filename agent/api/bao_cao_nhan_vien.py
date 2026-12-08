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
from agent.core.nen_tang import sql_khong_phai_hoi_thoai_phong_thu, sql_nen_tang_tin_cay

from .phu_thuoc import _xem_tat_ca_kenh, can_quyen

router = APIRouter(prefix="/api/bao-cao", tags=["bao-cao"])

MUI_GIO = "Asia/Ho_Chi_Minh"
TOI_DA_NGAY = 366

_SQL_NEN_TANG_HP = sql_nen_tang_tin_cay("c.nen_tang", "tk_hp.channel", "c.channel")

# Phạm vi hội thoại dùng chung cho `/api/phan-tich`, `/api/bao-cao/nhan-vien`
# và `/api/bao-cao/nhan-vien.xlsx`. Tham số:
#   $1 tu, $2 den, $3 xem mọi kênh, $4 người hỏi,
#   $5 account_id, $6 kenh (nền tảng), $7 nhan_vien, $8 ho_so.
# Hội thoại chưa gắn tài khoản kênh (`account_id IS NULL`) chỉ hiển thị cho
# tài khoản có `hoi_thoai.xem_tat_ca` ($3 = true).
HP_BAO_CAO = f"""
    SELECT c.id FROM conversations c
    LEFT JOIN channel_accounts tk_hp ON tk_hp.id = c.account_id, khoang k
    WHERE c.channel <> 'phong_thu'
      AND {sql_khong_phai_hoi_thoai_phong_thu("c")}
      AND c.created_at < k.den
      AND ($3::bool OR EXISTS (SELECT 1 FROM account_memberships am
                               WHERE am.account_id = c.account_id AND am.user_id = $4))
      AND ($5::uuid IS NULL OR c.account_id = $5)
      AND ($6::text IS NULL OR {_SQL_NEN_TANG_HP} = $6)
      AND ($7::uuid IS NULL
           OR EXISTS (SELECT 1 FROM conversation_assignments ca
                      WHERE ca.conversation_id = c.id AND ca.assigned_user_id = $7
                        AND ca.started_at < k.den
                        AND (ca.ended_at IS NULL OR ca.ended_at >= k.tu))
           OR EXISTS (SELECT 1 FROM messages ms
                      WHERE ms.conversation_id = c.id AND ms.gui_boi = $7
                        AND ms.created_at >= k.tu AND ms.created_at < k.den))
      AND ($8::text IS NULL
           OR EXISTS (SELECT 1 FROM messages ma
                      WHERE ma.conversation_id = c.id AND ma.role = 'agent'
                        AND ma.ho_so_da_ghi
                        AND ma.created_at >= k.tu AND ma.created_at < k.den
                        AND CASE WHEN $8 = 'mac_dinh' THEN ma.agent_ho_so_id IS NULL
                                 ELSE ma.agent_ho_so_id::text = $8 END))
"""

_SQL_MAU = f"""
WITH khoang AS (
    SELECT ($1::date)::timestamp AT TIME ZONE '{MUI_GIO}' AS tu,
           ($2::date + 1)::timestamp AT TIME ZONE '{MUI_GIO}' AS den
),
/*PHAM_VI*/
giao AS (
    SELECT ca.assigned_user_id AS uid, ca.conversation_id, ca.started_at, ca.ended_at
    FROM conversation_assignments ca, khoang
    WHERE ca.assigned_user_id IS NOT NULL
      AND ca.started_at >= khoang.tu AND ca.started_at < khoang.den
      /*LOC_GIAO*/
),
phan_hoi AS (
    SELECT g.uid,
           extract(epoch FROM (
               SELECT min(m.created_at) FROM messages m
               WHERE m.conversation_id = g.conversation_id
                 AND m.gui_boi = g.uid AND m.created_at >= g.started_at
           ) - g.started_at) AS giay
    FROM giao g
),
tin AS (
    SELECT m.gui_boi AS uid, count(*) AS so
    FROM messages m, khoang
    WHERE m.gui_boi IS NOT NULL
      AND m.created_at >= khoang.tu AND m.created_at < khoang.den
      /*LOC_TIN*/
    GROUP BY 1
),
don AS (
    SELECT g.uid, count(DISTINCT o.id) AS so
    FROM giao g JOIN orders o
      ON o.conversation_id = g.conversation_id
     AND o.created_at >= g.started_at AND o.trang_thai <> 'da_huy'
    , khoang
    WHERE o.created_at < khoang.den
    GROUP BY 1
),
diem AS (
    SELECT c.nguoi_xu_ly AS uid, avg(c.diem) AS tb, count(*) AS so
    FROM csat c, khoang
    WHERE c.diem IS NOT NULL
      AND c.tra_loi_luc >= khoang.tu AND c.tra_loi_luc < khoang.den
      /*LOC_DIEM*/
    GROUP BY 1
),
-- Trễ SLA tính cho người ĐANG CẦM hội thoại lúc vi phạm xảy ra, trong
-- khoảng ngày của báo cáo. Bản trước nối mọi vi phạm của hội thoại với mọi
-- lượt giao: vi phạm xảy ra trước khi người ấy nhận bị tính cho họ, và hội
-- thoại giao ba lần thì một vi phạm thành ba (rà soát 20.11.2026).
tre AS (
    SELECT g.uid, count(DISTINCT s.id) AS so
    FROM giao g JOIN sla_events s
      ON s.conversation_id = g.conversation_id
     AND s.kind IN ('first_response_breached', 'resolution_breached')
     AND s.created_at >= g.started_at
     AND (g.ended_at IS NULL OR s.created_at < g.ended_at)
    , khoang
    WHERE s.created_at >= khoang.tu AND s.created_at < khoang.den
    GROUP BY 1
),
tong AS (
    SELECT n.id, n.ho_ten, n.ten_dang_nhap,
           (SELECT count(DISTINCT conversation_id) FROM giao WHERE uid = n.id) AS hoi_thoai,
           coalesce(tin.so, 0) AS tin_gui,
           (SELECT percentile_cont(0.5) WITHIN GROUP (ORDER BY giay)
              FROM phan_hoi WHERE uid = n.id AND giay IS NOT NULL) AS phan_hoi_trung_vi,
           (SELECT percentile_cont(0.9) WITHIN GROUP (ORDER BY giay)
              FROM phan_hoi WHERE uid = n.id AND giay IS NOT NULL) AS phan_hoi_p90,
           (SELECT count(*) FROM phan_hoi WHERE uid = n.id AND giay IS NULL) AS chua_phan_hoi,
           coalesce(don.so, 0) AS don,
           coalesce(tre.so, 0) AS tre_sla,
           diem.tb AS csat_tb, coalesce(diem.so, 0) AS csat_so
    FROM nguoi_dung n
    LEFT JOIN tin ON tin.uid = n.id
    LEFT JOIN don ON don.uid = n.id
    LEFT JOIN tre ON tre.uid = n.id
    LEFT JOIN diem ON diem.uid = n.id
)
SELECT * FROM tong
-- Người bị khoá vẫn hiện nếu CÓ số liệu trong khoảng: nghỉ việc giữa tháng
-- không xoá được công của nửa tháng đầu.
WHERE (hoi_thoai > 0 OR tin_gui > 0
   OR id IN (SELECT id FROM nguoi_dung WHERE NOT khoa))
   /*LOC_NGUOI*/
ORDER BY tin_gui DESC, hoi_thoai DESC, ho_ten
"""


def sql_hieu_suat(pham_vi: str = "", loc_nguoi: str = "") -> str:
    """
    Câu báo cáo, tuỳ chọn thu hẹp theo một tập hội thoại.

    `pham_vi`: thân một CTE trả cột `id` — những hội thoại được tính (màn
    Phân tích lọc theo kênh, phạm vi tầm nhìn, hồ sơ AI). `loc_nguoi`: một
    vế `AND ...` trên cột `id` của nhân viên. Bỏ trống cả hai = đúng báo cáo
    gốc. MỘT câu cho hai màn: hai bản chép là hai định nghĩa "trễ SLA" sẽ
    lệch nhau ở lần sửa sau — đúng chuyện vừa xảy ra với vế trễ.

    Vế `tre` không cần lọc riêng: nó nối qua `giao`, đã lọc.
    """
    sql = _SQL_MAU
    if pham_vi:
        loc = "AND {cot} IN (SELECT id FROM pham_vi)"
        sql = (sql.replace("/*PHAM_VI*/", f"pham_vi AS ({pham_vi}),")
               .replace("/*LOC_GIAO*/", loc.format(cot="ca.conversation_id"))
               .replace("/*LOC_TIN*/", loc.format(cot="m.conversation_id"))
               .replace("/*LOC_DIEM*/", loc.format(cot="c.conversation_id")))
    return sql.replace("/*LOC_NGUOI*/", loc_nguoi)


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
    from agent.core.lich_lam_viec import gio_vn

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


def _so(x) -> float | None:
    return None if x is None else round(float(x), 1)


def dong_hieu_suat(rows) -> list[dict[str, Any]]:
    return [{
        "id": str(r["id"]), "ho_ten": r["ho_ten"] or r["ten_dang_nhap"],
        "ten_dang_nhap": r["ten_dang_nhap"], "hoi_thoai": r["hoi_thoai"],
        "tin_gui": r["tin_gui"], "phan_hoi_trung_vi_giay": _so(r["phan_hoi_trung_vi"]),
        "phan_hoi_p90_giay": _so(r["phan_hoi_p90"]), "chua_phan_hoi": r["chua_phan_hoi"],
        "don": r["don"], "tre_sla": r["tre_sla"],
        "csat_tb": None if r["csat_tb"] is None else round(float(r["csat_tb"]), 2),
        "csat_so": r["csat_so"],
    } for r in rows]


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
