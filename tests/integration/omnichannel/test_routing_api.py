"""API takeover/release chuyển actor, version và không tin assignee từ client."""
from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient

from agent.api.omnichannel.inbox import get_buoc_gianh_quyen_meta, get_routing_service, router
from agent.api.routes import nguoi_da_dang_nhap
from tests.conftest import nguoi_thu
from agent.omnichannel.routing.routing import ConversationRoutingState


class _Service:
    def __init__(self):
        self.takeovers = []
        self.releases = []

    async def takeover(self, **kwargs):
        self.takeovers.append(kwargs)
        return ConversationRoutingState(
            kwargs["conversation_id"], "human", "escalated",
            kwargs["assignee_id"], kwargs["team_id"], kwargs["expected_version"] + 1,
        )

    async def release(self, **kwargs):
        self.releases.append(kwargs)
        return ConversationRoutingState(
            kwargs["conversation_id"], "assist", "assist", None, None,
            kwargs["expected_version"] + 1,
        )


def _client():
    app = FastAPI()
    app.include_router(router)
    service = _Service()
    user = nguoi_thu("hoi_thoai.doc", "hoi_thoai.nhan", id=uuid4())
    app.dependency_overrides[nguoi_da_dang_nhap] = lambda: user
    app.dependency_overrides[get_routing_service] = lambda: service
    # Router trần, không CSDL: bước giành quyền Meta có test riêng ở
    # test_ban_giao_messenger.py.
    async def _khong_gianh(_cid):
        return ""
    app.dependency_overrides[get_buoc_gianh_quyen_meta] = lambda: _khong_gianh
    return TestClient(app), service, user


def test_self_takeover_mac_dinh_assignee_la_actor_va_co_expected_version():
    client, service, user = _client()
    conversation_id = uuid4()

    response = client.post(
        f"/api/inbox/conversations/{conversation_id}/takeover",
        json={"expected_version": 4, "reason": "Tôi nhận xử lý"},
    )

    assert response.status_code == 200
    assert service.takeovers[0]["actor_id"] == user["id"]
    assert service.takeovers[0]["assignee_id"] == user["id"]
    assert service.takeovers[0]["expected_version"] == 4
    assert response.json()["mode"] == "human"


def test_release_khong_tu_chuyen_ve_auto():
    client, service, _user = _client()
    conversation_id = uuid4()

    response = client.post(
        f"/api/inbox/conversations/{conversation_id}/release",
        json={"expected_version": 5, "reason": "Kết thúc xử lý"},
    )

    assert response.status_code == 200
    assert service.releases[0]["expected_version"] == 5
    assert response.json()["mode"] == "assist"
