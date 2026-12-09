"""Embedding backends. bge-m3 runs locally on CPU; the hashing backend is a deterministic offline
fallback (tests, CI, a server without the model) — weaker semantically, keyword search still applies."""

from __future__ import annotations

import hashlib
import threading
from abc import ABC, abstractmethod
from functools import lru_cache

import numpy as np

from app.core.config import Settings, get_settings
from app.shield.normalize import normalize_for_search

EMBEDDING_DIM = 1024


class Embedder(ABC):
    name: str
    dim: int = EMBEDDING_DIM

    @abstractmethod
    def embed(self, texts: list[str]) -> np.ndarray:
        """Return L2-normalized float32 vectors, shape (len(texts), dim)."""

    def embed_one(self, text: str) -> np.ndarray:
        return self.embed([text])[0]


def _l2(m: np.ndarray) -> np.ndarray:
    norms = np.linalg.norm(m, axis=1, keepdims=True)
    norms[norms == 0] = 1.0
    return (m / norms).astype(np.float32)


class HashingEmbedder(Embedder):
    """Character 3-5 gram feature hashing over normalized text."""

    name = "hashing-v1"

    def __init__(self, dim: int = EMBEDDING_DIM):
        self.dim = dim

    def _vector(self, text: str) -> np.ndarray:
        v = np.zeros(self.dim, dtype=np.float32)
        norm = normalize_for_search(text)
        for word in norm.split():
            padded = f" {word} "
            for n in (3, 4, 5):
                for i in range(max(1, len(padded) - n + 1)):
                    h = hashlib.blake2b(padded[i:i + n].encode("utf-8"), digest_size=8).digest()
                    idx = int.from_bytes(h[:4], "little") % self.dim
                    v[idx] += 1.0 if h[4] & 1 else -1.0
        return v

    def embed(self, texts: list[str]) -> np.ndarray:
        if not texts:
            return np.zeros((0, self.dim), dtype=np.float32)
        return _l2(np.stack([self._vector(t) for t in texts]))


class SentenceTransformerEmbedder(Embedder):
    def __init__(self, model_name: str, batch_size: int = 8):
        self.name = model_name
        self._model_name = model_name
        self._batch_size = batch_size
        self._model = None
        self._lock = threading.Lock()

    def _load(self):
        if self._model is None:
            with self._lock:
                if self._model is None:
                    from sentence_transformers import SentenceTransformer  # heavy optional dependency

                    self._model = SentenceTransformer(self._model_name, device="cpu")
                    self.dim = int(self._model.get_sentence_embedding_dimension())
        return self._model

    def embed(self, texts: list[str]) -> np.ndarray:
        if not texts:
            return np.zeros((0, self.dim), dtype=np.float32)
        model = self._load()
        vecs = model.encode(texts, batch_size=self._batch_size, normalize_embeddings=True,
                            convert_to_numpy=True, show_progress_bar=False)
        return np.asarray(vecs, dtype=np.float32)


def build_embedder(settings: Settings) -> Embedder:
    backend = settings.embedding_backend.lower()
    if backend == "hashing":
        return HashingEmbedder()
    if backend == "sentence_transformers":
        return SentenceTransformerEmbedder(settings.embedding_model)
    raise ValueError(f"unknown EMBEDDING_BACKEND {settings.embedding_backend!r}")


@lru_cache
def get_embedder() -> Embedder:
    return build_embedder(get_settings())
