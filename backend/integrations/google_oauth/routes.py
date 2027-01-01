"""Routes for connecting a user's Google account (the enabled Workspace products) — /api/integrations/google/*.

| Method | Path       | Auth                         |
|--------|------------|------------------------------|
| GET    | /connect   | Firebase bearer              |
| GET    | /callback  | signed ``state`` (bearer-less) |
| GET    | /status    | Firebase bearer              |
| GET    | /usage     | Firebase bearer (numbers: platform admins) |
| DELETE | (root)     | Firebase bearer              |

``/callback`` is reached by a top-level browser navigation from Google
through the frontend proxy, so it carries no bearer: the signed, single-use
state is its only auth. Every outcome redirects to ``/settings`` with
``connected=google`` or ``connect_error=<code>`` — a visible terminal state,
never a blank page (NEVER SILENT). Redirects are relative, so they resolve on
the frontend origin the browser is already on.

Design: docs/design/v6.44.0/google-drive-per-user-oauth.md
"""

from __future__ import annotations

import asyncio
import logging
import time
from urllib.parse import urlencode

from fastapi import APIRouter, Body, Depends, HTTPException, Query
from fastapi.responses import RedirectResponse

from auth import User, _operator_domains, get_current_user
from integrations.google_oauth import crypto, file_choices, google_api, products, quota, state, store
from integrations.google_oauth.broker import token_broker
from integrations.google_oauth.config import GoogleOAuthNotConfigured

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/integrations/google", tags=["integrations"])

SETTINGS_PATH = "/settings"


class _ConnectFailed(Exception):
    """Ends the callback with ``?connect_error=<code>``."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def _to_settings(**params: str) -> RedirectResponse:
    return RedirectResponse(f"{SETTINGS_PATH}?{urlencode(params)}", status_code=302)


@router.get("/connect")
async def connect(user: User = Depends(get_current_user)) -> dict:  # noqa: B008
    """Start the flow: returns ``{"authUrl": ...}`` for the browser to navigate to."""
    if not user.email or user.auth_mode == "anonymous_group_id":
        raise HTTPException(status_code=403, detail="Connecting Google requires a signed-in organisation account")
    if not user.email_verified:
        # The callback links whichever Google account matches state.email. An unverified address can be
        # self-registered by anyone, so without this a squatter could start the flow, phish the real
        # owner's consent, and receive their Drive grant on the squatter's uid.
        raise HTTPException(
            status_code=403,
            detail="Connecting Google requires a verified email — sign in with Google, or verify your email first",
        )
    try:
        nonce = state.new_nonce()
        verifier, challenge = state.new_pkce_pair()
        signed_state = state.mint_state(uid=user.uid, email=user.email, nonce=nonce)
        auth_url = google_api.authorization_url(state=signed_state, code_challenge=challenge)
    except GoogleOAuthNotConfigured as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    store.create_pending(nonce, uid=user.uid, code_verifier=verifier)
    return {"authUrl": auth_url}


@router.get("/callback")
async def callback(
    code: str | None = None,
    state_token: str | None = Query(default=None, alias="state"),  # `state` would shadow the module
    error: str | None = None,
):
    """OAuth redirect target. Bearer-less: authenticated by the signed state alone."""
    try:
        uid, status = await _complete_connect(code=code, signed_state=state_token, google_error=error)
    except _ConnectFailed as failure:
        logger.warning("google_oauth: connect failed: %s", failure.code)
        return _to_settings(connect_error=failure.code)
    except GoogleOAuthNotConfigured as exc:
        logger.error("google_oauth: callback hit an unconfigured environment: %s", exc)
        return _to_settings(connect_error="not_configured")
    except Exception:
        logger.exception("google_oauth: unexpected callback failure")
        return _to_settings(connect_error="unexpected")

    logger.info("google_oauth: uid=%s connected Google (status=%s)", uid, status)
    if status == "incomplete":
        return _to_settings(connect_error="no_product_scopes")
    return _to_settings(connected="google")


async def _complete_connect(
    *, code: str | None, signed_state: str | None, google_error: str | None
) -> tuple[str, store.TokenStatus]:
    if not signed_state:
        raise _ConnectFailed("invalid_state")
    try:
        claims = state.verify_state(signed_state)
    except state.InvalidState as exc:
        raise _ConnectFailed("invalid_state") from exc

    # Consume before anything else so a state is spent even if the user declined.
    pending = store.consume_pending(claims.nonce)
    if pending is None or pending.uid != claims.uid:
        raise _ConnectFailed("invalid_state")
    if google_error:
        raise _ConnectFailed("access_denied" if google_error == "access_denied" else "google_error")
    if not code:
        raise _ConnectFailed("invalid_request")

    try:
        tokens = await google_api.exchange_code(code=code, code_verifier=pending.code_verifier)
    except google_api.GoogleOAuthError as exc:
        raise _ConnectFailed("exchange_failed") from exc
    if not tokens.refresh_token or not tokens.id_token:
        raise _ConnectFailed("exchange_failed")

    try:
        identity = await google_api.verify_id_token(tokens.id_token)
    except google_api.GoogleOAuthError as exc:
        await google_api.revoke_token(tokens.refresh_token)
        raise _ConnectFailed("exchange_failed") from exc
    google_email = str(identity.get("email", ""))
    if not identity.get("email_verified") or google_email.lower() != claims.email.lower():
        # A different Google account than the signed-in user: never link it, and don't leave its grant live.
        await google_api.revoke_token(tokens.refresh_token)
        raise _ConnectFailed("email_mismatch")
    if not _is_org_account(identity):
        await google_api.revoke_token(tokens.refresh_token)
        raise _ConnectFailed("not_org_account")

    excess = sorted(set(tokens.scopes) - products.allowed_grant_scopes())
    if excess:
        # Least privilege: never store a grant that can do more than the enabled products need.
        # Revoking drops the whole grant for this client, so the next connect is clean.
        logger.warning("google_oauth: refusing a grant with scopes beyond the enabled products: %s", excess)
        await google_api.revoke_token(tokens.refresh_token)
        raise _ConnectFailed("excess_scopes")

    # Google's consent screen lets a person untick scopes: store what was granted,
    # and call it usable when it covers at least one enabled product.
    status: store.TokenStatus = "active" if products.covers_any(tokens.scopes) else "incomplete"
    store.save_record(
        claims.uid,
        store.GoogleTokenRecord(
            refresh_token_enc=crypto.encrypt(tokens.refresh_token, uid=claims.uid),
            google_email=google_email,
            scopes=tokens.scopes,
            status=status,
            connected_at=time.time(),
        ),
    )
    return claims.uid, status


def _is_org_account(identity: dict) -> bool:
    """A Workspace account of this deployment's organisation.

    ``hd`` is present only on Workspace accounts and names the org's PRIMARY domain — not
    the email's domain, which differs for addresses on a secondary domain. So: require
    ``hd``, and when the deployment declares its operator domains, require ``hd`` among
    them. Without that config (local dev) the Internal consent screen is the org boundary;
    this check keeps it true for an env configured with an External screen.
    """
    hosted_domain = str(identity.get("hd", "")).lower()
    if not hosted_domain:
        return False
    org_domains = {d.lower() for d in _operator_domains()}
    return not org_domains or hosted_domain in org_domains


@router.get("/status")
async def connection_status(user: User = Depends(get_current_user)) -> dict:  # noqa: B008
    record = store.get_record(user.uid)
    granted = record.scopes if record is not None and record.status == "active" else []
    states = products.product_states(granted)
    listing = [{"key": p.key, "label": p.label, "state": states[p.key]} for p in products.enabled_products()]
    if record is None:
        return {"connected": False, "googleEmail": None, "scopes": [], "status": "not_connected", "products": listing}
    return {
        "connected": record.status == "active",
        "googleEmail": record.google_email,
        "scopes": record.scopes,
        "status": record.status,
        "products": listing,
    }


@router.get("/usage")
async def workspace_usage(user: User = Depends(get_current_user)) -> dict:  # noqa: B008
    """Today's use of Google's daily allowance per product (the Activity tab's ? and chips).

    Platform admins get every product, the 7-day history and the per-minute limits;
    everyone else only the products at 80% or more, so a near or reached limit explains
    itself. The allowance belongs to the whole deployment, not to one person.
    """
    from auth.admin_roles import is_platform_admin

    return quota.for_person(await quota.usage(), admin=is_platform_admin(user.group_tags))


@router.get("/files")
async def decided_files(user: User = Depends(get_current_user)) -> dict:  # noqa: B008
    """The files this person told Google "always allow" for, or blocked (Settings → Google)."""
    return {"files": await asyncio.to_thread(file_choices.list_for, user.uid)}


@router.post("/files/{file_id}")
async def block_file(
    file_id: str,
    blocked: bool = Body(..., embed=True),
    user: User = Depends(get_current_user),  # noqa: B008
) -> dict:
    """Block (or unblock) one of the person's listed files. A block stops the platform
    calling Google on that file at all, so it also overrides a saved "always allow"."""
    row = await asyncio.to_thread(file_choices.set_blocked, user.uid, file_id, blocked)
    if row is None:
        raise HTTPException(status_code=404, detail="That file isn't in your list.")
    return row


@router.delete("")
async def disconnect(user: User = Depends(get_current_user)) -> dict:  # noqa: B008
    """Revoke at Google (best effort) and forget the grant. Idempotent.

    ``googleRevocation`` is ``revoked``, ``not_needed`` (nothing was connected) or
    ``failed`` — then the grant may still be live at Google, and the UI should
    point the user at myaccount.google.com/permissions (NEVER SILENT).
    """
    record = store.get_record(user.uid)
    revocation = "not_needed"
    if record is not None:
        try:
            revoked = await google_api.revoke_token(crypto.decrypt(record.refresh_token_enc, uid=user.uid))
        except (crypto.DecryptionError, GoogleOAuthNotConfigured):
            logger.warning("google_oauth: uid=%s grant undecryptable; forgetting it without revoking", user.uid)
            revoked = False
        if not revoked:
            logger.warning("google_oauth: uid=%s revoke at Google failed; grant may still be live there", user.uid)
        revocation = "revoked" if revoked else "failed"
        store.delete_record(user.uid)
    token_broker.forget(user.uid)
    try:
        # Approvals can hold an approved Google result for a few minutes; none outlives the connection.
        from integrations.google_oauth import workspace_approvals

        await asyncio.to_thread(workspace_approvals.forget_user, user.uid)
        await asyncio.to_thread(file_choices.forget_user, user.uid)
    except Exception:
        logger.exception("google_oauth: uid=%s could not delete Google approvals on disconnect", user.uid)
    return {"connected": False, "googleRevocation": revocation}
