import { timingSafeEqual } from "node:crypto";
import { NextResponse, type NextRequest } from "next/server";
import type { OidcFlowCookie } from "@/app/api/oidc/login/route";
import {
  cookieOptions,
  FLOW_COOKIE_NAME,
  getDefaultNextPath,
  getOidcServerConfig,
  getRealmClient,
  getSignInErrorPath,
  sanitizeNextPath,
  SESSION_COOKIE_MAX_AGE_SECONDS,
  SESSION_COOKIE_NAME,
  unsealCookieValue,
} from "@/lib/oidc/config";
import { getOidcStore } from "@/lib/oidc/store";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";

function safeEqual(a: string, b: string): boolean {
  const bufA = Buffer.from(a);
  const bufB = Buffer.from(b);
  if (bufA.length !== bufB.length) return false;
  return timingSafeEqual(bufA, bufB);
}

function signInErrorRedirect(origin: string, code: string): NextResponse {
  const url = new URL(getSignInErrorPath(), origin);
  url.searchParams.set("oidc_error", code);
  const res = NextResponse.redirect(url, { status: 303 });
  res.headers.set("Cache-Control", "no-store");
  res.cookies.set(FLOW_COOKIE_NAME, "", cookieOptions(0));
  return res;
}

export async function GET(req: NextRequest): Promise<NextResponse> {
  const cfg = getOidcServerConfig(req.nextUrl.origin);
  const client = getRealmClient(req.nextUrl.origin);
  if (!cfg || !client) {
    return NextResponse.json(
      { error: "oidc_not_configured" },
      { status: 503, headers: { "Cache-Control": "no-store" } },
    );
  }

  const providerError = req.nextUrl.searchParams.get("error");
  if (providerError) {
    return signInErrorRedirect(cfg.appOrigin, providerError);
  }

  const code = req.nextUrl.searchParams.get("code");
  const state = req.nextUrl.searchParams.get("state");
  const rawFlowCookie = req.cookies.get(FLOW_COOKIE_NAME)?.value;
  if (!code || !state || !rawFlowCookie) {
    return signInErrorRedirect(cfg.appOrigin, "invalid_callback");
  }

  const flow = unsealCookieValue<OidcFlowCookie>(rawFlowCookie, cfg.clientSecret);
  if (!flow || !flow.state || !flow.codeVerifier || !flow.nonce || !safeEqual(flow.state, state)) {
    return signInErrorRedirect(cfg.appOrigin, "state_mismatch");
  }

  try {
    const grant = await client.exchangeCode({
      code,
      codeVerifier: flow.codeVerifier,
      expectedNonce: flow.nonce,
    });

    // Better Auth's oauth-provider serves `email` and `name` from the OIDC
    // userinfo endpoint rather than embedding them in the ID token by default.
    let email = typeof grant.claims.email === "string" ? grant.claims.email : undefined;
    let name = typeof grant.claims.name === "string" ? grant.claims.name : undefined;
    if ((!email || !name) && typeof client.fetchUserInfo === "function") {
      try {
        const userInfo = await client.fetchUserInfo(grant.accessToken);
        if (userInfo && (!userInfo.sub || userInfo.sub === grant.claims.sub)) {
          if (!email && typeof userInfo.email === "string") email = userInfo.email;
          if (!name && typeof userInfo.name === "string") name = userInfo.name;
        }
      } catch {
        // Non-fatal: `(iss, sub)` is still the authoritative identity key.
      }
    }

    const store = getOidcStore();
    const link = await store.resolveOrCreateIdentityLink({
      iss: grant.claims.iss,
      sub: grant.claims.sub,
      provider: "auth-server",
      email,
      name,
    });

    const now = Date.now();
    const session = await store.createSession({
      sub: grant.claims.sub,
      iss: grant.claims.iss,
      actorUid: link.actorUid,
      email: email ?? link.email ?? "",
      name: name ?? link.name ?? "",
      ...(typeof grant.claims.sid === "string" ? { oidcSid: grant.claims.sid } : {}),
      accessToken: grant.accessToken,
      ...(grant.refreshToken ? { refreshToken: grant.refreshToken } : {}),
      idToken: grant.idToken,
      accessTokenExpiresAt: now + (grant.expiresIn ?? 300) * 1000,
      refreshedAt: now,
    });

    const nextPath = sanitizeNextPath(flow.next, getDefaultNextPath());
    const response = NextResponse.redirect(new URL(nextPath, cfg.appOrigin), { status: 303 });
    response.headers.set("Cache-Control", "no-store");
    response.cookies.set(FLOW_COOKIE_NAME, "", cookieOptions(0));
    response.cookies.set(
      SESSION_COOKIE_NAME,
      session.sid,
      cookieOptions(SESSION_COOKIE_MAX_AGE_SECONDS),
    );
    return response;
  } catch (err) {
    console.error("oidc callback failed:", err instanceof Error ? err.message : "unknown");
    return signInErrorRedirect(cfg.appOrigin, "exchange_failed");
  }
}
