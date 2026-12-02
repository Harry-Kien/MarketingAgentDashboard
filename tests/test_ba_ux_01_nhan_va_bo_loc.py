"""Kiểm thử BA-UX-01 — Chuẩn hóa quản lý nhãn, bộ lọc 3 cột và gán nhiều nhãn.

Chạy:
  TEST_DATABASE_URL=postgresql://agent:agent@127.0.0.1:5433/kiemthu \
    PYTHONPATH=. .venv/bin/pytest -q tests/test_ba_ux_01_nhan_va_bo_loc.py
"""
from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import threading
import time
from urllib.parse import urlsplit
from uuid import UUID, uuid4

import asyncpg
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from conftest import nguoi_thu

ROOT = Path(__file__).resolve().parent.parent
LUOC_DO = ROOT / "agent" / "schema.sql"
SRC = ROOT / "dashboard" / "src"
JS_APP = (ROOT / "dashboard" / "app.js").read_text(encoding="utf-8")


def _node(ma: str) -> dict:
    node = shutil.which("node")
    assert node, "Cần node"
    r = subprocess.run([node, "-e", ma], capture_output=True, text=True, encoding="utf-8", timeout=20)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout.strip().splitlines()[-1])


# =====================================================================
#  1. Unit tests (Node JS)
# =====================================================================

def test_node_quyen_tab_va_bo_loc_ba_cot():
    js_nav = (SRC / "01b-dieu-huong.js").read_text(encoding="utf-8")
    js_nhan = (SRC / "21-nhan.js").read_text(encoding="utf-8")
    js_trach = (SRC / "19-trach-nhiem.js").read_text(encoding="utf-8")
    js_cskh = (SRC / "14-cskh.js").read_text(encoding="utf-8")
    js_ht = (SRC / "03-hoi-thoai.js").read_text(encoding="utf-8")
    js_thanh = (SRC / "03b-thanh-hoi-thoai.js").read_text(encoding="utf-8")

    # Trích phần liên quan không cần DOM trình duyệt thật
    khoi_nav = js_nav[:js_nav.index('$$(".rail__item").forEach((btn)')]
    khoi_trach = js_trach[js_trach.index("state.convLoc ="):]
    khoi_loc = js_cskh[js_cskh.index("/* Lọc hộp thư 3 cột"):js_cskh.index('$("#btn-loc-nhan")?.addEventListener')]
    khoi_nhan = js_nhan.split('document.addEventListener("click"')[0]
    khoi_tt = js_ht[js_ht.index("function trangThaiChamHT"):js_ht.index("function nguoiTinCuoi")]
    khoi_thanh = js_thanh.split('document.addEventListener("toggle"')[0]

    ma = f"""
    const pushed = [];
    const toasts = [];
    const dom = {{
      "#btn-loc-nhan": {{ attrs: {{}}, classList: {{ toggle() {{}} }}, setAttribute(k, v) {{ this.attrs[k] = v; }} }},
      "#loc-nhan-dem": {{ hidden: true, textContent: "" }},
      "#btn-xoa-loc-nhan": {{ hidden: true }},
      "#nhanfilter": {{ hidden: true, innerHTML: "" }},
      "#nhanLocKhung": {{ hidden: true, innerHTML: "", dataset: {{}} }},
      ".convo__list": {{ classList: {{ add() {{}}, remove() {{}} }} }},
    }};
    const state = {{ view: "hoithoai", tab: {{}}, toiId: "u1", toiQuyen: new Set(["hoi_thoai.doc"]), moHanhDong: null }};
    function $(s) {{ return dom[s] || null; }}
    function $$(s, r) {{ return []; }}
    const document = {{ getElementById() {{ return null; }}, addEventListener() {{}} }};
    const window = {{ GAN_TAB: {{}}, history: {{ pushState() {{ pushed.push(1); }} }} }};
    function esc(s) {{ return String(s ?? "").replace(/[&<>"']/g, (c) => ({{ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }}[c])); }}
    function toast(m, e) {{ toasts.push([m, !!e]); }}
    function refresh() {{}}
    function laNhom(c) {{ return Number((c && c.thread_type) || 0) === 1; }}
    let hoiHopChon = {{ chon_1: "n-1", chon_2: "n-2", trung: "n-1" }};
    async function hoiHop(cfg) {{
      if (cfg && typeof cfg.onRender === "function") {{
        const truongBox = {{ innerHTML: "", addEventListener() {{}}, removeEventListener() {{}} }};
        const nutGui = {{ disabled: false, textContent: "" }};
        cfg.onRender(null, {{ truongBox, nutGui }});
      }}
      return hoiHopChon;
    }}
    async function api(u) {{
      if (u === "/nhan/hoi-thoai") {{
        return {{ nhan: [
          {{ id: "n-0", ten: "Đã gắn sẵn", mau: "#64748b", dang_dung: true }},
          {{ id: "n-1", ten: "VIP", mau: "#b91c1c", dang_dung: true }},
          {{ id: "n-2", ten: "Chờ hàng", mau: "#1d4ed8", dang_dung: true }},
        ] }};
      }}
      return {{ nhan: [] }};
    }}
    {khoi_nav}
    {khoi_nhan}
    {khoi_trach}
    {khoi_loc}
    {khoi_tt}
    {khoi_thanh}

    async function run() {{
      // 1. Chỉ có khach.sua -> KHÔNG thấy tab cc-nhan
      state.toiQuyen = new Set(["khach.sua", "khach.doc"]);
      const thayChiSuaKhach = tabDuocThay("cc-nhan");
      state.toiQuyen = new Set(["cau_hinh.doc"]);
      const thayCauHinh = tabDuocThay("cc-nhan");

      // 2. Thiếu khach.doc -> cột 3 khóa trong dropdown 3 cột
      state.toiQuyen = new Set(["hoi_thoai.doc"]);
      locHopThuUi.mo = true;
      locHopThuUi.daTaiHoiThoai = true;
      locHopThuUi.dmHoiThoai = [{{ id: "ht-1", ten: "Chờ hàng", mau: "#1d4ed8", dang_dung: true }}];
      _veKhungLocNhan();
      const htmlKhoa = dom["#nhanLocKhung"].innerHTML;
      const soCotKhoa = (htmlKhoa.match(/class="nhan-loc__cot(?:"|\\s)/g) || []).length;

      // 3. Có đủ khach.doc -> lọc 3 cột & build query string + đồng bộ đổi tên / xóa nhãn
      state.toiQuyen = new Set(["hoi_thoai.doc", "khach.doc"]);
      state.convLoc.doc = "chua_doc";
      state.convLoc.nhanHoiThoai = ["ht-1", "ht-deleted"];
      state.convLoc.nhanKhach = ["kh-1"];
      dongBoDanhMucLocNhan(
        [{{ id: "ht-1", ten: "Chờ hàng mới", mau: "#15803d", dang_dung: true }}],
        [{{ id: "kh-1", ten: "Khách VIP", mau: "#b91c1c", dang_dung: true }}],
        false
      );
      const querySauDongBo = chuoiLocHopThu();
      const chipHtml = dom["#nhanfilter"].innerHTML;
      const demKhiCo = dom["#loc-nhan-dem"].textContent;
      const xoaAnKhiCo = dom["#btn-xoa-loc-nhan"].hidden;

      // 4. Trạng thái hệ thống không dùng badge pill .tag và đồng bộ BA-HT-01 (.convo__tt + .conv-dot--wait)
      const hd = hanhDongXuLy({{ id: "c1", mode: "human", status: "escalated" }}, {{ toiId: "u1", quyen: new Set(["hoi_thoai.nhan"]), giaoDuoc: false }});
      const thanhHtml = veThanhThongTin({{ id: "c1", customer_name: "Khách", mode: "human", status: "escalated" }}, hd);

      // 5. chonNhan hỗ trợ chọn nhiều nhãn và loại bỏ trùng / nhãn đã gắn
      const daChon = await chonNhan("hoi_thoai", ["n-0"]);

      console.log(JSON.stringify({{
        thayChiSuaKhach,
        thayCauHinh,
        soCotKhoa,
        htmlKhoa,
        querySauDongBo,
        conHt: state.convLoc.nhanHoiThoai,
        chipHtml,
        demKhiCo,
        xoaAnKhiCo,
        toasts,
        thanhHtml,
        daChonIds: daChon ? daChon.ids : [],
        pushed: pushed.length,
      }}));
    }}
    run();
    """
    out = _node(ma)
    assert out["thayChiSuaKhach"] is False
    assert out["thayCauHinh"] is True
    assert out["soCotKhoa"] == 3
    assert "khach.doc" in out["htmlKhoa"]
    assert "Xử lý ngoài giờ" not in out["htmlKhoa"] and "Quá hạn SLA" not in out["htmlKhoa"]
    assert out["conHt"] == ["ht-1"]
    assert "trang_thai_doc=chua_doc" in out["querySauDongBo"]
    assert "nhan_hoi_thoai_id=ht-1" in out["querySauDongBo"]
    assert "nhan_khach_id=kh-1" in out["querySauDongBo"]
    assert "ht-deleted" not in out["querySauDongBo"]
    assert out["demKhiCo"] == "3" and out["xoaAnKhiCo"] is False
    assert "Chờ hàng mới" in out["chipHtml"] and "Khách VIP" in out["chipHtml"]
    assert any("gỡ khỏi bộ lọc" in m[0] for m in out["toasts"])
    assert "conv-dot--wait" in out["thanhHtml"] and "Chờ tiếp quản" in out["thanhHtml"]
    assert 'class="tag ' not in out["thanhHtml"]
    assert out["daChonIds"] == ["n-1", "n-2"]
    assert out["pushed"] == 0


# =====================================================================
#  2. Backend API + DB Integration Tests (Postgres kiemthu)
# =====================================================================

def _api_app(url: str, nguoi_holder: list[dict]) -> FastAPI:
    from agent import db
    from agent.api.contacts import router as contacts_router
    from agent.api.hoi_thoai_nhan import router as ht_router
    from agent.api.inbox import router as inbox_router
    from agent.api.nhan import router as nhan_router
    from agent.api.routes import nguoi_da_dang_nhap
    from agent.migrations.runner import apply_all

    app = FastAPI()
    for r in (inbox_router, ht_router, nhan_router, contacts_router):
        app.include_router(r)
    app.dependency_overrides[nguoi_da_dang_nhap] = lambda: nguoi_holder[0]

    async def _codec(conn):
        await conn.set_type_codec("jsonb", encoder=json.dumps, decoder=json.loads, schema="pg_catalog")

    @asynccontextmanager
    async def lifespan(_):
        db._pool = await asyncpg.create_pool(url, min_size=1, max_size=3, init=_codec)
        try:
            async with db._pool.acquire() as conn:
                await conn.execute(LUOC_DO.read_text(encoding="utf-8"))
                await apply_all(conn)
            yield
        finally:
            await db._pool.close()
            db._pool = None

    app.router.lifespan_context = lifespan
    return app


def test_api_bo_loc_ba_cot_va_phan_quyen_va_hai_nguoi(csdl_kiem_thu):
    u1_id, u2_id = uuid4(), uuid4()
    u1 = nguoi_thu(
        "cau_hinh.doc", "cau_hinh.sua", "hoi_thoai.doc", "hoi_thoai.ghi_chu",
        "hoi_thoai.xem_tat_ca", "khach.doc", "khach.sua", "khach.xem_tat_ca",
        id=str(u1_id), ten="nv1",
    )
    u2 = nguoi_thu("hoi_thoai.doc", "hoi_thoai.xem_tat_ca", id=str(u2_id), ten="nv2")
    holder = [u1]

    async def _seed():
        conn = await asyncpg.connect(csdl_kiem_thu)
        try:
            await conn.execute(
                "INSERT INTO nguoi_dung (id, ten_dang_nhap, mat_khau_bam, ho_ten) VALUES "
                "($1, 'nv1', 'x', 'Nhân viên 1'), ($2, 'nv2', 'x', 'Nhân viên 2')",
                u1_id, u2_id,
            )
            acc = await conn.fetchval(
                "INSERT INTO channel_accounts (channel, display_name, status, external_account_id) "
                "VALUES ('webchat', 'Web test', 'active', 'web-test-ux01') RETURNING id"
            )
            ct1 = await conn.fetchval("INSERT INTO contacts (display_name) VALUES ('Khách Một') RETURNING id")
            ct2 = await conn.fetchval("INSERT INTO contacts (display_name) VALUES ('Khách Hai') RETURNING id")
            ct3 = await conn.fetchval("INSERT INTO contacts (display_name) VALUES ('Nhóm Không Nhãn') RETURNING id")
            cp1 = await conn.fetchval(
                "INSERT INTO contact_points (contact_id, channel_account_id, external_user_id) VALUES ($1,$2,'e1') RETURNING id",
                ct1, acc,
            )
            cp2 = await conn.fetchval(
                "INSERT INTO contact_points (contact_id, channel_account_id, external_user_id) VALUES ($1,$2,'e2') RETURNING id",
                ct2, acc,
            )
            cp3 = await conn.fetchval(
                "INSERT INTO contact_points (contact_id, channel_account_id, external_user_id) VALUES ($1,$2,'e3') RETURNING id",
                ct3, acc,
            )
            c1 = await conn.fetchval(
                "INSERT INTO conversations (account_id, channel, external_id, customer_ref, customer_name, contact_id, contact_point_id, updated_at) "
                "VALUES ($1,'webchat','c1','e1','Khách Một',$2,$3, now() - interval '1 minute') RETURNING id",
                acc, ct1, cp1,
            )
            c2 = await conn.fetchval(
                "INSERT INTO conversations (account_id, channel, external_id, customer_ref, customer_name, contact_id, contact_point_id, updated_at) "
                "VALUES ($1,'webchat','c2','e2','Khách Hai',$2,$3, now() - interval '2 minute') RETURNING id",
                acc, ct2, cp2,
            )
            c3 = await conn.fetchval(
                "INSERT INTO conversations (account_id, channel, external_id, customer_ref, customer_name, contact_id, contact_point_id, thread_type, updated_at) "
                "VALUES ($1,'webchat','c3','e3','Nhóm Không Nhãn',$2,$3,1, now() - interval '3 minute') RETURNING id",
                acc, ct3, cp3,
            )
            c4 = await conn.fetchval(
                "INSERT INTO conversations (account_id, channel, external_id, customer_ref, customer_name, contact_id, contact_point_id, updated_at) "
                "VALUES ($1,'webchat','c4','e4','Khách Một B', $2, $3, now() - interval '4 minute') RETURNING id",
                acc, ct1, cp1,
            )
            for cid, text in ((c1, "tin khach 1"), (c2, "tin khach 2"), (c3, "tin nhom 3"), (c4, "tin khach 4")):
                await conn.execute(
                    "INSERT INTO messages (conversation_id, direction, role, content, delivery_status) "
                    "VALUES ($1,'inbound','customer',$2,'received')",
                    cid, text,
                )
            return {k: str(v) for k, v in dict(ct1=ct1, ct2=ct2, c1=c1, c2=c2, c3=c3, c4=c4).items()}
        finally:
            await conn.close()

    with TestClient(_api_app(csdl_kiem_thu, holder)) as k:
        ids = asyncio.run(_seed())
        ht_a = k.post("/api/nhan", json={"loai": "hoi_thoai", "ten": "Khiếu nại"}).json()["id"]
        ht_b = k.post("/api/nhan", json={"loai": "hoi_thoai", "ten": "Chờ hàng"}).json()["id"]
        ht_chua_gan = k.post("/api/nhan", json={"loai": "hoi_thoai", "ten": "Nhãn mới chưa gán"}).json()["id"]
        kh_vip = k.post("/api/nhan", json={"loai": "khach", "ten": "Khách VIP"}).json()["id"]
        kh_si = k.post("/api/nhan", json={"loai": "khach", "ten": "Khách sỉ"}).json()["id"]

        # Nhãn mới chưa gán vẫn xuất hiện ở endpoint danh mục dùng cho bộ lọc
        assert ht_chua_gan in [x["id"] for x in k.get("/api/nhan/hoi-thoai").json()["nhan"]]

        assert k.post(f"/api/inbox/conversations/{ids['c1']}/nhan", json={"nhan_id": ht_a}).status_code == 201
        assert k.post(f"/api/inbox/conversations/{ids['c2']}/nhan", json={"nhan_id": ht_b}).status_code == 201
        assert k.post(f"/api/inbox/conversations/{ids['c4']}/nhan", json={"nhan_id": ht_a}).status_code == 201
        assert k.post(f"/api/contacts/{ids['ct1']}/nhan", json={"nhan_id": kh_vip}).status_code == 201
        assert k.post(f"/api/contacts/{ids['ct2']}/nhan", json={"nhan_id": kh_si}).status_code == 201

        # 1. Đánh dấu c1 đã đọc bởi u1 -> u1 thấy c1 ở da_doc; u2 vẫn thấy c1 ở chua_doc
        assert k.post(f"/api/inbox/conversations/{ids['c1']}/read").status_code == 200
        u1_da = [x["id"] for x in k.get("/api/inbox/conversations", params={"trang_thai_doc": "da_doc"}).json()["items"]]
        u1_chua = [x["id"] for x in k.get("/api/inbox/conversations", params={"trang_thai_doc": "chua_doc"}).json()["items"]]
        assert ids["c1"] in u1_da and ids["c1"] not in u1_chua
        assert set(u1_chua) == {ids["c2"], ids["c3"], ids["c4"]}

        holder[0] = u2
        u2_chua = [x["id"] for x in k.get("/api/inbox/conversations", params={"trang_thai_doc": "chua_doc"}).json()["items"]]
        assert ids["c1"] in u2_chua
        # u2 KHÔNG có khach.doc -> lọc nhan_khach_id trả 403
        assert k.get("/api/inbox/conversations", params={"nhan_khach_id": [kh_vip]}).status_code == 403

        holder[0] = u1
        # 2. OR trong cùng nhóm Nhãn hội thoại: [ht_a, ht_b] -> {c1, c2, c4}
        or_ht = [x["id"] for x in k.get("/api/inbox/conversations", params={"nhan_hoi_thoai_id": [ht_a, ht_b]}).json()["items"]]
        assert set(or_ht) == {ids["c1"], ids["c2"], ids["c4"]}

        # 3. Nhãn khách hàng không khớp hội thoại không có contact_id (c3)
        kh_loc = [x["id"] for x in k.get("/api/inbox/conversations", params={"nhan_khach_id": [kh_vip, kh_si]}).json()["items"]]
        assert ids["c3"] not in kh_loc and set(kh_loc) == {ids["c1"], ids["c2"], ids["c4"]}

        # 4. AND giữa 3 cột: chua_doc + [ht_a, ht_b] + [kh_vip] -> chỉ c4 (vì c1 đã đọc, c2 không phải kh_vip)
        combo = [
            x["id"]
            for x in k.get(
                "/api/inbox/conversations",
                params={
                    "trang_thai_doc": "chua_doc",
                    "nhan_hoi_thoai_id": [ht_a, ht_b],
                    "nhan_khach_id": [kh_vip],
                },
            ).json()["items"]
        ]
        assert combo == [ids["c4"]]

        # 5. Phân trang qua nhiều trang (limit=2 trên 3 kết quả)
        p1 = k.get("/api/inbox/conversations", params={"nhan_hoi_thoai_id": [ht_a, ht_b], "limit": 2}).json()
        assert len(p1["items"]) == 2 and p1["next_cursor"]
        p2 = k.get(
            "/api/inbox/conversations",
            params={"nhan_hoi_thoai_id": [ht_a, ht_b], "limit": 2, "cursor": p1["next_cursor"]},
        ).json()
        assert len(p2["items"]) == 1 and p2["next_cursor"] is None
        assert [x["id"] for x in p1["items"] + p2["items"]] == [ids["c1"], ids["c2"], ids["c4"]]

        # 6. Tương thích tham số cũ `nhan_id` và `nhan`
        assert set(x["id"] for x in k.get("/api/inbox/conversations", params={"nhan_id": ht_a}).json()["items"]) == {ids["c1"], ids["c4"]}
        assert set(x["id"] for x in k.get("/api/inbox/conversations", params={"nhan": "khiếu nại"}).json()["items"]) == {ids["c1"], ids["c4"]}

        # 7. Gắn trùng lặp, sai loại nhãn (422), đối tượng không tồn tại (404), vòng đời nhãn
        assert k.post(f"/api/inbox/conversations/{ids['c1']}/nhan", json={"nhan_id": ht_a}).status_code == 201
        assert k.post(f"/api/inbox/conversations/{ids['c1']}/nhan", json={"nhan_id": kh_vip}).status_code == 422
        assert k.post(f"/api/inbox/conversations/{uuid4()}/nhan", json={"nhan_id": ht_a}).status_code == 404
        assert k.delete(f"/api/nhan/{ht_a}").status_code == 409
        assert k.put(f"/api/nhan/{ht_chua_gan}", json={"ten": "Đổi tên mới", "mau": "#15803d", "mo_ta": "", "thu_tu": 50}).status_code == 200
        assert k.post(f"/api/nhan/{ht_chua_gan}/ngung").status_code == 200
        assert ht_chua_gan not in [x["id"] for x in k.get("/api/nhan/hoi-thoai").json()["nhan"]]
        assert k.delete(f"/api/nhan/{ht_chua_gan}").status_code == 204

        # 8. Trường hợp contact_id IS NULL thật sự ở DB không khớp lọc nhan_khach_id
        async def _seed_null_contact():
            conn = await asyncpg.connect(csdl_kiem_thu)
            try:
                await conn.execute("ALTER TABLE conversations ALTER COLUMN contact_id DROP NOT NULL")
                await conn.execute("ALTER TABLE conversations ALTER COLUMN contact_point_id DROP NOT NULL")
                acc_id = await conn.fetchval("SELECT account_id FROM conversations WHERE id = $1::uuid", ids["c1"])
                return str(await conn.fetchval(
                    "INSERT INTO conversations (account_id, channel, external_id, customer_ref, customer_name, contact_id, contact_point_id, updated_at) "
                    "VALUES ($1,'webchat','c-null','e-null','Khách NULL contact', NULL, NULL, now()) RETURNING id",
                    acc_id,
                ))
            finally:
                await conn.close()

        c_null_id = asyncio.run(_seed_null_contact())
        kh_sau_null = [x["id"] for x in k.get("/api/inbox/conversations", params={"nhan_khach_id": [kh_vip, kh_si]}).json()["items"]]
        assert c_null_id not in kh_sau_null


# =====================================================================
#  3. Playwright E2E Desktop & Mobile (kiemthu DB)
# =====================================================================

def test_ba_ux_01_playwright_desktop_va_mobile(monkeypatch):
    dsn = os.getenv("TEST_DATABASE_URL") or os.getenv("DATABASE_URL") or "postgresql://agent:agent@127.0.0.1:5433/kiemthu"
    if urlsplit(dsn).path != "/kiemthu":
        pytest.skip("Cần Postgres kiemthu để chạy kiểm thử trình duyệt BA-UX-01")

    import uvicorn
    from playwright.sync_api import expect, sync_playwright
    from agent import db
    from agent.api.routes import TEN_COOKIE
    from agent.config import settings
    from agent.core.xac_thuc import bam_token
    from agent.main import app

    shots = ROOT / "docs" / "uat_evidence_ba_ux_01"
    shots.mkdir(parents=True, exist_ok=True)

    admin_id, u_only_ht_id, u_only_kh_id = uuid4(), uuid4(), uuid4()
    r_ht_id, r_kh_id = uuid4(), uuid4()
    acc_id = uuid4()
    ct_vip_id, ct_thuong_id, ct_nhom_id = uuid4(), uuid4(), uuid4()
    cp1_id, cp2_id, cp3_id = uuid4(), uuid4(), uuid4()
    conv1_id, conv2_id, conv3_id, conv_nocontact_id = uuid4(), uuid4(), uuid4(), uuid4()
    lbl_ht_a, lbl_ht_b, lbl_ht_new, lbl_ht_del = uuid4(), uuid4(), uuid4(), uuid4()
    lbl_kh_vip, lbl_kh_si = uuid4(), uuid4()

    tok_admin = uuid4().hex + uuid4().hex
    tok_mob = uuid4().hex + uuid4().hex
    tok_only_ht = uuid4().hex + uuid4().hex
    tok_only_kh = uuid4().hex + uuid4().hex
    mk = "UX01-" + uuid4().hex[:6]

    @asynccontextmanager
    async def lifespan(_):
        c = await asyncpg.connect(dsn)
        await c.set_type_codec("jsonb", encoder=json.dumps, decoder=json.loads, schema="pg_catalog")
        protected = await c.fetchval("SELECT to_jsonb(o)::text FROM orders o WHERE ma_don='AS2611262000164YS'")
        tx = c.transaction()
        await tx.start()
        lock = asyncio.Lock()

        class TransactionPool:
            def __getattr__(self, name):
                if name not in {"fetch", "fetchrow", "fetchval", "execute", "executemany"}:
                    raise AttributeError(name)

                async def call(*args, **kwargs):
                    async with lock:
                        return await getattr(c, name)(*args, **kwargs)

                return call

            @asynccontextmanager
            async def acquire(self):
                async with lock:
                    yield c

        db._pool = TransactionPool()
        try:
            # Users
            await c.execute(
                "INSERT INTO nguoi_dung(id,ten_dang_nhap,mat_khau_bam,ho_ten,vai_tro) VALUES"
                "($1,$2,'x','Quản trị UX01','quan_tri'),"
                "($3,$4,'x','Chỉ Hội Thoại','nhan_vien'),"
                "($5,$6,'x','Chỉ Sửa Khách','nhan_vien')",
                admin_id, f"adm_{mk}", u_only_ht_id, f"ht_{mk}", u_only_kh_id, f"kh_{mk}",
            )
            await c.execute(
                "INSERT INTO nguoi_dung_vai_tro(nguoi_dung_id,vai_tro_id) SELECT $1,id FROM vai_tro WHERE ten='Quản trị'",
                admin_id,
            )
            await c.execute("INSERT INTO vai_tro(id,ten,he_thong,dang_dung) VALUES($1,$2,false,true),($3,$4,false,true)",
                            r_ht_id, f"R_HT_{mk}", r_kh_id, f"R_KH_{mk}")
            for q in ("hoi_thoai.doc", "hoi_thoai.ghi_chu"):
                await c.execute("INSERT INTO vai_tro_quyen(vai_tro_id,quyen) VALUES($1,$2)", r_ht_id, q)
            for q in ("khach.doc", "khach.sua", "hoi_thoai.doc"):
                await c.execute("INSERT INTO vai_tro_quyen(vai_tro_id,quyen) VALUES($1,$2)", r_kh_id, q)
            await c.execute("INSERT INTO nguoi_dung_vai_tro(nguoi_dung_id,vai_tro_id) VALUES($1,$2),($3,$4)",
                            u_only_ht_id, r_ht_id, u_only_kh_id, r_kh_id)
            for tok, uid in ((tok_admin, admin_id), (tok_mob, admin_id), (tok_only_ht, u_only_ht_id), (tok_only_kh, u_only_kh_id)):
                await c.execute("INSERT INTO phien(token,nguoi_dung_id,het_han) VALUES($1,$2,now()+interval '2 hours')",
                                bam_token(tok), uid)

            # Channel + Contacts + Conversations
            await c.execute(
                "INSERT INTO channel_accounts(id,channel,display_name,external_account_id,status) VALUES($1,'webchat',$2,$3,'active')",
                acc_id, f"Web UX01 {mk}", f"ext-{mk}",
            )
            for uid in (u_only_ht_id, u_only_kh_id):
                await c.execute("INSERT INTO account_memberships(account_id,user_id) VALUES($1,$2)", acc_id, uid)

            await c.execute("INSERT INTO contacts(id,display_name,phone) VALUES($1,$2,'0901000001'),($3,$4,'0901000002'),($5,$6,'')",
                            ct_vip_id, f"Anh VIP {mk}", ct_thuong_id, f"Chị Thường {mk}", ct_nhom_id, f"Nhóm {mk}")
            await c.execute(
                "INSERT INTO contact_points(id,contact_id,channel_account_id,external_user_id) VALUES($1,$2,$3,$4),($5,$6,$3,$7),($8,$9,$3,$10)",
                cp1_id, ct_vip_id, acc_id, f"p1-{mk}", cp2_id, ct_thuong_id, f"p2-{mk}", cp3_id, ct_nhom_id, f"p3-{mk}",
            )
            await c.execute(
                "INSERT INTO conversations(id,account_id,contact_id,contact_point_id,channel,external_id,customer_name,customer_ref,mode,status,state,thread_type,updated_at) VALUES"
                "($1,$2,$3,$4,'webchat',$5,$6,$5,'human','escalated','open',0, now() - interval '1 minute'),"
                "($7,$2,$8,$9,'webchat',$10,$11,$10,'assist','assist','open',0, now() - interval '2 minute'),"
                "($12,$2,$3,$4,'webchat',$13,$14,$13,'auto','auto','open',0, now() - interval '3 minute'),"
                "($15,$2,$16,$17,'webchat',$18,$19,$18,'human','escalated','open',1, now() - interval '4 minute')",
                conv1_id, acc_id, ct_vip_id, cp1_id, f"cv1-{mk}", f"Anh VIP 1 {mk}",
                conv2_id, ct_thuong_id, cp2_id, f"cv2-{mk}", f"Chị Thường 2 {mk}",
                conv3_id, f"cv3-{mk}", f"Anh VIP 3 Đã Đọc {mk}",
                conv_nocontact_id, ct_nhom_id, cp3_id, f"cv4-{mk}", f"Nhóm Không Khách {mk}",
            )
            for cid, txt in ((conv1_id, "Cần hỗ trợ đơn"), (conv2_id, "Hỏi giá kem"), (conv3_id, "Cảm ơn shop"), (conv_nocontact_id, "Tin nhóm")):
                await c.execute(
                    "INSERT INTO messages(conversation_id,direction,role,content,delivery_status,created_at) "
                    "VALUES($1,'inbound','customer',$2,'received', now() - interval '5 minute')",
                    cid, txt,
                )
            # Mark conv3 read by admin
            await c.execute(
                "INSERT INTO conversation_reads(conversation_id,user_id,last_read_at) VALUES($1,$2,now())",
                conv3_id, admin_id,
            )

            # Labels
            await c.execute(
                "INSERT INTO nhan(id,loai,ten,mau,thu_tu) VALUES"
                "($1,'hoi_thoai',$2,'#b91c1c',10),"
                "($3,'hoi_thoai',$4,'#1d4ed8',20),"
                "($5,'hoi_thoai',$6,'#15803d',30),"
                "($7,'hoi_thoai',$8,'#6d28d9',40),"
                "($9,'khach',$10,'#b45309',10),"
                "($11,'khach',$12,'#0e7490',20)",
                lbl_ht_a, f"Khiếu nại {mk}",
                lbl_ht_b, f"Chờ hàng {mk}",
                lbl_ht_new, f"Chưa gắn {mk}",
                lbl_ht_del, f"Sắp xoá {mk}",
                lbl_kh_vip, f"VIP {mk}",
                lbl_kh_si, f"Sỉ {mk}",
            )
            await c.execute(
                "INSERT INTO hoi_thoai_gan_nhan(conversation_id,nhan_id) VALUES($1,$2),($3,$4),($5,$2)",
                conv1_id, lbl_ht_a, conv2_id, lbl_ht_b, conv3_id,
            )
            await c.execute(
                "INSERT INTO khach_gan_nhan(contact_id,nhan_id) VALUES($1,$2),($3,$4)",
                ct_vip_id, lbl_kh_vip, ct_thuong_id, lbl_kh_si,
            )
            yield
        finally:
            await tx.rollback()
            assert protected == await c.fetchval("SELECT to_jsonb(o)::text FROM orders o WHERE ma_don='AS2611262000164YS'")
            db._pool = None
            await c.close()

    monkeypatch.setattr(settings, "database_url", dsn)
    monkeypatch.setattr(app.router, "lifespan_context", lifespan)
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    base = f"http://127.0.0.1:{port}"
    server = uvicorn.Server(uvicorn.Config(app, log_level="error", timeout_graceful_shutdown=2))
    threading.Thread(target=lambda: server.run(sockets=[sock]), daemon=True).start()
    try:
        for _ in range(100):
            if server.started:
                break
            time.sleep(0.05)

        with sync_playwright() as pw:
            browser = pw.chromium.launch()

            # ---------- Desktop (1440x900) ----------
            ctx = browser.new_context(viewport={"width": 1440, "height": 900})
            ctx.add_cookies([{"name": TEN_COOKIE, "value": tok_admin, "url": base}])
            page = ctx.new_page()
            page_errs, console_errs, status_403 = [], [], []
            allow_422_once = [False]
            page.on("pageerror", lambda e: page_errs.append(str(e)))
            page.on("console", lambda m: None if (m.type != "error" or (allow_422_once[0] and "422" in m.text)) else console_errs.append(m.text))
            page.on("response", lambda r: status_403.append(r.url) if r.status == 403 else None)

            page.goto(base, wait_until="load")
            page.wait_for_function("() => typeof _NAV !== 'undefined' && _NAV.sanSang === true")
            expect(page.locator(f'#convlist [data-conv="{conv1_id}"]')).to_be_visible()

            # Kiểm tra mở dropdown 3 cột không tạo History entry và chứa nhãn mới chưa gán
            h_truoc = page.evaluate("history.length")
            idx_truoc = page.evaluate("_NAV.idx")
            page.click("#btn-loc-nhan")
            expect(page.locator("#nhanLocKhung")).to_be_visible()
            assert page.locator("#nhanLocKhung .nhan-loc__cot").count() == 3
            expect(page.locator("#nhanLocKhung")).to_contain_text(f"Chưa gắn {mk}")
            assert page.evaluate("history.length") == h_truoc
            assert page.evaluate("_NAV.idx") == idx_truoc
            page.screenshot(path=str(shots / "desktop-3col-filter-open.png"))

            # Kiểm tra dropdown vẫn mở & không mất tick nháp khi refresh() chạy
            page.locator(f'#nhanLocKhung [data-loc-ht="{lbl_ht_a}"]').check()
            page.locator(f'#nhanLocKhung [data-loc-kh="{lbl_kh_vip}"]').check()
            page.evaluate("refresh()")
            page.wait_for_timeout(300)
            expect(page.locator("#nhanLocKhung")).to_be_visible()
            assert page.locator(f'#nhanLocKhung [data-loc-ht="{lbl_ht_a}"]').is_checked()
            assert page.locator(f'#nhanLocKhung [data-loc-kh="{lbl_kh_vip}"]').is_checked()

            # Chọn thêm Trạng thái đọc = Chưa đọc -> Áp dụng
            page.locator('#nhanLocKhung [data-loc-doc="chua_doc"]').check()
            page.click('#nhanLocKhung [data-loc-ap-dung]')
            expect(page.locator("#nhanLocKhung")).to_be_hidden()
            expect(page.locator("#loc-nhan-dem")).to_have_text("3")
            # Chỉ conv1 khớp (chưa đọc + Khiếu nại + VIP); conv3 đã đọc nên không khớp
            expect(page.locator(f'#convlist [data-conv="{conv1_id}"]')).to_be_visible()
            expect(page.locator(f'#convlist [data-conv="{conv2_id}"]')).to_have_count(0)
            expect(page.locator(f'#convlist [data-conv="{conv3_id}"]')).to_have_count(0)
            expect(page.locator(f'#convlist [data-conv="{conv_nocontact_id}"]')).to_have_count(0)
            assert page.evaluate("history.length") == h_truoc

            # Mở conv1 (đang lọc Chưa đọc) -> đánh dấu đã đọc, giữ thread conv1 ở #convdetail, list cập nhật
            page.click(f'#convlist [data-conv="{conv1_id}"]')
            expect(page.locator("#convdetail")).to_contain_text(f"Anh VIP 1 {mk}")
            expect(page.locator("#convdetail .convo__tt .conv-dot--wait")).to_be_visible()
            expect(page.locator("#convdetail .convo__tt")).to_contain_text("Chờ tiếp quản")
            page.wait_for_timeout(350)
            # convdetail vẫn giữ hội thoại đang xem sau khi read xong
            expect(page.locator("#convdetail")).to_contain_text(f"Anh VIP 1 {mk}")
            expect(page.locator("#convdetail")).to_contain_text("Cần hỗ trợ đơn")
            page.screenshot(path=str(shots / "desktop-status-and-labels.png"))

            # Gỡ chip trạng thái đọc, chuyển lọc sang nhãn Sắp xoá -> đổi tên/xóa nhãn đang lọc
            page.click('#nhanfilter [data-bo-loc-doc]')
            expect(page.locator("#loc-nhan-dem")).to_have_text("2")
            page.click('#btn-xoa-loc-nhan')
            expect(page.locator("#loc-nhan-dem")).to_be_hidden()

            # Test gán NHIỀU nhãn cùng lúc + trường hợp thành công một phần
            page.click(f'#convlist [data-conv="{conv2_id}"]')
            expect(page.locator("#convdetail")).to_contain_text(f"Chị Thường 2 {mk}")
            page.click('#convdetail [data-nhan-them="hoi_thoai"]')
            expect(page.locator("#congHoi")).not_to_have_class("is-off")
            page.locator(f'#hoiTruong input[value="{lbl_ht_a}"]').check()
            page.locator(f'#hoiTruong input[value="{lbl_ht_del}"]').check()
            # Ngừng nhãn lbl_ht_del qua API nền trước khi bấm Lưu để tạo ca thành công 1 phần
            allow_422_once[0] = True
            page.evaluate(f"api('/nhan/{lbl_ht_del}/ngung', {{ method: 'POST' }})")
            page.wait_for_timeout(150)
            page.click("#hoiNut")
            expect(page.locator("#toast")).to_contain_text("Đã gắn:")
            expect(page.locator("#toast")).to_contain_text("Không gắn được:")
            expect(page.locator("#convdetail .nhanbar")).to_contain_text(f"Khiếu nại {mk}")
            allow_422_once[0] = False

            # Test chuyển bộ lọc nhanh khi request đầu bị delay -> response cũ không ghi đè mới
            delay_hit = [0]
            def _slow_route(route):
                url = route.request.url
                if f"nhan_hoi_thoai_id={lbl_ht_b}" in url and delay_hit[0] == 0:
                    delay_hit[0] += 1
                    time.sleep(0.5)
                route.continue_()

            page.route("**/api/inbox/conversations**", _slow_route)
            page.click("#btn-loc-nhan")
            page.locator(f'#nhanLocKhung [data-loc-ht="{lbl_ht_b}"]').check()
            page.click('#nhanLocKhung [data-loc-ap-dung]')
            # Lập tức chuyển sang filter khác (nhãn mới chưa gán -> kết quả rỗng) khi request đầu còn đang chờ
            page.click("#btn-loc-nhan")
            page.locator(f'#nhanLocKhung [data-loc-ht="{lbl_ht_b}"]').uncheck()
            page.locator(f'#nhanLocKhung [data-loc-ht="{lbl_ht_new}"]').check()
            page.click('#nhanLocKhung [data-loc-ap-dung]')
            page.wait_for_timeout(750)
            # Kết quả phải khớp bộ lọc MỚI (rỗng), KHÔNG bị response cũ của lbl_ht_b ghi đè!
            expect(page.locator("#convlist")).to_contain_text("Không có hội thoại nào khớp.")
            page.unroute("**/api/inbox/conversations**")
            page.click("#btn-xoa-loc-nhan")

            # Đổi tên nhãn & xóa nhãn trong khi đang áp dụng bộ lọc
            page.click("#btn-loc-nhan")
            page.locator(f'#nhanLocKhung [data-loc-ht="{lbl_ht_new}"]').check()
            page.click('#nhanLocKhung [data-loc-ap-dung]')
            expect(page.locator("#nhanfilter")).to_contain_text(f"Chưa gắn {mk}")
            page.evaluate(f"api('/nhan/{lbl_ht_new}', {{ method: 'PUT', body: JSON.stringify({{ ten: 'Đã đổi tên {mk}', mau: '#15803d', mo_ta: '', thu_tu: 30 }}) }})")
            page.evaluate("refresh()")
            expect(page.locator("#nhanfilter")).to_contain_text(f"Đã đổi tên {mk}")
            # Xóa nhãn đang lọc -> tự gỡ khỏi bộ lọc và báo rõ
            page.evaluate(f"api('/nhan/{lbl_ht_new}', {{ method: 'DELETE' }})")
            page.evaluate("refresh()")
            expect(page.locator("#toast")).to_contain_text("đã gỡ khỏi bộ lọc")
            expect(page.locator("#loc-nhan-dem")).to_be_hidden()

            assert not status_403, f"Admin không được gặp 403: {status_403}"
            assert not page_errs and not console_errs, (page_errs, console_errs)
            ctx.close()

            # ---------- RBAC: chỉ có hoi_thoai.doc (thiếu khach.doc) ----------
            ctx_ht = browser.new_context(viewport={"width": 1280, "height": 800})
            ctx_ht.add_cookies([{"name": TEN_COOKIE, "value": tok_only_ht, "url": base}])
            p_ht = ctx_ht.new_page()
            ht_403 = []
            p_ht.on("response", lambda r: ht_403.append(r.url) if r.status == 403 else None)
            p_ht.goto(base, wait_until="load")
            p_ht.wait_for_function("() => typeof _NAV !== 'undefined' && _NAV.sanSang === true")
            p_ht.click("#btn-loc-nhan")
            expect(p_ht.locator("#nhanLocKhung .nhan-loc__cot")).to_have_count(3)
            expect(p_ht.locator("#nhanLocKhung .nhan-loc__cot.is-khoa")).to_contain_text("khach.doc")
            assert not ht_403, f"Không được gọi /api/nhan/khach gây 403: {ht_403}"
            ctx_ht.close()

            # ---------- RBAC: chỉ có khach.sua + khach.doc (thiếu cau_hinh.doc) ----------
            ctx_kh = browser.new_context(viewport={"width": 1280, "height": 800})
            ctx_kh.add_cookies([{"name": TEN_COOKIE, "value": tok_only_kh, "url": base}])
            p_kh = ctx_kh.new_page()
            kh_403 = []
            p_kh.on("response", lambda r: kh_403.append(r.url) if r.status == 403 else None)
            p_kh.goto(f"{base}/#/cauhinhchung/cc-nhan", wait_until="load")
            p_kh.wait_for_function("() => typeof _NAV !== 'undefined' && _NAV.sanSang === true")
            # Tab cc-nhan bị chặn truy cập -> không gọi /api/nhan gây 403
            expect(p_kh.locator('button.tabbar__nut[data-tab="cc-nhan"]')).to_be_hidden()
            assert not kh_403, f"Tài khoản khach.sua không được gọi /api/nhan gây 403: {kh_403}"
            ctx_kh.close()

            # ---------- Mobile (375x812 & 390x844) ----------
            for vw, vh, ten in ((375, 812, "375"), (390, 844, "390")):
                mctx = browser.new_context(viewport={"width": vw, "height": vh})
                mctx.add_cookies([{"name": TEN_COOKIE, "value": tok_mob, "url": base}])
                mp = mctx.new_page()
                mp_errs = []
                mp.on("pageerror", lambda e, errs=mp_errs: errs.append(str(e)))
                mp.goto(base, wait_until="load")
                mp.wait_for_function("() => typeof _NAV !== 'undefined' && _NAV.sanSang === true")
                mp.click("#btn-loc-nhan")
                expect(mp.locator("#nhanLocKhung")).to_be_visible()
                assert mp.locator("#nhanLocKhung .nhan-loc__cot").count() == 3
                overflow = mp.evaluate("document.documentElement.scrollWidth > document.documentElement.clientWidth")
                box_ok = mp.evaluate("""() => {
                  const r = document.getElementById('nhanLocKhung').getBoundingClientRect();
                  return r.left >= 0 && r.right <= window.innerWidth + 1;
                }""")
                assert not overflow and box_ok, (vw, overflow, box_ok)
                if vw == 375:
                    mp.locator('#nhanLocKhung [data-loc-doc="chua_doc"]').scroll_into_view_if_needed()
                    mp.locator('#nhanLocKhung [data-loc-doc="chua_doc"]').check()
                    mp.locator(f'#nhanLocKhung [data-loc-ht="{lbl_ht_a}"]').scroll_into_view_if_needed()
                    mp.locator(f'#nhanLocKhung [data-loc-ht="{lbl_ht_a}"]').check()
                    mp.screenshot(path=str(shots / f"mobile-{ten}-3col-filter.png"))
                    mp.locator('#nhanLocKhung [data-loc-ap-dung]').scroll_into_view_if_needed()
                    mp.click('#nhanLocKhung [data-loc-ap-dung]')
                    expect(mp.locator("#nhanLocKhung")).to_be_hidden()
                    expect(mp.locator("#loc-nhan-dem")).to_have_text("2")
                else:
                    mp.screenshot(path=str(shots / f"mobile-{ten}-3col-filter.png"))
                assert not mp_errs, mp_errs
                mctx.close()

            browser.close()
    finally:
        server.should_exit = True
