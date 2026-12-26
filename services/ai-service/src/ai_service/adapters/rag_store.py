"""知识库存储与检索适配器（实现 RetrieverPlugin Protocol）。

当前提供轻量零依赖实现，强制执行 `root_tenant_id + dept + role` 三重隔离过滤。
后续切换到 PGVector / Milvus / Qdrant 时，只需新增一个同类适配器并在 registry 替换即可，
`context_rag.py` 与 `pipeline.py` 一行代码不用改。
"""

from __future__ import annotations

import hashlib
import math
from dataclasses import dataclass, field
from typing import Any

from ai_service.core.contracts import RagSnippet, ToolExecContext


def _simple_embed(text: str, dims: int = 32) -> list[float]:
    vec = [0.0] * dims
    tokens = [t.strip().lower() for t in text.replace("\n", " ").split() if t.strip()]
    if not tokens:
        return vec
    for tok in tokens:
        digest = hashlib.blake2b(tok.encode("utf-8"), digest_size=8).digest()
        for i in range(0, 8, 2):
            idx = digest[i] % dims
            sign = 1.0 if digest[i + 1] % 2 == 0 else -1.0
            vec[idx] += sign
    norm = math.sqrt(sum(v * v for v in vec)) or 1.0
    return [v / norm for v in vec]


def _cosine(a: list[float], b: list[float]) -> float:
    return sum(x * y for x, y in zip(a, b, strict=False))


@dataclass
class StoredChunk:
    doc_id: str
    root_tenant_id: str
    tenant_id: str
    title: str
    content: str
    allowed_dept_ids: frozenset[str] = field(default_factory=frozenset)
    allowed_roles: frozenset[str] = field(default_factory=frozenset)
    metadata: dict[str, Any] = field(default_factory=dict)
    embedding: list[float] = field(default_factory=list)


class ScopedInMemoryRetriever:
    """多租户强隔离知识库检索适配器。"""

    id = "scoped-rag"

    def __init__(self) -> None:
        self._chunks: list[StoredChunk] = []

    def add_document(
        self,
        *,
        doc_id: str,
        root_tenant_id: str,
        tenant_id: str,
        title: str,
        content: str,
        allowed_dept_ids: list[str] | None = None,
        allowed_roles: list[str] | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> int:
        """按段落切片入库，返回生成的片段数量。"""
        raw_parts = [p.strip() for p in content.split("\n\n") if p.strip()]
        if not raw_parts:
            raw_parts = [content.strip()]
        for part in raw_parts:
            self._chunks.append(
                StoredChunk(
                    doc_id=doc_id,
                    root_tenant_id=root_tenant_id,
                    tenant_id=tenant_id,
                    title=title,
                    content=part,
                    allowed_dept_ids=frozenset(allowed_dept_ids or ()),
                    allowed_roles=frozenset(allowed_roles or ()),
                    metadata=dict(metadata or {}),
                    embedding=_simple_embed(f"{title} {part}"),
                )
            )
        return len(raw_parts)

    async def search(
        self,
        *,
        query: str,
        ctx: ToolExecContext,
        top_k: int = 5,
    ) -> list[RagSnippet]:
        """强制按 root_tenant_id + 部门 + 角色预过滤，绝不泄露跨租户知识。"""
        q_vec = _simple_embed(query)
        user_depts = set(ctx.dept_ids)
        user_roles = set(ctx.roles)

        scored: list[tuple[float, StoredChunk]] = []
        for ch in self._chunks:
            # 第一道红线：严格集团/租户隔离
            if ch.root_tenant_id != ctx.root_tenant_id:
                continue
            # 第二道红线：若文档限定了部门/角色，用户必须至少命中其一
            if ch.allowed_dept_ids and not (user_depts & ch.allowed_dept_ids):
                continue
            if ch.allowed_roles and not (user_roles & ch.allowed_roles):
                continue
            sim = _cosine(q_vec, ch.embedding)
            # 关键词字面命中加权，提升中文短词召回体验
            if query.strip() and query.strip().lower() in (ch.title + ch.content).lower():
                sim += 0.35
            scored.append((sim, ch))

        scored.sort(key=lambda item: item[0], reverse=True)
        return [
            RagSnippet(
                doc_id=ch.doc_id,
                title=ch.title,
                content=ch.content,
                score=round(score, 4),
                metadata=ch.metadata,
            )
            for score, ch in scored[:top_k]
        ]

    def list_documents(self, root_tenant_id: str) -> list[dict[str, Any]]:
        """列出当前集团可见的知识库文档摘要（严防跨租户查看）。"""
        grouped: dict[str, dict[str, Any]] = {}
        for ch in self._chunks:
            if ch.root_tenant_id != root_tenant_id:
                continue
            entry = grouped.get(ch.doc_id)
            if entry is None:
                grouped[ch.doc_id] = {
                    "doc_id": ch.doc_id,
                    "title": ch.title,
                    "category": str(ch.metadata.get("category") or "GENERAL"),
                    "chunk_count": 1,
                    "allowed_dept_ids": sorted(ch.allowed_dept_ids),
                    "allowed_roles": sorted(ch.allowed_roles),
                }
            else:
                entry["chunk_count"] += 1
        return list(grouped.values())

    def delete_document(self, doc_id: str, root_tenant_id: str) -> int:
        """删除指定文档的所有切片（仅允许删除本集团文档）。"""
        before = len(self._chunks)
        self._chunks = [
            ch for ch in self._chunks if not (ch.doc_id == doc_id and ch.root_tenant_id == root_tenant_id)
        ]
        return before - len(self._chunks)
