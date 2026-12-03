"""Contract dữ liệu cho inbox native và transactional outbox."""
from __future__ import annotations

import re
from pathlib import Path


ROOT = Path(__file__).resolve().parent.parent
MIGRATION = (
    ROOT
    / "agent"
    / "migrations"
    / "versions"
    / "0002_native_inbox_outbox.sql"
)


def _sql() -> str:
    return MIGRATION.read_text(encoding="utf-8").lower()


def test_migration_tao_ledger_outbox_va_attachments():
    sql = _sql()
    for table in ("webhook_deliveries", "outbox_jobs", "attachments"):
        assert f"create table if not exists {table}" in sql


def test_webhook_dedupe_bat_buoc_account_scope():
    sql = _sql()
    ledger = sql.split("create table if not exists webhook_deliveries", 1)[1]
    ledger = ledger.split("create table", 1)[0]
    assert "unique (account_id, dedupe_key)" in ledger
    assert re.search(r"raw_sha256\s+text\s+not null", ledger)
    assert "signature_valid" in ledger


def test_outbox_idempotency_va_claim_index_account_aware():
    sql = _sql()
    outbox = sql.split("create table if not exists outbox_jobs", 1)[1]
    outbox = outbox.split("create table", 1)[0]
    assert "unique (account_id, idempotency_key)" in outbox
    assert "available_at" in outbox
    assert "locked_at" in outbox
    assert "attempts" in outbox
    assert "dead" in outbox
    assert "idx_outbox_claim" in sql


def test_message_co_delivery_state_va_provider_identity():
    sql = _sql()
    for column in (
        "direction",
        "delivery_status",
        "provider_message_id",
        "client_idempotency_key",
    ):
        assert f"add column if not exists {column}" in sql
    assert "alter column direction set not null" in sql
    assert "alter column delivery_status set not null" in sql


def test_attachment_backfill_giu_nguyen_thu_tu_cu():
    sql = _sql()
    assert "jsonb_array_elements" in sql
    assert "with ordinality" in sql
    assert "unique (message_id, ordinal)" in sql


# ------------------------------------------------------------------ 0003_inbox_read_state.sql

MIGRATION_READ = ROOT / "agent" / "migrations" / "versions" / "0003_inbox_read_state.sql"


def test_migration_co_read_state_assignee_va_indexes():
    sql = MIGRATION_READ.read_text(encoding="utf-8").lower()
    assert "create table if not exists conversation_reads" in sql
    assert "primary key (conversation_id, user_id)" in sql
    assert "add column if not exists assigned_to uuid" in sql
    assert "idx_conversations_assigned_updated" in sql
    assert "idx_messages_customer_unread" in sql
    assert "create table if not exists worker_heartbeats" in sql


# ------------------------------------------------------------------ 0005_routing_sla.sql

MIGRATION_ROUTING_SLA = ROOT / "agent" / "migrations" / "versions" / "0005_routing_sla.sql"


def _sql_routing_sla() -> str:
    return MIGRATION_ROUTING_SLA.read_text(encoding="utf-8").lower()


def test_schema_co_team_routing_assignment_sla():
    sql = _sql_routing_sla()
    for table in (
        "teams",
        "team_members",
        "routing_rules",
        "conversation_assignments",
        "sla_policies",
        "sla_events",
    ):
        assert f"create table if not exists {table}" in sql


def test_conversation_co_mode_state_priority_version_va_deadline():
    sql = _sql_routing_sla()
    for column in (
        "mode",
        "state",
        "priority",
        "assigned_team_id",
        "assigned_at",
        "first_response_due_at",
        "resolution_due_at",
        "first_responded_at",
        "resolved_at",
        "version",
    ):
        assert f"add column if not exists {column}" in sql


def test_backfill_escalated_thanh_human_va_khong_reset_sla_bang_trigger():
    sql = _sql_routing_sla()
    assert "when status = 'escalated' then 'human'" in sql
    assert "prevent_sla_deadline_reset" in sql
    assert "old.first_response_due_at" in sql
    assert "old.resolution_due_at" in sql


def test_assignment_history_khong_bi_ghi_de():
    sql = _sql_routing_sla()
    assignments = sql.split("create table if not exists conversation_assignments", 1)[1]
    assignments = assignments.split("create table", 1)[0]
    assert "started_at" in assignments
    assert "ended_at" in assignments
    assert "actor_id" in assignments
    assert "reason" in assignments
