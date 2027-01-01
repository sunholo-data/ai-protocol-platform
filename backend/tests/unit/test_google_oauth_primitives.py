"""Unit tests for the Google OAuth primitives: state JWT, PKCE, token encryption.

Design: docs/design/v6.44.0/google-drive-per-user-oauth.md (§ Backend Changes).
The state JWT is the ONLY auth on the bearer-less callback, so its failure
modes are tested one by one rather than as a single "invalid" bucket.
"""

from __future__ import annotations

import base64
import hashlib
import os
import time

import jwt
import pytest

from integrations.google_oauth import config, crypto, state
from integrations.google_oauth.config import GoogleOAuthNotConfigured

_STATE_SECRET = "test-state-secret-not-a-real-one"


@pytest.fixture(autouse=True)
def _env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GOOGLE_OAUTH_STATE_SECRET", _STATE_SECRET)
    monkeypatch.setenv("GOOGLE_TOKEN_ENC_KEY", base64.b64encode(os.urandom(32)).decode())


# ─── State JWT ──────────────────────────────────────────────────────────────


class TestStateJwt:
    def test_round_trip_returns_uid_email_and_nonce(self):
        token = state.mint_state(uid="user_a", email="alice@example.com", nonce="n-1")

        claims = state.verify_state(token)

        assert (claims.uid, claims.email, claims.nonce) == ("user_a", "alice@example.com", "n-1")

    def test_expired_state_is_rejected(self):
        token = state.mint_state(uid="user_a", email="a@x.com", nonce="n-1", now=time.time() - 3600)

        with pytest.raises(state.InvalidState, match="expired"):
            state.verify_state(token)

    def test_lifetime_is_at_most_ten_minutes(self):
        token = state.mint_state(uid="user_a", email="a@x.com", nonce="n-1")

        claims = jwt.decode(token, _STATE_SECRET, algorithms=["HS256"])

        assert claims["exp"] - claims["iat"] <= 600

    def test_tampered_payload_is_rejected(self):
        token = state.mint_state(uid="user_a", email="a@x.com", nonce="n-1")
        header, _payload, signature = token.split(".")
        forged_payload = jwt.encode(
            {"uid": "user_b", "email": "a@x.com", "nonce": "n-1", "iat": time.time(), "exp": time.time() + 60},
            "irrelevant",
            algorithm="HS256",
        ).split(".")[1]

        with pytest.raises(state.InvalidState):
            state.verify_state(f"{header}.{forged_payload}.{signature}")

    def test_state_signed_with_another_secret_is_rejected(self):
        foreign = jwt.encode(
            {"uid": "user_a", "email": "a@x.com", "nonce": "n-1", "iat": time.time(), "exp": time.time() + 60},
            "some-other-secret",
            algorithm="HS256",
        )

        with pytest.raises(state.InvalidState):
            state.verify_state(foreign)

    def test_unsigned_alg_none_state_is_rejected(self):
        unsigned = jwt.encode(
            {"uid": "user_a", "email": "a@x.com", "nonce": "n-1", "iat": time.time(), "exp": time.time() + 60},
            None,
            algorithm="none",
        )

        with pytest.raises(state.InvalidState):
            state.verify_state(unsigned)

    def test_state_missing_a_binding_claim_is_rejected(self):
        no_email = jwt.encode(
            {"uid": "user_a", "nonce": "n-1", "iat": time.time(), "exp": time.time() + 60},
            _STATE_SECRET,
            algorithm="HS256",
        )

        with pytest.raises(state.InvalidState, match="claims"):
            state.verify_state(no_email)

    def test_minting_without_a_secret_fails_closed(self, monkeypatch: pytest.MonkeyPatch):
        monkeypatch.delenv("GOOGLE_OAUTH_STATE_SECRET")

        with pytest.raises(GoogleOAuthNotConfigured):
            state.mint_state(uid="user_a", email="a@x.com", nonce="n-1")


# ─── PKCE ───────────────────────────────────────────────────────────────────


class TestPkce:
    def test_challenge_is_s256_of_the_verifier(self):
        verifier, challenge = state.new_pkce_pair()

        expected = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
        assert challenge == expected

    def test_verifier_length_is_within_rfc7636_bounds(self):
        verifier, _ = state.new_pkce_pair()

        assert 43 <= len(verifier) <= 128

    def test_each_pair_is_fresh(self):
        assert state.new_pkce_pair()[0] != state.new_pkce_pair()[0]


# ─── Token encryption ───────────────────────────────────────────────────────


class TestTokenEncryption:
    def test_round_trip_recovers_the_plaintext(self):
        assert crypto.decrypt(crypto.encrypt("1//refresh-token", uid="user_a"), uid="user_a") == "1//refresh-token"

    def test_ciphertext_does_not_contain_the_plaintext(self):
        ciphertext = crypto.encrypt("1//refresh-token", uid="user_a")

        assert "refresh-token" not in ciphertext
        assert "refresh-token" not in base64.b64decode(ciphertext).decode("latin-1")

    def test_same_plaintext_encrypts_differently_each_time(self):
        assert crypto.encrypt("same", uid="user_a") != crypto.encrypt("same", uid="user_a")

    def test_ciphertext_under_another_key_does_not_decrypt(self, monkeypatch: pytest.MonkeyPatch):
        ciphertext = crypto.encrypt("1//refresh-token", uid="user_a")
        monkeypatch.setenv("GOOGLE_TOKEN_ENC_KEY", base64.b64encode(os.urandom(32)).decode())

        with pytest.raises(crypto.DecryptionError):
            crypto.decrypt(ciphertext, uid="user_a")

    def test_ciphertext_is_bound_to_its_user(self):
        """Review S1: a grant copied or misfiled under another uid must not decrypt there."""
        ciphertext = crypto.encrypt("1//refresh-token", uid="user_a")

        with pytest.raises(crypto.DecryptionError):
            crypto.decrypt(ciphertext, uid="user_b")

    def test_missing_key_fails_closed(self, monkeypatch: pytest.MonkeyPatch):
        monkeypatch.delenv("GOOGLE_TOKEN_ENC_KEY")

        with pytest.raises(GoogleOAuthNotConfigured):
            crypto.encrypt("x", uid="user_a")

    def test_key_of_the_wrong_length_fails_closed(self, monkeypatch: pytest.MonkeyPatch):
        monkeypatch.setenv("GOOGLE_TOKEN_ENC_KEY", base64.b64encode(os.urandom(16)).decode())

        with pytest.raises(GoogleOAuthNotConfigured, match="32 bytes"):
            crypto.encrypt("x", uid="user_a")


# ─── Redirect URI ───────────────────────────────────────────────────────────


class TestRedirectUri:
    def test_explicit_setting_wins(self, monkeypatch: pytest.MonkeyPatch):
        monkeypatch.setenv(
            "GOOGLE_OAUTH_REDIRECT_URI", "http://localhost:3000/api/proxy/api/integrations/google/callback"
        )
        monkeypatch.setenv("PUBLIC_BASE_URL", "https://platform-frontend.example.run.app")

        assert config.redirect_uri() == "http://localhost:3000/api/proxy/api/integrations/google/callback"

    def test_derived_from_the_public_origin_through_the_frontend_proxy(self, monkeypatch: pytest.MonkeyPatch):
        monkeypatch.delenv("GOOGLE_OAUTH_REDIRECT_URI", raising=False)
        monkeypatch.setenv("PUBLIC_BASE_URL", "https://platform-frontend.example.run.app/")

        assert config.redirect_uri() == (
            "https://platform-frontend.example.run.app/api/proxy/api/integrations/google/callback"
        )

    def test_neither_set_fails_closed(self, monkeypatch: pytest.MonkeyPatch):
        monkeypatch.delenv("GOOGLE_OAUTH_REDIRECT_URI", raising=False)
        monkeypatch.delenv("PUBLIC_BASE_URL", raising=False)

        with pytest.raises(GoogleOAuthNotConfigured, match="GOOGLE_OAUTH_REDIRECT_URI"):
            config.redirect_uri()
