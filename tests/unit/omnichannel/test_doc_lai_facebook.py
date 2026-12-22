"""Đọc lại tin Facebook: dựng tin giống hệt webhook, và ai được trả lời tin nào."""
from __future__ import annotations

import asyncio
import inspect
from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

import httpx
import pytest

from agent.channels import doc_lai_facebook as doc_lai
from agent.channels import registry
from agent.channels.messenger import FacebookAdapter
from agent.omnichannel.inbox import lay_bu_facebook as vong

TRANG = "773472375843659"
NOW = datetime(2026, 12, 21, 12, 0, tzinfo=timezone.utc)
TK = UUID(int=7)


def _luc(phut_truoc: float) -> str:
    return (NOW - timedelta(minutes=phut_truoc)).strftime("%Y-%m-%dT%H:%M:%S+0000")


def _adapter(tra, goi: list | None = None) -> FacebookAdapter:
    def xu_ly(req: httpx.Request) -> httpx.Response:
        if goi is not None:
            goi.append(req)
        kq = tra(req)
        return kq if isinstance(kq, httpx.Response) else httpx.Response(200, json=kq)
    return FacebookAdapter(
        account_id=TK,
        credentials={"access_token": "BIMAT", "app_secret": "s", "external_account_id": TRANG},
        client=httpx.AsyncClient(base_url="https://g", transport=httpx.MockTransport(xu_ly)))


def _tin(mid, phut, chu="", nguoi="psid1", **them):
    return {"id": mid, "created_time": _luc(phut), "message": chu,
            "from": {"id": nguoi, "name": "Lan"}, **them}


def _doc(ds):
    return asyncio.run(doc_lai.tin_cua_hoi_thoai(
        _adapter(lambda r: {"data": ds}), "t_1", NOW - timedelta(days=7)))


def test_khoa_chong_trung_va_ma_khach_giong_het_webhook():
    """Khác một ký tự là khách nhận hai câu trả lời cho một tin."""
    qua_webhook = _adapter(lambda r: {}).parse_nhieu({"object": "page", "entry": [{
        "id": TRANG, "messaging": [{"sender": {"id": "psid1"}, "timestamp": 1,
                                    "message": {"mid": "m_A", "text": "chào"}}]}]})[0]
    m = _doc([_tin("m_A", 5, "chào")]).tin_khach[0]
    for truong in ("dedupe_key", "channel", "conversation_ref", "customer_ref", "account_id", "text"):
        assert getattr(m, truong) == getattr(qua_webhook, truong), truong
    assert m.customer_name == "Lan"


def test_token_khong_nam_trong_url():
    goi: list = []
    ad = _adapter(lambda r: {"data": []}, goi)
    asyncio.run(doc_lai.cac_hoi_thoai(ad, NOW))
    assert "BIMAT" not in str(goi[0].url)
    assert goi[0].headers["authorization"] == "Bearer BIMAT"


def test_tin_cu_truoc_moi_sau_va_tach_tin_cua_trang():
    ht = _doc([_tin("m_3", 1, "ba"), _tin("m_2", 2, "đáp", nguoi=TRANG), _tin("m_1", 3, "một")])
    assert [m.text for m in ht.tin_khach] == ["một", "ba"]
    assert [ma for ma, _ in ht.tin_trang] == ["m_2"]


@pytest.mark.parametrize("dk,loai", [
    ({"attachments": {"data": [{"mime_type": "image/jpeg", "image_data": {"url": "u"}}]}}, "image"),
    ({"attachments": {"data": [{"mime_type": "video/mp4", "video_data": {"url": "u"}}]}}, "video"),
    ({"attachments": {"data": [{"mime_type": "audio/mp4", "file_url": "u"}]}}, "audio"),
    ({"sticker": "u"}, "image"),
])
def test_tin_chi_co_tep_van_la_tin(dk, loai):
    m = _doc([_tin("m_1", 1, **dk)]).tin_khach[0]
    assert m.attachments == [{"loai": loai, "url": "u", "goc": "u"}]
    assert not m.meta.get("standby")


def test_tin_khong_doc_duoc_thi_dua_cho_nguoi_khong_bo():
    m = _doc([_tin("m_1", 1)]).tin_khach[0]
    assert m.text == doc_lai.CHU_KHONG_DOC_DUOC
    assert vong.phan_loai(m, [], NOW) == "nguoi"


def test_loi_graph_nem_ra_khong_tra_rong():
    ad = _adapter(lambda r: httpx.Response(401, json={"error": {"code": 190, "message": "chết"}}))
    with pytest.raises(doc_lai.LoiDocLai) as e:
        asyncio.run(doc_lai.cac_hoi_thoai(ad, NOW))
    assert e.value.ma == 190


def test_lat_trang_toi_khi_het_hoac_qua_cu():
    def tra(req):
        if "after" not in req.url.params:
            return {"data": [{"id": "t1", "updated_time": _luc(1)}],
                    "paging": {"cursors": {"after": "x"}, "next": "https://g/n"}}
        return {"data": [{"id": "t2", "updated_time": _luc(2)}, {"id": "t3", "updated_time": _luc(9999)}],
                "paging": {"cursors": {"after": "y"}, "next": "https://g/n"}}
    ds = asyncio.run(doc_lai.cac_hoi_thoai(_adapter(tra), NOW - timedelta(hours=1)))
    assert [ma for ma, _ in ds] == ["t1", "t2"]


@pytest.mark.parametrize("phut_truoc,dap_sau_giay,mong", [
    (5, None, "ai"),
    (5, 8, "ai"),                  # câu chào tự động của Facebook, không phải người
    (5, 120, "nguoi"),             # nhân viên đã trả lời trong hộp thư Trang
    (60 * 30, None, "nguoi"),      # quá 24 giờ: AI gửi là tin chết
    (60 * 30, 600, "bo"),          # cũ và đã có người trả lời
])
def test_ai_duoc_tra_loi_tin_nao(phut_truoc, dap_sau_giay, mong):
    m = _doc([_tin("m_1", phut_truoc, "còn hàng không")]).tin_khach[0]
    ngoai = [] if dap_sau_giay is None else [m.received_at + timedelta(seconds=dap_sau_giay)]
    assert vong.phan_loai(m, ngoai, NOW) == mong


@pytest.fixture
def gia(monkeypatch):
    """Một Trang có một hội thoại; ghi lại tin được đưa vào hộp thư."""
    class G:
        tin = [_tin("m_1", 5, "xin chào")]
        cua_ta: set = set()
        nhan: list = []
        goi: list = []
    g = G()
    g.nhan, g.goi = [], []

    def tra(req):
        if req.url.path.endswith("/conversations"):
            return {"data": [{"id": "t_1", "updated_time": g.tin[0]["created_time"]}]}
        return {"data": g.tin}
    ad = _adapter(tra, g.goi)

    async def lay(_id):
        return ad

    async def ma(_ds):
        return g.cua_ta

    async def nhan(m, tasks=None):
        g.nhan.append(m)
        return uuid4()
    monkeypatch.setattr(vong.channels, "get_for_account", lay)
    monkeypatch.setattr(vong, "_ma_cua_ta", ma)
    monkeypatch.setattr(vong.hop_thu_ben, "nhan", nhan)
    g.quet = lambda moc: asyncio.run(vong.quet_tai_khoan(TK, moc, bay_gio=NOW))
    return g


def test_luot_yen_tinh_chi_mot_lenh_goi(gia):
    moc: dict = {}
    assert len(gia.quet(moc)) == 1
    so = len(gia.goi)
    assert gia.quet(moc) == []
    assert len(gia.goi) == so + 1


def test_cau_tra_loi_cua_chinh_ta_khong_bi_coi_la_nguoi_that(gia):
    gia.tin = [_tin("m_r", 2, "dạ", nguoi=TRANG), _tin("m_2", 3, "alo"), _tin("m_1", 5, "chào")]
    gia.cua_ta = {"m_r"}
    gia.quet({})
    assert [bool(m.meta.get("standby")) for m in gia.nhan] == [False, False]


def test_nhan_vien_da_dap_o_hop_thu_trang_thi_ai_dung_ngoai(gia):
    gia.tin = [_tin("m_r", 2, "dạ", nguoi=TRANG), _tin("m_1", 5, "chào")]
    gia.quet({})
    assert [m.meta.get("standby") for m in gia.nhan] == [True]


def test_tin_trang_vua_gui_chua_ro_cua_ai_thi_cho_luot_sau(gia):
    gia.tin = [_tin("m_r", 0.5, "dạ", nguoi=TRANG), _tin("m_1", 5, "chào")]
    moc: dict = {}
    assert gia.quet(moc) == [] and moc == {}


def test_trang_hong_khong_chan_trang_khac_va_chi_ghi_mot_dong(monkeypatch):
    class Acc:
        def __init__(self, n):
            self.id, self.display_name = UUID(int=n), f"trang {n}"
    su_kien: list = []

    async def ds(self, kenh):
        return [Acc(1), Acc(2)]

    async def quet(acc_id, moc, **k):
        if acc_id.int == 1:
            raise doc_lai.LoiDocLai(190, "chết")
        return []

    async def ghi(kind, **k):
        su_kien.append(kind)
    monkeypatch.setattr(vong.PostgresAccountRepository, "list_active_by_channel", ds)
    monkeypatch.setattr(vong, "quet_tai_khoan", quet)
    monkeypatch.setattr(vong.db, "log_event", ghi)
    v = vong.VongLayBu(0.0001)

    async def chay():
        for _ in range(3):
            d = await v.mot_luot()
            await asyncio.sleep(0.01)
        return d
    assert asyncio.run(chay()) == {"so_trang": 2, "tin_moi": 0, "trang_hong": 1}
    assert su_kien == ["facebook.lay_tin_loi"]


def test_vong_duoc_bat_va_tat_duoc():
    import agent.main as m
    assert "lay_bu_facebook_loop(" in inspect.getsource(m.lifespan)
    asyncio.run(vong.lay_bu_facebook_loop(worker_id="x", moi_giay=0))     # trả về ngay


def test_doi_khoa_thi_adapter_dang_giu_bi_bo(monkeypatch):
    """Nối lại Trang mà hàng gửi còn cầm token chết thì khách không nhận được trả lời."""
    from agent.omnichannel.accounts.account_service import ChannelAccountService
    assert registry.quen_tai_khoan in __import__("agent.omnichannel.accounts.account_service", fromlist=["x"])._SAU_DOI_KHOA
    monkeypatch.setitem(registry._ACCOUNT_ADAPTERS, str(TK), object())

    class Kho:
        async def get(self, _):
            return object()

        async def store_credentials(self, *a, **k):
            pass

    class Ket:
        def encrypt(self, *a, **k):
            return "x"

    class Nguoi:
        user_id = UUID(int=1)
        is_admin = True
    sv = ChannelAccountService.__new__(ChannelAccountService)
    sv._repository, sv._vault = Kho(), Ket()
    monkeypatch.setattr(sv, "_require_admin", lambda a: None)
    asyncio.run(sv.rotate_credentials(TK, {"a": 1}, actor=Nguoi()))
    assert str(TK) not in registry._ACCOUNT_ADAPTERS
