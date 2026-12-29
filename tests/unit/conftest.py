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


@pytest.fixture(autouse=True)
def _danh_muc_la_hang_mau(monkeypatch, tmp_path):
    """
    Test đơn vị không có CSDL: khai rõ "cửa hàng chưa nhập món nào", tức hàng mẫu.

    Trỏ cả tệp của bản cũ đi nơi khác, để máy có `data/catalog.json` thật và máy
    vừa clone cho cùng một kết quả.
    """
    from agent.commerce import bang_san_pham

    async def chua_co(_conn=None):
        return None

    monkeypatch.setattr(bang_san_pham, "_doc_bang", chua_co)
    monkeypatch.setattr(bang_san_pham, "CATALOG_PATH", tmp_path / "khong-co-catalog.json")
    monkeypatch.setattr(bang_san_pham, "_ten_da_biet", None)
