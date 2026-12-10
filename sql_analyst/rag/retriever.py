"""Hybrid retriever: BM25 keyword search + TF-IDF vector search, fused with Reciprocal Rank Fusion.

BM25 is strong on exact identifiers (`churn_date`, `MRR`). The vector side uses character n-gram
TF-IDF vectors, which tolerate plurals, typos and partial names ("customer" ~ "customers",
"signups" ~ "signup_date"). Both run locally and offline, with no embedding API and no model
download. The two rankings are merged with RRF, which needs no score calibration.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

import numpy as np
from rank_bm25 import BM25Okapi
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import linear_kernel

from .knowledge import Chunk

RRF_K = 60


def tokenize(text: str) -> list[str]:
    """Lowercase word tokens; snake_case identifiers also contribute their parts."""
    tokens: list[str] = []
    for word in re.findall(r"[a-z0-9_]+", text.lower()):
        tokens.append(word)
        if "_" in word:
            tokens.extend(part for part in word.split("_") if part)
    return tokens


@dataclass(frozen=True)
class ScoredChunk:
    chunk: Chunk
    score: float
    bm25_rank: int | None
    vector_rank: int | None


class HybridRetriever:
    def __init__(self, chunks: list[Chunk]):
        if not chunks:
            raise ValueError("HybridRetriever needs at least one chunk.")
        self.chunks = chunks
        self._by_id = {chunk.id: chunk for chunk in chunks}
        self._bm25 = BM25Okapi([tokenize(c.text) for c in chunks])
        self._vectorizer = TfidfVectorizer(analyzer="char_wb", ngram_range=(3, 5), sublinear_tf=True)
        self._matrix = self._vectorizer.fit_transform([c.text for c in chunks])

    def get(self, chunk_id: str) -> Chunk:
        return self._by_id[chunk_id]

    def search(self, query: str, k: int = 8) -> list[ScoredChunk]:
        bm25_scores = np.asarray(self._bm25.get_scores(tokenize(query)), dtype=float)
        vector_scores = linear_kernel(self._vectorizer.transform([query]), self._matrix).ravel()
        bm25_rank = _ranks(bm25_scores)
        vector_rank = _ranks(vector_scores)

        fused: list[ScoredChunk] = []
        for index, chunk in enumerate(self.chunks):
            b, v = bm25_rank.get(index), vector_rank.get(index)
            score = (1 / (RRF_K + b) if b else 0.0) + (1 / (RRF_K + v) if v else 0.0)
            if score > 0:
                fused.append(ScoredChunk(chunk, score, b, v))
        fused.sort(key=lambda item: item.score, reverse=True)
        return fused[:k]

    def search_balanced(self, query: str, quotas: dict[str, int]) -> list[ScoredChunk]:
        """Take the best `quota` chunks of each kind, e.g. {"schema": 4, "glossary": 3}.

        A single global top-k can fill up with glossary terms and examples and miss the table
        the query needs. Per-kind quotas guarantee the model always sees schema, formulas and
        examples. If nothing at all matched in the schema, every schema chunk is returned,
        because a query cannot be written without knowing the tables.
        """
        ranked = self.search(query, k=len(self.chunks))
        picked: list[ScoredChunk] = []
        for kind, quota in quotas.items():
            picked.extend([item for item in ranked if item.chunk.kind == kind][:quota])
        if quotas.get("schema") and not any(item.chunk.kind == "schema" for item in picked):
            picked.extend(ScoredChunk(c, 0.0, None, None) for c in self.chunks if c.kind == "schema")
        picked.sort(key=lambda item: item.score, reverse=True)
        return picked


def _ranks(scores: np.ndarray) -> dict[int, int]:
    """1-based rank per index; chunks with a zero score get no rank."""
    order = np.argsort(-scores, kind="stable")
    return {int(i): rank for rank, i in enumerate(order, start=1) if scores[i] > 0}


def format_context(chunks: list[Chunk]) -> str:
    """Render chunks for the prompt, schema first, then glossary, then examples."""
    order = {"schema": 0, "glossary": 1, "example": 2}
    parts = [f"[{c.kind}] {c.title}\n{c.text}" for c in sorted(chunks, key=lambda c: order[c.kind])]
    return "\n\n".join(parts)
