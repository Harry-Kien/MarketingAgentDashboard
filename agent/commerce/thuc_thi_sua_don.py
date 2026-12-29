"""
Thi hành một đề xuất SỬA ĐƠN đã được người có thẩm quyền duyệt (GAP-17-01).

AI KHÔNG BAO GIỜ VÀO ĐƯỢC ĐÂY MỘT MÌNH
--------------------------------------
Công cụ `de_xuat_sua_don` của AI chỉ ghi một đề xuất. Đường duy nhất tới
hàm `thuc_hien` là nút Duyệt (`POST /api/ai-de-xuat/{id}/duyet`): người bấm
phải có `ai.duyet` + `don.sua` và thuộc kênh của hội thoại; mức của hành
động không bao giờ là Tự động (mã + migration 0070).

TỰ ĐỘNG KHI NÀO, TAY KHI NÀO — QUYẾT ĐỊNH VÀ LÝ DO
-------------------------------------------------
Tự động CHỈ khi cùng lúc:
  * `ERP_LOAI=erpnext`, cổng có năng lực `NguonSuaDonERP`, đơn đã có Sales
    Order đã SUBMIT (docstatus 1, "To Deliver and Bill");
  * chưa giao gì, chưa lập hoá đơn, không có phiếu giao / hoá đơn kể cả
    NHÁP, không có tiền trả trước (ERP `advance_paid`, sổ `so_tien_da_thu`);
  * chưa có vận đơn GHN/GHTK, khách chưa xin huỷ;
  * vân tay đơn (sổ + ERP) y như lúc AI đề xuất;
  * Sales Order và sổ đơn đang khớp dòng, khớp đơn giá;
  * giá DANH MỤC hiện hành của dòng đổi bằng đúng đơn giá trên đơn;
  * ERP còn đủ hàng bán được cho phần giữ thêm, và kho nội bộ giữ được.

Cách sửa: "Update Items" của ERPNext (`update_child_qty_rate`) — sửa tại
chỗ, giữ tên Sales Order, tự cập nhật giữ chỗ kho. KHÔNG huỷ-rồi-sửa-đổi
(amend): amend đẻ ra một Sales Order tên mới, mọi thứ trỏ về tên cũ (vận
đơn, đối soát, `orders.erp_ma_don`) đứt, và huỷ chứng từ là việc có hậu quả
kế toán mà hệ thống không được tự làm. Nên KHÔNG có nhánh huỷ-rồi-sửa: mọi
trường hợp ngoài danh sách trên (đơn Nháp, đã giao, đổi địa chỉ/khách, giá
đã đổi…) chuyển `cho_xu_ly_thu_cong` với lý do cụ thể — người sửa tay rồi
bấm "Xác nhận đã xử lý thủ công", đường cũ của đợt 5B giữ nguyên.

SAU LƯỢT GỘP KN-05.2: HIỆN KHÔNG CHẾ ĐỘ NÀO TỰ SỬA
--------------------------------------------------
`ERP_LOAI=erpnext` nay luôn là Single SoR (`kho.la_che_do_single_sor_erpnext`):
ERPNext giữ tồn kho, bảng `ton_kho` PostgreSQL bị khoá ghi, và Sales Order
chỉ được sửa qua lệnh bền vững của dịch vụ thương mại. Hai bước ghi của
đường tự động ở đây (giữ kho nội bộ, gọi thẳng `update_child_qty_rate`) đều
trái hai điều ấy, nên ở chế độ ERPNext đề xuất đã qua mọi phép kiểm chỉ-đọc
được chuyển `cho_xu_ly_thu_cong` kèm lý do (`_chuyen_tay_neu_single_sor`) —
TRƯỚC khi chạm kho hay ERP. Còn `tep`/`odoo` thì chưa bao giờ có đường tự
động. Bước 6–8 vì thế đang NGỦ: giữ lại cho tới khi quyết nối lại qua dịch
vụ thương mại hay xoá, có test riêng để khỏi mục
(tests/unit/commerce/test_sua_don_erp.py, fixture `duong_tu_dong_ngu`).

Ba kết cục (`uy_quyen.ghi_ket_qua` đọc):
  ok=True                               -> da_thuc_hien  (đã sửa ERP + sổ đơn)
  ok=False, ket_qua.can_xu_ly_thu_cong  -> cho_xu_ly_thu_cong (người làm tay)
  ok=False còn lại                      -> loi (không làm được / đề xuất cũ)

KHÔNG GHI HAI LẦN
-----------------
Một đề xuất: `nhan_duyet` chuyển `cho_duyet -> dang_thuc_thi` trong giao
dịch có khoá dòng — bấm Duyệt lần hai là 409. Hai đề xuất khác nhau trên
CÙNG một đơn: `khoa_don` (khoá tư vấn của Postgres theo đơn) bắt cái sau
chờ cái trước xong, rồi vân tay của nó không còn khớp nên nó không chạy.
Lời ghi ERP không bao giờ gửi lại mù: hỏng giữa chừng thì ĐỌC LẠI Sales
Order để biết sự thật.
"""
from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any
from uuid import UUID

from agent import db
from agent.config import settings
from agent.commerce import kho
from agent.commerce.thao_tac_don import PHIEN_BAN_DE_XUAT_SUA, LoiThaoTacDon, bang_chung_sua_don, van_tay
from agent.ai_agent.uy_quyen import QUA_SUA_ERP
from agent.erp.hop_dong import TuChoiERP

log = logging.getLogger("agent.thuc_thi_sua_don")

# "To Deliver" = đã lập hoá đơn đủ mà chưa giao — sửa là lệch hoá đơn.
TRANG_THAI_SUA_DUOC = ("To Deliver and Bill",)
SL_TOI_DA = 999
# `ket_qua.ma_ly_do` của đề xuất bị chuyển xử lý tay vì cửa hàng chạy ERPNext
# Single SoR — để nhật ký và báo cáo đếm được loại này mà không dò câu chữ.
MA_LY_DO_SINGLE_SOR = "SINGLE_SOR_KHONG_TU_SUA_DON"

KetQua = tuple[bool, dict, str | None]


def _thu_cong(ly_do: str, **them: Any) -> KetQua:
    """Không sửa tự động được, nhưng việc vẫn cần làm — người làm tay."""
    return False, {"can_xu_ly_thu_cong": True, "da_sua": False, **them}, "CHƯA sửa đơn. " + ly_do


def _khong_thuc_hien(ly_do: str, **them: Any) -> KetQua:
    """Không nên làm: đề xuất cũ, hết hàng, sai đơn. Kết thúc ở `loi`."""
    return False, {"da_sua": False, **them}, ly_do


@asynccontextmanager
async def khoa_don(order_id: Any) -> AsyncIterator[bool]:
    """
    Khoá tư vấn PHIÊN theo đơn, giữ suốt lời gọi ERP. `False` = đang bận.

    Không dùng `SELECT ... FOR UPDATE` trên `orders`: khoá dòng giữ qua một
    lời gọi HTTP vài giây là chặn luôn màn Đơn hàng, webhook vận chuyển, vòng
    đồng bộ đang đọc-ghi đơn ấy. Khoá tư vấn chỉ chặn đúng một việc: hai lần
    SỬA cùng một đơn. Không chờ (`try`): người thứ hai nhận 409 ngay, không
    ngồi nhìn nút quay.
    """
    khoa = f"sua_don:{order_id}"
    async with db.pool().acquire() as conn:
        co = bool(await conn.fetchval("SELECT pg_try_advisory_lock(hashtext($1))", khoa))
        try:
            yield co
        finally:
            if co:
                await conn.execute("SELECT pg_advisory_unlock(hashtext($1))", khoa)


def _sl_theo_ma(items: list[dict], *, ma_key: str, sl_key: str) -> dict[str, int] | None:
    """Số lượng theo mã; `None` khi một mã xuất hiện hai dòng (không rõ sửa dòng nào)."""
    ra: dict[str, int] = {}
    for it in items:
        ma = str(it.get(ma_key) or "")
        if not ma or ma in ra:
            return None
        ra[ma] = int(float(it.get(sl_key) or 0))
    return ra


def _khop(so: dict, muc_tieu: dict[str, int]) -> bool:
    return (int(so.get("docstatus") or 0) == 1
            and _sl_theo_ma(so.get("items") or [], ma_key="item_code", sl_key="qty") == muc_tieu)


def _ly_do_khong_tu_sua(so: dict, phu: dict[str, list[str]]) -> list[str]:
    ds: list[str] = []
    if int(so.get("docstatus") or 0) != 1:
        ds.append("Sales Order không ở trạng thái đã submit")
    if str(so.get("status") or "") not in TRANG_THAI_SUA_DUOC:
        ds.append(f"Sales Order đang «{so.get('status')}»")
    if float(so.get("per_delivered") or 0) > 0:
        ds.append("đã giao hàng (một phần hoặc toàn bộ)")
    if float(so.get("per_billed") or 0) > 0:
        ds.append("đã lập hoá đơn")
    if float(so.get("advance_paid") or 0) > 0:
        ds.append("khách đã trả trước trên ERP — đổi tổng tiền cần đối soát thanh toán")
    for it in so.get("items") or []:
        if float(it.get("delivered_qty") or 0) > 0 or float(it.get("billed_amt") or 0) > 0:
            ds.append(f"dòng {it.get('item_code')} đã giao hoặc đã lập hoá đơn")
    if phu.get("phieu_giao"):
        ds.append("có phiếu giao trỏ vào đơn (kể cả nháp): " + ", ".join(phu["phieu_giao"][:5]))
    if phu.get("hoa_don"):
        ds.append("có hoá đơn trỏ vào đơn (kể cả nháp): " + ", ".join(phu["hoa_don"][:5]))
    return ds


async def _hoan_kho(ma_don: str, thay_doi: dict[str, int]) -> None:
    """Đảo phần kho nội bộ vừa giữ/trả khi ERP không sửa. Hỏng thì KÊU."""
    ok, ly_do = await kho.dieu_chinh_theo_sua_don(ma_don, {m: -d for m, d in thay_doi.items()})
    if not ok:
        log.error("Không đảo được kho nội bộ sau khi sửa đơn %s thất bại: %s", ma_don, ly_do)
        await db.log_event("don.sua_can_doi_soat", ma_don=ma_don, ly_do=f"Không đảo được kho: {ly_do}"[:300],
                           kho_thay_doi=thay_doi)


async def _tien_da_thu(oid: UUID) -> int:
    dong = await db.fetchrow("SELECT so_tien_da_thu FROM orders WHERE id = $1", oid)
    return int((dong or {}).get("so_tien_da_thu") or 0)


async def _ghi_so_don(oid: UUID, updated_at_cu: str, items_sau: list[dict], tong_sau: int) -> bool:
    """
    Chép thay đổi vào sổ đơn — CHỈ khi đơn vẫn y như lúc kiểm.

    Khoá dòng ở đây ngắn (không có lời gọi mạng bên trong). So `updated_at`
    chứ không ghi đè trơn: ai đó huỷ đơn hay gắn vận đơn trong mấy giây ERP
    đang sửa thì ghi đè là xoá mất thay đổi của họ.
    """
    async with db.pool().acquire() as conn:
        async with conn.transaction():
            don = await conn.fetchrow(
                "SELECT trang_thai, updated_at, ma_van_don FROM orders WHERE id = $1 FOR UPDATE", oid)
            if (don is None or don["trang_thai"] != "da_chot" or don["ma_van_don"]
                    or str(don["updated_at"]) != updated_at_cu):
                return False
            await conn.execute(
                "UPDATE orders SET items = $2, tong_tien = $3, updated_at = now() WHERE id = $1",
                oid, items_sau, tong_sau)
    return True


async def _doc_lai(cong: Any, erp_ma: str) -> dict | None:
    try:
        return await cong.doc_don_day_du(erp_ma)
    except Exception as exc:  # noqa: BLE001 — "không đọc được" là một kết cục, xử lý ở trên
        log.warning("Không đọc lại được Sales Order %s: %s", erp_ma, type(exc).__name__)
        return None


async def _chan_theo_gia_va_ton_song(
    thay_doi: dict[str, int], cong: Any, gia_noi_bo: dict[str, int], erp_ma: str,
) -> KetQua | None:
    """Giá danh mục đã đổi hay tồn không đủ cho phần TĂNG thì không tự sửa."""
    for ma, delta in thay_doi.items():
        g = await cong.gia(ma, bo_qua_cache=True)
        if g is None:
            return _thu_cong(f"Chưa tra được giá danh mục của {ma} — không sửa khi không biết giá.")
        if int(g.gia_ban) != gia_noi_bo[ma]:
            # Không tự định giá: sửa số lượng theo giá MỚI là đổi giá phần
            # khách đã mua; theo giá CŨ là bán dưới giá danh mục. Cả hai là
            # quyết định của người, không phải của máy.
            return _thu_cong(
                f"Giá danh mục của {ma} đã đổi ({gia_noi_bo[ma]:,}đ → {int(g.gia_ban):,}đ) — "
                .replace(",", ".") + "nhân viên quyết giá rồi sửa tay.", erp_ma_don=erp_ma)
        if delta > 0:
            t = await cong.ton_kho(ma, bo_qua_cache=True)
            if t is None:
                return _thu_cong(f"Chưa tra được tồn kho ERP của {ma} — không giữ thêm khi không biết còn hàng.")
            if int(t.ban_duoc) < delta:
                return _khong_thuc_hien(f"{ma} chỉ còn {int(t.ban_duoc)} bán được trên ERP, "
                                        f"không đủ thêm {delta}.", het_hang=True)
    return None


def _chuyen_tay_neu_single_sor(
    *, ma_don: str, erp_ma: str, sl_truoc: dict[str, int], muc_tieu: dict[str, int],
    thay_doi: dict[str, int], de_xuat_id: Any,
) -> KetQua | None:
    """
    Cửa hàng ERPNext (Single SoR): không tự sửa — giao người, nói rõ vì sao.

    Trước bản này `thuc_hien` cứ đi tiếp vào `kho.dieu_chinh_theo_sua_don`,
    chốt INV-20 ném `LoiViPhamSingleSoRKhoLegacy`, cửa API gói thành «Lỗi hệ
    thống: LoiViPhamSingleSoRKhoLegacy» và đề xuất chết ở `loi`. Đó không
    phải lỗi hệ thống mà là chế độ này không có đường tự động; người duyệt
    đọc «lỗi hệ thống» thì chờ kỹ thuật sửa, còn yêu cầu của khách nằm đó.

    Gọi SAU mọi phép kiểm chỉ-đọc (đơn khớp ERP, giá danh mục, tồn ERP) và
    TRƯỚC lời ghi đầu tiên: người nhận việc biết đơn đã đủ điều kiện, và
    đề xuất cũ / hết hàng vẫn dừng ở `loi` chứ không thành việc tay oan.
    """
    if not kho.la_che_do_single_sor_erpnext():
        return None
    doi = "; ".join(f"{ma} từ {sl_truoc.get(ma, 0)} thành {muc_tieu[ma]}" for ma in sorted(thay_doi))
    log.warning(
        "Đề xuất sửa đơn %s (đề xuất %s) chuyển xử lý tay: cửa hàng chạy ERPNext Single SoR, "
        "không có đường sửa tự động. Sales Order %s cần đổi: %s", ma_don, de_xuat_id, erp_ma, doi)
    return _thu_cong(
        "Cửa hàng đang dùng ERPNext làm sổ kho duy nhất nên hệ thống không tự sửa đơn này. "
        f"Đơn đủ điều kiện sửa — nhân viên mở Sales Order {erp_ma} trên ERPNext, đổi số lượng "
        f"{doi}, cập nhật sổ đơn rồi bấm «Xác nhận đã xử lý thủ công».",
        erp_ma_don=erp_ma, ma_ly_do=MA_LY_DO_SINGLE_SOR, thay_doi=thay_doi)


async def _chot_so_don(
    *, muc_tieu: dict[str, int], gia_noi_bo: dict[str, int], items_truoc: list[dict],
    sl_noi_bo: dict[str, int], hien_tai: dict, actor: str, ma_don: str, erp_ma: str, dx: dict,
    so: dict, sau_so: dict | None, cid: Any, thay_doi: dict[str, int],
) -> KetQua:
    """ERP đã sửa xong: ghi sổ đơn nếu nó vẫn y như lúc kiểm, rồi ghi nhật ký."""
    items_sau = [dict(it, so_luong=muc_tieu[str(it["ma"])],
                      thanh_tien=gia_noi_bo[str(it["ma"])] * muc_tieu[str(it["ma"])])
                 for it in items_truoc]
    tong_truoc = sum(gia_noi_bo[m] * sl for m, sl in sl_noi_bo.items())
    tong_sau = sum(gia_noi_bo[m] * sl for m, sl in muc_tieu.items())
    oid = UUID(hien_tai["order_id"])
    if not await _ghi_so_don(oid, hien_tai["updated_at"], items_sau, tong_sau):
        # ERP ĐÃ sửa, kho đã giữ theo ERP; chỉ sổ đơn bị ai đó đổi chen giữa.
        # Không tự ghi đè thay đổi kia — sinh dấu để người đối soát.
        await db.log_event("don.sua_can_doi_soat", actor=actor, ref_id=oid, ma_don=ma_don,
                           erp_ma_don=erp_ma, de_xuat_id=str(dx.get("id") or ""),
                           ly_do="ERPNext đã sửa nhưng sổ đơn đổi giữa chừng", items_erp=items_sau)
        return _thu_cong(f"ERPNext ĐÃ sửa Sales Order {erp_ma} nhưng sổ đơn {ma_don} bị đổi giữa "
                         "chừng — đối soát sổ đơn với ERP.", erp_ma_don=erp_ma, erp_da_sua=True,
                         can_doi_soat=True)

    def _erp(d: dict | None) -> dict | None:
        if d is None:
            return None
        return {k: d.get(k) for k in ("name", "docstatus", "status", "grand_total", "modified")}

    truoc = {"items": items_truoc, "tong_tien": tong_truoc, "erp": _erp(so)}
    sau = {"items": items_sau, "tong_tien": tong_sau, "erp": _erp(sau_so)}
    await db.log_event(
        "don.sua", actor=actor, ref_id=oid, ma_don=ma_don, erp_ma_don=erp_ma,
        de_xuat_id=str(dx.get("id") or ""), conversation_id=str(cid), qua=QUA_SUA_ERP,
        truoc=truoc, sau=sau, kho_thay_doi=thay_doi)
    return True, {
        "qua": QUA_SUA_ERP, "da_sua": True, "tu_dong": True, "can_xu_ly_thu_cong": False,
        "ma_don": ma_don, "erp_ma_don": erp_ma, "boi": actor,
        "truoc": truoc, "sau": sau, "kho_thay_doi": thay_doi,
    }, None


async def _la_don_b1_lean(dx: dict) -> bool:
    """Chặn thực thi đề xuất sửa đơn legacy lên đơn B1-Lean trước WP-CM-10."""
    if getattr(db, "_pool", None) is None:
        return False
    ts = dx.get("tham_so") or {}
    oid_raw = dx.get("order_id") or ts.get("order_id")
    ma_don = str(ts.get("ma_don") or "").strip()
    if not oid_raw and not ma_don:
        return False
    oid: UUID | None = None
    if oid_raw:
        try:
            oid = oid_raw if isinstance(oid_raw, UUID) else UUID(str(oid_raw))
        except ValueError:
            return False
    async with db.pool().acquire() as conn:
        co_cot = await conn.fetchval(
            "SELECT 1 FROM information_schema.columns "
            "WHERE table_schema = current_schema() AND table_name = 'orders' "
            "AND column_name = 'che_do_giao_dich'"
        )
        if not co_cot:
            return False
        if oid is not None:
            che_do = await conn.fetchval("SELECT che_do_giao_dich FROM orders WHERE id = $1", oid)
        else:
            che_do = await conn.fetchval("SELECT che_do_giao_dich FROM orders WHERE ma_don = $1", ma_don)
    return str(che_do or "legacy") == "b1_lean"


async def thuc_hien(dx: dict, *, actor: str) -> KetQua:
    """Kiểm lại TỪ ĐẦU rồi sửa. Không tin `tham_so`/`de_xuat` là còn đúng."""
    if await _la_don_b1_lean(dx):
        return (
            False,
            {"ma_loi": "B1_LEAN_LEGACY_AI_PROPOSAL_BLOCKED", "da_sua": False},
            (
                "Luồng thi hành đề xuất sửa đơn AI legacy (sua_don) đã khóa trên đơn B1-Lean "
                "(chờ đấu nối Business Service tại WP-CM-10, cấm ghi ton_kho PostgreSQL). "
                "Vui lòng xử lý trực tiếp trên màn hình Đơn hàng B1-Lean."
            ),
        )
    ts = dx.get("tham_so") or {}
    if ts.get("phien_ban") != PHIEN_BAN_DE_XUAT_SUA or not ts.get("van_tay"):
        return _thu_cong("Đề xuất này tạo trước khi có đường sửa tự động — nhân viên sửa "
                         "trên sổ đơn/ERPNext rồi bấm «Xác nhận đã xử lý thủ công».")
    cid = dx.get("conversation_id")

    # --- 1. Đơn còn là đơn của hội thoại này, còn sửa được ---
    try:
        hien_tai = await bang_chung_sua_don(str(ts.get("ma_don") or ""), cid)
    except LoiThaoTacDon as exc:
        if exc.ma >= 500:
            return _khong_thuc_hien(exc.thong_diep)
        if exc.ma == 404:
            return _khong_thuc_hien("Đơn không còn thuộc hội thoại của đề xuất — không thi hành.")
        # Đã có vận đơn, đã giao, khách xin huỷ, ERP không còn ở trạng thái
        # sửa được: việc của người.
        return _thu_cong("Cần xử lý tay: " + exc.thong_diep)
    except ValueError:
        return _khong_thuc_hien("Dữ liệu đề xuất không hợp lệ; cần nhân viên kiểm tra.")
    if str(dx.get("order_id")) != hien_tai["order_id"]:
        return _khong_thuc_hien("Đề xuất không còn gắn đúng đơn này — không thi hành.")
    if van_tay(hien_tai) != ts["van_tay"]:
        return _khong_thuc_hien(
            "Đơn đã thay đổi sau lúc AI đề xuất (sổ đơn hoặc Sales Order) — không thi hành "
            "để khỏi ghi đè thay đổi kia. Cần đề xuất mới theo đơn hiện tại.", het_hieu_luc=True)

    # --- 2. Có đường tự động không ---
    loai = (settings.erp_loai or "tep").strip().lower()
    if loai != "erpnext":
        return _thu_cong(f"ERP đang dùng ({loai}) không có đường sửa đơn tự động — nhân viên "
                         "sửa trên sổ đơn/ERP rồi xác nhận.")
    erp = hien_tai.get("erp") or {}
    erp_ma = str(erp.get("name") or "")
    if not erp_ma:
        return _thu_cong("Đơn chưa có Sales Order trên ERPNext — không có chứng từ để sửa tự động.")
    from agent.erp import nha_may

    cong = nha_may.cong()
    if not getattr(cong, "ho_tro_sua_don", False):
        return _thu_cong("Cổng ERP đang chạy không có năng lực sửa Sales Order.")
    if erp.get("docstatus") != 1:
        return _thu_cong(f"Sales Order {erp_ma} còn là bản Nháp — sửa trực tiếp trên ERPNext "
                         "rồi submit.")
    if await _tien_da_thu(UUID(hien_tai["order_id"])) > 0:
        return _thu_cong("Khách đã trả trước cho đơn — đổi tổng tiền cần thu thêm hoặc hoàn "
                         "tiền, nhân viên xử lý.")

    # --- 3. Sales Order đầy đủ + chứng từ phụ thuộc ---
    try:
        so = await cong.doc_don_day_du(erp_ma)
        phu = await cong.chung_tu_phu_thuoc(erp_ma)
    except TuChoiERP as exc:
        return _thu_cong(f"ERPNext từ chối đọc Sales Order {erp_ma}: {str(exc)[:200]}")
    except Exception as exc:  # noqa: BLE001
        log.warning("Không đọc được Sales Order %s lúc sửa: %s", erp_ma, type(exc).__name__)
        return _khong_thuc_hien(f"Chưa đọc được Sales Order {erp_ma} trên ERPNext — chưa sửa gì; "
                                "cần đối soát hoặc đề xuất lại khi ERP sống.")
    ly_do_tay = _ly_do_khong_tu_sua(so, phu)
    if ly_do_tay:
        return _thu_cong("Cần xử lý tay: " + "; ".join(ly_do_tay) + ".", erp_ma_don=erp_ma)

    items_truoc = [dict(it) for it in hien_tai["items"] or []]
    sl_noi_bo = _sl_theo_ma(items_truoc, ma_key="ma", sl_key="so_luong")
    sl_erp = _sl_theo_ma(so.get("items") or [], ma_key="item_code", sl_key="qty")
    if sl_noi_bo is None or sl_erp is None or sl_noi_bo != sl_erp:
        return _thu_cong(f"Sales Order {erp_ma} và sổ đơn đang lệch dòng hàng — đối soát trước "
                         "khi sửa.", erp_ma_don=erp_ma)
    gia_noi_bo = {str(it["ma"]): int(it.get("don_gia") or 0) for it in items_truoc}
    for it in so.get("items") or []:
        if int(round(float(it.get("rate") or 0))) != gia_noi_bo[str(it["item_code"])]:
            return _thu_cong(f"Đơn giá {it['item_code']} trên Sales Order khác sổ đơn — đối soát "
                             "trước khi sửa.", erp_ma_don=erp_ma)

    # --- 4. Đích sửa: tính lại từ ĐƠN HIỆN TẠI + yêu cầu, không đọc `de_xuat.sau` ---
    sp = str(ts.get("ma_san_pham") or "")
    sl_moi = ts.get("so_luong")
    if sp not in sl_noi_bo or type(sl_moi) is not int or not 1 <= sl_moi <= SL_TOI_DA:
        return _khong_thuc_hien("Đề xuất không chỉ ra đúng một dòng hàng và số lượng hợp lệ.")
    muc_tieu = {**sl_noi_bo, sp: sl_moi}
    thay_doi = {m: muc_tieu[m] - sl_noi_bo.get(m, 0) for m in muc_tieu
                if muc_tieu[m] != sl_noi_bo.get(m, 0)}
    if not thay_doi:
        return _khong_thuc_hien("Số lượng trên đơn đã đúng như yêu cầu — không có gì để sửa.")

    # --- 5. Giá danh mục và tồn kho SỐNG cho dòng đổi ---
    som = await _chan_theo_gia_va_ton_song(thay_doi, cong, gia_noi_bo, erp_ma)
    if som is not None:
        return som

    ma_don = hien_tai["ma_don"]
    # --- 5b. ERPNext Single SoR: dừng TRƯỚC lời ghi đầu tiên, giao người ---
    tay = _chuyen_tay_neu_single_sor(
        ma_don=ma_don, erp_ma=erp_ma, sl_truoc=sl_noi_bo, muc_tieu=muc_tieu,
        thay_doi=thay_doi, de_xuat_id=dx.get("id"))
    if tay is not None:
        return tay

    # --- 6. Kho nội bộ TRƯỚC ERP, như lúc lên đơn: hết hàng thì dừng ở đây,
    # chưa có gì bên ERP phải gỡ ---
    ok_kho, ly_do_kho = await kho.dieu_chinh_theo_sua_don(ma_don, thay_doi)
    if not ok_kho:
        return _khong_thuc_hien(f"Kho nội bộ: {ly_do_kho}", het_hang=True)

    dong_erp = {str(it["item_code"]): it for it in so.get("items") or []}
    trans = [{
        "docname": dong_erp[ma]["name"], "item_code": ma, "qty": muc_tieu[ma],
        "rate": gia_noi_bo[ma], "conversion_factor": dong_erp[ma].get("conversion_factor") or 1,
        "uom": dong_erp[ma].get("uom"),
    } for ma in muc_tieu]

    # --- 7. Ghi ERP: một lần; hỏng thì đọc lại để biết sự thật ---
    try:
        await cong.sua_dong_don(erp_ma, trans)
        sau_so = await _doc_lai(cong, erp_ma)
    except TuChoiERP as exc:
        await _hoan_kho(ma_don, thay_doi)
        return _thu_cong(f"ERPNext từ chối sửa Sales Order {erp_ma}: {str(exc)[:300]}",
                         erp_ma_don=erp_ma)
    except Exception as exc:  # noqa: BLE001 — mạng/5xx: KHÔNG BIẾT đã ghi chưa
        sau_so = await _doc_lai(cong, erp_ma)
        if sau_so is None or not _khop(sau_so, muc_tieu):
            await _hoan_kho(ma_don, thay_doi)
            if sau_so is not None and _khop(sau_so, sl_noi_bo):
                return _khong_thuc_hien(f"ERPNext không phản hồi; Sales Order {erp_ma} chưa đổi — "
                                        "chưa sửa gì.")
            await db.log_event("don.sua_can_doi_soat", actor=actor, ref_id=UUID(hien_tai["order_id"]),
                               ma_don=ma_don, erp_ma_don=erp_ma, de_xuat_id=str(dx.get("id") or ""),
                               ly_do=f"{type(exc).__name__}: không xác nhận được ERP"[:300])
            return _thu_cong(f"Không xác nhận được ERPNext đã sửa Sales Order {erp_ma} hay chưa — "
                             "mở đơn trên ERPNext đối soát.", erp_ma_don=erp_ma, can_doi_soat=True)
    if sau_so is not None and not _khop(sau_so, muc_tieu):
        await _hoan_kho(ma_don, thay_doi)
        await db.log_event("don.sua_can_doi_soat", actor=actor, ref_id=UUID(hien_tai["order_id"]),
                           ma_don=ma_don, erp_ma_don=erp_ma, de_xuat_id=str(dx.get("id") or ""),
                           ly_do="ERPNext báo xong nhưng dòng hàng không khớp yêu cầu")
        return _thu_cong(f"ERPNext báo đã sửa nhưng Sales Order {erp_ma} không khớp yêu cầu — "
                         "đối soát trên ERPNext.", erp_ma_don=erp_ma, can_doi_soat=True)

    # --- 8. Sổ đơn: chỉ khi đơn vẫn y như lúc kiểm (khoá dòng, ngắn) ---
    return await _chot_so_don(
        muc_tieu=muc_tieu, gia_noi_bo=gia_noi_bo, items_truoc=items_truoc, sl_noi_bo=sl_noi_bo,
        hien_tai=hien_tai, actor=actor, ma_don=ma_don, erp_ma=erp_ma, dx=dx, so=so,
        sau_so=sau_so, cid=cid, thay_doi=thay_doi,
    )
