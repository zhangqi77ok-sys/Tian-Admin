"""Multi-tenant 100 tenants x 100 devices (10,000 devices) x 1000-concurrency x 60s IoT load test."""

from __future__ import annotations

import asyncio
import json
import os
import random
import statistics
import time
from collections import Counter
from typing import Any

import httpx

BASE_URL = os.getenv("IOT_BASE_URL", "http://iot-service:8002")
PLUGIN_CODE = "complex-industrial-gw"
TENANT_COUNT = 100
DEVICES_PER_TENANT = 100
CONCURRENCY = 1000
DURATION_SECONDS = 60


def make_single_payload(device_code: str) -> dict[str, Any]:
    return {
        "frame_type": "SINGLE_DEVICE",
        "device_code": device_code,
        "ts": int(time.time()),
        "telemetry": {
            "env": {
                "temperature": round(random.uniform(22.0, 48.0), 2),
                "humidity": round(random.uniform(35.0, 82.0), 2),
                "pressure_kpa": 101.3,
            },
            "power": {
                "voltage": round(random.uniform(215.0, 232.0), 2),
                "current": round(random.uniform(4.0, 18.0), 2),
            },
            "vibration_axes": [
                round(random.uniform(0.1, 2.5), 2),
                round(random.uniform(0.1, 2.5), 2),
                round(random.uniform(0.1, 2.5), 2),
            ],
        },
    }


def make_batch_payload(tenant_id: str, device_codes: list[str]) -> dict[str, Any]:
    return {
        "frame_type": "GATEWAY_BATCH",
        "gateway_id": f"GW-{tenant_id}",
        "batch_ts": int(time.time()),
        "devices": [
            {
                "sn": code,
                "status_hex": random.choice(["0x01", "0x03", "0x05"]),
                "registers": {
                    "temp_x10": random.randint(220, 480),
                    "hum_x10": random.randint(350, 820),
                    "volt_mv": random.randint(215000, 232000),
                },
                "vibration": {
                    "x": round(random.uniform(0.1, 2.5), 2),
                    "y": round(random.uniform(0.1, 2.5), 2),
                    "z": round(random.uniform(0.1, 2.5), 2),
                },
                "samples": [round(random.uniform(25.0, 45.0), 1) for _ in range(3)],
            }
            for code in device_codes
        ],
    }


async def main() -> None:
    tenants = [f"MT-T{t:03d}" for t in range(1, TENANT_COUNT + 1)]
    tenant_devices = {
        tid: [f"{tid}-D{d:03d}" for d in range(1, DEVICES_PER_TENANT + 1)]
        for tid in tenants
    }

    limits = httpx.Limits(max_connections=CONCURRENCY + 100, max_keepalive_connections=CONCURRENCY)
    timeout = httpx.Timeout(30.0, connect=10.0)

    async with httpx.AsyncClient(limits=limits, timeout=timeout, trust_env=False) as client:
        # 1. Measure list-devices query latency at 10,000-device scale (unpaginated read test!)
        t_list = time.perf_counter()
        list_resp = await client.get(f"{BASE_URL}/api/v1/iot/devices")
        list_ms = round((time.perf_counter() - t_list) * 1000.0, 2)
        list_body = list_resp.json() if list_resp.status_code == 200 else {}
        list_rows = list_body.get("items", list_body) if isinstance(list_body, dict) else list_body
        list_count = len(list_rows) if list_resp.status_code == 200 else -1
        print(f"[READ-PROBE] GET /api/v1/iot/devices -> {list_resp.status_code}, rows={list_count}, latency={list_ms}ms")

        # 2. Warm metadata cache with 10,000 devices
        t_warm = time.perf_counter()
        warm = await client.post(
            f"{BASE_URL}/api/v1/iot/plugins/{PLUGIN_CODE}/ingest",
            json=make_single_payload(tenant_devices["MT-T001"][0]),
        )
        warm_ms = round((time.perf_counter() - t_warm) * 1000.0, 2)
        print(f"[WARM-CACHE] First ingest (loads 10,000 devices into TTL cache) -> {warm.status_code}, latency={warm_ms}ms, body={warm.json()}")

        # 3. 1000-concurrency x 60s across 100 tenants x 100 devices
        lat_single: list[float] = []
        lat_batch: list[float] = []
        status_counts: Counter[str] = Counter()
        tenants_hit: set[str] = set()
        devices_hit: set[str] = set()
        total_dev_proc = 0
        total_metrics = 0
        total_alarms = 0

        start_ts = time.perf_counter()
        end_ts = start_ts + DURATION_SECONDS

        async def worker(wid: int) -> None:
            nonlocal total_dev_proc, total_metrics, total_alarms
            is_batch = (wid % 2) == 0
            while time.perf_counter() < end_ts:
                tid = random.choice(tenants)
                devs = tenant_devices[tid]
                if is_batch:
                    picked = random.sample(devs, 5)
                    body = make_batch_payload(tid, picked)
                else:
                    picked = [random.choice(devs)]
                    body = make_single_payload(picked[0])

                t0 = time.perf_counter()
                try:
                    resp = await client.post(
                        f"{BASE_URL}/api/v1/iot/plugins/{PLUGIN_CODE}/ingest",
                        json=body,
                    )
                    dt_ms = (time.perf_counter() - t0) * 1000.0
                    status_counts[str(resp.status_code)] += 1
                    if resp.status_code == 200:
                        data = resp.json()
                        total_dev_proc += int(data.get("devices_processed", 0))
                        total_metrics += int(data.get("metrics_written", 0))
                        total_alarms += int(data.get("alarms", 0))
                        tenants_hit.add(tid)
                        devices_hit.update(picked)
                        if is_batch:
                            lat_batch.append(dt_ms)
                        else:
                            lat_single.append(dt_ms)
                except Exception as exc:
                    status_counts[type(exc).__name__] += 1

        print(f"[LOAD] Running {CONCURRENCY} concurrent workers for {DURATION_SECONDS}s across 100 tenants / 10,000 devices...")
        await asyncio.gather(*(worker(i) for i in range(CONCURRENCY)))
        elapsed = time.perf_counter() - start_ts

        all_lat = lat_single + lat_batch
        total_reqs = sum(status_counts.values())
        ok_reqs = status_counts.get("200", 0)

        def _pct(arr: list[float], p: float) -> float:
            if not arr:
                return 0.0
            s = sorted(arr)
            return round(s[min(len(s) - 1, int(len(s) * p))], 2)

        report = {
            "scale": {"tenants": TENANT_COUNT, "devices_per_tenant": DEVICES_PER_TENANT, "total_devices": TENANT_COUNT * DEVICES_PER_TENANT},
            "list_10k_devices_probe_ms": list_ms,
            "cold_cache_load_10k_devices_ms": warm_ms,
            "concurrency": CONCURRENCY,
            "duration_sec": round(elapsed, 2),
            "total_requests": total_reqs,
            "success_200": ok_reqs,
            "failed_requests": total_reqs - ok_reqs,
            "success_rate_pct": round((ok_reqs / total_reqs * 100.0) if total_reqs else 0.0, 2),
            "distinct_tenants_hit": len(tenants_hit),
            "distinct_devices_hit": len(devices_hit),
            "rps": round(total_reqs / elapsed, 2),
            "devices_per_sec": round(total_dev_proc / elapsed, 2),
            "metrics_written": total_metrics,
            "metrics_per_sec": round(total_metrics / elapsed, 2),
            "alarms_triggered": total_alarms,
            "latency_all_ms": {
                "avg": round(statistics.mean(all_lat), 2) if all_lat else 0.0,
                "p50": _pct(all_lat, 0.50),
                "p90": _pct(all_lat, 0.90),
                "p95": _pct(all_lat, 0.95),
                "p99": _pct(all_lat, 0.99),
                "max": round(max(all_lat), 2) if all_lat else 0.0,
            },
            "latency_single_ms": {"count": len(lat_single), "p50": _pct(lat_single, 0.50), "p95": _pct(lat_single, 0.95), "p99": _pct(lat_single, 0.99)},
            "latency_batch_5dev_ms": {"count": len(lat_batch), "p50": _pct(lat_batch, 0.50), "p95": _pct(lat_batch, 0.95), "p99": _pct(lat_batch, 0.99)},
            "status_breakdown": dict(status_counts),
        }
        print("===MULTITENANT_LOAD_REPORT===")
        print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    asyncio.run(main())
