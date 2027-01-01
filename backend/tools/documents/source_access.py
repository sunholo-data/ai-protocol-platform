"""May this caller read this document or stored file?

Tools and routes that accept a document id or a ``gs://`` address read with the
runtime service account, which can open far more than any one user may see. So
the check has to happen here, BEFORE any content or cached result is returned.

Bucket rules are the ones the bucket file routes already use
(``buckets.routes._authorize_bucket_read`` / ``_authorize_bucket_path``), so the
file browser and the agent tools cannot disagree about who sees what.
"""

from __future__ import annotations

import logging
from typing import Any

log = logging.getLogger(__name__)

_PARSED_DOCS_COLLECTION = "parsed_documents"


def split_gs_url(gs_url: str) -> tuple[str, str]:
    """``gs://bucket/path`` -> (bucket, path). ValueError on anything else."""
    scheme, sep, rest = (gs_url or "").strip().partition("://")
    bucket, _, path = rest.partition("/")
    if scheme != "gs" or not sep or not bucket:
        raise ValueError(f"Not a gs:// address: {gs_url!r}")
    return bucket, path


def assert_storage_readable(user: Any, bucket: str, path: str) -> None:
    """403 (HTTPException) unless ``user`` may read ``path`` in ``bucket``."""
    from auth.access_context import build_access_context
    from buckets.routes import _authorize_bucket_path, _authorize_bucket_read

    access = build_access_context(user)
    _authorize_bucket_read(user, access, bucket)
    _authorize_bucket_path(user, access, path)


def gs_url_access_error(gs_url: str, tool_context: Any) -> str | None:
    """Why the calling user may not read ``gs_url``, or None when they may."""
    from fastapi import HTTPException

    from auth.firebase_auth import resolve_user_by_uid
    from config.local_mode import is_local_mode
    from tools.documents.context import resolve_caller_uid

    try:
        bucket, path = split_gs_url(gs_url)
    except ValueError as exc:
        return str(exc)
    if is_local_mode():
        return None  # one stub user, and LOCAL_MODE refuses to start when deployed
    refusal = f"You don't have access to '{gs_url}'. Use a document or folder from your own workspace."
    uid = resolve_caller_uid(tool_context)
    user = resolve_user_by_uid(uid) if uid else None
    if user is None:
        log.warning("source access: no caller resolved for %s, refusing", gs_url)
        return refusal
    try:
        assert_storage_readable(user, bucket, path)
    except HTTPException:
        return refusal
    except Exception as exc:
        log.warning("source access: check failed for %s: %s", gs_url, exc)
        return f"Could not check access to '{gs_url}'. Try again."
    return None


def readable_object_names(names: list[str], tool_context: Any) -> set[str]:
    """The ``names`` the calling user may see, in a bucket already checked with
    ``gs_url_access_error``. Drops operator files and other private areas."""
    from auth.access_context import build_access_context
    from auth.firebase_auth import resolve_user_by_uid
    from buckets.routes import _path_allowed
    from config.local_mode import is_local_mode
    from tools.documents.context import resolve_caller_uid

    if is_local_mode():
        return set(names)
    uid = resolve_caller_uid(tool_context)
    user = resolve_user_by_uid(uid) if uid else None
    if user is None:
        return set()
    access = build_access_context(user)
    return {name for name in names if _path_allowed(user, access, name)}


def document_access_error(doc_id: str, tool_context: Any) -> str | None:
    """Why the calling user may not read ``doc_id``, or None when they may.

    A document that is missing and one that belongs to someone else get the same
    answer: saying which would itself disclose that it exists.
    """
    from db.firestore import get_document
    from tools.documents.context import DocumentAccessError, assert_document_readable, resolve_caller_uid

    not_found = (
        f"Document '{doc_id}' not found in parsed_documents. Use list_documents to see uploaded "
        "documents, or list_bucket_documents to find unparsed files in the tenant bucket."
    )
    try:
        raw = get_document(_PARSED_DOCS_COLLECTION, doc_id)
        if raw is None:
            return not_found
        assert_document_readable(raw, resolve_caller_uid(tool_context), doc_id)
    except DocumentAccessError:
        log.warning("source access: denied for document %s", doc_id)
        return not_found
    except Exception as exc:
        log.warning("source access: check failed for document %s: %s", doc_id, exc)
        return f"Could not check access to document '{doc_id}'. Try again."
    return None


def source_access_error(*, doc_id: str | None, gs_url: str | None, tool_context: Any) -> str | None:
    """The check for tools that take either identity. Call it before any cache read."""
    if doc_id:
        return document_access_error(doc_id, tool_context)
    return gs_url_access_error(gs_url or "", tool_context)
