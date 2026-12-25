"""IoT service baseline & composite telemetry indexes.

Revision ID: 20261225_0001
Revises:
Create Date: 2026-12-25
"""

from __future__ import annotations

from alembic import op

revision = "20261225_0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Ensure high-frequency telemetry queries stay fast on 100k+ ~ 10M+ rows
    op.execute(
        """
        CREATE INDEX IF NOT EXISTS ix_iot_telemetry_device_ts
        ON iot_telemetry_logs (device_id, ts DESC);
        """
    )
    op.execute(
        """
        CREATE INDEX IF NOT EXISTS ix_iot_telemetry_metric_ts
        ON iot_telemetry_logs (metric_key, ts DESC);
        """
    )
    op.execute(
        """
        CREATE INDEX IF NOT EXISTS ix_iot_telemetry_alarm_ts
        ON iot_telemetry_logs (is_alarm, ts DESC)
        WHERE is_alarm = TRUE;
        """
    )


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS ix_iot_telemetry_alarm_ts;")
    op.execute("DROP INDEX IF EXISTS ix_iot_telemetry_metric_ts;")
    op.execute("DROP INDEX IF EXISTS ix_iot_telemetry_device_ts;")
