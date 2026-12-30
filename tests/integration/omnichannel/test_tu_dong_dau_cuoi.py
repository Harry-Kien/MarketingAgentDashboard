"""
Quy tắc tự động + Tin nhắn tự động ĐẦU-CUỐI: cấu hình trên dashboard → tin
khách thật → đúng những gì đã cấu hình, trên `agent.main.app` đầy đủ và
Postgres thật.

Mục 7.10 của bảng "Check list công việc": lưu, sửa, bật/tắt và CHẠY phải
đúng như cấu hình. Test từng mảnh (tests/integration/omnichannel/test_tu_dong.py,
tests/integration/omnichannel/test_tin_tu_dong.py) gọi thẳng `chay_tin_khach`; test này đi đúng
đường khách đi — webchat → `handle_inbound` → quy tắc → tin tự động → (AI
hoặc không) — để kiểm phối hợp BA-AI-06:
  - Quy tắc tự động KHÔNG gửi tin: chỉ gắn thẻ, tạo việc, chuyển người.
  - AI toàn cục bật → tạm ngừng cả 4 loại tin tự động (kể cả khi tắt AI theo kênh),
    vẫn cho phép cấu hình tin tự động và vẫn chạy quy tắc gắn thẻ/tạo việc.
  - AI toàn cục tắt → tin tự động tự khôi phục theo cấu hình đã lưu; tin thứ 2 khi
    chưa có nhân viên trả lời vẫn khớp Từ khóa; lặp trong 24h không gửi trùng; nhân
    viên đã nhắn thì không chen ngang.

Model KHÔNG được gọi: `brain.respond` được thay bằng hàm đếm lượt, trả một
câu cố định. Thứ cần kiểm là AI và Tin nhắn tự động CÓ chạy hay không ở từng tin.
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

    def patch(self, *a, **k):
        self._co()
        return self.khach.patch(*a, **k)


def _sql(khach, coro_fn, *args):
    return khach.portal.call(coro_fn, *args)


def _quan_tri_vao(khach) -> _Nguoi:
    _, token = _sql(khach, _quan_tri, "sep")
    return _Nguoi(khach, token)


def _kenh_webchat(qt: _Nguoi, *, agent_bat: bool = True) -> str:
    r = qt.post("/api/channel-accounts", json={
        "channel": "webchat", "display_name": "Web shop",
        "capabilities": {"send_text": True, "receive_message": True},
        "credentials": {"widget_secret": secrets.token_urlsafe(24),
                        "allowed_origins": [GOC_WEB]},
    })
    assert r.status_code == 201, r.text
    tk = r.json()["id"]
    assert qt.post(f"/api/channel-accounts/{tk}/enable").status_code == 200
    if not agent_bat:
        assert qt.post(
            f"/api/channel-accounts/{tk}/agent",
            json={"bat": False, "ly_do": "kiểm thử tắt AI theo kênh"},
        ).status_code == 200
    return tk


def _hoi_thoai_moi_nhat(khach):
    from agent import db

    async def doc():
        return (await db.fetchrow(
            "SELECT id FROM conversations ORDER BY created_at DESC LIMIT 1"
        ))["id"]
    return _sql(khach, doc)


CHAO = "Dạ shop chào chị, chị cần em tư vấn gì ạ?"
GIA = "Dạ bảng giá sỉ em gửi chị ngay ạ."
SHIP = "Dạ shop giao toàn quốc, phí ship 30.000đ ạ."


def _mo_phien(khach, tk: str) -> str:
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
        c = await db.fetchrow("SELECT status, mode FROM conversations WHERE id = $1", cid_)
        return {"mau": mau, "ai": ai, "viec": viec, "nhan": nhan,
                "status": c["status"], "mode": c["mode"]}
    return _sql(khach, doc, cid)


def test_quy_tac_cau_hinh_tren_dashboard_chay_dung_tren_luong_tin_vao(app_that, monkeypatch):
    """
    BƯỚC 1  Quản trị tạo 1 nhãn, 3 quy tắc (ưu tiên 10/20/30) và 3 tin tự động khi AI toàn cục
            ĐANG BẬT; quy tắc gửi mẫu bị 422; tin tự động mang `tra_loi_thay_ai=True` bị 422.
    BƯỚC 2  AI toàn cục BẬT + kênh BẬT: tin khớp «giá sỉ» → quy tắc vẫn gắn thẻ + tạo việc,
            tin tự động tạm ngừng hoàn toàn, AI trả lời bình thường.
    BƯỚC 3  AI toàn cục BẬT + kênh TẮT: tin khớp «ship» → tin tự động VẪN tạm ngừng (vì AI toàn
            cục bật), quy tắc vẫn tạo việc «Kiểm phí ship».
    BƯỚC 4  Tắt AI toàn cục → tin tự động tự khôi phục theo cấu hình đã lưu (cờ `bat` giữ nguyên):
            - Tin 1 (khách mới, khớp «giá sỉ» + chào mừng): gửi MỘT câu Từ khóa (thắng Chào mừng),
              AI không chạy, hội thoại chuyển `mode='human'`.
            - Tin 2 (cùng hội thoại `mode='human'`, nhân viên CHƯA trả lời, khớp «ship»): Từ khóa
              vẫn gửi bình thường (khắc phục lỗi tin thứ 2 khi Agent tắt).
            - Tin 3 (lặp «giá sỉ» trong 24 giờ): không gửi trùng, việc không tạo lại.
    BƯỚC 5  Tắt quy tắc trên dashboard: cờ «dừng xét quy tắc sau» giữ nguyên.
    BƯỚC 6  Nhân viên gửi tin trả lời thật trong hội thoại: tin tự động không chen ngang nữa,
            nhật ký ghi lý do liên quan nhân viên.
    BƯỚC 7  Bật lại AI toàn cục: `GET /api/tin-tu-dong` báo `ai_dang_bat=True`, cờ `bat` của các
            mẫu giữ nguyên, số lần gửi 7 ngày và nhật ký quy tắc đều khớp thực tế.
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

    async def dat_ai(bat: bool):
        await runtime.luu({"enabled": bat}, boi="sep")

    # BƯỚC 1 — AI toàn cục BẬT, vẫn cấu hình được Tin nhắn tự động.
    _sql(app_that, dat_ai, True)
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
    r = qt.post("/api/tin-tu-dong", json={
        "loai": "tu_khoa", "ten": "Cũ", "noi_dung": GIA, "tu_khoa": ["giá sỉ"],
        "tra_loi_thay_ai": True})
    assert r.status_code == 422 and "Trả lời thay AI" in r.text

    ttd = {}
    for body in ({"loai": "chao_mung", "ten": "Chào", "noi_dung": CHAO},
                 {"loai": "tu_khoa", "ten": "Giá sỉ", "noi_dung": GIA, "tu_khoa": ["giá sỉ"]},
                 {"loai": "tu_khoa", "ten": "Ship", "noi_dung": SHIP, "tu_khoa": ["ship"]}):
        r = qt.post("/api/tin-tu-dong", json=body)
        assert r.status_code == 201, r.text
        ttd[body["ten"]] = r.json()
    assert qt.get("/api/tin-tu-dong").json()["ai_dang_bat"] is True

    # BƯỚC 2 — AI toàn cục BẬT + kênh BẬT: tin tự động tạm ngừng, quy tắc & AI chạy bình thường.
    tk_bat = _kenh_webchat(qt, agent_bat=True)
    ve1 = _mo_phien(app_that, tk_bat)
    _nhan(app_that, tk_bat, ve1, "shop ơi cho em xin giá sỉ")
    cid1 = _hoi_thoai_moi_nhat(app_that)
    s1 = _trang_thai(app_that, cid1)
    assert s1["mau"] == [], "AI đang bật mà tin tự động vẫn gửi"
    assert s1["nhan"] == ["khách mới"] and s1["viec"] == ["Gửi bảng giá sỉ"]
    assert goi_ai == ["shop ơi cho em xin giá sỉ"] and s1["ai"] >= 1

    # BƯỚC 3 — AI toàn cục BẬT + kênh TẮT: tin tự động VẪN tạm ngừng; quy tắc vẫn tạo việc.
    tk_tat = _kenh_webchat(qt, agent_bat=False)
    ve2 = _mo_phien(app_that, tk_tat)
    _nhan(app_that, tk_tat, ve2, "phí ship bao nhiêu")
    cid2 = _hoi_thoai_moi_nhat(app_that)
    s2 = _trang_thai(app_that, cid2)
    assert s2["mau"] == [], "AI toàn cục đang bật mà kênh tắt lại gửi tin tự động"
    assert s2["viec"] == ["Kiểm phí ship"]
    assert len(goi_ai) == 1

    # BƯỚC 4 — Tắt AI toàn cục: tin tự động tự khôi phục, không mất cấu hình, tin 2 vẫn chạy.
    _sql(app_that, dat_ai, False)
    ve3 = _mo_phien(app_that, tk_bat)
    _nhan(app_that, tk_bat, ve3, "shop ơi cho em xin giá sỉ")
    cid3 = _hoi_thoai_moi_nhat(app_that)
    s3 = _trang_thai(app_that, cid3)
    assert s3["mau"] == [GIA], "từ khóa phải thắng chào mừng và gửi đúng một tin"
    assert s3["nhan"] == ["khách mới"] and s3["viec"] == ["Gửi bảng giá sỉ"]
    assert (s3["status"], s3["mode"]) == ("escalated", "human")
    assert len(goi_ai) == 1

    # Tin 2 trong hội thoại đã sang mode='human' nhưng chưa có nhân viên trả lời → Từ khóa vẫn chạy.
    _nhan(app_that, tk_bat, ve3, "phí ship bao nhiêu")
    s3 = _trang_thai(app_that, cid3)
    assert s3["mau"] == [GIA, SHIP], "tin thứ 2 khi Agent tắt (chưa có nhân viên nhắn) không khớp Từ khóa"
    assert len(goi_ai) == 1

    # Tin 3 lặp từ khóa «giá sỉ» trong 24 giờ → không gửi trùng, việc không tạo lại.
    _nhan(app_that, tk_bat, ve3, "giá sỉ serum thế nào ạ")
    s3 = _trang_thai(app_that, cid3)
    assert s3["mau"] == [GIA, SHIP], "từ khóa gửi lại trong 24 giờ"
    assert s3["viec"].count("Gửi bảng giá sỉ") == 1, "việc một-lần bị tạo lại"

    # BƯỚC 5 — nút Bật/Tắt quy tắc không làm mất cờ `dung_xet_sau`.
    r = qt.put(f"/api/tu-dong/{id_['Hỏi giá sỉ']}", json={
        k: v for k, v in r2.items() if k != "dung_xet_sau"} | {"bat": False})
    assert r.status_code == 200 and r.json()["bat"] is False
    assert r.json()["dung_xet_sau"] is True, "bấm Tắt làm mất cờ «dừng xét quy tắc sau»"

    # BƯỚC 6 — Nhân viên thật sự nhắn trong hội thoại → tin tự động không chen ngang nữa.
    r = qt.post("/api/tin-tu-dong", json={
        "loai": "tu_khoa", "ten": "Bảo hành", "noi_dung": "Dạ shop hỗ trợ bảo hành ạ.",
        "tu_khoa": ["bảo hành"]})
    assert r.status_code == 201, r.text

    async def nhan_vien_nhan(cid_):
        await db.execute(
            "INSERT INTO messages (conversation_id, role, content) "
            "VALUES ($1, 'staff', 'Em hỗ trợ chị ngay ạ')", cid_)
    _sql(app_that, nhan_vien_nhan, cid3)
    _nhan(app_that, tk_bat, ve3, "bảo hành thế nào shop")
    ly_do = [x["ly_do"] for x in qt.get("/api/tin-tu-dong/lan-gui?ket_qua=bo_qua").json()["lan_gui"]]
    assert any("nhân viên" in x for x in ly_do)

    # BƯỚC 7 — Kiểm số lần gửi 7 ngày khi đang xếp hàng; sau đó bật lại AI toàn cục:
    # cờ `bat` giữ nguyên, các job `ttd:*` chưa kịp gửi bị hủy tự động (chuyển sang `bo_qua`).
    ds_truoc = {t["ten"]: t for t in qt.get("/api/tin-tu-dong").json()["tin"]}
    assert ds_truoc["Giá sỉ"]["bat"] is True and ds_truoc["Giá sỉ"]["dem_7_ngay"].get("da_gui") == 1
    assert ds_truoc["Ship"]["bat"] is True and ds_truoc["Ship"]["dem_7_ngay"].get("da_gui") == 1
    assert ds_truoc["Bảo hành"]["dem_7_ngay"].get("bo_qua", 0) >= 1

    _sql(app_that, dat_ai, True)
    resp_ttd = qt.get("/api/tin-tu-dong").json()
    assert resp_ttd["ai_dang_bat"] is True
    ds = {t["ten"]: t for t in resp_ttd["tin"]}
    assert ds["Giá sỉ"]["bat"] is True and ds["Ship"]["bat"] is True
    # Job `ttd:*` còn pending trong outbox đã bị hủy khi bật AI.
    async def kiem_huy(cid_):
        return await db.fetch(
            "SELECT status, last_error FROM outbox_jobs "
            "WHERE conversation_id = $1 AND idempotency_key LIKE 'ttd:%'", cid_)
    huy = _sql(app_that, kiem_huy, cid3)
    assert len(huy) == 2 and all((r["status"], r["last_error"]) == ("cancelled", "ai_agent_enabled") for r in huy)
    assert [q["ten"] for q in qt.get("/api/tu-dong").json()["quy_tac"]] == [
        "Gắn thẻ khách mới", "Hỏi giá sỉ", "Hỏi ship"]
    lc = qt.get(f"/api/tu-dong/lan-chay?quy_tac_id={id_['Hỏi giá sỉ']}").json()["lan_chay"]
    assert len(lc) >= 2 and all(x["quy_tac"] == "Hỏi giá sỉ" for x in lc)
