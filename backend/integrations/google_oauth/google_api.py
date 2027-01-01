"""Thin client for Google's OAuth 2.0 endpoints: consent URL, code exchange, id_token, revoke.

Only this module talks to Google, so the routes can be tested with it stubbed.
Never log token values — errors carry Google's error code only.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from urllib.parse import urlencode

import httpx
from google.auth.transport import requests as google_requests
from google.oauth2 import id_token

from integrations.google_oauth import config, products

AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
REVOKE_URL = "https://oauth2.googleapis.com/revoke"
DRIVE_READONLY_SCOPE = products.DRIVE_READONLY
# The scopes connect requests, and the most a stored grant may carry, come from
# the enabled products (products.requested_scopes / allowed_grant_scopes).
# Anything else, such as ``cloud-platform``, is refused at the callback: a
# stored refresh token must never be able to do more than those products need.
_TIMEOUT_SECONDS = 10.0


class GoogleOAuthError(RuntimeError):
    """Google rejected the request, or could not be reached.

    ``code`` is Google's OAuth error code (e.g. ``invalid_grant``), or ``None``
    when Google was not reached — callers tell a revocation from a blip by it.
    """

    def __init__(self, message: str, *, code: str | None = None) -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True, repr=False)
class TokenResponse:
    access_token: str
    refresh_token: str | None
    expires_in: int
    scopes: list[str] = field(default_factory=list)
    id_token: str | None = None

    def __repr__(self) -> str:  # keep tokens out of logs and tracebacks
        return f"TokenResponse(scopes={self.scopes!r}, expires_in={self.expires_in})"


def _http_client() -> httpx.AsyncClient:
    return httpx.AsyncClient(timeout=_TIMEOUT_SECONDS)


def authorization_url(*, state: str, code_challenge: str) -> str:
    params = {
        "client_id": config.client_id(),
        "redirect_uri": config.redirect_uri(),
        "response_type": "code",
        "scope": " ".join(products.requested_scopes()),
        "access_type": "offline",
        "prompt": "consent",
        # No include_granted_scopes: it folds every scope the person ever gave
        # this OAuth client into the new grant. A dev OAuth client came back
        # with `cloud-platform`, so the stored refresh token could reach all of
        # Google Cloud as that person. Google documents drive.readonly as
        # sufficient for the Drive MCP read tools.
        "code_challenge": code_challenge,
        "code_challenge_method": "S256",
        "state": state,
    }
    return f"{AUTH_URL}?{urlencode(params)}"


async def exchange_code(*, code: str, code_verifier: str) -> TokenResponse:
    return await _token_request(
        "code exchange",
        {
            "grant_type": "authorization_code",
            "code": code,
            "code_verifier": code_verifier,
            "client_id": config.client_id(),
            "client_secret": config.client_secret(),
            "redirect_uri": config.redirect_uri(),
        },
    )


async def refresh_access_token(refresh_token: str) -> TokenResponse:
    """Trade a stored refresh token for a fresh access token (``invalid_grant`` = revoked/expired)."""
    return await _token_request(
        "refresh",
        {
            "grant_type": "refresh_token",
            "refresh_token": refresh_token,
            "client_id": config.client_id(),
            "client_secret": config.client_secret(),
        },
    )


async def _token_request(what: str, form: dict[str, str]) -> TokenResponse:
    try:
        async with _http_client() as client:
            res = await client.post(TOKEN_URL, data=form)
    except httpx.HTTPError as exc:
        raise GoogleOAuthError(f"token endpoint unreachable: {type(exc).__name__}") from exc
    if res.status_code != 200:
        code = _error_code(res)
        raise GoogleOAuthError(f"{what} failed: {code}", code=code)

    body = res.json()
    return TokenResponse(
        access_token=body["access_token"],
        refresh_token=body.get("refresh_token"),
        expires_in=int(body.get("expires_in", 0)),
        scopes=body.get("scope", "").split(),
        id_token=body.get("id_token"),
    )


async def verify_id_token(token: str) -> dict:
    """Verify signature, issuer and audience (our client id). Returns the claims."""
    try:
        return await asyncio.to_thread(
            id_token.verify_oauth2_token, token, google_requests.Request(), audience=config.client_id()
        )
    except ValueError as exc:
        raise GoogleOAuthError(f"id_token invalid: {exc}") from exc


async def revoke_token(token: str) -> bool:
    """Revoke a grant at Google. Returns False instead of raising — callers forget the grant either way."""
    try:
        async with _http_client() as client:
            res = await client.post(REVOKE_URL, data={"token": token})
    except httpx.HTTPError:
        return False
    return res.status_code == 200


def _error_code(res: httpx.Response) -> str:
    try:
        return str(res.json().get("error", res.status_code))
    except ValueError:
        return str(res.status_code)
