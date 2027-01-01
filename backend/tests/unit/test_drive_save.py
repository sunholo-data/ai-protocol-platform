"""Save to Drive (docs/design/v6.46.0/google-drive-import.md, "Save to Drive").

Google (``google_tools.call_for_backend``) and the stored file are stood in;
Firestore is the in-memory client. All names and ids are made up.
"""

from __future__ import annotations

import base64
from types import SimpleNamespace
from typing import Any

import pytest

import db.firestore as fs
from db.firestore_inmemory import InMemoryFirestoreClient
from tools.documents import drive_import, drive_save

UID = "alice"
USER = SimpleNamespace(uid=UID, email="alice@example.com")
DOCX = drive_save.UPLOAD_MIME["docx"]


class FakeDrive:
    """Drive's write tools, as Google answers them (M0, 2026-12-07)."""

    def __init__(self) -> None:
        self.files: dict[str, dict[str, Any]] = {}
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.ask: set[str] = set()
        self.n = 0

    async def __call__(self, uid: str, server: str, tool: str, args: dict[str, Any], session_id: str = "") -> dict:
        assert server == "google-drive" and uid == UID
        self.calls.append((tool, args))
        if tool in self.ask:
            return {"status": "needs_approval", "approve_url": "https://app.example.com/approve/a", "approval_id": "a"}
        if tool == "create_file":
            self.n += 1
            google = not args.get("disableConversionToGoogleType")
            mime = (
                "application/vnd.google-apps.document"
                if google and args["contentMimeType"] == DOCX
                else args["contentMimeType"]
            )
            f = {
                "id": f"f{self.n}",
                "title": args["title"],
                "mimeType": mime,
                "parentId": args.get("parentId", "root1"),
            }
            f["viewUrl"] = f"https://docs.example.com/{f['id']}"
            f["revisions"] = 1
            self.files[f["id"]] = f
            return {"structuredContent": dict(f)}
        f = self.files.get(args.get("fileId", ""))
        if f is None:
            return {"isError": True, "content": [{"type": "text", "text": "File not found: 404"}]}
        if tool == "upload_file_revision":
            if f["mimeType"].startswith("application/vnd.google-apps."):
                return {
                    "isError": True,
                    "content": [
                        {"type": "text", "text": "Uploading a revision to a Google Native file type is not supported."}
                    ],
                }
            f["revisions"] += 1
            return {"structuredContent": dict(f)}
        if tool == "update_file":
            f.update({k: v for k, v in args.items() if k in ("title", "parentId")})
            return {"structuredContent": dict(f)}
        if tool == "trash_file":
            del self.files[f["id"]]
            return {"structuredContent": {"id": f["id"], "trashed": True}}
        raise AssertionError(tool)

    def tools(self) -> list[str]:
        return [t for t, _ in self.calls]


@pytest.fixture
def drive(monkeypatch) -> FakeDrive:
    monkeypatch.setattr(fs, "_client", InMemoryFirestoreClient())
    fake = FakeDrive()
    from tools.mcp import google_tools

    monkeypatch.setattr(google_tools, "call_for_backend", fake)
    monkeypatch.setattr(drive_import, "_my_google_email", lambda uid: "alice@example.com")

    async def read_bytes(doc):
        return str(doc.get("bytes", "report")).encode()

    monkeypatch.setattr(drive_save, "_read_bytes", read_bytes)
    return fake


def _doc(doc_id: str = "d1", **over: Any) -> str:
    fs.set_document(
        "parsed_documents",
        doc_id,
        {
            "userId": UID,
            "originalFilename": "Supplier review.docx",
            "sourceFormat": "docx",
            "sourceUrl": "gs://bucket/users/alice/docs/report.docx",
            "currentVersion": 0,
            **over,
        },
    )
    return doc_id


def _saved(doc_id: str = "d1") -> dict[str, Any]:
    return fs.get_document("parsed_documents", doc_id).get("driveSave") or {}


class TestFirstSave:
    async def test_a_report_saves_as_a_word_file_in_my_drive(self, drive):
        _doc()

        result = await drive_save.save_to_drive(USER, "d1")

        assert result.status == "saved" and result.view_url
        ((tool, args),) = drive.calls
        assert tool == "create_file" and args["disableConversionToGoogleType"] is True
        assert args["title"] == "Supplier review.docx" and "parentId" not in args
        assert base64.b64decode(args["base64Content"]) == b"report" and args["contentMimeType"] == DOCX
        assert _saved()["as"] == "file" and _saved()["savedVersion"] == 0

    async def test_as_a_google_doc_drops_the_extension(self, drive):
        _doc()

        await drive_save.save_to_drive(USER, "d1", as_google=True)

        args = drive.calls[0][1]
        assert args["disableConversionToGoogleType"] is False and args["title"] == "Supplier review"
        assert _saved()["as"] == "google"

    async def test_an_edited_drive_copy_goes_next_to_its_original_as_its_kind(self, drive):
        _doc(
            source="drive",
            sourceState="edited",
            driveFileId="orig",
            sourceRef={"mimeType": "application/vnd.google-apps.document", "parentId": "fin"},
            originalFilename="Q1 planning notes.docx",
        )

        await drive_save.save_to_drive(USER, "d1")

        args = drive.calls[0][1]
        assert args["parentId"] == "fin" and args["title"] == "Q1 planning notes (edited)"
        assert args["disableConversionToGoogleType"] is False
        assert all(a.get("fileId") != "orig" for _, a in drive.calls), "the original is never touched"

    async def test_too_big_is_refused_before_uploading(self, drive):
        _doc(bytes="x" * (drive_save.MAX_SAVE_BYTES + 1))

        result = await drive_save.save_to_drive(USER, "d1")

        assert result.status == "refused" and "9 MB" in result.message and drive.calls == []

    async def test_a_format_drive_cant_take_is_refused(self, drive):
        _doc(sourceFormat="eml", originalFilename="mail.eml")

        result = await drive_save.save_to_drive(USER, "d1")

        assert result.status == "refused" and drive.calls == []

    async def test_someone_elses_document_is_refused(self, drive):
        _doc(userId="bob")

        assert (await drive_save.save_to_drive(USER, "d1")).status == "refused"

    async def test_google_asking_first_waits_with_the_link(self, drive):
        _doc()
        drive.ask.add("create_file")

        result = await drive_save.save_to_drive(USER, "d1")

        assert result.status == "waiting" and result.approve_url.endswith("/approve/a") and not _saved()


class TestSavingAgain:
    async def test_a_word_file_gets_a_new_revision_of_the_same_file(self, drive):
        _doc()
        first = await drive_save.save_to_drive(USER, "d1")
        fs.update_document("parsed_documents", "d1", {"currentVersion": 2, "bytes": "revised"})

        again = await drive_save.save_to_drive(USER, "d1")

        assert again.status == "updated" and again.file_id == first.file_id
        assert drive.files[first.file_id]["revisions"] == 2 and _saved()["savedVersion"] == 2

    async def test_a_google_doc_makes_a_numbered_new_copy(self, drive):
        _doc()
        first = await drive_save.save_to_drive(USER, "d1", as_google=True)

        again = await drive_save.save_to_drive(USER, "d1")

        assert again.status == "saved" and again.file_id != first.file_id
        assert drive.files[again.file_id]["title"] == "Supplier review (2)"
        assert "upload_file_revision" not in drive.tools()

    async def test_a_saved_file_gone_from_drive_is_made_again(self, drive):
        _doc()
        first = await drive_save.save_to_drive(USER, "d1")
        del drive.files[first.file_id]

        again = await drive_save.save_to_drive(USER, "d1")

        assert again.status == "saved" and again.file_id != first.file_id


class TestMoveRenameBin:
    async def test_move_in_drive(self, drive):
        _doc()
        first = await drive_save.save_to_drive(USER, "d1")

        moved = await drive_save.move_in_drive(USER, "d1", "fin2027")

        assert moved.status == "moved" and drive.files[first.file_id]["parentId"] == "fin2027"
        assert _saved()["parentId"] == "fin2027"

    async def test_renaming_here_renames_the_saved_file(self, drive):
        _doc()
        first = await drive_save.save_to_drive(USER, "d1")

        renamed = await drive_save.rename_in_drive(USER, "d1", "Supplier review final.docx")

        assert renamed is not None and renamed.status == "renamed"
        assert drive.files[first.file_id]["title"] == "Supplier review final.docx"

    async def test_a_google_docs_name_has_no_extension(self, drive):
        _doc()
        first = await drive_save.save_to_drive(USER, "d1", as_google=True)

        await drive_save.rename_in_drive(USER, "d1", "Supplier review final.docx")

        assert drive.files[first.file_id]["title"] == "Supplier review final"

    async def test_renaming_a_document_never_saved_does_nothing_in_drive(self, drive):
        _doc()

        assert await drive_save.rename_in_drive(USER, "d1", "New.docx") is None
        assert drive.calls == []

    async def test_a_failed_rename_says_the_document_was_renamed_here(self, drive):
        _doc()
        first = await drive_save.save_to_drive(USER, "d1")
        del drive.files[first.file_id]

        result = await drive_save.rename_in_drive(USER, "d1", "New.docx")

        assert result is not None and result.status == "failed" and result.message.startswith("Renamed here")

    async def test_binning_the_drive_file_keeps_the_document(self, drive):
        _doc()
        first = await drive_save.save_to_drive(USER, "d1")

        result = await drive_save.trash_in_drive(USER, "d1")

        assert result.status == "trashed" and first.file_id not in drive.files
        assert fs.get_document("parsed_documents", "d1") is not None and not _saved()


class TestFolders:
    def test_my_drive_and_my_own_folders_only(self, drive):
        def cache(fid, title, parent="", owner=""):
            fs.set_document(
                drive_import.FOLDER_CACHE,
                drive_import._cache_id(UID, fid),
                {"uid": UID, "folderId": fid, "title": title, "parentId": parent, "owner": owner},
            )

        cache("root1", "My Drive", owner="alice@example.com")
        cache("fin", "Finance", "root1")
        cache("y27", "2027", "fin")
        cache("bobroot", "My Drive", owner="bob@example.org")
        cache("bobs", "Specs", "bobroot")

        folders = drive_save.folder_choices(UID)

        assert [f["label"] for f in folders] == ["My Drive", "My Drive / Finance", "My Drive / Finance / 2027"]
        assert folders[0]["id"] == "root" and folders[2]["path"] == ["Finance", "2027"]


class TestDocumentContext:
    def test_the_model_learns_where_a_document_was_saved(self):
        from tools.documents.context import _drive_lines

        lines = _drive_lines({"driveSave": {"fileId": "s1", "as": "file", "title": "Report.docx"}})

        assert "file_id s1" in lines[0] and "update_file" in lines[0]

    def test_and_that_an_edited_copy_no_longer_follows_drive(self):
        from tools.documents.context import _drive_lines

        (line,) = _drive_lines({"source": "drive", "driveFileId": "o1", "sourceState": "edited"})

        assert "no longer updates from Drive" in line


class TestRoutes:
    async def test_saving_someone_elses_document_is_forbidden(self, drive):
        from fastapi import HTTPException

        from tools.documents import drive_routes

        _doc(userId="bob")
        with pytest.raises(HTTPException) as err:
            await drive_routes.save_to_drive("d1", drive_routes._SaveRequest(), USER)
        assert err.value.status_code == 403 and drive.calls == []

    def test_the_dialog_gets_defaults_and_folders(self, drive):
        from tools.documents import drive_routes

        _doc()
        out = drive_routes.drive_save_options("d1", USER)

        assert out["defaults"]["title"] == "Supplier review.docx" and out["defaults"]["canGoogle"] is True
        assert out["folders"][0] == {"id": "root", "path": [], "label": "My Drive", "current": False}
