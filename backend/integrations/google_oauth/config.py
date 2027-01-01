"""Environment-backed configuration for the Google OAuth integration.

Every value is read at call time, not import time, so the module imports
cleanly in tests and tooling. A missing value raises
``GoogleOAuthNotConfigured`` — the routes turn that into a visible 503 /
``connect_error=not_configured`` rather than a half-working flow.

The four secrets are mounted from Secret Manager behind the
``_ENABLE_GOOGLE_DRIVE`` cloudbuild flag. The redirect URI must match
the URI registered on the OAuth client exactly, so it comes from configuration
(see ``redirect_uri``), never from request headers.
"""

from __future__ import annotations

import base64
import binascii
import os

CLIENT_ID_ENV = "GOOGLE_OAUTH_CLIENT_ID"
CLIENT_SECRET_ENV = "GOOGLE_OAUTH_CLIENT_SECRET"
STATE_SECRET_ENV = "GOOGLE_OAUTH_STATE_SECRET"
TOKEN_ENC_KEY_ENV = "GOOGLE_TOKEN_ENC_KEY"
REDIRECT_URI_ENV = "GOOGLE_OAUTH_REDIRECT_URI"
PUBLIC_BASE_URL_ENV = "PUBLIC_BASE_URL"
CALLBACK_PROXY_PATH = "/api/proxy/api/integrations/google/callback"


class GoogleOAuthNotConfigured(RuntimeError):
    """A required Google OAuth setting is absent or malformed in this environment."""


def _require(name: str) -> str:
    value = os.environ.get(name, "")
    if not value:
        raise GoogleOAuthNotConfigured(f"{name} is not set — Google Drive connect is unavailable in this environment")
    return value


def client_id() -> str:
    return _require(CLIENT_ID_ENV)


def client_secret() -> str:
    return _require(CLIENT_SECRET_ENV)


def state_secret() -> str:
    return _require(STATE_SECRET_ENV)


def redirect_uri() -> str:
    """The callback URL registered on the OAuth client — must match it exactly.

    ``GOOGLE_OAUTH_REDIRECT_URI`` wins (local dev, custom domains). Otherwise
    it is derived from ``PUBLIC_BASE_URL``, the deployed frontend origin, since
    the callback is reached through the frontend proxy.
    """
    explicit = os.environ.get(REDIRECT_URI_ENV, "")
    if explicit:
        return explicit
    public_base = os.environ.get(PUBLIC_BASE_URL_ENV, "").rstrip("/")
    if public_base:
        return f"{public_base}{CALLBACK_PROXY_PATH}"
    raise GoogleOAuthNotConfigured(
        f"{REDIRECT_URI_ENV} (or {PUBLIC_BASE_URL_ENV}) is not set — Google Drive connect is unavailable in this "
        "environment"
    )


def token_enc_key() -> bytes:
    """The 32-byte AES-256-GCM key, stored base64-encoded in the env."""
    raw = _require(TOKEN_ENC_KEY_ENV)
    try:
        key = base64.b64decode(raw, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise GoogleOAuthNotConfigured(f"{TOKEN_ENC_KEY_ENV} is not valid base64") from exc
    if len(key) != 32:
        raise GoogleOAuthNotConfigured(f"{TOKEN_ENC_KEY_ENV} must decode to 32 bytes, got {len(key)}")
    return key
