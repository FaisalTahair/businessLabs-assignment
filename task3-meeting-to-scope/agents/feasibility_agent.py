"""Classify requirement feasibility using the Task 1 Knowledge Brain."""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from typing import Any

from app.schemas import FeasibilityCategory, RequirementRecord

DEFAULT_KB_URL = "http://127.0.0.1:8001"
_CUSTOM_CUES = (
    "custom development",
    "custom code",
    "would require development",
    "requires development",
    "not supported",
    "not available",
    "would need to be built",
    "third-party integration",
)
_LIMITATION_CUES = (
    "limitation",
    "limited",
    "cannot",
    "does not support",
    "only supports",
    "restricted",
    "workaround",
    "partially",
)
_CONFIG_CUES = (
    "configuration",
    "configure",
    "setting",
    "built-in",
    "built in",
    "out of the box",
    "supported natively",
    "available in",
)


def query_knowledge_brain(
    question: str,
    *,
    kb_url: str | None = None,
    top_k: int = 3,
    timeout: float = 10.0,
) -> dict[str, Any] | None:
    """POST /query and return the payload, or None when the service fails."""
    base_url = (kb_url or os.environ.get("KNOWLEDGE_BRAIN_URL") or DEFAULT_KB_URL).rstrip("/")
    body = json.dumps({"question": question, "top_k": top_k}).encode("utf-8")
    request = urllib.request.Request(
        f"{base_url}/query",
        data=body,
        headers={"content-type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError):
        return None
    return payload if isinstance(payload, dict) else None


def _classify_answer(answer: str) -> FeasibilityCategory:
    text = answer.lower()
    if any(cue in text for cue in _CUSTOM_CUES):
        return "potential_custom_development"
    if any(cue in text for cue in _LIMITATION_CUES):
        return "existing_feature_with_limitation"
    if any(cue in text for cue in _CONFIG_CUES):
        return "existing_configuration"
    return "needs_clarification"


def _source_links(payload: dict[str, Any]) -> str:
    links = [
        str(source.get("url"))
        for source in payload.get("sources") or []
        if isinstance(source, dict) and source.get("url")
    ]
    return "; ".join(links)


def assess_requirement(
    requirement: RequirementRecord,
    *,
    kb_url: str | None = None,
    top_k: int = 3,
    timeout: float = 10.0,
) -> RequirementRecord:
    """Return a copy tagged with feasibility category and gathered evidence."""
    question = (
        "Does Brilliant Directories support this requirement through existing "
        f"configuration, only with limitations, or does it need custom development? {requirement.description}"
    )
    payload = query_knowledge_brain(question, kb_url=kb_url, top_k=top_k, timeout=timeout)
    if payload is None:
        return requirement.model_copy(
            update={
                "feasibility_category": "needs_clarification",
                "feasibility_evidence": (
                    "Knowledge Brain unavailable; flagged needs_clarification instead "
                    "of guessing feasibility."
                ),
            }
        )

    answer = str(payload.get("answer") or "")
    if (
        not answer.strip()
        or payload.get("needs_human")
        or payload.get("status") == "insufficient_evidence"
    ):
        evidence = (
            "Knowledge Brain returned insufficient evidence"
            if answer.strip()
            else "Knowledge Brain returned an empty answer"
        )
        return requirement.model_copy(
            update={
                "feasibility_category": "needs_clarification",
                "feasibility_evidence": evidence + "; flagged needs_clarification.",
            }
        )

    evidence = answer[:600]
    links = _source_links(payload)
    if links:
        evidence = f"{evidence} | Sources: {links}"
    return requirement.model_copy(
        update={
            "feasibility_category": _classify_answer(answer),
            "feasibility_evidence": evidence,
        }
    )


def assess_requirements(
    requirements: list[RequirementRecord],
    *,
    kb_url: str | None = None,
    top_k: int = 3,
    timeout: float = 10.0,
) -> list[RequirementRecord]:
    """Assess each requirement sequentially; individual failures never abort."""
    assessed: list[RequirementRecord] = []
    for requirement in requirements:
        try:
            assessed.append(
                assess_requirement(
                    requirement, kb_url=kb_url, top_k=top_k, timeout=timeout
                )
            )
        except Exception as exc:  # defensive: one requirement must not stop the run
            assessed.append(
                requirement.model_copy(
                    update={
                        "feasibility_category": "needs_clarification",
                        "feasibility_evidence": f"Feasibility check failed: {exc}",
                    }
                )
            )
    return assessed
