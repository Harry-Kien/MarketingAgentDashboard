"""
Kiểm thử BA-UX-01 — Hoàn thiện bộ lọc (Kênh tiếp nhận | Loại hội thoại | Bộ lọc)
và danh sách hội thoại Compact Inbox 2 hàng:
  1. Lọc độc lập theo nền tảng Zalo (`zalo_personal`) và Zalo OA (`zalo_oa`),
     không gộp chung; hỗ trợ nhiều tài khoản cùng nền tảng.
  2. Tôn trọng tuyệt đối RBAC và `account_memberships` khi lấy danh mục nền tảng
     `/api/inbox/bo-loc` (`nen_tang`) và khi lọc `/api/inbox/conversations?channel=...`.
  3. Kết hợp đầy đủ bộ lọc nền tảng + loại hội thoại (cá nhân/nhóm) + 3 điều kiện
     popover (trạng thái đọc, nhãn hội thoại, nhãn khách hàng) + tìm kiếm + phân trang.
  4. Giao diện Compact Inbox: đúng 2 hàng chính, chấm trạng thái đúng màu & tooltip,
     badge Cá nhân/Nhóm trung tính có icon, tên kênh văn bản thường (không badge),
     không hiện dòng tên tài khoản riêng, giữ nguyên media, người gửi nhóm, unread và SLA.
"""
from __future__ import annotations

import asyncio
import json
import shutil
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import UUID

import asyncpg
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from conftest import nguoi_thu

ROOT = Path(__file__).resolve().parent.parent
LUOC_DO = ROOT / "agent" / "schema.sql"

QT = UUID("00000000-0000-0000-0000-000000000001")
NV_1 = UUID("00000000-0000-0000-0000-000000000011")


def _app_inbox(url: str, nguoi: dict) -> FastAPI:
    from agent import db
    from agent.api.inbox import router as r_inbox
    from agent.api.routes import nguoi_da_dang_nhap
    from agent.migrations.runner import apply_all

    app = FastAPI()
    app.include_router(r_inbox)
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


def _seed_bo_loc_nen_tang(url: str) -> dict:
    async def chay():
        conn = await asyncpg.connect(url)
        await conn.set_type_codec("jsonb", encoder=json.dumps, decoder=json.loads, schema="pg_catalog")
        try:
            for uid, ten in ((QT, "qt_ux"), (NV_1, "nv1_ux")):
                await conn.execute(
                    "INSERT INTO nguoi_dung (id, ten_dang_nhap, mat_khau_bam, ho_ten) "
                    "VALUES ($1, $2, 'x', $3)", uid, ten, ten.upper(),
                )
            # 2 tài khoản cùng nền tảng Zalo cá nhân + 1 Zalo OA + 1 Facebook + 1 Messenger (cùng nền tảng Facebook)
            tk_zl1 = await conn.fetchval(
                "INSERT INTO channel_accounts (channel, display_name, status, external_account_id) "
                "VALUES ('zalo_personal', 'Zalo Chi Nhánh 1', 'active', 'zl-1') RETURNING id"
            )
            tk_zl2 = await conn.fetchval(
                "INSERT INTO channel_accounts (channel, display_name, status, external_account_id) "
                "VALUES ('zalo_personal', 'Zalo Chi Nhánh 2', 'active', 'zl-2') RETURNING id"
            )
            tk_oa = await conn.fetchval(
                "INSERT INTO channel_accounts (channel, display_name, status, external_account_id) "
                "VALUES ('zalo_oa', 'BLANICA Official', 'active', 'oa-1') RETURNING id"
            )
            tk_fb = await conn.fetchval(
                "INSERT INTO channel_accounts (channel, display_name, status, external_account_id) "
                "VALUES ('facebook', 'Fanpage BLANICA', 'active', 'fb-1') RETURNING id"
            )
            tk_msg = await conn.fetchval(
                "INSERT INTO channel_accounts (channel, display_name, status, external_account_id) "
                "VALUES ('messenger', 'Messenger Cũ', 'active', 'msg-1') RETURNING id"
            )
            # NV_1 chỉ được phân quyền trên tk_zl1 và tk_oa (KHÔNG có quyền trên tk_zl2, tk_fb, tk_msg)
            await conn.execute(
                "INSERT INTO account_memberships (account_id, user_id) VALUES ($1, $2), ($3, $2)",
                tk_zl1, NV_1, tk_oa,
            )

            nhan_ht = await conn.fetchval(
                "INSERT INTO nhan (loai, ten, mau) VALUES ('hoi_thoai', 'Cần gấp', '#b91c1c') RETURNING id"
            )
            nhan_kh = await conn.fetchval(
                "INSERT INTO nhan (loai, ten, mau) VALUES ('khach', 'VIP', '#1d4ed8') RETURNING id"
            )

            base_t = datetime(2026, 12, 2, 10, 0, tzinfo=timezone.utc)

            async def tao_conv(tk, ch, nen_tang, ext, ten, thread_type, tin, mins, sender=None):
                kh = await conn.fetchval("INSERT INTO contacts (display_name) VALUES ($1) RETURNING id", ten)
                cp = await conn.fetchval(
                    "INSERT INTO contact_points (contact_id, channel_account_id, external_user_id) "
                    "VALUES ($1, $2, $3) RETURNING id", kh, tk, ext,
                )
                t = base_t + timedelta(minutes=mins)
                cid = await conn.fetchval(
                    "INSERT INTO conversations (account_id, channel, nen_tang, external_id, customer_ref, "
                    "customer_name, contact_id, contact_point_id, thread_type, created_at, updated_at) "
                    "VALUES ($1, $2, $3, $4, $4, $5, $6, $7, $8, $9, $9) RETURNING id",
                    tk, ch, nen_tang, ext, ten, kh, cp, thread_type, t,
                )
                await conn.execute(
                    "INSERT INTO messages (conversation_id, role, direction, content, sender_name, created_at) "
                    "VALUES ($1, 'customer', 'inbound', $2, $3, $4)",
                    cid, tin, sender, t,
                )
                return str(cid), str(kh)

            c_zl1_rieng, kh_zl1 = await tao_conv(
                tk_zl1, "zalo_personal", "zalo_personal", "u-zl1", "Nguyễn Văn A", 0,
                "Shop tư vấn kem chống nắng giúp mình", 5,
            )
            c_zl1_nhom, _ = await tao_conv(
                tk_zl1, "zalo_personal", "zalo_personal", "group:zl1-g", "Nghiện Công", 1,
                "Mọi người kiểm tra giúp mình", 4, sender="Minh",
            )
            c_zl2_rieng, _ = await tao_conv(
                tk_zl2, "zalo_personal", "zalo_personal", "u-zl2", "Lê Văn C", 0,
                "[Ảnh]", 3,
            )
            c_oa_rieng, _ = await tao_conv(
                tk_oa, "zalo_oa", "zalo_oa", "u-oa", "Trần Thị B", 0,
                "Mình đã nhận được hàng rồi nhé", 2,
            )
            c_fb, _ = await tao_conv(
                tk_fb, "facebook", "facebook", "u-fb", "Khách Facebook", 0,
                "Hỏi serum phục hồi", 1,
            )
            c_msg, _ = await tao_conv(
                tk_msg, "messenger", "facebookpage", "u-msg", "Khách Messenger", 0,
                "Đặt 2 chai sữa rửa mặt", 0,
            )

            await conn.execute(
                "INSERT INTO hoi_thoai_gan_nhan (conversation_id, nhan_id) VALUES ($1::uuid, $2)",
                c_zl1_rieng, nhan_ht,
            )
            await conn.execute(
                "INSERT INTO khach_gan_nhan (contact_id, nhan_id) VALUES ($1::uuid, $2)",
                kh_zl1, nhan_kh,
            )
            # Đánh dấu c_zl1_nhom đã đọc cho QT để kiểm chứng lọc chưa đọc / đã đọc
            await conn.execute(
                "INSERT INTO conversation_reads (conversation_id, user_id, last_read_at) "
                "VALUES ($1::uuid, $2, $3)",
                c_zl1_nhom, QT, base_t + timedelta(hours=1),
            )
            return {
                "c_zl1_rieng": c_zl1_rieng, "c_zl1_nhom": c_zl1_nhom, "c_zl2_rieng": c_zl2_rieng,
                "c_oa_rieng": c_oa_rieng, "c_fb": c_fb, "c_msg": c_msg,
                "nhan_ht": str(nhan_ht), "nhan_kh": str(nhan_kh),
            }
        finally:
            await conn.close()

    return asyncio.run(chay())


def test_ba_ux_01_loc_nen_tang_doc_lap_rbac_va_ket_hop(csdl_kiem_thu):
    qt = nguoi_thu("hoi_thoai.doc", "hoi_thoai.xem_tat_ca", "khach.doc", id=str(QT), ten="qt_ux")
    nv1 = nguoi_thu("hoi_thoai.doc", "khach.doc", id=str(NV_1), ten="nv1_ux")

    with TestClient(_app_inbox(csdl_kiem_thu, qt)) as k_qt:
        d = _seed_bo_loc_nen_tang(csdl_kiem_thu)

        # 1. Danh mục nền tảng tách riêng Zalo và Zalo OA, gộp 2 TK zalo_personal thành 1 lựa chọn,
        #    và gộp facebook + messenger thành 1 lựa chọn Facebook.
        bl = k_qt.get("/api/inbox/bo-loc").json()
        assert bl["nen_tang"] == [
            {"ma": "zalo_personal", "ten": "Zalo"},
            {"ma": "zalo_oa", "ten": "Zalo OA"},
            {"ma": "facebook", "ten": "Facebook"},
        ]

        def ids(q: str) -> list[str]:
            r = k_qt.get(f"/api/inbox/conversations?{q}")
            assert r.status_code == 200, r.text
            return [str(x["id"]) for x in r.json()["items"]]

        # 2. Lọc độc lập Zalo vs Zalo OA; nhiều TK cùng nền tảng (tk_zl1 + tk_zl2) cùng hiển thị
        assert set(ids("channel=zalo_personal")) == {d["c_zl1_rieng"], d["c_zl1_nhom"], d["c_zl2_rieng"]}
        assert set(ids("channel=zalo_oa")) == {d["c_oa_rieng"]}
        assert set(ids("channel=facebook")) == {d["c_fb"], d["c_msg"]}

        # 3. Kết hợp nền tảng + loại hội thoại (cá nhân/nhóm) + 3 điều kiện popover + tìm kiếm
        assert set(ids("channel=zalo_personal&loai=nhom")) == {d["c_zl1_nhom"]}
        assert set(ids("channel=zalo_personal&loai=rieng")) == {d["c_zl1_rieng"], d["c_zl2_rieng"]}
        assert set(ids(
            f"channel=zalo_personal&loai=rieng&trang_thai_doc=chua_doc"
            f"&nhan_hoi_thoai_id={d['nhan_ht']}&nhan_khach_id={d['nhan_kh']}"
        )) == {d["c_zl1_rieng"]}
        assert set(ids("channel=zalo_personal&trang_thai_doc=da_doc")) == {d["c_zl1_nhom"]}
        assert set(ids("channel=zalo_personal&q=kem+chong")) == {d["c_zl1_rieng"]}

        # 4. Phân trang cursor khi đang lọc nền tảng
        p1 = k_qt.get("/api/inbox/conversations?channel=zalo_personal&limit=2").json()
        assert len(p1["items"]) == 2 and p1["next_cursor"]
        p2 = k_qt.get(
            f"/api/inbox/conversations?channel=zalo_personal&limit=2&cursor={p1['next_cursor']}"
        ).json()
        assert len(p2["items"]) == 1 and not p2["next_cursor"]
        assert {str(x["id"]) for x in p1["items"] + p2["items"]} == {
            d["c_zl1_rieng"], d["c_zl1_nhom"], d["c_zl2_rieng"],
        }

    # 5. RBAC & account_memberships: NV_1 chỉ thuộc tk_zl1 + tk_oa -> không lộ tk_zl2 hay Facebook
    with TestClient(_app_inbox(csdl_kiem_thu, nv1)) as k_nv:
        bl_nv = k_nv.get("/api/inbox/bo-loc").json()
        assert bl_nv["nen_tang"] == [
            {"ma": "zalo_personal", "ten": "Zalo"},
            {"ma": "zalo_oa", "ten": "Zalo OA"},
        ]
        r_zl = k_nv.get("/api/inbox/conversations?channel=zalo_personal").json()["items"]
        assert {str(x["id"]) for x in r_zl} == {d["c_zl1_rieng"], d["c_zl1_nhom"]}
        assert k_nv.get("/api/inbox/conversations?channel=facebook").json()["items"] == []


@pytest.mark.skipif(not shutil.which("node"), reason="cần node để kiểm tra JS Compact Inbox")
def test_ba_ux_01_compact_inbox_va_bo_loc_mot_hang():
    html = (ROOT / "dashboard" / "index.html").read_text(encoding="utf-8")

    # Kiểm tra khu vực bộ lọc hộp thư chỉ gồm đúng 3 thành phần trên 1 hàng
    loc_block = html[html.index('id="convloc"'):html.index('id="nhanLocKhung"')]
    assert 'id="loc-kenh"' in loc_block and 'id="loc-loai"' in loc_block and 'id="btn-loc-nhan"' in loc_block
    assert 'id="loc-giu"' not in html and 'id="loc-sla"' not in html
    assert ">Tất cả<" in loc_block and ">Cá nhân<" in loc_block and ">Nhóm<" in loc_block

    script = r"""
    const fs = require('fs');
    const src = fs.readFileSync(process.argv[1], 'utf8');
    const chunk = src.slice(src.indexOf('const CHANNEL_LABEL'), src.indexOf('function wireConvRows'));
    const state = { openConv: 'c2' };
    const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
    const clock = () => '5 phút';
    const chipNhanDong = () => '';
    const fn = new Function('state', 'esc', 'clock', 'chipNhanDong', chunk + '; return { tenKenhTiepNhan, trangThaiChamHT, nhomBadge, convRow };');
    const m = fn(state, esc, clock, chipNhanDong);

    const rowAi = m.convRow({
      id: 'c1', customer_name: 'Nguyễn Văn A', channel: 'zalo_personal', account_name: 'Zalo Shop 1',
      thread_type: 0, mode: 'auto', state: 'open', status: 'auto',
      last_message: 'Shop tư vấn giúp mình sản phẩm này với', unread_count: 2, updated_at: '2026-12-02T10:00:00Z',
    });
    const rowGroup = m.convRow({
      id: 'c2', customer_name: 'Nghiện Công', channel: 'zalo_personal', account_name: 'Zalo Shop 1',
      thread_type: 1, mode: 'human', state: 'open', status: 'escalated', assigned_to: null,
      last_role: 'customer', last_sender_name: 'Minh', last_message: '[Ảnh]', unread_count: 0,
      sla_breached: true, updated_at: '2026-12-02T10:00:00Z',
    });
    const rowOaHuman = m.convRow({
      id: 'c3', customer_name: 'Trần Thị B', channel: 'zalo_oa', account_name: 'BLANICA OA',
      thread_type: 0, mode: 'human', state: 'open', status: 'escalated', assigned_to: 'u1', assigned_to_ten: 'Lan',
      last_message: 'Mình đã nhận được hàng rồi nhé', unread_count: 0, updated_at: '2026-12-02T10:00:00Z',
    });
    const rowDone = m.convRow({
      id: 'c4', customer_name: 'Khách Xong', channel: 'webchat', thread_type: 0,
      mode: 'auto', state: 'resolved', status: 'auto', last_message: 'Cảm ơn shop',
      updated_at: '2026-12-02T10:00:00Z',
    });

    console.log(JSON.stringify({
      labels: {
        zl: m.tenKenhTiepNhan('zalo_personal'),
        oa: m.tenKenhTiepNhan('zalo_oa'),
        fb: m.tenKenhTiepNhan('facebook'),
        msg: m.tenKenhTiepNhan('chatwoot', 'facebookpage'),
        ig: m.tenKenhTiepNhan('instagram'),
        web: m.tenKenhTiepNhan('webchat'),
      },
      dots: {
        ai: m.trangThaiChamHT({ mode: 'auto', state: 'open', status: 'auto' }),
        wait: m.trangThaiChamHT({ mode: 'human', state: 'open', status: 'escalated', assigned_to: null }),
        assist: m.trangThaiChamHT({ mode: 'assist', state: 'open', status: 'assist' }),
        human: m.trangThaiChamHT({ mode: 'human', state: 'open', assigned_to: 'u1', assigned_to_ten: 'Lan' }),
        resolved: m.trangThaiChamHT({ mode: 'auto', state: 'resolved', status: 'auto' }),
      },
      rowAi, rowGroup, rowOaHuman, rowDone,
      mapUnreadIdx1: [
        { id: 'x0', customer_name: 'A', channel: 'zalo_personal', unread_count: 1 },
        { id: 'x1', customer_name: 'B', channel: 'zalo_oa', unread_count: 3 },
      ].map(m.convRow)[1],
    }));
    """
    out = subprocess.check_output(
        ["node", "-e", script, str(ROOT / "dashboard" / "src" / "03-hoi-thoai.js")],
        text=True, encoding="utf-8",
    )
    kq = json.loads(out.strip().splitlines()[-1])
    assert kq["labels"] == {
        "zl": "Zalo", "oa": "Zalo OA", "fb": "Facebook",
        "msg": "Facebook", "ig": "Instagram", "web": "Web chat",
    }
    assert kq["dots"]["ai"]["lop"] == "ai"
    assert kq["dots"]["wait"]["lop"] == "wait"
    assert kq["dots"]["assist"]["lop"] == "assist"
    assert kq["dots"]["human"]["lop"] == "human" and "Lan" in kq["dots"]["human"]["ten"]
    assert kq["dots"]["resolved"]["lop"] == "resolved"

    # Kiểm tra Compact Inbox 2 hàng: không srcBadge, không account_name, có badge Cá nhân/Nhóm,
    # tên kênh văn bản thường, chấm màu, unread, selected, media, người gửi nhóm và cảnh báo SLA.
    assert "conv-dot--ai" in kq["rowAi"] and "Cá nhân" in kq["rowAi"] and "is-unread" in kq["rowAi"]
    assert ">Zalo<" in kq["rowAi"] and "Zalo Shop 1" not in kq["rowAi"] and "src--" not in kq["rowAi"]
    assert "conv-dot--wait" in kq["rowGroup"] and "Nhóm" in kq["rowGroup"] and "is-on" in kq["rowGroup"]
    assert "Minh:</b> [Ảnh]" in kq["rowGroup"] and "Quá hạn SLA" in kq["rowGroup"]
    assert "conv-dot--human" in kq["rowOaHuman"] and ">Zalo OA<" in kq["rowOaHuman"] and "BLANICA OA" not in kq["rowOaHuman"]
    assert "conv-dot--resolved" in kq["rowDone"] and ">Web chat<" in kq["rowDone"]
    assert '<span class="unread">3</span>' in kq["mapUnreadIdx1"]
