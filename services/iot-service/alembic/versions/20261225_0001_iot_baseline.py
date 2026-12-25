"""IoT service baseline: pg_trgm GIN indexes & covering telemetry/device B-tree indexes.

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
    op.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm;")
    op.execute(
        """
        CREATE INDEX IF NOT EXISTS ix_iot_telemetry_recorded_id_desc
        ON iot_telemetry (recorded_at DESC, id DESC);
        """
    )
    op.execute(
        """
        CREATE INDEX IF NOT EXISTS ix_iot_telemetry_device_recorded_desc
        ON iot_telemetry (device_id, recorded_at DESC, id DESC);
        """
    )
    op.execute(
        """
        CREATE INDEX IF NOT EXISTS ix_iot_telemetry_metric_recorded_desc
        ON iot_telemetry (metric_key, recorded_at DESC, id DESC);
        """
    )
    op.execute(
        """
        CREATE INDEX IF NOT EXISTS ix_iot_telemetry_alarm_recorded_desc
        ON iot_telemetry (recorded_at DESC, id DESC)
        WHERE is_alarm IS TRUE;
        """
    )
    op.execute(
        """
        CREATE INDEX IF NOT EXISTS ix_iot_telemetry_metric_trgm
        ON iot_telemetry USING gin (metric_key gin_trgm_ops);
        """
    )
    op.execute(
        """
        CREATE INDEX IF NOT EXISTS ix_iot_devices_created_id_desc
        ON iot_devices (created_at DESC, id DESC);
        """
    )
    op.execute(
        """
        CREATE INDEX IF NOT EXISTS ix_iot_devices_online_status
        ON iot_devices (online_status);
        """
    )
    op.execute(
        """
        CREATE INDEX IF NOT EXISTS ix_iot_devices_alarm_active
        ON iot_devices (id)
        WHERE alarm_active IS TRUE;
        """
    )
    op.execute(
        """
        CREATE INDEX IF NOT EXISTS ix_iot_devices_code_trgm
        ON iot_devices USING gin (device_code gin_trgm_ops);
        """
    )
    op.execute(
        """
        CREATE INDEX IF NOT EXISTS ix_iot_devices_name_trgm
        ON iot_devices USING gin (name gin_trgm_ops);
        """
    )
    op.execute(
        """
        CREATE INDEX IF NOT EXISTS ix_iot_devices_location_trgm
        ON iot_devices USING gin (location gin_trgm_ops);
        """
    )
    op.execute("ANALYZE iot_devices;")
    op.execute("ANALYZE iot_telemetry;")


def downgrade() -> None:
    for name in (
        "ix_iot_devices_location_trgm",
        "ix_iot_devices_name_trgm",
        "ix_iot_devices_code_trgm",
        "ix_iot_devices_alarm_active",
        "ix_iot_devices_online_status",
        "ix_iot_devices_created_id_desc",
        "ix_iot_telemetry_metric_trgm",
        "ix_iot_telemetry_alarm_recorded_desc",
        "ix_iot_telemetry_metric_recorded_desc",
        "ix_iot_telemetry_device_recorded_desc",
        "ix_iot_telemetry_recorded_id_desc",
    ):
        op.execute(f"DROP INDEX IF EXISTS {name};")
