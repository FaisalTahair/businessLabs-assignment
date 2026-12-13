"""FastAPI application for the Task 1 Knowledge Brain."""

from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Query, status
from fastapi.middleware.cors import CORSMiddleware

from ingestion.crawler import run_ingestion

from . import db, escalations, rag
from .config import settings
from .schemas import (
    EscalationCreateRequest,
    EscalationResolveRequest,
    HealthResponse,
    IngestionRunRequest,
    IngestionRunResponse,
    QueryRequest,
    QueryResponse,
    SourceItem,
)

API_VERSION = "0.1.0"


@asynccontextmanager
async def lifespan(_: FastAPI):
    db.init_db(settings.db_path)
    yield


app = FastAPI(
    title="Task 1 Knowledge Brain",
    description="Knowledge ingestion and retrieval API foundation.",
    version=API_VERSION,
    lifespan=lifespan,
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/health", response_model=HealthResponse, tags=["system"])
def health() -> HealthResponse:
    if not db.is_healthy(settings.db_path):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Database unavailable",
        )
    return HealthResponse(status="ok", database="connected", version=API_VERSION)


@app.post(
    "/ingestion/run",
    response_model=IngestionRunResponse,
    tags=["ingestion"],
)
def run_ingestion_endpoint(payload: IngestionRunRequest) -> IngestionRunResponse:
    try:
        result = run_ingestion(
            settings,
            urls=[str(url) for url in payload.urls] or None,
            sitemap_url=str(payload.sitemap_url) if payload.sitemap_url else None,
            max_pages=payload.max_pages,
            force_reprocess=payload.force_reprocess,
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Ingestion pipeline failed: {exc}",
        ) from exc

    return IngestionRunResponse(
        run_id=result.run_id,
        status="completed",
        urls_queued=result.urls_queued,
        added=result.added,
        updated=result.updated,
        removed=result.removed,
        failed=result.failed,
        resumed=result.resumed,
    )


@app.get("/ingestion/status", tags=["ingestion"])
def ingestion_status(
    run_id: str | None = Query(default=None, description="Filter by ingestion run ID"),
) -> list[dict[str, object]]:
    with db.get_connection(settings.db_path) as connection:
        if run_id is None:
            rows = connection.execute(
                "SELECT * FROM ingestion_manifest ORDER BY id DESC LIMIT 50"
            ).fetchall()
        else:
            rows = connection.execute(
                "SELECT * FROM ingestion_manifest WHERE run_id = ? ORDER BY id",
                (run_id,),
            ).fetchall()

    if run_id is not None and not rows:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Ingestion run not found",
        )
    return [dict(row) for row in rows]


@app.post("/query", response_model=QueryResponse, tags=["retrieval"])
def query(payload: QueryRequest) -> QueryResponse:
    result = rag.answer_question(payload.question, top_k=payload.top_k)
    return QueryResponse(
        answer=result.answer,
        sources=[SourceItem(**source) for source in result.sources],
        escalated=result.needs_human,
        status=result.status,
        needs_human=result.needs_human,
    )


@app.post(
    "/escalations",
    status_code=status.HTTP_201_CREATED,
    tags=["escalations"],
)
def create_escalation(payload: EscalationCreateRequest) -> dict[str, object]:
    escalation_id = escalations.create_escalation(payload.question, payload.reason)
    return {"escalation_id": escalation_id, "status": "open"}


@app.post("/escalations/{escalation_id}/resolve", tags=["escalations"])
def resolve_escalation(
    escalation_id: int,
    payload: EscalationResolveRequest,
) -> dict[str, object]:
    try:
        return escalations.resolve_escalation(escalation_id, payload.resolution)
    except escalations.EscalationNotFound as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Escalation not found",
        ) from exc
    except escalations.EscalationAlreadyResolved as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Escalation is already resolved",
        ) from exc
