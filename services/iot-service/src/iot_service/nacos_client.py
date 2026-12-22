"""Zero-dependency Nacos registration & heartbeat client for iot-service."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import socket
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

logger = logging.getLogger("iot_service.nacos")

DEFAULT_IOT_CONFIG = """# IoT 物联网微服务 - 默认配置
service:
  name: iot-service
  port: 8002

protocols:
  enabled: ["MQTT", "HTTP", "MODBUS_TCP"]
  default_heartbeat_timeout_seconds: 60

telemetry:
  retention_days: 90
  alarm_push_enabled: true
"""


def _http_call(
    method: str, url: str, data: dict[str, str] | None = None, timeout: float = 5.0
) -> tuple[int, str]:
    encoded = urllib.parse.urlencode(data).encode("utf-8") if data is not None else None
    headers = {"Content-Type": "application/x-www-form-urlencoded"} if data is not None else {}
    req = urllib.request.Request(url=url, data=encoded, headers=headers, method=method)
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(req, timeout=timeout) as resp:
            return int(resp.status), resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        return int(exc.code), exc.read().decode("utf-8", errors="replace")


def _resolve_ip() -> str:
    explicit = os.getenv("NACOS_SERVICE_IP")
    if explicit:
        return explicit
    try:
        return socket.gethostbyname(socket.gethostname())
    except Exception:
        return "127.0.0.1"


class IoTNacosClient:
    def __init__(self, server_addr: str, port: int = 8002, group: str = "DEFAULT_GROUP") -> None:
        self.server_addr = server_addr.rstrip("/")
        self.service_name = "iot-service"
        self.port = port
        self.group = group
        self.ip = _resolve_ip()
        self._stop_event: asyncio.Event | None = None
        self._task: asyncio.Task[None] | None = None

    async def _seed_config(self) -> None:
        q = urllib.parse.urlencode({"dataId": "iot-service.yaml", "group": self.group})
        st, _ = await asyncio.to_thread(_http_call, "GET", f"{self.server_addr}/nacos/v1/cs/configs?{q}")
        if st == 200:
            return
        await asyncio.to_thread(
            _http_call,
            "POST",
            f"{self.server_addr}/nacos/v1/cs/configs",
            {
                "dataId": "iot-service.yaml",
                "group": self.group,
                "type": "yaml",
                "content": DEFAULT_IOT_CONFIG,
            },
        )

    async def _register(self) -> bool:
        params = {
            "serviceName": self.service_name,
            "ip": self.ip,
            "port": str(self.port),
            "groupName": self.group,
            "ephemeral": "true",
            "healthy": "true",
            "weight": "1.0",
            "metadata": json.dumps({"framework": "fastapi", "module": "iot"}),
        }
        url = f"{self.server_addr}/nacos/v1/ns/instance?{urllib.parse.urlencode(params)}"
        st, _ = await asyncio.to_thread(_http_call, "POST", url)
        return st == 200

    async def _beat(self) -> None:
        beat: dict[str, Any] = {
            "serviceName": self.service_name,
            "ip": self.ip,
            "port": self.port,
            "weight": 1.0,
            "scheduled": True,
        }
        params = {
            "serviceName": self.service_name,
            "groupName": self.group,
            "ip": self.ip,
            "port": str(self.port),
            "beat": json.dumps(beat),
        }
        url = f"{self.server_addr}/nacos/v1/ns/instance/beat?{urllib.parse.urlencode(params)}"
        await asyncio.to_thread(_http_call, "PUT", url)

    async def _loop(self) -> None:
        assert self._stop_event is not None
        ready = False
        while not self._stop_event.is_set():
            try:
                if not ready:
                    await self._seed_config()
                    ready = await self._register()
                else:
                    await self._beat()
            except Exception as exc:
                logger.warning("Nacos sync error: %s", exc)
                ready = False
            try:
                await asyncio.wait_for(self._stop_event.wait(), timeout=10.0)
            except TimeoutError:
                continue

    def start(self) -> None:
        self._stop_event = asyncio.Event()
        self._task = asyncio.create_task(self._loop(), name="iot-nacos-heartbeat")

    async def stop(self) -> None:
        if self._stop_event is not None:
            self._stop_event.set()
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except (asyncio.CancelledError, Exception):
                pass
