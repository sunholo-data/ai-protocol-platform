"""Save a document to Google Drive (docs/design/v6.46.0/google-drive-import.md, "Save to Drive").

The other direction from :mod:`drive_import`. Google's ``drive.file`` scope (the
"Google Drive (save files)" product) lets the platform change only files it
created, so a save never touches an original: it makes a file of the platform's
own, or updates one it made before.

* **As a file** (Word, Excel, PowerPoint, PDF, …): later saves upload a new
  revision of the same Drive file.
* **As a Google Doc / Sheet / Slides**: Drive converts the upload. Google takes
  no revision of a native file ("Uploading a revision to a Google Native file
  type is not supported", measured 2026-12-07), so a later save makes a new copy,
  "… (2)".

The document keeps a push-only link, ``driveSave``: ``{fileId, viewUrl, as,
title, parentId, savedAt, savedVersion, copies}``. A check never pulls from it.
Renaming the document renames the saved file; "Move in Drive…" moves it; binning
it is separate and Google asks first. All calls go through the same Google
bridge as a model's call (``google_tools.call_for_backend``): grants, blocked
files, approvals and logging included.
"""

from __future__ import annotations

import asyncio
import base64
import logging
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import PurePosixPath
from typing import Any, Literal

from db.firestore import get_document, query_documents, update_document
from tools.documents import drive_import
from tools.documents.drive_import import (
    _AccessLost,
    _google,
    _NeedsApproval,
    _Refused,
    _Unavailable,
)

log = logging.getLogger(__name__)

DOCS = drive_import.DOCS
# create_file refused a 10.6 MB upload and took 4.6 MB (M0, 2026-12-07).
MAX_SAVE_BYTES = 9 * 1024 * 1024

# What each stored format uploads as.
UPLOAD_MIME = {
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    "pdf": "application/pdf",
    "md": "text/markdown",
    "txt": "text/plain",
    "csv": "text/csv",
    "html": "text/html",
    "png": "image/png",
    "jpg": "image/jpeg",
    "jpeg": "image/jpeg",
}
# Formats Drive converts to its own kind, and what that kind is called.
GOOGLE_KIND = {"docx": "Google Doc", "xlsx": "Google Sheet", "pptx": "Google Slides"}
_GOOGLE_MIME_PREFIX = "application/vnd.google-apps."

SaveStatus = Literal["saved", "updated", "moved", "renamed", "trashed", "waiting", "refused", "failed"]


@dataclass
class DriveSave:
    """What a save, move, rename or bin did. ``message`` is for the person."""

    status: SaveStatus
    message: str = ""
    file_id: str = ""
    view_url: str = ""
    approve_url: str = ""
    approval_id: str = ""
    save: dict[str, Any] | None = None

    def as_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {"status": self.status, "message": self.message}
        if self.file_id:
            out["fileId"] = self.file_id
        if self.view_url:
            out["viewUrl"] = self.view_url
        if self.approve_url:
            out["approveUrl"] = self.approve_url
            out["approvalId"] = self.approval_id
        if self.save is not None:
            out["driveSave"] = self.save
        return out


def _session(doc_id: str) -> str:
    return f"drive-save:{doc_id}"


def _fmt(doc: dict[str, Any]) -> str:
    fmt = str(doc.get("sourceFormat") or "").lower().lstrip(".")
    return fmt or PurePosixPath(str(doc.get("originalFilename") or "")).suffix.lower().lstrip(".")


def _stem(name: str) -> str:
    return PurePosixPath(name).stem if PurePosixPath(name).suffix else name


def _from_google_original(doc: dict[str, Any]) -> bool:
    ref = doc.get("sourceRef") or {}
    return doc.get("source") == "drive" and str(ref.get("mimeType") or "").startswith(_GOOGLE_MIME_PREFIX)


def defaults(doc: dict[str, Any]) -> dict[str, Any]:
    """What the first-save dialog starts with (decision 2): name, where, and as what."""
    fmt = _fmt(doc)
    saved = doc.get("driveSave") or {}
    can_google = fmt in GOOGLE_KIND
    as_google = bool(saved.get("as") == "google") if saved else (can_google and _from_google_original(doc))
    name = str(doc.get("originalFilename") or "Document")
    if doc.get("source") == "drive" and doc.get("sourceState") == "edited":
        name = f"{_stem(name)} (edited){PurePosixPath(name).suffix}"
    ref = doc.get("sourceRef") or {}
    return {
        "title": str(saved.get("title") or name),
        "parentId": str(saved.get("parentId") or (ref.get("parentId") if doc.get("source") == "drive" else "") or ""),
        "asGoogle": as_google,
        "canGoogle": can_google,
        "googleKind": GOOGLE_KIND.get(fmt, ""),
        "fileKind": {"docx": "Word file", "xlsx": "Excel file", "pptx": "PowerPoint file"}.get(
            fmt, f"{fmt.upper()} file"
        ),
        "saveable": fmt in UPLOAD_MIME,
    }


async def _read_bytes(doc: dict[str, Any]) -> bytes:
    source_url = str(doc.get("sourceUrl") or "")
    if not source_url.startswith("gs://"):
        raise _Unavailable("This document has no stored file.")
    bucket, _, blob = source_url[len("gs://") :].partition("/")

    def _read() -> bytes:
        from google.cloud import storage

        return storage.Client().bucket(bucket).blob(blob).download_as_bytes()

    try:
        return await asyncio.to_thread(_read)
    except Exception as exc:
        log.error("drive_save: reading %s failed: %s", source_url, exc)
        raise _Unavailable("Couldn't read the document's file.") from exc


async def _g(uid: str, tool: str, args: dict[str, Any], session_id: str) -> dict[str, Any]:
    """``drive_import._google``, with anything unexpected turned into "couldn't reach Drive"
    (an approval too large to store, a crash in the bridge) instead of a 500."""
    try:
        return await _google(uid, tool, args, session_id)
    except (_NeedsApproval, _AccessLost, _Refused, _Unavailable):
        raise
    except Exception as exc:
        log.exception("drive_save: %s failed", tool)
        raise _Unavailable(f"{tool} failed: {type(exc).__name__}") from exc


def _owned(uid: str, doc_id: str) -> dict[str, Any] | None:
    doc = get_document(DOCS, doc_id)
    if not doc or doc.get("userId") != uid:
        return None
    return {**doc, "__id": doc_id}


def _waiting(exc: _NeedsApproval, what: str) -> DriveSave:
    return DriveSave(
        "waiting",
        f"Google asks you to approve {what} first.",
        approve_url=exc.approve_url,
        approval_id=exc.approval_id,
    )


def _unavailable(exc: Exception) -> DriveSave:
    log.warning("drive_save: Google unavailable: %s", exc)
    return DriveSave("failed", "Couldn't reach Google Drive just now. Try again in a minute.")


async def save_to_drive(
    user: Any,
    doc_id: str,
    *,
    title: str | None = None,
    parent_id: str | None = None,
    as_google: bool | None = None,
    new_copy: bool = False,
) -> DriveSave:
    """Save document ``doc_id`` to the person's Drive, or update the file saved before.

    A document saved before as a file gets a new revision of that file, unless
    ``new_copy`` or a different name, folder or kind is asked for. A Google-format
    save always makes a new file. Never touches the original of a Drive copy.
    """
    uid = str(user.uid)
    doc = _owned(uid, doc_id)
    if doc is None:
        return DriveSave("refused", "That document isn't one of yours.")
    start = defaults(doc)
    fmt = _fmt(doc)
    mime = UPLOAD_MIME.get(fmt)
    if mime is None:
        return DriveSave("refused", f"A .{fmt or '?'} document can't be saved to Drive from here.")
    google = start["asGoogle"] if as_google is None else bool(as_google and fmt in GOOGLE_KIND)
    saved = doc.get("driveSave") or {}
    session_id = _session(doc_id)
    try:
        data = await _read_bytes(doc)
    except _Unavailable as exc:
        return DriveSave("failed", str(exc))
    if len(data) > MAX_SAVE_BYTES:
        mb = len(data) / (1024 * 1024)
        return DriveSave(
            "refused",
            f"This document is {mb:.0f} MB; Google Drive only takes files up to {MAX_SAVE_BYTES // (1024 * 1024)} MB from here.",
        )
    content = base64.b64encode(data).decode()
    version = doc.get("currentVersion")
    now = datetime.now(UTC).isoformat()

    same_place = (title in (None, "", saved.get("title"))) and (parent_id in (None, saved.get("parentId")))
    if saved.get("fileId") and saved.get("as") == "file" and not google and not new_copy and same_place:
        try:
            await _g(
                uid,
                "upload_file_revision",
                {"fileId": saved["fileId"], "base64Content": content, "contentMimeType": mime},
                session_id,
            )
            record = {**saved, "savedAt": now, "savedVersion": version}
            update_document(DOCS, doc_id, {"driveSave": record})
            log.info("drive_save: %s updated %s (%d bytes)", doc_id, saved["fileId"], len(data))
            return DriveSave(
                "updated",
                "Updated in Drive.",
                file_id=saved["fileId"],
                view_url=str(saved.get("viewUrl") or ""),
                save=record,
            )
        except _NeedsApproval as exc:
            return _waiting(exc, "updating this file")
        except _AccessLost:
            # The saved file is gone (binned or deleted in Drive): make a new one.
            saved = {}
        except _Refused as exc:
            return DriveSave("refused", str(exc))
        except _Unavailable as exc:
            return _unavailable(exc)

    copies = int(saved.get("copies") or 0) + 1 if saved.get("fileId") else 1
    name = (title or "").strip() or start["title"]
    if google:
        name = _stem(name)
        if saved.get("fileId") and not title and copies > 1:
            name = f"{_stem(str(saved.get('title') or name))} ({copies})"
    parent = start["parentId"] if parent_id is None else parent_id
    args: dict[str, Any] = {
        "title": name[:250],
        "base64Content": content,
        "contentMimeType": mime,
        "disableConversionToGoogleType": not google,
    }
    if parent and parent != "root":
        args["parentId"] = parent
    try:
        made = await _g(uid, "create_file", args, session_id)
    except _NeedsApproval as exc:
        return _waiting(exc, "saving this file")
    except _AccessLost:
        return DriveSave("refused", "You can't save into that folder in Drive. Pick another one.")
    except _Refused as exc:
        return DriveSave("refused", str(exc))
    except _Unavailable as exc:
        return _unavailable(exc)
    file_id = str(made.get("id") or "")
    if not file_id:
        return DriveSave("failed", "Google didn't say where it saved the file.")
    record = {
        "fileId": file_id,
        "viewUrl": str(made.get("viewUrl") or f"https://drive.google.com/file/d/{file_id}/view"),
        "as": "google" if google else "file",
        "title": str(made.get("title") or name),
        "parentId": str(made.get("parentId") or parent or ""),
        "savedAt": now,
        "savedVersion": version,
        "copies": copies,
    }
    update_document(DOCS, doc_id, {"driveSave": record})
    log.info("drive_save: %s saved as %s (%s, %d bytes)", doc_id, file_id, record["as"], len(data))
    return DriveSave("saved", "Saved to Drive.", file_id=file_id, view_url=record["viewUrl"], save=record)


async def move_in_drive(user: Any, doc_id: str, parent_id: str) -> DriveSave:
    """Move the document's saved Drive file into folder ``parent_id`` ("root" = My Drive)."""
    uid = str(user.uid)
    doc = _owned(uid, doc_id)
    saved = (doc or {}).get("driveSave") or {}
    if not saved.get("fileId"):
        return DriveSave("refused", "This document hasn't been saved to Drive.")
    parent_id = (parent_id or "").strip()
    if not parent_id:
        return DriveSave("refused", "Pick a folder to move it to.")
    try:
        moved = await _g(uid, "update_file", {"fileId": saved["fileId"], "parentId": parent_id}, _session(doc_id))
    except _NeedsApproval as exc:
        return _waiting(exc, "moving this file")
    except _AccessLost:
        return DriveSave("refused", "Couldn't move it: the file or that folder isn't in your Drive any more.")
    except _Refused as exc:
        return DriveSave("refused", str(exc))
    except _Unavailable as exc:
        return _unavailable(exc)
    record = {**saved, "parentId": str(moved.get("parentId") or parent_id)}
    update_document(DOCS, doc_id, {"driveSave": record})
    return DriveSave(
        "moved", "Moved in Drive.", file_id=saved["fileId"], view_url=str(saved.get("viewUrl") or ""), save=record
    )


async def rename_in_drive(user: Any, doc_id: str, filename: str) -> DriveSave | None:
    """The document was renamed here: rename its saved Drive file to match. None when it has none."""
    uid = str(user.uid)
    doc = _owned(uid, doc_id)
    saved = (doc or {}).get("driveSave") or {}
    if not saved.get("fileId"):
        return None
    title = _stem(filename) if saved.get("as") == "google" else filename
    if title == saved.get("title"):
        return None
    try:
        await _g(uid, "update_file", {"fileId": saved["fileId"], "title": title}, _session(doc_id))
    except _NeedsApproval as exc:
        return _waiting(exc, "renaming the Drive file")
    except (_AccessLost, _Refused):
        return DriveSave("failed", "Renamed here; couldn't rename it in Drive: the file isn't in your Drive any more.")
    except _Unavailable:
        return DriveSave("failed", "Renamed here; couldn't rename it in Drive: Google didn't answer.")
    record = {**saved, "title": title}
    update_document(DOCS, doc_id, {"driveSave": record})
    return DriveSave("renamed", "Renamed in Drive too.", file_id=saved["fileId"], save=record)


async def trash_in_drive(user: Any, doc_id: str) -> DriveSave:
    """Move the document's saved Drive file to the bin. The document here stays."""
    uid = str(user.uid)
    doc = _owned(uid, doc_id)
    saved = (doc or {}).get("driveSave") or {}
    if not saved.get("fileId"):
        return DriveSave("refused", "This document hasn't been saved to Drive.")
    try:
        await _g(uid, "trash_file", {"fileId": saved["fileId"]}, _session(doc_id))
    except _NeedsApproval as exc:
        return _waiting(exc, "moving the Drive file to the bin")
    except _AccessLost:
        pass  # already gone: forget it all the same
    except _Refused as exc:
        return DriveSave("refused", str(exc))
    except _Unavailable as exc:
        return _unavailable(exc)
    update_document(DOCS, doc_id, {"driveSave": None})
    return DriveSave("trashed", "Moved the Drive file to the bin. The document here stays.", file_id=saved["fileId"])


def folder_choices(uid: str, doc: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    """Folders to offer in "Move in Drive…" and the save dialog: My Drive, then the
    folders of the person's own Drive seen while placing imports (the sidebar's
    ``Google Drive/…`` mirror), as ``{id, path, label}``. ``id`` "root" is My Drive.
    """
    me = drive_import._my_google_email(uid)
    rows = {
        str(r.get("folderId")): r
        for r in query_documents(drive_import.FOLDER_CACHE, filters=[("uid", "==", uid)], limit=500)
        if r.get("folderId") and not r.get("unreadable")
    }

    def chain(folder_id: str) -> list[str] | None:
        parts: list[str] = []
        seen: set[str] = set()
        while folder_id and folder_id not in seen:
            seen.add(folder_id)
            row = rows.get(folder_id)
            if row is None:
                return None
            if not row.get("parentId"):
                # A root: the person's own My Drive only (others' files aren't theirs to file).
                return parts if me and str(row.get("owner") or "").lower() == me else None
            parts.insert(0, drive_import._clean(str(row.get("title") or "")) or "Untitled")
            folder_id = str(row["parentId"])
        return None

    out: list[dict[str, Any]] = [{"id": "root", "path": [], "label": "My Drive"}]
    for folder_id in rows:
        parts = chain(folder_id)
        if parts:
            out.append({"id": folder_id, "path": parts, "label": " / ".join(["My Drive", *parts])})
    current = ((doc or {}).get("driveSave") or {}).get("parentId")
    for entry in out:
        entry["current"] = bool(current) and entry["id"] == current
    out[1:] = sorted(out[1:], key=lambda e: [p.lower() for p in e["path"]])
    return out


async def save_document_to_drive(
    doc_id: str,
    title: str = "",
    folder_id: str = "",
    as_google: bool | None = None,
    new_copy: bool = False,
    tool_context: Any = None,
) -> dict[str, Any]:
    """Save one of the person's documents to their Google Drive, or update the file saved before.

    Only when the person asked in this conversation. ``title`` defaults to the
    document's name; ``folder_id`` to where it was saved before, next to the
    original for a Drive copy, else My Drive (use a folder id from ``search_files``).
    ``as_google`` makes a Google Doc / Sheet / Slides to edit in Google (a later
    save then makes a new copy); otherwise a Word / Excel / PowerPoint file that
    later saves update in place. The original of a Drive copy is never changed.

    Returns ``status`` (saved, updated, waiting, refused, failed), ``message`` to
    pass on, ``file_id`` and ``view_url`` to link to, and ``approve_url`` when
    Google asks first. Move or rename the saved file later with ``update_file``
    and the returned ``file_id``.
    """
    from auth.firebase_auth import resolve_user_by_uid
    from tools.documents.context import resolve_caller_uid

    uid = resolve_caller_uid(tool_context)
    user = resolve_user_by_uid(uid) if uid else None
    if user is None:
        return {"status": "failed", "message": "Couldn't tell who is asking, so nothing was saved."}
    result = await save_to_drive(
        user,
        doc_id,
        title=title or None,
        parent_id=folder_id or None,
        as_google=as_google,
        new_copy=new_copy,
    )
    out = {"status": result.status, "message": result.message}
    if result.file_id:
        out["file_id"] = result.file_id
    if result.view_url:
        out["view_url"] = result.view_url
    if result.approve_url:
        out["approve_url"] = result.approve_url
    return out
