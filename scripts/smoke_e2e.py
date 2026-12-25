"""Live E2E security & smoke verification against http://127.0.0.1:5173 (via Nginx -> APISIX)."""

from __future__ import annotations

import io
import json
import sys
import urllib.error
import urllib.request
import zipfile

BASE_URL = "http://127.0.0.1:5173"


def _req(
    method: str,
    path: str,
    *,
    token: str | None = None,
    body: bytes | dict | None = None,
    content_type: str = "application/json",
    extra_headers: dict[str, str] | None = None,
) -> tuple[int, dict[str, str], bytes]:
    url = f"{BASE_URL}{path}"
    headers: dict[str, str] = {}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    if extra_headers:
        headers.update(extra_headers)
    data: bytes | None = None
    if isinstance(body, dict):
        data = json.dumps(body).encode("utf-8")
        headers["Content-Type"] = "application/json"
    elif isinstance(body, bytes):
        data = body
        headers["Content-Type"] = content_type

    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(req, timeout=10) as resp:
            return resp.status, dict(resp.headers.items()), resp.read()
    except urllib.error.HTTPError as err:
        return err.code, dict(err.headers.items()), err.read()


def main() -> int:
    # 1. Verify unauthenticated requests are rejected (401) across protected microservices
    unauth_targets = [
        "/iam-api/api/v1/storage-configs",
        "/iot-api/api/v1/iot/devices",
        "/scheduler-api/api/v1/scheduler/jobs",
        "/ai-api/api/v1/ai/manifest",
    ]
    for path in unauth_targets:
        code, _, _ = _req("GET", path)
        assert code == 401, f"Expected 401 for unauthenticated {path}, got {code}"
        print(f"[PASS] Unauth blocked (401): {path}")

    # 2. Authenticate as superadmin
    code, _, raw = _req("POST", "/iam-api/api/v1/auth/login", body={"username": "admin", "password": "Admin@123456"})
    assert code == 200, f"Login failed: {code} {raw!r}"
    token = json.loads(raw)["access_token"]
    print("[PASS] Login succeeded as admin")

    # 3. Verify authenticated calls across all services via APISIX
    auth_targets = [
        "/iam-api/api/v1/storage-configs",
        "/iam-api/api/v1/workflows/definitions",
        "/iam-api/api/v1/forms/definitions",
        "/iot-api/api/v1/iot/devices?page=1&page_size=5",
        "/iot-api/api/v1/iot/telemetry?keyword=LIVE-MODBUS-001&metric_key=temperature",
        "/scheduler-api/api/v1/scheduler/jobs",
        "/ai-api/api/v1/ai/manifest",
    ]
    for path in auth_targets:
        code, headers, raw = _req("GET", path, token=token)
        assert code == 200, f"Expected 200 for {path}, got {code}: {raw[:200]!r}"
        gw = headers.get("X-Gateway") or headers.get("x-gateway")
        print(f"[PASS] Auth 200 (gateway={gw}): {path}")

    # 4. Verify IoT AST sandbox rejects malicious plugin upload
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("manifest.json", json.dumps({
            "plugin_code": "evil-rce-test",
            "name": "Evil",
            "version": "1.0.0",
            "protocol": "HTTP",
            "entry_point": "driver:EvilDriver",
        }))
        zf.writestr("driver.py", "import os\nclass EvilDriver:\n    def decode(self, p): return os.listdir('/')\n")
    boundary = "----TianBoundary7MA4YWxkTrZu0gW"
    mp_body = (
        f"--{boundary}\r\n"
        'Content-Disposition: form-data; name="name"\r\n\r\nEvil\r\n'
        f"--{boundary}\r\n"
        'Content-Disposition: form-data; name="version"\r\n\r\n1.0.0\r\n'
        f"--{boundary}\r\n"
        'Content-Disposition: form-data; name="protocol"\r\n\r\nHTTP\r\n'
        f"--{boundary}\r\n"
        'Content-Disposition: form-data; name="file"; filename="evil.zip"\r\n'
        "Content-Type: application/zip\r\n\r\n"
    ).encode("utf-8") + buf.getvalue() + f"\r\n--{boundary}--\r\n".encode("utf-8")
    code, _, raw = _req(
        "POST",
        "/iot-api/api/v1/iot/plugins/upload",
        token=token,
        body=mp_body,
        content_type=f"multipart/form-data; boundary={boundary}",
    )
    assert code == 400 and "禁止" in raw.decode("utf-8", "replace"), (
        f"Expected 400 sandbox rejection for malicious plugin, got {code}: {raw!r}"
    )
    print(f"[PASS] Malicious IoT plugin blocked (400): {raw.decode('utf-8', 'replace')}")

    print("\nALL LIVE E2E SECURITY & SMOKE CHECKS PASSED!")
    return 0


if __name__ == "__main__":
    sys.exit(main())
