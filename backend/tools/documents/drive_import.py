"""Google Drive files as documents: import, parse, keep current.

A Drive file becomes an ordinary document through ``ingest_document()``, the
same path as an upload: the client's bucket, AILANG Parse, blocks, versions.
It is placed under a ``Google Drive`` folder that mirrors where the file sits
in Drive, and it remembers which Drive file and version it came from:

- ``source: "drive"``; top-level ``driveFileId`` (queried) and ``sourceState``
  (``current`` or ``kept``); ``sourceRef``: fileId, mimeType, exportMimeType,
  modifiedTime, etag, viewUrl, checkedAt, path.
- Importing the same file again finds that document. Unchanged in Drive: no
  download. Changed: the new bytes are a new version of the same document.
- ``ensure_current`` checks Drive again (one metadata call, at most every
  ``CHECK_EVERY_S`` per document) when the copy is used: opened, attached to a
  chat, or imported again.
- Losing access in Drive (gone, 403/404, downloads turned off) keeps the copy
  readable for its owner and stops updates (``sourceState: "kept"``; Mark,
  2026-12-07). A later check that succeeds sets it back to ``current``.

Every Google call goes through ``google_tools.call_for_backend``: grant check,
blocked files, approvals, quota and the ``google_tool:`` log line.

Design: docs/design/v6.46.0/google-drive-import.md
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import json
import logging
import mimetypes
import re
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import PurePosixPath
from typing import Any, Literal

from fastapi import HTTPException

from db.firestore import get_document, query_documents, set_document, update_document

log = logging.getLogger(__name__)

SERVER = "google-drive"
DOCS = "parsed_documents"
FOLDER_CACHE = "google_drive_folders"
ROOT_FOLDER = "Google Drive"
SHARED_WITH_ME = "Shared with me"
MY_DRIVE = "My Drive"
#: A copy is checked against Drive at most this often (per document).
CHECK_EVERY_S = 300
#: After Google asked for an approval during a check, checks pause this long,
#: so an unattended check leaves at most one request a day (pending ones expire).
APPROVAL_BACKOFF_S = 24 * 3600
#: A cached Drive folder (name, parent) is trusted this long.
FOLDER_CACHE_S = 24 * 3600
#: The largest file imported. Google's own export of a Google file is capped lower.
MAX_BYTES = 50 * 1024 * 1024
_MAX_DEPTH = 12

FOLDER_MIME = "application/vnd.google-apps.folder"
#: Google files, exported to the Office format docparse reads best.
EXPORTS: dict[str, tuple[str, str]] = {
    "application/vnd.google-apps.document": (
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        ".docx",
    ),
    "application/vnd.google-apps.spreadsheet": (
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        ".xlsx",
    ),
    "application/vnd.google-apps.presentation": (
        "application/vnd.openxmlformats-officedocument.presentationml.presentation",
        ".pptx",
    ),
}
_KNOWN_EXT = {
    "application/pdf": ".pdf",
    "text/plain": ".txt",
    "text/markdown": ".md",
    "text/csv": ".csv",
    "text/html": ".html",
    "image/png": ".png",
    "image/jpeg": ".jpg",
}

Status = Literal["imported", "updated", "unchanged", "kept", "edited", "waiting", "refused", "failed"]


@dataclass
class DriveImport:
    """What an import or check did. ``message`` is for the person, plain words."""

    status: Status
    message: str = ""
    doc_id: str = ""
    approve_url: str = ""
    approval_id: str = ""
    document: dict[str, Any] = field(default_factory=dict)
    # A check Google wanted an approval for: the copy stays as it is (ensure_current).
    needs_approval: bool = False
    # An edited copy whose original has changed in Drive since it was copied.
    original_changed: bool = False

    def as_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {"status": self.status, "message": self.message}
        if self.doc_id:
            out["docId"] = self.doc_id
        if self.approve_url:
            out["approveUrl"] = self.approve_url
            out["approvalId"] = self.approval_id
        if self.document:
            out["document"] = self.document
        if self.needs_approval:
            out["needsApproval"] = True
        if self.original_changed:
            out["originalChanged"] = True
        return out


class _NeedsApproval(Exception):
    def __init__(self, approve_url: str, approval_id: str):
        super().__init__("needs approval")
        self.approve_url = approve_url
        self.approval_id = approval_id


class _AccessLost(Exception):
    """Google says the file is gone or not readable by this person."""


class _Unavailable(Exception):
    """Google didn't answer, or refused for a reason that isn't about access (quota, outage)."""


class _Refused(Exception):
    """Our own refusal (blocked file, not connected, product not granted). The message is for the person."""


_ACCESS_WORDS = re.compile(r"not ?found|404|403|permission|forbidden|insufficient|access denied|no access", re.I)


def _session(file_id: str) -> str:
    # One caller name per file: an approval given for this import is picked up
    # by this import's retry (workspace_approvals.take_result).
    return f"drive-import:{file_id}"


async def _google(uid: str, tool: str, args: dict[str, Any], session_id: str) -> dict[str, Any]:
    """One Drive call for ``uid``; the body Google returned, or one of the exceptions above."""
    from tools.mcp import google_tools

    res = await google_tools.call_for_backend(uid, SERVER, tool, args, session_id)
    if not isinstance(res, dict):
        raise _Unavailable("Google sent something unexpected.")
    if res.get("status") == "needs_approval":
        raise _NeedsApproval(str(res.get("approve_url") or ""), str(res.get("approval_id") or ""))
    if "error" in res and "content" not in res:
        message = str(res.get("error") or "")
        if res.get("quota") or "didn't answer" in message or "unreachable" in message:
            raise _Unavailable(message)
        raise _Refused(message)
    if res.get("isError"):
        text = " ".join(str(p.get("text") or "") for p in res.get("content") or [])
        if _ACCESS_WORDS.search(text):
            raise _AccessLost(text[:300])
        raise _Unavailable(text[:300] or "Google refused the request.")
    body = res.get("structuredContent")
    if body is None:
        parts = [p.get("text") for p in res.get("content") or [] if p.get("type") == "text"]
        try:
            body = json.loads(parts[0]) if parts else {}
        except ValueError:
            body = {}
    return body if isinstance(body, dict) else {}


# --------------------------------------------------------------------------- where it goes


def _my_google_email(uid: str) -> str:
    from integrations.google_oauth import store

    record = store.get_record(uid)
    return (record.google_email if record else "").strip().casefold()


def _cache_id(uid: str, folder_id: str) -> str:
    return hashlib.sha256(f"{uid}:{folder_id}".encode()).hexdigest()


async def _folder(uid: str, folder_id: str, session_id: str) -> dict[str, Any] | None:
    """A Drive folder's title, parent and owner; None when this person can't read it. Cached."""
    key = _cache_id(uid, folder_id)
    cached = get_document(FOLDER_CACHE, key)
    if cached and time.time() - float(cached.get("at") or 0) < FOLDER_CACHE_S:
        return None if cached.get("unreadable") else cached
    try:
        meta = await _google(uid, "get_file_metadata", {"fileId": folder_id}, session_id)
    except (_AccessLost, _NeedsApproval):
        # A parent we can't read (someone else's folder): the walk stops there.
        set_document(FOLDER_CACHE, key, {"uid": uid, "folderId": folder_id, "unreadable": True, "at": time.time()})
        return None
    row = {
        "uid": uid,
        "folderId": folder_id,
        "title": str(meta.get("title") or ""),
        "parentId": str(meta.get("parentId") or ""),
        "owner": str(meta.get("owner") or ""),
        "at": time.time(),
    }
    set_document(FOLDER_CACHE, key, row)
    return row


def _clean(name: str) -> str:
    """A Drive title as one folder or file name: no slashes, no dot-only parts."""
    text = re.sub(r"[/\\]+", "-", name or "").strip()
    text = re.sub(r"\s+", " ", text)
    return "" if text in {"", ".", ".."} else text[:120]


async def drive_path(uid: str, meta: dict[str, Any], session_id: str) -> list[str]:
    """Where the file sits in Drive, as folder names under ``Google Drive``.

    My Drive → its folders; a shared drive → its name first; anything whose
    folders this person can't follow up to a root of their own → ``Shared with me``.
    """
    me = _my_google_email(uid)
    parts: list[str] = []
    parent = str(meta.get("parentId") or "")
    for _ in range(_MAX_DEPTH):
        if not parent:
            break
        folder = await _folder(uid, parent, session_id)
        if folder is None:
            return [SHARED_WITH_ME, *parts]
        if not folder.get("parentId"):
            title = _clean(str(folder.get("title") or ""))
            if title == MY_DRIVE:
                owner = str(folder.get("owner") or "").casefold()
                return parts if not me or not owner or owner == me else [SHARED_WITH_ME, *parts]
            return [title or "Shared drive", *parts]
        parts.insert(0, _clean(str(folder.get("title") or "")) or "Untitled folder")
        parent = str(folder.get("parentId") or "")
    return [SHARED_WITH_ME, *parts]


def _filename(meta: dict[str, Any]) -> tuple[str, str]:
    """(filename, export MIME type or "") for a Drive file."""
    mime = str(meta.get("mimeType") or "")
    title = _clean(str(meta.get("title") or "")) or "Untitled"
    if mime in EXPORTS:
        export, ext = EXPORTS[mime]
        return title + ext, export
    if PurePosixPath(title).suffix:
        return title, ""
    ext = _KNOWN_EXT.get(mime) or mimetypes.guess_extension(mime) or ""
    return title + ext, ""


def _refusal(meta: dict[str, Any], filename: str) -> str:
    from tools.documents.ingest import _ALLOWED_EXTENSIONS

    if meta.get("trashed"):
        return "This file is in the Drive bin."
    if str(meta.get("mimeType") or "") == FOLDER_MIME:
        return "That's a folder. Add the files inside it one at a time."
    if meta.get("downloadRestriction"):
        return "The owner has turned off downloads for this file."
    if PurePosixPath(filename).suffix.lower() not in _ALLOWED_EXTENSIONS:
        return "This kind of file can't be read as a document."
    try:
        size = int(meta.get("fileSize") or 0)
    except (TypeError, ValueError):
        size = 0
    if size > MAX_BYTES:
        return f"This file is larger than {MAX_BYTES // (1024 * 1024)} MB."
    return ""


# --------------------------------------------------------------------------- the copy


def existing_copy(uid: str, file_id: str) -> dict[str, Any] | None:
    rows = query_documents(DOCS, filters=[("userId", "==", uid), ("driveFileId", "==", file_id)], limit=1)
    return rows[0] if rows else None


def copies_for(uid: str, file_ids: list[str]) -> dict[str, dict[str, Any]]:
    """For the Drive tab: which of these files this person already has as documents."""
    out: dict[str, dict[str, Any]] = {}
    for file_id in dict.fromkeys(f for f in file_ids if f):
        row = existing_copy(uid, file_id)
        if row:
            out[file_id] = {
                "docId": str(row["__id"]),
                "state": str(row.get("sourceState") or "current"),
                "filename": str(row.get("originalFilename") or ""),
            }
    return out


def _version(meta: dict[str, Any]) -> tuple[str, str]:
    return str(meta.get("modifiedTime") or ""), str(meta.get("etag") or "")


def _source_ref(meta: dict[str, Any], export: str, path: list[str], now: float) -> dict[str, Any]:
    return {
        "fileId": str(meta.get("id") or ""),
        "mimeType": str(meta.get("mimeType") or ""),
        "exportMimeType": export,
        "modifiedTime": str(meta.get("modifiedTime") or ""),
        "etag": str(meta.get("etag") or ""),
        "viewUrl": str(meta.get("viewUrl") or ""),
        "title": str(meta.get("title") or ""),
        "parentId": str(meta.get("parentId") or ""),
        "path": path,
        "checkedAt": now,
    }


def _keep(doc: dict[str, Any], reason: str) -> DriveImport:
    """Access lost: keep the copy readable, stop updating (Mark, 2026-12-07)."""
    doc_id = str(doc["__id"])
    ref = {**(doc.get("sourceRef") or {}), "checkedAt": time.time(), "keptReason": reason[:200]}
    update_document(DOCS, doc_id, {"sourceState": "kept", "sourceRef": ref})
    log.info("drive_import: %s kept (%s)", doc_id, reason[:120])
    return DriveImport("kept", "No longer in Drive for you. Your copy stays, but won't update.", doc_id=doc_id)


def _edited(doc: dict[str, Any], meta: dict[str, Any] | None, now: float) -> DriveImport:
    """A copy edited here no longer follows Drive: note whether the original changed since, nothing more."""
    doc_id = str(doc["__id"])
    ref = doc.get("sourceRef") or {}
    changed = meta is not None and (ref.get("modifiedTime"), ref.get("etag")) != _version(meta)
    new_ref = {**ref, "checkedAt": now}
    if changed and meta is not None:
        new_ref["originalModifiedTime"] = str(meta.get("modifiedTime") or "")
    update_document(DOCS, doc_id, {"sourceRef": new_ref})
    if changed:
        return DriveImport(
            "edited",
            "The original also changed in Drive. Your copy keeps your edit; use Drive's version to bring it in.",
            doc_id=doc_id,
            original_changed=True,
        )
    return DriveImport("edited", "You've changed this copy, so it no longer updates from Drive.", doc_id=doc_id)


async def _download(uid: str, file_id: str, export: str, session_id: str) -> bytes:
    args: dict[str, Any] = {"fileId": file_id}
    if export:
        args["exportMimeType"] = export
    body = await _google(uid, "download_file_content", args, session_id)
    raw = body.get("content")
    if not isinstance(raw, str) or not raw:
        raise _Unavailable("Google sent no file content.")
    try:
        return base64.b64decode(raw, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise _Unavailable("Google sent file content that couldn't be decoded.") from exc


def _place(uid: str, doc: dict[str, Any], folder_path: str, filename: str, user: Any) -> dict[str, Any]:
    """Move/rename an existing copy to where Drive now has it (keeps its id, text and chats)."""
    import db.folders as folders_db
    from tools.documents.routes import _move_document, _rename_document

    folder_id = folders_db.ensure_named_folder(uid, folder_path)
    doc_id = str(doc["__id"])
    if doc.get("folderId") != folder_id:
        doc = {**_move_document(doc_id, doc, folder_id, False, user), "__id": doc_id}
    if doc.get("originalFilename") != filename:
        doc = {**_rename_document(doc_id, doc, filename, user), "__id": doc_id}
    return doc


def _free_name(uid: str, folder_path: str, filename: str, file_id: str) -> str:
    """``filename`` unless another document (not this Drive file's) already has it there."""
    import db.folders as folders_db

    folder_id = folders_db.ensure_named_folder(uid, folder_path)
    rows = query_documents(
        DOCS,
        filters=[("userId", "==", uid), ("folderId", "==", folder_id), ("originalFilename", "==", filename)],
        limit=1,
    )
    if not rows or rows[0].get("driveFileId") == file_id:
        return filename
    stem, ext = PurePosixPath(filename).stem, PurePosixPath(filename).suffix
    return f"{stem} ({file_id[:6]}){ext}"


async def import_file(user: Any, file_id: str, *, use_drive_version: bool = False) -> DriveImport:
    """Bring Drive file ``file_id`` in as a document for ``user``, or bring its copy up to date.

    A copy edited here (``sourceState: "edited"``) is left as it is unless
    ``use_drive_version``: then Drive's version replaces it (the edit stays in its
    history) and it follows Drive again.
    """
    uid = str(user.uid)
    file_id = (file_id or "").strip()
    if not file_id or not re.fullmatch(r"[A-Za-z0-9_-]{1,200}", file_id):
        return DriveImport("refused", "That isn't a Drive file id.")
    session_id = _session(file_id)
    doc = existing_copy(uid, file_id)
    now = time.time()
    edited = doc is not None and doc.get("sourceState") == "edited" and not use_drive_version
    try:
        meta = await _google(uid, "get_file_metadata", {"fileId": file_id}, session_id)
        meta.setdefault("id", file_id)
        filename, export = _filename(meta)
        refusal = _refusal(meta, filename)
        if edited:
            return _edited(doc, None if refusal else meta, now)
        if refusal:
            if doc is not None and (meta.get("trashed") or meta.get("downloadRestriction")):
                return _keep(doc, refusal)
            return DriveImport("refused", refusal, doc_id=str(doc["__id"]) if doc else "")
        path = await drive_path(uid, meta, session_id)
        folder_path = "/".join([ROOT_FOLDER, *path])
        if doc is not None:
            doc = _place(uid, doc, folder_path, _free_name(uid, folder_path, filename, file_id), user)
            ref = doc.get("sourceRef") or {}
            if (
                (ref.get("modifiedTime"), ref.get("etag")) == _version(meta)
                and doc.get("parseStatus") == "parsed"
                and doc.get("sourceState") != "edited"
            ):
                new_ref = {**ref, **_source_ref(meta, export, path, now)}
                update_document(DOCS, str(doc["__id"]), {"sourceRef": new_ref, "sourceState": "current"})
                return DriveImport("unchanged", "Already up to date.", doc_id=str(doc["__id"]))
            filename = str(doc.get("originalFilename") or filename)
        else:
            filename = _free_name(uid, folder_path, filename, file_id)
        data = await _download(uid, file_id, export, session_id)
    except _NeedsApproval as exc:
        return DriveImport(
            "waiting",
            "Google asks you to approve reading this file. Choose “don't ask again for this file” so updates don't ask each time.",
            doc_id=str(doc["__id"]) if doc else "",
            approve_url=exc.approve_url,
            approval_id=exc.approval_id,
        )
    except _AccessLost as exc:
        if edited:
            return _edited(doc, None, now)
        if doc is not None:
            return _keep(doc, str(exc))
        return DriveImport("refused", "You can't open this file in Drive.")
    except _Refused as exc:
        return DriveImport("refused", str(exc), doc_id=str(doc["__id"]) if doc else "")
    except _Unavailable as exc:
        log.warning("drive_import: %s unavailable: %s", file_id, exc)
        return DriveImport(
            "failed",
            "Couldn't reach Google Drive just now. Try again in a minute.",
            doc_id=str(doc["__id"]) if doc else "",
        )

    if len(data) > MAX_BYTES:
        return DriveImport("refused", f"This file is larger than {MAX_BYTES // (1024 * 1024)} MB.")
    from tools.documents.ingest import ingest_document

    ref = _source_ref(meta, export, path, now)
    try:
        saved = await ingest_document(
            user=user,
            file_bytes=data,
            filename=filename,
            folder_path=folder_path,
            source="drive",
            source_ref=ref,
            skip_unchanged=True,
        )
    except HTTPException as exc:
        detail = exc.detail.get("message") if isinstance(exc.detail, dict) else exc.detail
        return DriveImport("failed", f"Couldn't save it as a document: {detail}")
    stamp = datetime.now(UTC).isoformat()
    update_document(
        DOCS,
        saved.doc_id,
        {
            "driveFileId": file_id,
            "sourceState": "current",
            "source": "drive",
            "sourceRef": ref,
            **({"driveUpdatedAt": stamp} if doc is not None else {}),
        },
    )
    status: Status = "updated" if doc is not None else "imported"
    message = "Updated from Drive." if status == "updated" else "Added to your documents."
    log.info("drive_import: %s %s as %s (%d bytes)", file_id, status, saved.doc_id, len(data))
    return DriveImport(status, message, doc_id=saved.doc_id, document=saved.model_dump(by_alias=True))


async def ensure_current(user: Any, doc: dict[str, Any], *, force: bool = False) -> DriveImport | None:
    """Check a Drive copy against Drive and update it if Drive changed.

    None when it isn't a Drive copy or was checked within ``CHECK_EVERY_S``.
    Never asks for a new approval: if Google wants one, the copy stays as it is.
    """
    if doc.get("source") != "drive" or not doc.get("driveFileId"):
        return None
    ref = doc.get("sourceRef") or {}
    now = time.time()
    if not force:
        if now - float(ref.get("checkedAt") or 0) < CHECK_EVERY_S:
            return None
        if now - float(ref.get("approvalAskedAt") or 0) < APPROVAL_BACKOFF_S:
            return None
    result = await import_file(user, str(doc["driveFileId"]))
    if result.status == "waiting":
        # Google wants an approval to read the file. The copy stays as it is;
        # importing it again from the Drive tab is where the person approves.
        update_document(DOCS, str(doc["__id"]), {"sourceRef": {**ref, "checkedAt": now, "approvalAskedAt": now}})
        return DriveImport(
            "unchanged",
            "Couldn't check Drive: Google asks for your approval first.",
            doc_id=str(doc["__id"]),
            needs_approval=True,
        )
    if result.status == "failed":
        update_document(DOCS, str(doc["__id"]), {"sourceRef": {**ref, "checkFailedAt": now}})
    return result


def mark_seen(doc_id: str, doc: dict[str, Any]) -> None:
    """The owner opened this Drive copy: clear its "updated since you last opened it" dot."""
    if doc.get("source") == "drive" and doc.get("driveUpdatedAt"):
        update_document(DOCS, doc_id, {"driveSeenAt": datetime.now(UTC).isoformat()})


async def refresh_attached(uid: str, doc_ids: list[str], *, timeout_s: float = 20.0) -> list[str]:
    """Before a chat turn reads its attached documents: check the Drive copies among them.

    Returns the ids that were updated, so the caller reloads them. A check still
    running at ``timeout_s`` finishes in the background; this turn reads the copy
    as it was. Never raises.
    """
    import asyncio

    if not uid or not doc_ids:
        return []
    try:
        docs = [(d, get_document(DOCS, d)) for d in dict.fromkeys(doc_ids)]
        stale = [
            {**doc, "__id": d}
            for d, doc in docs
            if doc
            and doc.get("userId") == uid
            and doc.get("source") == "drive"
            and doc.get("sourceState") not in ("kept", "edited")
            and time.time() - float((doc.get("sourceRef") or {}).get("checkedAt") or 0) >= CHECK_EVERY_S
        ]
        if not stale:
            return []
        from auth.firebase_auth import resolve_user_by_uid

        user = resolve_user_by_uid(uid)
        if user is None:
            return []
        tasks = [asyncio.ensure_future(ensure_current(user, doc)) for doc in stale]
        done, _pending = await asyncio.wait(tasks, timeout=timeout_s)
        updated = []
        for task in done:
            result = task.result() if not task.exception() else None
            if result is not None and result.status == "updated":
                updated.append(result.doc_id)
        return updated
    except Exception as exc:
        log.warning("drive_import: refreshing attached copies failed: %s", exc)
        return []


async def import_drive_file(file_id: str, use_drive_version: bool = False, tool_context: Any = None) -> dict[str, Any]:
    """Bring a Google Drive file into the person's documents, parsed, so it can be opened,
    searched, cited and added to projects; or bring an earlier copy up to date.

    Use the exact file id from ``search_files`` or ``list_recent_files``. Google Docs,
    Sheets and Slides come in as Word, Excel and PowerPoint. The copy is private to the
    person and checks Drive for a newer version whenever it's used again.

    A copy the person edited here stays as it is (status ``edited``); pass
    ``use_drive_version=True`` only when they ask to replace their edit with Drive's
    version (the edit stays in the document's history).

    Returns ``status`` (imported, updated, unchanged, kept, edited, waiting, refused, failed),
    ``message`` to pass on in plain words, ``doc_id`` once it's a document, and
    ``approve_url`` when Google asks the person to approve reading the file.
    """
    from auth.firebase_auth import resolve_user_by_uid
    from tools.documents.context import resolve_caller_uid

    uid = resolve_caller_uid(tool_context)
    user = resolve_user_by_uid(uid) if uid else None
    if user is None:
        return {"status": "failed", "message": "Couldn't tell who is asking, so nothing was imported."}
    result = await import_file(user, file_id, use_drive_version=use_drive_version)
    out = result.as_dict()
    out.pop("document", None)  # the model needs the id and the outcome, not the record
    if "docId" in out:
        out["doc_id"] = out.pop("docId")
    if "approveUrl" in out:
        out["approve_url"] = out.pop("approveUrl")
        out.pop("approvalId", None)
    return out
