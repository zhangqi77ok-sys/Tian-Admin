# Tian-Admin Backend v2 Architecture Blueprint (Clean-Slate Pure Python)

> 拓扑决策更新（2026-12-29）：表单/工作流以 IAM 内嵌版为唯一事实来源，
> 独立 form-service/workflow-service 已删除（ADR 阶段 C），见
> [ADR 0001](adr/0001-form-workflow-topology.md)。本文的五服务拆分描述
> 为历史蓝图，不再是演进方向。

> Target Vision: **10,000+ Multi-Tenant (Parent-Child Hierarchy) · 1,000,000+ Users · 10,000,000+ Records/Day · Dynamic Forms · Complex Approval Workflows · Hot-Pluggable Microkernel · AI-Native · Distributed Cron & Hot-Reload Config**

---

## 1. Core Architectural Pillars

1. **Cell-Based Multi-Tenancy & Domain Decomposition**
   - Five focused pure-Python async services (`iam-service`, `form-service`, `workflow-service`, `iot-service`, `scheduler-service`) plus pluggable `ai-service` and stateless `async-worker`.
   - Shared `uv` Workspace Monorepo: `libs/tian-contracts` (pure Pydantic v2 DTOs & event schemas) and `libs/tian-kernel` (microkernel runtime).
   - High-performance Python runtime: FastAPI + `ORJSONResponse` + Granian (production) / Uvicorn (dev), 1 Pod = 1 Async Worker, SQLAlchemy Core/`asyncpg` fast read paths, `Polars` streaming export in isolated workers.

2. **Dynamic DB vs. Table Sharding Router (`tian_kernel.storage_router`)**
   - Zero-restart runtime switching per tenant via `TenantStoragePolicy`:
     - `SHARED_TABLE_RLS`: shared DB + shared table + PostgreSQL `SET LOCAL` RLS (default for SMB tenants).
     - `SHARED_DB_TABLE_SHARD`: shared DB + isolated schema/table mapping via SQLAlchemy `schema_translate_map`.
     - `DEDICATED_DB`: dedicated physical DB/Cell connection pool hot-loaded by `DynamicEngineRegistry`.
   - Built-in online migration state machine (`ACTIVE` -> `DUAL_WRITE` -> `VERIFY` -> `CUTOVER`).

3. **3-Tier Hot-Pluggable Microkernel (`tian_kernel.plugins`)**
   - **L1 In-Process SPI**: Typed `Protocol` extension points (Auth, Storage, Notification, WorkflowNode, FormulaFunction) with hot enable/disable.
   - **L2 Business Module Registry**: Vertical services (`iot-service`, `ai-service`, future EHS/CRM) hot-register `PluginManifest` (menus, permissions, routes, event hooks).
   - **L3 Out-of-Process Sandbox**: Untrusted/vendor plugins execute in isolated subprocess/WASM workers with timeouts and crash isolation.

4. **Distributed Hot-Reload Configuration (`tian_kernel.config_center`)**
   - 3-tier inheritance: `Global -> Service -> Tenant`.
   - PostgreSQL versioned source of truth + Valkey snapshot + NATS/EventBus `config.changed` broadcast + periodic version reconciliation.
   - Strict Pydantic v2 validation before atomic swap (fail-safe: invalid config rejected without impacting running traffic), triggering `on_change` hooks (dynamic log level, storage pool reload, feature flags, quotas).

5. **Parent-Child Tenant Tree & 4D Hybrid AuthZ (`tian_kernel.authz`)**
   - Materialized Path (`path`, `parent_id`, `root_tenant_id`, `allow_group_drilldown`).
   - Dual-tenant `TenantContext` (`actor_tenant_id`, `effective_tenant_id`, explicit `write_tenant_id` write-pinning, AI `acting_on_behalf_of` OBO + `agent_tool_ceiling`).
   - 4D AuthZ: RBAC + ABAC + 8-level DataScope (with Deny-First) + Field-Level Policy + ReBAC (`OpenFGA` / local adapter for workflow ad-hoc add-sign, transfer, CC) + Static/Dynamic SoD.

6. **Dynamic Forms & Complex Approval Workflows**
   - `form-service`: Versioned Formily JSON Schema + fixed system columns + elastic index slot columns (`str_1..10`, `num_1..5`, `dt_1..5`) + `JSONB` payload + safe formula sandbox + Transactional Outbox + Core SQL fast read path + CDC pipeline readiness (OpenSearch / ClickHouse / Iceberg).
   - `workflow-service`: Version-frozen React Flow DAG + Temporal durable execution adapter (with zero-Docker local execution engine) + flattened `wf_todo_tasks` read model + dynamic SoD + ReBAC collaboration grants + event-driven form status callbacks.

7. **Distributed Scheduled Jobs (`scheduler-service` + `async-worker`)**
   - Separation of trigger (Temporal Schedules / lease-locked Taskiq Scheduler) and execution (`async-worker` tenant-fair queues).
   - Multi-tenant sharded fan-out, dynamic Cron CRUD, run audit logs, manual trigger & retry.

8. **AI-Native & Zero-Trust Agent Ready (`ai-service`)**
   - Multi-provider LLM Gateway with per-tenant token quotas.
   - Multi-tenant isolated RAG vector store (enforcing `tenant_id` + `data_scope` pre-filtering).
   - MCP Tool Gateway enforcing OBO intersection (`AI permissions <= human permissions ∩ tool ceiling`) and Temporal HITL human confirmation for high-risk actions.

---

## 2. Target Monorepo Layout

```text
E:\AdminSystem
├── libs/
│   ├── tian-contracts/        # Pure Pydantic v2 cross-service DTOs & Event Contracts
│   ├── tian-kernel/           # Microkernel: StorageRouter, Plugins, ConfigCenter, AuthZ, HTTP/Messaging, Observability
│   └── tian-auth-sdk/         # Legacy compatibility bridge (preserved for smooth migration)
├── services/
│   ├── iam-service/           # Control plane: Tenants, Org, RBAC/ABAC, Audit, Storage, Config/Plugin Admin
│   ├── form-service/          # Dynamic Form Engine (elastic slots, formula sandbox, Outbox, fast Core SQL)
│   ├── workflow-service/      # Approval Workflow Engine (Temporal adapter, flat todo read-model, ReBAC)
│   ├── scheduler-service/     # Distributed Cron Scheduler (lease-locked + Temporal Schedules + tenant fan-out)
│   ├── ai-service/            # Pluggable AI Gateway, Multi-Tenant RAG, MCP OBO Gateway, HITL
│   ├── iot-service/           # Pluggable IoT Vertical Service (TSL, MQTT, FastStream events)
│   └── async-worker/          # Tenant-fair Taskiq Worker, Polars Streaming Export, Outbox Relay, RAG Chunker
├── ops/
│   ├── apisix/                # Unified Gateway routes (container DNS, zero-downtime route cutover)
│   └── pgbouncer/             # Transaction-pooling PgBouncer config
└── docs/
    ├── architecture_v2.md     # This architecture blueprint
    └── rewrite_plan_v2.md     # Detailed phased implementation plan & checklist
```
