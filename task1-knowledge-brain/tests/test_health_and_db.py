"""Foundation tests for the Knowledge Brain database and API contracts."""

from __future__ import annotations

import sys
from dataclasses import replace
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

TASK_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(TASK_ROOT))

from app import db, main, rag  # noqa: E402
from app.schemas import QueryResponse  # noqa: E402


@pytest.fixture()
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(
        main,
        "settings",
        replace(main.settings, db_path=tmp_path / "test.db"),
    )
    monkeypatch.setattr(
        rag,
        "default_settings",
        replace(rag.default_settings, db_path=tmp_path / "test.db"),
    )
    with TestClient(main.app) as test_client:
        yield test_client


def test_init_db_creates_required_tables(tmp_path: Path) -> None:
    db_path = tmp_path / "test.db"
    db.init_db(db_path)

    with db.get_connection(db_path) as connection:
        tables = {
            row["name"]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            )
        }

    assert {
        "ingestion_manifest",
        "articles",
        "article_images",
        "chunks",
        "escalations",
    } <= tables


def test_health_returns_service_and_database_status(client: TestClient) -> None:
    response = client.get("/health")

    assert response.status_code == 200
    assert response.json() == {
        "status": "ok",
        "database": "connected",
        "version": main.API_VERSION,
    }


def test_query_returns_query_response_schema(client: TestClient) -> None:
    response = client.post("/query", json={"question": "What is in the knowledge base?"})

    assert response.status_code == 200
    body = QueryResponse.model_validate(response.json())
    assert body.status == "insufficient_evidence"
    assert body.sources == []
    assert body.escalated is True
    assert body.needs_human is True

    invalid = client.post("/query", json={"question": ""})
    assert invalid.status_code == 422
