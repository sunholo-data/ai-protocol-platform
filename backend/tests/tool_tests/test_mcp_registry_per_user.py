"""MCP registry: the per-user credential seam for the hosted Drive server.

Design: docs/design/v6.44.0/google-drive-per-user-oauth.md (§ MCP registry changes).

Three properties carry the security model and are tested on real ADK objects:
the toolset sends the CALLER's bearer (header_provider), it exposes only the
read allowlist (tool_filter, enforced by ADK's own filter), and the cached
`tools/list` is never shared across users.
"""

from __future__ import annotations

import time
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from google.adk.tools.mcp_tool.mcp_toolset import McpToolset
from mcp.types import ListToolsResult, Tool

from integrations.google_oauth.broker import _CachedToken, token_broker
from integrations.google_oauth.products import DRIVE_READONLY
from tools.mcp import registry

# The toolset the live server listed on 2026-10-04 .
_LIVE_DRIVE_TOOLS = [
    "copy_file",
    "create_file",
    "download_file_content",
    "get_file_metadata",
    "get_file_permissions",
    "list_recent_files",
    "read_file_content",
    "search_files",
]
_READ_ALLOWLIST = ["search_files", "read_file_content", "get_file_metadata", "list_recent_files"]


def _drive_config(**overrides) -> dict:
    config = {
        "url": "https://drivemcp.googleapis.com/mcp/v1",
        "transport": "http",
        "headers": {},
        "auth": {"mode": "per_user_google_oauth"},
        "tool_filter": list(_READ_ALLOWLIST),
    }
    return config | overrides


def _ctx(uid: str) -> SimpleNamespace:
    return SimpleNamespace(user_id=uid)


@pytest.fixture(autouse=True)
def _google_configured(monkeypatch):
    """Google OAuth configured with the default product set (Drive read), as a Drive deployment runs."""
    monkeypatch.setenv("GOOGLE_OAUTH_CLIENT_ID", "client-123.apps.googleusercontent.com")
    monkeypatch.delenv("GOOGLE_WORKSPACE_PRODUCTS", raising=False)


@pytest.fixture
def preflighted():
    """What a successful pre-flight leaves in the broker for user_a and user_b.

    Since ADK 2, ``McpToolset.get_tools`` calls ``header_provider`` BEFORE the listing
    (``_build_headers``), so an unpreflighted listing raises ``TokenNotPreflighted``
    instead of reaching ``_execute_with_session``.
    """
    for uid in ("user_a", "user_b"):
        token_broker._cache[uid] = _CachedToken(f"token-{uid}", time.time() + 3600, frozenset({DRIVE_READONLY}))
    yield
    for uid in ("user_a", "user_b"):
        token_broker.forget(uid)


def _list_tools_result() -> ListToolsResult:
    return ListToolsResult(tools=[Tool(name=n, inputSchema={"type": "object"}) for n in _LIVE_DRIVE_TOOLS])


# ─── _build_toolset ──────────────────────────────────────────────────────────


class TestBuildPerUserToolset:
    def test_per_user_server_lists_with_the_callers_bearer_or_none(self):
        """Listing: the caller's bearer when pre-flighted, else no auth (Google lists tools without it)."""
        toolset = registry._build_toolset("google-drive", _drive_config())

        assert toolset._header_provider is registry._listing_headers
        assert registry._listing_headers(_ctx("nobody")) == {}

    def test_a_row_cannot_widen_the_enabled_products(self):
        """A row listing write tools, in an env that enables only Drive read, gets the read tools."""
        toolset = registry._build_toolset("google-drive", _drive_config(tool_filter=[*_READ_ALLOWLIST, "trash_file"]))

        assert toolset.tool_filter == _READ_ALLOWLIST

    def test_write_tools_appear_when_the_env_enables_saving(self, monkeypatch):
        monkeypatch.setenv("GOOGLE_WORKSPACE_PRODUCTS", "drive_write")
        toolset = registry._build_toolset("google-drive", _drive_config(tool_filter=[*_READ_ALLOWLIST, "trash_file"]))

        assert toolset.tool_filter == [*_READ_ALLOWLIST, "trash_file"]

    def test_an_unknown_per_user_server_is_refused(self):
        assert registry._build_toolset("someone-elses-server", _drive_config()) is None

    def test_a_google_server_is_refused_where_google_is_not_configured(self, monkeypatch):
        monkeypatch.delenv("GOOGLE_OAUTH_CLIENT_ID")

        assert registry._build_toolset("google-drive", _drive_config()) is None

    def test_per_user_server_is_restricted_to_its_tool_filter(self):
        toolset = registry._build_toolset("google-drive", _drive_config())

        assert toolset.tool_filter == _READ_ALLOWLIST

    def test_per_user_server_without_a_tool_filter_is_refused(self):
        """Fail closed: unfiltered, the hosted server exposes create_file/copy_file to the model."""
        assert registry._build_toolset("google-drive", _drive_config(tool_filter=None)) is None
        assert registry._build_toolset("google-drive", _drive_config(tool_filter=[])) is None

    @pytest.mark.parametrize("bad_filter", ["search_files", {"search_files": True}, ["search_files", 3]])
    def test_a_malformed_tool_filter_is_refused_not_silently_toolless(self, bad_filter):
        """Review S1: ADK selects NO tools for a truthy non-list filter — refuse instead, so G42 shows it."""
        assert registry._build_toolset("google-drive", _drive_config(tool_filter=bad_filter)) is None
        assert registry._build_toolset("maps", {"url": "https://example.test/mcp", "tool_filter": bad_filter}) is None

    def test_unknown_auth_mode_is_refused(self):
        assert registry._build_toolset("google-drive", _drive_config(auth={"mode": "shared_service_account"})) is None

    def test_refused_server_is_reported_missing_so_g42_fires(self):
        with patch("tools.mcp.registry.get_document", return_value=_drive_config(tool_filter=None)):
            resolved, missing = registry.get_mcp_tools_with_status(["google-drive"])

        assert (resolved, missing) == ([], ["google-drive"])


class TestStaticServersUnchanged:
    def test_no_header_provider_and_no_filter_by_default(self):
        toolset = registry._build_toolset("maps", {"url": "https://example.test/mcp"})

        assert toolset._header_provider is None
        assert toolset.tool_filter is None

    def test_tool_filter_is_honoured_on_a_static_server_too(self):
        toolset = registry._build_toolset("maps", {"url": "https://example.test/mcp", "tool_filter": ["a"]})

        assert toolset.tool_filter == ["a"]


# ─── get_tools: ADK filtering on the live tool list ─────────────────────────


@pytest.mark.usefixtures("preflighted")
class TestReadOnlyFiltering:
    async def test_only_the_read_allowlist_reaches_the_agent(self):
        toolset = registry._build_toolset("google-drive", _drive_config())

        with patch.object(toolset, "_execute_with_session", AsyncMock(return_value=_list_tools_result())):
            tools = await toolset.get_tools(readonly_context=_ctx("user_a"))

        names = sorted(t.name for t in tools)
        assert names == sorted(_READ_ALLOWLIST)
        assert not {"create_file", "copy_file", "download_file_content", "get_file_permissions"} & set(names)

    async def test_listing_runs_with_the_callers_context_and_bearer(self):
        """ADK 2 builds the headers from header_provider in get_tools and hands them to the session."""
        toolset = registry._build_toolset("google-drive", _drive_config())
        execute = AsyncMock(return_value=_list_tools_result())

        with patch.object(toolset, "_execute_with_session", execute):
            await toolset.get_tools(readonly_context=_ctx("user_a"))

        assert execute.call_args.args[2].user_id == "user_a"
        assert execute.call_args.kwargs["headers"]["Authorization"] == "Bearer token-user_a"


# ─── get_tools: the per-user tools/list cache ───────────────────────────────


@pytest.mark.usefixtures("preflighted")
class TestPerUserToolsCache:
    async def test_one_users_listing_is_never_served_to_another(self):
        toolset = registry._build_toolset("google-drive", _drive_config())
        execute = AsyncMock(return_value=_list_tools_result())

        with patch.object(toolset, "_execute_with_session", execute):
            await toolset.get_tools(readonly_context=_ctx("user_a"))
            await toolset.get_tools(readonly_context=_ctx("user_b"))

        assert [c.args[2].user_id for c in execute.call_args_list] == ["user_a", "user_b"]

    async def test_the_same_user_is_served_from_cache(self):
        toolset = registry._build_toolset("google-drive", _drive_config())
        execute = AsyncMock(return_value=_list_tools_result())

        with patch.object(toolset, "_execute_with_session", execute):
            await toolset.get_tools(readonly_context=_ctx("user_a"))
            await toolset.get_tools(readonly_context=_ctx("user_a"))

        assert execute.call_count == 1

    async def test_a_listing_without_a_caller_is_not_cached(self):
        toolset = registry._build_toolset("google-drive", _drive_config())
        execute = AsyncMock(return_value=_list_tools_result())

        with patch.object(toolset, "_execute_with_session", execute):
            await toolset.get_tools(readonly_context=None)
            await toolset.get_tools(readonly_context=_ctx("user_a"))

        assert execute.call_count == 2

    async def test_static_servers_keep_one_shared_listing(self):
        toolset = registry._build_toolset("maps", {"url": "https://example.test/mcp"})

        with patch.object(McpToolset, "get_tools", AsyncMock(return_value=[])) as listing:
            await toolset.get_tools(readonly_context=_ctx("user_a"))
            await toolset.get_tools(readonly_context=_ctx("user_b"))

        assert listing.call_count == 1


# ─── Shared channel turns (e.g. a chat-server thread) ───────────────────────


@pytest.mark.usefixtures("preflighted")
class TestSharedChannelGuard:
    """A per-user call never answers into a thread the whole server can read.

    The front door's hand-off reaches drive-search without passing the channel
    route's skill check, so the refusal has to live on the tool call itself.
    """

    async def _tools(self, server_id: str, config: dict) -> list:
        toolset = registry._build_toolset(server_id, config)
        with patch.object(McpToolset, "get_tools", AsyncMock(return_value=[_fake_tool("search_files", AsyncMock())])):
            return await toolset.get_tools(readonly_context=_ctx("user_a"))

    async def test_shared_turn_refuses_before_any_call_and_flags_the_turn(self):
        from tools import channel_privacy

        (tool,) = await self._tools("google-drive", _drive_config())
        turn, token = channel_privacy.begin_turn(shared=True)
        with patch("tools.mcp.google_tools.workspace_mcp.call_tool", AsyncMock()) as call:
            try:
                result = await tool.run_async(args={"query": "x"}, tool_context=_ctx("user_a"))
            finally:
                channel_privacy.end_turn(token)

        call.assert_not_called()
        assert result == {"error": channel_privacy.PrivateOnly.message}
        assert turn.needs_private and turn.blocked_tools == ["google-drive"]

    async def test_refusal_does_not_depend_on_the_policy_file(self):
        """Fail closed: a per-user server is private even when the YAML doesn't list it."""
        from tools import channel_privacy

        assert "google-drive" not in channel_privacy.policy().dm_only_tools
        (tool,) = await self._tools("google-drive", _drive_config())
        _, token = channel_privacy.begin_turn(shared=True)
        with patch("tools.mcp.google_tools.workspace_mcp.call_tool", AsyncMock()) as call:
            try:
                await tool.run_async(args={}, tool_context=_ctx("user_a"))
            finally:
                channel_privacy.end_turn(token)

        call.assert_not_called()

    @pytest.mark.parametrize("shared", [None, False])
    async def test_web_and_dm_turns_call_through_with_the_callers_token(self, shared):
        from mcp.types import CallToolResult, TextContent

        from tools import channel_privacy

        (tool,) = await self._tools("google-drive", _drive_config())
        answer = CallToolResult(content=[TextContent(type="text", text="no files")])
        token = channel_privacy.begin_turn(shared=False)[1] if shared is False else None
        with patch("tools.mcp.google_tools.workspace_mcp.call_tool", AsyncMock(return_value=answer)) as call:
            try:
                result = await tool.run_async(args={"query": "x"}, tool_context=_ctx("user_a"))
            finally:
                if token is not None:
                    channel_privacy.end_turn(token)

        url, bearer, name, arguments = call.await_args.args
        assert (url, bearer, name, arguments) == (
            "https://drivemcp.googleapis.com/mcp/v1",
            "token-user_a",
            "search_files",
            {"query": "x"},
        )
        assert result["content"][0]["text"] == "no files"

    async def test_static_servers_are_not_guarded(self):
        from tools import channel_privacy

        call = AsyncMock(return_value={"ok": True})
        toolset = registry._build_toolset("maps", {"url": "https://example.test/mcp"})
        with patch.object(McpToolset, "get_tools", AsyncMock(return_value=[_fake_tool("geocode", call)])):
            (tool,) = await toolset.get_tools(readonly_context=_ctx("user_a"))
        _, token = channel_privacy.begin_turn(shared=True)
        try:
            assert await tool.run_async(args={}, tool_context=None) == {"ok": True}
        finally:
            channel_privacy.end_turn(token)


def _fake_tool(name: str, call: AsyncMock) -> SimpleNamespace:
    return SimpleNamespace(name=name, run_async=call)


# ─── Seed catalog ────────────────────────────────────────────────────────────


class TestGoogleDriveSeed:
    def test_seeded_config_is_per_user_and_lists_only_product_tools(self):
        from integrations.google_oauth import products
        from scripts.seed_mcp_servers import GOOGLE_DRIVE_CONFIG

        assert GOOGLE_DRIVE_CONFIG["url"] == "https://drivemcp.googleapis.com/mcp/v1"
        assert GOOGLE_DRIVE_CONFIG["auth"] == {"mode": "per_user_google_oauth"}
        expected = products.PRODUCTS["drive"].tools + products.PRODUCTS["drive_write"].tools
        assert GOOGLE_DRIVE_CONFIG["tool_filter"] == list(expected)
        assert not {"share_file", "request_access", "download_file_content"} & set(GOOGLE_DRIVE_CONFIG["tool_filter"])
        assert GOOGLE_DRIVE_CONFIG["headers"] == {}, "no static credential — the bearer is per user"

    def test_the_seeded_drive_row_builds_read_only_where_only_drive_is_enabled(self):
        from scripts.seed_mcp_servers import GOOGLE_DRIVE_CONFIG

        assert registry._build_toolset("google-drive", GOOGLE_DRIVE_CONFIG).tool_filter == _READ_ALLOWLIST

    def test_seeded_config_builds_a_toolset(self):
        from scripts.seed_mcp_servers import GOOGLE_DRIVE_CONFIG

        assert registry._build_toolset("google-drive", GOOGLE_DRIVE_CONFIG) is not None

    def test_google_drive_is_a_known_seedable_server(self):
        from admin.mcp_registry_check import KNOWN_SEEDABLE_SERVER_IDS

        assert "google-drive" in KNOWN_SEEDABLE_SERVER_IDS

    @pytest.mark.parametrize("dry_run", [True])
    def test_dry_run_writes_nothing(self, dry_run, capsys):
        import scripts.seed_mcp_servers as seed

        seed.seed_google_drive(dry_run=dry_run)

        assert "would write mcp_servers/google-drive" in capsys.readouterr().out


class TestSkillNarrowsAServer:
    """tool_configs.mcp.tools: a skill takes only some of a server's tools (Sheets → Drive create_file)."""

    _ROW = (*_READ_ALLOWLIST, "create_file", "copy_file", "trash_file")

    def _resolve(self, narrow, row=None):
        config = _drive_config(tool_filter=list(row or self._ROW))
        with patch("tools.mcp.registry.get_document", return_value=config):
            registry.clear_registry_cache()
            resolved, missing = registry.get_mcp_tools_with_status(["google-drive"], narrow=narrow)
        return config, resolved, missing

    def test_only_the_named_tool_is_offered(self, monkeypatch):
        monkeypatch.setenv("GOOGLE_WORKSPACE_PRODUCTS", "drive_write")

        config, resolved, missing = self._resolve({"google-drive": ["create_file"]})

        assert missing == [] and [t.tool_filter for t in resolved] == [["create_file"]]
        assert config["tool_filter"] == list(self._ROW), "the cached server row is never changed"

    def test_it_never_widens_the_server_row(self, monkeypatch):
        monkeypatch.setenv("GOOGLE_WORKSPACE_PRODUCTS", "drive_write")

        _, resolved, missing = self._resolve({"google-drive": ["create_file", "share_file"]}, row=["create_file"])
        assert [t.tool_filter for t in resolved] == [["create_file"]]

        _, resolved, missing = self._resolve({"google-drive": ["share_file"]}, row=["create_file"])
        assert (resolved, missing) == ([], ["google-drive"]), "nothing allowed: a broken skill, reported (G42)"

    def test_tools_the_env_does_not_enable_are_left_out_not_reported_missing(self):
        """Drive read only (no drive_write): a Sheets skill still builds, without create_file."""
        _, resolved, missing = self._resolve({"google-drive": ["create_file"]})

        assert (resolved, missing) == ([], [])

    def test_servers_the_skill_does_not_narrow_are_unchanged(self, monkeypatch):
        monkeypatch.setenv("GOOGLE_WORKSPACE_PRODUCTS", "drive_write")

        _, resolved, _ = self._resolve({"google-sheets": ["get_values"]})

        assert resolved[0].tool_filter == list(self._ROW)

    @pytest.mark.parametrize("bad", [["create_file"], {"google-drive": "create_file"}, {"google-drive": [1]}])
    def test_a_malformed_narrowing_fails_the_build(self, bad):
        from adk.tools import McpServerResolutionError, resolve_mcp_tools

        with pytest.raises(McpServerResolutionError, match=r"tool_configs\.mcp\.tools"):
            resolve_mcp_tools({"mcp": {"servers": ["google-drive"], "tools": bad}})

    def test_the_sheets_skill_takes_only_create_file_from_drive(self):
        from pathlib import Path

        from admin.platform_seed import _parse_template

        skill = Path(__file__).resolve().parents[2] / "skills" / "templates" / "google-sheets" / "SKILL.md"
        mcp = _parse_template(skill)["metadata"]["toolConfigs"]["mcp"]

        assert mcp["servers"] == ["google-sheets", "google-drive"]
        assert mcp["tools"] == {"google-drive": ["create_file"]}
