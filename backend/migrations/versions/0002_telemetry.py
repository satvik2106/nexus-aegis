"""Services, dependencies, telemetry and notifications.

Revision ID: 0002
Revises: 0001
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None

TENANT_TABLES = ["services", "service_dependencies", "metrics", "logs", "traces", "notifications"]


def _id():
    return sa.Column("id", sa.Uuid, primary_key=True)


def _created():
    return sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False)


def _ref(name, table, nullable=False):
    return sa.Column(name, sa.Uuid, sa.ForeignKey(f"{table}.id", ondelete="CASCADE"), nullable=nullable)


def _sample(name, *columns):
    op.create_table(
        name,
        sa.Column("id", sa.BigInteger, sa.Identity(), primary_key=True),
        _ref("organization_id", "organizations"), _ref("service_id", "services"),
        sa.Column("ts", sa.DateTime(timezone=True), nullable=False),
        *columns,
    )
    op.create_index(f"ix_{name}_org_ts", name, ["organization_id", "ts"])


def upgrade() -> None:
    op.create_table(
        "environments", _id(), _created(), _ref("organization_id", "organizations"),
        sa.Column("key", sa.String(40), nullable=False, unique=True),
        sa.Column("source", sa.String(20), nullable=False),
    )
    op.create_table(
        "services", _id(), _created(), _ref("organization_id", "organizations"),
        sa.Column("key", sa.String(60), nullable=False),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("kind", sa.String(20), nullable=False),
        sa.Column("status", sa.String(12), nullable=False),
        sa.Column("last_seen_at", sa.DateTime(timezone=True)),
        sa.UniqueConstraint("organization_id", "key", name="uq_service_key"),
        sa.CheckConstraint("status IN ('healthy','degraded','down','unknown')", name="ck_service_status"),
        sa.CheckConstraint("kind IN ('gateway','service','database','queue')", name="ck_service_kind"),
    )
    op.create_table(
        "service_dependencies", _id(), _created(), _ref("organization_id", "organizations"),
        _ref("service_id", "services"), _ref("depends_on_id", "services"),
        sa.UniqueConstraint("service_id", "depends_on_id", name="uq_dependency"),
        sa.CheckConstraint("service_id <> depends_on_id", name="ck_no_self_dependency"),
    )
    _sample(
        "metrics", sa.Column("status", sa.String(12), nullable=False),
        *[sa.Column(c, sa.Float) for c in
          ("cpu_percent", "memory_mb", "request_rate", "error_rate", "latency_p50_ms", "latency_p95_ms")],
    )
    _sample(
        "logs", sa.Column("level", sa.String(10), nullable=False), sa.Column("message", sa.String(500), nullable=False),
        sa.Column("trace_id", sa.String(40)), sa.Column("attributes", postgresql.JSONB, nullable=False),
    )
    _sample(
        "traces", sa.Column("trace_id", sa.String(40), nullable=False),
        sa.Column("span_id", sa.String(20), nullable=False), sa.Column("parent_span_id", sa.String(20)),
        sa.Column("name", sa.String(120), nullable=False), sa.Column("duration_ms", sa.Float, nullable=False),
        sa.Column("ok", sa.Boolean, nullable=False),
    )
    op.create_index("ix_traces_trace", "traces", ["trace_id"])
    op.create_table(
        "notifications", _id(), _created(), _ref("organization_id", "organizations"),
        _ref("service_id", "services", nullable=True),
        sa.Column("severity", sa.String(10), nullable=False), sa.Column("title", sa.String(200), nullable=False),
    )
    op.create_index("ix_notifications_org_created", "notifications", ["organization_id", "created_at"])

    for permission, rank in (("telemetry:read", 10), ("simulation:operate", 30)):
        op.execute(f"INSERT INTO permissions (name) VALUES ('{permission}')")
        op.execute(f"INSERT INTO role_permissions (role, permission) SELECT name, '{permission}' FROM roles WHERE rank >= {rank}")

    op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON environments, " + ", ".join(TENANT_TABLES) + " TO nexus_app")
    for table in TENANT_TABLES:
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY tenant_isolation ON {table} "
            "USING (organization_id = NULLIF(current_setting('app.current_org', true), '')::uuid) "
            "WITH CHECK (organization_id = NULLIF(current_setting('app.current_org', true), '')::uuid)"
        )


def downgrade() -> None:
    op.execute("DELETE FROM permissions WHERE name IN ('telemetry:read', 'simulation:operate')")
    for table in ("notifications", "traces", "logs", "metrics", "service_dependencies", "services", "environments"):
        op.drop_table(table)
