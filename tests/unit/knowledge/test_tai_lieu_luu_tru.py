"""
Tài liệu đã "Lưu trữ" không được sống lại qua dashboard.

Kịch bản đã rà ra: nhân viên A đang mở "Sửa nháp" tài liệu X; quản lý B bấm
Lưu trữ X vì chính sách đã sai; A bấm "Lưu nháp". `save_draft` đặt lại
`lifecycle_status='published'` hễ còn bản đã xuất bản -> bản CŨ lại làm căn cứ
trả lời khách, trong khi giao diện vừa báo "chưa dùng cho tới khi Publish".
Xuất bản và rollback trên tài liệu lưu trữ cũng mở lại y như vậy.

Mở lại qua gói kỹ năng (`rag.ingest`) và qua đồng bộ Google là CÓ CHỦ Ý: hai
đường ấy phải giữ nguyên.

Không cần Postgres: kết nối giả trả đúng dòng mà câu `FOR UPDATE` sẽ thấy và
ghi lại mọi câu lệnh GHI. Chạy thật trên Postgres nằm ở
`tests/integration/knowledge/test_knowledge_lifecycle.py`.
"""
from __future__ import annotations

import ast
import asyncio
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from agent import db
from agent.api.knowledge import tri_thuc_api
from agent.api.routes import nguoi_da_dang_nhap
from agent.tri_thuc import rag
from tests.conftest import nguoi_thu

ROOT = Path(__file__).resolve().parents[3]
CO = "tu_choi_neu_luu_tru"

TAI_KHOAN = uuid4()
TAI_LIEU = uuid4()
BAN_DA_XUAT = uuid4()
BAN_NHAP = uuid4()
NOI_DUNG = "Khách được đổi trả trong bảy ngày kể từ khi nhận hàng."


class _KetNoi:
    """Kết nối giả: đủ cho ba hàm vòng đời chạy trọn, và nhớ mọi câu lệnh ghi."""

    def __init__(self, trang_thai: str, *, truoc_khoa: str | None = None) -> None:
        self.tai_lieu: dict[str, Any] = {
            "id": TAI_LIEU, "account_id": TAI_KHOAN, "title": "Đổi trả",
            "source": "dashboard:x", "lifecycle_status": trang_thai,
            "current_published_version_id": BAN_DA_XUAT,
            "current_draft_version_id": BAN_NHAP,
            "source_type": "nhap_tay", "source_ref": None,
            "external_source_uri": None, "chunk_count": 1,
        }
        # Trạng thái mà phép đọc KHÔNG khoá (bước kiểm phạm vi của API) thấy:
        # khác `trang_thai` = B lưu trữ sau khi A đã qua bước ấy.
        self.truoc_khoa = truoc_khoa or trang_thai
        self.phien_ban: dict[str, Any] = {
            "id": BAN_NHAP, "document_id": TAI_LIEU, "version": 2,
            "status": "draft", "index_status": "ready", "chunk_count": 1,
        }
        self.ghi: list[str] = []
        self.da_nhung: list[list[str]] = []

    def acquire(self) -> "_KetNoi":
        return self

    def transaction(self) -> "_KetNoi":
        return self

    async def __aenter__(self) -> "_KetNoi":
        return self

    async def __aexit__(self, *_a: object) -> bool:
        return False

    async def fetchrow(self, sql: str, *_a: object) -> dict[str, Any] | None:
        s = " ".join(sql.split())
        if s.startswith("SELECT id FROM channel_accounts"):
            return {"id": TAI_KHOAN}
        if s.startswith("SELECT * FROM documents"):
            if s.endswith("FOR UPDATE"):
                return dict(self.tai_lieu)
            return {**self.tai_lieu, "lifecycle_status": self.truoc_khoa}
        if s.startswith("SELECT * FROM document_versions"):
            return dict(self.phien_ban)
        if s.startswith("SELECT d.title, d.source, v.version, v.content"):
            return {"title": "Đổi trả", "source": "dashboard:x", "version": 1, "content": NOI_DUNG}
        if s.startswith("SELECT id FROM document_versions"):
            return {"id": BAN_NHAP}
        if s.startswith(("UPDATE document_versions", "INSERT INTO document_versions")):
            self.ghi.append(s)
            return {"id": BAN_NHAP, "version": 2, "revision": 1}
        raise AssertionError(f"kết nối giả gặp câu SQL lạ: {s}")

    async def fetchval(self, sql: str, *_a: object) -> int:
        s = " ".join(sql.split())
        if s.startswith("SELECT count(*) FROM chunks"):
            return int(self.phien_ban["chunk_count"])
        raise AssertionError(f"kết nối giả gặp câu SQL lạ: {s}")

    async def execute(self, sql: str, *_a: object) -> str:
        self.ghi.append(" ".join(sql.split()))
        return "UPDATE 1"

    async def executemany(self, sql: str, _hang: object) -> None:
        self.ghi.append(" ".join(sql.split()))


@pytest.fixture
def noi(monkeypatch: pytest.MonkeyPatch):
    """Cắm kết nối giả; trả hàm dựng theo trạng thái tài liệu."""
    da_nhung: list[list[str]] = []

    async def embed(texts: list[str], **_k: object) -> list[list[float]]:
        da_nhung.append(texts)
        return [[0.0] * rag.EMBED_DIM for _ in texts]

    monkeypatch.setattr(rag, "embed", embed)

    def dung(trang_thai: str, **them: Any) -> _KetNoi:
        ket_noi = _KetNoi(trang_thai, **them)
        ket_noi.da_nhung = da_nhung
        monkeypatch.setattr(db, "pool", lambda: ket_noi)
        return ket_noi

    return dung


def _luu_nhap(**them: Any):
    return rag.save_draft(
        document_id=TAI_LIEU, title="Đổi trả", source="dashboard:x", text=NOI_DUNG,
        account_id=TAI_KHOAN, actor="nhan-vien-a", **them,
    )


def _xuat_ban(**them: Any):
    return rag.publish_version(
        document_id=TAI_LIEU, version_id=BAN_NHAP, account_id=TAI_KHOAN,
        actor="nhan-vien-a", **them,
    )


def _rollback():
    return rag.rollback_version(
        document_id=TAI_LIEU, source_version_id=BAN_DA_XUAT, account_id=TAI_KHOAN,
        actor="nhan-vien-a",
    )


# =====================================================================
#  Tầng rag: từ chối NGAY SAU KHI KHOÁ dòng tài liệu, chưa ghi gì
# =====================================================================

def test_luu_nhap_co_co_tu_choi_vao_tai_lieu_luu_tru_thi_khong_ghi_gi(noi):
    ket_noi = noi("archived")

    with pytest.raises(rag.TaiLieuDaLuuTru, match="lưu trữ"):
        asyncio.run(_luu_nhap(**{CO: True}))

    assert ket_noi.ghi == [], "đã ghi trước khi từ chối"
    assert ket_noi.da_nhung == [], "đã tốn một lượt embedding cho bản nháp bị từ chối"


def test_xuat_ban_co_co_tu_choi_tai_lieu_luu_tru_thi_khong_ghi_gi(noi):
    ket_noi = noi("archived")

    with pytest.raises(rag.TaiLieuDaLuuTru, match="lưu trữ"):
        asyncio.run(_xuat_ban(**{CO: True}))

    assert ket_noi.ghi == []


def test_xuat_ban_lai_ban_dang_hien_hanh_cua_tai_lieu_luu_tru_cung_bi_tu_choi(noi):
    """Nhánh "đã xuất bản rồi" trả `published: True` mà không ghi gì — vô hại
    cho CSDL, nhưng dashboard sẽ báo "đã Published" cho một tài liệu agent
    không còn dùng."""
    ket_noi = noi("archived")
    ket_noi.phien_ban.update(id=BAN_DA_XUAT, status="published")

    with pytest.raises(rag.TaiLieuDaLuuTru):
        asyncio.run(rag.publish_version(
            document_id=TAI_LIEU, version_id=BAN_DA_XUAT, account_id=TAI_KHOAN,
            actor="nhan-vien-a", **{CO: True},
        ))


def test_rollback_tai_lieu_luu_tru_bi_tu_choi_va_khong_ghi_gi(noi):
    """Rollback chỉ có một người gọi là dashboard, nên luôn từ chối — không cờ."""
    ket_noi = noi("archived")

    with pytest.raises(rag.TaiLieuDaLuuTru, match="lưu trữ"):
        asyncio.run(_rollback())

    assert ket_noi.ghi == []
    assert ket_noi.da_nhung == []


def test_tu_choi_la_mot_dang_xung_dot_de_api_tra_409():
    """Các route đã đổi `KnowledgeConflict` thành 409; lớp mới phải đi cùng lối
    ấy, nếu không nó rơi xuống nhánh `Exception` -> 503 "lập chỉ mục thất bại"."""
    assert issubclass(rag.TaiLieuDaLuuTru, rag.KnowledgeConflict)


# =====================================================================
#  Hai đường mở lại CÓ CHỦ Ý phải giữ nguyên
# =====================================================================

_MO_LAI_KHI_LUU_NHAP = (
    "lifecycle_status=CASE WHEN current_published_version_id IS NULL "
    "THEN 'draft' ELSE 'published' END"
)


def test_khong_bat_co_thi_luu_nhap_van_mo_lai_tai_lieu_luu_tru(noi):
    """Đường của gói kỹ năng (`xoa_nguon` rồi `ingest`) và của đồng bộ Google."""
    ket_noi = noi("archived")

    kq = asyncio.run(_luu_nhap())

    assert kq["index_status"] == "ready"
    assert any(_MO_LAI_KHI_LUU_NHAP in s for s in ket_noi.ghi), ket_noi.ghi


def test_khong_bat_co_thi_xuat_ban_van_mo_lai_tai_lieu_luu_tru(noi):
    ket_noi = noi("archived")

    kq = asyncio.run(_xuat_ban())

    assert kq["published"] is True
    assert any(s.startswith("UPDATE documents SET lifecycle_status='published'") for s in ket_noi.ghi)


def test_ingest_cua_goi_ky_nang_khong_bat_co_tu_choi(monkeypatch: pytest.MonkeyPatch):
    """`goi._nap_tai_lieu` lưu trữ bản cũ theo tiền tố rồi `ingest` lại cùng
    `source`. `ingest` mà bật cờ là cài lại gói xong agent vẫn không có tài
    liệu — và dashboard vẫn hiện gói "đang bật"."""
    goi: dict[str, dict] = {}

    async def luu(**kw: Any) -> dict:
        goi["luu"] = kw
        return {"document_id": TAI_LIEU, "version_id": BAN_NHAP, "chunks": 1}

    async def xuat(**kw: Any) -> dict:
        goi["xuat"] = kw
        return {}

    monkeypatch.setattr(rag, "save_draft", luu)
    monkeypatch.setattr(rag, "publish_version", xuat)

    asyncio.run(rag.ingest("[goi] Tài liệu", "goi:abc:00", NOI_DUNG))

    assert set(goi) == {"luu", "xuat"}
    assert not goi["luu"].get(CO) and not goi["xuat"].get(CO)


def _loi_goi(tep: Path, ten_ham: set[str]) -> list[ast.Call]:
    cay = ast.parse(tep.read_text(encoding="utf-8"))
    return [
        n for n in ast.walk(cay)
        if isinstance(n, ast.Call) and ast.unparse(n.func) in ten_ham
    ]


def test_dong_bo_google_khong_bat_co_tu_choi():
    """Tệp trên Google mất rồi có lại, hoặc được chia sẻ lại: bộ đồng bộ tự đưa
    tài liệu về. Bật cờ ở đó là tài liệu nằm im trong lưu trữ, nguồn báo lỗi
    mỗi chu kỳ. (Tài liệu lưu trữ TAY thì `_ghi_mot` đã tự bỏ qua từ trước.)"""
    goi = _loi_goi(ROOT / "agent/tri_thuc/dong_bo_google.py",
                   {"rag.save_draft", "rag.publish_version"})
    assert len(goi) >= 3, "bộ đồng bộ không còn đi qua vòng đời Nháp -> Xuất bản"
    assert not [g for g in goi if any(kw.arg == CO for kw in g.keywords)]


# =====================================================================
#  Dashboard: MỌI lời gọi từ tầng API phải bật cờ
# =====================================================================

def test_moi_loi_goi_vong_doi_tu_tang_api_deu_bat_co_tu_choi():
    """Cờ mặc định TẮT để hai đường có chủ ý không phải đổi gì — tức là hỏng-mở
    cho ai viết route mới mà quên. Test này là chốt đóng lại: route nào dưới
    `agent/api/` lưu nháp hay xuất bản mà không nói rõ `tu_choi_neu_luu_tru=True`
    thì đỏ ở đây."""
    thieu, tong = [], 0
    for tep in sorted((ROOT / "agent/api").rglob("*.py")):
        for goi in _loi_goi(tep, {"rag.save_draft", "rag.publish_version"}):
            tong += 1
            co = [kw.value for kw in goi.keywords if kw.arg == CO]
            if not (co and isinstance(co[0], ast.Constant) and co[0].value is True):
                thieu.append(f"{tep.relative_to(ROOT).as_posix()}:{goi.lineno}")
    assert tong >= 2, "không thấy lời gọi nào — test này đang xanh giả"
    assert not thieu, f"lời gọi từ dashboard chưa bật {CO}=True: {thieu}"


def _khach(nguoi: dict | None = None) -> TestClient:
    app = FastAPI()
    app.include_router(tri_thuc_api.router)
    app.dependency_overrides[nguoi_da_dang_nhap] = lambda: nguoi or nguoi_thu(
        "cau_hinh.doc", "cau_hinh.sua", "hoi_thoai.xem_tat_ca"
    )
    return TestClient(app)


def _than_nhap() -> dict:
    return {"account_id": str(TAI_KHOAN), "title": "Đổi trả", "text": NOI_DUNG}


def _than_phien_ban(ma: UUID) -> dict:
    return {"account_id": str(TAI_KHOAN), "version_id": str(ma)}


@pytest.mark.parametrize("truoc_khoa", ["archived", "published"])
def test_route_luu_nhap_tra_409_khi_tai_lieu_da_luu_tru(noi, truoc_khoa: str):
    """`published` = đúng cuộc đua đã rà ra: lúc API kiểm phạm vi (đọc KHÔNG
    khoá) tài liệu còn sống, B lưu trữ ngay sau đó. Chốt phải nằm sau câu
    `FOR UPDATE`, kiểm ở tầng API thì lọt đúng ca này."""
    ket_noi = noi("archived", truoc_khoa=truoc_khoa)

    r = _khach().put(f"/api/knowledge/{TAI_LIEU}/draft", json=_than_nhap())

    assert r.status_code == 409, r.text
    assert "lưu trữ" in r.json()["detail"]
    assert ket_noi.ghi == [], "bản cũ đã bị đưa lại làm căn cứ trả lời khách"
    assert ket_noi.da_nhung == []


def test_route_xuat_ban_tra_409_khi_tai_lieu_da_luu_tru(noi):
    ket_noi = noi("archived", truoc_khoa="published")

    r = _khach().post(f"/api/knowledge/{TAI_LIEU}/publish", json=_than_phien_ban(BAN_NHAP))

    assert r.status_code == 409, r.text
    assert "lưu trữ" in r.json()["detail"]
    assert ket_noi.ghi == []


def test_route_rollback_tra_409_khi_tai_lieu_da_luu_tru(noi):
    ket_noi = noi("archived", truoc_khoa="published")

    r = _khach().post(f"/api/knowledge/{TAI_LIEU}/rollback", json=_than_phien_ban(BAN_DA_XUAT))

    assert r.status_code == 409, r.text
    assert "lưu trữ" in r.json()["detail"]
    assert ket_noi.ghi == []
    assert ket_noi.da_nhung == []


def test_tai_lieu_dang_dung_van_luu_nhap_xuat_ban_rollback_binh_thuong(noi):
    """Chốt chỉ chặn tài liệu lưu trữ. Chặn nhầm tài liệu đang sống là không ai
    sửa được chính sách nữa — và người ta sẽ gỡ luôn cả chốt."""
    noi("published")
    khach = _khach()

    luu = khach.put(f"/api/knowledge/{TAI_LIEU}/draft", json=_than_nhap())
    xuat = khach.post(f"/api/knowledge/{TAI_LIEU}/publish", json=_than_phien_ban(BAN_NHAP))
    lui = khach.post(f"/api/knowledge/{TAI_LIEU}/rollback", json=_than_phien_ban(BAN_DA_XUAT))

    assert (luu.status_code, xuat.status_code, lui.status_code) == (200, 200, 200), (
        luu.text, xuat.text, lui.text,
    )
