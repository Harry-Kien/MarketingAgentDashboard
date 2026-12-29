"""Fixture riêng cho test đơn vị: chạy không có CSDL."""
from __future__ import annotations

import pytest


@pytest.fixture(autouse=True)
def _khong_co_khuyen_mai(monkeypatch):
    """
    Lên đơn DỪNG khi không đọc được khuyến mãi (không chốt nguyên giá một đơn vừa
    được báo giảm). Test đơn vị không có CSDL nên phải khai rõ "không có chương
    trình nào". Hành vi dừng ấy được canh ở test_khuyen_mai_nha.py, trên CSDL thật.
    """
    from agent.commerce import khuyen_mai_nha

    async def khong_co():
        return []

    monkeypatch.setattr(khuyen_mai_nha, "dang_chay", khong_co)
