"""Pydantic v2 contracts for meetings-to-scope generation."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


Origin = Literal["explicit", "inferred"]
FeasibilityCategory = Literal[
    "existing_configuration",
    "existing_feature_with_limitation",
    "potential_custom_development",
    "needs_clarification",
]
RequirementStatus = Literal["proposed", "approved", "removed", "changed"]
RequirementPriority = Literal["low", "medium", "high", "critical"]


class RequirementRecord(StrictModel):
    req_id: str = Field(pattern=r"^REQ-\d{3,}$")
    description: str = Field(min_length=1)
    source_passage: str = Field(min_length=1)
    status: RequirementStatus = "proposed"
    priority: RequirementPriority = "medium"
    origin: Origin = "explicit"
    feasibility_category: FeasibilityCategory = "needs_clarification"
    feasibility_evidence: str = ""
    acceptance_criteria: list[str] = Field(default_factory=list)
    dependencies: list[str] = Field(default_factory=list)


class TaskEstimate(StrictModel):
    task_name: str = Field(min_length=1)
    req_id: str = Field(min_length=1)
    low_hours: float = Field(ge=0)
    likely_hours: float = Field(ge=0)
    high_hours: float = Field(ge=0)
    assumptions: list[str] = Field(default_factory=list)
    dependencies: list[str] = Field(default_factory=list)
    reasoning: str = ""


class ScopeDocument(StrictModel):
    project_id: str = Field(min_length=1)
    title: str = Field(min_length=1)
    version: str = "v1"
    generated_at: datetime = Field(
        default_factory=lambda: datetime.now(timezone.utc)
    )
    summary: str = ""
    goals: list[str] = Field(default_factory=list)
    requirements: list[RequirementRecord] = Field(default_factory=list)
    acceptance_criteria: list[str] = Field(default_factory=list)
    out_of_scope: list[str] = Field(default_factory=list)
    assumptions: list[str] = Field(default_factory=list)
    dependencies: list[str] = Field(default_factory=list)
    risks: list[str] = Field(default_factory=list)
    delivery_plan: list[str] = Field(default_factory=list)
    open_questions: list[str] = Field(default_factory=list)
    approval_required: bool = True
    estimates: list[TaskEstimate] = Field(default_factory=list)
    delivery_date: str | None = None

    @property
    def total_likely_hours(self) -> float:
        return round(sum(estimate.likely_hours for estimate in self.estimates), 2)

    def as_sections(self) -> dict[str, object]:
        """Render the ten contract sections of the scope document."""
        return {
            "1_overview": self.summary,
            "2_goals": self.goals,
            "3_requirements": self.requirements,
            "4_acceptance_criteria": self.acceptance_criteria,
            "5_out_of_scope": self.out_of_scope,
            "6_assumptions": self.assumptions,
            "7_dependencies": self.dependencies,
            "8_risks": self.risks,
            "9_delivery_plan": self.delivery_plan,
            "10_approval": {
                "version": self.version,
                "required": self.approval_required,
                "open_questions": self.open_questions,
            },
        }


class ProposalDocument(StrictModel):
    project_id: str = Field(min_length=1)
    client_name: str = Field(min_length=1)
    prepared_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    scope_version: str = "v1"
    overview: str = ""
    deliverables: list[str] = Field(default_factory=list)
    timeline_weeks: int = Field(default=0, ge=0)
    total_likely_hours: float = Field(default=0.0, ge=0)
    hourly_rate: float = Field(default=0.0, ge=0)
    currency: str = "USD"
    tax_rate: float = Field(default=0.0, ge=0)
    subtotal: float = Field(default=0.0, ge=0)
    tax_amount: float = Field(default=0.0, ge=0)
    total: float = Field(default=0.0, ge=0)
    assumptions: list[str] = Field(default_factory=list)
    exclusions: list[str] = Field(default_factory=list)
    next_steps: list[str] = Field(default_factory=list)
    approval_required: bool = True


class ScopeDiffReport(StrictModel):
    project_id: str = Field(min_length=1)
    base_meeting_id: str = Field(min_length=1)
    comparison_meeting_id: str = Field(min_length=1)
    generated_at: datetime = Field(
        default_factory=lambda: datetime.now(timezone.utc)
    )
    added_requirements: list[RequirementRecord] = Field(default_factory=list)
    removed_requirements: list[RequirementRecord] = Field(default_factory=list)
    changed_requirements: list[RequirementRecord] = Field(default_factory=list)
    potentially_out_of_scope: list[str] = Field(default_factory=list)
    added_hours_delta: float = 0.0
    removed_hours_delta: float = 0.0
    net_hours_delta: float = 0.0
    delivery_date_from: str | None = None
    delivery_date_to: str | None = None
    summary: str = ""


class ApprovalRecord(StrictModel):
    project_id: str = Field(min_length=1)
    scope_version: str = Field(min_length=1)
    approver_name: str = Field(min_length=1)
    approver_role: str = ""
    decision: Literal["approved", "rejected", "changes_requested"]
    decided_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    comments: str = ""
