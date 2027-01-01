"""Firestore persistence for per-user Google grants and in-flight connects.

``user_google_tokens/{uid}`` holds the encrypted refresh token. It is never
returned by any API and is decrypted only inside the TokenBroker.
Firestore rules deny all client access to it (firestore.rules); the backend's
Admin SDK bypasses rules by design.

``google_oauth_pending/{nonce}`` holds the PKCE verifier between /connect and
/callback. Consuming it is the state nonce's single-use guarantee. It is
deny-all in firestore.rules too.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Literal

from google.api_core.exceptions import FailedPrecondition, NotFound
from pydantic import BaseModel, Field

import db.firestore as fs

TOKENS_COLLECTION = "user_google_tokens"
PENDING_COLLECTION = "google_oauth_pending"
PENDING_LIFETIME_SECONDS = 600  # matches the state JWT lifetime
# A connect the user abandons is never consumed. A Firestore TTL policy on
# `expiresAt` (declared in firestore.indexes.json, deployed by cloudbuild) deletes
# it; TTL only acts on a timestamp field, hence datetime rather than an epoch.

TokenStatus = Literal["active", "revoked", "incomplete"]


class GoogleTokenRecord(BaseModel):
    refresh_token_enc: str = Field(alias="refreshTokenEnc")
    google_email: str = Field(alias="googleEmail")
    scopes: list[str] = Field(default_factory=list)
    status: TokenStatus
    connected_at: float = Field(alias="connectedAt")
    last_refresh_at: float | None = Field(default=None, alias="lastRefreshAt")

    model_config = {"populate_by_name": True}


@dataclass(frozen=True)
class PendingConnect:
    uid: str
    code_verifier: str


def get_record(uid: str) -> GoogleTokenRecord | None:
    data = fs.get_document(TOKENS_COLLECTION, uid)
    return GoogleTokenRecord.model_validate(data) if data else None


def save_record(uid: str, record: GoogleTokenRecord) -> None:
    fs.set_document(TOKENS_COLLECTION, uid, record.model_dump(by_alias=True))


def delete_record(uid: str) -> None:
    fs.delete_document(TOKENS_COLLECTION, uid)


def set_status(uid: str, status: TokenStatus) -> None:
    _update_if_present(uid, {"status": status})


def mark_refreshed(uid: str, *, at: float, refresh_token_enc: str | None = None) -> None:
    """Record a successful refresh; ``refresh_token_enc`` replaces the stored grant if Google rotated it."""
    fields: dict[str, object] = {"lastRefreshAt": at}
    if refresh_token_enc is not None:
        fields["refreshTokenEnc"] = refresh_token_enc
    _update_if_present(uid, fields)


def _update_if_present(uid: str, fields: dict[str, object]) -> None:
    """Partial update; a grant deleted meanwhile (disconnect raced a refresh) has nothing left to update."""
    try:
        fs.update_document(TOKENS_COLLECTION, uid, fields)
    except NotFound:
        pass


def create_pending(nonce: str, *, uid: str, code_verifier: str, now: float | None = None) -> None:
    issued = time.time() if now is None else now
    fs.set_document(
        PENDING_COLLECTION,
        nonce,
        {
            "uid": uid,
            "codeVerifier": code_verifier,
            "expiresAt": datetime.fromtimestamp(issued + PENDING_LIFETIME_SECONDS, UTC),
        },
    )


def consume_pending(nonce: str, *, now: float | None = None) -> PendingConnect | None:
    """Atomically take the pending connect for ``nonce``; ``None`` if absent, used or expired.

    The delete carries an ``exists`` precondition, so of two racing callbacks
    replaying one state only the first delete succeeds — the loser gets
    ``NotFound`` (or ``FailedPrecondition``) and is refused. (The LOCAL_MODE in-memory client has no
    preconditions and is single-process, so a plain delete is equivalent there.)
    """
    client = fs.get_client()
    ref = client.collection(PENDING_COLLECTION).document(nonce)
    snapshot = ref.get()
    if not snapshot.exists:
        return None
    try:
        write_option = getattr(client, "write_option", None)
        if write_option is not None:
            ref.delete(option=write_option(exists=True))
        else:
            ref.delete()
    except (NotFound, FailedPrecondition):
        return None

    data = snapshot.to_dict() or {}
    current = datetime.fromtimestamp(time.time() if now is None else now, UTC)
    expires_at = data.get("expiresAt")
    if not isinstance(expires_at, datetime) or current > expires_at:
        return None
    return PendingConnect(uid=data["uid"], code_verifier=data["codeVerifier"])
