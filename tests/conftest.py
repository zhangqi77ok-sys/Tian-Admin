"""测试全局配置：存量测试显式关闭服务鉴权。

服务鉴权默认 fail-closed（未设置 SERVICE_AUTH_REQUIRED 即开启），
大量存量测试以无 ctx 方式直调端点验证业务逻辑，故在此显式 opt-out。
已知开发默认密钥同样默认拒绝启动，存量测试在此显式声明本地开发
opt-in（TIAN_ALLOW_DEV_SECRETS=true）。
需要验证鉴权/密钥行为的测试（tests/test_p0_*.py）用 monkeypatch
逐个改回 true 或删除该变量，不受此处影响。
"""

from __future__ import annotations

import os

os.environ.setdefault("SERVICE_AUTH_REQUIRED", "false")
os.environ.setdefault("TIAN_ALLOW_DEV_SECRETS", "true")


def platform_admin_headers(internal_secret: str) -> dict[str, str]:
    """构造平台超管签名上下文请求头。

    平台级端点（菜单/权限目录/平台配置/存储策略/OpenApp 等）
    恒要求平台超管 ctx，开发模式也不放行；存量测试以此身份
    调用，验证业务逻辑本身，守卫的拒绝路径由 P0 测试覆盖。
    """
    from tian_auth_sdk.context import TenantContext
    from tian_auth_sdk.token import sign_internal_context

    ctx = TenantContext(
        user_id="platform-admin",
        actor_tenant_id="platform",
        effective_tenant_id="platform",
        root_tenant_id="platform",
        effective_tenant_path="/platform/",
        db_shard_key="shard_01",
        perm_version=1,
        trace_id="test-platform-admin",
    )
    return {"X-Internal-Context": sign_internal_context(ctx, internal_secret)}
