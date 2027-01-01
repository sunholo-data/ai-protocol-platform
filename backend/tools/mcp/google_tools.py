"""How a per-user Google Workspace MCP tool runs.

The registry builds per-user Google servers as ordinary ``TaggedMcpToolset``s,
so ADK lists their tools and shows the model their schemas. The CALL is
replaced by :func:`runner`, which:

1. refuses arguments that would change sharing (``products.BLOCKED_ARGUMENTS``),
   and calls on a file the person has blocked (``file_choices``, Settings → Google);
2. takes the person's own token from the broker (refreshing it when the turn
   reached Google through a hand-off), and answers "connect first" as a tool
   result rather than failing the turn;
3. checks the person's grant covers the product the tool belongs to;
4. calls Google through ``workspace_mcp``, which keeps Google's approval
   requests (``InputRequiredResult``) that ADK would drop;
5. turns such a request into an approval (``workspace_approvals.prepare``) and
   tells the model only that it waits for the person;
6. turns a quota refusal from Google (429 / RESOURCE_EXHAUSTED) into a plain
   message saying which limit and when to try again (``quota``).

Every call logs one ``google_tool:`` line: server, tool, outcome, time taken,
session and the argument NAMES (never their values). A refusal or an error
from Google also logs its message (first 300 characters), so a failure the
person saw in chat can be found in the log.

Design: docs/design/v6.46.0/google-workspace-read-write.md (§3),
docs/design/v6.46.0/google-per-file-approvals.md
"""

from __future__ import annotations

import asyncio
import logging
import time
from types import SimpleNamespace
from typing import Any

from integrations.google_oauth import broker, file_choices, products, quota, workspace_approvals, workspace_mcp

log = logging.getLogger(__name__)

SETTINGS_LINK = "[Connect Google](/settings)"


def _session_id(tool_context: Any) -> str:
    invocation = getattr(tool_context, "_invocation_context", None)
    return str(getattr(getattr(invocation, "session", None), "id", "") or "")


async def _token(uid: str) -> tuple[str | None, frozenset[str]]:
    token_broker = broker.token_broker
    token = token_broker.access_token(uid)
    scopes = token_broker.granted_scopes(uid)
    if token is not None and scopes is not None:
        return token, scopes
    state = await token_broker.ensure_fresh(uid)
    if not state.connected:
        return None, frozenset()
    return token_broker.access_token(uid), state.scopes


def _result_text(result: Any) -> str:
    return " ".join(str(getattr(part, "text", "") or "") for part in getattr(result, "content", None) or [])


#: Outcomes logged as WARNING: the person saw a failure.
_FAILED = frozenset({"google_error", "unreachable", "quota", "lookup_failed", "cannot_ask"})


def _log_call(server_id: str, name: str, outcome: str, started: float, session_id: str, arguments: dict, detail: str):
    ms = int((time.monotonic() - started) * 1000)
    level = logging.WARNING if outcome in _FAILED else logging.INFO
    log.log(
        level,
        "google_tool: %s.%s outcome=%s ms=%d session=%s args=%s%s",
        server_id,
        name,
        outcome,
        ms,
        session_id or "-",
        ",".join(sorted(arguments)) or "-",
        f" detail={detail[:300]!r}" if detail else "",
    )


def runner(server_id: str, name: str, url: str = "", *, backend: bool = False):
    """The ``run_async`` for tool ``name`` on per-user Google server ``server_id`` (at ``url``).

    ``backend``: the platform's own call (``call_for_backend``), which may also
    use the product's backend-only tools. A model's call never may.
    """
    endpoint = url or products.SERVER_URLS[server_id]

    async def run_async(*, args: dict[str, Any] | None = None, tool_context: Any = None) -> Any:
        started = time.monotonic()
        arguments = dict(args or {})
        note = {"outcome": "ok", "detail": ""}
        out: Any = None
        try:
            out = await _call(arguments, tool_context, note)
        except Exception as exc:
            note.update(outcome="crashed", detail=type(exc).__name__)
            raise
        finally:
            if note["outcome"] != "ok" and not note["detail"] and isinstance(out, dict):
                note["detail"] = str(out.get("error") or "")  # the refusal the model was given
            _log_call(server_id, name, note["outcome"], started, _session_id(tool_context), arguments, note["detail"])
        return out

    async def _call(arguments: dict[str, Any], tool_context: Any, note: dict[str, str]) -> Any:
        uid = str(getattr(tool_context, "user_id", "") or "")
        product = products.product_for_tool(server_id, name)
        label = product.label if product else "Google"

        if name == "update_spreadsheet":
            refused = sorted(set(products.sheet_request_kinds(arguments)) & products.BLOCKED_SHEET_REQUESTS)
            if refused:
                note["outcome"] = "refused_sharing"
                return {
                    "error": f"Not sent: {', '.join(refused)} would change who can edit the spreadsheet, "
                    "which this assistant never does. Call again without them."
                }
        blocked = sorted(products.BLOCKED_ARGUMENTS.get(name, frozenset()) & set(arguments))
        if blocked:
            note["outcome"] = "refused_sharing"
            return {
                "error": f"Not sent: {', '.join(blocked)} would change who can see or share the file, "
                "which this assistant never does. Call again without them."
            }

        try:
            refused_files = await asyncio.to_thread(file_choices.blocked, uid, arguments)
            if refused_files:
                note["outcome"] = "blocked_file"
                return {"error": await asyncio.to_thread(file_choices.blocked_message, uid, refused_files)}
        except Exception:
            log.exception("google_tools: blocked-file lookup failed for %s.%s", server_id, name)
            note["outcome"] = "lookup_failed"
            return {"error": "Couldn't check your blocked files just now. Nothing was sent. Try again in a minute."}

        try:
            token, scopes = await _token(uid)
        except Exception:
            log.exception("google_tools: token lookup failed for %s", server_id)
            note["outcome"] = "unreachable"
            return {"error": "Google is temporarily unreachable. Try again in a minute."}
        if token is None:
            note["outcome"] = "not_connected"
            return {"error": f"Not connected to Google. Ask the person to connect it first: {SETTINGS_LINK}."}
        allowed = products.granted_tools(server_id, scopes)
        if backend:
            allowed = allowed + products.granted_backend_tools(server_id, scopes)
        if name not in allowed:
            note["outcome"] = "not_granted"
            return {
                "error": f"The person's Google connection doesn't include {label}. Ask them to reconnect "
                f"and allow it: {SETTINGS_LINK}."
            }

        session_id = _session_id(tool_context)
        try:
            approved = await asyncio.to_thread(
                workspace_approvals.take_result, uid, session_id, server_id, name, arguments
            )
        except Exception:
            log.exception("google_tools: approved-result lookup failed for %s.%s", server_id, name)
            approved = None
        if approved is not None:
            note["outcome"] = "approved_result"
            return approved

        write = products.is_write_tool(name)
        if write and workspace_approvals.write_approval_mode() == "always":
            note["outcome"] = "approval"
            return await workspace_approvals.prepare(
                uid=uid,
                session_id=session_id,
                server_id=server_id,
                url=endpoint,
                tool=name,
                args=arguments,
            )

        try:
            result = await workspace_mcp.call_tool(endpoint, token, name, arguments)
        except Exception as exc:
            code = getattr(getattr(exc, "error", None), "code", None) or getattr(exc, "code", None)
            log.warning("google_tools: %s.%s failed (%s %s)", server_id, name, type(exc).__name__, code)
            if quota.is_quota_refusal(exc):
                note["outcome"] = "quota"
                return {"error": await quota.refusal_message(server_id), "quota": True}
            if code == -32021:  # MissingRequiredClientCapability: our elicitation declaration broke
                log.error("google_tools: Google says this client can't take approvals; check workspace_mcp")
            note.update(outcome="unreachable", detail=f"{type(exc).__name__} {code}: {exc}")
            return {"error": f"{label} didn't answer this request. Nothing was changed. Try again in a minute."}

        if workspace_mcp.is_input_required(result):
            note["outcome"] = "approval"
            try:
                return await workspace_approvals.prepare(
                    uid=uid,
                    session_id=session_id,
                    server_id=server_id,
                    url=endpoint,
                    tool=name,
                    args=arguments,
                    google_result=result,
                )
            except workspace_approvals.CannotAsk as exc:
                note.update(outcome="cannot_ask", detail=str(exc))
                return {
                    "error": f"Google wants something this assistant can't ask for here. Nothing was changed. ({exc})"
                }

        if getattr(result, "is_error", False) and quota.is_quota_refusal(_result_text(result)):
            note["outcome"] = "quota"
            return {"error": await quota.refusal_message(server_id), "quota": True}
        if getattr(result, "is_error", False):
            note.update(outcome="google_error", detail=_result_text(result))
        if write and not getattr(result, "is_error", False):
            workspace_approvals.record_action(uid, server_id, name, arguments, "completed")
        return workspace_mcp.dump_result(result)

    run_async.__name__ = f"google_{name}"
    return run_async


async def call_for_backend(uid: str, server_id: str, name: str, args: dict[str, Any], session_id: str = "") -> Any:
    """Run a Google tool for this person from platform code (an import, a check).

    The same path as a model's call: blocked arguments and files, the grant,
    approvals (``session_id`` names the caller, so an approved result is picked
    up by the same caller's retry), quota and the log line. Returns what the
    model would get: Google's result dict, or ``{"error": ...}`` /
    ``{"status": "needs_approval", ...}``.
    """
    context = SimpleNamespace(user_id=uid, _invocation_context=SimpleNamespace(session=SimpleNamespace(id=session_id)))
    return await runner(server_id, name, backend=True)(args=args, tool_context=context)
