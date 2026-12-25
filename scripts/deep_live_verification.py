"""Deep live verification for remaining production gaps against the Docker stack."""

from __future__ import annotations

import json
import socket
import struct
import sys
import time
import uuid
from typing import Any

import httpx

WEB = "http://127.0.0.1:5173"
APISIX = "http://127.0.0.1:9080"
MQTT_HOST = "127.0.0.1"
MQTT_PORT = 1883

RESULTS: list[tuple[str, bool, str]] = []


def page_items(payload: Any) -> list[Any]:
    if isinstance(payload, dict) and isinstance(payload.get("items"), list):
        return payload["items"]
    if isinstance(payload, list):
        return payload
    return []


def record(name: str, ok: bool, detail: str = "") -> None:
    RESULTS.append((name, ok, detail))
    tag = "PASS" if ok else "FAIL"
    print(f"[{tag}] {name}" + (f" -> {detail}" if detail else ""))


def _mqtt_encode_len(length: int) -> bytes:
    out = bytearray()
    while True:
        byte = length % 128
        length //= 128
        if length > 0:
            byte |= 0x80
        out.append(byte)
        if length == 0:
            break
    return bytes(out)


def _mqtt_encode_str(s: str) -> bytes:
    b = s.encode("utf-8")
    return struct.pack("!H", len(b)) + b


def mqtt_publish(topic: str, payload: dict[str, Any]) -> None:
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    connect_body = _mqtt_encode_str("MQTT") + bytes([0x04, 0x02]) + struct.pack("!H", 30) + _mqtt_encode_str(
        f"deep-live-{uuid.uuid4().hex[:8]}"
    )
    connect = bytes([0x10]) + _mqtt_encode_len(len(connect_body)) + connect_body
    pub_body = _mqtt_encode_str(topic) + data
    publish = bytes([0x30]) + _mqtt_encode_len(len(pub_body)) + pub_body
    with socket.create_connection((MQTT_HOST, MQTT_PORT), timeout=5) as sock:
        sock.sendall(connect)
        ack = sock.recv(4)
        if len(ack) < 4 or ack[0] != 0x20 or ack[3] != 0x00:
            raise RuntimeError(f"MQTT CONNACK failed: {ack!r}")
        sock.sendall(publish)
        sock.sendall(bytes([0xE0, 0x00]))


def login(c: httpx.Client, username: str = "admin", password: str = "Admin@123456") -> dict[str, Any]:
    r = c.post("/iam-api/api/v1/auth/login", json={"username": username, "password": password})
    r.raise_for_status()
    return r.json()


def auth_hdr(tokens: dict[str, Any]) -> dict[str, str]:
    return {
        "Authorization": f"Bearer {tokens['access_token']}",
        "X-Tenant-Id": tokens["effective_tenant_id"],
        "X-Actor-Id": tokens["user_id"],
    }


def main() -> int:
    t0 = time.perf_counter()
    with httpx.Client(base_url=WEB, timeout=20.0, trust_env=False) as web, httpx.Client(
        base_url=APISIX, timeout=20.0, trust_env=False
    ) as gw:
        tokens = login(web)
        hdr = auth_hdr(tokens)
        tenant_id = tokens["effective_tenant_id"]
        user_id = tokens["user_id"]
        record("0.1 Admin login", True, f"tenant={tenant_id} user={user_id}")

        users = web.get("/iam-api/api/v1/users", headers=hdr)
        user_rows = users.json() if users.status_code == 200 else []
        other_users = [u for u in user_rows if u.get("id") != user_id]
        approver = other_users[0] if other_users else None
        record(
            "0.2 Directory users available for approval SoD",
            users.status_code == 200 and approver is not None,
            f"status={users.status_code} others={len(other_users)}",
        )
        approver_id = approver["id"] if approver else user_id

        # ------------------------------------------------------------------
        # 1. Console IAM form <-> workflow closed loop on PostgreSQL
        # ------------------------------------------------------------------
        suffix = uuid.uuid4().hex[:6]
        form_key = f"gap_form_{suffix}"
        wf_key = f"gap_wf_{suffix}"
        r_fdef = web.post(
            "/iam-api/api/v1/forms/definitions",
            headers=hdr,
            json={
                "tenant_id": tenant_id,
                "form_key": form_key,
                "title": "缺口验证表单",
                "category": "GENERAL",
                "json_schema": {
                    "type": "object",
                    "properties": {"item": {"type": "string", "title": "物品"}, "amount": {"type": "number"}},
                    "required": ["item"],
                },
                "ui_schema": {"layout": "vertical", "fields": {"item": {"component": "text", "colSpan": 12}}},
            },
        )
        record("1.1 Create IAM form definition", r_fdef.status_code in (200, 201), f"status={r_fdef.status_code} {r_fdef.text[:160]}")
        fdef_id = r_fdef.json().get("id") if r_fdef.status_code in (200, 201) else None
        r_fpub = web.post(f"/iam-api/api/v1/forms/definitions/{fdef_id}/publish", headers=hdr, json={}) if fdef_id else None
        record("1.2 Publish IAM form", bool(r_fpub) and r_fpub.status_code == 200, f"status={getattr(r_fpub, 'status_code', None)}")

        graph = {
            "nodes": [
                {"id": "start_1", "type": "start", "data": {"label": "发起", "nodeType": "start"}},
                {
                    "id": "approve_1",
                    "type": "approval",
                    "data": {
                        "label": "一级审批",
                        "nodeType": "approval",
                        "approvalMode": "OR_SIGN",
                        "assigneeType": "USER",
                        "assigneeIds": [approver_id],
                    },
                },
                {"id": "end_1", "type": "end", "data": {"label": "结束", "nodeType": "end"}},
            ],
            "edges": [
                {"id": "e1", "source": "start_1", "target": "approve_1"},
                {"id": "e2", "source": "approve_1", "target": "end_1"},
            ],
        }
        r_wfd = web.post(
            "/iam-api/api/v1/workflows/definitions",
            headers=hdr,
            json={"tenant_id": tenant_id, "wf_key": wf_key, "name": "缺口验证审批流", "form_key": form_key, "graph_dsl": graph},
        )
        record("1.3 Create IAM workflow definition", r_wfd.status_code in (200, 201), f"status={r_wfd.status_code} {r_wfd.text[:160]}")
        wf_id = r_wfd.json().get("id") if r_wfd.status_code in (200, 201) else None
        r_wpub = web.post(f"/iam-api/api/v1/workflows/definitions/{wf_id}/publish", headers=hdr, json={}) if wf_id else None
        record("1.4 Publish IAM workflow", bool(r_wpub) and r_wpub.status_code == 200, f"status={getattr(r_wpub, 'status_code', None)}")

        r_rec = web.post(
            "/iam-api/api/v1/forms/records",
            headers=hdr,
            json={
                "tenant_id": tenant_id,
                "form_key": form_key,
                "title": "闭环单据-通过",
                "reporter_id": user_id,
                "form_data": {"item": "传感器", "amount": 1200},
                "start_workflow": True,
            },
        )
        rec_ok = r_rec.status_code in (200, 201)
        rec = r_rec.json() if rec_ok else {}
        rec_id = rec.get("id")
        record("1.5 Submit IAM form record", rec_ok, f"status={r_rec.status_code} biz={rec.get('biz_status')} {r_rec.text[:160]}")

        auto_started = rec.get("biz_status") in {"IN_APPROVAL", "PENDING_APPROVAL"}
        r_todo_auto = web.get("/iam-api/api/v1/workflows/tasks/todo", headers=hdr, params={"assignee_id": approver_id})
        auto_todos = [
            t
            for t in (r_todo_auto.json() if r_todo_auto.status_code == 200 else [])
            if rec_id and (t.get("instance_id") or t.get("biz_id") == rec_id)
        ]
        record(
            "1.6 Form submit with start_workflow auto-creates approval todo",
            auto_started or bool(auto_todos),
            f"biz_status={rec.get('biz_status')} auto_todos={len(auto_todos)}",
        )

        inst = None
        if rec_id and rec.get("workflow_inst_id"):
            inst = {"id": rec.get("workflow_inst_id"), "status": "RUNNING"}
            record("1.7 Auto-start workflow on form record", True, f"instance={inst['id']}")
        elif rec_id and not auto_started:
            r_start = web.post(
                "/iam-api/api/v1/workflows/instances/start",
                headers=hdr,
                json={
                    "tenant_id": tenant_id,
                    "wf_key": wf_key,
                    "biz_type": "FORM_RECORD",
                    "biz_id": rec_id,
                    "title": "闭环单据-通过",
                    "initiator_id": user_id,
                    "variables": {"amount": 1200},
                },
            )
            inst = r_start.json() if r_start.status_code in (200, 201) else None
            record(
                "1.7 Manual start workflow on form record",
                r_start.status_code in (200, 201) and inst is not None and inst.get("status") == "RUNNING",
                f"status={r_start.status_code} {r_start.text[:180]}",
            )
        elif rec_id:
            record("1.7 Manual start workflow on form record", False, "workflow was not started")

        rec_after_start = web.get(f"/iam-api/api/v1/forms/records/{rec_id}", headers=hdr) if rec_id else None
        if rec_after_start is not None and rec_after_start.status_code == 200 and rec_after_start.json().get("workflow_inst_id"):
            inst = inst or {"id": rec_after_start.json()["workflow_inst_id"]}
        record(
            "1.8 Form biz_status becomes IN_APPROVAL after workflow start",
            bool(rec_after_start) and rec_after_start.status_code == 200 and rec_after_start.json().get("biz_status") == "IN_APPROVAL",
            f"biz={getattr(rec_after_start, 'json', lambda: {})() .get('biz_status') if rec_after_start else None}",
        )

        todo = web.get("/iam-api/api/v1/workflows/tasks/todo", headers=hdr, params={"assignee_id": approver_id})
        pending = []
        if todo.status_code == 200 and inst:
            pending = [t for t in todo.json() if t.get("instance_id") == inst.get("id") and t.get("status") == "PENDING"]
        elif todo.status_code == 200 and rec_id:
            pending = [t for t in todo.json() if t.get("status") == "PENDING"]
        record("1.9 Approver sees pending todo", bool(pending), f"todo_status={todo.status_code} pending={len(pending)}")

        if pending:
            task_id = pending[0]["id"]
            r_appr = web.post(
                f"/iam-api/api/v1/workflows/tasks/{task_id}/action",
                headers=hdr,
                json={"actor_id": approver_id, "action": "APPROVE", "comment": "同意"},
            )
            approved = r_appr.status_code == 200 and r_appr.json().get("status") == "APPROVED"
            record("1.10 Approve todo task", approved, f"status={r_appr.status_code} inst={r_appr.json().get('status') if r_appr.status_code==200 else r_appr.text[:160]}")
            rec_final = web.get(f"/iam-api/api/v1/forms/records/{rec_id}", headers=hdr)
            record(
                "1.11 Form biz_status becomes APPROVED after approval",
                rec_final.status_code == 200 and rec_final.json().get("biz_status") == "APPROVED",
                f"biz={rec_final.json().get('biz_status') if rec_final.status_code==200 else rec_final.text[:120]}",
            )
        else:
            record("1.10 Approve todo task", False, "no pending task")
            record("1.11 Form biz_status becomes APPROVED after approval", False, "skipped")

        # Reject path
        r_rec_rej = web.post(
            "/iam-api/api/v1/forms/records",
            headers=hdr,
            json={
                "tenant_id": tenant_id,
                "form_key": form_key,
                "title": "闭环单据-驳回",
                "reporter_id": user_id,
                "form_data": {"item": "阀门", "amount": 80},
            },
        )
        rec_rej_id = r_rec_rej.json().get("id") if r_rec_rej.status_code in (200, 201) else None
        r_start_rej = (
            web.post(
                "/iam-api/api/v1/workflows/instances/start",
                headers=hdr,
                json={
                    "tenant_id": tenant_id,
                    "wf_key": wf_key,
                    "biz_type": "FORM_RECORD",
                    "biz_id": rec_rej_id,
                    "title": "闭环单据-驳回",
                    "initiator_id": user_id,
                    "variables": {},
                },
            )
            if rec_rej_id
            else None
        )
        inst_rej = r_start_rej.json() if r_start_rej is not None and r_start_rej.status_code in (200, 201) else None
        todo_rej = web.get("/iam-api/api/v1/workflows/tasks/todo", headers=hdr, params={"assignee_id": approver_id})
        pending_rej = [
            t
            for t in (todo_rej.json() if todo_rej.status_code == 200 else [])
            if inst_rej and t.get("instance_id") == inst_rej.get("id")
        ]
        if pending_rej:
            r_rej = web.post(
                f"/iam-api/api/v1/workflows/tasks/{pending_rej[0]['id']}/action",
                headers=hdr,
                json={"actor_id": approver_id, "action": "REJECT", "comment": "资料不全"},
            )
            rec_rej = web.get(f"/iam-api/api/v1/forms/records/{rec_rej_id}", headers=hdr)
            record(
                "1.12 Reject path updates form biz_status to REJECTED",
                r_rej.status_code == 200
                and r_rej.json().get("status") == "REJECTED"
                and rec_rej.json().get("biz_status") == "REJECTED",
                f"inst={r_rej.json().get('status') if r_rej.status_code==200 else r_rej.text[:120]} biz={rec_rej.json().get('biz_status')}",
            )
        else:
            record("1.12 Reject path updates form biz_status to REJECTED", False, "no reject todo")

        # Transfer path
        r_rec_tr = web.post(
            "/iam-api/api/v1/forms/records",
            headers=hdr,
            json={
                "tenant_id": tenant_id,
                "form_key": form_key,
                "title": "闭环单据-转办",
                "reporter_id": user_id,
                "form_data": {"item": "电缆", "amount": 30},
            },
        )
        rec_tr_id = r_rec_tr.json().get("id") if r_rec_tr.status_code in (200, 201) else None
        r_start_tr = (
            web.post(
                "/iam-api/api/v1/workflows/instances/start",
                headers=hdr,
                json={
                    "tenant_id": tenant_id,
                    "wf_key": wf_key,
                    "biz_type": "FORM_RECORD",
                    "biz_id": rec_tr_id,
                    "title": "闭环单据-转办",
                    "initiator_id": user_id,
                    "variables": {},
                },
            )
            if rec_tr_id
            else None
        )
        inst_tr = r_start_tr.json() if r_start_tr is not None and r_start_tr.status_code in (200, 201) else None
        todo_tr = web.get("/iam-api/api/v1/workflows/tasks/todo", headers=hdr, params={"assignee_id": approver_id})
        pending_tr = [
            t
            for t in (todo_tr.json() if todo_tr.status_code == 200 else [])
            if inst_tr and t.get("instance_id") == inst_tr.get("id")
        ]
        if pending_tr:
            r_del = web.post(
                f"/iam-api/api/v1/workflows/tasks/{pending_tr[0]['id']}/action",
                headers=hdr,
                json={
                    "actor_id": approver_id,
                    "action": "DELEGATE",
                    "comment": "转办给发起人复核",
                    "delegate_to_user_id": user_id,
                },
            )
            todo_after = web.get("/iam-api/api/v1/workflows/tasks/todo", headers=hdr, params={"assignee_id": user_id})
            delegated = [
                t
                for t in (todo_after.json() if todo_after.status_code == 200 else [])
                if inst_tr and t.get("instance_id") == inst_tr.get("id") and t.get("assignee_id") == user_id
            ]
            record(
                "1.13 Delegate/transfer reassigns pending todo",
                r_del.status_code == 200 and bool(delegated),
                f"status={r_del.status_code} delegated={len(delegated)}",
            )
        else:
            record("1.13 Delegate/transfer reassigns pending todo", False, "no transfer todo")

        # ------------------------------------------------------------------
        # 2. v2 form/workflow engines via APISIX + dedicated DBs
        # ------------------------------------------------------------------
        v2_form_key = f"v2f_{suffix}"
        v2_wf_key = f"v2w_{suffix}"
        r_v2_nginx = web.get("/form-v2-api/healthz")
        nginx_is_json = "application/json" in (r_v2_nginx.headers.get("content-type") or "")
        record(
            "2.1 Nginx proxies /form-v2-api to form-service",
            r_v2_nginx.status_code == 200 and nginx_is_json and r_v2_nginx.json().get("service") == "form-service",
            f"status={r_v2_nginx.status_code} ctype={r_v2_nginx.headers.get('content-type')} body={r_v2_nginx.text[:80]!r}",
        )
        r_v2_wf_nginx = web.get("/workflow-v2-api/healthz")
        wf_nginx_json = "application/json" in (r_v2_wf_nginx.headers.get("content-type") or "")
        record(
            "2.2 Nginx proxies /workflow-v2-api to workflow-service",
            r_v2_wf_nginx.status_code == 200 and wf_nginx_json and r_v2_wf_nginx.json().get("service") == "workflow-service",
            f"status={r_v2_wf_nginx.status_code} ctype={r_v2_wf_nginx.headers.get('content-type')}",
        )

        r_v2_def = gw.post(
            "/form-v2-api/api/v1/forms/definitions",
            json={
                "tenant_id": tenant_id,
                "root_tenant_id": tokens["root_tenant_id"],
                "form_key": v2_form_key,
                "title": "v2 弹性槽位表单",
                "json_schema": {
                    "type": "object",
                    "properties": {
                        "dept": {"type": "string"},
                        "qty": {"type": "number"},
                        "price": {"type": "number"},
                        "total": {"type": "number"},
                    },
                    "required": ["dept", "qty", "price"],
                },
                "index_mapping": {"str_slots": {"str_1": "dept"}, "num_slots": {"num_1": "total"}, "dt_slots": {}},
                "formula_rules": {"total": "round(qty * price, 2)"},
            },
        )
        record("2.3 APISIX create v2 form definition on tian_form_db", r_v2_def.status_code == 201, f"status={r_v2_def.status_code} {r_v2_def.text[:180]}")

        r_v2_wf = gw.post(
            "/workflow-v2-api/api/v1/workflows/definitions",
            json={
                "tenant_id": tenant_id,
                "root_tenant_id": tokens["root_tenant_id"],
                "wf_key": v2_wf_key,
                "name": "v2 审批流",
                "form_key": v2_form_key,
                "graph_dsl": {
                    "nodes": [
                        {"id": "n_start", "type": "start", "data": {"label": "开始"}},
                        {
                            "id": "n_mgr",
                            "type": "approval",
                            "data": {"label": "经理审批", "assignees": [approver_id], "approval_mode": "OR_SIGN"},
                        },
                        {"id": "n_end", "type": "end", "data": {"label": "结束"}},
                    ],
                    "edges": [
                        {"source": "n_start", "target": "n_mgr"},
                        {"source": "n_mgr", "target": "n_end"},
                    ],
                },
            },
        )
        record("2.4 APISIX create v2 workflow definition on tian_workflow_db", r_v2_wf.status_code == 201, f"status={r_v2_wf.status_code} {r_v2_wf.text[:180]}")

        r_v2_rec = gw.post(
            "/form-v2-api/api/v1/forms/records",
            json={
                "tenant_id": tenant_id,
                "root_tenant_id": tokens["root_tenant_id"],
                "form_key": v2_form_key,
                "title": "v2 事件驱动单据",
                "reporter_id": user_id,
                "form_data": {"dept": "R&D", "qty": 2, "price": 125.0},
                "start_workflow": True,
                "wf_key": v2_wf_key,
            },
        )
        v2_rec = r_v2_rec.json() if r_v2_rec.status_code == 201 else {}
        record(
            "2.5 v2 form submit computes formula + slots",
            r_v2_rec.status_code == 201
            and v2_rec.get("form_data", {}).get("total") == 250.0
            and v2_rec.get("slots", {}).get("str_1") == "R&D"
            and v2_rec.get("slots", {}).get("num_1") == 250.0,
            f"status={r_v2_rec.status_code} {r_v2_rec.text[:200]}",
        )

        time.sleep(1.0)
        r_v2_todo = gw.get(
            "/workflow-v2-api/api/v1/workflows/tasks/todo",
            params={"tenant_id": tenant_id, "assignee_id": approver_id},
        )
        v2_todos = [
            t
            for t in (r_v2_todo.json() if r_v2_todo.status_code == 200 else [])
            if t.get("biz_id") == v2_rec.get("id")
        ]
        record(
            "2.6 v2 form submit event starts workflow todo across services",
            bool(v2_todos),
            f"todo_status={r_v2_todo.status_code} matched={len(v2_todos)} total={len(r_v2_todo.json()) if r_v2_todo.status_code==200 else 'n/a'}",
        )

        if v2_todos:
            r_v2_act = gw.post(
                f"/workflow-v2-api/api/v1/workflows/tasks/{v2_todos[0]['id']}/action",
                json={"tenant_id": tenant_id, "actor_id": approver_id, "action": "APPROVE", "comment": "v2 ok"},
            )
            time.sleep(0.8)
            r_v2_got = gw.get(
                f"/form-v2-api/api/v1/forms/records/{v2_rec.get('id')}",
                params={"tenant_id": tenant_id, "root_tenant_id": tokens["root_tenant_id"]},
            )
            record(
                "2.7 v2 approve writes form biz_status back via event",
                r_v2_act.status_code == 200
                and r_v2_got.status_code == 200
                and r_v2_got.json().get("biz_status") == "APPROVED",
                f"act={r_v2_act.status_code} rec={r_v2_got.status_code} biz={r_v2_got.json().get('biz_status') if r_v2_got.status_code==200 else r_v2_got.text[:120]}",
            )
        else:
            # Direct start fallback to still exercise v2 engines independently
            r_direct = gw.post(
                "/workflow-v2-api/api/v1/workflows/instances",
                json={
                    "tenant_id": tenant_id,
                    "root_tenant_id": tokens["root_tenant_id"],
                    "wf_key": v2_wf_key,
                    "biz_type": "FORM_RECORD",
                    "biz_id": v2_rec.get("id") or f"missing-{suffix}",
                    "title": "v2 直连发起",
                    "initiator_id": user_id,
                    "variables": {},
                },
            )
            record(
                "2.7 v2 approve writes form biz_status back via event",
                False,
                f"event path broken; direct start status={r_direct.status_code} {r_direct.text[:160]}",
            )

        r_v2_list = gw.get(
            "/form-v2-api/api/v1/forms/records",
            params={"tenant_id": tenant_id, "form_key": v2_form_key, "str_1": "R&D", "num_1_gte": 200},
        )
        record(
            "2.8 v2 elastic slot query on dedicated form DB",
            r_v2_list.status_code == 200 and r_v2_list.json().get("total", 0) >= 1,
            f"status={r_v2_list.status_code} {r_v2_list.text[:160]}",
        )

        # Console-style DSL against v2 engine (assigneeIds vs assignees)
        r_v2_console_dsl = gw.post(
            "/workflow-v2-api/api/v1/workflows/definitions",
            json={
                "tenant_id": tenant_id,
                "wf_key": f"v2c_{suffix}",
                "name": "console dsl",
                "graph_dsl": graph,
            },
        )
        r_v2_console_start = gw.post(
            "/workflow-v2-api/api/v1/workflows/instances",
            json={
                "tenant_id": tenant_id,
                "wf_key": f"v2c_{suffix}",
                "biz_type": "FORM_RECORD",
                "biz_id": f"console-{suffix}",
                "title": "console dsl start",
                "initiator_id": user_id,
                "variables": {},
            },
        )
        started_tasks = (r_v2_console_start.json() or {}).get("tasks") if r_v2_console_start.status_code in (200, 201) else []
        record(
            "2.9 v2 engine accepts console graph DSL assigneeIds",
            r_v2_console_dsl.status_code == 201 and bool(started_tasks),
            f"def={r_v2_console_dsl.status_code} start={r_v2_console_start.status_code} tasks={started_tasks} {r_v2_console_start.text[:160]}",
        )

        # ------------------------------------------------------------------
        # 3. Live MQTT broker pipeline
        # ------------------------------------------------------------------
        health = web.get("/iot-api/healthz")
        # nginx iot health may not exist; hit service directly as fallback
        if health.status_code != 200 or "mqtt_connected" not in (health.text or ""):
            health = httpx.get("http://127.0.0.1:8002/healthz", timeout=10.0, trust_env=False)
        mqtt_ok = health.status_code == 200 and health.json().get("mqtt_connected") is True
        record("3.1 IoT MQTT worker connected to Mosquitto", mqtt_ok, f"status={health.status_code} body={health.text[:160]}")

        devices = web.get("/iot-api/api/v1/iot/devices", headers={"Authorization": hdr["Authorization"]}, params={"tenant_id": "MT-T001", "limit": 20})
        device_rows = page_items(devices.json()) if devices.status_code == 200 else []
        mqtt_dev = next((d for d in device_rows if d.get("device_code")), None)
        record("3.2 Seeded IoT device available", mqtt_dev is not None, f"count={len(device_rows)}")
        console_like = web.get("/iot-api/api/v1/iot/devices", headers={"Authorization": hdr["Authorization"]}, params={"limit": 20})
        console_rows = page_items(console_like.json()) if console_like.status_code == 200 else []
        record(
            "3.2b Super-admin IoT list without platform tenant header returns devices",
            console_like.status_code == 200 and len(console_rows) > 0,
            f"count={len(console_rows) if console_like.status_code==200 else console_like.text[:80]}",
        )
        if mqtt_dev:
            marker = round(40 + (time.time() % 10), 2)
            topic = f"tian/{mqtt_dev['device_code']}/telemetry"
            try:
                mqtt_publish(topic, {"temperature": marker, "humidity": 61.5, "probe": suffix})
                published = True
                pub_detail = f"topic={topic} temperature={marker}"
            except Exception as exc:
                published = False
                pub_detail = str(exc)
            record("3.3 Host publishes MQTT payload to Mosquitto :1883", published, pub_detail)

            shadow_ok = False
            tel_ok = False
            last_shadow: dict[str, Any] = {}
            last_tel: list[Any] = []
            for _ in range(12):
                time.sleep(0.5)
                dlist = web.get(
                    "/iot-api/api/v1/iot/devices",
                    headers={"Authorization": hdr["Authorization"]},
                    params={"tenant_id": "MT-T001", "keyword": mqtt_dev["device_code"], "limit": 5},
                )
                rows = page_items(dlist.json()) if dlist.status_code == 200 else []
                match = next((d for d in rows if d.get("device_code") == mqtt_dev["device_code"]), None)
                last_shadow = {}
                if match and match.get("id"):
                    detail = web.get(
                        f"/iot-api/api/v1/iot/devices/{match['id']}",
                        headers={"Authorization": hdr["Authorization"]},
                    )
                    if detail.status_code == 200:
                        last_shadow = detail.json().get("shadow_reported") or {}
                if str(last_shadow.get("temperature")) == str(marker) or last_shadow.get("temperature") == marker:
                    shadow_ok = True
                tels = web.get(
                    "/iot-api/api/v1/iot/telemetry",
                    headers={"Authorization": hdr["Authorization"]},
                    params={"tenant_id": "MT-T001", "device_id": mqtt_dev["id"], "limit": 20},
                )
                last_tel = page_items(tels.json()) if tels.status_code == 200 else []
                if any(
                    t.get("metric_key") == "temperature" and str(t.get("metric_value")) == str(marker)
                    for t in last_tel
                ):
                    tel_ok = True
                if shadow_ok and tel_ok:
                    break
            record("3.4 MQTT telemetry persisted", tel_ok, f"marker={marker} sample={last_tel[:1]}")
            record("3.5 MQTT shadow_reported updated", shadow_ok, f"shadow={last_shadow}")
        else:
            record("3.3 Host publishes MQTT payload to Mosquitto :1883", False, "no device")
            record("3.4 MQTT telemetry persisted", False, "no device")
            record("3.5 MQTT shadow_reported updated", False, "no device")

        # ------------------------------------------------------------------
        # 4. RustFS upload/download + tenant switch + token refresh
        # ------------------------------------------------------------------
        cfgs = web.get("/iam-api/api/v1/storage-configs", headers=hdr)
        cfg_rows = cfgs.json() if cfgs.status_code == 200 else []
        rustfs_cfg = next((c for c in cfg_rows if str(c.get("provider_type", "")).upper() in {"RUSTFS", "MINIO", "S3"}), None)
        default_cfg = next((c for c in cfg_rows if c.get("is_default")), None)
        record(
            "4.1 RustFS storage config present and default",
            rustfs_cfg is not None and bool(default_cfg) and str(default_cfg.get("provider_type", "")).upper() in {"RUSTFS", "MINIO", "S3"},
            f"default={default_cfg.get('code') if default_cfg else None}/{default_cfg.get('provider_type') if default_cfg else None} rustfs={bool(rustfs_cfg)}",
        )

        blob = f"rustfs-live-{suffix}-{uuid.uuid4().hex}".encode("utf-8")
        files = {"file": (f"gap-{suffix}.txt", blob, "text/plain")}
        data = {"biz_type": "GENERAL", "tenant_id": tenant_id}
        r_up = web.post("/iam-api/api/v1/files/upload", headers=hdr, files=files, data=data)
        up = r_up.json() if r_up.status_code in (200, 201) else {}
        record(
            "4.2 Upload file through IAM to object storage",
            r_up.status_code in (200, 201) and up.get("id"),
            f"status={r_up.status_code} provider={up.get('provider_type')} {r_up.text[:180]}",
        )
        if up.get("id"):
            r_dl = web.get(f"/iam-api/api/v1/files/{up['id']}/content", headers=hdr)
            record(
                "4.3 Download uploaded bytes round-trip",
                r_dl.status_code == 200 and r_dl.content == blob and r_dl.headers.get("x-storage-provider", "").upper() in {"RUSTFS", "MINIO", "S3", "LOCAL"},
                f"status={r_dl.status_code} provider={r_dl.headers.get('x-storage-provider')} match={r_dl.content == blob}",
            )
            record(
                "4.4 Upload actually landed on RustFS/S3 rather than local disk",
                str(up.get("provider_type", "")).upper() in {"RUSTFS", "MINIO", "S3"}
                and r_dl.headers.get("x-storage-provider", "").upper() in {"RUSTFS", "MINIO", "S3"},
                f"upload_provider={up.get('provider_type')} download_provider={r_dl.headers.get('x-storage-provider')}",
            )
        else:
            record("4.3 Download uploaded bytes round-trip", False, "upload failed")
            record("4.4 Upload actually landed on RustFS/S3 rather than local disk", False, "upload failed")

        r_refresh = web.post("/iam-api/api/v1/auth/refresh", json={"refresh_token": tokens["refresh_token"]})
        refreshed = r_refresh.json() if r_refresh.status_code == 200 else {}
        record(
            "4.5 Refresh token issues a new access token",
            r_refresh.status_code == 200 and bool(refreshed.get("access_token")) and refreshed.get("access_token") != tokens["access_token"],
            f"status={r_refresh.status_code}",
        )
        if refreshed.get("access_token"):
            hdr = auth_hdr(refreshed)
            tokens = refreshed

        tenants = web.get("/iam-api/api/v1/auth/tenants", headers=hdr)
        tenant_rows = tenants.json() if tenants.status_code == 200 else []
        other_tenant = next((t for t in tenant_rows if t.get("tenant_id") != tokens["effective_tenant_id"]), None)
        record("4.6 Accessible tenant list for switch", other_tenant is not None, f"count={len(tenant_rows)}")
        if other_tenant:
            r_sw = web.post(
                "/iam-api/api/v1/auth/switch-tenant",
                headers=hdr,
                json={"target_tenant_id": other_tenant["tenant_id"]},
            )
            switched = r_sw.json() if r_sw.status_code == 200 else {}
            record(
                "4.7 Switch tenant issues token for target tenant",
                r_sw.status_code == 200 and switched.get("effective_tenant_id") == other_tenant["tenant_id"],
                f"status={r_sw.status_code} effective={switched.get('effective_tenant_id')} target={other_tenant['tenant_id']} {r_sw.text[:160]}",
            )
            if switched.get("access_token"):
                sw_hdr = auth_hdr(switched)
                menus = web.get("/iam-api/api/v1/menus/my-tree", headers=sw_hdr)
                record("4.8 Switched tenant token can load authorized menus", menus.status_code == 200, f"status={menus.status_code}")
        else:
            record("4.7 Switch tenant issues token for target tenant", False, "no alternate tenant")
            record("4.8 Switched tenant token can load authorized menus", False, "skipped")

        r_s3_nginx = web.get("/s3/")
        record(
            "4.9 Nginx proxies /s3 to RustFS",
            r_s3_nginx.status_code in {200, 403, 404} and "text/html" not in (r_s3_nginx.headers.get("content-type") or ""),
            f"status={r_s3_nginx.status_code} ctype={r_s3_nginx.headers.get('content-type')}",
        )

        # ------------------------------------------------------------------
        # 5. Frontend SPA shell
        # ------------------------------------------------------------------
        spa = web.get("/")
        record("5.1 Frontend SPA HTML", spa.status_code == 200 and "<html" in spa.text.lower(), f"status={spa.status_code}")
        hash_route = web.get("/#/forms")
        record("5.2 Hash route still serves SPA", hash_route.status_code == 200 and "<html" in hash_route.text.lower(), f"status={hash_route.status_code}")

    failed = [r for r in RESULTS if not r[1]]
    elapsed = round(time.perf_counter() - t0, 2)
    print(f"\n{len(RESULTS) - len(failed)}/{len(RESULTS)} checks passed in {elapsed}s")
    if failed:
        print("FAILED CHECKS:")
        for name, _, detail in failed:
            print(f"  - {name}: {detail}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
