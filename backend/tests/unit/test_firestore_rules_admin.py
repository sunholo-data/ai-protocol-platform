"""firestore.rules — admin comes from the signed group tag, never an email address.

The rules used to grant admin to a hardcoded address as well. On a deployment
with open sign-up, anyone could register that address and become admin.
"""

from __future__ import annotations

import re
from pathlib import Path

RULES = Path(__file__).resolve().parents[3] / "firestore.rules"


def _code() -> str:
    return "\n".join(re.sub(r"//.*", "", line) for line in RULES.read_text(encoding="utf-8").splitlines())


def test_rules_contain_no_hardcoded_email_address():
    assert re.findall(r"""['"][^'"\s]+@[^'"\s]+\.[^'"\s]+['"]""", _code()) == []


def test_is_admin_uses_only_the_group_tag():
    match = re.search(r"function isAdmin\(\)\s*\{(.*?)\}", _code(), re.DOTALL)
    assert match, "isAdmin() not found in firestore.rules"
    body = match.group(1)
    assert "groupTags.hasAny(['aitana-admin'])" in body
    assert "token.email" not in body
    assert "||" not in body


def test_identity_requires_a_verified_email():
    match = re.search(r"function isIdentified\(\)\s*\{(.*?)\}", _code(), re.DOTALL)
    assert match, "isIdentified() not found in firestore.rules"
    assert "request.auth.token.email_verified == true" in match.group(1)


def test_email_domain_is_compared_exactly_not_as_a_pattern():
    """`matches()` takes a regex, so the dots in a stored domain match any character."""
    assert "token.email.matches(" not in _code()
    assert "token.email.split('@')[1] == ac.domain" in _code()
