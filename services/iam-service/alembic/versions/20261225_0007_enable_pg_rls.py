"""Enable PostgreSQL Row-Level Security (RLS) on core multi-tenant business tables.

Revision ID: 20261225_0007
Revises: 20261222_0006
Create Date: 2026-12-25 23:45:00+00:00
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "20261225_0007"
down_revision: str | None = "20261222_0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

RLS_TABLES = (
    "sys_form_definitions",
    "sys_form_records",
    "wf_definitions",
    "wf_instances",
    "wf_tasks",
    "iam_stored_files",
    "iam_audit_logs",
    "iam_data_deny_rules",
)


def upgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return
    for table in RLS_TABLES:
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY;")
        op.execute(f"DROP POLICY IF EXISTS p_tenant_isolation ON {table};")
        op.execute(
            f"""
            CREATE POLICY p_tenant_isolation ON {table}
            USING (
                coalesce(current_setting('app.system_bypass', true), 'true') = 'true'
                OR coalesce(current_setting('app.allow_subtree_read', true), 'false') = 'true'
                OR root_tenant_id IS NULL
                OR root_tenant_id = current_setting('app.current_root_tenant_id', true)
            )
            WITH CHECK (
                coalesce(current_setting('app.system_bypass', true), 'true') = 'true'
                OR coalesce(current_setting('app.allow_subtree_read', true), 'false') = 'true'
                OR root_tenant_id IS NULL
                OR root_tenant_id = current_setting('app.current_root_tenant_id', true)
            );
            """
        )


def downgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return
    for table in RLS_TABLES:
        op.execute(f"DROP POLICY IF EXISTS p_tenant_isolation ON {table};")
        op.execute(f"ALTER TABLE {table} DISABLE ROW LEVEL SECURITY;")
