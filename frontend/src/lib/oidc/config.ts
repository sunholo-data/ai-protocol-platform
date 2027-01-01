import { createCipheriv, createDecipheriv, createHash, randomBytes } from "node:crypto";
import { createRealmClient, type RealmClient } from "@/lib/oidc/realmClient";

export const FLOW_COOKIE_NAME = "__Host-oidc-flow";
export const SESSION_COOKIE_NAME =
  process.env.OIDC_SESSION_COOKIE_NAME?.trim() || "__Host-sunholo-oidc";
export const FLOW_COOKIE_MAX_AGE_SECONDS = 10 * 60; // 10 minutes
export const SESSION_COOKIE_MAX_AGE_SECONDS = 7 * 24 * 60 * 60; // 7 days
export const REFRESH_INTERVAL_MS = 5 * 60 * 1000; // 5-minute refresh backstop

export interface OidcServerConfig {
  issuer: string;
  clientId: string;
  clientSecret: string;
  hookSecret: string | undefined;
  appOrigin: string;
}

export function getOidcServerConfig(fallbackOrigin?: string): OidcServerConfig | null {
  const issuer = process.env.AUTH_ISSUER?.trim();
  const clientId = process.env.AUTH_CLIENT_ID?.trim();
  const clientSecret = process.env.AUTH_CLIENT_SECRET?.trim();
  if (!issuer || !clientId || !clientSecret) return null;

  const appOrigin = (
    process.env.APP_ORIGIN?.trim() ||
    fallbackOrigin ||
    "http://localhost:3000"
  ).replace(/\/+$/, "");

  return {
    issuer: new URL(issuer).origin,
    clientId,
    clientSecret,
    hookSecret: process.env.AUTH_HOOK_SECRET?.trim() || undefined,
    appOrigin,
  };
}

export function getHookSecret(): string | null {
  return process.env.AUTH_HOOK_SECRET?.trim() || null;
}

export function getDefaultNextPath(): string {
  return sanitizeNextPath(process.env.OIDC_DEFAULT_NEXT_PATH, "/");
}

export function getSignInErrorPath(): string {
  return sanitizeNextPath(process.env.OIDC_SIGN_IN_PATH, "/");
}

let cachedClient: { key: string; client: RealmClient } | null = null;
let testClientOverride: RealmClient | null = null;

export function setRealmClientForTesting(client: RealmClient | null): void {
  testClientOverride = client;
}

export function getRealmClient(fallbackOrigin?: string): RealmClient | null {
  if (testClientOverride) return testClientOverride;
  const cfg = getOidcServerConfig(fallbackOrigin);
  if (!cfg) return null;
  const redirectUri = `${cfg.appOrigin}/api/oidc/callback`;
  const key = `${cfg.issuer}|${cfg.clientId}|${redirectUri}`;
  if (cachedClient && cachedClient.key === key) {
    return cachedClient.client;
  }
  const client = createRealmClient({
    issuer: cfg.issuer,
    clientId: cfg.clientId,
    clientSecret: cfg.clientSecret,
    redirectUri,
  });
  cachedClient = { key, client };
  return client;
}

function getCookieEncryptionKey(clientSecret: string): Buffer {
  const explicit = process.env.OIDC_COOKIE_SECRET?.trim();
  const material = explicit || `sunholo-oidc-cookie-v1:${clientSecret}`;
  return createHash("sha256").update(material).digest();
}

/** Seal a JSON-serializable value with AES-256-GCM into a compact cookie token. */
export function sealCookieValue(payload: unknown, clientSecret: string): string {
  const key = getCookieEncryptionKey(clientSecret);
  const iv = randomBytes(12);
  const cipher = createCipheriv("aes-256-gcm", key, iv);
  const plaintext = Buffer.from(JSON.stringify(payload), "utf8");
  const encrypted = Buffer.concat([cipher.update(plaintext), cipher.final()]);
  const tag = cipher.getAuthTag();
  return `${iv.toString("base64url")}.${tag.toString("base64url")}.${encrypted.toString("base64url")}`;
}

/** Unseal a cookie token produced by `sealCookieValue`. Returns null on any failure. */
export function unsealCookieValue<T>(sealed: string, clientSecret: string): T | null {
  const parts = sealed.split(".");
  if (parts.length !== 3) return null;
  try {
    const [ivB64, tagB64, dataB64] = parts as [string, string, string];
    const iv = Buffer.from(ivB64, "base64url");
    const tag = Buffer.from(tagB64, "base64url");
    const data = Buffer.from(dataB64, "base64url");
    if (iv.length !== 12 || tag.length !== 16) return null;
    const key = getCookieEncryptionKey(clientSecret);
    const decipher = createDecipheriv("aes-256-gcm", key, iv);
    decipher.setAuthTag(tag);
    const decrypted = Buffer.concat([decipher.update(data), decipher.final()]);
    return JSON.parse(decrypted.toString("utf8")) as T;
  } catch {
    return null;
  }
}

export function cookieOptions(maxAge: number) {
  return {
    httpOnly: true,
    secure: true,
    sameSite: "lax" as const,
    path: "/",
    maxAge,
  };
}

/** Validate a post-login redirect target so it can never leave this origin. */
export function sanitizeNextPath(raw: string | null | undefined, fallback = "/"): string {
  if (!raw) return fallback;
  const trimmed = raw.trim();
  if (!trimmed.startsWith("/") || trimmed.startsWith("//") || trimmed.startsWith("/\\")) {
    return fallback;
  }
  return trimmed;
}
