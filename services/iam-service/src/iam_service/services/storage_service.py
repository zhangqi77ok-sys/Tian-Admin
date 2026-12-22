"""Multi-provider storage adapter (LOCAL + S3-compatible SigV4 for MINIO/S3/OSS/COS)."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import os
import urllib.error
import urllib.request
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import quote, urlsplit

from iam_service.exceptions import IAMError
from iam_service.models.storage import StorageConfig

DEFAULT_LOCAL_ROOT = Path(os.getenv("IAM_UPLOAD_DIR", "/app/data/uploads")).resolve()
S3_PROVIDERS = {"RUSTFS", "MINIO", "S3", "ALIYUN_OSS", "TENCENT_COS"}


def _safe_local_path(config: StorageConfig, object_key: str) -> Path:
    root_cfg = (config.config_json or {}).get("local_root")
    root = Path(str(root_cfg)).resolve() if root_cfg else DEFAULT_LOCAL_ROOT
    root.mkdir(parents=True, exist_ok=True)
    rel = object_key.lstrip("/").replace("\\", "/")
    target = (root / rel).resolve()
    if root not in target.parents and target != root:
        raise IAMError("非法的存储对象路径", code="INVALID_OBJECT_KEY", status_code=400)
    return target


def _sign_s3_request(
    *,
    method: str,
    url: str,
    access_key: str,
    secret_key: str,
    region: str,
    payload_hash: str,
    content_type: str | None = None,
) -> dict[str, str]:
    """Build AWS Signature V4 headers (compatible with MinIO, S3, Aliyun OSS, Tencent COS)."""
    parsed = urlsplit(url)
    host = parsed.netloc
    canonical_uri = quote(parsed.path or "/", safe="/-_.~")
    now = datetime.now(UTC)
    amz_date = now.strftime("%Y%m%dT%H%M%SZ")
    date_stamp = now.strftime("%Y%m%d")

    headers: dict[str, str] = {
        "host": host,
        "x-amz-content-sha256": payload_hash,
        "x-amz-date": amz_date,
    }
    if content_type:
        headers["content-type"] = content_type

    sorted_keys = sorted(headers.keys())
    canonical_headers = "".join(f"{k}:{headers[k].strip()}\n" for k in sorted_keys)
    signed_headers = ";".join(sorted_keys)
    canonical_request = "\n".join(
        [method.upper(), canonical_uri, parsed.query, canonical_headers, signed_headers, payload_hash]
    )

    credential_scope = f"{date_stamp}/{region}/s3/aws4_request"
    string_to_sign = "\n".join(
        [
            "AWS4-HMAC-SHA256",
            amz_date,
            credential_scope,
            hashlib.sha256(canonical_request.encode("utf-8")).hexdigest(),
        ]
    )

    def _hmac(key: bytes, msg: str) -> bytes:
        return hmac.new(key, msg.encode("utf-8"), hashlib.sha256).digest()

    k_date = _hmac(f"AWS4{secret_key}".encode(), date_stamp)
    k_region = _hmac(k_date, region)
    k_service = _hmac(k_region, "s3")
    k_signing = _hmac(k_service, "aws4_request")
    signature = hmac.new(k_signing, string_to_sign.encode("utf-8"), hashlib.sha256).hexdigest()

    out = {
        "x-amz-date": amz_date,
        "x-amz-content-sha256": payload_hash,
        "Authorization": (
            f"AWS4-HMAC-SHA256 Credential={access_key}/{credential_scope}, "
            f"SignedHeaders={signed_headers}, Signature={signature}"
        ),
    }
    if content_type:
        out["Content-Type"] = content_type
    return out


def _build_s3_url(config: StorageConfig, object_key: str) -> str:
    endpoint = (config.endpoint or "").rstrip("/")
    bucket = (config.bucket or "").strip("/")
    if not endpoint or not bucket:
        raise IAMError(
            "对象存储渠道缺少 endpoint 或 bucket 配置",
            code="STORAGE_CONFIG_INCOMPLETE",
            status_code=400,
        )
    key = object_key.lstrip("/")
    path_style = bool(
        (config.config_json or {}).get(
            "path_style", config.provider_type in {"MINIO", "RUSTFS"}
        )
    )
    if path_style:
        return f"{endpoint}/{bucket}/{key}"
    parsed = urlsplit(endpoint)
    scheme = parsed.scheme or "https"
    return f"{scheme}://{bucket}.{parsed.netloc}/{key}"


def _http_request_sync(
    method: str,
    url: str,
    headers: dict[str, str],
    data: bytes | None = None,
    timeout: float = 30.0,
) -> tuple[int, bytes]:
    req = urllib.request.Request(url=url, data=data, headers=headers, method=method)
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(req, timeout=timeout) as resp:
            return int(resp.status), resp.read()
    except urllib.error.HTTPError as exc:
        return int(exc.code), exc.read()


async def _ensure_s3_bucket(config: StorageConfig, secret_key: str) -> None:
    if not config.access_key or not config.endpoint or not config.bucket:
        return
    endpoint = config.endpoint.rstrip("/")
    bucket = config.bucket.strip("/")
    path_style = bool(
        (config.config_json or {}).get(
            "path_style", config.provider_type in {"MINIO", "RUSTFS"}
        )
    )
    if not path_style:
        return
    url = f"{endpoint}/{bucket}"
    headers = _sign_s3_request(
        method="PUT",
        url=url,
        access_key=config.access_key,
        secret_key=secret_key,
        region=config.region or "us-east-1",
        payload_hash=hashlib.sha256(b"").hexdigest(),
    )
    try:
        await asyncio.to_thread(_http_request_sync, "PUT", url, headers, b"", 10.0)
    except Exception:
        pass


async def put_object_bytes(
    config: StorageConfig,
    secret_key: str | None,
    object_key: str,
    data: bytes,
    content_type: str,
) -> None:
    if config.provider_type == "LOCAL":
        path = _safe_local_path(config, object_key)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return

    if config.provider_type in S3_PROVIDERS:
        if not config.access_key or not secret_key:
            raise IAMError(
                "对象存储渠道缺少 AccessKey / SecretKey",
                code="STORAGE_CONFIG_INCOMPLETE",
                status_code=400,
            )
        url = _build_s3_url(config, object_key)
        payload_hash = hashlib.sha256(data).hexdigest()
        headers = _sign_s3_request(
            method="PUT",
            url=url,
            access_key=config.access_key,
            secret_key=secret_key,
            region=config.region or "us-east-1",
            payload_hash=payload_hash,
            content_type=content_type,
        )
        status_code, _ = await asyncio.to_thread(_http_request_sync, "PUT", url, headers, data, 30.0)
        if status_code == 404:
            # Auto-create bucket on first upload for self-hosted RustFS / MinIO
            await _ensure_s3_bucket(config, secret_key)
            headers = _sign_s3_request(
                method="PUT",
                url=url,
                access_key=config.access_key,
                secret_key=secret_key,
                region=config.region or "us-east-1",
                payload_hash=payload_hash,
                content_type=content_type,
            )
            status_code, _ = await asyncio.to_thread(_http_request_sync, "PUT", url, headers, data, 30.0)
        if status_code >= 300:
            raise IAMError(
                f"上传至 {config.provider_type} 失败 (HTTP {status_code})",
                code="STORAGE_UPLOAD_FAILED",
                status_code=502,
            )
        return

    raise IAMError(
        f"不支持的存储渠道类型: {config.provider_type}",
        code="UNSUPPORTED_STORAGE_PROVIDER",
        status_code=400,
    )


async def get_object_bytes(
    config: StorageConfig,
    secret_key: str | None,
    object_key: str,
) -> bytes:
    if config.provider_type == "LOCAL":
        path = _safe_local_path(config, object_key)
        if not path.is_file():
            raise IAMError("文件实体不存在", code="FILE_NOT_FOUND", status_code=404)
        return path.read_bytes()

    if config.provider_type in S3_PROVIDERS:
        if not config.access_key or not secret_key:
            raise IAMError(
                "原存储渠道缺少访问密钥，无法读取历史文件",
                code="STORAGE_CONFIG_INCOMPLETE",
                status_code=500,
            )
        url = _build_s3_url(config, object_key)
        payload_hash = hashlib.sha256(b"").hexdigest()
        headers = _sign_s3_request(
            method="GET",
            url=url,
            access_key=config.access_key,
            secret_key=secret_key,
            region=config.region or "us-east-1",
            payload_hash=payload_hash,
        )
        status_code, body = await asyncio.to_thread(_http_request_sync, "GET", url, headers, None, 30.0)
        if status_code == 404:
            raise IAMError("远端历史文件不存在", code="FILE_NOT_FOUND", status_code=404)
        if status_code >= 300:
            raise IAMError(
                f"从 {config.provider_type} 读取文件失败 (HTTP {status_code})",
                code="STORAGE_READ_FAILED",
                status_code=502,
            )
        return body

    raise IAMError(
        f"不支持的存储渠道类型: {config.provider_type}",
        code="UNSUPPORTED_STORAGE_PROVIDER",
        status_code=400,
    )


async def delete_object_bytes(
    config: StorageConfig,
    secret_key: str | None,
    object_key: str,
) -> None:
    if config.provider_type == "LOCAL":
        path = _safe_local_path(config, object_key)
        if path.is_file():
            path.unlink(missing_ok=True)
        return

    if config.provider_type in S3_PROVIDERS and config.access_key and secret_key:
        url = _build_s3_url(config, object_key)
        payload_hash = hashlib.sha256(b"").hexdigest()
        headers = _sign_s3_request(
            method="DELETE",
            url=url,
            access_key=config.access_key,
            secret_key=secret_key,
            region=config.region or "us-east-1",
            payload_hash=payload_hash,
        )
        await asyncio.to_thread(_http_request_sync, "DELETE", url, headers, None, 15.0)
