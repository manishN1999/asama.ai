"""Deterministic, dependency-free text embeddings.

Why not a hosted embedding model? Two reasons, both about reviewability:

1. The platform must run (and its tests must pass) with no network and no API
   key. A hashed bag-of-words/char-ngram projection is deterministic across
   processes and machines, which makes routing assertions stable in CI.
2. The relevance pipeline should not be coupled to one vendor. ``embed()`` is a
   single seam: swap this module for Sarvam/OpenAI embeddings or a local
   sentence-transformers model and nothing else in the codebase changes.

For production at scale you would store these vectors in pgvector (or any ANN
index) instead of scoring in Python - see docs/relevance.md.
"""

from __future__ import annotations

import hashlib
import math
import re
from typing import Iterable, Sequence

DIM = 384

_WORD_RE = re.compile(r"[a-z0-9]+")
_STOP = {
    "a", "an", "and", "are", "as", "at", "be", "by", "for", "from", "has", "in",
    "is", "it", "its", "of", "on", "or", "that", "the", "to", "was", "were",
    "will", "with", "we", "you", "your", "our", "all", "any", "can", "this",
}


def _bucket(token: str) -> tuple[int, float]:
    """Stable hash -> (dimension, sign). Uses blake2b so it is process-stable."""
    digest = hashlib.blake2b(token.encode("utf-8"), digest_size=8).digest()
    value = int.from_bytes(digest, "big")
    return value % DIM, 1.0 if (value >> 63) & 1 == 0 else -1.0


def tokenize(text: str) -> list[str]:
    words = [w for w in _WORD_RE.findall((text or "").lower()) if w not in _STOP]
    return words


def embed(text: str) -> list[float]:
    """Project text into a fixed-width, L2-normalised vector."""
    vector = [0.0] * DIM
    words = tokenize(text)
    for word in words:
        idx, sign = _bucket("w:" + word)
        vector[idx] += sign
        # char trigrams give a little tolerance for morphology/typos
        padded = f"^{word}$"
        for i in range(len(padded) - 2):
            idx, sign = _bucket("c:" + padded[i : i + 3])
            vector[idx] += 0.35 * sign
    norm = math.sqrt(sum(v * v for v in vector))
    if norm == 0.0:
        return vector
    return [v / norm for v in vector]


def embed_many(texts: Iterable[str]) -> list[list[float]]:
    return [embed(t) for t in texts]


def cosine(a: Sequence[float], b: Sequence[float]) -> float:
    """Cosine similarity of two already-normalised vectors, clamped to [-1, 1]."""
    if not a or not b:
        return 0.0
    n = min(len(a), len(b))
    dot = sum(a[i] * b[i] for i in range(n))
    return max(-1.0, min(1.0, dot))


def similarity(a: Sequence[float], b: Sequence[float]) -> float:
    """Cosine mapped to [0, 1] - what the router actually consumes."""
    return (cosine(a, b) + 1.0) / 2.0


def profile_text(about: str, facets: Iterable[str]) -> str:
    """Build the text an agent's interest vector is computed from."""
    facet_text = " ".join(sorted(set(facets)))
    return f"{about} {facet_text}".strip()
