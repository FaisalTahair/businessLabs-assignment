"""Pydantic request and response contracts for the Knowledge Brain API."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, HttpUrl


class APIModel(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")


class SourceItem(APIModel):
    title: str = Field(min_length=1)
    url: str = Field(min_length=1)
    snippet: str = ""
    score: float | None = Field(default=None, ge=0.0, le=1.0)


class QueryRequest(APIModel):
    question: str = Field(min_length=1, max_length=4000)
    top_k: int = Field(default=5, ge=1, le=20)


class QueryResponse(APIModel):
    answer: str
    sources: list[SourceItem] = Field(default_factory=list)
    escalated: bool = False
    status: str = "ok"
    needs_human: bool = False


class IngestionRunRequest(APIModel):
    urls: list[HttpUrl] = Field(default_factory=list, max_length=100)
    sitemap_url: HttpUrl | None = None
    max_pages: int | None = Field(default=None, ge=1)
    force_reprocess: bool = False


class IngestionRunResponse(APIModel):
    run_id: str
    status: str
    urls_queued: int
    added: int = 0
    updated: int = 0
    removed: int = 0
    failed: int = 0
    resumed: int = 0


class EscalationCreateRequest(APIModel):
    question: str = Field(min_length=1, max_length=4000)
    reason: str | None = Field(default=None, max_length=2000)


class EscalationResolveRequest(APIModel):
    resolution: str = Field(min_length=1, max_length=4000)


class HealthResponse(APIModel):
    status: Literal["ok", "degraded"]
    database: Literal["connected", "unavailable"]
    version: str
