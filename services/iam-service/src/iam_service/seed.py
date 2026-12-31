"""演示种子与平台管理员 bootstrap。

演示种子（含已知口令的演示账号）仅限本地开发与 E2E 测试，
Compose 中默认关闭、须显式 AUTO_SEED_DEMO=true 才运行。
真实部署的首个平台管理员由 bootstrap_platform_admin 用运营者
注入的强口令创建，不依赖演示种子，也不会被后续运行重置。
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import FastAPI
from sqlalchemy import inspect, select
from sqlalchemy.ext.asyncio import AsyncSession
from tian_auth_sdk.contracts import DataScopeType, RiskTier
from tian_auth_sdk.rls import system_bypass_scope

from iam_service.api.deps import IAMContainer
from iam_service.models.governance import EnforcementMode, SoDRule, SoDRuleType
from iam_service.models.org import Department, RiskGrade, SiteGrid
from iam_service.models.rbac import Permission, PermType, Role
from iam_service.models.tenant import IsolationMode, Tenant, TenantType
from iam_service.models.user import User, UserType
from iam_service.schemas.governance import DelegationCreate, SoDRuleCreate
from iam_service.schemas.org import DepartmentCreate, SiteGridCreate, UserCreate
from iam_service.schemas.rbac import (
    PermissionCreate,
    RoleCreate,
    RoleDataScopeInput,
    UserRoleAssignRequest,
)
from iam_service.schemas.tenant import TenantCreate
from iam_service.seed_catalog import apply_generic_branding_updates as _apply_generic_branding_updates
from iam_service.seed_catalog import seed_dictionaries as _seed_dictionaries
from iam_service.seed_catalog import seed_lowcode_menus_and_templates as _seed_lowcode_menus_and_templates
from iam_service.seed_catalog import seed_menus as _seed_menus
from iam_service.seed_catalog import seed_positions as _seed_positions
from iam_service.seed_catalog import seed_tenant_menus as _seed_tenant_menus

DEMO_PASSWORD = "Demo@123456"
SUPER_ADMIN_USERNAME = "admin"
SUPER_ADMIN_PASSWORD = "Admin@123456"


def _tenant_summary(t: Tenant) -> dict[str, Any]:
    return {
        "id": t.id,
        "tenant_no": t.tenant_no,
        "is_platform": t.is_platform,
        "code": t.code,
        "name": t.name,
        "tenant_type": t.tenant_type,
        "parent_id": t.parent_id,
        "root_tenant_id": t.root_tenant_id,
        "path": t.path,
        "db_shard_key": t.db_shard_key,
        "feature_flags": list(t.feature_flags or []),
    }


def _user_summary(u: User, role_code: str, password: str = DEMO_PASSWORD) -> dict[str, Any]:
    return {
        "id": u.id,
        "username": u.username,
        "display_name": u.display_name,
        "password": password,
        "is_super_admin": u.is_super_admin,
        "tenant_id": u.tenant_id,
        "root_tenant_id": u.root_tenant_id,
        "dept_id": u.dept_id,
        "site_ids": list(u.site_ids or []),
        "user_type": u.user_type,
        "role_code": role_code,
    }


async def _ensure_schema_exists(container: IAMContainer) -> None:
    """仅当 schema 尚未迁移时建表（如全新 SQLite 测试），系统路径走 bypass。"""
    with system_bypass_scope():
        async with container.db.engine.connect() as conn:
            already_migrated = await conn.run_sync(
                lambda sync_conn: inspect(sync_conn).has_table("iam_tenants")
            )
    if not already_migrated:
        await container.db.init_schema()


async def _ensure_platform_super_admin(
    session: AsyncSession,
    container: IAMContainer,
    *,
    username: str = SUPER_ADMIN_USERNAME,
    password: str = SUPER_ADMIN_PASSWORD,
) -> tuple[Tenant, User]:
    """确保平台租户与超级管理员存在；已有任一超级管理员时原样返回。

    按「是否存在超级管理员」判断而非固定用户名：bootstrap 已用
    运营者口令建好管理员后，演示种子不得再造一个已知口令的
    超级管理员账号。
    """
    platform = (
        await session.execute(select(Tenant).where(Tenant.code == "platform"))
    ).scalar_one_or_none()
    if platform is None:
        platform = await container.tenant_service.create_tenant(
            session,
            TenantCreate(
                code="platform",
                name="平台管理中心",
                tenant_type=TenantType.GROUP,
                tenant_no=1,
                is_platform=True,
                isolation_mode=IsolationMode.SHARED_ROW,
                db_shard_key="shard_01",
                feature_flags=["hazard", "inspection", "ai_copilot"],
                quotas={"max_users": 100000, "max_plants": 1000},
            ),
        )

    admin_user = (
        await session.execute(
            select(User).where(User.is_super_admin.is_(True)).order_by(User.created_at)
        )
    ).scalars().first()
    if admin_user is None:
        future_iso = (datetime.now(UTC) + timedelta(days=3650)).isoformat()
        admin_user = await container.org_service.create_user(
            session,
            UserCreate(
                tenant_id=platform.id,
                username=username,
                display_name="平台超级管理员",
                password=password,
                email="admin@tian-admin.example",
                is_super_admin=True,
                abac_certs={
                    "safety_officer": {
                        "cert_no": "CERT-PLATFORM-SUPER",
                        "level": "L4",
                        "valid_until": future_iso,
                    }
                },
            ),
        )
    return platform, admin_user


async def bootstrap_platform_admin(
    app: FastAPI,
    *,
    username: str,
    password: str,
) -> dict[str, Any]:
    """首个平台管理员 bootstrap 入口：无用户 ctx，显式系统 bypass。"""
    with system_bypass_scope():
        return await _bootstrap_platform_admin_inner(
            app, username=username, password=password
        )


async def _bootstrap_platform_admin_inner(
    app: FastAPI,
    *,
    username: str,
    password: str,
) -> dict[str, Any]:
    """用运营者注入的强口令创建首个平台管理员（真实部署入口）。

    幂等：已存在任一超级管理员时不创建、不重置口令，原样返回
    现有账号。口令至少 12 位且不得是演示口令或未替换的占位符。
    同时补齐控制台必需的字典与菜单（系统数据，非演示数据）。
    """
    candidate = (password or "").strip()
    if (
        len(candidate) < 12
        or candidate in {DEMO_PASSWORD, SUPER_ADMIN_PASSWORD}
        or candidate.lower().startswith(("change_me", "change-me", "replace_with", "replace-with"))
    ):
        raise ValueError(
            "bootstrap 管理员口令过弱：至少 12 位，且不能使用演示口令或占位符，"
            "请通过 IAM_BOOTSTRAP_ADMIN_PASSWORD 注入强口令。"
        )
    container: IAMContainer = app.state.container
    await _ensure_schema_exists(container)
    async with container.db.session_factory() as session:
        existing = (
            await session.execute(
                select(User).where(User.is_super_admin.is_(True)).order_by(User.created_at)
            )
        ).scalars().first()
        platform, admin_user = await _ensure_platform_super_admin(
            session, container, username=username.strip() or SUPER_ADMIN_USERNAME, password=candidate
        )
        await _seed_dictionaries(session, container)
        await _seed_menus(session, container)
        await session.commit()
        return {
            "created": existing is None,
            "username": admin_user.username,
            "user_id": admin_user.id,
            "platform_tenant_id": platform.id,
        }


async def _collect_existing_meta(
    session: AsyncSession,
    container: IAMContainer,
) -> dict[str, Any]:
    """Reconstruct demo_meta and ensure platform admin / dicts / menus / positions exist."""
    platform, admin_user = await _ensure_platform_super_admin(session, container)
    await _seed_dictionaries(session, container)
    await _seed_menus(session, container)

    tenants = {
        t.code: t for t in (await session.execute(select(Tenant))).scalars().all()
    }
    depts = {
        (d.tenant_id, d.code): d
        for d in (await session.execute(select(Department))).scalars().all()
    }
    sites = {
        (s.tenant_id, s.code): s
        for s in (await session.execute(select(SiteGrid))).scalars().all()
    }
    users = {
        u.username: u for u in (await session.execute(select(User))).scalars().all()
    }
    roles = {
        (r.tenant_id, r.code): r
        for r in (await session.execute(select(Role))).scalars().all()
    }
    sods = {
        s.code: s for s in (await session.execute(select(SoDRule))).scalars().all()
    }

    ga = tenants["group-a"]
    sub = tenants["sub-east"]
    p1 = tenants["plant-1"]
    p2 = tenants["plant-2"]
    gb = tenants["group-b"]
    pos_ids = await _seed_positions(session, container, ga, p1, users)
    await _seed_lowcode_menus_and_templates(session, container, ga, users)
    await _seed_tenant_menus(session)
    await _apply_generic_branding_updates(session)
    await session.commit()

    return {
        "demo_password": DEMO_PASSWORD,
        "super_admin_username": SUPER_ADMIN_USERNAME,
        "super_admin_password": SUPER_ADMIN_PASSWORD,
        "tenants": {
            "platform": _tenant_summary(platform),
            "group_a": _tenant_summary(ga),
            "sub_east": _tenant_summary(sub),
            "plant_1": _tenant_summary(p1),
            "plant_2": _tenant_summary(p2),
            "group_b": _tenant_summary(gb),
        },
        "departments": {
            "p1_ehs": depts[(p1.id, "p1-ehs")].id,
            "p1_ops": depts[(p1.id, "p1-ops")].id,
            "p2_ehs": depts[(p2.id, "p2-ehs")].id,
            "gb_ehs": depts[(gb.id, "gb-ehs")].id,
        },
        "site_grids": {
            "p1_tank_zone_a": sites[(p1.id, "tank-zone-a")].id,
            "p1_tank_a1": sites[(p1.id, "tank-a1")].id,
            "p1_tank_zone_b": sites[(p1.id, "tank-zone-b")].id,
            "p2_olefin_zone": sites[(p2.id, "olefin-zone")].id,
            "gb_workshop": sites[(gb.id, "gb-workshop")].id,
        },
        "users": {
            "admin": _user_summary(admin_user, "super_admin", SUPER_ADMIN_PASSWORD),
            "director_a": _user_summary(users["director_a"], "group_safety_director"),
            "officer_p1": _user_summary(users["officer_p1"], "plant_safety_officer"),
            "grid_p1": _user_summary(users["grid_p1"], "site_grid_inspector"),
            "expired_auditor": _user_summary(
                users["expired_auditor"], "plant_safety_officer"
            ),
            "contractor_p1": _user_summary(users["contractor_p1"], "contractor"),
            "admin_b": _user_summary(users["admin_b"], "group_b_admin"),
        },
        "roles": {
            "group_safety_director": roles[(ga.id, "group_safety_director")].id,
            "plant_safety_officer": roles[(p1.id, "plant_safety_officer")].id,
            "site_grid_inspector": roles[(p1.id, "site_grid_inspector")].id,
            "group_b_admin": roles[(gb.id, "group_b_admin")].id,
        },
        "positions": pos_ids,
        "sod_rules": {code: rule.id for code, rule in sods.items()},
    }


async def seed_demo_data(app: FastAPI) -> dict[str, Any]:
    """演示种子入口：无用户 ctx，显式系统 bypass（仅限本地开发）。"""
    with system_bypass_scope():
        return await _seed_demo_data_inner(app)


async def _seed_demo_data_inner(app: FastAPI) -> dict[str, Any]:
    """幂等种入平台超管、租户、组织树、字典、菜单、岗位与 RBAC。"""
    container: IAMContainer = app.state.container
    await _ensure_schema_exists(container)

    async with container.db.session_factory() as session:
        existing_ga = (
            await session.execute(select(Tenant).where(Tenant.code == "group-a"))
        ).scalar_one_or_none()
        if existing_ga is not None:
            return await _collect_existing_meta(session, container)

        # 0. Platform Tenant #1 + Super Admin + Dictionaries + Menus
        platform, admin_user = await _ensure_platform_super_admin(session, container)
        await _seed_dictionaries(session, container)
        await _seed_menus(session, container)

        # 1. Tenants: Group A (shard_01) -> Sub East -> Plant 1 & Plant 2; Group B (shard_02)
        ga = await container.tenant_service.create_tenant(
            session,
            TenantCreate(
                code="group-a",
                name="华兴化工集团",
                tenant_type=TenantType.GROUP,
                isolation_mode=IsolationMode.SHARED_ROW,
                db_shard_key="shard_01",
                feature_flags=["hazard", "inspection", "ai_copilot"],
                quotas={"max_users": 5000, "max_plants": 50},
            ),
        )
        sub_east = await container.tenant_service.create_tenant(
            session,
            TenantCreate(
                code="sub-east",
                name="华东石化",
                tenant_type=TenantType.SUBSIDIARY,
                parent_id=ga.id,
                feature_flags=["hazard", "inspection", "ai_copilot"],
            ),
        )
        p1 = await container.tenant_service.create_tenant(
            session,
            TenantCreate(
                code="plant-1",
                name="一厂罐区",
                tenant_type=TenantType.PLANT,
                parent_id=sub_east.id,
                feature_flags=["hazard", "inspection", "ai_copilot"],
            ),
        )
        p2 = await container.tenant_service.create_tenant(
            session,
            TenantCreate(
                code="plant-2",
                name="二厂烯烃",
                tenant_type=TenantType.PLANT,
                parent_id=sub_east.id,
                feature_flags=["hazard", "inspection"],
            ),
        )
        gb = await container.tenant_service.create_tenant(
            session,
            TenantCreate(
                code="group-b",
                name="北方制造集团",
                tenant_type=TenantType.GROUP,
                isolation_mode=IsolationMode.SHARED_ROW,
                db_shard_key="shard_02",
                feature_flags=["hazard"],
                quotas={"max_users": 1000},
            ),
        )

        # 2. Administrative Departments
        p1_ehs = await container.org_service.create_department(
            session, DepartmentCreate(tenant_id=p1.id, code="p1-ehs", name="安全环保部")
        )
        p1_ops = await container.org_service.create_department(
            session,
            DepartmentCreate(
                tenant_id=p1.id, code="p1-ops", name="储运运行车间", parent_id=p1_ehs.id
            ),
        )
        p2_ehs = await container.org_service.create_department(
            session, DepartmentCreate(tenant_id=p2.id, code="p2-ehs", name="二厂安环部")
        )
        gb_ehs = await container.org_service.create_department(
            session, DepartmentCreate(tenant_id=gb.id, code="gb-ehs", name="北方安环部")
        )

        # 3. Physical EHS Safety Site Grids
        p1_zone_a = await container.org_service.create_site_grid(
            session,
            SiteGridCreate(
                tenant_id=p1.id,
                code="tank-zone-a",
                name="A区危化品储罐区",
                risk_grade=RiskGrade.CRITICAL,
                geo_fence={"type": "Polygon", "zone": "A"},
            ),
        )
        p1_tank_a1 = await container.org_service.create_site_grid(
            session,
            SiteGridCreate(
                tenant_id=p1.id,
                code="tank-a1",
                name="A1甲醇储罐",
                parent_id=p1_zone_a.id,
                risk_grade=RiskGrade.HIGH,
            ),
        )
        p1_zone_b = await container.org_service.create_site_grid(
            session,
            SiteGridCreate(
                tenant_id=p1.id,
                code="tank-zone-b",
                name="B区装卸栈台",
                risk_grade=RiskGrade.MEDIUM,
            ),
        )
        p2_olefin = await container.org_service.create_site_grid(
            session,
            SiteGridCreate(
                tenant_id=p2.id,
                code="olefin-zone",
                name="烯烃裂解装置区",
                risk_grade=RiskGrade.CRITICAL,
            ),
        )
        gb_workshop = await container.org_service.create_site_grid(
            session,
            SiteGridCreate(
                tenant_id=gb.id,
                code="gb-workshop",
                name="北方冲压车间",
                risk_grade=RiskGrade.MEDIUM,
            ),
        )

        # 4. Permissions catalog (EHS business + IAM admin & monitor menus)
        perm_specs = [
            PermissionCreate(
                code="ehs:hazard:read",
                service_name="hazard-service",
                perm_type=PermType.API,
                risk_tier=RiskTier.L0_READ,
                package_feature_key="hazard",
                description="查看隐患台账",
            ),
            PermissionCreate(
                code="ehs:hazard:create",
                service_name="hazard-service",
                perm_type=PermType.API,
                risk_tier=RiskTier.L1_DRAFT,
                package_feature_key="hazard",
                description="上报新隐患",
            ),
            PermissionCreate(
                code="ehs:hazard:update",
                service_name="hazard-service",
                perm_type=PermType.API,
                risk_tier=RiskTier.L1_DRAFT,
                package_feature_key="hazard",
                description="编辑隐患信息",
            ),
            PermissionCreate(
                code="ehs:hazard:rectify",
                service_name="hazard-service",
                perm_type=PermType.API,
                risk_tier=RiskTier.L1_DRAFT,
                package_feature_key="hazard",
                description="提交隐患整改",
            ),
            PermissionCreate(
                code="ehs:hazard:close",
                service_name="hazard-service",
                perm_type=PermType.API,
                risk_tier=RiskTier.L2_HIGH_RISK,
                package_feature_key="hazard",
                description="验收销项闭环（需SoD与高危资质）",
            ),
            PermissionCreate(
                code="mcp:hazard:list",
                service_name="hazard-service",
                perm_type=PermType.MCP_TOOL,
                risk_tier=RiskTier.L0_READ,
                package_feature_key="hazard",
                description="AI Agent 只读查询隐患",
            ),
            PermissionCreate(
                code="mcp:hazard:draft",
                service_name="hazard-service",
                perm_type=PermType.MCP_TOOL,
                risk_tier=RiskTier.L1_DRAFT,
                package_feature_key="hazard",
                description="AI Agent 起草隐患草稿",
            ),
            PermissionCreate(
                code="mcp:hazard:close_major",
                service_name="hazard-service",
                perm_type=PermType.MCP_TOOL,
                risk_tier=RiskTier.L2_HIGH_RISK,
                package_feature_key="hazard",
                description="AI Agent 申请高危隐患闭环（触发HITL）",
            ),
            PermissionCreate(
                code="ehs:inspection:read",
                service_name="inspection-service",
                perm_type=PermType.API,
                risk_tier=RiskTier.L0_READ,
                package_feature_key="inspection",
                description="查看巡检记录",
            ),
            PermissionCreate(
                code="ehs:ai:copilot",
                service_name="ai-gateway",
                perm_type=PermType.API,
                risk_tier=RiskTier.L1_DRAFT,
                package_feature_key="ai_copilot",
                description="使用 EHS AI 安全助手",
            ),
            PermissionCreate(
                code="iam:tenant:manage",
                service_name="iam-service",
                perm_type=PermType.MENU,
                risk_tier=RiskTier.L1_DRAFT,
                description="租户管理菜单",
            ),
            PermissionCreate(
                code="iam:org:manage",
                service_name="iam-service",
                perm_type=PermType.MENU,
                risk_tier=RiskTier.L1_DRAFT,
                description="部门与安全网格菜单",
            ),
            PermissionCreate(
                code="iam:position:manage",
                service_name="iam-service",
                perm_type=PermType.MENU,
                risk_tier=RiskTier.L1_DRAFT,
                description="岗位管理菜单",
            ),
            PermissionCreate(
                code="iam:user:manage",
                service_name="iam-service",
                perm_type=PermType.MENU,
                risk_tier=RiskTier.L1_DRAFT,
                description="用户管理菜单",
            ),
            PermissionCreate(
                code="iam:role:manage",
                service_name="iam-service",
                perm_type=PermType.MENU,
                risk_tier=RiskTier.L1_DRAFT,
                description="角色管理菜单",
            ),
            PermissionCreate(
                code="iam:menu:manage",
                service_name="iam-service",
                perm_type=PermType.MENU,
                risk_tier=RiskTier.L1_DRAFT,
                description="菜单管理菜单",
            ),
            PermissionCreate(
                code="iam:dict:manage",
                service_name="iam-service",
                perm_type=PermType.MENU,
                risk_tier=RiskTier.L1_DRAFT,
                description="字典管理菜单",
            ),
            PermissionCreate(
                code="iam:governance:manage",
                service_name="iam-service",
                perm_type=PermType.MENU,
                risk_tier=RiskTier.L1_DRAFT,
                description="互斥规则与代理菜单",
            ),
            PermissionCreate(
                code="iam:simulator:use",
                service_name="iam-service",
                perm_type=PermType.MENU,
                risk_tier=RiskTier.L0_READ,
                description="权限检测工具菜单",
            ),
            PermissionCreate(
                code="iam:monitor:trace",
                service_name="iam-service",
                perm_type=PermType.MENU,
                risk_tier=RiskTier.L0_READ,
                description="全链路追踪菜单",
            ),
            PermissionCreate(
                code="forms:record:read",
                service_name="ai-service",
                perm_type=PermType.MCP_TOOL,
                risk_tier=RiskTier.L0_READ,
                description="AI 工具只读查询表单单据",
            ),
            PermissionCreate(
                code="forms:record:write",
                service_name="ai-service",
                perm_type=PermType.MCP_TOOL,
                risk_tier=RiskTier.L2_HIGH_RISK,
                description="AI 工具批量修改表单单据（须 HITL 审批）",
            ),
            PermissionCreate(
                code="data_qa:query",
                service_name="ai-service",
                perm_type=PermType.MCP_TOOL,
                risk_tier=RiskTier.L0_READ,
                description="AI 受控问数（NL2DSL 只读统计）",
            ),
            PermissionCreate(
                code="iot:device:read",
                service_name="iot-service",
                perm_type=PermType.API,
                risk_tier=RiskTier.L0_READ,
                description="查看 IoT 设备与遥测",
            ),
            PermissionCreate(
                code="iot:alarm:read",
                service_name="iot-service",
                perm_type=PermType.API,
                risk_tier=RiskTier.L0_READ,
                description="查看 IoT 告警",
            ),
            PermissionCreate(
                code="iam:user:read",
                service_name="iam-service",
                perm_type=PermType.API,
                risk_tier=RiskTier.L0_READ,
                description="只读查看用户账号统计",
            ),
            PermissionCreate(
                code="sys:wf:task",
                service_name="ai-service",
                perm_type=PermType.MCP_TOOL,
                risk_tier=RiskTier.L0_READ,
                description="AI 工具只读查询本人待办审批任务",
            ),
            PermissionCreate(
                code="iam:monitor:audit",
                service_name="iam-service",
                perm_type=PermType.MENU,
                risk_tier=RiskTier.L0_READ,
                description="审计日志菜单",
            ),
        ]
        for spec in perm_specs:
            existing_p = (
                await session.execute(select(Permission).where(Permission.code == spec.code))
            ).scalar_one_or_none()
            if existing_p is None:
                await container.rbac_compiler.create_permission(session, spec)

        # 5. Roles with 8-level DataScopes & Field Masking
        r_director, _, _ = await container.rbac_compiler.create_role(
            session,
            RoleCreate(
                tenant_id=ga.id,
                code="group_safety_director",
                name="集团安全总监",
                is_template=True,
                is_system=True,
                description="集团级穿透只读与高危隐患最终审批权限",
                permission_codes=[
                    "ehs:hazard:read",
                    "ehs:hazard:create",
                    "ehs:hazard:update",
                    "ehs:hazard:rectify",
                    "ehs:hazard:close",
                    "mcp:hazard:list",
                    "mcp:hazard:draft",
                    "mcp:hazard:close_major",
                    "ehs:inspection:read",
                    "ehs:ai:copilot",
                    "iam:tenant:manage",
                    "iam:org:manage",
                    "iam:position:manage",
                    "iam:user:manage",
                    "iam:role:manage",
                    "iam:governance:manage",
                    "iam:simulator:use",
                    "iam:monitor:trace",
                    "iam:monitor:audit",
                    "forms:record:read",
                    "sys:wf:task",
                    "forms:record:write",
                    "data_qa:query",
                    "iot:device:read",
                    "iot:alarm:read",
                    "iam:user:read",
                ],
                data_scopes=[
                    RoleDataScopeInput(
                        module_key="hazard", scope_type=DataScopeType.TENANT_SUBTREE
                    ),
                    RoleDataScopeInput(
                        module_key="inspection", scope_type=DataScopeType.TENANT_SUBTREE
                    ),
                ],
                field_mask_policy={},
            ),
        )
        r_officer, _, _ = await container.rbac_compiler.create_role(
            session,
            RoleCreate(
                tenant_id=p1.id,
                code="plant_safety_officer",
                name="厂级专职安全员",
                description="本厂租户范围隐患管理（隐藏上报人实名、脱敏预估费用）",
                permission_codes=[
                    "ehs:hazard:read",
                    "ehs:hazard:create",
                    "ehs:hazard:update",
                    "ehs:hazard:rectify",
                    "ehs:hazard:close",
                    "mcp:hazard:list",
                    "mcp:hazard:draft",
                    "mcp:hazard:close_major",
                    "ehs:ai:copilot",
                    "iam:monitor:trace",
                    "forms:record:read",
                    "sys:wf:task",
                    "forms:record:write",
                    "data_qa:query",
                    "iot:device:read",
                    "iot:alarm:read",
                ],
                data_scopes=[
                    RoleDataScopeInput(module_key="hazard", scope_type=DataScopeType.TENANT),
                ],
                field_mask_policy={
                    "hazard": {
                        "reporter_real_name": "HIDDEN",
                        "estimated_cost": "MASKED",
                    }
                },
            ),
        )
        r_grid, _, _ = await container.rbac_compiler.create_role(
            session,
            RoleCreate(
                tenant_id=p1.id,
                code="site_grid_inspector",
                name="属地网格安全员",
                description="仅可查看及整改本人所辖物理安全网格内的隐患",
                permission_codes=[
                    "ehs:hazard:read",
                    "ehs:hazard:create",
                    "ehs:hazard:rectify",
                    "mcp:hazard:list",
                    "mcp:hazard:draft",
                    "iam:monitor:trace",
                ],
                data_scopes=[
                    RoleDataScopeInput(module_key="hazard", scope_type=DataScopeType.SITE_GRID),
                ],
                field_mask_policy={
                    "hazard": {
                        "reporter_real_name": "HIDDEN",
                        "estimated_cost": "MASKED",
                    }
                },
            ),
        )
        r_gb_admin, _, _ = await container.rbac_compiler.create_role(
            session,
            RoleCreate(
                tenant_id=gb.id,
                code="group_b_admin",
                name="集团B安全管理员",
                is_system=True,
                description="北方制造集团独立分片(shard_02)全量隐患管理",
                permission_codes=[
                    "ehs:hazard:read",
                    "ehs:hazard:create",
                    "ehs:hazard:update",
                    "ehs:hazard:rectify",
                    "ehs:hazard:close",
                    "mcp:hazard:list",
                    "mcp:hazard:draft",
                    "mcp:hazard:close_major",
                    "iam:org:manage",
                    "iam:position:manage",
                    "iam:user:manage",
                    "iam:role:manage",
                    "iam:monitor:trace",
                    "iam:monitor:audit",
                    "forms:record:read",
                    "sys:wf:task",
                    "iot:device:read",
                    "iam:user:read",
                ],
                data_scopes=[
                    RoleDataScopeInput(
                        module_key="hazard", scope_type=DataScopeType.TENANT_SUBTREE
                    ),
                ],
                field_mask_policy={},
            ),
        )

        # 6. Static & Dynamic SoD Rules
        sod_dyn = await container.governance_service.create_sod_rule(
            session,
            SoDRuleCreate(
                root_tenant_id=ga.id,
                code="sod_hazard_rectify_close",
                name="隐患整改与验收闭环职责分离",
                rule_type=SoDRuleType.DYNAMIC_ACTION,
                conflict_items=["ehs:hazard:rectify", "ehs:hazard:close"],
                enforcement_mode=EnforcementMode.BLOCK,
            ),
        )
        sod_static = await container.governance_service.create_sod_rule(
            session,
            SoDRuleCreate(
                root_tenant_id=ga.id,
                code="sod_static_rectifier_auditor",
                name="静态角色互斥（整改执行人与独立审计员）",
                rule_type=SoDRuleType.STATIC_ROLE,
                conflict_items=["hazard_rectifier", "hazard_auditor"],
                enforcement_mode=EnforcementMode.BLOCK,
            ),
        )

        # 7. Demo Personas (all globally unique usernames)
        now = datetime.now(UTC)
        future_iso = (now + timedelta(days=365)).isoformat()
        past_iso = (now - timedelta(days=15)).isoformat()

        u_director = await container.org_service.create_user(
            session,
            UserCreate(
                tenant_id=ga.id,
                username="director_a",
                display_name="张明 · 集团安全总监",
                password=DEMO_PASSWORD,
                email="zhangming@huaxing-chem.example",
                phone="13800001001",
                abac_certs={
                    "safety_officer": {
                        "cert_no": "CERT-SO-2026-001",
                        "level": "L4",
                        "valid_until": future_iso,
                    }
                },
            ),
        )
        u_officer = await container.org_service.create_user(
            session,
            UserCreate(
                tenant_id=p1.id,
                username="officer_p1",
                display_name="李华 · 一厂安全员",
                password=DEMO_PASSWORD,
                email="lihua@huaxing-chem.example",
                phone="13800001002",
                dept_id=p1_ehs.id,
                site_ids=[p1_zone_a.id, p1_zone_b.id],
                abac_certs={
                    "safety_officer": {
                        "cert_no": "CERT-SO-2026-002",
                        "level": "L3",
                        "valid_until": future_iso,
                    }
                },
            ),
        )
        u_grid = await container.org_service.create_user(
            session,
            UserCreate(
                tenant_id=p1.id,
                username="grid_p1",
                display_name="王强 · 属地网格员",
                password=DEMO_PASSWORD,
                email="wangqiang@huaxing-chem.example",
                dept_id=p1_ops.id,
                site_ids=[p1_zone_a.id],
                abac_certs={
                    "grid_inspector": {"cert_no": "CERT-GI-001", "valid_until": future_iso}
                },
            ),
        )
        u_expired = await container.org_service.create_user(
            session,
            UserCreate(
                tenant_id=p1.id,
                username="expired_auditor",
                display_name="赵敏 · 资质过期审核员",
                password=DEMO_PASSWORD,
                email="zhaomin@huaxing-chem.example",
                dept_id=p1_ehs.id,
                site_ids=[p1_zone_a.id, p1_zone_b.id],
                abac_certs={
                    "safety_officer": {
                        "cert_no": "CERT-SO-2024-EXPIRED",
                        "level": "L3",
                        "valid_until": past_iso,
                    }
                },
            ),
        )
        u_contractor = await container.org_service.create_user(
            session,
            UserCreate(
                tenant_id=p1.id,
                username="contractor_p1",
                display_name="陈刚 · 外部承包商",
                password=DEMO_PASSWORD,
                email="chengang@contractor.example",
                user_type=UserType.CONTRACTOR,
                safety_exam_passed=False,
                contractor_valid_until=now + timedelta(days=30),
                site_ids=[p1_zone_b.id],
            ),
        )
        u_admin_b = await container.org_service.create_user(
            session,
            UserCreate(
                tenant_id=gb.id,
                username="admin_b",
                display_name="周涛 · 集团B管理员",
                password=DEMO_PASSWORD,
                email="zhoutao@north-mfg.example",
                dept_id=gb_ehs.id,
                site_ids=[gb_workshop.id],
                abac_certs={
                    "safety_officer": {
                        "cert_no": "CERT-GB-2026-001",
                        "level": "L4",
                        "valid_until": future_iso,
                    }
                },
            ),
        )

        # 8. Role Assignments
        await container.governance_service.assign_role_to_user(
            session,
            UserRoleAssignRequest(
                user_id=u_director.id,
                role_id=r_director.id,
                tenant_id=ga.id,
                granted_scope_path=ga.path,
                enforce_anti_escalation=False,
            ),
        )
        await container.governance_service.assign_role_to_user(
            session,
            UserRoleAssignRequest(
                user_id=u_officer.id,
                role_id=r_officer.id,
                tenant_id=p1.id,
                granted_scope_path=p1.path,
                grantor_user_id=u_director.id,
            ),
        )
        await container.governance_service.assign_role_to_user(
            session,
            UserRoleAssignRequest(
                user_id=u_grid.id,
                role_id=r_grid.id,
                tenant_id=p1.id,
                granted_scope_path=p1.path,
                grantor_user_id=u_director.id,
            ),
        )
        await container.governance_service.assign_role_to_user(
            session,
            UserRoleAssignRequest(
                user_id=u_expired.id,
                role_id=r_officer.id,
                tenant_id=p1.id,
                granted_scope_path=p1.path,
                grantor_user_id=u_director.id,
            ),
        )
        await container.governance_service.assign_role_to_user(
            session,
            UserRoleAssignRequest(
                user_id=u_admin_b.id,
                role_id=r_gb_admin.id,
                tenant_id=gb.id,
                granted_scope_path=gb.path,
                enforce_anti_escalation=False,
            ),
        )

        # 9. Positions + User-Position Bindings
        users_by_name = {
            "director_a": u_director,
            "officer_p1": u_officer,
            "grid_p1": u_grid,
            "expired_auditor": u_expired,
        }
        pos_ids = await _seed_positions(session, container, ga, p1, users_by_name)

        # 10. Low-code Dynamic Form & Workflow menus + demo templates
        await _seed_lowcode_menus_and_templates(session, container, ga, users_by_name)

        # 11. Default TenantMenu ceilings
        await _seed_tenant_menus(session)

        # 11. Sample active Temporary Delegation (scoped to inspection module on Plant 1)
        await container.governance_service.create_delegation(
            session,
            DelegationCreate(
                tenant_id=p1.id,
                delegator_id=u_director.id,
                delegatee_id=u_officer.id,
                scope_modules=["inspection"],
                required_cert_keys=["safety_officer"],
                require_same_cert=True,
                valid_from=now - timedelta(hours=1),
                valid_until=now + timedelta(days=14),
                reason="集团安全总监出差期间临时委托巡检模块审批",
            ),
            actor_id=u_director.id,
        )

        await session.commit()

        return {
            "demo_password": DEMO_PASSWORD,
            "super_admin_username": SUPER_ADMIN_USERNAME,
            "super_admin_password": SUPER_ADMIN_PASSWORD,
            "tenants": {
                "platform": _tenant_summary(platform),
                "group_a": _tenant_summary(ga),
                "sub_east": _tenant_summary(sub_east),
                "plant_1": _tenant_summary(p1),
                "plant_2": _tenant_summary(p2),
                "group_b": _tenant_summary(gb),
            },
            "departments": {
                "p1_ehs": p1_ehs.id,
                "p1_ops": p1_ops.id,
                "p2_ehs": p2_ehs.id,
                "gb_ehs": gb_ehs.id,
            },
            "site_grids": {
                "p1_tank_zone_a": p1_zone_a.id,
                "p1_tank_a1": p1_tank_a1.id,
                "p1_tank_zone_b": p1_zone_b.id,
                "p2_olefin_zone": p2_olefin.id,
                "gb_workshop": gb_workshop.id,
            },
            "users": {
                "admin": _user_summary(admin_user, "super_admin", SUPER_ADMIN_PASSWORD),
                "director_a": _user_summary(u_director, "group_safety_director"),
                "officer_p1": _user_summary(u_officer, "plant_safety_officer"),
                "grid_p1": _user_summary(u_grid, "site_grid_inspector"),
                "expired_auditor": _user_summary(
                    u_expired, "plant_safety_officer"
                ),
                "contractor_p1": _user_summary(u_contractor, "contractor"),
                "admin_b": _user_summary(u_admin_b, "group_b_admin"),
            },
            "roles": {
                "group_safety_director": r_director.id,
                "plant_safety_officer": r_officer.id,
                "site_grid_inspector": r_grid.id,
                "group_b_admin": r_gb_admin.id,
            },
            "positions": pos_ids,
            "sod_rules": {
                sod_dyn.code: sod_dyn.id,
                sod_static.code: sod_static.id,
            },
        }
