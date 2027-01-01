"""Unit tests for backend OIDC JWT verification and coexistence dispatch."""

from __future__ import annotations

import time
from types import SimpleNamespace
from unittest.mock import patch

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import HTTPException
from starlette.requests import Request

from auth import get_current_user
from auth.oidc_auth import (
    clear_jwks_cache,
    default_actor_uid,
    identity_link_id,
    oidc_get_current_user,
    verify_oidc_token,
)

TEST_ISSUER = "https://app.auth.sunholo.com"
TEST_AUDIENCE = "app-web"


def _make_request(headers: dict[str, str] | None = None) -> Request:
    raw_headers = [(k.lower().encode(), v.encode()) for k, v in (headers or {}).items()]
    return Request({"type": "http", "method": "GET", "path": "/", "headers": raw_headers})


@pytest.fixture(scope="module")
def rsa_keypair():
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    return private_key, private_key.public_key()


def _sign_oidc_jwt(private_key, **overrides) -> str:
    now = int(time.time())
    payload = {
        "iss": TEST_ISSUER,
        "sub": "oidc-user-123",
        "aud": TEST_AUDIENCE,
        "iat": now,
        "exp": now + 300,
        "email": "user@example.test",
        "email_verified": True,
        "name": "Smoke User",
    }
    payload.update(overrides)
    return jwt.encode(payload, private_key, algorithm="RS256", headers={"kid": "key-1"})


@pytest.fixture(autouse=True)
def _reset_oidc_env(monkeypatch: pytest.MonkeyPatch):
    clear_jwks_cache()
    monkeypatch.setenv("OIDC_ISSUER", TEST_ISSUER)
    monkeypatch.setenv("OIDC_AUDIENCE", TEST_AUDIENCE)
    monkeypatch.delenv("LOCAL_MODE", raising=False)
    monkeypatch.delenv("AUTH_MODE", raising=False)
    yield
    clear_jwks_cache()


async def test_oidc_token_resolves_linked_actor_and_group_tags(rsa_keypair) -> None:
    private_key, public_key = rsa_keypair
    token = _sign_oidc_jwt(private_key)
    fake_jwks = SimpleNamespace(get_signing_key_from_jwt=lambda _t: SimpleNamespace(key=public_key))
    link_doc = {
        "actorUid": "existing-firebase-uid-99",
        "iss": TEST_ISSUER,
        "sub": "oidc-user-123",
        "groupTags": ["cohort-a", "ops"],
    }

    with (
        patch("auth.oidc_auth._get_jwks_client", return_value=fake_jwks),
        patch("auth.oidc_auth.get_document", return_value=link_doc) as mock_get_doc,
        patch("auth.oidc_auth._apply_derived_group_tags", side_effect=lambda u: u),
    ):
        req = _make_request({"Authorization": f"Bearer {token}"})
        user = await get_current_user(req)

    mock_get_doc.assert_called_once_with("identity_links", identity_link_id(TEST_ISSUER, "oidc-user-123"))
    assert user.uid == "existing-firebase-uid-99"
    assert user.email == "user@example.test"
    assert user.domain == "example.test"
    assert user.display_name == "Smoke User"
    assert user.auth_mode == "oidc"
    assert user.email_verified is True
    assert {"cohort-a", "ops"} <= user.group_tags


async def test_oidc_token_falls_back_to_deterministic_actor_uid_when_unlinked(rsa_keypair) -> None:
    private_key, public_key = rsa_keypair
    token = _sign_oidc_jwt(private_key)
    fake_jwks = SimpleNamespace(get_signing_key_from_jwt=lambda _t: SimpleNamespace(key=public_key))

    with (
        patch("auth.oidc_auth._get_jwks_client", return_value=fake_jwks),
        patch("auth.oidc_auth.get_document", return_value=None),
        patch("auth.oidc_auth._apply_derived_group_tags", side_effect=lambda u: u),
    ):
        user = await oidc_get_current_user(_make_request(), token)

    assert user.uid == default_actor_uid(TEST_ISSUER, "oidc-user-123")
    assert user.auth_mode == "oidc"
    assert user.group_tags == frozenset()


async def test_expired_oidc_token_returns_401_without_firebase_fallback(rsa_keypair) -> None:
    private_key, public_key = rsa_keypair
    now = int(time.time())
    token = _sign_oidc_jwt(private_key, iat=now - 600, exp=now - 120)
    fake_jwks = SimpleNamespace(get_signing_key_from_jwt=lambda _t: SimpleNamespace(key=public_key))

    with (
        patch("auth.oidc_auth._get_jwks_client", return_value=fake_jwks),
        patch("auth._firebase_get_current_user") as mock_fb,
        pytest.raises(HTTPException) as exc,
    ):
        await get_current_user(_make_request({"Authorization": f"Bearer {token}"}))

    assert exc.value.status_code == 401
    assert exc.value.detail == "Token expired"
    mock_fb.assert_not_called()


def test_wrong_audience_rejected(rsa_keypair) -> None:
    private_key, public_key = rsa_keypair
    token = _sign_oidc_jwt(private_key, aud="other-client")
    fake_jwks = SimpleNamespace(get_signing_key_from_jwt=lambda _t: SimpleNamespace(key=public_key))

    with (
        patch("auth.oidc_auth._get_jwks_client", return_value=fake_jwks),
        pytest.raises(jwt.InvalidAudienceError),
    ):
        verify_oidc_token(token)


async def test_firebase_token_still_dispatches_to_firebase_verifier(rsa_keypair) -> None:
    private_key, _ = rsa_keypair
    fb_shaped_token = _sign_oidc_jwt(private_key, iss="https://securetoken.google.com/example-project")

    with (
        patch("auth.oidc_get_current_user") as mock_oidc,
        patch("auth._firebase_get_current_user") as mock_fb,
    ):
        from auth.firebase_auth import User

        mock_fb.return_value = User(uid="fb-uid", email="fb@example.test", email_verified=True)
        user = await get_current_user(_make_request({"Authorization": f"Bearer {fb_shaped_token}"}))

    assert user.uid == "fb-uid"
    mock_oidc.assert_not_called()
    mock_fb.assert_awaited_once()


async def test_unset_oidc_issuer_defaults_to_firebase(rsa_keypair, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("OIDC_ISSUER", raising=False)
    private_key, _ = rsa_keypair
    token = _sign_oidc_jwt(private_key)

    with (
        patch("auth.oidc_get_current_user") as mock_oidc,
        patch("auth._firebase_get_current_user") as mock_fb,
    ):
        from auth.firebase_auth import User

        mock_fb.return_value = User(uid="fb-uid", email="fb@example.test", email_verified=True)
        user = await get_current_user(_make_request({"Authorization": f"Bearer {token}"}))

    assert user.uid == "fb-uid"
    mock_oidc.assert_not_called()
    mock_fb.assert_awaited_once()


async def test_firebase_only_dependency_also_accepts_oidc_tokens(rsa_keypair) -> None:
    """Routes importing `auth.firebase_auth.get_current_user` directly must also
    accept OIDC tokens in coexistence mode when `OIDC_ISSUER` is configured."""
    from auth.firebase_auth import get_current_user as fb_get_current_user

    private_key, public_key = rsa_keypair
    token = _sign_oidc_jwt(private_key)
    fake_jwks = SimpleNamespace(get_signing_key_from_jwt=lambda _t: SimpleNamespace(key=public_key))

    with (
        patch("auth.oidc_auth._get_jwks_client", return_value=fake_jwks),
        patch("auth.oidc_auth.get_document", return_value=None),
        patch("auth.oidc_auth._apply_derived_group_tags", side_effect=lambda u: u),
    ):
        user = await fb_get_current_user(_make_request({"Authorization": f"Bearer {token}"}))

    assert user.auth_mode == "oidc"
    assert user.email == "user@example.test"
