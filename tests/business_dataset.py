"""可复现的业务测试数据集（仅测试环境，绝不进生产默认种子）。

在演示种子（双集团）之上批量造数：部门树、用户、角色与分配、表单
定义与单据（带金额）、工作流实例与待办/已办、字典项，以及 IoT
设备与遥测。生成过程用固定随机种子，同一参数每次得到同一分布；
返回的真值字典（计数、金额合计、状态分布、指定处理人待办数等）
供测试与 AI 问答逐项核对，避免「查到了几条」式的空谈。

用法（测试内）::

    meta = await seed_demo_data(app)
    truth = await build_iam_dataset(app, meta)
    iot_truth = await build_iot_dataset(session_factory, meta)
"""

from __future__ import annotations

import random
from collections import Counter
from datetime import UTC, datetime, timedelta
from typing import Any

from iam_service.models.form import FormDefinition, FormRecord
from iam_service.models.org import Department
from iam_service.models.rbac import Role, UserRole
from iam_service.models.system import DictItem, DictType
from iam_service.models.user import User
from iam_service.models.workflow import WfDefinition, WfInstance, WfTask
from sqlalchemy import select
from tian_auth_sdk.rls import system_bypass_scope

# 数据集规模默认值：足够暴露分页/聚合/权限问题，又不拖慢全量套件
DEFAULTS = {
    "users_per_group": 160,
    "records_per_group": 450,
    "instances_per_group": 320,
    "depts_per_group": 24,
    "roles_per_group": 8,
    "dict_items": 60,
    "devices_per_group": 220,
    "telemetry_per_device": 10,
}

_RECORD_STATUSES = ("DRAFT", "SUBMITTED", "APPROVED", "REJECTED")
_TASK_STATUSES = ("PENDING", "PENDING", "APPROVED", "REJECTED")  # 待办占一半


async def build_iam_dataset(app: Any, meta: dict[str, Any], **overrides: int) -> dict[str, Any]:
    """往 IAM 库批量造双集团业务数据，返回可核对真值。"""
    cfg = {**DEFAULTS, **overrides}
    rng = random.Random(20261230)  # 固定种子，保证可复现
    base = datetime(2026, 11, 1, tzinfo=UTC)
    groups = {
        "a": {
            "root": meta["tenants"]["group_a"]["id"],
            "path": meta["tenants"]["group_a"]["path"],
            "anchor_user": meta["users"]["officer_p1"]["id"],
            "anchor_name": "officer_p1",
        },
        "b": {
            "root": meta["tenants"]["group_b"]["id"],
            "path": meta["tenants"]["group_b"]["path"],
            "anchor_user": meta["users"]["admin_b"]["id"],
            "anchor_name": "admin_b",
        },
    }
    truth: dict[str, Any] = {"groups": {}}

    with system_bypass_scope():
        async with app.state.db.session_factory() as session:
            # 字典：全局数据，造一类 60 项供字典映射/分页核对
            if not await session.get(DictType, "biz_category"):
                session.add(
                    DictType(code="biz_category", name="业务类别", remark="业务数据集专用")
                )
                await session.flush()
            existing_items = (
                await session.execute(
                    select(DictItem).where(DictItem.dict_type_code == "biz_category")
                )
            ).scalars().all()
            if not existing_items:
                for i in range(cfg["dict_items"]):
                    session.add(
                        DictItem(
                            dict_type_code="biz_category",
                            path=f"/cat-{i:03d}",
                            label=f"业务类别{i}",
                            value=f"cat-{i:03d}",
                            sort_order=i,
                        )
                    )
            truth["dict_items"] = cfg["dict_items"]

            for tag, g in groups.items():
                root = g["root"]
                # 部门树：4 个一级部门下挂子部门，路径物化
                dept_ids: list[str] = []
                parents: list[Department] = []
                for i in range(cfg["depts_per_group"]):
                    if i < 4:
                        code, parent, depth = f"biz-{tag}-d{i}", None, 0
                        path = f"/{code}"
                    else:
                        parent = parents[i % 4]
                        code, depth = f"biz-{tag}-d{i}", 1
                        path = f"{parent.dept_path}/{code}"
                    dept = Department(
                        tenant_id=root,
                        root_tenant_id=root,
                        code=code,
                        name=f"业务部门{tag.upper()}-{i}",
                        parent_id=parent.id if parent else None,
                        dept_path=path,
                        depth=depth,
                    )
                    session.add(dept)
                    await session.flush()
                    dept_ids.append(dept.id)
                    if depth == 0:
                        parents.append(dept)

                # 角色与用户：用户均匀落部门，轮转分配角色
                role_ids: list[str] = []
                for i in range(cfg["roles_per_group"]):
                    role = Role(
                        tenant_id=root,
                        root_tenant_id=root,
                        code=f"biz_role_{tag}_{i}",
                        name=f"业务角色{tag.upper()}-{i}",
                        description="业务数据集专用角色",
                    )
                    session.add(role)
                    await session.flush()
                    role_ids.append(role.id)

                user_ids: list[str] = []
                for i in range(cfg["users_per_group"]):
                    user = User(
                        tenant_id=root,
                        root_tenant_id=root,
                        dept_id=dept_ids[i % len(dept_ids)],
                        username=f"biz_{tag}_{i:04d}",
                        display_name=f"业务用户{tag.upper()}{i}",
                        status="ACTIVE" if i % 17 else "DISABLED",
                    )
                    session.add(user)
                    await session.flush()
                    user_ids.append(user.id)
                    session.add(
                        UserRole(
                            user_id=user.id,
                            role_id=role_ids[i % len(role_ids)],
                            tenant_id=root,
                            granted_scope_path=g["path"],
                            granted_by=g["anchor_user"],
                        )
                    )

                # 表单/流程定义（每集团一套，key 带集团标识便于跨集团核对）
                form_def = FormDefinition(
                    tenant_id=root,
                    root_tenant_id=root,
                    form_key=f"biz_expense_{tag}",
                    title=f"业务报销单{tag.upper()}",
                    category="FINANCE",
                    status="PUBLISHED",
                    created_by=g["anchor_user"],
                )
                wf_def = WfDefinition(
                    tenant_id=root,
                    root_tenant_id=root,
                    wf_key=f"biz_approval_{tag}",
                    name=f"业务审批流{tag.upper()}",
                    form_key=form_def.form_key,
                    is_published=True,
                    created_by=g["anchor_user"],
                )
                session.add_all([form_def, wf_def])
                await session.flush()

                # 单据：金额与状态分布记真值；填报人轮转含锚点用户
                amount_total = 0
                status_counter: Counter[str] = Counter()
                reporters = [g["anchor_user"], *user_ids]
                for i in range(cfg["records_per_group"]):
                    amount = (i * 37) % 9000 + 100  # 确定性金额，便于手算核对
                    status = _RECORD_STATUSES[i % len(_RECORD_STATUSES)]
                    amount_total += amount
                    status_counter[status] += 1
                    ts = base + timedelta(minutes=i)
                    session.add(
                        FormRecord(
                            tenant_id=root,
                            root_tenant_id=root,
                            form_def_id=form_def.id,
                            form_key=form_def.form_key,
                            record_no=f"BIZ-{tag.upper()}-{i:05d}",
                            title=f"业务单据{tag.upper()}-{i}",
                            biz_status=status,
                            reporter_id=reporters[i % len(reporters)],
                            form_data={"amount": amount, "category": f"cat-{i % 60:03d}"},
                            created_at=ts,
                            updated_at=ts,
                        )
                    )

                # 流程实例与任务：每 5 个待办派给锚点用户，保证其待办量可核对
                task_counter: Counter[str] = Counter()
                anchor_todo = anchor_done = 0
                pending_seen = 0
                for i in range(cfg["instances_per_group"]):
                    ts = base + timedelta(minutes=i * 2)
                    inst = WfInstance(
                        tenant_id=root,
                        root_tenant_id=root,
                        wf_def_id=wf_def.id,
                        wf_key=wf_def.wf_key,
                        biz_id=f"biz-{tag}-{i}",
                        title=f"业务流程{tag.upper()}-{i}",
                        initiator_id=reporters[i % len(reporters)],
                        status="RUNNING" if i % 2 else "COMPLETED",
                        started_at=ts,
                    )
                    session.add(inst)
                    await session.flush()
                    status = _TASK_STATUSES[i % len(_TASK_STATUSES)]
                    task_counter[status] += 1
                    if status == "PENDING":
                        pending_seen += 1
                        assignee = (
                            g["anchor_user"]
                            if pending_seen % 5 == 0
                            else user_ids[rng.randrange(len(user_ids))]
                        )
                        if assignee == g["anchor_user"]:
                            anchor_todo += 1
                    else:
                        assignee = (
                            g["anchor_user"]
                            if i % 7 == 0
                            else user_ids[rng.randrange(len(user_ids))]
                        )
                        if assignee == g["anchor_user"]:
                            anchor_done += 1
                    session.add(
                        WfTask(
                            tenant_id=root,
                            root_tenant_id=root,
                            instance_id=inst.id,
                            node_id="approve",
                            node_name="审批",
                            execution_token_id=f"tok-{tag}-{i}",
                            assignee_id=assignee,
                            status=status,
                            created_at=ts,
                            completed_at=ts if status != "PENDING" else None,
                        )
                    )

                truth["groups"][tag] = {
                    "root_tenant_id": root,
                    "anchor_user_id": g["anchor_user"],
                    "anchor_name": g["anchor_name"],
                    "depts": cfg["depts_per_group"],
                    "roles": cfg["roles_per_group"],
                    "users": cfg["users_per_group"],
                    "records": cfg["records_per_group"],
                    "record_amount_total": amount_total,
                    "record_status": dict(status_counter),
                    "form_key": form_def.form_key,
                    "instances": cfg["instances_per_group"],
                    "task_status": dict(task_counter),
                    "anchor_todo": anchor_todo,
                    "anchor_done": anchor_done,
                }
            await session.commit()
    return truth


async def build_iot_dataset(
    session_factory: Any, meta: dict[str, Any], **overrides: int
) -> dict[str, Any]:
    """往 IoT 库批量造双集团设备与遥测，返回可核对真值。"""
    from iot_service.models import IoTDevice, IoTPlugin, IoTProduct, IoTTelemetry

    cfg = {**DEFAULTS, **overrides}
    base = datetime(2026, 12, 1, tzinfo=UTC)
    # IoT 按 effective 租户隔离（不认集团 root）：A 组设备落 officer
    # 所在的厂级租户 plant_1，B 组落 group_b 本身，与真实部署归属一致
    roots = {
        "a": meta["tenants"]["plant_1"]["id"],
        "b": meta["tenants"]["group_b"]["id"],
    }
    truth: dict[str, Any] = {"groups": {}}
    async with session_factory() as session:
        plugin = IoTPlugin(
            plugin_code="biz-mqtt",
            name="业务数据集驱动",
            protocol="MQTT",
            entry_point="driver:Driver",
            status="ENABLED",
        )
        session.add(plugin)
        await session.flush()
        product = IoTProduct(
            product_code="biz-sensor",
            name="业务传感器",
            plugin_id=plugin.id,
            tsl_schema={"properties": [{"code": "temperature", "name": "温度", "unit": "°C"}]},
        )
        session.add(product)
        await session.flush()
        for tag, root in roots.items():
            online = alarm_devices = alarms = 0
            for i in range(cfg["devices_per_group"]):
                status = "ONLINE" if i % 3 else "OFFLINE"
                is_alarm = i % 11 == 0
                online += status == "ONLINE"
                alarm_devices += is_alarm
                device = IoTDevice(
                    tenant_id=root,
                    product_id=product.id,
                    device_code=f"BIZ-{tag.upper()}-DEV-{i:04d}",
                    name=f"业务设备{tag.upper()}-{i}",
                    protocol="MQTT",
                    location=f"车间{i % 12}",
                    status=status,
                    online_status=status,
                    alarm_active=is_alarm,
                    # 在线设备 last_seen 必须新鲜，否则 IoT presence 巡检
                    # 会按超时把它们全扫成离线，真值与接口对不上
                    last_seen_at=(
                        datetime.now(UTC) if status == "ONLINE" else base + timedelta(minutes=i)
                    ),
                )
                session.add(device)
                await session.flush()
                for j in range(cfg["telemetry_per_device"]):
                    temp = 20 + ((i + j) % 25)
                    tel_alarm = temp >= 42
                    alarms += tel_alarm
                    session.add(
                        IoTTelemetry(
                            device_id=device.id,
                            metric_key="temperature",
                            metric_value=str(temp),
                            unit="°C",
                            is_alarm=tel_alarm,
                            recorded_at=base + timedelta(hours=j, minutes=i),
                        )
                    )
            truth["groups"][tag] = {
                "tenant_id": root,
                "devices": cfg["devices_per_group"],
                "online": online,
                "offline": cfg["devices_per_group"] - online,
                "alarm_devices": alarm_devices,
                "telemetry": cfg["devices_per_group"] * cfg["telemetry_per_device"],
                "alarm_telemetry": alarms,
            }
        await session.commit()
    return truth
