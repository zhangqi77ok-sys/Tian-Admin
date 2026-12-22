"""Zero-dependency Nacos 2.x client for default config seeding, registration & heartbeat."""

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

logger = logging.getLogger("iam_service.nacos")

DEFAULT_NACOS_CONFIGS: list[tuple[str, str, str]] = [
    (
        "platform-common.yaml",
        "yaml",
        """# 企业多租户管理平台 - 全局公共默认配置
platform:
  name: 企业多租户管理平台
  env: dev
  timezone: Asia/Shanghai
  default_locale: zh-CN

security:
  jwt_access_expire_minutes: 30
  jwt_refresh_expire_days: 7
  password_min_length: 8
  audit_hash_chain_enabled: true
  explicit_deny_override_enabled: true

storage:
  default_provider: RUSTFS
  max_upload_size_mb: 20
  historical_channel_protect: true
  proxy_url_prefix: /iam-api/api/v1/files

observability:
  w3c_traceparent_enabled: true
  trace_sample_rate: 1.0
  slow_sql_threshold_ms: 200
""",
    ),
    (
        "iam-service.yaml",
        "yaml",
        """# IAM 核心控制面服务 - 默认配置
service:
  name: iam-service
  port: 8001
  workers: 1

auth:
  unique_global_username: true
  platform_super_admin_tenant_no: 1
  allow_cross_tenant_switch_for_admin: true

rbac:
  enable_tenant_menu_ceiling: true
  enable_role_position_user_deny_rules: true
  perm_version_cache_ttl_seconds: 300

cache:
  menu_refresh_throttle_seconds: 15
  dict_cache_ttl_seconds: 600
""",
    ),
    (
        "apisix-routes.yaml",
        "yaml",
        """# Apache APISIX 网关路由与多租户治理参考配置
gateway:
  name: apisix-gateway
  service_discovery: nacos
  upstream_service: iam-service

routes:
  - id: iam-api-route
    uri: /iam-api/*
    upstream:
      type: roundrobin
      discovery_type: nacos
      service_name: iam-service
      group_name: DEFAULT_GROUP
    plugins:
      proxy-rewrite:
        regex_uri: ["^/iam-api/(.*)", "/$1"]
      limit-count:
        count: 300
        time_window: 60
        key_type: var
        key: remote_addr
        rejected_code: 429
""",
    ),
]


def _http_call(
    method: str,
    url: str,
    data: dict[str, str] | None = None,
    timeout: float = 5.0,
) -> tuple[int, str]:
    encoded: bytes | None = None
    headers: dict[str, str] = {}
    if data is not None:
        encoded = urllib.parse.urlencode(data).encode("utf-8")
        headers["Content-Type"] = "application/x-www-form-urlencoded"
    req = urllib.request.Request(url=url, data=encoded, headers=headers, method=method)
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(req, timeout=timeout) as resp:
            return int(resp.status), resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        return int(exc.code), exc.read().decode("utf-8", errors="replace")


def _resolve_service_ip() -> str:
    explicit = os.getenv("NACOS_SERVICE_IP")
    if explicit:
        return explicit
    try:
        return socket.gethostbyname(socket.gethostname())
    except Exception:
        return "127.0.0.1"


class NacosBootstrapClient:
    """Seeds default configs, registers iam-service instance, and keeps heartbeat alive."""

    def __init__(
        self,
        *,
        server_addr: str,
        service_name: str = "iam-service",
        port: int = 8001,
        group: str = "DEFAULT_GROUP",
        namespace: str = "",
    ) -> None:
        self.server_addr = server_addr.rstrip("/")
        self.service_name = service_name
        self.port = port
        self.group = group
        self.namespace = namespace
        self.ip = _resolve_service_ip()
        self._stop_event: asyncio.Event | None = None
        self._beat_task: asyncio.Task[None] | None = None

    async def seed_default_configs(self) -> int:
        seeded = 0
        for data_id, cfg_type, content in DEFAULT_NACOS_CONFIGS:
            query: dict[str, str] = {"dataId": data_id, "group": self.group}
            if self.namespace and self.namespace != "public":
                query["tenant"] = self.namespace
            check_url = f"{self.server_addr}/nacos/v1/cs/configs?{urllib.parse.urlencode(query)}"
            status, _ = await asyncio.to_thread(_http_call, "GET", check_url)
            if status == 200:
                continue
            payload: dict[str, str] = {
                "dataId": data_id,
                "group": self.group,
                "type": cfg_type,
                "content": content,
            }
            if self.namespace and self.namespace != "public":
                payload["tenant"] = self.namespace
            pub_url = f"{self.server_addr}/nacos/v1/cs/configs"
            pst, body = await asyncio.to_thread(_http_call, "POST", pub_url, payload)
            if pst == 200 and body.strip().lower() == "true":
                seeded += 1
                logger.info("Seeded Nacos default config: %s (%s)", data_id, self.group)
            else:
                logger.warning("Failed to seed Nacos config %s: HTTP %s %s", data_id, pst, body[:120])
        return seeded

    async def register_instance(self) -> bool:
        params: dict[str, str] = {
            "serviceName": self.service_name,
            "ip": self.ip,
            "port": str(self.port),
            "groupName": self.group,
            "ephemeral": "true",
            "healthy": "true",
            "weight": "1.0",
            "metadata": json.dumps({"framework": "fastapi", "version": "1.0.0"}),
        }
        if self.namespace and self.namespace != "public":
            params["namespaceId"] = self.namespace
        url = f"{self.server_addr}/nacos/v1/ns/instance?{urllib.parse.urlencode(params)}"
        status, body = await asyncio.to_thread(_http_call, "POST", url)
        ok = status == 200
        if ok:
            logger.info(
                "Registered %s (%s:%s) to Nacos %s",
                self.service_name,
                self.ip,
                self.port,
                self.server_addr,
            )
        else:
            logger.warning("Nacos register failed: HTTP %s %s", status, body[:120])
        return ok

    async def _send_beat(self) -> None:
        beat: dict[str, Any] = {
            "serviceName": self.service_name,
            "ip": self.ip,
            "port": self.port,
            "weight": 1.0,
            "scheduled": True,
        }
        params: dict[str, str] = {
            "serviceName": self.service_name,
            "groupName": self.group,
            "ip": self.ip,
            "port": str(self.port),
            "beat": json.dumps(beat),
        }
        if self.namespace and self.namespace != "public":
            params["namespaceId"] = self.namespace
        url = f"{self.server_addr}/nacos/v1/ns/instance/beat?{urllib.parse.urlencode(params)}"
        await asyncio.to_thread(_http_call, "PUT", url)

    async def _loop(self) -> None:
        assert self._stop_event is not None
        initialized = False
        while not self._stop_event.is_set():
            try:
                if not initialized:
                    await self.seed_default_configs()
                    initialized = await self.register_instance()
                else:
                    await self._send_beat()
            except Exception as exc:
                logger.warning("Nacos sync error (will retry): %s", exc)
                initialized = False
            try:
                await asyncio.wait_for(self._stop_event.wait(), timeout=10.0)
            except TimeoutError:
                continue

    def start(self) -> None:
        self._stop_event = asyncio.Event()
        self._beat_task = asyncio.create_task(self._loop(), name="nacos-heartbeat")

    async def stop(self) -> None:
        if self._stop_event is not None:
            self._stop_event.set()
        if self._beat_task is not None:
            self._beat_task.cancel()
            try:
                await self._beat_task
            except (asyncio.CancelledError, Exception):
                pass
