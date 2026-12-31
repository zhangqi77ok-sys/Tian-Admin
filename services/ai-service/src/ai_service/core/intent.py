"""L0 纯内核语义纠偏与意图识别器（零外部依赖，微秒级确定性执行）。

设计原则：
- 严格遵循微内核分层（无 fastapi / sqlalchemy / httpx / sqlite3 依赖）；
- 在不增加额外 LLM 调用延迟的前提下，将用户的口语/模糊提问（如「看前十的设备数据」）
  纠偏为清晰的结构化意图、Top-N 参数与推荐工具组合；
- 由 L2 `SemanticIntentProvider` 作为可插拔 ContextProvider 注入执行管道。
"""

from __future__ import annotations

import re
from dataclasses import dataclass

_CN_NUM_MAP = {
    "一": 1,
    "二": 2,
    "两": 2,
    "三": 3,
    "四": 4,
    "五": 5,
    "六": 6,
    "七": 7,
    "八": 8,
    "九": 9,
    "十": 10,
}

_TOP_N_ARABIC_RE = re.compile(r"(?:前|top|最新|最近|最多)\s*(\d{1,3})\s*(?:个|台|条|名|家)?", re.IGNORECASE)
_TOP_N_CN_RE = re.compile(r"(?:前|最新|最近)\s*(十[一二三四五六七八九]?|[一二两三四五六七八九])\s*(?:个|台|条|名|家)?")
_DEVICE_CODE_RE = re.compile(r"(?<![A-Z0-9])[A-Z]{2,6}-[A-Z0-9]{2,8}-[A-Z0-9]{2,8}(?![A-Z0-9])")

_TREND_WORDS = ("趋势", "曲线", "折线", "变化", "走势", "历史", "遥测", "波形", "图表", "数据图")
_DEVICE_WORDS = ("设备", "终端", "传感器", "网关", "在线", "离线", "台")
_ALARM_WORDS = ("告警", "报警", "异常", "超限", "故障", "预警")
_STATS_WORDS = ("统计", "汇总", "总数", "数量", "多少", "占比", "排名", "排行", "分布", "分组", "平均")
_FORM_WORDS = ("表单", "流程", "工单", "模板", "审批", "单据", "报销")
_TODO_WORDS = ("待办", "待审批", "待我", "待处理")
_USER_WORDS = ("用户", "账号", "人员", "成员")
_RAG_WORDS = ("标准", "规范", "制度", "sop", "手册", "怎么处理", "要求", "规程", "规定")


def _parse_top_n(text: str) -> int | None:
    m = _TOP_N_ARABIC_RE.search(text)
    if m:
        val = int(m.group(1))
        if 1 <= val <= 100:
            return val
    m_cn = _TOP_N_CN_RE.search(text)
    if m_cn:
        raw = m_cn.group(1)
        if raw == "十":
            return 10
        if raw.startswith("十"):
            return 10 + _CN_NUM_MAP.get(raw[1], 0)
        return _CN_NUM_MAP.get(raw)
    return None


@dataclass(frozen=True)
class SemanticIntent:
    """结构化语义纠偏结果。"""

    original_query: str
    normalized_query: str
    intents: tuple[str, ...]
    recommended_tools: tuple[str, ...]
    top_n: int | None = None
    device_code: str | None = None
    wants_chart: bool = False
    hints: tuple[str, ...] = ()

    def to_prompt_hint(self) -> str:
        """渲染为精简中文上下文提示，帮助中小参数模型零歧义命中工具与参数。"""
        if not self.intents:
            return ""
        lines = [f"[语义纠偏] 识别意图：{', '.join(self.intents)}；规范化需求：{self.normalized_query}"]
        if self.top_n is not None:
            lines.append(f"- 数量约束：Top {self.top_n}（请将列表工具 page_size 设为 {min(self.top_n, 50)}）")
        if self.device_code:
            lines.append(f"- 目标设备编码：{self.device_code}（keyword 请传入该编码）")
        if self.recommended_tools:
            lines.append(f"- 推荐调用工具：{'、'.join(self.recommended_tools)}")
        for h in self.hints:
            lines.append(f"- {h}")
        return "\n".join(lines)


def analyze_semantic_intent(user_input: str) -> SemanticIntent:
    """纯函数：毫秒级将口语提问纠偏为标准业务意图与工具建议。"""
    text = (user_input or "").strip()
    low = text.lower()
    if not text:
        return SemanticIntent(original_query="", normalized_query="", intents=(), recommended_tools=())

    top_n = _parse_top_n(text)
    code_match = _DEVICE_CODE_RE.search(text.upper())
    device_code = code_match.group(0) if code_match else None

    has_trend = any(w in low for w in _TREND_WORDS)
    has_device = any(w in low for w in _DEVICE_WORDS) or bool(device_code)
    has_alarm = any(w in low for w in _ALARM_WORDS)
    has_stats = any(w in low for w in _STATS_WORDS)
    has_form = any(w in low for w in _FORM_WORDS)
    has_todo = any(w in low for w in _TODO_WORDS)
    has_user = any(w in low for w in _USER_WORDS)
    has_rag = any(w in low for w in _RAG_WORDS)
    # 「设备数据」这类口语既暗示设备清单，也暗示需要遥测时序趋势
    has_broad_device_data = has_device and ("数据" in text) and not has_alarm

    intents: list[str] = []
    tools: list[str] = []
    hints: list[str] = []
    wants_chart = has_trend or has_broad_device_data

    if has_device and (top_n is not None or not has_trend or has_broad_device_data):
        intents.append("设备列表")
        tools.append("iot.list_devices")
        ps = min(top_n, 50) if top_n is not None else 10
        kw_note = f'keyword="{device_code}"' if device_code else "省略 keyword"
        hints.append(f"调用 `iot.list_devices(page_size={ps}, {kw_note})` 并**必须用 Markdown 表格**输出设备清单（含设备编码/名称/状态/协议/位置）。")

    if has_trend or has_broad_device_data:
        intents.append("遥测趋势分析")
        tools.append("iot.list_telemetry")
        kw_note = f'keyword="{device_code}"' if device_code else "省略 keyword 查询整体设备趋势"
        hints.append(f"调用 `iot.list_telemetry(page_size=60, {kw_note})`，系统将自动渲染真实趋势图。")

    if has_alarm:
        intents.append("告警查询")
        tools.append("iot.list_alarms")
        ps = min(top_n, 50) if top_n is not None else 20
        hints.append(f"调用 `iot.list_alarms(page_size={ps})` 并**必须用 Markdown 表格**输出最近告警流水。")

    if has_user:
        intents.append("用户统计与清单")
        tools.append("iam.list_users")
        hints.append("查询用户数量或账号清单请优先调用 `iam.list_users`，并用 Markdown 表格展示结果。")

    if has_stats and not has_user and not has_broad_device_data and not (has_device and top_n is not None):
        intents.append("指标统计(NL2DSL)")
        tools.append("data.query_dsl")
        hints.append("统计汇总类问题请优先使用 `data.query_dsl`。")

    if has_todo:
        intents.append("我的待办")
        tools.append("workflows.list_todo")
        hints.append("查询本人待办请调用 `workflows.list_todo`，不要编造待办数量。")

    if has_form and not has_todo:
        intents.append("表单与流程")
        # 工具注册名是 forms.list_records / forms.list_definitions，
        # 此前误写 iam.list_forms，模型按提示调用必然落空
        tools.append("forms.list_records")
        hints.append("查单据明细请调用 `forms.list_records`，查表单模板用 `forms.list_definitions`。")

    if has_rag:
        intents.append("知识库问答")

    # 生成规范化意图描述
    norm_parts: list[str] = []
    if top_n is not None:
        norm_parts.append(f"查询前 {top_n} 条")
    if device_code:
        norm_parts.append(f"设备 {device_code}")
    elif has_device:
        norm_parts.append("整体设备")
    if "设备列表" in intents:
        norm_parts.append("清单表")
    if "遥测趋势分析" in intents:
        norm_parts.append("历史遥测趋势图")
    if "告警查询" in intents:
        norm_parts.append("告警记录")
    if "指标统计(NL2DSL)" in intents:
        norm_parts.append("汇总统计")
    normalized = " + ".join(norm_parts) if norm_parts else text

    # 去重保持顺序
    dedup_tools = tuple(dict.fromkeys(tools))
    return SemanticIntent(
        original_query=text,
        normalized_query=normalized,
        intents=tuple(intents),
        recommended_tools=dedup_tools,
        top_n=top_n,
        device_code=device_code,
        wants_chart=wants_chart,
        hints=tuple(hints),
    )
