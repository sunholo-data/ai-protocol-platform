"""Drift guard: cloudbuild.yaml mounts exactly the Google OAuth secrets the backend reads.

If this wiring is lost or renamed (a merge can drop a substitution silently), Drive
connect would deploy green and answer 503 "not configured" for everyone — this makes it a red test instead.
"""

from __future__ import annotations

from pathlib import Path

import yaml

from integrations.google_oauth import config

_REPO = Path(__file__).resolve().parents[3]
_CLOUDBUILD = _REPO / "cloudbuild.yaml"
_PROMOTE = _REPO / "cloudbuild.promote.yaml"
# The Cloud Run service spec both pipelines call (moved out of cloudbuild.yaml in v6.44.0).
_SPEC_SCRIPT = _REPO / "scripts" / "deploy-run-service.sh"
_SWITCH = ("_ENABLE_GOOGLE_DRIVE", "_GOOGLE_DRIVE_SECRETS")


def _pipeline(path: Path = _CLOUDBUILD) -> dict:
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def test_drive_is_off_by_default():
    """Mounting a secret that doesn't exist fails the deploy, so the default must be off."""
    assert _pipeline()["substitutions"]["_ENABLE_GOOGLE_DRIVE"] == "false"


def test_mounted_secrets_are_the_ones_the_backend_reads():
    mounts = _pipeline()["substitutions"]["_GOOGLE_DRIVE_SECRETS"].split(",")

    env_names = {m.split("=", 1)[0] for m in mounts}
    secret_refs = {m.split("=", 1)[1] for m in mounts}

    assert env_names == {
        config.CLIENT_ID_ENV,
        config.CLIENT_SECRET_ENV,
        config.STATE_SECRET_ENV,
        config.TOKEN_ENC_KEY_ENV,
    }
    assert secret_refs == {f"{name}:latest" for name in env_names}


def test_deploy_spec_appends_them_only_when_enabled():
    spec = _SPEC_SCRIPT.read_text(encoding="utf-8")

    assert 'if [ "${_ENABLE_GOOGLE_DRIVE}" = "true" ]; then\n  SECRETS="${SECRETS},${_GOOGLE_DRIVE_SECRETS}"' in spec


def test_deploy_step_forwards_the_switch_to_the_spec():
    (deploy,) = [s for s in _pipeline()["steps"] if s.get("id") == "deploy"]

    for name in _SWITCH:
        assert f"{name}=${{{name}}}" in deploy["env"], f"cloudbuild.yaml deploy step no longer forwards {name}"


def test_promotion_carries_the_switch_too():
    """Promotion runs the same spec; without these it would deploy test/prod without the Drive secrets."""
    promote = _PROMOTE.read_text(encoding="utf-8")

    assert _pipeline(_PROMOTE)["substitutions"]["_ENABLE_GOOGLE_DRIVE"] == "false"
    for name in _SWITCH:
        assert f'"{name}": "${{{name}}}"' in promote, f"cloudbuild.promote.yaml spec config misses {name}"


# Google Workspace products (docs/design/v6.46.0/google-workspace-read-write.md):
# which products the one Google connection covers. Empty means "drive only" in
# the backend, so the spec must OMIT the env var rather than set it blank.
_PRODUCTS = "_GOOGLE_WORKSPACE_PRODUCTS"


def test_products_default_to_empty_in_both_pipelines():
    assert _pipeline()["substitutions"][_PRODUCTS] == ""
    assert _pipeline(_PROMOTE)["substitutions"][_PRODUCTS] == ""


def test_products_are_forwarded_by_deploy_and_promotion():
    (deploy,) = [s for s in _pipeline()["steps"] if s.get("id") == "deploy"]
    assert f"{_PRODUCTS}=${{{_PRODUCTS}}}" in deploy["env"]
    assert f'"{_PRODUCTS}": "${{{_PRODUCTS}}}"' in _PROMOTE.read_text(encoding="utf-8")


def test_spec_requires_the_products_input():
    spec = _SPEC_SCRIPT.read_text(encoding="utf-8")
    required = spec.split("for v in ", 1)[1].split("; do", 1)[0]
    assert _PRODUCTS in required.split()


def test_spec_sets_products_only_when_non_empty():
    spec = _SPEC_SCRIPT.read_text(encoding="utf-8")

    assert (
        'if [ -n "${GOOGLE_WORKSPACE_PRODUCTS_VALUE}" ]; then\n'
        '  GOOGLE_WORKSPACE_PRODUCTS_FLAG="--set-env-vars=^@^GOOGLE_WORKSPACE_PRODUCTS=${GOOGLE_WORKSPACE_PRODUCTS_VALUE}"\n'
        "else\n"
        '  GOOGLE_WORKSPACE_PRODUCTS_FLAG=""\n'
        "fi"
    ) in spec
    assert "  ${GOOGLE_WORKSPACE_PRODUCTS_FLAG} \\\n" in spec
    # Never an unconditional (blanking) set.
    assert "--set-env-vars=GOOGLE_WORKSPACE_PRODUCTS=" not in spec
