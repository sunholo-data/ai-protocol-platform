"""`billing_report` is gated to platform admins in the permission enforcer.

The deployment's cloud bill is the operator's data. The skill that ships the
tool is tagged `aitana-admin`, but a skill tag alone is not a gate: skills can
be copied, and the email/domain tool policy is often a `*` wildcard. So the
enforcer checks the signed role itself, and fails closed when no tags are given.
"""

from __future__ import annotations

from unittest.mock import MagicMock, patch

from adk.callbacks import make_permission_enforcer
from auth.admin_roles import PLATFORM_ADMIN_TAG


def _tool(name: str) -> MagicMock:
    t = MagicMock()
    t.name = name
    return t


def _ctx() -> MagicMock:
    c = MagicMock()
    c.agent_name = "cloud-costs"
    return c


def test_blocked_for_a_non_admin_even_when_the_policy_allows_everything():
    enforcer = make_permission_enforcer("someone@example.com", "example.com", frozenset({"resident-user"}))
    with patch("adk.callbacks.can_use_tool", return_value=True):
        out = enforcer(tool=_tool("billing_report"), args={}, tool_context=_ctx())
    assert out["eligible"] is False
    assert "platform administrators" in out["error"]


def test_fails_closed_without_tags():
    enforcer = make_permission_enforcer("someone@example.com", "example.com")
    with patch("adk.callbacks.can_use_tool", return_value=True):
        out = enforcer(tool=_tool("billing_report"), args={}, tool_context=_ctx())
    assert out["eligible"] is False


def test_allowed_for_a_platform_admin():
    enforcer = make_permission_enforcer("admin@example.com", "example.com", frozenset({PLATFORM_ADMIN_TAG}))
    with patch("adk.callbacks.can_use_tool", return_value=True):
        assert enforcer(tool=_tool("billing_report"), args={}, tool_context=_ctx()) is None


def test_admin_still_subject_to_the_tool_policy():
    enforcer = make_permission_enforcer("admin@example.com", "example.com", frozenset({PLATFORM_ADMIN_TAG}))
    with patch("adk.callbacks.can_use_tool", return_value=False):
        out = enforcer(tool=_tool("billing_report"), args={}, tool_context=_ctx())
    assert out["permitted"] is False
