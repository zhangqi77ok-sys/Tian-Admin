"""L0 纯内核检索算法模块（零外部依赖）。

提供工业级混合检索的核心算法原语：
1. `tokenize_mixed`: 中英文混合分词（英文/数字按词，中文按字+二元 bigram）；
2. `bm25_scores`: 标准 Okapi BM25 词法相关性打分；
3. `reciprocal_rank_fusion`: RRF 倒数排名融合（解决向量分数与 BM25 分数量纲不一致问题）；
4. `LexicalReranker`: 零依赖轻量重排器（实现 RerankerPlugin 契约），
   生产环境可无缝替换为 BGE-Reranker / Cohere / Jina 等外部重排模型。
"""

from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import replace

from ai_service.core.contracts import RagSnippet

_EN_NUM_RE = re.compile(r"[a-z0-9_]+")
_ZH_RUN_RE = re.compile(r"[\u4e00-\u9fff]+")


def tokenize_mixed(text: str) -> list[str]:
    """中英文混合分词：英文/数字小写切词，中文提取单字与相邻二元词组（bigram）。"""
    low = text.lower()
    tokens: list[str] = _EN_NUM_RE.findall(low)
    for run in _ZH_RUN_RE.findall(low):
        if len(run) == 1:
            tokens.append(run)
        else:
            # bigram 提供高精准词组匹配，同时保留单字以提升召回容错
            tokens.extend(run[i : i + 2] for i in range(len(run) - 1))
            tokens.extend(run)
    return tokens


def bm25_scores(
    query: str,
    documents: list[str],
    *,
    k1: float = 1.5,
    b: float = 0.75,
) -> list[float]:
    """标准 Okapi BM25 打分，返回与 documents 一一对应的非负分数列表。"""
    if not documents:
        return []
    q_tokens = tokenize_mixed(query)
    if not q_tokens:
        return [0.0] * len(documents)

    tokenized_docs = [tokenize_mixed(d) for d in documents]
    n_docs = len(tokenized_docs)
    avgdl = sum(len(d) for d in tokenized_docs) / max(1, n_docs) or 1.0

    # 文档频率 DF
    df: Counter[str] = Counter()
    for d in tokenized_docs:
        for tok in set(d):
            df[tok] += 1

    # 仅计算查询词的 IDF（使用平滑 BM25 IDF，保证恒非负）
    q_uniq = set(q_tokens)
    idf: dict[str, float] = {}
    for tok in q_uniq:
        n_q = df.get(tok, 0)
        idf[tok] = math.log(1.0 + (n_docs - n_q + 0.5) / (n_q + 0.5))

    scores: list[float] = []
    for d in tokenized_docs:
        dl = len(d)
        if dl == 0:
            scores.append(0.0)
            continue
        tf = Counter(d)
        score = 0.0
        for tok in q_tokens:
            f = tf.get(tok, 0)
            if f <= 0:
                continue
            denom = f + k1 * (1.0 - b + b * dl / avgdl)
            score += idf[tok] * (f * (k1 + 1.0)) / denom
        scores.append(score)
    return scores


def reciprocal_rank_fusion(
    rankings: list[list[tuple[int, float]]],
    *,
    k: int = 60,
    weights: list[float] | None = None,
) -> dict[int, float]:
    """倒数排名融合 (RRF)。

    Args:
        rankings: 多路召回结果列表，每路元素为 (doc_index, raw_score)，需已按分数降序排列。
        k: 平滑常数（工业界默认 60）。
        weights: 各路召回权重（默认等权 1.0）。
    Returns:
        doc_index -> fused_rrf_score
    """
    fused: dict[int, float] = {}
    for i, ranked in enumerate(rankings):
        w = weights[i] if weights and i < len(weights) else 1.0
        for rank, (idx, raw_score) in enumerate(ranked, start=1):
            if raw_score <= 0:
                continue
            fused[idx] = fused.get(idx, 0.0) + w / (k + rank)
    return fused


class LexicalReranker:
    """零依赖默认重排器（满足 RerankerPlugin Protocol）。

    综合四类可解释信号对粗召回候选进行精排：
    1. 查询词/bigram 覆盖率（Query Coverage）
    2. 完整短语精确命中加权（Exact Phrase Bonus）
    3. 标题与标签命中加权（Title / Tag Boost）
    4. 与原始融合分（RRF / 语义）的平滑插值，避免误杀语义相关结果
    """

    id = "lexical-reranker"

    async def rerank(
        self,
        *,
        query: str,
        snippets: list[RagSnippet],
        top_k: int = 5,
    ) -> list[RagSnippet]:
        if not snippets:
            return []
        q_low = query.strip().lower()
        q_tokens = list(dict.fromkeys(tokenize_mixed(query)))
        if not q_tokens:
            return snippets[:top_k]

        reranked: list[RagSnippet] = []
        for sn in snippets:
            title_low = sn.title.lower()
            tags_str = " ".join(str(t).lower() for t in (sn.metadata.get("tags") or []))
            body_low = sn.content.lower()

            doc_tokens = set(tokenize_mixed(f"{sn.title} {tags_str} {sn.content}"))
            coverage = sum(1 for tok in q_tokens if tok in doc_tokens) / max(1, len(q_tokens))
            phrase_bonus = 0.25 if (q_low and q_low in body_low) else 0.0
            title_bonus = 0.20 if (q_low and (q_low in title_low or q_low in tags_str)) else 0.0

            # 将重排语义得分与原 RRF/向量分结合
            base = float(sn.score)
            cross_score = min(1.0, 0.55 * coverage + phrase_bonus + title_bonus)
            final_score = round(0.60 * cross_score + 0.40 * min(1.0, base * 15.0 if base < 0.2 else base), 4)

            breakdown = dict(sn.score_breakdown)
            breakdown["rerank_score"] = round(cross_score, 4)
            breakdown["final_score"] = final_score
            reranked.append(replace(sn, score=final_score, score_breakdown=breakdown))

        reranked.sort(key=lambda s: s.score, reverse=True)
        return reranked[:top_k]
