"""Adversarial grill-me tests for Platform Microkernel (allowlist, SQLi, OpenApp, L3 sandbox)."""

from __future__ import annotations

import httpx
import pytest
from conftest import platform_admin_headers
from iam_service.config import IAMSettings
from iam_service.main import create_app as create_iam_app
from sqlalchemy.ext.asyncio import create_async_engine
from tian_kernel.plugins import PluginError, SubprocessPluginSandbox


async def test_grill_platform_microkernel_rejects_sqli_root_allowlist_and_bad_status() -> None:
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    iam_app = create_iam_app(engine=engine, auto_create_schema=True)

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=iam_app),
        base_url="http://iam",
        headers=platform_admin_headers(IAMSettings().internal_context_secret),
    ) as cli:
        # 1. SQL injection in storage policy schema_name -> 422 (NOT 500!)
        sqli = await cli.put(
            "/api/v1/platform/storage-policies",
            json={
                "tenant_id": "t_evil",
                "root_tenant_id": "t_evil",
                "isolation_mode": "SHARED_DB_TABLE_SHARD",
                "shard_key": "default",
                "schema_name": "public; DROP TABLE iam_users;--",
            },
        )
        assert sqli.status_code == 422

        # 2. Root '/' prefix in dynamic allowlist -> 422 (prevents global auth bypass!)
        bad_al1 = await cli.put(
            "/api/v1/platform/security/allowlist",
            json={"dynamic_paths": [], "dynamic_prefixes": ["/"]},
        )
        assert bad_al1.status_code == 422

        bad_al2 = await cli.put(
            "/api/v1/platform/security/allowlist",
            json={"dynamic_paths": ["/api/../admin"], "dynamic_prefixes": []},
        )
        assert bad_al2.status_code == 422

        # 3. Arbitrary OpenApp status -> 422
        created = (
            await cli.post(
                "/api/v1/platform/open-apps",
                json={"name": "GrillApp", "tenant_id": "t_1", "allowed_scopes": ["open:forms:read"]},
            )
        ).json()
        ak = created["app"]["app_key"]
        bad_st = await cli.post(f"/api/v1/platform/open-apps/{ak}/toggle", params={"new_status": "HACKED"})
        assert bad_st.status_code == 422

        # 4. Rollback to non-existent config version -> 404
        bad_rb = await cli.post(
            "/api/v1/platform/config/rollback",
            json={"namespace": "ghost", "key": "missing", "target_version": 99},
        )
        assert bad_rb.status_code == 404

    await engine.dispose()


async def test_grill_l3_sandbox_blocks_import_os_file_read_and_oversized_source() -> None:
    sandbox = SubprocessPluginSandbox(timeout_seconds=2.0)

    # 1. Attempting to import os -> blocked (no __import__ in builtins!)
    with pytest.raises(PluginError):
        await sandbox.execute("def run(p):\n    import os\n    return os.listdir('.')\n", "run", {})

    # 2. Attempting to open files -> blocked (no open in builtins!)
    with pytest.raises(PluginError):
        await sandbox.execute("def run(p):\n    return open('/etc/passwd').read()\n", "run", {})

    # 3. Oversized plugin source (> 32 KB) -> rejected immediately before spawning process
    with pytest.raises(PluginError):
        await sandbox.execute("x = '" + ("A" * 40_000) + "'", "run", {})
