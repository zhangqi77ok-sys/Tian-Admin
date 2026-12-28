"""IAM 授权快照解析适配器：AI 工具权限只认快照，不认声称值。

此前 harness 把工具执行上下文 permissions 硬编码为 {"*"}，旧
MCP/RAG 端点信任请求体 human_permissions / user_dept_ids /
user_roles，声称即授权，构成 AI 混淆代理人。本组件以已验证
ctx 向 IAM 内部快照端点取 CompiledAuthzSnapshot（签名内部
上下文透传，IAM 侧校验快照身份与 ctx 一致），工具权限、部门、
角色全部以快照为准；请求体声称值仅作上限与快照取交集。

fail-closed 口径：鉴权开启时快照取不到返回 503、快照与 ctx
绑定不一致返回 403，绝不回退全权限。只有显式关闭鉴权的本地
开发保留声称值/全权限兼容，SYSTEM 服务间上下文可代任意租户。
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Any

from fastapi import HTTPException, Request, status
from tian_auth_sdk.context import ActorType, TenantContext
from tian_auth_sdk.contracts import CompiledAuthzSnapshot
from tian_auth_sdk.pep import CachedSnapshotProvider, SnapshotProvider
from tian_auth_sdk.service_auth import resolve_internal_secret, service_auth_required


@dataclass(frozen=True)
class ResolvedAuthz:
    """一次请求解析出的有效授权（权限/部门/角色均为快照口径）。"""

    permissions: frozenset[str]
    dept_ids: tuple[str, ...] = ()
    roles: tuple[str, ...] = ()
    snapshot: CompiledAuthzSnapshot | None = None


def _intersect_claimed(
    snapshot_values: set[str], claimed: Any
) -> set[str]:
    """声称值仅作上限：非空时与快照取交集，空声称不缩小快照授权。"""
    claimed_set = {str(v) for v in (claimed or ()) if str(v)}
    if not claimed_set:
        return set(snapshot_values)
    if "*" in snapshot_values:
        return claimed_set
    return snapshot_values & claimed_set


class IamSnapshotResolver:
    """把已验证 ctx 解析为快照授权；provider 可注入以便测试与替换。"""

    def __init__(self, provider: SnapshotProvider | None = None) -> None:
        self._provider = provider
        self._default_provider: SnapshotProvider | None = None

    def _get_provider(self) -> SnapshotProvider:
        if self._provider is not None:
            return self._provider
        if self._default_provider is None:
            # 延迟装配：仅鉴权开启且确有普通用户请求时才连 IAM，
            # 本地开发/单测无 ctx 时不产生外部依赖。
            from tian_kernel.http_client import HttpSnapshotProvider, IamInternalClient

            base_url = os.getenv("IAM_SERVICE_URL", "http://iam-service:8001").strip()
            client = IamInternalClient(
                base_url, internal_auth_secret=resolve_internal_secret()
            )
            self._default_provider = CachedSnapshotProvider(
                HttpSnapshotProvider(client)
            )
        return self._default_provider

    async def resolve(
        self,
        request: Request,
        *,
        claimed_permissions: Any = (),
        claimed_dept_ids: Any = (),
        claimed_roles: Any = (),
    ) -> ResolvedAuthz:
        """解析有效授权；声称参数只作上限交集，永不放大快照授权。"""
        ctx: TenantContext | None = getattr(request.state, "tenant_context", None)
        if ctx is None:
            if service_auth_required():
                raise HTTPException(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    detail="缺少已验证的租户上下文，拒绝执行。",
                )
            # 显式关闭鉴权的本地开发：保留声称值，无声称时全权限兼容存量测试
            perms = {str(v) for v in (claimed_permissions or ()) if str(v)}
            return ResolvedAuthz(
                permissions=frozenset(perms or {"*"}),
                dept_ids=tuple(str(v) for v in (claimed_dept_ids or ()) if str(v)),
                roles=tuple(str(v) for v in (claimed_roles or ()) if str(v)),
            )
        if ctx.actor_type == ActorType.SYSTEM:
            # SYSTEM 是服务间系统调用，可代任意租户执行（与下游口径一致）
            return ResolvedAuthz(
                permissions=frozenset({"*"}),
                dept_ids=tuple(str(v) for v in (claimed_dept_ids or ()) if str(v)),
                roles=tuple(str(v) for v in (claimed_roles or ()) if str(v)),
            )

        try:
            snapshot = await self._get_provider().get_snapshot(
                ctx.user_id,
                ctx.effective_tenant_id,
                expected_perm_version=ctx.perm_version,
            )
        except HTTPException:
            raise
        except Exception as exc:
            # 快照取不到一律 fail-closed，绝不回退声称值或全权限
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="授权快照暂不可用，拒绝执行 AI 工具调用。",
            ) from exc

        if (
            snapshot.user_id != ctx.user_id
            or snapshot.root_tenant_id != ctx.root_tenant_id
            or snapshot.effective_tenant_id != ctx.effective_tenant_id
            or snapshot.perm_version < ctx.perm_version
        ):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="授权快照与已验证上下文绑定不一致，拒绝执行。",
            )

        dept_ids: set[str] = set()
        dept_id = snapshot.abac_facts.get("dept_id")
        if dept_id:
            dept_ids.add(str(dept_id))
        for scope in snapshot.data_scopes.values():
            dept_ids.update(str(d) for d in scope.allowed_dept_ids if d)
        dept_ids -= {str(d) for d in snapshot.excluded_dept_ids if d}

        return ResolvedAuthz(
            permissions=frozenset(
                _intersect_claimed(set(snapshot.action_perms), claimed_permissions)
            ),
            dept_ids=tuple(sorted(_intersect_claimed(dept_ids, claimed_dept_ids))),
            roles=tuple(
                sorted(_intersect_claimed(set(snapshot.role_codes), claimed_roles))
            ),
            snapshot=snapshot,
        )
