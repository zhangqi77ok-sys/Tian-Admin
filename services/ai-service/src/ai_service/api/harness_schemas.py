"""harness 路由的数据契约组件：请求模型、渠道/会话记录与动态工具。

从 harness_router 拆出（P2 巨型文件拆分）：本模块只放纯数据契约与
无路由副作用的记录/工具类，不感知 FastAPI 路由；身份提取与端点组装
留在 harness_router，路由模块 re-export 本模块名字兼容既有导入路径。
"""

from __future__ import annotations

import time
import uuid
from dataclasses import dataclass, field
from typing import Any

import httpx
from pydantic import BaseModel, Field
from tian_auth_sdk.token import decrypt_field
from tian_contracts.ai import HitlApprovalTicket

from ai_service.core.contracts import RunState, ToolExecContext
from ai_service.core.security import validate_outbound_url


def enc_key() -> bytes:
    """模型渠道 API Key 的字段加密密钥，源自内部上下文密钥。

    不回退到公开开发密钥：未配置或弱密钥且未声明本地开发时
    直接报错，避免渠道密钥被任何人用公开密钥解密。
    """
    import hashlib

    from tian_auth_sdk.service_auth import resolve_internal_secret

    raw = resolve_internal_secret()
    return hashlib.sha256(raw.encode("utf-8")).digest()


def mask_key(api_key: str) -> str:
    if not api_key:
        return ""
    if len(api_key) <= 8:
        return "****"
    return f"{api_key[:3]}****{api_key[-4:]}"




@dataclass
class ProviderRecord:
    id: str
    root_tenant_id: str | None  # None 表示平台默认渠道
    name: str
    provider_type: str
    base_url: str
    model_name: str
    api_key_enc: str | None
    context_window: int = 32768
    timeout_sec: float = 45.0
    is_default: bool = False
    is_enabled: bool = True

    def to_public(self) -> dict[str, Any]:
        plain = ""
        if self.api_key_enc:
            try:
                plain = decrypt_field(self.api_key_enc, enc_key())
            except Exception:
                plain = ""
        return {
            "id": self.id,
            "name": self.name,
            "provider_type": self.provider_type,
            "base_url": self.base_url,
            "model_name": self.model_name,
            "api_key_masked": mask_key(plain),
            "has_api_key": bool(self.api_key_enc),
            "context_window": self.context_window,
            "timeout_sec": self.timeout_sec,
            "is_default": self.is_default,
            "is_enabled": self.is_enabled,
        }


@dataclass
class SessionRecord:
    id: str
    tenant_id: str
    root_tenant_id: str
    user_id: str
    title: str
    provider_id: str | None = None
    enable_rag: bool = True
    enabled_tools: list[str] | None = None
    total_tokens: int = 0
    updated_at: float = field(default_factory=time.time)


class ProviderCreateRequest(BaseModel):
    name: str = Field(min_length=1, max_length=128)
    provider_type: str = Field(default="openai_compat")
    base_url: str = Field(min_length=4, max_length=512)
    model_name: str = Field(min_length=1, max_length=128)
    api_key: str = Field(default="")
    context_window: int = Field(default=32768, ge=1024, le=1_000_000)
    timeout_sec: float = Field(default=45.0, ge=5.0, le=180.0)
    is_default: bool = False


class RagSearchRequest(BaseModel):
    query: str = Field(..., min_length=1, max_length=2000)
    top_k: int = Field(default=5, ge=1, le=20)
    mode: str = Field(default="hybrid")  # "hybrid" | "semantic" | "keyword"
    use_rerank: bool = True
    vector_weight: float = Field(default=0.55, ge=0.0, le=1.0)
    keyword_weight: float = Field(default=0.45, ge=0.0, le=1.0)


class AgentSpecCreateRequest(BaseModel):
    id: str = Field(..., min_length=2, max_length=64, pattern=r"^[a-zA-Z0-9._-]+$")
    version: str = Field(default="1.0.0", max_length=32, pattern=r"^\d+\.\d+\.\d+$")
    name: str = Field(..., min_length=1, max_length=80)
    avatar: str = Field(default="", max_length=8)
    role: str = Field(..., min_length=1, max_length=300)
    system_prompt: str = Field(..., min_length=1, max_length=6000)
    allowed_tools: list[str] = Field(default_factory=list)
    capabilities: list[str] = Field(default_factory=list)
    knowledge_categories: list[str] = Field(default_factory=list)
    ontology_entities: list[str] = Field(default_factory=list)
    model_provider_id: str = Field(default="", max_length=64)
    fallback_provider_ids: list[str] = Field(default_factory=list)
    temperature: float = Field(default=0.2, ge=0.0, le=1.0)
    memory_turns: int = Field(default=10, ge=2, le=40)
    max_steps: int = Field(default=4, ge=1, le=8)
    token_budget: int = Field(default=8000, ge=500, le=20000)
    category: str = Field(default="GENERAL", max_length=40)
    status: str = Field(default="PUBLISHED", max_length=20)  # DRAFT | PUBLISHED
    scope: str = Field(default="TENANT_ALL", max_length=32)  # TENANT_ALL | OPS_ROLE | ADMIN_ONLY
    enabled: bool = True
    opener: str = Field(default="", max_length=500)
    welcome_message: str = Field(default="", max_length=500)
    starters: list[str] = Field(default_factory=list)
    skills: list[dict[str, str]] = Field(default_factory=list)


class AgentInvokeRequest(BaseModel):
    """已发布专家的无头 API 调用请求（供低代码表单、工作流节点或外部机器人调用）。"""

    input: str = Field(..., min_length=1, max_length=16000)
    variables: dict[str, Any] = Field(default_factory=dict)
    provider_id: str | None = None
    enable_thinking: bool = False
    output_schema: dict[str, Any] | None = None


class AgentPreviewChatRequest(BaseModel):
    """Studio 右侧 Playground 实时调试请求（支持测试草稿或未保存配置，不污染正式用户会话）。"""

    message: str = Field(..., min_length=1, max_length=8000)
    provider_id: str | None = None
    enable_thinking: bool = False
    # 可选未保存草稿覆盖（左侧改动实时生效于右侧调试）
    system_prompt: str | None = None
    role: str | None = None
    allowed_tools: list[str] | None = None
    max_steps: int | None = None
    token_budget: int | None = None
    skills: list[dict[str, str]] | None = None


class OrchestrateRequest(BaseModel):
    session_id: str | None = None
    message: str = Field(..., min_length=1, max_length=16000)
    provider_id: str | None = None
    enable_thinking: bool = False
    max_rounds: int = Field(default=3, ge=1, le=6)
    max_parallel_subagents: int = Field(default=3, ge=1, le=6)
    total_token_budget: int = Field(default=24000, ge=2000, le=100000)
    enabled_tools: list[str] | None = None


class OntologyMetricInput(BaseModel):
    name: str = Field(..., min_length=1, max_length=64, pattern=r"^[a-zA-Z_][a-zA-Z0-9_]*$")
    label: str = Field(..., min_length=1, max_length=80)
    sql_expr: str = Field(..., min_length=1, max_length=300)
    description: str = ""


class OntologyDimensionInput(BaseModel):
    name: str = Field(..., min_length=1, max_length=64, pattern=r"^[a-zA-Z_][a-zA-Z0-9_]*$")
    label: str = Field(..., min_length=1, max_length=80)
    sql_column: str = Field(..., min_length=1, max_length=120)
    data_type: str = "string"
    filterable: bool = True
    description: str = ""


class OntologyEntityCreateRequest(BaseModel):
    name: str = Field(..., min_length=2, max_length=64, pattern=r"^[a-zA-Z_][a-zA-Z0-9_]*$")
    label: str = Field(..., min_length=1, max_length=80)
    table_name: str = Field(..., min_length=1, max_length=120, pattern=r"^[a-zA-Z_][a-zA-Z0-9_.]*$")
    description: str = ""
    tenant_column: str = Field(default="root_tenant_id", pattern=r"^[a-zA-Z_][a-zA-Z0-9_]*$")
    time_column: str | None = "created_at"
    required_permission: str = ""
    metrics: list[OntologyMetricInput] = Field(default_factory=list)
    dimensions: list[OntologyDimensionInput] = Field(default_factory=list)
    max_limit: int = Field(default=200, ge=1, le=500)


class EvalCaseCreateRequest(BaseModel):
    id: str = Field(..., min_length=2, max_length=64, pattern=r"^[a-zA-Z0-9._-]+$")
    name: str = Field(..., min_length=1, max_length=100)
    category: str = Field(default="TOOL")  # TOOL | DATA_TREND | RAG | NL2DSL | SAFETY
    prompt: str = Field(..., min_length=1, max_length=2000)
    expected_tools: list[str] = Field(default_factory=list)
    expected_keywords: list[str] = Field(default_factory=list)
    expect_chart: bool = False
    max_latency_ms: float = Field(default=30000.0, ge=500.0, le=120000.0)
    reference_answer: str = ""


class EvalRunRequest(BaseModel):
    provider_id: str | None = None
    case_ids: list[str] | None = None
    enable_thinking: bool = False


class RagDocCreateRequest(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    content: str = Field(min_length=1)
    category: str = Field(default="GENERAL", max_length=64)
    chunk_strategy: str = Field(default="paragraph")  # paragraph | fixed | parent_child
    chunk_size: int = Field(default=500, ge=100, le=4000)
    chunk_overlap: int = Field(default=80, ge=0, le=1000)
    tags: list[str] = Field(default_factory=list)
    allowed_dept_ids: list[str] = Field(default_factory=list)
    allowed_roles: list[str] = Field(default_factory=list)


class CustomToolCreateRequest(BaseModel):
    """管理员通过页面动态注册的 HTTP API 工具插件。"""

    name: str = Field(min_length=2, max_length=64)
    description: str = Field(min_length=2, max_length=300)
    method: str = Field(default="GET")  # GET | POST
    url: str = Field(min_length=4, max_length=512)
    required_permission: str = Field(default="*", max_length=128)
    risk_level: str = Field(default="LOW")  # LOW | MEDIUM | HIGH | CRITICAL
    requires_hitl: bool = False
    input_schema: dict[str, Any] = Field(default_factory=lambda: {"type": "object", "properties": {}})


class DynamicHttpTool:
    """运行期动态构建的 HTTP 工具插件（支持透传当前用户 Bearer JWT）。"""

    timeout_seconds = 10.0

    def __init__(self, spec: CustomToolCreateRequest) -> None:
        self.name = spec.name.strip()
        self.description = spec.description.strip()
        self.method = spec.method.upper() if spec.method.upper() in ("GET", "POST") else "GET"
        self.url = spec.url.strip()
        self.required_permission = spec.required_permission.strip() or "*"
        self.risk_level = spec.risk_level.upper()
        self.requires_hitl = bool(spec.requires_hitl) or self.risk_level in ("HIGH", "CRITICAL")
        self.input_schema = spec.input_schema or {"type": "object", "properties": {}}

    async def execute(self, args: dict[str, Any], ctx: ToolExecContext) -> dict[str, Any]:
        validate_outbound_url(self.url)
        headers = {"X-Trace-Id": ctx.trace_id, "X-Tenant-Id": ctx.tenant_id}
        if ctx.bearer_token:
            headers["Authorization"] = f"Bearer {ctx.bearer_token}"
        async with httpx.AsyncClient(timeout=self.timeout_seconds) as client:
            if self.method == "POST":
                resp = await client.post(self.url, json=args, headers=headers)
            else:
                resp = await client.get(self.url, params=args, headers=headers)
            if resp.status_code >= 400:
                return {"error": f"工具接口返回 {resp.status_code}", "detail": resp.text[:300]}
            try:
                return resp.json()
            except Exception:
                return {"text": resp.text[:2000]}


class SkillCreateRequest(BaseModel):
    """业务 Skill 技能包：打包 SOP 提示词 + 绑定工具白名单 + 风险策略。"""

    id: str = Field(min_length=2, max_length=64)
    name: str = Field(min_length=1, max_length=128)
    description: str = Field(min_length=2, max_length=300)
    category: str = Field(default="GENERAL", max_length=64)
    instructions: str = Field(min_length=2, max_length=4000)
    bound_tools: list[str] = Field(default_factory=list)
    enabled: bool = True


class McpServerCreateRequest(BaseModel):
    """标准 MCP (Model Context Protocol) 服务连接配置。"""

    id: str = Field(min_length=2, max_length=64)
    name: str = Field(min_length=1, max_length=128)
    transport: str = Field(default="streamable_http")  # streamable_http | sse
    url: str = Field(min_length=4, max_length=512)
    auth_header_value: str = Field(default="")
    description: str = Field(default="", max_length=300)
    enabled: bool = True


class SessionCreateRequest(BaseModel):
    title: str = Field(default="新对话", max_length=200)
    provider_id: str | None = None
    enable_rag: bool = True
    enabled_tools: list[str] | None = None


class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=16_000)
    provider_id: str | None = None
    agent_id: str | None = None  # 可选：指定具体专家 Agent；为空则使用通用智能助手
    enable_rag: bool | None = None
    enabled_tools: list[str] | None = None
    # 是否启用推理模型长思考链（默认 False，大幅提升 T4 / 推理模型首字响应速度）
    enable_thinking: bool = False
    # 可选图片列表（data:image/...;base64,...）
    images: list[str] = Field(default_factory=list)
    max_steps: int = Field(default=6, ge=1, le=12)


class DictHitlGate:
    """将 Harness 挂起的高危审批单直接写入 ai-service 既有 HITL 队列，兼容既有审批接口。"""

    def __init__(self, tickets: dict[str, HitlApprovalTicket], persist_fn: Any = None) -> None:
        self._tickets = tickets
        self._persist = persist_fn

    async def create_ticket(self, *, state: RunState, tool_name: str, args: dict[str, Any], reason: str) -> str:
        ticket = HitlApprovalTicket(
            ticket_id=str(uuid.uuid4()),
            tenant_id=state.ctx.tenant_id,
            agent_id=state.agent_id,
            acting_on_behalf_of=state.ctx.user_id,
            tool_name=tool_name,
            arguments=args,
            status="PENDING",
        )
        self._tickets[ticket.ticket_id] = ticket
        if self._persist is not None:
            await self._persist(ticket)
        return ticket.ticket_id
