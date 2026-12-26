"""
API tổng quan hệ thống: sức khoẻ, số liệu tổng, chi phí, khách theo kênh, công tắc runtime, nhật ký.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from typing import Literal

from fastapi import (APIRouter, Depends, Response)
from pydantic import BaseModel, Field

from agent import db, runtime
from agent.channels import registry as channels
from agent.audit import nhat_ky_kiem_toan
from agent.core.nen_tang import (
    sql_khong_phai_hoi_thoai_phong_thu,
)

from agent.api.phu_thuoc import _xem_tat_ca_kenh, can_quyen
from agent.operations.tong_quan import (
    _public_base_url_hien_hanh,
    khach_theo_kenh,
    so_lieu_tong_quan,
)

router = APIRouter(prefix="/api")


# ---------------------------------------------------------------
#  Tổng quan ca trực
# ---------------------------------------------------------------

@router.get("/he-thong")
async def he_thong() -> dict:
    """
    Mọi hệ thống con nhìn từ MỘT chỗ: cái nào sống, mở ở đâu.

    Đây là cổng vào duy nhất để nhớ, không phải tiến trình duy nhất để chạy
    — xem `agent/he_thong.py` để biết vì sao không gộp làm một.
    """
    from agent import he_thong as ht

    return await ht.kiem_tat_ca()


@router.get("/suc-khoe")
async def suc_khoe() -> dict:
    """
    Tự chẩn đoán: mọi mảnh của hệ thống có ĐANG PHỤC VỤ ĐƯỢC không.

    Khác `/healthz` ở chỗ nó gọi thật từng thứ thay vì chỉ xác nhận tiến
    trình còn sống. Tiến trình sống mà hết hạn mức model thì khách vẫn không
    được trả lời — và khoảng thời gian giữa lúc hỏng và lúc có người phát
    hiện chính là khoảng thời gian mất khách.

    Mất vài giây vì có gọi model thật. Đừng đặt vào vòng làm mới tự động.
    """
    from agent import suc_khoe as sk

    return await sk.tong_kiem()


@router.get("/overview")
async def overview(_quyen: dict = Depends(can_quyen("hoi_thoai.doc"))) -> dict:
    since = datetime.now(timezone.utc) - timedelta(hours=24)

    # PHẠM VI KÊNH — cùng mệnh đề với `GET /conversations` (hoi_thoai_cu.py)
    # và `inbox.py`. Trước đây overview không lọc: nhân viên chỉ được giao
    # kênh A vẫn thấy số chờ của mọi kênh, và băng ca trực (tooltip) hiện
    # TÊN KHÁCH kênh B — đúng thứ màn inbox đã giấu. Một lớp lọc chỉ chặn ở
    # danh sách mà rò ở ô tổng quan là lớp sơn.
    #
    # Hai tham số: xem mọi kênh, người hỏi. Dùng chung cho đếm hội thoại, đếm
    # tin agent và băng ca trực.
    xem_het = _xem_tat_ca_kenh(_quyen)
    nguoi_id = uuid.UUID(str(_quyen["id"]))
    return await so_lieu_tong_quan(since, xem_het, nguoi_id, _quyen)


# ---------------------------------------------------------------
#  Vận hành
# ---------------------------------------------------------------

class RuntimeBody(BaseModel):
    # Miền giá trị khớp `_MO_TA_CAU_HINH` (cau_hinh_api.py) — có test canh hai
    # nơi không lệch nhau. Thanh trượt trên dashboard chỉ chặn ở TRÌNH DUYỆT;
    # không chặn ở đây thì một lời gọi thẳng đặt được ngưỡng 1,5 (chuyển người
    # tất cả) hay `mode` lạ (không nhánh nào nhận), và nhật ký vẫn ghi "đã đổi".
    enabled: bool | None = None
    mode: Literal["assist", "auto"] | None = None
    confidence_floor: float | None = Field(
        None, ge=0.0, le=1.0, allow_inf_nan=False)
    max_cost_per_conversation: float | None = Field(
        None, ge=0.01, le=5.0, allow_inf_nan=False)
    tran_chi_phi_ngay_usd: float | None = Field(
        None, ge=0.0, le=500.0, allow_inf_nan=False)
    phong_thu_tran_ngay_usd: float | None = Field(
        None, ge=0.0, le=50.0, allow_inf_nan=False)


@router.post("/runtime")
async def set_runtime(body: RuntimeBody, nguoi: dict = Depends(can_quyen("agent.dieu_khien"))) -> dict:
    ten = str(nguoi.get("ten_dang_nhap") or nguoi.get("id") or "")
    state = await runtime.luu(body.model_dump(exclude_none=True), boi=ten)
    await db.log_event("runtime.update", actor=ten or "system",
                       boi=ten, **{k: str(v) for k, v in state.items()})
    return state


@router.get("/events", deprecated=True)
async def recent_events(
    response: Response,
    limit: int = 50,
    nguoi: dict = Depends(can_quyen("nhat_ky.doc")),
) -> list[dict]:
    """API cũ (deprecated): giữ tương thích cho script/test ngoài; ưu tiên dùng `GET /api/nhat-ky`."""
    response.headers["Deprecation"] = "true"
    response.headers["Link"] = '</api/nhat-ky>; rel="successor-version"'
    lim = max(1, min(int(limit), nhat_ky_kiem_toan.TOI_DA_TRANG))
    kq = await nhat_ky_kiem_toan.tim(nguoi=nguoi, theo_pham_vi=True, limit=lim)
    return [
        {
            "kind": b["kind"],
            "actor": (b["tac_nhan"].get("ten") or b["tac_nhan"].get("loai") or "he_thong"),
            "ref_id": b["ref_id"],
            "detail": b["chi_tiet"],
            "at": b["luc"],
        }
        for b in kq["items"]
    ]


@router.get("/channels")
async def list_channels(_quyen: dict = Depends(can_quyen("kenh.doc"))) -> dict:
    """
    Kênh nào đang nối vào hệ thống, và đi bằng cơ chế gì.
    """
    goc = await _public_base_url_hien_hanh()
    bat = set(channels.dang_bat())
    return {"channels": [
        {
            "ten": ten,
            "dang_bat": ten in bat,
            "co_che": "webhook",
            "webhook_url": f"{goc}/webhook/{ten}",
        }
        for ten in channels.tat_ca()
    ]}


# ---------------------------------------------------------------
#  Chi phí và hiệu năng
#
#  Thay cho Langfuse. Mọi số ở đây đã nằm sẵn trong bảng `messages` từ
#  ngày đầu — model, token vào/ra, token đọc từ cache, chi phí, độ trễ.
#  Dựng lên từ dữ liệu của chính mình thì không phải cài thêm hệ thống,
#  không phải tạo tài khoản, và không có gì chạy nền mà không dùng.
# ---------------------------------------------------------------

@router.get("/cost")
async def cost_report(ngay: int = 7, _quyen: dict = Depends(can_quyen("bao_cao.doc"))) -> dict:
    """Chi phí theo ngày, theo model, và các hội thoại tốn nhất (theo phạm vi quyền & giờ VN)."""
    from agent.operations.lich_lam_viec import VN

    so_ngay = max(1, min(int(ngay), 366))
    vn_tz = VN  # UTC+7 cố định — xem gio_lam_viec.py, mục MÚI GIỜ
    hom_nay = datetime.now(vn_tz).date()
    tu_ngay = hom_nay - timedelta(days=so_ngay - 1)
    xem_het = _xem_tat_ca_kenh(_quyen)
    nguoi_id = uuid.UUID(str(_quyen["id"]))
    pham_vi_sql = (
        f"c.channel <> 'phong_thu' AND {sql_khong_phai_hoi_thoai_phong_thu('c')} "
        "AND ($3::bool OR EXISTS (SELECT 1 FROM account_memberships am "
        "                         WHERE am.account_id = c.account_id AND am.user_id = $4))"
    )
    khoang_sql = (
        "WITH khoang AS ("
        "  SELECT ($1::date)::timestamp AT TIME ZONE 'Asia/Ho_Chi_Minh' AS tu,"
        "         ($2::date + 1)::timestamp AT TIME ZONE 'Asia/Ho_Chi_Minh' AS den"
        ") "
    )

    theo_ngay = await db.fetch(
        khoang_sql + f"""
        SELECT (m.created_at AT TIME ZONE 'Asia/Ho_Chi_Minh')::date AS ngay,
               count(*)                                             AS so_tin,
               coalesce(sum(m.cost_usd), 0)                         AS chi_phi,
               coalesce(sum(m.tokens_in), 0)                        AS token_vao,
               coalesce(sum(m.tokens_out), 0)                       AS token_ra,
               coalesce(sum(m.cache_read), 0)                       AS token_cache
        FROM messages m
        JOIN conversations c ON c.id = m.conversation_id, khoang k
        WHERE m.role = 'agent'
          AND m.created_at >= k.tu AND m.created_at < k.den
          AND {pham_vi_sql}
        GROUP BY 1 ORDER BY 1
        """,
        tu_ngay, hom_nay, xem_het, nguoi_id,
    )
    theo_model = await db.fetch(
        khoang_sql + f"""
        SELECT coalesce(nullif(m.model, ''), '(không ghi)') AS model,
               count(*)                                     AS so_tin,
               coalesce(sum(m.cost_usd), 0)                 AS chi_phi,
               coalesce(avg(m.latency_ms), 0)               AS tre_tb
        FROM messages m
        JOIN conversations c ON c.id = m.conversation_id, khoang k
        WHERE m.role = 'agent'
          AND m.created_at >= k.tu AND m.created_at < k.den
          AND {pham_vi_sql}
        GROUP BY 1 ORDER BY chi_phi DESC
        """,
        tu_ngay, hom_nay, xem_het, nguoi_id,
    )
    dat_nhat = await db.fetch(
        khoang_sql + f"""
        SELECT c.id, c.customer_name, coalesce(c.nen_tang, c.channel) AS channel,
               count(m.id) AS msg_count,
               coalesce(sum(m.cost_usd), 0) AS chi_phi
        FROM messages m
        JOIN conversations c ON c.id = m.conversation_id, khoang k
        WHERE m.role = 'agent'
          AND m.created_at >= k.tu AND m.created_at < k.den
          AND {pham_vi_sql}
        GROUP BY c.id, c.customer_name, coalesce(c.nen_tang, c.channel)
        ORDER BY chi_phi DESC, msg_count DESC LIMIT 5
        """,
        tu_ngay, hom_nay, xem_het, nguoi_id,
    )

    def _so(rows, *cot):
        for r in rows:
            for k in cot:
                r[k] = float(r[k] or 0)
        return rows

    _so(theo_ngay, "chi_phi")
    _so(theo_model, "chi_phi", "tre_tb")
    _so(dat_nhat, "chi_phi")
    for r in theo_ngay:
        r["ngay"] = r["ngay"].isoformat()
        for k in ("so_tin", "token_vao", "token_ra", "token_cache"):
            r[k] = int(r[k] or 0)
    for r in dat_nhat:
        r["id"] = str(r["id"])
        r["msg_count"] = int(r["msg_count"] or 0)

    tong = sum(r["chi_phi"] for r in theo_ngay)
    t_vao = sum(r["token_vao"] for r in theo_ngay)
    t_cache = sum(r["token_cache"] for r in theo_ngay)
    so_tin = sum(r["so_tin"] for r in theo_ngay)

    return {
        "ngay": so_ngay,
        "tu": tu_ngay.isoformat(),
        "den": hom_nay.isoformat(),
        "theo_ngay": theo_ngay,
        "theo_model": theo_model,
        "hoi_thoai_dat_nhat": dat_nhat,
        "tong": {
            "chi_phi_usd": round(tong, 6),
            "chi_phi_vnd": round(tong * 25000),
            "so_tin": so_tin,
            "trung_binh_moi_tin": round(tong / so_tin, 6) if so_tin else None,
            "token_vao": t_vao,
            "token_ra": sum(r["token_ra"] for r in theo_ngay),
            # Trong llm.py, `tokens_in` chỉ đếm phần chưa cache; mẫu số đúng là `t_vao + t_cache`.
            "ty_le_cache": (
                round(t_cache / (t_vao + t_cache) * 100, 1)
                if (t_vao + t_cache) else None
            ),
        },
    }


@router.get("/analytics/khach")
async def analytics_khach(ngay: int = 30, _quyen: dict = Depends(can_quyen("bao_cao.doc"))) -> dict:
    """
    Khách đến từ đâu, và mỗi kênh chạy tốt tới mức nào.
    """
    tu = datetime.now(timezone.utc) - timedelta(days=max(1, min(ngay, 365)))
    xem_het = _xem_tat_ca_kenh(_quyen)
    nguoi_id = uuid.UUID(str(_quyen["id"]))
    return await khach_theo_kenh(tu, xem_het, nguoi_id, ngay)
