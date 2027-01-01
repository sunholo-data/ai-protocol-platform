"""Per-file decisions about Google files: "always allowed" (Google's) and "blocked" (ours).

Google's approval prompts can offer ``ALLOW_RESOURCE_ALWAYS``: later calls
from this platform on the same file(s) run without asking, for up to 90 days.
Google keeps that choice where nobody can list or revoke it, so we keep our own
record of every one we send, and the person sees them in Settings → Google.

A person can also BLOCK a file. That is enforced here, before anything is sent
to Google (``google_tools`` and the approval bridge both check), so it also
beats an allow that Google still remembers. It is the only way to take one back
early.

One document per person and file, id ``<uid>:<fileId>`` hashed:
``{ownerUid, fileId, title, serverId, tool, allowedAt, allowedUntil, blocked, blockedAt}``.

Design: docs/design/v6.46.0/google-per-file-approvals.md
"""

from __future__ import annotations

import hashlib
import logging
import re
import threading
import time
from typing import Any

from db.firestore import delete_document, get_document, query_documents, set_document, update_document

log = logging.getLogger(__name__)

COLLECTION = "google_workspace_files"
# Google's documented maximum for a saved "always" choice.
ALLOW_SECONDS = 90 * 24 * 3600
# Argument names that name one Drive file or spreadsheet.
FILE_FIELDS = ("fileId", "spreadsheetId")
_BLOCK_CACHE_SECONDS = 30.0
_TITLE = re.compile(r'\*\*"([^"\n]{1,200})"\*\*')

_cache: dict[str, tuple[float, frozenset[str]]] = {}
_lock = threading.Lock()


def file_ids(args: dict[str, Any]) -> list[str]:
    """The files a call names (``fileId``, ``spreadsheetId``), in order, without repeats."""
    found: list[str] = []
    for name in FILE_FIELDS:
        value = args.get(name)
        if isinstance(value, str) and value.strip() and value.strip() not in found:
            found.append(value.strip())
    return found


def title_from(google_message: str | None) -> str:
    """The first quoted file name in Google's prompt (``**"Name"**``), or ""."""
    match = _TITLE.search(google_message or "")
    return match.group(1).strip() if match else ""


def _doc_id(uid: str, file_id: str) -> str:
    return hashlib.sha256(f"{uid}:{file_id}".encode()).hexdigest()


def _forget_cache(uid: str) -> None:
    with _lock:
        _cache.pop(uid, None)


def _blocked_set(uid: str) -> frozenset[str]:
    now = time.monotonic()
    with _lock:
        hit = _cache.get(uid)
        if hit and now - hit[0] < _BLOCK_CACHE_SECONDS:
            return hit[1]
    rows = query_documents(COLLECTION, filters=[("ownerUid", "==", uid), ("blocked", "==", True)], limit=500)
    found = frozenset(str(r.get("fileId") or "") for r in rows if r.get("fileId"))
    with _lock:
        _cache[uid] = (now, found)
    return found


def blocked(uid: str, args: dict[str, Any]) -> list[str]:
    """The files in ``args`` this person has blocked (empty when none, or no uid)."""
    ids = file_ids(args)
    if not uid or not ids:
        return []
    found = _blocked_set(uid)
    return [i for i in ids if i in found]


def blocked_message(uid: str, ids: list[str]) -> str:
    names = []
    for file_id in ids:
        row = get_document(COLLECTION, _doc_id(uid, file_id)) or {}
        names.append(f"“{row.get('title')}”" if row.get("title") else "this file")
    return (
        f"Not sent: you've blocked the assistant from using {', '.join(names)}. "
        "Unblock it in Settings → Google to use it again."
    )


def record_allowed(
    uid: str, server_id: str, tool: str, args: dict[str, Any], google_message: str | None, now: float | None = None
) -> int:
    """Note that the person told Google "always allow" for the files in ``args``. Never raises."""
    at = time.time() if now is None else now
    ids = file_ids(args)
    title = title_from(google_message)
    for file_id in ids:
        try:
            ref = _doc_id(uid, file_id)
            row = get_document(COLLECTION, ref) or {}
            set_document(
                COLLECTION,
                ref,
                {
                    "ownerUid": uid,
                    "fileId": file_id,
                    # One file per call is the usual case; with several, Google's
                    # first quoted name may belong to another, so keep what we had.
                    "title": (title if len(ids) == 1 and title else row.get("title")) or "",
                    "serverId": server_id,
                    "tool": tool,
                    "allowedAt": at,
                    "allowedUntil": at + ALLOW_SECONDS,
                    "blocked": bool(row.get("blocked")),
                    "blockedAt": row.get("blockedAt"),
                },
            )
        except Exception:
            log.exception("google_workspace: recording an always-allow failed")
    return len(ids)


def _state(row: dict[str, Any], now: float) -> str:
    if row.get("blocked"):
        return "blocked"
    return "allowed" if float(row.get("allowedUntil") or 0) > now else "expired"


def list_for(uid: str, now: float | None = None) -> list[dict[str, Any]]:
    """This person's files, newest decision first, for Settings → Google."""
    at = time.time() if now is None else now
    rows = query_documents(COLLECTION, filters=[("ownerUid", "==", uid)], limit=500)
    out = [
        {
            "fileId": str(r.get("fileId") or ""),
            "title": str(r.get("title") or ""),
            "serverId": str(r.get("serverId") or ""),
            "state": _state(r, at),
            "allowedUntil": r.get("allowedUntil"),
            "decidedAt": max(float(r.get("allowedAt") or 0), float(r.get("blockedAt") or 0)),
        }
        for r in rows
        if r.get("fileId")
    ]
    return sorted(out, key=lambda r: r["decidedAt"], reverse=True)


def set_blocked(uid: str, file_id: str, block: bool, now: float | None = None) -> dict[str, Any] | None:
    """Block or unblock one of this person's files. Returns the new row, or None if unknown.

    Only files already in the list can be changed: the list is "files you've
    decided about", and an unknown id has no title to show.
    """
    at = time.time() if now is None else now
    ref = _doc_id(uid, file_id)
    row = get_document(COLLECTION, ref)
    if row is None or row.get("ownerUid") != uid:
        return None
    update_document(COLLECTION, ref, {"blocked": block, "blockedAt": at if block else None})
    _forget_cache(uid)
    row = {**row, "blocked": block, "blockedAt": at if block else None}
    return {
        "fileId": file_id,
        "title": str(row.get("title") or ""),
        "serverId": str(row.get("serverId") or ""),
        "state": _state(row, at),
        "allowedUntil": row.get("allowedUntil"),
        "decidedAt": max(float(row.get("allowedAt") or 0), float(row.get("blockedAt") or 0)),
    }


def forget_user(uid: str) -> int:
    """On disconnect: delete this person's allow records, keep their blocks.

    A block is a safety setting, not Google data. Google may still remember an
    "always" after a reconnect, and the block is what stops it being used.
    """
    rows = query_documents(COLLECTION, filters=[("ownerUid", "==", uid)], limit=1000)
    removed = 0
    for row in rows:
        if not row.get("blocked"):
            delete_document(COLLECTION, str(row["__id"]))
            removed += 1
    _forget_cache(uid)
    return removed


def reset_for_tests() -> None:
    with _lock:
        _cache.clear()
