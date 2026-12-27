"""
Bộ kiểm thử tích hợp thực tế cho WP-CM-08 Giai đoạn 1 — Module Đơn hàng & Sổ thanh toán (`/api/don-hang-thuong-mai/*`).

Môi trường chạy bắt buộc (cô lập 100% khỏi production):
- PostgreSQL kiểm thử: CSDL tạm `kt_wppe07a_*` trên `127.0.0.1:5433` (`0` chạm `marketing_agent`).
- ERPNext sandbox: `http://127.0.0.1:8081` (`site=poc.kiemthu.local`, Docker `erpnext-kiemthu`).

Phạm vi kiểm chứng (`DH-01` đến `DH-12`, `D-INV-01`, `Mục 5.1..5.5`, `Mục 6`, `Mục 8`):
1. `test_o01`: Báo giá (`0` giữ hàng, `0` trừ voucher), `Order Request` chờ duyệt (`0` giữ hàng), phê duyệt nguyên tử,
   chống oversell đồng thời, quy tắc KPI `pending_reconcile` KHÔNG tính vào `da_chot`, và tách C360 vs người nhận.
2. `test_o02`: Sửa đơn 3 nhánh trước bàn giao, cấm đổi `contact_id`/`conversation_id`/`ma_don`, kế thừa phí vận chuyển
   khi không truyền lại, và đồng bộ nhất quán phí vận chuyển giữa PostgreSQL và `Sales Order` ERPNext ở cả Nhánh 2 & 3.
3. `test_o03`: Hủy đơn đã thu tiền trước bàn giao (`SRE` + hoàn lượt voucher + ghi `can_hoan_tien`/`so_tien_can_hoan_vnd`
   không tự hoàn tiền), và `D-INV-01` (`deliver_order_atomic` chặn tạo mới `Delivery Note` khi `Stock Hold`, bảo toàn
   bằng chứng hãng đã lấy hàng -> mở khóa -> xuất kho lại thành công + bảo toàn idempotent replay).
4. `test_o04`: Sổ thanh toán append-only (cấm sửa/xóa bằng DB trigger), kiểm tra trần `payable_total_vnd` dưới khóa
   `orders FOR UPDATE`, chống cộng trùng đồng thời, tách bạch vận chuyển/COD với `da_thanh_toan`, phạm vi kênh,
   `503` fail-closed khi ERPNext mất kết nối (`0` fallback `ton_kho`/`catalog.json`) và chặn `409` trên route legacy.
"""
from __future__ import annotations

import asyncio
import os
from pathlib import Path
import sys
import time
from typing import Any
from uuid import UUID, uuid4

import asyncpg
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
from poc_client import COMPANY, PL_RETAIL, container_python  # noqa: E402
from tests.integration.commerce.test_commerce_durable_command_va_quote import (  # noqa: E402
    WH_MAIN,
    _chay,
    _dung_adapter,
    _dung_boi_canh_hoi_thoai,
    _FaultInjectionHttpProxy,
    _phien_kiem_thu,
    _soi_erp_don,
    _tao_sku_kiemthu,
    _tao_voucher_kiemthu,
    _them_tin_khach,
    moi_truong_module,
)

from agent.api.commerce import don_kho as api_don_kho  # noqa: E402
# Gói `agent.commerce` không còn là barrel (cấu trúc v21): mỗi tên nhập từ
# đúng module định nghĩa nó.
from agent.commerce.don_hang_nghiep_vu import (  # noqa: E402
    bao_gia_don_hang_dashboard,
    doi_soat_lenh_don_hang_dashboard,
    duyet_don_cho_duyet_dashboard,
    huy_don_truoc_ban_giao_dashboard,
    sua_san_pham_uu_dai_phi_ship_don_dashboard,
    sua_thong_tin_giao_hang_don_dashboard,
    tao_va_xac_nhan_don_truc_tiep_dashboard,
    tao_yeu_cau_dat_hang_dashboard,
    xac_nhan_bao_gia_dashboard,
    xuat_kho_ban_giao_don_dashboard,
)
from agent.commerce.don_hang_truy_van import (  # noqa: E402
    chi_tiet_don_hang_thuong_mai,
    danh_sach_don_hang_thuong_mai,
)
from agent.commerce.kho_kiem_ke import (  # noqa: E402
    kiem_ke_kho_co_bang_chung,
    mo_khoa_ton_kho_co_kiem_soat,
)
from agent.commerce.kho_ton import lay_danh_sach_ton_kho  # noqa: E402
from agent.commerce.nen_giao_dich import LoiNghiepVuThuongMai  # noqa: E402
from agent.commerce.service import (  # noqa: E402
    gan_bang_chung_xac_nhan_khach,
    tao_bao_gia_song,
)
from agent.commerce.thanh_toan import (  # noqa: E402
    cap_nhat_thong_bao_cod_tu_hang_van_chuyen,
    ghi_nhan_thanh_toan_don_hang,
    lay_so_thanh_toan_don,
)
from agent.config import settings  # noqa: E402
from agent.erp import nha_may  # noqa: E402

ORD_TAG = f"WPCM08O-{int(time.time()) % 100000}-{uuid4().hex[:4].upper()}"

__all__ = ["moi_truong_module"]


async def _dung_boi_canh_pg(pool: Any) -> dict[str, Any]:
    async with pool.acquire() as conn:
        return await _dung_boi_canh_hoi_thoai(conn)


async def _tao_va_xac_nhan_bg(
    pool: Any,
    ctx: dict[str, Any],
    adapter: Any,
    *,
    items: list[dict[str, Any]],
    voucher_code: str | None = None,
    shipping_fee_vnd: int = 25_000,
    noi_dung_xac_nhan: str | None = None,
) -> tuple[str, dict[str, Any]]:
    bg = await tao_bao_gia_song(
        items=items,
        conversation_id=ctx["conv_a"],
        voucher_code=voucher_code,
        shipping_fee_vnd=shipping_fee_vnd,
        caller_type="staff",
        nguoi_thuc_hien=ctx["nv_a"],
        adapter=adapter,
    )
    async with pool.acquire() as conn:
        msg_id = await _them_tin_khach(
            conn,
            ctx["conv_a"],
            noi_dung_xac_nhan or f"Chốt báo giá {bg['quote_token']}",
        )
    await gan_bang_chung_xac_nhan_khach(
        quote_token=bg["quote_token"],
        confirmation_message_id=msg_id,
        conversation_id=ctx["conv_a"],
        caller_type="staff",
        nguoi_thuc_hien=ctx["nv_a"],
    )
    return bg["quote_token"], bg


def _soi_phi_ship_tren_so_erp(sales_order_name: str) -> dict[str, Any]:
    return container_python(
        r"""
import json, os, sys, frappe
so_name = json.loads(sys.stdin.read())["so_name"]
os.chdir("/home/frappe/frappe-bench/sites")
frappe.init(site="poc.kiemthu.local"); frappe.connect()
try:
    row = frappe.db.get_value(
        "Sales Order",
        so_name,
        ["name", "docstatus", "grand_total", "custom_shipping_fee_original",
         "custom_shipping_fee_discount", "custom_quote_hash",
         "custom_receiver_name", "custom_receiver_phone", "custom_shipping_address"],
        as_dict=True,
    )
    print(json.dumps(row, default=str))
finally:
    frappe.destroy()
""",
        {"so_name": sales_order_name},
    )


def test_o01_vong_doi_bao_gia_yeu_cau_cho_duyet_xac_nhan_chong_oversell_va_kpi_8_truc(
    moi_truong_module: dict[str, Any],
) -> None:
    """Kiểm chứng DH-01..04, DH-08: Báo giá 0 side-effect, chờ duyệt 0 SRE, chốt nguyên tử, chống oversell & KPI pending_reconcile."""

    async def _run() -> None:
        poc = moi_truong_module["api"]
        sku = _tao_sku_kiemthu(poc, f"{ORD_TAG}-S1", price_vnd=150_000, initial_qty=5)
        pol_code, vc_code = _tao_voucher_kiemthu(
            poc, f"{ORD_TAG}-POL1", f"VC1-{uuid4().hex[:8].upper()}", discount_value=20_000, max_total_uses=3
        )

        async with _phien_kiem_thu(moi_truong_module) as (pool, adapter):
            ctx = await _dung_boi_canh_pg(pool)
            nv_tao_khong_duyet = nguoi_thu(
                "don.doc", "don.tao", "hoi_thoai.doc", "hoi_thoai.xem_tat_ca", "khach.xem_tat_ca", ten="nv_tao"
            )
            nv_duyet = nguoi_thu(
                "don.doc", "don.tao", "don.sua", "don.duyet", "hoi_thoai.doc", "hoi_thoai.xem_tat_ca", "khach.xem_tat_ca", ten="ql_duyet"
            )

            # 1. Báo giá sống: 0 giữ hàng SRE, 0 tiêu thụ lượt voucher
            bg = await bao_gia_don_hang_dashboard(
                items=[{"item_code": sku, "qty": 2}],
                conversation_id=ctx["conv_a"],
                voucher_code=vc_code,
                shipping_fee_vnd=30_000,
                shipping_discount_vnd=5_000,
                nguoi_thuc_hien=nv_tao_khong_duyet,
                adapter=adapter,
            )
            assert bg["ok"] is True
            assert bg["stock_reserved"] is False and bg["voucher_consumed"] is False
            assert (await adapter.get_sellable_stock(sku))["reserved_stock"] == 0.0
            assert (await adapter.get_promotion_policy(pol_code))["policy"]["used_count"] == 0

            # Gắn bằng chứng xác nhận thủ công hợp lệ & tạo Order Request chờ duyệt (vẫn 0 giữ hàng, 0 trừ voucher!)
            await xac_nhan_bao_gia_dashboard(
                quote_token=bg["quote_token"],
                manual_confirmation_note="Khách gọi điện xác nhận chốt 2 sản phẩm kèm mã giảm giá",
                conversation_id=ctx["conv_a"],
                nguoi_thuc_hien=nv_tao_khong_duyet,
            )
            req_don = await tao_yeu_cau_dat_hang_dashboard(
                quote_token=bg["quote_token"],
                khach_ten="Người Nhận Khác C360",
                khach_sdt="0911222333",
                khach_dia_chi=ctx["dia_chi_chuan"],
                conversation_id=ctx["conv_a"],
                nguoi_thuc_hien=nv_tao_khong_duyet,
            )
            assert req_don["ok"] is True
            oid_req = req_don["order_id"]
            assert (await adapter.get_sellable_stock(sku))["reserved_stock"] == 0.0
            assert (await adapter.get_promotion_policy(pol_code))["policy"]["used_count"] == 0

            # KPI kiểm tra: đơn chờ duyệt nằm trong `cho_duyet` & `can_xu_ly`, KHÔNG nằm trong `da_chot`
            ds1 = await danh_sach_don_hang_thuong_mai(nguoi_thuc_hien=nv_duyet)
            assert ds1["kpis"]["cho_duyet"] == 1
            assert ds1["kpis"]["da_chot"] == 0
            assert ds1["kpis"]["can_xu_ly"] == 1

            # Nhân viên không có `don.duyet` bị chặn 403 khi cố duyệt
            with pytest.raises(LoiNghiepVuThuongMai) as e_noduyet:
                await duyet_don_cho_duyet_dashboard(
                    order_id=oid_req,
                    nguoi_thuc_hien=nv_tao_khong_duyet,
                    adapter=adapter,
                )
            assert e_noduyet.value.ma_http == 403

            # 2. Tiêm rớt mạng sau khi ERPNext commit phê duyệt -> đơn ở `chua_ro_ket_qua`
            # Xác minh KPI: đơn `chua_ro_ket_qua` TUYỆT ĐỐI KHÔNG đếm vào `da_chot`, đếm vào `can_xu_ly`!
            async with _FaultInjectionHttpProxy(
                drop_after_upstream_paths=("confirm_sales_order_atomic",)
            ) as proxy:
                async with _dung_adapter(goc=proxy.base_url) as ad_drop:
                    kq_unk = await duyet_don_cho_duyet_dashboard(
                        order_id=oid_req,
                        idempotency_key=f"{ORD_TAG}-approve-drop",
                        nguoi_thuc_hien=nv_duyet,
                        adapter=ad_drop,
                    )
                    assert kq_unk["trang_thai_giao_dich"] == "chua_ro_ket_qua"

            ds_unk = await danh_sach_don_hang_thuong_mai(nguoi_thuc_hien=nv_duyet)
            assert ds_unk["kpis"]["da_chot"] == 0
            assert ds_unk["kpis"]["can_xu_ly"] == 1
            assert ds_unk["kpis"]["cho_doi_soat_lenh"] == 1

            # Phục hồi qua API đối soát lệnh -> chuyển sang `da_chot` ổn định, 0 tạo trùng Sales Order!
            rec_ok = await doi_soat_lenh_don_hang_dashboard(
                order_id=oid_req,
                nguoi_thuc_hien=nv_duyet,
                adapter=adapter,
            )
            assert rec_ok["ok"] is True and rec_ok["outcome"] == "recovered_from_lookup"

            ds_ok = await danh_sach_don_hang_thuong_mai(nguoi_thuc_hien=nv_duyet)
            assert ds_ok["kpis"]["da_chot"] == 1
            assert ds_ok["kpis"]["cho_doi_soat_lenh"] == 0

            # Chi tiết đơn hàng tách rõ Customer 360 gốc vs Người nhận trên đơn
            ct = await chi_tiet_don_hang_thuong_mai(oid_req, nguoi_thuc_hien=nv_duyet)
            assert ct["customer_360"]["display_name"] != "Người Nhận Khác C360"
            assert ct["receiver_info"]["receiver_name"] == "Người Nhận Khác C360"
            assert ct["financial"]["payable_total_vnd"] == (300_000 - 20_000) + (30_000 - 5_000)

            # 3. Chống oversell đồng thời: tồn còn 5 - 2 = 3 đơn vị; 2 luồng cùng xin chốt 2 đơn vị -> đúng 1 thắng, 1 thua 417!
            qt_c1, _ = await _tao_va_xac_nhan_bg(
                pool, ctx, adapter, items=[{"item_code": sku, "qty": 2}], noi_dung_xac_nhan="Chốt đơn 2 hộp giúp chị nhé"
            )
            qt_c2, _ = await _tao_va_xac_nhan_bg(
                pool, ctx, adapter, items=[{"item_code": sku, "qty": 2}], noi_dung_xac_nhan="Ok chốt lấy 2 hộp này nha"
            )

            async def _chot_thu(qt_tok: str, idx: int) -> str:
                try:
                    await tao_va_xac_nhan_don_truc_tiep_dashboard(
                        quote_token=qt_tok,
                        khach_ten=f"Khách Đua {idx}",
                        khach_sdt=f"090333444{idx}",
                        khach_dia_chi=ctx["dia_chi_chuan"],
                        nguoi_thuc_hien=nv_duyet,
                        adapter=adapter,
                    )
                    return "OK"
                except LoiNghiepVuThuongMai as exc:
                    return f"ERR:{exc.ma_http}:{exc.ma_loi}"

            ket_qua_dua = await asyncio.gather(_chot_thu(qt_c1, 1), _chot_thu(qt_c2, 2))
            assert sorted(ket_qua_dua) == ["ERR:417:INSUFFICIENT_STOCK", "OK"]
            assert (await adapter.get_sellable_stock(sku))["available_for_sale"] == 1.0

    _chay(_run())


def test_o02_sua_don_3_nhanh_bao_toan_va_dong_bo_phi_van_chuyen_pg_erpnext(
    moi_truong_module: dict[str, Any],
) -> None:
    """Kiểm chứng DH-05, DH-06, DH-07, DH-11 & Mục 5.3: 3 nhánh sửa đơn, kế thừa & đồng bộ phí ship PG <-> ERPNext."""

    async def _run() -> None:
        poc = moi_truong_module["api"]
        sku1 = _tao_sku_kiemthu(poc, f"{ORD_TAG}-AM1", price_vnd=100_000, initial_qty=15)
        sku2 = _tao_sku_kiemthu(poc, f"{ORD_TAG}-AM2", price_vnd=200_000, initial_qty=15)
        _, vc_am = _tao_voucher_kiemthu(poc, f"{ORD_TAG}-POLAM", f"VCAM-{uuid4().hex[:8].upper()}", discount_value=30_000)

        async with _phien_kiem_thu(moi_truong_module) as (pool, adapter):
            ctx = await _dung_boi_canh_pg(pool)
            nv = ctx["nv_a"]

            # Chốt đơn ban đầu (không voucher, phí ship = 35.000đ)
            bg0 = await bao_gia_don_hang_dashboard(
                items=[{"item_code": sku1, "qty": 2}],
                conversation_id=ctx["conv_a"],
                shipping_fee_vnd=35_000,
                nguoi_thuc_hien=nv,
                adapter=adapter,
            )
            async with pool.acquire() as conn:
                msg0 = await _them_tin_khach(conn, ctx["conv_a"], "Chốt đơn 2 chai này nhé shop")
            await xac_nhan_bao_gia_dashboard(
                quote_token=bg0["quote_token"],
                confirmation_message_id=msg0,
                conversation_id=ctx["conv_a"],
                nguoi_thuc_hien=nv,
            )
            don0 = await tao_va_xac_nhan_don_truc_tiep_dashboard(
                quote_token=bg0["quote_token"],
                khach_ten="Chị Hoa",
                khach_sdt="0901112233",
                khach_dia_chi=ctx["dia_chi_chuan"],
                nguoi_thuc_hien=nv,
                adapter=adapter,
            )
            oid = don0["order_id"]
            ma_don_goc = don0["ma_don"]
            so_goc = don0["erp_ma_don"]

            # 1. Cấm đổi contact_id / conversation_id / ma_don hoặc bỏ trống lý do khi sửa đơn
            with pytest.raises(LoiNghiepVuThuongMai) as e_id:
                await sua_thong_tin_giao_hang_don_dashboard(
                    order_id=oid,
                    expected_revision=1,
                    receiver_info={"receiver_name": "Tên Mới"},
                    amend_reason="Đổi khách trái phép",
                    nguoi_thuc_hien=nv,
                    raw_args={"contact_id": str(uuid4())},
                    adapter=adapter,
                )
            assert e_id.value.ma_http == 422 and e_id.value.ma_loi == "IMMUTABLE_ORDER_IDENTITY_FIELD"

            with pytest.raises(LoiNghiepVuThuongMai) as e_rsn:
                await sua_thong_tin_giao_hang_don_dashboard(
                    order_id=oid,
                    expected_revision=1,
                    receiver_info={"receiver_name": "Tên Mới"},
                    amend_reason=" ",
                    nguoi_thuc_hien=nv,
                    adapter=adapter,
                )
            assert e_rsn.value.ma_http == 422 and e_rsn.value.ma_loi == "AMEND_REASON_REQUIRED"

            # 2. Nhánh 1 (`shipping_info`): sửa người nhận/SĐT, giữ nguyên Sales Order, SRE và phí ship 35.000đ
            am1 = await sua_thong_tin_giao_hang_don_dashboard(
                order_id=oid,
                expected_revision=1,
                receiver_info={
                    "receiver_name": "Chị Hoa (Nhận Tại Cơ Quan)",
                    "receiver_phone": "0909998877",
                    "shipping_address": ctx["dia_chi_chuan"],
                },
                amend_reason="Khách nhờ giao về địa chỉ văn phòng",
                nguoi_thuc_hien=nv,
                adapter=adapter,
            )
            assert am1["ok"] is True and am1["erp_order_revision"] == 2
            so_erp_1 = _soi_phi_ship_tren_so_erp(so_goc)
            assert so_erp_1["custom_receiver_name"] == "Chị Hoa (Nhận Tại Cơ Quan)"
            assert float(so_erp_1["custom_shipping_fee_original"]) == 35_000.0

            # 3. Báo giá sửa đơn KHÔNG truyền `shipping_fee_vnd` -> TỰ KẾ THỪA 35.000đ (không xóa nhầm về 0đ!)
            bg_inherit = await bao_gia_don_hang_dashboard(
                items=[{"item_code": sku1, "qty": 3}],
                target_order_id=oid,
                nguoi_thuc_hien=nv,
                adapter=adapter,
            )
            assert bg_inherit["quote"]["shipping_fee_vnd"] == 35_000
            assert bg_inherit["quote"]["grand_total_vnd"] == 335_000

            # 4. Nhánh 2 (`update_child_qty_rate_wrapped`, không KM): đổi SL sku1=3 VÀ đổi phí ship sang 25.000đ
            # Xác minh CẢ PostgreSQL LẪN ERPNext `Sales Order.custom_shipping_fee_original` đều khớp 25.000đ!
            bg_b2 = await bao_gia_don_hang_dashboard(
                items=[{"item_code": sku1, "qty": 3}],
                target_order_id=oid,
                shipping_fee_vnd=25_000,
                nguoi_thuc_hien=nv,
                adapter=adapter,
            )
            await xac_nhan_bao_gia_dashboard(
                quote_token=bg_b2["quote_token"],
                manual_confirmation_note="Khách đồng ý tăng lên 3 chai và phí ship nội thành 25k",
                nguoi_thuc_hien=nv,
            )
            am2 = await sua_san_pham_uu_dai_phi_ship_don_dashboard(
                order_id=oid,
                expected_revision=2,
                quote_token=bg_b2["quote_token"],
                amend_reason="Tăng số lượng lên 3 và cập nhật phí ship nội thành",
                nguoi_thuc_hien=nv,
                adapter=adapter,
            )
            assert am2["ok"] is True
            assert am2["erp_ma_don"] == so_goc  # In-place update giữ cùng mã Sales Order!
            assert am2["erp_order_revision"] == 3
            ct_b2 = await chi_tiet_don_hang_thuong_mai(oid, nguoi_thuc_hien=nv)
            assert ct_b2["financial"]["shipping_fee_vnd"] == 25_000
            assert ct_b2["financial"]["payable_total_vnd"] == 325_000
            so_erp_2 = _soi_phi_ship_tren_so_erp(so_goc)
            assert float(so_erp_2["custom_shipping_fee_original"]) == 25_000.0
            assert so_erp_2["custom_quote_hash"] == bg_b2["quote_hash"]

            # 5. Nhánh 3 (`cancel_and_amend_atomic`): thêm sku2 + áp mã voucher + đổi phí ship sang 40.000đ (giảm 10.000đ)
            bg_b3 = await bao_gia_don_hang_dashboard(
                items=[{"item_code": sku1, "qty": 1}, {"item_code": sku2, "qty": 1}],
                target_order_id=oid,
                voucher_code=vc_am,
                shipping_fee_vnd=40_000,
                shipping_discount_vnd=10_000,
                nguoi_thuc_hien=nv,
                adapter=adapter,
            )
            await xac_nhan_bao_gia_dashboard(
                quote_token=bg_b3["quote_token"],
                manual_confirmation_note="Khách xác nhận đổi giỏ hàng, áp mã VCAM và phí ship 30k",
                nguoi_thuc_hien=nv,
            )
            am3 = await sua_san_pham_uu_dai_phi_ship_don_dashboard(
                order_id=oid,
                expected_revision=3,
                quote_token=bg_b3["quote_token"],
                amend_reason="Đổi sang combo 2 sản phẩm và áp voucher",
                nguoi_thuc_hien=nv,
                adapter=adapter,
            )
            assert am3["ok"] is True
            assert am3["ma_don"] == ma_don_goc  # Mã đơn CSKH bất biến!
            assert am3["erp_ma_don"] != so_goc  # Cancel & Amend tạo Sales Order revision mới
            assert am3["erp_order_revision"] == 4

            ct_b3 = await chi_tiet_don_hang_thuong_mai(oid, nguoi_thuc_hien=nv)
            assert ct_b3["financial"]["payable_total_vnd"] == (300_000 - 30_000) + (40_000 - 10_000)
            assert len(ct_b3["erp_revisions"]) == 4
            so_erp_3 = _soi_phi_ship_tren_so_erp(am3["erp_ma_don"])
            assert float(so_erp_3["custom_shipping_fee_original"]) == 40_000.0
            assert float(so_erp_3["custom_shipping_fee_discount"]) == 10_000.0

    _chay(_run())


def test_o03_huy_don_da_thu_tien_va_d_inv_01_chan_ban_giao_khi_stock_hold(
    moi_truong_module: dict[str, Any],
) -> None:
    """Kiểm chứng DH-09, DH-10 & D-INV-01: hủy đơn đã thu tiền không tự hoàn tiền; chặn Delivery Note khi Stock Hold."""

    async def _run() -> None:
        poc = moi_truong_module["api"]
        sku_c = _tao_sku_kiemthu(poc, f"{ORD_TAG}-CAN", price_vnd=120_000, initial_qty=10)
        pol_c, vc_c = _tao_voucher_kiemthu(poc, f"{ORD_TAG}-POLCAN", f"VCCAN-{uuid4().hex[:8].upper()}", discount_value=20_000)
        sku_h = _tao_sku_kiemthu(poc, f"{ORD_TAG}-HLD", price_vnd=150_000, initial_qty=6)

        async with _phien_kiem_thu(moi_truong_module) as (pool, adapter):
            ctx = await _dung_boi_canh_pg(pool)
            nv_full = nguoi_thu(
                "don.doc",
                "don.tao",
                "don.sua",
                "don.duyet",
                "kho.doc",
                "kho.sua",
                "kho.mo_khoa",
                "van_chuyen.ban_giao",
                "hoi_thoai.doc",
                "hoi_thoai.xem_tat_ca",
                "khach.xem_tat_ca",
                ten="ql_van_hanh",
            )

            # 1. Hủy đơn đã thu tiền cọc 100.000đ: giải phóng 100% SRE + hoàn 1 lượt voucher + can_hoan_tien (0 tự hoàn tiền!)
            qt_c, _ = await _tao_va_xac_nhan_bg(
                pool, ctx, adapter, items=[{"item_code": sku_c, "qty": 2}], voucher_code=vc_c, shipping_fee_vnd=20_000
            )
            don_c = await tao_va_xac_nhan_don_truc_tiep_dashboard(
                quote_token=qt_c,
                khach_ten="Chị Thảo",
                khach_sdt="0904445555",
                khach_dia_chi=ctx["dia_chi_chuan"],
                nguoi_thuc_hien=nv_full,
                adapter=adapter,
            )
            oid_c = don_c["order_id"]
            assert (await adapter.get_sellable_stock(sku_c))["reserved_stock"] == 2.0
            assert (await adapter.get_promotion_policy(pol_c))["policy"]["used_count"] == 1

            await ghi_nhan_thanh_toan_don_hang(
                order_id=oid_c,
                amount_vnd=100_000,
                payment_method="vietqr",
                idempotency_key=f"{ORD_TAG}-pay-before-cancel",
                reference_code="FT261207001",
                nguoi_thuc_hien=nv_full,
            )

            huy_kq = await huy_don_truoc_ban_giao_dashboard(
                order_id=oid_c,
                cancel_reason="Khách đổi kế hoạch công tác nên xin hủy trước khi gửi hàng",
                expected_revision=1,
                nguoi_thuc_hien=nv_full,
                adapter=adapter,
            )
            assert huy_kq["ok"] is True
            assert huy_kq["refund_auto_marked"] is False
            assert huy_kq["so_tien_can_hoan_vnd"] == 100_000
            assert (await adapter.get_sellable_stock(sku_c))["reserved_stock"] == 0.0
            assert (await adapter.get_promotion_policy(pol_c))["policy"]["used_count"] == 0

            ct_c = await chi_tiet_don_hang_thuong_mai(oid_c, nguoi_thuc_hien=nv_full)
            assert ct_c["axes"]["thuong_mai"] == "da_huy"
            assert ct_c["axes"]["giu_hang"] == "da_giai_phong"
            assert ct_c["axes"]["hoan_tien"] == "can_hoan_tien"
            assert ct_c["axes"]["thanh_toan"] == "thanh_toan_mot_phan"
            assert ct_c["financial"]["actual_received_vnd"] == 100_000
            assert ct_c["financial"]["so_tien_can_hoan_vnd"] == 100_000

            # 2. D-INV-01: Chốt 2 đơn trên sku_h (tổng giữ = 2 + 2 = 4 / 6)
            # Đơn H1 xuất kho TRƯỚC khi Stock Hold (để kiểm tra replay idempotent vẫn trả 200 OK sau khi Hold bật!)
            qt_h1, _ = await _tao_va_xac_nhan_bg(
                pool, ctx, adapter, items=[{"item_code": sku_h, "qty": 2}], noi_dung_xac_nhan="Chốt đơn H1 lấy 2 hộp nhé"
            )
            don_h1 = await tao_va_xac_nhan_don_truc_tiep_dashboard(
                quote_token=qt_h1,
                khach_ten="Khách H1",
                khach_sdt="0906661111",
                khach_dia_chi=ctx["dia_chi_chuan"],
                nguoi_thuc_hien=nv_full,
                adapter=adapter,
            )
            dlv_h1 = await xuat_kho_ban_giao_don_dashboard(
                order_id=don_h1["order_id"],
                expected_revision=1,
                bang_chung_ban_giao={"handoff_source": "staff_handover_scan", "handoff_ref": "SCAN-H1-OK"},
                idempotency_key=f"{ORD_TAG}-dlv-h1",
                nguoi_thuc_hien=nv_full,
                adapter=adapter,
            )
            assert dlv_h1["ok"] is True

            # Đơn H2 đang giữ 2 đơn vị (tồn còn 4); kiểm kê đếm được 1 (< reserved 2) -> bật Stock Hold!
            qt_h2, _ = await _tao_va_xac_nhan_bg(
                pool, ctx, adapter, items=[{"item_code": sku_h, "qty": 2}], noi_dung_xac_nhan="Chốt đơn H2 lấy 2 hộp nha"
            )
            don_h2 = await tao_va_xac_nhan_don_truc_tiep_dashboard(
                quote_token=qt_h2,
                khach_ten="Khách H2",
                khach_sdt="0906662222",
                khach_dia_chi=ctx["dia_chi_chuan"],
                nguoi_thuc_hien=nv_full,
                adapter=adapter,
            )
            oid_h2 = don_h2["order_id"]

            kk_hold = await kiem_ke_kho_co_bang_chung(
                item_code=sku_h,
                counted_qty=1,
                ly_do="Phát hiện thiếu hàng trên kệ HLD",
                idempotency_key=f"{ORD_TAG}-hld-trigger",
                nguoi_thuc_hien=nv_full,
                adapter=adapter,
            )
            assert kk_hold["hold_active"] is True

            # 2a. Replay cùng idempotency_key của đơn H1 đã xuất kho trước đó VẪN trả 200 OK (không bị chặn oan!)
            dlv_h1_replay = await adapter.deliver_order_atomic(
                {
                    "idempotency_key": f"{ORD_TAG}-dlv-h1",
                    "cskh_order_id": don_h1["ma_don"],
                    "expected_revision": 1,
                    "handoff_verified": True,
                    "handoff_evidence_ref": "staff_handover_scan:SCAN-H1-OK",
                }
            )
            assert dlv_h1_replay["ok"] is True and dlv_h1_replay["idempotent_replay"] is True

            # 2b. Sự kiện hãng vận chuyển đã lấy hàng (`carrier_webhook_picked`) trên đơn H2 khi đang Stock Hold:
            # ERPNext chặn tạo mới Delivery Note (409 SKU_ON_STOCK_DISCREPANCY_HOLD),
            # NHƯNG CSKH bảo toàn `cho_xuat_kho_ban_giao` + `handoff_evidence_ref` + `can_xu_ly_thu_cong`!
            with pytest.raises(LoiNghiepVuThuongMai) as e_dlv_hold:
                await xuat_kho_ban_giao_don_dashboard(
                    order_id=oid_h2,
                    expected_revision=1,
                    bang_chung_ban_giao={"handoff_source": "carrier_webhook_picked", "handoff_ref": "GHN-PICK-8899"},
                    idempotency_key=f"{ORD_TAG}-dlv-h2-blocked",
                    nguoi_thuc_hien=nv_full,
                    adapter=adapter,
                )
            assert e_dlv_hold.value.ma_http == 409
            assert e_dlv_hold.value.ma_loi == "SKU_ON_STOCK_DISCREPANCY_HOLD"
            assert e_dlv_hold.value.chi_tiet["handoff_preserved"] is True

            erp_h2_mid = _soi_erp_don(don_h2["ma_don"])
            assert erp_h2_mid["delivery_notes"] == []

            ct_h2_mid = await chi_tiet_don_hang_thuong_mai(oid_h2, nguoi_thuc_hien=nv_full)
            assert ct_h2_mid["axes"]["giu_hang"] == "cho_xuat_kho_ban_giao"
            assert ct_h2_mid["axes"]["dong_bo"] == "can_xu_ly_thu_cong"
            assert ct_h2_mid["shipping"]["handoff_evidence_ref"] == "carrier_webhook_picked:GHN-PICK-8899"
            assert ct_h2_mid["commands"][0]["status"] == "manual_required"

            # Chặn cứng sửa/hủy đơn H2 vì kiện hàng thực tế đã bàn giao cho hãng!
            with pytest.raises(LoiNghiepVuThuongMai) as e_cancel_h2:
                await huy_don_truoc_ban_giao_dashboard(
                    order_id=oid_h2,
                    cancel_reason="Cố hủy khi hãng đã lấy hàng",
                    expected_revision=1,
                    nguoi_thuc_hien=nv_full,
                    adapter=adapter,
                )
            assert e_cancel_h2.value.ma_http == 409

            # 2c. Kiểm kê xác nhận lại tồn thực tế = 4 (>= reserved 2) -> mở khóa `kho.mo_khoa` -> retry xuất kho H2 thành công!
            kk_restore = await kiem_ke_kho_co_bang_chung(
                item_code=sku_h,
                counted_qty=4,
                ly_do="Kiểm đếm lại đủ 4 sản phẩm thực tế",
                idempotency_key=f"{ORD_TAG}-hld-restore",
                nguoi_thuc_hien=nv_full,
                adapter=adapter,
            )
            await mo_khoa_ton_kho_co_kiem_soat(
                item_code=sku_h,
                stocktake_evidence_ref=kk_restore["stocktake_evidence_ref"],
                ly_do="Đã xác minh đủ tồn kho, mở khóa để hoàn tất xuất kho đơn H2",
                idempotency_key=f"{ORD_TAG}-hld-unlock",
                nguoi_thuc_hien=nv_full,
                adapter=adapter,
            )

            # Retry xuất kho không cần nhập lại bang_chung_ban_giao (kế thừa bằng chứng thật đã lưu!)
            dlv_h2_ok = await xuat_kho_ban_giao_don_dashboard(
                order_id=oid_h2,
                expected_revision=1,
                idempotency_key=f"{ORD_TAG}-dlv-h2-retry-ok",
                nguoi_thuc_hien=nv_full,
                adapter=adapter,
            )
            assert dlv_h2_ok["ok"] is True and dlv_h2_ok["erp_delivery_note"]
            assert (await adapter.get_sellable_stock(sku_h))["actual_qty"] == 2.0
            assert (await adapter.get_sellable_stock(sku_h))["reserved_stock"] == 0.0

    _chay(_run())


def test_o04_so_thanh_toan_append_only_tran_payable_tach_cod_va_bao_mat_legacy(
    moi_truong_module: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Kiểm chứng DH-12, Mục 5.5, Mục 6 & Mục 8: append-only trigger, trần payable, tách COD, phạm vi kênh, 503 & chặn legacy."""

    async def _run() -> None:
        poc = moi_truong_module["api"]
        sku = _tao_sku_kiemthu(poc, f"{ORD_TAG}-PAY", price_vnd=150_000, initial_qty=10)

        async with _phien_kiem_thu(moi_truong_module) as (pool, adapter):
            ctx = await _dung_boi_canh_pg(pool)
            nv_a = nguoi_thu(
                "don.doc", "don.tao", "don.sua", "don.duyet", "van_chuyen.ban_giao", "hoi_thoai.doc",
                id=UUID(str(ctx["nv_a"]["id"])),
                ten="nva_kenh_a",
            )
            nv_b = ctx["nv_b"]  # Chỉ thuộc kênh B, không thuộc kênh A!

            # Tạo đơn tại kênh A: hàng = 300.000đ + ship 20.000đ = payable 320.000đ
            qt, _ = await _tao_va_xac_nhan_bg(
                pool, ctx, adapter, items=[{"item_code": sku, "qty": 2}], shipping_fee_vnd=20_000
            )
            don = await tao_va_xac_nhan_don_truc_tiep_dashboard(
                quote_token=qt,
                khach_ten="Anh Phúc",
                khach_sdt="0901002003",
                khach_dia_chi=ctx["dia_chi_chuan"],
                nguoi_thuc_hien=nv_a,
                adapter=adapter,
            )
            oid = UUID(don["order_id"])

            # 1. Kiểm soát phạm vi kênh (`account_memberships`): nhân viên kênh B không thấy đơn kênh A
            ds_b = await danh_sach_don_hang_thuong_mai(nguoi_thuc_hien=nv_b)
            assert all(x["id"] != str(oid) for x in ds_b["items"])
            with pytest.raises(LoiNghiepVuThuongMai) as e_scope:
                await chi_tiet_don_hang_thuong_mai(oid, nguoi_thuc_hien=nv_b)
            assert e_scope.value.ma_http == 404

            # 2. Xuất kho bàn giao VÀ hãng vận chuyển báo đã thu COD -> TUYỆT ĐỐI KHÔNG tự đánh dấu `da_thanh_toan`!
            await xuat_kho_ban_giao_don_dashboard(
                order_id=oid,
                expected_revision=1,
                bang_chung_ban_giao={"handoff_source": "staff_handover_scan", "handoff_ref": "SCAN-PAY-01"},
                nguoi_thuc_hien=nv_a,
                adapter=adapter,
            )
            cod_rep = await cap_nhat_thong_bao_cod_tu_hang_van_chuyen(
                order_id=oid,
                cod_reported_vnd=320_000,
                carrier_waybill_ref="GHN-COD-001",
            )
            assert cod_rep["payment_auto_marked"] is False
            assert cod_rep["trang_thai_thanh_toan"] == "chua_thanh_toan"
            assert cod_rep["trang_thai_doi_soat_cod"] == "hang_bao_da_thu_cho_doi_soat"

            # 3. Thu một phần 120.000đ -> `thanh_toan_mot_phan`, còn phải thu 200.000đ
            p1 = await ghi_nhan_thanh_toan_don_hang(
                order_id=oid,
                amount_vnd=120_000,
                payment_method="bank_transfer",
                idempotency_key=f"{ORD_TAG}-p1",
                reference_code="VCB-001",
                paid_at="2026-12-06T15:30:00+07:00",
                nguoi_thuc_hien=nv_a,
            )
            assert p1["trang_thai_thanh_toan"] == "thanh_toan_mot_phan"
            assert p1["remaining_payable_vnd"] == 200_000

            # Cố thu vượt trần còn lại (250.000đ > 200.000đ) -> từ chối 422 PAYMENT_EXCEEDS_REMAINING_PAYABLE!
            with pytest.raises(LoiNghiepVuThuongMai) as e_over:
                await ghi_nhan_thanh_toan_don_hang(
                    order_id=oid,
                    amount_vnd=250_000,
                    payment_method="cash",
                    idempotency_key=f"{ORD_TAG}-p-over",
                    nguoi_thuc_hien=nv_a,
                )
            assert e_over.value.ma_http == 422
            assert e_over.value.ma_loi == "PAYMENT_EXCEEDS_REMAINING_PAYABLE"

            # 4. Đua đồng thời 2 yêu cầu thu nốt 200.000đ với 2 key khác nhau -> khóa `orders FOR UPDATE` chỉ cho 1 thắng!
            async def _thu_not(idem_k: str) -> str:
                try:
                    await ghi_nhan_thanh_toan_don_hang(
                        order_id=oid,
                        amount_vnd=200_000,
                        payment_method="cod_manual",
                        idempotency_key=idem_k,
                        nguoi_thuc_hien=nv_a,
                    )
                    return "OK"
                except LoiNghiepVuThuongMai as exc:
                    return f"ERR:{exc.ma_http}:{exc.ma_loi}"

            race_pay = await asyncio.gather(_thu_not(f"{ORD_TAG}-prace-1"), _thu_not(f"{ORD_TAG}-prace-2"))
            assert sorted(race_pay) == ["ERR:409:ORDER_ALREADY_FULLY_PAID", "OK"]

            so_tt = await lay_so_thanh_toan_don(oid, nguoi_thuc_hien=nv_a)
            assert so_tt["summary"]["actual_received_vnd"] == 320_000
            assert so_tt["summary"]["remaining_payable_vnd"] == 0
            assert so_tt["summary"]["trang_thai_thanh_toan"] == "da_thanh_toan"
            assert len(so_tt["transactions"]) == 2

            # 5. Xác minh trigger PostgreSQL `payment_transactions_chi_them` chặn cứng UPDATE và DELETE trực tiếp!
            tx_id = UUID(so_tt["transactions"][0]["id"])
            async with pool.acquire() as conn:
                with pytest.raises(asyncpg.PostgresError):
                    await conn.execute("UPDATE payment_transactions SET amount_vnd = 1 WHERE id = $1", tx_id)
                with pytest.raises(asyncpg.PostgresError):
                    await conn.execute("DELETE FROM payment_transactions WHERE id = $1", tx_id)

            # 6. ERPNext không khả dụng -> trả 503 rõ ràng, 0 fallback sang `ton_kho` hay `catalog.json`!
            async with _dung_adapter(
                goc="http://127.0.0.1:19999",
                han_cho_doc=0.4,
                han_cho_ghi=0.4,
            ) as ad_dead:
                nv_kho_doc = nguoi_thu("kho.doc", ten="nv_dead_chk")
                with pytest.raises(LoiNghiepVuThuongMai) as e_dead_kho:
                    await lay_danh_sach_ton_kho(nguoi_thuc_hien=nv_kho_doc, adapter=ad_dead)
                assert e_dead_kho.value.ma_http == 503

                with pytest.raises(LoiNghiepVuThuongMai) as e_dead_quote:
                    await bao_gia_don_hang_dashboard(
                        items=[{"item_code": sku, "qty": 1}],
                        conversation_id=ctx["conv_a"],
                        nguoi_thuc_hien=nv_a,
                        adapter=ad_dead,
                    )
                assert e_dead_quote.value.ma_http == 503

            # 7. Chặn bypass qua các endpoint legacy (POST /api/orders, POST /api/kho/{ma}/nhap, POST /api/kho/{ma}/kiem-ke) -> 409!
            monkeypatch.setattr(settings, "erp_loai", "erpnext")
            nha_may.dat_lai()
            monkeypatch.setattr(nha_may, "tao_nguon", lambda: adapter)

            with pytest.raises(HTTPException) as e_leg_nhap:
                await api_don_kho.kho_nhap(
                    sku,
                    api_don_kho.NhapKhoIn(so_luong=5, ghi_chu="bypass"),
                    nguoi=nguoi_thu("kho.sua", ten="nv_leg"),
                )
            assert e_leg_nhap.value.status_code == 409
            assert e_leg_nhap.value.detail["ma_loi"] == "B1_LEAN_LEGACY_ENDPOINT_BLOCKED"

            with pytest.raises(HTTPException) as e_leg_kk:
                await api_don_kho.kho_kiem_ke(
                    sku,
                    api_don_kho.KiemKeIn(so_luong_moi=5, ly_do="bypass"),
                    nguoi=nguoi_thu("kho.sua", ten="nv_leg"),
                )
            assert e_leg_kk.value.status_code == 409

            from starlette.responses import Response as StarletteResponse

            with pytest.raises(HTTPException) as e_leg_ord:
                await api_don_kho.create_manual_order(
                    api_don_kho.TaoDonThuCongIn(
                        conversation_id=ctx["conv_a"],
                        items=[api_don_kho.DongSanPhamTaoDonIn(ma=sku, so_luong=1)],
                        khach_ten="Bypass",
                        khach_sdt="0901234567",
                        khach_dia_chi=ctx["dia_chi_chuan"],
                        khach_da_xac_nhan=True,
                    ),
                    response=StarletteResponse(),
                    nguoi=nv_a,
                )
            assert e_leg_ord.value.status_code == 409
            assert e_leg_ord.value.detail["ma_loi"] == "B1_LEAN_LEGACY_ENDPOINT_BLOCKED"

    _chay(_run())


def test_o05_http_router_don_hang_thuong_mai_contract(
    moi_truong_module: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Kiểm chứng trực tiếp tầng HTTP FastAPI `/api/don-hang-thuong-mai/*`: RBAC, StrictInt, báo giá -> chốt đơn -> sửa -> thanh toán."""

    async def _run() -> None:
        from fastapi import FastAPI
        import httpx

        from tests.integration.commerce.test_commerce_durable_command_va_quote import _dung_adapter

        from agent.api.commerce import don_hang_thuong_mai as api_dh
        from agent.api.phu_thuoc import nguoi_da_dang_nhap

        poc = moi_truong_module["api"]
        sku_http = _tao_sku_kiemthu(poc, f"{ORD_TAG}-HTTP", price_vnd=110_000, initial_qty=8)

        async with _phien_kiem_thu(moi_truong_module) as (pool, adapter):
            ctx = await _dung_boi_canh_pg(pool)

            async def _noop_dong_bo() -> None:
                return None

            monkeypatch.setattr(settings, "erp_loai", "erpnext")
            monkeypatch.setattr(nha_may, "dong_bo_neu_can", _noop_dong_bo)
            monkeypatch.setattr(nha_may, "tao_nguon", lambda: adapter)

            current_user: dict[str, Any] = ctx["nv_chi_doc"]
            app_test = FastAPI()
            app_test.include_router(api_dh.router)
            app_test.dependency_overrides[nguoi_da_dang_nhap] = lambda: current_user

            transport = httpx.ASGITransport(app=app_test)
            async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
                # 1. Chỉ có `don.doc` -> GET danh sách 200, nhưng POST /bao-gia bị chặn 403!
                r_ls0 = await client.get("/api/don-hang-thuong-mai")
                assert r_ls0.status_code == 200

                r_403 = await client.post(
                    "/api/don-hang-thuong-mai/bao-gia",
                    json={"conversation_id": str(ctx["conv_a"]), "items": [{"item_code": sku_http, "qty": 1}]},
                )
                assert r_403.status_code == 403

                # 2. Chuyển sang `nv_a`: kiểm tra StrictInt chặn phí ship boolean/float (422), sau đó chạy trọn luồng HTTP!
                current_user = ctx["nv_a"]
                r_bad_ship = await client.post(
                    "/api/don-hang-thuong-mai/bao-gia",
                    json={
                        "conversation_id": str(ctx["conv_a"]),
                        "items": [{"item_code": sku_http, "qty": 1}],
                        "shipping_fee_vnd": True,
                    },
                )
                assert r_bad_ship.status_code == 422

                r_bg = await client.post(
                    "/api/don-hang-thuong-mai/bao-gia",
                    json={
                        "conversation_id": str(ctx["conv_a"]),
                        "items": [{"item_code": sku_http, "qty": 2}],
                        "shipping_fee_vnd": 25_000,
                    },
                )
                assert r_bg.status_code == 200
                qt_tok = r_bg.json()["quote_token"]

                r_cf_bg = await client.post(
                    f"/api/don-hang-thuong-mai/bao-gia/{qt_tok}/xac-nhan",
                    json={
                        "conversation_id": str(ctx["conv_a"]),
                        "manual_confirmation_note": "Khách xác nhận qua điện thoại chốt 2 sản phẩm",
                    },
                )
                assert r_cf_bg.status_code == 200

                r_ord = await client.post(
                    "/api/don-hang-thuong-mai/xac-nhan-truc-tiep",
                    json={
                        "quote_token": qt_tok,
                        "khach_ten": "Khách HTTP Đơn",
                        "khach_sdt": "0905566778",
                        "khach_dia_chi": ctx["dia_chi_chuan"],
                        "conversation_id": str(ctx["conv_a"]),
                    },
                )
                assert r_ord.status_code == 200
                oid_http = r_ord.json()["order_id"]

                # Kiểm tra lỗi validate receiver_info lạ trả đúng 422 (không 500!)
                r_bad_rec = await client.post(
                    f"/api/don-hang-thuong-mai/{oid_http}/sua-giao-hang",
                    json={
                        "expected_revision": 1,
                        "receiver_info": {"unknown_extra_field": "x"},
                        "amend_reason": "Thử trường lạ",
                    },
                )
                assert r_bad_rec.status_code == 422

                r_pay = await client.post(
                    f"/api/don-hang-thuong-mai/{oid_http}/thanh-toan",
                    json={
                        "idempotency_key": f"{ORD_TAG}-http-pay1",
                        "amount_vnd": 245_000,
                        "payment_method": "vietqr",
                        "reference_code": "HTTP-QR-01",
                    },
                )
                assert r_pay.status_code == 200
                assert r_pay.json()["trang_thai_thanh_toan"] == "da_thanh_toan"

                r_det = await client.get(f"/api/don-hang-thuong-mai/{oid_http}")
                assert r_det.status_code == 200
                assert len(r_det.json()["payment_ledger"]) == 1

    _chay(_run())


def test_o06_acceptance_review_v01_v02_v05_v07_don_hang_hardening(
    moi_truong_module: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Acceptance Review GĐ1 (Đơn hàng): V01 chống lách duyệt đơn với `don.tao`, V02 phân quyền đối soát theo lệnh gốc & scope, V05 COD waybill, V07 khôi phục mất response."""

    async def _run() -> None:
        from fastapi import FastAPI
        import httpx

        from tests.integration.commerce.test_commerce_durable_command_va_quote import _dung_adapter

        from agent.api.commerce import don_hang_thuong_mai as api_dh
        from agent.api.phu_thuoc import nguoi_da_dang_nhap

        poc = moi_truong_module["api"]
        rv_tag = f"{ORD_TAG}-RV"
        sku_rv = _tao_sku_kiemthu(poc, f"{rv_tag}-SKU", price_vnd=200_000, initial_qty=20)

        async with _phien_kiem_thu(moi_truong_module) as (pool, adapter):
            ctx = await _dung_boi_canh_pg(pool)
            # Tạo thêm hội thoại thứ 2 trên cùng kênh A để tách biệt ca đơn sạch vs ca hội thoại đang chờ duyệt bắt buộc
            async with pool.acquire() as conn:
                cp_a2 = await conn.fetchval(
                    "INSERT INTO contact_points (contact_id, channel_account_id, external_user_id, handle) "
                    "VALUES ($1, $2, $3, $4) RETURNING id",
                    ctx["contact_a"],
                    ctx["acc_a"],
                    f"zl-rv2-{rv_tag}",
                    "Khách Kênh A2",
                )
                conv_clean = await conn.fetchval(
                    "INSERT INTO conversations (account_id, channel, external_id, customer_ref, customer_name, "
                    "contact_id, contact_point_id, msg_count) "
                    "VALUES ($1, 'zalo_oa', $2, $2, 'Khách Sạch', $3, $4, 1) RETURNING id",
                    ctx["acc_a"],
                    f"zl-rv2-{rv_tag}",
                    ctx["contact_a"],
                    cp_a2,
                )

            async def _noop_dong_bo() -> None:
                return None

            monkeypatch.setattr(settings, "erp_loai", "erpnext")
            monkeypatch.setattr(nha_may, "dong_bo_neu_can", _noop_dong_bo)
            monkeypatch.setattr(nha_may, "tao_nguon", lambda: adapter)

            nv_a_uid = str(ctx["nv_a"]["id"])
            # Nhân viên CHỈ có `don.doc` + `don.tao` (KHÔNG có `don.sua`, KHÔNG có `don.duyet`, KHÔNG có `van_chuyen.ban_giao`)
            nv_chi_tao = nguoi_thu("don.doc", "don.tao", "hoi_thoai.doc", id=nv_a_uid, ten="nv_chi_tao")
            # Nhân viên có `don.sua` + `don.duyet` nhưng KHÔNG có `van_chuyen.ban_giao`
            nv_duyet_no_bg = nguoi_thu("don.doc", "don.tao", "don.sua", "don.duyet", id=nv_a_uid, ten="nv_duyet_nobg")

            current_user: dict[str, Any] = nv_chi_tao
            app_test = FastAPI()
            app_test.include_router(api_dh.router)
            app_test.dependency_overrides[nguoi_da_dang_nhap] = lambda: current_user

            transport = httpx.ASGITransport(app=app_test)
            async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
                # 1. V01 + V07: Trên hội thoại sạch (không có đơn chờ duyệt bắt buộc), `nv_chi_tao` báo giá + xác nhận + tạo đơn trực tiếp thành công;
                #    khi mất response (gửi lại cùng quote_token không kèm idempotency_key), API trả replay đúng đơn cũ (0 tạo đơn trùng)!
                r_bg1 = await client.post(
                    "/api/don-hang-thuong-mai/bao-gia",
                    json={"conversation_id": str(conv_clean), "items": [{"item_code": sku_rv, "qty": 1}], "shipping_fee_vnd": 20_000},
                )
                assert r_bg1.status_code == 200, r_bg1.text
                qt_clean = r_bg1.json()["quote_token"]

                r_cf1 = await client.post(
                    f"/api/don-hang-thuong-mai/bao-gia/{qt_clean}/xac-nhan",
                    json={"conversation_id": str(conv_clean), "manual_confirmation_note": "Khách chốt đơn 1 hộp qua gọi điện"},
                )
                assert r_cf1.status_code == 200, r_cf1.text

                body_direct = {
                    "quote_token": qt_clean,
                    "khach_ten": "Chị Lan",
                    "khach_sdt": "0908889991",
                    "khach_dia_chi": ctx["dia_chi_chuan"],
                    "conversation_id": str(conv_clean),
                }
                r_dir1 = await client.post("/api/don-hang-thuong-mai/xac-nhan-truc-tiep", json=body_direct)
                assert r_dir1.status_code == 200, r_dir1.text
                oid_clean = r_dir1.json()["order_id"]
                so_clean = r_dir1.json()["erp_ma_don"]
                idem_clean = r_dir1.json()["idempotency_key"]

                # Giả lập mất response -> frontend gọi lại POST /xac-nhan-truc-tiep HOẶC tra cứu chỉ đọc GET /bao-gia/{qt} & GET /lenh/{idem}!
                r_dir_replay = await client.post("/api/don-hang-thuong-mai/xac-nhan-truc-tiep", json=body_direct)
                assert r_dir_replay.status_code == 200
                assert r_dir_replay.json()["idempotent_replay"] is True
                assert r_dir_replay.json()["order_id"] == oid_clean
                assert r_dir_replay.json()["erp_ma_don"] == so_clean

                r_ro_qt = await client.get(f"/api/don-hang-thuong-mai/bao-gia/{qt_clean}")
                assert r_ro_qt.status_code == 200
                assert r_ro_qt.json()["read_only"] is True
                assert r_ro_qt.json()["consumed_order_id"] == oid_clean
                assert r_ro_qt.json()["active_command"]["outcome_state"] == "committed"

                r_ro_cmd = await client.get(f"/api/don-hang-thuong-mai/lenh/{idem_clean}")
                assert r_ro_cmd.status_code == 200
                assert r_ro_cmd.json()["read_only"] is True
                assert r_ro_cmd.json()["order_id"] == oid_clean
                assert r_ro_cmd.json()["outcome_state"] == "committed"

                # V02 Scope: Nhân viên kênh B gọi GET /lenh/{idem_clean} hoặc POST /{oid_clean}/doi-soat-lenh -> bị chặn 404 (không lộ đơn)!
                current_user = ctx["nv_b"]
                assert (await client.get(f"/api/don-hang-thuong-mai/lenh/{idem_clean}")).status_code == 404
                assert (await client.post(f"/api/don-hang-thuong-mai/{oid_clean}/doi-soat-lenh")).status_code == 404

                # 2. V01 CRITICAL: Khi hội thoại `conv_a` đang có một Order Request `cho_duyet` (ví dụ đơn vượt ngưỡng 1.2tr bắt buộc duyệt),
                #    `nv_chi_tao` (chỉ có `don.tao`, KHÔNG có `don.duyet`) TUYỆT ĐỐI KHÔNG THỂ LÁCH để tạo SO + giữ SRE!
                current_user = nv_chi_tao
                ton_truoc_v01 = await adapter.get_sellable_stock(sku_rv)

                r_bg_pend = await client.post(
                    "/api/don-hang-thuong-mai/bao-gia",
                    json={"conversation_id": str(ctx["conv_a"]), "items": [{"item_code": sku_rv, "qty": 6}]},
                )
                qt_pend = r_bg_pend.json()["quote_token"]
                await client.post(
                    f"/api/don-hang-thuong-mai/bao-gia/{qt_pend}/xac-nhan",
                    json={"conversation_id": str(ctx["conv_a"]), "manual_confirmation_note": "Khách đặt 6 hộp = 1.2tr chờ quản lý duyệt"},
                )
                r_req = await client.post(
                    "/api/don-hang-thuong-mai/yeu-cau-cho-duyet",
                    json={
                        "quote_token": qt_pend,
                        "khach_ten": "Chị Mai",
                        "khach_sdt": "0901234567",
                        "khach_dia_chi": ctx["dia_chi_chuan"],
                        "conversation_id": str(ctx["conv_a"]),
                    },
                )
                assert r_req.status_code == 200
                oid_pend = r_req.json()["order_id"]
                # V07: Replay POST /yeu-cau-cho-duyet sau mất response trả lại đúng oid_pend (0 tạo đơn chờ duyệt trùng)!
                r_req_replay = await client.post(
                    "/api/don-hang-thuong-mai/yeu-cau-cho-duyet",
                    json={
                        "quote_token": qt_pend,
                        "khach_ten": "Chị Mai",
                        "khach_sdt": "0901234567",
                        "khach_dia_chi": ctx["dia_chi_chuan"],
                        "conversation_id": str(ctx["conv_a"]),
                    },
                )
                assert r_req_replay.status_code == 200
                assert r_req_replay.json()["idempotent_replay"] is True
                assert r_req_replay.json()["order_id"] == oid_pend

                # Cách lách 1: Gọi thẳng /{oid_pend}/duyet -> 403!
                assert (await client.post(f"/api/don-hang-thuong-mai/{oid_pend}/duyet")).status_code == 403

                # Cách lách 2: Đem chính `qt_pend` của đơn chờ duyệt nhét vào `/xac-nhan-truc-tiep` -> BỊ CHẶN 403!
                r_bypass_qt = await client.post(
                    "/api/don-hang-thuong-mai/xac-nhan-truc-tiep",
                    json={
                        "quote_token": qt_pend,
                        "khach_ten": "Chị Mai",
                        "khach_sdt": "0901234567",
                        "khach_dia_chi": ctx["dia_chi_chuan"],
                        "conversation_id": str(ctx["conv_a"]),
                    },
                )
                assert r_bypass_qt.status_code == 403
                assert r_bypass_qt.json()["detail"]["ma_loi"] == "PERMISSION_DENIED"

                # Chứng minh trên ERPNext: 0 đơn vị SRE nào bị giữ trái phép từ các lần thử duyệt/tái dùng qt_pend!
                ton_sau_chan = await adapter.get_sellable_stock(sku_rv)
                assert ton_sau_chan["reserved_stock"] == ton_truoc_v01["reserved_stock"]

                # Nghiệp vụ mới (đơn giản hóa xác nhận đơn): nhân viên có `don.tao` (không cần `don.duyet`)
                # ĐƯỢC xác nhận đơn hàng mới trực tiếp bằng báo giá mới kể cả khi khách còn đơn chờ duyệt cũ,
                # và KHÔNG có quyền ngoại lệ nhập phí ship thủ công nếu chưa có `don.duyet`/`cau_hinh.sua`.
                r_cfg_tao = await client.get("/api/don-hang-thuong-mai/van-chuyen/cau-hinh-hien-tai")
                assert r_cfg_tao.status_code == 200
                assert r_cfg_tao.json()["co_ngoai_le_phi_thu_cong"] is False

                r_bg_moi = await client.post(
                    "/api/don-hang-thuong-mai/bao-gia",
                    json={"conversation_id": str(ctx["conv_a"]), "items": [{"item_code": sku_rv, "qty": 2}]},
                )
                assert r_bg_moi.status_code == 200, r_bg_moi.text
                qt_moi = r_bg_moi.json()["quote_token"]
                await client.post(
                    f"/api/don-hang-thuong-mai/bao-gia/{qt_moi}/xac-nhan",
                    json={"conversation_id": str(ctx["conv_a"]), "manual_confirmation_note": "Khách xác nhận đơn mới 2 hộp"},
                )
                r_confirm_moi = await client.post(
                    "/api/don-hang-thuong-mai/xac-nhan-truc-tiep",
                    json={
                        "quote_token": qt_moi,
                        "khach_ten": "Chị Mai",
                        "khach_sdt": "0901234567",
                        "khach_dia_chi": ctx["dia_chi_chuan"],
                        "conversation_id": str(ctx["conv_a"]),
                    },
                )
                assert r_confirm_moi.status_code == 200, r_confirm_moi.text
                assert r_confirm_moi.json()["erp_ma_don"]

                current_user = nv_duyet_no_bg
                r_cfg_ql = await client.get("/api/don-hang-thuong-mai/van-chuyen/cau-hinh-hien-tai")
                assert r_cfg_ql.status_code == 200
                assert r_cfg_ql.json()["co_ngoai_le_phi_thu_cong"] is True
                current_user = nv_chi_tao

                # 3. V02: Giả lập duyệt đơn timeout (`504`) bởi người có `don.duyet`, sau đó `nv_chi_tao` cố gọi `/doi-soat-lenh` -> BỊ CHẶN 403!
                async with _FaultInjectionHttpProxy(
                    drop_before_upstream_paths=("confirm_sales_order_atomic",),
                ) as drop_proxy:
                    async with _dung_adapter(goc=drop_proxy.base_url) as drop_adp:
                        monkeypatch.setattr(nha_may, "tao_nguon", lambda: drop_adp)
                        current_user = nv_duyet_no_bg
                        r_ap_504 = await client.post(
                            f"/api/don-hang-thuong-mai/{oid_pend}/duyet",
                            json={"idempotency_key": f"{rv_tag}-ap-to"},
                        )
                        assert r_ap_504.status_code == 504

                monkeypatch.setattr(nha_may, "tao_nguon", lambda: adapter)
                current_user = nv_chi_tao
                r_ds_pend_403 = await client.post(f"/api/don-hang-thuong-mai/{oid_pend}/doi-soat-lenh")
                assert r_ds_pend_403.status_code == 403

                # Người có `don.duyet` đối soát thành công -> chốt Sales Order + giữ 6 SRE!
                current_user = nv_duyet_no_bg
                r_ds_pend_ok = await client.post(f"/api/don-hang-thuong-mai/{oid_pend}/doi-soat-lenh")
                assert r_ds_pend_ok.status_code == 200 and r_ds_pend_ok.json()["ok"] is True

                # Tương tự với `deliver_order`: người có `don.sua` + `don.duyet` nhưng KHÔNG có `van_chuyen.ban_giao` bị chặn 403 khi đối soát bàn giao!
                async with _FaultInjectionHttpProxy(
                    drop_before_upstream_paths=("deliver_order_atomic",),
                ) as drop_proxy2:
                    async with _dung_adapter(goc=drop_proxy2.base_url) as drop_adp2:
                        monkeypatch.setattr(nha_may, "tao_nguon", lambda: drop_adp2)
                        current_user = ctx["nv_a"]  # có van_chuyen.ban_giao
                        r_dlv_504 = await client.post(
                            f"/api/don-hang-thuong-mai/{oid_pend}/xuat-kho-ban-giao",
                            json={
                                "expected_revision": 1,
                                "idempotency_key": f"{rv_tag}-dlv-to",
                                "bang_chung_ban_giao": {"handoff_source": "staff_handover_scan", "handoff_ref": "SCAN-RV-01"},
                            },
                        )
                        assert r_dlv_504.status_code == 504

                monkeypatch.setattr(nha_may, "tao_nguon", lambda: adapter)
                current_user = nv_duyet_no_bg  # thiếu van_chuyen.ban_giao!
                r_ds_dlv_403 = await client.post(f"/api/don-hang-thuong-mai/{oid_pend}/doi-soat-lenh")
                assert r_ds_dlv_403.status_code == 403

                current_user = ctx["nv_a"]
                r_ds_dlv_ok = await client.post(f"/api/don-hang-thuong-mai/{oid_pend}/doi-soat-lenh")
                assert r_ds_dlv_ok.status_code == 200 and r_ds_dlv_ok.json()["ok"] is True

                # 4. V05: Kiểm chứng liên kết `carrier_waybill_ref` khi thu COD thủ công trên đơn có vận đơn & chống ghi trùng cùng mã vận đơn!
                async with pool.acquire() as conn:
                    await conn.execute(
                        "UPDATE orders SET ma_van_don = 'GHN-V05-WB01', trang_thai_van_chuyen = 'giao_thanh_cong' WHERE id = $1",
                        UUID(oid_clean),
                    )
                current_user = nv_duyet_no_bg
                r_cod1 = await client.post(
                    f"/api/don-hang-thuong-mai/{oid_clean}/thanh-toan",
                    json={
                        "idempotency_key": f"{rv_tag}-cod-1",
                        "amount_vnd": 100_000,
                        "payment_method": "cod_manual",
                        "note": "Đối soát COD đợt 1 gắn vận đơn",
                    },
                )
                assert r_cod1.status_code == 200
                # Dù còn 120.000đ chưa thu trên đơn (220k - 100k), ghi nhận trùng cùng `carrier_waybill_ref = GHN-V05-WB01` bị chặn 409!
                r_cod_dup = await client.post(
                    f"/api/don-hang-thuong-mai/{oid_clean}/thanh-toan",
                    json={
                        "idempotency_key": f"{rv_tag}-cod-2",
                        "amount_vnd": 50_000,
                        "payment_method": "cod_manual",
                        "carrier_waybill_ref": "GHN-V05-WB01",
                    },
                )
                assert r_cod_dup.status_code == 409
                assert r_cod_dup.json()["detail"]["ma_loi"] == "COD_WAYBILL_ALREADY_SETTLED"

                r_ledger = await client.get(f"/api/don-hang-thuong-mai/{oid_clean}/thanh-toan")
                assert r_ledger.status_code == 200
                assert "dedup_scope_and_limitations" in r_ledger.json()["cod_handoff_contract"]

                # 5. Xác minh GĐ3 Mục 4: Tài khoản CHỈ có `don.sua` (không có `don.tao`, không có `don.duyet`)
                #    BỊ CHẶN 403 trên toàn bộ luồng tạo/xác nhận báo giá đơn mới, tạo đơn chờ duyệt và xác nhận trực tiếp!
                nv_chi_sua = nguoi_thu("don.doc", "don.sua", "hoi_thoai.doc", id=nv_a_uid, ten="nv_chi_sua")
                current_user = nv_chi_tao
                r_bg_new_for_sua = await client.post(
                    "/api/don-hang-thuong-mai/bao-gia",
                    json={"conversation_id": str(conv_clean), "items": [{"item_code": sku_rv, "qty": 1}]},
                )
                assert r_bg_new_for_sua.status_code == 200
                qt_new_for_sua = r_bg_new_for_sua.json()["quote_token"]

                current_user = nv_chi_sua
                r_sua_bg_new = await client.post(
                    "/api/don-hang-thuong-mai/bao-gia",
                    json={"conversation_id": str(conv_clean), "items": [{"item_code": sku_rv, "qty": 1}]},
                )
                assert r_sua_bg_new.status_code == 403

                r_sua_cf_new = await client.post(
                    f"/api/don-hang-thuong-mai/bao-gia/{qt_new_for_sua}/xac-nhan",
                    json={"conversation_id": str(conv_clean), "manual_confirmation_note": "Thử xác nhận báo giá mới bằng don.sua"},
                )
                assert r_sua_cf_new.status_code == 403

                current_user = nv_chi_tao
                r_cf_ok_tao = await client.post(
                    f"/api/don-hang-thuong-mai/bao-gia/{qt_new_for_sua}/xac-nhan",
                    json={"conversation_id": str(conv_clean), "manual_confirmation_note": "Nhân viên bán hàng xác nhận báo giá"},
                )
                assert r_cf_ok_tao.status_code == 200

                current_user = nv_chi_sua
                r_sua_pend_403 = await client.post(
                    "/api/don-hang-thuong-mai/yeu-cau-cho-duyet",
                    json={
                        "quote_token": qt_new_for_sua,
                        "khach_ten": "Chị Lan",
                        "khach_sdt": "0908889991",
                        "khach_dia_chi": ctx["dia_chi_chuan"],
                        "conversation_id": str(conv_clean),
                    },
                )
                assert r_sua_pend_403.status_code == 403

                r_sua_dir_403 = await client.post(
                    "/api/don-hang-thuong-mai/xac-nhan-truc-tiep",
                    json={
                        "quote_token": qt_new_for_sua,
                        "khach_ten": "Chị Lan",
                        "khach_sdt": "0908889991",
                        "khach_dia_chi": ctx["dia_chi_chuan"],
                        "conversation_id": str(conv_clean),
                    },
                )
                assert r_sua_dir_403.status_code == 403

    _chay(_run())
