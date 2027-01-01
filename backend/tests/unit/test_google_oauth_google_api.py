"""Unit tests for the Google OAuth HTTP client — request shape and error mapping.

Google's endpoints are stubbed with ``httpx.MockTransport``; nothing leaves the process.
"""

from __future__ import annotations

from urllib.parse import parse_qs

import httpx
import pytest

from integrations.google_oauth import google_api


@pytest.fixture(autouse=True)
def _env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GOOGLE_OAUTH_CLIENT_ID", "client-123.apps.googleusercontent.com")
    monkeypatch.setenv("GOOGLE_OAUTH_CLIENT_SECRET", "client-secret")
    monkeypatch.setenv("GOOGLE_OAUTH_REDIRECT_URI", "https://app.example/api/proxy/api/integrations/google/callback")


def _stub(monkeypatch: pytest.MonkeyPatch, handler) -> list[httpx.Request]:
    seen: list[httpx.Request] = []

    def recording(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return handler(request)

    monkeypatch.setattr(google_api, "_http_client", lambda: httpx.AsyncClient(transport=httpx.MockTransport(recording)))
    return seen


async def test_exchange_posts_code_verifier_and_client_credentials(monkeypatch: pytest.MonkeyPatch):
    seen = _stub(
        monkeypatch,
        lambda _r: httpx.Response(
            200,
            json={
                "access_token": "ya29.access",
                "refresh_token": "1//refresh",
                "expires_in": 3599,
                "scope": "openid email https://www.googleapis.com/auth/drive.readonly",
                "id_token": "header.payload.sig",
            },
        ),
    )

    tokens = await google_api.exchange_code(code="auth-code", code_verifier="verifier-xyz")

    form = parse_qs(seen[0].content.decode())
    assert str(seen[0].url) == google_api.TOKEN_URL
    assert form["grant_type"] == ["authorization_code"]
    assert form["code"] == ["auth-code"]
    assert form["code_verifier"] == ["verifier-xyz"]
    assert form["client_id"] == ["client-123.apps.googleusercontent.com"]
    assert form["redirect_uri"] == ["https://app.example/api/proxy/api/integrations/google/callback"]
    assert tokens.refresh_token == "1//refresh"
    assert tokens.scopes == ["openid", "email", "https://www.googleapis.com/auth/drive.readonly"]


async def test_exchange_error_response_raises(monkeypatch: pytest.MonkeyPatch):
    _stub(monkeypatch, lambda _r: httpx.Response(400, json={"error": "invalid_grant"}))

    with pytest.raises(google_api.GoogleOAuthError, match="invalid_grant"):
        await google_api.exchange_code(code="stale", code_verifier="v")


async def test_exchange_network_failure_raises(monkeypatch: pytest.MonkeyPatch):
    def boom(_r):
        raise httpx.ConnectError("unreachable")

    _stub(monkeypatch, boom)

    with pytest.raises(google_api.GoogleOAuthError):
        await google_api.exchange_code(code="c", code_verifier="v")


async def test_revoke_posts_the_token(monkeypatch: pytest.MonkeyPatch):
    seen = _stub(monkeypatch, lambda _r: httpx.Response(200))

    assert await google_api.revoke_token("1//refresh") is True
    assert str(seen[0].url) == google_api.REVOKE_URL
    assert parse_qs(seen[0].content.decode())["token"] == ["1//refresh"]


async def test_revoke_failure_is_reported_not_raised(monkeypatch: pytest.MonkeyPatch):
    _stub(monkeypatch, lambda _r: httpx.Response(400, json={"error": "invalid_token"}))

    assert await google_api.revoke_token("already-revoked") is False


def test_authorization_url_requests_offline_read_only_drive_with_pkce():
    url = httpx.URL(google_api.authorization_url(state="signed-state", code_challenge="challenge-abc"))
    params = dict(url.params)

    assert str(url).startswith(google_api.AUTH_URL)
    assert params["client_id"] == "client-123.apps.googleusercontent.com"
    assert params["response_type"] == "code"
    assert set(params["scope"].split()) == {"openid", "email", google_api.DRIVE_READONLY_SCOPE}
    assert params["access_type"] == "offline"
    assert params["prompt"] == "consent"
    # Never fold earlier grants (e.g. cloud-platform) into this one.
    assert "include_granted_scopes" not in params
    assert params["code_challenge"] == "challenge-abc"
    assert params["code_challenge_method"] == "S256"
    assert params["state"] == "signed-state"


async def test_refresh_posts_the_refresh_token_grant(monkeypatch: pytest.MonkeyPatch):
    seen = _stub(monkeypatch, lambda _r: httpx.Response(200, json={"access_token": "ya29.new", "expires_in": 3599}))

    tokens = await google_api.refresh_access_token("1//refresh")

    form = parse_qs(seen[0].content.decode())
    assert str(seen[0].url) == google_api.TOKEN_URL
    assert form["grant_type"] == ["refresh_token"]
    assert form["refresh_token"] == ["1//refresh"]
    assert form["client_id"] == ["client-123.apps.googleusercontent.com"]
    assert (tokens.access_token, tokens.expires_in, tokens.refresh_token) == ("ya29.new", 3599, None)


async def test_refresh_error_carries_googles_error_code(monkeypatch: pytest.MonkeyPatch):
    _stub(monkeypatch, lambda _r: httpx.Response(400, json={"error": "invalid_grant"}))

    with pytest.raises(google_api.GoogleOAuthError) as excinfo:
        await google_api.refresh_access_token("1//revoked")

    assert excinfo.value.code == "invalid_grant"


def test_token_response_repr_never_shows_tokens():
    tokens = google_api.TokenResponse(access_token="ya29.secret", refresh_token="1//secret", expires_in=1)

    assert "secret" not in repr(tokens)
