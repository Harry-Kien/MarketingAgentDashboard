"""Ép gọi một công cụ phải thành đúng trường của từng nhà cung cấp; không ép thì thân yêu cầu không đổi."""
from __future__ import annotations

import asyncio

import httpx
import pytest

from agent.ai_agent import llm
from agent.config import settings

CONG_CU = [{"name": "tra_cuu_san_pham", "description": "x", "input_schema": {"type": "object", "properties": {}}}]
TRA_LOI = {
    "candidates": [{"content": {"parts": [{"text": "ok"}]}, "finishReason": "STOP"}],
    "choices": [{"message": {"content": "ok"}, "finish_reason": "stop"}],
}


def _than_gui(monkeypatch, nha: str, ep: str | None) -> dict:
    thay: dict = {}

    async def post(self, url, *, headers=None, json=None, **kw):
        thay.update(json)
        return httpx.Response(200, json=TRA_LOI, request=httpx.Request("POST", url))

    monkeypatch.setattr(httpx.AsyncClient, "post", post)
    monkeypatch.setattr(settings, "llm_provider", nha)
    monkeypatch.setattr(settings, "gemini_api_key", "khoa-gia")
    monkeypatch.setattr(settings, "openai_api_key", "khoa-gia", raising=False)
    asyncio.run(llm.complete(
        system=llm.cached_system("s"), messages=[{"role": "user", "content": "giá?"}],
        model="m", tools=CONG_CU, ep_cong_cu=ep,
    ))
    return thay


def test_gemini_ep_dung_cong_cu(monkeypatch):
    than = _than_gui(monkeypatch, "gemini_api", "tra_cuu_san_pham")
    assert than["toolConfig"] == {
        "functionCallingConfig": {"mode": "ANY", "allowedFunctionNames": ["tra_cuu_san_pham"]}}


def test_openai_ep_dung_cong_cu(monkeypatch):
    than = _than_gui(monkeypatch, "openai", "tra_cuu_san_pham")
    assert than["tool_choice"] == {"type": "function", "function": {"name": "tra_cuu_san_pham"}}


@pytest.mark.parametrize("nha", ["gemini_api", "openai"])
def test_khong_ep_thi_mo_hinh_tu_chon(monkeypatch, nha):
    than = _than_gui(monkeypatch, nha, None)
    assert "toolConfig" not in than and "tool_choice" not in than
