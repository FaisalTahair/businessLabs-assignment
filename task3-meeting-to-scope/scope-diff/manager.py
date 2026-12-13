"""SQLite persistence, approvals, send gating, and scope diffing."""

from __future__ import annotations

import os
import re
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator

from app.schemas import (
    ApprovalRecord,
    RequirementRecord,
    ScopeDiffReport,
    ScopeDocument,
    ProposalDocument,
)

DEFAULT_DB_PATH = Path(__file__).resolve().parent.parent / "data" / "scopes.db"

_REMOVAL_RE = re.compile(
    r"\b(remove|drop|no longer|delete|cancel|stop using)\b", re.IGNORECASE
)
_EXCLUSION_RE = re.compile(
    r"\b(do not want|not in (the )?(launch )?scope|out of scope|"
    r"phase (two|2)|defer|nice to have)\b",
    re.IGNORECASE,
)
_SCHEDULE_RE = re.compile(
    r"\b(move|change|shift)\b.*\b(launch|delivery|go live|date)\b"
    r"|\b(go live|launch)\b.*\d",
    re.IGNORECASE,
)
_MONTH_DATE_RE = re.compile(
    r"\b(?:January|February|March|April|May|June|July|August|September|"
    r"October|November|December)\s+\d{1,2}(?:,\s*\d{4})?\b"
)
_STOPWORDS = {
    "a", "an", "and", "are", "as", "at", "be", "but", "by", "for", "from",
    "has", "have", "in", "is", "it", "of", "on", "or", "that", "the", "to",
    "we", "with", "also", "should", "can", "will", "our",
}
_MATCH_THRESHOLD = 0.34


class ScopeManagerError(RuntimeError):
    """Base error for manager operations."""


class NoApprovedBaseline(ScopeManagerError):
    """Raised when a diff is requested without an approved scope."""


class UnapprovedRevision(ScopeManagerError):
    """Raised when sending a revision that has not been approved."""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _tokens(text: str) -> set[str]:
    return {
        token
        for token in re.findall(r"[a-z0-9]+", text.lower())
        if token not in _STOPWORDS and len(token) > 2
    }


def _similarity(left: str, right: str) -> float:
    left_tokens = _tokens(left)
    right_tokens = _tokens(right)
    if not left_tokens or not right_tokens:
        return 0.0
    overlap = left_tokens & right_tokens
    if not overlap:
        return 0.0
    containment = len(overlap) / min(len(left_tokens), len(right_tokens))
    if len(overlap) >= 2 and containment >= _MATCH_THRESHOLD:
        return containment
    return containment if containment >= 0.6 else 0.0


class ScopeManager:
    def __init__(self, db_path: str | Path | None = None) -> None:
        self.db_path = Path(
            db_path or os.environ.get("SCOPE_DB_PATH") or DEFAULT_DB_PATH
        )
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        connection = sqlite3.connect(self.db_path)
        connection.row_factory = sqlite3.Row
        try:
            yield connection
            connection.commit()
        finally:
            connection.close()

    def _init_db(self) -> None:
        with self._connect() as connection:
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS projects (
                    project_id TEXT PRIMARY KEY,
                    client_name TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS scopes (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    project_id TEXT NOT NULL,
                    version TEXT NOT NULL,
                    document_json TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    UNIQUE (project_id, version)
                );
                CREATE TABLE IF NOT EXISTS proposals (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    project_id TEXT NOT NULL,
                    version TEXT NOT NULL,
                    document_json TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    UNIQUE (project_id, version)
                );
                CREATE TABLE IF NOT EXISTS approvals (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    project_id TEXT NOT NULL,
                    version TEXT NOT NULL,
                    reviewer TEXT NOT NULL,
                    decision TEXT NOT NULL,
                    comments TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS sends (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    project_id TEXT NOT NULL,
                    version TEXT NOT NULL,
                    recipient TEXT NOT NULL,
                    sent_at TEXT NOT NULL
                );
                """
            )

    # ----- versions and persistence -------------------------------------

    def latest_version(self, project_id: str) -> str | None:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT version FROM scopes WHERE project_id = ? ORDER BY id DESC LIMIT 1",
                (project_id,),
            ).fetchone()
        return str(row["version"]) if row else None

    def next_version(self, project_id: str) -> str:
        latest = self.latest_version(project_id)
        if latest is None:
            return "v1"
        match = re.search(r"(\d+)", latest)
        return f"v{int(match.group(1)) + 1}" if match else "v1"

    def _register_project(self, connection: sqlite3.Connection, project_id: str, client_name: str) -> None:
        timestamp = _now()
        connection.execute(
            """
            INSERT INTO projects (project_id, client_name, created_at, updated_at)
            VALUES (?, ?, ?, ?)
            ON CONFLICT (project_id) DO UPDATE SET
                client_name = CASE WHEN excluded.client_name != '' THEN excluded.client_name
                                   ELSE projects.client_name END,
                updated_at = excluded.updated_at
            """,
            (project_id, client_name, timestamp, timestamp),
        )

    def save_scope(self, document: ScopeDocument, *, client_name: str = "") -> str:
        with self._connect() as connection:
            self._register_project(connection, document.project_id, client_name)
            connection.execute(
                """
                INSERT INTO scopes (project_id, version, document_json, created_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT (project_id, version) DO UPDATE SET
                    document_json = excluded.document_json
                """,
                (
                    document.project_id,
                    document.version,
                    document.model_dump_json(),
                    _now(),
                ),
            )
        return document.version

    def save_proposal(self, document: ProposalDocument) -> None:
        with self._connect() as connection:
            connection.execute(
                """
                INSERT INTO proposals (project_id, version, document_json, created_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT (project_id, version) DO UPDATE SET
                    document_json = excluded.document_json
                """,
                (
                    document.project_id,
                    document.scope_version,
                    document.model_dump_json(),
                    _now(),
                ),
            )

    def get_scope(self, project_id: str, version: str | None = None) -> ScopeDocument | None:
        query = "SELECT document_json FROM scopes WHERE project_id = ?"
        params: list[object] = [project_id]
        if version:
            query += " AND version = ?"
            params.append(version)
        query += " ORDER BY id DESC LIMIT 1"
        with self._connect() as connection:
            row = connection.execute(query, params).fetchone()
        return ScopeDocument.model_validate_json(row["document_json"]) if row else None

    def get_proposal(self, project_id: str, version: str | None = None) -> ProposalDocument | None:
        query = "SELECT document_json FROM proposals WHERE project_id = ?"
        params: list[object] = [project_id]
        if version:
            query += " AND version = ?"
            params.append(version)
        query += " ORDER BY id DESC LIMIT 1"
        with self._connect() as connection:
            row = connection.execute(query, params).fetchone()
        return ProposalDocument.model_validate_json(row["document_json"]) if row else None

    # ----- approvals and sending ----------------------------------------

    def approve(
        self,
        project_id: str,
        version: str,
        *,
        reviewer: str,
        decision: str = "approved",
        comments: str = "",
    ) -> ApprovalRecord:
        if self.get_scope(project_id, version) is None:
            raise ScopeManagerError(f"Unknown scope version {version} for {project_id}")
        if decision not in {"approved", "rejected", "changes_requested"}:
            raise ScopeManagerError(f"Unsupported decision: {decision}")
        timestamp = _now()
        with self._connect() as connection:
            connection.execute(
                """
                INSERT INTO approvals (project_id, version, reviewer, decision, comments, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (project_id, version, reviewer, decision, comments, timestamp),
            )
        return ApprovalRecord(
            project_id=project_id,
            scope_version=version,
            approver_name=reviewer,
            decision=decision,
            comments=comments,
            decided_at=datetime.fromisoformat(timestamp),
        )

    def is_approved(self, project_id: str, version: str) -> bool:
        with self._connect() as connection:
            row = connection.execute(
                """
                SELECT 1 FROM approvals
                WHERE project_id = ? AND version = ? AND decision = 'approved'
                ORDER BY id DESC LIMIT 1
                """,
                (project_id, version),
            ).fetchone()
        return row is not None

    def approved_baseline(self, project_id: str) -> ScopeDocument:
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT version FROM approvals
                WHERE project_id = ? AND decision = 'approved'
                ORDER BY id DESC
                """,
                (project_id,),
            ).fetchall()
        for row in rows:
            document = self.get_scope(project_id, str(row["version"]))
            if document is not None:
                return document
        raise NoApprovedBaseline(f"No approved scope baseline for {project_id}")

    def record_send(
        self,
        project_id: str,
        *,
        version: str | None = None,
        recipient: str = "",
    ) -> dict[str, object]:
        target = version or self.latest_version(project_id)
        if target is None:
            raise ScopeManagerError(f"No scopes exist for {project_id}")
        if not self.is_approved(project_id, target):
            raise UnapprovedRevision(
                f"Revision {target} has not been approved; sending is blocked."
            )
        timestamp = _now()
        with self._connect() as connection:
            connection.execute(
                "INSERT INTO sends (project_id, version, recipient, sent_at) VALUES (?, ?, ?, ?)",
                (project_id, target, recipient, timestamp),
            )
        return {
            "project_id": project_id,
            "version": target,
            "recipient": recipient,
            "sent_at": timestamp,
            "status": "sent",
        }

    # ----- diffing -------------------------------------------------------

    def compare_against_approved_baseline(
        self,
        project_id: str,
        follow_up: ScopeDocument | list[RequirementRecord],
    ) -> ScopeDiffReport:
        baseline = self.approved_baseline(project_id)
        if isinstance(follow_up, ScopeDocument):
            requirements = follow_up.requirements
            follow_up_date = follow_up.delivery_date
            follow_up_estimates = {
                estimate.req_id: estimate.likely_hours
                for estimate in follow_up.estimates
            }
        else:
            requirements = follow_up
            follow_up_date = None
            follow_up_estimates = {}

        baseline_estimates = {
            estimate.req_id: estimate.likely_hours
            for estimate in baseline.estimates
        }
        added: list[RequirementRecord] = []
        removed: list[RequirementRecord] = []
        changed: list[RequirementRecord] = []
        potentially_out_of_scope: list[str] = []
        matched_baseline_ids: set[str] = set()

        for requirement in requirements:
            description = requirement.description
            if _EXCLUSION_RE.search(description) and not _REMOVAL_RE.search(description):
                potentially_out_of_scope.append(description)
                continue
            if _SCHEDULE_RE.search(description) and _MONTH_DATE_RE.search(description):
                continue

            best: RequirementRecord | None = None
            best_score = 0.0
            for candidate in baseline.requirements:
                if candidate.req_id in matched_baseline_ids:
                    continue
                score = _similarity(description, candidate.description)
                if score > best_score:
                    best, best_score = candidate, score

            if _REMOVAL_RE.search(description):
                if best is not None:
                    matched_baseline_ids.add(best.req_id)
                    removed.append(best.model_copy(update={"status": "removed"}))
                else:
                    potentially_out_of_scope.append(f"Removal request not in baseline: {description}")
                continue

            if best is None:
                added.append(requirement)
                if requirement.feasibility_category == "needs_clarification" or requirement.origin == "inferred":
                    potentially_out_of_scope.append(
                        f"{requirement.req_id}: {description}"
                    )
                continue

            matched_baseline_ids.add(best.req_id)
            if (
                best.priority != requirement.priority
                or best.status != requirement.status
                or _similarity(description, best.description) < 0.8
            ):
                changed.append(
                    requirement.model_copy(
                        update={"req_id": best.req_id, "status": "changed"}
                    )
                )

        delivery_from = baseline.delivery_date
        delivery_to = follow_up_date
        if delivery_to is None:
            for requirement in requirements:
                matches = _MONTH_DATE_RE.findall(requirement.description)
                if matches and _SCHEDULE_RE.search(requirement.description):
                    delivery_to = matches[-1]

        added_hours = round(
            sum(follow_up_estimates.get(item.req_id, 0.0) for item in added), 2
        )
        removed_hours = round(
            sum(baseline_estimates.get(item.req_id, 0.0) for item in removed), 2
        )
        changed_hours = round(
            sum(
                follow_up_estimates.get(item.req_id, 0.0)
                - baseline_estimates.get(item.req_id, 0.0)
                for item in changed
            ),
            2,
        )
        net_hours = round(added_hours - removed_hours + changed_hours, 2)

        return ScopeDiffReport(
            project_id=project_id,
            base_meeting_id=baseline.version,
            comparison_meeting_id=(
                follow_up.version if isinstance(follow_up, ScopeDocument) else "follow-up"
            ),
            added_requirements=added,
            removed_requirements=removed,
            changed_requirements=changed,
            potentially_out_of_scope=potentially_out_of_scope,
            added_hours_delta=added_hours,
            removed_hours_delta=removed_hours,
            net_hours_delta=net_hours,
            delivery_date_from=delivery_from,
            delivery_date_to=delivery_to,
            summary=(
                f"Compared {len(requirements)} follow-up requirements against approved "
                f"scope {baseline.version}: {len(added)} added, {len(removed)} removed, "
                f"{len(changed)} changed; net {net_hours:+.1f}h."
            ),
        )

    # ----- listing -------------------------------------------------------

    def list_projects(self) -> list[dict[str, object]]:
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT p.project_id, p.client_name,
                       (SELECT COUNT(*) FROM scopes s WHERE s.project_id = p.project_id) AS scope_count,
                       (SELECT version FROM scopes s WHERE s.project_id = p.project_id
                        ORDER BY s.id DESC LIMIT 1) AS latest_version,
                       (SELECT version FROM approvals a WHERE a.project_id = p.project_id
                        AND a.decision = 'approved' ORDER BY a.id DESC LIMIT 1) AS approved_version
                FROM projects p ORDER BY p.project_id
                """
            ).fetchall()
        return [dict(row) for row in rows]
