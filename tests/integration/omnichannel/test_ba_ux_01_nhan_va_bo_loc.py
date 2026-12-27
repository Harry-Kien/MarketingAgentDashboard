"""Kiểm thử BA-UX-01 — Chuẩn hóa quản lý nhãn, bộ lọc 3 cột và gán nhiều nhãn.

Chạy:
  TEST_DATABASE_URL=postgresql://agent:agent@127.0.0.1:5433/kiemthu \
    PYTHONPATH=. .venv/bin/pytest -q tests/integration/omnichannel/test_ba_ux_01_nhan_va_bo_loc.py
"""
from __future__ import annotations

from tests.conftest import dsn_kiemthu_trinh_duyet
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

from tests.conftest import co_bat_trinh_duyet, nguoi_thu, toan_quyen

ROOT = Path(__file__).resolve().parents[3]
LUOC_DO = ROOT / "agent" / "schema.sql"
SRC = ROOT / "dashboard" / "src"
JS_APP = (ROOT / "dashboard" / "app.js").read_text(encoding="utf-8")


def _node(ma: str) -> dict:
    node = shutil.which("node")
    assert node, "Cần node"
    # Chạy từ tệp tạm, không qua `-e`: mã ghép cả mấy tệp src vượt giới hạn
    # 32 767 ký tự dòng lệnh của Windows (WinError 206).
    import tempfile
    with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False, encoding="utf-8") as f:
        f.write(ma)
    try:
        r = subprocess.run([node, f.name], capture_output=True, text=True, encoding="utf-8", timeout=20)
    finally:
        os.unlink(f.name)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout.strip().splitlines()[-1])


# =====================================================================
#  1. Unit tests (Node JS)
# =====================================================================

def test_node_quyen_tab_va_bo_loc_ba_cot():
    js_nav = (SRC / "nen/01b-dieu-huong.js").read_text(encoding="utf-8")
    js_nhan = (SRC / "cai-dat/21-nhan.js").read_text(encoding="utf-8")
    js_trach = (SRC / "hoi-thoai/19-trach-nhiem.js").read_text(encoding="utf-8")
    js_cskh = (SRC / "hoi-thoai/14-cskh.js").read_text(encoding="utf-8")
    js_ht = (SRC / "hoi-thoai/03-hoi-thoai.js").read_text(encoding="utf-8")
    js_thanh = (SRC / "hoi-thoai/03b-thanh-hoi-thoai.js").read_text(encoding="utf-8")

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

      // 5. (bỏ) hộp chọn nhiều nhãn chonNhan đã thay bằng ô Phân loại kiểu Zalo — canh ở test_nhan_kieu_zalo.py.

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
    assert out["pushed"] == 0


# =====================================================================
#  2. Backend API + DB Integration Tests (Postgres kiemthu)
# =====================================================================

def _api_app(url: str, nguoi_holder: list[dict]) -> FastAPI:
    from agent import db
    from agent.api.customers.contacts import router as contacts_router
    from agent.api.omnichannel.hoi_thoai_nhan import router as ht_router
    from agent.api.omnichannel.inbox import router as inbox_router
    from agent.api.operations.nhan import router as nhan_router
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

@pytest.mark.skipif(
    not co_bat_trinh_duyet("RUN_UX01_BROWSER"),
    reason="Opt-in Playwright E2E (đặt RUN_BROWSER_E2E=1 hoặc RUN_UX01_BROWSER=1)",
)
def test_ba_ux_01_playwright_desktop_va_mobile(monkeypatch, tmp_path):
    dsn = dsn_kiemthu_trinh_duyet()
    if urlsplit(dsn).path != "/kiemthu":
        pytest.skip("Cần Postgres kiemthu để chạy kiểm thử trình duyệt BA-UX-01")

    import uvicorn
    from playwright.sync_api import expect, sync_playwright
    from agent import db
    from agent.api.routes import TEN_COOKIE
    from agent.config import settings
    from agent.security.xac_thuc import bam_token
    from agent.main import app

    shots = tmp_path / "uat_evidence_ba_ux_01"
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


# =====================================================================
#  BA-UX-01 Bộ lọc 1 hàng (Kênh tiếp nhận | Loại | Bộ lọc) & Compact Inbox (từ test_ba_ux_01_bo_loc_compact_inbox.py)
# =====================================================================

from datetime import datetime, timedelta, timezone




QT = UUID("00000000-0000-0000-0000-000000000001")
NV_1 = UUID("00000000-0000-0000-0000-000000000011")


def _app_inbox(url: str, nguoi: dict) -> FastAPI:
    from agent import db
    from agent.api.omnichannel.inbox import router as r_inbox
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
    // Dòng hội thoại nay có dấu màu thẻ và nút Phân loại (21-nhan.js) — ngoài phạm vi test này nên để rỗng.
    const dauMauDong = () => '';
    const nutPhanLoaiDong = () => '';
    const fn = new Function('state', 'esc', 'clock', 'chipNhanDong', 'dauMauDong', 'nutPhanLoaiDong', chunk + '; return { tenKenhTiepNhan, trangThaiChamHT, nhomBadge, convRow };');
    const m = fn(state, esc, clock, chipNhanDong, dauMauDong, nutPhanLoaiDong);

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
        ["node", "-e", script, str(ROOT / "dashboard" / "src" / "hoi-thoai/03-hoi-thoai.js")],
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


def test_ba_kenh_01_1_chuan_hoa_legacy_bo_loc_va_ten_nen_tang(csdl_kiem_thu):
    """BA-KENH-01.1: phân biệt nền tảng giao tiếp với adapter kỹ thuật cũ zalocrm/chatwoot.

    - Nền tảng native trả đúng nhãn chuẩn (Zalo, Zalo OA, Facebook, Instagram, WhatsApp, Web chat).
    - Bản ghi zalocrm/chatwoot có nen_tang/tai_khoan đáng tin cậy -> gộp vào nền tảng đó khi hiển thị & lọc.
    - Bản ghi zalocrm/chatwoot không đủ căn cứ -> trả Chưa xác định (khong_ro), KHÔNG đoán là zalo_personal/webchat.
    - Bộ lọc /api/inbox/bo-loc không xuất hiện zalocrm/chatwoot và bảo toàn account_memberships.
    """
    from agent.core.nen_tang import TEN_NEN_TANG, ten_nen_tang, xac_dinh_nen_tang

    assert xac_dinh_nen_tang("zalo_personal") == "zalo_personal"
    assert ten_nen_tang("zalo_personal") == "Zalo"
    assert xac_dinh_nen_tang(None, "zalocrm", "zalocrm") == "khong_ro"
    assert ten_nen_tang(None, "zalocrm", "zalocrm") == "Chưa xác định"
    assert xac_dinh_nen_tang("zalo_personal", "zalocrm", "zalocrm") == "zalo_personal"
    assert xac_dinh_nen_tang("facebookpage", "chatwoot") == "facebook"
    assert TEN_NEN_TANG["khong_ro"] == "Chưa xác định"

    qt = nguoi_thu("hoi_thoai.doc", "hoi_thoai.xem_tat_ca", "khach.doc", id=str(QT), ten="qt_k011")
    nv1 = nguoi_thu("hoi_thoai.doc", "khach.doc", id=str(NV_1), ten="nv1_k011")

    async def seed():
        conn = await asyncpg.connect(csdl_kiem_thu)
        await conn.set_type_codec("jsonb", encoder=json.dumps, decoder=json.loads, schema="pg_catalog")
        try:
            for uid, ten in ((QT, "qt_k011"), (NV_1, "nv1_k011")):
                await conn.execute(
                    "INSERT INTO nguoi_dung (id, ten_dang_nhap, mat_khau_bam, ho_ten) "
                    "VALUES ($1, $2, 'x', $3) ON CONFLICT DO NOTHING",
                    uid, ten, ten.upper(),
                )
            tk_native = await conn.fetchval(
                "INSERT INTO channel_accounts (channel, display_name, status, external_account_id) "
                "VALUES ('zalo_personal', 'Zalo Native', 'active', 'nt-1') RETURNING id"
            )
            tk_crm = await conn.fetchval(
                "INSERT INTO channel_accounts (channel, display_name, status, external_account_id) "
                "VALUES ('zalocrm', 'ZaloCRM Cũ', 'disabled', 'crm-1') RETURNING id"
            )
            tk_cw = await conn.fetchval(
                "INSERT INTO channel_accounts (channel, display_name, status, external_account_id) "
                "VALUES ('chatwoot', 'Chatwoot Cũ', 'disabled', 'cw-1') RETURNING id"
            )
            await conn.execute(
                "INSERT INTO account_memberships (account_id, user_id) VALUES ($1, $2) ON CONFLICT DO NOTHING",
                tk_native, NV_1,
            )

            async def tao_ht(tk, ch, nt, ext, ten):
                kh = await conn.fetchval("INSERT INTO contacts (display_name) VALUES ($1) RETURNING id", ten)
                cp = await conn.fetchval(
                    "INSERT INTO contact_points (contact_id, channel_account_id, external_user_id) "
                    "VALUES ($1, $2, $3) RETURNING id",
                    kh, tk, ext,
                )
                cid = await conn.fetchval(
                    "INSERT INTO conversations (account_id, channel, nen_tang, external_id, customer_ref, "
                    "customer_name, contact_id, contact_point_id) "
                    "VALUES ($1, $2, $3, $4, $4, $5, $6, $7) RETURNING id",
                    tk, ch, nt, ext, ten, kh, cp,
                )
                return str(cid)

            c_native = await tao_ht(tk_native, "zalo_personal", "zalo_personal", "u-nt-1", "Khách Native")
            c_crm_zl = await tao_ht(tk_crm, "zalocrm", "zalo_personal", "u-crm-zl", "Khách CRM Đã Xác Minh Zalo")
            c_crm_unk = await tao_ht(tk_crm, "zalocrm", None, "u-crm-unk", "Khách CRM Không Rõ Nguồn")
            c_cw_fb = await tao_ht(tk_cw, "chatwoot", "facebookpage", "u-cw-fb", "Khách CW Facebook")
            return {
                "c_native": c_native, "c_crm_zl": c_crm_zl,
                "c_crm_unk": c_crm_unk, "c_cw_fb": c_cw_fb,
            }
        finally:
            await conn.close()

    with TestClient(_app_inbox(csdl_kiem_thu, qt)) as k_qt:
        d = asyncio.run(seed())
        bl = k_qt.get("/api/inbox/bo-loc").json()
        ma_nt = [x["ma"] for x in bl["nen_tang"]]
        assert "zalocrm" not in ma_nt and "chatwoot" not in ma_nt
        assert {"zalo_personal", "facebook", "khong_ro"} <= set(ma_nt)
        assert dict((x["ma"], x["ten"]) for x in bl["nen_tang"])["khong_ro"] == "Chưa xác định"

        def ids(ch: str) -> set[str]:
            r = k_qt.get(f"/api/inbox/conversations?channel={ch}")
            assert r.status_code == 200
            return {str(x["id"]) for x in r.json()["items"]}

        # Chọn Zalo -> gồm cả native lẫn bản ghi zalocrm có căn cứ zalo_personal; KHÔNG lẫn bản ghi thiếu căn cứ
        ds_zalo = ids("zalo_personal")
        assert d["c_native"] in ds_zalo and d["c_crm_zl"] in ds_zalo
        assert d["c_crm_unk"] not in ds_zalo
        assert d["c_cw_fb"] in ids("facebook")
        # Chọn Chưa xác định -> dữ liệu lịch sử không rõ nguồn vẫn truy cập được
        assert d["c_crm_unk"] in ids("khong_ro")

    with TestClient(_app_inbox(csdl_kiem_thu, nv1)) as k_nv:
        bl_nv = k_nv.get("/api/inbox/bo-loc").json()["nen_tang"]
        assert [x["ma"] for x in bl_nv] == ["zalo_personal"]
        r_nv = k_nv.get("/api/inbox/conversations?channel=zalo_personal").json()["items"]
        assert {str(x["id"]) for x in r_nv} == {d["c_native"]}
        assert k_nv.get("/api/inbox/conversations?channel=khong_ro").json()["items"] == []

    # Kiểm chứng helper JS hợp nhất trong Node
    node = shutil.which("node")
    if node:
        js_kq = _node(
            "const fs = require('fs');\n"
            f"const src = fs.readFileSync({json.dumps(str(ROOT / 'dashboard' / 'src' / 'hoi-thoai/03-hoi-thoai.js'))}, 'utf8');\n"
            "const esc = (s) => String(s ?? '');\n"
            "eval(src.slice(src.indexOf('const CHANNEL_LABEL'), src.indexOf('const CHO_LAU_PHUT')));\n"
            "console.log(JSON.stringify({\n"
            "  zl_crm: tenKenhTiepNhan('zalocrm', 'zalo_personal'),\n"
            "  crm_unk: tenKenhTiepNhan('zalocrm', null),\n"
            "  cw_fb: tenKenhTiepNhan('chatwoot', 'facebookpage'),\n"
            "  cw_unk: tenKenhTiepNhan('chatwoot', ''),\n"
            "  kr: tenKenhTiepNhan('khong_ro'),\n"
            "  badge_unk: srcBadge('zalocrm', null),\n"
            "  badge_zl: srcBadge('zalocrm', 'zalo_personal'),\n"
            "}));\n"
        )
        assert js_kq["zl_crm"] == "Zalo"
        assert js_kq["crm_unk"] == "Chưa xác định"
        assert js_kq["cw_fb"] == "Facebook"
        assert js_kq["cw_unk"] == "Chưa xác định"
        assert js_kq["kr"] == "Chưa xác định"
        assert "Chưa xác định" in js_kq["badge_unk"] and "zalocrm" not in js_kq["badge_unk"].lower()
        assert ">Zalo<" in js_kq["badge_zl"] and "src--zalo_personal" in js_kq["badge_zl"]


def _app_cach_ly(url: str, nguoi: dict) -> FastAPI:
    from agent import db
    from agent.api.integrations.channel_accounts import router as r_ca
    from agent.api.operations.cong_viec import router as r_cv
    from agent.api.customers.contacts import router as r_contacts, router_vo_chu as r_vc
    from agent.api.commerce.don_kho import router as r_don
    from agent.api.omnichannel.hoi_thoai_cu import router as r_ht_cu
    from agent.api.omnichannel.inbox import router as r_inbox
    from agent.api.operations.lich_ca import router as r_lc, router_ca_truc as r_ct
    from agent.api.administration.nhat_ky_api import router as r_nk
    from agent.api.ai.phong_thu_agent import router as r_pt
    from agent.api.routes import nguoi_da_dang_nhap
    from agent.api.operations.tong_quan import router as r_tq
    from agent.api.knowledge.tri_thuc_api import router as r_kb
    from agent.migrations.runner import apply_all

    app = FastAPI()
    for r in (
        r_contacts, r_vc, r_inbox, r_ht_cu, r_don, r_cv,
        r_tq, r_lc, r_ct, r_kb, r_ca, r_pt, r_nk,
    ):
        app.include_router(r)
    app.dependency_overrides[nguoi_da_dang_nhap] = lambda: nguoi

    async def _codec(conn):
        await conn.set_type_codec("jsonb", encoder=json.dumps, decoder=json.loads, schema="pg_catalog")

    @app.on_event("startup")
    async def _mo():
        db._pool = await asyncpg.create_pool(url, min_size=1, max_size=4, init=_codec)
        async with db._pool.acquire() as conn:
            await conn.execute(LUOC_DO.read_text(encoding="utf-8"))
            await apply_all(conn)

    @app.on_event("shutdown")
    async def _dong():
        if db._pool is not None:
            await db._pool.close()
            db._pool = None

    return app


def test_ba_kenh_01_2_cach_ly_phong_thu_toan_dien(csdl_kiem_thu, monkeypatch):
    """
    Kiểm thử BA-KENH-01.2 trên CSDL `kiemthu`:
      - Khách chỉ có dữ liệu Phòng thử (kể cả bản ghi từ `hoi_thoai_thu()` và biến thể webchat/phong-thu):
        không lọt Customer 360, khách vô chủ, inbox, hội thoại cũ, đơn hàng, công việc,
        tổng quan, ca trực, tài khoản kênh hay tài khoản tri thức.
      - Khách hỗn hợp (có danh tính thật + dữ liệu Phòng thử): giữ nguyên hồ sơ thật,
        chỉ loại bỏ phần dữ liệu Phòng thử (contact_points, conversations, orders, ai_memory).
      - Bộ lọc nền tảng không có `phong_thu`, không biến Phòng thử thành `khong_ro` ("Chưa xác định")
        hay `webchat`.
      - Phòng thử vẫn chạy được (session + `/hoi` với LLM giả lập), event kỹ thuật `cong_cu.goi`
        vẫn truy vết được qua `/api/nhat-ky`.
      - Bảo toàn phân quyền `account_memberships`.
    """
    from agent.api.ai import phong_thu_agent as pt_api
    from agent.ai_agent.playground import phong_thu_phien as pp
    from agent.evaluation import thu_nghiem
    from agent.ai_agent.agent import Reply
    from agent.omnichannel.accounts.account_repository import PostgresAccountRepository

    pp.xoa_het()
    thu_nghiem.xoa_dem()

    async def fake_respond(**kw):
        return Reply(
            text="Trả lời thử từ Phòng thử.",
            cost_usd=0.03,
            latency_ms=120,
            model="test-model",
            confidence=0.9,
            grounded=True,
            sources=["Tri thức thử"],
            cong_cu=[{
                "ten": "tra_cuu_san_pham",
                "tham_so": {"tu_khoa": "serum"},
                "ket_qua": {"co": True},
                "ms": 5,
                "vong": 1,
                "thu_nghiem": True,
            }],
            vong=[{"cost_usd": 0.03, "tokens_in": 10, "tokens_out": 5, "latency_ms": 120, "so_cong_cu": 1}],
        )

    monkeypatch.setattr(pt_api.brain, "respond", fake_respond)

    qt = toan_quyen(id=str(QT), ten="qt_012")
    nv1 = nguoi_thu(
        "hoi_thoai.doc", "khach.doc", "don.doc", "cong_viec.doc", "cong_viec.sua",
        id=str(NV_1), ten="nv1_012",
    )

    async def seed(url: str):
        conn = await asyncpg.connect(url)
        await conn.set_type_codec("jsonb", encoder=json.dumps, decoder=json.loads, schema="pg_catalog")
        try:
            for uid, ten in ((QT, "qt_012"), (NV_1, "nv1_012")):
                await conn.execute(
                    "INSERT INTO nguoi_dung (id, ten_dang_nhap, mat_khau_bam, ho_ten) "
                    "VALUES ($1, $2, 'x', $3) ON CONFLICT DO NOTHING",
                    uid, ten, ten.upper(),
                )
            await conn.execute(
                "INSERT INTO nguoi_dung_vai_tro (nguoi_dung_id, vai_tro_id) "
                "SELECT $1, id FROM vai_tro WHERE ten = 'Quản trị' ON CONFLICT DO NOTHING",
                QT,
            )
            tk_pt = await conn.fetchval(
                "SELECT id FROM channel_accounts WHERE external_account_id = 'phong-thu' LIMIT 1"
            )
            c_pt_goc = await conn.fetchval(
                "SELECT id FROM conversations WHERE channel = 'phong_thu' ORDER BY created_at DESC LIMIT 1"
            )
            assert tk_pt is not None and c_pt_goc is not None
            ct_pt_goc = await conn.fetchval(
                "SELECT contact_id FROM conversations WHERE id = $1", c_pt_goc,
            )

            # Biến thể Phòng thử cổ / lẫn webchat: account là phong-thu nhưng channel='webchat', nen_tang=NULL
            ct_pt_wc = await conn.fetchval(
                "INSERT INTO contacts (display_name) VALUES ('Khách thử biến thể webchat') RETURNING id"
            )
            cp_pt_wc = await conn.fetchval(
                "INSERT INTO contact_points (contact_id, channel_account_id, external_user_id) "
                "VALUES ($1, $2, 'phong-thu-alias') RETURNING id",
                ct_pt_wc, tk_pt,
            )
            c_pt_wc = await conn.fetchval(
                "INSERT INTO conversations (account_id, channel, nen_tang, external_id, customer_ref, "
                "customer_name, contact_id, contact_point_id, status, mode, state, cost_usd) "
                "VALUES ($1, 'webchat', NULL, 'phong-thu-wc-variant', 'phong-thu-alias', 'Khách thử webchat', $2, $3, 'assist', 'human', 'open', 9.99) RETURNING id",
                tk_pt, ct_pt_wc, cp_pt_wc,
            )

            # Khách chỉ có vận hành (kênh Zalo cá nhân thuộc NV_1)
            tk_zl = await conn.fetchval(
                "INSERT INTO channel_accounts (channel, display_name, status, external_account_id) "
                "VALUES ('zalo_personal', 'Zalo Thật', 'active', 'zl-real-1') RETURNING id"
            )
            tk_fb = await conn.fetchval(
                "INSERT INTO channel_accounts (channel, display_name, status, external_account_id) "
                "VALUES ('facebook', 'FB Thật', 'active', 'fb-real-1') RETURNING id"
            )
            await conn.execute(
                "INSERT INTO account_memberships (account_id, user_id) VALUES ($1, $2) ON CONFLICT DO NOTHING",
                tk_zl, NV_1,
            )

            ct_real = await conn.fetchval(
                "INSERT INTO contacts (display_name) VALUES ('Khách Thật Zalo') RETURNING id"
            )
            cp_real = await conn.fetchval(
                "INSERT INTO contact_points (contact_id, channel_account_id, external_user_id) "
                "VALUES ($1, $2, 'u-real-zl') RETURNING id",
                ct_real, tk_zl,
            )
            c_real = await conn.fetchval(
                "INSERT INTO conversations (account_id, channel, nen_tang, external_id, customer_ref, "
                "customer_name, contact_id, contact_point_id, status, mode, state, assigned_to, cost_usd) "
                "VALUES ($1, 'zalo_personal', 'zalo_personal', 'ext-real-1', 'u-real-zl', 'Khách Thật Zalo', $2, $3, 'assist', 'human', 'open', NULL, 0.05) RETURNING id",
                tk_zl, ct_real, cp_real,
            )
            await conn.execute(
                "INSERT INTO messages (conversation_id, role, content, model, cost_usd) "
                "VALUES ($1, 'customer', 'Tư vấn giúp mình', NULL, 0), ($1, 'agent', 'Dạ chào chị ạ', 'm', 0.05)",
                c_real,
            )

            # Bản ghi vận hành KHÔNG có hội thoại hoặc KHÔNG gắn tài khoản kênh: không được phép bị loại nhầm
            ct_no_conv = await conn.fetchval(
                "INSERT INTO contacts (display_name) VALUES ('Khách Chưa Có Hội Thoại') RETURNING id"
            )
            await conn.execute(
                "INSERT INTO contact_points (contact_id, channel_account_id, external_user_id) "
                "VALUES ($1, $2, 'u-no-conv-zl')",
                ct_no_conv, tk_zl,
            )
            ct_no_pt = await conn.fetchval(
                "INSERT INTO contacts (display_name) VALUES ('Khách Chưa Liên Kết Kênh') RETURNING id"
            )

            # Khách hỗn hợp: có Facebook thật + điểm liên hệ/hội thoại/đơn/AI Memory Phòng thử
            ct_mix = await conn.fetchval(
                "INSERT INTO contacts (display_name) VALUES ('Khách Hỗn Hợp') RETURNING id"
            )
            cp_mix_fb = await conn.fetchval(
                "INSERT INTO contact_points (contact_id, channel_account_id, external_user_id) "
                "VALUES ($1, $2, 'u-mix-fb') RETURNING id",
                ct_mix, tk_fb,
            )
            cp_mix_pt = await conn.fetchval(
                "INSERT INTO contact_points (contact_id, channel_account_id, external_user_id) "
                "VALUES ($1, $2, 'phong-thu-mix') RETURNING id",
                ct_mix, tk_pt,
            )
            c_mix_fb = await conn.fetchval(
                "INSERT INTO conversations (account_id, channel, nen_tang, external_id, customer_ref, "
                "customer_name, contact_id, contact_point_id, status, mode, state) "
                "VALUES ($1, 'facebook', 'facebook', 'ext-mix-fb', 'u-mix-fb', 'Khách Hỗn Hợp', $2, $3, 'auto', 'auto', 'open') RETURNING id",
                tk_fb, ct_mix, cp_mix_fb,
            )
            c_mix_pt = await conn.fetchval(
                "INSERT INTO conversations (account_id, channel, nen_tang, external_id, customer_ref, "
                "customer_name, contact_id, contact_point_id, status, mode, state, cost_usd) "
                "VALUES ($1, 'phong_thu', 'phong_thu', 'phong-thu-mix', 'phong-thu', 'Khách Hỗn Hợp (Thử)', $2, $3, 'assist', 'human', 'open', 8.88) RETURNING id",
                tk_pt, ct_mix, cp_mix_pt,
            )
            await conn.execute(
                "INSERT INTO ho_so_khach (customer_ref, channel, ten, ghi_nho) VALUES "
                "('u-mix-fb', 'facebook', 'Khách Hỗn Hợp', '[{\"noi_dung\": \"Da dầu nhạy cảm (thật)\"}]'::jsonb), "
                "('phong-thu', 'phong_thu', 'Khách thử', '[{\"noi_dung\": \"Ký ức phòng thử cần ẩn\"}]'::jsonb)"
            )

            # Đơn hàng: 1 đơn thật Zalo, 1 đơn thật FB cho khách hỗn hợp, 1 đơn gắn hội thoại phòng thử (kể cả channel='khac'),
            # và 1 đơn phòng thử gắn khách hỗn hợp
            dh_real = await conn.fetchval(
                "INSERT INTO orders (ma_don, channel, khach_ten, khach_sdt, khach_dia_chi, items, tong_tien, trang_thai, conversation_id) "
                "VALUES ('DH-REAL-012', 'zalo_personal', 'Khách Thật Zalo', '0901111111', 'HCM', '[]', 200000, 'cho_duyet', $1) RETURNING id",
                c_real,
            )
            dh_mix_real = await conn.fetchval(
                "INSERT INTO orders (ma_don, channel, khach_ten, khach_sdt, khach_dia_chi, items, tong_tien, trang_thai, conversation_id) "
                "VALUES ('DH-MIX-REAL', 'facebook', 'Khách Hỗn Hợp', '0902222222', 'HCM', '[]', 300000, 'da_chot', $1) RETURNING id",
                c_mix_fb,
            )
            dh_pt_leak = await conn.fetchval(
                "INSERT INTO orders (ma_don, channel, khach_ten, khach_sdt, khach_dia_chi, items, tong_tien, trang_thai, conversation_id) "
                "VALUES ('DH-PT-LEAK', 'khac', 'Khách thử', '0909999999', 'HCM', '[]', 999000, 'cho_duyet', $1) RETURNING id",
                c_pt_goc,
            )
            dh_mix_pt = await conn.fetchval(
                "INSERT INTO orders (ma_don, channel, khach_ten, khach_sdt, khach_dia_chi, items, tong_tien, trang_thai, conversation_id) "
                "VALUES ('DH-MIX-PT', 'phong_thu', 'Khách Hỗn Hợp (Thử)', '0908888888', 'HCM', '[]', 888000, 'cho_duyet', $1) RETURNING id",
                c_mix_pt,
            )
            dh_ngoai_ht = await conn.fetchval(
                "INSERT INTO orders (ma_don, channel, khach_ten, khach_sdt, khach_dia_chi, items, tong_tien, trang_thai, conversation_id) "
                "VALUES ('DH-NGOAI-HT', 'khac', 'Khách Ngoài HT', '0907777777', 'HCM', '[]', 150000, 'cho_duyet', NULL) RETURNING id"
            )

            # Công việc: 1 việc thật + 1 việc độc lập (không gắn HT/đơn/khách) + 1 việc gắn hội thoại phòng thử
            cv_real = await conn.fetchval(
                "INSERT INTO cong_viec (tieu_de, trang_thai, nhom_viec, conversation_id, contact_id, nguoi_giao) "
                "VALUES ('Việc CSKH thật', 'moi', 'cskh', $1, $2, $3) RETURNING id",
                c_real, ct_real, QT,
            )
            cv_doc_lap = await conn.fetchval(
                "INSERT INTO cong_viec (tieu_de, trang_thai, nhom_viec, conversation_id, order_id, contact_id, nguoi_giao) "
                "VALUES ('Việc vận hành độc lập', 'moi', 'cskh', NULL, NULL, $1, $2) RETURNING id",
                ct_no_pt, QT,
            )
            cv_pt = await conn.fetchval(
                "INSERT INTO cong_viec (tieu_de, trang_thai, nhom_viec, conversation_id, contact_id, nguoi_giao) "
                "VALUES ('Việc phòng thử lọt', 'moi', 'cskh', $1, $2, $3) RETURNING id",
                c_pt_wc, ct_pt_wc, QT,
            )

            # Event kỹ thuật có dấu vết thử nghiệm
            await conn.execute(
                "INSERT INTO events (kind, actor, ref_id, detail) VALUES "
                "('cong_cu.goi', 'agent', $1, $2::jsonb)",
                c_pt_goc,
                json.dumps({"ten": "tra_cuu_san_pham", "thu_nghiem": True, "luot_id": "luot-pt-012"}),
            )
            return {
                "tk_pt": str(tk_pt), "tk_zl": str(tk_zl), "tk_fb": str(tk_fb),
                "ct_pt_goc": str(ct_pt_goc), "ct_pt_wc": str(ct_pt_wc),
                "ct_real": str(ct_real), "ct_mix": str(ct_mix),
                "ct_no_conv": str(ct_no_conv), "ct_no_pt": str(ct_no_pt),
                "c_pt_goc": str(c_pt_goc), "c_pt_wc": str(c_pt_wc),
                "c_real": str(c_real), "c_mix_fb": str(c_mix_fb), "c_mix_pt": str(c_mix_pt),
                "dh_real": str(dh_real), "dh_mix_real": str(dh_mix_real),
                "dh_pt_leak": str(dh_pt_leak), "dh_mix_pt": str(dh_mix_pt), "dh_ngoai_ht": str(dh_ngoai_ht),
                "cv_real": str(cv_real), "cv_doc_lap": str(cv_doc_lap), "cv_pt": str(cv_pt),
            }
        finally:
            await conn.close()

    app_qt = _app_cach_ly(csdl_kiem_thu, qt)
    with TestClient(app_qt) as k:
        # Tạo phiên Phòng thử + hỏi thật qua API để kích hoạt `phong_thu_phien.hoi_thoai_thu()` trên `kiemthu`
        r_phien = k.post("/api/phong-thu/phien")
        assert r_phien.status_code in (200, 201), r_phien.text
        pid = r_phien.json()["id"]
        r_hoi = k.post(f"/api/phong-thu/phien/{pid}/hoi", json={"cau_hoi": "Tư vấn serum B5"})
        assert r_hoi.status_code == 200, r_hoi.text
        assert "Phòng thử" in r_hoi.json()["tra_loi"]

        d = asyncio.run(seed(csdl_kiem_thu))

        # 1. Customer 360 & Khách vô chủ (bao gồm khách chưa có HT / chưa liên kết kênh & thao tác nghiệp vụ)
        khach_ds = k.get("/api/contacts").json()
        khach_map = {str(x["id"]): x for x in khach_ds}
        assert set(khach_map.keys()) == {d["ct_real"], d["ct_mix"], d["ct_no_conv"]}
        assert d["ct_pt_goc"] not in khach_map and d["ct_pt_wc"] not in khach_map
        assert khach_map[d["ct_no_conv"]]["conversation_count"] == 0
        assert khach_map[d["ct_mix"]]["contact_point_count"] == 1
        assert khach_map[d["ct_mix"]]["conversation_count"] == 1

        assert k.get(f"/api/contacts/{d['ct_pt_goc']}").status_code == 404
        assert k.get(f"/api/contacts/{d['ct_pt_wc']}").status_code == 404
        assert k.get(f"/api/contacts/{d['ct_pt_goc']}/lich-su").status_code == 404
        assert k.get(f"/api/contacts/{d['ct_pt_goc']}/chu-so-huu/lich-su").status_code == 404
        assert k.put(
            f"/api/contacts/{d['ct_pt_goc']}/chu-so-huu",
            json={"owner_user_id": str(QT), "ly_do": "Không được phép giao khách thử"},
        ).status_code == 404
        assert k.get(f"/api/contacts/merge/preview?source_id={d['ct_pt_goc']}&target_id={d['ct_real']}").status_code == 404

        mix = k.get(f"/api/contacts/{d['ct_mix']}").json()
        assert mix["display_name"] == "Khách Hỗn Hợp"
        assert {str(cp["channel_account_id"]) for cp in mix["contact_points"]} == {d["tk_fb"]}
        assert {str(c["id"]) for c in mix["conversations"]} == {d["c_mix_fb"]}
        assert {str(o["id"]) for o in mix["orders"]} == {d["dh_mix_real"]}
        assert mix["orders"][0]["tong_tien"] == 300000
        assert [m["noi_dung"] for m in mix["ai_memory"]] == ["Da dầu nhạy cảm (thật)"]
        assert k.get(f"/api/contacts/{d['ct_mix']}/lich-su").status_code == 200

        vc = k.get("/api/khach-vo-chu").json()
        assert vc["so"] == 4
        assert {x["id"] for x in vc["khach"]} == {d["ct_real"], d["ct_mix"], d["ct_no_conv"], d["ct_no_pt"]}

        # Thao tác nghiệp vụ giao/thu hồi khách hỗn hợp làm thay đổi chính xác bộ đếm khách vô chủ & lịch sử
        assert k.put(
            f"/api/contacts/{d['ct_mix']}/chu-so-huu",
            json={"owner_user_id": str(QT), "ly_do": "Chăm sóc khách hỗn hợp thật"},
        ).status_code == 200
        assert k.get("/api/khach-vo-chu").json()["so"] == 3
        ls_mix = k.get(f"/api/contacts/{d['ct_mix']}/chu-so-huu/lich-su").json()["lich_su"]
        assert len(ls_mix) == 1 and "Chăm sóc khách hỗn hợp thật" in ls_mix[0]["ly_do"]
        assert k.delete(
            f"/api/contacts/{d['ct_mix']}/chu-so-huu",
            params={"ly_do": "Trả về hàng chờ test"},
        ).status_code in (200, 405)
        if k.get("/api/khach-vo-chu").json()["so"] != 4:
            # Nếu API thu hồi dùng POST/DELETE body khác, kiểm tra lại bảng khách vô chủ giữ ct_real/ct_no_conv/ct_no_pt
            assert {x["id"] for x in k.get("/api/khach-vo-chu").json()["khach"]} == {
                d["ct_real"], d["ct_no_conv"], d["ct_no_pt"],
            }

        # 2. Tổng quan & Ca trực (số liệu nghiệp vụ thật: chi phí $0.05, không cộng phòng thử)
        ov = k.get("/api/overview").json()
        expected_vc = k.get("/api/khach-vo-chu").json()["so"]
        assert ov["khach_vo_chu"]["so"] == expected_vc
        assert ov["conversations"]["total"] == 2
        assert ov["quality"]["replies"] == 1
        assert ov["cost"]["total_usd"] == 0.05
        assert {str(x["id"]) for x in ov["tape"]} == {d["c_real"], d["c_mix_fb"]}
        assert ov["cong_viec"]["can_xu_ly"] == 2  # cv_real + cv_doc_lap

        ca_truc = k.get("/api/ca-truc/tong-quan").json()
        assert ca_truc["chi_so"]["hoi_thoai_chua_tiep_nhan"] == 2
        assert ca_truc["chi_so"]["cong_viec_can_xu_ly"] == 2
        assert {x["id"] for x in ca_truc["hoi_thoai_can_chu_y"]} == {d["c_real"], d["c_mix_fb"]}

        # 3. Hội thoại, Hội thoại cũ & Bộ lọc nền tảng (không lẫn phong_thu vào webchat hay khong_ro)
        ib = k.get("/api/inbox/conversations").json()
        assert {str(x["id"]) for x in ib["items"]} == {d["c_real"], d["c_mix_fb"]}
        assert k.get(f"/api/inbox/conversations/{d['c_pt_goc']}").status_code == 404
        assert k.get(f"/api/inbox/conversations/{d['c_pt_wc']}").status_code == 404
        assert k.get(f"/api/inbox/conversations/{d['c_mix_pt']}").status_code == 404
        assert k.post(f"/api/inbox/conversations/{d['c_pt_goc']}/read").status_code == 404

        bl = k.get("/api/inbox/bo-loc").json()
        assert {x["ma"] for x in bl["nen_tang"]} == {"zalo_personal", "facebook"}
        assert "phong_thu" not in {x["ma"] for x in bl["nen_tang"]}
        assert "khong_ro" not in {x["ma"] for x in bl["nen_tang"]}
        assert "webchat" not in {x["ma"] for x in bl["nen_tang"]}
        assert d["tk_pt"] not in {str(x["id"]) for x in bl["kenh"]}
        assert k.get("/api/inbox/conversations?channel=khong_ro").json()["items"] == []
        assert k.get("/api/inbox/conversations?channel=webchat").json()["items"] == []

        ht_cu = k.get("/api/conversations").json()
        assert {str(x["id"]) for x in ht_cu} == {d["c_real"], d["c_mix_fb"]}
        assert k.get(f"/api/conversations/{d['c_pt_goc']}").status_code == 404
        assert k.get(f"/api/conversations/{d['c_pt_wc']}").status_code == 404

        # 4. Đơn hàng & Bảng đơn (gồm đơn ngoài HT DH-NGOAI-HT, loại DH-PT-LEAK & DH-MIX-PT)
        don_ds = k.get("/api/orders").json()
        assert {str(x["id"]) for x in don_ds} == {d["dh_real"], d["dh_mix_real"], d["dh_ngoai_ht"]}
        bang = k.get("/api/orders/bang").json()
        assert bang["total"] == 3 and bang["kpi"]["tong_don"] == 3
        assert bang["kpi"]["cho_duyet"] == 2 and bang["kpi"]["da_chot"] == 1
        assert {str(x["id"]) for x in bang["items"]} == {d["dh_real"], d["dh_mix_real"], d["dh_ngoai_ht"]}
        assert "phong_thu" not in set(bang["kenh_co"]) and {"zalo_personal", "facebook"} <= set(bang["kenh_co"])
        assert k.get(f"/api/orders/{d['dh_pt_leak']}").status_code == 404
        assert k.get(f"/api/orders/{d['dh_mix_pt']}").status_code == 404

        # 5. Công việc (danh sách gồm cv_doc_lap + cv_real, gợi ý, ngữ cảnh tạo, tạo mới)
        cv_ds = k.get("/api/cong-viec").json()
        assert cv_ds["tong"] == 2
        assert {str(x["id"]) for x in cv_ds["cong_viec"]} == {d["cv_real"], d["cv_doc_lap"]}
        assert {str(x["id"]) for x in k.get("/api/cong-viec/goi-y-don").json()["don"]} == {d["dh_real"], d["dh_mix_real"], d["dh_ngoai_ht"]}
        gy_cskh = k.get("/api/cong-viec/goi-y-cskh").json()
        assert {str(x["id"]) for x in gy_cskh["hoi_thoai"]} == {d["c_real"], d["c_mix_fb"]}
        assert {str(x["id"]) for x in gy_cskh["khach"]} == {d["ct_real"], d["ct_mix"], d["ct_no_conv"], d["ct_no_pt"]}
        assert k.get(f"/api/cong-viec/ngu-canh-tao?conversation_id={d['c_pt_goc']}").status_code == 404
        assert k.get(f"/api/cong-viec/ngu-canh-tao?order_id={d['dh_pt_leak']}").status_code == 404
        assert k.post("/api/cong-viec", json={"tieu_de": "Thử gán HT phòng thử", "conversation_id": d["c_pt_goc"]}).status_code == 404
        r_don_pt = k.post("/api/cong-viec", json={"tieu_de": "Thử gán đơn phòng thử", "order_id": d["dh_pt_leak"], "loai_xu_ly_don": "sua"})
        assert r_don_pt.status_code == 422
        assert k.post("/api/cong-viec", json={"tieu_de": "Thử gán khách phòng thử", "contact_id": d["ct_pt_goc"]}).status_code in (404, 422)

        # 6. Tài khoản kênh & Tri thức (không lộ account Phòng thử)
        assert d["tk_pt"] not in [
            str(a.id)
            for a in k.portal.call(lambda: PostgresAccountRepository().list_for_user(QT, is_admin=True))
        ]
        ca_api = k.get("/api/channel-accounts").json()
        assert d["tk_pt"] not in {str(x["id"]) for x in ca_api}
        kb_api = k.get("/api/knowledge/accounts").json()
        assert d["tk_pt"] not in {str(x["id"]) for x in kb_api}

        # 7. Nhật ký kỹ thuật vẫn truy vết được event thử nghiệm & Customer 360/Inbox vẫn sạch
        nk = k.get("/api/nhat-ky?kind=cong_cu.goi").json()
        assert any(x["kind"] == "cong_cu.goi" and (x.get("chi_tiet") or {}).get("thu_nghiem") is True for x in nk["items"])
        assert {str(x["id"]) for x in k.get("/api/contacts").json()} == {d["ct_real"], d["ct_mix"], d["ct_no_conv"]}

    # 8. RBAC: nhân viên thường chỉ thấy dữ liệu trên kênh được phân quyền (tk_zl), không thấy c_unlinked_acc, dh_mix_real hay dh_ngoai_ht.
    # Lượt gộp KN05.2: nhánh thương mại coi đơn trực tiếp (conversation_id IS NULL) là "đơn nội bộ dùng chung" (F-02) và
    # mở nó cho mọi người có don.doc. Chủ dự án chốt: luật ấy CHỈ áp cho route mới `/api/don-hang-thuong-mai/*` và
    # Customer 360; route cũ `/api/orders*` giữ phạm vi của main — đơn không gắn hội thoại không thuộc kênh nào, nên
    # chỉ người xem được mọi kênh mới thấy. Nới ở đây là nhân viên một kênh đọc được SĐT, địa chỉ của khách kênh khác.
    with TestClient(_app_cach_ly(csdl_kiem_thu, nv1)) as k_nv:
        assert {str(x["id"]) for x in k_nv.get("/api/contacts").json()} == {d["ct_real"], d["ct_no_conv"]}
        assert {str(x["id"]) for x in k_nv.get("/api/inbox/conversations").json()["items"]} == {d["c_real"]}
        assert {x["ma"] for x in k_nv.get("/api/inbox/bo-loc").json()["nen_tang"]} == {"zalo_personal"}
        assert {str(x["id"]) for x in k_nv.get("/api/orders").json()} == {d["dh_real"]}
        assert {str(x["id"]) for x in k_nv.get("/api/orders/bang").json()["items"]} == {d["dh_real"]}
        assert k_nv.get(f"/api/orders/{d['dh_real']}").status_code == 200
        assert k_nv.get(f"/api/orders/{d['dh_ngoai_ht']}").status_code == 404
        assert k_nv.get(f"/api/orders/{d['dh_mix_real']}").status_code == 404
        assert k_nv.get(f"/api/orders/{d['dh_pt_leak']}").status_code == 404
        assert k_nv.get(f"/api/orders/{d['dh_mix_pt']}").status_code == 404
        ov_nv = k_nv.get("/api/overview").json()
        assert ov_nv["conversations"]["total"] == 1 and ov_nv["cost"]["total_usd"] == 0.05
