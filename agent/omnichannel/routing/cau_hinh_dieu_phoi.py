"""
Kho cấu hình điều phối: đội, thành viên, quy tắc và chính sách SLA.
"""
from __future__ import annotations

from typing import Any
from uuid import UUID

from agent import db


def canh_bao_thanh_vien(
    rules: list[dict[str, Any]],
    members: list[dict[str, Any]],
    thanh_vien_kenh: set[tuple[Any, Any]],
    ten_kenh: dict[Any, str],
) -> list[dict[str, Any]]:
    """
    Thành viên đội nào KHÔNG BAO GIỜ được giao việc, và vì sao.

    `AutoRoutingTransaction.candidates()` chỉ chọn người vừa ở trong đội vừa
    là thành viên của tài khoản kênh có hội thoại (`account_memberships`).
    Thêm người vào đội mà quên bước kia thì luật vẫn "đang chạy", đội vẫn
    "có người", và hội thoại vẫn nằm chờ mãi — không lỗi nào để mà đi tìm.
    Đo được trên hệ thống thật: một đội, một thành viên, 0 kênh.

    Hàm thuần để test không cần CSDL. Trả về từng cặp (người, đội) một dòng,
    kèm câu người vận hành đọc được.
    """
    ra: list[dict[str, Any]] = []
    luat_theo_doi: dict[Any, list[dict[str, Any]]] = {}
    for r in rules:
        if r.get("active"):
            luat_theo_doi.setdefault(r["team_id"], []).append(r)

    for m in members:
        if m.get("khoa") or not m.get("is_available", True):
            continue
        kenh_cua_nguoi = {tk for (nd, tk) in thanh_vien_kenh if nd == m["user_id"]}
        ten = m.get("ho_ten") or m.get("ten_dang_nhap") or str(m["user_id"])
        if not kenh_cua_nguoi:
            ra.append({
                "user_id": str(m["user_id"]), "team_id": str(m["team_id"]),
                "ho_ten": ten,
                "ly_do": f"{ten} chưa là thành viên kênh nào — bộ định tuyến "
                         "sẽ không bao giờ giao hội thoại cho người này. "
                         "Vào Nhân sự & Phân quyền → nút Kênh.",
            })
            continue
        # Luật trỏ tới một kênh cụ thể mà người này không ở trong kênh ấy.
        thieu = sorted({
            ten_kenh.get(r["account_id"], "kênh đã xoá")
            for r in luat_theo_doi.get(m["team_id"], [])
            if r.get("account_id") is not None
            and r["account_id"] not in kenh_cua_nguoi
        })
        if thieu:
            ra.append({
                "user_id": str(m["user_id"]), "team_id": str(m["team_id"]),
                "ho_ten": ten,
                "ly_do": f"{ten} không ở trong kênh {', '.join(thieu)} — luật "
                         "chia hội thoại của kênh ấy cho đội này sẽ bỏ qua "
                         "người này.",
            })
    return ra


class PostgresRoutingAdminRepository:
    def __init__(self, pool_provider=db.pool) -> None:
        self._pool_provider = pool_provider

    async def list_config(self) -> dict[str, list[dict[str, Any]]]:
        async with self._pool_provider().acquire() as connection:
            teams = await connection.fetch(
                "SELECT * FROM teams ORDER BY status, name"
            )
            rules = await connection.fetch(
                "SELECT * FROM routing_rules ORDER BY active DESC, weight DESC, created_at"
            )
            sla = await connection.fetch(
                "SELECT * FROM sla_policies ORDER BY active DESC, account_id, priority"
            )
            members = await connection.fetch(
                """
                SELECT tm.team_id, tm.user_id, tm.role, tm.max_active,
                       tm.is_available, nd.ho_ten, nd.ten_dang_nhap, nd.khoa
                FROM team_members tm
                JOIN nguoi_dung nd ON nd.id = tm.user_id
                ORDER BY nd.ho_ten, nd.ten_dang_nhap
                """
            )
            thanh_vien_kenh = await connection.fetch(
                "SELECT user_id, account_id FROM account_memberships "
                "WHERE user_id = ANY($1::uuid[])",
                [m["user_id"] for m in members],
            )
            ten_kenh = {
                r["id"]: r["display_name"]
                for r in await connection.fetch(
                    "SELECT id, display_name FROM channel_accounts")
            }
        return {
            "teams": [dict(row) for row in teams],
            "rules": [dict(row) for row in rules],
            "sla_policies": [dict(row) for row in sla],
            "members": [dict(row) for row in members],
            "canh_bao": canh_bao_thanh_vien(
                [dict(r) for r in rules], [dict(m) for m in members],
                {(r["user_id"], r["account_id"]) for r in thanh_vien_kenh},
                ten_kenh,
            ),
        }

    async def _ten_actor(self, connection, actor_id: UUID, actor_ten: str | None) -> str:
        ten = (actor_ten or "").strip()
        if ten:
            return ten
        row = await connection.fetchval(
            "SELECT ten_dang_nhap FROM nguoi_dung WHERE id = $1", actor_id,
        )
        return str(row or actor_id)

    async def create_team(self, *, name: str, description: str, actor_id: UUID,
                          actor_ten: str | None = None):
        async with self._pool_provider().acquire() as connection:
            async with connection.transaction():
                row = await connection.fetchrow(
                    "INSERT INTO teams (name, description) VALUES ($1,$2) RETURNING *",
                    name,
                    description,
                )
                ten = await self._ten_actor(connection, actor_id, actor_ten)
                await connection.execute(
                    "INSERT INTO events (kind, actor, ref_id, detail) "
                    "VALUES ('routing.team_created',$1,$2,$3)",
                    ten,
                    row["id"],
                    {"name": name, "nguoi_id": str(actor_id)},
                )
        return dict(row)

    async def upsert_member(
        self,
        *,
        team_id: UUID,
        user_id: UUID,
        role: str,
        skills: list[str],
        max_active: int,
        is_available: bool,
        actor_id: UUID,
        actor_ten: str | None = None,
    ):
        async with self._pool_provider().acquire() as connection:
            async with connection.transaction():
                row = await connection.fetchrow(
                    """
                    INSERT INTO team_members (
                        team_id,user_id,role,skills,max_active,is_available
                    ) VALUES ($1,$2,$3,$4,$5,$6)
                    ON CONFLICT (team_id,user_id) DO UPDATE SET
                        role=excluded.role, skills=excluded.skills,
                        max_active=excluded.max_active,
                        is_available=excluded.is_available
                    RETURNING *
                    """,
                    team_id, user_id, role, skills, max_active, is_available,
                )
                ten = await self._ten_actor(connection, actor_id, actor_ten)
                await connection.execute(
                    "INSERT INTO events (kind, actor, ref_id, detail) "
                    "VALUES ('routing.member_upserted',$1,$2,$3)",
                    ten, team_id, {"user_id": str(user_id), "nguoi_id": str(actor_id)},
                )
        return dict(row)

    async def create_rule(self, *, actor_id: UUID, actor_ten: str | None = None, **values):
        async with self._pool_provider().acquire() as connection:
            async with connection.transaction():
                row = await connection.fetchrow(
                    """
                    INSERT INTO routing_rules (
                        account_id,team_id,priority,required_skills,weight,active
                    ) VALUES ($1,$2,$3,$4,$5,$6) RETURNING *
                    """,
                    values["account_id"], values["team_id"], values["priority"],
                    values["required_skills"], values["weight"], values["active"],
                )
                ten = await self._ten_actor(connection, actor_id, actor_ten)
                await connection.execute(
                    "INSERT INTO events (kind, actor, ref_id, detail) "
                    "VALUES ('routing.rule_created',$1,$2,$3)",
                    ten, row["id"],
                    {"team_id": str(values["team_id"]), "nguoi_id": str(actor_id)},
                )
        return dict(row)

    async def upsert_sla(self, *, actor_id: UUID, actor_ten: str | None = None,
                         da_gui: frozenset[str] | None = None, **values):
        """
        `da_gui`: các ô người gọi THẬT SỰ gửi. Ô không gửi thì GIỮ giá trị
        đang lưu — form cũ không có ô phút chuyển giao, form mới không có ô
        giờ riêng; ghi đè bằng mặc định là một lần Lưu lặng lẽ xoá mục tiêu
        chuyển giao hay giờ riêng người khác đã đặt. None = gửi đủ mọi ô.
        """
        giu_cg = da_gui is not None and "handover_response_minutes" not in da_gui
        giu_gio = da_gui is not None and "business_hours" not in da_gui
        async with self._pool_provider().acquire() as connection:
            async with connection.transaction():
                row = await connection.fetchrow(
                    """
                    INSERT INTO sla_policies (
                        account_id,priority,first_response_minutes,
                        resolution_minutes,business_hours,active,
                        handover_response_minutes
                    ) VALUES ($1,$2,$3,$4,$5,$6,$7)
                    ON CONFLICT (account_id,priority) DO UPDATE SET
                        first_response_minutes=excluded.first_response_minutes,
                        resolution_minutes=excluded.resolution_minutes,
                        business_hours=CASE WHEN $9 THEN sla_policies.business_hours
                                            ELSE excluded.business_hours END,
                        handover_response_minutes=CASE WHEN $8
                            THEN sla_policies.handover_response_minutes
                            ELSE excluded.handover_response_minutes END,
                        active=excluded.active, updated_at=now()
                    RETURNING *
                    """,
                    values["account_id"], values["priority"],
                    values["first_response_minutes"], values["resolution_minutes"],
                    values["business_hours"], values["active"],
                    values.get("handover_response_minutes"), giu_cg, giu_gio,
                )
                ten = await self._ten_actor(connection, actor_id, actor_ten)
                await connection.execute(
                    "INSERT INTO events (kind, actor, ref_id, detail) "
                    "VALUES ('routing.sla_upserted',$1,$2,$3)",
                    ten, row["id"],
                    {"priority": values["priority"], "nguoi_id": str(actor_id)},
                )
        return dict(row)
