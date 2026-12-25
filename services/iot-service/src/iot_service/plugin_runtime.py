"""Plugin package validator, isolated subprocess syntax check, and sample generator."""

from __future__ import annotations

import ast
import hashlib
import io
import json
import os
import zipfile
from pathlib import Path
from typing import Any

PLUGIN_DIR = Path(os.getenv("IOT_PLUGIN_DIR", "/app/data/iot-plugins")).resolve()

_UPLINK_RESERVED_KEYS = {
    "ts",
    "timestamp",
    "sn",
    "device_code",
    "event",
    "events",
    "properties",
    "frame_type",
    "telemetry",
    "devices",
}


class MqttJsonDriver:
    """Built-in MQTT JSON codec: properties/events in, TSL service commands out."""

    def start(self, config: dict[str, Any]) -> None:
        self.config = config

    def decode(self, raw_payload: dict[str, Any]) -> dict[str, Any]:
        properties = raw_payload.get("properties")
        if not isinstance(properties, dict):
            properties = {
                key: value
                for key, value in raw_payload.items()
                if key not in _UPLINK_RESERVED_KEYS
            }
        events: list[dict[str, Any]] = []
        raw_events = raw_payload.get("events")
        if isinstance(raw_payload.get("event"), dict):
            events.append(raw_payload["event"])
        if isinstance(raw_events, list):
            events.extend(item for item in raw_events if isinstance(item, dict))
        return {
            "device_code": str(raw_payload.get("device_code") or raw_payload.get("sn") or ""),
            "properties": properties,
            "events": events,
        }

    def encode_command(self, service_code: str, params: dict[str, Any]) -> dict[str, Any]:
        return {"service": service_code, "params": params}

    def presence_policy(self) -> dict[str, Any]:
        return {
            "mode": "SESSION",
            "timeout_sec": 90,
            "miss_threshold": 3,
            "supports_lwt": True,
        }

    def stop(self) -> None:
        pass


_BUILTIN_DRIVERS: dict[str, Any] = {
    "driver:MqttJsonDriver": MqttJsonDriver(),
    "MqttJsonDriver": MqttJsonDriver(),
}


def build_sample_plugin_zip() -> bytes:
    """Generate a ready-to-upload sample vendor plugin package (.zip)."""
    manifest = {
        "plugin_code": "demo-modbus-sim",
        "name": "演示厂商 Modbus 模拟驱动",
        "version": "1.0.0",
        "protocol": "MODBUS_TCP",
        "entry_point": "driver:DemoModbusDriver",
        "description": "标准插件包示例：包含 manifest.json、config_schema 与 ProtocolDriver 实现。",
        "config_schema": {
            "type": "object",
            "required": ["host", "port"],
            "properties": {
                "host": {"type": "string", "title": "网关地址", "default": "192.168.1.100"},
                "port": {"type": "integer", "title": "端口", "default": 502},
                "poll_interval_sec": {"type": "integer", "title": "轮询周期(秒)", "default": 10},
            },
        },
    }
    driver_code = '''"""Sample vendor protocol driver implementing ProtocolDriver contract."""

from __future__ import annotations

from typing import Any


class DemoModbusDriver:
    def start(self, config: dict[str, Any]) -> None:
        self.config = config

    def decode(self, raw_payload: dict[str, Any]) -> dict[str, Any]:
        return {
            "device_code": str(raw_payload.get("sn", "IOT-DEMO")),
            "properties": raw_payload.get("data", {}),
        }

    def encode_command(self, service_code: str, params: dict[str, Any]) -> dict[str, Any]:
        return {"cmd": service_code, "params": params}

    def presence_policy(self) -> dict[str, Any]:
        return {
            "mode": "POLL",
            "timeout_sec": 45,
            "miss_threshold": 3,
            "supports_lwt": False,
        }

    def stop(self) -> None:
        pass
'''
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2))
        zf.writestr("driver.py", driver_code)
    return buf.getvalue()


_ALLOWED_IMPORTS = frozenset({
    "__future__",
    "typing",
    "math",
    "json",
    "struct",
    "re",
    "datetime",
    "decimal",
    "collections",
    "itertools",
    "functools",
    "base64",
    "binascii",
    "hashlib",
    "hmac",
    "dataclasses",
    "enum",
})

_FORBIDDEN_CALLS = frozenset({
    "eval",
    "exec",
    "compile",
    "__import__",
    "open",
    "input",
    "getattr",
    "setattr",
    "delattr",
    "globals",
    "locals",
    "vars",
    "breakpoint",
    "memoryview",
})

_FORBIDDEN_DUNDER_ATTRS = frozenset({
    "__subclasses__",
    "__bases__",
    "__mro__",
    "__globals__",
    "__code__",
    "__builtins__",
    "__class__",
    "__dict__",
    "__import__",
    "__loader__",
    "__spec__",
})


def _validate_plugin_ast(tree: ast.AST, filename: str) -> None:
    """Enforce static AST sandbox: allow only pure-data stdlib imports and block escape gadgets."""
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                root_mod = alias.name.split(".", 1)[0]
                if root_mod not in _ALLOWED_IMPORTS:
                    raise ValueError(f"{filename} 禁止导入非安全模块: {alias.name}")
        elif isinstance(node, ast.ImportFrom):
            root_mod = (node.module or "").split(".", 1)[0]
            if node.level > 0 or root_mod not in _ALLOWED_IMPORTS:
                raise ValueError(f"{filename} 禁止导入非安全模块: {node.module or '.'}")
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            if node.func.id in _FORBIDDEN_CALLS:
                raise ValueError(f"{filename} 禁止调用高危内置函数: {node.func.id}")
        elif isinstance(node, ast.Attribute) and node.attr in _FORBIDDEN_DUNDER_ATTRS:
            raise ValueError(f"{filename} 禁止访问受限魔术属性: {node.attr}")


def _build_safe_builtins() -> dict[str, Any]:
    import builtins as _py_builtins

    def _safe_import(name: str, globals_=None, locals_=None, fromlist=(), level: int = 0):
        root_mod = name.split(".", 1)[0]
        if level != 0 or root_mod not in _ALLOWED_IMPORTS:
            raise ImportError(f"Sandbox blocked import of '{name}'")
        return _py_builtins.__import__(name, globals_, locals_, fromlist, level)

    safe_names = (
        "abs", "all", "any", "bool", "bytes", "bytearray", "chr", "dict",
        "divmod", "enumerate", "filter", "float", "frozenset", "hex", "int",
        "isinstance", "issubclass", "iter", "len", "list", "map", "max", "min",
        "next", "object", "ord", "pow", "range", "repr", "reversed", "round",
        "set", "slice", "sorted", "str", "sum", "tuple", "type", "zip",
        "Exception", "ValueError", "TypeError", "KeyError", "IndexError",
        "RuntimeError", "ZeroDivisionError", "__build_class__",
    )
    allowed = {name: getattr(_py_builtins, name) for name in safe_names if hasattr(_py_builtins, name)}
    allowed["__import__"] = _safe_import
    return allowed


def validate_and_save_plugin_zip(zip_bytes: bytes) -> dict[str, Any]:
    """Validate manifest.json & driver.py AST safely without executing untrusted code."""
    if not zip_bytes:
        raise ValueError("插件包不能为空")
    try:
        zf = zipfile.ZipFile(io.BytesIO(zip_bytes))
    except zipfile.BadZipFile as exc:
        raise ValueError("无效的 ZIP 插件包") from exc

    with zf:
        names = [n for n in zf.namelist() if not n.endswith("/")]
        manifest_name = next((n for n in names if n.endswith("manifest.json")), None)
        if not manifest_name:
            raise ValueError("插件包缺少 manifest.json")
        try:
            manifest = json.loads(zf.read(manifest_name).decode("utf-8"))
        except Exception as exc:
            raise ValueError(f"manifest.json 解析失败: {exc}") from exc

        for req_key in ("plugin_code", "name", "version", "protocol", "entry_point"):
            if not manifest.get(req_key):
                raise ValueError(f"manifest.json 缺少必填字段: {req_key}")

        entry = str(manifest["entry_point"])
        if ":" not in entry:
            raise ValueError("entry_point 格式须为 module:ClassName")
        mod_name, cls_name = entry.split(":", 1)
        py_name = next((n for n in names if n.endswith(f"{mod_name}.py")), None)
        if not py_name:
            raise ValueError(f"插件包缺少驱动入口文件: {mod_name}.py")

        source = zf.read(py_name).decode("utf-8")
        try:
            tree = ast.parse(source, filename=py_name)
        except SyntaxError as exc:
            raise ValueError(f"{py_name} 语法错误: {exc}") from exc

        _validate_plugin_ast(tree, py_name)

        cls_node = next(
            (node for node in tree.body if isinstance(node, ast.ClassDef) and node.name == cls_name),
            None,
        )
        if cls_node is None:
            raise ValueError(f"{py_name} 中未找到入口类: {cls_name}")

        methods = {n.name for n in cls_node.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}
        if "decode" not in methods:
            raise ValueError(f"驱动类 {cls_name} 必须实现 decode 方法")

    sha256 = hashlib.sha256(zip_bytes).hexdigest()
    PLUGIN_DIR.mkdir(parents=True, exist_ok=True)
    safe_code = "".join(c for c in str(manifest["plugin_code"]) if c.isalnum() or c in "-_")
    safe_ver = "".join(c for c in str(manifest["version"]) if c.isalnum() or c in "-_.")
    target = PLUGIN_DIR / f"{safe_code}-{safe_ver}-{sha256[:8]}.zip"
    target.write_bytes(zip_bytes)

    return {
        "plugin_code": str(manifest["plugin_code"]).strip(),
        "name": str(manifest["name"]).strip(),
        "version": str(manifest["version"]).strip(),
        "protocol": str(manifest["protocol"]).strip().upper(),
        "entry_point": entry,
        "description": str(manifest.get("description") or ""),
        "manifest_json": manifest,
        "config_schema": manifest.get("config_schema") or {},
        "package_path": str(target),
        "sha256": sha256,
    }


_DRIVER_CACHE: dict[tuple[str, str], Any] = {}


def load_plugin_driver(package_path: str | None, entry_point: str) -> Any:
    """Load a built-in codec or a validated plugin driver from its saved .zip package."""
    builtin = _BUILTIN_DRIVERS.get(entry_point)
    if builtin is not None and not package_path:
        return builtin
    cache_key = (package_path or "", entry_point)
    cached = _DRIVER_CACHE.get(cache_key)
    if cached is not None:
        return cached
    if not package_path:
        raise ValueError(f"插件驱动缺少程序包: {entry_point}")

    mod_name, cls_name = entry_point.split(":", 1)
    with zipfile.ZipFile(package_path, "r") as zf:
        py_name = next((n for n in zf.namelist() if n.endswith(f"{mod_name}.py")), None)
        if not py_name:
            raise ValueError(f"插件包缺少驱动文件: {mod_name}.py")
        source = zf.read(py_name).decode("utf-8")

    tree = ast.parse(source, filename=py_name)
    _validate_plugin_ast(tree, py_name)

    ns: dict[str, Any] = {"__builtins__": _build_safe_builtins(), "__name__": mod_name}
    exec(compile(tree, py_name, "exec"), ns, ns)  # noqa: S102
    cls = ns.get(cls_name)
    if cls is None:
        raise ValueError(f"驱动类 {cls_name} 不存在")
    instance = cls()
    _DRIVER_CACHE[cache_key] = instance
    return instance

