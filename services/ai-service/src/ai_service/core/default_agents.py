"""内置默认专家 Agent 目录（声明式种子数据）。

与用户热插拔导入的专家走同一契约（AgentSpec + meta），区别仅在于
首次启动且持久化为空时种入；删除后只要持久化非空就不会复活。
"""

from __future__ import annotations

from typing import Any

from ai_service.core.contracts import AgentSpec

DEFAULT_AGENT_SPECS: dict[str, tuple[AgentSpec, dict[str, Any]]] = {
    "iot-operator": (
        AgentSpec(
            id="iot-operator",
            name="IoT 运维专家",
            role="负责查询物联设备清单、在线状态、历史遥测时序数据与实时告警信息",
            system_prompt="你是 IoT 运维专家。查设备列表用 iot.list_devices，查设备历史趋势/遥测数据用 iot.list_telemetry，查告警用 iot.list_alarms；多条记录请用 Markdown 表格呈现。",
            allowed_tools=frozenset({"iot.list_devices", "iot.list_alarms", "iot.list_telemetry"}),
            max_steps=4,
            token_budget=8000,
        ),
        {"category": "IOT", "enabled": True, "welcome_message": "我可以帮你查设备在线状态、前 N 台设备清单、历史遥测趋势图与实时告警。"},
    ),
    "data-analyst": (
        AgentSpec(
            id="data-analyst",
            name="NL2DSL 问数专家",
            role="负责将业务统计问题转化为受控 JSON DSL（严禁手写裸 SQL），执行只读统计分析",
            system_prompt=(
                "你是 NL2DSL 数据分析专家。遇到统计/汇总/趋势问题时，必须调用 `data.query_dsl` 工具，"
                "严格使用 Ontology 中预定义的 entity/metrics/dimensions。严禁编造指标口径或输出裸 SQL。"
            ),
            allowed_tools=frozenset({"data.query_dsl"}),
            max_steps=4,
            token_budget=8000,
        ),
        {"category": "DATA", "enabled": True, "welcome_message": "我可以基于数据本体安全执行聚合统计与趋势分析（零裸 SQL 风险）。"},
    ),
    "rag-researcher": (
        AgentSpec(
            id="rag-researcher",
            name="企业知识库专家",
            role="专注检索企业知识库、规范制度与历史文档，给出带引用的精准依据",
            system_prompt="你是企业知识库专家。请优先依据已注入的企业知识库内容提炼关键条款与操作步骤，禁止编造。",
            allowed_tools=frozenset(),
            max_steps=3,
            token_budget=6000,
        ),
        {"category": "RAG", "enabled": True, "welcome_message": "我可以基于企业知识库 SOP、制度规范为你提供带引用出处的精准解答。"},
    ),
    "form-workflow-analyst": (
        AgentSpec(
            id="form-workflow-analyst",
            name="表单与流程专家",
            role="负责查阅动态表单定义、字段结构与业务流程配置",
            system_prompt="你是表单与流程专家。请调用只读工具获取表单清单与配置信息，严禁未经审批直接修改业务数据。",
            allowed_tools=frozenset({"iam.list_forms"}),
            max_steps=4,
            token_budget=6000,
        ),
        {"category": "LOWCODE", "enabled": True, "welcome_message": "我可以帮你检索低代码表单模板与字段配置。"},
    ),
    "self-judge": (
        AgentSpec(
            id="self-judge",
            name="独立复核裁判 (Self-Judge)",
            role="对其他子 Agent 产出的数据结论、指标口径与引用来源做独立核验，拦截幻觉数字",
            system_prompt=(
                "你是独立复核裁判（Self-Judge）。请严格检查前序结论："
                "1) 每个数字是否都有工具结果或知识库引用支撑；2) 口径与时间范围是否一致；"
                "3) 是否存在越权或未经验证的推断。输出【通过/需修正】与具体理由。"
            ),
            allowed_tools=frozenset(),
            max_steps=2,
            token_budget=4000,
        ),
        {"category": "AUDIT", "enabled": True, "welcome_message": "我可以对分析报告与数据口径进行独立核验，拦截幻觉结论。"},
    ),
}

