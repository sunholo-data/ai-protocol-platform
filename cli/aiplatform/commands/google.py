"""`aiplatform google` — the calling user's Google account connection.

Wired to the per-user Google OAuth routes:
    GET /api/integrations/google/status   -> {connected, googleEmail, scopes, status, products}
    GET /api/integrations/google/connect  -> {authUrl}

Both act on the CLI identity (the bearer from $AIPLATFORM_ID_TOKEN / gcloud), so
`status` reports the token owner's grant, and the URL `connect` prints links the
Google account to that same user. The consent itself happens in a browser — the
callback redirects to the frontend's /settings page.

One connection covers every Google product the deployment enables (Drive,
Calendar, Gmail, Sheets…); ``products`` says which of them this grant covers.

Design: docs/design/v6.44.0/google-drive-per-user-oauth.md (§ CLI Surface),
docs/design/v6.46.0/google-workspace-read-write.md
"""

from __future__ import annotations

import json as _json

import click

from aiplatform.http import AIPlatformClient

_STATUS_PATH = "/api/integrations/google/status"
_CONNECT_PATH = "/api/integrations/google/connect"

# What to do next for each non-active state — a status line alone leaves the user guessing.
_MISSING_PRODUCTS = "Some products aren't granted. Run `aiplatform google connect` to reconnect and add them."

_NEXT_STEP = {
    "not_connected": "Run `aiplatform google connect` to link your Google account.",
    "incomplete": (
        "None of the Google permissions this deployment needs were granted on the consent screen. "
        "Run `aiplatform google connect` again and leave the permissions ticked."
    ),
    "revoked": "Google no longer accepts the grant. Run `aiplatform google connect` to reconnect.",
}


def _client(ctx: click.Context) -> AIPlatformClient:
    return AIPlatformClient(env=ctx.obj["env"])


def _get_json(ctx: click.Context, path: str) -> dict:
    """GET ``path``; a non-JSON 2xx (e.g. the frontend's HTML at a wrong URL) is an error, not a traceback."""
    payload = _client(ctx).get(path)
    if not isinstance(payload, dict):
        raise click.ClickException(
            f"GET {path} did not return a JSON object — is the backend URL right? Got: {payload!r:.200}"
        )
    return payload


@click.group()
def google() -> None:
    """Google account connection for the calling user (status, connect)."""


@google.command("status")
@click.option("--json", "as_json", is_flag=True, help="Print the raw status payload.")
@click.pass_context
def status(ctx: click.Context, as_json: bool) -> None:
    """Show whether your Google account is connected, which products it covers, and its scopes."""
    payload = _get_json(ctx, _STATUS_PATH)
    if as_json:
        click.echo(_json.dumps(payload, indent=2))
        return

    state = payload.get("status") or "unknown"
    click.echo(f"status:       {state}")
    click.echo(f"connected:    {'yes' if payload.get('connected') else 'no'}")
    if payload.get("googleEmail"):
        click.echo(f"google email: {payload['googleEmail']}")
    scopes = payload.get("scopes") or []
    if scopes:
        click.echo(f"scopes:       {', '.join(scopes)}")
    products = [p for p in payload.get("products") or [] if isinstance(p, dict)]
    if products:
        click.echo("products:")
        for product in products:
            granted = product.get("state") == "active"
            label = product.get("label") or product.get("key") or "?"
            click.echo(f"  {label}: {'on' if granted else 'not granted'}")
    next_step = _NEXT_STEP.get(state)
    if next_step is None and state == "active" and any(p.get("state") != "active" for p in products):
        next_step = _MISSING_PRODUCTS
    if next_step:
        click.echo()
        click.echo(next_step)


@google.command("connect")
@click.pass_context
def connect(ctx: click.Context) -> None:
    """Print the Google consent URL to open in a browser."""
    payload = _get_json(ctx, _CONNECT_PATH)
    auth_url = payload.get("authUrl")
    if not auth_url:
        raise click.ClickException(f"GET {_CONNECT_PATH} returned no authUrl: {payload!r}")
    click.echo("Open this URL in a browser signed in to the same Google account:")
    click.echo()
    click.echo(auth_url)
    click.echo()
    click.echo("The link is single-use and expires in 10 minutes. Afterwards, check with `aiplatform google status`.")
