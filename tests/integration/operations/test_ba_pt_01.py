"""
Kiểm thử BA-PT-01 — Tổ chức lại module Phân tích 4 tab & chuẩn hóa số liệu:
  1. Chi phí AI hợp nhất vào `/api/phan-tich` theo giờ Việt Nam (`Asia/Ho_Chi_Minh`),
     không lệch ngày UTC (ví dụ 26/11–02/12 không lọt 25/11), xếp hạng top hội thoại
     theo chi phí trong kỳ (không lấy `conversations.cost_usd` trọn đời), loại `phong_thu`;
     `/api/cost` vá phân quyền `account_memberships`, giờ VN và loại `phong_thu`.
  2. Hiệu quả bán hàng (`ban_hang`): trạng thái hiện tại của tập đơn tạo trong kỳ,
     tổng giá trị đơn không hủy, số tiền đã thu ghi nhận (`da_thu_luc`), tỷ lệ chuyển đổi
     (`≤ 100%`), sản phẩm được đặt nhiều nhất, bán hàng theo kênh, kiểm soát chặt đơn
     không gắn hội thoại và hội thoại không gắn tài khoản kênh.
  3. Đồng bộ bảng Hiệu suất nhân viên và file Excel `/api/bao-cao/nhan-vien.xlsx`
     về công thức, khoảng thời gian, bộ lọc và `account_memberships`.
  4. Chuẩn hóa `ty_le_xu_ly ≤ 100%`, `SUM(theo_ngay.vi_pham) == sla.vi_pham_tat_ca`
     (gồm `sla_chuyen_giao`), tách `ty_le_chuyen_giao_thuc_te` (theo hội thoại duy nhất)
     và `ty_le_can_nguoi`, tách grounding `co_can_cu / khong_can_cu / chua_danh_gia`,
     trả `None` (`"—"`) khi mẫu số bằng 0.
  5. Giao diện 4 tab dùng chung thanh công cụ + Popover Bộ lọc + 3 hàm SVG biểu đồ,
     bỏ gọi `loadCost()` khỏi vòng làm mới 6 giây.
"""
from __future__ import annotations

import asyncio
import io
import json
import re
import shutil
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import UUID

import asyncpg
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from openpyxl import load_workbook

from tests.conftest import nguoi_thu

ROOT = Path(__file__).resolve().parents[3]
LUOC_DO = ROOT / "agent" / "schema.sql"
# UTC+7 cố định: máy Windows không có tzdata (xem test_khong_dung_zoneinfo)
VN_TZ = timezone(timedelta(hours=7))

QT = UUID("00000000-0000-0000-0000-000000000001")
NV_A = UUID("00000000-0000-0000-0000-0000000000a1")
NV_B = UUID("00000000-0000-0000-0000-0000000000b1")


def _app_pt(url: str, nguoi: dict) -> FastAPI:
    from agent import db
    from agent.api.operations.bao_cao_nhan_vien import router as r_bc
    from agent.api.operations.phan_tich import router as r_pt
    from agent.api.routes import nguoi_da_dang_nhap
    from agent.api.operations.tong_quan import router as r_tq
    from agent.migrations.runner import apply_all

    app = FastAPI()
    app.include_router(r_pt)
    app.include_router(r_bc)
    app.include_router(r_tq)
    app.dependency_overrides[nguoi_da_dang_nhap] = lambda: nguoi

    async def _codec(conn):
        await conn.set_type_codec("jsonb", encoder=json.dumps, decoder=json.loads, schema="pg_catalog")

    @app.on_event("startup")
    async def _mo():
        db._pool = await asyncpg.create_pool(url, min_size=1, max_size=3, init=_codec)
        async with db._pool.acquire() as conn:
            await conn.execute(LUOC_DO.read_text(encoding="utf-8"))
            await apply_all(conn)

    @app.on_event("shutdown")
    async def _dong():
        if db._pool is not None:
            await db._pool.close()
            db._pool = None

    return app


def _dung_du_lieu_ba_pt_01(url: str) -> dict:
    async def chay():
        conn = await asyncpg.connect(url)
        await conn.set_type_codec("jsonb", encoder=json.dumps, decoder=json.loads, schema="pg_catalog")
        try:
            for uid, ten in ((QT, "qt"), (NV_A, "nva"), (NV_B, "nvb")):
                await conn.execute(
                    "INSERT INTO nguoi_dung (id, ten_dang_nhap, mat_khau_bam, ho_ten) "
                    "VALUES ($1, $2, 'x', $3)", uid, ten, ten.upper()
                )
            hs = await conn.fetchval("INSERT INTO agent_ho_so (ten) VALUES ('Tư vấn da') RETURNING id")
            tk_a = await conn.fetchval(
                "INSERT INTO channel_accounts (channel, display_name, status, external_account_id, agent_ho_so_id) "
                "VALUES ('facebook', 'Page Mỹ Phẩm A', 'active', 'fb-a', $1) RETURNING id", hs
            )
            tk_b = await conn.fetchval(
                "INSERT INTO channel_accounts (channel, display_name, status, external_account_id) "
                "VALUES ('zalo_oa', 'Zalo OA B', 'active', 'zl-b') RETURNING id"
            )
            tk_chua_giao = await conn.fetchval(
                "INSERT INTO channel_accounts (channel, display_name, status, external_account_id) "
                "VALUES ('webchat', 'Web Chưa Gán Nhân Viên', 'active', 'web-0') RETURNING id"
            )
            await conn.execute(
                "INSERT INTO account_memberships (account_id, user_id) VALUES ($1, $2)", tk_a, NV_A
            )

            async def tao_ht(tk, kenh, nen_tang, ext, tao_luc, cost_tron_doi=0.0):
                kh = await conn.fetchval("INSERT INTO contacts (display_name, first_seen) VALUES ($1, $2) RETURNING id", ext, tao_luc)
                cp_id = None
                if tk is not None:
                    cp_id = await conn.fetchval(
                        "INSERT INTO contact_points (contact_id, channel_account_id, external_user_id) "
                        "VALUES ($1, $2, $3) RETURNING id", kh, tk, ext
                    )
                cid = await conn.fetchval(
                    "INSERT INTO conversations (account_id, channel, nen_tang, external_id, customer_ref, "
                    "customer_name, contact_id, contact_point_id, cost_usd, created_at, updated_at) "
                    "VALUES ($1, $2, $3, $4, $4, $4, $5, $6, $7, $8, $8) RETURNING id",
                    tk, kenh, nen_tang, ext, kh, cp_id, cost_tron_doi, tao_luc
                )
                return cid

            # Mốc giờ nhạy cảm múi giờ:
            # - 25/11/2026 23:30 giờ VN (ngoài kỳ 26/11–02/12)
            # - 26/11/2026 01:30 giờ VN (= 25/11 18:30 UTC — phải tính vào 26/11, KHÔNG được lọt sang 25/11!)
            t_truoc = datetime(2026, 11, 25, 23, 30, tzinfo=VN_TZ)
            t_dau_ky = datetime(2026, 11, 26, 1, 30, tzinfo=VN_TZ)
            t_giua_ky = datetime(2026, 11, 28, 10, 0, tzinfo=VN_TZ)

            # c_cu: tạo trước kỳ, có cost trọn đời rất cao ($9.50) nhưng trong kỳ chỉ tốn $0.01;
            # đồng thời được auto-resolve trong kỳ dù KHÔNG có tin nhắn nào -> kiểm chứng ty_le_xu_ly <= 100%
            # và top chi phí không dùng cost trọn đời.
            c_cu_idle = await tao_ht(tk_a, "facebook", "facebook", "KhachCuIdle", t_truoc, cost_tron_doi=5.0)
            await conn.execute(
                "INSERT INTO events (kind, actor, ref_id, detail, created_at) "
                "VALUES ('conversation.resolved', 'worker', $1, $2, $3)",
                c_cu_idle, {"tu_dong": "true"}, t_giua_ky
            )

            c_a1 = await tao_ht(tk_a, "facebook", "facebook", "KhachA1", t_truoc, cost_tron_doi=9.5)
            # Tin trước kỳ (25/11 23:30 VN) tốn $9.00 — KHÔNG được lọt vào kỳ 26/11–02/12
            await conn.execute(
                "INSERT INTO messages (conversation_id, role, direction, delivery_status, content, model, "
                "grounded, cost_usd, tokens_in, tokens_out, cache_read, created_at) "
                "VALUES ($1, 'agent', 'outbound', 'sent', 'cũ', 'gemini-pro', true, 9.0, 1000, 200, 500, $2)",
                c_a1, t_truoc
            )
            # Tin đầu kỳ lúc 01:30 sáng 26/11 giờ VN (tức 18:30 ngày 25/11 UTC): $0.02, grounded=NULL (chưa đánh giá)
            await conn.execute(
                "INSERT INTO messages (conversation_id, role, direction, content, created_at) "
                "VALUES ($1, 'customer', 'inbound', 'hỏi kem dưỡng', $2)",
                c_a1, t_dau_ky
            )
            await conn.execute(
                "INSERT INTO messages (conversation_id, role, direction, delivery_status, content, model, "
                "grounded, cost_usd, tokens_in, tokens_out, cache_read, latency_ms, created_at) "
                "VALUES ($1, 'agent', 'outbound', 'sent', 'tư vấn', 'gemini-flash', NULL, 0.02, 500, 100, 250, 800, $2)",
                c_a1, t_dau_ky
            )
            await conn.execute(
                "INSERT INTO events (kind, actor, ref_id, detail, created_at) "
                "VALUES ('conversation.resolved', 'agent', $1, '{}'::jsonb, $2)",
                c_a1, t_giua_ky
            )

            # c_a2: tạo trong kỳ, tốn $0.15 trong kỳ (cao nhất trong kỳ dù cost_usd trọn đời thấp hơn c_a1),
            # có 3 sự kiện conversation.escalated trùng nhau -> chỉ được đếm 1 hội thoại chuyển giao thực tế!
            c_a2 = await tao_ht(tk_a, "facebook", "facebook", "KhachA2", t_giua_ky, cost_tron_doi=0.15)
            await conn.execute(
                "INSERT INTO messages (conversation_id, role, direction, content, created_at) "
                "VALUES ($1, 'customer', 'inbound', 'cần gặp nhân viên', $2)",
                c_a2, t_giua_ky
            )
            await conn.execute(
                "INSERT INTO messages (conversation_id, role, direction, delivery_status, content, model, "
                "grounded, cost_usd, tokens_in, tokens_out, cache_read, latency_ms, created_at) "
                "VALUES ($1, 'agent', 'outbound', 'sent', 'chuyển người', 'gemini-pro', false, 0.15, 1500, 300, 500, 1200, $2)",
                c_a2, t_giua_ky
            )
            for phut in (1, 2, 3):
                await conn.execute(
                    "INSERT INTO events (kind, actor, ref_id, detail, created_at) "
                    "VALUES ('conversation.escalated', 'agent', $1, '{}'::jsonb, $2)",
                    c_a2, datetime(2026, 11, 28, 10, phut, tzinfo=VN_TZ)
                )
            # Giao cho NV_A, NV_A nhắn tin và chốt đơn; có 1 vi phạm SLA sau chuyển giao (`sla_chuyen_giao`)
            await conn.execute(
                "INSERT INTO conversation_assignments (conversation_id, assigned_user_id, source, reason, started_at) "
                "VALUES ($1, $2, 'manual', 'kt', $3)",
                c_a2, NV_A, datetime(2026, 11, 28, 10, 5, tzinfo=VN_TZ)
            )
            await conn.execute(
                "INSERT INTO messages (conversation_id, role, direction, delivery_status, content, gui_boi, created_at) "
                "VALUES ($1, 'staff', 'outbound', 'sent', 'em hỗ trợ chị ạ', $2, $3)",
                c_a2, NV_A, datetime(2026, 11, 28, 10, 25, tzinfo=VN_TZ)
            )
            await conn.execute(
                "INSERT INTO sla_chuyen_giao (conversation_id, lan, bat_dau, due_at, vi_pham_luc, phan_hoi_luc, "
                "phan_hoi_boi, ket_thuc_luc, ket_thuc_ly_do, ket_qua) "
                "VALUES ($1, 1, $2, $3, $4, $5, $6, $5, 'phan_hoi', 'tre')",
                c_a2,
                datetime(2026, 11, 28, 10, 1, tzinfo=VN_TZ),
                datetime(2026, 11, 28, 10, 11, tzinfo=VN_TZ),
                datetime(2026, 11, 28, 10, 12, tzinfo=VN_TZ),
                datetime(2026, 11, 28, 10, 25, tzinfo=VN_TZ),
                NV_A,
            )

            # Hội thoại kênh B (NV_A không có quyền xem) + hội thoại chưa gắn tài khoản kênh + hội thoại phòng thử
            c_b1 = await tao_ht(tk_b, "zalo_oa", "zalo_oa", "KhachB1", t_giua_ky, cost_tron_doi=0.50)
            await conn.execute(
                "INSERT INTO messages (conversation_id, role, direction, delivery_status, content, model, "
                "grounded, cost_usd, tokens_in, tokens_out, created_at) "
                "VALUES ($1, 'agent', 'outbound', 'sent', 'chào B', 'gemini-pro', true, 0.50, 800, 100, $2)",
                c_b1, t_giua_ky
            )
            await conn.execute(
                "INSERT INTO conversation_assignments (conversation_id, assigned_user_id, source, reason, started_at) "
                "VALUES ($1, $2, 'manual', 'kt', $3)", c_b1, NV_B, t_giua_ky
            )
            await conn.execute(
                "INSERT INTO messages (conversation_id, role, direction, delivery_status, content, gui_boi, created_at) "
                "VALUES ($1, 'staff', 'outbound', 'sent', 'chào anh', $2, $3)",
                c_b1, NV_B, datetime(2026, 11, 28, 10, 6, tzinfo=VN_TZ)
            )

            c_mo_coi = await tao_ht(tk_chua_giao, "webchat", "webchat", "KhachKhongTK", t_giua_ky, cost_tron_doi=0.10)
            await conn.execute(
                "INSERT INTO messages (conversation_id, role, direction, content, created_at) "
                "VALUES ($1, 'customer', 'inbound', 'tin không gắn tk', $2)",
                c_mo_coi, t_giua_ky
            )

            c_phong_thu = await tao_ht(tk_a, "phong_thu", "phong_thu", "PhongThu", t_giua_ky, cost_tron_doi=2.0)
            await conn.execute(
                "INSERT INTO messages (conversation_id, role, direction, delivery_status, content, model, cost_usd, created_at) "
                "VALUES ($1, 'agent', 'outbound', 'sent', 'thử nghiệm', 'gemini-pro', 2.0, $2)",
                c_phong_thu, t_giua_ky
            )

            # Đơn hàng:
            # 1) Đơn giao thành công gắn c_a2 (tạo trong kỳ, có thu tiền ghi nhận trong kỳ)
            items_1 = [
                {"ma": "SRM-01", "ten": "Sữa rửa mặt dịu nhẹ", "don_gia": 200000, "so_luong": 2, "thanh_tien": 400000},
                {"ma": "KCN-02", "ten": "Kem chống nắng", "don_gia": 300000, "so_luong": 1, "thanh_tien": 300000},
            ]
            await conn.execute(
                "INSERT INTO orders (ma_don, conversation_id, channel, khach_ten, khach_sdt, khach_dia_chi, "
                "items, tong_tien, trang_thai, trang_thai_giao_hang, so_tien_da_thu, da_thu_luc, created_at) "
                "VALUES ('DH-A2', $1, 'facebook', 'KhachA2', '0901111111', 'Q1', $2::jsonb, 700000, "
                "'da_chot', 'delivered', 700000, $3, $3)",
                c_a2, items_1, datetime(2026, 11, 28, 11, 0, tzinfo=VN_TZ)
            )
            # 2) Đơn bị hủy gắn c_a1 (không được tính vào tổng giá trị không hủy hay sản phẩm đặt nhiều)
            await conn.execute(
                "INSERT INTO orders (ma_don, conversation_id, channel, khach_ten, khach_sdt, khach_dia_chi, "
                "items, tong_tien, trang_thai, so_tien_da_thu, da_thu_luc, created_at) "
                "VALUES ('DH-HUY', $1, 'facebook', 'KhachA1', '0902222222', 'Q3', $2::jsonb, 500000, "
                "'da_huy', 500000, $3, $3)",
                c_a1, [{"ma": "HUY-99", "ten": "Mặt nạ hủy", "so_luong": 10, "thanh_tien": 500000}],
                datetime(2026, 11, 28, 12, 0, tzinfo=VN_TZ)
            )
            # 3) Đơn tạo ngoài hội thoại (`conversation_id IS NULL`) — nhân viên thường KHÔNG được xem,
            #    và khi admin lọc theo `account_id` / `nhan_vien` / `ho_so` thì không bị gán sai!
            await conn.execute(
                "INSERT INTO orders (ma_don, conversation_id, channel, khach_ten, khach_sdt, khach_dia_chi, "
                "items, tong_tien, trang_thai, created_at) "
                "VALUES ('DH-NGOAI', NULL, 'facebook', 'KhachLe', '0903333333', 'Q7', $1::jsonb, 250000, "
                "'cho_duyet', $2)",
                [{"ma": "SRM-01", "ten": "Sữa rửa mặt dịu nhẹ", "so_luong": 1, "thanh_tien": 250000}],
                datetime(2026, 11, 29, 9, 0, tzinfo=VN_TZ)
            )
            return {
                "hs": str(hs), "tk_a": str(tk_a), "tk_b": str(tk_b),
                "c_a1": str(c_a1), "c_a2": str(c_a2), "c_b1": str(c_b1),
            }
        finally:
            await conn.close()

    return asyncio.run(chay())


def test_ba_pt_01_mui_gio_chi_phi_cong_thuc_va_ban_hang(csdl_kiem_thu):
    qt = nguoi_thu("bao_cao.doc", "hoi_thoai.xem_tat_ca", "hoi_thoai.doc", id=str(QT), ten="qt")
    with TestClient(_app_pt(csdl_kiem_thu, qt)) as k:
        d = _dung_du_lieu_ba_pt_01(csdl_kiem_thu)
        r = k.get("/api/phan-tich?tu=2026-11-26&den=2026-12-02")
        assert r.status_code == 200, r.text
        o = r.json()

        # 1. Múi giờ VN & Chi phí AI hợp nhất: không có ngày 25/11/2026, không tính phong_thu ($2.00) hay tin trước kỳ ($9.00)
        cp = o["chi_phi_ai"]
        ngay_ds = [x["ngay"] for x in cp["theo_ngay"]]
        assert "2026-11-25" not in ngay_ds and ngay_ds[0] == "2026-11-26" and ngay_ds[-1] == "2026-12-02"
        ngay_26 = next(x for x in cp["theo_ngay"] if x["ngay"] == "2026-11-26")
        assert ngay_26["chi_phi_usd"] == 0.02 and ngay_26["so_tin"] == 1
        # Tổng chi phí AI trong kỳ = 0.02 (c_a1) + 0.15 (c_a2) + 0.50 (c_b1) = 0.67
        assert cp["tong"]["chi_phi_usd"] == 0.67
        # Top hội thoại xếp theo chi phí TRONG KỲ: c_b1 ($0.50) > c_a2 ($0.15) > c_a1 ($0.02, dù trọn đời $9.50)
        top_ids = [(x["id"], x["chi_phi_usd"]) for x in cp["hoi_thoai_chi_phi_cao"]]
        assert top_ids == [(d["c_b1"], 0.5), (d["c_a2"], 0.15), (d["c_a1"], 0.02)]

        # 2. Tỷ lệ xử lý <= 100% (c_cu_idle đóng tự động nhưng không hoạt động nên không làm vọt tử số)
        ht = o["hoi_thoai"]
        assert ht["hoat_dong"] == 4  # c_a1, c_a2, c_b1, c_mo_coi
        assert ht["hoi_thoai_giai_quyet"] == 2  # c_cu_idle + c_a1
        assert ht["hoi_thoai_giai_quyet_hoat_dong"] == 1  # chỉ c_a1
        assert ht["ty_le_xu_ly"] == 0.25

        # 3. Đối soát vi phạm SLA theo ngày == vi_pham_tat_ca (gồm sla_chuyen_giao)
        assert o["sla"]["vi_pham_tat_ca"] == 1
        assert sum(x["vi_pham"] for x in o["theo_ngay"]) == o["sla"]["vi_pham_tat_ca"] == 1

        # 4. Chuyển giao thực tế theo hội thoại duy nhất (3 sự kiện trên c_a2 chỉ đếm 1) & tách grounding NULL
        ai_hs = next(x for x in o["ai"] if x["ho_so"] == d["hs"])
        assert ai_hs["hoi_thoai"] == 2 and ai_hs["ai_tu_chuyen"] == 1
        assert ai_hs["ty_le_chuyen_giao_thuc_te"] == 0.5
        # c_a1 grounded=NULL (chưa đánh giá), c_a2 grounded=False (không căn cứ) -> không gộp NULL vào không căn cứ
        assert (ai_hs["co_can_cu"], ai_hs["khong_can_cu"], ai_hs["chua_danh_gia"]) == (0, 1, 1)
        assert ai_hs["ty_le_khong_can_cu"] == 0.5 and ai_hs["ty_le_chua_danh_gia"] == 0.5

        # 5. Hiệu quả bán hàng: trạng thái hiện tại tập đơn tạo trong kỳ, loại đơn hủy khỏi GMV & Top SKU
        bh = o["ban_hang"]
        assert (bh["tong_don"], bh["khong_huy"], bh["da_giao"], bh["da_huy"]) == (3, 2, 1, 1)
        assert bh["gia_tri_khong_huy"] == 950000  # 700k (DH-A2) + 250k (DH-NGOAI)
        assert bh["so_tien_da_thu_ghi_nhan"] == 700000 and bh["so_don_ghi_nhan_thu"] == 1
        assert bh["hoi_thoai_co_don"] == 1 and bh["ty_le_chuyen_doi"] == 0.25
        assert sum(x["so_don"] for x in bh["theo_trang_thai"]) == bh["tong_don"]
        sp_ma = {x["ma"]: x for x in bh["san_pham_dat_nhieu"]}
        assert "HUY-99" not in sp_ma
        assert sp_ma["SRM-01"]["so_luong"] == 3 and sp_ma["SRM-01"]["so_don"] == 2

        # Khi lọc theo account_id: đơn ngoài hội thoại KHÔNG bị gán sai, có ghi nhận don_ngoai_hoi_thoai_bi_loc
        o_loc = k.get(f"/api/phan-tich?tu=2026-11-26&den=2026-12-02&account_id={d['tk_a']}").json()
        assert o_loc["ban_hang"]["tong_don"] == 2
        assert o_loc["ban_hang"]["don_ngoai_hoi_thoai_bi_loc"] == 1

        # 6. Khoảng rỗng (không có dữ liệu): mọi tỷ lệ trả None (không trả 0%)
        o_rong = k.get("/api/phan-tich?tu=2025-01-01&den=2025-01-03").json()
        assert o_rong["hoi_thoai"]["ty_le_xu_ly"] is None
        assert o_rong["ban_hang"]["ty_le_chuyen_doi"] is None
        assert o_rong["ai_tong"]["ty_le_chuyen_giao_thuc_te"] is None
        assert o_rong["ai_tong"]["tu_dong_hoa"] is None
        assert o_rong["chi_phi_ai"]["tong"]["trung_binh_moi_tin_usd"] is None
        assert o_rong["chi_phi_ai"]["tong"]["ty_le_cache"] is None


def test_ba_pt_01_phan_quyen_chat_va_dong_bo_excel_cost(csdl_kiem_thu):
    """
    Nhân viên chỉ thuộc kênh A (`NV_A`, không có `hoi_thoai.xem_tat_ca`):
      - Không thấy kênh B, không thấy hội thoại `account_id IS NULL`, không thấy đơn `conversation_id IS NULL`,
        không thấy dữ liệu `phong_thu`.
      - `/api/phan-tich`, `/api/bao-cao/nhan-vien`, `/api/bao-cao/nhan-vien.xlsx` và `/api/cost`
        đều thực thi cùng phạm vi phân quyền và bộ lọc.
    """
    nv_a = nguoi_thu("bao_cao.doc", id=str(NV_A), ten="nva")
    with TestClient(_app_pt(csdl_kiem_thu, nv_a)) as k:
        d = _dung_du_lieu_ba_pt_01(csdl_kiem_thu)
        o = k.get("/api/phan-tich?tu=2026-11-26&den=2026-12-02").json()

        # Không lộ hội thoại chưa gắn tài khoản (`c_mo_coi`) hay kênh B (`c_b1`)
        assert o["hoi_thoai"]["hoat_dong"] == 2  # chỉ c_a1 và c_a2
        assert all(x["account_id"] == d["tk_a"] for x in o["theo_kenh"])

        # Không lộ đơn ngoài hội thoại (`DH-NGOAI`) cho nhân viên thường
        assert o["ban_hang"]["tong_don"] == 2  # chỉ DH-A2 và DH-HUY
        assert o["ban_hang"]["don_ngoai_hoi_thoai"] == 0
        assert o["ban_hang"]["gia_tri_khong_huy"] == 700000

        # Chi phí AI chỉ gồm kênh A ($0.02 + $0.15 = $0.17), không lộ kênh B ($0.50) hay phong_thu ($2.00)
        assert o["chi_phi_ai"]["tong"]["chi_phi_usd"] == 0.17

        # Đồng bộ bảng nhân viên giữa /api/phan-tich, /api/bao-cao/nhan-vien và file Excel
        qs = f"tu=2026-11-26&den=2026-12-02&account_id={d['tk_a']}"
        pt_nv = {x["ten_dang_nhap"]: x for x in k.get(f"/api/phan-tich?{qs}").json()["nhan_vien"]}
        bc_nv = {x["ten_dang_nhap"]: x for x in k.get(f"/api/bao-cao/nhan-vien?{qs}").json()["nhan_vien"]}
        assert pt_nv == bc_nv
        assert pt_nv["nva"]["hoi_thoai"] == 1 and pt_nv["nva"]["don"] == 1
        # Kênh B của NV_B không được tính trong phạm vi của NV_A
        assert pt_nv["nvb"]["hoi_thoai"] == 0 and pt_nv["nvb"]["tin_gui"] == 0

        rx = k.get(f"/api/bao-cao/nhan-vien.xlsx?{qs}")
        assert rx.status_code == 200
        ws = load_workbook(io.BytesIO(rx.content)).active
        dau = [c.value for c in ws[3]]
        excel_nv = {row[1]: dict(zip(dau, row, strict=True)) for row in ws.iter_rows(min_row=4, values_only=True)}
        assert excel_nv["nva"]["Hội thoại được giao"] == pt_nv["nva"]["hoi_thoai"] == 1
        assert excel_nv["nva"]["Đơn từ hội thoại được giao"] == pt_nv["nva"]["don"] == 1
        assert excel_nv["nvb"]["Tin đã gửi"] == 0

        # /api/cost vá phân quyền: chỉ trả dữ liệu thuộc kênh được giao, loại phong_thu
        cost = k.get("/api/cost?ngay=365").json()
        assert all(x["id"] != d["c_b1"] for x in cost["hoi_thoai_dat_nhat"])


def test_ba_pt_01_doi_soat_nhom_zalo_chua_gan_contact_khong_don_va_mau_so_0(csdl_kiem_thu):
    """
    Tái hiện kịch bản thực tế 01/12/2026–02/12/2026 trên `kiemthu`:
      - 2 hội thoại có hoạt động (1 nhóm Zalo 90 tin nhận + 1 hội thoại chưa gắn contact 1 tin nhận = 91 tin nhận),
      - 0 khách hàng cá nhân (`khach.tong == 0`, không ép bằng `hoat_dong = 2`),
      - 0 đơn hàng (`ty_le_chuyen_doi == 0.0` -> `"0%"`, KHÔNG trả `None` / `"—"`),
      - mẫu số = 0 (`ai_ht == 0`, `sla == 0`, `tokens == 0`) trả `None` (`"—"`),
      - đối soát chặt KPI == Biểu đồ (`theo_ngay`) == Bảng (`theo_kenh`, `tin_nhan`) theo cùng định nghĩa.
    """
    async def dung_kich_ban():
        conn = await asyncpg.connect(csdl_kiem_thu)
        await conn.set_type_codec("jsonb", encoder=json.dumps, decoder=json.loads, schema="pg_catalog")
        try:
            await conn.execute(
                "INSERT INTO nguoi_dung (id, ten_dang_nhap, mat_khau_bam, ho_ten) "
                "VALUES ($1, 'qt_ds', 'x', 'Quản trị') ON CONFLICT DO NOTHING", QT
            )
            tk_zl = await conn.fetchval(
                "INSERT INTO channel_accounts (channel, display_name, status, external_account_id) "
                "VALUES ('zalo_personal', 'Zalo Cá Nhân Shop', 'active', 'zl-ds-1') RETURNING id"
            )
            tk_fb = await conn.fetchval(
                "INSERT INTO channel_accounts (channel, display_name, status, external_account_id) "
                "VALUES ('facebook', 'Fanpage Shop', 'active', 'fb-ds-1') RETURNING id"
            )
            t_01 = datetime(2026, 12, 1, 9, 0, tzinfo=VN_TZ)
            t_02 = datetime(2026, 12, 2, 14, 0, tzinfo=VN_TZ)

            # 1) Hội thoại nhóm Zalo: thread_type=1 + contact nhóm (`group:`), 90 tin nhận trải qua 01/12 và 02/12
            kh_nhom = await conn.fetchval(
                "INSERT INTO contacts (display_name, first_seen) VALUES ('Nhóm Sỉ Zalo', $1) RETURNING id", t_01
            )
            cp_nhom = await conn.fetchval(
                "INSERT INTO contact_points (contact_id, channel_account_id, external_user_id, metadata) "
                "VALUES ($1, $2, 'group:zalo-si-01', $3) RETURNING id",
                kh_nhom, tk_zl, {"channel": "zalo_personal", "loai": "nhom"},
            )
            c_nhom = await conn.fetchval(
                "INSERT INTO conversations (account_id, channel, nen_tang, external_id, customer_ref, "
                "customer_name, contact_id, contact_point_id, thread_type, created_at, updated_at) "
                "VALUES ($1, 'zalo_personal', 'zalo_personal', 'group:zalo-si-01', 'group:zalo-si-01', "
                "'Nhóm Sỉ Zalo', $2, $3, 1, $4, $5) RETURNING id",
                tk_zl, kh_nhom, cp_nhom, t_01, t_02,
            )
            await conn.executemany(
                "INSERT INTO messages (conversation_id, role, direction, content, created_at) "
                "VALUES ($1, 'customer', 'inbound', $2, $3)",
                [(c_nhom, f"tin nhom {i}", t_01 if i < 40 else t_02) for i in range(90)],
            )

            # 2) Hội thoại nhóm thứ 2: tạo trước khi có `metadata.loai`, nhận diện qua `thread_type = 1`
            #    (hoặc `group:`), 1 tin nhận ngày 02/12 -> tổng cộng 2 hội thoại hoạt động, 91 tin nhận, 0 khách cá nhân!
            kh_nhom_2 = await conn.fetchval(
                "INSERT INTO contacts (display_name, first_seen) VALUES ('Nhóm Nội Bộ Zalo', $1) RETURNING id",
                t_02,
            )
            cp_nhom_2 = await conn.fetchval(
                "INSERT INTO contact_points (contact_id, channel_account_id, external_user_id, metadata) "
                "VALUES ($1, $2, 'zl-thread-nhom-02', '{}'::jsonb) RETURNING id",
                kh_nhom_2, tk_fb,
            )
            c_nhom_2 = await conn.fetchval(
                "INSERT INTO conversations (account_id, channel, nen_tang, external_id, customer_ref, "
                "customer_name, contact_id, contact_point_id, thread_type, created_at, updated_at) "
                "VALUES ($1, 'zalo_personal', 'zalo_personal', 'zl-thread-nhom-02', 'zl-thread-nhom-02', "
                "'Nhóm Nội Bộ Zalo', $2, $3, 1, $4, $4) RETURNING id",
                tk_fb, kh_nhom_2, cp_nhom_2, t_02,
            )
            await conn.execute(
                "INSERT INTO messages (conversation_id, role, direction, content, created_at) "
                "VALUES ($1, 'customer', 'inbound', 'xin giá sỉ', $2)",
                c_nhom_2, t_02,
            )
        finally:
            await conn.close()

    qt = nguoi_thu("bao_cao.doc", "hoi_thoai.xem_tat_ca", "hoi_thoai.doc", id=str(QT), ten="qt_ds")
    with TestClient(_app_pt(csdl_kiem_thu, qt)) as k:
        asyncio.run(dung_kich_ban())
        r = k.get("/api/phan-tich?tu=2026-12-01&den=2026-12-02")
        assert r.status_code == 200, r.text
        o = r.json()

        # 1. KPI Hội thoại vs Khách hàng vs Tin nhắn: giữ đúng định nghĩa nghiệp vụ, giải thích rõ phần chênh
        ht = o["hoi_thoai"]
        assert ht["hoat_dong"] == 2
        assert ht["hoat_dong_nhom"] == 2
        assert o["khach"] == {"tong": 0, "moi": 0, "quay_lai": 0}
        assert sum(x["nhan"] for x in o["tin_nhan"]) == 91

        # 2. Đối soát Biểu đồ xu hướng & Bảng diễn biến vận hành theo ngày (`theo_ngay`) không bị bằng 0
        ngay_map = {x["ngay"]: x for x in o["theo_ngay"]}
        assert ngay_map["2026-12-01"]["hoat_dong"] == 1
        assert ngay_map["2026-12-02"]["hoat_dong"] == 2  # cả nhóm Zalo + khách chưa gắn contact đều nhắn ngày 02/12
        assert sum(x["moi"] for x in o["theo_ngay"]) == ht["moi"] == 2
        assert all(x["khach"] == 0 for x in o["theo_ngay"])

        # 3. Đối soát Bảng phân bổ theo nền tảng và tài khoản kênh (`theo_kenh`) khớp tổng KPI
        tk_rows = o["theo_kenh"]
        assert len(tk_rows) == 2
        assert sum(x["hoi_thoai_hoat_dong"] for x in tk_rows) == ht["hoat_dong"] == 2
        assert sum(x["hoi_thoai_moi"] for x in tk_rows) == ht["moi"] == 2
        assert sum(x["tin_nhan"] for x in tk_rows) == sum(x["nhan"] for x in o["tin_nhan"]) == 91
        assert sum(x["khach"] for x in tk_rows) == o["khach"]["tong"] == 0

        # 4. Kiểm tra tỷ lệ 0/2 phải bằng 0.0 (hiển thị 0%), còn 0/0 phải là None (hiển thị —)
        assert o["ban_hang"]["hoi_thoai_co_don"] == 0
        assert o["ban_hang"]["ty_le_chuyen_doi"] == 0.0  # 0/2 -> 0%
        assert ht["ty_le_xu_ly"] == 0.0                  # 0/2 -> 0%
        assert o["ai_tong"]["tu_dong_hoa"] == 0.0        # 0/2 -> 0%

        assert o["ai_tong"]["hoi_thoai"] == 0
        assert o["ai_tong"]["ty_le_chuyen_giao_thuc_te"] is None  # 0/0 -> —
        assert o["ai_tong"]["ty_le_can_nguoi"] is None            # 0/0 -> —
        assert o["ai_tong"]["ty_le_co_can_cu"] is None            # 0/0 -> —
        assert o["chi_phi_ai"]["tong"]["ty_le_cache"] is None     # 0/0 -> —
        assert o["sla"]["ty_le_dung_han_dau"] is None             # 0/0 -> —
        assert o["sla"]["ty_le_dung_han_xong"] is None            # 0/0 -> —
        assert o["sla"]["chuyen_giao"]["ty_le_dung_han"] is None  # 0/0 -> —


@pytest.mark.skipif(not shutil.which("node"), reason="cần node để kiểm tra logic JS")
def test_ba_pt_01_giao_dien_4_tab_popover_va_bieu_do_tai_su_dung():
    html = (ROOT / "dashboard" / "index.html").read_text(encoding="utf-8")
    css = (ROOT / "dashboard" / "app.css").read_text(encoding="utf-8")
    pt_js = (ROOT / "dashboard" / "src" / "van-hanh/19-phan-tich.js").read_text(encoding="utf-8")
    vong_js = (ROOT / "dashboard" / "src" / "nen/10-vong-lam-moi.js").read_text(encoding="utf-8")
    nd_js = (ROOT / "dashboard" / "src" / "nen/07-noi-dung.js").read_text(encoding="utf-8")

    # 1. Đúng 4 tab, mặc định Khách hàng & Hội thoại, không có tab Tổng quan, bỏ loadCost() dư thừa
    view = html[html.index('<section class="view" data-view="sohieu">'):]
    view = view[:view.index('<section class="view"', 10)]
    tabs = re.findall(r'data-pt-tab="([a-z_]+)"[^>]*>([^<]+)</button>', view)
    assert tabs == [
        ("khach", "Khách hàng &amp; Hội thoại"),
        ("van_hanh", "Hiệu suất vận hành"),
        ("ban_hang", "Hiệu quả bán hàng"),
        ("ai", "Hiệu quả AI Agent"),
    ]
    assert "loadCost" not in vong_js and "function loadCost" not in nd_js
    assert "_ptVeDuong" in pt_js and "_ptVeCot" in pt_js and "_ptVeDonut" in pt_js
    assert 'id="ptLocPop"' in view and 'id="ptExcel"' in view

    # Lưới KPI dùng chung `.readout.pt-kpi` trên cả 4 tab, không tạo CSS grid riêng theo từng tab;
    # đã gỡ đường mốc SLA 90% hardcode, có tái sử dụng `.sla-tip-boc` cho giải thích nghiệp vụ.
    assert view.count('class="readout pt-kpi"') == 4
    assert not any(f"#pt{x}" in css for x in ("Cskh", "VhKpi", "BhKpi", "AiTong"))
    assert "mucTieu" not in pt_js and "mục tiêu 90%" not in pt_js and ".pt-xh__muc" not in css
    assert "data-sla-tip" in view and "_slaTipDocBound" in pt_js

    # 2. Chạy thật các hàm vẽ biểu đồ SVG, render tab & kiểm chứng tỷ lệ 0% vs — trong Node
    script = r"""
    const fs = require('fs');
    const src = fs.readFileSync(process.argv[1], 'utf8');
    const els = {};
    const makeEl = () => ({
      innerHTML: '', textContent: '', hidden: false, clientWidth: 600, dataset: {},
      classList: { toggle() {}, add() {}, remove() {} },
      getAttribute: (k) => (k === 'width' ? '600' : null),
      setAttribute() {}, querySelector: () => null, addEventListener() {},
    });
    const fn = new Function(
      '$', '$$', 'state', 'api', 'toast', 'esc', 'ganLuaChon', 'cell', 'usd', 'pct',
      'num', 'vnd0', '_giay', '_ngayVN', 'NEN_TANG_LABEL', 'KENH_TEN', 'ORDER_LABEL',
      'hoiHop', 'window', 'document', 'getComputedStyle',
      src + '; return { _ptTiLe, _ptQuery, _ptVeDuong, _ptVeCot, _ptVeDonut, _ptVeTabKhach, _ptVeTabBanHang };'
    );
    const m = fn(
      (s) => (els[s] = els[s] || makeEl()),
      () => [],
      { view: 'sohieu' },
      async () => ({}),
      () => {},
      (s) => String(s ?? ''),
      () => {},
      (l, v, u) => `<div class="readout__cell"><span class="readout__label">${l}</span><span class="readout__value">${v}</span><span class="readout__unit">${u || ''}</span></div>`,
      (n) => n == null ? '—' : '$' + Number(n).toFixed(4),
      (n) => n == null ? '—' : Math.round(n * 100) + '%',
      (n) => String(n ?? 0),
      (n) => n + 'đ',
      (g) => g == null ? '—' : g + 's',
      () => '2026-12-02',
      { facebook: 'Facebook', zalo_personal: 'Zalo cá nhân' },
      {},
      { da_giao: 'Đã giao', da_huy: 'Đã huỷ' },
      async () => null,
      { addEventListener() {} },
      { addEventListener() {}, getElementById: () => null },
      () => ({ paddingLeft: '0', paddingRight: '0' })
    );

    const oDuong = makeEl(), oCot = makeEl(), oDonut = makeEl(), oRong = makeEl();
    m._ptVeDuong(oDuong, [{ ngay: '2026-12-01', hoat_dong: 1, khach: 0 }, { ngay: '2026-12-02', hoat_dong: 2, khach: 0 }], {
      chuoi: [{ k: 'hoat_dong', ten: 'HT', lop: 'pt-xh--dau' }, { k: 'khach', ten: 'Khách', lop: 'pt-xh--xong' }],
      meo: () => 'ok',
    });
    m._ptVeCot(oCot, [{ ten: 'Phản hồi đầu', ty_le: 0 }, { ten: 'Giải quyết', ty_le: null }], {
      laPhanTram: true, hienGiaTri: (v) => m._ptTiLe(v),
      kiemRong: (ds) => ds.every((x) => x.ty_le == null),
      chuoi: [{ k: 'ty_le', ten: 'Đúng hạn', lop: 'pt-cot--ok' }],
      nhanX: (x) => x.ten, meo: () => 'ok',
    });
    m._ptVeDonut(oDonut, [{ ten: 'Đã giao', so: 4, mau: '#0a0' }, { ten: 'Đã huỷ', so: 1, mau: '#a00' }], {
      tongNhan: 'đơn',
    });
    m._ptVeDonut(oRong, [{ ten: 'Đã giao', so: 0, mau: '#0a0' }], { trong: 'Trống' });

    const duLieu02 = {
      hoi_thoai: { hoat_dong: 2, moi: 2, dang_mo: 2, hoat_dong_nhom: 1, hoat_dong_chua_gan_khach: 1 },
      khach: { tong: 0, moi: 0, quay_lai: 0 },
      tin_nhan: [{ kenh: 'zalo_personal', vai: 'customer', nhan: 91, gui: 0, loi: 0, chua_gui: 0 }],
      theo_ngay: [{ ngay: '2026-12-01', hoat_dong: 1, moi: 1, khach: 0 }, { ngay: '2026-12-02', hoat_dong: 2, moi: 1, khach: 0 }],
      theo_kenh: [{ kenh: 'zalo_personal', tai_khoan: 'Zalo Shop', hoi_thoai_hoat_dong: 2, hoi_thoai_moi: 2, khach: 0, tin_nhan: 91, tin_gui: 0, tin_loi: 0 }],
      ban_hang: { tong_don: 0, khong_huy: 0, da_giao: 0, da_huy: 0, gia_tri_khong_huy: 0, so_tien_da_thu_ghi_nhan: 0, so_don_ghi_nhan_thu: 0, hoi_thoai_co_don: 0, ty_le_chuyen_doi: 0, theo_trang_thai: [], theo_ngay: [], san_pham_dat_nhieu: [], theo_kenh: [] },
    };
    m._ptVeTabKhach(duLieu02);
    m._ptVeTabBanHang(duLieu02, null);
    const bhHtmlChuan = els['#ptBhKpi'].innerHTML;
    const khHtml = els['#ptCskh'].innerHTML;

    // Khi payload thiếu ban_hang (Backend cũ / phản hồi thiếu trường): KHÔNG giả định bằng 0 hay 0%, phải báo rõ và hiện —
    m._ptVeTabBanHang({ hoi_thoai: { hoat_dong: 2 } }, null);
    const bhHtmlThieu = els['#ptBhKpi'].innerHTML;
    const bhGhiChuThieu = els['#ptBhGhiChu'].innerHTML;
    // Khi payload có ban_hang nhưng mẫu số hoat_dong = 0 -> tỷ lệ chuyển đổi hiện —
    m._ptVeTabBanHang({
      hoi_thoai: { hoat_dong: 0 },
      ban_hang: { tong_don: 0, khong_huy: 0, da_giao: 0, da_huy: 0, gia_tri_khong_huy: 0, so_tien_da_thu_ghi_nhan: 0, so_don_ghi_nhan_thu: 0, hoi_thoai_co_don: 0, ty_le_chuyen_doi: null, theo_trang_thai: [], theo_ngay: [], san_pham_dat_nhieu: [], theo_kenh: [] },
    }, null);
    const bhHtmlMau0 = els['#ptBhKpi'].innerHTML;

    const qs = m._ptQuery({
      tu: { value: '2026-11-26' }, den: { value: '2026-12-02' },
      kenh: { value: 'facebook' }, account_id: { value: 'acc-1' },
      nhan_vien: { value: '' }, ho_so: { value: 'mac_dinh' },
    });
    console.log(JSON.stringify({
      tiLeNull: m._ptTiLe(null),
      tiLeZero: m._ptTiLe(0),
      tiLeNaN: m._ptTiLe(NaN),
      coSvgDuongKhiKhach0: oDuong.innerHTML.includes('<svg') && oDuong.innerHTML.includes('<path'),
      coSvgCotZeroVaNull: oCot.innerHTML.includes('>0%<') && oCot.innerHTML.includes('>—<') && !oCot.innerHTML.includes('90%'),
      coSvgDonut: oDonut.innerHTML.includes('<circle') && oDonut.innerHTML.includes('80%'),
      donutRong: oRong.innerHTML.includes('Trống'),
      khGhiChuNhom: khHtml.includes('không tính 1 nhóm, 1 chưa gắn hồ sơ'),
      khGuiCoHeThong: khHtml.includes('AI, nhân viên và hệ thống'),
      bhChuan02: bhHtmlChuan.includes('>0%<') && bhHtmlChuan.includes('0/2 hội thoại hoạt động có đơn'),
      bhThieuKhongGiaDinh0: bhHtmlThieu.includes('dữ liệu chưa được cung cấp') && !bhHtmlThieu.includes('>0%<') && !bhHtmlThieu.includes('>0đ<') && bhGhiChuThieu.includes('không giả định bằng 0'),
      bhMau0: bhHtmlMau0.includes('>—<') && bhHtmlMau0.includes('0/0 hội thoại hoạt động có đơn'),
      qs,
    }));
    """
    out = subprocess.check_output(
        ["node", "-e", script, str(ROOT / "dashboard" / "src" / "van-hanh/19-phan-tich.js")],
        text=True, encoding="utf-8",
    )
    kq = json.loads(out.strip().splitlines()[-1])
    assert kq["tiLeNull"] == "—" and kq["tiLeZero"] == "0%" and kq["tiLeNaN"] == "—"
    assert kq["coSvgDuongKhiKhach0"] and kq["coSvgCotZeroVaNull"] and kq["coSvgDonut"] and kq["donutRong"]
    assert kq["khGhiChuNhom"] and kq["khGuiCoHeThong"] and kq["bhChuan02"] and kq["bhThieuKhongGiaDinh0"] and kq["bhMau0"]
    assert kq["qs"] == "tu=2026-11-26&den=2026-12-02&kenh=facebook&account_id=acc-1&ho_so=mac_dinh"


def test_ba_kenh_01_1_va_01_2_phan_tich_sach_adapter_va_phong_thu(csdl_kiem_thu):
    """
    Kiểm chứng bổ sung BA-KENH-01.1 & BA-KENH-01.2 tại module Phân tích & Chi phí:
      - Không xuất hiện tên adapter kỹ thuật (`zalocrm`, `chatwoot`) hay `phong_thu` trong `/api/phan-tich/bo-loc`
        và kết quả `/api/phan-tich`.
      - Dữ liệu `zalocrm`/`chatwoot` có căn cứ nền tảng được gộp đúng nhóm; thiếu căn cứ vào `khong_ro`.
      - Dữ liệu Phòng thử (kể cả biến thể `webchat` + `external_id='phong-thu'` hay đơn `channel='khac'`
        gắn hội thoại Phòng thử) không lọt vào `khong_ro`, `theo_kenh`, `ban_hang`, `/api/cost`, hay `/api/bao-cao/nhan-vien`.
    """
    async def seed():
        conn = await asyncpg.connect(csdl_kiem_thu)
        await conn.set_type_codec("jsonb", encoder=json.dumps, decoder=json.loads, schema="pg_catalog")
        try:
            await conn.execute(
                "INSERT INTO nguoi_dung (id, ten_dang_nhap, mat_khau_bam, ho_ten) "
                "VALUES ($1, 'qt_pt012', 'x', 'Quản trị PT') ON CONFLICT DO NOTHING", QT,
            )
            tk_crm = await conn.fetchval(
                "INSERT INTO channel_accounts (channel, display_name, status, external_account_id) "
                "VALUES ('zalocrm', 'CRM Lịch Sử', 'disabled', 'crm-pt-1') RETURNING id"
            )
            tk_cw = await conn.fetchval(
                "INSERT INTO channel_accounts (channel, display_name, status, external_account_id) "
                "VALUES ('chatwoot', 'Chatwoot Lịch Sử', 'disabled', 'cw-pt-1') RETURNING id"
            )
            tk_pt = await conn.fetchval(
                "INSERT INTO channel_accounts (channel, display_name, status, external_account_id) "
                "VALUES ('webchat', 'Phòng thử agent', 'disabled', 'phong-thu') RETURNING id"
            )

            ngay = datetime(2026, 12, 1, 10, 0, tzinfo=VN_TZ)

            async def tao_ht(tk, ch, nt, ext, ten, assigned_to=None):
                kh = await conn.fetchval("INSERT INTO contacts (display_name) VALUES ($1) RETURNING id", ten)
                cp = await conn.fetchval(
                    "INSERT INTO contact_points (contact_id, channel_account_id, external_user_id) "
                    "VALUES ($1, $2, $3) RETURNING id",
                    kh, tk, ext,
                )
                return await conn.fetchval(
                    "INSERT INTO conversations (account_id, channel, nen_tang, external_id, customer_ref, customer_name, "
                    "contact_id, contact_point_id, assigned_to, created_at, updated_at) "
                    "VALUES ($1, $2, $3, $4, $4, $5, $6, $7, $8, $9, $9) RETURNING id",
                    tk, ch, nt, ext, ten, kh, cp, assigned_to, ngay,
                )

            c_zl = await tao_ht(tk_crm, "zalocrm", "zalo_personal", "u-pt-zl", "Khách CRM ZL", QT)
            c_fb = await tao_ht(tk_cw, "chatwoot", "facebookpage", "u-pt-fb", "Khách CW FB")
            await tao_ht(tk_crm, "zalocrm", None, "u-pt-kr", "Khách CRM Mù Nguồn")
            c_pt1 = await tao_ht(tk_pt, "phong_thu", "phong_thu", "phong-thu-1", "Khách thử 1", QT)
            c_pt2 = await tao_ht(tk_pt, "webchat", None, "phong-thu", "Khách thử 2")

            await conn.execute(
                "INSERT INTO conversation_assignments (conversation_id, assigned_user_id, reason, source, started_at) VALUES "
                "($1, $3, 'test', 'manual', $4), ($2, $3, 'test', 'manual', $4)",
                c_zl, c_pt1, QT, ngay,
            )

            for cid, cost in ((c_zl, 0.04), (c_fb, 0.06), (c_pt1, 1.50), (c_pt2, 2.50)):
                await conn.execute(
                    "INSERT INTO messages (conversation_id, role, content, model, cost_usd, tokens_in, tokens_out, created_at) "
                    "VALUES ($1, 'agent', 'Xin chào', 'gpt-test', $2, 100, 50, $3)",
                    cid, cost, ngay,
                )

            await conn.execute(
                "INSERT INTO orders (ma_don, channel, khach_ten, khach_sdt, khach_dia_chi, items, tong_tien, trang_thai, conversation_id, created_at) VALUES "
                "('DH-PT012-ZL', 'zalocrm', 'Khách CRM ZL', '0901111222', 'HCM', '[]', 400000, 'da_chot', $1, $4), "
                "('DH-PT012-LEAK', 'khac', 'Khách thử 1', '0909999888', 'HCM', '[]', 999000, 'da_chot', $2, $4), "
                "('DH-PT012-LEAK2', 'khac', 'Khách thử 2', '0909999777', 'HCM', '[]', 888000, 'da_chot', $3, $4)",
                c_zl, c_pt1, c_pt2, ngay,
            )
            return {"tk_pt": str(tk_pt), "c_pt1": str(c_pt1), "c_pt2": str(c_pt2)}
        finally:
            await conn.close()

    qt = nguoi_thu("bao_cao.doc", "hoi_thoai.xem_tat_ca", id=str(QT), ten="qt_pt012")
    with TestClient(_app_pt(csdl_kiem_thu, qt)) as k:
        d = asyncio.run(seed())

        bl = k.get("/api/phan-tich/bo-loc").json()
        assert d["tk_pt"] not in {x["id"] for x in bl["tai_khoan"]}
        assert "zalocrm" not in bl["kenh"] and "chatwoot" not in bl["kenh"]
        assert "phong_thu" not in bl["kenh"] and "webchat" not in bl["kenh"]
        assert set(bl["kenh"]) == {"zalo_personal", "facebook", "khong_ro"}

        o = k.get("/api/phan-tich?tu=2026-12-01&den=2026-12-01").json()
        assert o["hoi_thoai"]["hoat_dong"] == 2  # c_zl, c_fb (2 phong_thu bi loai)
        assert o["hoi_thoai"]["moi"] == 3        # c_zl, c_fb, c_kr
        assert {x["kenh"] for x in o["theo_kenh"]} == {"zalo_personal", "facebook", "khong_ro"}
        assert round(o["chi_phi_ai"]["tong"]["chi_phi_usd"], 4) == 0.10
        assert o["ban_hang"]["tong_don"] == 1
        assert o["ban_hang"]["gia_tri_khong_huy"] == 400000

        # Lọc riêng khong_ro -> chỉ thấy c_kr, KHÔNG kéo c_pt2 (webchat/phong-thu)
        o_kr = k.get("/api/phan-tich?tu=2026-12-01&den=2026-12-01&kenh=khong_ro").json()
        assert o_kr["hoi_thoai"]["moi"] == 1
        assert o_kr["chi_phi_ai"]["tong"]["so_tin"] == 0

        # Nhân viên & /api/cost
        nv_map = {x["ten_dang_nhap"]: x for x in k.get("/api/bao-cao/nhan-vien?tu=2026-12-01&den=2026-12-01").json()["nhan_vien"]}
        assert nv_map["qt_pt012"]["hoi_thoai"] == 1  # chỉ c_zl, không tính c_pt1

        cost = k.get("/api/cost?ngay=365").json()
        top_ids = {x["id"] for x in cost["hoi_thoai_dat_nhat"]}
        assert d["c_pt1"] not in top_ids and d["c_pt2"] not in top_ids
