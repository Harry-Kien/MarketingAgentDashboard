"""Định tuyến tự động theo account, skill, capacity và round-robin ổn định."""
from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable, Mapping
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any, Protocol
from uuid import UUID

from agent import db

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class AutoRoutingState:
    conversation_id: UUID
    assigned_to: UUID
    assigned_team_id: UUID
    version: int


class AutoRoutingTransaction(Protocol):
    async def lock_conversation(self, conversation_id: UUID): ...
    async def da_co_nguoi_vao(self, conversation_id: UUID) -> bool: ...
    async def matching_rule(self, **kwargs): ...
    async def candidates(self, **kwargs): ...
    async def routing_cursor(self, rule_id: UUID): ...
    async def apply_auto_assignment(self, **kwargs): ...


class AutoRoutingRepository(Protocol):
    def transaction(self): ...


def _choose_candidate(rows: list[Mapping[str, Any]], cursor: UUID | None):
    eligible = [row for row in rows if int(row["active_count"]) < int(row["max_active"])]
    if not eligible:
        return None
    minimum = min(
        eligible,
        key=lambda row: int(row["active_count"]) / int(row["max_active"]),
    )
    low = [
        row for row in eligible
        if int(row["active_count"]) * int(minimum["max_active"])
        == int(minimum["active_count"]) * int(row["max_active"])
    ]
    low.sort(key=lambda row: str(row["user_id"]))
    if cursor is None:
        return low[0]
    for row in low:
        if str(row["user_id"]) > str(cursor):
            return row
    return low[0]


# NGƯỜI ĐÃ VÀO hội thoại `human` chưa ai được giao: có tin nhân viên gõ (hoặc
# bản nháp AI nhân viên duyệt) SAU lần chuyển người gần nhất. Hội thoại như
# thế đã có người cầm trên thực tế — chỉ là họ trả lời mà không bấm "Tôi
# tiếp quản". Giao nó cho người khác là hai người cùng nói với một khách.
#
# Không có sự kiện chuyển người nào (dữ liệu cũ, đường `standby`) thì mốc
# là -infinity: MỌI tin nhân viên từng gõ đều tính — sai về phía không giao,
# đúng chiều an toàn. Dùng chỉ mục `idx_event_kind_ref` (0037).
_DA_CO_NGUOI_VAO_SQL = """
    EXISTS (
        SELECT 1 FROM messages tin_nv
        WHERE tin_nv.conversation_id = {c}.id
          AND (tin_nv.role = 'staff' OR tin_nv.duyet_boi IS NOT NULL)
          AND tin_nv.created_at > coalesce((
              SELECT max(su_kien.created_at) FROM events su_kien
              WHERE su_kien.kind = 'conversation.escalated'
                AND su_kien.ref_id = {c}.id
          ), '-infinity'::timestamptz)
    )
"""


class AutoRoutingService:
    def __init__(self, repository: AutoRoutingRepository) -> None:
        self._repository = repository

    async def route(self, conversation_id: UUID) -> AutoRoutingState | None:
        async with self._repository.transaction() as tx:
            conversation = await tx.lock_conversation(conversation_id)
            if (
                conversation is None
                or conversation.get("assigned_to") is not None
                or conversation.get("state") in {"resolved", "closed"}
            ):
                return None
            # HỘI THOẠI AI CHUYỂN NGƯỜI (mode human, chưa ai giữ) CŨNG ĐƯỢC
            # GIAO. Trước 20.11.2026 bộ định tuyến bỏ qua mọi `mode='human'`,
            # nên đúng những khách CẦN người nhất — AI đã tự nhận không đủ
            # thẩm quyền — chỉ sinh một công việc không ai nhận, nằm chờ ai
            # đó tình cờ mở. Người đã cầm (`assigned_to`, chặn ngay trên)
            # hoặc đã vào trả lời thì KHÔNG giao lại.
            if (conversation.get("mode") == "human"
                    and await tx.da_co_nguoi_vao(conversation_id)):
                return None
            rule = await tx.matching_rule(
                account_id=conversation["account_id"],
                priority=conversation["priority"],
            )
            if rule is None:
                return None
            candidates = await tx.candidates(
                account_id=conversation["account_id"],
                team_id=rule["team_id"],
                required_skills=rule.get("required_skills") or [],
            )
            cursor = await tx.routing_cursor(rule["id"])
            selected = _choose_candidate(list(candidates), cursor)
            if selected is None:
                return None
            updated = await tx.apply_auto_assignment(
                conversation_id=conversation_id,
                account_id=conversation["account_id"],
                rule_id=rule["id"],
                team_id=rule["team_id"],
                assignee_id=selected["user_id"],
                source="auto",
            )
        return AutoRoutingState(
            conversation_id=UUID(str(updated["id"])),
            assigned_to=UUID(str(updated["assigned_to"])),
            assigned_team_id=UUID(str(updated["assigned_team_id"])),
            version=int(updated["version"]),
        )


class PostgresAutoRoutingTransaction:
    def __init__(self, connection) -> None:
        self._connection = connection

    async def lock_conversation(self, conversation_id: UUID):
        await self._connection.execute(
            "SELECT pg_advisory_xact_lock(hashtextextended($1, 0))",
            f"conversation-send:{conversation_id}",
        )
        return await self._connection.fetchrow(
            "SELECT * FROM conversations WHERE id = $1 FOR UPDATE",
            conversation_id,
        )

    async def da_co_nguoi_vao(self, conversation_id: UUID) -> bool:
        return bool(await self._connection.fetchval(
            "SELECT " + _DA_CO_NGUOI_VAO_SQL.format(c="hoi_thoai")
            + " FROM conversations hoi_thoai WHERE hoi_thoai.id = $1",
            conversation_id,
        ))

    async def matching_rule(self, *, account_id: UUID, priority: str):
        return await self._connection.fetchrow(
            """
            SELECT * FROM routing_rules
            WHERE active
              AND (account_id = $1 OR account_id IS NULL)
              AND (priority = $2 OR priority IS NULL)
            ORDER BY (account_id IS NOT NULL) DESC,
                     (priority IS NOT NULL) DESC,
                     weight DESC, created_at, id
            LIMIT 1
            FOR UPDATE
            """,
            account_id,
            priority,
        )

    async def candidates(
        self,
        *,
        account_id: UUID,
        team_id: UUID,
        required_skills: list[str],
    ):
        return await self._connection.fetch(
            """
            SELECT member.user_id, member.max_active,
                   count(conversation.id)::int AS active_count
            FROM team_members member
            -- Người đã KHOÁ không được giao: cảnh báo lịch ca đã loại họ, bộ
            -- định tuyến thì chưa — hội thoại nằm ở tay người không còn vào
            -- được (rà soát 28.10.2026).
            JOIN nguoi_dung nd ON nd.id = member.user_id AND NOT nd.khoa
            JOIN account_memberships membership
              ON membership.user_id = member.user_id
             AND membership.account_id = $1
            LEFT JOIN conversations conversation
              ON conversation.assigned_to = member.user_id
             AND conversation.state IN ('open', 'pending')
            WHERE member.team_id = $2
              AND member.is_available
              -- Hết ca hoặc đang nghỉ thì không giao (0034_lich_ca.sql).
              -- Người chưa xếp ca nào thì hàm trả true: hành vi cũ giữ nguyên.
              AND dang_trong_ca(member.user_id, now())
              AND member.skills @> $3::jsonb
            GROUP BY member.user_id, member.max_active
            HAVING count(conversation.id) < member.max_active
            ORDER BY member.user_id
            """,
            account_id,
            team_id,
            required_skills,
        )

    async def routing_cursor(self, rule_id: UUID):
        return await self._connection.fetchval(
            "SELECT last_user_id FROM routing_cursors WHERE rule_id = $1 FOR UPDATE",
            rule_id,
        )

    async def apply_auto_assignment(
        self,
        *,
        conversation_id: UUID,
        account_id: UUID,
        rule_id: UUID,
        team_id: UUID,
        assignee_id: UUID,
        source: str,
    ):
        # Dòng phân công còn mở mà `assigned_to` đã NULL (người nhận bị xoá
        # — khoá ngoại SET NULL) thì đóng lại trước: chỉ mục "một phân công
        # đang mở mỗi hội thoại" sẽ làm lệnh INSERT dưới nổ ở MỌI lượt quét,
        # và hội thoại ấy kẹt ngoài định tuyến mãi mãi.
        await self._connection.execute(
            "UPDATE conversation_assignments SET ended_at = now() "
            "WHERE conversation_id = $1 AND ended_at IS NULL",
            conversation_id,
        )
        await self._connection.execute(
            """
            INSERT INTO conversation_assignments (
                conversation_id, assigned_user_id, assigned_team_id,
                source, reason
            ) VALUES ($1,$2,$3,$4,'Tự giao theo quy tắc định tuyến')
            """,
            conversation_id,
            assignee_id,
            team_id,
            source,
        )
        # Chỉ chốt `assigned_to IS NULL`: dòng đã khoá FOR UPDATE + khoá
        # advisory ở `lock_conversation`, và `route()` đã loại hội thoại
        # người đang giữ hoặc đã vào trả lời. `mode` giữ NGUYÊN — giao người
        # không phải là tắt hay bật AI.
        updated = await self._connection.fetchrow(
            """
            UPDATE conversations
            SET assigned_to = $2, assigned_team_id = $3,
                assigned_at = now(), version = version + 1, updated_at = now()
            WHERE id = $1 AND assigned_to IS NULL
            RETURNING *
            """,
            conversation_id,
            assignee_id,
            team_id,
        )
        if updated is None:
            raise RuntimeError("conversation changed during auto routing")
        # Việc "Khách cần người trả lời" do agent tự sinh đi THEO hội thoại:
        # hội thoại đã có người mà việc vẫn "chưa giao" là hai nơi nói hai
        # điều khác nhau, và danh sách việc chung đầy những việc đã có chủ.
        # Chỉ việc CHƯA ai nhận — không giật việc người ta đã nhận tay.
        await self._connection.execute(
            """
            UPDATE cong_viec SET nguoi_nhan = $2, sua_luc = now()
            WHERE conversation_id = $1 AND nguon = 'agent'
              AND trang_thai IN ('moi', 'dang_lam') AND nguoi_nhan IS NULL
            """,
            conversation_id,
            assignee_id,
        )
        await self._connection.execute(
            """
            INSERT INTO routing_cursors (rule_id, last_user_id, updated_at)
            VALUES ($1,$2,now())
            ON CONFLICT (rule_id) DO UPDATE
            SET last_user_id = EXCLUDED.last_user_id, updated_at = now()
            """,
            rule_id,
            assignee_id,
        )
        await self._connection.execute(
            "INSERT INTO inbox_events (account_id, topic, ref_id, payload) "
            "VALUES ($1,'conversation.assigned',$2,$3)",
            account_id,
            conversation_id,
            {"assignee_id": str(assignee_id), "team_id": str(team_id), "source": source},
        )
        await self._connection.execute(
            "INSERT INTO events (kind, actor, ref_id, detail) "
            "VALUES ('conversation.auto_assigned','system',$1,$2)",
            conversation_id,
            {"assignee_id": str(assignee_id), "team_id": str(team_id), "rule_id": str(rule_id)},
        )
        return updated


class PostgresAutoRoutingRepository:
    def __init__(self, pool_provider: Callable[[], Any] = db.pool) -> None:
        self._pool_provider = pool_provider

    @asynccontextmanager
    async def transaction(self):
        async with self._pool_provider().acquire() as connection:
            async with connection.transaction():
                yield PostgresAutoRoutingTransaction(connection)

    async def pending_conversation_ids(self, limit: int = 50) -> list[UUID]:
        async with self._pool_provider().acquire() as connection:
            # Hội thoại CHỜ NGƯỜI xếp TRƯỚC: lượt quét chỉ lấy `limit` dòng,
            # và hàng trăm hội thoại AI cũ không khớp quy tắc nào sẽ chiếm hết
            # chỗ mỗi lượt — hội thoại vừa chuyển người không bao giờ tới lượt.
            # Khách đang chờ người cũng là khách gấp nhất.
            rows = await connection.fetch(
                """
                SELECT id FROM conversations c
                WHERE c.assigned_to IS NULL
                  AND c.state IN ('open', 'pending')
                  AND (c.mode <> 'human' OR NOT """ + _DA_CO_NGUOI_VAO_SQL.format(c="c") + """)
                ORDER BY (c.mode = 'human') DESC,
                         CASE c.priority
                           WHEN 'urgent' THEN 4 WHEN 'high' THEN 3
                           WHEN 'normal' THEN 2 ELSE 1 END DESC,
                         c.resolution_due_at NULLS LAST, c.updated_at
                LIMIT $1
                """,
                limit,
            )
        return [row["id"] for row in rows]

    async def heartbeat(self, worker_id: str) -> None:
        async with self._pool_provider().acquire() as connection:
            await connection.execute(
                """
                INSERT INTO worker_heartbeats (
                    worker_name, worker_id, last_seen_at, detail
                ) VALUES ('auto-routing',$1,now(),'{}')
                ON CONFLICT (worker_name) DO UPDATE
                SET worker_id = excluded.worker_id,
                    last_seen_at = excluded.last_seen_at
                """,
                worker_id,
            )


class AutoRoutingWorker:
    def __init__(self, repository: Any, service: AutoRoutingService) -> None:
        self._repository = repository
        self._service = service
        # Lỗi từng hội thoại của lượt quét gần nhất — vòng ngoài đọc để ghi
        # sự kiện. Không trả trong kết quả để giữ nguyên hợp đồng của nó.
        self.loi_lan_quet: list[str] = []

    async def scan_once(self, worker_id: str) -> dict[str, int]:
        ids = await self._repository.pending_conversation_ids()
        assigned = 0
        self.loi_lan_quet = []
        for conversation_id in ids:
            # MỖI hội thoại một lần thử riêng. Để lỗi nổ ra ngoài thì một hội
            # thoại hỏng chặn cả lượt — và lượt sau lại kẹt đúng chỗ ấy mỗi 3
            # giây: các hội thoại xếp sau không bao giờ được giao, nhịp tim
            # ngừng, trong khi lỗi chỉ hiện là một dòng lặp lại.
            try:
                if await self._giao_mot(conversation_id):
                    assigned += 1
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001
                logger.exception("auto_routing: hội thoại %s định tuyến lỗi", conversation_id)
                self.loi_lan_quet.append(f"{conversation_id}: {type(exc).__name__}: {exc}"[:300])
        await self._repository.heartbeat(worker_id)
        return {"examined": len(ids), "assigned": assigned}

    async def _giao_mot(self, conversation_id: UUID) -> bool:
        state = await self._service.route(conversation_id)
        if state is None:
            return False
        # Báo người vừa được máy giao — SAU khi giao dịch giao đã chốt.
        # Không báo thì hội thoại vào "của tôi" lặng lẽ, và người ấy chỉ thấy
        # nếu tình cờ mở đúng bộ lọc. Đọc người nhận bằng getattr: dịch vụ
        # định tuyến khác (hay bản giả trong test) trả kết quả không mang
        # trường ấy thì bỏ qua chuông, KHÔNG làm chết lượt quét — chuông chỉ
        # là phụ. Vì thế chuông hỏng cũng không xoá việc ĐÃ giao: vẫn đếm.
        nguoi_nhan = getattr(state, "assigned_to", None)
        if nguoi_nhan is not None:
            from agent.operations import thong_bao_noi_bo

            try:
                await thong_bao_noi_bo.bao_duoc_giao_hoi_thoai(
                    conversation_id, nguoi_nhan, tu_dong=True)
                await thong_bao_noi_bo.dong_bo_chuyen_nguoi_hoi_thoai(
                    conversation_id, nguoi_nhan)
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001
                logger.exception("auto_routing: đã giao %s nhưng không báo được người nhận",
                                 conversation_id)
                self.loi_lan_quet.append(
                    f"{conversation_id}: chuông giao hỏng: {type(exc).__name__}: {exc}"[:300])
        return True


async def auto_routing_loop(
    worker: AutoRoutingWorker,
    *,
    worker_id: str,
    interval_seconds: float = 3.0,
    log_error: Callable[[str], Awaitable[None]] | None = None,
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
) -> None:
    while True:
        try:
            await worker.scan_once(worker_id)
            # Lỗi từng hội thoại không làm hỏng lượt quét, nhưng vẫn phải vào
            # nhật ký sự kiện — log tiến trình thì không ai đọc trên dashboard.
            loi = getattr(worker, "loi_lan_quet", None)
            if loi and log_error is not None:
                await log_error(f"{len(loi)} hội thoại lỗi; gần nhất: {loi[-1]}"[:500])
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # worker phải tự hồi phục
            if log_error is not None:
                await log_error(f"{type(exc).__name__}: {exc}"[:500])
        await sleep(interval_seconds)
