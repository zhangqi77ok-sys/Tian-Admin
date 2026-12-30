"""L0 核心数据结构契约。

全部使用轻量 dataclass，避免引入深层继承或重型 ORM 对象穿越内核边界。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any


class RiskLevel(StrEnum):
    """工具风险等级：HIGH/CRITICAL 必须经过 HITL 人工审批才能执行。"""

    LOW = "LOW"
    MEDIUM = "MEDIUM"
    HIGH = "HIGH"
    CRITICAL = "CRITICAL"


class EventType(StrEnum):
    """Append-Only 会话账本事件类型。"""

    USER_MESSAGE = "USER_MESSAGE"
    ASSISTANT_MESSAGE = "ASSISTANT_MESSAGE"
    TOOL_CALL = "TOOL_CALL"
    TOOL_RESULT = "TOOL_RESULT"
    COMPACTION = "COMPACTION"
    HITL_PAUSED = "HITL_PAUSED"
    HITL_RESOLVED = "HITL_RESOLVED"
    SUBAGENT_START = "SUBAGENT_START"
    SUBAGENT_END = "SUBAGENT_END"
    ORCHESTRATION_DECISION = "ORCHESTRATION_DECISION"
    ERROR = "ERROR"


@dataclass(frozen=True)
class ModelEndpoint:
    """单次模型调用所需的连接端点配置（密钥仅在内存中短暂存在，禁止打日志）。"""

    provider_id: str
    provider_type: str  # "openai_compat" | "anthropic" | "gemini" | "mock"
    base_url: str
    model_name: str
    api_key: str = ""
    context_window: int = 32_768
    max_output_tokens: int = 2_048
    timeout_seconds: float = 45.0
    # 是否启用推理模型（如 Qwen3.5 / DeepSeek-R1）的长思考链；关闭可大幅降低首字延迟
    enable_thinking: bool = False


@dataclass(frozen=True)
class WireToolCall:
    """模型线协议返回的单个工具调用请求。"""

    call_id: str
    name: str
    arguments_raw: str


@dataclass(frozen=True)
class WireChunk:
    """统一流式输出片段，屏蔽不同模型厂商 SDK 差异。"""

    kind: str  # "text_delta" | "reasoning_delta" | "tool_call" | "usage" | "finish"
    text: str = ""
    tool_call: WireToolCall | None = None
    prompt_tokens: int = 0
    completion_tokens: int = 0
    finish_reason: str = ""


@dataclass(frozen=True)
class ContextFragment:
    """上下文注入插件返回的单个片段。"""

    source_id: str
    role: str  # "system" | "developer"
    content: str
    # priority 越小越靠前；固定前缀排在最前可最大化命中厂商 Prompt Cache
    priority: int = 50


@dataclass(frozen=True)
class RagSnippet:
    """检索插件统一返回的知识片段（与具体向量库/ES/PGVector 完全解耦）。"""

    doc_id: str
    title: str
    content: str
    score: float
    metadata: dict[str, Any] = field(default_factory=dict)
    score_breakdown: dict[str, float] = field(default_factory=dict)


@dataclass(frozen=True)
class AgentSpec:
    """子 Agent 规格定义（预置专职 Agent 或主 Agent 动态创建的临时 Agent）。"""

    id: str
    name: str
    role: str
    system_prompt: str
    allowed_tools: frozenset[str] = field(default_factory=frozenset)
    # 热插拔清单版本（语义化 X.Y.Z），随运行写入事件账本供按版本复盘
    version: str = "1.0.0"
    max_steps: int = 4
    token_budget: int = 6_000
    timeout_seconds: float = 45.0
    is_dynamic: bool = False


@dataclass(frozen=True)
class SubAgentResult:
    """子 Agent 执行完成后回传给主 Agent 的结构化摘要。"""

    agent_id: str
    agent_name: str
    task: str
    status: str  # "COMPLETED" | "ERROR" | "TIMEOUT" | "BUDGET_EXCEEDED"
    summary: str
    tokens_used: int = 0
    steps_used: int = 0
    citations: list[dict[str, Any]] = field(default_factory=list)
    agent_version: str = "1.0.0"
    is_dynamic: bool = False
    error: str = ""


@dataclass(frozen=True)
class QueryResult:
    """问数引擎统一返回的结构化查询结果（供 Text-to-SQL / 指标查询插件复用）。"""

    sql_or_dsl: str
    columns: list[str]
    rows: list[dict[str, Any]]
    row_count: int
    summary: str = ""
    truncated: bool = False


@dataclass(frozen=True)
class ToolExecContext:
    """工具执行时透传的零信任上下文（严禁以超管凭证代替用户执行）。"""

    user_id: str
    tenant_id: str
    root_tenant_id: str
    session_id: str
    trace_id: str
    bearer_token: str | None = None
    dept_ids: tuple[str, ...] = ()
    roles: tuple[str, ...] = ()
    permissions: frozenset[str] = field(default_factory=frozenset)
    agent_tool_ceiling: frozenset[str] | None = None


@dataclass(frozen=True)
class LedgerEvent:
    """Append-Only 会话事件记录。"""

    session_id: str
    seq: int
    root_tenant_id: str
    event_type: EventType
    payload: dict[str, Any]
    trace_id: str
    # 产出该事件的 Agent 及其热插拔版本；旧事件为空串
    agent_id: str = ""
    agent_version: str = ""
    tokens: int = 0
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))


@dataclass(frozen=True)
class PipelineEvent:
    """管道向接入层（SSE/WebSocket/单测）推送的实时事件。"""

    type: str  # token | tool_start | tool_result | hitl_paused | compaction | done | error
    data: dict[str, Any]


@dataclass
class RunState:
    """单次 Agent Run 的可变运行态（仅在一次请求生命周期内存在）。"""

    session_id: str
    agent_id: str
    user_input: str
    ctx: ToolExecContext
    endpoint: ModelEndpoint
    # 本次运行的 Agent 版本，写入账本每条事件
    agent_version: str = "1.0.0"
    enable_rag: bool = True
    enabled_tools: set[str] | None = None
    # 可选图片（data:image/...;base64,...）供支持视觉的模型进行多模态理解
    images: list[str] = field(default_factory=list)
    max_steps: int = 6
    token_budget: int = 16_000
    wall_timeout_seconds: float = 180.0
    max_tool_concurrency: int = 4
    agent_depth: int = 0
    max_agent_depth: int = 2
    step: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    messages: list[dict[str, Any]] = field(default_factory=list)
    seen_call_signatures: set[str] = field(default_factory=set)
    rag_citations: list[dict[str, Any]] = field(default_factory=list)
    hitl_ticket_id: str | None = None
    halted_reason: str | None = None
    final_text: str = ""
    extras: dict[str, Any] = field(default_factory=dict)

    @property
    def total_tokens(self) -> int:
        return self.prompt_tokens + self.completion_tokens
