"""Sitemap fetching, parsing, and manifest synchronization."""

from __future__ import annotations

import xml.etree.ElementTree as ElementTree
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlparse, urlunparse

import httpx

from app import db
from app.config import DEFAULT_DB_PATH, DEFAULT_SITEMAP_URL

USER_AGENT = "KnowledgeBrainBot/0.1 (support documentation sync)"


@dataclass(frozen=True, slots=True)
class SitemapEntry:
    url: str
    lastmod: str | None = None


@dataclass(frozen=True, slots=True)
class SitemapSyncResult:
    discovered: int
    added: int
    deactivated: int


def normalize_url(value: str) -> str | None:
    """Return a validated, fragment-free HTTP(S) URL or None."""
    parsed = urlparse(value.strip())
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        return None
    return urlunparse(
        parsed._replace(
            scheme=parsed.scheme.lower(),
            netloc=parsed.netloc.lower(),
            fragment="",
        )
    )


def _local_name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _child_text(element: ElementTree.Element, name: str) -> str | None:
    for child in element:
        if _local_name(child.tag) == name and child.text:
            return child.text.strip() or None
    return None


def parse_sitemap(xml_content: str | bytes) -> list[SitemapEntry]:
    """Parse a URL-set sitemap, validating and de-duplicating entries."""
    if isinstance(xml_content, str):
        xml_content = xml_content.encode("utf-8")
    root = ElementTree.fromstring(xml_content)
    entries: dict[str, SitemapEntry] = {}

    for element in root.iter():
        if _local_name(element.tag) != "url":
            continue
        location = _child_text(element, "loc")
        if location is None:
            continue
        normalized = normalize_url(location)
        if normalized is None or normalized in entries:
            continue
        entries[normalized] = SitemapEntry(
            url=normalized,
            lastmod=_child_text(element, "lastmod"),
        )

    if not entries:
        raise ValueError("Sitemap contains no valid URLs")
    return list(entries.values())


def fetch_sitemap(
    sitemap_url: str = DEFAULT_SITEMAP_URL,
    *,
    client: httpx.Client | None = None,
    timeout: float = 30.0,
) -> list[SitemapEntry]:
    """Fetch and parse a sitemap, optionally using a caller-owned client."""
    owns_client = client is None
    if owns_client:
        client = httpx.Client(
            follow_redirects=True,
            timeout=timeout,
            headers={"User-Agent": USER_AGENT},
        )
    try:
        response = client.get(sitemap_url)
        response.raise_for_status()
        return parse_sitemap(response.content)
    finally:
        if owns_client:
            client.close()


def _apply_entries(
    connection,
    entries: Iterable[SitemapEntry],
    *,
    compare_lastmod: bool = True,
) -> int:
    added = 0
    for entry in entries:
        row = connection.execute(
            "SELECT id, status, lastmod FROM ingestion_manifest WHERE source_url = ?",
            (entry.url,),
        ).fetchone()
        if row is None:
            connection.execute(
                """
                INSERT INTO ingestion_manifest (source_url, status, lastmod)
                VALUES (?, 'queued', ?)
                """,
                (entry.url, entry.lastmod),
            )
            added += 1
            continue

        status = row["status"]
        if status == "deactivated" or (
            compare_lastmod and row["lastmod"] != entry.lastmod
        ):
            status = "queued"
        lastmod = entry.lastmod if compare_lastmod else row["lastmod"]
        connection.execute(
            """
            UPDATE ingestion_manifest
            SET status = ?, lastmod = ?, updated_at = CURRENT_TIMESTAMP
            WHERE id = ?
            """,
            (status, lastmod, row["id"]),
        )
    return added


def sync_sitemap(
    sitemap_url: str = DEFAULT_SITEMAP_URL,
    db_path: str | Path = DEFAULT_DB_PATH,
    *,
    entries: list[SitemapEntry] | None = None,
    client: httpx.Client | None = None,
) -> SitemapSyncResult:
    """Upsert sitemap URLs and deactivate URLs no longer listed."""
    db.init_db(db_path)
    parsed = entries if entries is not None else fetch_sitemap(sitemap_url, client=client)
    deduped: dict[str, SitemapEntry] = {}
    for entry in parsed:
        normalized = normalize_url(entry.url)
        if normalized is not None:
            deduped.setdefault(
                normalized,
                SitemapEntry(url=normalized, lastmod=entry.lastmod),
            )
    parsed = list(deduped.values())
    if not parsed:
        raise ValueError("Sitemap contains no valid URLs")
    seen = set(deduped)

    with db.transaction(db_path) as connection:
        added = _apply_entries(connection, parsed)
        rows = connection.execute(
            "SELECT id, source_url FROM ingestion_manifest WHERE status != 'deactivated'"
        ).fetchall()
        deactivated = 0
        for row in rows:
            if row["source_url"] in seen:
                continue
            connection.execute(
                """
                UPDATE ingestion_manifest
                SET status = 'deactivated', updated_at = CURRENT_TIMESTAMP,
                    finished_at = CURRENT_TIMESTAMP
                WHERE id = ?
                """,
                (row["id"],),
            )
            connection.execute(
                """
                UPDATE articles
                SET is_active = 0, updated_at = CURRENT_TIMESTAMP
                WHERE source_url = ?
                """,
                (row["source_url"],),
            )
            connection.execute(
                """
                UPDATE chunks
                SET is_active = 0
                WHERE article_id IN (SELECT id FROM articles WHERE source_url = ?)
                """,
                (row["source_url"],),
            )
            deactivated += 1

    return SitemapSyncResult(
        discovered=len(parsed),
        added=added,
        deactivated=deactivated,
    )


def sync_urls(
    urls: Iterable[str],
    db_path: str | Path = DEFAULT_DB_PATH,
) -> SitemapSyncResult:
    """Seed an ingestion run from explicit URLs without sitemap deactivation."""
    db.init_db(db_path)
    entries: dict[str, SitemapEntry] = {}
    for value in urls:
        normalized = normalize_url(value)
        if normalized is not None:
            entries.setdefault(normalized, SitemapEntry(url=normalized))
    if not entries:
        raise ValueError("No valid URLs supplied")

    with db.transaction(db_path) as connection:
        added = _apply_entries(
            connection,
            entries.values(),
            compare_lastmod=False,
        )

    return SitemapSyncResult(discovered=len(entries), added=added, deactivated=0)
