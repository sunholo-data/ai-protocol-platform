"""The Google workbench tabs (adk/a2ui_google_render.py): Calendar, Gmail, Drive.

What matters:
* only Google's per-user servers draw, each on its own product tab, and a
  same-named tool on another server (GitHub's search) never draws here;
* the agenda groups by day with times, video link, guests and your answer;
* a thread reads cleanly: quoted history trimmed, senders by name;
* files show type, owner and last change, and a saved file says so;
* nothing from Google can inject markdown or links; only http(s) links;
* "waiting for approval" and errors draw nothing.

Payloads follow the output schemas Google's MCP servers publish, with example data.
"""

from __future__ import annotations

from types import SimpleNamespace

from adk import a2ui_google_render as g
from adk.a2ui_result_render import render_for_emit
from adk.callbacks import A2UI_TOOL_ARGS_STATE_KEY

CAL = {"kind": "google_workspace", "server_id": "google-calendar"}
GMAIL = {"kind": "google_workspace", "server_id": "google-gmail"}
DRIVE = {"kind": "google_workspace", "server_id": "google-drive"}


def _mcp(payload) -> dict:
    return {"content": [{"type": "text", "text": "ok"}], "structuredContent": payload, "isError": False}


def _ctx(config) -> SimpleNamespace:
    return SimpleNamespace(state={"temp:a2ui_mcp_render": config}, invocation_id="inv-1")


def _render(ctx, tool: str, args: dict, payload, *, wrap=_mcp):
    ctx.state[g.TOOL_NAME_KEY] = tool
    ctx.state[A2UI_TOOL_ARGS_STATE_KEY] = args
    return render_for_emit(tool, wrap(payload), ctx, offload=True)


def _texts(rendered) -> list[str]:
    components = rendered.messages[1]["updateComponents"]["components"]
    return [c["text"] for c in components if c["component"] == "Text"]


def _all(rendered) -> str:
    return "\n".join(_texts(rendered))


def _event(summary: str, start: str, end: str, **extra) -> dict:
    return {
        "id": summary.lower().replace(" ", "-"),
        "summary": summary,
        "start": {"dateTime": start},
        "end": {"dateTime": end},
        "htmlLink": f"https://calendar.google.com/event?eid={summary.replace(' ', '')}",
        **extra,
    }


WEEK = {
    "summary": "alice@example.com",
    "timeZone": "Europe/Copenhagen",
    "events": [
        _event(
            "Q4 review",
            "2026-12-10T14:00:00+01:00",
            "2026-12-10T15:00:00+01:00",
            conferenceUrl="https://meet.google.com/abc-defg-hij",
            location="Room 2",
            attendees=[
                {"email": "alice@example.com", "self": True, "responseStatus": "accepted"},
                {"email": "bob@example.com", "displayName": "Bob", "responseStatus": "accepted"},
                {"email": "carol@example.org", "responseStatus": "needsAction"},
            ],
            organizer={"email": "bob@example.com", "displayName": "Bob"},
        ),
        _event("Standup", "2026-12-10T09:00:00+01:00", "2026-12-10T09:15:00+01:00"),
        {
            "id": "holiday",
            "summary": "Christmas lunch",
            "start": {"date": "2026-12-11"},
            "end": {"date": "2026-12-12"},
        },
    ],
}


class TestCalendar:
    def test_the_agenda_groups_by_day_in_time_order_with_the_details_that_matter(self):
        rendered = _render(
            _ctx(CAL),
            "list_events",
            {"timeMin": "2026-12-10T00:00:00+01:00", "timeMax": "2026-12-12T00:00:00+01:00"},
            WEEK,
        )

        assert rendered.surface_id == "google-calendar"
        assert rendered.artifact["title"] == "Calendar"
        texts = _texts(rendered)
        day = texts.index("### Thursday 10 December")
        assert texts[day + 1].startswith("**09:00\u201309:15** [Standup]")
        q4 = texts[day + 2]
        assert "**14:00\u201315:00** [Q4 review](https://calendar.google.com/event?eid=Q4review)" in q4
        assert "[Join video call](https://meet.google.com/abc-defg-hij)" in q4
        assert "2 guests, 1 going" in q4 and "Organised by Bob" in q4 and "Room 2" in q4
        assert "### Friday 11 December" in texts
        assert any(t.startswith("**All day** Christmas lunch") for t in texts)
        assert "3 events" in _all(rendered) and "10 Dec \u2013 11 Dec 2026" in _all(rendered)

    def test_calendars_viewed_for_the_same_days_build_one_agenda(self):
        ctx = _ctx(CAL)
        window = {"timeMin": "2026-12-10T00:00:00+01:00", "timeMax": "2026-12-11T00:00:00+01:00"}
        shared = _event("Partner sync", "2026-12-10T11:00:00+01:00", "2026-12-10T11:30:00+01:00")
        _render(ctx, "list_calendars", {}, {"calendars": [{"id": "work@example.com", "summary": "Work"}]})
        _render(
            ctx,
            "list_events",
            {**window, "calendarId": "work@example.com"},
            {"summary": "work@example.com", "events": [WEEK["events"][1], shared]},
        )

        rendered = _render(
            ctx,
            "list_events",
            {**window, "calendarId": "side@example.org"},
            {"summary": "Side project", "events": [WEEK["events"][0], shared]},
        )

        texts = _texts(rendered)
        day = texts.index("### Thursday 10 December")
        standup, sync, q4 = texts[day + 1 : day + 4]
        assert standup.startswith("**09:00\u201309:15** [Standup]") and "\u25cf Work" in standup
        assert "Partner sync" in sync and "\u25cf Work" in sync and "\u25c6 Side project" in sync, "shown once"
        assert sum("Partner sync" in t for t in texts) == 1
        assert "Q4 review" in q4 and "\u25c6 Side project" in q4
        assert "\u25cf Work, \u25c6 Side project" in _all(rendered) and "3 events" in _all(rendered)

    def test_looking_again_at_one_calendar_replaces_only_its_events(self):
        ctx = _ctx(CAL)
        window = {"timeMin": "2026-12-10T00:00:00+01:00", "timeMax": "2026-12-11T00:00:00+01:00"}
        _render(ctx, "list_events", {**window, "calendarId": "a"}, {"summary": "A", "events": [WEEK["events"][1]]})
        _render(ctx, "list_events", {**window, "calendarId": "b"}, {"summary": "B", "events": [WEEK["events"][0]]})

        rendered = _render(ctx, "list_events", {**window, "calendarId": "a"}, {"summary": "A", "events": []})

        text = _all(rendered)
        assert "Standup" not in text and "Q4 review" in text

    def test_other_dates_start_a_new_agenda(self):
        ctx = _ctx(CAL)
        _render(
            ctx,
            "list_events",
            {"timeMin": "2026-12-10T00:00:00+01:00", "timeMax": "2026-12-11T00:00:00+01:00", "calendarId": "a"},
            {"summary": "A", "events": [WEEK["events"][1]]},
        )

        rendered = _render(
            ctx,
            "list_events",
            {"timeMin": "2027-01-05T00:00:00+01:00", "timeMax": "2027-01-06T00:00:00+01:00", "calendarId": "b"},
            {"summary": "B", "events": []},
        )

        assert "Standup" not in "\n".join(t for t in _texts(rendered) if "Earlier" not in t and not t.startswith("["))

    def test_your_own_answer_shows_on_someone_elses_invitation(self):
        invite = _event(
            "Board",
            "2026-12-10T10:00:00+01:00",
            "2026-12-10T11:00:00+01:00",
            attendees=[{"email": "alice@example.com", "self": True, "responseStatus": "tentative"}],
        )

        rendered = _render(_ctx(CAL), "list_events", {}, {"events": [invite]})

        assert "You: Maybe" in _all(rendered)

    def test_an_event_that_was_added_says_so_and_lists_its_guests(self):
        event = _event(
            "Planning",
            "2026-12-15T13:00:00+01:00",
            "2026-12-15T14:00:00+01:00",
            attendees=[{"email": "dan@example.org", "displayName": "Dan", "responseStatus": "needsAction"}],
            description="Agenda: budget\nthen hiring",
        )

        rendered = _render(_ctx(CAL), "create_event", {"summary": "Planning"}, event)

        text = _all(rendered)
        assert "**Added to your calendar.**" in text
        assert "**Tuesday 15 December**, 13:00\u201314:00" in text
        assert "Dan · dan@example.org · Not answered" in text
        assert "Agenda: budget  \nthen hiring" in text

    def test_free_times_and_the_calendar_list(self):
        slots = {
            "timeSlots": [
                {"start": {"dateTime": "2026-12-16T10:00:00+01:00"}, "end": {"dateTime": "2026-12-16T10:30:00+01:00"}}
            ],
            "omittedAttendees": ["eve@example.org"],
        }
        rendered = _render(_ctx(CAL), "suggest_time", {"attendeeEmails": ["bob@example.com"]}, slots)
        assert "**Wednesday 16 December**, 10:00\u201310:30" in _all(rendered)
        assert "couldn't be checked: eve@example.org" in _all(rendered)

        cals = {"calendars": [{"id": "c1", "summary": "Team", "timeZone": "Europe/Copenhagen"}]}
        assert "**Team** · Europe/Copenhagen" in _all(_render(_ctx(CAL), "list_calendars", {}, cals))


THREAD = {
    "id": "t1",
    "viewUrl": "https://mail.google.com/mail/u/0/#all/t1",
    "messageCount": 2,
    "messages": [
        {
            "id": "m1",
            "subject": "Contract draft",
            "sender": "Bob <bob@example.com>",
            "toRecipients": ["alice@example.com"],
            "date": "2026-12-01T09:00:00Z",
            "plaintextBody": "Here is the draft.\nThanks, Bob",
            "addressDisplayNames": [{"displayName": "Bob Smith", "emailAddress": "bob@example.com"}],
        },
        {
            "id": "m2",
            "subject": "Re: Contract draft",
            "sender": "alice@example.com",
            "toRecipients": ["bob@example.com"],
            "date": "2026-12-02T10:30:00Z",
            "plaintextBody": "Looks good, one change below.\n\nOn Mon, 1 Dec 2026 Bob wrote:\n> Here is the draft.",
            "attachments": [{"filename": "contract-v2.pdf"}],
            "labelIds": ["UNREAD"],
        },
    ],
}


class TestGmail:
    def test_a_thread_reads_cleanly(self):
        rendered = _render(_ctx(GMAIL), "get_thread", {"threadId": "t1"}, THREAD)

        assert rendered.surface_id == "google-gmail"
        text = _all(rendered)
        assert "#### [Contract draft](https://mail.google.com/mail/u/0/#all/t1)" in text
        assert "**Bob Smith** · 1 Dec 2026, 09:00" in text
        assert "Looks good, one change below." in text
        assert "Bob wrote" not in text and "> Here is the draft" not in text, "quoted history is trimmed"
        assert "Attached: contract-v2.pdf" in text

    def test_search_lists_threads_with_sender_subject_snippet_and_unread(self):
        found = {
            "resultCountEstimate": "1",
            "threads": [
                {
                    "id": "t1",
                    "viewUrl": THREAD["viewUrl"],
                    "messageCount": 2,
                    "messages": [{**THREAD["messages"][1], "snippet": "Looks good, one change below."}],
                }
            ],
        }

        rendered = _render(_ctx(GMAIL), "search_threads", {"query": "contract"}, found)

        row = next(t for t in _texts(rendered) if "Contract" in t)
        assert row.startswith("● **alice@example.com** · 2 Dec 2026, 10:30")
        assert "[Re: Contract draft](https://mail.google.com/mail/u/0/#all/t1) (2)" in row
        assert "Looks good" in row
        assert "`contract`" in _all(rendered)


class TestDrive:
    def test_files_show_type_owner_and_last_change(self):
        files = {
            "files": [
                {
                    "id": "f1",
                    "title": "Budget 2027",
                    "mimeType": "application/vnd.google-apps.spreadsheet",
                    "ownerName": "Alice",
                    "modifiedTime": "2026-12-03T08:00:00Z",
                    "lastModifyingUserName": "Bob",
                    "viewUrl": "https://docs.google.com/spreadsheets/d/f1/edit",
                    "contentSnippet": "Q1 revenue",
                }
            ]
        }

        rendered = _render(_ctx(DRIVE), "search_files", {"query": "budget"}, files)

        assert rendered.surface_id == "google-drive"
        row = next(t for t in _texts(rendered) if "Budget" in t)
        assert row.startswith("**[Budget 2027](https://docs.google.com/spreadsheets/d/f1/edit)**")
        assert "Google Sheet · Alice · changed 3 Dec 2026, 08:00 by Bob" in row
        assert "Q1 revenue" in row

    def test_a_saved_file_says_so(self):
        saved = {
            "id": "f2",
            "title": "Notes",
            "mimeType": "application/vnd.google-apps.document",
            "viewUrl": "https://docs.google.com/document/d/f2/edit",
        }

        text = _all(_render(_ctx(DRIVE), "create_file", {"title": "Notes"}, saved))

        assert "**Saved to your Drive.**" in text and "Type · Google Doc" in text

    def test_a_read_file_shows_its_start(self):
        long_text = "word " * 1000
        text = _all(
            _render(_ctx(DRIVE), "read_file_content", {"fileId": "f1"}, {"title": "Spec", "fileContent": long_text})
        )

        assert "### Contents" in text and "Showing the start: 5,000 characters" in text


class TestSafety:
    def test_google_text_cannot_inject_links_or_markup(self):
        event = _event(
            "[click](https://evil.example) **x** <img src=x>",
            "2026-12-10T09:00:00+01:00",
            "2026-12-10T10:00:00+01:00",
            htmlLink="javascript:alert(1)",
        )

        text = _all(_render(_ctx(CAL), "list_events", {}, {"events": [event]}))

        assert "[click](" not in text and "\\[click\\]" in text, "the brackets are escaped, so no link"
        assert "\\<img" in text and "javascript:" not in text

    def test_waiting_for_approval_and_errors_draw_nothing(self):
        waiting = {"status": "needs_approval", "approval_id": "google-workspace:x", "approve_url": "https://x"}
        assert _render(_ctx(CAL), "list_calendars", {}, waiting, wrap=lambda p: p) is None
        assert _render(_ctx(CAL), "list_calendars", {}, {"error": "nope"}, wrap=lambda p: p) is None

    def test_only_googles_servers_draw_here(self):
        github = {"kind": "github", "server_id": "github"}
        assert _render(_ctx(github), "search_files", {}, {"files": []}) is None or (
            _render(_ctx(github), "search_files", {}, {"files": []}).surface_id != "google-drive"
        )
        assert _render(_ctx(None), "list_events", {}, WEEK) is None
        assert _render(_ctx(CAL), "search_threads", {}, {"threads": []}) is None, "Gmail tools draw only for Gmail"

    def test_earlier_views_are_linked(self):
        ctx = _ctx(GMAIL)
        _render(ctx, "get_thread", {"threadId": "t1"}, THREAD)

        rendered = _render(ctx, "search_threads", {"query": "invoice"}, {"threads": []})

        text = _all(rendered)
        assert "### Earlier in this chat" in text
        assert "[Contract draft](https://mail.google.com/mail/u/0/#all/t1)" in text


def _data(rendered) -> dict:
    """The structured data the web app's tabs draw (adk/a2ui_google_data.py)."""
    update = next(m["updateDataModel"] for m in rendered.messages if "updateDataModel" in m)
    assert update["surfaceId"] == rendered.surface_id
    return update["value"]["google"]


DAY = {"timeMin": "2026-12-10T00:00:00+01:00", "timeMax": "2026-12-11T00:00:00+01:00"}


class TestTabData:
    """The web app draws a week grid, conversations and file tiles from this."""

    def test_the_calendar_keeps_one_agenda_with_free_times_and_the_event_picked(self):
        ctx = _ctx(CAL)
        shared = _event("Partner sync", "2026-12-10T11:00:00+01:00", "2026-12-10T11:30:00+01:00")
        _render(ctx, "list_calendars", {}, {"calendars": [{"id": "work@example.com", "summary": "Work"}]})
        _render(
            ctx, "list_events", {**DAY, "calendarId": "work@example.com"}, {**WEEK, "events": [*WEEK["events"], shared]}
        )
        _render(ctx, "list_events", {**DAY, "calendarId": "side"}, {"summary": "Side", "events": [shared]})
        slots = {
            "timeSlots": [
                {"start": {"dateTime": "2026-12-10T16:00:00+01:00"}, "end": {"dateTime": "2026-12-10T17:00:00+01:00"}}
            ]
        }
        _render(ctx, "suggest_time", {"attendeeEmails": ["bob@example.com"]}, slots)

        data = _data(
            _render(
                ctx,
                "get_event",
                {"eventId": "q4-review", "calendarId": "work@example.com"},
                {**WEEK["events"][0], "description": "Agenda:\n1. Numbers"},
            )
        )

        assert data["view"] == "agenda" and data["timeZone"] == "Europe/Copenhagen"
        assert [c["name"] for c in data["calendars"]] == ["Work", "Side"]
        by_title = {e["title"]: e for e in data["events"]}
        assert set(by_title) == {"Q4 review", "Standup", "Christmas lunch", "Partner sync"}
        assert by_title["Partner sync"]["cals"] == [0, 1], "an event on two calendars is one block"
        q4 = by_title["Q4 review"]
        assert q4["video"] == "https://meet.google.com/abc-defg-hij" and q4["location"] == "Room 2"
        assert q4["me"] == "accepted" and q4["organizer"] == "Bob" and q4["guestCount"] == 3
        assert {g["status"] for g in q4["guests"]} == {"accepted", "needsAction"}
        assert by_title["Christmas lunch"]["start"] == {"date": "2026-12-11"}
        assert data["slots"] == [{"start": "2026-12-10T16:00:00+01:00", "end": "2026-12-10T17:00:00+01:00"}]
        assert data["slotWith"] == ["bob@example.com"]
        assert data["focus"] == "q4-review" and data["focusDescription"] == "Agenda:\n1. Numbers"

    def test_changes_to_the_calendar_show_on_the_agenda(self):
        ctx = _ctx(CAL)
        _render(ctx, "list_events", DAY, WEEK)
        added = _event("Retro", "2026-12-10T16:00:00+01:00", "2026-12-10T17:00:00+01:00")

        created = _data(_render(ctx, "create_event", {"summary": "Retro"}, added))
        assert created["notice"] == "created" and created["focus"] == "retro"
        assert "Retro" in {e["title"] for e in created["events"]}

        deleted = _data(_render(ctx, "delete_event", {"eventId": "standup"}, {}))
        assert deleted["notice"] == "deleted"
        assert "Standup" not in {e["title"] for e in deleted["events"]}

    def test_gmail_keeps_the_thread_list_beside_the_open_thread(self):
        ctx = _ctx(GMAIL)
        found = {
            "resultCountEstimate": "14",
            "threads": [{**THREAD, "messages": [{**THREAD["messages"][1], "snippet": "Looks good"}]}],
        }
        _render(ctx, "search_threads", {"query": "contract"}, found)

        data = _data(
            _render(
                ctx,
                "get_thread",
                {"threadId": "t1"},
                {**THREAD, "messages": [THREAD["messages"][0], {**THREAD["messages"][1], "labelIds": ["SENT"]}]},
            )
        )

        assert data["view"] == "thread" and data["query"] == "contract" and data["estimate"] == 14
        row = data["threads"][0]
        assert row["id"] == "t1" and row["unread"] and row["count"] == 2 and row["files"] == ["contract-v2.pdf"]
        first, reply = data["thread"]["messages"]
        assert first["from"] == {"name": "Bob Smith", "email": "bob@example.com"} and not first["mine"]
        assert reply["mine"] and reply["body"] == "Looks good, one change below."
        assert reply["files"] == [{"name": "contract-v2.pdf", "type": "", "size": None}]

    def test_drive_keeps_the_list_and_marks_a_saved_file(self):
        ctx = _ctx(DRIVE)
        listed = {
            "files": [
                {
                    "id": "f1",
                    "title": "Budget 2027",
                    "mimeType": "application/vnd.google-apps.spreadsheet",
                    "ownerName": "Alice",
                    "starred": True,
                }
            ]
        }
        _render(ctx, "search_files", {"query": "budget"}, listed)

        saved = _data(
            _render(
                ctx,
                "create_file",
                {},
                {"id": "f2", "title": "Notes", "mimeType": "application/vnd.google-apps.document"},
            )
        )
        assert saved["notice"] == "saved" and [f["id"] for f in saved["files"]] == ["f2", "f1"]
        assert saved["files"][0]["new"] and saved["files"][1]["starred"] and saved["files"][1]["type"] == "Google Sheet"

        read = _data(
            _render(ctx, "read_file_content", {"fileId": "f1"}, {"title": "Budget 2027", "fileContent": "Q1 revenue"})
        )
        assert (
            read["file"]["id"] == "f1" and read["file"]["preview"] == "Q1 revenue" and read["file"]["owner"] == "Alice"
        )

        trashed = _data(_render(ctx, "trash_file", {"fileId": "f1"}, {}))
        assert (
            trashed["notice"] == "trashed" and [f["id"] for f in trashed["files"]] == ["f2"] and trashed["file"] is None
        )

    def test_links_in_the_data_are_only_google_http_links(self):
        hostile = _event(
            "x",
            "2026-12-10T09:00:00+01:00",
            "2026-12-10T10:00:00+01:00",
            htmlLink="javascript:alert(1)",
            hangoutLink="data:text/html,hi",
        )

        event = _data(_render(_ctx(CAL), "list_events", DAY, {"events": [hostile]}))["events"][0]

        assert event["url"] == "" and event["video"] == ""

    def test_a_date_only_event_next_to_timed_ones_does_not_break_the_tab(self):
        ctx = _ctx(CAL)
        _render(ctx, "list_events", {**DAY, "timeMax": "2026-12-12T00:00:00+01:00"}, WEEK)

        data = _data(_render(ctx, "get_event", {"eventId": "holiday"}, WEEK["events"][2]))

        assert data["focus"] == "holiday" and len(data["events"]) == 3


class TestGoogleArgumentNames:
    """Google's Calendar tools take startTime/endTime (seen on a live call), not timeMin/timeMax."""

    def test_the_window_comes_from_start_and_end_time(self):
        ctx = _ctx(CAL)
        first = {"startTime": "2026-12-10T00:00:00", "endTime": "2026-12-11T00:00:00"}
        _render(ctx, "list_events", first, {**WEEK, "events": WEEK["events"][:2]})

        later = _render(
            ctx, "list_events", {"startTime": "2027-01-05T00:00:00", "endTime": "2027-01-06T00:00:00"}, {"events": []}
        )

        data = _data(later)
        assert data["window"] == ["2027-01-05T00:00:00", "2027-01-06T00:00:00"]
        assert data["events"] == [], "other dates start a new agenda"
        assert "Tuesday 5 January" in _all(later)

    def test_overlapping_start_and_end_times_merge(self):
        ctx = _ctx(CAL)
        _render(ctx, "list_events", {"startTime": "2026-12-10T00:00:00", "endTime": "2026-12-11T00:00:00"}, WEEK)

        data = _data(
            _render(
                ctx,
                "list_events",
                {"calendarId": "side", "startTime": "2026-12-09T00:00:00", "endTime": "2026-12-12T00:00:00"},
                {"summary": "Side", "events": []},
            )
        )

        assert data["window"] == ["2026-12-09T00:00:00", "2026-12-12T00:00:00"]
        assert len(data["calendars"]) == 2 and len(data["events"]) == 3


SHEETS = {"kind": "google_workspace", "server_id": "google-sheets"}
BOOK = "1AbCdEfGhIjKlMnOpQrStUvWxYz0123456789"
BOOK_META = {
    "content": {
        "properties": {"title": "Team tracker"},
        "spreadsheetUrl": f"https://docs.google.com/spreadsheets/d/{BOOK}/edit",
        "sheets": [
            {"properties": {"sheetId": 0, "title": "Log", "gridProperties": {"rowCount": 1000, "columnCount": 26}}},
            {"properties": {"sheetId": 7, "title": "Q1 budget", "gridProperties": {"rowCount": 50, "columnCount": 8}}},
        ],
    }
}
LOG = {
    "range": "Log!A1:C3",
    "values": [["Date", "Owner", "Done"], ["2026-12-01", "Ann", True], ["2026-12-02", "Bob", False]],
}


class TestSheets:
    def test_read_cells_show_as_a_table_and_the_tabs_are_listed(self):
        ctx = _ctx(SHEETS)
        meta = _all(_render(ctx, "get_spreadsheet", {"spreadsheetId": BOOK}, BOOK_META))
        cells = _all(_render(ctx, "get_values", {"spreadsheetId": BOOK, "range": "Log!A1:C3"}, LOG))

        assert "[Team tracker](https://docs.google.com/spreadsheets/d/" in meta and "**Q1 budget**" in meta
        assert "| Date | Owner | Done |" in cells and "| 2026-12-02 | Bob | FALSE |" in cells

    def test_a_write_says_where_and_what(self):
        ctx = _ctx(SHEETS)
        args = {"spreadsheetId": BOOK, "range": "Log!A4", "values": [["2026-12-03", "Cy", True]]}

        text = _all(_render(ctx, "append_values", args, {"content": {"updates": {"updatedRange": "Log!A4:C4"}}}))

        assert "Rows added" in text and "Log!A4:C4" in text and "| 2026-12-03 | Cy |" in text


class TestSheetsTabData:
    def test_the_grid_keeps_what_was_read_and_marks_what_changed(self):
        ctx = _ctx(SHEETS)
        _render(ctx, "get_spreadsheet", {"spreadsheetId": BOOK}, BOOK_META)
        _render(ctx, "get_values", {"spreadsheetId": BOOK, "range": "Log!A1:C3"}, LOG)

        data = _data(
            _render(
                ctx,
                "update_values",
                {"spreadsheetId": BOOK, "range": "Log!C3", "values": [[True]]},
                {"content": {"updatedRange": "Log!C3"}},
            )
        )

        assert data["product"] == "sheets" and data["book"]["title"] == "Team tracker"
        assert [t["title"] for t in data["tabs"]] == ["Log", "Q1 budget"] and data["tab"] == "Log"
        grid = data["grids"]["Log"]
        assert grid["origin"] == [0, 0] and grid["values"][2] == ["2026-12-02", "Bob", True]
        assert data["changed"] == [[2, 2]] and data["notice"] == "updated" and data["detail"] == "Log!C3"

    def test_appended_rows_land_below_the_table(self):
        ctx = _ctx(SHEETS)
        _render(ctx, "get_values", {"spreadsheetId": BOOK, "range": "Log!A1:C3"}, LOG)

        data = _data(
            _render(
                ctx,
                "append_values",
                {"spreadsheetId": BOOK, "range": "Log!A1:C1", "values": [["2026-12-03", "Cy", True]]},
                {"content": {"tableRange": "Log!A1:C3"}},  # no updatedRange: placed after the known rows
            )
        )

        assert data["grids"]["Log"]["values"][3] == ["2026-12-03", "Cy", True]
        assert data["changed"] == [[3, 0], [3, 1], [3, 2]] and data["notice"] == "appended"

    def test_inserting_rows_moves_the_cells_below(self):
        ctx = _ctx(SHEETS)
        _render(ctx, "get_spreadsheet", {"spreadsheetId": BOOK}, BOOK_META)
        _render(ctx, "get_values", {"spreadsheetId": BOOK, "range": "Log!A1:C3"}, LOG)

        data = _data(
            _render(
                ctx,
                "insert_dimension",
                {"spreadsheetId": BOOK, "sheetId": 0, "dimension": "ROWS", "startIndex": 1, "endIndex": 2},
                {"content": {}},
            )
        )

        values = data["grids"]["Log"]["values"]
        assert values[1] == ["", "", ""] and values[2][1] == "Ann"
        assert data["notice"] == "insertedRows" and data["detail"] == "2:2"

    def test_tab_changes_follow_update_spreadsheet(self):
        ctx = _ctx(SHEETS)
        _render(ctx, "get_spreadsheet", {"spreadsheetId": BOOK}, BOOK_META)
        requests = [
            {"addSheet": {"properties": {"title": "Notes"}}},
            {"updateSheetProperties": {"properties": {"sheetId": 7, "title": "Budget"}, "fields": "title"}},
        ]
        reply = {"content": {"replies": [{"addSheet": {"properties": {"sheetId": 9, "title": "Notes"}}}, {}]}}

        data = _data(_render(ctx, "update_spreadsheet", {"spreadsheetId": BOOK, "requests": requests}, reply))

        assert [t["title"] for t in data["tabs"]] == ["Log", "Budget", "Notes"]
        assert data["notice"] == "changed" and data["detail"] == "addSheet, updateSheetProperties"

    def test_formula_text_and_odd_ids_are_kept_as_plain_data(self):
        ctx = _ctx(SHEETS)
        assert _render(ctx, "get_values", {"spreadsheetId": "../x", "range": "A1"}, LOG).messages  # text view only
        rendered = _render(ctx, "get_values", {"spreadsheetId": "../x", "range": "A1"}, LOG)
        assert not any("updateDataModel" in m for m in rendered.messages)

    def test_every_change_in_one_reply_stays_marked_through_a_check_read(self):
        ctx = _ctx(SHEETS)
        _render(ctx, "get_spreadsheet", {"spreadsheetId": BOOK}, BOOK_META)
        rows = [["Item", "Qty"], ["Apples", 10]]
        _render(ctx, "update_values", {"spreadsheetId": BOOK, "range": "Log!A1:B2", "values": rows}, {"content": {}})
        _render(
            ctx,
            "update_formulas",
            {"spreadsheetId": BOOK, "range": "Log!B3", "formulas": [["=SUM(B2:B2)"]]},
            {"content": {}},
        )

        data = _data(
            _render(
                ctx,
                "get_values",
                {"spreadsheetId": BOOK, "range": "Log!A1:B3"},
                {"range": "Log!A1:B3", "values": [["Item", "Qty"], ["Apples", "10"], ["", "10"]]},
            )
        )

        assert data["changed"] == [[0, 0], [0, 1], [1, 0], [1, 1], [2, 1]] and data["changedTab"] == "Log"
        assert data["notice"] == "several" and data["detail"] == "2"
        assert data["grids"]["Log"]["values"][2] == ["", "10"], "the read shows the formula's result"

    def test_the_next_reply_starts_its_own_marks(self):
        ctx = _ctx(SHEETS)
        args = {"spreadsheetId": BOOK, "range": "Log!A1", "values": [["x"]]}
        _render(ctx, "update_values", args, {"content": {}})
        ctx.state.pop("temp:google_sheets_turn")  # ADK drops temp: state when the reply ends

        data = _data(_render(ctx, "update_values", {**args, "range": "Log!C3"}, {"content": {}}))

        assert data["changed"] == [[2, 2]] and data["notice"] == "updated"
