"""POST /api/skills with a body the request schema accepts but SkillConfig
rejects (empty description, a name that slugifies to a reserved word) must be
a 422 saying why — it used to escape as a bare 500 (found when a machine
principal created a skill with {"name": "x"})."""

from __future__ import annotations

from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from auth import get_current_user
from auth.firebase_auth import User
from skills.routes import router


def _client() -> TestClient:
    app = FastAPI()
    app.include_router(router)
    app.dependency_overrides[get_current_user] = lambda: User(uid="u1", email="a@b.com", domain="b.com")
    return TestClient(app)


def test_missing_description_is_422_not_500():
    with patch("skills.routes.unique_slug", side_effect=lambda uid, base, **kw: base):
        resp = _client().post("/api/skills", json={"name": "A good name"})
    assert resp.status_code == 422
    body = resp.json()["detail"]
    assert body["code"] == "SKILL_INVALID"
    assert "description" in body["message"]


def test_one_character_name_no_longer_hits_the_reserved_slug():
    with patch("skills.routes.unique_slug", side_effect=lambda uid, base, **kw: base):
        resp = _client().post("/api/skills", json={"name": "x"})
    # Still invalid (no description) — but not because of the slug.
    assert resp.status_code == 422
    assert "reserved" not in resp.json()["detail"]["message"]


# === Tools this deployment doesn't offer (template-tool-availability.md) ===


def test_create_refuses_a_tool_this_deployment_does_not_offer(monkeypatch):
    monkeypatch.delenv("LOCAL_MODE", raising=False)
    monkeypatch.setenv("TOOL_PACKS", "")
    resp = _client().post(
        "/api/skills",
        json={
            "name": "Contracts",
            "description": "Reads contracts.",
            "skillMetadata": {"tools": ["google_search", "extract_ppa_clauses"]},
        },
    )
    assert resp.status_code == 422
    detail = resp.json()["detail"]
    assert detail["code"] == "TOOL_UNAVAILABLE"
    assert set(detail["tools"]) == {"extract_ppa_clauses"}
    assert "extract_ppa_clauses" in detail["message"]


def test_update_keeps_a_hidden_tool_already_on_the_skill(monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import MagicMock

    monkeypatch.delenv("LOCAL_MODE", raising=False)
    monkeypatch.setenv("TOOL_PACKS", "")
    existing = MagicMock()
    existing.skill_metadata = SimpleNamespace(tools=["extract_ppa_clauses"])
    existing.model_dump.return_value = {}
    app = FastAPI()
    app.include_router(router)
    app.dependency_overrides[get_current_user] = lambda: User(uid="u1", email="a@b.com", domain="b.com")

    @app.middleware("http")
    async def _access(request, call_next):
        request.state.access = MagicMock(can_access_skill=lambda _c: True)
        return await call_next(request)

    client = TestClient(app, raise_server_exceptions=False)
    with (
        patch("skills.routes.skill_config.get_skill", return_value=existing),
        patch("skills.routes._can_edit", return_value=True),
        patch("skills.routes.skill_config.update_skill", side_effect=RuntimeError("reached the write")),
    ):
        kept = client.put("/api/skills/s1", json={"skillMetadata": {"tools": ["extract_ppa_clauses", "google_search"]}})
        added = client.put(
            "/api/skills/s1", json={"skillMetadata": {"tools": ["extract_ppa_clauses", "map_ppa_obligations"]}}
        )

    # The kept tool passes the check and reaches the write (stubbed to raise).
    assert kept.status_code == 500
    assert added.status_code == 422
    assert set(added.json()["detail"]["tools"]) == {"map_ppa_obligations"}
