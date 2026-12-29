"""
Regression test: đơn hàng tạo từ hội thoại phải lưu đúng nguồn kênh (`orders.channel`)
và trả đúng `channel` + `nen_tang` qua API `/api/orders` & hiển thị đúng `srcBadge`
cho Webchat, Zalo cá nhân, Zalo OA và Facebook/Messenger (không rơi về mặc định 'zalocrm').
"""
from __future__ import annotations

import asyncio
import json
import os
import subprocess
import uuid
from pathlib import Path
import pytest

from agent import db
from agent.api.commerce import don_kho
from agent.ai_agent import tools

KIEMTHU_URL = os.environ.get(
    "TEST_DATABASE_URL",
    "postgresql://agent:agent@127.0.0.1:5433/kiemthu",
)


@pytest.mark.parametrize(
    "conv_channel,conv_nen_tang,expected_channel,expected_badge",
    [
        ("webchat", "webchat", "webchat", "Web chat"),
        ("zalo_personal", "zalo_personal", "zalo_personal", "Zalo"),
        ("zalo_oa", None, "zalo_oa", "Zalo OA"),
        ("facebook", "facebookpage", "facebook", "Facebook"),
        ("messenger", "facebookpage", "messenger", "Facebook"),
    ],
)
def test_luu_don_moi_luu_dung_kenh_tu_hoi_thoai_va_tra_qua_api(
    monkeypatch, conv_channel, conv_nen_tang, expected_channel, expected_badge
):
    """
    Chạy trực tiếp trên PostgreSQL `kiemthu` (tự dọn sạch sau mỗi case):
    - `_luu_don_moi` đọc `conversations.channel` trong cùng giao dịch và lưu vào `orders.channel`.
    - `GET /api/orders` (`don_kho.list_orders`) trả đúng `channel` và `nen_tang`.
    - `srcBadge(o.channel, o.nen_tang)` hiển thị đúng nhãn tiếng Việt của từng kênh.
    """
    monkeypatch.setattr(db.settings, "database_url", KIEMTHU_URL)

    async def chay():
        await db.init_db()
        acc_id = uuid.uuid4()
        contact_id = uuid.uuid4()
        cp_id = uuid.uuid4()
        conv_id = uuid.uuid4()
        order_id = None
        try:
            await db.execute(
                """
                INSERT INTO channel_accounts (id, channel, external_account_id, display_name, status)
                VALUES ($1, $2, $3, $4, 'active')
                """,
                acc_id, conv_channel, f"test-{acc_id.hex[:8]}", f"Test {conv_channel}",
            )
            await db.execute(
                "INSERT INTO contacts (id) VALUES ($1)",
                contact_id,
            )
            await db.execute(
                """
                INSERT INTO contact_points (id, contact_id, channel_account_id, external_user_id)
                VALUES ($1, $2, $3, $4)
                """,
                cp_id, contact_id, acc_id, f"u-{conv_id.hex[:8]}",
            )
            await db.execute(
                """
                INSERT INTO conversations (id, account_id, contact_id, contact_point_id, channel, nen_tang, external_id, customer_name, customer_ref, status)
                VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, 'open')
                """,
                conv_id, acc_id, contact_id, cp_id, conv_channel, conv_nen_tang, f"ext-{conv_id.hex[:8]}", f"Khach {conv_channel}", f"ref-{conv_id.hex[:8]}",
            )
            kq = await tools._luu_don_moi(
                conversation_id=conv_id,
                khach_ten=f"Khach {conv_channel}",
                khach_sdt="0901234567",
                khach_dia_chi="123 Le Loi, Q1, TP.HCM",
                lines=[{"ma": "SP-TEST", "ten": "SP Test", "don_gia": 100000, "so_luong": 1, "thanh_tien": 100000}],
                tong=100000,
                trang_thai="da_chot",
                ghi_chu="regression channel source",
            )
            assert "row" in kq, f"Lưu đơn thất bại: {kq}"
            order_id = kq["row"]["id"]
            ma_don = kq["row"]["ma_don"]

            # 1. Xác minh trực tiếp trong CSDL `orders.channel` (không phải 'zalocrm')
            row_db = await db.fetchrow("SELECT channel FROM orders WHERE id = $1", order_id)
            db_channel = row_db["channel"]
            assert db_channel == expected_channel
            assert db_channel != "zalocrm"

            # 2. Xác minh qua API `don_kho.list_orders`
            fake_admin = {"id": str(uuid.uuid4()), "quyen": ["don.doc", "hoi_thoai.xem_tat_ca"]}
            orders = await don_kho.list_orders(status="all", limit=20, _quyen=fake_admin)
            found = next((o for o in orders if o["ma_don"] == ma_don), None)
            assert found is not None
            assert found["channel"] == expected_channel
            assert found["nen_tang"] == conv_nen_tang
            return found
        finally:
            if order_id is not None:
                await db.execute("DELETE FROM orders WHERE id = $1", order_id)
            await db.execute("DELETE FROM conversations WHERE id = $1", conv_id)
            await db.execute("DELETE FROM contact_points WHERE id = $1", cp_id)
            await db.execute("DELETE FROM contacts WHERE id = $1", contact_id)
            await db.execute("DELETE FROM channel_accounts WHERE id = $1", acc_id)
            await db.close_db()

    found = asyncio.run(chay())

    # 3. Xác minh Frontend `srcBadge(o.channel, o.nen_tang)` hiển thị đúng nhãn kênh
    js_path = Path(__file__).resolve().parents[3] / "dashboard" / "src" / "hoi-thoai/03-hoi-thoai.js"
    node_code = (
        "const fs = require('fs');"
        "const src = fs.readFileSync(process.argv[1], 'utf8');"
        "const esc = (s) => String(s ?? '');"
        "const m = src.slice(src.indexOf('const CHANNEL_LABEL'), src.indexOf('const CHO_LAU_PHUT'));"
        "eval(m);"
        "const o = JSON.parse(process.argv[2]);"
        "console.log(srcBadge(o.channel, o.nen_tang));"
    )
    html = subprocess.check_output(
        ["node", "-e", node_code, str(js_path), json.dumps({"channel": found["channel"], "nen_tang": found["nen_tang"]})],
        text=True,
    ).strip()
    assert f">{expected_badge}<" in html, f"Kỳ vọng nhãn '{expected_badge}', nhận được: {html}"
    assert "zalocrm" not in html.lower()


def test_luu_don_moi_tu_choi_khi_thieu_hoac_khong_ton_tai_hoi_thoai(monkeypatch):
    """BA-KENH-01.3: Thiếu `conversation_id`, UUID sai định dạng hoặc hội thoại không tồn tại
    thì phải từ chối tạo đơn — không dùng `channel` truyền ngoài hay âm thầm về `'khong_ro'`.
    """
    monkeypatch.setattr(db.settings, "database_url", KIEMTHU_URL)

    async def chay():
        await db.init_db()
        try:
            truoc = (await db.fetchrow("SELECT count(*) n FROM orders"))["n"]
            items = [{"ma": "SP", "ten": "SP", "don_gia": 10000, "so_luong": 1, "thanh_tien": 10000}]
            for bad_cid, ch in [
                (None, "webchat"),
                (None, None),
                ("khong-phai-uuid", "zalocrm"),
                (uuid.uuid4(), "zalo_personal"),
            ]:
                kq = await tools._luu_don_moi(
                    conversation_id=bad_cid, khach_ten="Test", khach_sdt="0901234568",
                    khach_dia_chi="123 Test, Q1", lines=items,
                    tong=10000, trang_thai="cho_duyet", ghi_chu=None, channel=ch,
                )
                assert kq["tao_duoc"] is False
                assert kq.get("can_chuyen_nhan_vien") is True
                assert "row" not in kq
            sau = (await db.fetchrow("SELECT count(*) n FROM orders"))["n"]
            assert sau == truoc
        finally:
            await db.close_db()

    asyncio.run(chay())


def test_src_badge_chuan_hoa_legacy_khong_mac_dinh_zalo():
    """`zalocrm` và `chatwoot` không xác minh được nền tảng phải hiển thị 'Chưa xác định', không mặc định Zalo/Webchat."""
    js_path = Path(__file__).resolve().parents[3] / "dashboard" / "src" / "hoi-thoai/03-hoi-thoai.js"
    node_code = (
        "const fs = require('fs');"
        "const src = fs.readFileSync(process.argv[1], 'utf8');"
        "const esc = (s) => String(s ?? '');"
        "const m = src.slice(src.indexOf('const CHANNEL_LABEL'), src.indexOf('const CHO_LAU_PHUT'));"
        "eval(m);"
        "console.log(JSON.stringify(["
        "  srcBadge('zalocrm', null),"
        "  srcBadge('zalocrm', ''),"
        "  srcBadge('zalocrm', 'zalo_personal'),"
        "  srcBadge('chatwoot', 'facebook'),"
        "  srcBadge('zalo_personal', null)"
        "]));"
    )
    out = subprocess.check_output(["node", "-e", node_code, str(js_path)], text=True).strip()
    badges = json.loads(out)
    assert ">Chưa xác định<" in badges[0] and "src--plain" in badges[0]
    assert ">Chưa xác định<" in badges[1] and "zalocrm" not in badges[1].lower()
    assert ">Zalo<" in badges[2]
    assert ">Facebook<" in badges[3]
    assert ">Zalo<" in badges[4]


def test_luu_don_moi_giu_nguyen_channel_goc_va_chan_khong_co_hoi_thoai(monkeypatch):
    """BA-KENH-01.3:
    - Đơn gắn hội thoại giữ nguyên nguồn kỹ thuật (`zalocrm`/`chatwoot`), không chuẩn hóa thành nhãn hiển thị.
    - Nguồn truyền từ ngoài (`channel=...`) KHÔNG ghi đè nguồn của hội thoại.
    - Ngoài hội thoại (`conversation_id=None` hoặc không tồn tại) phải bị từ chối kể cả khi truyền `channel`.
    """
    monkeypatch.setattr(db.settings, "database_url", KIEMTHU_URL)

    async def chay():
        await db.init_db()
        created_orders = []
        created_convs = []
        created_cps = []
        created_contacts = []
        created_accs = []
        try:
            async def tao_ht(ch: str, nen_tang: str | None) -> uuid.UUID:
                acc_id, c_id, cp_id, cv_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
                await db.execute(
                    "INSERT INTO channel_accounts (id, channel, external_account_id, display_name, status) "
                    "VALUES ($1, $2, $3, $4, 'active')",
                    acc_id, ch, f"ext-acc-{acc_id.hex[:8]}", f"TK {ch}",
                )
                await db.execute("INSERT INTO contacts (id) VALUES ($1)", c_id)
                await db.execute(
                    "INSERT INTO contact_points (id, contact_id, channel_account_id, external_user_id) "
                    "VALUES ($1, $2, $3, $4)",
                    cp_id, c_id, acc_id, f"u-{cv_id.hex[:8]}",
                )
                await db.execute(
                    "INSERT INTO conversations (id, account_id, contact_id, contact_point_id, channel, nen_tang, external_id, customer_name, customer_ref, status) "
                    "VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, 'open')",
                    cv_id, acc_id, c_id, cp_id, ch, nen_tang, f"ext-{cv_id.hex[:8]}", "Khach Test", f"ref-{cv_id.hex[:8]}",
                )
                created_accs.append(acc_id)
                created_contacts.append(c_id)
                created_cps.append(cp_id)
                created_convs.append(cv_id)
                return cv_id

            cv_crm = await tao_ht("zalocrm", "zalo_personal")
            cv_cw = await tao_ht("chatwoot", "instagram")
            cv_fb = await tao_ht("facebook", "facebookpage")
            item = [{"ma": "SP-13", "ten": "SP 13", "don_gia": 50000, "so_luong": 1, "thanh_tien": 50000}]

            # 1. Adapter cũ trên hội thoại: lưu nguyên 'zalocrm'/'chatwoot' trong DB, không đổi thành 'Zalo'/'instagram'
            r_crm = await tools._luu_don_moi(
                conversation_id=cv_crm, khach_ten="K CRM", khach_sdt="0901111111",
                khach_dia_chi="123 Test, Q1", lines=item, tong=50000, trang_thai="da_chot", ghi_chu=None,
            )
            created_orders.append(r_crm["row"]["id"])
            assert await db.fetchrow("SELECT channel FROM orders WHERE id = $1", r_crm["row"]["id"]) == {"channel": "zalocrm"}

            r_cw = await tools._luu_don_moi(
                conversation_id=cv_cw, khach_ten="K CW", khach_sdt="0901111112",
                khach_dia_chi="123 Test, Q1", lines=item, tong=50000, trang_thai="da_chot", ghi_chu=None,
            )
            created_orders.append(r_cw["row"]["id"])
            assert await db.fetchrow("SELECT channel FROM orders WHERE id = $1", r_cw["row"]["id"]) == {"channel": "chatwoot"}

            # 2. Có cả conversation_id và tham số channel ngoài -> giữ nguyên conversations.channel
            r_fb = await tools._luu_don_moi(
                conversation_id=cv_fb, khach_ten="K FB", khach_sdt="0901111113",
                khach_dia_chi="123 Test, Q1", lines=item, tong=50000, trang_thai="da_chot", ghi_chu=None,
                channel="webchat",
            )
            created_orders.append(r_fb["row"]["id"])
            assert await db.fetchrow("SELECT channel FROM orders WHERE id = $1", r_fb["row"]["id"]) == {"channel": "facebook"}

            # 3. Ngoài hội thoại hoặc UUID không tồn tại -> TỪ CHỐI dù truyền channel hợp lệ hay trắng
            r_ig = await tools._luu_don_moi(
                conversation_id=None, khach_ten="K IG", khach_sdt="0901111114",
                khach_dia_chi="123 Test, Q1", lines=item, tong=50000, trang_thai="cho_duyet", ghi_chu=None,
                channel="instagram",
            )
            assert r_ig["tao_duoc"] is False and r_ig.get("can_chuyen_nhan_vien") is True

            r_ws = await tools._luu_don_moi(
                conversation_id=uuid.uuid4(), khach_ten="K WS", khach_sdt="0901111115",
                khach_dia_chi="123 Test, Q1", lines=item, tong=50000, trang_thai="cho_duyet", ghi_chu=None,
                channel="   ",
            )
            assert r_ws["tao_duoc"] is False and r_ws.get("can_chuyen_nhan_vien") is True
        finally:
            for oid in created_orders:
                await db.execute("DELETE FROM orders WHERE id = $1", oid)
            for cv_id in created_convs:
                await db.execute("DELETE FROM conversations WHERE id = $1", cv_id)
            for cp_id in created_cps:
                await db.execute("DELETE FROM contact_points WHERE id = $1", cp_id)
            for c_id in created_contacts:
                await db.execute("DELETE FROM contacts WHERE id = $1", c_id)
            for acc_id in created_accs:
                await db.execute("DELETE FROM channel_accounts WHERE id = $1", acc_id)
            await db.close_db()

    asyncio.run(chay())


def test_csdl_khoi_tao_moi_orders_channel_default_khong_ro(csdl_kiem_thu, monkeypatch):
    """BA-KENH-01.3: CSDL khởi tạo mới (schema.sql + migrations) dùng DEFAULT 'khong_ro' cho orders.channel."""
    root = Path(__file__).resolve().parents[3]
    schema_sql = (root / "agent" / "schema.sql").read_text(encoding="utf-8")
    mig_0073 = (root / "agent" / "migrations" / "versions" / "0075_nguon_mac_dinh_don_hang.sql").read_text(encoding="utf-8")

    assert "channel         TEXT NOT NULL DEFAULT 'khong_ro'" in schema_sql
    assert "DEFAULT 'zalocrm'" not in schema_sql
    assert "ALTER TABLE orders" in mig_0073 and "SET DEFAULT 'khong_ro'" in mig_0073
    assert "UPDATE " not in mig_0073.upper() and "DELETE " not in mig_0073.upper()

    monkeypatch.setattr(db.settings, "database_url", csdl_kiem_thu)

    async def chay():
        db._pool = None
        await db.init_db()
        try:
            col = await db.fetchrow(
                """
                SELECT data_type, is_nullable, column_default
                FROM information_schema.columns
                WHERE table_schema = 'public' AND table_name = 'orders' AND column_name = 'channel'
                """
            )
            assert col is not None
            assert col["data_type"] == "text"
            assert col["is_nullable"] == "NO"
            assert "'khong_ro'" in (col["column_default"] or "")
            assert "zalocrm" not in (col["column_default"] or "")

            inserted = await db.fetchrow(
                """
                INSERT INTO orders (ma_don, khach_ten, khach_sdt, khach_dia_chi)
                VALUES ('DH-FRESH-01', 'Khách Mới', '0901234567', 'TP.HCM')
                RETURNING channel
                """
            )
            assert inserted["channel"] == "khong_ro"

            mig_row = await db.fetchrow(
                "SELECT version, name FROM schema_migrations WHERE version = '0075'"
            )
            assert mig_row is not None
        finally:
            await db.close_db()

    asyncio.run(chay())


def test_nang_cap_migration_0073_bao_toan_lich_su_va_giu_hanh_vi(csdl_kiem_thu, monkeypatch):
    """BA-KENH-01.3:
    1. Mô phỏng CSDL trước 0073 (DEFAULT 'zalocrm' + đơn 'zalocrm' lịch sử + đơn 'phong_thu').
    2. Nâng cấp qua migration runner (áp 0073) và chạy lại lần hai (idempotent).
    3. Verify DEFAULT mới = 'khong_ro' khi INSERT bỏ qua `channel`; NOT NULL & TEXT giữ nguyên.
    4. Verify toàn bộ đơn 'zalocrm' lịch sử giữ nguyên 100%, không bị UPDATE/backfill.
    5. Verify lọc/hiển thị BA-KENH-01.1, cách ly Phòng thử BA-KENH-01.2 và RBAC/account_memberships giữ nguyên.
    """
    import base64
    import secrets
    import asyncpg
    from fastapi.testclient import TestClient
    import agent.main as main
    from agent.config import settings
    from agent.migrations.runner import apply_all, apply_migrations, discover_migrations
    from tests.integration.ai.test_nghiem_thu_saas import _nhan_vien_moi, _quan_tri_vao

    root = Path(__file__).resolve().parents[3]
    schema_sql = (root / "agent" / "schema.sql").read_text(encoding="utf-8")

    ids: dict[str, uuid.UUID] = {}

    async def chuan_bi_truoc_0073():
        conn = await asyncpg.connect(csdl_kiem_thu)
        await conn.set_type_codec("jsonb", encoder=json.dumps, decoder=json.loads, schema="pg_catalog")
        try:
            await conn.execute(schema_sql)
            # Mô phỏng CSDL trước BA-KENH-01.3: áp mọi migration < 0075 và giữ DEFAULT cũ 'zalocrm'
            pre_migs = [m for m in discover_migrations() if m.version < "0075"]
            await apply_migrations(conn, pre_migs)
            await conn.execute("ALTER TABLE orders ALTER COLUMN channel SET DEFAULT 'zalocrm'")

            truoc_0073 = await conn.fetchval(
                """
                INSERT INTO orders (ma_don, khach_ten, khach_sdt, khach_dia_chi)
                VALUES ('DH-PRE-0073', 'Khách Trước 0073', '0902000001', 'Hà Nội')
                RETURNING channel
                """
            )
            assert truoc_0073 == "zalocrm"

            # Tài khoản & hội thoại lịch sử + Phòng thử
            ids["tk_crm"] = await conn.fetchval(
                "INSERT INTO channel_accounts (channel, display_name, status, external_account_id) "
                "VALUES ('zalocrm', 'CRM Lịch Sử', 'disabled', 'crm-mig-1') RETURNING id"
            )
            ids["tk_zl"] = await conn.fetchval(
                "INSERT INTO channel_accounts (channel, display_name, status, external_account_id) "
                "VALUES ('zalo_personal', 'Zalo Thật', 'active', 'zl-mig-1') RETURNING id"
            )
            ids["tk_pt"] = await conn.fetchval(
                "INSERT INTO channel_accounts (channel, display_name, status, external_account_id) "
                "VALUES ('phong_thu', 'Phòng Thử', 'active', 'phong-thu') RETURNING id"
            )

            async def tao_ht(tk_id, ch, nen_tang, ten):
                c_id = await conn.fetchval("INSERT INTO contacts DEFAULT VALUES RETURNING id")
                cp_id = await conn.fetchval(
                    "INSERT INTO contact_points (contact_id, channel_account_id, external_user_id) VALUES ($1,$2,$3) RETURNING id",
                    c_id, tk_id, f"u-{c_id.hex[:8]}",
                )
                return await conn.fetchval(
                    "INSERT INTO conversations (account_id, contact_id, contact_point_id, channel, nen_tang, external_id, customer_name, customer_ref, status) "
                    "VALUES ($1,$2,$3,$4,$5,$6,$7,$6,'open') RETURNING id",
                    tk_id, c_id, cp_id, ch, nen_tang, f"ext-{c_id.hex[:8]}", ten,
                )

            ids["cv_crm_zl"] = await tao_ht(ids["tk_crm"], "zalocrm", "zalo_personal", "Khách CRM ZL")
            ids["cv_crm_unk"] = await tao_ht(ids["tk_crm"], "zalocrm", None, "Khách CRM Mù")
            ids["cv_zl"] = await tao_ht(ids["tk_zl"], "zalo_personal", "zalo_personal", "Khách Zalo Thật")
            ids["cv_pt"] = await tao_ht(ids["tk_pt"], "phong_thu", "phong_thu", "Khách Phòng Thử")

            items = [{"ma": "SP-MIG", "ten": "SP Migration", "don_gia": 100000, "so_luong": 1, "thanh_tien": 100000}]
            ids["ord_crm_zl"] = await conn.fetchval(
                "INSERT INTO orders (ma_don, conversation_id, channel, khach_ten, khach_sdt, khach_dia_chi, items, tong_tien, trang_thai) "
                "VALUES ('DH-HIST-ZL', $1, 'zalocrm', 'Khách CRM ZL', '0901000001', 'HN', $2::jsonb, 100000, 'cho_duyet') RETURNING id",
                ids["cv_crm_zl"], items,
            )
            ids["ord_crm_unk"] = await conn.fetchval(
                "INSERT INTO orders (ma_don, conversation_id, channel, khach_ten, khach_sdt, khach_dia_chi, items, tong_tien, trang_thai) "
                "VALUES ('DH-HIST-UNK', $1, 'zalocrm', 'Khách CRM Mù', '0901000002', 'HN', $2::jsonb, 100000, 'da_chot') RETURNING id",
                ids["cv_crm_unk"], items,
            )
            ids["ord_crm_orphan"] = await conn.fetchval(
                "INSERT INTO orders (ma_don, conversation_id, channel, khach_ten, khach_sdt, khach_dia_chi, items, tong_tien, trang_thai) "
                "VALUES ('DH-HIST-ORPHAN', NULL, 'zalocrm', 'Khách CRM Rời', '0901000003', 'HN', $1::jsonb, 100000, 'da_chot') RETURNING id",
                items,
            )
            ids["ord_zl"] = await conn.fetchval(
                "INSERT INTO orders (ma_don, conversation_id, channel, khach_ten, khach_sdt, khach_dia_chi, items, tong_tien, trang_thai) "
                "VALUES ('DH-ZL-REAL', $1, 'zalo_personal', 'Khách Zalo Thật', '0901000005', 'HN', $2::jsonb, 100000, 'da_chot') RETURNING id",
                ids["cv_zl"], items,
            )
            ids["ord_pt"] = await conn.fetchval(
                "INSERT INTO orders (ma_don, conversation_id, channel, khach_ten, khach_sdt, khach_dia_chi, items, tong_tien, trang_thai) "
                "VALUES ('DH-PT-013', $1, 'phong_thu', 'Khách PT', '0901000004', 'HN', $2::jsonb, 100000, 'cho_duyet') RETURNING id",
                ids["cv_pt"], items,
            )
            rows_before = await conn.fetch(
                "SELECT id, ma_don, channel, tong_tien, trang_thai, updated_at FROM orders ORDER BY ma_don"
            )
            return {r["ma_don"]: dict(r) for r in rows_before}
        finally:
            await conn.close()

    before = asyncio.run(chuan_bi_truoc_0073())

    # Nâng cấp thật khi app khởi động (db.init_db -> schema.sql + apply_all áp 0073)
    khoa = base64.b64encode(secrets.token_bytes(32)).decode()
    monkeypatch.setattr(settings, "database_url", csdl_kiem_thu)
    monkeypatch.setattr(settings, "credential_master_keys", f"1:{khoa}")
    monkeypatch.setattr(settings, "credential_active_key_version", 1)
    monkeypatch.setattr(main, "nen_chay_vong_nen", lambda *a, **k: False)
    db._pool = None

    with TestClient(main.app) as client:
        async def kiem_tra_csdl_va_idempotent():
            # Chạy apply_all lần thứ 2 để xác nhận idempotent
            async with db.pool().acquire() as conn:
                await apply_all(conn)

            col = await db.fetchrow(
                "SELECT data_type, is_nullable, column_default FROM information_schema.columns "
                "WHERE table_schema = 'public' AND table_name = 'orders' AND column_name = 'channel'"
            )
            assert col["data_type"] == "text"
            assert col["is_nullable"] == "NO"
            assert "'khong_ro'" in (col["column_default"] or "")

            sau_0073 = (await db.fetchrow(
                "INSERT INTO orders (ma_don, khach_ten, khach_sdt, khach_dia_chi) "
                "VALUES ('DH-POST-0073', 'Khách Sau 0073', '0902000002', 'TP.HCM') RETURNING channel"
            ))["channel"]
            assert sau_0073 == "khong_ro"

            rows_after = await db.fetch(
                "SELECT id, ma_don, channel, tong_tien, trang_thai, updated_at FROM orders WHERE ma_don IN ('DH-PRE-0073','DH-HIST-ZL','DH-HIST-UNK','DH-HIST-ORPHAN')"
            )
            after_map = {r["ma_don"]: dict(r) for r in rows_after}
            for ma in ("DH-PRE-0073", "DH-HIST-ZL", "DH-HIST-UNK", "DH-HIST-ORPHAN"):
                assert after_map[ma] == before[ma], f"Đơn lịch sử {ma} bị thay đổi sau migration 0073!"

        client.portal.call(kiem_tra_csdl_va_idempotent)

        qt = _quan_tri_vao(client)

        # Kiểm tra hiển thị & lọc BA-KENH-01.1 và cách ly Phòng thử BA-KENH-01.2
        bang = qt.get("/api/orders/bang").json()
        assert "zalocrm" not in bang["kenh_co"] and "phong_thu" not in bang["kenh_co"]
        zl_items = qt.get("/api/orders/bang?kenh_nen_tang=zalo_personal").json()["items"]
        assert any(o["ma_don"] == "DH-HIST-ZL" and o["channel"] == "zalocrm" for o in zl_items)

        kr_items = qt.get("/api/orders/bang?kenh_nen_tang=khong_ro").json()["items"]
        kr_mas = {o["ma_don"] for o in kr_items}
        assert {"DH-HIST-UNK", "DH-HIST-ORPHAN", "DH-POST-0073", "DH-PRE-0073"} <= kr_mas
        assert "DH-PT-013" not in {o["ma_don"] for o in bang["items"]}

        # Chốt cách ly Phòng thử khi ghi
        assert qt.post(f"/api/orders/{ids['ord_pt']}/approve").status_code == 404
        assert qt.post(f"/api/orders/{ids['ord_pt']}/cancel").status_code == 404
        assert qt.post(f"/api/orders/{ids['ord_pt']}/da-thu-tien", json={"so_tien": 100000}).status_code == 404

        # Bảo toàn RBAC & account_memberships trên dữ liệu sau migration 0073
        r_role = qt.post(
            "/api/vai-tro",
            json={"ten": "NV Đơn Test", "quyen": ["don.doc", "don.sua"]},
        )
        assert r_role.status_code in (200, 201), r_role.text
        nv_id, nv = _nhan_vien_moi(qt, "nv_mig_0073", vai_tro="NV Đơn Test")
        r_kenh = qt.put(
            f"/api/nguoi-dung/{nv_id}/kenh",
            json={"kenh": [str(ids["tk_zl"])]},
        )
        assert r_kenh.status_code == 200, r_kenh.text

        # nv chỉ thuộc tk_zl -> thấy đơn thật thuộc tk_zl (200), bị chặn 404 với đơn thuộc tk_crm và Phòng thử
        assert nv.get(f"/api/orders/{ids['ord_zl']}").status_code == 200
        assert nv.get(f"/api/orders/{ids['ord_crm_zl']}").status_code == 404
        assert nv.post(f"/api/orders/{ids['ord_crm_zl']}/approve").status_code == 404
        assert nv.post(f"/api/orders/{ids['ord_pt']}/approve").status_code == 404
        nv_bang = nv.get("/api/orders/bang").json()["items"]
        nv_mas = {o["ma_don"] for o in nv_bang}
        assert "DH-ZL-REAL" in nv_mas
        assert "DH-HIST-ZL" not in nv_mas
        assert "DH-PT-013" not in nv_mas


def test_quy_tac_tao_don_moi_va_vong_doi_pdpd(app_that, monkeypatch):
    """BA-KENH-01.3 hoàn thiện quy tắc tạo đơn mới & bảo toàn vòng đời PDPD:
    1. AI tạo đơn từ hội thoại hợp lệ (Tự động) -> kế thừa đúng channel hội thoại, giữ kho, đẩy ERP.
    2. AI đề xuất (Gợi ý) -> nhân viên duyệt -> tạo đơn kế thừa đúng channel hội thoại.
    3. Thiếu `conversation_id` hoặc `conversation_id` không tồn tại -> từ chối, KHÔNG đổi kho/đơn/ERP/outbox/thông báo.
    4. Phòng thử vẫn mô phỏng bình thường, không tạo đơn thật hay trừ kho.
    5. Xóa hội thoại theo PDPD chuyển `orders.conversation_id` về NULL (`ON DELETE SET NULL`), bảo toàn chứng từ & quyền đọc.
    """
    from types import SimpleNamespace
    from agent import runtime
    from agent.security import du_lieu_ca_nhan
    from agent.ai_agent.playground import phong_thu_phien
    from agent.evaluation import thu_nghiem
    from agent.erp import day_don, nha_may
    from tests.integration.ai.test_nghiem_thu_saas import _quan_tri_vao

    sp = {"ma": "SP-RULE", "ten": "Kem Dưỡng Rule", "gia": 150000}
    erp_calls: list[str] = []

    class _CongGia:
        async def ton_kho(self, ma, bo_qua_cache=False):
            return SimpleNamespace(ban_duoc=20)

    async def _fake_catalog():
        return {"san_pham": [sp]}

    async def _fake_day_don(order_id, *, ma_don, **kw):
        erp_calls.append(ma_don)
        return SimpleNamespace(ket_cuc="da_dong_bo", erp_ma_don=f"SO-{ma_don}")

    async def _fake_erp_an_danh(so: str):
        return {"ap_dung": False, "da_lam": True, "so_ban_ghi": 0, "ghi_chu": ""}

    monkeypatch.setattr(nha_may, "cong", lambda: _CongGia())
    monkeypatch.setattr(tools, "_catalog_song", _fake_catalog)
    monkeypatch.setattr(day_don, "day_don_da_luu", _fake_day_don)
    monkeypatch.setattr(du_lieu_ca_nhan, "an_danh_ben_erp", _fake_erp_an_danh)
    monkeypatch.setattr(tools.settings, "nguong_tu_chot_vnd", 10_000_000)

    qt_a = _quan_tri_vao(app_that, "sep_pdpd_a")
    qt_b = _quan_tri_vao(app_that, "sep_pdpd_b")

    async def seed():
        await db.execute(
            "INSERT INTO ton_kho (ma, so_luong) VALUES ('SP-RULE', 20) "
            "ON CONFLICT (ma) DO UPDATE SET so_luong = 20"
        )
        tk_zl = (await db.fetchrow(
            "INSERT INTO channel_accounts (channel, display_name, status, external_account_id) "
            "VALUES ('zalo_personal', 'Zalo Rule', 'active', 'zl-rule-1') RETURNING id"
        ))["id"]
        tk_ig = (await db.fetchrow(
            "INSERT INTO channel_accounts (channel, display_name, status, external_account_id) "
            "VALUES ('instagram', 'IG Rule', 'active', 'ig-rule-1') RETURNING id"
        ))["id"]

        async def tao_ht(tk_id, ch, ten, sdt=None):
            c_id = (await db.fetchrow(
                "INSERT INTO contacts (display_name, phone) VALUES ($1, $2) RETURNING id",
                ten, sdt,
            ))["id"]
            cp_id = (await db.fetchrow(
                "INSERT INTO contact_points (contact_id, channel_account_id, external_user_id) VALUES ($1,$2,$3) RETURNING id",
                c_id, tk_id, f"u-{c_id.hex[:8]}",
            ))["id"]
            return (await db.fetchrow(
                "INSERT INTO conversations (account_id, contact_id, contact_point_id, channel, nen_tang, external_id, customer_name, customer_ref, status) "
                "VALUES ($1,$2,$3,$4,$4,$5,$6,$5,'open') RETURNING id",
                tk_id, c_id, cp_id, ch, f"ext-{c_id.hex[:8]}", ten,
            ))["id"]

        return {
            "cv_zl": await tao_ht(tk_zl, "zalo_personal", "Chị Mai Zalo", "0912345678"),
            "cv_ig": await tao_ht(tk_ig, "instagram", "Bạn Linh IG", "0987654321"),
        }

    ctx = app_that.portal.call(seed)

    # 1. AI tạo đơn trực tiếp từ hội thoại hợp lệ (Tự động)
    monkeypatch.setitem(runtime.STATE, "mode", "auto")
    args_zl = {
        "items": [{"ten_san_pham": sp["ten"], "so_luong": 1}],
        "khach_ten": "Chị Mai",
        "khach_sdt": "0912345678",
        "khach_dia_chi": "12 Lê Lợi, Phường Bến Thành, TP Hồ Chí Minh",
        "khach_da_xac_nhan": True, "tong_da_bao": 10_000_000,
    }
    kq_zl = app_that.portal.call(lambda: tools.run_tool("tao_don_hang", dict(args_zl), ctx["cv_zl"]))
    assert kq_zl["tao_duoc"] is True, kq_zl
    assert len(erp_calls) == 1

    # 2. AI đề xuất ở chế độ Gợi ý -> nhân viên duyệt tạo đơn
    monkeypatch.setitem(runtime.STATE, "mode", "assist")
    args_ig = {
        "items": [{"ten_san_pham": sp["ten"], "so_luong": 1}],
        "khach_ten": "Bạn Linh",
        "khach_sdt": "0987654321",
        "khach_dia_chi": "5 Nguyễn Huệ, Phường Sài Gòn, TP.HCM",
        "khach_da_xac_nhan": True, "tong_da_bao": 10_000_000,
    }
    kq_dx = app_that.portal.call(lambda: tools.run_tool("tao_don_hang", dict(args_ig), ctx["cv_ig"]))
    assert kq_dx["da_de_xuat"] is True and kq_dx["tao_duoc"] is False
    r_duyet = qt_a.post(f"/api/ai-de-xuat/{kq_dx['de_xuat_id']}/duyet")
    assert r_duyet.status_code == 200, r_duyet.text
    assert r_duyet.json()["ok"] is True
    assert r_duyet.json()["trang_thai"] == "da_thuc_hien"
    assert len(erp_calls) == 2

    async def snapshot_he_thong():
        return {
            "orders": (await db.fetchrow("SELECT count(*) n FROM orders"))["n"],
            "ton": (await db.fetchrow("SELECT so_luong FROM ton_kho WHERE ma = 'SP-RULE'"))["so_luong"],
            "bien_dong": (await db.fetchrow("SELECT count(*) n FROM kho_bien_dong"))["n"],
            "outbox": (await db.fetchrow("SELECT count(*) n FROM outbox_jobs"))["n"],
            "thong_bao": (await db.fetchrow("SELECT count(*) n FROM thong_bao"))["n"],
            "de_xuat": (await db.fetchrow("SELECT count(*) n FROM ai_de_xuat"))["n"],
            "ch_zl": (await db.fetchrow("SELECT channel FROM orders WHERE ma_don = $1", kq_zl["ma_don"]))["channel"],
            "ch_ig": (await db.fetchrow("SELECT channel FROM orders WHERE conversation_id = $1", ctx["cv_ig"]))["channel"],
        }

    truoc_chan = app_that.portal.call(snapshot_he_thong)
    assert truoc_chan["orders"] == 2
    assert truoc_chan["ton"] == 18
    assert truoc_chan["ch_zl"] == "zalo_personal"
    assert truoc_chan["ch_ig"] == "instagram"

    # 3. Từ chối khi thiếu hoặc không tồn tại conversation_id -> 0 tác dụng phụ
    monkeypatch.setitem(runtime.STATE, "mode", "auto")
    for bad_cid in (None, uuid.uuid4()):
        kq_bad_tool = app_that.portal.call(lambda bc=bad_cid: tools.run_tool("tao_don_hang", dict(args_zl), bc))
        assert kq_bad_tool["tao_duoc"] is False and kq_bad_tool.get("can_chuyen_nhan_vien") is True
        kq_bad_fn = app_that.portal.call(lambda bc=bad_cid: tools._tao_don_hang(dict(args_zl), [sp], bc))
        assert kq_bad_fn["tao_duoc"] is False and kq_bad_fn.get("can_chuyen_nhan_vien") is True

    sau_chan = app_that.portal.call(snapshot_he_thong)
    assert sau_chan == truoc_chan
    assert len(erp_calls) == 2

    # 4. Phòng thử vẫn mô phỏng bình thường, không tạo đơn hay trừ kho
    conv_pt = app_that.portal.call(lambda: phong_thu_phien.hoi_thoai_thu("pt-rule-1"))
    with thu_nghiem.bat_thu():
        kq_pt = app_that.portal.call(lambda: tools.run_tool("tao_don_hang", dict(args_zl), conv_pt))
    assert kq_pt.get("thu_nghiem") is True
    assert app_that.portal.call(snapshot_he_thong) == truoc_chan
    assert len(erp_calls) == 2

    # 5. Xóa hội thoại theo PDPD giữ nguyên chứng từ orders (`conversation_id = NULL`, ON DELETE SET NULL)
    assert qt_a.post("/api/pdpd/0912345678/xin-duyet", json={"ly_do": "Khách yêu cầu xóa dữ liệu"}).status_code == 200
    jobs = qt_b.get("/api/data-retention/jobs").json()["jobs"]
    jid = next(j["id"] for j in jobs if j["status"] == "pending_approval")
    assert qt_b.post(f"/api/data-retention/jobs/{jid}/approve").status_code == 200
    r_xoa = qt_a.post("/api/pdpd/0912345678/xoa", json={"ly_do": "Xóa theo yêu cầu", "xac_nhan_sdt": "0912345678"})
    assert r_xoa.status_code == 200, r_xoa.text
    assert r_xoa.json()["da_xoa"] is True

    async def kiem_sau_pdpd():
        don = await db.fetchrow(
            "SELECT conversation_id, channel, khach_ten, tong_tien FROM orders WHERE ma_don = $1",
            kq_zl["ma_don"],
        )
        ht = await db.fetchrow("SELECT id FROM conversations WHERE id = $1", ctx["cv_zl"])
        return don, ht

    don_sau, ht_sau = app_that.portal.call(kiem_sau_pdpd)
    assert ht_sau is None
    assert don_sau is not None
    assert don_sau["conversation_id"] is None
    assert don_sau["channel"] == "zalo_personal"
    assert don_sau["tong_tien"] == 150000
    # Đơn sau PDPD (conversation_id=NULL) vẫn đọc được trên bảng đơn hàng theo quyền hợp lệ
    bang_sau = qt_a.get("/api/orders/bang").json()["items"]
    assert any(o["ma_don"] == kq_zl["ma_don"] and o["conversation_id"] is None for o in bang_sau)
