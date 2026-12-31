"""L0 纯内核声明式专家 Agent 包（.zip）解析、安全校验与打包器（零外部依赖）。

设计原则（严格微内核解耦）：
- 零第三方依赖（仅使用 Python 标准库 zipfile / json / re / io / dataclasses）；
- 声明式安全规范：严禁包内携带可执行脚本（.py / .sh / .js / .exe 等），彻底杜绝 RCE；
- 强制安全门禁：防 Zip Slip 路径穿越、单包大小上限（5MB）、文件数上限（50）、解压总大小上限（10MB）；
- 支持双向闭环：`parse_agent_zip`（导入热插拔）↔ `export_agent_zip`（打包分发）。
"""

from __future__ import annotations

import io
import json
import re
import zipfile
from dataclasses import dataclass, field
from typing import Any

MAX_ZIP_BYTES = 5 * 1024 * 1024
MAX_UNCOMPRESSED_BYTES = 10 * 1024 * 1024
MAX_ZIP_FILES = 50

_FORBIDDEN_EXTENSIONS = frozenset(
    {
        ".py",
        ".pyc",
        ".pyo",
        ".sh",
        ".bash",
        ".zsh",
        ".bat",
        ".cmd",
        ".ps1",
        ".js",
        ".mjs",
        ".cjs",
        ".ts",
        ".exe",
        ".dll",
        ".so",
        ".dylib",
        ".bin",
    }
)
_ID_RE = re.compile(r"^[a-zA-Z0-9._-]{2,64}$")
_VERSION_RE = re.compile(r"^(\d+)\.(\d+)\.(\d+)$")

# Agent 插件契约枚举：清单里写错直接拒绝导入，不静默降级成默认值。
AGENT_CATEGORIES = frozenset({"IOT", "DATA", "RAG", "LOWCODE", "AUDIT", "GENERAL"})
AGENT_SCOPES = frozenset({"TENANT_ALL", "OPS_ROLE", "ADMIN_ONLY"})


def parse_agent_version(version: str) -> tuple[int, int, int]:
    """解析语义化版本 X.Y.Z，格式不对抛 AgentPackageError。"""
    match = _VERSION_RE.match(str(version or "").strip())
    if match is None:
        raise AgentPackageError(f"Agent 版本必须是语义化版本 X.Y.Z，收到: {version!r}")
    return (int(match.group(1)), int(match.group(2)), int(match.group(3)))


class AgentPackageError(ValueError):
    """专家包格式或安全校验失败。"""


class AgentDowngradeError(AgentPackageError):
    """同 id 降级覆盖被拒绝（路由层映射为 409）。"""


@dataclass(frozen=True)
class AgentPackageManifest:
    """专家 Agent 声明式清单（完整能力包：人设 + 模型 + 知识库 + 工具 + 数据本体 + 评测集）。"""

    id: str
    name: str
    role: str
    system_prompt: str
    version: str = "1.0.0"
    avatar: str = "AI"
    category: str = "GENERAL"  # IOT | DATA | RAG | LOWCODE | AUDIT | GENERAL
    status: str = "DRAFT"  # DRAFT | PUBLISHED
    scope: str = "TENANT_ALL"  # TENANT_ALL | OPS_ROLE | ADMIN_ONLY
    model_provider_id: str = ""  # 空字符串表示跟随租户默认模型渠道
    fallback_provider_ids: tuple[str, ...] = ()  # 主模型 5xx/超时时的自动降级备用渠道链
    temperature: float = 0.2
    memory_turns: int = 10
    max_steps: int = 4
    token_budget: int = 8000
    allowed_tools: tuple[str, ...] = ()
    capabilities: tuple[str, ...] = ()  # 能力声明（如 iot.read），供目录检索与权限二次过滤
    knowledge_categories: tuple[str, ...] = ()
    ontology_entities: tuple[str, ...] = ()
    opener: str = ""
    starters: tuple[str, ...] = ()
    skills: tuple[dict[str, str], ...] = field(default_factory=tuple)  # [{"name": "...", "content": "..."}]
    declarative_tools: tuple[dict[str, Any], ...] = field(default_factory=tuple)
    eval_cases: tuple[dict[str, Any], ...] = field(default_factory=tuple)
    output_schema: dict[str, Any] = field(default_factory=dict)  # 无头 API 结构化输出契约
    triggers: tuple[dict[str, Any], ...] = field(default_factory=tuple)  # 预留：NATS/定时无人值守触发器

    @property
    def enabled(self) -> bool:
        return self.status == "PUBLISHED"

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "version": self.version,
            "name": self.name,
            "avatar": self.avatar,
            "category": self.category,
            "status": self.status,
            "enabled": self.enabled,
            "scope": self.scope,
            "role": self.role,
            "system_prompt": self.system_prompt,
            "model_provider_id": self.model_provider_id,
            "fallback_provider_ids": list(self.fallback_provider_ids),
            "temperature": self.temperature,
            "memory_turns": self.memory_turns,
            "max_steps": self.max_steps,
            "token_budget": self.token_budget,
            "allowed_tools": list(self.allowed_tools),
            "capabilities": list(self.capabilities),
            "knowledge_categories": list(self.knowledge_categories),
            "ontology_entities": list(self.ontology_entities),
            "opener": self.opener,
            "welcome_message": self.opener,
            "starters": list(self.starters),
            "skills": list(self.skills),
            "declarative_tools": list(self.declarative_tools),
            "eval_cases": list(self.eval_cases),
            "output_schema": dict(self.output_schema),
            "triggers": list(self.triggers),
        }


_VAR_PLACEHOLDER_RE = re.compile(r"\{\{\s*([a-zA-Z_][a-zA-Z0-9_]*)\s*\}\}")


def render_prompt_variables(template: str, variables: dict[str, Any]) -> str:
    """安全渲染 prompt.md 中的 {{variable}} 占位符（未知变量原样保留，零 eval/格式注入风险）。"""
    if not template or "{{" not in template:
        return template

    def _repl(match: re.Match[str]) -> str:
        key = match.group(1)
        if key in variables and variables[key] is not None:
            return str(variables[key])
        return match.group(0)

    return _VAR_PLACEHOLDER_RE.sub(_repl, template)


def _parse_simple_yaml(raw_text: str) -> dict[str, Any]:
    """零依赖轻量 YAML/JSON 子集解析器（支持注释、标量、行内 JSON 数组、缩进列表）。"""
    text = raw_text.strip()
    if not text:
        return {}
    if text.startswith("{"):
        obj = json.loads(text)
        if not isinstance(obj, dict):
            raise AgentPackageError("agent.yaml 根节点必须是映射对象")
        return obj

    out: dict[str, Any] = {}
    current_list_key: str | None = None
    for raw_line in text.splitlines():
        stripped = raw_line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if stripped.startswith("- ") and current_list_key is not None:
            val = stripped[2:].strip().strip('"').strip("'")
            out.setdefault(current_list_key, []).append(val)
            continue
        current_list_key = None
        if ":" not in stripped:
            continue
        key, val_raw = stripped.split(":", 1)
        key = key.strip()
        val = val_raw.strip()
        if not val:
            out[key] = []
            current_list_key = key
            continue
        if val.startswith("[") or val.startswith("{"):
            try:
                out[key] = json.loads(val)
                continue
            except json.JSONDecodeError:
                pass
        if val.lower() in ("true", "false"):
            out[key] = val.lower() == "true"
        elif re.fullmatch(r"-?\d+", val):
            out[key] = int(val)
        elif re.fullmatch(r"-?\d+\.\d+", val):
            out[key] = float(val)
        else:
            out[key] = val.strip('"').strip("'")
    return out


def _dump_simple_yaml(data: dict[str, Any]) -> str:
    """将扁平/列表字段序列化为可读的 agent.yaml。"""
    lines: list[str] = []
    for k, v in data.items():
        if isinstance(v, list):
            if not v:
                lines.append(f"{k}: []")
            else:
                lines.append(f"{k}:")
                for item in v:
                    lines.append(f"  - {json.dumps(str(item), ensure_ascii=False)}")
        elif isinstance(v, bool):
            lines.append(f"{k}: {'true' if v else 'false'}")
        elif isinstance(v, (int, float)):
            lines.append(f"{k}: {v}")
        else:
            lines.append(f"{k}: {json.dumps(str(v), ensure_ascii=False)}")
    return "\n".join(lines) + "\n"


def _safe_rel_path(member_name: str) -> str:
    """校验并规范化 zip 内部路径，拦截 Zip Slip 与危险后缀。"""
    norm = member_name.replace("\\", "/").lstrip("./")
    if not norm or norm.startswith("/") or ".." in norm.split("/"):
        raise AgentPackageError(f"检测到非法路径（疑似 Zip Slip）: {member_name}")
    low = norm.lower()
    for ext in _FORBIDDEN_EXTENSIONS:
        if low.endswith(ext):
            raise AgentPackageError(f"安全策略禁止专家包内包含可执行脚本: {norm}")
    return norm


def parse_agent_zip(raw_bytes: bytes) -> AgentPackageManifest:
    """校验并解析 .zip 专家包，返回标准 AgentPackageManifest（默认 status=DRAFT）。"""
    if not raw_bytes:
        raise AgentPackageError("上传的专家包为空")
    if len(raw_bytes) > MAX_ZIP_BYTES:
        raise AgentPackageError(f"专家包超过大小限制（最大 {MAX_ZIP_BYTES // (1024 * 1024)}MB）")

    try:
        zf = zipfile.ZipFile(io.BytesIO(raw_bytes), "r")
    except zipfile.BadZipFile as exc:
        raise AgentPackageError("无效的 ZIP 压缩包文件") from exc

    with zf:
        infos = [info for info in zf.infolist() if not info.is_dir()]
        if len(infos) > MAX_ZIP_FILES:
            raise AgentPackageError(f"专家包文件数超过上限（最多 {MAX_ZIP_FILES} 个文件）")
        total_uncompressed = sum(info.file_size for info in infos)
        if total_uncompressed > MAX_UNCOMPRESSED_BYTES:
            raise AgentPackageError("专家包解压后体积超过 10MB 安全限制")

        files: dict[str, bytes] = {}
        for info in infos:
            rel = _safe_rel_path(info.filename)
            files[rel] = zf.read(info)

    # 兼容 zip 内多套一层顶级目录（如 my-agent/agent.yaml）
    if "agent.yaml" not in files and "agent.json" not in files:
        prefixes = {p.split("/", 1)[0] for p in files if "/" in p}
        if len(prefixes) == 1:
            prefix = next(iter(prefixes)) + "/"
            files = {k[len(prefix) :]: v for k, v in files.items() if k.startswith(prefix)}

    manifest_raw: bytes | None = files.get("agent.yaml") or files.get("agent.json")
    if manifest_raw is None:
        raise AgentPackageError("专家包缺少必需的 agent.yaml（或 agent.json）清单文件")

    meta = _parse_simple_yaml(manifest_raw.decode("utf-8", errors="replace"))
    agent_id = str(meta.get("id") or "").strip()
    if not _ID_RE.match(agent_id):
        raise AgentPackageError("agent.yaml 中的 id 必须为 2~64 位字母/数字/._- 组合")

    name = str(meta.get("name") or "").strip()
    role = str(meta.get("role") or "").strip()
    if not name or not role:
        raise AgentPackageError("agent.yaml 必须包含 name 与 role 字段")

    prompt_raw = files.get("prompt.md")
    system_prompt = (
        prompt_raw.decode("utf-8", errors="replace").strip()
        if prompt_raw is not None
        else str(meta.get("system_prompt") or "").strip()
    )
    if not system_prompt:
        raise AgentPackageError("专家包必须包含 prompt.md（或在 agent.yaml 中提供 system_prompt）")

    skills: list[dict[str, str]] = []
    for path, content in sorted(files.items()):
        if path.startswith("skills/") and path.lower().endswith(".md"):
            skill_name = path.rsplit("/", 1)[-1][:-3]
            body = content.decode("utf-8", errors="replace").strip()
            if body:
                skills.append({"name": skill_name, "content": body})

    declarative_tools: list[dict[str, Any]] = []
    for path, content in sorted(files.items()):
        if path.startswith("tools/") and path.lower().endswith(".json"):
            try:
                tool_obj = json.loads(content.decode("utf-8", errors="replace"))
            except json.JSONDecodeError as exc:
                raise AgentPackageError(f"工具声明 JSON 解析失败 ({path}): {exc}") from exc
            if isinstance(tool_obj, dict) and tool_obj.get("name") and tool_obj.get("url"):
                declarative_tools.append(tool_obj)

    eval_cases: list[dict[str, Any]] = []
    if "eval_cases.json" in files:
        try:
            ec_obj = json.loads(files["eval_cases.json"].decode("utf-8", errors="replace"))
            if isinstance(ec_obj, list):
                eval_cases = [c for c in ec_obj if isinstance(c, dict) and c.get("id") and c.get("prompt")]
        except json.JSONDecodeError as exc:
            raise AgentPackageError(f"eval_cases.json 解析失败: {exc}") from exc

    def _str_tuple(val: Any) -> tuple[str, ...]:
        if isinstance(val, list):
            return tuple(str(x).strip() for x in val if str(x).strip())
        return ()

    version = str(meta.get("version") or "1.0.0").strip()
    parse_agent_version(version)
    category = str(meta.get("category") or "GENERAL").strip().upper()
    if category not in AGENT_CATEGORIES:
        raise AgentPackageError(f"category 必须是 {sorted(AGENT_CATEGORIES)} 之一，收到: {category}")
    scope = str(meta.get("scope") or "TENANT_ALL").strip().upper()
    if scope not in AGENT_SCOPES:
        raise AgentPackageError(f"scope 必须是 {sorted(AGENT_SCOPES)} 之一，收到: {scope}")

    return AgentPackageManifest(
        id=agent_id,
        version=version,
        name=name,
        avatar=str(meta.get("avatar") or name[:2]).strip()[:4],
        category=category,
        status="DRAFT",
        scope=scope,
        role=role,
        system_prompt=system_prompt,
        model_provider_id=str(meta.get("model_provider_id") or "").strip(),
        fallback_provider_ids=_str_tuple(meta.get("fallback_provider_ids")),
        temperature=max(0.0, min(1.0, float(meta.get("temperature") if meta.get("temperature") is not None else 0.2))),
        memory_turns=max(2, min(40, int(meta.get("memory_turns") or 10))),
        max_steps=max(1, min(8, int(meta.get("max_steps") or 4))),
        token_budget=max(500, min(20000, int(meta.get("token_budget") or 8000))),
        allowed_tools=_str_tuple(meta.get("allowed_tools")),
        capabilities=_str_tuple(meta.get("capabilities")),
        knowledge_categories=_str_tuple(meta.get("knowledge_categories")),
        ontology_entities=_str_tuple(meta.get("ontology_entities")),
        opener=str(meta.get("opener") or meta.get("welcome_message") or "").strip(),
        starters=_str_tuple(meta.get("starters")),
        skills=tuple(skills),
        declarative_tools=tuple(declarative_tools),
        eval_cases=tuple(eval_cases),
        output_schema=meta.get("output_schema") if isinstance(meta.get("output_schema"), dict) else {},
        triggers=tuple(meta.get("triggers")) if isinstance(meta.get("triggers"), list) else (),
    )


def export_agent_zip(manifest: AgentPackageManifest) -> bytes:
    """将专家 Agent 打包为标准可分发 .zip（含 agent.yaml + prompt.md + skills + eval_cases）。"""
    buf = io.BytesIO()
    yaml_dict = {
        "id": manifest.id,
        "version": manifest.version,
        "name": manifest.name,
        "avatar": manifest.avatar,
        "category": manifest.category,
        "scope": manifest.scope,
        "role": manifest.role,
        "model_provider_id": manifest.model_provider_id,
        "fallback_provider_ids": list(manifest.fallback_provider_ids),
        "temperature": manifest.temperature,
        "memory_turns": manifest.memory_turns,
        "max_steps": manifest.max_steps,
        "token_budget": manifest.token_budget,
        "allowed_tools": list(manifest.allowed_tools),
        "capabilities": list(manifest.capabilities),
        "knowledge_categories": list(manifest.knowledge_categories),
        "ontology_entities": list(manifest.ontology_entities),
        "opener": manifest.opener,
        "starters": list(manifest.starters),
    }
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("agent.yaml", _dump_simple_yaml(yaml_dict).encode("utf-8"))
        zf.writestr("prompt.md", manifest.system_prompt.encode("utf-8"))
        for sk in manifest.skills:
            sname = re.sub(r"[^a-zA-Z0-9._-]", "_", str(sk.get("name") or "skill"))
            zf.writestr(f"skills/{sname}.md", str(sk.get("content") or "").encode("utf-8"))
        for td in manifest.declarative_tools:
            tname = re.sub(r"[^a-zA-Z0-9._-]", "_", str(td.get("name") or "tool"))
            zf.writestr(f"tools/{tname}.json", json.dumps(td, ensure_ascii=False, indent=2).encode("utf-8"))
        if manifest.eval_cases:
            zf.writestr(
                "eval_cases.json",
                json.dumps(list(manifest.eval_cases), ensure_ascii=False, indent=2).encode("utf-8"),
            )
    return buf.getvalue()


def ensure_agent_upgrade(manifest: AgentPackageManifest, existing_version: str | None) -> None:
    """版本门禁：同 id 只允许同版重装或升级，降级抛 AgentDowngradeError。

    存量版本格式不合法时按 0.0.0 处理，允许新包覆盖修复坏数据。
    """
    if not existing_version:
        return
    try:
        current = parse_agent_version(existing_version)
    except AgentPackageError:
        current = (0, 0, 0)
    if parse_agent_version(manifest.version) < current:
        raise AgentDowngradeError(
            f"专家 Agent「{manifest.id}」已是 v{existing_version}，"
            f"拒绝降级覆盖为 v{manifest.version}；确需回滚请先删除再导入"
        )


def agent_health_report(
    *,
    agent_id: str,
    version: str,
    enabled: bool,
    capabilities: list[str],
    allowed_tools: set[str] | frozenset[str],
    known_tools: set[str],
    wanted_providers: list[str],
    known_providers: set[str],
) -> dict[str, Any]:
    """热插拔健康检查纯函数：发布状态与工具/渠道引用是否真实存在。"""
    missing_tools = sorted(t for t in allowed_tools if t not in known_tools)
    missing_providers = sorted({pid for pid in wanted_providers if pid and pid not in known_providers})
    if not enabled:
        status = "disabled"
    elif missing_tools or missing_providers:
        status = "degraded"
    else:
        status = "healthy"
    return {
        "agent_id": agent_id,
        "version": version,
        "status": status,
        "enabled": enabled,
        "capabilities": list(capabilities),
        "missing_tools": missing_tools,
        "missing_providers": missing_providers,
    }


def filter_agent_catalog(
    items: list[dict[str, Any]],
    *,
    capability: str = "",
    category: str = "",
    keyword: str = "",
) -> list[dict[str, Any]]:
    """Agent 目录检索纯函数：多条件 AND，均不区分大小写。

    capability 对声明能力精确匹配（热插拔按能力找专家），category 精确
    匹配分类，keyword 模糊匹配 id/name/role；空条件不参与过滤。
    """
    cap, cat, kw = capability.strip().lower(), category.strip().lower(), keyword.strip().lower()
    out: list[dict[str, Any]] = []
    for it in items:
        if cap and cap not in {str(c).lower() for c in it.get("capabilities") or []}:
            continue
        if cat and str(it.get("category") or "").lower() != cat:
            continue
        if kw and kw not in " ".join(
            str(it.get(k) or "") for k in ("id", "name", "role")
        ).lower():
            continue
        out.append(it)
    return out
