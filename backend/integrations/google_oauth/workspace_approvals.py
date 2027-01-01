"""Google Workspace writes as human-approval requests (``google-workspace:<ref>``).

When Google's MCP server wants a person to approve a write, it answers the
call with an ``InputRequiredResult``: a form asking for a choice such as
``ALLOW_ONCE`` and an opaque ``requestState`` bound to the exact tool and
arguments. ``prepare`` stores that, with a review written here from the stored
call (never by a model), as an ordinary approval request. The person decides
it on ``/approve/<id>``, from the CLI or from an MCP client, through
``adk.approvals``. ``decide`` then re-sends the same call to Google with the
state and the person's answer; Google refuses if anything changed.

With ``GOOGLE_WRITE_APPROVAL=always`` every write is prepared this way before
Google is called at all (no ``requestState`` yet). If Google then asks too, a
second request carries Google's own text: one decision never answers a prompt
the person did not see.

Design: docs/design/v6.46.0/google-workspace-read-write.md (§3, §4)
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import re
import time
import uuid
from typing import Any

from adk.approvals import ApprovalRequest, Approver, Receipt, Risk
from db.firestore import delete_document, get_document, query_documents, set_document, update_document
from integrations.google_oauth import crypto, file_choices, products, workspace_mcp

log = logging.getLogger(__name__)

KIND = "google-workspace"
COLLECTION = "google_workspace_approvals"
TTL_ENV = "GOOGLE_APPROVAL_TTL_SECONDS"
DEFAULT_TTL_SECONDS = 900
WRITE_APPROVAL_ENV = "GOOGLE_WRITE_APPROVAL"
ALLOW = "ALLOW_ONCE"
DENY = "DENY_ONCE"
# Google's standing answer for "this agent wants to read content from <person>".
# Offered for reads only: a standing yes never covers a write.
ALLOW_OWNER_ALWAYS = "ALLOW_OWNER_ALWAYS"
OWNER_ALWAYS = "owner_always"
OWNER_ALWAYS_LABEL = "Approve, and don't ask again for content from this person"
# Google's standing answer for "this file": later calls on the same file(s) run
# without asking, for up to 90 days. Reads and writes, never high-risk requests.
# We record each one (file_choices) and a person can block the file.
ALLOW_RESOURCE_ALWAYS = "ALLOW_RESOURCE_ALWAYS"
FILE_ALWAYS = "file_always"
FILE_ALWAYS_LABEL = "Approve, and don't ask again for this file (90 days)"
FILES_ALWAYS_LABEL = "Approve, and don't ask again for these files (90 days)"
_MAX_GOOGLE_MESSAGE = 2000
#: An approved result larger than this isn't kept for the caller's retry: a
#: Firestore document holds 1 MiB, and a downloaded file can be far bigger.
#: The receipt says to ask again instead.
MAX_STORED_RESULT_CHARS = 600_000
_ADDRESS_FIELDS = ("attendees", "attendeeEmails", "addedAttendees", "addedAttendeeEmails")
_EMAIL = re.compile(r"[A-Za-z0-9._%+'-]+@([A-Za-z0-9.-]+\.[A-Za-z]{2,})")


class CannotAsk(Exception):
    """Google asked for input this bridge cannot put to a person (not a form with an allow-once choice)."""


def write_approval_mode() -> str:
    """``google`` (default): approve what Google flags. ``always``: approve every write first."""
    mode = os.environ.get(WRITE_APPROVAL_ENV, "google").strip().lower()
    return "always" if mode == "always" else "google"


def _ttl() -> float:
    try:
        return float(os.environ.get(TTL_ENV) or DEFAULT_TTL_SECONDS)
    except ValueError:
        return float(DEFAULT_TTL_SECONDS)


def approval_url(approval_id: str) -> str:
    base = (os.environ.get("APP_BASE_URL") or "").strip().rstrip("/")
    return f"{base}/approve/{approval_id}"


# --------------------------------------------------------------------------- Google's question


def _schema_choices(schema: dict[str, Any]) -> tuple[str, list[str]] | None:
    """The form field offering ``ALLOW_ONCE``, and its choices (``enum`` or ``oneOf``/``anyOf`` consts)."""
    for name, prop in (schema.get("properties") or {}).items():
        if not isinstance(prop, dict):
            continue
        values: list[str] = [v for v in prop.get("enum") or [] if isinstance(v, str)]
        for option in (prop.get("oneOf") or []) + (prop.get("anyOf") or []):
            if isinstance(option, dict) and isinstance(option.get("const"), str):
                values.append(option["const"])
        if ALLOW in values:
            return str(name), values
    return None


def read_question(result: Any) -> dict[str, Any]:
    """What Google asks, from an ``InputRequiredResult``. Raises ``CannotAsk``."""
    requests = getattr(result, "input_requests", None) or {}
    state = getattr(result, "request_state", None)
    if len(requests) != 1 or not state:
        raise CannotAsk("Google asked for more than one approval at once, or sent no state to resume with.")
    ((key, request),) = requests.items()
    params = getattr(request, "params", None)
    message = getattr(params, "message", None)
    schema = getattr(params, "requested_schema", None)
    if getattr(request, "method", "") != "elicitation/create" or not isinstance(schema, dict) or not message:
        raise CannotAsk("Google asked for something other than an approval form.")
    found = _schema_choices(schema)
    if found is None:
        raise CannotAsk("Google's approval form offers no allow-once choice.")
    field, choices = found
    text = str(message).strip()
    if len(text) > _MAX_GOOGLE_MESSAGE:
        text = text[: _MAX_GOOGLE_MESSAGE - 1] + "…"
    return {"key": str(key), "field": field, "choices": choices, "message": text, "requestState": str(state)}


def _answer(question: dict[str, Any], choice: str) -> dict[str, Any]:
    from mcp.types import ElicitResult

    if choice not in question["choices"]:
        return {question["key"]: ElicitResult(action="decline")}
    return {question["key"]: ElicitResult(action="accept", content={question["field"]: choice})}


# --------------------------------------------------------------------------- review text and risk


def _addresses(args: dict[str, Any]) -> list[str]:
    found: list[str] = []
    for name in _ADDRESS_FIELDS:
        for match in _EMAIL.finditer(json.dumps(args.get(name) or [])):
            address = match.group(0).lower()
            if address not in found:
                found.append(address)
    return found


def _external(addresses: list[str]) -> list[str]:
    from auth import _operator_domains

    domains = {d.lower() for d in _operator_domains()}
    if not domains:
        return addresses  # can't tell inside from outside: treat every address as outside
    return [a for a in addresses if a.rsplit("@", 1)[-1] not in domains]


def risk_for(tool: str, args: dict[str, Any]) -> Risk:
    if tool in products.HIGH_RISK_TOOLS or _external(_addresses(args)):
        return "high"
    if tool == "update_spreadsheet" and set(products.sheet_request_kinds(args)) & products.HIGH_RISK_SHEET_REQUESTS:
        return "high"
    return "routine"


def _grid_size(rows: Any) -> str:
    """ "3 rows by 4 columns" for a list of rows."""
    if not isinstance(rows, list):
        return ""
    width = max((len(r) for r in rows if isinstance(r, list)), default=0)
    return f"{len(rows)} row{'s' if len(rows) != 1 else ''} by {width} column{'s' if width != 1 else ''}"


def _grid_preview(rows: Any, limit: int = 5) -> list[str]:
    """The first rows of a write, one line each, cells separated by " | "."""
    if not isinstance(rows, list):
        return []
    lines = [
        "  " + " | ".join(_quote("" if c is None else c, 40) for c in row)
        for row in rows[:limit]
        if isinstance(row, list)
    ]
    if len(rows) > limit:
        lines.append(f"  … and {len(rows) - limit} more row{'s' if len(rows) - limit != 1 else ''}")
    return lines


def _quote(value: Any, limit: int = 200) -> str:
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
    text = " ".join(text.split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


# update_spreadsheet requests that only change cell contents (the register sync's batch).
_CELL_REQUESTS = frozenset({"updateCells", "appendCells", "copyPaste"})


def _appended_rows(args: dict[str, Any]) -> int:
    return sum(
        len((r.get("appendCells") or {}).get("rows") or [])
        for r in args.get("requests") or []
        if isinstance(r, dict) and "appendCells" in r
    )


def _cell_text(cell: Any) -> str:
    value = (cell or {}).get("userEnteredValue") or {} if isinstance(cell, dict) else {}
    return "" if not value else str(next(iter(value.values())))


def _column(index: int) -> str:
    name = ""
    index += 1
    while index:
        index, rest = divmod(index - 1, 26)
        name = chr(65 + rest) + name
    return name


def _sheet_changes(args: dict[str, Any], limit: int = 5) -> list[str]:
    """ "- changes: updateCells (83), …" and the first cell updates, one line each."""
    counts: dict[str, int] = {}
    for kind in products.sheet_request_kinds(args):
        counts[kind] = counts.get(kind, 0) + 1
    lines = ["- changes: " + ", ".join(f"{k} ({n})" if n > 1 else k for k, n in counts.items())]
    shown = 0
    for request in args.get("requests") or []:
        update = request.get("updateCells") if isinstance(request, dict) else None
        if not isinstance(update, dict):
            continue
        if shown == limit:
            lines.append(f"  … and {counts.get('updateCells', 0) - limit} more cell changes")
            break
        where = update.get("range") or update.get("start") or {}
        row = int(where.get("startRowIndex", where.get("rowIndex", 0)) or 0) + 1
        col = _column(int(where.get("startColumnIndex", where.get("columnIndex", 0)) or 0))
        first = ((update.get("rows") or [{}])[0].get("values") or [{}])[0]
        lines.append(f"  {col}{row} (tab {where.get('sheetId', 0)}): {_quote(_cell_text(first), 60) or '(cleared)'}")
        shown += 1
    return lines


def title_for(tool: str, args: dict[str, Any]) -> str:
    guests = _addresses(args)
    with_guests = f" with {len(guests)} guest{'s' if len(guests) != 1 else ''}" if guests else ""
    if tool == "create_file":
        return f"Save “{_quote(args.get('title', 'untitled'), 80)}” to your Google Drive"
    if tool == "copy_file":
        return f"Copy a Drive file as “{_quote(args.get('title') or 'Copy', 80)}”"
    if tool == "update_file":
        return "Change a Drive file"
    if tool == "upload_file_revision":
        return "Replace the content of a Drive file"
    if tool == "trash_file":
        return "Move a Drive file to the bin"
    if tool == "create_event":
        return f"Add “{_quote(args.get('summary', 'event'), 80)}” to your calendar{with_guests}"
    if tool == "update_event":
        return f"Change a calendar event{with_guests}"
    if tool == "respond_to_event":
        return f"Reply “{_quote(args.get('responseStatus', ''), 40)}” to a calendar invitation"
    if tool == "delete_event":
        return "Delete a calendar event"
    where = _quote(args.get("range") or "", 60)
    if tool == "update_values":
        return f"Change cells {where} in a spreadsheet" if where else "Change cells in a spreadsheet"
    if tool == "append_values":
        rows = args.get("values") if isinstance(args.get("values"), list) else []
        return f"Add {len(rows)} row{'s' if len(rows) != 1 else ''} to a spreadsheet"
    if tool == "update_formulas":
        return f"Set formulas in {where}" if where else "Set formulas in a spreadsheet"
    if tool == "insert_dimension":
        what = "columns" if str(args.get("dimension", "")).upper() == "COLUMNS" else "rows"
        return f"Insert {what} in a spreadsheet"
    if tool == "update_spreadsheet":
        kinds = products.sheet_request_kinds(args)
        if set(kinds) & products.HIGH_RISK_SHEET_REQUESTS:
            return "Delete part of a spreadsheet"
        if kinds and set(kinds) <= _CELL_REQUESTS:
            cells, rows = kinds.count("updateCells"), _appended_rows(args)
            parts = [f"change {cells} cell{'s' if cells != 1 else ''}"] if cells else []
            parts += [f"add {rows} row{'s' if rows != 1 else ''}"] if rows else []
            return (" and ".join(parts) or "copy cells").capitalize() + " in a spreadsheet"
        return f"Change a spreadsheet's layout or formatting ({len(kinds)} change{'s' if len(kinds) != 1 else ''})"
    return f"Run {tool} in Google"


def review_for(tool: str, args: dict[str, Any], google_message: str | None) -> str:
    lines: list[str] = []
    if google_message:
        lines.append("Google asks:")
        lines.extend(f"> {line}" if line else ">" for line in google_message.splitlines())
        lines.append("")
    sent: list[str] = []
    guests = _addresses(args)
    for name, value in args.items():
        if name in _ADDRESS_FIELDS or value in (None, "", [], {}):
            continue
        if name in ("textContent", "base64Content", "content"):
            size = len(value) if isinstance(value, str) else 0
            sent.append(f"- {name}: {size:,} characters of content")
            continue
        if name in ("values", "formulas") and isinstance(value, list):
            sent.append(f"- {name}: {_grid_size(value)}")
            sent.extend(_grid_preview(value))
            continue
        if name == "requests" and isinstance(value, list):
            sent.extend(_sheet_changes(args))
            continue
        sent.append(f"- {name}: {_quote(value)}")
    if guests:
        outside = set(_external(guests))
        sent.append(
            "- guests: " + ", ".join(f"{g}{' (outside your organisation)' if g in outside else ''}" for g in guests)
        )
    if sent:
        lines.append("What will be sent to Google:")
        lines.extend(sent)
        lines.append("")
    if products.is_write_tool(tool):
        lines.append("Approving does this once. Nothing else is changed.")
    else:
        lines.append("This only reads. Approving lets the assistant see the answer; nothing is changed.")
    return "\n".join(lines)


def _digest(row: dict[str, Any]) -> str:
    payload = {
        "serverId": row["serverId"],
        "url": row.get("url"),
        "tool": row["tool"],
        "args": row["args"],
        "googleMessage": row.get("googleMessage"),
        "stateHash": hashlib.sha256(str(row.get("requestState") or "").encode()).hexdigest(),
    }
    return hashlib.sha256(json.dumps(payload, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


# --------------------------------------------------------------------------- prepare


async def prepare(
    *,
    uid: str,
    session_id: str,
    server_id: str,
    tool: str,
    args: dict[str, Any],
    url: str = "",
    google_result: Any | None = None,
) -> dict[str, Any]:
    """Store a pending approval for ``tool(args)``; return what the model is told.

    ``google_result`` is Google's ``InputRequiredResult``, or ``None`` when the
    deployment approves every write before calling Google. Raises ``CannotAsk``.
    """
    question = read_question(google_result) if google_result is not None else None
    now = time.time()
    row: dict[str, Any] = {
        "ownerUid": uid,
        "sessionId": session_id,
        "serverId": server_id,
        "url": url or products.SERVER_URLS[server_id],
        "tool": tool,
        "args": args,
        "question": {k: v for k, v in question.items() if k not in ("requestState", "message")} if question else None,
        "googleMessage": question["message"] if question else None,
        "requestState": question["requestState"] if question else None,
        "risk": risk_for(tool, args),
        "title": title_for(tool, args),
        "review": review_for(tool, args, question["message"] if question else None),
        "state": "pending",
        "createdAt": now,
        "expiresAt": now + _ttl(),
    }
    row["digest"] = _digest(row)
    ref = uuid.uuid4().hex
    await asyncio.to_thread(set_document, COLLECTION, ref, row)
    approval_id = f"{KIND}:{ref}"
    log.info("google_workspace: %s on %s waits for approval %s (risk %s)", tool, server_id, approval_id, row["risk"])
    return {
        "status": "needs_approval",
        "approval_id": approval_id,
        "approve_url": approval_url(approval_id),
        "title": row["title"],
        "message": (
            "Nothing has been done yet: Google wants the person to approve this first. The chat shows them an "
            "approval card; mention approve_url in case they need it, and stop here. Once they say they have "
            "approved, call this same tool with exactly the same arguments ONCE: it returns the approved result "
            "without asking again. If they declined, don't retry. Never try another tool for the same action."
        ),
    }


# --------------------------------------------------------------------------- provider


def _offers_file_always(row: dict[str, Any]) -> bool:
    """Google offered "always for this file", the call names a file, and it isn't high risk."""
    question = row.get("question") or {}
    return (
        ALLOW_RESOURCE_ALWAYS in (question.get("choices") or [])
        and row.get("risk") != "high"
        and bool(file_choices.file_ids(dict(row.get("args") or {})))
    )


def _request(ref: str, row: dict[str, Any]) -> ApprovalRequest:
    state = str(row.get("state") or "pending")
    if state == "pending" and float(row.get("expiresAt") or 0) <= time.time():
        state = "expired"
    question = row.get("question") or {}
    options: tuple[dict[str, str], ...] = ()
    if state == "pending" and _offers_file_always(row):
        files = file_choices.file_ids(dict(row.get("args") or {}))
        options += ({"key": FILE_ALWAYS, "label": FILE_ALWAYS_LABEL if len(files) == 1 else FILES_ALWAYS_LABEL},)
    if (
        state == "pending"
        and ALLOW_OWNER_ALWAYS in (question.get("choices") or [])
        and not products.is_write_tool(str(row.get("tool") or ""))
    ):
        options += ({"key": OWNER_ALWAYS, "label": OWNER_ALWAYS_LABEL},)
    return ApprovalRequest(
        id=f"{KIND}:{ref}",
        owner_uid=str(row.get("ownerUid") or ""),
        session_id=str(row.get("sessionId") or ""),
        risk="high" if row.get("risk") == "high" else "routine",
        title=str(row.get("title") or ""),
        review=str(row.get("review") or ""),
        digest=str(row.get("digest") or ""),
        expires_at=float(row.get("expiresAt") or 0),
        state=state,
        options=options,
    )


_GOOGLE_REFUSALS = {
    "UserDeniedAction": "Google recorded that you declined.",
    "AdminPolicyBlock": "Your Workspace admin blocks this for agents.",
}


def _refusal_text(result: Any) -> str:
    text = workspace_mcp.result_text(result, 500)
    for code, friendly in _GOOGLE_REFUSALS.items():
        if code in text:
            return friendly
    return f"Google refused: {text}" if text else "Google refused the request."


async def _owner_token(uid: str) -> str | None:
    from integrations.google_oauth.broker import token_broker

    state = await token_broker.ensure_fresh(uid)
    return token_broker.access_token(uid) if state.connected else None


class GoogleWorkspaceApprovals:
    kind = KIND

    def pending(self, uid: str, session_id: str | None) -> list[ApprovalRequest]:
        rows = query_documents(COLLECTION, filters=[("ownerUid", "==", uid), ("state", "==", "pending")], limit=50)
        found = [_request(str(r["__id"]), r) for r in rows]
        return [r for r in found if r.state == "pending" and session_id in (None, r.session_id)]

    def get(self, ref: str, uid: str) -> ApprovalRequest | None:
        row = get_document(COLLECTION, ref)
        if row is None or row.get("ownerUid") != uid:
            return None
        return _request(ref, row)

    async def decide(
        self, ref: str, digest: str, decision: str, approver: Approver, option: str | None = None
    ) -> Receipt:
        row = await asyncio.to_thread(get_document, COLLECTION, ref)
        if row is None:
            return Receipt(state="failed", message="This request is gone.")
        if row.get("state") != "pending":
            return Receipt(state=str(row.get("state")), message=f"This request is already {row.get('state')}.")
        claim = uuid.uuid4().hex
        await asyncio.to_thread(update_document, COLLECTION, ref, {"state": "executing", "claim": claim})
        again = await asyncio.to_thread(get_document, COLLECTION, ref) or {}
        if again.get("claim") != claim:
            return Receipt(state="executing", message="This request is already being decided.")
        payload: dict[str, Any] | None = None
        if decision == "approve":
            receipt, payload = await self._approve(row, option)
        else:
            receipt = await self._cancel(row)
        now = time.time()
        update: dict[str, Any] = {
            "state": receipt.state,
            "outcome": receipt.message,
            "decidedAt": now,
            "requestState": None,
        }
        if payload is not None:
            # Kept, encrypted to the owner, only until the agent's same call
            # picks it up (take_result) or the TTL passes. Never shown elsewhere.
            text = json.dumps(payload, ensure_ascii=False)
            if len(text) > MAX_STORED_RESULT_CHARS:
                log.info("google_workspace: approved result of %s is %d chars; not kept", row.get("tool"), len(text))
                update["outcome"] = receipt.message + " The result is too large to keep here, so ask again to fetch it."
            else:
                update["callKey"] = call_key(str(row["serverId"]), str(row["tool"]), dict(row["args"]))
                update["resultEnc"] = crypto.encrypt(text, uid=str(row["ownerUid"]))
                update["resultUntil"] = now + _ttl()
        await asyncio.to_thread(update_document, COLLECTION, ref, update)
        return receipt

    async def _cancel(self, row: dict[str, Any]) -> Receipt:
        question = row.get("question")
        if question and row.get("requestState"):
            # Tell Google the person declined, so its own records agree. Best effort.
            try:
                token = await _owner_token(str(row["ownerUid"]))
                if token:
                    url = str(row.get("url") or products.SERVER_URLS[str(row["serverId"])])
                    await workspace_mcp.call_tool(
                        url,
                        token,
                        str(row["tool"]),
                        dict(row["args"]),
                        input_responses=_answer(question, DENY),
                        request_state=str(row["requestState"]),
                    )
            except Exception as exc:
                log.info("google_workspace: telling Google about a decline failed: %s", type(exc).__name__)
        return Receipt(state="cancelled", message="Cancelled. Nothing was changed in Google.")

    async def _approve(self, row: dict[str, Any], option: str | None = None) -> tuple[Receipt, dict[str, Any] | None]:
        """Re-send the stored call with the person's answer: the receipt, and Google's result when it ran."""
        uid, server_id, tool = str(row["ownerUid"]), str(row["serverId"]), str(row["tool"])
        args = dict(row["args"])
        url = str(row.get("url") or products.SERVER_URLS.get(server_id) or "")
        if not url or tool not in products.server_tools(server_id):
            return Receipt(
                state="failed", message="This Google action is no longer enabled here. Nothing was changed."
            ), None
        token = await _owner_token(uid)
        if not token:
            return Receipt(
                state="failed", message="Your Google connection is missing or expired. Reconnect it in Settings."
            ), None
        if file_choices.blocked(uid, args):
            return Receipt(
                state="failed", message=file_choices.blocked_message(uid, file_choices.blocked(uid, args))
            ), None
        question = row.get("question")
        choice = ALLOW
        if option == FILE_ALWAYS:
            if not question or not _offers_file_always(row):
                return Receipt(state="failed", message="Google didn't offer that choice. Nothing was changed."), None
            choice = ALLOW_RESOURCE_ALWAYS
        elif option == OWNER_ALWAYS:
            if (
                not question
                or ALLOW_OWNER_ALWAYS not in (question.get("choices") or [])
                or products.is_write_tool(tool)
            ):
                return Receipt(state="failed", message="Google didn't offer that choice. Nothing was changed."), None
            choice = ALLOW_OWNER_ALWAYS
        try:
            if question and row.get("requestState"):
                result = await workspace_mcp.call_tool(
                    url,
                    token,
                    tool,
                    args,
                    input_responses=_answer(question, choice),
                    request_state=str(row["requestState"]),
                )
            else:
                result = await workspace_mcp.call_tool(url, token, tool, args)
        except Exception as exc:
            log.warning("google_workspace: %s failed at Google: %s", tool, type(exc).__name__)
            return Receipt(
                state="failed", message="Google could not be reached or refused the request. Nothing was changed."
            ), None
        if workspace_mcp.is_input_required(result):
            if question:
                return Receipt(
                    state="failed", message="Google asked again after your approval. Nothing was changed."
                ), None
            try:
                follow_up = await prepare(
                    uid=uid,
                    session_id=str(row.get("sessionId") or ""),
                    server_id=server_id,
                    url=url,
                    tool=tool,
                    args=args,
                    google_result=result,
                )
            except CannotAsk as exc:
                return Receipt(state="failed", message=f"{exc} Nothing was changed."), None
            return Receipt(
                state="needs_approval",
                message=f"Google asks you to confirm this too: {follow_up['approve_url']}",
                details={"approval_id": follow_up["approval_id"]},
            ), None
        if getattr(result, "is_error", False):
            return Receipt(state="failed", message=_refusal_text(result)), None
        write = products.is_write_tool(tool)
        if write:
            record_action(uid, server_id, tool, args, "completed")
        title = row.get("title") or tool
        message = f"Done: {title}." if write else "Approved. The assistant can read the answer now."
        if choice == ALLOW_OWNER_ALWAYS:
            message += " Google won't ask again for content from this person."
        if choice == ALLOW_RESOURCE_ALWAYS:
            file_choices.record_allowed(uid, server_id, tool, args, row.get("googleMessage"))
            message += (
                " Google won't ask again for this file for up to 90 days. "
                "You can block it any time in Settings → Google."
            )
        return Receipt(state="completed", message=message), workspace_mcp.dump_result(result)


def call_key(server_id: str, tool: str, args: dict[str, Any]) -> str:
    """Identifies one exact call: the same server, tool and arguments."""
    payload = json.dumps({"s": server_id, "t": tool, "a": args}, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(payload.encode()).hexdigest()


def take_result(uid: str, session_id: str, server_id: str, tool: str, args: dict[str, Any]) -> dict[str, Any] | None:
    """The result of this exact call if the person approved it in this chat; given out once.

    After approving on the card, the agent repeats the call to see the answer.
    Without this, Google would just ask again (each approval covers one call),
    and a repeated write would run twice.
    """
    if not uid or not session_id:
        return None
    key = call_key(server_id, tool, args)
    rows = query_documents(COLLECTION, filters=[("ownerUid", "==", uid), ("callKey", "==", key)], limit=20)
    now = time.time()
    for row in sorted(rows, key=lambda r: float(r.get("decidedAt") or 0), reverse=True):
        if row.get("sessionId") != session_id or not row.get("resultEnc"):
            continue
        ref = str(row["__id"])
        update_document(COLLECTION, ref, {"resultEnc": None, "resultUntil": None})
        if float(row.get("resultUntil") or 0) <= now:
            continue
        try:
            return json.loads(crypto.decrypt(str(row["resultEnc"]), uid=uid))
        except (crypto.DecryptionError, ValueError):
            log.warning("google_workspace: stored result for %s unreadable; asking again", ref)
            return None
    return None


def forget_user(uid: str) -> int:
    """Delete every approval this person has (on disconnect): no Google data stays behind."""
    rows = query_documents(COLLECTION, filters=[("ownerUid", "==", uid)], limit=1000)
    for row in rows:
        delete_document(COLLECTION, str(row["__id"]))
    return len(rows)


# --------------------------------------------------------------------------- audit


ACTIONS_COLLECTION = "google_workspace_actions"
_TARGET_FIELDS = ("fileId", "eventId", "parentId", "calendarId", "spreadsheetId", "range")


def record_action(uid: str, server_id: str, tool: str, args: dict[str, Any], outcome: str) -> None:
    """Audit one Google write: who, which tool, which target. No content. Never raises."""
    try:
        set_document(
            ACTIONS_COLLECTION,
            uuid.uuid4().hex,
            {
                "uid": uid,
                "serverId": server_id,
                "tool": tool,
                "target": {k: str(args[k]) for k in _TARGET_FIELDS if args.get(k)},
                "outcome": outcome,
                "at": time.time(),
            },
        )
    except Exception:
        log.exception("google_workspace: audit write failed for %s", tool)


def register() -> None:
    from adk.approvals import register_provider

    register_provider(GoogleWorkspaceApprovals())
