"""Full-stack live business pipeline E2E test against running Docker stack (Nginx -> APISIX -> 6 microservices)."""

from __future__ import annotations

import json
import sys
import time
import uuid
from typing import Any

import httpx

BASE_URL = "http://127.0.0.1:5173"


def step(name: str, ok: bool, detail: str = "") -> None:
    tag = "PASS" if ok else "FAIL"
    print(f"[{tag}] {name}" + (f" -> {detail}" if detail else ""))
    if not ok:
        raise AssertionError(f"Pipeline stage failed: {name} ({detail})")


def main() -> None:
    t_start = time.perf_counter()
    with httpx.Client(base_url=BASE_URL, timeout=15.0, trust_env=False) as c:
        # 1. Frontend SPA root + gzip
        r_spa = c.get("/", headers={"Accept-Encoding": "gzip"})
        step("Stage 1.0 Frontend SPA & Gzip", r_spa.status_code == 200 and "<html" in r_spa.text.lower(), f"status={r_spa.status_code}")

        # 1.1 Real Login
        r_login = c.post("/iam-api/api/v1/auth/login", json={"username": "admin", "password": "Admin@123456"})
        step("Stage 1.1 Admin Login", r_login.status_code == 200 and bool(r_login.json().get("access_token")), f"status={r_login.status_code}")
        login_data = r_login.json()
        token = login_data["access_token"]
        tenant_id = login_data["effective_tenant_id"]
        user_id = login_data["user_id"]
        hdr = {"Authorization": f"Bearer {token}", "X-Tenant-Id": tenant_id, "X-Actor-Id": user_id}

        # 1.2 Authorized Menu Tree
        r_menus = c.get("/iam-api/api/v1/menus/my-tree", headers=hdr)
        step("Stage 1.2 My Menu Tree", r_menus.status_code == 200, f"status={r_menus.status_code}")
        flat_keys: set[str] = set()

        def _walk(nodes: list[dict[str, Any]]) -> None:
            for n in nodes:
                if n.get("route_key"):
                    flat_keys.add(str(n["route_key"]))
                _walk(n.get("children") or [])

        _walk(r_menus.json())
        required_menus = {"forms", "workflows", "wf_tasks", "iot", "platform-kernel", "scheduler", "ai-hub", "open-platform"}
        missing_menus = required_menus - flat_keys
        step("Stage 1.3 All v2 & Low-Code Menus Present", not missing_menus, f"missing={missing_menus or 'none'}")

        # 1.4 Platform Dictionaries
        r_dict = c.get("/iam-api/api/v1/dicts/map", headers=hdr)
        step("Stage 1.4 Platform Dict Map", r_dict.status_code == 200)
        dmap = r_dict.json()
        req_dicts = {
            "config_scope",
            "storage_isolation_mode",
            "storage_migration_state",
            "plugin_status",
            "scheduler_run_status",
            "ai_hitl_status",
            "open_app_status",
            "open_api_scope",
        }
        missing_dicts = req_dicts - set(dmap.keys())
        step("Stage 1.5 All 8 v2 Dictionaries Seeded", not missing_dicts, f"missing={missing_dicts or 'none'}")

        # 2. Tenants Hierarchy
        r_tenants = c.get("/iam-api/api/v1/tenants", headers=hdr)
        step("Stage 2.1 Multi-Tenant Hierarchy", r_tenants.status_code == 200 and len(r_tenants.json()) >= 2, f"count={len(r_tenants.json())}")

        # 3. Low-Code Dynamic Form Full Lifecycle + Live HTTP Idempotency-Key Replay through Nginx -> APISIX -> FastAPI!
        fkey = f"e2e_form_{uuid.uuid4().hex[:6]}"
        r_fdef = c.post(
            "/iam-api/api/v1/forms/definitions",
            headers=hdr,
            json={
                "tenant_id": tenant_id,
                "form_key": fkey,
                "title": "全链路测试表单",
                "category": "GENERAL",
                "json_schema": {"type": "object", "properties": {"item": {"type": "string", "title": "物品"}}, "required": ["item"]},
                "ui_schema": {"layout": "vertical", "fields": {"item": {"component": "text", "colSpan": 12}}},
            },
        )
        step("Stage 3.1 Create Form Definition", r_fdef.status_code in (200, 201), f"status={r_fdef.status_code} {r_fdef.text[:120]}")
        fdef_id = r_fdef.json()["id"]

        r_fpub = c.post(f"/iam-api/api/v1/forms/definitions/{fdef_id}/publish", headers=hdr, json={})
        step("Stage 3.2 Publish Form Definition", r_fpub.status_code == 200, f"status={r_fpub.status_code}")

        idem_key = f"e2e-idem-{uuid.uuid4().hex}"
        rec_payload = {
            "tenant_id": tenant_id,
            "form_key": fkey,
            "title": "幂等测试单据",
            "reporter_id": user_id,
            "form_data": {"item": "高精度传感器"},
            "start_workflow": False,
        }
        r_rec1 = c.post("/iam-api/api/v1/forms/records", headers={**hdr, "Idempotency-Key": idem_key}, json=rec_payload)
        r_rec2 = c.post("/iam-api/api/v1/forms/records", headers={**hdr, "Idempotency-Key": idem_key}, json=rec_payload)
        step(
            "Stage 3.3 Live Idempotency-Key Replay (Nginx->APISIX->IAM)",
            r_rec1.status_code in (200, 201)
            and r_rec2.status_code == r_rec1.status_code
            and r_rec1.headers.get("x-idempotency-replayed") == "false"
            and r_rec2.headers.get("x-idempotency-replayed") == "true"
            and r_rec1.json()["record_no"] == r_rec2.json()["record_no"],
            f"replayed1={r_rec1.headers.get('x-idempotency-replayed')} replayed2={r_rec2.headers.get('x-idempotency-replayed')} rec_no={r_rec1.json().get('record_no')}",
        )

        # 4. Low-Code Workflow Endpoints
        r_wfd = c.get("/iam-api/api/v1/workflows/definitions", headers=hdr)
        r_todo = c.get("/iam-api/api/v1/workflows/tasks/todo", headers=hdr)
        r_done = c.get("/iam-api/api/v1/workflows/tasks/done", headers=hdr)
        r_inst = c.get("/iam-api/api/v1/workflows/instances", headers=hdr)
        step(
            "Stage 4.1 Low-Code Workflow Console APIs",
            all(r.status_code == 200 for r in (r_wfd, r_todo, r_done, r_inst)),
            f"defs={len(r_wfd.json())} todo={len(r_todo.json())} done={len(r_done.json())} inst={len(r_inst.json())}",
        )

        # 5. Platform Microkernel (Hot Config + Rollback + Storage Policy + L2 Plugin)
        c1 = c.put("/iam-api/api/v1/platform/config", headers=hdr, json={"namespace": "e2e", "key": "flag", "value": {"v": 1}})
        c2 = c.put("/iam-api/api/v1/platform/config", headers=hdr, json={"namespace": "e2e", "key": "flag", "value": {"v": 2}})
        crb = c.post("/iam-api/api/v1/platform/config/rollback", headers=hdr, json={"namespace": "e2e", "key": "flag", "target_version": c1.json()["version"]})
        step("Stage 5.1 Hot-Reload Config Put & Rollback", c1.status_code == 200 and c2.status_code == 200 and crb.status_code == 200 and crb.json()["value"] == {"v": 1}, f"final_ver={crb.json().get('version')}")

        sp = c.put("/iam-api/api/v1/platform/storage-policies", headers=hdr, json={"tenant_id": "t_e2e_vip", "root_tenant_id": "t_e2e_vip", "isolation_mode": "DEDICATED_DB", "shard_key": "vip_shard"})
        step("Stage 5.2 Dynamic Storage Policy Upsert", sp.status_code == 200 and sp.json()["isolation_mode"] == "DEDICATED_DB")

        pl_id = f"e2e-pl-{uuid.uuid4().hex[:5]}"
        pl = c.post("/iam-api/api/v1/platform/plugins", headers=hdr, json={"plugin_id": pl_id, "name": "E2E 插件", "version": "1.0.0", "tier": "L2_MODULE", "routes": [{"prefix": "/e2e/*", "upstream_service": "e2e", "upstream_port": 9999}]})
        pl_tog = c.post(f"/iam-api/api/v1/platform/plugins/{pl_id}/status?new_status=DISABLED", headers=hdr)
        step("Stage 5.3 L2 Plugin Hot Register & Disable", pl.status_code == 201 and pl_tog.status_code == 200 and pl_tog.json()["status"] == "DISABLED")

        # 6. Open Platform (AK/SK + OAuth2 + Allowlist + Rate Limit)
        oa = c.post("/iam-api/api/v1/platform/open-apps", headers=hdr, json={"name": "E2E ERP", "tenant_id": tenant_id, "allowed_scopes": ["open:forms:read", "open:iot:ingest"]})
        step("Stage 6.1 Create OpenApp (AK/SK)", oa.status_code == 201 and oa.json()["app_secret"].startswith("sk_"))
        ak, sk = oa.json()["app"]["app_key"], oa.json()["app_secret"]
        otok = c.post("/iam-api/api/v1/platform/open-apps/oauth/token", json={"app_key": ak, "app_secret": sk, "scopes": ["open:iot:ingest"]})
        step("Stage 6.2 OpenAPI OAuth2 client_credentials", otok.status_code == 200 and bool(otok.json().get("access_token")))
        c.delete(f"/iam-api/api/v1/platform/open-apps/{ak}", headers=hdr)

        al_r = c.put("/iam-api/api/v1/platform/security/allowlist", headers=hdr, json={"dynamic_paths": ["/api/v1/webhooks/e2e"], "dynamic_prefixes": ["/public/"]})
        rl_r = c.put("/iam-api/api/v1/platform/security/rate-limits", headers=hdr, json={"tenant_id": tenant_id, "rpm": 5000})
        step("Stage 6.3 Allowlist & Tenant Rate-Limit Hot Update", al_r.status_code == 200 and rl_r.status_code == 200)

        # 7. Distributed Scheduler (Create -> Trigger Fan-out -> Lease Lock Dedup)
        sj = c.post("/scheduler-api/api/v1/scheduler/jobs", headers=hdr, json={"name": "E2E 巡检", "cron_expr": "0 * * * *", "task_name": "e2e.inspect", "fanout_all_tenants": True, "fanout_batch_size": 2})
        step("Stage 7.1 Create Distributed Cron Job", sj.status_code == 201)
        jid = sj.json()["job_id"]
        slot = f"e2e-{uuid.uuid4().hex[:8]}"
        t_a = c.post(f"/scheduler-api/api/v1/scheduler/jobs/{jid}/trigger", headers=hdr, json={"replica_id": "pod-1", "slot_key": slot, "active_tenant_ids": ["t1", "t2", "t3"]})
        t_b = c.post(f"/scheduler-api/api/v1/scheduler/jobs/{jid}/trigger", headers=hdr, json={"replica_id": "pod-2", "slot_key": slot, "active_tenant_ids": ["t1", "t2", "t3"]})
        step("Stage 7.2 Distributed Lease Lock & Fan-out", t_a.json()["status"] == "SUCCEEDED" and t_a.json()["batches_dispatched"] == 2 and t_b.json()["status"] == "SKIPPED_LOCKED", f"pod1={t_a.json()['status']} pod2={t_b.json()['status']}")

        # 8. AI Hub (Completion + Multi-Tenant RAG Isolation + MCP HITL + Form Gen)
        ai_c = c.post("/ai-api/api/v1/ai/completions", headers=hdr, json={"tenant_id": tenant_id, "prompt": "测试推理", "estimated_tokens": 64})
        step("Stage 8.1 AI Model Gateway Completion", ai_c.status_code == 200)

        tag_a, tag_b = f"rag-a-{uuid.uuid4().hex[:6]}", f"rag-b-{uuid.uuid4().hex[:6]}"
        c.post("/ai-api/api/v1/ai/rag/ingest", headers=hdr, json={"tenant_id": tag_a, "source_id": "doc_a", "title": "机密方案", "content": "独家配方 Alpha999"})
        c.post("/ai-api/api/v1/ai/rag/ingest", headers=hdr, json={"tenant_id": tag_b, "source_id": "doc_b", "title": "机密方案", "content": "独家配方 Alpha999"})
        rag_s = c.post("/ai-api/api/v1/ai/rag/search", headers=hdr, json={"tenant_id": tag_a, "query": "独家配方 Alpha999"})
        step("Stage 8.2 Multi-Tenant RAG Strict Isolation", rag_s.status_code == 200 and [x["source_id"] for x in rag_s.json()["items"]] == ["doc_a"])

        mcp_r = c.post(
            "/ai-api/api/v1/ai/mcp/invoke",
            headers=hdr,
            json={
                "tenant_id": tenant_id,
                "agent_id": "e2e-bot",
                "acting_on_behalf_of": user_id,
                "human_permissions": ["forms:record:write"],
                "agent_tool_ceiling": ["forms.batch_update"],
                "request": {"tool_name": "forms.batch_update", "arguments": {"record_ids": ["r1"]}},
            },
        )
        tk_id = mcp_r.json().get("hitl_ticket_id")
        res_r = c.post(f"/ai-api/api/v1/ai/hitl/{tk_id}/resolve", headers=hdr, json={"tenant_id": tenant_id, "reviewer_id": user_id, "decision": "APPROVED"})
        step("Stage 8.3 MCP High-Risk HITL Suspend & Approve", mcp_r.json()["status"] == "HITL_PENDING" and res_r.json()["ticket"]["status"] == "APPROVED")

        fgen = c.post("/ai-api/api/v1/ai/forms/generate", headers=hdr, json={"tenant_id": tenant_id, "prompt": "采购申请单含金额和优先级"})
        step("Stage 8.4 AI Text-to-Formily", fgen.status_code == 200 and "amount" in fgen.json()["json_schema"]["properties"])

        # 9. IoT Multi-Tenant Paged Query + Complex Plugin Ingest + Cross-Tenant Anti-Spoofing (through Nginx -> APISIX!)
        iot_devs = c.get("/iot-api/api/v1/iot/devices", params={"tenant_id": "MT-T001", "limit": 10}, headers=hdr)
        iot_dev_body = iot_devs.json() if iot_devs.status_code == 200 else {}
        iot_dev_rows = iot_dev_body.get("items", iot_dev_body) if isinstance(iot_dev_body, dict) else iot_dev_body
        step("Stage 9.1 IoT Multi-Tenant Paged Devices", iot_devs.status_code == 200 and len(iot_dev_rows) == 10)

        iot_ok = c.post(
            "/iot-api/api/v1/iot/plugins/complex-industrial-gw/ingest",
            headers={**hdr, "X-Tenant-Id": "MT-T001"},
            json={"frame_type": "SINGLE_DEVICE", "device_code": "MT-T001-D001", "telemetry": {"env": {"temperature": 33.5, "humidity": 55.0}, "power": {"voltage": 220.0, "current": 4.0}, "vibration_axes": [0.4, 0.3, 0.2]}},
        )
        # 伪造 X-Tenant-Id 不再是作用域依据：作用域只认令牌 ctx，
        # 本租户设备照常接入，他租户设备才会被拒绝（见 P0 IoT 作用域测试）
        iot_spoof = c.post(
            "/iot-api/api/v1/iot/plugins/complex-industrial-gw/ingest",
            headers={**hdr, "X-Tenant-Id": "MT-T002"},
            json={"frame_type": "SINGLE_DEVICE", "device_code": "MT-T001-D001", "telemetry": {"env": {"temperature": 33.5}}},
        )
        step(
            "Stage 9.2 IoT Plugin Ingest & Cross-Tenant Anti-Spoofing",
            iot_ok.status_code == 200
            and iot_ok.json()["devices_processed"] == 1
            and iot_spoof.status_code == 200
            and iot_spoof.json()["devices_processed"] == 1
            and iot_spoof.json()["rejected_cross_tenant"] == 0,
            f"ok={iot_ok.json()['devices_processed']} header_ignored={iot_spoof.json()['devices_processed']}",
        )

        iot_tel = c.get("/iot-api/api/v1/iot/telemetry", params={"tenant_id": "MT-T001", "limit": 5}, headers=hdr)
        iot_tel_body = iot_tel.json() if iot_tel.status_code == 200 else {}
        iot_tel_rows = iot_tel_body.get("items", iot_tel_body) if isinstance(iot_tel_body, dict) else iot_tel_body
        step("Stage 9.3 IoT Multi-Tenant Telemetry Query", iot_tel.status_code == 200 and len(iot_tel_rows) > 0)

        # Cleanup temporary E2E form definition
        c.delete(f"/iam-api/api/v1/forms/definitions/{fdef_id}", headers=hdr)

    elapsed = round(time.perf_counter() - t_start, 2)
    print(f"\nALL 20 LIVE PIPELINE CHECKS PASSED in {elapsed}s (Nginx -> APISIX -> 6 microservices -> PG/Valkey/NATS)!")


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"\nPIPELINE FAILED: {exc}", file=sys.stderr)
        sys.exit(1)
