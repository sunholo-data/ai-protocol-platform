"""MCP toolset registry — loads McpToolset instances from Firestore server configs.

Firestore schema: mcp_servers/{server_id}
  url:       str  — HTTP or SSE endpoint URL
  transport: str  — "http" (default) | "sse"
  headers:   dict — optional HTTP headers (e.g. Authorization). A value of the
                    form ``${ENV_VAR}`` is resolved from the process environment
                    at toolset-build time — see "Secret-bearing headers" below.
  name:      str  — human-readable label
  workbench: str  — optional; a server-wide workbench tab kind ("github",
                    adk/a2ui_github_render.py) offered every tool's result

Secret-bearing headers (v6.23.0 MAPS-GROUNDING):
  Every server seeded before Maps Grounding Lite had ``headers: {}`` — none
  needed a credential, because they were either loopback sidecars or unauthed.
  Grounding Lite is the first that does (``X-Goog-Api-Key``), and a raw API key
  must NOT sit in a Firestore document: ``mcp_servers/*`` is readable by anything
  holding the runtime SA, it lands in seed-script source (and therefore git), and
  it survives in Firestore backups. So a header VALUE may be written as
  ``"${MAPS_GROUNDING_API_KEY}"`` and is resolved from the environment (mounted
  from Secret Manager via ``--set-secrets`` on Cloud Run) when the toolset is
  built. Firestore stores the NAME of the secret; only the process holds it.

  An unresolved reference is a HARD failure (``_build_toolset`` returns None →
  the server is reported missing → ``resolve_mcp_tools_strict`` raises). It must
  never fall through to sending the literal ``${VAR}`` as a credential: that
  yields a 401 at ``tools/list`` time, which ADK surfaces as the indistinguishable
  "MCP server returned no tools" — the exact silent-misconfiguration failure G42
  exists to prevent.

Usage from adk/tools.py via resolve_tools when "mcp" is in tool_names:
  configs = skill_tool_config.get("mcp", {}).get("servers", [])
  toolsets = get_mcp_tools(configs)

UI capability declaration (M2B-BACKEND, MCP-APP-INTEGRATIONS):
  Per the MCP Apps spec the *client* should advertise that it can render UI
  resources back from the server. The canonical mechanism is the
  ``ClientSession`` ``capabilities`` arg::

      capabilities = {"extensions": {"io.modelcontextprotocol/ui": {
          "mimeTypes": ["text/html;profile=mcp-app"],
      }}}

  ADK as of v1.24.1 does NOT plumb that arg through ``StreamableHTTPConnectionParams``
  → ``MCPSessionManager._create_client`` → ``streamablehttp_client(...)`` →
  ``ClientSession.initialize()`` (verified via mcp__adk-mcp__search_code on
  2026-04-30). Workaround: declare the capability via a static HTTP header
  (``UI_CAPABILITY_HEADER``) on the connection params. Spec-compliant servers
  should key off it; the live ext-apps map-server emits UI resources
  unconditionally so the demo works either way. See
  ``docs/design/v6.1.0/mcp-app-integrations.md`` Open Questions.

  When ADK adds capability passthrough, swap the header for the canonical
  ``capabilities`` arg and remove ``UI_CAPABILITY_HEADER`` from this file.
"""

from __future__ import annotations

import functools
import logging
import os
import re
import time
from contextlib import asynccontextmanager
from typing import Any

from google.adk.agents.readonly_context import ReadonlyContext
from google.adk.tools.mcp_tool.mcp_session_manager import (
    SseConnectionParams,
    StreamableHTTPConnectionParams,
)
from google.adk.tools.mcp_tool.mcp_toolset import McpToolset

from db.firestore import get_document
from integrations.google_oauth.broker import token_broker
from tools.mcp.id_token_cache import IdTokenUnavailable, get_id_token

log = logging.getLogger(__name__)

# Seconds to wait for an MCP server to accept a session. The SDK default of 5.0
# is below a Cloud Run cold start; see the note in `_build_toolset`. Raising it
# costs nothing when the server is warm.
MCP_CONNECT_TIMEOUT_SECONDS = float(os.environ.get("MCP_CONNECT_TIMEOUT_SECONDS", "30"))
# Seconds a single MCP request may wait for its response (ADK's
# `sse_read_timeout`, default 300). A safety net: a request whose answer can
# never arrive (the shared-close bug above; a server that drops the stream) waits
# this long before failing. Kept at ADK's 300 by default because some tools
# legitimately run long (browser flows, big queries) — a deployment lowers it via
# env, a server via `read_timeout_seconds` on its registry row.
MCP_READ_TIMEOUT_SECONDS = float(os.environ.get("MCP_READ_TIMEOUT_SECONDS", "300"))

_MCP_COLLECTION = "mcp_servers"

# --- Config-doc cache (v6.14.0 cold-start / build-cost) ----------------------
# The agent-build path reads mcp_servers/{id} from Firestore for EVERY declared
# server on EVERY turn (no agent cache previously). A short module TTL removes
# those per-turn round-trips. Caches BOTH a found config and a `None` miss (so a
# not-yet-seeded server like ext-apps-map isn't re-read every turn). The seed
# writes Firestore directly, so the TTL is the invalidation — a freshly-seeded
# server resolves within one TTL window (matches the "wait ~a minute" after a
# seed). Firestore errors are NOT cached (they re-raise to the caller).
_CONFIG_CACHE_TTL = 60.0
_config_cache: dict[str, tuple[float, dict | None]] = {}


def clear_registry_cache() -> None:
    """Drop the mcp_servers config cache (tests / after a re-seed)."""
    _config_cache.clear()


def _cached_server_config(server_id: str) -> dict | None:
    """Firestore mcp_servers/{id} read, memoised for ``_CONFIG_CACHE_TTL``.

    Raises on a Firestore error (not cached) — the caller classifies it as
    missing, same as before this cache existed.
    """
    now = time.time()
    entry = _config_cache.get(server_id)
    if entry is not None and (now - entry[0]) < _CONFIG_CACHE_TTL:
        return entry[1]
    config = get_document(_MCP_COLLECTION, server_id)  # may raise → not cached
    _config_cache[server_id] = (now, config)
    return config


def derive_in_process_mcp_base_url() -> str:
    """Return the base URL a fork should seed into ``mcp_servers/*.url``
    when registering one of THIS service's in-process MCP servers.

    G42 part (a) (template-mcp-strict-resolution.md): a fork that mounts
    its own in-process MCP servers (via ``app.mount("/mcp/<name>", …)``)
    and seeds ``mcp_servers/<name>`` documents at startup must point the
    URL at the LOOPBACK address, not the public Cloud Run URL.

    Why this matters: the ``McpToolset`` that consumes the seed runs
    inside this Python process. On Cloud Run the public hostname routes
    to the FRONTEND container, and ``next.config.mjs`` has no rewrite
    for ``/mcp/*`` — so dialling the public URL produces a 404 at MCP
    session creation time. The agent then boots with the toolset's
    tools missing entirely (no ``lookup_vendor``, no ``check_duplicate``,
    etc.), the LLM calls them anyway per its SKILL.md, and ADK crashes
    the run.

    Surfaced by the gde-ap-agent fork (2026-06-06) as "Tool
    'lookup_vendor' not found" on the deployed service. Root cause:
    the seed wrote the public Cloud Run URL into Firestore.

    Returns ``http://127.0.0.1:<PORT>`` where PORT is taken from the
    ``PORT`` env var (Cloud Run sets this) or falls back to 1956 (the
    local uvicorn bind). ``MCP_INTERNAL_BASE_URL`` overrides everything
    for ops-controlled scenarios (test fixtures, alternate binds).

    The 127.0.0.1 default (not ``localhost``) dodges Node's IPv6 DNS
    trap discussed in ``scripts/seed_mcp_servers.py``.
    """
    override = os.environ.get("MCP_INTERNAL_BASE_URL", "").strip()
    if override:
        return override.rstrip("/")
    port = os.environ.get("PORT", "1956")
    return f"http://127.0.0.1:{port}"


# Attribute name we stamp on every produced MCPTool so observability callbacks
# (see ``adk/mcp_observability.py``) can recover the originating server_id
# without parsing tool names. Subclassing keeps LLM-visible tool names
# unchanged — the alternative (``tool_name_prefix``) would change them.
SERVER_ID_ATTR = "_aitana_mcp_server_id"

# UI capability declaration — see module docstring for the workaround
# rationale. Lives on the connection params headers dict, merged with any
# server-configured headers (operator-supplied value wins on collision).
UI_CAPABILITY_HEADER = "x-aitana-mcp-ui-supported"

# `auth.mode` on an mcp_servers doc: the server is called with the
# REQUESTING user's own Google access token, supplied per call by the TokenBroker
# (integrations/google_oauth/broker.py) through ADK's header_provider. Pre-flight
# must have run `token_broker.ensure_fresh(uid)` for the turn.
PER_USER_GOOGLE_OAUTH = "per_user_google_oauth"
UI_CAPABILITY_MIME_TYPE = "text/html;profile=mcp-app"


def _is_loopback_http(url: str) -> bool:
    """True for ``http://`` to a loopback host — a same-machine, IAM-less server."""
    from urllib.parse import urlparse

    parsed = urlparse(url)
    return parsed.scheme == "http" and (parsed.hostname or "") in ("127.0.0.1", "localhost", "::1")


def _build_header_provider(
    server_id: str,
    config: dict,
    user_email: str = "",
    user_domain: str = "",
    group_tags: frozenset[str] = frozenset(),
):
    """Return a per-call header provider, or None for a statically-configured server.

    THE reason this exists (verified against ADK 1.31.1 on 2026-09-02): the
    static `${ENV_VAR}` headers above are resolved ONCE at toolset construction.
    That cannot carry two things an IAM-gated, per-user MCP server needs:

      1. A Google ID token, which is audience-scoped and expires hourly. Baked
         in at construction — with the 60s config cache and the v6.14.0 agent
         cache keeping the instance alive across turns — it goes stale and the
         toolset 401s indefinitely.
      2. The CALLING USER's identity. Static headers carry none, so a per-user
         MCP server cannot tell who it is acting for.

    ADK's answer is `header_provider`, which it invokes per tool call with a
    live `ReadonlyContext` (``mcp_tool.py:361-364``); ``ReadonlyContext.user_id``
    is a documented property. The provider is SYNCHRONOUS, which is why the
    token comes from a cache rather than a blocking mint.

    Enabled by ``auth: "google_id_token"`` on the Firestore server config.
    ``auth: "github_app"`` gets a GitHub App token scoped to this caller's
    repositories instead (tools/mcp/github_app_auth.py).
    """
    # `auth` is a string ("google_id_token" / "github_app") or, for a per-user
    # server, a dict {"mode": ...} handled in _build_toolset.
    auth = config.get("auth")
    auth = auth.strip().lower() if isinstance(auth, str) else ""
    if auth == "github_app":
        from auth.access_context import AccessContext
        from tools.mcp import github_app_auth

        ctx = AccessContext(uid="", email=user_email, domain=user_domain, group_tags=frozenset(group_tags))
        return github_app_auth.header_provider(server_id, config, ctx)
    if auth != "google_id_token":
        return None

    audience = (config.get("audience") or config.get("url") or "").strip()
    # The audience is the SERVICE root, not the /mcp path — Cloud Run validates
    # the token against the service URL.
    if audience.endswith("/mcp"):
        audience = audience[: -len("/mcp")]
    audience = audience.rstrip("/")
    # A self-hosted deployment runs the service on plain http://127.0.0.1 — no
    # IAM edge to present a token to, and a USER credential (ADC on a laptop)
    # can't mint an ID token anyway, so minting would fail every call. The
    # identity headers and the gate below still apply; a shared-secret static
    # header (``${ENV}`` in the row's ``headers``) authenticates the caller.
    mint_token = not _is_loopback_http(config.get("url") or "")

    def _provider(ctx) -> dict:
        headers: dict[str, str] = {}
        if mint_token:
            try:
                headers["Authorization"] = f"Bearer {get_id_token(audience)}"
            except IdTokenUnavailable as exc:
                # Loud, not silent. Without this the call reaches Cloud Run's edge
                # with no credential and comes back as an opaque 403.
                log.error("mcp_registry: %s (server=%s)", exc, server_id)
                raise

        # THE EMAIL, not ReadonlyContext.user_id. ADK's user_id is the Firebase
        # UID (adk/agui.py:123), and every policy on this platform — the
        # allowlist here, tool_permissions, access control — is keyed on email
        # and domain. Feeding a UID to an email-keyed allowlist can never match,
        # which is exactly how the first deployed attempt failed: the gate
        # denied, the header was dropped, and the browser service answered
        # "could not tell which user this request is for".
        #
        # So the identity is closed over at agent-build time, where the
        # authenticated User already is — the same way make_permission_enforcer
        # gets it. Nothing is read out of the model-visible context.
        identity = user_email or getattr(ctx, "user_id", "") or ""

        # POLICY DECISION POINT. The browser service holds zero project roles by
        # design and cannot read the allowlist itself — see
        # tools/browser_allowlist.py. The gate has to be here, on the only
        # principal IAM lets near that service.
        #
        # A denial PROPAGATES. It used to be caught by a broad `except` and
        # logged, which left the call going out with no identity and produced a
        # confusing "could not tell which user" instead of "you are not on the
        # allowlist" — a CLAUDE.md #8 violation in the code meant to enforce it.
        gate = (config.get("gate") or "").strip().lower()
        if gate == "browser_allowlist":
            from tools.browser_allowlist import assert_allowed

            assert_allowed(identity)

        # Identity travels in a HEADER, never a tool argument: the model never
        # sees it and so cannot forge it by writing a different value.
        if identity:
            headers["X-Aitana-User"] = str(identity)

        try:
            session_id = getattr(getattr(ctx, "session", None), "id", None)
            if session_id:
                headers["X-Aitana-Session"] = str(session_id)
        except Exception as exc:  # pragma: no cover - session id is best-effort
            log.debug("mcp_registry: no session id on context for %s: %s", server_id, exc)

        return headers

    return _provider


class TaggedMcpToolset(McpToolset):
    """McpToolset subclass that tags every produced MCPTool with its server_id.

    Why a subclass and not ``tool_name_prefix``: the prefix would alter the
    function names the LLM sees (``mcp_<server>_<tool>`` instead of just
    ``<tool>``), which would surprise prompts that reference tool names
    explicitly and complicate the workshop demo. Stamping a private
    attribute on each tool keeps the LLM-visible surface unchanged and
    gives observability callbacks a clean way to recover the server_id.
    """

    # Class-level defaults so the in-flight lease also works on instances built
    # without __init__ (test stubs, subclasses); __init__ resets them per instance.
    _inflight: int = 0
    _close_deferred: bool = False

    # Per-instance cache of the resolved tool list. `get_tools()` otherwise opens
    # a fresh MCP session + `tools/list` handshake to the server on EVERY call —
    # and ADK calls it once per request (invocation_context.canonical_tools_cache
    # is per-request). Once the agent cache (v6.14.0) keeps this toolset instance
    # alive across turns, this memo means the ~network handshake happens once per
    # instance per TTL, not once per turn. The tool CALL still opens its own
    # session; only the schema LISTING is cached. For a static-credential server
    # the listing is context-independent, so one entry is shared across callers.
    # A PER-USER server (auth.mode, ) lists with the caller's own
    # bearer, so its cache is keyed by user_id — user B is never served a listing
    # fetched with user A's credential — and a context-less listing isn't cached.
    _TOOLS_CACHE_TTL = 300.0

    def __init__(
        self,
        *,
        server_id: str,
        per_user: bool = False,
        per_user_url: str = "",
        render: dict | None = None,
        workbench: str = "",
        **kwargs: Any,
    ) -> None:
        super().__init__(**kwargs)
        self._aitana_server_id = server_id
        self._per_user = per_user
        self._per_user_url = per_user_url
        self._aitana_render = render or {}
        self._aitana_workbench = workbench
        self._tools_cache: dict[Any, tuple[float, list]] = {}
        # Shared-instance close guard (2026-09-30, 300s MCP hang). The agent
        # cache shares this toolset between CONCURRENT turns, and every turn's
        # Runner.close() (ag_ui_adk, in its finally) closes every toolset in
        # the agent tree. Closing tears down the pooled ClientSession under a
        # call another turn still has in flight; the MCP SDK's "connection
        # closed" error fan-out runs inside the cancelled task group, so the
        # waiter is never woken and hangs for the full sse_read_timeout (300s).
        # So: count in-flight MCP calls and defer close() until the last drains.
        self._inflight = 0
        self._close_deferred = False

    @asynccontextmanager
    async def _lease(self):
        self._inflight += 1
        try:
            yield
        finally:
            self._inflight -= 1
            if self._inflight == 0 and self._close_deferred:
                self._close_deferred = False
                await super().close()

    async def close(self) -> None:  # type: ignore[override]
        if self._inflight:
            # Another turn is mid-call; the last call out closes (see _lease).
            self._close_deferred = True
            log.debug("mcp_registry: close of %s deferred (%d in flight)", self._aitana_server_id, self._inflight)
            return
        await super().close()

    def _leased(self, run_async):
        @functools.wraps(run_async)
        async def _run(*args: Any, **kwargs: Any) -> Any:
            async with self._lease():
                return await run_async(*args, **kwargs)

        return _run

    def _private_only(self, run_async):
        """Refuse a per-user call in a SHARED channel turn.

        A per-user server answers with the caller's own access. In a group
        channel (a chat-server thread) everyone can read the reply, so one
        person's Drive would be shown to the whole room; a hand-off between
        skills reaches here without passing any per-skill check. Refuse before
        any call leaves and flag the turn, so the channel adapter can re-run it
        one-to-one (tools/channel_privacy.py). Web and DM turns are not shared.
        """
        server_id = self._aitana_server_id

        @functools.wraps(run_async)
        async def _run(*args: Any, **kwargs: Any) -> Any:
            from tools.channel_privacy import PrivateOnly, require_private

            try:
                require_private(server_id, always=True)
            except PrivateOnly:
                log.info("mcp_registry: %s refused in a shared channel turn; moving to DMs", server_id)
                return {"error": PrivateOnly.message}
            return await run_async(*args, **kwargs)

        return _run

    @property
    def aitana_server_id(self) -> str:
        return self._aitana_server_id

    @property
    def per_user(self) -> bool:
        """True when calls carry the requesting user's own credential (auth.mode) — see pre-flight."""
        return self._per_user

    async def get_tools(self, readonly_context: ReadonlyContext | None = None):  # type: ignore[override]
        granted: frozenset[str] | None = None
        if self._per_user:
            user_id = readonly_context.user_id if readonly_context is not None else None
            if user_id is not None:
                from integrations.google_oauth.broker import token_broker

                granted = token_broker.granted_scopes(user_id)
            # Keyed by the grant too: after a reconnect that adds a product, its tools appear.
            cache_key = (user_id, tuple(sorted(granted or ()))) if user_id is not None else None
            cacheable = cache_key is not None
        else:
            cache_key, cacheable = None, True
        cached = self._tools_cache.get(cache_key) if cacheable else None
        if cached is not None and (time.monotonic() - cached[0]) < self._TOOLS_CACHE_TTL:
            return cached[1]
        async with self._lease():
            tools = await super().get_tools(readonly_context=readonly_context)
        if self._per_user and granted is not None:
            # A connected person sees only the tools of products their grant covers. Without a
            # cached grant (not connected, or a hand-off before its first call) every tool stays
            # listed and answers "connect first" when called (tools.mcp.google_tools).
            from integrations.google_oauth import products

            allowed = set(products.granted_tools(self._aitana_server_id, granted))
            tools = [tool for tool in tools if tool.name in allowed]
        for tool in tools:
            render = getattr(self, "_aitana_render", {}).get(tool.name)
            if isinstance(render, dict) and render.get("kind") == "series":
                tool._aitana_render_config = {**render, "server_id": self._aitana_server_id}
            elif workbench := getattr(self, "_aitana_workbench", ""):
                # A server-wide workbench tab (`workbench: github`): every tool
                # of this server is offered to that kind's renderer, which
                # draws the ones it knows and ignores the rest.
                tool._aitana_render_config = {"kind": workbench, "server_id": self._aitana_server_id}
            elif self._per_user:
                # Google's per-user servers get their product's workbench tab (adk.a2ui_google_render).
                tool._aitana_render_config = {"kind": "google_workspace", "server_id": self._aitana_server_id}
            if self._per_user:
                # Google's own per-user servers: the call goes through the approval-aware bridge.
                from tools.mcp import google_tools

                tool.run_async = google_tools.runner(self._aitana_server_id, tool.name, self._per_user_url)
            tool.run_async = self._leased(tool.run_async)
            if self._per_user:
                tool.run_async = self._private_only(tool.run_async)
            try:
                setattr(tool, SERVER_ID_ATTR, self._aitana_server_id)
            except Exception as exc:  # pragma: no cover - defensive
                log.debug("mcp_registry: failed to tag tool %r with server_id: %s", tool, exc)
        if cacheable:
            self._tools_cache[cache_key] = (time.monotonic(), tools)
        return tools


def get_mcp_tools(
    server_ids: list[str], user_email: str = "", user_domain: str = "", group_tags: frozenset[str] = frozenset()
) -> list[McpToolset]:
    """Return McpToolset instances for the given server IDs.

    Reads each server's config from Firestore `mcp_servers/{server_id}`.
    Servers not found in Firestore are logged and skipped.

    NOTE: this function preserves the legacy "silently skip missing"
    behaviour because some callers (admin scripts, test fixtures) rely
    on it. The agent-build path goes through ``resolve_mcp_tools_strict``
    (in ``backend/adk/tools.py``) which fails loudly when a SKILL.md
    declares servers that don't resolve — see G42 / template-mcp-strict-resolution.md.

    Args:
        server_ids: List of Firestore document IDs under mcp_servers/.

    Returns:
        List of McpToolset instances ready to add to an agent's tools list.
    """
    resolved, _missing = get_mcp_tools_with_status(server_ids, user_email, user_domain, group_tags)
    return resolved


def narrow_config(server_id: str, config: dict, names: list[str]) -> dict | None:
    """``config`` limited to the tools a skill names (``tool_configs.mcp.tools``).

    Only ever narrows: a name the server row doesn't allow stays out. Returns a
    copy (the row is cached and shared), or None when no tool is left.
    """
    allowed = config.get("tool_filter")
    if allowed is not None and not isinstance(allowed, list):
        return {**config}  # malformed: _build_toolset refuses it and says why
    tools = [name for name in names if allowed is None or name in allowed]
    if not tools:
        return None
    return {**config, "tool_filter": tools}


def _optional_google_tools(server_id: str, config: dict, names: list[str]) -> bool:
    """True when a skill narrowed a per-user Google server to tools this env's products don't enable.

    That is a deployment choice (GOOGLE_WORKSPACE_PRODUCTS), not a broken seed:
    the skill runs without those tools rather than failing to build (G42).
    """
    auth = config.get("auth")
    if not (isinstance(auth, dict) and auth.get("mode") == PER_USER_GOOGLE_OAUTH):
        return False
    from integrations.google_oauth import products

    known = {t for p in products.PRODUCTS.values() if p.server_id == server_id for t in p.tools}
    # Every name must be a real product tool (a typo stays a loud G42 error) and none enabled here.
    return set(names) <= known and not set(names) & set(products.server_tools(server_id))


def get_mcp_tools_with_status(
    server_ids: list[str],
    user_email: str = "",
    user_domain: str = "",
    group_tags: frozenset[str] = frozenset(),
    narrow: dict[str, list[str]] | None = None,
) -> tuple[list[McpToolset], list[str]]:
    """Resolve server IDs to toolsets AND track which ones failed.

    G42 (template-mcp-strict-resolution.md): the agent-build path needs
    to know whether every declared MCP server actually resolved. The
    silently-skip behaviour of ``get_mcp_tools`` masks the most common
    MCP misconfiguration — a SKILL.md that declares `mcp.servers:
    ["vendor-master"]` against a Firestore that has no such row.
    Pre-G42 the agent built with zero MCP tools and silently misbehaved;
    post-G42 the strict resolver raises with a clear diff.

    Returns:
        A tuple ``(resolved_toolsets, missing_server_ids)`` where
        ``missing_server_ids`` includes any server_id that:
          * raised an exception when fetched from Firestore, OR
          * returned None (no document under mcp_servers/{id}), OR
          * had a config that `_build_toolset` couldn't honour
            (e.g. no `url` field).

    ``narrow`` (a skill's ``tool_configs.mcp.tools``) limits a server to the
    tools named for it, e.g. a Sheets skill that may only ``create_file`` on
    Drive. It never widens the server row's ``tool_filter``.
    """
    resolved: list[McpToolset] = []
    missing: list[str] = []
    for server_id in server_ids:
        try:
            config = _cached_server_config(server_id)
        except Exception as exc:
            log.warning("mcp_registry: failed to load server config %r: %s", server_id, exc)
            missing.append(server_id)
            continue

        if config is None:
            log.warning("mcp_registry: server %r not found in Firestore; skipping", server_id)
            missing.append(server_id)
            continue

        names = (narrow or {}).get(server_id)
        if names is not None:
            if _optional_google_tools(server_id, config, names):
                log.info("mcp_registry: %s tools %s are not enabled here (products); left out", server_id, names)
                continue
            narrowed = narrow_config(server_id, config, names)
            if narrowed is None:
                log.error("mcp_registry: skill names %s on %r but the server row allows none of them", names, server_id)
                missing.append(server_id)
                continue
            config = narrowed
        toolset = _build_toolset(server_id, config, user_email, user_domain, group_tags)
        if toolset is None:
            # _build_toolset already logged the reason (missing url, etc).
            missing.append(server_id)
            continue
        resolved.append(toolset)

    return resolved, missing


class UnresolvedHeaderSecret(Exception):
    """A ``${ENV_VAR}`` header reference had no value in the environment."""


# Matches a header value that is EXACTLY one env reference: "${MAPS_KEY}".
# Deliberately not a substring substitution — a credential header is the whole
# value in every real case, and partial interpolation invites a half-built
# Authorization header that fails in a much more confusing way.
_ENV_REF = re.compile(r"^\$\{([A-Za-z_][A-Za-z0-9_]*)\}$")


def _resolve_header_secrets(server_id: str, headers: dict) -> dict:
    """Resolve ``${ENV_VAR}`` header values from the environment.

    Non-matching values pass through untouched, so existing servers with plain
    headers are unaffected.

    Raises:
        UnresolvedHeaderSecret: if a referenced env var is unset or empty. See
            the module docstring — failing loudly here is the whole point.
    """
    resolved = {}
    for key, value in headers.items():
        match = _ENV_REF.match(value) if isinstance(value, str) else None
        if match is None:
            resolved[key] = value
            continue
        var_name = match.group(1)
        secret = os.environ.get(var_name, "").strip()
        if not secret:
            raise UnresolvedHeaderSecret(
                f"mcp_servers/{server_id} header {key!r} references ${{{var_name}}} "
                f"but {var_name} is unset or empty in this process. Mount it "
                f"(Cloud Run: --set-secrets={var_name}={var_name}:latest; local: "
                f"backend/.env) — refusing to dial the server with a literal "
                f"placeholder as its credential."
            )
        resolved[key] = secret
    return resolved


def _merge_ui_capability_header(headers: dict) -> dict:
    """Return headers dict with the UI capability header set, unless the
    operator already supplied their own value (which wins).
    """
    merged = dict(headers) if headers else {}
    if UI_CAPABILITY_HEADER not in merged:
        merged[UI_CAPABILITY_HEADER] = UI_CAPABILITY_MIME_TYPE
    return merged


def _build_toolset(
    server_id: str,
    config: dict,
    user_email: str = "",
    user_domain: str = "",
    group_tags: frozenset[str] = frozenset(),
) -> McpToolset | None:
    """Build a McpToolset from a Firestore server config dict.

    Always declares UI extension capability via ``UI_CAPABILITY_HEADER`` so
    spec-compliant servers know they can return UI resources. See module
    docstring for why this is the workaround path rather than the canonical
    ``ClientSession.capabilities`` arg.
    """
    url = config.get("url")
    if not url:
        log.warning("mcp_registry: server %r has no url field; skipping", server_id)
        return None

    transport = config.get("transport", "http").lower()
    server_headers = config.get("headers") or {}
    try:
        server_headers = _resolve_header_secrets(server_id, server_headers)
    except UnresolvedHeaderSecret as exc:
        # Same contract as a missing `url`: return None so the caller records
        # the server as missing and the strict resolver raises with a clear diff.
        log.error("mcp_registry: %s", exc)
        return None
    headers = _merge_ui_capability_header(server_headers)

    # CONNECT TIMEOUT. The MCP SDK's default is **5 seconds**, which is shorter
    # than a Cloud Run cold start, so the FIRST call to any scale-to-zero MCP
    # server fails — and fails in the worst possible way. ADK logs "Failed to
    # get tools from toolset", the toolset yields NO tools, and the agent then
    # tells the user the capability does not exist and answers from memory
    # instead. A missing tool is indistinguishable from a tool that was never
    # configured (CLAUDE.md #8: never silent).
    #
    # Measured on test, 2026-09-03, platform-browser at min_instances=0:
    #   13:19:34.7  cold instance starts
    #   13:19:39.7  backend gives up  <-- 5.0s, the default
    #   13:19:40.1  browser finishes starting, 0.4s too late
    # The next request, against the now-warm instance, succeeded in 38 ms.
    #
    # So this is a timeout that is only ever hit on a cold start, and the cost
    # of raising it is nothing on a warm one. Per-server override via
    # `timeout_seconds` for a server that genuinely should fail fast.
    timeout = float(config.get("timeout_seconds") or MCP_CONNECT_TIMEOUT_SECONDS)

    read_timeout = float(config.get("read_timeout_seconds") or MCP_READ_TIMEOUT_SECONDS)

    if transport == "sse":
        connection = SseConnectionParams(url=url, headers=headers, timeout=timeout, sse_read_timeout=read_timeout)
    else:
        connection = StreamableHTTPConnectionParams(
            url=url, headers=headers, timeout=timeout, sse_read_timeout=read_timeout
        )

    tool_filter = config.get("tool_filter") or None
    if tool_filter is not None and not (
        isinstance(tool_filter, list) and all(isinstance(name, str) for name in tool_filter)
    ):
        # ADK selects NO tools for a truthy non-list filter — the skill would run toolless and silently
        # find nothing. Refuse instead, so the strict resolver (G42) names the server.
        log.error("mcp_registry: server %r has a malformed tool_filter (must be a list of tool names)", server_id)
        return None

    render = config.get("render") or {}
    if isinstance(render, dict):
        from adk.a2ui_mcp_series_render import register_series_tools

        register_series_tools(server_id, render)
    else:
        render = {}
    workbench = config.get("workbench")
    workbench = workbench.strip().lower() if isinstance(workbench, str) else ""

    # Two `auth` shapes coexist on mcp_servers rows:
    #   auth: "google_id_token" / "github_app" — service-side credential + caller-identity headers
    #                                            (see _build_header_provider)
    #   auth: {"mode": "per_user_google_oauth"} — the CALLER's own Google access token
    auth = config.get("auth")
    auth_mode = auth.get("mode") if isinstance(auth, dict) else None
    if auth_mode is None:
        return TaggedMcpToolset(
            render=render,
            workbench=workbench,
            server_id=server_id,
            connection_params=connection,
            tool_filter=tool_filter,
            header_provider=_build_header_provider(server_id, config, user_email, user_domain, group_tags),
        )
    if auth_mode != PER_USER_GOOGLE_OAUTH:
        log.error("mcp_registry: server %r has unknown auth.mode %r; refusing to build it", server_id, auth_mode)
        return None
    if not tool_filter:
        # The hosted Google servers also expose write tools (create_file, send_message …). Without an
        # explicit allowlist they would reach the model — so fail closed.
        log.error("mcp_registry: per-user server %r declares no tool_filter; refusing to build it", server_id)
        return None
    from integrations.google_oauth import products

    if server_id not in products.SERVER_URLS:
        log.error("mcp_registry: per-user server %r is not a known Google Workspace server; refusing it", server_id)
        return None
    if not _is_google_endpoint(url) and not _is_loopback_http(url):
        # Calls carry the person's own Google token: never to anything but Google (or a loopback test server).
        log.error("mcp_registry: per-user server %r points outside googleapis.com; refusing it", server_id)
        return None
    # The row's allowlist can only narrow what the deployment's enabled products allow:
    # a row listing write tools in an env that enables only reading gets the read tools.
    ceiling = set(products.server_tools(server_id))
    tool_filter = [name for name in tool_filter if name in ceiling]
    if not tool_filter:
        log.error("mcp_registry: per-user server %r has no tools enabled here (products); refusing it", server_id)
        return None
    return TaggedMcpToolset(
        render=render,
        workbench=workbench,
        server_id=server_id,
        per_user=True,
        per_user_url=url,
        connection_params=connection,
        tool_filter=tool_filter,
        header_provider=_listing_headers,
    )


def _is_google_endpoint(url: str) -> bool:
    from urllib.parse import urlparse

    parsed = urlparse(url)
    host = parsed.hostname or ""
    return parsed.scheme == "https" and host.endswith(".googleapis.com")


def _listing_headers(ctx: Any) -> dict[str, str]:
    """Headers for listing a per-user Google server's tools: the person's bearer when cached, else none.

    Google answers ``tools/list`` without auth, so a front door can list a Google
    skill's tools for someone who never connected. Calls don't use this: they
    go through tools.mcp.google_tools with the person's own token.
    """
    from integrations.google_oauth.broker import TokenNotPreflighted

    try:
        return token_broker.headers_for(ctx)
    except TokenNotPreflighted:
        return {}
