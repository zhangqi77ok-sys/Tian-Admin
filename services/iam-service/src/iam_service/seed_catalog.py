"""目录类种子组件：字典、菜单、岗位与低代码模板。

从 seed.py 拆出（P2 巨型文件拆分）：这里只放与演示账号编排无关的
目录数据种子，全部幂等，可被演示种子与管理员 bootstrap 共用；
seed.py 保留 bootstrap 与演示数据编排，并以原私有名字 re-export。
"""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from tian_auth_sdk.contracts import RiskTier
from tian_auth_sdk.token import encrypt_field

from iam_service.api.deps import IAMContainer
from iam_service.models.rbac import Permission, PermType
from iam_service.models.storage import StorageConfig
from iam_service.models.system import DictItem, DictType, Menu, MenuType, Position, TenantMenu
from iam_service.models.tenant import Tenant
from iam_service.models.user import User
from iam_service.schemas.rbac import PermissionCreate
from iam_service.schemas.system import DictItemCreate, DictTypeCreate, MenuCreate, PositionCreate

__all__ = [
    "apply_generic_branding_updates",
    "seed_dictionaries",
    "seed_lowcode_menus_and_templates",
    "seed_menu_buttons",
    "seed_menus",
    "seed_positions",
    "seed_tenant_menus",
]


async def seed_dictionaries(session: AsyncSession, container: IAMContainer) -> None:
    """Idempotently seed standard flat dictionaries and 3-level tree `hazard_category`."""
    flat_specs: list[tuple[str, str, str, list[tuple[str, str, str, int]]]] = [
        (
            "tenant_type",
            "租户层级类型",
            "组织层级分类",
            [
                ("GROUP", "集团总部", "blue", 1),
                ("SUBSIDIARY", "子公司", "green", 2),
                ("PLANT", "工厂/基地", "orange", 3),
            ],
        ),
        (
            "isolation_mode",
            "租户隔离模式",
            "多租户数据库隔离策略",
            [
                ("SHARED_ROW", "共享行级隔离", "blue", 1),
                ("DEDICATED_SCHEMA", "独立 Schema", "orange", 2),
                ("DEDICATED_DB", "独享数据库", "red", 3),
            ],
        ),
        (
            "data_scope",
            "数据权限范围",
            "8级行级数据权限模型",
            [
                ("SELF", "仅本人", "default", 1),
                ("SELF_AND_PARTICIPANT", "本人及参与", "default", 2),
                ("DEPT", "本部门", "blue", 3),
                ("DEPT_SUBTREE", "本部门及下属", "blue", 4),
                ("SITE_GRID", "属地安全网格", "orange", 5),
                ("TENANT", "本租户", "green", 6),
                ("TENANT_SUBTREE", "本租户及下属", "green", 7),
                ("CUSTOM", "自定义范围", "blue", 8),
            ],
        ),
        (
            "user_type",
            "人员类型",
            "内部员工、承包商及服务账号",
            [
                ("INTERNAL", "内部员工", "blue", 1),
                ("CONTRACTOR", "外部承包商", "orange", 2),
                ("SERVICE", "服务账号", "default", 3),
            ],
        ),
        (
            "status",
            "通用状态",
            "启用/停用/离职状态字典",
            [
                ("ACTIVE", "正常", "green", 1),
                ("DISABLED", "停用", "orange", 2),
                ("OFFBOARDED", "已离职", "red", 3),
                ("LOCKED", "已锁定", "red", 4),
                ("SUSPENDED", "已挂起", "orange", 5),
                ("REVOKED", "已撤销", "red", 6),
                ("EXPIRED", "已过期", "orange", 7),
            ],
        ),
        (
            "actor_type",
            "调用者身份类型",
            "区分人工与自动化主体",
            [
                ("HUMAN", "人工用户", "blue", 1),
                ("AI_AGENT", "AI 智能体", "orange", 2),
                ("IOT", "物联网设备", "green", 3),
                ("SYSTEM", "系统任务", "default", 4),
            ],
        ),
        (
            "feature_module",
            "SaaS 功能模块",
            "租户可开通的功能模块清单",
            [
                ("hazard", "核心管理", "orange", 1),
                ("inspection", "审批工作流", "blue", 2),
                ("ai_copilot", "AI 智能助手", "green", 3),
                ("ptw", "数据分析", "blue", 4),
                ("incident", "消息中心", "red", 5),
                ("training", "开放接口", "default", 6),
            ],
        ),
        (
            "audit_action",
            "审计操作类型",
            "防篡改审计日志动作翻译",
            [
                ("auth.login", "用户登录", "blue", 1),
                ("auth.tenant.switch", "切换租户视角", "orange", 2),
                ("tenant.create", "创建租户", "green", 3),
                ("org.user.create", "创建用户", "green", 4),
                ("rbac.role.create", "创建角色", "blue", 5),
                ("governance.role.assign", "分配角色", "blue", 6),
                ("governance.sod_rule.create", "创建互斥规则", "orange", 7),
                ("governance.delegation.create", "创建临时代理", "orange", 8),
                ("governance.user.offboard", "一键离职", "red", 9),
                ("tenant.feature_flags.update", "更新套餐功能", "blue", 10),
            ],
        ),
        (
            "form_category",
            "动态表单分类",
            "低代码动态表单业务分类",
            [
                ("GENERAL", "通用表单", "blue", 1),
                ("FINANCE", "财务报销", "green", 2),
                ("HR", "人事行政", "orange", 3),
                ("IT", "IT 运维", "blue", 4),
                ("PROCUREMENT", "采购合同", "default", 5),
                ("APPROVAL", "综合审批", "green", 6),
            ],
        ),
        (
            "config_scope",
            "配置作用域",
            "分布式热加载配置层级",
            [
                ("GLOBAL", "平台全局", "blue", 1),
                ("SERVICE", "微服务级", "cyan", 2),
                ("TENANT", "租户覆盖", "purple", 3),
            ],
        ),
        (
            "storage_isolation_mode",
            "存储隔离模式",
            "动态分库与分表路由隔离策略",
            [
                ("SHARED_TABLE_RLS", "共享表 RLS", "blue", 1),
                ("SHARED_DB_TABLE_SHARD", "共享库分表", "cyan", 2),
                ("DEDICATED_DB", "独立物理库", "orange", 3),
            ],
        ),
        (
            "storage_migration_state",
            "存储迁移状态",
            "租户在线分片迁移状态机",
            [
                ("ACTIVE", "运行中", "green", 1),
                ("DUAL_WRITE", "双写迁移", "orange", 2),
                ("VERIFY", "数据对账", "blue", 3),
                ("CUTOVER", "切流完成", "green", 4),
            ],
        ),
        (
            "plugin_status",
            "插件运行状态",
            "热插拔业务模块插件状态",
            [
                ("ENABLED", "已启用", "green", 1),
                ("DISABLED", "已停用", "default", 2),
                ("INSTALLED", "已安装", "blue", 3),
                ("ERROR", "异常", "red", 4),
            ],
        ),
        (
            "scheduler_run_status",
            "定时任务执行状态",
            "分布式调度运行结果",
            [
                ("SUCCEEDED", "执行成功", "green", 1),
                ("SKIPPED_LOCKED", "租约跳过", "gold", 2),
                ("RUNNING", "执行中", "blue", 3),
                ("FAILED", "执行失败", "red", 4),
            ],
        ),
        (
            "ai_hitl_status",
            "AI 人工确认状态",
            "高危 MCP 工具 HITL 审批状态",
            [
                ("PENDING", "待确认", "orange", 1),
                ("APPROVED", "已批准", "green", 2),
                ("REJECTED", "已驳回", "red", 3),
            ],
        ),
        (
            "open_app_status",
            "开放应用状态",
            "第三方 OpenAPI 应用状态",
            [
                ("ACTIVE", "已启用", "green", 1),
                ("DISABLED", "已停用", "default", 2),
                ("REVOKED", "已吊销", "red", 3),
            ],
        ),
        (
            "iot_protocol",
            "物联网协议类型",
            "协议插件新增时可选的设备接入协议",
            [
                ("MQTT", "MQTT", "blue", 1),
                ("HTTP", "HTTP", "cyan", 2),
                ("MODBUS_TCP", "Modbus TCP", "purple", 3),
            ],
        ),
        (
            "open_api_scope",
            "开放接口权限范围",
            "第三方应用可申请的 OpenAPI Scope",
            [
                ("open:forms:read", "读取动态表单", "blue", 1),
                ("open:forms:write", "提交动态表单", "cyan", 2),
                ("open:workflows:start", "发起审批流程", "purple", 3),
                ("open:iot:ingest", "上报设备遥测", "green", 4),
                ("open:ai:invoke", "调用 AI 能力", "orange", 5),
            ],
        ),
    ]

    for code, name, remark, items in flat_specs:
        dt = (
            await session.execute(select(DictType).where(DictType.code == code))
        ).scalar_one_or_none()
        if dt is None:
            await container.dict_service.create_type(
                session,
                DictTypeCreate(code=code, name=name, is_tree=False, remark=remark),
            )
        for val, label, color, order in items:
            exists = (
                await session.execute(
                    select(DictItem).where(
                        DictItem.dict_type_code == code, DictItem.value == val
                    )
                )
            ).scalar_one_or_none()
            if exists is None:
                await container.dict_service.create_item(
                    session,
                    DictItemCreate(
                        dict_type_code=code,
                        label=label,
                        value=val,
                        tag_color=color,
                        sort_order=order,
                    ),
                )

    # Generic 3-level tree dictionary: business_category
    bc_type = (
        await session.execute(select(DictType).where(DictType.code == "business_category"))
    ).scalar_one_or_none()
    if bc_type is None:
        await container.dict_service.create_type(
            session,
            DictTypeCreate(
                code="business_category",
                name="业务分类树",
                is_tree=True,
                remark="通用三级树形业务分类示例",
            ),
        )

    async def _ensure_bc_item(
        val: str, label: str, color: str, order: int, parent_id: str | None = None
    ) -> DictItem:
        existing = (
            await session.execute(
                select(DictItem).where(
                    DictItem.dict_type_code == "business_category",
                    DictItem.value == val,
                )
            )
        ).scalar_one_or_none()
        if existing is not None:
            return existing
        return await container.dict_service.create_item(
            session,
            DictItemCreate(
                dict_type_code="business_category",
                parent_id=parent_id,
                label=label,
                value=val,
                tag_color=color,
                sort_order=order,
            ),
        )

    cat1 = await _ensure_bc_item("cat_ops", "运营管理", "blue", 1)
    cat1_sub = await _ensure_bc_item("cat_ops_process", "流程审批", "blue", 1, cat1.id)
    await _ensure_bc_item("cat_ops_approval", "常规审批", "green", 1, cat1_sub.id)
    await _ensure_bc_item("cat_ops_exception", "例外审批", "orange", 2, cat1_sub.id)
    cat2 = await _ensure_bc_item("cat_data", "数据资产", "green", 2)
    await _ensure_bc_item("cat_data_report", "经营报表", "blue", 1, cat2.id)
    await _ensure_bc_item("cat_data_export", "导出任务", "default", 2, cat2.id)


async def seed_menu_buttons(session: AsyncSession, container: IAMContainer) -> None:
    """Idempotently seed BUTTON permission rows under every leaf MENU."""
    button_specs: dict[str, list[tuple[str, str]]] = {
        "tenants": [
            ("新增顶级集团", "iam:tenant:create_root"),
            ("新增下级", "iam:tenant:create"),
            ("编辑", "iam:tenant:update"),
            ("权限校验", "iam:tenant:drilldown"),
        ],
        "org": [
            ("新增部门", "iam:dept:create"),
            ("编辑部门", "iam:dept:update"),
            ("删除部门", "iam:dept:delete"),
            ("新增安全网格", "iam:site_grid:create"),
            ("编辑网格", "iam:site_grid:update"),
            ("删除网格", "iam:site_grid:delete"),
        ],
        "positions": [
            ("新增", "iam:position:create"),
            ("编辑", "iam:position:update"),
            ("删除", "iam:position:delete"),
        ],
        "users": [
            ("新增", "iam:user:create"),
            ("编辑", "iam:user:update"),
            ("重置密码", "iam:user:reset_password"),
            ("分配角色", "iam:user:assign_roles"),
            ("一键离职", "iam:user:offboard"),
        ],
        "roles": [
            ("新增", "iam:role:create"),
            ("编辑", "iam:role:update"),
            ("删除", "iam:role:delete"),
            ("分配菜单", "iam:role:assign_menus"),
        ],
        "menus": [
            ("新增", "iam:menu:create"),
            ("编辑", "iam:menu:update"),
            ("删除", "iam:menu:delete"),
        ],
        "dicts": [
            ("新增", "iam:dict:create"),
            ("编辑", "iam:dict:update"),
            ("删除", "iam:dict:delete"),
        ],
        "qualifications": [
            ("新增资质", "iam:qual:create"),
            ("编辑资质", "iam:qual:update"),
            ("删除资质", "iam:qual:delete"),
        ],
        "storage": [
            ("新增渠道", "iam:storage:create"),
            ("切换默认", "iam:storage:default"),
            ("上传文件", "iam:file:upload"),
        ],
        "governance": [
            ("新增规则", "iam:sod:create"),
            ("新增代理", "iam:delegation:create"),
            ("撤销代理", "iam:delegation:revoke"),
        ],
        "simulator": [
            ("执行检测", "iam:simulator:evaluate"),
        ],
        "traces": [
            ("查看详情", "monitor:trace:view"),
        ],
        "audit": [
            ("校验哈希链", "monitor:audit:verify"),
        ],
    }

    menus = list(
        (await session.execute(select(Menu).where(Menu.menu_type == MenuType.MENU.value)))
        .scalars()
        .all()
    )
    existing_buttons = list(
        (await session.execute(select(Menu).where(Menu.menu_type == MenuType.BUTTON.value)))
        .scalars()
        .all()
    )
    existing_by_parent_title = {(b.parent_id, b.title) for b in existing_buttons}
    existing_perm_codes = {b.perm_code for b in existing_buttons if b.perm_code}

    for menu in menus:
        specs = button_specs.get(menu.route_key or "")
        if not specs:
            continue
        for idx, (title, perm_code) in enumerate(specs, start=1):
            if (menu.id, title) in existing_by_parent_title or perm_code in existing_perm_codes:
                continue
            await container.menu_service.create_menu(
                session,
                MenuCreate(
                    parent_id=menu.id,
                    menu_type=MenuType.BUTTON,
                    title=title,
                    perm_code=perm_code,
                    sort_order=idx,
                    visible=True,
                ),
            )
            existing_by_parent_title.add((menu.id, title))
            existing_perm_codes.add(perm_code)

    # Sync all MENU/BUTTON perm_codes into iam_permissions catalog so RBAC role edits never fail
    existing_perms = {
        p for (p,) in (await session.execute(select(Permission.code))).all()
    }
    all_menus = list((await session.execute(select(Menu))).scalars().all())
    for m in all_menus:
        if not m.perm_code or m.perm_code in existing_perms:
            continue
        service_name = "hazard-service" if m.perm_code.startswith(("ehs:", "mcp:")) else "iam-service"
        perm_type = (
            PermType.BUTTON
            if m.menu_type == MenuType.BUTTON.value
            else PermType.MENU
        )
        await container.rbac_compiler.create_permission(
            session,
            PermissionCreate(
                code=m.perm_code,
                service_name=service_name,
                perm_type=perm_type,
                risk_tier=RiskTier.L1_DRAFT,
                description=f"{m.title} ({m.menu_type})",
            ),
        )
        existing_perms.add(m.perm_code)


async def apply_generic_branding_updates(session: AsyncSession) -> None:
    """Idempotently apply generic base-platform labels & menu visibility on existing DBs."""
    # Remove EHS vertical directory/menus/buttons cleanly on existing DBs & rename org -> 部门管理
    menus = list((await session.execute(select(Menu))).scalars().all())
    tian_menu_ids: set[str] = {
        m.id
        for m in menus
        if m.route_key in ("ehs_dir", "hazards", "hitl")
        or (m.perm_code and (m.perm_code.startswith("ehs:hazard:") or m.perm_code.startswith("mcp:hazard:")))
    }
    # Include any children of EHS menus
    changed = True
    while changed:
        changed = False
        for m in menus:
            if m.parent_id in tian_menu_ids and m.id not in tian_menu_ids:
                tian_menu_ids.add(m.id)
                changed = True
    if tian_menu_ids:
        from sqlalchemy import delete as sa_delete

        from iam_service.models.menu import RoleMenu, TenantMenu

        await session.execute(sa_delete(RoleMenu).where(RoleMenu.menu_id.in_(tian_menu_ids)))
        await session.execute(sa_delete(TenantMenu).where(TenantMenu.menu_id.in_(tian_menu_ids)))
        await session.execute(sa_delete(Menu).where(Menu.id.in_(tian_menu_ids)))
    for m in menus:
        if m.id not in tian_menu_ids and m.route_key == "org" and m.title != "部门管理":
            m.title = "部门管理"

    # Remove EHS-specific dictionaries from existing DBs
    from sqlalchemy import delete as sa_delete

    await session.execute(
        sa_delete(DictItem).where(
            DictItem.dict_type_code.in_(("hazard_category", "hazard_status", "risk_level"))
        )
    )
    await session.execute(
        sa_delete(DictType).where(DictType.code.in_(("hazard_category", "hazard_status", "risk_level")))
    )

    # Genericize seeded tenant display names
    tenant_renames = {
        "group-a": "华兴控股集团",
        "sub-east": "华东分公司",
        "plant-1": "华东一号基地",
        "plant-2": "华东二号基地",
        "group-b": "北方实业集团",
    }
    tenants = list((await session.execute(select(Tenant))).scalars().all())
    for t in tenants:
        if t.code in tenant_renames:
            t.name = tenant_renames[t.code]

    # Genericize seeded user display names
    user_renames = {
        "director_a": "张明 · 集团管理员",
        "officer_p1": "李华 · 业务管理员",
        "grid_p1": "王强 · 区域专员",
        "expired_auditor": "赵敏 · 审核员",
        "contractor_p1": "陈刚 · 外部合作方",
        "admin_b": "周涛 · 集团B管理员",
    }
    users = list((await session.execute(select(User))).scalars().all())
    for u in users:
        if u.username in user_renames:
            u.display_name = user_renames[u.username]

    # Genericize seeded position display names
    pos_renames = {
        "group_safety_dir": "集团总监",
        "plant_mgr": "分公司负责人",
        "safety_officer": "部门经理",
        "workshop_chief": "业务专员",
        "grid_inspector": "审核专员",
    }
    positions = list((await session.execute(select(Position))).scalars().all())
    for p in positions:
        if p.code in pos_renames:
            p.name = pos_renames[p.code]

    # Genericize feature_module dict item labels
    fm_renames = {
        "hazard": "核心管理",
        "inspection": "审批工作流",
        "ai_copilot": "AI 智能助手",
        "ptw": "数据分析",
        "incident": "消息中心",
        "training": "开放接口",
    }
    fm_items = list(
        (
            await session.execute(
                select(DictItem).where(DictItem.dict_type_code == "feature_module")
            )
        )
        .scalars()
        .all()
    )
    for item in fm_items:
        if item.value in fm_renames:
            item.label = fm_renames[item.value]
    await session.flush()


async def seed_menus(session: AsyncSession, container: IAMContainer) -> None:
    """Idempotently seed the enterprise navigation menu tree and BUTTON permissions."""
    existing_any = (await session.execute(select(Menu).limit(1))).scalar_one_or_none()
    if existing_any is not None:
        await seed_menu_buttons(session, container)
        await apply_generic_branding_updates(session)
        return

    # 1. 工作台
    await container.menu_service.create_menu(
        session,
        MenuCreate(
            menu_type=MenuType.MENU,
            title="工作台",
            route_key="dashboard",
            route_path="/dashboard",
            icon="LayoutDashboard",
            perm_code=None,
            sort_order=1,
        ),
    )

    # 2. 系统管理
    sys_dir = await container.menu_service.create_menu(
        session,
        MenuCreate(
            menu_type=MenuType.DIR,
            title="系统管理",
            route_key="system",
            route_path="/system",
            icon="Settings",
            sort_order=2,
        ),
    )
    sys_children = [
        ("租户管理", "tenants", "/system/tenants", "Building2", "iam:tenant:manage", 1),
        ("部门管理", "org", "/system/org", "Network", "iam:org:manage", 2),
        ("岗位管理", "positions", "/system/positions", "Briefcase", "iam:position:manage", 3),
        ("用户管理", "users", "/system/users", "Users", "iam:user:manage", 4),
        ("角色管理", "roles", "/system/roles", "Shield", "iam:role:manage", 5),
        ("菜单管理", "menus", "/system/menus", "Menu", "iam:menu:manage", 6),
        ("字典管理", "dicts", "/system/dicts", "BookOpen", "iam:dict:manage", 7),
        ("资质管理", "qualifications", "/system/qualifications", "FileCheck2", "iam:qual:manage", 8),
        ("上传配置", "storage", "/system/storage", "HardDrive", "iam:storage:manage", 9),
    ]
    for title, rkey, rpath, icon, perm, order in sys_children:
        await container.menu_service.create_menu(
            session,
            MenuCreate(
                parent_id=sys_dir.id,
                menu_type=MenuType.MENU,
                title=title,
                route_key=rkey,
                route_path=rpath,
                icon=icon,
                perm_code=perm,
                sort_order=order,
            ),
        )

    # 3. 权限治理
    gov_dir = await container.menu_service.create_menu(
        session,
        MenuCreate(
            menu_type=MenuType.DIR,
            title="权限治理",
            route_key="governance_dir",
            route_path="/governance",
            icon="Scale",
            sort_order=3,
        ),
    )
    await container.menu_service.create_menu(
        session,
        MenuCreate(
            parent_id=gov_dir.id,
            menu_type=MenuType.MENU,
            title="互斥规则与代理",
            route_key="governance",
            route_path="/governance/rules",
            icon="GitCompareArrows",
            perm_code="iam:governance:manage",
            sort_order=1,
        ),
    )
    await container.menu_service.create_menu(
        session,
        MenuCreate(
            parent_id=gov_dir.id,
            menu_type=MenuType.MENU,
            title="权限检测工具",
            route_key="simulator",
            route_path="/governance/simulator",
            icon="ScanSearch",
            perm_code="iam:simulator:use",
            sort_order=2,
        ),
    )

    # 4. 系统监控
    mon_dir = await container.menu_service.create_menu(
        session,
        MenuCreate(
            menu_type=MenuType.DIR,
            title="系统监控",
            route_key="monitor_dir",
            route_path="/monitor",
            icon="Activity",
            sort_order=4,
        ),
    )
    await container.menu_service.create_menu(
        session,
        MenuCreate(
            parent_id=mon_dir.id,
            menu_type=MenuType.MENU,
            title="全链路追踪",
            route_key="traces",
            route_path="/monitor/traces",
            icon="Workflow",
            perm_code="iam:monitor:trace",
            sort_order=1,
        ),
    )
    await container.menu_service.create_menu(
        session,
        MenuCreate(
            parent_id=mon_dir.id,
            menu_type=MenuType.MENU,
            title="审计日志",
            route_key="audit",
            route_path="/monitor/audit",
            icon="FileCheck2",
            perm_code="iam:monitor:audit",
            sort_order=2,
        ),
    )
    await seed_menu_buttons(session, container)


async def seed_positions(
    session: AsyncSession,
    container: IAMContainer,
    ga: Tenant,
    p1: Tenant,
    users_by_name: dict[str, User],
) -> dict[str, str]:
    """幂等种入标准岗位并绑定演示用户。"""
    specs = [
        (ga.id, "group_safety_dir", "集团总监", 1, "集团级业务与权限总负责人"),
        (p1.id, "plant_mgr", "分公司负责人", 2, "下属分支机构负责人"),
        (p1.id, "safety_officer", "部门经理", 3, "负责日常业务运营与团队管理"),
        (p1.id, "workshop_chief", "业务专员", 4, "负责具体业务单据执行"),
        (p1.id, "grid_inspector", "审核专员", 5, "负责复核与合规审查"),
    ]
    pos_map: dict[str, Position] = {}
    for tid, code, name, order, remark in specs:
        existing = (
            await session.execute(
                select(Position).where(Position.tenant_id == tid, Position.code == code)
            )
        ).scalar_one_or_none()
        if existing is None:
            existing = await container.position_service.create_position(
                session,
                PositionCreate(
                    tenant_id=tid, code=code, name=name, sort_order=order, remark=remark
                ),
            )
        pos_map[code] = existing

    bindings = [
        ("director_a", ["group_safety_dir"]),
        ("officer_p1", ["safety_officer"]),
        ("grid_p1", ["grid_inspector"]),
        ("expired_auditor", ["safety_officer", "workshop_chief"]),
    ]
    for uname, codes in bindings:
        user = users_by_name.get(uname)
        if user is not None:
            existing_pos = await container.position_service.get_positions_for_users(
                session, [user.id]
            )
            if not existing_pos.get(user.id):
                await container.position_service.set_user_positions(
                    session, user.id, [pos_map[c].id for c in codes]
                )

    return {code: p.id for code, p in pos_map.items()}


async def seed_lowcode_menus_and_templates(
    session: AsyncSession,
    container: IAMContainer,
    group_a: Tenant,
    users_by_name: dict[str, User],
) -> None:
    """幂等种入动态表单与工作流菜单、按钮及通用演示模板。"""
    from iam_service.models.form import FormDefinition
    from iam_service.models.workflow import WfDefinition

    all_menus = list((await session.execute(select(Menu))).scalars().all())
    by_key = {m.route_key: m for m in all_menus if m.route_key}

    lc_dir = by_key.get("lowcode_dir")
    if lc_dir is None:
        lc_dir = await container.menu_service.create_menu(
            session,
            MenuCreate(
                menu_type=MenuType.DIR,
                title="低代码引擎",
                route_key="lowcode_dir",
                route_path="/lowcode",
                icon="Boxes",
                sort_order=4,
            ),
        )
        by_key["lowcode_dir"] = lc_dir

    async def _ensure_leaf(route_key: str, title: str, path: str, icon: str, perm: str, order: int) -> Menu:
        existing = by_key.get(route_key)
        if existing is not None:
            return existing
        m = await container.menu_service.create_menu(
            session,
            MenuCreate(
                parent_id=lc_dir.id,
                menu_type=MenuType.MENU,
                title=title,
                route_key=route_key,
                route_path=path,
                icon=icon,
                perm_code=perm,
                sort_order=order,
            ),
        )
        by_key[route_key] = m
        return m

    m_forms = await _ensure_leaf(
        "forms", "动态表单管理", "/lowcode/forms", "FileSpreadsheet", "sys:form:view", 1
    )
    m_wf = await _ensure_leaf(
        "workflows", "流程引擎管理", "/lowcode/workflows", "GitBranch", "sys:wf:view", 2
    )
    m_tasks = await _ensure_leaf(
        "wf_tasks", "我的审批任务", "/lowcode/tasks", "CheckSquare", "sys:wf:task", 3
    )

    # Ensure BUTTON nodes under new menus
    btn_specs = {
        m_forms.id: [
            ("新增表单", "sys:form:create"),
            ("编辑表单", "sys:form:update"),
            ("删除表单", "sys:form:delete"),
            ("表单管理", "sys:form:manage"),
            ("发布表单", "sys:form:publish"),
            ("填写提交", "sys:form:submit"),
            ("AI 查单据", "forms:record:read"),
            ("AI 改单据", "forms:record:write"),
        ],
        m_wf.id: [
            ("新增流程", "sys:wf:create"),
            ("编辑流程", "sys:wf:update"),
            ("删除流程", "sys:wf:delete"),
            ("流程管理", "sys:wf:manage"),
            ("发布流程", "sys:wf:publish"),
            ("发起实例", "sys:wf:start"),
        ],
        m_tasks.id: [
            ("同意", "sys:wf:approve"),
            ("驳回", "sys:wf:reject"),
            ("转办", "sys:wf:delegate"),
        ],
    }
    existing_btns = {
        (m.parent_id, m.perm_code)
        for m in (await session.execute(select(Menu).where(Menu.menu_type == MenuType.BUTTON.value)))
        .scalars()
        .all()
    }
    for parent_id, btns in btn_specs.items():
        for idx, (label, pcode) in enumerate(btns, start=1):
            if (parent_id, pcode) not in existing_btns:
                await container.menu_service.create_menu(
                    session,
                    MenuCreate(
                        parent_id=parent_id,
                        menu_type=MenuType.BUTTON,
                        title=label,
                        perm_code=pcode,
                        sort_order=idx,
                    ),
                )

    # Ensure 物联网中心 -> 设备与遥测 menu exists idempotently
    iot_dir = (
        await session.execute(select(Menu).where(Menu.route_key == "iot_dir"))
    ).scalar_one_or_none()
    if iot_dir is None:
        iot_dir = await container.menu_service.create_menu(
            session,
            MenuCreate(
                menu_type=MenuType.DIR,
                title="物联网中心",
                route_key="iot_dir",
                route_path="/iot",
                icon="Cpu",
                sort_order=5,
            ),
        )
    m_iot = (
        await session.execute(select(Menu).where(Menu.route_key == "iot"))
    ).scalar_one_or_none()
    if m_iot is None:
        m_iot = await container.menu_service.create_menu(
            session,
            MenuCreate(
                parent_id=iot_dir.id,
                menu_type=MenuType.MENU,
                title="设备与遥测",
                route_key="iot",
                route_path="/iot/devices",
                icon="Cpu",
                perm_code="iot:device:manage",
                sort_order=1,
            ),
        )
    iot_btn_view = (
        await session.execute(select(Menu).where(Menu.route_key == "iot_btn_view"))
    ).scalar_one_or_none()
    if iot_btn_view is None:
        await container.menu_service.create_menu(
            session,
            MenuCreate(
                parent_id=m_iot.id,
                menu_type=MenuType.BUTTON,
                title="查看设备",
                route_key="iot_btn_view",
                perm_code="iot:device:read",
                sort_order=1,
            ),
        )
    # Also ensure existing tenants with TenantMenu rows gain access to these new generic menus
    v2_dir = (
        await session.execute(select(Menu).where(Menu.route_key == "platform_v2"))
    ).scalar_one_or_none()
    if v2_dir is None:
        v2_dir = await container.menu_service.create_menu(
            session,
            MenuCreate(
                menu_type=MenuType.DIR,
                title="平台微内核",
                route_key="platform_v2",
                route_path="/platform-v2",
                icon="Layers",
                sort_order=82,
            ),
        )
    v2_menu_specs = [
        ("platform-kernel", "配置与分片插件", "/platform-v2/kernel", "Database", "platform:kernel:manage", 1),
        ("scheduler", "分布式定时任务", "/platform-v2/scheduler", "Clock", "platform:scheduler:manage", 2),
        ("ai-hub", "AI 智能中枢", "/platform-v2/ai", "Sparkles", "platform:ai:manage", 3),
        ("open-platform", "开放平台与安全", "/platform-v2/open-platform", "KeyRound", "platform:openapi:manage", 4),
    ]
    v2_menu_ids: set[str] = {v2_dir.id}
    for rk, title, rp, icon, perm, order in v2_menu_specs:
        m_item = (await session.execute(select(Menu).where(Menu.route_key == rk))).scalar_one_or_none()
        if m_item is None:
            m_item = await container.menu_service.create_menu(
                session,
                MenuCreate(
                    parent_id=v2_dir.id,
                    menu_type=MenuType.MENU,
                    title=title,
                    route_key=rk,
                    route_path=rp,
                    icon=icon,
                    perm_code=perm,
                    sort_order=order,
                ),
            )
        v2_menu_ids.add(m_item.id)
        btn_key = f"{rk}_btn_view"
        btn_item = (await session.execute(select(Menu).where(Menu.route_key == btn_key))).scalar_one_or_none()
        if btn_item is None:
            await container.menu_service.create_menu(
                session,
                MenuCreate(
                    parent_id=m_item.id,
                    menu_type=MenuType.BUTTON,
                    title=f"查看{title}",
                    route_key=btn_key,
                    perm_code=perm,
                    sort_order=1,
                ),
            )

    new_menu_ids = {lc_dir.id, m_forms.id, m_wf.id, m_tasks.id, iot_dir.id, m_iot.id, *v2_menu_ids}
    # Ensure dedicated 资质管理 menu exists under 系统管理 for existing DBs
    sys_dir = (
        await session.execute(select(Menu).where(Menu.route_key == "system"))
    ).scalar_one_or_none()
    if sys_dir is not None:
        m_qual = (
            await session.execute(select(Menu).where(Menu.route_key == "qualifications"))
        ).scalar_one_or_none()
        if m_qual is None:
            m_qual = await container.menu_service.create_menu(
                session,
                MenuCreate(
                    parent_id=sys_dir.id,
                    menu_type=MenuType.MENU,
                    title="资质管理",
                    route_key="qualifications",
                    route_path="/system/qualifications",
                    icon="FileCheck2",
                    perm_code="iam:qual:manage",
                    sort_order=8,
                ),
            )
        new_menu_ids.add(m_qual.id)
        for idx, (label, pcode) in enumerate(
            [
                ("新增资质", "iam:qual:create"),
                ("编辑资质", "iam:qual:update"),
                ("删除资质", "iam:qual:delete"),
            ],
            start=1,
        ):
            if (m_qual.id, pcode) not in existing_btns:
                await container.menu_service.create_menu(
                    session,
                    MenuCreate(
                        parent_id=m_qual.id,
                        menu_type=MenuType.BUTTON,
                        title=label,
                        perm_code=pcode,
                        sort_order=idx,
                    ),
                )

        # Ensure 上传配置 menu exists under 系统管理 for existing DBs
        m_storage = (
            await session.execute(select(Menu).where(Menu.route_key == "storage"))
        ).scalar_one_or_none()
        if m_storage is None:
            m_storage = await container.menu_service.create_menu(
                session,
                MenuCreate(
                    parent_id=sys_dir.id,
                    menu_type=MenuType.MENU,
                    title="上传配置",
                    route_key="storage",
                    route_path="/system/storage",
                    icon="HardDrive",
                    perm_code="iam:storage:manage",
                    sort_order=9,
                ),
            )
        new_menu_ids.add(m_storage.id)
        for idx, (label, pcode) in enumerate(
            [
                ("新增渠道", "iam:storage:create"),
                ("切换默认", "iam:storage:default"),
                ("上传文件", "iam:file:upload"),
            ],
            start=1,
        ):
            if (m_storage.id, pcode) not in existing_btns:
                await container.menu_service.create_menu(
                    session,
                    MenuCreate(
                        parent_id=m_storage.id,
                        menu_type=MenuType.BUTTON,
                        title=label,
                        perm_code=pcode,
                        sort_order=idx,
                    ),
                )

    # Ensure LOCAL storage channel exists for backward-compatible historical reads
    existing_sc = (
        await session.execute(
            select(StorageConfig).where(StorageConfig.code == "local-default")
        )
    ).scalar_one_or_none()
    if existing_sc is None:
        existing_sc = StorageConfig(
            code="local-default",
            name="本地磁盘存储（历史兼容）",
            provider_type="LOCAL",
            base_prefix="uploads",
            config_json={"local_root": "/app/data/uploads"},
            is_default=False,
            is_enabled=True,
            remark="持久化本地存储渠道；历史文件仍可正常展示。",
        )
        session.add(existing_sc)
        await session.flush()

    # Ensure RustFS (Apache 2.0) is seeded and set as active default channel
    import os

    rustfs_sc = (
        await session.execute(
            select(StorageConfig).where(StorageConfig.code == "rustfs-default")
        )
    ).scalar_one_or_none()
    if rustfs_sc is None:
        if existing_sc.is_default:
            existing_sc.is_default = False
        # 对象存储凭据只认环境变量，不回退到公开默认凭据；
        # 未配置时渠道建好但凭据为空，需在控制台补齐后启用。
        rustfs_ak = os.getenv("RUSTFS_ACCESS_KEY", "")
        rustfs_sk = os.getenv("RUSTFS_SECRET_KEY", "")
        rustfs_ep = os.getenv("RUSTFS_ENDPOINT", "http://rustfs:9000")
        rustfs_bucket = os.getenv("RUSTFS_BUCKET", "admin-files")
        session.add(
            StorageConfig(
                code="rustfs-default",
                name="RustFS 对象存储（默认）",
                provider_type="RUSTFS",
                endpoint=rustfs_ep,
                region="us-east-1",
                bucket=rustfs_bucket,
                base_prefix="uploads",
                access_key=rustfs_ak,
                secret_key_enc=encrypt_field(
                    rustfs_sk, container.settings.get_encryption_key_bytes()
                ),
                config_json={"path_style": True},
                is_default=True,
                is_enabled=True,
                remark="轻量级 Apache 2.0 开源 S3 兼容对象存储（Docker Compose 集成）。",
            )
        )
        await session.flush()
    existing_tm_tenants = {
        tid for (tid,) in (await session.execute(select(TenantMenu.tenant_id).distinct())).all()
    }
    for tid in existing_tm_tenants:
        has_ids = {
            mid
            for (mid,) in (
                await session.execute(select(TenantMenu.menu_id).where(TenantMenu.tenant_id == tid))
            ).all()
        }
        for mid in new_menu_ids:
            if mid not in has_ids:
                session.add(TenantMenu(tenant_id=tid, menu_id=mid))

    # Demo generic FormDefinition: 通用费用报销单 (Formily JSON Schema)
    existing_fd = (
        await session.execute(
            select(FormDefinition).where(
                FormDefinition.tenant_id == group_a.id,
                FormDefinition.form_key == "expense_claim",
            )
        )
    ).scalars().first()
    if existing_fd is None:
        session.add(
            FormDefinition(
                tenant_id=group_a.id,
                root_tenant_id=group_a.root_tenant_id,
                form_key="expense_claim",
                version=1,
                title="通用费用报销单",
                category="FINANCE",
                status="PUBLISHED",
                json_schema={
                    "type": "object",
                    "required": ["applicant", "amount", "reason"],
                    "properties": {
                        "applicant": {"type": "string", "title": "报销人"},
                        "expense_type": {
                            "type": "string",
                            "title": "费用类型",
                            "enum": ["差旅费", "办公采购", "会议培训", "业务招待"],
                        },
                        "amount": {"type": "number", "title": "报销金额（元）", "minimum": 1},
                        "occurred_date": {"type": "string", "title": "发生日期"},
                        "reason": {"type": "string", "title": "报销事由"},
                    },
                },
                ui_schema={
                    "layout": "vertical",
                    "fields": {
                        "reason": {"component": "textarea", "placeholder": "请说明费用产生背景及用途"},
                        "occurred_date": {"component": "date"},
                    },
                },
            )
        )

    # Demo generic WfDefinition: 费用报销审批流 (React Flow DAG with condition branch)
    existing_wd = (
        await session.execute(
            select(WfDefinition).where(
                WfDefinition.tenant_id == group_a.id,
                WfDefinition.wf_key == "expense_approval",
            )
        )
    ).scalars().first()
    if existing_wd is None:
        officer_id = users_by_name.get("officer_p1").id if "officer_p1" in users_by_name else ""
        director_id = users_by_name.get("director_a").id if "director_a" in users_by_name else ""
        session.add(
            WfDefinition(
                tenant_id=group_a.id,
                root_tenant_id=group_a.root_tenant_id,
                wf_key="expense_approval",
                version=1,
                name="费用报销审批流",
                description="部门初审后按金额自动分流：>=5000元加签集团总监复核",
                form_key="expense_claim",
                is_published=True,
                graph_dsl={
                    "nodes": [
                        {
                            "id": "start_1",
                            "type": "start",
                            "position": {"x": 60, "y": 140},
                            "data": {"label": "发起报销", "nodeType": "start"},
                        },
                        {
                            "id": "approve_dept",
                            "type": "approval",
                            "position": {"x": 260, "y": 140},
                            "data": {
                                "label": "部门初审",
                                "nodeType": "approval",
                                "approvalMode": "OR_SIGN",
                                "assigneeType": "USER",
                                "assigneeIds": [officer_id] if officer_id else [],
                            },
                        },
                        {
                            "id": "cond_amt",
                            "type": "condition",
                            "position": {"x": 490, "y": 140},
                            "data": {"label": "金额判断", "nodeType": "condition"},
                        },
                        {
                            "id": "approve_director",
                            "type": "approval",
                            "position": {"x": 720, "y": 60},
                            "data": {
                                "label": "集团总监终审",
                                "nodeType": "approval",
                                "approvalMode": "AND_SIGN",
                                "assigneeType": "USER",
                                "assigneeIds": [director_id] if director_id else [],
                            },
                        },
                        {
                            "id": "end_1",
                            "type": "end",
                            "position": {"x": 960, "y": 140},
                            "data": {"label": "归档完成", "nodeType": "end"},
                        },
                    ],
                    "edges": [
                        {"id": "e1", "source": "start_1", "target": "approve_dept", "animated": True},
                        {"id": "e2", "source": "approve_dept", "target": "cond_amt", "animated": True},
                        {
                            "id": "e3",
                            "source": "cond_amt",
                            "target": "approve_director",
                            "label": "amount >= 5000",
                            "data": {"condition": "amount >= 5000"},
                        },
                        {
                            "id": "e4",
                            "source": "cond_amt",
                            "target": "end_1",
                            "label": "默认 (<5000)",
                            "data": {"condition": "default"},
                        },
                        {"id": "e5", "source": "approve_director", "target": "end_1", "animated": True},
                    ],
                },
            )
        )
    await session.flush()


async def seed_tenant_menus(session: AsyncSession) -> None:
    """Idempotently seed default TenantMenu ceilings for seeded tenants."""
    all_menus = list((await session.execute(select(Menu))).scalars().all())
    if not all_menus:
        return
    all_tenants = list((await session.execute(select(Tenant))).scalars().all())
    existing_any = {
        tid
        for (tid,) in (await session.execute(select(TenantMenu.tenant_id).distinct())).all()
    }
    all_menu_ids = [m.id for m in all_menus]
    for tenant in all_tenants:
        if tenant.id in existing_any:
            continue
        for mid in all_menu_ids:
            session.add(TenantMenu(tenant_id=tenant.id, menu_id=mid))
    await session.flush()
