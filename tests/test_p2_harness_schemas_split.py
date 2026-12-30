"""P2 巨型文件拆分守卫：harness 路由的模型与记录独立成组件。

harness_router.py 此前 2353 行，请求模型、渠道/会话记录、动态工具与
路由组装全挤在一个文件里。本轮把纯数据契约与无路由副作用的记录/工具
拆到 ai_service.api.harness_schemas，路由文件只保留身份提取与端点组装；
路由模块继续 re-export 这些名字，既有调用方与测试导入路径不变。
"""

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HARNESS_ROUTER = ROOT / "services/ai-service/src/ai_service/api/harness_router.py"

SCHEMA_NAMES = (
    "ProviderRecord",
    "SessionRecord",
    "ProviderCreateRequest",
    "RagSearchRequest",
    "AgentSpecCreateRequest",
    "AgentInvokeRequest",
    "AgentPreviewChatRequest",
    "OrchestrateRequest",
    "OntologyMetricInput",
    "OntologyDimensionInput",
    "OntologyEntityCreateRequest",
    "EvalCaseCreateRequest",
    "EvalRunRequest",
    "RagDocCreateRequest",
    "CustomToolCreateRequest",
    "DynamicHttpTool",
    "SkillCreateRequest",
    "McpServerCreateRequest",
    "SessionCreateRequest",
    "ChatRequest",
    "DictHitlGate",
    "enc_key",
    "mask_key",
)


def test_harness_schemas_is_standalone_component() -> None:
    from ai_service.api import harness_schemas

    for name in SCHEMA_NAMES:
        assert hasattr(harness_schemas, name), f"harness_schemas 缺少 {name}"


def test_harness_router_reexports_and_shrinks() -> None:
    from ai_service.api import harness_router, harness_schemas

    # 兼容既有导入路径：路由模块上的名字与 schemas 组件是同一对象。
    assert harness_router.ProviderRecord is harness_schemas.ProviderRecord
    assert harness_router.ChatRequest is harness_schemas.ChatRequest
    assert harness_router.DynamicHttpTool is harness_schemas.DynamicHttpTool
    assert harness_router._DictHitlGate is harness_schemas.DictHitlGate
    assert harness_router._mask_key is harness_schemas.mask_key
    assert harness_router._enc_key is harness_schemas.enc_key

    line_count = len(HARNESS_ROUTER.read_text(encoding="utf-8").splitlines())
    assert line_count < 2100, f"harness_router.py 仍有 {line_count} 行，拆分未生效"


def test_schemas_keep_behavior() -> None:
    from ai_service.api.harness_schemas import ChatRequest, ProviderRecord, mask_key

    assert mask_key("") == ""
    assert mask_key("short") == "****"
    assert mask_key("sk-1234567890abcd") == "sk-****abcd"

    record = ProviderRecord(
        id="p1",
        root_tenant_id=None,
        name="默认渠道",
        provider_type="openai_compat",
        base_url="https://example.invalid/v1",
        model_name="m",
        api_key_enc=None,
    )
    public = record.to_public()
    assert public["has_api_key"] is False
    assert public["api_key_masked"] == ""

    req = ChatRequest(message="你好")
    assert req.max_steps == 6
    assert req.enable_thinking is False
