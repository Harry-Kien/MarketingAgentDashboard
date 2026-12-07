"""
Bộ kiểm thử tích hợp toàn diện 14 nhóm cho WP-CM-04 Phase 1 — Customer 360 Data Foundation & Backend.

Chạy hoàn toàn trên PostgreSQL kiểm thử cô lập (`csdl_kiem_thu` -> `kt_<ngẫu nhiên>`), tuyệt đối không
đụng CSDL production `marketing_agent`. Kiểm chứng đồng thời cả tính đúng đắn nghiệp vụ lẫn ranh giới
phân quyền RBAC / phạm vi kênh / bảo vệ dữ liệu cá nhân (Luật 91/2025/QH15 & Nghị định 356/2025/NĐ-CP).
"""
from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import sys
from typing import Any
from uuid import UUID, uuid4

import asyncpg
from fastapi import FastAPI
from fastapi.testclient import TestClient
import httpx
import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
os.environ.setdefault("GCP_PROJECT_ID", "test")

from agent import db  # noqa: E402
from agent.api.contacts import router, router_vo_chu  # noqa: E402
from agent.api.don_hang_thuong_mai import router as don_hang_thuong_mai_router  # noqa: E402
from agent.api.don_kho import router as don_kho_router  # noqa: E402
from agent.api.nhan import router as nhan_router  # noqa: E402
from agent.api.routes import nguoi_da_dang_nhap  # noqa: E402
from agent.config import settings  # noqa: E402
from agent.core import du_lieu_ca_nhan, khach_hang_360, kho, lien_ket_erp_khach, pham_vi, truong_khach  # noqa: E402
from agent.erp.erpnext import NguonErpNext  # noqa: E402
from agent.erp.loi_v2 import LoiTuChoiNghiepVuERP  # noqa: E402
from agent.migrations.runner import VERSIONS_DIR, apply_all, apply_migrations, discover_migrations  # noqa: E402
from agent.omnichannel.identity import ContactConflict, IdentityService, PostgresIdentityRepository  # noqa: E402
from conftest import nguoi_thu  # noqa: E402

LUOC_DO = ROOT / "agent" / "schema.sql"


async def _init_jsonb_codec(conn: asyncpg.Connection) -> None:
    await conn.set_type_codec(
        "jsonb",
        encoder=json.dumps,
        decoder=json.loads,
        schema="pg_catalog",
    )


_POOL_LOOPS: dict[int, asyncio.AbstractEventLoop] = {}


@asynccontextmanager
async def _pool_da_migrate(db_url: str):
    pool = await asyncpg.create_pool(db_url, min_size=1, max_size=4, init=_init_jsonb_codec)
    _POOL_LOOPS[id(pool)] = asyncio.get_running_loop()
    cu = db._pool
    db._pool = pool
    try:
        async with pool.acquire() as conn:
            await conn.execute(LUOC_DO.read_text(encoding="utf-8"))
            await apply_all(conn)
        yield pool
    finally:
        _POOL_LOOPS.pop(id(pool), None)
        db._pool = cu
        await pool.close()


def _tao_ung_dung_kiem_thu(db_url: str) -> tuple[FastAPI, dict[str, Any]]:
    state: dict[str, Any] = {
        "user": nguoi_thu("khach.doc", "khach.sua", "khach.xem_tat_ca", "don.doc", id=uuid4(), ten="admin_init")
    }

    @asynccontextmanager
    async def _lifespan(_app: FastAPI):
        async with _pool_da_migrate(db_url) as pool:
            state["pool"] = pool
            yield

    app = FastAPI(lifespan=_lifespan)
    app.include_router(router)
    app.include_router(router_vo_chu)
    app.include_router(nhan_router)
    app.include_router(don_kho_router)
    app.include_router(don_hang_thuong_mai_router)
    app.dependency_overrides[nguoi_da_dang_nhap] = lambda: state["user"]
    return app, state


def _chay_sql(pool: asyncpg.Pool, coro_fn):
    loop = _POOL_LOOPS[id(pool)]
    return asyncio.run_coroutine_threadsafe(coro_fn(pool), loop).result(timeout=30)


async def _dung_boi_canh_co_ban(pool: asyncpg.Pool) -> dict[str, Any]:
    """Tạo 2 tài khoản kênh (Kênh A Zalo OA, Kênh B Instagram), 1 kênh Phòng thử,
    và các nhân sự: agent_a1, agent_a2, manager_a (kênh A), agent_b1 (kênh B), auditor (xem tất cả nhưng không có khach.sua), admin."""
    async with pool.acquire() as conn:
        tk_a = await conn.fetchval(
            "INSERT INTO channel_accounts (channel, display_name, status, external_account_id) "
            "VALUES ('zalo_oa', 'Zalo OA BLANICA', 'active', 'zoa-1') RETURNING id"
        )
        tk_a_fb = await conn.fetchval(
            "INSERT INTO channel_accounts (channel, display_name, status, external_account_id) "
            "VALUES ('facebook', 'Fanpage BLANICA', 'active', 'fb-1') RETURNING id"
        )
        tk_b = await conn.fetchval(
            "INSERT INTO channel_accounts (channel, display_name, status, external_account_id) "
            "VALUES ('instagram', 'IG BLANICA Private', 'active', 'ig-1') RETURNING id"
        )
        tk_pt = await conn.fetchval(
            "INSERT INTO channel_accounts (channel, display_name, status, external_account_id) "
            "VALUES ('phong_thu', 'Phòng thử AI', 'active', 'pt-1') RETURNING id"
        )

        vt_tl = await conn.fetchval("INSERT INTO vai_tro (ten) VALUES ('nv-tra-loi') RETURNING id")
        await conn.execute(
            "INSERT INTO vai_tro_quyen (vai_tro_id, quyen) VALUES ($1, 'hoi_thoai.tra_loi')",
            vt_tl,
        )

        users: dict[str, UUID] = {}
        names = {
            "agent_a1": "Nguyễn Thảo",
            "agent_a2": "Lê Minh",
            "manager_a": "Trần Quản Lý A",
            "agent_b1": "Phạm Kênh B",
            "auditor": "Hoàng Kiểm Toán",
            "admin": "Quản Trị Viên",
        }
        for uname, hoten in names.items():
            uid = await conn.fetchval(
                "INSERT INTO nguoi_dung (ten_dang_nhap, mat_khau_bam, ho_ten) "
                "VALUES ($1, 'x', $2) RETURNING id",
                uname,
                hoten,
            )
            await conn.execute(
                "INSERT INTO nguoi_dung_vai_tro (nguoi_dung_id, vai_tro_id) VALUES ($1, $2)",
                uid,
                vt_tl,
            )
            users[uname] = uid

        # Phân kênh: Kênh A (Zalo OA + Fanpage FB) cho agent_a1, agent_a2, manager_a; Kênh B (IG) chỉ cho agent_b1
        for tk in (tk_a, tk_a_fb):
            await conn.execute(
                "INSERT INTO account_memberships (account_id, user_id, role) VALUES "
                "($1, $2, 'agent'), ($1, $3, 'agent'), ($1, $4, 'manager')",
                tk,
                users["agent_a1"],
                users["agent_a2"],
                users["manager_a"],
            )
        await conn.execute(
            "INSERT INTO account_memberships (account_id, user_id, role) VALUES ($1, $2, 'manager')",
            tk_b,
            users["agent_b1"],
        )

        return {
            "tk_a": tk_a,
            "tk_a_fb": tk_a_fb,
            "tk_b": tk_b,
            "tk_pt": tk_pt,
            **users,
        }


# ============================================================================
# NHÓM 1: Migration 0076 trên dữ liệu hiện có & Idempotency
# ============================================================================


def test_01_migration_0076_tren_du_lieu_hien_co_va_idempotent(csdl_kiem_thu: str) -> None:
    async def _chay() -> None:
        conn = await asyncpg.connect(csdl_kiem_thu)
        await _init_jsonb_codec(conn)
        try:
            await conn.execute(LUOC_DO.read_text(encoding="utf-8"))
            all_migs = discover_migrations(VERSIONS_DIR)
            truoc_0076 = [m for m in all_migs if m.version < "0076"]
            mig_0076 = [m for m in all_migs if m.version >= "0076"]
            assert any(m.version == "0076" for m in mig_0076)

            await apply_migrations(conn, truoc_0076)

            # Dựng dữ liệu lịch sử TRƯỚC khi áp 0076
            tk = await conn.fetchval(
                "INSERT INTO channel_accounts (channel, display_name, status, external_account_id) "
                "VALUES ('webchat', 'Web Pre0076', 'active', 'w-pre') RETURNING id"
            )
            c_unambig = await conn.fetchval(
                "INSERT INTO contacts (display_name, phone, email, profile) "
                "VALUES ('Chị Mai Cũ', '+84 901-234-567', 'mai@example.com', '{\"loai_da\":\"khô\"}'::jsonb) RETURNING id"
            )
            c_prof = await conn.fetchval(
                "INSERT INTO contacts (display_name, phone, profile) "
                "VALUES ('Anh Nam Profile', '84908888999', '{\"erp_customer_id\":\"CUST-PROF-01\"}'::jsonb) RETURNING id"
            )
            c_amb_1 = await conn.fetchval(
                "INSERT INTO contacts (display_name, phone) VALUES ('Khách Mơ Hồ 1', '*******123') RETURNING id"
            )
            c_amb_2 = await conn.fetchval(
                "INSERT INTO contacts (display_name) VALUES ('Khách Mơ Hồ 2') RETURNING id"
            )
            for idx, cid in enumerate((c_unambig, c_prof, c_amb_1, c_amb_2)):
                pt = await conn.fetchval(
                    "INSERT INTO contact_points (contact_id, channel_account_id, external_user_id) "
                    "VALUES ($1, $2, $3) RETURNING id",
                    cid,
                    tk,
                    f"u-pre-{idx}",
                )
                if cid == c_unambig:
                    cv_u = await conn.fetchval(
                        "INSERT INTO conversations (account_id, contact_id, contact_point_id, external_id, channel, customer_ref) "
                        "VALUES ($1, $2, $3, 'cv-pre-u', 'webchat', 'u-pre-0') RETURNING id",
                        tk,
                        cid,
                        pt,
                    )

            # Đơn có liên kết ERP rõ ràng 1-1
            ord_1 = await conn.fetchval(
                "INSERT INTO orders (ma_don, conversation_id, contact_id, channel, erp_customer_id, "
                "khach_ten, khach_sdt, khach_dia_chi, tong_tien, trang_thai, che_do_giao_dich) "
                "VALUES ('DH-PRE-OK1', $1, $2, 'webchat', 'CUST-UNAMBIG-01', 'Mai', '0901234567', 'Q1, HCM', 200000, 'da_chot', 'b1_lean') "
                "RETURNING id",
                cv_u,
                c_unambig,
            )
            # Hai đơn mâu thuẫn: cùng 1 erp_customer_id gắn với 2 contact_id khác nhau -> PHẢI KHÔNG ĐƯỢC ĐOÁN BACKFILL!
            await conn.execute(
                "INSERT INTO orders (ma_don, contact_id, channel, erp_customer_id, "
                "khach_ten, khach_sdt, khach_dia_chi, tong_tien, trang_thai, che_do_giao_dich) "
                "VALUES ('DH-PRE-AMB1', $1, 'noi_bo', 'CUST-AMBIG-SHARED', 'A1', '0901111111', 'HCM', 100000, 'da_chot', 'b1_lean'), "
                "       ('DH-PRE-AMB2', $2, 'noi_bo', 'CUST-AMBIG-SHARED', 'A2', '0902222222', 'HCM', 100000, 'da_chot', 'b1_lean')",
                c_amb_1,
                c_amb_2,
            )
            # Đơn mồ côi thiếu cả contact_id lẫn conversation_id
            await conn.execute(
                "INSERT INTO orders (ma_don, contact_id, conversation_id, channel, erp_customer_id, "
                "khach_ten, khach_sdt, khach_dia_chi, tong_tien, trang_thai) "
                "VALUES ('DH-PRE-ORPHAN', NULL, NULL, 'khong_ro', 'CUST-ORPHAN-01', 'Lạ', '0909999999', 'HN', 150000, 'da_chot')"
            )

            snap_orders_before = await conn.fetchval(
                "SELECT jsonb_agg(to_jsonb(o) ORDER BY o.ma_don)::text FROM orders o"
            )

            # Chạy 0076 lần 1 và chạy apply_all lần 2 (kiểm chứng idempotent)
            await apply_migrations(conn, mig_0076)
            await apply_all(conn)

            snap_orders_after = await conn.fetchval(
                "SELECT jsonb_agg(to_jsonb(o) ORDER BY o.ma_don)::text FROM orders o"
            )
            assert snap_orders_after == snap_orders_before, "Migration 0076 không được biến đổi dữ liệu bảng orders!"

            # Kiểm tra chuẩn hóa SĐT & bảo toàn profile hiện có
            r_mai = await conn.fetchrow(
                "SELECT phone_normalized, display_name_manual, profile FROM contacts WHERE id = $1",
                c_unambig,
            )
            assert r_mai["phone_normalized"] == "0901234567"
            assert r_mai["display_name_manual"] is False
            # Migration 0077 đồng bộ projection `profile->>'erp_customer_id'` khớp `is_primary = TRUE` active, giữ nguyên trường tùy chỉnh cũ.
            assert r_mai["profile"] == {"loai_da": "khô", "erp_customer_id": "CUST-UNAMBIG-01"}

            r_nam = await conn.fetchrow("SELECT phone_normalized FROM contacts WHERE id = $1", c_prof)
            assert r_nam["phone_normalized"] == "0908888999"

            # Chuỗi đã che '***' không được sinh phone_normalized rác
            assert await conn.fetchval("SELECT phone_normalized FROM contacts WHERE id = $1", c_amb_1) is None

            # Liên kết rõ ràng được backfill đúng 1 lần; liên kết mơ hồ / mồ côi tuyệt đối KHÔNG tự đoán
            links = await conn.fetch("SELECT * FROM contact_erp_links ORDER BY erp_customer_id ASC")
            by_erp = {r["erp_customer_id"]: dict(r) for r in links}
            assert set(by_erp) == {"CUST-PROF-01", "CUST-UNAMBIG-01"}
            assert by_erp["CUST-UNAMBIG-01"]["contact_id"] == c_unambig
            assert by_erp["CUST-UNAMBIG-01"]["origin_contact_id"] == c_unambig
            assert by_erp["CUST-UNAMBIG-01"]["is_primary"] is True
            assert by_erp["CUST-UNAMBIG-01"]["first_order_id"] == ord_1
            assert by_erp["CUST-UNAMBIG-01"]["link_source"] == "historical_backfill"

            mo_ho = await lien_ket_erp_khach.phat_hien_lien_ket_erp_lich_su_mo_ho(conn)
            by_reason = {x["erp_customer_id"]: x["reason"] for x in mo_ho}
            assert by_reason["CUST-AMBIG-SHARED"] == "multi_contact_conflict"
            assert by_reason["CUST-ORPHAN-01"] == "missing_contact_ownership"
        finally:
            await conn.close()

    asyncio.run(_chay())


# ============================================================================
# NHÓM 2: Phân trang Server-side > 200 khách hàng (ổn định khi trùng last_seen)
# ============================================================================


def test_02_phan_trang_server_side_hon_200_khach_hang_on_dinh(csdl_kiem_thu: str) -> None:
    app, state = _tao_ung_dung_kiem_thu(csdl_kiem_thu)
    with TestClient(app) as client:
        ctx = _chay_sql(state["pool"], _dung_boi_canh_co_ban)

        async def _seed_235(pool: asyncpg.Pool) -> set[str]:
            base_ts = datetime(2026, 12, 7, 10, 0, 0, tzinfo=timezone.utc)
            expected_ids: set[str] = set()
            async with pool.acquire() as conn:
                async with conn.transaction():
                    for i in range(235):
                        # Cố tình tạo nhiều nhóm trùng hệt last_seen (i // 5) để ép kiểm chứng tie-breaker `contact.id DESC`
                        ts = base_ts - timedelta(minutes=i // 5)
                        cid = await conn.fetchval(
                            "INSERT INTO contacts (display_name, status, first_seen, last_seen) "
                            "VALUES ($1, 'active', $2, $2) RETURNING id",
                            f"Khách Phân Trang {i:03d}",
                            ts,
                        )
                        await conn.execute(
                            "INSERT INTO contact_points (contact_id, channel_account_id, external_user_id, last_seen) "
                            "VALUES ($1, $2, $3, $4)",
                            cid,
                            ctx["tk_a"],
                            f"ext-page-{i:03d}",
                            ts,
                        )
                        expected_ids.add(str(cid))

                    # Thêm 1 hồ sơ đã merged và 1 hồ sơ deleted -> KHÔNG ĐƯỢC lọt vào danh sách hay KPI!
                    c_target = UUID(next(iter(expected_ids)))
                    c_merged = await conn.fetchval(
                        "INSERT INTO contacts (display_name, status, merged_into) VALUES ('Đã Gộp', 'merged', $1) RETURNING id",
                        c_target,
                    )
                    await conn.execute(
                        "INSERT INTO contact_points (contact_id, channel_account_id, external_user_id) VALUES ($1, $2, 'ext-merged')",
                        c_merged,
                        ctx["tk_a"],
                    )
                    c_del = await conn.fetchval(
                        "INSERT INTO contacts (display_name, status) VALUES ('Đã Xóa', 'deleted') RETURNING id"
                    )
                    await conn.execute(
                        "INSERT INTO contact_points (contact_id, channel_account_id, external_user_id) VALUES ($1, $2, 'ext-del')",
                        c_del,
                        ctx["tk_a"],
                    )
            return expected_ids

        expected_ids = _chay_sql(state["pool"], _seed_235)
        state["user"] = nguoi_thu("khach.doc", id=ctx["agent_a1"], ten="agent_a1")

        p1 = client.get("/api/contacts/bang", params={"limit": 100, "offset": 0}).json()
        p2 = client.get("/api/contacts/bang", params={"limit": 100, "offset": 100}).json()
        p3 = client.get("/api/contacts/bang", params={"limit": 100, "offset": 200}).json()

        assert p1["total"] == 235
        assert p1["kpi"]["tong_khach_hang"] == 235
        assert len(p1["items"]) == 100 and p1["has_more"] is True
        assert len(p2["items"]) == 100 and p2["has_more"] is True
        assert len(p3["items"]) == 35 and p3["has_more"] is False

        collected = [x["id"] for x in p1["items"]] + [x["id"] for x in p2["items"]] + [x["id"] for x in p3["items"]]
        assert len(collected) == 235
        assert set(collected) == expected_ids, "Phân trang không được trùng hoặc bỏ sót bản ghi khi trùng last_seen!"

        # Endpoint tương thích ngược GET /api/contacts cũng hỗ trợ offset vượt mốc 100
        legacy_p3 = client.get("/api/contacts", params={"limit": 100, "offset": 200}).json()
        assert [x["id"] for x in legacy_p3] == [x["id"] for x in p3["items"]]


# ============================================================================
# NHÓM 3 & NHÓM 4: Tìm kiếm, Bộ lọc OR/AND, 4 KPI & Không rò rỉ dữ liệu ngoài scope
# ============================================================================


def test_03_04_tim_kiem_bo_loc_4_kpi_va_chong_ro_ri_ngoai_scope(csdl_kiem_thu: str) -> None:
    app, state = _tao_ung_dung_kiem_thu(csdl_kiem_thu)
    with TestClient(app) as client:
        ctx = _chay_sql(state["pool"], _dung_boi_canh_co_ban)

        async def _seed(pool: asyncpg.Pool) -> dict[str, UUID]:
            async with pool.acquire() as conn:
                tk_web = await conn.fetchval(
                    "INSERT INTO channel_accounts (channel, display_name, status, external_account_id) "
                    "VALUES ('webchat', 'Webchat BLANICA', 'active', 'web-1') RETURNING id"
                )
                await conn.execute(
                    "INSERT INTO account_memberships (account_id, user_id, role) VALUES "
                    "($1, $2, 'agent'), ($1, $3, 'manager')",
                    tk_web,
                    ctx["agent_a1"],
                    ctx["manager_a"],
                )

                nhan_vip = await conn.fetchval(
                    "INSERT INTO nhan (loai, ten, mau) VALUES ('khach', 'VIP', '#15803d') RETURNING id"
                )
                nhan_moi = await conn.fetchval(
                    "INSERT INTO nhan (loai, ten, mau) VALUES ('khach', 'Mới', '#1d4ed8') RETURNING id"
                )

                # 1. Khách của agent_a1, đa kênh thật TRONG KÊNH A (Zalo OA + Facebook), gắn nhãn VIP
                kh_da_kenh_a = await conn.fetchval(
                    "INSERT INTO contacts (display_name, phone, email, owner_user_id) "
                    "VALUES ('Nguyễn Lan Đa Kênh', '0903111222', 'lan.dk@example.com', $1) RETURNING id",
                    ctx["agent_a1"],
                )
                await conn.execute(
                    "INSERT INTO contact_points (contact_id, channel_account_id, external_user_id, handle) VALUES "
                    "($1, $2, 'zoa-lan-01', 'Lan Zalo'), ($1, $3, 'fb-lan-01', 'Lan FB')",
                    kh_da_kenh_a,
                    ctx["tk_a"],
                    ctx["tk_a_fb"],
                )
                await conn.execute(
                    "INSERT INTO khach_gan_nhan (contact_id, nhan_id) VALUES ($1, $2)",
                    kh_da_kenh_a,
                    nhan_vip,
                )

                # 2. Khách vô chủ trên Webchat có 2 phiên Webchat (cùng 1 nền tảng webchat -> KHÔNG PHẢI đa kênh!), gắn nhãn Mới
                kh_2_phien_web = await conn.fetchval(
                    "INSERT INTO contacts (display_name, phone, email, owner_user_id) "
                    "VALUES ('Trần Bình Web', '0903333444', 'binh.web@example.com', NULL) RETURNING id"
                )
                await conn.execute(
                    "INSERT INTO contact_points (contact_id, channel_account_id, external_user_id, handle) VALUES "
                    "($1, $2, 'web-sess-1', 'Bình Tab 1'), ($1, $2, 'web-sess-2', 'Bình Tab 2')",
                    kh_2_phien_web,
                    tk_web,
                )
                await conn.execute(
                    "INSERT INTO khach_gan_nhan (contact_id, nhan_id) VALUES ($1, $2)",
                    kh_2_phien_web,
                    nhan_moi,
                )
                await conn.execute(
                    "INSERT INTO contact_addresses (contact_id, label, receiver_name, receiver_phone, "
                    "receiver_phone_normalized, province_name, ward_name, street_address, is_default) "
                    "VALUES ($1, 'Cơ quan', 'Người Nhận Hộ Bình', '0977888999', '0977888999', 'TP. Hồ Chí Minh', 'Phường Bến Nghé', '12 Lê Lợi', TRUE)",
                    kh_2_phien_web,
                )

                # 3. Khách của agent_a2, nối 1 điểm ở Kênh A (Zalo OA) VÀ 1 điểm ở Kênh B (Instagram — NGOÀI SCOPE của đội A!)
                kh_xuyen_scope = await conn.fetchval(
                    "INSERT INTO contacts (display_name, phone, email, owner_user_id) "
                    "VALUES ('Lê Hương Xuyên Kênh', '0903555666', 'huong@example.com', $1) RETURNING id",
                    ctx["agent_a2"],
                )
                await conn.execute(
                    "INSERT INTO contact_points (contact_id, channel_account_id, external_user_id, handle) VALUES "
                    "($1, $2, 'zoa-huong-01', 'Hương Zalo'), ($1, $3, 'ig-secret-huong', 'huong_ig_private')",
                    kh_xuyen_scope,
                    ctx["tk_a"],
                    ctx["tk_b"],
                )

                # 4. Khách hoàn toàn thuộc Kênh B (Instagram) -> Đội A tuyệt đối không thấy ở bất kỳ KPI hay tìm kiếm nào!
                kh_kenh_b = await conn.fetchval(
                    "INSERT INTO contacts (display_name, phone, email, owner_user_id) "
                    "VALUES ('Phạm Bí Mật Kênh B', '0903999000', 'bimat.b@example.com', NULL) RETURNING id"
                )
                await conn.execute(
                    "INSERT INTO contact_points (contact_id, channel_account_id, external_user_id, handle) "
                    "VALUES ($1, $2, 'ig-only-999', 'bimat_ig_handle')",
                    kh_kenh_b,
                    ctx["tk_b"],
                )

                return {
                    "tk_web": tk_web,
                    "nhan_vip": nhan_vip,
                    "nhan_moi": nhan_moi,
                    "kh_da_kenh_a": kh_da_kenh_a,
                    "kh_2_phien_web": kh_2_phien_web,
                    "kh_xuyen_scope": kh_xuyen_scope,
                    "kh_kenh_b": kh_kenh_b,
                }

        d = _chay_sql(state["pool"], _seed)

        # --- Kiểm chứng dưới góc nhìn Manager Kênh A (có PII trên Kênh A, KHÔNG có Kênh B) ---
        state["user"] = nguoi_thu("khach.doc", "khach.sua", id=ctx["manager_a"], ten="manager_a")
        bang_mgr = client.get("/api/contacts/bang").json()
        # Chỉ thấy đúng 3 khách có mặt ở Kênh A; kh_kenh_b hoàn toàn vô hình!
        assert bang_mgr["kpi"] == {
            "tong_khach_hang": 3,
            "cua_toi": 0,
            "chua_phan_cong": 1,  # chỉ tính kh_2_phien_web, KHÔNG đếm kh_kenh_b vô chủ ở Kênh B!
            "da_kenh": 1,         # chỉ kh_da_kenh_a! kh_2_phien_web (2 phiên cùng webchat) và kh_xuyen_scope (IG ở Kênh B) đều KHÔNG đếm!
        }
        assert "instagram" not in bang_mgr["kenh_co"]

        by_id_mgr = {x["id"]: x for x in bang_mgr["items"]}
        assert str(d["kh_kenh_b"]) not in by_id_mgr
        # kh_xuyen_scope không được lộ kênh Instagram hay số điểm liên hệ ngoài scope!
        assert by_id_mgr[str(d["kh_xuyen_scope"])]["channels"] == ["zalo_oa"]
        assert by_id_mgr[str(d["kh_xuyen_scope"])]["contact_point_count"] == 1
        assert by_id_mgr[str(d["kh_xuyen_scope"])]["is_multi_channel"] is False

        # Lọc theo kênh ngoài scope (instagram) hoặc tìm theo handle Instagram ngoài scope -> trả 0, không rò rỉ!
        assert client.get("/api/contacts/bang", params={"channels": "instagram"}).json()["total"] == 0
        assert client.get("/api/contacts/bang", params={"q": "huong_ig_private"}).json()["total"] == 0
        assert client.get("/api/contacts/bang", params={"q": "bimat_ig_handle"}).json()["total"] == 0
        assert client.get("/api/contacts/bang", params={"q": "0903999000"}).json()["total"] == 0

        # Manager tìm được bằng SĐT định dạng +84, email, handle kênh trong scope và SĐT người nhận trong sổ địa chỉ
        assert client.get("/api/contacts/bang", params={"q": "+84 903 111 222"}).json()["total"] == 1
        assert client.get("/api/contacts/bang", params={"q": "0977888999"}).json()["items"][0]["id"] == str(d["kh_2_phien_web"])
        assert client.get("/api/contacts/bang", params={"q": "zoa-lan-01"}).json()["items"][0]["id"] == str(d["kh_da_kenh_a"])

        # Kết hợp OR trong cùng nhóm lọc & AND giữa các nhóm lọc:
        # owners = [agent_a1 OR chua_phan_cong] (2 khách)
        # AND channels = [facebook OR webchat] (2 khách)
        # AND nhan_ids = [nhan_vip] -> giao nhau còn đúng 1 khách `kh_da_kenh_a`!
        r_comb = client.get(
            "/api/contacts/bang",
            params=[
                ("owners", str(ctx["agent_a1"])),
                ("owners", "chua_phan_cong"),
                ("channels", "facebook"),
                ("channels", "webchat"),
                ("nhan_ids", str(d["nhan_vip"])),
            ],
        ).json()
        assert r_comb["total"] == 1
        assert r_comb["items"][0]["id"] == str(d["kh_da_kenh_a"])
        # KPI vẫn giữ tổng phạm vi quyền của người xem
        assert r_comb["kpi"]["tong_khach_hang"] == 3

        # --- Kiểm chứng dưới góc nhìn Agent thường Kênh A (`can_view_pii = False`) ---
        state["user"] = nguoi_thu("khach.doc", "khach.sua", id=ctx["agent_a1"], ten="agent_a1")
        bang_ag = client.get("/api/contacts/bang").json()
        assert bang_ag["kpi"]["cua_toi"] == 1
        assert all(x["pii_masked"] is True for x in bang_ag["items"])
        assert all("phone_normalized" not in x for x in bang_ag["items"])
        # Agent bị che PII KHÔNG ĐƯỢC tìm ra khách bằng SĐT, SĐT người nhận, email hay ký tự đại diện SQL `%`
        assert client.get("/api/contacts/bang", params={"q": "0903111222"}).json()["total"] == 0
        assert client.get("/api/contacts/bang", params={"q": "0977888999"}).json()["total"] == 0
        assert client.get("/api/contacts/bang", params={"q": "lan.dk@example.com"}).json()["total"] == 0

        # Truy cập trực tiếp mọi endpoint con của khách Kênh B ngoài scope đều trả 404 (chống dò tồn tại UUID)
        kb = d["kh_kenh_b"]
        assert client.get(f"/api/contacts/{kb}").status_code == 404
        assert client.patch(f"/api/contacts/{kb}", json={"display_name": "X", "expected_version": 1}).status_code == 404
        assert client.get(f"/api/contacts/{kb}/addresses").status_code == 404
        assert client.get(f"/api/contacts/{kb}/notes").status_code == 404
        assert client.get(f"/api/contacts/{kb}/erp-links").status_code == 404
        state["user"] = nguoi_thu("khach.doc", "don.doc", id=ctx["agent_a1"], ten="agent_a1")
        assert client.get(f"/api/contacts/{kb}/orders").status_code == 404


# ============================================================================
# NHÓM 5, 6, 7: Chỉnh sửa hồ sơ, Version Conflict, QD-01 (Webhook) & QD-02 (Trùng SĐT)
# ============================================================================


def test_05_06_07_sua_ho_so_version_qd01_webhook_va_qd02_canh_bao_trung_sdt(csdl_kiem_thu: str) -> None:
    app, state = _tao_ung_dung_kiem_thu(csdl_kiem_thu)
    with TestClient(app) as client:
        ctx = _chay_sql(state["pool"], _dung_boi_canh_co_ban)
        id_svc = IdentityService(PostgresIdentityRepository(lambda: state["pool"]))

        # 1. Tạo khách từ tin nhắn đến (KH-04): nickname Zalo ban đầu "Bé Mèo"
        resolved_1 = _chay_sql(
            state["pool"],
            lambda _p: id_svc.resolve_contact_point(
                account_id=ctx["tk_a"],
                external_user_id="zalo-user-qd01",
                display_name="Bé Mèo",
                metadata={"avatar": "https://img.example/1.jpg"},
            ),
        )
        cid_a = resolved_1.contact_id

        # Khi nhân viên CHƯA sửa tên (`display_name_manual = FALSE`), tin nhắn sau đổi nickname vẫn cập nhật tên
        _chay_sql(
            state["pool"],
            lambda _p: id_svc.resolve_contact_point(
                account_id=ctx["tk_a"],
                external_user_id="zalo-user-qd01",
                display_name="Bé Mèo Đổi Tên",
            ),
        )

        state["user"] = nguoi_thu("khach.doc", "khach.sua", id=ctx["manager_a"], ten="manager_a")
        ct_truoc = client.get(f"/api/contacts/{cid_a}").json()
        assert ct_truoc["display_name"] == "Bé Mèo Đổi Tên"
        ver_hien_tai = ct_truoc["version"]

        # 2. Chặn giá trị rỗng, định dạng sai và giá trị chứa ký tự masking `*` (422)
        assert client.patch(
            f"/api/contacts/{cid_a}",
            json={"display_name": "   ", "expected_version": ver_hien_tai},
        ).status_code == 422
        assert client.patch(
            f"/api/contacts/{cid_a}",
            json={"display_name": "Chị Mai", "phone": "*******567", "expected_version": ver_hien_tai},
        ).status_code == 422
        assert client.patch(
            f"/api/contacts/{cid_a}",
            json={"display_name": "Chị Mai", "email": "m***@example.com", "expected_version": ver_hien_tai},
        ).status_code == 422
        assert client.patch(
            f"/api/contacts/{cid_a}",
            json={"display_name": "Chị Mai", "email": "email-sai-dinh-dang", "expected_version": ver_hien_tai},
        ).status_code == 422

        # 3. Nhân viên chuẩn hóa hồ sơ (KH-06): chuẩn hóa +84 -> 0..., hạ chữ thường email, bật display_name_manual
        r_ok = client.patch(
            f"/api/contacts/{cid_a}",
            json={
                "display_name": "Nguyễn Thị Mai Anh",
                "phone": "+84 912-345-678",
                "email": "MaiAnh.VIP@Example.COM",
                "expected_version": ver_hien_tai,
            },
        )
        assert r_ok.status_code == 200, r_ok.text
        body_ok = r_ok.json()
        assert body_ok["display_name"] == "Nguyễn Thị Mai Anh"
        assert body_ok["display_name_manual"] is True
        assert body_ok["phone"] == "0912345678"
        assert body_ok["email"] == "maianh.vip@example.com"
        assert body_ok["version"] == ver_hien_tai + 1
        assert body_ok["warnings"] == []

        # 4. Version conflict (409) khi gửi lại expected_version cũ
        r_conflict = client.patch(
            f"/api/contacts/{cid_a}",
            json={"display_name": "Ghi Đè Cũ", "expected_version": ver_hien_tai},
        )
        assert r_conflict.status_code == 409

        # 5. Kiểm tra Audit log bảo vệ PII: KHÔNG lưu SĐT hay email thô trong bảng events!
        async def _doc_event_audit(pool: asyncpg.Pool) -> dict[str, Any]:
            async with pool.acquire() as conn:
                ev = await conn.fetchrow(
                    "SELECT detail FROM events WHERE ref_id = $1 AND kind = 'khach.cap_nhat_ho_so' ORDER BY id DESC LIMIT 1",
                    cid_a,
                )
                return dict(ev["detail"]) if ev else {}

        ev_detail = _chay_sql(state["pool"], _doc_event_audit)
        raw_ev_str = json.dumps(ev_detail, ensure_ascii=False)
        assert "0912345678" not in raw_ev_str
        assert "maianh.vip@example.com" not in raw_ev_str
        assert set(ev_detail["changed_fields"]) == {"display_name", "phone", "email"}
        assert len(ev_detail["phone_fingerprint"]) == 16

        # 6. QD-01 & F-04: Webhook tin nhắn mới đến KHÔNG ĐƯỢC ghi đè tên nhân viên đã sửa VÀ KHÔNG ĐƯỢC tăng `contacts.version`!
        _chay_sql(
            state["pool"],
            lambda _p: id_svc.resolve_contact_point(
                account_id=ctx["tk_a"],
                external_user_id="zalo-user-qd01",
                display_name="Mèo Ú Zalo",
            ),
        )
        ct_sau_wh = client.get(f"/api/contacts/{cid_a}").json()
        assert ct_sau_wh["display_name"] == "Nguyễn Thị Mai Anh", "Webhook đã ghi đè mất tên nhân viên sửa!"
        assert ct_sau_wh["version"] == body_ok["version"], "F-04: Webhook chỉ cập nhật last_seen/handle không được tăng version hồ sơ!"
        assert ct_sau_wh["contact_points"][0]["handle"] == "Mèo Ú Zalo"
        assert ct_sau_wh["contact_points"][0]["platform_name"] == "Mèo Ú Zalo"

        # 7. Agent không có quyền xem PII không được ghi đè SĐT/email đã có (403), nhưng vẫn sửa được tên khi không gửi phone/email
        state["user"] = nguoi_thu("khach.doc", "khach.sua", id=ctx["agent_a1"], ten="agent_a1")
        assert client.patch(
            f"/api/contacts/{cid_a}",
            json={
                "display_name": "Nguyễn Thị Mai Anh",
                "phone": "0999000111",
                "expected_version": ct_sau_wh["version"],
            },
        ).status_code == 403
        r_ten_only = client.patch(
            f"/api/contacts/{cid_a}",
            json={
                "display_name": "Chị Nguyễn Thị Mai Anh",
                "expected_version": ct_sau_wh["version"],
            },
        )
        assert r_ten_only.status_code == 200
        assert r_ten_only.json()["pii_masked"] is True
        assert r_ten_only.json()["phone"].endswith("678") and r_ten_only.json()["phone"].startswith("*")

        # 8. QD-02: Cảnh báo trùng SĐT không chặn lưu, không tự merge, và KHÔNG lộ hồ sơ ngoài phạm vi quyền!
        res_b_in = _chay_sql(
            state["pool"],
            lambda _p: id_svc.resolve_contact_point(
                account_id=ctx["tk_a_fb"],
                external_user_id="fb-dup-in-scope",
                display_name="Mai Anh FB",
            ),
        )
        res_c_out = _chay_sql(
            state["pool"],
            lambda _p: id_svc.resolve_contact_point(
                account_id=ctx["tk_b"],
                external_user_id="ig-dup-out-scope",
                display_name="Khách Bí Mật IG",
            ),
        )
        # Đặt SĐT cho khách ngoài scope Kênh B
        state["user"] = nguoi_thu("khach.doc", "khach.sua", id=ctx["agent_b1"], ten="agent_b1")
        v_c = client.get(f"/api/contacts/{res_c_out.contact_id}").json()["version"]
        assert client.patch(
            f"/api/contacts/{res_c_out.contact_id}",
            json={"display_name": "Khách Bí Mật IG", "phone": "0988777666", "expected_version": v_c},
        ).status_code == 200

        # Manager Kênh A lưu SĐT trùng với khách TRONG scope (`cid_a`: 0912345678) -> 200 OK + có cảnh báo in-scope, KHÔNG tự merge!
        state["user"] = nguoi_thu("khach.doc", "khach.sua", id=ctx["manager_a"], ten="manager_a")
        v_b = client.get(f"/api/contacts/{res_b_in.contact_id}").json()["version"]
        r_dup_in = client.patch(
            f"/api/contacts/{res_b_in.contact_id}",
            json={"display_name": "Mai Anh FB", "phone": "0912 345 678", "expected_version": v_b},
        )
        assert r_dup_in.status_code == 200
        w_in = r_dup_in.json()["warnings"]
        assert len(w_in) == 1 and w_in[0]["code"] == "DUPLICATE_PHONE_IN_SCOPE"
        assert [m["contact_id"] for m in w_in[0]["matching_contacts"]] == [str(cid_a)]
        # Cả hai hồ sơ vẫn active độc lập (không auto-merge)
        assert client.get(f"/api/contacts/{cid_a}").json()["status"] == "active"
        assert client.get(f"/api/contacts/{res_b_in.contact_id}").json()["status"] == "active"

        # Manager Kênh A lưu SĐT `0988777666` (trùng với khách Kênh B ngoài scope!) -> 200 OK, warnings PHẢI RỖNG (0 lộ ID/tên/số lượng)!
        r_dup_out = client.patch(
            f"/api/contacts/{res_b_in.contact_id}",
            json={"display_name": "Mai Anh FB", "phone": "0988777666", "expected_version": r_dup_in.json()["version"]},
        )
        assert r_dup_out.status_code == 200
        assert r_dup_out.json()["warnings"] == [], "Cảnh báo trùng SĐT không được lộ sự tồn tại hồ sơ ngoài phạm vi!"
        assert "Khách Bí Mật IG" not in r_dup_out.text and str(res_c_out.contact_id) not in r_dup_out.text

        # Agent thường (`can_view_pii = False`) nhập SĐT mới trên khách chưa có SĐT trùng với `cid_a` -> warnings PHẢI RỖNG!
        res_d_ag = _chay_sql(
            state["pool"],
            lambda _p: id_svc.resolve_contact_point(
                account_id=ctx["tk_a"],
                external_user_id="zalo-ag-new",
                display_name="Khách Mới Agent",
            ),
        )
        state["user"] = nguoi_thu("khach.doc", "khach.sua", id=ctx["agent_a1"], ten="agent_a1")
        v_d = client.get(f"/api/contacts/{res_d_ag.contact_id}").json()["version"]
        r_dup_ag = client.patch(
            f"/api/contacts/{res_d_ag.contact_id}",
            json={"display_name": "Khách Mới Agent", "phone": "0912345678", "expected_version": v_d},
        )
        assert r_dup_ag.status_code == 200
        assert r_dup_ag.json()["warnings"] == [], "Agent bị che PII không được giải mã SĐT khách khác qua cảnh báo trùng!"


# ============================================================================
# NHÓM 8 & NHÓM 9: CRUD Sổ địa chỉ, Bất biến 1 mặc định & Tách biệt Snapshot Đơn
# ============================================================================


def test_08_09_so_dia_chi_mot_mac_dinh_pii_va_khong_doi_snapshot_don(csdl_kiem_thu: str) -> None:
    app, state = _tao_ung_dung_kiem_thu(csdl_kiem_thu)
    with TestClient(app) as client:
        ctx = _chay_sql(state["pool"], _dung_boi_canh_co_ban)
        id_svc = IdentityService(PostgresIdentityRepository(lambda: state["pool"]))
        res = _chay_sql(
            state["pool"],
            lambda _p: id_svc.resolve_contact_point(
                account_id=ctx["tk_a"],
                external_user_id="zalo-addr-01",
                display_name="Chị Hạnh Chủ Hồ Sơ",
            ),
        )
        cid = res.contact_id
        state["user"] = nguoi_thu("khach.doc", "khach.sua", id=ctx["manager_a"], ten="manager_a")

        # 1. Địa chỉ đầu tiên tự động thành mặc định dù gửi `is_default=False`
        r_a1 = client.post(
            f"/api/contacts/{cid}/addresses",
            json={
                "label": "Nhà riêng",
                "receiver_name": "Mẹ Chị Hạnh",
                "receiver_phone": "+84 934 111 222",
                "province_name": "TP. Hồ Chí Minh",
                "ward_name": "Phường Võ Thị Sáu",
                "district_name": "Quận 3",
                "street_address": "101 Nam Kỳ Khởi Nghĩa",
                "is_default": False,
            },
        )
        assert r_a1.status_code == 201, r_a1.text
        a1 = r_a1.json()
        assert a1["is_default"] is True
        assert a1["receiver_phone"] == "0934111222"

        # Không cập nhật ngược thông tin người nhận vào hồ sơ khách hàng!
        ct_check = client.get(f"/api/contacts/{cid}").json()
        assert ct_check["display_name"] == "Chị Hạnh Chủ Hồ Sơ"
        assert ct_check["phone"] is None

        # 2. Thêm địa chỉ thứ hai (`is_default=False`) -> địa chỉ 1 vẫn là mặc định duy nhất
        r_a2 = client.post(
            f"/api/contacts/{cid}/addresses",
            json={
                "label": "Cơ quan",
                "receiver_name": "Chị Hạnh",
                "receiver_phone": "0934999888",
                "province_name": "TP. Hồ Chí Minh",
                "ward_name": "Phường Bến Nghé",
                "street_address": "88 Nguyễn Huệ",
                "is_default": False,
            },
        )
        assert r_a2.status_code == 201
        a2 = r_a2.json()
        assert a2["is_default"] is False

        # 3. Đặt địa chỉ 2 làm mặc định -> địa chỉ 1 tự động hạ `is_default=False`
        r_def = client.post(f"/api/contacts/{cid}/addresses/{a2['id']}/default")
        assert r_def.status_code == 200 and r_def.json()["is_default"] is True
        ds_dc = client.get(f"/api/contacts/{cid}/addresses").json()["items"]
        assert [x["is_default"] for x in ds_dc] == [True, False]

        # 4. Ràng buộc cấp CSDL: cố tình UPDATE trực tiếp SQL để tạo 2 địa chỉ mặc định phải nổ UniqueViolationError!
        async def _ep_hai_mac_dinh_sql(pool: asyncpg.Pool) -> None:
            async with pool.acquire() as conn:
                with pytest.raises(asyncpg.UniqueViolationError):
                    await conn.execute(
                        "UPDATE contact_addresses SET is_default = TRUE WHERE id = $1",
                        UUID(a1["id"]),
                    )

        _chay_sql(state["pool"], _ep_hai_mac_dinh_sql)

        # 5. Tạo đơn hàng với snapshot người nhận tại thời điểm đặt đơn (Nhóm 9)
        async def _tao_don_snapshot(pool: asyncpg.Pool) -> tuple[UUID, str]:
            async with pool.acquire() as conn:
                oid = await conn.fetchval(
                    "INSERT INTO orders (ma_don, contact_id, channel, khach_ten, khach_sdt, khach_dia_chi, "
                    "tong_tien, payable_total_vnd, trang_thai, che_do_giao_dich) "
                    "VALUES ('DH-SNAP-01', $1, 'noi_bo', 'Chị Hạnh', '0934999888', "
                    "'88 Nguyễn Huệ, Phường Bến Nghé, TP. Hồ Chí Minh', 350000, 350000, 'da_chot', 'b1_lean') RETURNING id",
                    cid,
                )
                await conn.execute(
                    "INSERT INTO order_erp_revisions (order_id, cskh_order_id, revision_no, sales_order_name, "
                    "action_type, erp_branch, is_active, erp_grand_total_vnd, payable_total_vnd, "
                    "items_snapshot, receiver_snapshot, actor) "
                    "VALUES ($1, 'DH-SNAP-01', 1, 'SAL-SNAP-01', 'confirm', 'confirm_sales_order_atomic', TRUE, "
                    "350000, 350000, '[]'::jsonb, "
                    "'{\"receiver_name\":\"Chị Hạnh\",\"receiver_phone\":\"0934999888\",\"shipping_address\":\"88 Nguyễn Huệ\"}'::jsonb, 'mgr')",
                    oid,
                )
                snap = await conn.fetchval(
                    "SELECT jsonb_build_object('o', to_jsonb(o), 'rev', (SELECT to_jsonb(r) FROM order_erp_revisions r WHERE r.order_id = o.id))::text "
                    "FROM orders o WHERE o.id = $1",
                    oid,
                )
                return oid, snap

        oid_snap, snap_before = _chay_sql(state["pool"], _tao_don_snapshot)

        # 6. Chỉnh sửa địa chỉ 2 (kèm kiểm tra expected_version conflict & chặn giá trị masking '*')
        v_a2 = next(x["version"] for x in ds_dc if x["id"] == a2["id"])
        assert client.patch(
            f"/api/contacts/{cid}/addresses/{a2['id']}",
            json={"street_address": "***", "expected_version": v_a2},
        ).status_code == 422
        assert client.patch(
            f"/api/contacts/{cid}/addresses/{a2['id']}",
            json={"street_address": "99 Đồng Khởi", "expected_version": 999},
        ).status_code == 409

        r_upd = client.patch(
            f"/api/contacts/{cid}/addresses/{a2['id']}",
            json={
                "label": "Nhà riêng bạn trai Bảo - 0909888777",
                "district_name": "Quận 1",
                "street_address": "99 Đồng Khởi",
                "expected_version": v_a2,
            },
        )
        assert r_upd.status_code == 200 and "99 Đồng Khởi" in r_upd.json()["full_address"]

        # Kiểm chứng trigger chuẩn hóa SĐT trực tiếp cấp SQL trên `contact_addresses` (F-03, F-07)
        async def _kiem_trigger_sdt_dia_chi(pool: asyncpg.Pool) -> str:
            async with pool.acquire() as conn:
                await conn.execute(
                    "UPDATE contact_addresses SET receiver_phone = '+84 (28) 3822-9999' WHERE id = $1",
                    UUID(a1["id"]),
                )
                norm = await conn.fetchval(
                    "SELECT receiver_phone_normalized FROM contact_addresses WHERE id = $1",
                    UUID(a1["id"]),
                )
                await conn.execute(
                    "UPDATE contact_addresses SET receiver_phone = '0934111222' WHERE id = $1",
                    UUID(a1["id"]),
                )
                return str(norm)

        assert _chay_sql(state["pool"], _kiem_trigger_sdt_dia_chi) == "02838229999"

        # 7. Kiểm tra che toàn diện PII địa chỉ & chặn mọi thao tác ghi địa chỉ với nhân viên `agent` không có quyền PII (Mục 1, F-08, F-11)
        state["user"] = nguoi_thu("khach.doc", "khach.sua", id=ctx["agent_a1"], ten="agent_a1")
        ds_masked = client.get(f"/api/contacts/{cid}/addresses").json()["items"]
        by_id_masked = {x["id"]: x for x in ds_masked}
        m2 = by_id_masked[a2["id"]]
        m1 = by_id_masked[a1["id"]]
        assert m2["pii_masked"] is True
        assert m2["label"] == "***", "Nhãn tự do có nguy cơ chứa PII phải được che!"
        assert m1["label"] == "Nhà riêng", "Nhãn chuẩn an toàn được giữ lại"
        assert m2["receiver_name"] == "***"
        assert m2["ward_name"] == "***"
        assert m2["district_name"] == "***"
        assert m2["street_address"] == "***"
        assert m2["province_name"] == "TP. Hồ Chí Minh"
        assert m2["receiver_phone"].startswith("*") and m2["receiver_phone"].endswith("888")
        raw_masked_json = json.dumps(ds_masked, ensure_ascii=False)
        for pii_frag in ("99 Đồng Khởi", "Chị Hạnh", "Mẹ Chị Hạnh", "Phường Bến Nghé", "Quận 1", "bạn trai Bảo", "0909888777"):
            assert pii_frag not in raw_masked_json
        # Agent không có quyền PII bị chặn 403 trên TẤT CẢ thao tác thêm/sửa/đặt mặc định/xóa sổ địa chỉ!
        assert client.post(
            f"/api/contacts/{cid}/addresses",
            json={
                "label": "Nhà riêng",
                "receiver_name": "Người Lạ",
                "receiver_phone": "0911000222",
                "province_name": "Hà Nội",
                "ward_name": "Phường Tràng Tiền",
                "street_address": "1 Tràng Tiền",
            },
        ).status_code == 403
        assert client.patch(
            f"/api/contacts/{cid}/addresses/{a2['id']}",
            json={"label": "Cơ quan"},
        ).status_code == 403
        assert client.post(f"/api/contacts/{cid}/addresses/{a1['id']}/default").status_code == 403
        assert client.delete(f"/api/contacts/{cid}/addresses/{a2['id']}").status_code == 403

        # 8. Manager xóa địa chỉ mặc định `a2` -> `a1` tự động lên làm mặc định, và snapshot đơn hàng giữ nguyên 100%!
        state["user"] = nguoi_thu("khach.doc", "khach.sua", id=ctx["manager_a"], ten="manager_a")
        r_del = client.delete(f"/api/contacts/{cid}/addresses/{a2['id']}")
        assert r_del.status_code == 200
        assert r_del.json()["default_address_id"] == a1["id"]
        con_lai = client.get(f"/api/contacts/{cid}/addresses").json()["items"]
        assert len(con_lai) == 1 and con_lai[0]["id"] == a1["id"] and con_lai[0]["is_default"] is True

        async def _doc_lai_snapshot(pool: asyncpg.Pool) -> tuple[str, list[str]]:
            async with pool.acquire() as conn:
                snap = await conn.fetchval(
                    "SELECT jsonb_build_object('o', to_jsonb(o), 'rev', (SELECT to_jsonb(r) FROM order_erp_revisions r WHERE r.order_id = o.id))::text "
                    "FROM orders o WHERE o.id = $1",
                    oid_snap,
                )
                evs = await conn.fetch(
                    "SELECT detail::text AS d FROM events WHERE ref_id = $1 AND kind LIKE 'khach.dia_chi_%'",
                    cid,
                )
                return snap, [r["d"] for r in evs]

        snap_after, addr_events = _chay_sql(state["pool"], _doc_lai_snapshot)
        assert snap_after == snap_before, "Sửa/xóa sổ địa chỉ tuyệt đối không được làm đổi snapshot đơn hàng cũ!"
        # F-11: Nhật ký audit địa chỉ bất biến và timeline `/lich-su` tuyệt đối không chứa SĐT, số nhà hay nhãn tự do
        joined_evs = " ".join(addr_events)
        for forbidden in ("0934999888", "99 Đồng Khởi", "bạn trai Bảo", "0909888777", "Nhà riêng"):
            assert forbidden not in joined_evs
        ls_txt = json.dumps(client.get(f"/api/contacts/{cid}/lich-su").json(), ensure_ascii=False)
        assert "bạn trai Bảo" not in ls_txt and "0909888777" not in ls_txt


# ============================================================================
# NHÓM 10: Trường tùy chỉnh (Validation, PII Masking & Chuẩn bị Merge Phase 2)
# ============================================================================


def test_10_truong_tuy_chinh_validation_phan_quyen_pii_va_chuan_bi_merge(csdl_kiem_thu: str) -> None:
    app, state = _tao_ung_dung_kiem_thu(csdl_kiem_thu)
    with TestClient(app) as client:
        ctx = _chay_sql(state["pool"], _dung_boi_canh_co_ban)
        id_svc = IdentityService(PostgresIdentityRepository(lambda: state["pool"]))
        res = _chay_sql(
            state["pool"],
            lambda _p: id_svc.resolve_contact_point(
                account_id=ctx["tk_a"],
                external_user_id="zalo-cf-01",
                display_name="Khách Trường Tùy Chỉnh",
            ),
        )
        cid = res.contact_id

        state["user"] = nguoi_thu("khach.doc", "khach.sua", "cau_hinh.sua", id=ctx["manager_a"], ten="manager_a")

        # Không cho tạo mã trường đè lên khóa kỹ thuật nội bộ
        assert client.post(
            "/api/truong-khach",
            json={"ma": "erp_customer_id", "nhan": "Mã ERP giả", "kieu": "chu"},
        ).status_code == 422

        # Tạo:
        # - 1 trường đã phân loại tường minh KHÔNG PII (`loai_da`, `la_du_lieu_ca_nhan=False` -> `da_phan_loai_pii=True`)
        # - 1 trường chưa phân loại kiểu cũ (`ghi_chu_chua_pl`, không truyền `la_du_lieu_ca_nhan` -> `da_phan_loai_pii=False`, F-09 bảo vệ bảo thủ!)
        # - 1 trường PII tường minh (`sdt_nguoi_than`, `la_du_lieu_ca_nhan=True`)
        assert client.post(
            "/api/truong-khach",
            json={
                "ma": "loai_da",
                "nhan": "Loại da",
                "kieu": "chon",
                "lua_chon": ["dầu", "khô"],
                "la_du_lieu_ca_nhan": False,
            },
        ).status_code == 201
        assert client.post(
            "/api/truong-khach",
            json={"ma": "ghi_chu_chua_pl", "nhan": "Trường cũ chưa phân loại", "kieu": "chu"},
        ).status_code == 201
        assert client.post(
            "/api/truong-khach",
            json={"ma": "sdt_nguoi_than", "nhan": "SĐT người thân", "kieu": "chu", "la_du_lieu_ca_nhan": True},
        ).status_code == 201

        # Chặn lưu giá trị che '*' vào trường PII
        assert client.put(
            f"/api/contacts/{cid}/truong",
            json={"gia_tri": {"sdt_nguoi_than": "*******123"}},
        ).status_code == 422

        r_put = client.put(
            f"/api/contacts/{cid}/truong",
            json={
                "gia_tri": {
                    "loai_da": "dầu",
                    "ghi_chu_chua_pl": "Ưa mùi trà trắng",
                    "sdt_nguoi_than": "0911222333",
                }
            },
        )
        assert r_put.status_code == 200
        assert r_put.json()["profile"] == {
            "created_from": "inbound",
            "loai_da": "dầu",
            "ghi_chu_chua_pl": "Ưa mùi trà trắng",
            "sdt_nguoi_than": "0911222333",
        }

        # Kiểm tra expected_version conflict trên PUT /truong
        assert client.put(
            f"/api/contacts/{cid}/truong",
            json={"gia_tri": {"loai_da": "khô"}, "expected_version": 999},
        ).status_code == 409

        # F-09: Agent thường (`can_view_pii=False`) thấy `loai_da` (đã phân loại an toàn), nhưng CẢ `sdt_nguoi_than` LẪN trường chưa phân loại `ghi_chu_chua_pl` đều bị che bảo thủ "***"!
        state["user"] = nguoi_thu("khach.doc", "khach.sua", id=ctx["agent_a1"], ten="agent_a1")
        ct_ag = client.get(f"/api/contacts/{cid}").json()
        assert ct_ag["profile"]["loai_da"] == "dầu"
        assert ct_ag["profile"]["ghi_chu_chua_pl"] == "***"
        assert ct_ag["profile"]["sdt_nguoi_than"] == "***"
        # Bị chặn 403 cả khi ghi đè lẫn khi ghi mới vào trường PII trên một khách chưa có giá trị
        assert client.put(
            f"/api/contacts/{cid}/truong",
            json={"gia_tri": {"sdt_nguoi_than": "0900000000"}},
        ).status_code == 403
        res_empty = _chay_sql(
            state["pool"],
            lambda _p: id_svc.resolve_contact_point(
                account_id=ctx["tk_a"],
                external_user_id="zalo-cf-empty",
                display_name="Khách Chưa Có PII",
            ),
        )
        assert client.put(
            f"/api/contacts/{res_empty.contact_id}/truong",
            json={"gia_tri": {"sdt_nguoi_than": "0912000111"}},
        ).status_code == 403
        # Và bị chặn 403 nếu cố nhét chuỗi PII (email/địa chỉ/SĐT) vào trường tùy chỉnh thường
        assert client.put(
            f"/api/contacts/{res_empty.contact_id}/truong",
            json={"gia_tri": {"ghi_chu_chua_pl": "Số 15 Lê Lợi, Phường Bến Nghé"}},
        ).status_code == 403
        # Nhưng vẫn sửa được trường không phải PII (`loai_da`)
        assert client.put(
            f"/api/contacts/{cid}/truong",
            json={"gia_tri": {"loai_da": "khô"}},
        ).status_code == 200

        # Kiểm chứng cột `contacts.profile` sạch tuyệt đối và `contacts.profile_field_versions` ghi đúng version từng trường (F-01)
        async def _doc_ver_truong(pool: asyncpg.Pool) -> tuple[dict[str, Any], dict[str, Any]]:
            async with pool.acquire() as conn:
                row_v = await conn.fetchrow(
                    "SELECT profile, profile_field_versions FROM contacts WHERE id = $1",
                    cid,
                )
                return dict(row_v["profile"]), dict(row_v["profile_field_versions"])

        prof_db, ver_db = _chay_sql(state["pool"], _doc_ver_truong)
        assert "profile_field_versions" not in prof_db
        assert ver_db["loai_da"] > ver_db["sdt_nguoi_than"]

        # Kiểm chứng helper chuẩn bị dữ liệu gộp/hoàn tác trường tùy chỉnh cho Phase 2
        prep = truong_khach.chuan_bi_gop_profile_truong_khach(
            {"created_from": "inbound", "erp_customer_id": "CUST-SRC", "loai_da": "dầu", "ngay_sinh": "1998-05-10"},
            {"created_from": "inbound", "erp_customer_id": "CUST-DST", "loai_da": "khô"},
            [{"ma": "loai_da"}, {"ma": "ngay_sinh"}],
        )
        assert prep["merged_target_profile"]["erp_customer_id"] == "CUST-DST"
        assert prep["merged_target_profile"]["loai_da"] == "khô"
        assert prep["merged_target_profile"]["ngay_sinh"] == "1998-05-10"
        assert prep["copied_keys"] == ["ngay_sinh"]
        assert prep["conflicting_keys"] == {"loai_da": {"source": "dầu", "target": "khô"}}
        assert prep["snapshot"]["source_custom_fields"] == {"loai_da": "dầu", "ngay_sinh": "1998-05-10"}


# ============================================================================
# NHÓM 11: CRUD Ghi chú, Bảo toàn tác giả ban đầu & Phân quyền QD-04
# ============================================================================


def test_11_crud_ghi_chu_bao_toan_tac_gia_va_phan_quyen_qd04(csdl_kiem_thu: str) -> None:
    app, state = _tao_ung_dung_kiem_thu(csdl_kiem_thu)
    with TestClient(app) as client:
        ctx = _chay_sql(state["pool"], _dung_boi_canh_co_ban)
        id_svc = IdentityService(PostgresIdentityRepository(lambda: state["pool"]))
        res = _chay_sql(
            state["pool"],
            lambda _p: id_svc.resolve_contact_point(
                account_id=ctx["tk_a"],
                external_user_id="zalo-note-01",
                display_name="Khách Ghi Chú QD-04",
            ),
        )
        cid = res.contact_id

        # 1. Auditor có `khach.doc` + `khach.xem_tat_ca` NHƯNG KHÔNG CÓ `khach.sua` -> CẤM ghi/sửa/xóa (403)!
        state["user"] = nguoi_thu("khach.doc", "khach.xem_tat_ca", id=ctx["auditor"], ten="auditor")
        assert client.post(f"/api/contacts/{cid}/notes", json={"body": "Cố thêm", "visibility": "team"}).status_code == 403

        # 2. Nhân viên `agent_a1` có `khach.sua`: tạo được ghi chú `team`, KHÔNG tạo được ghi chú `manager` (403)
        state["user"] = nguoi_thu("khach.doc", "khach.sua", id=ctx["agent_a1"], ten="agent_a1")
        assert client.post(
            f"/api/contacts/{cid}/notes",
            json={"body": "Mật", "visibility": "manager"},
        ).status_code == 403

        r_n1 = client.post(
            f"/api/contacts/{cid}/notes",
            json={"body": "Khách thích giao giờ hành chính", "visibility": "team"},
        )
        assert r_n1.status_code == 201, r_n1.text
        n1 = r_n1.json()
        assert n1["created_by"] == str(ctx["agent_a1"])
        assert n1["author_name"] == "Nguyễn Thảo"

        # `agent_a1` tự sửa được ghi chú của chính mình
        r_n1_self = client.patch(
            f"/api/contacts/{cid}/notes/{n1['id']}",
            json={"body": "Khách thích giao sáng 9h-11h"},
        )
        assert r_n1_self.status_code == 200
        assert r_n1_self.json()["created_by"] == str(ctx["agent_a1"])

        # 3. Nhân viên `agent_a2` cùng kênh KHÔNG sửa hoặc xóa được ghi chú của `agent_a1` (403)
        state["user"] = nguoi_thu("khach.doc", "khach.sua", id=ctx["agent_a2"], ten="agent_a2")
        assert client.patch(
            f"/api/contacts/{cid}/notes/{n1['id']}",
            json={"body": "Sửa trộm"},
        ).status_code == 403
        assert client.delete(f"/api/contacts/{cid}/notes/{n1['id']}").status_code == 403

        # 4. Quản lý kênh `manager_a` có `khach.sua`:
        #    - Tạo được ghi chú `manager` (ẩn hoàn toàn với `agent_a1`/`agent_a2`).
        #    - Sửa được ghi chú của `agent_a1` NHƯNG PHẢI BẢO TOÀN `created_by` & `author_name` ban đầu là Nguyễn Thảo!
        state["user"] = nguoi_thu("khach.doc", "khach.sua", id=ctx["manager_a"], ten="manager_a")
        r_nm = client.post(
            f"/api/contacts/{cid}/notes",
            json={"body": "Ghi chú riêng cho quản lý", "visibility": "manager"},
        )
        assert r_nm.status_code == 201
        nm_id = r_nm.json()["id"]

        r_mgr_edit = client.patch(
            f"/api/contacts/{cid}/notes/{n1['id']}",
            json={"body": "Khách thích giao sáng 9h-11h (đã xác nhận)"},
        )
        assert r_mgr_edit.status_code == 200
        edited = r_mgr_edit.json()
        assert edited["created_by"] == str(ctx["agent_a1"]), "Chỉnh sửa ghi chú không được ghi đè tác giả ban đầu!"
        assert edited["author_name"] == "Nguyễn Thảo"
        assert edited["updated_by"] == str(ctx["manager_a"])
        assert edited["updated_by_name"] == "Trần Quản Lý A"

        # Agent thường không thấy ghi chú `manager`, và gọi thẳng `PATCH`/`DELETE` vào ID ghi chú `manager` nhận 404!
        state["user"] = nguoi_thu("khach.doc", "khach.sua", id=ctx["agent_a1"], ten="agent_a1")
        ds_ag_notes = client.get(f"/api/contacts/{cid}/notes").json()["items"]
        assert [x["id"] for x in ds_ag_notes] == [n1["id"]]
        assert ds_ag_notes[0]["pii_redacted"] is True
        assert client.patch(f"/api/contacts/{cid}/notes/{nm_id}", json={"body": "dò"}).status_code == 404
        assert client.delete(f"/api/contacts/{cid}/notes/{nm_id}").status_code == 404

        # Vì `n1` đã được `manager_a` cập nhật (`updated_by = manager_a`), `agent_a1` (`can_view_pii=False`) bị chặn 403 không được xóa/ghi đè sửa đổi của quản lý;
        # nhưng vẫn xóa được ghi chú mới do chính `agent_a1` tạo mà chưa có quản lý can thiệp!
        assert client.delete(f"/api/contacts/{cid}/notes/{n1['id']}").status_code == 403
        r_own_del = client.post(
            f"/api/contacts/{cid}/notes",
            json={"body": "Khách hẹn gọi lại chiều", "visibility": "team"},
        )
        assert r_own_del.status_code == 201
        assert client.delete(f"/api/contacts/{cid}/notes/{r_own_del.json()['id']}").status_code == 200

        # 5. F-10 FAIL-CLOSED: Ghi chú tự do `team` chứa thông tin cá nhân ngữ cảnh tinh vi KHÔNG KHỚP bất kỳ regex/từ khóa nào
        #    (không SĐT, không email, không từ khóa y tế/đường phố trong regex) VẪN PHẢI bị che fail-closed hoàn toàn khi `can_view_pii=False`!
        state["user"] = nguoi_thu("khach.doc", "khach.sua", id=ctx["manager_a"], ten="manager_a")
        noi_dung_pii_ngu_canh = (
            "Khách là vợ anh Tuấn giám đốc công ty ABC, nhà gần chợ cũ, hay qua cơ quan chồng nhận hàng"
        )
        r_pii_note = client.post(
            f"/api/contacts/{cid}/notes",
            json={
                "body": noi_dung_pii_ngu_canh,
                "visibility": "team",
            },
        )
        assert r_pii_note.status_code == 201
        pii_note_id = r_pii_note.json()["id"]
        # Chứng minh câu này hoàn toàn KHÔNG khớp heuristic regex, nhưng vẫn được fail-closed bảo vệ!
        assert khach_hang_360.co_kha_nang_chua_pii_van_ban(noi_dung_pii_ngu_canh) is False

        state["user"] = nguoi_thu("khach.doc", "khach.sua", id=ctx["agent_a1"], ten="agent_a1")
        # Agent không có quyền PII vẫn bị chặn lớp phòng vệ đầu vào nếu cố ghi PII rõ ràng vào ghi chú `team` (403)
        assert client.post(
            f"/api/contacts/{cid}/notes",
            json={"body": "Email khách là khach.moi@yahoo.com", "visibility": "team"},
        ).status_code == 403
        # Kiểm chứng FAIL-CLOSED trên cả 4 bề mặt: `/notes`, `GET /contacts/{id}` (detail), `/bang` (danh sách & tìm kiếm), và `/lich-su` (timeline)!
        notes_ag_after = client.get(f"/api/contacts/{cid}/notes").json()["items"]
        n_redacted = next(x for x in notes_ag_after if x["id"] == pii_note_id)
        assert n_redacted["pii_redacted"] is True
        ct_ag_notes = client.get(f"/api/contacts/{cid}").json()
        bang_ag_notes = client.get("/api/contacts/bang").json()
        tim_ag_notes = client.get("/api/contacts/bang", params={"q": "vợ anh Tuấn"}).json()
        assert tim_ag_notes["total"] == 0, "Tìm kiếm danh sách không được dò vào nội dung ghi chú!"
        lich_su_ag = client.get(f"/api/contacts/{cid}/lich-su").json()
        for secret_frag in ("vợ anh Tuấn", "giám đốc công ty ABC", "cơ quan chồng"):
            assert secret_frag not in json.dumps(notes_ag_after, ensure_ascii=False)
            assert secret_frag not in json.dumps(ct_ag_notes, ensure_ascii=False)
            assert secret_frag not in json.dumps(bang_ag_notes, ensure_ascii=False)
            assert secret_frag not in json.dumps(lich_su_ag, ensure_ascii=False)
        assert client.patch(
            f"/api/contacts/{cid}/notes/{pii_note_id}",
            json={"body": "Ghi đè"},
        ).status_code == 403

        # Kiểm chứng ghi chú nội bộ tuyệt đối không được đưa vào đường sinh ngữ cảnh AI
        for rel in ("agent/core/agent.py", "agent/core/ho_so_khach.py", "agent/core/tools.py"):
            assert "contact_notes" not in (ROOT / rel).read_text(encoding="utf-8"), rel


# ============================================================================
# NHÓM 12: Liên kết ERP Customer 1:N, JIT, Chống xung đột & 0 giữ PG TX qua HTTP
# ============================================================================


def test_12_lien_ket_erp_customer_1_n_jit_chong_xung_dot_va_khong_giu_pg_tx_qua_http(
    csdl_kiem_thu: str,
) -> None:
    async def _chay() -> None:
        async with _pool_da_migrate(csdl_kiem_thu) as pool:
            ctx = await _dung_boi_canh_co_ban(pool)
            id_svc = IdentityService(PostgresIdentityRepository(lambda: pool))

            # 1. Tin nhắn đến tạo contact nhưng tạo 0 liên kết ERP
            r_a = await id_svc.resolve_contact_point(
                account_id=ctx["tk_a"],
                external_user_id="zalo-erp-a",
                display_name="Chị Mai ERP",
            )
            r_b = await id_svc.resolve_contact_point(
                account_id=ctx["tk_a"],
                external_user_id="zalo-erp-b",
                display_name="Chị Mai Trùng SĐT",
            )
            async with pool.acquire() as conn:
                assert await lien_ket_erp_khach.danh_sach_lien_ket_erp_cua_contact(conn, r_a.contact_id) == []

            # 2. Giả lập cổng HTTP ERPNext kiểm tra cứng: tại thời điểm xử lý HTTP tuyệt đối KHÔNG có giao dịch PG nào đang mở `idle in transaction`!
            erp_customers: dict[str, dict[str, Any]] = {}
            http_calls: list[tuple[str, str]] = []

            async def _handler(request: httpx.Request) -> httpx.Response:
                http_calls.append((request.method, request.url.path))
                async with pool.acquire() as conn_probe:
                    open_tx = await conn_probe.fetchval(
                        """
                        SELECT COUNT(*)::int FROM pg_stat_activity
                        WHERE datname = current_database()
                          AND pid <> pg_backend_pid()
                          AND state LIKE 'idle in transaction%'
                        """
                    )
                    assert open_tx == 0, f"Phát hiện giữ PostgreSQL transaction qua HTTP request {request.url}!"

                path = request.url.path
                if request.method == "GET" and path == "/api/resource/Customer":
                    filters = json.loads(request.url.params.get("filters") or "[]")
                    # Đảm bảo tuyệt đối không truy vấn nối khách theo mobile_no!
                    assert all(f[0] != "mobile_no" for f in filters), f"Cấm tìm Customer ERP theo SĐT: {filters}"
                    cid_q = next((f[2] for f in filters if f[0] == "custom_cskh_contact_id"), "")
                    matched = [v for v in erp_customers.values() if v.get("custom_cskh_contact_id") == cid_q and v.get("disabled", 0) == 0]
                    return httpx.Response(200, json={"data": matched})

                if request.method == "GET" and path in ("/api/resource/Customer Group", "/api/resource/Territory"):
                    return httpx.Response(200, json={"data": [{"name": "All Leaf"}]})

                if request.method == "POST" and path == "/api/resource/Customer":
                    payload = json.loads(request.content.decode("utf-8"))
                    cname = payload["customer_name"]
                    doc = {
                        "name": cname,
                        "customer_name": cname,
                        "custom_cskh_contact_id": payload.get("custom_cskh_contact_id"),
                        "mobile_no": payload.get("mobile_no"),
                        "creation": "2026-12-07 10:00:00",
                        "disabled": 0,
                    }
                    erp_customers[cname] = doc
                    return httpx.Response(200, json={"data": doc})

                if request.method == "GET" and path.startswith("/api/resource/Customer/"):
                    from urllib.parse import unquote

                    cname = unquote(path.removeprefix("/api/resource/Customer/"))
                    if cname not in erp_customers:
                        return httpx.Response(404, json={"message": "Not found"})
                    return httpx.Response(200, json={"data": erp_customers[cname]})

                return httpx.Response(404, json={})

            mock_http = httpx.AsyncClient(
                base_url="http://erpnext.mock.local",
                transport=httpx.MockTransport(_handler),
            )
            erp = NguonErpNext(
                goc="http://erpnext.mock.local",
                api_key="k",
                api_secret="s",
                ma_kho="WH_MAIN - POC",
                pricelist="POC-PL-RETAIL",
                client=mock_http,
            )
            try:
                # 3. JIT tạo ERP Customer cho `r_a` và cho `r_b` với CÙNG SĐT `0901234567` -> tạo 2 ERP Customer riêng biệt!
                cust_a1 = await erp.bao_dam_khach_v2(
                    cskh_contact_id=str(r_a.contact_id),
                    ten="Chị Mai",
                    sdt="0901234567",
                )
                cust_b1 = await erp.bao_dam_khach_v2(
                    cskh_contact_id=str(r_b.contact_id),
                    ten="Chị Mai Khác",
                    sdt="0901234567",
                )
                assert cust_a1 != cust_b1

                # Gọi lặp idempotent cho `r_a` trả lại đúng `cust_a1`, không tạo bản thứ hai
                assert await erp.bao_dam_khach_v2(
                    cskh_contact_id=str(r_a.contact_id),
                    ten="Chị Mai",
                    sdt="0901234567",
                ) == cust_a1

                # 4. Ngăn chặn liên kết mâu thuẫn: dùng `cust_a1` cho `r_b` phải bị chặn 409 CUSTOMER_CONTACT_MISMATCH!
                with pytest.raises(LoiTuChoiNghiepVuERP) as exc_mis:
                    await erp.bao_dam_khach_v2(
                        cskh_contact_id=str(r_b.contact_id),
                        ten="Chị Mai Khác",
                        customer_override=cust_a1,
                    )
                assert exc_mis.value.http_status == 409
                assert exc_mis.value.ma_loi == "CUSTOMER_CONTACT_MISMATCH"

                # 5. Hỗ trợ 1:N trên cùng một contact (chuẩn bị dữ liệu merge Phase 2: 1 primary + N secondary)
                erp_customers["CUST-HIST-MERGED"] = {
                    "name": "CUST-HIST-MERGED",
                    "customer_name": "CUST-HIST-MERGED",
                    "custom_cskh_contact_id": str(uuid4()),
                    "creation": "2026-11-01 09:00:00",
                    "disabled": 0,
                }
                async with pool.acquire() as conn:
                    async with conn.transaction():
                        lk_2 = await lien_ket_erp_khach.ghi_nhan_lien_ket_erp_khach(
                            conn,
                            contact_id=r_a.contact_id,
                            erp_customer_id="CUST-HIST-MERGED",
                            link_source="contact_merge",
                            origin_contact_id=r_a.contact_id,
                            dat_lam_chinh_neu_chua_co=False,
                        )
                        assert lk_2 is not None and lk_2["is_primary"] is False
                        ds_lk = await lien_ket_erp_khach.danh_sach_lien_ket_erp_cua_contact(conn, r_a.contact_id)
                        assert len(ds_lk) == 2
                        assert [x["is_primary"] for x in ds_lk] == [True, False]

                        # Ràng buộc cấp DB: dùng savepoint để kiểm chứng UniqueViolationError mà không hủy TX ngoài
                        with pytest.raises(asyncpg.UniqueViolationError):
                            async with conn.transaction():
                                await conn.execute(
                                    "INSERT INTO contact_erp_links (contact_id, erp_customer_id, is_primary, status, origin_contact_id) "
                                    "VALUES ($1, $2, FALSE, 'active', $1)",
                                    r_b.contact_id,
                                    cust_a1,
                                )

                # Khi đã có liên kết 1:N hợp lệ trong `contact_erp_links`, `customer_override="CUST-HIST-MERGED"` cho `r_a` được chấp nhận!
                assert await erp.bao_dam_khach_v2(
                    cskh_contact_id=str(r_a.contact_id),
                    ten="Chị Mai",
                    customer_override="CUST-HIST-MERGED",
                ) == "CUST-HIST-MERGED"
            finally:
                await mock_http.aclose()

    asyncio.run(_chay())


# ============================================================================
# NHÓM 13: Lịch sử đơn hàng (Trực tiếp không hội thoại, Legacy, Deduplication, Scope & Chống lộ theo ERP ID)
# ============================================================================


def test_13_lich_su_don_hang_truc_tiep_legacy_dedup_va_scope(csdl_kiem_thu: str) -> None:
    app, state = _tao_ung_dung_kiem_thu(csdl_kiem_thu)
    with TestClient(app) as client:
        ctx = _chay_sql(state["pool"], _dung_boi_canh_co_ban)

        async def _seed_orders(pool: asyncpg.Pool) -> dict[str, UUID]:
            async with pool.acquire() as conn:
                c_a = await conn.fetchval(
                    "INSERT INTO contacts (display_name, phone) VALUES ('Khách Đơn Hàng A', '0904111222') RETURNING id"
                )
                c_other = await conn.fetchval(
                    "INSERT INTO contacts (display_name, phone) VALUES ('Khách Đã Unmerge B', '0904333444') RETURNING id"
                )
                pt_a_zoa = await conn.fetchval(
                    "INSERT INTO contact_points (contact_id, channel_account_id, external_user_id) "
                    "VALUES ($1, $2, 'u-ord-zoa') RETURNING id",
                    c_a,
                    ctx["tk_a"],
                )
                pt_a_ig = await conn.fetchval(
                    "INSERT INTO contact_points (contact_id, channel_account_id, external_user_id) "
                    "VALUES ($1, $2, 'u-ord-ig') RETURNING id",
                    c_a,
                    ctx["tk_b"],
                )
                await conn.execute(
                    "INSERT INTO contact_points (contact_id, channel_account_id, external_user_id) "
                    "VALUES ($1, $2, 'u-ord-other')",
                    c_other,
                    ctx["tk_a"],
                )

                cv_zoa = await conn.fetchval(
                    "INSERT INTO conversations (account_id, contact_id, contact_point_id, external_id, channel, customer_ref) "
                    "VALUES ($1, $2, $3, 'cv-ord-zoa', 'zalo_oa', 'u-ord-zoa') RETURNING id",
                    ctx["tk_a"],
                    c_a,
                    pt_a_zoa,
                )
                cv_ig = await conn.fetchval(
                    "INSERT INTO conversations (account_id, contact_id, contact_point_id, external_id, channel, customer_ref) "
                    "VALUES ($1, $2, $3, 'cv-ord-ig', 'instagram', 'u-ord-ig') RETURNING id",
                    ctx["tk_b"],
                    c_a,
                    pt_a_ig,
                )

                # 1. Đơn B1-Lean TRỰC TIẾP không có hội thoại (`conversation_id IS NULL`)
                oid_direct = await conn.fetchval(
                    "INSERT INTO orders (ma_don, contact_id, conversation_id, channel, erp_ma_don, erp_customer_id, "
                    "khach_ten, khach_sdt, khach_dia_chi, tong_tien, goods_subtotal_vnd, goods_net_total_vnd, "
                    "phi_van_chuyen, payable_total_vnd, trang_thai, che_do_giao_dich, trang_thai_thuong_mai, trang_thai_giu_hang) "
                    "VALUES ('DH-DIRECT-NO-CONV', $1, NULL, 'noi_bo', 'SAL-ORD-DIRECT', 'CUST-A-MAIN', "
                    "'Khách A', '0904111222', 'Q1, HCM', 400000, 400000, 400000, 25000, 425000, 'da_chot', 'b1_lean', 'da_xac_nhan', 'da_giu_du') "
                    "RETURNING id",
                    c_a,
                )
                await lien_ket_erp_khach.ghi_nhan_lien_ket_erp_khach(
                    conn,
                    contact_id=c_a,
                    erp_customer_id="CUST-A-MAIN",
                    link_source="jit_order_confirm",
                    first_order_id=oid_direct,
                    origin_contact_id=c_a,
                )

                # 2. Đơn B1-Lean qua hội thoại Kênh A có 2 dòng `shipping_waybill_requests` (kiểm chứng deduplication!)
                oid_zoa = await conn.fetchval(
                    "INSERT INTO orders (ma_don, contact_id, conversation_id, channel, erp_ma_don, erp_customer_id, "
                    "khach_ten, khach_sdt, khach_dia_chi, tong_tien, payable_total_vnd, trang_thai, che_do_giao_dich, trang_thai_thuong_mai) "
                    "VALUES ('DH-CONV-ZOA', $1, $2, 'zalo_oa', 'SAL-ORD-ZOA', 'CUST-A-MAIN', "
                    "'Khách A', '0904111222', 'Q1, HCM', 300000, 330000, 'da_chot', 'b1_lean', 'da_xac_nhan') RETURNING id",
                    c_a,
                    cv_zoa,
                )
                await conn.execute(
                    "INSERT INTO shipping_waybill_requests (order_id, ma_don, provider, client_order_code, trang_thai) "
                    "VALUES ($1, 'DH-CONV-ZOA', 'ghn', 'DH-CONV-ZOA', 'confirmed')",
                    oid_zoa,
                )
                await conn.execute(
                    "INSERT INTO order_erp_revisions (order_id, cskh_order_id, revision_no, sales_order_name, "
                    "action_type, erp_branch, is_active, erp_grand_total_vnd, payable_total_vnd, items_snapshot, receiver_snapshot, actor) VALUES "
                    "($1, 'DH-CONV-ZOA', 1, 'SAL-ORD-ZOA-1', 'confirm', 'confirm_sales_order_atomic', FALSE, 300000, 330000, '[]'::jsonb, '{}'::jsonb, 'mgr'), "
                    "($1, 'DH-CONV-ZOA', 2, 'SAL-ORD-ZOA', 'amend_shipping_info', 'shipping_info', TRUE, 300000, 330000, '[]'::jsonb, '{}'::jsonb, 'mgr')",
                    oid_zoa,
                )

                # 3. Đơn Legacy chưa có `orders.contact_id` (`contact_id IS NULL`), liên kết qua `cv_zoa.contact_id = c_a`
                await conn.execute(
                    "INSERT INTO orders (ma_don, contact_id, conversation_id, channel, "
                    "khach_ten, khach_sdt, khach_dia_chi, tong_tien, trang_thai, che_do_giao_dich) "
                    "VALUES ('DH-LEGACY-CONV', NULL, $1, 'zalo_oa', 'Khách A', '0904111222', 'Q1, HCM', 190000, 'da_chot', 'legacy')",
                    cv_zoa,
                )

                # 4. Đơn B1-Lean qua hội thoại Kênh B (Instagram — ngoài phạm vi của nhân viên Kênh A!)
                await conn.execute(
                    "INSERT INTO orders (ma_don, contact_id, conversation_id, channel, payable_total_vnd, tong_tien, "
                    "khach_ten, khach_sdt, khach_dia_chi, trang_thai, che_do_giao_dich, trang_thai_thuong_mai) "
                    "VALUES ('DH-CONV-IG-SECRET', $1, $2, 'instagram', 500000, 500000, 'Khách A', '0904111222', 'Q1', 'da_chot', 'b1_lean', 'da_xac_nhan')",
                    c_a,
                    cv_ig,
                )

                # 5. Đơn của hồ sơ KHÁC (`c_other`) nhưng mang cùng chuỗi `erp_customer_id = 'CUST-A-MAIN'` (mô phỏng sau unmerge)
                #    -> TUYỆT ĐỐI KHÔNG ĐƯỢC lộ vào lịch sử đơn của `c_a`!
                await conn.execute(
                    "INSERT INTO orders (ma_don, contact_id, conversation_id, channel, erp_customer_id, payable_total_vnd, tong_tien, "
                    "khach_ten, khach_sdt, khach_dia_chi, trang_thai, che_do_giao_dich, trang_thai_thuong_mai) "
                    "VALUES ('DH-OTHER-CONTACT-SAME-ERP', $1, NULL, 'noi_bo', 'CUST-A-MAIN', 880000, 880000, "
                    "'Khách B', '0904333444', 'Q7', 'da_chot', 'b1_lean', 'da_xac_nhan')",
                    c_other,
                )

                return {"c_a": c_a, "c_other": c_other, "oid_direct": oid_direct, "oid_zoa": oid_zoa}

        d = _chay_sql(state["pool"], _seed_orders)

        # Quản trị (`khach.xem_tat_ca` + `don.doc`) thấy đủ 4 đơn của `c_a` trên CẢ Customer 360 lẫn `/api/don-hang-thuong-mai`,
        # KHÔNG bị nhân đôi `DH-CONV-ZOA`, và KHÔNG lộ `DH-OTHER-CONTACT-SAME-ERP`!
        state["user"] = nguoi_thu("khach.doc", "khach.xem_tat_ca", "don.doc", id=ctx["admin"], ten="admin")
        res_admin = client.get(f"/api/contacts/{d['c_a']}/orders").json()
        ma_admin = [o["ma_don"] for o in res_admin["items"]]
        assert len(ma_admin) == 4 and len(set(ma_admin)) == 4
        assert set(ma_admin) == {"DH-DIRECT-NO-CONV", "DH-CONV-ZOA", "DH-LEGACY-CONV", "DH-CONV-IG-SECRET"}
        assert "DH-OTHER-CONTACT-SAME-ERP" not in ma_admin
        assert client.get(f"/api/don-hang-thuong-mai/{d['oid_direct']}").status_code == 200
        erp_admin = client.get(f"/api/contacts/{d['c_a']}/erp-links").json()["items"]
        assert erp_admin[0]["first_order_id"] == str(d["oid_direct"])

        by_ma = {o["ma_don"]: o for o in res_admin["items"]}
        assert by_ma["DH-DIRECT-NO-CONV"]["payable_total_vnd"] == 425000
        assert by_ma["DH-DIRECT-NO-CONV"]["axes"]["thuong_mai"] == "da_xac_nhan"
        assert by_ma["DH-DIRECT-NO-CONV"]["axes"]["giu_hang"] == "da_giu_du"

        # Chính sách F-02 đã chốt:
        # - Đơn trực tiếp không gắn hội thoại (`conversation_id IS NULL`) là đơn nội bộ dùng chung:
        #   Nhân viên Kênh A (`agent_a1` có `don.doc`, KHÔNG cần `xem_tat_ca`) thấy cả đơn trực tiếp (`DH-DIRECT-NO-CONV`)
        #   lẫn 2 đơn gắn hội thoại Kênh A (`DH-CONV-ZOA`, `DH-LEGACY-CONV`), nhưng VẪN BỊ CHẶN hoàn toàn đơn gắn hội thoại Kênh B (`DH-CONV-IG-SECRET`)!
        state["user"] = nguoi_thu("khach.doc", "don.doc", id=ctx["agent_a1"], ten="agent_a1")
        res_ag = client.get(f"/api/contacts/{d['c_a']}/orders").json()
        assert {o["ma_don"] for o in res_ag["items"]} == {"DH-DIRECT-NO-CONV", "DH-CONV-ZOA", "DH-LEGACY-CONV"}
        ct_ag = client.get(f"/api/contacts/{d['c_a']}").json()
        assert {o["ma_don"] for o in ct_ag["orders"]} == {"DH-DIRECT-NO-CONV", "DH-CONV-ZOA", "DH-LEGACY-CONV"}
        ds_cm08_ag = client.get("/api/don-hang-thuong-mai").json()["items"]
        assert {o["ma_don"] for o in ds_cm08_ag} == {
            "DH-DIRECT-NO-CONV",
            "DH-OTHER-CONTACT-SAME-ERP",
            "DH-CONV-ZOA",
            "DH-LEGACY-CONV",
        }
        assert "DH-CONV-IG-SECRET" not in {o["ma_don"] for o in ds_cm08_ag}
        assert client.get(f"/api/don-hang-thuong-mai/{d['oid_direct']}").status_code == 200
        assert client.get(f"/api/don-hang-thuong-mai/{d['oid_zoa']}").status_code == 200
        assert client.get(f"/api/orders/{d['oid_direct']}").status_code == 200
        assert d["oid_direct"] in {UUID(o["id"]) for o in client.get("/api/orders/bang").json()["items"]}
        # `first_order_id` trỏ tới đơn trực tiếp dùng chung hiển thị đồng bộ khi có `don.doc`
        erp_ag = client.get(f"/api/contacts/{d['c_a']}/erp-links").json()["items"]
        assert erp_ag[0]["first_order_id"] == str(d["oid_direct"])
        assert ct_ag["erp_links"][0]["first_order_id"] == str(d["oid_direct"])

        # Thiếu `don.doc` -> bị từ chối 403 trên cả module Đơn hàng lẫn `/contacts/{id}/orders`, và `GET /contacts/{id}` trả `orders=[]`
        state["user"] = nguoi_thu("khach.doc", id=ctx["agent_a1"], ten="agent_a1")
        assert client.get("/api/don-hang-thuong-mai").status_code == 403
        assert client.get(f"/api/don-hang-thuong-mai/{d['oid_direct']}").status_code == 403
        assert client.get(f"/api/contacts/{d['c_a']}/orders").status_code == 403
        assert client.get(f"/api/contacts/{d['c_a']}").json()["orders"] == []

        # Xác minh trọn vẹn 4 kịch bản F-02 đơn hàng trực tiếp dùng chung (`conversation_id IS NULL`):
        # 1) Nhân viên Kênh A (`agent_a1` có `don.tao` + `don.doc`, KHÔNG có `xem_tat_ca`) tạo đơn trực tiếp cho khách riêng Kênh A (`c_only_a`) -> tạo xong xem lại được ngay!
        # 2) Nhân viên Kênh B (`agent_b1` thuộc ca khác, KHÔNG thuộc Kênh A, KHÔNG có `xem_tat_ca`, có `don.doc` + `don.sua` + `don.huy`) xem và tiếp tục xử lý được đơn trực tiếp đó!
        # 3) Nhân viên thiếu quyền nghiệp vụ tương ứng (`don.tao`, `don.duyet`, `don.sua`, `don.huy`, `van_chuyen.ban_giao`) bị từ chối 403!
        # 4) Không mở rộng trái phép quyền xem đơn hội thoại Kênh A (`DH-CONV-ZOA`), hồ sơ Customer 360 (`c_only_a`) hay PII C360 cho `agent_b1`!
        async def _seed_khach_rieng_kenh_a_va_quote(pool: asyncpg.Pool) -> tuple[UUID, str]:
            qt = "qt_gate_f02_direct_01"
            items_j = [
                {
                    "item_code": "SP-GATE-01",
                    "item_name": "Kem Chống Nắng Gate",
                    "warehouse": "Kho Tổng - BL",
                    "qty": 1,
                    "uom": "Chai",
                    "price_list_rate_vnd": 350000,
                    "net_line_total_vnd": 350000,
                }
            ]
            async with pool.acquire() as conn:
                c_only_a = await conn.fetchval(
                    "INSERT INTO contacts (display_name, phone, email, profile) "
                    "VALUES ('Khách Riêng Kênh A', '0909888777', 'rieng.kenha@gmail.com', "
                    "'{\"address\":\"99 Biệt Thự Riêng Kênh A\"}'::jsonb) RETURNING id"
                )
                await conn.execute(
                    "INSERT INTO contact_points (contact_id, channel_account_id, external_user_id) "
                    "VALUES ($1, $2, 'zalo-only-a-01')",
                    c_only_a,
                    ctx["tk_a"],
                )
                await conn.execute(
                    """
                    INSERT INTO quote_snapshots (
                        quote_token, conversation_id, contact_id, account_id, channel,
                        price_list, company, warehouse, cart_fingerprint,
                        items_json, goods_subtotal_vnd, promo_discount_vnd, goods_net_total_vnd,
                        shipping_fee_vnd, shipping_discount_vnd, shipping_fee_final_vnd,
                        prepaid_vnd, payable_total_vnd, cod_amount_vnd,
                        quote_hash, quote_payload_json, ttl_seconds, expires_at, status, created_by
                    ) VALUES (
                        $1, NULL, $2, NULL, 'noi_bo',
                        'Standard Selling', 'BLANICA', 'Kho Tổng - BL', 'fp_gate_f02',
                        $3::jsonb, 350000, 0, 350000,
                        0, 0, 0,
                        0, 350000, 350000,
                        'a1b2c3d4e5f6a1b2c3d4e5f6a1b2c3d4e5f6a1b2c3d4e5f6a1b2c3d4e5f6a1b2', $4::jsonb, 900, now() + interval '15 minutes', 'quoted', 'staff:agent_a1'
                    )
                    """,
                    qt,
                    c_only_a,
                    json.dumps(items_j),
                    json.dumps({"items": items_j, "payable_total_vnd": 350000}),
                )
            return c_only_a, qt

        c_only_a, qt_direct = _chay_sql(state["pool"], _seed_khach_rieng_kenh_a_va_quote)

        # (a) Thiếu `don.tao` -> bị từ chối 403 khi cố xác nhận báo giá mới hoặc tạo đơn trực tiếp
        state["user"] = nguoi_thu("khach.doc", "don.doc", id=ctx["agent_a1"], ten="agent_chi_doc")
        assert (
            client.post(
                f"/api/don-hang-thuong-mai/bao-gia/{qt_direct}/xac-nhan",
                json={"manual_confirmation_note": "Cố xác nhận không có don.tao"},
            ).status_code
            == 403
        )
        assert (
            client.post(
                "/api/don-hang-thuong-mai/yeu-cau-cho-duyet",
                json={
                    "quote_token": qt_direct,
                    "khach_ten": "Người Nhận Hộ",
                    "khach_sdt": "0904111222",
                    "khach_dia_chi": "12 Lê Lợi, Phường Bến Nghé, Quận 1, TP. Hồ Chí Minh",
                },
            ).status_code
            == 403
        )

        # (b) `agent_a1` có `don.tao` + `don.doc` (KHÔNG có `xem_tat_ca`) tạo đơn trực tiếp và XEM LẠI ĐƯỢC NGAY trên mọi bề mặt!
        state["user"] = nguoi_thu("khach.doc", "don.doc", "don.tao", id=ctx["agent_a1"], ten="agent_a1")
        assert (
            client.post(
                f"/api/don-hang-thuong-mai/bao-gia/{qt_direct}/xac-nhan",
                json={"manual_confirmation_note": "Khách gọi điện chốt đơn trực tiếp"},
            ).status_code
            == 200
        )
        r_create = client.post(
            "/api/don-hang-thuong-mai/yeu-cau-cho-duyet",
            json={
                "quote_token": qt_direct,
                "khach_ten": "Người Nhận Hộ",
                "khach_sdt": "0904111222",
                "khach_dia_chi": "12 Lê Lợi, Phường Bến Nghé, Quận 1, TP. Hồ Chí Minh",
            },
        )
        assert r_create.status_code == 200
        oid_just_created = r_create.json()["order_id"]

        r_ct_creator = client.get(f"/api/don-hang-thuong-mai/{oid_just_created}")
        assert r_ct_creator.status_code == 200
        # `agent_a1` là `agent` (không có quyền xem PII gốc của C360) -> PII C360 trong chi tiết đơn vẫn được che đúng chuẩn!
        c360_creator = r_ct_creator.json()["customer_360"]
        assert c360_creator["phone"] == "*******777"
        assert c360_creator["email"] == "r***@gmail.com"
        assert c360_creator["default_address"] is None
        assert oid_just_created in {o["id"] for o in client.get("/api/don-hang-thuong-mai").json()["items"]}
        assert oid_just_created in {
            o["id"] for o in client.get(f"/api/contacts/{c_only_a}/orders").json()["items"]
        }

        # (c) Chính `agent_a1` chỉ có `don.tao` + `don.doc` (thiếu `don.duyet`, `don.sua`, `don.huy`, `van_chuyen.ban_giao`) bị chặn 403 khi cố duyệt/sửa/thanh toán/xuất kho/hủy!
        assert client.post(f"/api/don-hang-thuong-mai/{oid_just_created}/duyet").status_code == 403
        assert (
            client.post(
                f"/api/don-hang-thuong-mai/{d['oid_direct']}/sua-giao-hang",
                json={
                    "expected_revision": 1,
                    "amend_reason": "Sửa không quyền",
                    "receiver_info": {"receiver_name": "Tên Mới"},
                },
            ).status_code
            == 403
        )
        assert (
            client.post(
                f"/api/don-hang-thuong-mai/{d['oid_direct']}/thanh-toan",
                json={"idempotency_key": "pay-no-perm", "amount_vnd": 100000, "payment_method": "bank_transfer"},
            ).status_code
            == 403
        )
        assert (
            client.post(
                f"/api/don-hang-thuong-mai/{oid_just_created}/huy",
                json={"cancel_reason": "Hủy không quyền"},
            ).status_code
            == 403
        )
        assert (
            client.post(
                f"/api/don-hang-thuong-mai/{d['oid_direct']}/xuat-kho-ban-giao",
                json={"expected_revision": 1},
            ).status_code
            == 403
        )

        # (d) Nhân viên KHÁC trong ca (`agent_b1` thuộc Kênh B, KHÔNG thuộc Kênh A, KHÔNG có `xem_tat_ca`,
        #     có `don.doc` + `don.sua` + `don.huy` + `khach.doc`) XEM VÀ TIẾP TỤC XỬ LÝ ĐƯỢC đơn trực tiếp dùng chung,
        #     NHƯNG TUYỆT ĐỐI KHÔNG ĐƯỢC mở rộng trái phép sang đơn hội thoại Kênh A, hồ sơ C360 Kênh A hay PII C360!
        state["user"] = nguoi_thu(
            "khach.doc", "don.doc", "don.sua", "don.huy", id=ctx["agent_b1"], ten="agent_b1"
        )
        ds_b1 = client.get("/api/don-hang-thuong-mai").json()["items"]
        ids_b1 = {o["id"] for o in ds_b1}
        assert oid_just_created in ids_b1 and str(d["oid_direct"]) in ids_b1
        # Đơn hội thoại Kênh A (`oid_zoa`) vẫn bị ẩn & chặn 404 với `agent_b1`!
        assert str(d["oid_zoa"]) not in ids_b1
        assert client.get(f"/api/don-hang-thuong-mai/{d['oid_zoa']}").status_code == 404

        # `agent_b1` xem được chi tiết đơn trực tiếp & trạng thái báo giá, nhưng khối `customer_360` KHÔNG lộ SĐT/email/địa chỉ C360 của `c_only_a`!
        assert client.get(f"/api/don-hang-thuong-mai/bao-gia/{qt_direct}").status_code == 200
        ct_b1 = client.get(f"/api/don-hang-thuong-mai/{oid_just_created}")
        assert ct_b1.status_code == 200
        ct_b1_body = ct_b1.json()
        assert ct_b1_body["customer_360"]["phone"] is None
        assert ct_b1_body["customer_360"]["email"] is None
        assert ct_b1_body["customer_360"]["default_address"] is None
        for c360_secret in ("0909888777", "888777", "rieng.kenha@gmail.com", "99 Biệt Thự Riêng Kênh A"):
            assert c360_secret not in json.dumps(ct_b1_body, ensure_ascii=False)
            assert c360_secret not in json.dumps(ds_b1, ensure_ascii=False)

        # Quyền xem đơn trực tiếp KHÔNG cấp quyền mở hồ sơ Customer 360 ngoài kênh Kênh A -> toàn bộ trả 404!
        for sub in ("", "/orders", "/addresses", "/notes", "/erp-links", "/lich-su"):
            assert client.get(f"/api/contacts/{c_only_a}{sub}").status_code == 404, sub

        # `agent_b1` tiếp tục xử lý thành công các đơn trực tiếp bằng quyền `don.sua` & `don.huy`:
        r_pay_b1 = client.post(
            f"/api/don-hang-thuong-mai/{d['oid_direct']}/thanh-toan",
            json={
                "idempotency_key": "pay-direct-by-agent-b1",
                "amount_vnd": 125000,
                "payment_method": "bank_transfer",
                "note": "Ca sau xác nhận chuyển khoản đơn trực tiếp",
            },
        )
        assert r_pay_b1.status_code == 200 and r_pay_b1.json()["ok"] is True
        r_huy_b1 = client.post(
            f"/api/don-hang-thuong-mai/{oid_just_created}/huy",
            json={"cancel_reason": "Ca sau gọi xác nhận khách đổi sang đơn khác"},
        )
        assert r_huy_b1.status_code == 200 and r_huy_b1.json()["ok"] is True

        # `agent_b1` có `don.tao` + `don.sua` vẫn bị chặn 404 nếu cố tạo báo giá ĐƠN MỚI gắn vào `c_only_a` ngoài phạm vi Customer 360,
        # nhưng tạo được báo giá SỬA ĐƠN (`target_order_id = oid_direct_only_a`) trên đơn trực tiếp dùng chung đã tồn tại của `c_only_a`!
        async def _seed_confirmed_direct_only_a(pool: asyncpg.Pool) -> UUID:
            async with pool.acquire() as conn:
                return await conn.fetchval(
                    "INSERT INTO orders (ma_don, contact_id, conversation_id, channel, erp_ma_don, erp_order_revision, "
                    "khach_ten, khach_sdt, khach_dia_chi, tong_tien, payable_total_vnd, trang_thai, che_do_giao_dich, trang_thai_thuong_mai) "
                    "VALUES ('DH-DIRECT-ONLY-A', $1, NULL, 'noi_bo', 'SAL-ORD-ONLY-A', 1, "
                    "'Người Nhận A', '0904111222', 'Q1, HCM', 350000, 350000, 'da_chot', 'b1_lean', 'da_xac_nhan') RETURNING id",
                    c_only_a,
                )

        oid_direct_only_a = _chay_sql(state["pool"], _seed_confirmed_direct_only_a)
        state["user"] = nguoi_thu("don.doc", "don.tao", "don.sua", id=ctx["agent_b1"], ten="agent_b1")
        assert (
            client.post(
                "/api/don-hang-thuong-mai/bao-gia",
                json={"contact_id": str(c_only_a), "items": [{"item_code": "SP-GATE-01", "qty": 1}]},
            ).status_code
            == 404
        )

        class _StubQuoteAdapter:
            _ma_kho = "Kho Tổng - BL"
            _pricelist = "Standard Selling"
            _company = "BLANICA"

            async def quote_order(self, _req: dict[str, Any]) -> dict[str, Any]:
                return {
                    "quote_hash": "b" * 64,
                    "quote": {
                        "quote_hash": "b" * 64,
                        "price_list": "Standard Selling",
                        "warehouse": "Kho Tổng - BL",
                        "items": [
                            {
                                "item_code": "SP-GATE-01",
                                "item_name": "Kem Chống Nắng Gate",
                                "warehouse": "Kho Tổng - BL",
                                "qty": 2,
                                "price_list_rate_vnd": 350000,
                                "net_line_total_vnd": 700000,
                            }
                        ],
                        "subtotal_vnd": 700000,
                        "goods_net_total_vnd": 700000,
                        "grand_total_vnd": 700000,
                        "cod_amount_vnd": 700000,
                    },
                }

            confirm_sales_order_atomic = quote_order

        from agent.commerce.don_hang_nghiep_vu import bao_gia_don_hang_dashboard

        kq_amend_quote = _chay_sql(
            state["pool"],
            lambda _p: bao_gia_don_hang_dashboard(
                items=[{"item_code": "SP-GATE-01", "qty": 2}],
                target_order_id=oid_direct_only_a,
                nguoi_thuc_hien=state["user"],
                adapter=_StubQuoteAdapter(),
            ),
        )
        assert kq_amend_quote["ok"] is True


# ============================================================================
# NHÓM 14: Regression KH-04, KH-10, KH-11, KH-14, KH-19 & Bảo vệ Single SoR WP-B-01
# ============================================================================


def test_14_hoi_quy_kh04_kh10_kh11_kh14_kh19_va_single_sor_b01(
    csdl_kiem_thu: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    app, state = _tao_ung_dung_kiem_thu(csdl_kiem_thu)
    with TestClient(app) as client:
        ctx = _chay_sql(state["pool"], _dung_boi_canh_co_ban)
        id_svc = IdentityService(PostgresIdentityRepository(lambda: state["pool"]))

        # KH-04 & KH-11: Tạo khách từ tương tác & liên kết điểm kênh
        pt1 = _chay_sql(
            state["pool"],
            lambda _p: id_svc.resolve_contact_point(
                account_id=ctx["tk_a"],
                external_user_id="reg-u-1",
                display_name="Khách Hồi Quy",
            ),
        )
        cid = pt1.contact_id

        async def _them_diem_va_hoi_thoai(pool: asyncpg.Pool) -> None:
            async with pool.acquire() as conn:
                pt2 = await conn.fetchval(
                    "INSERT INTO contact_points (contact_id, channel_account_id, external_user_id, handle) "
                    "VALUES ($1, $2, 'reg-fb-1', 'Khách Hồi Quy FB') RETURNING id",
                    cid,
                    ctx["tk_a_fb"],
                )
                pt_ig = await conn.fetchval(
                    "INSERT INTO contact_points (contact_id, channel_account_id, external_user_id, handle) "
                    "VALUES ($1, $2, 'reg-ig-1', 'Khách Hồi Quy IG') RETURNING id",
                    cid,
                    ctx["tk_b"],
                )
                await conn.execute(
                    "INSERT INTO conversations (account_id, contact_id, contact_point_id, external_id, channel, customer_ref) VALUES "
                    "($1, $2, $3, 'cv-reg-zoa', 'zalo_oa', 'reg-u-1'), "
                    "($4, $2, $5, 'cv-reg-fb', 'facebook', 'reg-fb-1'), "
                    "($6, $2, $7, 'cv-reg-ig', 'instagram', 'reg-ig-1')",
                    ctx["tk_a"],
                    cid,
                    pt1.contact_point_id,
                    ctx["tk_a_fb"],
                    pt2,
                    ctx["tk_b"],
                    pt_ig,
                )

        _chay_sql(state["pool"], _them_diem_va_hoi_thoai)

        state["user"] = nguoi_thu(
            "khach.doc",
            "khach.sua",
            "khach.giao",
            "cau_hinh.sua",
            id=ctx["manager_a"],
            ten="manager_a",
        )

        # KH-10: Phân công & thu hồi phụ trách
        assert client.put(
            f"/api/contacts/{cid}/chu-so-huu",
            json={"owner_user_id": str(ctx["agent_a1"]), "ly_do": "Giao ca chiều"},
        ).status_code == 200
        assert client.get(f"/api/contacts/{cid}").json()["owner_user_id"] == str(ctx["agent_a1"])

        # KH-14: Tạo nhãn & gắn/gỡ nhãn khách hàng
        r_tag = client.post("/api/nhan", json={"loai": "khach", "ten": "Thân thiết Phase1", "mau": "#0f766e"})
        assert r_tag.status_code == 201
        tid = r_tag.json()["id"]
        assert client.post(f"/api/contacts/{cid}/nhan", json={"nhan_id": tid}).status_code == 201
        assert any(n["id"] == tid for n in client.get(f"/api/contacts/{cid}").json()["nhan"])

        # KH-19: Lịch sử hội thoại đa kênh chỉ hiện 2 kênh đội A được phép xem (Zalo OA + Facebook), ẩn Instagram Kênh B!
        ct = client.get(f"/api/contacts/{cid}").json()
        assert len(ct["contact_points"]) == 2
        assert {cv["channel"] for cv in ct["conversations"]} == {"zalo_oa", "facebook"}

        assert client.delete(f"/api/contacts/{cid}/nhan/{tid}").status_code == 204
        assert client.delete(f"/api/contacts/{cid}/chu-so-huu", params={"ly_do": "Kết thúc ca"}).status_code == 200

        # Hồi quy WP-B-01: Chốt chặn Single SoR ERPNext trên kho PostgreSQL hoàn toàn nguyên vẹn
        monkeypatch.setattr(settings, "erp_loai", "erpnext")
        assert kho.la_che_do_single_sor_erpnext() is True
        with pytest.raises(kho.LoiViPhamSingleSoRKhoLegacy) as exc_sor:
            _chay_sql(state["pool"], lambda _p: kho.giu_hang("ORD-B01-REG", [{"ma": "SKU-1", "so_luong": 1}]))
        assert exc_sor.value.ma == 409


# ============================================================================
# NHÓM 15 (HARDENING F-01): Hợp đồng Merge/Unmerge đa tầng A->B->C, LIFO & Chống mất chỉnh sửa sau gộp
# ============================================================================


def test_15_hardening_f01_hop_dong_merge_unmerge_da_tang_lifo_va_bao_toan_sua_sau_gop(
    csdl_kiem_thu: str,
) -> None:
    async def _chay() -> None:
        async with _pool_da_migrate(csdl_kiem_thu) as pool:
            ctx = await _dung_boi_canh_co_ban(pool)
            id_svc = IdentityService(PostgresIdentityRepository(lambda: pool))

            ra = await id_svc.resolve_contact_point(
                account_id=ctx["tk_a"], external_user_id="mh-a", display_name="Khách A"
            )
            rb = await id_svc.resolve_contact_point(
                account_id=ctx["tk_a"], external_user_id="mh-b", display_name="Khách B"
            )
            rc = await id_svc.resolve_contact_point(
                account_id=ctx["tk_a"], external_user_id="mh-c", display_name="Khách C"
            )
            ca, cb, cc = ra.contact_id, rb.contact_id, rc.contact_id

            async with pool.acquire() as conn:
                await conn.execute(
                    "INSERT INTO truong_khach (ma, nhan, kieu, la_du_lieu_ca_nhan, da_phan_loai_pii) VALUES "
                    "('loai_da', 'Loại da', 'chu', FALSE, TRUE), ('ngay_sinh', 'Ngày sinh', 'chu', TRUE, TRUE)"
                )
                # Gắn dữ liệu gốc trên A, B, C trước khi gộp
                lk_a = await lien_ket_erp_khach.ghi_nhan_lien_ket_erp_khach(
                    conn, contact_id=ca, erp_customer_id="CUST-MH-A", link_source="jit_order_confirm", origin_contact_id=ca
                )
                lk_b = await lien_ket_erp_khach.ghi_nhan_lien_ket_erp_khach(
                    conn, contact_id=cb, erp_customer_id="CUST-MH-B", link_source="jit_order_confirm", origin_contact_id=cb
                )
                lk_c = await lien_ket_erp_khach.ghi_nhan_lien_ket_erp_khach(
                    conn, contact_id=cc, erp_customer_id="CUST-MH-C", link_source="jit_order_confirm", origin_contact_id=cc
                )
                assert lk_a and lk_b and lk_c
                addr_a = await khach_hang_360.them_dia_chi_khach(
                    conn,
                    contact_id=ca,
                    label="Nhà riêng",
                    receiver_name="A",
                    receiver_phone="0901000001",
                    province_name="TP. Hồ Chí Minh",
                    ward_name="Phường 1",
                    district_name="Quận 1",
                    street_address="1 Đường A",
                    is_default=True,
                    actor_id=ctx["manager_a"],
                    actor_username="manager_a",
                    can_view_pii=True,
                )
                addr_b = await khach_hang_360.them_dia_chi_khach(
                    conn,
                    contact_id=cb,
                    label="Cơ quan",
                    receiver_name="B",
                    receiver_phone="0901000002",
                    province_name="TP. Hồ Chí Minh",
                    ward_name="Phường 2",
                    district_name="Quận 3",
                    street_address="2 Đường B",
                    is_default=True,
                    actor_id=ctx["manager_a"],
                    actor_username="manager_a",
                    can_view_pii=True,
                )

            # --- BƯỚC M1: Gộp A -> B ---
            m1 = await id_svc.merge_contacts(
                source_id=ca,
                target_id=cb,
                actor_id=ctx["manager_a"],
                reason="Gộp bước 1 A vào B",
                expected_source_version=1,
                expected_target_version=1,
            )
            async with pool.acquire() as conn:
                src_erp_m1 = await conn.fetch("SELECT * FROM contact_erp_links WHERE contact_id = $1 AND status = 'active'", ca)
                dst_erp_m1 = await conn.fetch("SELECT * FROM contact_erp_links WHERE contact_id = $1 AND status = 'active'", cb)
                snap_erp_m1 = lien_ket_erp_khach.chuan_bi_snapshot_gop_lien_ket_erp(
                    merge_id=m1.merge_id,
                    source_contact_id=ca,
                    target_contact_id=cb,
                    source_active_links=src_erp_m1,
                    target_active_links=dst_erp_m1,
                )
                src_addr_m1 = await conn.fetch("SELECT * FROM contact_addresses WHERE contact_id = $1", ca)
                dst_addr_m1 = await conn.fetch("SELECT * FROM contact_addresses WHERE contact_id = $1", cb)
                snap_addr_m1 = khach_hang_360.chuan_bi_snapshot_gop_dia_chi(
                    merge_id=m1.merge_id,
                    source_contact_id=ca,
                    target_contact_id=cb,
                    source_addresses=src_addr_m1,
                    target_addresses=dst_addr_m1,
                )
                # Mô phỏng thực thi gộp dữ liệu bước M1: chuyển liên kết ERP & địa chỉ từ A sang B với `source_merge_id = m1.merge_id`
                await conn.execute(
                    "UPDATE contact_erp_links SET contact_id = $1, is_primary = FALSE, "
                    "link_source = 'contact_merge', source_merge_id = $2, updated_at = now() "
                    "WHERE contact_id = $3 AND status = 'active'",
                    cb,
                    m1.merge_id,
                    ca,
                )
                await conn.execute(
                    "UPDATE contact_addresses SET contact_id = $1, is_default = FALSE, "
                    "metadata = jsonb_build_object('origin_contact_id', $3::uuid::text, 'source_merge_id', $2::uuid::text), "
                    "version = version + 1, updated_at = now() "
                    "WHERE contact_id = $3",
                    cb,
                    m1.merge_id,
                    ca,
                )
                # Ghi trường tùy chỉnh lên B trước bước M2 (`ngay_sinh = '1998-05-10'`, `loai_da = 'dầu'`), còn C chưa có
                await conn.execute(
                    "UPDATE contacts SET profile = profile || '{\"ngay_sinh\":\"1998-05-10\",\"loai_da\":\"dầu\"}'::jsonb, "
                    "profile_field_versions = '{\"ngay_sinh\": 2, \"loai_da\": 2}'::jsonb WHERE id = $1",
                    cb,
                )
                ver_b = await conn.fetchval("SELECT version FROM contacts WHERE id = $1", cb)
                ver_c = await conn.fetchval("SELECT version FROM contacts WHERE id = $1", cc)

            # --- BƯỚC M2: Gộp B -> C (mang theo cả tài sản có `origin_contact_id = A` đang nằm trên B!) ---
            m2 = await id_svc.merge_contacts(
                source_id=cb,
                target_id=cc,
                actor_id=ctx["manager_a"],
                reason="Gộp bước 2 B vào C",
                expected_source_version=int(ver_b),
                expected_target_version=int(ver_c),
            )

            # F-01 LIFO: Chặn hoàn tác M1 khi B vẫn đang ở trạng thái `merged` vào C!
            with pytest.raises(ContactConflict):
                await id_svc.unmerge_contact(
                    merge_id=m1.merge_id, actor_id=ctx["manager_a"], reason="Thử phá thứ tự LIFO"
                )

            async with pool.acquire() as conn:
                src_erp_m2 = await conn.fetch("SELECT * FROM contact_erp_links WHERE contact_id = $1 AND status = 'active'", cb)
                dst_erp_m2 = await conn.fetch("SELECT * FROM contact_erp_links WHERE contact_id = $1 AND status = 'active'", cc)
                snap_erp_m2 = lien_ket_erp_khach.chuan_bi_snapshot_gop_lien_ket_erp(
                    merge_id=m2.merge_id,
                    source_contact_id=cb,
                    target_contact_id=cc,
                    source_active_links=src_erp_m2,
                    target_active_links=dst_erp_m2,
                )
                src_addr_m2 = await conn.fetch("SELECT * FROM contact_addresses WHERE contact_id = $1", cb)
                dst_addr_m2 = await conn.fetch("SELECT * FROM contact_addresses WHERE contact_id = $1", cc)
                snap_addr_m2 = khach_hang_360.chuan_bi_snapshot_gop_dia_chi(
                    merge_id=m2.merge_id,
                    source_contact_id=cb,
                    target_contact_id=cc,
                    source_addresses=src_addr_m2,
                    target_addresses=dst_addr_m2,
                )
                row_b = await conn.fetchrow("SELECT profile, profile_field_versions FROM contacts WHERE id = $1", cb)
                row_c = await conn.fetchrow("SELECT version, profile, profile_field_versions FROM contacts WHERE id = $1", cc)
                ver_c_sau_gop = int(row_c["version"])
                prep_cf_m2 = truong_khach.chuan_bi_gop_profile_truong_khach(
                    row_b["profile"],
                    row_c["profile"],
                    [{"ma": "loai_da"}, {"ma": "ngay_sinh"}],
                    merge_id=str(m2.merge_id),
                    target_field_versions=row_c["profile_field_versions"],
                    target_version_after_merge=ver_c_sau_gop,
                    source_contact_id=str(cb),
                    target_contact_id=str(cc),
                )
                # Thực thi chuyển sang C ở bước M2
                await conn.execute(
                    "UPDATE contacts SET profile = $2, profile_field_versions = $3 WHERE id = $1",
                    cc,
                    prep_cf_m2["merged_target_profile"],
                    prep_cf_m2["merged_target_field_versions"],
                )
                await conn.execute(
                    "UPDATE contact_erp_links SET contact_id = $1, is_primary = FALSE, "
                    "link_source = 'contact_merge', source_merge_id = $2, updated_at = now() "
                    "WHERE contact_id = $3 AND status = 'active'",
                    cc,
                    m2.merge_id,
                    cb,
                )
                await conn.execute(
                    "UPDATE contact_addresses SET contact_id = $1, is_default = FALSE, "
                    "metadata = COALESCE(metadata, '{}'::jsonb) || jsonb_build_object('source_merge_id', $2::uuid::text), "
                    "version = version + 1, updated_at = now() "
                    "WHERE contact_id = $3",
                    cc,
                    m2.merge_id,
                    cb,
                )

                # PHÁT SINH SAU MERGE M2 TRÊN C:
                # 1) Nhân viên sửa `ngay_sinh` theo chuỗi A-B-A: '1998-05-10' -> '2000-01-01' (v+1) -> '1998-05-10' (v+2)!
                #    Nếu chỉ so sánh giá trị hiện tại thì sẽ tưởng chưa từng sửa và xóa mất trên C!
                await conn.execute(
                    "UPDATE contacts SET version = version + 2, "
                    "profile_field_versions = jsonb_set(profile_field_versions, '{ngay_sinh}', to_jsonb((version + 2)::int)) "
                    "WHERE id = $1",
                    cc,
                )
                # 2) Nhân viên chỉnh sửa địa chỉ `addr_b` ngay trên C (làm tăng `addr_b.version` vượt `version_after_merge`)
                await khach_hang_360.cap_nhat_dia_chi_khach(
                    conn,
                    contact_id=cc,
                    address_id=UUID(addr_b["id"]),
                    updates={"street_address": "2B Đường B Đã Sửa Sau Merge"},
                    expected_version=None,
                    actor_id=ctx["manager_a"],
                    actor_username="manager_a",
                    can_view_pii=True,
                )
                # 3) C phát sinh thêm 1 địa chỉ mới và 1 liên kết ERP mới sau merge (`source_merge_id IS NULL`)
                addr_c_new = await khach_hang_360.them_dia_chi_khach(
                    conn,
                    contact_id=cc,
                    label="Nhà riêng",
                    receiver_name="C Mới",
                    receiver_phone="0901000099",
                    province_name="Hà Nội",
                    ward_name="Phường Tràng Tiền",
                    district_name="Quận Hoàn Kiếm",
                    street_address="99 Tràng Tiền",
                    is_default=False,
                    actor_id=ctx["manager_a"],
                    actor_username="manager_a",
                    can_view_pii=True,
                )
                await lien_ket_erp_khach.ghi_nhan_lien_ket_erp_khach(
                    conn,
                    contact_id=cc,
                    erp_customer_id="CUST-MH-C-POST",
                    link_source="jit_order_confirm",
                    origin_contact_id=cc,
                )

                # --- KIỂM CHỨNG KẾ HOẠCH HOÀN TÁC M2 (B <- C, LIFO) ---
                cur_erp_c = await conn.fetch("SELECT * FROM contact_erp_links WHERE contact_id = $1 AND status = 'active'", cc)
                plan_erp_m2 = lien_ket_erp_khach.chuan_bi_hoan_tac_lien_ket_erp(
                    merge_step_snapshot=snap_erp_m2,
                    source_status="merged",
                    target_status="active",
                    current_target_links=cur_erp_c,
                )
                # Cả `CUST-MH-A` (dù `origin_contact_id == ca`!) và `CUST-MH-B` đều phải khôi phục về `cb` (KHÔNG nhảy cóc về `ca`!),
                # đồng thời `CUST-MH-A` giữ nguyên `restore_source_merge_id == m1.merge_id` và `CUST-MH-B` khôi phục `restore_is_primary == True`!
                by_erp_restore = {x["erp_customer_id"]: x for x in plan_erp_m2["restore_to_source"]}
                assert set(by_erp_restore) == {"CUST-MH-A", "CUST-MH-B"}
                assert by_erp_restore["CUST-MH-A"]["restore_to_contact_id"] == str(cb)
                assert by_erp_restore["CUST-MH-A"]["origin_contact_id"] == str(ca)
                assert by_erp_restore["CUST-MH-A"]["restore_source_merge_id"] == str(m1.merge_id)
                assert by_erp_restore["CUST-MH-A"]["restore_is_primary"] is False
                assert by_erp_restore["CUST-MH-B"]["restore_to_contact_id"] == str(cb)
                assert by_erp_restore["CUST-MH-B"]["restore_source_merge_id"] is None
                assert by_erp_restore["CUST-MH-B"]["restore_is_primary"] is True
                assert {x["erp_customer_id"] for x in plan_erp_m2["kept_on_target"]} >= {"CUST-MH-C", "CUST-MH-C-POST"}

                cur_addr_c = await conn.fetch("SELECT * FROM contact_addresses WHERE contact_id = $1", cc)
                plan_addr_m2 = khach_hang_360.chuan_bi_hoan_tac_dia_chi(
                    merge_step_snapshot=snap_addr_m2,
                    source_status="merged",
                    target_status="active",
                    current_target_addresses=cur_addr_c,
                )
                # `addr_a` chưa bị sửa trên C -> trả về `cb` (KHÔNG nhảy về `ca`!) kèm `restore_source_merge_id == m1.merge_id`
                assert [x["address_id"] for x in plan_addr_m2["restore_to_source"]] == [addr_a["id"]]
                assert plan_addr_m2["restore_to_source"][0]["restore_to_contact_id"] == str(cb)
                assert plan_addr_m2["restore_to_source"][0]["origin_contact_id"] == str(ca)
                assert plan_addr_m2["restore_to_source"][0]["restore_source_merge_id"] == str(m1.merge_id)
                # `addr_b` đã bị nhân viên sửa sau merge trên C -> giữ lại ở `manual_review_required`, không tự động bốc đi mất sửa đổi!
                assert addr_b["id"] in {x["address_id"] for x in plan_addr_m2["manual_review_required"]}
                # `addr_c_new` phát sinh mới sau merge trên C -> bảo toàn trên C!
                assert addr_c_new["id"] in {str(x["id"]) for x in plan_addr_m2["kept_on_target"]}

                row_c_now = await conn.fetchrow(
                    "SELECT profile, profile_field_versions FROM contacts WHERE id = $1", cc
                )
                plan_cf_m2 = truong_khach.chuan_bi_hoan_tac_profile_truong_khach(
                    row_c_now["profile"],
                    prep_cf_m2["snapshot"],
                    current_target_field_versions=row_c_now["profile_field_versions"],
                    source_status="merged",
                    target_status="active",
                )
                # `ngay_sinh` quay lại '1998-05-10' (A-B-A) nhưng version đã tăng -> PHẢI bảo toàn trên C (`preserved_post_merge_edits`),
                # còn `loai_da` chưa từng bị sửa sau gộp -> gỡ khỏi C (`removed_from_target`) và trả lại cho B!
                assert plan_cf_m2["updated_target_profile"]["ngay_sinh"] == "1998-05-10"
                assert "ngay_sinh" in plan_cf_m2["preserved_post_merge_edits"]
                assert "loai_da" not in plan_cf_m2["updated_target_profile"]
                assert "loai_da" in plan_cf_m2["removed_from_target"]
                assert plan_cf_m2["restored_source_profile"] == {"loai_da": "dầu", "ngay_sinh": "1998-05-10"}
                # Trường hợp hồ sơ cũ thiếu `current_target_field_versions=None` -> đưa vào `manual_review_keys` chứ không tự xóa
                plan_cf_no_ver = truong_khach.chuan_bi_hoan_tac_profile_truong_khach(
                    row_c_now["profile"],
                    prep_cf_m2["snapshot"],
                    current_target_field_versions=None,
                )
                assert set(plan_cf_no_ver["manual_review_keys"]) == {"loai_da", "ngay_sinh"}

            # Hoàn tác M2 trước -> B sống lại `active` -> sau đó hoàn tác M1 mới thành công đúng chuẩn LIFO!
            res_u2 = await id_svc.unmerge_contact(
                merge_id=m2.merge_id, actor_id=ctx["manager_a"], reason="Hoàn tác bước 2 trước"
            )
            assert res_u2.status == "reverted"
            res_u1 = await id_svc.unmerge_contact(
                merge_id=m1.merge_id, actor_id=ctx["manager_a"], reason="Hoàn tác bước 1 sau khi B active"
            )
            assert res_u1.status == "reverted"
            assert snap_erp_m1["moved_links"][0]["from_contact_id"] == str(ca)
            assert snap_addr_m1["moved_addresses"][0]["from_contact_id"] == str(ca)

    asyncio.run(_chay())


# ============================================================================
# NHÓM 16 (HARDENING F-02, F-05, F-14): Quyền `/erp-links` & Đầy đủ 4 mức tầm nhìn `pham_vi`
# ============================================================================


def test_16_hardening_f02_f05_rbac_erp_links_va_4_muc_tam_nhin(csdl_kiem_thu: str) -> None:
    app, state = _tao_ung_dung_kiem_thu(csdl_kiem_thu)
    with TestClient(app) as client:
        ctx = _chay_sql(state["pool"], _dung_boi_canh_co_ban)

        async def _seed(pool: asyncpg.Pool) -> dict[str, UUID]:
            async with pool.acquire() as conn:
                cid = await conn.fetchval(
                    "INSERT INTO contacts (display_name, phone, email, owner_user_id, profile) "
                    "VALUES ('Khách Tầm Nhìn A1', '0905111222', 'tamnhin@example.com', $1, "
                    "'{\"loai_da\":\"khô\",\"erp_customer_id\":\"CUST-VIS-01\"}'::jsonb) RETURNING id",
                    ctx["agent_a1"],
                )
                pt = await conn.fetchval(
                    "INSERT INTO contact_points (contact_id, channel_account_id, external_user_id, handle) "
                    "VALUES ($1, $2, 'ext-vis-a1', 'Handle Nhạy Cảm Zalo') RETURNING id",
                    cid,
                    ctx["tk_a"],
                )
                cv = await conn.fetchval(
                    "INSERT INTO conversations (account_id, contact_id, contact_point_id, external_id, channel, customer_ref) "
                    "VALUES ($1, $2, $3, 'cv-vis-a1', 'zalo_oa', 'ext-vis-a1') RETURNING id",
                    ctx["tk_a"],
                    cid,
                    pt,
                )
                await conn.execute(
                    "INSERT INTO truong_khach (ma, nhan, kieu, la_du_lieu_ca_nhan, da_phan_loai_pii) "
                    "VALUES ('loai_da', 'Loại da', 'chu', FALSE, TRUE)"
                )
                await conn.execute(
                    "INSERT INTO contact_owner_history (contact_id, owner_user_id, actor_id, ly_do) "
                    "VALUES ($1, $2, $3, 'Bàn giao mật ca tối')",
                    cid,
                    ctx["agent_a1"],
                    ctx["manager_a"],
                )
                await conn.execute(
                    "INSERT INTO contact_notes (contact_id, body, visibility, created_by) "
                    "VALUES ($1, 'Ghi chú bàn giao nội bộ', 'team', $2)",
                    cid,
                    ctx["agent_a1"],
                )
                await khach_hang_360.them_dia_chi_khach(
                    conn,
                    contact_id=cid,
                    label="Nhà riêng",
                    receiver_name="Người Nhận A1",
                    receiver_phone="0905999888",
                    province_name="TP. Hồ Chí Minh",
                    ward_name="Phường Bến Nghé",
                    district_name="Quận 1",
                    street_address="10 Lê Duẩn",
                    is_default=True,
                    actor_id=ctx["manager_a"],
                    actor_username="manager_a",
                    can_view_pii=True,
                )
                await conn.execute(
                    "INSERT INTO contact_consents (contact_id, purpose, status, source, evidence) "
                    "VALUES ($1, 'marketing', 'granted', 'chat', '{\"ip\":\"1.2.3.4\"}'::jsonb)",
                    cid,
                )
                await conn.execute(
                    "INSERT INTO ho_so_khach (customer_ref, channel, ten, ghi_nho) "
                    "VALUES ('ext-vis-a1', 'zalo_oa', 'Khách Tầm Nhìn A1', "
                    "'[{\"noi_dung\":\"Hay mua serum B5\",\"nguon\":\"agent_ghi\"}]'::jsonb)"
                )
                oid = await conn.fetchval(
                    "INSERT INTO orders (ma_don, contact_id, conversation_id, channel, erp_customer_id, "
                    "khach_ten, khach_sdt, khach_dia_chi, tong_tien, payable_total_vnd, trang_thai, che_do_giao_dich) "
                    "VALUES ('DH-VIS-01', $1, $2, 'zalo_oa', 'CUST-VIS-01', 'Khách A1', '0905111222', 'HCM', 250000, 250000, 'da_chot', 'b1_lean') RETURNING id",
                    cid,
                    cv,
                )
                await lien_ket_erp_khach.ghi_nhan_lien_ket_erp_khach(
                    conn,
                    contact_id=cid,
                    erp_customer_id="CUST-VIS-01",
                    link_source="jit_order_confirm",
                    first_order_id=oid,
                    origin_contact_id=cid,
                )

                cid_b = await conn.fetchval(
                    "INSERT INTO contacts (display_name) VALUES ('Khách Ngoài Kênh B') RETURNING id"
                )
                await conn.execute(
                    "INSERT INTO contact_points (contact_id, channel_account_id, external_user_id) "
                    "VALUES ($1, $2, 'ext-vis-b1')",
                    cid_b,
                    ctx["tk_b"],
                )
                return {"cid": cid, "cid_b": cid_b}

        d = _chay_sql(state["pool"], _seed)
        cid, cid_b = d["cid"], d["cid_b"]

        async def _dat_muc(m: str) -> None:
            async with state["pool"].acquire() as conn:
                await conn.execute(
                    "INSERT INTO cau_hinh_agent (khoa, gia_tri) VALUES ($1, $2) "
                    "ON CONFLICT (khoa) DO UPDATE SET gia_tri = EXCLUDED.gia_tri",
                    pham_vi.KHOA_CAU_HINH,
                    m,
                )

        # 1. F-02 & F-14: Người CHỈ có `khach.doc` (không có `don.doc`, không có `khach.sua`):
        #    - Gọi `/erp-links` ngoài kênh vẫn nhận 404 (chống dò UUID F-14), trong kênh nhận 403!
        #    - Gọi `/bang`, `/api/contacts`, `GET /api/contacts/{cid}` đều KHÔNG LỘ mã ERP ở cả `erp_links`, `primary_erp_customer_id`, `erp_link_count` lẫn `profile.erp_customer_id`!
        state["user"] = nguoi_thu("khach.doc", id=ctx["manager_a"], ten="manager_chi_doc_khach")
        assert client.get(f"/api/contacts/{cid_b}/erp-links").status_code == 404
        assert client.get(f"/api/contacts/{cid_b}/orders").status_code == 404
        assert client.get(f"/api/contacts/{cid}/erp-links").status_code == 403
        assert client.get(f"/api/contacts/{cid}/orders").status_code == 403

        bang_no_erp = client.get("/api/contacts/bang").json()["items"][0]
        assert bang_no_erp["primary_erp_customer_id"] is None
        assert bang_no_erp["erp_link_count"] == 0
        assert "erp_customer_id" not in bang_no_erp.get("profile", {})
        ct_no_erp = client.get(f"/api/contacts/{cid}").json()
        assert ct_no_erp["erp_links"] == []
        assert ct_no_erp["primary_erp_customer_id"] is None
        assert "erp_customer_id" not in ct_no_erp["profile"]
        assert "CUST-VIS-01" not in json.dumps(ct_no_erp, ensure_ascii=False)

        # 2. Kiểm tra đủ 4 mức tầm nhìn với `manager_a` (có đủ `khach.doc`, `khach.sua`, `don.doc` và role `manager` trên kênh A,
        #    nhưng hồ sơ `cid` đang do `agent_a1` phụ trách!)
        state["user"] = nguoi_thu("khach.doc", "khach.sua", "don.doc", id=ctx["manager_a"], ten="manager_a")

        # (a) Mức `tat`: đọc & sửa đầy đủ
        _chay_sql(state["pool"], lambda _p: _dat_muc("tat"))
        ct_tat = client.get(f"/api/contacts/{cid}").json()
        assert ct_tat["primary_erp_customer_id"] == "CUST-VIS-01"
        assert len(ct_tat["addresses"]) == 1 and len(ct_tat["notes"]) == 1 and len(ct_tat["orders"]) == 1
        assert client.get(f"/api/contacts/{cid}/erp-links").status_code == 200

        # (b) Mức `chi_doc`: đọc đầy đủ nhưng MỌI thao tác sửa đều bị chặn 403
        _chay_sql(state["pool"], lambda _p: _dat_muc("chi_doc"))
        ct_cd = client.get(f"/api/contacts/{cid}").json()
        assert len(ct_cd["addresses"]) == 1 and len(ct_cd["orders"]) == 1
        assert client.patch(
            f"/api/contacts/{cid}",
            json={"display_name": "Đổi Tên", "expected_version": ct_cd["version"]},
        ).status_code == 403
        assert client.post(
            f"/api/contacts/{cid}/notes", json={"body": "Ghi chú", "visibility": "team"}
        ).status_code == 403
        assert client.put(
            f"/api/contacts/{cid}/truong", json={"gia_tri": {"loai_da": "khô"}}
        ).status_code == 403

        # (c) Mức `an_noi_dung`: thấy dòng khách nhưng che toàn bộ PII + ẩn sạch mọi dữ liệu con (kể cả consents, handle, conversations, addresses, erp_links, orders, lý do bàn giao)
        _chay_sql(state["pool"], lambda _p: _dat_muc("an_noi_dung"))
        row_an_nd = client.get("/api/contacts/bang").json()["items"][0]
        assert row_an_nd["an_noi_dung"] is True and row_an_nd["pii_masked"] is True
        assert row_an_nd["primary_erp_customer_id"] is None and row_an_nd["erp_link_count"] == 0
        ct_an_nd = client.get(f"/api/contacts/{cid}").json()
        assert ct_an_nd["an_noi_dung"] is True and ct_an_nd["pii_masked"] is True
        assert ct_an_nd["profile"] == {}
        assert ct_an_nd["conversations"] == []
        assert ct_an_nd["notes"] == []
        assert ct_an_nd["addresses"] == []
        assert ct_an_nd["erp_links"] == []
        assert ct_an_nd["primary_erp_customer_id"] is None
        assert ct_an_nd["consents"] == []
        assert ct_an_nd["ai_memory"] == []
        assert ct_an_nd["orders"] == []
        assert ct_an_nd["contact_points"][0]["handle"] is None
        assert ct_an_nd["contact_points"][0]["external_user_id"] is None
        assert ct_an_nd["contact_points"][0]["platform_name"] is None
        assert client.get(f"/api/contacts/{cid}/addresses").json()["items"] == []
        assert client.get(f"/api/contacts/{cid}/notes").json()["items"] == []
        assert client.get(f"/api/contacts/{cid}/erp-links").json()["items"] == []
        assert client.get(f"/api/contacts/{cid}/orders").json()["items"] == []
        assert "Bàn giao mật ca tối" not in json.dumps(
            client.get(f"/api/contacts/{cid}/lich-su").json(), ensure_ascii=False
        )
        assert "Bàn giao mật ca tối" not in json.dumps(
            client.get(f"/api/contacts/{cid}/chu-so-huu/lich-su").json(), ensure_ascii=False
        )

        # (d) Mức `an`: biến mất khỏi danh sách, toàn bộ endpoint chi tiết & endpoint con trả 404
        _chay_sql(state["pool"], lambda _p: _dat_muc("an"))
        assert client.get("/api/contacts/bang").json()["total"] == 0
        for sub in ("", "/addresses", "/notes", "/erp-links", "/orders", "/lich-su", "/chu-so-huu/lich-su"):
            assert client.get(f"/api/contacts/{cid}{sub}").status_code == 404, sub


# ============================================================================
# NHÓM 17 (HARDENING F-03, F-09): Migration 0077 xử lý contact merged/deleted, xung đột chéo & phân loại trường cũ
# ============================================================================


def test_17_hardening_f03_migration_0077_contact_merged_xung_dot_cheo_va_dong_bo_projection(
    csdl_kiem_thu: str,
) -> None:
    async def _chay() -> None:
        conn = await asyncpg.connect(csdl_kiem_thu)
        await _init_jsonb_codec(conn)
        try:
            await conn.execute(LUOC_DO.read_text(encoding="utf-8"))
            all_migs = discover_migrations(VERSIONS_DIR)
            upto_0076 = [m for m in all_migs if m.version <= "0076"]
            from_0077 = [m for m in all_migs if m.version >= "0077"]
            assert any(m.version == "0077" for m in from_0077)

            # Chạy tới hết 0076 (mô phỏng chính xác trạng thái `kiemthu` trước khi áp 0077!)
            await apply_migrations(conn, upto_0076)

            # 1. Trường tùy chỉnh cũ tồn tại trước 0077 (`la_du_lieu_ca_nhan = FALSE` mặc định của 0076)
            await conn.execute(
                "INSERT INTO truong_khach (ma, nhan, kieu) VALUES "
                "('sdt_khan_cap', 'SĐT khẩn cấp', 'chu'), "
                "('so_thich_mui', 'Sở thích mùi hương', 'chu')"
            )

            # 2. Dựng các tình huống dữ liệu lịch sử cạnh biên trước 0077:
            # (a) `c_src` đã gộp hợp lệ vào `c_dst` (CÓ dòng `contact_merges` active), và 0076 từng trót backfill active lên `c_src`
            c_dst = await conn.fetchval(
                "INSERT INTO contacts (display_name, status) VALUES ('Hồ sơ Đích Active', 'active') RETURNING id"
            )
            c_src = await conn.fetchval(
                "INSERT INTO contacts (display_name, status, merged_into) VALUES ('Hồ sơ Nguồn Merged', 'merged', $1) RETURNING id",
                c_dst,
            )
            merge_id = await conn.fetchval(
                "INSERT INTO contact_merges (source_contact_id, target_contact_id, reason, "
                "expected_source_version, expected_target_version, snapshot, status) "
                "VALUES ($1, $2, 'Hợp nhất thật có lineage', 1, 1, '{}'::jsonb, 'active') RETURNING id",
                c_src,
                c_dst,
            )
            ord_merged = await conn.fetchval(
                "INSERT INTO orders (ma_don, contact_id, channel, erp_customer_id, khach_ten, khach_sdt, khach_dia_chi, tong_tien, trang_thai) "
                "VALUES ('DH-0077-MERGED', $1, 'noi_bo', 'CUST-0077-LINEAGE', 'Nguồn', '0906111222', 'HCM', 100000, 'da_chot') RETURNING id",
                c_src,
            )
            await conn.execute(
                "INSERT INTO contact_erp_links (contact_id, erp_customer_id, is_primary, status, link_source, first_order_id, origin_contact_id) "
                "VALUES ($1, 'CUST-0077-LINEAGE', TRUE, 'active', 'historical_backfill', $2, $1)",
                c_src,
                ord_merged,
            )

            # (b) `c_broken_merge` có `status='merged'` nhưng KHÔNG có bằng chứng `contact_merges` active, và `c_del` có `status='deleted'`
            c_broken = await conn.fetchval(
                "INSERT INTO contacts (display_name, status, merged_into) VALUES ('Merged Đứt Lineage', 'merged', $1) RETURNING id",
                c_dst,
            )
            c_del = await conn.fetchval(
                "INSERT INTO contacts (display_name, status) VALUES ('Hồ Sơ Đã Xóa', 'deleted') RETURNING id"
            )
            await conn.execute(
                "INSERT INTO orders (ma_don, contact_id, channel, erp_customer_id, khach_ten, khach_sdt, khach_dia_chi, tong_tien, trang_thai) VALUES "
                "('DH-0077-BROKEN', $1, 'noi_bo', 'CUST-0077-BROKEN', 'M1', '0906222333', 'HCM', 100000, 'da_chot'), "
                "('DH-0077-DEL', $2, 'noi_bo', 'CUST-0077-DELETED', 'D1', '0906333444', 'HCM', 100000, 'da_chot')",
                c_broken,
                c_del,
            )
            await conn.execute(
                "INSERT INTO contact_erp_links (contact_id, erp_customer_id, is_primary, status, link_source, origin_contact_id) VALUES "
                "($1, 'CUST-0077-BROKEN', TRUE, 'active', 'historical_backfill', $1), "
                "($2, 'CUST-0077-DELETED', TRUE, 'active', 'historical_backfill', $2)",
                c_broken,
                c_del,
            )

            # (c) Xung đột chéo giữa `orders.erp_customer_id` trên `c_x1` và `contacts.profile->>'erp_customer_id'` trên `c_x2`!
            c_x1 = await conn.fetchval(
                "INSERT INTO contacts (display_name, status) VALUES ('Xung Đột Đơn X1', 'active') RETURNING id"
            )
            await conn.execute(
                "INSERT INTO contacts (display_name, status, profile) "
                "VALUES ('Xung Đột Profile X2', 'active', '{\"erp_customer_id\":\"CUST-0077-CROSS\"}'::jsonb)"
            )
            await conn.execute(
                "INSERT INTO orders (ma_don, contact_id, channel, erp_customer_id, khach_ten, khach_sdt, khach_dia_chi, tong_tien, trang_thai) "
                "VALUES ('DH-0077-CROSS', $1, 'noi_bo', 'CUST-0077-CROSS', 'X1', '0906444555', 'HCM', 120000, 'da_chot')",
                c_x1,
            )
            await conn.execute(
                "INSERT INTO contact_erp_links (contact_id, erp_customer_id, is_primary, status, link_source, origin_contact_id) "
                "VALUES ($1, 'CUST-0077-CROSS', TRUE, 'active', 'historical_backfill', $1)",
                c_x1,
            )

            # (d) Hồ sơ cũ có `profile` bị lưu dưới dạng JSONB string mã hóa kép -> 0077 phải giải mã sạch thành object và bảo toàn khóa cũ!
            c_dbl = await conn.fetchval(
                "INSERT INTO contacts (display_name, status, profile) "
                "VALUES ('Profile Mã Hóa Kép', 'active', to_jsonb('{\"dia_chi_cu\":\"18 Đồng Khởi\",\"erp_customer_id\":\"CUST-0077-DBL\"}'::text)) "
                "RETURNING id"
            )

            # Áp migration 0077 và chạy lại `apply_all` kiểm chứng idempotent
            await apply_migrations(conn, from_0077)
            await apply_all(conn)

            prof_dbl = await conn.fetchval("SELECT profile FROM contacts WHERE id = $1", c_dbl)
            assert prof_dbl == {"dia_chi_cu": "18 Đồng Khởi", "erp_customer_id": "CUST-0077-DBL"}

            # Xác minh 1: KHÔNG CÒN BẤT KỲ liên kết ERP active nào nằm trên contact `merged` hoặc `deleted`!
            bad_active = await conn.fetchval(
                "SELECT COUNT(*)::int FROM contact_erp_links l "
                "JOIN contacts c ON c.id = l.contact_id "
                "WHERE l.status = 'active' AND c.status <> 'active'"
            )
            assert bad_active == 0

            # Xác minh 2: `CUST-0077-LINEAGE` đã được chuyển an toàn về `c_dst`, giữ `origin_contact_id == c_src` & `source_merge_id == merge_id`,
            # đồng thời projection `c_dst.profile->>'erp_customer_id'` được đồng bộ khớp!
            lk_lin = await conn.fetchrow(
                "SELECT * FROM contact_erp_links WHERE erp_customer_id = 'CUST-0077-LINEAGE'"
            )
            assert lk_lin is not None
            assert lk_lin["contact_id"] == c_dst
            assert lk_lin["origin_contact_id"] == c_src
            assert lk_lin["source_merge_id"] == merge_id
            assert lk_lin["is_primary"] is True
            assert await conn.fetchval(
                "SELECT profile->>'erp_customer_id' FROM contacts WHERE id = $1", c_dst
            ) == "CUST-0077-LINEAGE"

            # Xác minh 3: Dữ liệu đứt lineage, deleted và xung đột chéo KHÔNG ĐƯỢC backfill bừa, mà được báo cáo đầy đủ vào đối soát!
            remaining_ids = {
                r["erp_customer_id"]
                for r in await conn.fetch("SELECT erp_customer_id FROM contact_erp_links")
            }
            assert "CUST-0077-BROKEN" not in remaining_ids
            assert "CUST-0077-DELETED" not in remaining_ids
            assert "CUST-0077-CROSS" not in remaining_ids

            mo_ho = await lien_ket_erp_khach.phat_hien_lien_ket_erp_lich_su_mo_ho(conn)
            reasons = {x["erp_customer_id"]: x["reason"] for x in mo_ho}
            assert reasons["CUST-0077-BROKEN"] == "inactive_or_broken_merge_contact"
            assert reasons["CUST-0077-DELETED"] == "inactive_or_broken_merge_contact"
            assert reasons["CUST-0077-CROSS"] == "multi_contact_conflict"

            # Xác minh 4: Trường tùy chỉnh cũ có tên PII tự động được bật `la_du_lieu_ca_nhan = TRUE`, trường khác giữ `da_phan_loai_pii = FALSE`
            tr_rows = {
                r["ma"]: dict(r)
                for r in await conn.fetch(
                    "SELECT ma, la_du_lieu_ca_nhan, da_phan_loai_pii FROM truong_khach"
                )
            }
            assert tr_rows["sdt_khan_cap"]["la_du_lieu_ca_nhan"] is True
            assert tr_rows["sdt_khan_cap"]["da_phan_loai_pii"] is True
            assert tr_rows["so_thich_mui"]["la_du_lieu_ca_nhan"] is False
            assert tr_rows["so_thich_mui"]["da_phan_loai_pii"] is False
        finally:
            await conn.close()

    asyncio.run(_chay())


# ============================================================================
# NHÓM 18 (HARDENING F-04, F-08): Giao dịch đồng thời thực sự & Chống "xanh giả" xóa PDPL
# ============================================================================


def test_18_hardening_f04_f08_concurrency_that_va_pdpd_khong_xanh_gia(csdl_kiem_thu: str) -> None:
    async def _chay() -> None:
        async with _pool_da_migrate(csdl_kiem_thu) as pool:
            ctx = await _dung_boi_canh_co_ban(pool)
            id_svc = IdentityService(PostgresIdentityRepository(lambda: pool))

            r1 = await id_svc.resolve_contact_point(
                account_id=ctx["tk_a"], external_user_id="race-c1", display_name="Khách Concurrency 1"
            )
            r2 = await id_svc.resolve_contact_point(
                account_id=ctx["tk_a"], external_user_id="race-c2", display_name="Khách Concurrency 2"
            )
            c1, c2 = r1.contact_id, r2.contact_id

            # 1. CONCURRENCY THẬT: Hai giao dịch đồng thời thêm địa chỉ đầu tiên (`is_default=False`) cho cùng `c1`
            #    -> tuần tự hóa qua khóa dòng `contacts FOR UPDATE`, cả 2 thành công, đúng 1 địa chỉ `is_default=True`!
            async def _them_dc_dong_thoi(idx: int) -> dict[str, Any]:
                async with pool.acquire() as conn:
                    return await khach_hang_360.them_dia_chi_khach(
                        conn,
                        contact_id=c1,
                        label="Nhà riêng",
                        receiver_name=f"Người nhận {idx}",
                        receiver_phone=f"091800000{idx}",
                        province_name="TP. Hồ Chí Minh",
                        ward_name="Phường Bến Nghé",
                        district_name="Quận 1",
                        street_address=f"{idx} Nguyễn Huệ",
                        is_default=False,
                        actor_id=ctx["manager_a"],
                        actor_username="manager_a",
                        can_view_pii=True,
                    )

            dc_1, dc_2 = await asyncio.gather(_them_dc_dong_thoi(1), _them_dc_dong_thoi(2))
            assert sorted([dc_1["is_default"], dc_2["is_default"]]) == [False, True]

            # 2. CONCURRENCY THẬT: Hai giao dịch đồng thời gắn CÙNG `CUST-RACE-SHARED` vào 2 contact khác nhau (`c1`, `c2`)
            #    -> đúng 1 bên thành công, bên còn lại nhận `LoiXungDotLienKetErpKhach` (409), KHÔNG nổ raw UniqueViolationError 500!
            async def _gan_erp_dong_thoi(cid_target: UUID) -> Any:
                async with pool.acquire() as conn:
                    return await lien_ket_erp_khach.ghi_nhan_lien_ket_erp_khach(
                        conn,
                        contact_id=cid_target,
                        erp_customer_id="CUST-RACE-SHARED",
                        link_source="jit_order_confirm",
                        origin_contact_id=cid_target,
                    )

            kq_race = await asyncio.gather(
                _gan_erp_dong_thoi(c1),
                _gan_erp_dong_thoi(c2),
                return_exceptions=True,
            )
            thanh_cong = [x for x in kq_race if isinstance(x, dict)]
            loi_409 = [
                x
                for x in kq_race
                if isinstance(x, lien_ket_erp_khach.LoiXungDotLienKetErpKhach) and x.http_status == 409
            ]
            assert len(thanh_cong) == 1 and len(loi_409) == 1

            # 3. F-04: `_cap_nhat_ket_qua_khach_pg_ngan` KHÔNG ĐƯỢC nuốt lỗi khi ghi `contact_erp_links` thất bại!
            winner_cid = UUID(thanh_cong[0]["contact_id"])
            loser_cid = c2 if winner_cid == c1 else c1
            erp_probe = NguonErpNext(
                goc="http://erpnext.mock.local",
                api_key="k",
                api_secret="s",
                ma_kho="WH_MAIN - POC",
                pricelist="POC-PL-RETAIL",
            )
            with pytest.raises(LoiTuChoiNghiepVuERP) as exc_erp:
                await erp_probe._cap_nhat_ket_qua_khach_pg_ngan(
                    str(loser_cid),
                    lease_token="req-race-fail",
                    erp_customer_id="CUST-RACE-SHARED",
                )
            assert exc_erp.value.http_status == 409
            assert exc_erp.value.ma_loi == "CUSTOMER_CONTACT_MISMATCH"

            # 4. F-08 & PDPL PHASE 2 CONTINUITY:
            #    Cố tình đặt `receiver_phone` trong `contact_addresses` là SĐT người thân KHÁC (`0911000222` != `sdt_pdpd`),
            #    để chứng minh sau khi `xoa(sdt_pdpd)` xóa trắng `contacts.phone = NULL` và chuyển `contacts.status = 'deleted'`,
            #    hệ thống VẪN bảo toàn đầy đủ định danh kỹ thuật (`pending_phase2_contact_ids`, `pending_address_ids`,
            #    `pending_erp_link_ids`, `pending_erp_customer_ids`) trên `data_retention_jobs.result` (`status = 'running'`)
            #    mà không giữ lại SĐT thô, và gọi lại `tra_cuu(sdt_pdpd)` vẫn tìm thấy dữ liệu còn treo cho Phase 2!
            sdt_pdpd = "0966777888"
            async with pool.acquire() as conn:
                await conn.execute("DELETE FROM contact_addresses WHERE contact_id = $1", winner_cid)
                await conn.execute(
                    "UPDATE contacts SET phone = $2 WHERE id = $1",
                    winner_cid,
                    sdt_pdpd,
                )
                dc_rel = await khach_hang_360.them_dia_chi_khach(
                    conn,
                    contact_id=winner_cid,
                    label="Nhà riêng",
                    receiver_name="Người Thân Nhận Hộ",
                    receiver_phone="0911000222",
                    province_name="TP. Hồ Chí Minh",
                    ward_name="Phường 1",
                    district_name="Quận 1",
                    street_address="123 Lê Lợi",
                    is_default=True,
                    actor_id=ctx["manager_a"],
                    actor_username="manager_a",
                    can_view_pii=True,
                )

            tc = await du_lieu_ca_nhan.tra_cuu(sdt_pdpd)
            assert tc["co_du_lieu"] is True
            assert tc["so_dia_chi_giao_hang"] == 1

            yc = await du_lieu_ca_nhan.xin_duyet_xoa(
                sdt_pdpd,
                ly_do="Khách yêu cầu xóa dữ liệu cá nhân",
                nguoi_id=ctx["agent_a1"],
                nguoi_ten="agent_a1",
            )
            async with pool.acquire() as conn:
                await conn.execute(
                    "UPDATE data_retention_jobs SET status = 'approved', approved_by = $2, approved_at = now(), dry_run = FALSE WHERE id = $1",
                    UUID(yc["phieu_id"]),
                    ctx["manager_a"],
                )
            kq_xoa = await du_lieu_ca_nhan.xoa(sdt_pdpd, nguoi_thuc_hien="manager_a")
            assert kq_xoa["da_xoa"] is False, "Không được báo da_xoa=True khi còn bảng mới Phase 1 chưa xóa!"
            assert kq_xoa["con_viec_chua_xong"] is True
            assert kq_xoa["chua_xu_ly_phase2"]["contact_addresses"] == 1
            assert kq_xoa["chua_xu_ly_phase2"]["contact_erp_links"] == 1
            assert kq_xoa["chua_xu_ly_phase2"]["pending_contact_ids"] == [str(winner_cid)]
            assert kq_xoa["chua_xu_ly_phase2"]["pending_address_ids"] == [dc_rel["id"]]
            assert kq_xoa["chua_xu_ly_phase2"]["pending_erp_customer_ids"] == ["CUST-RACE-SHARED"]

            async with pool.acquire() as conn:
                job_after = await conn.fetchrow(
                    "SELECT contact_id, status, sdt_che, result FROM data_retention_jobs WHERE id = $1",
                    UUID(yc["phieu_id"]),
                )
                assert job_after is not None
                assert job_after["status"] == "running"
                assert job_after["contact_id"] == winner_cid
                assert job_after["sdt_che"] is None
                assert sdt_pdpd not in json.dumps(job_after["result"], ensure_ascii=False)
                assert job_after["result"]["pending_phase2_contact_ids"] == [str(winner_cid)]
                assert job_after["result"]["pending_address_ids"] == [dc_rel["id"]]
                assert job_after["result"]["pending_erp_customer_ids"] == ["CUST-RACE-SHARED"]

            # Kể cả khi `contacts.phone` đã thành NULL và địa chỉ mang SĐT người thân `0911000222`,
            # `tra_cuu(sdt_pdpd)` vẫn nối được qua `sdt_van_tay` -> `pending_phase2_contact_ids` cho Phase 2!
            tc_sau = await du_lieu_ca_nhan.tra_cuu(sdt_pdpd)
            assert tc_sau["co_du_lieu"] is True
            assert tc_sau["so_dia_chi_giao_hang"] == 1
            assert tc_sau["so_lien_ket_erp_con_lai"] == 1

    asyncio.run(_chay())
