# Tian-Admin 安全加固与架构收口记录（2026-12-25）

本文档记录本次全量架构与安全审计后的核心整改项，便于后续开发者或 AI 代理快速承接。

## 1. P0 安全与零信任鉴权加固
- **统一微服务零信任中间件**：新增 `libs/tian-auth-sdk/src/tian_auth_sdk/service_auth.py`（`install_service_auth`），统一校验 `Authorization: Bearer <jwt>`（HS256）或 HMAC-SHA256 签名的 `X-Internal-Context`，并写入 `tenant_context_scope`。
- **全服务接入**：已在 `iot-service`、`scheduler-service`、`ai-service`、`form-service`、`workflow-service` 全部启用，并在 `docker-compose.yml` 默认开启 `SERVICE_AUTH_REQUIRED=true`。IoT 边缘网关 HTTP 上报路径（`/api/v1/iot/ingest/*`）同步支持 `X-IoT-Ingest-Key` 机机鉴权。
- **文件与存储配置鉴权**：`services/iam-service/src/iam_service/api/storage_router.py` 所有存储渠道管理、文件上传、列表与删除接口均已强制 `Depends(require_actor_ctx)`，并补齐 `root_tenant_id` 租户边界与 `uploaded_by=ctx.user_id` 审计记录。
- **IoT 插件沙箱防 RCE**：`services/iot-service/src/iot_service/plugin_runtime.py` 增加静态 AST 安全审查（白名单导入 + 禁用 `eval`/`exec`/`open`/`__subclasses__` 等高危调用与魔术属性）及运行时受限 `__builtins__`。
- **Mosquitto MQTT 鉴权与持久化**：`ops/mosquitto/mosquitto.conf` 关闭匿名登录（`allow_anonymous false`）、开启持久化（`persistence true`），并在 `docker-compose.yml` 通过 `mosquitto_passwd` 自动初始化账号密码；`mqtt_worker.py` 支持 MQTT 3.1.1 用户名密码认证。
- **APISIX 全路由限流**：`ops/apisix/apisix.yaml` 为 `/scheduler-api/*`、`/ai-api/*` 补齐 `limit-count` 限流保护。

## 2. P1 架构去重与状态持久化
- **收敛双轨表单/流程容器**：将当前前端未直连的 `form-service`（:8003）与 `workflow-service`（:8004）移入 `docker-compose.yml` 的 `profiles: ["v2-split"]`，默认启动以 `iam-service` 为唯一事实来源，避免双库割裂与资源空耗；需要独立拆库时可通过 `docker compose --profile v2-split up -d` 拉起。
- **Scheduler & AI 持久化**：
  - `scheduler-service` 接入 `ValkeyLeaseLock`（`SET NX PX` 分布式租约锁）+ Valkey 持久化（`tian:scheduler:jobs` / `tian:scheduler:runs`）+ `build_event_broker()`（NATS）。
  - `ai-service` 接入 Valkey 持久化（`tian:ai:quotas` / `tian:ai:rag_chunks` / `tian:ai:hitl_tickets`）+ `build_event_broker()`（NATS）。
- **IoT Alembic 迁移基线**：新增 `services/iot-service/alembic.ini`、`alembic/env.py` 与 `20261225_0001_iot_baseline.py`（补齐 `iot_telemetry_logs` 设备/指标/告警复合索引）。

## 3. P2 契约校验与防白屏兜底
- **工作流 `graph_dsl` 后端归一化**：`workflow_router.py` 写入/更新时自动补齐缺失的 `position`、`id`、`type`、`data`，彻底杜绝脏节点导致 React Flow 崩溃。
- **前端全局 `ErrorBoundary`**：新增 `web/src/components/ErrorBoundary.tsx` 并接入 `web/src/App.tsx`，确保单页异常被隔离而不触发整页白屏。

## 4. 自动化验证脚本
- 单元测试：`uv run pytest tests/test_security_and_hardening.py tests/test_iot_protocols_tsl_lifecycle.py tests/test_iot_presence.py tests/test_iot_list_detail_pagination.py`
- 线上实测脚本：`python scripts/smoke_e2e.py`（验证 401 鉴权拦截、登录、APISIX 路由、IoT 遥测翻译、恶意插件 400 拦截）。
