"""Hybrid retrieval: embedding cosine similarity + BM25 over normalized Arabic, plus an exact-phrase bonus.

The corpus is small (thousands of chunks), so the index is held in memory and rebuilt after each ingest;
embeddings are also stored in pgvector (HNSW index) so retrieval can move into SQL as the corpus grows.
Ranking is deterministic: ties are broken by chunk id.
"""

from __future__ import annotations

import math
import re
import threading
from collections import Counter
from dataclasses import dataclass
from datetime import date

import numpy as np
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.knowledge.embeddings import Embedder
from app.knowledge.models import KnowledgeChunk, KnowledgeSource
from app.shield.normalize import normalize_for_search

VECTOR_WEIGHT = 0.55
KEYWORD_WEIGHT = 0.45
PHRASE_BONUS = 0.30
BM25_K1 = 1.5
BM25_B = 0.75

_TOKEN = re.compile(r"[\w%]+", re.UNICODE)
_STOPWORDS = {
    normalize_for_search(w) for w in (
        "في", "فى", "من", "على", "علي", "إلى", "الى", "عن", "أو", "او", "و", "ثم", "أن", "ان", "إن", "التي", "التى",
        "الذي", "الذى", "هذا", "هذه", "ذلك", "تلك", "كل", "ما", "لا", "قد", "مع", "بين", "هو", "هي", "كان", "يكون",
        "عند", "إذا", "اذا", "the", "of", "and", "to", "in", "a", "is", "for", "on", "what", "how", "ايه", "إيه", "ازاي",
        "إزاي", "عايز", "عاوز", "يعني", "بتاع", "بتاعة", "انا", "أنا", "ده", "دي", "هل",
    )
}
_PREFIXES = ("وبال", "وال", "بال", "كال", "فال", "لل", "ال", "و")
_SUFFIXES = ("ات", "ون", "ين", "ها", "هم", "ه")


def stem(token: str) -> str:
    for p in _PREFIXES:
        if token.startswith(p) and len(token) - len(p) >= 3:
            token = token[len(p):]
            break
    for s in _SUFFIXES:
        if token.endswith(s) and len(token) - len(s) >= 3:
            token = token[: -len(s)]
            break
    return token


def tokenize(text: str) -> list[str]:
    norm = normalize_for_search(text)
    return [stem(t) for t in _TOKEN.findall(norm) if t not in _STOPWORDS and (len(t) > 1 or t.isdigit())]


class SearchHit(BaseModel):
    chunk_id: int
    source_id: str
    title: str
    article: str | None
    url: str | None
    published_date: date | None
    effective_date: date | None
    page_start: int
    page_end: int
    text: str
    extraction: str
    numbers_reliable: bool
    score: float
    vector_score: float
    keyword_score: float


@dataclass
class _Doc:
    chunk_id: int
    source_id: str
    article: str | None
    page_start: int
    page_end: int
    text: str
    text_norm: str
    extraction: str
    numbers_reliable: bool
    tf: Counter
    length: int


class KnowledgeIndex:
    def __init__(self, docs: list[_Doc], vectors: np.ndarray | None, sources: dict[str, KnowledgeSource],
                 embedding_model: str):
        self.docs = docs
        self.vectors = vectors
        self.sources = sources
        self.embedding_model = embedding_model
        self.avg_len = (sum(d.length for d in docs) / len(docs)) if docs else 0.0
        df: Counter = Counter()
        for d in docs:
            df.update(d.tf.keys())
        n = len(docs)
        self.idf = {t: math.log(1 + (n - c + 0.5) / (c + 0.5)) for t, c in df.items()}

    @classmethod
    def build(cls, db: Session, embedding_model: str) -> KnowledgeIndex:
        sources = {s.source_id: s for s in db.scalars(select(KnowledgeSource))}
        rows = db.scalars(select(KnowledgeChunk).order_by(KnowledgeChunk.id)).all()
        docs, vecs = [], []
        for r in rows:
            toks = tokenize(r.text)
            docs.append(_Doc(r.id, r.source_id, r.article, r.page_start, r.page_end, r.text, r.text_norm,
                             r.extraction, r.numbers_reliable, Counter(toks), len(toks)))
            vecs.append(np.asarray(r.embedding, dtype=np.float32) if r.embedding_model == embedding_model else None)
        vectors = None
        if docs and all(v is not None for v in vecs):
            vectors = np.stack(vecs)
        return cls(docs, vectors, sources, embedding_model)

    def __len__(self) -> int:
        return len(self.docs)

    def _bm25(self, query_tokens: list[str]) -> np.ndarray:
        scores = np.zeros(len(self.docs), dtype=np.float64)
        if not query_tokens or not self.docs:
            return scores
        for i, d in enumerate(self.docs):
            s = 0.0
            norm = BM25_K1 * (1 - BM25_B + BM25_B * d.length / (self.avg_len or 1))
            for t in set(query_tokens):
                f = d.tf.get(t)
                if f:
                    s += self.idf[t] * f * (BM25_K1 + 1) / (f + norm)
            scores[i] = s
        return scores

    def search(self, query: str, embedder: Embedder | None, k: int = 5,
               source_ids: set[str] | None = None) -> list[SearchHit]:
        if not self.docs or not query.strip():
            return []
        mask = np.array([source_ids is None or d.source_id in source_ids for d in self.docs])
        if not mask.any():
            return []

        bm25 = self._bm25(tokenize(query))
        top = bm25[mask].max() if mask.any() else 0.0
        keyword = bm25 / top if top > 0 else np.zeros_like(bm25)

        vector = np.zeros(len(self.docs), dtype=np.float64)
        if embedder is not None and self.vectors is not None and embedder.name == self.embedding_model:
            q = embedder.embed_one(query)
            vector = np.clip(self.vectors @ q, 0.0, 1.0).astype(np.float64)

        phrase = normalize_for_search(query)
        bonus = np.array([PHRASE_BONUS if len(phrase) >= 8 and phrase in d.text_norm else 0.0 for d in self.docs])
        score = VECTOR_WEIGHT * vector + KEYWORD_WEIGHT * keyword + bonus
        score[~mask] = -1.0

        order = sorted(np.nonzero(mask)[0], key=lambda i: (-round(float(score[i]), 9), self.docs[i].chunk_id))
        hits = []
        for i in order[:k]:
            if score[i] <= 0:
                break
            d = self.docs[i]
            src = self.sources.get(d.source_id)
            hits.append(SearchHit(
                chunk_id=d.chunk_id, source_id=d.source_id, title=src.title if src else d.source_id,
                article=d.article, url=src.url if src else None,
                published_date=src.published_date if src else None,
                effective_date=src.effective_date if src else None,
                page_start=d.page_start, page_end=d.page_end, text=d.text, extraction=d.extraction,
                numbers_reliable=d.numbers_reliable, score=round(float(score[i]), 4),
                vector_score=round(float(vector[i]), 4), keyword_score=round(float(keyword[i]), 4),
            ))
        return hits


# ---------------------------------------------------------------- process-wide cache

_lock = threading.Lock()
_index: KnowledgeIndex | None = None
_fingerprint: tuple | None = None


def _db_fingerprint(db: Session) -> tuple:
    """Cheap change detector so every worker process picks up ingests done by another one."""
    row = db.execute(select(func.count(), func.max(KnowledgeSource.ingested_at),
                            func.sum(KnowledgeSource.chunk_count))).one()
    return tuple(row)


def get_index(db: Session, embedding_model: str) -> KnowledgeIndex:
    global _index, _fingerprint
    fp = _db_fingerprint(db)
    with _lock:
        if _index is None or _index.embedding_model != embedding_model or fp != _fingerprint:
            _index = KnowledgeIndex.build(db, embedding_model)
            _fingerprint = fp
        return _index


def invalidate_index() -> None:
    global _index, _fingerprint
    with _lock:
        _index = None
        _fingerprint = None
