"""Screenshot vision extraction backed by Claude vision."""

from __future__ import annotations

import base64
import json
import mimetypes
from dataclasses import dataclass, field
from hashlib import sha256
from pathlib import Path

import httpx

from app import db
from app.config import DEFAULT_DB_PATH, DEFAULT_MEDIA_DIR
from ingestion.parser import ImageRef

_ALLOWED_MEDIA_TYPES = {
    "image/jpeg",
    "image/png",
    "image/gif",
    "image/webp",
}
_MEDIA_EXTENSIONS = {
    "image/jpeg": ".jpg",
    "image/png": ".png",
    "image/gif": ".gif",
    "image/webp": ".webp",
}
_DECORATIVE_WORDS = {
    "avatar",
    "badge",
    "favicon",
    "icon",
    "logo",
    "pixel",
    "sprite",
    "spacer",
    "tracking",
}
_USER_AGENT = "KnowledgeBrainBot/0.1 (screenshot extraction)"


@dataclass(frozen=True, slots=True)
class VisionResult:
    description: str = ""
    labels: list[str] = field(default_factory=list)
    steps: list[str] = field(default_factory=list)
    unclear_flag: bool = True
    error: str | None = None


def is_decorative(image: ImageRef) -> bool:
    """Filter images that are unlikely to contain useful interface detail."""
    haystack = f"{image.url} {image.alt}".lower()
    if any(word in haystack for word in _DECORATIVE_WORDS):
        return True
    if Path(image.url.split("?", 1)[0]).suffix.lower() == ".svg":
        return True
    if image.width is not None and image.width < 64:
        return True
    if image.height is not None and image.height < 64:
        return True
    return False


def _fallback(error: str | None) -> VisionResult:
    return VisionResult(unclear_flag=True, error=error)


def download_image(
    url: str,
    *,
    client: httpx.Client | None = None,
    timeout: float = 30.0,
) -> tuple[bytes, str]:
    """Download an image and return its bytes and supported media type."""
    owns_client = client is None
    if owns_client:
        client = httpx.Client(
            follow_redirects=True,
            timeout=timeout,
            headers={"User-Agent": _USER_AGENT},
        )
    try:
        response = client.get(url)
        response.raise_for_status()
        content_type = (
            response.headers.get("content-type", "").split(";", 1)[0].strip().lower()
        )
        if content_type == "image/jpg":
            content_type = "image/jpeg"
        if content_type not in _ALLOWED_MEDIA_TYPES:
            guessed = mimetypes.guess_type(url)[0]
            content_type = guessed if guessed in _ALLOWED_MEDIA_TYPES else ""
        if not content_type:
            raise ValueError(f"Unsupported image content type for {url}")
        if not response.content:
            raise ValueError(f"Empty image response for {url}")
        return response.content, content_type
    finally:
        if owns_client:
            client.close()


def _parse_vision_json(text: str) -> dict[str, object]:
    start = text.find("{")
    end = text.rfind("}")
    if start == -1 or end == -1:
        raise ValueError("Vision response did not contain JSON")
    value = json.loads(text[start : end + 1])
    if not isinstance(value, dict):
        raise ValueError("Vision response JSON must be an object")
    return value


def analyze_image(
    image_bytes: bytes,
    media_type: str,
    context: str,
    *,
    api_key: str | None = None,
    model: str = "claude-sonnet-4-5",
) -> VisionResult:
    """Ask Claude to extract visible UI labels and steps from a screenshot."""
    if not api_key:
        return _fallback("ANTHROPIC_API_KEY is not configured")

    prompt = (
        "Extract only what is visible in this product documentation screenshot. "
        "Use the surrounding article context to understand the screen, but do not invent "
        "labels, settings, buttons, or steps that are not visible. "
        "Return JSON only with this shape: "
        '{"description": "short factual summary", '
        '"labels": ["visible labels, buttons, and settings"], '
        '"steps": ["visible instructions"], "unclear_flag": false}. '
        "Set unclear_flag to true if any important label or step is unclear. "
        f"Surrounding context: {context[:1500]}"
    )
    try:
        from anthropic import Anthropic

        client = Anthropic(api_key=api_key)
        response = client.messages.create(
            model=model,
            max_tokens=1024,
            messages=[
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": prompt},
                        {
                            "type": "image",
                            "source": {
                                "type": "base64",
                                "media_type": media_type,
                                "data": base64.b64encode(image_bytes).decode("ascii"),
                            },
                        },
                    ],
                }
            ],
        )
        text = "\n".join(
            block.text
            for block in response.content
            if getattr(block, "type", None) == "text"
        )
        if not text:
            return _fallback("Vision response contained no text")
        payload = _parse_vision_json(text)
    except Exception as exc:
        return _fallback(str(exc))

    labels = payload.get("labels")
    steps = payload.get("steps")
    return VisionResult(
        description=str(payload.get("description") or ""),
        labels=[str(label) for label in labels] if isinstance(labels, list) else [],
        steps=[str(step) for step in steps] if isinstance(steps, list) else [],
        unclear_flag=bool(payload.get("unclear_flag", True)),
        error=None,
    )


def process_article_images(
    *,
    article_id: int,
    article_title: str,
    images: list[ImageRef],
    db_path: str | Path = DEFAULT_DB_PATH,
    media_dir: str | Path = DEFAULT_MEDIA_DIR,
    api_key: str | None = None,
    model: str = "claude-sonnet-4-5",
    client: httpx.Client | None = None,
) -> int:
    """Download useful images and persist their vision metadata."""
    owns_client = client is None
    if owns_client:
        client = httpx.Client(
            follow_redirects=True,
            timeout=30.0,
            headers={"User-Agent": _USER_AGENT},
        )

    records: list[dict[str, object]] = []
    try:
        for image in images:
            if is_decorative(image):
                continue

            local_path: Path | None = None
            error: str | None = None
            result = _fallback(None)
            try:
                image_bytes, media_type = download_image(image.url, client=client)
                directory = Path(media_dir) / f"article-{article_id}"
                directory.mkdir(parents=True, exist_ok=True)
                target = directory / (
                    sha256(image.url.encode("utf-8")).hexdigest()[:16]
                    + _MEDIA_EXTENSIONS[media_type]
                )
                target.write_bytes(image_bytes)
                local_path = target
                result = analyze_image(
                    image_bytes,
                    media_type,
                    image.context or image.alt or article_title,
                    api_key=api_key,
                    model=model,
                )
            except Exception as exc:
                error = str(exc)
                result = _fallback(error)

            records.append(
                {
                    "image_url": image.url,
                    "local_path": str(local_path) if local_path else None,
                    "alt_text": image.alt or None,
                    "context": image.context or None,
                    "description": result.description,
                    "labels": json.dumps(result.labels),
                    "steps": json.dumps(result.steps),
                    "unclear_flag": int(result.unclear_flag),
                    "vision_model": model if api_key else None,
                    "error": error or result.error,
                }
            )
    finally:
        if owns_client:
            client.close()

    if not records:
        return 0

    with db.transaction(db_path) as connection:
        connection.executemany(
            """
            INSERT INTO article_images (
                article_id, image_url, local_path, alt_text, context, description,
                labels, steps, unclear_flag, vision_model, error
            )
            VALUES (
                :article_id, :image_url, :local_path, :alt_text, :context, :description,
                :labels, :steps, :unclear_flag, :vision_model, :error
            )
            ON CONFLICT (article_id, image_url) DO UPDATE SET
                local_path = excluded.local_path,
                alt_text = excluded.alt_text,
                context = excluded.context,
                description = excluded.description,
                labels = excluded.labels,
                steps = excluded.steps,
                unclear_flag = excluded.unclear_flag,
                vision_model = excluded.vision_model,
                error = excluded.error
            """,
            [{"article_id": article_id, **record} for record in records],
        )
    return len(records)
