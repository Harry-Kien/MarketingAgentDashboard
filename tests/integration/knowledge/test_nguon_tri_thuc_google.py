"""
BA-AI-01 / BA-AI-02: nguồn tri thức Google, metadata INT-01, chốt KD-01.

Google được GIẢ LẬP bằng `httpx.MockTransport` — không test nào ra mạng.
Khoá service account là một cặp RSA sinh tại chỗ: chữ ký JWT là thật, chỉ
máy chủ Google là giả.
"""
from __future__ import annotations

import asyncio
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import parse_qs
from uuid import UUID, uuid4

import asyncpg
import httpx
import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import FastAPI
from fastapi.testclient import TestClient

from agent import cau_hinh_dong, db
from agent.api.knowledge import nguon_tri_thuc_api, tri_thuc_api
from agent.api.routes import nguoi_da_dang_nhap
from agent.config import settings
from agent.tri_thuc import rag
from agent.migrations.runner import apply_all
from agent.tri_thuc import dong_bo_google, google_api, kd01
from tests.conftest import nguoi_thu
from scripts.maintenance import san_sang as ss

SCHEMA = Path(__file__).resolve().parents[3] / "agent" / "schema.sql"

_RIENG = rsa.generate_private_key(public_exponent=65537, key_size=2048)
PEM = _RIENG.private_bytes(
    serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
    serialization.NoEncryption(),
).decode()
EMAIL = "tri-thuc@du-an-thu.iam.gserviceaccount.com"
KHOA_JSON = json.dumps({
    "type": "service_account", "client_email": EMAIL, "private_key": PEM,
    # Cố ý trỏ token_uri ra máy chủ lạ: mã phải BỎ QUA nó.
    "token_uri": "https://ke-gian.example/token",
})
TOKEN = "ya29.token-gia-lap-khong-duoc-vao-url"

DOC_ID = "docAAAAAAAAAAAA1"
SHEET_ID = "sheetBBBBBBBBBB2"
FOLDER_ID = "folderCCCCCCCCC3"


class GoogleGia:
    """Máy chủ Google giả: tệp, thư mục, lỗi theo từng tệp."""

    def __init__(self) -> None:
        self.tep: dict[str, dict] = {}
        self.thu_muc: dict[str, list[str]] = {}
        self.loi: dict[str, tuple[int, dict]] = {}
        self.yeu_cau: list[httpx.Request] = []
        self.assertion: str | None = None

    def them(self, ma: str, ten: str, mime: str, *, van_ban: str = "",
             bang: dict[str, list[list[str]]] | None = None, version: int = 1) -> None:
        self.tep[ma] = {"id": ma, "name": ten, "mimeType": mime, "version": str(version),
                        "webViewLink": f"https://docs.google.com/x/{ma}/edit",
                        "van_ban": van_ban, "bang": bang or {}}

    def handler(self, req: httpx.Request) -> httpx.Response:
        self.yeu_cau.append(req)
        url = str(req.url)
        if url.startswith(google_api.TOKEN_URI):
            form = parse_qs(req.content.decode())
            self.assertion = form["assertion"][0]
            return httpx.Response(200, json={"access_token": TOKEN, "expires_in": 3600})
        assert req.headers.get("Authorization") == f"Bearer {TOKEN}"
        duong = req.url.path
        if duong == "/drive/v3/files":
            q = req.url.params["q"]
            cha = q.split("'")[1]
            return httpx.Response(200, json={"files": [
                {k: v for k, v in self.tep[m].items() if k not in ("van_ban", "bang")}
                for m in self.thu_muc.get(cha, []) if m in self.tep
            ]})
        phan = duong.split("/")
        ma = phan[4] if duong.startswith("/drive/v3/files/") else phan[3]
        if ma in self.loi:
            ma_http, than = self.loi[ma]
            return httpx.Response(ma_http, json=than)
        if ma not in self.tep:
            return httpx.Response(404, json={"error": {"message": "File not found"}})
        t = self.tep[ma]
        if duong.endswith("/export") or req.url.params.get("alt") == "media":
            return httpx.Response(200, text=t["van_ban"])
        if duong.endswith("values:batchGet"):
            return httpx.Response(200, json={"valueRanges": [
                {"range": f"'{ten}'!A1:Z100", "values": hang} for ten, hang in t["bang"].items()
            ]})
        if duong.startswith("/v4/spreadsheets/"):
            return httpx.Response(200, json={"sheets": [
                {"properties": {"title": ten}} for ten in t["bang"]
            ]})
        return httpx.Response(200, json={k: v for k, v in t.items() if k not in ("van_ban", "bang")})


@pytest.fixture
def google(monkeypatch):
    gg = GoogleGia()
    monkeypatch.setattr(settings, "google_service_account_json", KHOA_JSON)
    monkeypatch.setattr(
        google_api, "tao_client",
        lambda: httpx.AsyncClient(transport=httpx.MockTransport(gg.handler)),
    )
    google_api.xoa_cache_token()
    yield gg
    google_api.xoa_cache_token()


async def _codec(conn: asyncpg.Connection) -> None:
    await conn.set_type_codec("jsonb", encoder=json.dumps, decoder=json.loads,
                              schema="pg_catalog")


class DemEmbed:
    def __init__(self) -> None:
        self.so_lan = 0

    async def __call__(self, texts: list[str], *, query: bool = False) -> list[list[float]]:
        if not query:
            self.so_lan += 1
        return [[1.0] + [0.0] * (rag.EMBED_DIM - 1) for _ in texts]


async def _mo(url: str) -> asyncpg.Pool:
    conn = await asyncpg.connect(url)
    try:
        await conn.execute(SCHEMA.read_text(encoding="utf-8"))
        await apply_all(conn)
    finally:
        await conn.close()
    pool = await asyncpg.create_pool(url, min_size=1, max_size=6, init=_codec)
    db._pool = pool
    return pool


async def _them_nguon(loai: str, ma: str, **them) -> UUID:
    cot = {"ten": f"Nguồn {ma}", "loai": loai, "ma_ngoai": ma, **them}
    ten_cot = ", ".join(cot)
    dau = ", ".join(f"${i}" for i in range(1, len(cot) + 1))
    row = await db.fetchrow(
        f"INSERT INTO nguon_tri_thuc ({ten_cot}) VALUES ({dau}) RETURNING id", *cot.values())
    assert row is not None
    return row["id"]


async def _nguon(nid: UUID) -> dict:
    row = await db.fetchrow("SELECT * FROM nguon_tri_thuc WHERE id=$1", nid)
    assert row is not None
    return row


async def _tim(ma: str, **kw) -> list[rag.Passage]:
    """Đoạn CHỨA mã đánh dấu. Vector giả giống hệt nhau nên retrieve trả mọi
    đoạn hợp lệ — lọc theo nội dung để biết đoạn CẦN TÌM có lọt qua không."""
    return [h for h in await rag.retrieve(ma, k=50, min_score=0, **kw) if ma in h.content]


def _chay(url: str, kich_ban) -> None:
    async def run():
        pool = await _mo(url)
        try:
            await kich_ban()
        finally:
            db._pool = None
            await pool.close()
    asyncio.run(run())


# --------------------------------------------------------------------------
#  Phần thuần: KD-01, liên kết, khoá, token
# --------------------------------------------------------------------------

def test_kd01_loc_dong_gia_ton_km_giu_noi_dung_tu_van():
    van_ban = (
        "Serum Phục Hồi B5\n"
        "Phù hợp da nhạy cảm, da sau mụn.\n"
        "Giá bán: 350.000đ\n"
        "Giảm 20% cho đơn đầu tiên với voucher CHAO20\n"
        "Tồn kho: 25 chai\n"
        "Còn 99k khi mua combo\n"
        "Dùng 2 lần mỗi ngày, sáng và tối. Giá trị dưỡng ẩm cao.\n"
    )
    kq = kd01.loc_van_ban(van_ban)
    assert "Phù hợp da nhạy cảm" in kq.van_ban
    assert "Dùng 2 lần mỗi ngày" in kq.van_ban          # "giá trị" không phải giá
    for cam in ("350.000", "voucher", "Tồn kho", "99k"):
        assert cam not in kq.van_ban
    assert len(kq.da_bo) == 4
    assert kd01.vi_pham(kq.van_ban) == []
    assert kd01.vi_pham("Giá 1.200.000 ₫") != []


def test_kd01_bang_bo_cot_thuong_mai_va_lay_ma_hang():
    hang = [
        ["SKU", "Tên", "Giá bán", "Tồn kho", "Công dụng", "Ghi chú"],
        ["SR01", "Serum B5", "350000", "25", "Phục hồi da", "đang giảm còn 299k"],
        ["KD02", "Kem dưỡng", "420000", "0", "Cấp ẩm", ""],
    ]
    kq = kd01.loc_bang("Tư vấn", hang)
    assert "350000" not in kq.van_ban and "420000" not in kq.van_ban
    assert "Phục hồi da" in kq.van_ban and "Cấp ẩm" in kq.van_ban
    assert "299k" not in kq.van_ban
    assert kq.item_codes == ["SR01", "KD02"]
    assert any("Giá bán" in b for b in kq.da_bo) and any("Tồn kho" in b for b in kq.da_bo)
    assert kd01.vi_pham(kq.van_ban) == []


def test_phan_tich_lien_ket_google():
    assert google_api.phan_tich_lien_ket(
        f"https://docs.google.com/document/d/{DOC_ID}/edit#heading=h.1") == ("google_docs", DOC_ID)
    assert google_api.phan_tich_lien_ket(
        f"https://docs.google.com/spreadsheets/d/{SHEET_ID}/edit#gid=0") == ("google_sheets", SHEET_ID)
    assert google_api.phan_tich_lien_ket(
        f"https://drive.google.com/drive/u/0/folders/{FOLDER_ID}") == ("google_drive", FOLDER_ID)
    assert google_api.phan_tich_lien_ket(DOC_ID, "google_docs") == ("google_docs", DOC_ID)
    with pytest.raises(ValueError):
        google_api.phan_tich_lien_ket(DOC_ID)                 # id trần thiếu loại
    with pytest.raises(ValueError):
        google_api.phan_tich_lien_ket(
            f"https://docs.google.com/document/d/{DOC_ID}", "google_sheets")
    with pytest.raises(ValueError):
        google_api.phan_tich_lien_ket("https://example.com/x")


def test_khoa_chua_cau_hinh_tat_gon_va_noi_ro(monkeypatch):
    monkeypatch.setattr(settings, "google_service_account_json", "")
    tt = google_api.trang_thai_cau_hinh()
    assert tt["san_sang"] is False and "Chưa cấu hình" in tt["ly_do"]
    for hong in ("khong-phai-json", json.dumps({"type": "user"}),
                 json.dumps({"type": "service_account", "client_email": EMAIL})):
        with pytest.raises(google_api.GoogleChuaCauHinh):
            google_api.doc_khoa(hong)
    # Lưu trên dashboard cũng bị chặn ngay lúc lưu, không đợi lượt đồng bộ.
    with pytest.raises(cau_hinh_dong.KhoaKhongHopLe):
        cau_hinh_dong.kiem_gia_tri("GOOGLE_SERVICE_ACCOUNT_JSON", "AIzaKhoaApiDanNham")
    assert cau_hinh_dong.kiem_gia_tri("GOOGLE_SERVICE_ACCOUNT_JSON", KHOA_JSON) == KHOA_JSON
    assert cau_hinh_dong.DANH_MUC["GOOGLE_SERVICE_ACCOUNT_JSON"].bi_mat is True


def test_token_ky_jwt_that_khong_vao_url_va_bo_qua_token_uri_la(google):
    async def run():
        async with google_api.tao_client() as c:
            tk = await google_api.lay_token(c)
            tk2 = await google_api.lay_token(c)          # lấy từ cache
        return tk, tk2
    tk, tk2 = asyncio.run(run())
    assert tk == tk2 == TOKEN
    assert len(google.yeu_cau) == 1
    assert str(google.yeu_cau[0].url) == google_api.TOKEN_URI   # không phải ke-gian.example
    claims = jwt.decode(google.assertion, _RIENG.public_key(), algorithms=["RS256"],
                        audience=google_api.TOKEN_URI)
    assert claims["iss"] == EMAIL and "readonly" in claims["scope"]
    assert "drive.file" not in claims["scope"]


def test_loi_google_phan_biet_mat_quyen_voi_tam_thoi(google):
    google.loi["a" * 12] = (404, {"error": {"message": "not found"}})
    google.loi["b" * 12] = (403, {"error": {"message": "denied", "errors": [{"reason": "forbidden"}]}})
    google.loi["c" * 12] = (403, {"error": {"message": "slow", "errors": [{"reason": "userRateLimitExceeded"}]}})
    google.loi["d" * 12] = (503, {"error": {"message": "down"}})

    async def run():
        async with google_api.tao_client() as c:
            p = google_api.PhienGoogle(c, await google_api.lay_token(c))
            ra = {}
            for k in "abcd":
                try:
                    await p.thong_tin(k * 12)
                except google_api.LoiGoogle as exc:
                    ra[k] = exc.vinh_vien
            return ra
    assert asyncio.run(run()) == {"a": True, "b": True, "c": False, "d": False}
    for r in google.yeu_cau:
        assert TOKEN not in str(r.url)


def test_san_sang_noi_ro_tung_trang_thai():
    chua = {"san_sang": False, "ly_do": "Chưa cấu hình service account Google"}
    co = {"san_sang": True, "ly_do": None}
    assert ss.doc_nguon_google(0, chua, [], None)["muc"] == ss.DU
    m = ss.doc_nguon_google(2, chua, [], None)
    assert m["muc"] == ss.CANH_BAO and "CHƯA CẤU HÌNH" in m["ghi"]
    m = ss.doc_nguon_google(2, co, ["Sổ tay"], 1.0)
    assert m["muc"] == ss.CANH_BAO and "Sổ tay" in m["ghi"]
    assert ss.doc_nguon_google(2, co, [], 60.0)["muc"] == ss.CANH_BAO
    assert ss.doc_nguon_google(2, co, [], None)["muc"] == ss.CANH_BAO
    assert ss.doc_nguon_google(2, co, [], 1.0)["muc"] == ss.DU


def test_vong_nen_duoc_dung_trong_lifespan():
    import inspect

    import agent.main as main

    src = inspect.getsource(main.lifespan)
    assert "_nen(_vong_tri_thuc(" in src


# --------------------------------------------------------------------------
#  Postgres thật: đồng bộ, idempotent, thay thế, xoá, KD-01, lọc RAG
# --------------------------------------------------------------------------

def test_dong_bo_tu_dong_idempotent_thay_the_va_mat_tep(csdl_kiem_thu, google, monkeypatch):
    dem = DemEmbed()
    monkeypatch.setattr(rag, "embed", dem)
    google.them(DOC_ID, "Chính sách đổi trả", google_api.MIME_DOC, version=7,
                van_ban="doitra_v1 Đổi trả trong 7 ngày nếu còn tem nhãn.\n\nLiên hệ hotline.")

    async def kich_ban():
        nid = await _them_nguon("google_docs", DOC_ID, che_do_xuat_ban="tu_dong")
        kq = await dong_bo_google.dong_bo_nguon(nid)
        assert kq["trang_thai"] == "ok" and kq["tao_moi"] == 1 and kq["da_xuat_ban"] == 1
        hits = await _tim("doitra_v1")
        assert hits and hits[0].source == f"google:{nid}:{DOC_ID}"
        doc = await db.fetchrow("SELECT * FROM documents WHERE nguon_tri_thuc_id=$1", nid)
        assert doc["source_type"] == "google_docs" and doc["source_ref"] == DOC_ID
        assert doc["external_source_uri"].endswith(f"{DOC_ID}/edit")
        v1 = await db.fetchrow("SELECT * FROM document_versions WHERE document_id=$1", doc["id"])
        assert v1["source_version"] == "7" and len(v1["content_hash"]) == 64

        # Lần hai, nội dung y nguyên: không nhúng lại, không phiên bản mới.
        nhung_truoc = dem.so_lan
        kq = await dong_bo_google.dong_bo_nguon(nid)
        assert kq["khong_doi"] == 1 and kq["tao_moi"] == kq["cap_nhat"] == 0
        assert dem.so_lan == nhung_truoc
        so_ban = await db.fetchrow(
            "SELECT count(*) AS n FROM document_versions WHERE document_id=$1", doc["id"])
        assert so_ban["n"] == 1

        # Nội dung đổi: phiên bản mới xuất bản, bản cũ superseded_at, RAG chỉ thấy bản mới.
        google.them(DOC_ID, "Chính sách đổi trả", google_api.MIME_DOC, version=8,
                    van_ban="doitra_v2 Đổi trả trong 14 ngày nếu còn tem nhãn.")
        kq = await dong_bo_google.dong_bo_nguon(nid)
        assert kq["cap_nhat"] == 1 and kq["da_xuat_ban"] == 1
        cu = await db.fetchrow("SELECT * FROM document_versions WHERE id=$1", v1["id"])
        assert cu["status"] == "superseded" and cu["superseded_at"] is not None
        assert await _tim("doitra_v1") == []
        assert await _tim("doitra_v2")

        # Lỗi tạm thời (503): KHÔNG lưu trữ gì, nhưng nguồn báo lỗi rõ.
        google.loi[DOC_ID] = (503, {"error": {"message": "backend error"}})
        kq = await dong_bo_google.dong_bo_nguon(nid)
        assert kq["trang_thai"] == "loi" and "503" in kq["loi_cuoi"]
        n = await _nguon(nid)
        assert n["trang_thai"] == "loi" and "503" in n["loi_cuoi"]
        assert await _tim("doitra_v2")

        # Tệp bị xoá trên Google (404): lưu trữ, ra khỏi RAG, lỗi hiện rõ.
        google.loi[DOC_ID] = (404, {"error": {"message": "File not found"}})
        kq = await dong_bo_google.dong_bo_nguon(nid)
        assert kq["trang_thai"] == "loi" and kq["luu_tru"] == ["Chính sách đổi trả"]
        doc = await db.fetchrow("SELECT * FROM documents WHERE nguon_tri_thuc_id=$1", nid)
        assert doc["lifecycle_status"] == "archived" and doc["luu_tru_ly_do"] == "nguon_mat"
        assert await _tim("doitra_v2") == []
        su_kien = await db.fetchrow(
            "SELECT count(*) AS n FROM events WHERE kind='tri_thuc.dong_bo_loi' AND ref_id=$1", nid)
        assert su_kien["n"] >= 2

        # Tệp quay lại (chia sẻ lại): tài liệu tự trở về, không băm lại.
        del google.loi[DOC_ID]
        nhung_truoc = dem.so_lan
        kq = await dong_bo_google.dong_bo_nguon(nid)
        assert kq["trang_thai"] == "ok" and dem.so_lan == nhung_truoc
        assert await _tim("doitra_v2")

        # Nguồn không kẹt ở dang_dong_bo sau bất kỳ lượt nào.
        assert (await _nguon(nid))["trang_thai"] != "dang_dong_bo"

    _chay(csdl_kiem_thu, kich_ban)


def test_can_duyet_kd01_va_cam_sua_tay(csdl_kiem_thu, google, monkeypatch):
    monkeypatch.setattr(rag, "embed", DemEmbed())
    google.them(SHEET_ID, "Bảng tư vấn", google_api.MIME_SHEET, bang={"Tư vấn": [
        ["SKU", "Tên", "Giá bán", "Công dụng"],
        ["SR01", "Serum B5", "350000", "tuvan_b5 Phục hồi hàng rào da"],
    ]})

    async def kich_ban():
        nid = await _them_nguon("google_sheets", SHEET_ID, che_do_xuat_ban="can_duyet",
                                item_codes=["CHUNG"])
        kq = await dong_bo_google.dong_bo_nguon(nid)
        assert kq["cho_duyet"] == 1 and kq["da_xuat_ban"] == 0
        assert kq["trang_thai"] == "canh_bao" and kq["kd01"]          # đã bỏ cột giá
        n = await _nguon(nid)
        assert "KD-01" in n["loi_cuoi"]
        assert await _tim("tuvan_b5") == []                          # nháp chưa vào RAG
        doc = await db.fetchrow("SELECT * FROM documents WHERE nguon_tri_thuc_id=$1", nid)
        assert set(doc["item_codes"]) == {"CHUNG", "SR01"}
        nhap = await db.fetchrow(
            "SELECT * FROM document_versions WHERE id=$1", doc["current_draft_version_id"])
        assert "350000" not in nhap["content"] and "tuvan_b5" in nhap["content"]

        # Người duyệt xuất bản; giá vẫn không có trong kho.
        await rag.publish_version(document_id=doc["id"], version_id=nhap["id"],
                                  account_id=None, actor="duyet")
        hits = await _tim("tuvan_b5")
        assert hits and all("350000" not in h.content for h in hits)

        # Chốt 2 trong save_draft: nạp nguồn Google còn dòng giá -> từ chối.
        with pytest.raises(rag.KD01ViPham):
            await rag.save_draft(
                title="Lọt giá", source="google:x:y", text="Serum B5 giá 350.000đ một chai.",
                account_id=None, actor="t",
                meta=rag.MetaNguon(source_type="google_docs", content_hash="h" * 64),
            )
        # BA-AI-02: không sửa tay tài liệu đồng bộ (sửa ở tài liệu gốc).
        with pytest.raises(rag.KnowledgeConflict):
            await rag.save_draft(title="Sửa tay", source=doc["source"],
                                 text="Nội dung sửa tay đủ dài để lưu.", account_id=None,
                                 actor="t", document_id=doc["id"])
        with pytest.raises(rag.KnowledgeConflict):
            await rag.rollback_version(document_id=doc["id"], source_version_id=nhap["id"],
                                       account_id=None, actor="t")

        # Chuyển nguồn sang tự động: lượt sau xuất bản nháp đang chờ (nếu có).
        await db.execute("UPDATE nguon_tri_thuc SET che_do_xuat_ban='tu_dong' WHERE id=$1", nid)
        kq = await dong_bo_google.dong_bo_nguon(nid)
        assert kq["khong_doi"] == 1

    _chay(csdl_kiem_thu, kich_ban)


def test_rag_loc_audience_hieu_luc_ngay_trong_sql(csdl_kiem_thu, monkeypatch):
    monkeypatch.setattr(rag, "embed", DemEmbed())
    bay_gio = datetime.now(timezone.utc)

    async def nap(ma: str, **meta) -> None:
        nhap = await rag.save_draft(
            title=ma, source=f"dashboard:{ma}", text=f"{ma} noi dung tai lieu du dai de nap.",
            account_id=None, actor="t", meta=rag.MetaNguon(**meta) if meta else None)
        await rag.publish_version(document_id=nhap["document_id"],
                                  version_id=nhap["version_id"], account_id=None, actor="t")

    async def kich_ban():
        await nap("congkhai_x")
        await nap("noibo_x", audience_scope="internal_only")
        await nap("chuatoi_x", effective_from=bay_gio + timedelta(days=3))
        await nap("hethan_x", effective_to=bay_gio - timedelta(days=1))
        await nap("danghl_x", effective_from=bay_gio - timedelta(days=1),
                  effective_to=bay_gio + timedelta(days=1))
        assert await _tim("congkhai_x")
        assert await _tim("danghl_x")
        assert await _tim("noibo_x") == []                     # mặc định là góc nhìn khách
        assert await _tim("noibo_x", gom_noi_bo=True)
        assert await _tim("chuatoi_x") == []
        assert await _tim("hethan_x") == []
        # superseded_at là điều kiện riêng trong SQL, không chỉ dựa vào status.
        await db.execute(
            "UPDATE document_versions v SET superseded_at=now() FROM documents d "
            "WHERE d.id=v.document_id AND d.title='congkhai_x'")
        assert await _tim("congkhai_x") == []

    _chay(csdl_kiem_thu, kich_ban)


def test_thu_muc_drive_tep_bi_go_va_dinh_dang_chua_ho_tro(csdl_kiem_thu, google, monkeypatch):
    monkeypatch.setattr(rag, "embed", DemEmbed())
    google.them(FOLDER_ID, "Thư mục tri thức", google_api.MIME_THU_MUC)
    google.them("tep1AAAAAAAAAA", "Hướng dẫn dùng", google_api.MIME_DOC,
                van_ban="huongdan_x Thoa một lớp mỏng sau bước toner.")
    google.them("tep2BBBBBBBBBB", "Ghi chú nội bộ.txt", "text/plain",
                van_ban="ghichu_x Quy trình xử lý khiếu nại cho nhân viên.")
    google.them("tep3CCCCCCCCCC", "Catalogue.pdf", "application/pdf")
    google.thu_muc[FOLDER_ID] = ["tep1AAAAAAAAAA", "tep2BBBBBBBBBB", "tep3CCCCCCCCCC"]

    async def kich_ban():
        nid = await _them_nguon("google_drive", FOLDER_ID, che_do_xuat_ban="tu_dong",
                                audience_scope="internal_only")
        kq = await dong_bo_google.dong_bo_nguon(nid)
        assert kq["tao_moi"] == 2 and kq["da_xuat_ban"] == 2
        assert any("Catalogue.pdf" in b for b in kq["bo_qua"])     # báo, không lặng lẽ
        assert kq["trang_thai"] == "canh_bao"
        assert await _tim("huongdan_x") == []                      # nguồn nội bộ
        assert await _tim("huongdan_x", gom_noi_bo=True)

        # Đổi nguồn sang công khai có hiệu lực NGAY, không chờ đồng bộ.
        await db.execute(
            "UPDATE nguon_tri_thuc SET audience_scope='customer_public' WHERE id=$1", nid)
        await dong_bo_google.ap_meta_nguon(nid)
        assert await _tim("huongdan_x")

        # Gỡ tệp khỏi thư mục: chỉ tệp đó bị lưu trữ.
        google.thu_muc[FOLDER_ID] = ["tep1AAAAAAAAAA", "tep3CCCCCCCCCC"]
        kq = await dong_bo_google.dong_bo_nguon(nid)
        assert kq["luu_tru"] == ["Ghi chú nội bộ.txt"]
        assert await _tim("huongdan_x")
        assert await _tim("ghichu_x", gom_noi_bo=True) == []

    _chay(csdl_kiem_thu, kich_ban)


def test_chua_cau_hinh_nguon_bao_loi_ro_va_vong_nen_ghi_nhip(csdl_kiem_thu, monkeypatch):
    monkeypatch.setattr(settings, "google_service_account_json", "")

    async def kich_ban():
        nid = await _them_nguon("google_docs", DOC_ID)
        kq = await dong_bo_google.dong_bo_nguon(nid)
        assert kq["trang_thai"] == "loi" and "Chưa cấu hình" in kq["loi_cuoi"]
        ket = await dong_bo_google.dong_bo_den_han()
        assert ket == {"chua_cau_hinh": True, "so_nguon": 1}
        await dong_bo_google._nhip("w1", ket)
        nhip = await db.fetchrow(
            "SELECT detail FROM worker_heartbeats WHERE worker_name=$1", dong_bo_google.WORKER)
        assert nhip["detail"]["chua_cau_hinh"] is True

    _chay(csdl_kiem_thu, kich_ban)


# --------------------------------------------------------------------------
#  API: quyền, phạm vi, chốt sửa tay
# --------------------------------------------------------------------------

def test_api_nguon_quyen_dong_bo_va_xoa(csdl_kiem_thu, google, monkeypatch):
    monkeypatch.setattr(rag, "embed", DemEmbed())
    google.them(DOC_ID, "Sổ tay tư vấn", google_api.MIME_DOC,
                van_ban="sotay_x Hướng dẫn chọn sản phẩm theo loại da.")
    account_id, user_id = uuid4(), uuid4()
    nguoi = {"v": nguoi_thu("cau_hinh.doc", id=user_id, ten="xem")}
    app = FastAPI()
    app.include_router(tri_thuc_api.router)
    app.include_router(nguon_tri_thuc_api.router)
    app.dependency_overrides[nguoi_da_dang_nhap] = lambda: nguoi["v"]

    @app.on_event("startup")
    async def startup():
        await _mo(csdl_kiem_thu)
        async with db.pool().acquire() as conn:
            await conn.execute(
                "INSERT INTO nguoi_dung (id, ten_dang_nhap, mat_khau_bam, ho_ten, vai_tro) "
                "VALUES ($1,'u','x','U','nhan_vien')", user_id)
            await conn.execute(
                "INSERT INTO channel_accounts (id, channel, display_name, external_account_id, status) "
                "VALUES ($1,'webchat','A',$2,'active')", account_id, f"ng-{uuid4()}")
            await conn.execute(
                "INSERT INTO account_memberships (account_id,user_id,role) VALUES ($1,$2,'manager')",
                account_id, user_id)

    @app.on_event("shutdown")
    async def shutdown():
        if db._pool is not None:
            await db._pool.close()
            db._pool = None

    body = {"account_id": str(account_id), "ten": "Sổ tay",
            "lien_ket": f"https://docs.google.com/document/d/{DOC_ID}/edit",
            "che_do_xuat_ban": "tu_dong"}
    with TestClient(app) as c:
        ds = c.get(f"/api/nguon-tri-thuc?account_id={account_id}")
        assert ds.status_code == 200
        assert ds.json()["google"] == {"san_sang": True, "ly_do": None, "email": EMAIL}
        assert c.post("/api/nguon-tri-thuc", json=body).status_code == 403

        nguoi["v"] = nguoi_thu("cau_hinh.doc", "cau_hinh.sua", id=user_id, ten="sua")
        # Kho dùng chung cần quyền xem tất cả.
        assert c.post("/api/nguon-tri-thuc",
                      json={**body, "account_id": str(UUID(int=0))}).status_code == 403
        assert c.post("/api/nguon-tri-thuc",
                      json={**body, "lien_ket": "https://example.com/x"}).status_code == 422
        tao = c.post("/api/nguon-tri-thuc", json=body)
        assert tao.status_code == 201, tao.text
        nid = tao.json()["id"]
        assert tao.json()["loai"] == "google_docs" and tao.json()["ma_ngoai"] == DOC_ID
        assert c.post("/api/nguon-tri-thuc", json=body).status_code == 409   # trùng tệp

        kq = c.post(f"/api/nguon-tri-thuc/{nid}/dong-bo", json={"account_id": str(account_id)})
        assert kq.status_code == 200 and kq.json()["da_xuat_ban"] == 1

        docs = c.get(f"/api/knowledge?account_id={account_id}").json()
        assert len(docs) == 1
        d = docs[0]
        assert d["dong_bo_tu_google"] is True and d["source_type"] == "google_docs"
        assert d["external_source_uri"] and d["nguon_ten"] == "Sổ tay"
        assert d["indexing_status"] == "da_xuat_ban" and d["hieu_luc"] == "dang_hieu_luc"

        # Sửa Draft tài liệu Google từ dashboard bị chặn.
        sua = c.put(f"/api/knowledge/{d['id']}/draft", json={
            "account_id": str(account_id), "title": "x", "text": "Nội dung sửa tay đủ dài để lưu."})
        assert sua.status_code == 409 and "Google" in sua.json()["detail"]

        # Không cấu hình -> đồng bộ ngay trả 409 nói rõ, không nổ.
        monkeypatch.setattr(settings, "google_service_account_json", "")
        loi = c.post(f"/api/nguon-tri-thuc/{nid}/dong-bo", json={"account_id": str(account_id)})
        assert loi.status_code == 409 and "Chưa cấu hình" in loi.json()["detail"]

        # Xoá nguồn: tài liệu thôi làm căn cứ ngay.
        xoa = c.delete(f"/api/nguon-tri-thuc/{nid}?account_id={account_id}")
        assert xoa.status_code == 200 and xoa.json()["so_tai_lieu_luu_tru"] == 1
        assert c.get(f"/api/knowledge?account_id={account_id}").json() == []


def test_api_tai_lieu_tay_mang_metadata_int01(csdl_kiem_thu, monkeypatch):
    monkeypatch.setattr(rag, "embed", DemEmbed())
    account_id, user_id = uuid4(), uuid4()
    app = FastAPI()
    app.include_router(tri_thuc_api.router)
    app.dependency_overrides[nguoi_da_dang_nhap] = lambda: nguoi_thu(
        "cau_hinh.doc", "cau_hinh.sua", id=user_id, ten="sua")

    @app.on_event("startup")
    async def startup():
        await _mo(csdl_kiem_thu)
        await db.execute(
            "INSERT INTO nguoi_dung (id, ten_dang_nhap, mat_khau_bam, ho_ten, vai_tro) "
            "VALUES ($1,'u','x','U','nhan_vien')", user_id)
        await db.execute(
            "INSERT INTO channel_accounts (id, channel, display_name, external_account_id, status) "
            "VALUES ($1,'webchat','A',$2,'active')", account_id, f"ng-{uuid4()}")
        await db.execute(
            "INSERT INTO account_memberships (account_id,user_id,role) VALUES ($1,$2,'manager')",
            account_id, user_id)

    @app.on_event("shutdown")
    async def shutdown():
        if db._pool is not None:
            await db._pool.close()
            db._pool = None

    with TestClient(app) as c:
        tao = c.post("/api/knowledge", json={
            "account_id": str(account_id), "title": "Quy trình nội bộ",
            "text": "quytrinh_x Chỉ dành cho nhân viên xử lý khiếu nại.",
            "audience_scope": "internal_only", "item_codes": ["SR01"],
            "effective_from": "2026-01-01T00:00:00"})
        assert tao.status_code == 201, tao.text
        b = tao.json()
        c.post(f"/api/knowledge/{b['document_id']}/publish",
               json={"account_id": str(account_id), "version_id": b["version_id"]})
        d = c.get(f"/api/knowledge?account_id={account_id}").json()[0]
        assert d["audience_scope"] == "internal_only" and d["item_codes"] == ["SR01"]
        assert d["effective_from"].startswith("2025-12-31T17:00")    # 00:00 giờ VN
        assert d["source_type"] == "nhap_tay" and d["dong_bo_tu_google"] is False
        khach = c.post("/api/knowledge/probe", json={
            "account_id": str(account_id), "question": "quytrinh_x"}).json()["hits"]
        noi_bo = c.post("/api/knowledge/probe", json={
            "account_id": str(account_id), "question": "quytrinh_x", "gom_noi_bo": True}).json()["hits"]
        assert khach == [] and noi_bo
        sai = c.post("/api/knowledge", json={
            "account_id": str(account_id), "title": "x", "text": "noi dung du dai de luu lai.",
            "effective_from": "2026-02-01T00:00:00", "effective_to": "2026-01-01T00:00:00"})
        assert sai.status_code == 422
