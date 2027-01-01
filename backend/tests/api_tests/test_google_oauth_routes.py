"""API tests for /api/integrations/google/* — the per-user Drive connect flow.

Real state JWT, PKCE, AES-GCM and the in-memory Firestore; only Google's
HTTP endpoints (``google_api``) are stubbed.

The callback is bearer-less by necessity, so the route-table guard in
test_adk_native_route_guard.py does NOT cover it. ``TestCallbackFailsClosed``
is the dedicated proof that it never stores a grant without a valid,
unused, matching state.
"""

from __future__ import annotations

import base64
import hashlib
import os
from urllib.parse import parse_qs, urlparse

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import db.firestore as fs
from auth import User, get_current_user
from db.firestore_inmemory import InMemoryFirestoreClient
from integrations.google_oauth import crypto, google_api, store
from integrations.google_oauth.routes import router

_ALICE = User(uid="user_a", email="alice@example.com", domain="example.com", email_verified=True)
_DRIVE = google_api.DRIVE_READONLY_SCOPE
_REFRESH = "1//super-secret-refresh-token"


@pytest.fixture(autouse=True)
def _env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GOOGLE_OAUTH_CLIENT_ID", "client-123.apps.googleusercontent.com")
    monkeypatch.setenv("GOOGLE_OAUTH_CLIENT_SECRET", "client-secret")
    monkeypatch.setenv("GOOGLE_OAUTH_STATE_SECRET", "test-state-secret-at-least-32-bytes-long")
    monkeypatch.setenv("GOOGLE_TOKEN_ENC_KEY", base64.b64encode(os.urandom(32)).decode())
    monkeypatch.setenv("GOOGLE_OAUTH_REDIRECT_URI", "http://localhost:3000/api/proxy/api/integrations/google/callback")
    monkeypatch.setattr(fs, "_client", InMemoryFirestoreClient())


class FakeGoogle:
    """Stands in for Google's token/revoke endpoints and id_token verification."""

    def __init__(self) -> None:
        self.id_token_email = _ALICE.email
        self.email_verified = True
        self.hosted_domain: str | None = "example.com"
        self.granted_scope = f"openid email {_DRIVE}"
        self.exchange_error: Exception | None = None
        self.exchanged: list[tuple[str, str]] = []
        self.revoked: list[str] = []

    async def exchange_code(self, *, code: str, code_verifier: str) -> google_api.TokenResponse:
        self.exchanged.append((code, code_verifier))
        if self.exchange_error:
            raise self.exchange_error
        return google_api.TokenResponse(
            access_token="ya29.access",
            refresh_token=_REFRESH,
            expires_in=3599,
            scopes=self.granted_scope.split(),
            id_token="id.token.jwt",
        )

    async def verify_id_token(self, token: str) -> dict:
        assert token == "id.token.jwt"
        claims = {"email": self.id_token_email, "email_verified": self.email_verified}
        if self.hosted_domain is not None:
            claims["hd"] = self.hosted_domain
        return claims

    async def revoke_token(self, token: str) -> bool:
        self.revoked.append(token)
        return True


@pytest.fixture()
def google(monkeypatch: pytest.MonkeyPatch) -> FakeGoogle:
    fake = FakeGoogle()
    monkeypatch.setattr(google_api, "exchange_code", fake.exchange_code)
    monkeypatch.setattr(google_api, "verify_id_token", fake.verify_id_token)
    monkeypatch.setattr(google_api, "revoke_token", fake.revoke_token)
    return fake


def _client(user: User | None = _ALICE) -> TestClient:
    app = FastAPI()
    app.include_router(router)
    if user is not None:
        app.dependency_overrides[get_current_user] = lambda: user
    return TestClient(app, follow_redirects=False)


def _start_connect(client: TestClient) -> dict[str, str]:
    """Run /connect and return the consent URL's query parameters."""
    res = client.get("/api/integrations/google/connect")
    assert res.status_code == 200, res.text
    return {k: v[0] for k, v in parse_qs(urlparse(res.json()["authUrl"]).query).items()}


def _callback(client: TestClient, **params: str):
    return client.get("/api/integrations/google/callback", params=params)


def _redirect_query(res) -> dict[str, str]:
    assert res.status_code in (302, 303, 307), res.text
    location = urlparse(res.headers["location"])
    assert location.path == "/settings"
    return {k: v[0] for k, v in parse_qs(location.query).items()}


# ─── /connect ───────────────────────────────────────────────────────────────


class TestConnect:
    def test_returns_a_consent_url_for_this_client(self, google):
        params = _start_connect(_client())

        assert params["client_id"] == "client-123.apps.googleusercontent.com"
        assert params["redirect_uri"] == "http://localhost:3000/api/proxy/api/integrations/google/callback"
        assert params["code_challenge_method"] == "S256"

    def test_stores_the_pkce_verifier_server_side_under_the_state_nonce(self, google):
        from integrations.google_oauth.state import verify_state

        params = _start_connect(_client())

        nonce = verify_state(params["state"]).nonce
        pending = fs.get_document(store.PENDING_COLLECTION, nonce)
        challenge = base64.urlsafe_b64encode(hashlib.sha256(pending["codeVerifier"].encode()).digest()).rstrip(b"=")
        assert challenge.decode() == params["code_challenge"]
        assert pending["codeVerifier"] not in params.values()

    def test_state_is_bound_to_the_signed_in_user(self, google):
        from integrations.google_oauth.state import verify_state

        claims = verify_state(_start_connect(_client())["state"])

        assert (claims.uid, claims.email) == ("user_a", "alice@example.com")

    def test_requires_a_signed_in_user(self):
        assert _client(user=None).get("/api/integrations/google/connect").status_code == 401

    def test_unverified_firebase_email_cannot_connect(self):
        """Review C1: a self-registered password account for someone else's address must not
        be able to start a link — the victim's consent would land on the attacker's uid."""
        squatter = User(uid="attacker", email="alice@example.com", domain="example.com", email_verified=False)

        res = _client(squatter).get("/api/integrations/google/connect")

        assert res.status_code == 403
        assert "verif" in res.json()["detail"]
        assert fs.get_client().snapshot_size().get(store.PENDING_COLLECTION, 0) == 0

    def test_user_without_an_email_cannot_connect(self):
        res = _client(User(uid="anon", email="")).get("/api/integrations/google/connect")

        assert res.status_code == 403

    def test_unconfigured_environment_answers_503_with_a_reason(self, monkeypatch: pytest.MonkeyPatch):
        monkeypatch.delenv("GOOGLE_OAUTH_CLIENT_ID")

        res = _client().get("/api/integrations/google/connect")

        assert res.status_code == 503
        assert "GOOGLE_OAUTH_CLIENT_ID" in res.json()["detail"]


# ─── /callback ──────────────────────────────────────────────────────────────


class TestCallbackHappyPath:
    def test_stores_an_active_grant_and_redirects_to_settings(self, google):
        client = _client()
        state = _start_connect(client)["state"]

        res = _callback(client, code="auth-code", state=state)

        assert _redirect_query(res) == {"connected": "google"}
        record = store.get_record("user_a")
        assert record.status == "active"
        assert record.google_email == "alice@example.com"
        assert _DRIVE in record.scopes

    def test_only_ciphertext_is_persisted(self, google):
        client = _client()
        _callback(client, code="auth-code", state=_start_connect(client)["state"])

        doc = fs.get_document(store.TOKENS_COLLECTION, "user_a")

        assert _REFRESH not in repr(doc)
        assert crypto.decrypt(doc["refreshTokenEnc"], uid="user_a") == _REFRESH

    def test_exchange_uses_the_verifier_stored_at_connect(self, google):
        client = _client()
        params = _start_connect(client)

        _callback(client, code="auth-code", state=params["state"])

        code, verifier = google.exchanged[0]
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
        assert (code, challenge) == ("auth-code", params["code_challenge"])

    def test_email_comparison_ignores_case(self, google):
        google.id_token_email = "Alice@Example.com"
        client = _client()

        res = _callback(client, code="auth-code", state=_start_connect(client)["state"])

        assert _redirect_query(res) == {"connected": "google"}


class TestCallbackFailsClosed:
    def test_missing_state_stores_nothing(self, google):
        res = _callback(_client(user=None), code="auth-code")

        assert _redirect_query(res) == {"connect_error": "invalid_state"}
        assert google.exchanged == []
        assert store.get_record("user_a") is None

    def test_forged_state_stores_nothing(self, google):
        res = _callback(_client(user=None), code="auth-code", state="not.a.jwt")

        assert _redirect_query(res) == {"connect_error": "invalid_state"}
        assert google.exchanged == []

    def test_replayed_state_is_refused(self, google):
        client = _client()
        state = _start_connect(client)["state"]
        _callback(client, code="auth-code", state=state)
        store.delete_record("user_a")

        res = _callback(client, code="auth-code-2", state=state)

        assert _redirect_query(res) == {"connect_error": "invalid_state"}
        assert len(google.exchanged) == 1
        assert store.get_record("user_a") is None

    def test_a_different_google_account_is_not_linked_and_its_grant_is_revoked(self, google):
        google.id_token_email = "mallory@example.com"
        client = _client()

        res = _callback(client, code="auth-code", state=_start_connect(client)["state"])

        assert _redirect_query(res) == {"connect_error": "email_mismatch"}
        assert store.get_record("user_a") is None
        assert google.revoked == [_REFRESH]

    def test_unverified_google_email_is_not_linked(self, google):
        google.email_verified = False
        client = _client()

        res = _callback(client, code="auth-code", state=_start_connect(client)["state"])

        assert _redirect_query(res) == {"connect_error": "email_mismatch"}
        assert store.get_record("user_a") is None

    def test_a_personal_google_account_is_not_linked(self, google):
        """Review S2: no `hd` claim = not a Workspace account. Belt-and-braces beyond the Internal consent screen."""
        google.hosted_domain = None
        client = _client()

        res = _callback(client, code="auth-code", state=_start_connect(client)["state"])

        assert _redirect_query(res) == {"connect_error": "not_org_account"}
        assert store.get_record("user_a") is None
        assert google.revoked == [_REFRESH]

    def test_an_account_from_another_workspace_is_not_linked(self, google, monkeypatch: pytest.MonkeyPatch):
        monkeypatch.setenv("AUTH_OPERATOR_DOMAINS", "example.com")
        google.hosted_domain = "other-org.com"
        client = _client()

        res = _callback(client, code="auth-code", state=_start_connect(client)["state"])

        assert _redirect_query(res) == {"connect_error": "not_org_account"}
        assert store.get_record("user_a") is None

    def test_a_secondary_domain_address_of_our_workspace_is_linked(self, google, monkeypatch: pytest.MonkeyPatch):
        """Review I1: `hd` is the Workspace's PRIMARY domain — it differs from the email
        domain for anyone whose address lives on a secondary domain of the same org."""
        monkeypatch.setenv("AUTH_OPERATOR_DOMAINS", "example.com")
        alias_user = User(uid="user_a", email="alice@alias.example", domain="alias.example", email_verified=True)
        google.id_token_email = "alice@alias.example"
        google.hosted_domain = "example.com"
        client = _client(alias_user)

        res = _callback(client, code="auth-code", state=_start_connect(client)["state"])

        assert _redirect_query(res) == {"connected": "google"}

    def test_without_configured_operator_domains_any_workspace_account_passes(
        self, google, monkeypatch: pytest.MonkeyPatch
    ):
        """Local dev: no AUTH_OPERATOR_DOMAINS — the Internal consent screen is the org boundary."""
        monkeypatch.delenv("AUTH_OPERATOR_DOMAINS", raising=False)
        google.hosted_domain = "example.com"
        client = _client()

        res = _callback(client, code="auth-code", state=_start_connect(client)["state"])

        assert _redirect_query(res) == {"connected": "google"}

    def test_user_declining_consent_is_reported(self, google):
        client = _client()

        res = _callback(client, error="access_denied", state=_start_connect(client)["state"])

        assert _redirect_query(res) == {"connect_error": "access_denied"}
        assert google.exchanged == []

    def test_failed_code_exchange_is_reported(self, google):
        google.exchange_error = google_api.GoogleOAuthError("invalid_grant")
        client = _client()

        res = _callback(client, code="auth-code", state=_start_connect(client)["state"])

        assert _redirect_query(res) == {"connect_error": "exchange_failed"}
        assert store.get_record("user_a") is None

    def test_unconfigured_environment_is_reported(self, google, monkeypatch: pytest.MonkeyPatch):
        client = _client()
        state = _start_connect(client)["state"]
        monkeypatch.delenv("GOOGLE_TOKEN_ENC_KEY")

        res = _callback(client, code="auth-code", state=state)

        assert _redirect_query(res) == {"connect_error": "not_configured"}
        assert store.get_record("user_a") is None


class TestCallbackPartialGrant:
    def test_unticked_drive_scope_is_stored_as_incomplete_and_surfaced(self, google):
        google.granted_scope = "openid email"
        client = _client()

        res = _callback(client, code="auth-code", state=_start_connect(client)["state"])

        assert _redirect_query(res) == {"connect_error": "no_product_scopes"}
        assert store.get_record("user_a").status == "incomplete"


class TestCallbackLeastPrivilege:
    def test_a_grant_beyond_read_only_drive_is_revoked_and_never_stored(self, google):
        """2026-11-23: a dev grant came back with cloud-platform folded in."""
        google.granted_scope = f"openid email {_DRIVE} https://www.googleapis.com/auth/cloud-platform"
        client = _client()

        res = _callback(client, code="auth-code", state=_start_connect(client)["state"])

        assert _redirect_query(res) == {"connect_error": "excess_scopes"}
        assert store.get_record("user_a") is None
        assert google.revoked == [_REFRESH]

    def test_googles_own_names_for_sign_in_scopes_are_accepted(self, google):
        google.granted_scope = (
            "openid https://www.googleapis.com/auth/userinfo.email "
            f"https://www.googleapis.com/auth/userinfo.profile {_DRIVE}"
        )
        client = _client()

        res = _callback(client, code="auth-code", state=_start_connect(client)["state"])

        assert _redirect_query(res) == {"connected": "google"}
        assert store.get_record("user_a").status == "active"
        assert google.revoked == []


# ─── /status ────────────────────────────────────────────────────────────────


class TestStatus:
    def test_not_connected(self):
        res = _client().get("/api/integrations/google/status")

        assert res.json() == {
            "connected": False,
            "googleEmail": None,
            "scopes": [],
            "status": "not_connected",
            "products": [{"key": "drive", "label": "Google Drive (read)", "state": "missing_scopes"}],
        }

    def test_connected_never_exposes_the_token(self, google):
        client = _client()
        _callback(client, code="auth-code", state=_start_connect(client)["state"])

        body = client.get("/api/integrations/google/status").json()

        assert body["connected"] is True
        assert body["status"] == "active"
        assert body["googleEmail"] == "alice@example.com"
        assert set(body) == {"connected", "googleEmail", "scopes", "status", "products"}
        assert body["products"] == [{"key": "drive", "label": "Google Drive (read)", "state": "active"}]

    def test_incomplete_grant_is_not_connected(self, google):
        google.granted_scope = "openid email"
        client = _client()
        _callback(client, code="auth-code", state=_start_connect(client)["state"])

        body = client.get("/api/integrations/google/status").json()

        assert (body["connected"], body["status"]) == (False, "incomplete")

    def test_requires_a_signed_in_user(self):
        assert _client(user=None).get("/api/integrations/google/status").status_code == 401


# ─── DELETE ─────────────────────────────────────────────────────────────────


class TestDisconnect:
    def test_revokes_at_google_and_forgets_the_grant(self, google):
        client = _client()
        _callback(client, code="auth-code", state=_start_connect(client)["state"])

        res = client.delete("/api/integrations/google")

        assert res.status_code == 200
        assert res.json() == {"connected": False, "googleRevocation": "revoked"}
        assert google.revoked == [_REFRESH]
        assert store.get_record("user_a") is None

    def test_is_a_no_op_when_not_connected(self, google):
        res = _client().delete("/api/integrations/google")

        assert res.status_code == 200
        assert res.json() == {"connected": False, "googleRevocation": "not_needed"}
        assert google.revoked == []

    def test_a_failed_revoke_is_reported_not_swallowed(self, google, monkeypatch: pytest.MonkeyPatch):
        """Review I2 (NEVER SILENT): the grant may still be live at Google — the UI must be able to say so."""
        client = _client()
        _callback(client, code="auth-code", state=_start_connect(client)["state"])

        async def google_down(_token: str) -> bool:
            return False

        monkeypatch.setattr(google_api, "revoke_token", google_down)

        res = client.delete("/api/integrations/google")

        assert res.json() == {"connected": False, "googleRevocation": "failed"}
        assert store.get_record("user_a") is None

    def test_forgets_the_grant_even_if_it_cannot_be_decrypted(self, google, monkeypatch: pytest.MonkeyPatch):
        client = _client()
        _callback(client, code="auth-code", state=_start_connect(client)["state"])
        monkeypatch.setenv("GOOGLE_TOKEN_ENC_KEY", base64.b64encode(os.urandom(32)).decode())

        res = client.delete("/api/integrations/google")

        assert res.status_code == 200
        assert res.json()["googleRevocation"] == "failed"
        assert store.get_record("user_a") is None

    def test_requires_a_signed_in_user(self):
        assert _client(user=None).delete("/api/integrations/google").status_code == 401


# ─── Mounted in the real app ────────────────────────────────────────────────


class TestMountedInTheApp:
    def test_routes_are_registered(self):
        from fast_api_app import app

        paths = {getattr(route, "path", "") for route in app.routes}

        assert {
            "/api/integrations/google/connect",
            "/api/integrations/google/callback",
            "/api/integrations/google/status",
            "/api/integrations/google",
        } <= paths

    def test_bearer_less_callback_without_state_fails_closed_in_the_real_app(self, google):
        from fast_api_app import app

        res = TestClient(app, follow_redirects=False).get("/api/integrations/google/callback?code=x")

        assert _redirect_query(res) == {"connect_error": "invalid_state"}
        assert google.exchanged == []

    def test_status_requires_a_bearer_in_the_real_app(self):
        from fast_api_app import app

        assert TestClient(app).get("/api/integrations/google/status").status_code == 401


class TestDisconnectClearsTheBroker:
    def test_disconnect_drops_the_users_cached_access_token(self, google, monkeypatch: pytest.MonkeyPatch):
        from integrations.google_oauth import broker

        forgotten: list[str] = []
        monkeypatch.setattr(broker.token_broker, "forget", forgotten.append)
        client = _client()
        _callback(client, code="auth-code", state=_start_connect(client)["state"])

        client.delete("/api/integrations/google")

        assert forgotten == ["user_a"]


class TestCallbackEdgeCases:
    """Review S4: the branches the happy/fail-closed classes didn't reach."""

    def test_other_google_errors_are_reported_generically(self, google):
        client = _client()

        res = _callback(client, error="server_error", state=_start_connect(client)["state"])

        assert _redirect_query(res) == {"connect_error": "google_error"}
        assert google.exchanged == []

    def test_missing_code_without_an_error_is_an_invalid_request(self, google):
        client = _client()

        res = _callback(client, state=_start_connect(client)["state"])

        assert _redirect_query(res) == {"connect_error": "invalid_request"}

    def test_an_unexpected_failure_still_ends_on_a_visible_error(self, google, monkeypatch: pytest.MonkeyPatch):
        """NEVER SILENT: even a bug lands the user on /settings with a code, not a 500 page."""
        client = _client()
        state = _start_connect(client)["state"]

        def firestore_down(*_a, **_k):
            raise RuntimeError("firestore unavailable")

        monkeypatch.setattr(store, "save_record", firestore_down)

        res = _callback(client, code="auth-code", state=state)

        assert _redirect_query(res) == {"connect_error": "unexpected"}


# ─── v6.46.0: several Workspace products on one connection ─────────────────

_CAL = (
    "https://www.googleapis.com/auth/calendar.calendarlist.readonly "
    "https://www.googleapis.com/auth/calendar.events.freebusy "
    "https://www.googleapis.com/auth/calendar.events"
)
_GMAIL_RO = "https://www.googleapis.com/auth/gmail.readonly"


class TestWorkspaceProducts:
    @pytest.fixture(autouse=True)
    def _products(self, monkeypatch):
        monkeypatch.setenv("GOOGLE_WORKSPACE_PRODUCTS", "drive,calendar,gmail_read")

    def test_connect_asks_for_every_enabled_products_scopes(self, google):
        params = _start_connect(_client())

        assert set(params["scope"].split()) == {"openid", "email", _DRIVE, *_CAL.split(), _GMAIL_RO}
        assert "include_granted_scopes" not in params

    def test_a_partial_grant_is_stored_and_status_lists_each_product(self, google):
        google.granted_scope = f"openid email {_CAL}"  # the person unticked Drive and Gmail
        client = _client()

        res = _callback(client, code="auth-code", state=_start_connect(client)["state"])

        assert _redirect_query(res) == {"connected": "google"}
        body = client.get("/api/integrations/google/status").json()
        assert body["status"] == "active"
        assert {p["key"]: p["state"] for p in body["products"]} == {
            "drive": "missing_scopes",
            "calendar": "active",
            "gmail_read": "missing_scopes",
        }

    def test_a_scope_beyond_the_enabled_products_is_still_refused(self, google):
        google.granted_scope = f"openid email {_DRIVE} https://www.googleapis.com/auth/gmail.modify"
        client = _client()

        res = _callback(client, code="auth-code", state=_start_connect(client)["state"])

        assert _redirect_query(res) == {"connect_error": "excess_scopes"}
        assert store.get_record("user_a") is None
        assert google.revoked == [_REFRESH]

    def test_drive_file_is_excess_unless_saving_is_enabled(self, google):
        google.granted_scope = f"openid email {_DRIVE} https://www.googleapis.com/auth/drive.file"
        client = _client()

        res = _callback(client, code="auth-code", state=_start_connect(client)["state"])

        assert _redirect_query(res) == {"connect_error": "excess_scopes"}
