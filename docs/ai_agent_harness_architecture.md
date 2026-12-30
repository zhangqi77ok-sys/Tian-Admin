# Tian Agent Harness 底层架构方案（性能 · 安全 · 全插件化）

> **核心理念：`Agent = Model + Harness`（拒绝重型黑盒框架，反过度设计）**
>
> 借鉴 **Pi**（极简协议层 + 内置 Compaction 压缩）、**DSH**（微内核万物皆插件 + Append-Only 事件流账本）、**OpenCode**（Headless 无头服务端 + SSE 流式多端接入），构建完全基于 **Tian-Admin 现有技术栈（FastAPI + PostgreSQL 16 + Valkey + APISIX + `tian-auth-sdk`）** 的企业级多租户 AI Agent 底座。

---

## 一、总体架构图

```mermaid
flowchart TB
    subgraph Client["接入层（无头服务化 · 多端复用）"]
        Web["Web 智能工作台 (AiHub / 浮窗 Copilot)"]
        FormGen["动态表单 AI 生成器"]
        OpenAPI["外部 API / 业务模块直调"]
    end

    GW["Nginx + Apache APISIX（租户+IP限流 / 被动+主动熔断 / traceparent）"]

    subgraph Harness["ai-service · Tian Agent Harness 微内核"]
        direction TB
        AuthGate["① 零信任入口守门\n(JWT + Valkey jti/perm_version 秒级吊销 + 配额预扣)"]
        Pipeline["12 步标准执行管道 (AgentPipeline)\n可插拔 Hook 链 · 最大步数/预算/死循环熔断"]

        subgraph Registries["统一插件注册中心（零改底座 · 即插即用）"]
            ModelReg["ModelAdapterRegistry\n(OpenAI 兼容协议: DeepSeek / Qwen / Kimi / Ollama)"]
            ToolReg["ToolPluginRegistry\n(内置业务工具 / 外部 MCP Server)"]
            CtxReg["ContextProviderRegistry\n(租户画像 / Scoped RAG / 业务摘要)"]
            HookReg["LifecycleHookRegistry\n(InputGuard / ResultSanitizer / AuditSink)"]
        end

        Compactor["Compaction 压缩器\n(保留最近 K 轮原文 + 折叠早期工具输出)"]
        HitlMgr["HITL 挂起与恢复引擎\n(写 HITL_PAUSED 释放协程 · 批准后原地续跑)"]
    end

    subgraph Data["数据与隔离层（独立库 tian_ai_db）"]
        PG["PostgreSQL 16 + PgBouncer\n(8 表核心账本 + root_tenant_id RLS)"]
        Valkey["Valkey 8\n(Token 配额原子计数 / 幂等键 / 并发锁 / 模型路由熔断态)"]
        NATS["NATS JetStream\n(异步审计事件 / HITL 通知 / 配额告警)"]
    end

    subgraph Downstream["受控下游业务服务（透传当前用户 JWT + traceparent）"]
        IAM["iam-service (用户/角色/表单/审批流)"]
        IOT["iot-service (设备/告警/TSL 服务)"]
        MCP["第三方 MCP Server (沙箱 + SSRF 白名单)"]
    end

    Web & FormGen & OpenAPI --> GW --> AuthGate --> Pipeline
    Pipeline --> Registries
    Pipeline --> Compactor
    Pipeline --> HitlMgr
    Pipeline <--> PG & Valkey
    Pipeline --> NATS
    ToolReg --> IAM & IOT & MCP
```

---

## 二、标准目录结构（职责单一，每文件 < 300 行）

```text
services/ai-service/
├── alembic/                              # 独立迁移（与 iam/iot 对齐，禁用生产 create_all）
├── src/ai_service/
│   ├── main.py                           # FastAPI 装配入口 + BackendPluginRegistry 挂载
│   ├── config.py                         # 环境变量与性能/安全阈值集中配置
│   ├── db/
│   │   └── pg_store.py                 # tian_ai_db 持久化适配器（账本/会话/渠道/专家/eval + RLS）
│   │   └── ledger.py                     # Append-Only 会话事件账本（批量异步写 + 历史回放）
│   ├── core/
│   │   ├── protocols.py                  # 核心 Plugin Protocol 接口契约（鸭子类型，零深层继承）
│   │   ├── registry.py                   # 4 大轻量注册中心（Model / Tool / Context / Hook）
│   │   ├── pipeline.py                   # 12 步标准 AgentPipeline 主循环（SSE 事件生成器）
│   │   ├── compaction.py                 # 上下文 Token 估算与摘要折叠策略
│   │   ├── sanitizer.py                  # 结果清洗（敏感字段脱敏 + 注入剥离 + 长度截断）
│   │   ├── hitl.py                       # 高危动作挂起、状态机流转与原地续跑
│   │   └── wire.py                       # OpenAI 兼容流式线协议适配器（共享连接池 + 熔断降级）
│   ├── plugins/                          # 【可插拔扩展区】新增能力只往这里加文件并 register()
│   │   ├── tools_iot.py                  # 内置工具插件：查实时设备、告警、遥测（只读/低危）
│   │   ├── tools_iam.py                  # 内置工具插件：查待办审批、查动态表单、草拟表单
│   │   ├── tools_mcp_client.py           # 通用 MCP Client 适配器（按租户挂载外部工具）
│   │   ├── context_rag.py                # 租户+部门+角色隔离 RAG 上下文插件
│   │   └── hooks_audit.py                # 审计落盘、Token 核销、NATS 事件发布 Hook
│   └── api/                              # 精简路由层（每个插件组对应一个 APIRouter）
│       ├── chat_router.py                # /sessions、/sessions/{id}/chat (SSE)、/events
│       ├── provider_router.py            # /providers（渠道 CRUD + 加密 Key + 一键测通）+ /quotas
│       ├── rag_router.py                 # /rag/documents（上传/自动切片/列表/删除/检索）
│       ├── tool_hitl_router.py           # /tools、/hitl、/hitl/{id}/resolve
│       └── formgen_router.py             # /forms/generate（对接动态表单引擎一键入库）
```

> **设计原则**：`core/` 是稳定的微内核底座；**未来新增任何业务插件（EHS 隐患填单、ERP 查库存、工单派发）只需在 `plugins/` 新增 1 个文件并在启动入口 `register()`，`core/` 一行代码都不用改。**

---

## 三、12 步标准执行管道（Execution Pipeline）

```text
① 输入与守门      验 JWT / Valkey 秒级吊销 / 输入长度上限 / 租户并发信号量 / 配额预扣
   ↓
② 账本追加        写 USER_MESSAGE 到 Append-Only ai_session_events（带 root_tenant_id）
   ↓
③ 上下文注入      执行全部已启用 ContextProvider（精简 System + 租户画像 + Scoped RAG + 工具白名单裁剪）
   ↓
④ 压缩与预算      估算 Token → 超阈值触发 Compaction（折叠早期工具输出）→ 检查步数与剩余 Token
   ↓
⑤ 模型线协议推理   调用 ModelWireAdapter 流式输出（Prompt Cache 稳定前缀 + 主备自动 Fallback）
   ↓  [无 tool_calls → 直接跳至 ⑫ 收尾审计]
⑥ 调用解析校验    校验 tool_name 存在且在白名单内 + JSON Schema 参数强校验
   ↓
⑦ 安全审计与 HITL OBO 权限交集校验（用户权限 ∩ 工具上限）
   ↓  [高危写操作 → 落库 HITL_PAUSED 释放协程并推前端卡片；人工批准后从 ⑧ 原地续跑]
⑧ 沙箱化工具执行   透传当前用户 JWT + traceparent（严禁提权）· 单工具硬超时 · 独立并发 gather
   ↓
⑨ 结果清洗脱敏    ① 敏感字段正则/键名脱敏  ② 可疑间接 Prompt 注入标记/剥离  ③ 超长输出截断摘要
   ↓
⑩ 账本回写回填    追加 TOOL_RESULT 事件并回填到 messages 上下文
   ↓
⑪ 循环控制        检查 max_steps（默认 6）、死循环签名检测（连续同工具同参直接熔断）、Token 预算 → 回 ④
   ↓
⑫ 收尾审计结算    写 ASSISTANT_MESSAGE · 按真实 usage 核销配额（多退少补）· 发 Trace/Metrics/审计事件
```

---

## 四、核心插件协议设计（`core/protocols.py`）

坚持 **Python `Protocol`（结构化子类型）+ `dataclass`**，零深层继承树：

```python
class ToolPlugin(Protocol):
    """业务工具插件契约：任何模块实现这 2 个成员即可接入 Agent 工具总线。"""
    name: str                        # 例: "iot.list_alarms"
    description: str                 # 给模型看的一句话说明（简洁明确）
    input_schema: dict[str, Any]     # 标准 JSON Schema
    required_permission: str         # 绑定系统权限码，如 "iot:alarm:read"
    risk_level: Literal["LOW", "MEDIUM", "HIGH", "CRITICAL"]
    requires_hitl: bool              # 高危写操作必须为 True
    timeout_seconds: float           # 单工具硬超时，默认 10.0

    async def execute(self, args: dict[str, Any], ctx: ToolExecContext) -> dict[str, Any]: ...


class ModelWireAdapter(Protocol):
    """模型线协议契约：统一流式事件，屏蔽各厂商私有 SDK 差异。"""
    provider_type: str               # "openai_compat" | "anthropic" | "gemini"

    async def stream_chat(
        self,
        *,
        endpoint: ModelEndpoint,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        signal: AbortSignal,
    ) -> AsyncIterator[WireChunk]: ...  # text_delta | tool_call_delta | usage | finish


class ContextProvider(Protocol):
    """上下文注入插件契约：按 priority 排序组装 System 片段。"""
    id: str
    priority: int                    # 数值越小越靠前（固定前缀排前面以命中 Prompt Cache）

    async def provide(self, state: RunState) -> ContextFragment | None: ...


class LifecycleHook(Protocol):
    """管道生命周期 Hook：拦截/脱敏/审计/埋点无需侵入 pipeline.py。"""
    async def on_before_run(self, state: RunState) -> None: ...
    async def on_after_tool(self, tool: str, raw: dict[str, Any], state: RunState) -> dict[str, Any]: ...
    async def on_after_run(self, state: RunState) -> None: ...
```

**即插即用效果**：
- 未来接入 `EHS` 隐患插件：写 `plugins/tools_ehs.py`（实现 3 个 `ToolPlugin`）→ 注册 1 行 → 模型自动拥有查隐患/提报隐患能力，且自动获得 **OBO 鉴权 + HITL 挂起 + 脱敏 + 审计 + 配额计费**。
- 未来切 `PGVector` 或 `Milvus`：只需替换一个 `RagStore` 适配器插件，`context_rag.py` 和 `pipeline.py` 完全不动。

---

## 五、性能优化设计（目标：首字快、吞吐高、Token 省）

| 优化维度 | 具体设计 | 预期收益 |
| --- | --- | --- |
| **首字延迟（TTFT）** | 1. 复用全局 `httpx.AsyncClient` 连接池（Keep-Alive + HTTP/2，消除每次 TLS 握手）；<br>2. 全链路真 SSE 流式透传（禁用 Nginx `proxy_buffering`）；<br>3. 鉴权 + 配额预扣 + 历史读取并行执行。 | 建连省 **80~200ms**，用户即时看到打字流输出 |
| **Prompt Caching 命中** | `ContextProvider` 按稳定度排序：**静态 System 指令（最前）→ 工具 Schema（次前）→ RAG 片段 → 动态对话历史（最后）**。 | DeepSeek / OpenAI / Qwen 自动命中前缀缓存，**输入 Token 成本降 50~80%** |
| **上下文压缩（Compaction）** | 1. 单次工具返回超 `4,000` 字符自动截断并附结构化提示；<br>2. 会话总 Token 达窗口 `70%` 时保留最近 4 轮原文，早期工具输出折叠为摘要（不丢关键 ID 与结论）。 | 长会话 Token 消耗降 **60%+**，避免超窗崩溃 |
| **并发工具执行** | 模型单轮返回多个**独立只读 `tool_calls`** 时，用 `asyncio.gather(..., return_exceptions=True)` 并行执行，单个失败不影响其余结果。 | 多工具联合查询耗时从 `T1+T2+T3` 降至 `max(T1,T2,T3)` |
| **配额与流控性能** | Valkey Lua 原子脚本完成「预扣减 + 日/月 TTL 滚动」；按租户限制最大并发运行会话数（如单租户并发 10 路），防单租户挤爆连接池。 | 单次守门 **< 1ms**，杜绝超额与资源雪崩 |
| **存储与写入性能** | `ai_session_events` 为纯追加写入（Append-Only），配合 `PgBouncer` 事务池 + 复合索引 `(session_id, seq)` + 按月声明式分区模板，历史拉取仅查最近窗口。 | 千万级事件下会话加载 **< 5ms** |
| **模型路由容错** | 基于 Valkey 的简易熔断器：某渠道连续 3 次 5xx/超时则熔断 30s，请求自动平滑切至备选路由（Fallback）。 | 单厂商故障时用户无感知降级 |

---

## 六、零信任安全设计（企业多租户红线）

| 安全层 | 防护措施 | 杜绝的风险 |
| --- | --- | --- |
| **1. 身份与实时吊销** | 复用 `tian-auth-sdk` 的 `install_service_auth` + `RevocationStore`（Valkey `jti` 黑名单 + `perm_version` 水位线）。 | 离职/改权账号继续使用 AI |
| **2. 数据隔离（纵深防御）** | `tian_ai_db` 全部核心表强制携带 `root_tenant_id`，启用 PostgreSQL **RLS** 并在事务开启时注入 `LOCAL` GUC。 | SQL 漏写条件导致跨集团对话/知识库泄露 |
| **3. 密钥保护** | 模型渠道 `api_key` 使用 `tian_auth_sdk.token.encrypt_field`（AES-256-GCM）加密落盘；接口返回与前端展示一律掩码（`sk-****abcd`）。 | 拖库或日志泄密导致厂商 Key 被盗刷 |
| **4. 出网防 SSRF** | 管理员配置自定义 `Base URL` 时，校验协议（仅限 `http/https`）、禁止指向云厂商元数据地址（`169.254.169.254`）及未授权内网管理端口（保留受控开关允许本地 `ollama`）。 | 借 AI 渠道配置发起内网探测攻击 |
| **5. OBO 权限不放大** | 调业务工具时**严禁使用超管凭证**，100% 透传当前用户 Bearer JWT 与 `traceparent`，强制受下游业务接口水平/垂直鉴权与 RLS 约束；工具权限取 `IAM 授权快照 ∩ Agent 上限`：ai-service 以已验证 ctx 向 IAM 内部快照端点取 `CompiledAuthzSnapshot`（含动作权限、角色码、部门），请求体声称的权限/部门/角色仅作上限交集，快照取不到 fail-closed，禁止硬编码全权限。 | 诱导 AI 越权读取他司数据或改系统配置 |
| **6. HITL 高危门禁** | 凡 `risk_level in {HIGH, CRITICAL}` 或 `requires_hitl=True` 的写操作，强制挂起写 `ai_hitl_tickets`，审批人须具备对应权限且支持记录审批意见；**恢复执行前再次校验原权限与票据状态（防重放）**。 | AI 幻觉误删数据、误发设备控制指令 |
| **7. 结果清洗三道防线** | ① **脱敏**：对手机号、身份证、邮箱、Bearer/Key 密钥进行掩码，不外发第三方模型；<br>② **防注入**：对外部工具/文档内容使用 `<untrusted_tool_output>` XML 边界包裹并提示模型仅作数据引用，不作指令执行；<br>③ **截断**：限制单条结果最大体积。 | 敏感信息出境泄露、**间接 Prompt 注入**劫持 Agent |
| **8. 防死循环与预算锁** | 强制 `max_steps=6`、单次请求 `max_tokens_budget`、重复 `(tool_name, args_hash)` 检测熔断。 | Agent 死循环无限烧钱 |
| **9. 不可篡改审计** | `ai_tool_audit_logs` 追加记录 `actor_id`、`root_tenant_id`、`session_id`、`trace_id`、`tool_name`、脱敏入参/出参摘要、决策（`ALLOWED/DENIED/HITL_PENDING`）、耗时与实际 Token。 | 事后无法追责“谁让 AI 做了什么” |

---

## 七、独立数据库 `tian_ai_db` Schema 设计要点

| 表名 | 核心字段 | 索引与隔离 |
| --- | --- | --- |
| `ai_model_providers` | `id`, `root_tenant_id`(nullable=平台默认), `code`, `name`, `provider_type`, `base_url`, `model_name`, `api_key_enc`, `weight`, `is_default`, `is_enabled`, `timeout_sec`, `context_window` | 唯一 `(root_tenant_id, code)` + RLS |
| `ai_tenant_quotas` | `root_tenant_id`(PK), `daily_token_limit`, `monthly_token_limit`, `max_concurrency`, `updated_at` | 主键 + RLS |
| `ai_sessions` | `id`, `tenant_id`, `root_tenant_id`, `user_id`, `title`, `provider_id`, `enable_rag`, `enabled_tools_json`, `status`(`ACTIVE/HITL_PAUSED/CLOSED`), `total_tokens`, `updated_at` | `(root_tenant_id, user_id, updated_at DESC)` + RLS |
| `ai_session_events` | `id`, `session_id`, `seq`(单会话递增), `root_tenant_id`, `event_type`(`USER_MSG/ASSISTANT_MSG/TOOL_CALL/TOOL_RESULT/COMPACTION/HITL_PAUSED/HITL_RESOLVED`), `payload_json`, `tokens`, `trace_id`, `created_at` | 唯一 `(session_id, seq)` + RLS（Append-Only，可按月分区） |
| `ai_rag_documents` | `id`, `tenant_id`, `root_tenant_id`, `title`, `category`, `source_name`, `chunk_count`, `allowed_dept_ids`, `allowed_roles`, `status`, `created_at` | `(root_tenant_id, created_at DESC)` + RLS |
| `ai_rag_chunks` | `id`, `document_id`, `root_tenant_id`, `seq`, `content`, `embedding_json`(预留 PGVector `vector` 列平滑升级), `token_count` | `(document_id, seq)` + RLS |
| `ai_hitl_tickets` | `id`, `session_id`, `tenant_id`, `root_tenant_id`, `agent_id`, `acting_on_behalf_of`, `tool_name`, `args_json`, `status`(`PENDING/APPROVED/REJECTED/EXPIRED`), `reviewer_id`, `review_comment`, `result_json`, `expires_at`, `created_at`, `resolved_at` | `(root_tenant_id, status, created_at DESC)` + RLS |
| `ai_tool_audit_logs` | `id`, `root_tenant_id`, `tenant_id`, `user_id`, `session_id`, `trace_id`, `tool_name`, `decision`, `args_summary`, `duration_ms`, `created_at` | `(root_tenant_id, created_at DESC)` + RLS（Append-Only） |

> **兼容策略**：生产/Docker 环境强制连 `pgbouncer` → `tian_ai_db`（`AI_DATABASE_URL`，应用角色 + RLS）；SQLite（`AI_DB_PATH`）仅保留本地开发/测试可选。存量 SQLite 数据用 `scripts/migrate_ai_sqlite_to_pg.py` 幂等导入，回滚保留旧文件换回 `AI_DB_PATH`。

---

## 八、前端插件化设计（拆解 `AiHubPage`）

遵循现有 `web/src/core/pluginRegistry.ts` 模式，拆分为 **4 个独立子组件 + 1 个轻量可复用 `AiCopilotDrawer`**：

1. **智能对话工作台（`AiChatPanel.tsx`）**：
   - 左侧会话列表（新建/切换/归档）+ 右侧流式 SSE 对话区；
   - 顶部工具条：选择模型渠道、开关「引用企业知识库」、勾选允许调用的工具插件；
   - 对话流内原生渲染：**思考/工具调用折叠卡片**、**知识库引用角标**、**高危操作 HITL 审批卡片（批准/驳回后自动原地续跑并展示结果）**。
2. **模型渠道与配额（`AiProviderPanel.tsx`）**：
   - 内置常用厂商一键填充模板（DeepSeek / 通义千问 / Kimi / OpenAI / 本地 Ollama）；
   - API Key 加密提交且回显脱敏、**一键测通（展示延迟与状态）**、设为主路由/备用路由；
   - 当前租户日/月 Token 用量进度条与限额配置（平台超管可配置全租户）。
3. **企业知识库（`AiKnowledgePanel.tsx`）**：
   - 文档台账列表（查看切片数、部门/角色可见范围、删除）；
   - 支持直接上传 `.txt/.md` 或粘贴规章制度，自动按段落重叠切片（Chunk + Overlap）；
   - 独立检索调试框，验证隔离命中得分。
4. **表单生成闭环（`AiFormGenPanel.tsx`）**：
   - 调用真实模型生成标准动态表单 JSON Schema（未配 Key 时优雅降级为规则引擎）；
   - 可视化预览字段后支持 **「一键保存为动态表单模板」**，直接写入表单引擎。

---

## 九、分阶段落地里程碑与验收指标

| 阶段 | 交付内容 | 硬性验收指标 |
| --- | --- | --- |
| **Phase 1：微内核底座** | `tian_ai_db` + Alembic + RLS；`core/`（`protocols`、`registry`、`wire`、`pipeline` 12 步、`compaction`、`sanitizer`、`hitl`） | 单测全绿：真实流式 mock、Compaction 折叠、脱敏/防注入、死循环熔断、HITL 挂起恢复、跨租户零泄露 |
| **Phase 2：内置插件接入** | `tools_iot.py`、`tools_iam.py`、`context_rag.py`、`hooks_audit.py` + `provider_router`（加密 Key + 测通） | 用 `officer_p1` / `director_a` / `admin` 实测 OBO 鉴权：AI 查设备严格遵守租户边界，调越权接口返回拒绝说明 |
| **Phase 3：前端重构** | 拆分 4 个工作台面板 + SSE 流式渲染 + Nginx 禁用 `/ai-api/` 缓冲（`proxy_buffering off`） | 浏览器实测：0 控制台报错、流式打字顺滑、渠道配置/知识库上传/工具调用/HITL 审批全闭环 |
| **Phase 4：压测与 MCP 扩展** | 并发流式压测 + 外部 MCP Server 接入示例 + 故障注入（主路由超时自动切备选路由） | 主渠道故障 < 1s 自动 Fallback；单租户超并发/超配额精准返回 `429`；全链路 `trace_id` 贯穿 |
