"""IAM Governance: Anti-escalation Role Assignment, Static SoD, Temporary Delegations, and Offboarding."""

from __future__ import annotations

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession
from tian_auth_sdk.events import DomainEvent, EventBus
from tian_auth_sdk.telemetry import SpanKind, TraceExporter, get_current_trace_id, start_span

from iam_service.exceptions import (
    ConflictError,
    CrossTenantAccessError,
    ForbiddenError,
    NotFoundError,
    PrivilegeEscalationError,
    StaticSoDViolationError,
    ValidationError,
)
from iam_service.models.governance import (
    Delegation,
    DelegationStatus,
    EnforcementMode,
    SoDRule,
    SoDRuleType,
)
from iam_service.models.rbac import Permission, Role, RolePermission, UserRole
from iam_service.models.user import ApiKey, RefreshSession, UserStatus
from iam_service.schemas.governance import (
    DelegationCreate,
    OffboardRequest,
    OffboardResponse,
    SoDRuleCreate,
)
from iam_service.schemas.rbac import UserRoleAssignRequest
from iam_service.security import ensure_utc, is_path_within, utc_now
from iam_service.services.audit_service import AuditService
from iam_service.services.org_service import OrgService, get_valid_abac_certs
from iam_service.services.rbac_compiler import RBACCompilerService, _check_delegation_certs
from iam_service.services.tenant_service import TenantService


class GovernanceService:
    """Enforces anti-escalation, static SoD, certified temporary delegations, and one-click offboarding."""

    def __init__(
        self,
        tenant_service: TenantService,
        org_service: OrgService,
        rbac_compiler: RBACCompilerService,
        audit_service: AuditService,
        event_bus: EventBus,
        trace_exporter: TraceExporter | None = None,
    ) -> None:
        self.tenants = tenant_service
        self.org = org_service
        self.rbac = rbac_compiler
        self.audit = audit_service
        self.event_bus = event_bus
        self.trace_exporter = trace_exporter

    # ---- SoD Rule Management ----

    async def create_sod_rule(
        self,
        session: AsyncSession,
        payload: SoDRuleCreate,
        *,
        actor_id: str = "system",
    ) -> SoDRule:
        root_tenant = await self.tenants.get_tenant(session, payload.root_tenant_id)
        existing = await session.execute(
            select(SoDRule).where(
                SoDRule.root_tenant_id == root_tenant.root_tenant_id,
                SoDRule.code == payload.code,
            )
        )
        if existing.scalar_one_or_none() is not None:
            raise ConflictError(f"SoD rule '{payload.code}' already exists.")

        rule = SoDRule(
            root_tenant_id=root_tenant.root_tenant_id,
            code=payload.code,
            name=payload.name,
            rule_type=payload.rule_type.value,
            conflict_items=list(dict.fromkeys(payload.conflict_items)),
            enforcement_mode=payload.enforcement_mode.value,
            is_active=True,
        )
        session.add(rule)
        await session.flush()

        await self.audit.append_log(
            session,
            tenant_id=root_tenant.id,
            root_tenant_id=root_tenant.root_tenant_id,
            actor_id=actor_id,
            action="governance.sod_rule.create",
            resource_type="sod_rule",
            resource_id=rule.id,
            after_snapshot={
                "code": rule.code,
                "rule_type": rule.rule_type,
                "conflict_items": rule.conflict_items,
                "enforcement_mode": rule.enforcement_mode,
            },
        )
        return rule

    async def list_sod_rules(
        self,
        session: AsyncSession,
        root_tenant_id: str,
    ) -> list[SoDRule]:
        res = await session.execute(
            select(SoDRule)
            .where(SoDRule.root_tenant_id == root_tenant_id)
            .order_by(SoDRule.code.asc())
        )
        return list(res.scalars().all())

    # ---- Role Assignment with Anti-Escalation + Static SoD ----

    async def assign_role_to_user(
        self,
        session: AsyncSession,
        req: UserRoleAssignRequest,
    ) -> UserRole:
        """Assign a role to a user with Delegated Admin anti-escalation and Static SoD checks."""
        user = await self.org.get_user(session, req.user_id)
        tenant = await self.tenants.get_tenant(session, req.tenant_id)
        role_res = await session.execute(select(Role).where(Role.id == req.role_id))
        role = role_res.scalar_one_or_none()
        if role is None:
            raise NotFoundError(f"Role '{req.role_id}' not found.")

        if (
            user.root_tenant_id != tenant.root_tenant_id
            or role.root_tenant_id != tenant.root_tenant_id
        ):
            raise CrossTenantAccessError(
                "User, role, and target tenant must belong to the same root_tenant_id."
            )

        granted_scope_path = req.granted_scope_path or tenant.path
        if not is_path_within(granted_scope_path, tenant.path) and granted_scope_path != tenant.path:
            raise ValidationError(
                f"granted_scope_path '{granted_scope_path}' cannot be broader than "
                f"tenant path '{tenant.path}'."
            )

        now = utc_now()

        # 1. Delegated Admin Anti-Escalation Check
        if req.grantor_user_id and req.enforce_anti_escalation:
            await self._enforce_delegated_admin_anti_escalation(
                session,
                grantor_user_id=req.grantor_user_id,
                target_tenant=tenant,
                target_role=role,
                granted_scope_path=granted_scope_path,
                now=now,
            )

        # 2. Static SoD Conflict Check
        await self._enforce_static_sod(
            session,
            user_id=user.id,
            root_tenant_id=tenant.root_tenant_id,
            tenant_id=tenant.id,
            candidate_role=role,
            actor_id=req.grantor_user_id or "system",
            now=now,
        )

        # 3. Check duplicate assignment
        dup_res = await session.execute(
            select(UserRole).where(
                UserRole.user_id == user.id,
                UserRole.role_id == role.id,
                UserRole.tenant_id == tenant.id,
            )
        )
        existing_ur = dup_res.scalar_one_or_none()
        if existing_ur is not None:
            existing_ur.granted_scope_path = granted_scope_path
            existing_ur.expires_at = ensure_utc(req.expires_at)
            existing_ur.granted_by = req.grantor_user_id
            assignment = existing_ur
        else:
            assignment = UserRole(
                user_id=user.id,
                role_id=role.id,
                tenant_id=tenant.id,
                granted_scope_path=granted_scope_path,
                expires_at=ensure_utc(req.expires_at),
                granted_by=req.grantor_user_id,
            )
            session.add(assignment)

        await session.flush()
        new_version = await self.rbac.bump_perm_version(session, user.id, user.root_tenant_id)

        await self.audit.append_log(
            session,
            tenant_id=tenant.id,
            root_tenant_id=tenant.root_tenant_id,
            actor_id=req.grantor_user_id or "system",
            action="governance.role.assign",
            resource_type="user_role",
            resource_id=assignment.id,
            is_cross_tenant=(tenant.id != user.tenant_id),
            target_tenant_id=tenant.id,
            after_snapshot={
                "user_id": user.id,
                "role_code": role.code,
                "granted_scope_path": granted_scope_path,
                "new_perm_version": new_version,
            },
        )
        return assignment

    async def set_user_roles(
        self,
        session: AsyncSession,
        user_id: str,
        role_ids: list[str],
        *,
        tenant_id: str | None = None,
        grantor_user_id: str | None = None,
        enforce_anti_escalation: bool = False,
    ) -> tuple[list[str], list[str]]:
        """Replace a user's assigned roles with anti-escalation & Static SoD checks."""
        user = await self.org.get_user(session, user_id)
        cleaned = list(dict.fromkeys(rid for rid in role_ids if rid))
        now = utc_now()

        roles: list[Role] = []
        if cleaned:
            res = await session.execute(select(Role).where(Role.id.in_(cleaned)))
            by_id = {r.id: r for r in res.scalars().all()}
            missing = [rid for rid in cleaned if rid not in by_id]
            if missing:
                raise ValidationError(f"Unknown role_ids: {missing}")
            roles = [by_id[rid] for rid in cleaned]

        # Roles and the assignment tenant must belong to the user's root tenant;
        # a role minted in another group must never attach across the boundary.
        for role in roles:
            if role.root_tenant_id != user.root_tenant_id:
                raise CrossTenantAccessError(
                    "禁止将其他集团的角色分配给本集团用户"
                )

        # Resolve target tenant per role (use provided tenant_id or role.tenant_id)
        override_tenant = (
            await self.tenants.get_tenant(session, tenant_id) if tenant_id else None
        )
        if override_tenant is not None and override_tenant.root_tenant_id != user.root_tenant_id:
            raise CrossTenantAccessError("禁止在其他集团租户下分配角色")

        # Anti-escalation check before replacing
        if grantor_user_id and enforce_anti_escalation:
            for role in roles:
                tgt = override_tenant or await self.tenants.get_tenant(session, role.tenant_id)
                await self._enforce_delegated_admin_anti_escalation(
                    session,
                    grantor_user_id=grantor_user_id,
                    target_tenant=tgt,
                    target_role=role,
                    granted_scope_path=tgt.path,
                    now=now,
                )

        # Static SoD check across the candidate role set
        if len(roles) >= 2:
            rules_res = await session.execute(
                select(SoDRule).where(
                    SoDRule.root_tenant_id == user.root_tenant_id,
                    SoDRule.rule_type == SoDRuleType.STATIC_ROLE.value,
                    SoDRule.is_active.is_(True),
                )
            )
            combined_codes = {r.code for r in roles}
            for rule in rules_res.scalars().all():
                overlap = sorted(combined_codes & set(rule.conflict_items or []))
                if len(overlap) >= 2 and rule.enforcement_mode == EnforcementMode.BLOCK.value:
                    raise StaticSoDViolationError(
                        f"Static SoD violation ({rule.code}): conflicting roles {overlap}."
                    )

        # Remove old assignments
        old_rows = list(
            (await session.execute(select(UserRole).where(UserRole.user_id == user.id)))
            .scalars()
            .all()
        )
        for row in old_rows:
            await session.delete(row)
        await session.flush()

        for role in roles:
            tgt = override_tenant or await self.tenants.get_tenant(session, role.tenant_id)
            session.add(
                UserRole(
                    user_id=user.id,
                    role_id=role.id,
                    tenant_id=tgt.id,
                    granted_scope_path=tgt.path,
                    granted_by=grantor_user_id,
                )
            )
        await session.flush()

        new_version = await self.rbac.bump_perm_version(session, user.id, user.root_tenant_id)
        await self.audit.append_log(
            session,
            tenant_id=user.tenant_id,
            root_tenant_id=user.root_tenant_id,
            actor_id=grantor_user_id or "system",
            action="governance.user.roles.replace",
            resource_type="user",
            resource_id=user.id,
            after_snapshot={
                "role_ids": [r.id for r in roles],
                "role_codes": [r.code for r in roles],
                "new_perm_version": new_version,
            },
        )
        return [r.id for r in roles], [r.name for r in roles]

    async def _enforce_delegated_admin_anti_escalation(
        self,
        session: AsyncSession,
        *,
        grantor_user_id: str,
        target_tenant,
        target_role: Role,
        granted_scope_path: str,
        now,
    ) -> None:
        """Delegated admin cannot grant permissions or tenant scope beyond what they themselves hold."""
        grantor = await self.org.get_user(session, grantor_user_id)
        if grantor.root_tenant_id != target_tenant.root_tenant_id:
            raise CrossTenantAccessError(
                "Grantor belongs to a different root_tenant_id."
            )

        # Gather grantor's active roles covering target_tenant
        grantor_pairs = await self.rbac._get_active_user_roles_for_target(
            session, grantor.id, target_tenant, now=now
        )
        if not grantor_pairs:
            raise PrivilegeEscalationError(
                f"Delegated admin '{grantor.username}' has no active role covering "
                f"tenant '{target_tenant.code}'."
            )

        # Check scope boundary: at least one grantor assignment must cover granted_scope_path
        if not any(
            is_path_within(granted_scope_path, ur.granted_scope_path)
            for ur, _ in grantor_pairs
        ):
            raise PrivilegeEscalationError(
                f"Delegated admin '{grantor.username}' cannot grant scope '{granted_scope_path}' "
                "beyond their own granted_scope_path."
            )

        # Gather all permissions held by grantor on target_tenant
        grantor_role_ids = [r.id for _, r in grantor_pairs]
        gp_res = await session.execute(
            select(Permission.code)
            .join(RolePermission, RolePermission.permission_id == Permission.id)
            .where(RolePermission.role_id.in_(grantor_role_ids))
        )
        grantor_perms = set(gp_res.scalars().all())

        # Gather all permissions in target_role
        tp_res = await session.execute(
            select(Permission.code)
            .join(RolePermission, RolePermission.permission_id == Permission.id)
            .where(RolePermission.role_id == target_role.id)
        )
        target_perms = set(tp_res.scalars().all())

        if "*" not in grantor_perms:
            escalated = sorted(target_perms - grantor_perms)
            if escalated:
                raise PrivilegeEscalationError(
                    f"Privilege escalation blocked: grantor '{grantor.username}' cannot grant "
                    f"role '{target_role.code}' containing unheld permissions: {escalated}."
                )

    async def _enforce_static_sod(
        self,
        session: AsyncSession,
        *,
        user_id: str,
        root_tenant_id: str,
        tenant_id: str,
        candidate_role: Role,
        actor_id: str,
        now,
    ) -> None:
        """Check active STATIC_ROLE SoD rules before assigning candidate_role to user_id."""
        rules_res = await session.execute(
            select(SoDRule).where(
                SoDRule.root_tenant_id == root_tenant_id,
                SoDRule.rule_type == SoDRuleType.STATIC_ROLE.value,
                SoDRule.is_active.is_(True),
            )
        )
        rules = list(rules_res.scalars().all())
        if not rules:
            return

        # Gather user's current active role codes within the same root_tenant_id
        ur_res = await session.execute(
            select(UserRole, Role.code)
            .join(Role, Role.id == UserRole.role_id)
            .where(
                UserRole.user_id == user_id,
                Role.root_tenant_id == root_tenant_id,
            )
        )
        existing_codes: set[str] = set()
        for ur, role_code in ur_res.all():
            exp = ensure_utc(ur.expires_at)
            if exp is not None and exp <= now:
                continue
            existing_codes.add(role_code)

        combined_codes = existing_codes | {candidate_role.code}
        for rule in rules:
            conflict_set = set(rule.conflict_items or [])
            if candidate_role.code not in conflict_set:
                continue
            overlap = sorted(combined_codes & conflict_set)
            if len(overlap) >= 2:
                if rule.enforcement_mode == EnforcementMode.BLOCK.value:
                    raise StaticSoDViolationError(
                        f"Static SoD violation ({rule.code}): cannot assign role "
                        f"'{candidate_role.code}' because user already holds conflicting role(s): {overlap}."
                    )
                await self.audit.append_log(
                    session,
                    tenant_id=tenant_id,
                    root_tenant_id=root_tenant_id,
                    actor_id=actor_id,
                    action="governance.sod.static_warn",
                    resource_type="user",
                    resource_id=user_id,
                    after_snapshot={
                        "rule_code": rule.code,
                        "conflicting_roles": overlap,
                    },
                )

    # ---- Temporary Delegation CRUD ----

    async def create_delegation(
        self,
        session: AsyncSession,
        payload: DelegationCreate,
        *,
        actor_id: str | None = None,
    ) -> Delegation:
        if payload.delegator_id == payload.delegatee_id:
            raise ValidationError("Cannot delegate permissions to oneself.")

        valid_from = ensure_utc(payload.valid_from)
        valid_until = ensure_utc(payload.valid_until)
        if valid_from is None or valid_until is None or valid_until <= valid_from:
            raise ValidationError("valid_until must be strictly after valid_from.")

        tenant = await self.tenants.get_tenant(session, payload.tenant_id)
        delegator = await self.org.get_user(session, payload.delegator_id)
        delegatee = await self.org.get_user(session, payload.delegatee_id)

        if (
            delegator.root_tenant_id != tenant.root_tenant_id
            or delegatee.root_tenant_id != tenant.root_tenant_id
        ):
            raise CrossTenantAccessError(
                "Delegator, delegatee, and tenant must belong to the same root_tenant_id."
            )
        if delegator.status != UserStatus.ACTIVE.value or delegatee.status != UserStatus.ACTIVE.value:
            raise ForbiddenError("Both delegator and delegatee must be active users.")

        now = utc_now()
        delegation = Delegation(
            root_tenant_id=tenant.root_tenant_id,
            tenant_id=tenant.id,
            delegator_id=delegator.id,
            delegatee_id=delegatee.id,
            scope_modules=list(payload.scope_modules or ["*"]),
            required_cert_keys=list(payload.required_cert_keys or []),
            require_same_cert=payload.require_same_cert,
            valid_from=valid_from,
            valid_until=valid_until,
            status=DelegationStatus.ACTIVE.value,
            reason=payload.reason,
        )

        # Immediate certification parity check at delegation creation time
        if payload.require_same_cert:
            delegator_certs = get_valid_abac_certs(delegator.abac_certs, now=now)
            delegatee_certs = get_valid_abac_certs(delegatee.abac_certs, now=now)
            if not _check_delegation_certs(delegation, delegator_certs, delegatee_certs):
                raise ForbiddenError(
                    "Delegation denied: delegatee lacks required valid safety certifications "
                    "matching the delegator (require_same_cert=True).",
                    code="DELEGATION_CERT_MISMATCH",
                )

        session.add(delegation)
        await session.flush()

        await self.rbac.bump_perm_version(session, delegatee.id, delegatee.root_tenant_id)

        await self.audit.append_log(
            session,
            tenant_id=tenant.id,
            root_tenant_id=tenant.root_tenant_id,
            actor_id=actor_id or delegator.id,
            action="governance.delegation.create",
            resource_type="delegation",
            resource_id=delegation.id,
            after_snapshot={
                "delegator_id": delegator.id,
                "delegatee_id": delegatee.id,
                "scope_modules": delegation.scope_modules,
                "require_same_cert": delegation.require_same_cert,
                "valid_until": valid_until.isoformat(),
            },
        )
        return delegation

    async def revoke_delegation(
        self,
        session: AsyncSession,
        delegation_id: str,
        *,
        actor_id: str = "system",
    ) -> Delegation:
        res = await session.execute(select(Delegation).where(Delegation.id == delegation_id))
        delegation = res.scalar_one_or_none()
        if delegation is None:
            raise NotFoundError(f"Delegation '{delegation_id}' not found.")

        delegation.status = DelegationStatus.REVOKED.value
        await session.flush()
        await self.rbac.bump_perm_version(
            session, delegation.delegatee_id, delegation.root_tenant_id
        )

        await self.audit.append_log(
            session,
            tenant_id=delegation.tenant_id,
            root_tenant_id=delegation.root_tenant_id,
            actor_id=actor_id,
            action="governance.delegation.revoke",
            resource_type="delegation",
            resource_id=delegation.id,
            after_snapshot={"status": delegation.status},
        )
        return delegation

    async def list_delegations(
        self,
        session: AsyncSession,
        *,
        tenant_id: str | None = None,
        root_tenant_id: str | None = None,
        delegatee_id: str | None = None,
    ) -> list[Delegation]:
        """List temporary delegations optionally filtered by tenant_id, root_tenant_id, or delegatee."""
        stmt = select(Delegation)
        if tenant_id:
            stmt = stmt.where(Delegation.tenant_id == tenant_id)
        if root_tenant_id:
            stmt = stmt.where(Delegation.root_tenant_id == root_tenant_id)
        if delegatee_id:
            stmt = stmt.where(Delegation.delegatee_id == delegatee_id)
        stmt = stmt.order_by(Delegation.created_at.desc())
        res = await session.execute(stmt)
        return list(res.scalars().all())

    # ---- One-Click Offboarding ----

    async def offboard_user(
        self,
        session: AsyncSession,
        user_id: str,
        req: OffboardRequest,
    ) -> OffboardResponse:
        """One-click offboarding: disable user, revoke sessions/delegations, bump version, emit event."""
        user = await self.org.get_user(session, user_id)
        # 超级管理员保护红线：禁止任何人对平台超管账号执行离职/禁用，禁止跨集团离职他人
        if user.username == "admin":
            raise ForbiddenError("禁止对平台超级管理员执行离职操作")
        from tian_auth_sdk.context import get_tenant_context

        actor_ctx = get_tenant_context()
        if actor_ctx is not None:
            if actor_ctx.user_id == user.id:
                raise ForbiddenError("禁止对自己执行一键离职操作")
            if actor_ctx.effective_tenant_path.strip("/") != "platform" and user.root_tenant_id != actor_ctx.root_tenant_id:
                raise CrossTenantAccessError("无权对其他集团用户执行离职操作")
        before_status = user.status
        now = utc_now()

        # 1. Disable user
        user.status = UserStatus.OFFBOARDED.value

        # 2. Revoke all active refresh sessions
        sess_res = await session.execute(
            select(RefreshSession).where(
                RefreshSession.user_id == user.id,
                RefreshSession.is_revoked.is_(False),
            )
        )
        active_sessions = list(sess_res.scalars().all())
        for rs in active_sessions:
            rs.is_revoked = True
            rs.revoked_at = now

        # 3. Revoke all active delegations involving this user (as delegator or delegatee)
        del_res = await session.execute(
            select(Delegation).where(
                Delegation.status == DelegationStatus.ACTIVE.value,
                (Delegation.delegator_id == user.id) | (Delegation.delegatee_id == user.id),
            )
        )
        active_delegations = list(del_res.scalars().all())
        affected_delegatees: set[str] = set()
        for d in active_delegations:
            d.status = DelegationStatus.REVOKED.value
            if d.delegatee_id != user.id:
                affected_delegatees.add(d.delegatee_id)

        # 4. Deactivate service API keys tied to this user
        await session.execute(
            update(ApiKey)
            .where(ApiKey.service_user_id == user.id, ApiKey.is_active.is_(True))
            .values(is_active=False)
        )

        # 5. Bump perm_version for offboarded user (and any delegatees whose delegations ended)
        new_version = await self.rbac.bump_perm_version(session, user.id, user.root_tenant_id)
        for delegatee_id in affected_delegatees:
            await self.rbac.bump_perm_version(session, delegatee_id, user.root_tenant_id)

        await session.flush()

        # 6. Audit log
        await self.audit.append_log(
            session,
            tenant_id=user.tenant_id,
            root_tenant_id=user.root_tenant_id,
            actor_id=req.actor_id or "system",
            action="governance.user.offboard",
            resource_type="user",
            resource_id=user.id,
            before_snapshot={"status": before_status},
            after_snapshot={
                "status": user.status,
                "revoked_sessions": len(active_sessions),
                "revoked_delegations": len(active_delegations),
                "new_perm_version": new_version,
                "handoff_user_id": req.handoff_user_id,
                "reason": req.reason,
            },
        )

        # 7. Emit UserOffboarded event via EventBus for downstream cache invalidation & task handoff
        with start_span(
            "governance.emit_offboard_event",
            service_name="iam-service",
            kind=SpanKind.EVENT,
            exporter=self.trace_exporter,
            attributes={"user_id": user.id, "new_perm_version": new_version},
        ):
            event = DomainEvent(
                event_type="UserOffboarded",
                root_tenant_id=user.root_tenant_id,
                tenant_id=user.tenant_id,
                actor_id=req.actor_id or "system",
                trace_id=get_current_trace_id(),
                payload={
                    "user_id": user.id,
                    "username": user.username,
                    "tenant_id": user.tenant_id,
                    "root_tenant_id": user.root_tenant_id,
                    "new_perm_version": new_version,
                    "handoff_user_id": req.handoff_user_id,
                    "reason": req.reason,
                },
            )
            await self.event_bus.publish(event)

        return OffboardResponse(
            user_id=user.id,
            root_tenant_id=user.root_tenant_id,
            status=user.status,
            revoked_sessions=len(active_sessions),
            revoked_delegations=len(active_delegations),
            new_perm_version=new_version,
            event_id=event.event_id,
        )
