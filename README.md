<div align="center">

# Tian-Admin

**企业多租户管理平台** —— IAM 控制平面 + 表单/工作流 + IoT + AI 的微服务化管理底座

Python 3.12 · FastAPI · React 19 · TypeScript · PostgreSQL 16 · uv monorepo

</div>

---

Tian-Admin 是一个面向集团型组织的多租户管理系统：以 IAM 为控制平面，统一管理租户层级、组织、用户与权限，再在其上叠加动态表单、审批工作流、IoT 设备接入、任务调度和 AI 助手。所有服务共享同一套租户上下文与授权快照协议，业务数据按 `root_tenant_id` 隔离。

## 核心特性

- **多租户与组织**：集团 → 子公司 → 工厂的无限层级租户树，部门、岗位、站点网格、菜单、数据字典统一治理；用户可跨租户切换上下文。
- **认证**：用户名密码登录、TOTP MFA、OIDC SSO、Refresh Token 轮换与重放检测、API Key（M2M / IoT）、会话踢下线与权限版本失效。
- **授权**：RBAC 权限快照编译（动作权限 + 数据范围 + 字段策略）、ABAC 证书、静态/动态 SoD（职责分离）、委托授权与防提权检查、权限诊断模拟器。
- **审计与追踪**：SHA-256 哈希链防篡改审计日志、W3C Trace 全链路瀑布图，可选 Jaeger OTLP 导出。
- **动态表单与工作流**：表单定义/记录、DAG 审批流、待办/已办，既有 IAM 内嵌实现，也有可独立部署的 form/workflow 服务（见下文 profile 说明）。
- **IoT**：产品 TSL 物模型、设备/影子状态、MQTT 接入（Mosquitto）、遥测上报与插件机制。
- **AI**：多渠道模型接入、会话与工具调用、Markdown 表格交互渲染（排序/过滤/复制/导出）。
- **调度**：定时任务服务，基于 Valkey + NATS JetStream 事件总线。

## 架构总览

```mermaid
flowchart TB
    WEB["web 管理控制台<br/>React 19 + Vite + Nginx :5173"]
    GW["APISIX 网关 :9080"]
    IAM["iam-service :8001<br/>租户 / 组织 / 认证 / RBAC / 审计"]
    IOT["iot-service :8002<br/>设备 / TSL / 遥测"]
    FORM["form-service :8003<br/>动态表单（v2-split）"]
    WF["workflow-service :8004<br/>审批工作流（v2-split）"]
    SCH["scheduler-service :8005<br/>定时任务"]
    AI["ai-service :8006<br/>AI 助手"]
    PG[("PostgreSQL 16<br/>+ PgBouncer :6432")]
    VK[("Valkey :6379")]
    NATS[("NATS JetStream :4222")]
    S3[("RustFS 对象存储 :9000")]
    MQTT["Mosquitto MQTT :1883"]

    WEB --> GW
    GW --> IAM & IOT & FORM & WF & SCH & AI
    IAM --> PG & VK & NATS & S3
    IOT --> PG & VK & MQTT
    FORM --> PG & NATS
    WF --> PG & NATS
    SCH --> VK & NATS
    AI --> IAM & IOT
```

共享库（`libs/`，uv workspace 成员）：

| 库 | 职责 |
| --- | --- |
| `tian-auth-sdk` | 租户上下文、JWT/HMAC 内部上下文、授权快照 PEP、RLS GUC 注入、事件总线、遥测 |
| `tian-contracts` | 跨服务共享的数据契约 |
| `tian-kernel` | 微内核：插件、消息、ReBAC 等平台能力 |

## 快速开始

### 方式一：Docker Compose（完整栈）

需要 Docker 与 Docker Compose。默认启动 PostgreSQL、PgBouncer、Valkey、NATS、RustFS、Mosquitto、APISIX、db-migrator（Alembic 迁移 + 首个平台管理员 bootstrap）、iam / iot / scheduler / ai 服务、IoT 模拟器和 web 控制台。仓库不带任何可用的默认密钥，启动前必须先准备 `.env`：

```bash
# 1. 复制模板，并把每个 CHANGE_ME 替换为强随机值（密钥可用 openssl rand -hex 32 生成）
cp .env.example .env

# 2. 启动完整栈
docker compose up --build
```

打开管理控制台：<http://localhost:5173>，用 `.env` 中 `IAM_BOOTSTRAP_ADMIN_USERNAME` / `IAM_BOOTSTRAP_ADMIN_PASSWORD` 设置的管理员账号登录（首次启动时创建，已有超级管理员时不会重置口令）。必填变量缺失或仍是占位符时 Compose / 服务会直接拒绝启动，不会回退到公开的开发密钥。

可选 profile 与演示数据：

```bash
# 独立部署的表单 / 工作流服务（:8003 / :8004）
docker compose --profile v2-split up --build

# Jaeger 可观测性 UI（http://localhost:16686）
docker compose --profile observability up --build

# 演示种子默认关闭；仅本机体验演示数据时显式开启
#（会创建已知口令的演示账号，见 services/iam-service/src/iam_service/seed.py）
AUTO_SEED_DEMO=true docker compose up --build
```

### 方式二：本地开发（零 Docker）

需要 Python 3.12+、[uv](https://docs.astral.sh/uv/) 和 Node.js。

```bash
# 1. 安装后端依赖（uv workspace）
uv sync

# 2. 一键启动 5 个后端服务（iam/form/workflow/scheduler/ai，SQLite + 演示种子）
uv run python scripts/dev_server.py

# 3. 启动前端
cd web
npm install
npm run dev
```

本地开发模式下数据落在 `.dev_data/` 的 SQLite 文件中；IoT 服务不在 `dev_server.py` 内，需用 Compose 或单独启动。服务鉴权默认开启（fail-closed），用演示账号登录后正常使用；确需免登录调试时显式设置 `SERVICE_AUTH_REQUIRED=false`（仅限本机）。`dev_server.py` 是显式的本地开发入口，会自动声明 `TIAN_ALLOW_DEV_SECRETS=true` 以使用开发默认密钥；该开关绝不能用于共享/生产环境。

## 服务与端口

| 服务 | 端口 | 说明 | Compose 默认启动 |
| --- | ---: | --- | --- |
| `web` | 5173 | React 管理控制台（Nginx） | ✅ |
| `iam-service` | 8001 | 租户/组织/用户/认证/RBAC/审计/追踪，内嵌表单与工作流 | ✅ |
| `iot-service` | 8002 | 设备、TSL 物模型、遥测、MQTT 接入 | ✅ |
| `form-service` | 8003 | 独立动态表单服务 | profile `v2-split` |
| `workflow-service` | 8004 | 独立审批工作流服务 | profile `v2-split` |
| `scheduler-service` | 8005 | 定时任务调度 | ✅ |
| `ai-service` | 8006 | AI 助手与模型渠道 | ✅ |
| `async-worker` | — | 异步任务/导出/RAG 切分组件（无 HTTP 端口，未纳入 Compose） | — |
| APISIX | 9080 | API 网关 | ✅ |
| PostgreSQL / PgBouncer | 5432 / 6432 | 数据库 / 连接池（transaction 模式） | ✅ |
| Valkey / NATS | 6379 / 4222 | 缓存 / 事件总线（JetStream） | ✅ |
| RustFS | 9000 / 9001 | S3 兼容对象存储 / 控制台 | ✅ |
| Mosquitto | 1883 | MQTT Broker | ✅ |
| Jaeger | 16686 | Trace UI | profile `observability` |

各服务健康检查均为 `GET /healthz`，OpenAPI 文档在各服务 `/docs`。

## 开发与测试

```bash
# 后端测试（pytest，asyncio auto 模式）
uv run pytest -q

# 代码检查
uv run ruff check .

# 前端测试与生产构建
cd web
npm test
npm run build

# 数据库迁移（IAM 目录库 Alembic；--dry-run 预览，--check 校验是否落后 head）
uv run python scripts/migrate_all.py --dry-run
uv run python scripts/migrate_all.py --check
```

## 项目结构

```text
.
├── libs/                  # 共享库：tian-auth-sdk / tian-contracts / tian-kernel
├── services/
│   ├── iam-service/       # IAM 控制平面（Alembic 迁移在 alembic/）
│   ├── iot-service/       # IoT 设备与遥测
│   ├── form-service/      # 独立表单服务（v2-split）
│   ├── workflow-service/  # 独立工作流服务（v2-split）
│   ├── scheduler-service/ # 定时任务
│   ├── ai-service/        # AI 助手
│   └── async-worker/      # 异步任务组件
├── web/                   # React 19 + Vite 管理控制台
├── scripts/               # dev_server、迁移、压测与验证脚本
├── infra/                 # PostgreSQL 初始化等基础设施配置
├── ops/                   # APISIX / Mosquitto / PgBouncer 配置
├── docs/                  # 架构与设计文档
├── tests/                 # 后端集成测试
└── docker-compose.yml     # 完整栈编排
```

## 安全说明

> ⚠️ 默认密钥与演示种子已改为 fail-closed：Compose 必填变量（见 `.env.example`）缺失即拒绝启动，服务在启动期拒绝空密钥、占位符与仓库公开的开发默认密钥，演示种子（`AUTO_SEED_DEMO`）默认关闭、IoT 演示设备同样默认不种，数据库/缓存/队列/对象存储/MQTT 端口只绑定 `127.0.0.1`。共享或生产环境仍必须注意：
>
> - `.env` 中的每个密钥都要换成互不相同的强随机值并妥善保管，不要提交进仓库；从旧版本升级时先按 `.env.example` 补齐必填变量（已有超级管理员不会被 bootstrap 重置口令）；
> - 不要开启 `AUTO_SEED_DEMO`，不要设置 `TIAN_ALLOW_DEV_SECRETS=true`（仅本机开发）；历史环境若种过演示账号，须删除/改密；
> - 服务鉴权默认开启（fail-closed，未设置 `SERVICE_AUTH_REQUIRED` 即要求登录），不要在共享/生产环境设为 `false`。
> - 签名内部上下文（`X-Internal-Context`）只供服务间逐请求传播、默认 300 秒过期，不下发浏览器（浏览器凭 JWT 调用各服务）；`/internal/v1/*` 内部端点只接受签名上下文（span 上报例外：浏览器凭 JWT 上报前端 span 时身份字段以已验证上下文为准、强制标为 `frontend`，不得冒充他集团或服务端 span；服务间上报用签名 SYSTEM 上下文），升级后旧格式上下文一律失效。
> - IoT 设备/遥测/插件实例的租户作用域只认已验证上下文（JWT/签名内部上下文），`X-Tenant-Id` 请求头不作为依据，伪造或省略都不能跨租户读写；产品物模型、协议插件、MQTT 测试发布与在场清扫是全局运维面，仅平台超管可写。机器网关经插件接入端点上报时用 `X-IoT-Ingest-Key` 机器接入密钥（系统路径），登录用户接入只能写本租户设备。
> - PostgreSQL 行级安全（RLS）覆盖全部 IAM 表并启用 `FORCE`、策略 fail-closed：带 `root_tenant_id` 的表按集团锁定，无 root 列的关联表（用户-角色/角色-权限/角色-菜单/租户-菜单/用户-岗位/数据范围）用父表 `EXISTS` 锁定全部父表同集团，全局表（菜单/权限目录/存储配置/字典）读须有已验证上下文、平台专属表写只认 bypass（字典写权限可授予集团管理员，仍由应用层权限码把关）；GUC 未设置不放行，子树读不跨集团，只有平台超管/SYSTEM/显式系统路径（登录、迁移、种子）才 bypass。超级用户连接会绕过 RLS，因此 Compose 中应用服务一律以迁移器自动开通的非超级用户、无 `BYPASSRLS` 应用角色 `APP_DB_USER`（默认 `tian_app`，只给 DML 与序列权限）连库，只有 db-migrator 以属主 `POSTGRES_USER` 直连 PostgreSQL 做迁移、bootstrap 与角色开通；PgBouncer 只持有 `auth_query` 查询角色口令，经 `pgbouncer_get_auth` 查询应用角色口令哈希，属主不能借连接池登录。三个数据库口令（属主/应用/查询角色）必须互不相同，缺失或相同迁移器会拒绝启动。

## 文档

- [docs/architecture_v2.md](docs/architecture_v2.md) —— v2 微服务架构
- [docs/development_plan.md](docs/development_plan.md) —— 开发计划与安全验收门禁
- [docs/db_migration_strategy.md](docs/db_migration_strategy.md) —— 数据库迁移策略
- [docs/ai_agent_harness_architecture.md](docs/ai_agent_harness_architecture.md) —— AI Agent 架构
- [docs/iot_tsl_and_roadmap.md](docs/iot_tsl_and_roadmap.md) —— IoT TSL 与路线图
- [docs/plugin_architecture_and_patterns.md](docs/plugin_architecture_and_patterns.md) —— 插件架构

## 状态

项目处于积极开发中，正在按 P0 安全 → P1 性能 → P2 架构 → P3 前端/交互 → P4 UI/UX 的路线图逐轮修复与优化。仓库暂未附带开源许可证（LICENSE），如需使用请先联系作者。
