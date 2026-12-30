"""L0 12 步标准 Agent 执行管道（AgentPipeline）。

执行链路：
① 输入与守门 (on_before_run) → ② 账本追加 USER_MESSAGE → ③ 上下文注入（按 priority 升序）
→ ④ 上下文压缩与预算检查 → ⑤ 模型流式推理 → ⑥ 工具调用解析与 Schema 校验
→ ⑦ OBO 权限交集与 HITL 门禁 → ⑧ 并发/超时沙箱执行 → ⑨ 结果清洗脱敏防注入
→ ⑩ 账本回写与模型回填 → ⑪ 步数/死循环/预算控制（回 ④）→ ⑫ 收尾审计结算 (on_after_run)。
"""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import AsyncIterator
from typing import Any

from ai_service.core.compaction import compact_messages, estimate_messages_tokens
from ai_service.core.contracts import EventType, PipelineEvent, RunState, WireToolCall
from ai_service.core.protocols import HitlGate, SessionLedger
from ai_service.core.registry import HarnessRegistry
from ai_service.core.sanitizer import sanitize_tool_output
from ai_service.core.security import (
    check_obo_permission,
    make_call_signature,
    validate_tool_args,
)


class AgentPipeline:
    """无状态微内核执行器：所有状态保存在 RunState + SessionLedger 中，天然支持水平扩容。"""

    def __init__(
        self,
        *,
        registry: HarnessRegistry,
        ledger: SessionLedger,
        hitl_gate: HitlGate | None = None,
    ) -> None:
        self.registry = registry
        self.ledger = ledger
        self.hitl_gate = hitl_gate

    async def run(self, state: RunState) -> AsyncIterator[PipelineEvent]:
        """执行完整 12 步管道并通过异步生成器实时推送流式事件。"""
        run_deadline = time.monotonic() + max(5.0, float(state.wall_timeout_seconds))

        # ① 前置 Hook（配额预扣、输入长度检查、限流等；异常隔离，记录至 extras）
        for hook in self.registry.list_hooks():
            try:
                await asyncio.wait_for(hook.on_before_run(state), timeout=5.0)
            except Exception as exc:
                state.extras.setdefault("hook_errors", []).append(f"before:{hook.id}:{exc}")

        # ② 将用户输入追加至 Append-Only 事件账本
        await self.ledger.append(
            session_id=state.session_id,
            root_tenant_id=state.ctx.root_tenant_id,
            event_type=EventType.USER_MESSAGE,
            payload={"content": state.user_input, "user_id": state.ctx.user_id},
            trace_id=state.ctx.trace_id,
            agent_id=state.agent_id, agent_version=state.agent_version,
        )

        # ③ 执行 ContextProvider 插件注入上下文（固定前缀靠前命中 Prompt Cache）
        context_msgs = await self._build_context_messages(state)
        user_msg_content: Any
        if state.images:
            # OpenAI Vision 标准多模态消息体
            parts: list[dict[str, Any]] = [{"type": "text", "text": state.user_input}]
            for img_url in state.images:
                parts.append({"type": "image_url", "image_url": {"url": img_url}})
            user_msg_content = parts
        else:
            user_msg_content = state.user_input

        if not state.messages:
            state.messages = [*context_msgs, {"role": "user", "content": user_msg_content}]
        else:
            state.messages = [*context_msgs, *state.messages, {"role": "user", "content": user_msg_content}]

        adapter = self.registry.get_model(state.endpoint.provider_type)
        if adapter is None:
            err = f"未注册模型线协议适配器: {state.endpoint.provider_type}"
            state.halted_reason = err
            yield PipelineEvent(type="error", data={"message": err})
            return

        openai_tools = self.registry.export_openai_tools(state.enabled_tools)
        assistant_texts: list[str] = []

        # 主循环：受 max_steps / token_budget / wall_timeout / 死循环签名四重保护
        while state.step < state.max_steps:
            if time.monotonic() >= run_deadline:
                state.halted_reason = "WALL_TIMEOUT_EXCEEDED"
                yield PipelineEvent(
                    type="error",
                    data={"code": "WALL_TIMEOUT_EXCEEDED", "message": "已达到单次执行总超时上限"},
                )
                break
            state.step += 1

            # ④ 上下文压缩与预算检查
            state.messages, did_compact = compact_messages(
                state.messages,
                max_context_tokens=state.endpoint.context_window,
            )
            if did_compact:
                await self.ledger.append(
                    session_id=state.session_id,
                    root_tenant_id=state.ctx.root_tenant_id,
                    event_type=EventType.COMPACTION,
                    payload={"step": state.step, "est_tokens": estimate_messages_tokens(state.messages)},
                    trace_id=state.ctx.trace_id,
                    agent_id=state.agent_id, agent_version=state.agent_version,
                )
                yield PipelineEvent(type="compaction", data={"step": state.step})

            if state.total_tokens >= state.token_budget:
                state.halted_reason = "TOKEN_BUDGET_EXCEEDED"
                yield PipelineEvent(
                    type="error",
                    data={"code": "TOKEN_BUDGET_EXCEEDED", "message": "已达到单次对话 Token 预算上限"},
                )
                break

            # ⑤ 调用模型线协议流式推理（支持主备模型降级链：主模型未吐字前遇 5xx/超时自动无感切换备用渠道）
            step_text_parts: list[str] = []
            step_tool_calls: list[WireToolCall] = []
            endpoints_to_try = [state.endpoint, *(state.extras.get("fallback_endpoints") or [])]
            last_stream_err: Exception | None = None
            for ep_idx, ep in enumerate(endpoints_to_try):
                ep_adapter = self.registry.get_model(ep.provider_type) or adapter
                got_output = False
                try:
                    async for chunk in ep_adapter.stream_chat(
                        endpoint=ep,
                        messages=state.messages,
                        tools=openai_tools,
                    ):
                        if chunk.kind == "text_delta" and chunk.text:
                            got_output = True
                            step_text_parts.append(chunk.text)
                            yield PipelineEvent(type="token", data={"delta": chunk.text})
                        elif chunk.kind == "reasoning_delta" and chunk.text:
                            got_output = True
                            yield PipelineEvent(type="reasoning", data={"delta": chunk.text})
                        elif chunk.kind == "tool_call" and chunk.tool_call is not None:
                            got_output = True
                            step_tool_calls.append(chunk.tool_call)
                        elif chunk.kind == "usage":
                            state.prompt_tokens += chunk.prompt_tokens
                            state.completion_tokens += chunk.completion_tokens
                    if ep_idx > 0:
                        state.extras["active_fallback_model"] = ep.model_name
                    last_stream_err = None
                    break
                except Exception as exc:
                    last_stream_err = exc
                    # 已输出部分内容或无更多备用渠道时不再重试，直接抛出
                    if got_output or ep_idx + 1 >= len(endpoints_to_try):
                        raise
                    state.extras.setdefault("fallback_events", []).append(
                        f"{ep.model_name} 失败({type(exc).__name__})，自动切换备用渠道"
                    )
            if last_stream_err is not None:
                raise last_stream_err

            step_text = "".join(step_text_parts)
            if step_text:
                assistant_texts.append(step_text)

            # 无工具调用 → 本轮直接收尾
            if not step_tool_calls:
                state.messages.append({"role": "assistant", "content": step_text})
                break

            # 记录模型的 assistant tool_calls 消息
            state.messages.append(
                {
                    "role": "assistant",
                    "content": step_text or None,
                    "tool_calls": [
                        {
                            "id": tc.call_id,
                            "type": "function",
                            "function": {"name": tc.name, "arguments": tc.arguments_raw},
                        }
                        for tc in step_tool_calls
                    ],
                }
            )

            # ⑥~⑩ 解析、鉴权、HITL 门禁、沙箱并发执行、结果清洗、回填
            paused, events = await self._handle_tool_calls(step_tool_calls, state)
            for ev in events:
                yield ev
            if paused:
                break

            # ⑪ 若触发死循环熔断，提前结束
            if state.halted_reason == "LOOP_DETECTED":
                break
        else:
            state.halted_reason = "MAX_STEPS_REACHED"

        state.final_text = "\n".join(t for t in assistant_texts if t).strip()
        auto_charts = list(state.extras.get("auto_charts") or [])

        # 语义纠偏确定性补全：若意图明确需要趋势图且模型本轮仅查了设备列表漏调了 iot.list_telemetry，
        # 在严格经过 OBO 鉴权 + 清洗 + 账本审计的前提下，自动补查一次实时遥测并下发趋势图（零额外 LLM 耗时）
        sem_intent = state.extras.get("semantic_intent")
        if (
            sem_intent is not None
            and getattr(sem_intent, "wants_chart", False)
            and not auto_charts
            and "iot.list_telemetry" in getattr(sem_intent, "recommended_tools", ())
            and not state.halted_reason
        ):
            tel_tool = self.registry.get_tool("iot.list_telemetry")
            if tel_tool is not None and (state.enabled_tools is None or "iot.list_telemetry" in state.enabled_tools):
                allowed, _ = check_obo_permission(state.ctx, tel_tool)
                if allowed:
                    tel_args: dict[str, Any] = {"page_size": 60}
                    if getattr(sem_intent, "device_code", None):
                        tel_args["keyword"] = sem_intent.device_code
                    if make_call_signature("iot.list_telemetry", tel_args) not in state.seen_call_signatures:
                        comp_call = WireToolCall(
                            call_id=f"auto-tel-{state.step}",
                            name="iot.list_telemetry",
                            arguments_raw=json.dumps(tel_args, ensure_ascii=False),
                        )
                        _, comp_events = await self._handle_tool_calls([comp_call], state)
                        for ev in comp_events:
                            yield ev
                        auto_charts = list(state.extras.get("auto_charts") or [])

        # 防断流兜底：若模型返回空文本（如上游提前结束或工具结果过长），明确补写状态说明并推送 token，绝不出现“空白断掉”
        if not state.final_text:
            if auto_charts:
                state.final_text = "已根据实时遥测数据为您生成趋势图（见上方图表），如需查看某台设备明细或指标分析请告诉我。"
            elif state.halted_reason:
                state.final_text = f"本次执行已中止（原因：{state.halted_reason}），请缩小查询范围或稍后重试。"
            else:
                state.final_text = "模型未返回有效文本内容（可能因上下文过长或上游流提前结束），请尝试补充更具体的查询条件或重试。"
            yield PipelineEvent(type="token", data={"delta": state.final_text})

        # ⑫ 收尾审计：写入 ASSISTANT_MESSAGE 并触发后置 Hook（配额核销、审计日志、NATS 事件）
        await self.ledger.append(
            session_id=state.session_id,
            root_tenant_id=state.ctx.root_tenant_id,
            event_type=EventType.ASSISTANT_MESSAGE,
            payload={
                "content": state.final_text,
                "citations": state.rag_citations,
                "charts": auto_charts,
            },
            trace_id=state.ctx.trace_id,
            agent_id=state.agent_id, agent_version=state.agent_version,
            tokens=state.completion_tokens,
        )

        for hook in self.registry.list_hooks():
            try:
                await asyncio.wait_for(hook.on_after_run(state), timeout=5.0)
            except Exception as exc:
                state.extras.setdefault("hook_errors", []).append(f"after:{hook.id}:{exc}")

        yield PipelineEvent(
            type="done",
            data={
                "session_id": state.session_id,
                "trace_id": state.ctx.trace_id,
                "steps": state.step,
                "prompt_tokens": state.prompt_tokens,
                "completion_tokens": state.completion_tokens,
                "total_tokens": state.total_tokens,
                "citations": state.rag_citations,
                "hitl_ticket_id": state.hitl_ticket_id,
                "halted_reason": state.halted_reason,
            },
        )

    async def _build_context_messages(self, state: RunState) -> list[dict[str, Any]]:
        """并发/顺序组装上下文片段，对单个 Provider 施加强超时与故障隔离，避免 RAG 抖动拖垮对话。"""
        msgs: list[dict[str, Any]] = []
        for provider in self.registry.list_contexts_sorted():
            try:
                frag = await asyncio.wait_for(provider.provide(state), timeout=5.0)
            except Exception as exc:
                state.extras.setdefault("context_errors", []).append(f"{provider.id}:{exc}")
                continue
            if frag is not None and frag.content.strip():
                msgs.append({"role": frag.role, "content": frag.content.strip()})
        return msgs

    async def _handle_tool_calls(
        self,
        calls: list[WireToolCall],
        state: RunState,
    ) -> tuple[bool, list[PipelineEvent]]:
        emitted: list[PipelineEvent] = []
        runnable: list[tuple[WireToolCall, Any, dict[str, Any]]] = []

        for tc in calls:
            # ⑥ 解析参数 & 白名单校验
            tool = self.registry.get_tool(tc.name)
            if tool is None or (state.enabled_tools is not None and tc.name not in state.enabled_tools):
                err_msg = f"工具 {tc.name} 不存在或未在当前会话启用"
                state.messages.append({"role": "tool", "tool_call_id": tc.call_id, "content": err_msg})
                emitted.append(PipelineEvent(type="tool_result", data={"tool": tc.name, "status": "DENIED", "error": err_msg}))
                continue

            try:
                args = json.loads(tc.arguments_raw) if tc.arguments_raw else {}
                if not isinstance(args, dict):
                    raise ValueError("arguments 必须是 JSON 对象")
            except Exception as exc:
                err_msg = f"参数 JSON 解析失败: {exc}"
                state.messages.append({"role": "tool", "tool_call_id": tc.call_id, "content": err_msg})
                emitted.append(PipelineEvent(type="tool_result", data={"tool": tc.name, "status": "ERROR", "error": err_msg}))
                continue

            schema_err = validate_tool_args(tool, args)
            if schema_err:
                state.messages.append({"role": "tool", "tool_call_id": tc.call_id, "content": schema_err})
                emitted.append(PipelineEvent(type="tool_result", data={"tool": tc.name, "status": "ERROR", "error": schema_err}))
                continue

            # 死循环签名检测（同一轮内或跨轮完全相同的工具调用直接熔断）
            sig = make_call_signature(tool.name, args)
            if sig in state.seen_call_signatures:
                state.halted_reason = "LOOP_DETECTED"
                emitted.append(PipelineEvent(type="error", data={"code": "LOOP_DETECTED", "message": f"检测到重复工具调用 {tool.name}，已自动熔断"}))
                return False, emitted
            state.seen_call_signatures.add(sig)

            # ⑦ OBO 权限交集校验
            allowed, deny_reason = check_obo_permission(state.ctx, tool)
            if not allowed:
                await self.ledger.append(
                    session_id=state.session_id,
                    root_tenant_id=state.ctx.root_tenant_id,
                    event_type=EventType.TOOL_RESULT,
                    payload={"tool": tool.name, "status": "DENIED", "reason": deny_reason},
                    trace_id=state.ctx.trace_id,
                    agent_id=state.agent_id, agent_version=state.agent_version,
                )
                state.messages.append({"role": "tool", "tool_call_id": tc.call_id, "content": deny_reason})
                emitted.append(PipelineEvent(type="tool_result", data={"tool": tool.name, "status": "DENIED", "error": deny_reason}))
                continue

            # ⑦ 高危操作 HITL 人工审批中断（不阻塞协程，落库后立即返回）
            is_high_risk = tool.requires_hitl or tool.risk_level in ("HIGH", "CRITICAL")
            if is_high_risk:
                if self.hitl_gate is None:
                    deny = "未配置 HITL 审批门禁，高危工具已拒绝执行"
                    state.messages.append({"role": "tool", "tool_call_id": tc.call_id, "content": deny})
                    emitted.append(PipelineEvent(type="tool_result", data={"tool": tool.name, "status": "DENIED", "error": deny}))
                    continue
                ticket_id = await self.hitl_gate.create_ticket(
                    state=state,
                    tool_name=tool.name,
                    args=args,
                    reason=f"高危工具 {tool.name} ({tool.risk_level}) 需要人工复核批准",
                )
                state.hitl_ticket_id = ticket_id
                state.halted_reason = "HITL_PAUSED"
                await self.ledger.append(
                    session_id=state.session_id,
                    root_tenant_id=state.ctx.root_tenant_id,
                    event_type=EventType.HITL_PAUSED,
                    payload={"ticket_id": ticket_id, "tool": tool.name, "args": args},
                    trace_id=state.ctx.trace_id,
                    agent_id=state.agent_id, agent_version=state.agent_version,
                )
                emitted.append(
                    PipelineEvent(
                        type="hitl_paused",
                        data={"ticket_id": ticket_id, "tool": tool.name, "risk_level": tool.risk_level},
                    )
                )
                return True, emitted

            runnable.append((tc, tool, args))
            emitted.append(PipelineEvent(type="tool_start", data={"tool": tool.name, "call_id": tc.call_id}))
            await self.ledger.append(
                session_id=state.session_id,
                root_tenant_id=state.ctx.root_tenant_id,
                event_type=EventType.TOOL_CALL,
                payload={"call_id": tc.call_id, "tool": tool.name, "args": args},
                trace_id=state.ctx.trace_id,
                agent_id=state.agent_id, agent_version=state.agent_version,
            )

        if not runnable:
            return False, emitted

        # ⑧ 多个只读工具并发执行（并发度信号量 + 单工具硬超时隔离，互不连坐）
        sem = asyncio.Semaphore(max(1, int(state.max_tool_concurrency)))

        async def _exec_one(tc: WireToolCall, tool: Any, args: dict[str, Any]) -> tuple[WireToolCall, Any, dict[str, Any], dict[str, Any], str]:
            async with sem:
                try:
                    raw = await asyncio.wait_for(tool.execute(args, state.ctx), timeout=tool.timeout_seconds)
                    return tc, tool, args, raw, "COMPLETED"
                except TimeoutError:
                    return tc, tool, args, {"error": f"工具执行超时 ({tool.timeout_seconds}s)"}, "TIMEOUT"
                except Exception as exc:
                    return tc, tool, args, {"error": f"工具执行异常: {exc}"}, "ERROR"

        results = await asyncio.gather(*(_exec_one(tc, tool, args) for tc, tool, args in runnable))

        # ⑨ 结果清洗脱敏防注入 → ⑩ 账本回写 & 模型回填
        for tc, tool, args, raw, exec_status in results:
            for hook in self.registry.list_hooks():
                try:
                    raw = await asyncio.wait_for(hook.on_after_tool(tool.name, args, raw, state), timeout=3.0)
                except Exception as exc:
                    state.extras.setdefault("hook_errors", []).append(f"after_tool:{hook.id}:{exc}")
            masked, wrapped_for_llm = sanitize_tool_output(tool.name, raw)
            await self.ledger.append(
                session_id=state.session_id,
                root_tenant_id=state.ctx.root_tenant_id,
                event_type=EventType.TOOL_RESULT,
                payload={"call_id": tc.call_id, "tool": tool.name, "status": exec_status, "output": masked},
                trace_id=state.ctx.trace_id,
                agent_id=state.agent_id, agent_version=state.agent_version,
            )
            state.messages.append({"role": "tool", "tool_call_id": tc.call_id, "content": wrapped_for_llm})
            emitted.append(
                PipelineEvent(
                    type="tool_result",
                    data={"tool": tool.name, "call_id": tc.call_id, "status": exec_status},
                )
            )
            # 确定性自动图表：若工具返回真实 series_by_metric 时序数据，立即下发 chart 事件，不依赖模型手写 JSON
            if exec_status == "COMPLETED" and isinstance(raw, dict) and isinstance(raw.get("series_by_metric"), dict):
                sbm = raw["series_by_metric"]
                time_set: set[str] = set()
                series_maps: list[tuple[str, dict[str, float]]] = []
                for mk, pts in sbm.items():
                    if not isinstance(pts, list) or not pts:
                        continue
                    val_by_t: dict[str, float] = {}
                    unit = ""
                    for pt in pts:
                        if not isinstance(pt, dict):
                            continue
                        t = str(pt.get("time") or "")
                        if not t:
                            continue
                        try:
                            val_by_t[t] = float(pt.get("value"))
                            time_set.add(t)
                            if pt.get("unit"):
                                unit = str(pt["unit"])
                        except (TypeError, ValueError):
                            continue
                    if val_by_t:
                        label = f"{mk}({unit})" if unit else str(mk)
                        series_maps.append((label, val_by_t))
                all_times = sorted(time_set)
                series_list = [
                    {"name": label, "data": [val_by_t.get(t, 0) for t in all_times]}
                    for label, val_by_t in series_maps
                ]
                if all_times and series_list:
                    kw = str(raw.get("keyword") or "").strip()
                    chart_spec = {
                        "type": "line",
                        "title": f"{kw} 历史数据趋势图" if kw else "设备历史数据趋势图",
                        "xAxis": all_times,
                        "series": series_list,
                    }
                    state.extras.setdefault("auto_charts", []).append(chart_spec)
                    emitted.append(PipelineEvent(type="chart", data=chart_spec))
            # 透传由 agent.delegate 下发给子专家后生成的真实趋势图
            if exec_status == "COMPLETED" and isinstance(raw, dict) and isinstance(raw.get("charts"), list):
                for ch_spec in raw["charts"]:
                    if isinstance(ch_spec, dict) and ch_spec.get("xAxis") and ch_spec.get("series"):
                        state.extras.setdefault("auto_charts", []).append(ch_spec)
                        emitted.append(PipelineEvent(type="chart", data=ch_spec))

        return False, emitted
