"""Complex IoT Protocol Plugin uploader + 1000-concurrency x 60s load test against live iot-service."""

from __future__ import annotations

import asyncio
import io
import json
import os
import random
import statistics
import time
import zipfile
from collections import Counter
from typing import Any

import httpx

BASE_URL = os.getenv("IOT_BASE_URL", "http://127.0.0.1:8002")
PLUGIN_CODE = "complex-industrial-gw"
CONCURRENCY = 1000
DURATION_SECONDS = 60
DEVICE_COUNT = 50


def build_complex_plugin_zip() -> bytes:
    """Build a complex industrial protocol plugin supporting BOTH single-device & multi-device batch JSON."""
    manifest = {
        "plugin_code": PLUGIN_CODE,
        "name": "复杂工业多协议网关驱动（单设备+多设备批量）",
        "version": "1.0.0",
        "protocol": "MQTT",
        "entry_point": "driver:ComplexIndustrialDriver",
        "description": "同时支持单设备嵌套 JSON 与网关多设备批量 JSON，含寄存器缩放、RMS 振动计算与位掩码解码。",
        "config_schema": {
            "type": "object",
            "properties": {
                "scale_factor": {"type": "number", "default": 10.0},
                "max_batch_size": {"type": "integer", "default": 50},
            },
        },
    }
    driver_code = '''"""Complex industrial protocol driver supporting single-device and multi-device batch JSON."""

from __future__ import annotations

import math
from typing import Any


class ComplexIndustrialDriver:
    def _decode_single(self, raw: dict[str, Any]) -> dict[str, Any]:
        code = str(raw.get("device_code") or raw.get("sn") or "").strip()
        tel = raw.get("telemetry") or {}
        env = tel.get("env") or {}
        pwr = tel.get("power") or {}
        axes = tel.get("vibration_axes") or [0.0, 0.0, 0.0]
        vib_rms = round(math.sqrt(sum(float(a) ** 2 for a in axes)), 3)
        volt = float(pwr.get("voltage", 0.0))
        curr = float(pwr.get("current", 0.0))
        return {
            "device_code": code,
            "properties": {
                "temperature": round(float(env.get("temperature", 0.0)), 2),
                "humidity": round(float(env.get("humidity", 0.0)), 2),
                "voltage": round(volt, 2),
                "power_w": round(volt * curr, 2),
                "vibration_rms": vib_rms,
            },
        }

    def _decode_batch_item(self, item: dict[str, Any]) -> dict[str, Any]:
        code = str(item.get("sn") or item.get("device_code") or "").strip()
        regs = item.get("registers") or {}
        vib = item.get("vibration") or {}
        samples = item.get("samples") or []
        status_bits = int(str(item.get("status_hex", "0x0")), 16)
        temp = round(float(regs.get("temp_x10", 0)) / 10.0, 2)
        hum = round(float(regs.get("hum_x10", 0)) / 10.0, 2)
        volt = round(float(regs.get("volt_mv", 0)) / 1000.0, 2)
        vx, vy, vz = float(vib.get("x", 0.0)), float(vib.get("y", 0.0)), float(vib.get("z", 0.0))
        vib_rms = round(math.sqrt(vx * vx + vy * vy + vz * vz), 3)
        sample_avg = round(sum(float(s) for s in samples) / len(samples), 2) if samples else temp
        return {
            "device_code": code,
            "properties": {
                "temperature": temp,
                "humidity": hum,
                "voltage": volt,
                "vibration_rms": vib_rms,
                "sample_avg": sample_avg,
                "fault_flag": int((status_bits & 0x04) != 0),
            },
        }

    def decode(self, raw_payload: dict[str, Any]) -> dict[str, Any] | list[dict[str, Any]]:
        if raw_payload.get("frame_type") == "GATEWAY_BATCH" or isinstance(raw_payload.get("devices"), list):
            return [self._decode_batch_item(d) for d in raw_payload.get("devices") or [] if isinstance(d, dict)]
        return self._decode_single(raw_payload)
'''
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2))
        zf.writestr("driver.py", driver_code)
    return buf.getvalue()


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


def make_batch_payload(device_codes: list[str]) -> dict[str, Any]:
    return {
        "frame_type": "GATEWAY_BATCH",
        "gateway_id": "GW-STRESS-01",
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


async def setup_plugin_and_devices(client: httpx.AsyncClient) -> list[str]:
    zip_bytes = build_complex_plugin_zip()
    up = await client.post(
        f"{BASE_URL}/api/v1/iot/plugins/upload",
        files={"file": (f"{PLUGIN_CODE}-1.0.0.zip", zip_bytes, "application/zip")},
    )
    up.raise_for_status()
    plugin_id = up.json()["id"]
    print(f"[SETUP] Uploaded complex plugin: {PLUGIN_CODE} (id={plugin_id})")

    prod_resp = await client.post(
        f"{BASE_URL}/api/v1/iot/products",
        json={
            "product_code": "PROD-COMPLEX-GW",
            "name": "复杂工业多通道采集终端",
            "category": "GATEWAY",
            "plugin_id": plugin_id,
            "tsl_schema": {
                "properties": [
                    {"code": "temperature", "name": "温度", "data_type": "float", "unit": "°C", "min": -10, "max": 42},
                    {"code": "humidity", "name": "湿度", "data_type": "float", "unit": "%", "min": 10, "max": 85},
                    {"code": "voltage", "name": "电压", "data_type": "float", "unit": "V", "min": 200, "max": 240},
                    {"code": "vibration_rms", "name": "综合振动", "data_type": "float", "unit": "mm/s", "max": 3.5},
                ],
                "events": [
                    {
                        "code": "high_temp_alarm",
                        "name": "高温越限告警",
                        "level": "WARN",
                        "output_params": [
                            {"code": "current_temp", "name": "当前温度", "data_type": "float", "unit": "°C"}
                        ],
                    }
                ],
                "services": [
                    {
                        "code": "set_interval",
                        "name": "设置上报周期",
                        "call_type": "sync",
                        "input_params": [
                            {
                                "code": "seconds",
                                "name": "周期(秒)",
                                "data_type": "int",
                                "unit": "s",
                                "required": True,
                            }
                        ],
                        "output_params": [{"code": "ok", "name": "是否成功", "data_type": "bool"}],
                    },
                    {"code": "reboot", "name": "远程重启", "call_type": "async", "input_params": [], "output_params": []},
                ],
            },
        },
    )
    if prod_resp.status_code == 201:
        product_id = prod_resp.json()["id"]
    else:
        prod_body = (await client.get(f"{BASE_URL}/api/v1/iot/products")).json()
        prods = prod_body.get("items", prod_body) if isinstance(prod_body, dict) else prod_body
        product_id = next(p["id"] for p in prods if p["product_code"] == "PROD-COMPLEX-GW")

    codes = [f"STRESS-DEV-{i:03d}" for i in range(1, DEVICE_COUNT + 1)]
    for code in codes:
        await client.post(
            f"{BASE_URL}/api/v1/iot/devices",
            json={
                "product_id": product_id,
                "device_code": code,
                "name": f"压测工业设备-{code}",
                "category": "SENSOR",
                "protocol": "MQTT",
                "location": "压测车间A区",
            },
        )
    print(f"[SETUP] Ensured {len(codes)} stress devices ready.")
    return codes


async def run_load_test() -> None:
    limits = httpx.Limits(max_connections=CONCURRENCY + 100, max_keepalive_connections=CONCURRENCY)
    timeout = httpx.Timeout(15.0, connect=5.0)

    async with httpx.AsyncClient(limits=limits, timeout=timeout, trust_env=False) as client:
        codes = await setup_plugin_and_devices(client)

        # Quick functional smoke check on BOTH formats before load test
        s_resp = await client.post(
            f"{BASE_URL}/api/v1/iot/plugins/{PLUGIN_CODE}/ingest",
            json=make_single_payload(codes[0]),
        )
        b_resp = await client.post(
            f"{BASE_URL}/api/v1/iot/plugins/{PLUGIN_CODE}/ingest",
            json=make_batch_payload(codes[:5]),
        )
        print(f"[SMOKE] Single-device JSON -> {s_resp.status_code}: {s_resp.json()}")
        print(f"[SMOKE] Multi-device  JSON -> {b_resp.status_code}: {b_resp.json()}")

        latencies_single: list[float] = []
        latencies_batch: list[float] = []
        status_counts: Counter[str] = Counter()
        total_devices_processed = 0
        total_metrics_written = 0
        total_alarms = 0

        start_ts = time.perf_counter()
        end_ts = start_ts + DURATION_SECONDS

        async def worker(worker_id: int) -> None:
            nonlocal total_devices_processed, total_metrics_written, total_alarms
            is_batch = (worker_id % 2) == 0
            while time.perf_counter() < end_ts:
                if is_batch:
                    picked = random.sample(codes, 5)
                    body = make_batch_payload(picked)
                else:
                    body = make_single_payload(random.choice(codes))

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
                        total_devices_processed += int(data.get("devices_processed", 0))
                        total_metrics_written += int(data.get("metrics_written", 0))
                        total_alarms += int(data.get("alarms", 0))
                        if is_batch:
                            latencies_batch.append(dt_ms)
                        else:
                            latencies_single.append(dt_ms)
                except Exception as exc:
                    status_counts[type(exc).__name__] += 1

        print(f"[LOAD] Starting {CONCURRENCY} concurrent workers for {DURATION_SECONDS}s (50% single / 50% 5-device batch)...")
        await asyncio.gather(*(worker(i) for i in range(CONCURRENCY)))
        elapsed = time.perf_counter() - start_ts

        all_lat = latencies_single + latencies_batch
        total_reqs = sum(status_counts.values())
        ok_reqs = status_counts.get("200", 0)
        err_reqs = total_reqs - ok_reqs

        def _pct(arr: list[float], p: float) -> float:
            if not arr:
                return 0.0
            s = sorted(arr)
            idx = min(len(s) - 1, int(len(s) * p))
            return round(s[idx], 2)

        report = {
            "concurrency": CONCURRENCY,
            "duration_sec": round(elapsed, 2),
            "total_requests": total_reqs,
            "success_200": ok_reqs,
            "failed_requests": err_reqs,
            "success_rate_pct": round((ok_reqs / total_reqs * 100.0) if total_reqs else 0.0, 2),
            "rps": round(total_reqs / elapsed, 2),
            "ok_rps": round(ok_reqs / elapsed, 2),
            "devices_per_sec": round(total_devices_processed / elapsed, 2),
            "metrics_written_total": total_metrics_written,
            "metrics_per_sec": round(total_metrics_written / elapsed, 2),
            "alarms_triggered": total_alarms,
            "latency_all_ms": {
                "avg": round(statistics.mean(all_lat), 2) if all_lat else 0.0,
                "p50": _pct(all_lat, 0.50),
                "p90": _pct(all_lat, 0.90),
                "p95": _pct(all_lat, 0.95),
                "p99": _pct(all_lat, 0.99),
                "max": round(max(all_lat), 2) if all_lat else 0.0,
            },
            "latency_single_ms": {
                "count": len(latencies_single),
                "p50": _pct(latencies_single, 0.50),
                "p95": _pct(latencies_single, 0.95),
                "p99": _pct(latencies_single, 0.99),
            },
            "latency_batch_5dev_ms": {
                "count": len(latencies_batch),
                "p50": _pct(latencies_batch, 0.50),
                "p95": _pct(latencies_batch, 0.95),
                "p99": _pct(latencies_batch, 0.99),
            },
            "status_breakdown": dict(status_counts),
        }
        print("===LOAD_TEST_REPORT_JSON===")
        print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    asyncio.run(run_load_test())
