"""知识库存储与混合检索适配器（实现 RetrieverPlugin Protocol）。

检索管线：
1. 三重强隔离预过滤：`root_tenant_id + dept + role`（绝不先检索再过滤，杜绝跨租户侧信道泄露）；
2. 双路粗召回：
   - 语义向量路（Semantic）：优先调用可插拔 `EmbeddingPlugin`（如 OpenAI/BGE/Qwen Embeddings），
     未配置外部 Embedding 时自动降级为基于中英文混合 n-gram 分词的归一化哈希向量；
   - 词法关键词路（Keyword）：标准 Okapi BM25（通过 `core.retrieval.bm25_scores`）；
3. RRF 倒数排名融合（`hybrid` 模式）：消除向量余弦分与 BM25 分数的量纲差异；
4. 重排阶段（Rerank）：调用可插拔 `RerankerPlugin`（默认 `LexicalReranker`，生产可替换为 BGE-Reranker/Cohere）；
5. 父子分片回填去重：命中细粒度 `child` 切片后自动返回所属完整 `parent` 上下文，并附带透明的 `score_breakdown`。

支持三种分片策略：`paragraph` / `fixed` / `parent_child`。
"""

from __future__ import annotations

import hashlib
import math
from dataclasses import dataclass, field
from typing import Any

from ai_service.core.contracts import RagSnippet, ToolExecContext
from ai_service.core.protocols import EmbeddingPlugin, RerankerPlugin
from ai_service.core.retrieval import (
    LexicalReranker,
    bm25_scores,
    reciprocal_rank_fusion,
    tokenize_mixed,
)


def _hashed_embed(text: str, dims: int = 64) -> list[float]:
    """基于中英文混合分词（含中文 bigram）的局部敏感哈希向量，零外部依赖。"""
    vec = [0.0] * dims
    tokens = tokenize_mixed(text)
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
    if not a or not b:
        return 0.0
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
        parents = _split_fixed(text, max(400, chunk_size * 2), max(40, chunk_overlap))
        pairs: list[tuple[str, str | None]] = []
        child_size = max(120, min(300, chunk_size // 2 or 200))
        for parent in parents:
            children = _split_fixed(parent, child_size, min(40, child_size // 4))
            for ch in children:
                pairs.append((ch, parent))
        return pairs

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
    """多租户强隔离混合检索适配器（语义向量 + BM25 + RRF 融合 + 可插拔重排）。"""

    id = "scoped-rag"

    def __init__(
        self,
        *,
        embedder: EmbeddingPlugin | None = None,
        reranker: RerankerPlugin | None = None,
    ) -> None:
        self._chunks: list[StoredChunk] = []
        self._embedder = embedder
        self._reranker: RerankerPlugin = reranker or LexicalReranker()

    def set_embedder(self, embedder: EmbeddingPlugin | None) -> None:
        self._embedder = embedder

    def set_reranker(self, reranker: RerankerPlugin | None) -> None:
        self._reranker = reranker or LexicalReranker()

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
            embed_input = f"{title} {' '.join(meta['tags'])} {child_text}"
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
                    embedding=_hashed_embed(embed_input),
                )
            )
        return len(pairs)

    async def _embed_query(self, query: str) -> list[float]:
        if self._embedder is not None:
            try:
                vecs = await self._embedder.embed([query])
                if vecs and vecs[0]:
                    return vecs[0]
            except Exception:
                # 外部 Embedding 故障时平滑降级至本地混合 n-gram 向量，保证检索不断流
                pass
        return _hashed_embed(query)

    async def search(
        self,
        *,
        query: str,
        ctx: ToolExecContext,
        top_k: int = 5,
        mode: str = "hybrid",
        use_rerank: bool = True,
        vector_weight: float = 0.55,
        keyword_weight: float = 0.45,
        candidate_multiplier: int = 4,
    ) -> list[RagSnippet]:
        """执行强隔离混合检索：预过滤 → 向量/BM25 双路召回 → RRF 融合 → 重排 → 父子去重。"""
        user_depts = set(ctx.dept_ids)
        user_roles = set(ctx.roles)
        is_super = "*" in ctx.permissions  # 平台超管快照含 *，不受部门/角色限制

        # 1. 强隔离预过滤（root_tenant_id + 部门 + 角色）
        candidates: list[StoredChunk] = []
        for ch in self._chunks:
            if ch.root_tenant_id != ctx.root_tenant_id:
                continue
            if not is_super and ch.allowed_dept_ids and not (
                user_depts & ch.allowed_dept_ids
            ):
                continue
            if not is_super and ch.allowed_roles and not (
                user_roles & ch.allowed_roles
            ):
                continue
            candidates.append(ch)

        if not candidates:
            return []

        norm_mode = (mode or "hybrid").lower()
        q_vec = await self._embed_query(query)
        haystacks = [
            f"{ch.title} {' '.join(ch.metadata.get('tags') or [])} {ch.content}"
            for ch in candidates
        ]

        # 2. 双路粗召回
        vec_scores = [max(0.0, _cosine(q_vec, ch.embedding)) for ch in candidates]
        lex_scores = bm25_scores(query, haystacks)

        # 3. 按模式打分 / RRF 融合
        recall_k = max(top_k * candidate_multiplier, 15)
        if norm_mode == "semantic":
            base_map = {i: s for i, s in enumerate(vec_scores) if s > 0}
            rrf_map: dict[int, float] = {}
        elif norm_mode == "keyword":
            base_map = {i: s for i, s in enumerate(lex_scores) if s > 0}
            rrf_map = {}
        else:
            vec_rank = sorted(enumerate(vec_scores), key=lambda x: x[1], reverse=True)[:recall_k]
            lex_rank = sorted(enumerate(lex_scores), key=lambda x: x[1], reverse=True)[:recall_k]
            rrf_map = reciprocal_rank_fusion(
                [vec_rank, lex_rank],
                k=60,
                weights=[vector_weight, keyword_weight],
            )
            base_map = rrf_map

        # 若查询无命中词，退回全部语义分避免空结果
        if not base_map:
            ranked_indices = sorted(range(len(candidates)), key=lambda i: vec_scores[i], reverse=True)[:recall_k]
        else:
            ranked_indices = sorted(base_map.keys(), key=lambda i: base_map[i], reverse=True)[:recall_k]

        # 4. 组装候选并执行父子去重（保留最高分 child 对应的 parent）
        seen_parents: set[tuple[str, str]] = set()
        merged: list[RagSnippet] = []
        for idx in ranked_indices:
            ch = candidates[idx]
            effective_text = ch.parent_content or ch.content
            dedup_key = (ch.doc_id, effective_text[:120])
            if dedup_key in seen_parents:
                continue
            seen_parents.add(dedup_key)
            raw_score = float(base_map.get(idx, vec_scores[idx]))
            merged.append(
                RagSnippet(
                    doc_id=ch.doc_id,
                    title=ch.title,
                    content=effective_text,
                    score=round(raw_score, 4),
                    metadata={**ch.metadata, "retrieval_mode": norm_mode},
                    score_breakdown={
                        "vector_score": round(float(vec_scores[idx]), 4),
                        "bm25_score": round(float(lex_scores[idx]), 4),
                        "rrf_score": round(float(rrf_map.get(idx, 0.0)), 4),
                    },
                )
            )

        # 5. 可插拔精排（Rerank）
        if use_rerank and merged:
            try:
                return await self._reranker.rerank(query=query, snippets=merged, top_k=top_k)
            except Exception:
                # 外部重排器故障时自动回退到融合分排序，保障可用性
                pass

        return merged[:top_k]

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
