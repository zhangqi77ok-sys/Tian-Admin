# Enterprise Multi-Tenant Admin & IAM Sharded Microservices Platform

A production-oriented **Enterprise Multi-Tenant Admin Platform (`企业多租户管理平台`)** built as a `uv` Python 3.12+ monorepo + React/TypeScript Admin Console. The core platform provides a decoupled IAM control plane, tenant & organization hierarchy, menu/position/dictionary governance, RBAC/ABAC/SoD policy compilation, tamper-evident audit logging, full-chain W3C distributed tracing, and a shared zero-trust authorization & co-located sharding SDK. Domain verticals (such as **EHS / Hazard Management** via `services/hazard-service`) plug in cleanly on top of the generic base platform as independent sharded business microservices.

## Architecture Overview

| Workspace / Directory | Package / Runtime | Role |
| --- | --- | --- |
| `libs/tian-auth-sdk` | `tian_auth_sdk` | Shared Base SDK: `TenantContext`, frozen authz contracts, JWT/HMAC/AES-GCM crypto, `AsyncShardRouter`, PostgreSQL RLS `SET LOCAL` + `app.system_bypass` listener, 8-level DataScope & field policy compiler, local PEP & AI Agent OBO guard, EventBus, W3C full-chain `telemetry`. |
| `services/iam-service` | `iam_service` | Core Generic IAM Control Plane (`ehs_iam_catalog_db`): infinite tenant hierarchy, department/position/menu/dictionary management, AuthN (MFA/SSO/External/M2M), RBAC/ABAC snapshot compiler, permission diagnostic simulator, SoD/Delegation/Offboarding, SHA-256 hash-chain audit, Trace Explorer collector. |
| `services/hazard-service` | `hazard_service` | Optional Reference Pluggable Business Microservice (EHS vertical, `ehs_shard_01`, `ehs_shard_02`, dedicated shards): demonstrates zero cross-DB IAM joins, PG16 RLS + monthly partitioning, hybrid dynamic form indexing, field masking/write protection, Dynamic SoD, Transactional Outbox, and AI Agent MCP Gateway with HITL suspension. |
| `web/` | React 19 + Vite 6 + Nginx | Generic Enterprise Multi-Tenant Admin Console (`企业多租户管理平台`): production login, Dashboard, Tenant/Department/Position/Menu/Dictionary management, User/Role/SoD/Delegation governance, Permission Diagnostics, and Full-Chain Waterfall Trace Explorer. Vertical business modules (e.g., EHS) are pluggable on demand. |
| `scripts/` | Python CLI | `migrate_all.py` (multi-DB/multi-shard Alembic runner with `pg_advisory_lock`) and `dev_server.py` (unified zero-Docker local dev launcher). |

Documentation:
- [docs/development_plan.md](docs/development_plan.md) — Architecture, sharding design, frozen SDK contracts, milestones, and 7 Security Acceptance Gates.
- [docs/db_migration_strategy.md](docs/db_migration_strategy.md) — Migration tooling comparison (Alembic vs Atlas/Flyway/Goose/pgroll), Expand-and-Contract zero-downtime rules, and multi-shard rolling migration orchestration.

---

## Option 1: One-Command Full-Stack Docker Compose (PostgreSQL 16 + Alembic + Nginx)

Launches the complete stack: PostgreSQL 16 (`ehs_iam_catalog_db`, `ehs_shard_01`, `ehs_shard_02`), Valkey 8, NATS JetStream, one-shot `db-migrator` (runs `scripts/migrate_all.py` with PostgreSQL advisory locks + optional demo seed), `iam-service` (`:8001`), `hazard-service` (`:8002`), and Nginx-served `web` Admin Console (`:5173`).

```bash
docker compose up --build
```

Open the Admin Console at **http://localhost:5173** (all demo accounts share password `Demo@123456`).

Optional Jaeger OTLP observability UI (`http://localhost:16686`):

```bash
docker compose --profile observability up --build
```

Disable demo data seeding for staging/production-like startup:

```bash
AUTO_SEED_DEMO=false docker compose up --build
```

---

## Option 2: Zero-Docker Local Development

### 1. Install Dependencies

```bash
uv sync
```

### 2. Start Both Backend Services (Auto-Seeded SQLite Shards)

```bash
uv run python scripts/dev_server.py
```

Starts `iam-service` on `http://127.0.0.1:8001` and `hazard-service` on `http://127.0.0.1:8002` with shared `InMemoryTraceStore` and `InMemoryEventBus`.

### 3. Start Frontend Dev Server

```bash
cd web
npm install
npm run dev
```

---

## Automated Database Migrations (`scripts/migrate_all.py`)

```bash
# Dry-run: validate URLs, shard list, and deterministic pg_advisory_lock keys
uv run python scripts/migrate_all.py --dry-run

# CI drift / head verification gate (exits non-zero if any DB or shard is behind head)
uv run python scripts/migrate_all.py --check

# Upgrade IAM catalog + all discovered shards and seed demo data
AUTO_SEED_DEMO=true uv run python scripts/migrate_all.py
```

---

## Verification & Quality Gates

```bash
# Run full unit, security, tracing, and multi-shard E2E test suite
uv run pytest -v

# Lint workspace
uv run ruff check .

# Production frontend build with code-splitting and .gz/.br pre-compression
cd web && npm run build
```
