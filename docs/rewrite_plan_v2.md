# Tian-Admin Backend v2 Rewrite Implementation Plan

> PR: [#1](https://github.com/zhangqi77ok-sys/Tian-Admin/pull/1) · Branch: `feat/backend-v2-rewrite`

---

## Milestone 1: Shared Contracts & Microkernel (`libs/tian-contracts`, `libs/tian-kernel`)

### 1.1 `libs/tian-contracts`
- `events.py`: `DomainEventEnvelope`, canonical event subjects (`FORM_RECORD_SUBMITTED`, `WORKFLOW_INSTANCE_FINISHED`, `CONFIG_CHANGED`, `STORAGE_POLICY_CHANGED`, `IOT_ALARM_TRIGGERED`, `USER_OFFBOARDED`, `AI_HITL_REQUESTED`).
- `storage.py`: `IsolationMode` (`SHARED_TABLE_RLS`, `SHARED_DB_TABLE_SHARD`, `DEDICATED_DB`), `MigrationState` (`ACTIVE`, `DUAL_WRITE`, `VERIFY`, `CUTOVER`), `TenantStoragePolicy`.
- `plugins.py`: `PluginTier` (`L1_SPI`, `L2_MODULE`, `L3_SANDBOX`), `PluginStatus`, `PluginManifest`, `PluginRouteSpec`, `PluginMenuSpec`.
- `config.py`: `ConfigScope` (`GLOBAL`, `SERVICE`, `TENANT`), `ConfigEntry`, `ConfigChangeEvent`.
- `scheduler.py`: `JobTriggerType`, `ScheduledJobSpec`, `JobRunRecord`, `TenantFanoutBatch`.
- `ai.py`: `ModelRouteSpec`, `TenantTokenQuota`, `RagChunk`, `McpToolDefinition`, `McpToolCallRequest`, `McpToolCallResult`, `HitlApprovalTicket`.
- `forms.py` & `workflows.py`: Cross-service Form/Workflow DTOs (`FormIndexMapping`, `FormRecordSummary`, `WorkflowStartCommand`, `TodoTaskView`, `RebacRelationTuple`).

### 1.2 `libs/tian-kernel`
- `observability.py`: `structlog` JSON logging bound to `tenant_id` + `trace_id`, `ORJSONResponse` default helper, `/healthz` + `/readyz` + Prometheus `/metrics` FastAPI router factory, dynamic log-level setter.
- `config_center.py`: `DistributedConfigCenter` (3-tier `Global -> Service -> Tenant` inheritance, versioned history + rollback) + `ConfigWatcher` (Pydantic v2 validation, fail-safe rejection of invalid configs, atomic swap, `on_change` hooks, EventBus broadcast + version reconciliation).
- `storage_router.py`: `DynamicEngineRegistry` (hot create/cache/dispose `AsyncEngine` without restart) + `StorageTopologyRouter` (resolves DB engine, `schema_translate_map`/table mapping, RLS `SET LOCAL` execution, `DUAL_WRITE` migration hook).
- `plugins.py`:
  - `SpiRegistry` (L1 typed `Protocol` extension points with hot register/enable/disable/swap).
  - `ModulePluginRegistry` (L2 business module `PluginManifest` lifecycle & route/menu/permission aggregation).
  - `SubprocessPluginSandbox` (L3 isolated out-of-process JSON-RPC plugin runner with timeout & crash containment).
- `authz.py`:
  - Re-exports & extends hierarchical parent-child `TenantContext` (`actor_tenant_id`, `effective_tenant_id`, `write_tenant_id`, `effective_tenant_path`, `allow_subtree_read`, `acting_on_behalf_of`, `agent_tool_ceiling`).
  - `RebacProvider` protocol + `InMemoryRebacProvider` + `OpenFgaRebacProvider` (HTTP client for OpenFGA) for workflow add-sign / transfer / CC collaboration permissions.
  - `HybridAuthzEngine`: 4D evaluation (RBAC + ABAC + 8-level DataScope with parent-child drilldown & write-pinning + Deny-First + Field Policy + ReBAC + SoD + AI OBO ceiling).
- `http_client.py`: `BaseServiceClient` (`httpx.AsyncClient` HTTP/2 + `stamina` idempotent retries + auto `X-Internal-Context` HMAC + W3C `traceparent` + `CLIENT` span) + `HttpSnapshotProvider` + `IamInternalClient`.
- `messaging.py`: `EventBroker` protocol + `InMemoryEventBroker` + `NatsEventBroker` / `FastStreamBrokerAdapter` (idempotent consumer wrapper using `event_id` deduplication).

---

## Milestone 2: Core High-Throughput Engines (`services/form-service`, `services/workflow-service`)

### 2.1 `services/form-service` (Port `8003`)
- Models: `FormDefinition` (versioned JSON Schema, UI Schema, `index_mapping`, `formula_rules`), `FormRecord` (fixed system columns + elastic index slots `str_1..str_10`, `num_1..num_5`, `dt_1..dt_5` + `JSONB` `form_data` + `row_version`), `FormOutboxEvent` (Transactional Outbox).
- Safe formula evaluator (`formula.py`): AST-validated expression sandbox (no `eval()`/`exec()`, safe arithmetic/comparison/string/date functions) for calculated fields & validation rules.
- Fast read path: SQLAlchemy Core + `ORJSONResponse` list endpoint supporting dynamic slot filtering & sorting (`slot_filters`, `sort_by`).
- Full REST API compatible with `/api/v1/forms/*` + `DynamicStorageRouter` integration + Outbox publishing `form.record.submitted` + Event consumer updating `biz_status` on `workflow.instance.finished`.

### 2.2 `services/workflow-service` (Port `8004`)
- Models: `WfDefinition` (versioned React Flow DAG), `WfInstance` (frozen DAG snapshot, Temporal workflow ID, variables, status), `WfTodoTask` (denormalized flat read model indexed on `(tenant_id, assignee_id, status, created_at)`), `WfActionLog` (immutable audit trail), `WfOutboxEvent`.
- Durable Execution Engine (`temporal_engine.py`): Temporal Python SDK (`temporalio`) workflow/activity definitions + zero-Docker local durable runner supporting:
  - OR_SIGN / AND_SIGN (会签/或签)
  - Add-sign (加签), Transfer (转办), Delegate (委托), Return/Reject (退回), CC (抄送)
  - Dynamic SoD (initiator cannot self-approve)
  - SLA timeout escalation / auto-reminder
  - ReBAC grant integration (automatically grants `viewer`/`approver` tuple on add-sign/CC/transfer)
  - AI pre-review node plugin hook
- Full REST API compatible with `/api/v1/workflows/*` + Event consumer for `form.record.submitted` + Outbox publishing `workflow.instance.finished`.

---

## Milestone 3: Distributed Scheduler, AI-Native Service & Async Worker

### 3.1 `services/scheduler-service` (Port `8005`)
- Models: `ScheduledJob`, `JobRunAudit`.
- Distributed Cron engine: Cron next-run calculator, Valkey/in-memory distributed lease lock (zero duplicate triggers across replicas), Temporal Schedules adapter, multi-tenant sharded fan-out dispatcher (batches tenants into `async-worker` fair queues).
- REST API (`/api/v1/scheduler/*`): create/update/pause/resume/delete jobs, manual trigger, run history & retry.

### 3.2 `services/ai-service` (Port `8006`, L2 Pluggable Module)
- Multi-provider Model Gateway (OpenAI/DeepSeek/vLLM compatible router with fallback & per-tenant daily/monthly token quota enforcement).
- Multi-tenant RAG Vector Store (chunking, cosine similarity vector index strictly partitioned by `tenant_id` + `data_scope` pre-filtering so cross-tenant leakage is impossible).
- MCP Tool Gateway: registers platform tools (e.g., `forms.query`, `forms.create`, `workflows.start`), enforces zero-trust OBO intersection (`AI <= human ∩ agent_tool_ceiling`), and suspends high-risk mutations via HITL approval ticket (wired to `workflow-service` / Temporal).
- REST API (`/api/v1/ai/*`): chat completion proxy, RAG ingest & query, MCP tool discovery & invocation, HITL ticket approval/rejection, Text-to-Formily schema generator.

### 3.3 `services/async-worker`
- Tenant-Fair Task Queue (`TenantFairQueue` / Taskiq-compatible round-robin per `tenant_id` so one tenant cannot starve 9,999 others).
- Polars / streaming CSV+JSON export worker (streams large form datasets to object storage without blocking API).
- Outbox Relay worker (polls `outbox_events` and publishes idempotently to EventBroker).
- RAG Document Chunking & Embedding worker.

---

## Milestone 4: Control Plane & IoT Alignment + Infrastructure v2

- Upgrade `services/iam-service`: integrate `ORJSONResponse`, `structlog`, `/readyz`, `/metrics`, plus Admin APIs for **Dynamic Config Center (`/api/v1/config/*`)**, **Storage Topology Policies (`/api/v1/storage-policies/*`)**, and **Plugin Registry (`/api/v1/plugins/*`)**.
- Upgrade `services/iot-service`: include in root `uv` workspace, integrate `ORJSONResponse`, `structlog`, `/readyz`, `/metrics`, `BaseServiceClient` + `HttpSnapshotProvider`, and publish `iot.alarm.triggered` events to trigger `workflow-service` auto-dispatch.
- Update `pyproject.toml` workspace members & dependencies (`orjson`, `structlog`, `stamina`, `httpx`).
- Update `ops/apisix/apisix.yaml` (container DNS routing, zero-downtime route cutover for `/iam-api/api/v1/forms/*` -> `form-service`, `/iam-api/api/v1/workflows/*` -> `workflow-service`, `/scheduler-api/*`, `/ai-api/*`, `/iot-api/*`), add `ops/pgbouncer/pgbouncer.ini`, update `docker-compose.yml` with modular profiles.

---

## Milestone 5: Comprehensive Automated Verification

- Unit & integration test suites covering every single pillar:
  1. `tests/test_v2_kernel_config_and_storage.py`: 3-tier hot-reload config, invalid-config rejection, rollback, `on_change` hooks, dynamic DB vs. Table sharding switch (`SHARED_TABLE_RLS` / `SHARED_DB_TABLE_SHARD` / `DEDICATED_DB` / `DUAL_WRITE`).
  2. `tests/test_v2_kernel_plugins_and_authz.py`: L1 SPI hot swap, L2 module manifest lifecycle, L3 subprocess crash/timeout sandbox, parent-child tenant drilldown + write-pinning + Deny-First + ReBAC add-sign + AI OBO ceiling, `BaseServiceClient` retries & header propagation.
  3. `tests/test_v2_form_and_workflow_services.py`: Elastic slot extraction/filtering/sorting, safe formula sandbox, Transactional Outbox, workflow OR/AND sign, dynamic SoD, add-sign ReBAC grant, SLA escalation, end-to-end Form <-> Workflow event loop.
  4. `tests/test_v2_scheduler_ai_and_worker.py`: Distributed lease-locked Cron + multi-tenant fan-out, AI Gateway quota + multi-tenant RAG isolation + MCP OBO ceiling + HITL suspension/resume, tenant-fair worker queue + streaming export.
- All existing tests (`test_iam_service.py`, `test_sdk_sharding_and_pep.py`, `test_data_deny_rules.py`, etc.) + all new v2 tests pass via `uv run pytest -v` and `uv run ruff check .`.
