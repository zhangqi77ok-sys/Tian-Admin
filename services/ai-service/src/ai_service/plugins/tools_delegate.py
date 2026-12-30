"""L2 元工具插件：主 Agent 自动下发任务给已发布专家（Agent-as-a-Tool）。

严格遵循 Pi + DSH（确定性安全底座）思想：
1. 动态发现：实时查询最新 `PUBLISHED` 专家注册表，刚热上传发布的新专家立即可被下发；
2. 最小权限天花板：子专家工具权限 = Expert.allowed_tools ∩ Parent.User.IAM_Snapshot，绝不提权；
3. 防递归死循环：子专家执行上下文强制剥离 `agent.delegate`，并设置 `agent_depth=1` 硬隔离；
4. 资产透传：子专家生成的确定性 `auto_charts` 会随结果返回，主管道自动透传给前端渲染。
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime
from typing import Any

from ai_service.core.agent_pkg import render_prompt_variables
from ai_service.core.contracts import AgentSpec, ModelEndpoint, RunState, ToolExecContext
from ai_service.core.pipeline import AgentPipeline


class AgentDelegateTool:
    """主 Agent 用于向任意已发布专家下发子任务的元工具插件。"""

    name = "agent.delegate"
    description = (
        "将专业子任务下发给已发布的专职专家 Agent 执行（支持同轮并行调用多位专家）。"
        "请传入目标专家的 agent_id（见系统上下文中的已发布专家目录）和清晰的子任务描述 task。"
    )
    required_permission = "*"
    risk_level = "LOW"
    requires_hitl = False
    timeout_seconds = 60.0
    input_schema: dict[str, Any] = {
        "type": "object",
        "required": ["agent_id", "task"],
        "properties": {
            "agent_id": {"type": "string", "description": "已发布专家的唯一 ID，如 iot-operator / data-analyst"},
            "task": {"type": "string", "description": "分配给该专家的具体可执行子任务描述"},
        },
    }

    def __init__(
        self,
        *,
        get_pipeline_fn: Callable[[], AgentPipeline],
        get_expert_fn: Callable[[str], tuple[AgentSpec, dict[str, Any]] | None],
        resolve_endpoint_fn: Callable[[str, str | None], ModelEndpoint | None],
    ) -> None:
        self._get_pipeline = get_pipeline_fn
        self._get_expert = get_expert_fn
        self._resolve_endpoint = resolve_endpoint_fn

    async def execute(self, args: dict[str, Any], ctx: ToolExecContext) -> dict[str, Any]:
        agent_id = str(args.get("agent_id") or "").strip()
        task_text = str(args.get("task") or "").strip()
        if not agent_id or not task_text:
            return {"error": "agent_id 与 task 均不能为空"}

        found = self._get_expert(agent_id)
        if found is None:
            return {"error": f"专家 Agent「{agent_id}」不存在或未发布"}
        spec, meta = found
        if not meta.get("enabled", True):
            return {"error": f"专家 Agent「{spec.name}」当前处于草稿/停用状态，无法下发"}

        expert_pid = str(meta.get("model_provider_id") or "").strip() or None
        endpoint = self._resolve_endpoint(ctx.root_tenant_id, expert_pid)
        if endpoint is None:
            return {"error": "未找到可用的模型渠道，无法调度该专家"}

        # 最小权限天花板：剥离 agent.delegate 防止递归死循环，并与父级上限取交集
        safe_tools = frozenset(t for t in spec.allowed_tools if t != self.name)
        ceiling = (
            (ctx.agent_tool_ceiling & safe_tools)
            if ctx.agent_tool_ceiling is not None
            else safe_tools
        )
        sub_ctx = replace(ctx, agent_tool_ceiling=ceiling)

        # 渲染运行时动态变量（{{tenant_name}} / {{current_date}} / {{user_id}}）
        tpl_vars = {
            "tenant_id": ctx.tenant_id,
            "tenant_name": ctx.tenant_id,
            "user_id": ctx.user_id,
            "current_date": datetime.now(UTC).strftime("%Y-%m-%d"),
        }
        rendered_prompt = render_prompt_variables(spec.system_prompt, tpl_vars)
        skill_blocks = [
            f"### Skill: {sk.get('name', 'SOP')}\n{render_prompt_variables(str(sk.get('content', '')), tpl_vars)}"
            for sk in (meta.get("skills") or [])
            if isinstance(sk, dict) and sk.get("content")
        ]
        skills_text = ("\n\n【专属业务技能】\n" + "\n\n".join(skill_blocks)) if skill_blocks else ""

        sub_state = RunState(
            session_id=f"{ctx.session_id}::delegate::{spec.id}::{uuid.uuid4().hex[:6]}",
            agent_id=spec.id,
            agent_version=spec.version,
            user_input=task_text,
            ctx=sub_ctx,
            endpoint=endpoint,
            enable_rag=True,
            enabled_tools=set(ceiling),
            max_steps=spec.max_steps,
            token_budget=spec.token_budget,
            agent_depth=1,
            max_agent_depth=1,
            messages=[
                {
                    "role": "system",
                    "content": f"【当前专家身份：{spec.name}】\n职责范围：{spec.role}\n专职指令：{rendered_prompt}{skills_text}",
                }
            ],
        )

        sub_tools_used: list[str] = []
        sub_charts: list[dict[str, Any]] = []
        pipeline = self._get_pipeline()

        async def _collect() -> None:
            async for ev in pipeline.run(sub_state):
                if ev.type == "tool_start" and ev.data.get("tool"):
                    sub_tools_used.append(str(ev.data["tool"]))
                elif ev.type == "chart":
                    sub_charts.append(ev.data)

        try:
            await asyncio.wait_for(_collect(), timeout=self.timeout_seconds - 2.0)
        except TimeoutError:
            return {
                "agent_id": spec.id,
                "agent_name": spec.name,
                "status": "TIMEOUT",
                "error": f"专家「{spec.name}」执行超时",
            }
        except Exception as exc:
            return {
                "agent_id": spec.id,
                "agent_name": spec.name,
                "status": "ERROR",
                "error": f"专家「{spec.name}」执行异常: {exc}",
            }

        return {
            "agent_id": spec.id,
            "agent_name": spec.name,
            "status": "COMPLETED",
            "tools_used": sub_tools_used,
            "steps_used": sub_state.step,
            "tokens_used": sub_state.total_tokens,
            "answer": sub_state.final_text,
            "charts": sub_charts,
        }
