"""
Kiểm thử trọng tâm WP-CM-05 — Phase 2: Webhook vận chuyển & Tích hợp nghiệp vụ.

Bao phủ:
1. Webhook GHN/GHTK qua HTTP `/webhook/shipping/{hang}`: xác thực, ghi `shipping_events`,
   chống trùng lặp, chống sai thứ tự thời gian, chặn chuyển trạng thái không hợp lệ và lệch mã vận đơn.
2. Bàn giao & xuất kho thật trên ERPNext sandbox `:8081` qua `ban_giao_xuat_kho` -> `deliver_order_atomic`:
   xuất kho đúng 1 lần khi webhook lặp hoặc nhân viên đã bàn giao thủ công; giữ nguyên Single SoR (`0` đụng `ton_kho` PG).
3. Phục hồi khi ERPNext lỗi (timeout -> `unknown_timeout` + `cho_xuat_kho_ban_giao`, Stock Hold -> `manual_required` + `cong_viec`),
   tuyệt đối không giữ transaction PostgreSQL trong lúc gọi HTTP.
4. COD tách biệt 3 con số (`cod_yeu_cau_thu_ho_vnd`, `cod_hang_bao_da_thu_vnd`, `so_tien_da_thu`),
   không tự đánh dấu `da_thanh_toan`, cảnh báo lệch COD.
5. Hãng báo hủy vận đơn ngoài luồng hủy đơn (chỉ ghi nhận + tạo công việc, không tự hủy đơn/tồn/voucher),
   giao thất bại, đang hoàn / đã hoàn (tạo công việc, không tự hoàn tồn/hoàn tiền), giao đơn đã hủy.
6. Thông báo khách hàng VC-29/30 qua `_bao_khach` -> `OutboundService.queue_text` -> `outbox_jobs`,
   chống trùng, chặn hội thoại nhóm & ngoài cửa sổ 24h kênh, và dùng chung lõi giữa Webhook / Tra cứu / Đối soát.
"""
from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sys
from typing import Any
from uuid import UUID, uuid4

import asyncpg
import httpx

from agent import db
from agent.commerce.service import (
    ban_giao_xuat_kho,
    duyet_va_xac_nhan_don,
    gan_bang_chung_xac_nhan_khach,
    so_giao_dich_pg_dang_mo_trong_task,
    tao_bao_gia_song,
)
from agent.config import settings
from agent.erp.loi_v2 import LoiChuaXacDinhKetQuaERP, LoiTuChoiNghiepVuERP, PhanLoaiLoiERP
from agent.main import app
from agent.omnichannel.outbox.cua_so_gui import QuyetDinhGui
from agent.shipping import doi_soat
from agent.shipping.mock import MockShippingProvider
from agent.shipping.models import InternalShippingStatus
from agent.shipping.service import (
    tao_van_don_don_hang,
    tra_cuu_van_don_don_hang,
    xu_ly_webhook_van_chuyen,
)
from tests.conftest import bo_qua_neu_khong_co_erpnext_kiemthu, nguoi_thu


@asynccontextmanager
async def _pool_kiem_thu(csdl_url: str):
    from scripts.setup.dung_csdl_kiem_thu import dung

    await dung(csdl_url)

    async def _init_conn(conn: asyncpg.Connection) -> None:
        await conn.set_type_codec(
            "jsonb",
            encoder=lambda v: json.dumps(v, ensure_ascii=False, default=str),
            decoder=json.loads,
            schema="pg_catalog",
        )
        await conn.set_type_codec(
            "json",
            encoder=lambda v: json.dumps(v, ensure_ascii=False, default=str),
            decoder=json.loads,
            schema="pg_catalog",
        )

    pool = await asyncpg.create_pool(csdl_url, min_size=1, max_size=4, init=_init_conn)
    old_pool = db._pool
    db._pool = pool
    try:
        yield pool
    finally:
        db._pool = old_pool
        await pool.close()


async def _tao_hoi_thoai_va_don(
    pool: asyncpg.Pool,
    *,
    channel: str = "webchat",
    thread_type: int = 0,
    external_id: str | None = None,
    payable_total_vnd: int = 350_000,
    so_tien_da_thu: int = 100_000,
    phi_van_chuyen: int = 30_000,
    erp_ma_don: str | None = None,
    trang_thai: str = "da_chot",
    trang_thai_thuong_mai: str = "da_xac_nhan",
    trang_thai_giu_hang: str = "da_giu_du",
    trang_thai_van_chuyen: str = "cho_lay_hang",
    trang_thai_giao_hang: str | None = "ready_to_pick",
    ma_van_don: str | None = None,
    don_vi_van_chuyen: str | None = "ghn",
    tao_hoi_thoai: bool = True,
) -> tuple[UUID, str, UUID | None]:
    conv_id: UUID | None = None
    if tao_hoi_thoai:
        acc_id = await pool.fetchval(
            "INSERT INTO channel_accounts (channel, external_account_id, display_name) "
            "VALUES ($1, $2, 'Shop Test P2') RETURNING id",
            channel,
            f"acc-{uuid4().hex[:8]}",
        )
        contact_id = await pool.fetchval(
            "INSERT INTO contacts (display_name) VALUES ('Khach P2') RETURNING id"
        )
        ext_val = external_id or f"ext-{uuid4().hex[:8]}"
        cp_id = await pool.fetchval(
            "INSERT INTO contact_points (contact_id, channel_account_id, external_user_id, handle) "
            "VALUES ($1, $2, $3, 'Khach P2') RETURNING id",
            contact_id,
            acc_id,
            ext_val,
        )
        conv_id = await pool.fetchval(
            "INSERT INTO conversations (account_id, contact_id, contact_point_id, channel, customer_name, external_id, thread_type) "
            "VALUES ($1, $2, $3, $4, 'Khach P2', $5, $6) RETURNING id",
            acc_id,
            contact_id,
            cp_id,
            channel,
            ext_val,
            thread_type,
        )

    ma_don = f"DH-P2-{uuid4().hex[:6].upper()}"
    erp_ma_don = erp_ma_don or f"SAL-ORD-P2-{uuid4().hex[:6].upper()}"
    cod_req = max(0, payable_total_vnd - so_tien_da_thu)
    items = [{"ma": "SRM-01", "item_code": "SRM-01", "ten": "Serum B5", "so_luong": 1, "don_gia": payable_total_vnd - phi_van_chuyen}]
    tt_tt = "thanh_toan_mot_phan" if 0 < so_tien_da_thu < payable_total_vnd else ("da_thanh_toan" if so_tien_da_thu >= payable_total_vnd else "chua_thanh_toan")
    oid = await pool.fetchval(
        """
        INSERT INTO orders (
            ma_don, che_do_giao_dich, conversation_id,
            khach_ten, khach_sdt, khach_dia_chi, items,
            tong_tien, goods_subtotal_vnd, goods_net_total_vnd,
            phi_van_chuyen, payable_total_vnd, so_tien_da_thu, cod_yeu_cau_thu_ho_vnd,
            trang_thai, trang_thai_phe_duyet, trang_thai_thuong_mai,
            trang_thai_giu_hang, trang_thai_van_chuyen, trang_thai_thanh_toan,
            trang_thai_doi_tra, trang_thai_hoan_tien, trang_thai_dong_bo,
            trang_thai_giao_hang, ma_van_don, don_vi_van_chuyen, van_don_da_lay_hang,
            erp_ma_don, erp_order_revision
        ) VALUES (
            $1, 'b1_lean', $2,
            'Nguyễn Minh Anh', '0901234567', '12 Lê Lợi, Phường Bến Nghé, Quận 1, TP Hồ Chí Minh', $3::jsonb,
            $4, $5, $5,
            $6, $4, $7, $8,
            $9, 'khong_can', $10,
            $11, $12, $13,
            'khong_co', 'khong_can', 'da_dong_bo',
            $14, $15, $16, FALSE,
            $17, 1
        )
        RETURNING id
        """,
        ma_don,
        conv_id,
        items,
        payable_total_vnd,
        max(0, payable_total_vnd - phi_van_chuyen),
        phi_van_chuyen,
        so_tien_da_thu,
        cod_req,
        trang_thai,
        trang_thai_thuong_mai,
        trang_thai_giu_hang,
        trang_thai_van_chuyen,
        tt_tt,
        trang_thai_giao_hang,
        ma_van_don,
        don_vi_van_chuyen,
        erp_ma_don,
    )
    if ma_van_don:
        await pool.execute(
            """
            INSERT INTO shipping_waybill_requests (
                order_id, ma_don, provider, client_order_code, trang_thai, ma_van_don, tien_thu_ho_vnd
            ) VALUES ($1, $2, $3, $2, 'confirmed', $4, $5)
            """,
            oid,
            ma_don,
            don_vi_van_chuyen or "ghn",
            ma_van_don,
            cod_req,
        )
    return oid, ma_don, conv_id


class _FakeErpV2DeliverAdapter:
    """Adapter giả lập ERPNext v2 phục vụ kiểm thử bàn giao/xuất kho & kịch bản lỗi."""

    def __init__(self, *, mode: str = "ok") -> None:
        self.mode = mode
        self.deliver_calls: list[dict[str, Any]] = []
        self.waybill_sync_calls: list[dict[str, Any]] = []

    async def quote_order(self, *args, **kwargs):  # noqa: ANN002, ANN003
        return {}

    async def confirm_sales_order_atomic(self, *args, **kwargs):  # noqa: ANN002, ANN003
        return {}

    async def cap_nhat_van_don_sales_order(self, ma_erp, ma_van_don, don_vi, trang_thai_giao="", phi_ship=0):  # noqa: ANN001
        self.waybill_sync_calls.append({"ma_erp": ma_erp, "ma_van_don": ma_van_don, "don_vi": don_vi})
        return True, "synced"

    async def deliver_order_atomic(self, payload: dict[str, Any]) -> dict[str, Any]:
        assert so_giao_dich_pg_dang_mo_trong_task() == 0, "Cấm giữ PG TX khi gọi ERPNext deliver_order_atomic"
        self.deliver_calls.append(dict(payload))
        if self.mode == "timeout":
            raise LoiChuaXacDinhKetQuaERP(
                "Timeout khi tạo Delivery Note trên ERPNext",
                ma_loi="ERP_TIMEOUT",
            )
        if self.mode == "stock_hold":
            raise LoiTuChoiNghiepVuERP(
                "SKU SRM-01 đang bị khóa kiểm kê Stock Hold",
                ma_loi="SKU_ON_STOCK_DISCREPANCY_HOLD",
                phan_loai=PhanLoaiLoiERP.SKU_KHOA_HOAC_NGUNG_BAN,
                tx_committed=False,
                tx_rolled_back=True,
                du_lieu={"sku": "SRM-01"},
            )
        return {
            "ok": True,
            "sales_order": "SAL-ORD-P2-001",
            "delivery_note": f"MAT-DN-FAKE-{len(self.deliver_calls)}",
            "erp_order_revision": int(payload.get("expected_revision") or 1) + 1,
            "branch": "deliver_order_atomic",
        }


# ==============================================================================
# 1. Webhook HTTP GHN & GHTK: xác thực, shipping_events, chống trùng/cũ/sai thứ tự
# ==============================================================================


def test_webhook_http_ghn_ghtk_chong_trung_sai_thu_tu_va_lech_ma(csdl_kiem_thu, monkeypatch):
    async def scenario():
        monkeypatch.setattr(settings, "shipping_webhook_secret", "sec-cm05-p2")
        async with _pool_kiem_thu(csdl_kiem_thu) as pool:
            oid_ghn, ma_ghn, _ = await _tao_hoi_thoai_va_don(
                pool, ma_van_don="GHN-WH-01", don_vi_van_chuyen="ghn", tao_hoi_thoai=False
            )
            oid_ghtk, ma_ghtk, _ = await _tao_hoi_thoai_va_don(
                pool, ma_van_don="S123456.GHTK.01", don_vi_van_chuyen="ghtk", tao_hoi_thoai=False
            )

            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                # 1. Sai token -> 401
                r_401 = await client.post(
                    "/webhook/shipping/ghn?token=sai-token",
                    json={"OrderCode": "GHN-WH-01", "ClientOrderCode": ma_ghn, "Status": "picked"},
                )
                assert r_401.status_code == 401

                t0 = datetime(2026, 12, 8, 10, 0, 0, tzinfo=timezone.utc)
                # 2. GHN picked -> dang_giao + ghi shipping_events
                r_pick = await client.post(
                    "/webhook/shipping/ghn?token=sec-cm05-p2",
                    json={
                        "OrderCode": "GHN-WH-01",
                        "ClientOrderCode": ma_ghn,
                        "Status": "picked",
                        "Description": "Shipper đã lấy hàng",
                        "Time": t0.isoformat(),
                    },
                )
                assert r_pick.status_code == 200 and r_pick.json()["trang_thai_van_chuyen"] == "dang_giao"

                # 3. Trùng trạng thái `delivering` (t1 > t0) -> ignored, không ghi sự kiện trùng
                r_dup = await client.post(
                    "/webhook/shipping/ghn?token=sec-cm05-p2",
                    json={
                        "OrderCode": "GHN-WH-01",
                        "ClientOrderCode": ma_ghn,
                        "Status": "delivering",
                        "Time": (t0 + timedelta(minutes=10)).isoformat(),
                    },
                )
                assert r_dup.status_code == 200 and r_dup.json().get("ignored") is True

                # 4. Lùi mốc về `ready_to_pick` dù timestamp mới hơn -> chặn chuyển trạng thái không hợp lệ
                r_rewind = await client.post(
                    "/webhook/shipping/ghn?token=sec-cm05-p2",
                    json={
                        "OrderCode": "GHN-WH-01",
                        "ClientOrderCode": ma_ghn,
                        "Status": "ready_to_pick",
                        "Time": (t0 + timedelta(minutes=20)).isoformat(),
                    },
                )
                assert r_rewind.status_code == 200
                assert r_rewind.json().get("ignored") is True
                assert r_rewind.json().get("ly_do") == "rewind_ready_to_pick"

                # 5. Webhook cũ hơn timestamp hiện tại -> chặn stale_timestamp
                r_stale = await client.post(
                    "/webhook/shipping/ghn?token=sec-cm05-p2",
                    json={
                        "OrderCode": "GHN-WH-01",
                        "ClientOrderCode": ma_ghn,
                        "Status": "delivered",
                        "Time": (t0 - timedelta(minutes=5)).isoformat(),
                    },
                )
                assert r_stale.status_code == 200
                assert r_stale.json().get("ignored") is True
                assert r_stale.json().get("ly_do") == "stale_timestamp"

                # 6. Lệch mã vận đơn trên cùng ClientOrderCode -> chặn waybill_mismatch
                r_mismatch = await client.post(
                    "/webhook/shipping/ghn?token=sec-cm05-p2",
                    json={
                        "OrderCode": "GHN-OTHER-999",
                        "ClientOrderCode": ma_ghn,
                        "Status": "delivered",
                        "Time": (t0 + timedelta(hours=1)).isoformat(),
                    },
                )
                assert r_mismatch.status_code == 200
                assert r_mismatch.json().get("ignored") is True
                assert r_mismatch.json().get("ly_do") == "waybill_mismatch"

                # 7. GHTK: status_id=3 (picked/delivering) -> status_id=5 (đã giao / chưa đối soát)
                #    -> status_id=6 (đã đối soát COD) -> status_id=4 (bị chặn sau terminal)
                r_g1 = await client.post(
                    "/webhook/shipping/ghtk?token=sec-cm05-p2",
                    json={
                        "label_id": "S123456.GHTK.01",
                        "partner_id": ma_ghtk,
                        "status_id": 3,
                        "reason": "Đã lấy hàng",
                        "action_time": t0.isoformat(),
                    },
                )
                assert r_g1.status_code == 200 and r_g1.json()["trang_thai_van_chuyen"] == "dang_giao"

                r_g2 = await client.post(
                    "/webhook/shipping/ghtk?token=sec-cm05-p2",
                    json={
                        "label_id": "S123456.GHTK.01",
                        "partner_id": ma_ghtk,
                        "status_id": 5,
                        "pick_money": 250000,
                        "reason": "Đã giao hàng / Chưa đối soát",
                        "action_time": (t0 + timedelta(hours=3)).isoformat(),
                    },
                )
                assert r_g2.status_code == 200 and r_g2.json()["trang_thai_van_chuyen"] == "giao_thanh_cong"
                # status_id=5 là "chưa đối soát": pick_money chỉ là COD yêu cầu -> chưa ghi cod_hang_bao_da_thu_vnd!
                don_ghtk_s5 = await pool.fetchrow("SELECT * FROM orders WHERE id = $1", oid_ghtk)
                assert don_ghtk_s5["cod_hang_bao_da_thu_vnd"] is None
                assert don_ghtk_s5["trang_thai_doi_soat_cod"] == "cho_thu_ho"
                assert don_ghtk_s5["trang_thai_thanh_toan"] == "thanh_toan_mot_phan"

                # Khi GHTK gửi status_id=6 ("Đã đối soát") kèm pick_money -> mới ghi nhận COD hãng báo (chờ đối soát nội bộ)
                r_g2_cod = await client.post(
                    "/webhook/shipping/ghtk?token=sec-cm05-p2",
                    json={
                        "label_id": "S123456.GHTK.01",
                        "partner_id": ma_ghtk,
                        "status_id": 6,
                        "pick_money": 250000,
                        "reason": "Đã đối soát",
                        "action_time": (t0 + timedelta(hours=3, minutes=30)).isoformat(),
                    },
                )
                assert r_g2_cod.status_code == 200
                assert r_g2_cod.json().get("ignored") is False
                assert r_g2_cod.json().get("ly_do") == "cod_confirmation_recorded"

                r_g3 = await client.post(
                    "/webhook/shipping/ghtk?token=sec-cm05-p2",
                    json={
                        "label_id": "S123456.GHTK.01",
                        "partner_id": ma_ghtk,
                        "status_id": 4,
                        "action_time": (t0 + timedelta(hours=4)).isoformat(),
                    },
                )
                assert r_g3.status_code == 200
                assert r_g3.json().get("ignored") is True
                assert r_g3.json().get("ly_do") == "terminal_delivered"

            don_ghn = await pool.fetchrow("SELECT * FROM orders WHERE id = $1", oid_ghn)
            assert don_ghn["trang_thai_van_chuyen"] == "dang_giao"
            assert don_ghn["van_don_da_lay_hang"] is True
            evs_ghn = await pool.fetch("SELECT event_type, actor, internal_status FROM shipping_events WHERE order_id = $1", oid_ghn)
            assert len(evs_ghn) == 1
            assert evs_ghn[0]["actor"] == "webhook:ghn"
            assert evs_ghn[0]["internal_status"] == "delivering"

            don_ghtk = await pool.fetchrow("SELECT * FROM orders WHERE id = $1", oid_ghtk)
            assert don_ghtk["trang_thai_van_chuyen"] == "giao_thanh_cong"
            assert int(don_ghtk["cod_hang_bao_da_thu_vnd"]) == 250_000
            assert don_ghtk["trang_thai_doi_soat_cod"] == "hang_bao_da_thu_cho_doi_soat"
            assert don_ghtk["trang_thai_thanh_toan"] == "thanh_toan_mot_phan"

    asyncio.run(scenario())


# ==============================================================================
# 2. Bàn giao & xuất kho: ERPNext sandbox `:8081` thật, xuất kho đúng 1 lần, Single SoR
# ==============================================================================


def test_webhook_picked_xuat_kho_mot_lan_tren_erpnext_sandbox_va_tranh_trung_thu_cong(csdl_kiem_thu, monkeypatch):
    # Cần container `erpnext-kiemthu-backend` thật. Máy không có thì BỎ QUA có đếm
    # (khối cảnh báo đỏ cuối lượt) — trước đây rơi vào `assert_poc_isolation` và đỏ
    # trên mọi máy không có môi trường ấy. Container CÓ mà chốt cô lập không đạt thì
    # vẫn nổ ở `assert_poc_isolation` bên dưới: đó là sự cố an toàn, không phải thiếu máy.
    bo_qua_neu_khong_co_erpnext_kiemthu()
    poc_goc = Path(__file__).resolve().parents[3] / "docs" / "requirements-audit" / "erpnext-poc"
    # `poc_client` nằm ở `tests_poc/`; trước đây test này chỉ chèn thư mục cha và
    # sống nhờ một tệp test khác đã chèn hộ `tests_poc` — chạy riêng là ImportError.
    for poc_dir in (str(poc_goc), str(poc_goc / "tests_poc")):
        if poc_dir not in sys.path:
            sys.path.insert(0, poc_dir)
    from agent.erp.erpnext import NguonErpNext  # noqa: PLC0415
    from poc_safety import EXPECTED_SITE, EXPECTED_URL, assert_poc_isolation  # noqa: PLC0415
    from scripts.evaluation.chay_uat_kiemthu import _doc_cap_khoa, _tim_tep_token  # noqa: PLC0415
    from tests.integration.commerce.test_commerce_durable_command_va_quote import _tao_sku_kiemthu  # noqa: PLC0415
    from poc_client import ErpPocClient  # noqa: PLC0415

    assert_poc_isolation(
        url=EXPECTED_URL,
        site=EXPECTED_SITE,
        docker_project="erpnext-kiemthu",
        require_site_ready=True,
        expected_company="POC Cosmetics Co",
    )
    api_key, api_secret = _doc_cap_khoa(_tim_tep_token(None))
    poc_api = ErpPocClient(api_key, api_secret)
    sku_live = _tao_sku_kiemthu(poc_api, f"CM05-P2-{uuid4().hex[:6].upper()}", price_vnd=150_000, initial_qty=10)
    erp_live = NguonErpNext(
        goc=EXPECTED_URL,
        api_key=api_key,
        api_secret=api_secret,
        ma_kho="WH_MAIN - POC",
        pricelist="POC-PL-RETAIL",
    )

    async def scenario():
        monkeypatch.setattr(settings, "shipping_webhook_secret", "sec-live-erp")
        async with _pool_kiem_thu(csdl_kiem_thu) as pool:
            await pool.execute(
                "INSERT INTO ton_kho (ma, so_luong) VALUES ($1, 99) ON CONFLICT (ma) DO UPDATE SET so_luong = 99",
                sku_live,
            )
            admin = nguoi_thu("don.tao", "don.duyet", "don.doc", "van_chuyen.tao", "van_chuyen.ban_giao", "hoi_thoai.xem_tat_ca")
            cid_live = await pool.fetchval(
                "INSERT INTO contacts (display_name, phone) VALUES ('Khách Live POC', '0909888777') RETURNING id"
            )

            # Đơn 1: Webhook `picked` kích hoạt xuất kho `deliver_order_atomic` đúng 1 lần trên ERPNext 8081
            q1 = await tao_bao_gia_song(
                items=[{"item_code": sku_live, "qty": 1}],
                contact_id=cid_live,
                shipping_fee_vnd=25_000,
                nguoi_thuc_hien=admin,
                adapter=erp_live,
            )
            await gan_bang_chung_xac_nhan_khach(
                quote_token=q1["quote_token"],
                staff_manual_note="Khách chốt đơn test webhook picked ERPNext 8081",
                nguoi_thuc_hien=admin,
            )
            don1 = await duyet_va_xac_nhan_don(
                quote_token=q1["quote_token"],
                khach_ten="Lê Thu Hà",
                khach_sdt="0909888777",
                khach_dia_chi="18 Đồng Khởi, Phường Bến Nghé, Quận 1, TP Hồ Chí Minh",
                send_notification=False,
                nguoi_thuc_hien=admin,
                adapter=erp_live,
            )
            oid1 = UUID(don1["order_id"])
            wb1 = await tao_van_don_don_hang(
                order_id=oid1,
                nguoi_thuc_hien=admin,
                provider=MockShippingProvider(code="ghn"),
                erp_adapter=erp_live,
            )
            assert wb1["ok"] is True and wb1["ma_van_don"]

            t1 = datetime.now(timezone.utc)
            kq_wh1 = await xu_ly_webhook_van_chuyen(
                "ghn",
                {"OrderCode": wb1["ma_van_don"], "ClientOrderCode": don1["ma_don"], "Status": "picked", "Time": t1.isoformat()},
                {},
                query_token="sec-live-erp",
                erp_adapter=erp_live,
            )
            assert kq_wh1["ok"] is True
            assert kq_wh1["handoff"]["ok"] is True
            dn1 = kq_wh1["handoff"]["erp_delivery_note"]
            assert dn1 and str(dn1).startswith("MAT-DN-")

            # Phát lại webhook `picked` và `delivering` -> KHÔNG xuất kho lần 2!
            kq_wh1_dup = await xu_ly_webhook_van_chuyen(
                "ghn",
                {"OrderCode": wb1["ma_van_don"], "ClientOrderCode": don1["ma_don"], "Status": "delivering", "Time": (t1 + timedelta(minutes=5)).isoformat()},
                {},
                query_token="sec-live-erp",
                erp_adapter=erp_live,
            )
            assert kq_wh1_dup.get("ignored") is True
            so_lenh_dlv_1 = await pool.fetchval(
                "SELECT COUNT(*) FROM commerce_commands WHERE order_id = $1 AND command_type = 'deliver_order'",
                oid1,
            )
            assert int(so_lenh_dlv_1) == 1
            don1_db = await pool.fetchrow("SELECT * FROM orders WHERE id = $1", oid1)
            assert don1_db["erp_delivery_note"] == dn1
            assert don1_db["trang_thai_giu_hang"] == "da_xuat_kho"
            assert don1_db["trang_thai_thuong_mai"] == "da_ban_giao"
            assert don1_db["trang_thai_van_chuyen"] == "dang_giao"
            # Bảo toàn Single SoR: `ton_kho` PG không bị đụng!
            assert int(await pool.fetchval("SELECT so_luong FROM ton_kho WHERE ma = $1", sku_live)) == 99

            # Đơn 2: Nhân viên bàn giao thủ công TRƯỚC, sau đó webhook `picked` tới -> không xuất kho lần 2!
            q2 = await tao_bao_gia_song(
                items=[{"item_code": sku_live, "qty": 1}],
                contact_id=cid_live,
                shipping_fee_vnd=25_000,
                nguoi_thuc_hien=admin,
                adapter=erp_live,
            )
            await gan_bang_chung_xac_nhan_khach(
                quote_token=q2["quote_token"],
                staff_manual_note="Khách chốt đơn test bàn giao thủ công trước webhook",
                nguoi_thuc_hien=admin,
            )
            don2 = await duyet_va_xac_nhan_don(
                quote_token=q2["quote_token"],
                khach_ten="Trần Gia Bảo",
                khach_sdt="0909777666",
                khach_dia_chi="45 Nguyễn Huệ, Phường Bến Nghé, Quận 1, TP Hồ Chí Minh",
                send_notification=False,
                nguoi_thuc_hien=admin,
                adapter=erp_live,
            )
            oid2 = UUID(don2["order_id"])
            wb2 = await tao_van_don_don_hang(
                order_id=oid2,
                nguoi_thuc_hien=admin,
                provider=MockShippingProvider(code="ghn"),
                erp_adapter=erp_live,
            )
            dlv_manual = await ban_giao_xuat_kho(
                order_id=oid2,
                expected_revision=int(don2["erp_order_revision"]),
                bang_chung_ban_giao={"handoff_source": "staff_handover_scan", "handoff_ref": f"SCAN-{wb2['ma_van_don']}"},
                send_notification=False,
                nguoi_thuc_hien=admin,
                adapter=erp_live,
            )
            dn2_manual = dlv_manual["erp_delivery_note"]
            assert dn2_manual

            kq_wh2 = await xu_ly_webhook_van_chuyen(
                "ghn",
                {"OrderCode": wb2["ma_van_don"], "ClientOrderCode": don2["ma_don"], "Status": "picked"},
                {},
                query_token="sec-live-erp",
                erp_adapter=erp_live,
            )
            assert kq_wh2["ok"] is True
            assert kq_wh2["handoff"]["already_handed_off"] is True
            assert kq_wh2["handoff"]["erp_delivery_note"] == dn2_manual
            so_lenh_dlv_2 = await pool.fetchval(
                "SELECT COUNT(*) FROM commerce_commands WHERE order_id = $1 AND command_type = 'deliver_order'",
                oid2,
            )
            assert int(so_lenh_dlv_2) == 1

    asyncio.run(scenario())


# ==============================================================================
# 3. Phục hồi khi ERPNext timeout / Stock Hold trong bước xuất kho từ webhook
# ==============================================================================


def test_webhook_picked_erp_timeout_va_stock_hold_bao_toan_doi_soat(csdl_kiem_thu, monkeypatch):
    async def scenario():
        monkeypatch.setattr(settings, "shipping_webhook_secret", "sec-erp-err")
        async with _pool_kiem_thu(csdl_kiem_thu) as pool:
            # Kịch bản A: ERPNext timeout -> giữ `unknown_timeout` + `cho_xuat_kho_ban_giao` cho reconcile_worker
            oid_to, ma_to, _ = await _tao_hoi_thoai_va_don(
                pool, ma_van_don="GHN-TO-01", don_vi_van_chuyen="ghn", tao_hoi_thoai=False
            )
            erp_to = _FakeErpV2DeliverAdapter(mode="timeout")
            kq_to = await xu_ly_webhook_van_chuyen(
                "ghn",
                {"OrderCode": "GHN-TO-01", "ClientOrderCode": ma_to, "Status": "picked"},
                {},
                query_token="sec-erp-err",
                erp_adapter=erp_to,
            )
            assert kq_to["ok"] is True
            assert kq_to["trang_thai_van_chuyen"] == "dang_giao"
            assert kq_to["handoff"]["khong_ro_ket_qua"] is True
            assert len(erp_to.deliver_calls) == 1

            don_to = await pool.fetchrow("SELECT * FROM orders WHERE id = $1", oid_to)
            assert don_to["trang_thai_giu_hang"] == "cho_xuat_kho_ban_giao"
            cmd_to = await pool.fetchrow(
                "SELECT status, command_type FROM commerce_commands WHERE order_id = $1 ORDER BY created_at DESC LIMIT 1",
                oid_to,
            )
            assert cmd_to["command_type"] == "deliver_order" and cmd_to["status"] == "unknown_timeout"

            # Kịch bản B: ERPNext Stock Hold (`SKU_ON_STOCK_DISCREPANCY_HOLD`) -> `manual_required` + tạo công việc mức cao
            oid_hold, ma_hold, _ = await _tao_hoi_thoai_va_don(
                pool, ma_van_don="GHN-HOLD-01", don_vi_van_chuyen="ghn", tao_hoi_thoai=False
            )
            erp_hold = _FakeErpV2DeliverAdapter(mode="stock_hold")
            kq_hold = await xu_ly_webhook_van_chuyen(
                "ghn",
                {"OrderCode": "GHN-HOLD-01", "ClientOrderCode": ma_hold, "Status": "picked"},
                {},
                query_token="sec-erp-err",
                erp_adapter=erp_hold,
            )
            assert kq_hold["ok"] is True
            assert kq_hold["handoff"]["ok"] is False
            assert kq_hold["handoff"]["ma_loi"] == "SKU_ON_STOCK_DISCREPANCY_HOLD"
            don_hold = await pool.fetchrow("SELECT * FROM orders WHERE id = $1", oid_hold)
            assert don_hold["trang_thai_giu_hang"] == "cho_xuat_kho_ban_giao"
            assert don_hold["trang_thai_dong_bo"] == "can_xu_ly_thu_cong"
            cv_hold = await pool.fetchrow(
                "SELECT tieu_de, uu_tien FROM cong_viec WHERE khoa_chong_trung = $1",
                f"don_hang:xuat_kho_van_chuyen:{ma_hold}",
            )
            assert cv_hold is not None and cv_hold["uu_tien"] == "cao"

    asyncio.run(scenario())


# ==============================================================================
# 4. COD tách 3 con số, không tự đánh dấu đã thanh toán & cảnh báo lệch COD
# ==============================================================================


def test_webhook_delivered_cap_nhat_cod_khong_tu_thanh_toan_va_canh_bao_lech(csdl_kiem_thu, monkeypatch):
    async def scenario():
        monkeypatch.setattr(settings, "shipping_webhook_secret", "sec-cod")
        erp_ok = _FakeErpV2DeliverAdapter(mode="ok")
        async with _pool_kiem_thu(csdl_kiem_thu) as pool:
            # Đơn 1: GHN `delivered` chỉ có `CODAmount` nhưng CHƯA có `CODTransferDate` -> KHÔNG ghi nhận đã thu COD!
            t0 = datetime(2026, 12, 9, 8, 0, 0, tzinfo=timezone.utc)
            oid1, ma1, _ = await _tao_hoi_thoai_va_don(
                pool,
                payable_total_vnd=400_000,
                so_tien_da_thu=100_000,
                ma_van_don="GHN-COD-OK",
                tao_hoi_thoai=False,
            )
            kq1_unconfirmed = await xu_ly_webhook_van_chuyen(
                "ghn",
                {
                    "OrderCode": "GHN-COD-OK",
                    "ClientOrderCode": ma1,
                    "Status": "delivered",
                    "CODAmount": 300000,
                    "Time": t0.isoformat(),
                },
                {},
                query_token="sec-cod",
                erp_adapter=erp_ok,
            )
            assert kq1_unconfirmed["ok"] is True
            assert kq1_unconfirmed["cod"]["confirmed"] is False
            assert kq1_unconfirmed["cod"]["payment_auto_marked"] is False
            assert kq1_unconfirmed["cod"]["reason"] == "missing_carrier_cod_confirmation"
            don1_pre = await pool.fetchrow("SELECT * FROM orders WHERE id = $1", oid1)
            assert int(don1_pre["cod_yeu_cau_thu_ho_vnd"]) == 300_000
            assert don1_pre["cod_hang_bao_da_thu_vnd"] is None
            assert int(don1_pre["so_tien_da_thu"]) == 100_000
            assert don1_pre["trang_thai_doi_soat_cod"] == "cho_thu_ho"
            assert don1_pre["trang_thai_thanh_toan"] == "thanh_toan_mot_phan"
            assert int(await pool.fetchval("SELECT COUNT(*) FROM payment_transactions WHERE order_id = $1", oid1)) == 0

            # Khi GHN gửi tiếp kèm `CODTransferDate` xác nhận đối soát/chuyển tiền COD -> mới ghi nhận `cod_hang_bao_da_thu_vnd`
            kq1_confirmed = await xu_ly_webhook_van_chuyen(
                "ghn",
                {
                    "OrderCode": "GHN-COD-OK",
                    "ClientOrderCode": ma1,
                    "Status": "delivered",
                    "CODAmount": 300000,
                    "CODTransferDate": (t0 + timedelta(hours=2)).isoformat(),
                    "Time": (t0 + timedelta(hours=2)).isoformat(),
                },
                {},
                query_token="sec-cod",
                erp_adapter=erp_ok,
            )
            assert kq1_confirmed["ok"] is True
            assert kq1_confirmed["ignored"] is False
            assert kq1_confirmed["ly_do"] == "cod_confirmation_recorded"
            assert kq1_confirmed["cod"]["payment_auto_marked"] is False
            don1 = await pool.fetchrow("SELECT * FROM orders WHERE id = $1", oid1)
            assert int(don1["cod_yeu_cau_thu_ho_vnd"]) == 300_000
            assert int(don1["cod_hang_bao_da_thu_vnd"]) == 300_000
            assert int(don1["so_tien_da_thu"]) == 100_000
            assert don1["trang_thai_doi_soat_cod"] == "hang_bao_da_thu_cho_doi_soat"
            assert don1["trang_thai_thanh_toan"] == "thanh_toan_mot_phan"
            assert int(await pool.fetchval("SELECT COUNT(*) FROM payment_transactions WHERE order_id = $1", oid1)) == 0

            # Phát lại cùng webhook COD đã xác nhận -> idempotent ignore, không ghi trùng
            kq1_replay = await xu_ly_webhook_van_chuyen(
                "ghn",
                {
                    "OrderCode": "GHN-COD-OK",
                    "ClientOrderCode": ma1,
                    "Status": "delivered",
                    "CODAmount": 300000,
                    "CODTransferDate": (t0 + timedelta(hours=2)).isoformat(),
                    "Time": (t0 + timedelta(hours=3)).isoformat(),
                },
                {},
                query_token="sec-cod",
                erp_adapter=erp_ok,
            )
            assert kq1_replay["ignored"] is True and kq1_replay["ly_do"] == "duplicate"

            # Đơn 2: yêu cầu thu 300k nhưng hãng xác nhận chuyển COD chỉ 250k -> ghi nhận 250k + tạo công việc lệch COD
            oid2, ma2, _ = await _tao_hoi_thoai_va_don(
                pool,
                payable_total_vnd=300_000,
                so_tien_da_thu=0,
                ma_van_don="GHN-COD-LECH",
                tao_hoi_thoai=False,
            )
            kq2 = await xu_ly_webhook_van_chuyen(
                "ghn",
                {
                    "OrderCode": "GHN-COD-LECH",
                    "ClientOrderCode": ma2,
                    "Status": "delivered",
                    "CODAmount": 250000,
                    "CODTransferDate": (t0 + timedelta(hours=1)).isoformat(),
                },
                {},
                query_token="sec-cod",
                erp_adapter=erp_ok,
            )
            assert kq2["ok"] is True
            don2 = await pool.fetchrow("SELECT * FROM orders WHERE id = $1", oid2)
            assert int(don2["cod_yeu_cau_thu_ho_vnd"]) == 300_000
            assert int(don2["cod_hang_bao_da_thu_vnd"]) == 250_000
            assert int(don2["so_tien_da_thu"]) == 0
            assert don2["trang_thai_doi_soat_cod"] == "hang_bao_da_thu_cho_doi_soat"
            assert don2["trang_thai_thanh_toan"] == "chua_thanh_toan"
            cv_lech = await pool.fetchrow(
                "SELECT tieu_de, uu_tien FROM cong_viec WHERE khoa_chong_trung = $1",
                f"don_hang:lech_cod:{ma2}",
            )
            assert cv_lech is not None and cv_lech["uu_tien"] == "cao"

            # Đơn 3: webhook `delivered` hoàn toàn KHÔNG có trường COD nào -> KHÔNG fallback sang COD yêu cầu (300k)
            oid3, ma3, _ = await _tao_hoi_thoai_va_don(
                pool,
                payable_total_vnd=300_000,
                so_tien_da_thu=0,
                ma_van_don="GHN-COD-MISSING",
                tao_hoi_thoai=False,
            )
            kq3 = await xu_ly_webhook_van_chuyen(
                "ghn",
                {"OrderCode": "GHN-COD-MISSING", "ClientOrderCode": ma3, "Status": "delivered"},
                {},
                query_token="sec-cod",
                erp_adapter=erp_ok,
            )
            assert kq3["ok"] is True
            assert kq3["cod"]["confirmed"] is False
            don3 = await pool.fetchrow("SELECT * FROM orders WHERE id = $1", oid3)
            assert int(don3["cod_yeu_cau_thu_ho_vnd"]) == 300_000
            assert don3["cod_hang_bao_da_thu_vnd"] is None
            assert don3["trang_thai_doi_soat_cod"] == "cho_thu_ho"
            assert don3["trang_thai_thanh_toan"] == "chua_thanh_toan"
            assert int(await pool.fetchval("SELECT COUNT(*) FROM payment_transactions WHERE order_id = $1", oid3)) == 0

    asyncio.run(scenario())


# ==============================================================================
# 5. Hủy vận đơn ngoài luồng, giao thất bại, hoàn hàng (không tự hoàn tồn/tiền) & giao đơn đã hủy
# ==============================================================================


def test_webhook_huy_ngoai_luong_giao_that_bai_hoan_hang_va_giao_don_da_huy(csdl_kiem_thu, monkeypatch):
    async def scenario():
        monkeypatch.setattr(settings, "shipping_webhook_secret", "sec-exc")
        erp_ok = _FakeErpV2DeliverAdapter(mode="ok")
        async with _pool_kiem_thu(csdl_kiem_thu) as pool:
            await pool.execute(
                "INSERT INTO ton_kho (ma, so_luong) VALUES ('SRM-01', 40) ON CONFLICT (ma) DO UPDATE SET so_luong = 40"
            )

            # 1. Hãng báo hủy vận đơn ngoài luồng hủy đơn -> KHÔNG hủy đơn, KHÔNG đụng tồn/voucher, KHÔNG nhắn hủy đơn
            oid_c, ma_c, conv_c = await _tao_hoi_thoai_va_don(
                pool, ma_van_don="GHN-EXT-CANCEL", tao_hoi_thoai=True
            )
            kq_c = await xu_ly_webhook_van_chuyen(
                "ghn",
                {"OrderCode": "GHN-EXT-CANCEL", "ClientOrderCode": ma_c, "Status": "cancel", "Description": "Hãng tự hủy do quá hạn"},
                {},
                query_token="sec-exc",
                erp_adapter=erp_ok,
            )
            assert kq_c["ok"] is True and kq_c["can_nguoi_xem"] is True
            don_c = await pool.fetchrow("SELECT * FROM orders WHERE id = $1", oid_c)
            assert don_c["trang_thai_van_chuyen"] == "da_huy_van_don"
            assert don_c["trang_thai"] == "da_chot"
            assert don_c["trang_thai_thuong_mai"] == "da_xac_nhan"
            assert don_c["trang_thai_giu_hang"] == "da_giu_du"
            assert int(await pool.fetchval("SELECT so_luong FROM ton_kho WHERE ma = 'SRM-01'")) == 40
            assert int(await pool.fetchval("SELECT COUNT(*) FROM outbox_jobs WHERE conversation_id = $1", conv_c)) == 0
            cv_c = await pool.fetchrow(
                "SELECT uu_tien FROM cong_viec WHERE khoa_chong_trung = $1",
                f"don_hang:van_don_huy_ngoai_luong:{ma_c}",
            )
            assert cv_c is not None and cv_c["uu_tien"] == "cao"
            wb_c = await pool.fetchrow("SELECT trang_thai FROM shipping_waybill_requests WHERE order_id = $1", oid_c)
            assert wb_c["trang_thai"] == "cancelled"

            # 2. Giao thất bại -> Đang hoàn -> Đã hoàn: tạo việc + Outbox, KHÔNG tự hoàn tồn / hoàn tiền / hủy đơn thương mại
            oid_r, ma_r, conv_r = await _tao_hoi_thoai_va_don(
                pool, ma_van_don="GHN-RET-01", tao_hoi_thoai=True
            )
            t0 = datetime(2026, 12, 8, 8, 0, 0, tzinfo=timezone.utc)
            await xu_ly_webhook_van_chuyen(
                "ghn",
                {"OrderCode": "GHN-RET-01", "ClientOrderCode": ma_r, "Status": "delivery_fail", "Description": "Khách không nghe máy", "Time": t0.isoformat()},
                {},
                query_token="sec-exc",
                erp_adapter=erp_ok,
            )
            await xu_ly_webhook_van_chuyen(
                "ghn",
                {"OrderCode": "GHN-RET-01", "ClientOrderCode": ma_r, "Status": "returning", "Time": (t0 + timedelta(hours=1)).isoformat()},
                {},
                query_token="sec-exc",
                erp_adapter=erp_ok,
            )
            await xu_ly_webhook_van_chuyen(
                "ghn",
                {"OrderCode": "GHN-RET-01", "ClientOrderCode": ma_r, "Status": "returned", "Time": (t0 + timedelta(hours=2)).isoformat()},
                {},
                query_token="sec-exc",
                erp_adapter=erp_ok,
            )
            don_r = await pool.fetchrow("SELECT * FROM orders WHERE id = $1", oid_r)
            assert don_r["trang_thai_van_chuyen"] == "da_hoan"
            assert don_r["trang_thai_thuong_mai"] == "da_ban_giao"
            assert don_r["trang_thai_hoan_tien"] == "khong_can"
            assert int(await pool.fetchval("SELECT so_luong FROM ton_kho WHERE ma = 'SRM-01'")) == 40
            assert int(await pool.fetchval("SELECT COUNT(*) FROM kho_bien_dong WHERE ma_don = $1", ma_r)) == 0
            cvs_r = {
                r["khoa_chong_trung"]
                for r in await pool.fetch("SELECT khoa_chong_trung FROM cong_viec WHERE khoa_chong_trung IS NOT NULL")
            }
            assert "van_chuyen:that_bai:GHN-RET-01:delivery_fail" in cvs_r
            assert f"don_hang:dang_hoan:{ma_r}" in cvs_r
            assert f"don_hang:kiem_hang_hoan:{ma_r}" in cvs_r
            outbox_keys_r = {
                r["idempotency_key"]
                for r in await pool.fetch("SELECT idempotency_key FROM outbox_jobs WHERE conversation_id = $1", conv_r)
            }
            assert outbox_keys_r == {
                "vandon-giaothatbai:GHN-RET-01:delivery_fail",
                "vandon-danghoan:GHN-RET-01",
                "vandon-dahoan:GHN-RET-01",
            }

            # 3. Đơn đã hủy mà hãng báo đã giao -> giữ nguyên `da_huy`, sinh việc bất thường
            oid_h, ma_h, _ = await _tao_hoi_thoai_va_don(
                pool,
                ma_van_don="GHN-DEL-CANCELLED",
                trang_thai="da_huy",
                trang_thai_thuong_mai="da_huy",
                trang_thai_van_chuyen="da_huy_van_don",
                trang_thai_giao_hang="cancelled",
                tao_hoi_thoai=False,
            )
            kq_h = await xu_ly_webhook_van_chuyen(
                "ghn",
                {"OrderCode": "GHN-DEL-CANCELLED", "ClientOrderCode": ma_h, "Status": "delivered"},
                {},
                query_token="sec-exc",
                erp_adapter=erp_ok,
            )
            assert kq_h["ok"] is True and kq_h["can_nguoi_xem"] is True
            don_h = await pool.fetchrow("SELECT trang_thai, trang_thai_thuong_mai FROM orders WHERE id = $1", oid_h)
            assert don_h["trang_thai"] == "da_huy" and don_h["trang_thai_thuong_mai"] == "da_huy"
            assert await pool.fetchval(
                "SELECT 1 FROM cong_viec WHERE khoa_chong_trung = $1",
                "don_hang:giao_don_da_huy:GHN-DEL-CANCELLED",
            ) == 1

    asyncio.run(scenario())


# ==============================================================================
# 6. Outbox VC-29/30, điều kiện kênh (nhóm / cửa sổ 24h) & dùng chung lõi Tra cứu + Đối soát
# ==============================================================================


def test_outbox_vc29_vc30_dieu_kien_kenh_va_dung_chung_loi_tra_cuu_doi_soat(csdl_kiem_thu, monkeypatch):
    async def scenario():
        monkeypatch.setattr(settings, "shipping_webhook_secret", "sec-outbox")
        admin = nguoi_thu("van_chuyen.tao", "van_chuyen.doc", "don.doc", "hoi_thoai.xem_tat_ca")
        erp_ok = _FakeErpV2DeliverAdapter(mode="ok")
        prov = MockShippingProvider(code="ghn", name="GHN Mock")

        async with _pool_kiem_thu(csdl_kiem_thu) as pool:
            # 1. Tạo vận đơn -> gửi VC-29 `vandon-tao:{ma_van_don}` qua Outbox (không LLM, không trùng)
            oid1, ma1, conv1 = await _tao_hoi_thoai_va_don(
                pool, channel="webchat", ma_van_don=None, trang_thai_van_chuyen="chua_tao_van_don", trang_thai_giao_hang=None
            )
            kq_tao = await tao_van_don_don_hang(
                order_id=oid1, nguoi_thuc_hien=admin, provider=prov, erp_adapter=erp_ok
            )
            ma_vd1 = kq_tao["ma_van_don"]
            jobs_1 = await pool.fetch(
                "SELECT idempotency_key, payload FROM outbox_jobs WHERE conversation_id = $1",
                conv1,
            )
            assert [j["idempotency_key"] for j in jobs_1] == [f"vandon-tao:{ma_vd1}"]
            assert ma_vd1 in jobs_1[0]["payload"]["text"]

            # Gọi tạo lại (idempotent replay) -> vẫn đúng 1 job Outbox
            await tao_van_don_don_hang(order_id=oid1, nguoi_thuc_hien=admin, provider=prov, erp_adapter=erp_ok)
            assert int(await pool.fetchval("SELECT COUNT(*) FROM outbox_jobs WHERE conversation_id = $1", conv1)) == 1

            # 2. Tra cứu chủ động (`refresh=True`) thấy hãng đã giao (`delivered`) -> dùng chung lõi: xuất kho + giữ COD chưa xác nhận + VC-30!
            prov._storage[ma_vd1]["trang_thai_goc"] = "delivered"
            prov._storage[ma_vd1]["trang_thai_noi_bo"] = InternalShippingStatus.DELIVERED
            kq_tc = await tra_cuu_van_don_don_hang(
                order_id=oid1, refresh=True, nguoi_thuc_hien=admin, provider=prov, erp_adapter=erp_ok
            )
            assert kq_tc["trang_thai_van_chuyen"] == "giao_thanh_cong"
            don1_after = await pool.fetchrow("SELECT * FROM orders WHERE id = $1", oid1)
            assert don1_after["erp_delivery_note"] == "MAT-DN-FAKE-1"
            assert don1_after["cod_hang_bao_da_thu_vnd"] is None
            assert don1_after["trang_thai_doi_soat_cod"] == "cho_thu_ho"
            assert don1_after["trang_thai_thanh_toan"] == "thanh_toan_mot_phan"
            keys_1 = {
                r["idempotency_key"]
                for r in await pool.fetch("SELECT idempotency_key FROM outbox_jobs WHERE conversation_id = $1", conv1)
            }
            assert keys_1 == {f"vandon-tao:{ma_vd1}", f"vandon-dagiao:{ma_vd1}"}

            # 3. Đối soát (`doi_soat_mot_yeu_cau`) khôi phục vận đơn timeout -> gửi VC-29!
            oid_ds, ma_ds, conv_ds = await _tao_hoi_thoai_va_don(
                pool, channel="webchat", ma_van_don=None, trang_thai_van_chuyen="cho_doi_soat_van_don", trang_thai_giao_hang=None
            )
            await pool.execute(
                """
                INSERT INTO shipping_waybill_requests (order_id, ma_don, provider, client_order_code, trang_thai, doi_soat_tiep_luc)
                VALUES ($1, $2, 'ghn', $2, 'unknown_timeout', now() - interval '1 minute')
                """,
                oid_ds,
                ma_ds,
            )
            prov._by_client_code[ma_ds] = "GHN-DS-VC29"
            prov._storage["GHN-DS-VC29"] = {
                "ma_don": ma_ds,
                "ma_van_don": "GHN-DS-VC29",
                "phi_van_chuyen": 25000,
                "trang_thai_goc": "ready_to_pick",
                "trang_thai_noi_bo": InternalShippingStatus.READY_TO_PICK,
            }
            viec = await doi_soat._nhan_viec_doi_soat(ma_ds, bo_qua_lich_hen=True)
            kq_ds = await doi_soat.doi_soat_mot_yeu_cau(viec, actor="reconcile_worker", provider=prov)
            assert kq_ds["trang_thai"] == "reconciled"
            assert await pool.fetchval(
                "SELECT idempotency_key FROM outbox_jobs WHERE conversation_id = $1",
                conv_ds,
            ) == "vandon-tao:GHN-DS-VC29"

            # 4. Hội thoại NHÓM -> chặn gửi tin Outbox, ghi log `shipping.bao_khach_bo_qua`
            oid_grp, ma_grp, conv_grp = await _tao_hoi_thoai_va_don(
                pool, channel="zalo", thread_type=1, external_id="group:zalo-999", ma_van_don="GHN-GRP-01"
            )
            kq_grp = await xu_ly_webhook_van_chuyen(
                "ghn",
                {"OrderCode": "GHN-GRP-01", "ClientOrderCode": ma_grp, "Status": "picked"},
                {},
                query_token="sec-outbox",
                erp_adapter=erp_ok,
            )
            assert kq_grp["notification"]["queued"] is False
            assert kq_grp["notification"]["reason"] == "unroutable_or_group"
            assert int(await pool.fetchval("SELECT COUNT(*) FROM outbox_jobs WHERE conversation_id = $1", conv_grp)) == 0

            # 5. Ngoài cửa sổ gửi tin của kênh (ví dụ Meta > 24h) -> chặn xếp hàng Outbox, ghi log `shipping.bao_khach_ngoai_cua_so`
            oid_win, ma_win, conv_win = await _tao_hoi_thoai_va_don(
                pool, channel="messenger", ma_van_don="GHN-WIN-01"
            )
            from agent.omnichannel.outbox import cua_so_gui as _cua_so_mod

            async def _fake_ngoai_cua_so(_cid, loai="chu"):  # noqa: ANN001
                return QuyetDinhGui(False, ly_do="Khách nhắn lần cuối đã hơn 24 giờ.")

            monkeypatch.setattr(_cua_so_mod, "xet_tin_nhan_vien", _fake_ngoai_cua_so)
            kq_win = await xu_ly_webhook_van_chuyen(
                "ghn",
                {"OrderCode": "GHN-WIN-01", "ClientOrderCode": ma_win, "Status": "picked"},
                {},
                query_token="sec-outbox",
                erp_adapter=erp_ok,
            )
            assert kq_win["notification"]["queued"] is False
            assert kq_win["notification"]["reason"] == "outside_channel_window"
            # Lý do phải là câu của hàm GIẢ: bảo đảm điểm patch
            # (`agent.omnichannel.outbox.cua_so_gui`, nơi `hau_ky._bao_khach` tra tên)
            # còn trúng — hội thoại mới tinh thì hàm thật cũng có thể tự từ chối,
            # và khi ấy test xanh mà không còn kiểm gì về cửa sổ 24 giờ.
            assert kq_win["notification"]["ly_do"] == "Khách nhắn lần cuối đã hơn 24 giờ."
            assert int(await pool.fetchval("SELECT COUNT(*) FROM outbox_jobs WHERE conversation_id = $1", conv_win)) == 0

    asyncio.run(scenario())
