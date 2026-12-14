"""API quản trị team, rule và SLA cho auto-routing account-aware."""
from __future__ import annotations

from typing import Any, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, status
from pydantic import BaseModel, Field, field_validator


from agent.api.phu_thuoc import can_quyen
from agent.omnichannel.routing.cau_hinh_dieu_phoi import (  # noqa: F401 -- tên cũ, nơi gọi và test vẫn dùng
    PostgresRoutingAdminRepository,
    canh_bao_thanh_vien,
)


router = APIRouter(prefix="/api/routing", tags=["routing-admin"])


class TeamIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    description: str = Field(default="", max_length=500)


class TeamMemberIn(BaseModel):
    role: Literal["manager", "agent"] = "agent"
    skills: list[str] = Field(default_factory=list, max_length=50)
    max_active: int = Field(default=20, ge=1, le=500)
    is_available: bool = True


class RoutingRuleIn(BaseModel):
    account_id: UUID | None = None
    team_id: UUID
    priority: Literal["low", "normal", "high", "urgent"] | None = None
    required_skills: list[str] = Field(default_factory=list, max_length=50)
    weight: int = Field(default=100, ge=1, le=10000)
    active: bool = True


class SlaPolicyIn(BaseModel):
    account_id: UUID | None = None
    priority: Literal["low", "normal", "high", "urgent"] = "normal"
    first_response_minutes: int = Field(ge=1, le=43200)
    resolution_minutes: int = Field(ge=1, le=525600)
    # Hạn phản hồi sau chuyển giao (migration 0062). None = chính sách không
    # đặt mục tiêu này: lượt chuyển giao vẫn được ghi và đo, chỉ không có hạn.
    handover_response_minutes: int | None = Field(default=None, ge=1, le=43200)
    business_hours: dict[str, Any] = Field(default_factory=dict)
    active: bool = True

    @field_validator("business_hours")
    @classmethod
    def _gio_hop_le(cls, v: dict[str, Any]) -> dict[str, Any]:
        """
        Giờ riêng của chính sách: `{}` (dùng giờ chung) hoặc đủ hai khoá
        `bat_dau` < `ket_thuc`, số giờ 0–24.

        CSDL đọc ô này bằng `sla_gio()`, hàm nuốt mọi giá trị hỏng và lui về
        giờ chung (0039) — đúng, vì một ô gõ sai không được làm hỏng việc tạo
        hội thoại. Nhưng nuốt im là người quản trị tin rằng giờ 9–18 đã có
        hiệu lực trong khi hạn vẫn chạy theo giờ chung. Chặn ngay lúc lưu.
        """
        if not v:
            return {}
        if set(v) != {"bat_dau", "ket_thuc"}:
            raise ValueError("Giờ làm việc riêng cần đúng hai ô: bat_dau và ket_thuc.")
        try:
            mo, dong = int(v["bat_dau"]), int(v["ket_thuc"])
        except (TypeError, ValueError) as exc:
            raise ValueError("Giờ mở/đóng phải là số giờ nguyên.") from exc
        if not (0 <= mo < dong <= 24):
            raise ValueError("Giờ mở phải trước giờ đóng, trong khoảng 0–24.")
        return {"bat_dau": mo, "ket_thuc": dong}


def get_routing_admin_repository() -> PostgresRoutingAdminRepository:
    return PostgresRoutingAdminRepository()


def _actor(user: dict) -> UUID:
    return UUID(str(user["id"]))


def _ten_nguoi(user: dict) -> str:
    return str(user.get("ten_dang_nhap") or user.get("id") or "")


@router.get("")
async def routing_config(
    _: dict = Depends(can_quyen("dinh_tuyen.doc")),
    repository: PostgresRoutingAdminRepository = Depends(get_routing_admin_repository),
):
    return await repository.list_config()


@router.post("/teams", status_code=status.HTTP_201_CREATED)
async def create_team(
    body: TeamIn,
    user: dict = Depends(can_quyen("dinh_tuyen.sua")),
    repository: PostgresRoutingAdminRepository = Depends(get_routing_admin_repository),
):
    return await repository.create_team(
        name=body.name.strip(), description=body.description.strip(),
        actor_id=_actor(user), actor_ten=_ten_nguoi(user),
    )


@router.put("/teams/{team_id}/members/{user_id}")
async def upsert_team_member(
    team_id: UUID,
    user_id: UUID,
    body: TeamMemberIn,
    user: dict = Depends(can_quyen("dinh_tuyen.sua")),
    repository: PostgresRoutingAdminRepository = Depends(get_routing_admin_repository),
):
    return await repository.upsert_member(
        team_id=team_id, user_id=user_id, actor_id=_actor(user),
        actor_ten=_ten_nguoi(user), **body.model_dump()
    )


@router.post("/rules", status_code=status.HTTP_201_CREATED)
async def create_routing_rule(
    body: RoutingRuleIn,
    user: dict = Depends(can_quyen("dinh_tuyen.sua")),
    repository: PostgresRoutingAdminRepository = Depends(get_routing_admin_repository),
):
    return await repository.create_rule(
        actor_id=_actor(user), actor_ten=_ten_nguoi(user), **body.model_dump()
    )


@router.put("/sla-policies")
async def upsert_sla_policy(
    body: SlaPolicyIn,
    user: dict = Depends(can_quyen("dinh_tuyen.sua")),
    repository: PostgresRoutingAdminRepository = Depends(get_routing_admin_repository),
):
    return await repository.upsert_sla(actor_id=_actor(user),
                                       actor_ten=_ten_nguoi(user),
                                       da_gui=frozenset(body.model_fields_set),
                                       **body.model_dump())
