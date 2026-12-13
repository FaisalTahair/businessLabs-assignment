"""Tests for sitemap sync, parsing, vision fallback, and resumable crawling."""

from __future__ import annotations

import hashlib
import sys
from dataclasses import replace
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

TASK_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(TASK_ROOT))

from app import db, main  # noqa: E402
from app.config import load_settings  # noqa: E402
from ingestion.crawler import IngestionResult, run_ingestion  # noqa: E402
from ingestion.parser import parse_article  # noqa: E402

SITEMAP_URL = "https://support.example.com/support/sitemap.xml"
ARTICLE_ONE = "https://support.example.com/support/solutions/articles/1"
ARTICLE_TWO = "https://support.example.com/support/solutions/articles/2"
ARTICLE_THREE = "https://support.example.com/support/solutions/articles/3"
IMAGE_URL = "https://support.example.com/images/settings-screen.png"

SITEMAP = f"""<?xml version="1.0" encoding="UTF-8"?>
<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
  <url><loc>{ARTICLE_ONE}</loc><lastmod>2026-01-01</lastmod></url>
  <url><loc>{ARTICLE_TWO}</loc><lastmod>2026-01-02</lastmod></url>
  <url><loc>{ARTICLE_THREE}</loc><lastmod>2026-01-03</lastmod></url>
  <url><loc>{ARTICLE_ONE}</loc><lastmod>2026-01-01</lastmod></url>
</urlset>"""

ARTICLE_ONE_HTML = """
<html>
  <head><title>Ignored title</title></head>
  <body>
    <nav>Home | Support</nav>
    <article>
      <h1>Getting Started</h1>
      <p>Intro paragraph with <strong>important</strong> setup details.</p>
      <h2>Configure settings</h2>
      <p>Review the screenshot below before changing anything.</p>
      <figure>
        <img src="/images/settings-screen.png" alt="Settings screen showing API key"
             width="800" height="500">
        <figcaption>Settings screen</figcaption>
      </figure>
      <h3>Options</h3>
      <ul><li>Enable API access</li><li>Set the region</li></ul>
      <table>
        <caption>Required settings</caption>
        <thead><tr><th>Setting</th><th>Value</th></tr></thead>
        <tbody><tr><td>API key</td><td>abc123</td></tr></tbody>
      </table>
    </article>
    <footer>Footer junk</footer>
  </body>
</html>
"""

ARTICLE_TWO_HTML = """
<html><body><article>
  <h1>Second Article</h1>
  <p>Second article body.</p>
</article></body></html>
"""

ARTICLE_THREE_HTML = """
<html><body><article>
  <h1>Third Article</h1>
  <h2>Details</h2>
  <p>Third article body.</p>
</article></body></html>
"""

PNG_BYTES = bytes.fromhex(
    "89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c489"
    "0000000d49444154789c6360000000020001e221bc330000000049454e44ae426082"
)


@pytest.fixture()
def pipeline(tmp_path: Path):
    test_settings = replace(
        load_settings({}),
        db_path=tmp_path / "knowledge_brain.db",
        media_dir=tmp_path / "media",
        sitemap_url=SITEMAP_URL,
        crawl_delay_seconds=0.0,
        anthropic_api_key=None,
    )
    db.init_db(test_settings.db_path)
    pages = {
        "/support/solutions/articles/1": ARTICLE_ONE_HTML,
        "/support/solutions/articles/2": ARTICLE_TWO_HTML,
        "/support/solutions/articles/3": ARTICLE_THREE_HTML,
    }
    state = {"sitemap": SITEMAP}

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/support/sitemap.xml":
            return httpx.Response(200, text=state["sitemap"])
        if path == "/images/settings-screen.png":
            return httpx.Response(
                200,
                content=PNG_BYTES,
                headers={"content-type": "image/png"},
            )
        if path in pages:
            return httpx.Response(200, text=pages[path])
        return httpx.Response(404)

    client = httpx.Client(
        transport=httpx.MockTransport(handler),
        follow_redirects=True,
    )
    yield test_settings, client, pages, state
    client.close()


def test_parse_article_extracts_clean_structure_and_images() -> None:
    parsed = parse_article(ARTICLE_ONE_HTML, ARTICLE_ONE)

    assert parsed.title == "Getting Started"
    assert parsed.content_hash == hashlib.sha256(parsed.content.encode()).hexdigest()
    assert "Intro paragraph" in parsed.content
    assert "Home | Support" not in parsed.content
    assert "Footer junk" not in parsed.content

    headings = [section.heading for section in parsed.sections]
    assert "Configure settings" in headings
    assert "Options" in headings

    table = next(
        table for section in parsed.sections for table in section.tables
    )
    assert table.headers == ["Setting", "Value"]
    assert table.rows == [["API key", "abc123"]]
    assert "| Setting | Value |" in table.to_markdown()

    assert len(parsed.images) == 1
    image = parsed.images[0]
    assert image.url == IMAGE_URL
    assert image.alt == "Settings screen showing API key"
    assert "Settings screen" in image.context
    assert image.width == 800
    assert image.height == 500


def test_ingestion_resumes_skips_unchanged_and_deactivates(pipeline) -> None:
    settings, client, pages, state = pipeline

    first = run_ingestion(
        settings,
        max_pages=1,
        client=client,
        retry_backoff_seconds=0,
    )
    assert (first.added, first.updated, first.failed) == (1, 0, 0)

    with db.get_connection(settings.db_path) as connection:
        statuses = {
            row["source_url"]: row["status"]
            for row in connection.execute(
                "SELECT source_url, status FROM ingestion_manifest"
            )
        }
    assert statuses[ARTICLE_ONE] == "completed"
    assert statuses[ARTICLE_TWO] == "queued"
    assert statuses[ARTICLE_THREE] == "queued"

    with db.transaction(settings.db_path) as connection:
        connection.execute(
            "UPDATE ingestion_manifest SET status = 'running' WHERE source_url = ?",
            (ARTICLE_TWO,),
        )

    second = run_ingestion(
        settings,
        max_pages=10,
        client=client,
        retry_backoff_seconds=0,
    )
    assert second.added == 2
    assert second.failed == 0
    assert second.resumed == 1

    with db.get_connection(settings.db_path) as connection:
        assert connection.execute("SELECT COUNT(*) FROM articles").fetchone()[0] == 3
        chunk_count = connection.execute("SELECT COUNT(*) FROM chunks").fetchone()[0]
        image = connection.execute("SELECT * FROM article_images").fetchone()

    assert image is not None
    assert image["unclear_flag"] == 1
    assert "ANTHROPIC_API_KEY" in image["error"]
    assert image["context"] and "Settings screen" in image["context"]
    assert Path(image["local_path"]).is_file()

    third = run_ingestion(
        settings,
        max_pages=10,
        client=client,
        retry_backoff_seconds=0,
    )
    assert (third.added, third.updated, third.failed) == (0, 0, 0)

    with db.transaction(settings.db_path) as connection:
        connection.execute(
            "UPDATE ingestion_manifest SET status = 'queued' WHERE source_url = ?",
            (ARTICLE_THREE,),
        )
    fourth = run_ingestion(
        settings,
        max_pages=10,
        client=client,
        retry_backoff_seconds=0,
    )
    assert (fourth.added, fourth.updated, fourth.resumed) == (0, 0, 1)

    with db.get_connection(settings.db_path) as connection:
        assert connection.execute("SELECT COUNT(*) FROM chunks").fetchone()[0] == chunk_count

    pages["/support/solutions/articles/3"] = ARTICLE_THREE_HTML.replace(
        "Third article body.", "Third article body updated."
    )
    state["sitemap"] = SITEMAP.replace("2026-01-03", "2026-01-04")
    updated = run_ingestion(
        settings,
        max_pages=10,
        client=client,
        retry_backoff_seconds=0,
    )
    assert updated.updated == 1
    assert updated.added == 0

    state["sitemap"] = (
        SITEMAP.replace("2026-01-03", "2026-01-04")
        .replace(
            f"  <url><loc>{ARTICLE_TWO}</loc><lastmod>2026-01-02</lastmod></url>\n",
            "",
        )
    )
    removed = run_ingestion(
        settings,
        max_pages=10,
        client=client,
        retry_backoff_seconds=0,
    )
    assert removed.removed == 1

    with db.get_connection(settings.db_path) as connection:
        manifest = connection.execute(
            "SELECT status FROM ingestion_manifest WHERE source_url = ?",
            (ARTICLE_TWO,),
        ).fetchone()
        article = connection.execute(
            "SELECT id, is_active FROM articles WHERE source_url = ?",
            (ARTICLE_TWO,),
        ).fetchone()
        inactive_chunks = connection.execute(
            "SELECT COUNT(*) FROM chunks WHERE article_id = ? AND is_active = 0",
            (article["id"],),
        ).fetchone()[0]
    assert manifest["status"] == "deactivated"
    assert article["is_active"] == 0
    assert inactive_chunks > 0


def test_api_wires_ingestion_pipeline(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        main,
        "settings",
        replace(main.settings, db_path=tmp_path / "api.db"),
    )
    monkeypatch.setattr(
        main,
        "run_ingestion",
        lambda *args, **kwargs: IngestionResult(
            run_id="run-1",
            added=2,
            updated=1,
            removed=3,
            failed=0,
            resumed=4,
            urls_queued=5,
        ),
    )

    with TestClient(main.app) as client:
        response = client.post("/ingestion/run", json={"max_pages": 2})
        status_response = client.get("/ingestion/status?run_id=run-1")

    assert response.status_code == 200
    assert response.json() == {
        "run_id": "run-1",
        "status": "completed",
        "urls_queued": 5,
        "added": 2,
        "updated": 1,
        "removed": 3,
        "failed": 0,
        "resumed": 4,
    }
    assert status_response.status_code == 404
