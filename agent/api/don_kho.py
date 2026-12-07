"""
API đơn hàng, tồn kho, danh mục và ảnh sản phẩm.
"""
from __future__ import annotations

import json
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Literal

from fastapi import (APIRouter, Depends, Header, HTTPException, Query, Response)
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field, StrictInt

from agent import db
from agent.core import cong_viec as cong_viec_core, kho
from agent.core.xac_thuc import duoc_phep
from agent.core.nen_tang import (
    ADAPTER_CU,
    TEN_NEN_TANG,
    THU_TU_NEN_TANG,
    chuan_hoa_nen_tang,
    sql_khong_phai_don_phong_thu,
    sql_nen_tang_tin_cay,
)
from agent.erp.hop_dong import LoiERP

from .phu_thuoc import (
    _nguoi_id,
    bat_buoc_dang_nhap,
    can_quyen,
    chan_neu_khong_duoc_tra_loi,
)

router = APIRouter(prefix="/api")


@router.get("/san-pham/{ma}/anh")
async def anh_san_pham_file(ma: str, _nguoi: dict = Depends(bat_buoc_dang_nhap), _quyen: dict = Depends(can_quyen("kho.doc"))):
    """
    Ảnh sản phẩm cho màn hình Kho và cho ô chọn khi nhân viên gửi ảnh.

    ĐƯỜNG DẪN DO MÁY CHỦ DỰNG, KHÔNG DO CLIENT
    ------------------------------------------
    `_anh_san_pham` tra mã trong danh mục rồi trả đường dẫn tương ứng. Client
    chỉ gửi MÃ, không gửi đường dẫn — nên một mã dạng `../../.env` không đi
    tới đâu cả: nó đơn giản không có trong danh mục.

    Đòi đăng nhập: ảnh sản phẩm không phải bí mật, nhưng mọi thứ dưới `/api`
    đều sau cổng đăng nhập, và mở một ngoại lệ là mở một đường để dò.
    """
    from agent.core.tools import _anh_san_pham

    duong = _anh_san_pham(ma)
    if duong is None or not duong.exists():
        raise HTTPException(404, f"Không có ảnh cho mã {ma}")
    return FileResponse(str(duong), media_type="image/jpeg")


# ---------------------------------------------------------------
#  Đơn hàng
# ---------------------------------------------------------------

_SQL_FROM_DON = (
    "FROM orders o "
    "LEFT JOIN conversations cv_ord ON cv_ord.id = o.conversation_id "
    "LEFT JOIN channel_accounts cv_acc ON cv_acc.id = cv_ord.account_id "
    "LEFT JOIN shipping_waybill_requests r ON r.order_id = o.id "
)

_SQL_SELECT_DON_CO_BAN = (
    "SELECT o.*, "
    "cv_ord.nen_tang AS nen_tang, "
    "cv_ord.channel AS cv_channel, "
    "cv_acc.channel AS acc_channel, "
    "r.trang_thai AS van_don_trang_thai_yeucau, "
    "r.client_order_code AS van_don_client_order_code, "
    "r.ly_do_chan AS van_don_ly_do_chan, "
    "r.so_lan_doi_soat AS van_don_so_lan_doi_soat, "
    "r.loi_cuoi AS van_don_loi_cuoi "
    + _SQL_FROM_DON
)


@router.get("/orders")
async def list_orders(
    status: str | None = None,
    conversation_id: uuid.UUID | None = None,
    limit: int = 60,
    _quyen: dict = Depends(can_quyen("don.doc")),
) -> list[dict]:
    # LỌC THEO KÊNH, như hội thoại và khách. Đơn mang SĐT và địa chỉ giao
    # hàng; trước 16.11.2026 route này trả đơn của MỌI kênh cho ai có
    # `don.doc` — nhân viên chỉ được giao kênh A đọc được danh bạ khách kênh
    # B qua màn Đơn hàng, lách đúng bộ lọc kênh mà màn Khách hàng giữ.
    #
    # Đơn nối kênh qua hội thoại sinh ra nó. Đơn mồ côi (hội thoại đã xoá
    # theo thời hạn lưu) không thuộc kênh nào → chỉ người xem-tất-cả thấy.
    # $1 = xem mọi kênh, $2 = người hỏi.
    #
    # Kèm trạng thái yêu cầu tạo vận đơn (DEV-08, bảng
    # shipping_waybill_requests) để màn Đơn hiện đơn cần đối soát tay.
    xem_tat_ca = any(duoc_phep(_quyen, q)
                     for q in ("khach.xem_tat_ca", "hoi_thoai.xem_tat_ca"))
    sql = (_SQL_SELECT_DON_CO_BAN
           + f"WHERE {sql_khong_phai_don_phong_thu('o')} "
           "AND ($1 OR EXISTS (SELECT 1 FROM conversations cv "
           "  JOIN account_memberships am ON am.account_id = cv.account_id "
           "  WHERE cv.id = o.conversation_id AND am.user_id = $2))")
    args: list = [xem_tat_ca, uuid.UUID(str(_quyen["id"]))]
    if status and status != "all":
        args.append(status)
        sql += f" AND o.trang_thai = ${len(args)}"
    if conversation_id is not None:
        args.append(conversation_id)
        sql += f" AND o.conversation_id = ${len(args)}"
    sql += f" ORDER BY o.created_at DESC LIMIT {limit}"
    rows = await db.fetch(sql, *args)
    return [
        {
            "id": str(r["id"]),
            "ma_don": r["ma_don"],
            "khach_ten": r["khach_ten"],
            "khach_sdt": r["khach_sdt"],
            "khach_dia_chi": r["khach_dia_chi"],
            "items": r["items"],
            "tong_tien": int(r["tong_tien"]),
            "trang_thai": r["trang_thai"],
            "tao_boi": r.get("tao_boi") or "agent",
            "channel": r["channel"],
            "nen_tang": r.get("nen_tang"),
            "cv_channel": r.get("cv_channel"),
            "acc_channel": r.get("acc_channel"),
            "ghi_chu": r["ghi_chu"],
            "conversation_id": str(r["conversation_id"]) if r["conversation_id"] else None,
            "created_at": r["created_at"].isoformat(),
            # Màn Đơn hàng VẼ các trường dưới (cờ "Khách xin huỷ", lỗi đồng bộ
            # ERP, mã vận đơn) — nhưng trước 29.10.2026 API không trả chúng,
            # nên cờ xin huỷ KHÔNG BAOỜ hiện: hàng vẫn gói, khách từ chối
            # nhận, shop chịu phí hoàn, không lỗi nào. Có test canh mọi trường
            # màn hình đọc đều có mặt ở đây.
            **{k: _iso(r.get(k)) for k in _TRUONG_PHU_DON},
            "van_don_trang_thai_yeucau": r.get("van_don_trang_thai_yeucau")
            or ("confirmed" if str(r.get("ma_van_don") or "").strip() else "not_sent"),
            "van_don_client_order_code": r.get("van_don_client_order_code") or r["ma_don"],
            "van_don_ly_do_chan": r.get("van_don_ly_do_chan"),
            "van_don_so_lan_doi_soat": int(r.get("van_don_so_lan_doi_soat") or 0),
            "van_don_loi_cuoi": r.get("van_don_loi_cuoi"),
        }
        for r in rows
    ]


_TRUONG_PHU_DON = (
    "yeu_cau_huy_luc", "yeu_cau_huy_ly_do",
    "yeu_cau_doi_tra_luc", "yeu_cau_doi_tra_loai", "yeu_cau_doi_tra_ly_do",
    "erp_ma_don", "erp_loi", "erp_so_lan_thu",
    "ma_van_don", "don_vi_van_chuyen", "trang_thai_giao_hang",
    "van_don_da_lay_hang",
    # Tiền khách đã trả trước (VietQR). Màn hình hiện "Đã thu Xđ" — thiếu ở
    # đây là người đóng gói không biết đơn đã trả, và vận đơn thu hộ lần hai.
    "so_tien_da_thu", "da_thu_luc", "phi_van_chuyen",
    "erp_van_chuyen_trang_thai", "erp_van_chuyen_so_lan_thu",
    "erp_van_chuyen_thu_lai_luc", "erp_van_chuyen_loi",
    "erp_van_chuyen_dong_bo_luc",
)

_VN_TZ = timezone(timedelta(hours=7))

_SQL_CAN_XU_LY = (
    "(o.trang_thai IN ('cho_duyet', 'cho_dong_bo') "
    "OR (o.yeu_cau_huy_luc IS NOT NULL AND o.trang_thai NOT IN ('da_huy', 'da_giao')) "
    "OR (o.yeu_cau_doi_tra_luc IS NOT NULL AND o.trang_thai <> 'da_huy') "
    "OR r.trang_thai IN ('sending', 'unknown_timeout', 'reconciling', 'manual_required') "
    "OR o.trang_thai_giao_hang IN ('delivery_failed', 'returning') "
    "OR o.erp_van_chuyen_trang_thai IN ('retry', 'dead'))"
)


def _pham_vi_don(nguoi: dict) -> tuple[bool, uuid.UUID]:
    xem_tat_ca = any(
        duoc_phep(nguoi, q)
        for q in ("khach.xem_tat_ca", "hoi_thoai.xem_tat_ca")
    )
    return xem_tat_ca, uuid.UUID(str(nguoi["id"]))


async def _chan_don_b1_lean_tren_endpoint_legacy(oid: uuid.UUID, thao_tac: str) -> None:
    """Chặn endpoint legacy sửa sai đơn `b1_lean`, ghi `ton_kho` PostgreSQL hoặc bỏ qua Durable Command (`V04`)."""
    dong = await db.fetchrow(
        "SELECT ma_don, che_do_giao_dich FROM orders WHERE id = $1",
        oid,
    )
    if dong is not None and str(dong.get("che_do_giao_dich") or "legacy") == "b1_lean":
        raise HTTPException(
            409,
            {
                "ma_loi": "B1_LEAN_LEGACY_ENDPOINT_BLOCKED",
                "ma_don": dong["ma_don"],
                "thao_tac": thao_tac,
                "thong_diep": (
                    f"Đơn {dong['ma_don']} thuộc chế độ giao dịch B1-Lean — không được {thao_tac} "
                    "qua endpoint legacy để tránh lệch chứng từ ERPNext hoặc bỏ qua Durable Command."
                ),
            },
        )


async def _chan_ghi_ton_kho_legacy_khi_erpnext_b1_lean(thao_tac: str) -> None:
    """Chặn ghi trực tiếp `ton_kho` PostgreSQL hoặc tạo đơn 1 chiều legacy khi hệ thống đang nối `NguonErpNext` B1-Lean."""
    from agent.config import settings
    from agent.erp import nha_may
    from agent.erp.thuong_mai_v2 import TapPhuongThucErpNextV2

    if (settings.erp_loai or "tep").strip().lower() != "erpnext":
        return
    try:
        await nha_may.dong_bo_neu_can()
        nguon = nha_may.cong().nguon
    except Exception:  # noqa: BLE001 — nếu cấu hình ERPNext lỗi, vẫn chặn ghi chui vào ton_kho PostgreSQL!
        nguon = None
    if nguon is None or isinstance(nguon, TapPhuongThucErpNextV2):
        raise HTTPException(
            409,
            {
                "ma_loi": "B1_LEAN_LEGACY_ENDPOINT_BLOCKED",
                "thao_tac": thao_tac,
                "thong_diep": (
                    f"Hệ thống đang vận hành theo kiến trúc ERPNext B1-Lean — cấm {thao_tac} qua endpoint legacy "
                    "để tránh trừ/nhập bảng ton_kho PostgreSQL hoặc bỏ qua Quote Snapshot & Durable Command."
                ),
            },
        )


async def _kiem_don_ghi_duoc(oid: uuid.UUID, nguoi: dict) -> None:
    """Chặn thao tác nghiệp vụ trên đơn Phòng thử hoặc ngoài phạm vi kênh được cấp quyền.

    Đơn hợp lệ không gắn hội thoại (`conversation_id IS NULL`) vẫn cho phép tài
    khoản có quyền `don.sua` thao tác để giữ tương thích luồng nội bộ; đơn có
    hội thoại bắt buộc thuộc `account_memberships` trừ khi có quyền xem tất cả.
    """
    xem_tat_ca, uid = _pham_vi_don(nguoi)
    hop_le = await db.fetchrow(
        f"""
        SELECT 1 FROM orders o
        WHERE o.id = $1
          AND {sql_khong_phai_don_phong_thu("o")}
          AND (
              $2::bool
              OR o.conversation_id IS NULL
              OR EXISTS (
                  SELECT 1 FROM conversations cv
                  JOIN account_memberships am ON am.account_id = cv.account_id
                  WHERE cv.id = o.conversation_id AND am.user_id = $3
              )
          )
        """,
        oid,
        xem_tat_ca,
        uid,
    )
    if not hop_le:
        raise HTTPException(404, "Không có đơn này")


_SQL_NEN_TANG_DON = sql_nen_tang_tin_cay(
    "cv_ord.nen_tang", "cv_acc.channel", "cv_ord.channel", "o.channel"
)


def _dong_don_api(r: dict) -> dict:
    return {
        "id": str(r["id"]),
        "ma_don": r["ma_don"],
        "khach_ten": r["khach_ten"],
        "khach_sdt": r["khach_sdt"],
        "khach_dia_chi": r["khach_dia_chi"],
        "items": _items(r.get("items")),
        "tong_tien": int(r["tong_tien"]),
        "trang_thai": r["trang_thai"],
        "tao_boi": r.get("tao_boi") or "agent",
        "channel": r["channel"],
        "nen_tang": r.get("nen_tang"),
        "cv_channel": r.get("cv_channel"),
        "acc_channel": r.get("acc_channel"),
        "ghi_chu": r["ghi_chu"],
        "conversation_id": str(r["conversation_id"]) if r.get("conversation_id") else None,
        "created_at": _iso(r["created_at"]),
        "updated_at": _iso(r.get("updated_at")),
        **{k: _iso(r.get(k)) for k in _TRUONG_PHU_DON},
        "van_don_trang_thai_yeucau": r.get("van_don_trang_thai_yeucau")
        or ("confirmed" if str(r.get("ma_van_don") or "").strip() else "not_sent"),
        "van_don_client_order_code": r.get("van_don_client_order_code") or r["ma_don"],
        "van_don_ly_do_chan": r.get("van_don_ly_do_chan"),
        "van_don_so_lan_doi_soat": int(r.get("van_don_so_lan_doi_soat") or 0),
        "van_don_loi_cuoi": r.get("van_don_loi_cuoi"),
    }


def _ngay_dau(chu: str | None) -> datetime | None:
    s = (chu or "").strip()
    if not s:
        return None
    try:
        d = datetime.strptime(s, "%Y-%m-%d").replace(tzinfo=_VN_TZ)
        return d.astimezone(timezone.utc)
    except ValueError:
        raise HTTPException(422, "Ngày lọc phải có định dạng YYYY-MM-DD và là ngày hợp lệ") from None


class DongSanPhamTaoDonIn(BaseModel):
    ma: str = Field(min_length=1, max_length=80)
    so_luong: StrictInt = Field(ge=1, le=999)
    # Chỉ dùng để đối chiếu phát hiện thay đổi giá giữa lúc xác nhận và lúc lưu;
    # Backend luôn tính giá bán chính thức từ danh mục/ERP.
    don_gia_xac_nhan: StrictInt | None = Field(default=None, ge=0, le=10_000_000_000)


class TaoDonThuCongIn(BaseModel):
    """Dữ liệu nhân viên gửi khi tạo đơn thủ công từ một hội thoại khách hàng."""

    conversation_id: uuid.UUID
    items: list[DongSanPhamTaoDonIn] = Field(min_length=1, max_length=50)
    khach_ten: str = Field(min_length=1, max_length=200)
    khach_sdt: str = Field(min_length=1, max_length=40)
    khach_dia_chi: str = Field(min_length=1, max_length=500)
    khach_da_xac_nhan: bool
    ghi_chu: str | None = Field(default=None, max_length=500)
    # Tổng tiền nhân viên đã xác nhận với khách (tuỳ chọn) để phát hiện lệch giá.
    tong_tien_xac_nhan: StrictInt | None = Field(default=None, ge=0, le=100_000_000_000)
    khoa_chong_trung: str | None = Field(default=None, max_length=120)
    xac_nhan_dat_them: bool = False
    de_xuat_ai_id: uuid.UUID | None = None


async def _doc_don_theo_id_cho_api(order_id: uuid.UUID) -> dict | None:
    r = await db.fetchrow(f"{_SQL_SELECT_DON_CO_BAN} WHERE o.id = $1", order_id)
    return _dong_don_api(dict(r)) if r is not None else None


@router.post("/orders", status_code=201)
async def create_manual_order(
    body: TaoDonThuCongIn,
    response: Response,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key", max_length=120),
    nguoi: dict = Depends(can_quyen("don.tao", "hoi_thoai.doc")),
) -> dict:
    """
    Nhân viên trực tiếp tạo đơn hàng thủ công từ hội thoại khách hàng (BA-DH-01.1).

    - Kiểm quyền `don.tao` + `hoi_thoai.doc`, đồng thời `chan_neu_khong_duoc_tra_loi`
      kiểm tra phạm vi kênh (`chan_neu_ngoai_kenh`) trước rồi mới tới mức tầm nhìn khách.
    - Nguồn đơn (`channel`), khách hàng và người thực hiện (`tao_boi`) luôn lấy
      từ Backend; không tin `channel`, đơn giá hay tổng tiền do client tự khai.
    - Hỗ trợ `Idempotency-Key` header hoặc `khoa_chong_trung` trong body: tạo mới
      trả `201`, phát lại idempotent trả `200` kèm `idempotent_replay: true`.
    """
    from agent.core import thao_tac_don

    await _chan_ghi_ton_kho_legacy_khi_erpnext_b1_lean("tạo đơn hàng thủ công")

    khoa_body = (body.khoa_chong_trung or "").strip()
    khoa_hdr = (idempotency_key or "").strip()
    if khoa_body and khoa_hdr and khoa_body != khoa_hdr:
        raise HTTPException(
            422,
            {
                "ma_loi": "KHOA_CHONG_TRUNG_MAU_THUAN",
                "thong_diep": "Idempotency-Key trên header và khoa_chong_trung trong body không khớp.",
            },
        )
    khoa_chong_trung = khoa_body or khoa_hdr or None

    # Đã bao gồm `chan_neu_ngoai_kenh` ở dòng đầu tiên trước khi kiểm tầm nhìn khách.
    await chan_neu_khong_duoc_tra_loi(body.conversation_id, nguoi)

    ten_nv = str(nguoi.get("ten_dang_nhap") or nguoi.get("id") or "staff")
    try:
        kq = await thao_tac_don.tao_don_thu_cong(
            conversation_id=body.conversation_id,
            items=[it.model_dump() for it in body.items],
            khach_ten=body.khach_ten,
            khach_sdt=body.khach_sdt,
            khach_dia_chi=body.khach_dia_chi,
            khach_da_xac_nhan=body.khach_da_xac_nhan,
            actor=ten_nv,
            nguoi_id=_nguoi_id(nguoi),
            ghi_chu=body.ghi_chu,
            tong_tien_xac_nhan=body.tong_tien_xac_nhan,
            khoa_chong_trung=khoa_chong_trung,
            xac_nhan_dat_them=body.xac_nhan_dat_them,
            de_xuat_ai_id=body.de_xuat_ai_id,
        )
    except thao_tac_don.LoiThaoTacDon as exc:
        if exc.ma_loi or exc.chi_tiet:
            detail: dict = {
                "ma_loi": exc.ma_loi or "LOI_TAO_DON",
                "thong_diep": exc.thong_diep,
            }
            if exc.chi_tiet:
                detail.update(exc.chi_tiet)
            raise HTTPException(exc.ma, detail) from exc
        raise HTTPException(exc.ma, exc.thong_diep) from exc

    don = await _doc_don_theo_id_cho_api(kq["order_id"])
    if don is None:
        raise HTTPException(500, "Đơn hàng vừa tạo không đọc lại được từ cơ sở dữ liệu.")
    if kq.get("idempotent_replay"):
        response.status_code = 200
    don["idempotent_replay"] = bool(kq.get("idempotent_replay"))
    don["erp"] = kq.get("erp")
    if don["trang_thai"] == "cho_dong_bo":
        don["canh_bao"] = (
            "Đơn đã được lưu và giữ tồn kho, nhưng chưa đồng bộ được sang ERPNext — "
            "hệ thống sẽ tự động thử lại."
        )
    else:
        don["canh_bao"] = None
    return don


@router.get("/orders/bang")
async def list_orders_bang(
    status: str = Query("all", max_length=32),
    q: str = Query("", max_length=120),
    channel: str = Query("all", max_length=40),
    thanh_toan: str = Query("all", max_length=32),
    van_chuyen: str = Query("all", max_length=32),
    tu_ngay: str = Query("", max_length=20),
    den_ngay: str = Query("", max_length=20),
    page: int = Query(1, ge=1, le=10000),
    page_size: int = Query(20, ge=5, le=100),
    nguoi: dict = Depends(can_quyen("don.doc")),
) -> dict:
    """Danh sách đơn hàng dạng bảng: tìm kiếm, lọc đa chiều, KPI, đếm chip và phân trang."""
    xem_tat_ca, uid = _pham_vi_don(nguoi)
    from_sql = _SQL_FROM_DON
    base_where = (
        f"{sql_khong_phai_don_phong_thu('o')} AND "
        "($1 OR EXISTS (SELECT 1 FROM conversations cv "
        "  JOIN account_memberships am ON am.account_id = cv.account_id "
        "  WHERE cv.id = o.conversation_id AND am.user_id = $2))"
    )

    # 1. Tổng quan KPI và số đếm chip trong phạm vi kênh của người dùng
    summary_row = await db.fetchrow(
        f"""
        SELECT
            COUNT(*)::int AS tong_don,
            COUNT(*) FILTER (WHERE o.trang_thai = 'cho_duyet')::int AS cho_duyet,
            COUNT(*) FILTER (WHERE o.trang_thai = 'da_chot')::int AS da_chot,
            COUNT(*) FILTER (WHERE o.trang_thai = 'cho_dong_bo')::int AS cho_dong_bo,
            COUNT(*) FILTER (WHERE o.trang_thai = 'da_giao')::int AS da_giao,
            COUNT(*) FILTER (WHERE o.trang_thai = 'da_huy')::int AS da_huy,
            COUNT(*) FILTER (WHERE {_SQL_CAN_XU_LY})::int AS can_xu_ly
        {from_sql}
        WHERE {base_where}
        """,
        xem_tat_ca,
        uid,
    )
    kenh_rows = await db.fetch(
        f"""
        SELECT DISTINCT {_SQL_NEN_TANG_DON} AS kenh
        {from_sql}
        WHERE {base_where}
        """,
        xem_tat_ca,
        uid,
    )
    thu_tu_nt = {m: i for i, m in enumerate(THU_TU_NEN_TANG)}
    kenh_co = sorted(
        {r["kenh"] for r in kenh_rows if r.get("kenh")},
        key=lambda x: (thu_tu_nt.get(x, 99), TEN_NEN_TANG.get(x, x)),
    )

    # 2. Bộ lọc chi tiết
    where = [base_where]
    args: list = [xem_tat_ca, uid]

    st = (status or "all").strip()
    if st == "can_xu_ly":
        where.append(_SQL_CAN_XU_LY)
    elif st and st != "all":
        args.append(st)
        where.append(f"o.trang_thai = ${len(args)}")

    tu = (q or "").strip()
    if tu:
        th = tu.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        args.append(th)
        idx_q = len(args)
        so = "".join(ch for ch in tu if ch.isdigit())
        if len(so) >= 3:
            args.append(so)
            idx_so = len(args)
            where.append(
                f"(o.ma_don ILIKE '%' || ${idx_q} || '%' "
                f"OR o.khach_ten ILIKE '%' || ${idx_q} || '%' "
                f"OR o.khach_sdt ILIKE '%' || ${idx_q} || '%' "
                f"OR regexp_replace(o.khach_sdt, '\\D', '', 'g') LIKE '%' || ${idx_so} || '%')"
            )
        else:
            where.append(
                f"(o.ma_don ILIKE '%' || ${idx_q} || '%' "
                f"OR o.khach_ten ILIKE '%' || ${idx_q} || '%' "
                f"OR o.khach_sdt ILIKE '%' || ${idx_q} || '%')"
            )

    ch = (channel or "all").strip().lower()
    if ch and ch != "all":
        ma_ch = chuan_hoa_nen_tang(ch) or ch
        if ma_ch in TEN_NEN_TANG:
            args.append(ma_ch)
            where.append(f"{_SQL_NEN_TANG_DON} = ${len(args)}")
        elif ch in ADAPTER_CU:
            args.append(ch)
            idx_c = len(args)
            where.append(f"(LOWER(o.channel) = ${idx_c} OR LOWER(COALESCE(cv_ord.channel, '')) = ${idx_c})")
        else:
            args.append(ma_ch)
            where.append(f"{_SQL_NEN_TANG_DON} = ${len(args)}")

    tt_pay = (thanh_toan or "all").strip()
    if tt_pay == "chua_thu":
        where.append("COALESCE(o.so_tien_da_thu, 0) = 0")
    elif tt_pay == "thu_mot_phan":
        where.append("COALESCE(o.so_tien_da_thu, 0) > 0 AND COALESCE(o.so_tien_da_thu, 0) < o.tong_tien")
    elif tt_pay == "da_thu_du":
        where.append("COALESCE(o.so_tien_da_thu, 0) >= o.tong_tien AND o.tong_tien > 0")

    vc = (van_chuyen or "all").strip()
    if vc == "chua_tao":
        where.append(
            "NULLIF(TRIM(o.ma_van_don), '') IS NULL "
            "AND COALESCE(r.trang_thai, 'not_sent') NOT IN ('sending', 'unknown_timeout', 'reconciling', 'manual_required')"
        )
    elif vc == "cho_doi_soat":
        where.append(
            "NULLIF(TRIM(o.ma_van_don), '') IS NULL "
            "AND r.trang_thai IN ('sending', 'unknown_timeout', 'reconciling', 'manual_required')"
        )
    elif vc and vc != "all":
        args.append(vc)
        where.append(f"o.trang_thai_giao_hang = ${len(args)}")

    d_tu = _ngay_dau(tu_ngay)
    if d_tu is not None:
        args.append(d_tu)
        where.append(f"o.created_at >= ${len(args)}")
    d_den = _ngay_dau(den_ngay)
    if d_tu is not None and d_den is not None and d_tu > d_den:
        raise HTTPException(422, "Từ ngày không được sau Đến ngày")
    if d_den is not None:
        args.append(d_den + timedelta(days=1))
        where.append(f"o.created_at < ${len(args)}")

    where_sql = " AND ".join(where)
    total_row = await db.fetchrow(f"SELECT COUNT(*)::int AS n {from_sql} WHERE {where_sql}", *args)
    total = int((total_row or {}).get("n") or 0)
    total_pages = max(1, (total + page_size - 1) // page_size)
    page_thuc = min(page, total_pages)
    offset = (page_thuc - 1) * page_size

    rows = await db.fetch(
        f"""
        {_SQL_SELECT_DON_CO_BAN}
        WHERE {where_sql}
        ORDER BY o.created_at DESC, o.id DESC
        LIMIT {page_size} OFFSET {offset}
        """,
        *args,
    )

    s = dict(summary_row) if summary_row else {}
    return {
        "items": [_dong_don_api(dict(r)) for r in rows],
        "total": total,
        "page": page_thuc,
        "page_size": page_size,
        "total_pages": total_pages,
        "kpi": {
            "tong_don": int(s.get("tong_don") or 0),
            "cho_duyet": int(s.get("cho_duyet") or 0),
            "da_chot": int(s.get("da_chot") or 0),
            "can_xu_ly": int(s.get("can_xu_ly") or 0),
        },
        "dem_trang_thai": {
            "all": int(s.get("tong_don") or 0),
            "cho_duyet": int(s.get("cho_duyet") or 0),
            "da_chot": int(s.get("da_chot") or 0),
            "cho_dong_bo": int(s.get("cho_dong_bo") or 0),
            "da_giao": int(s.get("da_giao") or 0),
            "da_huy": int(s.get("da_huy") or 0),
        },
        "kenh_co": kenh_co,
    }


@router.get("/orders/{order_id}")
async def get_order_detail(
    order_id: str,
    nguoi: dict = Depends(can_quyen("don.doc")),
) -> dict:
    """Chi tiết đầy đủ một đơn hàng cho side panel (Tổng quan / Vận chuyển / Đồng bộ ERP)."""
    oid = _uuid_don(order_id)
    xem_tat_ca, uid = _pham_vi_don(nguoi)
    r = await db.fetchrow(
        f"""
        SELECT o.*,
               cv_ord.nen_tang AS nen_tang,
               cv_ord.channel AS cv_channel,
               cv_acc.channel AS acc_channel,
               cv_ord.customer_name AS conv_customer_name,
               cv_ord.state AS conv_state,
               r.trang_thai AS van_don_trang_thai_yeucau,
               r.client_order_code AS van_don_client_order_code,
               r.ly_do_chan AS van_don_ly_do_chan,
               r.so_lan_doi_soat AS van_don_so_lan_doi_soat,
               r.loi_cuoi AS van_don_loi_cuoi,
               r.gui_luc AS van_don_gui_luc,
               r.xac_nhan_luc AS van_don_xac_nhan_luc,
               r.xac_nhan_boi AS van_don_xac_nhan_boi,
               r.doi_soat_tiep_luc AS van_don_doi_soat_tiep_luc
        FROM orders o
        LEFT JOIN conversations cv_ord ON cv_ord.id = o.conversation_id
        LEFT JOIN channel_accounts cv_acc ON cv_acc.id = cv_ord.account_id
        LEFT JOIN shipping_waybill_requests r ON r.order_id = o.id
        WHERE o.id = $1
          AND {sql_khong_phai_don_phong_thu("o")}
          AND ($2 OR EXISTS (SELECT 1 FROM conversations cv
              JOIN account_memberships am ON am.account_id = cv.account_id
              WHERE cv.id = o.conversation_id AND am.user_id = $3))
        """,
        oid,
        xem_tat_ca,
        uid,
    )
    if r is None:
        raise HTTPException(404, "Không tìm thấy đơn hàng")

    don = _dong_don_api(dict(r))
    raw_ls = r.get("lich_su_giao_hang")
    if isinstance(raw_ls, str):
        try:
            raw_ls = json.loads(raw_ls)
        except ValueError:
            raw_ls = []
    don["lich_su_giao_hang"] = list(raw_ls or [])
    don["ngay_du_kien_giao"] = _iso(r.get("ngay_du_kien_giao"))
    don["cap_nhat_van_chuyen_luc"] = _iso(r.get("cap_nhat_van_chuyen_luc"))
    don["reconciliation"] = {
        "trang_thai": don["van_don_trang_thai_yeucau"],
        "client_order_code": don["van_don_client_order_code"],
        "ly_do_chan": don["van_don_ly_do_chan"],
        "so_lan_doi_soat": don["van_don_so_lan_doi_soat"],
        "loi_cuoi": don["van_don_loi_cuoi"],
        "gui_luc": _iso(r.get("van_don_gui_luc")),
        "xac_nhan_luc": _iso(r.get("van_don_xac_nhan_luc")),
        "xac_nhan_boi": r.get("van_don_xac_nhan_boi"),
        "doi_soat_tiep_luc": _iso(r.get("van_don_doi_soat_tiep_luc")),
    }
    don["conversation"] = (
        {
            "id": str(r["conversation_id"]),
            "customer_name": r.get("conv_customer_name") or r["khach_ten"],
            "channel": r["channel"],
            "nen_tang": r.get("nen_tang"),
            "state": r.get("conv_state"),
        }
        if r.get("conversation_id")
        else None
    )

    bd_rows = await db.fetch(
        "SELECT id, ma, thay_doi, ly_do, ma_don, ghi_chu, luc "
        "FROM kho_bien_dong WHERE ma_don = $1 ORDER BY luc DESC, id DESC LIMIT 30",
        r["ma_don"],
    )
    don["bien_dong_kho"] = [
        {
            "id": int(b["id"]),
            "ma": b["ma"],
            "thay_doi": int(b["thay_doi"]),
            "ly_do": b["ly_do"],
            "ghi_chu": b["ghi_chu"] or "",
            "luc": _iso(b["luc"]),
        }
        for b in bd_rows
    ]

    cv_rows = await db.fetch(
        "SELECT id, tieu_de, trang_thai, uu_tien, nhom_viec, nguon, "
        "       order_id, conversation_id, contact_id, ket_qua, tao_luc, xong_luc "
        "FROM cong_viec WHERE order_id = $1 OR khoa_chong_trung LIKE $2 "
        "ORDER BY tao_luc DESC LIMIT 10",
        oid,
        f"%:{r['ma_don']}",
    )
    from agent.core import cong_viec as _cv

    don["cong_viec"] = [
        {
            "id": str(c["id"]),
            "tieu_de": c["tieu_de"],
            "trang_thai": c["trang_thai"],
            "uu_tien": c["uu_tien"],
            "uu_tien_hien_thi": _cv.chuan_uu_tien_hien_thi(c["uu_tien"]),
            "nhan_uu_tien": _cv.NHAN_UU_TIEN_DON_GIAN.get(
                _cv.chuan_uu_tien_hien_thi(c["uu_tien"]), "Bình thường"
            ),
            "nhom_viec": _cv.xac_dinh_nhom_viec(dict(c))[0],
            "ket_qua": c.get("ket_qua") or "",
            "tao_luc": _iso(c["tao_luc"]),
            "xong_luc": _iso(c.get("xong_luc")),
        }
        for c in cv_rows
    ]
    return don


def _iso(v):
    return v.isoformat() if hasattr(v, "isoformat") else v


def _items(gia_tri) -> list[dict]:
    if isinstance(gia_tri, str):
        import json

        try:
            gia_tri = json.loads(gia_tri)
        except ValueError:
            return []
    return list(gia_tri or [])


def _uuid_don(order_id: str) -> uuid.UUID:
    try:
        return uuid.UUID(order_id)
    except ValueError:
        raise HTTPException(404, "Không có đơn này") from None


class XacNhanKetQuaDonIn(BaseModel):
    cong_viec_id: uuid.UUID
    loai: Literal["sua", "huy"]
    ket_qua: Literal["thanh_cong", "khong_the", "cho_doi_soat"]
    ly_do: str = Field("", max_length=1000)
    # Với sửa đơn, Dashboard gửi đúng `modified` vừa đọc trên ERPNext.
    # Backend đọc lại và so khớp để không chốt theo một màn hình đã cũ.
    erp_modified_at: datetime | None = None


@router.get("/orders/{order_id}/action-evidence")
async def lay_bang_chung_xu_ly_don(
    order_id: str,
    cong_viec_id: uuid.UUID,
    nguoi: dict = Depends(can_quyen("don.sua", "cong_viec.sua")),
) -> dict:
    """Đọc snapshot ERP cho UI; không nhận timestamp do nhân viên tự nhập."""
    oid = _uuid_don(order_id)
    await _kiem_don_ghi_duoc(oid, nguoi)
    try:
        return await cong_viec_core.lay_bang_chung_xu_ly_don(
            order_id=oid,
            cong_viec_id=cong_viec_id,
            nguoi_id=uuid.UUID(str(nguoi["id"])),
            quyen=frozenset(nguoi.get("quyen") or ()),
        )
    except cong_viec_core.KhongTimThayXuLyDon as exc:
        raise HTTPException(404, str(exc)) from exc
    except cong_viec_core.KhongDuPhamViXuLyDon as exc:
        raise HTTPException(403, str(exc)) from exc
    except cong_viec_core.XungDotXuLyDon as exc:
        raise HTTPException(409, str(exc)) from exc
    except LoiERP as exc:
        raise HTTPException(
            503, "Chưa đọc được ERPNext; thử đối soát lại sau"
        ) from exc


@router.post("/orders/{order_id}/confirm-action-result")
async def xac_nhan_ket_qua_xu_ly_don(
    order_id: str,
    body: XacNhanKetQuaDonIn,
    response: Response,
    nguoi: dict = Depends(can_quyen("don.sua", "cong_viec.sua")),
) -> dict:
    """Ghi nhận kết quả người đã làm trên ERP; endpoint này chỉ ĐỌC ERP."""
    oid = _uuid_don(order_id)
    await _kiem_don_ghi_duoc(oid, nguoi)
    await _chan_don_b1_lean_tren_endpoint_legacy(oid, "xác nhận kết quả công việc xử lý đơn")
    try:
        ket_qua = await cong_viec_core.xac_nhan_ket_qua_don(
            order_id=oid,
            cong_viec_id=body.cong_viec_id,
            loai=body.loai,
            ket_qua=body.ket_qua,
            ly_do=body.ly_do,
            erp_modified_at=body.erp_modified_at,
            nguoi_id=uuid.UUID(str(nguoi["id"])),
            quyen=frozenset(nguoi.get("quyen") or ()),
        )
    except cong_viec_core.KhongTimThayXuLyDon as exc:
        raise HTTPException(404, str(exc)) from exc
    except cong_viec_core.KhongDuPhamViXuLyDon as exc:
        raise HTTPException(403, str(exc)) from exc
    except cong_viec_core.XungDotXuLyDon as exc:
        await db.log_event(
            "order.action_result.mismatch",
            actor=nguoi.get("ten_dang_nhap", "?"),
            ref_id=body.cong_viec_id,
            order_id=str(oid),
            loai=body.loai,
        )
        raise HTTPException(409, str(exc)) from exc
    except cong_viec_core.CongViecHong as exc:
        raise HTTPException(422, str(exc)) from exc

    if not ket_qua.da_xu_ly_truoc:
        event = (
            "order.action_result.pending"
            if ket_qua.ket_qua == "cho_doi_soat"
            else "order.action_result.confirmed"
        )
        await db.log_event(
            event,
            actor=nguoi.get("ten_dang_nhap", "?"),
            ref_id=body.cong_viec_id,
            order_id=str(oid),
            loai=body.loai,
            ket_qua=ket_qua.ket_qua,
        )
    if ket_qua.ket_qua == "cho_doi_soat":
        response.status_code = 202
    return ket_qua.api_dict()


@router.post("/orders/{order_id}/approve")
async def approve_order(order_id: str, nguoi: dict = Depends(can_quyen("don.sua"))) -> dict:
    """
    Duyệt đơn đang CHỜ DUYỆT (đơn từ ngưỡng tự chốt trở lên) — rồi đẩy sang
    ERP như đơn agent tự chốt.

    Hai lỗi của bản trước (rà soát 29.10.2026):
      - Không kiểm trạng thái: bấm Duyệt trên một đơn ĐÃ HUỶ (hàng đã trả về
        kho) làm nó thành `da_chot` mà kho không trừ lại — bán một món không
        còn trên kệ. Nay chỉ `cho_duyet` → `da_chot`, nguyên tử trong một câu.
      - Không đẩy ERP: đơn lớn nhất không bao giờ vào ERP. Xem
        `day_don.day_don_da_luu`.
    """
    from agent.erp import day_don

    oid = _uuid_don(order_id)
    await _chan_ghi_ton_kho_legacy_khi_erpnext_b1_lean("duyệt đơn qua endpoint legacy")
    await _kiem_don_ghi_duoc(oid, nguoi)
    await _chan_don_b1_lean_tren_endpoint_legacy(oid, "duyệt đơn")
    # Đặt lại `erp_so_lan_thu`: đơn về `cho_duyet` có thể vì vòng nền ERP đã
    # BỎ CUỘC sau 8 lần. Không đặt lại thì duyệt xong, ERP chớp một lần là
    # vòng nền thấy "đã thử 9 lần" và bỏ cuộc ngay — người sửa xong cấu hình
    # rồi bấm Duyệt mà đơn không bao giờ được thử lại (rà soát 11.2026).
    don = await db.fetchrow(
        f"UPDATE orders SET trang_thai='da_chot', erp_so_lan_thu=0, erp_loi=NULL, "
        f"updated_at=now() WHERE id=$1 AND trang_thai='cho_duyet' "
        f"AND COALESCE(che_do_giao_dich, 'legacy') = 'legacy' "
        f"AND {sql_khong_phai_don_phong_thu('orders')} RETURNING *", oid,
    )
    if don is None:
        hien = await db.fetchrow("SELECT trang_thai FROM orders WHERE id=$1", oid)
        if hien is None:
            raise HTTPException(404, "Không có đơn này")
        raise HTTPException(
            409, f"Đơn đang ở trạng thái '{hien['trang_thai']}' — chỉ duyệt được "
                 "đơn đang chờ duyệt.")
    ten = str(nguoi.get("ten_dang_nhap") or nguoi.get("id") or "")
    await db.log_event(
        "order.approve", actor=ten or "system", ref_id=oid, ma_don=don["ma_don"],
        boi=ten, nguoi_phe_duyet=ten, nguon_thuc_thi="thu_cong",
        vai_tro=nguoi.get("vai_tro") or None,
    )
    # Duyệt ở màn Đơn hàng thì thẻ đề xuất AI của đơn này đã xong việc.
    # Duyệt QUA thẻ thì đề xuất đã ở `da_duyet`, câu này không chạm tới nó.
    from agent.core import thong_bao_noi_bo, uy_quyen

    await uy_quyen.dong_theo_don(oid, "duyet", boi=ten)
    await thong_bao_noi_bo.ket_thuc_duyet_don(None, oid)
    kq = await day_don.day_don_da_luu(
        oid, ma_don=don["ma_don"], khach_ten=str(don.get("khach_ten") or ""),
        khach_sdt=str(don.get("khach_sdt") or ""),
        khach_dia_chi=str(don.get("khach_dia_chi") or ""),
        items=_items(don.get("items")), ghi_chu=str(don.get("ghi_chu") or ""),
    )
    trang_thai = {"tu_choi": "da_huy", "cho_lai": "cho_dong_bo"}.get(kq.ket_cuc, "da_chot")
    return {"ok": kq.ket_cuc != "tu_choi", "ma_don": don["ma_don"], "trang_thai": trang_thai,
            "erp": kq.ket_cuc, "erp_ma_don": kq.erp_ma_don or None, "erp_loi": kq.ly_do or None}


@router.post("/orders/{order_id}/cancel")
async def cancel_order(order_id: str, _quyen: dict = Depends(can_quyen("don.sua"))) -> dict:
    """
    Huỷ đơn và TRẢ HÀNG VỀ KHO — luật ở `agent/core/thao_tac_don.huy_don`,
    dùng chung với đề xuất "Huỷ đơn" của AI đã được duyệt.
    """
    from agent.core import thao_tac_don, uy_quyen

    oid = _uuid_don(order_id)
    await _chan_ghi_ton_kho_legacy_khi_erpnext_b1_lean("hủy đơn qua endpoint legacy")
    await _kiem_don_ghi_duoc(oid, _quyen)
    await _chan_don_b1_lean_tren_endpoint_legacy(oid, "hủy đơn")
    ten = str(_quyen.get("ten_dang_nhap") or _quyen.get("id") or "")
    try:
        kq = await thao_tac_don.huy_don(oid, actor=ten or "system")
    except thao_tac_don.LoiThaoTacDon as exc:
        raise HTTPException(exc.ma, exc.thong_diep) from exc
    if kq.pop("da_huy_tu_truoc", False):
        return kq
    # Huỷ ở màn này thì thẻ đề xuất AI của chính đơn không được còn nút Duyệt.
    await uy_quyen.dong_theo_don(oid, "huy", boi=ten)
    return kq


class DaThuTienIn(BaseModel):
    # TỔNG đã thu của đơn tới giờ, không phải "thu thêm": bấm hai lần (mạng
    # chậm, hai tab) mà cộng dồn là COD bị trừ đôi và shop mất tiền.
    so_tien: int = Field(gt=0, le=1_000_000_000)
    ghi_chu: str = Field("", max_length=300)


@router.post("/orders/{order_id}/da-thu-tien")
async def da_thu_tien(order_id: str, body: DaThuTienIn,
                      nguoi: dict = Depends(can_quyen("don.sua"))) -> dict:
    """
    Ghi nhận khách ĐÃ TRẢ (chuyển khoản VietQR) — nút "Đã nhận tiền".

    Trước bản này không có chỗ nào ghi, và vận đơn luôn thu hộ COD bằng tổng
    tiền: khách đã chuyển khoản bị shipper thu lần nữa (rà soát 11.2026).
    Nay vận đơn thu hộ `tong_tien - so_tien_da_thu`
    (`shipping.service.tien_thu_ho`).

    Người bấm phải đối chiếu sao kê ngân hàng — hệ thống KHÔNG đọc được tài
    khoản ngân hàng. Ghi ai bấm, lúc nào, vào cả đơn lẫn nhật ký.
    """
    oid = _uuid_don(order_id)
    await _kiem_don_ghi_duoc(oid, nguoi)
    await _chan_don_b1_lean_tren_endpoint_legacy(oid, "ghi nhận đã thu tiền")
    don = await db.fetchrow(
        f"UPDATE orders SET so_tien_da_thu=$2, da_thu_luc=now(), da_thu_boi=$3, "
        f"updated_at=now() WHERE id=$1 AND trang_thai <> 'da_huy' "
        f"AND COALESCE(che_do_giao_dich, 'legacy') = 'legacy' "
        f"AND {sql_khong_phai_don_phong_thu('orders')} "
        "RETURNING ma_don, tong_tien, so_tien_da_thu, ma_van_don",
        oid, body.so_tien, _nguoi_id(nguoi),
    )
    if don is None:
        hien = await db.fetchrow("SELECT trang_thai FROM orders WHERE id=$1", oid)
        if hien is None:
            raise HTTPException(404, "Không có đơn này")
        raise HTTPException(409, "Đơn đã huỷ — tiền khách đã trả là việc hoàn tiền, "
                                 "không ghi vào đơn huỷ.")
    from agent.shipping.service import tien_thu_ho

    cod = tien_thu_ho(don)
    await db.log_event("thanh_toan.da_thu_tien", actor=nguoi.get("ten_dang_nhap") or "?",
                       ref_id=oid, ma_don=don["ma_don"], so_tien=body.so_tien,
                       ghi_chu=body.ghi_chu[:200], cod_con_lai=cod)
    kq: dict = {"ok": True, "ma_don": don["ma_don"],
                "so_tien_da_thu": int(don["so_tien_da_thu"]), "thu_ho_cod": cod}
    if don.get("ma_van_don"):
        # Vận đơn đã tạo với COD cũ. Hệ thống không sửa hộ phía hãng — nói
        # ra, kẻo shipper vẫn thu đủ tổng tiền.
        kq["can_sua_cod"] = (f"Vận đơn {don['ma_van_don']} đã tạo trước đó với tiền thu hộ "
                             f"cũ: vào trang hãng sửa COD thành {cod:,}đ.".replace(",", "."))
    return kq


@router.get("/van-chuyen/cau-hinh")
async def van_chuyen_cau_hinh(
    chi_tiet: bool = False,
    _quyen: dict = Depends(can_quyen("don.doc")),
) -> dict:
    """Màn Đơn hàng hỏi: hãng nào đang được sử dụng — đồng bộ động từ CSDL (KN-05.1)."""
    from agent import cau_hinh_dong
    from agent.shipping import service

    await cau_hinh_dong.dong_bo(nhom="van_chuyen", nem_loi=False)
    if chi_tiet:
        return await service.thong_tin_van_hanh_van_chuyen(dong_bo=False)
    hang = service.hang_van_chuyen_hien_hanh()
    return {"hang": hang, "that": hang in HANG_THAT}


class VanDonIn(BaseModel):
    # Giữ tương thích ngược, nhưng KHÔNG cho phép truyền hãng khác hãng đang sử dụng.
    hang: str = Field("", max_length=10)
    # Vân tay cấu hình hãng + tài khoản tại thời điểm nhân viên mở hộp thoại xác nhận (KN-05.1).
    van_tay_van_hanh: str = Field("", max_length=32)


@router.post("/orders/{order_id}/van-don")
async def tao_van_don(order_id: str, body: VanDonIn | None = None,
                      nguoi: dict = Depends(can_quyen("don.sua"))) -> dict:
    """
    Tạo vận đơn GHN/GHTK cho một đơn đã chốt — nút "Tạo vận đơn" trên màn
    Đơn hàng. Bốn chốt (trạng thái, đủ thông tin, đã giữ hàng, chống trùng)
    nằm trong `shipping.service.tao_van_don_cho_don`.

    KN-05.1:
    - Đồng bộ SHIPPING_PROVIDER và cấu hình hãng từ CSDL trước khi tạo.
    - Bắt buộc dùng đúng hãng đang được quản trị viên thiết lập (`ghn` / `ghtk`);
      từ chối nếu đang ngừng sử dụng (`none` / `mock`) hoặc `body.hang` khác hãng đang dùng.
    - Kiểm tra `van_tay_van_hanh` nếu người dùng xác nhận qua hộp thoại để không âm
      thầm tạo bằng hãng/tài khoản khác sau khi cấu hình vừa thay đổi.
    - Giữ khoá advisory lock theo mã đơn để chống tạo trùng đồng thời.
    """
    from agent import cau_hinh_dong
    from agent.shipping import service

    oid = _uuid_don(order_id)
    await _chan_ghi_ton_kho_legacy_khi_erpnext_b1_lean("tạo vận đơn qua endpoint legacy trước WP-CM-05")
    await _kiem_don_ghi_duoc(oid, nguoi)
    await _chan_don_b1_lean_tren_endpoint_legacy(oid, "tạo vận đơn")
    try:
        await cau_hinh_dong.dong_bo(nhom="van_chuyen")
    except cau_hinh_dong.LoiDocCauHinhCSDL as exc:
        raise HTTPException(503, str(exc)) from exc

    hang_hien_hanh = service.hang_van_chuyen_hien_hanh()
    if hang_hien_hanh not in HANG_THAT:
        raise HTTPException(
            409,
            f"Chưa kích hoạt hãng vận chuyển thật (SHIPPING_PROVIDER đang là '{hang_hien_hanh}'). "
            "Vào Kết nối & Tích hợp → Tích hợp hệ thống ngoài để cấu hình và chọn Sử dụng GHN hoặc GHTK.",
        )

    hang_yeu_cau = (body.hang if body else "").strip().lower()
    if hang_yeu_cau and hang_yeu_cau != hang_hien_hanh:
        tt_moi = await service.thong_tin_van_hanh_van_chuyen(dong_bo=False)
        raise HTTPException(
            409,
            {
                "ma_loi": "sai_hang_van_chuyen",
                "hang_hien_hanh": hang_hien_hanh,
                "cau_hinh_moi": tt_moi,
                "thong_diep": (
                    f"Không thể tạo vận đơn bằng hãng '{hang_yeu_cau}' vì hệ thống đang sử dụng "
                    f"{tt_moi['ten_hang']} (SHIPPING_PROVIDER='{hang_hien_hanh}')."
                ),
            },
        )

    vt_yeu_cau = (body.van_tay_van_hanh if body else "").strip()
    vt_hien = service.van_tay_van_hanh(hang_hien_hanh)
    if vt_yeu_cau and vt_yeu_cau != vt_hien:
        tt_moi = await service.thong_tin_van_hanh_van_chuyen(dong_bo=False)
        raise HTTPException(
            409,
            {
                "ma_loi": "cau_hinh_van_chuyen_da_doi",
                "cau_hinh_moi": tt_moi,
                "thong_diep": (
                    "Cấu hình đơn vị vận chuyển hoặc tài khoản vừa thay đổi sau khi bạn mở hộp thoại xác nhận. "
                    f"Hiện hệ thống đang sử dụng {tt_moi['ten_hang']}"
                    + (f" ({tt_moi['tai_khoan_tom_tat']})" if tt_moi.get("tai_khoan_tom_tat") else "")
                    + " — vui lòng xác nhận lại trước khi tạo vận đơn."
                ),
            },
        )

    hang = hang_hien_hanh
    don = await db.fetchrow("SELECT ma_don FROM orders WHERE id=$1", oid)
    if don is None:
        raise HTTPException(404, "Không có đơn này")
    ma_don = don["ma_don"]
    tok_vt = service._VAN_TAY_XAC_NHAN.set(vt_yeu_cau)
    try:
        async with db.pool().acquire() as conn:
            if not await conn.fetchval(
                    "SELECT pg_try_advisory_lock(hashtext('van_don:' || $1))", ma_don):
                raise HTTPException(409, "Đang tạo vận đơn cho đơn này — đợi vài giây rồi tải lại.")
            try:
                kq = await service.tao_van_don_cho_don(ma_don, hang)
            finally:
                await conn.execute("SELECT pg_advisory_unlock(hashtext('van_don:' || $1))", ma_don)
    finally:
        service._VAN_TAY_XAC_NHAN.reset(tok_vt)
    if not kq.ok:
        ma_loi = (kq.thong_tin_them or {}).get("ma_loi")
        if ma_loi == "cau_hinh_van_chuyen_da_doi":
            tt_moi = await service.thong_tin_van_hanh_van_chuyen(dong_bo=False)
            raise HTTPException(
                409,
                {
                    "ma_loi": "cau_hinh_van_chuyen_da_doi",
                    "cau_hinh_moi": tt_moi,
                    "thong_diep": kq.loi or "Cấu hình đơn vị vận chuyển vừa thay đổi — vui lòng xác nhận lại.",
                },
            )
        if kq.khong_ro_ket_qua:
            st_yeu_cau = (kq.thong_tin_them or {}).get("trang_thai_yeu_cau") or "unknown_timeout"
            ref_code = kq.client_order_code or (kq.thong_tin_them or {}).get("client_order_code") or ma_don
            await db.log_event(
                "shipping.tao_chua_ro_ket_qua",
                ref_id=oid,
                ma_don=ma_don,
                hang=hang,
                client_order_code=ref_code,
                trang_thai=st_yeu_cau,
                loi=(kq.loi or "")[:300],
                boi=nguoi.get("ten_dang_nhap"),
            )
            raise HTTPException(
                409,
                f"{kq.loi or 'Chưa rõ kết quả tạo vận đơn.'} "
                f"(trạng thái: {st_yeu_cau}, client_order_code: {ref_code})",
            )
        await db.log_event("shipping.tao_that_bai", ref_id=oid, ma_don=ma_don, hang=hang,
                           loi=(kq.loi or "")[:300], boi=nguoi.get("ten_dang_nhap"))
        raise HTTPException(422, kq.loi or "Hãng từ chối tạo vận đơn.")
    return {"ok": True, "ma_don": ma_don, "ma_van_don": kq.ma_van_don, "hang": hang,
            "phi_van_chuyen": kq.phi_van_chuyen,
            "client_order_code": kq.client_order_code or ma_don,
            "da_co_san": bool((kq.thong_tin_them or {}).get("da_co_san")),
            "erp_sync": (kq.thong_tin_them or {}).get("erp_sync")}


@router.get("/orders/{order_id}/shipping-reconciliation")
async def xem_doi_soat_van_don(
    order_id: str, nguoi: dict = Depends(can_quyen("don.doc"))
) -> dict:
    """Xem trạng thái yêu cầu tạo vận đơn và tiến trình đối soát với GHN."""
    from agent.shipping.doi_soat import lay_trang_thai_doi_soat

    oid = _uuid_don(order_id)
    xem_tat_ca, uid = _pham_vi_don(nguoi)
    don = await db.fetchrow(
        f"""
        SELECT o.id, o.ma_don, o.ma_van_don, o.don_vi_van_chuyen, o.trang_thai_giao_hang,
               o.erp_ma_don, o.erp_van_chuyen_trang_thai
        FROM orders o
        WHERE o.id = $1
          AND {sql_khong_phai_don_phong_thu("o")}
          AND ($2 OR EXISTS (SELECT 1 FROM conversations cv
              JOIN account_memberships am ON am.account_id = cv.account_id
              WHERE cv.id = o.conversation_id AND am.user_id = $3))
        """,
        oid,
        xem_tat_ca,
        uid,
    )
    if don is None:
        raise HTTPException(404, "Không có đơn này")
    chi_tiet = await lay_trang_thai_doi_soat(oid)
    if chi_tiet is None:
        chi_tiet = {
            "order_id": str(oid),
            "ma_don": don["ma_don"],
            "provider": don.get("don_vi_van_chuyen") or "ghn",
            "client_order_code": don["ma_don"],
            "trang_thai": "confirmed" if don.get("ma_van_don") else "not_sent",
            "ma_van_don": don.get("ma_van_don"),
            "so_lan_gui": 1 if don.get("ma_van_don") else 0,
            "so_lan_doi_soat": 0,
            "ly_do_chan": None,
            "loi_cuoi": None,
            "cho_phep_tao_van_don": not bool(don.get("ma_van_don")),
        }
    return {
        "order_id": str(oid),
        "ma_don": don["ma_don"],
        "ma_van_don": don.get("ma_van_don"),
        "erp_van_chuyen_trang_thai": don.get("erp_van_chuyen_trang_thai"),
        "reconciliation": chi_tiet,
    }


@router.post("/orders/{order_id}/shipping-reconcile")
async def doi_soat_van_don_ngay(
    order_id: str, nguoi: dict = Depends(can_quyen("don.sua"))
) -> dict:
    """Nhân viên yêu cầu kiểm tra lại ngay trên GHN bằng `client_order_code` ổn định."""
    from agent.shipping.doi_soat import kiem_tra_lai_thu_cong

    oid = _uuid_don(order_id)
    await _kiem_don_ghi_duoc(oid, nguoi)
    await _chan_don_b1_lean_tren_endpoint_legacy(oid, "đối soát vận đơn")
    kq = await kiem_tra_lai_thu_cong(
        oid, actor=str(nguoi.get("ten_dang_nhap") or "staff")
    )
    if not kq.get("ok") and kq.get("status_code") in (404, 409):
        raise HTTPException(int(kq["status_code"]), str(kq.get("loi") or "Không thể đối soát"))
    return kq


class XacNhanVanDonThuCongIn(BaseModel):
    ket_qua: Literal["da_co_van_don", "chua_tao_tren_ghn"]
    ma_van_don: str = Field("", max_length=64)
    ghi_chu: str = Field(min_length=5, max_length=500)


@router.post("/orders/{order_id}/shipping-manual-confirm")
async def xac_nhan_van_don_thu_cong(
    order_id: str,
    body: XacNhanVanDonThuCongIn,
    nguoi: dict = Depends(can_quyen("don.sua")),
) -> dict:
    """
    Nhân viên có quyền ghi nhận kết quả đối soát thủ công sau khi kiểm tra cổng GHN.
    Không bao giờ tự động tạo lại nếu thiếu xác nhận này khi tự đối soát chưa kết luận.
    """
    from agent.shipping.doi_soat import xac_nhan_thu_cong

    oid = _uuid_don(order_id)
    await _kiem_don_ghi_duoc(oid, nguoi)
    await _chan_don_b1_lean_tren_endpoint_legacy(oid, "xác nhận vận đơn thủ công")
    kq = await xac_nhan_thu_cong(
        oid,
        ket_qua=body.ket_qua,
        ma_van_don=body.ma_van_don,
        ghi_chu=body.ghi_chu,
        actor=str(nguoi.get("ten_dang_nhap") or "staff"),
    )
    if not kq.get("ok"):
        raise HTTPException(
            int(kq.get("status_code") or 409),
            str(kq.get("loi") or "Không xác nhận được"),
        )
    return kq


@router.post("/orders/{order_id}/shipping-erp-retry")
async def thu_lai_dong_bo_van_don_erp(
    order_id: str, nguoi: dict = Depends(can_quyen("don.sua"))
) -> dict:
    """Retry đúng bước ERP; endpoint này không gọi API tạo vận đơn GHN."""
    from agent.erp.dong_bo_van_don import cho_thu_lai, dong_bo_ngay

    oid = _uuid_don(order_id)
    await _kiem_don_ghi_duoc(oid, nguoi)
    await _chan_don_b1_lean_tren_endpoint_legacy(oid, "thử lại đồng bộ vận đơn ERP")
    don = await db.fetchrow(
        "SELECT id, ma_don, ma_van_don, erp_ma_don FROM orders WHERE id=$1", oid
    )
    if don is None:
        raise HTTPException(404, "Không có đơn này")
    if not don.get("ma_van_don"):
        raise HTTPException(409, "Đơn chưa có mã vận đơn GHN")
    if not don.get("erp_ma_don"):
        raise HTTPException(409, "Đơn chưa liên kết Sales Order ERPNext")
    if not await cho_thu_lai(don["ma_don"]):
        raise HTTPException(409, "Đồng bộ ERP đang được worker khác xử lý")
    await db.log_event(
        "shipping.erp_sync_manual_retry", actor=nguoi.get("ten_dang_nhap", "?"),
        ref_id=oid, ma_don=don["ma_don"], ma_van_don=don["ma_van_don"],
    )
    return await dong_bo_ngay(don["ma_don"])


# Hãng có bộ nối thật. `mock` cố ý KHÔNG có ở đây — xem `tao_van_don`.
HANG_THAT = ("ghn", "ghtk")


# ---------------------------------------------------------------
#  Kho hàng
# ---------------------------------------------------------------

class NhapKhoIn(BaseModel):
    so_luong: int = Field(gt=0, le=100000)
    ghi_chu: str = Field("", max_length=300)
    loai: Literal["nhap", "hoan_hang"] = "nhap"
    ma_don: str | None = Field(None, max_length=64)
    khoa_chong_trung: str | None = Field(None, max_length=120)


class KiemKeIn(BaseModel):
    so_luong_moi: int = Field(ge=0, le=100000)
    ly_do: str = Field(min_length=3, max_length=300)


@router.get("/kho")
async def kho_tong_quan(_quyen: dict = Depends(can_quyen("kho.doc"))) -> dict:
    """Tồn kho sống của mọi mã (chỉ cho chế độ `tep` trước cutover; ở B1-Lean dùng `/api/kho-quan-tri/ton-kho`)."""
    await _chan_ghi_ton_kho_legacy_khi_erpnext_b1_lean(
        "đọc tồn kho qua endpoint legacy /api/kho (sử dụng /api/kho-quan-tri/ton-kho)"
    )
    from agent.core.tools import _anh_san_pham, _catalog

    danh_muc = {p["ma"]: p for p in _catalog().get("san_pham", [])}
    ton = await db.fetch("SELECT ma, so_luong, cap_nhat_luc FROM ton_kho ORDER BY ma")

    # Giá của mã KHÔNG nằm trong danh mục thì hỏi ERP.
    #
    # `catalog.json` cố ý chỉ chứa hàng ĐANG BÁN — đó là thứ agent được phép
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


@router.get("/kho/bien-dong")
async def kho_bien_dong(ma: str = "", limit: int = 50, _quyen: dict = Depends(can_quyen("kho.doc"))) -> dict:
    return {"bien_dong": await kho.so_bien_dong(ma, limit)}


@router.get("/kho/bien-dong/bang")
async def kho_bien_dong_bang(
    q: str = Query("", max_length=120),
    ly_do: str = Query("all", max_length=32),
    chieu: str = Query("all", max_length=16),
    tu_ngay: str = Query("", max_length=20),
    den_ngay: str = Query("", max_length=20),
    page: int = Query(1, ge=1, le=10000),
    page_size: int = Query(20, ge=5, le=100),
    _quyen: dict = Depends(can_quyen("kho.doc")),
) -> dict:
    """Sổ biến động kho dạng bảng: lọc theo từ khoá/loại/chiều/ngày, tồn sau và phân trang."""
    from agent.core.tools import _catalog

    d_tu = _ngay_dau(tu_ngay)
    d_den = _ngay_dau(den_ngay)
    if d_tu is not None and d_den is not None and d_tu > d_den:
        raise HTTPException(422, "Từ ngày không được sau Đến ngày")
    d_den_exclusive = (d_den + timedelta(days=1)) if d_den is not None else None
    if kho.la_che_do_single_sor_erpnext():
        # Chế độ Single SoR không đọc `data/catalog.json` làm nguồn tên sản phẩm runtime (`DS-08`).
        ten_theo_ma = {}
    else:
        ten_theo_ma = {p["ma"]: str(p.get("ten") or "") for p in _catalog().get("san_pham", []) if p.get("ma")}
    return await kho.so_bien_dong_bang(
        q=q,
        ly_do=ly_do,
        chieu=chieu,
        d_tu=d_tu,
        d_den_exclusive=d_den_exclusive,
        page=page,
        page_size=page_size,
        ten_theo_ma=ten_theo_ma,
    )


@router.get("/kho/{ma}/hoan-hang-info")
async def kho_hoan_hang_info(
    ma: str,
    ma_don: str = Query("", max_length=64),
    _quyen: dict = Depends(can_quyen("kho.doc")),
) -> dict:
    """Kiểm tra điều kiện và số lượng đã bán / đã hoàn / còn được nhập của đơn hàng hoàn."""
    return await kho.thong_tin_nhap_hoan(ma, ma_don)


@router.post("/kho/{ma}/nhap")
async def kho_nhap(ma: str, body: NhapKhoIn, nguoi: dict = Depends(can_quyen("kho.sua"))) -> dict:
    await _chan_ghi_ton_kho_legacy_khi_erpnext_b1_lean("nhập kho")
    khoa = (body.khoa_chong_trung or "").strip()
    ma_don = (body.ma_don or "").strip()
    if body.loai == "hoan_hang":
        if not ma_don:
            raise HTTPException(422, "Nhập hàng hoàn bắt buộc phải nhập mã đơn hàng (ma_don).")
        try:
            actor_uid = uuid.UUID(str(nguoi["id"])) if nguoi.get("id") else None
        except ValueError:
            actor_uid = None
        try:
            r = await kho.nhap_hang_hoan(
                ma,
                body.so_luong,
                ma_don,
                body.ghi_chu,
                khoa_chong_trung=khoa,
                actor_id=actor_uid,
            )
        except (kho.LoiNhapHangHoan, kho.LoiViPhamSingleSoRKhoLegacy) as exc:
            raise HTTPException(exc.ma, exc.thong_diep) from exc
        except LookupError as exc:
            raise HTTPException(404, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        if not r.get("da_nhap_tu_truoc"):
            await db.log_event(
                "kho.nhap_hoan",
                actor=nguoi.get("ten_dang_nhap", "nguoi"),
                ma=ma,
                ma_don=ma_don,
                so_luong=body.so_luong,
                bien_dong_id=r.get("bien_dong_id"),
            )
        return r

    if ma_don:
        raise HTTPException(
            422,
            "Nhập kho thông thường không gắn mã đơn hàng — chọn loại 'hoan_hang' để nhập hàng hoàn.",
        )
    try:
        r = await kho.nhap_hang(ma, body.so_luong, body.ghi_chu, khoa_chong_trung=khoa)
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    if not r.get("da_nhap_tu_truoc"):
        await db.log_event(
            "kho.nhap",
            actor=nguoi.get("ten_dang_nhap", "nguoi"),
            ma=ma,
            so_luong=body.so_luong,
            bien_dong_id=r.get("bien_dong_id"),
        )
    return r


@router.post("/kho/{ma}/kiem-ke")
async def kho_kiem_ke(ma: str, body: KiemKeIn, nguoi: dict = Depends(can_quyen("kho.sua"))) -> dict:
    """
    Đặt lại số tồn về đúng thực tế đếm được.

    Kho LUÔN lệch — vỡ, mất, đếm sai. Cần một đường sửa hợp lệ, và đường đó
    bắt buộc phải có lý do để sau này truy được.
    """
    await _chan_ghi_ton_kho_legacy_khi_erpnext_b1_lean("kiểm kê kho")
    try:
        r = await kho.dieu_chinh(ma, body.so_luong_moi, body.ly_do)
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    await db.log_event("kho.kiem_ke", actor=nguoi.get("ten_dang_nhap", "nguoi"), **r, ly_do=body.ly_do)
    return r
