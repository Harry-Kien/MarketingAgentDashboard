"""
KN-08 — Kiểm thử đồng bộ cấu hình kết nối giữa các tiến trình OS độc lập.

Chạy trên CSDL tạm `kt_kn08_*` (tự tạo/xoá, không chạm `marketing_agent` hay `.env`).
Mọi dịch vụ ngoài (AI, ERPNext, GHN, GHTK) đều được mock hoàn toàn.
"""
from __future__ import annotations

import asyncio
import base64
import json
import os
import subprocess
import sys
import uuid
from pathlib import Path
from typing import Any

import asyncpg
import httpx
import pytest

from tests.conftest import dem_bo_qua_integration, dia_chi_csdl_kiem_thu

ROOT = Path(__file__).resolve().parents[3]
MASTER_KEY = "1:" + base64.b64encode(bytes.fromhex("22" * 32)).decode("ascii")


@pytest.fixture(scope="module")
def db_kn08():
    """CSDL tạm biệt lập cho toàn bộ test đa tiến trình KN-08."""
    url = dia_chi_csdl_kiem_thu()
    if not url:
        dem_bo_qua_integration()
        pytest.skip("chưa cấp TEST_DATABASE_URL cho integration PostgreSQL")

    goc = url.rpartition("/")[0]
    ten = f"kt_kn08_{uuid.uuid4().hex[:8]}"
    dsn = f"{goc}/{ten}"

    async def tao():
        from scripts.setup.dung_csdl_kiem_thu import dung

        await dung(dsn)

    async def xoa():
        conn = await asyncpg.connect(f"{goc}/postgres")
        try:
            await conn.execute(
                "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                "WHERE datname = $1 AND pid <> pg_backend_pid()",
                ten,
            )
            await conn.execute(f'DROP DATABASE IF EXISTS "{ten}"')
        finally:
            await conn.close()

    asyncio.run(tao())
    try:
        yield dsn
    finally:
        asyncio.run(xoa())


@pytest.fixture(autouse=True)
def _don_bang_cau_hinh(db_kn08):
    async def don():
        conn = await asyncpg.connect(db_kn08)
        try:
            await conn.execute("TRUNCATE cau_hinh_bi_mat")
        finally:
            await conn.close()

    asyncio.run(don())


def _env_con(dsn: str) -> dict[str, str]:
    # Lọc bỏ các biến tích hợp vận hành từ shell cha để test chạy độc lập 100%
    # trên mọi worktree không có tệp `.env`.
    tien_to_cach_ly = ("ERP_", "ERPNEXT_", "GHN_", "GHTK_", "GEMINI_", "ANTHROPIC_", "OPENAI_", "LLM_")
    sach = {k: v for k, v in os.environ.items() if not k.startswith(tien_to_cach_ly)}
    return {
        **sach,
        "PYTHONPATH": str(ROOT),
        "KN08_DB_URL": dsn,
        "KN08_MASTER_KEY": MASTER_KEY,
    }


def _chay_tien_trinh_ngan(dsn: str, code: str, *args: str) -> dict[str, Any]:
    r = subprocess.run(
        [sys.executable, "-c", code, *args],
        env=_env_con(dsn),
        capture_output=True,
        text=True,
        timeout=30,
    )
    if r.returncode != 0:
        raise AssertionError(f"Tiến trình con lỗi ({r.returncode}):\nSTDOUT:\n{r.stdout}\nSTDERR:\n{r.stderr}")
    dong = [ln for ln in r.stdout.splitlines() if ln.strip()]
    return json.loads(dong[-1])


class _TienTrinhWorker:
    """Tiến trình OS độc lập sống suốt ca kiểm thử, nhận lệnh qua stdin/stdout JSON."""

    def __init__(self, dsn: str, script: str) -> None:
        self.proc = subprocess.Popen(
            [sys.executable, "-c", script],
            env=_env_con(dsn),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )

    def gui(self, payload: dict[str, Any]) -> dict[str, Any]:
        assert self.proc.stdin and self.proc.stdout
        self.proc.stdin.write(json.dumps(payload) + "\n")
        self.proc.stdin.flush()
        line = self.proc.stdout.readline()
        if not line:
            err = self.proc.stderr.read() if self.proc.stderr else ""
            raise AssertionError(f"Worker thoát sớm (rc={self.proc.poll()}): {err}")
        return json.loads(line)

    def dong(self) -> None:
        if self.proc.poll() is None:
            try:
                if self.proc.stdin:
                    self.proc.stdin.write(json.dumps({"cmd": "quit"}) + "\n")
                    self.proc.stdin.flush()
                self.proc.wait(timeout=10)
            except Exception:
                self.proc.kill()


_API_WRITER = r"""
import asyncio, json, os, sys
from agent import cau_hinh_dong as cd, db
from agent.config import settings

async def main():
    payload = json.loads(sys.argv[1])
    settings.database_url = os.environ["KN08_DB_URL"]
    settings.credential_master_keys = os.environ["KN08_MASTER_KEY"]
    settings.credential_active_key_version = 1
    await db.init_db()
    await cd.nap()
    op = payload["op"]
    if op == "dat_nhom":
        da_luu = await cd.dat_nhom(payload["cap"], sua_boi="admin_api")
        kq = {"pid": os.getpid(), "da_luu": da_luu}
    elif op == "xoa":
        for k in payload["khoa"]:
            await cd.xoa(k, sua_boi="admin_api")
        kq = {"pid": os.getpid(), "da_xoa": payload["khoa"]}
    elif op == "lam_hong_ban_ma":
        await db.execute(
            "UPDATE cau_hinh_bi_mat SET ciphertext = $2 WHERE khoa = $1",
            payload["khoa"], b"\x00" * 32,
        )
        kq = {"pid": os.getpid(), "hong": payload["khoa"]}
    else:
        raise ValueError(op)
    await db.close_db()
    print(json.dumps(kq), flush=True)

asyncio.run(main())
"""


_WORKER_DA_NGHIEP_VU = r"""
import asyncio, json, logging, os, sys, uuid
import httpx
from agent import cau_hinh_dong as cd, db, ket_noi_tich_hop as kn, nhat_ky
from agent.channels import registry as ch_registry, webhook_app_meta
from agent.config import settings
from agent.ai_agent import agent as brain, llm
from agent.tri_thuc import rag
from agent.erp import nha_may
from agent.shipping import ghn, ghtk, service as shipping_service

async def main():
    settings.database_url = os.environ["KN08_DB_URL"]
    settings.credential_master_keys = os.environ["KN08_MASTER_KEY"]
    settings.credential_active_key_version = 1
    settings.erp_loai = "erpnext"
    settings.llm_provider = "gemini_api"
    settings.gemini_api_key = "AIzaSyENV_FALLBACK_DO_NOT_USE_0000"
    settings.model_chat = "gemini-2.5-flash"
    settings.model_cheap = "gemini-2.5-flash-lite"
    settings.erpnext_url = "https://erp-env.example.com"
    settings.erpnext_api_key = "env-erp-key-0000"
    settings.erpnext_api_secret = "env-erp-sec-0000"
    settings.erp_ma_kho = "WH-ENV-TEST"
    settings.erp_pricelist = "PL-ENV-TEST"
    settings.ghn_api_url = cd.GHN_API_URLS[0]
    settings.ghn_token = "env-ghn-token-0000"
    settings.ghn_shop_id = "999999"
    settings.ghtk_api_url = cd.GHTK_API_URLS[0]
    settings.ghtk_token = "env-ghtk-token-0000"
    settings.shipping_provider = "ghn"

    await db.init_db()
    await cd.nap()

    for line in sys.stdin:
        req = json.loads(line)
        cmd = req["cmd"]
        if cmd == "quit":
            break

        elif cmd == "ai_turn_check":
            # Tạo sẵn cache Anthropic để kiểm tra bị huỷ khi cấu hình AI đổi
            llm._ANTHROPIC_CACHE[("anthropic", "dummy")] = object()
            # Gọi luồng respond() thật với RAG & httpx mock
            captured = []

            async def fake_retrieve(*a, **kw):
                return []

            rag.retrieve = fake_retrieve  # type: ignore[assignment]

            orig_client = httpx.AsyncClient
            def handler(request: httpx.Request) -> httpx.Response:
                captured.append({
                    "url": str(request.url),
                    "auth": request.headers.get("authorization", ""),
                    "x_goog": request.headers.get("x-goog-api-key", ""),
                    "body": json.loads(request.content.decode("utf-8")),
                })
                if "openai" in str(request.url) or "chat/completions" in str(request.url):
                    return httpx.Response(200, json={
                        "choices": [{"message": {"content": "Chào anh chị ạ"}, "finish_reason": "stop"}],
                        "usage": {"prompt_tokens": 10, "completion_tokens": 5},
                    })
                return httpx.Response(200, json={
                    "candidates": [{"content": {"parts": [{"text": "Chào anh chị ạ"}]}, "finishReason": "STOP"}],
                    "usageMetadata": {"promptTokenCount": 10, "candidatesTokenCount": 5},
                })

            class MockClient(orig_client):
                def __init__(self, **kw):
                    super().__init__(transport=httpx.MockTransport(handler), **kw)

            llm.httpx.AsyncClient = MockClient  # type: ignore[assignment]
            try:
                reply = await brain.respond(
                    conversation_id=uuid.uuid4(),
                    history=[],
                    question="Xin chào shop",
                )
                print(json.dumps({
                    "pid": os.getpid(),
                    "provider": llm.provider(),
                    "model_chat": brain._model_chat(),
                    "anthropic_cache_len": len(llm._ANTHROPIC_CACHE),
                    "captured": captured,
                    "reply_text": reply.text,
                }), flush=True)
            finally:
                llm.httpx.AsyncClient = orig_client  # type: ignore[assignment]

        elif cmd == "erp_build_and_read":
            if req.get("sync"):
                await nha_may.dong_bo_neu_can()
            cong = nha_may.cong()
            nguon = cong.nguon
            print(json.dumps({
                "pid": os.getpid(),
                "cong_id": id(cong),
                "url": getattr(nguon, "_goc", ""),
                "auth": getattr(nguon, "_headers", {}).get("Authorization", ""),
                "nguon_url": cd.nguon("ERPNEXT_URL"),
            }), flush=True)

        elif cmd == "seed_shipping_cache":
            ghn._DISTRICTS_CACHE = [{"DistrictID": 1442, "DistrictName": "Quận 1"}]
            ghn._WARDS_CACHE[1442] = [{"WardCode": "20101", "WardName": "Phường Bến Nghé"}]
            print(json.dumps({
                "pid": os.getpid(),
                "districts_cached": ghn._DISTRICTS_CACHE is not None,
                "wards_len": len(ghn._WARDS_CACHE),
            }), flush=True)

        elif cmd == "shipping_track":
            hang = req["hang"]
            captured = []
            orig_client = httpx.AsyncClient

            def handler(request: httpx.Request) -> httpx.Response:
                captured.append({
                    "url": str(request.url),
                    "token": request.headers.get("token", ""),
                    "shop_id": request.headers.get("shopid", ""),
                    "client_source": request.headers.get("x-client-source", ""),
                })
                if hang == "ghn":
                    return httpx.Response(200, json={
                        "code": 200,
                        "data": {"status": "delivering", "station_name": "Kho Q1", "log": []},
                    })
                return httpx.Response(200, json={
                    "success": True,
                    "order": {"status": "4", "status_text": "Đang giao"},
                })

            class MockClient(orig_client):
                def __init__(self, **kw):
                    super().__init__(transport=httpx.MockTransport(handler), **kw)

            settings.shipping_provider = hang
            ghn.httpx.AsyncClient = MockClient  # type: ignore[assignment]
            ghtk.httpx.AsyncClient = MockClient  # type: ignore[assignment]
            try:
                res = await shipping_service.tra_cuu_van_don("MVD_TEST_001")
                print(json.dumps({
                    "pid": os.getpid(),
                    "ok": res.ok,
                    "loi": res.loi,
                    "captured": captured,
                    "districts_cached": ghn._DISTRICTS_CACHE is not None,
                    "wards_len": len(ghn._WARDS_CACHE),
                }), flush=True)
            finally:
                ghn.httpx.AsyncClient = orig_client  # type: ignore[assignment]
                ghtk.httpx.AsyncClient = orig_client  # type: ignore[assignment]

        elif cmd == "sync_and_inspect":
            try:
                doi = sorted(await cd.dong_bo(nhom=req.get("nhom"), nem_loi=req.get("nem_loi", True)))
                err = None
            except cd.LoiDocCauHinhCSDL as exc:
                doi = []
                err = str(exc)
            print(json.dumps({
                "pid": os.getpid(),
                "doi": doi,
                "err": err,
                "ghn_shop_id": cd.lay("GHN_SHOP_ID"),
                "ghn_shop_nguon": cd.nguon("GHN_SHOP_ID"),
                "erp_url": cd.lay("ERPNEXT_URL"),
                "erp_url_nguon": cd.nguon("ERPNEXT_URL"),
                "model_chat": cd.lay("MODEL_CHAT"),
                "model_chat_nguon": cd.nguon("MODEL_CHAT"),
                "thong_bao_ai": cd.lay("THONG_BAO_AI"),
            }), flush=True)

        elif cmd == "shipping_provider_check":
            await cd.dong_bo(nhom="van_chuyen", nem_loi=False)
            print(json.dumps({
                "pid": os.getpid(),
                "hien_hanh": shipping_service.hang_van_chuyen_hien_hanh(),
                "dang_su_dung": shipping_service.hang_van_chuyen_dang_su_dung(),
                "nguon": cd.nguon("SHIPPING_PROVIDER"),
                "van_tay": shipping_service.van_tay_van_hanh(),
                "tai_khoan": shipping_service.tom_tat_tai_khoan_hang(
                    shipping_service.hang_van_chuyen_dang_su_dung() or ""
                ),
            }), flush=True)

        elif cmd == "platform_check":
            if req.get("seed_legacy_cache"):
                ch_registry._ADAPTERS["messenger"] = object()  # type: ignore[assignment]
            await cd.dong_bo(nhom="nen_tang", nem_loi=False)
            print(json.dumps({
                "pid": os.getpid(),
                "public_base_url": cd.lay("PUBLIC_BASE_URL"),
                "url_webhook_meta": kn.url_cong_khai("/webhook/native/meta"),
                "meta_app_id": cd.lay("META_APP_ID"),
                "meta_secret_len": len(cd.lay("META_APP_SECRET") or ""),
                "zalo_app_id": cd.lay("ZALO_OA_APP_ID"),
                "zalo_secret_len": len(cd.lay("ZALO_OA_SECRET_KEY") or ""),
                "webhook_meta_ready": bool(webhook_app_meta.khoa_app()),
                "legacy_cache_len": len(ch_registry._ADAPTERS),
            }), flush=True)

        elif cmd == "check_log_masking":
            await cd.dong_bo(nem_loi=False)
            loc = nhat_ky.LocBiMat()
            out = {}
            for tag, secret in req["secrets"].items():
                rec = logging.LogRecord(
                    name="httpx", level=logging.ERROR, pathname="x", lineno=1,
                    msg="Loi goi API voi khoa %s", args=(secret,), exc_info=None,
                )
                loc.filter(rec)
                msg = rec.getMessage()
                out[tag] = {
                    "leaked": secret in msg,
                    "masked": nhat_ky.CHE in msg,
                }
            print(json.dumps({"pid": os.getpid(), "masking": out}), flush=True)

    await db.close_db()

asyncio.run(main())
"""


def test_01_da_tien_trinh_api_doi_ai_worker_nhan_cau_hinh_moi(db_kn08):
    """Test 1: Tiến trình A (API) đổi provider/API key/model; tiến trình B (Worker) dùng đúng cấu hình mới."""
    a1 = _chay_tien_trinh_ngan(db_kn08, _API_WRITER, json.dumps({
        "op": "dat_nhom",
        "cap": {
            "LLM_PROVIDER": "gemini_api",
            "GEMINI_API_KEY": "AIzaSyCU_KEY_1111111111",
            "MODEL_CHAT": "gemini-2.5-flash",
        },
    }))
    worker = _TienTrinhWorker(db_kn08, _WORKER_DA_NGHIEP_VU)
    try:
        # Lượt đầu: Worker nạp cấu hình Gemini cũ
        b1 = worker.gui({"cmd": "ai_turn_check"})
        assert b1["pid"] != a1["pid"]
        assert b1["provider"] == "gemini_api"
        assert b1["model_chat"] == "gemini-2.5-flash"
        assert b1["captured"][0]["x_goog"] == "AIzaSyCU_KEY_1111111111"

        # Tiến trình A đổi đồng thời sang OpenAI (atomic transaction)
        a2 = _chay_tien_trinh_ngan(db_kn08, _API_WRITER, json.dumps({
            "op": "dat_nhom",
            "cap": {
                "LLM_PROVIDER": "openai",
                "OPENAI_API_KEY": "sk-openai-moi-9876543210",
                "OPENAI_BASE_URL": "https://api.openai.com/v1",
                "MODEL_CHAT": "gpt-4o-mini",
            },
        }))
        assert a2["pid"] != b1["pid"]

        # Lượt kế tiếp trên Worker: tự đồng bộ, huỷ cache Anthropic, gọi đúng OpenAI mới
        b2 = worker.gui({"cmd": "ai_turn_check"})
        assert b2["pid"] == b1["pid"]
        assert b2["provider"] == "openai"
        assert b2["model_chat"] == "gpt-4o-mini"
        assert b2["anthropic_cache_len"] == 0
        assert b2["captured"][0]["url"] == "https://api.openai.com/v1/chat/completions"
        assert b2["captured"][0]["auth"] == "Bearer sk-openai-moi-9876543210"
        assert b2["captured"][0]["body"]["model"] == "gpt-4o-mini"
    finally:
        worker.dong()


def test_02_da_tien_trinh_doi_erpnext_huy_cong_cu_dung_client_moi(db_kn08):
    """Test 2: Tiến trình A đổi URL/credential ERPNext; tiến trình B huỷ nha_may._cong cũ và dựng mới."""
    _chay_tien_trinh_ngan(db_kn08, _API_WRITER, json.dumps({
        "op": "dat_nhom",
        "cap": {
            "ERPNEXT_URL": "https://erp-cu.example.com",
            "ERPNEXT_API_KEY": "erp_key_cu_1234",
            "ERPNEXT_API_SECRET": "erp_sec_cu_1234",
        },
    }))
    worker = _TienTrinhWorker(db_kn08, _WORKER_DA_NGHIEP_VU)
    try:
        b1 = worker.gui({"cmd": "erp_build_and_read", "sync": False})
        assert b1["url"] == "https://erp-cu.example.com"
        assert b1["auth"] == "token erp_key_cu_1234:erp_sec_cu_1234"

        # Tiến trình A đổi ERPNext URL + credential
        a2 = _chay_tien_trinh_ngan(db_kn08, _API_WRITER, json.dumps({
            "op": "dat_nhom",
            "cap": {
                "ERPNEXT_URL": "https://erp-moi.example.com",
                "ERPNEXT_API_KEY": "erp_key_moi_9999",
                "ERPNEXT_API_SECRET": "erp_sec_moi_9999",
            },
        }))
        assert a2["pid"] != b1["pid"]

        # Tiến trình B đồng bộ: nha_may._cong được dựng mới hoàn toàn
        b2 = worker.gui({"cmd": "erp_build_and_read", "sync": True})
        assert b2["pid"] == b1["pid"]
        assert b2["cong_id"] != b1["cong_id"]
        assert b2["url"] == "https://erp-moi.example.com"
        assert b2["auth"] == "token erp_key_moi_9999:erp_sec_moi_9999"
    finally:
        worker.dong()


def test_03_da_tien_trinh_doi_ghn_ghtk_va_xoa_cache_dia_chi(db_kn08):
    """Test 3: Đổi Token, Shop ID và môi trường GHN/GHTK; tiến trình khác gọi đúng URL/header mới và xoá cache GHN."""
    from agent import cau_hinh_dong as cd

    _chay_tien_trinh_ngan(db_kn08, _API_WRITER, json.dumps({
        "op": "dat_nhom",
        "cap": {
            "GHN_API_URL": cd.GHN_API_URLS[0],
            "GHN_TOKEN": "ghn-token-cu-11111111",
            "GHN_SHOP_ID": "111111",
            "GHTK_API_URL": cd.GHTK_API_URLS[0],
            "GHTK_TOKEN": "ghtk-token-cu-11111111",
            "GHTK_MA_DOI_TAC": "DT_CU",
        },
    }))
    worker = _TienTrinhWorker(db_kn08, _WORKER_DA_NGHIEP_VU)
    try:
        c0 = worker.gui({"cmd": "seed_shipping_cache"})
        assert c0["districts_cached"] is True and c0["wards_len"] == 1

        # Tiến trình A đổi GHN và GHTK sang Production + Token/Shop ID mới
        a2 = _chay_tien_trinh_ngan(db_kn08, _API_WRITER, json.dumps({
            "op": "dat_nhom",
            "cap": {
                "GHN_API_URL": cd.GHN_API_URLS[1],
                "GHN_TOKEN": "ghn-token-moi-22222222",
                "GHN_SHOP_ID": "222222",
                "GHTK_API_URL": cd.GHTK_API_URLS[1],
                "GHTK_TOKEN": "ghtk-token-moi-22222222",
                "GHTK_MA_DOI_TAC": "DT_MOI",
            },
        }))
        assert a2["pid"] != c0["pid"]

        # Tiến trình B tra cứu GHN -> dùng Production + Token/ShopId mới + cache địa chỉ GHN đã bị xoá
        r_ghn = worker.gui({"cmd": "shipping_track", "hang": "ghn"})
        assert r_ghn["ok"] is True
        assert r_ghn["districts_cached"] is False
        assert r_ghn["wards_len"] == 0
        assert r_ghn["captured"][0]["url"].startswith("https://online-gateway.ghn.vn/")
        assert r_ghn["captured"][0]["token"] == "ghn-token-moi-22222222"
        assert r_ghn["captured"][0]["shop_id"] == "222222"

        # Tiến trình B tra cứu GHTK -> dùng Production + Token/X-Client-Source mới
        r_ghtk = worker.gui({"cmd": "shipping_track", "hang": "ghtk"})
        assert r_ghtk["ok"] is True
        assert r_ghtk["captured"][0]["url"].startswith("https://services.giaohangtietkiem.vn/")
        assert r_ghtk["captured"][0]["token"] == "ghtk-token-moi-22222222"
        assert r_ghtk["captured"][0]["client_source"] == "DT_MOI"
    finally:
        worker.dong()


def test_04_da_tien_trinh_xoa_ghi_de_quay_ve_env_du_phong(db_kn08):
    """Test 4: Tiến trình A xoá ghi đè trong CSDL; tiến trình B đồng bộ quay về .env và không đụng khoá khác."""
    _chay_tien_trinh_ngan(db_kn08, _API_WRITER, json.dumps({
        "op": "dat_nhom",
        "cap": {
            "GHN_SHOP_ID": "555555",
            "ERPNEXT_URL": "https://erp-csdl.example.com",
            "MODEL_CHAT": "gpt-4o",
            "THONG_BAO_AI": "tat",
        },
    }))
    worker = _TienTrinhWorker(db_kn08, _WORKER_DA_NGHIEP_VU)
    try:
        b1 = worker.gui({"cmd": "sync_and_inspect"})
        assert b1["ghn_shop_id"] == "555555" and b1["ghn_shop_nguon"] == "csdl"
        assert b1["erp_url"] == "https://erp-csdl.example.com" and b1["erp_url_nguon"] == "csdl"
        assert b1["model_chat"] == "gpt-4o" and b1["model_chat_nguon"] == "csdl"

        # Tiến trình A xoá ghi đè GHN_SHOP_ID và ERPNEXT_URL
        a2 = _chay_tien_trinh_ngan(db_kn08, _API_WRITER, json.dumps({
            "op": "xoa",
            "khoa": ["GHN_SHOP_ID", "ERPNEXT_URL"],
        }))
        assert a2["pid"] != b1["pid"]

        b2 = worker.gui({"cmd": "sync_and_inspect"})
        assert set(b2["doi"]) == {"GHN_SHOP_ID", "ERPNEXT_URL"}
        assert b2["ghn_shop_id"] == "999999" and b2["ghn_shop_nguon"] == "env"
        assert b2["erp_url"] == "https://erp-env.example.com" and b2["erp_url_nguon"] == "env"
        # Khoá không liên quan giữ nguyên
        assert b2["model_chat"] == "gpt-4o" and b2["model_chat_nguon"] == "csdl"
        assert b2["thong_bao_ai"] == "tat"
    finally:
        worker.dong()


def test_05_cau_hinh_khong_doi_khong_huy_cache_va_chi_huy_dung_cache_lien_quan(db_kn08, monkeypatch):
    """Test 5: Cấu hình không đổi không huỷ bất kỳ cache nào; đổi nhóm nào chỉ huỷ cache nhóm đó."""
    from agent import cau_hinh_dong as cd, db
    from agent.config import settings
    from agent.ai_agent import llm
    from agent.erp import nha_may
    from agent.shipping import ghn

    monkeypatch.setattr(settings, "database_url", db_kn08)
    monkeypatch.setattr(settings, "credential_master_keys", MASTER_KEY)
    monkeypatch.setattr(settings, "credential_active_key_version", 1)
    monkeypatch.setattr(settings, "erp_loai", "erpnext")
    monkeypatch.setattr(settings, "erp_ma_kho", "WH-TEST-ISOLATED")
    monkeypatch.setattr(settings, "erp_pricelist", "PL-TEST-ISOLATED")

    async def chay():
        await db.init_db()
        try:
            await cd.nap()
            await cd.dat_nhom({
                "LLM_PROVIDER": "anthropic",
                "ANTHROPIC_API_KEY": "sk-ant-cache-test-1234",
                "ERPNEXT_URL": "https://erp-cache.example.com",
                "ERPNEXT_API_KEY": "erp-key-cache-1234",
                "ERPNEXT_API_SECRET": "erp-sec-cache-1234",
                "GHN_API_URL": cd.GHN_API_URLS[0],
                "GHN_SHOP_ID": "123456",
            }, sua_boi="admin")
            await cd.dong_bo()

            # Dựng đầy đủ 3 loại cache
            llm._ANTHROPIC_CACHE[("anthropic", "sk-ant-cache-test-1234")] = object()
            cong_goc = nha_may.cong()
            ghn._DISTRICTS_CACHE = [{"DistrictID": 1442}]
            ghn._WARDS_CACHE[1442] = [{"WardCode": "20101"}]

            # 1) Đồng bộ lại khi không có gì đổi -> KHÔNG huỷ cache nào
            doi_0 = await cd.dong_bo()
            assert doi_0 == set()
            assert len(llm._ANTHROPIC_CACHE) == 1
            assert nha_may._cong is cong_goc
            assert ghn._DISTRICTS_CACHE is not None and len(ghn._WARDS_CACHE) == 1

            # 2) Tiến trình ngoài đổi GHN_SHOP_ID (không đổi GHN_API_URL/ERP/AI) -> KHÔNG huỷ bất kỳ cache nào
            _chay_tien_trinh_ngan(db_kn08, _API_WRITER, json.dumps({
                "op": "dat_nhom", "cap": {"GHN_SHOP_ID": "654321"},
            }))
            doi_1 = await cd.dong_bo()
            assert doi_1 == {"GHN_SHOP_ID"}
            assert len(llm._ANTHROPIC_CACHE) == 1
            assert nha_may._cong is cong_goc
            assert ghn._DISTRICTS_CACHE is not None and len(ghn._WARDS_CACHE) == 1

            # 3) Tiến trình ngoài đổi ERPNEXT_URL -> CHỈ huỷ nha_may._cong, giữ nguyên AI & GHN cache
            _chay_tien_trinh_ngan(db_kn08, _API_WRITER, json.dumps({
                "op": "dat_nhom", "cap": {"ERPNEXT_URL": "https://erp-cache-2.example.com"},
            }))
            doi_2 = await cd.dong_bo()
            assert doi_2 == {"ERPNEXT_URL"}
            assert nha_may._cong is None
            assert len(llm._ANTHROPIC_CACHE) == 1
            assert ghn._DISTRICTS_CACHE is not None and len(ghn._WARDS_CACHE) == 1
        finally:
            llm.xoa_cache_client()
            nha_may.dat_lai()
            ghn.xoa_cache_dia_chi()
            await db.close_db()

    asyncio.run(chay())


def test_06_loi_doc_va_giai_ma_csdl_khong_fallback_sai_ve_env(db_kn08, monkeypatch):
    """Test 6: Lỗi giải mã hoặc lỗi đọc CSDL chặn hỏng-đóng, không âm thầm dùng .env; nhóm khác không bị ảnh hưởng."""
    from agent import cau_hinh_dong as cd, db, suc_khoe
    from agent.api.integrations import ket_noi_tich_hop as api_kn
    from agent.config import settings

    _chay_tien_trinh_ngan(db_kn08, _API_WRITER, json.dumps({
        "op": "dat_nhom",
        "cap": {
            "LLM_PROVIDER": "gemini_api",
            "GEMINI_API_KEY": "AIzaSyDB_VALID_111111111",
            "ERPNEXT_URL": "https://erp-valid.example.com",
            "ERPNEXT_API_KEY": "erp-key-valid-1111",
            "ERPNEXT_API_SECRET": "erp-sec-valid-1111",
        },
    }))
    # Làm hỏng bản mã của GEMINI_API_KEY ngay trong PostgreSQL
    _chay_tien_trinh_ngan(db_kn08, _API_WRITER, json.dumps({
        "op": "lam_hong_ban_ma", "khoa": "GEMINI_API_KEY",
    }))

    # 6a) Kiểm tra đa tiến trình: Worker đồng bộ nhóm model phải báo lỗi (không fallback .env),
    # trong khi nhóm erp không bị ảnh hưởng
    worker = _TienTrinhWorker(db_kn08, _WORKER_DA_NGHIEP_VU)
    try:
        r_model = worker.gui({"cmd": "sync_and_inspect", "nhom": "model", "nem_loi": True})
        assert r_model["err"] is not None and "GEMINI_API_KEY" in r_model["err"]

        r_erp = worker.gui({"cmd": "sync_and_inspect", "nhom": "erp", "nem_loi": True})
        assert r_erp["err"] is None
        assert r_erp["erp_url"] == "https://erp-valid.example.com"
    finally:
        worker.dong()

    # 6b) Trong API & suc_khoe: không gọi model bằng .env khi bản mã CSDL hỏng;
    # và khi lỗi đọc bảng CSDL xảy ra, dong_bo() ném LoiDocCauHinhCSDL thay vì xoá RAM / fallback .env
    monkeypatch.setattr(settings, "database_url", db_kn08)
    monkeypatch.setattr(settings, "credential_master_keys", MASTER_KEY)
    monkeypatch.setattr(settings, "credential_active_key_version", 1)
    monkeypatch.setattr(settings, "gemini_api_key", "AIzaSyENV_KHONG_DUOC_DUNG_999")

    da_goi_llm = []

    async def cam_goi_llm(**kw):
        da_goi_llm.append(kw)
        return True, "xanh gia", 1

    monkeypatch.setattr(api_kn.llm, "kiem_khoa", cam_goi_llm)

    async def chay():
        await db.init_db()
        try:
            await cd.dong_bo(nem_loi=False)
            ok, chi_tiet, _ = await api_kn.kiem_dich_vu("ai", {})
            assert ok is False and "giải mã" in chi_tiet.lower()
            assert da_goi_llm == []

            muc_model = await suc_khoe._kiem_model()
            assert muc_model["trang_thai"] == suc_khoe.HONG
            assert da_goi_llm == []

            # Lỗi đọc bảng CSDL (mất kết nối) -> ném LoiDocCauHinhCSDL, giữ RAM hiện tại không fallback .env
            class _KhoMatKetNoi:
                async def doc_tat_ca(self):
                    raise OSError("connection dropped")

            monkeypatch.setattr(cd, "_kho", _KhoMatKetNoi())
            with pytest.raises(cd.LoiDocCauHinhCSDL):
                await cd.dong_bo(nhom="erp")
            assert cd.loi_nap_csdl() is not None
            assert cd.lay("ERPNEXT_URL") == "https://erp-valid.example.com"
        finally:
            await db.close_db()

    asyncio.run(chay())


def test_07_da_tien_trinh_bi_mat_moi_va_bi_mat_cu_in_flight_deu_bi_che_trong_log(db_kn08):
    """Test 7: Sau khi tiến trình A đổi bí mật, tiến trình B che CẢ bí mật mới lẫn bí mật cũ còn in-flight."""
    bi_mat_cu = "AIzaSyOLD_INFLIGHT_SECRET_1111"
    bi_mat_moi = "AIzaSyNEW_SYNCED_SECRET_2222"

    _chay_tien_trinh_ngan(db_kn08, _API_WRITER, json.dumps({
        "op": "dat_nhom", "cap": {"GEMINI_API_KEY": bi_mat_cu},
    }))
    worker = _TienTrinhWorker(db_kn08, _WORKER_DA_NGHIEP_VU)
    try:
        # Đợi Worker hoàn tất nap() bản bí mật cũ trước khi Tiến trình A ghi đè
        truoc = worker.gui({
            "cmd": "check_log_masking",
            "secrets": {"cu": bi_mat_cu},
        })
        assert truoc["masking"]["cu"]["leaked"] is False

        # Tiến trình A đổi sang bí mật mới
        _chay_tien_trinh_ngan(db_kn08, _API_WRITER, json.dumps({
            "op": "dat_nhom", "cap": {"GEMINI_API_KEY": bi_mat_moi},
        }))
        kq = worker.gui({
            "cmd": "check_log_masking",
            "secrets": {"cu": bi_mat_cu, "moi": bi_mat_moi},
        })
        assert kq["masking"]["moi"]["leaked"] is False
        assert kq["masking"]["moi"]["masked"] is True
        assert kq["masking"]["cu"]["leaked"] is False
        assert kq["masking"]["cu"]["masked"] is True
    finally:
        worker.dong()


def test_08_khong_anh_huong_nghiep_vu_dang_chay_va_cau_hinh_khong_lien_quan(db_kn08, monkeypatch):
    """Test 8: Lời gọi GHN đang chạy dở không bị trộn URL cũ với Token mới; client ERP đang giữ hoàn tất sạch."""
    from agent import cau_hinh_dong as cd, db
    from agent.config import settings
    from agent.erp import nha_may
    from agent.shipping import ghn
    from agent.shipping.models import CreateWaybillRequest, ShippingItem

    monkeypatch.setattr(settings, "database_url", db_kn08)
    monkeypatch.setattr(settings, "credential_master_keys", MASTER_KEY)
    monkeypatch.setattr(settings, "credential_active_key_version", 1)
    monkeypatch.setattr(settings, "erp_loai", "erpnext")
    monkeypatch.setattr(settings, "erp_ma_kho", "WH-TEST-ISOLATED")
    monkeypatch.setattr(settings, "erp_pricelist", "PL-TEST-ISOLATED")

    async def chay():
        await db.init_db()
        try:
            await cd.nap()
            await cd.dat_nhom({
                "GHN_API_URL": cd.GHN_API_URLS[0],
                "GHN_TOKEN": "ghn-inflight-cu-111111",
                "GHN_SHOP_ID": "111000",
                "ERPNEXT_URL": "https://erp-inflight-cu.example.com",
                "ERPNEXT_API_KEY": "erp-key-cu-1111",
                "ERPNEXT_API_SECRET": "erp-sec-cu-1111",
                "SLA_KHI_TRE": "bao_va_nang_uu_tien",
            }, sua_boi="admin")
            await cd.dong_bo()
            ghn.xoa_cache_dia_chi()

            # Giữ tham chiếu cổng ERP đang xử lý in-flight
            cong_dang_chay = nha_may.cong()

            prov = ghn.GHNShippingProvider()
            requests_seen: list[dict[str, str]] = []
            entered_master = asyncio.Event()
            resume_master = asyncio.Event()

            orig_client = httpx.AsyncClient

            async def handler(request: httpx.Request) -> httpx.Response:
                url = str(request.url)
                requests_seen.append({
                    "url": url,
                    "token": request.headers.get("token", ""),
                    "shop_id": request.headers.get("shopid", ""),
                })
                if "master-data/district" in url:
                    entered_master.set()
                    await resume_master.wait()
                    return httpx.Response(200, json={
                        "code": 200,
                        "data": [{"DistrictID": 1442, "DistrictName": "Quận 1"}],
                    })
                if "master-data/ward" in url:
                    return httpx.Response(200, json={
                        "code": 200,
                        "data": [{"WardCode": "20101", "WardName": "Phường Bến Nghé"}],
                    })
                return httpx.Response(200, json={
                    "code": 200,
                    "data": {"order_code": "GHN_INFLIGHT_OK", "total_fee": 25000},
                })

            class MockClient(orig_client):
                def __init__(self, **kw):
                    super().__init__(transport=httpx.MockTransport(handler), **kw)

            monkeypatch.setattr(ghn.httpx, "AsyncClient", MockClient)

            req = CreateWaybillRequest(
                ma_don="DH-INFLIGHT-1",
                khach_ten="Lan",
                khach_sdt="0912345678",
                khach_dia_chi="12 Lê Lợi, Phường Bến Nghé, Quận 1, TP HCM",
                items=[ShippingItem(ma="SP1", ten="Serum", so_luong=1, don_gia=200000, khoi_luong_gram=300)],
                tong_tien=200000,
                thu_ho_cod=200000,
                tong_khoi_luong_gram=300,
            )

            # Bắt đầu tạo vận đơn GHN in-flight
            task = asyncio.create_task(prov.tao_van_don(req))
            await entered_master.wait()

            # Trong lúc tạo vận đơn đang chờ HTTP, tiến trình khác đổi sang Production + ERP mới
            _chay_tien_trinh_ngan(db_kn08, _API_WRITER, json.dumps({
                "op": "dat_nhom",
                "cap": {
                    "GHN_API_URL": cd.GHN_API_URLS[1],
                    "GHN_TOKEN": "ghn-inflight-moi-222222",
                    "GHN_SHOP_ID": "222000",
                    "ERPNEXT_URL": "https://erp-inflight-moi.example.com",
                },
            }))
            await cd.dong_bo()

            # Cho lời gọi in-flight tiếp tục hoàn tất
            resume_master.set()
            kq = await task
            assert kq.ok is True and kq.ma_van_don == "GHN_INFLIGHT_OK"

            # MỌI request của lời gọi in-flight phải nhất quán dùng Sandbox + Token/ShopId CŨ
            assert len(requests_seen) == 3
            for r in requests_seen:
                assert "dev-online-gateway.ghn.vn" in r["url"]
                assert r["token"] == "ghn-inflight-cu-111111"
            assert requests_seen[-1]["shop_id"] == "111000"

            # Cache địa chỉ không bị dữ liệu Sandbox in-flight ghi đè ngược sau khi đã sang Production
            assert ghn._DISTRICTS_CACHE is None
            assert ghn._WARDS_CACHE == {}

            # Cổng ERP in-flight vẫn giữ nguyên cấu hình cũ để kết thúc sạch; lượt mới dựng cổng mới
            assert getattr(cong_dang_chay.nguon, "_goc", "") == "https://erp-inflight-cu.example.com"
            cong_moi = nha_may.cong()
            assert cong_moi is not cong_dang_chay
            assert getattr(cong_moi.nguon, "_goc", "") == "https://erp-inflight-moi.example.com"

            # Cấu hình không liên quan (SLA_KHI_TRE) vẫn giữ nguyên
            assert cd.lay("SLA_KHI_TRE") == "bao_va_nang_uu_tien"
        finally:
            nha_may.dat_lai()
            ghn.xoa_cache_dia_chi()
            await db.close_db()

    asyncio.run(chay())


def test_09_da_tien_trinh_dong_bo_cau_hinh_nen_tang_kn02_2(db_kn08):
    """Test 9 (KN-02.2): Tiến trình API lưu cấu hình nền tảng (PUBLIC_BASE_URL, Meta, Zalo OA);
    Worker tự đồng bộ ngay giá trị mới, hủy cache legacy, và che cả bí mật cũ lẫn mới trong log."""
    a1 = _chay_tien_trinh_ngan(db_kn08, _API_WRITER, json.dumps({
        "op": "dat_nhom",
        "cap": {
            "PUBLIC_BASE_URL": "https://cu-kn022.blanica.vn",
            "META_APP_ID": "meta_id_cu_1001",
            "META_APP_SECRET": "meta_secret_cu_kn022_11111",
            "ZALO_OA_APP_ID": "zalo_id_cu_2001",
            "ZALO_OA_SECRET_KEY": "zalo_secret_cu_kn022_22222",
        },
    }))
    worker = _TienTrinhWorker(db_kn08, _WORKER_DA_NGHIEP_VU)
    try:
        b1 = worker.gui({"cmd": "platform_check", "seed_legacy_cache": True})
        assert b1["pid"] != a1["pid"]
        assert b1["public_base_url"] == "https://cu-kn022.blanica.vn"
        assert b1["url_webhook_meta"] == "https://cu-kn022.blanica.vn/webhook/native/meta"
        assert b1["meta_app_id"] == "meta_id_cu_1001"
        assert b1["zalo_app_id"] == "zalo_id_cu_2001"
        assert b1["webhook_meta_ready"] is True
        assert b1["legacy_cache_len"] == 1

        # Tiến trình API xoay bí mật & đổi PUBLIC_BASE_URL
        a2 = _chay_tien_trinh_ngan(db_kn08, _API_WRITER, json.dumps({
            "op": "dat_nhom",
            "cap": {
                "PUBLIC_BASE_URL": "https://moi-kn022.blanica.vn",
                "META_APP_SECRET": "meta_secret_moi_kn022_99999",
                "ZALO_OA_SECRET_KEY": "zalo_secret_moi_kn022_88888",
            },
        }))
        assert a2["pid"] != b1["pid"]

        # Worker đồng bộ không cần khởi động lại: nhận URL mới, hủy cache legacy, che cả secret cũ & mới
        b2 = worker.gui({"cmd": "platform_check"})
        assert b2["pid"] == b1["pid"]
        assert b2["public_base_url"] == "https://moi-kn022.blanica.vn"
        assert b2["url_webhook_meta"] == "https://moi-kn022.blanica.vn/webhook/native/meta"
        assert b2["legacy_cache_len"] == 0

        mask = worker.gui({
            "cmd": "check_log_masking",
            "secrets": {
                "meta_cu": "meta_secret_cu_kn022_11111",
                "meta_moi": "meta_secret_moi_kn022_99999",
                "zalo_cu": "zalo_secret_cu_kn022_22222",
                "zalo_moi": "zalo_secret_moi_kn022_88888",
            },
        })
        for tag, info in mask["masking"].items():
            assert info["leaked"] is False and info["masked"] is True, (tag, info)
    finally:
        worker.dong()


def test_10_da_tien_trinh_dong_bo_shipping_provider_kn05_1(db_kn08):
    """Test 10 (KN-05.1): Tiến trình API đổi SHIPPING_PROVIDER (ghn -> ghtk -> none);
    tiến trình Worker tự đồng bộ tức thì và 'none' KHÔNG fallback về .env ('ghn')."""
    a1 = _chay_tien_trinh_ngan(db_kn08, _API_WRITER, json.dumps({
        "op": "dat_nhom",
        "cap": {
            "SHIPPING_PROVIDER": "ghn",
            "GHN_API_URL": "https://online-gateway.ghn.vn/shiip/public-api/v2",
            "GHN_TOKEN": "ghn-prod-kn051-1111",
            "GHN_SHOP_ID": "555111",
            "GHTK_API_URL": "https://services.giaohangtietkiem.vn",
            "GHTK_TOKEN": "ghtk-prod-kn051-2222",
            "GHTK_KHO_ID": "KHO-KN051",
        },
    }))
    worker = _TienTrinhWorker(db_kn08, _WORKER_DA_NGHIEP_VU)
    try:
        b1 = worker.gui({"cmd": "shipping_provider_check"})
        assert b1["pid"] != a1["pid"]
        assert b1["dang_su_dung"] == "ghn" and b1["nguon"] == "csdl"
        assert "555111" in b1["tai_khoan"]

        # Tiến trình API chuyển sang GHTK
        _chay_tien_trinh_ngan(db_kn08, _API_WRITER, json.dumps({
            "op": "dat_nhom",
            "cap": {"SHIPPING_PROVIDER": "ghtk"},
        }))
        b2 = worker.gui({"cmd": "shipping_provider_check"})
        assert b2["pid"] == b1["pid"]
        assert b2["dang_su_dung"] == "ghtk" and b2["van_tay"] != b1["van_tay"]
        assert "KHO-KN051" in b2["tai_khoan"]

        # Tiến trình API ngừng sử dụng ('none') — dù settings.shipping_provider=.env là 'ghn'
        _chay_tien_trinh_ngan(db_kn08, _API_WRITER, json.dumps({
            "op": "dat_nhom",
            "cap": {"SHIPPING_PROVIDER": "none"},
        }))
        b3 = worker.gui({"cmd": "shipping_provider_check"})
        assert b3["pid"] == b1["pid"]
        assert b3["hien_hanh"] == "none" and b3["dang_su_dung"] is None
        assert b3["nguon"] == "csdl"
    finally:
        worker.dong()
