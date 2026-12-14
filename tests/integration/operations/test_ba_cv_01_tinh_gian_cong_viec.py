"""
Nghiệm thu BA-CV-01 — Tinh giản chức năng Công việc theo phạm vi CSKH & Đơn hàng.
Bao phủ TC-CV-01..TC-CV-21 trên PostgreSQL thật và cấu trúc Dashboard đã đóng gói.
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import UUID, uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("GCP_PROJECT_ID", "test")

from tests.conftest import nguoi_thu  # noqa: E402

LUOC_DO = ROOT / "agent" / "schema.sql"
SEP_ID = "00000000-0000-0000-0000-0000000000aa"


def _app(url: str, nguoi: dict) -> FastAPI:
    import asyncpg

    from agent import db
    from agent.api.operations.cong_viec import router as cv_router
    from agent.api.operations.lich_ca import router as lc_router
    from agent.api.operations.lich_ca import router_ca_truc
    from agent.api.phu_thuoc import bat_buoc_dang_nhap
    from agent.api.routes import nguoi_da_dang_nhap
    from agent.api.operations.thong_bao_noi_bo import router as tb_router
    from agent.api.operations.tong_quan import router as tq_router
    from agent.migrations.runner import apply_all

    app = FastAPI()
    app.include_router(cv_router)
    app.include_router(lc_router)
    app.include_router(router_ca_truc)
    app.include_router(tb_router)
    app.include_router(tq_router)
    app.dependency_overrides[nguoi_da_dang_nhap] = lambda: nguoi
    app.dependency_overrides[bat_buoc_dang_nhap] = lambda: nguoi

    async def _codec(conn):
        await conn.set_type_codec("jsonb", encoder=json.dumps, decoder=json.loads, schema="pg_catalog")

    @app.on_event("startup")
    async def _mo():
        db._pool = await asyncpg.create_pool(url, min_size=1, max_size=3, init=_codec)
        async with db._pool.acquire() as conn:
            await conn.execute(LUOC_DO.read_text(encoding="utf-8"))
            await apply_all(conn)
            await conn.execute(
                "INSERT INTO nguoi_dung (id, ten_dang_nhap, mat_khau_bam, ho_ten) "
                "VALUES ($1,'sep','x','Sếp') ON CONFLICT DO NOTHING",
                SEP_ID,
            )
            qt_vid = await conn.fetchval("SELECT id FROM vai_tro WHERE ten = 'Quản trị' LIMIT 1")
            if qt_vid is None:
                qt_vid = await conn.fetchval(
                    "INSERT INTO vai_tro (ten, he_thong, dang_dung) VALUES ('Quản trị', true, true) RETURNING id"
                )
            await conn.execute(
                "INSERT INTO nguoi_dung_vai_tro (nguoi_dung_id, vai_tro_id) VALUES ($1::uuid, $2::uuid) "
                "ON CONFLICT DO NOTHING",
                SEP_ID, qt_vid,
            )

    @app.on_event("shutdown")
    async def _dong():
        if db._pool is not None:
            await db._pool.close()
            db._pool = None

    return app


def _dung_luoc_do(url: str) -> None:
    import asyncpg

    from agent.migrations.runner import apply_all

    async def chay():
        conn = await asyncpg.connect(url)
        await conn.set_type_codec("jsonb", encoder=json.dumps, decoder=json.loads, schema="pg_catalog")
        try:
            await conn.execute(LUOC_DO.read_text(encoding="utf-8"))
            await apply_all(conn)
            await conn.execute(
                "INSERT INTO nguoi_dung (id, ten_dang_nhap, mat_khau_bam, ho_ten) "
                "VALUES ($1,'sep','x','Sếp') ON CONFLICT DO NOTHING",
                SEP_ID,
            )
            qt_vid = await conn.fetchval("SELECT id FROM vai_tro WHERE ten = 'Quản trị' LIMIT 1")
            if qt_vid is None:
                qt_vid = await conn.fetchval(
                    "INSERT INTO vai_tro (ten, he_thong, dang_dung) VALUES ('Quản trị', true, true) RETURNING id"
                )
            await conn.execute(
                "INSERT INTO nguoi_dung_vai_tro (nguoi_dung_id, vai_tro_id) VALUES ($1::uuid, $2::uuid) "
                "ON CONFLICT DO NOTHING",
                SEP_ID, qt_vid,
            )
        finally:
            await conn.close()

    asyncio.run(chay())


def _chay(url: str, fn):
    import asyncpg

    async def runner():
        conn = await asyncpg.connect(url)
        await conn.set_type_codec("jsonb", encoder=json.dumps, decoder=json.loads, schema="pg_catalog")
        try:
            return await fn(conn)
        finally:
            await conn.close()

    return asyncio.run(runner())


def _sep() -> dict:
    return nguoi_thu(
        "cong_viec.doc", "cong_viec.sua", "cong_viec.giao", "cong_viec.xem_tat_ca",
        "hoi_thoai.doc", "hoi_thoai.xem_tat_ca", "khach.doc", "khach.xem_tat_ca",
        "don.doc", "outbox.doc", "kenh.doc", "kenh.sua", "dinh_tuyen.doc",
        id=SEP_ID, ten="sep",
    )


async def _tao_nhan_vien(conn, username: str, quyen: list[str] | None = None) -> str:
    uid = await conn.fetchval(
        "INSERT INTO nguoi_dung (ten_dang_nhap, mat_khau_bam, ho_ten) "
        "VALUES ($1,'x',$2) RETURNING id",
        username, username.title(),
    )
    if quyen:
        vid = await conn.fetchval(
            "INSERT INTO vai_tro (ten, dang_dung) VALUES ($1, true) RETURNING id",
            f"VT-{username}-{uuid4().hex[:6]}",
        )
        for q in quyen:
            await conn.execute("INSERT INTO vai_tro_quyen (vai_tro_id, quyen) VALUES ($1,$2)", vid, q)
        await conn.execute("INSERT INTO nguoi_dung_vai_tro (nguoi_dung_id, vai_tro_id) VALUES ($1,$2)", uid, vid)
    return str(uid)


async def _tao_kenh_ht_khach(conn, *, ext: str, ten_khach: str = "Chị Hoa", kenh: str = "webchat") -> tuple[str, str, str]:
    acc_id = await conn.fetchval(
        "INSERT INTO channel_accounts (channel, display_name, status, external_account_id) "
        "VALUES ($1, $2, 'active', $3) RETURNING id",
        kenh, f"Kênh {ext}", f"ext-acc-{ext}-{uuid4().hex[:6]}",
    )
    kh_id = await conn.fetchval(
        "INSERT INTO contacts (display_name) VALUES ($1) RETURNING id",
        ten_khach,
    )
    pt_id = await conn.fetchval(
        "INSERT INTO contact_points (contact_id, channel_account_id, external_user_id) "
        "VALUES ($1,$2,$3) RETURNING id",
        kh_id, acc_id, f"pt-{ext}",
    )
    conv_id = await conn.fetchval(
        "INSERT INTO conversations (account_id, channel, external_id, customer_ref, customer_name, "
        "contact_id, contact_point_id, state, status, mode) "
        "VALUES ($1,$2,$3,$3,$4,$5,$6,'open','assist','human') RETURNING id",
        acc_id, kenh, f"conv-{ext}", ten_khach, kh_id, pt_id,
    )
    return str(acc_id), str(kh_id), str(conv_id)


# ------------------------------------------------------------------ Tổng quan ca trực (TC-CV-01..06)

def test_tc_cv_01_02_03_04_05_tong_quan_ca_truc_5_khu_vuc_va_pham_vi(csdl_kiem_thu):
    _dung_luoc_do(csdl_kiem_thu)

    async def setup(conn):
        nv1 = await _tao_nhan_vien(conn, "lan_ca", ["cong_viec.doc", "hoi_thoai.doc"])
        nv2 = await _tao_nhan_vien(conn, "minh_ca", ["cong_viec.doc", "hoi_thoai.doc"])
        # nv1 có lịch 24/7 (đang trong ca); nv2 chưa xếp ca
        for thu in range(1, 8):
            await conn.execute(
                "INSERT INTO ca_truc (nguoi_dung_id, thu, bat_dau, ket_thuc) VALUES ($1::uuid, $2, 0, 1440)",
                nv1, thu,
            )
        acc_a, _kh_a, conv_a = await _tao_kenh_ht_khach(conn, ext="ca-a", ten_khach="Khách Kênh A")
        acc_b, _kh_b, conv_b = await _tao_kenh_ht_khach(conn, ext="ca-b", ten_khach="Khách Kênh B")
        await conn.execute("INSERT INTO account_memberships (account_id, user_id) VALUES ($1::uuid, $2::uuid)", acc_a, nv1)
        await conn.execute("INSERT INTO account_memberships (account_id, user_id) VALUES ($1::uuid, $2::uuid)", acc_b, nv2)

        # Hội thoại A vừa chưa tiếp nhận vừa quá hạn SLA -> chỉ xuất hiện 1 lần duy nhất trong hoi_thoai_can_chu_y
        due = datetime.now(timezone.utc) - timedelta(hours=1)
        await conn.execute(
            "UPDATE conversations SET assigned_to = NULL, first_responded_at = NULL, first_response_due_at = $2 WHERE id = $1::uuid",
            conv_a, due,
        )
        await conn.execute(
            "INSERT INTO sla_events (conversation_id, chu_ky, kind, due_at) VALUES ($1::uuid, 1, 'first_response_breached', $2)",
            conv_a, due,
        )
        # Hội thoại B đã gán cho nv2 và có SLA -> ngoài phạm vi của nv1
        await conn.execute("UPDATE conversations SET assigned_to = $2::uuid WHERE id = $1::uuid", conv_b, nv2)
        # Outbox dead trên kênh A + kênh A degraded
        await conn.execute("UPDATE channel_accounts SET status = 'reauth_required' WHERE id = $1::uuid", acc_a)
        await conn.execute(
            "INSERT INTO outbox_jobs (account_id, conversation_id, kind, idempotency_key, status, last_error) "
            "VALUES ($1::uuid, $2::uuid, 'send_message', $3, 'dead', 'Token hết hạn')",
            acc_a, conv_a, f"dead-{uuid4().hex}",
        )
        # Việc cũ mở
        await conn.execute("INSERT INTO cong_viec (tieu_de, nhom_viec) VALUES ('Việc mở thử', 'cskh')")
        return nv1, nv2, conv_a, conv_b

    nv1, nv2, conv_a, conv_b = _chay(csdl_kiem_thu, setup)

    # TC-CV-01: thiếu cong_viec.doc -> 403
    no_perm = nguoi_thu("hoi_thoai.doc", id=nv1, ten="lan_ca")
    with TestClient(_app(csdl_kiem_thu, no_perm)) as kh:
        assert kh.get("/api/ca-truc/tong-quan").status_code == 403

    # TC-CV-01 + 02 + 03 + 05: nv1 chỉ có cong_viec.doc + hoi_thoai.doc (không có outbox.doc / kenh.doc)
    user1 = nguoi_thu("cong_viec.doc", "hoi_thoai.doc", id=nv1, ten="lan_ca")
    with TestClient(_app(csdl_kiem_thu, user1)) as kh:
        d = kh.get("/api/ca-truc/tong-quan").json()
        assert d["ca_cua_toi"]["trang_thai"] == "trong_ca"
        assert d["chi_so"]["hoi_thoai_chua_tiep_nhan"] == 1
        assert d["chi_so"]["hoi_thoai_qua_han_sla"] == 1
        assert d["chi_so"]["cong_viec_can_xu_ly"] == 1
        assert d["su_co"]["tin_nhan_loi"] is None
        assert d["su_co"]["kenh_can_xac_thuc"] is None
        # Hội thoại A xuất hiện đúng 1 lần dù khớp nhiều lý do; không lộ conv_b
        ids_chu_y = [x["id"] for x in d["hoi_thoai_can_chu_y"]]
        assert ids_chu_y == [conv_a]
        assert set(d["hoi_thoai_can_chu_y"][0]["ly_do"]) >= {"Quá hạn SLA", "Chưa tiếp nhận"}
        # Nhân viên trong phạm vi chỉ thấy nv1 (nv2 thuộc kênh B), đếm đúng 0 hội thoại ngoài phạm vi
        nv_ids = [n["id"] for n in d["nhan_vien_trong_ca"]]
        assert nv_ids == [nv1]

    # TC-CV-04: quản trị có đủ quyền thấy sự cố + 4 chỉ số tổng quan + nhân viên trong ca
    with TestClient(_app(csdl_kiem_thu, _sep())) as qt:
        d = qt.get("/api/ca-truc/tong-quan").json()
        assert d["su_co"]["tin_nhan_loi"]["so_luong"] == 1
        assert len(d["su_co"]["kenh_can_xac_thuc"]) == 1
        assert d["su_co"]["kenh_can_xac_thuc"][0]["status"] == "reauth_required"


def test_tc_cv_02_ca_cua_toi_du_4_trang_thai(csdl_kiem_thu):
    _dung_luoc_do(csdl_kiem_thu)

    async def setup(conn):
        u_khong_lich = await _tao_nhan_vien(conn, "khong_lich")
        u_nghi = await _tao_nhan_vien(conn, "dang_nghi")
        for thu in range(1, 8):
            await conn.execute(
                "INSERT INTO ca_truc (nguoi_dung_id, thu, bat_dau, ket_thuc) VALUES ($1::uuid, $2, 0, 1440)",
                u_nghi, thu,
            )
        await conn.execute(
            "INSERT INTO ca_nghi (nguoi_dung_id, tu_luc, den_luc, ly_do) "
            "VALUES ($1::uuid, now() - interval '1 hour', now() + interval '1 hour', 'Nghỉ phép')",
            u_nghi,
        )
        return u_khong_lich, u_nghi

    u_kl, u_ng = _chay(csdl_kiem_thu, setup)
    with TestClient(_app(csdl_kiem_thu, nguoi_thu("cong_viec.doc", id=u_kl, ten="kl"))) as kh:
        assert kh.get("/api/ca-truc/tong-quan").json()["ca_cua_toi"]["trang_thai"] == "chua_co_lich"
    with TestClient(_app(csdl_kiem_thu, nguoi_thu("cong_viec.doc", id=u_ng, ten="ng"))) as kh:
        assert kh.get("/api/ca-truc/tong-quan").json()["ca_cua_toi"]["trang_thai"] == "dang_nghi"


def test_tc_cv_06_tinh_gian_html_va_js_tong_quan_ca_truc():
    html = (ROOT / "dashboard" / "index.html").read_text(encoding="utf-8")
    cv_tab = html[html.index('id="cv-ca-truc"'):html.index('id="cv-danh-sach"')]
    for phai_bo in ('id="pnVoChu"', 'id="dsVoChu"', 'data-gan="cv-ca-truc-viec"', 'id="queue"'):
        assert phai_bo not in cv_tab, phai_bo
    for phai_co in ('id="caCuaToi"', 'id="readout"', 'id="cvCanChuY"', 'id="cvXemTatCaHt"',
                    'id="cvTrongCaPanel"', 'id="cvMoLichCa"', 'id="cvSuCoPanel"'):
        assert phai_co in cv_tab, phai_co
    vh_js = (ROOT / "dashboard" / "src" / "van-hanh/02-van-hanh.js").read_text(encoding="utf-8")
    lc_js = (ROOT / "dashboard" / "src" / "quan-tri/16-lich-ca.js").read_text(encoding="utf-8")
    assert "dongBoDemCongViec" in vh_js and "dongBoDemCongViec" in lc_js
    for kpi_24h in ("Hội thoại 24 giờ", "AI tự lo", "Có căn cứ tài liệu", "Chi phí mỗi hội thoại"):
        assert kpi_24h not in vh_js, kpi_24h


def test_tong_quan_ca_truc_gioi_han_5_dong_bo_bo_dem_va_khong_liet_ke_chua_xep_ca(csdl_kiem_thu):
    _dung_luoc_do(csdl_kiem_thu)

    async def setup(conn):
        nv_ca = await _tao_nhan_vien(conn, "truc_ca", ["cong_viec.doc", "hoi_thoai.doc"])
        nv_chua_lich = await _tao_nhan_vien(conn, "chua_xep", ["cong_viec.doc", "hoi_thoai.doc"])
        for thu in range(1, 8):
            await conn.execute(
                "INSERT INTO ca_truc (nguoi_dung_id, thu, bat_dau, ket_thuc) VALUES ($1::uuid, $2, 0, 1440)",
                nv_ca, thu,
            )
        acc, _kh, _conv = await _tao_kenh_ht_khach(conn, ext="lim0", ten_khach="Khách K0")
        for i in range(7):
            kh = await conn.fetchval("INSERT INTO contacts (display_name) VALUES ($1) RETURNING id", f"Khách Lim {i}")
            pt = await conn.fetchval(
                "INSERT INTO contact_points (contact_id, channel_account_id, external_user_id) VALUES ($1,$2,$3) RETURNING id",
                kh, acc, f"pt-lim-{i}",
            )
            cid = await conn.fetchval(
                "INSERT INTO conversations (account_id, channel, external_id, customer_ref, customer_name, "
                "contact_id, contact_point_id, state, status, mode) "
                "VALUES ($1,'webchat',$2,$2,$3,$4,$5,'open','assist','human') RETURNING id",
                acc, f"conv-lim-{i}", f"Khách Lim {i}", kh, pt,
            )
            await conn.execute(
                "INSERT INTO outbox_jobs (account_id, conversation_id, kind, idempotency_key, status, last_error) "
                "VALUES ($1::uuid, $2, 'send_message', $3, 'dead', 'Lỗi test')",
                acc, cid, f"dead-lim-{i}-{uuid4().hex}",
            )
        for i in range(6):
            acc_e = await conn.fetchval(
                "INSERT INTO channel_accounts (channel, display_name, status, external_account_id) "
                "VALUES ('facebook', $1, 'reauth_required', $2) RETURNING id",
                f"Page Lỗi {i}", f"pg-err-{i}-{uuid4().hex[:6]}",
            )
            assert acc_e
        for i in range(3):
            await conn.execute(
                "INSERT INTO cong_viec (tieu_de, nhom_viec, conversation_id) VALUES ($1, 'cskh', $2::uuid)",
                f"Việc đếm {i}", _conv,
            )
        return nv_ca, nv_chua_lich

    nv_ca, nv_chua_lich = _chay(csdl_kiem_thu, setup)
    with TestClient(_app(csdl_kiem_thu, _sep())) as qt:
        tq_ca = qt.get("/api/ca-truc/tong-quan").json()
        ov = qt.get("/api/overview").json()
        tq_cv = qt.get("/api/cong-viec/tong-quan").json()
        # Tối đa 5 mục mỗi nhóm ở Tổng quan ca trực
        assert len(tq_ca["hoi_thoai_can_chu_y"]) == 5
        assert tq_ca["so_hoi_thoai_can_chu_y"] >= 7
        assert len(tq_ca["su_co"]["tin_nhan_loi"]["muc"]) == 5
        assert tq_ca["su_co"]["tin_nhan_loi"]["so_luong"] == 7
        assert len(tq_ca["su_co"]["kenh_can_xac_thuc"]) == 5
        assert tq_ca["su_co"]["so_kenh_can_xac_thuc"] == 6
        # Không liệt kê nhân viên chưa xếp ca
        nv_ids = [x["id"] for x in tq_ca["nhan_vien_trong_ca"]]
        assert nv_ca in nv_ids and nv_chua_lich not in nv_ids
        # Bộ đếm công việc đồng bộ giữa Overview (Menu), Tổng quan ca trực (KPI) và Danh sách công việc (Tab)
        assert ov["cong_viec"]["can_xu_ly"] == 3
        assert tq_ca["chi_so"]["cong_viec_can_xu_ly"] == 3
        assert tq_cv["dem"]["can_xu_ly"] == 3


# ------------------------------------------------------------------ Nhóm nghiệp vụ & ràng buộc (TC-CV-07..14)

def test_tc_cv_07_08_09_10_11_12_13_14_nhom_nghiep_vu_chong_trung_va_loc(csdl_kiem_thu):
    _dung_luoc_do(csdl_kiem_thu)

    async def setup(conn):
        acc1, kh1, conv1 = await _tao_kenh_ht_khach(conn, ext="g1", ten_khach="Chị Hoa")
        acc2, kh2, conv2 = await _tao_kenh_ht_khach(conn, ext="g2", ten_khach="Anh Nam")
        don1 = await conn.fetchval(
            "INSERT INTO orders (ma_don, conversation_id, khach_ten, khach_sdt, khach_dia_chi, trang_thai, tong_tien) "
            "VALUES ('DH-CV-01', $1::uuid, 'Chị Hoa', '0901111111', 'HN', 'moi', 150000) RETURNING id",
            conv1,
        )
        nv1 = await _tao_nhan_vien(conn, "nv_kenh1", ["cong_viec.doc", "cong_viec.sua", "hoi_thoai.doc"])
        nv2 = await _tao_nhan_vien(conn, "nv_kenh2", ["cong_viec.doc", "cong_viec.sua", "hoi_thoai.doc"])
        await conn.execute("INSERT INTO account_memberships (account_id, user_id) VALUES ($1::uuid, $2::uuid)", acc1, nv1)
        await conn.execute("INSERT INTO account_memberships (account_id, user_id) VALUES ($1::uuid, $2::uuid)", acc2, nv2)
        # Đề xuất AI đang chờ cho conv1 (TC-CV-13)
        await conn.execute(
            "INSERT INTO ai_de_xuat (conversation_id, order_id, hanh_dong, che_do_ai, muc_uy_quyen, "
            "ly_do_can_duyet, trang_thai, de_xuat, khoa_trung, het_han_luc) "
            "VALUES ($1::uuid, $2::uuid, 'huy_don', 'goi_y', 'co_phe_duyet', 'Chờ duyệt hủy', 'cho_duyet', "
            "        $3::jsonb, $4, now() + interval '1 hour')",
            conv1, don1, {"tieu_de": "Hủy đơn DH-CV-01"}, f"dx-{uuid4().hex}",
        )
        return kh1, conv1, str(don1), kh2, conv2, nv1, nv2

    kh1, conv1, don1, kh2, conv2, nv1, nv2 = _chay(csdl_kiem_thu, setup)
    with TestClient(_app(csdl_kiem_thu, _sep())) as qt:
        # Không gắn đối tượng nghiệp vụ -> 422
        assert qt.post("/api/cong-viec", json={"tieu_de": "Kiểm lại ghi chú"}).status_code == 422

        # TC-CV-10: không nhất quán giữa conversation_id, contact_id, order_id -> 422
        assert qt.post("/api/cong-viec", json={
            "nhom_viec": "cskh", "conversation_id": conv1, "contact_id": kh2, "tieu_de": "Gọi khách",
        }).status_code == 422
        assert qt.post("/api/cong-viec", json={
            "nhom_viec": "don_hang", "order_id": don1, "conversation_id": conv2, "tieu_de": "Kiểm đơn",
        }).status_code == 422
        assert qt.post("/api/cong-viec", json={
            "nhom_viec": "don_hang", "order_id": don1, "contact_id": kh2, "tieu_de": "Kiểm đơn",
        }).status_code == 422

        # TC-CV-11: người nhận ngoài phạm vi kênh của đối tượng -> 422; đúng kênh -> 201
        assert qt.post("/api/cong-viec", json={
            "nhom_viec": "cskh", "conversation_id": conv1, "nguoi_nhan": nv2, "tieu_de": "Gọi lại chị Hoa",
        }).status_code == 422

        # TC-CV-07: tạo việc CSKH hợp lệ -> 201
        r_cskh = qt.post("/api/cong-viec", json={
            "nhom_viec": "cskh", "conversation_id": conv1, "nguoi_nhan": nv1,
            "tieu_de": "Gọi lại chị Hoa xác nhận mẫu", "uu_tien": "cao",
        })
        assert r_cskh.status_code == 201, r_cskh.text
        v_cskh = r_cskh.json()["id"]

        # TC-CV-12: trùng công việc đang mở cùng tiêu đề & đối tượng -> 409; đóng xong tạo lại được
        assert qt.post("/api/cong-viec", json={
            "nhom_viec": "cskh", "conversation_id": conv1, "tieu_de": "  gọi lại chị hoa xác nhận mẫu ",
        }).status_code == 409

        # TC-CV-13: trùng ĐÚNG đối tượng + hành động nghiệp vụ `huy_don` với đề xuất AI -> 409
        assert qt.post("/api/cong-viec", json={
            "nhom_viec": "don_hang", "order_id": don1, "conversation_id": conv1,
            "loai_xu_ly_don": "huy", "tieu_de": "Hủy đơn DH-CV-01",
        }).status_code == 409

        # Nhưng tiêu đề có chứa mã đơn `DH-CV-01` cho nghiệp vụ khác (hoặc không có loai_xu_ly_don='huy') -> KHÔNG chặn nhầm, chỉ cảnh báo
        r_don_ma = qt.post("/api/cong-viec", json={
            "nhom_viec": "don_hang", "order_id": don1, "conversation_id": conv1,
            "tieu_de": "Gọi xác nhận lại giờ giao đơn DH-CV-01",
        })
        assert r_don_ma.status_code == 201, r_don_ma.text
        assert r_don_ma.json()["canh_bao_de_xuat_cho"] == 1

        # TC-CV-08: tạo việc Đơn hàng khác bằng ma_don -> 201 (xử lý độc lập trên cùng đơn)
        r_don = qt.post("/api/cong-viec", json={
            "nhom_viec": "don_hang", "ma_don": "DH-CV-01",
            "tieu_de": "Xác nhận lại địa chỉ giao hàng", "uu_tien": "thuong",
        })
        assert r_don.status_code == 201, r_don.text

        # TC-CV-14: lọc theo nhom_viec, trang_thai=can_xu_ly, uu_tien 2 cấp, và giữ `dem`
        ds_cskh = qt.get("/api/cong-viec", params={"nhom_viec": "cskh", "trang_thai": "can_xu_ly"}).json()
        assert [x["id"] for x in ds_cskh["cong_viec"]] == [v_cskh]
        assert ds_cskh["cong_viec"][0]["uu_tien_hien_thi"] == "gap"
        assert ds_cskh["cong_viec"][0]["nhan_uu_tien"] == "Khẩn cấp"
        ds_don = qt.get("/api/cong-viec", params={"nhom_viec": "don_hang"}).json()
        assert len(ds_don["cong_viec"]) == 2
        assert ds_don["cong_viec"][0]["nhan_uu_tien"] == "Bình thường"
        assert ds_don["dem_nhom"]["cskh"] == 1 and ds_don["dem_nhom"]["don_hang"] == 2

        # Không từ chối nhầm yêu cầu khách hàng có từ khóa họp nhóm, nghỉ phép, tuyển dụng, mua văn phòng phẩm
        for idx, (td, mt) in enumerate((
            ("Đơn quà họp nhóm công ty ABC", "Khách đặt 20 phần cho buổi họp nhóm sáng thứ 2"),
            ("Giao hàng sau kỳ nghỉ phép", "Khách báo đang nghỉ phép nên nhận tuần sau"),
            ("Đồng phục sự kiện tuyển dụng", "Gọi xác nhận size áo cho đợt tuyển dụng và mua văn phòng phẩm"),
        )):
            r_hop_le = qt.post("/api/cong-viec", json={
                "nhom_viec": "cskh", "contact_id": kh1, "tieu_de": f"{td} #{idx}", "mo_ta": mt,
            })
            assert r_hop_le.status_code == 201, r_hop_le.text


def test_mot_don_hang_nhieu_ngoai_le_van_xu_ly_doc_lap(csdl_kiem_thu):
    from agent.operations import cong_viec as cv

    _dung_luoc_do(csdl_kiem_thu)

    async def setup(conn):
        _acc, _kh, conv = await _tao_kenh_ht_khach(conn, ext="ex-multi")
        don = await conn.fetchval(
            "INSERT INTO orders (ma_don, conversation_id, khach_ten, khach_sdt, khach_dia_chi, trang_thai, ma_van_don) "
            "VALUES ('DH-MULTI-01', $1::uuid, 'Chị Lan', '0901', 'HN', 'dang_giao', 'VD-MULTI-01') RETURNING id",
            conv,
        )
        return str(don)

    don_id = _chay(csdl_kiem_thu, setup)
    with TestClient(_app(csdl_kiem_thu, _sep())) as qt:
        v1 = qt.portal.call(lambda: cv.tao_tu_don_hang(
            "DH-MULTI-01", tieu_de="ERP lỗi đồng bộ DH-MULTI-01", mo_ta="x", khoa="don_hang:erp_loi:DH-MULTI-01",
        ))
        v2 = qt.portal.call(lambda: cv.tao_tu_van_chuyen(
            "DH-MULTI-01", tieu_de="Giao thất bại VD-MULTI-01", mo_ta="y", khoa="van_chuyen:that_bai:VD-MULTI-01",
        ))
        r3 = qt.post("/api/cong-viec", json={
            "nhom_viec": "don_hang", "order_id": don_id, "tieu_de": "Kiểm tra phí ship hoàn DH-MULTI-01",
        })
        assert v1 and v2 and v1 != v2 and r3.status_code == 201
        assert qt.put(f"/api/cong-viec/{v1}", json={"trang_thai": "xong", "ket_qua": "Đã đẩy lại ERP"}).status_code == 200
        # Hai việc còn lại vẫn mở độc lập
        mo = qt.get("/api/cong-viec", params={"order_id": don_id, "trang_thai": "can_xu_ly"}).json()["cong_viec"]
        assert {x["id"] for x in mo} == {v2, r3.json()["id"]}


# ------------------------------------------------------------------ S12 & S17a & Resolve Guard (TC-CV-15..18)

def test_tc_cv_15_s12_khong_tao_viec_cho_loi_ky_thuat_hoac_don_ket_thuc(csdl_kiem_thu, monkeypatch):
    from agent import db
    from agent.shipping.models import WebhookEventResult
    from agent.shipping.service import xu_ly_webhook_van_chuyen

    _dung_luoc_do(csdl_kiem_thu)
    app = _app(csdl_kiem_thu, _sep())
    monkeypatch.setattr("agent.shipping.service.kiem_bi_mat_webhook", lambda _h, _q="": (True, ""))
    with TestClient(app) as client:
        async def setup(conn):
            _acc, _kh, conv = await _tao_kenh_ht_khach(conn, ext="s12")
            await conn.execute(
                "INSERT INTO orders (ma_don, conversation_id, khach_ten, khach_sdt, khach_dia_chi, trang_thai, ma_van_don) "
                "VALUES ('DH-S12-XONG', $1::uuid, 'A', '0901', 'HN', 'da_giao', 'VD-XONG'), "
                "       ('DH-S12-MO',   $1::uuid, 'A', '0901', 'HN', 'dang_giao', 'VD-MO')",
                conv,
            )

        _chay(csdl_kiem_thu, setup)

        class FakeProvider:
            def __init__(self, res):
                self._res = res

            def parse_webhook(self, payload, headers):
                return self._res

        import agent.shipping.service as svc

        goc_get = svc.get_provider
        try:
            # 1) Đơn đã giao (terminal) nhận mã lạ -> KHÔNG tạo cong_viec
            svc.get_provider = lambda _n: FakeProvider(WebhookEventResult(
                hop_le=True, ma_van_don="VD-XONG", ma_don="DH-S12-XONG",
                trang_thai_goc="unknown_code", trang_thai_noi_bo=None,
            ))
            kq1 = client.portal.call(xu_ly_webhook_van_chuyen, "ghn", {}, {})
            assert kq1["ok"] is True and kq1["can_nguoi_xem"] is False

            # 2) Thiếu mã vận đơn / trạng thái rỗng -> KHÔNG tạo cong_viec
            svc.get_provider = lambda _n: FakeProvider(WebhookEventResult(
                hop_le=True, ma_van_don="", ma_don="DH-S12-MO",
                trang_thai_goc="", trang_thai_noi_bo=None,
            ))
            kq2 = client.portal.call(xu_ly_webhook_van_chuyen, "ghn", {}, {})
            assert kq2["ok"] is True and kq2["can_nguoi_xem"] is False

            assert client.portal.call(lambda: db.fetch("SELECT id FROM cong_viec")) == []

            # 3) Đơn đang giao có mã vận đơn hợp lệ + mã lạ -> vẫn tạo cong_viec nhóm don_hang
            svc.get_provider = lambda _n: FakeProvider(WebhookEventResult(
                hop_le=True, ma_van_don="VD-MO", ma_don="DH-S12-MO",
                trang_thai_goc="custom_hold", trang_thai_noi_bo=None,
            ))
            kq3 = client.portal.call(xu_ly_webhook_van_chuyen, "ghn", {}, {})
            assert kq3["ok"] is True and kq3["can_nguoi_xem"] is True
            rows = client.portal.call(lambda: db.fetch("SELECT nhom_viec, nguon FROM cong_viec"))
            assert len(rows) == 1 and rows[0]["nhom_viec"] == "don_hang" and rows[0]["nguon"] == "van_chuyen"
        finally:
            svc.get_provider = goc_get


def test_tc_cv_16_17_s17a_token_meta_thong_bao_va_chuyen_tiep_bug_tb_08(csdl_kiem_thu):
    from agent.operations import cong_viec as cv
    from agent.operations import thong_bao_noi_bo as tb

    _dung_luoc_do(csdl_kiem_thu)
    with TestClient(_app(csdl_kiem_thu, _sep())) as qt:
        async def setup(conn):
            acc_id = await conn.fetchval(
                "INSERT INTO channel_accounts (channel, display_name, status, external_account_id) "
                "VALUES ('facebook', 'Fanpage S17a', 'active', $1) RETURNING id",
                f"pg-{uuid4().hex[:8]}",
            )
            # Giả lập event token sắp hết hạn + công việc token cũ chưa đóng từ giai đoạn trước
            await conn.execute(
                "INSERT INTO events (kind, actor, detail) VALUES ('meta.token_sap_het', 'system', $1::jsonb)",
                {"account_id": str(acc_id), "kenh": "facebook", "ngay_con_lai": 3.0},
            )
            vid = await conn.fetchval(
                "INSERT INTO cong_viec (tieu_de, uu_tien, trang_thai, khoa_chong_trung) "
                "VALUES ('Đăng nhập Facebook lại', 'cao', 'moi', $1) RETURNING id",
                f"kenh:token_meta:{acc_id}:2026-12-01",
            )
            return str(acc_id), str(vid)

        acc_id, old_vid = _chay(csdl_kiem_thu, setup)
        assert not hasattr(cv, "tao_tu_kenh")

        # Phát thông báo cũ cho old_vid rồi kích hoạt bao_kenh_can_xac_thuc
        qt.portal.call(lambda: tb.bao_viec_chua_giao(old_vid, tieu_de_viec="Token cũ"))
        qt.portal.call(lambda: tb.bao_kenh_can_xac_thuc(
            acc_id, ten_tai_khoan="Fanpage S17a", kenh="facebook", ly_do="Token còn 3 ngày",
        ))
        qt.portal.call(lambda: tb.bao_kenh_can_xac_thuc(
            acc_id, ten_tai_khoan="Fanpage S17a", kenh="facebook", ly_do="Token còn 3 ngày",
        ))
        ds = qt.get("/api/toi/thong-bao").json()["thong_bao"]
        kenh_tb = [x for x in ds if x["loai"] == "kenh_can_xac_thuc"]
        assert len(kenh_tb) == 1
        assert kenh_tb[0]["nhom"] == "can_xu_ly"
        assert kenh_tb[0]["lien_ket"]["loai"] == "tai_khoan_kenh"
        assert not any(
            x["loai"] == "viec_chua_giao" and x["can_xu_ly"] and (x["lien_ket"] or {}).get("id") == old_vid
            for x in ds
        )


def test_tc_cv_18_resolve_guard_va_xac_nhan_don_giu_nguyen(csdl_kiem_thu):
    from agent import db
    from agent.omnichannel.handover import giai_quyet

    _dung_luoc_do(csdl_kiem_thu)

    async def setup(conn):
        _acc, _kh, conv = await _tao_kenh_ht_khach(conn, ext="rg")
        vid = await conn.fetchval(
            "INSERT INTO cong_viec (tieu_de, conversation_id, nhom_viec, trang_thai) "
            "VALUES ('Chăm sóc sau mua', $1::uuid, 'cskh', 'moi') RETURNING id",
            conv,
        )
        return conv, str(vid)

    conv, vid = _chay(csdl_kiem_thu, setup)

    async def kiem_resolve():
        async with db.pool().acquire() as conn:
            async with conn.transaction():
                return await giai_quyet.kiem_tra_dieu_kien_resolve(conn, UUID(conv))

    with TestClient(_app(csdl_kiem_thu, _sep())) as qt:
        try:
            qt.portal.call(kiem_resolve)
            raise AssertionError("Phải chặn resolve khi còn công việc mở")
        except giai_quyet.ConversationHasPendingTasksError:
            pass
        assert qt.put(f"/api/cong-viec/{vid}", json={"trang_thai": "xong", "ket_qua": "Đã xử lý xong"}).status_code == 200
        assert qt.portal.call(kiem_resolve) is True


# ------------------------------------------------------------------ Dữ liệu cũ & Giao diện mới (TC-CV-19..21)

def test_tc_cv_19_du_lieu_cu_khong_mat_va_van_dong_duoc(csdl_kiem_thu):
    _dung_luoc_do(csdl_kiem_thu)
    old_id = _chay(csdl_kiem_thu, lambda conn: conn.fetchval(
        "INSERT INTO cong_viec (tieu_de, nguon, uu_tien, trang_thai) "
        "VALUES ('Việc cũ không liên kết', 'nguoi', 'thap', 'moi') RETURNING id"
    ))
    with TestClient(_app(csdl_kiem_thu, _sep())) as qt:
        ds = qt.get("/api/cong-viec").json()
        assert len(ds["cong_viec"]) == 1
        row = ds["cong_viec"][0]
        assert row["du_lieu_cu"] is True
        assert row["nhom_viec"] == "du_lieu_cu"
        assert row["nhan_nhom_viec"] == "Dữ liệu cũ"
        assert row["uu_tien_hien_thi"] == "thuong"
        assert ds["dem_nhom"]["du_lieu_cu"] == 1
        # Dữ liệu cũ vẫn đóng và mở lại được bình thường
        assert qt.put(f"/api/cong-viec/{old_id}", json={"trang_thai": "xong", "ket_qua": "Đã đóng"}).status_code == 200


def test_tc_cv_20_21_goi_y_cskh_ngu_canh_don_va_giao_dien_tinh_gian(csdl_kiem_thu):
    _dung_luoc_do(csdl_kiem_thu)

    async def setup(conn):
        acc1, kh1, conv1 = await _tao_kenh_ht_khach(conn, ext="gy1", ten_khach="Chị Lan")
        _acc2, _kh2, _conv2 = await _tao_kenh_ht_khach(conn, ext="gy2", ten_khach="Anh Kênh Khác")
        don1 = await conn.fetchval(
            "INSERT INTO orders (ma_don, conversation_id, khach_ten, khach_sdt, khach_dia_chi, trang_thai, tong_tien) "
            "VALUES ('DH-GY-01', $1::uuid, 'Chị Lan', '0902', 'HN', 'moi', 300000) RETURNING id",
            conv1,
        )
        nv1 = await _tao_nhan_vien(conn, "lan_gy")
        await conn.execute("INSERT INTO account_memberships (account_id, user_id) VALUES ($1::uuid, $2::uuid)", acc1, nv1)
        return nv1, kh1, conv1, str(don1)

    nv1, _kh1, conv1, don1 = _chay(csdl_kiem_thu, setup)
    nv = nguoi_thu("cong_viec.doc", "cong_viec.sua", "hoi_thoai.doc", "don.doc", id=nv1, ten="lan_gy")
    with TestClient(_app(csdl_kiem_thu, nv)) as kh:
        gy = kh.get("/api/cong-viec/goi-y-cskh", params={"q": ""}).json()
        assert [x["id"] for x in gy["hoi_thoai"]] == [conv1]
        nc = kh.get("/api/cong-viec/ngu-canh-tao", params={"order_id": don1}).json()
        assert nc["nhom_mac_dinh"] == "don_hang" and nc["don"]["ma_don"] == "DH-GY-01"

    # Kiểm tra tĩnh giao diện mới (2 hàng điều khiển + dropdown Bộ lọc)
    ds_js = (ROOT / "dashboard" / "src" / "van-hanh/25-cong-viec.js").read_text(encoding="utf-8")
    ct_js = (ROOT / "dashboard" / "src" / "van-hanh/25b-cong-viec-chi-tiet.js").read_text(encoding="utf-8")
    tao_js = (ROOT / "dashboard" / "src" / "van-hanh/25c-cong-viec-tao.js").read_text(encoding="utf-8")
    don_js = (ROOT / "dashboard" / "src" / "thuong-mai/05a-don-chi-tiet.js").read_text(encoding="utf-8")
    assert "can_xu_ly" in ds_js and "cvxNhom" in ds_js and "cvxThanhLoc" in ds_js
    assert "cvxBtnLoc" in ds_js and "cvxLocKhung" in ds_js and "cvxLocDuLieuCu" in ds_js
    assert "CVX_NHANH" not in ds_js and 'id="cvxNhanh"' not in ds_js
    assert "cvxTienDo" not in ds_js and "cvxTienDo" not in ct_js
    assert 'data-don-tao-viec' in don_js
    assert 'name="nhom_viec"' in tao_js and "cvxTaoCskh" in tao_js and "cvxTaoDon" in tao_js
