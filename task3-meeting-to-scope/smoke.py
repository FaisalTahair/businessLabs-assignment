"""One-command smoke test: Meeting A -> approve -> Meeting C diff -> send gating.

Run from task3-meeting-to-scope: python smoke.py
"""

from __future__ import annotations

import os
import tempfile
from pathlib import Path

TEMP_DIR = Path(tempfile.mkdtemp(prefix="scope-smoke-"))
os.environ["SCOPE_DB_PATH"] = str(TEMP_DIR / "scopes.db")
os.environ["KNOWLEDGE_BRAIN_URL"] = "http://127.0.0.1:9"

from fastapi.testclient import TestClient  # noqa: E402

from app.main import app  # noqa: E402

client = TestClient(app)

assert client.get("/health").status_code == 200

first = client.post(
    "/projects/proj-website/process",
    json={"meeting_id": "meeting_a_website", "use_claude": False},
)
assert first.status_code == 200, first.text
assert first.json()["version"] == "v1"

approval = client.post(
    "/projects/proj-website/approve",
    json={"reviewer": "Dana Whitfield"},
)
assert approval.status_code == 200, approval.text
assert approval.json()["decision"] == "approved"
print("PASS meeting A processed and approved")

follow_up = client.post(
    "/projects/proj-website/process",
    json={"meeting_id": "meeting_c_followup_a", "use_claude": False},
)
assert follow_up.status_code == 200, follow_up.text
assert follow_up.json()["version"] == "v2"

diff = client.get("/projects/proj-website/diff")
assert diff.status_code == 200, diff.text
report = diff.json()
added = " ".join(item["description"] for item in report["added_requirements"]).lower()
removed = " ".join(item["description"] for item in report["removed_requirements"]).lower()
assert "booking calendar" in added, added
assert "map" in removed, removed
assert report["delivery_date_from"] == "March 15", report["delivery_date_from"]
assert report["delivery_date_to"] == "April 12", report["delivery_date_to"]
assert isinstance(report["net_hours_delta"], (int, float))
print("PASS meeting C diff shows added booking calendar, removed map view, new date")

blocked = client.post("/projects/proj-website/send", json={"version": "v2"})
assert blocked.status_code == 409, blocked.text
print("PASS unapproved revision send is blocked")

second_approval = client.post(
    "/projects/proj-website/approve",
    json={"reviewer": "Dana Whitfield"},
)
assert second_approval.status_code == 200, second_approval.text

sent = client.post(
    "/projects/proj-website/send",
    json={"version": "v2", "recipient": "dana@whitfield.example"},
)
assert sent.status_code == 200, sent.text
assert sent.json()["status"] == "sent"
print("PASS approved revision send succeeds")
