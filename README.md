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

需要 Docker 与 Docker Compose。默认启动 PostgreSQL、PgBouncer、Valkey、NATS、RustFS、Mosquitto、APISIX、db-migrator（Alembic 迁移 + 演示种子）、iam / iot / scheduler / ai 服务、IoT 模拟器和 web 控制台：

```bash
docker compose up --build
```

打开管理控制台：<http://localhost:5173>（演示账号见 `services/iam-service/src/iam_service/seed.py`，仅限本地开发，见下方安全说明）。

可选 profile：

```bash
# 独立部署的表单 / 工作流服务（:8003 / :8004）
docker compose --profile v2-split up --build

# Jaeger 可观测性 UI（http://localhost:16686）
docker compose --profile observability up --build

# 关闭演示数据种子
AUTO_SEED_DEMO=false docker compose up --build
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

本地开发模式下数据落在 `.dev_data/` 的 SQLite 文件中；IoT 服务不在 `dev_server.py` 内，需用 Compose 或单独启动。服务鉴权默认开启（fail-closed），用演示账号登录后正常使用；确需免登录调试时显式设置 `SERVICE_AUTH_REQUIRED=false`（仅限本机）。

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

> ⚠️ 仓库内的演示账号、演示种子（`AUTO_SEED_DEMO` 默认开启）和 `docker-compose.yml` 中的默认密钥**仅限本地开发**。任何共享或生产环境部署前，必须：
>
> - 设置 `AUTO_SEED_DEMO=false` 并删除/改密演示账号；
> - 通过环境变量注入强随机 `JWT_SECRET`、`INTERNAL_AUTH_SECRET`、数据库与对象存储凭据，不要使用默认值；
> - 服务鉴权默认开启（fail-closed，未设置 `SERVICE_AUTH_REQUIRED` 即要求登录），不要在共享/生产环境设为 `false`；也不要把数据库、缓存、消息队列端口直接暴露到公网。

## 文档

- [docs/architecture_v2.md](docs/architecture_v2.md) —— v2 微服务架构
- [docs/development_plan.md](docs/development_plan.md) —— 开发计划与安全验收门禁
- [docs/db_migration_strategy.md](docs/db_migration_strategy.md) —— 数据库迁移策略
- [docs/ai_agent_harness_architecture.md](docs/ai_agent_harness_architecture.md) —— AI Agent 架构
- [docs/iot_tsl_and_roadmap.md](docs/iot_tsl_and_roadmap.md) —— IoT TSL 与路线图
- [docs/plugin_architecture_and_patterns.md](docs/plugin_architecture_and_patterns.md) —— 插件架构

## 状态

项目处于积极开发中，正在按 P0 安全 → P1 性能 → P2 架构 → P3 前端/交互 → P4 UI/UX 的路线图逐轮修复与优化。仓库暂未附带开源许可证（LICENSE），如需使用请先联系作者。
