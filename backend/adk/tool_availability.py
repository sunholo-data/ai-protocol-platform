"""Which catalog tools THIS deployment offers — packs and env gates.

Design: docs/design/template/template-tool-availability.md.

``TOOL_CATALOG`` (``adk/tools.py``) lists every user-selectable tool any
deployment has. Not every deployment should offer all of them: some belong to
one customer or integration, some need a service the deployment doesn't run.
Two optional fields on a catalog entry say so:

* ``pack`` — the entry belongs to a named pack, offered only where the
  deployment enables it (``TOOL_PACKS``, comma-separated; ``*`` = all; unset or
  empty = none, except under ``LOCAL_MODE`` where unset means all).
* ``requires_env`` — a tuple of env var names; offered when ANY is truthy
  (set, and not ``false``/``0``/``no``/``off``). Cloud Build mounts these only
  where the service is switched on, the ``GATED_SERVER_ENVS`` convention.

``TOOL_HIDE`` (comma-separated names) hides individual tools on top.

An entry with neither field is core and offered everywhere — so a new
general-purpose tool reaches every fork without anyone opting in.

Availability governs what is OFFERED (the picker, skill save, the seeder). It
never changes what RESOLVES: ``TOOL_REGISTRY`` is untouched, so an existing
skill that declares a now-hidden tool still builds.

The env is read on every call: the catalog is a few dozen entries, and a live
read keeps tests and local edits honest.
"""

from __future__ import annotations

import os
import re
from collections.abc import Iterable, Mapping
from typing import Any

from config.local_mode import is_local_mode

PACKS_ENV = "TOOL_PACKS"
HIDE_ENV = "TOOL_HIDE"

_FALSY = {"", "false", "0", "no", "off"}


def _split(raw: str) -> set[str]:
    return {part for part in re.split(r"[,\s|]+", raw.strip()) if part}


def _truthy(name: str) -> bool:
    return os.environ.get(name, "").strip().lower() not in _FALSY


def enabled_packs() -> frozenset[str] | None:
    """Packs this deployment enables; ``None`` means every pack (``*``)."""
    raw = os.environ.get(PACKS_ENV)
    if raw is None:
        return None if is_local_mode() else frozenset()
    names = _split(raw)
    if "*" in names:
        return None
    return frozenset(names)


def hidden_tools() -> frozenset[str]:
    """Tool names ``TOOL_HIDE`` removes from the offer."""
    return frozenset(_split(os.environ.get(HIDE_ENV, "")))


def required_env(entry: Mapping[str, Any]) -> tuple[str, ...]:
    """An entry's ``requires_env`` as a tuple (a bare string is one name)."""
    value = entry.get("requires_env") or ()
    return (value,) if isinstance(value, str) else tuple(value)


def unavailable_reason(entry: Mapping[str, Any]) -> str | None:
    """``None`` when this deployment offers ``entry``; else why not, for a person."""
    if entry["name"] in hidden_tools():
        return f"hidden by {HIDE_ENV}"
    pack = entry.get("pack")
    if pack:
        packs = enabled_packs()
        if packs is not None and pack not in packs:
            return f"pack {pack!r} is not enabled ({PACKS_ENV})"
    needs = required_env(entry)
    if needs and not any(_truthy(name) for name in needs):
        return "needs " + " or ".join(needs)
    return None


def filter_offered(catalog: Iterable[Mapping[str, Any]]) -> list[Mapping[str, Any]]:
    """The entries of ``catalog`` this deployment offers, in order."""
    return [entry for entry in catalog if unavailable_reason(entry) is None]


def offered_catalog() -> list[Mapping[str, Any]]:
    """``TOOL_CATALOG`` minus what this deployment doesn't offer."""
    from adk.tools import TOOL_CATALOG

    return filter_offered(TOOL_CATALOG)


def unavailable_tools(names: Iterable[str]) -> dict[str, str]:
    """``{name: reason}`` for each of ``names`` that is in the catalog but not offered here.

    Names outside the catalog (``mcp``, ``structured_extraction``, toolset tools)
    are not this module's concern and never appear.
    """
    from adk.tools import TOOL_CATALOG

    by_name = {entry["name"]: entry for entry in TOOL_CATALOG}
    out: dict[str, str] = {}
    for name in names:
        entry = by_name.get(name)
        if entry is None:
            continue
        reason = unavailable_reason(entry)
        if reason is not None:
            out[name] = reason
    return out
