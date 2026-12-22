"""Internal control-plane endpoints consumed by downstream EHS microservices (PEPs & shard routers)."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession
from tian_auth_sdk.contracts import CompiledAuthzSnapshot

from iam_service.api.deps import IAMContainer, get_container, get_session

router = APIRouter(prefix="/internal/v1", tags=["internal"])


@router.get("/authz/snapshot", response_model=CompiledAuthzSnapshot)
async def get_compiled_authz_snapshot(
    user_id: str = Query(...),
    target_tenant_id: str = Query(...),
    session: AsyncSession = Depends(get_session),
    container: IAMContainer = Depends(get_container),
) -> CompiledAuthzSnapshot:
    """Compile and return CompiledAuthzSnapshot for downstream microservice local PEP."""
    return await container.rbac_compiler.compile_snapshot(
        session, user_id, target_tenant_id
    )


@router.get("/tenants/{tenant_id}/routing")
async def get_tenant_routing_metadata(
    tenant_id: str,
    session: AsyncSession = Depends(get_session),
    container: IAMContainer = Depends(get_container),
) -> dict[str, Any]:
    """Return shard routing metadata for API gateways and downstream sharded services."""
    tenant = await container.tenant_service.get_tenant(session, tenant_id)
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
