"""Embedders for the delta-sync planner.

`HashingEmbedder` is the default for the MVP — zero-cost, deterministic, and
sufficient for shallow spelling variations of fixed-expense descriptions.

Determinism note: Python's builtin `hash(str)` is randomised per process
(`PYTHONHASHSEED`). For reproducible embeddings across processes we use
`hashlib.md5(token).digest()[:4]` interpreted as an unsigned big-endian int.

`LLMEmbedder` is a placeholder; activation is a future feature.
"""

from __future__ import annotations

import hashlib
import math
from typing import Protocol

_BUCKET_SIZE = 4096


def _stable_hash(s: str) -> int:
    return int.from_bytes(hashlib.md5(s.encode("utf-8")).digest()[:4], "big")


class Embedder(Protocol):
    def embed(self, texts: list[str]) -> list[list[float]]: ...


class HashingEmbedder:
    """Deterministic feature-hashing embedder. Default for MVP."""

    def __init__(self, bucket_size: int = _BUCKET_SIZE) -> None:
        self.bucket_size = bucket_size

    def embed(self, texts: list[str]) -> list[list[float]]:
        return [self._embed_one(t) for t in texts]

    def _embed_one(self, text: str) -> list[float]:
        tokens = (text or "").lower().split()
        vec = [0.0] * self.bucket_size
        for tok in tokens:
            idx = _stable_hash(tok) % self.bucket_size
            vec[idx] += 1.0
        norm = math.sqrt(sum(v * v for v in vec))
        if norm == 0.0:
            return vec
        return [v / norm for v in vec]


class LLMEmbedder:
    """Skeleton — activation pending env-driven configuration in a future feature.

    Wraps a real embedding model (OpenAI, voyage, etc.). The MVP relies on
    `HashingEmbedder`; raising on use prevents accidental adoption before the
    activation feature lands.
    """

    def __init__(self, model: str = "text-embedding-3-small") -> None:
        self.model = model

    def embed(self, texts: list[str]) -> list[list[float]]:
        raise NotImplementedError(
            "LLMEmbedder activation pending — use HashingEmbedder for MVP"
        )


def cosine_similarity(a: list[float], b: list[float]) -> float:
    if len(a) != len(b):
        raise ValueError(f"vector length mismatch: {len(a)} vs {len(b)}")
    dot = 0.0
    na = 0.0
    nb = 0.0
    for x, y in zip(a, b):
        dot += x * y
        na += x * x
        nb += y * y
    if na == 0.0 or nb == 0.0:
        return 0.0
    return dot / (math.sqrt(na) * math.sqrt(nb))
