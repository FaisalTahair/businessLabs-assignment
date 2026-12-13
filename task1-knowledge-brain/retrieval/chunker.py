"""Split parsed articles and image metadata into retrieval chunks."""

from __future__ import annotations

import json
import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path

from app import db
from app.config import DEFAULT_DB_PATH
from ingestion.parser import ParsedArticle, Section

MAX_CHUNK_CHARS = 1200
_PREREQ_RE = re.compile(
    r"\b(before you (begin|start)|prerequisit|first,? (you )?(need|must)|requirements?)\b",
    re.IGNORECASE,
)


@dataclass(frozen=True, slots=True)
class Chunk:
    """A single retrievable unit with its provenance metadata."""

    kind: str  # "text", "table", or "image_context"
    text: str
    title: str
    url: str
    section_heading: str | None = None
    image_refs: tuple[str, ...] = ()


def _split_text(text: str, limit: int = MAX_CHUNK_CHARS) -> list[str]:
    if len(text) <= limit:
        return [text]
    parts: list[str] = []
    current = ""
    for paragraph in text.split("\n\n"):
        paragraph = paragraph.strip()
        if not paragraph:
            continue
        if current and len(current) + len(paragraph) + 2 > limit:
            parts.append(current)
            current = ""
        if len(paragraph) > limit:
            parts.extend(
                paragraph[start : start + limit]
                for start in range(0, len(paragraph), limit)
            )
        else:
            current = f"{current}\n\n{paragraph}".strip() if current else paragraph
    if current:
        parts.append(current)
    return parts


def _markdown_list(items: Sequence[str]) -> str:
    return "\n".join(f"- {item}" for item in items)


def _as_list(value: object) -> list[str]:
    if isinstance(value, list):
        return [str(item).strip() for item in value if str(item).strip()]
    if isinstance(value, str) and value.strip():
        try:
            parsed = json.loads(value)
        except json.JSONDecodeError:
            return [value.strip()]
        if isinstance(parsed, list):
            return [str(item).strip() for item in parsed if str(item).strip()]
        return [value.strip()]
    return []


def _emit(
    parsed: ParsedArticle,
    kind: str,
    text: str,
    heading: str | None,
    image_refs: tuple[str, ...] = (),
) -> list[Chunk]:
    return [
        Chunk(
            kind=kind,
            text=piece,
            title=parsed.title,
            url=parsed.url,
            section_heading=heading,
            image_refs=image_refs,
        )
        for piece in _split_text(text)
        if piece.strip()
    ]


def _section_chunks(parsed: ParsedArticle, section: Section) -> list[Chunk]:
    heading = section.heading
    body: list[str] = []
    prerequisites: list[str] = []
    for paragraph in section.paragraphs:
        (prerequisites if _PREREQ_RE.search(paragraph) else body).append(paragraph)

    chunks: list[Chunk] = []
    if body:
        text = "\n\n".join(([heading] if heading else []) + body)
        chunks.extend(_emit(parsed, "text", text, heading))

    if section.lists:
        # Prerequisites stay attached to the steps they gate.
        parts = prerequisites + [_markdown_list(items) for items in section.lists]
        text = "\n\n".join(([heading] if heading else []) + parts)
        chunks.extend(_emit(parsed, "text", text, heading))
    elif prerequisites:
        text = "\n\n".join(([heading] if heading else []) + prerequisites)
        chunks.extend(_emit(parsed, "text", text, heading))

    for table in section.tables:
        # Headers and rows live in one chunk so the table stays interpretable.
        text = "\n\n".join(([heading] if heading else []) + [table.to_markdown()])
        chunks.extend(_emit(parsed, "table", text, heading))

    return chunks


def _image_chunk(
    parsed: ParsedArticle,
    image: dict[str, object],
    heading: str | None,
) -> Chunk | None:
    url = str(image.get("image_url") or "").strip()
    if not url:
        return None
    description = str(image.get("description") or "").strip()
    alt = str(image.get("alt_text") or "").strip()
    context = str(image.get("context") or "").strip()
    if not description:
        description = alt or f"Screenshot from {parsed.title}"
    parts = [f"Screenshot: {url}", description]
    labels = _as_list(image.get("labels"))
    if labels:
        parts.append("Labels: " + ", ".join(labels))
    steps = _as_list(image.get("steps"))
    if steps:
        parts.append("Steps:\n" + "\n".join(f"{i}. {s}" for i, s in enumerate(steps, 1)))
    if context:
        parts.append(f"Context: {context}")
    return Chunk(
        kind="image_context",
        text="\n\n".join(parts),
        title=parsed.title,
        url=parsed.url,
        section_heading=heading,
        image_refs=(url,),
    )


def split_article(
    parsed: ParsedArticle,
    images: Iterable[dict[str, object]] | None = None,
) -> list[Chunk]:
    """Build heading-scoped text, table, and image chunks for one article."""
    chunks: list[Chunk] = []
    for section in parsed.sections:
        chunks.extend(_section_chunks(parsed, section))

    headings = [section.heading for section in parsed.sections if section.heading]
    for image in images or ():
        context = str(image.get("context") or "").lower()
        heading = next(
            (h for h in headings if h.lower() in context),
            headings[0] if headings else None,
        )
        chunk = _image_chunk(parsed, image, heading)
        if chunk is not None:
            chunks.append(chunk)

    return chunks


def store_chunks(
    article_id: int,
    chunks: Sequence[Chunk],
    db_path: str | Path = DEFAULT_DB_PATH,
) -> int:
    """Upsert chunks by (article_id, chunk_index) and deactivate stale tail rows."""
    with db.transaction(db_path) as connection:
        for index, chunk in enumerate(chunks):
            connection.execute(
                """
                INSERT INTO chunks (article_id, chunk_index, content, token_count, is_active)
                VALUES (?, ?, ?, ?, 1)
                ON CONFLICT (article_id, chunk_index) DO UPDATE SET
                    content = excluded.content,
                    token_count = excluded.token_count,
                    is_active = 1,
                    embedding_json = CASE
                        WHEN chunks.content = excluded.content THEN chunks.embedding_json
                        ELSE NULL
                    END
                """,
                (article_id, index, chunk.text, max(1, len(chunk.text) // 4)),
            )
        connection.execute(
            """
            UPDATE chunks SET is_active = 0
            WHERE article_id = ? AND chunk_index >= ?
            """,
            (article_id, len(chunks)),
        )
    return len(chunks)


def chunk_article(
    parsed: ParsedArticle,
    article_id: int,
    images: Iterable[dict[str, object]] | None = None,
    db_path: str | Path = DEFAULT_DB_PATH,
) -> list[Chunk]:
    """Split an article and persist its chunks idempotently."""
    chunks = split_article(parsed, images)
    store_chunks(article_id, chunks, db_path=db_path)
    return chunks
