"""Zero-dependency MQTT 3.1.1 subscriber & publisher over stdlib TCP sockets."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import socket
import struct
from collections.abc import Awaitable, Callable
from typing import Any

logger = logging.getLogger("iot_service.mqtt")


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


def _build_connect(
    client_id: str,
    keepalive: int = 30,
    username: str | None = None,
    password: str | None = None,
) -> bytes:
    flags = 0x02  # Clean Session
    payload = _encode_str(client_id)
    if username:
        flags |= 0x80
        payload += _encode_str(username)
        if password is not None:
            flags |= 0x40
            payload += _encode_str(password)
    var_hdr = _encode_str("MQTT") + bytes([0x04, flags]) + struct.pack("!H", keepalive)
    body = var_hdr + payload
    return bytes([0x10]) + _encode_len(len(body)) + body


def _build_subscribe(packet_id: int, topic: str) -> bytes:
    var_hdr = struct.pack("!H", packet_id)
    payload = _encode_str(topic) + bytes([0x00])
    body = var_hdr + payload
    return bytes([0x82]) + _encode_len(len(body)) + body


def _build_publish(topic: str, payload: bytes) -> bytes:
    body = _encode_str(topic) + payload
    return bytes([0x30]) + _encode_len(len(body)) + body


async def _read_remaining_len(reader: asyncio.StreamReader) -> int:
    multiplier = 1
    value = 0
    while True:
        b = (await reader.readexactly(1))[0]
        value += (b & 127) * multiplier
        multiplier *= 128
        if (b & 128) == 0:
            return value


def publish_mqtt_sync(
    host: str,
    port: int,
    topic: str,
    payload: dict[str, Any],
    *,
    username: str | None = None,
    password: str | None = None,
) -> None:
    """Publish a single QoS-0 JSON message using stdlib socket (zero deps)."""
    user = username if username is not None else os.getenv("MQTT_USERNAME") or None
    pwd = password if password is not None else os.getenv("MQTT_PASSWORD") or None
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    with socket.create_connection((host, port), timeout=5) as sock:
        sock.sendall(_build_connect("tian-iot-pub", username=user, password=pwd))
        ack = sock.recv(4)
        if len(ack) < 4 or ack[0] != 0x20 or ack[3] != 0x00:
            raise RuntimeError(f"MQTT CONNACK failed: {ack!r}")
        sock.sendall(_build_publish(topic, data))
        sock.sendall(bytes([0xE0, 0x00]))  # DISCONNECT


class MQTTTelemetryWorker:
    """Async MQTT 3.1.1 subscriber that feeds `tian/+/telemetry` directly into iot-service."""

    def __init__(
        self,
        *,
        host: str,
        port: int,
        topic: str | list[str],
        on_message: Callable[[str, dict[str, Any]], Awaitable[None]],
        username: str | None = None,
        password: str | None = None,
    ) -> None:
        self.host = host
        self.port = port
        self.topics = [topic] if isinstance(topic, str) else list(topic)
        self.on_message = on_message
        self.username = username if username is not None else (os.getenv("MQTT_USERNAME") or None)
        self.password = password if password is not None else (os.getenv("MQTT_PASSWORD") or None)
        self._stop = asyncio.Event()
        self._task: asyncio.Task[None] | None = None
        self.connected = False

    async def _run_once(self) -> None:
        reader, writer = await asyncio.open_connection(self.host, self.port)
        try:
            writer.write(
                _build_connect(
                    "tian-iot-service-sub",
                    keepalive=30,
                    username=self.username,
                    password=self.password,
                )
            )
            await writer.drain()
            hdr = await reader.readexactly(1)
            rlen = await _read_remaining_len(reader)
            connack = await reader.readexactly(rlen)
            if hdr[0] != 0x20 or len(connack) < 2 or connack[1] != 0x00:
                raise RuntimeError(f"Unexpected CONNACK: {hdr!r} {connack!r}")

            for idx, topic in enumerate(self.topics, start=1):
                writer.write(_build_subscribe(idx, topic))
                await writer.drain()
            self.connected = True
            logger.info("MQTT connected to %s:%s, subscribed %s", self.host, self.port, self.topics)

            last_ping = asyncio.get_running_loop().time()
            while not self._stop.is_set():
                now = asyncio.get_running_loop().time()
                if now - last_ping >= 20:
                    writer.write(bytes([0xC0, 0x00]))  # PINGREQ
                    await writer.drain()
                    last_ping = now
                try:
                    pkt_hdr = await asyncio.wait_for(reader.readexactly(1), timeout=2.0)
                except TimeoutError:
                    continue
                rem = await _read_remaining_len(reader)
                body = await reader.readexactly(rem) if rem > 0 else b""
                pkt_type = pkt_hdr[0] >> 4
                if pkt_type == 3:  # PUBLISH
                    topic_len = struct.unpack("!H", body[:2])[0]
                    topic = body[2 : 2 + topic_len].decode("utf-8", errors="replace")
                    pos = 2 + topic_len
                    qos = (pkt_hdr[0] >> 1) & 0x03
                    if qos > 0:
                        pos += 2  # skip packet id
                    raw_payload = body[pos:].decode("utf-8", errors="replace")
                    try:
                        parsed = json.loads(raw_payload)
                        if isinstance(parsed, dict):
                            await self.on_message(topic, parsed)
                    except Exception as exc:
                        logger.warning("MQTT message handling failed on %s: %s", topic, exc)
        finally:
            self.connected = False
            writer.close()
            try:
                await writer.wait_closed()
            except Exception:
                pass

    async def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                await self._run_once()
            except Exception as exc:
                logger.warning("MQTT disconnected (%s), retrying in 3s...", exc)
            try:
                await asyncio.wait_for(self._stop.wait(), timeout=3.0)
            except TimeoutError:
                continue

    def start(self) -> None:
        self._stop.clear()
        self._task = asyncio.create_task(self._loop(), name="iot-mqtt-worker")

    async def stop(self) -> None:
        self._stop.set()
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except (asyncio.CancelledError, Exception):
                pass
