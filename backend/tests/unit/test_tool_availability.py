"""Per-deployment tool availability: packs, env gates, TOOL_HIDE.

Design: docs/design/template/template-tool-availability.md.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from adk import tool_availability as ta
from adk.tools import TOOL_CATALOG, TOOL_PACK_DESCRIPTIONS

REPO = Path(__file__).resolve().parents[3]
SPEC_SCRIPT = REPO / "scripts" / "deploy-run-service.sh"

PACKED = {"name": "p", "pack": "energy"}
GATED = {"name": "g", "requires_env": ("SVC_A", "SVC_B")}
CORE = {"name": "c"}


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    for name in (ta.PACKS_ENV, ta.HIDE_ENV, "LOCAL_MODE", "SVC_A", "SVC_B"):
        monkeypatch.delenv(name, raising=False)


# === packs ===


def test_packs_are_off_by_default_in_a_deployed_env():
    assert ta.enabled_packs() == frozenset()
    assert ta.unavailable_reason(PACKED) == "pack 'energy' is not enabled (TOOL_PACKS)"
    assert ta.unavailable_reason(CORE) is None


def test_local_mode_with_packs_unset_offers_every_pack(monkeypatch):
    monkeypatch.setenv("LOCAL_MODE", "1")
    assert ta.enabled_packs() is None
    assert ta.unavailable_reason(PACKED) is None


def test_local_mode_respects_an_explicit_empty_value(monkeypatch):
    # Set-but-empty is a decision ("none"), not "unset" — a contributor can
    # reproduce a deployment that enables no packs.
    monkeypatch.setenv("LOCAL_MODE", "1")
    monkeypatch.setenv(ta.PACKS_ENV, "")
    assert ta.unavailable_reason(PACKED) is not None


@pytest.mark.parametrize("raw", ["energy", "ailang, energy", "ailang,energy", " energy  ailang ", "*"])
def test_enabled_pack_is_offered(monkeypatch, raw):
    monkeypatch.setenv(ta.PACKS_ENV, raw)
    assert ta.unavailable_reason(PACKED) is None


def test_other_pack_enabled_still_hides(monkeypatch):
    monkeypatch.setenv(ta.PACKS_ENV, "ailang")
    assert ta.unavailable_reason(PACKED) is not None


# === requires_env ===


def test_requires_env_hides_when_none_is_set():
    assert ta.unavailable_reason(GATED) == "needs SVC_A or SVC_B"


@pytest.mark.parametrize("value", ["", "false", "0", "no", "off", "FALSE"])
def test_requires_env_treats_falsy_values_as_unset(monkeypatch, value):
    monkeypatch.setenv("SVC_A", value)
    assert ta.unavailable_reason(GATED) is not None


def test_requires_env_is_any_of(monkeypatch):
    monkeypatch.setenv("SVC_B", "https://svc.example.com")
    assert ta.unavailable_reason(GATED) is None


def test_requires_env_accepts_a_bare_string(monkeypatch):
    entry = {"name": "s", "requires_env": "SVC_A"}
    assert ta.unavailable_reason(entry) == "needs SVC_A"
    monkeypatch.setenv("SVC_A", "true")
    assert ta.unavailable_reason(entry) is None


# === TOOL_HIDE ===


def test_tool_hide_removes_a_core_tool(monkeypatch):
    monkeypatch.setenv(ta.HIDE_ENV, "x, c")
    assert ta.unavailable_reason(CORE) == "hidden by TOOL_HIDE"


def test_filter_keeps_order_and_drops_unavailable(monkeypatch):
    monkeypatch.setenv("SVC_A", "1")
    assert [e["name"] for e in ta.filter_offered([GATED, PACKED, CORE])] == ["g", "c"]


def test_unavailable_tools_ignores_names_outside_the_catalog():
    out = ta.unavailable_tools(["extract_ppa_clauses", "mcp", "structured_extraction", "google_search"])
    assert set(out) == {"extract_ppa_clauses"}


# === the shipped catalog ===


def test_every_pack_in_the_catalog_is_declared():
    undeclared = {
        e["name"]: e["pack"] for e in TOOL_CATALOG if e.get("pack") and e["pack"] not in TOOL_PACK_DESCRIPTIONS
    }
    assert not undeclared, (
        f"catalog entries name packs nobody declared: {undeclared}. Add each to "
        "adk.tools.TOOL_PACK_DESCRIPTIONS (or the private package's TOOL_PACKS)."
    )


def test_every_required_env_is_set_by_the_deploy_script():
    """A typo in requires_env hides the tool in every env, forever, silently."""
    deployed = set(re.findall(r"--set-env-vars=\"?(?:\^\|\^)?([A-Z0-9_]+)=", SPEC_SCRIPT.read_text(encoding="utf-8")))
    # Optional secrets are mounted from a "NAME=secret:version,..." substitution.
    cloudbuild = (SPEC_SCRIPT.parents[1] / "cloudbuild.yaml").read_text(encoding="utf-8")
    for mounts in re.findall(r"^  _GOOGLE_DRIVE_SECRETS: '([^']*)'", cloudbuild, re.M):
        deployed |= {pair.split("=")[0] for pair in mounts.split(",")}
    missing = {e["name"]: n for e in TOOL_CATALOG for n in ta.required_env(e) if n not in deployed}
    assert not missing, f"requires_env names the deploy never sets: {missing}"


def test_core_tools_are_offered_in_a_bare_deployment():
    names = {e["name"] for e in ta.offered_catalog()}
    assert {"google_search", "url_processing", "list_documents", "get_document_content"} <= names
    assert "extract_ppa_clauses" not in names
    assert "ailang_messages" not in names
    assert "browse" not in names


def test_customer_tools_carry_a_pack():
    by_name = {e["name"]: e for e in TOOL_CATALOG}
    for name in ("extract_ppa_clauses", "compare_ppa_contracts", "map_ppa_obligations", "entsoe_day_ahead_prices"):
        assert by_name[name].get("pack") == "energy", name
    for name in ("ailang_messages", "ailang_inbox_list", "ailang_inbox_read", "ailang_inbox_ack"):
        assert by_name[name].get("pack") == "ailang", name


# === private packages ===


def test_private_tool_pack_tags_entries_without_their_own(monkeypatch):
    import types

    import extensions

    mod = types.SimpleNamespace(
        TOOL_REGISTRY={},
        TOOL_PACK="acme",
        TOOL_PACKS={"acme": "Acme integration."},
        TOOL_CATALOG=[{"name": "acme_a"}, {"name": "acme_b", "pack": "other"}],
    )
    monkeypatch.setattr(extensions, "private_packages", lambda: ["acme"])
    monkeypatch.setattr(extensions, "_optional_module", lambda pkg, module: mod)

    _, catalog = extensions.private_tools()
    assert [e.get("pack") for e in catalog] == ["acme", "other"]
    assert extensions.private_tool_packs() == {"acme": "Acme integration."}
