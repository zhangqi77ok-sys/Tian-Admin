# Automated Database Migration Strategy — Python + PostgreSQL 16 + Multi-Tenant Shards

## 1. Problem Context & Requirements

The Enterprise EHS Platform operates **two distinct persistence tiers** on PostgreSQL 16:
1. **IAM Control Plane (`ehs_iam_catalog_db`)**: Global tenant hierarchy (`ltree` + GiST), org/safety site grids, RBAC/ABAC/SoD governance, and append-only hash-chain audit logs with immutability triggers.
2. **Sharded Business Data Plane (`ehs_shard_01`, `ehs_shard_02`, `dedicated_db_<corp>`, ...)**: Co-located by `root_tenant_id`, using PostgreSQL 16 **monthly `PARTITION BY RANGE (created_at)`** tables + **`ENABLE/FORCE ROW LEVEL SECURITY`** policies.

Every sprint/iteration must satisfy five non-negotiable operational properties:
- **Zero manual DDL in staging/production**: All schema changes are versioned in Git and executed automatically before app rollout.
- **Zero schema drift between SQLAlchemy 2.0 ORM models and PostgreSQL DDL**: Verified automatically in CI.
- **Zero-downtime rolling upgrades**: Application containers on version `N` and `N+1` must coexist cleanly during deployment.
- **Multi-shard determinism & safety**: Every existing and dynamically provisioned shard migrates atomically with concurrency control, advisory locking, and fail-fast circuit breaking.
- **Strict separation of mandatory schema DDL/system permissions from dev-only demo seeding**.

---

## 2. Schema Migration Tooling Comparison

| Tool | Model | Language / Runtime | PG16 Partitions + RLS + Triggers | ORM Drift Detection | Zero-Downtime Primitives | Licensing & Operational Caveats | Verdict for EHS Platform |
| --- | --- | --- | --- | --- | --- | --- | --- |
| **Alembic** | Imperative versioned Python migrations + ORM autogenerate | Python (native SQLAlchemy 2.0 + `asyncpg`) | Full control via raw SQL + Python ops (`op.execute`) | Native `alembic check` & `alembic revision --autogenerate` against `MetaData` | Manual Expand-and-Contract discipline (enforced via CI linter) | **MIT License**; zero extra runtime; already in workspace | **Primary Choice (Selected)** |
| **Atlas** | Declarative HCL/SQL state diffing | Go binary (CLI / K8s Operator) | Partitioning, RLS, triggers, and multi-tenant workflows gated behind Pro features | External SQLAlchemy provider plugin | Built-in lint checks | **Apache 2.0 core, Commercial Pro / EULA** for advanced PG features, drift, and CI/CD gates | Rejected as primary due to Pro licensing lock-in on PG16 RLS/partitions |
| **Flyway / Liquibase** | Imperative SQL/XML/YAML changesets | JVM (Java) | Full raw SQL support | None for SQLAlchemy ORM | Rollback / dry-run / drift gated behind Teams/Enterprise | Heavy JVM container (~300MB+), commercial licensing for key prod features | Rejected (JVM footprint + no Python ORM parity) |
| **Goose / dbmate** | Imperative pure SQL migrations | Go binary | Full raw SQL support | None (no `MetaData` comparison) | Manual | MIT / Apache 2.0; very lightweight | Good for Go services, inferior to Alembic in SQLAlchemy monorepos |
| **pgroll** | Expand-and-Contract versioned PG views | Go binary (PostgreSQL-specific) | Native dual-schema view switching; limited with complex custom RLS/partitioned tables | None | **Best-in-class** automatic versioned schema views (`pgroll start` / `complete`) | **Apache 2.0**; great optional companion for large high-churn tables | Recommended optional Phase-2 companion for high-QPS table rewrites |

### Selected Toolchain Stack
1. **Execution Engine**: **Alembic** (per microservice: `services/iam-service/alembic/` and `services/hazard-service/alembic/`) orchestrated by our unified multi-shard runner `scripts/migrate_all.py`.
2. **CI Static Safety Linter**: **Squawk** (`squawk services/*/alembic/versions/*.sql` or SQL generated via `alembic upgrade --sql`) — automatically blocks unsafe migrations (e.g., `CREATE INDEX` without `CONCURRENTLY`, adding `NOT NULL` columns without safe default, `ALTER COLUMN TYPE` table rewrites, long `ACCESS EXCLUSIVE` locks).
3. **CI ORM Drift Gate**: `alembic check` + automated schema parity tests (`tests/test_migrations_and_docker_readiness.py`) verifying every SQLAlchemy model table and column matches Alembic DDL on PostgreSQL 16.

---

## 3. Automated Per-Iteration Execution Architecture

### 3.1 Local & Staging (Docker Compose One-Shot `db-migrator`)

```text
postgres (healthy)
   │
   ▼
db-migrator (restart: "no", runs scripts/migrate_all.py)
   ├─ 1. Exponential backoff wait_for_db(IAM_DATABASE_URL)
   ├─ 2. Acquire pg_advisory_lock(hash("alembic:iam-service"))
   ├─ 3. alembic upgrade head (services/iam-service)
   ├─ 4. Discover shards: HAZARD_SHARD_URLS ∪ SELECT DISTINCT db_shard_key FROM iam_tenants
   ├─ 5. For each shard (batched concurrency + circuit breaker):
   │     ├─ Acquire pg_advisory_lock(hash(f"alembic:hazard-service:{shard_key}"))
   │     └─ alembic upgrade head (services/hazard-service)
   ├─ 6. Optional dev/staging seed ONLY when AUTO_SEED_DEMO=true
   └─ Exit 0 (or non-zero immediately on failure -> blocks service startup!)
         │
         ▼  (condition: service_completed_successfully)
   iam-service (:8001)  ──►  hazard-service (:8002)  ──►  web (:5173)
```

Key properties:
- Application containers (`iam-service`, `hazard-service`) **never** run `create_all()` or `alembic upgrade` at boot — eliminating startup race conditions across horizontal replicas.
- If any shard fails migration, `db-migrator` exits non-zero and Docker Compose aborts startup of dependent services.

### 3.2 Production Kubernetes (Helm `pre-upgrade` Hook Job)

In Kubernetes production clusters:
1. Package `scripts/migrate_all.py` as a Helm **`pre-install,pre-upgrade` Hook Job** (`helm.sh/hook-weight: "-5"`, `backoffLimit: 2`, `activeDeadlineSeconds: 600`) using the exact same `Dockerfile.backend` image tag being deployed.
2. Helm waits for the Migration Job to complete (`Exit 0`) before initiating the RollingUpdate of `iam-service` and `hazard-service` Deployments.
3. Every migration transaction sets strict guard timeouts:
   ```sql
   SET lock_timeout = '5s';
   SET statement_timeout = '60s';
   ```
   If a lock cannot be acquired within 5 seconds, the migration aborts cleanly without queuing application traffic behind an `ACCESS EXCLUSIVE` lock, and the Job retries safely under `pg_advisory_lock`.

---

## 4. Zero-Downtime Expand-and-Contract Rules

Because version `N` pods remain live while the `pre-upgrade` Job runs version `N+1` migrations, **every migration MUST be backward-compatible with version `N`**:

| Change Type | Forbidden (Causes Downtime) | Mandatory Expand-and-Contract Pattern |
| --- | --- | --- |
| Add new column | `ADD COLUMN foo TEXT NOT NULL` (no default) | **Expand (Release N+1)**: Add nullable or constant-default column (`PG 11+` metadata-only instant op). Backfill in batches. **Contract (Release N+2)**: Add `NOT VALID` check constraint -> `VALIDATE CONSTRAINT` -> `SET NOT NULL`. |
| Rename / change type | `ALTER TABLE ... RENAME COLUMN` or `ALTER COLUMN TYPE` | **Expand**: Add new column `col_v2`, dual-write in app, backfill. **Switch**: Read `col_v2`. **Contract**: Drop old column in later release. |
| Drop column / table | Dropping while Release `N` still selects it | **Release N+1**: Remove all ORM/SQL references to column. **Release N+2**: Drop column. |
| Create index | `CREATE INDEX idx_...` (locks writes) | Use `CREATE INDEX CONCURRENTLY IF NOT EXISTS ...` inside `autocommit_block()` (non-transactional). |
| Monthly partitions | Relying solely on static partitions | Pre-create 12+ months of future partitions **plus a `DEFAULT` partition** on every partitioned table so writes never fail with `no partition of relation found`. Schedule a monthly partition maintenance cron job. |
| RLS & system jobs | Bypassing RLS with superuser creds | Use non-superuser app role with `FORCE ROW LEVEL SECURITY` and transaction-local `set_config('app.system_bypass', 'true', true)` strictly inside audited `system_bypass_scope()` paths. |

### Rollback vs. Forward-Fix Policy
- **Prefer Forward-Fix over `alembic downgrade`**: Destructive downgrades risk irreversible data loss on active shards. Because Expand migrations are strictly additive and backward-compatible with Release `N`, rolling back application pods to Release `N` works safely **without** running `alembic downgrade`!
- Keep `downgrade()` implemented for local development and CI round-trip testing (`upgrade -> downgrade -> upgrade`), while blocking destructive `downgrade` in production unless explicitly authorized by an incident runbook.

---

## 5. Multi-Shard Rolling Migration Strategy

`scripts/migrate_all.py` implements production-grade multi-shard orchestration:

1. **Shard Discovery**:
   - Reads static/configured shard map from `HAZARD_SHARD_URLS` (JSON dict or comma-separated `key=url`).
   - After migrating `ehs_iam_catalog_db`, dynamically queries `SELECT DISTINCT db_shard_key FROM iam_tenants` to detect any newly onboarded dedicated enterprise shards (`dedicated_db_<corp>`).
   - Resolves dynamic shard URLs via `HAZARD_SHARD_URL_TEMPLATE` (e.g., `postgresql+asyncpg://user:pass@host:5432/ehs_{shard_key}`) when not explicitly listed; fails loudly if an active tenant references an unmapped shard!
2. **Per-Shard Advisory Locking**:
   - Computes a deterministic signed 64-bit key `advisory_lock_key(f"ehs:migrate:{service}:{shard_key}")` and acquires PostgreSQL `pg_advisory_lock(key)` before invoking Alembic, preventing concurrent migrator instances from colliding.
3. **Batched Concurrency & Circuit Breaker**:
   - Migrates shards in bounded concurrent batches (`--max-concurrency`, default `4`) to protect DB IOPS and connection pools.
   - Tracks shard failures against `--circuit-breaker-threshold` (default `1`): once tripped, cancels remaining unstarted batches and exits non-zero immediately to prevent cascading partial rollouts.
4. **DDL vs. System Data vs. Demo Seed Separation**:
   - **Mandatory every deploy**: Alembic DDL (`upgrade head`) + idempotent system permission catalog sync.
   - **Strictly gated (`AUTO_SEED_DEMO=true` or `--seed`)**: Demo tenants, demo users, and demo hazards (`seed_demo_data` + `seed_demo_hazards`) — enabled in local `docker-compose.yml` for instant evaluation, **always `false` in production**.

---

## 6. Developer & CI Commands

```bash
# Dry-run: validate URLs, discovered shards, and advisory lock keys
uv run python scripts/migrate_all.py --dry-run

# CI / pre-flight check: fail if any DB or shard is behind Alembic head
uv run python scripts/migrate_all.py --check

# Apply all migrations (IAM catalog + all hazard shards) and seed demo data
AUTO_SEED_DEMO=true uv run python scripts/migrate_all.py

# Full-stack Docker Compose launch (PG16 + Valkey + NATS + db-migrator + IAM + Hazard + Nginx Web)
docker compose up --build
```
