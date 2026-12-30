"""Detections, incidents, agent runs, approvals, knowledge base and API tokens.

Revision ID: 0003
Revises: 0002
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None

EMBEDDING_DIM = 256
TENANT_TABLES = [
    "anomalies", "incidents", "incident_events", "agent_runs", "agent_messages", "agent_tool_calls",
    "agent_evaluations", "approvals", "document_entities", "api_tokens",
]
RANKED_TABLES = ["knowledge_documents", "document_embeddings"]  # tenant + document-level access
PERMISSIONS = {
    "incidents:read": 10, "knowledge:read": 10, "governance:read": 20,
    "incidents:manage": 30, "agents:run": 30, "knowledge:manage": 30, "tokens:manage": 30,
    "approvals:decide": 40,
}
TENANT = "NULLIF(current_setting('app.current_org', true), '')::uuid"
RANK = "COALESCE(NULLIF(current_setting('app.current_rank', true), '')::int, 0)"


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


def upgrade() -> None:
    op.create_table(
        "anomalies", _id(), _created(), _org(), _ref("service_id", "services"),
        sa.Column("ts", sa.DateTime(timezone=True), nullable=False),
        sa.Column("detector", sa.String(30), nullable=False),
        sa.Column("metric", sa.String(40), nullable=False),
        sa.Column("score", sa.Float, nullable=False),
        sa.Column("value", sa.Float),
        sa.Column("model_version", sa.String(40)),
        _json("details"),
    )
    op.create_index("ix_anomalies_org_ts", "anomalies", ["organization_id", "ts"])

    op.create_table(
        "incidents", _id(), _created(), _org(),
        sa.Column("number", sa.Integer, nullable=False),
        sa.Column("title", sa.String(200), nullable=False),
        sa.Column("severity", sa.String(10), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("source", sa.String(16), nullable=False),
        sa.Column("fingerprint", sa.String(120), nullable=False),
        _ref("service_id", "services", nullable=True, ondelete="SET NULL"),
        sa.Column("summary", sa.Text, nullable=False, server_default=""),
        sa.Column("root_cause", sa.Text),
        sa.Column("detected_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("mitigated_at", sa.DateTime(timezone=True)),
        sa.Column("resolved_at", sa.DateTime(timezone=True)),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("organization_id", "number", name="uq_incident_number"),
        sa.CheckConstraint("severity IN ('critical','high','medium','low')", name="ck_incident_severity"),
        sa.CheckConstraint("status IN ('open','investigating','mitigated','resolved')", name="ck_incident_status"),
        sa.CheckConstraint("source IN ('detection','prediction','security','manual')", name="ck_incident_source"),
    )
    op.create_index("ix_incidents_org_status", "incidents", ["organization_id", "status"])
    # At most one unresolved incident per fingerprint, so repeated detections attach instead of duplicating.
    op.create_index("uq_incident_open_fingerprint", "incidents", ["organization_id", "fingerprint"], unique=True,
                    postgresql_where=sa.text("status <> 'resolved'"))

    op.create_table(
        "incident_events", _id(), _created(), _org(), _ref("incident_id", "incidents"),
        sa.Column("kind", sa.String(30), nullable=False),
        sa.Column("actor", sa.String(80), nullable=False),
        sa.Column("message", sa.String(500), nullable=False),
        _json("data"),
    )
    op.create_index("ix_incident_events_incident", "incident_events", ["incident_id", "created_at"])

    op.create_table(
        "agent_runs", _id(), _created(), _org(), _ref("incident_id", "incidents"),
        _ref("parent_run_id", "agent_runs", nullable=True, ondelete="SET NULL"),
        _ref("requested_by", "users", nullable=True, ondelete="SET NULL"),
        sa.Column("mode", sa.String(16), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("provider", sa.String(30), nullable=False),
        sa.Column("model", sa.String(60), nullable=False),
        sa.Column("prompt", sa.String(1000)),
        sa.Column("input_tokens", sa.Integer, nullable=False, server_default="0"),
        sa.Column("output_tokens", sa.Integer, nullable=False, server_default="0"),
        sa.Column("cost_usd", sa.Numeric(12, 6)),
        sa.Column("error", sa.String(500)),
        _json("result"),
        sa.Column("finished_at", sa.DateTime(timezone=True)),
        sa.CheckConstraint("mode IN ('investigate','challenge','followup')", name="ck_run_mode"),
        sa.CheckConstraint("status IN ('queued','running','awaiting_approval','completed','failed')",
                           name="ck_run_status"),
    )
    op.create_index("ix_agent_runs_incident", "agent_runs", ["incident_id", "created_at"])

    op.create_table(
        "agent_messages", _id(), _created(), _org(), _ref("run_id", "agent_runs"),
        sa.Column("agent", sa.String(30), nullable=False),
        sa.Column("kind", sa.String(20), nullable=False),
        sa.Column("summary", sa.String(500), nullable=False),
        sa.Column("confidence", sa.Float),
        sa.Column("input_tokens", sa.Integer, nullable=False, server_default="0"),
        sa.Column("output_tokens", sa.Integer, nullable=False, server_default="0"),
        sa.Column("challenged", sa.Boolean, nullable=False, server_default="false"),
        _json("content"),
    )
    op.create_index("ix_agent_messages_run", "agent_messages", ["run_id", "created_at"])

    op.create_table(
        "agent_tool_calls", _id(), _created(), _org(), _ref("run_id", "agent_runs", nullable=True),
        sa.Column("agent", sa.String(30), nullable=False),
        sa.Column("tool", sa.String(60), nullable=False),
        sa.Column("caller", sa.String(10), nullable=False),
        _json("arguments"),
        sa.Column("ok", sa.Boolean, nullable=False),
        sa.Column("duration_ms", sa.Float, nullable=False),
        sa.Column("result_summary", sa.String(500)),
        sa.Column("error", sa.String(300)),
        sa.CheckConstraint("caller IN ('agent','mcp')", name="ck_tool_caller"),
    )
    op.create_index("ix_agent_tool_calls_org_created", "agent_tool_calls", ["organization_id", "created_at"])

    op.create_table(
        "agent_evaluations", _id(), _created(), _org(), _ref("run_id", "agent_runs"),
        sa.Column("metric", sa.String(40), nullable=False),
        sa.Column("score", sa.Float, nullable=False),
        sa.Column("passed", sa.Boolean, nullable=False),
        _json("details"),
    )

    op.create_table(
        "approvals", _id(), _created(), _org(), _ref("incident_id", "incidents"),
        _ref("run_id", "agent_runs", nullable=True),
        _ref("requested_by", "users", nullable=True, ondelete="SET NULL"),
        _ref("decided_by", "users", nullable=True, ondelete="SET NULL"),
        sa.Column("action", sa.String(40), nullable=False),
        sa.Column("risk", sa.String(10), nullable=False),
        sa.Column("status", sa.String(12), nullable=False),
        _json("subject"),
        _json("policy"),
        sa.Column("reason", sa.String(500)),
        sa.Column("decided_at", sa.DateTime(timezone=True)),
        sa.CheckConstraint("status IN ('pending','approved','rejected','expired')", name="ck_approval_status"),
        sa.CheckConstraint("risk IN ('low','medium','high')", name="ck_approval_risk"),
    )
    op.create_index("ix_approvals_org_status", "approvals", ["organization_id", "status"])

    op.create_table(
        "knowledge_documents", _id(), _created(), _org(),
        _ref("created_by", "users", nullable=True, ondelete="SET NULL"),
        sa.Column("title", sa.String(200), nullable=False),
        sa.Column("kind", sa.String(20), nullable=False),
        sa.Column("source", sa.String(200), nullable=False),
        sa.Column("min_rank", sa.Integer, nullable=False),
        sa.Column("content", sa.Text, nullable=False),
        sa.CheckConstraint("kind IN ('runbook','postmortem','architecture','policy','note')", name="ck_doc_kind"),
    )
    op.execute(f"""
        CREATE TABLE document_embeddings (
            id uuid PRIMARY KEY,
            created_at timestamptz NOT NULL DEFAULT now(),
            organization_id uuid NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
            document_id uuid NOT NULL REFERENCES knowledge_documents(id) ON DELETE CASCADE,
            min_rank integer NOT NULL,
            chunk_index integer NOT NULL,
            heading varchar(200) NOT NULL,
            content text NOT NULL,
            embedding vector({EMBEDDING_DIM}) NOT NULL,
            tsv tsvector GENERATED ALWAYS AS (to_tsvector('english', heading || ' ' || content)) STORED
        )""")
    op.execute("CREATE INDEX ix_embeddings_hnsw ON document_embeddings USING hnsw (embedding vector_cosine_ops)")
    op.execute("CREATE INDEX ix_embeddings_tsv ON document_embeddings USING gin (tsv)")
    op.create_table(
        "document_entities", _id(), _created(), _org(), _ref("document_id", "knowledge_documents"),
        sa.Column("entity_type", sa.String(20), nullable=False),
        sa.Column("entity_key", sa.String(80), nullable=False),
        sa.UniqueConstraint("document_id", "entity_type", "entity_key", name="uq_document_entity"),
    )

    op.create_table(
        "api_tokens", _id(), _created(), _org(), _ref("user_id", "users"),
        sa.Column("name", sa.String(80), nullable=False),
        sa.Column("prefix", sa.String(16), nullable=False),
        sa.Column("token_hash", sa.String(64), nullable=False, unique=True),
        sa.Column("scopes", postgresql.ARRAY(sa.String(30)), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_used_at", sa.DateTime(timezone=True)),
        sa.Column("revoked_at", sa.DateTime(timezone=True)),
    )

    for permission, rank in PERMISSIONS.items():
        op.execute(f"INSERT INTO permissions (name) VALUES ('{permission}')")
        op.execute(f"INSERT INTO role_permissions (role, permission) SELECT name, '{permission}' FROM roles WHERE rank >= {rank}")

    tables = TENANT_TABLES + RANKED_TABLES
    op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON " + ", ".join(tables) + " TO nexus_app")
    for table in TENANT_TABLES:
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"CREATE POLICY tenant_isolation ON {table} USING (organization_id = {TENANT}) "
                   f"WITH CHECK (organization_id = {TENANT})")
    for table in RANKED_TABLES:
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"CREATE POLICY tenant_rank_isolation ON {table} "
                   f"USING (organization_id = {TENANT} AND min_rank <= {RANK}) "
                   f"WITH CHECK (organization_id = {TENANT} AND min_rank <= {RANK})")
    # API tokens are looked up by hash before the tenant is known; that one lookup runs through a
    # SECURITY DEFINER function that returns only the owning organization and user.
    op.execute("""
        CREATE FUNCTION resolve_api_token(token_digest text)
        RETURNS TABLE (token_id uuid, organization_id uuid, user_id uuid, scopes varchar[], expires_at timestamptz)
        LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public AS $$
            SELECT id, organization_id, user_id, scopes, expires_at FROM api_tokens
            WHERE token_hash = token_digest AND revoked_at IS NULL AND expires_at > now()
        $$""")
    op.execute("REVOKE ALL ON FUNCTION resolve_api_token(text) FROM PUBLIC")
    op.execute("GRANT EXECUTE ON FUNCTION resolve_api_token(text) TO nexus_app")

    _setup_checkpointer()


def _setup_checkpointer() -> None:
    """LangGraph's checkpoint tables, created by the library itself so its schema stays its own."""
    from langgraph.checkpoint.postgres import PostgresSaver

    url = op.get_bind().engine.url
    dsn = url.set(drivername="postgresql").render_as_string(hide_password=False)
    with PostgresSaver.from_conn_string(dsn) as saver:
        saver.setup()
    op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON checkpoints, checkpoint_blobs, checkpoint_writes, "
               "checkpoint_migrations TO nexus_app")


def downgrade() -> None:
    op.execute("DROP FUNCTION IF EXISTS resolve_api_token(text)")
    op.execute("DELETE FROM permissions WHERE name IN (" + ", ".join(f"'{p}'" for p in PERMISSIONS) + ")")
    for table in ("checkpoint_writes", "checkpoint_blobs", "checkpoints", "checkpoint_migrations"):
        op.execute(f"DROP TABLE IF EXISTS {table}")
    for table in ("api_tokens", "document_entities", "document_embeddings", "knowledge_documents", "approvals",
                  "agent_evaluations", "agent_tool_calls", "agent_messages", "agent_runs", "incident_events",
                  "incidents", "anomalies"):
        op.drop_table(table)
