import { NextResponse, type NextRequest } from "next/server";
import { getHookSecret, getOidcServerConfig } from "@/lib/oidc/config";
import { verifyAndParseHook, type InviteAccepted } from "@/lib/oidc/realmClient";
import { getOidcStore } from "@/lib/oidc/store";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";

export async function POST(req: NextRequest): Promise<NextResponse> {
  const secret = getHookSecret();
  const cfg = getOidcServerConfig(req.nextUrl.origin);
  if (!secret || !cfg) {
    return NextResponse.json(
      { error: "oidc_hook_not_configured" },
      { status: 503, headers: { "Cache-Control": "no-store" } },
    );
  }

  const rawBody = await req.text();
  const store = getOidcStore();
  const event = await verifyAndParseHook<InviteAccepted>(
    secret,
    req.headers,
    rawBody,
    (sig, expiresAt) => store.claimHookReplay(sig, expiresAt),
  );

  if (!event) {
    return new NextResponse(null, {
      status: 401,
      headers: { "Cache-Control": "no-store" },
    });
  }

  if (
    event.event !== "invite-accepted" ||
    typeof event.inviteId !== "string" ||
    !event.inviteId ||
    typeof event.userId !== "string" ||
    !event.userId
  ) {
    return NextResponse.json(
      { code: "INVALID_INVITE_PAYLOAD" },
      { status: 422, headers: { "Cache-Control": "no-store" } },
    );
  }

  const result = await store.recordAcceptedInvite({
    inviteId: event.inviteId,
    iss: cfg.issuer,
    userId: event.userId,
    email: typeof event.email === "string" ? event.email : "",
    name: typeof event.name === "string" ? event.name : "",
    payload:
      event.payload && typeof event.payload === "object"
        ? (event.payload as Record<string, unknown>)
        : {},
    profile:
      event.profile && typeof event.profile === "object"
        ? (event.profile as Record<string, unknown>)
        : {},
    acceptedAt: typeof event.acceptedAt === "string" ? event.acceptedAt : new Date().toISOString(),
  });

  return NextResponse.json(
    { ok: true, actorUid: result.actorUid, idempotent: result.alreadyProcessed },
    { status: 200, headers: { "Cache-Control": "no-store" } },
  );
}
