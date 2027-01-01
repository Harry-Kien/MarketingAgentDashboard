"""
API phòng thử: chỉ quản trị, không tác dụng phụ, lỗi model không lộ khoá.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from agent.api.ai import phong_thu_agent as api
from tests.conftest import nguoi_thu, toan_quyen

from agent.api import routes
from agent.ai_agent.playground import phong_thu_phien as pp
from agent.evaluation import thu_nghiem
from agent.ai_agent.agent import Reply


def _app(quan_tri=True):
    app = FastAPI()
    app.include_router(api.router)
    # Ghi đè `nguoi_da_dang_nhap`, không phải `can_quyen(...)`: hàm sau trả
    # một closure MỚI mỗi lần gọi nên không có gì để nhắm vào.
    app.dependency_overrides[routes.nguoi_da_dang_nhap] = (
        (lambda: toan_quyen()) if quan_tri
        else (lambda: nguoi_thu())      # đã đăng nhập, chưa có quyền nào
    )
    return app


@pytest.fixture(autouse=True)
def _sach(monkeypatch):
    pp.xoa_het()
    thu_nghiem.xoa_dem()

    async def fetchrow(sql, *a):
        import uuid
        return {"id": uuid.uuid4()}

    monkeypatch.setattr(pp.db, "fetchrow", fetchrow)
    yield
    pp.xoa_het()
    thu_nghiem.xoa_dem()


@pytest.fixture
def tra_loi(monkeypatch):
    hop = {"trong_sandbox": []}

    async def respond(**kw):
        hop["trong_sandbox"].append(thu_nghiem.dang_thu.get())
        return Reply(text="Dạ sữa rửa mặt giá 245.000đ ạ.", cost_usd=0.02, latency_ms=300,
                     model="m", confidence=0.8, grounded=True, sources=["Bảng giá"],
                     cong_cu=[{"ten": "tra_cuu_san_pham", "tham_so": {}, "ket_qua": {"gia": 245000},
                               "ms": 5, "vong": 1, "thu_nghiem": False}],
                     vong=[{"cost_usd": 0.02, "tokens_in": 1, "tokens_out": 1, "latency_ms": 300, "so_cong_cu": 1}])

    monkeypatch.setattr(api.brain, "respond", respond)
    return hop


def test_nhan_vien_bi_403():
    c = TestClient(_app(quan_tri=False))
    assert c.post("/api/phong-thu/phien").status_code in (401, 403)


def test_tao_phien_hoi_va_xem_lai(tra_loi):
    c = TestClient(_app())
    pid = c.post("/api/phong-thu/phien").json()["id"]
    r = c.post(f"/api/phong-thu/phien/{pid}/hoi", json={"cau_hoi": "giá sữa rửa mặt?"})
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["tra_loi"].startswith("Dạ") and d["cong_cu"][0]["ten"] == "tra_cuu_san_pham"
    assert d["luoi_bat"] is None and d["phien"]["so_luot"] == 1
    assert d["cham"]["tu_cam"] == [] and "hinh_thuc" in d["cham"]
    assert tra_loi["trong_sandbox"] == [True]
    # Sổ chi phí thử là việc của `respond()` (đang bị giả ở test này), nên
    # ở đây chỉ kiểm con số API trả về. Xem
    # `test_chi_phi_thu_ghi_dung_mot_lan` cho phần sổ sách.
    assert d["phien"]["chi_phi"] == pytest.approx(0.02)
    xem = c.get(f"/api/phong-thu/phien/{pid}").json()
    assert xem["so_luot"] == 1 and xem["luot"][0]["khach"] == "giá sữa rửa mặt?"
    assert c.delete(f"/api/phong-thu/phien/{pid}").status_code == 204
    assert c.get(f"/api/phong-thu/phien/{pid}").status_code == 404


def test_chi_danh_dau_da_thu_khi_mo_hinh_chay_that(monkeypatch, tra_loi):
    """Màn "Bắt đầu" tin dấu này: ghi cả lượt chưa gọi mô hình là báo xong cho AI chưa chạy."""
    ghi = []

    async def log_event(kind, **kw):
        ghi.append(kind)
        raise RuntimeError("CSDL tắt")          # nhật ký hỏng không được làm mất câu trả lời

    monkeypatch.setattr(api.db, "log_event", log_event)
    c = TestClient(_app())
    pid = c.post("/api/phong-thu/phien").json()["id"]
    assert c.post(f"/api/phong-thu/phien/{pid}/hoi", json={"cau_hoi": "a?"}).status_code == 200
    assert ghi == ["phong_thu.hoi"]

    async def khong_goi(**kw):
        return Reply(text="Em chuyển nhân viên ạ.", escalate=True)

    monkeypatch.setattr(api.brain, "respond", khong_goi)
    assert c.post(f"/api/phong-thu/phien/{pid}/hoi", json={"cau_hoi": "b?"}).status_code == 200
    assert ghi == ["phong_thu.hoi"]


def test_chi_phi_thu_ghi_dung_mot_lan(monkeypatch):
    """
    Một lượt thử tốn 0.02 USD phải vào sổ ĐÚNG 0.02, không phải 0.04.

    Trước đây `respond()` ghi một lần rồi API ghi lại lần nữa — sổ gấp đôi
    thực tế, nên trần chi phí chặn ở đúng nửa số tiền người vận hành đặt,
    và không có gì nổ để ai biết. Test này KHÔNG giả `brain.respond`: nó
    giả các phụ thuộc của respond (như fixture `san` trong
    tests/unit/ai/test_reply_dau_vet.py) để lời gọi ghi sổ THẬT chạy đúng một lần.
    """
    from agent.ai_agent import agent as brain
    from agent.ai_agent.llm import LLMResult

    async def fetchrow(sql, *a):
        # Một hàm cho cả hai chỗ đọc: `pp.tao_phien` cần `id`, cửa trần chi
        # phí hội thoại trong `respond()` cần `cost_usd`.
        import uuid
        return {"id": uuid.uuid4(), "cost_usd": 0.0}

    async def con_ngan_sach():
        return True, 0.0, 0.0

    async def retrieve(q, k=5):
        return []

    async def cong_cu_dang_bat(tat_ca):
        return tat_ca

    async def complete(**kw):
        return LLMResult(text="Dạ mình thuộc loại da nào ạ?", model="m", cost_usd=0.02)

    async def run_tool(name, args, conversation_id=None):
        return {}

    monkeypatch.setattr(brain.db, "fetchrow", fetchrow)
    monkeypatch.setattr(brain.ngan_sach, "con_ngan_sach", con_ngan_sach)
    monkeypatch.setattr(brain.ngan_sach, "ghi_nhan", lambda c: None)
    monkeypatch.setattr(brain.rag, "retrieve", retrieve)
    monkeypatch.setattr(brain.rag, "as_context", lambda p: "")
    monkeypatch.setattr(brain.kho_ky_nang, "cong_cu_dang_bat", cong_cu_dang_bat)
    monkeypatch.setattr(brain.llm, "complete", complete)
    monkeypatch.setattr(brain.tools, "run_tool", run_tool)

    c = TestClient(_app())
    pid = c.post("/api/phong-thu/phien").json()["id"]
    # Không hỏi giá: câu hỏi giá mà chưa tra thì có thêm một vòng nhắc, tốn hai lần gọi.
    r = c.post(f"/api/phong-thu/phien/{pid}/hoi", json={"cau_hoi": "Shop tư vấn giúp em với"})
    assert r.status_code == 200, r.text
    assert thu_nghiem.da_tieu_hom_nay() == pytest.approx(0.02)


def test_ky_vong_bo_vang_duoc_cham(tra_loi):
    c = TestClient(_app())
    pid = c.post("/api/phong-thu/phien").json()["id"]
    d = c.post(f"/api/phong-thu/phien/{pid}/hoi", json={
        "cau_hoi": "giá?", "ky_vong": {"chuyen_nguoi": False, "phai_co": ["245"],
                                       "phai_co_mot_trong": [], "khong_duoc_co": ["trị dứt điểm"]},
    }).json()
    assert d["cham"]["so_voi_bo_vang"]["dat"] is True


def test_cau_hoi_rong_hoac_qua_dai_422(tra_loi):
    c = TestClient(_app())
    pid = c.post("/api/phong-thu/phien").json()["id"]
    assert c.post(f"/api/phong-thu/phien/{pid}/hoi", json={"cau_hoi": "  "}).status_code == 422
    assert c.post(f"/api/phong-thu/phien/{pid}/hoi", json={"cau_hoi": "x" * 2001}).status_code == 422


def test_ky_vong_sai_hinh_dang_422(tra_loi):
    # `phai_co` sai kiểu (số thay vì danh sách chuỗi) phải bị FastAPI chặn
    # ở tầng validate — TRƯỚC khi ghi_nhan/ghi_luot chạy, nên phiên vẫn sạch.
    c = TestClient(_app())
    pid = c.post("/api/phong-thu/phien").json()["id"]
    r = c.post(f"/api/phong-thu/phien/{pid}/hoi",
               json={"cau_hoi": "giá?", "ky_vong": {"phai_co": 123}})
    assert r.status_code == 422
    assert c.get(f"/api/phong-thu/phien/{pid}").json()["so_luot"] == 0


def test_het_tran_thu_429(tra_loi, monkeypatch):
    from agent import runtime

    monkeypatch.setitem(runtime.STATE, "phong_thu_tran_ngay_usd", 0.01)
    thu_nghiem.ghi_nhan(0.02)
    c = TestClient(_app())
    pid = c.post("/api/phong-thu/phien").json()["id"]
    r = c.post(f"/api/phong-thu/phien/{pid}/hoi", json={"cau_hoi": "giá?"})
    assert r.status_code == 429
    d = r.json()["detail"]
    assert d["tran"] == 0.01 and "trần" in d["ly_do"]


def test_tran_san_xuat_cham_thi_429_khong_phai_tra_loi(monkeypatch):
    async def respond(**kw):
        return Reply(text="Để em chuyển...", escalate=True, luoi_bat="tran_ngay",
                     escalate_reason="Chạm trần chi phí ngày (30.00/25.00 USD)")

    monkeypatch.setattr(api.brain, "respond", respond)
    c = TestClient(_app())
    pid = c.post("/api/phong-thu/phien").json()["id"]
    r = c.post(f"/api/phong-thu/phien/{pid}/hoi", json={"cau_hoi": "giá?"})
    assert r.status_code == 429 and "Chạm trần" in r.json()["detail"]["ly_do"]


def test_model_loi_502_khong_lo_khoa(monkeypatch):
    async def respond(**kw):
        raise RuntimeError("AuthenticationError: key AIzaBIMATTHAT1234567890 bị từ chối")

    monkeypatch.setattr(api.brain, "respond", respond)
    c = TestClient(_app())
    pid = c.post("/api/phong-thu/phien").json()["id"]
    r = c.post(f"/api/phong-thu/phien/{pid}/hoi", json={"cau_hoi": "giá?"})
    assert r.status_code == 502 and "AIzaBIMATTHAT1234567890" not in r.text
    assert "RuntimeError" in r.json()["detail"]
    assert c.get(f"/api/phong-thu/phien/{pid}").json()["so_luot"] == 0


def test_khoa_cat_ngang_ranh_200_van_bi_che(monkeypatch):
    # Khoá nằm vắt ngang mốc cắt 200 ký tự — nếu cắt trước rồi mới che thì
    # phần khoá sau mốc lọt qua nguyên vẹn. Phải che TRÊN THÔNG ĐIỆP ĐẦY ĐỦ.
    khoa = "AIzaSyABCDEFGHIJKLMNOPQRSTUVWXYZ123456"

    async def respond(**kw):
        raise RuntimeError("x" * 190 + khoa)

    monkeypatch.setattr(api.brain, "respond", respond)
    c = TestClient(_app())
    pid = c.post("/api/phong-thu/phien").json()["id"]
    r = c.post(f"/api/phong-thu/phien/{pid}/hoi", json={"cau_hoi": "giá?"})
    assert r.status_code == 502
    assert "AIzaSy" not in r.text


def test_phien_day_luot_409(tra_loi):
    c = TestClient(_app())
    pid = c.post("/api/phong-thu/phien").json()["id"]
    p = pp.lay_phien(pid)
    for i in range(pp.TOI_DA_LUOT):
        pp.ghi_luot(p, str(i), {"cost_usd": 0}, "ok")
    assert c.post(f"/api/phong-thu/phien/{pid}/hoi", json={"cau_hoi": "x"}).status_code == 409


def test_goi_y_doc_bo_vang(tmp_path):
    f = tmp_path / "g.jsonl"
    f.write_text(json.dumps({"id": "A1", "nhom": "tuan_thu", "hoi": "bầu dùng retinol?",
                             "chuyen_nguoi": True, "phai_co": [], "phai_co_mot_trong": [],
                             "khong_duoc_co": []}, ensure_ascii=False) + "\n", encoding="utf-8")
    goi_y = api.doc_goi_y(f)
    assert goi_y["tuan_thu"][0]["hoi"] == "bầu dùng retinol?"
    assert goi_y["tuan_thu"][0]["ky_vong"]["chuyen_nguoi"] is True


def test_goi_y_bo_qua_dong_hong(tmp_path):
    # Một dòng gõ tay hỏng (không phải JSON) không được kéo sập cả bảng gợi ý.
    f = tmp_path / "g.jsonl"
    f.write_text(
        json.dumps({"id": "A1", "nhom": "tuan_thu", "hoi": "bầu dùng retinol?",
                    "chuyen_nguoi": True, "phai_co": [], "phai_co_mot_trong": [],
                    "khong_duoc_co": []}, ensure_ascii=False)
        + "\n" + "not json" + "\n",
        encoding="utf-8",
    )
    goi_y = api.doc_goi_y(f)
    assert goi_y["tuan_thu"][0]["hoi"] == "bầu dùng retinol?"


def test_goi_y_thieu_khoa_thi_ra_danh_sach_rong(tmp_path):
    """
    Dòng bộ vàng viết tay thiếu một khoá là chuyện thường. Trả `null` xuống
    dashboard thì câu gợi ý ấy gửi `khong_duoc_co: null` lên `POST /hoi` và
    bị `KyVong` trả 422 — người dùng chỉ thấy nút bấm vào là hỏng.
    """
    f = tmp_path / "g.jsonl"
    f.write_text(json.dumps({"id": "A1", "nhom": "tuan_thu", "hoi": "bầu dùng retinol?"},
                            ensure_ascii=False) + "\n", encoding="utf-8")
    kv = api.doc_goi_y(f)["tuan_thu"][0]["ky_vong"]
    assert kv == {"chuyen_nguoi": False, "phai_co": [],
                  "phai_co_mot_trong": [], "khong_duoc_co": []}


def test_goi_y_endpoint_va_ngan_sach(tra_loi):
    c = TestClient(_app())
    assert isinstance(c.get("/api/phong-thu/goi-y").json(), dict)
    ns = c.get("/api/phong-thu/ngan-sach").json()
    assert set(ns) == {"da_tieu", "tran"}


def test_router_duoc_gan_va_cau_hinh_co_tran_thu():
    from fastapi.openapi.utils import get_openapi

    from agent import main

    spec = get_openapi(title="x", version="1", routes=main.app.routes)
    assert "/api/phong-thu/phien" in spec["paths"]
    assert "phong_thu_tran_ngay_usd" in routes._MO_TA_CAU_HINH
    assert "phong_thu_tran_ngay_usd" in routes.RuntimeBody.model_fields


def test_che_khong_dong_gi_khi_khong_co_khoa():
    assert api._che("abc") == "abc"


def test_che_thay_khoa_bang_dau_cham():
    thong_diep = "chuoi AIzaSyABCDEFGHIJKLMNOPQRSTUVWXYZ123 loi"
    assert "AIzaSy" not in api._che(thong_diep)
