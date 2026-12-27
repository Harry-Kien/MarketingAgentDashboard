"""
Kết nối & Tích hợp: trạng thái kết nối, kiểm không lưu, không lộ bí mật,
thông báo minh bạch AI sửa được mà vẫn giữ lời hứa, MODEL_CHAT có hiệu lực.

Không cần Postgres: kho cấu hình giả trong bộ nhớ, mọi phép kiểm mạng bị vá.
Phần cần CSDL thật ở `test_ket_noi_tich_hop_pg.py`.
"""
from __future__ import annotations

import asyncio
from pathlib import Path
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from agent import cau_hinh_dong as cd
from agent import ket_noi_tich_hop as kn
from agent.api.integrations import ket_noi_tich_hop as api_kn
from agent.api.routes import nguoi_da_dang_nhap
from agent.security.credential_vault import CredentialVault
from tests.conftest import nguoi_thu


from tests.node_tam import chay_node as _chay_node  # noqa: E402

ROOT = Path(__file__).resolve().parents[3]
_SAU_KHI_DOI_THAT = cd._sau_khi_doi


class _KhoGia:
    def __init__(self):
        self.dong: dict[str, dict] = {}

    async def doc_tat_ca(self):
        return [dict(khoa=k, **v) for k, v in self.dong.items()]

    async def ghi(self, khoa, sealed, sua_boi):
        self.dong[khoa] = dict(key_version=sealed.key_version, nonce=sealed.nonce,
                               ciphertext=sealed.ciphertext, sua_boi=sua_boi, sua_luc=None,
                               kiem_luc=None, kiem_ket_qua=None)

    async def xoa(self, khoa):
        self.dong.pop(khoa, None)

    async def ghi_kiem(self, khoa, ket_qua):
        pass


@pytest.fixture
def kho(monkeypatch):
    k = _KhoGia()
    monkeypatch.setattr(cd, "_kho", k)
    monkeypatch.setattr(cd, "_vault",
                        lambda: CredentialVault({1: bytes.fromhex("05" * 32)}, active_version=1))

    async def log_event(kind, **kw):
        pass

    monkeypatch.setattr(cd.db, "log_event", log_event)
    monkeypatch.setattr(cd, "_sau_khi_doi", lambda khoa: None)
    lich_su: list[dict] = []

    async def ghi_lich_su(**kw):
        lich_su.append(kw)

    monkeypatch.setattr("agent.lich_su_ket_noi.ghi_lich_su", ghi_lich_su)
    monkeypatch.setattr(kn, "ghi_lich_su", ghi_lich_su)
    cd._gia_tri.clear()
    cd._meta.clear()
    k.lich_su = lich_su
    yield k
    cd._gia_tri.clear()
    cd._meta.clear()


@pytest.fixture
def so_kiem(monkeypatch):
    """Sổ kết quả kiểm trong bộ nhớ thay cho bảng ket_noi_kiem_tra."""
    so: dict[str, dict] = {}

    async def doc():
        return dict(so)

    async def ghi(ma, *, ok, chi_tiet, ms, van_tay, boi):
        so[ma] = {"ok": ok, "chi_tiet": chi_tiet, "ms": ms, "dau_van_tay": van_tay,
                  "kiem_boi": boi, "kiem_luc": None}

    monkeypatch.setattr(kn, "doc_ket_qua_kiem", doc)
    monkeypatch.setattr(kn, "ghi_ket_qua_kiem", ghi)
    return so


def _app(*quyen):
    app = FastAPI()
    app.include_router(api_kn.router)
    app.dependency_overrides[nguoi_da_dang_nhap] = lambda: nguoi_thu(*quyen, ten="qt", id=uuid4())
    return TestClient(app)


# ------------------------------------------------------------------ trạng thái

def test_bon_trang_thai_va_doi_khoa_thi_ve_chua_kiem_tra(kho, monkeypatch):
    """Đổi token SAU lần kiểm xanh thì không được giữ màu xanh (xanh giả)."""
    asyncio.run(cd.dat("GHN_TOKEN", "t" * 20, sua_boi="qt"))
    asyncio.run(cd.dat("GHN_SHOP_ID", "12345", sua_boi="qt"))
    assert kn.trang_thai("ghn", None) == kn.CHUA_KIEM_TRA
    kiem = {"ok": True, "dau_van_tay": kn.dau_van_tay("ghn")}
    assert kn.trang_thai("ghn", kiem) == kn.THANH_CONG
    assert kn.trang_thai("ghn", {**kiem, "ok": False}) == kn.LOI
    asyncio.run(cd.dat("GHN_TOKEN", "u" * 20, sua_boi="qt"))
    assert kn.trang_thai("ghn", kiem) == kn.CHUA_KIEM_TRA


def test_chua_cau_hinh_khi_thieu_truong_bat_buoc(kho, monkeypatch):
    monkeypatch.setattr(kn.settings, "ghn_token", "")
    monkeypatch.setattr(kn.settings, "ghn_shop_id", "")
    assert kn.trang_thai("ghn", {"ok": True, "dau_van_tay": kn.dau_van_tay("ghn")}) == kn.CHUA_CAU_HINH
    assert set(kn.thieu("ghn")) == {"GHN_TOKEN", "GHN_SHOP_ID"}


def test_doi_env_lien_quan_cung_lam_cu_ket_qua_kiem(kho, monkeypatch):
    """Sửa `.env` bằng tay (URL máy chủ GHN) cũng phải làm cũ lần kiểm."""
    truoc = kn.dau_van_tay("ghn")
    monkeypatch.setattr(kn.settings, "ghn_api_url", "https://online-gateway.ghn.vn/x")
    assert kn.dau_van_tay("ghn") != truoc


def test_moi_khoa_dich_vu_deu_co_trong_danh_muc():
    for d in kn.DICH_VU.values():
        for k in d.khoa:
            assert k in cd.DANH_MUC, (d.ma, k)


# ------------------------------------------------------------------ API

def test_xem_cung_can_quyen_sua_cau_hinh(kho, so_kiem):
    """Chủ dự án: chỉ quản trị viên mới XEM hoặc đổi cấu hình kết nối."""
    c = _app("cau_hinh.doc")
    for duong in ("/api/ket-noi", "/api/ket-noi/ai", "/api/ket-noi/lich-su",
                  "/api/ket-noi/webhook?dich_vu=ghn"):
        assert c.get(duong).status_code == 403, duong
    assert c.put("/api/ket-noi/dich-vu/ghn", json={"gia_tri": {}}).status_code == 403
    assert c.post("/api/ket-noi/dich-vu/ghn/kiem-tra", json={}).status_code == 403


def test_tong_quan_khong_lo_bi_mat(kho, so_kiem, monkeypatch):
    async def khong_co_kenh():
        return []

    async def thong_ke(_ds):
        return {}

    monkeypatch.setattr(api_kn, "plugin_kenh", khong_co_kenh)
    monkeypatch.setattr(kn, "thong_ke_webhook", thong_ke)
    monkeypatch.setattr(kn.settings, "shipping_webhook_secret", "WHSECRET-rat-dai-0099")
    c = _app("cau_hinh.sua")
    for k, v in (("GHN_TOKEN", "GHN-BIMAT-abcd"), ("ERPNEXT_API_SECRET", "ERP-BIMAT-wxyz"),
                 ("GHTK_TOKEN", "GHTK-BIMAT-1234")):
        asyncio.run(cd.dat(k, v, sua_boi="qt"))
    r = c.get("/api/ket-noi")
    assert r.status_code == 200
    for bi_mat in ("GHN-BIMAT-abcd", "ERP-BIMAT-wxyz", "GHTK-BIMAT-1234", "WHSECRET-rat-dai-0099"):
        assert bi_mat not in r.text, bi_mat
    ghn = next(d for d in r.json()["dich_vu"] if d["ma"] == "ghn")
    assert ghn["webhook"]["url"].endswith("/webhook/shipping/ghn?token=···0099")
    assert next(t for t in ghn["truong"] if t["khoa"] == "GHN_TOKEN")["hien"] == "···abcd"


def test_luu_tu_choi_truong_cua_dich_vu_khac(kho, so_kiem):
    c = _app("cau_hinh.sua")
    r = c.put("/api/ket-noi/dich-vu/ghn", json={"gia_tri": {"ERPNEXT_API_KEY": "x" * 20}})
    assert r.status_code == 422
    assert cd._gia_tri == {}


def test_luu_bo_qua_o_trong_va_bao_tung_truong_hong(kho, so_kiem):
    c = _app("cau_hinh.sua")
    r = c.put("/api/ket-noi/dich-vu/ai", json={"gia_tri": {
        "GEMINI_API_KEY": "", "MODEL_CHAT": "gpt-4o", "MODEL_HARD": "khong-co-model"}})
    assert r.status_code == 200
    assert r.json()["da_luu"] == ["MODEL_CHAT"]
    assert [h["khoa"] for h in r.json()["hong"]] == ["MODEL_HARD"]
    assert "GEMINI_API_KEY" not in cd._gia_tri


def test_kiem_bang_gia_tri_dang_luu_thi_ghi_trang_thai(kho, so_kiem, monkeypatch):
    goi = {}

    async def kiem(ma, ghi_de):
        goi.update(ma=ma, ghi_de=ghi_de)
        return False, "GHN từ chối token", 33

    monkeypatch.setattr(api_kn, "kiem_dich_vu", kiem)
    asyncio.run(cd.dat("GHN_TOKEN", "t" * 20, sua_boi="qt"))
    asyncio.run(cd.dat("GHN_SHOP_ID", "777", sua_boi="qt"))
    r = _app("cau_hinh.sua").post("/api/ket-noi/dich-vu/ghn/kiem-tra", json={"gia_tri": {}})
    assert r.json()["da_ghi"] is True and r.json()["trang_thai"] == kn.LOI
    assert so_kiem["ghn"]["dau_van_tay"] == kn.dau_van_tay("ghn")
    assert so_kiem["ghn"]["kiem_boi"] == "qt"


def test_kiem_bang_gia_tri_vua_go_thi_khong_ghi(kho, so_kiem, monkeypatch):
    """Dán khoá KHÁC vào ô rồi thấy xanh — không được đóng dấu xanh cho khoá đang lưu."""
    nhan = {}

    async def kiem(ma, ghi_de):
        nhan.update(ghi_de)
        return True, "ok", 5

    monkeypatch.setattr(api_kn, "kiem_dich_vu", kiem)
    asyncio.run(cd.dat("GHN_TOKEN", "t" * 20, sua_boi="qt"))
    r = _app("cau_hinh.sua").post("/api/ket-noi/dich-vu/ghn/kiem-tra",
                                  json={"gia_tri": {"GHN_TOKEN": "CHUA-LUU-" + "z" * 12}})
    assert r.json()["ok"] is True and r.json()["da_ghi"] is False
    assert nhan["GHN_TOKEN"].startswith("CHUA-LUU-")
    assert so_kiem == {}
    assert "CHUA-LUU" not in cd.lay("GHN_TOKEN"), "kiểm tra không được lưu gì"


def test_kiem_ghn_va_ghtk_goi_dung_ham_chi_doc_va_che_token(kho, monkeypatch):
    token = "GHN-TOKEN-bi-mat-0001"

    async def ghn_kiem(*, token, shop_id, **kw):
        return False, f"401 token {token} sai", 9

    monkeypatch.setattr(api_kn.ghn, "kiem_ket_noi", ghn_kiem)
    ok, ct, _ = asyncio.run(api_kn.kiem_dich_vu("ghn", {"GHN_TOKEN": token, "GHN_SHOP_ID": "1"}))
    assert not ok and token not in ct

    async def ghtk_kiem(*, token, ma_doi_tac="", **kw):
        return True, "ok", 3

    monkeypatch.setattr(api_kn.ghtk, "kiem_ket_noi", ghtk_kiem)
    assert asyncio.run(api_kn.kiem_dich_vu("ghtk", {"GHTK_TOKEN": "x" * 20}))[0] is True


def test_kiem_ai_dung_model_chat_va_endpoint_vua_go(kho, monkeypatch):
    nhan = {}

    async def kiem_khoa(**kw):
        nhan.update(kw)
        return True, "ok", 1

    monkeypatch.setattr(api_kn.llm, "kiem_khoa", kiem_khoa)
    asyncio.run(api_kn.kiem_dich_vu("ai", {
        "LLM_PROVIDER": "openai", "OPENAI_API_KEY": "sk-" + "a" * 20,
        "OPENAI_BASE_URL": "https://proxy.vi-du.vn/v1", "MODEL_CHAT": "gpt-4o"}))
    assert nhan["model"] == "gpt-4o"           # model khách thật sự gặp, không phải model rẻ
    assert nhan["base_url"] == "https://proxy.vi-du.vn/v1"
    assert nhan["provider_name"] == "openai"


def test_kiem_erpnext_bao_ro_401(kho, monkeypatch):
    import httpx

    def xu_ly(req):
        return httpx.Response(401, json={"exc": "AuthenticationError"})

    goc = httpx.AsyncClient

    class _Client(goc):
        def __init__(self, **kw):
            super().__init__(transport=httpx.MockTransport(xu_ly), **kw)

    monkeypatch.setattr(api_kn.httpx, "AsyncClient", _Client)
    ok, ct, _ = asyncio.run(api_kn.kiem_dich_vu("erpnext", {
        "ERPNEXT_URL": "http://erp.vi-du", "ERPNEXT_API_KEY": "k" * 10, "ERPNEXT_API_SECRET": "s" * 10}))
    assert not ok and "401" in ct and "s" * 10 not in ct


def test_ai_chi_khai_nha_cung_cap_llm_that_su_goi_duoc():
    """Không hứa nhà cung cấp mà `llm.complete` không có nhánh gọi."""
    ma = {n["ma"] for n in api_kn.NHA_CUNG_CAP_AI}
    assert ma == set(cd.PROVIDER_HOP_LE)
    nguon = (ROOT / 'agent/ai_agent/llm.py').read_text(encoding="utf-8")
    for m in ma:
        assert f'"{m}"' in nguon[nguon.index("async def complete("):], m
    # Chỉ OpenAI có đường đổi endpoint trong mã.
    assert {n["ma"] for n in api_kn.NHA_CUNG_CAP_AI if n["endpoint"]} == {"openai"}


def test_canh_bao_model_khac_ho_nha_cung_cap(kho):
    asyncio.run(cd.dat("LLM_PROVIDER", "gemini_api", sua_boi="qt"))
    asyncio.run(cd.dat("MODEL_CHAT", "gpt-4o", sua_boi="qt"))
    asyncio.run(cd.dat("MODEL_CHEAP", "gemini-2.5-flash-lite", sua_boi="qt"))
    cb = api_kn.canh_bao_ai()
    assert len(cb) == 1 and "MODEL_CHAT" in cb[0]


def test_lich_su_ghi_ten_truong_khong_ghi_gia_tri(kho):
    asyncio.run(cd.dat("GHTK_TOKEN", "GHTK-gia-tri-bi-mat", sua_boi="lan"))
    asyncio.run(cd.xoa("GHTK_TOKEN", sua_boi="lan"))
    assert [(x["dich_vu"], x["truong"], x["hanh_dong"], x["bi_mat"], x["sua_boi"])
            for x in kho.lich_su] == [("ghtk", "GHTK_TOKEN", "dat", True, "lan"),
                                      ("ghtk", "GHTK_TOKEN", "xoa", True, "lan")]
    assert "GHTK-gia-tri-bi-mat" not in repr(kho.lich_su)


def test_ghi_lich_su_khong_co_tham_so_gia_tri():
    """Chữ ký hàm không có chỗ cho giá trị — nên không có chỗ để lỡ ghi."""
    import inspect

    tham_so = set(inspect.signature(kn.ghi_lich_su.__wrapped__ if hasattr(
        kn.ghi_lich_su, "__wrapped__") else kn.ghi_lich_su).parameters)
    assert not tham_so & {"gia_tri", "value", "gia_tri_cu", "gia_tri_moi"}
    sql = (ROOT / "agent" / "migrations" / "versions" / "0057_ket_noi_tich_hop.sql").read_text(
        encoding="utf-8")
    bang = sql[sql.index("CREATE TABLE IF NOT EXISTS lich_su_ket_noi"):]
    bang = bang[:bang.index(");")]
    assert "gia_tri" not in bang


# ------------------------------------------------------------------ webhook

@pytest.mark.parametrize("duong,ky_vong", [
    ("/webhook/shipping/ghn", ("ghn", None)),
    ("/webhook/shipping/ghtk", ("ghtk", None)),
    ("/webhook/shipping/abc", ("khac", None)),
    ("/webhook/native/meta", ("meta", None)),
    ("/webhook/native/zalo-oa/00000000-0000-0000-0000-00000000000a",
     ("zalo_oa", "00000000-0000-0000-0000-00000000000a")),
    ("/webhook/native/zalo-personal/rac", ("zalo_personal", None)),
    ("/webhook/messenger", ("messenger", None)),
    ("/webhook/chatwoot", ("khac", None)),
    ("/webhook/zalocrm", ("khac", None)),
    ("/webhook", ("khac", None)),
])
def test_phan_loai_webhook(duong, ky_vong):
    dv, tk = kn.phan_loai_webhook(duong)
    assert (dv, str(tk) if tk else None) == ky_vong


def test_middleware_ghi_webhook_bi_tu_choi_va_khong_ghi_token(monkeypatch):
    """
    Trên app THẬT: webhook vận chuyển sai bí mật bị 401 — và lần gọi ấy phải
    vào sổ, kèm lý do đọc được, đường dẫn KHÔNG mang `?token=`.
    """
    from agent import main

    ghi: list[dict] = []

    async def ghi_webhook_nhan(**kw):
        ghi.append(kw)

    monkeypatch.setattr(kn, "ghi_webhook_nhan", ghi_webhook_nhan)
    monkeypatch.setattr(main.settings, "shipping_webhook_secret", "dung-" + "x" * 30)
    c = TestClient(main.app)
    r = c.post("/webhook/shipping/ghn?token=SAI-BI-MAT-123", json={"OrderCode": "A1"})
    assert r.status_code == 401
    assert r.json()["ok"] is False                # thân phản hồi giữ nguyên cho hãng
    assert len(ghi) == 1
    assert ghi[0]["ma_http"] == 401 and ghi[0]["duong"] == "/webhook/shipping/ghn"
    assert "không đúng" in (ghi[0]["loi"] or "")
    assert "SAI-BI-MAT" not in repr(ghi)

    r = c.post("/webhook/shipping/abc", json={})
    assert r.status_code == 404 and "không có" in (ghi[-1]["loi"] or "")


def test_middleware_bo_qua_duong_khong_phai_webhook(monkeypatch):
    from agent import main

    ghi = []

    async def ghi_webhook_nhan(**kw):
        ghi.append(kw)

    monkeypatch.setattr(kn, "ghi_webhook_nhan", ghi_webhook_nhan)
    TestClient(main.app).get("/healthz")
    assert ghi == []


# ------------------------------------------------------------------ thông báo AI

def test_noi_dung_mac_dinh_hop_le():
    from agent.config import Settings
    from agent.omnichannel.automation import thong_bao_ai as tb

    assert tb.kiem_noi_dung(Settings.model_fields["tin_thong_bao_ai"].default) == ""


@pytest.mark.parametrize("cau,loi", [
    ('Dạ em là trợ lý của {ten}. Nhắn "gặp nhân viên" nha. Ảnh da là dữ liệu nhạy cảm.', "AI"),
    ('Dạ ai cũng được hỗ trợ ạ. Nhắn "gặp nhân viên" nha. Ảnh da là dữ liệu nhạy cảm.', "AI"),
    # "cần hỗ trợ" mã KHÔNG nhận ra: khách làm đúng hướng dẫn vẫn nói với máy.
    ('Em là trợ lý AI. Nhắn "cần hỗ trợ" nha. Dữ liệu da là nhạy cảm.', "ngoặc kép"),
    ("Em là trợ lý AI. Muốn gặp nhân viên thì cứ nói. Dữ liệu da là nhạy cảm.", "ngoặc kép"),
    ('Em là trợ lý AI của {ten_shop}. Nhắn "gặp nhân viên". Dữ liệu nhạy cảm.', "{ten}"),
    ('Em là trợ lý AI {. Nhắn "gặp nhân viên". Dữ liệu nhạy cảm.', "{ten}"),
    ('Em là trợ lý AI. Nhắn "gặp nhân viên" nha.', "nhạy cảm"),
    ('Em là trợ lý AI 24/7. Nhắn "gặp nhân viên". Dữ liệu nhạy cảm.', "24/7"),
    ("", "trống"),
])
def test_noi_dung_sai_bi_chan(cau, loi):
    from agent.omnichannel.automation import thong_bao_ai as tb

    kq = tb.kiem_noi_dung(cau)
    assert kq and loi in kq, (cau, kq)


def test_luu_noi_dung_sai_bi_422_va_dung_thi_khach_nhan_cau_moi(kho, so_kiem, monkeypatch):
    from agent.ai_agent import tools
    from agent.omnichannel.automation import thong_bao_ai as tb

    monkeypatch.setattr(tools, "ten_thuong_hieu", lambda: "BLANICA")
    c = _app("cau_hinh.sua")
    r = c.put("/api/ket-noi/dich-vu/thong_bao_ai",
              json={"gia_tri": {"TIN_THONG_BAO_AI": 'Em là bot. Nhắn "cần hỗ trợ".'}})
    assert r.json()["da_luu"] == [] and r.json()["hong"]
    moi = ('Chào bạn, mình là trợ lý AI của {ten}. Cần người thật thì nhắn "chuyển nhân viên" '
           'nhé. Ảnh da bạn gửi là dữ liệu nhạy cảm, shop giữ bảo mật.')
    r = c.put("/api/ket-noi/dich-vu/thong_bao_ai", json={"gia_tri": {"TIN_THONG_BAO_AI": moi}})
    assert r.json()["da_luu"] == ["TIN_THONG_BAO_AI"]
    assert tb.cau_thong_bao() == moi.format(ten="BLANICA")
    # Cụm hướng dẫn trong câu MỚI vẫn được mã giữ lời.
    assert tb.khach_doi_gap_nguoi("chuyển nhân viên")


def test_noi_dung_env_hong_thi_lui_ve_mac_dinh_khong_im(monkeypatch, caplog):
    from agent.ai_agent import tools
    from agent.omnichannel.automation import thong_bao_ai as tb

    monkeypatch.setattr(tools, "ten_thuong_hieu", lambda: "BLANICA")
    monkeypatch.setattr(cd, "lay", lambda k: "Em là AI của {shop}" if k == "TIN_THONG_BAO_AI" else "")
    cau = tb.cau_thong_bao()
    assert "trợ lý AI của BLANICA" in cau
    assert any("TIN_THONG_BAO_AI" in r.message for r in caplog.records)


# ------------------------------------------------------------------ hiệu lực ngay

def test_model_chat_tren_dashboard_co_hieu_luc(kho, monkeypatch):
    """Đổi MODEL_CHAT trên dashboard mà agent vẫn chạy model cũ là hỏng im lặng."""
    from agent.ai_agent import agent as brain
    from agent.ai_agent import llm

    asyncio.run(cd.dat("MODEL_CHAT", "gpt-4o-mini", sua_boi="qt"))
    assert brain._model_chat() == "gpt-4o-mini"
    nguon = (ROOT / 'agent/ai_agent/agent.py').read_text(encoding="utf-8")
    assert "model=settings.model_chat" not in nguon

    nhan = {}

    async def gia_openai(**kw):
        nhan.update(kw)
        return llm.LLMResult(text="ok", model=kw["model"])

    monkeypatch.setattr(llm, "provider", lambda: "openai")
    monkeypatch.setattr(llm, "_complete_openai", gia_openai)
    asyncio.run(llm.complete(system={"stable": "x"}, messages=[]))
    assert nhan["model"] == "gpt-4o-mini"


def test_token_ghn_doi_tren_dashboard_khong_can_khoi_dong_lai(kho):
    from agent.shipping.ghn import GHNShippingProvider

    p = GHNShippingProvider()                   # dựng TRƯỚC khi đổi, như cache thật
    asyncio.run(cd.dat("GHN_TOKEN", "TOKEN-MOI-" + "9" * 10, sua_boi="qt"))
    asyncio.run(cd.dat("GHN_SHOP_ID", "4242", sua_boi="qt"))
    assert p._token.startswith("TOKEN-MOI-") and p._shop_id == "4242"
    assert GHNShippingProvider(token="co-dinh")._token == "co-dinh"


def test_doi_khoa_erpnext_bo_cong_cu(monkeypatch):
    from agent.erp import nha_may

    monkeypatch.setattr(nha_may, "_cong", object())
    cd._sau_khi_doi("ERPNEXT_API_KEY")
    assert nha_may._cong is None
    monkeypatch.setattr(nha_may, "_cong", "giu")
    cd._sau_khi_doi("GHN_TOKEN")
    assert nha_may._cong == "giu"


# ------------------------------------------------------------------ bình luận theo Trang

@pytest.mark.parametrize("rieng,chung,ky_vong", [
    ("bat", "tat", "bat"), ("tat", "bat", "tat"), (None, "bat", "bat"), (None, "tat", "tat"),
])
def test_tuy_chon_rieng_cua_trang_thang_cau_hinh_chung(monkeypatch, rieng, chung, ky_vong):
    from agent.omnichannel.inbox import xu_ly_tin_vao as x

    async def fetchrow(sql, *a):
        assert "metadata->>" in sql
        return {"v": rieng}

    monkeypatch.setattr(x.db, "fetchrow", fetchrow)
    monkeypatch.setattr(x.cau_hinh_dong, "lay", lambda k: chung if k == "AN_BINH_LUAN_CO_SDT" else "")
    assert asyncio.run(x.che_do_an_binh_luan(uuid4())) == ky_vong


def test_tuy_chon_trang_doc_hong_thi_lui_ve_chung_co_canh_bao(monkeypatch, caplog):
    from agent.omnichannel.inbox import xu_ly_tin_vao as x

    async def hong(*a, **k):
        raise ConnectionError("CSDL rớt")

    monkeypatch.setattr(x.db, "fetchrow", hong)
    monkeypatch.setattr(x.cau_hinh_dong, "lay", lambda k: "bat")
    assert asyncio.run(x.che_do_an_binh_luan(uuid4())) == "bat"
    assert any("tuỳ chọn riêng" in r.getMessage() for r in caplog.records)


def test_tuy_chon_trang_can_quyen_kenh_sua():
    c = _app("cau_hinh.sua")
    r = c.put(f"/api/ket-noi/kenh/{uuid4()}/tuy-chon", json={"an_binh_luan_co_sdt": "bat"})
    assert r.status_code == 403
    c = _app("kenh.sua")
    assert c.put(f"/api/ket-noi/kenh/{uuid4()}/tuy-chon",
                 json={"an_binh_luan_co_sdt": "co_le"}).status_code == 422


# ------------------------------------------------------------------ giao diện

def test_giao_dien_gan_tab_va_khong_dung_lai_moi_nhip():
    src22 = (ROOT / "dashboard" / "src" / "ket-noi/22-ket-noi-tich-hop.js").read_text(encoding="utf-8")
    src23 = (ROOT / "dashboard" / "src" / "ai/23-ai-co-ban.js").read_text(encoding="utf-8")
    assert 'window.GAN_TAB["cc-ket-noi"]' in src22
    assert 'window.GAN_TAB["ai-co-ban-nha-cung-cap"]' in src23
    # Khung tab (01b-dieu-huong.js `ganKhe`) có đúng hai khe để gắn vào.
    html = (ROOT / "dashboard" / "index.html").read_text(encoding="utf-8")
    assert 'data-gan="cc-ket-noi"' in html and 'data-gan="ai-co-ban-nha-cung-cap"' in html
    vong = (ROOT / "dashboard" / "src" / "nen/10-vong-lam-moi.js").read_text(encoding="utf-8")
    # Gắn MỘT lần (ganKhe), KHÔNG gọi thẳng ganKetNoiTichHop mỗi nhịp 6 giây
    # — làm thế là xoá khoá đang dán dở.
    assert "ganKetNoiTichHop" not in vong
    # Ô bí mật không bao giờ được dựng với value.
    assert 'type="password" autocomplete="off" data-kntt-khoa' in src22


def test_luu_vao_dashboard_va_che_bi_mat():
    import json
    import shutil
    import subprocess
    node = shutil.which("node")
    assert node, "Cần node"
    src22 = (ROOT / "dashboard" / "src" / "ket-noi/22-ket-noi-tich-hop.js").read_text(encoding="utf-8")
    src23 = (ROOT / "dashboard" / "src" / "ai/23-ai-co-ban.js").read_text(encoding="utf-8")
    assert "knttDongNguon(" in src23

    ma = (
        "const window = { GAN_TAB: {} };\n"
        "function esc(s){return String(s??'').replace(/[&<>\"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','\"':'&quot;',\"'\":'&#39;'}[c]));}\n"
        + src22.split("function knttTheDichVu")[0]
        + """
        const envText = knttO({ khoa: 'ERPNEXT_URL', nhan: 'URL', hien: 'http://erp.local', nguon: 'env', bi_mat: false });
        const envSelect = knttO({ khoa: 'LLM_PROVIDER', nhan: 'NCC', hien: 'gemini', chon: ['gemini', 'openai'], nguon: 'env', bi_mat: false });
        const envSecret = knttO({ khoa: 'ERPNEXT_API_KEY', nhan: 'Key', hien: '···abcd', nguon: 'env', bi_mat: true, da_dat: true });
        const csdlSecret = knttO({ khoa: 'ERPNEXT_API_SECRET', nhan: 'Sec', hien: '···wxyz', nguon: 'csdl', bi_mat: true, da_dat: true });
        const emptySecret = knttO({ khoa: 'GHN_TOKEN', nhan: 'Token', hien: '', nguon: 'trong', bi_mat: true, da_dat: false });
        const csdlText = knttO({ khoa: 'GHN_SHOP_ID', nhan: 'Shop', hien: '123', nguon: 'csdl', bi_mat: false });
        const trongText = knttO({ khoa: 'OPENAI_BASE_URL', nhan: 'Base', hien: '', nguon: 'trong', bi_mat: false });
        const loiCsdl = knttO({ khoa: 'GEMINI_API_KEY', nhan: 'Gem', hien: '', nguon: 'trong', loi_csdl: 'Hỏng giải mã', bi_mat: true, da_dat: false });
        const noVaultEnv = knttO({ khoa: 'ERP_MA_KHO', nhan: 'Kho', hien: 'Kho A', nguon: 'env', bi_mat: false }, false);
        console.log(JSON.stringify({ envText, envSelect, envSecret, csdlSecret, emptySecret, csdlText, trongText, loiCsdl, noVaultEnv }));
        """
    )
    r = _chay_node(node, ma, capture_output=True, text=True, encoding="utf-8", timeout=15)
    assert r.returncode == 0, r.stderr
    out = json.loads(r.stdout)
    assert 'data-kntt-luu-env="ERPNEXT_URL"' in out["envText"] and "Lưu cấu hình" in out["envText"]
    assert "Dùng cấu hình dự phòng" in out["envText"] and "Đã lưu cấu hình" not in out["envText"]
    assert 'data-kntt-luu-env="LLM_PROVIDER"' in out["envSelect"] and "Lưu cấu hình" in out["envSelect"]
    assert "data-kntt-luu-env" not in out["envSecret"] and "Đã lưu cấu hình" not in out["envSecret"]
    assert "••••••••" in out["envSecret"] and "Cấu hình dự phòng" in out["envSecret"]
    assert "data-kntt-sua-bi-mat" in out["envSecret"] and "data-kntt-huy-bi-mat" in out["envSecret"]
    assert " disabled" in out["envSecret"] and "···abcd" not in out["envSecret"]
    assert "Đã lưu cấu hình" in out["csdlSecret"] and "Khôi phục cấu hình dự phòng" in out["csdlSecret"]
    assert "data-kntt-sua-bi-mat" not in out["emptySecret"] and " disabled" not in out["emptySecret"]
    assert "data-kntt-luu-env" not in out["csdlText"] and 'data-kntt-xoa="GHN_SHOP_ID"' in out["csdlText"]
    assert "Khôi phục cấu hình dự phòng" in out["csdlText"]
    assert "data-kntt-luu-env" not in out["trongText"] and "Chưa cấu hình" in out["trongText"]
    assert "Lỗi đọc/giải mã CSDL" in out["loiCsdl"] and "Chưa cấu hình</span>" not in out["loiCsdl"]
    assert "data-kntt-luu-env" not in out["noVaultEnv"], "Vault chưa sẵn sàng thì không hiện nút Lưu cấu hình"


def test_che_bi_mat_va_luu_env_ket_noi_va_ai():
    src22 = (ROOT / "dashboard" / "src" / "ket-noi/22-ket-noi-tich-hop.js").read_text(encoding="utf-8")
    src23 = (ROOT / "dashboard" / "src" / "ai/23-ai-co-ban.js").read_text(encoding="utf-8")
    assert "data-kntt-sua-bi-mat" in src22 and "data-kntt-huy-bi-mat" in src22
    assert "o.disabled || o.closest" in src22
    assert "data-kntt-luu-env" in src22 and "b.dataset.knttLuuEnv" in src22
    assert "knttDvMo" in src22 and "hoiHop({" in src22
    assert "knttDongNguon(" in src23 and 'class="panel ai-ncc"' in src23


def test_kntt_thu_thap_va_sua_bi_mat_khong_gui_dau_che():
    """Thay thế toàn bộ hành vi của credentials_ui.playwright.js: gọi thẳng knttGanSuKien +
    knttGom/knttLuu/knttKiem: lưu/kiểm tra không đổi bỏ qua bí mật, bấm Chỉnh sửa mở ô nhập,
    kiểm tra chỉ gửi giá trị mới, bấm Hủy chỉnh sửa xóa chữ chưa lưu và khóa lại, bấm Lưu chỉ
    gửi trường thay thế và gọi napLai() khóa lại, không bao giờ gửi chuỗi che ••••."""
    import json
    import shutil
    import subprocess

    node = shutil.which("node")
    assert node, "Cần node"
    src22 = (ROOT / "dashboard" / "src" / "ket-noi/22-ket-noi-tich-hop.js").read_text(encoding="utf-8")
    code = src22[src22.index("function knttGom"):src22.index("async function ganKetNoiTichHop")]
    ma = (
        "const requests = [];\n"
        "const toasts = [];\n"
        "let knttDvMo = null;\n"
        "function $$(s, r) { return r._inputs; }\n"
        "function _oDaSua(o) { return o.value !== o.defaultValue; }\n"
        "function toast(m, e) { toasts.push([m, !!e]); }\n"
        "const document = { querySelector() { return null; }, getElementById() { return null; } };\n"
        "async function api(url, opts) {\n"
        "  const body = JSON.parse(opts.body);\n"
        "  requests.push({ url, ...body });\n"
        "  return url.endsWith('/kiem-tra')\n"
        "    ? { ok: true, chi_tiet: 'Mock OK', dung_gia_tri_luu: false }\n"
        "    : { hong: [], da_luu: Object.keys(body.gia_tri) };\n"
        "}\n"
        + code
        + """
        function taoBiMat(khoa) {
          const daLuu = { hidden: false };
          const nhap = { hidden: true };
          let focused = '';
          const btnSua = {
            dataset: {},
            hasAttribute(a) { return a === 'data-kntt-sua-bi-mat'; },
            focus() { focused = 'sua'; },
            closest(sel) { return sel === 'button' ? btnSua : sel === '[data-kntt-bi-mat]' ? wrap : sel === '[data-kntt-dv]' ? the : null; },
          };
          const btnHuy = {
            dataset: {},
            hasAttribute(a) { return a === 'data-kntt-huy-bi-mat'; },
            closest(sel) { return sel === 'button' ? btnHuy : sel === '[data-kntt-bi-mat]' ? wrap : sel === '[data-kntt-dv]' ? the : null; },
          };
          const input = {
            dataset: { knttKhoa: khoa }, value: '', defaultValue: '', disabled: true,
            focus() { focused = 'input'; },
            closest(sel) { return sel === '[hidden]' && nhap.hidden ? nhap : null; },
          };
          const wrap = {
            querySelector(sel) {
              if (sel === 'input') return input;
              if (sel === '[data-kntt-da-luu]') return daLuu;
              if (sel === '[data-kntt-nhap-bi-mat]') return nhap;
              if (sel === '[data-kntt-sua-bi-mat]') return btnSua;
              return null;
            },
          };
          return { daLuu, nhap, input, btnSua, btnHuy, getFocused: () => focused };
        }
        const sKey = taoBiMat('ERPNEXT_API_KEY');
        const sSec = taoBiMat('ERPNEXT_API_SECRET');
        const newTok = { dataset: { knttKhoa: 'NEW_TOKEN' }, value: '', defaultValue: '', disabled: false, closest: () => null };
        const urlFld = { dataset: { knttKhoa: 'ERPNEXT_URL' }, value: 'http://erp.test', defaultValue: 'http://erp.test', disabled: false, closest: () => null };
        const the = {
          dataset: { knttDv: 'erpnext' },
          _inputs: [sKey.input, sSec.input, newTok, urlFld],
          querySelector() { return { textContent: '' }; },
        };
        const btnLuu = {
          dataset: { knttLuu: 'erpnext' }, hasAttribute: () => false,
          closest(sel) { return sel === 'button' ? btnLuu : sel === '[data-kntt-dv]' ? the : null; },
        };
        const btnKiem = {
          dataset: { knttKiem: 'erpnext' }, hasAttribute: () => false,
          closest(sel) { return sel === 'button' ? btnKiem : sel === '[data-kntt-dv]' ? the : null; },
        };
        let onClick = null;
        const goc = {
          contains: () => true,
          addEventListener(ev, fn) { if (ev === 'click') onClick = fn; },
        };
        let napLaiCount = 0;
        knttGanSuKien(goc, async () => {
          napLaiCount++;
          // Mô phỏng dựng lại DOM khóa ô sau khi lưu
          for (const s of [sKey, sSec]) {
            s.daLuu.hidden = false; s.nhap.hidden = true; s.input.disabled = true; s.input.value = '';
          }
        });
        async function run() {
          // 1. Không sửa gì -> bấm Lưu không gửi request, bấm Kiểm tra gửi {}
          await onClick({ target: btnLuu });
          const reqSauLuuTrong = requests.length;
          await onClick({ target: btnKiem });
          const kiemTrong = requests.at(-1).gia_tri;

          // 2. Bấm Chỉnh sửa ERPNEXT_API_SECRET -> mở ô nhập, ẩn Đã lưu, focus ô nhập; để trống vẫn gửi {}
          await onClick({ target: sSec.btnSua });
          const moSua = { daLuuHidden: sSec.daLuu.hidden, nhapHidden: sSec.nhap.hidden, disabled: sSec.input.disabled, focused: sSec.getFocused() };
          await onClick({ target: btnKiem });
          const kiemSuaRong = requests.at(-1).gia_tri;

          // 3. Nhập bí mật mới -> Kiểm tra chỉ gửi đúng trường mới
          sSec.input.value = 'fake-new-secret';
          await onClick({ target: btnKiem });
          const kiemSuaMoi = requests.at(-1).gia_tri;

          // 4. Bấm Hủy chỉnh sửa -> xóa chữ chưa lưu, khóa lại ô nhập, hiện lại Đã lưu; Kiểm tra gửi {}
          await onClick({ target: sSec.btnHuy });
          const sauHuy = { val: sSec.input.value, disabled: sSec.input.disabled, daLuuHidden: sSec.daLuu.hidden, nhapHidden: sSec.nhap.hidden, focused: sSec.getFocused() };
          await onClick({ target: btnKiem });
          const kiemSauHuy = requests.at(-1).gia_tri;

          // 5. Bấm Chỉnh sửa ERPNEXT_API_KEY -> nhập thay thế -> bấm Lưu chỉ gửi ERPNEXT_API_KEY và khóa lại sau napLai
          await onClick({ target: sKey.btnSua });
          sKey.input.value = 'fake-replacement';
          await onClick({ target: btnLuu });
          const luuThayThe = requests.at(-1).gia_tri;
          const khoaLaiSauLuu = sKey.input.disabled && sKey.nhap.hidden && !sKey.daLuu.hidden;

          // 6. Nhập lần đầu NEW_TOKEN -> Lưu chỉ gửi NEW_TOKEN, không bao giờ có ••••
          newTok.value = 'fake-first-token';
          await onClick({ target: btnLuu });
          const luuLanDau = requests.at(-1).gia_tri;

          console.log(JSON.stringify({
            reqSauLuuTrong, kiemTrong, moSua, kiemSuaRong, kiemSuaMoi, sauHuy, kiemSauHuy,
            luuThayThe, khoaLaiSauLuu, napLaiCount, luuLanDau,
            coDauChe: JSON.stringify(requests).includes('••••'),
          }));
        }
        run();
        """
    )
    r = _chay_node(node, ma, capture_output=True, text=True, encoding="utf-8", timeout=15)
    assert r.returncode == 0, r.stderr
    out = json.loads(r.stdout)
    assert out["reqSauLuuTrong"] == 0
    assert out["kiemTrong"] == {}
    assert out["moSua"] == {"daLuuHidden": True, "nhapHidden": False, "disabled": False, "focused": "input"}
    assert out["kiemSuaRong"] == {}
    assert out["kiemSuaMoi"] == {"ERPNEXT_API_SECRET": "fake-new-secret"}
    assert out["sauHuy"] == {"val": "", "disabled": True, "daLuuHidden": False, "nhapHidden": True, "focused": "sua"}
    assert out["kiemSauHuy"] == {}
    assert out["luuThayThe"] == {"ERPNEXT_API_KEY": "fake-replacement"}
    assert out["khoaLaiSauLuu"] is True and out["napLaiCount"] == 2
    assert out["luuLanDau"] == {"NEW_TOKEN": "fake-first-token"}
    assert out["coDauChe"] is False


def test_kn06_giao_dien_nha_cung_cap_ai_va_bao_toan_model_hard(kho, monkeypatch):
    """KN-06: bỏ MODEL_HARD khỏi UI, đổi nhãn MODEL_CHAT/MODEL_CHEAP, tách Cấu hình
    nâng cao thu gọn, tooltip (?), giữ nguyên danh sách NCC/model và bảo toàn
    MODEL_HARD + API Key khi lưu."""
    import json
    import re
    import shutil
    import subprocess
    from agent.api.integrations import ket_noi_tich_hop as api_kn

    # 1. Backend: lưu MODEL_CHAT + MODEL_CHEAP không ghi đè MODEL_HARD hay GEMINI_API_KEY
    asyncio.run(cd.dat("LLM_PROVIDER", "gemini_api", sua_boi="qt"))
    asyncio.run(cd.dat("GEMINI_API_KEY", "AIza-giu-nguyen-9876", sua_boi="qt"))
    asyncio.run(cd.dat("MODEL_CHAT", "gemini-2.5-flash", sua_boi="qt"))
    asyncio.run(cd.dat("MODEL_HARD", "gemini-2.5-pro", sua_boi="qt"))
    asyncio.run(cd.dat("MODEL_CHEAP", "gemini-2.5-flash-lite", sua_boi="qt"))

    c = _app("cau_hinh.sua")
    r_luu = c.put("/api/ket-noi/dich-vu/ai", json={
        "gia_tri": {"MODEL_CHAT": "gemini-2.5-pro", "MODEL_CHEAP": "gemini-2.5-flash"},
    })
    assert r_luu.status_code == 200
    assert set(r_luu.json()["da_luu"]) == {"MODEL_CHAT", "MODEL_CHEAP"}
    assert r_luu.json()["hong"] == []
    assert cd.lay("MODEL_HARD") == "gemini-2.5-pro"
    assert cd.lay("GEMINI_API_KEY") == "AIza-giu-nguyen-9876"

    # Kiểm tra kết nối vẫn dùng MODEL_CHAT (mock, không gọi mạng thật)
    goi: dict = {}

    async def gia_kiem(**kw):
        goi.update(kw)
        return True, "ok mock", 12

    monkeypatch.setattr(api_kn.llm, "kiem_khoa", gia_kiem)
    r_kiem = c.post("/api/ket-noi/dich-vu/ai/kiem-tra", json={"gia_tri": {}})
    assert r_kiem.status_code == 200 and r_kiem.json()["ok"] is True
    assert goi["model"] == "gemini-2.5-pro" and goi["api_key"] == "AIza-giu-nguyen-9876"

    # 2. Frontend: render 23-ai-co-ban.js với payload thật từ /api/ket-noi/ai
    r_ai = c.get("/api/ket-noi/ai")
    assert r_ai.status_code == 200
    payload = r_ai.json()
    payload["canh_bao"] = ["Cảnh báo mẫu cần hiện rõ ngoài tooltip"]

    node = shutil.which("node")
    assert node, "Cần node"
    src22 = (ROOT / "dashboard" / "src" / "ket-noi/22-ket-noi-tich-hop.js").read_text(encoding="utf-8")
    src23 = (ROOT / "dashboard" / "src" / "ai/23-ai-co-ban.js").read_text(encoding="utf-8")
    ma = (
        "const window = { GAN_TAB: {} };\n"
        "function esc(s){return String(s??'').replace(/[&<>\"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','\"':'&quot;',\"'\":'&#39;'}[c]));}\n"
        "function $$(s, r){ return (r && r._all && r._all[s]) || []; }\n"
        "function _oDaSua(o){ return o.value !== o.defaultValue; }\n"
        + src22.split("function knttTheDichVu")[0]
        + src22[src22.index("function knttGom"):src22.index("async function knttLuu")]
        + src23.split("async function ganAiCoBan")[0]
        + f"\nconst d = {json.dumps(payload, ensure_ascii=False)};\n"
        + """
        const html = aiTheNhaCungCap(d);
        // Kiểm tra đổi nhà cung cấp cho đủ 5 provider
        const kqNcc = {};
        for (const ncc of d.nha_cung_cap) {
          const dongKhoa = ['GEMINI_API_KEY', 'ANTHROPIC_API_KEY', 'OPENAI_API_KEY', 'OPENAI_BASE_URL'].map((k) => ({
            dataset: { aiKhoaCua: k }, hidden: false,
            _pw: k.endsWith('_KEY') ? [{ value: 'nhap-do' }] : [],
          }));
          const gcloud = { hidden: false };
          const note = { textContent: '', hidden: false };
          const gtip = { textContent: '' };
          const sel = { value: ncc.ma };
          const fakeThe = {
            _all: { '[data-ai-khoa-cua]': dongKhoa },
            querySelector(q) {
              if (q === '[data-kntt-khoa="LLM_PROVIDER"]') return sel;
              if (q === '[data-ai-xac-thuc-gcloud]') return gcloud;
              if (q === '[data-ai-ghichu]') return note;
              if (q === '[data-ai-gcloud-tip]') return gtip;
              return null;
            },
          };
          dongKhoa.forEach((dk) => { dk._all = { 'input[type=password]': dk._pw }; });
          aiHienTheoNhaCungCap(fakeThe, d);
          kqNcc[ncc.ma] = {
            hien: dongKhoa.filter((x) => !x.hidden).map((x) => x.dataset.aiKhoaCua),
            gcloudHien: !gcloud.hidden,
            xoaPwAn: dongKhoa.filter((x) => x.hidden && x._pw.length).every((x) => x._pw[0].value === ''),
            ghiChu: note.textContent,
          };
        }
        // Kiểm tra knttGom giữ dữ liệu trong <details> đang thu gọn (không có [hidden]), bỏ qua bí mật bị khóa
        const fakeInputs = [
          { dataset: { knttKhoa: 'GEMINI_API_KEY' }, value: '••••••••', defaultValue: '', disabled: true, closest: () => null },
          { dataset: { knttKhoa: 'MODEL_CHAT' }, value: 'gemini-2.5-pro', defaultValue: 'gemini-2.5-pro', disabled: false, closest: () => null },
          { dataset: { knttKhoa: 'MODEL_CHEAP' }, value: 'gpt-4o-mini', defaultValue: 'gemini-2.5-flash', disabled: false, closest: () => null },
          { dataset: { knttKhoa: 'OPENAI_BASE_URL' }, value: 'https://proxy.test/v1', defaultValue: '', disabled: false, closest: () => null },
        ];
        const gom = knttGom({ _all: { '[data-kntt-khoa]': fakeInputs } }, true);
        console.log(JSON.stringify({ html, kqNcc, gom }));
        """
    )
    r = _chay_node(node, ma, capture_output=True, text=True, encoding="utf-8", timeout=15)
    assert r.returncode == 0, r.stderr
    out = json.loads(r.stdout)
    html = out["html"]

    assert "MODEL_HARD" not in html and "Model việc khó" not in html
    assert "Model AI Agent" in html and "Model trả lời khách" not in html
    assert "Model kiểm tra sức khỏe" in html and "Model việc rẻ" not in html
    assert '<details class="knh-nangcao ai-ncc__nangcao" data-ai-nang-cao>' in html
    assert "Kiểm tra kết nối" in html and "Lưu thay đổi" in html
    assert 'data-sla-tip aria-expanded="false"' in html and 'role="tooltip"' in html
    assert "Cảnh báo mẫu cần hiện rõ ngoài tooltip" in html
    # Cảnh báo nằm ngoài mọi tooltip
    khong_tip = re.sub(r'<span class="sla-tip"[^>]*>.*?</span>\s*</span>', "", html, flags=re.S)
    assert "Cảnh báo mẫu cần hiện rõ ngoài tooltip" in khong_tip
    # Giữ nguyên toàn bộ model và nhà cung cấp
    for ho_ds in payload["model_theo_ho"].values():
        for m in ho_ds:
            assert f'value="{m}"' in html
    for ncc in payload["nha_cung_cap"]:
        assert f'value="{ncc["ma"]}"' in html

    assert out["kqNcc"]["gemini_api"]["hien"] == ["GEMINI_API_KEY"]
    assert out["kqNcc"]["gemini_api"]["gcloudHien"] is False
    assert out["kqNcc"]["gemini"]["hien"] == [] and out["kqNcc"]["gemini"]["gcloudHien"] is True
    assert out["kqNcc"]["vertex"]["hien"] == [] and out["kqNcc"]["vertex"]["gcloudHien"] is True
    assert out["kqNcc"]["anthropic"]["hien"] == ["ANTHROPIC_API_KEY"]
    assert out["kqNcc"]["openai"]["hien"] == ["OPENAI_API_KEY", "OPENAI_BASE_URL"]
    assert all(v["xoaPwAn"] for v in out["kqNcc"].values())

    assert out["gom"] == {
        "MODEL_CHEAP": "gpt-4o-mini",
        "OPENAI_BASE_URL": "https://proxy.test/v1",
    }
    assert "MODEL_HARD" not in out["gom"] and "GEMINI_API_KEY" not in out["gom"]


def test_kn04_tooltip_va_bo_cuc_ket_noi_va_cau_hinh_co_ban():
    """KN-04: gom giải thích vào dấu hỏi (?), giữ cảnh báo quan trọng hiển thị trực tiếp,
    bỏ hai khung nút lớn ở ERPNext/GHN/GHTK và không nhân đôi kết quả kiểm tra."""
    src13 = (ROOT / "dashboard" / "src" / "ai/13-cau-hinh.js").read_text(encoding="utf-8")
    src22 = (ROOT / "dashboard" / "src" / "ket-noi/22-ket-noi-tich-hop.js").read_text(encoding="utf-8")
    src23 = (ROOT / "dashboard" / "src" / "ai/23-ai-co-ban.js").read_text(encoding="utf-8")

    # ERPNext/GHN/GHTK: một hàng nút (.kntt-cuoi), lưới 2 cột, không còn hai khung knNhomNut
    the_dv = src22[src22.index("function knttTheDichVu"):src22.index("function knttKenhCu")]
    assert "knNhomNut(" not in the_dv
    assert "kntt-truong--luoi" in the_dv and "kntt-cuoi" in the_dv and "knttKetQuaKiemKhoi(" in the_dv
    # knttKiem: khi kết quả đã ghi vào trạng thái (napLai), không ghi lặp lại vào [data-kntt-kq]
    ham_kiem = src22[src22.index("async function knttKiem"):src22.index("function knttGanSuKien")]
    assert "r.da_ghi !== false" in ham_kiem
    # Thông báo minh bạch AI: đưa hướng dẫn vào knttTip, giữ cảnh báo khi tắt ngoài tooltip
    the_tb = src23[src23.index("function aiTheThongBao"):src23.index("async function ganAiCoBan")]
    assert "knttTip(" in the_tb and "kntt-canhbao" in the_tb and '<em class="hint">' not in the_tb
    # Ngưỡng tin cậy & trần chi phí: đưa m.y_nghia và m.tat_thi vào dấu hỏi (?), giữ cảnh báo khi tắt trần ngày
    ham_ch = src13[src13.index("async function loadCauHinh"):src13.index("const NHAN_CAU_HINH")]
    assert "chTip(" in ham_ch and "m.y_nghia" in ham_ch and "m.tat_thi" in ham_ch
    assert "row__sub--loi" in ham_ch


# ------------------------------------------------------------------ KN-03: kết nối vs sử dụng

def _mock_tong_quan_deps(monkeypatch):
    async def khong_co_kenh():
        return []

    async def thong_ke(_ds):
        return {}

    monkeypatch.setattr(api_kn, "plugin_kenh", khong_co_kenh)
    monkeypatch.setattr(kn, "thong_ke_webhook", thong_ke)


def test_kn03_phan_biet_ket_noi_va_su_dung_erpnext(kho, so_kiem, monkeypatch):
    """KN-03: ERPNext tách bạch trạng thái kết nối và trạng thái được chọn sử dụng."""
    _mock_tong_quan_deps(monkeypatch)
    monkeypatch.setattr(kn.settings, "erp_ma_kho", "Kho Chinh")
    monkeypatch.setattr(kn.settings, "erp_pricelist", "Ban Le")
    for k, v in (
        ("ERPNEXT_URL", "https://erp.blanica.vn"),
        ("ERPNEXT_API_KEY", "k" * 16),
        ("ERPNEXT_API_SECRET", "s" * 16),
    ):
        asyncio.run(cd.dat(k, v, sua_boi="qt"))

    c = _app("cau_hinh.sua")

    # 1) Kết nối thành công nhưng nguồn ERP là dữ liệu nội bộ (tep)
    so_kiem["erpnext"] = {
        "ok": True, "chi_tiet": "ERPNext OK", "ms": 20,
        "dau_van_tay": kn.dau_van_tay("erpnext"), "kiem_boi": "qt", "kiem_luc": None,
    }
    monkeypatch.setattr(kn.settings, "erp_loai", "tep")
    d1 = c.get("/api/ket-noi").json()
    erp1 = next(x for x in d1["dich_vu"] if x["ma"] == "erpnext")
    assert d1["van_hanh"]["erp"]["ma"] == "tep"
    assert d1["van_hanh"]["erp"]["nhan"] == "Dữ liệu nội bộ"
    assert erp1["ket_noi"]["ma"] == "thanh_cong"
    assert erp1["su_dung"]["ma"] == "khong_su_dung" and erp1["su_dung"]["dang_dung"] is False
    assert erp1["moi_truong"] is None, "không tự suy diễn môi trường ERPNext từ URL tự host"

    # 2) Kết nối thành công VÀ được chọn sử dụng (ERP_LOAI=erpnext)
    monkeypatch.setattr(kn.settings, "erp_loai", "erpnext")
    d2 = c.get("/api/ket-noi").json()
    erp2 = next(x for x in d2["dich_vu"] if x["ma"] == "erpnext")
    assert d2["van_hanh"]["erp"]["ma"] == "erpnext"
    assert erp2["ket_noi"]["ma"] == "thanh_cong"
    assert erp2["su_dung"]["ma"] == "dang_su_dung" and erp2["su_dung"]["dang_dung"] is True

    # 3) Được chọn sử dụng NHƯNG kết nối thất bại -> giữ nguyên ERP_LOAI, báo cảnh báo trực tiếp
    so_kiem["erpnext"] = {
        "ok": False, "chi_tiet": "HTTP 401", "ms": 18,
        "dau_van_tay": kn.dau_van_tay("erpnext"), "kiem_boi": "qt", "kiem_luc": None,
    }
    d3 = c.get("/api/ket-noi").json()
    erp3 = next(x for x in d3["dich_vu"] if x["ma"] == "erpnext")
    assert erp3["ket_noi"]["ma"] == "loi" and erp3["ket_noi"]["nhan"] == "Kết nối thất bại"
    assert erp3["su_dung"]["ma"] == "dang_su_dung" and erp3["su_dung"]["dang_dung"] is True
    assert any("chưa sẵn sàng" in g for g in erp3["ghi_chu"])


def test_kn03_van_chuyen_mac_dinh_mock_va_moi_truong(kho, so_kiem, monkeypatch):
    """KN-03 / KN-05.1: phân biệt Kết nối vs Sử dụng, ẩn Mock khỏi vận hành, không chọn hãng theo từng đơn."""
    _mock_tong_quan_deps(monkeypatch)
    asyncio.run(cd.dat("GHN_TOKEN", "g" * 20, sua_boi="qt"))
    asyncio.run(cd.dat("GHN_SHOP_ID", "9988", sua_boi="qt"))
    monkeypatch.setattr(kn.settings, "ghtk_token", "")
    monkeypatch.setattr(kn.settings, "ghtk_kho_id", "")

    # 1) GHN kết nối thành công trên sandbox nhưng SHIPPING_PROVIDER=mock (.env) -> giao diện vận hành báo Không sử dụng
    monkeypatch.setattr(kn.settings, "shipping_provider", "mock")
    monkeypatch.setattr(kn.settings, "ghn_api_url", "https://dev-online-gateway.ghn.vn/shiip/public-api/v2")
    monkeypatch.setattr(kn.settings, "ghtk_api_url", "https://services.giaohangtietkiem.vn")
    so_kiem["ghn"] = {
        "ok": True, "chi_tiet": "1 shop", "ms": 15,
        "dau_van_tay": kn.dau_van_tay("ghn"), "kiem_boi": "qt", "kiem_luc": None,
    }
    c = _app("cau_hinh.sua")
    d1 = c.get("/api/ket-noi").json()
    assert d1["van_hanh"]["van_chuyen"]["ma"] == "none"
    assert d1["van_hanh"]["van_chuyen"]["la_mo_phong"] is True
    assert d1["van_hanh"]["van_chuyen"]["nhan"] == "Không sử dụng dịch vụ vận chuyển"
    assert d1["van_hanh"]["van_chuyen"]["cho_chon_hang_theo_don"] is False
    ghn1 = next(x for x in d1["dich_vu"] if x["ma"] == "ghn")
    ghtk1 = next(x for x in d1["dich_vu"] if x["ma"] == "ghtk")
    assert ghn1["ket_noi"]["ma"] == "thanh_cong"
    assert ghn1["su_dung"]["ma"] == "khong_su_dung" and ghn1["su_dung"]["nhan"] == "Không sử dụng"
    assert ghn1["su_dung"]["co_the_su_dung"] is False, "Sandbox không được kích hoạt vận hành"
    assert ghn1["su_dung"]["cho_chon_theo_don"] is False
    assert ghn1["moi_truong"] == {"ma": "sandbox", "nhan": "Thử nghiệm (Sandbox)"}
    assert ghtk1["ket_noi"]["ma"] == "chua_cau_hinh"
    assert ghtk1["moi_truong"] == {"ma": "production", "nhan": "Thực tế (Production)"}

    # 2) GHN đổi sang production URL -> dấu vân tay đổi => 'Cần kiểm tra lại', và đặt GHN đang sử dụng
    monkeypatch.setattr(kn.settings, "shipping_provider", "ghn")
    monkeypatch.setattr(kn.settings, "ghn_api_url", "https://online-gateway.ghn.vn/shiip/public-api/v2")
    d2 = c.get("/api/ket-noi").json()
    ghn2 = next(x for x in d2["dich_vu"] if x["ma"] == "ghn")
    assert d2["van_hanh"]["van_chuyen"]["ma"] == "ghn"
    assert d2["van_hanh"]["van_chuyen"]["moi_truong"] == {"ma": "production", "nhan": "Thực tế (Production)"}
    assert ghn2["trang_thai"] == kn.CHUA_KIEM_TRA
    assert ghn2["ket_noi"]["ma"] == "can_kiem_tra_lai" and ghn2["ket_noi"]["nhan"] == "Cần kiểm tra lại"
    assert ghn2["su_dung"]["ma"] == "dang_su_dung" and ghn2["su_dung"]["dang_dung"] is True
    assert ghn2["moi_truong"] == {"ma": "production", "nhan": "Thực tế (Production)"}

    # 3) URL proxy lạ -> không tự suy diễn môi trường (None)
    monkeypatch.setattr(kn.settings, "ghn_api_url", "https://proxy.noibo.local/ghn")
    d3 = c.get("/api/ket-noi").json()
    ghn3 = next(x for x in d3["dich_vu"] if x["ma"] == "ghn")
    assert ghn3["moi_truong"] is None


def test_kn03_kiem_tra_va_luu_khong_tu_doi_che_do_van_hanh(kho, so_kiem, monkeypatch):
    """Kiểm tra kết nối (OK hoặc lỗi) và Lưu cấu hình không bao giờ đổi ERP_LOAI / SHIPPING_PROVIDER."""
    monkeypatch.setattr(kn.settings, "erp_loai", "tep")
    monkeypatch.setattr(kn.settings, "shipping_provider", "mock")
    c = _app("cau_hinh.sua")

    r_luu = c.put("/api/ket-noi/dich-vu/ghn", json={"gia_tri": {"GHN_TOKEN": "t" * 20, "GHN_SHOP_ID": "123"}})
    assert r_luu.status_code == 200 and kn.settings.shipping_provider == "mock"

    async def kiem_ok(ma, ghi_de):
        return True, "OK mock", 10

    monkeypatch.setattr(api_kn, "kiem_dich_vu", kiem_ok)
    assert c.post("/api/ket-noi/dich-vu/ghn/kiem-tra", json={"gia_tri": {}}).json()["ok"] is True
    assert kn.settings.shipping_provider == "mock" and kn.settings.erp_loai == "tep"

    monkeypatch.setattr(kn.settings, "erp_loai", "erpnext")

    async def kiem_loi(ma, ghi_de):
        return False, "Lỗi mock", 12

    monkeypatch.setattr(api_kn, "kiem_dich_vu", kiem_loi)
    assert c.post("/api/ket-noi/dich-vu/erpnext/kiem-tra", json={"gia_tri": {}}).json()["ok"] is False
    assert kn.settings.erp_loai == "erpnext", "kiểm tra thất bại không được tự chuyển nguồn ERP"


def test_kn03_giao_dien_hien_thi_doc_lap_ket_noi_va_su_dung(kho, so_kiem, monkeypatch):
    """Kiểm chứng render 22-ket-noi-tich-hop.js bằng Node với payload thật từ /api/ket-noi."""
    import json
    import shutil
    import subprocess

    _mock_tong_quan_deps(monkeypatch)
    monkeypatch.setattr(kn.settings, "erp_loai", "tep")
    monkeypatch.setattr(kn.settings, "shipping_provider", "ghn")
    monkeypatch.setattr(kn.settings, "ghn_api_url", "https://dev-online-gateway.ghn.vn/shiip/public-api/v2")
    monkeypatch.setattr(kn.settings, "ghtk_api_url", "https://services.giaohangtietkiem.vn")
    monkeypatch.setattr(kn.settings, "erp_ma_kho", "Kho Chinh")
    monkeypatch.setattr(kn.settings, "erp_pricelist", "Ban Le")
    for k, v in (
        ("ERPNEXT_URL", "https://erp.blanica.vn"),
        ("ERPNEXT_API_KEY", "k" * 16),
        ("ERPNEXT_API_SECRET", "s" * 16),
        ("GHN_TOKEN", "g" * 20),
        ("GHN_SHOP_ID", "1122"),
    ):
        asyncio.run(cd.dat(k, v, sua_boi="qt"))
    so_kiem["erpnext"] = {
        "ok": True, "chi_tiet": "OK", "ms": 11,
        "dau_van_tay": kn.dau_van_tay("erpnext"), "kiem_boi": "qt", "kiem_luc": None,
    }
    so_kiem["ghn"] = {
        "ok": False, "chi_tiet": "401", "ms": 12,
        "dau_van_tay": kn.dau_van_tay("ghn"), "kiem_boi": "qt", "kiem_luc": None,
    }
    payload = _app("cau_hinh.sua").get("/api/ket-noi").json()

    node = shutil.which("node")
    assert node, "Cần node"
    src22 = (ROOT / "dashboard" / "src" / "ket-noi/22-ket-noi-tich-hop.js").read_text(encoding="utf-8")
    ma = (
        "const window = { GAN_TAB: {} };\n"
        "function esc(s){return String(s??'').replace(/[&<>\"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','\"':'&quot;',\"'\":'&#39;'}[c]));}\n"
        + src22[:src22.index("function knttKenhCu")]
        + f"\nconst d = {json.dumps(payload, ensure_ascii=False)};\n"
        + """
        const tq = knttTongQuanVanHanh(d.van_hanh);
        const cards = Object.fromEntries(d.dich_vu.map((dv) => [dv.ma, knttTheDichVu(dv)]));
        console.log(JSON.stringify({ tq, cards }));
        """
    )
    r = _chay_node(node, ma, capture_output=True, text=True, encoding="utf-8", timeout=15)
    assert r.returncode == 0, r.stderr
    out = json.loads(r.stdout)

    assert "Nguồn dữ liệu ERP" in out["tq"] and "Dữ liệu nội bộ" in out["tq"]
    assert "Đơn vị vận chuyển" in out["tq"] and "Giao Hàng Nhanh (GHN)" in out["tq"]
    assert "Thử nghiệm (Sandbox)" in out["tq"] and 'data-sla-tip' in out["tq"]
    # ERPNext: Kết nối thành công + Không được chọn, không tự vẽ Môi trường
    assert "Kết nối thành công" in out["cards"]["erpnext"]
    assert "Không được chọn" in out["cards"]["erpnext"]
    assert 'data-kntt-cot="moi-truong"' not in out["cards"]["erpnext"]
    # GHN: Kết nối thất bại + Đang sử dụng + cảnh báo Sandbox, không có ô chọn GHN_API_URL
    assert "Kết nối thất bại" in out["cards"]["ghn"]
    assert "Đang sử dụng" in out["cards"]["ghn"]
    assert "Ngừng sử dụng" in out["cards"]["ghn"]
    assert "Thử nghiệm (Sandbox)" in out["cards"]["ghn"]
    assert 'data-kntt-khoa="GHN_API_URL"' not in out["cards"]["ghn"]
    # GHTK: Không sử dụng + nút Sử dụng (disabled vì chưa cấu hình), không có ô chọn GHTK_API_URL
    assert "Không sử dụng" in out["cards"]["ghtk"]
    assert 'data-kntt-vc-dung="ghtk"' in out["cards"]["ghtk"]
    assert 'data-kntt-khoa="GHTK_API_URL"' not in out["cards"]["ghtk"]


# ------------------------------------------------------------------ KN-02.1: hoàn thiện cấu hình động

def test_kn02_1_truong_moi_uu_tien_csdl_va_client_dung_gia_tri_moi(kho, so_kiem, monkeypatch):
    """KN-02.1: ERP_MA_KHO, ERP_PRICELIST, GHN_API_URL, GHTK_API_URL lưu CSDL, sống qua khởi động lại,
    client trong cùng tiến trình dùng ngay và khôi phục dự phòng quay về .env đúng ngữ nghĩa."""
    from agent.erp import nha_may
    from agent.erp.erpnext import NguonErpNext
    from agent.shipping import ghn as mod_ghn
    from agent.shipping.ghn import GHNShippingProvider
    from agent.shipping.ghtk import GHTKShippingProvider

    _mock_tong_quan_deps(monkeypatch)
    monkeypatch.setattr(kn.settings, "erp_ma_kho", "Kho Env")
    monkeypatch.setattr(kn.settings, "erp_pricelist", "Gia Env")
    monkeypatch.setattr(kn.settings, "ghn_api_url", cd.GHN_API_URLS[0])
    monkeypatch.setattr(kn.settings, "ghtk_api_url", cd.GHTK_API_URLS[0])

    # Tạo provider trước khi đổi (như cache service._PROVIDERS thật)
    p_ghn = GHNShippingProvider()
    p_ghtk = GHTKShippingProvider()
    assert p_ghn._api_url == cd.GHN_API_URLS[0]
    assert p_ghtk._api_url == cd.GHTK_API_URLS[0]

    c = _app("cau_hinh.sua")
    # Lưu ERPNext đầy đủ qua API (gồm ERP_MA_KHO và ERP_PRICELIST mới)
    r_erp = c.put("/api/ket-noi/dich-vu/erpnext", json={"gia_tri": {
        "ERPNEXT_URL": "https://erp.shop.vn",
        "ERPNEXT_API_KEY": "erp-key-csdl-0001",
        "ERPNEXT_API_SECRET": "erp-sec-csdl-0002",
        "ERP_MA_KHO": "Kho CSDL",
        "ERP_PRICELIST": "Ban Le CSDL",
    }})
    assert r_erp.status_code == 200 and r_erp.json()["hong"] == []
    # Lưu URL Production cho GHN và GHTK qua API
    assert c.put("/api/ket-noi/dich-vu/ghn", json={"gia_tri": {"GHN_API_URL": cd.GHN_API_URLS[1]}}).json()["hong"] == []
    assert c.put("/api/ket-noi/dich-vu/ghtk", json={"gia_tri": {"GHTK_API_URL": cd.GHTK_API_URLS[1]}}).json()["hong"] == []

    # Client đang cache và NguonErpNext mới dựng dùng giá trị CSDL ngay trong cùng tiến trình
    assert p_ghn._api_url == cd.GHN_API_URLS[1]
    assert p_ghtk._api_url == cd.GHTK_API_URLS[1]
    erp_client = NguonErpNext()
    assert erp_client._ma_kho == "Kho CSDL" and erp_client._pricelist == "Ban Le CSDL"
    # KN-03 _moi_truong_dich_vu đọc động từ CSDL, không còn kẹt ở settings.*
    assert api_kn._moi_truong_dich_vu("ghn") == {"ma": "production", "nhan": "Thực tế (Production)"}
    assert api_kn._moi_truong_dich_vu("ghtk") == {"ma": "production", "nhan": "Thực tế (Production)"}

    # Sống qua khởi động lại: xóa RAM rồi nap() lại từ kho mã hóa
    cd._gia_tri.clear()
    cd._meta.clear()
    asyncio.run(cd.nap())
    assert cd.lay("ERP_MA_KHO") == "Kho CSDL" and cd.lay("GHN_API_URL") == cd.GHN_API_URLS[1]

    # Lưu riêng ERP_MA_KHO bảo toàn 4 trường còn lại của ERPNext
    r_sua_1 = c.put("/api/ket-noi/dich-vu/erpnext", json={"gia_tri": {"ERP_MA_KHO": "Kho Moi"}})
    assert r_sua_1.json()["da_luu"] == ["ERP_MA_KHO"]
    assert cd.lay("ERPNEXT_API_KEY") == "erp-key-csdl-0001"
    assert cd.lay("ERP_PRICELIST") == "Ban Le CSDL"

    # Khôi phục cấu hình dự phòng (DELETE) quay về .env
    r_del = c.delete("/api/ket-noi/dich-vu/ghn/GHN_API_URL")
    assert r_del.status_code == 200 and r_del.json()["nguon_moi"] == "env"
    assert p_ghn._api_url == cd.GHN_API_URLS[0]

    # Xác nhận _sau_khi_doi thật bỏ cổng ERP khi đổi ERP_MA_KHO và xóa đệm địa chỉ khi đổi GHN_API_URL
    monkeypatch.setattr(nha_may, "_cong", object())
    monkeypatch.setattr(mod_ghn, "_DISTRICTS_CACHE", [{"DistrictID": 1}])
    monkeypatch.setattr(mod_ghn, "_WARDS_CACHE", {1: []})
    _SAU_KHI_DOI_THAT("ERP_MA_KHO")
    assert nha_may._cong is None
    _SAU_KHI_DOI_THAT("GHN_API_URL")
    assert mod_ghn._DISTRICTS_CACHE is None and mod_ghn._WARDS_CACHE == {}


def test_kn02_1_khong_fallback_env_khi_csdl_sai_va_loi_giai_ma_la_loi(kho, so_kiem, monkeypatch):
    """KN-02.1 quy tắc 4 & 5:
    - Credential lưu trong CSDL sai/hết hạn phải báo lỗi, KHÔNG tự fallback sang .env.
    - Lỗi giải mã CSDL phải báo trạng thái lỗi (không coi là Chưa cấu hình)."""
    import httpx

    _mock_tong_quan_deps(monkeypatch)
    # .env có khóa đúng, CSDL có khóa sai -> phải gọi bằng khóa CSDL và trả thất bại
    monkeypatch.setattr(kn.settings, "erpnext_url", "https://erp.env.vn")
    monkeypatch.setattr(kn.settings, "erpnext_api_key", "key-dung-env")
    monkeypatch.setattr(kn.settings, "erpnext_api_secret", "sec-dung-env")
    asyncio.run(cd.dat("ERPNEXT_URL", "https://erp.csdl.vn", sua_boi="qt"))
    asyncio.run(cd.dat("ERPNEXT_API_KEY", "key-sai-csdl", sua_boi="qt"))
    asyncio.run(cd.dat("ERPNEXT_API_SECRET", "sec-sai-csdl", sua_boi="qt"))

    gui_len = []

    def xu_ly(req):
        gui_len.append((str(req.url), req.headers.get("authorization", "")))
        return httpx.Response(401)

    goc = httpx.AsyncClient

    class _Client(goc):
        def __init__(self, **kw):
            super().__init__(transport=httpx.MockTransport(xu_ly), **kw)

    monkeypatch.setattr(api_kn.httpx, "AsyncClient", _Client)
    ok, ct, _ = asyncio.run(api_kn.kiem_dich_vu("erpnext", {}))
    assert ok is False and "401" in ct
    assert gui_len == [("https://erp.csdl.vn/api/method/frappe.auth.get_logged_user", "token key-sai-csdl:sec-sai-csdl")]

    # Lỗi giải mã CSDL (khóa chủ đổi): dịch vụ báo LOI + "Lỗi đọc/giải mã CSDL", KHÔNG báo "Chưa cấu hình"
    asyncio.run(cd.dat("GEMINI_API_KEY", "AIza-csdl-bi-hong-1234", sua_boi="qt"))
    monkeypatch.setattr(
        cd, "_vault",
        lambda: CredentialVault({1: bytes.fromhex("09" * 32)}, active_version=1),
    )
    asyncio.run(cd.nap())
    assert cd.loi_doc("GEMINI_API_KEY") is not None
    assert kn.trang_thai("ai", None) == kn.LOI
    the_ai = api_kn.the_dich_vu("ai", {}, {})
    assert the_ai["ket_noi"]["nhan"] == "Lỗi đọc/giải mã CSDL"
    assert the_ai["thieu"] == []
    gem_field = next(t for t in the_ai["truong"] if t["khoa"] == "GEMINI_API_KEY")
    assert gem_field["loi_csdl"] is not None


def test_kn02_1_bao_mat_url_ssrf_va_chan_chuoi_che_bi_mat(kho, so_kiem, monkeypatch):
    """KN-02.1 bảo mật: chặn lưu chuỗi dấu chấm che bí mật, chặn URL metadata/SSRF/ngoài danh sách
    ở cả Lưu (PUT) lẫn Kiểm tra kết nối (POST /kiem-tra) trước khi gửi credential ra mạng."""
    c = _app("cau_hinh.sua")

    # 1) Chặn chuỗi dấu chấm che bí mật khi Lưu và khi Kiểm tra
    for chuoi_che in ("••••••••", "···abcd", "******"):
        r = c.put("/api/ket-noi/dich-vu/ghn", json={"gia_tri": {"GHN_TOKEN": chuoi_che}})
        assert r.status_code == 200 and r.json()["da_luu"] == [] and r.json()["hong"]
        r_k = c.post("/api/ket-noi/dich-vu/ghn/kiem-tra", json={"gia_tri": {"GHN_TOKEN": chuoi_che}})
        assert r_k.status_code == 422

    # 2) Chặn URL không hợp lệ / SSRF / ngoài danh sách khi Lưu
    for dv, khoa, bad_url in (
        ("ai", "OPENAI_BASE_URL", "http://api.openai.com/v1"),
        ("ai", "OPENAI_BASE_URL", "https://127.0.0.1/v1"),
        ("ai", "OPENAI_BASE_URL", "https://169.254.169.254/latest"),
        ("erpnext", "ERPNEXT_URL", "http://169.254.169.254/latest"),
        ("erpnext", "ERPNEXT_URL", "https://user:pass@erp.blanica.vn"),
        ("ghn", "GHN_API_URL", "https://evil.example/ghn"),
        ("ghtk", "GHTK_API_URL", "https://evil.example/ghtk"),
    ):
        r = c.put(f"/api/ket-noi/dich-vu/{dv}", json={"gia_tri": {khoa: bad_url}})
        assert r.status_code == 200 and r.json()["da_luu"] == [] and r.json()["hong"], (dv, khoa, bad_url)

    # 3) Chặn gửi credential sang đích không được phép khi bấm Kiểm tra kết nối chưa lưu
    da_goi_mang = []

    async def cam_goi(*a, **kw):
        da_goi_mang.append((a, kw))
        return True, "không được phép tới đây", 1

    monkeypatch.setattr(api_kn.ghn, "kiem_ket_noi", cam_goi)
    monkeypatch.setattr(api_kn.ghtk, "kiem_ket_noi", cam_goi)
    monkeypatch.setattr(api_kn.llm, "kiem_khoa", cam_goi)
    asyncio.run(cd.dat("GHN_TOKEN", "ghn-secret-token-1234", sua_boi="qt"))
    asyncio.run(cd.dat("GHTK_TOKEN", "ghtk-secret-token-1234", sua_boi="qt"))
    asyncio.run(cd.dat("OPENAI_API_KEY", "sk-openai-secret-1234", sua_boi="qt"))

    r1 = c.post("/api/ket-noi/dich-vu/ghn/kiem-tra", json={"gia_tri": {"GHN_API_URL": "https://attacker.example"}})
    r2 = c.post("/api/ket-noi/dich-vu/ghtk/kiem-tra", json={"gia_tri": {"GHTK_API_URL": "https://attacker.example"}})
    r3 = c.post("/api/ket-noi/dich-vu/ai/kiem-tra", json={"gia_tri": {
        "LLM_PROVIDER": "openai", "OPENAI_BASE_URL": "http://169.254.169.254/v1"}})
    assert r1.json()["ok"] is False and r2.json()["ok"] is False and r3.json()["ok"] is False
    assert da_goi_mang == [], "tuyệt đối không được gửi credential sang URL bị chặn"


# ------------------------------------------------------------------ bí mật đã lưu: không đường nào đọc lại

def test_webhook_van_chuyen_url_day_du_chi_hien_mot_lan_luc_sinh(kho, so_kiem, monkeypatch):
    """
    Luật 1 đầu `agent/api/integrations/ket_noi_tich_hop.py`: token webhook vận
    chuyển chỉ đi ra ĐÚNG lượt `PUT /van-chuyen/webhook` với `sinh_moi`, một lần.

    Nhánh KN-05.2 từng có `POST .../webhook/sao-chep-url` đọc lại token từ kho
    để "sao chép URL" — phiên quản trị bị chiếm là kẻ ấy giả được webhook của
    hãng (đánh dấu "hoàn về", cộng hàng vào kho) mà không để lại dấu. Test này
    giữ cho đường ấy không quay lại dưới một cái tên khác.
    """
    from agent.shipping import service as shipping_service

    ghi: list = []

    async def log_event(kind, **kw):
        ghi.append((kind, kw))

    _mock_tong_quan_deps(monkeypatch)
    monkeypatch.setattr(api_kn.db, "log_event", log_event)
    monkeypatch.setattr(kn.settings, "shipping_webhook_secret", "")
    monkeypatch.setattr(kn.settings, "public_base_url", "")
    c = _app("cau_hinh.sua")

    # Chưa có địa chỉ công khai: 422 và KHÔNG sinh token mồ côi (token không ai
    # từng thấy = webhook của hãng 401 mãi, chỉ gỡ được bằng cách sinh lại).
    r0 = c.put("/api/ket-noi/van-chuyen/webhook", json={"sinh_moi": True})
    assert r0.status_code == 422, r0.text
    assert "url_day_du_mot_lan" not in r0.text
    assert "SHIPPING_WEBHOOK_SECRET" not in kho.dong
    assert shipping_service.kiem_bi_mat_webhook({}, "bat-ky")[0] is False
    assert not [k for k, _ in ghi if k == "van_chuyen.cap_nhat_webhook"]

    r = c.put("/api/ket-noi/van-chuyen/webhook",
              json={"public_base_url": "https://cskh.vi-du.vn", "sinh_moi": True})
    assert r.status_code == 200, r.text
    assert r.headers.get("cache-control") == "no-store", "câu trả lời có token không được nằm trong cache"
    d = r.json()
    hang_co_bi_mat_url = {ma for ma, dv in kn.DICH_VU.items() if dv.webhook and dv.webhook.bi_mat_url}
    assert set(d["url_day_du_mot_lan"]) == hang_co_bi_mat_url == {"ghn", "ghtk"}
    url = d["url_day_du_mot_lan"]["ghn"]
    assert url.startswith("https://cskh.vi-du.vn/webhook/shipping/ghn?token=")
    token = url.split("?token=", 1)[1]
    assert len(token) >= 32
    assert d["url_day_du_mot_lan"]["ghtk"] == "https://cskh.vi-du.vn/webhook/shipping/ghtk?token=" + token
    # Token trong URL là token VỪA LƯU — kiểm bằng chính cổng canh webhook,
    # không đọc kho bí mật ra so.
    assert shipping_service.kiem_bi_mat_webhook({}, token) == (True, "")
    assert shipping_service.kiem_bi_mat_webhook({}, token[:-1] + ("A" if token[-1] != "A" else "B"))[0] is False
    assert all(token not in repr(x) for x in ghi), "token lọt vào sự kiện"
    assert all(token not in repr(x) for x in kho.lich_su), "token lọt vào lịch sử cấu hình"

    # Đọc lại: không đường nào. Tổng quan chỉ còn bốn ký tự cuối.
    g = c.get("/api/ket-noi")
    assert g.status_code == 200 and token not in g.text
    assert "url_day_du_mot_lan" not in g.text
    wh = next(x for x in g.json()["dich_vu"] if x["ma"] == "ghn")["webhook"]
    assert "co_the_sao_chep_url" not in wh
    assert wh["url"] == "https://cskh.vi-du.vn/webhook/shipping/ghn?token=···" + token[-4:]
    assert c.post("/api/ket-noi/van-chuyen/webhook/sao-chep-url",
                  json={"hang": "ghn"}).status_code in (404, 405)
    duong_doc_lai = [r_.path for r_ in api_kn.router.routes if "sao-chep" in r_.path or "url-day-du" in r_.path]
    assert duong_doc_lai == []

    # Chỉ lưu địa chỉ (không sinh mới): không trả token, không có khoá hiện-một-lần.
    r3 = c.put("/api/ket-noi/van-chuyen/webhook", json={"public_base_url": "https://khac.vi-du.vn"})
    assert r3.status_code == 200, r3.text
    assert "url_day_du_mot_lan" not in r3.json() and token not in r3.text
    assert shipping_service.kiem_bi_mat_webhook({}, token)[0] is True, "lưu địa chỉ không được đổi token"

    # Token người dùng TỰ GÕ: họ đã có trong tay, máy chủ không đọc lại cho họ.
    tu_go = "tu-go-" + "x" * 30
    r2 = c.put("/api/ket-noi/van-chuyen/webhook", json={"webhook_secret": tu_go})
    assert r2.status_code == 200, r2.text
    assert "url_day_du_mot_lan" not in r2.json() and tu_go not in r2.text
    assert r2.headers.get("cache-control") != "no-store"
    assert shipping_service.kiem_bi_mat_webhook({}, token)[0] is False, "token cũ phải chết khi đặt token mới"

    # Sinh lại: token MỚI, khác token trước — lối ra duy nhất khi lỡ mất URL.
    r4 = c.put("/api/ket-noi/van-chuyen/webhook", json={"sinh_moi": True})
    assert r4.status_code == 200, r4.text
    token_moi = r4.json()["url_day_du_mot_lan"]["ghn"].split("?token=", 1)[1]
    assert token_moi not in (token, tu_go) and tu_go not in r4.text
    assert r4.json()["url_day_du_mot_lan"]["ghn"].startswith("https://khac.vi-du.vn/webhook/shipping/ghn?token=")

    # Người chỉ có quyền đọc cấu hình: 403, không sinh gì.
    assert _app("cau_hinh.doc").put("/api/ket-noi/van-chuyen/webhook",
                                    json={"sinh_moi": True}).status_code == 403
    assert shipping_service.kiem_bi_mat_webhook({}, token_moi)[0] is True


def _gia_tri_bi_mat_mau(khoa: str) -> str:
    """Một giá trị bí mật hợp lệ, DÀI và không trùng ai, để tìm lại trong câu trả lời."""
    duoi = uuid4().hex
    if khoa == "GOOGLE_SERVICE_ACCOUNT_JSON":
        import json

        return json.dumps({"type": "service_account", "project_id": "kt",
                           "client_email": "kt@kt.iam.gserviceaccount.com",
                           "private_key": f"-----BEGIN PRIVATE KEY-----\nQUET{duoi}\n-----END PRIVATE KEY-----\n"})
    return f"QUET{khoa.replace('_', '')}{duoi}"[:120]


def test_khong_route_nao_duoi_ket_noi_tra_lai_bi_mat_da_luu(kho, so_kiem, monkeypatch):
    """
    Quét MỌI route của router `/api/ket-noi`: không câu trả lời nào (thân lẫn
    header) chứa giá trị một bí mật đang lưu. Ngoại lệ duy nhất của luật 1 —
    lượt `sinh_moi` — cũng chỉ mang token VỪA sinh, không mang bí mật nào đã
    lưu trước đó; sau lượt ấy token mới cũng thành "đã lưu" và bị quét tiếp.

    Bảng `goi` phải có một dòng cho TỪNG route. Thêm route mới dưới
    `/api/ket-noi` mà quên khai ở đây thì test đỏ — để route mới không lọt
    khỏi phép quét một cách im lặng (đó là cách `sao-chep-url` từng lọt).
    """
    import httpx

    _mock_tong_quan_deps(monkeypatch)

    async def log_event(kind, **kw):
        pass

    async def khong_don(_ma):
        return (0, 0)

    monkeypatch.setattr(api_kn.db, "log_event", log_event)
    monkeypatch.setattr(api_kn, "_dem_don_van_chuyen_csdl", khong_don)
    monkeypatch.setattr(kn.settings, "shipping_provider", "mock")

    # Bí mật đang lưu: mọi khoá bí mật của danh mục, thêm một bí mật chỉ nằm ở `.env`.
    bi_mat: dict[str, str] = {}
    for khoa, mo_ta in cd.DANH_MUC.items():
        if mo_ta.bi_mat:
            bi_mat[khoa] = _gia_tri_bi_mat_mau(khoa)
            asyncio.run(cd.dat(khoa, bi_mat[khoa], sua_boi="qt"))
    assert {"GHN_TOKEN", "GHTK_TOKEN", "ERPNEXT_API_SECRET", "SHIPPING_WEBHOOK_SECRET",
            "META_APP_SECRET", "OPENAI_API_KEY"} <= set(bi_mat)
    for khoa, v in (("ERPNEXT_URL", "https://erp.vi-du.vn"), ("GHN_SHOP_ID", "4242"),
                    ("PUBLIC_BASE_URL", "https://cskh.vi-du.vn"), ("LLM_PROVIDER", "openai")):
        asyncio.run(cd.dat(khoa, v, sua_boi="qt"))
    monkeypatch.setattr(kn.settings, "zalo_oa_secret_key", "")
    can_tim: list[str] = [v for v in bi_mat.values()]
    # Khoá riêng của tài khoản dịch vụ Google nằm TRONG chuỗi JSON: tìm cả mảnh ấy.
    can_tim += [x for x in bi_mat["GOOGLE_SERVICE_ACCOUNT_JSON"].split("\\n") if x.startswith("QUET")]

    # Dịch vụ ngoài "vọng lại" khoá trong thông báo lỗi — chuyện có thật với
    # thư viện HTTP và vài nhà cung cấp; câu trả lời vẫn không được mang khoá.
    async def ghn_kiem(*, token, shop_id, **kw):
        return False, f"401 token {token} sai", 9

    async def ghtk_kiem(*, token, ma_doi_tac="", **kw):
        return False, f"GHTK từ chối {token}", 7

    async def kiem_khoa(*, api_key="", **kw):
        return False, f"Incorrect API key provided: {api_key}", 5

    def erp_tu_choi(req):
        return httpx.Response(401, text="sai " + req.headers.get("authorization", ""))

    goc_client = httpx.AsyncClient

    class _Client(goc_client):
        def __init__(self, **kw):
            super().__init__(transport=httpx.MockTransport(erp_tu_choi), **kw)

    monkeypatch.setattr(api_kn.ghn, "kiem_ket_noi", ghn_kiem)
    monkeypatch.setattr(api_kn.ghtk, "kiem_ket_noi", ghtk_kiem)
    monkeypatch.setattr(api_kn.llm, "kiem_khoa", kiem_khoa)
    monkeypatch.setattr(api_kn.httpx, "AsyncClient", _Client)

    # Ba đường đọc sổ cần CSDL: thay bằng chính những gì các lượt ghi ở trên
    # vừa đưa vào sổ giả, để phép quét soi đúng thứ một người sẽ đọc lại.
    async def doc_lich_su(**kw):
        return [dict(x, account_id=None) for x in kho.lich_su]

    async def lich_su_webhook(**kw):
        return {"goi_vao": [{"dich_vu": "ghn", "duong": "/webhook/shipping/ghn", "ma_http": 401,
                             "loi": "Bí mật webhook không đúng"}], "tin_da_nhan": []}

    async def dong_thoi_gian(account_id, **kw):
        return [dict(x, loai="cau_hinh") for x in kho.lich_su]

    monkeypatch.setattr(kn, "doc_lich_su", doc_lich_su)
    monkeypatch.setattr(kn, "lich_su_webhook", lich_su_webhook)
    monkeypatch.setattr(kn, "dong_thoi_gian", dong_thoi_gian)

    tk_id = uuid4()

    class _TaiKhoan:
        id = tk_id
        display_name = "Trang BLANICA"
        channel = api_kn.Channel.FACEBOOK

    class _KhoTaiKhoan:
        async def list_for_user(self, _uid, *, is_admin):
            return [_TaiKhoan()]

    async def fetchrow(_sql, *_a):
        return {"channel": "facebook", "display_name": "Trang BLANICA"}

    async def execute(_sql, *_a):
        return "UPDATE 1"

    monkeypatch.setattr(api_kn.db, "fetchrow", fetchrow)
    monkeypatch.setattr(api_kn.db, "execute", execute)

    app = FastAPI()
    app.include_router(api_kn.router)
    app.dependency_overrides[nguoi_da_dang_nhap] = lambda: nguoi_thu(
        "cau_hinh.sua", "kenh.doc", "kenh.sua", ten="qt", id=uuid4())
    app.dependency_overrides[api_kn.get_account_repository] = lambda: _KhoTaiKhoan()
    c = TestClient(app)

    P = "/api/ket-noi"
    # (phương thức, mẫu đường của router) -> [(đường thật, thân JSON hoặc None), ...]
    doc: dict[tuple[str, str], list[tuple[str, dict | None]]] = {
        ("GET", P): [(P, None)],
        ("GET", f"{P}/ai"): [(f"{P}/ai", None)],
        ("GET", f"{P}/webhook"): [(f"{P}/webhook?dich_vu=ghn", None)],
        ("GET", f"{P}/lich-su/dich-vu"): [(f"{P}/lich-su/dich-vu", None)],
        ("GET", f"{P}/lich-su"): [(f"{P}/lich-su", None)],
        ("GET", f"{P}/kenh/{{account_id}}/dong-thoi-gian"): [(f"{P}/kenh/{tk_id}/dong-thoi-gian", None)],
        ("POST", f"{P}/dich-vu/{{ma}}/kiem-tra"): [
            (f"{P}/dich-vu/{ma}/kiem-tra", {"gia_tri": {}}) for ma in ("ghn", "ghtk", "erpnext", "ai")
        ],
    }
    ghi: dict[tuple[str, str], list[tuple[str, dict | None]]] = {
        ("PUT", f"{P}/dich-vu/{{ma}}"): [
            (f"{P}/dich-vu/ghn", {"gia_tri": {"GHN_SHOP_ID": "5151"}, "xac_nhan_anh_huong": True}),
            # Gõ lại chính bí mật đang lưu: câu trả lời cũng không được vọng nó ra.
            (f"{P}/dich-vu/erpnext", {"gia_tri": {"ERPNEXT_API_SECRET": bi_mat["ERPNEXT_API_SECRET"]}}),
        ],
        ("DELETE", f"{P}/dich-vu/{{ma}}/{{khoa}}"): [(f"{P}/dich-vu/ghtk/GHTK_KHO_ID", None)],
        ("PUT", f"{P}/van-chuyen/su-dung"): [(f"{P}/van-chuyen/su-dung", {"hang": "none", "xac_nhan": True})],
        ("PUT", f"{P}/kenh/{{account_id}}/tuy-chon"): [
            (f"{P}/kenh/{tk_id}/tuy-chon", {"an_binh_luan_co_sdt": "bat"})],
        ("PUT", f"{P}/van-chuyen/webhook"): [
            (f"{P}/van-chuyen/webhook", {"public_base_url": "https://cskh2.vi-du.vn"}),
            (f"{P}/van-chuyen/webhook", {"sinh_moi": True}),
        ],
    }
    route_that = {(m, r.path) for r in api_kn.router.routes for m in r.methods}
    assert set(doc) | set(ghi) == route_that, (
        "route dưới /api/ket-noi chưa được quét (hoặc đã bỏ mà bảng còn giữ): "
        f"{sorted(route_that ^ (set(doc) | set(ghi)))} — khai nó vào bảng `doc`/`ghi` của test này"
    )

    da_quet: list[str] = []

    def quet(bang) -> list:
        ra = []
        for (phuong_thuc, _mau), ds in bang.items():
            for duong, than in ds:
                r = c.request(phuong_thuc, duong, json=than)
                # 4xx/5xx thì handler chưa chạy tới chỗ trả dữ liệu — quét nó là xanh giả.
                assert r.status_code == 200, (phuong_thuc, duong, r.status_code, r.text[:300])
                dau = r.text + " " + " ".join(r.headers.values())
                for v in can_tim:
                    assert v not in dau, f"{phuong_thuc} {duong} trả lại một bí mật đã lưu (…{v[-4:]})"
                da_quet.append(f"{phuong_thuc} {duong}")
                ra.append(r)
        return ra

    quet(doc)
    tra_loi_ghi = quet(ghi)
    # Lượt `sinh_moi` (lời gọi cuối của bảng `ghi`) là chỗ DUY NHẤT một token đi ra,
    # và nó phải là token MỚI: từ đây nó cũng là bí mật đã lưu.
    co_url = [r for r in tra_loi_ghi if "url_day_du_mot_lan" in r.text]
    assert len(co_url) == 1 and co_url[0] is tra_loi_ghi[-1]
    token_moi = co_url[0].json()["url_day_du_mot_lan"]["ghn"].split("?token=", 1)[1]
    assert token_moi != bi_mat["SHIPPING_WEBHOOK_SECRET"]
    can_tim.append(token_moi)
    can_tim.remove(bi_mat["SHIPPING_WEBHOOK_SECRET"])      # đã bị thay, không còn là bí mật đang lưu

    quet(doc)
    quet({k: [x for x in v if (x[1] or {}).get("sinh_moi") is not True] for k, v in ghi.items()})
    assert len(da_quet) >= 2 * len(route_that)
