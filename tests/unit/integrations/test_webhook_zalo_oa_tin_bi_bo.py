"""
Webhook Zalo OA: tin của KHÁCH không được biến mất mà không ai biết.

Nhánh `skipped` của webhook trả 200 và không ghi gì. Đúng với sự kiện không
phải tin (đã xem, theo dõi, tin do chính OA gửi) — nhưng cũng chính nhánh ấy
nuốt luôn tin khách mà bộ đọc không đọc ra: khách bấm "Gửi vị trí", webhook
trả `{"ok": true, "skipped": ...}`, hộp thư trống, nhật ký trống.

Ba điều canh ở đây, đi qua ROUTE THẬT và ADAPTER THẬT (chỉ giả kho, chữ ký
vẫn được kiểm):

  * tin vị trí đi hết đường webhook -> hộp thư, có dòng chữ thay thế
  * sự kiện tin khách mà vẫn không ra tin thì có một dòng WARNING — không
    kèm nội dung tin hay bí mật
  * sự kiện không phải tin khách thì KHÔNG kêu: cảnh báo kêu ở mỗi lượt
    "đã xem" là cảnh báo người ta học cách bỏ qua

Không cần CSDL.
"""
from __future__ import annotations

import hashlib
import json
import logging
import pathlib
import sys
from uuid import uuid4

ROOT = pathlib.Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))

import pytest  # noqa: E402
from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from agent.api.integrations import zalo_oa_webhook as mod  # noqa: E402
from agent.channels.zalo_oa import ZaloOAAdapter  # noqa: E402

APP_ID = "2109757420003470723"
SECRET = "bi-mat-oa-" + "s" * 22
TS = "1725350400000"
AID = uuid4()
TEN_LOGGER = "agent.api.integrations.zalo_oa_webhook"


def _dung_moi_truong(monkeypatch):
    from agent.omnichannel.accounts.accounts import AccountStatus, Channel, ChannelAccount

    account = ChannelAccount(
        id=AID, channel=Channel.ZALO_OA, display_name="OA thử",
        external_account_id="oa-1", status=AccountStatus.ACTIVE,
        capabilities={}, metadata={}, is_legacy=False,
    )
    khoa = {"app_id": APP_ID, "secret_key": SECRET, "refresh_token": "r"}

    class _Repo:
        async def get(self, account_id):
            return account if account_id == AID else None

    class _Loader:
        async def load(self, account_id):
            return dict(khoa)

    class _Factory:
        def __init__(self, *a, **k):
            pass

        async def create(self, account_id):
            # Adapter THẬT: điều cần canh là bộ đọc thật và route thật ghép
            # với nhau có đánh rơi tin không, không phải một bản giả của nó.
            return ZaloOAAdapter(account_id=AID, credentials=khoa)

    da_vao: list = []

    async def _nhan(m, _tasks=None):
        da_vao.append(m)
        return uuid4()

    async def _khong_lam_gi(*_a, **_k):
        return None

    monkeypatch.setattr(mod, "_kho", lambda: (_Repo(), _Loader()))
    monkeypatch.setattr(mod, "AccountAdapterFactory", _Factory)
    # Hai bước dưới ra mạng / ghi CSDL và có test riêng; ở đây chỉ canh
    # đường đọc tin.
    monkeypatch.setattr(mod, "lam_giau_ten", _khong_lam_gi)
    monkeypatch.setattr(mod, "ghi_nhan_webhook_da_toi", _khong_lam_gi)
    monkeypatch.setattr(mod.hop_thu_ben, "nhan", _nhan)

    app = FastAPI()
    app.include_router(mod.router)
    return TestClient(app), da_vao


def _goi(client, payload: dict):
    than = json.dumps(payload, ensure_ascii=False).encode()
    mac = hashlib.sha256(
        (APP_ID + than.decode() + TS + SECRET).encode()).hexdigest()
    return client.post(
        f"/webhook/native/zalo-oa/{AID}", content=than,
        headers={"Content-Type": "application/json",
                 "X-ZEvent-Signature": f"mac={mac}"})


def _canh_bao(caplog) -> list[logging.LogRecord]:
    return [r for r in caplog.records
            if r.name == TEN_LOGGER and r.levelno >= logging.WARNING]


def test_tin_gui_vi_tri_di_het_duong_webhook_vao_hop_thu(monkeypatch, caplog):
    client, da_vao = _dung_moi_truong(monkeypatch)
    caplog.set_level(logging.WARNING, logger=TEN_LOGGER)

    r = _goi(client, {
        "app_id": APP_ID, "event_name": "user_send_location", "timestamp": TS,
        "sender": {"id": "u-vi-tri"}, "recipient": {"id": "oa-1"},
        "message": {"msg_id": "m-vt", "attachments": [{
            "type": "location",
            "payload": {"coordinates": {"latitude": "10.7769",
                                        "longitude": "106.7009"}}}]},
    })

    assert r.status_code == 200, r.text
    assert r.json() == {"ok": True, "queued": 1}, "tin vị trí không vào hộp thư"
    assert [m.text for m in da_vao] == ["[Khách gửi vị trí: 10.7769, 106.7009]"]
    assert da_vao[0].conversation_ref == "u-vi-tri"
    assert _canh_bao(caplog) == [], "tin đã vào hộp thư thì không có gì để kêu"


def test_su_kien_tin_khach_ma_khong_ra_tin_thi_phai_keu(monkeypatch, caplog):
    """
    Thiếu `sender.id` là đường duy nhất còn lại để một sự kiện tin khách
    không thành tin. Trả 200 thì đúng (trả lỗi là Zalo gửi lại mãi), nhưng
    im lặng thì không: phải có dấu vết để người vận hành biết có tin mất.
    """
    client, da_vao = _dung_moi_truong(monkeypatch)
    caplog.set_level(logging.WARNING, logger=TEN_LOGGER)

    r = _goi(client, {
        "app_id": APP_ID, "event_name": "user_send_text", "timestamp": TS,
        "message": {"msg_id": "m-x", "text": "số thẻ của em là NOI-DUNG-RIENG-TU"},
    })

    assert r.status_code == 200, r.text
    assert "skipped" in r.json() and da_vao == []
    canh_bao = _canh_bao(caplog)
    assert len(canh_bao) == 1, "tin khách bị bỏ mà không có dòng WARNING nào"
    dong = canh_bao[0].getMessage()
    assert canh_bao[0].levelno == logging.WARNING
    assert str(AID) in dong, "không biết tin mất ở tài khoản nào"
    assert "user_send_text" in dong, "không biết loại sự kiện nào bị bỏ"
    # Nhật ký là thứ nhiều người đọc được hơn hộp thư.
    assert "NOI-DUNG-RIENG-TU" not in caplog.text, "nội dung tin lọt vào nhật ký"
    assert SECRET not in caplog.text, "secret key của OA lọt vào nhật ký"


@pytest.mark.parametrize("su_kien", [
    "follow", "unfollow", "user_seen_message", "user_received_message",
    "oa_send_text", "",
])
def test_su_kien_khong_phai_tin_khach_thi_bo_qua_va_KHONG_keu(
        monkeypatch, caplog, su_kien):
    client, da_vao = _dung_moi_truong(monkeypatch)
    caplog.set_level(logging.WARNING, logger=TEN_LOGGER)

    r = _goi(client, {
        "app_id": APP_ID, "event_name": su_kien, "timestamp": TS,
        "sender": {"id": "oa-1"}, "recipient": {"id": "u1"},
        "message": {"msg_id": "m1", "text": "shop gửi"},
    })

    assert r.status_code == 200, r.text
    assert "skipped" in r.json() and da_vao == []
    assert _canh_bao(caplog) == [], f"{su_kien!r} không phải tin khách mà vẫn kêu"


def test_ten_su_kien_di_dang_khong_lam_webhook_no(monkeypatch, caplog):
    """`event_name` không phải chuỗi: phép `in` trên tập ném TypeError với list."""
    client, da_vao = _dung_moi_truong(monkeypatch)
    r = _goi(client, {"app_id": APP_ID, "event_name": ["user_send_text"],
                      "timestamp": TS, "sender": {"id": "u1"}})
    assert r.status_code == 200, r.text
    assert da_vao == []
