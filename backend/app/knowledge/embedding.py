"""Local embedding with no external service or model download.

This is a hashing embedder: word and word-pair features hashed into 256 dimensions. It captures lexical
overlap (shared terms such as "connection pool" or "payment-service"), not meaning; synonyms with no shared
words will not match. Retrieval combines it with PostgreSQL full-text search and graph expansion, which
covers most of what runbook lookup needs. A semantic embedding model can replace `embed` without schema
changes as long as it produces 256 dimensions (or the column is migrated).
"""

import hashlib
import math
import re

DIMENSIONS = 256
NAME = "hashing-256-v1"
_TOKEN = re.compile(r"[a-z0-9][a-z0-9\-_.]*")
_STOP = frozenset("a an and are as at be by for from has have in is it of on or that the this to was were will with".split())


def tokens(text: str) -> list[str]:
    return [t.strip(".-_") for t in _TOKEN.findall(text.lower()) if t not in _STOP and len(t) > 1]


def _bucket(feature: str) -> tuple[int, float]:
    digest = hashlib.blake2b(feature.encode(), digest_size=8).digest()
    value = int.from_bytes(digest, "big")
    return value % DIMENSIONS, 1.0 if (value >> 32) & 1 else -1.0


def embed(text: str) -> list[float]:
    words = tokens(text)
    vector = [0.0] * DIMENSIONS
    features = words + [f"{a} {b}" for a, b in zip(words, words[1:], strict=False)]
    for feature in features:
        index, sign = _bucket(feature)
        vector[index] += sign * (1.5 if " " in feature else 1.0)
    norm = math.sqrt(sum(v * v for v in vector)) or 1.0
    return [round(v / norm, 6) for v in vector]


def literal(vector: list[float]) -> str:
    """pgvector's text form, bound as a string and cast in SQL."""
    return "[" + ",".join(str(v) for v in vector) + "]"
