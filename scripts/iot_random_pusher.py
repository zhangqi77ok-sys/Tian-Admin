"""Docker 定时任务：每 5 分钟从 tian_iot_db 随机选取 10 台设备，经真实 MQTT 协议推送遥测数据。

完全走生产链路：
  iot-simulator -> mosquitto:1883 (tian/{device_code}/telemetry)
                -> iot-service MQTTTelemetryWorker
                -> TSL 告警判断 / 设备影子更新 / ONLINE 在线状态 / PostgreSQL 遥测落库
"""

from __future__ import annotations

import asyncio
import json
import os
import random
import socket
import struct
import time
from datetime import UTC, datetime


def _encode_len(length: int) -> bytes:
    out = bytearray()
    while True:
        byte = length % 128
        length //= 128
        if length > 0:
            byte |= 0x80
        out.append(byte)
        if length == 0:
            break
    return bytes(out)


def _encode_str(s: str) -> bytes:
    b = s.encode("utf-8")
    return struct.pack("!H", len(b)) + b


def _mqtt_publish(
    host: str,
    port: int,
    topic: str,
    payload: bytes,
    *,
    username: str | None = None,
    password: str | None = None,
    client_id: str = "tian-iot-simulator",
) -> None:
    flags = 0x02  # Clean session
    c_payload = _encode_str(client_id)
    if username:
        flags |= 0x80
        c_payload += _encode_str(username)
        if password is not None:
            flags |= 0x40
            c_payload += _encode_str(password)
    var_hdr = _encode_str("MQTT") + bytes([0x04, flags]) + struct.pack("!H", 30)
    connect_pkt = bytes([0x10]) + _encode_len(len(var_hdr + c_payload)) + var_hdr + c_payload
    pub_body = _encode_str(topic) + payload
    pub_pkt = bytes([0x30]) + _encode_len(len(pub_body)) + pub_body

    with socket.create_connection((host, port), timeout=5.0) as sock:
        sock.sendall(connect_pkt)
        connack = sock.recv(4)
        if len(connack) < 4 or connack[3] != 0:
            raise RuntimeError(f"MQTT CONNACK rejected: {connack!r}")
        sock.sendall(pub_pkt)
        sock.sendall(bytes([0xE0, 0x00]))  # DISCONNECT


async def _pick_random_devices(dsn: str, batch_size: int) -> list[str]:
    import asyncpg

    conn = await asyncpg.connect(dsn)
    try:
        rows = await conn.fetch(
            "SELECT device_code FROM iot_devices WHERE is_enabled = true ORDER BY random() LIMIT $1",
            batch_size,
        )
        return [str(r["device_code"]) for r in rows if r["device_code"]]
    finally:
        await conn.close()


def _random_telemetry() -> dict[str, float]:
    # 约 15% 概率模拟高温告警，便于演示实时告警与设备趋势图
    is_hot = random.random() < 0.15
    temp = random.uniform(76.0, 95.0) if is_hot else random.uniform(22.0, 58.0)
    return {
        "temperature": round(temp, 2),
        "humidity": round(random.uniform(35.0, 82.0), 2),
        "power_kw": round(random.uniform(45.0, 220.0), 2),
        "pressure_kpa": round(random.uniform(98.5, 108.5), 2),
    }


def main() -> None:
    raw_dsn = os.getenv("IOT_DATABASE_URL", "postgresql://ehs:ehs_dev_password@postgres:5432/tian_iot_db")
    dsn = raw_dsn.replace("postgresql+asyncpg://", "postgresql://")
    mqtt_host = os.getenv("MQTT_HOST", "mosquitto")
    mqtt_port = int(os.getenv("MQTT_PORT", "1883"))
    mqtt_user = os.getenv("MQTT_USERNAME", "tian_iot")
    mqtt_pass = os.getenv("MQTT_PASSWORD", "tian_iot_mqtt_pass")
    batch_size = max(1, int(os.getenv("SIM_BATCH_SIZE", "10")))
    interval_sec = max(10, int(os.getenv("SIM_INTERVAL_SECONDS", "300")))

    print(
        f"[iot-simulator] 启动：每 {interval_sec}s 随机推送 {batch_size} 台设备至 mqtt://{mqtt_host}:{mqtt_port}",
        flush=True,
    )

    while True:
        ts = datetime.now(UTC).isoformat()
        try:
            codes = asyncio.run(_pick_random_devices(dsn, batch_size))
            if not codes:
                print(f"[iot-simulator] {ts} 未找到可用设备，等待下个周期", flush=True)
            else:
                ok = 0
                for idx, code in enumerate(codes):
                    data = _random_telemetry()
                    topic = f"tian/{code}/telemetry"
                    try:
                        _mqtt_publish(
                            mqtt_host,
                            mqtt_port,
                            topic,
                            json.dumps(data).encode("utf-8"),
                            username=mqtt_user,
                            password=mqtt_pass,
                            client_id=f"tian-sim-{idx}",
                        )
                        ok += 1
                    except Exception as exc:
                        print(f"[iot-simulator] 推送失败 {code}: {exc}", flush=True)
                print(f"[iot-simulator] {ts} 成功推送 {ok}/{len(codes)} 台设备: {codes}", flush=True)
        except Exception as exc:
            print(f"[iot-simulator] {ts} 周期异常: {exc}", flush=True)

        time.sleep(interval_sec)


if __name__ == "__main__":
    main()
