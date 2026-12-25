-- 10M+ Scale Monthly Declarative Partitioning & Cold Archival Template for iot_telemetry
-- Run during maintenance window when migrating iot_telemetry beyond 10M rows to partitioned storage.

CREATE TABLE IF NOT EXISTS iot_telemetry_partitioned (
    id VARCHAR(36) NOT NULL,
    device_id VARCHAR(36) NOT NULL,
    metric_key VARCHAR(64) NOT NULL,
    metric_value VARCHAR(128) NOT NULL,
    unit VARCHAR(32),
    is_alarm BOOLEAN NOT NULL DEFAULT FALSE,
    payload_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    recorded_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (recorded_at, id)
) PARTITION BY RANGE (recorded_at);

CREATE INDEX IF NOT EXISTS ix_iot_tele_part_device_time
    ON iot_telemetry_partitioned (device_id, recorded_at DESC, id DESC);
CREATE INDEX IF NOT EXISTS ix_iot_tele_part_metric_time
    ON iot_telemetry_partitioned (metric_key, recorded_at DESC, id DESC);
CREATE INDEX IF NOT EXISTS ix_iot_tele_part_alarm_time
    ON iot_telemetry_partitioned (recorded_at DESC, id DESC) WHERE is_alarm IS TRUE;

-- Auto-create rolling monthly partitions for current + next 3 months
CREATE OR REPLACE FUNCTION ensure_iot_telemetry_partitions(months_ahead INT DEFAULT 3)
RETURNS VOID LANGUAGE plpgsql AS $$
DECLARE
    m INT;
    start_ts TIMESTAMPTZ;
    end_ts TIMESTAMPTZ;
    part_name TEXT;
BEGIN
    FOR m IN 0..months_ahead LOOP
        start_ts := date_trunc('month', now()) + (m || ' month')::interval;
        end_ts := start_ts + interval '1 month';
        part_name := format('iot_telemetry_p_%s', to_char(start_ts, 'YYYY_MM'));
        EXECUTE format(
            'CREATE TABLE IF NOT EXISTS %I PARTITION OF iot_telemetry_partitioned FOR VALUES FROM (%L) TO (%L)',
            part_name, start_ts, end_ts
        );
    END LOOP;
END;
$$;

SELECT ensure_iot_telemetry_partitions(3);
