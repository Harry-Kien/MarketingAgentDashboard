"""
Bộ kiểm thử tích hợp toàn diện cho WP-CM-04 Phase 2:
Customer Identity, Cross-channel AI Memory & Data Privacy.

Môi trường chạy cô lập 100% khỏi production:
- PostgreSQL kiểm thử: CSDL tạm `kt_*` trên `127.0.0.1:5433` (`0` chạm `marketing_agent`).
- ERPNext sandbox thật: `http://127.0.0.1:8081` (`poc.kiemthu.local`), bảo vệ bởi chốt 5 lớp
  `assert_poc_isolation` (`0` chạm `:8080`, `0` gọi API model trả phí).
"""
from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
import json
import os
from pathlib import Path
import sys
import time
from typing import Any
from uuid import UUID, uuid4

import asyncpg
from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

ROOT = Path(__file__).resolve().parents[3]
POC_DIR = ROOT / "docs" / "requirements-audit" / "erpnext-poc"
# Chỉ thêm hai thư mục PoC (để nhập `poc_client`). KHÔNG chèn `tests/` vào
# `sys.path` như bản ở gốc `tests/`: làm vậy `conftest` được nạp lần hai dưới
# một tên module khác — chạy lại `_bo_env_cua_may()` và tách đôi bộ đếm test
# bị bỏ qua, khối cảnh báo cuối lượt đếm thiếu.
for _p in (POC_DIR, POC_DIR / "tests_poc"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

os.environ.setdefault("GCP_PROJECT_ID", "test")

from poc_client import container_python  # noqa: E402

from agent import cau_hinh_dong, db  # noqa: E402
from agent.ai_agent import agent as core_agent, llm, tools  # noqa: E402
from agent.api.administration.pdpd_api import router as pdpd_router  # noqa: E402
from agent.api.administration.retention import router as retention_router  # noqa: E402
from agent.api.commerce.don_hang_thuong_mai import router as don_hang_thuong_mai_router  # noqa: E402
from agent.api.commerce.don_kho import router as don_kho_router  # noqa: E402
from agent.api.customers.contacts import router as contacts_router, router_vo_chu  # noqa: E402
from agent.api.operations.nhan import router as nhan_router  # noqa: E402
from agent.api.routes import nguoi_da_dang_nhap  # noqa: E402
from agent.commerce.service import (  # noqa: E402
    LoiNghiepVuThuongMai,
    duyet_va_xac_nhan_don,
    huy_don_truoc_ban_giao,
    so_giao_dich_pg_dang_mo_trong_task,
    tao_bao_gia_song,
)
from agent.config import settings  # noqa: E402
from agent.customers import ho_so_khach, khach_hang_360, lien_ket_erp_khach  # noqa: E402
from agent.customers.identity import (  # noqa: E402
    ContactConflict,
    IdentityService,
    PostgresIdentityRepository,
    dong_bo_voucher_gop_khach_ngoai_tx,
)
from agent.erp import nha_may  # noqa: E402
from agent.migrations.runner import VERSIONS_DIR, apply_migrations, discover_migrations  # noqa: E402
from agent.security import du_lieu_ca_nhan  # noqa: E402
from agent.tri_thuc import rag  # noqa: E402
from tests.conftest import bo_qua_neu_khong_co_erpnext_kiemthu, nguoi_thu, toan_quyen  # noqa: E402
from tests.integration.commerce.test_commerce_durable_command_va_quote import (  # noqa: E402
    _FaultInjectionHttpProxy,
    _chay,
    _dung_boi_canh_hoi_thoai,
    _phien_kiem_thu,
    _soi_erp_don,
    _tao_va_xac_nhan_quote,
    _tao_voucher_kiemthu,
    moi_truong_module as _moi_truong_module_goc,  # noqa: F401 -- pytest đăng ký fixture theo tên này
)
from tests.integration.customers.test_wp_cm_04_phase1_customer_360 import (  # noqa: E402
    _POOL_LOOPS,
    _chay_sql,
    _dung_boi_canh_co_ban,
    _pool_da_migrate,
)


@pytest.fixture
def moi_truong_module(request: pytest.FixtureRequest) -> dict[str, Any]:
    """
    Môi trường ERPNext kiểm thử thật (container `erpnext-kiemthu-backend`).

    Bọc fixture phạm vi module của `test_commerce_durable_command_va_quote` bằng
    một fixture phạm vi HÀM để mỗi test cần ERPNext tự bỏ qua và tự đếm: fixture
    module chỉ chạy một lần, pytest nhớ lại lần `skip` ấy cho các test sau, nên
    ba test bị bỏ mà khối cảnh báo cuối lượt chỉ báo một.
    """
    bo_qua_neu_khong_co_erpnext_kiemthu()
    return request.getfixturevalue("_moi_truong_module_goc")


def _tao_ung_dung_phase2(db_url: str) -> tuple[FastAPI, dict[str, Any]]:
    state: dict[str, Any] = {
        "user": nguoi_thu(
            "khach.doc",
            "khach.sua",
            "khach.xoa",
            "khach.xem_tat_ca",
            "don.doc",
            id=uuid4(),
            ten="admin_init",
        )
    }

    @asynccontextmanager
    async def _lifespan(_app: FastAPI):
        async with _pool_da_migrate(db_url) as pool:
            state["pool"] = pool
            yield

    app = FastAPI(lifespan=_lifespan)
    app.include_router(contacts_router)
    app.include_router(router_vo_chu)
    app.include_router(nhan_router)
    app.include_router(don_kho_router)
    app.include_router(don_hang_thuong_mai_router)
    app.include_router(pdpd_router)
    app.include_router(retention_router)
    app.dependency_overrides[nguoi_da_dang_nhap] = lambda: state["user"]
    return app, state


def _soi_erp_customers(customer_ids: list[str]) -> dict[str, dict[str, Any]]:
    """Đọc trực tiếp `tabCustomer` trên sandbox `poc.kiemthu.local` để kiểm chứng `1:N` và ẩn danh."""
    raw = container_python(
        r"""
import json, os, sys, frappe
cids = json.loads(sys.stdin.read())["customer_ids"]
os.chdir("/home/frappe/frappe-bench/sites")
frappe.init(site="poc.kiemthu.local"); frappe.connect()
try:
    out = {}
    for cid in cids:
        row = frappe.db.sql(
            "SELECT name, customer_name, mobile_no, email_id, custom_cskh_contact_id, disabled "
            "FROM `tabCustomer` WHERE name = %s",
            (cid,), as_dict=True,
        )
        usages = frappe.db.sql(
            "SELECT name, policy_code, sales_order, cskh_contact_id, status "
            "FROM `tabCSKH Coupon Usage` WHERE cskh_contact_id IS NOT NULL",
            as_dict=True,
        )
        out[cid] = {"customer": row[0] if row else None, "usages_count": len(usages)}
    print(json.dumps(out, default=str))
finally:
    frappe.destroy()
""",
        stdin_obj={"customer_ids": customer_ids},
    )
    return dict(raw)


# ==============================================================================
# 1. Định danh bảo thủ theo kênh, cấm AI tự gộp & cảnh báo trùng SĐT theo scope
# ==============================================================================


def test_01_dinh_danh_bao_thu_khong_tu_gop_va_canh_bao_trung_theo_pham_vi(csdl_kiem_thu: str) -> None:
    # Ràng buộc cốt lõi: AI không bao giờ có công cụ tự động gộp khách hàng.
    ten_tools_ai = {str(t.get("name") or "").lower() for t in tools.TOOLS}
    assert not any("merge" in t or "gop_khach" in t or "unmerge" in t for t in ten_tools_ai)

    app, state = _tao_ung_dung_phase2(csdl_kiem_thu)
    with TestClient(app) as client:
        ctx = _chay_sql(state["pool"], _dung_boi_canh_co_ban)

        async def _tao_hai_kenh_cung_ten_sdt_email(pool: asyncpg.Pool) -> tuple[UUID, UUID, UUID]:
            id_svc = IdentityService(PostgresIdentityRepository(lambda: pool))
            r_zalo = await id_svc.resolve_contact_point(
                account_id=ctx["tk_a"],
                external_user_id="zalo-lan-01",
                display_name="Nguyễn Ngọc Lan",
            )
            r_fb = await id_svc.resolve_contact_point(
                account_id=ctx["tk_a_fb"],
                external_user_id="fb-lan-01",
                display_name="Nguyễn Ngọc Lan",
            )
            r_ig_private = await id_svc.resolve_contact_point(
                account_id=ctx["tk_b"],
                external_user_id="ig-lan-01",
                display_name="Nguyễn Ngọc Lan IG",
            )
            async with pool.acquire() as conn:
                # Dù trùng cả tên, SĐT và email chưa xác minh, hệ thống KHÔNG tự động gộp!
                await conn.execute(
                    "UPDATE contacts SET phone = '0909555666', phone_normalized = '0909555666', "
                    "email = 'lan@example.com' WHERE id = ANY($1::uuid[])",
                    [r_zalo.contact_id, r_ig_private.contact_id],
                )
            return r_zalo.contact_id, r_fb.contact_id, r_ig_private.contact_id

        c_zalo, c_fb, c_ig = _chay_sql(state["pool"], _tao_hai_kenh_cung_ten_sdt_email)
        assert c_zalo != c_fb and c_fb != c_ig

        # Manager kênh A (có PII trên Zalo + FB, nhưng KHÔNG thuộc kênh IG `tk_b`) cập nhật SĐT trùng cho `c_fb`:
        # - Hồ sơ vẫn độc lập (không tự gộp).
        # - `duplicate_phone_warning` CHỈ nêu `c_zalo` (trong phạm vi kênh A), TUYỆT ĐỐI KHÔNG lộ `c_ig` ngoài kênh!
        state["user"] = nguoi_thu(
            "khach.doc",
            "khach.sua",
            id=ctx["manager_a"],
            ten="manager_a",
        )
        res_patch = client.patch(
            f"/api/contacts/{c_fb}",
            json={"display_name": "Nguyễn Ngọc Lan", "phone": "0909555666", "expected_version": 1},
        )
        assert res_patch.status_code == 200, res_patch.text
        body = res_patch.json()
        assert body["status"] == "active"
        assert len(body["warnings"]) == 1
        assert body["warnings"][0]["code"] == "DUPLICATE_PHONE_IN_SCOPE"
        dup_ids = [d["contact_id"] for d in body["warnings"][0]["matching_contacts"]]
        assert dup_ids == [str(c_zalo)]
        assert str(c_ig) not in json.dumps(body, ensure_ascii=False)

        # Agent thường (`agent_a1`, role='agent' không có quyền PII) cập nhật tên -> `0` lộ cảnh báo trùng SĐT
        state["user"] = nguoi_thu(
            "khach.doc",
            "khach.sua",
            id=ctx["agent_a1"],
            ten="agent_a1",
        )
        res_agent = client.patch(
            f"/api/contacts/{c_fb}",
            json={"display_name": "Nguyễn Ngọc Lan (FB)", "expected_version": int(body["version"])},
        )
        assert res_agent.status_code == 200
        assert res_agent.json()["warnings"] == []


# ==============================================================================
# 2. KỊCH BẢN TRUNG TÂM 5 BƯỚC: Zalo -> Facebook -> Merge -> AI nhớ -> Unmerge
# ==============================================================================


def test_02_kich_ban_trung_tam_5_buoc_ai_memory_da_kenh_merge_unmerge_va_khong_lo_ghi_chu(
    csdl_kiem_thu: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Kiểm chứng đầu-cuối qua `core_agent.respond` thật (với mock `llm.complete` & `rag.retrieve`, `0` tốn phí LLM):
    (1) Zalo: khách nêu loại da, thai kỳ, nhu cầu sản phẩm + nhân viên ghi `contact_notes` nội bộ.
    (2) Facebook (trước gộp): AI hoàn toàn không thấy trí nhớ Zalo.
    (3) Nhân viên xác minh & gộp `contact_zalo -> contact_fb` (kèm kiểm tra Merge Preview & RBAC).
    (4) Facebook (sau gộp): AI lập tức dùng trí nhớ Zalo để không hỏi lại, đồng thời `0` nạp `contact_notes`.
    (5) Hoàn tác gộp (`Unmerge`): AI trên Facebook lập tức ngừng dùng trí nhớ của khách Zalo; Zalo giữ nguyên.
    """
    captured_volatile_prompts: list[str] = []

    async def _fake_retrieve(*_args: Any, **_kwargs: Any) -> list[Any]:
        return []

    async def _fake_dong_bo(*_args: Any, **_kwargs: Any) -> None:
        return None

    async def _fake_complete(*, system: Any, **_kwargs: Any) -> llm.LLMResult:
        if isinstance(system, dict) and "volatile" in system:
            volatile = str(system.get("volatile") or "")
        elif isinstance(system, (list, tuple)) and len(system) >= 2:
            volatile = system[1].get("text", "") if isinstance(system[1], dict) else str(system[1])
        else:
            volatile = str(system)
        captured_volatile_prompts.append(volatile)
        return llm.LLMResult(
            text="Dạ BLANICA xin tư vấn dòng kem chống nắng vật lý dịu nhẹ phù hợp cho mình ạ.",
            model="gemini-2.5-flash",
        )

    monkeypatch.setattr(rag, "retrieve", _fake_retrieve)
    monkeypatch.setattr(cau_hinh_dong, "dong_bo", _fake_dong_bo)
    monkeypatch.setattr(llm, "complete", _fake_complete)
    monkeypatch.setattr(settings, "che_du_lieu_gui_model", False)

    app, state = _tao_ung_dung_phase2(csdl_kiem_thu)
    with TestClient(app) as client:
        ctx = _chay_sql(state["pool"], _dung_boi_canh_co_ban)

        async def _setup_zalo_va_fb(pool: asyncpg.Pool) -> dict[str, UUID]:
            id_svc = IdentityService(PostgresIdentityRepository(lambda: pool))
            rz = await id_svc.resolve_contact_point(
                account_id=ctx["tk_a"],
                external_user_id="zalo-user-5buoc",
                display_name="Chị Thu Hà (Zalo)",
            )
            rf = await id_svc.resolve_contact_point(
                account_id=ctx["tk_a_fb"],
                external_user_id="fb-user-5buoc",
                display_name="Thu Ha Nguyen (FB)",
            )
            async with pool.acquire() as conn:
                conv_zalo = await conn.fetchval(
                    "INSERT INTO conversations (account_id, channel, nen_tang, external_id, customer_ref, "
                    "customer_name, contact_id, contact_point_id, msg_count) "
                    "VALUES ($1, 'zalo_oa', 'zalo_oa', 'zalo-user-5buoc', 'zalo-user-5buoc', "
                    "'Chị Thu Hà (Zalo)', $2, $3, 1) RETURNING id",
                    ctx["tk_a"],
                    rz.contact_id,
                    rz.contact_point_id,
                )
                conv_fb = await conn.fetchval(
                    "INSERT INTO conversations (account_id, channel, nen_tang, external_id, customer_ref, "
                    "customer_name, contact_id, contact_point_id, msg_count) "
                    "VALUES ($1, 'facebook', 'facebook', 'fb-user-5buoc', 'fb-user-5buoc', "
                    "'Thu Ha Nguyen (FB)', $2, $3, 1) RETURNING id",
                    ctx["tk_a_fb"],
                    rf.contact_id,
                    rf.contact_point_id,
                )
                # Ghi chú nội bộ nhạy cảm của nhân viên — TUYỆT ĐỐI KHÔNG BAO GIỜ ĐƯỢC ĐƯA VÀO AI CONTEXT!
                await khach_hang_360.them_ghi_chu_khach(
                    conn,
                    contact_id=rz.contact_id,
                    body="NOI_BO_MAT_9988: Khách từng phàn nàn giao trễ đơn cũ, cần ưu tiên chăm sóc.",
                    visibility="team",
                    actor_id=ctx["manager_a"],
                    actor_username="manager_a",
                    la_quan_ly_ghi_chu=True,
                    can_view_pii=True,
                )
            return {
                "c_zalo": rz.contact_id,
                "c_fb": rf.contact_id,
                "conv_zalo": conv_zalo,
                "conv_fb": conv_fb,
            }

        ids = _chay_sql(state["pool"], _setup_zalo_va_fb)

        # --- BƯỚC 1: Khách nhắn trên Zalo về loại da, thai kỳ & sở thích sản phẩm ---
        async def _buoc_1_zalo(_pool: asyncpg.Pool) -> None:
            await core_agent.respond(
                conversation_id=ids["conv_zalo"],
                history=[],
                question="Da em là da dầu, em đang có bầu và bị dị ứng hương liệu nên muốn tìm kem chống nắng dịu nhẹ ạ",
                customer_ref="zalo-user-5buoc",
                channel="zalo_oa",
            )
            await ho_so_khach.tu_tool(
                "zalo-user-5buoc",
                "zalo_oa",
                "goi_y_san_pham",
                {"loai_da": "da dầu", "nhu_cau": "kem chống nắng vật lý dịu nhẹ"},
                conversation_id=ids["conv_zalo"],
            )

        _chay_sql(state["pool"], _buoc_1_zalo)
        assert "Loại da: da dầu" in captured_volatile_prompts[-1]
        assert "Khách nói đang mang thai" in captured_volatile_prompts[-1]
        assert "Khách từng nói bị dị ứng" in captured_volatile_prompts[-1]
        assert "NOI_BO_MAT_9988" not in captured_volatile_prompts[-1]

        # --- BƯỚC 2: Khách nhắn sang Facebook TRƯỚC KHI GỘP -> AI hoàn toàn cô lập, không thấy trí nhớ Zalo ---
        async def _chat_fb(_pool: asyncpg.Pool) -> None:
            await core_agent.respond(
                conversation_id=ids["conv_fb"],
                history=[],
                question="Shop ơi tư vấn sản phẩm phù hợp cho mình với nhé",
                customer_ref="fb-user-5buoc",
                channel="facebook",
            )

        _chay_sql(state["pool"], _chat_fb)
        prompt_fb_truoc_gop = captured_volatile_prompts[-1]
        assert "da dầu" not in prompt_fb_truoc_gop
        assert "đang mang thai" not in prompt_fb_truoc_gop
        assert "kem chống nắng vật lý dịu nhẹ" not in prompt_fb_truoc_gop
        assert "NOI_BO_MAT_9988" not in prompt_fb_truoc_gop

        # --- BƯỚC 3: Nhân viên kiểm tra Merge Preview, kiểm soát RBAC và thực hiện gộp `c_zalo -> c_fb` ---
        # Auditor không có `khach.gop` -> 403
        state["user"] = nguoi_thu("khach.doc", "khach.xem_tat_ca", id=ctx["auditor"], ten="auditor")
        assert (
            client.get(
                "/api/contacts/merge/preview",
                params={"source_id": str(ids["c_zalo"]), "target_id": str(ids["c_fb"])},
            ).status_code
            == 403
        )
        # Agent kênh B (IG) có `khach.gop` nhưng không thuộc kênh Zalo/FB -> 404 fail-closed
        state["user"] = nguoi_thu("khach.doc", "khach.sua", "khach.gop", id=ctx["agent_b1"], ten="agent_b1")
        assert (
            client.post(
                "/api/contacts/merge",
                json={
                    "source_id": str(ids["c_zalo"]),
                    "target_id": str(ids["c_fb"]),
                    "reason": "Thử gộp trái kênh",
                    "expected_source_version": 1,
                    "expected_target_version": 1,
                },
            ).status_code
            == 404
        )

        # Manager kênh A xem preview & xác nhận gộp
        state["user"] = nguoi_thu("khach.doc", "khach.sua", "khach.gop", id=ctx["manager_a"], ten="manager_a")
        res_prev = client.get(
            "/api/contacts/merge/preview",
            params={"source_id": str(ids["c_zalo"]), "target_id": str(ids["c_fb"])},
        )
        assert res_prev.status_code == 200, res_prev.text
        prev = res_prev.json()
        assert int(prev["source"]["note_count"]) == 1
        assert int(prev["source"]["ai_memory_count"]) >= 3

        res_merge = client.post(
            "/api/contacts/merge",
            json={
                "source_id": str(ids["c_zalo"]),
                "target_id": str(ids["c_fb"]),
                "reason": "Đã xác minh chính chủ chị Thu Hà qua Zalo và Facebook",
                "expected_source_version": int(prev["source"]["version"]),
                "expected_target_version": int(prev["target"]["version"]),
            },
        )
        assert res_merge.status_code == 200, res_merge.text
        merge_id = res_merge.json()["merge_id"]

        # --- BƯỚC 4: Khách nhắn tiếp trên Facebook SAU KHI GỘP -> AI nhớ ngay ngữ cảnh Zalo, 0 hỏi lại, 0 lộ note! ---
        _chay_sql(state["pool"], _chat_fb)
        prompt_fb_sau_gop = captured_volatile_prompts[-1]
        assert "# Điều đã biết về khách này" in prompt_fb_sau_gop
        assert "KHỎI HỎI LẠI" in prompt_fb_sau_gop
        assert "Loại da: da dầu" in prompt_fb_sau_gop
        assert "Khách nói đang mang thai" in prompt_fb_sau_gop
        assert "Khách từng nói bị dị ứng" in prompt_fb_sau_gop
        assert "Quan tâm: kem chống nắng vật lý dịu nhẹ" in prompt_fb_sau_gop
        assert "NOI_BO_MAT_9988" not in prompt_fb_sau_gop

        # API Customer 360 `/ai-memory` trên hồ sơ đích `c_fb` hiển thị đầy đủ các mẩu ghi nhớ hợp nhất
        res_mem_fb = client.get(f"/api/contacts/{ids['c_fb']}/ai-memory")
        assert res_mem_fb.status_code == 200
        ds_nd_fb = [m["noi_dung"] for m in res_mem_fb.json()["items"]]
        assert any("da dầu" in s for s in ds_nd_fb)
        assert any("kem chống nắng vật lý dịu nhẹ" in s for s in ds_nd_fb)

        # --- BƯỚC 5: Phát hiện gộp nhầm -> Hoàn tác gộp (`Unmerge`) -> AI trên Facebook NGỪNG dùng ngay trí nhớ Zalo ---
        res_undo = client.post(
            f"/api/contacts/merges/{merge_id}/undo",
            json={"reason": "Phát hiện hai chị trùng tên, hoàn tác gộp"},
        )
        assert res_undo.status_code == 200, res_undo.text
        assert res_undo.json()["status"] == "reverted"

        _chay_sql(state["pool"], _chat_fb)
        prompt_fb_sau_unmerge = captured_volatile_prompts[-1]
        assert "da dầu" not in prompt_fb_sau_unmerge
        assert "đang mang thai" not in prompt_fb_sau_unmerge
        assert "bị dị ứng" not in prompt_fb_sau_unmerge
        assert "kem chống nắng vật lý dịu nhẹ" not in prompt_fb_sau_unmerge

        # Trong khi đó hồ sơ gốc Zalo vẫn giữ nguyên toàn bộ trí nhớ của khách Zalo!
        res_mem_zalo = client.get(f"/api/contacts/{ids['c_zalo']}/ai-memory")
        assert res_mem_zalo.status_code == 200
        ds_nd_zalo = [m["noi_dung"] for m in res_mem_zalo.json()["items"]]
        assert any("da dầu" in s for s in ds_nd_zalo)
        assert any("đang mang thai" in s for s in ds_nd_zalo)
        assert client.get(f"/api/contacts/{ids['c_fb']}/ai-memory").json()["items"] == []


# ==============================================================================
# 3. Nhân viên quản trị AI Memory: RBAC, PII, Xác nhận thắng tự động & Tombstone
# ==============================================================================


def test_03_nhan_vien_quan_tri_ai_memory_xac_nhan_thang_tu_dong_va_tombstone_chong_hoi_sinh(
    csdl_kiem_thu: str,
) -> None:
    app, state = _tao_ung_dung_phase2(csdl_kiem_thu)
    with TestClient(app) as client:
        ctx = _chay_sql(state["pool"], _dung_boi_canh_co_ban)

        async def _seed_ai_memory(pool: asyncpg.Pool) -> tuple[UUID, UUID]:
            id_svc = IdentityService(PostgresIdentityRepository(lambda: pool))
            r = await id_svc.resolve_contact_point(
                account_id=ctx["tk_a"],
                external_user_id="zalo-mem-staff",
                display_name="Khách Quản Trị Memory",
            )
            async with pool.acquire() as conn:
                await conn.execute(
                    "UPDATE contacts SET owner_user_id = $2 WHERE id = $1",
                    r.contact_id,
                    ctx["agent_a1"],
                )
                conv_id = await conn.fetchval(
                    "INSERT INTO conversations (account_id, channel, nen_tang, external_id, customer_ref, "
                    "customer_name, contact_id, contact_point_id, msg_count) "
                    "VALUES ($1, 'zalo_oa', 'zalo_oa', 'zalo-mem-staff', 'zalo-mem-staff', "
                    "'Khách Quản Trị Memory', $2, $3, 1) RETURNING id",
                    ctx["tk_a"],
                    r.contact_id,
                    r.contact_point_id,
                )
                await conn.execute(
                    "INSERT INTO contact_consents (contact_id, account_id, purpose, status, source) "
                    "VALUES ($1, $2, 'ai_memory', 'granted', 'chat')",
                    r.contact_id,
                    ctx["tk_a"],
                )
            await ho_so_khach.tu_tin_nhan(
                "zalo-mem-staff",
                "zalo_oa",
                "Da mình là da dầu, mình đang có bầu nhé",
                conversation_id=conv_id,
            )
            await ho_so_khach.ghi(
                "zalo-mem-staff",
                "zalo_oa",
                "SĐT người nhận phụ: 0912345678",
                nguon="agent_ghi",
                conversation_id=conv_id,
            )
            return r.contact_id, conv_id

        cid, conv_id = _chay_sql(state["pool"], _seed_ai_memory)

        # 1. Kiểm soát RBAC & tầm nhìn `an_noi_dung` + che PII:
        async def _bat_an_noi_dung(pool: asyncpg.Pool) -> None:
            async with pool.acquire() as conn:
                await conn.execute(
                    "INSERT INTO cau_hinh_agent (khoa, gia_tri) VALUES ('tam_nhin_khach_nguoi_khac', '\"an_noi_dung\"'::jsonb) "
                    "ON CONFLICT (khoa) DO UPDATE SET gia_tri = EXCLUDED.gia_tri"
                )

        _chay_sql(state["pool"], _bat_an_noi_dung)

        # `agent_a2` cùng kênh nhưng khác `owner_user_id` dưới `an_noi_dung`:
        # - GET trả danh sách rỗng (`0` lộ nội dung ghi nhớ AI),
        # - PATCH/DELETE bị chặn cứng `403`!
        state["user"] = nguoi_thu("khach.doc", "khach.sua", id=ctx["agent_a2"], ten="agent_a2")
        res_a2_get = client.get(f"/api/contacts/{cid}/ai-memory")
        assert res_a2_get.status_code == 200
        assert res_a2_get.json() == {
            "items": [],
            "ai_memory_enabled": False,
            "processing_basis": "scope_restricted",
        }
        assert (
            client.patch(
                f"/api/contacts/{cid}/ai-memory/any-id",
                json={"noi_dung": "Thử sửa trái quyền"},
            ).status_code
            == 403
        )

        # Dưới mức `an`, `agent_a2` bị chặn `404` ngay cả ở GET!
        async def _bat_an_han(pool: asyncpg.Pool) -> None:
            async with pool.acquire() as conn:
                await conn.execute(
                    "UPDATE cau_hinh_agent SET gia_tri = '\"an\"'::jsonb WHERE khoa = 'tam_nhin_khach_nguoi_khac'"
                )

        _chay_sql(state["pool"], _bat_an_han)
        assert client.get(f"/api/contacts/{cid}/ai-memory").status_code == 404
        _chay_sql(state["pool"], _bat_an_noi_dung)

        # `agent_b1` ngoài kênh -> 404
        state["user"] = nguoi_thu("khach.doc", "khach.sua", id=ctx["agent_b1"], ten="agent_b1")
        assert client.get(f"/api/contacts/{cid}/ai-memory").status_code == 404

        # `agent_a1` là owner nhưng không có quyền PII -> thấy mẩu loại da, còn mẩu chứa SĐT bị fail-closed che PII
        state["user"] = nguoi_thu("khach.doc", "khach.sua", id=ctx["agent_a1"], ten="agent_a1")
        res_a1 = client.get(f"/api/contacts/{cid}/ai-memory")
        assert res_a1.status_code == 200
        items_a1 = res_a1.json()["items"]
        pii_items = [x for x in items_a1 if x["pii_redacted"] is True]
        assert len(pii_items) == 1
        assert "0912345678" not in json.dumps(items_a1, ensure_ascii=False)
        # Không có quyền PII thì không được sửa/xóa mẩu chứa PII và không được chèn SĐT vào mẩu khác
        assert (
            client.delete(f"/api/contacts/{cid}/ai-memory/{pii_items[0]['id']}").status_code == 403
        )
        skin_item = next(x for x in items_a1 if "Loại da:" in x["noi_dung"])
        assert (
            client.patch(
                f"/api/contacts/{cid}/ai-memory/{skin_item['id']}",
                json={"noi_dung": "Gọi số 0988777666"},
            ).status_code
            == 403
        )

        # `auditor` không có `khach.sua` -> 403 khi PATCH/DELETE
        state["user"] = nguoi_thu("khach.doc", "khach.xem_tat_ca", id=ctx["auditor"], ten="auditor")
        assert (
            client.patch(
                f"/api/contacts/{cid}/ai-memory/{skin_item['id']}",
                json={"noi_dung": "Loại da: da khô"},
            ).status_code
            == 403
        )

        # 2. `manager_a` (có `khach.xem_tat_ca`) chỉnh sửa & xác nhận loại da (`da dầu` -> `Loại da: da khô nhạy cảm`)
        state["user"] = nguoi_thu("khach.doc", "khach.sua", "khach.xem_tat_ca", id=ctx["manager_a"], ten="manager_a")
        res_edit = client.patch(
            f"/api/contacts/{cid}/ai-memory/{skin_item['id']}",
            json={"noi_dung": "Loại da: da khô nhạy cảm"},
        )
        assert res_edit.status_code == 200, res_edit.text
        assert res_edit.json()["nhan_vien_xac_nhan"] is True
        assert res_edit.json()["nguon"] == "nhan_vien"

        # 3. `manager_a` xóa mẩu thai kỳ bị trích xuất nhầm -> ghi tombstone chống tự khôi phục từ tin cũ!
        preg_item = next(
            x for x in client.get(f"/api/contacts/{cid}/ai-memory").json()["items"] if "đang mang thai" in x["noi_dung"]
        )
        res_del = client.delete(f"/api/contacts/{cid}/ai-memory/{preg_item['id']}")
        assert res_del.status_code == 200
        assert res_del.json()["deleted"] is True

        # 4. Quét lại tin nhắn lịch sử cũ `"da dầu, đang có bầu"` + tin nhắn mới `"bị kích ứng"`:
        #    - Mẩu `"Khách nói đang mang thai"` đã xóa KHÔNG bị hồi sinh!
        #    - Mẩu `"Loại da: da khô nhạy cảm"` do nhân viên xác nhận THẮNG trích xuất tự động mâu thuẫn!
        #    - Thông tin mới hoàn toàn (`"Khách từng nói da bị kích ứng"`) VẪN được ghi nhận bình thường!
        async def _quet_lai_tin_cu_va_tin_moi(_pool: asyncpg.Pool) -> str:
            await ho_so_khach.tu_tin_nhan(
                "zalo-mem-staff",
                "zalo_oa",
                "Da mình là da dầu, mình đang có bầu nhé",
                conversation_id=conv_id,
            )
            await ho_so_khach.tu_tin_nhan(
                "zalo-mem-staff",
                "zalo_oa",
                "À da mình hay bị kích ứng khi dùng tẩy trang mạnh nữa shop ơi",
                conversation_id=conv_id,
            )
            return await ho_so_khach.lam_ngu_canh(
                "zalo-mem-staff",
                "zalo_oa",
                conversation_id=conv_id,
            )

        ngu_canh = _chay_sql(state["pool"], _quet_lai_tin_cu_va_tin_moi)
        assert "Loại da: da khô nhạy cảm" in ngu_canh
        assert "Loại da: da dầu" not in ngu_canh
        assert "đang mang thai" not in ngu_canh
        assert "Khách từng nói da bị kích ứng" in ngu_canh

        # 5. Kiểm chứng audit log trên timeline Customer 360 (`/lich-su`)
        tl = client.get(f"/api/contacts/{cid}/lich-su").json()["su_kien"]
        kinds = {ev["tieu_de"] for ev in tl}
        assert "Cập nhật trí nhớ AI" in kinds
        assert "Xóa thông tin trí nhớ AI" in kinds


# ==============================================================================
# 4. Merge & Unmerge toàn diện: Đơn hàng, Địa chỉ, ERP 1:N, Profile & Chặn xung đột
# ==============================================================================


def test_04_gop_va_hoan_tac_toan_dien_bao_toan_don_dia_chi_erp_profile_lifo_va_chan_xung_dot(
    csdl_kiem_thu: str,
) -> None:
    app, state = _tao_ung_dung_phase2(csdl_kiem_thu)
    with TestClient(app) as client:
        ctx = _chay_sql(state["pool"], _dung_boi_canh_co_ban)
        state["user"] = nguoi_thu(
            "khach.doc",
            "khach.sua",
            "khach.gop",
            "don.doc",
            id=ctx["manager_a"],
            ten="manager_a",
        )

        async def _seed_gop_toan_dien(pool: asyncpg.Pool) -> dict[str, Any]:
            id_svc = IdentityService(PostgresIdentityRepository(lambda: pool))
            ra = await id_svc.resolve_contact_point(
                account_id=ctx["tk_a"], external_user_id="zalo-full-a", display_name="Khách A"
            )
            rb = await id_svc.resolve_contact_point(
                account_id=ctx["tk_a_fb"], external_user_id="fb-full-b", display_name="Khách B"
            )
            async with pool.acquire() as conn:
                await conn.execute(
                    "INSERT INTO truong_khach (ma, nhan, kieu, thu_tu) VALUES "
                    "('loai_da', 'Loại da', 'chu', 1), ('hang_thanh_vien', 'Hạng TV', 'chu', 2) "
                    "ON CONFLICT (ma) DO NOTHING"
                )
                # A có phone + `loai_da`, B chưa có phone nhưng có `hang_thanh_vien`
                await conn.execute(
                    "UPDATE contacts SET phone = '0933444555', phone_normalized = '0933444555', "
                    "profile = '{\"loai_da\": \"hỗn hợp thiên dầu\"}'::jsonb, "
                    "profile_field_versions = '{\"loai_da\": 1}'::jsonb WHERE id = $1",
                    ra.contact_id,
                )
                await conn.execute(
                    "UPDATE contacts SET email = 'b@example.com', "
                    "profile = '{\"hang_thanh_vien\": \"Gold\"}'::jsonb, "
                    "profile_field_versions = '{\"hang_thanh_vien\": 1}'::jsonb WHERE id = $1",
                    rb.contact_id,
                )
                dc_a = await khach_hang_360.them_dia_chi_khach(
                    conn,
                    contact_id=ra.contact_id,
                    label="Nhà A",
                    receiver_name="Khách A",
                    receiver_phone="0933444555",
                    province_name="TP. Hồ Chí Minh",
                    ward_name="Phường Bến Nghé",
                    district_name="Quận 1",
                    street_address="10 Lê Duẩn",
                    is_default=True,
                    actor_id=ctx["manager_a"],
                    actor_username="manager_a",
                    can_view_pii=True,
                )
                dc_b = await khach_hang_360.them_dia_chi_khach(
                    conn,
                    contact_id=rb.contact_id,
                    label="Nhà B",
                    receiver_name="Khách B",
                    receiver_phone="0933444556",
                    province_name="TP. Hồ Chí Minh",
                    ward_name="Phường Võ Thị Sáu",
                    district_name="Quận 3",
                    street_address="20 Nam Kỳ Khởi Nghĩa",
                    is_default=True,
                    actor_id=ctx["manager_a"],
                    actor_username="manager_a",
                    can_view_pii=True,
                )
                await lien_ket_erp_khach.ghi_nhan_lien_ket_erp_khach(
                    conn,
                    contact_id=ra.contact_id,
                    erp_customer_id="CUST-P2-A",
                    link_source="jit_order_confirm",
                    origin_contact_id=ra.contact_id,
                )
                await lien_ket_erp_khach.ghi_nhan_lien_ket_erp_khach(
                    conn,
                    contact_id=rb.contact_id,
                    erp_customer_id="CUST-P2-B",
                    link_source="jit_order_confirm",
                    origin_contact_id=rb.contact_id,
                )
                cv_a = await conn.fetchval(
                    "INSERT INTO conversations (account_id, channel, nen_tang, external_id, customer_ref, "
                    "customer_name, contact_id, contact_point_id, msg_count) "
                    "VALUES ($1, 'zalo_oa', 'zalo_oa', 'zalo-full-a', 'zalo-full-a', 'Khách A', $2, $3, 1) RETURNING id",
                    ctx["tk_a"],
                    ra.contact_id,
                    ra.contact_point_id,
                )
                ord_a = await conn.fetchval(
                    "INSERT INTO orders (ma_don, conversation_id, contact_id, khach_ten, khach_sdt, khach_dia_chi, "
                    "tong_tien, trang_thai, che_do_giao_dich, trang_thai_thuong_mai, erp_customer_id) "
                    "VALUES ('DH-P2-A1', $1, $2, 'Khách A', '0933444555', '10 Lê Duẩn', 250000, 'da_giao', "
                    "'b1_lean', 'hoan_tat', 'CUST-P2-A') RETURNING id",
                    cv_a,
                    ra.contact_id,
                )
            return {
                "ca": ra.contact_id,
                "cb": rb.contact_id,
                "cv_a": cv_a,
                "ord_a": ord_a,
                "dc_a": dc_a["id"],
                "dc_b": dc_b["id"],
            }

        s = _chay_sql(state["pool"], _seed_gop_toan_dien)

        # Merge A -> B
        prev_ab = client.get(
            "/api/contacts/merge/preview",
            params={"source_id": str(s["ca"]), "target_id": str(s["cb"])},
        ).json()
        res_m = client.post(
            "/api/contacts/merge",
            json={
                "source_id": str(s["ca"]),
                "target_id": str(s["cb"]),
                "reason": "Hợp nhất hồ sơ A vào B",
                "expected_source_version": int(prev_ab["source"]["version"]),
                "expected_target_version": int(prev_ab["target"]["version"]),
            },
        )
        assert res_m.status_code == 200, res_m.text
        mid = res_m.json()["merge_id"]

        # Sau Merge: B có đủ 2 địa chỉ (đúng 1 `is_default=True`), 2 liên kết ERP `1:N` (đúng 1 `is_primary=True` là `CUST-P2-B`),
        # đơn `DH-P2-A1`, SĐT bù từ A và cả 2 trường tùy chỉnh `loai_da` + `hang_thanh_vien`!
        det_b = client.get(f"/api/contacts/{s['cb']}").json()
        assert det_b["phone"] == "0933444555"
        assert det_b["email"] == "b@example.com"
        assert det_b["profile"]["loai_da"] == "hỗn hợp thiên dầu"
        assert det_b["profile"]["hang_thanh_vien"] == "Gold"
        assert len(det_b["addresses"]) == 2
        assert sum(1 for a in det_b["addresses"] if a["is_default"]) == 1
        assert {lk["erp_customer_id"] for lk in det_b["erp_links"]} == {"CUST-P2-A", "CUST-P2-B"}
        assert [lk["erp_customer_id"] for lk in det_b["erp_links"] if lk["is_primary"]] == ["CUST-P2-B"]
        ords_b = client.get(f"/api/contacts/{s['cb']}/orders").json()["items"]
        assert [o["ma_don"] for o in ords_b] == ["DH-P2-A1"]

        # Kịch bản xung đột phức tạp sau khi gộp: phát sinh đơn mới hiệu lực trên kênh của A nhưng đã dùng voucher
        # dưới hồ sơ gộp B -> Unmerge PHẢI CHẶN `409` thay vì tự suy đoán làm rách hạn mức voucher!
        async def _chen_don_voucher_sau_gop(pool: asyncpg.Pool) -> UUID:
            async with pool.acquire() as conn:
                return await conn.fetchval(
                    "INSERT INTO orders (ma_don, conversation_id, contact_id, khach_ten, khach_sdt, khach_dia_chi, "
                    "tong_tien, trang_thai, che_do_giao_dich, trang_thai_thuong_mai, applied_policy_code, erp_customer_id) "
                    "VALUES ('DH-POST-VC', $1, $2, 'Khách Gộp', '0933444555', '20 NKKN', 300000, 'da_chot', "
                    "'b1_lean', 'da_xac_nhan', 'POL-ONCE', 'CUST-P2-B') RETURNING id",
                    s["cv_a"],
                    s["cb"],
                )

        ord_conflict = _chay_sql(state["pool"], _chen_don_voucher_sau_gop)
        res_block = client.post(
            f"/api/contacts/merges/{mid}/undo",
            json={"reason": "Thử tách khi đang có đơn voucher chồng chéo"},
        )
        assert res_block.status_code == 409, res_block.text

        # Khi đơn xung đột đã được hủy hợp lệ (`da_huy`), Unmerge thực thi sạch sẽ và bảo toàn đơn mới của riêng B!
        async def _huy_don_xung_dot_va_them_don_rieng_b(pool: asyncpg.Pool) -> None:
            async with pool.acquire() as conn:
                await conn.execute(
                    "UPDATE orders SET trang_thai = 'da_huy', trang_thai_thuong_mai = 'da_huy' WHERE id = $1",
                    ord_conflict,
                )
                await conn.execute(
                    "INSERT INTO orders (ma_don, conversation_id, contact_id, khach_ten, khach_sdt, khach_dia_chi, "
                    "tong_tien, trang_thai, che_do_giao_dich, trang_thai_thuong_mai, erp_customer_id) "
                    "VALUES ('DH-P2-B-NEW', NULL, $1, 'Khách B', '0933444556', '20 NKKN', 180000, 'da_giao', "
                    "'b1_lean', 'hoan_tat', 'CUST-P2-B')",
                    s["cb"],
                )

        _chay_sql(state["pool"], _huy_don_xung_dot_va_them_don_rieng_b)
        res_ok = client.post(
            f"/api/contacts/merges/{mid}/undo",
            json={"reason": "Hoàn tác sau khi đã xử lý đơn chồng chéo"},
        )
        assert res_ok.status_code == 200, res_ok.text

        det_a_after = client.get(f"/api/contacts/{s['ca']}").json()
        det_b_after = client.get(f"/api/contacts/{s['cb']}").json()
        assert det_a_after["status"] == "active"
        assert [lk["erp_customer_id"] for lk in det_a_after["erp_links"]] == ["CUST-P2-A"]
        assert [lk["erp_customer_id"] for lk in det_b_after["erp_links"]] == ["CUST-P2-B"]
        assert [a["id"] for a in det_a_after["addresses"]] == [s["dc_a"]]
        assert [a["id"] for a in det_b_after["addresses"]] == [s["dc_b"]]
        assert "DH-P2-A1" in [o["ma_don"] for o in client.get(f"/api/contacts/{s['ca']}/orders").json()["items"]]
        assert [o["ma_don"] for o in client.get(f"/api/contacts/{s['cb']}/orders").json()["items"]] == ["DH-P2-B-NEW"]


# ==============================================================================
# 5. ERPNext `:8081` THẬT: `1:N` Customer không gộp vật lý & Voucher `max_per_customer`
# ==============================================================================


def test_05_erpnext_that_1_n_customer_khong_gop_vat_ly_va_bao_toan_han_muc_voucher_max_per_customer(
    moi_truong_module: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Kiểm chứng trực tiếp trên ERPNext sandbox `:8081` (`DO-02`, `PG0-03`, `INV-05`, `E2E-12`):
    - Gộp khách `A -> B` tuyệt đối KHÔNG gộp/xóa `Customer` trên ERPNext, không sửa `Sales Order` lịch sử.
    - Đồng bộ `CSKH Coupon Usage` diễn ra NGOÀI giao dịch PostgreSQL (`0` HTTP trong PG TX).
    - Sau khi `A` đã dùng hết voucher `max_per_customer = 1`, gộp `A -> B` khiến `B` cũng bị chặn `409 VOUCHER_CUSTOMER_LIMIT_REACHED`!
    - Giao dịch mới trên `B` tái sử dụng `Customer` chính (`CUST-B`) thay vì đẻ trùng `Customer` thứ 3.
    - Sau khi `Unmerge` `A <- B`, hạn mức voucher của `A` KHÔNG bị reset (`A` vẫn bị chặn `409 VOUCHER_CUSTOMER_LIMIT_REACHED`), còn `B` báo giá được!
    - Khi đồng bộ voucher tạm lỗi (`failed`), báo giá có voucher chặn fail-closed `503 VOUCHER_MERGE_SYNC_PENDING` và tự hồi phục khi mạng thông.
    """
    monkeypatch.setattr(settings, "erp_loai", "erpnext")
    monkeypatch.setattr(settings, "erp_ghi_don", True)

    tag = f"WPCM04P2-{int(time.time()) % 100000}-{uuid4().hex[:4].upper()}"
    pol_once, vc_once = _tao_voucher_kiemthu(
        moi_truong_module["api"],
        f"{tag}-POL1",
        f"{tag}-VC1",
        discount_value=20_000,
        min_order_amount_vnd=100_000,
        max_total_uses=20,
        max_per_customer=1,
    )

    async def _chay_kich_ban() -> None:
        async with _phien_kiem_thu(moi_truong_module) as (pool, adapter):
            monkeypatch.setattr(nha_may, "tao_nguon", lambda: adapter)
            orders_can_huy: list[str] = []
            try:
                async with pool.acquire() as conn:
                    ctx = await _dung_boi_canh_hoi_thoai(conn, tag=tag, sdt="0915222333")
                    # Cho phép `qt` thực thi cả trên hai kênh A và B
                    bg_a = await _tao_va_xac_nhan_quote(
                        conn,
                        adapter,
                        conv_id=ctx["conv_a"],
                        nv=ctx["qt"],
                        items=[{"item_code": moi_truong_module["sku_a"], "qty": 1}],
                        voucher_code=vc_once,
                    )
                    bg_b0 = await _tao_va_xac_nhan_quote(
                        conn,
                        adapter,
                        conv_id=ctx["conv_b"],
                        nv=ctx["qt"],
                        items=[{"item_code": moi_truong_module["sku_b"], "qty": 2}],
                        voucher_code=None,
                    )

                # 1. Contact A chốt đơn thật trên `:8081` tiêu thụ 1/1 lượt `vc_once` (tạo `CUST-A`)
                ord_a = await duyet_va_xac_nhan_don(
                    quote_token=bg_a["quote_token"],
                    khach_ten="Chị Mai A",
                    khach_sdt="0915222333",
                    khach_dia_chi=ctx["dia_chi_chuan"],
                    caller_type="staff",
                    nguoi_thuc_hien=ctx["qt"],
                    adapter=adapter,
                )
                assert ord_a["ok"] is True and ord_a["erp_ma_don"]
                orders_can_huy.append(str(ord_a["order_id"]))

                # 2. Contact B chốt 1 đơn thường trên `:8081` để có sẵn `CUST-B` (`is_primary = TRUE` trên B)
                ord_b0 = await duyet_va_xac_nhan_don(
                    quote_token=bg_b0["quote_token"],
                    khach_ten="Anh Nam B",
                    khach_sdt="0908889999",
                    khach_dia_chi=ctx["dia_chi_chuan"],
                    caller_type="staff",
                    nguoi_thuc_hien=ctx["qt"],
                    adapter=adapter,
                )
                assert ord_b0["ok"] is True and ord_b0["erp_ma_don"]
                orders_can_huy.append(str(ord_b0["order_id"]))

                async with pool.acquire() as conn:
                    cust_a = str(
                        await conn.fetchval(
                            "SELECT erp_customer_id FROM orders WHERE id = $1",
                            UUID(str(ord_a["order_id"])),
                        )
                    )
                    cust_b = str(
                        await conn.fetchval(
                            "SELECT erp_customer_id FROM orders WHERE id = $1",
                            UUID(str(ord_b0["order_id"])),
                        )
                    )
                    ver_a = int(await conn.fetchval("SELECT version FROM contacts WHERE id = $1", ctx["contact_a"]))
                    ver_b = int(await conn.fetchval("SELECT version FROM contacts WHERE id = $1", ctx["contact_b"]))
                assert cust_a and cust_b and cust_a != cust_b

                # 3. Gộp `contact_a -> contact_b`: `IdentityService.merge_contacts` tự động đồng bộ sổ cái voucher NGOÀI giao dịch PG!
                id_svc = IdentityService(PostgresIdentityRepository(lambda: pool))
                m_res = await id_svc.merge_contacts(
                    source_id=ctx["contact_a"],
                    target_id=ctx["contact_b"],
                    actor_id=UUID(str(ctx["qt"]["id"])),
                    reason="Xác minh gộp A vào B kiểm tra hạn mức voucher",
                    expected_source_version=ver_a,
                    expected_target_version=ver_b,
                )
                assert so_giao_dich_pg_dang_mo_trong_task() == 0
                async with pool.acquire() as conn:
                    st_sync_m = await conn.fetchval(
                        "SELECT voucher_sync_status FROM contact_merges WHERE id = $1",
                        m_res.merge_id,
                    )
                    assert st_sync_m == "synced"

                # Kiểm chứng trực tiếp trên ERPNext `:8081`: cả `cust_a` và `cust_b` đều còn nguyên,
                # chứng từ `Sales Order` lịch sử của `ord_a` không bị sửa!
                erp_docs = _soi_erp_customers([cust_a, cust_b])
                assert erp_docs[cust_a]["customer"] is not None
                assert erp_docs[cust_b]["customer"] is not None
                so_a_info = _soi_erp_don(ord_a["ma_don"])
                assert len(so_a_info["active_sales_orders"]) == 1

                # Kiểm chứng `1:N` trên PostgreSQL: B giữ cả `cust_b` (`is_primary=True`) và `cust_a` (`is_primary=False`)
                async with pool.acquire() as conn:
                    links_b = await conn.fetch(
                        "SELECT erp_customer_id, is_primary FROM contact_erp_links "
                        "WHERE contact_id = $1 AND status = 'active' ORDER BY is_primary DESC",
                        ctx["contact_b"],
                    )
                    assert [(r["erp_customer_id"], r["is_primary"]) for r in links_b] == [
                        (cust_b, True),
                        (cust_a, False),
                    ]

                # 4. B thử áp lại voucher `max_per_customer = 1` trên kênh Facebook -> PHẢI BỊ CHẶN `409 VOUCHER_CUSTOMER_LIMIT_REACHED`!
                with pytest.raises(LoiNghiepVuThuongMai) as exc_b_vc:
                    await tao_bao_gia_song(
                        items=[{"item_code": moi_truong_module["sku_a"], "qty": 1}],
                        conversation_id=ctx["conv_b"],
                        voucher_code=vc_once,
                        shipping_fee_vnd=25_000,
                        caller_type="staff",
                        nguoi_thuc_hien=ctx["qt"],
                        adapter=adapter,
                    )
                assert exc_b_vc.value.ma_http == 409
                assert exc_b_vc.value.ma_loi == "VOUCHER_CUSTOMER_LIMIT_REACHED"

                # 5. Đơn mới không dùng voucher trên kênh của A (nay đã thuộc B) phải tái sử dụng `cust_b` (Customer chính của B)!
                async with pool.acquire() as conn:
                    bg_reuse = await _tao_va_xac_nhan_quote(
                        conn,
                        adapter,
                        conv_id=ctx["conv_a"],
                        nv=ctx["qt"],
                        items=[{"item_code": moi_truong_module["sku_b"], "qty": 1}],
                        voucher_code=None,
                    )
                ord_reuse = await duyet_va_xac_nhan_don(
                    quote_token=bg_reuse["quote_token"],
                    khach_ten="Anh Nam B",
                    khach_sdt="0908889999",
                    khach_dia_chi=ctx["dia_chi_chuan"],
                    caller_type="staff",
                    nguoi_thuc_hien=ctx["qt"],
                    adapter=adapter,
                )
                orders_can_huy.append(str(ord_reuse["order_id"]))
                async with pool.acquire() as conn:
                    reuse_erp_cid = str(
                        await conn.fetchval(
                            "SELECT erp_customer_id FROM orders WHERE id = $1",
                            UUID(str(ord_reuse["order_id"])),
                        )
                    )
                assert reuse_erp_cid == cust_b
                # Hủy đơn phát sinh sau merge trước khi hoàn tác gộp để không vướng xung đột chéo ERP Customer
                await huy_don_truoc_ban_giao(
                    order_id=ord_reuse["order_id"],
                    cancel_reason="Dọn đơn phát sinh sau merge để kiểm thử unmerge",
                    expected_revision=1,
                    caller_type="staff",
                    nguoi_thuc_hien=ctx["qt"],
                    adapter=adapter,
                )
                orders_can_huy.remove(str(ord_reuse["order_id"]))

                # 6. Mô phỏng trạng thái đồng bộ voucher treo (`failed`) khi ERPNext lỗi 503 -> fail-closed `503 VOUCHER_MERGE_SYNC_PENDING`
                async with pool.acquire() as conn:
                    await conn.execute(
                        "UPDATE contact_merges SET voucher_sync_status = 'failed' WHERE id = $1",
                        m_res.merge_id,
                    )
                async with _FaultInjectionHttpProxy(
                    return_503_paths=("sync_coupon_usage_contact_merge",)
                ) as proxy_503:
                    async with _phien_kiem_thu(moi_truong_module, adapter_goc=proxy_503.base_url) as (_p2, broken_adapter):
                        monkeypatch.setattr(nha_may, "tao_nguon", lambda: broken_adapter)
                        with pytest.raises(LoiNghiepVuThuongMai) as exc_503:
                            await tao_bao_gia_song(
                                items=[{"item_code": moi_truong_module["sku_a"], "qty": 1}],
                                conversation_id=ctx["conv_b"],
                                voucher_code=vc_once,
                                shipping_fee_vnd=25_000,
                                caller_type="staff",
                                nguoi_thuc_hien=ctx["qt"],
                                adapter=broken_adapter,
                            )
                        assert exc_503.value.ma_http == 503
                        assert exc_503.value.ma_loi == "VOUCHER_MERGE_SYNC_PENDING"

                # Khi mạng về lại `:8081`, báo giá tự đối soát `voucher_sync_status -> 'synced'` rồi chặn đúng `409 VOUCHER_CUSTOMER_LIMIT_REACHED`
                monkeypatch.setattr(nha_may, "tao_nguon", lambda: adapter)
                with pytest.raises(LoiNghiepVuThuongMai) as exc_healed:
                    await tao_bao_gia_song(
                        items=[{"item_code": moi_truong_module["sku_a"], "qty": 1}],
                        conversation_id=ctx["conv_b"],
                        voucher_code=vc_once,
                        shipping_fee_vnd=25_000,
                        caller_type="staff",
                        nguoi_thuc_hien=ctx["qt"],
                        adapter=adapter,
                    )
                assert exc_healed.value.ma_loi == "VOUCHER_CUSTOMER_LIMIT_REACHED"
                async with pool.acquire() as conn:
                    st_after_heal = await conn.fetchval(
                        "SELECT voucher_sync_status FROM contact_merges WHERE id = $1",
                        m_res.merge_id,
                    )
                    assert st_after_heal == "synced"

                # 7. Hoàn tác gộp (`Unmerge` `A <- B`):
                #    - `IdentityService.unmerge_contact` tự động đồng bộ hoàn tác voucher NGOÀI giao dịch PG.
                #    - `A` VẪN bị chặn `409 VOUCHER_CUSTOMER_LIMIT_REACHED` (không reset hạn mức đã dùng!).
                #    - `B` (chưa từng dùng voucher này) báo giá thành công!
                await id_svc.unmerge_contact(
                    merge_id=m_res.merge_id,
                    actor_id=UUID(str(ctx["qt"]["id"])),
                    reason="Hoàn tác gộp kiểm tra không reset hạn mức voucher",
                )
                async with pool.acquire() as conn:
                    st_sync_u = await conn.fetchval(
                        "SELECT voucher_sync_status FROM contact_merges WHERE id = $1",
                        m_res.merge_id,
                    )
                    assert st_sync_u == "synced"

                with pytest.raises(LoiNghiepVuThuongMai) as exc_a_after_unmerge:
                    await tao_bao_gia_song(
                        items=[{"item_code": moi_truong_module["sku_a"], "qty": 1}],
                        conversation_id=ctx["conv_a"],
                        voucher_code=vc_once,
                        shipping_fee_vnd=25_000,
                        caller_type="staff",
                        nguoi_thuc_hien=ctx["qt"],
                        adapter=adapter,
                    )
                assert exc_a_after_unmerge.value.ma_http == 409
                assert exc_a_after_unmerge.value.ma_loi == "VOUCHER_CUSTOMER_LIMIT_REACHED"

                bg_b_ok = await tao_bao_gia_song(
                    items=[{"item_code": moi_truong_module["sku_a"], "qty": 1}],
                    conversation_id=ctx["conv_b"],
                    voucher_code=vc_once,
                    shipping_fee_vnd=25_000,
                    caller_type="staff",
                    nguoi_thuc_hien=ctx["qt"],
                    adapter=adapter,
                )
                assert bg_b_ok["ok"] is True
                assert int(bg_b_ok["quote"]["promo_discount_vnd"]) == 20_000
            finally:
                monkeypatch.setattr(nha_may, "tao_nguon", lambda: adapter)
                for oid_cleanup in list(orders_can_huy):
                    try:
                        await huy_don_truoc_ban_giao(
                            order_id=oid_cleanup,
                            cancel_reason="Dọn dẹp đơn kiểm thử WP-CM-04 Phase 2",
                            expected_revision=1,
                            caller_type="staff",
                            nguoi_thuc_hien=ctx["qt"],
                            adapter=adapter,
                        )
                    except Exception:  # noqa: BLE001
                        pass

    _chay(_chay_kich_ban())


# ==============================================================================
# 6. Kiểm chứng Migration `0078` Backfill bảo thủ `ho_so_khach.contact_id`
# ==============================================================================


def test_06_migration_0078_backfill_bao_thu_ai_memory(csdl_kiem_thu: str) -> None:
    """Chạy migration `0001..0077`, bơm dữ liệu legacy vào `ho_so_khach` rồi mới áp `0078`:
    - Khớp đơn trị (kể cả qua `contacts.merged_into`) -> gắn đúng `contact_id` của hồ sơ đích `active`.
    - Mơ hồ (2 contact khác nhau cùng `(customer_ref, channel)` trên 2 tài khoản kênh cùng nền tảng) -> giữ `NULL`.
    - Kênh `phong_thu` và hội thoại nhóm `nhom:...` -> giữ `NULL`.
    """
    luoc_do = (ROOT / "agent" / "schema.sql").read_text(encoding="utf-8")
    all_migs = discover_migrations(VERSIONS_DIR)
    truoc_0078 = [m for m in all_migs if m.version < "0083"]
    chi_0078 = [m for m in all_migs if m.version == "0083"]
    assert len(chi_0078) == 1

    async def _chay_backfill() -> None:
        conn = await asyncpg.connect(csdl_kiem_thu)
        try:
            await conn.execute(luoc_do)
            await apply_migrations(conn, truoc_0078)

            acc_z1 = await conn.fetchval(
                "INSERT INTO channel_accounts (channel, display_name, status, external_account_id) "
                "VALUES ('zalo_oa', 'Zalo 1', 'active', 'z1') RETURNING id"
            )
            acc_z2 = await conn.fetchval(
                "INSERT INTO channel_accounts (channel, display_name, status, external_account_id) "
                "VALUES ('zalo_oa', 'Zalo 2', 'active', 'z2') RETURNING id"
            )
            acc_fb = await conn.fetchval(
                "INSERT INTO channel_accounts (channel, display_name, status, external_account_id) "
                "VALUES ('facebook', 'FB 1', 'active', 'fb1') RETURNING id"
            )
            acc_pt = await conn.fetchval(
                "INSERT INTO channel_accounts (channel, display_name, status, external_account_id) "
                "VALUES ('phong_thu', 'Phòng thử', 'active', 'pt') RETURNING id"
            )

            c_active = await conn.fetchval("INSERT INTO contacts (display_name) VALUES ('Đích Active') RETURNING id")
            c_merged = await conn.fetchval(
                "INSERT INTO contacts (display_name, status, merged_into) VALUES ('Nguồn Merged', 'merged', $1) RETURNING id",
                c_active,
            )
            c_amb1 = await conn.fetchval("INSERT INTO contacts (display_name) VALUES ('Trùng 1') RETURNING id")
            c_amb2 = await conn.fetchval("INSERT INTO contacts (display_name) VALUES ('Trùng 2') RETURNING id")
            c_pt = await conn.fetchval("INSERT INTO contacts (display_name) VALUES ('Khách PT') RETURNING id")

            await conn.execute(
                "INSERT INTO contact_points (contact_id, channel_account_id, external_user_id) VALUES "
                "($1, $8, 'fb-active-point'), "
                "($2, $3, 'ref-unamb-merged'), "
                "($4, $3, 'ref-ambiguous'), "
                "($5, $6, 'ref-ambiguous'), "
                "($7, $9, 'ref-phong-thu')",
                c_active,
                c_merged,
                acc_z1,
                c_amb1,
                c_amb2,
                acc_z2,
                c_pt,
                acc_fb,
                acc_pt,
            )
            await conn.execute(
                "INSERT INTO ho_so_khach (customer_ref, channel, ten, ghi_nho) VALUES "
                "('ref-unamb-merged', 'zalo_oa', 'Khách Đơn Trị', '[{\"noi_dung\":\"Loại da: da khô\",\"nguon\":\"khach_noi\"}]'::jsonb), "
                "('ref-ambiguous', 'zalo_oa', 'Khách Mơ Hồ', '[{\"noi_dung\":\"Loại da: da dầu\",\"nguon\":\"khach_noi\"}]'::jsonb), "
                "('ref-phong-thu', 'phong_thu', 'Phòng Thử', '[]'::jsonb), "
                "('nhom:12345', 'zalo_oa', 'Nhóm Chat', '[]'::jsonb)"
            )

            # Áp migration 0078 lần 1 & chạy lại câu lệnh để xác nhận tính idempotent
            await apply_migrations(conn, chi_0078)
            await conn.execute(chi_0078[0].path.read_text(encoding="utf-8"))

            rows = {
                (r["customer_ref"], r["channel"]): dict(r)
                for r in await conn.fetch("SELECT customer_ref, channel, contact_id, ghi_nho, ghi_nho_da_xoa FROM ho_so_khach")
            }
            # Dòng đơn trị trên hồ sơ `merged` được dẫn thẳng về `c_active`!
            assert rows[("ref-unamb-merged", "zalo_oa")]["contact_id"] == c_active
            ghi_nho_0 = json.loads(rows[("ref-unamb-merged", "zalo_oa")]["ghi_nho"])
            assert ghi_nho_0[0]["id"]
            assert ghi_nho_0[0]["origin_contact_id"] == str(c_active)
            # Dòng mơ hồ, `phong_thu` và nhóm chat bắt buộc giữ `contact_id IS NULL` (không đoán bừa!)
            assert rows[("ref-ambiguous", "zalo_oa")]["contact_id"] is None
            assert rows[("ref-phong-thu", "phong_thu")]["contact_id"] is None
            assert rows[("nhom:12345", "zalo_oa")]["contact_id"] is None
        finally:
            await conn.close()

    asyncio.run(_chay_backfill())


# ==============================================================================
# 7. Đồng thuận Consent không tự mở rộng & PDPL 4 mắt + Ẩn danh ERPNext `1:N`
# ==============================================================================


def test_07_dong_thuan_consent_khong_mo_rong_va_pdpd_4_mat_chan_don_mo_an_danh_erpnext_1_n(
    moi_truong_module: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Kiểm chứng trọn vẹn Mục 5 (Consent & PDPL 4 mắt):
    1. Rút lại đồng ý `ai_memory` dừng ngay cả ghi mới lẫn bơm trí nhớ vào ngữ cảnh AI.
    2. Merge bảo thủ không bao giờ mở rộng consent (`withdrawn` thắng `granted`; `granted` toàn cục không tràn sang kênh đích; Unmerge khôi phục đúng).
    3. PDPL 4 mắt chặn xóa (`409`) khi còn đơn B1-Lean chưa hoàn tất và KHÔNG làm mất hiệu lực phiếu 4 mắt.
    4. Khi đơn hoàn tất/hủy:
       - Nếu ERPNext lỗi mạng (`503`), báo trung thực `da_xoa = False`, `status = 'running'`, giữ `contact_erp_links = 'active'`.
       - Gọi tiếp `tiep_tuc_hoan_tat_phieu_xoa_treo` (tương ứng `POST /api/data-retention/jobs/{id}/continue-pending`)
         trên ERPNext `:8081` thật (dù `contacts.phone` đã `NULL`!) -> ẩn danh đủ `1:N` `Customer` trên ERPNext,
         chuyển `contact_erp_links.status = 'anonymized'`, xóa sạch `contact_addresses` & `ho_so_khach`,
         bảo toàn chứng từ `orders` 10 năm (`ma_don`, `tong_tien`, `items`, `created_at`) và chốt `status = 'completed'`.
    """
    monkeypatch.setattr(settings, "erp_loai", "erpnext")
    monkeypatch.setattr(settings, "erp_ghi_don", True)
    tag = f"WPCM04PDPL-{int(time.time()) % 100000}-{uuid4().hex[:4].upper()}"
    sdt_khach = f"097{int(time.time()) % 10000000:07d}"

    async def _chay_test() -> None:
        async with _phien_kiem_thu(moi_truong_module) as (pool, adapter):
            monkeypatch.setattr(nha_may, "tao_nguon", lambda: adapter)
            async with pool.acquire() as conn:
                ctx = await _dung_boi_canh_hoi_thoai(conn, tag=tag, sdt=sdt_khach)
                # Gắn cùng SĐT cho contact_b sẽ nhận gộp
                await conn.execute(
                    "UPDATE contacts SET phone = $2, phone_normalized = $2, "
                    "profile = '{\"loai_da\": \"nhạy cảm\"}'::jsonb, "
                    "profile_field_versions = '{\"loai_da\": 1}'::jsonb WHERE id = $1",
                    ctx["contact_b"],
                    sdt_khach,
                )

            # --- PHẦN A: Consent & không mở rộng đồng thuận khi Merge ---
            await ho_so_khach.ghi(
                f"fbid-nam-{tag}",
                "facebook",
                "Loại da: da hỗn hợp",
                conversation_id=ctx["conv_b"],
            )
            assert "da hỗn hợp" in await ho_so_khach.lam_ngu_canh(
                f"fbid-nam-{tag}", "facebook", conversation_id=ctx["conv_b"]
            )

            async with pool.acquire() as conn:
                # Contact A rút lại đồng thuận `ai_memory` cấp toàn hồ sơ (`account_id IS NULL`, `status = 'withdrawn'`),
                # còn Contact B đang có `granted` trên kênh B và `granted` toàn cục cho `marketing`
                await conn.execute(
                    "INSERT INTO contact_consents (contact_id, account_id, purpose, status, source) VALUES "
                    "($1, NULL, 'ai_memory', 'withdrawn', 'customer_request'), "
                    "($1, NULL, 'marketing', 'granted', 'form'), "
                    "($2, $3, 'ai_memory', 'granted', 'chat')",
                    ctx["contact_a"],
                    ctx["contact_b"],
                    ctx["acc_b"],
                )

            # Trên kênh A (đã `withdrawn`), AI không ghi thêm và không nạp ngữ cảnh
            await ho_so_khach.tu_tin_nhan(
                f"zuid-mai-{tag}",
                "zalo_oa",
                "Da mình là da dầu",
                conversation_id=ctx["conv_a"],
            )
            assert await ho_so_khach.lam_ngu_canh(
                f"zuid-mai-{tag}", "zalo_oa", conversation_id=ctx["conv_a"]
            ) == ""

            # Gộp `A -> B`:
            # - `withdrawn` của A cho `ai_memory` PHẢI chặn luôn AI Memory trên B (không được mở rộng sang `granted`!).
            # - `marketing = granted` cấp `account_id IS NULL` của A KHÔNG được tự nhân bản sang B!
            id_svc = IdentityService(PostgresIdentityRepository(lambda: pool))
            async with pool.acquire() as conn:
                v_a0 = int(await conn.fetchval("SELECT version FROM contacts WHERE id = $1", ctx["contact_a"]))
                v_b0 = int(await conn.fetchval("SELECT version FROM contacts WHERE id = $1", ctx["contact_b"]))
            m_consent = await id_svc.merge_contacts(
                source_id=ctx["contact_a"],
                target_id=ctx["contact_b"],
                actor_id=UUID(str(ctx["qt"]["id"])),
                reason="Gộp kiểm chứng bảo toàn hạn chế consent",
                expected_source_version=v_a0,
                expected_target_version=v_b0,
            )
            assert await ho_so_khach.lam_ngu_canh(
                f"fbid-nam-{tag}", "facebook", conversation_id=ctx["conv_b"]
            ) == ""
            async with pool.acquire() as conn:
                mkt_on_b = await conn.fetchval(
                    "SELECT count(*) FROM contact_consents WHERE contact_id = $1 AND purpose = 'marketing' AND status = 'granted'",
                    ctx["contact_b"],
                )
                assert int(mkt_on_b or 0) == 0

            # Hoàn tác gộp `A <- B` -> B khôi phục lại `ai_memory = granted` như trước khi gộp!
            await id_svc.unmerge_contact(
                merge_id=m_consent.merge_id,
                actor_id=UUID(str(ctx["qt"]["id"])),
                reason="Hoàn tác trả lại consent ban đầu cho B",
            )
            assert "da hỗn hợp" in await ho_so_khach.lam_ngu_canh(
                f"fbid-nam-{tag}", "facebook", conversation_id=ctx["conv_b"]
            )

            # --- PHẦN B: PDPL 4 mắt + Chặn đơn đang mở + Ẩn danh `1:N` ERPNext `:8081` + Tiếp tục job `running` ---
            # Tạo 2 đơn thật trên `:8081` cho A và B để sinh 2 `Customer` thật (`cust_1`, `cust_2`), rồi gộp `A -> B` (`1:N`!)
            async with pool.acquire() as conn:
                # Bỏ `withdrawn` cũ trên A để A cũng có AI Memory kiểm chứng xóa sạch `ho_so_khach`
                await conn.execute("DELETE FROM contact_consents WHERE contact_id = $1", ctx["contact_a"])
                await ho_so_khach.ghi(
                    f"zuid-mai-{tag}",
                    "zalo_oa",
                    "Quan tâm: kem dưỡng ẩm phục hồi",
                    conversation_id=ctx["conv_a"],
                )
                await khach_hang_360.them_dia_chi_khach(
                    conn,
                    contact_id=ctx["contact_b"],
                    label="Nhà riêng",
                    receiver_name="Khách PDPL",
                    receiver_phone=sdt_khach,
                    province_name="TP. Hồ Chí Minh",
                    ward_name="Phường Bến Thành",
                    district_name="Quận 1",
                    street_address="88 Lê Lợi",
                    is_default=True,
                    actor_id=UUID(str(ctx["qt"]["id"])),
                    actor_username="qt",
                    can_view_pii=True,
                )
                bg_1 = await _tao_va_xac_nhan_quote(
                    conn,
                    adapter,
                    conv_id=ctx["conv_a"],
                    nv=ctx["qt"],
                    items=[{"item_code": moi_truong_module["sku_a"], "qty": 1}],
                )
                bg_2 = await _tao_va_xac_nhan_quote(
                    conn,
                    adapter,
                    conv_id=ctx["conv_b"],
                    nv=ctx["qt"],
                    items=[{"item_code": moi_truong_module["sku_b"], "qty": 1}],
                )

            ord_1 = await duyet_va_xac_nhan_don(
                quote_token=bg_1["quote_token"],
                khach_ten="Khách PDPL 1",
                khach_sdt=sdt_khach,
                khach_dia_chi=ctx["dia_chi_chuan"],
                caller_type="staff",
                nguoi_thuc_hien=ctx["qt"],
                adapter=adapter,
            )
            ord_2 = await duyet_va_xac_nhan_don(
                quote_token=bg_2["quote_token"],
                khach_ten="Khách PDPL 2",
                khach_sdt=sdt_khach,
                khach_dia_chi=ctx["dia_chi_chuan"],
                caller_type="staff",
                nguoi_thuc_hien=ctx["qt"],
                adapter=adapter,
            )
            async with pool.acquire() as conn:
                cust_1 = str(
                    await conn.fetchval(
                        "SELECT erp_customer_id FROM orders WHERE id = $1",
                        UUID(str(ord_1["order_id"])),
                    )
                )
                cust_2 = str(
                    await conn.fetchval(
                        "SELECT erp_customer_id FROM orders WHERE id = $1",
                        UUID(str(ord_2["order_id"])),
                    )
                )
                v_a1 = int(await conn.fetchval("SELECT version FROM contacts WHERE id = $1", ctx["contact_a"]))
                v_b1 = int(await conn.fetchval("SELECT version FROM contacts WHERE id = $1", ctx["contact_b"]))

            await id_svc.merge_contacts(
                source_id=ctx["contact_a"],
                target_id=ctx["contact_b"],
                actor_id=UUID(str(ctx["qt"]["id"])),
                reason="Gộp 1:N ERPNext trước khi kiểm thử PDPL",
                expected_source_version=v_a1,
                expected_target_version=v_b1,
            )

            # 1. Đang còn 2 đơn B1-Lean mở (`da_xac_nhan`) -> `xin_duyet_xoa` bị chặn ngay `ConNghiaVuChuaHoanTat` (HTTP 409)!
            with pytest.raises(du_lieu_ca_nhan.ConNghiaVuChuaHoanTat):
                await du_lieu_ca_nhan.xin_duyet_xoa(
                    sdt_khach,
                    ly_do="Khách yêu cầu xóa khi đơn đang giao dịch",
                    nguoi_id=UUID(str(ctx["nv_a"]["id"])),
                    nguoi_ten="nva",
                )

            # Kể cả khi phiếu đã được duyệt từ trước rồi mới phát sinh đơn mở, `xoa()` cũng phải chặn VÀ KHÔNG tiêu mất phiếu!
            await huy_don_truoc_ban_giao(
                order_id=ord_1["order_id"],
                cancel_reason="Hủy đơn 1",
                expected_revision=1,
                caller_type="staff",
                nguoi_thuc_hien=ctx["qt"],
                adapter=adapter,
            )
            await huy_don_truoc_ban_giao(
                order_id=ord_2["order_id"],
                cancel_reason="Hủy đơn 2",
                expected_revision=1,
                caller_type="staff",
                nguoi_thuc_hien=ctx["qt"],
                adapter=adapter,
            )

            yc = await du_lieu_ca_nhan.xin_duyet_xoa(
                sdt_khach,
                ly_do="Khách yêu cầu xóa dữ liệu cá nhân theo Luật 91/2025",
                nguoi_id=UUID(str(ctx["nv_a"]["id"])),
                nguoi_ten="nva",
            )
            phieu_id = UUID(yc["phieu_id"])
            async with pool.acquire() as conn:
                await conn.execute(
                    "UPDATE data_retention_jobs SET status = 'approved', approved_by = $2, "
                    "approved_at = now(), dry_run = FALSE WHERE id = $1",
                    phieu_id,
                    UUID(str(ctx["qt"]["id"])),
                )
                # Giả lập phát sinh nghĩa vụ hoàn tiền chưa tất toán trên `ord_2` ngay sau khi duyệt phiếu
                await conn.execute(
                    "UPDATE orders SET trang_thai_hoan_tien = 'can_hoan_tien', so_tien_can_hoan_vnd = 50000 WHERE id = $1",
                    UUID(str(ord_2["order_id"])),
                )

            with pytest.raises(du_lieu_ca_nhan.ConNghiaVuChuaHoanTat):
                await du_lieu_ca_nhan.xoa(sdt_khach, nguoi_thuc_hien="qt")

            async with pool.acquire() as conn:
                phieu_con_nguyen = await conn.fetchrow(
                    "SELECT status, xoa_thuc_hien_luc FROM data_retention_jobs WHERE id = $1",
                    phieu_id,
                )
                assert phieu_con_nguyen["status"] == "approved"
                assert phieu_con_nguyen["xoa_thuc_hien_luc"] is None
                # Tất toán xong nghĩa vụ hoàn tiền
                await conn.execute(
                    "UPDATE orders SET trang_thai_hoan_tien = 'da_hoan_tien', so_tien_can_hoan_vnd = 0 WHERE id = $1",
                    UUID(str(ord_2["order_id"])),
                )

            # 2. Chạy `xoa()` khi ERPNext tạm đứt kết nối (`503` proxy):
            #    - Xóa sạch PG (`contact_addresses`, `ho_so_khach`, `contacts`, `conversations`), ẩn danh `orders`
            #    - Giữ trung thực `da_xoa = False`, `status = 'running'`, `contact_erp_links.status = 'active'`!
            async with _FaultInjectionHttpProxy(
                return_503_paths=("/api/resource/Customer", "/api/method/")
            ) as proxy_erp_down:
                async with _phien_kiem_thu(moi_truong_module, adapter_goc=proxy_erp_down.base_url) as (_p3, down_adapter):
                    monkeypatch.setattr(nha_may, "tao_nguon", lambda: down_adapter)
                    kq_ban_phan = await du_lieu_ca_nhan.xoa(sdt_khach, nguoi_thuc_hien="qt")
                    assert kq_ban_phan["da_xoa"] is False
                    assert kq_ban_phan["con_viec_chua_xong"] is True
                    assert kq_ban_phan["chua_xu_ly_phase2"]["contact_addresses"] == 0
                    assert set(kq_ban_phan["chua_xu_ly_phase2"]["pending_erp_customer_ids"]) == {cust_1, cust_2}

            async with pool.acquire() as conn:
                job_running = await conn.fetchrow(
                    "SELECT status, sdt_che, result FROM data_retention_jobs WHERE id = $1",
                    phieu_id,
                )
                assert job_running["status"] == "running"
                assert job_running["sdt_che"] is None
                assert sdt_khach not in json.dumps(job_running["result"], ensure_ascii=False)
                # `contacts.phone` đã NULL hoàn toàn trên cả A và B!
                phones_left = await conn.fetch(
                    "SELECT phone, profile FROM contacts WHERE id = ANY($1::uuid[])",
                    [ctx["contact_a"], ctx["contact_b"]],
                )
                assert all(r["phone"] is None and r["profile"] == {} for r in phones_left)

            # 3. Tiếp tục hoàn tất phiếu `status = 'running'` trên ERPNext `:8081` sống (không cần truyền lại SĐT!):
            monkeypatch.setattr(nha_may, "tao_nguon", lambda: adapter)
            kq_tiep = await du_lieu_ca_nhan.tiep_tuc_hoan_tat_phieu_xoa_treo(phieu_id, actor="qt")
            assert kq_tiep["da_xoa"] is True
            assert kq_tiep["con_viec_chua_xong"] is False
            assert kq_tiep["status"] == "completed"

            # Xác minh trên ERPNext `:8081` MariaDB: CẢ HAI `Customer` (`1:N`) đã được ẩn danh, chứng từ `Sales Order` giữ nguyên!
            erp_after = _soi_erp_customers([cust_1, cust_2])
            for cid_erp in (cust_1, cust_2):
                doc_c = erp_after[cid_erp]["customer"]
                assert doc_c is not None
                assert doc_c["customer_name"] == du_lieu_ca_nhan.AN_DANH
                assert not doc_c["mobile_no"]
                assert not doc_c["email_id"]

            # Xác minh trên PostgreSQL:
            # - `contact_erp_links` đã gỡ sạch sau khi ERPNext ẩn danh xong (không giữ tên khách trong `erp_customer_id`),
            #   `contact_addresses` = 0, `ho_so_khach` = 0
            # - Chứng từ kế toán `orders` giữ nguyên `ma_don`, `tong_tien`, `items`, `created_at` nhưng PII đã ẩn danh!
            async with pool.acquire() as conn:
                assert (
                    await conn.fetchval(
                        "SELECT count(*) FROM contact_addresses WHERE contact_id = ANY($1::uuid[])",
                        [ctx["contact_a"], ctx["contact_b"]],
                    )
                    == 0
                )
                assert (
                    await conn.fetchval(
                        "SELECT count(*) FROM ho_so_khach WHERE contact_id = ANY($1::uuid[])",
                        [ctx["contact_a"], ctx["contact_b"]],
                    )
                    == 0
                )
                assert (
                    await conn.fetchval(
                        "SELECT count(*) FROM contact_erp_links WHERE contact_id = ANY($1::uuid[])",
                        [ctx["contact_a"], ctx["contact_b"]],
                    )
                    == 0
                )

                ord_rows = await conn.fetch(
                    "SELECT ma_don, khach_ten, khach_sdt, khach_dia_chi, tong_tien, items, created_at "
                    "FROM orders WHERE id = ANY($1::uuid[])",
                    [UUID(str(ord_1["order_id"])), UUID(str(ord_2["order_id"]))],
                )
                assert len(ord_rows) == 2
                for orow in ord_rows:
                    assert orow["ma_don"]
                    assert int(orow["tong_tien"]) > 0
                    assert orow["items"]
                    assert orow["created_at"] is not None
                    assert orow["khach_ten"] == du_lieu_ca_nhan.AN_DANH
                    assert orow["khach_sdt"] == du_lieu_ca_nhan.AN_DANH
                    assert orow["khach_dia_chi"] == du_lieu_ca_nhan.AN_DANH

                job_done = await conn.fetchrow(
                    "SELECT status, completed_at FROM data_retention_jobs WHERE id = $1",
                    phieu_id,
                )
                assert job_done["status"] == "completed"
                assert job_done["completed_at"] is not None

    _chay(_chay_test())


# =====================================================================
#  8. Final Acceptance Gate (5 chốt chặn bảo mật, legacy, consent, đua đồng thời & PDPL)
# =====================================================================


def test_08_final_acceptance_gate_5_chot_chan_bao_mat_va_dong_thoi(
    moi_truong_module: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Kiểm chứng tập trung 5 cổng nghiệm thu cuối của WP-CM-04 Phase 2:
    1. Tách biệt AI Memory khi 2 tài khoản kênh cùng loại `channel` trùng `external_user_id` & chống lộ dòng legacy mơ hồ `contact_id IS NULL` (vẫn cho sửa dòng legacy đơn trị 1-1).
    2. Consent cấp `account_id` đã `withdrawn` chặn khai thác xuyên kênh sau Merge; `target` có `account_id IS NULL, granted` tự thu hẹp không tràn sang kênh thiếu consent của `source`; chặn tự trích xuất PII thô khi thiếu consent.
    3. Chặn hoàn tác (`409 ContactConflict`) nếu đơn trước-merge được sửa đổi áp dụng voucher sau khi gộp.
    4. Chống đua đồng thời giữa `Merge` và `duyet_va_xac_nhan_don` (cả hai chiều: Merge chốt trước bước claim PG TX 1 -> `409 CONTACT_IDENTITY_CHANGED_RETRY_REQUIRED`; lệnh đơn đang bay -> Merge bị chặn `409 ContactConflict`).
    5. Kiểm soát chặt quyền, phạm vi kênh, chốt 4 mắt và đơn có `orders.erp_customer_id` không qua `contact_erp_links` trên `POST /api/data-retention/jobs/{job_id}/continue-pending`.
    """
    monkeypatch.setattr(settings, "erp_loai", "erpnext")
    tag = uuid4().hex[:6]

    async def _chay_test() -> None:
        async with _phien_kiem_thu(moi_truong_module) as (pool, adapter):
            monkeypatch.setattr(nha_may, "tao_nguon", lambda: adapter)
            ctx = await _dung_boi_canh_hoi_thoai(pool)
            id_svc = IdentityService(PostgresIdentityRepository(lambda: pool))

            # --- GATE 1: Trùng `(customer_ref, channel)` trên 2 `channel_accounts` khác nhau + dòng legacy `contact_id IS NULL` ---
            shared_ref = f"visitor-dup-{tag}"
            legacy_1to1_ref = f"zuid-leg11-{tag}"
            async with pool.acquire() as conn:
                acc_w1 = await conn.fetchval(
                    "INSERT INTO channel_accounts (channel, display_name, status, external_account_id) "
                    "VALUES ('webchat', 'Webchat Chi Nhánh 1', 'active', $1) RETURNING id",
                    f"wc-br1-{tag}",
                )
                acc_w2 = await conn.fetchval(
                    "INSERT INTO channel_accounts (channel, display_name, status, external_account_id) "
                    "VALUES ('webchat', 'Webchat Chi Nhánh 2', 'active', $1) RETURNING id",
                    f"wc-br2-{tag}",
                )
                c_w1 = await conn.fetchval("INSERT INTO contacts (display_name) VALUES ('Khách W1') RETURNING id")
                c_w2 = await conn.fetchval("INSERT INTO contacts (display_name) VALUES ('Khách W2') RETURNING id")
                pt_w1 = await conn.fetchval(
                    "INSERT INTO contact_points (contact_id, channel_account_id, external_user_id) VALUES ($1, $2, $3) RETURNING id",
                    c_w1,
                    acc_w1,
                    shared_ref,
                )
                pt_w2 = await conn.fetchval(
                    "INSERT INTO contact_points (contact_id, channel_account_id, external_user_id) VALUES ($1, $2, $3) RETURNING id",
                    c_w2,
                    acc_w2,
                    shared_ref,
                )
                conv_w1 = await conn.fetchval(
                    "INSERT INTO conversations (external_id, channel, nen_tang, account_id, contact_id, contact_point_id, customer_ref, customer_name) "
                    "VALUES ($1, 'webchat', 'webchat', $2, $3, $4, $5, 'Khách W1') RETURNING id",
                    f"cv-w1-{tag}",
                    acc_w1,
                    c_w1,
                    pt_w1,
                    shared_ref,
                )
                conv_w2 = await conn.fetchval(
                    "INSERT INTO conversations (external_id, channel, nen_tang, account_id, contact_id, contact_point_id, customer_ref, customer_name) "
                    "VALUES ($1, 'webchat', 'webchat', $2, $3, $4, $5, 'Khách W2') RETURNING id",
                    f"cv-w2-{tag}",
                    acc_w2,
                    c_w2,
                    pt_w2,
                    shared_ref,
                )
                # Dòng legacy mơ hồ `contact_id IS NULL` (do trùng `(shared_ref, 'webchat')` giữa 2 chi nhánh)
                await conn.execute(
                    "INSERT INTO ho_so_khach (customer_ref, channel, ten, contact_id, ghi_nho) "
                    "VALUES ($1, 'webchat', 'Legacy Mơ Hồ', NULL, $2)",
                    shared_ref,
                    [{"id": "mem_ambig", "noi_dung": "Loại da: da dầu (legacy mơ hồ)", "nguon": "khach_noi", "luc": "2026-01-01T00:00:00+00:00", "so_lan": 1}],
                )
                # Dòng legacy ĐƠN TRỊ 1-1 `contact_id IS NULL` thuộc duy nhất một khách `c_leg`
                c_leg = await conn.fetchval("INSERT INTO contacts (display_name) VALUES ('Khách Legacy 1-1') RETURNING id")
                await conn.execute(
                    "INSERT INTO contact_points (contact_id, channel_account_id, external_user_id) VALUES ($1, $2, $3)",
                    c_leg,
                    ctx["acc_a"],
                    legacy_1to1_ref,
                )
                await conn.execute(
                    "INSERT INTO ho_so_khach (customer_ref, channel, ten, contact_id, ghi_nho) "
                    "VALUES ($1, 'zalo_oa', 'Legacy Đơn Trị', NULL, $2)",
                    legacy_1to1_ref,
                    [{"id": "mem_leg11", "noi_dung": "Loại da: da thường", "nguon": "khach_noi", "luc": "2026-01-02T00:00:00+00:00", "so_lan": 1}],
                )

            # Cả W1 lẫn W2 đều KHÔNG được đọc dòng legacy mơ hồ, và gọi không có `conversation_id` cũng bị chặn fail-closed!
            assert await ho_so_khach.lam_ngu_canh(shared_ref, "webchat", conversation_id=conv_w1) == ""
            assert await ho_so_khach.lam_ngu_canh(shared_ref, "webchat", conversation_id=conv_w2) == ""
            assert await ho_so_khach.lay(shared_ref, "webchat") is None

            # W1 và W2 chat độc lập -> không ghi đè nhau, không lộ sang nhau!
            await ho_so_khach.tu_tin_nhan(shared_ref, "webchat", "Da mình là da nhạy cảm", conversation_id=conv_w1)
            await ho_so_khach.tu_tin_nhan(shared_ref, "webchat", "Da mình là da khô", conversation_id=conv_w2)

            ctx_w1 = await ho_so_khach.lam_ngu_canh(shared_ref, "webchat", conversation_id=conv_w1)
            ctx_w2 = await ho_so_khach.lam_ngu_canh(shared_ref, "webchat", conversation_id=conv_w2)
            assert "da nhạy cảm" in ctx_w1 and "da khô" not in ctx_w1 and "legacy mơ hồ" not in ctx_w1
            assert "da khô" in ctx_w2 and "da nhạy cảm" not in ctx_w2 and "legacy mơ hồ" not in ctx_w2

            # Ngược lại, dòng legacy ĐƠN TRỊ 1-1 đọc và cho phép nhân viên sửa/xác nhận bình thường, tự gắn `contact_id = c_leg`!
            async with pool.acquire() as conn:
                ds_leg = await ho_so_khach.liet_ke_ghi_nho_cua_contact(conn, contact_id=c_leg, can_view_pii=True)
                assert len(ds_leg) == 1 and ds_leg[0]["id"] == "mem_leg11"
                await ho_so_khach.cap_nhat_mau_ghi_nho_khach(
                    conn,
                    contact_id=c_leg,
                    memory_id="mem_leg11",
                    noi_dung_moi="Loại da: da hỗn hợp thiên khô",
                    actor_id=UUID(str(ctx["qt"]["id"])),
                    actor_username="qt",
                    can_view_pii=True,
                )
                bound_cid = await conn.fetchval(
                    "SELECT contact_id FROM ho_so_khach WHERE customer_ref = $1 AND channel = 'zalo_oa'",
                    legacy_1to1_ref,
                )
                assert bound_cid == c_leg

            # --- GATE 2: Rút đồng thuận cấp `account_id`, thu hẹp `target NULL granted` & chặn trích xuất PII tự động ---
            # Khi thiếu consent mở rộng, trích xuất tự động chứa SĐT/email bị từ chối lưu vào `ho_so_khach`
            await ho_so_khach.tu_tool(
                f"fbid-nam-{tag}",
                "facebook",
                "chuyen_nhan_vien",
                {"ly_do": "Khách yêu cầu gọi lại số 0912345678 hoặc gửi mail test@example.com"},
                conversation_id=ctx["conv_b"],
            )
            await ho_so_khach.tu_tin_nhan(
                f"fbid-nam-{tag}",
                "facebook",
                "Da em là da thường",
                conversation_id=ctx["conv_b"],
            )
            ctx_b_truoc = await ho_so_khach.lam_ngu_canh(
                f"fbid-nam-{tag}", "facebook", conversation_id=ctx["conv_b"]
            )
            assert "da thường" in ctx_b_truoc
            assert "0912345678" not in ctx_b_truoc and "test@example.com" not in ctx_b_truoc

            async with pool.acquire() as conn:
                assert (
                    await ho_so_khach.xac_dinh_can_cu_xu_ly_ghi_nho_ai(conn, contact_id=ctx["contact_b"])
                    == "cskh_operational_minimization"
                )
                # `contact_a` rút đồng thuận `ai_memory` cấp tài khoản kênh `acc_a` (KHÔNG phải `NULL`);
                # `contact_b` có `marketing = granted` cấp `account_id IS NULL`, còn `contact_a` thiếu consent `marketing`!
                await conn.execute(
                    "INSERT INTO contact_consents (contact_id, account_id, purpose, status, source) VALUES "
                    "($1, $2, 'ai_memory', 'withdrawn', 'chat'), "
                    "($3, NULL, 'marketing', 'granted', 'form')",
                    ctx["contact_a"],
                    ctx["acc_a"],
                    ctx["contact_b"],
                )
                va0 = int(await conn.fetchval("SELECT version FROM contacts WHERE id = $1", ctx["contact_a"]))
                vb0 = int(await conn.fetchval("SELECT version FROM contacts WHERE id = $1", ctx["contact_b"]))

            mg_g2 = await id_svc.merge_contacts(
                source_id=ctx["contact_a"],
                target_id=ctx["contact_b"],
                actor_id=UUID(str(ctx["qt"]["id"])),
                reason="Kiểm định Gate 2 consent không mở rộng hai chiều",
                expected_source_version=va0,
                expected_target_version=vb0,
            )
            # Sau gộp `A -> B`: `withdrawn` trên `acc_a` chặn luôn khai thác AI Memory trên `conv_b` (`acc_b` vốn thiếu consent)!
            assert (
                await ho_so_khach.lam_ngu_canh(
                    f"fbid-nam-{tag}", "facebook", conversation_id=ctx["conv_b"]
                )
                == ""
            )
            async with pool.acquire() as conn:
                assert (
                    await ho_so_khach.xac_dinh_can_cu_xu_ly_ghi_nho_ai(conn, contact_id=ctx["contact_b"])
                    == "blocked_by_withdrawal"
                )
                # `marketing = granted` của `B` đã thu hẹp về `acc_b`, KHÔNG còn bản ghi `NULL` và KHÔNG mở rộng sang `acc_a`!
                mkt_rows = await conn.fetch(
                    "SELECT account_id, status FROM contact_consents WHERE contact_id = $1 AND purpose = 'marketing'",
                    ctx["contact_b"],
                )
                assert [(r["account_id"], r["status"]) for r in mkt_rows] == [(ctx["acc_b"], "granted")]

            # Hoàn tác `A <- B`: `B` khôi phục lại `(B, NULL, 'marketing', 'granted')` và ngữ cảnh `"da thường"`
            await id_svc.unmerge_contact(
                merge_id=mg_g2.merge_id,
                actor_id=UUID(str(ctx["qt"]["id"])),
                reason="Hoàn tác Gate 2",
            )
            async with pool.acquire() as conn:
                await conn.execute("DELETE FROM contact_consents WHERE contact_id = $1", ctx["contact_a"])
                mkt_after_undo = await conn.fetch(
                    "SELECT account_id, status FROM contact_consents WHERE contact_id = $1 AND purpose = 'marketing'",
                    ctx["contact_b"],
                )
                assert [(r["account_id"], r["status"]) for r in mkt_after_undo] == [(None, "granted")]
            assert "da thường" in await ho_so_khach.lam_ngu_canh(
                f"fbid-nam-{tag}", "facebook", conversation_id=ctx["conv_b"]
            )

            # --- GATE 3 & GATE 4: Chống đua đồng thời `Merge` vs `duyet_va_xac_nhan_don` + chặn hoàn tác đơn sửa thêm voucher ---
            vc_code = f"VCG4{tag.upper()}"
            _tao_voucher_kiemthu(
                moi_truong_module["api"],
                policy_code=f"POL-G4-{tag.upper()}",
                voucher_code=vc_code,
                discount_value=15000,
                max_per_customer=1,
                max_total_uses=10,
            )
            async with pool.acquire() as conn:
                # 1. `B` dùng hết `1/1` lượt voucher trước
                bg_b = await _tao_va_xac_nhan_quote(
                    conn,
                    adapter,
                    conv_id=ctx["conv_b"],
                    nv=ctx["qt"],
                    items=[{"item_code": moi_truong_module["sku_a"], "qty": 1}],
                    voucher_code=vc_code,
                )
            ord_b_vc = await duyet_va_xac_nhan_don(
                quote_token=bg_b["quote_token"],
                khach_ten="Khách B Voucher",
                khach_sdt="0905551111",
                khach_dia_chi=ctx["dia_chi_chuan"],
                caller_type="staff",
                nguoi_thuc_hien=ctx["qt"],
                adapter=adapter,
            )
            assert ord_b_vc["ok"] is True

            # Chiều đua 1: `duyet_va_xac_nhan_don` trên `bg_a` vừa chạy xong bước kiểm giá HTTP, đúng mili-giây trước khi gọi ERPNext
            # (khi PG TX 1 đã claim lệnh `dispatched`) -> nhân viên bấm `Merge(A -> B)` đồng thời phải bị chặn `409 ContactConflict`!
            async def _chen_merge_khi_lenh_dang_bay(_payload: dict[str, Any]) -> None:
                async with pool.acquire() as conn_m:
                    va_r = int(await conn_m.fetchval("SELECT version FROM contacts WHERE id = $1", ctx["contact_a"]))
                    vb_r = int(await conn_m.fetchval("SELECT version FROM contacts WHERE id = $1", ctx["contact_b"]))
                with pytest.raises(ContactConflict):
                    await id_svc.merge_contacts(
                        source_id=ctx["contact_a"],
                        target_id=ctx["contact_b"],
                        actor_id=UUID(str(ctx["qt"]["id"])),
                        reason="Đua Merge khi đơn đang in-flight",
                        expected_source_version=va_r,
                        expected_target_version=vb_r,
                    )

            # Kiểm tra chiều đua 2 trước: tạo thêm 1 báo giá `bg_a_race` trên `A`, rồi `Merge(A -> B)` chốt TRƯỚC khi `duyet_va_xac_nhan_don(bg_a_race)` chạy
            # (hoặc ngay giữa bước kiểm HTTP và PG TX 1 nhờ monkeypatch `erp.quote_order`!) -> bắt buộc bị chặn, KHÔNG cho lọt lượt voucher thứ 2!
            async with pool.acquire() as conn:
                bg_a_race = await _tao_va_xac_nhan_quote(
                    conn,
                    adapter,
                    conv_id=ctx["conv_a"],
                    nv=ctx["qt"],
                    items=[{"item_code": moi_truong_module["sku_b"], "qty": 1}],
                    voucher_code=vc_code,
                )

            orig_quote_order = adapter.quote_order
            da_chen_merge = {"done": False}

            async def _quote_order_co_chen_merge(req_payload: dict[str, Any]) -> dict[str, Any]:
                kq_q = await orig_quote_order(req_payload)
                if not da_chen_merge["done"]:
                    da_chen_merge["done"] = True
                    async with pool.acquire() as conn_m2:
                        va_r2 = int(await conn_m2.fetchval("SELECT version FROM contacts WHERE id = $1", ctx["contact_a"]))
                        vb_r2 = int(await conn_m2.fetchval("SELECT version FROM contacts WHERE id = $1", ctx["contact_b"]))
                    await id_svc.merge_contacts(
                        source_id=ctx["contact_a"],
                        target_id=ctx["contact_b"],
                        actor_id=UUID(str(ctx["qt"]["id"])),
                        reason="Merge chèn đúng vào khe giữa quote HTTP và PG TX 1",
                        expected_source_version=va_r2,
                        expected_target_version=vb_r2,
                    )
                return kq_q

            monkeypatch.setattr(adapter, "quote_order", _quote_order_co_chen_merge)
            with pytest.raises(LoiNghiepVuThuongMai) as exc_race:
                await duyet_va_xac_nhan_don(
                    quote_token=bg_a_race["quote_token"],
                    khach_ten="Khách A Đua Voucher",
                    khach_sdt="0905552222",
                    khach_dia_chi=ctx["dia_chi_chuan"],
                    caller_type="staff",
                    nguoi_thuc_hien=ctx["qt"],
                    adapter=adapter,
                )
            monkeypatch.setattr(adapter, "quote_order", orig_quote_order)
            assert exc_race.value.ma_http == 409
            assert exc_race.value.ma_loi == "CONTACT_IDENTITY_CHANGED_RETRY_REQUIRED"

            # Tách lại `A <- B`, sau đó kiểm chứng chiều đua 1 (`_chen_merge_khi_lenh_dang_bay` chặn `ContactConflict` khi đơn không voucher đang bay)
            async with pool.acquire() as conn:
                mg_race_id = await conn.fetchval(
                    "SELECT id FROM contact_merges WHERE source_contact_id = $1 AND status = 'active' ORDER BY created_at DESC LIMIT 1",
                    ctx["contact_a"],
                )
            await id_svc.unmerge_contact(
                merge_id=mg_race_id,
                actor_id=UUID(str(ctx["qt"]["id"])),
                reason="Tách lại để kiểm chứng chiều đua 1 & Gate 3 sửa đơn thêm voucher",
            )

            async with pool.acquire() as conn:
                bg_a_plain = await _tao_va_xac_nhan_quote(
                    conn,
                    adapter,
                    conv_id=ctx["conv_a"],
                    nv=ctx["qt"],
                    items=[{"item_code": moi_truong_module["sku_b"], "qty": 1}],
                )
            ord_a_plain = await duyet_va_xac_nhan_don(
                quote_token=bg_a_plain["quote_token"],
                khach_ten="Khách A Đơn Thường",
                khach_sdt="0905552222",
                khach_dia_chi=ctx["dia_chi_chuan"],
                caller_type="staff",
                nguoi_thuc_hien=ctx["qt"],
                adapter=adapter,
                _truoc_khi_goi_erp=_chen_merge_khi_lenh_dang_bay,
            )
            assert ord_a_plain["ok"] is True

            # Gate 3: Đơn trước-merge (`ord_a_plain`, không có voucher lúc gộp) nếu được sửa gắn voucher sau khi gộp -> chặn Unmerge `409`!
            async with pool.acquire() as conn:
                va3 = int(await conn.fetchval("SELECT version FROM contacts WHERE id = $1", ctx["contact_a"]))
                vb3 = int(await conn.fetchval("SELECT version FROM contacts WHERE id = $1", ctx["contact_b"]))
            mg_g3 = await id_svc.merge_contacts(
                source_id=ctx["contact_a"],
                target_id=ctx["contact_b"],
                actor_id=UUID(str(ctx["qt"]["id"])),
                reason="Gộp trước khi giả lập sửa đơn cũ thêm voucher",
                expected_source_version=va3,
                expected_target_version=vb3,
            )
            async with pool.acquire() as conn:
                await conn.execute(
                    "UPDATE orders SET applied_policy_code = 'POL-POST-MERGE', applied_voucher_code = 'VCPOST' WHERE id = $1",
                    UUID(str(ord_a_plain["order_id"])),
                )
            with pytest.raises(ContactConflict):
                await id_svc.unmerge_contact(
                    merge_id=mg_g3.merge_id,
                    actor_id=UUID(str(ctx["qt"]["id"])),
                    reason="Thử tách khi đơn nguồn đã sửa gắn voucher hậu-merge",
                )
            async with pool.acquire() as conn:
                await conn.execute(
                    "UPDATE orders SET applied_policy_code = NULL, applied_voucher_code = NULL WHERE id = $1",
                    UUID(str(ord_a_plain["order_id"])),
                )
            await id_svc.unmerge_contact(
                merge_id=mg_g3.merge_id,
                actor_id=UUID(str(ctx["qt"]["id"])),
                reason="Tách hợp lệ sau khi đối soát voucher",
            )

            # --- GATE 5: Kiểm soát quyền / phạm vi kênh / 4 mắt trên `continue-pending` & đơn chỉ có `orders.erp_customer_id` ---
            await huy_don_truoc_ban_giao(
                order_id=ord_a_plain["order_id"],
                cancel_reason="Hủy đơn trước kiểm thử PDPL Gate 5",
                expected_revision=1,
                caller_type="staff",
                nguoi_thuc_hien=ctx["qt"],
                adapter=adapter,
            )
            sdt_g5 = f"0968{int(time.time() * 1000) % 1000000:06d}"
            async with pool.acquire() as conn:
                cust_g5 = str(
                    await conn.fetchval(
                        "SELECT erp_customer_id FROM orders WHERE id = $1",
                        UUID(str(ord_a_plain["order_id"])),
                    )
                )
                await conn.execute("UPDATE contacts SET phone = $2 WHERE id = $1", ctx["contact_a"], sdt_g5)
                await conn.execute(
                    "UPDATE orders SET khach_sdt = $2 WHERE id = $1",
                    UUID(str(ord_a_plain["order_id"])),
                    sdt_g5,
                )
                # Giả lập trường hợp `contact_erp_links` rỗng, chỉ còn `orders.erp_customer_id`
                await conn.execute("DELETE FROM contact_erp_links WHERE contact_id = $1", ctx["contact_a"])

            yc_g5 = await du_lieu_ca_nhan.xin_duyet_xoa(
                sdt_g5,
                ly_do="Gate 5 kiểm chứng orders.erp_customer_id và RBAC continue-pending",
                nguoi_id=UUID(str(ctx["nv_a"]["id"])),
                nguoi_ten="nva",
            )
            jid_g5 = UUID(yc_g5["phieu_id"])
            async with pool.acquire() as conn:
                # 5.1. Phiếu tự duyệt (`approved_by == requested_by`) phải bị `_gianh_phieu_duyet` từ chối `ChuaDuyet`!
                await conn.execute(
                    "UPDATE data_retention_jobs SET status = 'approved', approved_by = $2, approved_at = now() WHERE id = $1",
                    jid_g5,
                    UUID(str(ctx["nv_a"]["id"])),
                )
            with pytest.raises(du_lieu_ca_nhan.ChuaDuyet):
                await du_lieu_ca_nhan.xoa(sdt_g5, nguoi_thuc_hien="nva")

            async with pool.acquire() as conn:
                # Phê duyệt 4 mắt hợp lệ bởi người thứ hai (`qt != nv_a`), nhưng chưa chạy `xoa()` -> `continue-pending` phải chặn 409!
                await conn.execute(
                    "UPDATE data_retention_jobs SET status = 'approved', approved_by = $2, approved_at = now() WHERE id = $1",
                    jid_g5,
                    UUID(str(ctx["qt"]["id"])),
                )
            with pytest.raises(ValueError):
                await du_lieu_ca_nhan.tiep_tuc_hoan_tat_phieu_xoa_treo(jid_g5, actor="qt")

            # 5.2. Chạy `xoa()` khi ERPNext trả `503`: dù `contact_erp_links` rỗng, `orders.erp_customer_id` vẫn giữ `da_xoa = False, status = 'running'`!
            async with _FaultInjectionHttpProxy(
                return_503_paths=("/api/resource/Customer", "/api/method/")
            ) as proxy_down:
                async with _phien_kiem_thu(moi_truong_module, adapter_goc=proxy_down.base_url) as (_p_d, down_ad):
                    monkeypatch.setattr(nha_may, "tao_nguon", lambda: down_ad)
                    kq_g5_half = await du_lieu_ca_nhan.xoa(sdt_g5, nguoi_thuc_hien="qt")
                    assert kq_g5_half["da_xoa"] is False
                    assert cust_g5 in kq_g5_half["chua_xu_ly_phase2"]["pending_erp_customer_ids"]

            # 5.3. Kiểm tra HTTP RBAC & phạm vi kênh trên `POST /api/data-retention/jobs/{job_id}/continue-pending`
            import httpx

            monkeypatch.setattr(nha_may, "tao_nguon", lambda: adapter)
            app_ret = FastAPI()
            app_ret.include_router(retention_router)
            cur_caller: dict[str, Any] = {"u": nguoi_thu("khach.doc", id=uuid4(), ten="no_delete_perm")}
            app_ret.dependency_overrides[nguoi_da_dang_nhap] = lambda: cur_caller["u"]

            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app_ret),
                base_url="http://testserver",
            ) as client_ret:
                # Thiếu quyền `khach.xoa` -> 403
                r_no_perm = await client_ret.post(f"/api/data-retention/jobs/{jid_g5}/continue-pending")
                assert r_no_perm.status_code == 403

                # Có `khach.xoa` nhưng KHÔNG có `khach.xem_tat_ca` và chỉ thuộc kênh khác (`acc_b`, không quản lý `acc_a`) -> 403!
                uid_other_mgr = await pool.fetchval(
                    "INSERT INTO nguoi_dung (ten_dang_nhap, mat_khau_bam, ho_ten) VALUES ($1, 'x', 'QL Kênh B') RETURNING id",
                    f"mgr_b_{tag}",
                )
                await pool.execute(
                    "INSERT INTO account_memberships (account_id, user_id, role) VALUES ($1, $2, 'manager')",
                    ctx["acc_b"],
                    uid_other_mgr,
                )
                cur_caller["u"] = nguoi_thu("khach.xoa", id=uid_other_mgr, ten=f"mgr_b_{tag}")
                r_wrong_scope = await client_ret.post(f"/api/data-retention/jobs/{jid_g5}/continue-pending")
                assert r_wrong_scope.status_code == 403

                # Quản lý đúng kênh `acc_a` có `khach.xoa` -> 200, ẩn danh thành công `cust_g5` trên `:8081` và chuyển `completed`!
                uid_a_mgr = await pool.fetchval(
                    "INSERT INTO nguoi_dung (ten_dang_nhap, mat_khau_bam, ho_ten) VALUES ($1, 'x', 'QL Kênh A') RETURNING id",
                    f"mgr_a_{tag}",
                )
                await pool.execute(
                    "INSERT INTO account_memberships (account_id, user_id, role) VALUES ($1, $2, 'manager')",
                    ctx["acc_a"],
                    uid_a_mgr,
                )
                cur_caller["u"] = nguoi_thu("khach.xoa", id=uid_a_mgr, ten=f"mgr_a_{tag}")
                r_ok_scope = await client_ret.post(f"/api/data-retention/jobs/{jid_g5}/continue-pending")
                assert r_ok_scope.status_code == 200
                body_ok = r_ok_scope.json()
                assert body_ok["da_xoa"] is True
                assert body_ok["status"] == "completed"

            erp_g5_after = _soi_erp_customers([cust_g5])
            assert erp_g5_after[cust_g5]["customer"]["customer_name"] == du_lieu_ca_nhan.AN_DANH
            assert not erp_g5_after[cust_g5]["customer"]["mobile_no"]

    _chay(_chay_test())
