"""Google pre-flight: make the caller's Google token fresh before an agent turn — or end the turn politely.

Both agent-build paths call ``google_preflight_events`` after building the agent
and before streaming it: the chat path (``skills.skill_processor``) and the
action-triggered run (``protocols.a2ui_surface_action_run_routes`` — the second
build site, historically the one that gets forgotten).

Detection walks the BUILT agent tree — its tools, ``AgentTool`` delegates and
``sub_agents`` — for a per-user MCP toolset, so a Drive server reached through a
delegate is covered and the check can't drift from what ADK will actually call.

"Not connected" is a USER state, not a config error: it is answered with a
normal assistant reply (RUN_STARTED first, RUN_FINISHED last, per the AG-UI
contract) telling the user what to do — never the G42 500, never a raw
``TokenNotPreflighted`` mid-run. A missing ``mcp_servers`` doc is still G42.

Design: docs/design/v6.44.0/google-drive-per-user-oauth.md
"""

from __future__ import annotations

import logging
import uuid
from typing import Any

from ag_ui.core import (
    EventType,
    RunFinishedEvent,
    RunStartedEvent,
    TextMessageContentEvent,
    TextMessageEndEvent,
    TextMessageStartEvent,
)

from integrations.google_oauth.broker import ConnectionStatus, token_broker
from integrations.google_oauth.config import GoogleOAuthNotConfigured

logger = logging.getLogger(__name__)

SETTINGS_LINK = "[Connect Google](/settings)"

_MESSAGES: dict[ConnectionStatus, str] = {
    "not_connected": (
        f"To use {{products}}, connect your Google account first: {SETTINGS_LINK}. "
        "The assistant will only see what you can already open in Google."
    ),
    "revoked": f"Your Google connection has expired or was removed. Please reconnect it: {SETTINGS_LINK}.",
    "incomplete": (
        f"Your Google account is connected, but access to {{products}} wasn't granted. Reconnect and leave "
        f"the permission ticked: {SETTINGS_LINK}."
    ),
    "unavailable": "Google is temporarily unreachable. Please try again in a minute.",
}
_NOT_CONFIGURED_MESSAGE = (
    "Google isn't set up in this environment yet, so this skill can't reach it. Please let an admin know."
)


def _per_user_servers(tools: Any) -> set[str]:
    from tools.mcp.registry import TaggedMcpToolset

    return {
        tool.aitana_server_id
        for tool in (tools if isinstance(tools, list | tuple) else ())
        if isinstance(tool, TaggedMcpToolset) and tool.per_user
    }


def per_user_google_servers(agent: Any) -> tuple[set[str], set[str]]:
    """``(direct, delegated)``: per-user Google servers on ``agent`` itself, and on agents it can hand off to."""
    from google.adk.tools.agent_tool import AgentTool

    direct = _per_user_servers(getattr(agent, "tools", None))
    delegated: set[str] = set()
    seen: set[int] = {id(agent)}
    pending: list[Any] = []

    def children(node: Any) -> list[Any]:
        found: list[Any] = []
        tools = getattr(node, "tools", None)
        for tool in tools if isinstance(tools, list | tuple) else ():
            if isinstance(tool, AgentTool):
                found.append(tool.agent)
        sub_agents = getattr(node, "sub_agents", None)
        found.extend(sub_agents if isinstance(sub_agents, list | tuple) else ())
        return found

    pending.extend(children(agent))
    while pending:
        node = pending.pop()
        if id(node) in seen:
            continue
        seen.add(id(node))
        delegated |= _per_user_servers(getattr(node, "tools", None))
        pending.extend(children(node))
    return direct, delegated


def uses_per_user_google(agent: Any) -> bool:
    """True if any toolset reachable from ``agent`` calls a per-user Google MCP server."""
    direct, delegated = per_user_google_servers(agent)
    return bool(direct or delegated)


def _product_names(server_ids: set[str]) -> str:
    from integrations.google_oauth import products

    labels = [p.label for sid in sorted(server_ids) for p in products.products_on(sid)]
    if not labels:
        return "Google"
    return labels[0] if len(labels) == 1 else ", ".join(labels[:-1]) + " and " + labels[-1]


async def google_preflight_events(agent: Any, uid: str, *, thread_id: str, run_id: str) -> list[dict] | None:
    """``None`` = proceed with the turn. Otherwise the complete AG-UI event list to send instead.

    Only a skill that calls Google ITSELF is stopped here. A front door that can
    hand off to a Google skill must keep working for people who never connected
    Google: the token is still made fresh for the hand-off, and a Google tool
    reached without one answers "connect first" as its result (tools.mcp.google_tools).
    """
    direct, delegated = per_user_google_servers(agent)
    if not direct and not delegated:
        return None
    # Runs before the first event on the chat path, where an exception would be
    # a bare HTTP 500 — so every failure here ends as a visible reply instead.
    try:
        state = await token_broker.ensure_fresh(uid)
    except GoogleOAuthNotConfigured as exc:
        logger.error("google_oauth: preflight in an unconfigured env: %s", exc)
        return _reply_events(_NOT_CONFIGURED_MESSAGE, thread_id=thread_id, run_id=run_id) if direct else None
    except Exception:
        logger.exception("google_oauth: preflight failed uid=%s", uid)
        return _reply_events(_MESSAGES["unavailable"], thread_id=thread_id, run_id=run_id) if direct else None
    if not direct:
        return None
    from integrations.google_oauth import products

    status: ConnectionStatus = state.status
    if state.connected and not any(products.granted_tools(sid, state.scopes) for sid in direct):
        status = "incomplete"  # connected, but not for any product this skill uses
    if status == "connected":
        return None
    logger.info("google_oauth: preflight blocked uid=%s status=%s", uid, status)
    text = _MESSAGES[status].format(products=_product_names(direct))
    return _reply_events(text, thread_id=thread_id, run_id=run_id)


def _reply_events(text: str, *, thread_id: str, run_id: str) -> list[dict]:
    message_id = f"msg-{uuid.uuid4().hex[:8]}"
    events = [
        RunStartedEvent(type=EventType.RUN_STARTED, thread_id=thread_id, run_id=run_id),
        TextMessageStartEvent(type=EventType.TEXT_MESSAGE_START, message_id=message_id, role="assistant"),
        TextMessageContentEvent(type=EventType.TEXT_MESSAGE_CONTENT, message_id=message_id, delta=text),
        TextMessageEndEvent(type=EventType.TEXT_MESSAGE_END, message_id=message_id),
        RunFinishedEvent(type=EventType.RUN_FINISHED, thread_id=thread_id, run_id=run_id),
    ]
    # Same serialization as adk.agui.stream_agui_events, so the wire shape is identical.
    return [event.model_dump(by_alias=True, exclude_none=True) for event in events]
