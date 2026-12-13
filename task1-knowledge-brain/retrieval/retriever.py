"""Hybrid semantic + keyword retrieval over active article chunks."""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
from dataclasses import dataclass
from pathlib import Path

import httpx

from app import db
from app.config import DEFAULT_DB_PATH

EMBEDDING_DIM = 256
_TOKEN_RE = re.compile(r"[a-z0-9]+")
DEFAULT_EMBEDDING_BASE_URL = "https://api.openai.com/v1"
DEFAULT_EMBEDDING_MODEL = "text-embedding-3-small"


@dataclass(frozen=True, slots=True)
class RetrievedChunk:
    chunk_id: int
    article_id: int
    url: str
    title: str
    text: str
    score: float
    semantic_score: float
    keyword_score: float


def tokenize(text: str) -> list[str]:
    return _TOKEN_RE.findall(text.lower())


def _normalize(vector: list[float]) -> list[float]:
    norm = math.sqrt(sum(value * value for value in vector))
    return [value / norm for value in vector] if norm else vector


def local_embedding(text: str, dim: int = EMBEDDING_DIM) -> list[float]:
    """Deterministic hashing-trick embedding used when no provider is configured."""
    vector = [0.0] * dim
    for token in tokenize(text):
        digest = hashlib.sha256(token.encode("utf-8")).digest()
        index = int.from_bytes(digest[:4], "big") % dim
        vector[index] += 1.0 if digest[4] & 1 else -1.0
    return _normalize(vector)


def _provider_embeddings(texts: list[str]) -> list[list[float]] | None:
    api_key = os.environ.get("EMBEDDING_API_KEY") or os.environ.get("OPENAI_API_KEY")
    if not api_key:
        return None
    base_url = os.environ.get("EMBEDDING_BASE_URL", DEFAULT_EMBEDDING_BASE_URL)
    model = os.environ.get("EMBEDDING_MODEL", DEFAULT_EMBEDDING_MODEL)
    try:
        response = httpx.post(
            f"{base_url.rstrip('/')}/embeddings",
            headers={"Authorization": f"Bearer {api_key}"},
            json={"model": model, "input": texts},
            timeout=30.0,
        )
        response.raise_for_status()
        data = response.json().get("data") or []
        ordered = sorted(data, key=lambda item: item.get("index", 0))
        if len(ordered) != len(texts):
            return None
        return [_normalize([float(value) for value in item["embedding"]]) for item in ordered]
    except (httpx.HTTPError, KeyError, TypeError, ValueError):
        return None


def embed_texts(texts: list[str]) -> list[list[float]]:
    """Embed texts via the configured provider, falling back to token hashing."""
    if not texts:
        return []
    embeddings = _provider_embeddings(texts)
    if embeddings is not None:
        return embeddings
    return [local_embedding(text) for text in texts]


def _cosine(left: list[float], right: list[float]) -> float:
    if not left or len(left) != len(right):
        return 0.0
    return sum(a * b for a, b in zip(left, right))


def _ensure_embedding_column(db_path: str | Path) -> None:
    with db.get_connection(db_path) as connection:
        columns = {row["name"] for row in connection.execute("PRAGMA table_info(chunks)")}
        if "embedding_json" not in columns:
            connection.execute("ALTER TABLE chunks ADD COLUMN embedding_json TEXT")
            connection.commit()


def ensure_embeddings(
    db_path: str | Path = DEFAULT_DB_PATH,
    *,
    force: bool = False,
    batch_size: int = 64,
) -> int:
    """Embed active chunks that have no stored embedding and return the count."""
    db.init_db(db_path)
    _ensure_embedding_column(db_path)
    query = (
        "SELECT id, content FROM chunks WHERE is_active = 1"
        + ("" if force else " AND embedding_json IS NULL")
        + " ORDER BY id"
    )
    with db.get_connection(db_path) as connection:
        rows = connection.execute(query).fetchall()
    updated = 0
    for start in range(0, len(rows), batch_size):
        batch = rows[start : start + batch_size]
        embeddings = embed_texts([str(row["content"]) for row in batch])
        with db.transaction(db_path) as connection:
            connection.executemany(
                "UPDATE chunks SET embedding_json = ? WHERE id = ?",
                [
                    (json.dumps(embedding), row["id"])
                    for row, embedding in zip(batch, embeddings)
                ],
            )
        updated += len(batch)
    return updated


def _keyword_score(query_tokens: list[str], text: str) -> float:
    text_tokens = tokenize(text)
    if not query_tokens or not text_tokens:
        return 0.0
    query = set(query_tokens)
    matched = query & set(text_tokens)
    coverage = len(matched) / len(query)
    term_frequency = sum(text_tokens.count(term) for term in matched) / math.sqrt(
        len(text_tokens)
    )
    phrase = (
        1.0 if " ".join(query_tokens) in " ".join(text_tokens) else 0.0
    )
    return 0.7 * coverage + 0.2 * min(term_frequency, 1.0) + 0.1 * phrase


def _parse_embedding(value: object) -> list[float] | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = json.loads(value)
    except json.JSONDecodeError:
        return None
    if not isinstance(parsed, list):
        return None
    try:
        return [float(item) for item in parsed]
    except (TypeError, ValueError):
        return None


def search(
    query: str,
    top_k: int = 5,
    db_path: str | Path = DEFAULT_DB_PATH,
    *,
    semantic_weight: float = 0.65,
    rerank: bool = True,
    ensure: bool = True,
) -> list[RetrievedChunk]:
    """Rank active chunks by blended semantic and keyword relevance."""
    if top_k < 1:
        raise ValueError("top_k must be at least 1")
    if ensure:
        ensure_embeddings(db_path)
    db.init_db(db_path)
    _ensure_embedding_column(db_path)

    with db.get_connection(db_path) as connection:
        rows = connection.execute(
            """
            SELECT c.id, c.article_id, c.content, c.embedding_json,
                   a.source_url, a.title
            FROM chunks c
            JOIN articles a ON a.id = c.article_id
            WHERE c.is_active = 1 AND a.is_active = 1
            """
        ).fetchall()

    if not rows:
        return []

    query_tokens = tokenize(query)
    query_embedding = embed_texts([query])[0]
    weight = min(max(semantic_weight, 0.0), 1.0)

    scored: list[RetrievedChunk] = []
    for row in rows:
        text = str(row["content"])
        chunk_embedding = _parse_embedding(row["embedding_json"])
        semantic = _cosine(query_embedding, chunk_embedding) if chunk_embedding else 0.0
        keyword = _keyword_score(query_tokens, text)
        score = weight * semantic + (1 - weight) * keyword
        if rerank:
            score += 0.15 * _keyword_score(query_tokens, str(row["title"]))
        scored.append(
            RetrievedChunk(
                chunk_id=int(row["id"]),
                article_id=int(row["article_id"]),
                url=str(row["source_url"]),
                title=str(row["title"]),
                text=text,
                score=score,
                semantic_score=semantic,
                keyword_score=keyword,
            )
        )

    scored.sort(key=lambda item: item.score, reverse=True)
    return scored[:top_k]


def embed_active_chunks(
    db_path: str | Path = DEFAULT_DB_PATH,
) -> int:
    """Convenience alias for embedding every active chunk."""
    return ensure_embeddings(db_path, force=True)


if __name__ == "__main__":  # tiny self-check for the deterministic fallback
    assert local_embedding("reset admin password") == local_embedding("reset admin password")
    assert tokenize("Hello, UI-World!") == ["hello", "ui", "world"]
