# Tian-Admin 前后端插件化架构与设计模式指南

> **核心哲学：用最少的抽象换取最大的扩展性，拒绝过度设计（YAGNI / KISS）。**

---

## 一、前后端组件插件化架构

### 1. 后端插件注册中心（`BackendPluginRegistry`）
- 实现文件：`libs/tian-auth-sdk/src/tian_auth_sdk/plugin_kit.py`
- 挂载入口：`services/iam-service/src/iam_service/main.py`
- 分层模型：
  - `L0_KERNEL`：租户/组织/权限/审计/全链路追踪（核心底座，不可误关）
  - `L1_MODULE`：动态表单、审批流程、多渠道对象存储（通用中台，支持按需裁剪）
  - `L2_VERTICAL`：IoT、未来 EHS/ERP/CRM 等垂直业务（可独立进程部署或插件化挂载）
- 环境变量裁剪：`DISABLED_PLUGINS=lowcode-forms,object-storage` 即可在启动时跳过指定非内核插件。
- 运行时自省：`GET /api/v1/system/plugins` 返回当前服务已加载插件列表与启用状态。

### 2. 前端插件注册中心（`FrontendPluginRegistry`）
- 实现文件：`web/src/core/pluginRegistry.ts`
- 内置插件清单：`web/src/plugins/builtinPlugins.tsx`
- 壳层调用：`web/src/App.tsx` 仅调用 `frontendPluginRegistry.resolvePage(activeRoute)`，不再硬编码业务页面分支。
- 新增业务模块（例如未来接入 EHS 模块）只需 2 步：
  1. 在 `web/src/plugins/` 下编写插件声明（注册懒加载路由）；
  2. 在启动入口调用 `frontendPluginRegistry.register(ehsPlugin)`。

---

## 二、全局设计模式选型矩阵（只用“真正解决问题”的模式）

| 设计模式 | 在本系统中的真实落地位置 | 解决的核心痛点 |
| --- | --- | --- |
| **注册表 + 插件模式（Registry + Plugin）** | `BackendPluginRegistry`、`FrontendPluginRegistry`、IoT `ProtocolDriver` 插件包 | 消除巨型 `if/else` 与硬编码路由，新增行业模块/厂商协议满足开闭原则（OCP） |
| **责任链 / 中间件管道（Chain of Responsibility）** | APISIX → `TracingMiddleware` → `governance_middleware`（幂等 + RED 指标）→ `zero_trust_auth_middleware`（JWT + Valkey 秒级吊销）→ PostgreSQL RLS | 横切关注点（鉴权、限流、追踪、幂等、隔离）与业务代码彻底解耦 |
| **策略模式（Strategy）** | 多渠道对象存储（`RustFS`/`MinIO`/`OSS`/`COS`/`LOCAL`）、IoT 在线状态策略（`SESSION`/`HEARTBEAT`/`GATEWAY`）、审批人解析策略（用户/角色/部门/岗位） | 运行时按配置动态切换算法，同时通过不可变 `storage_config_id` 保护历史数据 |
| **适配器模式（Adapter）** | IoT 厂商协议驱动（`decode` / `encode_command`）、OIDC 身份提供方验证器（`OIDCProviderVerifier`） | 把外部异构协议/第三方 IdP 统一适配为系统内部标准模型（TSL / `OIDCClaims`） |
| **工作单元（Unit of Work）** | `deps.py` 中 `get_session`（事务边界 + 自动注入 `LOCAL` RLS GUC + 只读请求跳过 `COMMIT`） | 保证单次请求的原子性、多租户隔离安全与数据库性能 |
| **发布-订阅 / 观察者（Pub-Sub / Observer）** | NATS JetStream 领域事件、Valkey `perm_version` 吊销广播、前端 `apiClient` 错误/日志订阅 | 跨服务松耦合通信与多副本状态秒级同步 |

---

## 三、反过度设计红线（明确不做的事）

1. **不做深层类继承树**：优先用 `dataclass` / `Protocol`（鸭子类型）+ 组合，不用三层以上的抽象基类。
2. **不做重型 IoC / XML / 反射自动扫描容器**：显式 `register()` 虽然多写几行，但 IDE 跳转、排错和 AI 理解成本最低。
3. **不强行全局 CQRS / Event Sourcing**：仅在真正需要高吞吐/不可篡改的场景（`iot_telemetry` 批量异步写、`iam_audit_logs` 追加写）采用，常规 CRUD 直接用清晰同步事务。
4. **不在代码里写废话注释**：注释只写在**架构边界、安全防线、性能关键路径与防坑原因**处（解释“为什么这么做”，而不是重复代码字面意思）。
