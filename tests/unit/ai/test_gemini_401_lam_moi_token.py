"""
Vertex trả 401 thì làm mới token ADC và thử lại ĐÚNG MỘT lần.

ĐO ĐƯỢC TRÊN HỆ THỐNG THẬT
--------------------------
Nhật ký canh gác ghi "Model ngôn ngữ: Gemini 401 … invalid authentication
credentials" vào 12 ngày khác nhau từ 25.09 tới 16.11.2026, và lượt thử
22.12.2026 gặp nó ở câu thứ hai trong ba câu — cùng tiến trình, cùng token,
ba giây sau câu thứ nhất đã thành công. Lỗi thất thường, không phải khoá
hỏng: gọi lại ngay sau đó thì qua.

Bản trước coi 401 là "hỏng xác thực, thử lại vô ích" và ném ngay, nên mỗi
lần như vậy tin của khách rơi sang hàng chờ người.

VÌ SAO KHÔNG CHO 401 VÀO `MA_THU_LAI`
-------------------------------------
Thử lại 401 bằng ĐÚNG token cũ thì vô ích. Việc đúng là bỏ token đang giữ,
xin token mới, rồi gửi lại — và chỉ một lần: khoá hỏng thật thì lần thứ hai
cũng 401, lỗi vẫn nổi lên như trước, chỉ chậm thêm một lần gọi.

Gemini API (khoá API) KHÔNG có token để làm mới: 401 ở đó là khoá sai, ném
ngay như cũ.
"""
from __future__ import annotations

import asyncio

import httpx
import pytest

from agent import cau_hinh_dong as cd
from agent.ai_agent import llm
from agent.config import settings

_OK = {
    "candidates": [{"content": {"parts": [{"text": "ok"}]}, "finishReason": "STOP"}],
    "usageMetadata": {"promptTokenCount": 3, "candidatesTokenCount": 1},
}
_401 = {"error": {"code": 401, "message": "Request had invalid authentication credentials."}}


@pytest.fixture(autouse=True)
def _sach(monkeypatch):
    cd._gia_tri.clear()
    llm.xoa_cache_client()
    monkeypatch.setattr(settings, "gcp_project_id", "du-an-thu")


def _goi():
    return llm.complete(
        system=llm.cached_system("x"), messages=[{"role": "user", "content": "ok?"}],
        model="gemini-2.5-flash-lite", max_tokens=8,
    )


def _gia_post(monkeypatch, ma_lan_luot: list[int]):
    gui: list[dict] = []

    async def post(self, url, headers=None, json=None):
        gui.append(dict(headers or {}))
        ma = ma_lan_luot[min(len(gui) - 1, len(ma_lan_luot) - 1)]
        return httpx.Response(ma, json=_OK if ma == 200 else _401,
                              request=httpx.Request("POST", url))

    monkeypatch.setattr(httpx.AsyncClient, "post", post)
    return gui


def _gia_token(monkeypatch):
    """Mỗi lần bị BUỘC làm mới thì cấp token mới; không buộc thì trả token đang giữ."""
    trang_thai = {"so": 1, "buoc": 0}

    def vertex_token(lam_moi: bool = False) -> str:
        if lam_moi:
            trang_thai["so"] += 1
            trang_thai["buoc"] += 1
        return f"token-{trang_thai['so']}"

    monkeypatch.setattr(llm, "_vertex_token", vertex_token)
    return trang_thai


def test_vertex_401_mot_lan_thi_lam_moi_token_va_qua(monkeypatch):
    monkeypatch.setattr(settings, "llm_provider", "gemini")
    gui = _gia_post(monkeypatch, [401, 200])
    tk = _gia_token(monkeypatch)

    r = asyncio.run(_goi())

    assert r.text == "ok"
    assert tk["buoc"] == 1, "phải BUỘC làm mới token, không dùng lại token cũ"
    assert gui[0]["Authorization"] == "Bearer token-1"
    assert gui[1]["Authorization"] == "Bearer token-2", "lần gửi lại phải mang token MỚI"


def test_vertex_401_hai_lan_thi_van_nem_khong_lap_vo_han(monkeypatch):
    """Khoá hỏng thật: thử lại đúng một lần rồi để lỗi nổi lên như trước."""
    monkeypatch.setattr(settings, "llm_provider", "gemini")
    gui = _gia_post(monkeypatch, [401])
    tk = _gia_token(monkeypatch)

    with pytest.raises(RuntimeError, match="Gemini 401"):
        asyncio.run(_goi())
    assert len(gui) == 2
    assert tk["buoc"] == 1


def test_gemini_api_401_la_khoa_sai_nem_ngay(monkeypatch):
    """Khoá API không có gì để làm mới — gửi lại chỉ là chờ thêm rồi vẫn hỏng."""
    monkeypatch.setattr(settings, "llm_provider", "gemini_api")
    cd._gia_tri["GEMINI_API_KEY"] = "AIzaSAI"
    gui = _gia_post(monkeypatch, [401, 200])

    with pytest.raises(RuntimeError, match="Gemini 401"):
        asyncio.run(_goi())
    assert len(gui) == 1


def test_401_van_khong_nam_trong_ma_thu_lai_mu():
    """Thử lại mù bằng token cũ là vô ích — 401 có đường riêng, không vào danh sách chung."""
    assert 401 not in llm.MA_THU_LAI
