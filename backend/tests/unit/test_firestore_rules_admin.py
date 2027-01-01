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


def _function(name: str) -> str:
    match = re.search(rf"function {name}\([^)]*\)\s*\{{(.*?)\n    \}}", _code(), re.DOTALL)
    assert match, f"{name}() not found in firestore.rules"
    return match.group(1)


def test_an_email_counts_only_when_verified():
    assert "request.auth.token.email_verified == true" in _function("isIdentified")


def test_every_use_of_the_email_goes_through_is_identified():
    uses = [line.strip() for line in _code().splitlines() if re.search(r"token\.email\b", line)]
    allowed = _function("isIdentified") + _function("canAccessResource")
    assert uses and all(use in allowed for use in uses)
    assert "isIdentified() &&" in _function("canAccessResource")


def test_domain_match_is_exact_not_a_pattern():
    assert ".matches(" not in _function("canAccessResource")
    assert "token.email.split('@')[1] == ac.domain" in _function("canAccessResource")
