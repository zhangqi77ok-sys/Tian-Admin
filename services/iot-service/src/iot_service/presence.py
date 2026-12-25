"""Protocol-aware device presence policies and timeout evaluation."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

DEFAULT_POLICIES: dict[str, dict[str, Any]] = {
    "MQTT": {
        "mode": "SESSION",
        "timeout_sec": 90,
        "miss_threshold": 3,
        "supports_lwt": True,
    },
    "HTTP": {
        "mode": "HEARTBEAT",
        "timeout_sec": 900,
        "miss_threshold": 3,
        "supports_lwt": False,
    },
    "MODBUS_TCP": {
        "mode": "POLL",
        "timeout_sec": 45,
        "miss_threshold": 3,
        "supports_lwt": False,
    },
}


def default_presence_policy(protocol: str | None) -> dict[str, Any]:
    key = (protocol or "MQTT").upper()
    policy = dict(DEFAULT_POLICIES.get(key) or DEFAULT_POLICIES["MQTT"])
    if key == "GATEWAY":
        policy["mode"] = "GATEWAY"
    return policy


def resolve_presence_policy(
    *,
    protocol: str | None,
    plugin_policy: dict[str, Any] | None,
    product_timeout_sec: int | None = None,
    product_interval_sec: int | None = None,
    category: str | None = None,
    gateway_code: str | None = None,
) -> dict[str, Any]:
    policy = default_presence_policy(protocol)
    if plugin_policy:
        policy.update({k: v for k, v in plugin_policy.items() if v is not None})
    if product_interval_sec and product_interval_sec > 0 and not product_timeout_sec:
        multiplier = 3 if policy["mode"] in {"HEARTBEAT", "POLL", "GATEWAY_CHILD"} else 2
        policy["timeout_sec"] = int(product_interval_sec) * multiplier
    if product_timeout_sec and product_timeout_sec > 0:
        policy["timeout_sec"] = int(product_timeout_sec)
    if gateway_code:
        policy["mode"] = "GATEWAY_CHILD"
    elif (category or "").upper() == "GATEWAY":
        policy["mode"] = "GATEWAY"
    return policy


def is_timed_out(last_seen_at: datetime | None, timeout_sec: int, now: datetime | None = None) -> bool:
    if last_seen_at is None:
        return True
    current = now or datetime.now(UTC)
    seen = last_seen_at if last_seen_at.tzinfo else last_seen_at.replace(tzinfo=UTC)
    return current - seen > timedelta(seconds=max(timeout_sec, 1))
