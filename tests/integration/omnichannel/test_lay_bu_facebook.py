"""Lấy bù tin Facebook trên Postgres thật: webhook tới sau không sinh tin thứ hai."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import httpx
import pytest

from agent.channels.messenger import FacebookAdapter
from agent.omnichannel.inbox import hop_thu_ben, lay_bu_facebook as vong
from tests.integration.omnichannel.test_hop_thu_ben_va_gioi_han import _chay, _sql

TRANG = "990011"


@pytest.fixture
def tk(csdl_kiem_thu):
    from fastapi.testclient import TestClient

    from tests.conftest import nguoi_thu
    from tests.integration.omnichannel.test_giai_quyet_csat import Q, _app
    with TestClient(_app(csdl_kiem_thu, nguoi_thu(*Q))):
        pass
    r = _sql(csdl_kiem_thu,
             "INSERT INTO channel_accounts (channel, display_name, external_account_id, status) "
             "VALUES ('facebook', 'Trang thử', $1, 'active') "
             "ON CONFLICT (channel, external_account_id) DO UPDATE SET status = 'active' "
             "RETURNING id", TRANG)
    yield csdl_kiem_thu, r["id"]
    _sql(csdl_kiem_thu, "UPDATE channel_accounts SET status = 'disabled' WHERE id = $1", r["id"])


def test_lay_bu_roi_webhook_toi_sau_chi_mot_tin(tk, monkeypatch):
    url, tk_id = tk
    luc = datetime.now(timezone.utc) - timedelta(minutes=3)
    chuoi = luc.strftime("%Y-%m-%dT%H:%M:%S+0000")
    ma = f"m_bu_{luc.timestamp()}"

    def tra(req):
        if req.url.path.endswith("/conversations"):
            return httpx.Response(200, json={"data": [{"id": "t_1", "updated_time": chuoi}]})
        return httpx.Response(200, json={"data": [
            {"id": ma, "created_time": chuoi, "message": "tôi muốn tư vấn",
             "from": {"id": "psid-bu", "name": "Lan"}}]})

    async def chay():
        ad = FacebookAdapter(
            account_id=tk_id,
            credentials={"access_token": "t", "app_secret": "s", "external_account_id": TRANG},
            client=httpx.AsyncClient(base_url="https://g", transport=httpx.MockTransport(tra)))

        async def lay(_id):
            return ad
        monkeypatch.setattr(vong.channels, "get_for_account", lay)
        lan_1 = await vong.quet_tai_khoan(tk_id, {})
        lan_2 = await vong.quet_tai_khoan(tk_id, {})        # khởi động lại: mất mốc
        qua_webhook = ad.parse_nhieu({"object": "page", "entry": [{"id": TRANG, "messaging": [
            {"sender": {"id": "psid-bu"}, "timestamp": int(luc.timestamp() * 1000),
             "message": {"mid": ma, "text": "tôi muốn tư vấn"}}]}]})[0]
        return lan_1, lan_2, await hop_thu_ben.nhan(qua_webhook)

    lan_1, lan_2, webhook = _chay(url, chay)
    assert len(lan_1) == 1 and lan_2 == [] and webhook is None
    dong = _sql(url, "SELECT count(*) AS n FROM tin_vao WHERE dedupe_key = $1", f"facebook:{ma}")
    assert dong["n"] == 1


def test_nhan_ra_tin_do_chinh_he_thong_gui(tk):
    url, _ = tk
    assert _chay(url, vong._ma_cua_ta, ["m_khong_co"]) == set()
    assert _chay(url, vong._ma_cua_ta, []) == set()
