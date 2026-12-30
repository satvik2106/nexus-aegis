"""Identity, RBAC, sessions and audit log with row-level security.

Revision ID: 0001
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None

ROLES = [
    ("owner", 50, "Full control of the organization"),
    ("admin", 40, "Manage members and settings"),
    ("engineer", 30, "Operate services and remediation"),
    ("analyst", 20, "Investigate incidents and security events"),
    ("viewer", 10, "Read-only access"),
]
# permission -> lowest role rank that holds it
PERMISSIONS = {
    "org:read": 10,
    "members:read": 10,
    "audit:read": 40,
    "members:manage": 40,
    "org:update": 40,
}


def _id():
    return sa.Column("id", sa.Uuid, primary_key=True)


def _created():
    return sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False)


def _fk(name, target, ondelete="CASCADE", nullable=False):
    return sa.Column(name, sa.Uuid, sa.ForeignKey(target, ondelete=ondelete), nullable=nullable)


def _ts(name, nullable=True):
    return sa.Column(name, sa.DateTime(timezone=True), nullable=nullable)


def upgrade() -> None:
    op.create_table(
        "organizations", _id(), _created(),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("slug", sa.String(140), nullable=False, unique=True),
    )
    op.create_table(
        "users", _id(), _created(),
        sa.Column("email", sa.String(320), nullable=False, unique=True),
        sa.Column("full_name", sa.String(120), nullable=False),
        sa.Column("password_hash", sa.String(255), nullable=False),
        sa.Column("is_active", sa.Boolean, server_default="true", nullable=False),
        sa.CheckConstraint("email = lower(email)", name="ck_users_email_lower"),
    )
    roles = op.create_table(
        "roles",
        sa.Column("name", sa.String(32), primary_key=True),
        sa.Column("rank", sa.Integer, nullable=False),
        sa.Column("description", sa.String(255), nullable=False),
    )
    permissions = op.create_table("permissions", sa.Column("name", sa.String(64), primary_key=True))
    role_permissions = op.create_table(
        "role_permissions",
        sa.Column("role", sa.String(32), sa.ForeignKey("roles.name", ondelete="CASCADE"), primary_key=True),
        sa.Column("permission", sa.String(64), sa.ForeignKey("permissions.name", ondelete="CASCADE"), primary_key=True),
    )
    op.create_table(
        "memberships", _id(), _created(),
        _fk("organization_id", "organizations.id"),
        _fk("user_id", "users.id"),
        sa.Column("role", sa.String(32), sa.ForeignKey("roles.name"), nullable=False),
        sa.UniqueConstraint("organization_id", "user_id", name="uq_membership"),
    )
    op.create_index("ix_memberships_user", "memberships", ["user_id"])
    op.create_table(
        "refresh_tokens", _id(), _created(),
        _fk("user_id", "users.id"),
        _fk("organization_id", "organizations.id"),
        sa.Column("family_id", sa.Uuid, nullable=False),
        sa.Column("token_hash", sa.String(64), nullable=False, unique=True),
        _ts("expires_at", nullable=False), _ts("used_at"), _ts("revoked_at"),
    )
    op.create_index("ix_refresh_family", "refresh_tokens", ["family_id"])
    op.create_index("ix_refresh_user", "refresh_tokens", ["user_id"])
    op.create_table(
        "password_reset_tokens", _id(), _created(),
        _fk("user_id", "users.id"),
        sa.Column("token_hash", sa.String(64), nullable=False, unique=True),
        _ts("expires_at", nullable=False), _ts("used_at"),
    )
    op.create_table(
        "invitations", _id(), _created(),
        _fk("organization_id", "organizations.id"),
        _fk("invited_by", "users.id", ondelete="SET NULL", nullable=True),
        sa.Column("email", sa.String(320), nullable=False),
        sa.Column("role", sa.String(32), sa.ForeignKey("roles.name"), nullable=False),
        sa.Column("token_hash", sa.String(64), nullable=False, unique=True),
        _ts("expires_at", nullable=False), _ts("accepted_at"),
    )
    op.create_index("ix_invitations_org_email", "invitations", ["organization_id", "email"])
    op.create_table(
        "audit_logs", _id(), _created(),
        _fk("organization_id", "organizations.id"),
        _fk("actor_user_id", "users.id", ondelete="SET NULL", nullable=True),
        sa.Column("action", sa.String(80), nullable=False),
        sa.Column("target_type", sa.String(40)),
        sa.Column("target_id", sa.String(80)),
        sa.Column("ip_address", sa.String(45)),
        sa.Column("details", postgresql.JSONB, server_default="{}", nullable=False),
    )
    op.create_index("ix_audit_org_created", "audit_logs", ["organization_id", "created_at"])

    op.bulk_insert(roles, [{"name": n, "rank": r, "description": d} for n, r, d in ROLES])
    op.bulk_insert(permissions, [{"name": p} for p in PERMISSIONS])
    op.bulk_insert(
        role_permissions,
        [{"role": n, "permission": p} for n, rank, _ in ROLES for p, needed in PERMISSIONS.items() if rank >= needed],
    )

    # Runtime role privileges. The role itself is created by the database init script.
    op.execute("GRANT USAGE ON SCHEMA public TO nexus_app")
    op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON organizations, users, memberships, refresh_tokens, password_reset_tokens, invitations TO nexus_app")
    op.execute("GRANT SELECT ON roles, permissions, role_permissions TO nexus_app")
    # Audit entries are append-only for the application.
    op.execute("GRANT SELECT, INSERT ON audit_logs TO nexus_app")
    op.execute("ALTER TABLE audit_logs ENABLE ROW LEVEL SECURITY")
    op.execute(
        "CREATE POLICY tenant_isolation ON audit_logs "
        "USING (organization_id = NULLIF(current_setting('app.current_org', true), '')::uuid) "
        "WITH CHECK (organization_id = NULLIF(current_setting('app.current_org', true), '')::uuid)"
    )


def downgrade() -> None:
    for table in ("audit_logs", "invitations", "password_reset_tokens", "refresh_tokens", "memberships",
                  "role_permissions", "permissions", "roles", "users", "organizations"):
        op.drop_table(table)
