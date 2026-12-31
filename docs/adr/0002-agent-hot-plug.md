# ADR 0002：AI Agent 热插拔契约

- 状态：已接受（2026-12-30，用户方向「AI 做成热插拔形式，通过新增可以添加不同的 agent」）
- 底座：继续 Pi + DSH 路线，复用 ai-service 的 HarnessRegistry 与 append-only 会话事件账本，不另起炉灶。

## 背景

既有实现已有声明式专家包（.zip：agent.yaml + prompt.md + skills + tools + eval_cases）
热导入、publish/unpublish/toggle 与导出，但契约不完整：版本无校验可静默降级覆盖、
无热注销端点（持久层 delete_agent 已存在却没接线）、fallback 模型渠道在导入与
重启后丢失、无健康检查，坏引用（不存在的工具/渠道）要到运行时才暴露。

## 决策

1. **声明式清单即插件契约**：manifest 字段为 id / version（语义化 X.Y.Z）/ name /
   role / system_prompt / category / scope / capabilities（能力声明，如 `iot.read`）/
   allowed_tools / model_provider_id + fallback_provider_ids（模型策略）/
   temperature / memory_turns / max_steps / token_budget / skills / declarative_tools /
   eval_cases。包内严禁可执行脚本，入口只能是声明式配置与受 SSRF 校验的 HTTP 工具；
   跨服务/第三方扩展走进程外协议（HTTP/MCP/Webhook），不在主进程热加载代码。
2. **热注册/注销/启停不重启**：upload-package 热注册（默认草稿）、publish/unpublish/
   toggle 启停、DELETE /agents/{id} 热注销（注册表与持久化同步移除）。
3. **版本门禁**：同 id 只允许同版重装或升级；降级覆盖返回 409，确需回滚先删除再导入。
   version/category/scope 枚举在导入期校验，写错直接拒绝，不静默降级成默认值。
4. **健康检查**：GET /agents/{id}/health 返回 healthy / degraded / disabled 及
   missing_tools / missing_providers，坏引用在调用前可观测。
5. **权限不放大**：Agent 的 allowed_tools 只是天花板，实际可用工具仍与终端用户
   IAM 权限快照取交集二次过滤；capabilities 只作目录检索与声明，不授予权限。
6. **持久化完整**：capabilities 与 fallback_provider_ids 随 Agent 一并落盘、重启恢复、
   导出包往返不丢。

## 后续增量

- ~~会话事件账本记录 agent_id + agent_version~~（已完成：账本事件列 + 管道/编排透传，旧库自动补列）。
- 前端 Studio 接入健康状态与删除入口。
- ~~capabilities 目录检索~~（已完成：GET /agents 支持 capability/category/keyword 三条件 AND 检索）；按能力推荐 Agent 待后续。

## 已知边界

- 内置默认专家全部删除且持久化为空时，重启会重新种入默认专家（种子语义）；
  只删部分则保持删除。
- 热注销不删除包内注册的声明式 HTTP 工具（可能被其他 Agent 共用），
  工具生命周期单独管理。
