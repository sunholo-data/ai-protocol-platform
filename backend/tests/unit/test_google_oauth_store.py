"""Unit tests for the Google OAuth token store.

Runs against ``InMemoryFirestoreClient`` — the same implementation LOCAL_MODE
uses — so the stored document shape is asserted, not just helper calls.
"""

from __future__ import annotations

import pytest

import db.firestore as fs
from db.firestore_inmemory import InMemoryFirestoreClient
from integrations.google_oauth import store


@pytest.fixture(autouse=True)
def _firestore(monkeypatch: pytest.MonkeyPatch) -> InMemoryFirestoreClient:
    client = InMemoryFirestoreClient()
    monkeypatch.setattr(fs, "_client", client)
    return client


def _record(**overrides) -> store.GoogleTokenRecord:
    fields = {
        "refresh_token_enc": "Y2lwaGVydGV4dA==",
        "google_email": "alice@example.com",
        "scopes": ["openid", "email", "https://www.googleapis.com/auth/drive.readonly"],
        "status": "active",
        "connected_at": 1_700_000_000.0,
    }
    return store.GoogleTokenRecord(**(fields | overrides))


class TestTokenRecord:
    def test_saved_record_reads_back_unchanged(self):
        store.save_record("user_a", _record())

        assert store.get_record("user_a") == _record()

    def test_document_is_keyed_by_uid_with_camel_case_fields(self):
        store.save_record("user_a", _record())

        doc = fs.get_document("user_google_tokens", "user_a")

        assert doc["refreshTokenEnc"] == "Y2lwaGVydGV4dA=="
        assert doc["googleEmail"] == "alice@example.com"
        assert doc["status"] == "active"

    def test_absent_document_means_not_connected(self):
        assert store.get_record("nobody") is None

    def test_delete_removes_the_grant(self):
        store.save_record("user_a", _record())

        store.delete_record("user_a")

        assert store.get_record("user_a") is None

    def test_one_users_record_is_invisible_to_another(self):
        store.save_record("user_a", _record())

        assert store.get_record("user_b") is None

    def test_unknown_status_is_rejected(self):
        with pytest.raises(ValueError):
            _record(status="maybe")


class TestPendingConnect:
    def test_pending_is_consumed_exactly_once(self):
        store.create_pending("nonce-1", uid="user_a", code_verifier="v" * 43, now=1000.0)

        first = store.consume_pending("nonce-1", now=1001.0)
        second = store.consume_pending("nonce-1", now=1002.0)

        assert (first.uid, first.code_verifier) == ("user_a", "v" * 43)
        assert second is None

    def test_unknown_nonce_yields_nothing(self):
        assert store.consume_pending("never-issued", now=1000.0) is None

    def test_expired_pending_is_not_honoured(self):
        store.create_pending("nonce-1", uid="user_a", code_verifier="v" * 43, now=1000.0)

        assert store.consume_pending("nonce-1", now=1000.0 + store.PENDING_LIFETIME_SECONDS + 1) is None

    def test_racing_replay_that_loses_the_delete_is_refused(self, monkeypatch: pytest.MonkeyPatch):
        """Real Firestore: both callbacks read the doc, only one exists-precondition delete wins."""
        from google.api_core.exceptions import NotFound

        class _LostRaceRef:
            def get(self):
                class _Snap:
                    exists = True

                    def to_dict(self):
                        return {"uid": "user_a", "codeVerifier": "v" * 43, "expiresAt": 9e9}

                return _Snap()

            def delete(self, option=None):
                assert option == "exists=True", "delete must carry the exists precondition"
                raise NotFound("already consumed by the winning callback")

        class _RealLikeClient:
            def write_option(self, *, exists):
                return f"exists={exists}"

            def collection(self, _name):
                class _Col:
                    def document(self, _id):
                        return _LostRaceRef()

                return _Col()

        monkeypatch.setattr(fs, "_client", _RealLikeClient())

        assert store.consume_pending("nonce-1", now=1000.0) is None

    def test_expired_pending_is_still_removed(self):
        store.create_pending("nonce-1", uid="user_a", code_verifier="v" * 43, now=1000.0)
        store.consume_pending("nonce-1", now=1000.0 + store.PENDING_LIFETIME_SECONDS + 1)

        assert fs.get_document("google_oauth_pending", "nonce-1") is None


class TestPartialUpdates:
    def test_set_status_changes_only_the_status(self):
        store.save_record("user_a", _record())

        store.set_status("user_a", "revoked")

        assert store.get_record("user_a") == _record(status="revoked")

    def test_updating_a_grant_deleted_meanwhile_is_a_no_op(self, monkeypatch: pytest.MonkeyPatch):
        from google.api_core.exceptions import NotFound

        def gone(*_a, **_k):
            raise NotFound("no document to update")

        monkeypatch.setattr(fs, "update_document", gone)

        store.set_status("user_a", "revoked")
        store.mark_refreshed("user_a", at=1.0)


class TestPendingExpiry:
    """Review I1: abandoned connects must not accumulate. Firestore TTL deletes them,
    and TTL only acts on a TIMESTAMP field — a float epoch is silently ignored."""

    def test_expires_at_is_stored_as_a_timestamp(self):
        from datetime import UTC, datetime

        store.create_pending("nonce-1", uid="user_a", code_verifier="v" * 43, now=1000.0)

        expires_at = fs.get_document(store.PENDING_COLLECTION, "nonce-1")["expiresAt"]

        assert isinstance(expires_at, datetime)
        assert expires_at == datetime.fromtimestamp(1000.0 + store.PENDING_LIFETIME_SECONDS, UTC)

    def test_ttl_policy_on_expires_at_is_declared_for_deploy(self):
        """cloudbuild deploys firestore.indexes.json (`firebase deploy --only firestore:indexes`),
        so declaring the TTL there applies it to every env with no manual step."""
        import json
        from pathlib import Path

        overrides = json.loads((Path(__file__).resolve().parents[3] / "firestore.indexes.json").read_text())[
            "fieldOverrides"
        ]

        assert {
            "collectionGroup": store.PENDING_COLLECTION,
            "fieldPath": "expiresAt",
            "ttl": True,
            "indexes": [],
        } in overrides
