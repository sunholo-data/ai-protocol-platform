import { createHmac, randomUUID } from "node:crypto";
import type { Mail } from "@/lib/oidc/realmClient";

export interface RenderedMail {
  subject: string;
  text: string;
  toEmail: string;
  toName?: string;
}

export interface ScalewayAdditionalHeader {
  key: string;
  value: string;
}

export interface SunholoMailHeaderInput {
  realm: string;
  env: string;
  event: string;
  deliveryId: string;
  to: string;
  replyTo?: string;
  signingSecret?: string;
}

export interface ScalewayTemConfig {
  apiKey: string;
  projectId: string;
  region: string;
  fromEmail: string;
  fromName: string;
  replyTo?: string;
  realm: string;
  env: string;
  headerSigningSecret?: string;
}

function getDefaultAppName(): string {
  return (
    process.env.MAIL_FROM_NAME?.trim() ||
    process.env.OIDC_REALM?.trim() ||
    process.env.NEXT_PUBLIC_APP_NAME?.trim() ||
    "Sunholo"
  );
}

/**
 * Compute the 64-character lowercase hex HMAC-SHA256 signature for Sunholo
 * outbound mail headers. Byte-for-byte compatible with
 * `sunholo-data/auth-server/src/mail-headers.ts`.
 */
export function signMailHeaders(
  secret: string,
  meta: Pick<SunholoMailHeaderInput, "realm" | "env" | "event" | "deliveryId" | "to">,
): string {
  const canonical = `${meta.realm}.${meta.env}.${meta.event}.${meta.deliveryId}.${meta.to.trim().toLowerCase()}`;
  return createHmac("sha256", secret).update(canonical).digest("hex");
}

export function buildSunholoMailHeaders(input: SunholoMailHeaderInput): Record<string, string> {
  const headers: Record<string, string> = {
    "Auto-Submitted": "auto-generated",
    "List-Id": `<auth.${input.realm}.sunholo.com>`,
    "X-Entity-Ref-ID": `<${input.deliveryId}>`,
    "X-Sunholo-Realm": input.realm,
    "X-Sunholo-Env": input.env,
    "X-Sunholo-Event": input.event,
    "X-Sunholo-Delivery-Id": input.deliveryId,
  };
  if (input.replyTo && input.replyTo.trim().length > 0) {
    headers["Reply-To"] = input.replyTo.trim();
  }
  if (input.signingSecret && input.signingSecret.length > 0) {
    headers["X-Sunholo-Sig"] = signMailHeaders(input.signingSecret, input);
  }
  return headers;
}

export function toScalewayAdditionalHeaders(
  input: SunholoMailHeaderInput,
): ScalewayAdditionalHeader[] {
  return Object.entries(buildSunholoMailHeaders(input)).map(([key, value]) => ({ key, value }));
}

/** Mail delivery is switched on but has no sender address. */
export class MailSenderNotConfiguredError extends Error {
  constructor() {
    super("MAIL_FROM_EMAIL is not set");
    this.name = "MailSenderNotConfiguredError";
  }
}

/**
 * Null when mail delivery is off. Throws when it is on without MAIL_FROM_EMAIL:
 * the sender is the deployment's own identity, so there is no default.
 */
export function getScalewayTemConfig(): ScalewayTemConfig | null {
  const apiKey = process.env.MAIL_API_KEY?.trim();
  const projectId = process.env.SCW_TEM_PROJECT_ID?.trim();
  if (!apiKey || !projectId) return null;
  const fromEmail = process.env.MAIL_FROM_EMAIL?.trim();
  if (!fromEmail) throw new MailSenderNotConfiguredError();
  const realm =
    process.env.MAIL_REALM?.trim() ||
    process.env.OIDC_REALM?.trim() ||
    "sunholo";
  return {
    apiKey,
    projectId,
    region: process.env.SCW_TEM_REGION?.trim() || "fr-par",
    fromEmail,
    fromName: getDefaultAppName(),
    replyTo: process.env.MAIL_REPLY_TO?.trim() || undefined,
    realm,
    env: process.env.MAIL_ENV?.trim() || "dev",
    headerSigningSecret: process.env.MAIL_HEADER_SIGNING_SECRET?.trim() || undefined,
  };
}

export function renderOidcMail(mail: Mail, appName?: string): RenderedMail {
  const brand = appName?.trim() || getDefaultAppName();

  if (mail.template === "invite") {
    const isDa = mail.locale.toLowerCase().startsWith("da");
    const greeting = mail.name
      ? isDa
        ? `Hej ${mail.name},`
        : `Hi ${mail.name},`
      : isDa
        ? "Hej,"
        : "Hi,";
    if (isDa) {
      return {
        toEmail: mail.to,
        toName: mail.name,
        subject: `Du er inviteret til ${brand}`,
        text: [
          greeting,
          "",
          `Du er blevet inviteret til at logge ind på ${brand}.`,
          "Åbn linket herunder for at aktivere din konto:",
          "",
          mail.link,
          "",
          `Linket udløber ${mail.expiresAt}.`,
        ].join("\n"),
      };
    }
    return {
      toEmail: mail.to,
      toName: mail.name,
      subject: `You have been invited to ${brand}`,
      text: [
        greeting,
        "",
        `You have been invited to sign in to ${brand}.`,
        "Open the link below to activate your account:",
        "",
        mail.link,
        "",
        `This link expires at ${mail.expiresAt}.`,
      ].join("\n"),
    };
  }

  if (mail.template === "password-reset") {
    return {
      toEmail: mail.to,
      subject: `Reset your ${brand} password`,
      text: [
        "Hi,",
        "",
        `Use the link below to choose a new password for ${brand}:`,
        "",
        mail.link,
        "",
        `This link expires at ${mail.expiresAt}. If you did not request this, you can ignore this email.`,
      ].join("\n"),
    };
  }

  // sign-in-link
  return {
    toEmail: mail.to,
    subject: `Your sign-in link for ${brand}`,
    text: [
      "Hi,",
      "",
      `Open the link below to sign in to ${brand}:`,
      "",
      mail.link,
      "",
      `This link expires at ${mail.expiresAt}.`,
    ].join("\n"),
  };
}

export async function sendViaScalewayTem(
  mail: Mail,
  cfg: ScalewayTemConfig,
  doFetch: typeof fetch = fetch,
  deliveryId?: string,
): Promise<{ emailId: string }> {
  const rendered = renderOidcMail(mail, cfg.fromName);
  const resolvedDeliveryId =
    deliveryId || (mail.template === "invite" ? mail.inviteId : randomUUID());
  const additionalHeaders = toScalewayAdditionalHeaders({
    realm: cfg.realm,
    env: cfg.env,
    event: mail.template,
    deliveryId: resolvedDeliveryId,
    to: rendered.toEmail,
    replyTo: cfg.replyTo,
    signingSecret: cfg.headerSigningSecret,
  });

  const url = `https://api.scaleway.com/transactional-email/v1alpha1/regions/${encodeURIComponent(cfg.region)}/emails`;
  const res = await doFetch(url, {
    method: "POST",
    headers: {
      "X-Auth-Token": cfg.apiKey,
      "Content-Type": "application/json",
    },
    body: JSON.stringify({
      project_id: cfg.projectId,
      from: { email: cfg.fromEmail, name: cfg.fromName },
      to: [{ email: rendered.toEmail, ...(rendered.toName ? { name: rendered.toName } : {}) }],
      subject: rendered.subject,
      text: rendered.text,
      additional_headers: additionalHeaders,
    }),
  });

  if (!res.ok) {
    const detail = await res.text().catch(() => "");
    throw new Error(`Scaleway TEM answered ${res.status}: ${detail.slice(0, 200)}`);
  }

  const body = (await res.json().catch(() => ({}))) as { emails?: Array<{ id?: string }> };
  const emailId = body.emails?.[0]?.id ?? "sent";
  return { emailId };
}
