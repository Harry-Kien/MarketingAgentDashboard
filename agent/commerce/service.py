"""
Tầng Business Services thương mại dùng chung cho KN-05.2 B1-Lean (`WP-PE-07a`).

NGUYÊN TẮC BẤT BIẾN KIẾN TRÚC (`ADR-KN05.2-001` / `TO-BE_Design_KN05.2_Approved.md`)
------------------------------------------------------------------------------------
1. MỘT ĐƯỜNG THỰC THI DUY NHẤT: Cả API Dashboard của nhân viên (`WP-CM-08`) lẫn
   AI Business Tools (`WP-CM-10`) đều đi qua các dịch vụ tại module này; cấm tự gọi
   trực tiếp ERPNext theo hai đường song song.
2. KHÔNG GIỮ TRANSACTION POSTGRESQL QUA HTTP (`D-02`, `TI-F01`):
   Mọi thao tác ghi thương mại tách thành 2 giao dịch PostgreSQL ngắn (PG TX 1 ghi
   ý định vào `commerce_commands` + claim `quote_snapshots` -> đóng kết nối pool ->
   gọi RPC `cskh_commerce` qua HTTP -> PG TX 2 cập nhật projection 8 trục + lịch sử
   revision + xếp hàng thông báo `DH-29` qua `OutboundService`). Cưỡng chế bằng biến
   ngữ cảnh `_SO_GIAO_DICH_PG_DANG_MO` ngay trước mọi lời gọi HTTP sang ERPNext.
3. KHÔNG HỎNG IM LẶNG & KHÔNG FALLBACK `catalog.json` (`INV-18`, `BR-CROSS-06`):
   - Báo giá sống (`tao_bao_gia_song`) và đơn chờ duyệt (`tao_order_request_cho_duyet`)
     tuyệt đối tạo `0` giữ hàng (`SRE`), `0` trừ kho PostgreSQL (`ton_kho`/`kho_bien_dong`),
     `0` tiêu thụ lượt voucher (`CSKH Coupon Usage`).
   - Bằng chứng xác nhận (`PG0-04`) bắt buộc kiểm từ `messages.id` thật của khách sau
     thời điểm tạo báo giá (mỗi tin chỉ dùng cho tối đa 1 báo giá), hoặc xác nhận thủ
     công có ghi chú kiểm toán của nhân viên; bác bỏ cờ boolean và `contact_id` từ LLM.
   - Timeout trên thao tác ghi luôn trả trạng thái `chua_ro_ket_qua` (`cho_phep_bao_hoan_tat=False`),
     không bao giờ sinh `idempotency_key` mới và không phát thông báo `DH-29` sớm.
"""
from __future__ import annotations

import hashlib
import re
import secrets
import unicodedata
from collections.abc import Awaitable, Callable, Mapping, Sequence
from contextlib import asynccontextmanager, suppress
from contextvars import ContextVar
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4

import asyncpg

from agent import db
from agent.channels.base import THREAD_NHOM, TIEN_TO_NHOM
from agent.config import settings
from agent.core import kiem_soat_giao_dich, lich_lam_viec, thao_tac_don, thong_bao_noi_bo, uy_quyen
from agent.core.lien_he_nhom import sql_la_nhom
from agent.core.nen_tang import (
    sql_khong_phai_don_phong_thu,
    sql_khong_phai_hoi_thoai_phong_thu,
    xac_dinh_nen_tang,
)
from agent.core.xac_thuc import duoc_phep
from agent.erp import nha_may
from agent.erp.loi_v2 import (
    LoiChuaXacDinhKetQuaERP,
    LoiKetNoiHoacHeThongERP,
    LoiPhanLoaiERP,
    LoiStockHoldDaCommitERP,
    LoiTuChoiNghiepVuERP,
    canonical_json_erp,
    chan_tham_so_gia_uu_dai_khong_tin_cay,
    tinh_request_hash_chuan,
)
from agent.omnichannel.outbound_service import (
    ConversationNotFound,
    OutboundBlocked,
    OutboundService,
    PostgresOutboundTransaction,
)

MUI_GIO_VN = lich_lam_viec.VN

# DA-03: TTL mặc định 30 phút (1800 giây) cho Quote Snapshot, cho phép cấu hình trong biên an toàn.
QUOTE_TTL_MAC_DINH_GIAY = 1800
QUOTE_TTL_TOI_THIEU_GIAY = 5
QUOTE_TTL_TOI_DA_GIAY = 86400

# DA-04: Số lần đối soát tối đa mặc định trước khi chuyển sang `manual_required`.
MAX_ATTEMPTS_MAC_DINH = 5

# Tiền tố dữ liệu kiểm thử lịch sử PoC / Gate 0 / WP trước để tách khỏi sai lệch vận hành mới (PG0-07).
TIEN_TO_LICH_SU_KIEM_THU: tuple[str, ...] = (
    "POC-",
    "GATE0-",
    "G0-",
    "G789-",
    "WPPE01-",
    "WPPE02-",
    "WPPE03",
    "WPPE04-",
    "WPPE06-",
    "WPCM07-",
)

# Các mã lỗi từ chối xác định làm mất hiệu lực điều kiện thương mại của Quote Snapshot hiện hành.
_MA_LOI_LAM_CU_BAO_GIA = frozenset(
    {
        "PRICE_OR_PROMO_CHANGED",
        "INSUFFICIENT_STOCK",
        "SKU_ON_STOCK_DISCREPANCY_HOLD",
        "ITEM_NOT_SELLABLE",
        "ITEM_DISABLED",
        "VOUCHER_NOT_FOUND",
        "VOUCHER_TOTAL_LIMIT_REACHED",
        "VOUCHER_CUSTOMER_LIMIT_REACHED",
        "PROMO_MIN_ORDER_NOT_MET",
        "PROMO_MIN_QTY_NOT_MET",
        "PROMO_NO_ELIGIBLE_ITEMS",
        "POLICY_DISABLED",
        "POLICY_DRAFT",
        "POLICY_ARCHIVED",
        "POLICY_EXPIRED",
        "POLICY_NOT_STARTED",
        "COUPON_COUNTER_DRIFT_DETECTED",
    }
)

# Các khóa xác nhận boolean hoặc danh tính không tin cậy nếu client/LLM tự truyền vào.
_KHOA_XAC_NHAN_CAM_TU_CLIENT = frozenset(
    {
        "confirmed",
        "customer_confirmed",
        "ai_confirmed",
        "confirmed_by_ai",
        "llm_confirmed",
        "is_confirmed",
        "auto_approve",
        "force_confirm",
        "handoff_verified",
    }
)

# Bộ đếm giao dịch PostgreSQL đang mở trong task asyncio hiện hành để chặn giữ TX qua HTTP.
_SO_GIAO_DICH_PG_DANG_MO: ContextVar[int] = ContextVar("commerce_open_pg_tx_depth", default=0)


class LoiNghiepVuThuongMai(Exception):
    """Ngoại lệ nghiệp vụ chuẩn hóa của tầng Business Services thương mại (`BR-CROSS-06`)."""

    def __init__(
        self,
        ma_http: int,
        ma_loi: str,
        thong_diep: str,
        *,
        trang_thai_giao_dich: str = "tu_choi_hoac_loi",
        chi_tiet: Mapping[str, Any] | None = None,
    ) -> None:
        super().__init__(thong_diep)
        self.ma_http = int(ma_http)
        self.ma_loi = str(ma_loi or "COMMERCE_ERROR").strip()
        self.thong_diep = str(thong_diep or self.ma_loi).strip()
        self.trang_thai_giao_dich = (
            trang_thai_giao_dich
            if trang_thai_giao_dich in kiem_soat_giao_dich.TRANG_THAI_GIAO_DICH
            else "tu_choi_hoac_loi"
        )
        self.chi_tiet: dict[str, Any] = dict(chi_tiet or {})

    def sang_dict(self) -> dict[str, Any]:
        return {
            "ok": False,
            "ma_http": self.ma_http,
            "ma_loi": self.ma_loi,
            "thong_diep": self.thong_diep,
            "trang_thai_giao_dich": self.trang_thai_giao_dich,
            "chi_tiet": dict(self.chi_tiet),
        }


# ==============================================================================
# Hạ tầng giao dịch PostgreSQL ngắn & chốt cấm giữ TX qua HTTP (D-02 / TI-F01)
# ==============================================================================


@asynccontextmanager
async def _giao_dich_pg_ngan():
    """Mở một giao dịch PostgreSQL ngắn từ pool và nhả kết nối ngay khi ra khỏi khối."""
    muc_truoc = _SO_GIAO_DICH_PG_DANG_MO.get()
    tok = _SO_GIAO_DICH_PG_DANG_MO.set(muc_truoc + 1)
    try:
        async with db.pool().acquire() as conn:
            async with conn.transaction():
                yield conn
    finally:
        _SO_GIAO_DICH_PG_DANG_MO.reset(tok)


def khang_dinh_khong_giu_pg_tx_qua_http(ngu_canh: str) -> None:
    """Nổ ngay nếu có bất kỳ giao dịch PostgreSQL nào đang mở khi chuẩn bị gọi HTTP."""
    dang_mo = _SO_GIAO_DICH_PG_DANG_MO.get()
    if dang_mo > 0:
        raise RuntimeError(
            f"VI_PHAM_KIEN_TRUC_D02: Đang giữ {dang_mo} giao dịch PostgreSQL mở khi gọi HTTP ({ngu_canh})."
        )


def so_giao_dich_pg_dang_mo_trong_task() -> int:
    """Cho phép kiểm thử xác minh độ sâu giao dịch PG tại đúng thời điểm gọi HTTP."""
    return _SO_GIAO_DICH_PG_DANG_MO.get()


class _KhoOutboxCungKetNoi:
    """Bọc `PostgresOutboundTransaction` bằng savepoint trên cùng kết nối PG TX 2.

    Nhờ đó việc cập nhật `orders` projection, đánh dấu `commerce_commands = 'succeeded'`
    và ghi `messages` + `outbox_jobs` cho `DH-29` diễn ra NGUYÊN TỬ trong cùng một giao
    dịch PostgreSQL ngắn: backend có sập ngay sau commit cũng không bao giờ rơi mất ý định
    thông báo hay lệch giữa kết quả đơn và hàng đợi gửi tin.
    """

    def __init__(self, conn: Any) -> None:
        self._conn = conn

    @asynccontextmanager
    async def transaction(self):
        async with self._conn.transaction():
            yield PostgresOutboundTransaction(self._conn)


# ==============================================================================
# Helpers chuẩn hóa định danh, kiểm quyền RBAC, phạm vi kênh & chống giả mạo
# ==============================================================================


def _ep_uuid(gia_tri: Any, *, ten_truong: str) -> UUID:
    if isinstance(gia_tri, UUID):
        return gia_tri
    try:
        return UUID(str(gia_tri).strip())
    except (TypeError, ValueError) as exc:
        raise LoiNghiepVuThuongMai(
            422,
            f"INVALID_{ten_truong.upper()}",
            f"Trường '{ten_truong}' không phải UUID hợp lệ.",
        ) from exc


def _sinh_ma_don_b1() -> str:
    """Sinh mã đơn CSKH ổn định theo múi giờ `Asia/Ho_Chi_Minh` (`DH-YYMMDD-XXXXXX`)."""
    ngay = datetime.now(MUI_GIO_VN).strftime("%y%m%d")
    duoi = secrets.token_hex(3).upper()
    return f"DH-{ngay}-{duoi}"


def _sinh_quote_token() -> str:
    return f"qt_{secrets.token_hex(16)}"


def _ten_nguoi_thuc_hien(nguoi: Mapping[str, Any] | None, *, caller_type: str) -> str:
    if caller_type == "ai_tool":
        return "agent"
    if caller_type in ("worker", "system"):
        return str((nguoi or {}).get("worker_id") or caller_type)
    if not nguoi:
        return "unknown"
    return str(nguoi.get("ten_dang_nhap") or nguoi.get("id") or "staff").strip()


def _chan_co_xac_nhan_khong_tin_cay(
    du_lieu_tho: Mapping[str, Any] | None,
    *,
    ngu_canh: str,
) -> None:
    """Từ chối mọi cờ xác nhận boolean do LLM/client tự truyền thay cho bằng chứng thật (`PG0-04`)."""
    if not isinstance(du_lieu_tho, Mapping):
        return
    for k, v in du_lieu_tho.items():
        khoa = str(k or "").strip().lower()
        if khoa in _KHOA_XAC_NHAN_CAM_TU_CLIENT and v not in (None, False, ""):
            raise LoiNghiepVuThuongMai(
                422,
                "UNTRUSTED_CONFIRMATION_BOOLEAN_REJECTED",
                f"Từ chối cờ xác nhận không tin cậy '{k}' khi {ngu_canh}; "
                "bắt buộc đối chiếu bằng chứng xác nhận phía máy chủ.",
                chi_tiet={"truong_vi_pham": str(k), "ngu_canh": ngu_canh},
            )


def _chan_contact_id_tu_llm(
    *,
    caller_type: str,
    untrusted_contact_id: Any = None,
    raw_args: Mapping[str, Any] | None = None,
) -> None:
    """Cấm tuyệt đối LLM tự cung cấp `contact_id` (`PG0-04`, `OI-04b`)."""
    if caller_type != "ai_tool":
        return
    co_truyen = untrusted_contact_id not in (None, "")
    if not co_truyen and isinstance(raw_args, Mapping):
        for k in ("contact_id", "cskh_contact_id", "customer_id", "khach_id"):
            if raw_args.get(k) not in (None, ""):
                co_truyen = True
                break
    if co_truyen:
        raise LoiNghiepVuThuongMai(
            422,
            "UNTRUSTED_LLM_CONTACT_ID",
            "Luồng AI tuyệt đối không nhận contact_id từ LLM; danh tính khách luôn phân giải từ hội thoại trên máy chủ.",
        )


async def lay_nguon_erpnext_v2(adapter: Any = None) -> Any:
    """Trả về Adapter ERPNext v2 có thẩm quyền; cấm fallback sang `catalog.json` (`INV-18`)."""
    if adapter is not None:
        if not hasattr(adapter, "quote_order") or not hasattr(adapter, "confirm_sales_order_atomic"):
            raise LoiNghiepVuThuongMai(
                503,
                "LEGACY_CATALOG_FALLBACK_FORBIDDEN",
                "Adapter được truyền không hỗ trợ giao thức thương mại v2 của ERPNext (cấm fallback catalog.json).",
            )
        return adapter

    khang_dinh_khong_giu_pg_tx_qua_http("đồng bộ cấu hình kết nối ERPNext")
    await nha_may.dong_bo_neu_can()
    if (settings.erp_loai or "tep").strip().lower() != "erpnext":
        raise LoiNghiepVuThuongMai(
            503,
            "LEGACY_CATALOG_FALLBACK_FORBIDDEN",
            "Luồng giao dịch thương mại B1-Lean bắt buộc kết nối ERPNext; không fallback sang catalog.json.",
        )
    nguon = nha_may.tao_nguon()
    if not hasattr(nguon, "quote_order"):
        raise LoiNghiepVuThuongMai(
            503,
            "LEGACY_CATALOG_FALLBACK_FORBIDDEN",
            "Nguồn ERP hiện hành không hỗ trợ RPC cskh_commerce.",
        )
    return nguon


def _kiem_quyen_nhan_vien(
    nguoi: Mapping[str, Any] | None,
    quyen_chap_nhan: Sequence[str],
    *,
    hanh_dong_mo_ta: str,
) -> UUID:
    """Chốt RBAC fail-closed cho nhân viên: kiểm tra phiên hợp lệ, chưa khóa và có quyền yêu cầu."""
    if not isinstance(nguoi, Mapping) or not nguoi.get("id"):
        raise LoiNghiepVuThuongMai(
            401,
            "AUTHENTICATION_REQUIRED",
            f"Yêu cầu đăng nhập nhân viên hợp lệ để {hanh_dong_mo_ta}.",
        )
    if bool(nguoi.get("khoa")):
        raise LoiNghiepVuThuongMai(
            403,
            "ACCOUNT_LOCKED",
            "Tài khoản nhân viên đã bị khóa, không được thực hiện giao dịch.",
        )
    uid = _ep_uuid(nguoi["id"], ten_truong="nguoi_id")
    if not any(duoc_phep(dict(nguoi), q) for q in quyen_chap_nhan):
        raise LoiNghiepVuThuongMai(
            403,
            "PERMISSION_DENIED",
            f"Tài khoản thiếu quyền ({' hoặc '.join(quyen_chap_nhan)}) để {hanh_dong_mo_ta}.",
            chi_tiet={"quyen_yeu_cau": list(quyen_chap_nhan)},
        )
    return uid


async def _phan_giai_ngu_canh_hoi_thoai_va_khach(
    conn: Any,
    *,
    conversation_id: UUID | None,
    contact_id: UUID | None,
    caller_type: str,
    nguoi: Mapping[str, Any] | None,
    bo_qua_pham_vi_khach_truc_tiep: bool = False,
) -> dict[str, Any]:
    """Đọc và kiểm tra phạm vi kênh, loại trừ `phong_thu`/nhóm Zalo và phân giải `contact_id` tin cậy."""
    if caller_type == "ai_tool" and conversation_id is None:
        raise LoiNghiepVuThuongMai(
            422,
            "CONVERSATION_REQUIRED_FOR_AI",
            "Mọi thao tác thương mại từ AI bắt buộc gắn với hội thoại khách hàng hợp lệ.",
        )

    conv_row: dict[str, Any] | None = None
    if conversation_id is not None:
        r_cv = await conn.fetchrow(
            f"""
            SELECT cv.id, cv.account_id, cv.channel, cv.nen_tang, cv.external_id,
                   cv.thread_type, cv.contact_id, cv.customer_name, cv.customer_ref,
                   ca.channel AS acc_channel
            FROM conversations cv
            LEFT JOIN channel_accounts ca ON ca.id = cv.account_id
            WHERE cv.id = $1
              AND {sql_khong_phai_hoi_thoai_phong_thu("cv")}
            """,
            conversation_id,
        )
        if r_cv is None:
            raise LoiNghiepVuThuongMai(
                404,
                "CONVERSATION_NOT_FOUND_OR_SANDBOX",
                "Không tìm thấy hội thoại khách hàng hợp lệ (hoặc thuộc Phòng thử bị loại trừ).",
            )
        conv_row = dict(r_cv)
        if (
            conv_row.get("thread_type") == THREAD_NHOM
            or str(conv_row.get("external_id") or "").startswith(TIEN_TO_NHOM)
        ):
            raise LoiNghiepVuThuongMai(
                422,
                "GROUP_CONVERSATION_FORBIDDEN",
                "Không thực hiện giao dịch đơn hàng trên hội thoại nhóm.",
            )

        if caller_type == "staff":
            uid = _ep_uuid((nguoi or {})["id"], ten_truong="nguoi_id")
            xem_tat_ca = any(
                duoc_phep(dict(nguoi or {}), q)
                for q in ("hoi_thoai.xem_tat_ca", "khach.xem_tat_ca")
            )
            if not xem_tat_ca:
                thuoc_kenh = await conn.fetchval(
                    """
                    SELECT 1 FROM account_memberships
                    WHERE account_id = $1 AND user_id = $2
                    """,
                    conv_row["account_id"],
                    uid,
                )
                if not thuoc_kenh:
                    # Trả 404 theo chuẩn chống dò quét phạm vi kênh của hệ thống (WP-CM-01b).
                    raise LoiNghiepVuThuongMai(
                        404,
                        "OUT_OF_CHANNEL_SCOPE",
                        "Không tìm thấy hội thoại trong phạm vi kênh được phân công.",
                    )

    resolved_contact_id: UUID | None = None
    if conv_row is not None and conv_row.get("contact_id") is not None:
        resolved_contact_id = UUID(str(conv_row["contact_id"]))
        if contact_id is not None and contact_id != resolved_contact_id:
            raise LoiNghiepVuThuongMai(
                409,
                "CONTACT_CONVERSATION_MISMATCH",
                "Hồ sơ khách hàng truyền vào không khớp khách hàng của hội thoại.",
            )
    elif contact_id is not None and caller_type != "ai_tool":
        resolved_contact_id = contact_id

    if resolved_contact_id is None and conv_row is not None and conv_row.get("account_id") and conv_row.get("external_id"):
        cp_cid = await conn.fetchval(
            """
            SELECT contact_id FROM contact_points
            WHERE channel_account_id = $1 AND external_user_id = $2
            LIMIT 1
            """,
            conv_row["account_id"],
            str(conv_row["external_id"]),
        )
        if cp_cid is not None:
            resolved_contact_id = UUID(str(cp_cid))

    if resolved_contact_id is None:
        raise LoiNghiepVuThuongMai(
            422,
            "CONTACT_IDENTITY_REQUIRED",
            "Chưa xác định được hồ sơ khách hàng (contact_id) hợp lệ cho giao dịch thương mại.",
        )

    ct_row = await conn.fetchrow(
        f"SELECT id, display_name, phone, status, merged_into, profile, "
        f"{sql_la_nhom('contacts')} AS la_nhom "
        f"FROM contacts WHERE id = $1",
        resolved_contact_id,
    )
    if ct_row is not None and str(ct_row.get("status") or "") == "merged" and ct_row.get("merged_into") is not None:
        resolved_contact_id = UUID(str(ct_row["merged_into"]))
        ct_row = await conn.fetchrow(
            f"SELECT id, display_name, phone, status, merged_into, profile, "
            f"{sql_la_nhom('contacts')} AS la_nhom "
            f"FROM contacts WHERE id = $1",
            resolved_contact_id,
        )
    if ct_row is None or str(ct_row.get("status") or "") in ("deleted", "merged"):
        raise LoiNghiepVuThuongMai(
            404,
            "CONTACT_NOT_FOUND",
            "Không tìm thấy hồ sơ khách hàng đang hoạt động.",
        )
    if bool(ct_row.get("la_nhom")):
        raise LoiNghiepVuThuongMai(
            422,
            "GROUP_CONVERSATION_FORBIDDEN",
            "Hồ sơ này thuộc hội thoại nhóm, không phải khách hàng cá nhân.",
        )

    # Kiểm phạm vi khách hàng khi tạo mới báo giá trực tiếp theo hồ sơ khách (`target_order_id IS NULL`).
    # Với báo giá / đơn trực tiếp đã tồn tại (`bo_qua_pham_vi_khach_truc_tiep=True`), nhân viên trong ca có quyền
    # nghiệp vụ phù hợp được tiếp tục xử lý mà không phụ thuộc `account_memberships` của người tạo (`F-02`).
    if conv_row is None and caller_type == "staff" and not bo_qua_pham_vi_khach_truc_tiep:
        uid = _ep_uuid((nguoi or {})["id"], ten_truong="nguoi_id")
        xem_tat_ca_kh = any(
            duoc_phep(dict(nguoi or {}), q)
            for q in ("khach.xem_tat_ca", "hoi_thoai.xem_tat_ca")
        )
        if not xem_tat_ca_kh:
            co_pham_vi_kh = await conn.fetchval(
                """
                SELECT 1
                FROM contact_points cp
                JOIN account_memberships am
                  ON am.account_id = cp.channel_account_id AND am.user_id = $2
                WHERE cp.contact_id = $1
                LIMIT 1
                """,
                resolved_contact_id,
                uid,
            )
            if not co_pham_vi_kh:
                raise LoiNghiepVuThuongMai(
                    404,
                    "OUT_OF_CUSTOMER_SCOPE",
                    "Không tìm thấy khách hàng trong phạm vi kênh được phân công.",
                )

    if conv_row is not None:
        kenh_xac_dinh = xac_dinh_nen_tang(
            conv_row.get("nen_tang"),
            conv_row.get("acc_channel"),
            conv_row.get("channel"),
        )
        if kenh_xac_dinh is None:
            raise LoiNghiepVuThuongMai(
                422,
                "SANDBOX_CHANNEL_FORBIDDEN",
                "Không thực hiện giao dịch đơn hàng thật trên kênh Phòng thử.",
            )
        kenh = kenh_xac_dinh
    else:
        kenh = "noi_bo"

    return {
        "conversation_id": conv_row["id"] if conv_row is not None else None,
        "account_id": conv_row["account_id"] if conv_row is not None else None,
        "channel": kenh or "khong_ro",
        "contact_id": resolved_contact_id,
        "contact_name": str(
            ct_row.get("display_name")
            or (conv_row.get("customer_name") if conv_row else "")
            or ""
        ).strip(),
        "contact_phone": str(ct_row.get("phone") or "").strip(),
    }


def nguoi_co_quyen_xem_tat_ca_don(nguoi: Mapping[str, Any] | None) -> bool:
    """Chính sách chuẩn duy nhất xác định người được phép xem đơn hàng toàn hệ thống
    (kể cả đơn trực tiếp `conversation_id IS NULL` chưa gắn phạm vi tài khoản kênh)."""
    return any(
        duoc_phep(dict(nguoi or {}), q)
        for q in ("khach.xem_tat_ca", "hoi_thoai.xem_tat_ca")
    )


def sql_dieu_kien_pham_vi_don(
    param_xem_tat_ca: str,
    param_user_id: str,
    *,
    alias_order: str = "o",
) -> str:
    """Mệnh đề SQL phạm vi đơn hàng dùng chung giữa module Đơn hàng (`WP-CM-08`) và Customer 360 (`WP-CM-04`).

    - Đơn trực tiếp không gắn hội thoại (`conversation_id IS NULL`): là đơn hàng nội bộ dùng chung,
      truy cập theo quyền nghiệp vụ được cấp (`don.doc`, `don.sua`, `don.huy`, `don.duyet`...), không áp `account_memberships`.
    - Đơn gắn hội thoại (`conversation_id IS NOT NULL`): nhân viên phải là thành viên `account_memberships`
      của tài khoản kênh hội thoại đó (trừ khi có `nguoi_co_quyen_xem_tat_ca_don`).
    """
    return f"""
    (
        {param_xem_tat_ca}::bool
        OR {alias_order}.conversation_id IS NULL
        OR EXISTS (
            SELECT 1
            FROM conversations cv_ord_scope
            JOIN account_memberships am_ord_scope
              ON am_ord_scope.account_id = cv_ord_scope.account_id
             AND am_ord_scope.user_id = {param_user_id}
            WHERE cv_ord_scope.id = {alias_order}.conversation_id
        )
    )
    """


async def _kiem_pham_vi_don_hien_hanh(
    conn: Any,
    order_id: UUID,
    *,
    caller_type: str,
    nguoi: Mapping[str, Any] | None,
    conversation_id_ngu_canh: UUID | None = None,
    khoa_dong: bool = False,
) -> dict[str, Any]:
    """Đọc đơn hàng kèm kiểm tra loại trừ `phong_thu`, phạm vi kênh cho đơn hội thoại và hội thoại AI."""
    hau_to_khoa = "FOR UPDATE" if khoa_dong else ""
    don = await conn.fetchrow(
        f"""
        SELECT o.*
        FROM orders o
        WHERE o.id = $1
          AND {sql_khong_phai_don_phong_thu("o")}
        {hau_to_khoa}
        """,
        order_id,
    )
    if don is None:
        raise LoiNghiepVuThuongMai(404, "ORDER_NOT_FOUND", "Không tìm thấy đơn hàng.")

    if caller_type == "ai_tool":
        if conversation_id_ngu_canh is None or don.get("conversation_id") != conversation_id_ngu_canh:
            raise LoiNghiepVuThuongMai(
                404,
                "CROSS_CONVERSATION_ORDER_BLOCKED",
                "Đơn hàng không thuộc hội thoại hiện hành của khách.",
            )
    elif caller_type == "staff":
        if don.get("conversation_id") is not None and not nguoi_co_quyen_xem_tat_ca_don(nguoi):
            uid = _ep_uuid((nguoi or {})["id"], ten_truong="nguoi_id")
            hop_le = bool(
                await conn.fetchval(
                    """
                    SELECT 1
                    FROM conversations cv
                    JOIN account_memberships am
                      ON am.account_id = cv.account_id AND am.user_id = $2
                    WHERE cv.id = $1
                    """,
                    don["conversation_id"],
                    uid,
                )
            )
            if not hop_le:
                raise LoiNghiepVuThuongMai(
                    404,
                    "OUT_OF_ORDER_SCOPE",
                    "Không tìm thấy đơn hàng trong phạm vi kênh được phân công.",
                )
    return dict(don)


def _chuan_hoa_gio_hang_dau_vao(
    items: Sequence[Mapping[str, Any]],
    *,
    default_warehouse: str = "",
) -> list[dict[str, Any]]:
    """Chuẩn hóa giỏ hàng (`item_code`/`ma`, `qty`/`so_luong`, `warehouse`) và gộp dòng trùng `(item_code, warehouse)`."""
    if not isinstance(items, Sequence) or isinstance(items, (str, bytes)) or len(items) == 0:
        raise LoiNghiepVuThuongMai(422, "EMPTY_CART", "Danh sách sản phẩm không được để trống.")

    chan_tham_so_gia_uu_dai_khong_tin_cay({"items": list(items)}, ngu_canh="chuẩn hóa giỏ hàng")

    gop: dict[tuple[str, str], int] = {}
    thu_tu: list[tuple[str, str]] = []
    for idx, raw in enumerate(items, start=1):
        if not isinstance(raw, Mapping):
            raise LoiNghiepVuThuongMai(422, "INVALID_CART_LINE", f"Dòng sản phẩm thứ {idx} không hợp lệ.")
        _chan_co_xac_nhan_khong_tin_cay(raw, ngu_canh=f"dòng sản phẩm thứ {idx}")
        ma = str(raw.get("item_code") or raw.get("ma") or "").strip()
        if not ma:
            raise LoiNghiepVuThuongMai(422, "MISSING_ITEM_CODE", f"Dòng sản phẩm thứ {idx} thiếu mã SKU.")
        sl_raw = raw.get("qty") if raw.get("qty") is not None else raw.get("so_luong")
        if isinstance(sl_raw, bool) or sl_raw is None:
            raise LoiNghiepVuThuongMai(422, "INVALID_ITEM_QTY", f"Số lượng của '{ma}' không hợp lệ.")
        try:
            dec_sl = Decimal(str(sl_raw))
        except Exception as exc:  # noqa: BLE001
            raise LoiNghiepVuThuongMai(422, "INVALID_ITEM_QTY", f"Số lượng của '{ma}' không hợp lệ.") from exc
        if dec_sl <= 0 or dec_sl != dec_sl.to_integral_value() or int(dec_sl) > 9999:
            raise LoiNghiepVuThuongMai(
                422,
                "INVALID_ITEM_QTY",
                f"Số lượng của '{ma}' phải là số nguyên dương từ 1 đến 9999.",
            )
        wh = str(raw.get("warehouse") or default_warehouse or "").strip()
        cap = (ma, wh)
        if cap not in gop:
            gop[cap] = int(dec_sl)
            thu_tu.append(cap)
        else:
            tong_moi = gop[cap] + int(dec_sl)
            if tong_moi > 9999:
                raise LoiNghiepVuThuongMai(
                    422,
                    "INVALID_ITEM_QTY",
                    f"Tổng số lượng của '{ma}' vượt ngưỡng 9999.",
                )
            gop[cap] = tong_moi

    ket_qua: list[dict[str, Any]] = []
    for ma, wh in thu_tu:
        dong: dict[str, Any] = {"item_code": ma, "qty": gop[(ma, wh)]}
        if wh:
            dong["warehouse"] = wh
        ket_qua.append(dong)
    return ket_qua


def _tinh_van_tay_gio_bao_gia(
    *,
    contact_id: UUID,
    target_order_id: UUID | None,
    items: Sequence[Mapping[str, Any]],
    voucher_code: str | None,
    shipping_fee_vnd: int,
    shipping_discount_vnd: int,
) -> str:
    sap_xep = sorted(
        (
            str(it.get("item_code") or ""),
            str(it.get("warehouse") or ""),
            int(it.get("qty") or 0),
        )
        for it in items
    )
    goc = {
        "contact_id": str(contact_id),
        "target_order_id": str(target_order_id) if target_order_id else None,
        "items": sap_xep,
        "voucher_code": (voucher_code or "").strip().upper() or None,
        "shipping_fee_vnd": int(shipping_fee_vnd),
        "shipping_discount_vnd": int(shipping_discount_vnd),
    }
    return hashlib.sha256(canonical_json_erp(goc).encode("utf-8")).hexdigest()


def van_tay_trang_thai_don(don: Mapping[str, Any]) -> str:
    """Tính vân tay trạng thái đơn hiện hành (`REUSE-01`) để phát hiện đơn đã đổi từ lúc tạo đề xuất."""
    items_raw = thao_tac_don._items_tu_json(don.get("items"))
    items_norm = sorted(
        (
            str(it.get("item_code") or it.get("ma") or ""),
            str(it.get("warehouse") or ""),
            int(it.get("qty") or it.get("so_luong") or 0),
            int(it.get("net_line_total_vnd") or it.get("thanh_tien") or 0),
        )
        for it in items_raw
    )
    anh = {
        "order_id": str(don["id"]),
        "ma_don": str(don.get("ma_don") or ""),
        "erp_ma_don": str(don.get("erp_ma_don") or ""),
        "erp_order_revision": int(don.get("erp_order_revision") or 0),
        "trang_thai_thuong_mai": str(don.get("trang_thai_thuong_mai") or ""),
        "trang_thai_giu_hang": str(don.get("trang_thai_giu_hang") or ""),
        "trang_thai_van_chuyen": str(don.get("trang_thai_van_chuyen") or ""),
        "applied_voucher_code": str(don.get("applied_voucher_code") or ""),
        "payable_total_vnd": int(don.get("payable_total_vnd") or 0),
        "khach_ten": str(don.get("khach_ten") or ""),
        "khach_sdt": str(don.get("khach_sdt") or ""),
        "khach_dia_chi": str(don.get("khach_dia_chi") or ""),
        "items": items_norm,
    }
    return hashlib.sha256(canonical_json_erp(anh).encode("utf-8")).hexdigest()


async def _khoa_tu_van_don_trong_tx(conn: Any, order_id: UUID) -> None:
    """Khóa tư vấn theo `order_id` trong phạm vi giao dịch PG ngắn (`REUSE-02`).

    Chỉ dùng để tuần tự hóa các thao tác đồng thời ngay tại bước ghi `commerce_commands`
    trong vài mili-giây; tuyệt đối không giữ qua HTTP và không thay thế `expected_revision`
    hay `tabCSKH Idempotency Key`.
    """
    await conn.execute(
        "SELECT pg_advisory_xact_lock(hashtextextended($1::text, 202607))",
        f"commerce_order:{order_id}",
    )


async def _khoa_va_kiem_dong_bo_danh_tinh_voucher_trong_tx(
    conn: Any,
    *,
    contact_id: UUID | None,
) -> None:
    """Khóa `contacts` ĐẦU TIÊN trong PG TX 1 trước khi ghi `commerce_commands` (`PG0-03`, `INV-05`).

    - Tuần tự hóa an toàn (0 deadlock) với `IdentityService.merge_contacts`/`unmerge_contact` vốn cũng khóa `contacts` đầu tiên.
    - Nếu hồ sơ khách hàng vừa bị gộp/xóa giữa bước kiểm giá HTTP và bước claim lệnh -> trả `409` yêu cầu báo giá lại trên hồ sơ mới.
    - Nếu cụm hồ sơ khách hàng đang có bản ghi `contact_merges.voucher_sync_status IN ('pending', 'failed')`
      (do gộp/tách đồng thời chưa đồng bộ xong sổ cái voucher với ERPNext) -> chặn fail-closed `503 VOUCHER_MERGE_SYNC_PENDING`.
    """
    if contact_id is None:
        return
    from agent.core import kho  # noqa: PLC0415

    c_row = await conn.fetchrow(
        "SELECT id, status, merged_into FROM contacts WHERE id = $1 FOR UPDATE",
        contact_id,
    )
    if c_row is None or str(c_row["status"]) != "active":
        raise LoiNghiepVuThuongMai(
            409,
            "CONTACT_IDENTITY_CHANGED_RETRY_REQUIRED",
            "Hồ sơ khách hàng vừa thay đổi trạng thái định danh (gộp/xóa) trong lúc xác nhận đơn; "
            "vui lòng tạo lại báo giá trên hồ sơ hiện hành để bảo đảm đúng hạn mức khách hàng.",
        )
    co_cot = await conn.fetchval(
        "SELECT 1 FROM information_schema.columns "
        "WHERE table_name = 'contact_merges' AND column_name = 'voucher_sync_status'"
    )
    if not co_cot or not kho.la_che_do_single_sor_erpnext():
        return
    treo = await conn.fetchrow(
        """
        WITH RECURSIVE related_contacts AS (
            SELECT $1::uuid AS cid, 0 AS depth
            UNION
            SELECT c.id, rc.depth + 1
            FROM contacts c
            JOIN related_contacts rc ON c.merged_into = rc.cid
            WHERE rc.depth < 16
        )
        SELECT m.id
        FROM contact_merges m
        WHERE m.voucher_sync_status IN ('pending', 'failed')
          AND (
              m.source_contact_id IN (SELECT cid FROM related_contacts)
              OR m.target_contact_id IN (SELECT cid FROM related_contacts)
          )
        LIMIT 1
        """,
        contact_id,
    )
    if treo is not None:
        raise LoiNghiepVuThuongMai(
            503,
            "VOUCHER_MERGE_SYNC_PENDING",
            f"Sổ cái hạn mức voucher của lịch sử gộp/tách khách ({treo['id']}) chưa đồng bộ xong sang ERPNext; "
            "tạm chặn giao dịch để bảo vệ hạn mức voucher theo khách hàng (PG0-03).",
        )


def _chuyen_loi_erp_sang_nghiep_vu(exc: LoiPhanLoaiERP) -> LoiNghiepVuThuongMai:
    mac_dinh = 503 if isinstance(exc, (LoiKetNoiHoacHeThongERP, LoiChuaXacDinhKetQuaERP)) else 422
    status = int(exc.http_status or mac_dinh)
    if status < 400 or status >= 600:
        status = 502
    tt_gd = exc.sang_trang_thai_giao_dich()
    return LoiNghiepVuThuongMai(
        status,
        exc.ma_loi,
        exc.thong_diep,
        trang_thai_giao_dich=tt_gd,
        chi_tiet=exc.sang_dict(),
    )


def _tinh_trang_thai_thanh_toan(so_tien_da_thu: int, payable_total_vnd: int) -> str:
    da_thu = int(so_tien_da_thu or 0)
    phai_thu = int(payable_total_vnd or 0)
    if da_thu <= 0:
        return "chua_thanh_toan"
    if phai_thu > 0 and da_thu < phai_thu:
        return "thanh_toan_mot_phan"
    return "da_thanh_toan"


def _dong_items_json_tu_quote(quote_items: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Dựng mảng `orders.items` tương thích cả trường cũ (`ma`, `so_luong`, `gia`, `thanh_tien`) lẫn v2."""
    out: list[dict[str, Any]] = []
    for it in quote_items:
        qty = int(Decimal(str(it["qty"])))
        gia_goc = int(it["price_list_rate_vnd"])
        thanh_tien_rong = int(it["net_line_total_vnd"])
        out.append(
            {
                "ma": str(it["item_code"]),
                "item_code": str(it["item_code"]),
                "ten": str(it.get("item_name") or it["item_code"]),
                "warehouse": str(it["warehouse"]),
                "so_luong": qty,
                "qty": qty,
                "gia": gia_goc,
                "price_list_rate_vnd": gia_goc,
                "line_promo_discount_vnd": int(it.get("line_promo_discount_vnd") or 0),
                "allocated_order_discount_vnd": int(it.get("allocated_order_discount_vnd") or 0),
                "thanh_tien": thanh_tien_rong,
                "net_line_total_vnd": thanh_tien_rong,
                "erp_rate_6dp": float(it.get("erp_rate_6dp") or gia_goc),
                "erp_discount_amount_6dp": float(it.get("erp_discount_amount_6dp") or 0.0),
            }
        )
    return out


async def _dong_bo_bang_order_items_trong_tx(
    conn: Any,
    *,
    order_id: UUID,
    quote_items: Sequence[Mapping[str, Any]],
    revision_no: int,
) -> None:
    await conn.execute("DELETE FROM order_items WHERE order_id = $1", order_id)
    for idx, it in enumerate(quote_items, start=1):
        await conn.execute(
            """
            INSERT INTO order_items (
                order_id, line_no, item_code, item_name, warehouse, qty,
                price_list_rate_vnd, line_promo_discount_vnd, allocated_order_discount_vnd,
                net_line_total_vnd, erp_rate_6dp, erp_discount_amount_6dp, revision_no
            ) VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,$13)
            """,
            order_id,
            idx,
            str(it["item_code"]),
            str(it.get("item_name") or it["item_code"]),
            str(it["warehouse"]),
            Decimal(str(it["qty"])),
            int(it["price_list_rate_vnd"]),
            int(it.get("line_promo_discount_vnd") or 0),
            int(it.get("allocated_order_discount_vnd") or 0),
            int(it["net_line_total_vnd"]),
            Decimal(str(it.get("erp_rate_6dp") or it["price_list_rate_vnd"])),
            Decimal(str(it.get("erp_discount_amount_6dp") or 0)),
            int(revision_no),
        )


async def _kiem_ranh_gioi_truoc_ban_giao_trong_tx(
    conn: Any,
    don: Mapping[str, Any],
    *,
    hanh_dong: str,
    cho_phep_huy_van_don_hoat_dong: bool = False,
) -> dict[str, Any]:
    """Kiểm soát chặt ranh giới trước bàn giao & vận đơn (`OPEN-09`, `INV-08`, `D-07`, `D-1`).

    Trả về ngữ cảnh vận đơn chuẩn để truyền sang RPC `cskh_commerce` đối chiếu lớp thứ hai.
    Khi `cho_phep_huy_van_don_hoat_dong=True` (luồng hủy đơn theo D-1), nếu đơn có vận đơn
    trước bàn giao chưa hủy thì trả kèm thông tin để gọi hủy vận đơn phía hãng trước khi hủy ERPNext.
    """
    tt_tm = str(don.get("trang_thai_thuong_mai") or "")
    tt_gh = str(don.get("trang_thai_giu_hang") or "")
    tt_vc = str(don.get("trang_thai_van_chuyen") or "")
    tt_db = str(don.get("trang_thai_dong_bo") or "")

    if (
        tt_tm in ("da_ban_giao", "hoan_tat")
        or tt_gh == "da_xuat_kho"
        or bool(str(don.get("erp_delivery_note") or "").strip())
        or don.get("van_don_da_lay_hang") is True
        or str(don.get("trang_thai_giao_hang") or "").strip().lower()
        in {"picked", "delivering", "delivered", "returning", "returned"}
        or tt_vc in {"da_ban_giao_hang", "dang_giao", "giao_thanh_cong", "giao_that_bai", "dang_hoan", "da_hoan"}
    ):
        raise LoiNghiepVuThuongMai(
            409,
            "ALREADY_HANDED_OFF",
            f"Đơn hàng {don['ma_don']} đã bàn giao vận chuyển / xuất kho, không thể {hanh_dong} trực tiếp (OPEN-09).",
            chi_tiet={"erp_delivery_note": don.get("erp_delivery_note")},
        )

    if tt_gh == "cho_xuat_kho_ban_giao":
        raise LoiNghiepVuThuongMai(
            409,
            "HANDOFF_PENDING_RECONCILIATION_BLOCKED",
            f"Đơn hàng {don['ma_don']} đang chờ đối soát xuất kho bàn giao (handoff_pending_stock_out), "
            f"không được {hanh_dong} cho tới khi đối soát xong.",
        )

    if tt_db in ("dang_xu_ly", "chua_ro_ket_qua", "cho_doi_soat", "can_xu_ly_thu_cong"):
        raise LoiNghiepVuThuongMai(
            409,
            "ORDER_COMMAND_RECONCILE_PENDING",
            f"Đơn hàng {don['ma_don']} đang có giao dịch đồng bộ chưa ngã ngũ ({tt_db}), "
            f"không thể {hanh_dong} chồng lấn.",
        )

    yc_vd = await conn.fetchrow(
        "SELECT id, provider, trang_thai, trang_thai_truoc_huy, ma_van_don FROM shipping_waybill_requests WHERE order_id = $1 FOR SHARE",
        don["id"],
    )
    tt_yc_vd = str((yc_vd or {}).get("trang_thai") or "").strip().lower()
    chan_treo_van_don = tt_yc_vd in {"sending", "unknown_timeout", "reconciling", "manual_required"}
    if not cho_phep_huy_van_don_hoat_dong:
        chan_treo_van_don = chan_treo_van_don or tt_yc_vd == "cancel_pending" or tt_vc == "cho_doi_soat_van_don"
    elif tt_vc == "cho_doi_soat_van_don" and tt_yc_vd != "cancel_pending":
        chan_treo_van_don = True

    if chan_treo_van_don:
        raise LoiNghiepVuThuongMai(
            409,
            "WAYBILL_STATUS_UNCERTAIN",
            f"Trạng thái vận đơn của đơn {don['ma_don']} đang chưa xác định ({tt_yc_vd or tt_vc}); "
            "cần đối soát vận đơn trước khi sửa hoặc hủy đơn.",
        )

    ma_vd = str(don.get("ma_van_don") or (yc_vd or {}).get("ma_van_don") or "").strip()
    tt_giao = str(don.get("trang_thai_giao_hang") or "").strip().lower()
    co_van_don_dang_hoat_dong = bool(
        (ma_vd and tt_giao not in {"cancelled", "cancel", "failed_create"} and tt_vc != "da_huy_van_don")
        or tt_vc == "cho_lay_hang"
        or tt_yc_vd == "cancel_pending"
    )
    if co_van_don_dang_hoat_dong:
        if not cho_phep_huy_van_don_hoat_dong:
            raise LoiNghiepVuThuongMai(
                409,
                "ACTIVE_WAYBILL_MUST_BE_CANCELLED_FIRST",
                f"Đơn hàng {don['ma_don']} đang có vận đơn hoạt động ({ma_vd or 'chờ lấy hàng'}); "
                "phải hủy vận đơn trước bàn giao trước khi sửa hoặc hủy đơn.",
                chi_tiet={"ma_van_don": ma_vd or None},
            )
        return {
            "waybill_status": tt_giao or "ready_to_pick",
            "tracking_number": ma_vd,
            "has_active_waybill": True,
            "provider_code": str((yc_vd or {}).get("provider") or don.get("don_vi_van_chuyen") or "").strip().lower(),
            "waybill_request_id": (yc_vd or {}).get("id"),
            "waybill_req_status": tt_yc_vd,
            "trang_thai_truoc_huy": str((yc_vd or {}).get("trang_thai_truoc_huy") or ""),
            "stock_out_status": "not_started",
            "reconcile_pending": False,
        }

    return {
        "waybill_status": tt_giao or ("cancelled" if ma_vd else ""),
        "tracking_number": ma_vd,
        "has_active_waybill": False,
        "stock_out_status": "not_started",
        "reconcile_pending": False,
    }


def _anh_chup_truoc_lenh(don: Mapping[str, Any]) -> dict[str, Any]:
    """Chụp đầy đủ trạng thái đơn trước khi phát lệnh để khôi phục chính xác nếu ERPNext rollback (`D-07`)."""
    return {
        "trang_thai": don.get("trang_thai"),
        "trang_thai_phe_duyet": don.get("trang_thai_phe_duyet"),
        "trang_thai_thuong_mai": don.get("trang_thai_thuong_mai"),
        "trang_thai_giu_hang": don.get("trang_thai_giu_hang"),
        "trang_thai_van_chuyen": don.get("trang_thai_van_chuyen"),
        "trang_thai_thanh_toan": don.get("trang_thai_thanh_toan"),
        "trang_thai_doi_tra": don.get("trang_thai_doi_tra"),
        "trang_thai_hoan_tien": don.get("trang_thai_hoan_tien"),
        "trang_thai_dong_bo": don.get("trang_thai_dong_bo"),
        "erp_ma_don": don.get("erp_ma_don"),
        "erp_order_revision": int(don.get("erp_order_revision") or 0),
        "erp_delivery_note": don.get("erp_delivery_note"),
        "handoff_evidence_ref": don.get("handoff_evidence_ref"),
        "handoff_verified_by": don.get("handoff_verified_by"),
    }


# ==============================================================================
# Thông báo DH-29 qua Outbox hiện có (tách khỏi BA-AI-06, chỉ phát khi đã xác thực)
# ==============================================================================


def _noi_dung_thong_bao_dh29(
    *,
    command_type: str,
    ma_don: str,
    sales_order: str | None,
    delivery_note: str | None,
    payable_total_vnd: int,
    cancel_reason: str | None = None,
    erp_branch: str | None = None,
) -> str:
    tien_str = f"{int(payable_total_vnd):,}đ".replace(",", ".")
    if command_type == "confirm_order":
        return (
            f"[Thông báo đơn hàng {ma_don}] Đơn hàng của anh/chị đã được xác nhận thành công "
            f"(mã chứng từ {sales_order}, tổng thanh toán {tien_str})."
        )
    if command_type == "amend_order":
        if erp_branch == "shipping_info":
            return (
                f"[Thông báo đơn hàng {ma_don}] Thông tin nhận hàng của đơn {ma_don} "
                "đã được cập nhật thành công."
            )
        return (
            f"[Thông báo đơn hàng {ma_don}] Đơn hàng của anh/chị đã được cập nhật thành công "
            f"(chứng từ {sales_order}, tổng thanh toán mới {tien_str})."
        )
    if command_type == "cancel_order":
        ly_do_phu = f" Lý do: {cancel_reason}." if cancel_reason else ""
        return f"[Thông báo đơn hàng {ma_don}] Đơn hàng {ma_don} đã được hủy theo yêu cầu.{ly_do_phu}"
    if command_type == "deliver_order":
        return (
            f"[Thông báo đơn hàng {ma_don}] Kiện hàng của đơn {ma_don} "
            f"(phiếu xuất {delivery_note}) đã được bàn giao cho đơn vị vận chuyển."
        )
    return f"[Thông báo đơn hàng {ma_don}] Trạng thái đơn hàng đã được cập nhật."


async def _xep_hang_thong_bao_dh29_trong_tx(
    conn: Any,
    *,
    conversation_id: UUID | None,
    order_id: UUID,
    ma_don: str,
    command_type: str,
    erp_revision: int,
    sales_order: str | None,
    delivery_note: str | None,
    payable_total_vnd: int,
    cancel_reason: str | None = None,
    erp_branch: str | None = None,
) -> tuple[str, UUID | None]:
    """Xếp hàng thông báo giao dịch `DH-29` vào `outbox_jobs` trong CÙNG PG TX 2 xác thực.

    - Khóa chống trùng tất định: `dh29:<order_id>:<command_type>:r<erp_revision>`.
    - Tái sử dụng `OutboundService` + `PostgresOutboundTransaction` qua savepoint để
      không gửi tin thật trong quá trình test (worker `outbox_loop` tách rời) và tự động
      chặn hội thoại nhóm / hội thoại không hợp lệ mà không làm cuộn lại kết quả đơn.
    - Tách hoàn toàn khỏi `BA-AI-06` (không gọi LLM sinh lời thoại, chỉ ghi nhận thông báo
      giao dịch chuẩn hóa gắn mã tham chiếu thật).
    """
    idem_key = f"dh29:{order_id}:{command_type}:r{int(erp_revision)}"
    if conversation_id is None:
        return idem_key, None, "skipped_no_conversation"

    cv_hop_le = await conn.fetchrow(
        f"""
        SELECT cv.id, cv.account_id, cv.thread_type, cv.external_id
        FROM conversations cv
        WHERE cv.id = $1
          AND {sql_khong_phai_hoi_thoai_phong_thu("cv")}
        """,
        conversation_id,
    )
    if (
        cv_hop_le is None
        or cv_hop_le.get("account_id") is None
        or cv_hop_le.get("thread_type") == THREAD_NHOM
        or str(cv_hop_le.get("external_id") or "").startswith(TIEN_TO_NHOM)
    ):
        return idem_key, None, "skipped_unroutable_or_group"

    noi_dung = _noi_dung_thong_bao_dh29(
        command_type=command_type,
        ma_don=ma_don,
        sales_order=sales_order,
        delivery_note=delivery_note,
        payable_total_vnd=payable_total_vnd,
        cancel_reason=cancel_reason,
        erp_branch=erp_branch,
    )
    svc = OutboundService(_KhoOutboxCungKetNoi(conn))
    try:
        queued = await svc.queue_text(
            conversation_id=conversation_id,
            role="system",
            text=noi_dung,
            idempotency_key=idem_key,
            purpose="transactional",
        )
        return idem_key, queued.job_id, "queued"
    except (ConversationNotFound, OutboundBlocked):
        return idem_key, None, "skipped_unroutable_or_group"


# ==============================================================================
# Áp dụng kết quả xác thực / từ chối / chưa rõ cho `commerce_commands` (D-07)
# ==============================================================================


async def ap_dung_ket_qua_lenh_da_xac_thuc(
    conn: Any,
    *,
    cmd_id: UUID,
    erp_resp: Mapping[str, Any],
    expected_fencing_token: int | None = None,
) -> dict[str, Any]:
    """Cập nhật nguyên tử `orders` (8 trục `TB-02`), `order_items`, `order_erp_revisions`,
    `quote_snapshots`, `commerce_commands` và `outbox_jobs` (`DH-29`) trong PG TX 2 ngắn.

    Bảo vệ 2 lớp chống ghi đè sai (`D-07`):
    1. Kiểm tra `fencing_token == expected_fencing_token` để worker hết lease trả kết quả muộn
       bị chặn hoàn toàn.
    2. Kiểm tra đơn điệu `orders.erp_order_revision <= incoming_revision` để projection cũ
       không bao giờ làm lùi revision mới hơn trên bảng `orders`.
    """
    cmd = await conn.fetchrow("SELECT * FROM commerce_commands WHERE id = $1 FOR UPDATE", cmd_id)
    if cmd is None:
        raise LookupError(f"Không tìm thấy commerce_commands id={cmd_id}")

    if expected_fencing_token is not None and int(cmd["fencing_token"]) != int(expected_fencing_token):
        return {
            "fenced": True,
            "current_fencing_token": int(cmd["fencing_token"]),
            "expected_fencing_token": int(expected_fencing_token),
        }

    don = await conn.fetchrow("SELECT * FROM orders WHERE id = $1 FOR UPDATE", cmd["order_id"])
    if don is None:
        raise LookupError(f"Không tìm thấy orders id={cmd['order_id']}")

    if cmd["status"] == "succeeded":
        return {
            "fenced": False,
            "already_succeeded": True,
            "command": dict(cmd),
            "order": dict(don),
        }

    command_type = str(cmd["command_type"])
    cur_rev = int(don.get("erp_order_revision") or 0)
    incoming_rev = int(erp_resp.get("revision") or (cur_rev + 1))
    payload_goc = thao_tac_don._dict_tu_json(cmd.get("canonical_payload"))
    snap_truoc = thao_tac_don._dict_tu_json(cmd.get("order_snapshot_before"))

    erp_doc_type = "Delivery Note" if command_type == "deliver_order" else "Sales Order"
    erp_doc_name = str(
        erp_resp.get("delivery_note")
        or erp_resp.get("sales_order")
        or erp_resp.get("cancelled_sales_order")
        or don.get("erp_ma_don")
        or ""
    ).strip()
    erp_branch = str(erp_resp.get("branch") or "").strip() or None

    # Chốt chống lùi revision (Group C #11): nếu bảng `orders` đã ở revision cao hơn `incoming_rev`,
    # chỉ lưu lịch sử phiên bản không hoạt động và đánh dấu lệnh đã hoàn tất, KHÔNG ghi đè `orders`!
    if cur_rev > incoming_rev:
        await conn.execute(
            """
            INSERT INTO order_erp_revisions (
                order_id, cskh_order_id, revision_no, sales_order_name,
                previous_sales_order_name, delivery_note_name, action_type,
                erp_branch, is_active, quote_token, command_id, actor, reason
            ) VALUES ($1,$2,$3,$4,$5,$6,$7,$8,FALSE,$9,$10,$11,$12)
            ON CONFLICT (order_id, revision_no) DO NOTHING
            """,
            don["id"],
            str(cmd["cskh_order_id"]),
            incoming_rev,
            str(erp_resp.get("sales_order") or erp_resp.get("cancelled_sales_order") or don.get("erp_ma_don") or ""),
            erp_resp.get("previous_sales_order"),
            erp_resp.get("delivery_note"),
            _loai_revision_tu_lenh(command_type, erp_branch),
            erp_branch,
            cmd.get("quote_token"),
            cmd["id"],
            str(cmd["actor"]),
            "Ghi nhận lịch sử muộn (đã có revision mới hơn trên orders)",
        )
        cmd_sau_fence = await conn.fetchrow(
            """
            UPDATE commerce_commands
            SET status = 'succeeded',
                erp_doc_type = $2,
                erp_doc_name = $3,
                erp_revision = $4,
                erp_branch = $5,
                response_json = $6,
                lease_owner = NULL,
                lease_expires_at = NULL,
                completed_at = now(),
                updated_at = now()
            WHERE id = $1
            RETURNING *
            """,
            cmd["id"],
            erp_doc_type,
            erp_doc_name,
            incoming_rev,
            erp_branch,
            dict(erp_resp),
        )
        return {
            "fenced": False,
            "revision_guarded_noop": True,
            "current_revision": cur_rev,
            "incoming_revision": incoming_rev,
            "command": dict(cmd_sau_fence),
            "order": dict(don),
        }

    quote_obj = thao_tac_don._dict_tu_json(erp_resp.get("quote"))
    if not quote_obj and cmd.get("quote_token"):
        qs_row = await conn.fetchrow(
            "SELECT quote_payload_json FROM quote_snapshots WHERE quote_token = $1",
            cmd["quote_token"],
        )
        if qs_row is not None:
            quote_obj = thao_tac_don._dict_tu_json(qs_row["quote_payload_json"])

    sales_order_moi = str(
        erp_resp.get("sales_order")
        or erp_resp.get("cancelled_sales_order")
        or don.get("erp_ma_don")
        or ""
    ).strip()
    delivery_note_moi = str(erp_resp.get("delivery_note") or "").strip() or None
    da_thu = int(don.get("so_tien_da_thu") or 0)

    if command_type == "confirm_order":
        quote_items = list(quote_obj.get("items") or [])
        items_json_don = _dong_items_json_tu_quote(quote_items)
        goods_sub = int(
            quote_obj.get("subtotal_vnd")
            if quote_obj.get("subtotal_vnd") is not None
            else (quote_obj.get("goods_subtotal_vnd") or 0)
        )
        promo_disc = int(quote_obj.get("promo_discount_vnd") or 0)
        goods_net = int(quote_obj.get("goods_net_total_vnd") or 0)
        ship_fee = int(quote_obj.get("shipping_fee_vnd") or 0)
        ship_disc = int(quote_obj.get("shipping_discount_vnd") or 0)
        payable = int(
            quote_obj.get("grand_total_vnd")
            if quote_obj.get("grand_total_vnd") is not None
            else (quote_obj.get("payable_total_vnd") or (goods_net + max(0, ship_fee - ship_disc)))
        )
        tt_thanh_toan = _tinh_trang_thai_thanh_toan(da_thu, payable)
        tu_cho_duyet = snap_truoc.get("trang_thai_phe_duyet") == "cho_duyet"
        tt_phe_duyet = "da_duyet" if tu_cho_duyet else "khong_can"
        cod_yeu_cau = max(0, payable - da_thu)

        don_moi = await conn.fetchrow(
            """
            UPDATE orders
            SET che_do_giao_dich = 'b1_lean',
                erp_customer_id = COALESCE($2, erp_customer_id),
                erp_ma_don = $3,
                erp_order_revision = $4,
                erp_dong_bo_luc = now(),
                erp_loi = NULL,
                items = $5,
                tong_tien = $6,
                phi_van_chuyen = $7,
                shipping_fee_discount_vnd = $8,
                goods_subtotal_vnd = $9,
                promo_discount_vnd = $10,
                goods_net_total_vnd = $6,
                payable_total_vnd = $11,
                applied_policy_code = $12,
                applied_voucher_code = $13,
                trang_thai = 'da_chot',
                trang_thai_phe_duyet = $14,
                trang_thai_thuong_mai = 'da_xac_nhan',
                trang_thai_giu_hang = 'da_giu_du',
                trang_thai_thanh_toan = $15,
                trang_thai_dong_bo = 'da_dong_bo',
                cod_yeu_cau_thu_ho_vnd = $18,
                duyet_boi = CASE WHEN $16::bool THEN $17 ELSE duyet_boi END,
                duyet_luc = CASE WHEN $16::bool THEN now() ELSE duyet_luc END,
                updated_at = now()
            WHERE id = $1 AND erp_order_revision <= $4
            RETURNING *
            """,
            don["id"],
            str(payload_goc.get("customer") or "").strip() or None,
            sales_order_moi,
            incoming_rev,
            items_json_don,
            goods_net,
            ship_fee,
            ship_disc,
            goods_sub,
            promo_disc,
            payable,
            quote_obj.get("applied_policy_code"),
            quote_obj.get("applied_voucher_code"),
            tt_phe_duyet,
            tt_thanh_toan,
            tu_cho_duyet,
            str(cmd["actor"]),
            cod_yeu_cau,
        )
        await _dong_bo_bang_order_items_trong_tx(
            conn,
            order_id=don["id"],
            quote_items=quote_items,
            revision_no=incoming_rev,
        )
        if don_moi is not None and don_moi.get("contact_id") and don_moi.get("erp_customer_id"):
            from agent.core import lien_ket_erp_khach  # noqa: PLC0415

            await lien_ket_erp_khach.ghi_nhan_lien_ket_erp_khach(
                conn,
                contact_id=UUID(str(don_moi["contact_id"])),
                erp_customer_id=str(don_moi["erp_customer_id"]),
                link_source="jit_order_confirm",
                first_order_id=UUID(str(don_moi["id"])),
            )
        await conn.execute(
            "UPDATE order_erp_revisions SET is_active = FALSE WHERE order_id = $1 AND is_active = TRUE",
            don["id"],
        )
        await conn.execute(
            """
            INSERT INTO order_erp_revisions (
                order_id, cskh_order_id, revision_no, sales_order_name,
                action_type, erp_branch, is_active, quote_token, quote_hash,
                applied_policy_code, applied_voucher_code, coupon_usage_name,
                erp_grand_total_vnd, payable_total_vnd, sre_names,
                items_snapshot, receiver_snapshot, command_id, actor
            ) VALUES ($1,$2,$3,$4,'confirm','confirm',TRUE,$5,$6,$7,$8,$9,$10,$11,$12,$13,$14,$15,$16)
            ON CONFLICT (order_id, revision_no) DO NOTHING
            """,
            don["id"],
            str(cmd["cskh_order_id"]),
            incoming_rev,
            sales_order_moi,
            cmd.get("quote_token"),
            quote_obj.get("quote_hash"),
            quote_obj.get("applied_policy_code"),
            quote_obj.get("applied_voucher_code"),
            erp_resp.get("coupon_usage"),
            goods_net,
            payable,
            list(erp_resp.get("sre_names") or []),
            items_json_don,
            thao_tac_don._dict_tu_json(payload_goc.get("receiver_info")),
            cmd["id"],
            str(cmd["actor"]),
        )

    elif command_type == "amend_order":
        rec = thao_tac_don._dict_tu_json(payload_goc.get("receiver_info"))
        if erp_branch == "shipping_info" or str(payload_goc.get("mode") or "") == "shipping_info":
            ten_moi = str(rec.get("receiver_name") or don["khach_ten"]).strip()
            sdt_moi = str(rec.get("receiver_phone") or don["khach_sdt"]).strip()
            dc_moi = str(rec.get("shipping_address") or don["khach_dia_chi"]).strip()
            ghi_chu_moi = (
                str(rec["shipping_note"])
                if "shipping_note" in rec and rec.get("shipping_note") is not None
                else don.get("ghi_chu")
            )
            don_moi = await conn.fetchrow(
                """
                UPDATE orders
                SET khach_ten = $2,
                    khach_sdt = $3,
                    khach_dia_chi = $4,
                    ghi_chu = $5,
                    erp_order_revision = $6,
                    erp_dong_bo_luc = now(),
                    erp_loi = NULL,
                    trang_thai_thuong_mai = 'da_xac_nhan',
                    trang_thai_dong_bo = 'da_dong_bo',
                    updated_at = now()
                WHERE id = $1 AND erp_order_revision <= $6
                RETURNING *
                """,
                don["id"],
                ten_moi,
                sdt_moi,
                dc_moi,
                ghi_chu_moi,
                incoming_rev,
            )
            await conn.execute(
                "UPDATE order_erp_revisions SET is_active = FALSE WHERE order_id = $1 AND is_active = TRUE",
                don["id"],
            )
            await conn.execute(
                """
                INSERT INTO order_erp_revisions (
                    order_id, cskh_order_id, revision_no, sales_order_name,
                    previous_sales_order_name, action_type, erp_branch, is_active,
                    applied_policy_code, applied_voucher_code,
                    erp_grand_total_vnd, payable_total_vnd,
                    items_snapshot, receiver_snapshot, command_id, actor, reason
                ) VALUES ($1,$2,$3,$4,$4,'amend_shipping_info','shipping_info',TRUE,$5,$6,$7,$8,$9,$10,$11,$12,$13)
                ON CONFLICT (order_id, revision_no) DO NOTHING
                """,
                don["id"],
                str(cmd["cskh_order_id"]),
                incoming_rev,
                sales_order_moi,
                don.get("applied_policy_code"),
                don.get("applied_voucher_code"),
                int(don.get("goods_net_total_vnd") or don.get("tong_tien") or 0),
                int(don.get("payable_total_vnd") or don.get("tong_tien") or 0),
                thao_tac_don._items_tu_json(don.get("items")),
                {"receiver_name": ten_moi, "receiver_phone": sdt_moi, "shipping_address": dc_moi, "shipping_note": ghi_chu_moi},
                cmd["id"],
                str(cmd["actor"]),
                str(payload_goc.get("amend_reason") or "Cập nhật thông tin nhận hàng"),
            )
            payable = int(don_moi["payable_total_vnd"])
        else:
            quote_items = list(quote_obj.get("items") or [])
            items_json_don = _dong_items_json_tu_quote(quote_items)
            goods_sub = int(
                quote_obj.get("subtotal_vnd")
                if quote_obj.get("subtotal_vnd") is not None
                else (quote_obj.get("goods_subtotal_vnd") or 0)
            )
            promo_disc = int(quote_obj.get("promo_discount_vnd") or 0)
            goods_net = int(quote_obj.get("goods_net_total_vnd") or 0)
            ship_fee = int(quote_obj.get("shipping_fee_vnd") or 0)
            ship_disc = int(quote_obj.get("shipping_discount_vnd") or 0)
            payable = int(
                quote_obj.get("grand_total_vnd")
                if quote_obj.get("grand_total_vnd") is not None
                else (quote_obj.get("payable_total_vnd") or (goods_net + max(0, ship_fee - ship_disc)))
            )
            tt_thanh_toan = _tinh_trang_thai_thanh_toan(da_thu, payable)
            if da_thu > payable:
                tt_hoan_tien = "can_hoan_tien"
                so_tien_can_hoan = da_thu - payable
            elif str(don.get("trang_thai_hoan_tien") or "") == "da_hoan_tien":
                tt_hoan_tien = "da_hoan_tien"
                so_tien_can_hoan = 0
            else:
                tt_hoan_tien = "khong_can"
                so_tien_can_hoan = 0
            cod_yeu_cau_amend = max(0, payable - da_thu)
            ten_moi = str(rec.get("receiver_name") or don["khach_ten"]).strip() if rec else str(don["khach_ten"])
            sdt_moi = str(rec.get("receiver_phone") or don["khach_sdt"]).strip() if rec else str(don["khach_sdt"])
            dc_moi = str(rec.get("shipping_address") or don["khach_dia_chi"]).strip() if rec else str(don["khach_dia_chi"])

            don_moi = await conn.fetchrow(
                """
                UPDATE orders
                SET erp_ma_don = $2,
                    erp_order_revision = $3,
                    erp_dong_bo_luc = now(),
                    erp_loi = NULL,
                    khach_ten = $4,
                    khach_sdt = $5,
                    khach_dia_chi = $6,
                    items = $7,
                    tong_tien = $8,
                    phi_van_chuyen = $9,
                    shipping_fee_discount_vnd = $10,
                    goods_subtotal_vnd = $11,
                    promo_discount_vnd = $12,
                    goods_net_total_vnd = $8,
                    payable_total_vnd = $13,
                    applied_policy_code = $14,
                    applied_voucher_code = $15,
                    trang_thai_thuong_mai = 'da_xac_nhan',
                    trang_thai_giu_hang = 'da_giu_du',
                    trang_thai_thanh_toan = $16,
                    trang_thai_hoan_tien = $17,
                    so_tien_can_hoan_vnd = $18,
                    cod_yeu_cau_thu_ho_vnd = $19,
                    trang_thai_dong_bo = 'da_dong_bo',
                    updated_at = now()
                WHERE id = $1 AND erp_order_revision <= $3
                RETURNING *
                """,
                don["id"],
                sales_order_moi,
                incoming_rev,
                ten_moi,
                sdt_moi,
                dc_moi,
                items_json_don,
                goods_net,
                ship_fee,
                ship_disc,
                goods_sub,
                promo_disc,
                payable,
                quote_obj.get("applied_policy_code"),
                quote_obj.get("applied_voucher_code"),
                tt_thanh_toan,
                tt_hoan_tien,
                so_tien_can_hoan,
                cod_yeu_cau_amend,
            )
            await _dong_bo_bang_order_items_trong_tx(
                conn,
                order_id=don["id"],
                quote_items=quote_items,
                revision_no=incoming_rev,
            )
            await conn.execute(
                "UPDATE order_erp_revisions SET is_active = FALSE WHERE order_id = $1 AND is_active = TRUE",
                don["id"],
            )
            loai_rev = "cancel_and_amend" if erp_branch == "cancel_and_amend_atomic" else "amend_in_place"
            await conn.execute(
                """
                INSERT INTO order_erp_revisions (
                    order_id, cskh_order_id, revision_no, sales_order_name,
                    previous_sales_order_name, action_type, erp_branch, is_active,
                    quote_token, quote_hash, applied_policy_code, applied_voucher_code,
                    coupon_usage_name, erp_grand_total_vnd, payable_total_vnd,
                    sre_names, items_snapshot, receiver_snapshot, command_id, actor, reason
                ) VALUES ($1,$2,$3,$4,$5,$6,$7,TRUE,$8,$9,$10,$11,$12,$13,$14,$15,$16,$17,$18,$19,$20)
                ON CONFLICT (order_id, revision_no) DO NOTHING
                """,
                don["id"],
                str(cmd["cskh_order_id"]),
                incoming_rev,
                sales_order_moi,
                str(erp_resp.get("previous_sales_order") or don.get("erp_ma_don") or ""),
                loai_rev,
                erp_branch,
                cmd.get("quote_token"),
                quote_obj.get("quote_hash"),
                quote_obj.get("applied_policy_code"),
                quote_obj.get("applied_voucher_code"),
                erp_resp.get("coupon_usage"),
                goods_net,
                payable,
                list(erp_resp.get("sre_names") or []),
                items_json_don,
                rec or {"receiver_name": ten_moi, "receiver_phone": sdt_moi, "shipping_address": dc_moi},
                cmd["id"],
                str(cmd["actor"]),
                str(payload_goc.get("amend_reason") or "Sửa nội dung đơn hàng"),
            )

    elif command_type == "cancel_order":
        ly_do_huy = str(erp_resp.get("cancel_reason") or payload_goc.get("cancel_reason") or "").strip()
        # DH-09 / INV-07: Hủy đơn tuyệt đối KHÔNG tự đánh dấu đã hoàn tiền (NO_AUTO_REFUND);
        # nếu khách đã trả tiền trước thì chuyển trục hoàn tiền sang `can_hoan_tien` và lưu `so_tien_can_hoan_vnd = da_thu`!
        tt_hoan_tien = "can_hoan_tien" if da_thu > 0 else "khong_can"
        so_tien_can_hoan_huy = da_thu if da_thu > 0 else 0
        payable = int(don.get("payable_total_vnd") or don.get("tong_tien") or 0)
        don_moi = await conn.fetchrow(
            """
            UPDATE orders
            SET erp_order_revision = $2,
                erp_dong_bo_luc = now(),
                erp_loi = NULL,
                trang_thai = 'da_huy',
                trang_thai_thuong_mai = 'da_huy',
                trang_thai_giu_hang = 'da_giai_phong',
                trang_thai_hoan_tien = $3,
                so_tien_can_hoan_vnd = $6,
                cod_yeu_cau_thu_ho_vnd = 0,
                trang_thai_dong_bo = 'da_dong_bo',
                ly_do_huy = $4,
                huy_boi = $5,
                huy_luc = now(),
                updated_at = now()
            WHERE id = $1 AND erp_order_revision <= $2
            RETURNING *
            """,
            don["id"],
            incoming_rev,
            tt_hoan_tien,
            ly_do_huy,
            str(cmd["actor"]),
            so_tien_can_hoan_huy,
        )
        await conn.execute(
            "UPDATE order_erp_revisions SET is_active = FALSE WHERE order_id = $1 AND is_active = TRUE",
            don["id"],
        )
        await conn.execute(
            """
            INSERT INTO order_erp_revisions (
                order_id, cskh_order_id, revision_no, sales_order_name,
                previous_sales_order_name, action_type, erp_branch, is_active,
                applied_policy_code, applied_voucher_code,
                erp_grand_total_vnd, payable_total_vnd,
                items_snapshot, command_id, actor, reason
            ) VALUES ($1,$2,$3,$4,$4,'cancel','cancel',FALSE,$5,$6,$7,$8,$9,$10,$11,$12)
            ON CONFLICT (order_id, revision_no) DO NOTHING
            """,
            don["id"],
            str(cmd["cskh_order_id"]),
            incoming_rev,
            sales_order_moi,
            don.get("applied_policy_code"),
            don.get("applied_voucher_code"),
            int(don.get("goods_net_total_vnd") or don.get("tong_tien") or 0),
            payable,
            thao_tac_don._items_tu_json(don.get("items")),
            cmd["id"],
            str(cmd["actor"]),
            ly_do_huy,
        )

    elif command_type == "deliver_order":
        payable = int(don.get("payable_total_vnd") or don.get("tong_tien") or 0)
        tt_vc_hien = str(don.get("trang_thai_van_chuyen") or "chua_tao_van_don")
        tt_vc_moi = (
            "da_ban_giao_hang"
            if tt_vc_hien in {"chua_tao_van_don", "cho_lay_hang"}
            else tt_vc_hien
        )
        # Group B #10 / DH-12: Xuất kho bàn giao tuyệt đối KHÔNG đụng tới `trang_thai_thanh_toan`!
        don_moi = await conn.fetchrow(
            """
            UPDATE orders
            SET erp_delivery_note = $2,
                erp_order_revision = $3,
                erp_dong_bo_luc = now(),
                erp_loi = NULL,
                trang_thai_thuong_mai = 'da_ban_giao',
                trang_thai_giu_hang = 'da_xuat_kho',
                trang_thai_van_chuyen = $4,
                trang_thai_dong_bo = 'da_dong_bo',
                updated_at = now()
            WHERE id = $1 AND erp_order_revision <= $3
            RETURNING *
            """,
            don["id"],
            delivery_note_moi,
            incoming_rev,
            tt_vc_moi,
        )
        await conn.execute(
            "UPDATE order_erp_revisions SET is_active = FALSE WHERE order_id = $1 AND is_active = TRUE",
            don["id"],
        )
        await conn.execute(
            """
            INSERT INTO order_erp_revisions (
                order_id, cskh_order_id, revision_no, sales_order_name,
                delivery_note_name, action_type, erp_branch, is_active,
                applied_policy_code, applied_voucher_code,
                erp_grand_total_vnd, payable_total_vnd,
                items_snapshot, command_id, actor, reason
            ) VALUES ($1,$2,$3,$4,$5,'deliver','deliver_order_atomic',TRUE,$6,$7,$8,$9,$10,$11,$12,$13)
            ON CONFLICT (order_id, revision_no) DO NOTHING
            """,
            don["id"],
            str(cmd["cskh_order_id"]),
            incoming_rev,
            sales_order_moi,
            delivery_note_moi,
            don.get("applied_policy_code"),
            don.get("applied_voucher_code"),
            int(don.get("goods_net_total_vnd") or don.get("tong_tien") or 0),
            payable,
            thao_tac_don._items_tu_json(don.get("items")),
            cmd["id"],
            str(cmd["actor"]),
            str(don.get("handoff_evidence_ref") or "Bàn giao xuất kho xác thực"),
        )
    else:
        raise ValueError(f"command_type không hỗ trợ: {command_type!r}")

    if cmd.get("quote_token"):
        await conn.execute(
            """
            UPDATE quote_snapshots
            SET status = 'consumed',
                consumed_at = now(),
                consumed_order_id = $2,
                updated_at = now()
            WHERE quote_token = $1
            """,
            cmd["quote_token"],
            don["id"],
        )

    notif_key: str | None = None
    notif_job_id: UUID | None = None
    notif_status = "disabled_by_caller"
    if bool(cmd.get("send_notification", True)):
        notif_key, notif_job_id, notif_status = await _xep_hang_thong_bao_dh29_trong_tx(
            conn,
            conversation_id=cmd.get("conversation_id"),
            order_id=don["id"],
            ma_don=str(don["ma_don"]),
            command_type=command_type,
            erp_revision=incoming_rev,
            sales_order=sales_order_moi or None,
            delivery_note=delivery_note_moi,
            payable_total_vnd=int((don_moi or don).get("payable_total_vnd") or 0),
            cancel_reason=str(payload_goc.get("cancel_reason") or "").strip() or None,
            erp_branch=erp_branch,
        )

    resp_luu = dict(erp_resp)
    resp_luu["_dh29_notification"] = {
        "status": notif_status,
        "idempotency_key": notif_key,
        "outbox_job_id": str(notif_job_id) if notif_job_id else None,
    }

    cmd_hoan_tat = await conn.fetchrow(
        """
        UPDATE commerce_commands
        SET status = 'succeeded',
            erp_doc_type = $2,
            erp_doc_name = $3,
            erp_revision = $4,
            erp_branch = $5,
            response_json = $6,
            error_code = NULL,
            error_classification = NULL,
            error_message = NULL,
            tx_rolled_back = FALSE,
            lease_owner = NULL,
            lease_expires_at = NULL,
            notification_idempotency_key = $7,
            notification_outbox_job_id = $8,
            notification_enqueued_at = CASE WHEN $8::uuid IS NOT NULL THEN now() ELSE notification_enqueued_at END,
            completed_at = now(),
            updated_at = now()
        WHERE id = $1
        RETURNING *
        """,
        cmd["id"],
        erp_doc_type,
        erp_doc_name,
        incoming_rev,
        erp_branch,
        resp_luu,
        notif_key,
        notif_job_id,
    )

    return {
        "fenced": False,
        "already_succeeded": False,
        "command": dict(cmd_hoan_tat),
        "order": dict(don_moi or don),
        "notification_outbox_job_id": str(notif_job_id) if notif_job_id else None,
        "notification_idempotency_key": notif_key,
        "notification_status": notif_status,
    }


async def _chuyen_pending_reconcile_khi_loi_tx2_sau_erp(
    *,
    cmd_id: UUID,
    order_id: UUID,
    ma_don: str,
    command_type: str,
    actor_name: str,
    exc: Exception,
    cmd_fallback: Mapping[str, Any],
) -> dict[str, Any]:
    """Bảo toàn khả năng phục hồi (`V03` / `D-07`) khi ERPNext đã commit `200 OK` nhưng PG TX 2 bị cuộn lại
    (ví dụ lỗi ghi `messages`/`outbox_jobs` hoặc lỗi CSDL tạm thời).

    - Không đánh dấu `succeeded` và không báo thành công sớm cho khách.
    - Giải phóng lease inline ngay sang `pending_reconcile` (`next_retry_at = now()`, `tx_rolled_back = FALSE`)
      để `reconcile_worker` khôi phục đồng thời cả projection lẫn `DH-29` `outbox_jobs` qua `lookup_idempotency`.
    - Kể cả khi CSDL tạm mất kết nối ngay lúc này, dòng `dispatched` đã commit ở PG TX 1 vẫn tự hết hạn lease
      sau `60s` để worker thu hồi an toàn.
    """
    cmd_cap_nhat: dict[str, Any] = dict(cmd_fallback)
    thong_diep_loi = f"{type(exc).__name__}: {exc}"[:500]
    with suppress(Exception):
        async with _giao_dich_pg_ngan() as conn_rec:
            cmd_lock = await conn_rec.fetchrow(
                "SELECT * FROM commerce_commands WHERE id = $1 FOR UPDATE",
                cmd_id,
            )
            if cmd_lock is not None and cmd_lock["status"] not in ("succeeded", "rejected", "manual_required"):
                row_rec = await conn_rec.fetchrow(
                    """
                    UPDATE commerce_commands
                    SET status = 'pending_reconcile',
                        error_code = 'POST_COMMIT_PROJECTION_OR_OUTBOX_FAILED',
                        error_classification = 'post_commit_pg_tx2_error',
                        error_message = $2,
                        tx_rolled_back = FALSE,
                        next_retry_at = now(),
                        lease_owner = NULL,
                        lease_expires_at = NULL,
                        updated_at = now()
                    WHERE id = $1
                    RETURNING *
                    """,
                    cmd_id,
                    thong_diep_loi,
                )
                await conn_rec.execute(
                    """
                    UPDATE orders
                    SET trang_thai_dong_bo = 'cho_doi_soat',
                        erp_loi = $2,
                        updated_at = now()
                    WHERE id = $1
                    """,
                    order_id,
                    thong_diep_loi,
                )
                await db.log_event(
                    "commerce.command.post_commit_tx2_deferred",
                    actor=actor_name,
                    ref_id=order_id,
                    conn=conn_rec,
                    command_id=str(cmd_id),
                    command_type=command_type,
                    ma_don=ma_don,
                    loi=thong_diep_loi,
                )
                if row_rec is not None:
                    cmd_cap_nhat = dict(row_rec)
            elif cmd_lock is not None:
                cmd_cap_nhat = dict(cmd_lock)
    return cmd_cap_nhat


def _loai_revision_tu_lenh(command_type: str, erp_branch: str | None) -> str:
    if command_type == "confirm_order":
        return "confirm"
    if command_type == "cancel_order":
        return "cancel"
    if command_type == "deliver_order":
        return "deliver"
    if erp_branch == "shipping_info":
        return "amend_shipping_info"
    if erp_branch == "cancel_and_amend_atomic":
        return "cancel_and_amend"
    return "amend_in_place"


async def ap_dung_tu_choi_lenh_xac_dinh(
    conn: Any,
    *,
    cmd_id: UUID,
    exc: LoiTuChoiNghiepVuERP,
    expected_fencing_token: int | None = None,
) -> dict[str, Any]:
    """Khôi phục trạng thái đơn an toàn (`D-07`, `V05`) CHỈ KHI ERPNext xác nhận rollback (`tx_rolled_back=True, tx_committed=False`)."""
    if bool(getattr(exc, "tx_committed", False)) or getattr(exc, "tx_rolled_back", None) is not True:
        raise ValueError(
            f"VI_PHAM_V05: Không được gọi ap_dung_tu_choi_lenh_xac_dinh khi lỗi chưa xác nhận rollback "
            f"(ma_loi={getattr(exc, 'ma_loi', None)!r}, tx_committed={getattr(exc, 'tx_committed', None)!r}, "
            f"tx_rolled_back={getattr(exc, 'tx_rolled_back', None)!r})."
        )
    cmd = await conn.fetchrow("SELECT * FROM commerce_commands WHERE id = $1 FOR UPDATE", cmd_id)
    if cmd is None:
        raise LookupError(f"Không tìm thấy commerce_commands id={cmd_id}")

    if expected_fencing_token is not None and int(cmd["fencing_token"]) != int(expected_fencing_token):
        return {"fenced": True, "current_fencing_token": int(cmd["fencing_token"])}

    if cmd["status"] in ("succeeded", "rejected"):
        return {"fenced": False, "already_terminal": True, "command": dict(cmd)}

    don = await conn.fetchrow("SELECT * FROM orders WHERE id = $1 FOR UPDATE", cmd["order_id"])
    snap = thao_tac_don._dict_tu_json(cmd.get("order_snapshot_before"))
    command_type = str(cmd["command_type"])

    if don is not None:
        if command_type == "confirm_order":
            if snap.get("created_for_direct_confirm") is True:
                await conn.execute(
                    """
                    UPDATE orders
                    SET trang_thai = 'da_huy',
                        trang_thai_thuong_mai = 'tu_choi_nghiep_vu',
                        trang_thai_giu_hang = 'chua_giu',
                        trang_thai_dong_bo = 'loi_nghiep_vu',
                        erp_loi = $2,
                        updated_at = now()
                    WHERE id = $1 AND erp_order_revision = 0
                    """,
                    don["id"],
                    exc.thong_diep[:500],
                )
            else:
                # Khôi phục nguyên vẹn Order Request chờ duyệt để nhân viên xem lỗi và báo giá lại nếu cần.
                await conn.execute(
                    """
                    UPDATE orders
                    SET trang_thai = $2,
                        trang_thai_phe_duyet = $3,
                        trang_thai_thuong_mai = $4,
                        trang_thai_giu_hang = 'chua_giu',
                        trang_thai_dong_bo = 'loi_nghiep_vu',
                        erp_loi = $5,
                        updated_at = now()
                    WHERE id = $1 AND erp_order_revision = 0
                    """,
                    don["id"],
                    str(snap.get("trang_thai") or "cho_duyet"),
                    str(snap.get("trang_thai_phe_duyet") or "cho_duyet"),
                    str(snap.get("trang_thai_thuong_mai") or "yeu_cau_dat_hang"),
                    exc.thong_diep[:500],
                )
        else:
            # D-INV-01: Nếu lệnh xuất kho `deliver_order` bị chặn bởi `SKU_ON_STOCK_DISCREPANCY_HOLD`
            # TRONG KHI kiện hàng thực tế đã được hãng vận chuyển lấy đi (`carrier_webhook_picked` hoặc `van_don_da_lay_hang=True`),
            # tuyệt đối KHÔNG giả vờ như chưa bàn giao: giữ nguyên `cho_xuat_kho_ban_giao` + `handoff_evidence_ref`
            # và chuyển sang `can_xu_ly_thu_cong` / `manual_required` để xử lý sau khi gỡ Stock Hold!
            ev_hien = str(don.get("handoff_evidence_ref") or "")
            hang_da_lay = (
                ev_hien.startswith("carrier_webhook_picked:")
                or bool(don.get("van_don_da_lay_hang"))
                or str(don.get("trang_thai_van_chuyen") or "") in {"da_ban_giao_hang", "dang_giao_hang", "giao_thanh_cong"}
            )
            if command_type == "deliver_order" and exc.ma_loi == "SKU_ON_STOCK_DISCREPANCY_HOLD" and hang_da_lay:
                ly_do_hold_dlv = (
                    f"Kiện hàng đã bàn giao vận chuyển ({ev_hien or 'carrier_picked'}) nhưng ERPNext đang khóa kiểm kê "
                    f"SKU ({exc.thong_diep[:280]}). Cần kiểm kê & mở khóa tồn (kho.mo_khoa) rồi xuất kho lại."
                )
                await conn.execute(
                    """
                    UPDATE orders
                    SET trang_thai_giu_hang = 'cho_xuat_kho_ban_giao',
                        trang_thai_dong_bo = 'can_xu_ly_thu_cong',
                        erp_loi = $2,
                        updated_at = now()
                    WHERE id = $1
                    """,
                    don["id"],
                    ly_do_hold_dlv[:500],
                )
                cmd_manual_hold = await conn.fetchrow(
                    """
                    UPDATE commerce_commands
                    SET status = 'manual_required',
                        error_code = $2,
                        error_classification = $3,
                        error_message = $4,
                        manual_reason = $5,
                        tx_rolled_back = TRUE,
                        response_json = $6,
                        lease_owner = NULL,
                        lease_expires_at = NULL,
                        completed_at = now(),
                        updated_at = now()
                    WHERE id = $1
                    RETURNING *
                    """,
                    cmd["id"],
                    exc.ma_loi,
                    exc.phan_loai.value,
                    exc.thong_diep[:1000],
                    ly_do_hold_dlv[:500],
                    exc.du_lieu,
                )
                return {"fenced": False, "already_terminal": False, "manual_required": True, "command": dict(cmd_manual_hold)}

            # Sửa / hủy / bàn giao tại bàn đóng gói (hãng chưa lấy) bị ERPNext rollback -> bảo toàn 100% đơn trước lệnh!
            await conn.execute(
                """
                UPDATE orders
                SET trang_thai = $2,
                    trang_thai_thuong_mai = $3,
                    trang_thai_giu_hang = $4,
                    trang_thai_van_chuyen = $5,
                    trang_thai_dong_bo = $6,
                    handoff_evidence_ref = $7,
                    handoff_verified_by = $8,
                    handoff_verified_at = CASE WHEN $7::text IS NULL THEN NULL ELSE handoff_verified_at END,
                    erp_loi = $9,
                    updated_at = now()
                WHERE id = $1 AND erp_order_revision = $10
                """,
                don["id"],
                str(snap.get("trang_thai") or don["trang_thai"]),
                str(snap.get("trang_thai_thuong_mai") or "da_xac_nhan"),
                str(snap.get("trang_thai_giu_hang") or "da_giu_du"),
                str(snap.get("trang_thai_van_chuyen") or don["trang_thai_van_chuyen"]),
                str(snap.get("trang_thai_dong_bo") or "da_dong_bo"),
                snap.get("handoff_evidence_ref"),
                snap.get("handoff_verified_by"),
                exc.thong_diep[:500],
                int(snap.get("erp_order_revision") or don["erp_order_revision"]),
            )

    if cmd.get("quote_token"):
        la_loi_lam_cu = exc.ma_loi in _MA_LOI_LAM_CU_BAO_GIA
        await conn.execute(
            """
            UPDATE quote_snapshots
            SET status = CASE
                    WHEN $2::bool THEN 'released'
                    WHEN expires_at <= now() THEN 'expired'
                    WHEN $3::bool THEN 'order_request_pending'
                    ELSE 'confirmed'
                END,
                claimed_by_command_id = NULL,
                claimed_at = NULL,
                updated_at = now()
            WHERE quote_token = $1 AND claimed_by_command_id = $4
            """,
            cmd["quote_token"],
            la_loi_lam_cu,
            bool(snap.get("trang_thai_phe_duyet") == "cho_duyet" and command_type == "confirm_order"),
            cmd["id"],
        )

    cmd_rej = await conn.fetchrow(
        """
        UPDATE commerce_commands
        SET status = 'rejected',
            error_code = $2,
            error_classification = $3,
            error_message = $4,
            tx_rolled_back = TRUE,
            response_json = $5,
            lease_owner = NULL,
            lease_expires_at = NULL,
            completed_at = now(),
            updated_at = now()
        WHERE id = $1
        RETURNING *
        """,
        cmd["id"],
        exc.ma_loi,
        exc.phan_loai.value,
        exc.thong_diep[:1000],
        exc.sang_dict(),
    )
    return {"fenced": False, "command": dict(cmd_rej)}


async def ghi_nhan_lenh_chua_ro_ket_qua(
    conn: Any,
    *,
    cmd_id: UUID,
    exc: LoiPhanLoaiERP,
    status_dich: str = "unknown_timeout",
    retry_after_seconds: float = 5.0,
    expected_fencing_token: int | None = None,
) -> dict[str, Any]:
    """Đánh dấu lệnh sang `unknown_timeout` / `pending_reconcile` khi mất phản hồi hoặc lỗi mạng/5xx (`TI-F01`).

    Bất biến:
    - Không coi là thành công, không coi là rollback, không sinh `idempotency_key` mới, không tạo `outbox_jobs`.
    - Với `deliver_order`, giữ nguyên `orders.trang_thai_giu_hang = 'cho_xuat_kho_ban_giao'` (`handoff_pending_stock_out`)
      để chặn cứng mọi thao tác sửa/hủy chồng lấn cho tới khi `reconcile_worker` đối soát xong!
    """
    cmd = await conn.fetchrow("SELECT * FROM commerce_commands WHERE id = $1 FOR UPDATE", cmd_id)
    if cmd is None:
        raise LookupError(f"Không tìm thấy commerce_commands id={cmd_id}")

    if expected_fencing_token is not None and int(cmd["fencing_token"]) != int(expected_fencing_token):
        return {"fenced": True, "current_fencing_token": int(cmd["fencing_token"])}

    if cmd["status"] in ("succeeded", "rejected", "manual_required"):
        return {"fenced": False, "already_terminal": True, "command": dict(cmd)}

    await conn.execute(
        """
        UPDATE orders
        SET trang_thai_dong_bo = $2,
            erp_loi = $3,
            updated_at = now()
        WHERE id = $1
        """,
        cmd["order_id"],
        "cho_doi_soat" if status_dich == "pending_reconcile" else "chua_ro_ket_qua",
        exc.thong_diep[:500],
    )

    cmd_sau = await conn.fetchrow(
        """
        UPDATE commerce_commands
        SET status = $2,
            error_code = $3,
            error_classification = $4,
            error_message = $5,
            tx_rolled_back = FALSE,
            next_retry_at = now() + make_interval(secs => $6::double precision),
            lease_owner = NULL,
            lease_expires_at = NULL,
            updated_at = now()
        WHERE id = $1
        RETURNING *
        """,
        cmd["id"],
        status_dich,
        exc.ma_loi,
        exc.phan_loai.value,
        exc.thong_diep[:1000],
        max(0.5, float(retry_after_seconds)),
    )
    return {"fenced": False, "command": dict(cmd_sau)}


def _phan_hoi_chua_ro_ket_qua(
    *,
    loai_giao_dich: str,
    ten_cong_cu: str,
    ma_don: str,
    order_id: UUID,
    cmd_row: Mapping[str, Any],
    thong_diep: str,
) -> dict[str, Any]:
    """Dựng phản hồi chuẩn `202 / chua_ro_ket_qua` (`BR-CROSS-06`, `cho_phep_bao_hoan_tat=False`)."""
    hop_dong = kiem_soat_giao_dich.tao_hop_dong_ket_qua(
        loai_giao_dich=loai_giao_dich,
        ten_cong_cu=ten_cong_cu,
        trang_thai_ket_qua="chua_ro_ket_qua",
        ma_tham_chieu=ma_don,
        bang_chung_xac_thuc=(f"command_id={cmd_row['id']}", f"status={cmd_row['status']}"),
        huong_dan_phan_hoi=(
            "Giao dịch đang chờ đối soát kết quả thực tế với ERPNext. "
            "TUYỆT ĐỐI không báo với khách là đã hoàn tất."
        ),
    )
    return {
        "ok": False,
        "accepted_for_reconcile": True,
        "http_status": 202,
        "unknown_timeout": True,
        "trang_thai_giao_dich": "chua_ro_ket_qua",
        "command_id": str(cmd_row["id"]),
        "command_status": str(cmd_row["status"]),
        "idempotency_key": str(cmd_row["idempotency_key"]),
        "order_id": str(order_id),
        "ma_don": ma_don,
        "thong_diep": thong_diep,
        "_hop_dong_giao_dich": hop_dong,
    }


def _phan_hoi_thanh_cong_xac_thuc(
    *,
    loai_giao_dich: str,
    ten_cong_cu: str,
    don_row: Mapping[str, Any],
    cmd_row: Mapping[str, Any],
    idempotent_replay: bool = False,
    notification_outbox_job_id: str | None = None,
) -> dict[str, Any]:
    ma_don = str(don_row["ma_don"])
    erp_doc = str(cmd_row.get("erp_doc_name") or don_row.get("erp_ma_don") or "")
    hop_dong = kiem_soat_giao_dich.tao_hop_dong_ket_qua(
        loai_giao_dich=loai_giao_dich,
        ten_cong_cu=ten_cong_cu,
        trang_thai_ket_qua="thanh_cong_xac_thuc",
        ma_tham_chieu=ma_don,
        bang_chung_xac_thuc=(
            f"ma_don={ma_don}",
            f"erp_doc={erp_doc}",
            f"revision={don_row.get('erp_order_revision')}",
        ),
    )
    return {
        "ok": True,
        "http_status": 200 if idempotent_replay else 201,
        "idempotent_replay": bool(idempotent_replay),
        "trang_thai_giao_dich": "thanh_cong_xac_thuc",
        "command_id": str(cmd_row["id"]),
        "command_status": str(cmd_row["status"]),
        "idempotency_key": str(cmd_row["idempotency_key"]),
        "order_id": str(don_row["id"]),
        "ma_don": ma_don,
        "erp_ma_don": don_row.get("erp_ma_don"),
        "erp_delivery_note": don_row.get("erp_delivery_note"),
        "erp_order_revision": int(don_row.get("erp_order_revision") or 0),
        "erp_branch": cmd_row.get("erp_branch"),
        "payable_total_vnd": int(don_row.get("payable_total_vnd") or 0),
        "trang_thai": don_row.get("trang_thai"),
        "axes": {
            "phe_duyet": don_row.get("trang_thai_phe_duyet"),
            "thuong_mai": don_row.get("trang_thai_thuong_mai"),
            "giu_hang": don_row.get("trang_thai_giu_hang"),
            "van_chuyen": don_row.get("trang_thai_van_chuyen"),
            "thanh_toan": don_row.get("trang_thai_thanh_toan"),
            "doi_tra": don_row.get("trang_thai_doi_tra"),
            "hoan_tien": don_row.get("trang_thai_hoan_tien"),
            "dong_bo": don_row.get("trang_thai_dong_bo"),
        },
        "notification_outbox_job_id": notification_outbox_job_id
        or (
            str(cmd_row["notification_outbox_job_id"])
            if cmd_row.get("notification_outbox_job_id")
            else None
        ),
        "_hop_dong_giao_dich": hop_dong,
    }


async def _kiem_tra_replay_idempotency_neu_da_co(
    conn: Any,
    *,
    idempotency_key: str,
    expected_command_type: str,
    expected_request_hash: str,
    loai_giao_dich: str,
    ten_cong_cu: str,
) -> dict[str, Any] | None:
    """Kiểm tra `commerce_commands` theo `idempotency_key` trước khi claim mới (`INV-13`)."""
    existing = await conn.fetchrow(
        "SELECT * FROM commerce_commands WHERE idempotency_key = $1",
        idempotency_key,
    )
    if existing is None:
        return None
    if (
        str(existing["command_type"]) != expected_command_type
        or str(existing["request_hash"]) != expected_request_hash
    ):
        raise LoiNghiepVuThuongMai(
            409,
            "IDEMPOTENCY_PAYLOAD_MISMATCH",
            f"Idempotency key '{idempotency_key}' đã được sử dụng với nội dung giao dịch khác.",
            chi_tiet={
                "idempotency_key": idempotency_key,
                "existing_command_type": existing["command_type"],
            },
        )

    don = await conn.fetchrow("SELECT * FROM orders WHERE id = $1", existing["order_id"])
    tt = str(existing["status"])
    if tt == "succeeded" and don is not None:
        return _phan_hoi_thanh_cong_xac_thuc(
            loai_giao_dich=loai_giao_dich,
            ten_cong_cu=ten_cong_cu,
            don_row=dict(don),
            cmd_row=dict(existing),
            idempotent_replay=True,
        )
    if tt in ("dispatched", "in_flight", "unknown_timeout", "pending_reconcile"):
        return _phan_hoi_chua_ro_ket_qua(
            loai_giao_dich=loai_giao_dich,
            ten_cong_cu=ten_cong_cu,
            ma_don=str(don["ma_don"]) if don else str(existing["cskh_order_id"]),
            order_id=UUID(str(existing["order_id"])),
            cmd_row=dict(existing),
            thong_diep="Giao dịch cùng idempotency_key đang chờ đối soát kết quả với ERPNext.",
        )
    if tt == "manual_required":
        raise LoiNghiepVuThuongMai(
            409,
            "COMMAND_MANUAL_RECONCILIATION_REQUIRED",
            f"Lệnh giao dịch '{idempotency_key}' đã vượt giới hạn đối soát tự động và cần nhân viên xử lý.",
            trang_thai_giao_dich="chua_ro_ket_qua",
            chi_tiet={"command_id": str(existing["id"])},
        )
    # tt == 'rejected': phát lại đúng kết quả từ chối xác định đã lưu
    resp_err = thao_tac_don._dict_tu_json(existing.get("response_json"))
    ma_http = int(resp_err.get("http_status") or 409)
    raise LoiNghiepVuThuongMai(
        ma_http if 400 <= ma_http < 500 else 409,
        str(existing.get("error_code") or "COMMAND_PREVIOUSLY_REJECTED"),
        str(existing.get("error_message") or "Lệnh giao dịch đã bị ERPNext từ chối trước đó."),
        chi_tiet={"idempotent_replay": True, "command_id": str(existing["id"])},
    )


# ==============================================================================
# VI.1. Tạo báo giá sống (`tao_bao_gia_song`) — GC-16, GC-22, INV-01, INV-18, TI-F04
# ==============================================================================


async def tao_bao_gia_song(
    *,
    items: Sequence[Mapping[str, Any]],
    conversation_id: UUID | str | None = None,
    contact_id: UUID | str | None = None,
    target_order_id: UUID | str | None = None,
    voucher_code: str | None = None,
    shipping_fee_vnd: int | None = None,
    shipping_discount_vnd: int | None = None,
    prepaid_vnd: int | None = None,
    ttl_seconds: int | None = None,
    caller_type: str = "staff",
    nguoi_thuc_hien: Mapping[str, Any] | None = None,
    raw_args: Mapping[str, Any] | None = None,
    adapter: Any = None,
) -> dict[str, Any]:
    """Gọi `cskh_commerce.order_rpc.quote_order` sống và lưu `Quote Snapshot` bất biến (`TI-F04`).

    - Tuyệt đối `0` giữ hàng (`SRE`), `0` trừ kho PostgreSQL, `0` ghi nhận lượt voucher (`INV-01`).
    - Không sử dụng cache giá/tồn cũ, không tự tính khuyến mãi tại FastAPI, không fallback `catalog.json`.
    - Khi truyền `target_order_id` mà không chỉ định `shipping_fee_vnd` / `shipping_discount_vnd` / `prepaid_vnd`,
      tự động kế thừa phí vận chuyển và tiền đã thu hiện có của đơn sửa để tránh xóa nhầm phí ship về `0đ` (`Mục 5.3`).
    """
    _chan_co_xac_nhan_khong_tin_cay(raw_args, ngu_canh="tạo báo giá sống")
    _chan_contact_id_tu_llm(
        caller_type=caller_type,
        untrusted_contact_id=contact_id,
        raw_args=raw_args,
    )
    if isinstance(raw_args, Mapping):
        chan_tham_so_gia_uu_dai_khong_tin_cay(raw_args, ngu_canh="tao_bao_gia_song")

    if caller_type == "staff":
        _kiem_quyen_nhan_vien(
            nguoi_thuc_hien,
            ("don.tao", "don.sua", "don.doc"),
            hanh_dong_mo_ta="tạo báo giá đơn hàng",
        )
    elif caller_type not in ("ai_tool", "system"):
        raise LoiNghiepVuThuongMai(403, "INVALID_CALLER_TYPE", f"caller_type không hợp lệ: {caller_type!r}")

    ttl_seconds = int(settings.commerce_quote_ttl_seconds if ttl_seconds is None else ttl_seconds)
    if ttl_seconds < QUOTE_TTL_TOI_THIEU_GIAY or ttl_seconds > QUOTE_TTL_TOI_DA_GIAY:
        raise LoiNghiepVuThuongMai(
            422,
            "INVALID_QUOTE_TTL",
            f"ttl_seconds phải nằm trong khoảng {QUOTE_TTL_TOI_THIEU_GIAY}..{QUOTE_TTL_TOI_DA_GIAY} giây.",
        )

    for fname, fval in (
        ("shipping_fee_vnd", shipping_fee_vnd),
        ("shipping_discount_vnd", shipping_discount_vnd),
        ("prepaid_vnd", prepaid_vnd),
    ):
        if fval is not None:
            if isinstance(fval, bool) or not isinstance(fval, int):
                raise LoiNghiepVuThuongMai(422, "INVALID_SHIPPING_FEE", f"Trường '{fname}' phải là số nguyên VND.")
            if fval < 0:
                raise LoiNghiepVuThuongMai(422, "NEGATIVE_FEE_FORBIDDEN", "Phí vận chuyển và tiền trả trước không được âm.")

    conv_uuid = _ep_uuid(conversation_id, ten_truong="conversation_id") if conversation_id else None
    ct_uuid = _ep_uuid(contact_id, ten_truong="contact_id") if (contact_id and caller_type != "ai_tool") else None
    target_ord_uuid = _ep_uuid(target_order_id, ten_truong="target_order_id") if target_order_id else None

    # Bước 1 (PG đọc ngắn): phân giải danh tính tin cậy và kiểm tra phạm vi kênh/đơn mục tiêu.
    exclude_so: str | None = None
    exclude_cskh_ord: str | None = None
    eff_ship_fee = int(shipping_fee_vnd) if shipping_fee_vnd is not None else 0
    eff_ship_disc = int(shipping_discount_vnd) if shipping_discount_vnd is not None else 0
    eff_prepaid = int(prepaid_vnd) if prepaid_vnd is not None else 0

    async with _giao_dich_pg_ngan() as conn:
        don_sua: dict[str, Any] | None = None
        if target_ord_uuid is not None:
            don_sua = await _kiem_pham_vi_don_hien_hanh(
                conn,
                target_ord_uuid,
                caller_type=caller_type,
                nguoi=nguoi_thuc_hien,
                conversation_id_ngu_canh=conv_uuid,
            )
            if ct_uuid is None and don_sua.get("contact_id") is not None and caller_type != "ai_tool":
                ct_uuid = UUID(str(don_sua["contact_id"]))
        ctx = await _phan_giai_ngu_canh_hoi_thoai_va_khach(
            conn,
            conversation_id=conv_uuid,
            contact_id=ct_uuid,
            caller_type=caller_type,
            nguoi=nguoi_thuc_hien,
            bo_qua_pham_vi_khach_truc_tiep=(don_sua is not None and don_sua.get("conversation_id") is None),
        )
        if don_sua is not None:
            if caller_type == "ai_tool" and don_sua.get("conversation_id") != ctx["conversation_id"]:
                raise LoiNghiepVuThuongMai(
                    404,
                    "CROSS_CONVERSATION_ORDER_BLOCKED",
                    "Đơn hàng không thuộc hội thoại hiện hành của khách.",
                )
            exclude_so = str(don_sua.get("erp_ma_don") or "").strip() or None
            exclude_cskh_ord = str(don_sua.get("ma_don") or "").strip() or None
            if shipping_fee_vnd is None:
                eff_ship_fee = int(don_sua.get("phi_van_chuyen") or 0)
            if shipping_discount_vnd is None:
                eff_ship_disc = min(eff_ship_fee, int(don_sua.get("shipping_fee_discount_vnd") or 0))
            if prepaid_vnd is None:
                eff_prepaid = int(don_sua.get("so_tien_da_thu") or 0)

    if eff_ship_disc > eff_ship_fee:
        raise LoiNghiepVuThuongMai(
            422,
            "SHIPPING_DISCOUNT_EXCEEDS_FEE",
            f"Giảm giá phí vận chuyển ({eff_ship_disc}) không được vượt quá phí vận chuyển gốc ({eff_ship_fee}).",
        )

    # Bước 2 (ngoài PG TX): đồng bộ bù lịch sử gộp/tách voucher còn treo (nếu có) rồi gọi RPC `quote_order` sống trên ERPNext.
    erp = await lay_nguon_erpnext_v2(adapter)
    norm_items = _chuan_hoa_gio_hang_dau_vao(items, default_warehouse=getattr(erp, "_ma_kho", ""))
    khang_dinh_khong_giu_pg_tx_qua_http("quote_order")
    if ctx.get("contact_id") is not None:
        from agent.omnichannel.identity import ContactConflict, bao_dam_dong_bo_voucher_lien_quan_ngoai_tx

        try:
            await bao_dam_dong_bo_voucher_lien_quan_ngoai_tx(
                [UUID(str(ctx["contact_id"]))],
                adapter=erp,
                fail_closed=True,
            )
        except ContactConflict as exc_vs:
            raise LoiNghiepVuThuongMai(
                503,
                "VOUCHER_MERGE_SYNC_PENDING",
                str(exc_vs),
            ) from exc_vs
    try:
        company = await erp.lay_company_mac_dinh() if hasattr(erp, "lay_company_mac_dinh") else getattr(erp, "_company", "")
        quote_req: dict[str, Any] = {
            "cskh_contact_id": str(ctx["contact_id"]),
            "company": company,
            "price_list": getattr(erp, "_pricelist", ""),
            "warehouse": getattr(erp, "_ma_kho", ""),
            "items": norm_items,
            "voucher_code": (voucher_code or "").strip() or None,
            "shipping_fee_vnd": eff_ship_fee,
            "shipping_discount_vnd": eff_ship_disc,
            "prepaid_vnd": eff_prepaid,
        }
        if exclude_so:
            quote_req["exclude_sales_order"] = exclude_so
        if exclude_cskh_ord:
            quote_req["exclude_cskh_order_id"] = exclude_cskh_ord
        kq_erp = await erp.quote_order(quote_req)
    except LoiPhanLoaiERP as exc:
        raise _chuyen_loi_erp_sang_nghiep_vu(exc) from exc

    quote_data = dict(kq_erp.get("quote") or {})
    quote_hash = str(quote_data.get("quote_hash") or kq_erp.get("quote_hash") or "").strip()
    if len(quote_hash) != 64:
        raise LoiNghiepVuThuongMai(
            502,
            "INVALID_ERP_QUOTE_HASH",
            "ERPNext trả phản hồi báo giá thiếu canonical quote_hash 64 ký tự.",
        )

    quote_items = list(quote_data.get("items") or [])
    wh_chuan = str(quote_items[0]["warehouse"]) if quote_items else str(getattr(erp, "_ma_kho", ""))
    van_tay_gio = _tinh_van_tay_gio_bao_gia(
        contact_id=ctx["contact_id"],
        target_order_id=target_ord_uuid,
        items=quote_items,
        voucher_code=quote_data.get("applied_voucher_code") or voucher_code,
        shipping_fee_vnd=int(quote_data.get("shipping_fee_vnd") or 0),
        shipping_discount_vnd=int(quote_data.get("shipping_discount_vnd") or 0),
    )

    quote_token = _sinh_quote_token()
    actor_name = _ten_nguoi_thuc_hien(nguoi_thuc_hien, caller_type=caller_type)

    # Bước 3 (PG TX ngắn): ghi bất biến Quote Snapshot và đánh dấu superseded các quote chưa xác nhận cũ hơn cùng hội thoại/đơn đích.
    async with _giao_dich_pg_ngan() as conn:
        if ctx["conversation_id"] is not None:
            await conn.execute(
                """
                UPDATE quote_snapshots
                SET status = 'superseded', updated_at = now()
                WHERE conversation_id = $1
                  AND COALESCE(target_order_id, '00000000-0000-0000-0000-000000000000'::uuid)
                      = COALESCE($2::uuid, '00000000-0000-0000-0000-000000000000'::uuid)
                  AND status = 'quoted'
                """,
                ctx["conversation_id"],
                target_ord_uuid,
            )

        snap_row = await conn.fetchrow(
            """
            INSERT INTO quote_snapshots (
                quote_token, conversation_id, contact_id, account_id, channel,
                target_order_id, price_list, company, warehouse, cart_fingerprint,
                items_json, applied_policy_code, applied_voucher_code,
                goods_subtotal_vnd, promo_discount_vnd, goods_net_total_vnd,
                shipping_fee_vnd, shipping_discount_vnd, shipping_fee_final_vnd,
                prepaid_vnd, payable_total_vnd, cod_amount_vnd,
                quote_hash, quote_payload_json, ttl_seconds,
                expires_at, status, created_by
            ) VALUES (
                $1,$2,$3,$4,$5,
                $6,$7,$8,$9,$10,
                $11,$12,$13,
                $14,$15,$16,
                $17,$18,$19,
                $20,$21,$22,
                $23,$24,$25::int,
                now() + ($25::int * interval '1 second'), 'quoted', $26
            )
            RETURNING *
            """,
            quote_token,
            ctx["conversation_id"],
            ctx["contact_id"],
            ctx["account_id"],
            ctx["channel"],
            target_ord_uuid,
            str(quote_data.get("price_list") or getattr(erp, "_pricelist", "")),
            str(company or ""),
            wh_chuan,
            van_tay_gio,
            quote_items,
            quote_data.get("applied_policy_code"),
            quote_data.get("applied_voucher_code"),
            int(
                quote_data.get("subtotal_vnd")
                if quote_data.get("subtotal_vnd") is not None
                else (quote_data.get("goods_subtotal_vnd") or 0)
            ),
            int(quote_data.get("promo_discount_vnd") or 0),
            int(quote_data.get("goods_net_total_vnd") or 0),
            int(quote_data.get("shipping_fee_vnd") or 0),
            int(quote_data.get("shipping_discount_vnd") or 0),
            int(quote_data.get("shipping_fee_final_vnd") or 0),
            int(quote_data.get("prepaid_vnd") or 0),
            int(
                quote_data.get("grand_total_vnd")
                if quote_data.get("grand_total_vnd") is not None
                else (
                    quote_data.get("payable_total_vnd")
                    or (
                        int(quote_data.get("goods_net_total_vnd") or 0)
                        + int(quote_data.get("shipping_fee_final_vnd") or 0)
                    )
                )
            ),
            int(quote_data.get("cod_amount_vnd") or 0),
            quote_hash,
            quote_data,
            int(ttl_seconds),
            actor_name,
        )
        await db.log_event(
            "commerce.quote.created",
            actor=actor_name,
            ref_id=ctx["conversation_id"] or ctx["contact_id"],
            conn=conn,
            quote_token=quote_token,
            quote_hash=quote_hash,
            payable_total_vnd=int(snap_row["payable_total_vnd"]),
            applied_policy_code=snap_row["applied_policy_code"],
            applied_voucher_code=snap_row["applied_voucher_code"],
            ttl_seconds=int(ttl_seconds),
        )

    return {
        "ok": True,
        "_nguon_tham_quyen": "promotion_engine",
        "hop_le": True,
        "quote_token": quote_token,
        "quote_hash": quote_hash,
        "status": str(snap_row["status"]),
        "contact_id": str(ctx["contact_id"]),
        "conversation_id": str(ctx["conversation_id"]) if ctx["conversation_id"] else None,
        "target_order_id": str(target_ord_uuid) if target_ord_uuid else None,
        "ttl_seconds": int(snap_row["ttl_seconds"]),
        "created_at": snap_row["created_at"].isoformat(),
        "expires_at": snap_row["expires_at"].isoformat(),
        "stock_reserved": False,
        "voucher_consumed": False,
        "quote": quote_data,
    }


# ==============================================================================
# VI.2. Gắn bằng chứng xác nhận khách hàng (`gan_bang_chung_xac_nhan_khach`) — PG0-04
# ==============================================================================

_RE_TU_CHOI_CO_DAU = re.compile(
    r"\b(?:"
    r"không\s+(?:lấy|mua|đặt|chốt|đồng\s+ý|cần)"
    r"|chưa\s+(?:chốt|lấy|mua|đặt)"
    r"|từ\s+chối"
    r"|hu[ỷy]\s*(?:đơn|báo\s+giá)?"
    r"|để\s+suy\s+nghĩ|suy\s+nghĩ\s+thêm|xem\s+thêm\s+đã|để\s+xem\s+lại"
    r"|đắt\s+quá|giá\s+cao\s+quá|bỏ\s+qua|cancel"
    r")\b"
    r"|(?:^|\s)thôi(?:\s|$|[,.!])",
    re.IGNORECASE,
)

_RE_TU_CHOI_KHONG_DAU = re.compile(
    r"\b(?:"
    r"khong\s+(?:lay|mua|dat|chot|dong\s+y|can)"
    r"|chua\s+(?:chot|lay|mua|dat)"
    r"|tu\s+choi|huy\s+(?:don|bao\s+gia)|de\s+suy\s+nghi|suy\s+nghi\s+them"
    r")\b",
    re.IGNORECASE,
)

_RE_CAU_HOI_CO_DAU = re.compile(
    r"\b(?:"
    r"cho\s+(?:chị\s+|anh\s+|mình\s+|em\s+)?hỏi"
    r"|hỏi\s+thêm|tư\s+vấn\s+thêm"
    r"|hạn\s+sử\s+dụng|hsd|thành\s+phần|cách\s+dùng"
    r"|mấy\s+ngày|khi\s+nào\s+giao|bao\s+giờ\s+giao"
    r"|bao\s+nhiêu|có\s+freeship|có\s+miễn\s+ship"
    r"|phải\s+không|đúng\s+không|được\s+không|sao\s+lại"
    r"|hả\s+(?:shop|em)|vậy\s+(?:shop|em)|chưa\s+shop"
    r")\b",
    re.IGNORECASE,
)

_RE_YEU_CAU_THAY_DOI = re.compile(
    r"\b(?:"
    r"đổi\s+(?:sang|thành|qua|giúp|cho|số\s+lượng|mã|voucher|địa\s+chỉ)"
    r"|sửa\s+(?:lại|thành|số\s+lượng|đơn)"
    r"|thêm\s+(?:giúp|cho|mã|voucher|\d+)"
    r"|lấy\s+thêm|mua\s+thêm|bỏ\s+bớt|giảm\s+bớt|bớt\s+(?:đi|còn|giá|ship|\d+)"
    r"|giảm\s+còn|tăng\s+lên"
    r"|áp\s+(?:mã|thêm|voucher)|nhập\s+mã|dùng\s+mã"
    r"|mã\s+giảm\s+giá|giảm\s+giá\s+thêm|miễn\s+ship\s+đi|freeship\s+đi"
    r")\b",
    re.IGNORECASE,
)

_RE_YEU_CAU_THAY_DOI_KHONG_DAU = re.compile(
    r"\b(?:"
    r"doi\s+(?:sang|thanh|so\s+luong|ma|voucher)"
    r"|sua\s+(?:lai|thanh|so\s+luong)"
    r"|ap\s+(?:ma|them|voucher)|them\s+voucher|bot\s+\d+"
    r")\b",
    re.IGNORECASE,
)

_RE_DIEU_KIEN_MO_HO = re.compile(
    r"\b(?:"
    r"nhưng|tuy\s+nhiên|mà\s+khoan|khoan\s+(?:đã|nha|nhé)"
    r"|từ\s+từ|đợi\s+(?:chị|anh|mình|xíu)|chờ\s+(?:chị|anh|mình|xíu)"
    r"|hỏi\s+lại|tạm\s+nhé|chốt\s+tạm|chắc\s+lấy|có\s+lẽ"
    r")\b"
    r"|(?:^|\s)nếu\s+",
    re.IGNORECASE,
)

_RE_XAC_NHAN_RO_RANG = re.compile(
    r"\b(?:"
    r"chốt\s+(?:đơn|báo\s+giá|theo\s+báo\s+giá|giúp|cho|luôn|nhé|nha|ạ|đi|lấy|\d+)"
    r"|(?:ok|oke|okay|dạ|vâng|ừ)\s+chốt"
    r"|xác\s+nhận\s+(?:đơn|đặt|báo\s+giá|mua|lấy|chốt)"
    r"|đồng\s+ý\s+(?:đơn|báo\s+giá|đặt|chốt|mua|lấy)"
    r"|lên\s+đơn(?:\s+giúp|\s+cho|\s+luôn|\s+nhé|\s+nha|\s+này)?"
    r"|(?:đặt|lấy|mua|gửi)\s+đơn\s+này"
    r")\b",
    re.IGNORECASE,
)

_RE_XAC_NHAN_RO_RANG_KHONG_DAU = re.compile(
    r"\b(?:"
    r"chot\s+(?:don|bao\s+gia|theo\s+bao\s+gia|giup|cho|luon|nhe|nha|di)"
    r"|(?:ok|oke|okay|da|vang)\s+chot"
    r"|xac\s+nhan\s+(?:don|dat|bao\s+gia|mua|chot)"
    r"|dong\s+y\s+(?:don|bao\s+gia|dat|chot)"
    r"|len\s+don\s+(?:giup|cho|luon|nhe|nay)"
    r")\b",
    re.IGNORECASE,
)

_RE_PHAN_HOI_NGAN_MO_HO = re.compile(
    r"^[\s,.!]*(?:"
    r"ok|oke|okay|ok\s+(?:em|shop|bạn|nhé|nha|ạ)"
    r"|dạ|dạ\s+vâng|vâng|vâng\s+ạ|ừ|ừm|uhm"
    r"|được|được\s+(?:em|nhé|ạ)|nhất\s+trí|rồi|xem\s+rồi|đã\s+xem|chốt"
    r")[\s,.!]*$",
    re.IGNORECASE,
)

_RE_SO_LUONG_DON_VI = re.compile(
    r"\b(\d+)\s*(?:chai|hộp|hop|tuýp|tuyp|lọ|lo|cái|cai|hũ|hu|gói|goi|miếng|mieng|bộ|set|combo|sản\s+phẩm|san\s+pham|sp)\b",
    re.IGNORECASE,
)

_RE_MA_VOUCHER_TRONG_TIN = re.compile(
    r"\b(?:voucher|coupon|ma\s+uu\s+dai|ma\s+km|ma\s+khuyen\s+mai)\s+([a-z0-9_-]{3,32})\b",
    re.IGNORECASE,
)

_RE_QUOTE_TOKEN_TRONG_TIN = re.compile(r"\b(qt_[0-9a-f]{8,})\b", re.IGNORECASE)


def _bo_dau_tieng_viet(chuoi: str) -> str:
    phan_tach = unicodedata.normalize("NFD", chuoi)
    khong_dau = "".join(ch for ch in phan_tach if unicodedata.category(ch) != "Mn")
    return khong_dau.replace("đ", "d").replace("Đ", "D")


def kiem_chung_noi_dung_xac_nhan_khach(
    noi_dung: str,
    *,
    quote_snapshot: Mapping[str, Any],
    caller_type: str = "staff",
) -> dict[str, Any]:
    """Kiểm chứng tất định nội dung tin nhắn khách hàng có thực sự xác nhận đúng `Quote Snapshot` (`V01`, `PG0-04`).

    Quy tắc fail-closed:
    - Không coi mọi tin inbound sau báo giá là xác nhận.
    - Từ chối rõ ràng khi khách từ chối/hủy, hỏi thêm thông tin, yêu cầu đổi số lượng/voucher/điều kiện,
      nhắn nội dung không liên quan hoặc xác nhận nhầm `quote_token` khác.
    - Với nội dung mơ hồ (như chỉ `"Ok"`, `"Dạ"`, `"Ừ"` hoặc kèm mệnh đề điều kiện `"nhưng..."`), trả `409`
      kèm `requires_reconfirmation=True` và `can_chuyen_nhan_vien=True` để yêu cầu xác nhận lại / chuyển người.
    """
    goc = (noi_dung or "").strip()
    if not goc:
        raise LoiNghiepVuThuongMai(
            422,
            "CONFIRMATION_MESSAGE_EMPTY",
            "Tin nhắn xác nhận của khách hàng không có nội dung văn bản hợp lệ.",
        )

    vb = re.sub(r"\s+", " ", goc.lower()).strip()
    khong_dau = _bo_dau_tieng_viet(vb)
    expected_qt = str(quote_snapshot.get("quote_token") or "").strip().lower()

    # 1. Nếu khách nhắc tường minh mã `qt_...` khác với báo giá đang gắn -> chặn nhầm báo giá
    ds_qt = [m.lower() for m in _RE_QUOTE_TOKEN_TRONG_TIN.findall(vb)]
    if expected_qt and ds_qt and any(tok != expected_qt for tok in ds_qt):
        raise LoiNghiepVuThuongMai(
            409,
            "CONFIRMATION_MESSAGE_WRONG_QUOTE_TOKEN",
            "Tin nhắn của khách đang tham chiếu sang một mã báo giá khác.",
            chi_tiet={"expected_quote_token": expected_qt, "mentioned_quote_tokens": ds_qt},
        )

    # 2. Khách từ chối / hủy / chưa đồng ý mua
    if _RE_TU_CHOI_CO_DAU.search(vb) or _RE_TU_CHOI_KHONG_DAU.search(khong_dau):
        raise LoiNghiepVuThuongMai(
            422,
            "CONFIRMATION_MESSAGE_IS_REJECTION",
            "Tin nhắn của khách thể hiện ý định từ chối hoặc chưa đồng ý chốt báo giá.",
            chi_tiet={"requires_reconfirmation": False, "can_chuyen_nhan_vien": caller_type == "ai_tool"},
        )

    # 3. Khách đang đặt câu hỏi thêm thông tin
    if "?" in goc or "？" in goc or _RE_CAU_HOI_CO_DAU.search(vb):
        raise LoiNghiepVuThuongMai(
            422,
            "CONFIRMATION_MESSAGE_IS_QUESTION",
            "Tin nhắn của khách đang hỏi thêm thông tin, chưa phải xác nhận chốt đơn.",
            chi_tiet={"requires_reconfirmation": True, "can_chuyen_nhan_vien": caller_type == "ai_tool"},
        )

    # 4. Khách yêu cầu thay đổi số lượng, sản phẩm, voucher hoặc điều kiện đơn hàng
    if _RE_YEU_CAU_THAY_DOI.search(vb) or _RE_YEU_CAU_THAY_DOI_KHONG_DAU.search(khong_dau):
        raise LoiNghiepVuThuongMai(
            409,
            "CONFIRMATION_MESSAGE_REQUESTS_CHANGE",
            "Khách yêu cầu thay đổi số lượng, voucher hoặc điều kiện đơn hàng; cần tạo báo giá sống mới.",
            chi_tiet={"requires_new_quote": True, "can_chuyen_nhan_vien": caller_type == "ai_tool"},
        )

    items_snap = thao_tac_don._items_tu_json(quote_snapshot.get("items_json"))
    sl_dong: set[int] = set()
    tong_sl_quote = 0
    for it in items_snap:
        if isinstance(it, Mapping):
            try:
                q_int = int(Decimal(str(it.get("qty") if it.get("qty") is not None else (it.get("so_luong") or 0))))
            except Exception:  # noqa: BLE001
                q_int = 0
            if q_int > 0:
                sl_dong.add(q_int)
                tong_sl_quote += q_int

    sl_nhac_toi = [int(x) for x in _RE_SO_LUONG_DON_VI.findall(vb)]
    if sl_nhac_toi and tong_sl_quote > 0:
        tap_sl_hop_le = set(sl_dong) | {tong_sl_quote}
        if any(n not in tap_sl_hop_le for n in sl_nhac_toi):
            raise LoiNghiepVuThuongMai(
                409,
                "CONFIRMATION_MESSAGE_REQUESTS_CHANGE",
                "Số lượng sản phẩm khách nêu trong tin nhắn không khớp với báo giá hiện hành; cần tạo báo giá mới.",
                chi_tiet={
                    "requires_new_quote": True,
                    "mentioned_quantities": sl_nhac_toi,
                    "quoted_total_qty": tong_sl_quote,
                },
            )

    applied_voucher = str(quote_snapshot.get("applied_voucher_code") or "").strip().upper()
    ma_voucher_nhac = [m.upper() for m in _RE_MA_VOUCHER_TRONG_TIN.findall(khong_dau)]
    if ma_voucher_nhac and any(m != applied_voucher for m in ma_voucher_nhac):
        raise LoiNghiepVuThuongMai(
            409,
            "CONFIRMATION_MESSAGE_REQUESTS_CHANGE",
            "Mã voucher trong tin nhắn của khách khác với báo giá hiện hành; cần tạo báo giá mới.",
            chi_tiet={
                "requires_new_quote": True,
                "mentioned_vouchers": ma_voucher_nhac,
                "applied_voucher_code": applied_voucher or None,
            },
        )

    # 5. Nội dung kèm điều kiện lưỡng lự / mơ hồ -> yêu cầu xác nhận lại hoặc chuyển nhân viên
    if _RE_DIEU_KIEN_MO_HO.search(vb):
        raise LoiNghiepVuThuongMai(
            409,
            "CONFIRMATION_INTENT_AMBIGUOUS",
            "Nội dung phản hồi của khách còn điều kiện lưỡng lự/mơ hồ; cần xác nhận lại rõ ràng hoặc chuyển nhân viên.",
            chi_tiet={"requires_reconfirmation": True, "can_chuyen_nhan_vien": True},
        )

    co_cum_ro_rang = bool(
        _RE_XAC_NHAN_RO_RANG.search(vb) or _RE_XAC_NHAN_RO_RANG_KHONG_DAU.search(khong_dau)
    )
    if not co_cum_ro_rang:
        if _RE_PHAN_HOI_NGAN_MO_HO.match(vb):
            raise LoiNghiepVuThuongMai(
                409,
                "CONFIRMATION_INTENT_AMBIGUOUS",
                "Phản hồi của khách quá ngắn/mơ hồ (chưa nêu rõ chốt đơn hay báo giá); cần xác nhận lại hoặc chuyển nhân viên.",
                chi_tiet={"requires_reconfirmation": True, "can_chuyen_nhan_vien": True},
            )
        raise LoiNghiepVuThuongMai(
            422,
            "CONFIRMATION_MESSAGE_NOT_AFFIRMATIVE",
            "Tin nhắn của khách không thể hiện ý định xác nhận đặt đơn / chốt báo giá.",
            chi_tiet={"requires_reconfirmation": True, "can_chuyen_nhan_vien": caller_type == "ai_tool"},
        )

    return {"intent": "explicit_confirm", "normalized_text": vb}


async def gan_bang_chung_xac_nhan_khach(
    *,
    quote_token: str,
    confirmation_message_id: UUID | str | None = None,
    staff_manual_note: str | None = None,
    conversation_id: UUID | str | None = None,
    untrusted_contact_id: Any = None,
    caller_type: str = "staff",
    nguoi_thuc_hien: Mapping[str, Any] | None = None,
    raw_args: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Xác minh và gắn bằng chứng xác nhận báo giá một lần (`PG0-04`).

    - Luồng `customer_message` (bắt buộc cho AI, hỗ trợ cả nhân viên):
      * `confirmation_message_id` tồn tại thật trong bảng `messages`, `role = 'customer'`.
      * Thuộc đúng `conversation_id`, đúng `contact_id`, đúng kênh (không phải `phong_thu`/nhóm).
      * `messages.created_at >= quote_snapshots.created_at` (xảy ra sau khi báo giá được tạo).
      * Chưa từng gắn cho bất kỳ `quote_token` nào khác (`409 CONFIRMATION_MESSAGE_ALREADY_USED`).
    - Luồng `staff_manual`:
      * Chỉ dành cho nhân viên có quyền `don.tao` hoặc `don.sua`, bắt buộc có ghi chú kiểm toán `>= 3` ký tự,
        TUYỆT ĐỐI không tạo tin nhắn khách hàng giả.
    """
    _chan_co_xac_nhan_khong_tin_cay(raw_args, ngu_canh="gắn bằng chứng xác nhận khách hàng")
    _chan_contact_id_tu_llm(
        caller_type=caller_type,
        untrusted_contact_id=untrusted_contact_id,
        raw_args=raw_args,
    )

    qt = (quote_token or "").strip()
    if not qt:
        raise LoiNghiepVuThuongMai(422, "MISSING_QUOTE_TOKEN", "Thiếu quote_token cần xác nhận.")

    if caller_type == "staff":
        _kiem_quyen_nhan_vien(
            nguoi_thuc_hien,
            ("don.tao", "don.sua", "don.duyet"),
            hanh_dong_mo_ta="xác nhận báo giá đơn hàng",
        )
    elif caller_type != "ai_tool":
        raise LoiNghiepVuThuongMai(403, "INVALID_CALLER_TYPE", f"caller_type không hợp lệ: {caller_type!r}")

    co_msg = confirmation_message_id not in (None, "")
    co_ghi_chu_nv = bool((staff_manual_note or "").strip())

    if caller_type == "ai_tool":
        if co_ghi_chu_nv or not co_msg:
            raise LoiNghiepVuThuongMai(
                422,
                "CUSTOMER_MESSAGE_EVIDENCE_REQUIRED",
                "Luồng AI bắt buộc cung cấp confirmation_message_id thật từ tin nhắn khách hàng (cấm xác nhận tay hoặc boolean).",
            )
    else:
        if not co_msg and not co_ghi_chu_nv:
            raise LoiNghiepVuThuongMai(
                422,
                "CONFIRMATION_EVIDENCE_REQUIRED",
                "Cần truyền confirmation_message_id của khách hoặc staff_manual_note (>= 3 ký tự) của nhân viên.",
            )
        if co_msg and co_ghi_chu_nv:
            raise LoiNghiepVuThuongMai(
                422,
                "AMBIGUOUS_CONFIRMATION_SOURCE",
                "Chỉ chọn một nguồn bằng chứng: confirmation_message_id hoặc staff_manual_note.",
            )

    conv_filter_uuid = _ep_uuid(conversation_id, ten_truong="conversation_id") if conversation_id else None
    msg_uuid = _ep_uuid(confirmation_message_id, ten_truong="confirmation_message_id") if co_msg else None
    actor_name = _ten_nguoi_thuc_hien(nguoi_thuc_hien, caller_type=caller_type)

    async with _giao_dich_pg_ngan() as conn:
        snap = await conn.fetchrow(
            "SELECT * FROM quote_snapshots WHERE quote_token = $1 FOR UPDATE",
            qt,
        )
        if snap is None:
            raise LoiNghiepVuThuongMai(404, "QUOTE_NOT_FOUND", f"Không tìm thấy báo giá '{qt}'.")

        # Kiểm tra phạm vi hội thoại / khách hàng của báo giá
        if snap.get("conversation_id") is not None:
            if conv_filter_uuid is not None and snap["conversation_id"] != conv_filter_uuid:
                raise LoiNghiepVuThuongMai(
                    409,
                    "QUOTE_CONVERSATION_MISMATCH",
                    "Báo giá không thuộc hội thoại đang thao tác.",
                )
            await _phan_giai_ngu_canh_hoi_thoai_va_khach(
                conn,
                conversation_id=snap["conversation_id"],
                contact_id=snap.get("contact_id"),
                caller_type=caller_type,
                nguoi=nguoi_thuc_hien,
            )
        elif caller_type == "staff":
            await _phan_giai_ngu_canh_hoi_thoai_va_khach(
                conn,
                conversation_id=None,
                contact_id=snap.get("contact_id"),
                caller_type="staff",
                nguoi=nguoi_thuc_hien,
                bo_qua_pham_vi_khach_truc_tiep=True,
            )

        bay_gio = await conn.fetchval("SELECT now()")
        if snap["expires_at"] <= bay_gio or snap["status"] == "expired":
            if snap["status"] == "quoted":
                await conn.execute(
                    "UPDATE quote_snapshots SET status = 'expired', updated_at = now() WHERE quote_token = $1",
                    qt,
                )
            raise LoiNghiepVuThuongMai(
                409,
                "QUOTE_EXPIRED",
                "Báo giá đã hết hạn hiệu lực; cần tạo báo giá mới và xác nhận lại.",
                chi_tiet={"quote_token": qt, "expires_at": snap["expires_at"].isoformat()},
            )

        if snap["status"] == "confirmed":
            # Cho phép phát lại idempotent nếu truyền ĐÚNG cùng bằng chứng vừa gắn.
            if msg_uuid is not None and snap.get("confirmation_message_id") == msg_uuid:
                return _ket_qua_xac_nhan_bao_gia(dict(snap), idempotent_replay=True)
            raise LoiNghiepVuThuongMai(
                409,
                "QUOTE_ALREADY_CONFIRMED",
                "Báo giá này đã được gắn bằng chứng xác nhận trước đó.",
            )

        if snap["status"] == "superseded":
            raise LoiNghiepVuThuongMai(
                409,
                "QUOTE_SUPERSEDED",
                "Báo giá này đã bị thay thế bởi báo giá mới hơn; vui lòng xác nhận trên báo giá mới nhất.",
                chi_tiet={"quote_token": qt, "status": "superseded"},
            )

        if snap["status"] != "quoted":
            raise LoiNghiepVuThuongMai(
                409,
                "QUOTE_NOT_CONFIRMABLE",
                f"Báo giá đang ở trạng thái '{snap['status']}', không thể gắn bằng chứng xác nhận.",
            )

        if msg_uuid is not None:
            if snap.get("conversation_id") is None:
                raise LoiNghiepVuThuongMai(
                    409,
                    "QUOTE_MISSING_CONVERSATION",
                    "Báo giá không gắn hội thoại nên không thể đối chiếu tin nhắn khách hàng.",
                )
            msg = await conn.fetchrow(
                """
                SELECT m.id, m.conversation_id, m.role, m.direction, m.content, m.created_at,
                       cv.contact_id AS conv_contact_id
                FROM messages m
                JOIN conversations cv ON cv.id = m.conversation_id
                WHERE m.id = $1
                """,
                msg_uuid,
            )
            if msg is None:
                raise LoiNghiepVuThuongMai(
                    404,
                    "CONFIRMATION_MESSAGE_NOT_FOUND",
                    f"Không tìm thấy tin nhắn xác nhận message_id='{msg_uuid}'.",
                )
            if msg["conversation_id"] != snap["conversation_id"]:
                raise LoiNghiepVuThuongMai(
                    409,
                    "CONFIRMATION_MESSAGE_WRONG_CONVERSATION",
                    "Tin nhắn xác nhận thuộc hội thoại khác, không khớp báo giá.",
                )
            if snap.get("contact_id") and msg.get("conv_contact_id") and msg["conv_contact_id"] != snap["contact_id"]:
                raise LoiNghiepVuThuongMai(
                    409,
                    "CONFIRMATION_MESSAGE_WRONG_CONTACT",
                    "Tin nhắn xác nhận không thuộc đúng khách hàng của báo giá.",
                )
            if str(msg.get("role") or "") != "customer" or str(msg.get("direction") or "inbound") != "inbound":
                raise LoiNghiepVuThuongMai(
                    422,
                    "CONFIRMATION_MESSAGE_NOT_FROM_CUSTOMER",
                    "Tin nhắn bằng chứng phải là tin chiều vào (inbound) từ chính khách hàng (role='customer').",
                )
            if not str(msg.get("content") or "").strip():
                raise LoiNghiepVuThuongMai(
                    422,
                    "CONFIRMATION_MESSAGE_EMPTY",
                    "Tin nhắn xác nhận của khách hàng không có nội dung văn bản hợp lệ.",
                )
            if msg["created_at"] < snap["created_at"]:
                raise LoiNghiepVuThuongMai(
                    409,
                    "CONFIRMATION_MESSAGE_PRECEDES_QUOTE",
                    "Tin nhắn xác nhận xảy ra TRƯỚC thời điểm tạo báo giá nên không hợp lệ (PG0-04).",
                    chi_tiet={
                        "message_created_at": msg["created_at"].isoformat(),
                        "quote_created_at": snap["created_at"].isoformat(),
                    },
                )

            # V01 / PG0-04 / TI-F04: Không coi mọi tin inbound sau báo giá là xác nhận;
            # kiểm chứng tất định ý định xác nhận và sự nhất quán với Quote Snapshot.
            kiem_chung_noi_dung_xac_nhan_khach(
                str(msg["content"]),
                quote_snapshot=snap,
                caller_type=caller_type,
            )

            da_dung_cho_quote_khac = await conn.fetchval(
                "SELECT quote_token FROM quote_snapshots WHERE confirmation_message_id = $1",
                msg_uuid,
            )
            if da_dung_cho_quote_khac is not None:
                raise LoiNghiepVuThuongMai(
                    409,
                    "CONFIRMATION_MESSAGE_ALREADY_USED",
                    f"Tin nhắn '{msg_uuid}' đã được dùng làm bằng chứng cho báo giá khác ('{da_dung_cho_quote_khac}').",
                )

            try:
                snap_sau = await conn.fetchrow(
                    """
                    UPDATE quote_snapshots
                    SET status = 'confirmed',
                        confirmation_source = 'customer_message',
                        confirmation_message_id = $2,
                        confirmation_message_created_at = $3,
                        confirmed_at = now(),
                        confirmed_by = $4,
                        updated_at = now()
                    WHERE quote_token = $1
                    RETURNING *
                    """,
                    qt,
                    msg_uuid,
                    msg["created_at"],
                    actor_name,
                )
            except asyncpg.UniqueViolationError as exc:
                raise LoiNghiepVuThuongMai(
                    409,
                    "CONFIRMATION_MESSAGE_ALREADY_USED",
                    f"Tin nhắn '{msg_uuid}' vừa được gắn cho báo giá khác.",
                ) from exc
        else:
            ghi_chu = (staff_manual_note or "").strip()
            if len(ghi_chu) < 3:
                raise LoiNghiepVuThuongMai(
                    422,
                    "STAFF_CONFIRMATION_NOTE_TOO_SHORT",
                    "Ghi chú xác nhận thủ công của nhân viên phải có tối thiểu 3 ký tự.",
                )
            snap_sau = await conn.fetchrow(
                """
                UPDATE quote_snapshots
                SET status = 'confirmed',
                    confirmation_source = 'staff_manual',
                    confirmation_message_id = NULL,
                    confirmation_message_created_at = NULL,
                    confirmed_at = now(),
                    confirmed_by = $2,
                    staff_confirmation_note = $3,
                    updated_at = now()
                WHERE quote_token = $1
                RETURNING *
                """,
                qt,
                actor_name,
                ghi_chu[:500],
            )

        await db.log_event(
            "commerce.quote.confirmed",
            actor=actor_name,
            ref_id=snap_sau["conversation_id"] or snap_sau["contact_id"],
            conn=conn,
            quote_token=qt,
            confirmation_source=snap_sau["confirmation_source"],
            confirmation_message_id=str(msg_uuid) if msg_uuid else None,
        )
        return _ket_qua_xac_nhan_bao_gia(dict(snap_sau), idempotent_replay=False)


def _ket_qua_xac_nhan_bao_gia(snap: Mapping[str, Any], *, idempotent_replay: bool) -> dict[str, Any]:
    return {
        "ok": True,
        "idempotent_replay": idempotent_replay,
        "quote_token": str(snap["quote_token"]),
        "quote_hash": str(snap["quote_hash"]),
        "status": str(snap["status"]),
        "confirmation_source": str(snap["confirmation_source"]),
        "confirmation_message_id": (
            str(snap["confirmation_message_id"]) if snap.get("confirmation_message_id") else None
        ),
        "confirmed_by": snap.get("confirmed_by"),
        "confirmed_at": snap["confirmed_at"].isoformat() if snap.get("confirmed_at") else None,
        "expires_at": snap["expires_at"].isoformat(),
    }


# ==============================================================================
# VI.3. Tạo yêu cầu đơn hàng chờ duyệt (`tao_order_request_cho_duyet`) — DH-02, TK-07
# ==============================================================================


async def tao_order_request_cho_duyet(
    *,
    quote_token: str,
    khach_ten: str,
    khach_sdt: str,
    khach_dia_chi: str,
    ghi_chu: str | None = None,
    conversation_id: UUID | str | None = None,
    caller_type: str = "staff",
    nguoi_thuc_hien: Mapping[str, Any] | None = None,
    ly_do_cho_duyet: str | None = None,
    raw_args: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Tạo `Order Request` chờ nhân viên duyệt, tách biệt hoàn toàn khỏi `Commercial Order`.

    Bất biến bắt buộc:
    - Chưa tạo `Sales Order` trên ERPNext (`erp_ma_don IS NULL`, `erp_order_revision = 0`).
    - Chưa giữ hàng (`trang_thai_giu_hang = 'chua_giu'`, `0` SRE).
    - Chưa trừ kho PostgreSQL (`0` dòng ghi `ton_kho` / `kho_bien_dong`).
    - Chưa tiêu thụ lượt voucher (`0` `CSKH Coupon Usage`).
    - Bảo toàn 3 mức ủy quyền AI (`WP-CM-02`): nếu hành động `tao_don` đang ở `khong_su_dung`,
      từ chối ngay thay vì tự nâng quyền AI.
    """
    _chan_co_xac_nhan_khong_tin_cay(raw_args, ngu_canh="tạo yêu cầu đặt hàng chờ duyệt")
    _chan_contact_id_tu_llm(caller_type=caller_type, raw_args=raw_args)

    qt = (quote_token or "").strip()
    if not qt:
        raise LoiNghiepVuThuongMai(422, "MISSING_QUOTE_TOKEN", "Thiếu quote_token khi tạo đơn chờ duyệt.")

    ten_sach, sdt_sach, dc_sach, thieu, loi_dia_gioi = thao_tac_don.kiem_tra_thong_tin_giao_hang(
        khach_ten, khach_sdt, khach_dia_chi
    )
    if thieu:
        raise LoiNghiepVuThuongMai(
            422,
            "MISSING_SHIPPING_INFO",
            f"Thông tin nhận hàng còn thiếu: {', '.join(thieu)}.",
            chi_tiet={"thieu": thieu},
        )
    if loi_dia_gioi:
        raise LoiNghiepVuThuongMai(
            422,
            "CONFLICTING_SHIPPING_ADDRESS",
            loi_dia_gioi,
        )

    conv_filter_uuid = _ep_uuid(conversation_id, ten_truong="conversation_id") if conversation_id else None

    if caller_type == "staff":
        _kiem_quyen_nhan_vien(
            nguoi_thuc_hien,
            ("don.tao",),
            hanh_dong_mo_ta="tạo yêu cầu đơn hàng chờ duyệt",
        )
    elif caller_type == "ai_tool":
        if conv_filter_uuid is None:
            raise LoiNghiepVuThuongMai(422, "CONVERSATION_REQUIRED_FOR_AI", "AI bắt buộc truyền conversation_id.")
        quyet = await uy_quyen.quyet_dinh("tao_don", conv_filter_uuid)
        if quyet.bi_cam:
            raise LoiNghiepVuThuongMai(
                403,
                "AI_ACTION_DISABLED",
                "Chính sách ủy quyền hiện tại đặt 'Tạo đơn hàng' ở mức Không sử dụng — AI chỉ chuyển nhân viên.",
            )
    else:
        raise LoiNghiepVuThuongMai(403, "INVALID_CALLER_TYPE", f"caller_type không hợp lệ: {caller_type!r}")

    actor_name = _ten_nguoi_thuc_hien(nguoi_thuc_hien, caller_type=caller_type)

    async with _giao_dich_pg_ngan() as conn:
        snap = await conn.fetchrow(
            "SELECT * FROM quote_snapshots WHERE quote_token = $1 FOR UPDATE",
            qt,
        )
        if snap is None:
            raise LoiNghiepVuThuongMai(404, "QUOTE_NOT_FOUND", f"Không tìm thấy báo giá '{qt}'.")

        if conv_filter_uuid is not None and snap.get("conversation_id") != conv_filter_uuid:
            raise LoiNghiepVuThuongMai(
                409,
                "QUOTE_CONVERSATION_MISMATCH",
                "Báo giá không thuộc hội thoại hiện tại.",
            )

        ctx = await _phan_giai_ngu_canh_hoi_thoai_va_khach(
            conn,
            conversation_id=snap.get("conversation_id"),
            contact_id=snap.get("contact_id"),
            caller_type=caller_type,
            nguoi=nguoi_thuc_hien,
            bo_qua_pham_vi_khach_truc_tiep=(snap.get("conversation_id") is None),
        )

        # Idempotent replay nếu báo giá này đã tạo Order Request chờ duyệt từ trước
        if snap["status"] == "order_request_pending" and snap.get("consumed_order_id") is not None:
            don_cu = await conn.fetchrow("SELECT * FROM orders WHERE id = $1", snap["consumed_order_id"])
            if don_cu is not None:
                return _ket_qua_order_request_cho_duyet(dict(don_cu), idempotent_replay=True)

        bay_gio = await conn.fetchval("SELECT now()")
        if snap["expires_at"] <= bay_gio or snap["status"] == "expired":
            raise LoiNghiepVuThuongMai(
                409,
                "QUOTE_EXPIRED",
                "Báo giá đã hết hạn hiệu lực; cần tạo báo giá sống mới trước khi gửi duyệt.",
            )
        if snap["status"] != "confirmed" or not snap.get("confirmation_source"):
            raise LoiNghiepVuThuongMai(
                409,
                "QUOTE_CONFIRMATION_REQUIRED",
                "Báo giá chưa có bằng chứng xác nhận hợp lệ nên chưa thể tạo yêu cầu đặt hàng.",
            )
        if caller_type == "ai_tool" and snap.get("confirmation_source") != "customer_message":
            raise LoiNghiepVuThuongMai(
                403,
                "CUSTOMER_MESSAGE_EVIDENCE_REQUIRED",
                "Đơn do AI khởi tạo bắt buộc có bằng chứng tin nhắn xác nhận từ chính khách hàng.",
            )

        quote_payload = thao_tac_don._dict_tu_json(snap["quote_payload_json"])
        quote_items = list(quote_payload.get("items") or [])
        items_json_don = _dong_items_json_tu_quote(quote_items)

        don_row: dict[str, Any] | None = None
        for _ in range(5):
            ma_don = _sinh_ma_don_b1()
            try:
                async with conn.transaction():
                    r_ins = await conn.fetchrow(
                        """
                        INSERT INTO orders (
                            ma_don, conversation_id, contact_id, channel,
                            khach_ten, khach_sdt, khach_dia_chi, items,
                            tong_tien, phi_van_chuyen, shipping_fee_discount_vnd,
                            goods_subtotal_vnd, promo_discount_vnd, goods_net_total_vnd,
                            payable_total_vnd, applied_policy_code, applied_voucher_code,
                            quote_token_goc, che_do_giao_dich, erp_order_revision,
                            trang_thai, tao_boi, ghi_chu,
                            trang_thai_phe_duyet, trang_thai_thuong_mai, trang_thai_giu_hang,
                            trang_thai_van_chuyen, trang_thai_thanh_toan, trang_thai_doi_tra,
                            trang_thai_hoan_tien, trang_thai_dong_bo
                        ) VALUES (
                            $1,$2,$3,$4,
                            $5,$6,$7,$8,
                            $9,$10,$11,
                            $12,$13,$9,
                            $14,$15,$16,
                            $17,'b1_lean',0,
                            'cho_duyet',$18,$19,
                            'cho_duyet','yeu_cau_dat_hang','chua_giu',
                            'chua_tao_van_don','chua_thanh_toan','khong_co',
                            'khong_can','chua_dong_bo'
                        )
                        RETURNING *
                        """,
                        ma_don,
                        ctx["conversation_id"],
                        ctx["contact_id"],
                        ctx["channel"],
                        ten_sach,
                        sdt_sach,
                        dc_sach,
                        items_json_don,
                        int(snap["goods_net_total_vnd"]),
                        int(snap["shipping_fee_vnd"]),
                        int(snap["shipping_discount_vnd"]),
                        int(snap["goods_subtotal_vnd"]),
                        int(snap["promo_discount_vnd"]),
                        int(snap["payable_total_vnd"]),
                        snap["applied_policy_code"],
                        snap["applied_voucher_code"],
                        qt,
                        actor_name,
                        (ghi_chu or ly_do_cho_duyet or "").strip()[:500] or None,
                    )
                    don_row = dict(r_ins)
                    break
            except asyncpg.UniqueViolationError as exc:
                if getattr(exc, "constraint_name", None) == "orders_ma_don_key":
                    continue
                raise

        if don_row is None:
            raise RuntimeError("Không sinh được mã đơn duy nhất sau 5 lần thử.")

        await _dong_bo_bang_order_items_trong_tx(
            conn,
            order_id=don_row["id"],
            quote_items=quote_items,
            revision_no=0,
        )
        await conn.execute(
            """
            UPDATE quote_snapshots
            SET status = 'order_request_pending',
                consumed_order_id = $2,
                updated_at = now()
            WHERE quote_token = $1
            """,
            qt,
            don_row["id"],
        )
        await db.log_event(
            "commerce.order_request.created",
            actor=actor_name,
            ref_id=don_row["id"],
            conn=conn,
            ma_don=don_row["ma_don"],
            quote_token=qt,
            payable_total_vnd=int(don_row["payable_total_vnd"]),
            stock_reserved=False,
            voucher_consumed=False,
        )

    await thong_bao_noi_bo.bao_can_duyet_don(
        don_row["id"],
        conversation_id=don_row.get("conversation_id"),
        ma_don=str(don_row["ma_don"]),
    )
    return _ket_qua_order_request_cho_duyet(don_row, idempotent_replay=False)


def _ket_qua_order_request_cho_duyet(don_row: Mapping[str, Any], *, idempotent_replay: bool) -> dict[str, Any]:
    ma_don = str(don_row["ma_don"])
    hop_dong = kiem_soat_giao_dich.tao_hop_dong_ket_qua(
        loai_giao_dich="tao_don",
        ten_cong_cu="tao_order_request_cho_duyet",
        trang_thai_ket_qua="cho_phe_duyet",
        ma_tham_chieu=ma_don,
        bang_chung_xac_thuc=("trang_thai_phe_duyet=cho_duyet", "giu_hang=chua_giu"),
        huong_dan_phan_hoi=(
            "Yêu cầu đặt hàng đang chờ nhân viên phê duyệt; hệ thống chưa chốt Sales Order và chưa giữ hàng."
        ),
    )
    return {
        "ok": True,
        "http_status": 200 if idempotent_replay else 201,
        "idempotent_replay": idempotent_replay,
        "trang_thai_giao_dich": "cho_phe_duyet",
        "order_id": str(don_row["id"]),
        "ma_don": ma_don,
        "erp_ma_don": None,
        "erp_order_revision": 0,
        "stock_reserved": False,
        "voucher_consumed": False,
        "payable_total_vnd": int(don_row["payable_total_vnd"]),
        "trang_thai": don_row["trang_thai"],
        "axes": {
            "phe_duyet": don_row["trang_thai_phe_duyet"],
            "thuong_mai": don_row["trang_thai_thuong_mai"],
            "giu_hang": don_row["trang_thai_giu_hang"],
            "van_chuyen": don_row["trang_thai_van_chuyen"],
            "thanh_toan": don_row["trang_thai_thanh_toan"],
            "doi_tra": don_row["trang_thai_doi_tra"],
            "hoan_tien": don_row["trang_thai_hoan_tien"],
            "dong_bo": don_row["trang_thai_dong_bo"],
        },
        "_hop_dong_giao_dich": hop_dong,
    }


# ==============================================================================
# VI.4. Duyệt và xác nhận đơn hàng (`duyet_va_xac_nhan_don`) — Luồng 11 bước bắt buộc
# ==============================================================================


async def _kiem_khong_lach_duyet_bat_buoc_khi_chi_co_don_tao(
    conn: Any,
    *,
    conversation_id: UUID | None,
    contact_id: UUID | None,
    nguoi_thuc_hien: Mapping[str, Any] | None,
) -> None:
    """Chặn người chỉ có `don.tao` (không có `don.duyet`) tạo đơn xác nhận trực tiếp để lách hàng đợi `cho_duyet` (`V01`)."""
    if nguoi_thuc_hien and duoc_phep(dict(nguoi_thuc_hien), "don.duyet"):
        return

    don_cho = await conn.fetchrow(
        """
        SELECT id, ma_don, payable_total_vnd
        FROM orders
        WHERE (
            ($1::uuid IS NOT NULL AND conversation_id = $1)
            OR ($1::uuid IS NULL AND contact_id = $2)
        )
          AND trang_thai_phe_duyet = 'cho_duyet'
          AND trang_thai_thuong_mai = 'yeu_cau_dat_hang'
          AND COALESCE(trang_thai, '') <> 'da_huy'
        ORDER BY created_at DESC
        LIMIT 1
        """,
        conversation_id,
        contact_id,
    )
    if don_cho is not None:
        raise LoiNghiepVuThuongMai(
            403,
            "PENDING_ORDER_APPROVAL_REQUIRED",
            f"Khách hàng/hội thoại đang có đơn chờ phê duyệt bắt buộc ({don_cho['ma_don']}); "
            "tài khoản chỉ có quyền don.tao (chưa có don.duyet) không được xác nhận trực tiếp đơn mới để lách quy trình duyệt.",
            chi_tiet={
                "required_permission": "don.duyet",
                "pending_order_id": str(don_cho["id"]),
                "pending_ma_don": str(don_cho["ma_don"]),
            },
        )

    if conversation_id is not None:
        dx_cho = await conn.fetchrow(
            """
            SELECT id, order_id
            FROM ai_de_xuat
            WHERE conversation_id = $1
              AND hanh_dong = 'tao_don'
              AND trang_thai = 'cho_duyet'
            ORDER BY tao_luc DESC
            LIMIT 1
            """,
            conversation_id,
        )
        if dx_cho is not None:
            raise LoiNghiepVuThuongMai(
                403,
                "PENDING_ORDER_APPROVAL_REQUIRED",
                "Hội thoại đang có đề xuất tạo đơn chờ phê duyệt bắt buộc; "
                "tài khoản không có quyền phê duyệt (don.duyet) không được lách qua xác nhận trực tiếp.",
                chi_tiet={
                    "required_permission": "don.duyet",
                    "pending_proposal_id": str(dx_cho["id"]),
                },
            )


async def duyet_va_xac_nhan_don(
    *,
    quote_token: str | None = None,
    order_id: UUID | str | None = None,
    idempotency_key: str | None = None,
    khach_ten: str | None = None,
    khach_sdt: str | None = None,
    khach_dia_chi: str | None = None,
    ghi_chu: str | None = None,
    conversation_id: UUID | str | None = None,
    erp_customer_override: str | None = None,
    send_notification: bool = True,
    max_attempts: int = MAX_ATTEMPTS_MAC_DINH,
    caller_type: str = "staff",
    nguoi_thuc_hien: Mapping[str, Any] | None = None,
    raw_args: Mapping[str, Any] | None = None,
    adapter: Any = None,
    _truoc_khi_goi_erp: Callable[[dict[str, Any]], Awaitable[None]] | None = None,
    _sau_khi_erp_commit_truoc_projection: Callable[[dict[str, Any], dict[str, Any]], Awaitable[None]] | None = None,
) -> dict[str, Any]:
    """Thực thi đầy đủ 11 bước xác nhận đơn hàng nguyên tử với Quote Snapshot & Durable Command:

    1. Kiểm tra người thực hiện và quyền (`don.duyet` cho duyệt đơn chờ duyệt; `don.tao`/`don.duyet` cho nhân viên tạo thẳng;
       ma trận 3 cấp + ngưỡng `WP-CM-02` cho AI, cấm nâng quyền AI).
    2. Kiểm tra phạm vi kênh/khách hàng (`account_memberships`, loại trừ `phong_thu`/nhóm).
    3. Kiểm tra Quote Snapshot và bằng chứng xác nhận (`PG0-04`).
    4. Kiểm tra sống giá, khuyến mãi, tồn kho và phân giải `Customer` ERPNext (ngoài PG TX).
    5-7. Trong PG TX 1 ngắn: claim nguyên tử `quote_token` (`in_flight`), ghi `commerce_commands` (`dispatched`),
         commit và ĐÓNG hoàn toàn kết nối PostgreSQL.
    8-9. Gọi `confirm_sales_order_atomic` qua Adapter v2 (0 giữ PG TX qua HTTP) và phân loại kết quả.
    10-11. Trong PG TX 2 ngắn: cập nhật Order Projection 8 trục, `order_items`, `order_erp_revisions`,
           nhật ký kiểm toán và xếp hàng thông báo `DH-29` qua `OutboundService` khi và chỉ khi đã xác thực.
    """
    _chan_co_xac_nhan_khong_tin_cay(raw_args, ngu_canh="duyệt và xác nhận đơn")
    _chan_contact_id_tu_llm(caller_type=caller_type, raw_args=raw_args)
    if isinstance(raw_args, Mapping):
        chan_tham_so_gia_uu_dai_khong_tin_cay(raw_args, ngu_canh="duyet_va_xac_nhan_don")

    ord_uuid = _ep_uuid(order_id, ten_truong="order_id") if order_id else None
    conv_filter_uuid = _ep_uuid(conversation_id, ten_truong="conversation_id") if conversation_id else None
    idem_input = (idempotency_key or "").strip()

    # Bước 1: Kiểm tra người thực hiện và thẩm quyền RBAC / Ủy quyền AI
    if caller_type == "staff":
        quyen_can = ("don.duyet",) if ord_uuid is not None else ("don.tao", "don.duyet")
        _kiem_quyen_nhan_vien(
            nguoi_thuc_hien,
            quyen_can,
            hanh_dong_mo_ta="phê duyệt và xác nhận đơn hàng" if ord_uuid else "tạo và xác nhận đơn hàng",
        )
    elif caller_type == "ai_tool":
        if ord_uuid is not None:
            await db.log_event(
                "commerce.security.blocked",
                actor="agent",
                ref_id=ord_uuid,
                ly_do="AI cố phê duyệt Order Request đang chờ nhân viên duyệt",
            )
            raise LoiNghiepVuThuongMai(
                403,
                "AI_CANNOT_APPROVE_PENDING_ORDER",
                "AI không có quyền phê duyệt đơn hàng đang chờ duyệt (chặn leo thang đặc quyền WP-CM-02).",
            )
        if conv_filter_uuid is None:
            raise LoiNghiepVuThuongMai(422, "CONVERSATION_REQUIRED_FOR_AI", "AI bắt buộc truyền conversation_id.")
        quyet = await uy_quyen.quyet_dinh("tao_don", conv_filter_uuid)
        if quyet.bi_cam:
            raise LoiNghiepVuThuongMai(
                403,
                "AI_ACTION_DISABLED",
                "Hành động 'Tạo đơn hàng' đang ở mức Không sử dụng — AI không được tự xác nhận đơn.",
            )
        if quyet.can_duyet:
            raise LoiNghiepVuThuongMai(
                403,
                "AI_APPROVAL_REQUIRED",
                f"{quyet.ly_do_duyet()} — AI phải tạo yêu cầu đơn chờ duyệt thay vì chốt thẳng.",
            )
    else:
        raise LoiNghiepVuThuongMai(403, "INVALID_CALLER_TYPE", f"caller_type không hợp lệ: {caller_type!r}")

    actor_name = _ten_nguoi_thuc_hien(nguoi_thuc_hien, caller_type=caller_type)
    actor_type_db = "ai_tool" if caller_type == "ai_tool" else "staff"

    # Bước 2 & 3 (PG đọc/kiểm ngắn): Kiểm tra phạm vi đơn/khách, Quote Snapshot & bằng chứng xác nhận
    async with _giao_dich_pg_ngan() as conn:
        # Nếu caller gửi lại một `idempotency_key` đã tồn tại, xử lý replay/mismatch ngay sau khi qua RBAC!
        if idem_input:
            existing_early = await conn.fetchrow(
                "SELECT * FROM commerce_commands WHERE idempotency_key = $1",
                idem_input,
            )
        else:
            existing_early = None

        don_goc: dict[str, Any] | None = None
        if ord_uuid is not None:
            don_goc = await _kiem_pham_vi_don_hien_hanh(
                conn,
                ord_uuid,
                caller_type=caller_type,
                nguoi=nguoi_thuc_hien,
                conversation_id_ngu_canh=conv_filter_uuid,
            )
            qt_hieu_luc = (quote_token or don_goc.get("quote_token_goc") or "").strip()
        elif existing_early is not None:
            don_goc = await _kiem_pham_vi_don_hien_hanh(
                conn,
                UUID(str(existing_early["order_id"])),
                caller_type=caller_type,
                nguoi=nguoi_thuc_hien,
                conversation_id_ngu_canh=conv_filter_uuid,
            )
            qt_hieu_luc = (quote_token or existing_early.get("quote_token") or don_goc.get("quote_token_goc") or "").strip()
        else:
            qt_hieu_luc = (quote_token or "").strip()

        if not qt_hieu_luc:
            raise LoiNghiepVuThuongMai(422, "MISSING_QUOTE_TOKEN", "Thiếu quote_token để xác nhận đơn hàng.")

        snap_doc = await conn.fetchrow("SELECT * FROM quote_snapshots WHERE quote_token = $1", qt_hieu_luc)
        if snap_doc is None:
            raise LoiNghiepVuThuongMai(404, "QUOTE_NOT_FOUND", f"Không tìm thấy báo giá '{qt_hieu_luc}'.")

        # Chặn lách quy trình duyệt (V01): nếu quote_token đã gắn với một Order Request `cho_duyet`
        # (hoặc đơn gốc có `trang_thai_phe_duyet = 'cho_duyet'`), bắt buộc phải có `don.duyet` (cấm AI và cấm `don.tao` đơn lẻ).
        la_duyet_don_cho = (
            ord_uuid is not None
            or str(snap_doc["status"]) == "order_request_pending"
            or (don_goc is not None and str(don_goc.get("trang_thai_phe_duyet") or "") == "cho_duyet")
            or (existing_early is None and snap_doc.get("consumed_order_id") is not None)
        )
        if la_duyet_don_cho:
            if caller_type == "ai_tool":
                raise LoiNghiepVuThuongMai(
                    403,
                    "AI_CANNOT_APPROVE_PENDING_ORDER",
                    "AI không có quyền phê duyệt đơn hàng đang chờ duyệt (chặn leo thang đặc quyền WP-CM-02).",
                )
            _kiem_quyen_nhan_vien(
                nguoi_thuc_hien,
                ("don.duyet",),
                hanh_dong_mo_ta="phê duyệt đơn hàng đang chờ duyệt",
            )

        ctx = await _phan_giai_ngu_canh_hoi_thoai_va_khach(
            conn,
            conversation_id=snap_doc.get("conversation_id"),
            contact_id=snap_doc.get("contact_id"),
            caller_type=caller_type,
            nguoi=nguoi_thuc_hien,
            bo_qua_pham_vi_khach_truc_tiep=(snap_doc.get("conversation_id") is None),
        )
        if conv_filter_uuid is not None and ctx["conversation_id"] != conv_filter_uuid:
            raise LoiNghiepVuThuongMai(409, "QUOTE_CONVERSATION_MISMATCH", "Báo giá không thuộc hội thoại hiện hành.")

        if caller_type == "staff" and not la_duyet_don_cho and existing_early is None:
            if ctx["conversation_id"] is not None:
                await uy_quyen.het_han_qua_han(ctx["conversation_id"])
            await _kiem_khong_lach_duyet_bat_buoc_khi_chi_co_don_tao(
                conn,
                conversation_id=ctx["conversation_id"],
                contact_id=ctx["contact_id"],
                nguoi_thuc_hien=nguoi_thuc_hien,
            )

        ten_nhan = khach_ten if khach_ten is not None else (don_goc["khach_ten"] if don_goc else ctx["contact_name"])
        sdt_nhan = khach_sdt if khach_sdt is not None else (don_goc["khach_sdt"] if don_goc else ctx["contact_phone"])
        dc_nhan = khach_dia_chi if khach_dia_chi is not None else (don_goc["khach_dia_chi"] if don_goc else "")
        ghi_chu_nhan = ghi_chu if ghi_chu is not None else (don_goc.get("ghi_chu") if don_goc else "")

        ten_sach, sdt_sach, dc_sach, thieu, loi_dia_gioi = thao_tac_don.kiem_tra_thong_tin_giao_hang(
            ten_nhan, sdt_nhan, dc_nhan
        )
        if thieu:
            raise LoiNghiepVuThuongMai(
                422,
                "MISSING_SHIPPING_INFO",
                f"Thông tin người nhận còn thiếu: {', '.join(thieu)}.",
                chi_tiet={"thieu": thieu},
            )
        if loi_dia_gioi:
            raise LoiNghiepVuThuongMai(422, "CONFLICTING_SHIPPING_ADDRESS", loi_dia_gioi)

        if caller_type == "ai_tool":
            nguong = await uy_quyen.nguong_tao_don()
            if int(snap_doc["payable_total_vnd"]) >= int(nguong):
                raise LoiNghiepVuThuongMai(
                    403,
                    "AI_ORDER_EXCEEDS_AUTO_THRESHOLD",
                    f"Giá trị đơn ({int(snap_doc['payable_total_vnd']):,}đ) đạt/vượt ngưỡng tự chốt ({int(nguong):,}đ) — "
                    "AI bắt buộc tạo yêu cầu đơn chờ duyệt.",
                )
            if snap_doc.get("confirmation_source") != "customer_message":
                raise LoiNghiepVuThuongMai(
                    403,
                    "CUSTOMER_MESSAGE_EVIDENCE_REQUIRED",
                    "AI chỉ được chốt đơn khi có bằng chứng tin nhắn xác nhận từ khách hàng.",
                )
            msg_xn = await conn.fetchrow(
                "SELECT id, content, created_at FROM messages WHERE id = $1",
                snap_doc.get("confirmation_message_id"),
            )
            if msg_xn is None:
                raise LoiNghiepVuThuongMai(
                    409,
                    "CONFIRMATION_MESSAGE_NOT_FOUND",
                    "Không tìm thấy bản ghi tin nhắn xác nhận đã gắn cho báo giá.",
                )
            kiem_chung_noi_dung_xac_nhan_khach(
                str(msg_xn["content"] or ""),
                quote_snapshot=snap_doc,
                caller_type="ai_tool",
            )
            # Fail-closed trước WP-CM-10: nếu sau tin xác nhận khách vừa nhắn thêm một tin mới
            # (đổi ý, hỏi thêm, sửa số lượng...), AI tuyệt đối không tự chốt mà phải dừng để kiểm tra lại.
            tin_moi_hon = await conn.fetchrow(
                """
                SELECT id, content, created_at
                FROM messages
                WHERE conversation_id = $1
                  AND role = 'customer'
                  AND COALESCE(direction, 'inbound') = 'inbound'
                  AND created_at > $2
                  AND id <> $3
                ORDER BY created_at DESC
                LIMIT 1
                """,
                snap_doc["conversation_id"],
                msg_xn["created_at"],
                msg_xn["id"],
            )
            if tin_moi_hon is not None:
                raise LoiNghiepVuThuongMai(
                    409,
                    "SUBSEQUENT_CUSTOMER_MESSAGE_REQUIRES_REVIEW",
                    "Khách hàng vừa gửi thêm tin nhắn mới sau thời điểm xác nhận báo giá; "
                    "tạm chặn AI tự chốt đơn để xác nhận lại hoặc chuyển nhân viên.",
                    chi_tiet={
                        "newer_message_id": str(tin_moi_hon["id"]),
                        "can_chuyen_nhan_vien": True,
                    },
                )

        # Nếu là replay của `idempotency_key` đã tồn tại, đối chiếu payload và trả kết quả ngay!
        if existing_early is not None:
            if ord_uuid is not None and UUID(str(existing_early["order_id"])) != ord_uuid:
                raise LoiNghiepVuThuongMai(
                    409,
                    "IDEMPOTENCY_PAYLOAD_MISMATCH",
                    f"Idempotency key '{idem_input}' đã gắn với đơn hàng khác.",
                )
            payload_da_luu = thao_tac_don._dict_tu_json(existing_early["canonical_payload"])
            quote_items_snap = list(thao_tac_don._dict_tu_json(snap_doc["quote_payload_json"]).get("items") or [])
            payload_ung_vien = {
                "idempotency_key": idem_input,
                "cskh_order_id": str(existing_early["cskh_order_id"]),
                "cskh_contact_id": str(ctx["contact_id"]),
                "customer": str(erp_customer_override or payload_da_luu.get("customer") or ""),
                "company": str(snap_doc["company"]),
                "warehouse": str(snap_doc["warehouse"]),
                "price_list": str(snap_doc["price_list"]),
                "expected_quote_hash": str(snap_doc["quote_hash"]),
                "items": [
                    {"item_code": it["item_code"], "warehouse": it["warehouse"], "qty": int(Decimal(str(it["qty"])))}
                    for it in quote_items_snap
                ],
                "voucher_code": snap_doc["applied_voucher_code"],
                "shipping_fee_vnd": int(snap_doc["shipping_fee_vnd"]),
                "shipping_discount_vnd": int(snap_doc["shipping_discount_vnd"]),
                "prepaid_vnd": int(payload_da_luu.get("prepaid_vnd") or 0),
                "receiver_info": {
                    "receiver_name": ten_sach,
                    "receiver_phone": sdt_sach,
                    "shipping_address": dc_sach,
                    "shipping_note": str(ghi_chu_nhan or ""),
                },
            }
            replay = await _kiem_tra_replay_idempotency_neu_da_co(
                conn,
                idempotency_key=idem_input,
                expected_command_type="confirm_order",
                expected_request_hash=tinh_request_hash_chuan(payload_ung_vien),
                loai_giao_dich="tao_don",
                ten_cong_cu="duyet_va_xac_nhan_don",
            )
            if replay is not None:
                return replay

        bay_gio_kiem = await conn.fetchval("SELECT now()")
        if snap_doc["expires_at"] <= bay_gio_kiem or snap_doc["status"] == "expired":
            if snap_doc["status"] in ("quoted", "confirmed", "order_request_pending"):
                await conn.execute(
                    "UPDATE quote_snapshots SET status = 'expired', updated_at = now() WHERE quote_token = $1",
                    qt_hieu_luc,
                )
            raise LoiNghiepVuThuongMai(
                409,
                "QUOTE_EXPIRED",
                "Báo giá đã hết hạn hiệu lực (DA-03); cần tạo báo giá sống mới và xác nhận lại.",
            )
        if not snap_doc.get("confirmation_source") or snap_doc.get("confirmed_at") is None:
            raise LoiNghiepVuThuongMai(
                409,
                "QUOTE_CONFIRMATION_REQUIRED",
                "Báo giá chưa có bằng chứng xác nhận hợp lệ (PG0-04).",
            )

    # Bước 4 (ngoài PG TX!): Phân giải `Customer` ERPNext và kiểm tra sống giá/khuyến mãi/tồn kho
    erp = await lay_nguon_erpnext_v2(adapter)
    khang_dinh_khong_giu_pg_tx_qua_http("bao_dam_khach_v2 & kiểm tra sống báo giá trước confirm")
    if ctx.get("contact_id") is not None:
        from agent.omnichannel.identity import ContactConflict, bao_dam_dong_bo_voucher_lien_quan_ngoai_tx

        try:
            await bao_dam_dong_bo_voucher_lien_quan_ngoai_tx(
                [UUID(str(ctx["contact_id"]))],
                adapter=erp,
                fail_closed=True,
            )
        except ContactConflict as exc_vs:
            raise LoiNghiepVuThuongMai(
                503,
                "VOUCHER_MERGE_SYNC_PENDING",
                str(exc_vs),
            ) from exc_vs
    try:
        erp_customer_id = await erp.bao_dam_khach_v2(
            cskh_contact_id=str(ctx["contact_id"]),
            ten=ten_sach,
            sdt=sdt_sach,
            customer_override=(
                erp_customer_override
                or (str(don_goc["erp_customer_id"]) if (don_goc and don_goc.get("erp_customer_id")) else None)
            ),
        )
        quote_items_snap = list(thao_tac_don._dict_tu_json(snap_doc["quote_payload_json"]).get("items") or [])
        live_check = await erp.quote_order(
            {
                "cskh_contact_id": str(ctx["contact_id"]),
                "customer": erp_customer_id,
                "company": str(snap_doc["company"]),
                "price_list": str(snap_doc["price_list"]),
                "warehouse": str(snap_doc["warehouse"]),
                "items": [
                    {"item_code": it["item_code"], "warehouse": it["warehouse"], "qty": int(Decimal(str(it["qty"])))}
                    for it in quote_items_snap
                ],
                "voucher_code": snap_doc["applied_voucher_code"],
                "shipping_fee_vnd": int(snap_doc["shipping_fee_vnd"]),
                "shipping_discount_vnd": int(snap_doc["shipping_discount_vnd"]),
                "prepaid_vnd": int(snap_doc["prepaid_vnd"]),
            }
        )
    except LoiPhanLoaiERP as exc:
        raise _chuyen_loi_erp_sang_nghiep_vu(exc) from exc

    live_quote = dict(live_check.get("quote") or {})
    live_hash = str(live_quote.get("quote_hash") or live_check.get("quote_hash") or "")
    if live_hash != str(snap_doc["quote_hash"]):
        async with _giao_dich_pg_ngan() as conn_rel:
            await conn_rel.execute(
                "UPDATE quote_snapshots SET status = 'released', updated_at = now() WHERE quote_token = $1 AND status IN ('confirmed', 'order_request_pending')",
                qt_hieu_luc,
            )
        raise LoiNghiepVuThuongMai(
            409,
            "PRICE_OR_PROMO_CHANGED",
            "Giá bán, chương trình khuyến mãi hoặc điều kiện áp dụng vừa thay đổi so với báo giá đã xác nhận; cần báo giá lại cho khách.",
            chi_tiet={"expected_quote_hash": snap_doc["quote_hash"], "live_quote_hash": live_hash},
        )

    # Bước 5, 6, 7 (PG TX 1 ngắn): Khóa `contacts` đầu tiên (chống đua Merge/Unmerge), claim `quote_token` + ghi `commerce_commands` -> ĐÓNG TX!
    async with _giao_dich_pg_ngan() as conn:
        await _khoa_va_kiem_dong_bo_danh_tinh_voucher_trong_tx(
            conn,
            contact_id=_ep_uuid(ctx["contact_id"], ten_truong="contact_id") if ctx.get("contact_id") else None,
        )
        snap_lock = await conn.fetchrow(
            "SELECT * FROM quote_snapshots WHERE quote_token = $1 FOR UPDATE",
            qt_hieu_luc,
        )
        if snap_lock is None:
            raise LoiNghiepVuThuongMai(404, "QUOTE_NOT_FOUND", f"Không tìm thấy báo giá '{qt_hieu_luc}'.")
        if (
            ctx.get("contact_id") is not None
            and snap_lock.get("contact_id") is not None
            and UUID(str(snap_lock["contact_id"])) != UUID(str(ctx["contact_id"]))
        ):
            raise LoiNghiepVuThuongMai(
                409,
                "CONTACT_IDENTITY_CHANGED_RETRY_REQUIRED",
                "Danh tính khách hàng trên báo giá vừa thay đổi do thao tác gộp/tách hồ sơ; vui lòng tạo lại báo giá.",
            )
        if snap_lock["expires_at"] <= await conn.fetchval("SELECT now()"):
            await conn.execute(
                "UPDATE quote_snapshots SET status = 'expired', updated_at = now() WHERE quote_token = $1",
                qt_hieu_luc,
            )
            raise LoiNghiepVuThuongMai(409, "QUOTE_EXPIRED", "Báo giá vừa hết hạn trước khi claim giao dịch.")

        if snap_lock["status"] not in ("confirmed", "order_request_pending"):
            raise LoiNghiepVuThuongMai(
                409,
                "QUOTE_TOKEN_ALREADY_CLAIMED_OR_CONSUMED",
                f"Quote token '{qt_hieu_luc}' đã được sử dụng hoặc đang thực thi ({snap_lock['status']}).",
            )

        tao_don_truc_tiep = False
        if ord_uuid is not None or snap_lock.get("consumed_order_id") is not None:
            if caller_type == "ai_tool":
                raise LoiNghiepVuThuongMai(
                    403,
                    "AI_CANNOT_APPROVE_PENDING_ORDER",
                    "AI không có quyền phê duyệt đơn hàng đang chờ duyệt.",
                )
            _kiem_quyen_nhan_vien(
                nguoi_thuc_hien,
                ("don.duyet",),
                hanh_dong_mo_ta="phê duyệt đơn hàng đang chờ duyệt",
            )
            target_oid = ord_uuid or UUID(str(snap_lock["consumed_order_id"]))
            await _khoa_tu_van_don_trong_tx(conn, target_oid)
            don_tx = await _kiem_pham_vi_don_hien_hanh(
                conn,
                target_oid,
                caller_type=caller_type,
                nguoi=nguoi_thuc_hien,
                conversation_id_ngu_canh=conv_filter_uuid,
                khoa_dong=True,
            )
            if don_tx.get("erp_ma_don") or don_tx.get("trang_thai_thuong_mai") == "da_xac_nhan":
                raise LoiNghiepVuThuongMai(409, "ORDER_ALREADY_CONFIRMED", "Đơn hàng đã được xác nhận trước đó.")
            if don_tx.get("trang_thai") == "da_huy" or don_tx.get("trang_thai_thuong_mai") == "da_huy":
                raise LoiNghiepVuThuongMai(409, "ORDER_ALREADY_CANCELLED", "Đơn hàng đã bị hủy, không thể xác nhận.")
            snap_truoc = _anh_chup_truoc_lenh(don_tx)
            snap_truoc["created_for_direct_confirm"] = False
            await conn.execute(
                """
                UPDATE orders
                SET khach_ten = $2,
                    khach_sdt = $3,
                    khach_dia_chi = $4,
                    ghi_chu = $5,
                    erp_customer_id = $6,
                    trang_thai_thuong_mai = 'dang_xac_nhan',
                    trang_thai_dong_bo = 'dang_xu_ly',
                    updated_at = now()
                WHERE id = $1
                """,
                don_tx["id"],
                ten_sach,
                sdt_sach,
                dc_sach,
                (ghi_chu_nhan or "").strip()[:500] or None,
                erp_customer_id,
            )
        else:
            if caller_type == "staff":
                await conn.execute(
                    "SELECT pg_advisory_xact_lock(hashtext($1))",
                    f"confirm_bypass_guard:{ctx['conversation_id'] or ctx['contact_id']}",
                )
                await _kiem_khong_lach_duyet_bat_buoc_khi_chi_co_don_tao(
                    conn,
                    conversation_id=ctx["conversation_id"],
                    contact_id=ctx["contact_id"],
                    nguoi_thuc_hien=nguoi_thuc_hien,
                )
            tao_don_truc_tiep = True
            items_json_don = _dong_items_json_tu_quote(quote_items_snap)
            don_tx = None
            for _ in range(5):
                ma_moi = _sinh_ma_don_b1()
                try:
                    async with conn.transaction():
                        r_new = await conn.fetchrow(
                            """
                            INSERT INTO orders (
                                ma_don, conversation_id, contact_id, channel, erp_customer_id,
                                khach_ten, khach_sdt, khach_dia_chi, items,
                                tong_tien, phi_van_chuyen, shipping_fee_discount_vnd,
                                goods_subtotal_vnd, promo_discount_vnd, goods_net_total_vnd,
                                payable_total_vnd, applied_policy_code, applied_voucher_code,
                                quote_token_goc, che_do_giao_dich, erp_order_revision,
                                trang_thai, tao_boi, ghi_chu,
                                trang_thai_phe_duyet, trang_thai_thuong_mai, trang_thai_giu_hang,
                                trang_thai_van_chuyen, trang_thai_thanh_toan, trang_thai_doi_tra,
                                trang_thai_hoan_tien, trang_thai_dong_bo
                            ) VALUES (
                                $1,$2,$3,$4,$5,
                                $6,$7,$8,$9,
                                $10,$11,$12,
                                $13,$14,$10,
                                $15,$16,$17,
                                $18,'b1_lean',0,
                                'cho_dong_bo',$19,$20,
                                'khong_can','dang_xac_nhan','chua_giu',
                                'chua_tao_van_don','chua_thanh_toan','khong_co',
                                'khong_can','dang_xu_ly'
                            )
                            RETURNING *
                            """,
                            ma_moi,
                            ctx["conversation_id"],
                            ctx["contact_id"],
                            ctx["channel"],
                            erp_customer_id,
                            ten_sach,
                            sdt_sach,
                            dc_sach,
                            items_json_don,
                            int(snap_lock["goods_net_total_vnd"]),
                            int(snap_lock["shipping_fee_vnd"]),
                            int(snap_lock["shipping_discount_vnd"]),
                            int(snap_lock["goods_subtotal_vnd"]),
                            int(snap_lock["promo_discount_vnd"]),
                            int(snap_lock["payable_total_vnd"]),
                            snap_lock["applied_policy_code"],
                            snap_lock["applied_voucher_code"],
                            qt_hieu_luc,
                            actor_name,
                            (ghi_chu_nhan or "").strip()[:500] or None,
                        )
                        don_tx = dict(r_new)
                        break
                except asyncpg.UniqueViolationError as exc:
                    if getattr(exc, "constraint_name", None) == "orders_ma_don_key":
                        continue
                    raise
            if don_tx is None:
                raise RuntimeError("Không sinh được mã đơn duy nhất sau 5 lần thử.")
            await _khoa_tu_van_don_trong_tx(conn, don_tx["id"])
            snap_truoc = _anh_chup_truoc_lenh(don_tx)
            snap_truoc["created_for_direct_confirm"] = True

        oid_final = UUID(str(don_tx["id"]))
        ma_don_final = str(don_tx["ma_don"])
        idem_final = idem_input or f"cmd:confirm:{oid_final}:{qt_hieu_luc}"
        prepaid_final = int(don_tx.get("so_tien_da_thu") or snap_lock["prepaid_vnd"] or 0)

        canonical_payload: dict[str, Any] = {
            "idempotency_key": idem_final,
            "cskh_order_id": ma_don_final,
            "cskh_contact_id": str(ctx["contact_id"]),
            "customer": erp_customer_id,
            "company": str(snap_lock["company"]),
            "warehouse": str(snap_lock["warehouse"]),
            "price_list": str(snap_lock["price_list"]),
            "expected_quote_hash": str(snap_lock["quote_hash"]),
            "items": [
                {"item_code": it["item_code"], "warehouse": it["warehouse"], "qty": int(Decimal(str(it["qty"])))}
                for it in quote_items_snap
            ],
            "voucher_code": snap_lock["applied_voucher_code"],
            "shipping_fee_vnd": int(snap_lock["shipping_fee_vnd"]),
            "shipping_discount_vnd": int(snap_lock["shipping_discount_vnd"]),
            "prepaid_vnd": prepaid_final,
            "receiver_info": {
                "receiver_name": ten_sach,
                "receiver_phone": sdt_sach,
                "shipping_address": dc_sach,
                "shipping_note": str(ghi_chu_nhan or ""),
            },
        }
        req_hash = tinh_request_hash_chuan(canonical_payload)

        cmd_id = uuid4()
        try:
            cmd_row = await conn.fetchrow(
                """
                INSERT INTO commerce_commands (
                    id, command_type, order_id, cskh_order_id, contact_id, conversation_id,
                    quote_token, idempotency_key, canonical_payload, request_hash,
                    expected_revision, order_snapshot_before, status, fencing_token,
                    lease_owner, leased_at, lease_expires_at, max_attempts,
                    actor, actor_type, send_notification
                ) VALUES (
                    $1,'confirm_order',$2,$3,$4,$5,
                    $6,$7,$8,$9,
                    0,$10,'dispatched',1,
                    $11,now(),now() + make_interval(secs => $16::double precision),$12,
                    $13,$14,$15
                )
                RETURNING *
                """,
                cmd_id,
                oid_final,
                ma_don_final,
                ctx["contact_id"],
                ctx["conversation_id"],
                qt_hieu_luc,
                idem_final,
                canonical_payload,
                req_hash,
                snap_truoc,
                f"inline:{actor_name}",
                max(
                    1,
                    int(
                        settings.commerce_command_max_attempts
                        if max_attempts == MAX_ATTEMPTS_MAC_DINH
                        else max_attempts
                    ),
                ),
                actor_name,
                actor_type_db,
                bool(send_notification),
                max(1.0, float(settings.commerce_command_lease_seconds)),
            )
        except asyncpg.UniqueViolationError as exc:
            cname = getattr(exc, "constraint_name", "") or ""
            if "idempotency_key" in cname:
                raise LoiNghiepVuThuongMai(
                    409,
                    "IDEMPOTENCY_PAYLOAD_MISMATCH",
                    f"Idempotency key '{idem_final}' đã tồn tại với yêu cầu khác.",
                ) from exc
            raise LoiNghiepVuThuongMai(
                409,
                "CONCURRENT_ORDER_COMMAND_IN_FLIGHT",
                f"Đơn hàng {ma_don_final} đang có một lệnh giao dịch khác chưa hoàn tất.",
            ) from exc

        claimed_qs = await conn.fetchval(
            """
            UPDATE quote_snapshots
            SET status = 'in_flight',
                claimed_by_command_id = $2,
                claimed_at = now(),
                consumed_order_id = $3,
                updated_at = now()
            WHERE quote_token = $1
              AND status IN ('confirmed', 'order_request_pending')
            RETURNING quote_token
            """,
            qt_hieu_luc,
            cmd_id,
            oid_final,
        )
        if claimed_qs is None:
            raise LoiNghiepVuThuongMai(
                409,
                "QUOTE_TOKEN_ALREADY_CLAIMED_OR_CONSUMED",
                f"Quote token '{qt_hieu_luc}' vừa bị luồng khác claim đồng thời.",
            )

    # PG TX 1 ĐÃ ĐÓNG HOÀN TOÀN TẠI ĐÂY!
    if _truoc_khi_goi_erp is not None:
        await _truoc_khi_goi_erp(dict(cmd_row))

    # Bước 8 & 9: Gọi `confirm_sales_order_atomic` ngoài PG TX và phân loại kết quả
    khang_dinh_khong_giu_pg_tx_qua_http("confirm_sales_order_atomic")
    try:
        erp_resp = await erp.confirm_sales_order_atomic(canonical_payload)
    except LoiTuChoiNghiepVuERP as exc:
        async with _giao_dich_pg_ngan() as conn2:
            await ap_dung_tu_choi_lenh_xac_dinh(
                conn2,
                cmd_id=cmd_id,
                exc=exc,
                expected_fencing_token=1,
            )
            await db.log_event(
                "commerce.command.rejected",
                actor=actor_name,
                ref_id=oid_final,
                conn=conn2,
                command_id=str(cmd_id),
                command_type="confirm_order",
                ma_don=ma_don_final,
                ma_loi=exc.ma_loi,
            )
        raise _chuyen_loi_erp_sang_nghiep_vu(exc) from exc
    except (LoiChuaXacDinhKetQuaERP, LoiKetNoiHoacHeThongERP) as exc:
        async with _giao_dich_pg_ngan() as conn2:
            kq_unk = await ghi_nhan_lenh_chua_ro_ket_qua(
                conn2,
                cmd_id=cmd_id,
                exc=exc,
                status_dich="unknown_timeout",
                expected_fencing_token=1,
            )
            await db.log_event(
                "commerce.command.unknown_timeout",
                actor=actor_name,
                ref_id=oid_final,
                conn=conn2,
                command_id=str(cmd_id),
                command_type="confirm_order",
                ma_don=ma_don_final,
                ma_loi=exc.ma_loi,
            )
        return _phan_hoi_chua_ro_ket_qua(
            loai_giao_dich="tao_don",
            ten_cong_cu="duyet_va_xac_nhan_don",
            ma_don=ma_don_final,
            order_id=oid_final,
            cmd_row=kq_unk.get("command") or cmd_row,
            thong_diep=exc.thong_diep,
        )

    if _sau_khi_erp_commit_truoc_projection is not None:
        await _sau_khi_erp_commit_truoc_projection(dict(cmd_row), dict(erp_resp))

    # Bước 10 & 11 (PG TX 2 ngắn): Cập nhật projection 8 trục + lịch sử revision + xếp hàng DH-29
    try:
        async with _giao_dich_pg_ngan() as conn2:
            kq_ap = await ap_dung_ket_qua_lenh_da_xac_thuc(
                conn2,
                cmd_id=cmd_id,
                erp_resp=erp_resp,
                expected_fencing_token=1,
            )
            if kq_ap.get("fenced"):
                # Worker đối soát đã tiếp quản và hoàn tất trong lúc luồng này bị trễ!
                don_hien = await conn2.fetchrow("SELECT * FROM orders WHERE id = $1", oid_final)
                cmd_hien = await conn2.fetchrow("SELECT * FROM commerce_commands WHERE id = $1", cmd_id)
                return _phan_hoi_thanh_cong_xac_thuc(
                    loai_giao_dich="tao_don",
                    ten_cong_cu="duyet_va_xac_nhan_don",
                    don_row=dict(don_hien),
                    cmd_row=dict(cmd_hien),
                    idempotent_replay=True,
                )
            await db.log_event(
                "commerce.order.confirmed",
                actor=actor_name,
                ref_id=oid_final,
                conn=conn2,
                ma_don=ma_don_final,
                sales_order=erp_resp.get("sales_order"),
                revision=erp_resp.get("revision"),
                direct_confirm=tao_don_truc_tiep,
                notification_outbox_job_id=kq_ap.get("notification_outbox_job_id"),
            )
    except Exception as exc_tx2:  # noqa: BLE001
        cmd_rec = await _chuyen_pending_reconcile_khi_loi_tx2_sau_erp(
            cmd_id=cmd_id,
            order_id=oid_final,
            ma_don=ma_don_final,
            command_type="confirm_order",
            actor_name=actor_name,
            exc=exc_tx2,
            cmd_fallback=cmd_row,
        )
        return _phan_hoi_chua_ro_ket_qua(
            loai_giao_dich="tao_don",
            ten_cong_cu="duyet_va_xac_nhan_don",
            ma_don=ma_don_final,
            order_id=oid_final,
            cmd_row=cmd_rec,
            thong_diep=f"Chứng từ ERPNext đã xử lý nhưng bước đồng bộ nội bộ/hàng đợi thông báo tạm gián đoạn ({type(exc_tx2).__name__}); đang đối soát tự động.",
        )

    if not tao_don_truc_tiep:
        await thong_bao_noi_bo.ket_thuc_duyet_don(None, oid_final)
        await uy_quyen.dong_theo_don(oid_final, "duyet", boi=actor_name)

    return _phan_hoi_thanh_cong_xac_thuc(
        loai_giao_dich="tao_don",
        ten_cong_cu="duyet_va_xac_nhan_don",
        don_row=kq_ap["order"],
        cmd_row=kq_ap["command"],
        idempotent_replay=bool(erp_resp.get("idempotent_replay")),
        notification_outbox_job_id=kq_ap.get("notification_outbox_job_id"),
    )


# ==============================================================================
# VI.5. Sửa đơn trước bàn giao (`sua_don_truoc_ban_giao`) — REUSE-01/02, 3 nhánh WP-PE-03
# ==============================================================================


async def tao_anh_chup_de_xuat_sua_don(
    order_id: UUID | str,
    *,
    caller_type: str = "staff",
    nguoi_thuc_hien: Mapping[str, Any] | None = None,
    conversation_id: UUID | str | None = None,
) -> dict[str, Any]:
    """Chụp trạng thái đơn + `expected_revision` + `order_fingerprint` (`REUSE-01`) trước khi đề xuất/sửa đơn."""
    oid = _ep_uuid(order_id, ten_truong="order_id")
    conv_uuid = _ep_uuid(conversation_id, ten_truong="conversation_id") if conversation_id else None
    if caller_type == "staff":
        _kiem_quyen_nhan_vien(nguoi_thuc_hien, ("don.doc", "don.sua"), hanh_dong_mo_ta="đọc ảnh chụp sửa đơn")

    async with _giao_dich_pg_ngan() as conn:
        don = await _kiem_pham_vi_don_hien_hanh(
            conn,
            oid,
            caller_type=caller_type,
            nguoi=nguoi_thuc_hien,
            conversation_id_ngu_canh=conv_uuid,
        )
        await _kiem_ranh_gioi_truoc_ban_giao_trong_tx(conn, don, hanh_dong="đề xuất sửa")
        return {
            "order_id": str(don["id"]),
            "ma_don": str(don["ma_don"]),
            "erp_ma_don": don.get("erp_ma_don"),
            "expected_revision": int(don.get("erp_order_revision") or 0),
            "order_fingerprint": van_tay_trang_thai_don(don),
            "items": thao_tac_don._items_tu_json(don.get("items")),
            "payable_total_vnd": int(don.get("payable_total_vnd") or 0),
        }


async def sua_don_truoc_ban_giao(
    *,
    order_id: UUID | str,
    expected_revision: int,
    mode: str = "items_or_promo",
    quote_token: str | None = None,
    receiver_info: Mapping[str, Any] | None = None,
    amend_reason: str = "Khách yêu cầu điều chỉnh đơn trước bàn giao",
    expected_order_fingerprint: str | None = None,
    force_cancel_amend: bool = False,
    idempotency_key: str | None = None,
    send_notification: bool = True,
    max_attempts: int = MAX_ATTEMPTS_MAC_DINH,
    caller_type: str = "staff",
    nguoi_thuc_hien: Mapping[str, Any] | None = None,
    conversation_id: UUID | str | None = None,
    raw_args: Mapping[str, Any] | None = None,
    adapter: Any = None,
    _truoc_khi_goi_erp: Callable[[dict[str, Any]], Awaitable[None]] | None = None,
    _sau_khi_erp_commit_truoc_projection: Callable[[dict[str, Any], dict[str, Any]], Awaitable[None]] | None = None,
) -> dict[str, Any]:
    """Sửa đơn trước bàn giao bảo toàn đủ 3 nhánh nguyên tử của `WP-PE-03`:
    - `shipping_info`
    - `update_child_qty_rate_wrapped`
    - `cancel_and_amend_atomic`

    Tuyệt đối không gọi trực tiếp `update_child_qty_rate` từ FastAPI và không ghi kho PostgreSQL.
    """
    _chan_co_xac_nhan_khong_tin_cay(raw_args, ngu_canh="sửa đơn trước bàn giao")
    _chan_contact_id_tu_llm(caller_type=caller_type, raw_args=raw_args)
    if isinstance(raw_args, Mapping):
        chan_tham_so_gia_uu_dai_khong_tin_cay(raw_args, ngu_canh="sua_don_truoc_ban_giao")

    oid = _ep_uuid(order_id, ten_truong="order_id")
    conv_uuid = _ep_uuid(conversation_id, ten_truong="conversation_id") if conversation_id else None
    if isinstance(expected_revision, bool) or expected_revision is None or int(expected_revision) < 1:
        raise LoiNghiepVuThuongMai(
            422,
            "INVALID_EXPECTED_REVISION",
            "expected_revision bắt buộc là số nguyên >= 1 khi sửa đơn đã xác nhận.",
        )
    exp_rev = int(expected_revision)
    che_do_sua = (mode or "").strip()
    if che_do_sua not in ("shipping_info", "items_or_promo"):
        raise LoiNghiepVuThuongMai(422, "INVALID_AMEND_MODE", "mode chỉ nhận 'shipping_info' hoặc 'items_or_promo'.")

    if caller_type == "staff":
        _kiem_quyen_nhan_vien(nguoi_thuc_hien, ("don.sua",), hanh_dong_mo_ta="sửa đơn hàng")
    elif caller_type == "ai_tool":
        # WP-CM-02 / B1-Lean: nhánh main đã mở `sua_don` cho luồng đề xuất thủ công (GAP-17-01),
        # nhưng AI Tool chưa được phép trực tiếp thực thi `sua_don_truoc_ban_giao` trên đơn B1-Lean
        # cho tới WP-CM-10 — chặn cứng kể cả khi cấu hình đề xuất ở `co_phe_duyet`.
        await db.log_event(
            "commerce.security.blocked",
            actor="agent",
            ref_id=oid,
            ly_do="AI cố thực thi sua_don_truoc_ban_giao khi dịch vụ AI Tool chưa mở ở WP-CM-02",
        )
        raise LoiNghiepVuThuongMai(
            403,
            "AI_AMEND_EXECUTION_DISABLED",
            "Chính sách WP-CM-02 chưa cho phép AI trực tiếp thực thi sửa đơn trên ERPNext.",
        )
    else:
        raise LoiNghiepVuThuongMai(403, "INVALID_CALLER_TYPE", f"caller_type không hợp lệ: {caller_type!r}")

    actor_name = _ten_nguoi_thuc_hien(nguoi_thuc_hien, caller_type=caller_type)
    actor_type_db = "ai_tool" if caller_type == "ai_tool" else "staff"
    idem_input = (idempotency_key or "").strip()

    # Bước 1: Đọc kiểm tra đơn, ranh giới trước bàn giao và Quote Snapshot (nếu sửa sản phẩm/khuyến mãi)
    rec_clean: dict[str, str] | None = None
    qt_amend = (quote_token or "").strip() or None
    quote_items_snap: list[dict[str, Any]] = []
    snap_amend: dict[str, Any] | None = None

    async with _giao_dich_pg_ngan() as conn:
        don_doc = await _kiem_pham_vi_don_hien_hanh(
            conn,
            oid,
            caller_type=caller_type,
            nguoi=nguoi_thuc_hien,
            conversation_id_ngu_canh=conv_uuid,
        )
        if receiver_info is not None:
            ten_r = receiver_info.get("receiver_name", don_doc["khach_ten"])
            sdt_r = receiver_info.get("receiver_phone", don_doc["khach_sdt"])
            dc_r = receiver_info.get("shipping_address", don_doc["khach_dia_chi"])
            ten_s, sdt_s, dc_s, thieu_r, loi_dg = thao_tac_don.kiem_tra_thong_tin_giao_hang(ten_r, sdt_r, dc_r)
            if thieu_r:
                raise LoiNghiepVuThuongMai(422, "MISSING_SHIPPING_INFO", f"Thiếu thông tin nhận hàng: {', '.join(thieu_r)}.")
            if loi_dg:
                raise LoiNghiepVuThuongMai(422, "CONFLICTING_SHIPPING_ADDRESS", loi_dg)
            rec_clean = {
                "receiver_name": ten_s,
                "receiver_phone": sdt_s,
                "shipping_address": dc_s,
                "shipping_note": str(receiver_info.get("shipping_note", don_doc.get("ghi_chu") or "")),
            }
        elif che_do_sua == "shipping_info":
            raise LoiNghiepVuThuongMai(422, "MISSING_RECEIVER_INFO", "Cần cung cấp receiver_info khi sửa thông tin giao hàng.")

        if che_do_sua == "items_or_promo":
            if not qt_amend:
                raise LoiNghiepVuThuongMai(
                    422,
                    "QUOTE_TOKEN_REQUIRED_FOR_AMEND",
                    "Sửa sản phẩm hoặc voucher bắt buộc có quote_token sống đã xác nhận.",
                )
            qs = await conn.fetchrow("SELECT * FROM quote_snapshots WHERE quote_token = $1", qt_amend)
            if qs is None:
                raise LoiNghiepVuThuongMai(404, "QUOTE_NOT_FOUND", f"Không tìm thấy báo giá '{qt_amend}'.")
            snap_amend = dict(qs)
            if snap_amend.get("target_order_id") and UUID(str(snap_amend["target_order_id"])) != oid:
                raise LoiNghiepVuThuongMai(
                    409,
                    "QUOTE_TARGET_ORDER_MISMATCH",
                    "Báo giá này được tạo cho một đơn hàng khác, không thể dùng cho đơn hiện tại.",
                )
            if snap_amend.get("contact_id") and don_doc.get("contact_id") and snap_amend["contact_id"] != don_doc["contact_id"]:
                raise LoiNghiepVuThuongMai(
                    409,
                    "QUOTE_CONTACT_MISMATCH",
                    "Báo giá không thuộc đúng khách hàng của đơn.",
                )
            quote_items_snap = list(thao_tac_don._dict_tu_json(snap_amend["quote_payload_json"]).get("items") or [])

        # Kiểm tra replay idempotency nếu caller truyền lại cùng key
        if idem_input:
            existing_cmd = await conn.fetchrow(
                "SELECT * FROM commerce_commands WHERE idempotency_key = $1",
                idem_input,
            )
            if existing_cmd is not None:
                if UUID(str(existing_cmd["order_id"])) != oid:
                    raise LoiNghiepVuThuongMai(
                        409,
                        "IDEMPOTENCY_PAYLOAD_MISMATCH",
                        f"Idempotency key '{idem_input}' đã gắn với đơn hàng khác.",
                    )
                saved_pl = thao_tac_don._dict_tu_json(existing_cmd["canonical_payload"])
                wb_saved = {
                    k: saved_pl.get(k)
                    for k in ("waybill_status", "tracking_number", "has_active_waybill", "stock_out_status", "reconcile_pending")
                }
                cand_payload = _dung_payload_sua_don(
                    idempotency_key=idem_input,
                    don_row=don_doc,
                    expected_revision=exp_rev,
                    mode=che_do_sua,
                    receiver_info=rec_clean,
                    snap_amend=snap_amend,
                    quote_items=quote_items_snap,
                    amend_reason=amend_reason,
                    force_cancel_amend=force_cancel_amend,
                    wb_ctx=wb_saved,
                    default_company=str(saved_pl.get("company") or ""),
                    default_warehouse=str(saved_pl.get("warehouse") or ""),
                    default_pricelist=str(saved_pl.get("price_list") or ""),
                    prepaid_override=int(saved_pl.get("prepaid_vnd") or 0),
                )
                replay = await _kiem_tra_replay_idempotency_neu_da_co(
                    conn,
                    idempotency_key=idem_input,
                    expected_command_type="amend_order",
                    expected_request_hash=tinh_request_hash_chuan(cand_payload),
                    loai_giao_dich="sua_don",
                    ten_cong_cu="sua_don_truoc_ban_giao",
                )
                if replay is not None:
                    return replay

        if snap_amend is not None:
            if snap_amend["expires_at"] <= await conn.fetchval("SELECT now()"):
                raise LoiNghiepVuThuongMai(409, "QUOTE_EXPIRED", "Báo giá sửa đơn đã hết hạn hiệu lực.")
            if snap_amend["status"] != "confirmed" or not snap_amend.get("confirmation_source"):
                raise LoiNghiepVuThuongMai(
                    409,
                    "QUOTE_CONFIRMATION_REQUIRED",
                    "Báo giá sửa đơn chưa có bằng chứng xác nhận hợp lệ.",
                )

    erp = await lay_nguon_erpnext_v2(adapter)

    # Bước 2 (ngoài PG TX): Kiểm tra sống lại giá/voucher/tồn kho khi sửa sản phẩm/voucher
    if che_do_sua == "items_or_promo" and snap_amend is not None:
        khang_dinh_khong_giu_pg_tx_qua_http("quote_order kiểm sống trước amend")
        if don_doc.get("contact_id") is not None:
            from agent.omnichannel.identity import ContactConflict, bao_dam_dong_bo_voucher_lien_quan_ngoai_tx

            try:
                await bao_dam_dong_bo_voucher_lien_quan_ngoai_tx(
                    [UUID(str(don_doc["contact_id"]))],
                    adapter=erp,
                    fail_closed=True,
                )
            except ContactConflict as exc_vs:
                raise LoiNghiepVuThuongMai(
                    503,
                    "VOUCHER_MERGE_SYNC_PENDING",
                    str(exc_vs),
                ) from exc_vs
        try:
            live_chk = await erp.quote_order(
                {
                    "cskh_contact_id": str(don_doc["contact_id"]),
                    "company": str(snap_amend["company"]),
                    "price_list": str(snap_amend["price_list"]),
                    "warehouse": str(snap_amend["warehouse"]),
                    "items": [
                        {"item_code": it["item_code"], "warehouse": it["warehouse"], "qty": int(Decimal(str(it["qty"])))}
                        for it in quote_items_snap
                    ],
                    "voucher_code": snap_amend["applied_voucher_code"],
                    "shipping_fee_vnd": int(snap_amend["shipping_fee_vnd"]),
                    "shipping_discount_vnd": int(snap_amend["shipping_discount_vnd"]),
                    "prepaid_vnd": int(don_doc.get("so_tien_da_thu") or 0),
                    "exclude_sales_order": str(don_doc.get("erp_ma_don") or ""),
                    "exclude_cskh_order_id": str(don_doc["ma_don"]),
                }
            )
        except LoiPhanLoaiERP as exc:
            raise _chuyen_loi_erp_sang_nghiep_vu(exc) from exc

        live_q = dict(live_chk.get("quote") or {})
        if str(live_q.get("quote_hash") or "") != str(snap_amend["quote_hash"]):
            raise LoiNghiepVuThuongMai(
                409,
                "PRICE_OR_PROMO_CHANGED",
                "Giá bán hoặc chính sách khuyến mãi đã thay đổi trước khi thực thi sửa đơn; cần báo giá lại.",
            )

    # Bước 3 (PG TX 1 ngắn): Khóa `contacts` đầu tiên (nếu sửa sản phẩm/voucher), khóa tư vấn + khóa dòng `orders`, kiểm `expected_revision` & `OPEN-09`, ghi `commerce_commands`
    async with _giao_dich_pg_ngan() as conn:
        if che_do_sua == "items_or_promo" and don_doc.get("contact_id") is not None:
            await _khoa_va_kiem_dong_bo_danh_tinh_voucher_trong_tx(
                conn,
                contact_id=UUID(str(don_doc["contact_id"])),
            )
        await _khoa_tu_van_don_trong_tx(conn, oid)
        don_tx = await _kiem_pham_vi_don_hien_hanh(
            conn,
            oid,
            caller_type=caller_type,
            nguoi=nguoi_thuc_hien,
            conversation_id_ngu_canh=conv_uuid,
            khoa_dong=True,
        )
        wb_ctx = await _kiem_ranh_gioi_truoc_ban_giao_trong_tx(conn, don_tx, hanh_dong="sửa")

        if str(don_tx.get("trang_thai_thuong_mai") or "") != "da_xac_nhan" or not don_tx.get("erp_ma_don"):
            raise LoiNghiepVuThuongMai(
                409,
                "ORDER_NOT_AMENDABLE",
                f"Đơn hàng {don_tx['ma_don']} chưa ở trạng thái đã xác nhận ({don_tx.get('trang_thai_thuong_mai')}), không thể sửa.",
            )
        cur_rev = int(don_tx.get("erp_order_revision") or 0)
        if exp_rev != cur_rev:
            raise LoiNghiepVuThuongMai(
                409,
                "STALE_ORDER_REVISION",
                f"Phiên bản đơn hàng đã thay đổi (expected_revision={exp_rev}, current_revision={cur_rev}).",
                chi_tiet={"expected_revision": exp_rev, "current_revision": cur_rev},
            )
        vt_hien = van_tay_trang_thai_don(don_tx)
        if expected_order_fingerprint and expected_order_fingerprint.strip() != vt_hien:
            raise LoiNghiepVuThuongMai(
                409,
                "STALE_ORDER_PROPOSAL_SNAPSHOT",
                "Trạng thái đơn hàng đã thay đổi so với ảnh chụp lúc tạo đề xuất (REUSE-01).",
                chi_tiet={"expected_order_fingerprint": expected_order_fingerprint, "current_order_fingerprint": vt_hien},
            )

        idem_final = idem_input or (
            f"cmd:amend:{oid}:r{exp_rev}:{qt_amend}"
            if qt_amend
            else f"cmd:amend_ship:{oid}:r{exp_rev}:{hashlib.sha256(canonical_json_erp(rec_clean).encode()).hexdigest()[:12]}"
        )
        canonical_payload = _dung_payload_sua_don(
            idempotency_key=idem_final,
            don_row=don_tx,
            expected_revision=exp_rev,
            mode=che_do_sua,
            receiver_info=rec_clean,
            snap_amend=snap_amend,
            quote_items=quote_items_snap,
            amend_reason=amend_reason,
            force_cancel_amend=force_cancel_amend,
            wb_ctx=wb_ctx,
            default_company=getattr(erp, "_company", ""),
            default_warehouse=getattr(erp, "_ma_kho", ""),
            default_pricelist=getattr(erp, "_pricelist", ""),
        )
        req_hash = tinh_request_hash_chuan(canonical_payload)
        snap_truoc = _anh_chup_truoc_lenh(don_tx)
        cmd_id = uuid4()

        try:
            cmd_row = await conn.fetchrow(
                """
                INSERT INTO commerce_commands (
                    id, command_type, order_id, cskh_order_id, contact_id, conversation_id,
                    quote_token, idempotency_key, canonical_payload, request_hash,
                    expected_revision, order_snapshot_before, proposal_fingerprint,
                    status, fencing_token, lease_owner, leased_at, lease_expires_at,
                    max_attempts, actor, actor_type, send_notification
                ) VALUES (
                    $1,'amend_order',$2,$3,$4,$5,
                    $6,$7,$8,$9,
                    $10,$11,$12,
                    'dispatched',1,$13,now(),now() + make_interval(secs => $18::double precision),
                    $14,$15,$16,$17
                )
                RETURNING *
                """,
                cmd_id,
                oid,
                str(don_tx["ma_don"]),
                don_tx.get("contact_id"),
                don_tx.get("conversation_id"),
                qt_amend,
                idem_final,
                canonical_payload,
                req_hash,
                exp_rev,
                snap_truoc,
                vt_hien,
                f"inline:{actor_name}",
                max(
                    1,
                    int(
                        settings.commerce_command_max_attempts
                        if max_attempts == MAX_ATTEMPTS_MAC_DINH
                        else max_attempts
                    ),
                ),
                actor_name,
                actor_type_db,
                bool(send_notification),
                max(1.0, float(settings.commerce_command_lease_seconds)),
            )
        except asyncpg.UniqueViolationError as exc:
            cname = getattr(exc, "constraint_name", "") or ""
            if "idempotency_key" in cname:
                raise LoiNghiepVuThuongMai(
                    409,
                    "IDEMPOTENCY_PAYLOAD_MISMATCH",
                    f"Idempotency key '{idem_final}' đã dùng với nội dung khác.",
                ) from exc
            raise LoiNghiepVuThuongMai(
                409,
                "CONCURRENT_ORDER_COMMAND_IN_FLIGHT",
                f"Đơn hàng {don_tx['ma_don']} đang có một giao dịch khác đang xử lý.",
            ) from exc

        if qt_amend is not None:
            claimed_q = await conn.fetchval(
                """
                UPDATE quote_snapshots
                SET status = 'in_flight',
                    claimed_by_command_id = $2,
                    claimed_at = now(),
                    consumed_order_id = $3,
                    updated_at = now()
                WHERE quote_token = $1 AND status = 'confirmed'
                RETURNING quote_token
                """,
                qt_amend,
                cmd_id,
                oid,
            )
            if claimed_q is None:
                raise LoiNghiepVuThuongMai(
                    409,
                    "QUOTE_TOKEN_ALREADY_CLAIMED_OR_CONSUMED",
                    f"Quote token '{qt_amend}' đã được claim bởi giao dịch khác.",
                )

        await conn.execute(
            """
            UPDATE orders
            SET trang_thai_thuong_mai = 'dang_sua',
                trang_thai_dong_bo = 'dang_xu_ly',
                updated_at = now()
            WHERE id = $1
            """,
            oid,
        )
        ma_don_final = str(don_tx["ma_don"])

    # PG TX 1 ĐÃ ĐÓNG!
    if _truoc_khi_goi_erp is not None:
        await _truoc_khi_goi_erp(dict(cmd_row))

    khang_dinh_khong_giu_pg_tx_qua_http("amend_sales_order_atomic")
    try:
        erp_resp = await erp.amend_sales_order_atomic(canonical_payload)
    except LoiTuChoiNghiepVuERP as exc:
        async with _giao_dich_pg_ngan() as conn2:
            await ap_dung_tu_choi_lenh_xac_dinh(conn2, cmd_id=cmd_id, exc=exc, expected_fencing_token=1)
            await db.log_event(
                "commerce.command.rejected",
                actor=actor_name,
                ref_id=oid,
                conn=conn2,
                command_id=str(cmd_id),
                command_type="amend_order",
                ma_don=ma_don_final,
                ma_loi=exc.ma_loi,
            )
        raise _chuyen_loi_erp_sang_nghiep_vu(exc) from exc
    except (LoiChuaXacDinhKetQuaERP, LoiKetNoiHoacHeThongERP) as exc:
        async with _giao_dich_pg_ngan() as conn2:
            kq_unk = await ghi_nhan_lenh_chua_ro_ket_qua(
                conn2,
                cmd_id=cmd_id,
                exc=exc,
                status_dich="unknown_timeout",
                expected_fencing_token=1,
            )
            await db.log_event(
                "commerce.command.unknown_timeout",
                actor=actor_name,
                ref_id=oid,
                conn=conn2,
                command_id=str(cmd_id),
                command_type="amend_order",
                ma_don=ma_don_final,
                ma_loi=exc.ma_loi,
            )
        return _phan_hoi_chua_ro_ket_qua(
            loai_giao_dich="sua_don",
            ten_cong_cu="sua_don_truoc_ban_giao",
            ma_don=ma_don_final,
            order_id=oid,
            cmd_row=kq_unk.get("command") or cmd_row,
            thong_diep=exc.thong_diep,
        )

    if _sau_khi_erp_commit_truoc_projection is not None:
        await _sau_khi_erp_commit_truoc_projection(dict(cmd_row), dict(erp_resp))

    try:
        async with _giao_dich_pg_ngan() as conn2:
            kq_ap = await ap_dung_ket_qua_lenh_da_xac_thuc(
                conn2,
                cmd_id=cmd_id,
                erp_resp=erp_resp,
                expected_fencing_token=1,
            )
            if kq_ap.get("fenced"):
                don_hien = await conn2.fetchrow("SELECT * FROM orders WHERE id = $1", oid)
                cmd_hien = await conn2.fetchrow("SELECT * FROM commerce_commands WHERE id = $1", cmd_id)
                return _phan_hoi_thanh_cong_xac_thuc(
                    loai_giao_dich="sua_don",
                    ten_cong_cu="sua_don_truoc_ban_giao",
                    don_row=dict(don_hien),
                    cmd_row=dict(cmd_hien),
                    idempotent_replay=True,
                )
            await db.log_event(
                "commerce.order.amended",
                actor=actor_name,
                ref_id=oid,
                conn=conn2,
                ma_don=ma_don_final,
                branch=erp_resp.get("branch"),
                sales_order=erp_resp.get("sales_order"),
                previous_sales_order=erp_resp.get("previous_sales_order"),
                revision=erp_resp.get("revision"),
            )
    except Exception as exc_tx2:  # noqa: BLE001
        cmd_rec = await _chuyen_pending_reconcile_khi_loi_tx2_sau_erp(
            cmd_id=cmd_id,
            order_id=oid,
            ma_don=ma_don_final,
            command_type="amend_order",
            actor_name=actor_name,
            exc=exc_tx2,
            cmd_fallback=cmd_row,
        )
        return _phan_hoi_chua_ro_ket_qua(
            loai_giao_dich="sua_don",
            ten_cong_cu="sua_don_truoc_ban_giao",
            ma_don=ma_don_final,
            order_id=oid,
            cmd_row=cmd_rec,
            thong_diep=f"Chứng từ ERPNext đã cập nhật nhưng bước đồng bộ nội bộ/hàng đợi thông báo tạm gián đoạn ({type(exc_tx2).__name__}); đang đối soát tự động.",
        )

    return _phan_hoi_thanh_cong_xac_thuc(
        loai_giao_dich="sua_don",
        ten_cong_cu="sua_don_truoc_ban_giao",
        don_row=kq_ap["order"],
        cmd_row=kq_ap["command"],
        idempotent_replay=bool(erp_resp.get("idempotent_replay")),
        notification_outbox_job_id=kq_ap.get("notification_outbox_job_id"),
    )


def _dung_payload_sua_don(
    *,
    idempotency_key: str,
    don_row: Mapping[str, Any],
    expected_revision: int,
    mode: str,
    receiver_info: Mapping[str, Any] | None,
    snap_amend: Mapping[str, Any] | None,
    quote_items: Sequence[Mapping[str, Any]],
    amend_reason: str,
    force_cancel_amend: bool,
    wb_ctx: Mapping[str, Any],
    default_company: str = "",
    default_warehouse: str = "",
    default_pricelist: str = "",
    prepaid_override: int | None = None,
) -> dict[str, Any]:
    than: dict[str, Any] = {
        "idempotency_key": idempotency_key,
        "cskh_order_id": str(don_row["ma_don"]),
        "expected_revision": int(expected_revision),
        "mode": mode,
        "amend_reason": (amend_reason or "").strip()[:300] or "Sửa đơn trước bàn giao",
        **wb_ctx,
    }
    if mode == "shipping_info":
        than["warehouse"] = default_warehouse or "WH_MAIN"
        than["price_list"] = default_pricelist or "Standard Selling"
        if default_company:
            than["company"] = default_company
        than["receiver_info"] = dict(receiver_info or {})
    else:
        assert snap_amend is not None
        than["cskh_contact_id"] = str(don_row["contact_id"])
        than["company"] = str(snap_amend["company"])
        than["warehouse"] = str(snap_amend["warehouse"])
        than["price_list"] = str(snap_amend["price_list"])
        than["expected_quote_hash"] = str(snap_amend["quote_hash"])
        than["items"] = [
            {"item_code": it["item_code"], "warehouse": it["warehouse"], "qty": int(Decimal(str(it["qty"])))}
            for it in quote_items
        ]
        than["voucher_code"] = snap_amend["applied_voucher_code"]
        than["shipping_fee_vnd"] = int(snap_amend["shipping_fee_vnd"])
        than["shipping_discount_vnd"] = int(snap_amend["shipping_discount_vnd"])
        than["prepaid_vnd"] = (
            int(prepaid_override) if prepaid_override is not None else int(don_row.get("so_tien_da_thu") or 0)
        )
        if receiver_info:
            than["receiver_info"] = dict(receiver_info)
        if force_cancel_amend:
            than["force_cancel_amend"] = True
    return than


# ==============================================================================
# VI.6. Hủy đơn trước bàn giao (`huy_don_truoc_ban_giao`) — DH-09, TK-08, INV-07, INV-08
# ==============================================================================


async def _chon_idempotency_key_huy_don_mac_dinh(conn: Any, oid: UUID, exp_rev: int) -> str:
    """Chọn `idempotency_key` mặc định khi hủy đơn; mở khóa thử lại nếu lần trước đã rollback (`rejected`)."""
    co_ban = f"cmd:cancel:{oid}:r{exp_rev}"
    da_co = await conn.fetchrow(
        "SELECT status FROM commerce_commands WHERE idempotency_key = $1",
        co_ban,
    )
    if da_co is None or str(da_co["status"]) != "rejected":
        return co_ban
    so_lan = int(
        await conn.fetchval(
            "SELECT COUNT(*) FROM commerce_commands WHERE order_id = $1 AND command_type = 'cancel_order'",
            oid,
        )
        or 0
    )
    return f"{co_ban}:try{so_lan + 1}"


async def _khoi_tao_lenh_huy_don_trong_tx(
    conn: Any,
    *,
    don_tx: Mapping[str, Any],
    exp_rev: int,
    ly_do: str,
    actor_name: str,
    actor_type_db: str,
    idem_input: str,
    wb_ctx: Mapping[str, Any],
    max_attempts: int,
    send_notification: bool,
) -> tuple[Any, UUID, dict[str, Any], str]:
    """Ghi lệnh `cancel_order` vào `commerce_commands` và đánh dấu `dang_huy` trong TX ngắn (dùng chung cho cả 2 nhánh hủy)."""
    oid = don_tx["id"]
    ma_don = str(don_tx["ma_don"])
    idem_final = idem_input or await _chon_idempotency_key_huy_don_mac_dinh(conn, oid, exp_rev)
    wb_ctx_rpc = {
        k: wb_ctx[k]
        for k in ("waybill_status", "tracking_number", "has_active_waybill", "stock_out_status", "reconcile_pending")
    }
    canonical_payload = {
        "idempotency_key": idem_final,
        "cskh_order_id": ma_don,
        "expected_revision": exp_rev,
        "cancel_reason": ly_do,
        "cskh_actor": actor_name,
        **wb_ctx_rpc,
    }
    req_hash = tinh_request_hash_chuan(canonical_payload)
    snap_truoc = _anh_chup_truoc_lenh(don_tx)
    cmd_id = uuid4()
    try:
        cmd_row = await conn.fetchrow(
            """
            INSERT INTO commerce_commands (
                id, command_type, order_id, cskh_order_id, contact_id, conversation_id,
                idempotency_key, canonical_payload, request_hash, expected_revision,
                order_snapshot_before, status, fencing_token,
                lease_owner, leased_at, lease_expires_at, max_attempts,
                actor, actor_type, send_notification
            ) VALUES (
                $1,'cancel_order',$2,$3,$4,$5,
                $6,$7,$8,$9,
                $10,'dispatched',1,
                $11,now(),now() + make_interval(secs => $16::double precision),$12,
                $13,$14,$15
            )
            RETURNING *
            """,
            cmd_id,
            oid,
            ma_don,
            don_tx.get("contact_id"),
            don_tx.get("conversation_id"),
            idem_final,
            canonical_payload,
            req_hash,
            exp_rev,
            snap_truoc,
            f"inline:{actor_name}",
            max(
                1,
                int(
                    settings.commerce_command_max_attempts
                    if max_attempts == MAX_ATTEMPTS_MAC_DINH
                    else max_attempts
                ),
            ),
            actor_name,
            actor_type_db,
            bool(send_notification),
            max(1.0, float(settings.commerce_command_lease_seconds)),
        )
    except asyncpg.UniqueViolationError as exc:
        cname = getattr(exc, "constraint_name", "") or ""
        if "idempotency_key" in cname:
            raise LoiNghiepVuThuongMai(
                409,
                "IDEMPOTENCY_PAYLOAD_MISMATCH",
                f"Idempotency key '{idem_final}' đã dùng với nội dung khác.",
            ) from exc
        raise LoiNghiepVuThuongMai(
            409,
            "CONCURRENT_ORDER_COMMAND_IN_FLIGHT",
            f"Đơn hàng {ma_don} đang có giao dịch khác đang xử lý.",
        ) from exc

    await conn.execute(
        """
        UPDATE orders
        SET trang_thai_thuong_mai = 'dang_huy',
            trang_thai_dong_bo = 'dang_xu_ly',
            updated_at = now()
        WHERE id = $1
        """,
        oid,
    )
    return cmd_row, cmd_id, canonical_payload, ma_don


async def huy_don_truoc_ban_giao(
    *,
    order_id: UUID | str,
    cancel_reason: str,
    expected_revision: int | None = None,
    idempotency_key: str | None = None,
    send_notification: bool = True,
    max_attempts: int = MAX_ATTEMPTS_MAC_DINH,
    caller_type: str = "staff",
    nguoi_thuc_hien: Mapping[str, Any] | None = None,
    conversation_id: UUID | str | None = None,
    confirmation_message_id: UUID | str | None = None,
    raw_args: Mapping[str, Any] | None = None,
    adapter: Any = None,
    shipping_provider: Any = None,
    _truoc_khi_goi_erp: Callable[[dict[str, Any]], Awaitable[None]] | None = None,
    _sau_khi_erp_commit_truoc_projection: Callable[[dict[str, Any], dict[str, Any]], Awaitable[None]] | None = None,
) -> dict[str, Any]:
    """Hủy đơn trước bàn giao, giải phóng `100%` `SRE` và hoàn đúng `1` lượt voucher theo kết quả ERPNext xác thực.

    - Theo quyết định D-1 (WP-CM-05): nếu đơn đã có vận đơn trước bàn giao, tự động gọi API
      hãng hủy vận đơn trước, chỉ gọi ERPNext hủy Sales Order sau khi hãng xác nhận hủy thành công.
    - Tuyệt đối không giữ giao dịch PG qua HTTP và không tự đánh dấu đã hoàn tiền (`NO_AUTO_REFUND`).
    """
    _chan_co_xac_nhan_khong_tin_cay(raw_args, ngu_canh="hủy đơn trước bàn giao")
    _chan_contact_id_tu_llm(caller_type=caller_type, raw_args=raw_args)

    oid = _ep_uuid(order_id, ten_truong="order_id")
    conv_uuid = _ep_uuid(conversation_id, ten_truong="conversation_id") if conversation_id else None
    ly_do = (cancel_reason or "").strip()
    if len(ly_do) < 3:
        raise LoiNghiepVuThuongMai(
            422,
            "CANCEL_REASON_REQUIRED",
            "Bắt buộc nhập lý do hủy đơn tối thiểu 3 ký tự để lưu kiểm toán (DH-09).",
        )

    if caller_type == "staff":
        _kiem_quyen_nhan_vien(nguoi_thuc_hien, ("don.sua",), hanh_dong_mo_ta="hủy đơn hàng")
    elif caller_type == "ai_tool":
        if conv_uuid is None:
            raise LoiNghiepVuThuongMai(422, "CONVERSATION_REQUIRED_FOR_AI", "AI bắt buộc truyền conversation_id.")
        quyet = await uy_quyen.quyet_dinh("huy_don", conv_uuid)
        if quyet.bi_cam:
            raise LoiNghiepVuThuongMai(403, "AI_ACTION_DISABLED", "Hành động 'Hủy đơn hàng' đang ở mức Không sử dụng.")
        if quyet.can_duyet:
            raise LoiNghiepVuThuongMai(403, "AI_APPROVAL_REQUIRED", quyet.ly_do_duyet())
        if confirmation_message_id in (None, ""):
            raise LoiNghiepVuThuongMai(
                422,
                "CUSTOMER_MESSAGE_EVIDENCE_REQUIRED",
                "AI hủy đơn ở mức Tự động bắt buộc có confirmation_message_id thật của khách hàng.",
            )
    else:
        raise LoiNghiepVuThuongMai(403, "INVALID_CALLER_TYPE", f"caller_type không hợp lệ: {caller_type!r}")

    actor_name = _ten_nguoi_thuc_hien(nguoi_thuc_hien, caller_type=caller_type)
    actor_type_db = "ai_tool" if caller_type == "ai_tool" else "staff"
    idem_input = (idempotency_key or "").strip()

    can_huy_van_don_truoc: dict[str, Any] | None = None
    cmd_row: Any = None
    cmd_id: UUID | None = None
    canonical_payload: dict[str, Any] = {}
    ma_don_final = ""

    # PG TX 1 ngắn: Kiểm tra trạng thái đơn, nhánh Order Request chưa lên ERP vs Commercial Order đã có Sales Order
    async with _giao_dich_pg_ngan() as conn:
        await _khoa_tu_van_don_trong_tx(conn, oid)
        don_tx = await _kiem_pham_vi_don_hien_hanh(
            conn,
            oid,
            caller_type=caller_type,
            nguoi=nguoi_thuc_hien,
            conversation_id_ngu_canh=conv_uuid,
            khoa_dong=True,
        )

        if caller_type == "ai_tool" and confirmation_message_id is not None:
            msg_u = _ep_uuid(confirmation_message_id, ten_truong="confirmation_message_id")
            msg_row = await conn.fetchrow(
                "SELECT id, conversation_id, role, created_at FROM messages WHERE id = $1",
                msg_u,
            )
            if (
                msg_row is None
                or msg_row["conversation_id"] != conv_uuid
                or msg_row["role"] != "customer"
                or msg_row["created_at"] < don_tx["created_at"]
            ):
                raise LoiNghiepVuThuongMai(
                    409,
                    "INVALID_CANCEL_CONFIRMATION_MESSAGE",
                    "Tin nhắn xác nhận hủy đơn của khách không hợp lệ hoặc có trước khi đơn ra đời.",
                )

        if idem_input:
            existing_cmd = await conn.fetchrow(
                "SELECT * FROM commerce_commands WHERE idempotency_key = $1",
                idem_input,
            )
            if existing_cmd is not None:
                if UUID(str(existing_cmd["order_id"])) != oid:
                    raise LoiNghiepVuThuongMai(
                        409,
                        "IDEMPOTENCY_PAYLOAD_MISMATCH",
                        f"Idempotency key '{idem_input}' đã gắn với đơn hàng khác.",
                    )
                saved_pl = thao_tac_don._dict_tu_json(existing_cmd["canonical_payload"])
                wb_saved = {
                    k: saved_pl.get(k)
                    for k in ("waybill_status", "tracking_number", "has_active_waybill", "stock_out_status", "reconcile_pending")
                }
                exp_for_hash = (
                    int(expected_revision)
                    if expected_revision is not None
                    else int(existing_cmd["expected_revision"] or 0)
                )
                cand_cancel = {
                    "idempotency_key": idem_input,
                    "cskh_order_id": str(don_tx["ma_don"]),
                    "expected_revision": exp_for_hash,
                    "cancel_reason": ly_do,
                    "cskh_actor": actor_name,
                    **wb_saved,
                }
                replay = await _kiem_tra_replay_idempotency_neu_da_co(
                    conn,
                    idempotency_key=idem_input,
                    expected_command_type="cancel_order",
                    expected_request_hash=tinh_request_hash_chuan(cand_cancel),
                    loai_giao_dich="huy_don",
                    ten_cong_cu="huy_don_truoc_ban_giao",
                )
                if replay is not None:
                    return replay

        # Trường hợp 1: Hủy Order Request đang chờ duyệt (chưa từng tạo Sales Order / SRE / Coupon Usage trên ERPNext)
        if (
            don_tx.get("trang_thai_phe_duyet") == "cho_duyet"
            and not don_tx.get("erp_ma_don")
            and int(don_tx.get("erp_order_revision") or 0) == 0
        ):
            da_thu_req = int(don_tx.get("so_tien_da_thu") or 0)
            don_huy_req = await conn.fetchrow(
                """
                UPDATE orders
                SET trang_thai = 'da_huy',
                    trang_thai_phe_duyet = 'tu_choi',
                    trang_thai_thuong_mai = 'da_huy',
                    trang_thai_giu_hang = 'chua_giu',
                    trang_thai_hoan_tien = $2,
                    so_tien_can_hoan_vnd = $5,
                    cod_yeu_cau_thu_ho_vnd = 0,
                    ly_do_huy = $3,
                    huy_boi = $4,
                    huy_luc = now(),
                    updated_at = now()
                WHERE id = $1
                RETURNING *
                """,
                oid,
                "can_hoan_tien" if da_thu_req > 0 else "khong_can",
                ly_do,
                actor_name,
                da_thu_req if da_thu_req > 0 else 0,
            )
            if don_tx.get("quote_token_goc"):
                await conn.execute(
                    "UPDATE quote_snapshots SET status = 'released', updated_at = now() WHERE quote_token = $1",
                    don_tx["quote_token_goc"],
                )
            await db.log_event(
                "commerce.order.cancelled",
                actor=actor_name,
                ref_id=oid,
                conn=conn,
                ma_don=don_tx["ma_don"],
                order_request_only=True,
                ly_do_huy=ly_do,
            )
            await thong_bao_noi_bo.ket_thuc_duyet_don(conn, oid)
            hop_dong_req = kiem_soat_giao_dich.tao_hop_dong_ket_qua(
                loai_giao_dich="huy_don",
                ten_cong_cu="huy_don_truoc_ban_giao",
                trang_thai_ket_qua="thanh_cong_xac_thuc",
                ma_tham_chieu=str(don_huy_req["ma_don"]),
                bang_chung_xac_thuc=("order_request_cancelled=true",),
            )
            return {
                "ok": True,
                "http_status": 200,
                "idempotent_replay": False,
                "trang_thai_giao_dich": "thanh_cong_xac_thuc",
                "order_id": str(oid),
                "ma_don": str(don_huy_req["ma_don"]),
                "erp_ma_don": None,
                "erp_order_revision": 0,
                "refund_auto_marked": False,
                "axes": {
                    "phe_duyet": don_huy_req["trang_thai_phe_duyet"],
                    "thuong_mai": don_huy_req["trang_thai_thuong_mai"],
                    "giu_hang": don_huy_req["trang_thai_giu_hang"],
                    "van_chuyen": don_huy_req["trang_thai_van_chuyen"],
                    "thanh_toan": don_huy_req["trang_thai_thanh_toan"],
                    "doi_tra": don_huy_req["trang_thai_doi_tra"],
                    "hoan_tien": don_huy_req["trang_thai_hoan_tien"],
                    "dong_bo": don_huy_req["trang_thai_dong_bo"],
                },
                "_hop_dong_giao_dich": hop_dong_req,
            }

        if don_tx.get("trang_thai") == "da_huy" or don_tx.get("trang_thai_thuong_mai") == "da_huy":
            raise LoiNghiepVuThuongMai(409, "ALREADY_CANCELLED", f"Đơn hàng {don_tx['ma_don']} đã được hủy trước đó.")

        if expected_revision is None or isinstance(expected_revision, bool):
            raise LoiNghiepVuThuongMai(
                422,
                "MISSING_EXPECTED_REVISION",
                "Bắt buộc truyền expected_revision khi hủy đơn đã xác nhận trên ERPNext.",
            )
        cur_rev = int(don_tx.get("erp_order_revision") or 0)
        exp_rev = int(expected_revision)
        if exp_rev != cur_rev:
            raise LoiNghiepVuThuongMai(
                409,
                "STALE_ORDER_REVISION",
                f"Phiên bản đơn đã thay đổi (expected_revision={exp_rev}, current_revision={cur_rev}).",
                chi_tiet={"expected_revision": exp_rev, "current_revision": cur_rev},
            )

        wb_ctx = await _kiem_ranh_gioi_truoc_ban_giao_trong_tx(
            conn,
            don_tx,
            hanh_dong="hủy",
            cho_phep_huy_van_don_hoat_dong=True,
        )

        if wb_ctx.get("has_active_waybill"):
            ma_vd = str(wb_ctx.get("tracking_number") or "").strip()
            provider_code = str(wb_ctx.get("provider_code") or "").strip().lower()
            if not ma_vd or not provider_code:
                raise LoiNghiepVuThuongMai(
                    409,
                    "WAYBILL_CARRIER_UNKNOWN",
                    f"Đơn {don_tx['ma_don']} đang chờ lấy hàng nhưng thiếu mã vận đơn hoặc hãng vận chuyển; không thể hủy tự động.",
                    chi_tiet={"ma_van_don": ma_vd or None, "provider": provider_code or None},
                )
            claim_token = uuid4().hex
            st_req_cu = str(wb_ctx.get("waybill_req_status") or "")
            truoc_huy = str(wb_ctx.get("trang_thai_truoc_huy") or "") or (
                st_req_cu if st_req_cu and st_req_cu != "cancel_pending" else "confirmed"
            )
            wb_req_id = await conn.fetchval(
                """
                INSERT INTO shipping_waybill_requests (
                    order_id, ma_don, provider, client_order_code, trang_thai,
                    ma_van_don, trang_thai_truoc_huy, huy_ly_do, huy_boi, khoa_luc, khoa_boi
                ) VALUES ($1,$2,$3,$4,'cancel_pending',$5,'confirmed',$6,$7,now(),$8)
                ON CONFLICT (order_id) DO UPDATE
                SET trang_thai = 'cancel_pending',
                    trang_thai_truoc_huy = CASE
                        WHEN shipping_waybill_requests.trang_thai = 'cancel_pending'
                            THEN COALESCE(NULLIF(shipping_waybill_requests.trang_thai_truoc_huy, ''), 'confirmed')
                        ELSE shipping_waybill_requests.trang_thai END,
                    huy_ly_do = EXCLUDED.huy_ly_do,
                    huy_boi = EXCLUDED.huy_boi,
                    khoa_luc = now(),
                    khoa_boi = EXCLUDED.khoa_boi,
                    updated_at = now()
                RETURNING id
                """,
                oid,
                str(don_tx["ma_don"]),
                provider_code,
                str(don_tx["ma_don"]),
                ma_vd,
                ly_do,
                actor_name,
                claim_token,
            )
            await conn.execute(
                """
                UPDATE orders
                SET trang_thai_van_chuyen = 'cho_doi_soat_van_don',
                    updated_at = now()
                WHERE id = $1
                """,
                oid,
            )
            from agent.shipping import doi_soat as _ship_doi_soat  # noqa: PLC0415

            await _ship_doi_soat.ghi_su_kien_van_chuyen(
                conn,
                order_id=oid,
                waybill_request_id=wb_req_id,
                ma_don=str(don_tx["ma_don"]),
                provider=provider_code,
                event_type="waybill_cancel_requested",
                ma_van_don=ma_vd,
                description=f"Yêu cầu hủy vận đơn trước hủy đơn: {ly_do}",
                actor=actor_name,
                payload={"cancel_reason": ly_do},
            )
            can_huy_van_don_truoc = {
                "order_id": oid,
                "ma_don": str(don_tx["ma_don"]),
                "ma_van_don": ma_vd,
                "provider_code": provider_code,
                "was_cancel_pending": (st_req_cu == "cancel_pending"),
                "trang_thai_truoc_huy": truoc_huy,
                "waybill_request_id": wb_req_id,
                "claim_token": claim_token,
            }
        else:
            cmd_row, cmd_id, canonical_payload, ma_don_final = await _khoi_tao_lenh_huy_don_trong_tx(
                conn,
                don_tx=don_tx,
                exp_rev=exp_rev,
                ly_do=ly_do,
                actor_name=actor_name,
                actor_type_db=actor_type_db,
                idem_input=idem_input,
                wb_ctx=wb_ctx,
                max_attempts=max_attempts,
                send_notification=send_notification,
            )

    # PG TX 1 ĐÃ ĐÓNG!
    if can_huy_van_don_truoc is not None:
        from agent.shipping import doi_soat as _ship_doi_soat  # noqa: PLC0415
        from agent.shipping import service as _ship_service  # noqa: PLC0415

        kq_huy_vd = await _ship_service.goi_hang_huy_van_don_truoc_huy_don(
            order_id=can_huy_van_don_truoc["order_id"],
            ma_don=can_huy_van_don_truoc["ma_don"],
            ma_van_don=can_huy_van_don_truoc["ma_van_don"],
            provider_code=can_huy_van_don_truoc["provider_code"],
            was_cancel_pending=can_huy_van_don_truoc["was_cancel_pending"],
            trang_thai_truoc_huy=can_huy_van_don_truoc["trang_thai_truoc_huy"],
            waybill_request_id=can_huy_van_don_truoc["waybill_request_id"],
            ly_do_huy=ly_do,
            actor_name=actor_name,
            claim_token=can_huy_van_don_truoc["claim_token"],
            shipping_provider=shipping_provider,
        )

        # TX 1b: Khóa bền vững việc hãng ĐÃ hủy vận đơn thành công trước khi phát lệnh hủy ERPNext
        # so that retry after ERPNext failure will skip carrier cancel safely.
        now_huy = datetime.now(timezone.utc)
        ev_huy_json = _ship_doi_soat._jsonb([{
            "time": now_huy.isoformat(),
            "status": "cancelled",
            "description": f"Đã hủy vận đơn {can_huy_van_don_truoc['ma_van_don']} trước bàn giao: {ly_do}",
            "carrier": can_huy_van_don_truoc["provider_code"],
        }])
        async with _giao_dich_pg_ngan() as conn1b:
            await conn1b.execute(
                """
                UPDATE shipping_waybill_requests
                SET trang_thai = 'cancelled',
                    trang_thai_truoc_huy = NULL,
                    huy_luc = now(),
                    huy_boi = $2,
                    huy_ly_do = $3,
                    huy_loi_cuoi = NULL,
                    khoa_luc = NULL,
                    khoa_boi = NULL,
                    du_lieu_phan_hoi = $4::jsonb,
                    updated_at = now()
                WHERE id = $1
                """,
                can_huy_van_don_truoc["waybill_request_id"],
                actor_name,
                ly_do,
                _ship_doi_soat._jsonb(kq_huy_vd.get("du_lieu_goc") or {}),
            )
            await conn1b.execute(
                """
                UPDATE orders
                SET trang_thai_giao_hang = 'cancelled',
                    trang_thai_van_chuyen = 'da_huy_van_don',
                    cap_nhat_van_chuyen_luc = now(),
                    lich_su_giao_hang = COALESCE(lich_su_giao_hang, '[]'::jsonb) || $2::jsonb,
                    erp_van_chuyen_trang_thai = CASE
                        WHEN erp_ma_don IS NOT NULL THEN 'skipped_cancelled'
                        ELSE erp_van_chuyen_trang_thai END,
                    updated_at = now()
                WHERE id = $1
                """,
                oid,
                ev_huy_json,
            )
            await _ship_doi_soat.ghi_su_kien_van_chuyen(
                conn1b,
                order_id=oid,
                waybill_request_id=can_huy_van_don_truoc["waybill_request_id"],
                ma_don=can_huy_van_don_truoc["ma_don"],
                provider=can_huy_van_don_truoc["provider_code"],
                event_type="waybill_cancelled",
                ma_van_don=can_huy_van_don_truoc["ma_van_don"],
                carrier_status="cancelled",
                internal_status="cancelled",
                description=f"Đã hủy vận đơn thành công trước hủy đơn: {ly_do}",
                actor=actor_name,
                payload=kq_huy_vd.get("du_lieu_goc") or {},
                occurred_at=now_huy,
            )
            await db.log_event(
                "shipping.waybill_cancelled",
                ref_id=oid,
                actor=actor_name,
                conn=conn1b,
                ma_don=can_huy_van_don_truoc["ma_don"],
                ma_van_don=can_huy_van_don_truoc["ma_van_don"],
                carrier=can_huy_van_don_truoc["provider_code"],
            )

        # TX 1c: Ghi lệnh `cancel_order` vào `commerce_commands` với snapshot ĐÃ có `da_huy_van_don`.
        async with _giao_dich_pg_ngan() as conn1c:
            await _khoa_tu_van_don_trong_tx(conn1c, oid)
            don_sau_vd = await _kiem_pham_vi_don_hien_hanh(
                conn1c,
                oid,
                caller_type=caller_type,
                nguoi=nguoi_thuc_hien,
                conversation_id_ngu_canh=conv_uuid,
                khoa_dong=True,
            )
            if don_sau_vd.get("trang_thai") == "da_huy" or don_sau_vd.get("trang_thai_thuong_mai") == "da_huy":
                raise LoiNghiepVuThuongMai(409, "ALREADY_CANCELLED", f"Đơn hàng {don_sau_vd['ma_don']} đã được hủy.")
            cur_rev2 = int(don_sau_vd.get("erp_order_revision") or 0)
            exp_rev2 = int(expected_revision)
            if exp_rev2 != cur_rev2:
                raise LoiNghiepVuThuongMai(
                    409,
                    "STALE_ORDER_REVISION",
                    f"Phiên bản đơn đã thay đổi (expected_revision={exp_rev2}, current_revision={cur_rev2}).",
                    chi_tiet={"expected_revision": exp_rev2, "current_revision": cur_rev2},
                )
            wb_ctx2 = await _kiem_ranh_gioi_truoc_ban_giao_trong_tx(conn1c, don_sau_vd, hanh_dong="hủy")
            cmd_row, cmd_id, canonical_payload, ma_don_final = await _khoi_tao_lenh_huy_don_trong_tx(
                conn1c,
                don_tx=don_sau_vd,
                exp_rev=exp_rev2,
                ly_do=ly_do,
                actor_name=actor_name,
                actor_type_db=actor_type_db,
                idem_input=idem_input,
                wb_ctx=wb_ctx2,
                max_attempts=max_attempts,
                send_notification=send_notification,
            )

    assert cmd_id is not None
    erp = await lay_nguon_erpnext_v2(adapter)
    if _truoc_khi_goi_erp is not None:
        await _truoc_khi_goi_erp(dict(cmd_row))

    khang_dinh_khong_giu_pg_tx_qua_http("cancel_sales_order_atomic")
    try:
        erp_resp = await erp.cancel_sales_order_atomic(canonical_payload)
    except LoiTuChoiNghiepVuERP as exc:
        async with _giao_dich_pg_ngan() as conn2:
            await ap_dung_tu_choi_lenh_xac_dinh(conn2, cmd_id=cmd_id, exc=exc, expected_fencing_token=1)
            await db.log_event(
                "commerce.command.rejected",
                actor=actor_name,
                ref_id=oid,
                conn=conn2,
                command_id=str(cmd_id),
                command_type="cancel_order",
                ma_don=ma_don_final,
                ma_loi=exc.ma_loi,
            )
        raise _chuyen_loi_erp_sang_nghiep_vu(exc) from exc
    except (LoiChuaXacDinhKetQuaERP, LoiKetNoiHoacHeThongERP) as exc:
        async with _giao_dich_pg_ngan() as conn2:
            kq_unk = await ghi_nhan_lenh_chua_ro_ket_qua(
                conn2,
                cmd_id=cmd_id,
                exc=exc,
                status_dich="unknown_timeout",
                expected_fencing_token=1,
            )
            await db.log_event(
                "commerce.command.unknown_timeout",
                actor=actor_name,
                ref_id=oid,
                conn=conn2,
                command_id=str(cmd_id),
                command_type="cancel_order",
                ma_don=ma_don_final,
                ma_loi=exc.ma_loi,
            )
        return _phan_hoi_chua_ro_ket_qua(
            loai_giao_dich="huy_don",
            ten_cong_cu="huy_don_truoc_ban_giao",
            ma_don=ma_don_final,
            order_id=oid,
            cmd_row=kq_unk.get("command") or cmd_row,
            thong_diep=exc.thong_diep,
        )

    if _sau_khi_erp_commit_truoc_projection is not None:
        await _sau_khi_erp_commit_truoc_projection(dict(cmd_row), dict(erp_resp))

    try:
        async with _giao_dich_pg_ngan() as conn2:
            kq_ap = await ap_dung_ket_qua_lenh_da_xac_thuc(
                conn2,
                cmd_id=cmd_id,
                erp_resp=erp_resp,
                expected_fencing_token=1,
            )
            if kq_ap.get("fenced"):
                don_hien = await conn2.fetchrow("SELECT * FROM orders WHERE id = $1", oid)
                cmd_hien = await conn2.fetchrow("SELECT * FROM commerce_commands WHERE id = $1", cmd_id)
                return _phan_hoi_thanh_cong_xac_thuc(
                    loai_giao_dich="huy_don",
                    ten_cong_cu="huy_don_truoc_ban_giao",
                    don_row=dict(don_hien),
                    cmd_row=dict(cmd_hien),
                    idempotent_replay=True,
                )
            await db.log_event(
                "commerce.order.cancelled",
                actor=actor_name,
                ref_id=oid,
                conn=conn2,
                ma_don=ma_don_final,
                cancelled_sales_order=erp_resp.get("cancelled_sales_order"),
                released_coupon_policy=erp_resp.get("released_coupon_policy"),
                revision=erp_resp.get("revision"),
            )
    except Exception as exc_tx2:  # noqa: BLE001
        cmd_rec = await _chuyen_pending_reconcile_khi_loi_tx2_sau_erp(
            cmd_id=cmd_id,
            order_id=oid,
            ma_don=ma_don_final,
            command_type="cancel_order",
            actor_name=actor_name,
            exc=exc_tx2,
            cmd_fallback=cmd_row,
        )
        return _phan_hoi_chua_ro_ket_qua(
            loai_giao_dich="huy_don",
            ten_cong_cu="huy_don_truoc_ban_giao",
            ma_don=ma_don_final,
            order_id=oid,
            cmd_row=cmd_rec,
            thong_diep=f"Chứng từ ERPNext đã hủy nhưng bước đồng bộ nội bộ/hàng đợi thông báo tạm gián đoạn ({type(exc_tx2).__name__}); đang đối soát tự động.",
        )

    await uy_quyen.dong_theo_don(oid, "huy", boi=actor_name)
    out = _phan_hoi_thanh_cong_xac_thuc(
        loai_giao_dich="huy_don",
        ten_cong_cu="huy_don_truoc_ban_giao",
        don_row=kq_ap["order"],
        cmd_row=kq_ap["command"],
        idempotent_replay=bool(erp_resp.get("idempotent_replay")),
        notification_outbox_job_id=kq_ap.get("notification_outbox_job_id"),
    )
    out["released_coupon_policy"] = erp_resp.get("released_coupon_policy")
    out["refund_auto_marked"] = False
    out["so_tien_can_hoan_vnd"] = int(kq_ap["order"].get("so_tien_can_hoan_vnd") or 0)
    if can_huy_van_don_truoc is not None:
        out["waybill_cancelled"] = True
        out["ma_van_don"] = can_huy_van_don_truoc["ma_van_don"]
    return out


# ==============================================================================
# VI.7. Bàn giao và xuất kho (`ban_giao_xuat_kho`) — TK-09, INV-09, OPEN-06
# ==============================================================================


async def ban_giao_xuat_kho(
    *,
    order_id: UUID | str,
    expected_revision: int,
    bang_chung_ban_giao: Mapping[str, Any] | None = None,
    idempotency_key: str | None = None,
    send_notification: bool = True,
    max_attempts: int = MAX_ATTEMPTS_MAC_DINH,
    caller_type: str = "staff",
    nguoi_thuc_hien: Mapping[str, Any] | None = None,
    raw_args: Mapping[str, Any] | None = None,
    adapter: Any = None,
    _truoc_khi_goi_erp: Callable[[dict[str, Any]], Awaitable[None]] | None = None,
    _sau_khi_erp_commit_truoc_projection: Callable[[dict[str, Any], dict[str, Any]], Awaitable[None]] | None = None,
) -> dict[str, Any]:
    """Xuất kho bàn giao 100% đơn qua `deliver_order_atomic` khi bằng chứng bàn giao được backend xác minh.

    - Cấm tuyệt đối AI hoặc boolean từ client tự kích hoạt xuất kho (`TK-23` / `INV-09`).
    - Trước khi gọi HTTP tới ERPNext, lưu bền vững `trang_thai_giu_hang = 'cho_xuat_kho_ban_giao'`
      (`handoff_pending_stock_out`) để nếu ERPNext trả 503/timeout thì mọi lệnh sửa/hủy đơn đều bị
      chặn cứng cho tới khi `reconcile_worker` đối soát xong `Delivery Note`!
    """
    _chan_co_xac_nhan_khong_tin_cay(raw_args, ngu_canh="bàn giao xuất kho")
    oid = _ep_uuid(order_id, ten_truong="order_id")

    if caller_type == "ai_tool":
        await db.log_event(
            "commerce.security.blocked",
            actor="agent",
            ref_id=oid,
            ly_do="AI cố gọi ban_giao_xuat_kho (vi phạm TK-23 / WP-CM-02)",
        )
        raise LoiNghiepVuThuongMai(
            403,
            "AI_HANDOFF_STOCK_OUT_FORBIDDEN",
            "AI tuyệt đối không được thực hiện xác nhận bàn giao hoặc xuất kho (TK-23).",
        )
    if caller_type == "staff":
        _kiem_quyen_nhan_vien(
            nguoi_thuc_hien,
            ("van_chuyen.ban_giao",),
            hanh_dong_mo_ta="xác nhận bàn giao kiện hàng và xuất kho",
        )
    elif caller_type != "system":
        raise LoiNghiepVuThuongMai(403, "INVALID_CALLER_TYPE", f"caller_type không hợp lệ: {caller_type!r}")

    if isinstance(expected_revision, bool) or expected_revision is None or int(expected_revision) < 1:
        raise LoiNghiepVuThuongMai(422, "INVALID_EXPECTED_REVISION", "expected_revision không hợp lệ.")
    exp_rev = int(expected_revision)

    # Xác minh cấu trúc bằng chứng bàn giao tại backend (không nhận boolean thô);
    # nếu đang retry có kiểm soát cho đơn `cho_xuat_kho_ban_giao` (sau khi gỡ Stock Hold D-INV-01), cho phép kế thừa bằng chứng đã lưu!
    handoff_ref_full: str | None = None
    if bang_chung_ban_giao is not None:
        if not isinstance(bang_chung_ban_giao, Mapping):
            raise LoiNghiepVuThuongMai(
                422,
                "HANDOFF_EVIDENCE_REQUIRED",
                "Bắt buộc cung cấp hồ sơ bằng chứng bàn giao hợp lệ (nguon_xac_minh + ma_bang_chung) trước khi xuất kho.",
            )
        nguon_bc = str(bang_chung_ban_giao.get("handoff_source") or bang_chung_ban_giao.get("nguon_xac_minh") or "").strip()
        ma_bc = str(bang_chung_ban_giao.get("handoff_ref") or bang_chung_ban_giao.get("ma_bang_chung") or "").strip()
        if nguon_bc not in {"staff_handover_scan", "carrier_webhook_picked"} or len(ma_bc) < 4:
            raise LoiNghiepVuThuongMai(
                422,
                "INVALID_HANDOFF_EVIDENCE",
                "Bằng chứng bàn giao phải có handoff_source thuộc {'staff_handover_scan', 'carrier_webhook_picked'} "
                "và mã tham chiếu handoff_ref tối thiểu 4 ký tự.",
            )
        handoff_ref_full = f"{nguon_bc}:{ma_bc}"

    actor_name = _ten_nguoi_thuc_hien(nguoi_thuc_hien, caller_type=caller_type)
    idem_input = (idempotency_key or "").strip()

    async with _giao_dich_pg_ngan() as conn:
        await _khoa_tu_van_don_trong_tx(conn, oid)
        don_tx = await _kiem_pham_vi_don_hien_hanh(
            conn,
            oid,
            caller_type="staff" if caller_type == "staff" else "system",
            nguoi=nguoi_thuc_hien,
            khoa_dong=True,
        )

        if handoff_ref_full is None:
            saved_ev = str(don_tx.get("handoff_evidence_ref") or "").strip()
            if (
                saved_ev
                and str(don_tx.get("trang_thai_giu_hang") or "") == "cho_xuat_kho_ban_giao"
                and str(don_tx.get("trang_thai_dong_bo") or "") == "can_xu_ly_thu_cong"
            ):
                handoff_ref_full = saved_ev
            else:
                raise LoiNghiepVuThuongMai(
                    422,
                    "HANDOFF_EVIDENCE_REQUIRED",
                    "Bắt buộc cung cấp hồ sơ bằng chứng bàn giao hợp lệ (nguon_xac_minh + ma_bang_chung) trước khi xuất kho.",
                )

        if idem_input:
            cand_deliver = {
                "idempotency_key": idem_input,
                "cskh_order_id": str(don_tx["ma_don"]),
                "expected_revision": exp_rev,
                "handoff_verified": True,
                "handoff_evidence_ref": handoff_ref_full,
            }
            replay = await _kiem_tra_replay_idempotency_neu_da_co(
                conn,
                idempotency_key=idem_input,
                expected_command_type="deliver_order",
                expected_request_hash=tinh_request_hash_chuan(cand_deliver),
                loai_giao_dich="tao_van_don",
                ten_cong_cu="ban_giao_xuat_kho",
            )
            if replay is not None:
                return replay

        if don_tx.get("erp_delivery_note") or don_tx.get("trang_thai_giu_hang") == "da_xuat_kho":
            raise LoiNghiepVuThuongMai(
                409,
                "ALREADY_HANDED_OFF",
                f"Đơn hàng {don_tx['ma_don']} đã xuất kho qua phiếu {don_tx.get('erp_delivery_note')}.",
            )
        if str(don_tx.get("trang_thai_thuong_mai") or "") != "da_xac_nhan" or not don_tx.get("erp_ma_don"):
            raise LoiNghiepVuThuongMai(
                409,
                "ORDER_NOT_CONFIRMED",
                f"Đơn hàng {don_tx['ma_don']} chưa ở trạng thái đã xác nhận trên ERPNext, không thể xuất kho.",
            )
        tt_giu_hien = str(don_tx.get("trang_thai_giu_hang") or "")
        dang_retry_sau_hold = (
            tt_giu_hien == "cho_xuat_kho_ban_giao"
            and str(don_tx.get("trang_thai_dong_bo") or "") == "can_xu_ly_thu_cong"
        )
        if tt_giu_hien != "da_giu_du" and not dang_retry_sau_hold:
            raise LoiNghiepVuThuongMai(
                409,
                "ORDER_STOCK_NOT_READY_FOR_HANDOFF",
                f"Trạng thái giữ hàng hiện tại là '{tt_giu_hien}', không thể xuất kho mới.",
            )
        cur_rev = int(don_tx.get("erp_order_revision") or 0)
        if exp_rev != cur_rev:
            raise LoiNghiepVuThuongMai(
                409,
                "STALE_ORDER_REVISION",
                f"Phiên bản đơn đã thay đổi (expected_revision={exp_rev}, current_revision={cur_rev}).",
                chi_tiet={"expected_revision": exp_rev, "current_revision": cur_rev},
            )

        if dang_retry_sau_hold:
            # Khi phát lại xuất kho sau khi đã xử lý Stock Hold (D-INV-01), chỉ đóng lệnh deliver_order trước đó
            # nếu đã được chứng minh ERPNext rollback (`tx_rolled_back = TRUE` & `error_code = 'SKU_ON_STOCK_DISCREPANCY_HOLD'`);
            # tuyệt đối không đóng lệnh chưa rõ kết quả (`tx_rolled_back = FALSE`).
            await conn.execute(
                """
                UPDATE commerce_commands
                SET status = 'rejected',
                    updated_at = now()
                WHERE order_id = $1
                  AND command_type = 'deliver_order'
                  AND status = 'manual_required'
                  AND tx_rolled_back IS TRUE
                  AND error_code = 'SKU_ON_STOCK_DISCREPANCY_HOLD'
                """,
                oid,
            )

        if idem_input:
            idem_final = idem_input
        elif dang_retry_sau_hold:
            so_lenh_dlv_cu = int(
                await conn.fetchval(
                    "SELECT COUNT(*) FROM commerce_commands WHERE order_id = $1 AND command_type = 'deliver_order'",
                    oid,
                )
                or 0
            )
            idem_final = f"cmd:deliver:{oid}:r{exp_rev}:retry{so_lenh_dlv_cu + 1}"
        else:
            idem_final = f"cmd:deliver:{oid}:r{exp_rev}"
        canonical_payload: dict[str, Any] = {
            "idempotency_key": idem_final,
            "cskh_order_id": str(don_tx["ma_don"]),
            "expected_revision": exp_rev,
            "handoff_verified": True,
            "handoff_evidence_ref": handoff_ref_full,
        }
        req_hash = tinh_request_hash_chuan(canonical_payload)
        snap_truoc = _anh_chup_truoc_lenh(don_tx)
        cmd_id = uuid4()

        try:
            cmd_row = await conn.fetchrow(
                """
                INSERT INTO commerce_commands (
                    id, command_type, order_id, cskh_order_id, contact_id, conversation_id,
                    idempotency_key, canonical_payload, request_hash, expected_revision,
                    order_snapshot_before, status, fencing_token,
                    lease_owner, leased_at, lease_expires_at, max_attempts,
                    actor, actor_type, send_notification
                ) VALUES (
                    $1,'deliver_order',$2,$3,$4,$5,
                    $6,$7,$8,$9,
                    $10,'dispatched',1,
                    $11,now(),now() + make_interval(secs => $16::double precision),$12,
                    $13,$14,$15
                )
                RETURNING *
                """,
                cmd_id,
                oid,
                str(don_tx["ma_don"]),
                don_tx.get("contact_id"),
                don_tx.get("conversation_id"),
                idem_final,
                canonical_payload,
                req_hash,
                exp_rev,
                snap_truoc,
                f"inline:{actor_name}",
                max(
                    1,
                    int(
                        settings.commerce_command_max_attempts
                        if max_attempts == MAX_ATTEMPTS_MAC_DINH
                        else max_attempts
                    ),
                ),
                actor_name,
                "staff" if caller_type == "staff" else "system",
                bool(send_notification),
                max(1.0, float(settings.commerce_command_lease_seconds)),
            )
        except asyncpg.UniqueViolationError as exc:
            cname = getattr(exc, "constraint_name", "") or ""
            if "idempotency_key" in cname:
                raise LoiNghiepVuThuongMai(
                    409,
                    "IDEMPOTENCY_PAYLOAD_MISMATCH",
                    f"Idempotency key '{idem_final}' đã dùng với nội dung khác.",
                ) from exc
            raise LoiNghiepVuThuongMai(
                409,
                "CONCURRENT_ORDER_COMMAND_IN_FLIGHT",
                f"Đơn hàng {don_tx['ma_don']} đang có giao dịch khác đang xử lý.",
            ) from exc

        # Bảo toàn `handoff_pending_stock_out` (`cho_xuat_kho_ban_giao`) bền vững trước HTTP!
        await conn.execute(
            """
            UPDATE orders
            SET handoff_evidence_ref = $2,
                handoff_verified_at = now(),
                handoff_verified_by = $3,
                trang_thai_giu_hang = 'cho_xuat_kho_ban_giao',
                trang_thai_dong_bo = 'dang_xu_ly',
                updated_at = now()
            WHERE id = $1
            """,
            oid,
            handoff_ref_full,
            actor_name,
        )
        ma_don_final = str(don_tx["ma_don"])

    # PG TX 1 ĐÃ ĐÓNG!
    erp = await lay_nguon_erpnext_v2(adapter)
    if _truoc_khi_goi_erp is not None:
        await _truoc_khi_goi_erp(dict(cmd_row))

    khang_dinh_khong_giu_pg_tx_qua_http("deliver_order_atomic")
    try:
        erp_resp = await erp.deliver_order_atomic(canonical_payload)
    except LoiTuChoiNghiepVuERP as exc:
        kq_rej_dlv: dict[str, Any] = {}
        async with _giao_dich_pg_ngan() as conn2:
            kq_rej_dlv = await ap_dung_tu_choi_lenh_xac_dinh(conn2, cmd_id=cmd_id, exc=exc, expected_fencing_token=1)
            await db.log_event(
                "commerce.reconcile.manual_required" if kq_rej_dlv.get("manual_required") else "commerce.command.rejected",
                actor=actor_name,
                ref_id=oid,
                conn=conn2,
                command_id=str(cmd_id),
                command_type="deliver_order",
                ma_don=ma_don_final,
                ma_loi=exc.ma_loi,
                handoff_preserved=bool(kq_rej_dlv.get("manual_required")),
            )
        err_out = _chuyen_loi_erp_sang_nghiep_vu(exc)
        if kq_rej_dlv.get("manual_required"):
            err_out.chi_tiet["handoff_preserved"] = True
            err_out.chi_tiet["trang_thai_giu_hang"] = "cho_xuat_kho_ban_giao"
            err_out.chi_tiet["trang_thai_dong_bo"] = "can_xu_ly_thu_cong"
            err_out.chi_tiet["command_status"] = "manual_required"
        raise err_out from exc
    except (LoiChuaXacDinhKetQuaERP, LoiKetNoiHoacHeThongERP) as exc:
        async with _giao_dich_pg_ngan() as conn2:
            kq_unk = await ghi_nhan_lenh_chua_ro_ket_qua(
                conn2,
                cmd_id=cmd_id,
                exc=exc,
                status_dich="unknown_timeout",
                expected_fencing_token=1,
            )
            await db.log_event(
                "commerce.command.unknown_timeout",
                actor=actor_name,
                ref_id=oid,
                conn=conn2,
                command_id=str(cmd_id),
                command_type="deliver_order",
                ma_don=ma_don_final,
                ma_loi=exc.ma_loi,
            )
        return _phan_hoi_chua_ro_ket_qua(
            loai_giao_dich="tao_van_don",
            ten_cong_cu="ban_giao_xuat_kho",
            ma_don=ma_don_final,
            order_id=oid,
            cmd_row=kq_unk.get("command") or cmd_row,
            thong_diep=exc.thong_diep,
        )

    if _sau_khi_erp_commit_truoc_projection is not None:
        await _sau_khi_erp_commit_truoc_projection(dict(cmd_row), dict(erp_resp))

    try:
        async with _giao_dich_pg_ngan() as conn2:
            kq_ap = await ap_dung_ket_qua_lenh_da_xac_thuc(
                conn2,
                cmd_id=cmd_id,
                erp_resp=erp_resp,
                expected_fencing_token=1,
            )
            if kq_ap.get("fenced"):
                don_hien = await conn2.fetchrow("SELECT * FROM orders WHERE id = $1", oid)
                cmd_hien = await conn2.fetchrow("SELECT * FROM commerce_commands WHERE id = $1", cmd_id)
                return _phan_hoi_thanh_cong_xac_thuc(
                    loai_giao_dich="tao_van_don",
                    ten_cong_cu="ban_giao_xuat_kho",
                    don_row=dict(don_hien),
                    cmd_row=dict(cmd_hien),
                    idempotent_replay=True,
                )
            await db.log_event(
                "commerce.order.delivered",
                actor=actor_name,
                ref_id=oid,
                conn=conn2,
                ma_don=ma_don_final,
                delivery_note=erp_resp.get("delivery_note"),
                sales_order=erp_resp.get("sales_order"),
                revision=erp_resp.get("revision"),
            )
    except Exception as exc_tx2:  # noqa: BLE001
        cmd_rec = await _chuyen_pending_reconcile_khi_loi_tx2_sau_erp(
            cmd_id=cmd_id,
            order_id=oid,
            ma_don=ma_don_final,
            command_type="deliver_order",
            actor_name=actor_name,
            exc=exc_tx2,
            cmd_fallback=cmd_row,
        )
        return _phan_hoi_chua_ro_ket_qua(
            loai_giao_dich="tao_van_don",
            ten_cong_cu="ban_giao_xuat_kho",
            ma_don=ma_don_final,
            order_id=oid,
            cmd_row=cmd_rec,
            thong_diep=f"Phiếu xuất kho ERPNext đã xử lý nhưng bước đồng bộ nội bộ/hàng đợi thông báo tạm gián đoạn ({type(exc_tx2).__name__}); đang đối soát tự động.",
        )

    return _phan_hoi_thanh_cong_xac_thuc(
        loai_giao_dich="tao_van_don",
        ten_cong_cu="ban_giao_xuat_kho",
        don_row=kq_ap["order"],
        cmd_row=kq_ap["command"],
        idempotent_replay=bool(erp_resp.get("idempotent_replay")),
        notification_outbox_job_id=kq_ap.get("notification_outbox_job_id"),
    )


# ==============================================================================
# VI.8. Thanh toán thủ công (`DH-12`) & Truy vết phiên bản chứng từ (`DH-03`, `DH-11`)
# ==============================================================================


async def ghi_nhan_thanh_toan_thu_cong(
    *,
    order_id: UUID | str,
    amount_vnd: int,
    payment_method: str = "bank_transfer",
    idempotency_key: str,
    reference_code: str | None = None,
    note: str | None = None,
    paid_at: datetime | str | None = None,
    nguoi_thuc_hien: Mapping[str, Any] | None = None,
    caller_type: str = "staff",
) -> dict[str, Any]:
    """Ủy quyền sang dịch vụ Sổ thanh toán vận hành `agent.commerce.thanh_toan` (`DH-12`, `WP-CM-08` Mục 5.5)."""
    from agent.commerce.thanh_toan import ghi_nhan_thanh_toan_don_hang

    return await ghi_nhan_thanh_toan_don_hang(
        order_id=order_id,
        amount_vnd=amount_vnd,
        payment_method=payment_method,
        idempotency_key=idempotency_key,
        reference_code=reference_code,
        note=note,
        paid_at=paid_at,
        nguoi_thuc_hien=nguoi_thuc_hien,
        caller_type=caller_type,
    )


async def truy_vet_lich_su_phien_ban_don(
    order_id: UUID | str,
    *,
    nguoi_thuc_hien: Mapping[str, Any] | None = None,
    caller_type: str = "staff",
    conversation_id: UUID | str | None = None,
) -> dict[str, Any]:
    """Đọc đầy đủ lịch sử liên kết đơn CSKH ổn định với chuỗi `Sales Order` / `Delivery Note` revision (`DH-03`, `DH-11`)."""
    oid = _ep_uuid(order_id, ten_truong="order_id")
    conv_uuid = _ep_uuid(conversation_id, ten_truong="conversation_id") if conversation_id else None
    if caller_type == "staff":
        _kiem_quyen_nhan_vien(nguoi_thuc_hien, ("don.doc",), hanh_dong_mo_ta="xem lịch sử phiên bản đơn")

    async with _giao_dich_pg_ngan() as conn:
        don = await _kiem_pham_vi_don_hien_hanh(
            conn,
            oid,
            caller_type=caller_type,
            nguoi=nguoi_thuc_hien,
            conversation_id_ngu_canh=conv_uuid,
        )
        revs = await conn.fetch(
            """
            SELECT *
            FROM order_erp_revisions
            WHERE order_id = $1
            ORDER BY revision_no ASC
            """,
            oid,
        )
        cmds = await conn.fetch(
            """
            SELECT id, command_type, idempotency_key, status, fencing_token, attempt_count,
                   erp_doc_type, erp_doc_name, erp_revision, erp_branch, error_code,
                   notification_outbox_job_id, created_at, completed_at
            FROM commerce_commands
            WHERE order_id = $1
            ORDER BY created_at ASC
            """,
            oid,
        )
        payments = await conn.fetch(
            """
            SELECT id, idempotency_key, amount_vnd, payment_method, reference_code, note, recorded_by, paid_at
            FROM payment_transactions
            WHERE order_id = $1
            ORDER BY paid_at ASC
            """,
            oid,
        )

    return {
        "order_id": str(don["id"]),
        "ma_don": str(don["ma_don"]),
        "erp_ma_don_hien_hanh": don.get("erp_ma_don"),
        "erp_delivery_note": don.get("erp_delivery_note"),
        "erp_order_revision": int(don.get("erp_order_revision") or 0),
        "axes": {
            "phe_duyet": don["trang_thai_phe_duyet"],
            "thuong_mai": don["trang_thai_thuong_mai"],
            "giu_hang": don["trang_thai_giu_hang"],
            "van_chuyen": don["trang_thai_van_chuyen"],
            "thanh_toan": don["trang_thai_thanh_toan"],
            "doi_tra": don["trang_thai_doi_tra"],
            "hoan_tien": don["trang_thai_hoan_tien"],
            "dong_bo": don["trang_thai_dong_bo"],
        },
        "revisions": [
            {
                "revision_no": int(r["revision_no"]),
                "sales_order_name": r["sales_order_name"],
                "previous_sales_order_name": r["previous_sales_order_name"],
                "delivery_note_name": r["delivery_note_name"],
                "action_type": r["action_type"],
                "erp_branch": r["erp_branch"],
                "is_active": bool(r["is_active"]),
                "applied_policy_code": r["applied_policy_code"],
                "applied_voucher_code": r["applied_voucher_code"],
                "coupon_usage_name": r["coupon_usage_name"],
                "erp_grand_total_vnd": int(r["erp_grand_total_vnd"]),
                "payable_total_vnd": int(r["payable_total_vnd"]),
                "actor": r["actor"],
                "reason": r["reason"],
                "created_at": r["created_at"].isoformat(),
            }
            for r in revs
        ],
        "commands": [
            {
                "id": str(c["id"]),
                "command_type": c["command_type"],
                "idempotency_key": c["idempotency_key"],
                "status": c["status"],
                "fencing_token": int(c["fencing_token"]),
                "attempt_count": int(c["attempt_count"]),
                "erp_doc_type": c["erp_doc_type"],
                "erp_doc_name": c["erp_doc_name"],
                "erp_revision": c["erp_revision"],
                "erp_branch": c["erp_branch"],
                "error_code": c["error_code"],
                "notification_outbox_job_id": (
                    str(c["notification_outbox_job_id"]) if c["notification_outbox_job_id"] else None
                ),
                "created_at": c["created_at"].isoformat(),
                "completed_at": c["completed_at"].isoformat() if c["completed_at"] else None,
            }
            for c in cmds
        ],
        "payments": [
            {
                "id": str(p["id"]),
                "idempotency_key": p["idempotency_key"],
                "amount_vnd": int(p["amount_vnd"]),
                "payment_method": p["payment_method"],
                "reference_code": p["reference_code"],
                "note": p["note"],
                "recorded_by": p["recorded_by"],
                "paid_at": p["paid_at"].isoformat(),
            }
            for p in payments
        ],
    }


# ==============================================================================
# VIII. Đối soát sổ cái Voucher (`doi_soat_so_cai_voucher`) — PG0-07, INV-05
# ==============================================================================


def _phan_loai_pham_vi_policy(
    policy_code: str | None,
    sales_order: str | None,
    *,
    historical_prefixes: Sequence[str] = TIEN_TO_LICH_SU_KIEM_THU,
) -> str:
    pc = (policy_code or "").strip().upper()
    so = (sales_order or "").strip().upper()
    for pfx in historical_prefixes:
        p_up = pfx.upper()
        if (pc and pc.startswith(p_up)) or (so and so.startswith(p_up)):
            return "historical_poc_or_test"
    return "b1_lean_operational"


async def doi_soat_so_cai_voucher(
    *,
    policy_prefix: str = "",
    historical_prefixes: Sequence[str] = TIEN_TO_LICH_SU_KIEM_THU,
    caller_type: str = "system",
    nguoi_thuc_hien: Mapping[str, Any] | None = None,
    adapter: Any = None,
) -> dict[str, Any]:
    """Đối soát chỉ đọc sổ cái `CSKH Coupon Usage` vs `CSKH Promotion Policy.used_count` (`PG0-07`).

    Bất biến:
    - TUYỆT ĐỐI KHÔNG tự clamp hay sửa `used_count` để che giấu sai lệch (`INV-05`).
    - Phân biệt tường minh dữ liệu kiểm thử lịch sử (`historical_poc_or_test`) với sai lệch vận hành
      của luồng `B1-Lean` (`b1_lean_operational`).
    - Ghi nhận cảnh báo bền vững vào `voucher_reconciliation_alerts` kèm bằng chứng đầy đủ để xử lý đúng thẩm quyền.
    """
    if caller_type == "staff":
        _kiem_quyen_nhan_vien(
            nguoi_thuc_hien,
            ("khuyen_mai.doc", "khuyen_mai.sua", "don.duyet"),
            hanh_dong_mo_ta="đối soát sổ cái voucher",
        )
    elif caller_type == "ai_tool":
        raise LoiNghiepVuThuongMai(403, "AI_VOUCHER_RECONCILE_FORBIDDEN", "AI không thực thi đối soát sổ cái voucher.")

    erp = await lay_nguon_erpnext_v2(adapter)
    khang_dinh_khong_giu_pg_tx_qua_http("reconcile_coupon_usage")
    try:
        erp_kq = await erp.reconcile_coupon_usage(policy_prefix=policy_prefix)
    except LoiPhanLoaiERP as exc:
        raise _chuyen_loi_erp_sang_nghiep_vu(exc) from exc

    phat_hien: list[dict[str, Any]] = []
    for d in erp_kq.get("counter_drifts") or []:
        pc = str(d.get("policy_code") or "")
        phat_hien.append(
            {
                "alert_key": f"counter_drift:{pc}",
                "anomaly_type": "counter_drift",
                "scope_classification": _phan_loai_pham_vi_policy(pc, None, historical_prefixes=historical_prefixes),
                "policy_code": pc,
                "sales_order": None,
                "evidence": dict(d),
            }
        )
    for dup in erp_kq.get("duplicate_so_usages") or []:
        so = str(dup.get("sales_order") or "")
        phat_hien.append(
            {
                "alert_key": f"duplicate_so_usage:{so}",
                "anomaly_type": "duplicate_so_usage",
                "scope_classification": _phan_loai_pham_vi_policy(None, so, historical_prefixes=historical_prefixes),
                "policy_code": None,
                "sales_order": so,
                "evidence": dict(dup),
            }
        )
    for orp in erp_kq.get("orphan_cancelled_so_usages") or []:
        pc = str(orp.get("policy_code") or "")
        so = str(orp.get("sales_order") or "")
        u_name = str(orp.get("usage_name") or "")
        phat_hien.append(
            {
                "alert_key": f"orphan_cancelled_so_usage:{u_name or so}",
                "anomaly_type": "orphan_cancelled_so_usage",
                "scope_classification": _phan_loai_pham_vi_policy(pc, so, historical_prefixes=historical_prefixes),
                "policy_code": pc or None,
                "sales_order": so or None,
                "evidence": dict(orp),
            }
        )
    for mc in erp_kq.get("missing_orig_contact") or []:
        pc = str(mc.get("policy_code") or "")
        so = str(mc.get("sales_order") or "")
        u_name = str(mc.get("name") or "")
        phat_hien.append(
            {
                "alert_key": f"missing_orig_contact:{u_name}",
                "anomaly_type": "missing_orig_contact",
                "scope_classification": _phan_loai_pham_vi_policy(pc, so, historical_prefixes=historical_prefixes),
                "policy_code": pc or None,
                "sales_order": so or None,
                "evidence": dict(mc),
            }
        )

    actor_name = _ten_nguoi_thuc_hien(nguoi_thuc_hien, caller_type=caller_type)
    operational_anomalies = [a for a in phat_hien if a["scope_classification"] == "b1_lean_operational"]
    historical_anomalies = [a for a in phat_hien if a["scope_classification"] == "historical_poc_or_test"]

    async with _giao_dich_pg_ngan() as conn:
        for muc in phat_hien:
            ord_match = None
            if muc["sales_order"]:
                ord_match = await conn.fetchval(
                    "SELECT order_id FROM order_erp_revisions WHERE sales_order_name = $1 LIMIT 1",
                    muc["sales_order"],
                )
            await conn.execute(
                """
                INSERT INTO voucher_reconciliation_alerts (
                    alert_key, anomaly_type, scope_classification,
                    policy_code, sales_order, order_id, evidence_json, status
                ) VALUES ($1,$2,$3,$4,$5,$6,$7,'open')
                ON CONFLICT (alert_key) DO UPDATE
                SET evidence_json = EXCLUDED.evidence_json,
                    scope_classification = EXCLUDED.scope_classification,
                    status = CASE
                        WHEN voucher_reconciliation_alerts.status = 'resolved' THEN 'open'
                        ELSE voucher_reconciliation_alerts.status
                    END,
                    last_detected_at = now()
                """,
                muc["alert_key"],
                muc["anomaly_type"],
                muc["scope_classification"],
                muc["policy_code"],
                muc["sales_order"],
                ord_match,
                muc["evidence"],
            )

        if phat_hien:
            await db.log_event(
                "commerce.voucher.reconcile_drift",
                actor=actor_name,
                conn=conn,
                policy_prefix=policy_prefix,
                total_anomalies=len(phat_hien),
                operational_count=len(operational_anomalies),
                historical_count=len(historical_anomalies),
            )
        else:
            await db.log_event(
                "commerce.voucher.reconcile_clean",
                actor=actor_name,
                conn=conn,
                policy_prefix=policy_prefix,
            )

    return {
        "ok": True,
        "policy_prefix": policy_prefix,
        "clean_all": len(phat_hien) == 0,
        "clean_operational": len(operational_anomalies) == 0,
        "auto_clamped": False,
        "operational_anomalies": operational_anomalies,
        "historical_anomalies": historical_anomalies,
        "raw_erp_report": erp_kq,
    }


# ==============================================================================
# VI.10. Phân loại kết quả giao dịch & Kiểm kê kho có Stock Hold đã commit (`V05`, `WP-PE-04`)
# ==============================================================================


def phan_loai_ket_qua_giao_dich_erp(ket_qua_hoac_loi: Any) -> dict[str, Any]:
    """Phân loại tường minh 4 lớp kết quả giao dịch ERPNext (`V05` — không suy diễn từ HTTP code đơn thuần):
    1. `committed_success`: giao dịch thành công đã commit (`ok=True, tx_committed=True, tx_rolled_back=False`).
    2. `business_error_with_committed_side_effect`: lỗi nghiệp vụ NHƯNG có side effect đã commit bền vững
       (đặc biệt `HTTP 409 STOCKTAKE_BELOW_RESERVED_HOLD_APPLIED` / `LoiStockHoldDaCommitERP` -> `tx_committed=True, tx_rolled_back=False`).
    3. `rejected_with_definite_rollback`: từ chối nghiệp vụ xác định có `tx_rolled_back=True, tx_committed=False`.
    4. `unknown_or_pending_reconcile`: timeout / mất phản hồi / `lookup_idempotency == NOT_FOUND` chưa chứng minh rollback.
    """
    if isinstance(ket_qua_hoac_loi, LoiStockHoldDaCommitERP) or (
        isinstance(ket_qua_hoac_loi, LoiPhanLoaiERP) and bool(ket_qua_hoac_loi.tx_committed)
    ):
        du_lieu = dict(ket_qua_hoac_loi.du_lieu or {})
        return {
            "outcome_class": "business_error_with_committed_side_effect",
            "tx_committed": True,
            "tx_rolled_back": False,
            "hold_active": bool(du_lieu.get("hold_active", True)),
            "error_code": ket_qua_hoac_loi.ma_loi,
            "http_status": ket_qua_hoac_loi.http_status,
            "safe_to_restore_pre_command_projection": False,
        }

    if isinstance(ket_qua_hoac_loi, LoiTuChoiNghiepVuERP):
        if ket_qua_hoac_loi.tx_rolled_back is True and not ket_qua_hoac_loi.tx_committed:
            return {
                "outcome_class": "rejected_with_definite_rollback",
                "tx_committed": False,
                "tx_rolled_back": True,
                "hold_active": False,
                "error_code": ket_qua_hoac_loi.ma_loi,
                "http_status": ket_qua_hoac_loi.http_status,
                "safe_to_restore_pre_command_projection": True,
            }
        return {
            "outcome_class": "unknown_or_pending_reconcile",
            "tx_committed": False,
            "tx_rolled_back": False,
            "hold_active": False,
            "error_code": ket_qua_hoac_loi.ma_loi,
            "http_status": ket_qua_hoac_loi.http_status,
            "safe_to_restore_pre_command_projection": False,
        }

    if isinstance(ket_qua_hoac_loi, LoiPhanLoaiERP):
        return {
            "outcome_class": "unknown_or_pending_reconcile",
            "tx_committed": False,
            "tx_rolled_back": False,
            "hold_active": False,
            "error_code": ket_qua_hoac_loi.ma_loi,
            "http_status": ket_qua_hoac_loi.http_status,
            "safe_to_restore_pre_command_projection": False,
        }

    if isinstance(ket_qua_hoac_loi, Mapping):
        # Xử lý kết quả trả về từ `lookup_idempotency` hoặc payload RPC trực tiếp
        if "found" in ket_qua_hoac_loi and "status" in ket_qua_hoac_loi:
            if not (ket_qua_hoac_loi.get("found") and ket_qua_hoac_loi.get("status") == "COMMITTED"):
                return {
                    "outcome_class": "unknown_or_pending_reconcile",
                    "tx_committed": False,
                    "tx_rolled_back": False,
                    "hold_active": False,
                    "error_code": "IDEMPOTENCY_NOT_FOUND",
                    "http_status": 200,
                    "safe_to_restore_pre_command_projection": False,
                }
            inner = thao_tac_don._dict_tu_json(ket_qua_hoac_loi.get("response"))
        else:
            inner = dict(ket_qua_hoac_loi)

        if inner.get("ok") is False and bool(inner.get("tx_committed")):
            return {
                "outcome_class": "business_error_with_committed_side_effect",
                "tx_committed": True,
                "tx_rolled_back": False,
                "hold_active": bool(inner.get("hold_active")),
                "error_code": str(inner.get("error_code") or "COMMITTED_BUSINESS_ERROR"),
                "http_status": 409,
                "safe_to_restore_pre_command_projection": False,
            }
        return {
            "outcome_class": "committed_success",
            "tx_committed": True,
            "tx_rolled_back": False,
            "hold_active": bool(inner.get("hold_active", False)),
            "error_code": None,
            "http_status": 200,
            "safe_to_restore_pre_command_projection": False,
        }

    raise TypeError(f"Không nhận diện được kiểu kết quả ERP: {type(ket_qua_hoac_loi)!r}")


async def ap_dung_loi_nghiep_vu_co_side_effect_da_commit(
    conn: Any,
    *,
    cmd_id: UUID,
    ma_loi: str,
    thong_diep: str,
    response_payload: Mapping[str, Any],
    expected_fencing_token: int | None = None,
) -> dict[str, Any]:
    """Ghi nhận lỗi nghiệp vụ ĐÃ COMMIT side effect trên ERPNext (`tx_committed=True, tx_rolled_back=False`, `V05`).

    TUYỆT ĐỐI KHÔNG khôi phục `order_snapshot_before` theo giả định rollback sai và KHÔNG retry lại mù!
    """
    cmd = await conn.fetchrow("SELECT * FROM commerce_commands WHERE id = $1 FOR UPDATE", cmd_id)
    if cmd is None:
        raise LookupError(f"Không tìm thấy commerce_commands id={cmd_id}")
    if expected_fencing_token is not None and int(cmd["fencing_token"]) != int(expected_fencing_token):
        return {"fenced": True, "current_fencing_token": int(cmd["fencing_token"])}
    if cmd["status"] in ("succeeded", "rejected", "manual_required"):
        return {"fenced": False, "already_terminal": True, "command": dict(cmd)}

    ly_do = f"Lỗi nghiệp vụ có side effect đã commit trên ERPNext ({ma_loi}): {thong_diep[:360]}"
    cmd_sau = await conn.fetchrow(
        """
        UPDATE commerce_commands
        SET status = 'manual_required',
            error_code = $2,
            error_classification = 'stock_hold_committed',
            error_message = $3,
            tx_rolled_back = FALSE,
            response_json = $4,
            manual_reason = $5,
            lease_owner = NULL,
            lease_expires_at = NULL,
            completed_at = now(),
            updated_at = now()
        WHERE id = $1
        RETURNING *
        """,
        cmd_id,
        ma_loi,
        thong_diep[:1000],
        dict(response_payload),
        ly_do[:500],
    )
    await conn.execute(
        """
        UPDATE orders
        SET trang_thai_dong_bo = 'can_xu_ly_thu_cong',
            erp_loi = $2,
            updated_at = now()
        WHERE id = $1
        """,
        cmd["order_id"],
        ly_do[:500],
    )
    return {"fenced": False, "command": dict(cmd_sau)}


async def thuc_thi_kiem_ke_kho_co_kiem_soat(
    *,
    item_code: str,
    counted_qty: float | int,
    idempotency_key: str,
    warehouse: str = "",
    company: str = "",
    valuation_rate: float | int | None = None,
    caller_type: str = "staff",
    nguoi_thuc_hien: Mapping[str, Any] | None = None,
    adapter: Any = None,
) -> dict[str, Any]:
    """Thực thi kiểm kê kho 3 nhánh qua `reconcile_stock_controlled` với phân loại kết quả chuẩn `V05` (`WP-PE-04`).

    - Nhánh A/B (`counted_qty >= reserved_stock`): trả `outcome_class='committed_success'`, `tx_committed=True`.
    - Nhánh C (`counted_qty < reserved_stock` -> ERPNext HTTP `409 STOCKTAKE_BELOW_RESERVED_HOLD_APPLIED`):
      * Bảo toàn `Stock Hold` và `CSKH Stock Discrepancy Event` đã commit trên ERPNext (`tx_committed=True, tx_rolled_back=False`).
      * KHÔNG tự động hủy `Sales Order` và KHÔNG khôi phục/ghi sai projection các đơn đang giữ hàng trên PostgreSQL!
    - Khi timeout / mất phản hồi HTTP: trả `outcome_class='unknown_or_pending_reconcile'` để đối soát lại cùng `idempotency_key`.
    """
    if caller_type == "ai_tool":
        raise LoiNghiepVuThuongMai(
            403,
            "AI_STOCKTAKE_FORBIDDEN",
            "AI tuyệt đối không được thực hiện điều chỉnh kiểm kê kho.",
        )
    if caller_type == "staff":
        _kiem_quyen_nhan_vien(nguoi_thuc_hien, ("kho.sua",), hanh_dong_mo_ta="kiểm kê kho có kiểm soát")

    idem = (idempotency_key or "").strip()
    ma_sp = (item_code or "").strip()
    if not idem or not ma_sp:
        raise LoiNghiepVuThuongMai(422, "MISSING_STOCKTAKE_PARAMS", "Thiếu idempotency_key hoặc item_code khi kiểm kê kho.")

    actor_name = _ten_nguoi_thuc_hien(nguoi_thuc_hien, caller_type=caller_type)
    erp = await lay_nguon_erpnext_v2(adapter)
    payload: dict[str, Any] = {
        "idempotency_key": idem,
        "item_code": ma_sp,
        "counted_qty": float(counted_qty),
        "cskh_actor": actor_name,
    }
    if warehouse.strip():
        payload["warehouse"] = warehouse.strip()
    if company.strip():
        payload["company"] = company.strip()
    if valuation_rate is not None:
        payload["valuation_rate"] = float(valuation_rate)

    khang_dinh_khong_giu_pg_tx_qua_http(f"reconcile_stock_controlled({ma_sp})")
    try:
        resp = await erp.reconcile_stock_controlled(payload)
    except LoiStockHoldDaCommitERP as exc_hold:
        phan_loai = phan_loai_ket_qua_giao_dich_erp(exc_hold)
        du_lieu_hold = dict(exc_hold.du_lieu or {})
        async with _giao_dich_pg_ngan() as conn:
            await db.log_event(
                "commerce.inventory.stock_hold_committed",
                actor=actor_name,
                conn=conn,
                item_code=ma_sp,
                warehouse=str(du_lieu_hold.get("warehouse") or warehouse),
                idempotency_key=idem,
                event_name=du_lieu_hold.get("event_name"),
                counted_qty=du_lieu_hold.get("counted_qty"),
                reserved_stock=du_lieu_hold.get("reserved_stock"),
                tx_committed=True,
                tx_rolled_back=False,
            )
        return {
            "ok": False,
            **phan_loai,
            "idempotency_key": idem,
            "canonical_payload": payload,
            "hold_details": du_lieu_hold,
            "orders_auto_cancelled": False,
        }
    except LoiTuChoiNghiepVuERP as exc_rej:
        raise _chuyen_loi_erp_sang_nghiep_vu(exc_rej) from exc_rej
    except (LoiChuaXacDinhKetQuaERP, LoiKetNoiHoacHeThongERP) as exc_unk:
        phan_loai = phan_loai_ket_qua_giao_dich_erp(exc_unk)
        return {
            "ok": False,
            **phan_loai,
            "idempotency_key": idem,
            "canonical_payload": payload,
            "message": exc_unk.thong_diep,
        }

    phan_loai_ok = phan_loai_ket_qua_giao_dich_erp(resp)
    return {
        "ok": True,
        **phan_loai_ok,
        "idempotency_key": idem,
        "canonical_payload": payload,
        "result": resp,
    }


async def doi_soat_kiem_ke_kho_co_kiem_soat(
    *,
    idempotency_key: str,
    canonical_payload: Mapping[str, Any],
    adapter: Any = None,
) -> dict[str, Any]:
    """Đối soát lệnh kiểm kê kho sau mất kết nối theo đúng 2 bước `lookup_idempotency` -> replay cùng key (`V05`).

    Bảo toàn tuyệt đối `Stock Hold` đã commit kể cả khi phản hồi `HTTP 409` ban đầu bị rớt mạng.
    """
    idem = (idempotency_key or "").strip()
    erp = await lay_nguon_erpnext_v2(adapter)
    khang_dinh_khong_giu_pg_tx_qua_http(f"lookup_idempotency({idem})")
    lookup = await erp.lookup_idempotency(idem)
    if bool(lookup.get("found")) and str(lookup.get("status") or "") == "COMMITTED":
        phan_loai_lk = phan_loai_ket_qua_giao_dich_erp(lookup)
        inner = thao_tac_don._dict_tu_json(lookup.get("response"))
        return {
            "ok": phan_loai_lk["outcome_class"] == "committed_success",
            **phan_loai_lk,
            "recovery_source": "lookup_idempotency",
            "idempotency_key": idem,
            "erp_doc_type": lookup.get("erp_doc_type"),
            "erp_doc_name": lookup.get("erp_doc_name"),
            "response": inner,
        }

    # NOT_FOUND != rollback: replay đúng `idempotency_key` & `canonical_payload`
    khang_dinh_khong_giu_pg_tx_qua_http(f"replay reconcile_stock_controlled({idem})")
    try:
        replay_resp = await erp.reconcile_stock_controlled(canonical_payload)
    except LoiStockHoldDaCommitERP as exc_hold:
        phan_loai_rp = phan_loai_ket_qua_giao_dich_erp(exc_hold)
        return {
            "ok": False,
            **phan_loai_rp,
            "recovery_source": "same_key_replay",
            "idempotency_key": idem,
            "response": dict(exc_hold.du_lieu or {}),
        }
    except LoiTuChoiNghiepVuERP as exc_rej:
        phan_loai_rej = phan_loai_ket_qua_giao_dich_erp(exc_rej)
        return {
            "ok": False,
            **phan_loai_rej,
            "recovery_source": "same_key_replay",
            "idempotency_key": idem,
            "message": exc_rej.thong_diep,
        }

    phan_loai_ok = phan_loai_ket_qua_giao_dich_erp(replay_resp)
    return {
        "ok": True,
        **phan_loai_ok,
        "recovery_source": "same_key_replay",
        "idempotency_key": idem,
        "response": replay_resp,
    }
