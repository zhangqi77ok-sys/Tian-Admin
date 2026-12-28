"""Dynamic Storage Channel Config and Immutable File Upload/Download APIs."""

from __future__ import annotations

import hashlib
import hmac
import mimetypes
import re
import time
from datetime import UTC, datetime
from email import policy as email_policy
from email.parser import BytesParser
from typing import Any
from urllib.parse import quote
from uuid import uuid4

from fastapi import APIRouter, Depends, Query, Request, Response, status
from pydantic import BaseModel, Field
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from tian_auth_sdk.context import TenantContext
from tian_auth_sdk.token import decrypt_field, encrypt_field

from iam_service.api.deps import (
    IAMContainer,
    ensure_tenant_same_root,
    get_container,
    get_optional_actor_ctx,
    get_session,
    is_platform_superadmin,
    require_actor_ctx,
    require_platform_superadmin,
    service_auth_required,
)
from iam_service.exceptions import ConflictError, IAMError, NotFoundError
from iam_service.models.storage import StorageConfig, StoredFile
from iam_service.services.storage_service import (
    delete_object_bytes,
    get_object_bytes,
    put_object_bytes,
)

router = APIRouter(prefix="/api/v1", tags=["storage-files"])

ALLOWED_PROVIDERS = {"LOCAL", "RUSTFS", "MINIO", "S3", "ALIYUN_OSS", "TENCENT_COS"}
MAX_UPLOAD_BYTES = 20 * 1024 * 1024  # 20 MB


class StorageConfigCreate(BaseModel):
    code: str = Field(min_length=2, max_length=64)
    name: str = Field(min_length=1, max_length=128)
    provider_type: str = Field(default="LOCAL", max_length=32)
    endpoint: str | None = Field(default=None, max_length=512)
    region: str | None = Field(default=None, max_length=64)
    bucket: str | None = Field(default=None, max_length=128)
    base_prefix: str = Field(default="uploads", max_length=256)
    access_key: str | None = Field(default=None, max_length=256)
    secret_key: str | None = Field(default=None, max_length=512)
    custom_domain: str | None = Field(default=None, max_length=512)
    config_json: dict[str, Any] = Field(default_factory=dict)
    is_default: bool = False
    is_enabled: bool = True
    remark: str | None = None


class StorageConfigUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=128)
    provider_type: str | None = Field(default=None, max_length=32)
    endpoint: str | None = Field(default=None, max_length=512)
    region: str | None = Field(default=None, max_length=64)
    bucket: str | None = Field(default=None, max_length=128)
    base_prefix: str | None = Field(default=None, max_length=256)
    access_key: str | None = Field(default=None, max_length=256)
    secret_key: str | None = Field(default=None, max_length=512)
    custom_domain: str | None = Field(default=None, max_length=512)
    config_json: dict[str, Any] | None = None
    is_enabled: bool | None = None
    remark: str | None = None


class StorageConfigOut(BaseModel):
    id: str
    code: str
    name: str
    provider_type: str
    endpoint: str | None
    region: str | None
    bucket: str | None
    base_prefix: str
    access_key: str | None
    has_secret_key: bool
    custom_domain: str | None
    config_json: dict[str, Any]
    is_default: bool
    is_enabled: bool
    remark: str | None
    file_count: int = 0
    created_at: datetime
    updated_at: datetime


class StoredFileOut(BaseModel):
    id: str
    tenant_id: str | None
    root_tenant_id: str | None
    storage_config_id: str
    storage_config_name: str
    provider_type: str
    bucket: str | None
    object_key: str
    biz_type: str
    biz_id: str | None
    original_name: str
    content_type: str
    size_bytes: int
    sha256: str
    uploaded_by: str | None
    url: str
    created_at: datetime


def _cfg_to_out(cfg: StorageConfig, file_count: int = 0) -> StorageConfigOut:
    return StorageConfigOut(
        id=cfg.id,
        code=cfg.code,
        name=cfg.name,
        provider_type=cfg.provider_type,
        endpoint=cfg.endpoint,
        region=cfg.region,
        bucket=cfg.bucket,
        base_prefix=cfg.base_prefix,
        access_key=cfg.access_key,
        has_secret_key=bool(cfg.secret_key_enc),
        custom_domain=cfg.custom_domain,
        config_json=cfg.config_json or {},
        is_default=cfg.is_default,
        is_enabled=cfg.is_enabled,
        remark=cfg.remark,
        file_count=file_count,
        created_at=cfg.created_at,
        updated_at=cfg.updated_at,
    )


# 文件预览走 <img src> 无法带 Authorization，改用短期 HMAC 签名 URL：
# 签名绑定 file_id 与过期时间，密钥为内部上下文密钥，默认 1 小时有效。
_FILE_URL_TTL_SECONDS = 3600


def _sign_file_url(secret: str, file_id: str) -> str:
    exp = int(time.time()) + _FILE_URL_TTL_SECONDS
    sig = hmac.new(
        secret.encode("utf-8"), f"file:{file_id}:{exp}".encode(), hashlib.sha256
    ).hexdigest()
    return f"/iam-api/api/v1/files/{file_id}/content?exp={exp}&token={sig}"


def _verify_file_token(secret: str, file_id: str, exp: int | None, token: str | None) -> bool:
    if not token or exp is None or exp < int(time.time()):
        return False
    expected = hmac.new(
        secret.encode("utf-8"), f"file:{file_id}:{exp}".encode(), hashlib.sha256
    ).hexdigest()
    return hmac.compare_digest(expected, token)


def _file_to_out(f: StoredFile, cfg_name: str = "", *, secret: str = "") -> StoredFileOut:
    return StoredFileOut(
        id=f.id,
        tenant_id=f.tenant_id,
        root_tenant_id=f.root_tenant_id,
        storage_config_id=f.storage_config_id,
        storage_config_name=cfg_name or f.provider_type,
        provider_type=f.provider_type,
        bucket=f.bucket,
        object_key=f.object_key,
        biz_type=f.biz_type,
        biz_id=f.biz_id,
        original_name=f.original_name,
        content_type=f.content_type,
        size_bytes=f.size_bytes,
        sha256=f.sha256,
        uploaded_by=f.uploaded_by,
        url=_sign_file_url(secret, f.id) if secret else f"/iam-api/api/v1/files/{f.id}/content",
        created_at=f.created_at,
    )


def _safe_filename(name: str) -> str:
    base = name.rsplit("/", 1)[-1].rsplit("\\", 1)[-1].strip() or "file"
    return re.sub(r"[^a-zA-Z0-9._\-\u4e00-\u9fa5]+", "_", base)[:120]


@router.get("/storage-configs", response_model=list[StorageConfigOut])
async def list_storage_configs(
    _ctx: TenantContext = Depends(require_platform_superadmin),
    session: AsyncSession = Depends(get_session),
) -> list[StorageConfigOut]:
    cfgs = list(
        (
            await session.execute(
                select(StorageConfig).order_by(
                    StorageConfig.is_default.desc(), StorageConfig.created_at.asc()
                )
            )
        )
        .scalars()
        .all()
    )
    cnt_rows = (
        await session.execute(
            select(StoredFile.storage_config_id, func.count(StoredFile.id)).group_by(
                StoredFile.storage_config_id
            )
        )
    ).all()
    counts = {cid: int(cnt) for cid, cnt in cnt_rows}
    return [_cfg_to_out(c, counts.get(c.id, 0)) for c in cfgs]


@router.post("/storage-configs", response_model=StorageConfigOut, status_code=status.HTTP_201_CREATED)
async def create_storage_config(
    payload: StorageConfigCreate,
    _ctx: TenantContext = Depends(require_platform_superadmin),
    session: AsyncSession = Depends(get_session),
    container: IAMContainer = Depends(get_container),
) -> StorageConfigOut:
    provider = payload.provider_type.upper()
    if provider not in ALLOWED_PROVIDERS:
        raise IAMError(f"不支持的存储渠道: {provider}", code="INVALID_PROVIDER", status_code=400)
    existing = (
        await session.execute(select(StorageConfig).where(StorageConfig.code == payload.code))
    ).scalar_one_or_none()
    if existing is not None:
        raise ConflictError(f"存储渠道编码「{payload.code}」已存在")

    if payload.is_default:
        await session.execute(update(StorageConfig).values(is_default=False))

    cfg = StorageConfig(
        code=payload.code.strip(),
        name=payload.name.strip(),
        provider_type=provider,
        endpoint=payload.endpoint,
        region=payload.region,
        bucket=payload.bucket,
        base_prefix=(payload.base_prefix or "uploads").strip("/"),
        access_key=payload.access_key,
        secret_key_enc=(
            encrypt_field(payload.secret_key, container.settings.get_encryption_key_bytes())
            if payload.secret_key
            else None
        ),
        custom_domain=payload.custom_domain,
        config_json=payload.config_json,
        is_default=payload.is_default,
        is_enabled=payload.is_enabled,
        remark=payload.remark,
    )
    session.add(cfg)
    await session.flush()
    return _cfg_to_out(cfg, 0)


@router.put("/storage-configs/{config_id}", response_model=StorageConfigOut)
async def update_storage_config(
    config_id: str,
    payload: StorageConfigUpdate,
    _ctx: TenantContext = Depends(require_platform_superadmin),
    session: AsyncSession = Depends(get_session),
    container: IAMContainer = Depends(get_container),
) -> StorageConfigOut:
    cfg = await session.get(StorageConfig, config_id)
    if cfg is None:
        raise NotFoundError("存储渠道不存在")
    if payload.provider_type is not None:
        provider = payload.provider_type.upper()
        if provider not in ALLOWED_PROVIDERS:
            raise IAMError(f"不支持的存储渠道: {provider}", code="INVALID_PROVIDER", status_code=400)
        cfg.provider_type = provider
    if payload.name is not None:
        cfg.name = payload.name.strip()
    if payload.endpoint is not None:
        cfg.endpoint = payload.endpoint
    if payload.region is not None:
        cfg.region = payload.region
    if payload.bucket is not None:
        cfg.bucket = payload.bucket
    if payload.base_prefix is not None:
        cfg.base_prefix = payload.base_prefix.strip("/")
    if payload.access_key is not None:
        cfg.access_key = payload.access_key
    if payload.secret_key:
        cfg.secret_key_enc = encrypt_field(
            payload.secret_key, container.settings.get_encryption_key_bytes()
        )
    if payload.custom_domain is not None:
        cfg.custom_domain = payload.custom_domain
    if payload.config_json is not None:
        cfg.config_json = payload.config_json
    if payload.is_enabled is not None:
        cfg.is_enabled = payload.is_enabled
    if payload.remark is not None:
        cfg.remark = payload.remark
    await session.flush()
    cnt = (
        await session.execute(
            select(func.count(StoredFile.id)).where(StoredFile.storage_config_id == cfg.id)
        )
    ).scalar_one()
    return _cfg_to_out(cfg, int(cnt))


@router.post("/storage-configs/{config_id}/set-default", response_model=StorageConfigOut)
async def set_default_storage_config(
    config_id: str,
    _ctx: TenantContext = Depends(require_platform_superadmin),
    session: AsyncSession = Depends(get_session),
) -> StorageConfigOut:
    cfg = await session.get(StorageConfig, config_id)
    if cfg is None:
        raise NotFoundError("存储渠道不存在")
    if not cfg.is_enabled:
        raise IAMError("已停用的渠道不能设为默认上传渠道", code="STORAGE_DISABLED", status_code=400)
    await session.execute(update(StorageConfig).values(is_default=False))
    cfg.is_default = True
    await session.flush()
    cnt = (
        await session.execute(
            select(func.count(StoredFile.id)).where(StoredFile.storage_config_id == cfg.id)
        )
    ).scalar_one()
    return _cfg_to_out(cfg, int(cnt))


@router.delete("/storage-configs/{config_id}")
async def delete_storage_config(
    config_id: str,
    _ctx: TenantContext = Depends(require_platform_superadmin),
    session: AsyncSession = Depends(get_session),
) -> dict[str, Any]:
    cfg = await session.get(StorageConfig, config_id)
    if cfg is None:
        raise NotFoundError("存储渠道不存在")
    if cfg.is_default:
        raise ConflictError("默认上传渠道不可删除，请先切换默认渠道")
    cnt = int(
        (
            await session.execute(
                select(func.count(StoredFile.id)).where(StoredFile.storage_config_id == cfg.id)
            )
        ).scalar_one()
    )
    if cnt > 0:
        raise ConflictError(
            f"该渠道下仍关联 {cnt} 个历史文件，为保护历史数据展示，禁止物理删除（可停用新上传）"
        )
    await session.delete(cfg)
    await session.flush()
    return {"deleted": True, "id": config_id}


def _parse_multipart(
    content_type_header: str, body: bytes
) -> tuple[dict[str, str], tuple[str, str, bytes] | None]:
    """Zero-dependency stdlib multipart/form-data parser."""
    raw = (
        f"Content-Type: {content_type_header}\r\nMIME-Version: 1.0\r\n\r\n".encode("latin-1")
        + body
    )
    msg = BytesParser(policy=email_policy.default).parsebytes(raw)
    fields: dict[str, str] = {}
    file_part: tuple[str, str, bytes] | None = None
    if msg.is_multipart():
        for part in msg.iter_parts():
            name = part.get_param("name", header="content-disposition")
            if not name:
                continue
            filename = part.get_filename()
            payload = part.get_payload(decode=True) or b""
            if filename is not None and name == "file":
                ctype = part.get_content_type() or "application/octet-stream"
                file_part = (filename, ctype, payload)
            else:
                fields[str(name)] = payload.decode("utf-8", errors="replace")
    return fields, file_part


@router.post("/files/upload", response_model=StoredFileOut, status_code=status.HTTP_201_CREATED)
async def upload_file(
    request: Request,
    ctx: TenantContext = Depends(require_actor_ctx),
    session: AsyncSession = Depends(get_session),
    container: IAMContainer = Depends(get_container),
) -> StoredFileOut:
    ct_header = request.headers.get("content-type", "")
    if "multipart/form-data" not in ct_header.lower():
        raise IAMError("请使用 multipart/form-data 上传文件", code="INVALID_CONTENT_TYPE", status_code=400)
    raw_body = await request.body()
    fields, file_part = _parse_multipart(ct_header, raw_body)
    if file_part is None:
        raise IAMError("未检测到上传文件字段 file", code="MISSING_FILE", status_code=400)
    orig_filename_raw, uploaded_ctype, data = file_part
    biz_type = fields.get("biz_type") or "GENERAL"
    biz_id = fields.get("biz_id") or None
    tenant_id = fields.get("tenant_id") or None

    if tenant_id:
        await ensure_tenant_same_root(
            container, session, ctx, tenant_id, detail="禁止为其他集团上传文件"
        )
    cfg = (
        await session.execute(
            select(StorageConfig)
            .where(StorageConfig.is_default.is_(True), StorageConfig.is_enabled.is_(True))
            .limit(1)
        )
    ).scalar_one_or_none()
    if cfg is None:
        cfg = (
            await session.execute(
                select(StorageConfig)
                .where(StorageConfig.is_enabled.is_(True))
                .order_by(StorageConfig.created_at.asc())
                .limit(1)
            )
        ).scalar_one_or_none()
    if cfg is None:
        raise IAMError("未配置可用的上传存储渠道", code="NO_STORAGE_CONFIG", status_code=400)

    if not data:
        raise IAMError("上传文件不能为空", code="EMPTY_FILE", status_code=400)
    if len(data) > MAX_UPLOAD_BYTES:
        raise IAMError("文件大小超过 20MB 限制", code="FILE_TOO_LARGE", status_code=400)

    orig_name = _safe_filename(orig_filename_raw or "upload.bin")
    guessed_type, _ = mimetypes.guess_type(orig_name)
    content_type = uploaded_ctype or guessed_type or "application/octet-stream"
    date_part = datetime.now(UTC).strftime("%Y/%m/%d")
    prefix = (cfg.base_prefix or "uploads").strip("/")
    object_key = f"{prefix}/{biz_type.lower()}/{date_part}/{uuid4().hex}_{orig_name}"

    secret_key = (
        decrypt_field(cfg.secret_key_enc, container.settings.get_encryption_key_bytes())
        if cfg.secret_key_enc
        else None
    )
    await put_object_bytes(cfg, secret_key, object_key, data, content_type)

    rec = StoredFile(
        tenant_id=tenant_id or ctx.effective_tenant_id,
        root_tenant_id=ctx.root_tenant_id,
        storage_config_id=cfg.id,
        provider_type=cfg.provider_type,
        bucket=cfg.bucket,
        object_key=object_key,
        biz_type=biz_type.upper(),
        biz_id=biz_id or None,
        original_name=orig_filename_raw or orig_name,
        content_type=content_type,
        size_bytes=len(data),
        sha256=hashlib.sha256(data).hexdigest(),
        uploaded_by=ctx.user_id,
    )
    session.add(rec)
    await session.flush()
    return _file_to_out(rec, cfg.name, secret=container.settings.internal_context_secret)


@router.get("/files", response_model=list[StoredFileOut])
async def list_files(
    biz_type: str | None = Query(default=None),
    biz_id: str | None = Query(default=None),
    storage_config_id: str | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=500),
    ctx: TenantContext = Depends(require_actor_ctx),
    session: AsyncSession = Depends(get_session),
    container: IAMContainer = Depends(get_container),
) -> list[StoredFileOut]:
    stmt = select(StoredFile).order_by(StoredFile.created_at.desc()).limit(limit)
    if not is_platform_superadmin(ctx):
        stmt = stmt.where(StoredFile.root_tenant_id == ctx.root_tenant_id)
    if biz_type:
        stmt = stmt.where(StoredFile.biz_type == biz_type.upper())
    if biz_id:
        stmt = stmt.where(StoredFile.biz_id == biz_id)
    if storage_config_id:
        stmt = stmt.where(StoredFile.storage_config_id == storage_config_id)
    rows = list((await session.execute(stmt)).scalars().all())
    cfg_names = {
        cid: name
        for cid, name in (
            await session.execute(select(StorageConfig.id, StorageConfig.name))
        ).all()
    }
    return [
        _file_to_out(
            f,
            cfg_names.get(f.storage_config_id, f.provider_type),
            secret=container.settings.internal_context_secret,
        )
        for f in rows
    ]


@router.get("/files/{file_id}/content")
async def download_file_content(
    file_id: str,
    exp: int | None = Query(default=None),
    token: str | None = Query(default=None),
    ctx: TenantContext | None = Depends(get_optional_actor_ctx),
    session: AsyncSession = Depends(get_session),
    container: IAMContainer = Depends(get_container),
) -> Response:
    """按原始存储渠道回源文件字节；须持短期签名 URL 或本集团登录态。"""
    rec = await session.get(StoredFile, file_id)
    if rec is None:
        raise NotFoundError("文件不存在")
    signed = _verify_file_token(
        container.settings.internal_context_secret, file_id, exp, token
    )
    if not signed:
        if ctx is None:
            if service_auth_required():
                raise IAMError(
                    "文件下载须持签名 URL 或登录态",
                    code="FILE_AUTH_REQUIRED",
                    status_code=401,
                )
        elif not is_platform_superadmin(ctx) and rec.root_tenant_id != ctx.root_tenant_id:
            raise IAMError(
                "无权下载其他集团的文件", code="CROSS_TENANT_FORBIDDEN", status_code=403
            )
    cfg = await session.get(StorageConfig, rec.storage_config_id)
    if cfg is None:
        raise IAMError("文件关联的历史存储渠道已丢失", code="STORAGE_CONFIG_MISSING", status_code=500)

    secret_key = (
        decrypt_field(cfg.secret_key_enc, container.settings.get_encryption_key_bytes())
        if cfg.secret_key_enc
        else None
    )
    content = await get_object_bytes(cfg, secret_key, rec.object_key)
    encoded_name = quote(rec.original_name)
    return Response(
        content=content,
        media_type=rec.content_type,
        headers={
            "Content-Disposition": f"inline; filename*=UTF-8''{encoded_name}",
            "Cache-Control": "private, max-age=3600",
            "X-Storage-Provider": cfg.provider_type,
            "X-Storage-Config": cfg.code,
        },
    )


@router.delete("/files/{file_id}")
async def delete_file(
    file_id: str,
    ctx: TenantContext = Depends(require_actor_ctx),
    session: AsyncSession = Depends(get_session),
    container: IAMContainer = Depends(get_container),
) -> dict[str, Any]:
    rec = await session.get(StoredFile, file_id)
    if rec is None:
        raise NotFoundError("文件不存在")
    if not is_platform_superadmin(ctx) and rec.root_tenant_id and rec.root_tenant_id != ctx.root_tenant_id:
        raise IAMError("无权删除其他租户的文件", code="CROSS_TENANT_FORBIDDEN", status_code=403)
    cfg = await session.get(StorageConfig, rec.storage_config_id)
    if cfg is not None:
        secret_key = (
            decrypt_field(cfg.secret_key_enc, container.settings.get_encryption_key_bytes())
            if cfg.secret_key_enc
            else None
        )
        try:
            await delete_object_bytes(cfg, secret_key, rec.object_key)
        except Exception:
            pass
    await session.delete(rec)
    await session.flush()
    return {"deleted": True, "id": file_id}
