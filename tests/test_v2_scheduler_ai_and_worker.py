"""Tests for v2 scheduler-service, ai-service, async-worker, and iam-service platform v2 endpoints."""

from __future__ import annotations

import httpx
from ai_service.main import create_ai_app
from async_worker.worker import TenantFairQueue, chunk_text_for_rag, stream_export_csv
from iam_service.main import create_app as create_iam_app
from scheduler_service.main import create_scheduler_app
from sqlalchemy.ext.asyncio import create_async_engine
from tian_kernel.messaging import InMemoryEventBroker


async def test_scheduler_distributed_lease_lock_and_tenant_fanout() -> None:
    broker = InMemoryEventBroker()
    app = create_scheduler_app(broker=broker)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://sched") as cli:
        job = (
            await cli.post(
                "/api/v1/scheduler/jobs",
                json={
                    "name": "nightly-quota-reset",
                    "cron_expr": "0 0 * * *",
                    "task_name": "quota.reset",
                    "fanout_all_tenants": True,
                    "fanout_batch_size": 100,
                },
            )
        ).json()
        job_id = job["job_id"]
        tenants = [f"t_{i}" for i in range(250)]

        # Replica 1 acquires distributed lease lock -> fans out 250 tenants into 3 batches (100+100+50)
        run1 = (
            await cli.post(
                f"/api/v1/scheduler/jobs/{job_id}/trigger",
                json={"replica_id": "pod-a", "slot_key": "202612240000", "active_tenant_ids": tenants},
            )
        ).json()
        assert run1["status"] == "SUCCEEDED"
        assert run1["batches_dispatched"] == 3
        assert run1["tenants_dispatched"] == 250

        # Replica 2 firing on the exact same slot is skipped cleanly (zero duplicate execution!)
        run2 = (
            await cli.post(
                f"/api/v1/scheduler/jobs/{job_id}/trigger",
                json={"replica_id": "pod-b", "slot_key": "202612240000", "active_tenant_ids": tenants},
            )
        ).json()
        assert run2["status"] == "SKIPPED_LOCKED"


async def test_ai_gateway_quota_rag_isolation_mcp_obo_and_hitl() -> None:
    app = create_ai_app()
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://ai") as cli:
        # 1. Per-tenant Token quota enforcement
        await cli.post(
            "/api/v1/ai/quotas", json={"tenant_id": "t_a", "daily_limit": 500, "monthly_limit": 5000}
        )
        ok = await cli.post(
            "/api/v1/ai/completions", json={"tenant_id": "t_a", "prompt": "hello", "estimated_tokens": 300}
        )
        assert ok.status_code == 200
        exceeded = await cli.post(
            "/api/v1/ai/completions", json={"tenant_id": "t_a", "prompt": "more", "estimated_tokens": 300}
        )
        assert exceeded.status_code == 429

        # 2. Multi-tenant RAG strict isolation + dept pre-filtering
        await cli.post(
            "/api/v1/ai/rag/ingest",
            json={
                "tenant_id": "t_a",
                "source_id": "doc_a_hr",
                "title": "薪酬制度",
                "content": "研发部季度奖金核算标准",
                "allowed_dept_ids": ["dept_hr"],
            },
        )
        await cli.post(
            "/api/v1/ai/rag/ingest",
            json={
                "tenant_id": "t_b",
                "source_id": "doc_b_secret",
                "title": "薪酬制度",
                "content": "研发部季度奖金核算标准 机密",
                "allowed_dept_ids": ["dept_hr"],
            },
        )
        # Tenant A user in dept_hr sees ONLY Tenant A's doc (never Tenant B)
        res_hr = (
            await cli.post(
                "/api/v1/ai/rag/search",
                json={"tenant_id": "t_a", "query": "薪酬制度 奖金", "user_dept_ids": ["dept_hr"]},
            )
        ).json()
        assert [it["source_id"] for it in res_hr["items"]] == ["doc_a_hr"]
        # Tenant A user outside dept_hr sees 0 docs
        res_other = (
            await cli.post(
                "/api/v1/ai/rag/search",
                json={"tenant_id": "t_a", "query": "薪酬制度 奖金", "user_dept_ids": ["dept_sales"]},
            )
        ).json()
        assert res_other["items"] == []

        # 3. Zero-trust MCP Tool Gateway: OBO ceiling + HITL suspension & approval resume
        denied = (
            await cli.post(
                "/api/v1/ai/mcp/invoke",
                json={
                    "tenant_id": "t_a",
                    "agent_id": "bot_1",
                    "acting_on_behalf_of": "u_1",
                    "human_permissions": ["forms:record:write"],
                    "agent_tool_ceiling": ["forms.query"],
                    "request": {"tool_name": "forms.batch_update", "arguments": {"record_ids": ["r1"]}},
                },
            )
        ).json()
        assert denied["status"] == "DENIED"

        suspended = (
            await cli.post(
                "/api/v1/ai/mcp/invoke",
                json={
                    "tenant_id": "t_a",
                    "agent_id": "bot_1",
                    "acting_on_behalf_of": "u_1",
                    "human_permissions": ["forms:record:write"],
                    "agent_tool_ceiling": ["forms.query", "forms.batch_update"],
                    "request": {"tool_name": "forms.batch_update", "arguments": {"record_ids": ["r1", "r2"]}},
                },
            )
        ).json()
        assert suspended["status"] == "HITL_PENDING"
        ticket_id = suspended["hitl_ticket_id"]

        resolved = (
            await cli.post(
                f"/api/v1/ai/hitl/{ticket_id}/resolve",
                json={"tenant_id": "t_a", "reviewer_id": "u_admin", "decision": "APPROVED"},
            )
        ).json()
        assert resolved["ticket"]["status"] == "APPROVED"
        assert resolved["execution_output"]["updated"] == 2

        # 4. Text-to-Formily generator
        gen = (
            await cli.post(
                "/api/v1/ai/forms/generate", json={"tenant_id": "t_a", "prompt": "费用报销单包含金额和优先级"}
            )
        ).json()
        assert "amount" in gen["json_schema"]["properties"]
        assert gen["index_mapping"]["num_slots"]["num_1"] == "amount"


def test_async_worker_tenant_fair_queue_csv_export_and_rag_chunking() -> None:
    q = TenantFairQueue()
    for i in range(10):
        q.enqueue("t_noisy", "export", {"i": i})
    q.enqueue("t_quiet_1", "export", {"i": 0})
    q.enqueue("t_quiet_2", "export", {"i": 0})

    # First 3 dequeues MUST serve all 3 tenants fairly (round-robin!)
    first_three = [q.dequeue().tenant_id for _ in range(3)]  # type: ignore[union-attr]
    assert first_three == ["t_noisy", "t_quiet_1", "t_quiet_2"]

    csv_bytes = stream_export_csv([{"record_no": "R1", "amount": 100}], ["record_no", "amount"])
    assert "R1,100" in csv_bytes.decode("utf-8-sig")

    chunks = chunk_text_for_rag("word " * 200, chunk_size=120, overlap=20)
    assert len(chunks) >= 5


async def test_iam_platform_v2_config_storage_and_plugin_endpoints() -> None:
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    iam_app = create_iam_app(engine=engine, auto_create_schema=True)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=iam_app), base_url="http://iam") as cli:
        assert (await cli.get("/readyz")).status_code == 200
        r = await cli.put(
            "/api/v1/platform/config",
            json={"namespace": "features", "key": "ai_copilot", "value": {"enabled": True}},
        )
        assert r.status_code == 200
        eff = await cli.get(
            "/api/v1/platform/config/effective", params={"namespace": "features", "key": "ai_copilot"}
        )
        assert eff.json()["value"] == {"enabled": True}

        pol = await cli.put(
            "/api/v1/platform/storage-policies",
            json={
                "tenant_id": "t_vip",
                "root_tenant_id": "t_vip",
                "isolation_mode": "DEDICATED_DB",
                "shard_key": "vip_1",
            },
        )
        assert pol.status_code == 200
        assert len((await cli.get("/api/v1/platform/storage-policies")).json()) == 1
    await engine.dispose()
