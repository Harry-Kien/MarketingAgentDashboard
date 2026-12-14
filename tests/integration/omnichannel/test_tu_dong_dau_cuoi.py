"""
Quy tắc tự động + Tin nhắn tự động ĐẦU-CUỐI: cấu hình trên dashboard → tin
khách thật → đúng những gì đã cấu hình, trên `agent.main.app` đầy đủ và
Postgres thật.

Mục 7.10 của bảng "Check list công việc": lưu, sửa, bật/tắt và CHẠY phải
đúng như cấu hình. Test từng mảnh (tests/integration/omnichannel/test_tu_dong.py,
tests/integration/omnichannel/test_tin_tu_dong.py) gọi thẳng `chay_tin_khach`; test này đi đúng
đường khách đi — webchat → `handle_inbound` → quy tắc → tin tự động → (AI
hoặc không) — để thấy các mảnh nối nhau, đặc biệt chỗ giao giữa tin tự
động và AI: một tin khách không được nhận hai câu trả lời, và AI không được
im ở tin sau.

Từ BA-AI-06 quy tắc KHÔNG gửi tin: chỉ gắn thẻ, tạo việc, chuyển người. Câu
gửi khách nằm ở màn «Tin nhắn tự động».

Model KHÔNG được gọi: `brain.respond` được thay bằng hàm đếm lượt, trả một
câu cố định. Thứ cần kiểm là AI CÓ được gọi hay không ở từng tin.
"""
from __future__ import annotations

import os
import secrets
import sys
from pathlib import Path
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("GCP_PROJECT_ID", "test")

from tests.conftest import GOC_WEB, _quan_tri  # noqa: E402

# Trợ giúp chép gọn từ tests/integration/ai/test_nghiem_thu_saas.py chứ không import: import
# chéo giữa hai tệp test là một "gói" mà test_requirements không tra được, và
# là hai tệp không thể đổi độc lập.


class _Nguoi:
    """Một người dùng = một token phiên trên client chung (xem test_nghiem_thu_saas)."""

    def __init__(self, khach, token: str):
        self.khach, self.token = khach, token

    def _co(self):
        from agent.api.routes import TEN_COOKIE

        self.khach.cookies.set(TEN_COOKIE, self.token)

    def get(self, *a, **k):
        self._co()
        return self.khach.get(*a, **k)

    def post(self, *a, **k):
        self._co()
        return self.khach.post(*a, **k)

    def put(self, *a, **k):
        self._co()
        return self.khach.put(*a, **k)


def _sql(khach, coro_fn, *args):
    return khach.portal.call(coro_fn, *args)


def _quan_tri_vao(khach) -> _Nguoi:
    _, token = _sql(khach, _quan_tri, "sep")
    return _Nguoi(khach, token)


def _kenh_webchat(qt: _Nguoi) -> str:
    """Kênh webchat BẬT agent — để thấy AI có/không được gọi ở từng tin."""
    r = qt.post("/api/channel-accounts", json={
        "channel": "webchat", "display_name": "Web shop",
        "capabilities": {"send_text": True, "receive_message": True},
        "credentials": {"widget_secret": secrets.token_urlsafe(24),
                        "allowed_origins": [GOC_WEB]},
    })
    assert r.status_code == 201, r.text
    tk = r.json()["id"]
    assert qt.post(f"/api/channel-accounts/{tk}/enable").status_code == 200
    return tk


def _hoi_thoai_dau(khach):
    from agent import db

    async def doc():
        return (await db.fetchrow("SELECT id FROM conversations ORDER BY created_at LIMIT 1"))["id"]
    return _sql(khach, doc)

CHAO = "Dạ shop chào chị, chị cần em tư vấn gì ạ?"
GIA = "Dạ bảng giá sỉ em gửi chị ngay ạ."
SHIP = "Dạ shop giao toàn quốc, phí ship 30.000đ ạ."


def _mo_phien(khach, tk: str) -> str:
    """MỘT phiên webchat cho cả kịch bản: cùng khách, cùng hội thoại."""
    khach.cookies.clear()
    r = khach.post(f"/webchat/{tk}/session", json={}, headers={"Origin": GOC_WEB})
    assert r.status_code == 200, r.text
    return r.json()["token"]


def _nhan(khach, tk: str, ve: str, text: str) -> None:
    khach.cookies.clear()
    r = khach.post(f"/webchat/{tk}/messages",
                   json={"client_message_id": str(uuid4()), "text": text,
                         "visitor_name": "Chị Hoa"},
                   headers={"Origin": GOC_WEB, "Authorization": f"Bearer {ve}"})
    assert r.status_code == 202, r.text


def _trang_thai(khach, cid) -> dict:
    from agent import db

    async def doc(cid_):
        mau = [r["content"] for r in await db.fetch(
            "SELECT content FROM messages WHERE conversation_id = $1 AND content = ANY($2::text[]) "
            "ORDER BY created_at", cid_, [CHAO, GIA, SHIP])]
        ai = (await db.fetchrow("SELECT count(*) n FROM messages WHERE conversation_id = $1 "
                                "AND role = 'agent'", cid_))["n"]
        viec = [r["tieu_de"] for r in await db.fetch(
            "SELECT tieu_de FROM cong_viec WHERE conversation_id = $1", cid_)]
        nhan = [r["ten"] for r in await db.fetch(
            "SELECT n.ten FROM hoi_thoai_gan_nhan g JOIN nhan n ON n.id = g.nhan_id "
            "WHERE g.conversation_id = $1", cid_)]
        nhuong = (await db.fetchrow("SELECT count(*) n FROM events WHERE kind = 'tin_tu_dong.ai_nhuong' "
                                    "AND ref_id = $1", cid_))["n"]
        c = await db.fetchrow("SELECT status, mode FROM conversations WHERE id = $1", cid_)
        return {"mau": mau, "ai": ai, "viec": viec, "nhan": nhan, "nhuong": nhuong,
                "status": c["status"], "mode": c["mode"]}
    return _sql(khach, doc, cid)


def test_quy_tac_cau_hinh_tren_dashboard_chay_dung_tren_luong_tin_vao(app_that, monkeypatch):
    """
    BƯỚC 1  Quản trị tạo 1 nhãn, 3 quy tắc (ưu tiên 10/20/30) và 3 tin tự động qua API dashboard; quy tắc gửi mẫu bị 422.
    BƯỚC 2  Tin 1 khớp từ khoá «trả lời thay AI» VÀ là tin đầu: khách nhận MỘT tin (từ khoá thắng chào mừng), nhãn + việc của quy tắc được làm, AI KHÔNG trả lời tin này.
    BƯỚC 3  Tin 2 không khớp gì: AI trả lời bình thường.
    BƯỚC 4  Tin 3 khớp từ khoá thường: tin tự động NHƯỜNG AI, AI trả lời, nhật ký ghi lý do.
    BƯỚC 5  Tin 4 lặp từ khoá đã gửi: không gửi lại trong 24 giờ; việc không tạo lại; AI trả lời.
    BƯỚC 6  Tắt quy tắc trên dashboard: cờ «dừng xét quy tắc sau» giữ nguyên.
    BƯỚC 7  Nhân viên tiếp quản: từ khoá vẫn khớp nhưng KHÔNG gửi chen ngang, nhật ký ghi lý do; AI không trả lời.
    BƯỚC 8  Màn Tin nhắn tự động hiện số lần gửi 7 ngày; danh sách quy tắc hiện lần chạy cuối.
    """
    from agent import db, runtime
    from agent.ai_agent.agent import Reply
    from agent.omnichannel.inbox import xu_ly_tin_vao

    monkeypatch.setitem(runtime.STATE, "mode", "auto")
    goi_ai: list[str] = []

    async def respond(**k):
        goi_ai.append(k["question"])
        return Reply(text="Dạ serum bên em còn hàng ạ.", grounded=True)
    monkeypatch.setattr(xu_ly_tin_vao.brain, "respond", respond)

    # BƯỚC 1
    qt = _quan_tri_vao(app_that)
    r = qt.post("/api/nhan", json={"loai": "hoi_thoai", "ten": "khách mới"})
    assert r.status_code == 201, r.text
    nhan_moi = r.json()["id"]
    r1 = {"ten": "Gắn thẻ khách mới", "thu_tu": 10, "dieu_kien": {"lan_dau": True},
          "hanh_dong": [{"loai": "gan_nhan_hoi_thoai", "nhan_id": nhan_moi}]}
    r2 = {"ten": "Hỏi giá sỉ", "thu_tu": 20, "dieu_kien": {"chua_tu": ["giá sỉ"]},
          "hanh_dong": [{"loai": "tao_viec", "tieu_de": "Gửi bảng giá sỉ"}],
          "dung_xet_sau": True}
    r3 = {"ten": "Hỏi ship", "thu_tu": 30, "dieu_kien": {"chua_tu": ["ship"]},
          "hanh_dong": [{"loai": "tao_viec", "tieu_de": "Kiểm phí ship"}]}
    id_ = {}
    for body in (r1, r2, r3):
        r = qt.post("/api/tu-dong", json=body)
        assert r.status_code == 201, r.text
        id_[body["ten"]] = r.json()["id"]
    assert qt.post("/api/tra-loi-nhanh", json={"ma_tat": "chao", "noi_dung": CHAO}).status_code == 201
    r = qt.post("/api/tu-dong", json={**r1, "ten": "Gửi mẫu",
                                      "hanh_dong": [{"loai": "gui_mau", "ma_tat": "chao"}]})
    assert r.status_code == 422 and "Tin nhắn tự động" in r.text
    ttd = {}
    for body in ({"loai": "chao_mung", "ten": "Chào", "noi_dung": CHAO},
                 {"loai": "tu_khoa", "ten": "Giá sỉ", "noi_dung": GIA, "tu_khoa": ["giá sỉ"],
                  "tra_loi_thay_ai": True},
                 {"loai": "tu_khoa", "ten": "Ship", "noi_dung": SHIP, "tu_khoa": ["ship"]}):
        r = qt.post("/api/tin-tu-dong", json=body)
        assert r.status_code == 201, r.text
        ttd[body["ten"]] = r.json()
    tk = _kenh_webchat(qt)
    ve = _mo_phien(app_that, tk)

    # BƯỚC 2
    _nhan(app_that, tk, ve, "shop ơi cho em xin giá sỉ")
    cid = _hoi_thoai_dau(app_that)
    s = _trang_thai(app_that, cid)
    assert s["mau"] == [GIA], "từ khoá và chào mừng cùng khớp mà khách nhận hai câu"
    assert s["nhan"] == ["khách mới"] and s["viec"] == ["Gửi bảng giá sỉ"]
    assert goi_ai == [] and s["ai"] == 0, "tin tự động «trả lời thay AI» đã gửi mà AI vẫn trả lời"
    assert s["nhuong"] == 1 and (s["status"], s["mode"]) != ("escalated", "human")

    # BƯỚC 3
    _nhan(app_that, tk, ve, "serum còn hàng không")
    s = _trang_thai(app_that, cid)
    assert goi_ai == ["serum còn hàng không"] and s["ai"] >= 1, "AI im ở tin sau"
    assert s["mau"] == [GIA]

    # BƯỚC 4
    _nhan(app_that, tk, ve, "phí ship bao nhiêu")
    s = _trang_thai(app_that, cid)
    assert s["mau"] == [GIA], "từ khoá thường chen vào khi AI đang trả lời"
    assert len(goi_ai) == 2 and s["nhuong"] == 1

    # BƯỚC 5
    _nhan(app_that, tk, ve, "giá sỉ serum thế nào ạ")
    s = _trang_thai(app_that, cid)
    assert s["mau"] == [GIA], "từ khoá gửi lại trong 24 giờ"
    assert s["viec"].count("Gửi bảng giá sỉ") == 1, "việc một-lần bị tạo lại"
    assert len(goi_ai) == 3

    # BƯỚC 6 — đúng thân request nút Bật/Tắt cũ gửi: KHÔNG kèm hai cờ.
    r = qt.put(f"/api/tu-dong/{id_['Hỏi giá sỉ']}", json={
        k: v for k, v in r2.items() if k != "dung_xet_sau"} | {"bat": False})
    assert r.status_code == 200 and r.json()["bat"] is False
    assert r.json()["dung_xet_sau"] is True, "bấm Tắt làm mất cờ «dừng xét quy tắc sau»"

    # BƯỚC 7
    async def tiep_quan(cid_):
        await db.execute("UPDATE conversations SET mode = 'human', status = 'escalated' "
                         "WHERE id = $1", cid_)
    _sql(app_that, tiep_quan, cid)
    r = qt.put(f"/api/tin-tu-dong/{ttd['Ship']['id']}", json={
        "loai": "tu_khoa", "ten": "Ship", "noi_dung": SHIP, "tu_khoa": ["ship"],
        "tra_loi_thay_ai": True})
    assert r.status_code == 200, r.text
    _nhan(app_that, tk, ve, "ship về Hà Nội mất mấy ngày")
    s = _trang_thai(app_that, cid)
    assert s["mau"] == [GIA], "tin tự động chen vào lúc nhân viên đang tiếp"
    assert len(goi_ai) == 3

    # BƯỚC 8
    ds = {t["ten"]: t for t in qt.get("/api/tin-tu-dong").json()["tin"]}
    assert ds["Giá sỉ"]["dem_7_ngay"].get("da_gui") == 1
    assert ds["Ship"]["dem_7_ngay"].get("bo_qua", 0) >= 2
    ly_do = [x["ly_do"] for x in qt.get("/api/tin-tu-dong/lan-gui?ket_qua=bo_qua").json()["lan_gui"]]
    assert any("nhường AI" in x for x in ly_do)
    assert any("nhân viên" in x for x in ly_do)
    assert [q["ten"] for q in qt.get("/api/tu-dong").json()["quy_tac"]] == [
        "Gắn thẻ khách mới", "Hỏi giá sỉ", "Hỏi ship"]
    qd = {q["ten"]: q for q in qt.get("/api/tu-dong").json()["quy_tac"]}
    # Việc «Kiểm phí ship» đã tạo ở BƯỚC 4 — lần khớp sau bỏ qua (một lần mỗi hội thoại).
    assert qd["Hỏi ship"]["lan_chay_cuoi"]["ket_qua"] == "bo_qua"
    assert qd["Hỏi ship"]["bay_ngay"]["da_lam"] == 1
    lc = qt.get(f"/api/tu-dong/lan-chay?quy_tac_id={id_['Hỏi giá sỉ']}").json()["lan_chay"]
    assert len(lc) == 2 and all(x["quy_tac"] == "Hỏi giá sỉ" for x in lc)
