"""测试全局配置：存量测试显式关闭服务鉴权。

服务鉴权默认 fail-closed（未设置 SERVICE_AUTH_REQUIRED 即开启），
大量存量测试以无 ctx 方式直调端点验证业务逻辑，故在此显式 opt-out。
已知开发默认密钥同样默认拒绝启动，存量测试在此显式声明本地开发
opt-in（TIAN_ALLOW_DEV_SECRETS=true）。
需要验证鉴权/密钥行为的测试（tests/test_p0_*.py）用 monkeypatch
逐个改回 true 或删除该变量，不受此处影响。
"""

from __future__ import annotations

import os

os.environ.setdefault("SERVICE_AUTH_REQUIRED", "false")
os.environ.setdefault("TIAN_ALLOW_DEV_SECRETS", "true")
