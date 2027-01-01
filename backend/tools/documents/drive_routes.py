"""Routes for Google Drive files as documents (google-drive-import.md).

- ``POST /api/documents/import-from-drive``: bring a Drive file in, or bring its copy up to date.
- ``GET /api/documents/drive-copies?fileIds=a,b``: which of these the caller already has.
- ``POST /api/documents/{doc_id}/check-drive``: check a copy against Drive when it's opened.
"""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from auth import User, get_current_user
from db.firestore import get_document
from tools.documents import drive_import

_CurrentUser = Annotated[User, Depends(get_current_user)]

router = APIRouter(tags=["documents"])

_MAX_IDS = 100


class _ImportRequest(BaseModel):
    file_id: str = Field(alias="fileId", min_length=1, max_length=200)
    # "Use Drive's version" on a copy edited here: Drive's version replaces it.
    use_drive_version: bool = Field(default=False, alias="useDriveVersion")

    model_config = {"populate_by_name": True}


@router.post("/api/documents/import-from-drive")
async def import_from_drive(body: _ImportRequest, user: _CurrentUser) -> dict[str, Any]:
    """Import a Drive file as a document (or update the copy). ``status`` says what happened:
    imported, updated, unchanged, kept, edited, waiting (``approveUrl``), refused or failed."""
    result = await drive_import.import_file(user, body.file_id, use_drive_version=body.use_drive_version)
    return result.as_dict()


@router.get("/api/documents/drive-copies")
def drive_copies(user: _CurrentUser, file_ids: Annotated[str, Query(alias="fileIds")] = "") -> dict[str, Any]:
    ids = [i.strip() for i in file_ids.split(",") if i.strip()][:_MAX_IDS]
    return {"copies": drive_import.copies_for(user.uid, ids)}


@router.post("/api/documents/{doc_id}/check-drive")
async def check_drive(doc_id: str, user: _CurrentUser) -> dict[str, Any]:
    """Check a Drive copy against Drive (at most every few minutes) and update it if Drive changed.
    ``status: "skipped"`` when it isn't a Drive copy or was checked a moment ago."""
    doc = get_document(drive_import.DOCS, doc_id)
    if doc is None:
        raise HTTPException(status_code=404, detail="Document not found")
    if doc.get("userId") != user.uid:
        raise HTTPException(status_code=403, detail="You don't have access to this document.")
    result = await drive_import.ensure_current(user, {**doc, "__id": doc_id})
    # The viewer may read the record straight from Firestore, never calling
    # GET /api/documents/{id}: this call is what says the person opened it.
    drive_import.mark_seen(doc_id, get_document(drive_import.DOCS, doc_id) or doc)
    return {"status": "skipped"} if result is None else result.as_dict()


# ------------------------------------------------------------------ Save to Drive


class _SaveRequest(BaseModel):
    title: str | None = Field(default=None, max_length=250)
    parent_id: str | None = Field(default=None, alias="parentId", max_length=200)
    as_google: bool | None = Field(default=None, alias="asGoogle")
    new_copy: bool = Field(default=False, alias="newCopy")

    model_config = {"populate_by_name": True}


class _MoveRequest(BaseModel):
    parent_id: str = Field(alias="parentId", min_length=1, max_length=200)

    model_config = {"populate_by_name": True}


def _own(doc_id: str, user: User) -> dict[str, Any]:
    doc = get_document(drive_import.DOCS, doc_id)
    if doc is None:
        raise HTTPException(status_code=404, detail="Document not found")
    if doc.get("userId") != user.uid:
        raise HTTPException(status_code=403, detail="You don't have access to this document.")
    return {**doc, "__id": doc_id}


@router.get("/api/documents/{doc_id}/drive-save")
def drive_save_options(doc_id: str, user: _CurrentUser) -> dict[str, Any]:
    """What the Save to Drive dialog and "Move in Drive…" start with: defaults, the
    current link (``driveSave``) and the folders to offer (``id`` "root" = My Drive)."""
    from tools.documents import drive_save

    doc = _own(doc_id, user)
    return {
        "defaults": drive_save.defaults(doc),
        "driveSave": doc.get("driveSave"),
        "folders": drive_save.folder_choices(user.uid, doc),
    }


@router.post("/api/documents/{doc_id}/save-to-drive")
async def save_to_drive(doc_id: str, body: _SaveRequest, user: _CurrentUser) -> dict[str, Any]:
    """Save the document to Drive, or update the file saved before. ``status``: saved,
    updated, waiting (``approveUrl``), refused or failed; ``driveSave`` is the new link."""
    from tools.documents import drive_save

    _own(doc_id, user)
    result = await drive_save.save_to_drive(
        user, doc_id, title=body.title, parent_id=body.parent_id, as_google=body.as_google, new_copy=body.new_copy
    )
    return result.as_dict()


@router.post("/api/documents/{doc_id}/move-in-drive")
async def move_in_drive(doc_id: str, body: _MoveRequest, user: _CurrentUser) -> dict[str, Any]:
    """Move the document's saved Drive file to another Drive folder."""
    from tools.documents import drive_save

    _own(doc_id, user)
    return (await drive_save.move_in_drive(user, doc_id, body.parent_id)).as_dict()


@router.post("/api/documents/{doc_id}/trash-in-drive")
async def trash_in_drive(doc_id: str, user: _CurrentUser) -> dict[str, Any]:
    """Move the document's saved Drive file to the bin (Google asks first). The document stays."""
    from tools.documents import drive_save

    _own(doc_id, user)
    return (await drive_save.trash_in_drive(user, doc_id)).as_dict()
