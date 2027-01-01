"""Google Workspace workbench tabs: Calendar, Gmail, Drive and Sheets, drawn from the
tool results of Google's per-user MCP servers and never by the model (Model B,
tool-results-as-a2ui).

Every per-user Google server (``auth.mode: per_user_google_oauth``) is offered
here automatically (``tools.mcp.registry`` tags its tools with
``{"kind": "google_workspace", "server_id": …}``). Each product has one tab,
updated in place, so a conversation about someone's week keeps one Calendar
tab rather than one per call:

* **Calendar** — an agenda grouped by day (times, where, video link, who is
  coming and the person's own answer), suggested free times, the calendar
  list, and a receipt for an event that was added, changed or answered.
* **Gmail** — a thread list (sender, subject, snippet, unread) and a reading
  view of one thread with quoted history trimmed.
* **Drive** — a file list (type, owner, last change, snippet), a file's
  details, the start of a file that was read, and a receipt for a saved file.
* **Sheets** — the cells read as a table, a spreadsheet's tabs, and what a
  write changed. The web app's grid keeps every tab read or written in the
  chat, with the changed cells marked (adk/a2ui_google_data.py).

A short "Earlier in this chat" list links what was shown before.

Rendered before the offload (``offload=True``): a long thread or file is still
offloaded for the model afterwards, but the tab is drawn from the full result.

Everything from Google is escaped before it goes into markdown (the Basic
catalog's ``Text`` renders markdown), and only http(s) links are made. The data
stays where the tool result already is (the session); retention follows the
tool results (design v6.46.0 §7).
"""

from __future__ import annotations

import json
import logging
import re
from datetime import UTC, date, datetime, timedelta
from typing import Any

from adk.a2ui_result_render import BASIC_CATALOG_ID, WORKSPACE_SURFACE_ID, register

logger = logging.getLogger(__name__)

KIND = "google_workspace"
CONFIG_KEY = "temp:a2ui_mcp_render"
TOOL_ARGS_KEY = "temp:_a2ui_tool_args"
TOOL_NAME_KEY = "temp:_a2ui_tool_name"

CALENDAR_TOOLS = [
    "list_calendars",
    "list_events",
    "get_event",
    "search_events",
    "suggest_time",
    "create_event",
    "update_event",
    "respond_to_event",
    "delete_event",
]
GMAIL_TOOLS = ["search_threads", "get_thread", "get_message", "list_labels", "list_drafts", "get_draft"]
DRIVE_TOOLS = [
    "search_files",
    "list_recent_files",
    "get_file_metadata",
    "read_file_content",
    "create_file",
    "copy_file",
    "update_file",
    "upload_file_revision",
    "trash_file",
]
SHEETS_TOOLS = [
    "get_spreadsheet",
    "get_values",
    "update_values",
    "append_values",
    "update_formulas",
    "update_spreadsheet",
    "insert_dimension",
]

PRODUCTS = {
    "calendar": {"server": "google-calendar", "surface": "google-calendar", "title": "Calendar"},
    "gmail": {"server": "google-gmail", "surface": "google-gmail", "title": "Gmail"},
    "drive": {"server": "google-drive", "surface": "google-drive", "title": "Drive"},
    "sheets": {"server": "google-sheets", "surface": "google-sheets", "title": "Sheets"},
}

_MAX_ROWS = 40
_MAX_AGENDA = 150
_MARKERS = ("●", "◆", "■", "▲", "★", "◼")
_MAX_HISTORY = 8
_MAX_SNIPPET = 220
_MAX_BODY = 1800
_MAX_FILE_TEXT = 2500
_MAX_MESSAGES = 12

_DASH = "\u2013"  # en dash, for time and date ranges
_MD_SPECIAL = re.compile(r"([\\`*_\[\]<>#|~])")


# --- small helpers -----------------------------------------------------------


def _esc(value: Any) -> str:
    """One line of plain text, safe inside markdown: no links, emphasis or HTML."""
    return _MD_SPECIAL.sub(r"\\\1", " ".join(str(value or "").split()))


def _esc_block(value: Any, limit: int) -> str:
    """Several lines of plain text, escaped, line breaks kept, cut at ``limit``."""
    text = str(value or "").replace("\r\n", "\n").strip()
    text = re.sub(r"\n{3,}", "\n\n", text)
    cut = len(text) > limit
    if cut:
        text = text[:limit].rsplit(" ", 1)[0]
    lines = [_MD_SPECIAL.sub(r"\\\1", line.rstrip()) for line in text.split("\n")]
    return "  \n".join(lines) + (" …" if cut else "")


def _url(value: Any) -> str:
    text = str(value or "")
    return text if text.startswith(("https://", "http://")) and " " not in text and ")" not in text else ""


def _link(label: str, url: Any) -> str:
    """``label`` is already escaped markdown."""
    href = _url(url)
    return f"[{label}]({href})" if href else label


def _code(value: Any) -> str:
    text = " ".join(str(value or "").split()).replace("`", "'")
    return f"`{text}`" if text else ""


def _join(*parts: str) -> str:
    return " · ".join(p for p in parts if p)


def _count(n: Any, noun: str, plural: str | None = None) -> str:
    if not isinstance(n, int):
        return ""
    return f"{n} {noun if n == 1 else (plural or noun + 's')}"


def _short(value: Any, limit: int = _MAX_SNIPPET) -> str:
    text = " ".join(str(value or "").split())
    return text if len(text) <= limit else text[: limit - 1].rsplit(" ", 1)[0] + " …"


def _parse_dt(value: Any) -> datetime | None:
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None


def _parse_date(value: Any) -> date | None:
    try:
        return date.fromisoformat(str(value)[:10])
    except (TypeError, ValueError):
        return None


def _day_label(day: date) -> str:
    return f"{day:%A} {day.day} {day:%B}"


def _short_date(value: Any) -> str:
    moment = _parse_dt(value)
    if moment is None:
        day = _parse_date(value)
        return f"{day.day} {day:%b %Y}" if day else ""
    return f"{moment.day} {moment:%b %Y, %H:%M}"


def _hm(moment: datetime) -> str:
    return f"{moment:%H:%M}"


# --- reading the MCP result --------------------------------------------------


def _payload(typed_result: Any) -> Any:
    """Google's structured result, else the JSON in the first text block, else None."""
    if not isinstance(typed_result, dict):
        return None
    for key in ("structuredContent", "structured_content"):
        if isinstance(typed_result.get(key), dict):
            return typed_result[key]
    for block in typed_result.get("content") or []:
        if isinstance(block, dict) and block.get("type") == "text":
            try:
                value = json.loads(block.get("text") or "")
            except (TypeError, ValueError):
                return None
            return value if isinstance(value, dict | list) else None
    return None


def _items(payload: Any, key: str) -> list[dict]:
    if isinstance(payload, dict) and isinstance(payload.get(key), list):
        return [x for x in payload[key] if isinstance(x, dict)]
    return []


def _state(tool_context: Any) -> Any:
    return getattr(tool_context, "state", None) if tool_context is not None else None


def _get(state: Any, key: str, default: Any = None) -> Any:
    if state is None:
        return default
    try:
        value = state.get(key, default)
    except Exception:  # pragma: no cover - defensive
        return default
    return default if value is None else value


def _put(state: Any, key: str, value: Any) -> None:
    if state is None:
        return
    try:
        state[key] = value
    except Exception as exc:  # pragma: no cover - defensive
        logger.warning("google tab: could not record %s (%s)", key, exc)


# A view is plain JSON (it is kept in session state for "Earlier in this chat"):
# {"key", "label", "url", "title", "subtitle", "notice", "sections": [{"heading", "rows"}],
#  "cards": [{"heading", "body"}], "empty"} — every string already markdown.


# --- Calendar ----------------------------------------------------------------

_RESPONSE = {"accepted": "Going", "declined": "Declined", "tentative": "Maybe", "needsAction": "Not answered"}
_EVENT_TYPES = {"outOfOffice": "Out of office", "focusTime": "Focus time", "workingLocation": "Working location"}


def _when_parts(event: dict) -> tuple[date | None, str, bool]:
    """(day the event starts, "14:00-15:00" / "All day" / "14:00 → 11 Dec 09:00", all_day)."""
    start, end = event.get("start") or {}, event.get("end") or {}
    if not isinstance(start, dict) or not isinstance(end, dict):
        return None, "", False
    if start.get("date"):
        first = _parse_date(start.get("date"))
        last = _parse_date(end.get("date"))
        if first and last and (last - first).days > 1:
            final = last - timedelta(days=1)
            return first, f"All day, until {final.day} {final:%b}", True
        return first, "All day", True
    begin, finish = _parse_dt(start.get("dateTime")), _parse_dt(end.get("dateTime"))
    if begin is None:
        return None, "", False
    if finish is None:
        return begin.date(), _hm(begin), False
    if finish.date() != begin.date():
        return begin.date(), f"{_hm(begin)} → {finish.day} {finish:%b} {_hm(finish)}", False
    return begin.date(), f"{_hm(begin)}{_DASH}{_hm(finish)}", False


def _person(principal: Any) -> str:
    if not isinstance(principal, dict):
        return ""
    return _esc(principal.get("displayName") or principal.get("email"))


def _event_lines(event: dict, *, with_day: bool = False) -> str:
    """One event as a list row: time and title, then where/how/who."""
    day, when, _ = _when_parts(event)
    title = _esc(event.get("summary")) or "(no title)"
    kind = _EVENT_TYPES.get(str(event.get("eventType") or ""))
    if kind and kind not in title:
        title = f"{title} ({kind.lower()})" if title != "(no title)" else kind
    if event.get("status") == "cancelled":
        title = f"~~{title}~~ (cancelled)"
    stamp = f"{_day_label(day)}, {when}" if with_day and day else when
    head = f"**{stamp}** {_link(title, event.get('htmlLink'))}" if stamp else _link(title, event.get("htmlLink"))
    calendars = event.get("_cal")
    if isinstance(calendars, list) and calendars:
        head += "  " + " ".join(_esc(c) for c in calendars)

    attendees = [a for a in event.get("attendees") or [] if isinstance(a, dict)]
    me = next((a for a in attendees if a.get("self")), None)
    others = [a for a in attendees if not a.get("self") and not a.get("resource")]
    going = sum(1 for a in others if a.get("responseStatus") == "accepted")
    video = _url(event.get("conferenceUrl")) or _url(event.get("hangoutLink"))
    location = str(event.get("location") or "")
    organizer = event.get("organizer") if isinstance(event.get("organizer"), dict) else {}
    details = _join(
        (_link("Place", location) if _url(location) else _esc(location)) if location else "",
        _link("Join video call", video) if video else "",
        f"{_count(len(others), 'guest')}, {going} going" if others else "",
        f"You: {_RESPONSE.get(str(me.get('responseStatus')), '')}"
        if me and me.get("responseStatus") in _RESPONSE and not me.get("organizer")
        else "",
        f"Organised by {_person(organizer)}" if organizer and not organizer.get("self") and _person(organizer) else "",
    )
    return f"{head}  \n{details}" if details else head


def _window(args: dict) -> list:
    """The [start, end] a Calendar call asked about. Google's tools name them
    startTime/endTime; timeMin/timeMax (the REST API's names) are accepted too."""
    return [args.get("startTime") or args.get("timeMin"), args.get("endTime") or args.get("timeMax")]


def _start_ts(event: dict) -> float:
    moment = _parse_dt((event.get("start") or {}).get("dateTime"))
    return moment.timestamp() if moment else 0.0


def _agenda_view(name: str, payload: Any, args: dict) -> dict | None:
    events = _items(payload, "events")[:_MAX_AGENDA]
    days: dict[date | None, list[dict]] = {}
    for event in events:
        day, _, all_day = _when_parts(event)
        days.setdefault(day, []).append({**event, "_all_day": all_day})
    sections = []
    for day in sorted(days, key=lambda d: d or date.max):
        items = sorted(days[day], key=lambda e: (not e["_all_day"], _start_ts(e)))
        heading = _day_label(day) if day else "Undated"
        sections.append({"heading": heading, "rows": [_event_lines(e) for e in items]})

    merged = payload.get("_calendars") if isinstance(payload, dict) else None
    if isinstance(merged, list) and merged:
        calendar_name = ", ".join(
            f"{c['marker']} {_esc(c['name'])}" if len(merged) > 1 else _esc(c["name"]) for c in merged
        )
    else:
        calendar_name = _esc(payload.get("summary")) if isinstance(payload, dict) else ""
    first, last = (_parse_dt(w) for w in _window(args))
    span = ""
    if first and last:
        final = last - timedelta(seconds=1)
        span = (
            _day_label(first.date())
            if final.date() == first.date()
            else f"{first.day} {first:%b} {_DASH} {final.day} {final:%b %Y}"
        )
    if name == "search_events":
        title = "Events found"
        subtitle = _join(_code(args.get("query") or args.get("q")), span)
    else:
        title = "Agenda"
        subtitle = _join(calendar_name, span)
    tz = payload.get("timeZone") if isinstance(payload, dict) else ""
    return {
        "key": f"agenda:{name}:{_window(args)[0] or ''}:{args.get('query', '')}",
        "label": f"{title} — {span or calendar_name or 'calendar'}"[:80],
        "url": "",
        "title": title,
        "subtitle": _join(subtitle, _count(len(events), "event"), _esc(tz)),
        "sections": sections,
        "empty": "Nothing in the calendar for this time.",
    }


def _event_view(name: str, payload: Any, args: dict) -> dict | None:
    if not isinstance(payload, dict) or not (payload.get("summary") or payload.get("start")):
        return None
    notice = {
        "create_event": "Added to your calendar.",
        "update_event": "Changed in your calendar.",
        "respond_to_event": "Your answer was sent.",
    }.get(name, "")
    attendees = [a for a in payload.get("attendees") or [] if isinstance(a, dict) and not a.get("resource")]
    guest_rows = [
        _join(
            _esc(a.get("displayName") or a.get("email")),
            _esc(a.get("email")) if a.get("displayName") else "",
            _RESPONSE.get(str(a.get("responseStatus")), ""),
            "optional" if a.get("optionalAttendee") else "",
            "organiser" if a.get("organizer") else "",
        )
        for a in attendees[:_MAX_ROWS]
    ]
    cards = []
    if payload.get("description"):
        cards.append({"heading": "Description", "body": _esc_block(payload.get("description"), _MAX_BODY)})
    title = _esc(payload.get("summary")) or "(no title)"
    return {
        "key": f"event:{payload.get('id', '')}",
        "label": title[:80],
        "url": _url(payload.get("htmlLink")),
        "title": _link(title, payload.get("htmlLink")),
        "notice": notice,
        "subtitle": _event_lines(payload, with_day=True).split("  \n", 1)[-1] if payload.get("start") else "",
        "detail": _when_detail(payload),
        "sections": [{"heading": f"Guests ({len(attendees)})", "rows": guest_rows}] if attendees else [],
        "cards": cards,
    }


def _when_detail(event: dict) -> str:
    day, when, _ = _when_parts(event)
    return f"**{_day_label(day)}**, {when}" if day else ""


def _calendars_view(payload: Any) -> dict | None:
    rows = [
        _join(f"**{_esc(c.get('summary') or c.get('id'))}**", _esc(c.get("timeZone")))
        + (f"  \n{_esc(_short(c.get('description')))}" if c.get("description") else "")
        for c in _items(payload, "calendars")[:_MAX_ROWS]
    ]
    return {
        "key": "calendars",
        "label": "Your calendars",
        "url": "",
        "title": "Your calendars",
        "subtitle": _count(len(rows), "calendar"),
        "sections": [{"heading": "Calendars", "rows": rows}],
        "empty": "No calendars.",
    }


def _slots_view(payload: Any, args: dict) -> dict | None:
    rows = []
    for slot in _items(payload, "timeSlots")[:_MAX_ROWS]:
        start = slot.get("start") if isinstance(slot.get("start"), dict) else {"dateTime": slot.get("startTime")}
        end = slot.get("end") if isinstance(slot.get("end"), dict) else {"dateTime": slot.get("endTime")}
        day, when, _ = _when_parts({"start": start, "end": end})
        if day:
            rows.append(f"**{_day_label(day)}**, {when}")
    omitted = payload.get("omittedAttendees") if isinstance(payload, dict) else None
    who = [str(a) for a in args.get("attendeeEmails") or args.get("attendees") or [] if isinstance(a, str)]
    return {
        "key": f"slots:{','.join(who)}:{_window(args)[0] or ''}",
        "label": "Free times",
        "url": "",
        "title": "Free times",
        "subtitle": _join(f"with {', '.join(_esc(w) for w in who)}" if who else "", _count(len(rows), "slot")),
        "notice": "Some people's calendars couldn't be checked: " + ", ".join(_esc(o) for o in omitted)
        if isinstance(omitted, list) and omitted
        else "",
        "sections": [{"heading": "Everyone is free", "rows": rows}],
        "empty": "No time found when everyone is free.",
    }


def _calendar_view(name: str, payload: Any, args: dict) -> dict | None:
    if name in ("list_events", "search_events"):
        return _agenda_view(name, payload, args)
    if name in ("get_event", "create_event", "update_event", "respond_to_event"):
        return _event_view(name, payload, args)
    if name == "list_calendars":
        return _calendars_view(payload)
    if name == "suggest_time":
        return _slots_view(payload, args)
    if name == "delete_event":
        return {
            "key": f"deleted:{args.get('eventId', '')}",
            "label": "Event deleted",
            "url": "",
            "title": "Event deleted",
            "notice": "The event was removed from your calendar.",
        }
    return None


# --- Gmail ---------------------------------------------------------------------

_QUOTED_HEADER = re.compile(r"^(On .{5,200}wrote:|-{2,}\s*Original Message\s*-{2,}|From: .+)$", re.IGNORECASE)


def _names(message: dict) -> dict[str, str]:
    return {
        str(n.get("emailAddress") or "").lower(): str(n.get("displayName") or "")
        for n in message.get("addressDisplayNames") or []
        if isinstance(n, dict)
    }


def _who(address: Any, names: dict[str, str]) -> str:
    raw = str(address or "")
    match = re.search(r"<([^>]+)>", raw)
    email = (match.group(1) if match else raw).strip()
    name = names.get(email.lower()) or (raw.split("<")[0].strip().strip('"') if match else "")
    return _esc(name or email)


def _who_list(addresses: Any, names: dict[str, str]) -> str:
    return ", ".join(_who(a, names) for a in (addresses or []) if a)


def _new_part(body: Any) -> str:
    """The new text of an email: quoted history and the reply header before it dropped."""
    lines = str(body or "").replace("\r\n", "\n").split("\n")
    kept: list[str] = []
    for line in lines:
        if _QUOTED_HEADER.match(line.strip()) and kept:
            break
        if line.lstrip().startswith(">"):
            continue
        kept.append(line)
    return "\n".join(kept).strip()


def _unread(message: dict) -> bool:
    return "UNREAD" in (message.get("labelIds") or [])


def _threads_view(payload: Any, args: dict) -> dict | None:
    rows = []
    threads = _items(payload, "threads")
    for thread in threads[:_MAX_ROWS]:
        messages = [m for m in thread.get("messages") or [] if isinstance(m, dict)]
        if not messages:
            continue
        first, latest = messages[0], messages[-1]
        names = _names(latest)
        subject = _esc(first.get("subject") or latest.get("subject")) or "(no subject)"
        count = thread.get("messageCount") if isinstance(thread.get("messageCount"), int) else len(messages)
        dot = "● " if any(_unread(m) for m in messages) else ""
        head = f"{dot}**{_who(latest.get('sender'), names)}** · {_short_date(latest.get('date'))}"
        line = _link(subject, thread.get("viewUrl") or latest.get("viewUrl")) + (f" ({count})" if count > 1 else "")
        snippet = _esc(_short(latest.get("snippet")))
        rows.append(f"{head}  \n{line}" + (f"  \n{snippet}" if snippet else ""))
    estimate = payload.get("resultCountEstimate") if isinstance(payload, dict) else None
    query = args.get("query") or args.get("q")
    return {
        "key": f"threads:{query or ''}",
        "label": f"Mail: {query}"[:80] if query else "Mail",
        "url": "",
        "title": "Mail found" if query else "Mail",
        "subtitle": _join(
            _code(query) if query else "",
            f"about {estimate}" if estimate and str(estimate) != str(len(rows)) else _count(len(rows), "thread"),
        ),
        "sections": [{"heading": "Threads", "rows": rows}],
        "empty": "No mail found.",
    }


def _message_card(message: dict) -> dict:
    names = _names(message)
    meta = [
        f"**{_who(message.get('sender'), names)}** · {_short_date(message.get('date'))}",
    ]
    if message.get("toRecipients"):
        meta.append(f"To: {_who_list(message.get('toRecipients'), names)}")
    if message.get("ccRecipients"):
        meta.append(f"Cc: {_who_list(message.get('ccRecipients'), names)}")
    files = [
        _esc(a.get("filename") or a.get("name"))
        for a in message.get("attachments") or []
        if isinstance(a, dict) and (a.get("filename") or a.get("name"))
    ]
    if files:
        meta.append("Attached: " + ", ".join(files))
    body = _new_part(message.get("plaintextBody")) or str(message.get("snippet") or "")
    text = "  \n".join(meta) + ("\n\n" + _esc_block(body, _MAX_BODY) if body else "")
    return {"heading": "", "body": text, "open": _url(message.get("viewUrl"))}


def _thread_view(name: str, payload: Any, args: dict) -> dict | None:
    if not isinstance(payload, dict):
        return None
    messages = _items(payload, "messages") if name == "get_thread" else [payload]
    if not messages:
        return None
    subject = _esc(messages[0].get("subject")) or "(no subject)"
    shown = messages[-_MAX_MESSAGES:]
    skipped = len(messages) - len(shown)
    url = payload.get("viewUrl") or messages[-1].get("viewUrl")
    return {
        "key": f"thread:{payload.get('id') or payload.get('threadId') or ''}",
        "label": subject[:80],
        "url": _url(url),
        "title": _link(subject, url),
        "subtitle": _join(
            _count(len(messages), "message"),
            f"latest {_short_date(messages[-1].get('date'))}" if len(messages) > 1 else "",
        ),
        "notice": f"{_count(skipped, 'earlier message')} not shown." if skipped else "",
        "cards": [_message_card(m) for m in shown],
    }


def _labels_view(payload: Any) -> dict | None:
    labels = _items(payload, "labels")
    rows = [
        _join(
            f"**{_esc(lab.get('name'))}**",
            f"{lab['threadsUnread']} unread"
            if isinstance(lab.get("threadsUnread"), int) and lab["threadsUnread"]
            else "",
            _count(lab.get("threadsTotal"), "thread"),
        )
        for lab in labels[:_MAX_ROWS]
        if lab.get("labelType") != "system" or lab.get("name") in ("INBOX", "STARRED", "IMPORTANT", "SENT")
    ]
    return {
        "key": "labels",
        "label": "Labels",
        "url": "",
        "title": "Labels",
        "sections": [{"heading": "Labels", "rows": rows}],
        "empty": "No labels.",
    }


def _drafts_view(payload: Any) -> dict | None:
    rows = []
    for draft in _items(payload, "drafts")[:_MAX_ROWS]:
        to = ", ".join(_esc(t) for t in draft.get("toRecipients") or [])
        rows.append(
            f"{_link(_esc(draft.get('subject')) or '(no subject)', draft.get('viewUrl'))}"
            f"  \n{_join(f'To {to}' if to else '', _short_date(draft.get('date')))}"
            + (f"  \n{_esc(_short(draft.get('snippet')))}" if draft.get("snippet") else "")
        )
    return {
        "key": "drafts",
        "label": "Drafts",
        "url": "",
        "title": "Drafts",
        "subtitle": _count(len(rows), "draft"),
        "sections": [{"heading": "Drafts", "rows": rows}],
        "empty": "No drafts.",
    }


def _gmail_view(name: str, payload: Any, args: dict) -> dict | None:
    if name == "search_threads":
        return _threads_view(payload, args)
    if name in ("get_thread", "get_message", "get_draft"):
        return _thread_view(name, payload, args)
    if name == "list_labels":
        return _labels_view(payload)
    if name == "list_drafts":
        return _drafts_view(payload)
    return None


# --- Drive ---------------------------------------------------------------------

_MIME = {
    "application/vnd.google-apps.document": "Google Doc",
    "application/vnd.google-apps.spreadsheet": "Google Sheet",
    "application/vnd.google-apps.presentation": "Google Slides",
    "application/vnd.google-apps.folder": "Folder",
    "application/vnd.google-apps.form": "Google Form",
    "application/vnd.google-apps.drawing": "Drawing",
    "application/vnd.google-apps.shortcut": "Shortcut",
    "application/pdf": "PDF",
    "text/plain": "Text",
    "text/markdown": "Markdown",
    "text/csv": "CSV",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document": "Word",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": "Excel",
    "application/vnd.openxmlformats-officedocument.presentationml.presentation": "PowerPoint",
}


def _file_type(item: dict) -> str:
    mime = str(item.get("mimeType") or "")
    if mime in _MIME:
        return _MIME[mime]
    if mime.startswith("image/"):
        return "Image"
    if mime.startswith("video/"):
        return "Video"
    ext = str(item.get("fileExtension") or "")
    return ext.upper() if ext else ""


def _size(value: Any) -> str:
    try:
        n = int(value)
    except (TypeError, ValueError):
        return ""
    for unit in ("bytes", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n} {unit}" if unit == "bytes" else f"{n:.1f} {unit}".replace(".0 ", " ")
        n /= 1024  # type: ignore[assignment]
    return ""  # pragma: no cover


def _file_row(item: dict) -> str:
    title = _esc(item.get("title") or item.get("name")) or "(untitled)"
    head = f"**{_link(title, item.get('viewUrl'))}**"
    owner = item.get("ownerName") or item.get("owner")
    who = item.get("lastModifyingUserName")
    meta = _join(
        _file_type(item),
        _esc(owner) if owner else "",
        f"changed {_short_date(item.get('modifiedTime'))}" + (f" by {_esc(who)}" if who and who != owner else "")
        if item.get("modifiedTime")
        else "",
        "starred" if item.get("starred") else "",
    )
    snippet = _esc(_short(item.get("contentSnippet")))
    return head + (f"  \n{meta}" if meta else "") + (f"  \n{snippet}" if snippet else "")


def _files_view(name: str, payload: Any, args: dict) -> dict | None:
    files = _items(payload, "files")
    query = args.get("query") or args.get("q")
    title = "Recent files" if name == "list_recent_files" else "Files found"
    return {
        "key": f"files:{name}:{query or ''}",
        "label": f"{title}: {query}"[:80] if query else title,
        "url": "",
        "title": title,
        "subtitle": _join(_code(query) if query else "", _count(len(files), "file")),
        "sections": [{"heading": "Files", "rows": [_file_row(f) for f in files[:_MAX_ROWS]]}],
        "empty": "No files found.",
    }


def _file_view(name: str, payload: Any, args: dict) -> dict | None:
    if not isinstance(payload, dict) or not (payload.get("title") or payload.get("id")):
        return None
    notice = {
        "create_file": "Saved to your Drive.",
        "copy_file": "Copied in your Drive.",
        "update_file": "Changed in your Drive.",
        "upload_file_revision": "New version saved.",
    }.get(name, "")
    title = _esc(payload.get("title")) or "(untitled)"
    owner = payload.get("ownerName") or payload.get("owner")
    rows = [
        r
        for r in (
            _join("Type", _file_type(payload)) if _file_type(payload) else "",
            _join("Owner", _esc(owner)) if owner else "",
            _join("Changed", _short_date(payload.get("modifiedTime")))
            + (f" by {_esc(payload.get('lastModifyingUserName'))}" if payload.get("lastModifyingUserName") else "")
            if payload.get("modifiedTime")
            else "",
            _join("Created", _short_date(payload.get("createdTime"))) if payload.get("createdTime") else "",
            _join("Size", _size(payload.get("fileSize"))) if _size(payload.get("fileSize")) else "",
            _join("Shared with you", _short_date(payload.get("sharedWithMeTime")))
            if payload.get("sharedWithMeTime")
            else "",
            "In a shared drive" if payload.get("sharedDriveId") else "",
            "Read-only" if payload.get("readOnly") else "",
        )
        if r
    ]
    cards = []
    if payload.get("description"):
        cards.append({"heading": "Description", "body": _esc_block(payload.get("description"), _MAX_BODY)})
    if payload.get("contentSnippet"):
        cards.append({"heading": "From the file", "body": _esc_block(payload.get("contentSnippet"), _MAX_BODY)})
    return {
        "key": f"file:{payload.get('id', '')}",
        "label": title[:80],
        "url": _url(payload.get("viewUrl")),
        "title": _link(title, payload.get("viewUrl")),
        "notice": notice,
        "sections": [{"heading": "Details", "rows": rows}] if rows else [],
        "cards": cards,
    }


def _content_view(payload: Any, args: dict) -> dict | None:
    if not isinstance(payload, dict):
        return None
    title = _esc(payload.get("title")) or "(untitled)"
    text = str(payload.get("fileContent") or "")
    threads = [t for t in payload.get("commentThreads") or [] if isinstance(t, dict)]
    cards = []
    if text:
        more = f"  \n\n_Showing the start: {len(text):,} characters in all._" if len(text) > _MAX_FILE_TEXT else ""
        cards.append({"heading": "Contents", "body": _esc_block(text, _MAX_FILE_TEXT) + more})
    if threads:
        cards.append({"heading": "Comments", "body": _count(len(threads), "comment thread") + " in this file."})
    return {
        "key": f"content:{args.get('fileId', '')}",
        "label": title[:80],
        "url": _url(payload.get("viewUrl")),
        "title": _link(title, payload.get("viewUrl")),
        "subtitle": "What the assistant read",
        "cards": cards,
        "empty": "The file has no text.",
    }


def _drive_view(name: str, payload: Any, args: dict) -> dict | None:
    if name in ("search_files", "list_recent_files"):
        return _files_view(name, payload, args)
    if name in ("get_file_metadata", "create_file", "copy_file", "update_file", "upload_file_revision"):
        return _file_view(name, payload, args)
    if name == "read_file_content":
        return _content_view(payload, args)
    if name == "trash_file":
        return {
            "key": f"trashed:{args.get('fileId', '')}",
            "label": "File moved to the bin",
            "url": "",
            "title": "File moved to the bin",
            "notice": "You can restore it from the bin in Google Drive for 30 days.",
        }
    return None


# --- Sheets --------------------------------------------------------------------

_SHEET_ROWS = 25
_SHEET_COLS = 10
_SHEET_CHANGES = {
    "update_values": "Cells changed",
    "append_values": "Rows added",
    "update_formulas": "Formulas set",
    "insert_dimension": "Rows or columns inserted",
    "update_spreadsheet": "Spreadsheet changed",
}


def _cell(value: Any) -> str:
    """A cell as Sheets shows it: TRUE/FALSE, 0 kept, nothing for an empty cell."""
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    return "" if value is None else str(value)


def _table(rows: list) -> str:
    """A small markdown table; every cell escaped plain text."""
    rows = [r for r in rows if isinstance(r, list)][:_SHEET_ROWS]
    width = min(max((len(r) for r in rows), default=0), _SHEET_COLS)
    if not width:
        return ""

    def line(row: list) -> str:
        cells = [_esc(_short(_cell(row[i] if i < len(row) else None), 60)) for i in range(width)]
        return "| " + " | ".join(c or " " for c in cells) + " |"

    return "\n".join([line(rows[0]), "|" + " --- |" * width, *(line(row) for row in rows[1:])])


def _sheets_view(name: str, payload: Any, args: dict) -> dict | None:
    content = (
        payload.get("content") if isinstance(payload, dict) and isinstance(payload.get("content"), dict) else payload
    )
    content = content if isinstance(content, dict) else {}
    book = str(args.get("spreadsheetId") or "")
    if name == "get_spreadsheet":
        title = _esc((content.get("properties") or {}).get("title")) or "Spreadsheet"
        tabs = [
            _join(f"**{_esc(p.get('title'))}**", _count((p.get("gridProperties") or {}).get("rowCount"), "row"))
            for p in (s.get("properties") or {} for s in content.get("sheets") or [] if isinstance(s, dict))
            if p.get("title")
        ]
        return {
            "key": f"book:{book}",
            "label": title[:80],
            "url": _url(content.get("spreadsheetUrl")),
            "title": _link(title, content.get("spreadsheetUrl")),
            "sections": [{"heading": "Tabs", "rows": tabs}],
            "empty": "No tabs.",
        }
    if name == "get_values":
        where = str(content.get("range") or args.get("range") or "")
        table = _table(content.get("values") or [])
        return {
            "key": f"values:{book}:{where}",
            "label": where[:80] or "Cells",
            "url": "",
            "title": _esc(where) or "Cells",
            "cards": [{"heading": "", "body": table}] if table else [],
            "empty": "These cells are empty.",
        }
    if name in _SHEET_CHANGES:
        updates = content.get("updates") if isinstance(content.get("updates"), dict) else {}
        where = updates.get("updatedRange") or content.get("updatedRange") or args.get("range") or ""
        rows = args.get("formulas") if name == "update_formulas" else args.get("values")
        table = _table(rows or []) if isinstance(rows, list) else ""
        return {
            "key": f"change:{book}:{where}:{name}",
            "label": _SHEET_CHANGES[name],
            "url": "",
            "title": _SHEET_CHANGES[name],
            "subtitle": _esc(where),
            "notice": "Done in your spreadsheet.",
            "cards": [{"heading": "What was written", "body": table}] if table else [],
        }
    return None


# --- drawing -------------------------------------------------------------------


class _Tree:
    """Flattened A2UI v0.9 components (same shape as the GitHub tab's)."""

    def __init__(self, surface_id: str) -> None:
        self.surface_id = surface_id
        self.components: list[dict[str, Any]] = []
        self._seq = 0

    def _id(self, prefix: str) -> str:
        self._seq += 1
        return f"{prefix}-{self._seq}"

    def text(self, text: str) -> str:
        # Never "caption": the SDK renders <caption>, which is only valid in a table.
        cid = self._id("t")
        self.components.append({"id": cid, "component": "Text", "text": text, "variant": "body"})
        return cid

    def column(self, children: list[str]) -> str:
        cid = self._id("col")
        self.components.append({"id": cid, "component": "Column", "children": children})
        return cid

    def list_(self, children: list[str]) -> str:
        cid = self._id("list")
        self.components.append({"id": cid, "component": "List", "children": children})
        return cid

    def card(self, child: str) -> str:
        cid = self._id("card")
        self.components.append({"id": cid, "component": "Card", "child": child})
        return cid

    def root(self, children: list[str]) -> None:
        self.components.append({"id": "root", "component": "Column", "children": children})

    def messages(self) -> list[dict[str, Any]]:
        sid = self.surface_id
        return [
            {"version": "v0.9", "createSurface": {"surfaceId": sid, "catalogId": BASIC_CATALOG_ID}},
            {"version": "v0.9", "updateComponents": {"surfaceId": sid, "components": self.components}},
        ]


def _draw(product: str, view: dict, history: list[dict]) -> list[dict[str, Any]]:
    tree = _Tree(PRODUCTS[product]["surface"])
    children: list[str] = []

    def heading(text: str, level: int = 3) -> str:
        return tree.text(f"{'#' * level} {text}")

    # h4 for the title, h3 for section labels (the quiet upper-case label style).
    header = [heading(view.get("title") or PRODUCTS[product]["title"], 4)]
    for key in ("subtitle", "detail"):
        if view.get(key):
            header.append(tree.text(view[key]))
    if view.get("notice"):
        header.append(tree.text(f"**{view['notice']}**"))
    children.append(tree.card(tree.column(header)))

    sections = view.get("sections") or []
    if not sections and not view.get("cards") and view.get("empty"):
        children.append(tree.text(view["empty"]))
    for section in sections:
        rows = section.get("rows") or []
        children.append(heading(_esc(section.get("heading"))))
        children.append(tree.list_([tree.text(r) for r in rows]) if rows else tree.text(view.get("empty") or "None."))

    for card in view.get("cards") or []:
        parts = [heading(_esc(card["heading"]))] if card.get("heading") else []
        parts.append(tree.text(card.get("body") or ""))
        if card.get("open"):
            parts.append(tree.text(_link("Open in Gmail", card["open"])))
        children.append(tree.card(tree.column(parts)))

    earlier = [h for h in history if h.get("key") != view.get("key")][-_MAX_HISTORY:]
    if earlier:
        children.append(heading("Earlier in this chat"))
        children.append(tree.list_([tree.text(_link(_esc(h.get("label")), h.get("url"))) for h in reversed(earlier)]))

    tree.root(children)
    return tree.messages()


_VIEWS = {"calendar": _calendar_view, "gmail": _gmail_view, "drive": _drive_view, "sheets": _sheets_view}


def _product_for(server_id: str) -> str | None:
    return next((p for p, meta in PRODUCTS.items() if meta["server"] == server_id), None)


def _config(tool_context: Any) -> dict:
    config = _get(_state(tool_context), CONFIG_KEY) or {}
    return config if isinstance(config, dict) else {}


_AGENDA_KEY = "google_calendar_agenda"
_NAMES_KEY = "google_calendar_names"
_EVENT_FIELDS = (
    "id",
    "summary",
    "start",
    "end",
    "htmlLink",
    "location",
    "conferenceUrl",
    "hangoutLink",
    "organizer",
    "status",
    "eventType",
)
_ATTENDEE_FIELDS = ("email", "displayName", "self", "responseStatus", "organizer", "resource", "optionalAttendee")


def _compact_event(event: dict) -> dict:
    """What the agenda draws, nothing more (it is kept in session state)."""
    kept = {k: event[k] for k in _EVENT_FIELDS if k in event}
    attendees = [a for a in event.get("attendees") or [] if isinstance(a, dict)]
    if attendees:
        kept["attendees"] = [{k: a[k] for k in _ATTENDEE_FIELDS if k in a} for a in attendees[:60]]
    return kept


def _remember_calendar_names(state: Any, payload: Any) -> None:
    names = {
        str(c.get("id")): str(c.get("summary") or c.get("id")) for c in _items(payload, "calendars") if c.get("id")
    }
    if names:
        _put(state, _NAMES_KEY, {**(_get(state, _NAMES_KEY, {}) or {}), **names})


def _overlaps(a: list, b: list) -> bool:
    """Do two [start, end] windows (ISO strings, either end may be missing) overlap?"""
    a0, a1, b0, b1 = (_aware(_parse_dt(x)) for x in (*a, *b))
    if not all((a0, a1, b0, b1)):
        return True  # an open window: treat as the same view
    return a0 < b1 and b0 < a1


def _aware(moment: datetime | None) -> datetime | None:
    """A bare date or local time compares as UTC, so mixed windows never raise."""
    return moment.replace(tzinfo=UTC) if moment and moment.tzinfo is None else moment


def _merge_agenda(state: Any, payload: Any, args: dict) -> tuple[dict, dict]:
    """Fold this calendar's events into the agenda already on the tab.

    Looking at several calendars for the same days builds ONE agenda: each
    calendar's events replace only its own earlier ones, an event that is on
    two calendars (an invitation to both) is shown once with both names, and
    a list for different dates starts a new agenda.
    """
    calendar_id = str(args.get("calendarId") or "primary")
    names = _get(state, _NAMES_KEY, {}) or {}
    summary = payload.get("summary") if isinstance(payload, dict) else ""
    name = str(names.get(calendar_id) or summary or calendar_id)
    window = _window(args)

    agenda = _get(state, _AGENDA_KEY) or {}
    previous = agenda.get("calendars") if isinstance(agenda, dict) else None
    if not isinstance(previous, dict) or not _overlaps(agenda.get("window") or [None, None], window):
        previous, agenda = {}, {"window": window}
    else:
        old0, old1 = agenda.get("window") or [None, None]
        early, late = datetime.max.replace(tzinfo=UTC), datetime.min.replace(tzinfo=UTC)
        first = min((w for w in (old0, window[0]) if w), key=lambda w: _aware(_parse_dt(w)) or early, default=None)
        last = max((w for w in (old1, window[1]) if w), key=lambda w: _aware(_parse_dt(w)) or late, default=None)
        agenda["window"] = [first, last]
    calendars = dict(previous)
    calendars[calendar_id] = {
        "name": name,
        "events": [_compact_event(e) for e in _items(payload, "events")[:_MAX_AGENDA]],
    }
    agenda["calendars"] = calendars
    _put(state, _AGENDA_KEY, agenda)

    order = list(calendars)
    legend = [{"name": calendars[c]["name"], "marker": _MARKERS[i % len(_MARKERS)]} for i, c in enumerate(order)]
    many = len(order) > 1
    merged: dict[str, dict] = {}
    for i, cid in enumerate(order):
        marker = f"{_MARKERS[i % len(_MARKERS)]} {calendars[cid]['name']}"
        for event in calendars[cid]["events"]:
            key = f"{event.get('id')}|{(event.get('start') or {}).get('dateTime') or (event.get('start') or {}).get('date')}"
            if key in merged:
                merged[key]["_cal"].append(marker)
            else:
                merged[key] = {**event, "_cal": [marker] if many else []}
    tz = payload.get("timeZone") if isinstance(payload, dict) else ""
    combined = {"events": list(merged.values()), "_calendars": legend, "timeZone": tz}
    return combined, {**args, "startTime": agenda["window"][0], "endTime": agenda["window"][1]}


def _transform(product: str):
    view_for = _VIEWS[product]
    view_key, history_key = f"google_{product}_view", f"google_{product}_history"

    def google_to_a2ui(typed_result: Any, tool_context: Any = None) -> list[dict[str, Any]] | None:
        if not isinstance(typed_result, dict) or typed_result.get("isError") or typed_result.get("error"):
            return None  # the model says what went wrong
        if typed_result.get("status") == "needs_approval":
            return None  # nothing happened yet; the chat's approval tray shows it
        state = _state(tool_context)
        name = str(_get(state, TOOL_NAME_KEY, "") or "")
        args = _get(state, TOOL_ARGS_KEY, {}) or {}
        args = args if isinstance(args, dict) else {}
        payload = _payload(typed_result)
        raw_payload, raw_args = payload, args
        try:
            if product == "calendar" and name == "list_calendars":
                _remember_calendar_names(state, payload)
            if product == "calendar" and name == "list_events":
                payload, args = _merge_agenda(state, payload, args)
            view = view_for(name, payload, args)
        except Exception:  # a surprise in Google's data must never break the turn
            logger.warning("google tab: could not draw %s", name, exc_info=True)
            return None
        if view is None:
            return None
        history = [h for h in (_get(state, history_key, []) or []) if isinstance(h, dict)]
        entry = {"key": view.get("key", ""), "label": view.get("label", ""), "url": view.get("url", "")}
        history = ([h for h in history if h.get("key") != entry["key"]] + [entry])[-(_MAX_HISTORY + 1) :]
        _put(state, view_key, {"key": view.get("key", "")})
        _put(state, history_key, history)
        messages = _draw(product, view, history)
        data = _data_model(product, state, name, raw_payload, raw_args)
        if data is not None:
            surface = PRODUCTS[product]["surface"]
            messages.append({"version": "v0.9", "updateDataModel": {"surfaceId": surface, "value": {"google": data}}})
        return messages

    google_to_a2ui.__name__ = f"google_{product}_to_a2ui"
    return google_to_a2ui


def _data_model(product: str, state: Any, name: str, payload: Any, args: dict) -> dict | None:
    """The structured data the web app's tabs draw (adk/a2ui_google_data.py)."""
    from adk import a2ui_google_data

    try:
        return a2ui_google_data.MODELS[product](state, name, payload, args)
    except Exception:  # the text tab still shows; never break the turn
        logger.warning("google tab: could not build the %s data for %s", product, name, exc_info=True)
        return None


def _matcher(product: str):
    server = PRODUCTS[product]["server"]

    def matches(tool_context: Any) -> bool:
        config = _config(tool_context)
        return config.get("kind") == KIND and config.get("server_id") == server

    return matches


def _meta(product: str):
    title = PRODUCTS[product]["title"]
    descriptions = {
        "calendar": "Your calendar as the assistant looked at it in this chat",
        "gmail": "Mail the assistant looked at in this chat",
        "drive": "Drive files the assistant looked at or saved in this chat",
        "sheets": "Spreadsheet cells the assistant read or changed in this chat",
    }

    def artifact(_typed_result: Any) -> dict[str, str]:
        return {"kind": f"google_{product}", "title": title, "description": descriptions[product]}

    return artifact


for _product, _tools in (
    ("calendar", CALENDAR_TOOLS),
    ("gmail", GMAIL_TOOLS),
    ("drive", DRIVE_TOOLS),
    ("sheets", SHEETS_TOOLS),
):
    register(
        _transform(_product),
        tool_names=_tools,
        name=f"google_{_product}",
        surface=PRODUCTS[_product]["surface"],
        artifact_meta=_meta(_product),
        context_matcher=_matcher(_product),
        offload=True,
    )

# Imported for its side effect (the registrations above) by adk.agent.
__all__ = ["CALENDAR_TOOLS", "DRIVE_TOOLS", "GMAIL_TOOLS", "KIND", "PRODUCTS", "SHEETS_TOOLS", "WORKSPACE_SURFACE_ID"]
