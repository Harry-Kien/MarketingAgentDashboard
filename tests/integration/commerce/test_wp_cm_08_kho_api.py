"""
Bộ kiểm thử tích hợp thực tế cho WP-CM-08 Giai đoạn 1 — Module Quản lý Kho (`/api/kho-quan-tri/*`).

Môi trường chạy bắt buộc (cô lập 100% khỏi production):
- PostgreSQL kiểm thử: CSDL tạm `kt_wppe07a_*` trên `127.0.0.1:5433` (`0` chạm `marketing_agent`).
- ERPNext sandbox: `http://127.0.0.1:8081` (`site=poc.kiemthu.local`, Docker `erpnext-kiemthu`),
  đi qua chốt cô lập 5 lớp `assert_poc_isolation` (`0` chạm `:8080`).

Phạm vi kiểm chứng (`TK-01`, `TK-02`, `TK-03`, `TK-04`, `TK-06`, `TK-11`, `D-INV-01..05`):
1. `test_k01`: Tồn kho 3 chỉ số, 4 thẻ KPI tính trên toàn tập tại `WH_MAIN`, tách `chua_co_bin` vs `0`,
   tách `so_sku_chua_co_gia` (không mặc định `0đ`), loại trừ `WH_DAMAGED`, tìm kiếm/lọc/phân trang.
2. `test_k02`: Nhập kho nguyên tử nhiều SKU, định giá vốn có căn cứ (`D-INV-05`), cấm fallback `50.000đ`/giá bán,
   giá vốn `0đ` có kiểm toán, và rollback toàn bộ phiếu khi 1 dòng lỗi.
3. `test_k03`: Kiểm kê kho 3 nhánh, `delta == 0` (`0` chứng từ kho nhưng lưu `stocktake_evidences`),
   `409 Stock Hold` đã commit bền vững (`tx_committed=True`), nhập bổ sung không tự mở khóa.
4. `test_k04`: RBAC (`kho.doc`, `kho.sua`, `kho.mo_khoa`, AI `403`), chặn nhập tay `counted_qty` khi mở khóa,
   chặn `409 STALE_STOCKTAKE_EVIDENCE` dưới khóa giao dịch khi phát sinh `SLE` mới sau kiểm kê, và mở khóa hợp lệ.
5. `test_k05`: Sổ biến động `SLE` đủ 4 loại (`nhap_kho`, `kiem_ke`, `xuat_ban_giao`, `nhap_hang_hoan`),
   `ton_truoc + thay_doi == ton_sau`, chống bịa tác nhân/lý do, phục hồi timeout qua `lookup_idempotency` và đua đồng thời.
"""
from __future__ import annotations

import asyncio
import os
from pathlib import Path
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
from poc_client import COMPANY, PL_RETAIL  # noqa: E402
from tests.integration.commerce.test_commerce_durable_command_va_quote import (  # noqa: E402
    WH_MAIN,
    _call_poc,
    _chay,
    _dung_adapter,
    _dung_boi_canh_hoi_thoai,
    _FaultInjectionHttpProxy,
    _phien_kiem_thu,
    _tao_sku_kiemthu,
    _them_tin_khach,
    moi_truong_module,
)

from agent.api.commerce import kho_quan_tri as api_kho  # noqa: E402
# Gói `agent.commerce` không còn là barrel (cấu trúc v21): mỗi tên nhập từ
# đúng module định nghĩa nó.
from agent.commerce.kho_bien_dong import truy_van_so_bien_dong_kho  # noqa: E402
from agent.commerce.kho_kiem_ke import (  # noqa: E402
    kiem_ke_kho_co_bang_chung,
    mo_khoa_ton_kho_co_kiem_soat,
)
from agent.commerce.kho_nhap import (  # noqa: E402
    doi_soat_lenh_kho,
    nhap_kho_nguyen_tu,
)
from agent.commerce.kho_ton import (  # noqa: E402
    lay_bo_chon_kho,
    lay_chi_tiet_ton_kho_sku,
    lay_danh_sach_ton_kho,
)
from agent.commerce.nen_giao_dich import LoiNghiepVuThuongMai  # noqa: E402
from agent.commerce.service import (  # noqa: E402
    ban_giao_xuat_kho,
    duyet_va_xac_nhan_don,
    gan_bang_chung_xac_nhan_khach,
    tao_bao_gia_song,
)

KHO_TAG = f"WPCM08K-{int(time.time()) % 100000}-{uuid4().hex[:4].upper()}"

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


def _tao_sku_tuy_chon(
    poc: Any,
    sku: str,
    *,
    item_group: str = "All Item Groups",
    price_vnd: int | None = None,
    valuation_rate: float | None = None,
    initial_qty: int = 0,
    initial_cost: float = 40_000,
    disabled: int = 0,
) -> str:
    doc_payload: dict[str, Any] = {
        "item_code": sku,
        "item_name": f"SP Kho {sku}",
        "item_group": item_group,
        "stock_uom": "Nos",
        "is_stock_item": 1,
        "is_sales_item": 1,
        "disabled": disabled,
    }
    if valuation_rate is not None:
        doc_payload["valuation_rate"] = valuation_rate
    st_it, _, _ = poc.create_doc("Item", doc_payload)
    assert st_it in (200, 201), f"Tạo SKU {sku} lỗi: {st_it}"

    if price_vnd is not None:
        st_pr, pr_res = _call_poc(
            poc,
            "cskh_commerce.api.set_item_price_atomic",
            {"item_code": sku, "price_list": PL_RETAIL, "price_list_rate": price_vnd, "currency": "VND"},
        )
        assert st_pr == 200 and pr_res["ok"] is True

    if initial_qty > 0:
        st_se, se_res = _call_poc(
            poc,
            "cskh_commerce.inventory_rpc.post_stock_entry_atomic",
            {
                "idempotency_key": f"seed-{sku}",
                "stock_entry_type": "Material Receipt",
                "company": COMPANY,
                "items": [{"item_code": sku, "t_warehouse": WH_MAIN, "qty": initial_qty, "basic_rate": initial_cost}],
            },
        )
        assert st_se == 200 and se_res["ok"] is True
    return sku


def test_k01_danh_sach_ton_kho_3_chi_so_4_kpi_toan_tap_va_phan_trang(
    moi_truong_module: dict[str, Any],
) -> None:
    """Kiểm chứng TK-01, TK-02: 3 chỉ số tồn, 4 thẻ KPI trên toàn tập WH_MAIN, tách chưa có Bin/giá và loại trừ WH_DAMAGED."""

    async def _run() -> None:
        poc = moi_truong_module["api"]
        sku_con = _tao_sku_tuy_chon(poc, f"{KHO_TAG}-CON", price_vnd=150_000, initial_qty=10)
        sku_het = _tao_sku_tuy_chon(poc, f"{KHO_TAG}-HET", price_vnd=100_000, initial_qty=2)
        sku_no_bin = _tao_sku_tuy_chon(poc, f"{KHO_TAG}-NOBIN", price_vnd=90_000, initial_qty=0)
        sku_no_price = _tao_sku_tuy_chon(poc, f"{KHO_TAG}-NOPRICE", price_vnd=None, initial_qty=5)

        async with _phien_kiem_thu(moi_truong_module) as (pool, adapter):
            ctx = await _dung_boi_canh_pg(pool)
            nv_kho_doc = nguoi_thu("kho.doc", ten="nv_kho_doc")

            # Tạo đơn giữ hết 2/2 đơn vị của sku_het và 3/10 đơn vị của sku_con
            qt_token, _ = await _tao_va_xac_nhan_bg(
                pool,
                ctx,
                adapter,
                items=[
                    {"item_code": sku_con, "qty": 3},
                    {"item_code": sku_het, "qty": 2},
                ],
            )
            don_cf = await duyet_va_xac_nhan_don(
                quote_token=qt_token,
                khach_ten="Chị Lan",
                khach_sdt="0901234567",
                khach_dia_chi=ctx["dia_chi_chuan"],
                caller_type="staff",
                nguoi_thuc_hien=ctx["nv_a"],
                adapter=adapter,
            )
            assert don_cf["ok"] is True

            # Tạo 1 đơn khác bàn giao và nhập hoàn hỏng vào WH_DAMAGED để xác minh WH_DAMAGED bị loại khỏi KPI tồn bán được
            sku_dmg = _tao_sku_tuy_chon(poc, f"{KHO_TAG}-DMG", price_vnd=200_000, initial_qty=4)
            qt_dmg, _ = await _tao_va_xac_nhan_bg(
                pool,
                ctx,
                adapter,
                items=[{"item_code": sku_dmg, "qty": 2}],
                noi_dung_xac_nhan="Ok chốt đơn 2 chai giúp chị nhé",
            )
            don_dmg = await duyet_va_xac_nhan_don(
                quote_token=qt_dmg,
                khach_ten="Chị Hương",
                khach_sdt="0902223333",
                khach_dia_chi=ctx["dia_chi_chuan"],
                caller_type="staff",
                nguoi_thuc_hien=ctx["nv_a"],
                adapter=adapter,
            )
            dlv_dmg = await ban_giao_xuat_kho(
                order_id=don_dmg["order_id"],
                expected_revision=1,
                bang_chung_ban_giao={"handoff_source": "staff_handover_scan", "handoff_ref": "SCAN-DMG-01"},
                caller_type="staff",
                nguoi_thuc_hien=ctx["nv_a"],
                adapter=adapter,
            )
            kho_hong = await adapter.lay_kho_hang_hong()
            ret_res = await adapter.return_goods_atomic(
                {
                    "idempotency_key": f"{KHO_TAG}-ret-dmg-1",
                    "cskh_order_id": don_dmg["ma_don"],
                    "original_delivery_note": dlv_dmg["erp_delivery_note"],
                    "inspection_verified": True,
                    "return_lines": [{"item_code": sku_dmg, "qty": 1, "quality_status": "damaged", "target_warehouse": kho_hong}],
                }
            )
            assert ret_res["ok"] is True

            bo_chon = await lay_bo_chon_kho(nguoi_thuc_hien=nv_kho_doc, adapter=adapter)
            wh_map = {w["name"]: w for w in bo_chon["warehouses"]}
            assert wh_map[WH_MAIN]["is_main_sellable"] is True
            assert wh_map[kho_hong]["is_damaged"] is True and wh_map[kho_hong]["read_only"] is True

            # Kiểm tra KPI trên trang 1 phần tử (limit=1) PHẢI KHỚP TUYỆT ĐỐI KPI trên toàn trang (limit=200)
            p1 = await lay_danh_sach_ton_kho(
                tu_khoa=KHO_TAG,
                limit=1,
                offset=0,
                nguoi_thuc_hien=nv_kho_doc,
                adapter=adapter,
            )
            pall = await lay_danh_sach_ton_kho(
                tu_khoa=KHO_TAG,
                limit=50,
                offset=0,
                nguoi_thuc_hien=nv_kho_doc,
                adapter=adapter,
            )
            assert p1["kpis"] == pall["kpis"]
            assert pall["total"] == 5

            by_code = {x["item_code"]: x for x in pall["items"]}
            assert by_code[sku_con]["actual_qty"] == 10
            assert by_code[sku_con]["reserved_stock"] == 3
            assert by_code[sku_con]["available_for_sale"] == 7
            assert by_code[sku_con]["gia_tri_ton_dong_vnd"] == 10 * 150_000

            assert by_code[sku_het]["co_bin"] is True
            assert by_code[sku_het]["actual_qty"] == 2
            assert by_code[sku_het]["reserved_stock"] == 2
            assert by_code[sku_het]["available_for_sale"] == 0

            # Phân biệt rõ chưa phát sinh Bin vs tồn 0
            assert by_code[sku_no_bin]["co_bin"] is False
            assert by_code[sku_no_bin]["actual_qty_bin"] is None
            assert by_code[sku_no_bin]["trang_thai_thuong_mai"] == "chua_co_bin"

            # SKU thiếu giá bán: gia_ban_vnd là None (không mặc định 0đ!), được đếm riêng trong so_sku_chua_co_gia
            assert by_code[sku_no_price]["co_gia"] is False
            assert by_code[sku_no_price]["gia_ban_vnd"] is None
            assert by_code[sku_no_price]["gia_tri_ton_dong_vnd"] is None
            assert pall["kpis"]["so_sku_chua_co_gia"] >= 1
            assert pall["kpis"]["so_sku_co_ton_chua_co_gia"] >= 1

            # Xem sang kho hàng hỏng WH_DAMAGED: dòng có actual_qty=1 nhưng available_for_sale=0, sellable=False,
            # và 4 thẻ KPI tổng quan vẫn giữ nguyên của WH_MAIN (không cộng 200.000đ hàng hỏng!)
            p_damaged = await lay_danh_sach_ton_kho(
                tu_khoa=sku_dmg,
                warehouse=kho_hong,
                limit=20,
                offset=0,
                nguoi_thuc_hien=nv_kho_doc,
                adapter=adapter,
            )
            assert p_damaged["is_damaged_warehouse"] is True
            assert p_damaged["read_only_warehouse"] is True
            assert p_damaged["kpis"] == pall["kpis"]
            dmg_row = p_damaged["items"][0]
            assert dmg_row["actual_qty"] == 1
            assert dmg_row["available_for_sale"] == 0
            assert dmg_row["sellable"] is False
            assert dmg_row["gia_tri_ton_dong_vnd"] is None

            # Lọc theo tình trạng tồn kho `dang_giu_hang` và `chua_co_bin`
            loc_giu = await lay_danh_sach_ton_kho(
                tu_khoa=KHO_TAG,
                tinh_trang_ton=["dang_giu_hang"],
                nguoi_thuc_hien=nv_kho_doc,
                adapter=adapter,
            )
            assert {x["item_code"] for x in loc_giu["items"]} == {sku_con, sku_het}

            loc_nobin = await lay_danh_sach_ton_kho(
                tu_khoa=KHO_TAG,
                tinh_trang_ton=["chua_co_bin"],
                nguoi_thuc_hien=nv_kho_doc,
                adapter=adapter,
            )
            assert [x["item_code"] for x in loc_nobin["items"]] == [sku_no_bin]

    _chay(_run())


def test_k02_nhap_kho_nhieu_sku_nguyen_tu_dinh_gia_can_cu_va_rollback(
    moi_truong_module: dict[str, Any],
) -> None:
    """Kiểm chứng TK-04, D-INV-02, D-INV-05: nhập kho nhiều dòng, cấm fallback 50k/giá bán, rollback nguyên tử và zero-val."""

    async def _run() -> None:
        poc = moi_truong_module["api"]
        # SKU 1 chỉ có giá bán lẻ 180.000đ, KHÔNG có Bin/Item valuation_rate và KHÔNG có bảng giá mua!
        sku_only_sell_price = _tao_sku_tuy_chon(poc, f"{KHO_TAG}-SELLONLY", price_vnd=180_000, initial_qty=0)
        # SKU 2 có sẵn Item.valuation_rate = 62.000đ
        sku_grounded = _tao_sku_tuy_chon(
            poc, f"{KHO_TAG}-GROUNDED", price_vnd=160_000, valuation_rate=62_000, initial_qty=3, initial_cost=62_000
        )

        async with _phien_kiem_thu(moi_truong_module) as (_, adapter):
            nv_sua = nguoi_thu("kho.doc", "kho.sua", ten="nv_kho_sua")
            kho_hong = await adapter.lay_kho_hang_hong()

            # 1. Cấm số lượng <= 0, số lẻ, thiếu lý do, nhập vào WH_DAMAGED hoặc giả mạo nhập hàng hoàn
            with pytest.raises(LoiNghiepVuThuongMai) as e_qty:
                await nhap_kho_nguyen_tu(
                    items=[{"item_code": sku_grounded, "qty": 0}],
                    ly_do="Nhập sai SL",
                    idempotency_key=f"{KHO_TAG}-bad-q0",
                    nguoi_thuc_hien=nv_sua,
                    adapter=adapter,
                )
            assert e_qty.value.ma_http == 422 and e_qty.value.ma_loi == "INVALID_STOCK_QTY"

            with pytest.raises(LoiNghiepVuThuongMai) as e_float:
                await nhap_kho_nguyen_tu(
                    items=[{"item_code": sku_grounded, "qty": "2.5"}],  # type: ignore[dict-item]
                    ly_do="Nhập số lẻ",
                    idempotency_key=f"{KHO_TAG}-bad-qfloat",
                    nguoi_thuc_hien=nv_sua,
                    adapter=adapter,
                )
            assert e_float.value.ma_http == 422 and e_float.value.ma_loi == "INVALID_STOCK_QTY"

            with pytest.raises(LoiNghiepVuThuongMai) as e_rsn:
                await nhap_kho_nguyen_tu(
                    items=[{"item_code": sku_grounded, "qty": 2}],
                    ly_do="  ",
                    idempotency_key=f"{KHO_TAG}-bad-rsn",
                    nguoi_thuc_hien=nv_sua,
                    adapter=adapter,
                )
            assert e_rsn.value.ma_http == 422 and e_rsn.value.ma_loi == "RECEIPT_REASON_REQUIRED"

            with pytest.raises(LoiNghiepVuThuongMai) as e_dmg:
                await nhap_kho_nguyen_tu(
                    items=[{"item_code": sku_grounded, "qty": 2}],
                    ly_do="Thử nhập kho hỏng",
                    warehouse=kho_hong,
                    idempotency_key=f"{KHO_TAG}-bad-dmg",
                    nguoi_thuc_hien=nv_sua,
                    adapter=adapter,
                )
            assert e_dmg.value.ma_http == 422

            with pytest.raises(LoiNghiepVuThuongMai) as e_ret:
                await nhap_kho_nguyen_tu(
                    items=[{"item_code": sku_grounded, "qty": 2}],
                    ly_do="Trả hàng trá hình",
                    idempotency_key=f"{KHO_TAG}-bad-ret",
                    nguoi_thuc_hien=nv_sua,
                    raw_args={"is_return_goods": True},
                    adapter=adapter,
                )
            assert e_ret.value.ma_http == 422 and e_ret.value.ma_loi == "RETURN_GOODS_VIA_STOCK_ENTRY_FORBIDDEN"

            # 2. D-INV-05 & Rollback nhiều dòng:
            # Dòng 1 (sku_grounded) hợp lệ, Dòng 2 (sku_only_sell_price) thiếu giá vốn -> Từ chối 422 VALUATION_RATE_REQUIRED
            # (chứng minh không lấy giá bán 180.000đ và không fallback 50.000đ) VÀ tồn sku_grounded vẫn giữ nguyên = 3!
            with pytest.raises(LoiNghiepVuThuongMai) as e_val:
                await nhap_kho_nguyen_tu(
                    items=[
                        {"item_code": sku_grounded, "qty": 4},
                        {"item_code": sku_only_sell_price, "qty": 5},
                    ],
                    ly_do="Nhập lô hàng tháng 12",
                    idempotency_key=f"{KHO_TAG}-multi-rollback",
                    nguoi_thuc_hien=nv_sua,
                    adapter=adapter,
                )
            assert e_val.value.ma_http == 422
            assert e_val.value.ma_loi == "VALUATION_RATE_REQUIRED"

            st_after_rb = await adapter.get_sellable_stock(sku_grounded)
            assert st_after_rb["actual_qty"] == 3.0
            assert await adapter.doc_bin_chi_tiet(sku_only_sell_price) is None

            # 3. Nhập thành công nguyên tử nhiều dòng khi cung cấp unit_cost_vnd tường minh cho SKU chưa có giá vốn
            kq_ok = await nhap_kho_nguyen_tu(
                items=[
                    {"item_code": sku_grounded, "qty": 4},
                    {"item_code": sku_only_sell_price, "qty": 5, "unit_cost_vnd": 75_000},
                ],
                ly_do="Nhập lô PO-2026-1207 NCC chính hãng",
                idempotency_key=f"{KHO_TAG}-multi-ok",
                nguoi_thuc_hien=nv_sua,
                adapter=adapter,
            )
            assert kq_ok["ok"] is True and kq_ok["stock_entry"]
            assert (await adapter.get_sellable_stock(sku_grounded))["actual_qty"] == 7.0
            assert (await adapter.get_sellable_stock(sku_only_sell_price))["actual_qty"] == 5.0

            # Replay cùng idempotency_key trả kết quả cũ, 0 cộng tồn lần 2
            kq_replay = await nhap_kho_nguyen_tu(
                items=[
                    {"item_code": sku_grounded, "qty": 4},
                    {"item_code": sku_only_sell_price, "qty": 5, "unit_cost_vnd": 75_000},
                ],
                ly_do="Nhập lô PO-2026-1207 NCC chính hãng",
                idempotency_key=f"{KHO_TAG}-multi-ok",
                nguoi_thuc_hien=nv_sua,
                adapter=adapter,
            )
            assert kq_replay["idempotent_replay"] is True
            assert kq_replay["stock_entry"] == kq_ok["stock_entry"]
            assert (await adapter.get_sellable_stock(sku_only_sell_price))["actual_qty"] == 5.0

            # 4. Nhập giá vốn 0đ: không có lý do -> 422; có allow_zero_valuation + lý do >= 5 ký tự -> 200 OK có kiểm toán
            sku_sample = _tao_sku_tuy_chon(poc, f"{KHO_TAG}-SAMPLE0", price_vnd=50_000, initial_qty=0)
            with pytest.raises(LoiNghiepVuThuongMai) as e_z0:
                await nhap_kho_nguyen_tu(
                    items=[{"item_code": sku_sample, "qty": 3, "unit_cost_vnd": 0}],
                    ly_do="Nhập hàng tặng kèm",
                    idempotency_key=f"{KHO_TAG}-z0-fail",
                    nguoi_thuc_hien=nv_sua,
                    adapter=adapter,
                )
            assert e_z0.value.ma_http == 422 and e_z0.value.ma_loi == "ZERO_VALUATION_REQUIRES_REASON"

            kq_z0_ok = await nhap_kho_nguyen_tu(
                items=[
                    {
                        "item_code": sku_sample,
                        "qty": 3,
                        "allow_zero_valuation": True,
                        "zero_valuation_reason": "Hàng mẫu tặng kèm từ nhà cung cấp Hàn Quốc",
                    }
                ],
                ly_do="Nhập hàng mẫu khuyến mãi lô 12",
                idempotency_key=f"{KHO_TAG}-z0-ok",
                nguoi_thuc_hien=nv_sua,
                adapter=adapter,
            )
            assert kq_z0_ok["ok"] is True
            assert kq_z0_ok["valuation_details"][0]["valuation_source"] == "explicit_zero_valuation"
            assert (await adapter.get_sellable_stock(sku_sample))["actual_qty"] == 3.0

    _chay(_run())


def test_k03_kiem_ke_3_nhanh_delta_khong_va_stock_hold_da_commit(
    moi_truong_module: dict[str, Any],
) -> None:
    """Kiểm chứng TK-06: 3 nhánh kiểm kê, delta == 0 không sinh voucher nhưng lưu bằng chứng, và 409 Stock Hold bền vững."""

    async def _run() -> None:
        poc = moi_truong_module["api"]
        sku_a = _tao_sku_kiemthu(poc, f"{KHO_TAG}-STA", price_vnd=120_000, initial_qty=8)
        sku_bc = _tao_sku_kiemthu(poc, f"{KHO_TAG}-STBC", price_vnd=140_000, initial_qty=6)

        async with _phien_kiem_thu(moi_truong_module) as (pool, adapter):
            ctx = await _dung_boi_canh_pg(pool)
            nv_sua = nguoi_thu("kho.doc", "kho.sua", ten="nv_kiem_ke")

            # 1. Nhánh A (SRE == 0): kiểm kê điều chỉnh 8 -> 6 sinh Stock Reconciliation; sau đó kiểm đếm 6 -> 6 (delta == 0)
            kk_a1 = await kiem_ke_kho_co_bang_chung(
                item_code=sku_a,
                counted_qty=6,
                ly_do="Kiểm kê định kỳ kệ A1",
                idempotency_key=f"{KHO_TAG}-kka1",
                nguoi_thuc_hien=nv_sua,
                adapter=adapter,
            )
            assert kk_a1["ok"] is True
            assert kk_a1["branch"] == "stock_reconciliation_native"
            assert kk_a1["movement_voucher_created"] is True
            assert kk_a1["erp_doc_type"] == "Stock Reconciliation"
            assert kk_a1["stocktake_evidence_ref"].startswith("ste_")

            kk_a_zero = await kiem_ke_kho_co_bang_chung(
                item_code=sku_a,
                counted_qty=6,
                ly_do="Kiểm đếm xác nhận khớp 6 chai",
                idempotency_key=f"{KHO_TAG}-kka-zero",
                nguoi_thuc_hien=nv_sua,
                adapter=adapter,
            )
            assert kk_a_zero["ok"] is True
            assert kk_a_zero["delta_qty"] == 0
            assert kk_a_zero["movement_voucher_created"] is False
            assert kk_a_zero["erp_doc_name"] is None
            assert kk_a_zero["stocktake_evidence_ref"] != kk_a1["stocktake_evidence_ref"]

            # 2. Giữ 4 đơn vị trên sku_bc để kiểm chứng Nhánh B (counted >= SRE) & Nhánh C (counted < SRE)
            qt_bc, _ = await _tao_va_xac_nhan_bg(
                pool,
                ctx,
                adapter,
                items=[{"item_code": sku_bc, "qty": 4}],
            )
            don_bc = await duyet_va_xac_nhan_don(
                quote_token=qt_bc,
                khach_ten="Anh Minh",
                khach_sdt="0908889999",
                khach_dia_chi=ctx["dia_chi_chuan"],
                caller_type="staff",
                nguoi_thuc_hien=ctx["nv_a"],
                adapter=adapter,
            )
            assert don_bc["ok"] is True

            # Nhánh B: counted_qty = 5 >= reserved = 4 -> Stock Entry bù giảm 1 đơn vị
            kk_b = await kiem_ke_kho_co_bang_chung(
                item_code=sku_bc,
                counted_qty=5,
                ly_do="Hao hụt 1 chai mẫu thử nhưng vẫn đủ hàng giữ",
                idempotency_key=f"{KHO_TAG}-kkb",
                nguoi_thuc_hien=nv_sua,
                adapter=adapter,
            )
            assert kk_b["ok"] is True
            assert kk_b["branch"] == "stock_entry_compensating_delta"
            assert kk_b["movement_voucher_created"] is True
            assert kk_b["available_for_sale"] == 1

            # Nhánh C: counted_qty = 2 < reserved = 4 -> HTTP 409 ĐÃ COMMIT Stock Hold bền vững, 0 tự hủy Sales Order!
            kk_c = await kiem_ke_kho_co_bang_chung(
                item_code=sku_bc,
                counted_qty=2,
                ly_do="Phát hiện vỡ 3 chai trong thùng dưới",
                idempotency_key=f"{KHO_TAG}-kkc-hold",
                nguoi_thuc_hien=nv_sua,
                adapter=adapter,
            )
            assert kk_c["ok"] is False
            assert kk_c["http_status"] == 409
            assert kk_c["ma_loi"] == "STOCKTAKE_BELOW_RESERVED_HOLD_APPLIED"
            assert kk_c["tx_committed"] is True and kk_c["tx_rolled_back"] is False
            assert kk_c["hold_active"] is True
            assert kk_c["orders_auto_cancelled"] is False

            # Chi tiết SKU hiển thị đầy đủ Stock Hold + sự kiện chênh lệch + đơn đang giữ SRE
            ct_sku = await lay_chi_tiet_ton_kho_sku(sku_bc, nguoi_thuc_hien=nv_sua, adapter=adapter)
            assert ct_sku["main_warehouse_stock"]["hold_active"] is True
            assert ct_sku["main_warehouse_stock"]["available_for_sale"] == 0
            assert ct_sku["stock_hold_detail"] is not None
            assert ct_sku["stock_hold_detail"]["shortage"] == 2.0
            assert ct_sku["active_reservations"][0]["cskh_order"]["ma_don"] == don_bc["ma_don"]
            # Bằng chứng cũ trước khi phát sinh Stock Hold đã bị đánh dấu hết hiệu lực (`superseded`)
            assert ct_sku["latest_valid_stocktake_evidence"] is None

            # Nhập kho bổ sung +3 đơn vị (actual: 5 -> 8 >= reserved 4) KHÔNG TỰ MỞ KHÓA Stock Hold!
            nhap_bu = await nhap_kho_nguyen_tu(
                items=[{"item_code": sku_bc, "qty": 3}],
                ly_do="Nhập bù lô hàng thiếu để xử lý Stock Hold",
                idempotency_key=f"{KHO_TAG}-nhap-bu-hold",
                nguoi_thuc_hien=nv_sua,
                adapter=adapter,
            )
            assert nhap_bu["ok"] is True
            assert nhap_bu["bins"][0]["actual_qty"] == 8.0
            assert nhap_bu["bins"][0]["hold_active"] is True
            assert (await adapter.get_sellable_stock(sku_bc))["hold_active"] is True

    _chay(_run())


def test_k04_mo_khoa_ton_kho_rbac_bang_chung_va_stale_evidence_duoi_khoa(
    moi_truong_module: dict[str, Any],
) -> None:
    """Kiểm chứng Mục 4.4 & 6: RBAC kho.mo_khoa, cấm nhập tay counted_qty, chặn STALE_STOCKTAKE_EVIDENCE dưới khóa và mở khóa."""

    async def _run() -> None:
        poc = moi_truong_module["api"]
        sku_ul = _tao_sku_kiemthu(poc, f"{KHO_TAG}-UNLOCK", price_vnd=130_000, initial_qty=5)

        async with _phien_kiem_thu(moi_truong_module) as (pool, adapter):
            ctx = await _dung_boi_canh_pg(pool)
            nv_chi_doc = nguoi_thu("kho.doc", ten="nv_chi_doc")
            nv_kho_sua = nguoi_thu("kho.doc", "kho.sua", ten="nv_kho_sua")
            quan_ly_mo_khoa = nguoi_thu("kho.doc", "kho.sua", "kho.mo_khoa", ten="ql_kho")

            # 1. RBAC fail-closed: kho.doc không được nhập/kiểm kê; AI bị chặn 403 trên mọi thao tác ghi kho
            with pytest.raises(LoiNghiepVuThuongMai) as e_doc:
                await nhap_kho_nguyen_tu(
                    items=[{"item_code": sku_ul, "qty": 1}],
                    ly_do="Thử trái quyền",
                    idempotency_key=f"{KHO_TAG}-rbac-doc",
                    nguoi_thuc_hien=nv_chi_doc,
                    adapter=adapter,
                )
            assert e_doc.value.ma_http == 403

            for fn_ai in (
                lambda: nhap_kho_nguyen_tu(
                    items=[{"item_code": sku_ul, "qty": 1}],
                    ly_do="AI thử nhập",
                    idempotency_key=f"{KHO_TAG}-ai-1",
                    caller_type="ai_tool",
                    adapter=adapter,
                ),
                lambda: kiem_ke_kho_co_bang_chung(
                    item_code=sku_ul,
                    counted_qty=5,
                    ly_do="AI thử kiểm kê",
                    idempotency_key=f"{KHO_TAG}-ai-2",
                    caller_type="ai_tool",
                    adapter=adapter,
                ),
                lambda: mo_khoa_ton_kho_co_kiem_soat(
                    item_code=sku_ul,
                    stocktake_evidence_ref="ste_fake",
                    ly_do="AI thử mở khóa",
                    idempotency_key=f"{KHO_TAG}-ai-3",
                    caller_type="ai_tool",
                    adapter=adapter,
                ),
            ):
                with pytest.raises(LoiNghiepVuThuongMai) as e_ai:
                    await fn_ai()
                assert e_ai.value.ma_http == 403

            # 2. Dựng tình huống Stock Hold thật: giữ 4/5 đơn vị -> kiểm kê đếm được 2 -> bật Stock Hold
            qt_ul, _ = await _tao_va_xac_nhan_bg(pool, ctx, adapter, items=[{"item_code": sku_ul, "qty": 4}])
            await duyet_va_xac_nhan_don(
                quote_token=qt_ul,
                khach_ten="Chị Ngọc",
                khach_sdt="0905556666",
                khach_dia_chi=ctx["dia_chi_chuan"],
                caller_type="staff",
                nguoi_thuc_hien=ctx["nv_a"],
                adapter=adapter,
            )
            hold_res = await kiem_ke_kho_co_bang_chung(
                item_code=sku_ul,
                counted_qty=2,
                ly_do="Kiểm đếm phát hiện thiếu 2 sản phẩm",
                idempotency_key=f"{KHO_TAG}-trigger-hold",
                nguoi_thuc_hien=nv_kho_sua,
                adapter=adapter,
            )
            assert hold_res["hold_active"] is True

            # Nhập thêm +2 để khôi phục actual_qty: 5 + 2 = 7 (hoặc đếm thực tế = 7 >= reserved 4)
            # Sau đó kiểm kê xác nhận thực tế = 6 (>= reserved 4) -> sinh bằng chứng ev_ref_1
            kk_fix1 = await kiem_ke_kho_co_bang_chung(
                item_code=sku_ul,
                counted_qty=6,
                ly_do="Đã tìm thấy lại 4 chai ở khu vực đóng gói phụ",
                idempotency_key=f"{KHO_TAG}-kk-fix1",
                nguoi_thuc_hien=nv_kho_sua,
                adapter=adapter,
            )
            assert kk_fix1["ok"] is True
            ev_ref_1 = kk_fix1["stocktake_evidence_ref"]

            # 3. Nhân viên chỉ có `kho.sua` (không có `kho.mo_khoa`) cố mở khóa -> 403!
            with pytest.raises(LoiNghiepVuThuongMai) as e_no_unlock_perm:
                await mo_khoa_ton_kho_co_kiem_soat(
                    item_code=sku_ul,
                    stocktake_evidence_ref=ev_ref_1,
                    ly_do="Nhân viên kho tự xin mở khóa",
                    idempotency_key=f"{KHO_TAG}-no-perm-ul",
                    nguoi_thuc_hien=nv_kho_sua,
                    adapter=adapter,
                )
            assert e_no_unlock_perm.value.ma_http == 403

            # 4. Cấm truyền trực tiếp counted_qty trên API mở khóa -> 422 DIRECT_COUNTED_QTY_ON_UNLOCK_FORBIDDEN
            with pytest.raises(HTTPException) as e_manual_cnt:
                await api_kho.api_mo_khoa_ton_kho(
                    body={
                        "idempotency_key": f"{KHO_TAG}-manual-cnt",
                        "item_code": sku_ul,
                        "stocktake_evidence_ref": ev_ref_1,
                        "counted_qty": 6,
                        "ly_do": "Cố truyền tay counted_qty",
                    },
                    nguoi=quan_ly_mo_khoa,
                )
            assert e_manual_cnt.value.status_code == 422
            assert e_manual_cnt.value.detail["ma_loi"] == "DIRECT_COUNTED_QTY_ON_UNLOCK_FORBIDDEN"

            # 5. CHỐT STALE EVIDENCE DƯỚI KHÓA: Phát sinh thêm 1 phiếu nhập kho (+1 -> SLE mới) sau khi lập ev_ref_1!
            await nhap_kho_nguyen_tu(
                items=[{"item_code": sku_ul, "qty": 1}],
                ly_do="Nhập thêm 1 chai lẻ sau lúc kiểm kê",
                idempotency_key=f"{KHO_TAG}-make-stale",
                nguoi_thuc_hien=nv_kho_sua,
                adapter=adapter,
            )

            # Cố mở khóa bằng ev_ref_1 cũ -> ERPNext phát hiện SLE đã đổi dưới lock_bins_and_holds -> 409 STALE_STOCKTAKE_EVIDENCE!
            with pytest.raises(LoiNghiepVuThuongMai) as e_stale:
                await mo_khoa_ton_kho_co_kiem_soat(
                    item_code=sku_ul,
                    stocktake_evidence_ref=ev_ref_1,
                    ly_do="Mở khóa bằng bằng chứng cũ trước khi nhập thêm",
                    idempotency_key=f"{KHO_TAG}-stale-attempt",
                    nguoi_thuc_hien=quan_ly_mo_khoa,
                    adapter=adapter,
                )
            assert e_stale.value.ma_http == 409
            assert e_stale.value.ma_loi == "STALE_STOCKTAKE_EVIDENCE"
            assert (await adapter.get_sellable_stock(sku_ul))["hold_active"] is True

            # 6. Thực hiện kiểm kê xác nhận lại (delta == 0 tại mức 7) -> sinh ev_ref_2 tươi -> mở khóa thành công!
            kk_fix2 = await kiem_ke_kho_co_bang_chung(
                item_code=sku_ul,
                counted_qty=7,
                ly_do="Kiểm đếm xác nhận lại đúng 7 chai thực tế trên kệ",
                idempotency_key=f"{KHO_TAG}-kk-fix2",
                nguoi_thuc_hien=nv_kho_sua,
                adapter=adapter,
            )
            assert kk_fix2["ok"] is True and kk_fix2["movement_voucher_created"] is False
            ev_ref_2 = kk_fix2["stocktake_evidence_ref"]

            ul_ok = await mo_khoa_ton_kho_co_kiem_soat(
                item_code=sku_ul,
                stocktake_evidence_ref=ev_ref_2,
                ly_do="Đã đối chiếu biên bản kiểm kê xác nhận đủ 7 chai, mở bán lại",
                idempotency_key=f"{KHO_TAG}-ul-ok",
                nguoi_thuc_hien=quan_ly_mo_khoa,
                adapter=adapter,
            )
            assert ul_ok["ok"] is True
            assert ul_ok["hold_status"] == "RELEASED"
            assert ul_ok["available_for_sale"] == 3  # 7 actual - 4 reserved = 3

            live_st = await adapter.get_sellable_stock(sku_ul)
            assert live_st["hold_active"] is False and live_st["available_for_sale"] == 3.0

    _chay(_run())


def test_k05_so_bien_dong_sle_du_4_loai_chong_bia_du_lieu_va_phuc_hoi_timeout(
    moi_truong_module: dict[str, Any],
) -> None:
    """Kiểm chứng TK-11, D-INV-03 & Mục 8.3: SLE đủ 4 loại, chống bịa actor/lý do, phục hồi timeout và đua đồng thời."""

    async def _run() -> None:
        poc = moi_truong_module["api"]
        # Seed trực tiếp 10 đơn vị từ ERP (không qua CSKH command) để kiểm tra quy tắc chống bịa tác nhân CSKH
        sku_sle = _tao_sku_kiemthu(poc, f"{KHO_TAG}-SLE", price_vnd=110_000, initial_qty=10)

        async with _phien_kiem_thu(moi_truong_module) as (pool, adapter):
            ctx = await _dung_boi_canh_pg(pool)
            nv_sua = nguoi_thu("kho.doc", "kho.sua", ten="thu_kho_linh")

            # (1) Nhập kho qua CSKH (+4 -> 14)
            await nhap_kho_nguyen_tu(
                items=[{"item_code": sku_sle, "qty": 4}],
                ly_do="Nhập thêm lô SLE-01",
                idempotency_key=f"{KHO_TAG}-sle-nhap",
                nguoi_thuc_hien=nv_sua,
                adapter=adapter,
            )
            # (2) Kiểm kê qua CSKH (14 -> 12, delta = -2)
            await kiem_ke_kho_co_bang_chung(
                item_code=sku_sle,
                counted_qty=12,
                ly_do="Kiểm kê điều chỉnh cuối ca",
                idempotency_key=f"{KHO_TAG}-sle-kk",
                nguoi_thuc_hien=nv_sua,
                adapter=adapter,
            )
            # (3) Xuất bàn giao đơn (-3 -> 9) và (4) Nhập hàng hoàn đạt chuẩn (+1 -> 10)
            qt_sle, _ = await _tao_va_xac_nhan_bg(pool, ctx, adapter, items=[{"item_code": sku_sle, "qty": 3}])
            don_sle = await duyet_va_xac_nhan_don(
                quote_token=qt_sle,
                khach_ten="Anh Tuấn",
                khach_sdt="0907778888",
                khach_dia_chi=ctx["dia_chi_chuan"],
                caller_type="staff",
                nguoi_thuc_hien=ctx["nv_a"],
                adapter=adapter,
            )
            dlv_sle = await ban_giao_xuat_kho(
                order_id=don_sle["order_id"],
                expected_revision=1,
                bang_chung_ban_giao={"handoff_source": "staff_handover_scan", "handoff_ref": "SCAN-SLE-01"},
                caller_type="staff",
                nguoi_thuc_hien=ctx["nv_a"],
                adapter=adapter,
            )
            await adapter.return_goods_atomic(
                {
                    "idempotency_key": f"{KHO_TAG}-sle-ret",
                    "cskh_order_id": don_sle["ma_don"],
                    "original_delivery_note": dlv_sle["erp_delivery_note"],
                    "inspection_verified": True,
                    "return_lines": [{"item_code": sku_sle, "qty": 1, "quality_status": "good", "target_warehouse": WH_MAIN}],
                }
            )

            so_sle = await truy_van_so_bien_dong_kho(
                item_code=sku_sle,
                limit=20,
                offset=0,
                nguoi_thuc_hien=nv_sua,
                adapter=adapter,
            )
            assert so_sle["total"] == 5
            entries = so_sle["entries"]
            for row in entries:
                assert row["ton_truoc"] + row["thay_doi"] == row["ton_sau"]

            tap_loai = {r["loai_bien_dong"] for r in entries}
            assert {"nhap_kho", "kiem_ke", "xuat_ban_giao", "nhap_hang_hoan"}.issubset(tap_loai)

            # Dòng nhập kho CSKH có đúng actor='thu_kho_linh' và lý do thật
            dong_nhap_cskh = next(r for r in entries if r["ly_do"] == "Nhập thêm lô SLE-01")
            assert dong_nhap_cskh["nguoi_thuc_hien_cskh"] == "thu_kho_linh"
            assert dong_nhap_cskh["nguon_nguoi_thuc_hien"] == "cskh_audit"

            # Dòng xuất bàn giao có đúng mã đơn CSKH
            dong_xuat = next(r for r in entries if r["loai_bien_dong"] == "xuat_ban_giao")
            assert dong_xuat["ma_don"] == don_sle["ma_don"]
            assert dong_xuat["thay_doi"] == -3

            # Dòng seed gốc trên ERPNext (không qua CSKH) KHÔNG bịa tên nhân viên CSKH!
            dong_seed_erp = entries[-1]
            assert dong_seed_erp["nguoi_thuc_hien_cskh"] is None
            assert dong_seed_erp["nguon_nguoi_thuc_hien"] == "erp_owner"

            # Phục hồi an toàn sau mất phản hồi HTTP (Proxy cắt TCP sau khi ERPNext đã commit post_stock_entry_atomic)
            idem_drop = f"{KHO_TAG}-drop-receipt"
            async with _FaultInjectionHttpProxy(
                drop_after_upstream_paths=("post_stock_entry_atomic",)
            ) as proxy:
                async with _dung_adapter(goc=proxy.base_url) as adapter_drop:
                    kq_unk = await nhap_kho_nguyen_tu(
                        items=[{"item_code": sku_sle, "qty": 2}],
                        ly_do="Nhập thử rớt mạng sau commit",
                        idempotency_key=idem_drop,
                        nguoi_thuc_hien=nv_sua,
                        adapter=adapter_drop,
                    )
                    assert kq_unk["ok"] is False
                    assert kq_unk["trang_thai_giao_dich"] == "chua_ro_ket_qua"
                    assert kq_unk["duoc_phep_retry_key_moi"] is False

            # Đối soát lại bằng đúng idempotency_key -> khôi phục từ lookup_idempotency, tồn tăng đúng +2 (10 -> 12), 0 chứng từ trùng!
            kq_rec = await doi_soat_lenh_kho(
                idempotency_key=idem_drop,
                nguoi_thuc_hien=nv_sua,
                adapter=adapter,
            )
            assert kq_rec["ok"] is True
            assert kq_rec["recovery_source"] == "lookup_idempotency"
            assert (await adapter.get_sellable_stock(sku_sle))["actual_qty"] == 12.0

            # Đua đồng thời giữa xác nhận đơn (giữ 3) và kiểm kê điều chỉnh trên cùng SKU -> tuần tự hóa sạch, 0 lệch Bin/SRE!
            qt_race, _ = await _tao_va_xac_nhan_bg(
                pool,
                ctx,
                adapter,
                items=[{"item_code": sku_sle, "qty": 3}],
                noi_dung_xac_nhan="Chốt đơn 3 sản phẩm này cho anh nhé",
            )
            res_order, res_stocktake = await asyncio.gather(
                duyet_va_xac_nhan_don(
                    quote_token=qt_race,
                    khach_ten="Anh Đua",
                    khach_sdt="0909990000",
                    khach_dia_chi=ctx["dia_chi_chuan"],
                    caller_type="staff",
                    nguoi_thuc_hien=ctx["nv_a"],
                    adapter=adapter,
                ),
                kiem_ke_kho_co_bang_chung(
                    item_code=sku_sle,
                    counted_qty=11,
                    ly_do="Kiểm kê đồng thời lúc chốt đơn",
                    idempotency_key=f"{KHO_TAG}-race-kk",
                    nguoi_thuc_hien=nv_sua,
                    adapter=adapter,
                ),
            )
            assert res_order["ok"] is True
            assert res_stocktake["ok"] is True
            doi_soat_bin = await adapter.reconcile_bin_vs_sle_sre(item_prefix=sku_sle)
            assert doi_soat_bin["bin_drifts"] == []
            assert doi_soat_bin["negative_stock_bins"] == []
            assert doi_soat_bin["oversold_bins"] == []

    _chay(_run())


def test_k06_http_router_kho_quan_tri_contract(
    moi_truong_module: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Kiểm chứng trực tiếp tầng HTTP FastAPI `/api/kho-quan-tri/*`: RBAC, StrictInt (chặn bool/float), 200 và 409 Stock Hold."""

    async def _run() -> None:
        from fastapi import FastAPI
        import httpx

        from agent.api.phu_thuoc import nguoi_da_dang_nhap
        from agent.config import settings
        from agent.erp import nha_may

        poc = moi_truong_module["api"]
        sku_http = _tao_sku_kiemthu(poc, f"{KHO_TAG}-HTTP", price_vnd=135_000, initial_qty=5)

        async with _phien_kiem_thu(moi_truong_module) as (pool, adapter):
            ctx = await _dung_boi_canh_pg(pool)

            async def _noop_dong_bo() -> None:
                return None

            monkeypatch.setattr(settings, "erp_loai", "erpnext")
            monkeypatch.setattr(nha_may, "dong_bo_neu_can", _noop_dong_bo)
            monkeypatch.setattr(nha_may, "tao_nguon", lambda: adapter)

            current_user: dict[str, Any] = nguoi_thu("kho.doc", ten="nv_http_doc")
            app_test = FastAPI()
            app_test.include_router(api_kho.router)
            app_test.dependency_overrides[nguoi_da_dang_nhap] = lambda: current_user

            transport = httpx.ASGITransport(app=app_test)
            async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
                # 1. GET /bo-chon & /ton-kho thành công với `kho.doc`; POST /nhap-kho bị chặn 403 bởi Depends(can_quyen("kho.sua"))
                r_bc = await client.get("/api/kho-quan-tri/bo-chon")
                assert r_bc.status_code == 200 and r_bc.json()["ok"] is True

                r_tk = await client.get("/api/kho-quan-tri/ton-kho", params={"q": sku_http})
                assert r_tk.status_code == 200 and r_tk.json()["total"] == 1

                r_403 = await client.post(
                    "/api/kho-quan-tri/nhap-kho",
                    json={"idempotency_key": f"{KHO_TAG}-h403", "ly_do": "Không đủ quyền", "items": [{"item_code": sku_http, "qty": 1}]},
                )
                assert r_403.status_code == 403

                # 2. Nâng quyền sang `kho.sua`: kiểm tra StrictInt chặn boolean/số thực (422) ở ngay cổng Pydantic
                current_user = nguoi_thu("kho.doc", "kho.sua", ten="nv_http_sua")
                for bad_qty in (True, 1.5):
                    r_bad = await client.post(
                        "/api/kho-quan-tri/nhap-kho",
                        json={"idempotency_key": f"{KHO_TAG}-hbad", "ly_do": "Sai kiểu", "items": [{"item_code": sku_http, "qty": bad_qty}]},
                    )
                    assert r_bad.status_code == 422

                # 3. Giữ 4 đơn vị trên sku_http, sau đó gọi HTTP POST /kiem-ke với counted_qty=1 -> HTTP 409 kèm tx_committed=True!
                qt_h, _ = await _tao_va_xac_nhan_bg(pool, ctx, adapter, items=[{"item_code": sku_http, "qty": 4}])
                await duyet_va_xac_nhan_don(
                    quote_token=qt_h,
                    khach_ten="Khách HTTP",
                    khach_sdt="0901122334",
                    khach_dia_chi=ctx["dia_chi_chuan"],
                    caller_type="staff",
                    nguoi_thuc_hien=ctx["nv_a"],
                    adapter=adapter,
                )
                r_hold = await client.post(
                    "/api/kho-quan-tri/kiem-ke",
                    json={
                        "idempotency_key": f"{KHO_TAG}-hhold",
                        "item_code": sku_http,
                        "counted_qty": 1,
                        "ly_do": "Kiểm kê qua HTTP phát hiện thiếu",
                    },
                )
                assert r_hold.status_code == 409
                body_hold = r_hold.json()
                assert body_hold["ma_loi"] == "STOCKTAKE_BELOW_RESERVED_HOLD_APPLIED"
                assert body_hold["tx_committed"] is True and body_hold["hold_active"] is True

                # GET /ton-kho/{item_code} và /bien-dong
                r_ct = await client.get(f"/api/kho-quan-tri/ton-kho/{sku_http}")
                assert r_ct.status_code == 200 and r_ct.json()["main_warehouse_stock"]["hold_active"] is True

                r_bd = await client.get(
                    "/api/kho-quan-tri/bien-dong",
                    params={"item_code": sku_http, "chieu_bien_dong": "tang"},
                )
                assert r_bd.status_code == 200 and r_bd.json()["total"] == 1
                assert r_bd.json()["entries"][0]["thay_doi"] == 5

    _chay(_run())


def test_k07_acceptance_review_v02_v03_v04_v06_v07_kho_hardening(
    moi_truong_module: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Acceptance Review GĐ1 (Kho): V02 phân quyền đối soát vs chỉ đọc, V03 lọc `sap_het` 1..10, V04 valuation kiểm kê, V06 ABA, V07 recovery."""

    async def _run() -> None:
        from fastapi import FastAPI
        import httpx

        from agent.api.commerce import kho_quan_tri as api_kho
        from agent.api.phu_thuoc import nguoi_da_dang_nhap
        from agent.config import settings
        from agent.erp import nha_may

        poc = moi_truong_module["api"]
        rv_tag = f"{KHO_TAG}-RV"

        # Dữ liệu cho V03 (`sap_het`: available_for_sale thuộc 1..10, không Hold, có Bin)
        sku_av0 = _tao_sku_tuy_chon(poc, f"{rv_tag}-AV0", price_vnd=100_000, initial_qty=2, initial_cost=40_000)
        sku_av1 = _tao_sku_tuy_chon(poc, f"{rv_tag}-AV1", price_vnd=100_000, initial_qty=1, initial_cost=40_000)
        sku_av10 = _tao_sku_tuy_chon(poc, f"{rv_tag}-AV10", price_vnd=100_000, initial_qty=10, initial_cost=40_000)
        _tao_sku_tuy_chon(poc, f"{rv_tag}-AV11", price_vnd=100_000, initial_qty=11, initial_cost=40_000)
        _tao_sku_tuy_chon(poc, f"{rv_tag}-NOBIN", price_vnd=100_000, initial_qty=0)

        # Dữ liệu cho V04 (kiểm kê tăng tồn khi chưa có giá vốn lịch sử -> 422 VALUATION_RATE_REQUIRED -> bổ sung valuation_rate)
        sku_noval = _tao_sku_tuy_chon(poc, f"{rv_tag}-NOVAL", price_vnd=150_000, initial_qty=0)
        sku_zeroval = _tao_sku_tuy_chon(poc, f"{rv_tag}-ZEROVAL", price_vnd=120_000, initial_qty=0)

        # Dữ liệu cho V06 ABA & V02 phân quyền đối soát lệnh mở khóa
        sku_aba = _tao_sku_tuy_chon(poc, f"{rv_tag}-ABA", price_vnd=140_000, valuation_rate=50_000, initial_qty=5, initial_cost=50_000)

        async with _phien_kiem_thu(moi_truong_module) as (pool, adapter):
            ctx = await _dung_boi_canh_pg(pool)

            async def _noop_dong_bo() -> None:
                return None

            monkeypatch.setattr(settings, "erp_loai", "erpnext")
            monkeypatch.setattr(nha_may, "dong_bo_neu_can", _noop_dong_bo)
            monkeypatch.setattr(nha_may, "tao_nguon", lambda: adapter)

            # Giữ hết 2 đơn vị của sku_av0 để available_for_sale = 0
            qt_av0, _ = await _tao_va_xac_nhan_bg(pool, ctx, adapter, items=[{"item_code": sku_av0, "qty": 2}])
            await duyet_va_xac_nhan_don(
                quote_token=qt_av0,
                khach_ten="Khách AV0",
                khach_sdt="0901112223",
                khach_dia_chi=ctx["dia_chi_chuan"],
                caller_type="staff",
                nguoi_thuc_hien=ctx["nv_a"],
                adapter=adapter,
            )

            nv_doc = nguoi_thu("kho.doc", ten="nv_rv_doc")
            nv_sua_only = nguoi_thu("kho.doc", "kho.sua", ten="nv_rv_sua")
            nv_mo_khoa = nguoi_thu("kho.doc", "kho.sua", "kho.mo_khoa", ten="nv_rv_mokhoa")

            current_user: dict[str, Any] = nv_doc
            app_test = FastAPI()
            app_test.include_router(api_kho.router)
            app_test.dependency_overrides[nguoi_da_dang_nhap] = lambda: current_user

            transport = httpx.ASGITransport(app=app_test)
            async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
                # --- V03: Lọc `sap_het` (1..10) phía server TRƯỚC phân trang ---
                r_sh_p1 = await client.get(
                    "/api/kho-quan-tri/ton-kho",
                    params={"q": rv_tag, "tinh_trang_ton": ["sap_het"], "limit": 1, "offset": 0},
                )
                r_sh_p2 = await client.get(
                    "/api/kho-quan-tri/ton-kho",
                    params={"q": rv_tag, "tinh_trang_ton": ["sap_het"], "limit": 1, "offset": 1},
                )
                assert r_sh_p1.status_code == 200 and r_sh_p2.status_code == 200
                # Trong nhóm rv_tag hiện có sku_av1 (1), sku_av10 (10), sku_aba (5) -> đúng 3 SKU nằm trong 1..10!
                assert r_sh_p1.json()["total"] == 3
                assert r_sh_p2.json()["total"] == 3
                r_sh_all = await client.get(
                    "/api/kho-quan-tri/ton-kho",
                    params={"q": rv_tag, "tinh_trang_ton": ["sap_het"], "limit": 20, "offset": 0},
                )
                assert {x["item_code"] for x in r_sh_all.json()["items"]} == {sku_av1, sku_av10, sku_aba}

                # --- V04: Form kiểm kê mặc định không gửi valuation_rate -> 422 VALUATION_RATE_REQUIRED có contract rõ ---
                current_user = nv_sua_only
                idem_v04_step1 = f"{rv_tag}-v04-step1"
                r_v04_1 = await client.post(
                    "/api/kho-quan-tri/kiem-ke",
                    json={
                        "idempotency_key": idem_v04_step1,
                        "item_code": sku_noval,
                        "counted_qty": 5,
                        "ly_do": "Kiểm kê phát hiện dư 5 hộp mới chưa có giá vốn",
                    },
                )
                assert r_v04_1.status_code == 422
                det_v04 = r_v04_1.json()["detail"]
                assert det_v04["ma_loi"] == "VALUATION_RATE_REQUIRED"
                assert det_v04["chi_tiet"]["tx_committed"] is False
                assert det_v04["chi_tiet"]["tx_rolled_back"] is True
                assert det_v04["chi_tiet"]["requires_valuation_input"] is True
                assert det_v04["chi_tiet"]["valuation_field"] == "valuation_rate"
                assert det_v04["chi_tiet"]["cho_phep_tao_khoa_moi"] is True
                assert det_v04["chi_tiet"]["current_actual_qty"] == 0
                assert det_v04["chi_tiet"]["counted_qty"] == 5
                assert det_v04["chi_tiet"]["positive_delta_qty"] == 5

                # V07 + V02: Tra cứu chỉ đọc với `kho.doc` xác nhận lệnh step1 đã rolled_back -> cho phép tạo key mới!
                current_user = nv_doc
                r_ro_rej = await client.get(f"/api/kho-quan-tri/lenh/{idem_v04_step1}")
                assert r_ro_rej.status_code == 200
                ro_rej = r_ro_rej.json()
                assert ro_rej["read_only"] is True
                assert ro_rej["outcome_state"] == "rolled_back"
                assert ro_rej["tx_rolled_back"] is True and ro_rej["allow_new_key"] is True
                assert ro_rej["allow_same_key_replay"] is False

                # Bước 2 của V04: UI yêu cầu nhập bổ sung đơn giá nhập và gửi lại với key mới -> 200 OK!
                current_user = nv_sua_only
                r_v04_2 = await client.post(
                    "/api/kho-quan-tri/kiem-ke",
                    json={
                        "idempotency_key": f"{rv_tag}-v04-step2",
                        "item_code": sku_noval,
                        "counted_qty": 5,
                        "valuation_rate": 68_000,
                        "ly_do": "Kiểm kê dư 5 hộp kèm đơn giá vốn xác nhận",
                    },
                )
                assert r_v04_2.status_code == 200
                assert r_v04_2.json()["new_actual_qty"] == 5

                # Cũng xác minh: nếu SKU có lô hàng mẫu 0đ hợp lệ (actual=4, val=0), kiểm kê GIẢM tồn (counted=2) không bắt nhập giá!
                r_nhap_zero = await client.post(
                    "/api/kho-quan-tri/nhap-kho",
                    json={
                        "idempotency_key": f"{rv_tag}-nhap-z",
                        "ly_do": "Nhập hàng mẫu thử nghiệm 0đ",
                        "items": [
                            {
                                "item_code": sku_zeroval,
                                "qty": 4,
                                "allow_zero_valuation": True,
                                "zero_valuation_reason": "Hàng mẫu nhà cung cấp tặng 0đ",
                            }
                        ],
                    },
                )
                assert r_nhap_zero.status_code == 200
                r_kk_dec_zero = await client.post(
                    "/api/kho-quan-tri/kiem-ke",
                    json={
                        "idempotency_key": f"{rv_tag}-kk-dec-z",
                        "item_code": sku_zeroval,
                        "counted_qty": 2,
                        "ly_do": "Kiểm kê giảm từ 4 về 2 hộp mẫu",
                    },
                )
                assert r_kk_dec_zero.status_code == 200 and r_kk_dec_zero.json()["new_actual_qty"] == 2

                # V02: Người chỉ có `kho.sua` (không có `kho.mo_khoa`) đối soát được lệnh nhập kho của mình!
                r_ds_nhap = await client.post(f"/api/kho-quan-tri/lenh/{rv_tag}-nhap-z/doi-soat")
                assert r_ds_nhap.status_code == 200 and r_ds_nhap.json()["ok"] is True

                # --- V06 (ABA) & V02 (chặn `kho.sua` phát lại lệnh mở khóa): ---
                # Giữ 3 đơn vị trên sku_aba -> kiểm kê thiếu counted=1 -> bật Stock Hold!
                qt_aba, _ = await _tao_va_xac_nhan_bg(pool, ctx, adapter, items=[{"item_code": sku_aba, "qty": 3}])
                await duyet_va_xac_nhan_don(
                    quote_token=qt_aba,
                    khach_ten="Khách ABA",
                    khach_sdt="0903334445",
                    khach_dia_chi=ctx["dia_chi_chuan"],
                    caller_type="staff",
                    nguoi_thuc_hien=ctx["nv_a"],
                    adapter=adapter,
                )
                r_aba_hold = await client.post(
                    "/api/kho-quan-tri/kiem-ke",
                    json={
                        "idempotency_key": f"{rv_tag}-aba-hold",
                        "item_code": sku_aba,
                        "counted_qty": 1,
                        "ly_do": "Phát hiện thiếu hàng trên kệ",
                    },
                )
                assert r_aba_hold.status_code == 409

                # Nhập bù +2 (actual: 5 -> 7 >= reserved 3) rồi kiểm kê counted=7 -> tạo bằng chứng `ev_aba` tại actual=7!
                await client.post(
                    "/api/kho-quan-tri/nhap-kho",
                    json={
                        "idempotency_key": f"{rv_tag}-aba-in1",
                        "ly_do": "Nhập bù lô hàng mới",
                        "items": [{"item_code": sku_aba, "qty": 2, "unit_cost_vnd": 50_000}],
                    },
                )
                r_kk_aba1 = await client.post(
                    "/api/kho-quan-tri/kiem-ke",
                    json={
                        "idempotency_key": f"{rv_tag}-aba-kk1",
                        "item_code": sku_aba,
                        "counted_qty": 7,
                        "ly_do": "Kiểm kê xác nhận tồn 7 hộp",
                    },
                )
                assert r_kk_aba1.status_code == 200
                ev_aba = r_kk_aba1.json()["stocktake_evidence_ref"]

                # Gây biến động ABA ngoài bảng PG `stocktake_evidences`: +2 (7 -> 9) rồi giảm ngược -2 về đúng 7 (9 -> 7) trên ERPNext!
                # Tồn thực tế quay về ĐÚNG 7 như lúc chụp `ev_aba`, `reserved_stock` vẫn 3, và PG `stocktake_evidences` vẫn mang status='valid'!
                await adapter.post_stock_entry_atomic(
                    {
                        "idempotency_key": f"{rv_tag}-aba-plus2",
                        "stock_entry_type": "Material Receipt",
                        "company": COMPANY,
                        "items": [{"item_code": sku_aba, "t_warehouse": WH_MAIN, "qty": 2, "basic_rate": 50_000}],
                        "remarks": "Biến động +2 tạo ABA (7 -> 9)",
                    }
                )
                await adapter.reconcile_stock_controlled(
                    {
                        "idempotency_key": f"{rv_tag}-aba-back7",
                        "item_code": sku_aba,
                        "warehouse": WH_MAIN,
                        "company": COMPANY,
                        "counted_qty": 7,
                        "reason": "Điều chỉnh giảm ngược trên ERP về đúng số lượng 7 (9 -> 7, ABA)",
                    }
                )
                st_after_aba = await adapter.get_sellable_stock(sku_aba)
                assert st_after_aba["actual_qty"] == 7.0

                # Dù actual_qty == 7 khớp verified_counted_qty == 7, mở khóa bằng `ev_aba` BẮT BUỘC bị từ chối 409 STALE_STOCKTAKE_EVIDENCE!
                current_user = nv_mo_khoa
                r_unlock_aba = await client.post(
                    "/api/kho-quan-tri/mo-khoa",
                    json={
                        "idempotency_key": f"{rv_tag}-aba-unlock-stale",
                        "item_code": sku_aba,
                        "stocktake_evidence_ref": ev_aba,
                        "ly_do": "Thử mở khóa bằng bằng chứng cũ sau biến động ABA",
                    },
                )
                assert r_unlock_aba.status_code == 409
                assert r_unlock_aba.json()["detail"]["ma_loi"] == "STALE_STOCKTAKE_EVIDENCE"

                # Kiểm kê lại tại 7 hộp sinh `ev_fresh`, sau đó giả lập lệnh mở khóa timeout để kiểm chứng V02!
                current_user = nv_sua_only
                r_kk_fresh = await client.post(
                    "/api/kho-quan-tri/kiem-ke",
                    json={
                        "idempotency_key": f"{rv_tag}-aba-kk-fresh",
                        "item_code": sku_aba,
                        "counted_qty": 7,
                        "ly_do": "Kiểm kê lại sau biến động ABA",
                    },
                )
                assert r_kk_fresh.status_code == 200
                ev_fresh = r_kk_fresh.json()["stocktake_evidence_ref"]

                idem_unlock_timeout = f"{rv_tag}-unlock-to"
                async with _FaultInjectionHttpProxy(
                    drop_before_upstream_paths=("release_stock_hold_controlled",),
                ) as drop_proxy:
                    async with _dung_adapter(goc=drop_proxy.base_url) as drop_adp:
                        monkeypatch.setattr(nha_may, "tao_nguon", lambda: drop_adp)
                        current_user = nv_mo_khoa
                        r_ul_504 = await client.post(
                            "/api/kho-quan-tri/mo-khoa",
                            json={
                                "idempotency_key": idem_unlock_timeout,
                                "item_code": sku_aba,
                                "stocktake_evidence_ref": ev_fresh,
                                "ly_do": "Mở khóa bị đứt mạng trước khi tới ERPNext",
                            },
                        )
                        assert r_ul_504.status_code == 504

                monkeypatch.setattr(nha_may, "tao_nguon", lambda: adapter)
                # V02: Người chỉ có `kho.sua` (KHÔNG có `kho.mo_khoa`) cố gọi POST .../doi-soat để phát lại lệnh mở khóa -> BỊ CHẶN 403, Hold vẫn ACTIVE!
                current_user = nv_sua_only
                r_ds_403 = await client.post(f"/api/kho-quan-tri/lenh/{idem_unlock_timeout}/doi-soat")
                assert r_ds_403.status_code == 403
                assert r_ds_403.json()["detail"]["ma_loi"] == "PERMISSION_DENIED"
                assert (await adapter.get_sellable_stock(sku_aba))["hold_active"] is True

                # Người có `kho.mo_khoa` gọi đối soát -> phát lại cùng key thành công, gỡ Hold an toàn!
                current_user = nv_mo_khoa
                r_ds_ok = await client.post(f"/api/kho-quan-tri/lenh/{idem_unlock_timeout}/doi-soat")
                assert r_ds_ok.status_code == 200 and r_ds_ok.json()["ok"] is True
                assert (await adapter.get_sellable_stock(sku_aba))["hold_active"] is False

    _chay(_run())
