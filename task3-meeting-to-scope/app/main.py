"""FastAPI service for meeting-to-scope processing on port 8003."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, ConfigDict, Field

TASK_ROOT = Path(__file__).resolve().parent.parent
for _path in (TASK_ROOT, TASK_ROOT / "scope-diff"):
    if str(_path) not in sys.path:
        sys.path.insert(0, str(_path))

from agents.feasibility_agent import assess_requirements  # noqa: E402
from agents.planning_agents import EstimationAgent, ProposalAgent, ScopeAgent  # noqa: E402
from agents.transcript_analyst import analyze_transcript  # noqa: E402

from manager import (  # noqa: E402  (path-based import for hyphenated folder)
    NoApprovedBaseline,
    ScopeManager,
    ScopeManagerError,
    UnapprovedRevision,
)

TRANSCRIPTS_DIR = Path(os.environ.get("TRANSCRIPTS_DIR") or TASK_ROOT / "transcripts")
API_VERSION = "0.1.0"


def _load_transcripts() -> list[dict[str, Any]]:
    transcripts: list[dict[str, Any]] = []
    for path in sorted(TRANSCRIPTS_DIR.glob("*.json")):
        transcripts.append(json.loads(path.read_text(encoding="utf-8")))
    return transcripts


TRANSCRIPTS = _load_transcripts()
manager = ScopeManager()

app = FastAPI(
    title="Meeting to Scope",
    description="Turns client meeting transcripts into approved, versioned scopes.",
    version=API_VERSION,
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


class ProcessRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    meeting_id: str | None = None
    client_name: str | None = None
    delivery_date: str | None = None
    use_claude: bool | None = None


class ApproveRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reviewer: str = Field(min_length=1)
    decision: str = "approved"
    comments: str = ""


class SendRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version: str | None = None
    recipient: str = ""


def _select_transcript(project_id: str, meeting_id: str | None) -> dict[str, Any]:
    candidates = [
        transcript
        for transcript in TRANSCRIPTS
        if transcript.get("project_id") == project_id
        and (
            meeting_id is None
            or transcript.get("meeting_id") == meeting_id
            or transcript.get("meeting_id") == meeting_id.removesuffix(".json")
        )
    ]
    if not candidates:
        raise HTTPException(status_code=404, detail="No transcript for this project")
    return max(candidates, key=lambda item: str(item.get("date", "")))


def _client_name(transcript: dict[str, Any], fallback: str | None) -> str:
    if fallback:
        return fallback
    for participant in transcript.get("participants", []):
        if str(participant.get("role", "")).lower().startswith("client"):
            return str(participant.get("name") or "")
    return str(transcript.get("project_id", ""))


def _proposal_agent() -> ProposalAgent:
    try:
        return ProposalAgent(
            hourly_rate=float(os.environ.get("HOURLY_RATE", "125")),
            currency=os.environ.get("CURRENCY", "USD"),
            tax_rate=float(os.environ.get("TAX_RATE", "0")),
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/health", tags=["system"])
def health() -> dict[str, object]:
    return {
        "status": "ok",
        "service": "meeting-to-scope",
        "version": API_VERSION,
        "projects": len(manager.list_projects()),
    }


@app.get("/projects", tags=["scope"])
def list_projects() -> list[dict[str, object]]:
    return manager.list_projects()


@app.post("/projects/{project_id}/process", tags=["scope"])
def process_project(project_id: str, payload: ProcessRequest) -> dict[str, Any]:
    transcript = _select_transcript(project_id, payload.meeting_id)
    requirements = analyze_transcript(
        transcript,
        use_claude=payload.use_claude,
    )
    requirements = assess_requirements(requirements, timeout=5.0)
    version = manager.next_version(project_id)
    client_name = _client_name(transcript, payload.client_name)
    scope = ScopeAgent().build(
        project_id=project_id,
        title=str(transcript.get("title") or project_id),
        requirements=requirements,
        version=version,
        client_name=client_name,
        delivery_date=payload.delivery_date,
    )
    scope = scope.model_copy(update={"estimates": EstimationAgent().estimate(scope.requirements)})
    manager.save_scope(scope, client_name=client_name)
    proposal = _proposal_agent().build(scope, client_name=client_name)
    manager.save_proposal(proposal)
    return {
        "project_id": project_id,
        "version": version,
        "client_name": client_name,
        "requirements": len(scope.requirements),
        "scope": scope.model_dump(mode="json"),
        "proposal": proposal.model_dump(mode="json"),
    }


@app.post("/projects/{project_id}/approve", tags=["scope"])
def approve_project(project_id: str, payload: ApproveRequest) -> dict[str, object]:
    version = manager.latest_version(project_id)
    if version is None:
        raise HTTPException(status_code=404, detail="No scope to approve")
    try:
        approval = manager.approve(
            project_id,
            version,
            reviewer=payload.reviewer,
            decision=payload.decision,
            comments=payload.comments,
        )
    except ScopeManagerError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return approval.model_dump(mode="json")


@app.get("/projects/{project_id}/diff", tags=["scope"])
def project_diff(project_id: str) -> dict[str, Any]:
    follow_up = manager.get_scope(project_id)
    if follow_up is None:
        raise HTTPException(status_code=404, detail="No scope found")
    try:
        report = manager.compare_against_approved_baseline(project_id, follow_up)
    except NoApprovedBaseline as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return report.model_dump(mode="json")


@app.post("/projects/{project_id}/send", tags=["scope"])
def send_project(project_id: str, payload: SendRequest) -> dict[str, object]:
    try:
        return manager.record_send(
            project_id,
            version=payload.version,
            recipient=payload.recipient,
        )
    except UnapprovedRevision as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ScopeManagerError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
