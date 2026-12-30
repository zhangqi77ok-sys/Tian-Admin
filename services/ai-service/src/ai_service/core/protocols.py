"""L0 插件接口契约（基于 Python Protocol 结构化子类型）。

设计原则：
- 用 Protocol 鸭子类型替代深层基类继承，第三方或业务团队实现所需方法即可插拔；
- 后续新增「知识库」「问数」「EHS 业务工具」「新模型厂商」只需实现对应 Protocol 并注册。
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any, Protocol, runtime_checkable

from ai_service.core.contracts import (
    ContextFragment,
    EventType,
    LedgerEvent,
    ModelEndpoint,
    QueryResult,
    RagSnippet,
    RunState,
    ToolExecContext,
    WireChunk,
)


@runtime_checkable
class ModelWireAdapter(Protocol):
    """模型线协议适配器契约：统一流式响应，屏蔽各家 SDK 差异。"""

    provider_type: str

    def stream_chat(
        self,
        *,
        endpoint: ModelEndpoint,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
    ) -> AsyncIterator[WireChunk]: ...


@runtime_checkable
class ToolPlugin(Protocol):
    """Agent 工具插件契约：任何业务模块实现此契约即可安全接入工具总线。"""

    name: str
    description: str
    input_schema: dict[str, Any]
    required_permission: str
    risk_level: str  # "LOW" | "MEDIUM" | "HIGH" | "CRITICAL"
    requires_hitl: bool
    timeout_seconds: float

    async def execute(self, args: dict[str, Any], ctx: ToolExecContext) -> dict[str, Any]: ...


@runtime_checkable
class ContextProvider(Protocol):
    """上下文注入插件契约：按 priority 排序组装 System 片段。"""

    id: str
    priority: int

    async def provide(self, state: RunState) -> ContextFragment | None: ...


@runtime_checkable
class EmbeddingPlugin(Protocol):
    """向量嵌入插件契约：隔离本地哈希向量与外部 Embedding API（OpenAI/BGE/Qwen）。"""

    id: str

    async def embed(self, texts: list[str]) -> list[list[float]]: ...


@runtime_checkable
class RerankerPlugin(Protocol):
    """重排器插件契约：对混合召回候选做交叉精排（可替换为 BGE-Reranker/Cohere）。"""

    id: str

    async def rerank(
        self,
        *,
        query: str,
        snippets: list[RagSnippet],
        top_k: int = 5,
    ) -> list[RagSnippet]: ...


@runtime_checkable
class RetrieverPlugin(Protocol):
    """知识库检索插件契约：隔离底层存储（内存 / PGVector / Milvus / ES）。"""

    id: str

    async def search(
        self,
        *,
        query: str,
        ctx: ToolExecContext,
        top_k: int = 5,
    ) -> list[RagSnippet]: ...


@runtime_checkable
class QueryEnginePlugin(Protocol):
    """问数引擎插件契约：隔离 Text-to-SQL、语义指标层或 BI 查询后端。

    安全要求：实现方必须强制只读执行、行级租户过滤与返回行数上限。
    """

    id: str

    async def run_readonly_query(
        self,
        *,
        question: str,
        ctx: ToolExecContext,
        max_rows: int = 50,
    ) -> QueryResult: ...


@runtime_checkable
class LifecycleHook(Protocol):
    """执行管道生命周期 Hook：解耦输入校验、脱敏、审计、配额核销与指标上报。"""

    id: str

    async def on_before_run(self, state: RunState) -> None: ...

    async def on_after_tool(
        self,
        tool_name: str,
        args: dict[str, Any],
        result: dict[str, Any],
        state: RunState,
    ) -> dict[str, Any]: ...

    async def on_after_run(self, state: RunState) -> None: ...


@runtime_checkable
class SessionLedger(Protocol):
    """Append-Only 会话事件账本契约（单元测试用内存实现，生产用 PG + RLS）。"""

    async def append(
        self,
        *,
        session_id: str,
        root_tenant_id: str,
        event_type: EventType,
        payload: dict[str, Any],
        trace_id: str,
        tokens: int = 0,
        agent_id: str = "",
        agent_version: str = "",
    ) -> LedgerEvent: ...

    async def list_events(
        self,
        *,
        session_id: str,
        root_tenant_id: str,
        limit: int = 200,
    ) -> list[LedgerEvent]: ...


@runtime_checkable
class HitlGate(Protocol):
    """高危操作 HITL 挂起门禁契约：保存待审批票据并返回 ticket_id。"""

    async def create_ticket(
        self,
        *,
        state: RunState,
        tool_name: str,
        args: dict[str, Any],
        reason: str,
    ) -> str: ...
