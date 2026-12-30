"""L0 主从多智能体编排内核（MultiAgentOrchestrator）。

严格遵循微内核分层：零 FastAPI / SQLAlchemy / httpx 依赖。

执行模型（Lead Agent → Delegate / Spawn Sub-Agent → Evaluate → Continue or Finish）：
1. 主 Agent（Lead）接收用户目标、已注册专职子 Agent 清单与可用工具集合；
2. 主 Agent 输出结构化 JSON 决策：
   - `{"action": "delegate", "thought": "...", "tasks": [{"agent_id": "...", "task": "...", "spawn": {...}}]}`
     （既可委派给现有专职子 Agent，也可按需临时新建一个受权限天花板约束的动态子 Agent）
   - `{"action": "finish", "thought": "...", "final_answer": "..."}`
3. 并发执行子 Agent（受信号量、单子 Agent 超时、共享 Token 预算、递归深度三重隔离）；
   **最小权限铁律**：动态新建的子 Agent 工具权限 = 请求工具 ∩ 父级允许工具，绝不可能提权！
4. 将清洗后的子 Agent 结构化摘要回填主 Agent；
5. 主 Agent 决定继续下一轮委派还是收尾输出最终综合答案；
6. 全程写入 Append-Only 审计账本（ORCHESTRATION_DECISION / SUBAGENT_START / SUBAGENT_END）。
"""

from __future__ import annotations

import asyncio
import json
import re
import uuid
from collections.abc import AsyncIterator
from dataclasses import replace
from typing import Any

from ai_service.core.contracts import (
    AgentSpec,
    EventType,
    ModelEndpoint,
    PipelineEvent,
    RunState,
    SubAgentResult,
    ToolExecContext,
)
from ai_service.core.pipeline import AgentPipeline
from ai_service.core.protocols import HitlGate, SessionLedger
from ai_service.core.registry import HarnessRegistry
from ai_service.core.sanitizer import sanitize_tool_output

_JSON_BLOCK_RE = re.compile(r"```(?:json)?\s*(\{[\s\S]*?\})\s*```", re.IGNORECASE)


def _extract_decision_json(raw_text: str) -> dict[str, Any]:
    """容错解析主 Agent 输出的决策 JSON（兼容 ```json 代码块或前后附带文字）。"""
    text = raw_text.strip()
    if not text:
        return {"action": "finish", "thought": "模型未返回内容", "final_answer": ""}

    # 1. 直接解析
    try:
        obj = json.loads(text)
        if isinstance(obj, dict) and obj.get("action") in ("delegate", "finish"):
            return obj
    except Exception:
        pass

    # 2. 提取 Markdown 代码块
    m = _JSON_BLOCK_RE.search(text)
    if m:
        try:
            obj = json.loads(m.group(1))
            if isinstance(obj, dict) and obj.get("action") in ("delegate", "finish"):
                return obj
        except Exception:
            pass

    # 3. 尝试提取最外层 {...}
    start = text.find("{")
    end = text.rfind("}")
    if start != -1 and end > start:
        try:
            obj = json.loads(text[start : end + 1])
            if isinstance(obj, dict) and obj.get("action") in ("delegate", "finish"):
                return obj
        except Exception:
            pass

    # 4. 模型直接输出自然语言时，视为 finish（避免因格式抖动丢掉答案）
    return {"action": "finish", "thought": "模型直接给出最终答复", "final_answer": text}


def _build_lead_system_prompt(specs: list[AgentSpec], available_tools: list[str], round_idx: int, max_rounds: int) -> str:
    catalog_lines = [
        f"- `{s.id}`（{s.name}）：{s.role}；可用工具={sorted(s.allowed_tools) or ['无']}"
        for s in specs
    ]
    catalog_text = "\n".join(catalog_lines) if catalog_lines else "- （暂无预置子 Agent，可动态新建）"
    tools_text = ", ".join(available_tools) if available_tools else "无"
    return (
        "你是 Tian-Admin 平台的「主控编排 Agent（Lead Agent）」。你的职责是拆解任务、委派专职子 Agent 或按需临时新建子 Agent 并行完成任务，"
        "然后评估结果决定【继续委派下一轮】还是【综合收尾完成】。\n\n"
        f"当前轮次：第 {round_idx} / {max_rounds} 轮。\n"
        f"可用工具全集（子 Agent 只能在这个集合内取子集，禁止编造不存在的工具）：{tools_text}\n\n"
        f"已注册的专职子 Agent：\n{catalog_text}\n\n"
        "请严格只输出一个 JSON 对象，不要附加多余解释。格式二选一：\n"
        "1) 委派子任务：\n"
        '{"action": "delegate", "thought": "你的分析与拆解思路", "tasks": ['
        '{"agent_id": "已注册id或新id", "task": "清晰可执行的具体子任务", '
        '"spawn": {"name": "可选-新建Agent名", "role": "职责描述", "system_prompt": "专职指令", "allowed_tools": ["工具名"]}}'
        "]}\n"
        "2) 任务已充分完成，收尾回答：\n"
        '{"action": "finish", "thought": "评估说明", "final_answer": "面向用户的完整 Markdown 最终回答"}'
    )


class MultiAgentOrchestrator:
    """主从多智能体编排器：支持预置子 Agent 委派、动态创建临时子 Agent、并行执行、最小权限隔离与多轮决策。"""

    def __init__(
        self,
        *,
        registry: HarnessRegistry,
        ledger: SessionLedger,
        pipeline: AgentPipeline,
        specs: dict[str, AgentSpec] | None = None,
        hitl_gate: HitlGate | None = None,
        max_rounds: int = 3,
        max_spawned_per_run: int = 4,
        max_parallel_subagents: int = 3,
    ) -> None:
        self.registry = registry
        self.ledger = ledger
        self.pipeline = pipeline
        self.specs: dict[str, AgentSpec] = dict(specs or {})
        self.hitl_gate = hitl_gate
        self.max_rounds = max(1, min(max_rounds, 6))
        self.max_spawned_per_run = max(1, min(max_spawned_per_run, 8))
        self.max_parallel_subagents = max(1, min(max_parallel_subagents, 6))

    def _resolve_subagent_spec(
        self,
        raw_task: dict[str, Any],
        *,
        parent_tools: frozenset[str],
        spawned_count: int,
    ) -> tuple[AgentSpec | None, bool, str]:
        """解析并校验子 Agent 规格（强制执行工具最小权限交集）。"""
        agent_id = str(raw_task.get("agent_id") or "").strip()
        spawn_cfg = raw_task.get("spawn")

        if agent_id in self.specs and not spawn_cfg:
            base = self.specs[agent_id]
            scoped_tools = base.allowed_tools & parent_tools
            return replace(base, allowed_tools=scoped_tools), False, ""

        # 动态创建临时子 Agent
        if spawned_count >= self.max_spawned_per_run:
            return None, False, f"已达到单次运行动态创建子 Agent 上限 ({self.max_spawned_per_run})"

        cfg = spawn_cfg if isinstance(spawn_cfg, dict) else {}
        dyn_id = agent_id or f"dyn-{uuid.uuid4().hex[:8]}"
        req_tools = cfg.get("allowed_tools") or []
        req_set = {str(t) for t in req_tools if isinstance(t, str)} if isinstance(req_tools, list) else set()
        # 最小权限铁律：动态子 Agent 只能持有父级已授权工具的子集
        scoped_tools = frozenset(req_set) & parent_tools
        spec = AgentSpec(
            id=dyn_id,
            name=str(cfg.get("name") or f"临时专员-{dyn_id}"),
            role=str(cfg.get("role") or "主 Agent 临时创建的专项执行者"),
            system_prompt=str(cfg.get("system_prompt") or f"你是专项子 Agent（{dyn_id}），请精准完成主 Agent 分配的子任务并给出结构化结论。"),
            allowed_tools=scoped_tools,
            max_steps=max(1, min(int(cfg.get("max_steps") or 4), 6)),
            token_budget=max(500, min(int(cfg.get("token_budget") or 6_000), 12_000)),
            timeout_seconds=float(cfg.get("timeout_seconds") or 45.0),
            is_dynamic=True,
        )
        return spec, True, ""

    async def _run_single_subagent(
        self,
        *,
        spec: AgentSpec,
        task_text: str,
        parent_ctx: ToolExecContext,
        endpoint: ModelEndpoint,
        session_id: str,
        remaining_budget: int,
        depth: int,
        max_depth: int,
        sem: asyncio.Semaphore,
    ) -> tuple[SubAgentResult, list[dict[str, Any]]]:
        """在独立并发槽位、硬超时与最小权限沙箱内运行单个子 Agent。"""
        if depth >= max_depth:
            return (
                SubAgentResult(
                    agent_id=spec.id,
                    agent_name=spec.name,
                    task=task_text,
                    status="ERROR",
                    summary="",
                    agent_version=spec.version,
                    is_dynamic=spec.is_dynamic,
                    error=f"超出最大子 Agent 嵌套深度 ({max_depth})",
                ),
                [],
            )
        if remaining_budget < 200:
            return (
                SubAgentResult(
                    agent_id=spec.id,
                    agent_name=spec.name,
                    task=task_text,
                    status="BUDGET_EXCEEDED",
                    summary="",
                    agent_version=spec.version,
                    is_dynamic=spec.is_dynamic,
                    error="共享 Token 预算已耗尽",
                ),
                [],
            )

        async with sem:
            sub_ctx = replace(
                parent_ctx,
                agent_tool_ceiling=(
                    (parent_ctx.agent_tool_ceiling & spec.allowed_tools)
                    if parent_ctx.agent_tool_ceiling is not None
                    else spec.allowed_tools
                ),
            )
            sub_state = RunState(
                session_id=f"{session_id}::sub::{spec.id}::{uuid.uuid4().hex[:6]}",
                agent_id=spec.id,
                agent_version=spec.version,
                user_input=task_text,
                ctx=sub_ctx,
                endpoint=endpoint,
                enable_rag=True,
                enabled_tools=set(spec.allowed_tools),
                max_steps=spec.max_steps,
                token_budget=min(spec.token_budget, remaining_budget),
                agent_depth=depth + 1,
                max_agent_depth=max_depth,
                messages=[{"role": "system", "content": spec.system_prompt}],
            )
            sub_charts: list[dict[str, Any]] = []

            async def _collect() -> None:
                async for ev in self.pipeline.run(sub_state):
                    if ev.type == "chart":
                        sub_charts.append(ev.data)

            try:
                await asyncio.wait_for(_collect(), timeout=spec.timeout_seconds)
                raw_summary = sub_state.final_text or "（子 Agent 未产生文本结论）"
                _, wrapped = sanitize_tool_output(f"subagent:{spec.id}", {"summary": raw_summary})
                return (
                    SubAgentResult(
                        agent_id=spec.id,
                        agent_name=spec.name,
                        task=task_text,
                        status="COMPLETED",
                        summary=wrapped,
                        tokens_used=sub_state.total_tokens,
                        steps_used=sub_state.step,
                        citations=list(sub_state.rag_citations),
                        agent_version=spec.version,
                        is_dynamic=spec.is_dynamic,
                    ),
                    sub_charts,
                )
            except TimeoutError:
                return (
                    SubAgentResult(
                        agent_id=spec.id,
                        agent_name=spec.name,
                        task=task_text,
                        status="TIMEOUT",
                        summary="",
                        tokens_used=sub_state.total_tokens,
                        steps_used=sub_state.step,
                        agent_version=spec.version,
                        is_dynamic=spec.is_dynamic,
                        error=f"子 Agent 执行超时 ({spec.timeout_seconds}s)",
                    ),
                    sub_charts,
                )
            except Exception as exc:
                return (
                    SubAgentResult(
                        agent_id=spec.id,
                        agent_name=spec.name,
                        task=task_text,
                        status="ERROR",
                        summary="",
                        tokens_used=sub_state.total_tokens,
                        steps_used=sub_state.step,
                        agent_version=spec.version,
                        is_dynamic=spec.is_dynamic,
                        error=f"子 Agent 执行异常: {exc}",
                    ),
                    sub_charts,
                )

    async def run(
        self,
        *,
        user_input: str,
        ctx: ToolExecContext,
        endpoint: ModelEndpoint,
        session_id: str,
        total_token_budget: int = 24_000,
        parent_enabled_tools: set[str] | None = None,
        max_agent_depth: int = 2,
    ) -> AsyncIterator[PipelineEvent]:
        """执行完整「主 Agent 规划 → 委派/新建子 Agent → 评估继续或收尾」编排流。"""
        adapter = self.registry.get_model(endpoint.provider_type)
        if adapter is None:
            yield PipelineEvent(type="error", data={"message": f"未注册模型适配器: {endpoint.provider_type}"})
            return

        # 父级工具天花板：所有子 Agent 只能在父级允许的集合内取子集
        all_registered = {t.name for t in self.registry.list_tools(parent_enabled_tools)}
        if ctx.agent_tool_ceiling is not None:
            parent_tools = frozenset(all_registered & ctx.agent_tool_ceiling)
        else:
            parent_tools = frozenset(all_registered)

        await self.ledger.append(
            session_id=session_id,
            root_tenant_id=ctx.root_tenant_id,
            event_type=EventType.USER_MESSAGE,
            payload={"content": user_input, "mode": "multi_agent_orchestration"},
            trace_id=ctx.trace_id,
        )

        history: list[dict[str, Any]] = []
        all_results: list[SubAgentResult] = []
        all_citations: list[dict[str, Any]] = []
        all_charts: list[dict[str, Any]] = []
        tokens_used = 0
        spawned_count = 0
        final_answer = ""
        halted_reason: str | None = None
        sem = asyncio.Semaphore(self.max_parallel_subagents)

        for round_idx in range(1, self.max_rounds + 1):
            if tokens_used >= total_token_budget:
                halted_reason = "TOKEN_BUDGET_EXCEEDED"
                break

            lead_sys = _build_lead_system_prompt(
                list(self.specs.values()),
                sorted(parent_tools),
                round_idx,
                self.max_rounds,
            )
            if round_idx == 1:
                lead_user = f"用户目标：{user_input}"
            else:
                digest = [
                    {
                        "agent_id": r.agent_id,
                        "agent_name": r.agent_name,
                        "is_dynamic": r.is_dynamic,
                        "status": r.status,
                        "task": r.task,
                        "summary": r.summary[:1200] if r.summary else r.error,
                    }
                    for r in all_results
                ]
                lead_user = (
                    f"用户原始目标：{user_input}\n\n"
                    f"已完成子任务结果（共 {len(all_results)} 项）：\n{json.dumps(digest, ensure_ascii=False)}\n\n"
                    "请评估是否还需要继续委派/新建子 Agent；若信息已足够，请返回 action=finish 并给出完整最终答案。"
                )

            messages = [{"role": "system", "content": lead_sys}, *history, {"role": "user", "content": lead_user}]
            lead_chunks: list[str] = []
            async for ch in adapter.stream_chat(endpoint=endpoint, messages=messages, tools=[]):
                if ch.kind == "text_delta" and ch.text:
                    lead_chunks.append(ch.text)
                elif ch.kind == "usage":
                    tokens_used += ch.prompt_tokens + ch.completion_tokens

            raw_lead = "".join(lead_chunks)
            decision = _extract_decision_json(raw_lead)
            action = str(decision.get("action") or "finish")
            thought = str(decision.get("thought") or "")

            await self.ledger.append(
                session_id=session_id,
                root_tenant_id=ctx.root_tenant_id,
                event_type=EventType.ORCHESTRATION_DECISION,
                payload={"round": round_idx, "action": action, "thought": thought},
                trace_id=ctx.trace_id,
            )
            yield PipelineEvent(
                type="orchestration_decision",
                data={"round": round_idx, "action": action, "thought": thought},
            )

            if action == "finish" or not isinstance(decision.get("tasks"), list) or not decision["tasks"]:
                final_answer = str(decision.get("final_answer") or raw_lead).strip()
                break

            # 解析并委派 / 新建子 Agent
            scheduled: list[tuple[AgentSpec, str]] = []
            for raw_task in decision["tasks"][: self.max_parallel_subagents]:
                if not isinstance(raw_task, dict):
                    continue
                task_text = str(raw_task.get("task") or "").strip()
                if not task_text:
                    continue
                spec, is_new, err = self._resolve_subagent_spec(
                    raw_task,
                    parent_tools=parent_tools,
                    spawned_count=spawned_count,
                )
                if spec is None:
                    yield PipelineEvent(
                        type="subagent_done",
                        data={"round": round_idx, "agent_id": "rejected", "status": "ERROR", "error": err},
                    )
                    continue
                if is_new:
                    spawned_count += 1
                scheduled.append((spec, task_text))
                await self.ledger.append(
                    session_id=session_id,
                    root_tenant_id=ctx.root_tenant_id,
                    event_type=EventType.SUBAGENT_START,
                    payload={
                        "round": round_idx,
                        "agent_id": spec.id,
                        "agent_version": spec.version,
                        "agent_name": spec.name,
                        "is_dynamic": spec.is_dynamic,
                        "allowed_tools": sorted(spec.allowed_tools),
                        "task": task_text,
                    },
                    trace_id=ctx.trace_id,
                    agent_id=spec.id, agent_version=spec.version,
                )
                yield PipelineEvent(
                    type="subagent_start",
                    data={
                        "round": round_idx,
                        "agent_id": spec.id,
                        "agent_name": spec.name,
                        "role": spec.role,
                        "is_dynamic": spec.is_dynamic,
                        "allowed_tools": sorted(spec.allowed_tools),
                        "task": task_text,
                    },
                )

            if not scheduled:
                final_answer = thought or "未生成有效的可执行子任务。"
                break

            # 并行执行本轮子 Agent，使用 as_completed 让每个子 Agent 完成即刻推送（不等最慢的）
            remaining = max(0, total_token_budget - tokens_used)
            tasks = [
                asyncio.create_task(
                    self._run_single_subagent(
                        spec=spec,
                        task_text=task_text,
                        parent_ctx=ctx,
                        endpoint=endpoint,
                        session_id=session_id,
                        remaining_budget=remaining // max(1, len(scheduled)),
                        depth=0,
                        max_depth=max_agent_depth,
                        sem=sem,
                    )
                )
                for spec, task_text in scheduled
            ]

            for fut in asyncio.as_completed(tasks):
                res, sub_charts = await fut
                tokens_used += res.tokens_used
                all_results.append(res)
                all_citations.extend(res.citations)
                for ch_spec in sub_charts:
                    all_charts.append(ch_spec)
                    yield PipelineEvent(type="chart", data=ch_spec)
                await self.ledger.append(
                    session_id=session_id,
                    root_tenant_id=ctx.root_tenant_id,
                    event_type=EventType.SUBAGENT_END,
                    payload={
                        "round": round_idx,
                        "agent_id": res.agent_id,
                        "agent_version": res.agent_version,
                        "status": res.status,
                        "tokens_used": res.tokens_used,
                        "steps_used": res.steps_used,
                        "error": res.error,
                    },
                    trace_id=ctx.trace_id,
                    agent_id=res.agent_id, agent_version=res.agent_version,
                    tokens=res.tokens_used,
                )
                yield PipelineEvent(
                    type="subagent_done",
                    data={
                        "round": round_idx,
                        "agent_id": res.agent_id,
                        "agent_name": res.agent_name,
                        "is_dynamic": res.is_dynamic,
                        "status": res.status,
                        "tokens_used": res.tokens_used,
                        "steps_used": res.steps_used,
                        "summary_preview": (res.summary or res.error)[:240],
                        "error": res.error,
                    },
                )

            history.append({"role": "assistant", "content": raw_lead})
        else:
            halted_reason = "MAX_ORCHESTRATION_ROUNDS"
            # 达到最大轮次时，将已完成子结果汇总给用户，避免静默丢结果
            if not final_answer and all_results:
                parts = [f"已完成 {len(all_results)} 个子任务（已达最大编排轮次）："]
                for r in all_results:
                    parts.append(f"\n### {r.agent_name}（{r.status}）\n{r.summary or r.error}")
                final_answer = "\n".join(parts)

        if final_answer or all_charts:
            if final_answer:
                yield PipelineEvent(type="token", data={"delta": final_answer})
            await self.ledger.append(
                session_id=session_id,
                root_tenant_id=ctx.root_tenant_id,
                event_type=EventType.ASSISTANT_MESSAGE,
                payload={
                    "content": final_answer,
                    "citations": all_citations,
                    "charts": all_charts,
                    "subagent_count": len(all_results),
                },
                trace_id=ctx.trace_id,
            )

        yield PipelineEvent(
            type="done",
            data={
                "session_id": session_id,
                "trace_id": ctx.trace_id,
                "mode": "multi_agent_orchestration",
                "subagent_count": len(all_results),
                "spawned_count": spawned_count,
                "total_tokens": tokens_used,
                "citations": all_citations,
                "halted_reason": halted_reason,
            },
        )
