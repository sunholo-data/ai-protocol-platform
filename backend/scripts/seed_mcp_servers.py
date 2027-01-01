"""Seed Firestore mcp_servers/ collection with MCP server configs.

Idempotent: re-running with the same args is safe (uses set with merge=False so
the document is replaced, not appended). Reads optional URL overrides from
flags so the same catalog seeds a deployed env (Cloud Run URL) and the
LOCAL_MODE in-memory store (loopback defaults, via ``seed_local``).

Usage:
    # The shared DEV project's Firestore (default --env dev). This is a REAL,
    # shared env — not "local". For local work use `make dev-local` instead.
    uv run python scripts/seed_mcp_servers.py

    # A DEPLOYED env (issue #14: test had never been seeded because this
    # script could only target dev — every env needs its own run, with the
    # env's own Cloud Run URL for ext-apps-map):
    uv run python scripts/seed_mcp_servers.py --env test \\
        --public-url https://mcp-ext-apps-map-<hash>-ew.a.run.app/mcp

    # Dry run
    uv run python scripts/seed_mcp_servers.py --env test --dry-run

    # LOCAL_MODE needs no run at all: `make dev-local` seeds this catalog into
    # its in-memory Firestore at boot (seed_local below). Testing a branch
    # never requires writing to a shared env's registry.

The seeded server is then activated per-skill by adding its id to the
SkillConfig's tool_configs.mcp.servers list (handled by seed_skills.py
or the skill admin UI; not this script's concern). The set of ids this
script can seed MUST stay in sync with
admin.mcp_registry_check.KNOWN_SEEDABLE_SERVER_IDS — the post-seed
deploy gate and the PR-time unit test both pin against that set.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from scripts._smoke_config import ENVIRONMENTS, pin_project_for_env, project_for_env

# Firestore module — bound in main() AFTER --env pins the project, because
# db.firestore reads GCP_PROJECT at import (gotcha_gcp_project_env_shadow).
fs: Any = None

COLLECTION = "mcp_servers"
# G42 (template-mcp-strict-resolution.md): default to the IPv4 loopback,
# NOT `localhost`. Node's DNS can resolve `localhost` to ::1 (IPv6)
# while the MCP server may bind 0.0.0.0 (IPv4-only), producing a silent
# fetch-failed at agent-run time that looks like "MCP server returned
# no tools." Using 127.0.0.1 explicitly avoids the trap. Forks running
# against a non-loopback target MUST pass --public-url explicitly so
# the override is auditable in the script's stdout.
DEFAULT_LOCAL_URL = "http://127.0.0.1:3001/mcp"

EXT_APPS_MAP_CONFIG = {
    "name": "Geo / 3D Globe (ext-apps map-server)",
    "transport": "http",
    "headers": {},
    "source_repo": "https://github.com/modelcontextprotocol/ext-apps",
    "source_path": "examples/map-server",
    "source_commit": "0008d3b7",  # ext-apps 1.7.1; pinned in M1 fixture capture
    "operated_by": "aitana",
    "tags": ["geo", "visualization", "mcp-app"],
}


# Browser (v6.39.0) — the isolated Obscura browsing service, its own Cloud Run
# service with a near-zero-permission SA. Per-env URL, like ext-apps-map and
# unlike the loopback sidecars, so the same preserve-rather-than-clobber rule
# applies: a bare run must never write a localhost default over a deployed URL.
#
# `gate: browser_allowlist` is load-bearing. The browser service holds no
# project roles, so the user allowlist cannot live there — it is enforced in the
# registry on the only path that reaches the service (tools/browser_allowlist.py,
# and registry.py where the gate is dispatched).
BROWSER_CONFIG = {
    "name": "Browser — isolated Obscura browsing service",
    "transport": "http",
    "headers": {},
    "auth": "google_id_token",
    "gate": "browser_allowlist",
    "source_repo": "https://github.com/sunholo-data/obscura",
    "operated_by": "aitana",
    "tags": ["browser", "web", "scraping"],
}


# MCP Toolbox (v6.14.0) — Google's database gateway, run as a SIDECAR container
# inside platform-frontend rather than as its own Cloud Run service.
#
# The URL is loopback in BOTH local dev and deployed, because a sidecar shares
# the instance's network namespace. That is the whole point: no per-env URL to
# drift (env_config_parity_not_in_code), no Cloud Run IAM hop, no ID token to
# mint or refresh, no cold start in the TTFT path. `headers` stays empty and
# there is NO auth block — the registry needs no new code to reach it.
#
# 127.0.0.1 (not `localhost`) for the same G42 reason as above: `localhost` can
# resolve to ::1 while the server binds IPv4, and the failure is a silent
# "MCP server returned no tools" at agent-run time.
#
# Toolbox's default port is 5000. The path is TOOLSET-SCOPED — /mcp/<toolset>
# serves only that toolset's tools, which is how a fork exposes a different
# per-client toolset without touching the registry.
# TOOLSET NAMES COME FROM THE SHIPPED CONFIG, not a constant here.
#
# TEMPLATE-INVERT M4 scrubbed the customer's toolset name to the generic
# `example` in this file, while the deployed sidecar kept serving the real
# toolset — so the registry pointed at a path Toolbox does not serve and the
# skills silently resolved to no tools. Third instance of the same class as
# ENTSOE_PROJECT and tools.yaml: a scrubbed value that was load-bearing.
#
# Reading the config makes the registry agree with the sidecar by construction,
# in this deployment AND in a fork, which is the same fix bq.py took.
def _toolsets() -> list[str]:
    """Toolset names declared by whichever tools.yaml this checkout has."""
    import yaml as _yaml

    for name in ("tools.yaml", "tools.example.yaml"):
        path = Path(__file__).resolve().parents[2] / "infrastructure" / "mcp-toolbox" / name
        if not path.exists():
            continue
        return [
            str(d["name"])
            for d in _yaml.safe_load_all(path.read_text())
            if isinstance(d, dict) and d.get("kind") == "toolset" and d.get("name")
        ]
    return []


_TOOLSETS = _toolsets()
_PRIMARY_TOOLSET = _TOOLSETS[0] if _TOOLSETS else "example"
_BQ_TOOLSET = next((n for n in _TOOLSETS if "bigquery" in n or n.endswith("-bq")), _PRIMARY_TOOLSET)

TOOLBOX_URL = f"http://127.0.0.1:5000/mcp/{_PRIMARY_TOOLSET}"
TOOLBOX_CONFIG = {
    "name": "Toolbox — ONE MarketData PPA prices",
    "transport": "http",
    "headers": {},
    "source_repo": "https://github.com/googleapis/mcp-toolbox",
    "source_path": "infrastructure/mcp-toolbox/tools.yaml",
    "source_commit": "v1.7.0",  # upstream image tag pinned in the Dockerfile
    "operated_by": "aitana",
    "tags": ["database", "bigquery", "ppa", "sidecar"],
}

# v6.23.0 TENANT-BQ — the SAME sidecar, a DIFFERENT toolset path. Toolbox serves
# each toolset at /mcp/<toolset>, which is the whole reason a second capability
# needs no second container, no second port and no infra change: only a second
# registry row pointing one path over.
#
# Kept as a separate mcp_servers/ document rather than folded into toolbox
# because the registry document is the ACCESS unit — a skill declares server ids,
# so two documents let demo-ppa-expert keep exactly its two curated MarketData tools
# while demo-bigquery gets the generic executors, with no overlap. Merging them
# would hand every MarketData consumer arbitrary SQL by accident.
TOOLBOX_BQ_URL = f"http://127.0.0.1:5000/mcp/{_BQ_TOOLSET}"
TOOLBOX_ONE_BQ_CONFIG = {
    "name": "Toolbox — ONE BigQuery (scoped ad-hoc query)",
    "transport": "http",
    "headers": {},
    "source_repo": "https://github.com/googleapis/mcp-toolbox",
    "source_path": "infrastructure/mcp-toolbox/tools.yaml",
    "source_commit": "v1.7.0",
    "operated_by": "aitana",
    "tags": ["database", "bigquery", "adhoc", "sidecar"],
}


# Maps Grounding Lite (v6.23.0 MAPS-GROUNDING) — Google's geospatial grounding
# service, reached as a plain remote MCP server.
#
# WHY THIS AND NOT ADK's `google_maps_grounding`: the native Vertex tool is
# contractually unavailable to us. Its terms read "Service not available for
# customers with billing addresses in the European Economic Area (EEA)", and
# Aitana Labs bills from the EEA. Grounding Lite is the path Google documents
# for EEA customers. Do NOT "simplify" this back to the built-in tool.
#
# Two structural bonuses over the native tool, both of which we'd otherwise pay
# for: it is an ordinary MCP toolset, so (a) it coexists with FunctionTools and
# needs no AgentTool sub-agent wrapper (the native built-in is a model-level tool
# that cannot share a request with function tools — see tools/search_agent.py),
# and (b) it works on Claude and OpenAI skill agents, not just Gemini.
#
# The API key rides as ${MAPS_GROUNDING_API_KEY} — a NAME, resolved from the
# environment at toolset-build time. Never write the key itself here; see
# "Secret-bearing headers" in tools/mcp/registry.py.
MAPS_GROUNDING_URL = "https://mapstools.googleapis.com/mcp"
MAPS_GROUNDING_CONFIG = {
    "name": "Google Maps Grounding Lite",
    "url": MAPS_GROUNDING_URL,
    "transport": "http",  # streamable HTTP
    "headers": {"X-Goog-Api-Key": "${MAPS_GROUNDING_API_KEY}"},
    "source_repo": "https://developers.google.com/maps/ai/grounding-lite",
    "operated_by": "google",
    "tags": ["geo", "maps", "weather", "routes", "grounding"],
}


def seed_maps_grounding(*, dry_run: bool = False) -> None:
    """Seed the Maps Grounding Lite entry.

    Takes no URL override: the endpoint is Google's, identical in every
    environment. What DOES differ per env is the ``MAPS_GROUNDING_API_KEY``
    secret behind the header reference — that is mounted by Cloud Run, not
    seeded here, so this row promotes cleanly across envs.
    """
    if dry_run:
        print(f"[dry-run] would write mcp_servers/maps-grounding-lite: url={MAPS_GROUNDING_URL}")
        return
    fs.set_document(COLLECTION, "maps-grounding-lite", MAPS_GROUNDING_CONFIG)
    print(f"Seeded mcp_servers/maps-grounding-lite: url={MAPS_GROUNDING_URL}")


# Google Workspace — Google's hosted per-product MCP servers (Drive, Calendar,
# Gmail, Sheets), called with the REQUESTING user's own OAuth token (auth.mode), never a
# shared credential: Google's own ACLs then scope every result to that person.
# See docs/design/v6.44.0/google-drive-per-user-oauth.md and
# docs/design/v6.46.0/google-workspace-read-write.md.
#
# Each row's `tool_filter` lists every tool any product may use on that server.
# The registry intersects it with the products THIS env enables
# (integrations.google_oauth.products), so a row can never widen them: an env
# that enables only `drive` gets Drive's four read tools from this same row.
GOOGLE_DRIVE_URL = "https://drivemcp.googleapis.com/mcp/v1"


def _google_row(server_id: str, name: str, docs: str, tags: list[str]) -> dict:
    from integrations.google_oauth import products

    tools: list[str] = []
    for product in products.PRODUCTS.values():
        if product.server_id == server_id:
            tools.extend(t for t in product.tools if t not in tools)
    return {
        "name": name,
        "url": products.SERVER_URLS[server_id],
        "transport": "http",  # streamable HTTP
        "headers": {},
        "auth": {"mode": "per_user_google_oauth"},
        "tool_filter": tools,
        "source_repo": docs,
        "operated_by": "google",
        "tags": [*tags, "per-user"],
    }


GOOGLE_SERVER_ROWS = {
    "google-drive": _google_row(
        "google-drive",
        "Google Drive (per-user)",
        "https://developers.google.com/workspace/drive/api/guides/configure-mcp-server",
        ["drive", "documents", "search"],
    ),
    "google-calendar": _google_row(
        "google-calendar",
        "Google Calendar (per-user)",
        "https://developers.google.com/workspace/guides/configure-mcp-servers",
        ["calendar", "scheduling"],
    ),
    "google-gmail": _google_row(
        "google-gmail",
        "Gmail (per-user)",
        "https://developers.google.com/workspace/guides/configure-mcp-servers",
        ["gmail", "email"],
    ),
    "google-sheets": _google_row(
        "google-sheets",
        "Google Sheets (per-user)",
        "https://developers.google.com/workspace/sheets/api/guides/configure-mcp-server",
        ["sheets", "spreadsheets"],
    ),
}
GOOGLE_DRIVE_CONFIG = GOOGLE_SERVER_ROWS["google-drive"]


def seed_google_workspace(*, dry_run: bool = False) -> None:
    """Seed the Google Workspace rows.

    Like Maps Grounding Lite: Google endpoints, identical in every env. Harmless
    on their own — a skill uses one only when it declares the server, the
    registry exposes only the enabled products' tools, and each call needs the
    caller's connected grant.
    """
    for server_id, row in GOOGLE_SERVER_ROWS.items():
        if dry_run:
            print(f"[dry-run] would write mcp_servers/{server_id}: url={row['url']}")
            continue
        fs.set_document(COLLECTION, server_id, row)
        print(f"Seeded mcp_servers/{server_id}: url={row['url']}")


def seed_google_drive(*, dry_run: bool = False) -> None:
    """Kept for callers of the v6.44.0 name: seeds every Google Workspace row."""
    seed_google_workspace(dry_run=dry_run)


def seed_ext_apps_map(url: str | None, *, dry_run: bool = False) -> None:
    """Seed ext-apps-map. ``url`` None means 'no explicit URL given'.

    FOOTGUN GUARD: this script targets the Firestore of whichever env ``--env``
    selected (default dev). A bare invocation used to write the localhost
    DEFAULT over ext-apps-map's DEPLOYED Cloud Run URL, silently breaking it
    (the deployed backend can't reach localhost:3001). So: only write
    ext-apps-map's URL when one is EXPLICITLY given (``--url``/``--public-url``).
    With no explicit URL we PRESERVE whatever is already there — a bare run that
    just wants to (re)seed the loopback Toolbox entry can no longer clobber it.
    """
    if url is None:
        existing = fs.get_document(COLLECTION, "ext-apps-map")
        if existing and existing.get("url"):
            print(f"ext-apps-map: preserving existing url={existing['url']} (no --url/--public-url given)")
            return
        url = DEFAULT_LOCAL_URL  # first-time local seed, nothing to clobber
    config = {**EXT_APPS_MAP_CONFIG, "url": url}
    if dry_run:
        print(f"[dry-run] would write mcp_servers/ext-apps-map: url={url}")
        return
    fs.set_document(COLLECTION, "ext-apps-map", config)
    print(f"Seeded mcp_servers/ext-apps-map: url={url}")


def _seed_toolbox_row(doc_id: str, config: dict, url: str, *, dry_run: bool) -> None:
    """Write a Toolbox row, PRESERVING an existing URL.

    The loopback host is the same everywhere; the PATH is not. It names the
    toolset, and a deployed env points at a customer's toolset rather than the
    template default, where this script's defaults say ``/mcp/example``.

    Until 2026-09-05 these two rows were written unconditionally, on the
    docstring's claim that the URL is "the same in every environment". It is
    not, and a bare run of this script against prod would have repointed both
    at the example toolset — silently breaking the PPA and BigQuery skills,
    which are the two most load-bearing things the deployment has.

    So: same rule as ext-apps-map. Only write a URL that was asked for
    explicitly; otherwise keep what is there.
    """
    existing = fs.get_document(COLLECTION, doc_id)
    if existing and existing.get("url") and existing.get("url") != url:
        print(f"{doc_id}: preserving existing url={existing['url']} (differs from the default {url})")
        return
    row = {**config, "url": url}
    if dry_run:
        print(f"[dry-run] would write mcp_servers/{doc_id}: url={url}")
        return
    fs.set_document(COLLECTION, doc_id, row)
    print(f"Seeded mcp_servers/{doc_id}: url={url}")


def seed_toolbox(url: str = TOOLBOX_URL, *, dry_run: bool = False) -> None:
    """Seed the MCP Toolbox sidecar entry (preserving a customised URL)."""
    _seed_toolbox_row("toolbox", TOOLBOX_CONFIG, url, dry_run=dry_run)


def seed_toolbox_bq(url: str = TOOLBOX_BQ_URL, *, dry_run: bool = False) -> None:
    """Seed the scoped ad-hoc BigQuery toolset (v6.23.0 TENANT-BQ).

    Same sidecar as ``seed_toolbox``, same loopback-only rationale — the only
    difference is the toolset path. Takes no ``--public-url`` for the same reason:
    a non-loopback URL would mean the database gateway had been exposed to the
    network, which the design forbids.
    """
    _seed_toolbox_row("toolbox-bq", TOOLBOX_ONE_BQ_CONFIG, url, dry_run=dry_run)


def seed_browser(url: str | None, *, dry_run: bool = False) -> None:
    """Seed the browser MCP entry. ``url`` None means 'no explicit URL given'.

    Same footgun as ext-apps-map: the URL is per-env, so a bare run with no
    ``--browser-url`` must PRESERVE what is already there rather than write a
    default over a deployed Cloud Run service.

    This row existed only as a hand-made Firestore document until 2026-09-04 —
    it worked on dev and test because someone had written it by hand, and a
    fresh environment would simply not have had a browser. The template guard
    (`admin.mcp_registry_check`) caught it the moment web-browser gained a
    SKILL.md that declares the server.
    """
    existing = fs.get_document(COLLECTION, "browser")
    if url is None:
        if existing and existing.get("url"):
            print(f"browser: preserving existing url={existing['url']} (no --browser-url given)")
            return
        print("browser: SKIPPED — no --browser-url given and no existing row to preserve.")
        print("  The service URL is per-env; pass --browser-url https://platform-browser-<hash>-ew.a.run.app/mcp")
        return
    config = {**BROWSER_CONFIG, "url": url}
    if dry_run:
        print(f"[dry-run] would write mcp_servers/browser: url={url}")
        return
    fs.set_document(COLLECTION, "browser", config)
    print(f"Seeded mcp_servers/browser: url={url}")


def seed_catalog(url: str | None = None, browser_url: str | None = None, *, dry_run: bool = False) -> None:
    """Write every server this script knows into the bound Firestore.

    THE one list of seedable servers: ``main`` (a deployed env) and
    ``seed_local`` (LOCAL_MODE boot) both call it, so a server added here
    reaches local dev with no extra step. Keep it in sync with
    ``admin.mcp_registry_check.KNOWN_SEEDABLE_SERVER_IDS``.
    """
    print(f"seed_mcp_servers: ext-apps-map url = {url or '(preserve existing / local default)'}")
    seed_ext_apps_map(url, dry_run=dry_run)
    # The Toolbox sidecar's URL is loopback in every env (see TOOLBOX_CONFIG),
    # so it is deliberately NOT affected by --url / --public-url — those exist to
    # re-target ext-apps-map at a deployed service.
    seed_toolbox(dry_run=dry_run)
    seed_toolbox_bq(dry_run=dry_run)
    # Google-operated endpoint, same URL in every env — like the Toolbox rows it
    # is unaffected by --url / --public-url.
    seed_maps_grounding(dry_run=dry_run)
    # Per-env URL like ext-apps-map, so it preserves rather than clobbers.
    print(f"seed_mcp_servers: browser url = {browser_url or '(preserve existing)'}")
    seed_browser(browser_url, dry_run=dry_run)
    # Google's hosted Workspace MCP servers, same URLs everywhere; each call
    # needs the caller's own connected grant. In seed_catalog (not main) so
    # LOCAL_MODE gets the rows too.
    seed_google_workspace(dry_run=dry_run)


def seed_local() -> None:
    """Seed the catalog into the LOCAL_MODE in-memory Firestore (backend boot).

    Called from ``db.local_fixture.seed_local_templates`` so ``make dev-local``
    has the same ``mcp_servers/`` rows a deployed env gets, without anyone
    writing to a shared env's Firestore to try a branch. Refuses outside
    LOCAL_MODE: with LOCAL_MODE off ``db.firestore`` is a REAL project.
    """
    from config.local_mode import is_local_mode

    if not is_local_mode():
        raise RuntimeError("seed_local() is LOCAL_MODE-only — use `--env <env>` for a real project")
    global fs
    from db import firestore as fs

    seed_catalog()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--env",
        # No named environments in a template fork (backend/scripts/_env.py is
        # deployment-private). `choices=[]` would reject every value, so only
        # constrain when we actually have a set; the project then comes from
        # GOOGLE_CLOUD_PROJECT via project_for_env().
        choices=sorted(ENVIRONMENTS) or None,
        default="dev",
        help=(
            "Target environment (default: dev). Issue #14: every env's "
            "mcp_servers/ registry needs its OWN seed run — Firestore state "
            "never promotes with code, and a missing registry doc hard-500s "
            "every skill that declares the server (G42)."
        ),
    )
    url_group = parser.add_mutually_exclusive_group()
    url_group.add_argument(
        "--url",
        default=None,
        help=(
            f"MCP server URL (default: {DEFAULT_LOCAL_URL}). "
            "DEPRECATED for non-loopback URLs — use --public-url so the "
            "override is explicit in the script invocation."
        ),
    )
    url_group.add_argument(
        "--public-url",
        default=None,
        help=(
            "Explicit non-loopback URL (e.g. the deployed Cloud Run URL). "
            "Required for any URL that isn't 127.0.0.1/localhost so a "
            "stray `--url <public>` invocation can't silently re-target "
            "the seed at a wrong environment."
        ),
    )
    parser.add_argument(
        "--browser-url",
        help="Browser service MCP URL for this env (https://platform-browser-<hash>-ew.a.run.app/mcp). Omitted = preserve existing.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Print what would be written, don't touch Firestore",
    )
    args = parser.parse_args()

    # Pin the project BEFORE importing db.firestore (it reads GCP_PROJECT at
    # import — gotcha_gcp_project_env_shadow). Exits loudly on a mismatch.
    pin_project_for_env(args.env)
    global fs
    from db import firestore as fs

    # G42: resolve which URL to seed with. None = 'no explicit URL' → preserve an
    # existing ext-apps-map URL rather than downgrade it to the localhost default.
    url = args.public_url or args.url
    print(f"seed_mcp_servers: env = {args.env} ({project_for_env(args.env)})")
    seed_catalog(url, args.browser_url, dry_run=args.dry_run)


if __name__ == "__main__":
    main()
