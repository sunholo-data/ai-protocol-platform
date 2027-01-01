"""Unit tests for the TokenBroker — refresh/revoke lifecycle and the sync header seam.

Real store (in-memory Firestore) and real AES-GCM; only Google's token
endpoint is faked. Time is injected so the 5-minute refresh margin is tested
exactly rather than by sleeping.
"""

from __future__ import annotations

import asyncio
import base64
import inspect
import os
from types import SimpleNamespace

import pytest

import db.firestore as fs
from db.firestore_inmemory import InMemoryFirestoreClient
from integrations.google_oauth import crypto, google_api, store
from integrations.google_oauth.broker import REFRESH_MARGIN_SECONDS, TokenBroker, TokenNotPreflighted

_REFRESH = "1//stored-refresh-token"
_NOW = 1_800_000_000.0


@pytest.fixture(autouse=True)
def _env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GOOGLE_OAUTH_CLIENT_ID", "client-123.apps.googleusercontent.com")
    monkeypatch.setenv("GOOGLE_OAUTH_CLIENT_SECRET", "client-secret")
    monkeypatch.setenv("GOOGLE_TOKEN_ENC_KEY", base64.b64encode(os.urandom(32)).decode())
    monkeypatch.setattr(fs, "_client", InMemoryFirestoreClient())


class Clock:
    def __init__(self, now: float = _NOW) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now


class FakeTokenEndpoint:
    def __init__(self) -> None:
        self.calls: list[str] = []
        self.error: google_api.GoogleOAuthError | None = None
        self.expires_in = 3600
        self.rotated_refresh_token: str | None = None

    async def refresh_access_token(self, refresh_token: str) -> google_api.TokenResponse:
        self.calls.append(refresh_token)
        await asyncio.sleep(0)  # yield like real network I/O, so concurrent callers can interleave
        if self.error:
            raise self.error
        return google_api.TokenResponse(
            access_token=f"ya29.access-{len(self.calls)}",
            refresh_token=self.rotated_refresh_token,
            expires_in=self.expires_in,
        )


@pytest.fixture()
def google(monkeypatch: pytest.MonkeyPatch) -> FakeTokenEndpoint:
    fake = FakeTokenEndpoint()
    monkeypatch.setattr(google_api, "refresh_access_token", fake.refresh_access_token)
    return fake


def _connect(uid: str = "user_a", status: str = "active") -> None:
    store.save_record(
        uid,
        store.GoogleTokenRecord(
            refresh_token_enc=crypto.encrypt(_REFRESH, uid=uid),
            google_email=f"{uid}@example.com",
            scopes=["openid", "email", google_api.DRIVE_READONLY_SCOPE],
            status=status,
            connected_at=_NOW - 86_400,
        ),
    )


def _ctx(uid: str) -> SimpleNamespace:
    """Stands in for ADK's ReadonlyContext — headers_for only reads `.user_id`."""
    return SimpleNamespace(user_id=uid)


# ─── ensure_fresh: connection states ────────────────────────────────────────


class TestConnectionStates:
    async def test_no_grant_is_not_connected(self, google):
        state = await TokenBroker(clock=Clock()).ensure_fresh("nobody")

        assert state.status == "not_connected"
        assert not state.connected
        assert google.calls == []

    async def test_active_grant_is_refreshed_and_connected(self, google):
        _connect()

        state = await TokenBroker(clock=Clock()).ensure_fresh("user_a")

        assert state.connected
        assert google.calls == [_REFRESH]

    async def test_incomplete_grant_is_reported_without_calling_google(self, google):
        _connect(status="incomplete")

        state = await TokenBroker(clock=Clock()).ensure_fresh("user_a")

        assert state.status == "incomplete"
        assert google.calls == []

    async def test_revoked_grant_is_reported_without_calling_google(self, google):
        _connect(status="revoked")

        assert (await TokenBroker(clock=Clock()).ensure_fresh("user_a")).status == "revoked"
        assert google.calls == []


# ─── ensure_fresh: the refresh margin ───────────────────────────────────────


class TestRefreshMargin:
    async def test_token_with_more_than_the_margin_left_is_reused(self, google):
        _connect()
        clock = Clock()
        broker = TokenBroker(clock=clock)
        await broker.ensure_fresh("user_a")

        clock.now += 3600 - REFRESH_MARGIN_SECONDS - 1
        await broker.ensure_fresh("user_a")

        assert len(google.calls) == 1

    async def test_token_with_less_than_the_margin_left_is_refreshed(self, google):
        _connect()
        clock = Clock()
        broker = TokenBroker(clock=clock)
        await broker.ensure_fresh("user_a")

        clock.now += 3600 - REFRESH_MARGIN_SECONDS + 1
        await broker.ensure_fresh("user_a")

        assert len(google.calls) == 2
        assert broker.headers_for(_ctx("user_a")) == {"Authorization": "Bearer ya29.access-2"}

    async def test_a_turn_never_starts_with_less_than_fifteen_minutes_of_token(self, google):
        """Review I2: headers_for is sync and cannot refresh mid-turn, so a long
        multi-file turn must not outlive the token pre-flight handed it."""
        _connect()
        clock = Clock()
        broker = TokenBroker(clock=clock)
        await broker.ensure_fresh("user_a")

        clock.now += 3600 - 14 * 60  # 14 min left
        await broker.ensure_fresh("user_a")

        assert len(google.calls) == 2

    async def test_refresh_is_recorded_on_the_grant(self, google):
        _connect()

        await TokenBroker(clock=Clock()).ensure_fresh("user_a")

        assert store.get_record("user_a").last_refresh_at == _NOW

    async def test_a_rotated_refresh_token_replaces_the_stored_one_encrypted(self, google):
        _connect()
        google.rotated_refresh_token = "1//rotated-refresh-token"

        await TokenBroker(clock=Clock()).ensure_fresh("user_a")

        stored = store.get_record("user_a").refresh_token_enc
        assert "rotated" not in stored
        assert crypto.decrypt(stored, uid="user_a") == "1//rotated-refresh-token"


# ─── ensure_fresh: revocation and failure ───────────────────────────────────


class TestRevocationAndFailure:
    async def test_invalid_grant_marks_the_grant_revoked_and_drops_the_cache(self, google):
        _connect()
        clock = Clock()
        broker = TokenBroker(clock=clock)
        await broker.ensure_fresh("user_a")
        clock.now += 3600  # force a refresh
        google.error = google_api.GoogleOAuthError("refresh failed: invalid_grant", code="invalid_grant")

        state = await broker.ensure_fresh("user_a")

        assert state.status == "revoked"
        assert store.get_record("user_a").status == "revoked"
        with pytest.raises(TokenNotPreflighted):
            broker.headers_for(_ctx("user_a"))

    async def test_disconnect_elsewhere_takes_effect_on_the_next_preflight(self, google):
        _connect()
        broker = TokenBroker(clock=Clock())
        await broker.ensure_fresh("user_a")

        store.delete_record("user_a")  # e.g. DELETE handled by another instance

        assert (await broker.ensure_fresh("user_a")).status == "not_connected"
        with pytest.raises(TokenNotPreflighted):
            broker.headers_for(_ctx("user_a"))

    async def test_undecryptable_grant_is_treated_as_revoked(self, google, monkeypatch: pytest.MonkeyPatch):
        _connect()
        monkeypatch.setenv("GOOGLE_TOKEN_ENC_KEY", base64.b64encode(os.urandom(32)).decode())  # key rotated

        state = await TokenBroker(clock=Clock()).ensure_fresh("user_a")

        assert state.status == "revoked"
        assert store.get_record("user_a").status == "revoked"
        assert google.calls == []

    async def test_google_outage_with_no_usable_token_is_unavailable(self, google):
        _connect()
        google.error = google_api.GoogleOAuthError("token endpoint unreachable: ConnectError")

        state = await TokenBroker(clock=Clock()).ensure_fresh("user_a")

        assert state.status == "unavailable"
        assert store.get_record("user_a").status == "active"  # a blip is not a revocation

    async def test_google_outage_keeps_a_still_valid_token_in_service(self, google):
        _connect()
        clock = Clock()
        broker = TokenBroker(clock=clock)
        await broker.ensure_fresh("user_a")
        clock.now += 3600 - REFRESH_MARGIN_SECONDS // 2  # inside the margin, but not expired
        google.error = google_api.GoogleOAuthError("token endpoint unreachable: ConnectError")

        state = await broker.ensure_fresh("user_a")

        assert state.connected
        assert broker.headers_for(_ctx("user_a")) == {"Authorization": "Bearer ya29.access-1"}


# ─── headers_for: the ADK header_provider seam ──────────────────────────────


class TestHeadersFor:
    def test_is_synchronous(self):
        """ADK calls header_provider without await — a coroutine here would be sent as the header dict."""
        assert not inspect.iscoroutinefunction(TokenBroker.headers_for)

    async def test_returns_the_callers_own_bearer(self, google):
        _connect("user_a")
        _connect("user_b")
        broker = TokenBroker(clock=Clock())
        await broker.ensure_fresh("user_a")
        await broker.ensure_fresh("user_b")

        assert broker.headers_for(_ctx("user_a")) == {"Authorization": "Bearer ya29.access-1"}
        assert broker.headers_for(_ctx("user_b")) == {"Authorization": "Bearer ya29.access-2"}

    def test_raises_for_a_user_who_was_never_preflighted(self):
        with pytest.raises(TokenNotPreflighted):
            TokenBroker(clock=Clock()).headers_for(_ctx("user_a"))

    async def test_another_users_preflight_does_not_cover_this_user(self, google):
        _connect("user_a")
        broker = TokenBroker(clock=Clock())
        await broker.ensure_fresh("user_a")

        with pytest.raises(TokenNotPreflighted):
            broker.headers_for(_ctx("user_b"))

    async def test_raises_once_the_cached_token_has_expired(self, google):
        _connect()
        clock = Clock()
        broker = TokenBroker(clock=clock)
        await broker.ensure_fresh("user_a")

        clock.now += 3600

        with pytest.raises(TokenNotPreflighted):
            broker.headers_for(_ctx("user_a"))

    async def test_forget_drops_the_cached_token(self, google):
        _connect()
        broker = TokenBroker(clock=Clock())
        await broker.ensure_fresh("user_a")

        broker.forget("user_a")

        with pytest.raises(TokenNotPreflighted):
            broker.headers_for(_ctx("user_a"))


class TestConcurrency:
    async def test_concurrent_preflights_for_one_user_refresh_once(self, google):
        """Review S4: two turns starting together must not both spend a refresh."""
        _connect()
        broker = TokenBroker(clock=Clock())

        states = await asyncio.gather(broker.ensure_fresh("user_a"), broker.ensure_fresh("user_a"))

        assert [s.status for s in states] == ["connected", "connected"]
        assert len(google.calls) == 1
