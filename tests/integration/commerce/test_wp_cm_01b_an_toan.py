"""
Kiểm thử nghiệm thu WP-CM-01b trên PostgreSQL kiểm thử (`kiemthu`):
  1. D-03 (KH-31/32): Xoá dữ liệu cá nhân xoá sạch 100% `ho_so_khach` kể cả khi
     `ho_so_khach.sdt IS NULL`, khách đa kênh và hồ sơ C360 đã hợp nhất; bảo toàn
     khách khác, hội thoại nhóm và chứng từ đơn hàng; rollback nguyên tử khi lỗi.
  2. D-04 (VC-16): GHTK timeout / HTTP 5xx / non-JSON / thiếu mã vận đơn chuyển sang
     `unknown_timeout` (chặn tạo vận đơn trùng), đối soát qua `partner_id:{code}`
     khôi phục mã vận đơn đã tạo; lỗi nghiệp vụ xác định giữ `rejected`.
  3. KH-33: Siết phạm vi kênh (`account_memberships`) và mức tầm nhìn phụ trách
     (`tat`, `an_noi_dung`, `chi_doc`, `an`) trên toàn bộ endpoint Customer 360.
"""
from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
import json
import os
import sys
from pathlib import Path
from uuid import UUID, uuid4

import asyncpg
from fastapi import FastAPI
from fastapi.testclient import TestClient
import httpx
import pytest

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("GCP_PROJECT_ID", "test")

from tests.conftest import nguoi_thu  # noqa: E402
from agent import cau_hinh_dong, db  # noqa: E402
from agent.api.customers.contacts import router as contacts_router, router_vo_chu  # noqa: E402
from agent.api.routes import nguoi_da_dang_nhap  # noqa: E402
from agent.security import du_lieu_ca_nhan as pdpd, pham_vi
from agent.customers import ho_so_khach  # noqa: E402
from agent.migrations.runner import apply_all  # noqa: E402
from agent.customers.identity import IdentityService, PostgresIdentityRepository  # noqa: E402
from agent.shipping import doi_soat, ghtk as ghtk_mod, nha_cung_cap, service as ship_service  # noqa: E402
from agent.shipping.ghtk import GHTKShippingProvider  # noqa: E402
from agent.shipping.models import CreateWaybillRequest, ShippingItem  # noqa: E402

LUOC_DO = ROOT / "agent" / "schema.sql"
_HTTPX_ASYNC_CLIENT_GOC = httpx.AsyncClient


async def _codec(conn: asyncpg.Connection) -> None:
    await conn.set_type_codec(
        "jsonb", encoder=json.dumps, decoder=json.loads, schema="pg_catalog"
    )


@asynccontextmanager
async def _moi_truong_db(url: str):
    pool = await asyncpg.create_pool(url, min_size=1, max_size=4, init=_codec)
    cu = db._pool
    db._pool = pool
    try:
        async with pool.acquire() as conn:
            await conn.execute(LUOC_DO.read_text(encoding="utf-8"))
            await apply_all(conn)
        yield pool
    finally:
        db._pool = cu
        await pool.close()


async def _duyet_phieu_bon_mat(conn: asyncpg.Connection, sdt: str) -> tuple[UUID, UUID, str]:
    op1 = await conn.fetchval(
        "INSERT INTO nguoi_dung (ten_dang_nhap, mat_khau_bam, ho_ten) "
        "VALUES ($1, 'x', 'Người xin xoá') RETURNING id",
        f"op1_{uuid4().hex[:6]}",
    )
    op2 = await conn.fetchval(
        "INSERT INTO nguoi_dung (ten_dang_nhap, mat_khau_bam, ho_ten) "
        "VALUES ($1, 'x', 'Người duyệt xoá') RETURNING id",
        f"op2_{uuid4().hex[:6]}",
    )
    phieu = await pdpd.xin_duyet_xoa(
        sdt, ly_do="Khách yêu cầu xoá dữ liệu cá nhân", nguoi_id=op1, nguoi_ten="op1"
    )
    await conn.execute(
        "UPDATE data_retention_jobs SET status = 'approved', approved_by = $2, "
        "approved_at = now() WHERE id = $1::uuid",
        phieu["phieu_id"],
        op2,
    )
    return op1, op2, phieu["phieu_id"]


# =====================================================================
#  1. D-03: Xoá dữ liệu cá nhân + AI Memory đa kênh & C360 gộp + Rollback
# =====================================================================


def test_d03_xoa_sach_ho_so_khach_sdt_null_da_kenh_gop_c360_va_bao_toan_khach_khac(
    csdl_kiem_thu, monkeypatch
):
    from agent.config import settings

    monkeypatch.setattr(settings, "erp_ghi_don", False)

    async def kich_ban():
        async with _moi_truong_db(csdl_kiem_thu) as pool:
            async with pool.acquire() as conn:
                # 3 kênh hoạt động: Zalo OA, Facebook, Webchat
                tk_zalo = await conn.fetchval(
                    "INSERT INTO channel_accounts (channel, display_name, status, external_account_id) "
                    "VALUES ('zalo_oa', 'Zalo OA BLANICA', 'active', 'zoa-1') RETURNING id"
                )
                tk_fb = await conn.fetchval(
                    "INSERT INTO channel_accounts (channel, display_name, status, external_account_id) "
                    "VALUES ('facebook', 'FB BLANICA', 'active', 'fb-1') RETURNING id"
                )
                tk_web = await conn.fetchval(
                    "INSERT INTO channel_accounts (channel, display_name, status, external_account_id) "
                    "VALUES ('webchat', 'Web BLANICA', 'active', 'web-1') RETURNING id"
                )
                actor_gop = await conn.fetchval(
                    "INSERT INTO nguoi_dung (ten_dang_nhap, mat_khau_bam, ho_ten) "
                    "VALUES ('quan_ly_gop', 'x', 'Quản lý') RETURNING id"
                )
                nhan_vip = await conn.fetchval(
                    "INSERT INTO nhan (loai, ten, mau) VALUES ('khach', 'VIP D03', '#b45309') RETURNING id"
                )

                # --- KHÁCH MỤC TIÊU: Chị Lan (0901234567) trên 3 kênh + gộp C360 ---
                # Hồ sơ nguồn Zalo (KHÔNG có phone trên contacts) sẽ gộp vào hồ sơ đích FB/Web
                ct_lan_zalo = await conn.fetchval(
                    "INSERT INTO contacts (display_name, phone, email, profile) "
                    "VALUES ('Lan Zalo', NULL, 'lan.zalo@example.com', '{\"ghi\":\"nguon\"}'::jsonb) "
                    "RETURNING id"
                )
                pt_lan_zalo = await conn.fetchval(
                    "INSERT INTO contact_points (contact_id, channel_account_id, external_user_id, handle, metadata) "
                    "VALUES ($1, $2, 'zalo_uid_lan', 'Lan Zalo', '{\"channel\":\"zalo_oa\"}'::jsonb) RETURNING id",
                    ct_lan_zalo,
                    tk_zalo,
                )
                cv_lan_zalo = await conn.fetchval(
                    "INSERT INTO conversations (account_id, channel, external_id, customer_ref, customer_name, "
                    "contact_id, contact_point_id, msg_count) "
                    "VALUES ($1, 'zalo_oa', 'zalo_uid_lan', 'zalo_uid_lan', 'Lan Zalo', $2, $3, 2) RETURNING id",
                    tk_zalo,
                    ct_lan_zalo,
                    pt_lan_zalo,
                )
                await conn.execute(
                    "INSERT INTO messages (conversation_id, role, content) "
                    "VALUES ($1, 'customer', 'em da dầu, từng bị dị ứng hương liệu')",
                    cv_lan_zalo,
                )
                await conn.execute(
                    "INSERT INTO contact_notes (contact_id, body, created_by) "
                    "VALUES ($1, 'Ghi chú riêng ở hồ sơ nguồn trước khi gộp', $2)",
                    ct_lan_zalo,
                    actor_gop,
                )
                await conn.execute(
                    "INSERT INTO khach_gan_nhan (contact_id, nhan_id, gan_boi) VALUES ($1, $2, $3)",
                    ct_lan_zalo,
                    nhan_vip,
                    actor_gop,
                )

                ct_lan_chinh = await conn.fetchval(
                    "INSERT INTO contacts (display_name, phone, email, profile) "
                    "VALUES ('Nguyễn Thị Lan', '+84 901 234 567', 'lan.fb@example.com', "
                    "'{\"loai_da\":\"da dầu\"}'::jsonb) RETURNING id"
                )
                pt_lan_fb = await conn.fetchval(
                    "INSERT INTO contact_points (contact_id, channel_account_id, external_user_id, handle, metadata) "
                    "VALUES ($1, $2, 'fb_psid_lan', 'Lan FB', '{\"channel\":\"facebook\"}'::jsonb) RETURNING id",
                    ct_lan_chinh,
                    tk_fb,
                )
                pt_lan_web = await conn.fetchval(
                    "INSERT INTO contact_points (contact_id, channel_account_id, external_user_id, handle, metadata) "
                    "VALUES ($1, $2, 'web_vis_lan', 'Lan Web', '{\"channel\":\"webchat\"}'::jsonb) RETURNING id",
                    ct_lan_chinh,
                    tk_web,
                )
                cv_lan_fb = await conn.fetchval(
                    "INSERT INTO conversations (account_id, channel, external_id, customer_ref, customer_name, "
                    "contact_id, contact_point_id, msg_count) "
                    "VALUES ($1, 'facebook', 'fb_psid_lan', 'fb_psid_lan', 'Lan FB', $2, $3, 1) RETURNING id",
                    tk_fb,
                    ct_lan_chinh,
                    pt_lan_fb,
                )
                await conn.execute(
                    "INSERT INTO messages (conversation_id, role, content) "
                    "VALUES ($1, 'customer', 'cho chị đặt serum cho số 0901 234 567')",
                    cv_lan_fb,
                )
                cv_lan_web = await conn.fetchval(
                    "INSERT INTO conversations (account_id, channel, external_id, customer_ref, customer_name, "
                    "contact_id, contact_point_id, msg_count) "
                    "VALUES ($1, 'webchat', 'web_vis_lan', 'web_vis_lan', 'Lan Web', $2, $3, 1) RETURNING id",
                    tk_web,
                    ct_lan_chinh,
                    pt_lan_web,
                )
                await conn.execute(
                    "INSERT INTO messages (conversation_id, role, content) "
                    "VALUES ($1, 'customer', 'em đang mang thai dùng kem chống nắng nào ạ')",
                    cv_lan_web,
                )
                await conn.execute(
                    "INSERT INTO contact_notes (contact_id, body, created_by) "
                    "VALUES ($1, 'Khách dị ứng cồn khô', $2)",
                    ct_lan_chinh,
                    actor_gop,
                )
                await conn.execute(
                    "INSERT INTO contact_consents (contact_id, account_id, purpose, status, source, evidence) "
                    "VALUES ($1, $2, 'marketing', 'granted', 'chat', '{\"sdt\":\"0901234567\"}'::jsonb)",
                    ct_lan_chinh,
                    tk_fb,
                )

                # Hợp nhất thật qua IdentityService: ct_lan_zalo -> ct_lan_chinh
                await IdentityService(PostgresIdentityRepository()).merge_contacts(
                    source_id=ct_lan_zalo,
                    target_id=ct_lan_chinh,
                    actor_id=actor_gop,
                    reason="Khách xác nhận cùng người 0901234567",
                    expected_source_version=1,
                    expected_target_version=1,
                )

                # Ghi AI Memory thực tế qua `ho_so_khach.ghi` -> cột `sdt` hoàn toàn NULL!
                await ho_so_khach.ghi("zalo_uid_lan", "zalo_oa", "Loại da: da dầu", nguon="khach_noi", ten="Lan Zalo")
                await ho_so_khach.ghi("fb_psid_lan", "facebook", "Đã mua: Serum B5", nguon="don_hang", ten="Lan FB")
                await ho_so_khach.ghi("web_vis_lan", "webchat", "Khách nói đang mang thai", nguon="khach_noi", ten="Lan Web")

                # Xác nhận điều kiện tái hiện D-03: cả 3 dòng `ho_so_khach` đều có `sdt IS NULL`
                so_null = await conn.fetchval(
                    "SELECT count(*) FROM ho_so_khach "
                    "WHERE customer_ref IN ('zalo_uid_lan', 'fb_psid_lan', 'web_vis_lan') AND sdt IS NULL"
                )
                assert so_null == 3

                # Đơn hàng kế toán của Chị Lan (phải ẨN DANH, không xoá)
                await conn.execute(
                    "INSERT INTO orders (ma_don, conversation_id, khach_ten, khach_sdt, khach_dia_chi, tong_tien, trang_thai) "
                    "VALUES ('DH-LAN-01', $1, 'Nguyễn Thị Lan', '0901234567', '12 Lê Lợi, Q1', 450000, 'da_giao')",
                    cv_lan_fb,
                )

                # --- KHÁCH KHÁC: Chị Hương (0988777666) -> KHÔNG được bị chạm ---
                ct_huong = await conn.fetchval(
                    "INSERT INTO contacts (display_name, phone, email) "
                    "VALUES ('Trần Thu Hương', '0988777666', 'huong@example.com') RETURNING id"
                )
                pt_huong = await conn.fetchval(
                    "INSERT INTO contact_points (contact_id, channel_account_id, external_user_id, handle, metadata) "
                    "VALUES ($1, $2, 'zalo_uid_huong', 'Hương', '{\"channel\":\"zalo_oa\"}'::jsonb) RETURNING id",
                    ct_huong,
                    tk_zalo,
                )
                cv_huong = await conn.fetchval(
                    "INSERT INTO conversations (account_id, channel, external_id, customer_ref, customer_name, "
                    "contact_id, contact_point_id, msg_count) "
                    "VALUES ($1, 'zalo_oa', 'zalo_uid_huong', 'zalo_uid_huong', 'Hương', $2, $3, 1) RETURNING id",
                    tk_zalo,
                    ct_huong,
                    pt_huong,
                )
                await conn.execute(
                    "INSERT INTO messages (conversation_id, role, content) VALUES ($1, 'customer', 'em da khô')",
                    cv_huong,
                )
                await ho_so_khach.ghi("zalo_uid_huong", "zalo_oa", "Loại da: da khô", nguon="khach_noi", ten="Hương")
                await conn.execute(
                    "INSERT INTO orders (ma_don, conversation_id, khach_ten, khach_sdt, khach_dia_chi, tong_tien, trang_thai) "
                    "VALUES ('DH-HUONG-01', $1, 'Trần Thu Hương', '0988777666', '99 Nguyễn Huệ', 320000, 'moi')",
                    cv_huong,
                )

                # --- NHÓM ZALO có tin nhắn nhắc số 0901234567 -> KHÔNG được bị xoá ---
                ct_nhom = await conn.fetchval(
                    "INSERT INTO contacts (display_name) VALUES ('Nhóm Sỉ Mỹ Phẩm') RETURNING id"
                )
                pt_nhom = await conn.fetchval(
                    "INSERT INTO contact_points (contact_id, channel_account_id, external_user_id, metadata) "
                    "VALUES ($1, $2, 'group:nhom_si_1', '{\"loai\":\"nhom\"}'::jsonb) RETURNING id",
                    ct_nhom,
                    tk_zalo,
                )
                cv_nhom = await conn.fetchval(
                    "INSERT INTO conversations (account_id, channel, external_id, customer_ref, customer_name, "
                    "contact_id, contact_point_id, thread_type, msg_count) "
                    "VALUES ($1, 'zalo_personal', 'group:nhom_si_1', 'group:nhom_si_1', 'Nhóm Sỉ Mỹ Phẩm', "
                    "$2, $3, 1, 1) RETURNING id",
                    tk_zalo,
                    ct_nhom,
                    pt_nhom,
                )
                await conn.execute(
                    "INSERT INTO messages (conversation_id, role, content) "
                    "VALUES ($1, 'customer', 'Ai cần gọi Lan số 0901234567 nhé')",
                    cv_nhom,
                )

                # Kiểm tra `tra_cuu` thấy đủ 2 hồ sơ C360 (nguồn + đích), 3 hội thoại 1-1 và 3 dòng AI Memory
                truoc = await pdpd.tra_cuu("0901 234 567")
                assert truoc["so_don_hang"] == 1
                assert truoc["so_hoi_thoai"] == 3
                assert truoc["so_ho_so"] == 2
                assert truoc["so_ho_so_ghi_nho"] == 3

                await _duyet_phieu_bon_mat(conn, "0901234567")
                kq = await pdpd.xoa("0901234567", nguoi_thuc_hien="op2")
                assert kq["da_xoa"] is True
                assert kq["ho_so_ghi_nho_da_xoa"] == 3
                assert kq["hoi_thoai_da_xoa"] == 3
                assert kq["crm"]["ho_so"] == 2

                # 1. Xác minh trực tiếp trên Postgres: 0 bản ghi `ho_so_khach` còn sót cho Chị Lan
                con_mem_lan = await conn.fetchval(
                    "SELECT count(*) FROM ho_so_khach "
                    "WHERE customer_ref IN ('zalo_uid_lan', 'fb_psid_lan', 'web_vis_lan') "
                    "   OR ten ILIKE '%Lan%'"
                )
                assert con_mem_lan == 0

                # 2. Cả hai hồ sơ C360 (nguồn đã gộp + đích) đều đã ẩn danh sạch và không còn PII
                rows_ct = await conn.fetch(
                    "SELECT id, display_name, phone, email, profile, status, merged_into "
                    "FROM contacts WHERE id = ANY($1::uuid[])",
                    [ct_lan_zalo, ct_lan_chinh],
                )
                assert len(rows_ct) == 2
                for r in rows_ct:
                    assert r["status"] == "deleted"
                    assert r["display_name"] == pdpd.AN_DANH
                    assert r["phone"] is None and r["email"] is None
                    assert r["profile"] == {} and r["merged_into"] is None

                assert await conn.fetchval(
                    "SELECT count(*) FROM contact_notes WHERE contact_id = ANY($1::uuid[])",
                    [ct_lan_zalo, ct_lan_chinh],
                ) == 0
                assert await conn.fetchval(
                    "SELECT count(*) FROM khach_gan_nhan WHERE contact_id = ANY($1::uuid[])",
                    [ct_lan_zalo, ct_lan_chinh],
                ) == 0
                assert await conn.fetchval(
                    "SELECT count(*) FROM contact_points WHERE contact_id = ANY($1::uuid[]) "
                    "AND external_user_id NOT LIKE 'an-danh:%'",
                    [ct_lan_zalo, ct_lan_chinh],
                ) == 0
                assert await conn.fetchval(
                    "SELECT evidence FROM contact_consents WHERE contact_id = $1",
                    ct_lan_chinh,
                ) == {}
                merge_row = await conn.fetchrow(
                    "SELECT status, reason FROM contact_merges WHERE source_contact_id = $1",
                    ct_lan_zalo,
                )
                assert merge_row["status"] == "reverted" and merge_row["reason"] == pdpd.AN_DANH

                # 3. Hội thoại + tin nhắn của Lan đã xoá hẳn; đơn hàng ẩn danh nhưng giữ tiền/mã đơn
                assert await conn.fetchval(
                    "SELECT count(*) FROM conversations WHERE id = ANY($1::uuid[])",
                    [cv_lan_zalo, cv_lan_fb, cv_lan_web],
                ) == 0
                don_lan = await conn.fetchrow(
                    "SELECT khach_ten, khach_sdt, khach_dia_chi, tong_tien FROM orders WHERE ma_don = 'DH-LAN-01'"
                )
                assert don_lan["khach_ten"] == pdpd.AN_DANH
                assert don_lan["khach_sdt"] == pdpd.AN_DANH
                assert don_lan["khach_dia_chi"] == pdpd.AN_DANH
                assert float(don_lan["tong_tien"]) == 450000.0

                # 4. Khách khác (Chị Hương) và hội thoại nhóm còn nguyên vẹn 100%
                assert await conn.fetchval(
                    "SELECT count(*) FROM ho_so_khach WHERE customer_ref = 'zalo_uid_huong'"
                ) == 1
                assert await conn.fetchval(
                    "SELECT phone FROM contacts WHERE id = $1", ct_huong
                ) == "0988777666"
                assert await conn.fetchval(
                    "SELECT khach_ten FROM orders WHERE ma_don = 'DH-HUONG-01'"
                ) == "Trần Thu Hương"
                assert await conn.fetchval(
                    "SELECT count(*) FROM conversations WHERE id = $1", cv_nhom
                ) == 1
                assert await conn.fetchval(
                    "SELECT status FROM contacts WHERE id = $1", ct_nhom
                ) == "active"

    asyncio.run(kich_ban())


def test_d03_loi_giua_chung_rollback_nguyen_tu_toan_bo_bang_va_nha_phieu(
    csdl_kiem_thu, monkeypatch
):
    async def kich_ban():
        async with _moi_truong_db(csdl_kiem_thu) as pool:
            async with pool.acquire() as conn:
                tk = await conn.fetchval(
                    "INSERT INTO channel_accounts (channel, display_name, status, external_account_id) "
                    "VALUES ('zalo_oa', 'Zalo OA', 'active', 'zoa-rb') RETURNING id"
                )
                ct = await conn.fetchval(
                    "INSERT INTO contacts (display_name, phone, email) "
                    "VALUES ('Anh Tuấn', '0912345678', 'tuan@example.com') RETURNING id"
                )
                pt = await conn.fetchval(
                    "INSERT INTO contact_points (contact_id, channel_account_id, external_user_id, metadata) "
                    "VALUES ($1, $2, 'zalo_tuan', '{\"channel\":\"zalo_oa\"}'::jsonb) RETURNING id",
                    ct,
                    tk,
                )
                cv = await conn.fetchval(
                    "INSERT INTO conversations (account_id, channel, external_id, customer_ref, customer_name, "
                    "contact_id, contact_point_id, msg_count) "
                    "VALUES ($1, 'zalo_oa', 'zalo_tuan', 'zalo_tuan', 'Anh Tuấn', $2, $3, 1) RETURNING id",
                    tk,
                    ct,
                    pt,
                )
                await conn.execute(
                    "INSERT INTO messages (conversation_id, role, content) "
                    "VALUES ($1, 'customer', 'số của anh 0912345678')",
                    cv,
                )
                await conn.execute(
                    "INSERT INTO contact_notes (contact_id, body) VALUES ($1, 'Ghi chú cần bảo toàn khi rollback')",
                    ct,
                )
                await ho_so_khach.ghi("zalo_tuan", "zalo_oa", "Loại da: da nhạy cảm", nguon="khach_noi")
                await conn.execute(
                    "INSERT INTO orders (ma_don, conversation_id, khach_ten, khach_sdt, khach_dia_chi, tong_tien, trang_thai) "
                    "VALUES ('DH-TUAN-RB', $1, 'Anh Tuấn', '0912345678', '1 Trần Hưng Đạo', 250000, 'da_chot')",
                    cv,
                )
                _, _, phieu_id = await _duyet_phieu_bon_mat(conn, "0912345678")

            # Tiêm lỗi ở bước CUỐI trong giao dịch (`_xoa_ho_so_crm`), SAU khi
            # `UPDATE orders`, `DELETE FROM conversations` và `ho_so_khach.xoa` đã chạy!
            async def _crm_no(ho_so, *, csdl=None):
                raise RuntimeError("Mô phỏng sự cố CSDL ở bước cuối giao dịch xoá")

            monkeypatch.setattr(pdpd, "_xoa_ho_so_crm", _crm_no)

            with pytest.raises(RuntimeError, match="sự cố CSDL"):
                await pdpd.xoa("0912345678", nguoi_thuc_hien="op2")

            # Mọi bảng phải còn nguyên vẹn như trước khi gọi `xoa()`, và phiếu duyệt được trả lại
            async with pool.acquire() as conn:
                don = await conn.fetchrow(
                    "SELECT khach_ten, khach_sdt FROM orders WHERE ma_don = 'DH-TUAN-RB'"
                )
                assert don["khach_ten"] == "Anh Tuấn" and don["khach_sdt"] == "0912345678"
                assert await conn.fetchval("SELECT count(*) FROM conversations WHERE id = $1", cv) == 1
                assert await conn.fetchval("SELECT count(*) FROM messages WHERE conversation_id = $1", cv) == 1
                assert await conn.fetchval(
                    "SELECT count(*) FROM ho_so_khach WHERE customer_ref = 'zalo_tuan'"
                ) == 1
                ct_row = await conn.fetchrow(
                    "SELECT display_name, phone, status FROM contacts WHERE id = $1", ct
                )
                assert ct_row["status"] == "active" and ct_row["phone"] == "0912345678"
                assert await conn.fetchval(
                    "SELECT count(*) FROM contact_notes WHERE contact_id = $1", ct
                ) == 1
                xoa_luc = await conn.fetchval(
                    "SELECT xoa_thuc_hien_luc FROM data_retention_jobs WHERE id = $1::uuid",
                    phieu_id,
                )
                assert xoa_luc is None

    asyncio.run(kich_ban())


# =====================================================================
#  2. D-04: GHTK Timeout / 5xx / Non-JSON / Đối soát theo `partner_id`
# =====================================================================


def _cai_ghtk_mock(monkeypatch, handler) -> GHTKShippingProvider:
    transport = httpx.MockTransport(handler)
    monkeypatch.setattr(
        ghtk_mod.httpx,
        "AsyncClient",
        lambda **kw: _HTTPX_ASYNC_CLIENT_GOC(
            transport=transport, **{k: v for k, v in kw.items() if k != "transport"}
        ),
    )
    bang = {
        "GHTK_TOKEN": "tok-ghtk-test",
        "GHTK_API_URL": "https://services.giaohangtietkiem.vn",
        "GHTK_MA_DOI_TAC": "BLANICA",
        "GHTK_KHO_ID": "kho-ghtk-1",
    }
    monkeypatch.setattr(cau_hinh_dong, "lay", lambda k: bang.get(k, ""))

    async def _khong_dong_bo(_hang: str) -> None:
        return None

    for mo_dun in (ship_service, nha_cung_cap):
        monkeypatch.setattr(mo_dun, "_dong_bo_cau_hinh_hang", _khong_dong_bo)
    prov = GHTKShippingProvider()
    monkeypatch.setitem(nha_cung_cap._PROVIDERS, "ghtk", prov)
    return prov


def test_d04_ghtk_phan_loai_chinh_xac_khong_ro_ket_qua_va_loi_nghiep_vu(monkeypatch):
    req = CreateWaybillRequest(
        ma_don="DH-PHAN-LOAI",
        client_order_code="REF-GHTK-01",
        khach_ten="Nguyễn Văn A",
        khach_sdt="0909111222",
        khach_dia_chi="12 Lê Lợi, Phường Bến Nghé, Quận 1, TP Hồ Chí Minh",
        items=[ShippingItem(ma="SP1", ten="Serum B5", so_luong=1, don_gia=250000, khoi_luong_gram=200)],
        tong_tien=250000,
        thu_ho_cod=250000,
    )

    # 1) Timeout -> khong_ro_ket_qua = True
    def h_timeout(r):
        raise httpx.ReadTimeout("GHTK read timeout", request=r)

    kq_to = asyncio.run(_cai_ghtk_mock(monkeypatch, h_timeout).tao_van_don(req))
    assert not kq_to.ok and kq_to.khong_ro_ket_qua is True and kq_to.client_order_code == "REF-GHTK-01"

    # 2) HTTP 502 Bad Gateway -> khong_ro_ket_qua = True
    def h_502(r):
        return httpx.Response(502, json={"success": False, "message": "Bad Gateway"})

    kq_502 = asyncio.run(_cai_ghtk_mock(monkeypatch, h_502).tao_van_don(req))
    assert not kq_502.ok and kq_502.khong_ro_ket_qua is True

    # 3) Non-JSON HTML gateway error -> khong_ro_ket_qua = True
    def h_html(r):
        return httpx.Response(200, text="<html>Gateway Timeout</html>")

    kq_html = asyncio.run(_cai_ghtk_mock(monkeypatch, h_html).tao_van_don(req))
    assert not kq_html.ok and kq_html.khong_ro_ket_qua is True

    # 4) success=True nhưng thiếu order.label -> khong_ro_ket_qua = True
    def h_thieu_nhan(r):
        return httpx.Response(200, json={"success": True, "order": {"label": ""}})

    kq_thieu = asyncio.run(_cai_ghtk_mock(monkeypatch, h_thieu_nhan).tao_van_don(req))
    assert not kq_thieu.ok and kq_thieu.khong_ro_ket_qua is True

    # 5) Lỗi nghiệp vụ xác định từ GHTK (HTTP 200, success=False) -> khong_ro_ket_qua = False (rejected)
    def h_tu_choi(r):
        return httpx.Response(200, json={"success": False, "message": "Phường/xã không tồn tại"})

    kq_rej = asyncio.run(_cai_ghtk_mock(monkeypatch, h_tu_choi).tao_van_don(req))
    assert not kq_rej.ok and kq_rej.khong_ro_ket_qua is False and "Phường/xã" in kq_rej.loi


def test_d04_ghtk_timeout_khoa_unknown_timeout_chan_tao_trung_va_doi_soat_khoi_phuc(
    csdl_kiem_thu, monkeypatch
):
    post_calls: list[dict] = []
    get_calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "POST" and request.url.path == "/services/shipment/order/":
            post_calls.append(json.loads(request.content))
            raise httpx.ReadTimeout("Timeout sau khi GHTK đã tạo vận đơn", request=request)
        if request.method == "GET" and "/services/shipment/v2/partner_id:" in request.url.path:
            get_calls.append(request.url.path)
            return httpx.Response(
                200,
                json={
                    "success": True,
                    "order": {
                        "label_id": "S1.GHTK.998877",
                        "partner_id": "DH-GHTK-TO-01",
                        "status": "2",
                        "ship_money": 28000,
                        "insurance": 1500,
                        "deliver_date": "2026-12-10",
                    },
                },
            )
        return httpx.Response(404, json={"success": False, "message": "unexpected path"})

    _cai_ghtk_mock(monkeypatch, handler)

    async def kich_ban():
        async with _moi_truong_db(csdl_kiem_thu) as pool:
            async with pool.acquire() as conn:
                await conn.execute("INSERT INTO ton_kho (ma, so_luong) VALUES ('SP-01', 50)")
                oid = await conn.fetchval(
                    """
                    INSERT INTO orders (ma_don, khach_ten, khach_sdt, khach_dia_chi, items, tong_tien, trang_thai)
                    VALUES (
                        'DH-GHTK-TO-01',
                        'Lê Thị B',
                        '0903123456',
                        '12 Lê Lợi, Phường Bến Nghé, Quận 1, TP Hồ Chí Minh',
                        '[{"ma":"SP-01","ten":"Kem chống nắng","so_luong":1,"don_gia":320000}]'::jsonb,
                        320000,
                        'da_chot'
                    )
                    RETURNING id
                    """
                )

            # Lần 1: GHTK timeout -> phải ghi `unknown_timeout`, KHÔNG được ghi `rejected`
            kq1 = await ship_service.tao_van_don_cho_don("DH-GHTK-TO-01", "ghtk")
            assert not kq1.ok and kq1.khong_ro_ket_qua is True
            assert len(post_calls) == 1
            assert post_calls[0]["order"]["id"] == "DH-GHTK-TO-01"

            async with pool.acquire() as conn:
                swr = await conn.fetchrow(
                    "SELECT provider, trang_thai, client_order_code, ma_van_don "
                    "FROM shipping_waybill_requests WHERE order_id = $1",
                    oid,
                )
                assert swr["provider"] == "ghtk"
                assert swr["trang_thai"] == "unknown_timeout"
                assert swr["client_order_code"] == "DH-GHTK-TO-01"
                assert swr["ma_van_don"] is None

            # Lần 2: Gọi tạo lại khi chưa đối soát -> BỊ CHẶN CỨNG, không phát sinh POST thứ 2
            kq2 = await ship_service.tao_van_don_cho_don("DH-GHTK-TO-01", "ghtk")
            assert not kq2.ok and kq2.khong_ro_ket_qua is True
            assert kq2.thong_tin_them.get("trang_thai_yeu_cau") == "unknown_timeout"
            assert len(post_calls) == 1

            # Đối soát tự động: tra `partner_id:DH-GHTK-TO-01`, khôi phục mã vận đơn mà không tạo mới
            async with pool.acquire() as conn:
                await conn.execute(
                    "UPDATE shipping_waybill_requests SET doi_soat_tiep_luc = now() WHERE order_id = $1",
                    oid,
                )
            dem = await doi_soat.quet_doi_soat_van_don(limit=5)
            assert dem["da_khoi_phuc"] == 1
            assert len(post_calls) == 1
            assert get_calls == ["/services/shipment/v2/partner_id:DH-GHTK-TO-01"]

            async with pool.acquire() as conn:
                don_sau = await conn.fetchrow(
                    "SELECT ma_van_don, don_vi_van_chuyen, phi_van_chuyen FROM orders WHERE id = $1",
                    oid,
                )
                swr_sau = await conn.fetchrow(
                    "SELECT trang_thai, ma_van_don FROM shipping_waybill_requests WHERE order_id = $1",
                    oid,
                )
                assert don_sau["ma_van_don"] == "S1.GHTK.998877"
                assert don_sau["don_vi_van_chuyen"] == "ghtk"
                assert int(don_sau["phi_van_chuyen"]) == 29500
                assert swr_sau["trang_thai"] == "reconciled"
                assert swr_sau["ma_van_don"] == "S1.GHTK.998877"

    asyncio.run(kich_ban())


def test_d04_ghtk_doi_soat_het_luot_chuyen_manual_required_va_giu_khoa_chong_trung(
    csdl_kiem_thu, monkeypatch
):
    post_calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "POST" and request.url.path == "/services/shipment/order/":
            body = json.loads(request.content)
            post_calls.append(body["order"]["id"])
            if len(post_calls) == 1:
                raise httpx.ReadTimeout("Timeout lần đầu", request=request)
            return httpx.Response(
                200,
                json={"success": True, "order": {"label": "S1.GHTK.555666", "fee": "22000", "status_id": 2}},
            )
        if request.method == "GET" and "/services/shipment/v2/partner_id:" in request.url.path:
            return httpx.Response(200, json={"success": False, "message": "Không tìm thấy đơn hàng"})
        return httpx.Response(404, json={"success": False})

    _cai_ghtk_mock(monkeypatch, handler)

    async def kich_ban():
        async with _moi_truong_db(csdl_kiem_thu) as pool:
            async with pool.acquire() as conn:
                await conn.execute("INSERT INTO ton_kho (ma, so_luong) VALUES ('SP-03', 50)")
                oid = await conn.fetchval(
                    """
                    INSERT INTO orders (ma_don, khach_ten, khach_sdt, khach_dia_chi, items, tong_tien, trang_thai)
                    VALUES (
                        'DH-GHTK-MAN-01',
                        'Đỗ Thị D',
                        '0905666777',
                        '12 Lê Lợi, Phường Bến Nghé, Quận 1, TP Hồ Chí Minh',
                        '[{"ma":"SP-03","ten":"Toner","so_luong":1,"don_gia":210000}]'::jsonb,
                        210000,
                        'da_chot'
                    )
                    RETURNING id
                    """
                )

            kq1 = await ship_service.tao_van_don_cho_don("DH-GHTK-MAN-01", "ghtk")
            assert not kq1.ok and kq1.khong_ro_ket_qua is True

            for _ in range(doi_soat.SO_LAN_DOI_SOAT_TOI_DA):
                async with pool.acquire() as conn:
                    await conn.execute(
                        "UPDATE shipping_waybill_requests SET doi_soat_tiep_luc = now() WHERE order_id = $1",
                        oid,
                    )
                await doi_soat.quet_doi_soat_van_don(limit=5)

            async with pool.acquire() as conn:
                swr = await conn.fetchrow(
                    "SELECT trang_thai, ly_do_chan FROM shipping_waybill_requests WHERE order_id = $1",
                    oid,
                )
                assert swr["trang_thai"] == "manual_required"
                assert "GHTK" in swr["ly_do_chan"]

            # Chưa xác nhận thủ công -> vẫn chặn cứng tạo vận đơn mới
            kq_chan = await ship_service.tao_van_don_cho_don("DH-GHTK-MAN-01", "ghtk")
            assert not kq_chan.ok and kq_chan.can_nguoi_xac_nhan is True
            assert len(post_calls) == 1

            # Nhân viên kiểm tra cổng GHTK xác nhận chưa tạo -> mở về `rejected`, cho tạo lại cùng mã tham chiếu
            xac_nhan = await doi_soat.xac_nhan_thu_cong(
                oid,
                ket_qua="chua_tao_tren_ghn",
                ghi_chu="Đã đối chiếu cổng GHTK không có DH-GHTK-MAN-01",
                actor="ql_kho",
            )
            assert xac_nhan["ok"] is True and xac_nhan["trang_thai"] == "rejected"

            kq_ok = await ship_service.tao_van_don_cho_don("DH-GHTK-MAN-01", "ghtk")
            assert kq_ok.ok and kq_ok.ma_van_don == "S1.GHTK.555666"
            assert post_calls == ["DH-GHTK-MAN-01", "DH-GHTK-MAN-01"]

    asyncio.run(kich_ban())


def test_d04_ghtk_tu_choi_nghiep_vu_luu_rejected_va_cho_phep_tao_lai_cung_client_code(
    csdl_kiem_thu, monkeypatch
):
    lan_goi = {"n": 0}
    ma_gui: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        lan_goi["n"] += 1
        body = json.loads(request.content)
        ma_gui.append(body["order"]["id"])
        if lan_goi["n"] == 1:
            return httpx.Response(200, json={"success": False, "message": "Tuyến giao tạm ngưng"})
        return httpx.Response(
            200,
            json={
                "success": True,
                "order": {"label": "S1.GHTK.222333", "fee": "25000", "insurance_fee": "0", "status_id": 2},
            },
        )

    _cai_ghtk_mock(monkeypatch, handler)

    async def kich_ban():
        async with _moi_truong_db(csdl_kiem_thu) as pool:
            async with pool.acquire() as conn:
                await conn.execute("INSERT INTO ton_kho (ma, so_luong) VALUES ('SP-02', 50)")
                oid = await conn.fetchval(
                    """
                    INSERT INTO orders (ma_don, khach_ten, khach_sdt, khach_dia_chi, items, tong_tien, trang_thai)
                    VALUES (
                        'DH-GHTK-REJ-01',
                        'Phạm Văn C',
                        '0904555666',
                        '12 Lê Lợi, Phường Bến Nghé, Quận 1, TP Hồ Chí Minh',
                        '[{"ma":"SP-02","ten":"Sữa rửa mặt","so_luong":1,"don_gia":180000}]'::jsonb,
                        180000,
                        'da_chot'
                    )
                    RETURNING id
                    """
                )

            r1 = await ship_service.tao_van_don_cho_don("DH-GHTK-REJ-01", "ghtk")
            assert not r1.ok and r1.khong_ro_ket_qua is False

            async with pool.acquire() as conn:
                st = await conn.fetchval(
                    "SELECT trang_thai FROM shipping_waybill_requests WHERE order_id = $1", oid
                )
                assert st == "rejected"

            r2 = await ship_service.tao_van_don_cho_don("DH-GHTK-REJ-01", "ghtk")
            assert r2.ok and r2.ma_van_don == "S1.GHTK.222333"
            assert ma_gui == ["DH-GHTK-REJ-01", "DH-GHTK-REJ-01"]

    asyncio.run(kich_ban())


# =====================================================================
#  3. KH-33: Phạm vi truy cập Customer 360 (`account_memberships` & `muc`)
# =====================================================================


def test_c360_siet_pham_vi_kenh_va_muc_tam_nhin_tren_moi_endpoint(csdl_kiem_thu):
    state = {"user": None}

    app = FastAPI()
    app.include_router(contacts_router)
    app.include_router(router_vo_chu)
    app.dependency_overrides[nguoi_da_dang_nhap] = lambda: state["user"]

    @app.on_event("startup")
    async def _mo():
        db._pool = await asyncpg.create_pool(csdl_kiem_thu, min_size=1, max_size=3, init=_codec)
        async with db._pool.acquire() as conn:
            await conn.execute(LUOC_DO.read_text(encoding="utf-8"))
            await apply_all(conn)

    @app.on_event("shutdown")
    async def _dong():
        if db._pool is not None:
            await db._pool.close()
            db._pool = None

    def _dung_du_lieu() -> dict[str, UUID]:
        async def _chay():
            conn = await asyncpg.connect(csdl_kiem_thu)
            await _codec(conn)
            try:
                tk_a = await conn.fetchval(
                    "INSERT INTO channel_accounts (channel, display_name, status, external_account_id) "
                    "VALUES ('zalo_oa', 'Kênh A Zalo', 'active', 'ka') RETURNING id"
                )
                tk_b = await conn.fetchval(
                    "INSERT INTO channel_accounts (channel, display_name, status, external_account_id) "
                    "VALUES ('facebook', 'Kênh B FB', 'active', 'kb') RETURNING id"
                )
                vt = await conn.fetchval("INSERT INTO vai_tro (ten) VALUES ('cskh-test') RETURNING id")
                await conn.execute(
                    "INSERT INTO vai_tro_quyen (vai_tro_id, quyen) VALUES ($1, 'hoi_thoai.tra_loi')",
                    vt,
                )

                users: dict[str, UUID] = {}
                for ma in ("nv_a1", "nv_a2", "ql_a", "nv_b1", "admin"):
                    uid = await conn.fetchval(
                        "INSERT INTO nguoi_dung (ten_dang_nhap, mat_khau_bam, ho_ten) "
                        "VALUES ($1, 'x', $1) RETURNING id",
                        ma,
                    )
                    await conn.execute(
                        "INSERT INTO nguoi_dung_vai_tro (nguoi_dung_id, vai_tro_id) VALUES ($1, $2)",
                        uid,
                        vt,
                    )
                    users[ma] = uid

                # Thành viên kênh A: nv_a1 (agent), nv_a2 (agent), ql_a (manager)
                await conn.execute(
                    "INSERT INTO account_memberships (account_id, user_id, role) VALUES "
                    "($1, $2, 'agent'), ($1, $3, 'agent'), ($1, $4, 'manager'), ($5, $6, 'agent')",
                    tk_a,
                    users["nv_a1"],
                    users["nv_a2"],
                    users["ql_a"],
                    tk_b,
                    users["nv_b1"],
                )

                nhan_id = await conn.fetchval(
                    "INSERT INTO nhan (loai, ten, mau) VALUES ('khach', 'Thân thiết', '#0f766e') RETURNING id"
                )
                await conn.execute(
                    "INSERT INTO truong_khach (ma, nhan, kieu) VALUES ('loai_da', 'Loại da', 'chu')"
                )

                async def _tao_khach(tk: UUID, ten: str, sdt: str, chu: UUID | None) -> UUID:
                    cid = await conn.fetchval(
                        "INSERT INTO contacts (display_name, phone, email, owner_user_id, profile) "
                        "VALUES ($1, $2, $3, $4, '{\"loai_da\":\"da dầu\"}'::jsonb) RETURNING id",
                        ten,
                        sdt,
                        f"{sdt}@example.com",
                        chu,
                    )
                    await conn.execute(
                        "INSERT INTO contact_points (contact_id, channel_account_id, external_user_id) "
                        "VALUES ($1, $2, $3)",
                        cid,
                        tk,
                        f"ext-{sdt}",
                    )
                    return cid

                kh_a1 = await _tao_khach(tk_a, "Khách A1 của nv_a1", "0900000001", users["nv_a1"])
                kh_a_vo_chu = await _tao_khach(tk_a, "Khách A Vô Chủ", "0900000002", None)
                kh_b1 = await _tao_khach(tk_b, "Khách B1 Kênh Khác", "0900000003", users["nv_b1"])
                kh_b_vo_chu = await _tao_khach(tk_b, "Khách B Vô Chủ", "0900000004", None)

                await conn.execute(
                    "INSERT INTO contact_notes (contact_id, body, visibility, created_by) "
                    "VALUES ($1, 'Ghi chú nội bộ kênh A', 'team', $2)",
                    kh_a1,
                    users["ql_a"],
                )
                await conn.execute(
                    "INSERT INTO events (kind, actor, ref_id, detail) "
                    "VALUES ('contact.note_added', 'ql_a', $1, '{\"visibility\":\"manager\"}'::jsonb)",
                    kh_a1,
                )

                return {
                    **users,
                    "tk_a": tk_a,
                    "tk_b": tk_b,
                    "nhan_id": nhan_id,
                    "kh_a1": kh_a1,
                    "kh_a_vo_chu": kh_a_vo_chu,
                    "kh_b1": kh_b1,
                    "kh_b_vo_chu": kh_b_vo_chu,
                }
            finally:
                await conn.close()

        return asyncio.run(_chay())

    def _dat_muc(muc: str) -> None:
        async def _chay():
            conn = await asyncpg.connect(csdl_kiem_thu)
            await _codec(conn)
            try:
                await conn.execute(
                    "INSERT INTO cau_hinh_agent (khoa, gia_tri) VALUES ($1, $2) "
                    "ON CONFLICT (khoa) DO UPDATE SET gia_tri = $2",
                    pham_vi.KHOA_CAU_HINH,
                    muc,
                )
            finally:
                await conn.close()

        asyncio.run(_chay())

    with TestClient(app) as client:
        ids = _dung_du_lieu()

        # --- A. Người dùng kênh A (`nv_a2`, có đủ quyền thao tác nhưng KHÔNG có `khach.xem_tat_ca`) ---
        state["user"] = nguoi_thu(
            "khach.doc",
            "khach.sua",
            "khach.giao",
            "khach.gop",
            "khach.xoa",
            id=ids["nv_a2"],
            ten="nv_a2",
        )

        # 1. Danh sách khách & khách vô chủ CHỈ trả kênh A, không rò rỉ kênh B
        ds = client.get("/api/contacts").json()
        assert {x["id"] for x in ds} == {str(ids["kh_a1"]), str(ids["kh_a_vo_chu"])}
        vo_chu = client.get("/api/khach-vo-chu").json()
        assert vo_chu["so"] == 1
        assert [x["id"] for x in vo_chu["khach"]] == [str(ids["kh_a_vo_chu"])]

        # 2. Mọi truy cập chi tiết / lịch sử / nhãn / trường / giao khách sang kênh B đều bị chặn!
        kb = ids["kh_b1"]
        assert client.get(f"/api/contacts/{kb}").status_code == 404
        assert client.get(f"/api/contacts/{kb}/lich-su").status_code == 404
        assert client.get(f"/api/contacts/{kb}/chu-so-huu/lich-su").status_code == 404
        assert client.post(f"/api/contacts/{kb}/nhan", json={"nhan_id": str(ids["nhan_id"])}).status_code == 404
        assert client.delete(f"/api/contacts/{kb}/nhan/{ids['nhan_id']}").status_code == 404
        assert client.put(f"/api/contacts/{kb}/truong", json={"gia_tri": {"loai_da": "da khô"}}).status_code == 404
        assert client.put(
            f"/api/contacts/{kb}/chu-so-huu",
            json={"owner_user_id": str(ids["nv_a2"]), "ly_do": "cố chiếm khách kênh B"},
        ).status_code == 404
        assert client.delete(
            f"/api/contacts/{kb}/chu-so-huu", params={"ly_do": "cố thu hồi khách kênh B"}
        ).status_code == 404
        # Giao hàng loạt trộn 1 khách kênh A + 1 khách kênh B -> chặn 404 toàn bộ, không giao nửa vời
        assert client.put(
            "/api/contacts/chu-so-huu/hang-loat",
            json={
                "contact_ids": [str(ids["kh_a_vo_chu"]), str(ids["kh_b_vo_chu"])],
                "owner_user_id": str(ids["nv_a2"]),
                "ly_do": "trộn kênh trái phép",
            },
        ).status_code == 404
        assert client.get("/api/khach-vo-chu").json()["so"] == 1
        assert client.post(f"/api/contacts/{kb}/tags", json={"tag": "Thân thiết"}).status_code == 403
        # WP-CM-04 (QD-04): /notes dùng chung chốt phạm vi kênh `_chan_neu_khong_thay` như /nhan & /truong
        # -> trả 404 khi ngoài phạm vi kênh để không xác nhận sự tồn tại của UUID khách ngoài quyền truy cập.
        assert client.post(f"/api/contacts/{kb}/notes", json={"body": "ghi chú", "visibility": "team"}).status_code == 404
        assert client.put(
            f"/api/contacts/{kb}/consents/marketing", json={"status": "granted", "source": "chat"}
        ).status_code == 403
        assert client.post(
            f"/api/contacts/{kb}/retention-jobs",
            json={"kind": "delete", "reason": "xoá thử", "dry_run": True},
        ).status_code == 403

        # 3. Sự kiện ghi chú `visibility=manager` trong `/lich-su` không lộ cho agent thường (`can_view_pii=False`)
        ls_a1 = client.get(f"/api/contacts/{ids['kh_a1']}/lich-su")
        assert ls_a1.status_code == 200
        assert all("Quản lý" not in sk["mo_ta"] for sk in ls_a1.json()["su_kien"])

        # --- B. Kiểm tra các mức tầm nhìn phụ trách (`chi_doc`, `an_noi_dung`, `an`) trong cùng kênh A ---
        _dat_muc("chi_doc")
        assert client.get(f"/api/contacts/{ids['kh_a1']}").status_code == 200
        # Khách của `nv_a1` -> `nv_a2` bị chặn sửa (403), nhưng vẫn sửa được khách vô chủ của kênh A!
        assert client.post(
            f"/api/contacts/{ids['kh_a1']}/nhan", json={"nhan_id": str(ids["nhan_id"])}
        ).status_code == 403
        assert client.put(
            f"/api/contacts/{ids['kh_a1']}/truong", json={"gia_tri": {"loai_da": "da khô"}}
        ).status_code == 403
        assert client.put(
            f"/api/contacts/{ids['kh_a_vo_chu']}/truong", json={"gia_tri": {"loai_da": "da hỗn hợp"}}
        ).status_code == 200

        _dat_muc("an_noi_dung")
        ct_an_nd = client.get(f"/api/contacts/{ids['kh_a1']}").json()
        assert ct_an_nd["an_noi_dung"] is True
        assert ct_an_nd["pii_masked"] is True
        assert ct_an_nd["profile"] == {}
        assert ct_an_nd["notes"] == []
        assert client.put(
            f"/api/contacts/{ids['kh_a1']}/truong", json={"gia_tri": {"loai_da": "da khô"}}
        ).status_code == 403

        _dat_muc("an")
        assert client.get(f"/api/contacts/{ids['kh_a1']}").status_code == 404
        assert client.get(f"/api/contacts/{ids['kh_a1']}/lich-su").status_code == 404
        assert client.get(f"/api/contacts/{ids['kh_a1']}/chu-so-huu/lich-su").status_code == 404
        assert client.post(
            f"/api/contacts/{ids['kh_a1']}/nhan", json={"nhan_id": str(ids["nhan_id"])}
        ).status_code == 404
        assert client.put(
            f"/api/contacts/{ids['kh_a1']}/truong", json={"gia_tri": {"loai_da": "da khô"}}
        ).status_code == 404

        # --- C. Hợp lệ: giao khách trong phạm vi kênh A thành công; Quản trị (`khach.xem_tat_ca`) thấy cả 2 kênh ---
        r_giao_ok = client.put(
            f"/api/contacts/{ids['kh_a_vo_chu']}/chu-so-huu",
            json={"owner_user_id": str(ids["nv_a2"]), "ly_do": "Nhận khách ca sáng kênh A"},
        )
        assert r_giao_ok.status_code == 200

        state["user"] = nguoi_thu(
            "khach.doc",
            "khach.sua",
            "khach.giao",
            "khach.xem_tat_ca",
            id=ids["admin"],
            ten="admin",
        )
        assert client.get(f"/api/contacts/{ids['kh_b1']}").status_code == 200
        vo_chu_admin = client.get("/api/khach-vo-chu").json()
        assert vo_chu_admin["so"] == 1
        assert [x["id"] for x in vo_chu_admin["khach"]] == [str(ids["kh_b_vo_chu"])]
