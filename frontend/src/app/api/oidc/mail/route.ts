import { NextResponse, type NextRequest } from "next/server";
import { getHookSecret } from "@/lib/oidc/config";
import {
  getScalewayTemConfig,
  MailSenderNotConfiguredError,
  sendViaScalewayTem,
} from "@/lib/oidc/mailSender";
import { verifyAndParseHook, type Mail } from "@/lib/oidc/realmClient";
import { getOidcStore } from "@/lib/oidc/store";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";

export async function POST(req: NextRequest): Promise<NextResponse> {
  const secret = getHookSecret();
  if (!secret) {
    return NextResponse.json(
      { error: "oidc_hook_not_configured" },
      { status: 503, headers: { "Cache-Control": "no-store" } },
    );
  }

  const rawBody = await req.text();
  const store = getOidcStore();
  const mail = await verifyAndParseHook<Mail>(
    secret,
    req.headers,
    rawBody,
    (sig, expiresAt) => store.claimHookReplay(sig, expiresAt),
  );

  if (!mail) {
    return new NextResponse(null, {
      status: 401,
      headers: { "Cache-Control": "no-store" },
    });
  }

  if (
    typeof mail.template !== "string" ||
    typeof mail.to !== "string" ||
    typeof mail.link !== "string"
  ) {
    return NextResponse.json(
      { code: "INVALID_MAIL_PAYLOAD" },
      { status: 422, headers: { "Cache-Control": "no-store" } },
    );
  }

  let temConfig: ReturnType<typeof getScalewayTemConfig>;
  try {
    temConfig = getScalewayTemConfig();
  } catch (err) {
    if (!(err instanceof MailSenderNotConfiguredError)) throw err;
    console.error("oidc mail not sent:", err.message);
    return NextResponse.json(
      { code: "MAIL_FROM_NOT_CONFIGURED" },
      { status: 503, headers: { "Cache-Control": "no-store" } },
    );
  }
  if (temConfig) {
    try {
      const { emailId } = await sendViaScalewayTem(mail, temConfig);
      return NextResponse.json(
        { ok: true, id: emailId, mode: "scaleway-tem" },
        { status: 200, headers: { "Cache-Control": "no-store" } },
      );
    } catch (err) {
      console.error("oidc mail TEM delivery failed:", err instanceof Error ? err.message : "unknown");
      return NextResponse.json(
        { code: "MAIL_DELIVERY_FAILED" },
        { status: 502, headers: { "Cache-Control": "no-store" } },
      );
    }
  }

  // Dev fallback (no MAIL_API_KEY / SCW_TEM_PROJECT_ID configured): write to
  // Firestore `oidc_dev_mail_outbox` so invite / magic-link / reset flows can
  // be verified end-to-end before DNS/TEM is enabled.
  const id = await store.writeDevMailOutbox(mail);
  return NextResponse.json(
    { ok: true, id, mode: "dev-outbox" },
    { status: 200, headers: { "Cache-Control": "no-store" } },
  );
}
