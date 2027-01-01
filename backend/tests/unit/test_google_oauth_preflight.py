"""Unit tests for the Drive pre-flight: find per-user servers in the BUILT agent, gate the turn.

"Not connected" is a user state, not a config error: it must end the turn with a
normal, protocol-valid reply (RUN_STARTED first, RUN_FINISHED last) that tells
the user what to do — never a 500 and never a raw TokenNotPreflighted.
"""

from __future__ import annotations

import pytest
from google.adk.agents import LlmAgent
from google.adk.tools.agent_tool import AgentTool

from integrations.google_oauth import preflight
from integrations.google_oauth.broker import ConnectionState, token_broker
from integrations.google_oauth.products import CALENDAR_EVENTS, DRIVE_READONLY
from tools.mcp import registry

_DRIVE = {
    "url": "https://drivemcp.googleapis.com/mcp/v1",
    "auth": {"mode": "per_user_google_oauth"},
    "tool_filter": ["search_files"],
}


def _drive_toolset():
    return registry._build_toolset("google-drive", _DRIVE)


def _static_toolset():
    return registry._build_toolset("maps", {"url": "https://example.test/mcp"})


def _agent(name: str, tools=(), sub_agents=()) -> LlmAgent:
    return LlmAgent(name=name, model="gemini-2.5-flash", tools=list(tools), sub_agents=list(sub_agents))


class FakeBroker(list):
    """Records pre-flighted uids (it IS the list); answers with ``status``, which a test may set."""

    def __init__(self) -> None:
        super().__init__()
        self.status = {"value": "connected"}

    async def ensure_fresh(self, uid: str) -> ConnectionState:
        self.append(uid)
        status = self.status["value"]
        return ConnectionState(status, frozenset({DRIVE_READONLY}) if status == "connected" else frozenset())


@pytest.fixture(autouse=True)
def _google_configured(monkeypatch):
    """Google OAuth configured with the default product set (Drive read), as a Drive deployment runs."""
    monkeypatch.setenv("GOOGLE_OAUTH_CLIENT_ID", "client-123.apps.googleusercontent.com")
    monkeypatch.delenv("GOOGLE_WORKSPACE_PRODUCTS", raising=False)


@pytest.fixture()
def broker(monkeypatch: pytest.MonkeyPatch) -> FakeBroker:
    fake = FakeBroker()
    monkeypatch.setattr(token_broker, "ensure_fresh", fake.ensure_fresh)
    return fake


# ─── Finding per-user servers in the built agent ────────────────────────────


class TestUsesPerUserGoogle:
    def test_agent_with_the_drive_toolset(self):
        assert preflight.uses_per_user_google(_agent("a", tools=[_drive_toolset()]))

    def test_agent_with_only_static_servers(self):
        assert not preflight.uses_per_user_google(_agent("a", tools=[_static_toolset()]))

    def test_drive_reached_through_a_delegate_agent_tool(self):
        delegate = _agent("drive_specialist", tools=[_drive_toolset()])

        assert preflight.uses_per_user_google(_agent("front_door", tools=[AgentTool(agent=delegate)]))

    def test_drive_reached_through_a_sub_agent(self):
        delegate = _agent("drive_specialist", tools=[_drive_toolset()])

        assert preflight.uses_per_user_google(_agent("front_door", sub_agents=[delegate]))

    def test_tolerates_test_doubles_and_plain_function_tools(self):
        from unittest.mock import MagicMock

        def plain_tool(q: str) -> str:
            """A plain function tool."""
            return q

        assert not preflight.uses_per_user_google(MagicMock(name="agent"))
        assert not preflight.uses_per_user_google(_agent("a", tools=[plain_tool]))


# ─── The gate ───────────────────────────────────────────────────────────────


class TestGate:
    async def test_a_skill_without_drive_never_touches_the_broker(self, broker):
        events = await preflight.google_preflight_events(_agent("a"), "user_a", thread_id="t", run_id="r")

        assert events is None
        assert broker == []

    async def test_a_connected_user_proceeds(self, broker):
        events = await preflight.google_preflight_events(
            _agent("a", tools=[_drive_toolset()]), "user_a", thread_id="t", run_id="r"
        )

        assert events is None
        assert broker == ["user_a"]

    @pytest.mark.parametrize(
        ("status", "must_say"),
        [
            ("not_connected", "connect your Google account"),
            ("revoked", "reconnect"),
            ("incomplete", "access to Google Drive"),
            ("unavailable", "try again"),
        ],
    )
    async def test_every_blocking_state_ends_the_turn_with_a_visible_reply(self, broker, status, must_say):
        broker.status["value"] = status

        events = await preflight.google_preflight_events(
            _agent("a", tools=[_drive_toolset()]), "user_a", thread_id="t-1", run_id="r-1"
        )

        types = [e["type"] for e in events]
        assert types == [
            "RUN_STARTED",
            "TEXT_MESSAGE_START",
            "TEXT_MESSAGE_CONTENT",
            "TEXT_MESSAGE_END",
            "RUN_FINISHED",
        ]
        assert (events[0]["threadId"], events[0]["runId"]) == ("t-1", "r-1")
        assert (events[-1]["threadId"], events[-1]["runId"]) == ("t-1", "r-1")
        text = events[2]["delta"]
        assert must_say.lower() in text.lower()

    @pytest.mark.parametrize("status", ["not_connected", "revoked", "incomplete"])
    async def test_states_the_user_can_fix_link_to_settings(self, broker, status):
        broker.status["value"] = status

        events = await preflight.google_preflight_events(
            _agent("a", tools=[_drive_toolset()]), "user_a", thread_id="t", run_id="r"
        )

        assert "](/settings)" in events[2]["delta"]

    async def test_an_unconfigured_environment_is_explained_not_500d(self, monkeypatch: pytest.MonkeyPatch):
        from integrations.google_oauth.config import GoogleOAuthNotConfigured

        async def not_configured(_uid):
            raise GoogleOAuthNotConfigured("GOOGLE_TOKEN_ENC_KEY is not set")

        monkeypatch.setattr(token_broker, "ensure_fresh", not_configured)

        events = await preflight.google_preflight_events(
            _agent("a", tools=[_drive_toolset()]), "user_a", thread_id="t", run_id="r"
        )

        assert events[-1]["type"] == "RUN_FINISHED"
        assert "isn't set up" in events[2]["delta"]

    async def test_a_backend_failure_reads_as_unavailable_not_500(self, monkeypatch: pytest.MonkeyPatch):
        async def firestore_down(_uid):
            raise RuntimeError("firestore unavailable")

        monkeypatch.setattr(token_broker, "ensure_fresh", firestore_down)

        events = await preflight.google_preflight_events(
            _agent("a", tools=[_drive_toolset()]), "user_a", thread_id="t", run_id="r"
        )

        assert events[-1]["type"] == "RUN_FINISHED"
        assert "try again" in events[2]["delta"]

    async def test_events_serialize_to_the_wire(self, broker):
        import json

        broker.status["value"] = "not_connected"

        events = await preflight.google_preflight_events(
            _agent("a", tools=[_drive_toolset()]), "user_a", thread_id="t", run_id="r"
        )

        assert json.loads(json.dumps(events[0]))["type"] == "RUN_STARTED"


# ─── Wired into BOTH agent-build paths ──────────────────────────────────────


async def _chat_turn(agent, stream_calls: list) -> list[dict]:
    """Drive skill_processor.process_skill_request with the agent build stubbed to ``agent``."""
    from unittest.mock import MagicMock, patch

    from auth.firebase_auth import User
    from skills import skill_processor

    async def fake_stream(_agui_agent, run_input):
        stream_calls.append(run_input)
        yield {"type": "RUN_STARTED", "threadId": run_input.thread_id, "runId": run_input.run_id}
        yield {"type": "RUN_FINISHED", "threadId": run_input.thread_id, "runId": run_input.run_id}

    skill = MagicMock(skill_id="drive-search")
    access = MagicMock()
    access.can_access_skill.return_value = True
    with (
        patch.object(skill_processor, "get_skill", return_value=skill),
        patch.object(skill_processor, "_ensure_session_index"),
        patch.object(skill_processor, "record_shell_mode"),
        patch.object(skill_processor._agent_cache, "get_or_build", return_value=(agent, False)),
        patch.object(skill_processor, "build_agui_adk_agent"),
        patch.object(skill_processor, "stream_agui_events", side_effect=fake_stream),
    ):
        return [
            event
            async for event in skill_processor.process_skill_request(
                skill_id="drive-search",
                user=User(uid="user_a", email="a@example.com", email_verified=True),
                access=access,
                session_id="thread-1",
                message="find the Acme contract",
            )
        ]


class TestChatPath:
    async def test_not_connected_user_gets_the_prompt_and_the_agent_never_runs(self, broker):
        broker.status["value"] = "not_connected"
        stream_calls: list = []

        events = await _chat_turn(_agent("drive_search", tools=[_drive_toolset()]), stream_calls)

        assert stream_calls == []
        assert events[0]["type"] == "RUN_STARTED" and events[0]["threadId"] == "thread-1"
        assert events[-1]["type"] == "RUN_FINISHED"
        assert "](/settings)" in events[2]["delta"]
        assert broker == ["user_a"]

    async def test_connected_user_runs_the_agent(self, broker):
        stream_calls: list = []

        await _chat_turn(_agent("drive_search", tools=[_drive_toolset()]), stream_calls)

        assert len(stream_calls) == 1

    async def test_a_skill_without_drive_is_untouched(self, broker):
        stream_calls: list = []

        await _chat_turn(_agent("general"), stream_calls)

        assert len(stream_calls) == 1
        assert broker == []


class TestPerProductAndDelegation:
    """v6.46.0: a skill is stopped only for its OWN Google servers, and only when the grant covers none of them."""

    async def test_connected_without_any_product_this_skill_uses_is_incomplete(self, broker, monkeypatch):
        async def calendar_only(uid):
            return ConnectionState("connected", frozenset({CALENDAR_EVENTS}))

        monkeypatch.setattr(token_broker, "ensure_fresh", calendar_only)

        events = await preflight.google_preflight_events(
            _agent("a", tools=[_drive_toolset()]), "user_a", thread_id="t", run_id="r"
        )

        assert events is not None
        assert "Google Drive" in events[2]["delta"] and "](/settings)" in events[2]["delta"]

    async def test_a_front_door_that_only_delegates_to_drive_is_never_stopped(self, broker):
        broker.status["value"] = "not_connected"
        front_door = _agent("greeter", sub_agents=[_agent("drive_search", tools=[_drive_toolset()])])

        events = await preflight.google_preflight_events(front_door, "user_a", thread_id="t", run_id="r")

        assert events is None
        assert broker == ["user_a"], "the token is still made fresh for the hand-off"

    async def test_a_delegate_failure_never_ends_the_front_door_turn(self, broker, monkeypatch):
        async def firestore_down(uid):
            raise RuntimeError("firestore unavailable")

        monkeypatch.setattr(token_broker, "ensure_fresh", firestore_down)
        front_door = _agent("greeter", sub_agents=[_agent("drive_search", tools=[_drive_toolset()])])

        assert await preflight.google_preflight_events(front_door, "user_a", thread_id="t", run_id="r") is None
