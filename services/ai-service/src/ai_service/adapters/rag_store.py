"""知识库存储与检索适配器（实现 RetrieverPlugin Protocol）。

支持三种工业级分片策略：
1. `paragraph`：按空行段落自然切分；
2. `fixed`：按固定字符长度 + 重叠窗口（chunk_size / chunk_overlap）切分；
3. `parent_child`：父子分片（用小块 child 做高精度检索，命中后自动返回完整 parent 上下文给模型）。

强制执行 `root_tenant_id + dept + role` 三重隔离过滤。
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


def _split_fixed(text: str, size: int, overlap: int) -> list[str]:
    clean = text.strip()
    if not clean:
        return []
    safe_size = max(80, size)
    safe_overlap = max(0, min(overlap, safe_size // 2))
    step = max(1, safe_size - safe_overlap)
    out: list[str] = []
    pos = 0
    while pos < len(clean):
        piece = clean[pos : pos + safe_size].strip()
        if piece:
            out.append(piece)
        pos += step
    return out


def build_chunks(
    content: str,
    *,
    strategy: str = "paragraph",
    chunk_size: int = 500,
    chunk_overlap: int = 80,
) -> list[tuple[str, str | None]]:
    """返回 [(用于检索的 child 内容, 回填模型的 parent 内容或 None)]。"""
    text = content.strip()
    if not text:
        return []

    if strategy == "fixed":
        return [(part, None) for part in _split_fixed(text, chunk_size, chunk_overlap)]

    if strategy == "parent_child":
        # 父块约 2x chunk_size，子块为细粒度切片；命中子块时返回所属父块完整语义
        parents = _split_fixed(text, max(400, chunk_size * 2), max(40, chunk_overlap))
        pairs: list[tuple[str, str | None]] = []
        child_size = max(120, min(300, chunk_size // 2 or 200))
        for parent in parents:
            children = _split_fixed(parent, child_size, min(40, child_size // 4))
            for ch in children:
                pairs.append((ch, parent))
        return pairs

    # 默认按空行段落自然切分
    raw_parts = [p.strip() for p in text.split("\n\n") if p.strip()]
    return [(p, None) for p in (raw_parts or [text])]


@dataclass
class StoredChunk:
    doc_id: str
    root_tenant_id: str
    tenant_id: str
    title: str
    content: str
    parent_content: str | None = None
    allowed_dept_ids: frozenset[str] = field(default_factory=frozenset)
    allowed_roles: frozenset[str] = field(default_factory=frozenset)
    metadata: dict[str, Any] = field(default_factory=dict)
    embedding: list[float] = field(default_factory=list)


class ScopedInMemoryRetriever:
    """多租户强隔离知识库检索适配器（支持段落 / 固定窗口 / 父子分片 + 标签分类）。"""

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
        chunk_strategy: str = "paragraph",
        chunk_size: int = 500,
        chunk_overlap: int = 80,
        tags: list[str] | None = None,
        allowed_dept_ids: list[str] | None = None,
        allowed_roles: list[str] | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> int:
        pairs = build_chunks(
            content,
            strategy=chunk_strategy,
            chunk_size=chunk_size,
            chunk_overlap=chunk_overlap,
        )
        meta = dict(metadata or {})
        meta["chunk_strategy"] = chunk_strategy
        meta["chunk_size"] = chunk_size
        meta["chunk_overlap"] = chunk_overlap
        meta["tags"] = [t.strip() for t in (tags or []) if t.strip()]

        for child_text, parent_text in pairs:
            self._chunks.append(
                StoredChunk(
                    doc_id=doc_id,
                    root_tenant_id=root_tenant_id,
                    tenant_id=tenant_id,
                    title=title,
                    content=child_text,
                    parent_content=parent_text,
                    allowed_dept_ids=frozenset(allowed_dept_ids or ()),
                    allowed_roles=frozenset(allowed_roles or ()),
                    metadata=meta,
                    embedding=_simple_embed(f"{title} {' '.join(meta['tags'])} {child_text}"),
                )
            )
        return len(pairs)

    async def search(
        self,
        *,
        query: str,
        ctx: ToolExecContext,
        top_k: int = 5,
    ) -> list[RagSnippet]:
        """强制按 root_tenant_id + 部门 + 角色预过滤；父子分片命中后去重返回父块原文。"""
        q_vec = _simple_embed(query)
        q_low = query.strip().lower()
        user_depts = set(ctx.dept_ids)
        user_roles = set(ctx.roles)

        scored: list[tuple[float, StoredChunk]] = []
        for ch in self._chunks:
            if ch.root_tenant_id != ctx.root_tenant_id:
                continue
            if ch.allowed_dept_ids and not (user_depts & ch.allowed_dept_ids):
                continue
            if ch.allowed_roles and not (user_roles & ch.allowed_roles):
                continue
            sim = _cosine(q_vec, ch.embedding)
            haystack = (ch.title + " " + " ".join(ch.metadata.get("tags") or []) + " " + ch.content).lower()
            if q_low and q_low in haystack:
                sim += 0.35
            scored.append((sim, ch))

        scored.sort(key=lambda item: item[0], reverse=True)
        seen_parents: set[tuple[str, str]] = set()
        results: list[RagSnippet] = []
        for score, ch in scored:
            effective_text = ch.parent_content or ch.content
            dedup_key = (ch.doc_id, effective_text[:120])
            if dedup_key in seen_parents:
                continue
            seen_parents.add(dedup_key)
            results.append(
                RagSnippet(
                    doc_id=ch.doc_id,
                    title=ch.title,
                    content=effective_text,
                    score=round(score, 4),
                    metadata=ch.metadata,
                )
            )
            if len(results) >= top_k:
                break
        return results

    def list_documents(self, root_tenant_id: str) -> list[dict[str, Any]]:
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
                    "chunk_strategy": str(ch.metadata.get("chunk_strategy") or "paragraph"),
                    "tags": list(ch.metadata.get("tags") or []),
                    "chunk_count": 1,
                    "allowed_dept_ids": sorted(ch.allowed_dept_ids),
                    "allowed_roles": sorted(ch.allowed_roles),
                }
            else:
                entry["chunk_count"] += 1
        return list(grouped.values())

    def delete_document(self, doc_id: str, root_tenant_id: str) -> int:
        before = len(self._chunks)
        self._chunks = [
            ch for ch in self._chunks if not (ch.doc_id == doc_id and ch.root_tenant_id == root_tenant_id)
        ]
        return before - len(self._chunks)
