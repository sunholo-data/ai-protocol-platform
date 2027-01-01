"""Tests for `aiplatform google` subcommands."""

from __future__ import annotations

import json

import httpx
import respx
from click.testing import CliRunner

from aiplatform.cli import main

BASE = "http://localhost:1956"
STATUS_URL = f"{BASE}/api/integrations/google/status"
CONNECT_URL = f"{BASE}/api/integrations/google/connect"


def _invoke(*args: str):
    return CliRunner().invoke(main, ["--env", "local", "google", *args])


@respx.mock
def test_status_connected_shows_email_and_scopes() -> None:
    route = respx.get(STATUS_URL).mock(
        return_value=httpx.Response(
            200,
            json={
                "connected": True,
                "googleEmail": "user@example.com",
                "scopes": ["openid", "https://www.googleapis.com/auth/drive.readonly"],
                "status": "active",
            },
        )
    )
    result = _invoke("status")
    assert result.exit_code == 0, result.output
    assert route.calls.last.request.headers["Authorization"] == "Bearer test-token-123"
    assert "active" in result.output
    assert "connected:    yes" in result.output
    assert "user@example.com" in result.output
    assert "drive.readonly" in result.output
    assert "aiplatform google connect" not in result.output


@respx.mock
def test_status_lists_products_and_points_at_reconnect_for_missing_ones() -> None:
    respx.get(STATUS_URL).mock(
        return_value=httpx.Response(
            200,
            json={
                "connected": True,
                "googleEmail": "user@example.com",
                "scopes": ["openid", "https://www.googleapis.com/auth/drive.readonly"],
                "status": "active",
                "products": [
                    {"key": "drive", "label": "Google Drive (read)", "state": "active"},
                    {"key": "calendar", "label": "Google Calendar", "state": "missing_scopes"},
                ],
            },
        )
    )
    result = _invoke("status")
    assert result.exit_code == 0, result.output
    assert "Google Drive (read): on" in result.output
    assert "Google Calendar: not granted" in result.output
    assert "aiplatform google connect" in result.output


@respx.mock
def test_status_all_products_granted_needs_no_next_step() -> None:
    respx.get(STATUS_URL).mock(
        return_value=httpx.Response(
            200,
            json={
                "connected": True,
                "googleEmail": "user@example.com",
                "scopes": [],
                "status": "active",
                "products": [{"key": "drive", "label": "Google Drive (read)", "state": "active"}],
            },
        )
    )
    result = _invoke("status")
    assert result.exit_code == 0, result.output
    assert "Google Drive (read): on" in result.output
    assert "aiplatform google connect" not in result.output


@respx.mock
def test_status_not_connected_points_at_connect() -> None:
    respx.get(STATUS_URL).mock(
        return_value=httpx.Response(
            200, json={"connected": False, "googleEmail": None, "scopes": [], "status": "not_connected"}
        )
    )
    result = _invoke("status")
    assert result.exit_code == 0, result.output
    assert "not_connected" in result.output
    assert "connected:    no" in result.output
    assert "aiplatform google connect" in result.output


@respx.mock
def test_status_incomplete_explains_missing_permissions() -> None:
    respx.get(STATUS_URL).mock(
        return_value=httpx.Response(
            200,
            json={"connected": False, "googleEmail": "user@example.com", "scopes": ["openid"], "status": "incomplete"},
        )
    )
    result = _invoke("status")
    assert result.exit_code == 0, result.output
    assert "incomplete" in result.output
    assert "leave the permissions ticked" in result.output


@respx.mock
def test_status_json_prints_raw_payload() -> None:
    payload = {"connected": False, "googleEmail": None, "scopes": [], "status": "not_connected"}
    respx.get(STATUS_URL).mock(return_value=httpx.Response(200, json=payload))
    result = _invoke("status", "--json")
    assert result.exit_code == 0, result.output
    assert json.loads(result.output) == payload


@respx.mock
def test_status_backend_error_is_visible() -> None:
    respx.get(STATUS_URL).mock(return_value=httpx.Response(401, json={"detail": "Invalid token"}))
    result = _invoke("status")
    assert result.exit_code != 0
    assert "401" in result.output
    assert "Invalid token" in result.output


@respx.mock
def test_connect_prints_consent_url() -> None:
    auth_url = "https://accounts.google.com/o/oauth2/v2/auth?client_id=x&state=abc"
    route = respx.get(CONNECT_URL).mock(return_value=httpx.Response(200, json={"authUrl": auth_url}))
    result = _invoke("connect")
    assert result.exit_code == 0, result.output
    assert route.called
    assert auth_url in result.output.splitlines()


@respx.mock
def test_connect_unverified_email_403_is_visible() -> None:
    respx.get(CONNECT_URL).mock(
        return_value=httpx.Response(403, json={"detail": "Connecting Google requires a verified email"})
    )
    result = _invoke("connect")
    assert result.exit_code != 0
    assert "403" in result.output
    assert "verified email" in result.output


@respx.mock
def test_connect_missing_auth_url_fails_loudly() -> None:
    respx.get(CONNECT_URL).mock(return_value=httpx.Response(200, json={}))
    result = _invoke("connect")
    assert result.exit_code != 0
    assert "no authUrl" in result.output


@respx.mock
def test_non_json_response_is_a_clear_error_not_a_traceback() -> None:
    respx.get(STATUS_URL).mock(return_value=httpx.Response(200, text="<html>frontend</html>"))
    result = _invoke("status")
    assert result.exit_code == 1, result.output
    assert "did not return a JSON object" in result.output
    assert not isinstance(result.exception, AttributeError)
