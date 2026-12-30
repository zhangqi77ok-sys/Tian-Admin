# Tian-Admin 声明式专家 Agent 包（热插拔）底层架构设计

> **状态**：设计定稿待评审（Option A：声明式 Agent Bundle `.zip` + 渐进式披露 + MCP 外置）  
> **关联架构**：[ai_agent_harness_architecture.md](./ai_agent_harness_architecture.md) · [architecture_v2.md](./architecture_v2.md)

---

## 一、底层设计哲学（6 条第一性原理）

1. **「能力层」与「专家层」彻底解耦**
   - 底层底座只沉淀**原子能力**：模型渠道（Wire）、工具与 MCP、知识库（RAG）、数据本体（NL2DSL Ontology）、评测引擎（Eval Runner）。
   - 上层「专家 Agent」是一个**可装配、可版本化、可打包分发的能力组合包**，通过声明式引用装配底层能力，绝不在业务代码里写死专家逻辑。
2. **声明式优先，零 RCE 风险（Declarative-First）**
   - 专家 `.zip` 包内**只允许声明式资产**（`agent.yaml`、`prompt.md`、`skills/*.md`、`tools/*.json`、`eval_cases.json`），严禁携带 `.py / .sh / .js / .exe` 等可执行脚本。
   - 凡需编写自定义执行逻辑的复杂工具，统一外置为标准 **MCP Server** 或独立微服务，通过协议边界实现进程级隔离。
3. **渐进式披露 + 主 Agent 自动发现与下发（Agent-as-a-Tool）**
   - **L1 轻量目录常驻**：所有 `PUBLISHED` 且符合当前用户 RBAC 可见范围的专家，其轻量元数据（`id + name + role`）自动注入主 Agent 的上下文目录（节省 80%+ Token）。
   - **无需手动开关**：在普通对话（不选专家）中，主 Agent 通过内置元工具 **`agent.delegate(agent_id, task)`** 自动发现并按需把专业子任务下发给任意已发布专家（**包括刚刚热上传 `.zip` 发布的新专家**），且支持同一轮**并行下发多位专家**协作。
   - **L2 按需装载**：仅当某专家被用户选中、`@专家` 唤起、或被主 Agent `agent.delegate` 命中时，才在隔离沙箱中加载其完整 `prompt.md + skills/*.md`、专属模型与工具白名单。
   - **防递归死循环**：子专家执行上下文强制剥离 `agent.delegate`（或受 `agent_depth < max_depth` 硬约束），杜绝专家间互相无限委派。
4. **OBO 权限交集铁律（绝不因装包提权）**
   - 运行时最终可执行工具集合恒等于：
     $$\text{EffectiveTools} = \text{Expert.allowed\_tools} \cap \text{User.IAM\_Snapshot} \cap \text{TenantPolicy}$$
   - 任何专家包无论声明多少工具，都无法突破当前人类用户的真实 IAM 权限快照。
5. **草稿 / 发布隔离 + 评测门禁（Draft → Studio → Eval → Published）**
   - 上传 `.zip` 包或在线新建均先落为 `DRAFT`（草稿），对普通用户不可见；
   - 管理员在左右双栏 **Studio** 实时调试（Playground），并可直接运行包内自带的 `eval_cases.json` 回归评测；验收通过后点击 **发布上线（`PUBLISHED`）**。
6. **双向热插拔闭环（Import ↔ Studio ↔ Export）**
   - 既支持像 IoT 插件一样直接上传 `.zip` 免重启热加载，也支持在 Studio 在线微调后反向导出 `.zip`，一键分发到测试/生产环境或其他租户。

---

## 二、全景微内核分层架构图

严格延续 `ai-service` 四层微内核边界（`L0 core/` 零外部依赖，通过 AST 架构单测强制守护）：

```mermaid
flowchart TB
    subgraph L4["前端交互层 (Web Console)"]
        UI_Market["专家广场 (列表 / 分类 / 启停 / 上传.zip)"]
        UI_Studio["Studio 编排台 (左:声明配置 + 右:实时Playground)"]
        UI_Chat["用户端 AI 对话 (默认通用 / 卡片选专家 / @单次唤起)"]
    end

    subgraph L3["L3 接入与热插拔控制面 (api/harness_router.py)"]
        API_Pkg["热插拔接口: upload-package / export-package"]
        API_Life["生命周期: CRUD / publish / unpublish / preview-chat"]
        API_Chat["对话入口: /sessions/{id}/chat & /orchestrate"]
    end

    subgraph L0["L0 纯微内核 (core/ · 零外部依赖 · AST 强校验)"]
        K_Pkg["agent_pkg.py: .zip 校验 / 安全闸门 / 双向序列化"]
        K_Reg["registry.py: 模型 / 工具 / 上下文 / Hook 热注册表"]
        K_Intent["intent.py: L0 语义纠偏与渐进式意图路由"]
        K_Pipe["pipeline.py: 12 步标准 Agent 执行管道"]
        K_Orch["orchestrator.py: 主从多智能体并行编排器"]
        K_Sec["security.py + sanitizer.py: OBO 交集 / SSRF / 脱敏防注入"]
        K_Eval["eval.py: 确定性回归评测内核"]
    end

    subgraph L2["L2 可插拔能力插件 (plugins/)"]
        P_Sys["SystemInstruction + SemanticIntent + ExpertCatalogProvider (L1 轻量目录)"]
        P_Rag["RagContextProvider (混合检索 + 重排)"]
        P_Tools["内置工具 (IoT / IAM / NL2DSL) + 元工具 agent.delegate + 声明式 HTTP/MCP"]
        P_Audit["AuditHook + HITL 审批门禁"]
    end

    subgraph L1["L1 持久化与协议适配层 (adapters/)"]
        A_PG["PostgresSessionLedger tian_ai_db (ai_agents / ai_sessions / ai_eval_*)"]
        A_Authz["IAM AuthzSnapshotResolver (零信任权限快照)"]
        A_Wire["OpenAICompatWireAdapter (vLLM / Ollama / GLM / DeepSeek / Gemini)"]
        A_DSL["Nl2DslQueryEngine (数据本体只读问数)"]
    end

    UI_Market --> API_Pkg & API_Life
    UI_Studio --> API_Life & API_Pkg
    UI_Chat --> API_Chat

    API_Pkg --> K_Pkg
    API_Life --> K_Reg & A_PG
    API_Chat --> K_Pipe & K_Orch

    K_Pkg --> K_Reg
    K_Pipe --> K_Intent & K_Sec & P_Sys & P_Rag & P_Tools & P_Audit
    K_Orch --> K_Pipe

    P_Tools --> A_DSL
    K_Pipe --> A_Wire & A_PG
    API_Chat --> A_Authz
```

---

## 三、声明式专家包（`.zip`）规范与 6 道安全闸门

### 3.1 标准目录结构

```text
iot-patrol-v1.2.zip
├── agent.yaml          # 必需：声明式元数据、模型参数、能力挂载与 RBAC 可见性
├── prompt.md           # 必需：专职系统指令（支持 {{tenant_name}} / {{current_date}} 变量）
├── skills/             # 可选：专家专属 SOP / 领域知识片段（按需注入）
│   ├── alarm_triage.md
│   └── report_format.md
├── tools/              # 可选：声明式 HTTP / MCP 工具契约（零脚本代码）
│   └── erp_query.json
└── eval_cases.json     # 可选：自带黄金评测集（导入时自动注册到 AI 智能评测系统）
```

### 3.2 `agent.yaml` 契约示例

```yaml
id: "iot-patrol"
version: "1.2.0"
name: "IoT 智能巡检专家"
avatar: "巡"
category: "IOT"                    # IOT | DATA | RAG | LOWCODE | AUDIT | GENERAL
scope: "OPS_ROLE"                  # TENANT_ALL | OPS_ROLE | ADMIN_ONLY
role: "专职巡检设备在线率、异常告警与历史遥测趋势，输出表格化巡检报告"
model_provider_id: ""              # 留空=跟随租户默认渠道；填写=绑定专属模型渠道
fallback_provider_ids: []          # 可选：主模型 5xx/超时时自动无感降级的备用渠道链
temperature: 0.2
memory_turns: 10                   # 对话记忆窗口轮数
max_steps: 4                       # 单轮最大工具推理步数
token_budget: 8000                 # 单轮 Token 预算上限
allowed_tools:
  - "iot.list_devices"
  - "iot.list_telemetry"
  - "iot.list_alarms"
knowledge_categories:
  - "SOP"
ontology_entities:
  - "iot_device"
  - "iot_alarm"
opener: "IoT 智能巡检专家已就绪，请指定园区或设备范围。"
starters:
  - "看前十的设备数据"
  - "看看整体设备的数据趋势图"
  - "汇总最近 10 条告警"
output_schema: {}                  # 可选：无头 API /agents/{id}/invoke 的结构化 JSON 输出契约
triggers: []                       # 预留：NATS 事件触发 / Scheduler 定时无人值守触发声明
```

### 3.3 上传热加载 6 道安全闸门（全部在 L0 `core/agent_pkg.py` + `core/security.py` 完成）

| 闸门顺序 | 校验项 | 拒绝策略（Fail-Closed） |
| :--- | :--- | :--- |
| ① 压缩包体积 | 单包 ≤ 5MB，文件总数 ≤ 50 | 超限直接 `400` 拒绝 |
| ② 防解压炸弹 | 解压总大小 ≤ 10MB | 超限直接 `400` 拒绝，防止内存耗尽 |
| ③ Zip Slip 防护 | 规范化路径禁止 `..` 或绝对路径 `/` | 立即拦截并拒绝解压 |
| ④ 零可执行脚本 | 禁止 `.py/.sh/.bat/.ps1/.js/.ts/.exe/.dll/.so` 等后缀 | 声明式白名单，彻底消除 RCE |
| ⑤ 契约与 SSRF 校验 | `agent.yaml` 必填字段与正则校验；`tools/*.json` 目标 URL 强制过 `validate_outbound_url` | 禁止访问云元数据与非法协议 |
| ⑥ 隔离态落地 | 默认以 `status=DRAFT` 入库，不自动向普通用户曝光 | 必须经管理员 Studio 调试确认后显式 `publish` |

---

## 四、专家生命周期状态机

```mermaid
stateDiagram-v2
    [*] --> Validating: 上传 .zip 包 / 在线创建
    Validating --> Rejected: 安全闸门或 Schema 校验失败
    Rejected --> [*]
    Validating --> Draft: 校验通过，热注册声明式工具与评测用例
    Draft --> PlaygroundTest: Studio 右侧实时调试 (支持未保存草稿覆盖)
    PlaygroundTest --> Draft: 微调 Prompt / 挂载能力
    Draft --> EvalGate: 运行包内 eval_cases.json 回归评测
    EvalGate --> Draft: 评测未达标，继续优化
    Draft --> Published: 管理员点击「发布上线」
    EvalGate --> Published: 评测通过，发布上线
    Published --> Draft: 下架回退草稿 (对用户端隐藏)
    Published --> Exported: 一键导出 .zip 分发跨环境/跨租户
    Exported --> Published
    Draft --> [*]: 删除卸载
```

---

## 五、运行时三种对话模式调用链

用户端始终保持 **「默认极简、按需唤起、绝不强制」** 的交互原则：

```mermaid
sequenceDiagram
    actor User as 业务用户
    participant ChatUI as AI 智能助手 (前端)
    participant Router as harness_router (L3)
    participant Authz as IAM AuthzSnapshot (L1)
    participant Pipe as AgentPipeline / Orchestrator (L0)
    participant LLM as 模型渠道 (vLLM/GLM/...)

    alt 模式 A：不选专家（默认主 Agent · 自动发现并下发专家）
        User->>ChatUI: 直接输入「巡检前十台设备并结合安全SOP给处置建议」
        ChatUI->>Router: POST /sessions/{id}/chat (agent_id=null)
        Router->>Authz: 解析当前用户真实 IAM 权限快照
        Router->>Pipe: 注入 L1 已发布专家轻量目录 (id+name+role) + 元工具 agent.delegate
        Pipe->>LLM: 主 Agent 推理：自动发现匹配专家并并行发起 agent.delegate
        Note over Pipe: 子专家隔离沙箱执行（剥离 agent.delegate 防递归）<br/>ceiling = Expert.allowed_tools ∩ User.IAM_Snapshot<br/>加载完整 prompt.md + skills/*.md，透传 chart 事件
        Pipe->>LLM: 清洗并回填各专家结构化结论，主 Agent 综合收尾
        Pipe-->>ChatUI: SSE (subagent_start/done 协作卡片 + chart + Excel 表格)
    else 模式 B：显式选专家 或 输入框 @专家 单次直达
        User->>ChatUI: 选中「IoT 运维专家」或输入「@IoT运维专家 查告警」
        ChatUI->>Router: POST /sessions/{id}/chat (agent_id="iot-operator")
        Router->>Router: 校验 status==PUBLISHED 且符合 RBAC scope
        Router->>Authz: 解析当前用户真实 IAM 权限快照
        Router->>Pipe: 直达该专家（跳过主控路由）：注入 Prompt+Skills + 专属模型 + 记忆轮数<br/>ceiling = Expert.allowed_tools ∩ User.IAM_Snapshot
        Pipe->>LLM: 专职推理（严格受限于专家工具天花板）
        Pipe-->>ChatUI: SSE 流式返回
    else 模式 C：显式开启主从多轮深度编排（复杂多轮规划）
        User->>ChatUI: 开启「多轮深度编排」并输入复杂跨阶段任务
        ChatUI->>Router: POST /orchestrate
        Router->>Pipe: Lead Agent 多轮规划 → 委派已发布专家 / 动态新建临时子 Agent → 评估继续或收尾
        Pipe-->>ChatUI: asyncio.as_completed 实时推送各子 Agent 状态 + 汇总图/表
    end
```

---

## 六、解耦与扩展演进规划

| 维度 | 当前阶段（单节点生产可用） | 千万级多副本演进（零代码改写 L0） |
| :--- | :--- | :--- |
| **专家存储** | `PostgresSessionLedger`（tian_ai_db `ai_agents` 表，RLS） | 已完成：L1 适配器迁 PostgreSQL，L0 `AgentPackageManifest` 零改动；SQLite 仅本地开发/测试可选 |
| **热插拔广播** | 单进程内存 `agent_specs` + `registry` 即时更新 | 发布/上传/卸载时发 NATS `ai.agent.changed` 事件，所有副本秒级热刷新 |
| **知识库过滤** | 专家声明 `knowledge_categories`，检索层按分类过滤 | 向量库（pgvector / Qdrant）Metadata Filter 原生下推 |
| **复杂代码工具** | 声明式 HTTP 工具 + 外部标准 MCP Server | 保持进程外 MCP 隔离，永不污染主推理进程稳定性 |

---

## 七、分阶段落地清单（待你确认后执行）

1. **阶段 1 · L0 内核、专家发现与热插拔 API**
   - `core/agent_pkg.py`（`.zip` 6 道安全闸门解析 + 双向打包导出，AST 零依赖校验通过）
   - `plugins/context_expert_catalog.py`（L1 渐进式披露目录：向主 Agent 注入所有已发布专家的轻量 `id + name + role`，热上传发布后秒级可发现）
   - `plugins/tools_delegate.py`（元工具 `agent.delegate(agent_id, task)`：主 Agent 自动下发任务给已发布专家，隔离沙箱运行、剥离 `agent.delegate` 防递归、强制 OBO 权限交集、透传子专家 `chart` 与协作状态事件）
   - `adapters/pg_store.py`（`ai_agents` 等 AI 状态持久化，tian_ai_db + RLS）
   - `api/harness_router.py`（`upload-package`、`export-package`、`publish/unpublish`、`preview-chat`、`chat_stream` 专家直达与主 Agent 自动发现下发）
2. **阶段 2 · 前端 Studio 工作台与 `@` 唤起对话**
   - `AiAgentsPanel.tsx`：升级为「专家广场 + 上传/导出 `.zip` + 左右双栏 Studio 实时调试台」
   - `AiChatPanel.tsx`：升级为「默认干净通用对话 + 空白页专家卡片 + 输入框 `@` 单次唤起专家」
3. **阶段 3 · 自动化测试与端到端实测**
   - 单测覆盖：Zip Slip 拦截、`.py` 可执行脚本拦截、导入↔导出双向一致、OBO 权限交集不可提权、P0 安全测试全绿
   - 线上用 `zai-glm-5-3-flash` 实测：上传 `.zip` 包 → Studio 草稿调试 → 发布上线 → `@专家` 对话出表出图 → 导出 `.zip`
