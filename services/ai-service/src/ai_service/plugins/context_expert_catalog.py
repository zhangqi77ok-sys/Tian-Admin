"""L2 渐进式披露专家目录插件（Pi + Agent Skills 思想，priority=28）。

设计原则：
- 当用户处于主 Agent 模式（未锁定单一专家且未进入子专家递归）时，
  只注入已发布（PUBLISHED）专家的轻量 L1 摘要（id + name + role），不塞入完整 prompt.md，节省 80%+ Token；
- 管理员热上传 `.zip` 专家包并点击发布后，主 Agent 下一秒即可自动发现并调用 `agent.delegate` 下发子任务。
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from ai_service.core.contracts import ContextFragment, RunState


class ExpertCatalogProvider:
    """动态读取已发布专家目录的 L2 ContextProvider 插件。"""

    id = "expert-catalog"
    priority = 28

    def __init__(self, list_published_fn: Callable[[], list[dict[str, Any]]]) -> None:
        self._list_published = list_published_fn

    async def provide(self, state: RunState) -> ContextFragment | None:
        # 处于子专家执行（agent_depth > 0）或用户已直达指定专家时，不再注入专家目录，避免递归委派
        if state.agent_depth > 0 or state.agent_id != "tian-copilot":
            return None
        # agent.delegate 不在本轮可用工具内时不注入委派指令，否则模型
        # 会输出伪工具调用文本而不回答（综合真实评测实测）；与 RAG 的
        # enable_rag 门禁同理，指令必须与实际可用能力一致。
        if state.enabled_tools is not None and "agent.delegate" not in state.enabled_tools:
            return None
        published = self._list_published()
        if not published:
            return None

        lines = [
            "【已发布的专职专家目录（L1 摘要 · 渐进式披露）】",
            "当用户问题属于某位专家的擅长领域、或涉及跨领域协作时，可调用 `agent.delegate(agent_id, task)` 将子任务下发给对应专家（支持同轮并行下发多位专家）：",
        ]
        for ag in published:
            tools_str = ", ".join(ag.get("allowed_tools") or []) or "知识库/纯推理"
            lines.append(f"- `{ag['id']}`（{ag['name']}）：{ag['role']} [能力: {tools_str}]")

        return ContextFragment(
            source_id=self.id,
            role="system",
            content="\n".join(lines),
            priority=self.priority,
        )
