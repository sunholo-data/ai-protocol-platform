import { NextResponse, type NextRequest } from "next/server";
import {
  cookieOptions,
  getOidcServerConfig,
  getRealmClient,
  SESSION_COOKIE_NAME,
} from "@/lib/oidc/config";
import { resolveActiveOidcSession } from "@/lib/oidc/session";
import { getOidcStore } from "@/lib/oidc/store";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";

export async function GET(req: NextRequest): Promise<NextResponse> {
  const sid = req.cookies.get(SESSION_COOKIE_NAME)?.value;
  if (!sid) {
    return NextResponse.json(
      { authenticated: false, user: null },
      { status: 401, headers: { "Cache-Control": "no-store" } },
    );
  }

  const resolved = await resolveActiveOidcSession(sid, req.nextUrl.origin);
  if (!resolved) {
    const res = NextResponse.json(
      { authenticated: false, user: null },
      { status: 401, headers: { "Cache-Control": "no-store" } },
    );
    res.cookies.set(SESSION_COOKIE_NAME, "", cookieOptions(0));
    return res;
  }

  const { session } = resolved;
  const link = await getOidcStore().getIdentityLink(session.iss, session.sub).catch(() => null);
  return NextResponse.json(
    {
      authenticated: true,
      user: {
        uid: session.actorUid,
        email: session.email || link?.email || null,
        displayName: session.name || link?.name || null,
        photoURL: null,
        provider: "oidc",
        iss: session.iss,
        sub: session.sub,
        groupTags: link?.groupTags ?? [],
      },
    },
    { status: 200, headers: { "Cache-Control": "no-store" } },
  );
}

export async function DELETE(req: NextRequest): Promise<NextResponse> {
  const sid = req.cookies.get(SESSION_COOKIE_NAME)?.value;
  const cfg = getOidcServerConfig(req.nextUrl.origin);
  const client = getRealmClient(req.nextUrl.origin);
  const store = getOidcStore();

  let idTokenHint: string | undefined;
  if (sid) {
    const existing = await store.getSession(sid);
    idTokenHint = existing?.idToken;
    await store.deleteSession(sid);
  }

  const everywhere = req.nextUrl.searchParams.get("everywhere") === "1";
  let endSessionUrl: string | undefined;
  if (everywhere && cfg && client) {
    try {
      endSessionUrl = await client.buildEndSessionUrl({
        idTokenHint,
        postLogoutRedirectUri: `${cfg.issuer}/signed-out`,
      });
    } catch {
      // Realm may not advertise end_session_endpoint; local sign-out already succeeded.
    }
  }

  const res = NextResponse.json(
    { ok: true, ...(endSessionUrl ? { endSessionUrl } : {}) },
    { status: 200, headers: { "Cache-Control": "no-store" } },
  );
  res.cookies.set(SESSION_COOKIE_NAME, "", cookieOptions(0));
  return res;
}
