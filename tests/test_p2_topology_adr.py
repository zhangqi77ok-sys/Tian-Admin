"""P2 拓扑决策守卫：表单/工作流只有 IAM 内嵌版是事实来源。

独立 form-service/workflow-service 已按 ADR 0001 阶段 C 删除，表单/
工作流只有 IAM 内嵌版。本测试锁住单实现现状，防止双实现、v2 路由或
独立库被重新接回来。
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
        for line in text.splitlines():
            if "/form-v2-api" in line or "/workflow-v2-api" in line:
                offenders.append(f"{path.relative_to(ROOT)}: {line.strip()}")
    assert not offenders, "前端出现独立服务直连：\n" + "\n".join(offenders)


def test_standalone_services_are_deleted() -> None:
    """阶段 C：独立服务本体、Compose 服务与 workspace 成员均已删除。"""
    for service in ("form-service", "workflow-service"):
        assert not (ROOT / "services" / service).exists(), f"services/{service} 仍存在"
    compose = (ROOT / "docker-compose.yml").read_text(encoding="utf-8")
    assert "v2-split" not in compose, "Compose 仍有 v2-split profile"
    assert not re.search(r"^  (form|workflow)-service:", compose, re.M), "Compose 仍有独立服务"
    pyproject = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    assert "form-service" not in pyproject, "workspace 仍含 form-service"
    assert "workflow-service" not in pyproject, "workspace 仍含 workflow-service"


def test_gateway_and_dev_server_have_no_v2_routes() -> None:
    """阶段 B：网关、前端白名单与本地启动器不再接独立服务的 v2 路由。"""
    for rel in ("web/nginx.conf", "ops/apisix/apisix.yaml", "web/src/lib/formActions.ts"):
        text = (ROOT / rel).read_text(encoding="utf-8")
        assert "form-v2-api" not in text, f"{rel} 仍有 form-v2-api 路由"
        assert "workflow-v2-api" not in text, f"{rel} 仍有 workflow-v2-api 路由"
    dev_server = (ROOT / "scripts" / "dev_server.py").read_text(encoding="utf-8")
    assert "form_service" not in dev_server, "dev_server 仍拉起独立 form-service"
    assert "workflow_service" not in dev_server, "dev_server 仍拉起独立 workflow-service"
