"""Initial Tian IAM Control-Plane PostgreSQL 16 Schema (ltree, GiST indexes, hash-chain audit log).

Revision ID: 20260401_0001
Revises: None
Create Date: 2026-04-01 00:00:00+00:00
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "20260401_0001"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    bind = op.get_bind()
    is_pg = bind.dialect.name == "postgresql"

    if is_pg:
        op.execute("CREATE EXTENSION IF NOT EXISTS ltree")

    json_type = postgresql.JSONB() if is_pg else sa.JSON()
    json_list_default = sa.text("'[]'::jsonb") if is_pg else "[]"
    json_obj_default = sa.text("'{}'::jsonb") if is_pg else "{}"

    # 1. iam_tenants
    op.create_table(
        "iam_tenants",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("code", sa.String(64), nullable=False, unique=True),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("tenant_type", sa.String(32), nullable=False, server_default="GROUP"),
        sa.Column(
            "parent_id",
            sa.String(36),
            sa.ForeignKey("iam_tenants.id", ondelete="RESTRICT"),
            nullable=True,
        ),
        sa.Column("root_tenant_id", sa.String(36), nullable=False),
        sa.Column("path", sa.String(512), nullable=False, unique=True),
        sa.Column("depth", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("isolation_mode", sa.String(32), nullable=False, server_default="SHARED_ROW"),
        sa.Column("db_shard_key", sa.String(64), nullable=False, server_default="shard_01"),
        sa.Column("schema_name", sa.String(64), nullable=True),
        sa.Column("vector_namespace", sa.String(128), nullable=True),
        sa.Column("feature_flags", json_type, nullable=False, server_default=json_list_default),
        sa.Column("allow_group_drilldown", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("status", sa.String(32), nullable=False, server_default="ACTIVE"),
        sa.Column("quotas", json_type, nullable=False, server_default=json_obj_default),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_iam_tenants_root_path", "iam_tenants", ["root_tenant_id", "path"])
    if is_pg:
        op.execute(
            "CREATE INDEX ix_iam_tenants_path_ltree_gist "
            "ON iam_tenants USING GIST (text2ltree(path::text))"
        )

    # 2. iam_departments
    op.create_table(
        "iam_departments",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column(
            "tenant_id",
            sa.String(36),
            sa.ForeignKey("iam_tenants.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("root_tenant_id", sa.String(36), nullable=False),
        sa.Column("code", sa.String(64), nullable=False),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column(
            "parent_id",
            sa.String(36),
            sa.ForeignKey("iam_departments.id", ondelete="RESTRICT"),
            nullable=True,
        ),
        sa.Column("dept_path", sa.String(512), nullable=False),
        sa.Column("depth", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("status", sa.String(32), nullable=False, server_default="ACTIVE"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("tenant_id", "code", name="uq_iam_departments_tenant_code"),
    )
    op.create_index(
        "ix_iam_departments_tenant_path", "iam_departments", ["tenant_id", "dept_path"]
    )
    if is_pg:
        op.execute(
            "CREATE INDEX ix_iam_departments_dept_path_ltree_gist "
            "ON iam_departments USING GIST (text2ltree(dept_path::text))"
        )

    # 3. iam_site_grids
    op.create_table(
        "iam_site_grids",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column(
            "tenant_id",
            sa.String(36),
            sa.ForeignKey("iam_tenants.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("root_tenant_id", sa.String(36), nullable=False),
        sa.Column("code", sa.String(64), nullable=False),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column(
            "parent_id",
            sa.String(36),
            sa.ForeignKey("iam_site_grids.id", ondelete="RESTRICT"),
            nullable=True,
        ),
        sa.Column("site_path", sa.String(512), nullable=False),
        sa.Column("depth", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("risk_grade", sa.String(32), nullable=False, server_default="LOW"),
        sa.Column("geo_fence", json_type, nullable=True),
        sa.Column("status", sa.String(32), nullable=False, server_default="ACTIVE"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("tenant_id", "code", name="uq_iam_site_grids_tenant_code"),
    )
    op.create_index("ix_iam_site_grids_tenant_path", "iam_site_grids", ["tenant_id", "site_path"])
    if is_pg:
        op.execute(
            "CREATE INDEX ix_iam_site_grids_site_path_ltree_gist "
            "ON iam_site_grids USING GIST (text2ltree(site_path::text))"
        )

    # 4. iam_users
    op.create_table(
        "iam_users",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column(
            "tenant_id",
            sa.String(36),
            sa.ForeignKey("iam_tenants.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("root_tenant_id", sa.String(36), nullable=False),
        sa.Column(
            "dept_id",
            sa.String(36),
            sa.ForeignKey("iam_departments.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("extra_dept_ids", json_type, nullable=False, server_default=json_list_default),
        sa.Column("site_ids", json_type, nullable=False, server_default=json_list_default),
        sa.Column("username", sa.String(128), nullable=False),
        sa.Column("display_name", sa.String(200), nullable=False),
        sa.Column("email_enc", sa.Text(), nullable=True),
        sa.Column("email_hash", sa.String(128), nullable=True),
        sa.Column("phone_enc", sa.Text(), nullable=True),
        sa.Column("phone_hash", sa.String(128), nullable=True),
        sa.Column("password_hash", sa.String(256), nullable=True),
        sa.Column("user_type", sa.String(32), nullable=False, server_default="INTERNAL"),
        sa.Column("contractor_valid_until", sa.DateTime(timezone=True), nullable=True),
        sa.Column("safety_exam_passed", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("mfa_secret_enc", sa.Text(), nullable=True),
        sa.Column("mfa_enabled", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("abac_certs", json_type, nullable=False, server_default=json_obj_default),
        sa.Column("oidc_provider", sa.String(64), nullable=True),
        sa.Column("oidc_sub", sa.String(256), nullable=True),
        sa.Column("status", sa.String(32), nullable=False, server_default="ACTIVE"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("root_tenant_id", "username", name="uq_iam_users_root_username"),
    )
    op.create_index("ix_iam_users_tenant_status", "iam_users", ["tenant_id", "status"])
    op.create_index("ix_iam_users_email_hash", "iam_users", ["email_hash"])
    op.create_index("ix_iam_users_phone_hash", "iam_users", ["phone_hash"])

    # 5. iam_permissions
    op.create_table(
        "iam_permissions",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("code", sa.String(128), nullable=False, unique=True),
        sa.Column("service_name", sa.String(64), nullable=False),
        sa.Column("perm_type", sa.String(32), nullable=False, server_default="API"),
        sa.Column("risk_tier", sa.String(32), nullable=False, server_default="L0_READ"),
        sa.Column("package_feature_key", sa.String(64), nullable=True),
        sa.Column("description", sa.Text(), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )

    # 6. iam_roles
    op.create_table(
        "iam_roles",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column(
            "tenant_id",
            sa.String(36),
            sa.ForeignKey("iam_tenants.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("root_tenant_id", sa.String(36), nullable=False),
        sa.Column("code", sa.String(64), nullable=False),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("is_template", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("source_template_id", sa.String(36), nullable=True),
        sa.Column("field_mask_policy", json_type, nullable=False, server_default=json_obj_default),
        sa.Column("is_system", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("description", sa.Text(), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("tenant_id", "code", name="uq_iam_roles_tenant_code"),
    )

    # 7. iam_role_permissions
    op.create_table(
        "iam_role_permissions",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column(
            "role_id",
            sa.String(36),
            sa.ForeignKey("iam_roles.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "permission_id",
            sa.String(36),
            sa.ForeignKey("iam_permissions.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.UniqueConstraint("role_id", "permission_id", name="uq_iam_role_permissions"),
    )

    # 8. iam_role_data_scopes
    op.create_table(
        "iam_role_data_scopes",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column(
            "role_id",
            sa.String(36),
            sa.ForeignKey("iam_roles.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("module_key", sa.String(64), nullable=False, server_default="hazard"),
        sa.Column("scope_type", sa.String(32), nullable=False, server_default="SELF"),
        sa.Column("custom_tenant_ids", json_type, nullable=False, server_default=json_list_default),
        sa.Column("custom_dept_ids", json_type, nullable=False, server_default=json_list_default),
        sa.Column("custom_site_ids", json_type, nullable=False, server_default=json_list_default),
        sa.Column("abac_expr", json_type, nullable=True),
        sa.UniqueConstraint("role_id", "module_key", name="uq_iam_role_data_scopes_module"),
    )

    # 9. iam_user_roles
    op.create_table(
        "iam_user_roles",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column(
            "user_id",
            sa.String(36),
            sa.ForeignKey("iam_users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "role_id",
            sa.String(36),
            sa.ForeignKey("iam_roles.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "tenant_id",
            sa.String(36),
            sa.ForeignKey("iam_tenants.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("granted_scope_path", sa.String(512), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("granted_by", sa.String(36), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("user_id", "role_id", "tenant_id", name="uq_iam_user_roles"),
    )
    op.create_index("ix_iam_user_roles_user_path", "iam_user_roles", ["user_id", "granted_scope_path"])
    if is_pg:
        op.execute(
            "CREATE INDEX ix_iam_user_roles_scope_ltree_gist "
            "ON iam_user_roles USING GIST (text2ltree(granted_scope_path::text))"
        )

    # 10. iam_sod_rules
    op.create_table(
        "iam_sod_rules",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("root_tenant_id", sa.String(36), nullable=False),
        sa.Column("code", sa.String(64), nullable=False),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("rule_type", sa.String(32), nullable=False),
        sa.Column("conflict_items", json_type, nullable=False, server_default=json_list_default),
        sa.Column("enforcement_mode", sa.String(32), nullable=False, server_default="BLOCK"),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("root_tenant_id", "code", name="uq_iam_sod_rules_root_code"),
    )

    # 11. iam_delegations
    op.create_table(
        "iam_delegations",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("root_tenant_id", sa.String(36), nullable=False),
        sa.Column(
            "tenant_id",
            sa.String(36),
            sa.ForeignKey("iam_tenants.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "delegator_id",
            sa.String(36),
            sa.ForeignKey("iam_users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "delegatee_id",
            sa.String(36),
            sa.ForeignKey("iam_users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("scope_modules", json_type, nullable=False, server_default=json_list_default),
        sa.Column("required_cert_keys", json_type, nullable=False, server_default=json_list_default),
        sa.Column("require_same_cert", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("valid_from", sa.DateTime(timezone=True), nullable=False),
        sa.Column("valid_until", sa.DateTime(timezone=True), nullable=False),
        sa.Column("status", sa.String(32), nullable=False, server_default="ACTIVE"),
        sa.Column("reason", sa.Text(), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index(
        "ix_iam_delegations_delegatee_status", "iam_delegations", ["delegatee_id", "status"]
    )

    # 12. iam_user_perm_versions
    op.create_table(
        "iam_user_perm_versions",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column(
            "user_id",
            sa.String(36),
            sa.ForeignKey("iam_users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("root_tenant_id", sa.String(36), nullable=False),
        sa.Column("perm_version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("user_id", "root_tenant_id", name="uq_iam_user_perm_version"),
    )

    # 13. iam_refresh_sessions
    op.create_table(
        "iam_refresh_sessions",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column(
            "user_id",
            sa.String(36),
            sa.ForeignKey("iam_users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("root_tenant_id", sa.String(36), nullable=False),
        sa.Column("effective_tenant_id", sa.String(36), nullable=False),
        sa.Column("token_hash", sa.String(128), nullable=False, unique=True),
        sa.Column("family_id", sa.String(36), nullable=False),
        sa.Column("is_revoked", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("mfa_verified_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_iam_refresh_sessions_family", "iam_refresh_sessions", ["family_id"])

    # 14. iam_api_keys
    op.create_table(
        "iam_api_keys",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column(
            "tenant_id",
            sa.String(36),
            sa.ForeignKey("iam_tenants.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("root_tenant_id", sa.String(36), nullable=False),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("key_prefix", sa.String(16), nullable=False),
        sa.Column("key_hash", sa.String(128), nullable=False, unique=True),
        sa.Column("scopes", json_type, nullable=False, server_default=json_list_default),
        sa.Column("actor_type", sa.String(32), nullable=False, server_default="IOT"),
        sa.Column(
            "service_user_id",
            sa.String(36),
            sa.ForeignKey("iam_users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("last_used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )

    # 15. iam_audit_logs (append-only hash-chained ledger)
    op.create_table(
        "iam_audit_logs",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("seq_no", sa.Integer(), nullable=False),
        sa.Column("tenant_id", sa.String(36), nullable=False),
        sa.Column("root_tenant_id", sa.String(36), nullable=False),
        sa.Column("actor_id", sa.String(36), nullable=False),
        sa.Column("actor_type", sa.String(32), nullable=False, server_default="HUMAN"),
        sa.Column("action", sa.String(128), nullable=False),
        sa.Column("resource_type", sa.String(64), nullable=False),
        sa.Column("resource_id", sa.String(64), nullable=False),
        sa.Column("is_cross_tenant", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("target_tenant_id", sa.String(36), nullable=True),
        sa.Column("trace_id", sa.String(64), nullable=True),
        sa.Column("before_snapshot", json_type, nullable=True),
        sa.Column("after_snapshot", json_type, nullable=True),
        sa.Column("prev_hash", sa.String(64), nullable=False),
        sa.Column("entry_hash", sa.String(64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("tenant_id", "seq_no", name="uq_iam_audit_logs_tenant_seq"),
    )
    op.create_index(
        "ix_iam_audit_logs_tenant_created", "iam_audit_logs", ["tenant_id", "created_at"]
    )
    op.create_index("ix_iam_audit_logs_entry_hash", "iam_audit_logs", ["entry_hash"])

    if is_pg:
        # Enforce database-level immutability on iam_audit_logs in PostgreSQL 16
        op.execute(
            """
            CREATE OR REPLACE FUNCTION prevent_iam_audit_log_mutation()
            RETURNS trigger AS $$
            BEGIN
                RAISE EXCEPTION 'iam_audit_logs is append-only; UPDATE and DELETE are prohibited.';
            END;
            $$ LANGUAGE plpgsql
            """
        )
        op.execute(
            """
            CREATE TRIGGER trg_iam_audit_logs_immutable
            BEFORE UPDATE OR DELETE ON iam_audit_logs
            FOR EACH ROW EXECUTE FUNCTION prevent_iam_audit_log_mutation()
            """
        )


def downgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        op.execute("DROP TRIGGER IF EXISTS trg_iam_audit_logs_immutable ON iam_audit_logs;")
        op.execute("DROP FUNCTION IF EXISTS prevent_iam_audit_log_mutation();")

    op.drop_table("iam_audit_logs")
    op.drop_table("iam_api_keys")
    op.drop_table("iam_refresh_sessions")
    op.drop_table("iam_user_perm_versions")
    op.drop_table("iam_delegations")
    op.drop_table("iam_sod_rules")
    op.drop_table("iam_user_roles")
    op.drop_table("iam_role_data_scopes")
    op.drop_table("iam_role_permissions")
    op.drop_table("iam_roles")
    op.drop_table("iam_permissions")
    op.drop_table("iam_users")
    op.drop_table("iam_site_grids")
    op.drop_table("iam_departments")
    op.drop_table("iam_tenants")
