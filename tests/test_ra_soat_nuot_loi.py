"""
Canh các chỗ từng HỎNG IM LẶNG tìm ra trong đợt rà `except: pass` (09.12.2026).

Mỗi ca dưới đây là một lỗi có thật, không phải một dòng phong cách:

* bộ đệm kỹ năng đệm bản lui khi CSDL đọc hỏng → công cụ đã TẮT chạy lại,
  plugin/MCP biến mất tới lần ghi kế tiếp;
* bộ đệm địa chỉ GHN đệm danh sách RỖNG của một lần GHN trả 401/5xx → mọi
  vận đơn sau đó báo "không rõ quận", agent hỏi lại địa chỉ khách mãi;
* vòng định tuyến tự động dừng cả lượt ở hội thoại hỏng đầu tiên → các hội
  thoại xếp sau không bao giờ được giao, nhịp tim ngừng.
"""
from __future__ import annotations

import asyncio
import inspect
import logging
import sys
from pathlib import Path
from uuid import uuid4

import httpx
import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


# =====================================================================
#  Bộ đệm kỹ năng
# =====================================================================

def test_doc_ky_nang_hong_khi_co_csdl_thi_KHONG_dem_ban_lui(monkeypatch, caplog):
    from agent import db
    from agent.ky_nang import kho_ky_nang

    async def fetch_hong(*a, **k):
        raise ConnectionError("Postgres vừa khởi động lại")

    monkeypatch.setattr(db, "_pool", object())
    monkeypatch.setattr(db, "fetch", fetch_hong)
    kho_ky_nang.xoa_dem()
    try:
        with caplog.at_level(logging.WARNING, logger="agent.ky_nang.kho_ky_nang"):
            tat, plugin, goi = asyncio.run(kho_ky_nang._doc())
        assert (tat, plugin, goi) == (frozenset(), (), {})
        # Điểm mấu chốt: lượt sau phải đọc lại CSDL, không dùng bản lui đã đệm.
        assert kho_ky_nang._DEM is None
        assert "không đọc được ky_nang_cai_dat" in caplog.text
    finally:
        kho_ky_nang.xoa_dem()


def test_doc_ky_nang_khong_co_csdl_thi_van_dem_nhu_cu(monkeypatch):
    """Test và lệnh dòng lệnh không có pool: hành vi cũ giữ nguyên."""
    from agent import db
    from agent.ky_nang import kho_ky_nang

    async def fetch_hong(*a, **k):
        raise RuntimeError("không có pool")

    monkeypatch.setattr(db, "_pool", None)
    monkeypatch.setattr(db, "fetch", fetch_hong)
    kho_ky_nang.xoa_dem()
    try:
        asyncio.run(kho_ky_nang._doc())
        assert kho_ky_nang._DEM == (frozenset(), (), {})
    finally:
        kho_ky_nang.xoa_dem()


# =====================================================================
#  Bộ đệm địa chỉ GHN
# =====================================================================

QUAN = [{"DistrictID": 1442, "DistrictName": "Quận 1", "NameExtension": []}]
PHUONG = [{"WardCode": "20308", "WardName": "Phường Bến Nghé", "NameExtension": []}]


def _gia_httpx(monkeypatch, xu_ly):
    goc = httpx.AsyncClient

    def tao(*a, **k):
        k["transport"] = httpx.MockTransport(xu_ly)
        return goc(*a, **k)

    monkeypatch.setattr(httpx, "AsyncClient", tao)


def test_ghn_tra_loi_hong_thi_khong_dem_danh_sach_rong(monkeypatch, caplog):
    from agent.shipping import ghn

    hong = {"con": True}

    def xu_ly(req: httpx.Request) -> httpx.Response:
        if hong["con"]:
            return httpx.Response(401, json={"message": "token sai"})
        if req.url.path.endswith("/district"):
            return httpx.Response(200, json={"data": QUAN})
        return httpx.Response(200, json={"data": PHUONG})

    _gia_httpx(monkeypatch, xu_ly)
    ghn.xoa_cache_dia_chi()
    p = ghn.GHNShippingProvider(api_url="https://ghn.thu/shiip/public-api/v2",
                                token="t", shop_id="1")
    dia_chi = "12 Lê Lợi, Phường Bến Nghé, Quận 1, TP HCM"
    try:
        with caplog.at_level(logging.WARNING, logger="agent.shipping.ghn"):
            assert asyncio.run(p._resolve_address(dia_chi)) == (None, None)
        assert ghn._DISTRICTS_CACHE is None, "đệm [] của lần GHN hỏng = hỏng vĩnh viễn"
        assert "HTTP 401" in caplog.text

        # GHN hồi phục → lần sau phải phân giải được ngay, không kẹt bản đệm.
        hong["con"] = False
        assert asyncio.run(p._resolve_address(dia_chi)) == (1442, "20308")
    finally:
        ghn.xoa_cache_dia_chi()


def test_ghn_phuong_hong_thi_khong_dem_rong(monkeypatch):
    from agent.shipping import ghn

    def xu_ly(req: httpx.Request) -> httpx.Response:
        if req.url.path.endswith("/district"):
            return httpx.Response(200, json={"data": QUAN})
        return httpx.Response(503, text="bảo trì")

    _gia_httpx(monkeypatch, xu_ly)
    ghn.xoa_cache_dia_chi()
    p = ghn.GHNShippingProvider(api_url="https://ghn.thu/shiip/public-api/v2",
                                token="t", shop_id="1")
    try:
        assert asyncio.run(p._resolve_address("Phường Bến Nghé, Quận 1")) == (None, None)
        assert 1442 not in ghn._WARDS_CACHE
    finally:
        ghn.xoa_cache_dia_chi()


# =====================================================================
#  Vòng định tuyến tự động
# =====================================================================

class _Kho:
    def __init__(self, ids):
        self.ids = ids
        self.nhip = []

    async def pending_conversation_ids(self, limit=50):
        return self.ids

    async def heartbeat(self, worker_id):
        self.nhip.append(worker_id)


def test_mot_hoi_thoai_hong_khong_chan_ca_luot_quet():
    from agent.omnichannel.auto_routing import AutoRoutingWorker

    hong, tot = uuid4(), uuid4()

    class DichVu:
        def __init__(self):
            self.da_giao = []

        async def route(self, cid):
            if cid == hong:
                raise ValueError("dữ liệu hội thoại hỏng")
            self.da_giao.append(cid)
            return object()

    kho, dv = _Kho([hong, tot]), DichVu()
    w = AutoRoutingWorker(kho, dv)
    kq = asyncio.run(w.scan_once("kt"))

    assert dv.da_giao == [tot], "hội thoại xếp sau hội thoại hỏng phải vẫn được giao"
    assert kq == {"examined": 2, "assigned": 1}
    assert kho.nhip == ["kt"], "nhịp tim phải vẫn ghi dù có hội thoại lỗi"
    assert len(w.loi_lan_quet) == 1 and str(hong) in w.loi_lan_quet[0]


def test_vong_dinh_tuyen_ghi_su_kien_khi_co_hoi_thoai_loi():
    from agent.omnichannel.auto_routing import AutoRoutingWorker, auto_routing_loop

    class DichVu:
        async def route(self, cid):
            raise ValueError("hỏng")

    ghi: list[str] = []

    async def log_error(s: str) -> None:
        ghi.append(s)

    async def ngu(_s: float) -> None:
        raise asyncio.CancelledError

    w = AutoRoutingWorker(_Kho([uuid4()]), DichVu())
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(auto_routing_loop(w, worker_id="kt", log_error=log_error, sleep=ngu))
    assert len(ghi) == 1 and "1 hội thoại lỗi" in ghi[0]


# =====================================================================
#  Các chốt nhỏ còn lại
# =====================================================================

def test_danh_sach_don_chan_limit_ca_hai_dau():
    """limit=-1 là 500 từ Postgres; limit rất lớn là trả hết đơn kèm SĐT khách."""
    from agent.api import don_kho

    src = inspect.getsource(don_kho.list_orders)
    assert "LIMIT {max(1, min(int(limit), 200))}" in src


def test_doi_so_cong_cu_hong_thi_ghi_log():
    from agent.core import llm

    src = inspect.getsource(llm._complete_openai)
    assert 'logger.warning("llm: arguments JSON hỏng' in src
