"""
Kiểm thử BA-HT-01 — Chuẩn hóa trạng thái và thao tác xử lý hội thoại:
  1. Đồng bộ trạng thái (chấm màu + nhãn) giữa Compact Inbox (`convRow`) và
     thanh thông tin hội thoại (`veThanhThongTin`) qua nguồn duy nhất `trangThaiChamHT`.
     Vị trí trạng thái nằm ngay dưới tên khách hàng; không dùng màu đỏ cho trạng thái chờ.
  2. Split Button Phương án A: liền mạch, không dropdown khi không có hành động phụ,
     đồng nhất màu chủ đạo & trạng thái loading/disabled.
  3. Ma trận hành động đầy đủ cho 6 trạng thái + các trường hợp đặc biệt:
     hội thoại nhóm, AI gợi ý – chờ duyệt, AI bị tắt toàn cục / tắt trên kênh,
     nhân viên khác đang tiếp quản, đã giải quyết / đã đóng, người dùng thiếu quyền.
  4. Luồng API đầy đủ trên Postgres `kiemthu`: trả `account_agent_bat`,
     tiếp quản -> chuyển nhân viên -> trả về AI (`release`) -> giải quyết -> mở lại.
"""
from __future__ import annotations

import asyncio
import json
import shutil
import subprocess
from pathlib import Path
from uuid import UUID

import asyncpg
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from tests.conftest import nguoi_thu
from tests.node_tam import chay_node  # noqa: E402

ROOT = Path(__file__).resolve().parents[3]
LUOC_DO = ROOT / "agent" / "schema.sql"
CSS = (ROOT / "dashboard" / "app.css").read_text(encoding="utf-8")

QT = UUID("00000000-0000-0000-0000-000000000101")
NV_1 = UUID("00000000-0000-0000-0000-000000000111")
NV_2 = UUID("00000000-0000-0000-0000-000000000112")


def _node(ma: str):
    node = shutil.which("node")
    if not node:
        pytest.skip("cần node để kiểm tra JS BA-HT-01")
    r = chay_node(node, ma, capture_output=True, text=True, encoding="utf-8", timeout=20)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout.strip().splitlines()[-1])


def test_ba_ht_01_dong_bo_trang_thai_va_ma_tran_hanh_dong():
    # Kiểm tra đã gỡ CSS cũ `.ht-trang-thai--halt` tô đỏ trạng thái chờ
    assert ".ht-trang-thai" not in CSS
    assert ".convo__tt {" in CSS
    assert ".hd-split .hd-split__mui" in CSS
    assert ".hd-split.is-loading" in CSS

    ht_js = (ROOT / "dashboard" / "src" / "hoi-thoai/03-hoi-thoai.js").read_text(encoding="utf-8")
    thanh_js = (ROOT / "dashboard" / "src" / "hoi-thoai/03b-thanh-hoi-thoai.js").read_text(encoding="utf-8")
    chunk_ht = ht_js[ht_js.index("const CHANNEL_LABEL"):ht_js.index("function wireConvRows")]
    chunk_thanh = thanh_js[:thanh_js.index("document.addEventListener")]

    script = (
        "const esc = (s) => String(s ?? '').replace(/[&<>\"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '\"': '&quot;', \"'\": '&#39;' }[c]));\n"
        "const clock = () => '2 phút';\n"
        "const chipNhanDong = () => '';\n"
        # Dòng hội thoại nay có dấu màu thẻ và nút Phân loại (21-nhan.js) — ngoài phạm vi test này.
        "const dauMauDong = () => '';\n"
        "const nutPhanLoaiDong = () => '';\n"
        "const nhanHoiThoaiHtml = () => '<span class=\"tag\">VIP</span>';\n"
        "const state = { toiId: 'u1', openConv: 'c1', moChiTietHT: null, moHanhDong: null, dangXuLyHT: null, toiQuyen: new Set(['hoi_thoai.nhan', 'hoi_thoai.xem_tat_ca', 'khach.doc']) };\n"
        + chunk_ht + "\n" + chunk_thanh + "\n"
        + r"""
        const ql = { toiId: 'u1', quyen: new Set(['hoi_thoai.nhan', 'hoi_thoai.xem_tat_ca']), giaoDuoc: true, aiBat: true };
        const qlKenh = { toiId: 'u1', quyen: new Set(['hoi_thoai.nhan']), giaoDuoc: true, aiBat: true };
        const nv = { toiId: 'u1', quyen: new Set(['hoi_thoai.nhan']), giaoDuoc: false, aiBat: true };
        const chiDoc = { toiId: 'u1', quyen: new Set(['hoi_thoai.doc']), giaoDuoc: false, aiBat: true };
        const qlAiTat = { toiId: 'u1', quyen: new Set(['hoi_thoai.nhan', 'hoi_thoai.xem_tat_ca']), giaoDuoc: true, aiBat: false };

        const ds = {
          ai: { id: 'c1', customer_name: 'Chị Mai', contact_id: 'k1', channel: 'zalo_personal', mode: 'auto', status: 'auto', state: 'open' },
          wait: { id: 'c2', customer_name: 'Anh Hùng', contact_id: 'k2', channel: 'zalo_oa', mode: 'human', status: 'escalated', state: 'open' },
          assist: { id: 'c3', customer_name: 'Chị Thảo', contact_id: 'k3', channel: 'facebook', mode: 'assist', status: 'assist', state: 'open' },
          assistDraftDetail: { id: 'c3b', customer_name: 'Chị Hà', contact_id: 'k3b', channel: 'facebook', mode: 'assist', status: 'assist', state: 'open', messages: [{ role: 'agent', delivery_status: 'draft', content: 'Nháp' }] },
          assistDraftList: { id: 'c3c', customer_name: 'Anh Lâm', contact_id: 'k3c', channel: 'facebook', mode: 'assist', status: 'assist', state: 'open', last_role: 'agent', last_delivery_status: 'draft' },
          mine: { id: 'c4', customer_name: 'Chị Lan', contact_id: 'k4', channel: 'zalo_personal', mode: 'human', status: 'escalated', state: 'open', assigned_to: 'u1', assigned_to_ten: 'Tôi' },
          other: { id: 'c5', customer_name: 'Anh Minh', contact_id: 'k5', channel: 'zalo_personal', mode: 'human', status: 'escalated', state: 'open', assigned_to: 'u2', assigned_to_ten: 'Ngọc' },
          resolved: { id: 'c6', customer_name: 'Chị Vy', contact_id: 'k6', channel: 'instagram', mode: 'auto', status: 'auto', state: 'resolved' },
          closed: { id: 'c7', customer_name: 'Anh Nam', contact_id: 'k7', channel: 'webchat', mode: 'auto', status: 'closed', state: 'closed' },
          groupMine: { id: 'c8', customer_name: 'Nhóm Sỉ', thread_type: 1, channel: 'zalo_personal', mode: 'human', status: 'escalated', state: 'open', assigned_to: 'u1' },
          kenhAiTatMine: { id: 'c9', customer_name: 'Khách Kênh Tắt AI', channel: 'zalo_oa', account_agent_bat: false, mode: 'human', status: 'escalated', state: 'open', assigned_to: 'u1' },
        };

        const dongBo = {};
        for (const [k, c] of Object.entries(ds)) {
          const tt = trangThaiChamHT(c, 'u1');
          const row = convRow(c);
          const hd = hanhDongXuLy(c, ql);
          const head = veThanhThongTin(c, hd);
          dongBo[k] = {
            tt,
            rowHasDot: row.includes(`conv-dot--${tt.lop}`),
            rowHasTitle: row.includes(tt.ten),
            headHasDot: head.includes(`conv-dot--${tt.lop}`),
            headHasTen: head.includes(`>${tt.ten}<`),
            ttCungHangTen: (() => {
              const tenBlock = head.slice(head.indexOf('class="convo__ten"'), head.indexOf('class="nhanbar"'));
              return tenBlock.includes(c.customer_name) && tenBlock.indexOf(c.customer_name) < tenBlock.indexOf('class="convo__tt"');
            })(),
          };
        }

        const tom = (c, ng) => {
          const hd = hanhDongXuLy(c, ng);
          const html = veHanhDongXuLy(c, hd);
          return {
            chinh: hd.chinh ? { id: hd.chinh.id, nhan: hd.chinh.nhan, goi_y: hd.chinh.goi_y } : null,
            them: hd.them.map((a) => ({ id: a.id, nhan: a.nhan })),
            hasSplit: html.includes('class="hd-split"'),
            hasDropdown: html.includes('<details class="hd-them"'),
          };
        };

        // Kiểm tra trạng thái loading
        state.dangXuLyHT = 'c4';
        const loadingHtml = veHanhDongXuLy(ds.mine, hanhDongXuLy(ds.mine, ql));
        state.dangXuLyHT = null;

        console.log(JSON.stringify({
          dongBo,
          ai_nv: tom(ds.ai, nv),
          ai_ql: tom(ds.ai, ql),
          wait_nv: tom(ds.wait, nv),
          wait_ql: tom(ds.wait, ql),
          assist_nv: tom(ds.assist, nv),
          assist_ql: tom(ds.assist, ql),
          assist_aiTat: tom(ds.assist, qlAiTat),
          mine_nv: tom(ds.mine, nv),
          mine_ql: tom(ds.mine, ql),
          mine_group_nv: tom(ds.groupMine, nv),
          mine_group_ql: tom(ds.groupMine, ql),
          mine_aiTatGlobal: tom(ds.mine, qlAiTat),
          mine_kenhAiTat: tom(ds.kenhAiTatMine, ql),
          other_nv: tom(ds.other, nv),
          other_qlKenh: tom(ds.other, qlKenh),
          other_ql: tom(ds.other, ql),
          resolved_ql: tom(ds.resolved, ql),
          closed_ql: tom(ds.closed, ql),
          chiDoc: tom(ds.ai, chiDoc),
          loadingHasClass: loadingHtml.includes('is-loading') && loadingHtml.includes('disabled'),
        }));
        """
    )
    r = _node(script)

    # 1. Đồng bộ 100% chấm màu + nhãn rút gọn giữa danh sách Compact Inbox và thanh tiêu đề (nằm ngay dưới tên)
    mong_tt = {
        "ai": ("ai", "AI xử lý"),
        "wait": ("wait", "Chờ tiếp quản"),
        "assist": ("assist", "AI gợi ý"),
        "assistDraftDetail": ("assist", "Chờ duyệt"),
        "assistDraftList": ("assist", "Chờ duyệt"),
        "mine": ("human", "Bạn tiếp quản"),
        "other": ("human", "Ngọc tiếp quản"),
        "resolved": ("resolved", "Đã giải quyết"),
        "closed": ("resolved", "Đã đóng"),
    }
    for k, (lop, ten) in mong_tt.items():
        d = r["dongBo"][k]
        assert (d["tt"]["lop"], d["tt"]["ten"]) == (lop, ten), k
        assert d["rowHasDot"] and d["rowHasTitle"], f"Compact Inbox lệch trạng thái {k}"
        assert d["headHasDot"] and d["headHasTen"] and d["ttCungHangTen"], f"Header lệch vị trí/trạng thái {k}"

    # 2. Ma trận hành động chính / phụ & Split Button không dropdown khi không có hành động phụ
    assert r["ai_nv"]["chinh"]["nhan"] == "Tiếp quản" and r["ai_nv"]["them"] == [] and not r["ai_nv"]["hasDropdown"]
    assert r["ai_ql"]["chinh"]["nhan"] == "Tiếp quản" and [a["nhan"] for a in r["ai_ql"]["them"]] == ["Phân công nhân viên"] and r["ai_ql"]["hasSplit"]
    assert r["wait_nv"]["chinh"]["nhan"] == "Tiếp quản" and r["wait_nv"]["them"] == [] and not r["wait_nv"]["hasDropdown"]
    assert r["wait_ql"]["chinh"]["nhan"] == "Tiếp quản" and [a["nhan"] for a in r["wait_ql"]["them"]] == ["Phân công nhân viên"]
    assert r["ai_ql"]["chinh"]["goi_y"] != r["wait_ql"]["chinh"]["goi_y"], "Phải phân biệt gợi ý chủ động tiếp quản vs nhận chờ"

    assert r["assist_nv"]["chinh"]["nhan"] == "Tiếp quản"
    assert [a["nhan"] for a in r["assist_nv"]["them"]] == ["Để agent tự trả lời", "Đã giải quyết"]
    assert [a["nhan"] for a in r["assist_ql"]["them"]] == ["Để agent tự trả lời", "Phân công nhân viên", "Đã giải quyết"]
    assert "Để agent tự trả lời" not in [a["nhan"] for a in r["assist_aiTat"]["them"]]

    assert r["mine_nv"]["chinh"]["nhan"] == "Đã giải quyết"
    assert [a["nhan"] for a in r["mine_nv"]["them"]] == ["Trả về AI"]
    assert r["mine_ql"]["chinh"]["nhan"] == "Đã giải quyết"
    assert [a["nhan"] for a in r["mine_ql"]["them"]] == ["Chuyển nhân viên", "Trả về AI"]

    # 3. Các trường hợp đặc biệt: Nhóm, AI tắt toàn cục, AI tắt trên kênh, đồng nghiệp giữ, đóng, thiếu quyền
    assert r["mine_group_nv"]["chinh"]["nhan"] == "Đã giải quyết" and r["mine_group_nv"]["them"] == [] and not r["mine_group_nv"]["hasDropdown"]
    assert [a["nhan"] for a in r["mine_group_ql"]["them"]] == ["Chuyển nhân viên"], "Nhóm không bao giờ có Trả về AI"
    assert [a["nhan"] for a in r["mine_aiTatGlobal"]["them"]] == ["Chuyển nhân viên"], "AI tắt toàn cục không có Trả về AI"
    assert [a["nhan"] for a in r["mine_kenhAiTat"]["them"]] == ["Chuyển nhân viên"], "Kênh tắt AI không có Trả về AI"

    assert r["other_nv"]["chinh"] is None and r["other_nv"]["them"] == []
    assert r["other_qlKenh"]["chinh"]["nhan"] == "Chuyển nhân viên" and not r["other_qlKenh"]["hasDropdown"]
    assert r["other_ql"]["chinh"]["nhan"] == "Chuyển nhân viên" and [a["nhan"] for a in r["other_ql"]["them"]] == ["Trả về AI", "Đã giải quyết"]

    assert r["resolved_ql"]["chinh"]["nhan"] == "Mở lại" and r["resolved_ql"]["them"] == [] and not r["resolved_ql"]["hasDropdown"]
    assert r["closed_ql"]["chinh"] is None and r["closed_ql"]["them"] == []
    assert r["chiDoc"]["chinh"] is None and r["chiDoc"]["them"] == []
    assert r["loadingHasClass"]


def _app_ba_ht(url: str, nguoi: dict) -> FastAPI:
    from agent import db
    from agent.api.omnichannel.hoi_thoai_nhan import router as r_nhan
    from agent.api.omnichannel.inbox import router as r_inbox
    from agent.api.routes import nguoi_da_dang_nhap
    from agent.migrations.runner import apply_all

    app = FastAPI()
    app.include_router(r_inbox)
    app.include_router(r_nhan)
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


def test_ba_ht_01_vong_doi_api_va_account_agent_bat(csdl_kiem_thu):
    async def seed():
        conn = await asyncpg.connect(csdl_kiem_thu)
        await conn.set_type_codec("jsonb", encoder=json.dumps, decoder=json.loads, schema="pg_catalog")
        try:
            for uid, ten, ho in ((QT, "qt_ht", "Quản trị"), (NV_1, "nv1_ht", "An"), (NV_2, "nv2_ht", "Bình")):
                await conn.execute(
                    "INSERT INTO nguoi_dung (id, ten_dang_nhap, mat_khau_bam, ho_ten) VALUES ($1, $2, 'x', $3)",
                    uid, ten, ho,
                )
            tk_bat = await conn.fetchval(
                "INSERT INTO channel_accounts (channel, display_name, status, external_account_id, agent_bat) "
                "VALUES ('zalo_personal', 'Zalo Bật AI', 'active', 'ht-1', true) RETURNING id"
            )
            tk_tat = await conn.fetchval(
                "INSERT INTO channel_accounts (channel, display_name, status, external_account_id, agent_bat) "
                "VALUES ('zalo_oa', 'OA Tắt AI', 'active', 'ht-2', false) RETURNING id"
            )
            for tk in (tk_bat, tk_tat):
                for uid, role in ((QT, "owner"), (NV_1, "agent"), (NV_2, "agent")):
                    await conn.execute(
                        "INSERT INTO account_memberships (account_id, user_id, role) VALUES ($1, $2, $3)",
                        tk, uid, role,
                    )
            kh1 = await conn.fetchval("INSERT INTO contacts (display_name) VALUES ('Khách 1') RETURNING id")
            cp1 = await conn.fetchval(
                "INSERT INTO contact_points (contact_id, channel_account_id, external_user_id) VALUES ($1, $2, 'u-ht-1') RETURNING id",
                kh1, tk_bat,
            )
            kh2 = await conn.fetchval("INSERT INTO contacts (display_name) VALUES ('Khách 2') RETURNING id")
            cp2 = await conn.fetchval(
                "INSERT INTO contact_points (contact_id, channel_account_id, external_user_id) VALUES ($1, $2, 'u-ht-2') RETURNING id",
                kh2, tk_tat,
            )
            cid_bat = await conn.fetchval(
                "INSERT INTO conversations (account_id, contact_id, contact_point_id, channel, external_id, customer_ref, customer_name, mode, status, state) "
                "VALUES ($1, $2, $3, 'zalo_personal', 'c-ht-1', 'u-ht-1', 'Khách 1', 'auto', 'auto', 'open') RETURNING id",
                tk_bat, kh1, cp1,
            )
            cid_tat = await conn.fetchval(
                "INSERT INTO conversations (account_id, contact_id, contact_point_id, channel, external_id, customer_ref, customer_name, mode, status, state) "
                "VALUES ($1, $2, $3, 'zalo_oa', 'c-ht-2', 'u-ht-2', 'Khách 2', 'human', 'escalated', 'open') RETURNING id",
                tk_tat, kh2, cp2,
            )
            return str(cid_bat), str(cid_tat)
        finally:
            await conn.close()

    with TestClient(_app_ba_ht(
        csdl_kiem_thu,
        nguoi_thu("hoi_thoai.doc", "hoi_thoai.nhan", "hoi_thoai.xem_tat_ca", id=str(QT), ten="qt_ht"),
    )) as qt:
        cid_bat, cid_tat = asyncio.run(seed())

        # 1. GET chi tiết trả đúng `account_agent_bat` cho kênh bật / tắt AI
        d1 = qt.get(f"/api/inbox/conversations/{cid_bat}").json()
        d2 = qt.get(f"/api/inbox/conversations/{cid_tat}").json()
        assert d1["account_agent_bat"] is True
        assert d2["account_agent_bat"] is False

        # 2. Tiếp quản (QT) -> Chuyển nhân viên (sang NV_2) -> Trả về AI (release -> mode=assist)
        r_tk = qt.post(f"/api/inbox/conversations/{cid_bat}/takeover", json={
            "expected_version": d1["version"], "reason": "Tiếp quản kiểm thử",
        })
        assert r_tk.status_code == 200 and r_tk.json()["mode"] == "human" and r_tk.json()["assigned_to"] == str(QT)

        r_chuyen = qt.post(f"/api/inbox/conversations/{cid_bat}/takeover", json={
            "assignee_id": str(NV_2), "expected_version": r_tk.json()["version"], "reason": "Chuyển Bình xử lý",
        })
        assert r_chuyen.status_code == 200 and r_chuyen.json()["assigned_to"] == str(NV_2)

        r_rel = qt.post(f"/api/inbox/conversations/{cid_bat}/release", json={
            "expected_version": r_chuyen.json()["version"], "reason": "Trả về AI",
        })
        assert r_rel.status_code == 200 and r_rel.json()["mode"] == "assist" and r_rel.json()["assigned_to"] is None

        # 3. Giải quyết -> Mở lại
        r_gq = qt.post(f"/api/inbox/conversations/{cid_bat}/giai-quyet")
        assert r_gq.status_code == 200 and r_gq.json()["da_truoc"] is False
        assert qt.get(f"/api/inbox/conversations/{cid_bat}").json()["state"] == "resolved"

        r_ml = qt.post(f"/api/inbox/conversations/{cid_bat}/mo-lai")
        assert r_ml.status_code == 200 and r_ml.json()["da_mo"] is True
        sau_ml = qt.get(f"/api/inbox/conversations/{cid_bat}").json()
        assert sau_ml["state"] == "open" and sau_ml["mode"] == "auto"

    # 4. RBAC: nhân viên thường KHÔNG được giành hội thoại đồng nghiệp đang tiếp quản
    with TestClient(_app_ba_ht(
        csdl_kiem_thu,
        nguoi_thu("hoi_thoai.doc", "hoi_thoai.nhan", id=str(NV_1), ten="nv1_ht"),
    )) as nv1:
        # NV_1 tiếp quản cid_tat thành công, sau đó kiểm tra NV_2 không giành được
        v_tat = nv1.get(f"/api/inbox/conversations/{cid_tat}").json()["version"]
        assert nv1.post(f"/api/inbox/conversations/{cid_tat}/takeover", json={
            "expected_version": v_tat, "reason": "NV1 tiếp quản",
        }).status_code == 200

    with TestClient(_app_ba_ht(
        csdl_kiem_thu,
        nguoi_thu("hoi_thoai.doc", "hoi_thoai.nhan", id=str(NV_2), ten="nv2_ht"),
    )) as nv2:
        v_tat2 = nv2.get(f"/api/inbox/conversations/{cid_tat}").json()["version"]
        r_gianh = nv2.post(f"/api/inbox/conversations/{cid_tat}/takeover", json={
            "expected_version": v_tat2, "reason": "NV2 thử giành việc",
        })
        assert r_gianh.status_code == 403


def test_split_button_hoi_thoai_va_bao_toan_ux09_01():
    """Giữ từ test_dot6b3_ux_regression.py: Split Button xử lý hội thoại và giữ nguyên UX hội thoại nhóm."""
    assert ".hd-split {" in CSS and ".hd-split .hd-split__mui" in CSS
    js03b = (ROOT / "dashboard" / "src" / "hoi-thoai/03b-thanh-hoi-thoai.js").read_text(encoding="utf-8")
    ht_js = (ROOT / "dashboard" / "src" / "hoi-thoai/03-hoi-thoai.js").read_text(encoding="utf-8")
    tt_fn = ht_js[ht_js.index("function trangThaiChamHT"):ht_js.index("function nguoiTinCuoi")]
    ma = (
        "function esc(s){return String(s??'').replace(/[&<>\"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','\"':'&quot;',\"'\":'&#39;'}[c]));}\n"
        "const state = { toiId: 'u1', moHanhDong: null, moChiTietHT: null, toiQuyen: new Set(['hoi_thoai.nhan', 'hoi_thoai.xem_tat_ca']) };\n"
        "function laNhom(c){return Number(c.thread_type||0)===1;}\n"
        "function nhanHoiThoaiHtml(){return '';}\n"
        + tt_fn + "\n"
        + js03b.split("document.addEventListener")[0]
        + """
        const ql = { toiId: 'u1', quyen: new Set(['hoi_thoai.nhan', 'hoi_thoai.xem_tat_ca']), giaoDuoc: true };
        const nv = { toiId: 'u1', quyen: new Set(['hoi_thoai.nhan']), giaoDuoc: false };
        const autoQl = veHanhDongXuLy({ id: 'c1', mode: 'auto', status: 'auto' }, hanhDongXuLy({ id: 'c1', mode: 'auto', status: 'auto' }, ql));
        const cuaToi = veHanhDongXuLy({ id: 'c2', mode: 'human', status: 'escalated', assigned_to: 'u1' }, hanhDongXuLy({ id: 'c2', mode: 'human', status: 'escalated', assigned_to: 'u1' }, ql));
        const resolved = veHanhDongXuLy({ id: 'c3', state: 'resolved', mode: 'auto', status: 'auto' }, hanhDongXuLy({ id: 'c3', state: 'resolved', mode: 'auto', status: 'auto' }, ql));
        const khacNv = veThanhThongTin({ id: 'c4', customer_name: 'Khách', mode: 'human', status: 'escalated', assigned_to: 'u2', assigned_to_ten: 'An' }, hanhDongXuLy({ id: 'c4', mode: 'human', status: 'escalated', assigned_to: 'u2', assigned_to_ten: 'An' }, nv));
        const nhomHeader = veThanhThongTin({ id: 'c5', customer_name: 'Nhóm Sỉ', thread_type: 1, mode: 'auto', status: 'auto' }, hanhDongXuLy({ id: 'c5', thread_type: 1, mode: 'auto', status: 'auto' }, ql));
        console.log(JSON.stringify({ autoQl, cuaToi, resolved, khacNv, nhomHeader }));
        """
    )
    r = _node(ma)
    assert 'class="hd-split"' in r["autoQl"] and "Tiếp quản" in r["autoQl"] and "Trả về AI" not in r["autoQl"]
    assert 'class="hd-split"' in r["cuaToi"] and "Đã giải quyết" in r["cuaToi"] and "Trả về AI" in r["cuaToi"]
    assert 'class="hd-split"' not in r["resolved"] and "Mở lại" in r["resolved"]
    assert 'class="hd-split"' not in r["khacNv"] and "An tiếp quản" in r["khacNv"]
    assert "nhomBadge" not in js03b.split("function veThanhThongTin")[1].split("document.addEventListener")[0]
    assert 'id="open-contact"' not in r["nhomHeader"]
