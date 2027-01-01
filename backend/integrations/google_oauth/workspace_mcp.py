"""Call one tool on a Google Workspace MCP server with a person's own token.

Google's hosted servers (Drive, Calendar, Gmail, …) speak MCP 2026-07-28. When
a call needs the person's approval, Google answers with an
``InputRequiredResult`` (a form elicitation plus an opaque ``requestState``
bound to the exact tool and arguments) instead of running it. ADK's ``McpTool``
drops that result type, so per-user Google tools are called through here
instead. The same function resumes an approved call later, outside any agent
turn, because the protocol keeps no session state: the retry carries the state.

Never log the token, the arguments or ``requestState``.

Design: docs/design/v6.46.0/google-workspace-read-write.md (§3)
"""

from __future__ import annotations

import logging
from typing import Any

from mcp.client import Client
from mcp.client.streamable_http import streamable_http_client
from mcp.shared._httpx_utils import create_mcp_http_client

logger = logging.getLogger(__name__)

# Google's servers answer 2026-07-28 (checked 2026-12-04). Pinning skips a
# `server/discover` probe on every call; the version carries the stateless
# input_required flow this module exists for.
PROTOCOL_VERSION = "2026-07-28"


async def _no_mid_call_elicitation(*_args: Any, **_kwargs: Any) -> Any:
    """Declares form elicitation (Google requires it) without ever answering one mid-call.

    In the stateless protocol Google returns ``InputRequiredResult`` rather than
    sending ``elicitation/create``. Should a server ask mid-call anyway, nobody
    has seen the prompt, so cancel it.
    """
    from mcp.types import ElicitResult

    return ElicitResult(action="cancel")


async def call_tool(
    url: str,
    access_token: str,
    name: str,
    arguments: dict[str, Any],
    *,
    input_responses: dict[str, Any] | None = None,
    request_state: str | None = None,
) -> Any:
    """Return Google's ``CallToolResult`` or ``InputRequiredResult``.

    Raises ``MCPError`` for a JSON-RPC error (e.g. 401 auth, -32021 missing
    capability) or the transport's own error. anyio task groups wrap these in an
    ``ExceptionGroup``; the single underlying error is raised instead.
    """
    try:
        return await _call(url, access_token, name, arguments, input_responses, request_state)
    except BaseExceptionGroup as group:
        raise _first_leaf(group) from None


def _first_leaf(group: BaseExceptionGroup) -> BaseException:
    for exc in group.exceptions:
        return _first_leaf(exc) if isinstance(exc, BaseExceptionGroup) else exc
    return group  # pragma: no cover - an empty group cannot be raised


async def _call(
    url: str,
    access_token: str,
    name: str,
    arguments: dict[str, Any],
    input_responses: dict[str, Any] | None,
    request_state: str | None,
) -> Any:
    http = create_mcp_http_client(headers={"Authorization": f"Bearer {access_token}"})
    async with http:
        transport = streamable_http_client(url, http_client=http)
        async with Client(
            transport,
            mode=PROTOCOL_VERSION,
            elicitation_callback=_no_mid_call_elicitation,
            cache=None,
        ) as client:
            kwargs: dict[str, Any] = {"allow_input_required": True}
            if input_responses is not None:
                kwargs["input_responses"] = input_responses
            if request_state is not None:
                kwargs["request_state"] = request_state
            return await client.session.call_tool(name, arguments, **kwargs)


def is_input_required(result: Any) -> bool:
    from mcp.types import InputRequiredResult

    return isinstance(result, InputRequiredResult)


def dump_result(result: Any) -> dict[str, Any]:
    """The dict ADK's McpTool would have returned for this result (same key names)."""
    try:
        from google.adk.tools.mcp_tool.mcp_tool import _dump_mcp_model

        dumped = _dump_mcp_model(result)
    except Exception:  # pragma: no cover - ADK internals moved
        dumped = result.model_dump(by_alias=True, exclude_none=True, mode="json")
    dumped.pop("resultType", None)
    return dumped


def result_text(result: Any, limit: int = 2000) -> str:
    """The text content of a result, joined and cut to ``limit`` characters."""
    parts = [getattr(block, "text", "") for block in (getattr(result, "content", None) or [])]
    text = "\n".join(p for p in parts if p).strip()
    return text if len(text) <= limit else text[: limit - 1] + "…"
