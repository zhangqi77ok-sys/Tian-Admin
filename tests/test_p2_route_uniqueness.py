"""P2 回归测试：同一应用内不得有同方法同路径的重复路由。

ai-service 曾同时注册 harness 与旧版 POST /api/v1/ai/rag/search，
先注册者胜出、后者不可达，旧 rag/ingest 写进没人检索的语料，
存量测试因此长期红。双实现收口后用本测试锁住：每个应用的
(方法, 路径) 必须唯一，新增重复路由直接失败。
"""

from __future__ import annotations

from collections import Counter


def _all_routes(app) -> list[tuple[str, str]]:
    """展开 FastAPI 路由表（含 include_router 的嵌套路由）。"""
    found: list[tuple[str, str]] = []

    def walk(routes, prefix: str = "") -> None:
        for route in routes:
            original = getattr(route, "original_router", None)
            if original is not None:
                walk(original.routes, prefix)
                continue
            path = getattr(route, "path", None)
            methods = getattr(route, "methods", None)
            if path and methods:
                for method in methods:
                    if method not in {"HEAD", "OPTIONS"}:
                        found.append((method, prefix + path))

    walk(app.routes)
    return found


def test_ai_app_has_no_duplicate_routes() -> None:
    from ai_service.main import create_ai_app

    routes = _all_routes(create_ai_app())
    dupes = [item for item, count in Counter(routes).items() if count > 1]
    assert dupes == [], f"重复路由（先注册者遮蔽后者）: {dupes}"
    # 知识库只保留 harness 一套，旧 ingest 已删除
    assert ("POST", "/api/v1/ai/rag/search") in routes
    assert ("POST", "/api/v1/ai/rag/ingest") not in routes


def test_iam_app_has_no_duplicate_routes() -> None:
    from iam_service.main import create_app

    routes = _all_routes(create_app(database_url="sqlite+aiosqlite:///:memory:"))
    dupes = [item for item, count in Counter(routes).items() if count > 1]
    assert dupes == [], f"重复路由（先注册者遮蔽后者）: {dupes}"
