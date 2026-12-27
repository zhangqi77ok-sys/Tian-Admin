"""L2 语义纠偏上下文插件（priority=25，紧随 system-base 之后注入）。

将 L0 `analyze_semantic_intent` 的结构化纠偏结果注入模型上下文，
显著提升中小参数模型对「前十的设备数据」「整体趋势」等口语表达的工具命中率与出图率。
"""

from __future__ import annotations

from ai_service.core.contracts import ContextFragment, RunState
from ai_service.core.intent import analyze_semantic_intent


class SemanticIntentProvider:
    """可插拔语义纠偏 ContextProvider。"""

    id = "semantic-intent"
    priority = 25

    async def provide(self, state: RunState) -> ContextFragment | None:
        intent = analyze_semantic_intent(state.user_input)
        state.extras["semantic_intent"] = intent
        hint = intent.to_prompt_hint()
        if not hint:
            return None
        return ContextFragment(
            source_id=self.id,
            role="system",
            content=hint,
            priority=self.priority,
        )
