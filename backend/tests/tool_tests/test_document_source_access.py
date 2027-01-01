"""Who may read a document or stored file through the agent tools.

Nothing here patches the access check itself. The caches are WARM in every
refusal case, because that is the state in which a missing check leaks.
"""

from __future__ import annotations

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from auth import User
from skills.platform import PLATFORM_OWNER_UID
from tools import compare_ppa_contracts as compare_mod
from tools import extract_ppa_clauses as extract_mod
from tools import map_ppa_obligations as map_mod
from tools.schemas.ppa_clauses import PpaClauses, PpaComparison

OWN_BUCKET = "tenant-a-bucket"
SECRET = "SECRET-CLAUSE"
DOCS = {
    "doc-bob": {"userId": "bob", "originalFilename": "bob-secret.pdf"},
    "doc-alice": {"userId": "alice", "originalFilename": "alice.pdf"},
    "doc-shared": {"userId": PLATFORM_OWNER_UID, "originalFilename": "library.pdf"},
    "doc-no-owner": {"originalFilename": "orphan.pdf"},
}


@pytest.fixture(autouse=True)
def _world(monkeypatch):
    monkeypatch.setattr("config.local_mode.is_local_mode", lambda: False)
    monkeypatch.setattr("db.firestore.get_document", lambda _collection, doc_id: DOCS.get(doc_id))
    users = {"alice": User(uid="alice", email="alice@a.example", domain="a.example")}
    monkeypatch.setattr("auth.firebase_auth.resolve_user_by_uid", users.get)
    monkeypatch.setattr("buckets.routes.resolve_documents_bucket", lambda _user: OWN_BUCKET)
    monkeypatch.setattr("buckets.routes.bucket_config.find_by_gcs_name", lambda _name: None)
    map_mod._reset_result_cache()
    yield
    map_mod._reset_result_cache()


def _ctx(uid: str | None, state: dict | None = None):
    return SimpleNamespace(state=state or {}, _invocation_context=SimpleNamespace(user_id=uid))


def _clauses(identity: str) -> str:
    return PpaClauses(doc_id=f"{identity} {SECRET}").model_dump_json()


REFUSED = [
    ("alice", "doc-bob"),
    ("alice", "doc-no-owner"),
    ("alice", "doc-missing"),
    (None, "doc-alice"),
    ("alice", "gs://tenant-b-bucket/contract.pdf"),
    ("alice", f"gs://{OWN_BUCKET}/config/service.yaml"),
    ("alice", f"gs://{OWN_BUCKET}/x/../config/service.yaml"),
    ("stranger", f"gs://{OWN_BUCKET}/contract.pdf"),
    (None, f"gs://{OWN_BUCKET}/contract.pdf"),
]
ALLOWED = [("alice", "doc-alice"), ("alice", "doc-shared"), ("alice", f"gs://{OWN_BUCKET}/PPAs/contract.pdf")]


def _arg(identity: str, side: str = "") -> dict:
    return {f"{side}gs_url" if identity.startswith("gs://") else f"{side}doc_id": identity}


@pytest.mark.asyncio
@pytest.mark.parametrize(("uid", "identity"), REFUSED)
async def test_extract_refuses_despite_a_cached_result(uid, identity):
    ctx = _ctx(uid, {extract_mod.clause_cache_key(identity): _clauses(identity)})
    out = await extract_mod.extract_ppa_clauses(**_arg(identity), tool_context=ctx)
    assert "error" in json.loads(out)
    assert SECRET not in out


@pytest.mark.asyncio
@pytest.mark.parametrize(("uid", "identity"), ALLOWED)
async def test_extract_still_serves_the_cache_to_those_allowed(uid, identity):
    ctx = _ctx(uid, {extract_mod.clause_cache_key(identity): _clauses(identity)})
    assert SECRET in await extract_mod.extract_ppa_clauses(**_arg(identity), tool_context=ctx)


@pytest.mark.asyncio
@pytest.mark.parametrize("tier", ["process", "firestore", "state"])
@pytest.mark.parametrize(("uid", "identity"), REFUSED)
async def test_map_refuses_despite_a_cached_result(uid, identity, tier):
    key = map_mod.obligation_cache_key(identity)
    ctx = _ctx(uid, {key: SECRET} if tier == "state" else None)
    if tier == "process":
        map_mod._result_cache_set(key, json.dumps({"leak": SECRET}))
    stored = json.dumps({"leak": SECRET}) if tier == "firestore" else None
    with patch.object(map_mod, "_firestore_cache_get", return_value=stored):
        out = await map_mod.map_ppa_obligations(**_arg(identity), tool_context=ctx)
    assert "error" in json.loads(out)
    assert SECRET not in out


@pytest.mark.asyncio
@pytest.mark.parametrize(("uid", "identity"), ALLOWED)
async def test_map_still_serves_the_cache_to_those_allowed(uid, identity):
    map_mod._result_cache_set(map_mod.obligation_cache_key(identity), json.dumps({"value": SECRET}))
    assert SECRET in await map_mod.map_ppa_obligations(**_arg(identity), tool_context=_ctx(uid))


@pytest.mark.asyncio
async def test_a_wrong_name_does_not_reveal_someone_elses_filename():
    for call in (map_mod.map_ppa_obligations, extract_mod.extract_ppa_clauses):
        out = await call(doc_id="doc-bob", expected_name="Something Else", tool_context=_ctx("alice"))
        assert "bob-secret" not in out


@pytest.mark.asyncio
@pytest.mark.parametrize("side", ["left", "right"])
@pytest.mark.parametrize(("uid", "identity"), REFUSED[:2] + REFUSED[4:6])
async def test_compare_refuses_when_either_side_is_not_readable(uid, identity, side):
    left, right = (identity, "doc-alice") if side == "left" else ("doc-alice", identity)
    cached = PpaComparison(
        left=PpaClauses(doc_id=SECRET), right=PpaClauses(doc_id=SECRET), differences=[]
    ).model_dump_json()
    ctx = _ctx(uid, {f"app:emitted:ppa_comparison:{left}:{right}": cached})
    out = await compare_mod.compare_ppa_contracts(**_arg(left, "left_"), **_arg(right, "right_"), tool_context=ctx)
    assert json.loads(out)["failed_side"] == side
    assert SECRET not in out


@pytest.mark.asyncio
async def test_a_failed_lookup_refuses(monkeypatch):
    def _down(*_a):
        raise RuntimeError("database unavailable")

    monkeypatch.setattr("db.firestore.get_document", _down)
    ctx = _ctx("alice", {extract_mod.clause_cache_key("doc-alice"): _clauses("doc-alice")})
    out = await extract_mod.extract_ppa_clauses(doc_id="doc-alice", tool_context=ctx)
    assert SECRET not in out


@pytest.mark.asyncio
async def test_bucket_listing_is_limited_to_the_callers_own_bucket():
    from adk.tools import list_bucket_documents

    own = f"gs://{OWN_BUCKET}"
    listing = AsyncMock(return_value=[{"name": "PPAs/contract.pdf"}, {"name": "config/service.yaml"}])
    with patch("tools.org_documents.list_documents_in_bucket", listing):
        for uid, uri in [("alice", "gs://tenant-b-bucket/PPAs"), ("alice", f"{own}/config"), (None, own)]:
            assert "error" in (await list_bucket_documents(uri, tool_context=_ctx(uid)))[0]
        listing.assert_not_called()
        for uri, prefix in [(own, ""), (f"{own}/conf", "ig/")]:
            shown = await list_bucket_documents(uri, prefix, tool_context=_ctx("alice"))
            assert shown == [{"name": "PPAs/contract.pdf"}]
