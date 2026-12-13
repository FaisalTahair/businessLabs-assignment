"""Resumable, polite ingestion runner for the Knowledge Brain."""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from uuid import uuid4

import httpx

from app import db
from app.config import Settings, settings as default_settings
from ingestion import sitemap
from ingestion.parser import ParsedArticle, parse_article
from multimodal import vision
from retrieval import chunker, retriever

RETRYABLE_STATUS_CODES = {408, 425, 429, 500, 502, 503, 504}
USER_AGENT = "KnowledgeBrainBot/0.1 (polite documentation crawler)"


@dataclass(slots=True)
class IngestionResult:
    run_id: str
    added: int = 0
    updated: int = 0
    removed: int = 0
    failed: int = 0
    resumed: int = 0
    urls_queued: int = 0


class _Fetcher:
    """Apply crawl delay and retry transient failures."""

    def __init__(
        self,
        client: httpx.Client,
        *,
        delay: float,
        retry_backoff: float,
        sleep: Callable[[float], None],
    ) -> None:
        self.client = client
        self.delay = max(0.0, delay)
        self.retry_backoff = max(0.0, retry_backoff)
        self.sleep = sleep
        self.last_request_at: float | None = None

    def get(self, url: str) -> httpx.Response:
        if self.last_request_at is not None:
            remaining = self.delay - (time.monotonic() - self.last_request_at)
            if remaining > 0:
                self.sleep(remaining)
        try:
            return self._request(url)
        finally:
            self.last_request_at = time.monotonic()

    def _request(self, url: str) -> httpx.Response:
        last_error: Exception | None = None
        for attempt in range(3):
            try:
                response = self.client.get(url)
                if response.status_code in RETRYABLE_STATUS_CODES and attempt < 2:
                    self.sleep(self.retry_backoff * (2**attempt))
                    continue
                response.raise_for_status()
                return response
            except httpx.TransportError as exc:
                last_error = exc
                if attempt == 2:
                    raise
                self.sleep(self.retry_backoff * (2**attempt))
        raise last_error or RuntimeError(f"Request failed for {url}")


def _checkpoint(
    db_path: str | Path,
    source_url: str,
    status: str,
    *,
    run_id: str,
    error: str | None = None,
    content_hash: str | None = None,
    lastmod: str | None = None,
    count_page: bool = False,
) -> None:
    with db.transaction(db_path) as connection:
        connection.execute(
            """
            UPDATE ingestion_manifest
            SET status = ?, run_id = ?, error = ?,
                content_hash = COALESCE(?, content_hash),
                lastmod = COALESCE(?, lastmod),
                pages_fetched = pages_fetched + ?,
                updated_at = CURRENT_TIMESTAMP,
                finished_at = CASE WHEN ? IN ('completed', 'failed')
                    THEN CURRENT_TIMESTAMP ELSE NULL END
            WHERE source_url = ?
            """,
            (
                status,
                run_id,
                error,
                content_hash,
                lastmod,
                int(count_page),
                status,
                source_url,
            ),
        )


def _pending_rows(
    db_path: str | Path,
    *,
    max_pages: int,
    force_reprocess: bool,
) -> list[dict[str, object]]:
    with db.get_connection(db_path) as connection:
        if force_reprocess:
            rows = connection.execute(
                """
                SELECT source_url, status, content_hash, lastmod
                FROM ingestion_manifest
                WHERE status != 'deactivated'
                ORDER BY id
                LIMIT ?
                """,
                (max_pages,),
            ).fetchall()
        else:
            rows = connection.execute(
                """
                SELECT source_url, status, content_hash, lastmod
                FROM ingestion_manifest
                WHERE status IN ('queued', 'running', 'failed')
                ORDER BY id
                LIMIT ?
                """,
                (max_pages,),
            ).fetchall()
    return [dict(row) for row in rows]


def _active_url_count(db_path: str | Path) -> int:
    with db.get_connection(db_path) as connection:
        row = connection.execute(
            "SELECT COUNT(*) AS count FROM ingestion_manifest WHERE status != 'deactivated'"
        ).fetchone()
    return int(row["count"]) if row is not None else 0


def _article_state(db_path: str | Path, url: str) -> tuple[int, str, bool] | None:
    with db.get_connection(db_path) as connection:
        row = connection.execute(
            "SELECT id, content_hash, is_active FROM articles WHERE source_url = ?",
            (url,),
        ).fetchone()
    if row is None:
        return None
    return int(row["id"]), str(row["content_hash"]), bool(row["is_active"])


def _store_article(
    db_path: str | Path,
    parsed: ParsedArticle,
    lastmod: str | None,
) -> tuple[int, bool]:
    with db.transaction(db_path) as connection:
        existing = connection.execute(
            "SELECT id FROM articles WHERE source_url = ?",
            (parsed.url,),
        ).fetchone()
        added = existing is None
        if added:
            cursor = connection.execute(
                """
                INSERT INTO articles (
                    source_url, title, content, content_hash, lastmod, is_active
                )
                VALUES (?, ?, ?, ?, ?, 1)
                """,
                (parsed.url, parsed.title, parsed.content, parsed.content_hash, lastmod),
            )
            article_id = int(cursor.lastrowid)
        else:
            article_id = int(existing["id"])
            connection.execute(
                """
                UPDATE articles
                SET title = ?, content = ?, content_hash = ?, lastmod = ?,
                    is_active = 1, updated_at = CURRENT_TIMESTAMP
                WHERE id = ?
                """,
                (
                    parsed.title,
                    parsed.content,
                    parsed.content_hash,
                    lastmod,
                    article_id,
                ),
            )

    return article_id, added


def _index_article(
    db_path: str | Path,
    article_id: int,
    parsed: ParsedArticle,
) -> None:
    """Rebuild retrieval chunks from the stored article and its image records."""
    with db.get_connection(db_path) as connection:
        images = [
            dict(row)
            for row in connection.execute(
                """
                SELECT image_url, alt_text, context, description, labels, steps
                FROM article_images WHERE article_id = ?
                """,
                (article_id,),
            ).fetchall()
        ]
    chunker.chunk_article(parsed, article_id, images, db_path=db_path)
    retriever.ensure_embeddings(db_path)


def run_ingestion(
    settings: Settings | None = None,
    *,
    urls: list[str] | None = None,
    sitemap_url: str | None = None,
    max_pages: int | None = None,
    force_reprocess: bool = False,
    client: httpx.Client | None = None,
    sleep: Callable[[float], None] | None = None,
    retry_backoff_seconds: float = 0.5,
) -> IngestionResult:
    """Synchronize the sitemap and crawl pending pages, checkpointing each one."""
    config = settings or default_settings
    sleep_fn = sleep or time.sleep
    limit = config.max_pages_per_run if max_pages is None else max_pages
    if limit < 1:
        raise ValueError("max_pages must be at least 1")

    owns_client = client is None
    if owns_client:
        client = httpx.Client(
            follow_redirects=True,
            timeout=30.0,
            headers={"User-Agent": USER_AGENT},
        )

    run_id = uuid4().hex
    result = IngestionResult(run_id=run_id)
    try:
        if urls:
            sync = sitemap.sync_urls(urls, db_path=config.db_path)
        else:
            sync = sitemap.sync_sitemap(
                sitemap_url=sitemap_url or config.sitemap_url,
                db_path=config.db_path,
                client=client,
            )
        result.removed = sync.deactivated
        result.urls_queued = _active_url_count(config.db_path)

        fetcher = _Fetcher(
            client,
            delay=config.crawl_delay_seconds,
            retry_backoff=retry_backoff_seconds,
            sleep=sleep_fn,
        )
        rows = _pending_rows(
            config.db_path,
            max_pages=limit,
            force_reprocess=force_reprocess,
        )

        for row in rows:
            url = str(row["source_url"])
            previous_status = str(row["status"])
            if previous_status in {"running", "failed"}:
                result.resumed += 1

            _checkpoint(config.db_path, url, "running", run_id=run_id)
            try:
                response = fetcher.get(url)
                parsed = parse_article(response.text, url)
                state = _article_state(config.db_path, url)
                if (
                    state is not None
                    and state[1] == parsed.content_hash
                    and state[2]
                    and not force_reprocess
                ):
                    _checkpoint(
                        config.db_path,
                        url,
                        "completed",
                        run_id=run_id,
                        content_hash=parsed.content_hash,
                        lastmod=row["lastmod"],
                        count_page=True,
                    )
                    result.resumed += 1
                    continue

                article_id, added = _store_article(
                    config.db_path,
                    parsed,
                    row["lastmod"] if isinstance(row["lastmod"], str) else None,
                )
                try:
                    vision.process_article_images(
                        article_id=article_id,
                        article_title=parsed.title,
                        images=parsed.images,
                        db_path=config.db_path,
                        media_dir=config.media_dir,
                        api_key=config.anthropic_api_key,
                        model=config.default_model,
                        client=client,
                    )
                except Exception:
                    # Vision metadata is best-effort; the article itself is already stored.
                    pass
                _index_article(config.db_path, article_id, parsed)
                _checkpoint(
                    config.db_path,
                    url,
                    "completed",
                    run_id=run_id,
                    content_hash=parsed.content_hash,
                    lastmod=row["lastmod"],
                    count_page=True,
                )
                if added:
                    result.added += 1
                else:
                    result.updated += 1
            except Exception as exc:
                result.failed += 1
                _checkpoint(
                    config.db_path,
                    url,
                    "failed",
                    run_id=run_id,
                    error=str(exc)[:1000],
                    count_page=True,
                )
    finally:
        if owns_client:
            client.close()

    return result
