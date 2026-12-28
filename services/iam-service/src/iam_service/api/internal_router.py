"""内部控制面端点：只供下游服务 PEP 与分片路由调用。

鉴权开启时只认签名内部上下文（X-Internal-Context），浏览器
Bearer 一律拒绝；快照请求须与上下文身份一致，routing 须同
集团，SYSTEM 上下文除外。显式关闭鉴权的本地开发模式保持
兼容（与中间件 fail-closed 口径一致）。
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy.ext.asyncio import AsyncSession
from tian_auth_sdk.context import ActorType, TenantContext
from tian_auth_sdk.contracts import CompiledAuthzSnapshot
from tian_auth_sdk.pep import INTERNAL_CONTEXT_HEADER
from tian_auth_sdk.service_auth import service_auth_required
from tian_auth_sdk.token import verify_internal_context

from iam_service.api.deps import IAMContainer, get_container, get_session
from iam_service.exceptions import NotFoundError

router = APIRouter(prefix="/internal/v1", tags=["internal"])


def require_internal_caller(
    request: Request,
    container: IAMContainer = Depends(get_container),
) -> TenantContext | None:
    """内部端点调用方守卫：只认未过期的签名内部上下文。

    无签名头时，鉴权开启即拒绝（Bearer 也不行）；显式关闭鉴权
    的本地开发模式返回 None 放行，与存量直调测试兼容。
    """
    signed = request.headers.get(INTERNAL_CONTEXT_HEADER)
    if not signed:
        if service_auth_required():
            raise HTTPException(
                status_code=403,
                detail="内部端点只接受签名内部上下文，浏览器凭据不可调用",
            )
        return None
    try:
        return verify_internal_context(
            signed, container.settings.internal_context_secret
        )
    except Exception as exc:
        raise HTTPException(status_code=401, detail=str(exc)) from exc


@router.get("/authz/snapshot", response_model=CompiledAuthzSnapshot)
async def get_compiled_authz_snapshot(
    user_id: str = Query(...),
    target_tenant_id: str = Query(...),
    session: AsyncSession = Depends(get_session),
    container: IAMContainer = Depends(get_container),
    caller: TenantContext | None = Depends(require_internal_caller),
) -> CompiledAuthzSnapshot:
    """为下游本地 PEP 编译授权快照；只能编译上下文自身身份的快照。"""
    if caller is not None and caller.actor_type != ActorType.SYSTEM:
        if user_id != caller.user_id or target_tenant_id != caller.effective_tenant_id:
            raise HTTPException(
                status_code=403,
                detail="只能编译签名上下文自身身份的授权快照",
            )
    return await container.rbac_compiler.compile_snapshot(
        session, user_id, target_tenant_id
    )


@router.get("/tenants/{tenant_id}/routing")
async def get_tenant_routing_metadata(
    tenant_id: str,
    session: AsyncSession = Depends(get_session),
    container: IAMContainer = Depends(get_container),
    caller: TenantContext | None = Depends(require_internal_caller),
) -> dict[str, Any]:
    """返回分片路由元数据；非 SYSTEM 调用方只能读本集团租户。"""
    try:
        tenant = await container.tenant_service.get_tenant(session, tenant_id)
    except NotFoundError:
        if caller is not None and caller.actor_type != ActorType.SYSTEM:
            # 不存在的租户对非系统调用方一律按跨集团处理，防存在性探测
            raise HTTPException(
                status_code=403, detail="禁止跨集团访问其他租户数据"
            ) from None
        raise
    if (
        caller is not None
        and caller.actor_type != ActorType.SYSTEM
        and tenant.root_tenant_id != caller.root_tenant_id
    ):
        raise HTTPException(status_code=403, detail="禁止跨集团访问其他租户数据")
    return {
        "tenant_id": tenant.id,
        "code": tenant.code,
        "root_tenant_id": tenant.root_tenant_id,
        "path": tenant.path,
        "isolation_mode": tenant.isolation_mode,
        "db_shard_key": tenant.db_shard_key,
        "schema_name": tenant.schema_name,
        "vector_namespace": tenant.vector_namespace,
        "feature_flags": list(tenant.feature_flags or []),
        "allow_group_drilldown": tenant.allow_group_drilldown,
        "status": tenant.status,
    }
