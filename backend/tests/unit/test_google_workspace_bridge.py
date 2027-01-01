"""Google Workspace writes: the tool bridge and the approval round-trip (v6.46.0 §3).

Google's MCP server answers a write it wants a person to approve with an
``InputRequiredResult``. These tests stand Google in with a stub of
``workspace_mcp.call_tool`` and check that:

* the model only ever learns "waiting for approval" plus a link;
* the approved result reaches the agent's repeat of the same call, once, in that chat;
* "always allow content from this person" is offered for reads only;
* approving re-sends the SAME tool and arguments with Google's state and ALLOW_ONCE;
* cancelling answers DENY_ONCE; nothing runs twice; Google's refusals read plainly;
* sharing-changing arguments never leave; a grant without the product is refused.
"""

from __future__ import annotations

import base64
import logging
import os
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from mcp.types import (
    CallToolResult,
    ElicitRequest,
    ElicitRequestFormParams,
    InputRequiredResult,
    TextContent,
)

import db.firestore as fs
from adk import approvals as core
from auth import User
from auth.approvals import Credential
from db.firestore_inmemory import InMemoryFirestoreClient
from integrations.google_oauth import file_choices, products, workspace_approvals, workspace_mcp
from integrations.google_oauth.broker import ConnectionState, _CachedToken, token_broker
from tools.mcp import google_tools

CAL_SCOPES = frozenset({products.CALENDAR_LIST_READONLY, products.CALENDAR_FREEBUSY, products.CALENDAR_EVENTS})
DRIVE_WRITE_SCOPES = frozenset({products.DRIVE_READONLY, products.DRIVE_FILE})
STATE = "opaque-google-state"


def _ask(
    message: str = "Allow the agent to invite **bob@outside.example**?",
    choices: tuple[str, ...] = ("ALLOW_ONCE", "DENY_ONCE", "ALLOW_TOOL_ALWAYS"),
) -> InputRequiredResult:
    schema = {
        "type": "object",
        "properties": {"approval_choice": {"type": "string", "enum": list(choices)}},
        "required": ["approval_choice"],
    }
    return InputRequiredResult(
        input_requests={
            "approval_choice": ElicitRequest(
                method="elicitation/create", params=ElicitRequestFormParams(message=message, requested_schema=schema)
            )
        },
        request_state=STATE,
    )


def _ok(text: str = "Event created: https://calendar.google.com/event?eid=x") -> CallToolResult:
    return CallToolResult(content=[TextContent(type="text", text=text)])


@pytest.fixture(autouse=True)
def env(monkeypatch):
    monkeypatch.setenv("GOOGLE_OAUTH_CLIENT_ID", "client")
    monkeypatch.setenv("GOOGLE_WORKSPACE_PRODUCTS", "drive_write,calendar")
    monkeypatch.setenv("APP_BASE_URL", "https://app.example.com")
    monkeypatch.setenv("GOOGLE_TOKEN_ENC_KEY", base64.b64encode(os.urandom(32)).decode())
    monkeypatch.delenv("GOOGLE_WRITE_APPROVAL", raising=False)
    monkeypatch.setattr(fs, "_client", InMemoryFirestoreClient())
    monkeypatch.setattr("auth._operator_domains", lambda: ["example.com"])
    token_broker._cache["alice"] = _CachedToken("token-alice", time.time() + 3600, CAL_SCOPES | DRIVE_WRITE_SCOPES)

    async def fresh(uid):
        cached = token_broker._cache.get(uid)
        return ConnectionState("connected", cached.scopes) if cached else ConnectionState("not_connected")

    monkeypatch.setattr(token_broker, "ensure_fresh", fresh)
    core.clear_registry()
    file_choices.reset_for_tests()
    workspace_approvals.register()
    yield
    token_broker.forget("alice")
    core.clear_registry()


@pytest.fixture
def google(monkeypatch) -> AsyncMock:
    call = AsyncMock()
    monkeypatch.setattr(workspace_mcp, "call_tool", call)
    return call


def _ctx(uid: str = "alice", session: str = "s-1") -> SimpleNamespace:
    return SimpleNamespace(user_id=uid, _invocation_context=SimpleNamespace(session=SimpleNamespace(id=session)))


async def _run(server: str, tool: str, args: dict, uid: str = "alice", session: str = "s-1"):
    return await google_tools.runner(server, tool)(args=args, tool_context=_ctx(uid, session))


ALICE = User(uid="alice", email="alice@example.com", auth_mode="tailnet", email_verified=True)
WEB = Credential(kind="session", id="web")


async def _decide(approval_id: str, decision: str = "approve", option: str | None = None):
    request = core.get(approval_id, "alice")
    return await core.decide(
        approval_id,
        digest=request.digest,
        decision=decision,
        user=ALICE,
        channel="web",
        credential=WEB,
        option=option,
    )


EVENT = {"summary": "Q4 review", "startTime": "2026-12-10T14:00:00", "endTime": "2026-12-10T15:00:00"}


class TestRunsStraightThrough:
    async def test_a_write_google_allows_runs_once_and_is_audited(self, google):
        google.return_value = _ok()

        result = await _run("google-calendar", "create_event", EVENT)

        google.assert_awaited_once_with(products.SERVER_URLS["google-calendar"], "token-alice", "create_event", EVENT)
        assert "Event created" in result["content"][0]["text"]
        (audit,) = fs.get_client().collection(workspace_approvals.ACTIONS_COLLECTION).stream()
        assert audit.to_dict()["tool"] == "create_event" and "summary" not in str(audit.to_dict()), "no content"

    async def test_a_read_returns_the_result_unchanged(self, google):
        google.return_value = _ok("3 events")

        result = await _run("google-calendar", "list_events", {})

        assert result["content"][0]["text"] == "3 events"


class TestGoogleAsks:
    async def test_the_model_learns_only_that_it_waits_with_a_link(self, google):
        google.return_value = _ask()
        args = {**EVENT, "attendees": [{"email": "bob@outside.example"}]}

        result = await _run("google-calendar", "create_event", args)

        assert result["status"] == "needs_approval"
        assert result["approve_url"] == f"https://app.example.com/approve/{result['approval_id']}"
        assert STATE not in str(result) and "same arguments ONCE" in result["message"]
        request = core.get(result["approval_id"], "alice")
        assert request.risk == "high", "a guest outside the organisation"
        assert "bob@outside.example (outside your organisation)" in request.review
        assert "> Allow the agent to invite" in request.review, "Google's own words are quoted"
        assert STATE not in request.review

    async def test_approving_resends_the_same_call_with_googles_state(self, google):
        google.return_value = _ask()
        asked = await _run("google-calendar", "create_event", EVENT)
        google.reset_mock()
        google.return_value = _ok()

        receipt = await _decide(asked["approval_id"])

        assert receipt.state == "completed"
        _url, _token, tool, args = google.await_args.args
        assert (tool, args) == ("create_event", EVENT)
        assert google.await_args.kwargs["request_state"] == STATE
        answer = google.await_args.kwargs["input_responses"]["approval_choice"]
        assert (answer.action, answer.content) == ("accept", {"approval_choice": "ALLOW_ONCE"})

    async def test_it_runs_once(self, google):
        google.return_value = _ask()
        asked = await _run("google-calendar", "create_event", EVENT)
        google.return_value = _ok()
        await _decide(asked["approval_id"])

        with pytest.raises(core.ApprovalError) as refused:
            await _decide(asked["approval_id"])

        assert refused.value.status == 410

    async def test_cancelling_tells_google_deny_once(self, google):
        google.return_value = _ask()
        asked = await _run("google-calendar", "create_event", EVENT)
        google.reset_mock()
        google.return_value = _ok()

        receipt = await _decide(asked["approval_id"], "cancel")

        assert receipt.state == "cancelled"
        answer = google.await_args.kwargs["input_responses"]["approval_choice"]
        assert answer.content == {"approval_choice": "DENY_ONCE"}

    async def test_a_refusal_from_google_reads_plainly(self, google):
        google.return_value = _ask()
        asked = await _run("google-drive", "create_file", {"title": "Notes"})
        google.return_value = CallToolResult(content=[TextContent(type="text", text="AdminPolicyBlock")], is_error=True)

        receipt = await _decide(asked["approval_id"])

        assert (receipt.state, receipt.message) == ("failed", "Your Workspace admin blocks this for agents.")

    async def test_google_asking_again_after_approval_fails_closed(self, google):
        google.return_value = _ask()
        asked = await _run("google-drive", "trash_file", {"fileId": "f1"})

        receipt = await _decide(asked["approval_id"])

        assert receipt.state == "failed"
        assert core.get(asked["approval_id"], "alice").risk == "high", "trash is always high risk"

    async def test_an_expired_request_is_refused_before_google_is_called(self, google, monkeypatch):
        monkeypatch.setenv(workspace_approvals.TTL_ENV, "0")
        google.return_value = _ask()
        asked = await _run("google-drive", "create_file", {"title": "Notes"})
        google.reset_mock()

        with pytest.raises(core.ApprovalError) as refused:
            await _decide(asked["approval_id"])

        assert refused.value.status == 410
        google.assert_not_awaited()

    async def test_a_question_without_an_allow_once_choice_is_never_put_to_the_person(self, google):
        asked = _ask()
        asked.input_requests["approval_choice"].params.requested_schema["properties"]["approval_choice"]["enum"] = [
            "ALLOW_TOOL_ALWAYS"
        ]
        google.return_value = asked

        result = await _run("google-drive", "create_file", {"title": "Notes"})

        assert "error" in result and "Nothing was changed" in result["error"]


READ_ASK = "This agent wants to read content from an external user (**carol@outside.example**). Allow?"
OWNER_CHOICES = ("ALLOW_ONCE", "ALLOW_OWNER_ALWAYS", "ALLOW_TOOL_ALWAYS", "DENY_ONCE")


class TestTheApprovedResultReachesTheChat:
    async def test_the_agents_repeat_call_gets_the_result_without_google_asking_again(self, google):
        google.return_value = _ask(READ_ASK, OWNER_CHOICES)
        asked = await _run("google-calendar", "list_calendars", {})
        google.return_value = _ok("Primary; Team; Carol's calendar")
        receipt = await _decide(asked["approval_id"])
        assert receipt.state == "completed" and "Carol" not in receipt.message, "the data goes to the agent"
        google.reset_mock()

        again = await _run("google-calendar", "list_calendars", {})

        google.assert_not_awaited()
        assert again["content"][0]["text"] == "Primary; Team; Carol's calendar"

    async def test_it_is_handed_out_once(self, google):
        google.return_value = _ask(READ_ASK, OWNER_CHOICES)
        asked = await _run("google-calendar", "list_calendars", {})
        google.return_value = _ok("calendars")
        await _decide(asked["approval_id"])
        await _run("google-calendar", "list_calendars", {})
        google.reset_mock()
        google.return_value = _ok("fresh")

        third = await _run("google-calendar", "list_calendars", {})

        google.assert_awaited_once()
        assert third["content"][0]["text"] == "fresh"

    async def test_an_approved_write_is_not_sent_twice(self, google):
        google.return_value = _ask()
        asked = await _run("google-calendar", "create_event", EVENT)
        google.return_value = _ok()
        await _decide(asked["approval_id"])
        google.reset_mock()

        again = await _run("google-calendar", "create_event", EVENT)

        google.assert_not_awaited()
        assert "Event created" in again["content"][0]["text"]

    async def test_only_the_same_call_in_the_same_chat_gets_it(self, google):
        google.return_value = _ask(READ_ASK, OWNER_CHOICES)
        asked = await _run("google-calendar", "list_events", {"calendarId": "a"})
        google.return_value = _ok("approved answer")
        await _decide(asked["approval_id"])
        google.return_value = _ok("fresh")

        other_args = await _run("google-calendar", "list_events", {"calendarId": "b"})
        other_chat = await _run("google-calendar", "list_events", {"calendarId": "a"}, session="s-2")

        assert other_args["content"][0]["text"] == "fresh"
        assert other_chat["content"][0]["text"] == "fresh"

    async def test_it_is_stored_encrypted_and_expires(self, google, monkeypatch):
        google.return_value = _ask(READ_ASK, OWNER_CHOICES)
        asked = await _run("google-calendar", "list_calendars", {})
        google.return_value = _ok("secret calendar names")
        await _decide(asked["approval_id"])
        (row,) = fs.get_client().collection(workspace_approvals.COLLECTION).stream()
        assert "secret calendar names" not in str(row.to_dict())
        later_now = time.time() + 10_000
        monkeypatch.setattr(workspace_approvals.time, "time", lambda: later_now)
        google.return_value = _ok("fresh")

        later = await _run("google-calendar", "list_calendars", {})

        assert later["content"][0]["text"] == "fresh"

    async def test_disconnect_forgets_every_approval(self, google):
        google.return_value = _ask(READ_ASK, OWNER_CHOICES)
        asked = await _run("google-calendar", "list_calendars", {})
        google.return_value = _ok("calendars")
        await _decide(asked["approval_id"])

        assert workspace_approvals.forget_user("alice") == 1
        assert list(fs.get_client().collection(workspace_approvals.COLLECTION).stream()) == []


class TestAlwaysAllowThisPerson:
    async def test_offered_for_a_read_and_sent_as_googles_owner_choice(self, google):
        google.return_value = _ask(READ_ASK, OWNER_CHOICES)
        asked = await _run("google-calendar", "list_calendars", {})
        request = core.get(asked["approval_id"], "alice")
        assert [o["key"] for o in request.options] == [workspace_approvals.OWNER_ALWAYS]
        google.reset_mock()
        google.return_value = _ok("calendars")

        receipt = await _decide(asked["approval_id"], option=workspace_approvals.OWNER_ALWAYS)

        answer = google.await_args.kwargs["input_responses"]["approval_choice"]
        assert answer.content == {"approval_choice": "ALLOW_OWNER_ALWAYS"}
        assert "won't ask again" in receipt.message

    async def test_never_offered_for_a_write(self, google):
        google.return_value = _ask(choices=OWNER_CHOICES)
        asked = await _run("google-calendar", "create_event", EVENT)
        assert core.get(asked["approval_id"], "alice").options == ()

        with pytest.raises(core.ApprovalError) as refused:
            await _decide(asked["approval_id"], option=workspace_approvals.OWNER_ALWAYS)

        assert refused.value.status == 422
        google.assert_awaited_once()  # only the first ask; nothing was approved

    async def test_a_read_review_says_it_only_reads_and_lists_nothing_when_nothing_is_sent(self, google):
        google.return_value = _ask(READ_ASK, OWNER_CHOICES)
        asked = await _run("google-calendar", "list_calendars", {})

        review = core.get(asked["approval_id"], "alice").review

        assert "What will be sent" not in review
        assert "This only reads" in review


class TestRefusedBeforeGoogle:
    async def test_sharing_arguments_never_leave(self, google):
        result = await _run("google-drive", "update_file", {"fileId": "f1", "writersCanShare": True})

        google.assert_not_awaited()
        assert "writersCanShare" in result["error"]

    async def test_not_connected_answers_connect_first(self, google):
        result = await _run("google-calendar", "list_events", {}, uid="bob")

        google.assert_not_awaited()
        assert "](/settings)" in result["error"]

    async def test_a_grant_without_the_product_is_refused(self, google):
        token_broker._cache["alice"] = _CachedToken(
            "token-alice", time.time() + 3600, frozenset({products.DRIVE_READONLY})
        )

        result = await _run("google-calendar", "create_event", EVENT)

        google.assert_not_awaited()
        assert "Google Calendar" in result["error"]


class TestApproveEveryWrite:
    async def test_always_mode_prepares_before_calling_google(self, google, monkeypatch):
        monkeypatch.setenv("GOOGLE_WRITE_APPROVAL", "always")

        asked = await _run("google-drive", "create_file", {"title": "Notes", "textContent": "hello"})

        google.assert_not_awaited()
        assert asked["status"] == "needs_approval"
        assert "5 characters of content" in core.get(asked["approval_id"], "alice").review

    async def test_if_google_asks_too_a_second_request_carries_its_words(self, google, monkeypatch):
        monkeypatch.setenv("GOOGLE_WRITE_APPROVAL", "always")
        asked = await _run("google-drive", "create_file", {"title": "Notes"})
        google.return_value = _ask("Save into a shared folder?")

        receipt = await _decide(asked["approval_id"])

        assert receipt.state == "needs_approval"
        follow_up = core.get(receipt.details["approval_id"], "alice")
        assert "> Save into a shared folder?" in follow_up.review

    async def test_reads_are_never_held(self, google, monkeypatch):
        monkeypatch.setenv("GOOGLE_WRITE_APPROVAL", "always")
        google.return_value = _ok("3 events")

        assert (await _run("google-calendar", "list_events", {}))["content"][0]["text"] == "3 events"


SHEET = "1AbCdEfGhIjKlMnOpQrStUvWxYz0123456789"


@pytest.fixture
def sheets(monkeypatch):
    monkeypatch.setenv("GOOGLE_WORKSPACE_PRODUCTS", "drive_write,calendar,sheets")
    token_broker._cache["alice"] = _CachedToken(
        "token-alice", time.time() + 3600, CAL_SCOPES | DRIVE_WRITE_SCOPES | {products.SPREADSHEETS}
    )


class TestSheets:
    async def test_a_cell_write_google_allows_runs_and_is_audited_with_its_range(self, google, sheets):
        google.return_value = _ok('{"updatedRange": "Log!B2:C3"}')
        args = {"spreadsheetId": SHEET, "range": "Log!B2", "values": [["a", 1], ["b", 2]]}

        await _run("google-sheets", "update_values", args)

        google.assert_awaited_once()
        rows = fs._client.collection(workspace_approvals.ACTIONS_COLLECTION).stream()
        targets = [r.to_dict()["target"] for r in rows]
        assert targets == [{"spreadsheetId": SHEET, "range": "Log!B2"}]

    async def test_the_approval_card_shows_the_cells_not_raw_json(self, google, sheets):
        google.return_value = _ask("Allow the agent to edit **Team tracker**?")
        values = [["Date", "Owner"], ["2026-12-10", "Bob"]] + [[str(i), "x"] for i in range(6)]

        asked = await _run(
            "google-sheets", "append_values", {"spreadsheetId": SHEET, "range": "Log!A1", "values": values}
        )

        request = core.get(asked["approval_id"], "alice")
        assert request.title == "Add 8 rows to a spreadsheet" and request.risk == "routine"
        assert "- values: 8 rows by 2 columns" in request.review
        assert "  Date | Owner" in request.review and "… and 3 more rows" in request.review

    async def test_deleting_a_tab_is_high_risk(self, google, sheets):
        google.return_value = _ask()
        args = {"spreadsheetId": SHEET, "requests": [{"deleteSheet": {"sheetId": 7}}]}

        asked = await _run("google-sheets", "update_spreadsheet", args)

        request = core.get(asked["approval_id"], "alice")
        assert request.risk == "high" and request.title == "Delete part of a spreadsheet"
        assert "- changes: deleteSheet" in request.review

    async def test_changing_who_may_edit_never_leaves(self, google, sheets):
        args = {"spreadsheetId": SHEET, "requests": [{"repeatCell": {}}, {"addProtectedRange": {"protectedRange": {}}}]}

        result = await _run("google-sheets", "update_spreadsheet", args)

        google.assert_not_awaited()
        assert "addProtectedRange" in result["error"] and "who can edit" in result["error"]

    async def test_without_the_spreadsheets_grant_it_asks_to_reconnect(self, google, sheets):
        token_broker._cache["alice"] = _CachedToken("token-alice", time.time() + 3600, CAL_SCOPES)

        result = await _run("google-sheets", "get_values", {"spreadsheetId": SHEET, "range": "A1:B2"})

        google.assert_not_awaited()
        assert "Google Sheets" in result["error"]


FILE_CHOICES = ("ALLOW_ONCE", "ALLOW_RESOURCE_ALWAYS", "ALLOW_TOOL_ALWAYS", "DENY_ONCE")
SHEET_ASK = 'You are about to update values in the spreadsheet **"Team tracker"**.  **Range:** `Log!B2`'
CELL = {"spreadsheetId": SHEET, "range": "Log!B2", "values": [["done"]]}


class TestAlwaysAllowThisFile:
    """docs/design/v6.46.0/google-per-file-approvals.md"""

    async def test_offered_on_a_write_and_sent_as_googles_resource_choice(self, google, sheets):
        google.return_value = _ask(SHEET_ASK, FILE_CHOICES)
        asked = await _run("google-sheets", "update_values", CELL)
        request = core.get(asked["approval_id"], "alice")
        assert [o["key"] for o in request.options] == [workspace_approvals.FILE_ALWAYS]
        assert "this file (90 days)" in request.options[0]["label"]
        google.reset_mock()
        google.return_value = _ok('{"updatedRange": "Log!B2"}')

        receipt = await _decide(asked["approval_id"], option=workspace_approvals.FILE_ALWAYS)

        answer = google.await_args.kwargs["input_responses"]["approval_choice"]
        assert answer.content == {"approval_choice": "ALLOW_RESOURCE_ALWAYS"}
        assert receipt.state == "completed" and "Settings → Google" in receipt.message
        (row,) = file_choices.list_for("alice")
        assert row["fileId"] == SHEET and row["title"] == "Team tracker" and row["state"] == "allowed"
        assert row["allowedUntil"] - row["decidedAt"] == file_choices.ALLOW_SECONDS

    async def test_never_tool_wide(self, google, sheets):
        google.return_value = _ask(SHEET_ASK, FILE_CHOICES)
        asked = await _run("google-sheets", "update_values", CELL)

        keys = [o["key"] for o in core.get(asked["approval_id"], "alice").options]

        assert all("tool" not in k for k in keys)

    async def test_not_offered_when_google_didnt(self, google, sheets):
        google.return_value = _ask(SHEET_ASK, ("ALLOW_ONCE", "ALLOW_TOOL_ALWAYS", "DENY_ONCE"))
        asked = await _run("google-sheets", "update_values", CELL)
        assert core.get(asked["approval_id"], "alice").options == ()

        with pytest.raises(core.ApprovalError):
            await _decide(asked["approval_id"], option=workspace_approvals.FILE_ALWAYS)

    async def test_not_offered_on_a_high_risk_request(self, google, sheets):
        google.return_value = _ask(SHEET_ASK, FILE_CHOICES)
        args = {"spreadsheetId": SHEET, "requests": [{"deleteSheet": {"sheetId": 3}}]}

        asked = await _run("google-sheets", "update_spreadsheet", args)

        request = core.get(asked["approval_id"], "alice")
        assert request.risk == "high" and request.options == ()

    async def test_not_offered_when_the_call_names_no_file(self, google):
        google.return_value = _ask(choices=FILE_CHOICES)
        asked = await _run("google-calendar", "create_event", EVENT)
        assert core.get(asked["approval_id"], "alice").options == ()

    async def test_offered_with_owner_always_on_a_read(self, google, sheets):
        google.return_value = _ask(READ_ASK, ("ALLOW_ONCE", "ALLOW_RESOURCE_ALWAYS", "ALLOW_OWNER_ALWAYS", "DENY_ONCE"))
        asked = await _run("google-sheets", "get_spreadsheet", {"spreadsheetId": SHEET})
        keys = [o["key"] for o in core.get(asked["approval_id"], "alice").options]
        assert keys == [workspace_approvals.FILE_ALWAYS, workspace_approvals.OWNER_ALWAYS]


class TestBlockedFiles:
    async def _allow(self, google) -> None:
        google.return_value = _ask(SHEET_ASK, FILE_CHOICES)
        asked = await _run("google-sheets", "update_values", CELL)
        google.return_value = _ok("{}")
        await _decide(asked["approval_id"], option=workspace_approvals.FILE_ALWAYS)
        google.reset_mock()

    async def test_a_blocked_file_is_refused_before_google_even_if_google_would_allow(self, google, sheets):
        await self._allow(google)
        assert file_choices.set_blocked("alice", SHEET, True)["state"] == "blocked"

        result = await _run("google-sheets", "update_values", CELL)

        google.assert_not_awaited()
        assert "“Team tracker”" in result["error"] and "Settings → Google" in result["error"]

    async def test_unblocking_lets_it_through_and_shows_the_allow_again(self, google, sheets):
        await self._allow(google)
        file_choices.set_blocked("alice", SHEET, True)
        assert file_choices.set_blocked("alice", SHEET, False)["state"] == "allowed"
        google.return_value = _ok("{}")

        await _run("google-sheets", "update_values", {**CELL, "range": "Log!C2"})

        google.assert_awaited_once()

    async def test_a_pending_approval_on_a_file_blocked_since_is_not_sent(self, google, sheets):
        await self._allow(google)
        google.return_value = _ask(SHEET_ASK, FILE_CHOICES)
        asked = await _run("google-sheets", "append_values", {**CELL, "range": "Log!A1"})
        file_choices.set_blocked("alice", SHEET, True)
        google.reset_mock()

        receipt = await _decide(asked["approval_id"])

        google.assert_not_awaited()
        assert receipt.state == "failed" and "blocked" in receipt.message

    async def test_only_listed_files_can_be_blocked_and_only_by_their_owner(self, google, sheets):
        await self._allow(google)
        assert file_choices.set_blocked("alice", "some-other-file", True) is None
        assert file_choices.set_blocked("bob", SHEET, True) is None
        assert file_choices.list_for("bob") == []

    async def test_disconnect_forgets_allows_but_keeps_blocks(self, google, sheets):
        await self._allow(google)
        google.return_value = _ask('Edit **"Budget"**?', FILE_CHOICES)
        asked = await _run("google-sheets", "update_values", {**CELL, "spreadsheetId": "budget-id"})
        google.return_value = _ok("{}")
        await _decide(asked["approval_id"], option=workspace_approvals.FILE_ALWAYS)
        file_choices.set_blocked("alice", "budget-id", True)

        assert file_choices.forget_user("alice") == 1

        assert [(r["fileId"], r["state"]) for r in file_choices.list_for("alice")] == [("budget-id", "blocked")]

    def test_the_title_comes_from_googles_prompt(self):
        assert file_choices.title_from(SHEET_ASK) == "Team tracker"
        assert file_choices.title_from("Allow this?") == ""

    def test_file_ids_reads_drive_and_sheets_arguments(self):
        assert file_choices.file_ids({"fileId": "a", "spreadsheetId": "b", "range": "A1"}) == ["a", "b"]
        assert file_choices.file_ids({"summary": "x"}) == []


CELL_BATCH = {
    "spreadsheetId": SHEET,
    "requests": [
        *[
            {
                "updateCells": {
                    "rows": [{"values": [{"userEnteredValue": {"stringValue": f"v{i}"}}]}],
                    "fields": "userEnteredValue",
                    "range": {
                        "sheetId": 7,
                        "startRowIndex": 28 + i,
                        "endRowIndex": 29 + i,
                        "startColumnIndex": 2,
                        "endColumnIndex": 3,
                    },
                }
            }
            for i in range(7)
        ],
        {"appendCells": {"sheetId": 7, "rows": [{"values": []}, {"values": []}], "fields": "userEnteredValue"}},
        {"copyPaste": {"source": {}, "destination": {}, "pasteType": "PASTE_FORMAT"}},
    ],
}


class TestCellBatches:
    """The register sync sends one update_spreadsheet batch of cell changes; its card must read plainly."""

    async def test_title_counts_cells_and_rows(self, google, sheets):
        google.return_value = _ask(SHEET_ASK, FILE_CHOICES)
        asked = await _run("google-sheets", "update_spreadsheet", CELL_BATCH)
        request = core.get(asked["approval_id"], "alice")
        assert request.title == "Change 7 cells and add 2 rows in a spreadsheet"
        assert request.risk == "routine"

    async def test_review_counts_kinds_and_shows_the_first_cells(self, google, sheets):
        google.return_value = _ask(SHEET_ASK, FILE_CHOICES)
        asked = await _run("google-sheets", "update_spreadsheet", CELL_BATCH)
        review = core.get(asked["approval_id"], "alice").review
        assert "- changes: updateCells (7), appendCells, copyPaste" in review
        assert "  C29 (tab 7): v0" in review and "  C33 (tab 7): v4" in review
        assert "… and 2 more cell changes" in review and "v5" not in review


class TestEveryCallIsLogged:
    """One ``google_tool:`` line per call, outcome and argument names only (6 Dec: a Gmail failure left no trace)."""

    @staticmethod
    def _lines(caplog) -> list[logging.LogRecord]:
        return [r for r in caplog.records if r.getMessage().startswith("google_tool:")]

    async def test_a_good_call_logs_ok_without_argument_values(self, google, caplog):
        google.return_value = _ok()
        caplog.set_level(logging.INFO, logger="tools.mcp.google_tools")

        await _run("google-calendar", "create_event", EVENT)

        (line,) = self._lines(caplog)
        text = line.getMessage()
        assert line.levelno == logging.INFO
        assert "google-calendar.create_event outcome=ok" in text and "session=s-1" in text
        assert "args=endTime,startTime,summary" in text
        assert "Q4 review" not in text, "argument values never reach the log"

    async def test_an_error_from_google_logs_a_warning_with_its_message(self, google, caplog):
        google.return_value = CallToolResult(
            content=[TextContent(type="text", text="Requested entity was not found.")], isError=True
        )
        caplog.set_level(logging.INFO, logger="tools.mcp.google_tools")

        await _run("google-calendar", "list_events", {"calendarId": "x"})

        (line,) = self._lines(caplog)
        assert line.levelno == logging.WARNING
        assert "outcome=google_error" in line.getMessage() and "Requested entity was not found." in line.getMessage()

    async def test_a_refusal_logs_why(self, google, caplog):
        caplog.set_level(logging.INFO, logger="tools.mcp.google_tools")
        token_broker.forget("alice")

        await _run("google-calendar", "list_events", {})

        (line,) = self._lines(caplog)
        assert "outcome=not_connected" in line.getMessage() and "Not connected to Google" in line.getMessage()
        google.assert_not_awaited()

    async def test_google_not_answering_logs_the_exception(self, google, caplog):
        google.side_effect = TimeoutError("read timed out")
        caplog.set_level(logging.INFO, logger="tools.mcp.google_tools")

        result = await _run("google-calendar", "list_events", {})

        (line,) = self._lines(caplog)
        assert "didn't answer" in result["error"]
        assert line.levelno == logging.WARNING and "outcome=unreachable" in line.getMessage()
        assert "TimeoutError" in line.getMessage()

    async def test_a_waiting_approval_is_logged(self, google, caplog):
        google.return_value = _ask()
        caplog.set_level(logging.INFO, logger="tools.mcp.google_tools")

        await _run("google-calendar", "create_event", EVENT)

        (line,) = self._lines(caplog)
        assert "outcome=approval" in line.getMessage() and line.levelno == logging.INFO


class TestBackendOnlyTools:
    """Drive's download tool is for the platform's imports; a model's call can't use it."""

    async def test_a_models_call_is_refused(self, google):
        result = await _run("google-drive", "download_file_content", {"fileId": "f1"})

        assert "doesn't include" in result["error"]
        google.assert_not_awaited()

    async def test_the_platform_can_call_it_through_the_same_checks(self, google):
        google.return_value = _ok("payload")

        result = await google_tools.call_for_backend(
            "alice", "google-drive", "download_file_content", {"fileId": "f1"}, "drive-import:f1"
        )

        google.assert_awaited_once()
        assert result["content"][0]["text"] == "payload"

    async def test_a_blocked_file_is_refused_for_the_platform_too(self, google, sheets):
        await TestBlockedFiles()._allow(google)
        file_choices.set_blocked("alice", SHEET, True)

        result = await google_tools.call_for_backend(
            "alice", "google-drive", "download_file_content", {"fileId": SHEET}, "drive-import:x"
        )

        google.assert_not_awaited()
        assert "Settings → Google" in result["error"]
