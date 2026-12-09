"""Kiểm thử API, RBAC, phạm vi kênh & bảo mật webhook cho WP-CM-05 Phase 3."""
from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
import json
from uuid import UUID, uuid4

import asyncpg
import httpx

from agent import cau_hinh_dong, db
from agent.config import settings
from agent.main import app


@asynccontextmanager
async def _pool_kiem_thu(url: str):
    from scripts.dung_csdl_kiem_thu import dung

    await dung(url)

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

    pool = await asyncpg.create_pool(url, min_size=1, max_size=4, init=_init_conn)
    old_pool = db._pool
    db._pool = pool
    try:
        await cau_hinh_dong.nap()
        yield pool
    finally:
        db._pool = old_pool
        await pool.close()


async def _dang_nhap_cookie(pool, *, quyen: list[str], xem_tat_ca: bool = True) -> tuple[UUID, dict[str, str]]:
    """Tạo người dùng + phiên đăng nhập thật trong CSDL tạm để kiểm tra qua HTTP router."""
    from agent.api.phu_thuoc import TEN_COOKIE
    from agent.core import xac_thuc

    ten_dn = f"u_{uuid4().hex[:8]}"
    role_id = uuid4()
    ds_quyen = list(quyen)
    if xem_tat_ca and "hoi_thoai.xem_tat_ca" not in ds_quyen:
        ds_quyen.append("hoi_thoai.xem_tat_ca")

    await pool.execute(
        "INSERT INTO vai_tro (id, ten, he_thong, dang_dung) VALUES ($1, $2, FALSE, TRUE)",
        role_id,
        f"Vai trò test {role_id.hex[:8]}",
    )
    for q in ds_quyen:
        await pool.execute("INSERT INTO vai_tro_quyen (vai_tro_id, quyen) VALUES ($1, $2)", role_id, q)

    nd = await xac_thuc.tao_nguoi_dung(
        ten_dn,
        "MatKhauTest#2026",
        ho_ten="Nhân viên test",
        vai_tro="nhan_vien",
        gan_vai_tro_dung_san=False,
        ghi_nhat_ky=False,
    )
    uid = UUID(nd["id"])
    await pool.execute(
        "INSERT INTO nguoi_dung_vai_tro (nguoi_dung_id, vai_tro_id) VALUES ($1, $2)",
        uid,
        role_id,
    )
    token = await xac_thuc.dang_nhap(ten_dn, "MatKhauTest#2026")
    assert token is not None
    return uid, {TEN_COOKIE: token}


async def _seed_don(
    pool,
    *,
    ma_van_don: str | None = None,
    don_vi: str | None = "ghn",
    trang_thai_vc: str = "cho_lay_hang",
    trang_thai_giao: str | None = "ready_to_pick",
    trang_thai_tm: str = "da_xac_nhan",
    trang_thai_pd: str = "khong_can",
    trang_thai_don: str = "da_chot",
    erp_ma_don: str | None = None,
    erp_dn: str | None = None,
    van_don_da_lay_hang: bool = False,
    wb_status: str | None = "confirmed",
    khach_ten: str = "Nguyễn Thu Trang",
    khach_sdt: str = "0909123456",
    payable_vnd: int = 400_000,
    da_thu_vnd: int = 100_000,
    cod_hang_bao: int | None = None,
    tt_cod: str = "cho_thu_ho",
    khoi_luong_gram: int = 450,
    channel_account_id: UUID | None = None,
) -> tuple[UUID, str]:
    ma_don = f"DH-P3-{uuid4().hex[:6].upper()}"
    erp_ma_don = erp_ma_don or f"SAL-ORD-P3-{uuid4().hex[:6].upper()}"
    cid = await pool.fetchval(
        "INSERT INTO contacts (display_name, phone) VALUES ($1, $2) RETURNING id",
        khach_ten,
        khach_sdt,
    )
    conv_id = None
    if channel_account_id is not None:
        ext_id = f"ext-{uuid4().hex[:8]}"
        cp_id = await pool.fetchval(
            """
            INSERT INTO contact_points (contact_id, channel_account_id, external_user_id, handle)
            VALUES ($1, $2, $3, $4)
            RETURNING id
            """,
            cid,
            channel_account_id,
            ext_id,
            khach_ten,
        )
        conv_id = await pool.fetchval(
            """
            INSERT INTO conversations (channel, nen_tang, account_id, contact_id, contact_point_id, external_id, customer_name, status)
            VALUES ('webchat', 'webchat', $1, $2, $3, $4, $5, 'open')
            RETURNING id
            """,
            channel_account_id,
            cid,
            cp_id,
            ext_id,
            khach_ten,
        )
    cod_req = max(0, payable_vnd - da_thu_vnd)
    tt_pay = "da_thanh_toan" if da_thu_vnd >= payable_vnd else ("thanh_toan_mot_phan" if da_thu_vnd > 0 else "chua_thanh_toan")
    oid = await pool.fetchval(
        """
        INSERT INTO orders (
            ma_don, conversation_id, contact_id, channel, che_do_giao_dich,
            khach_ten, khach_sdt, khach_dia_chi,
            items, tong_tien, payable_total_vnd, phi_van_chuyen,
            so_tien_da_thu, cod_yeu_cau_thu_ho_vnd, cod_hang_bao_da_thu_vnd,
            trang_thai_doi_soat_cod, trang_thai, trang_thai_phe_duyet,
            trang_thai_thuong_mai, trang_thai_giu_hang, trang_thai_van_chuyen,
            trang_thai_giao_hang, trang_thai_thanh_toan, trang_thai_dong_bo,
            ma_van_don, don_vi_van_chuyen, van_don_da_lay_hang,
            erp_ma_don, erp_delivery_note, erp_order_revision,
            ngay_du_kien_giao, cap_nhat_van_chuyen_luc
        ) VALUES (
            $1, $2, $3, 'webchat', 'b1_lean',
            $4, $5, '12 Lê Lợi, Phường Bến Nghé, Quận 1, TP Hồ Chí Minh',
            '[{"ma":"SRM-01","ten":"Sữa rửa mặt","so_luong":1,"gia":375000}]'::jsonb,
            $6, $6, 25000,
            $7, $8, $9,
            $10, $11, $12,
            $13, 'da_giu_du', $14,
            $15, $16, 'da_dong_bo',
            $17, $18, $19,
            $20, $21, 1,
            now() + interval '2 days', now()
        ) RETURNING id
        """,
        ma_don,
        conv_id,
        cid,
        khach_ten,
        khach_sdt,
        payable_vnd,
        da_thu_vnd,
        cod_req,
        cod_hang_bao,
        tt_cod,
        trang_thai_don,
        trang_thai_pd,
        trang_thai_tm,
        trang_thai_vc,
        trang_thai_giao,
        tt_pay,
        ma_van_don,
        don_vi,
        van_don_da_lay_hang,
        erp_ma_don,
        erp_dn,
    )
    if wb_status:
        await pool.execute(
            """
            INSERT INTO shipping_waybill_requests (
                order_id, ma_don, provider, client_order_code, trang_thai,
                ma_van_don, tien_thu_ho_vnd, khoi_luong_gram, ngay_du_kien_giao
            ) VALUES ($1, $2, $3, $2, $4, $5, $6, $7, now() + interval '2 days')
            """,
            oid,
            ma_don,
            don_vi or "ghn",
            wb_status,
            ma_van_don,
            cod_req,
            khoi_luong_gram,
        )
    return oid, ma_don


def test_danh_sach_chi_tiet_van_don_kpi_loc_phan_trang_va_rbac(csdl_kiem_thu):
    async def scenario():
        async with _pool_kiem_thu(csdl_kiem_thu) as pool:
            acc1 = await pool.fetchval(
                "INSERT INTO channel_accounts (channel, external_account_id, display_name, status) "
                "VALUES ('webchat', 'wc-p3-1', 'Kênh 1', 'active') RETURNING id"
            )
            acc2 = await pool.fetchval(
                "INSERT INTO channel_accounts (channel, external_account_id, display_name, status) "
                "VALUES ('webchat', 'wc-p3-2', 'Kênh 2', 'active') RETURNING id"
            )

            oid1, ma1 = await _seed_don(
                pool,
                ma_van_don="GHN-P3-001",
                trang_thai_vc="cho_lay_hang",
                trang_thai_giao="ready_to_pick",
                khach_ten="Lê Minh Tâm",
                cod_hang_bao=None,
                tt_cod="cho_thu_ho",
                khoi_luong_gram=600,
                channel_account_id=acc1,
            )
            oid2, ma2 = await _seed_don(
                pool,
                ma_van_don="GHN-P3-002",
                trang_thai_vc="dang_giao",
                trang_thai_giao="delivering",
                van_don_da_lay_hang=True,
                erp_dn="MAT-DN-P3-002",
                khach_ten="Phạm Gia Huy",
                channel_account_id=acc1,
            )
            oid3, _ = await _seed_don(
                pool,
                ma_van_don="GHTK-P3-003",
                don_vi="ghtk",
                trang_thai_vc="giao_that_bai",
                trang_thai_giao="delivery_failed",
                khach_ten="Trần Bảo Ngọc",
                channel_account_id=acc2,
            )
            # Đơn CHƯA có vận đơn -> không xuất hiện trong danh sách vận đơn, nhưng `can_create_waybill=True`
            oid_no_wb, _ = await _seed_don(
                pool,
                ma_van_don=None,
                don_vi=None,
                trang_thai_vc="chua_tao_van_don",
                trang_thai_giao=None,
                wb_status=None,
                khach_ten="Đỗ Hải Yến",
                channel_account_id=acc1,
            )

            _, cookies_full = await _dang_nhap_cookie(
                pool, quyen=["van_chuyen.doc", "don.doc", "don.tao"], xem_tat_ca=True
            )
            uid_scoped, cookies_scoped = await _dang_nhap_cookie(
                pool, quyen=["van_chuyen.doc"], xem_tat_ca=False
            )
            await pool.execute(
                "INSERT INTO account_memberships (user_id, account_id, role) VALUES ($1, $2, 'agent')",
                uid_scoped,
                acc1,
            )
            _, cookies_no_perm = await _dang_nhap_cookie(pool, quyen=["don.doc"], xem_tat_ca=True)

            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                # 1. Thiếu quyền `van_chuyen.doc` -> 403 fail-closed
                r_403 = await client.get("/api/don-hang-thuong-mai/van-chuyen", cookies=cookies_no_perm)
                assert r_403.status_code == 403

                # 2. Toàn quyền: 4 KPI chuẩn, bỏ đơn chưa có vận đơn, hỗ trợ tìm kiếm & lọc nhiều trạng thái + phân trang
                r_all = await client.get("/api/don-hang-thuong-mai/van-chuyen?limit=2&offset=0", cookies=cookies_full)
                assert r_all.status_code == 200
                d_all = r_all.json()
                assert d_all["total"] == 3
                assert len(d_all["items"]) == 2
                assert d_all["kpis"] == {
                    "tong_van_don": 3,
                    "cho_lay_hang": 1,
                    "dang_giao_hang": 1,
                    "can_xu_ly": 1,
                }

                # Lọc đa trạng thái: cho_lay_hang + giao_that_bai -> 2 vận đơn
                r_multi = await client.get(
                    "/api/don-hang-thuong-mai/van-chuyen?trang_thai=cho_lay_hang&trang_thai=giao_that_bai",
                    cookies=cookies_full,
                )
                assert r_multi.status_code == 200
                assert r_multi.json()["total"] == 2

                # Tìm theo mã vận đơn & tên khách hàng
                r_q = await client.get("/api/don-hang-thuong-mai/van-chuyen?q=GHN-P3-001", cookies=cookies_full)
                assert r_q.status_code == 200 and r_q.json()["total"] == 1
                assert r_q.json()["items"][0]["ma_don"] == ma1
                assert r_q.json()["items"][0]["cod_hang_bao_da_thu_vnd"] is None

                # 3. Phạm vi kênh: nhân viên chỉ thuộc `acc1` không thấy `oid3` thuộc `acc2`
                r_sc = await client.get("/api/don-hang-thuong-mai/van-chuyen", cookies=cookies_scoped)
                assert r_sc.status_code == 200
                ids_sc = {it["order_id"] for it in r_sc.json()["items"]}
                assert ids_sc == {str(oid1), str(oid2)}
                assert str(oid3) not in ids_sc

                # 4. Chi tiết vận đơn 3 tab (dùng chung)
                r_vd = await client.get(f"/api/don-hang-thuong-mai/{oid1}/van-chuyen", cookies=cookies_full)
                assert r_vd.status_code == 200
                vd = r_vd.json()
                assert vd["ma_van_don"] == "GHN-P3-001"
                assert vd["khoi_luong_gram"] == 600
                assert vd["ngay_du_kien_giao"] is not None
                assert vd["receiver_info"]["receiver_name"] == "Lê Minh Tâm"
                assert vd["cod"]["cod_yeu_cau_thu_ho_vnd"] == 300_000
                assert vd["cod"]["cod_hang_bao_da_thu_vnd"] is None
                assert vd["cod"]["actual_received_vnd"] == 100_000

                # 5. Chi tiết đơn hàng: `can_create_waybill` và D-1 `can_cancel` trước/sau bàn giao
                r_no_wb = await client.get(f"/api/don-hang-thuong-mai/{oid_no_wb}", cookies=cookies_full)
                assert r_no_wb.status_code == 200
                assert r_no_wb.json()["allowed_actions"]["can_create_waybill"] is True
                assert r_no_wb.json()["allowed_actions"]["can_cancel"] is True

                r_o1 = await client.get(f"/api/don-hang-thuong-mai/{oid1}", cookies=cookies_full)
                assert r_o1.status_code == 200
                # Có vận đơn nhưng chưa bàn giao (cho_lay_hang): không tạo thêm vận đơn, NHƯNG vẫn cho Hủy đơn hàng (D-1)!
                assert r_o1.json()["allowed_actions"]["can_create_waybill"] is False
                assert r_o1.json()["allowed_actions"]["can_cancel"] is True

                r_o2 = await client.get(f"/api/don-hang-thuong-mai/{oid2}", cookies=cookies_full)
                assert r_o2.status_code == 200
                # Đã lấy hàng/bàn giao: khóa cả tạo vận đơn và hủy đơn
                assert r_o2.json()["allowed_actions"]["can_cancel"] is False

                # 6. Cấu hình hãng hiện tại cho Form tạo đơn (không lộ bí mật)
                # Khi hệ thống chưa kích hoạt hãng thật (kể cả .env để mock), san_sang_tinh_phi PHẢI là False
                # để khớp với phân giải vận hành và cho phép nhập phí thủ công thay vì gọi /tinh-phi bị 409.
                r_cfg = await client.get("/api/don-hang-thuong-mai/van-chuyen/cau-hinh-hien-tai", cookies=cookies_full)
                assert r_cfg.status_code == 200
                d_cfg = r_cfg.json()
                assert "hang" in d_cfg and "ten_hang" in d_cfg and "san_sang_tinh_phi" in d_cfg
                assert d_cfg["san_sang_tinh_phi"] is False
                assert d_cfg["cho_phep_nhap_phi_thu_cong"] is True
                assert "token" not in str(d_cfg).lower()

    asyncio.run(scenario())


def test_cau_hinh_webhook_van_chuyen_vault_canh_bao_va_sao_chep_an_toan(csdl_kiem_thu, monkeypatch):
    async def scenario():
        monkeypatch.setattr(settings, "credential_master_keys", "1:AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=")
        monkeypatch.setattr(settings, "credential_active_key_version", 1)
        monkeypatch.setattr(settings, "public_base_url", "")
        monkeypatch.setattr(settings, "shipping_webhook_secret", "")

        async with _pool_kiem_thu(csdl_kiem_thu) as pool:
            _, cookies_admin = await _dang_nhap_cookie(pool, quyen=["cau_hinh.doc", "cau_hinh.sua"])
            _, cookies_viewer = await _dang_nhap_cookie(pool, quyen=["cau_hinh.doc"])

            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                # 1. Người chỉ có `cau_hinh.doc` bị chặn 403 khi cấu hình hoặc sao chép URL webhook
                r_403_put = await client.put(
                    "/api/ket-noi/van-chuyen/webhook",
                    json={"sinh_moi": True},
                    cookies=cookies_viewer,
                )
                assert r_403_put.status_code == 403
                r_403_copy = await client.post(
                    "/api/ket-noi/van-chuyen/webhook/sao-chep-url",
                    json={"hang": "ghn"},
                    cookies=cookies_viewer,
                )
                assert r_403_copy.status_code == 403

                # 2. Khi chưa cấu hình PUBLIC_BASE_URL và secret -> có đủ cảnh báo & chưa cho sao chép
                r_get0 = await client.get("/api/ket-noi", cookies=cookies_admin)
                assert r_get0.status_code == 200
                ghn0 = next(d for d in r_get0.json()["dich_vu"] if d["ma"] == "ghn")
                assert len(ghn0["webhook"]["canh_bao"]) == 2
                assert ghn0["webhook"]["co_the_sao_chep_url"] is False

                # 3. Lưu địa chỉ công khai HTTPS + sinh token bảo mật mới qua vault hiện có
                r_put = await client.put(
                    "/api/ket-noi/van-chuyen/webhook",
                    json={"public_base_url": "https://cskh.blanica.example.com", "sinh_moi": True},
                    cookies=cookies_admin,
                )
                assert r_put.status_code == 200
                d_put = r_put.json()
                assert d_put["bi_mat"]["da_dat"] is True
                assert d_put["bi_mat"]["nguon"] == "csdl"
                assert d_put["canh_bao"] == []

                # 4. GET /api/ket-noi KHÔNG bao giờ lộ token rõ
                r_get1 = await client.get("/api/ket-noi", cookies=cookies_admin)
                assert r_get1.status_code == 200
                ghn1 = next(d for d in r_get1.json()["dich_vu"] if d["ma"] == "ghn")
                assert ghn1["webhook"]["co_the_sao_chep_url"] is True
                assert ghn1["webhook"]["canh_bao"] == []
                assert "···" in ghn1["webhook"]["url"]

                # 5. Admin bấm Sao chép URL đầy đủ -> ghép đúng theo hãng, không cache, không ghi token vào events
                r_copy = await client.post(
                    "/api/ket-noi/van-chuyen/webhook/sao-chep-url",
                    json={"hang": "ghn"},
                    cookies=cookies_admin,
                )
                assert r_copy.status_code == 200
                assert r_copy.headers.get("cache-control") == "no-store"
                full_url = r_copy.json()["url"]
                assert full_url.startswith("https://cskh.blanica.example.com/webhook/shipping/ghn?token=")
                token_sinh = full_url.split("?token=", 1)[1]
                assert len(token_sinh) >= 32
                assert token_sinh not in r_get1.text

                # 6. Token vừa sinh trong vault hoạt động NGAY cho webhook `/webhook/shipping/ghn`
                oid_wh, ma_wh = await _seed_don(pool, ma_van_don="GHN-WH-LIVE-SEC")
                r_wh_bad = await client.post(
                    "/webhook/shipping/ghn?token=sai-token",
                    json={"OrderCode": "GHN-WH-LIVE-SEC", "ClientOrderCode": ma_wh, "Status": "picked"},
                )
                assert r_wh_bad.status_code == 401
                r_wh_ok = await client.post(
                    f"/webhook/shipping/ghn?token={token_sinh}",
                    json={
                        "OrderCode": "GHN-WH-LIVE-SEC",
                        "ClientOrderCode": ma_wh,
                        "Status": "picked",
                        "Time": (datetime.now(timezone.utc) + timedelta(minutes=1)).isoformat(),
                    },
                )
                assert r_wh_ok.status_code == 200 and r_wh_ok.json()["trang_thai_van_chuyen"] == "dang_giao"

                # 7. Nhật ký events tuyệt đối không chứa giá trị token
                ev_texts = await pool.fetch(
                    "SELECT detail::text AS txt FROM events WHERE kind LIKE 'van_chuyen.%'"
                )
                assert len(ev_texts) >= 2
                for row in ev_texts:
                    assert token_sinh not in (row["txt"] or "")

    asyncio.run(scenario())
