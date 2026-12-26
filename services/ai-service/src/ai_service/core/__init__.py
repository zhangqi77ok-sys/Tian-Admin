"""L0 微内核核心契约层（core）。

架构红线：本目录严禁 import fastapi、sqlalchemy、httpx、具体数据库或任何业务插件，
确保核心执行管道可以脱离 Web/DB 在单测、Worker 或任意宿主中独立运行。
"""
