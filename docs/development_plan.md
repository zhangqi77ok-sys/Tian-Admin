# Enterprise Multi-Tenant Admin & IAM Sharded Microservices Development Plan

> **Platform Positioning Note (Generic Base First, Pluggable Vertical Modules Next):**
> This repository establishes the **generic Enterprise Multi-Tenant Admin Platform (`企业多租户管理平台`)** as its core foundation — covering multi-tenant hierarchy, organization/department/position/menu/dictionary management, RBAC/ABAC/SoD governance, full-chain W3C distributed tracing, tamper-evident audit logging, and co-located database sharding. Domain-specific vertical business modules (such as **EHS / Hazard Management** demonstrated by the reference `services/hazard-service` microservice) are intentionally decoupled so they can be plugged in independently during subsequent business phases without coupling into the IAM control plane or base Admin Console.

## 1. Executive Summary & Architectural Goals

This document specifies the concrete technical design, workspace layout, frozen SDK contracts, phased milestones, and mandatory security acceptance gates for the **Enterprise Multi-Tenant Admin Platform** (with `hazard-service` serving as the reference sharded vertical business microservice).

Core architectural invariants:
1. **Zero Cross-DB Joins between IAM and Business Data**: `iam-service` owns the independent `ehs_iam_catalog_db` control plane and compiles immutable `CompiledAuthzSnapshot` artifacts. Downstream microservices enforce authorization locally via `tian-auth-sdk` PEP without joining IAM tables.
2. **Co-Located Sharding by `root_tenant_id`**: Every tenant hierarchy (Group -> Subsidiary -> Plant) shares a single `root_tenant_id` and inherits a co-located `db_shard_key` (e.g., `shard_01`, `shard_02`, or `dedicated_db_<corp>`). Group-level drill-down queries stay single-shard with zero distributed joins.
3. **Defense-in-Depth Multi-Tenant Isolation**:
   - **Layer 1 (Routing)**: `AsyncShardRouter` routes solely by signed server-side `TenantContext.db_shard_key` and refuses execution (`MissingShardKeyError`) when context is absent.
   - **Layer 2 (ORM Scope Compiler)**: `compile_data_scope_filters` enforces `root_tenant_id` plus 8-level `ModuleDataScope` predicates.
   - **Layer 3 (Database RLS)**: PostgreSQL 16 `FORCE ROW LEVEL SECURITY` reads transaction-local GUCs injected on `begin` via `set_config('app.current_tenant_id', ..., true)` (PgBouncer transaction-pooling safe).
4. **Native AI Agent Governance (OBO + HITL)**: AI Agents operate strictly On-Behalf-Of (`acting_on_behalf_of`) with effective authority bounded by `UserPerm ∩ AgentCeiling`, server-signed `TenantContext` (ignoring model-supplied `tenant_id`), and mandatory `L2_HIGH_RISK` Human-in-the-Loop (HITL) suspension.

---

## 2. Technology Stack

| Layer | Technology | Rationale |
| --- | --- | --- |
| Runtime & Packaging | **Python 3.12+**, **`uv` workspace** | Fast deterministic lockfiles, native workspace editable installs, modern typing (`PEP 695`, `UTC`). |
| Web & API Framework | **FastAPI**, **Pydantic v2**, **Uvicorn** | Async-first, strict schema validation, OpenAPI generation, clean dependency injection. |
| ORM & Migrations | **SQLAlchemy 2.0 Async**, **Alembic**, **asyncpg** | Typed `Mapped[]` models, event hooks for RLS GUC injection, dialect portability (`aiosqlite` for unit/E2E tests, PostgreSQL 16 for production). |
| Primary Datastore | **PostgreSQL 16** (`ltree`, `pgcrypto`, **RLS**, **monthly RANGE partitioning**) | Materialized hierarchy paths with GiST indexes, mandatory row-level isolation, scalable time-series hazard/audit retention. |
| Distributed Cache & Sticky State | **Valkey 8** | Snapshot caching (`perm_version` keyed), refresh token revocation lists, read-your-own-writes sticky routing windows. |
| Event Bus | **NATS JetStream** | Lightweight persistent pub/sub for `UserOffboarded`, `PermVersionBumped`, and transactional outbox relay. |
| Cryptography & Auth | **PyJWT**, **cryptography (AES-256-GCM / HMAC-SHA256)**, **PyOTP**, **Argon2** | Short-lived access JWTs, HMAC-signed internal context headers, field-level PII encryption + blind index HMAC, TOTP MFA. |
| Quality & Verification | **pytest**, **pytest-asyncio**, **httpx**, **ruff** | Full async integration testing across multiple simulated shards and zero-warning lint compliance. |

---

## 3. Monorepo Workspace Layout

```text
e:\AdminSystem\
├── .python-version                 # Pins uv to Python 3.12
├── pyproject.toml                  # uv workspace root + dev tooling (pytest, ruff, httpx, aiosqlite)
├── docker-compose.yml              # PostgreSQL 16 + Valkey 8 + NATS JetStream
├── README.md
├── infra/
│   └── postgres/
│       └── init-dbs.sql            # Creates ehs_iam_catalog_db, ehs_shard_01, ehs_shard_02 + extensions
├── docs/
│   └── development_plan.md
├── libs/
│   └── tian-auth-sdk/               # Shared zero-trust SDK (package: tian_auth_sdk)
├── services/
│   ├── iam-service/                # Control plane microservice (package: iam_service)
│   └── hazard-service/             # Reference sharded business microservice (package: hazard_service)
└── tests/                          # Cross-service unit, security, and multi-shard E2E test suite
```

---

## 4. Microservices & `root_tenant_id` Co-Located Sharding Strategy

### 4.1 Control Plane vs. Data Plane Separation
- **Control Plane (`ehs_iam_catalog_db`)**: Stores global tenant directory, org/site trees, users, roles, permissions, SoD rules, delegations, `UserPermVersion`, refresh sessions, API keys, and tamper-evident audit logs.
- **Data Plane (`ehs_shard_01`, `ehs_shard_02`, `dedicated_db_<corp>`)**: Stores high-volume EHS business records (`HazardRecord`, `HazardFieldIndex`, `AgentHitlRequest`, `IdempotencyRecord`, `OutboxEvent`).

### 4.2 Co-Located Shard Inheritance
- Every root enterprise tenant (`GROUP`) is assigned a `db_shard_key` at provisioning (`SHARED_ROW` -> `shard_01`/`shard_02`, `DEDICATED_SCHEMA`, or `DEDICATED_DB` -> `dedicated_db_<corp>`).
- Every descendant (`SUBSIDIARY`, `PLANT`) inherits its root's `root_tenant_id` and `db_shard_key`, and computes a materialized `ltree`-compatible path (`t_root.t_sub.t_plant`).
- **Benefit**: A Group Safety Director drilling down across 50 plants executes one indexed query on one shard (`WHERE root_tenant_id = :root AND tenant_path LIKE 't_root.%'`) without scatter-gather across databases.

### 4.3 UUIDv7 with Embedded Shard Gene & Sticky Routing
- `generate_uuid7(shard_gene)` generates time-sortable RFC 9562 UUIDv7 primary keys, optionally embedding a 12-bit shard gene (`0..4095`) extractable via `extract_shard_gene(id)`.
- `AsyncShardRouter` routes writes to shard primary and read-only queries to shard replica—**unless** `mark_write_sticky(tenant_id, user_id)` is active within the sticky TTL window, in which case reads automatically route to primary (read-your-own-writes consistency).

### 4.4 PostgreSQL 16 RLS & Monthly Partitioning
- Business tables carry `(root_tenant_id, tenant_id, tenant_path, created_at)` and use `PARTITION BY RANGE (created_at)` monthly partitions in production Alembic migrations.
- `attach_pg_rls_listener(engine.sync_engine)` intercepts every transaction start and executes transaction-local `set_config` for:
  - `app.current_tenant_id`
  - `app.current_root_tenant_id`
  - `app.current_tenant_path`
  - `app.allow_subtree_read`
  - `app.current_user_id`
- If `TenantContext` is missing (and `system_bypass_scope()` is not explicitly entered for migrations/bootstrap), execution aborts immediately with `SecurityContextMissingError`.

---

## 5. IAM Control Plane — 6-Module Breakdown (`services/iam-service`)

1. **Module 1: Tenant & Hierarchy Management (`tenant_service.py`)**
   - Infinite tree hierarchy (`GROUP` -> `SUBSIDIARY` -> `PLANT`), automatic `root_tenant_id`, materialized `path`, `depth`, and co-located `db_shard_key` inheritance.
   - Cross-tenant drill-down guard (`target.path` must descend from actor's granted scope path AND share `root_tenant_id` AND `allow_group_drilldown` enabled).
   - Group role template push-down & SaaS package `feature_flags` / quotas.
2. **Module 2: Organization & Safety Site Grid (`org_service.py`)**
   - Administrative `Department` tree (`dept_path`) decoupled from physical EHS `SiteGrid` tree (`site_path`, `risk_grade`, `geo_fence`).
   - Subtree descendant resolution and user EHS safety qualification certificates (`abac_certs` with expiry timestamps).
3. **Module 3: Authentication & Identity Lifecycle (`auth_service.py`)**
   - Password login (Argon2/PBKDF2), encrypted PII (`email_enc`/`phone_enc` via AES-GCM) + blind-index HMAC search (`email_hash`/`phone_hash`).
   - Multi-tenant discovery & validated tenant switching.
   - Refresh token rotation with instant session revocation/kick-out.
   - TOTP MFA enrollment/verification & Step-up authentication.
   - External Contractor login gate (`safety_exam_passed == True` and `now <= contractor_valid_until`).
   - OIDC SSO provider abstraction & M2M/IoT `ApiKey` authentication.
4. **Module 4: Authorization Snapshot Compiler & What-If Simulator (`rbac_compiler.py`)**
   - Compiles `CompiledAuthzSnapshot` for `(user_id, target_tenant_id)`:
     - Action permissions: `Tenant.feature_flags ∩ RolePermissions` (plus active valid delegations).
     - 8-level `ModuleDataScope` merging (`SELF`, `SELF_AND_PARTICIPANT`, `DEPT`, `DEPT_SUBTREE`, `SITE_GRID`, `TENANT`, `TENANT_SUBTREE`, `CUSTOM`) with resolved descendant IDs.
     - Active `Delegation` resolution validating time window and `require_same_cert`.
     - ABAC certificate filtering (expired certs stripped before snapshot emission).
     - Field visibility merging with **most-restrictive-wins** precedence (`HIDDEN > MASKED > READ_ONLY > READ_WRITE`).
     - Dynamic SoD rules attached for local downstream enforcement.
   - **What-If Permission Simulator** (`POST /api/v1/simulator/evaluate`): returns step-by-step allow/deny decision chain for compliance auditing.
5. **Module 5: Governance, SoD & Instant Offboarding (`governance_service.py`)**
   - Delegated Admin anti-escalation: an admin cannot assign roles or permissions they do not themselves hold.
   - Static SoD enforcement on role assignment (`STATIC_ROLE` conflict blocking).
   - Temporary Delegation CRUD with cert parity and expiry bounds.
   - One-click Offboarding: disables user, revokes all `RefreshSession` rows, increments `UserPermVersion.perm_version`, and emits `UserOffboarded` via `EventBus`.
6. **Module 6: Tamper-Evident Audit Log (`audit_service.py`)**
   - Append-only `AuditLog` chaining `entry_hash = SHA256(prev_hash || canonical_payload)`.
   - Tracks `is_cross_tenant`, `actor_type`, and `before_snapshot`/`after_snapshot`.
   - Provides `verify_audit_chain(tenant_id)` to detect any retroactive row tampering or deletion.

---

## 6. Frozen Shared SDK Contracts (`libs/tian-auth-sdk`)

| Module | Exported Public Symbols |
| --- | --- |
| `tian_auth_sdk.context` | `ActorType`, `TenantContext`, `SecurityContextMissingError`, `get_tenant_context`, `require_tenant_context`, `tenant_context_scope` |
| `tian_auth_sdk.contracts` | `DataScopeType`, `FieldVisibility`, `RiskTier`, `ModuleDataScope`, `CompiledAuthzSnapshot`, `most_restrictive_visibility` |
| `tian_auth_sdk.token` | `TokenConfig`, `TokenError`, `TokenExpiredError`, `InvalidTokenError`, `ContextSignatureError`, `create_access_token`, `verify_access_token`, `sign_internal_context`, `verify_internal_context`, `encrypt_field`, `decrypt_field`, `blind_index_hmac` |
| `tian_auth_sdk.sharding` | `MissingShardKeyError`, `UnknownShardError`, `ShardConfig`, `AsyncShardRouter`, `generate_uuid7`, `extract_shard_gene`, `shard_gene_from_key` |
| `tian_auth_sdk.rls` | `SecurityContextMissingError`, `attach_pg_rls_listener`, `system_bypass_scope`, `is_system_bypass_active` |
| `tian_auth_sdk.scope_compiler` | `compile_data_scope_filters`, `apply_field_policy`, `filter_writable_fields` |
| `tian_auth_sdk.pep` | `AuthzDeniedError`, `SnapshotProvider`, `InMemorySnapshotCache`, `CachedSnapshotProvider`, `PEPGuard`, `AuthzContext`, `INTERNAL_CONTEXT_HEADER`, `extract_context_from_request`, `build_authz_dependency` |
| `tian_auth_sdk.events` | `DomainEvent`, `EventHandler`, `EventBus`, `InMemoryEventBus`, `NatsEventBus` |

---

## 7. Phased Delivery Milestones

- **M0 — Workspace & Shared SDK Foundation**: Root `pyproject.toml`, Docker Compose infra, `docs/development_plan.md`, complete `libs/tian-auth-sdk` passing `ruff check` and unit checks.
- **M1 — IAM Control Plane (`services/iam-service`)**: Portable SQLAlchemy 2.0 models, PostgreSQL 16 Alembic DDL, 6 core services, internal snapshot API, What-If simulator, and hash-chain audit verifier.
- **M2 — Reference Sharded Business Service (`services/hazard-service`)**: Multi-shard `HazardRecord` + `HazardFieldIndex` + `AgentHitlRequest` + `IdempotencyRecord` + `OutboxEvent`, RLS/partitioning Alembic DDL + `migrate_shards.py`, Dynamic SoD, field masking/write protection, and AI Agent MCP/HITL gateway.
- **M3 — Automated Security & E2E Verification (`tests/`)**: SDK concurrency/sharding/RLS/PEP tests, IAM service suite, and multi-shard E2E security regression suite validating all 7 Security Acceptance Gates.
- **M4 — Production Hardening (Next Phase)**: PgBouncer transaction pool tuning, Valkey distributed cache backend, NATS JetStream Outbox relay worker, OIDC provider adapters, OpenTelemetry tracing.

---

## 8. Mandatory Security Acceptance Gates

Release is blocked unless all 7 automated gates pass in CI (`uv run pytest -v` and `uv run ruff check .`):

| Gate | Requirement | Verification Proof |
| --- | --- | --- |
| **Gate 1: Cross-Group Isolation** | Group A admin cannot read or write Group B shard data. | Multi-shard E2E test confirms shard isolation + 403/empty cross-group response. |
| **Gate 2: Cross-Subsidiary Lateral Defense** | Plant 1 officer cannot read Plant 2 data even on the **same** shared shard. | ORM scope compiler + RLS context prevent lateral reads/writes on shared `shard_01`. |
| **Gate 3: Controlled Drill-Down & Site Grid** | Group Admin drill-down reads co-located plants; Site Grid user sees only assigned `site_id`. | `TENANT_SUBTREE` vs `SITE_GRID` scope queries verified on identical dataset. |
| **Gate 4: Field Masking & Write Protection** | `HIDDEN` fields stripped, `MASKED` fields masked, `READ_ONLY` fields stripped on `PATCH`. | `GET`/`PATCH /api/v1/hazards` verified with workflow-node and role field policies. |
| **Gate 5: Dynamic SoD & ABAC Cert Expiry** | Rectifier cannot close own hazard; expired safety cert blocks closing `risk_level >= 3`. | `POST /api/v1/hazards/{id}/close` returns 403 for SoD conflict and expired cert. |
| **Gate 6: Instant Offboarding Revocation** | Offboarding bumps `perm_version`, invalidates snapshot cache, and blocks subsequent calls. | Cached `hazard-service` PEP rejects requests immediately after `iam-service` offboard. |
| **Gate 7: AI Agent OBO & HITL Containment** | Agent cannot escalate above `UserPerm ∩ AgentCeiling` or forge `tenant_id`; `L1_DRAFT` drafts only; `L2_HIGH_RISK` suspends (`202 Accepted`) until authorized human approves. | `POST /api/v1/mcp/tools/invoke` and `/mcp/hitl/{id}/approve` end-to-end tests. |

---

## 9. Full-Chain Distributed Tracing & Admin Console Architecture

### 9.1 End-to-End W3C Trace Propagation (`tian_auth_sdk.telemetry`)
Every user interaction in the React Admin Console generates a W3C `traceparent` (`00-{32hex}-{16hex}-01`) and `X-Trace-Id` header and propagates it continuously across the entire call stack:

```text
Browser (web/ apiClient)
  └─► HTTP SERVER Span (iam-service / hazard-service via TracingMiddleware)
        ├─► CACHE/CLIENT Span (pep.snapshot_fetch -> remote IAM or local cache)
        ├─► INTERNAL Span (pep.scope_and_policy_check / mcp.tool_guard / mcp.hitl_suspend)
        ├─► DB Span (attach_sql_tracing -> sanitized SQL + db_shard_key)
        └─► EVENT Span (InMemoryEventBus / NATS -> auto-propagates trace_id & span_id)
              └─► AuditLog.trace_id (1:1 correlation with SHA-256 hash-chain audit records)
```

- **Guaranteed Error Traceability**: `TracingMiddleware` injects `X-Trace-Id`, `X-Span-Id`, and `traceparent` onto **every** HTTP response including `401`, `403`, `409`, and `500`, and captures server error detail on the span.
- **Automated Root-Cause Identification**: `InMemoryTraceStore.get_trace(trace_id)` reconstructs a chronological waterfall with `services`, `shards`, and `root_cause_span` (selecting the deepest/earliest `ERROR` span in the parent-child tree).
- **Non-Blocking Export & Optional Jaeger**: `hazard-service` and `web/` export spans asynchronously via `HttpTraceExporter` to `POST /internal/v1/traces/spans` on `iam-service`. Production deployments can also enable Jaeger OTLP via `docker compose --profile observability up -d`.

### 9.2 Enterprise Multi-Tenant Admin Console (`web/`)
Built with **React + TypeScript + Vite + Tailwind CSS + Lucide React**, communicating through Nginx / Vite proxies (`/iam-api -> :8001`, with optional `/hazard-api -> :8002` for pluggable vertical modules):
1. **Production Login & Global Context Bar**: Clean username/password authentication, live `tenant_id`, `db_shard_key`, and `perm_version` badges, plus authorized subsidiary/sub-tenant switching.
2. **Platform Overview Dashboard**: Multi-tenant hierarchy count, active users, physical storage shard distribution, error/403 interception counters, quick platform shortcuts, and recent error trace jumps.
3. **Tenants, Departments, Positions, Menus & Dictionaries**: Interactive `GROUP -> SUBSIDIARY -> UNIT` tenant tree with menu-permission allocation, administrative department tree CRUD, position & tree-dictionary management, and RBAC menu/button management.
4. **IAM Governance & Permission Diagnostic Simulator**: User & Role CRUD, 8-level DataScope & field visibility policies, Static & Dynamic SoD rules, temporary delegations, one-click offboarding, and step-by-step What-If allow/deny decision chains.
5. **Full-Chain Trace Explorer & Tamper-Evident Audit**: Filter by `trace_id`, service, status (`ERROR`), slow duration threshold, and `db_shard_key`; interactive proportional waterfall timeline with root-cause highlighting, span attribute/SQL drawer, and correlated SHA-256 Audit Logs.
6. **Pluggable Vertical Modules (Future Phase)**: Domain-specific workspaces (e.g., EHS Hazards & AI Agent HITL Workbench backed by `hazard-service`) attach cleanly via menu/permission configuration without modifying the base platform core.

### 9.3 Unified Local Development Launcher (`scripts/dev_server.py`)
Run both microservices with pre-seeded multi-tenant demo data and shared trace collection via a single command (zero Docker required by default, with optional PostgreSQL URLs via environment variables):

```bash
uv run python scripts/dev_server.py
```

Starts `iam-service` on `http://127.0.0.1:8001` and `hazard-service` on `http://127.0.0.1:8002` with live cross-service `EventBus`, `InMemoryTraceStore`, and `shard_01` / `shard_02` SQLite shards.

