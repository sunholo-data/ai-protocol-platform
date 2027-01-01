"""API tests for GET /api/tools — unauthenticated tool catalog endpoint."""

from __future__ import annotations

from fastapi import FastAPI
from fastapi.testclient import TestClient

from adk.tool_availability import offered_catalog
from adk.tools import catalog_tool_names, known_tool_names
from protocols.tools_route import router

app = FastAPI()
app.include_router(router)
client = TestClient(app)


def _offered() -> set[str]:
    return {e["name"] for e in offered_catalog()}


class TestGetTools:
    def test_returns_200_without_auth(self):
        response = client.get("/api/tools")
        assert response.status_code == 200

    def test_response_has_tools_list(self):
        response = client.get("/api/tools")
        data = response.json()
        assert "tools" in data
        assert isinstance(data["tools"], list)
        assert len(data["tools"]) >= 6

    def test_each_tool_has_required_fields(self):
        response = client.get("/api/tools")
        data = response.json()
        required = {"name", "label", "description", "category"}
        for tool in data["tools"]:
            missing = required - set(tool.keys())
            assert not missing, f"tool {tool.get('name')!r} missing fields: {missing}"

    def test_tool_names_are_unique(self):
        response = client.get("/api/tools")
        names = [t["name"] for t in response.json()["tools"]]
        assert len(names) == len(set(names))

    def test_every_catalog_tool_is_resolvable(self):
        """Guard: a rename in TOOL_REGISTRY / _MODEL_AWARE must not orphan a
        picker entry. Every catalog name must be a tool the resolver accepts."""
        orphans = catalog_tool_names() - known_tool_names()
        assert not orphans, f"catalog tools not resolvable by agent: {orphans}"


class TestCallerFilteredCatalog:
    """An authenticated caller sees only the tools its tool_permissions allow —
    the same rule enforced at call time — so an agent authoring skills isn't
    told it has tools that would be refused."""

    def test_authenticated_caller_gets_only_permitted_tools(self, monkeypatch):
        from unittest.mock import AsyncMock, patch

        from auth.firebase_auth import User

        caller = User(uid="machine:agent", email="agent@machine.local", domain="machine.local", auth_mode="machine")
        allowed = {"google_search", "url_processing"}
        with (
            patch("auth.get_current_user", AsyncMock(return_value=caller)),
            patch("auth.permissions.can_use_tool", side_effect=lambda email, domain, name: name in allowed),
        ):
            response = client.get("/api/tools", headers={"Authorization": "Bearer t"})
        assert response.status_code == 200
        assert {t["name"] for t in response.json()["tools"]} == allowed & _offered()

    def test_bad_credentials_fall_back_to_the_public_catalog(self):
        from unittest.mock import AsyncMock, patch

        from fastapi import HTTPException

        with patch("auth.get_current_user", AsyncMock(side_effect=HTTPException(status_code=401))):
            response = client.get("/api/tools", headers={"Authorization": "Bearer nope"})
        assert response.status_code == 200
        assert {t["name"] for t in response.json()["tools"]} == _offered()


class TestDeploymentAvailability:
    """The route serves what THIS deployment offers (adk/tool_availability.py):
    a pack it hasn't enabled, or a service it doesn't run, never reaches the
    picker — docs/design/template/template-tool-availability.md."""

    def test_packs_off_hides_pack_tools(self, monkeypatch):
        monkeypatch.delenv("LOCAL_MODE", raising=False)
        monkeypatch.setenv("TOOL_PACKS", "")
        names = {t["name"] for t in client.get("/api/tools").json()["tools"]}
        assert "extract_ppa_clauses" not in names
        assert "google_search" in names

    def test_enabled_pack_is_listed(self, monkeypatch):
        monkeypatch.setenv("TOOL_PACKS", "energy")
        names = {t["name"] for t in client.get("/api/tools").json()["tools"]}
        assert {"extract_ppa_clauses", "compare_ppa_contracts", "map_ppa_obligations"} <= names

    def test_tool_hide_drops_a_core_tool(self, monkeypatch):
        monkeypatch.setenv("TOOL_HIDE", "google_search")
        names = {t["name"] for t in client.get("/api/tools").json()["tools"]}
        assert "google_search" not in names

    def test_availability_fields_stay_server_side(self, monkeypatch):
        monkeypatch.setenv("TOOL_PACKS", "*")
        for tool in client.get("/api/tools").json()["tools"]:
            assert set(tool) == {"name", "label", "description", "category"}
