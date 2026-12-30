"""Security events and alerts, scans and vulnerabilities, digital-twin simulations, remediation plans.

Revision ID: 0004
Revises: 0003
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None

TABLES = [
    "security_events", "security_alerts", "security_scans", "vulnerabilities", "sbom_components",
    "simulations", "remediation_plans", "remediation_executions",
]
PERMISSIONS = {"security:read": 10, "twin:run": 20, "security:manage": 30, "remediation:run": 30}
TENANT = "NULLIF(current_setting('app.current_org', true), '')::uuid"


def _id():
    return sa.Column("id", sa.Uuid, primary_key=True)


def _created():
    return sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False)


def _ref(name, table, nullable=False, ondelete="CASCADE"):
    return sa.Column(name, sa.Uuid, sa.ForeignKey(f"{table}.id", ondelete=ondelete), nullable=nullable)


def _org():
    return _ref("organization_id", "organizations")


def _json(name):
    return sa.Column(name, postgresql.JSONB, nullable=False, server_default="{}")


def _ts(name, nullable=False):
    return sa.Column(name, sa.DateTime(timezone=True), nullable=nullable)


def upgrade() -> None:
    op.create_table(
        "security_events", _id(), _created(), _org(), _ref("service_id", "services", True, "SET NULL"),
        _ts("ts"),
        sa.Column("kind", sa.String(30), nullable=False),
        sa.Column("source_ip", sa.String(45), nullable=False),
        sa.Column("username", sa.String(80)),
        sa.Column("outcome", sa.String(16), nullable=False),
        _json("data"),
        sa.CheckConstraint("outcome IN ('success', 'failure', 'blocked', 'throttled')", name="ck_security_events_outcome"),
    )
    op.create_index("ix_security_events_org_ts", "security_events", ["organization_id", "ts"])
    op.create_index("ix_security_events_ip_ts", "security_events", ["organization_id", "source_ip", "ts"])

    op.create_table(
        "security_alerts", _id(), _created(), _org(),
        _ref("incident_id", "incidents", True, "SET NULL"),
        sa.Column("rule", sa.String(40), nullable=False),
        sa.Column("source_ip", sa.String(45), nullable=False),
        sa.Column("severity", sa.String(10), nullable=False),
        sa.Column("confidence", sa.Float, nullable=False),
        sa.Column("title", sa.String(200), nullable=False),
        sa.Column("detail", sa.Text, nullable=False),
        sa.Column("mitre", sa.String(20)),
        _ts("first_seen"), _ts("last_seen"),
        sa.Column("event_count", sa.Integer, nullable=False),
        sa.Column("status", sa.String(10), nullable=False, server_default="open"),
        sa.CheckConstraint("severity IN ('critical', 'high', 'medium', 'low')", name="ck_security_alerts_severity"),
        sa.CheckConstraint("status IN ('open', 'resolved')", name="ck_security_alerts_status"),
    )
    op.create_index("uq_security_alerts_open", "security_alerts", ["organization_id", "rule", "source_ip"],
                    unique=True, postgresql_where=sa.text("status = 'open'"))

    op.create_table(
        "security_scans", _id(), _created(), _org(), _ref("uploaded_by", "users", True, "SET NULL"),
        sa.Column("kind", sa.String(10), nullable=False),
        sa.Column("target", sa.String(200), nullable=False),
        sa.Column("tool_version", sa.String(40)),
        sa.Column("sha256", sa.String(64), nullable=False),
        _json("summary"),
        sa.CheckConstraint("kind IN ('trivy', 'semgrep', 'sbom')", name="ck_security_scans_kind"),
    )
    op.create_table(
        "vulnerabilities", _id(), _created(), _org(), _ref("scan_id", "security_scans"),
        sa.Column("scanner", sa.String(10), nullable=False),
        sa.Column("rule_id", sa.String(120), nullable=False),
        sa.Column("package", sa.String(200)),
        sa.Column("installed_version", sa.String(80)),
        sa.Column("fixed_version", sa.String(200)),
        sa.Column("severity", sa.String(10), nullable=False),
        sa.Column("title", sa.String(300), nullable=False),
        sa.Column("location", sa.String(300), nullable=False),
        sa.Column("owasp", sa.String(80)),
        sa.CheckConstraint("severity IN ('critical', 'high', 'medium', 'low', 'info', 'unknown')",
                           name="ck_vulnerabilities_severity"),
    )
    op.create_index("ix_vulnerabilities_scan", "vulnerabilities", ["scan_id"])
    op.create_table(
        "sbom_components", _id(), _org(), _ref("scan_id", "security_scans"),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("version", sa.String(80)),
        sa.Column("type", sa.String(30), nullable=False),
        sa.Column("purl", sa.String(400)),
        sa.Column("licenses", postgresql.ARRAY(sa.String(80)), nullable=False, server_default="{}"),
    )
    op.create_index("ix_sbom_components_scan", "sbom_components", ["scan_id"])

    op.create_table(
        "simulations", _id(), _created(), _org(), _ref("created_by", "users", True, "SET NULL"),
        sa.Column("kind", sa.String(16), nullable=False),
        _json("params"), _json("result"),
        sa.CheckConstraint("kind IN ('failure', 'traffic')", name="ck_simulations_kind"),
    )

    op.create_table(
        "remediation_plans", _id(), _created(), _org(),
        _ref("incident_id", "incidents", True, "SET NULL"),
        _ref("created_by", "users", True, "SET NULL"),
        _ref("approval_id", "approvals", True, "SET NULL"),
        sa.Column("service_key", sa.String(60), nullable=False),
        sa.Column("title", sa.String(200), nullable=False),
        sa.Column("status", sa.String(16), nullable=False, server_default="draft"),
        sa.Column("generator", sa.String(40), nullable=False),
        sa.Column("release", sa.String(20), nullable=False),
        sa.Column("original_sha256", sa.String(64), nullable=False),
        sa.Column("patched_sha256", sa.String(64)),
        sa.Column("rationale", sa.Text, nullable=False, server_default=""),
        sa.Column("diff", sa.Text, nullable=False, server_default=""),
        sa.Column("patched_source", sa.Text),
        _json("before"), _json("after"), _json("security"), _json("tradeoffs"),
        sa.Column("deployed_release", sa.String(20)),
        sa.Column("error", sa.String(500)),
        _ts("updated_at"),
        sa.CheckConstraint("status IN ('draft', 'testing', 'tested', 'failed', 'pending_approval', 'approved', "
                           "'deployed', 'rejected', 'rolled_back')", name="ck_remediation_plans_status"),
    )
    op.create_table(
        "remediation_executions", _id(), _created(), _org(),
        _ref("plan_id", "remediation_plans", True, "SET NULL"),
        _ref("approval_id", "approvals", True, "SET NULL"),
        sa.Column("action", sa.String(30), nullable=False),
        sa.Column("target", sa.String(60), nullable=False),
        sa.Column("status", sa.String(10), nullable=False),
        sa.Column("actor", sa.String(80), nullable=False),
        _json("detail"),
        sa.CheckConstraint("status IN ('succeeded', 'failed')", name="ck_remediation_executions_status"),
    )

    for permission, rank in PERMISSIONS.items():
        op.execute(f"INSERT INTO permissions (name) VALUES ('{permission}')")
        op.execute(f"INSERT INTO role_permissions (role, permission) SELECT name, '{permission}' FROM roles WHERE rank >= {rank}")
    op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON " + ", ".join(TABLES) + " TO nexus_app")
    for table in TABLES:
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"CREATE POLICY tenant_isolation ON {table} USING (organization_id = {TENANT}) "
                   f"WITH CHECK (organization_id = {TENANT})")


def downgrade() -> None:
    op.execute("DELETE FROM permissions WHERE name IN (" + ", ".join(f"'{p}'" for p in PERMISSIONS) + ")")
    for table in reversed(TABLES):
        op.drop_table(table)
