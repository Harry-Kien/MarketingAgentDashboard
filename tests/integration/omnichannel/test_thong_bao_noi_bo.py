"""
Thông báo nội bộ (mục 19) và "chuyển giao không sinh việc" (mục 14.2).

Phần đụng CSDL chạy trên `app_that` — app đầy đủ, Postgres thật, đăng nhập
thật qua cookie phiên — vì hai thứ quan trọng nhất ở đây là PHẠM VI (ai thấy
thông báo của ai) và NỐI DÂY (chuyển giao thật có sinh thông báo thật
không). Router trần với người giả không kiểm được cả hai.
"""
from __future__ import annotations

import asyncio
import inspect
import logging
import os
import re
import sys
from pathlib import Path
from uuid import UUID, uuid4

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("GCP_PROJECT_ID", "test")

from tests.integration.ai.test_nghiem_thu_saas import Nguoi, _kenh_webchat, _khach_nhan, _nhan_vien_moi, _quan_tri_vao, _sql, _them_thanh_vien
from tests.node_tam import chay_node  # noqa: E402
from tests.nguon_ham import nguon_ca_luong


# ------------------------------------------------------------------ helpers

def _mot(app, sql: str, *args):
    from agent import db

    async def doc():
        return await db.fetchrow(sql, *args)
    return _sql(app, doc)


def _nhieu(app, sql: str, *args):
    from agent import db

    async def doc():
        return await db.fetch(sql, *args)
    return _sql(app, doc)


def _chay(app, coro_fn, *args):
    return _sql(app, coro_fn, *args)


def _ghi_bao(monkeypatch) -> list[str]:
    """Bắt tin báo NGOÀI dashboard (Telegram/n8n) — không gửi ra mạng."""
    from agent import canh_gac

    bao: list[str] = []
    monkeypatch.setattr(canh_gac, "bao_nhan_vien_nen",
                        lambda tieu_de, chi_tiet: bao.append(chi_tiet))
    return bao


def _cid_moi_nhat(app, tk: str) -> str:
    return str(_mot(app, "SELECT id FROM conversations WHERE account_id = $1::uuid "
                         "ORDER BY created_at DESC LIMIT 1", tk)["id"])


def _tb(nguoi: Nguoi, **q) -> dict:
    r = nguoi.get("/api/toi/thong-bao", params=q)
    assert r.status_code == 200, r.text
    return r.json()


# ------------------------------------------------------------------ 14.2: chuyển giao

def test_ai_chuyen_giao_sinh_THONG_BAO_khong_sinh_CONG_VIEC(app_that, monkeypatch):
    """
    Mục 14.2: AI chuyển giao KHÔNG tạo việc "Khách cần người trả lời" nữa —
    trùng nghiệp vụ với chính hội thoại trong hàng chờ người. Thay vào đó
    thành viên kênh có quyền nhận hội thoại được một thông báo, và tin báo
    ngoài dashboard vẫn đi như trước.
    """
    bao = _ghi_bao(monkeypatch)
    qt = _quan_tri_vao(app_that)
    tk = _kenh_webchat(qt)                 # agent TẮT -> mọi tin chuyển người
    lan_id, lan = _nhan_vien_moi(qt, "lan")
    _them_thanh_vien(app_that, tk, lan_id)
    _khach_nhan(app_that, tk, "Chị Hoa", "kem này dùng cho bà bầu được không")
    cid = _cid_moi_nhat(app_that, tk)

    assert _mot(app_that, "SELECT count(*) n FROM cong_viec")["n"] == 0, (
        "chuyển giao vẫn đẻ công việc — trùng nghiệp vụ với hàng chờ người")
    d = _tb(lan)
    assert d["chua_doc"] == 1
    t = d["thong_bao"][0]
    assert t["loai"] == "ai_chuyen_giao" and t["da_doc"] is False
    assert t["lien_ket"] == {"loai": "hoi_thoai", "id": cid}
    assert t["ten_khach"] == "Chị Hoa", "tên khách đọc qua hội thoại lúc hiển thị"
    assert len(bao) == 1, "tin báo ngoài dashboard phải giữ"
    # Tin báo ngoài đi qua bên thứ ba: KHÔNG tên, KHÔNG lời khách.
    assert "Chị Hoa" not in bao[0] and "bầu" not in bao[0]


def test_khach_nhan_them_khong_doi_chuong_va_khong_doi_tin_bao(app_that, monkeypatch):
    """
    Trước đây chốt "một việc mỗi hội thoại" làm luôn việc chống dội. Nay chốt
    "một thông báo chưa đọc mỗi người mỗi chuyện" (chỉ mục duy nhất 0055) làm
    thay: công tắc toàn cục tắt thì MỖI tin khách đi qua đường chuyển giao.
    """
    from agent import runtime

    bao = _ghi_bao(monkeypatch)
    qt = _quan_tri_vao(app_that)
    tk = _kenh_webchat(qt, agent_bat=True)
    monkeypatch.setitem(runtime.STATE, "enabled", False)
    from tests.integration.omnichannel.test_gui_tin_va_dieu_phoi import _khach

    gui = _khach(app_that, tk)
    for chu in ("alo", "shop ơi", "có ai không"):
        gui(chu)
    so = _mot(app_that, "SELECT count(*) n FROM thong_bao WHERE loai = 'ai_chuyen_giao'")["n"]
    nguoi = _mot(app_that, "SELECT count(DISTINCT nguoi_nhan_id) n FROM thong_bao")["n"]
    assert so == nguoi >= 1, "ba tin khách thành nhiều dòng chuông cho cùng một người"
    assert len(bao) == 1, "ba tin khách thành ba tin Telegram"


def test_lan_chuyen_giao_SAU_khi_giai_quyet_la_chuyen_moi(app_that, monkeypatch):
    """
    Lỗi việc tự sinh từng mắc (16.11.2026), nay canh cho thông báo: người trực
    CHƯA đọc thông báo lần trước, hội thoại đã giải quyết, khách quay lại —
    khoá chống dội không được nuốt lần này, và tin báo ngoài phải đi lại.
    """
    bao = _ghi_bao(monkeypatch)
    qt = _quan_tri_vao(app_that)
    tk = _kenh_webchat(qt)
    from tests.integration.omnichannel.test_gui_tin_va_dieu_phoi import _khach

    gui = _khach(app_that, tk)
    gui("cần tư vấn")
    cid = _cid_moi_nhat(app_that, tk)
    assert _tb(qt)["chua_doc"] == 1 and len(bao) == 1

    r = qt.post(f"/api/inbox/conversations/{cid}/giai-quyet")
    assert r.status_code == 200, (
        "không còn việc tự sinh nên không có gì chặn giải quyết", r.text)
    gui("cho em hỏi thêm")
    assert _tb(qt)["chua_doc"] == 2, "lần chuyển giao sau bị nuốt"
    assert len(bao) == 2, "lần chuyển giao sau không báo ra ngoài"


def test_tra_cho_agent_roi_chuyen_giao_lai_cung_la_chuyen_moi(app_that, monkeypatch):
    bao = _ghi_bao(monkeypatch)
    qt = _quan_tri_vao(app_that)
    tk = _kenh_webchat(qt)
    from tests.integration.omnichannel.test_gui_tin_va_dieu_phoi import _khach, _phien_ban

    gui = _khach(app_that, tk)
    gui("cần tư vấn")
    cid = _cid_moi_nhat(app_that, tk)
    r = qt.post(f"/api/inbox/conversations/{cid}/takeover",
                json={"expected_version": _phien_ban(app_that, cid), "reason": "nhận khách"})
    assert r.status_code == 200, r.text
    r = qt.post(f"/api/inbox/conversations/{cid}/release",
                json={"expected_version": r.json()["version"], "reason": "xong"})
    assert r.status_code == 200, r.text
    gui("alo shop")
    assert len(bao) == 2
    assert _mot(app_that, "SELECT count(*) n FROM thong_bao WHERE loai = 'ai_chuyen_giao' "
                          "AND conversation_id = $1::uuid", cid)["n"] == 2


# ------------------------------------------------------------------ người nhận

def test_nguoi_nhan_thanh_vien_kenh_co_quyen_khong_phai_nguoi_ngoai(app_that):
    """
    Chưa giao: CHỈ thành viên kênh có `hoi_thoai.nhan`. Nhân viên kênh khác
    không được thấy tên khách kênh này qua chuông (cùng lý do với phạm vi
    công việc 16.11.2026). Người bị khoá không nhận.
    """
    qt = _quan_tri_vao(app_that)
    tk = _kenh_webchat(qt)
    lan_id, lan = _nhan_vien_moi(qt, "lan")
    minh_id, minh = _nhan_vien_moi(qt, "minh")           # KHÔNG thuộc kênh
    khoa_id, _ = _nhan_vien_moi(qt, "khoa")
    xem_id, xem = _nhan_vien_moi(qt, "xem", vai_tro=None)  # thuộc kênh, không quyền
    for uid in (lan_id, khoa_id, xem_id):
        _them_thanh_vien(app_that, tk, uid)
    _mot(app_that, "UPDATE nguoi_dung SET khoa = true WHERE id = $1::uuid RETURNING 1", khoa_id)
    _khach_nhan(app_that, tk, "Chị Hoa", "cần tư vấn")

    nhan = {str(r["nguoi_nhan_id"]) for r in _nhieu(
        app_that, "SELECT nguoi_nhan_id FROM thong_bao WHERE loai = 'ai_chuyen_giao'")}
    assert lan_id in nhan
    assert minh_id not in nhan, "nhân viên kênh khác nhận thông báo kênh này"
    assert khoa_id not in nhan, "tài khoản đã khoá vẫn nhận thông báo"
    assert xem_id not in nhan, "người không có quyền nhận hội thoại vẫn được báo"
    assert _tb(minh)["thong_bao"] == []
    assert _tb(xem)["thong_bao"] == []


def test_kenh_khong_ai_phu_trach_thi_bao_nguoi_quan_ly(app_that):
    """
    Kênh chưa phân người mà chuông không reo ở đâu = hỏng im lặng. Lui về
    người có `hoi_thoai.xem_tat_ca` (Quản trị có mọi quyền).
    """
    from agent import db
    from agent.operations import thong_bao_noi_bo as tb

    qt = _quan_tri_vao(app_that)
    tk = _kenh_webchat(qt)
    _mot(app_that, "DELETE FROM account_memberships WHERE account_id = $1::uuid RETURNING 1", tk)
    lan_id, lan = _nhan_vien_moi(qt, "lan")              # không thuộc kênh
    _khach_nhan(app_that, tk, "Chị Hoa", "cần tư vấn")
    cid = _cid_moi_nhat(app_that, tk)

    async def nhan():
        async with db.pool().acquire() as conn:
            return await tb.nguoi_nhan_hoi_thoai(conn, cid, quyen="hoi_thoai.nhan")
    ds = {str(x) for x in _chay(app_that, nhan)}
    qt_id = str(_mot(app_that, "SELECT id FROM nguoi_dung WHERE ten_dang_nhap = 'sep'")["id"])
    assert ds == {qt_id}
    assert _tb(qt)["chua_doc"] == 1
    assert _tb(lan)["chua_doc"] == 0


def test_hoi_thoai_da_giao_thi_chi_bao_nguoi_dang_cam_sla_bao_them_quan_ly(app_that):
    from agent import db
    from agent.operations import thong_bao_noi_bo as tb

    qt = _quan_tri_vao(app_that)
    tk = _kenh_webchat(qt)
    lan_id, _ = _nhan_vien_moi(qt, "lan")
    minh_id, _ = _nhan_vien_moi(qt, "minh")
    for uid in (lan_id, minh_id):
        _them_thanh_vien(app_that, tk, uid)
    _khach_nhan(app_that, tk, "Chị Hoa", "cần tư vấn")
    cid = _cid_moi_nhat(app_that, tk)
    _mot(app_that, "UPDATE conversations SET assigned_to = $2::uuid WHERE id = $1::uuid "
                   "RETURNING 1", cid, lan_id)

    async def nhan(sla):
        async with db.pool().acquire() as conn:
            return await tb.nguoi_nhan_hoi_thoai(
                conn, cid, quyen="hoi_thoai.nhan", them_quan_ly=sla)
    qt_id = str(_mot(app_that, "SELECT id FROM nguoi_dung WHERE ten_dang_nhap = 'sep'")["id"])
    assert {str(x) for x in _chay(app_that, nhan, False)} == {lan_id}
    assert {str(x) for x in _chay(app_that, nhan, True)} == {lan_id, qt_id}


# ------------------------------------------------------------------ API: phạm vi + đọc

def test_api_chi_thay_cua_minh_doc_khong_lam_xong_viec_gi(app_that, monkeypatch):
    """
    Mục 19.8: đọc thông báo chỉ là nhắc — không nhận hội thoại, không đóng
    việc, không duyệt gì. Và thông báo của người khác là 404, không phải 403.
    """
    _ghi_bao(monkeypatch)
    qt = _quan_tri_vao(app_that)
    tk = _kenh_webchat(qt)
    lan_id, lan = _nhan_vien_moi(qt, "lan")
    _them_thanh_vien(app_that, tk, lan_id)
    kh_id = str(_mot(app_that, "INSERT INTO contacts (display_name) VALUES ('Khách TB') RETURNING id")["id"])
    r = qt.post("/api/cong-viec", json={"tieu_de": "Gọi lại chị Hoa", "nguoi_nhan": lan_id, "contact_id": kh_id})
    assert r.status_code == 201, r.text
    vid = r.json()["id"]
    _khach_nhan(app_that, tk, "Chị Hoa", "cần tư vấn")
    cid = _cid_moi_nhat(app_that, tk)
    truoc = _mot(app_that, "SELECT state, status, mode, assigned_to, version "
                           "FROM conversations WHERE id = $1::uuid", cid)

    d = _tb(lan)
    assert d["chua_doc"] == 2
    assert {t["loai"] for t in d["thong_bao"]} == {"ai_chuyen_giao", "duoc_giao_viec"}
    viec = next(t for t in d["thong_bao"] if t["loai"] == "duoc_giao_viec")
    assert viec["lien_ket"] == {"loai": "cong_viec", "id": vid}

    # Người khác không đọc / đánh dấu được thông báo của lan.
    assert qt.post(f"/api/toi/thong-bao/{viec['id']}/da-doc").status_code == 404
    assert all(t["id"] != viec["id"] for t in _tb(qt)["thong_bao"])

    assert lan.post(f"/api/toi/thong-bao/{viec['id']}/da-doc").status_code == 200
    assert lan.get("/api/toi/thong-bao/so-chua-doc").json() == {"chua_doc": 1}
    assert [t["loai"] for t in _tb(lan, chua_doc="true")["thong_bao"]] == ["ai_chuyen_giao"]
    r = lan.post("/api/toi/thong-bao/da-doc-het")
    assert r.status_code == 200 and r.json()["da_danh_dau"] == 1
    assert lan.get("/api/toi/thong-bao/so-chua-doc").json() == {"chua_doc": 0}

    assert _mot(app_that, "SELECT trang_thai FROM cong_viec WHERE id = $1::uuid",
                vid)["trang_thai"] == "moi", "đọc thông báo đã làm xong việc"
    sau = _mot(app_that, "SELECT state, status, mode, assigned_to, version "
                         "FROM conversations WHERE id = $1::uuid", cid)
    assert dict(sau) == dict(truoc), "đọc thông báo đã đổi hội thoại"


def test_api_doi_dang_nhap(app_that):
    app_that.cookies.clear()
    assert app_that.get("/api/toi/thong-bao").status_code == 401
    assert app_that.get("/api/toi/thong-bao/so-chua-doc").status_code == 401
    assert app_that.post("/api/toi/thong-bao/da-doc-het").status_code == 401
    assert app_that.post(f"/api/toi/thong-bao/{uuid4()}/da-doc").status_code == 401


def test_phan_trang(app_that):
    from agent.operations import thong_bao_noi_bo as tb

    qt = _quan_tri_vao(app_that)
    uid = _mot(app_that, "SELECT id FROM nguoi_dung WHERE ten_dang_nhap = 'sep'")["id"]
    for i in range(5):
        _chay(app_that, _ghi_mot, tb, uid, f"Việc {i}")
    d = _tb(qt, gioi_han=2)
    assert len(d["thong_bao"]) == 2 and d["con_nua"] is True and d["chua_doc"] == 5
    sau = _tb(qt, gioi_han=2, bo_qua=4)
    assert len(sau["thong_bao"]) == 1 and sau["con_nua"] is False
    tat_ca = [t["id"] for t in _tb(qt, gioi_han=10)["thong_bao"]]
    assert len(set(tat_ca)) == 5


async def _ghi_mot(tb, uid, tieu_de):
    from agent import db

    async with db.pool().acquire() as conn:
        return await tb._ghi(conn, [uid], loai="duoc_giao_viec", tieu_de=tieu_de)


# ------------------------------------------------------------------ các nguồn khác

def test_giao_viec_cho_nguoi_khac_thi_bao_tu_giao_thi_khong(app_that):
    qt = _quan_tri_vao(app_that)
    lan_id, lan = _nhan_vien_moi(qt, "lan")
    qt_id = str(_mot(app_that, "SELECT id FROM nguoi_dung WHERE ten_dang_nhap = 'sep'")["id"])
    kh_id = str(_mot(app_that, "INSERT INTO contacts (display_name) VALUES ('Khách TB') RETURNING id")["id"])
    assert qt.post("/api/cong-viec", json={"tieu_de": "Việc tôi tự làm",
                                           "nguoi_nhan": qt_id, "contact_id": kh_id}).status_code == 201
    assert _tb(qt)["chua_doc"] == 0, "tự giao cho mình mà vẫn tự báo mình"

    vid = qt.post("/api/cong-viec", json={"tieu_de": "Kiểm kho", "contact_id": kh_id}).json()["id"]
    assert _tb(lan)["chua_doc"] == 0
    assert qt.put(f"/api/cong-viec/{vid}", json={"nguoi_nhan": lan_id}).status_code == 200
    assert _tb(lan)["thong_bao"][0]["noi_dung"] == "Kiểm kho"
    # Sửa trạng thái việc đã giao không phải "được giao" lần nữa.
    assert qt.put(f"/api/cong-viec/{vid}", json={"trang_thai": "dang_lam"}).status_code == 200
    assert _tb(lan)["chua_doc"] == 1


def test_giao_hoi_thoai_cho_nguoi_khac_thi_bao(app_that):
    qt = _quan_tri_vao(app_that)
    tk = _kenh_webchat(qt)
    lan_id, lan = _nhan_vien_moi(qt, "lan")
    _them_thanh_vien(app_that, tk, lan_id)
    _khach_nhan(app_that, tk, "Chị Hoa", "cần tư vấn")
    cid = _cid_moi_nhat(app_that, tk)
    lan.post("/api/toi/thong-bao/da-doc-het")
    from tests.integration.omnichannel.test_gui_tin_va_dieu_phoi import _phien_ban

    r = qt.post(f"/api/inbox/conversations/{cid}/takeover", json={
        "expected_version": _phien_ban(app_that, cid), "reason": "giao cho Lan",
        "assignee_id": lan_id})
    assert r.status_code == 200, r.text
    d = _tb(lan, chua_doc="true")
    assert [t["loai"] for t in d["thong_bao"]] == ["duoc_giao_hoi_thoai"]
    assert d["thong_bao"][0]["lien_ket"] == {"loai": "hoi_thoai", "id": cid}


def test_dinh_tuyen_tu_dong_giao_xong_thi_bao(app_that):
    from agent.omnichannel.routing.auto_routing import AutoRoutingState, AutoRoutingWorker

    qt = _quan_tri_vao(app_that)
    tk = _kenh_webchat(qt)
    lan_id, lan = _nhan_vien_moi(qt, "lan")
    _khach_nhan(app_that, tk, "Chị Hoa", "cần tư vấn")
    _them_thanh_vien(app_that, tk, lan_id)
    cid = UUID(_cid_moi_nhat(app_that, tk))

    class Kho:
        async def pending_conversation_ids(self):
            return [cid]

        async def heartbeat(self, worker_id):
            return None

    class DichVu:
        async def route(self, conversation_id):
            return AutoRoutingState(conversation_id=conversation_id,
                                    assigned_to=UUID(lan_id),
                                    assigned_team_id=uuid4(), version=2)

    kq = _chay(app_that, AutoRoutingWorker(Kho(), DichVu()).scan_once, "w")
    assert kq == {"examined": 1, "assigned": 1}
    t = _tb(lan)["thong_bao"]
    assert [x["loai"] for x in t] == ["duoc_giao_hoi_thoai"]
    assert t[0]["noi_dung"] == "Định tuyến tự động"


def test_sla_tre_bao_nguoi_phu_trach_va_quan_ly(app_that):
    from agent.omnichannel.sla.sla import PostgresSlaRepository

    qt = _quan_tri_vao(app_that)
    tk = _kenh_webchat(qt)
    lan_id, lan = _nhan_vien_moi(qt, "lan")
    _them_thanh_vien(app_that, tk, lan_id)
    _khach_nhan(app_that, tk, "Chị Hoa", "cần tư vấn")
    cid = _cid_moi_nhat(app_that, tk)
    _mot(app_that, "UPDATE thong_bao SET da_doc_luc = now() RETURNING 1")
    _mot(app_that, "UPDATE conversations SET first_responded_at = NULL, state = 'open', "
                   "first_response_due_at = now() - interval '1 minute' "
                   "WHERE id = $1::uuid RETURNING 1", cid)

    _chay(app_that, PostgresSlaRepository().mark_breaches)
    _chay(app_that, PostgresSlaRepository().mark_breaches)      # lần 2: không báo lại
    for nguoi in (lan, qt):
        t = _tb(nguoi, chua_doc="true")["thong_bao"]
        assert [x["loai"] for x in t] == ["sla_tre"], t
        assert t[0]["lien_ket"] == {"loai": "hoi_thoai", "id": cid}


def test_xoa_hoi_thoai_thi_thong_bao_ve_khach_di_theo(app_that):
    """PDPD: xoá dữ liệu khách (xoá hội thoại) không để lại bản sao trong chuông."""
    qt = _quan_tri_vao(app_that)
    tk = _kenh_webchat(qt)
    _khach_nhan(app_that, tk, "Chị Hoa", "cần tư vấn")
    cid = _cid_moi_nhat(app_that, tk)
    assert _tb(qt)["chua_doc"] == 1
    _mot(app_that, "DELETE FROM conversations WHERE id = $1::uuid RETURNING 1", cid)
    assert _tb(qt)["thong_bao"] == []


# ------------------------------------------------------------------ không ném, không im

def test_hong_CSDL_khong_nem_vao_luot_tra_loi_nhung_ghi_loi_va_van_bao_ngoai(
        monkeypatch, caplog):
    from agent import db
    from agent.operations import thong_bao_noi_bo as tb

    bao = _ghi_bao(monkeypatch)
    monkeypatch.setattr(db, "_pool", None)
    with caplog.at_level(logging.ERROR, logger="agent.thong_bao"):
        kq = asyncio.run(tb.bao_ai_chuyen_giao(uuid4(), ly_do="x"))
        assert asyncio.run(tb.bao_can_duyet_nhap(uuid4())) == 0
        assert asyncio.run(tb.bao_duoc_giao_viec(uuid4(), uuid4(), boi=None,
                                                 tieu_de_viec="x")) == 0
    assert kq == 0
    assert any("KHÔNG tạo được thông báo" in r.getMessage() for r in caplog.records), (
        "hỏng mà không ghi nhật ký — chuông chết câm")
    assert len(bao) == 1, "thông báo hỏng thì tin báo ngoài là đường duy nhất còn lại"


# ------------------------------------------------------------------ canh tĩnh

def test_loai_trong_ma_khop_check_cua_migration():
    """
    CHECK của `thong_bao.loai` dựng ở 0055, mở rộng ở 0061 (chuông công
    việc). So với bản MỚI NHẤT: migration sau cùng định nghĩa lại ràng buộc
    là bản đang chạy trên CSDL.
    """
    from agent.operations import thong_bao_noi_bo as tb

    thu_muc = ROOT / "agent" / "migrations" / "versions"
    dinh_nghia_lai = [p for p in sorted(thu_muc.glob("*.sql"))
                      if "ADD CONSTRAINT thong_bao_loai_check" in p.read_text(encoding="utf-8")]
    if dinh_nghia_lai:
        sql = dinh_nghia_lai[-1].read_text(encoding="utf-8")
        khoi = sql[sql.index("ADD CONSTRAINT thong_bao_loai_check"):]
        khoi = khoi[:khoi.index(");")]
    else:
        sql = (thu_muc / "0055_thong_bao_noi_bo.sql").read_text(encoding="utf-8")
        khoi = sql[sql.index("loai             TEXT"):sql.index("tieu_de          TEXT")]
    assert set(re.findall(r"'([a-z_]+)'", khoi)) == set(tb.LOAI)


def test_khong_con_duong_tu_sinh_viec_khi_chuyen_giao():
    """
    Mục 14.2 nằm trong MÃ: hàm tạo việc từ chuyển người đã gỡ, và không
    đường chuyển giao nào chèn thẳng vào `cong_viec`. Ai thêm lại là test
    này đỏ — không phải một màn Công việc lặng lẽ đầy lên.
    """
    from agent.operations import cong_viec
    from agent.omnichannel.automation import agent_loi, tu_dong
    from agent.omnichannel.inbox import hop_thu_ben, xu_ly_tin_vao

    assert not hasattr(cong_viec, "tao_tu_chuyen_nguoi")
    for mod in (xu_ly_tin_vao, agent_loi, hop_thu_ben):
        src = inspect.getsource(mod)
        assert "INSERT INTO cong_viec" not in src, mod.__name__
        assert "tao_tu_chuyen_nguoi" not in src, mod.__name__
        assert "bao_ai_chuyen_giao(" in src, mod.__name__
    nhanh = inspect.getsource(tu_dong.chay_tin_khach)
    nhanh = nhanh[nhanh.index('loai == "chuyen_nguoi"'):]
    assert "bao_ai_chuyen_giao(" in nhanh and "_tao_viec(" not in nhanh
    # Các chỗ chuyển giao của handle_inbound: AI tắt/bị chặn, khách đòi gặp
    # người, ảnh không kèm chữ, cuối lượt AI, tin nhóm — và từ 26.12.2026 thêm
    # BÌNH LUẬN và tin `standby`. Hai đường sau trước đó chỉ đổi cờ mà không
    # báo ai (và không ghi `conversation.escalated`, nên SLA chuyển giao không
    # mở lượt). Con số chỉ được TĂNG khi thêm đường chuyển giao mới; giảm là
    # có một đường thôi báo nhân viên.
    assert inspect.getsource(xu_ly_tin_vao).count("bao_ai_chuyen_giao(") == 7


def test_ban_nhap_cho_duyet_thi_bao():
    from agent.omnichannel.inbox import xu_ly_tin_vao

    src = nguon_ca_luong(xu_ly_tin_vao.handle_inbound)
    doan = src[src.index("stored_draft = not queued_parts"):src.index("if reply.escalate:\n")]
    assert "bao_can_duyet_nhap(cid)" in doan
    assert "not reply.escalate" in doan, "chuyển người đã tự báo — một chuyện hai tiếng chuông"


def test_moi_duong_thong_bao_duoc_khai_mien_tru_tung_cai():
    from agent.security.quyen import MIEN_TRU, moi_route
    from agent.main import app

    duong = {(pt, r.path) for r in moi_route(app.routes)
             if getattr(r, "path", "").startswith("/api/toi/thong-bao")
             for pt in r.methods}
    assert len(duong) == 4
    assert duong <= MIEN_TRU


def test_chuong_nam_o_thanh_tren_khong_co_muc_dieu_huong():
    html = (ROOT / "dashboard" / "index.html").read_text(encoding="utf-8")
    dau = html[html.index('<header class="masthead">'):html.index("</header>")]
    assert 'id="chuongNut"' in dau and 'id="chuongSo"' in dau
    rail = html[html.index('<nav class="rail"'):html.index("</nav>")]
    assert "thong-bao" not in rail and "thongbao" not in rail and "Thông báo" not in rail
    js = (ROOT / "dashboard" / "src" / "nen/10-vong-lam-moi.js").read_text(encoding="utf-8")
    lam_moi = js[js.index("async function refresh()"):js.index("function startInboxStream")]
    assert "taiSoThongBao()" in lam_moi, "số chưa đọc không làm mới theo vòng"


def test_che_do_goi_y_ban_nhap_cho_duyet_thi_bao_mot_lan_moi_hoi_thoai(app_that, monkeypatch):
    """
    Chế độ Gợi ý: AI soạn nháp cho TỪNG tin khách. Một thông báo chưa đọc
    mỗi hội thoại mỗi người — không phải một dòng cho mỗi tin.
    """
    from agent import runtime
    from agent.ai_agent import agent as brain

    async def tra_loi(**kw):
        return brain.Reply(text="Dạ kem này giá 250.000đ ạ", cost_usd=0.0)
    monkeypatch.setattr(brain, "respond", tra_loi)
    monkeypatch.setitem(runtime.STATE, "mode", "assist")
    qt = _quan_tri_vao(app_that)
    tk = _kenh_webchat(qt, agent_bat=True)
    from tests.integration.omnichannel.test_gui_tin_va_dieu_phoi import _khach

    gui = _khach(app_that, tk)
    gui("Kem chống nắng giá bao nhiêu?")
    gui("Còn hàng không shop?")
    cid = _cid_moi_nhat(app_that, tk)
    assert _mot(app_that, "SELECT count(*) n FROM messages WHERE conversation_id = $1::uuid "
                          "AND delivery_status = 'draft'", cid)["n"] >= 1
    t = [x for x in _tb(qt)["thong_bao"] if x["loai"] == "can_duyet"]
    assert len(t) == 1, t
    assert t[0]["lien_ket"] == {"loai": "hoi_thoai", "id": cid}
    assert _mot(app_that, "SELECT count(*) n FROM cong_viec")["n"] == 0


# ------------------------------------------------------------------ giữ từ test_dot6b2_ux_regression.py & test_bug19_01_hidden.py

def test_ux19_03_chuan_hoa_thong_bao_khong_lo_ma_ky_thuat():
    from agent.operations import thong_bao_noi_bo as tb

    loi_tool = tb.chuan_hoa_noi_dung_thong_bao("ai_chuyen_giao", "Model dừng bất thường (tool_calls)")
    assert "tool_calls" not in loi_tool
    assert "lỗi kỹ thuật" in loi_tool.lower()

    thieu_tin_cay = tb.chuan_hoa_noi_dung_thong_bao("ai_chuyen_giao", "Độ tin cậy thấp (0.32)")
    assert "0.32" not in thieu_tin_cay
    assert "căn cứ" in thieu_tin_cay.lower()

    cat_do_dai = tb.chuan_hoa_noi_dung_thong_bao("ai_chuyen_giao", "Model dừng bất thường (MAX_TOKENS)")
    assert "MAX_TOKENS" not in cat_do_dai
    assert "độ dài" in cat_do_dai.lower()

    an_toan = tb.chuan_hoa_noi_dung_thong_bao("ai_chuyen_giao", "Nội dung cần nhân viên kiểm tra (SAFETY)")
    assert "SAFETY" not in an_toan

    assert set(tb.LOAI) == set(tb._HUONG_DAN)


def test_ux19_03_frontend_lam_sach_va_huong_dan():
    import json
    import shutil
    import subprocess

    node = shutil.which("node")
    assert node, "Cần node để kiểm thử UI JS"
    tb_js = (ROOT / "dashboard" / "src" / "van-hanh/19-thong-bao.js").read_text(encoding="utf-8")
    ma = (
        "function esc(s){return String(s??'').replace(/[&<>\"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','\"':'&quot;',\"'\":'&#39;'}[c]));}\n"
        "function clock(x){return '21:00';}\n"
        "function $(s){return null;}\n"
        + tb_js.split('$("#chuongNut")?.addEventListener')[0]
        + """
        const h1 = dongThongBao({id:'1', loai:'ai_chuyen_giao', nhan_loai:'AI chuyển giao', tieu_de:'AI chuyển hội thoại', noi_dung:'Model dừng bất thường (tool_calls)', tao_luc:'2026-11-25T21:00:00Z', da_doc:false});
        const h2 = dongThongBao({id:'2', loai:'ai_chuyen_giao', nhan_loai:'AI chuyển giao', tieu_de:'AI chuyển hội thoại', noi_dung:'Độ tin cậy thấp (0.25)', tao_luc:'2026-11-25T21:00:00Z', da_doc:true});
        console.log(JSON.stringify({ h1, h2 }));
        """
    )
    r = chay_node(node, ma, capture_output=True, text=True, encoding="utf-8", timeout=20)
    assert r.returncode == 0, r.stderr
    res = json.loads(r.stdout)
    assert "tool_calls" not in res["h1"]
    assert "lỗi kỹ thuật" in res["h1"].lower()
    assert "chuong__huongdan" in res["h1"]
    assert "0.25" not in res["h2"]
    assert "căn cứ" in res["h2"].lower()


def test_ux16_03_phan_biet_loai_loi_ai():
    from agent.ai_agent import agent as brain

    assert "lỗi kỹ thuật" in brain._mo_ta_ly_do_dung("tool_calls").lower()
    assert "vượt giới hạn độ dài" in brain._mo_ta_ly_do_dung("MAX_TOKENS").lower()
    assert "nhân viên kiểm tra" in brain._mo_ta_ly_do_dung("SAFETY").lower()


def test_hidden_la_quy_tac_nen_toan_dashboard():
    compact = " ".join((ROOT / "dashboard/app.css").read_text(encoding="utf-8").split())
    assert "[hidden] { display: none !important; }" in compact


def test_hidden_thang_btn_inline_flex():
    compact = " ".join((ROOT / "dashboard/app.css").read_text(encoding="utf-8").split())
    assert compact.index("[hidden] { display: none !important; }") < compact.index(
        ".btn { display: inline-flex;"
    )


def test_nut_xem_them_doc_con_nua_tu_backend():
    js = (ROOT / "dashboard/src/van-hanh/19-thong-bao.js").read_text(encoding="utf-8")
    assert 'chuong.conNua = d.con_nua;' in js
    assert '$("#chuongThem").hidden = !chuong.conNua;' in js


def test_danh_sach_rong_khong_tu_bat_nut_xem_them():
    """Danh sách rỗng chỉ vẽ empty-state; quyền hiện nút vẫn do con_nua."""
    js = (ROOT / "dashboard/src/van-hanh/19-thong-bao.js").read_text(encoding="utf-8")
    assert "chuong.ds.length" in js
    assert "chuong.conNua" in js
    assert "chuong.ds.length ||" not in js


def test_cac_component_hidden_khac_van_duoc_bao_ve():
    """Lưới hồi quy cho form, tab, rail và popup ngoài nút thông báo."""
    html = (ROOT / "dashboard/index.html").read_text(encoding="utf-8")
    for marker in (
        'id="loginMa" hidden',
        'id="railCaiDatCon" hidden',
        'class="tabpanel" id="cv-ca-truc" data-gan="cv-ca-truc" role="tabpanel" hidden',
        'id="chuongKhung" role="dialog" aria-label="Thông báo" hidden',
    ):
        assert marker in html


# =====================================================================
#  BA-TB-01 API Chưa đọc vs Cần xử lý (từ test_ba_tb_01_trang_thai_thong_bao.py)
# =====================================================================

def test_ba_tb_01_giao_lai_hoi_thoai_va_doc_tat_ca_giu_nguyen_can_xu_ly(app_that, monkeypatch):
    """
    1) Giao hội thoại Lan -> Lan đọc -> chuyển Minh -> giao lại Lan: lượt cũ không hồi sinh.
    2) Đánh dấu tất cả đã đọc không làm mất dòng Cần xử lý.
    3) Nhân viên khác duyệt đơn / hoàn thành việc -> người chưa đọc tự hết Cần xử lý nhưng giữ chưa đọc.
    """
    _ghi_bao(monkeypatch)
    qt = _quan_tri_vao(app_that)
    tk = _kenh_webchat(qt)

    r_vt = qt.post("/api/vai-tro", json={
        "ten": "NV TB01", "quyen": ["hoi_thoai.doc", "hoi_thoai.nhan", "don.doc", "don.sua"],
    })
    assert r_vt.status_code == 201, r_vt.text
    vt = r_vt.json()["id"]
    lan_id, lan = _nhan_vien_moi(qt, "lan_tb01", vai_tro=None)
    minh_id, minh = _nhan_vien_moi(qt, "minh_tb01", vai_tro=None)
    for uid in (lan_id, minh_id):
        assert qt.put(f"/api/nguoi-dung/{uid}/vai-tro", json={"vai_tro": [vt]}).status_code == 200
        _mot(app_that, "INSERT INTO account_memberships(account_id, user_id) VALUES($1::uuid, $2::uuid) RETURNING account_id", tk, uid)

    _khach_nhan(app_that, tk, "Chị Hoa TB01", "cần hỗ trợ")
    cid = _cid_moi_nhat(app_that, tk)

    # Giao Lan lần 1
    v1 = _mot(app_that, "SELECT version FROM conversations WHERE id = $1::uuid", cid)["version"]
    r1 = qt.post(f"/api/inbox/conversations/{cid}/takeover",
                 json={"expected_version": v1, "reason": "Giao Lan", "assignee_id": lan_id})
    assert r1.status_code == 200
    d_lan1 = _tb(lan)
    # 1 ai_chuyen_giao (da_xu_ly vì đã takeover, vẫn chưa đọc) + 1 duoc_giao_hoi_thoai (can_xu_ly, chưa đọc)
    assert d_lan1["can_xu_ly"] == 1 and d_lan1["chua_doc"] == 2
    tb_lan_cu_id = [x["id"] for x in d_lan1["thong_bao"] if x["loai"] == "duoc_giao_hoi_thoai"][0]

    # Lan đọc thông báo duoc_giao_hoi_thoai nhưng chưa xử lý hội thoại -> vẫn Cần xử lý = 1
    assert lan.post(f"/api/toi/thong-bao/{tb_lan_cu_id}/da-doc").status_code == 200
    d_sau_doc = _tb(lan)
    assert d_sau_doc["chua_doc"] == 1 and d_sau_doc["can_xu_ly"] == 1

    # Chuyển sang Minh -> Lan hết Cần xử lý
    r2 = qt.post(f"/api/inbox/conversations/{cid}/takeover",
                 json={"expected_version": r1.json()["version"], "reason": "Chuyển Minh", "assignee_id": minh_id})
    assert r2.status_code == 200
    assert _tb(lan)["can_xu_ly"] == 0

    # Giao NGƯỢC LẠI cho Lan lần 2 -> CHỈ có 1 dòng Cần xử lý mới (lượt cũ không hồi sinh)
    r3 = qt.post(f"/api/inbox/conversations/{cid}/takeover",
                 json={"expected_version": r2.json()["version"], "reason": "Giao lại Lan", "assignee_id": lan_id})
    assert r3.status_code == 200
    d_lan2 = _tb(lan)
    giao_lan = [x for x in d_lan2["thong_bao"] if x["loai"] == "duoc_giao_hoi_thoai"]
    assert len(giao_lan) == 2
    assert d_lan2["can_xu_ly"] == 1, f"Không được hồi sinh lượt cũ: {giao_lan}"
    cu_item = [x for x in giao_lan if x["id"] == tb_lan_cu_id][0]
    moi_item = [x for x in giao_lan if x["id"] != tb_lan_cu_id][0]
    assert cu_item["nhom"] == "da_xu_ly" and moi_item["nhom"] == "can_xu_ly"

    # Tạo đơn chờ duyệt (từ ERP bỏ cuộc danh_dau_bo_cuoc) -> cả Lan (được giao HT) và Quản trị thấy hoặc chỉ Lan
    from agent.erp.vong_dong_bo import PostgresKhoDon

    oid = str(uuid4())
    _mot(
        app_that,
        "INSERT INTO orders (id, ma_don, channel, khach_ten, khach_sdt, khach_dia_chi, items, tong_tien, trang_thai, conversation_id) "
        "VALUES ($1::uuid, 'DH-TB01-ERP', 'webchat', 'Chị Hoa TB01', '0909222333', 'HCM', '[]', 350000, 'cho_dong_bo', $2::uuid) RETURNING id",
        oid, cid,
    )
    _chay(app_that, PostgresKhoDon().danh_dau_bo_cuoc, UUID(oid), "ERP timeout")
    assert _tb(lan)["can_xu_ly"] == 2
    assert _tb(lan)["chua_doc"] == 3

    # Bấm Đánh dấu tất cả đã đọc -> chua_doc = 0, can_xu_ly VẪN = 2!
    assert lan.post("/api/toi/thong-bao/da-doc-het").status_code == 200
    sau_doc_het = _tb(lan)
    assert sau_doc_het["chua_doc"] == 0
    assert sau_doc_het["can_xu_ly"] == 2

    # Quản trị (người khác) duyệt đơn thành công -> thông báo đơn chuyển da_xu_ly cho Lan
    # Chú ý không gọi ERP thật nên patch day_don_da_luu
    from types import SimpleNamespace
    from agent.erp import day_don

    async def _erp_ok(*a, **kw):
        return SimpleNamespace(ket_cuc="thanh_cong", erp_ma_don="SO-TEST-01", ly_do="")

    monkeypatch.setattr(day_don, "day_don_da_luu", _erp_ok)
    r_app = qt.post(f"/api/orders/{oid}/approve")
    assert r_app.status_code == 200, r_app.text
    assert r_app.json()["erp"] == "thanh_cong"

    sau_duyet = _tb(lan)
    assert sau_duyet["can_xu_ly"] == 1
    don_tb = [x for x in sau_duyet["thong_bao"] if x["loai"] == "can_duyet"][0]
    assert don_tb["nhom"] == "da_xu_ly"


def test_ba_kenh_01_1_va_01_2_thong_bao_sach_kenh_va_phong_thu(app_that):
    """
    Kiểm chứng BA-KENH-01.1 & BA-KENH-01.2 trên Thông báo nội bộ:
      - Thông báo trên hội thoại `zalocrm`/`chatwoot` hiển thị nhãn nền tảng chuẩn hoặc `Chưa xác định`,
        không lộ tên adapter `zalocrm`/`chatwoot`.
      - Thông báo gắn với hội thoại/đơn hàng `phong_thu` bị loại khỏi danh sách và bộ đếm `can_xu_ly`/`chua_doc`.
    """
    from agent.operations import thong_bao_noi_bo as tb_nb

    qt = _quan_tri_vao(app_that)
    r_toi = qt.get("/api/toi")
    assert r_toi.status_code == 200
    qt_id = UUID(r_toi.json()["id"])

    async def dung_va_gui():
        from agent import db
        async with db._pool.acquire() as conn:
            tk_crm = await conn.fetchval(
                "INSERT INTO channel_accounts (channel, display_name, status, external_account_id) "
                "VALUES ('zalocrm', 'CRM TB', 'disabled', 'crm-tb-1') RETURNING id"
            )
            tk_pt = await conn.fetchval(
                "INSERT INTO channel_accounts (channel, display_name, status, external_account_id) "
                "VALUES ('webchat', 'Phòng thử agent', 'disabled', 'phong-thu') RETURNING id"
            )

            async def tao_ht(tk, ch, nt, ext, ten):
                kh = await conn.fetchval("INSERT INTO contacts (display_name) VALUES ($1) RETURNING id", ten)
                cp = await conn.fetchval(
                    "INSERT INTO contact_points (contact_id, channel_account_id, external_user_id) "
                    "VALUES ($1, $2, $3) RETURNING id",
                    kh, tk, ext,
                )
                return await conn.fetchval(
                    "INSERT INTO conversations (account_id, channel, nen_tang, external_id, customer_ref, customer_name, contact_id, contact_point_id, status, mode, state) "
                    "VALUES ($1, $2, $3, $4, $4, $5, $6, $7, 'escalated', 'human', 'open') RETURNING id",
                    tk, ch, nt, ext, ten, kh, cp,
                )

            c_zl = await tao_ht(tk_crm, "zalocrm", "zalo_personal", "u-tb-zl", "Khách TB Zalo")
            c_kr = await tao_ht(tk_crm, "zalocrm", None, "u-tb-kr", "Khách TB Chưa XĐ")
            c_pt = await tao_ht(tk_pt, "phong_thu", "phong_thu", "phong-thu", "Khách thử TB")
            dh_pt = await conn.fetchval(
                "INSERT INTO orders (ma_don, channel, khach_ten, khach_sdt, khach_dia_chi, items, tong_tien, trang_thai, conversation_id) "
                "VALUES ('DH-TB-PT', 'khac', 'Khách thử TB', '0909000111', 'HCM', '[]', 100000, 'cho_duyet', $1) RETURNING id",
                c_pt,
            )
            await tb_nb._ghi(
                conn, [qt_id],
                loai="ai_chuyen_giao",
                tieu_de="Chuyển khách TB Zalo",
                conversation_id=c_zl,
            )
            await tb_nb._ghi(
                conn, [qt_id],
                loai="ai_chuyen_giao",
                tieu_de="Chuyển khách TB chưa rõ",
                conversation_id=c_kr,
            )
            await tb_nb._ghi(
                conn, [qt_id],
                loai="ai_chuyen_giao",
                tieu_de="Chuyển khách thử",
                conversation_id=c_pt,
            )
            await tb_nb._ghi(
                conn, [qt_id],
                loai="can_duyet",
                tieu_de="Đơn thử cần duyệt",
                order_id=dh_pt,
            )
        return str(c_zl), str(c_kr), str(c_pt), str(dh_pt)

    c_zl, c_kr, c_pt, dh_pt = _chay(app_that, dung_va_gui)
    tb = _tb(qt)
    assert tb["can_xu_ly"] == 2
    assert tb["chua_doc"] == 2
    ds = {x["lien_ket"]["id"]: x for x in tb["thong_bao"]}
    assert set(ds.keys()) == {c_zl, c_kr}
    assert c_pt not in ds and dh_pt not in ds
    assert ds[c_zl]["kenh"] == "Zalo"
    assert ds[c_kr]["kenh"] == "Chưa xác định"
    for item in ds.values():
        kenh_txt = (item.get("kenh") or "").lower()
        assert "zalocrm" not in kenh_txt and "chatwoot" not in kenh_txt and "phong_thu" not in kenh_txt


def test_chot_can_duyet_hong_khong_lam_hong_viec_duyet(monkeypatch):
    """Đề xuất đã duyệt xong mà chốt chuông `can_duyet` hỏng thì KHÔNG nổ ra
    người duyệt (đề xuất sẽ kẹt ở da_duyet, không thi hành) — chỉ ghi sự kiện."""
    import asyncio
    import uuid

    from agent import db
    from agent.operations import thong_bao_noi_bo as tb

    su_kien = []

    class _Hong:
        async def __aenter__(self):
            raise RuntimeError('relation "thong_bao" does not exist')

        async def __aexit__(self, *a):
            return False

    async def log_event(kind, **kw):
        su_kien.append((kind, kw))

    monkeypatch.setattr(db, "_pool", object())
    monkeypatch.setattr(db, "log_event", log_event)
    monkeypatch.setattr(tb, "_ket_noi", lambda conn: _Hong())
    asyncio.run(tb.ket_thuc_duyet_de_xuat(None, uuid.uuid4()))
    asyncio.run(tb.ket_thuc_duyet_don(None, uuid.uuid4()))
    assert [k for k, _ in su_kien] == ["thong_bao.loi_chot_can_duyet"] * 2
