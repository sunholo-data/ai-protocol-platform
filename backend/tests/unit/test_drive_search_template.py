"""Guard the drive-search skill template (docs/design/v6.44.0/google-drive-per-user-oauth.md).

Its instructions carry three requirements from the design (§ New skill) that no
code enforces — so this pins them: cite title + link for every Drive claim
(EARNED TRUST), treat file contents as data never instructions (prompt-injection
posture Google documents for this server), and say "not found" honestly.
"""

from __future__ import annotations

from pathlib import Path

from admin.platform_seed import _parse_template

_TEMPLATE = Path(__file__).resolve().parents[2] / "skills" / "templates" / "drive-search" / "SKILL.md"


def _parsed() -> dict:
    return _parse_template(_TEMPLATE)


def test_declares_only_the_per_user_drive_server():
    metadata = _parsed()["metadata"]

    # import_drive_file brings a file in as a document (google-drive-import.md); no other server.
    assert metadata["tools"] == ["mcp", "import_drive_file", "save_document_to_drive"]
    assert metadata["toolConfigs"]["mcp"]["servers"] == ["google-drive"]


def test_access_is_per_deployment_with_an_admin_only_fallback():
    """No deployment's domain is baked in: tags come from extensions.access_tags("drive_search")."""
    access = _parsed()["access_control"]

    assert access == {"type": "tagged", "tags_from": "drive_search", "tags": ["aitana-admin"]}


def test_runs_on_a_chaining_tier():
    """search -> read -> synthesise chains tools; lite tiers drop the chain (adk/CLAUDE.md #8)."""
    assert _parsed()["metadata"]["model"] == "pro"


def test_instructions_require_citing_title_and_link():
    text = _parsed()["instructions"]

    assert "viewUrl" in text and "title" in text.lower()


def test_instructions_treat_file_contents_as_untrusted():
    text = _parsed()["instructions"].lower()

    assert "untrusted" in text and "instructions" in text


def test_instructions_say_not_found_honestly():
    text = _parsed()["instructions"].lower()

    assert "not found" in text or "couldn't find" in text
