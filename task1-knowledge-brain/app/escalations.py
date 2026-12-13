"""Escalation lifecycle and expert-knowledge capture."""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path

from app import db
from app.config import DEFAULT_DB_PATH, TASK_DIR

EVALUATION_PATH = TASK_DIR / "evaluation" / "escalated_cases.jsonl"


class EscalationNotFound(LookupError):
    """Raised when an escalation ID does not exist."""


class EscalationAlreadyResolved(RuntimeError):
    """Raised when resolving an escalation twice."""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def create_escalation(
    question: str,
    reason: str | None = None,
    db_path: str | Path = DEFAULT_DB_PATH,
) -> int:
    """Store a new open escalation and return its ID."""
    db.init_db(db_path)
    with db.transaction(db_path) as connection:
        cursor = connection.execute(
            "INSERT INTO escalations (question, reason) VALUES (?, ?)",
            (question, reason),
        )
        return int(cursor.lastrowid)


def _store_expert_chunk(
    connection,
    escalation_id: int,
    question: str,
    resolution: str,
) -> None:
    """Append a versioned expert chunk, retiring earlier versions."""
    source_url = f"escalation://{escalation_id}"
    content = f"Expert resolution: {question}\n\n{resolution}"
    content_hash = hashlib.sha256(content.encode("utf-8")).hexdigest()

    row = connection.execute(
        "SELECT id FROM articles WHERE source_url = ?", (source_url,)
    ).fetchone()
    if row is None:
        cursor = connection.execute(
            """
            INSERT INTO articles (source_url, title, content, content_hash, is_active)
            VALUES (?, ?, ?, ?, 1)
            """,
            (source_url, f"Expert answer: {question[:180]}", content, content_hash),
        )
        article_id = int(cursor.lastrowid)
    else:
        article_id = int(row["id"])
        connection.execute(
            """
            UPDATE articles
            SET title = ?, content = ?, content_hash = ?, is_active = 1,
                updated_at = CURRENT_TIMESTAMP
            WHERE id = ?
            """,
            (f"Expert answer: {question[:180]}", content, content_hash, article_id),
        )

    version_row = connection.execute(
        "SELECT COALESCE(MAX(chunk_index), -1) + 1 AS next FROM chunks WHERE article_id = ?",
        (article_id,),
    ).fetchone()
    connection.execute(
        "UPDATE chunks SET is_active = 0 WHERE article_id = ?", (article_id,)
    )
    connection.execute(
        """
        INSERT INTO chunks (article_id, chunk_index, content, token_count, is_active)
        VALUES (?, ?, ?, ?, 1)
        ON CONFLICT (article_id, chunk_index) DO UPDATE SET
            content = excluded.content,
            token_count = excluded.token_count,
            is_active = 1
        """,
        (
            article_id,
            int(version_row["next"]),
            content,
            max(1, len(content) // 4),
        ),
    )


def _append_case(case: dict[str, object], evaluation_path: str | Path) -> None:
    path = Path(evaluation_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(case, ensure_ascii=False) + "\n")


def resolve_escalation(
    escalation_id: int,
    resolution: str,
    db_path: str | Path = DEFAULT_DB_PATH,
    evaluation_path: str | Path = EVALUATION_PATH,
) -> dict[str, object]:
    """Resolve an escalation, capture the expert chunk, and log the case."""
    db.init_db(db_path)
    resolved_at = _now()
    with db.transaction(db_path) as connection:
        row = connection.execute(
            "SELECT question, reason, status, created_at FROM escalations WHERE id = ?",
            (escalation_id,),
        ).fetchone()
        if row is None:
            raise EscalationNotFound(escalation_id)
        if row["status"] == "resolved":
            raise EscalationAlreadyResolved(escalation_id)

        connection.execute(
            """
            UPDATE escalations
            SET status = 'resolved', resolution = ?, resolved_at = ?
            WHERE id = ?
            """,
            (resolution, resolved_at, escalation_id),
        )
        _store_expert_chunk(connection, escalation_id, str(row["question"]), resolution)

    _append_case(
        {
            "escalation_id": escalation_id,
            "question": row["question"],
            "reason": row["reason"],
            "resolution": resolution,
            "status": "resolved",
            "created_at": row["created_at"],
            "resolved_at": resolved_at,
        },
        evaluation_path,
    )
    return {"escalation_id": escalation_id, "status": "resolved"}
