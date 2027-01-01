"""tools/channel_privacy.py: shared vs private turns, and an optional policy file."""

from __future__ import annotations

import pytest

from tools import channel_privacy


@pytest.fixture
def no_policy_file(tmp_path, monkeypatch):
    monkeypatch.setattr(channel_privacy, "_POLICY_PATH", tmp_path / "absent.yaml")
    channel_privacy.policy.cache_clear()
    yield
    channel_privacy.policy.cache_clear()


def test_missing_policy_file_means_thread_and_nothing_listed(no_policy_file):
    p = channel_privacy.policy()

    assert (p.default, p.dm_only_skills, p.dm_only_tools) == ("thread", frozenset(), frozenset())


def test_an_unmarked_turn_is_not_shared(no_policy_file):
    channel_privacy.require_private("anything", always=True)  # web / CLI turn: no-op


def test_always_refuses_in_a_shared_turn_without_a_policy_entry(no_policy_file):
    turn, token = channel_privacy.begin_turn(shared=True)
    try:
        with pytest.raises(channel_privacy.PrivateOnly):
            channel_privacy.require_private("google-drive", always=True)
    finally:
        channel_privacy.end_turn(token)

    assert turn.needs_private and turn.blocked_tools == ["google-drive"]


def test_unlisted_tool_runs_in_a_shared_turn(no_policy_file):
    turn, token = channel_privacy.begin_turn(shared=True)
    try:
        channel_privacy.require_private("some_public_tool")
    finally:
        channel_privacy.end_turn(token)

    assert not turn.needs_private


def test_a_private_turn_never_refuses(no_policy_file):
    _, token = channel_privacy.begin_turn(shared=False)
    try:
        channel_privacy.require_private("google-drive", always=True)
    finally:
        channel_privacy.end_turn(token)
