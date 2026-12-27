"""
Worker đối soát Durable Command thương mại B1-Lean (`WP-PE-07a`: `DA-04`, `TI-F01`, `D-07`, `PG0-07`).

NGUYÊN TẮC BẤT BIẾN ĐỐI SOÁT
----------------------------
1. CLAIM TRONG PG TX NGẮN, GỌI HTTP NGOÀI PG TX (`D-02`):
   Dùng `SELECT ... FOR UPDATE SKIP LOCKED` kèm tăng đơn điệu `fencing_token = fencing_token + 1`
   và cấp `lease_expires_at` (mặc định `60s` theo `DA-04`), đóng kết nối PostgreSQL ngay trước khi
   gọi ERPNext.
2. KHÔNG BAO GIỜ COI `NOT_FOUND` LÀ BẰNG CHỨNG ROLLBACK (`TI-F01`, `INV-12`, `INV-13`):
   `lookup_idempotency` chỉ hiển thị các khóa đã `COMMITTED`; một giao dịch đang chạy (`IN_PROGRESS`)
   trên MariaDB vẫn trả `NOT_FOUND`. Do đó:
   - Nếu `COMMITTED`: khôi phục projection trực tiếp từ `response` đã lưu, `0` ghi lại chứng từ.
   - Nếu `NOT_FOUND`: giữ nguyên `pending_reconcile` và phát lại ĐÚNG `idempotency_key` + ĐÚNG
     `canonical_payload` cũ (trên MariaDB, `acquire_idempotency_slot` sẽ chờ khóa dòng của giao dịch
     đang chạy rồi trả `REPLAY` thay vì tạo chứng từ thứ hai!).
3. FENCING & CHỐNG LÙI REVISION (`D-07`):
   Mọi bước ghi kết quả sau HTTP đều đối chiếu `fencing_token == token_da_claim`; worker hết lease
   quay về muộn bị chặn hoàn toàn, và projection không bao giờ ghi đè `erp_order_revision` mới hơn.
4. VƯỢT NGƯỠNG TỰ ĐỘNG -> `manual_required`:
   Khi `attempt_count >= max_attempts` mà kết quả vẫn chưa xác định, dừng tự động thử lại, chuyển
   sang `manual_required` (`orders.trang_thai_dong_bo = 'can_xu_ly_thu_cong'`), ghi nhật ký kiểm toán
   và phát chuông thông báo nội bộ cho người có quyền xử lý.
"""
from __future__ import annotations

import asyncio
import random
import time
from collections.abc import Awaitable, Callable, Mapping
from typing import Any
from uuid import UUID

from agent import db
from agent.commerce.service import (
    _giao_dich_pg_ngan,
    ap_dung_ket_qua_lenh_da_xac_thuc,
    ap_dung_loi_nghiep_vu_co_side_effect_da_commit,
    ap_dung_tu_choi_lenh_xac_dinh,
    doi_soat_so_cai_voucher,
    khang_dinh_khong_giu_pg_tx_qua_http,
    lay_nguon_erpnext_v2,
)
from agent.config import settings
from agent.commerce import thao_tac_don
from agent.operations import thong_bao_noi_bo
from agent.erp import nha_may
from agent.erp.loi_v2 import (
    LoiChuaXacDinhKetQuaERP,
    LoiKetNoiHoacHeThongERP,
    LoiPhanLoaiERP,
    LoiStockHoldDaCommitERP,
    LoiTuChoiNghiepVuERP,
)

# DA-04: Mặc định kỹ thuật 60s lease, 15s quét nền, 600s đối soát voucher — đọc động từ `settings` khi chạy.
LEASE_MAC_DINH_GIAY = 60.0
CHU_KY_QUET_GIAY = 15.0
CHU_KY_DOI_SOAT_VOUCHER_LAN = 40


def tre_doi_soat_lan_sau(
    attempt_count: int,
    *,
    base_seconds: float | None = None,
    max_seconds: float | None = None,
    jitter_ratio: float = 0.1,
) -> float:
    """Tính khoảng chờ exponential backoff kèm jitter nhỏ theo `DA-04` (có thể cấu hình qua `settings`)."""
    co_so = float(settings.commerce_reconcile_base_backoff_seconds if base_seconds is None else base_seconds)
    tran = float(settings.commerce_reconcile_max_backoff_seconds if max_seconds is None else max_seconds)
    bac = max(0, int(attempt_count) - 1)
    goc = min(co_so * (2**bac), tran)
    if jitter_ratio <= 0 or goc <= 0:
        return max(0.01, goc)
    dao_dong = goc * float(jitter_ratio) * random.uniform(0.0, 1.0)
    return max(0.01, goc + dao_dong)


async def claim_lenh_can_doi_soat(
    *,
    worker_id: str,
    limit: int = 10,
    lease_seconds: float | None = None,
    only_command_id: UUID | str | None = None,
) -> list[dict[str, Any]]:
    """Claim nguyên tử lô lệnh cần đối soát bằng `FOR UPDATE SKIP LOCKED` + tăng `fencing_token`."""
    wid = (worker_id or "").strip() or "reconcile-worker"
    gioi_han = max(1, min(int(limit), 100))
    thoi_han_lease = max(
        1.0,
        float(settings.commerce_command_lease_seconds if lease_seconds is None else lease_seconds),
    )
    cid_loc = UUID(str(only_command_id)) if only_command_id is not None else None

    async with _giao_dich_pg_ngan() as conn:
        rows = await conn.fetch(
            """
            WITH ung_vien AS (
                SELECT id
                FROM commerce_commands
                WHERE status IN ('dispatched', 'in_flight', 'unknown_timeout', 'pending_reconcile')
                  AND ($4::uuid IS NULL OR id = $4)
                  AND (lease_expires_at IS NULL OR lease_expires_at <= now())
                  AND (next_retry_at IS NULL OR next_retry_at <= now())
                ORDER BY COALESCE(next_retry_at, created_at) ASC, created_at ASC
                FOR UPDATE SKIP LOCKED
                LIMIT $1
            )
            UPDATE commerce_commands cc
            SET status = CASE
                    WHEN cc.status IN ('dispatched', 'unknown_timeout') THEN 'pending_reconcile'
                    ELSE cc.status
                END,
                fencing_token = cc.fencing_token + 1,
                lease_owner = $2,
                leased_at = now(),
                lease_expires_at = now() + make_interval(secs => $3::double precision),
                attempt_count = cc.attempt_count + 1,
                updated_at = now()
            FROM ung_vien u
            WHERE cc.id = u.id
            RETURNING cc.*
            """,
            gioi_han,
            wid,
            thoi_han_lease,
            cid_loc,
        )
        return [dict(r) for r in rows]


async def _goi_lai_rpc_theo_lenh(erp: Any, command_type: str, canonical_payload: Mapping[str, Any]) -> dict[str, Any]:
    """Phát lại đúng RPC nguyên tử với NGUYÊN BẢN `canonical_payload` và `idempotency_key` đã lưu."""
    if command_type == "confirm_order":
        return await erp.confirm_sales_order_atomic(canonical_payload)
    if command_type == "amend_order":
        return await erp.amend_sales_order_atomic(canonical_payload)
    if command_type == "cancel_order":
        return await erp.cancel_sales_order_atomic(canonical_payload)
    if command_type == "deliver_order":
        return await erp.deliver_order_atomic(canonical_payload)
    raise ValueError(f"command_type không hợp lệ khi replay: {command_type!r}")


async def _xu_ly_that_bai_tam_hoac_manual_required(
    *,
    cmd_id: UUID,
    expected_fencing_token: int,
    attempt_count: int,
    max_attempts: int,
    worker_id: str,
    ma_loi: str,
    phan_loai: str,
    thong_diep: str,
    base_backoff_seconds: float,
) -> dict[str, Any]:
    """Chuyển `manual_required` nếu đã chạm trần `max_attempts`, ngược lại hẹn lịch backoff tiếp theo."""
    vuot_tran = int(attempt_count) >= int(max_attempts)
    tre_sau = tre_doi_soat_lan_sau(attempt_count, base_seconds=base_backoff_seconds)
    can_bao_nguoi: tuple[UUID, UUID | None, str] | None = None

    async with _giao_dich_pg_ngan() as conn:
        cmd_lock = await conn.fetchrow("SELECT * FROM commerce_commands WHERE id = $1 FOR UPDATE", cmd_id)
        if cmd_lock is None:
            return {"outcome": "missing", "command_id": str(cmd_id)}
        if int(cmd_lock["fencing_token"]) != int(expected_fencing_token):
            await db.log_event(
                "commerce.reconcile.fenced_stale_worker",
                actor=worker_id,
                ref_id=cmd_lock["order_id"],
                conn=conn,
                command_id=str(cmd_id),
                expected_fencing_token=int(expected_fencing_token),
                current_fencing_token=int(cmd_lock["fencing_token"]),
            )
            return {
                "outcome": "fenced",
                "command_id": str(cmd_id),
                "expected_fencing_token": int(expected_fencing_token),
                "current_fencing_token": int(cmd_lock["fencing_token"]),
            }

        if cmd_lock["status"] in ("succeeded", "rejected", "manual_required"):
            return {"outcome": "already_terminal", "status": cmd_lock["status"], "command_id": str(cmd_id)}

        if vuot_tran:
            ly_do_manual = (
                f"Đã đối soát {attempt_count}/{max_attempts} lần không xác định được kết quả ({ma_loi}: {thong_diep[:240]})."
            )
            cmd_manual = await conn.fetchrow(
                """
                UPDATE commerce_commands
                SET status = 'manual_required',
                    error_code = $2,
                    error_classification = $3,
                    error_message = $4,
                    manual_reason = $5,
                    lease_owner = NULL,
                    lease_expires_at = NULL,
                    updated_at = now()
                WHERE id = $1
                RETURNING *
                """,
                cmd_id,
                ma_loi,
                phan_loai,
                thong_diep[:1000],
                ly_do_manual[:500],
            )
            don_row = await conn.fetchrow(
                """
                UPDATE orders
                SET trang_thai_dong_bo = 'can_xu_ly_thu_cong',
                    erp_loi = $2,
                    updated_at = now()
                WHERE id = $1
                RETURNING id, ma_don, conversation_id
                """,
                cmd_lock["order_id"],
                ly_do_manual[:500],
            )
            await db.log_event(
                "commerce.reconcile.manual_required",
                actor=worker_id,
                ref_id=cmd_lock["order_id"],
                conn=conn,
                command_id=str(cmd_id),
                command_type=cmd_lock["command_type"],
                ma_don=str(cmd_lock["cskh_order_id"]),
                attempt_count=int(attempt_count),
                ma_loi=ma_loi,
            )
            if don_row is not None:
                can_bao_nguoi = (don_row["id"], don_row.get("conversation_id"), str(don_row["ma_don"]))
            ket_qua = {
                "outcome": "manual_required",
                "command_id": str(cmd_id),
                "status": str(cmd_manual["status"]),
                "attempt_count": int(cmd_manual["attempt_count"]),
            }
        else:
            cmd_retry = await conn.fetchrow(
                """
                UPDATE commerce_commands
                SET status = 'pending_reconcile',
                    error_code = $2,
                    error_classification = $3,
                    error_message = $4,
                    next_retry_at = now() + make_interval(secs => $5::double precision),
                    lease_owner = NULL,
                    lease_expires_at = NULL,
                    updated_at = now()
                WHERE id = $1
                RETURNING *
                """,
                cmd_id,
                ma_loi,
                phan_loai,
                thong_diep[:1000],
                tre_sau,
            )
            await conn.execute(
                """
                UPDATE orders
                SET trang_thai_dong_bo = 'cho_doi_soat',
                    erp_loi = $2,
                    updated_at = now()
                WHERE id = $1
                """,
                cmd_lock["order_id"],
                thong_diep[:500],
            )
            ket_qua = {
                "outcome": "retry_scheduled",
                "command_id": str(cmd_id),
                "status": str(cmd_retry["status"]),
                "attempt_count": int(cmd_retry["attempt_count"]),
                "retry_after_seconds": tre_sau,
            }

    if can_bao_nguoi is not None:
        await thong_bao_noi_bo.bao_can_duyet_don(
            can_bao_nguoi[0],
            conversation_id=can_bao_nguoi[1],
            ma_don=can_bao_nguoi[2],
        )
    return ket_qua


async def thuc_thi_doi_soat_lenh_da_claim(
    claimed_cmd: Mapping[str, Any],
    *,
    worker_id: str,
    adapter: Any = None,
    base_backoff_seconds: float = 2.0,
    _sau_khi_lookup: Callable[[dict[str, Any]], Awaitable[None]] | None = None,
) -> dict[str, Any]:
    """Thực thi đối soát cho 1 lệnh ĐÃ ĐƯỢC CLAIM (ngoài mọi PG TX khi gọi HTTP)."""
    cmd_id = UUID(str(claimed_cmd["id"]))
    fencing_token = int(claimed_cmd["fencing_token"])
    idem_key = str(claimed_cmd["idempotency_key"])
    command_type = str(claimed_cmd["command_type"])
    canonical_payload = thao_tac_don._dict_tu_json(claimed_cmd["canonical_payload"])
    attempt_count = int(claimed_cmd["attempt_count"])
    max_attempts = int(claimed_cmd["max_attempts"])

    erp = await lay_nguon_erpnext_v2(adapter)
    khang_dinh_khong_giu_pg_tx_qua_http(f"lookup_idempotency({idem_key})")

    # Bước 1: Tra cứu `lookup_idempotency` trên ERPNext
    try:
        lookup = await erp.lookup_idempotency(idem_key)
    except LoiPhanLoaiERP as exc:
        return await _xu_ly_that_bai_tam_hoac_manual_required(
            cmd_id=cmd_id,
            expected_fencing_token=fencing_token,
            attempt_count=attempt_count,
            max_attempts=max_attempts,
            worker_id=worker_id,
            ma_loi=exc.ma_loi,
            phan_loai=exc.phan_loai.value,
            thong_diep=exc.thong_diep,
            base_backoff_seconds=base_backoff_seconds,
        )

    if _sau_khi_lookup is not None:
        await _sau_khi_lookup(dict(lookup))

    lookup_status = str(lookup.get("status") or "NOT_FOUND")

    # Ghi nhận dấu vết tra cứu (kiểm tra fencing_token trước khi sang bước kế tiếp)
    async with _giao_dich_pg_ngan() as conn_lk:
        cur_fencing = await conn_lk.fetchval(
            """
            UPDATE commerce_commands
            SET last_lookup_status = $2,
                last_lookup_at = now(),
                updated_at = now()
            WHERE id = $1 AND fencing_token = $3
            RETURNING fencing_token
            """,
            cmd_id,
            lookup_status,
            fencing_token,
        )
        if cur_fencing is None:
            real_fencing = await conn_lk.fetchval("SELECT fencing_token FROM commerce_commands WHERE id = $1", cmd_id)
            await db.log_event(
                "commerce.reconcile.fenced_stale_worker",
                actor=worker_id,
                ref_id=claimed_cmd["order_id"],
                conn=conn_lk,
                command_id=str(cmd_id),
                expected_fencing_token=fencing_token,
                current_fencing_token=int(real_fencing or 0),
            )
            return {
                "outcome": "fenced",
                "command_id": str(cmd_id),
                "expected_fencing_token": fencing_token,
                "current_fencing_token": int(real_fencing or 0),
            }

    # Nhánh A: ERPNext xác nhận ĐÃ COMMIT (`COMMITTED`) -> khôi phục trực tiếp, 0 gọi lại RPC ghi!
    if bool(lookup.get("found")) and lookup_status == "COMMITTED":
        erp_resp = thao_tac_don._dict_tu_json(lookup.get("response"))
        # V05: Nếu bản ghi COMMITTED là lỗi nghiệp vụ có side effect đã commit (`ok=False, tx_committed=True`),
        # bảo toàn nguyên trạng side effect, KHÔNG coi là thành công thường và KHÔNG khôi phục projection rollback!
        if erp_resp.get("ok") is False and bool(erp_resp.get("tx_committed")):
            ma_loi_se = str(erp_resp.get("error_code") or "COMMITTED_SIDE_EFFECT_ERROR")
            td_se = str(erp_resp.get("message") or ma_loi_se)
            async with _giao_dich_pg_ngan() as conn_se:
                kq_se = await ap_dung_loi_nghiep_vu_co_side_effect_da_commit(
                    conn_se,
                    cmd_id=cmd_id,
                    ma_loi=ma_loi_se,
                    thong_diep=td_se,
                    response_payload=erp_resp,
                    expected_fencing_token=fencing_token,
                )
                if kq_se.get("fenced"):
                    return {"outcome": "fenced", "command_id": str(cmd_id), **kq_se}
                await db.log_event(
                    "commerce.command.committed_side_effect",
                    actor=worker_id,
                    ref_id=claimed_cmd["order_id"],
                    conn=conn_se,
                    command_id=str(cmd_id),
                    command_type=command_type,
                    ma_don=str(claimed_cmd["cskh_order_id"]),
                    ma_loi=ma_loi_se,
                    recovery_source="lookup_idempotency",
                )
            return {
                "outcome": "committed_side_effect",
                "command_id": str(cmd_id),
                "status": "manual_required",
                "tx_committed": True,
                "tx_rolled_back": False,
                "error_code": ma_loi_se,
            }

        try:
            async with _giao_dich_pg_ngan() as conn2:
                kq_ap = await ap_dung_ket_qua_lenh_da_xac_thuc(
                    conn2,
                    cmd_id=cmd_id,
                    erp_resp=erp_resp,
                    expected_fencing_token=fencing_token,
                )
                if kq_ap.get("fenced"):
                    await db.log_event(
                        "commerce.reconcile.fenced_stale_worker",
                        actor=worker_id,
                        ref_id=claimed_cmd["order_id"],
                        conn=conn2,
                        command_id=str(cmd_id),
                        expected_fencing_token=fencing_token,
                        current_fencing_token=kq_ap.get("current_fencing_token"),
                    )
                    return {"outcome": "fenced", "command_id": str(cmd_id), **kq_ap}
                await db.log_event(
                    "commerce.reconcile.recovered",
                    actor=worker_id,
                    ref_id=claimed_cmd["order_id"],
                    conn=conn2,
                    command_id=str(cmd_id),
                    command_type=command_type,
                    ma_don=str(claimed_cmd["cskh_order_id"]),
                    recovery_source="lookup_idempotency",
                    erp_doc_name=kq_ap["command"].get("erp_doc_name"),
                )
        except Exception as exc_tx2:  # noqa: BLE001 — V03: lỗi tạo messages/outbox_jobs giữ nguyên khả năng phục hồi!
            return await _xu_ly_that_bai_tam_hoac_manual_required(
                cmd_id=cmd_id,
                expected_fencing_token=fencing_token,
                attempt_count=attempt_count,
                max_attempts=max_attempts,
                worker_id=worker_id,
                ma_loi="POST_COMMIT_PROJECTION_OR_OUTBOX_FAILED",
                phan_loai="post_commit_pg_tx2_error",
                thong_diep=f"{type(exc_tx2).__name__}: {exc_tx2}",
                base_backoff_seconds=base_backoff_seconds,
            )
        return {
            "outcome": "recovered_from_lookup",
            "command_id": str(cmd_id),
            "status": "succeeded",
            "erp_doc_name": kq_ap["command"].get("erp_doc_name"),
            "order_id": str(claimed_cmd["order_id"]),
        }

    # Nhánh B: `NOT_FOUND` -> tuyệt đối KHÔNG coi là rollback (`TI-F01` / `INV-12`),
    # phát lại ĐÚNG `idempotency_key` + `canonical_payload` đã lưu!
    khang_dinh_khong_giu_pg_tx_qua_http(f"replay {command_type}({idem_key})")
    try:
        erp_replay_resp = await _goi_lai_rpc_theo_lenh(erp, command_type, canonical_payload)
    except LoiStockHoldDaCommitERP as exc_se:
        async with _giao_dich_pg_ngan() as conn_se:
            kq_se = await ap_dung_loi_nghiep_vu_co_side_effect_da_commit(
                conn_se,
                cmd_id=cmd_id,
                ma_loi=exc_se.ma_loi,
                thong_diep=exc_se.thong_diep,
                response_payload=exc_se.du_lieu,
                expected_fencing_token=fencing_token,
            )
            if kq_se.get("fenced"):
                return {"outcome": "fenced", "command_id": str(cmd_id), **kq_se}
            await db.log_event(
                "commerce.command.committed_side_effect",
                actor=worker_id,
                ref_id=claimed_cmd["order_id"],
                conn=conn_se,
                command_id=str(cmd_id),
                command_type=command_type,
                ma_don=str(claimed_cmd["cskh_order_id"]),
                ma_loi=exc_se.ma_loi,
                recovery_source="same_key_replay",
            )
        return {
            "outcome": "committed_side_effect",
            "command_id": str(cmd_id),
            "status": "manual_required",
            "tx_committed": True,
            "tx_rolled_back": False,
            "error_code": exc_se.ma_loi,
        }
    except LoiTuChoiNghiepVuERP as exc:
        if exc.tx_rolled_back is not True or exc.tx_committed:
            return await _xu_ly_that_bai_tam_hoac_manual_required(
                cmd_id=cmd_id,
                expected_fencing_token=fencing_token,
                attempt_count=attempt_count,
                max_attempts=max_attempts,
                worker_id=worker_id,
                ma_loi=exc.ma_loi,
                phan_loai=exc.phan_loai.value,
                thong_diep=exc.thong_diep,
                base_backoff_seconds=base_backoff_seconds,
            )
        async with _giao_dich_pg_ngan() as conn2:
            kq_rej = await ap_dung_tu_choi_lenh_xac_dinh(
                conn2,
                cmd_id=cmd_id,
                exc=exc,
                expected_fencing_token=fencing_token,
            )
            if kq_rej.get("fenced"):
                await db.log_event(
                    "commerce.reconcile.fenced_stale_worker",
                    actor=worker_id,
                    ref_id=claimed_cmd["order_id"],
                    conn=conn2,
                    command_id=str(cmd_id),
                    expected_fencing_token=fencing_token,
                    current_fencing_token=kq_rej.get("current_fencing_token"),
                )
                return {"outcome": "fenced", "command_id": str(cmd_id), **kq_rej}
            await db.log_event(
                "commerce.reconcile.manual_required" if kq_rej.get("manual_required") else "commerce.command.rejected",
                actor=worker_id,
                ref_id=claimed_cmd["order_id"],
                conn=conn2,
                command_id=str(cmd_id),
                command_type=command_type,
                ma_don=str(claimed_cmd["cskh_order_id"]),
                ma_loi=exc.ma_loi,
            )
        return {
            "outcome": "manual_required" if kq_rej.get("manual_required") else "rejected_definite",
            "command_id": str(cmd_id),
            "status": "manual_required" if kq_rej.get("manual_required") else "rejected",
            "manual_required": bool(kq_rej.get("manual_required")),
            "error_code": exc.ma_loi,
        }
    except (LoiChuaXacDinhKetQuaERP, LoiKetNoiHoacHeThongERP, LoiPhanLoaiERP) as exc:
        return await _xu_ly_that_bai_tam_hoac_manual_required(
            cmd_id=cmd_id,
            expected_fencing_token=fencing_token,
            attempt_count=attempt_count,
            max_attempts=max_attempts,
            worker_id=worker_id,
            ma_loi=exc.ma_loi,
            phan_loai=exc.phan_loai.value,
            thong_diep=exc.thong_diep,
            base_backoff_seconds=base_backoff_seconds,
        )

    try:
        async with _giao_dich_pg_ngan() as conn2:
            kq_ap = await ap_dung_ket_qua_lenh_da_xac_thuc(
                conn2,
                cmd_id=cmd_id,
                erp_resp=erp_replay_resp,
                expected_fencing_token=fencing_token,
            )
            if kq_ap.get("fenced"):
                await db.log_event(
                    "commerce.reconcile.fenced_stale_worker",
                    actor=worker_id,
                    ref_id=claimed_cmd["order_id"],
                    conn=conn2,
                    command_id=str(cmd_id),
                    expected_fencing_token=fencing_token,
                    current_fencing_token=kq_ap.get("current_fencing_token"),
                )
                return {"outcome": "fenced", "command_id": str(cmd_id), **kq_ap}
            await db.log_event(
                "commerce.reconcile.recovered",
                actor=worker_id,
                ref_id=claimed_cmd["order_id"],
                conn=conn2,
                command_id=str(cmd_id),
                command_type=command_type,
                ma_don=str(claimed_cmd["cskh_order_id"]),
                recovery_source="same_key_replay",
                erp_doc_name=kq_ap["command"].get("erp_doc_name"),
            )
    except Exception as exc_tx2:  # noqa: BLE001
        return await _xu_ly_that_bai_tam_hoac_manual_required(
            cmd_id=cmd_id,
            expected_fencing_token=fencing_token,
            attempt_count=attempt_count,
            max_attempts=max_attempts,
            worker_id=worker_id,
            ma_loi="POST_COMMIT_PROJECTION_OR_OUTBOX_FAILED",
            phan_loai="post_commit_pg_tx2_error",
            thong_diep=f"{type(exc_tx2).__name__}: {exc_tx2}",
            base_backoff_seconds=base_backoff_seconds,
        )
    return {
        "outcome": "recovered_from_replay",
        "command_id": str(cmd_id),
        "status": "succeeded",
        "erp_doc_name": kq_ap["command"].get("erp_doc_name"),
        "order_id": str(claimed_cmd["order_id"]),
    }


async def chay_mot_luot_doi_soat(
    *,
    worker_id: str = "reconcile-worker",
    limit: int = 10,
    lease_seconds: float = LEASE_MAC_DINH_GIAY,
    base_backoff_seconds: float = 2.0,
    only_command_id: UUID | str | None = None,
    adapter: Any = None,
) -> dict[str, Any]:
    """Claim và xử lý tối đa `limit` lệnh thương mại đang chờ đối soát trong một lượt."""
    ds_claimed = await claim_lenh_can_doi_soat(
        worker_id=worker_id,
        limit=limit,
        lease_seconds=lease_seconds,
        only_command_id=only_command_id,
    )
    ket_qua: list[dict[str, Any]] = []
    thong_ke: dict[str, Any] = {
        "claimed": len(ds_claimed),
        "succeeded": 0,
        "rejected": 0,
        "retry_scheduled": 0,
        "manual_required": 0,
        "fenced": 0,
        "results": ket_qua,
    }

    for cmd in ds_claimed:
        kq = await thuc_thi_doi_soat_lenh_da_claim(
            cmd,
            worker_id=worker_id,
            adapter=adapter,
            base_backoff_seconds=base_backoff_seconds,
        )
        ket_qua.append(kq)
        oc = kq.get("outcome")
        if oc in ("recovered_from_lookup", "recovered_from_replay"):
            thong_ke["succeeded"] += 1
        elif oc == "rejected_definite":
            thong_ke["rejected"] += 1
        elif oc == "retry_scheduled":
            thong_ke["retry_scheduled"] += 1
        elif oc == "manual_required":
            thong_ke["manual_required"] += 1
        elif oc == "fenced":
            thong_ke["fenced"] += 1

    return thong_ke


async def vong_doi_soat_thuong_mai_loop(*, worker_id: str = "commerce-reconcile") -> None:
    """Vòng lặp nền đối soát Durable Command thương mại & đối soát định kỳ sổ cái voucher (`PG0-07`, `DA-04`).

    Tách độc lập hai khối `try/except` để lỗi tạm thời ở hàng đợi lệnh không làm lỡ lịch đối soát voucher.
    """
    lan_doi_soat_voucher_cuoi: float | None = None
    while True:
        try:
            await nha_may.dong_bo_neu_can()
            dang_bat_erpnext = (settings.erp_loai or "tep").strip().lower() == "erpnext"
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001
            dang_bat_erpnext = False
            await db.log_event(
                "commerce.reconcile.loop_error",
                actor=worker_id,
                stage="sync_config",
                error=f"{type(exc).__name__}: {exc}"[:300],
            )

        if dang_bat_erpnext:
            try:
                await chay_mot_luot_doi_soat(worker_id=worker_id)
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 — vòng nền không được chết im lặng
                await db.log_event(
                    "commerce.reconcile.loop_error",
                    actor=worker_id,
                    stage="command_reconcile",
                    error=f"{type(exc).__name__}: {exc}"[:300],
                )

            khoang_voucher = max(30.0, float(settings.commerce_voucher_reconcile_interval_seconds))
            bay_gio = time.monotonic()
            if lan_doi_soat_voucher_cuoi is None or (bay_gio - lan_doi_soat_voucher_cuoi) >= khoang_voucher:
                try:
                    await doi_soat_so_cai_voucher(
                        caller_type="system",
                        nguoi_thuc_hien={"worker_id": worker_id},
                    )
                    lan_doi_soat_voucher_cuoi = bay_gio
                except asyncio.CancelledError:
                    raise
                except Exception as exc:  # noqa: BLE001
                    await db.log_event(
                        "commerce.reconcile.loop_error",
                        actor=worker_id,
                        stage="voucher_reconcile",
                        error=f"{type(exc).__name__}: {exc}"[:300],
                    )

        await asyncio.sleep(max(1.0, float(settings.commerce_reconcile_poll_seconds)))
