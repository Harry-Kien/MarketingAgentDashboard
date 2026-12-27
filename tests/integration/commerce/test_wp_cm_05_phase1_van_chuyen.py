"""
Kiểm thử chấp nhận cho WP-CM-05 — Giai đoạn 1: Backend vận chuyển B1-Lean & Hủy đơn tích hợp (D-1..D-4).

Phạm vi kiểm chứng bằng Mock (`0` tạo vận đơn thật lên GHN/GHTK, chạy hoàn toàn trên DB kiểm thử cô lập):
1. Tính phí vận chuyển GHN & GHTK qua API hãng (từ chối địa chỉ mơ hồ, phân biệt timeout vs từ chối).
2. Tạo vận đơn B1-Lean 1:1 (dùng đúng `payable_total_vnd` & `cod_yeu_cau_thu_ho_vnd`, không đụng tồn kho PG,
   đồng bộ mã vận đơn & hãng sang Sales Order ERPNext qua `dong_bo_b1_lean_ngay`, không gọi `_bao_khach`).
3. Chống tạo trùng khi timeout / đồng thời + đối soát khôi phục qua `client_order_code`.
4. Tra cứu và cập nhật hành trình / lịch sử `shipping_events`.
5. Hủy đơn khi chưa có vận đơn vs khi đã có vận đơn trước bàn giao (`D-1`, không có endpoint hủy vận đơn độc lập).
6. Chặn báo hủy thành công khi hãng từ chối hủy vận đơn hoặc kết quả chưa xác định (`cancel_pending`).
7. Phục hồi an toàn khi hãng đã hủy vận đơn (`cancelled` đã lưu bền vững) nhưng ERPNext thất bại -> retry bỏ qua gọi hãng lần 2.
8. Chặn hủy sau bàn giao (`picked`/`delivering`/`da_ban_giao`/`erp_delivery_note`) trước khi chạm hãng.
9. Kiểm tra RBAC & phạm vi kênh trên toàn bộ endpoint vận chuyển B1-Lean mới.
"""
from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from datetime import datetime, timezone
import json
import re
from typing import Any
from uuid import uuid4

import asyncpg
import httpx
import pytest

from agent import cau_hinh_dong, db
from agent.commerce.service import (
    LoiNghiepVuThuongMai,
    huy_don_truoc_ban_giao,
    so_giao_dich_pg_dang_mo_trong_task,
)
from agent.erp.loi_v2 import LoiChuaXacDinhKetQuaERP, LoiTuChoiNghiepVuERP, PhanLoaiLoiERP
from agent.main import app
from agent.security.quyen import moi_route
from agent.shipping import doi_soat, ghn as ghn_mod, service as shipping_service
from agent.shipping.service import (
    tao_van_don_don_hang,
    tra_cuu_van_don_don_hang,
)
from agent.shipping.ghn import GHNShippingProvider
from agent.shipping.ghtk import GHTKShippingProvider
from agent.shipping.mock import MockShippingProvider
from agent.shipping.models import (
    CreateWaybillResult,
    InternalShippingStatus,
    ShippingFeeRequest,
    TrackingResult,
)
from tests.conftest import nguoi_thu


@asynccontextmanager
async def _pool_kiem_thu(csdl_url: str):
    from scripts.setup.dung_csdl_kiem_thu import dung

    await dung(csdl_url)

    async def codec(conn):
        await conn.set_type_codec(
            "jsonb", encoder=json.dumps, decoder=json.loads, schema="pg_catalog"
        )

    pool = await asyncpg.create_pool(csdl_url, min_size=1, max_size=6, init=codec)
    old = db._pool
    db._pool = pool
    try:
        yield pool
    finally:
        await pool.close()
        db._pool = old


class _FakeErpAdapter:
    """Adapter ERPNext giả lập gọn cho kịch bản hủy đơn & đồng bộ mã vận đơn."""

    def __init__(self, *, cancel_failures: list[Exception] | None = None) -> None:
        self.cancel_failures = list(cancel_failures or [])
        self.cancel_calls: list[dict[str, Any]] = []
        self.waybill_sync_calls: list[dict[str, Any]] = []

    async def quote_order(self, *args: Any, **kwargs: Any) -> dict[str, Any]:
        return {"ok": True}

    async def confirm_sales_order_atomic(self, *args: Any, **kwargs: Any) -> dict[str, Any]:
        return {"ok": True}

    async def cancel_sales_order_atomic(self, payload: dict[str, Any]) -> dict[str, Any]:
        self.cancel_calls.append(dict(payload))
        if self.cancel_failures:
            raise self.cancel_failures.pop(0)
        return {
            "ok": True,
            "idempotent_replay": False,
            "cancelled_sales_order": f"SAL-{payload['cskh_order_id']}",
            "revision": int(payload.get("expected_revision") or 1) + 1,
            "cancel_reason": payload.get("cancel_reason"),
            "released_coupon_policy": "POL-TEST",
            "branch": "cancel",
        }

    async def dong_bo_van_don(
        self,
        *,
        erp_ma_don: str,
        ma_van_don: str,
        don_vi: str,
        trang_thai: str,
        dong_bo_luc: datetime,
        tham_chieu: str,
    ) -> bool:
        self.waybill_sync_calls.append(
            {
                "erp_ma_don": erp_ma_don,
                "ma_van_don": ma_van_don,
                "don_vi": don_vi,
                "trang_thai": trang_thai,
                "tham_chieu": tham_chieu,
            }
        )
        return True


def _cai_mock_ghn_client(monkeypatch, handler):
    goc_client = httpx.AsyncClient

    def tao_client(**kw):
        return goc_client(transport=httpx.MockTransport(handler), **kw)

    monkeypatch.setattr("agent.shipping.ghn.httpx.AsyncClient", tao_client)
    ghn_mod.xoa_cache_dia_chi()
    return GHNShippingProvider(
        api_url="https://dev-online-gateway.ghn.vn/shiip/public-api/v2",
        token="tok-ghn-test",
        shop_id="998877",
    )


def _cai_mock_ghtk_client(monkeypatch, handler):
    goc_client = httpx.AsyncClient

    def tao_client(**kw):
        return goc_client(transport=httpx.MockTransport(handler), **kw)

    monkeypatch.setattr("agent.shipping.ghtk.httpx.AsyncClient", tao_client)
    monkeypatch.setattr(cau_hinh_dong, "lay", lambda k: {
        "GHTK_API_URL": "https://services-staging.ghtklab.com",
        "GHTK_TOKEN": "tok-ghtk-test",
        "GHTK_KHO_ID": "KHO-GHTK-01",
    }.get(k, ""))
    return GHTKShippingProvider(
        api_url="https://services-staging.ghtklab.com",
        token="tok-ghtk-test",
    )


async def _tao_don_b1_lean(
    pool: asyncpg.Pool,
    *,
    ma_don: str | None = None,
    payable_total_vnd: int = 350_000,
    so_tien_da_thu: int = 100_000,
    phi_van_chuyen: int = 30_000,
    trang_thai: str = "da_chot",
    trang_thai_thuong_mai: str = "da_xac_nhan",
    trang_thai_giu_hang: str = "da_giu_du",
    trang_thai_phe_duyet: str = "khong_can",
    erp_ma_don: str | None = "SAL-B1-001",
    erp_order_revision: int = 1,
    conversation_id: Any = None,
) -> tuple[Any, str]:
    ma = ma_don or f"DH-CM05-{uuid4().hex[:6].upper()}"
    cod_vnd = max(0, payable_total_vnd - so_tien_da_thu)
    items = [
        {
            "ma": "SRM-01",
            "item_code": "SRM-01",
            "ten": "Serum B5 Phục Hồi",
            "so_luong": 2,
            "qty": 2,
            "gia": 200_000,
            "price_list_rate_vnd": 200_000,
            "thanh_tien": 320_000,
            "net_line_total_vnd": 320_000,
            "warehouse": "WH-MAIN",
        }
    ]
    oid = await pool.fetchval(
        """
        INSERT INTO orders (
            ma_don, che_do_giao_dich, conversation_id,
            khach_ten, khach_sdt, khach_dia_chi, ghi_chu,
            items, tong_tien, phi_van_chuyen,
            goods_subtotal_vnd, promo_discount_vnd, goods_net_total_vnd,
            shipping_fee_discount_vnd, payable_total_vnd,
            so_tien_da_thu, cod_yeu_cau_thu_ho_vnd,
            trang_thai, trang_thai_phe_duyet, trang_thai_thuong_mai,
            trang_thai_giu_hang, trang_thai_van_chuyen, trang_thai_dong_bo,
            erp_ma_don, erp_order_revision, erp_van_chuyen_trang_thai
        ) VALUES (
            $1, 'b1_lean', $2,
            'Nguyễn Thị Lan', '0909123456',
            '12 Lê Lợi, Phường Bến Nghé, Quận 1, TP Hồ Chí Minh', 'Giao giờ hành chính',
            $3::jsonb, 400000, $4,
            400000, 80000, 320000,
            0, $5,
            $6, $7,
            $8, $9, $10,
            $11, 'chua_tao_van_don', 'da_dong_bo',
            $12, $13, 'not_required'
        )
        RETURNING id
        """,
        ma,
        conversation_id,
        items,
        phi_van_chuyen,
        payable_total_vnd,
        so_tien_da_thu,
        cod_vnd,
        trang_thai,
        trang_thai_phe_duyet,
        trang_thai_thuong_mai,
        trang_thai_giu_hang,
        erp_ma_don,
        erp_order_revision,
    )
    return oid, ma


# ==============================================================================
# 1. Adapter tính phí vận chuyển GHN / GHTK & hủy vận đơn GHN
# ==============================================================================


def test_tinh_phi_ghn_qua_api_khong_tu_tinh_va_chan_dia_chi_mo_ho(monkeypatch):
    reqs: list[str] = []

    def handler(req: httpx.Request) -> httpx.Response:
        reqs.append(f"{req.method} {req.url.path}")
        if req.url.path.endswith("/shop/all"):
            return httpx.Response(200, json={
                "code": 200,
                "data": {"shops": [{"_id": 998877, "district_id": 3695, "ward_code": "90737"}]},
            })
        if req.url.path.endswith("/master-data/district"):
            return httpx.Response(200, json={
                "code": 200,
                "data": [{"DistrictID": 1444, "DistrictName": "Quận 3", "NameExtension": ["Q3"]}],
            })
        if req.url.path.endswith("/master-data/ward"):
            return httpx.Response(200, json={
                "code": 200,
                "data": [{"WardCode": "20308", "WardName": "Phường Võ Thị Sáu", "NameExtension": []}],
            })
        if req.url.path.endswith("/shipping-order/available-services"):
            body = json.loads(req.content)
            assert body["from_district"] == 3695 and body["to_district"] == 1444
            return httpx.Response(200, json={
                "code": 200,
                "data": [{"service_id": 53320, "short_name": "Chuẩn", "service_type_id": 2}],
            })
        if req.url.path.endswith("/shipping-order/fee"):
            body = json.loads(req.content)
            assert body["service_id"] == 53320
            assert body["from_district_id"] == 3695
            assert body["to_district_id"] == 1444
            assert body["weight"] == 650
            return httpx.Response(200, json={
                "code": 200,
                "data": {"total": 28500, "service_fee": 26000, "insurance_fee": 2500, "cod_fee": 0},
            })
        raise AssertionError(f"Unexpected path {req.url.path}")

    prov = _cai_mock_ghn_client(monkeypatch, handler)
    kq = asyncio.run(prov.tinh_phi(ShippingFeeRequest(
        khach_dia_chi="10 Pasteur, Phường Võ Thị Sáu, Quận 3, TP Hồ Chí Minh",
        tong_khoi_luong_gram=650,
        gia_tri_don_vnd=320_000,
    )))
    assert kq.ok is True
    assert kq.don_vi == "ghn"
    assert kq.phi_van_chuyen_vnd == 28500
    assert kq.phi_dich_vu_vnd == 26000
    assert kq.phi_bao_hiem_vnd == 2500

    # Địa chỉ thiếu quận/phường -> từ chối có kiểm soát, không đoán
    kq_bad = asyncio.run(prov.tinh_phi(ShippingFeeRequest(
        khach_dia_chi="chỗ nào đó ở HCM",
        tong_khoi_luong_gram=500,
    )))
    assert kq_bad.ok is False and kq_bad.can_nguoi_xac_nhan is True


def test_tinh_phi_ghtk_qua_api_va_xu_ly_timeout_giao_duoc(monkeypatch):
    seen_params: list[dict[str, str]] = []
    mode = {"behavior": "ok"}

    def handler(req: httpx.Request) -> httpx.Response:
        if mode["behavior"] == "timeout":
            raise httpx.ReadTimeout("GHTK fee timeout")
        if mode["behavior"] == "no_delivery":
            return httpx.Response(200, json={"success": True, "fee": {"fee": 0, "delivery": False}})
        seen_params.append(dict(req.url.params))
        return httpx.Response(200, json={
            "success": True,
            "fee": {
                "name": "road",
                "fee": 31000,
                "ship_fee_only": 28000,
                "insurance_fee": 3000,
                "delivery": True,
            },
        })

    prov = _cai_mock_ghtk_client(monkeypatch, handler)
    kq = asyncio.run(prov.tinh_phi(ShippingFeeRequest(
        khach_dia_chi="12 Lê Lợi, Phường Bến Nghé, Quận 1, TP Hồ Chí Minh",
        tong_khoi_luong_gram=800,
        gia_tri_don_vnd=400_000,
    )))
    assert kq.ok is True
    assert kq.don_vi == "ghtk"
    assert kq.phi_van_chuyen_vnd == 31000
    assert seen_params[0]["pick_address_id"] == "KHO-GHTK-01"
    assert seen_params[0]["weight"] == "800"

    mode["behavior"] = "no_delivery"
    kq_nd = asyncio.run(prov.tinh_phi(ShippingFeeRequest(
        khach_dia_chi="12 Lê Lợi, Phường Bến Nghé, Quận 1, TP Hồ Chí Minh",
        tong_khoi_luong_gram=800,
    )))
    assert kq_nd.ok is False and kq_nd.khong_ro_ket_qua is False

    mode["behavior"] = "timeout"
    kq_to = asyncio.run(prov.tinh_phi(ShippingFeeRequest(
        khach_dia_chi="12 Lê Lợi, Phường Bến Nghé, Quận 1, TP Hồ Chí Minh",
        tong_khoi_luong_gram=800,
    )))
    assert kq_to.ok is False and kq_to.khong_ro_ket_qua is True


def test_ghn_huy_van_don_phan_biet_thanh_cong_tu_choi_va_chua_ro(monkeypatch):
    mode = {"case": "ok"}

    def handler(req: httpx.Request) -> httpx.Response:
        assert req.url.path.endswith("/switch-status/cancel")
        assert json.loads(req.content) == {"order_codes": ["GHN-WB-01"]}
        if mode["case"] == "ok":
            return httpx.Response(200, json={
                "code": 200,
                "data": [{"order_code": "GHN-WB-01", "result": True, "message": "OK"}],
            })
        if mode["case"] == "rejected":
            return httpx.Response(200, json={
                "code": 200,
                "data": [{"order_code": "GHN-WB-01", "result": False, "message": "Đơn đang giao"}],
            })
        return httpx.Response(502, json={"code": 502, "message": "Bad Gateway"})

    prov = _cai_mock_ghn_client(monkeypatch, handler)
    r_ok = asyncio.run(prov.huy_van_don_chi_tiet("GHN-WB-01"))
    assert r_ok.trang_thai == "cancelled" and r_ok.ok is True

    mode["case"] = "rejected"
    r_rej = asyncio.run(prov.huy_van_don_chi_tiet("GHN-WB-01"))
    assert r_rej.trang_thai == "rejected" and r_rej.ok is False

    mode["case"] = "502"
    r_ind = asyncio.run(prov.huy_van_don_chi_tiet("GHN-WB-01"))
    assert r_ind.trang_thai == "indeterminate" and r_ind.ok is False


# ==============================================================================
# 2. Tạo vận đơn B1-Lean, COD đúng payable_total_vnd, ERP sync, không đụng kho PG
# ==============================================================================


def test_b1_lean_tao_van_don_dung_cod_dong_bo_erp_khong_dung_kho(csdl_kiem_thu):
    class _SpyProvider(MockShippingProvider):
        def __init__(self) -> None:
            super().__init__(code="ghn", name="GHN Spy")
            self.created_reqs: list[Any] = []

        async def tao_van_don(self, req):
            assert so_giao_dich_pg_dang_mo_trong_task() == 0
            self.created_reqs.append(req)
            res = await super().tao_van_don(req)
            return res

    async def scenario():
        async with _pool_kiem_thu(csdl_kiem_thu) as pool:
            await pool.execute(
                "INSERT INTO ton_kho (ma, so_luong) VALUES ('SRM-01', 50) ON CONFLICT (ma) DO UPDATE SET so_luong = 50"
            )
            oid, ma_don = await _tao_don_b1_lean(
                pool,
                payable_total_vnd=350_000,
                so_tien_da_thu=100_000,
                phi_van_chuyen=30_000,
                erp_ma_don="SAL-B1-COD",
            )
            prov = _SpyProvider()
            erp = _FakeErpAdapter()
            admin = nguoi_thu("van_chuyen.tao", "van_chuyen.doc", "don.doc", "don.sua")

            kq = await tao_van_don_don_hang(
                order_id=oid,
                nguoi_thuc_hien=admin,
                provider=prov,
                erp_adapter=erp,
            )
            assert kq["ok"] is True
            assert kq["thu_ho_cod_vnd"] == 250_000
            assert prov.created_reqs[0].thu_ho_cod == 250_000
            assert prov.created_reqs[0].tong_tien == 320_000
            assert kq["trang_thai_van_chuyen"] == "cho_lay_hang"
            assert kq["erp_sync"]["ok"] is True and kq["erp_sync"]["trang_thai"] == "synced"
            assert len(erp.waybill_sync_calls) == 1
            assert erp.waybill_sync_calls[0]["ma_van_don"] == kq["ma_van_don"]
            assert erp.waybill_sync_calls[0]["don_vi"] == "ghn"

            # Bảo toàn Single SoR: 0 ghi `ton_kho` / `kho_bien_dong`, 0 `_bao_khach` outbox trong Phase 1
            assert int(await pool.fetchval("SELECT so_luong FROM ton_kho WHERE ma = 'SRM-01'")) == 50
            assert int(await pool.fetchval("SELECT COUNT(*) FROM kho_bien_dong WHERE ma_don = $1", ma_don)) == 0
            assert int(await pool.fetchval("SELECT COUNT(*) FROM outbox_jobs")) == 0
            # Không ghi đè phí ship đã chốt trên đơn (`phi_van_chuyen` vẫn 30_000)
            don_row = await pool.fetchrow("SELECT * FROM orders WHERE id = $1", oid)
            assert int(don_row["phi_van_chuyen"]) == 30_000
            assert don_row["van_don_da_lay_hang"] is False
            # Lịch sử vận chuyển 1:1 lưu trong `shipping_events`
            evs = await pool.fetch("SELECT event_type FROM shipping_events WHERE order_id = $1", oid)
            assert {r["event_type"] for r in evs} >= {"waybill_creating", "waybill_created"}

            # Gọi lặp lại -> idempotent replay, không gọi hãng tạo vận đơn thứ 2!
            kq_rep = await tao_van_don_don_hang(
                order_id=oid,
                nguoi_thuc_hien=admin,
                provider=prov,
                erp_adapter=erp,
            )
            assert kq_rep["idempotent_replay"] is True
            assert kq_rep["ma_van_don"] == kq["ma_van_don"]
            assert len(prov.created_reqs) == 1

    asyncio.run(scenario())


# ==============================================================================
# 3. Chống tạo trùng khi timeout + Đối soát khôi phục + Tra cứu hành trình
# ==============================================================================


def test_b1_lean_chong_tao_trung_timeout_va_tra_cuu_cap_nhat_lich_su(csdl_kiem_thu):
    class _TimeoutThenFoundProvider(MockShippingProvider):
        def __init__(self) -> None:
            super().__init__(code="ghn", name="GHN Timeout")
            self.create_count = 0

        async def tao_van_don(self, req):
            self.create_count += 1
            return CreateWaybillResult(
                ok=False,
                khong_ro_ket_qua=True,
                don_vi="ghn",
                client_order_code=req.client_order_code,
                loi="Gateway Timeout 504",
            )

        async def tra_cuu(self, ma_van_don: str) -> TrackingResult:
            return TrackingResult(
                ok=True,
                ma_van_don=ma_van_don,
                don_vi="ghn",
                trang_thai_noi_bo=InternalShippingStatus.DELIVERING,
                trang_thai_goc="delivering",
                vi_tri_hien_tai="Kho trung chuyển Q1",
            )

    async def scenario():
        async with _pool_kiem_thu(csdl_kiem_thu) as pool:
            oid, ma_don = await _tao_don_b1_lean(pool, erp_ma_don="SAL-B1-REC")
            prov = _TimeoutThenFoundProvider()
            erp = _FakeErpAdapter()
            admin = nguoi_thu("van_chuyen.tao", "van_chuyen.doc")

            # 1. Timeout -> khóa unknown_timeout, không báo ok
            kq1 = await tao_van_don_don_hang(order_id=oid, nguoi_thuc_hien=admin, provider=prov)
            assert kq1["ok"] is False and kq1["khong_ro_ket_qua"] is True
            assert kq1["http_status"] == 504
            req_row = await pool.fetchrow("SELECT * FROM shipping_waybill_requests WHERE order_id = $1", oid)
            assert req_row["trang_thai"] == "unknown_timeout"

            # 2. Bấm tạo lại khi đang unknown_timeout -> chặn cứng, 0 lần gọi lại create
            kq2 = await tao_van_don_don_hang(order_id=oid, nguoi_thuc_hien=admin, provider=prov)
            assert kq2["ok"] is False and kq2["khong_ro_ket_qua"] is True
            assert prov.create_count == 1

            # 3. Đối soát tìm thấy vận đơn từ hãng -> khôi phục về reconciled + cho_lay_hang
            prov._by_client_code[req_row["client_order_code"]] = "GHN-REC-999"
            prov._storage["GHN-REC-999"] = {
                "ma_don": ma_don,
                "ma_van_don": "GHN-REC-999",
                "phi_van_chuyen": 27000,
                "trang_thai_goc": "ready_to_pick",
                "trang_thai_noi_bo": InternalShippingStatus.READY_TO_PICK,
            }
            viec = await doi_soat._nhan_viec_doi_soat(ma_don, bo_qua_lich_hen=True)
            kq_rec = await doi_soat.doi_soat_mot_yeu_cau(viec, actor="reconcile_worker", provider=prov)
            assert kq_rec["ok"] is True and kq_rec["trang_thai"] == "reconciled"
            assert int(await pool.fetchval("SELECT COUNT(*) FROM outbox_jobs")) == 0

            # 4. Tra cứu làm mới hành trình (`refresh=True`) -> cập nhật trạng thái + shipping_events + ERP sync
            kq_tc = await tra_cuu_van_don_don_hang(
                order_id=oid,
                refresh=True,
                nguoi_thuc_hien=admin,
                provider=prov,
                erp_adapter=erp,
            )
            assert kq_tc["ma_van_don"] == "GHN-REC-999"
            assert kq_tc["trang_thai_giao_hang"] == "delivering"
            assert kq_tc["trang_thai_van_chuyen"] == "dang_giao"
            assert kq_tc["van_don_da_lay_hang"] is True
            assert any(e["event_type"] == "tracking_checked" for e in kq_tc["events"])
            assert len(erp.waybill_sync_calls) == 1

    asyncio.run(scenario())


# ==============================================================================
# 4. Hủy đơn tích hợp hủy vận đơn (D-1): thành công, từ chối, indeterminate, ERP lỗi & sau bàn giao
# ==============================================================================


def test_huy_don_tich_hop_huy_van_don_va_khoi_phuc_khi_erp_that_bai(csdl_kiem_thu):
    async def scenario():
        async with _pool_kiem_thu(csdl_kiem_thu) as pool:
            admin = nguoi_thu("don.sua", "van_chuyen.tao", "van_chuyen.doc")

            # A. Chưa có vận đơn -> hủy thẳng qua ERPNext, 0 gọi hãng
            oid_no_wb, _ = await _tao_don_b1_lean(pool, erp_ma_don="SAL-NOWB")
            erp_no_wb = _FakeErpAdapter()
            prov_no_wb = MockShippingProvider(code="ghn", name="GHN")
            kq_no_wb = await huy_don_truoc_ban_giao(
                order_id=oid_no_wb,
                expected_revision=1,
                cancel_reason="Khách đổi ý chưa tạo vận đơn",
                nguoi_thuc_hien=admin,
                adapter=erp_no_wb,
                shipping_provider=prov_no_wb,
            )
            assert kq_no_wb["ok"] is True and kq_no_wb["axes"]["thuong_mai"] == "da_huy"
            assert len(erp_no_wb.cancel_calls) == 1

            # B. Hãng từ chối hủy vận đơn -> KHÔNG hủy ERPNext / PG, trả lại confirmed + cho_lay_hang
            class _RejectCancelProvider(MockShippingProvider):
                async def huy_van_don_chi_tiet(self, ma_van_don: str):
                    from agent.shipping.models import CancelWaybillResult

                    return CancelWaybillResult(
                        trang_thai="rejected", ok=False, ma_van_don=ma_van_don,
                        don_vi="ghn", loi="Shipper đã nhận kiện không thể hủy",
                    )

            oid_rej, _ = await _tao_don_b1_lean(pool, erp_ma_don="SAL-REJ")
            await tao_van_don_don_hang(order_id=oid_rej, nguoi_thuc_hien=admin, provider=MockShippingProvider(code="ghn"))
            erp_rej = _FakeErpAdapter()
            with pytest.raises(LoiNghiepVuThuongMai) as exc_rej:
                await huy_don_truoc_ban_giao(
                    order_id=oid_rej,
                    expected_revision=1,
                    cancel_reason="Khách báo hủy",
                    nguoi_thuc_hien=admin,
                    adapter=erp_rej,
                    shipping_provider=_RejectCancelProvider(code="ghn"),
                )
            assert exc_rej.value.ma_http == 409 and exc_rej.value.ma_loi == "WAYBILL_CANCEL_FAILED"
            assert len(erp_rej.cancel_calls) == 0
            assert await pool.fetchval("SELECT trang_thai_thuong_mai FROM orders WHERE id = $1", oid_rej) == "da_xac_nhan"
            assert await pool.fetchval("SELECT trang_thai_van_chuyen FROM orders WHERE id = $1", oid_rej) == "cho_lay_hang"
            assert await pool.fetchval("SELECT trang_thai FROM shipping_waybill_requests WHERE order_id = $1", oid_rej) == "confirmed"

            # C. Hãng timeout (indeterminate) -> khóa cancel_pending + cho_doi_soat_van_don, không hủy ERPNext
            class _IndetCancelProvider(MockShippingProvider):
                async def huy_van_don_chi_tiet(self, ma_van_don: str):
                    from agent.shipping.models import CancelWaybillResult

                    return CancelWaybillResult(
                        trang_thai="indeterminate", ok=False, ma_van_don=ma_van_don,
                        don_vi="ghn", loi="ReadTimeout",
                    )

            oid_ind, _ = await _tao_don_b1_lean(pool, erp_ma_don="SAL-IND")
            await tao_van_don_don_hang(order_id=oid_ind, nguoi_thuc_hien=admin, provider=MockShippingProvider(code="ghn"))
            erp_ind = _FakeErpAdapter()
            with pytest.raises(LoiNghiepVuThuongMai) as exc_ind:
                await huy_don_truoc_ban_giao(
                    order_id=oid_ind,
                    expected_revision=1,
                    cancel_reason="Hủy thử khi mạng lỗi",
                    nguoi_thuc_hien=admin,
                    adapter=erp_ind,
                    shipping_provider=_IndetCancelProvider(code="ghn"),
                )
            assert exc_ind.value.ma_http == 504 and exc_ind.value.ma_loi == "WAYBILL_CANCEL_INDETERMINATE"
            assert len(erp_ind.cancel_calls) == 0
            assert await pool.fetchval("SELECT trang_thai FROM shipping_waybill_requests WHERE order_id = $1", oid_ind) == "cancel_pending"
            assert await pool.fetchval("SELECT trang_thai_van_chuyen FROM orders WHERE id = $1", oid_ind) == "cho_doi_soat_van_don"

            # D2. Thử lại khi đơn đang kẹt `cancel_pending`:
            # - Nếu hãng `tra_cuu` báo đã giao -> đồng bộ `da_lay_hang` & chặn `ALREADY_HANDED_OFF`
            # - Nếu hãng `tra_cuu` báo `cancelled` -> hoàn tất hủy ERPNext + PG không gọi hủy lại
            class _TrackStatusProvider(MockShippingProvider):
                def __init__(self, st: InternalShippingStatus) -> None:
                    super().__init__(code="ghn", name="GHN Track")
                    self.st = st
                    self.cancel_calls: list[str] = []

                async def tra_cuu(self, ma_van_don: str) -> TrackingResult:
                    assert so_giao_dich_pg_dang_mo_trong_task() == 0
                    return TrackingResult(
                        ok=True, ma_van_don=ma_van_don, don_vi="ghn",
                        trang_thai_noi_bo=self.st, trang_thai_goc=self.st.value,
                    )

                async def huy_van_don_chi_tiet(self, ma_van_don: str):
                    self.cancel_calls.append(ma_van_don)
                    return await super().huy_van_don_chi_tiet(ma_van_don)

            prov_ind_cancelled = _TrackStatusProvider(InternalShippingStatus.CANCELLED)
            kq_ind_done = await huy_don_truoc_ban_giao(
                order_id=oid_ind,
                expected_revision=1,
                cancel_reason="Thử lại sau timeout hủy vận đơn",
                nguoi_thuc_hien=admin,
                adapter=_FakeErpAdapter(),
                shipping_provider=prov_ind_cancelled,
            )
            assert kq_ind_done["ok"] is True and kq_ind_done["axes"]["thuong_mai"] == "da_huy"
            assert kq_ind_done["axes"]["van_chuyen"] == "da_huy_van_don"
            assert len(prov_ind_cancelled.cancel_calls) == 0

            oid_ind_picked, _ = await _tao_don_b1_lean(pool, erp_ma_don="SAL-IND-PK")
            await tao_van_don_don_hang(order_id=oid_ind_picked, nguoi_thuc_hien=admin, provider=MockShippingProvider(code="ghn"))
            with pytest.raises(LoiNghiepVuThuongMai):
                await huy_don_truoc_ban_giao(
                    order_id=oid_ind_picked,
                    expected_revision=1,
                    cancel_reason="Hủy gặp timeout",
                    nguoi_thuc_hien=admin,
                    adapter=_FakeErpAdapter(),
                    shipping_provider=_IndetCancelProvider(code="ghn"),
                )
            with pytest.raises(LoiNghiepVuThuongMai) as exc_late_pick:
                await huy_don_truoc_ban_giao(
                    order_id=oid_ind_picked,
                    expected_revision=1,
                    cancel_reason="Thử lại nhưng shipper đã lấy hàng",
                    nguoi_thuc_hien=admin,
                    adapter=_FakeErpAdapter(),
                    shipping_provider=_TrackStatusProvider(InternalShippingStatus.DELIVERING),
                )
            assert exc_late_pick.value.ma_http == 409 and exc_late_pick.value.ma_loi == "ALREADY_HANDED_OFF"
            assert await pool.fetchval("SELECT van_don_da_lay_hang FROM orders WHERE id = $1", oid_ind_picked) is True

            # D. Hãng ĐÃ hủy vận đơn thành công, nhưng ERPNext từ chối tạm thời -> giữ bền vững `cancelled` + retry không gọi hãng lần 2!
            class _SpyCancelProvider(MockShippingProvider):
                def __init__(self) -> None:
                    super().__init__(code="ghn", name="GHN Spy Cancel")
                    self.cancel_calls: list[str] = []

                async def huy_van_don_chi_tiet(self, ma_van_don: str):
                    self.cancel_calls.append(ma_van_don)
                    return await super().huy_van_don_chi_tiet(ma_van_don)

            oid_rec, _ = await _tao_don_b1_lean(pool, erp_ma_don="SAL-ERPFAIL")
            prov_spy = _SpyCancelProvider()
            kq_wb = await tao_van_don_don_hang(order_id=oid_rec, nguoi_thuc_hien=admin, provider=prov_spy)
            erp_fail_then_ok = _FakeErpAdapter(
                cancel_failures=[
                    LoiTuChoiNghiepVuERP(
                        "ERPNext tạm bảo trì",
                        phan_loai=PhanLoaiLoiERP.REVISION_HOAC_TRANG_THAI_XUNG_DOT,
                        ma_loi="TEMP_ERP_BLOCK",
                        http_status=409,
                        tx_rolled_back=True,
                    )
                ]
            )
            with pytest.raises(LoiNghiepVuThuongMai):
                await huy_don_truoc_ban_giao(
                    order_id=oid_rec,
                    expected_revision=1,
                    cancel_reason="Khách đổi ý hủy đơn",
                    nguoi_thuc_hien=admin,
                    adapter=erp_fail_then_ok,
                    shipping_provider=prov_spy,
                )
            # Đã hủy xong vận đơn phía hãng & khóa bền vững trước khi ERP lỗi!
            assert len(prov_spy.cancel_calls) == 1
            assert await pool.fetchval("SELECT trang_thai FROM shipping_waybill_requests WHERE order_id = $1", oid_rec) == "cancelled"
            assert await pool.fetchval("SELECT trang_thai_van_chuyen FROM orders WHERE id = $1", oid_rec) == "da_huy_van_don"
            assert await pool.fetchval("SELECT trang_thai_thuong_mai FROM orders WHERE id = $1", oid_rec) == "da_xac_nhan"

            # Retry hủy đơn -> KHÔNG gọi hãng hủy lần 2, hoàn tất hủy đơn trên ERPNext + PG!
            kq_retry = await huy_don_truoc_ban_giao(
                order_id=oid_rec,
                expected_revision=1,
                cancel_reason="Khách đổi ý hủy đơn (thử lại)",
                nguoi_thuc_hien=admin,
                adapter=erp_fail_then_ok,
                shipping_provider=prov_spy,
            )
            assert kq_retry["ok"] is True
            assert kq_retry["axes"]["thuong_mai"] == "da_huy"
            assert kq_retry["axes"]["van_chuyen"] == "da_huy_van_don"
            assert len(prov_spy.cancel_calls) == 1  # tuyệt đối không gọi hủy lại!
            assert kq_wb["ma_van_don"] == await pool.fetchval("SELECT ma_van_don FROM orders WHERE id = $1", oid_rec)

            # Cấm tạo vận đơn thay thế (1:1 theo D-1/D-2)
            with pytest.raises(LoiNghiepVuThuongMai) as exc_rep:
                await tao_van_don_don_hang(order_id=oid_rec, nguoi_thuc_hien=admin, provider=prov_spy)
            assert exc_rep.value.ma_http == 409

            # E. Chặn hủy sau bàn giao (`picked`/`delivering`/`da_ban_giao`) trước khi chạm hãng
            oid_dlv, _ = await _tao_don_b1_lean(pool, erp_ma_don="SAL-DLV")
            prov_dlv = _SpyCancelProvider()
            await tao_van_don_don_hang(order_id=oid_dlv, nguoi_thuc_hien=admin, provider=prov_dlv)
            await pool.execute(
                "UPDATE orders SET van_don_da_lay_hang = TRUE, trang_thai_giao_hang = 'delivering', trang_thai_van_chuyen = 'dang_giao' WHERE id = $1",
                oid_dlv,
            )
            erp_dlv = _FakeErpAdapter()
            with pytest.raises(LoiNghiepVuThuongMai) as exc_dlv:
                await huy_don_truoc_ban_giao(
                    order_id=oid_dlv,
                    expected_revision=1,
                    cancel_reason="Cố hủy khi đang giao",
                    nguoi_thuc_hien=admin,
                    adapter=erp_dlv,
                    shipping_provider=prov_dlv,
                )
            assert exc_dlv.value.ma_http == 409 and exc_dlv.value.ma_loi == "ALREADY_HANDED_OFF"
            assert len(prov_dlv.cancel_calls) == 0
            assert len(erp_dlv.cancel_calls) == 0

            # F. Hãng timeout ERPNext -> commerce_commands `unknown_timeout`, vận đơn vẫn đã hủy an toàn
            oid_erp_to, _ = await _tao_don_b1_lean(pool, erp_ma_don="SAL-ERP-TO")
            prov_erp_to = _SpyCancelProvider()
            await tao_van_don_don_hang(order_id=oid_erp_to, nguoi_thuc_hien=admin, provider=prov_erp_to)
            erp_timeout = _FakeErpAdapter(
                cancel_failures=[
                    LoiChuaXacDinhKetQuaERP("ERP timeout", ma_loi="ERP_TIMEOUT", idempotency_key="k")
                ]
            )
            kq_erp_to = await huy_don_truoc_ban_giao(
                order_id=oid_erp_to,
                expected_revision=1,
                cancel_reason="Hủy khi ERPNext timeout",
                nguoi_thuc_hien=admin,
                adapter=erp_timeout,
                shipping_provider=prov_erp_to,
            )
            assert kq_erp_to["ok"] is False and kq_erp_to["trang_thai_giao_dich"] == "chua_ro_ket_qua"
            assert await pool.fetchval("SELECT trang_thai FROM shipping_waybill_requests WHERE order_id = $1", oid_erp_to) == "cancelled"

    asyncio.run(scenario())


# ==============================================================================
# 5. API HTTP, RBAC, phạm vi kênh & xác nhận không có endpoint hủy vận đơn độc lập
# ==============================================================================


def test_api_van_chuyen_b1_lean_va_rbac(csdl_kiem_thu, monkeypatch):
    from agent.config import settings
    from agent.erp import dong_bo_van_don

    # Bộ route `/api/don-hang-thuong-mai` chỉ mở ở chế độ ERPNext (chốt
    # `can_che_do_erpnext`): ở chế độ mặc định nó trả 503 trước cả phép kiểm quyền,
    # nên các khẳng định 200/403 bên dưới chỉ có nghĩa khi bật đúng chế độ.
    monkeypatch.setattr(settings, "erp_loai", "erpnext")

    # 1. Xác nhận D-1: không mở bất kỳ route hủy vận đơn độc lập nào
    # Bản gốc của phép kiểm này xanh giả HAI lần: (a) `app.routes` phẳng không chứa
    # route nào dưới /api — bản FastAPI đang dùng gói router đã include vào
    # `_IncludedRouter`, phải duyệt bằng `moi_route`; (b) nó tìm chuỗi con "huy", mà
    # "van-c-huy-en" tự chứa "huy", nên hễ thấy được route thật là đỏ oan. So theo TỪ.
    def _la_route_huy_van_don(duong: str) -> bool:
        tu = re.split(r"[/_\-]+", duong.lower())
        cap = set(zip(tu, tu[1:], strict=False))
        co_van_chuyen = bool(cap & {("van", "don"), ("van", "chuyen")}) or bool(
            set(tu) & {"waybill", "waybills", "shipment", "shipments", "shipping"})
        return co_van_chuyen and bool(set(tu) & {"huy", "cancel"})

    assert _la_route_huy_van_don("/api/don-hang-thuong-mai/{order_id}/van-chuyen/huy")
    assert _la_route_huy_van_don("/api/orders/{order_id}/huy-van-don")
    assert not _la_route_huy_van_don("/api/don-hang-thuong-mai/{order_id}/huy")
    paths = [getattr(r, "path", "") for r in moi_route(app.routes)]
    assert "/api/don-hang-thuong-mai/{order_id}/van-chuyen" in paths, "phép duyệt route không còn thấy route vận chuyển"
    assert [p for p in paths if _la_route_huy_van_don(p)] == []

    current_user: dict[str, Any] = {}

    async def _doc_phien_gia(_token: str):
        return dict(current_user) if current_user else None

    monkeypatch.setattr("agent.security.xac_thuc.doc_phien", _doc_phien_gia)
    monkeypatch.setattr(cau_hinh_dong, "dong_bo", lambda **_kw: asyncio.sleep(0))
    monkeypatch.setattr(cau_hinh_dong, "lay", lambda k: {"SHIPPING_PROVIDER": "ghn"}.get(k, ""))
    monkeypatch.setattr(cau_hinh_dong, "loi_doc", lambda _k: None)
    monkeypatch.setattr(shipping_service, "hang_van_chuyen_dang_su_dung", lambda: "ghn")
    mock_prov = MockShippingProvider(code="ghn", name="GHN API Mock")
    monkeypatch.setattr(shipping_service, "get_provider", lambda _n=None: mock_prov)
    fake_erp = _FakeErpAdapter()
    monkeypatch.setattr(dong_bo_van_don, "_nguon_mac_dinh", lambda: fake_erp)
    monkeypatch.setattr("agent.erp.nha_may.dong_bo_neu_can", lambda: asyncio.sleep(0))
    monkeypatch.setattr("agent.erp.nha_may.kiem_loi_neu_can", lambda: None)
    monkeypatch.setattr("agent.commerce.service.lay_nguon_erpnext_v2", lambda _a=None: asyncio.sleep(0, result=fake_erp))

    async def run_http():
        async with _pool_kiem_thu(csdl_kiem_thu) as pool:
            acc_id = await pool.fetchval(
                "INSERT INTO channel_accounts (channel, display_name) VALUES ('webchat', 'Web CM05') RETURNING id"
            )
            contact_id = await pool.fetchval(
                "INSERT INTO contacts (display_name) VALUES ('Khách CM05') RETURNING id"
            )
            cp_id = await pool.fetchval(
                "INSERT INTO contact_points (contact_id, channel_account_id, external_user_id, handle) VALUES ($1, $2, $3, 'Khách CM05') RETURNING id",
                contact_id,
                acc_id,
                f"ext-{uuid4().hex[:6]}",
            )
            conv_id = await pool.fetchval(
                "INSERT INTO conversations (account_id, contact_id, contact_point_id, channel, customer_name, external_id) VALUES ($1, $2, $3, 'webchat', 'Khách CM05', $4) RETURNING id",
                acc_id,
                contact_id,
                cp_id,
                f"ext-{uuid4().hex[:6]}",
            )
            oid, _ = await _tao_don_b1_lean(pool, erp_ma_don="SAL-HTTP-1", conversation_id=conv_id)
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                # 0. Chưa đăng nhập -> 401
                current_user.clear()
                r_401 = await client.get(f"/api/don-hang-thuong-mai/{oid}/van-chuyen")
                assert r_401.status_code == 401

                # 1. Thiếu quyền -> 403 trên mọi endpoint mới
                current_user.clear()
                current_user.update(nguoi_thu("kho.doc"))
                r_403_fee = await client.post("/api/don-hang-thuong-mai/van-chuyen/tinh-phi", json={
                    "khach_dia_chi": "12 Lê Lợi, Phường Bến Nghé, Quận 1, TP Hồ Chí Minh",
                    "tong_khoi_luong_gram": 500,
                })
                assert r_403_fee.status_code == 403

                r_403_get = await client.get(f"/api/don-hang-thuong-mai/{oid}/van-chuyen")
                assert r_403_get.status_code == 403

                r_403_post = await client.post(f"/api/don-hang-thuong-mai/{oid}/van-chuyen", json={})
                assert r_403_post.status_code == 403

                r_403_ds = await client.post(f"/api/don-hang-thuong-mai/{oid}/van-chuyen/doi-soat")
                assert r_403_ds.status_code == 403

                # 2. Chỉ có `van_chuyen.doc` (không thuộc kênh conv_id và thiếu xem_tat_ca) -> 404 phạm vi kênh!
                current_user.clear()
                current_user.update(nguoi_thu("van_chuyen.doc"))
                r_scope = await client.get(f"/api/don-hang-thuong-mai/{oid}/van-chuyen")
                assert r_scope.status_code == 404

                # Có `van_chuyen.doc` + `hoi_thoai.xem_tat_ca` nhưng thiếu `van_chuyen.tao` -> GET ok, POST 403
                current_user.clear()
                current_user.update(nguoi_thu("van_chuyen.doc", "hoi_thoai.xem_tat_ca"))
                r_doc = await client.get(f"/api/don-hang-thuong-mai/{oid}/van-chuyen")
                assert r_doc.status_code == 200 and r_doc.json()["trang_thai_van_chuyen"] == "chua_tao_van_don"
                r_post_denied = await client.post(f"/api/don-hang-thuong-mai/{oid}/van-chuyen", json={})
                assert r_post_denied.status_code == 403

                # 3. Đủ quyền: tính phí -> tạo vận đơn -> tra cứu refresh=true
                current_user.clear()
                current_user.update(nguoi_thu("van_chuyen.doc", "van_chuyen.tao", "hoi_thoai.xem_tat_ca"))
                r_fee = await client.post("/api/don-hang-thuong-mai/van-chuyen/tinh-phi", json={"order_id": str(oid)})
                assert r_fee.status_code == 200 and r_fee.json()["phi_van_chuyen_vnd"] == 25000

                r_create = await client.post(f"/api/don-hang-thuong-mai/{oid}/van-chuyen", json={})
                assert r_create.status_code == 200
                body_c = r_create.json()
                assert body_c["ok"] is True and body_c["thu_ho_cod_vnd"] == 250_000
                assert body_c["trang_thai_van_chuyen"] == "cho_lay_hang"

                r_track = await client.get(f"/api/don-hang-thuong-mai/{oid}/van-chuyen?refresh=true")
                assert r_track.status_code == 200
                assert r_track.json()["ma_van_don"] == body_c["ma_van_don"]
                assert r_track.json()["live_tracking"]["ok"] is True

                # 4. Hủy đơn qua endpoint `/api/don-hang-thuong-mai/{oid}/huy` khi chưa lấy hàng -> hủy luôn vận đơn + đơn (D-1)
                current_user.clear()
                current_user.update(nguoi_thu("don.sua", "hoi_thoai.xem_tat_ca"))
                r_cancel = await client.post(
                    f"/api/don-hang-thuong-mai/{oid}/huy",
                    json={"cancel_reason": "Khách yêu cầu hủy trước lấy hàng", "expected_revision": 1},
                )
                assert r_cancel.status_code == 200
                body_cancel = r_cancel.json()
                assert body_cancel["ok"] is True
                assert body_cancel["waybill_cancelled"] is True
                assert body_cancel["axes"]["van_chuyen"] == "da_huy_van_don"
                assert body_cancel["axes"]["thuong_mai"] == "da_huy"
                # Chốt điểm patch: hai lời gọi ERPNext phải rơi vào adapter giả. Patch
                # trượt module (sau đợt tách tệp v21) thì đường thật chạy và test vẫn
                # có thể xanh nhờ nhánh lỗi được nuốt — hai dòng này bắt đúng chỗ đó.
                assert len(fake_erp.cancel_calls) == 1
                assert [c["erp_ma_don"] for c in fake_erp.waybill_sync_calls] == ["SAL-HTTP-1"]

    asyncio.run(run_http())
