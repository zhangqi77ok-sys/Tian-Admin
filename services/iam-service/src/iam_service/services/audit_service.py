"""Append-only tamper-evident SHA-256 hash-chain audit logging service."""

from __future__ import annotations

import hashlib
import json
from datetime import datetime
from typing import Any

from sqlalchemy import desc, select
from sqlalchemy.ext.asyncio import AsyncSession
from tian_auth_sdk.telemetry import get_current_trace_id

from iam_service.models.audit import AuditLog
from iam_service.schemas.audit import AuditChainVerifyResponse
from iam_service.security import ensure_utc, utc_now

GENESIS_HASH = "0" * 64


def compute_audit_entry_hash(
    *,
    prev_hash: str,
    seq_no: int,
    tenant_id: str,
    root_tenant_id: str,
    actor_id: str,
    actor_type: str,
    action: str,
    resource_type: str,
    resource_id: str,
    is_cross_tenant: bool,
    target_tenant_id: str | None,
    trace_id: str | None,
    before_snapshot: dict[str, Any] | None,
    after_snapshot: dict[str, Any] | None,
    created_at: datetime,
) -> str:
    """Compute canonical SHA-256 digest over all immutable audit log fields + prev_hash."""
    created_iso = ensure_utc(created_at).isoformat()  # type: ignore[union-attr]
    canonical_payload = {
        "prev_hash": prev_hash,
        "seq_no": seq_no,
        "tenant_id": tenant_id,
        "root_tenant_id": root_tenant_id,
        "actor_id": actor_id,
        "actor_type": actor_type,
        "action": action,
        "resource_type": resource_type,
        "resource_id": resource_id,
        "is_cross_tenant": bool(is_cross_tenant),
        "target_tenant_id": target_tenant_id,
        "trace_id": trace_id,
        "before_snapshot": before_snapshot,
        "after_snapshot": after_snapshot,
        "created_at": created_iso,
    }
    encoded = json.dumps(
        canonical_payload,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        default=str,
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


class AuditService:
    """Append-only audit log writer and hash-chain integrity verifier."""

    async def append_log(
        self,
        session: AsyncSession,
        *,
        tenant_id: str,
        root_tenant_id: str,
        actor_id: str,
        action: str,
        resource_type: str,
        resource_id: str,
        actor_type: str = "HUMAN",
        is_cross_tenant: bool = False,
        target_tenant_id: str | None = None,
        trace_id: str | None = None,
        before_snapshot: dict[str, Any] | None = None,
        after_snapshot: dict[str, Any] | None = None,
    ) -> AuditLog:
        """Append a new tamper-evident audit record chained to the previous entry for tenant_id."""
        stmt = (
            select(AuditLog)
            .where(AuditLog.tenant_id == tenant_id)
            .order_by(desc(AuditLog.seq_no))
            .limit(1)
        )
        result = await session.execute(stmt)
        last_entry = result.scalar_one_or_none()

        seq_no = (last_entry.seq_no + 1) if last_entry is not None else 1
        prev_hash = last_entry.entry_hash if last_entry is not None else GENESIS_HASH
        resolved_trace_id = trace_id or get_current_trace_id()
        now = utc_now()

        entry_hash = compute_audit_entry_hash(
            prev_hash=prev_hash,
            seq_no=seq_no,
            tenant_id=tenant_id,
            root_tenant_id=root_tenant_id,
            actor_id=actor_id,
            actor_type=actor_type,
            action=action,
            resource_type=resource_type,
            resource_id=resource_id,
            is_cross_tenant=is_cross_tenant,
            target_tenant_id=target_tenant_id,
            trace_id=resolved_trace_id,
            before_snapshot=before_snapshot,
            after_snapshot=after_snapshot,
            created_at=now,
        )

        entry = AuditLog(
            seq_no=seq_no,
            tenant_id=tenant_id,
            root_tenant_id=root_tenant_id,
            actor_id=actor_id,
            actor_type=actor_type,
            action=action,
            resource_type=resource_type,
            resource_id=resource_id,
            is_cross_tenant=is_cross_tenant,
            target_tenant_id=target_tenant_id,
            trace_id=resolved_trace_id,
            before_snapshot=before_snapshot,
            after_snapshot=after_snapshot,
            prev_hash=prev_hash,
            entry_hash=entry_hash,
            created_at=now,
        )
        session.add(entry)
        await session.flush()
        return entry

    async def list_logs(
        self,
        session: AsyncSession,
        tenant_id: str,
        *,
        limit: int = 100,
        offset: int = 0,
    ) -> list[AuditLog]:
        """List audit logs for a tenant ordered by sequence number."""
        stmt = (
            select(AuditLog)
            .where(AuditLog.tenant_id == tenant_id)
            .order_by(AuditLog.seq_no.asc())
            .offset(offset)
            .limit(limit)
        )
        result = await session.execute(stmt)
        return list(result.scalars().all())

    async def list_logs_by_trace(
        self,
        session: AsyncSession,
        trace_id: str,
    ) -> list[AuditLog]:
        """List all audit log entries correlated with a distributed trace_id."""
        stmt = (
            select(AuditLog)
            .where(AuditLog.trace_id == trace_id)
            .order_by(AuditLog.created_at.asc(), AuditLog.seq_no.asc())
        )
        result = await session.execute(stmt)
        return list(result.scalars().all())

    async def verify_audit_chain(
        self,
        session: AsyncSession,
        tenant_id: str,
    ) -> AuditChainVerifyResponse:
        """Verify the complete SHA-256 hash chain for a tenant to detect any tampering or deletion."""
        stmt = (
            select(AuditLog)
            .where(AuditLog.tenant_id == tenant_id)
            .order_by(AuditLog.seq_no.asc())
        )
        result = await session.execute(stmt)
        entries = list(result.scalars().all())

        expected_prev = GENESIS_HASH
        expected_seq = 1
        for entry in entries:
            if entry.seq_no != expected_seq:
                return AuditChainVerifyResponse(
                    tenant_id=tenant_id,
                    valid=False,
                    checked_entries=expected_seq - 1,
                    broken_at_seq=entry.seq_no,
                    broken_entry_id=entry.id,
                    detail=(
                        f"Sequence gap detected: expected seq_no={expected_seq}, "
                        f"found seq_no={entry.seq_no}"
                    ),
                )
            if entry.prev_hash != expected_prev:
                return AuditChainVerifyResponse(
                    tenant_id=tenant_id,
                    valid=False,
                    checked_entries=expected_seq - 1,
                    broken_at_seq=entry.seq_no,
                    broken_entry_id=entry.id,
                    detail=(
                        f"prev_hash mismatch at seq_no={entry.seq_no}: "
                        f"expected {expected_prev}, got {entry.prev_hash}"
                    ),
                )
            recomputed = compute_audit_entry_hash(
                prev_hash=entry.prev_hash,
                seq_no=entry.seq_no,
                tenant_id=entry.tenant_id,
                root_tenant_id=entry.root_tenant_id,
                actor_id=entry.actor_id,
                actor_type=entry.actor_type,
                action=entry.action,
                resource_type=entry.resource_type,
                resource_id=entry.resource_id,
                is_cross_tenant=entry.is_cross_tenant,
                target_tenant_id=entry.target_tenant_id,
                trace_id=entry.trace_id,
                before_snapshot=entry.before_snapshot,
                after_snapshot=entry.after_snapshot,
                created_at=entry.created_at,
            )
            if recomputed != entry.entry_hash:
                return AuditChainVerifyResponse(
                    tenant_id=tenant_id,
                    valid=False,
                    checked_entries=expected_seq - 1,
                    broken_at_seq=entry.seq_no,
                    broken_entry_id=entry.id,
                    detail=(
                        f"Tampering detected at seq_no={entry.seq_no}: "
                        f"recomputed hash {recomputed} != stored {entry.entry_hash}"
                    ),
                )
            expected_prev = entry.entry_hash
            expected_seq += 1

        return AuditChainVerifyResponse(
            tenant_id=tenant_id,
            valid=True,
            checked_entries=len(entries),
            detail=f"Audit hash chain verified ({len(entries)} entries intact).",
        )
