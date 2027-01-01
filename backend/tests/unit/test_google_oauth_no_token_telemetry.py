"""Google tokens never reach logs or traces.

The design mandates an explicit check rather than relying on "OTel GenAI capture
covers prompts/responses, not transport headers". Three tripwires:

1. The whole token lifecycle — connect, callback, refresh, the per-call header,
   disconnect — run with every logger at DEBUG: no token appears in any record.
2. The MCP observability tagger only ever stamps server_id / has_ui on the span,
   never anything derived from the toolset's connection or headers.
3. ADK's own MCP code has no logging call that mentions headers — a google-adk
   bump that adds one fails here instead of leaking bearers into Cloud Logging.
"""

from __future__ import annotations

import base64
import logging
import os
import re
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import parse_qs, urlparse

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import db.firestore as fs
from auth import User, get_current_user
from db.firestore_inmemory import InMemoryFirestoreClient
from integrations.google_oauth import google_api
from integrations.google_oauth.broker import token_broker

_REFRESH = "1//SECRET-REFRESH-TOKEN-do-not-log"
_ACCESS = "ya29.SECRET-ACCESS-TOKEN-do-not-log"
_ALICE = User(uid="user_a", email="alice@example.com", domain="example.com", email_verified=True)


@pytest.fixture(autouse=True)
def _env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GOOGLE_OAUTH_CLIENT_ID", "client-123.apps.googleusercontent.com")
    monkeypatch.setenv("GOOGLE_OAUTH_CLIENT_SECRET", "client-secret")
    monkeypatch.setenv("GOOGLE_OAUTH_STATE_SECRET", "test-state-secret-at-least-32-bytes-long")
    monkeypatch.setenv("GOOGLE_TOKEN_ENC_KEY", base64.b64encode(os.urandom(32)).decode())
    monkeypatch.setenv("GOOGLE_OAUTH_REDIRECT_URI", "http://localhost:3456/api/proxy/api/integrations/google/callback")
    monkeypatch.setattr(fs, "_client", InMemoryFirestoreClient())


@pytest.fixture()
def fake_google(monkeypatch: pytest.MonkeyPatch) -> None:
    async def exchange_code(*, code, code_verifier):
        return google_api.TokenResponse(
            access_token=_ACCESS,
            refresh_token=_REFRESH,
            expires_in=3600,
            scopes=["openid", "email", google_api.DRIVE_READONLY_SCOPE],
            id_token="id.token",
        )

    async def verify_id_token(_token):
        return {"email": _ALICE.email, "email_verified": True, "hd": "example.com"}

    async def refresh_access_token(_refresh):
        return google_api.TokenResponse(access_token=_ACCESS, refresh_token=None, expires_in=3600)

    async def revoke_token(_token):
        return True

    monkeypatch.setattr(google_api, "exchange_code", exchange_code)
    monkeypatch.setattr(google_api, "verify_id_token", verify_id_token)
    monkeypatch.setattr(google_api, "refresh_access_token", refresh_access_token)
    monkeypatch.setattr(google_api, "revoke_token", revoke_token)


async def test_the_token_lifecycle_never_logs_a_token(fake_google, caplog: pytest.LogCaptureFixture):
    from integrations.google_oauth.broker import TokenNotPreflighted
    from integrations.google_oauth.routes import router

    caplog.set_level(logging.DEBUG)
    app = FastAPI()
    app.include_router(router)
    app.dependency_overrides[get_current_user] = lambda: _ALICE
    client = TestClient(app, follow_redirects=False)

    auth_url = client.get("/api/integrations/google/connect").json()["authUrl"]
    state = parse_qs(urlparse(auth_url).query)["state"][0]
    client.get("/api/integrations/google/callback", params={"code": "c", "state": state})
    token_broker.forget("user_a")
    await token_broker.ensure_fresh("user_a")
    headers = token_broker.headers_for(SimpleNamespace(user_id="user_a"))
    with pytest.raises(TokenNotPreflighted):
        token_broker.headers_for(SimpleNamespace(user_id="someone_else"))
    client.delete("/api/integrations/google")

    assert headers == {"Authorization": f"Bearer {_ACCESS}"}  # the lifecycle really ran
    assert caplog.records, "expected the flow to log something"
    for record in caplog.records:
        text = record.getMessage() + (record.exc_text or "")
        assert _REFRESH not in text and _ACCESS not in text, f"token leaked via {record.name}: {text[:120]}"


def test_the_mcp_tagger_stamps_only_server_id_and_ui_flag(monkeypatch: pytest.MonkeyPatch):
    from adk import mcp_observability
    from tools.mcp import registry

    toolset = registry._build_toolset(
        "google-drive",
        {
            "url": "https://drivemcp.googleapis.com/mcp/v1",
            "auth": {"mode": "per_user_google_oauth"},
            "tool_filter": ["search_files"],
        },
    )
    tool = SimpleNamespace(name="search_files", _aitana_mcp_server_id="google-drive", _mcp_toolset=toolset)
    stamped: list[tuple[str, object]] = []
    monkeypatch.setattr(mcp_observability, "_safe_set_attribute", lambda k, v: stamped.append((k, v)))

    mcp_observability.make_mcp_before_tool_callback()(tool, {"query": "x"}, None)
    mcp_observability.make_mcp_after_tool_callback()(tool, {"query": "x"}, None, {"content": []})

    assert {value for _key, value in stamped} == {"google-drive"}


# Header-mentioning ADK log lines reviewed and found to log NO header value. Exact line text, so any
# edit to one re-trips the guard. Add only after reading the call: the message must be a constant.
_REVIEWED_HEADER_LOG_LINES = {
    # google-adk 2.12.0, mcp_session_manager.py (ADC injection skipped because a bearer is already set).
    # Constant string, no argument — reviewed 2026-11-22 when merging dev's ADK 2 upgrade.
    "logger.debug('Authorization header already present, not overwriting')",
}


def test_adks_mcp_code_never_logs_headers():
    import google.adk.tools.mcp_tool as mcp_tool_pkg

    offenders = []
    for source in Path(mcp_tool_pkg.__file__).parent.glob("*.py"):
        for lineno, line in enumerate(source.read_text(encoding="utf-8").splitlines(), 1):
            if line.strip() in _REVIEWED_HEADER_LOG_LINES:
                continue
            if re.search(r"\b(logger|logging|log)\.\w+\(", line) and "header" in line.lower():
                offenders.append(f"{source.name}:{lineno}: {line.strip()}")

    assert not offenders, (
        "google-adk's MCP code now logs something header-related — per-user bearers ride "
        f"in those headers. Review before upgrading: {offenders}"
    )
