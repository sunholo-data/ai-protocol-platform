"""TokenBroker — turns a user's stored Google grant into a live access token for Drive MCP calls.

Two halves, split by the ADK contract:

- ``ensure_fresh(uid)`` is **async** and runs at request pre-flight,
  before the agent starts. It reads the grant, refreshes the access token when
  less than ``REFRESH_MARGIN_SECONDS`` (15 min) remain, and reports a ``ConnectionState`` so a user
  who isn't connected gets a visible prompt instead of a failed tool call.
- ``headers_for(ctx)`` is **sync** — ADK's ``McpToolset(header_provider=...)``
  calls it without ``await`` at ``tools/list`` and on every tool call.
  It is a pure cache read keyed by ``ctx.user_id``; a miss raises
  ``TokenNotPreflighted``, a programming error by construction since
  pre-flight gates the run.

The cache is in-process (Cloud Run instance-local): after a scale-out a user
costs at most one extra refresh per instance. Pre-flight re-reads the grant
every turn, so a disconnect or revocation handled on another instance takes
effect on this one at the user's next turn.

Design: docs/design/v6.44.0/google-drive-per-user-oauth.md (§ broker.py)
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Literal

from integrations.google_oauth import crypto, google_api, store

logger = logging.getLogger(__name__)

# Every turn starts with at least this much token life. headers_for is sync (ADK
# contract) and cannot refresh mid-turn, so a long multi-file turn must not
# outlive the token pre-flight handed it. Costs a refresh every ~45 min, not ~55.
REFRESH_MARGIN_SECONDS = 900

ConnectionStatus = Literal["connected", "not_connected", "revoked", "incomplete", "unavailable"]


class TokenNotPreflighted(RuntimeError):
    """``headers_for`` was called for a user whose token was not made fresh by pre-flight."""


@dataclass(frozen=True)
class ConnectionState:
    status: ConnectionStatus
    # The scopes the stored grant carries (empty unless connected): which products this person may use.
    scopes: frozenset[str] = frozenset()

    @property
    def connected(self) -> bool:
        return self.status == "connected"


@dataclass(frozen=True, repr=False)
class _CachedToken:
    access_token: str
    expires_at: float
    scopes: frozenset[str] = frozenset()

    def __repr__(self) -> str:  # keep the token out of logs and tracebacks
        return f"_CachedToken(expires_at={self.expires_at})"


class TokenBroker:
    def __init__(self, clock: Callable[[], float] = time.time) -> None:
        self._clock = clock
        self._cache: dict[str, _CachedToken] = {}
        self._locks: dict[str, asyncio.Lock] = {}

    async def ensure_fresh(self, uid: str) -> ConnectionState:
        async with self._locks.setdefault(uid, asyncio.Lock()):
            return await self._ensure_fresh(uid)

    async def _ensure_fresh(self, uid: str) -> ConnectionState:
        record = store.get_record(uid)
        if record is None:
            self.forget(uid)
            return ConnectionState("not_connected")
        if record.status != "active":
            self.forget(uid)
            return ConnectionState(record.status)

        now = self._clock()
        scopes = frozenset(record.scopes)
        cached = self._cache.get(uid)
        # A cached token minted under another grant (the person reconnected with other
        # products) carries that grant's scopes, so it is not reused: refresh instead.
        if cached and cached.scopes == scopes and cached.expires_at - now > REFRESH_MARGIN_SECONDS:
            return ConnectionState("connected", scopes)

        try:
            refresh_token = crypto.decrypt(record.refresh_token_enc, uid=uid)
        except crypto.DecryptionError:
            # Key rotated, grant corrupt, or not this uid's grant — only a reconnect recovers it.
            logger.warning("google_oauth: uid=%s grant undecryptable; marking revoked", uid)
            return self._revoke(uid)

        try:
            tokens = await google_api.refresh_access_token(refresh_token)
        except google_api.GoogleOAuthError as exc:
            if exc.code == "invalid_grant":
                logger.info("google_oauth: uid=%s grant revoked or expired at Google", uid)
                return self._revoke(uid)
            logger.warning("google_oauth: uid=%s refresh failed (%s)", uid, exc)
            if cached and cached.expires_at > now:
                return ConnectionState("connected", scopes)
            return ConnectionState("unavailable")

        self._cache[uid] = _CachedToken(tokens.access_token, now + tokens.expires_in, scopes)
        rotated = crypto.encrypt(tokens.refresh_token, uid=uid) if tokens.refresh_token else None
        store.mark_refreshed(uid, at=now, refresh_token_enc=rotated)
        return ConnectionState("connected", scopes)

    def headers_for(self, ctx: Any) -> dict[str, str]:
        """ADK ``header_provider``: the caller's own bearer. Sync by contract — never await here."""
        cached = self._cache.get(ctx.user_id)
        if cached is None or cached.expires_at <= self._clock():
            raise TokenNotPreflighted(
                f"no fresh Google access token for user {ctx.user_id!r} — pre-flight ensure_fresh() must run first"
            )
        return {"Authorization": f"Bearer {cached.access_token}"}

    def access_token(self, uid: str) -> str | None:
        """The cached bearer for ``uid`` after ``ensure_fresh``, or ``None``. Never log it."""
        cached = self._cache.get(uid)
        if cached is None or cached.expires_at <= self._clock():
            return None
        return cached.access_token

    def granted_scopes(self, uid: str) -> frozenset[str] | None:
        """The scopes of the grant behind the cached token, or ``None`` when nothing is cached."""
        cached = self._cache.get(uid)
        return cached.scopes if cached is not None else None

    def forget(self, uid: str) -> None:
        self._cache.pop(uid, None)

    def _revoke(self, uid: str) -> ConnectionState:
        self.forget(uid)
        store.set_status(uid, "revoked")
        return ConnectionState("revoked")


token_broker = TokenBroker()

__all__ = [
    "ConnectionState",
    "ConnectionStatus",
    "TokenBroker",
    "TokenNotPreflighted",
    "token_broker",
]
