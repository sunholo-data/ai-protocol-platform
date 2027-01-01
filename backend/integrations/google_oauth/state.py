"""OAuth ``state`` JWT and PKCE pair for the Google connect flow.

The callback is bearer-less (a top-level browser navigation from Google), so
the signed state is its only authentication. It binds the flow to the Firebase
uid + email that started it, and carries a nonce that keys the server-side
pending record holding the PKCE verifier — the verifier itself never travels
in the URL, or anyone who saw the redirect could redeem the code.
"""

from __future__ import annotations

import base64
import hashlib
import secrets
import time
from dataclasses import dataclass

import jwt

from integrations.google_oauth.config import state_secret

JWT_ALGORITHM = "HS256"
STATE_LIFETIME_SECONDS = 600
_REQUIRED_CLAIMS = {"uid", "email", "nonce", "iat", "exp"}


class InvalidState(ValueError):
    """The ``state`` parameter is missing, forged, expired or malformed."""


@dataclass(frozen=True)
class StateClaims:
    uid: str
    email: str
    nonce: str


def mint_state(*, uid: str, email: str, nonce: str, now: float | None = None) -> str:
    issued = time.time() if now is None else now
    claims = {"uid": uid, "email": email, "nonce": nonce, "iat": issued, "exp": issued + STATE_LIFETIME_SECONDS}
    return jwt.encode(claims, state_secret(), algorithm=JWT_ALGORITHM)


def verify_state(token: str) -> StateClaims:
    """Verify signature, expiry and claim shape. Raises ``InvalidState`` on any failure."""
    try:
        claims = jwt.decode(token, state_secret(), algorithms=[JWT_ALGORITHM])
    except jwt.ExpiredSignatureError as exc:
        raise InvalidState("state expired") from exc
    except jwt.InvalidTokenError as exc:
        raise InvalidState(f"state invalid: {exc}") from exc

    if set(claims) != _REQUIRED_CLAIMS or not all(claims[k] for k in ("uid", "email", "nonce")):
        raise InvalidState(f"state claims must be {sorted(_REQUIRED_CLAIMS)}; got {sorted(claims)}")
    return StateClaims(uid=claims["uid"], email=claims["email"], nonce=claims["nonce"])


def new_nonce() -> str:
    return secrets.token_urlsafe(24)


def new_pkce_pair() -> tuple[str, str]:
    """Return ``(code_verifier, code_challenge)`` for PKCE S256 (RFC 7636)."""
    verifier = secrets.token_urlsafe(64)  # 86 chars, within the 43..128 bound
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
    return verifier, challenge
