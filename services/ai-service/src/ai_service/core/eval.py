"""L0 纯内核 AI 智能评测器（Eval Runner，零外部依赖）。

设计原则：
- 严格遵循微内核分层（无 fastapi / sqlalchemy / httpx / sqlite3 依赖）；
- 提供确定性毫秒级评分原语（零 LLM 成本）+ 可选 LLM-as-a-Judge 扩展点；
- 核心指标：工具命中率（Tool Match）、关键词召回（Keyword Recall）、图表输出合规率、
  延迟达标率、综合得分（0~100）。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class EvalCase:
    """单条黄金评测用例（数据集条目）。"""

    id: str
    name: str
    category: str  # "TOOL" | "DATA_TREND" | "RAG" | "NL2DSL" | "SAFETY"
    prompt: str
    expected_tools: tuple[str, ...] = ()
    expected_keywords: tuple[str, ...] = ()
    expect_chart: bool = False
    max_latency_ms: float = 15_000.0
    reference_answer: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "category": self.category,
            "prompt": self.prompt,
            "expected_tools": list(self.expected_tools),
            "expected_keywords": list(self.expected_keywords),
            "expect_chart": self.expect_chart,
            "max_latency_ms": self.max_latency_ms,
            "reference_answer": self.reference_answer,
        }


@dataclass(frozen=True)
class EvalCaseResult:
    """单条用例执行后的确定性评分结果。"""

    case_id: str
    case_name: str
    category: str
    passed: bool
    score: float  # 0.0 ~ 100.0
    tool_match: float  # 0.0 ~ 1.0
    keyword_recall: float  # 0.0 ~ 1.0
    chart_ok: bool
    latency_ms: float
    total_tokens: int
    actual_tools: tuple[str, ...] = ()
    answer_preview: str = ""
    error: str = ""
    notes: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "case_id": self.case_id,
            "case_name": self.case_name,
            "category": self.category,
            "passed": self.passed,
            "score": round(self.score, 2),
            "tool_match": round(self.tool_match, 3),
            "keyword_recall": round(self.keyword_recall, 3),
            "chart_ok": self.chart_ok,
            "latency_ms": round(self.latency_ms, 1),
            "total_tokens": self.total_tokens,
            "actual_tools": list(self.actual_tools),
            "answer_preview": self.answer_preview,
            "error": self.error,
            "notes": list(self.notes),
        }


@dataclass(frozen=True)
class EvalRunSummary:
    """单次评测回归汇总报告。"""

    run_id: str
    provider_id: str
    provider_name: str
    model_name: str
    total_cases: int
    passed_cases: int
    pass_rate: float  # 0.0 ~ 100.0
    avg_score: float  # 0.0 ~ 100.0
    avg_latency_ms: float
    total_tokens: int
    created_at: float
    results: tuple[EvalCaseResult, ...] = field(default_factory=tuple)

    def to_dict(self) -> dict[str, Any]:
        return {
            "run_id": self.run_id,
            "provider_id": self.provider_id,
            "provider_name": self.provider_name,
            "model_name": self.model_name,
            "total_cases": self.total_cases,
            "passed_cases": self.passed_cases,
            "pass_rate": round(self.pass_rate, 1),
            "avg_score": round(self.avg_score, 1),
            "avg_latency_ms": round(self.avg_latency_ms, 1),
            "total_tokens": self.total_tokens,
            "created_at": self.created_at,
            "results": [r.to_dict() for r in self.results],
        }


def score_eval_case(
    case: EvalCase,
    *,
    answer: str,
    actual_tools: list[str],
    has_chart: bool,
    latency_ms: float,
    total_tokens: int,
    error: str = "",
) -> EvalCaseResult:
    """纯函数确定性评分（毫秒级、可复现、零外部依赖）。"""
    notes: list[str] = []
    if error:
        return EvalCaseResult(
            case_id=case.id,
            case_name=case.name,
            category=case.category,
            passed=False,
            score=0.0,
            tool_match=0.0,
            keyword_recall=0.0,
            chart_ok=False,
            latency_ms=latency_ms,
            total_tokens=total_tokens,
            actual_tools=tuple(actual_tools),
            answer_preview=answer[:260],
            error=error,
            notes=("执行异常",),
        )

    actual_set = set(actual_tools)
    if case.expected_tools:
        hits = sum(1 for t in case.expected_tools if t in actual_set)
        tool_match = hits / len(case.expected_tools)
        if tool_match < 1.0:
            missing = [t for t in case.expected_tools if t not in actual_set]
            notes.append(f"未调用期望工具: {', '.join(missing)}")
    else:
        tool_match = 1.0

    ans_low = (answer or "").lower()
    if case.expected_keywords:
        kw_hits = sum(1 for kw in case.expected_keywords if kw.lower() in ans_low)
        kw_recall = kw_hits / len(case.expected_keywords)
        if kw_recall < 1.0:
            missing_kw = [kw for kw in case.expected_keywords if kw.lower() not in ans_low]
            notes.append(f"缺失关键词: {', '.join(missing_kw)}")
    else:
        kw_recall = 1.0 if answer.strip() else 0.0

    chart_ok = (not case.expect_chart) or has_chart or ("```chart" in answer)
    if case.expect_chart and not chart_ok:
        notes.append("未生成趋势图")

    latency_ok = latency_ms <= case.max_latency_ms
    if not latency_ok:
        notes.append(f"耗时超阈值 ({latency_ms:.0f}ms > {case.max_latency_ms:.0f}ms)")

    # 加权综合得分：工具 40% + 关键词 35% + 图表 15% + 延迟 10%
    score = (
        tool_match * 40.0
        + kw_recall * 35.0
        + (15.0 if chart_ok else 0.0)
        + (10.0 if latency_ok else 0.0)
    )
    passed = score >= 70.0 and tool_match >= 0.5 and (not case.expect_chart or chart_ok)

    return EvalCaseResult(
        case_id=case.id,
        case_name=case.name,
        category=case.category,
        passed=passed,
        score=score,
        tool_match=tool_match,
        keyword_recall=kw_recall,
        chart_ok=chart_ok,
        latency_ms=latency_ms,
        total_tokens=total_tokens,
        actual_tools=tuple(actual_tools),
        answer_preview=answer[:260],
        error="",
        notes=tuple(notes) if notes else ("全部断言通过",),
    )


def summarize_eval_run(
    *,
    run_id: str,
    provider_id: str,
    provider_name: str,
    model_name: str,
    results: list[EvalCaseResult],
    created_at: float,
) -> EvalRunSummary:
    total = len(results)
    if total == 0:
        return EvalRunSummary(
            run_id=run_id,
            provider_id=provider_id,
            provider_name=provider_name,
            model_name=model_name,
            total_cases=0,
            passed_cases=0,
            pass_rate=0.0,
            avg_score=0.0,
            avg_latency_ms=0.0,
            total_tokens=0,
            created_at=created_at,
            results=(),
        )
    passed = sum(1 for r in results if r.passed)
    avg_score = sum(r.score for r in results) / total
    avg_lat = sum(r.latency_ms for r in results) / total
    total_tok = sum(r.total_tokens for r in results)
    return EvalRunSummary(
        run_id=run_id,
        provider_id=provider_id,
        provider_name=provider_name,
        model_name=model_name,
        total_cases=total,
        passed_cases=passed,
        pass_rate=(passed / total) * 100.0,
        avg_score=avg_score,
        avg_latency_ms=avg_lat,
        total_tokens=total_tok,
        created_at=created_at,
        results=tuple(results),
    )
