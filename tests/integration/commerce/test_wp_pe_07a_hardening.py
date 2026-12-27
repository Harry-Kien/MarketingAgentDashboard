"""
Bộ kiểm thử xác minh gia cố mục tiêu (Targeted Acceptance Hardening) cho WP-PE-07a:
- V01: Kiểm chứng tất định nội dung xác nhận khách hàng (8 trường hợp + fail-closed cho AI).
- V02: Tính an toàn của `bao_dam_khach_v2` (2 tiến trình đua tạo, mất HTTP response sau khi tạo,
       mô hình `1:N` Customer 360 không unique constraint, không tự gộp theo SĐT).
- V03: Tính nguyên tử và phục hồi của thông báo `DH-29` (tiêm lỗi ngay tại bước tạo `messages`/`outbox_jobs`
       trong PG TX 2 sau khi ERPNext đã commit; không mất thông báo, không trùng khi retry, không báo sớm).
- V04: Cô lập các endpoint/hàm/worker legacy khỏi đơn `b1_lean`, bảo toàn hoạt động cho đơn `legacy`.
- V05: Phân loại kết quả giao dịch (`409 Stock Hold` đã commit so với `4xx` rollback xác định và timeout,
       cả thực thi trực tiếp lẫn đối soát `lookup_idempotency` / replay cùng key).
- V07: Xác minh giới hạn an toàn kiến trúc (lịch chạy job đối soát voucher, khóa gửi `dh29:%` trước `WP-CM-01a`,
       cấu hình `DA-03`/`DA-04`, không trùng số migration và nguyên vẹn checksum `0079` (trước tích hợp BA-AI là `0074`)).

Môi trường bắt buộc: CSDL tạm `kt_wppe07a_*` trên PostgreSQL `:5433` + ERPNext sandbox `:8081` (`poc.kiemthu.local`).
"""
from __future__ import annotations

import asyncio
from collections import Counter
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import time
from typing import Any
from uuid import UUID, uuid4

from fastapi import HTTPException
import pytest

# Tệp nằm ở tests/integration/commerce/ nên gốc repo cách ba tầng. Helper
# dùng chung nhập qua tên gói đầy đủ, không đưa thư mục test vào sys.path.
ROOT = Path(__file__).resolve().parents[3]
POC_DIR = ROOT / "docs" / "requirements-audit" / "erpnext-poc"
for p in (ROOT, POC_DIR, POC_DIR / "tests_poc"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

os.environ.setdefault("GCP_PROJECT_ID", "test")

from tests.conftest import nguoi_thu  # noqa: E402
from poc_client import COMPANY, ErpPocClient, container_python  # noqa: E402
from poc_safety import EXPECTED_URL  # noqa: E402
from tests.integration.commerce.test_commerce_durable_command_va_quote import (  # noqa: E402
    WH_MAIN,
    _FaultInjectionHttpProxy,
    _chay,
    _dung_boi_canh_hoi_thoai,
    _phien_kiem_thu,
    _soi_erp_don,
    _tao_sku_kiemthu,
    _tao_va_xac_nhan_quote,
    _them_tin_khach,
    moi_truong_module,
)

from agent import db, runtime  # noqa: E402
from agent.ai_agent import tools, uy_quyen  # noqa: E402
from agent.api.commerce import don_kho as api_don_kho, thanh_toan as api_thanh_toan  # noqa: E402
from agent.commerce import kho, thao_tac_don  # noqa: E402
# Gói `agent.commerce` không còn là barrel (cấu trúc v21): mỗi tên nhập từ
# đúng module định nghĩa nó.
from agent.commerce.nen_giao_dich import (  # noqa: E402
    LoiNghiepVuThuongMai,
    so_giao_dich_pg_dang_mo_trong_task,
)
from agent.commerce.reconcile_worker import (  # noqa: E402
    chay_mot_luot_doi_soat,
    tre_doi_soat_lan_sau,
    vong_doi_soat_thuong_mai_loop,
)
from agent.commerce.service import (  # noqa: E402
    ap_dung_tu_choi_lenh_xac_dinh,
    doi_soat_kiem_ke_kho_co_kiem_soat,
    duyet_va_xac_nhan_don,
    gan_bang_chung_xac_nhan_khach,
    phan_loai_ket_qua_giao_dich_erp,
    tao_bao_gia_song,
    tao_order_request_cho_duyet,
    thuc_thi_kiem_ke_kho_co_kiem_soat,
)
from agent.commerce.nen_giao_dich import _giao_dich_pg_ngan  # noqa: E402
from agent.config import settings  # noqa: E402
from agent.erp import dong_bo_van_don  # noqa: E402
from agent.erp.loi_v2 import LoiStockHoldDaCommitERP, LoiTuChoiNghiepVuERP, PhanLoaiLoiERP  # noqa: E402
from agent.omnichannel.outbox.outbox import PostgresOutboxRepository  # noqa: E402
from agent.omnichannel.outbox.outbound_service import (  # noqa: E402
    OutboundService,
    PostgresOutboundRepository,
    PostgresOutboundTransaction,
)
from agent.shipping import service as shipping_service  # noqa: E402

HARDEN_TAG = f"WPH07A-{int(time.time()) % 100000}-{uuid4().hex[:4].upper()}"

__all__ = ["moi_truong_module"]


def _soi_customers_theo_contact(cskh_contact_id: str) -> list[dict[str, Any]]:
    """Đọc danh sách `Customer` thật trên MariaDB của `poc.kiemthu.local` theo `custom_cskh_contact_id`."""
    return container_python(
        r"""
import json, os, sys, frappe
cid = json.loads(sys.stdin.read())["cid"]
os.chdir("/home/frappe/frappe-bench/sites")
frappe.init(site="poc.kiemthu.local"); frappe.connect()
try:
    rows = frappe.db.sql(
        "SELECT name, customer_name, custom_cskh_contact_id, mobile_no, disabled, creation "
        "FROM `tabCustomer` WHERE custom_cskh_contact_id = %s ORDER BY creation ASC, name ASC",
        (cid,),
        as_dict=True,
    )
    print(json.dumps(rows, default=str))
finally:
    frappe.destroy()
""",
        {"cid": cskh_contact_id},
    )


def _soi_stock_hold_erp(item_code: str, warehouse: str = WH_MAIN) -> dict[str, Any]:
    """Đọc trạng thái `tabCSKH Stock Hold` và số sự kiện `CSKH Stock Discrepancy Event` trên MariaDB."""
    return container_python(
        r"""
import json, os, sys, frappe
inp = json.loads(sys.stdin.read())
ic, wh = inp["item_code"], inp["warehouse"]
os.chdir("/home/frappe/frappe-bench/sites")
frappe.init(site="poc.kiemthu.local"); frappe.connect()
try:
    holds = frappe.db.sql(
        "SELECT item_code, warehouse, status, latest_event_name, counted_qty, reserved_at_detection "
        "FROM `tabCSKH Stock Hold` WHERE item_code = %s AND warehouse = %s",
        (ic, wh),
        as_dict=True,
    )
    events = frappe.db.sql(
        "SELECT name, item_code, warehouse, counted_qty, reserved_stock, idempotency_key "
        "FROM `tabCSKH Stock Discrepancy Event` WHERE item_code = %s AND warehouse = %s ORDER BY creation ASC",
        (ic, wh),
        as_dict=True,
    )
    print(json.dumps({"holds": holds, "events": events}, default=str))
finally:
    frappe.destroy()
""",
        {"item_code": item_code, "warehouse": warehouse},
    )


# ==============================================================================
# 1. V01 — Kiểm chứng nội dung xác nhận khách hàng (8 ca + fail-closed cho AI)
# ==============================================================================


def test_v01_tam_truong_hop_noi_dung_xac_nhan_khach_va_fail_closed_ai(moi_truong_module):
    """V01: Bác bỏ từ chối, câu hỏi, đổi SL/voucher, tin lạc đề, báo giá superseded, phản hồi mơ hồ,
    tin hợp lệ metadata nhưng không đồng ý do AI chọn, và tin mới của khách phát sinh sau xác nhận."""

    async def _chay_test() -> None:
        async with _phien_kiem_thu(moi_truong_module) as (pool, adapter):
            async with pool.acquire() as conn:
                ctx = await _dung_boi_canh_hoi_thoai(conn)

                # Ca 6 trước tiên: Báo giá cũ bị thay thế (`superseded`) -> 409 QUOTE_SUPERSEDED
                bg_superseded = await tao_bao_gia_song(
                    items=[{"item_code": moi_truong_module["sku_a"], "qty": 1}],
                    conversation_id=ctx["conv_a"],
                    caller_type="staff",
                    nguoi_thuc_hien=ctx["nv_a"],
                    adapter=adapter,
                )
                bg_hien_hanh = await tao_bao_gia_song(
                    items=[{"item_code": moi_truong_module["sku_a"], "qty": 2}],
                    voucher_code=moi_truong_module["vc_std"],
                    conversation_id=ctx["conv_a"],
                    caller_type="staff",
                    nguoi_thuc_hien=ctx["nv_a"],
                    adapter=adapter,
                )
                msg_dong_y_cu = await _them_tin_khach(conn, ctx["conv_a"], "Dạ chốt đơn theo báo giá giúp chị nhé")
                with pytest.raises(LoiNghiepVuThuongMai) as exc_sup:
                    await gan_bang_chung_xac_nhan_khach(
                        quote_token=bg_superseded["quote_token"],
                        confirmation_message_id=msg_dong_y_cu,
                        conversation_id=ctx["conv_a"],
                        caller_type="staff",
                        nguoi_thuc_hien=ctx["nv_a"],
                    )
                assert exc_sup.value.ma_http == 409
                assert exc_sup.value.ma_loi == "QUOTE_SUPERSEDED"

                qt = bg_hien_hanh["quote_token"]

                # Ca 2: Khách từ chối -> 422 CONFIRMATION_MESSAGE_IS_REJECTION
                msg_tu_choi = await _them_tin_khach(
                    conn, ctx["conv_a"], "Thôi chị không lấy nữa đâu em, hủy báo giá giúp chị nhé"
                )
                with pytest.raises(LoiNghiepVuThuongMai) as exc_rej:
                    await gan_bang_chung_xac_nhan_khach(
                        quote_token=qt,
                        confirmation_message_id=msg_tu_choi,
                        conversation_id=ctx["conv_a"],
                        caller_type="staff",
                        nguoi_thuc_hien=ctx["nv_a"],
                    )
                assert exc_rej.value.ma_http == 422
                assert exc_rej.value.ma_loi == "CONFIRMATION_MESSAGE_IS_REJECTION"

                # Ca 3: Khách hỏi thêm thông tin -> 422 CONFIRMATION_MESSAGE_IS_QUESTION
                for cau_hoi in (
                    "Cho chị hỏi hạn sử dụng của lọ này đến tháng mấy vậy shop?",
                    "Chốt đơn này thì mấy ngày giao tới Quận 1 vậy shop",
                ):
                    msg_hoi = await _them_tin_khach(conn, ctx["conv_a"], cau_hoi)
                    with pytest.raises(LoiNghiepVuThuongMai) as exc_q:
                        await gan_bang_chung_xac_nhan_khach(
                            quote_token=qt,
                            confirmation_message_id=msg_hoi,
                            conversation_id=ctx["conv_a"],
                            caller_type="staff",
                            nguoi_thuc_hien=ctx["nv_a"],
                        )
                    assert exc_q.value.ma_http == 422
                    assert exc_q.value.ma_loi == "CONFIRMATION_MESSAGE_IS_QUESTION"

                # Ca 4: Khách muốn thay đổi số lượng hoặc voucher -> 409 CONFIRMATION_MESSAGE_REQUESTS_CHANGE
                for cau_doi in (
                    "Đổi giúp chị thành 3 chai nhé",
                    "Chốt đơn 5 chai luôn cho chị nhé",  # Báo giá đang là qty=2 -> lệch số lượng!
                    "Áp thêm mã voucher KM999 rồi chốt cho chị",
                    "Chốt đơn với voucher KHACMA123 nhé",
                ):
                    msg_doi = await _them_tin_khach(conn, ctx["conv_a"], cau_doi)
                    with pytest.raises(LoiNghiepVuThuongMai) as exc_chg:
                        await gan_bang_chung_xac_nhan_khach(
                            quote_token=qt,
                            confirmation_message_id=msg_doi,
                            conversation_id=ctx["conv_a"],
                            caller_type="staff",
                            nguoi_thuc_hien=ctx["nv_a"],
                        )
                    assert exc_chg.value.ma_http == 409
                    assert exc_chg.value.ma_loi == "CONFIRMATION_MESSAGE_REQUESTS_CHANGE"
                    assert exc_chg.value.chi_tiet.get("requires_new_quote") is True

                # Ca 5: Tin nhắn không liên quan -> 422 CONFIRMATION_MESSAGE_NOT_AFFIRMATIVE
                msg_lac_de = await _them_tin_khach(conn, ctx["conv_a"], "Hôm nay Sài Gòn mưa lớn quá em ơi")
                with pytest.raises(LoiNghiepVuThuongMai) as exc_unrel:
                    await gan_bang_chung_xac_nhan_khach(
                        quote_token=qt,
                        confirmation_message_id=msg_lac_de,
                        conversation_id=ctx["conv_a"],
                        caller_type="staff",
                        nguoi_thuc_hien=ctx["nv_a"],
                    )
                assert exc_unrel.value.ma_http == 422
                assert exc_unrel.value.ma_loi == "CONFIRMATION_MESSAGE_NOT_AFFIRMATIVE"

                # Ca 7: Nội dung xác nhận mơ hồ -> 409 CONFIRMATION_INTENT_AMBIGUOUS (yêu cầu xác nhận lại / chuyển người)
                for cau_mo_ho in (
                    "Ok",
                    "Dạ vâng",
                    "Ừ",
                    "Ok chốt nhé nhưng để chị hỏi lại chồng xem đã",
                ):
                    msg_amb = await _them_tin_khach(conn, ctx["conv_a"], cau_mo_ho)
                    with pytest.raises(LoiNghiepVuThuongMai) as exc_amb:
                        await gan_bang_chung_xac_nhan_khach(
                            quote_token=qt,
                            confirmation_message_id=msg_amb,
                            conversation_id=ctx["conv_a"],
                            caller_type="ai_tool",
                        )
                    assert exc_amb.value.ma_http == 409
                    assert exc_amb.value.ma_loi == "CONFIRMATION_INTENT_AMBIGUOUS"
                    assert exc_amb.value.chi_tiet.get("requires_reconfirmation") is True
                    assert exc_amb.value.chi_tiet.get("can_chuyen_nhan_vien") is True

                # Ca 8a: AI tự chọn `message_id` hợp lệ về metadata (đúng khách, đúng hội thoại, sau báo giá, chưa dùng)
                # nhưng nội dung không đồng ý -> bị chặn hoàn toàn!
                msg_ai_chon_sai = await _them_tin_khach(
                    conn, ctx["conv_a"], "Cảm ơn em đã gửi thông tin sản phẩm cho chị xem trước nha"
                )
                with pytest.raises(LoiNghiepVuThuongMai) as exc_ai_bad:
                    await gan_bang_chung_xac_nhan_khach(
                        quote_token=qt,
                        confirmation_message_id=msg_ai_chon_sai,
                        conversation_id=ctx["conv_a"],
                        caller_type="ai_tool",
                    )
                assert exc_ai_bad.value.ma_http == 422
                assert exc_ai_bad.value.ma_loi == "CONFIRMATION_MESSAGE_NOT_AFFIRMATIVE"
                assert exc_ai_bad.value.chi_tiet.get("can_chuyen_nhan_vien") is True

                st_van_quoted = await conn.fetchval("SELECT status FROM quote_snapshots WHERE quote_token = $1", qt)
                assert st_van_quoted == "quoted"

                # Ca 1: Khách đồng ý rõ ràng (khớp đúng số lượng = 2 chai) -> PASS (`status='confirmed'`)
                msg_chuan = await _them_tin_khach(
                    conn, ctx["conv_a"], "Dạ chị xác nhận đặt 2 chai theo báo giá này nhé!"
                )
                kq_ok = await gan_bang_chung_xac_nhan_khach(
                    quote_token=qt,
                    confirmation_message_id=msg_chuan,
                    conversation_id=ctx["conv_a"],
                    caller_type="ai_tool",
                )
                assert kq_ok["status"] == "confirmed"
                assert kq_ok["confirmation_source"] == "customer_message"

                # Ca 8b (Fail-closed trước WP-CM-10): Sau tin xác nhận hợp lệ, khách gửi thêm tin mới đổi ý ->
                # AI không được tự chốt đơn dựa trên tin xác nhận cũ!
                await runtime.luu({"enabled": True, "mode": "auto"}, boi="qt")
                await uy_quyen.luu_chinh_sach("tao_don", "tu_dong", nguong_vnd=1_000_000, boi="qt")
                try:
                    await _them_tin_khach(
                        conn, ctx["conv_a"], "À khoan em ơi cho chị đổi lại số lượng xíu", offset_seconds=2.0
                    )
                    with pytest.raises(LoiNghiepVuThuongMai) as exc_drift:
                        await duyet_va_xac_nhan_don(
                            quote_token=qt,
                            khach_ten="Chị Mai",
                            khach_sdt="0901234567",
                            khach_dia_chi=ctx["dia_chi_chuan"],
                            conversation_id=ctx["conv_a"],
                            caller_type="ai_tool",
                            adapter=adapter,
                        )
                    assert exc_drift.value.ma_http == 409
                    assert exc_drift.value.ma_loi == "SUBSEQUENT_CUSTOMER_MESSAGE_REQUIRES_REVIEW"
                    assert exc_drift.value.chi_tiet.get("can_chuyen_nhan_vien") is True
                finally:
                    await uy_quyen.luu_chinh_sach("tao_don", "co_phe_duyet", nguong_vnd=1_000_000, boi="qt")
                    await runtime.luu({"enabled": True, "mode": "assist"}, boi="qt")

    _chay(_chay_test())


# ==============================================================================
# 2. V02 — Tính an toàn của `bao_dam_khach_v2`
# ==============================================================================


def test_v02_an_toan_bao_dam_khach_v2_dua_2_tien_trinh_mat_response_1_n_c360_va_khong_gop_sdt(moi_truong_module):
    """V02: 2 tiến trình OS đua tạo Customer -> đúng 1 bản ghi; mất HTTP response sau khi tạo -> tự phục hồi
    không tạo bản thứ 2; hỗ trợ 1:N Customer 360 hợp lệ; không tự gộp khách theo SĐT."""
    api: ErpPocClient = moi_truong_module["api"]

    async def _chay_test() -> None:
        async with _phien_kiem_thu(moi_truong_module) as (pool, adapter):
            async with pool.acquire() as conn:
                # --- Phần 1: Hai tiến trình OS thật đua gọi `bao_dam_khach_v2` cho cùng 1 `contact_id` ---
                cid_race = await conn.fetchval(
                    "INSERT INTO contacts (display_name, phone, profile) VALUES ($1, $2, '{}'::jsonb) RETURNING id",
                    f"Khách Đua {HARDEN_TAG}",
                    "0903111222",
                )

            worker_code = """
import asyncio, json, os, sys
sys.path.insert(0, sys.argv[1])
sys.path.insert(0, sys.argv[2])
sys.path.insert(0, sys.argv[3])
os.environ.setdefault("GCP_PROJECT_ID", "test")
import asyncpg
from agent import db
from agent.config import settings
from tests.integration.commerce.test_commerce_durable_command_va_quote import _codec_pg, _dung_adapter

async def main():
    db_url, cid, ten = sys.argv[4], sys.argv[5], sys.argv[6]
    settings.database_url = db_url
    pool = await asyncpg.create_pool(db_url, min_size=1, max_size=2, init=_codec_pg)
    db._pool = pool
    try:
        async with _dung_adapter() as adp:
            cus = await adp.bao_dam_khach_v2(cskh_contact_id=cid, ten=ten, sdt="0903111222")
            print(json.dumps({"customer": cus}))
    finally:
        db._pool = None
        await pool.close()

asyncio.run(main())
"""
            env_sub = dict(os.environ)
            p1 = subprocess.Popen(
                [
                    sys.executable,
                    "-c",
                    worker_code,
                    str(ROOT),
                    str(POC_DIR),
                    str(POC_DIR / "tests_poc"),
                    moi_truong_module["db_url"],
                    str(cid_race),
                    "Chị Lan A",
                ],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                env=env_sub,
            )
            p2 = subprocess.Popen(
                [
                    sys.executable,
                    "-c",
                    worker_code,
                    str(ROOT),
                    str(POC_DIR),
                    str(POC_DIR / "tests_poc"),
                    moi_truong_module["db_url"],
                    str(cid_race),
                    "Nguyễn Thị Lan B",
                ],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                env=env_sub,
            )
            out1, err1 = p1.communicate(timeout=25)
            out2, err2 = p2.communicate(timeout=25)
            assert p1.returncode == 0, f"Tiến trình 1 lỗi: {err1}"
            assert p2.returncode == 0, f"Tiến trình 2 lỗi: {err2}"
            c1 = json.loads(out1.strip().splitlines()[-1])["customer"]
            c2 = json.loads(out2.strip().splitlines()[-1])["customer"]
            assert c1 == c2
            ds_erp_race = _soi_customers_theo_contact(str(cid_race))
            assert len(ds_erp_race) == 1, f"Tạo trùng Customer khi đua 2 tiến trình: {ds_erp_race}"

            # --- Phần 2: Customer ĐÃ được tạo trên ERPNext nhưng HTTP response của POST bị mất ---
            async with pool.acquire() as conn:
                cid_drop = await conn.fetchval(
                    "INSERT INTO contacts (display_name, phone, profile) VALUES ($1, $2, '{}'::jsonb) RETURNING id",
                    f"Khách Rớt Mạng {HARDEN_TAG}",
                    "0903333444",
                )

            class _DropOnlyPostCustomerProxy(_FaultInjectionHttpProxy):
                async def _handle_client(self, client_r: asyncio.StreamReader, client_w: asyncio.StreamWriter) -> None:
                    head, body, path = await self._doc_http_message(client_r)
                    method = head.split(b" ", 1)[0].decode("latin-1", errors="replace").upper()
                    dong_headers = head[:-4].split(b"\r\n")
                    dong_moi = [dong_headers[0]]
                    for h in dong_headers[1:]:
                        low = h.lower()
                        if low.startswith(b"connection:"):
                            continue
                        if low.startswith(b"host:"):
                            dong_moi.append(f"Host: {self.upstream_host}:{self.upstream_port}".encode("latin-1"))
                        else:
                            dong_moi.append(h)
                    dong_moi.append(b"Connection: close")
                    raw_forward = b"\r\n".join(dong_moi) + b"\r\n\r\n" + body
                    up_r, up_w = await asyncio.open_connection(self.upstream_host, self.upstream_port)
                    try:
                        up_w.write(raw_forward)
                        await up_w.drain()
                        up_bytes = await up_r.read()
                    finally:
                        up_w.close()
                        await up_w.wait_closed()
                    if method == "POST" and "/api/resource/Customer" in path:
                        # ERPNext đã commit Customer xong — cắt đứt phản hồi HTTP!
                        client_w.close()
                        await client_w.wait_closed()
                        return
                    client_w.write(up_bytes)
                    await client_w.drain()
                    client_w.close()
                    await client_w.wait_closed()

            async with _DropOnlyPostCustomerProxy() as proxy_post_drop:
                async with _phien_kiem_thu(moi_truong_module, adapter_goc=proxy_post_drop.base_url) as (_, drop_adp):
                    assert so_giao_dich_pg_dang_mo_trong_task() == 0
                    cus_recovered = await drop_adp.bao_dam_khach_v2(
                        cskh_contact_id=str(cid_drop),
                        ten="Anh Hùng Drop",
                        sdt="0903333444",
                    )
                    assert cus_recovered
            ds_erp_drop = _soi_customers_theo_contact(str(cid_drop))
            assert len(ds_erp_drop) == 1
            assert ds_erp_drop[0]["name"] == cus_recovered

            # --- Phần 3: Contact có nhiều liên kết ERPNext hợp lệ (`1:N` Customer 360, 0 unique constraint) ---
            async with pool.acquire() as conn:
                cid_1n = await conn.fetchval(
                    "INSERT INTO contacts (display_name, phone, profile) VALUES ($1, $2, '{}'::jsonb) RETURNING id",
                    f"Khách C360 1N {HARDEN_TAG}",
                    "0903555666",
                )
            cus_primary = await adapter.bao_dam_khach_v2(
                cskh_contact_id=str(cid_1n),
                ten="Chị Hà Chính",
                sdt="0903555666",
            )
            st_c2, raw_c2, _ = api.create_doc(
                "Customer",
                {
                    "customer_name": f"Chị Hà Phụ C360 ({HARDEN_TAG})",
                    "customer_type": "Individual",
                    "customer_group": await adapter._nhom_la_v2("Customer Group", ""),
                    "territory": await adapter._nhom_la_v2("Territory", ""),
                    "custom_cskh_contact_id": str(cid_1n),
                },
            )
            assert st_c2 in (200, 201), f"Không được đặt unique constraint chặn 1:N Customer 360: {raw_c2}"
            cus_secondary = str(raw_c2["name"])

            ds_1n = _soi_customers_theo_contact(str(cid_1n))
            assert len(ds_1n) == 2

            # Gọi mặc định phải trả tất định đúng bản ghi chính; truyền override cùng contact hợp lệ được chấp nhận
            assert await adapter.bao_dam_khach_v2(cskh_contact_id=str(cid_1n), ten="Chị Hà") == cus_primary
            assert (
                await adapter.bao_dam_khach_v2(
                    cskh_contact_id=str(cid_1n),
                    ten="Chị Hà",
                    customer_override=cus_secondary,
                )
                == cus_secondary
            )
            # Truyền override thuộc contact khác phải bị chặn 409 CUSTOMER_CONTACT_MISMATCH
            with pytest.raises(LoiTuChoiNghiepVuERP) as exc_mm:
                await adapter.bao_dam_khach_v2(
                    cskh_contact_id=str(cid_1n),
                    ten="Chị Hà",
                    customer_override=c1,
                )
            assert exc_mm.value.http_status == 409
            assert exc_mm.value.ma_loi == "CUSTOMER_CONTACT_MISMATCH"

            # --- Phần 4: Không tự gộp khách hàng chỉ dựa trên số điện thoại ---
            sdt_trung = "0907778889"
            async with pool.acquire() as conn:
                cid_sdt_1 = await conn.fetchval(
                    "INSERT INTO contacts (display_name, phone, profile) VALUES ('Khách SĐT 1', $1, '{}'::jsonb) RETURNING id",
                    sdt_trung,
                )
                cid_sdt_2 = await conn.fetchval(
                    "INSERT INTO contacts (display_name, phone, profile) VALUES ('Khách SĐT 2', $1, '{}'::jsonb) RETURNING id",
                    sdt_trung,
                )
            cus_sdt_1 = await adapter.bao_dam_khach_v2(cskh_contact_id=str(cid_sdt_1), ten="Khách Một", sdt=sdt_trung)
            cus_sdt_2 = await adapter.bao_dam_khach_v2(cskh_contact_id=str(cid_sdt_2), ten="Khách Hai", sdt=sdt_trung)
            assert cus_sdt_1 != cus_sdt_2

    _chay(_chay_test())


# ==============================================================================
# 3. V03 — Tính nguyên tử & phục hồi của `DH-29` khi lỗi tạo `messages`/`outbox_jobs`
# ==============================================================================


def test_v03_tiem_loi_outbox_trong_pg_tx2_sau_erp_commit_phuc_hoi_nguyen_tu_khong_mat_khong_trung(
    moi_truong_module, monkeypatch
):
    """V03: Tiêm lỗi ngay tại `enqueue_outbox_job` sau khi ERPNext đã commit `Sales Order` thật:
    - PG TX 2 cuộn lại toàn bộ (không đánh dấu `succeeded` thiếu thông báo, không báo hoàn tất sớm).
    - `commerce_commands` chuyển sang `pending_reconcile` bền vững.
    - Khi lỗi hết, `chay_mot_luot_doi_soat` phục hồi cả projection lẫn đúng `1` `outbox_jobs` qua `lookup_idempotency`
      (`0` chứng từ ERP trùng, `0` mất thông báo, `0` thông báo trùng khi retry)."""

    async def _chay_test() -> None:
        async with _phien_kiem_thu(moi_truong_module) as (pool, adapter):
            async with pool.acquire() as conn:
                ctx = await _dung_boi_canh_hoi_thoai(conn)
                bg = await _tao_va_xac_nhan_quote(
                    conn,
                    adapter,
                    conv_id=ctx["conv_a"],
                    nv=ctx["nv_a"],
                    items=[{"item_code": moi_truong_module["sku_a"], "qty": 1}],
                )

            goc_insert_job = PostgresOutboundTransaction.insert_job
            so_lan_no = {"con_lai": 2, "da_goi": 0}

            async def _insert_job_bi_tiem_loi(
                self,
                account_id: UUID,
                conversation_id: UUID,
                message_id: UUID,
                kind: str,
                payload: Any,
                idempotency_key: str,
            ):
                so_lan_no["da_goi"] += 1
                if str(idempotency_key or "").startswith("dh29:") and so_lan_no["con_lai"] > 0:
                    so_lan_no["con_lai"] -= 1
                    raise RuntimeError("INJECTED_OUTBOX_INSERT_FAILURE_V03")
                return await goc_insert_job(
                    self, account_id, conversation_id, message_id, kind, payload, idempotency_key
                )

            monkeypatch.setattr(PostgresOutboundTransaction, "insert_job", _insert_job_bi_tiem_loi)

            # Lần 1 (inline): ERPNext ĐÃ COMMIT Sales Order thật, nhưng bước tạo `outbox_jobs` trong PG TX 2 nổ!
            kq_inline = await duyet_va_xac_nhan_don(
                quote_token=bg["quote_token"],
                khach_ten="Chị Mai",
                khach_sdt="0901234567",
                khach_dia_chi=ctx["dia_chi_chuan"],
                idempotency_key=f"v03-confirm-{uuid4().hex[:8]}",
                caller_type="staff",
                nguoi_thuc_hien=ctx["nv_a"],
                adapter=adapter,
            )
            # Không được báo thành công khi PG TX 2 chưa chốt!
            assert kq_inline["command_status"] in ("pending_reconcile", "unknown_timeout")
            assert kq_inline["_hop_dong_giao_dich"]["trang_thai_ket_qua"] == "chua_ro_ket_qua"
            assert kq_inline["_hop_dong_giao_dich"]["cho_phep_bao_hoan_tat"] is False

            oid = UUID(kq_inline["order_id"])
            cmd_id = UUID(kq_inline["command_id"])
            ma_don = kq_inline["ma_don"]

            # Kiểm chứng ERPNext thực sự ĐÃ commit 1 Sales Order, trong khi PG TX 2 đã rollback sạch (cả đơn lẫn messages/outbox)
            erp_state_1 = _soi_erp_don(ma_don)
            assert len(erp_state_1["active_sales_orders"]) == 1

            async with pool.acquire() as conn:
                cmd_db_1 = await conn.fetchrow("SELECT * FROM commerce_commands WHERE id = $1", cmd_id)
                don_db_1 = await conn.fetchrow("SELECT * FROM orders WHERE id = $1", oid)
                so_job_1 = await conn.fetchval(
                    "SELECT COUNT(*) FROM outbox_jobs WHERE idempotency_key LIKE $1",
                    f"dh29:{oid}:%",
                )
                so_msg_1 = await conn.fetchval(
                    "SELECT COUNT(*) FROM messages WHERE conversation_id = $1 AND role = 'system'",
                    ctx["conv_a"],
                )
            assert cmd_db_1["status"] == "pending_reconcile"
            assert cmd_db_1["error_code"] == "POST_COMMIT_PROJECTION_OR_OUTBOX_FAILED"
            assert cmd_db_1["lease_expires_at"] is None
            assert don_db_1["trang_thai_thuong_mai"] != "da_xac_nhan"
            assert don_db_1["trang_thai_dong_bo"] == "cho_doi_soat"
            assert int(so_job_1) == 0 and int(so_msg_1) == 0

            # Lần 2 (reconcile worker nhịp 1): vẫn còn 1 lượt lỗi tiêm tại `enqueue_outbox_job` -> giữ `pending_reconcile`
            kq_rec_1 = await chay_mot_luot_doi_soat(
                worker_id="w-v03-1",
                only_command_id=cmd_id,
                base_backoff_seconds=0.01,
                adapter=adapter,
            )
            assert kq_rec_1["retry_scheduled"] == 1
            await asyncio.sleep(0.03)

            # Lần 3 (reconcile worker nhịp 2): hết lỗi -> khôi phục nguyên tử cả projection lẫn đúng 1 `outbox_jobs`!
            kq_rec_2 = await chay_mot_luot_doi_soat(
                worker_id="w-v03-2",
                only_command_id=cmd_id,
                base_backoff_seconds=0.01,
                adapter=adapter,
            )
            assert kq_rec_2["succeeded"] == 1
            assert kq_rec_2["results"][0]["outcome"] == "recovered_from_lookup"

            # Lần 4 (chạy lặp worker & replay cùng idempotency_key): 0 thông báo trùng, 0 Sales Order trùng!
            kq_rec_3 = await chay_mot_luot_doi_soat(
                worker_id="w-v03-3",
                only_command_id=cmd_id,
                adapter=adapter,
            )
            assert kq_rec_3["claimed"] == 0

            erp_state_2 = _soi_erp_don(ma_don)
            assert len(erp_state_2["active_sales_orders"]) == 1

            async with pool.acquire() as conn:
                cmd_db_2 = await conn.fetchrow("SELECT * FROM commerce_commands WHERE id = $1", cmd_id)
                don_db_2 = await conn.fetchrow("SELECT * FROM orders WHERE id = $1", oid)
                jobs_2 = await conn.fetch(
                    "SELECT id, status, idempotency_key FROM outbox_jobs WHERE idempotency_key LIKE $1",
                    f"dh29:{oid}:%",
                )
                msgs_2 = await conn.fetch(
                    "SELECT id, delivery_status FROM messages WHERE conversation_id = $1 AND role = 'system'",
                    ctx["conv_a"],
                )
            assert cmd_db_2["status"] == "succeeded"
            assert cmd_db_2["notification_outbox_job_id"] is not None
            assert cmd_db_2["response_json"]["_dh29_notification"]["status"] == "queued"
            assert don_db_2["trang_thai_thuong_mai"] == "da_xac_nhan"
            assert don_db_2["trang_thai_dong_bo"] == "da_dong_bo"
            assert len(jobs_2) == 1
            assert len(msgs_2) == 1
            assert jobs_2[0]["status"] == "pending"  # Không gửi tin thật ra ngoài!

    _chay(_chay_test())


# ==============================================================================
# 4. V04 — Cô lập API & Worker Legacy khỏi dữ liệu B1-Lean, bảo toàn đơn Legacy
# ==============================================================================


def test_v04_co_lap_duong_ghi_legacy_khoi_don_b1_lean_va_giu_nguyen_don_legacy(moi_truong_module, monkeypatch):
    """V04: Các endpoint/hàm/worker legacy bị chặn `409` khi chạm đơn `b1_lean` (`0` ghi `ton_kho` PG,
    `0` bỏ qua Durable Command); VietQR tính đúng `payable_total_vnd`; đơn `legacy` vẫn vận hành bình thường."""

    async def _chay_test() -> None:
        async with _phien_kiem_thu(moi_truong_module) as (pool, adapter):
            sku = moi_truong_module["sku_a"]
            async with pool.acquire() as conn:
                ctx = await _dung_boi_canh_hoi_thoai(conn)
                await conn.execute(
                    "INSERT INTO ton_kho (ma, so_luong) VALUES ($1, 25) "
                    "ON CONFLICT (ma) DO UPDATE SET so_luong = 25",
                    sku,
                )

                # 1. Tạo 1 Order Request `b1_lean` (`cho_duyet`) và 1 Commercial Order `b1_lean` (`da_chot`)
                bg_req = await _tao_va_xac_nhan_quote(
                    conn,
                    adapter,
                    conv_id=ctx["conv_a"],
                    nv=ctx["nv_a"],
                    items=[{"item_code": sku, "qty": 1}],
                )
                req_b1 = await tao_order_request_cho_duyet(
                    quote_token=bg_req["quote_token"],
                    khach_ten="Chị Mai",
                    khach_sdt="0901234567",
                    khach_dia_chi=ctx["dia_chi_chuan"],
                    conversation_id=ctx["conv_a"],
                    caller_type="staff",
                    nguoi_thuc_hien=ctx["nv_a"],
                )
                oid_req_b1 = UUID(req_b1["order_id"])

                bg_conf = await tao_bao_gia_song(
                    items=[{"item_code": sku, "qty": 2}],
                    shipping_fee_vnd=30_000,
                    shipping_discount_vnd=10_000,
                    conversation_id=ctx["conv_a"],
                    caller_type="staff",
                    nguoi_thuc_hien=ctx["nv_a"],
                    adapter=adapter,
                )
                msg_conf = await _them_tin_khach(conn, ctx["conv_a"], f"Chốt báo giá {bg_conf['quote_token']}")
                await gan_bang_chung_xac_nhan_khach(
                    quote_token=bg_conf["quote_token"],
                    confirmation_message_id=msg_conf,
                    conversation_id=ctx["conv_a"],
                    caller_type="staff",
                    nguoi_thuc_hien=ctx["nv_a"],
                )
                conf_b1 = await duyet_va_xac_nhan_don(
                    quote_token=bg_conf["quote_token"],
                    khach_ten="Chị Mai",
                    khach_sdt="0901234567",
                    khach_dia_chi=ctx["dia_chi_chuan"],
                    caller_type="staff",
                    nguoi_thuc_hien=ctx["nv_a"],
                    adapter=adapter,
                )
                oid_conf_b1 = UUID(conf_b1["order_id"])
                ma_don_conf_b1 = conf_b1["ma_don"]

            # 2. Chặn mọi đường ghi legacy trên đơn `b1_lean`
            with pytest.raises(HTTPException) as exc_app:
                await api_don_kho.approve_order(str(oid_req_b1), nguoi=ctx["nv_a"])
            assert exc_app.value.status_code == 409
            assert exc_app.value.detail["ma_loi"] == "B1_LEAN_LEGACY_ENDPOINT_BLOCKED"

            with pytest.raises(HTTPException) as exc_can_api:
                await api_don_kho.cancel_order(str(oid_conf_b1), _quyen=ctx["nv_a"])
            assert exc_can_api.value.status_code == 409

            with pytest.raises(thao_tac_don.LoiThaoTacDon) as exc_can_core:
                await thao_tac_don.huy_don(oid_conf_b1, actor="nva")
            assert exc_can_core.value.ma == 409
            assert exc_can_core.value.ma_loi == "B1_LEAN_LEGACY_CANCEL_BLOCKED"

            bc_ai = await tools.bang_chung_huy_don(oid_conf_b1, "khách xin hủy")
            assert bc_ai["huy_duoc"] is False

            with pytest.raises(HTTPException) as exc_pay_leg:
                await api_don_kho.da_thu_tien(
                    str(oid_conf_b1),
                    api_don_kho.DaThuTienIn(so_tien=100_000, ghi_chu="ck"),
                    nguoi=ctx["nv_a"],
                )
            assert exc_pay_leg.value.status_code == 409

            with pytest.raises(HTTPException) as exc_vd_api:
                await api_don_kho.tao_van_don(str(oid_conf_b1), body=None, nguoi=ctx["nv_a"])
            assert exc_vd_api.value.status_code == 409

            kq_ship_core = await shipping_service.tao_van_don_cho_don(ma_don_conf_b1, "mock")
            assert kq_ship_core.ok is False
            assert (kq_ship_core.thong_tin_them or {}).get("ma_loi") == "B1_LEAN_LEGACY_SHIPPING_BLOCKED"

            # Webhook vận chuyển legacy & đồng bộ vận đơn ERP legacy cũng không được sửa đơn / trả kho B1-Lean
            async with pool.acquire() as conn:
                await conn.execute(
                    "UPDATE orders SET ma_van_don = 'VD-B1-TEST', don_vi_van_chuyen = 'ghn', "
                    "van_don_da_lay_hang = FALSE, erp_van_chuyen_trang_thai = 'pending' WHERE id = $1",
                    oid_conf_b1,
                )
            monkeypatch.setattr(settings, "shipping_webhook_secret", "test-sec-v04")
            kq_wh = await shipping_service.xu_ly_webhook_van_chuyen(
                "ghn",
                {
                    "OrderCode": "VD-B1-TEST",
                    "ClientOrderCode": ma_don_conf_b1,
                    "Status": "cancel",
                },
                {},
                query_token="test-sec-v04",
            )
            assert kq_wh.get("ok") is True
            assert kq_wh.get("trang_thai_van_chuyen") == "da_huy_van_don"
            assert kq_wh.get("can_nguoi_xem") is True
            assert await dong_bo_van_don.cho_thu_lai(ma_don_conf_b1) is False
            assert await dong_bo_van_don._nhan_viec(ma_don_conf_b1) is None

            tt_hoan = await kho.thong_tin_nhap_hoan(sku, ma_don_conf_b1)
            assert tt_hoan["du_dieu_kien"] is False
            with pytest.raises(kho.LoiNhapHangHoan) as exc_hoan:
                await kho.nhap_hang_hoan(sku, 1, ma_don_conf_b1, "thử hoàn legacy")
            assert exc_hoan.value.ma == 409

            # Kiểm tra `ton_kho` và `kho_bien_dong` trên PostgreSQL KHÔNG HỀ BỊ CHẠM cho đơn B1-Lean!
            async with pool.acquire() as conn:
                ton_pg = await conn.fetchval("SELECT so_luong FROM ton_kho WHERE ma = $1", sku)
                bd_b1 = await conn.fetchval(
                    "SELECT COUNT(*) FROM kho_bien_dong WHERE ma_don IN ($1, $2)",
                    req_b1["ma_don"],
                    ma_don_conf_b1,
                )
                don_b1_check = await conn.fetchrow("SELECT * FROM orders WHERE id = $1", oid_conf_b1)
            assert int(ton_pg) == 25
            assert int(bd_b1) == 0
            assert don_b1_check["trang_thai"] == "da_chot"
            assert don_b1_check["trang_thai_thuong_mai"] == "da_xac_nhan"

            # Kiểm tra VietQR trên đơn B1-Lean: tính từ `payable_total_vnd` (= 300k + 30k - 10k = 320.000đ)
            don_qr = await api_thanh_toan._don(oid_conf_b1, ctx["nv_a"])
            _, so_tien_qr = api_thanh_toan._payload(
                don_qr, {"bin": "970436", "so_tk": "0123456789", "ten": "BLANICA"}
            )
            assert so_tien_qr == 320_000

            # 3. Đơn `legacy` vẫn vận hành bình thường trước khi cutover `WP-B-01`
            async with pool.acquire() as conn:
                ma_leg = f"DH-LEG-{uuid4().hex[:6].upper()}"
                oid_leg = await conn.fetchval(
                    """
                    INSERT INTO orders (
                        ma_don, conversation_id, channel, khach_ten, khach_sdt, khach_dia_chi,
                        items, tong_tien, trang_thai, che_do_giao_dich
                    ) VALUES ($1, $2, 'zalo_oa', 'Khách Legacy', '0909111222', $3, $4, 150000, 'da_chot', 'legacy')
                    RETURNING id
                    """,
                    ma_leg,
                    ctx["conv_a"],
                    ctx["dia_chi_chuan"],
                    [{"ma": sku, "ten": "SP", "don_gia": 150_000, "so_luong": 2, "thanh_tien": 300_000}],
                )
                ok_giu, _ = await kho.giu_hang([{"ma": sku, "so_luong": 2}], ma_leg, conn=conn)
                assert ok_giu is True

            kq_thu_leg = await api_don_kho.da_thu_tien(
                str(oid_leg),
                api_don_kho.DaThuTienIn(so_tien=50_000, ghi_chu="cọc legacy"),
                nguoi=ctx["nv_a"],
            )
            assert kq_thu_leg["ok"] is True and kq_thu_leg["so_tien_da_thu"] == 50_000

            kq_huy_leg = await api_don_kho.cancel_order(str(oid_leg), _quyen=ctx["nv_a"])
            assert kq_huy_leg["ok"] is True and kq_huy_leg["da_tra_kho"] == 1  # 1 dòng SKU (hoàn đủ 2 đơn vị về kho)
            async with pool.acquire() as conn:
                assert int(await conn.fetchval("SELECT so_luong FROM ton_kho WHERE ma = $1", sku)) == 25

    _chay(_chay_test())


# ==============================================================================
# 5. V05 — Phân loại kết quả giao dịch & `409 Stock Hold` đã commit
# ==============================================================================


def test_v05_phan_loai_409_stock_hold_da_commit_truc_tiep_va_doi_soat_khong_gia_dinh_rollback(moi_truong_module):
    """V05: Phân biệt chính xác trên ERPNext thật:
    1. `409 STOCKTAKE_BELOW_RESERVED_HOLD_APPLIED` (`tx_committed=True, tx_rolled_back=False`) trực tiếp & sau đứt mạng.
    2. `409 SKU_ON_STOCK_DISCREPANCY_HOLD` (`tx_committed=False, tx_rolled_back=True`) -> rollback xác định.
    3. Bảo toàn `Stock Hold` và giữ nguyên projection đơn đã xác nhận (`0` khôi phục sai theo mã HTTP 409)."""
    api: ErpPocClient = moi_truong_module["api"]
    sku_hold_1 = _tao_sku_kiemthu(api, f"{HARDEN_TAG}-SH1", price_vnd=110_000, initial_qty=5)
    sku_hold_2 = _tao_sku_kiemthu(api, f"{HARDEN_TAG}-SH2", price_vnd=110_000, initial_qty=5)

    async def _chay_test() -> None:
        async with _phien_kiem_thu(moi_truong_module) as (pool, adapter):
            async with pool.acquire() as conn:
                ctx = await _dung_boi_canh_hoi_thoai(conn)
                nv_kho = nguoi_thu(
                    "don.doc",
                    "don.tao",
                    "don.sua",
                    "don.duyet",
                    "kho.doc",
                    "kho.sua",
                    id=ctx["nv_a"]["id"],
                    ten=ctx["nv_a"]["ten_dang_nhap"],
                )
                bg1 = await _tao_va_xac_nhan_quote(
                    conn,
                    adapter,
                    conv_id=ctx["conv_a"],
                    nv=nv_kho,
                    items=[{"item_code": sku_hold_1, "qty": 3}],
                )
                bg2 = await _tao_va_xac_nhan_quote(
                    conn,
                    adapter,
                    conv_id=ctx["conv_a"],
                    nv=nv_kho,
                    items=[{"item_code": sku_hold_2, "qty": 3}],
                )

            don1 = await duyet_va_xac_nhan_don(
                quote_token=bg1["quote_token"],
                khach_ten="Chị Mai",
                khach_sdt="0901234567",
                khach_dia_chi=ctx["dia_chi_chuan"],
                caller_type="staff",
                nguoi_thuc_hien=nv_kho,
                adapter=adapter,
            )
            don2 = await duyet_va_xac_nhan_don(
                quote_token=bg2["quote_token"],
                khach_ten="Chị Mai",
                khach_sdt="0901234567",
                khach_dia_chi=ctx["dia_chi_chuan"],
                caller_type="staff",
                nguoi_thuc_hien=nv_kho,
                adapter=adapter,
            )

            # 1. Thực thi trực tiếp kiểm kê `counted_qty = 1 < reserved_stock = 3` -> HTTP 409 nhưng ĐÃ COMMIT Stock Hold!
            kq_st1 = await thuc_thi_kiem_ke_kho_co_kiem_soat(
                item_code=sku_hold_1,
                counted_qty=1,
                idempotency_key=f"v05-st1-{uuid4().hex[:8]}",
                caller_type="staff",
                nguoi_thuc_hien=nv_kho,
                adapter=adapter,
            )
            assert kq_st1["ok"] is False
            assert kq_st1["http_status"] == 409
            assert kq_st1["outcome_class"] == "business_error_with_committed_side_effect"
            assert kq_st1["tx_committed"] is True
            assert kq_st1["tx_rolled_back"] is False
            assert kq_st1["hold_active"] is True
            assert kq_st1["safe_to_restore_pre_command_projection"] is False
            assert kq_st1["orders_auto_cancelled"] is False

            hold_erp_1 = _soi_stock_hold_erp(sku_hold_1)
            assert len(hold_erp_1["holds"]) == 1 and hold_erp_1["holds"][0]["status"] == "ACTIVE"
            assert len(hold_erp_1["events"]) == 1

            # Đơn hàng đang giữ SRE tuyệt đối KHÔNG bị hủy hay rollback projection sai!
            async with pool.acquire() as conn:
                d1_row = await conn.fetchrow("SELECT * FROM orders WHERE id = $1", UUID(don1["order_id"]))
            assert d1_row["trang_thai_thuong_mai"] == "da_xac_nhan"
            assert d1_row["trang_thai_giu_hang"] == "da_giu_du"

            # 2. Cùng mã HTTP 409 nhưng là lỗi từ chối có rollback xác định (`SKU_ON_STOCK_DISCREPANCY_HOLD` / `STALE_ORDER_REVISION`):
            loi_409_rollback = LoiTuChoiNghiepVuERP(
                "SKU đang bị khóa kiểm kê",
                phan_loai=PhanLoaiLoiERP.REVISION_HOAC_TRANG_THAI_XUNG_DOT,
                ma_loi="SKU_ON_STOCK_DISCREPANCY_HOLD",
                http_status=409,
                tx_committed=False,
                tx_rolled_back=True,
            )
            pl_rb = phan_loai_ket_qua_giao_dich_erp(loi_409_rollback)
            assert pl_rb["outcome_class"] == "rejected_with_definite_rollback"
            assert pl_rb["tx_committed"] is False and pl_rb["tx_rolled_back"] is True
            assert pl_rb["safe_to_restore_pre_command_projection"] is True

            # Kiểm chứng thực tế trên ERPNext: lỗi validate trước TX qua `_fail(..., do_rollback=False)`
            # (vd `NEGATIVE_COUNTED_QTY`) KHÔNG bị phân loại nhầm thành `LoiStockHoldDaCommitERP`!
            with pytest.raises(LoiTuChoiNghiepVuERP) as exc_pre_tx:
                await adapter.reconcile_stock_controlled(
                    {
                        "idempotency_key": f"v05-neg-{uuid4().hex[:8]}",
                        "item_code": sku_hold_1,
                        "counted_qty": -1,
                    }
                )
            assert exc_pre_tx.value.http_status == 422
            assert exc_pre_tx.value.ma_loi == "NEGATIVE_COUNTED_QTY"
            assert exc_pre_tx.value.tx_committed is False
            assert exc_pre_tx.value.tx_rolled_back is True

            # Chốt chặn cứng: `ap_dung_tu_choi_lenh_xac_dinh` phải ném ValueError nếu truyền lỗi `tx_committed=True`!
            loi_409_commit = LoiStockHoldDaCommitERP(
                "Stock hold đã commit",
                ma_loi="STOCKTAKE_BELOW_RESERVED_HOLD_APPLIED",
                http_status=409,
            )
            async with _giao_dich_pg_ngan() as conn_chk:
                with pytest.raises(ValueError, match="VI_PHAM_V05"):
                    await ap_dung_tu_choi_lenh_xac_dinh(
                        conn_chk,
                        cmd_id=UUID(don1["command_id"]),
                        exc=loi_409_commit,  # type: ignore[arg-type]
                    )

            # 3. Mất phản hồi HTTP ngay sau khi ERPNext commit `409 Stock Hold` trên `sku_hold_2` ->
            #    Đối soát `lookup_idempotency` và replay cùng key đều bảo toàn `Stock Hold` (`0` tạo sự kiện trùng)!
            idem_st2 = f"v05-st2-{uuid4().hex[:8]}"
            async with _FaultInjectionHttpProxy(
                drop_after_upstream_paths=("reconcile_stock_controlled",)
            ) as proxy_drop:
                async with _phien_kiem_thu(moi_truong_module, adapter_goc=proxy_drop.base_url) as (_, drop_adp):
                    kq_st2_unk = await thuc_thi_kiem_ke_kho_co_kiem_soat(
                        item_code=sku_hold_2,
                        counted_qty=2,
                        idempotency_key=idem_st2,
                        caller_type="staff",
                        nguoi_thuc_hien=nv_kho,
                        adapter=drop_adp,
                    )
            assert kq_st2_unk["outcome_class"] == "unknown_or_pending_reconcile"
            assert kq_st2_unk["tx_committed"] is False and kq_st2_unk["tx_rolled_back"] is False

            # Bước đối soát 1 (`lookup_idempotency == COMMITTED` với `ok=False, tx_committed=True`)
            kq_rec_lk = await doi_soat_kiem_ke_kho_co_kiem_soat(
                idempotency_key=idem_st2,
                canonical_payload=kq_st2_unk["canonical_payload"],
                adapter=adapter,
            )
            assert kq_rec_lk["recovery_source"] == "lookup_idempotency"
            assert kq_rec_lk["outcome_class"] == "business_error_with_committed_side_effect"
            assert kq_rec_lk["tx_committed"] is True and kq_rec_lk["tx_rolled_back"] is False
            assert kq_rec_lk["hold_active"] is True

            # Bước đối soát 2 (phát lại trực tiếp cùng `idempotency_key` lên RPC `reconcile_stock_controlled`)
            with pytest.raises(LoiStockHoldDaCommitERP) as exc_replay_hold:
                await adapter.reconcile_stock_controlled(kq_st2_unk["canonical_payload"])
            assert exc_replay_hold.value.tx_committed is True
            assert exc_replay_hold.value.tx_rolled_back is False
            assert exc_replay_hold.value.du_lieu.get("idempotent_replay") is True

            hold_erp_2 = _soi_stock_hold_erp(sku_hold_2)
            assert len(hold_erp_2["holds"]) == 1 and hold_erp_2["holds"][0]["status"] == "ACTIVE"
            assert len(hold_erp_2["events"]) == 1  # Đúng 1 sự kiện duy nhất sau cả lookup lẫn replay!

            async with pool.acquire() as conn:
                d2_row = await conn.fetchrow("SELECT * FROM orders WHERE id = $1", UUID(don2["order_id"]))
            assert d2_row["trang_thai_thuong_mai"] == "da_xac_nhan"
            assert d2_row["trang_thai_giu_hang"] == "da_giu_du"

    _chay(_chay_test())


# ==============================================================================
# 6. Mục 7 — Giới hạn an toàn của kiến trúc hiện hành
# ==============================================================================


def test_v07_kiem_chung_gioi_han_an_toan_kien_truc_lich_voucher_outbox_uat_da04_va_migration(
    moi_truong_module, monkeypatch
):
    """Mục 7: Xác minh thực tế:
    1. `vong_doi_soat_thuong_mai_loop` thực sự gọi `doi_soat_so_cai_voucher` theo lịch kể cả khi nhánh lệnh lỗi.
    2. `commerce_dh29_dispatch_enabled=False` mặc định chặn `PostgresOutboxRepository.claim` bốc job `dh29:%`
       gửi ra ngoài khi `D-02` chưa đóng, nhưng vẫn bốc bình thường job tin nhắn nhân viên.
    3. Tham số `DA-03` / `DA-04` đúng mặc định (`1800s`, `60s`, `max_attempts=5`, `backoff=2..300s`) & cấu hình được.
    4. Không trùng số migration `0001..0083` và checksum SHA-256 của `0079` bất biến."""

    # Kiểm tra tĩnh cấu hình DA-03 / DA-04 & Migration 0079
    assert settings.commerce_quote_ttl_seconds == 1800
    assert settings.commerce_command_lease_seconds == 60.0
    assert settings.commerce_command_max_attempts == 5
    assert settings.commerce_dh29_dispatch_enabled is False
    assert 2.0 <= tre_doi_soat_lan_sau(1, jitter_ratio=0.0) <= 2.01
    assert 300.0 <= tre_doi_soat_lan_sau(12, jitter_ratio=0.0) <= 300.01

    mig_dir = ROOT / "agent" / "migrations" / "versions"
    prefixes = [p.name.split("_", 1)[0] for p in sorted(mig_dir.glob("*.sql"))]
    dups = {k: v for k, v in Counter(prefixes).items() if v > 1}
    assert not dups, f"Phát hiện migration trùng số: {dups}"
    p74 = mig_dir / "0079_don_hang_quote_va_commerce_commands.sql"
    assert hashlib.sha256(p74.read_bytes()).hexdigest() == (
        "22d7fd5e9a306496f321b84c2629e0e159fe25a09338a6544542c1e216d590c5"
    )

    async def _chay_test() -> None:
        async with _phien_kiem_thu(moi_truong_module) as (pool, adapter):
            async with pool.acquire() as conn:
                ctx = await _dung_boi_canh_hoi_thoai(conn)
                bg = await _tao_va_xac_nhan_quote(
                    conn,
                    adapter,
                    conv_id=ctx["conv_a"],
                    nv=ctx["nv_a"],
                    items=[{"item_code": moi_truong_module["sku_a"], "qty": 1}],
                )

            # 1. Tạo 1 đơn B1-Lean (sinh job `dh29:...`) và 1 tin nhắn nhân viên thường (`staff:...`) trên cùng hội thoại
            kq_don = await duyet_va_xac_nhan_don(
                quote_token=bg["quote_token"],
                khach_ten="Chị Mai",
                khach_sdt="0901234567",
                khach_dia_chi=ctx["dia_chi_chuan"],
                caller_type="staff",
                nguoi_thuc_hien=ctx["nv_a"],
                adapter=adapter,
            )
            assert kq_don["notification_outbox_job_id"] is not None

            svc_out = OutboundService(PostgresOutboundRepository(lambda: pool))
            tin_nv = await svc_out.queue_text(
                conversation_id=ctx["conv_a"],
                role="staff",
                text="Dạ em chào chị ạ",
                idempotency_key=f"staff-msg-{uuid4().hex[:8]}",
            )

            # Mặc định `commerce_dh29_dispatch_enabled == False`: `claim()` CHỈ nhặt tin thường của nhân viên,
            # tuyệt đối KHÔNG nhặt job `dh29:%` để gửi ra kênh ngoài trước `WP-CM-01a`!
            repo_outbox = PostgresOutboxRepository(lambda: pool)
            claimed_jobs = await repo_outbox.claim(worker_id="uat-check-worker", limit=20)
            claimed_ids = [j.id for j in claimed_jobs]
            claimed_keys = [j.idempotency_key for j in claimed_jobs]
            assert tin_nv.job_id in claimed_ids
            assert all(not k.startswith("dh29:") for k in claimed_keys)

            # 2. Kiểm chứng vòng nền `vong_doi_soat_thuong_mai_loop` thực sự kích hoạt `doi_soat_so_cai_voucher`
            #    kể cả khi `chay_mot_luot_doi_soat` ném lỗi ở cùng nhịp!
            import agent.commerce.reconcile_worker as rw

            da_goi_voucher = asyncio.Event()

            async def _dong_bo_gia():
                return None

            async def _lenh_loi(**_kw: Any):
                raise RuntimeError("SIMULATED_COMMAND_QUEUE_GLITCH")

            async def _voucher_that(**_kw: Any):
                da_goi_voucher.set()
                return {"ok": True}

            monkeypatch.setattr(rw.nha_may, "dong_bo_neu_can", _dong_bo_gia)
            monkeypatch.setattr(settings, "erp_loai", "erpnext")
            monkeypatch.setattr(rw, "chay_mot_luot_doi_soat", _lenh_loi)
            monkeypatch.setattr(rw, "doi_soat_so_cai_voucher", _voucher_that)
            monkeypatch.setattr(settings, "commerce_reconcile_poll_seconds", 1.0)

            task = asyncio.create_task(vong_doi_soat_thuong_mai_loop(worker_id="test-loop-v07"))
            try:
                await asyncio.wait_for(da_goi_voucher.wait(), timeout=5.0)
            finally:
                task.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await task

    _chay(_chay_test())
