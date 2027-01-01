import { NextResponse, type NextRequest } from "next/server";
import { getRealmClient } from "@/lib/oidc/config";
import { getOidcStore } from "@/lib/oidc/store";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";

export async function POST(req: NextRequest): Promise<NextResponse> {
  const client = getRealmClient(req.nextUrl.origin);
  if (!client) {
    return NextResponse.json(
      { error: "oidc_not_configured" },
      { status: 503, headers: { "Cache-Control": "no-store" } },
    );
  }

  let logoutToken = "";
  try {
    const raw = await req.text();
    const params = new URLSearchParams(raw);
    logoutToken = params.get("logout_token")?.trim() ?? "";
  } catch {
    return NextResponse.json(
      { error: "invalid_request" },
      { status: 400, headers: { "Cache-Control": "no-store" } },
    );
  }

  if (!logoutToken) {
    return NextResponse.json(
      { error: "missing_logout_token" },
      { status: 400, headers: { "Cache-Control": "no-store" } },
    );
  }

  try {
    const claims = await client.verifyBackchannelLogout(logoutToken);
    const store = getOidcStore();
    await store.deleteSessionsByLogout({
      iss: claims.iss,
      sid: claims.sid,
      sub: claims.sub,
    });
    return new NextResponse(null, {
      status: 204,
      headers: { "Cache-Control": "no-store" },
    });
  } catch (err) {
    console.warn("oidc backchannel logout rejected:", err instanceof Error ? err.message : "unknown");
    return NextResponse.json(
      { error: "invalid_logout_token" },
      { status: 400, headers: { "Cache-Control": "no-store" } },
    );
  }
}
