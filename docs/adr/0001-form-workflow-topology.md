# ADR 0001：表单与工作流拓扑——IAM 内嵌版为唯一事实来源，独立服务已删除

- 状态：已接受（2026-12-29）
- 范围：`services/form-service`、`services/workflow-service` 与 IAM 内嵌的
  `api/form_router.py`、`api/workflow_router.py` 两套实现

## 背景（核实于 2026-12-29 的 main）

仓库里表单/工作流有两套实现，数据互不相通：

| | IAM 内嵌版 | 独立服务版 |
|---|---|---|
| 入口 | `/iam-api/api/v1/forms/*`、`/iam-api/api/v1/workflows/*` | `/form-v2-api/*`、`/workflow-v2-api/*`（nginx/APISIX） |
| 端点 | 表单 9 个 + 工作流 12 个（定义 CRUD/发布、单据、实例、待办/已办、撤回） | 表单 5 个 + 工作流 5 个（无发布/删除/撤回/已办） |
| 调用方 | 前端全部页面（FormManagePage、WorkflowManagePage、WorkflowTasksPage、AiFormGenPanel） | 无前端调用；仅 `scripts/deep_live_verification.py` 与测试 |
| 存储 | IAM 库，RLS 覆盖，迁移管理 | 独立库（`FORM_DATABASE_URL`/`WORKFLOW_DATABASE_URL`），`AUTO_CREATE_SCHEMA` 建表 |
| 启动 | 默认启动 | Compose `profiles: ["v2-split"]`，默认不启动 |

两套实现之间还有硬耦合证明它们本是一体：IAM 表单填报后在同一会话内直接调用
`start_workflow_instance` 发起审批，工作流状态变化在同一事务里回写单据状态
（`_sync_form_record_status`）。拆成独立服务后，这条链要改成跨服务调用 +
事件对账，而收益（独立扩缩）目前没有任何负载证据支撑。

双实现的实际代价已经发生：P0 守卫要在两套端点上各做一遍（低代码定义守卫、
单据/任务归属校验、下游 ctx 身份校验），功能只在一套里长（发布/撤回/已办
只在 IAM 版），另一套靠 `v2-split` profile 藏着但仍要维护依赖与测试。

独立服务版有三个值得保留的**设计**（不是服务本身）：安全公式求值
（`form_service/formula.py`）、单据弹性索引槽（`str_1..10` 等）、事务性
Outbox。它们将来若需要，应作为 IAM 内模块/组件落地，而不是以第二套
服务的形式复活。

## 决策

1. **IAM 内嵌版是表单/工作流的唯一事实来源**（模块化单体核心：IAM + 表单 +
   工作流同进程、同库、按租户 RLS 隔离）。新功能只往这里加。
2. **独立 form-service/workflow-service 冻结**：不再加功能、不再接新调用方；
   只允许为删除做准备的改动。前端不得直连 `/form-v2-api`、`/workflow-v2-api`
   （`tests/test_p2_topology_adr.py` 守卫），Compose 中不得移出 `v2-split`
   profile 进入默认启动。
3. **分阶段删除**（每阶段独立合入、测试全绿）：
   - 阶段 A（本 ADR）：决策落档 + 守卫测试。
   - 阶段 B：摘除网关与前端白名单中的 v2 路由（nginx、APISIX、
     `formActions.ts` 的安全 URL 白名单），`dev_server.py` 不再拉起两服务。（已完成，2026-12-29）
   - 阶段 C：删除 `services/form-service`、`services/workflow-service`、
     Compose 的 v2-split 服务、workspace 成员与相关测试（下游 ctx 测试中
     针对独立服务的部分随之删除，IAM 版守卫测试保留）；README 与架构文档
     同步为单实现口径。（已完成，2026-12-29：独立服务、Compose
     v2-split、workspace 成员、独立库初始化与相关测试均已删除）
   - 删除前若发现有真实部署在用 v2 路由，先做数据迁移评估再删，不静默丢数据。
4. **重新拆分的触发条件**（满足任一再写新 ADR 评估）：表单单据或工作流实例
   的写入量使 IAM 库成为可测瓶颈；出现必须独立扩缩/独立发布的组织边界；
   需要跨系统编排（如 Temporal 级持久执行）且进程内实现已被证明不够。
   拆分时按模块边界（form/workflow 已是独立 router + 服务层）整体迁出，
   不再新建第二套平行实现。

## 后果

- 正面：守卫、分页、缓存等横切改动只做一遍；部署默认拓扑与代码事实一致；
  后续巨型文件拆分（workflow_router 1059 行等）只需拆一套。
- 负面/风险：放弃「已拆好的微服务」叙事；若将来触发重新拆分，需要再付
  一次迁出成本——但模块边界清晰时该成本远低于长期维护双实现。
- iot-service、ai-service、scheduler-service 不受本 ADR 影响：它们有真实
  调用方与独立数据面（遥测、AI 会话账本），继续独立。
