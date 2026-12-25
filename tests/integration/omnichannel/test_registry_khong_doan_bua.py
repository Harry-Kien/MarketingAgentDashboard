"""
Bộ đăng ký kênh không được ĐOÁN khi gặp tên lạ. Không gọi API, không cần CSDL.

VÌ SAO
------
`registry.get()` từng trả adapter ZaloCRM cho mọi tên không khớp. Chỗ duy
nhất còn đưa tên tuỳ ý vào đó là `/webhook/{kenh}`, với `kenh` lấy thẳng từ
URL. Nghĩa là một POST tới `/webhook/webchat` (đúng secret, sai tên kênh)
được parse bằng adapter ZaloCRM và gán vào tài khoản ZaloCRM — tin sai chỗ
hoặc biến mất, không lỗi, không nhật ký. Đúng kiểu hỏng im lặng mà CLAUDE.md
xếp lên đầu.

Cùng file: `aclose` phải nằm trong hợp đồng `ChannelAdapter`, vì
`registry.dong_tat_ca()` gọi nó cho mọi adapter mà không phòng bị.
"""
from __future__ import annotations

import asyncio

import pytest
from fastapi.testclient import TestClient

from agent.channels import registry
from agent.channels.base import ChannelAdapter, Delivery


def test_ten_la_thi_nem_khong_tra_zalocrm():
    with pytest.raises(registry.KenhKhongTonTai):
        registry.get("kenh_khong_ton_tai")


def test_ten_dung_van_tra_adapter():
    assert registry.get("zalo_oa").name == "zalo_oa"
    assert registry.get("messenger").name == "messenger"


def test_chatwoot_va_zalocrm_da_go_khoi_registry_va_factory(monkeypatch):
    """TECH-04.2 & TECH-04.3: Chatwoot và ZaloCRM legacy đã gỡ khỏi registry, factory, webhook, polling và API."""
    from agent import main
    from agent.channels import factory
    from agent.config import settings
    from agent.main import app
    from agent.omnichannel.accounts.accounts import Channel

    for ten in ("chatwoot", "zalocrm"):
        with pytest.raises(registry.KenhKhongTonTai):
            registry.get(ten)
        assert ten not in registry.tat_ca()
        assert ten not in registry.dang_bat()
    assert Channel.LEGACY_CHATWOOT not in factory._LEGACY_ADAPTERS
    assert Channel.LEGACY_ZALOCRM not in factory._LEGACY_ADAPTERS
    assert not hasattr(main, "poll_loop")
    assert not hasattr(main, "nen_chay_poller_legacy")
    assert not hasattr(registry, "keo_tin_moi")

    # Toàn bộ 7 kênh native (gồm Zalo cá nhân Sidecar) vẫn giữ nguyên.
    assert set(factory._NATIVE_ADAPTERS) == {
        Channel.FACEBOOK, Channel.ZALO_OA, Channel.INSTAGRAM,
        Channel.WHATSAPP, Channel.ZALO_PERSONAL, Channel.WEBCHAT, Channel.TELEGRAM,
    }
    duong = {r.path for r in app.routes if hasattr(r, "path")}
    assert "/cable" not in duong
    assert "/webhook" not in duong
    assert "/api/zalo/accounts" not in duong
    assert "/api/zalo/account" not in duong

    monkeypatch.setattr(settings, "webhook_secret", "bi-mat-thu")
    client = TestClient(app)
    for ten in ("chatwoot", "zalocrm"):
        r = client.post(
            f"/webhook/{ten}",
            json={"event": "message_created"},
            headers={"x-webhook-secret": "bi-mat-thu"},
        )
        assert r.status_code == 404, r.text
        assert "không tồn tại" in r.json()["error"]


def test_du_lieu_lich_su_legacy_khong_gay_loi_khi_adapter_da_go(csdl_kiem_thu):
    """
    TECH-04.2 & TECH-04.3: Bản ghi `channel_accounts` lịch sử `channel IN ('chatwoot', 'zalocrm')`
    không làm sập `PostgresAccountRepository`, `plugin_kenh()`, đọc hội thoại/đính kèm
    lịch sử; và `AccountAdapterFactory.create()` fail-closed bằng
    `AccountAdapterNotFound` thay vì `KeyError`.
    """
    import hashlib
    import json
    from pathlib import Path
    from uuid import uuid4

    import asyncpg

    from agent import db
    from agent.api.omnichannel.inbox import PostgresInboxQueryRepository
    from agent.api.integrations.ket_noi_tich_hop import plugin_kenh
    from agent.channels.factory import AccountAdapterFactory, AccountAdapterNotFound
    from agent.migrations.runner import apply_all
    from agent.omnichannel.accounts.account_repository import PostgresAccountRepository
    from agent.omnichannel.accounts.accounts import Channel

    luoc_do = Path(__file__).resolve().parents[3] / "agent" / "schema.sql"

    async def chay():
        async def _codec(conn):
            await conn.set_type_codec(
                "jsonb", encoder=json.dumps, decoder=json.loads, schema="pg_catalog"
            )

        pool = await asyncpg.create_pool(csdl_kiem_thu, min_size=1, max_size=2, init=_codec)
        cu = db._pool
        db._pool = pool
        try:
            async with pool.acquire() as conn:
                await conn.execute(luoc_do.read_text(encoding="utf-8"))
                await apply_all(conn)

            repo = PostgresAccountRepository()
            sha = hashlib.sha256(b"anh-cu-legacy").hexdigest()
            await db.execute(
                "INSERT INTO media_tep (sha256, storage_key, mime_type, size_bytes) "
                "VALUES ($1, $2, 'image/jpeg', 13)",
                sha, f"data/media/2026/08/{sha[:2]}/{sha}.jpg",
            )

            for kenh, enum_kenh, nen_tang, noi_dung in (
                ("chatwoot", Channel.LEGACY_CHATWOOT, "facebookpage", "Ảnh cũ từ Chatwoot"),
                ("zalocrm", Channel.LEGACY_ZALOCRM, "zalo", "Tin cũ từ ZaloCRM"),
            ):
                acc_id = (await db.fetchrow(
                    "INSERT INTO channel_accounts (channel, display_name, status, is_legacy, external_account_id) "
                    "VALUES ($1, $2, 'active', TRUE, $3) RETURNING id",
                    kenh, f"{kenh} cũ", f"{kenh}-{uuid4().hex[:8]}",
                ))["id"]
                contact_id = (await db.fetchrow(
                    "INSERT INTO contacts (display_name) VALUES ($1) RETURNING id",
                    f"Khách {kenh}",
                ))["id"]
                cp_id = (await db.fetchrow(
                    "INSERT INTO contact_points (contact_id, channel_account_id, external_user_id) "
                    "VALUES ($1, $2, $3) RETURNING id",
                    contact_id, acc_id, f"ext-{kenh}",
                ))["id"]
                conv_id = (await db.fetchrow(
                    "INSERT INTO conversations "
                    "(channel, account_id, contact_id, contact_point_id, external_id, customer_name, status, mode, nen_tang) "
                    "VALUES ($1, $2, $3, $4, $5, $6, 'closed', 'auto', $7) RETURNING id",
                    kenh, acc_id, contact_id, cp_id, f"conv-{kenh}", f"Khách {kenh}", nen_tang,
                ))["id"]
                msg_id = (await db.fetchrow(
                    "INSERT INTO messages (conversation_id, role, content) "
                    "VALUES ($1, 'user', $2) RETURNING id",
                    conv_id, noi_dung,
                ))["id"]
                await db.execute(
                    "INSERT INTO attachments (message_id, ordinal, kind, url, media_trang_thai, media_sha256) "
                    "VALUES ($1, 1, 'image', $2, 'da_tai', $3)",
                    msg_id, f"/tich-hop/{kenh}/x.jpg", sha,
                )

                acc = await repo.get(acc_id)
                assert acc is not None and acc.channel is enum_kenh

                with pytest.raises(AccountAdapterNotFound):
                    await AccountAdapterFactory(repo).create(acc_id)

                ct = await PostgresInboxQueryRepository().get_conversation(
                    conversation_id=conv_id, user_id=uuid4(), is_admin=True
                )
                assert ct is not None
                assert ct["messages"][0]["content"] == noi_dung
                att = ct["messages"][0]["attachments"][0]
                assert att["url"] is None and att["media_trang_thai"] == "da_tai"

            plugins = await plugin_kenh()
            assert all(p["ma"] not in ("chatwoot", "zalocrm") for p in plugins)
        finally:
            db._pool = cu
            await pool.close()

    asyncio.run(chay())


def test_webhook_kenh_la_tra_404_sau_khi_da_kiem_secret(monkeypatch):
    """
    404 chứ không 401: người gọi CÓ secret, chỉ gõ sai tên kênh. Trả 401 là
    đẩy họ đi kiểm secret — thứ đang đúng.
    """
    from agent.config import settings
    from agent.main import app

    monkeypatch.setattr(settings, "webhook_secret", "bi-mat-thu")
    r = TestClient(app).post(
        "/webhook/kenh_khong_ton_tai",
        json={"event": "message"},
        headers={"x-webhook-secret": "bi-mat-thu"},
    )
    assert r.status_code == 404, r.text
    assert "không tồn tại" in r.json()["error"]


def test_webhook_sai_secret_van_401_truoc_khi_xet_ten_kenh(monkeypatch):
    """Thứ tự kiểm không đổi: chưa có quyền thì không được biết kênh nào tồn tại."""
    from agent.config import settings
    from agent.main import app

    monkeypatch.setattr(settings, "webhook_secret", "bi-mat-thu")
    r = TestClient(app).post(
        "/webhook/kenh_khong_ton_tai",
        json={},
        headers={"x-webhook-secret": "sai"},
    )
    assert r.status_code == 401


def test_aclose_nam_trong_hop_dong():
    class _ToiThieu(ChannelAdapter):
        name = "toi_thieu"

        def parse(self, payload):
            return None

        async def send_text(self, conversation_ref, text):
            return Delivery(True)

        async def send_file(self, conversation_ref, path, caption=""):
            return Delivery(True)

    # Adapter mới quên `aclose` không được làm `dong_tat_ca()` nổ lúc tắt.
    assert asyncio.run(_ToiThieu().aclose()) is None
