"""L0 统一插件注册中心（HarnessRegistry）。

设计要点：
- 显式 `register_*()` 注册，杜绝隐式自动扫描魔法，方便排错与静态跳转；
- 重复 ID 直接抛异常，防止不同业务插件静默覆盖彼此的工具或上下文。
"""

from __future__ import annotations

from typing import Any

from ai_service.core.protocols import (
    ContextProvider,
    LifecycleHook,
    ModelWireAdapter,
    QueryEnginePlugin,
    RetrieverPlugin,
    ToolPlugin,
)


class HarnessRegistry:
    """微内核插件注册表：集中管理模型适配器、工具、上下文、检索器、问数引擎与 Hook。"""

    def __init__(self) -> None:
        self._models: dict[str, ModelWireAdapter] = {}
        self._tools: dict[str, ToolPlugin] = {}
        self._contexts: dict[str, ContextProvider] = {}
        self._retrievers: dict[str, RetrieverPlugin] = {}
        self._query_engines: dict[str, QueryEnginePlugin] = {}
        self._hooks: dict[str, LifecycleHook] = {}

    # ---- 注册方法 ----

    def register_model(self, adapter: ModelWireAdapter) -> HarnessRegistry:
        if adapter.provider_type in self._models:
            raise ValueError(f"Duplicate model adapter: {adapter.provider_type}")
        self._models[adapter.provider_type] = adapter
        return self

    def register_tool(self, tool: ToolPlugin) -> HarnessRegistry:
        if tool.name in self._tools:
            raise ValueError(f"Duplicate tool plugin: {tool.name}")
        self._tools[tool.name] = tool
        return self

    def unregister_tool(self, name: str) -> bool:
        """动态移除自定义工具插件（供管理页面热更新/删除）。"""
        return self._tools.pop(name, None) is not None

    def register_context(self, provider: ContextProvider) -> HarnessRegistry:
        if provider.id in self._contexts:
            raise ValueError(f"Duplicate context provider: {provider.id}")
        self._contexts[provider.id] = provider
        return self

    def register_retriever(self, retriever: RetrieverPlugin) -> HarnessRegistry:
        if retriever.id in self._retrievers:
            raise ValueError(f"Duplicate retriever plugin: {retriever.id}")
        self._retrievers[retriever.id] = retriever
        return self

    def register_query_engine(self, engine: QueryEnginePlugin) -> HarnessRegistry:
        if engine.id in self._query_engines:
            raise ValueError(f"Duplicate query engine plugin: {engine.id}")
        self._query_engines[engine.id] = engine
        return self

    def register_hook(self, hook: LifecycleHook) -> HarnessRegistry:
        if hook.id in self._hooks:
            raise ValueError(f"Duplicate lifecycle hook: {hook.id}")
        self._hooks[hook.id] = hook
        return self

    # ---- 查询方法 ----

    def get_model(self, provider_type: str) -> ModelWireAdapter | None:
        return self._models.get(provider_type)

    def get_tool(self, name: str) -> ToolPlugin | None:
        return self._tools.get(name)

    def list_tools(self, allowlist: set[str] | None = None) -> list[ToolPlugin]:
        if allowlist is None:
            return list(self._tools.values())
        return [t for name, t in self._tools.items() if name in allowlist]

    def export_openai_tools(self, allowlist: set[str] | None = None) -> list[dict[str, Any]]:
        """将已注册工具转换为 OpenAI Function Calling 标准 Schema。"""
        return [
            {
                "type": "function",
                "function": {
                    "name": t.name,
                    "description": t.description,
                    "parameters": t.input_schema or {"type": "object", "properties": {}},
                },
            }
            for t in self.list_tools(allowlist)
        ]

    def list_contexts_sorted(self) -> list[ContextProvider]:
        """按 priority 升序返回上下文插件，确保固定 System 前缀稳定命中 Prompt Cache。"""
        return sorted(self._contexts.values(), key=lambda p: (p.priority, p.id))

    def get_retriever(self, retriever_id: str | None = None) -> RetrieverPlugin | None:
        if retriever_id:
            return self._retrievers.get(retriever_id)
        return next(iter(self._retrievers.values()), None)

    def get_query_engine(self, engine_id: str | None = None) -> QueryEnginePlugin | None:
        if engine_id:
            return self._query_engines.get(engine_id)
        return next(iter(self._query_engines.values()), None)

    def list_hooks(self) -> list[LifecycleHook]:
        return list(self._hooks.values())

    def snapshot(self) -> dict[str, list[str]]:
        """暴露运行时已挂载插件清单，便于控制台自省与排错。"""
        return {
            "models": sorted(self._models.keys()),
            "tools": sorted(self._tools.keys()),
            "contexts": [c.id for c in self.list_contexts_sorted()],
            "retrievers": sorted(self._retrievers.keys()),
            "query_engines": sorted(self._query_engines.keys()),
            "hooks": sorted(self._hooks.keys()),
        }
