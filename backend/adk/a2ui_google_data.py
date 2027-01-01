"""Structured data for the Google workbench tabs (Calendar, Gmail, Drive).

``a2ui_google_render`` draws every Google result as A2UI text, which any client
can show. The web app draws richer tabs from the data built here (a week grid,
conversations, file tiles), sent in the same surface's data model at
``/google``. It is built only from Google's results, never from model text.
Every string is plain text (the tabs show it as text, never as markdown or
HTML) and every link is an http(s) URL Google returned.

Each tab shows what the chat has looked at so far, not only the last call: the
calendar keeps one agenda across calendars and adds free times and the event
picked; Gmail keeps the thread list beside the open thread; Drive keeps the
file list beside the file picked. Notices are codes ("created", "trashed"…)
so the web app can word them in the reader's language.
"""

from __future__ import annotations

import re
from typing import Any

from adk import a2ui_google_render as r

_SLOTS_KEY = "google_calendar_slots"
_FOCUS_KEY = "google_calendar_focus"
_TZ_KEY = "google_calendar_tz"
_THREADS_KEY = "google_gmail_threads"
_THREAD_KEY = "google_gmail_thread"
_FILES_KEY = "google_drive_files"
_FILE_KEY = "google_drive_file"

_MAX_GUESTS = 40
_MAX_PEOPLE = 20
_RESPONSES = ("accepted", "declined", "tentative", "needsAction")


def _text(value: Any, limit: int = 200) -> str:
    """One line of plain text."""
    text = " ".join(str(value or "").split())
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def _block(value: Any, limit: int) -> str:
    """Plain text with its line breaks, cut at ``limit``."""
    text = re.sub(r"\n{3,}", "\n\n", str(value or "").replace("\r\n", "\n").strip())
    return text if len(text) <= limit else text[:limit].rsplit(" ", 1)[0] + " …"


def _int(value: Any) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


# --- Calendar ----------------------------------------------------------------


def _when(part: Any) -> dict[str, str]:
    if not isinstance(part, dict):
        return {}
    return {k: str(part[k])[:40] for k in ("dateTime", "date", "timeZone") if isinstance(part.get(k), str)}


def _guest(attendee: dict) -> dict[str, Any]:
    status = attendee.get("responseStatus")
    return {
        "name": _text(attendee.get("displayName")),
        "email": _text(attendee.get("email")),
        "status": status if status in _RESPONSES else "",
        "self": bool(attendee.get("self")),
        "organizer": bool(attendee.get("organizer")),
        "optional": bool(attendee.get("optionalAttendee")),
    }


def _event(event: dict, cals: list[int]) -> dict[str, Any]:
    guests = [a for a in event.get("attendees") or [] if isinstance(a, dict) and not a.get("resource")]
    me = next((a for a in guests if a.get("self")), None)
    organizer = event.get("organizer") if isinstance(event.get("organizer"), dict) else {}
    return {
        "id": _text(event.get("id")),
        "title": _text(event.get("summary")),
        "start": _when(event.get("start")),
        "end": _when(event.get("end")),
        "url": r._url(event.get("htmlLink")),
        "video": r._url(event.get("conferenceUrl")) or r._url(event.get("hangoutLink")),
        "location": _text(event.get("location")),
        "type": _text(event.get("eventType"), 40),
        "cancelled": event.get("status") == "cancelled",
        "organizer": "" if organizer.get("self") else _text(organizer.get("displayName") or organizer.get("email")),
        "mine": bool(organizer.get("self")),
        "me": str(me.get("responseStatus")) if me and me.get("responseStatus") in _RESPONSES else "",
        "guests": [_guest(a) for a in guests[:_MAX_GUESTS]],
        "guestCount": len(guests),
        "cals": cals,
    }


def _edge(part: Any) -> str | None:
    """An event start/end as a time the agenda window can compare."""
    when = _when(part)
    if when.get("dateTime"):
        return when["dateTime"]
    return f"{when['date']}T00:00:00+00:00" if when.get("date") else None


def _agenda(state: Any) -> dict:
    agenda = r._get(state, r._AGENDA_KEY) or {}
    if not isinstance(agenda, dict) or not isinstance(agenda.get("calendars"), dict):
        return {"window": [None, None], "calendars": {}}
    return agenda


def _upsert_event(state: Any, event: dict, calendar_id: str) -> None:
    """Put an event the chat just read or changed on the agenda it belongs to."""
    window = [_edge(event.get("start")), _edge(event.get("end"))]
    agenda = _agenda(state)
    if not r._overlaps(agenda.get("window") or [None, None], window):
        agenda = {"window": window, "calendars": {}}
    names = r._get(state, r._NAMES_KEY, {}) or {}
    entry = agenda["calendars"].setdefault(calendar_id, {"name": names.get(calendar_id) or calendar_id, "events": []})
    event_id = event.get("id")
    entry["events"] = [e for e in entry.get("events") or [] if e.get("id") != event_id] + [r._compact_event(event)]
    r._put(state, r._AGENDA_KEY, agenda)


def _remove_event(state: Any, event_id: Any) -> None:
    agenda = _agenda(state)
    for entry in agenda["calendars"].values():
        entry["events"] = [e for e in entry.get("events") or [] if e.get("id") != event_id]
    r._put(state, r._AGENDA_KEY, agenda)


def _slot(slot: dict) -> dict[str, str] | None:
    start = slot.get("start") if isinstance(slot.get("start"), dict) else {"dateTime": slot.get("startTime")}
    end = slot.get("end") if isinstance(slot.get("end"), dict) else {"dateTime": slot.get("endTime")}
    first, last = _when(start).get("dateTime"), _when(end).get("dateTime")
    return {"start": first, "end": last} if first and last else None


_EVENT_NOTICES = {
    "create_event": "created",
    "update_event": "updated",
    "respond_to_event": "answered",
}


def calendar_model(state: Any, name: str, payload: Any, args: dict) -> dict[str, Any]:
    notice = ""
    focus = r._get(state, _FOCUS_KEY) or {}
    if isinstance(payload, dict) and isinstance(payload.get("timeZone"), str):
        r._put(state, _TZ_KEY, payload["timeZone"][:60])
    if name in ("get_event", *_EVENT_NOTICES) and isinstance(payload, dict) and payload.get("start"):
        _upsert_event(state, payload, str(args.get("calendarId") or "primary"))
        focus = {"id": _text(payload.get("id")), "description": _block(payload.get("description"), 1200)}
        notice = _EVENT_NOTICES.get(name, "")
    elif name == "delete_event":
        _remove_event(state, args.get("eventId"))
        notice = "deleted"
    elif name == "suggest_time":
        slots = [s for s in (_slot(x) for x in r._items(payload, "timeSlots")[: r._MAX_ROWS]) if s]
        who = args.get("attendeeEmails") or args.get("attendees") or []
        omitted = payload.get("omittedAttendees") if isinstance(payload, dict) else None
        r._put(
            state,
            _SLOTS_KEY,
            {
                "slots": slots,
                "with": [_text(w) for w in who if isinstance(w, str)][:_MAX_PEOPLE],
                "omitted": [_text(o) for o in omitted or [] if isinstance(o, str)][:_MAX_PEOPLE],
            },
        )
    r._put(state, _FOCUS_KEY, focus)

    agenda = _agenda(state)
    order = list(agenda["calendars"])
    merged: dict[str, dict] = {}
    for index, calendar_id in enumerate(order):
        for event in agenda["calendars"][calendar_id].get("events") or []:
            start = event.get("start") or {}
            key = f"{event.get('id')}|{start.get('dateTime') or start.get('date')}"
            if key in merged:
                merged[key]["cals"].append(index)
            else:
                merged[key] = _event(event, [index])
    events = list(merged.values())
    window = agenda.get("window") or [None, None]
    view = "agenda"
    if name == "search_events":
        view = "search"
        events = [_event(e, []) for e in r._items(payload, "events")[: r._MAX_AGENDA]]
        window = r._window(args)
    elif name == "list_calendars":
        view = "calendars"

    slots = r._get(state, _SLOTS_KEY) or {}
    return {
        "product": "calendar",
        "view": view,
        "query": _text(args.get("query") or args.get("q")),
        "window": [w if isinstance(w, str) else None for w in window],
        "timeZone": _text(r._get(state, _TZ_KEY, ""), 60),
        "calendars": [{"name": _text(agenda["calendars"][c].get("name") or c)} for c in order],
        "events": events[: r._MAX_AGENDA],
        "slots": slots.get("slots") or [],
        "slotWith": slots.get("with") or [],
        "omitted": slots.get("omitted") or [],
        "focus": focus.get("id") or "",
        "focusDescription": focus.get("description") or "",
        "notice": notice,
        "calendarList": [
            {
                "name": _text(c.get("summary") or c.get("id")),
                "timeZone": _text(c.get("timeZone"), 60),
                "description": _text(c.get("description"), 300),
                "primary": bool(c.get("primary")),
            }
            for c in r._items(payload, "calendars")[: r._MAX_ROWS]
        ]
        if view == "calendars"
        else [],
    }


# --- Gmail ---------------------------------------------------------------------


def _address(raw: Any, names: dict[str, str]) -> dict[str, str]:
    text = str(raw or "")
    match = re.search(r"<([^>]+)>", text)
    email = (match.group(1) if match else text).strip()
    name = names.get(email.lower()) or (text.split("<")[0].strip().strip('"') if match else "")
    return {"name": _text(name), "email": _text(email)}


def _files(message: dict) -> list[dict[str, Any]]:
    return [
        {
            "name": _text(a.get("filename") or a.get("name")),
            "type": _text(a.get("mimeType"), 80),
            "size": _int(a.get("size") or a.get("sizeBytes")),
        }
        for a in message.get("attachments") or []
        if isinstance(a, dict) and (a.get("filename") or a.get("name"))
    ][:10]


def _message(message: dict) -> dict[str, Any]:
    names = r._names(message)
    labels = message.get("labelIds") or []
    body = r._new_part(message.get("plaintextBody")) or str(message.get("snippet") or "")
    return {
        "id": _text(message.get("id") or message.get("messageId")),
        "from": _address(message.get("sender"), names),
        "to": [_address(a, names) for a in message.get("toRecipients") or [] if a][:_MAX_PEOPLE],
        "cc": [_address(a, names) for a in message.get("ccRecipients") or [] if a][:_MAX_PEOPLE],
        "date": _text(message.get("date"), 40),
        "body": _block(body, r._MAX_BODY),
        "unread": "UNREAD" in labels,
        "mine": "SENT" in labels or "DRAFT" in labels,
        "draft": "DRAFT" in labels,
        "files": _files(message),
        "url": r._url(message.get("viewUrl")),
    }


def _thread_summary(thread: dict) -> dict[str, Any] | None:
    messages = [m for m in thread.get("messages") or [] if isinstance(m, dict)]
    if not messages:
        return None
    first, latest = messages[0], messages[-1]
    people: list[str] = []
    for m in messages:
        who = _address(m.get("sender"), r._names(m))
        label = who["name"] or who["email"]
        if label and label not in people:
            people.append(label)
    count = thread.get("messageCount") if isinstance(thread.get("messageCount"), int) else len(messages)
    return {
        "id": _text(thread.get("id") or thread.get("threadId")),
        "subject": _text(first.get("subject") or latest.get("subject")),
        "from": _address(latest.get("sender"), r._names(latest)),
        "people": people[:6],
        "date": _text(latest.get("date"), 40),
        "count": count,
        "unread": any("UNREAD" in (m.get("labelIds") or []) for m in messages),
        "snippet": _text(latest.get("snippet"), r._MAX_SNIPPET),
        "files": [f["name"] for m in messages for f in _files(m)][:6],
        "url": r._url(thread.get("viewUrl") or latest.get("viewUrl")),
    }


def gmail_model(state: Any, name: str, payload: Any, args: dict) -> dict[str, Any]:
    view = {"search_threads": "threads", "list_labels": "labels", "list_drafts": "drafts"}.get(name, "thread")
    if name == "search_threads":
        threads = [t for t in (_thread_summary(x) for x in r._items(payload, "threads")[: r._MAX_ROWS]) if t]
        estimate = payload.get("resultCountEstimate") if isinstance(payload, dict) else None
        r._put(
            state,
            _THREADS_KEY,
            {"query": _text(args.get("query") or args.get("q")), "estimate": _int(estimate), "threads": threads},
        )
    elif name in ("get_thread", "get_message", "get_draft") and isinstance(payload, dict):
        messages = r._items(payload, "messages") if name == "get_thread" else [payload]
        if messages:
            shown = messages[-r._MAX_MESSAGES :]
            r._put(
                state,
                _THREAD_KEY,
                {
                    "id": _text(payload.get("id") or payload.get("threadId") or messages[0].get("threadId")),
                    "subject": _text(messages[0].get("subject")),
                    "url": r._url(payload.get("viewUrl") or messages[-1].get("viewUrl")),
                    "skipped": len(messages) - len(shown),
                    "messages": [_message(m) for m in shown],
                },
            )
    listing = r._get(state, _THREADS_KEY) or {}
    return {
        "product": "gmail",
        "view": view,
        "query": listing.get("query") or "",
        "estimate": listing.get("estimate"),
        "threads": listing.get("threads") or [],
        "thread": r._get(state, _THREAD_KEY) or None,
        "labels": [
            {
                "name": _text(lab.get("name")),
                "unread": _int(lab.get("threadsUnread")) or 0,
                "total": _int(lab.get("threadsTotal")),
            }
            for lab in r._items(payload, "labels")[: r._MAX_ROWS]
            if lab.get("labelType") != "system" or lab.get("name") in ("INBOX", "STARRED", "IMPORTANT", "SENT")
        ]
        if view == "labels"
        else [],
        "drafts": [
            {
                "subject": _text(d.get("subject")),
                "to": [_text(t) for t in d.get("toRecipients") or []][:_MAX_PEOPLE],
                "date": _text(d.get("date"), 40),
                "snippet": _text(d.get("snippet"), r._MAX_SNIPPET),
                "url": r._url(d.get("viewUrl")),
            }
            for d in r._items(payload, "drafts")[: r._MAX_ROWS]
        ]
        if view == "drafts"
        else [],
    }


# --- Drive ---------------------------------------------------------------------


def _file(item: dict, *, new: bool = False) -> dict[str, Any]:
    owner = item.get("ownerName") or item.get("owner")
    return {
        "id": _text(item.get("id")),
        "title": _text(item.get("title") or item.get("name")),
        "type": r._file_type(item),
        "mime": _text(item.get("mimeType"), 120),
        "owner": _text(owner),
        "by": _text(item.get("lastModifyingUserName")),
        "modified": _text(item.get("modifiedTime"), 40),
        "created": _text(item.get("createdTime"), 40),
        "shared": _text(item.get("sharedWithMeTime"), 40),
        "sharedDrive": bool(item.get("sharedDriveId")),
        "readOnly": bool(item.get("readOnly")),
        "starred": bool(item.get("starred")),
        "size": _int(item.get("fileSize")),
        "snippet": _text(item.get("contentSnippet"), 300),
        "url": r._url(item.get("viewUrl")),
        "new": new,
    }


_FILE_NOTICES = {
    "create_file": "saved",
    "copy_file": "copied",
    "update_file": "changed",
    "upload_file_revision": "revised",
}


def drive_model(state: Any, name: str, payload: Any, args: dict) -> dict[str, Any]:
    listing = r._get(state, _FILES_KEY) or {}
    detail = r._get(state, _FILE_KEY) or None
    notice = ""
    if name in ("search_files", "list_recent_files"):
        listing = {
            "view": "recent" if name == "list_recent_files" else "search",
            "query": _text(args.get("query") or args.get("q")),
            "files": [_file(f) for f in r._items(payload, "files")[: r._MAX_ROWS]],
        }
    elif name in ("get_file_metadata", *_FILE_NOTICES) and isinstance(payload, dict) and payload.get("id"):
        new = name in ("create_file", "copy_file")
        item = _file(payload, new=new)
        files = [f for f in listing.get("files") or [] if f.get("id") != item["id"]]
        position = next((i for i, f in enumerate(listing.get("files") or []) if f.get("id") == item["id"]), None)
        if new or position is None:
            files.insert(0, item)
        else:
            files.insert(position, item)
        listing = {**listing, "files": files[: r._MAX_ROWS]}
        detail = {**item, "description": _block(payload.get("description"), 1200)}
        notice = _FILE_NOTICES.get(name, "")
    elif name == "read_file_content" and isinstance(payload, dict):
        file_id = _text(args.get("fileId") or payload.get("id"))
        text = str(payload.get("fileContent") or "")
        known = next((f for f in listing.get("files") or [] if f.get("id") == file_id), None)
        base = detail if isinstance(detail, dict) and detail.get("id") == file_id else (known or {"id": file_id})
        detail = {
            **base,
            "title": base.get("title") or _text(payload.get("title")),
            "url": base.get("url") or r._url(payload.get("viewUrl")),
            "preview": _block(text, r._MAX_FILE_TEXT),
            "previewLength": len(text),
            "comments": len([t for t in payload.get("commentThreads") or [] if isinstance(t, dict)]),
        }
    elif name == "trash_file":
        file_id = _text(args.get("fileId"))
        listing = {**listing, "files": [f for f in listing.get("files") or [] if f.get("id") != file_id]}
        if isinstance(detail, dict) and detail.get("id") == file_id:
            detail = None
        notice = "trashed"
    r._put(state, _FILES_KEY, listing)
    r._put(state, _FILE_KEY, detail)
    return {
        "product": "drive",
        "view": listing.get("view") or "recent",
        "query": listing.get("query") or "",
        "files": listing.get("files") or [],
        "file": detail,
        "notice": notice,
    }


MODELS = {"calendar": calendar_model, "gmail": gmail_model, "drive": drive_model}


# --- Sheets --------------------------------------------------------------------

_BOOKS_KEY = "google_sheets_books"
_SHEET_VIEW_KEY = "google_sheets_grid_view"  # not google_sheets_view: the text renderer owns that
# This reply's changes, so several writes in one reply are all marked. ``temp:``
# state lasts one invocation (ADK), so the next reply starts fresh.
_SHEET_TURN_KEY = "temp:google_sheets_turn"
_MAX_BOOKS = 3
_MAX_CELLS = 4000  # per tab kept in session state
_MAX_GRID_ROWS = 200
_MAX_GRID_COLS = 40
_SHEET_ID = re.compile(r"^[A-Za-z0-9_-]{10,200}$")
_A1 = re.compile(r"^(?P<c1>[A-Za-z]{0,3})(?P<r1>\d*)(?::(?P<c2>[A-Za-z]{0,3})(?P<r2>\d*))?$")


def _unwrap(payload: Any) -> dict:
    """Sheets write tools answer ``{"content": <Sheets API response>, "status": …}``."""
    if isinstance(payload, dict) and isinstance(payload.get("content"), dict):
        return payload["content"]
    return payload if isinstance(payload, dict) else {}


def _column(letters: str) -> int:
    index = 0
    for ch in letters.upper():
        index = index * 26 + (ord(ch) - 64)
    return index - 1


def column_name(index: int) -> str:
    """0 → A, 25 → Z, 26 → AA."""
    name = ""
    index += 1
    while index:
        index, rest = divmod(index - 1, 26)
        name = chr(65 + rest) + name
    return name


def parse_range(text: Any, tabs: list[str] | None = None) -> dict | None:
    """``'Q1 budget'!B2:D5`` → {"tab", "r0", "c0", "r1", "c1"} (0-based, ends inclusive or None)."""
    raw = str(text or "").strip()
    if not raw:
        return None
    tab, cells = None, raw
    if "!" in raw:
        tab, cells = raw.rsplit("!", 1)
        if len(tab) >= 2 and tab[0] == tab[-1] == "'":
            tab = tab[1:-1].replace("''", "'")
    elif raw in (tabs or []) or not _A1.match(raw):
        return {"tab": raw.strip("'"), "r0": 0, "c0": 0, "r1": None, "c1": None}
    match = _A1.match(cells.strip())
    if not match:
        return None
    c1, r1, c2, r2 = (match.group(k) for k in ("c1", "r1", "c2", "r2"))
    start_row, start_col = (int(r1) - 1 if r1 else 0), (_column(c1) if c1 else 0)
    if c2 is None:  # one cell (B2), or a whole column (B) or row (2)
        end_row, end_col = (start_row if r1 else None), (start_col if c1 else None)
    else:  # B2:D5, A:D, 2:5, A1:D
        end_row, end_col = (int(r2) - 1 if r2 else None), (_column(c2) if c2 else None)
    return {"tab": tab, "r0": start_row, "c0": start_col, "r1": end_row, "c1": end_col}


def _cell_value(value: Any) -> Any:
    if isinstance(value, bool | int | float):
        return value
    return _text(value, 500)


def _books(state: Any) -> dict:
    books = r._get(state, _BOOKS_KEY) or {}
    return books if isinstance(books, dict) else {}


def _book(books: dict, book_id: str) -> dict:
    book = books.setdefault(book_id, {"title": "", "url": "", "tabs": [], "cells": {}})
    book.setdefault("tabs", [])
    book.setdefault("cells", {})
    if len(books) > _MAX_BOOKS:  # forget the oldest spreadsheet looked at
        for old in list(books)[: len(books) - _MAX_BOOKS]:
            if old != book_id:
                books.pop(old, None)
    return book


def _tab_titles(book: dict) -> list[str]:
    return [t.get("title", "") for t in book.get("tabs") or [] if isinstance(t, dict)]


def _tab_for(book: dict, parsed: dict | None) -> str:
    if parsed and parsed.get("tab"):
        return str(parsed["tab"])
    titles = _tab_titles(book)
    return titles[0] if titles else ""


def _put_cells(book: dict, tab: str, r0: int, c0: int, rows: Any) -> list[list[int]]:
    """Write a block of values at (r0, c0); return the cells it changed."""
    cells = book["cells"].setdefault(tab, {})
    changed: list[list[int]] = []
    for i, row in enumerate(rows if isinstance(rows, list) else []):
        for j, value in enumerate(row if isinstance(row, list) else []):
            if value is None:
                continue  # Sheets skips nulls
            key = f"{r0 + i},{c0 + j}"
            if value == "":
                cells.pop(key, None)
            elif len(cells) < _MAX_CELLS or key in cells:
                cells[key] = _cell_value(value)
            changed.append([r0 + i, c0 + j])
    return changed[:2000]


def _clear_block(book: dict, tab: str, parsed: dict) -> None:
    cells = book["cells"].get(tab) or {}
    r1 = parsed["r1"] if parsed["r1"] is not None else 10**9
    c1 = parsed["c1"] if parsed["c1"] is not None else 10**9
    for key in list(cells):
        row, col = (int(x) for x in key.split(","))
        if parsed["r0"] <= row <= r1 and parsed["c0"] <= col <= c1:
            del cells[key]


def _shift(book: dict, tab: str, dimension: str, start: int, count: int) -> None:
    """Insert ``count`` rows or columns at ``start``: cells after it move along."""
    cells = book["cells"].get(tab) or {}
    moved = {}
    for key, value in cells.items():
        row, col = (int(x) for x in key.split(","))
        if dimension == "COLUMNS" and col >= start:
            col += count
        elif dimension != "COLUMNS" and row >= start:
            row += count
        moved[f"{row},{col}"] = value
    book["cells"][tab] = moved


def _tab_by_id(book: dict, sheet_id: Any) -> str | None:
    for tab in book.get("tabs") or []:
        if str(tab.get("id")) == str(sheet_id):
            return tab.get("title")
    return None


def _apply_metadata(book: dict, content: dict) -> None:
    props = content.get("properties") if isinstance(content.get("properties"), dict) else {}
    if props.get("title"):
        book["title"] = _text(props["title"])
    book["url"] = r._url(content.get("spreadsheetUrl")) or book.get("url", "")
    tabs = []
    for sheet in content.get("sheets") or []:
        p = sheet.get("properties") if isinstance(sheet, dict) else None
        if not isinstance(p, dict) or not p.get("title"):
            continue
        grid = p.get("gridProperties") if isinstance(p.get("gridProperties"), dict) else {}
        tabs.append(
            {
                "id": _int(p.get("sheetId")),
                "title": _text(p["title"]),
                "rows": _int(grid.get("rowCount")),
                "cols": _int(grid.get("columnCount")),
            }
        )
    if tabs:
        book["tabs"] = tabs


def _apply_structure(book: dict, args: dict, content: dict) -> list[str]:
    """Follow tab changes (add, delete, rename) from update_spreadsheet; return the request kinds."""
    from integrations.google_oauth.products import sheet_request_kinds

    replies = [x for x in content.get("replies") or [] if isinstance(x, dict)]
    for index, request in enumerate(args.get("requests") or []):
        if not isinstance(request, dict):
            continue
        reply = replies[index] if index < len(replies) else {}
        if "addSheet" in request or "duplicateSheet" in request:
            body = (
                (reply.get("addSheet") or reply.get("duplicateSheet") or {}).get("properties")
                or (request.get("addSheet") or {}).get("properties")
                or {}
            )
            if body.get("title") and body["title"] not in _tab_titles(book):
                book["tabs"].append(
                    {"id": _int(body.get("sheetId")), "title": _text(body["title"]), "rows": None, "cols": None}
                )
        if "deleteSheet" in request:
            title = _tab_by_id(book, (request["deleteSheet"] or {}).get("sheetId"))
            book["tabs"] = [t for t in book["tabs"] if t.get("title") != title]
            book["cells"].pop(title, None)
        if "updateSheetProperties" in request:
            props = (request["updateSheetProperties"] or {}).get("properties") or {}
            old = _tab_by_id(book, props.get("sheetId"))
            if old and props.get("title") and props["title"] != old:
                for tab in book["tabs"]:
                    if tab.get("title") == old:
                        tab["title"] = _text(props["title"])
                book["cells"][_text(props["title"])] = book["cells"].pop(old, {})
    return sheet_request_kinds(args)


def _grid(book: dict, tab: str) -> dict:
    """The tab's known cells as a dense block for the grid (top-left kept when it is near A1)."""
    cells = book["cells"].get(tab) or {}
    if not cells:
        return {"origin": [0, 0], "values": []}
    points = [tuple(int(x) for x in key.split(",")) for key in cells]
    top, left = min(p[0] for p in points), min(p[1] for p in points)
    top, left = (0 if top <= 20 else top), (0 if left <= 5 else left)
    bottom = min(max(p[0] for p in points), top + _MAX_GRID_ROWS - 1)
    right = min(max(p[1] for p in points), left + _MAX_GRID_COLS - 1)
    values = [[cells.get(f"{row},{col}", "") for col in range(left, right + 1)] for row in range(top, bottom + 1)]
    return {"origin": [top, left], "values": values}


_SHEET_NOTICES = {
    "update_values": "updated",
    "append_values": "appended",
    "update_formulas": "formulas",
    "insert_dimension": "inserted",
    "update_spreadsheet": "changed",
}


def sheets_model(state: Any, name: str, payload: Any, args: dict) -> dict[str, Any] | None:
    book_id = str(args.get("spreadsheetId") or "")
    if not _SHEET_ID.match(book_id):
        return None
    books = _books(state)
    book = _book(books, book_id)
    content = _unwrap(payload)
    view = r._get(state, _SHEET_VIEW_KEY) or {}
    changed: list[list[int]] = []
    notice, detail = "", ""
    parsed = parse_range(args.get("range"), _tab_titles(book))
    tab = _tab_for(book, parsed)

    if name == "get_spreadsheet":
        _apply_metadata(book, content)
        tab = (
            view.get("tab")
            if view.get("book") == book_id and view.get("tab") in _tab_titles(book)
            else _tab_for(book, None)
        )
    elif name == "get_values":
        got = parse_range(content.get("range") or args.get("range"), _tab_titles(book)) or parsed
        if got:
            tab = _tab_for(book, got)
            _clear_block(book, tab, got)
            _put_cells(book, tab, got["r0"], got["c0"], content.get("values"))
    elif name in ("update_values", "update_formulas"):
        written = parse_range(content.get("updatedRange"), _tab_titles(book)) or parsed
        if written:
            tab = _tab_for(book, written)
            rows = args.get("formulas") if name == "update_formulas" else args.get("values")
            changed = _put_cells(book, tab, written["r0"], written["c0"], rows)
        notice, detail = _SHEET_NOTICES[name], _text(content.get("updatedRange") or args.get("range"), 120)
    elif name == "append_values":
        updates = content.get("updates") if isinstance(content.get("updates"), dict) else {}
        written = parse_range(updates.get("updatedRange"), _tab_titles(book))
        if written is None and parsed is not None:  # no range back: after the last row we know of
            tab = _tab_for(book, parsed)
            known = [int(k.split(",")[0]) for k in book["cells"].get(tab, {})]
            written = {**parsed, "tab": tab, "r0": max(known, default=parsed["r0"] - 1) + 1}
        if written:
            tab = _tab_for(book, written)
            changed = _put_cells(book, tab, written["r0"], written["c0"], args.get("values"))
        notice, detail = "appended", _text(updates.get("updatedRange") or args.get("range"), 120)
    elif name == "insert_dimension":
        tab = _tab_by_id(book, args.get("sheetId")) or tab
        start, end = _int(args.get("startIndex")), _int(args.get("endIndex"))
        dimension = str(args.get("dimension") or "ROWS").upper()
        if start is not None and end is not None and end > start:
            _shift(book, tab, dimension, start, end - start)
            detail = f"{column_name(start)}:{column_name(end - 1)}" if dimension == "COLUMNS" else f"{start + 1}:{end}"
        notice = "insertedColumns" if dimension == "COLUMNS" else "insertedRows"
    elif name == "update_spreadsheet":
        kinds = _apply_structure(book, args, content)
        notice, detail = "changed", ", ".join(dict.fromkeys(kinds))
        if tab not in _tab_titles(book):
            tab = view.get("tab") if view.get("tab") in _tab_titles(book) else _tab_for(book, None)

    changed_tab = tab
    if name in _SHEET_NOTICES:  # a write: add to what this reply already changed on this tab
        turn = r._get(state, _SHEET_TURN_KEY) or {}
        writes = 1
        # An insert moves cells, so earlier marks would point at the wrong ones.
        if turn.get("book") == book_id and turn.get("tab") == tab and name != "insert_dimension":
            seen = {tuple(c) for c in turn.get("changed") or []}
            changed = [*(turn.get("changed") or []), *(c for c in changed if tuple(c) not in seen)][:2000]
            writes = int(turn.get("writes") or 1) + 1
        r._put(state, _SHEET_TURN_KEY, {"book": book_id, "tab": tab, "changed": changed, "writes": writes})
        if writes > 1:
            notice, detail = "several", str(writes)
    elif view.get("book") == book_id:  # a read (often a check after writing) keeps the marks
        changed = view.get("changed") or []
        changed_tab = view.get("changedTab") or view.get("tab") or tab
        notice, detail = view.get("notice") or "", view.get("detail") or ""

    if not book.get("url"):
        book["url"] = f"https://docs.google.com/spreadsheets/d/{book_id}/edit"
    view = {
        "book": book_id,
        "tab": tab,
        "changed": changed,
        "changedTab": changed_tab,
        "notice": notice,
        "detail": detail,
    }
    r._put(state, _BOOKS_KEY, books)
    r._put(state, _SHEET_VIEW_KEY, view)

    titles = _tab_titles(book)
    loaded = [t for t in book["cells"] if book["cells"][t]]
    tabs = [{**t, "loaded": t.get("title") in loaded} for t in book.get("tabs") or []] + [
        {"id": None, "title": t, "rows": None, "cols": None, "loaded": True} for t in loaded if t not in titles
    ]
    return {
        "product": "sheets",
        "book": {"id": book_id, "title": book.get("title") or "", "url": book["url"]},
        "others": [{"id": k, "title": v.get("title") or ""} for k, v in books.items() if k != book_id],
        "tabs": tabs,
        "tab": tab,
        "grids": {t: _grid(book, t) for t in loaded},
        "changed": changed,
        "changedTab": changed_tab,
        "notice": notice,
        "detail": detail,
    }


MODELS["sheets"] = sheets_model
