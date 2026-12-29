"""P2 拓扑决策守卫：表单/工作流只有 IAM 内嵌版是事实来源。

独立 form-service/workflow-service 与 IAM 内嵌版是双实现：前端只走
/iam-api，独立服务只在 Compose 的 v2-split profile 下启动。本测试锁住
ADR 0001 的决策与现状事实，防止新代码再往独立服务接线、或默认启动
把双库割裂带回来。删除独立服务的分阶段计划见 ADR。
"""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ADR = ROOT / "docs" / "adr" / "0001-form-workflow-topology.md"


def test_adr_records_single_source_of_truth() -> None:
    """ADR 必须存在且写明决策：IAM 内嵌版为唯一事实来源、独立服务冻结。"""
    assert ADR.is_file(), "缺 docs/adr/0001-form-workflow-topology.md"
    text = ADR.read_text(encoding="utf-8")
    for needle in ("唯一事实来源", "冻结", "v2-split", "删除"):
        assert needle in text, f"ADR 未写明「{needle}」"


def test_frontend_only_calls_iam_embedded_form_workflow() -> None:
    """前端表单/工作流调用只走 /iam-api，不直连独立服务的 v2 路由。"""
    offenders: list[str] = []
    for path in (ROOT / "web" / "src").rglob("*"):
        if path.suffix not in {".ts", ".tsx"}:
            continue
        text = path.read_text(encoding="utf-8")
        # formActions 的安全 URL 白名单是校验正则、不是调用，单独豁免该行
        for line in text.splitlines():
            if "isSafeInternalApiUrl" in line or "iam-api|iot-api" in line:
                continue
            if "/form-v2-api" in line or "/workflow-v2-api" in line:
                offenders.append(f"{path.relative_to(ROOT)}: {line.strip()}")
    assert not offenders, "前端出现独立服务直连：\n" + "\n".join(offenders)


def test_standalone_services_stay_behind_v2_split_profile() -> None:
    """独立服务不得进入默认启动：Compose 中必须带 v2-split profile。"""
    compose = (ROOT / "docker-compose.yml").read_text(encoding="utf-8")
    for service in ("form-service", "workflow-service"):
        block = re.search(rf"^  {service}:\n(.*?)(?=^  \S|\Z)", compose, re.M | re.S)
        assert block, f"Compose 缺 {service}（删除时同步改本测试与 ADR）"
        assert 'profiles: ["v2-split"]' in block.group(1), f"{service} 已进入默认启动"
