"""Channel reply privacy: is this turn SHARED (others can read the reply) or private?

A channel adapter that answers in a group space (a chat-server thread, a group
chat) marks the turn SHARED with :func:`begin_turn` — a context variable, so no
model output can flip it. A tool that returns one person's data calls
:func:`require_private` first: in a shared turn it raises, records that the turn
needs a private re-run, and returns nothing personal; the adapter can then re-run
the question one-to-one. The web is one-to-one, and a turn nobody marked is not
shared, so this is a no-op until a channel opts in.

Per-user MCP servers (tools/mcp/registry.py) always refuse in a shared turn.
Which other skills/tools are private is deployment policy, read from the
optional ``config/discord-reply-policy.yaml``; with no file, replies default to
the thread and nothing else is listed.
"""

from __future__ import annotations

import contextvars
import functools
from dataclasses import dataclass, field
from pathlib import Path

import yaml

_POLICY_PATH = Path(__file__).resolve().parent.parent / "config" / "discord-reply-policy.yaml"


@dataclass
class TurnPrivacy:
    shared: bool = False
    needs_private: bool = False
    blocked_tools: list[str] = field(default_factory=list)


_TURN: contextvars.ContextVar[TurnPrivacy | None] = contextvars.ContextVar("channel_turn_privacy", default=None)


class PrivateOnly(Exception):
    """Raised by require_private in a shared turn."""

    message = "That's personal data, so I only share it in a direct message — I'm sending the answer to your DMs now."


@dataclass(frozen=True)
class Policy:
    default: str
    dm_only_skills: frozenset[str]
    dm_only_tools: frozenset[str]


@functools.lru_cache(maxsize=1)
def policy() -> Policy:
    raw = yaml.safe_load(_POLICY_PATH.read_text()) if _POLICY_PATH.exists() else {}
    dm = (raw or {}).get("dm_only") or {}
    default = str((raw or {}).get("default") or "thread")
    if default not in ("thread", "dm"):
        raise ValueError(f"discord-reply-policy default must be thread|dm, got {default!r}")
    return Policy(default, frozenset(dm.get("skills") or []), frozenset(dm.get("tools") or []))


def skill_needs_private(skill: str | None) -> bool:
    p = policy()
    return p.default == "dm" or (skill or "") in p.dm_only_skills


def begin_turn(*, shared: bool) -> tuple[TurnPrivacy, contextvars.Token]:
    turn = TurnPrivacy(shared=shared)
    return turn, _TURN.set(turn)


def end_turn(token: contextvars.Token) -> None:
    _TURN.reset(token)


def require_private(tool_name: str, *, always: bool = False) -> None:
    """Call FIRST in a DM-only tool. Raises PrivateOnly in a shared turn.

    ``always=True`` refuses in every shared turn whatever the policy file
    lists: for tools that run on the CALLER's own credential (per-user MCP
    servers, e.g. Google Drive), where answering in a thread would show one
    person's access to everyone in the server. Fail closed, so a new per-user
    server can't leak because nobody added it to the YAML.
    """
    turn = _TURN.get()
    if turn is None or not turn.shared:
        return
    if always or tool_name in policy().dm_only_tools or policy().default == "dm":
        turn.needs_private = True
        turn.blocked_tools.append(tool_name)
        raise PrivateOnly(tool_name)
