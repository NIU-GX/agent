"""platform execution kernel entities and governance facts

Revision ID: 20260827_01
Revises: 20260826_05
"""

import sqlalchemy as sa
from alembic import op

revision = "20260827_01"
down_revision = "20260826_05"
branch_labels = None
depends_on = None


def _create(name: str, *columns, constraints=(), indexes=()):
    bind = op.get_bind()
    if sa.inspect(bind).has_table(name):
        return
    op.create_table(name, *columns, *constraints)
    for index_name, fields in indexes:
        op.create_index(index_name, name, list(fields))


def upgrade() -> None:
    _create(
        "platform_runs",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("tenant_id", sa.String(64), nullable=False),
        sa.Column("principal_id", sa.String(128), nullable=False),
        sa.Column("agent_release_id", sa.String(128), nullable=False),
        sa.Column("trigger_source", sa.String(64), nullable=False, server_default="chat"),
        sa.Column("trace_id", sa.String(128)), sa.Column("status", sa.String(32), nullable=False, server_default="queued"),
        sa.Column("current_step_id", sa.String(64)), sa.Column("budget_json", sa.Text(), nullable=False, server_default="{}"),
        sa.Column("release_snapshot_json", sa.Text(), nullable=False, server_default="{}"),
        sa.Column("version", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("ended_at", sa.DateTime(timezone=True)), sa.Column("error_code", sa.String(64)), sa.Column("error_message", sa.Text()),
        indexes=(("ix_platform_runs_tenant_created", ("tenant_id", "created_at")), ("ix_platform_runs_status", ("status",))),
    )
    _create(
        "platform_steps",
        sa.Column("id", sa.String(64), primary_key=True), sa.Column("run_id", sa.String(64), nullable=False),
        sa.Column("tenant_id", sa.String(64), nullable=False), sa.Column("step_number", sa.Integer(), nullable=False),
        sa.Column("kind", sa.String(64), nullable=False, server_default="decision"), sa.Column("status", sa.String(32), nullable=False, server_default="pending"),
        sa.Column("input_summary", sa.Text(), nullable=False, server_default=""), sa.Column("output_summary", sa.Text(), nullable=False, server_default=""),
        sa.Column("version", sa.Integer(), nullable=False, server_default="0"), sa.Column("created_at", sa.DateTime(timezone=True), nullable=False), sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        constraints=(sa.UniqueConstraint("run_id", "step_number", name="uq_platform_step_number"),),
        indexes=(("ix_platform_steps_run", ("run_id",)),),
    )
    _create(
        "platform_actions",
        sa.Column("id", sa.String(64), primary_key=True), sa.Column("run_id", sa.String(64), nullable=False), sa.Column("step_id", sa.String(64), nullable=False), sa.Column("tenant_id", sa.String(64), nullable=False),
        sa.Column("capability_id", sa.String(256), nullable=False), sa.Column("capability_version", sa.String(64), nullable=False, server_default="1"), sa.Column("policy_version", sa.String(64)), sa.Column("approval_id", sa.String(64)),
        sa.Column("idempotency_key", sa.String(256), nullable=False), sa.Column("status", sa.String(32), nullable=False, server_default="planned"), sa.Column("input_summary", sa.Text(), nullable=False, server_default=""), sa.Column("arguments_json", sa.Text(), nullable=False, server_default="{}"), sa.Column("result_summary", sa.Text(), nullable=False, server_default=""),
        sa.Column("error_code", sa.String(64)), sa.Column("error_message", sa.Text()), sa.Column("trace_id", sa.String(128)), sa.Column("attempt", sa.Integer(), nullable=False, server_default="0"), sa.Column("version", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False), sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False), sa.Column("started_at", sa.DateTime(timezone=True)), sa.Column("ended_at", sa.DateTime(timezone=True)),
        constraints=(sa.UniqueConstraint("run_id", "step_id", "idempotency_key", name="uq_platform_action_idempotency"),),
        indexes=(("ix_platform_actions_tenant_status", ("tenant_id", "status")), ("ix_platform_actions_run", ("run_id",))),
    )
    _create(
        "platform_checkpoints",
        sa.Column("id", sa.String(64), primary_key=True), sa.Column("run_id", sa.String(64), nullable=False, unique=True), sa.Column("tenant_id", sa.String(64), nullable=False), sa.Column("step_id", sa.String(64)), sa.Column("checkpoint_ref", sa.String(512), nullable=False, server_default=""), sa.Column("state_json", sa.Text(), nullable=False, server_default="{}"), sa.Column("version", sa.Integer(), nullable=False, server_default="0"), sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        indexes=(("ix_platform_checkpoints_run", ("run_id",)),),
    )
    _create(
        "platform_approvals",
        sa.Column("id", sa.String(64), primary_key=True), sa.Column("action_id", sa.String(64), nullable=False, unique=True), sa.Column("run_id", sa.String(64), nullable=False), sa.Column("tenant_id", sa.String(64), nullable=False), sa.Column("status", sa.String(32), nullable=False, server_default="pending"), sa.Column("request_json", sa.Text(), nullable=False, server_default="{}"), sa.Column("decided_by", sa.String(128)), sa.Column("decided_at", sa.DateTime(timezone=True)),
        indexes=(("ix_platform_approvals_tenant_status", ("tenant_id", "status")),),
    )
    _create(
        "platform_capabilities",
        sa.Column("id", sa.String(64), primary_key=True), sa.Column("capability_id", sa.String(256), nullable=False), sa.Column("version", sa.String(64), nullable=False), sa.Column("tenant_id", sa.String(64)), sa.Column("provider", sa.String(128), nullable=False), sa.Column("transport", sa.String(32), nullable=False), sa.Column("manifest_json", sa.Text(), nullable=False), sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.true()), sa.Column("health", sa.String(32), nullable=False, server_default="healthy"), sa.Column("last_error", sa.Text()), sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        constraints=(sa.UniqueConstraint("tenant_id", "capability_id", "version", name="uq_platform_capability_version"),),
        indexes=(("ix_platform_capabilities_id", ("capability_id",)), ("ix_platform_capabilities_tenant", ("tenant_id",))),
    )
    _create(
        "platform_agents",
        sa.Column("id", sa.String(128), primary_key=True), sa.Column("tenant_id", sa.String(64), nullable=False), sa.Column("agent_id", sa.String(128), nullable=False), sa.Column("name", sa.String(256), nullable=False), sa.Column("config_json", sa.Text(), nullable=False, server_default="{}"), sa.Column("current_release_id", sa.String(128)), sa.Column("created_at", sa.DateTime(timezone=True), nullable=False), sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        constraints=(sa.UniqueConstraint("tenant_id", "agent_id", name="uq_platform_agent"),), indexes=(("ix_platform_agents_tenant", ("tenant_id",)),),
    )
    _create(
        "platform_policies",
        sa.Column("id", sa.String(64), primary_key=True), sa.Column("tenant_id", sa.String(64), nullable=False), sa.Column("policy_id", sa.String(128), nullable=False), sa.Column("version", sa.String(64), nullable=False), sa.Column("rules_json", sa.Text(), nullable=False, server_default="[]"), sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        constraints=(sa.UniqueConstraint("tenant_id", "policy_id", "version", name="uq_platform_policy_version"),), indexes=(("ix_platform_policies_tenant", ("tenant_id",)),),
    )
    _create(
        "platform_releases",
        sa.Column("id", sa.String(64), primary_key=True), sa.Column("tenant_id", sa.String(64), nullable=False), sa.Column("agent_id", sa.String(128), nullable=False), sa.Column("version", sa.String(64), nullable=False), sa.Column("status", sa.String(32), nullable=False, server_default="draft"), sa.Column("snapshot_json", sa.Text(), nullable=False, server_default="{}"), sa.Column("gate_json", sa.Text(), nullable=False, server_default="{}"), sa.Column("rollout_json", sa.Text(), nullable=False, server_default="{}"), sa.Column("created_at", sa.DateTime(timezone=True), nullable=False), sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        constraints=(sa.UniqueConstraint("tenant_id", "agent_id", "version", name="uq_platform_release_version"),), indexes=(("ix_platform_releases_tenant", ("tenant_id",)), ("ix_platform_releases_status", ("status",))),
    )
    _create(
        "platform_triggers",
        sa.Column("id", sa.String(128), primary_key=True), sa.Column("tenant_id", sa.String(64), nullable=False), sa.Column("name", sa.String(256), nullable=False), sa.Column("source", sa.String(128), nullable=False), sa.Column("agent_release_id", sa.String(128), nullable=False), sa.Column("capability_allowlist_json", sa.Text(), nullable=False, server_default="[]"), sa.Column("resource_scope_json", sa.Text(), nullable=False, server_default="{}"), sa.Column("budget_json", sa.Text(), nullable=False, server_default="{}"), sa.Column("config_json", sa.Text(), nullable=False, server_default="{}"), sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.true()), sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        indexes=(("ix_platform_triggers_tenant_enabled", ("tenant_id", "enabled")),),
    )
    _create(
        "platform_trigger_events",
        sa.Column("id", sa.String(64), primary_key=True), sa.Column("tenant_id", sa.String(64), nullable=False), sa.Column("source", sa.String(128), nullable=False), sa.Column("event_id", sa.String(256), nullable=False), sa.Column("trigger_id", sa.String(128), nullable=False), sa.Column("payload_json", sa.Text(), nullable=False, server_default="{}"), sa.Column("status", sa.String(32), nullable=False, server_default="accepted"), sa.Column("run_id", sa.String(64)), sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        constraints=(sa.UniqueConstraint("tenant_id", "source", "event_id", name="uq_platform_trigger_event"),), indexes=(("ix_platform_trigger_events_tenant", ("tenant_id",)), ("ix_platform_trigger_events_run", ("run_id",))),
    )
    _create(
        "platform_audit_records",
        sa.Column("id", sa.String(64), primary_key=True), sa.Column("tenant_id", sa.String(64), nullable=False), sa.Column("run_id", sa.String(64)), sa.Column("action_id", sa.String(64)), sa.Column("event_type", sa.String(64), nullable=False), sa.Column("actor_id", sa.String(128)), sa.Column("policy_version", sa.String(64)), sa.Column("summary_json", sa.Text(), nullable=False, server_default="{}"), sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        indexes=(("ix_platform_audit_tenant_created", ("tenant_id", "created_at")),),
    )


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    for name in ("platform_audit_records", "platform_trigger_events", "platform_triggers", "platform_releases", "platform_policies", "platform_agents", "platform_capabilities", "platform_approvals", "platform_checkpoints", "platform_actions", "platform_steps", "platform_runs"):
        if inspector.has_table(name):
            op.drop_table(name)
