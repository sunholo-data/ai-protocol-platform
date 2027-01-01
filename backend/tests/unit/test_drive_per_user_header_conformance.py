"""ADK-contract guard C8: a per-user MCP server must reach the wire with the CALLER's own bearer.

The Drive per-user seam rides ADK for LISTING (``McpToolset`` calls
``header_provider(readonly_context)`` with the requesting user's context) and, since
v6.46.0, our own bridge for CALLS (``tools.mcp.google_tools`` → ``workspace_mcp``, which
keeps Google's approval requests). A wrong-but-plausible implementation passes every
shallow test and still dials Google with no bearer, or with another user's. So this
drives the REAL ``Runner`` with a stub model that calls a Drive tool, against a
loopback MCP server that records the ``Authorization`` header it actually received.

Hermetic: the "Drive" server is an in-process MCPServer (mcp 2.x) on 127.0.0.1 — no Google, no
Firestore. Part of ``make adk-conformance``; see docs/design/v6.17.0/adk-contract-checklist.md.
Design: docs/design/v6.44.0/google-drive-per-user-oauth.md (§ Testing Strategy).
"""

from __future__ import annotations

import inspect
import threading
import time

import pytest
import uvicorn
from google.adk.agents import LlmAgent
from google.adk.models.base_llm import BaseLlm
from google.adk.models.llm_response import LlmResponse
from google.adk.runners import Runner
from google.adk.sessions import InMemorySessionService
from google.adk.tools.mcp_tool.mcp_toolset import McpToolset
from google.genai import types
from mcp.server.mcpserver import MCPServer  # mcp 2.x (FastMCP in 1.x)

import db.firestore as fs
from db.firestore_inmemory import InMemoryFirestoreClient
from integrations.google_oauth import broker as broker_module
from integrations.google_oauth.broker import TokenBroker, _CachedToken
from integrations.google_oauth.products import DRIVE_READONLY
from tools.mcp import registry

pytestmark = pytest.mark.adk_contract

_READ_ALLOWLIST = ["search_files", "read_file_content"]
_SEARCH_RESULT = "found: Q3 contract.pdf"

# Every (method, Authorization) pair the fake Drive server received, in order.
_WIRE: list[tuple[str, str | None]] = []
# Tool names the stub model was offered, per model call.
_OFFERED: list[list[str]] = []


# ─── the fake Drive MCP server ───────────────────────────────────────────────


def _drive_server_app():
    mcp = MCPServer("fake-drive")  # stateful, like the hosted server: GET stream + DELETE teardown too

    @mcp.tool()
    def search_files(query: str) -> str:
        """Search the caller's Drive."""
        return _SEARCH_RESULT

    @mcp.tool()
    def read_file_content(file_id: str) -> str:
        """Read one file."""
        return "contents"

    @mcp.tool()
    def create_file(name: str) -> str:
        """A write tool the hosted server also exposes — must never reach the model."""
        raise AssertionError("create_file must be filtered out by tool_filter")

    inner = mcp.streamable_http_app()

    async def recording_app(scope, receive, send):
        if scope["type"] == "http":
            headers = {k.decode().lower(): v.decode() for k, v in scope["headers"]}
            _WIRE.append((scope["method"], headers.get("authorization")))
        await inner(scope, receive, send)

    return recording_app


@pytest.fixture(scope="module")
def drive_url():
    # port=0: the OS picks a free port at bind time — no window for another process to take it.
    server = uvicorn.Server(uvicorn.Config(_drive_server_app(), host="127.0.0.1", port=0, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 10
    while not server.started:
        if time.monotonic() > deadline:
            raise RuntimeError("fake Drive MCP server did not start")
        time.sleep(0.02)
    port = server.servers[0].sockets[0].getsockname()[1]
    yield f"http://127.0.0.1:{port}/mcp"
    server.should_exit = True
    thread.join(timeout=5)


# ─── the seam under test ─────────────────────────────────────────────────────


class _RecordingBroker(TokenBroker):
    """The real broker's ``headers_for``, recording which user ADK asked for."""

    def __init__(self) -> None:
        super().__init__()
        self.asked_for: list[str] = []

    def headers_for(self, ctx):
        self.asked_for.append(ctx.user_id)
        return super().headers_for(ctx)

    def preflight(self, uid: str, access_token: str) -> None:
        """What a successful ``ensure_fresh`` leaves behind (pre-flight)."""
        self._cache[uid] = _CachedToken(access_token, time.time() + 3600, frozenset({DRIVE_READONLY}))


@pytest.fixture
def broker(monkeypatch):
    recording = _RecordingBroker()
    monkeypatch.setenv("GOOGLE_OAUTH_CLIENT_ID", "client")
    monkeypatch.delenv("GOOGLE_WORKSPACE_PRODUCTS", raising=False)
    monkeypatch.setattr(fs, "_client", InMemoryFirestoreClient())  # an unpreflighted user has no stored grant
    # Listing reads registry.token_broker; calls read broker_module.token_broker. Swap both.
    monkeypatch.setattr(registry, "token_broker", recording)
    monkeypatch.setattr(broker_module, "token_broker", recording)
    _WIRE.clear()
    _OFFERED.clear()
    return recording


@pytest.fixture
async def drive_toolset(drive_url, broker):
    config = {
        "url": drive_url,
        "transport": "http",
        "headers": {},
        "auth": {"mode": registry.PER_USER_GOOGLE_OAUTH},
        "tool_filter": list(_READ_ALLOWLIST),
    }
    toolset = registry._build_toolset("google-drive", config)
    assert toolset is not None and toolset.per_user
    yield toolset
    await toolset.close()


class _CallsSearchFiles(BaseLlm):
    """Turn 1: call ``search_files``. Turn 2 (seeing its result): answer in text."""

    async def generate_content_async(self, llm_request, stream: bool = False):
        _OFFERED.append(sorted(llm_request.tools_dict))
        last = llm_request.contents[-1] if llm_request.contents else None
        if last and any(p.function_response for p in last.parts or []):
            yield LlmResponse(content=types.Content(role="model", parts=[types.Part.from_text(text="done")]))
            return
        fc = types.FunctionCall(name="search_files", args={"query": "Q3 contract"})
        yield LlmResponse(content=types.Content(role="model", parts=[types.Part(function_call=fc)]))


async def _run_turn(toolset: McpToolset, user_id: str) -> list:
    agent = LlmAgent(name="drive_search", model=_CallsSearchFiles(model="stub"), tools=[toolset])
    session_service = InMemorySessionService()
    session = await session_service.create_session(app_name="test", user_id=user_id)
    runner = Runner(agent=agent, session_service=session_service, app_name="test")
    message = types.Content(role="user", parts=[types.Part.from_text(text="find the Q3 contract")])
    return [e async for e in runner.run_async(user_id=user_id, session_id=session.id, new_message=message)]


def _tool_results(events) -> list[str]:
    return [str(r.response) for e in events for r in e.get_function_responses()]


# ─── guards ──────────────────────────────────────────────────────────────────


async def test_drive_tool_call_carries_the_callers_bearer_on_the_wire(drive_toolset, broker):
    broker.preflight("user_a", "token-a")

    events = await _run_turn(drive_toolset, "user_a")

    assert any(_SEARCH_RESULT in r for r in _tool_results(events)), "search_files never returned through ADK"
    assert broker.asked_for and set(broker.asked_for) == {"user_a"}, (
        f"header_provider was asked for {broker.asked_for!r} — ADK must call it with the requesting user's context"
    )
    sent = {auth for _method, auth in _WIRE}
    assert _WIRE, "no MCP request reached the server"
    assert sent == {"Bearer token-a"}, (
        f"MCP requests carried {sent!r} — header_provider's Authorization must reach the transport "
        f"on every request: tools/list, tools/call, the session stream and its teardown"
    )


async def test_only_the_tool_filter_is_offered_to_the_model(drive_toolset, broker):
    broker.preflight("user_a", "token-a")

    await _run_turn(drive_toolset, "user_a")

    assert _OFFERED and all(offered == sorted(_READ_ALLOWLIST) for offered in _OFFERED), (
        f"model was offered {_OFFERED!r} — the write tools must never reach it"
    )


async def test_a_second_user_never_rides_the_first_users_bearer(drive_toolset, broker):
    """The toolset outlives a turn (agent cache) and ADK pools MCP sessions — by headers, which must hold."""
    broker.preflight("user_a", "token-a")
    broker.preflight("user_b", "token-b")

    await _run_turn(drive_toolset, "user_a")
    a_requests = len(_WIRE)
    events = await _run_turn(drive_toolset, "user_b")

    assert any(_SEARCH_RESULT in r for r in _tool_results(events))
    b_auth = {auth for _method, auth in _WIRE[a_requests:]}
    assert b_auth == {"Bearer token-b"}, f"user_b's turn sent {b_auth!r} — a pooled session leaked user_a's bearer"


async def test_an_unpreflighted_user_is_never_dialled_with_a_bearer_and_is_told_to_connect(drive_toolset, broker):
    """v6.46.0: a front door hands off to Drive for people who never connected Google, so the tools are
    listed WITHOUT auth (Google allows it) — but the call never leaves: the bridge answers "connect first"
    as the tool result. No request ever carries a bearer that isn't the caller's."""
    events = await _run_turn(drive_toolset, "user_c")

    results = _tool_results(events)
    assert any("Not connected to Google" in r for r in results), f"expected a connect-first result, got {results!r}"
    assert _OFFERED and all(offered == sorted(_READ_ALLOWLIST) for offered in _OFFERED)
    assert {auth for _method, auth in _WIRE} <= {None}, f"a bearer reached the server for user_c: {_WIRE!r}"
    assert not any(method == "POST" and auth for method, auth in _WIRE)


# ─── day-1 companion: the constructor contract on the pinned ADK ────────────


def test_pinned_mcp_toolset_still_accepts_header_provider_and_tool_filter():
    params = inspect.signature(McpToolset.__init__).parameters

    assert "header_provider" in params, "McpToolset dropped header_provider — the per-user Drive seam is gone"
    assert "tool_filter" in params, "McpToolset dropped tool_filter — the Drive read-only allowlist is gone"
