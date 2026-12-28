"""P0：已知默认密钥与演示种子不得在未显式声明本地开发时静默生效。

漏配 JWT_SECRET / INTERNAL_AUTH_SECRET、或把仓库公开的开发密钥原样
带进共享/生产环境，都必须在启动期被拒绝（fail-closed），而不是等
攻击者用公开密钥伪造 JWT / 内部上下文。本地开发须显式设置
TIAN_ALLOW_DEV_SECRETS=true 才允许使用开发默认值。演示种子在
Compose 中默认关闭，首个平台管理员改由强口令 bootstrap 创建。
"""

from __future__ import annotations

from pathlib import Path

import httpx
import pytest
from fastapi import FastAPI
from iam_service.config import IAMSettings
from iam_service.main import create_app
from sqlalchemy import select
from tian_auth_sdk.rls import system_bypass_scope
from tian_auth_sdk.service_auth import install_service_auth

REPO_ROOT = Path(__file__).resolve().parents[1]
STRONG_JWT = "test-strong-jwt-secret-for-p0-32bytes!!"
STRONG_INTERNAL = "test-strong-internal-secret-32bytes!!"
STRONG_BLIND = "test-strong-blind-index-secret-32bytes"


def _clear_secret_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """清掉一切密钥与开发 opt-in，模拟漏配的真实部署。"""
    for name in (
        "TIAN_ALLOW_DEV_SECRETS",
        "JWT_SECRET",
        "IAM_JWT_SECRET",
        "INTERNAL_AUTH_SECRET",
        "TIAN_INTERNAL_SECRET",
        "IAM_INTERNAL_CONTEXT_SECRET",
        "IAM_BLIND_INDEX_SECRET",
    ):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("SERVICE_AUTH_REQUIRED", "true")


def test_iam_refuses_known_default_secrets(monkeypatch: pytest.MonkeyPatch) -> None:
    """IAM 用公开默认密钥启动必须被拒绝，而不是签发可伪造的令牌。"""
    _clear_secret_env(monkeypatch)
    with pytest.raises(RuntimeError, match="密钥"):
        create_app(database_url="sqlite+aiosqlite:///:memory:", auto_create_schema=False)


def test_iam_refuses_placeholder_secrets(monkeypatch: pytest.MonkeyPatch) -> None:
    """照抄 .env.example 占位符未替换，同样必须被拒绝。"""
    _clear_secret_env(monkeypatch)
    settings = IAMSettings(
        database_url="sqlite+aiosqlite:///:memory:",
        jwt_secret="CHANGE_ME_replace_with_random_secret",
        internal_context_secret=STRONG_INTERNAL,
        blind_index_secret=STRONG_BLIND,
    )
    with pytest.raises(RuntimeError, match="密钥"):
        create_app(settings=settings, auto_create_schema=False)


def test_service_auth_refuses_missing_or_known_secrets(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """下游服务漏配或使用已知开发密钥时，鉴权中间件安装期即拒绝。"""
    _clear_secret_env(monkeypatch)
    with pytest.raises(RuntimeError, match="密钥"):
        install_service_auth(FastAPI(), enforce=True)

    monkeypatch.setenv("JWT_SECRET", "dev-iam-jwt-secret-change-in-production-32bytes")
    monkeypatch.setenv("INTERNAL_AUTH_SECRET", STRONG_INTERNAL)
    with pytest.raises(RuntimeError, match="密钥"):
        install_service_auth(FastAPI(), enforce=True)

    monkeypatch.setenv("JWT_SECRET", STRONG_JWT)
    install_service_auth(FastAPI(), enforce=True)  # 强密钥正常安装


def test_dev_opt_in_allows_local_defaults(monkeypatch: pytest.MonkeyPatch) -> None:
    """显式声明本地开发后，开发默认密钥仍可用于本机调试。"""
    _clear_secret_env(monkeypatch)
    monkeypatch.setenv("TIAN_ALLOW_DEV_SECRETS", "true")
    install_service_auth(FastAPI(), enforce=True)
    app = create_app(database_url="sqlite+aiosqlite:///:memory:", auto_create_schema=False)
    assert app is not None


def test_compose_has_no_known_defaults_and_demo_seed_opt_in() -> None:
    """Compose 不得回退到公开密钥，演示种子默认关闭，必填变量缺失即报错。"""
    compose = (REPO_ROOT / "docker-compose.yml").read_text(encoding="utf-8")
    for known in (
        "dev-iam-jwt-secret",
        "dev-internal-context-hmac-secret",
        "ehs_dev_password",
        "rustfsadmin123",
        "tian-iot-ingest-dev-key",
        "tian_iot_mqtt_pass",
    ):
        assert known not in compose, f"Compose 仍含已知默认密钥：{known}"
    assert "AUTO_SEED_DEMO: ${AUTO_SEED_DEMO:-false}" in compose
    for required in ("JWT_SECRET", "INTERNAL_AUTH_SECRET", "POSTGRES_PASSWORD"):
        assert f"${{{required}:?" in compose, f"{required} 应为 Compose 必填变量"
    assert (REPO_ROOT / ".env.example").is_file()


async def test_bootstrap_admin_uses_operator_password_and_is_idempotent(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """无演示种子时，首个平台管理员由运营者强口令创建且不被后续运行重置。"""
    from iam_service.models.user import User
    from iam_service.seed import bootstrap_platform_admin, seed_demo_data

    _clear_secret_env(monkeypatch)
    monkeypatch.setenv("JWT_SECRET", STRONG_JWT)
    monkeypatch.setenv("INTERNAL_AUTH_SECRET", STRONG_INTERNAL)
    settings = IAMSettings(
        database_url="sqlite+aiosqlite:///:memory:",
        jwt_secret=STRONG_JWT,
        internal_context_secret=STRONG_INTERNAL,
        blind_index_secret=STRONG_BLIND,
        pbkdf2_iterations=5_000,
    )
    app = create_app(settings=settings, auto_create_schema=False)
    try:
        with pytest.raises(ValueError, match="口令"):
            await bootstrap_platform_admin(app, username="rootadmin", password="short")

        created = await bootstrap_platform_admin(
            app, username="rootadmin", password="StrongBootstrap!2026"
        )
        assert created["created"] is True
        assert created["username"] == "rootadmin"

        # 再次 bootstrap（哪怕换了口令）不得重置已有超级管理员
        again = await bootstrap_platform_admin(
            app, username="otheradmin", password="AnotherStrong!2026"
        )
        assert again["created"] is False
        assert again["username"] == "rootadmin"

        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://iam.test") as client:
            ok = await client.post(
                "/api/v1/auth/login",
                json={"username": "rootadmin", "password": "StrongBootstrap!2026"},
            )
            assert ok.status_code == 200, ok.text
            bad = await client.post(
                "/api/v1/auth/login",
                json={"username": "rootadmin", "password": "AnotherStrong!2026"},
            )
            assert bad.status_code in (401, 403), bad.text

        # 之后即便显式跑演示种子，也不得再造一个已知口令的超级管理员
        await seed_demo_data(app)
        # 测试直连查库是系统路径，显式 bypass（RLS fail-closed）
        with system_bypass_scope():
            async with app.state.db.session_factory() as session:
                supers = list(
                    (
                        await session.execute(select(User).where(User.is_super_admin.is_(True)))
                    ).scalars()
                )
        assert [u.username for u in supers] == ["rootadmin"]
    finally:
        await app.state.db.dispose()


def test_iot_demo_seed_requires_explicit_opt_in(monkeypatch: pytest.MonkeyPatch) -> None:
    """IoT 演示设备种子默认关闭，仅 AUTO_SEED_DEMO=true 时开启。"""
    from iot_service.main import _demo_seed_enabled

    monkeypatch.delenv("AUTO_SEED_DEMO", raising=False)
    assert _demo_seed_enabled() is False
    monkeypatch.setenv("AUTO_SEED_DEMO", "true")
    assert _demo_seed_enabled() is True
    monkeypatch.setenv("AUTO_SEED_DEMO", "false")
    assert _demo_seed_enabled() is False
