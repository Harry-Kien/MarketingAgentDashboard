"""
Tin Messenger về qua `standby[]`: không được nằm im trong một hội thoại đã đóng.

`standby` nghĩa là người thật đang phụ trách khách ở Page Inbox, nên agent
đứng ngoài. Nhưng "agent đứng ngoài" từng bị viết thành "không làm gì cả":

  * hội thoại ĐÃ GIẢI QUYẾT nhận tin standby -> tin được lưu, câu UPDATE
    không khớp dòng nào (`state NOT IN ('resolved','closed')`), rồi `return`
    TRƯỚC nhánh mở lại. Khách nhắn lại mà hội thoại vẫn "đã xong": không
    mở lại, không vào hàng chờ, không báo ai.
  * hội thoại đang `auto`/`assist` bị standby đẩy sang chờ người -> đổi cờ
    mà không ghi sự kiện, không báo ai; SLA chuyển giao không mở lượt đo.

File này chạy `handle_inbound` THẬT với CSDL giả mô phỏng đúng hai chốt
trong câu UPDATE (`mode <> 'human'`, `state NOT IN (...)`) — chốt nào không
có trong câu SQL thì bản giả cũng không áp, nên gỡ chốt là test đỏ.

Không cần Postgres. Bản chạy trên Postgres thật nằm ở
tests/integration/omnichannel/test_gui_tin_va_dieu_phoi.py.
"""
from __future__ import annotations

import asyncio
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))

import pytest  # noqa: E402

from agent.channels.base import InboundMessage  # noqa: E402
from agent.omnichannel.inbox import xu_ly_tin_vao  # noqa: E402
from agent.omnichannel.inbox.inbox_service import InboxIngestResult  # noqa: E402

CID = uuid.uuid4()
ACC = uuid.uuid4()


def _tin_standby() -> InboundMessage:
    return InboundMessage(
        account_id=ACC, channel="messenger", conversation_ref="psid-1",
        customer_ref="psid-1", customer_name="Chị Hoa", text="shop ơi cho em hỏi thêm",
        dedupe_key=f"messenger:{uuid.uuid4()}",
        received_at=datetime.now(timezone.utc), meta={"standby": True},
    )


@pytest.fixture
def hop(monkeypatch):
    """Một hội thoại giả trong bộ nhớ + sổ ghi mọi việc `handle_inbound` làm."""
    h: dict = {
        "hk": {"state": "open", "status": "auto", "mode": "auto"},
        "su_kien": [], "bao": [], "mo_lai": 0, "luu": 0,
    }

    def _khop(sql: str) -> bool:
        hk = h["hk"]
        if "mode <> 'human'" in sql and hk["mode"] == "human":
            return False
        if ("state NOT IN ('resolved', 'closed')" in sql
                and hk["state"] in ("resolved", "closed")):
            return False
        return True

    def _chuyen_nguoi(sql: str) -> bool:
        if "UPDATE conversations" not in sql or "status = 'escalated'" not in sql:
            raise AssertionError(f"câu SQL ngoài dự kiến của nhánh standby: {sql[:80]}")
        if not _khop(sql):
            return False
        h["hk"].update(status="escalated", mode="human")
        return True

    async def execute(sql, *a):
        _chuyen_nguoi(sql)

    async def fetchrow(sql, *a):
        return {"id": a[0]} if _chuyen_nguoi(sql) else None

    async def log_event(kind, **kw):
        h["su_kien"].append((kind, kw.get("ref_id")))

    async def bao_ai_chuyen_giao(cid, *, ly_do, conn=None):
        h["bao"].append((cid, ly_do))
        return 1

    async def mo_lai(cid):
        # Đúng hợp đồng của `giai_quyet.mo_lai_neu_da_giai_quyet`: chỉ mở
        # hội thoại `state='resolved'`, trả cho agent.
        if h["hk"]["state"] != "resolved":
            return False
        h["hk"].update(state="open", status="auto", mode="auto")
        h["mo_lai"] += 1
        return True

    async def ingest(msg):
        # Tin ĐÃ LƯU trước mọi quyết định — đúng thứ tự của luồng thật.
        h["luu"] += 1
        hk = h["hk"]
        return InboxIngestResult(
            conversation_id=CID, conversation_status=hk["status"],
            message_id=uuid.uuid4(), duplicate=False, should_reply=False,
            conversation_mode=hk["mode"], conversation_state=hk["state"])

    async def cam(*_a, **_k):
        raise AssertionError("tin standby mà luồng vẫn đi tiếp tới quy tắc / AI")

    mod = xu_ly_tin_vao
    monkeypatch.setattr(mod, "_ingest_inbound", ingest)
    monkeypatch.setattr(mod.db, "execute", execute)
    monkeypatch.setattr(mod.db, "fetchrow", fetchrow)
    monkeypatch.setattr(mod.db, "log_event", log_event)
    monkeypatch.setattr(mod.giai_quyet, "mo_lai_neu_da_giai_quyet", mo_lai)
    monkeypatch.setattr(mod.giai_quyet, "ghi_diem_neu_la_csat", cam)
    monkeypatch.setattr(mod.thong_bao_noi_bo, "bao_ai_chuyen_giao", bao_ai_chuyen_giao)
    # Người thật đang phụ trách: quy tắc tự động, tin tự động và AI đều
    # không được chạy cho tin này.
    monkeypatch.setattr(mod.tu_dong, "chay_tin_khach", cam)
    monkeypatch.setattr(mod.tin_tu_dong, "chay_tin_khach", cam)
    monkeypatch.setattr(mod.brain, "respond", cam)
    return h


def _chay() -> None:
    asyncio.run(xu_ly_tin_vao.handle_inbound(_tin_standby()))


@pytest.mark.parametrize("truoc", [
    {"state": "resolved", "status": "closed", "mode": "auto"},
    # Dữ liệu kẹt từ trước 16.11.2026: đã giải quyết mà cờ vẫn `escalated`.
    {"state": "resolved", "status": "escalated", "mode": "human"},
])
def test_standby_vao_hoi_thoai_DA_GIAI_QUYET_thi_mo_lai_va_bao_nguoi(hop, truoc):
    hop["hk"].update(truoc)

    _chay()

    assert hop["luu"] == 1
    assert hop["mo_lai"] == 1, "khách nhắn lại mà hội thoại vẫn nằm 'đã giải quyết'"
    assert hop["hk"] == {"state": "open", "status": "escalated", "mode": "human"}, (
        "mở lại rồi phải giao NGƯỜI — standby nghĩa là agent không được nói")
    assert hop["su_kien"] == [("conversation.escalated", CID)], (
        "thiếu sự kiện chuyển người — SLA chuyển giao không mở lượt đo")
    assert [c for c, _ in hop["bao"]] == [CID], "mở lại mà không báo ai"
    assert hop["bao"][0][1].strip()


@pytest.mark.parametrize("che_do", ["auto", "assist"])
def test_standby_day_hoi_thoai_dang_o_tay_AI_sang_cho_nguoi_thi_bao(hop, che_do):
    """
    Quyền bị giành không qua đường chuyển người của ta (nhân viên mở Page
    Inbox trả lời thẳng): tin standby là lần DUY NHẤT hệ thống biết điều đó.
    Biết mà chỉ đổi cờ thì cũng như không biết.
    """
    hop["hk"].update(state="open", status=che_do, mode=che_do)

    _chay()

    assert hop["mo_lai"] == 0
    assert hop["hk"] == {"state": "open", "status": "escalated", "mode": "human"}
    assert hop["su_kien"] == [("conversation.escalated", CID)]
    assert [c for c, _ in hop["bao"]] == [CID]


def test_standby_vao_hoi_thoai_NGUOI_DANG_CAM_thi_khong_bao_lai(hop):
    """
    Ca thường gặp nhất: ta đã chuyển người, khách nhắn tiếp cho nhân viên.
    Mỗi tin một tiếng chuông là người trực tắt chuông; mỗi tin một sự kiện
    `escalated` là mở lại lượt SLA chuyển giao cho việc đang có người làm.
    """
    hop["hk"].update(state="open", status="escalated", mode="human")

    _chay()
    _chay()

    assert hop["luu"] == 2, "tin standby vẫn phải được LƯU"
    assert hop["mo_lai"] == 0
    assert hop["su_kien"] == [] and hop["bao"] == []
    assert hop["hk"] == {"state": "open", "status": "escalated", "mode": "human"}


def test_standby_bao_dung_MOT_lan_cho_nhieu_tin_lien_tiep(hop):
    hop["hk"].update(state="resolved", status="closed", mode="auto")

    _chay()
    _chay()
    _chay()

    assert hop["luu"] == 3
    assert hop["mo_lai"] == 1
    assert len(hop["bao"]) == 1 and len(hop["su_kien"]) == 1


def test_standby_khong_de_lai_trang_thai_lai_khi_khong_mo_lai_duoc(hop):
    """
    Chốt có chủ ý từ rà soát 16.11.2026 và VẪN PHẢI GIỮ: không ghi
    `status='escalated'` lên một hội thoại còn `resolved`/`closed`. Trạng
    thái lai ấy là thứ hộp thư coi là đã xong còn hàng chờ người coi là đang
    chờ, và không đường nào dọn nó. `closed` là trạng thái hàm mở lại hiện
    có không mở — nên ở đây KHÔNG được có cờ `escalated` nào được ghi.
    """
    hop["hk"].update(state="closed", status="closed", mode="auto")

    _chay()

    assert hop["hk"] == {"state": "closed", "status": "closed", "mode": "auto"}
    assert hop["su_kien"] == [] and hop["bao"] == []
