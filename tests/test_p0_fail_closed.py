"""P0 回归测试（第十二轮）：服务鉴权默认必须 fail-closed。

此前 SERVICE_AUTH_REQUIRED 未设置时默认为 false：Compose 虽显式设 true，
但裸跑服务、漏配环境变量或新增服务忘记配置时，全部端点匿名放行
（fail-open），前面各轮的 RBAC 守卫在无 ctx 时也随之放行。
修法：默认开启鉴权，仅显式 SERVICE_AUTH_REQUIRED=false/0/no/off
才关闭（本地开发/存量测试的显式 opt-out）。
"""

from __future__ import annotations

import httpx
import pytest
from iam_service.config import IAMSettings
from iam_service.main import create_app
from iam_service.seed import seed_demo_data
from tian_auth_sdk.events import InMemoryEventBus
from tian_auth_sdk.service_auth import service_auth_required

JWT_SECRET = "test-jwt-secret-at-least-32-bytes-long!!"
INTERNAL_SECRET = "test-internal-secret-at-least-32-bytes!!"


@pytest.fixture
async def seeded(monkeypatch):
    monkeypatch.setenv("JWT_SECRET", JWT_SECRET)
    monkeypatch.setenv("INTERNAL_AUTH_SECRET", INTERNAL_SECRET)
    app = create_app(
        database_url="sqlite+aiosqlite:///:memory:",
        event_bus=InMemoryEventBus(),
        settings=IAMSettings(
            database_url="sqlite+aiosqlite:///:memory:",
            jwt_secret=JWT_SECRET,
            internal_context_secret=INTERNAL_SECRET,
            blind_index_secret="test-blind-index-secret-32-bytes-long!",
            pbkdf2_iterations=5_000,
        ),
        auto_create_schema=False,
    )
    await app.state.db.init_schema()
    await seed_demo_data(app)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://iam.test") as client:
        yield client
    await app.state.db.dispose()


def test_service_auth_required_defaults_to_true(monkeypatch) -> None:
    """未设置环境变量时必须默认开启；只有显式关闭值才放行。"""
    monkeypatch.delenv("SERVICE_AUTH_REQUIRED", raising=False)
    assert service_auth_required() is True
    for value in ("false", "0", "no", "off", "FALSE"):
        monkeypatch.setenv("SERVICE_AUTH_REQUIRED", value)
        assert service_auth_required() is False, value
    for value in ("true", "1", "yes", "anything-else"):
        monkeypatch.setenv("SERVICE_AUTH_REQUIRED", value)
        assert service_auth_required() is True, value


async def test_anonymous_rejected_by_default_but_login_exempt(seeded, monkeypatch) -> None:
    """漏配环境变量时匿名请求受保护端点应 401，登录端点仍可达。"""
    monkeypatch.delenv("SERVICE_AUTH_REQUIRED", raising=False)
    r = await seeded.get("/api/v1/users")
    assert r.status_code == 401, r.text
    # 登录是豁免路径：错误凭据应得到业务拒绝而非鉴权中间件的 401 文案
    r = await seeded.post(
        "/api/v1/auth/login", json={"username": "nobody", "password": "wrong-password"}
    )
    assert "Authentication required" not in r.text


async def test_explicit_opt_out_keeps_dev_mode(seeded, monkeypatch) -> None:
    """显式 SERVICE_AUTH_REQUIRED=false 时保留本地开发免登录模式。"""
    monkeypatch.setenv("SERVICE_AUTH_REQUIRED", "false")
    r = await seeded.get("/api/v1/users")
    assert r.status_code == 200, r.text
