import { NextResponse, type NextRequest } from "next/server";
import {
  cookieOptions,
  FLOW_COOKIE_MAX_AGE_SECONDS,
  FLOW_COOKIE_NAME,
  getDefaultNextPath,
  getOidcServerConfig,
  getRealmClient,
  sanitizeNextPath,
  sealCookieValue,
} from "@/lib/oidc/config";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";

export interface OidcFlowCookie {
  codeVerifier: string;
  state: string;
  nonce: string;
  next: string;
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

  const uiLocales =
    req.nextUrl.searchParams.get("ui_locales")?.trim() ||
    process.env.OIDC_DEFAULT_LOCALE?.trim() ||
    "en";
  const nextPath = sanitizeNextPath(req.nextUrl.searchParams.get("next"), getDefaultNextPath());

  const authReq = await client.createAuthorizationRequest({ uiLocales });
  const sealed = sealCookieValue(
    {
      codeVerifier: authReq.codeVerifier,
      state: authReq.state,
      nonce: authReq.nonce,
      next: nextPath,
    } satisfies OidcFlowCookie,
    cfg.clientSecret,
  );

  const response = NextResponse.redirect(authReq.url, { status: 303 });
  response.headers.set("Cache-Control", "no-store");
  response.cookies.set(FLOW_COOKIE_NAME, sealed, cookieOptions(FLOW_COOKIE_MAX_AGE_SECONDS));
  return response;
}
