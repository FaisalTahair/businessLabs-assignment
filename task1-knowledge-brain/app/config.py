"""Environment-backed settings for the Knowledge Brain service."""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

TASK_DIR = Path(__file__).resolve().parent.parent
DEFAULT_DB_PATH = TASK_DIR / "knowledge_brain.db"
DEFAULT_MEDIA_DIR = TASK_DIR / "media"
DEFAULT_SITEMAP_URL = "https://support.brilliantdirectories.com/support/sitemap.xml"


def _read_float(env: Mapping[str, str], name: str, default: float) -> float:
    raw = env.get(name, "").strip()
    if not raw:
        return default
    try:
        return float(raw)
    except ValueError as exc:
        raise ValueError(f"{name} must be a number") from exc


def _read_int(env: Mapping[str, str], name: str, default: int) -> int:
    raw = env.get(name, "").strip()
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError as exc:
        raise ValueError(f"{name} must be an integer") from exc


@dataclass(frozen=True, slots=True)
class Settings:
    anthropic_api_key: str | None = None
    knowledge_brain_url: str = "http://127.0.0.1:8001"
    sitemap_url: str = DEFAULT_SITEMAP_URL
    crawl_delay_seconds: float = 1.0
    max_pages_per_run: int = 20
    default_model: str = "claude-sonnet-4-5"
    db_path: Path = DEFAULT_DB_PATH
    media_dir: Path = DEFAULT_MEDIA_DIR


def load_settings(env: Mapping[str, str] | None = None) -> Settings:
    values = os.environ if env is None else env
    crawl_delay = _read_float(values, "CRAWL_DELAY_SECONDS", 1.0)
    max_pages = _read_int(values, "MAX_PAGES_PER_RUN", 20)

    if crawl_delay < 0:
        raise ValueError("CRAWL_DELAY_SECONDS must be non-negative")
    if max_pages < 1:
        raise ValueError("MAX_PAGES_PER_RUN must be at least 1")

    media_value = values.get("MEDIA_DIR", "").strip()
    media_dir = Path(media_value).expanduser() if media_value else DEFAULT_MEDIA_DIR
    if not media_dir.is_absolute():
        media_dir = TASK_DIR.parent / media_dir

    return Settings(
        anthropic_api_key=values.get("ANTHROPIC_API_KEY") or None,
        knowledge_brain_url=values.get("KNOWLEDGE_BRAIN_URL", "http://127.0.0.1:8001"),
        sitemap_url=values.get("SITEMAP_URL") or DEFAULT_SITEMAP_URL,
        crawl_delay_seconds=crawl_delay,
        max_pages_per_run=max_pages,
        default_model=values.get("DEFAULT_MODEL") or "claude-sonnet-4-5",
        db_path=DEFAULT_DB_PATH,
        media_dir=media_dir,
    )


settings = load_settings()
