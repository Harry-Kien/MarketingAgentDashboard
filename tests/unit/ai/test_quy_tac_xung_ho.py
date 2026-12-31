"""
Kiểm thử quy tắc xưng hô AI (Đợt 4 — kế thừa từ integration/v21-commerce@1c882f6).

Xác minh không gọi API mô hình thật:
1. `agent/prompts/system.md` và `loi_he_thong()` giữ đầy đủ quy tắc xưng hô có căn cứ.
2. `respond()` truyền nguyên vẹn quy tắc này trong khối `stable` xuyên suốt hội thoại
   nhiều lượt (kể cả khi tên khách gợi giới tính, khi tin AI trước đó từng xưng sai,
   và khi kênh gắn `HoSo` riêng).
3. Không kéo nhầm prompt CTX-01..09 hay ERPNext Single SoR vào `main`.
"""
from __future__ import annotations

import asyncio
import uuid

from agent.ai_agent import agent as brain
from agent.ai_agent import agent_ho_so
from agent.ai_agent.llm import LLMResult
from agent.config import ROOT
from agent.ky_nang import goi as goi_ky_nang


def _chay(coro):
    return asyncio.run(coro)


def test_prompt_system_co_day_du_quy_tac_xung_ho_co_can_cu(monkeypatch):
    async def ten_thuong_hieu():
        return "BLANICA"

    monkeypatch.setattr(brain.tools, "ten_thuong_hieu_moi", ten_thuong_hieu)

    tep = (ROOT / "agent" / "prompts" / "system.md").read_text(encoding="utf-8")
    he_thong = _chay(brain.loi_he_thong())

    for van_ban in (tep, he_thong):
        assert '**Xưng hô:** Linh luôn tự xưng là "em"' in van_ban
        assert 'tuyệt đối không tự xưng "mình"' in van_ban
        assert 'mặc định gọi khách là "mình"' in van_ban
        assert 'không gọi khách là "bạn" và không viết "anh/chị"' in van_ban
        assert 'Chỉ gọi khách là "anh" hoặc "chị" khi CHÍNH KHÁCH HÀNG tự xưng' in van_ban
        assert "nếu khách chỉnh lại cách xưng hô thì đổi ngay ở lượt đó" in van_ban
        assert (
            "KHÔNG suy diễn giới tính từ tên hiển thị, ảnh, ngành mỹ phẩm, "
            "sản phẩm quan tâm hay người nhận quà"
        ) in van_ban
        assert (
            'KHÔNG BAO GIỜ tiếp tục dùng hoặc bắt chước cách xưng hô "anh"/"chị" '
            "sai từ các tin nhắn trước đó của AI"
        ) in van_ban
        assert "Duy trì MỘT cách xưng hô nhất quán trong TOÀN BỘ câu trả lời" in van_ban
        assert "Không chủ động hỏi giới tính nếu không cần thiết cho nghiệp vụ" in van_ban
        assert '"da mình bị viêm da cơ địa"' in van_ban
        assert '"da chị bị viêm da cơ địa"' not in van_ban

    assert "BLANICA" in he_thong
    assert "{THUONG_HIEU}" not in he_thong


def test_giu_nguyen_cau_truc_prompt_main_khong_mo_rong_ctx():
    tep = (ROOT / "agent" / "prompts" / "system.md").read_text(encoding="utf-8")
    for muc in (
        "# Nói chuyện như người thật",
        "# Chủ động dẫn khách tới quyết định",
        "# GIỚI HẠN QUẢNG CÁO MỸ PHẨM",
        "# Khi nào BẮT BUỘC gọi `chuyen_nhan_vien`",
        "# Giới hạn về dữ liệu",
        "## Khách gửi ảnh",
    ):
        assert muc in tep
    for ngoai_pham_vi in ("CTX-01", "CTX-02", "Single SoR", "ERPNext"):
        assert ngoai_pham_vi not in tep


def test_respond_truyen_quy_tac_xung_ho_xuyen_suot_hoi_thoai_nhieu_luot(monkeypatch):
    luot_goi: list[dict] = []
    tra_loi_mau = iter([
        "Dạ em chào mình ạ, da dầu mình ưu tiên làm sạch dịu nhẹ nha.",
        "Dạ với da đổ dầu vùng chữ T, mình xem thử gel rửa mặt dịu nhẹ bên em nha.",
        "Dạ em nhận yêu cầu của chị rồi ạ, chị cho em xin họ tên, số điện thoại và địa chỉ nhé.",
    ])

    async def fetchrow(sql, *a):
        return {"cost_usd": 0.0, "account_id": None}

    async def con_ngan_sach():
        return True, 0.0, 0.0

    async def retrieve(q, k=5):
        return [
            brain.rag.Passage(
                doc_title="Tư vấn da dầu",
                content=(
                    "Da dầu và da đổ dầu vùng chữ T ưu tiên làm sạch dịu nhẹ "
                    "với gel rửa mặt dịu nhẹ giúp thông thoáng lỗ chân lông."
                ),
                score=0.88,
            ),
        ]

    async def cong_cu_dang_bat(tat_ca):
        return tat_ca

    async def huong_dan(cau_hoi):
        return []

    async def ten_thuong_hieu():
        return "BLANICA"

    async def tu_tin_nhan(*a, **kw):
        return None

    async def lam_ngu_canh(*a, **kw):
        return "Hồ sơ khách hàng: Tên hiển thị Trần Thị Lan"

    async def doan_khuyen_mai(q):
        return []

    async def log_event(*a, **kw):
        return None

    async def complete(**kw):
        luot_goi.append({"system": kw["system"], "messages": kw["messages"]})
        return LLMResult(text=next(tra_loi_mau), model="m", cost_usd=0.005)

    monkeypatch.setattr(brain.db, "fetchrow", fetchrow)
    monkeypatch.setattr(brain.db, "log_event", log_event)
    monkeypatch.setattr(brain.ngan_sach, "con_ngan_sach", con_ngan_sach)
    monkeypatch.setattr(brain.ngan_sach, "ghi_nhan", lambda c: None)
    monkeypatch.setattr(brain.rag, "retrieve", retrieve)
    monkeypatch.setattr(brain.rag, "as_context", lambda p: "NGU CANH RAG")
    monkeypatch.setattr(brain.khuyen_mai_nha, "doan_cho_cau_hoi", doan_khuyen_mai)
    monkeypatch.setattr(brain.kho_ky_nang, "cong_cu_dang_bat", cong_cu_dang_bat)
    monkeypatch.setattr(brain.llm, "complete", complete)
    monkeypatch.setattr(brain.tools, "ten_thuong_hieu_moi", ten_thuong_hieu)
    monkeypatch.setattr(brain.ho_so_khach, "tu_tin_nhan", tu_tin_nhan)
    monkeypatch.setattr(brain.ho_so_khach, "lam_ngu_canh", lam_ngu_canh)
    monkeypatch.setattr(goi_ky_nang, "huong_dan_cho_luot", huong_dan)

    # Tắt đồng bộ cấu hình động từ CSDL trong unit test không có Postgres.
    from agent import cau_hinh_dong

    async def dong_bo_gia(*a, **kw):
        return None

    monkeypatch.setattr(cau_hinh_dong, "dong_bo", dong_bo_gia)

    cid = uuid.uuid4()
    he_thong_chuan = _chay(brain.loi_he_thong())

    # Lượt 1: tên hiển thị gợi giới tính nhưng khách chưa tự xưng -> stable giữ cấm suy diễn.
    r1 = _chay(brain.respond(
        conversation_id=cid,
        history=[],
        question="Shop ơi tư vấn giúp da dầu với",
        customer_ref="zalo:khach_1",
        channel="zalo_personal",
    ))
    assert not r1.escalate
    assert luot_goi[0]["system"]["stable"] == he_thong_chuan
    assert "KHÔNG suy diễn giới tính từ tên hiển thị" in luot_goi[0]["system"]["stable"]
    assert "Trần Thị Lan" in luot_goi[0]["system"]["volatile"]

    # Lượt 2: lịch sử có tin AI cũ lỡ gọi "chị", khách tự xưng "mình" -> stable giữ quy tắc sửa ngay.
    lich_su_cu = [
        {"role": "assistant", "content": "Dạ chào chị! Chị cần tìm sản phẩm gì ạ?"},
    ]
    r2 = _chay(brain.respond(
        conversation_id=cid,
        history=lich_su_cu,
        question="Da mình đổ dầu vùng chữ T lắm",
        customer_ref="zalo:khach_1",
        channel="zalo_personal",
    ))
    assert not r2.escalate
    assert luot_goi[1]["system"]["stable"] == he_thong_chuan
    assert 'bắt chước cách xưng hô "anh"/"chị" sai' in luot_goi[1]["system"]["stable"]
    assert luot_goi[1]["messages"][0]["content"] == "Dạ chào chị! Chị cần tìm sản phẩm gì ạ?"

    # Lượt 3: khách tự xưng "chị" + có hồ sơ agent kênh riêng -> HoSo không thể ghi đè SYSTEM.
    ho_so_kenh = agent_ho_so.HoSo(
        id="hs-zalo",
        ten="Tư vấn Zalo",
        huong_dan="Trả lời gọn, chốt nhu cầu nhanh.",
        nguong_tu_tin=0.6,
        tran_chi_phi=0.2,
    )
    r3 = _chay(brain.respond(
        conversation_id=cid,
        history=[*lich_su_cu, {"role": "user", "content": "Da mình đổ dầu vùng chữ T lắm"}],
        question="Chị chốt 1 tuýp gel rửa mặt nhé",
        customer_ref="zalo:khach_1",
        channel="zalo_personal",
        ho_so=ho_so_kenh,
    ))
    assert "chị" in r3.text.lower()
    assert luot_goi[2]["system"]["stable"] == he_thong_chuan
    assert "Tư vấn Zalo" in luot_goi[2]["system"]["volatile"]
    assert "Tư vấn Zalo" not in luot_goi[2]["system"]["stable"]
