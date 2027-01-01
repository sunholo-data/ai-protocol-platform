"""Legacy Word `.doc`: accepted, kept as the original, refused in plain words."""

from __future__ import annotations

from contextlib import ExitStack
from unittest.mock import AsyncMock, patch

import pytest

from tests.tool_tests.test_ingest import _ingest, _patches
from tools.documents import ailang_parse as ap

_RAW = 'AILANG Parse API error: API error: 422 {"code":"PARSE_FAILED","message":"%s"}.'


@pytest.mark.asyncio
async def test_the_original_doc_is_what_gets_stored():
    with ExitStack() as stack:
        mocks = [stack.enter_context(p) for p in _patches()]
        stack.enter_context(patch("tools.documents.ingest._prior_record", return_value={}))
        result = await _ingest(filename="Terms.DOC", file_bytes=b"old", content_type="application/octet-stream")

    assert result.original_filename == "Terms.DOC"
    _bucket, path, data, content_type, *_ = mocks[1].call_args.args
    assert path.endswith("/Terms.DOC") and data == b"old"
    assert content_type == "application/msword"
    assert mocks[3].call_args.args[2]["sourceFormat"] == "doc"


async def _parse(error: str, code: str = "api", name: str = "t.doc") -> ap.ParseOutcome:
    refused = ap.ParseOutcome(error=error, error_code=code)
    with (
        patch.object(ap, "_get_client", return_value=object()),
        patch.object(ap, "_parse_hosted", AsyncMock(return_value=refused)),
    ):
        outcome = await ap.parse_gcs_file(f"gs://bucket/{name}")
    assert outcome is not None and not outcome.ok
    return outcome


@pytest.mark.asyncio
async def test_a_password_protected_doc_says_what_to_do():
    outcome = await _parse(_RAW % "This .doc file is password-protected or encrypted")
    assert outcome.error == "This Word file is password-protected. Remove the password in Word and upload it again."
    assert outcome.error_code == "api"


@pytest.mark.asyncio
async def test_a_damaged_doc_says_what_to_do():
    outcome = await _parse(_RAW % "truncated")
    assert "save it as .docx" in (outcome.error or "") and "{" not in (outcome.error or "")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("error", "code", "name"),
    [("quota exceeded", "quota", "t.doc"), ("API error: 503", "api", "t.doc"), (_RAW % "bad zip", "api", "t.docx")],
)
async def test_other_failures_are_not_blamed_on_the_doc(error, code, name):
    assert (await _parse(error, code, name)).error == error


@pytest.mark.parametrize("mode", ["markdown", "blocks", "outline"])
@pytest.mark.parametrize(("fmt", "noted"), [("doc", True), ("docx", False)])
def test_the_assistant_is_told_the_format_is_older(mode, fmt, noted):
    from tools.documents import context

    record = {"userId": "u", "originalFilename": "Terms.doc", "sourceFormat": fmt, "parseStatus": "parsed"}
    record["blocks"] = [{"type": "text", "text": "Clause one"}]
    with (
        patch.object(context, "get_document", return_value=record),
        patch.object(context, "assert_document_readable"),
    ):
        text, _ = context.build_document_context("d1", caller_uid="u", mode=mode)
    assert ("older Word format (.doc)" in text) is noted
