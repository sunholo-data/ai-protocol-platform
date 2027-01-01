"""Google Drive files as documents (docs/design/v6.46.0/google-drive-import.md).

Google (``google_tools.call_for_backend``), ingest and the stored-file moves are
stood in; Firestore is the in-memory client. All names and ids are made up.
"""

from __future__ import annotations

import base64
import time
from types import SimpleNamespace
from typing import Any

import pytest

import db.firestore as fs
import db.folders as folders_db
from db.firestore_inmemory import InMemoryFirestoreClient
from integrations.google_oauth import products
from tools.documents import drive_import

UID = "alice"
USER = SimpleNamespace(uid=UID, email="alice@example.com")
DOCX = drive_import.EXPORTS["application/vnd.google-apps.document"][0]


class FakeDrive:
    """Drive as Google's MCP tools answer it, for one person."""

    def __init__(self) -> None:
        self.files: dict[str, dict[str, Any]] = {
            "root1": {
                "id": "root1",
                "title": "My Drive",
                "mimeType": drive_import.FOLDER_MIME,
                "owner": "alice@example.com",
            },
            "fin": {"id": "fin", "title": "Finance", "mimeType": drive_import.FOLDER_MIME, "parentId": "root1"},
            "doc1": {
                "id": "doc1",
                "title": "Plan",
                "mimeType": "application/vnd.google-apps.document",
                "parentId": "fin",
                "modifiedTime": "2026-12-01T10:00:00Z",
                "etag": "e1",
                "viewUrl": "https://docs.google.com/document/d/doc1/edit",
                "downloadRestriction": {},
            },
        }
        self.unreadable: set[str] = set()
        self.ask_for: set[str] = set()
        self.calls: list[tuple[str, dict[str, Any]]] = []

    async def __call__(self, uid: str, server: str, tool: str, args: dict[str, Any], session_id: str = "") -> dict:
        assert server == "google-drive" and uid == UID
        self.calls.append((tool, args))
        file_id = args["fileId"]
        if file_id in self.ask_for:
            return {"status": "needs_approval", "approve_url": "https://app.example.com/approve/x", "approval_id": "x"}
        if file_id in self.unreadable or file_id not in self.files:
            return {"isError": True, "content": [{"type": "text", "text": "File not found: 404"}]}
        if tool == "get_file_metadata":
            return {"structuredContent": dict(self.files[file_id])}
        if tool == "download_file_content":
            payload = f"{file_id}:{self.files[file_id]['etag'] if 'etag' in self.files[file_id] else ''}".encode()
            return {"structuredContent": {"id": file_id, "content": base64.b64encode(payload).decode()}}
        raise AssertionError(tool)

    def downloads(self) -> list[dict[str, Any]]:
        return [a for t, a in self.calls if t == "download_file_content"]


@pytest.fixture
def drive(monkeypatch) -> FakeDrive:
    monkeypatch.setattr(fs, "_client", InMemoryFirestoreClient())
    fake = FakeDrive()
    from tools.mcp import google_tools

    monkeypatch.setattr(google_tools, "call_for_backend", fake)
    monkeypatch.setattr(drive_import, "_my_google_email", lambda uid: "alice@example.com")
    return fake


@pytest.fixture
def ingested(monkeypatch, drive) -> list[dict[str, Any]]:
    """Stand in for ingest_document: same-name-in-folder reuses the id, like the real one."""
    seen: list[dict[str, Any]] = []

    async def fake_ingest(**kw: Any):
        seen.append(kw)
        folder_id = folders_db.ensure_named_folder(kw["user"].uid, kw["folder_path"])
        rows = fs.query_documents(
            "parsed_documents",
            filters=[("userId", "==", UID), ("folderId", "==", folder_id), ("originalFilename", "==", kw["filename"])],
            limit=1,
        )
        doc_id = rows[0]["__id"] if rows else f"d{len(seen)}"
        fs.set_document(
            "parsed_documents",
            doc_id,
            {
                "userId": UID,
                "folderId": folder_id,
                "originalFilename": kw["filename"],
                "parseStatus": "parsed",
                "source": kw["source"],
                "sourceRef": kw["source_ref"],
                "bytes": kw["file_bytes"].decode(),
            },
        )
        return SimpleNamespace(doc_id=doc_id, model_dump=lambda **_: {"id": doc_id})

    import tools.documents.ingest as ingest

    monkeypatch.setattr(ingest, "ingest_document", fake_ingest)

    def fake_move(doc_id, doc, folder_id, replace, user):
        fs.update_document("parsed_documents", doc_id, {"folderId": folder_id})
        return {**doc, "folderId": folder_id}

    def fake_rename(doc_id, doc, name, user):
        fs.update_document("parsed_documents", doc_id, {"originalFilename": name})
        return {**doc, "originalFilename": name}

    import tools.documents.routes as routes

    monkeypatch.setattr(routes, "_move_document", fake_move)
    monkeypatch.setattr(routes, "_rename_document", fake_rename)
    return seen


def _doc(doc_id: str) -> dict[str, Any]:
    return {**fs.get_document("parsed_documents", doc_id), "__id": doc_id}


def _folder_name(folder_id: str) -> str:
    return next(f["name"] for f in folders_db.list_folders(UID) if f["id"] == folder_id)


class TestImport:
    async def test_a_google_doc_comes_in_as_word_where_it_lives_in_drive(self, drive, ingested):
        result = await drive_import.import_file(USER, "doc1")

        assert result.status == "imported"
        (call,) = ingested
        assert call["filename"] == "Plan.docx" and call["folder_path"] == "Google Drive/Finance"
        assert call["source"] == "drive" and call["source_ref"]["fileId"] == "doc1"
        assert drive.downloads() == [{"fileId": "doc1", "exportMimeType": DOCX}]
        doc = _doc(result.doc_id)
        assert doc["driveFileId"] == "doc1" and doc["sourceState"] == "current"
        assert doc["sourceRef"]["path"] == ["Finance"]

    async def test_importing_it_again_unchanged_downloads_nothing(self, drive, ingested):
        first = await drive_import.import_file(USER, "doc1")

        again = await drive_import.import_file(USER, "doc1")

        assert again.status == "unchanged" and again.doc_id == first.doc_id
        assert len(drive.downloads()) == 1

    async def test_a_change_in_drive_is_a_new_version_of_the_same_document(self, drive, ingested):
        first = await drive_import.import_file(USER, "doc1")
        drive.files["doc1"].update(modifiedTime="2026-12-07T09:00:00Z", etag="e2")

        again = await drive_import.import_file(USER, "doc1")

        assert again.status == "updated" and again.doc_id == first.doc_id
        doc = _doc(first.doc_id)
        assert doc["bytes"] == "doc1:e2" and doc["sourceRef"]["etag"] == "e2"
        assert doc.get("driveUpdatedAt"), "the sidebar's 'updated' dot"

    async def test_a_file_moved_in_drive_moves_its_copy(self, drive, ingested):
        first = await drive_import.import_file(USER, "doc1")
        drive.files["ops"] = {"id": "ops", "title": "Ops", "mimeType": drive_import.FOLDER_MIME, "parentId": "root1"}
        drive.files["doc1"].update(parentId="ops", title="Plan v2", modifiedTime="2026-12-07T09:00:00Z", etag="e2")
        fs.delete_document(drive_import.FOLDER_CACHE, drive_import._cache_id(UID, "fin"))

        again = await drive_import.import_file(USER, "doc1")

        doc = _doc(again.doc_id)
        assert again.doc_id == first.doc_id
        assert _folder_name(doc["folderId"]) == "Google Drive/Ops" and doc["originalFilename"] == "Plan v2.docx"


class TestWhereItGoes:
    async def test_a_file_in_someone_elses_folder_goes_under_shared_with_me(self, drive, ingested):
        drive.files["theirs"] = {"id": "theirs", "title": "Brief", "mimeType": "application/pdf", "parentId": "x"}
        drive.files["theirs"].update(modifiedTime="t", etag="e")
        drive.unreadable.add("x")

        await drive_import.import_file(USER, "theirs")

        assert ingested[0]["folder_path"] == "Google Drive/Shared with me"
        assert ingested[0]["filename"] == "Brief.pdf"

    async def test_someone_elses_my_drive_is_shared_with_me_too(self, drive, ingested):
        drive.files["bobroot"] = {
            "id": "bobroot",
            "title": "My Drive",
            "mimeType": drive_import.FOLDER_MIME,
            "owner": "bob@example.org",
        }
        drive.files["bobs"] = {
            "id": "bobs",
            "title": "Specs",
            "mimeType": drive_import.FOLDER_MIME,
            "parentId": "bobroot",
        }
        drive.files["f"] = {
            "id": "f",
            "title": "Spec.pdf",
            "mimeType": "application/pdf",
            "parentId": "bobs",
            "etag": "e",
        }

        await drive_import.import_file(USER, "f")

        assert ingested[0]["folder_path"] == "Google Drive/Shared with me/Specs"

    async def test_a_shared_drive_keeps_its_name(self, drive, ingested):
        drive.files["sd"] = {"id": "sd", "title": "Sales team", "mimeType": drive_import.FOLDER_MIME}
        drive.files["f"] = {
            "id": "f",
            "title": "Deck",
            "mimeType": "application/vnd.google-apps.presentation",
            "parentId": "sd",
            "etag": "e",
        }

        await drive_import.import_file(USER, "f")

        assert ingested[0]["folder_path"] == "Google Drive/Sales team" and ingested[0]["filename"] == "Deck.pptx"

    async def test_a_slash_in_a_title_doesnt_make_a_folder(self, drive, ingested):
        drive.files["doc1"]["title"] = "Q1/Q2 plan"

        await drive_import.import_file(USER, "doc1")

        assert ingested[0]["filename"] == "Q1-Q2 plan.docx"


class TestRefusals:
    @pytest.mark.parametrize(
        ("change", "message"),
        [
            ({"downloadRestriction": {"restrictedForReaders": True}}, "turned off downloads"),
            ({"trashed": True}, "bin"),
            ({"mimeType": "application/zip", "title": "photos.zip"}, "can't be read as a document"),
            ({"mimeType": drive_import.FOLDER_MIME}, "folder"),
        ],
    )
    async def test_refused_without_downloading(self, drive, ingested, change, message):
        drive.files["doc1"].update(change)

        result = await drive_import.import_file(USER, "doc1")

        assert result.status == "refused" and message in result.message
        assert drive.downloads() == [] and ingested == []

    async def test_google_asking_for_approval_waits_with_the_link(self, drive, ingested):
        drive.ask_for.add("doc1")

        result = await drive_import.import_file(USER, "doc1")

        assert result.status == "waiting" and result.approve_url.endswith("/approve/x")
        assert "don't ask again for this file" in result.message


class TestLosingAccess:
    """Mark, 2026-12-07: losing access in Drive keeps the copy readable; it stops updating."""

    async def test_a_file_you_can_no_longer_open_keeps_its_copy(self, drive, ingested):
        first = await drive_import.import_file(USER, "doc1")
        drive.unreadable.add("doc1")

        result = await drive_import.import_file(USER, "doc1")

        assert result.status == "kept" and result.doc_id == first.doc_id
        doc = _doc(first.doc_id)
        assert doc["sourceState"] == "kept" and doc["bytes"] == "doc1:e1", "the copy is still there, unchanged"

    async def test_downloads_turned_off_later_keeps_the_copy_too(self, drive, ingested):
        first = await drive_import.import_file(USER, "doc1")
        drive.files["doc1"]["downloadRestriction"] = {"restrictedForReaders": True}

        result = await drive_import.import_file(USER, "doc1")

        assert result.status == "kept" and _doc(first.doc_id)["sourceState"] == "kept"

    async def test_access_coming_back_links_it_up_again(self, drive, ingested):
        first = await drive_import.import_file(USER, "doc1")
        drive.unreadable.add("doc1")
        await drive_import.import_file(USER, "doc1")
        drive.unreadable.clear()

        result = await drive_import.import_file(USER, "doc1")

        assert result.status == "unchanged" and _doc(first.doc_id)["sourceState"] == "current"


class TestEnsureCurrent:
    async def test_a_recent_check_isnt_repeated(self, drive, ingested):
        first = await drive_import.import_file(USER, "doc1")
        calls = len(drive.calls)

        assert await drive_import.ensure_current(USER, _doc(first.doc_id)) is None
        assert len(drive.calls) == calls

    async def test_a_stale_copy_is_checked_and_updated(self, drive, ingested):
        first = await drive_import.import_file(USER, "doc1")
        doc = _doc(first.doc_id)
        fs.update_document("parsed_documents", first.doc_id, {"sourceRef": {**doc["sourceRef"], "checkedAt": 0}})
        drive.files["doc1"].update(etag="e2")

        result = await drive_import.ensure_current(USER, _doc(first.doc_id))

        assert result is not None and result.status == "updated"

    async def test_an_approval_prompt_during_a_check_pauses_checks_for_a_day(self, drive, ingested):
        first = await drive_import.import_file(USER, "doc1")
        doc = _doc(first.doc_id)
        fs.update_document("parsed_documents", first.doc_id, {"sourceRef": {**doc["sourceRef"], "checkedAt": 0}})
        drive.ask_for.add("doc1")

        result = await drive_import.ensure_current(USER, _doc(first.doc_id))

        assert result is not None and result.status == "unchanged" and result.as_dict()["needsApproval"] is True
        later = _doc(first.doc_id)
        fs.update_document("parsed_documents", first.doc_id, {"sourceRef": {**later["sourceRef"], "checkedAt": 0}})
        assert await drive_import.ensure_current(USER, _doc(first.doc_id)) is None, "backing off"

    async def test_not_a_drive_copy_is_left_alone(self, drive):
        assert await drive_import.ensure_current(USER, {"__id": "u", "source": "uploaded"}) is None

    async def test_refresh_attached_reports_what_changed(self, drive, ingested, monkeypatch):
        first = await drive_import.import_file(USER, "doc1")
        doc = _doc(first.doc_id)
        fs.update_document(
            "parsed_documents", first.doc_id, {"sourceRef": {**doc["sourceRef"], "checkedAt": time.time() - 3600}}
        )
        drive.files["doc1"].update(etag="e3")
        import auth.firebase_auth as fa

        monkeypatch.setattr(fa, "resolve_user_by_uid", lambda uid: USER)

        assert await drive_import.refresh_attached(UID, [first.doc_id, "missing"]) == [first.doc_id]


class TestCopiesAndTool:
    async def test_copies_for_names_what_is_already_imported(self, drive, ingested):
        first = await drive_import.import_file(USER, "doc1")

        assert drive_import.copies_for(UID, ["doc1", "other"]) == {
            "doc1": {"docId": first.doc_id, "state": "current", "filename": "Plan.docx"}
        }

    async def test_the_chat_tool_returns_ids_and_words_not_the_record(self, drive, ingested, monkeypatch):
        import auth.firebase_auth as fa
        import tools.documents.context as ctx

        monkeypatch.setattr(fa, "resolve_user_by_uid", lambda uid: USER)
        monkeypatch.setattr(ctx, "resolve_caller_uid", lambda c: UID)

        out = await drive_import.import_drive_file("doc1", tool_context=object())

        assert out["status"] == "imported" and out["doc_id"] and "document" not in out


class TestTheModelNeverSeesTheDownloadTool:
    def test_download_is_a_backend_tool_only(self, monkeypatch):
        monkeypatch.setenv("GOOGLE_OAUTH_CLIENT_ID", "client")
        monkeypatch.setenv("GOOGLE_WORKSPACE_PRODUCTS", "drive")
        scopes = products.PRODUCTS["drive"].scopes

        assert "download_file_content" not in products.granted_tools("google-drive", scopes)
        assert "download_file_content" in products.granted_backend_tools("google-drive", scopes)
        assert "download_file_content" not in products.server_tools("google-drive")


class TestTheBridgePath:
    def test_drive_copies_isnt_read_as_a_document_id(self):
        from fast_api_app import app

        paths = [getattr(r, "path", "") for r in app.routes]
        assert paths.index("/api/documents/drive-copies") < paths.index("/api/documents/{doc_id}")


class TestCheckRoute:
    async def test_opening_a_copy_clears_its_updated_dot_even_when_the_check_is_skipped(self, drive, ingested):
        from tools.documents import drive_routes

        first = await drive_import.import_file(USER, "doc1")
        fs.update_document("parsed_documents", first.doc_id, {"driveUpdatedAt": "2026-12-07T09:00:00+00:00"})

        out = await drive_routes.check_drive(first.doc_id, USER)

        assert out == {"status": "skipped"}
        assert _doc(first.doc_id).get("driveSeenAt")

    async def test_someone_elses_copy_is_refused(self, drive, ingested):
        from fastapi import HTTPException

        from tools.documents import drive_routes

        first = await drive_import.import_file(USER, "doc1")
        with pytest.raises(HTTPException) as err:
            await drive_routes.check_drive(first.doc_id, SimpleNamespace(uid="bob", email="bob@example.org"))
        assert err.value.status_code == 403


def test_the_folder_listing_carries_a_drive_copys_row_marks():
    """The sidebar reads these from the listing: without them the dot never shows."""
    assert {"driveFileId", "sourceState", "driveUpdatedAt", "driveSeenAt"} <= set(folders_db.LISTING_FIELDS)


class TestEditedHere:
    """Save to Drive design, decision 4: an edit here stops a copy following Drive."""

    async def _edited(self, drive, ingested) -> str:
        first = await drive_import.import_file(USER, "doc1")
        fs.update_document("parsed_documents", first.doc_id, {"sourceState": "edited", "bytes": "my edit"})
        return first.doc_id

    async def test_an_edited_copy_is_left_alone(self, drive, ingested):
        doc_id = await self._edited(drive, ingested)

        result = await drive_import.import_file(USER, "doc1")

        assert result.status == "edited" and not result.original_changed
        assert len(drive.downloads()) == 1 and _doc(doc_id)["bytes"] == "my edit"

    async def test_a_change_to_the_original_is_noticed_but_not_brought_in(self, drive, ingested):
        doc_id = await self._edited(drive, ingested)
        drive.files["doc1"].update(etag="e2", modifiedTime="2026-12-07T15:10:00Z")

        result = await drive_import.import_file(USER, "doc1")

        assert result.status == "edited" and result.as_dict()["originalChanged"] is True
        assert _doc(doc_id)["bytes"] == "my edit"
        assert _doc(doc_id)["sourceRef"]["originalModifiedTime"] == "2026-12-07T15:10:00Z"

    async def test_use_drives_version_brings_it_in_and_follows_again(self, drive, ingested):
        doc_id = await self._edited(drive, ingested)

        result = await drive_import.import_file(USER, "doc1", use_drive_version=True)

        assert result.status == "updated" and result.doc_id == doc_id
        doc = _doc(doc_id)
        assert doc["bytes"] == "doc1:e1" and doc["sourceState"] == "current"

    async def test_losing_access_to_an_edited_copys_original_changes_nothing(self, drive, ingested):
        doc_id = await self._edited(drive, ingested)
        drive.unreadable.add("doc1")

        result = await drive_import.import_file(USER, "doc1")

        assert result.status == "edited" and _doc(doc_id)["sourceState"] == "edited"

    async def test_chat_turns_dont_check_edited_copies(self, drive, ingested, monkeypatch):
        doc_id = await self._edited(drive, ingested)
        doc = _doc(doc_id)
        fs.update_document("parsed_documents", doc_id, {"sourceRef": {**doc["sourceRef"], "checkedAt": 0}})
        calls = len(drive.calls)

        assert await drive_import.refresh_attached(UID, [doc_id]) == []
        assert len(drive.calls) == calls


class TestIngestKeepsTheLink:
    """ingest_document replaces the record; the Drive link must survive an edit."""

    def test_an_edit_of_a_drive_copy_marks_it_edited_and_keeps_its_link(self):
        from tools.documents.ingest import _carry_drive_link

        prior = {
            "source": "drive",
            "driveFileId": "doc1",
            "sourceRef": {"fileId": "doc1"},
            "sourceState": "current",
            "driveSave": {"fileId": "s1"},
        }
        doc = {"source": "generated"}

        _carry_drive_link(doc, prior, "2026-12-07T15:00:00+00:00")

        assert doc["source"] == "drive" and doc["sourceState"] == "edited" and doc["driveFileId"] == "doc1"
        assert doc["driveSave"] == {"fileId": "s1"} and doc["driveEditedAt"]

    def test_the_import_itself_writes_its_own_link(self):
        from tools.documents.ingest import _carry_drive_link

        doc = {"source": "drive"}
        _carry_drive_link(doc, {"source": "drive", "sourceState": "edited", "driveFileId": "doc1"}, "now")

        assert "sourceState" not in doc

    def test_a_saved_documents_link_survives_a_regeneration(self):
        from tools.documents.ingest import _carry_drive_link

        doc = {"source": "generated"}
        _carry_drive_link(doc, {"source": "generated", "driveSave": {"fileId": "s1"}}, "now")

        assert doc == {"source": "generated", "driveSave": {"fileId": "s1"}}
