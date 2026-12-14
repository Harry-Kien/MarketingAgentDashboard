"""
Trạng thái căn cứ của bản nháp AI (phiếu việc mục 16, phần còn lại).

Bốn trạng thái — đủ / chưa đầy đủ / không có / mâu thuẫn — do MÁY CHỦ phân
loại từ kết quả tra cứu thật của lượt, không từ lời tự đánh giá của model.
Xanh giả ở đây (gắn "đủ căn cứ" lên câu đứng trên hai nguồn trái nhau) nguy
hơn đỏ giả: người duyệt tin nhãn và bấm gửi.

Và ràng buộc gốc "AI không được khẳng định nghiệp vụ khi thiếu căn cứ" có
lưới trong MÃ canh — test cuối tệp chạy đúng đường ấy.
"""
from __future__ import annotations

import asyncio
import json
import uuid
from types import SimpleNamespace

import pytest

from agent.ai_agent import agent as brain
from agent.ai_agent.observability import dau_vet_ai
from agent.ai_agent.llm import LLMResult
from tests.nguon_ham import nguon_ca_luong


def _reply(text="Dạ ạ", cong_cu=(), tri_thuc=(), confidence=0.9, **k):
    return SimpleNamespace(text=text, cong_cu=list(cong_cu), tri_thuc=list(tri_thuc),
                           confidence=confidence, **k)


def _cc(ten, ket_qua, tham_so=None):
    return {"ten": ten, "tham_so": tham_so or {}, "ket_qua": ket_qua}


def _pl(r, nguong=0.55):
    return dau_vet_ai.phan_loai_can_cu(r, nguong=nguong)


SP_CO = _cc("tra_cuu_san_pham", {"tim_thay": True, "ten": "Kem dưỡng ẩm Aurora", "gia": 245000},
            {"ten_san_pham": "kem dưỡng"})
TL = {"title": "Chính sách đổi trả", "trich": "Đổi trả trong 7 ngày kể từ khi nhận hàng."}


def test_du_can_cu():
    kq = _pl(_reply("Kem giá 245.000đ ạ", cong_cu=[SP_CO], tri_thuc=[TL]))
    assert kq["ma"] == "du" and kq["thieu"] == [] and kq["mau_thuan"] == []


def test_khong_co_can_cu_kem_cau_cho_trung_lap():
    kq = _pl(_reply("Dạ có ạ", cong_cu=[_cc("tim_kien_thuc", {"tim_thay": False})]))
    assert kq["ma"] == "khong_co"
    assert kq["cau_cho"] == dau_vet_ai.CAU_CHO_TRUNG_LAP
    assert "KHÔNG" in kq["huong_dan"] or "Không" in kq["huong_dan"]


@pytest.mark.parametrize("r,chua", [
    # tài liệu khớp yếu, không dữ liệu hệ thống
    (_reply("Dạ được ạ", tri_thuc=[TL], confidence=0.2), "khớp yếu"),
    # một lần tra hụt giữa các lần tra trúng
    (_reply("Dạ ạ", cong_cu=[SP_CO, _cc("tra_cuu_don_hang", {"tim_thay": False})], tri_thuc=[TL]),
     "đơn hàng"),
    # câu trả lời nói số tiền mà lượt này không tra giá
    (_reply("Bên em giá 300.000đ ạ", tri_thuc=[TL], confidence=0.9), "số tiền"),
])
def test_chua_day_du_noi_ro_thieu_gi(r, chua):
    kq = _pl(r)
    assert kq["ma"] == "chua_du"
    assert any(chua in t for t in kq["thieu"]), kq["thieu"]


def test_mau_thuan_cung_cong_cu_hai_ket_qua():
    lan2 = _cc("tra_cuu_san_pham", {"tim_thay": True, "ten": "Kem dưỡng ẩm Aurora", "gia": 199000},
               {"ten_san_pham": "kem dưỡng"})
    kq = _pl(_reply("Giá 245.000đ", cong_cu=[SP_CO, lan2], tri_thuc=[TL]))
    assert kq["ma"] == "mau_thuan" and "gia" in kq["mau_thuan"][0]
    assert "Không chọn" in kq["huong_dan"]


def test_mau_thuan_gia_danh_muc_va_tai_lieu():
    tl = {"title": "Bảng giá tháng 10", "trich": "Kem dưỡng ẩm Aurora 199.000đ — ưu đãi."}
    kq = _pl(_reply("Giá 245.000đ", cong_cu=[SP_CO], tri_thuc=[tl]))
    assert kq["ma"] == "mau_thuan" and "199.000" in kq["mau_thuan"][0]


def test_tai_lieu_cung_gia_thi_khong_mau_thuan():
    tl = {"title": "Bảng giá", "trich": "Kem dưỡng ẩm Aurora 245.000đ."}
    assert _pl(_reply("Giá 245.000đ", cong_cu=[SP_CO], tri_thuc=[tl]))["ma"] == "du"


def test_mau_thuan_trang_thai_don_giua_hai_cong_cu():
    don = _cc("tra_cuu_don_hang", {"tim_thay": True, "ma_don": "AS1", "trang_thai": "da_chot"})
    vc = _cc("tra_cuu_van_chuyen", {"tim_thay": True, "ma_don": "AS1", "trang_thai_don": "da_huy"})
    assert _pl(_reply("Đơn đang giao ạ", cong_cu=[don, vc]))["ma"] == "mau_thuan"


def test_nhan_khong_co_phan_tram():
    for nhan in dau_vet_ai.TRANG_THAI_CAN_CU.values():
        assert "%" not in nhan
    kq = _pl(_reply("x", tri_thuc=[TL], confidence=0.2))
    assert "%" not in json.dumps(kq, ensure_ascii=False)


def test_dau_vet_mang_phan_loai_va_khong_lam_vo_dau_vet_khi_hong(monkeypatch):
    r = SimpleNamespace(text="x", cong_cu=[SP_CO], tri_thuc=[TL], confidence=0.9,
                        grounded=True, luoi_bat=None, escalate=False, escalate_reason="",
                        sources=[], goi_ky_nang=[], model="m", cost_usd=0.0,
                        tokens_in=0, tokens_out=0, latency_ms=0, vong=[])
    hs = SimpleNamespace(id=None, ten="", nguong_tu_tin=0.55)
    dv = dau_vet_ai.dung(r, ho_so=hs, che_do_chung="assist", duyet_rieng=False, tu_gui=False)
    assert dv["can_cu"]["ma"] == "du"

    def hong(*a, **k):
        raise RuntimeError("lỗi phân loại")
    monkeypatch.setattr(dau_vet_ai, "phan_loai_can_cu", hong)
    dv = dau_vet_ai.dung(r, ho_so=hs, che_do_chung="assist", duyet_rieng=False, tu_gui=False)
    assert dv["can_cu"]["ma"] is None and "lỗi phân loại" in dv["can_cu"]["loi"]
    assert dv["cong_cu"], "phân loại hỏng không được làm mất cả dấu vết"


# ══ Lưới trong MÃ: thiếu căn cứ thì không tự trả lời ═══════════════════════

def test_khong_tai_lieu_khong_du_lieu_thi_luoi_tin_cay_thap_chuyen_nguoi(monkeypatch):
    """
    Model trả lời trơn tru một câu nghiệp vụ ("được đổi trong 30 ngày") mà
    không có đoạn tài liệu nào, không công cụ nào trả dữ liệu. Lưới ③ phải
    chuyển người — và tin bị chuyển người không bao giờ tự gửi cho khách
    (xu_ly_tin_vao: `auto_send` đòi `not reply.escalate`).
    """
    async def fetchrow(sql, *a):
        return {"cost_usd": 0.0}

    async def con_ngan_sach():
        return True, 0.0, 0.0

    async def retrieve(q, k=5, **kw):
        return []

    async def cong_cu_dang_bat(tat_ca):
        return tat_ca

    async def complete(**kw):
        return LLMResult(text="Dạ bên em được đổi trả trong 30 ngày ạ.", model="m",
                         cost_usd=0.0, stop_reason="STOP")

    async def log_event(*a, **k):
        return None

    monkeypatch.setattr(brain.db, "fetchrow", fetchrow)
    monkeypatch.setattr(brain.db, "log_event", log_event)
    monkeypatch.setattr(brain.ngan_sach, "con_ngan_sach", con_ngan_sach)
    monkeypatch.setattr(brain.ngan_sach, "ghi_nhan", lambda c: None)
    monkeypatch.setattr(brain.rag, "retrieve", retrieve)
    monkeypatch.setattr(brain.rag, "as_context", lambda p: "")
    monkeypatch.setattr(brain.kho_ky_nang, "cong_cu_dang_bat", cong_cu_dang_bat)
    monkeypatch.setattr(brain.llm, "complete", complete)

    r = asyncio.run(brain.respond(conversation_id=uuid.uuid4(), history=[],
                                  question="hàng mua rồi đổi trả được bao lâu?"))
    assert r.escalate is True and r.luoi_bat == "tin_cay_thap"
    assert r.grounded is False
    assert dau_vet_ai.phan_loai_can_cu(r, nguong=0.55)["ma"] == "khong_co"


def test_tin_chuyen_nguoi_khong_bao_gio_tu_gui():
    import inspect

    from agent.omnichannel.inbox import xu_ly_tin_vao

    nguon = nguon_ca_luong(xu_ly_tin_vao.handle_inbound)
    assert 'auto_send = (che_do_chung == "auto" and not reply.escalate' in nguon


# ══ Đầu–cuối (TC-16-001): tin khách thật → model GIẢ → không câu nào tới khách ═

def test_dau_cuoi_khong_can_cu_thi_khach_khong_nhan_cau_khang_dinh(app_that, monkeypatch):
    """
    TC-16-001 đi đúng đường khách đi: webchat → `handle_inbound` → `respond`
    THẬT (sáu lớp lưới, phân loại căn cứ) với model GIẢ, chế độ TỰ ĐỘNG.

    Hai test trên canh từng mảnh: `respond` bật lưới ③, và `auto_send` đòi
    `not reply.escalate` (đọc mã nguồn). Mảnh nào cũng xanh mà chỗ nối hỏng
    — ví dụ một nhánh gửi mới bỏ qua `escalate`, hay dấu vết ghi sai trạng
    thái — thì khách vẫn nhận "đổi trả 30 ngày" mà không test nào đỏ. Ở đây
    đếm thẳng outbox và bản nháp trong Postgres.
    """
    import secrets as _bi_mat
    from uuid import uuid4

    from tests.conftest import GOC_WEB, _quan_tri

    from agent import db, runtime
    from agent.api.routes import TEN_COOKIE

    khang_dinh = "Dạ bên em được đổi trả trong 30 ngày ạ."
    goi_model: list[int] = []

    async def complete(**kw):
        goi_model.append(1)
        return LLMResult(text=khang_dinh, model="gia", cost_usd=0.0, stop_reason="STOP")

    async def retrieve(q, k=5, **kw):
        return []

    monkeypatch.setitem(runtime.STATE, "mode", "auto")
    monkeypatch.setattr(brain.llm, "complete", complete)
    monkeypatch.setattr(brain.rag, "retrieve", retrieve)

    khach = app_that
    _, token = khach.portal.call(_quan_tri, "sep_tc16")
    khach.cookies.set(TEN_COOKIE, token)
    r = khach.post("/api/channel-accounts", json={
        "channel": "webchat", "display_name": "Web TC16",
        "capabilities": {"send_text": True, "receive_message": True},
        "credentials": {"widget_secret": _bi_mat.token_urlsafe(24),
                        "allowed_origins": [GOC_WEB]},
    })
    assert r.status_code == 201, r.text
    tk = r.json()["id"]
    assert khach.post(f"/api/channel-accounts/{tk}/enable").status_code == 200
    khach.cookies.clear()
    r = khach.post(f"/webchat/{tk}/session", json={}, headers={"Origin": GOC_WEB})
    assert r.status_code == 200, r.text
    ve = r.json()["token"]
    r = khach.post(f"/webchat/{tk}/messages",
                   json={"client_message_id": str(uuid4()),
                         "text": "hàng mua rồi đổi trả được bao lâu?", "visitor_name": "Chị Hoa"},
                   headers={"Origin": GOC_WEB, "Authorization": f"Bearer {ve}"})
    assert r.status_code == 202, r.text

    async def doc():
        cid = (await db.fetchrow("SELECT id FROM conversations ORDER BY created_at LIMIT 1"))["id"]
        hang = [x["payload"] if isinstance(x["payload"], str)
                else json.dumps(x["payload"], ensure_ascii=False) for x in await db.fetch(
                    "SELECT payload FROM outbox_jobs WHERE conversation_id = $1", cid)]
        tin = [dict(x) for x in await db.fetch(
            "SELECT content, delivery_status, delivered, dau_vet_ai FROM messages "
            "WHERE conversation_id = $1 AND role = 'agent'", cid)]
        c = await db.fetchrow("SELECT status FROM conversations WHERE id = $1", cid)
        return hang, tin, c["status"]
    hang, tin, trang_thai = khach.portal.call(doc)

    assert goi_model, "model giả không được gọi — test không đi qua respond()"
    assert not any("30 ngày" in h for h in hang), "câu khẳng định thiếu căn cứ vào outbox"
    ban_nhap = [t for t in tin if t["content"] == khang_dinh]
    assert len(ban_nhap) == 1, tin
    assert ban_nhap[0]["delivery_status"] == "draft" and ban_nhap[0]["delivered"] is False
    dv = ban_nhap[0]["dau_vet_ai"]
    dv = json.loads(dv) if isinstance(dv, str) else dv
    assert dv["can_cu"]["ma"] == "khong_co", dv["can_cu"]
    assert dv["can_cu"]["cau_cho"] == dau_vet_ai.CAU_CHO_TRUNG_LAP
    assert trang_thai == "escalated"


# ══ Lưới ③ bắt NGUỒN MÂU THUẪN & tôn trọng thứ tự ưu tiên nguồn ERPNext (KD-01) ══

def _san_mau_thuan(
    monkeypatch,
    trich_tai_lieu: str,
    *,
    ket_qua_sp: dict | None = None,
    cau_tra_loi: str = "Dạ Kem dưỡng ẩm Aurora giá 245.000đ ạ.",
    tool_calls_override: list[dict] | None = None,
    run_tool_override=None,
):
    async def fetchrow(sql, *a):
        return {"cost_usd": 0.0}

    async def con_ngan_sach():
        return True, 0.0, 0.0

    async def retrieve(q, k=5, **kw):
        return [brain.rag.Passage(doc_title="Bảng giá tháng 10", content=trich_tai_lieu,
                                  score=0.9)]

    async def cong_cu_dang_bat(tat_ca):
        return tat_ca

    kich_ban = [
        LLMResult(
            text="",
            model="m",
            cost_usd=0.0,
            tool_calls=tool_calls_override
            or [{"id": "c1", "name": "tra_cuu_san_pham", "input": {"ten_san_pham": "kem dưỡng"}}],
        ),
        LLMResult(text=cau_tra_loi, model="m", cost_usd=0.0, stop_reason="STOP"),
    ]

    async def complete(**kw):
        return kich_ban.pop(0)

    async def run_tool(name, args, conversation_id=None):
        if run_tool_override is not None:
            return await run_tool_override(name, args, conversation_id)
        return ket_qua_sp or {"tim_thay": True, "ten": "Kem dưỡng ẩm Aurora", "gia": 245000}

    async def log_event(*a, **k):
        return None

    monkeypatch.setattr(brain.db, "fetchrow", fetchrow)
    monkeypatch.setattr(brain.db, "log_event", log_event)
    monkeypatch.setattr(brain.ngan_sach, "con_ngan_sach", con_ngan_sach)
    monkeypatch.setattr(brain.ngan_sach, "ghi_nhan", lambda c: None)
    monkeypatch.setattr(brain.rag, "retrieve", retrieve)
    monkeypatch.setattr(brain.rag, "as_context", lambda p: "")
    monkeypatch.setattr(brain.kho_ky_nang, "cong_cu_dang_bat", cong_cu_dang_bat)
    monkeypatch.setattr(brain.llm, "complete", complete)
    monkeypatch.setattr(brain.tools, "run_tool", run_tool)
    return asyncio.run(brain.respond(conversation_id=uuid.uuid4(), history=[],
                                     question="kem dưỡng ẩm Aurora giá bao nhiêu?"))


def test_nguon_mau_thuan_thi_luoi_3_chuyen_nguoi_khong_tu_gui(monkeypatch):
    r = _san_mau_thuan(monkeypatch, "Kem dưỡng ẩm Aurora 199.000đ — ưu đãi tháng 10.")
    assert dau_vet_ai.phan_loai_can_cu(r, nguong=0.55)["ma"] == "mau_thuan"
    assert r.escalate is True and r.luoi_bat == "tin_cay_thap"
    assert "mâu thuẫn" in r.escalate_reason.lower()


def test_nguon_khop_nhau_thi_khong_chuyen_nguoi(monkeypatch):
    """Đối chứng: cùng kịch bản, tài liệu cùng giá — lưới không được bắt oan."""
    r = _san_mau_thuan(monkeypatch, "Kem dưỡng ẩm Aurora 245.000đ — ưu đãi tháng 10.")
    assert dau_vet_ai.phan_loai_can_cu(r, nguong=0.55)["ma"] == "du"
    assert r.escalate is False and r.luoi_bat is None


def test_nguon_erpnext_tin_cay_thang_tai_lieu_cu_khi_ai_tra_loi_dung_gia_erp(monkeypatch):
    """KD-01 / ADR-KN05.2-001: Giá sống từ ERPNext thắng tài liệu RAG cũ khi AI nêu đúng giá ERPNext."""
    r = _san_mau_thuan(
        monkeypatch,
        "Kem dưỡng ẩm Aurora 199.000đ — ưu đãi tháng 10.",
        ket_qua_sp={
            "tim_thay": True,
            "ten": "Kem dưỡng ẩm Aurora",
            "gia": 245000,
            "nguon_thuong_mai": "erpnext",
        },
        cau_tra_loi="Dạ Kem dưỡng ẩm Aurora hiện có giá bán lẻ 245.000đ ạ.",
    )
    assert dau_vet_ai.phan_loai_can_cu(r, nguong=0.55)["ma"] == "du"
    assert r.escalate is False and r.luoi_bat is None


def test_nguon_erpnext_tin_cay_nhung_ai_trich_nham_gia_cu_tai_lieu_thi_luoi_3_chan(monkeypatch):
    """Nếu AI trượt và lặp lại giá cũ trong tài liệu RAG trái với giá ERPNext sống -> Lưới ③ phải chặn."""
    r = _san_mau_thuan(
        monkeypatch,
        "Kem dưỡng ẩm Aurora 199.000đ — ưu đãi tháng 10.",
        ket_qua_sp={
            "tim_thay": True,
            "ten": "Kem dưỡng ẩm Aurora",
            "gia": 245000,
            "nguon_thuong_mai": "erpnext",
        },
        cau_tra_loi="Dạ Kem dưỡng ẩm Aurora đang có giá 199.000đ ạ.",
    )
    assert dau_vet_ai.phan_loai_can_cu(r, nguong=0.55)["ma"] == "mau_thuan"
    assert r.escalate is True and r.luoi_bat == "tin_cay_thap"


def test_luoi_3_khong_che_giau_ket_qua_giao_dich_tao_don_hop_le_khi_rag_co_gia_cu(monkeypatch):
    """Khi lượt vừa chốt đơn xác thực (BR-CROSS-06), đoạn RAG cũ không được che giấu kết quả giao dịch."""
    async def _run_tx(name, args, conversation_id):
        if name == "tra_cuu_san_pham":
            return {"tim_thay": True, "ten": "Kem dưỡng ẩm Aurora", "gia": 245000}
        return {
            "tao_duoc": True,
            "trang_thai": "da_chot",
            "ma_don": "SAL-ORD-2026-0099",
            "tong_tien": 245000,
        }

    r = _san_mau_thuan(
        monkeypatch,
        "Kem dưỡng ẩm Aurora 199.000đ — ưu đãi tháng 10.",
        tool_calls_override=[
            {"id": "c1", "name": "tra_cuu_san_pham", "input": {"ten_san_pham": "kem dưỡng"}},
            {"id": "c2", "name": "tao_don_hang", "input": {"khach_da_xac_nhan": True}},
        ],
        run_tool_override=_run_tx,
        cau_tra_loi="Dạ em đã tạo đơn hàng SAL-ORD-2026-0099 tổng 245.000đ cho anh/chị rồi ạ.",
    )
    assert r.escalate is False and r.luoi_bat is None
    assert "SAL-ORD-2026-0099" in r.text
    assert dau_vet_ai.phan_loai_can_cu(r, nguong=0.55)["ma"] == "du"
