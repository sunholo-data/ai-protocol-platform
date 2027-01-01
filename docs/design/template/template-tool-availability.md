# Tool availability per deployment: packs and env gates

**Status:** ✅ Shipped (2026-11-26)
**Source:** a downstream fork, 2026-11-26: "when I make a new skill, it's listing
a lot of tools that only make sense under other forks."
**Scope:** Backend (`adk/tools.py`, `adk/tool_availability.py`, `/api/tools`,
skill save, the platform seeder) + deploy plumbing (`_TOOL_PACKS`, `_TOOL_HIDE`).

## Problem

The Skill Studio tool picker lists every entry in `TOOL_CATALOG`: the public list
in `backend/adk/tools.py` plus every private package's `tools.py` catalog. The
only filter was the caller's `tool_permissions` (Firestore), and most deployments
grant `["*"]` there. So every fork offered every tool, including:

- **Customer-specific tools.** The energy-contract tools (PPA clause extraction,
  contract comparison, obligation mapping, ENTSO-E prices) exist for one
  customer deployment. Every other fork's authors see a whole "Energy (PPA)"
  section.
- **Tools whose backing service the deployment doesn't run.** `browse` needs the
  browser service, `ask_assistant` a resident agent, `entsoe_day_ahead_prices` a
  BigQuery ingestion. Without them the tool can be picked, saved and called, and
  then reports that it isn't configured.
- **Private-tier tools merged down.** A private fork inherits every private
  package from platform-source, including integrations it has no use for.

The reverse also happened: with nowhere to put a fork's own tool except the
shared `adk/tools.py`, a fork's tools ended up as drift in a shared file. That
breaks the "public files match source byte for byte" rule on every merge.

Skills and MCP servers already have this kind of control: `templates/.fork-skip`,
the seeder's disabled-provider skip, `GATED_SERVER_ENVS`. Tools had none.

## Design

### 1. Two optional fields on a catalog entry

```python
{
    "name": "extract_ppa_clauses",
    "label": "Extract PPA clauses",
    "description": "...",
    "category": "Energy (PPA)",
    "pack": "energy",                    # offered only where the deployment enables the pack
},
{
    "name": "browse",
    ...,
    "requires_env": ("BROWSER_SERVICE_ENABLED",),   # offered only where the service is on
},
```

- **`pack`** names a group of tools that belong to one customer or integration.
  A pack is **off unless the deployment enables it**. Every pack is declared
  once, with a one-line description, in `TOOL_PACK_DESCRIPTIONS` (public) or a
  private package's `TOOL_PACKS` dict. A guard test fails on an undeclared pack.
- **`requires_env`** is a tuple of env var names. The tool is offered when **any**
  of them is set to a truthy value (non-empty and not `false`/`0`/`no`/`off`).
  This follows the `GATED_SERVER_ENVS` convention: Cloud Build mounts the var
  only where the feature is switched on, so the env already says whether the
  service exists. It is "any of" because some tools have alternative
  configurations: `ask_assistant` works with a shared `RESIDENT_AGENT_URL` *or*
  per-user residents. A guard test fails on a name the deploy pipeline doesn't
  set.
- **An entry with neither field is core** and is offered everywhere. That is the
  default on purpose: a new general-purpose upstream tool reaches every fork
  with no action. Only a tool that is specific to a customer or integration
  declares a pack.
- A private package can set a module-level `TOOL_PACK = "<name>"` in its
  `tools.py`. Every entry in its `TOOL_CATALOG` without its own `pack` then gets
  that one, so a whole integration is tagged in one line.

### 2. The deployment chooses with two substitutions

| Substitution | Env var | Meaning |
|---|---|---|
| `_TOOL_PACKS` | `TOOL_PACKS` | Packs to enable, comma-separated. `*` enables all. Empty (the default) enables none. |
| `_TOOL_HIDE` | `TOOL_HIDE` | Tool names to hide even though they would otherwise be offered: core tools this deployment doesn't want. |

These are trigger substitutions, not a file in the repo. Deployment identity
already lives in trigger substitutions, and a file that each fork edits would
conflict on every merge. Both are plumbed through `cloudbuild.yaml`,
`cloudbuild.promote.yaml` (`spec_defaults`), `backend/cloudbuild.yaml` and
`scripts/deploy-run-service.sh`. Both values may hold commas, so they are passed
with the `^|^` delimiter.

`LOCAL_MODE` with `TOOL_PACKS` unset defaults to `*`. `make dev-local` and the
workshop keep offering every pack, so a contributor can build a skill on any
pack tool without configuring packs. Env-gated tools still follow their env
locally: `browse` appears once the browser service is switched on.

### 3. One function decides, everything uses it

`adk.tool_availability.unavailable_reason(entry)` returns `None` or a reason a
person can read: `"pack 'energy' is not enabled (TOOL_PACKS)"`, `"needs
BROWSER_SERVICE_ENABLED"`, `"hidden by TOOL_HIDE"`. On top of it:

- **`offered_catalog()`** is the catalog minus unavailable entries. The env is
  read on every call. The list is a few dozen entries, so caching would save
  nothing, and reading live keeps tests and local edits honest.
- **`GET /api/tools`** returns `offered_catalog()` and then applies the caller's
  `tool_permissions` filter on top, unchanged.
- **Skill save** (`POST`/`PUT /api/skills`) refuses with `422` when the skill
  **adds** a tool that is in the catalog but unavailable here. The response
  names the tool and the reason. Tools already on the skill are kept, so an
  older skill can still be edited and saved. Names that aren't in the catalog
  (`mcp`, `structured_extraction`, toolset tools) are not this check's concern
  and pass as before.
- **The platform seeder** skips a template that declares an unavailable tool and
  lists it under `skipped_unavailable_tool`. A template-managed row it seeded
  earlier is deleted. This is the same treatment as a disabled provider or MCP
  server, so a fork doesn't hand-maintain `.fork-skip` lines for these.
- **Startup log**: `adk.tools` logs one line naming every hidden tool and why,
  so "why isn't X in the picker?" is answered in the logs.

### What does not change

- **`TOOL_CATALOG` stays complete.** Labels for tools in older chats and skills
  still resolve: Discord progress text, `toolLabels.ts`.
- **`TOOL_REGISTRY` is untouched.** A durable skill that already declares a now
  hidden tool still builds and runs. The tool reports its own unconfigured state
  as it always has, instead of the agent failing to build (a 500). Availability
  governs what is *offered*, not what *resolves*.
- **`tool_permissions` is untouched.** It remains the per-user call-time access
  plane. Availability is a per-deployment offering plane applied before it.
- **Per-skill opt-outs** ([template-tool-opt-out.md](template-tool-opt-out.md))
  are a different axis: what one skill wires, not what a deployment offers.

## Packs and gates shipped

| Tool | Gate |
|---|---|
| `extract_ppa_clauses`, `compare_ppa_contracts`, `map_ppa_obligations` | pack `energy` |
| `entsoe_day_ahead_prices` | pack `energy` + `requires_env: ENTSOE_PROJECT` |
| `ailang_messages`, `ailang_inbox_list`, `ailang_inbox_read`, `ailang_inbox_ack` | pack `ailang` |
| `browse` | `requires_env: BROWSER_SERVICE_ENABLED` |
| `ask_assistant` | `requires_env: RESIDENT_AGENT_URL` or `RESIDENT_AGENT_PER_USER` |

**Considered and left core:**
- `ai_search`: a skill can bind its own datastore in `toolConfigs`, so the
  platform-default env var doesn't decide whether it works. A fork without
  Vertex AI Search hides it with `_TOOL_HIDE=ai_search`.
- `list_bucket_documents`: generic GCS.
- `speak` and `generate_image`: their providers are configured separately and
  report their own state.

## Rollout

Packs are off by default, so **a deployment that uses a pack's tools must set
`_TOOL_PACKS` on its triggers before it deploys this change**. Otherwise those
tools leave its picker. Existing skills keep working regardless, because the
registry is unchanged and saves keep existing tools. UPGRADING.md has the steps.
No public template skill declares a pack tool, so the seeder gate deletes
nothing in a default deployment.

## Testing

- `tests/unit/test_tool_availability.py`:
  - packs on/off and `*`
  - `LOCAL_MODE` default
  - `requires_env` truthiness and any-of
  - `TOOL_HIDE`
  - every declared pack exists
  - every `requires_env` name is set by `deploy-run-service.sh`
  - private `TOOL_PACK` inheritance
- `tests/api_tests/test_tools_route.py`: the route serves `offered_catalog()`,
  then the permission filter.
- `tests/api_tests/`: skill save refuses an added unavailable tool and keeps an
  existing one.
- `tests/unit/test_platform_seed.py`: a template with an unavailable tool is
  skipped and its old row deleted.
- The deploy plumbing is covered by the existing parity guards
  (`test_cloudbuild_promote`, `test_deploy_spec_quoting`).

## Non-goals

- An admin UI to toggle packs at runtime. Packs are deployment identity, set
  where the rest of it is set.
- Changing what resolves at agent build. See "What does not change".
