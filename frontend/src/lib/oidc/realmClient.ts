// Vendored from sunholo-data/auth-server/src/client.ts (+ verifySignedHook from hooks.ts
// and shared types from admin.ts, invites.ts, mail.ts).
// Uses only Node built-ins (node:crypto + fetch) so it adds zero runtime dependencies
// and works inside frontend/Dockerfile without private npm registry credentials.

import {
  createHash,
  createHmac,
  createPublicKey,
  randomBytes,
  timingSafeEqual,
  verify as cryptoVerify,
  type JsonWebKey,
} from "node:crypto";

export const adminScopes = [
  "invites:write",
  "users:deactivate",
  "users:read",
  "stats:read",
] as const;
export type AdminScope = (typeof adminScopes)[number];

export type InviteState = "open" | "expired" | "cancelled" | "accepted";

export interface InviteView {
  id: string;
  email: string;
  name: string;
  locale: string;
  payload: Record<string, unknown>;
  state: InviteState;
  expiresAt: string;
  mail: "pending" | "sent" | "failed";
  createdAt: string;
  acceptedAt: string | null;
  userId: string | null;
}

export interface InviteAccepted {
  event: "invite-accepted";
  inviteId: string;
  userId: string;
  email: string;
  name: string;
  payload: Record<string, unknown>;
  profile: Record<string, unknown>;
  acceptedAt: string;
}

export interface AccountMail {
  template: "sign-in-link" | "password-reset";
  userId: string;
  to: string;
  link: string;
  expiresAt: string;
}

export interface InviteMail {
  template: "invite";
  inviteId: string;
  to: string;
  name: string;
  locale: string;
  link: string;
  expiresAt: string;
}

export type Mail = AccountMail | InviteMail;

export interface CreateInviteInput {
  email: string;
  name: string;
  locale: string;
  payload?: Record<string, unknown>;
}

const BACKCHANNEL_LOGOUT_EVENT = "http://schemas.openid.net/event/backchannel-logout";
const CLOCK_SKEW_SECONDS = 60;

export interface RealmClientOptions {
  /** Canonical realm issuer URL, e.g. "https://app.auth.sunholo.com". */
  issuer: string;
  clientId: string;
  clientSecret: string;
  /** Exact registered callback URL for this product. */
  redirectUri: string;
  /** Optional custom fetch implementation (useful for tests). */
  fetch?: typeof fetch;
}

export interface DiscoveryMetadata {
  issuer: string;
  authorization_endpoint: string;
  token_endpoint: string;
  jwks_uri: string;
  userinfo_endpoint?: string;
  end_session_endpoint?: string;
  revocation_endpoint?: string;
  backchannel_logout_supported?: boolean;
}

export interface AuthorizationRequest {
  url: string;
  codeVerifier: string;
  state: string;
  nonce: string;
}

export interface IdTokenClaims {
  iss: string;
  sub: string;
  aud: string | string[];
  exp: number;
  iat: number;
  nonce?: string;
  sid?: string;
  email?: string;
  email_verified?: boolean;
  name?: string;
  [key: string]: unknown;
}

export interface TokenResponse {
  accessToken: string;
  refreshToken?: string;
  idToken?: string;
  expiresIn?: number;
  scope?: string;
  tokenType: string;
}

export interface CodeExchangeResult extends TokenResponse {
  idToken: string;
  claims: IdTokenClaims;
}

export interface BackchannelLogoutClaims {
  iss: string;
  aud: string | string[];
  jti: string;
  iat: number;
  exp: number;
  sid?: string;
  sub?: string;
}

export interface RealmUser {
  id: string;
  name: string;
  email: string;
  emailVerified: boolean;
  deactivatedAt: string | null;
}

export interface RealmUserSummary extends RealmUser {
  createdAt: string;
  activeSessions: number;
  providers: string[];
}

export interface RealmStats {
  users: { total: number; active: number; deactivated: number };
  sessions: { active: number };
  invites: { open: number; accepted: number; expired: number; cancelled: number };
  attempts24h: { failures: number; mail: number };
  outbox: { mailPending: number; mailFailed: number; logoutPending: number };
}

export class RealmClientError extends Error {
  override name = "RealmClientError";
  readonly status: number | undefined;
  readonly code: string | undefined;

  constructor(message: string, status?: number, code?: string) {
    super(message);
    this.status = status;
    this.code = code;
  }
}

interface JwkWithMeta extends JsonWebKey {
  kid?: string;
  alg?: string;
  use?: string;
}

function base64UrlDecode(segment: string): Buffer {
  return Buffer.from(segment, "base64url");
}

function randomBase64Url(bytes = 32): string {
  return randomBytes(bytes).toString("base64url");
}

function pkceChallenge(verifier: string): string {
  return createHash("sha256").update(verifier).digest("base64url");
}

function parseJwt(token: string): {
  header: Record<string, unknown>;
  payload: Record<string, unknown>;
  signingInput: string;
  signature: Buffer;
} {
  const parts = token.split(".");
  if (parts.length !== 3) throw new RealmClientError("Malformed JWT");
  const [h, p, s] = parts as [string, string, string];
  try {
    const header = JSON.parse(base64UrlDecode(h).toString("utf8")) as Record<string, unknown>;
    const payload = JSON.parse(base64UrlDecode(p).toString("utf8")) as Record<string, unknown>;
    return { header, payload, signingInput: `${h}.${p}`, signature: base64UrlDecode(s) };
  } catch {
    throw new RealmClientError("Unreadable JWT payload");
  }
}

function verifyJwtSignature(
  alg: string,
  jwk: JwkWithMeta,
  signingInput: string,
  signature: Buffer,
): boolean {
  const key = createPublicKey({ key: jwk, format: "jwk" });
  if (alg === "RS256") return cryptoVerify("sha256", Buffer.from(signingInput), key, signature);
  if (alg === "RS384") return cryptoVerify("sha384", Buffer.from(signingInput), key, signature);
  if (alg === "RS512") return cryptoVerify("sha512", Buffer.from(signingInput), key, signature);
  if (alg === "ES256") {
    return cryptoVerify(
      "sha256",
      Buffer.from(signingInput),
      { key, dsaEncoding: "ieee-p1363" },
      signature,
    );
  }
  if (alg === "ES384") {
    return cryptoVerify(
      "sha384",
      Buffer.from(signingInput),
      { key, dsaEncoding: "ieee-p1363" },
      signature,
    );
  }
  if (alg === "EdDSA") return cryptoVerify(null, Buffer.from(signingInput), key, signature);
  throw new RealmClientError(`Unsupported JWT algorithm: ${alg}`);
}

function hasAudience(aud: unknown, expected: string): boolean {
  if (typeof aud === "string") return aud === expected;
  if (Array.isArray(aud)) return aud.includes(expected);
  return false;
}

function hookSignature(secret: string, timestamp: string, body: string | Buffer): string {
  return createHmac("sha256", secret)
    .update(`${timestamp}.`)
    .update(body)
    .digest("hex");
}

/** A receiving product supplies an atomic insert-if-absent in its shared store.
 * Retain the claim until expiresAt (Unix seconds), including clock skew. */
export async function verifySignedHook(
  secret: string,
  headers: Headers,
  body: string | Buffer,
  claim: (signature: string, expiresAt: number) => Promise<boolean>,
  now = Math.floor(Date.now() / 1000),
): Promise<boolean> {
  const timestamp = headers.get("x-auth-timestamp") ?? "";
  const given = headers.get("x-auth-signature") ?? "";
  if (
    !/^\d{1,12}$/.test(timestamp) ||
    !/^[a-f0-9]{64}$/.test(given) ||
    Math.abs(now - Number(timestamp)) >= 300
  ) {
    return false;
  }
  const expected = hookSignature(secret, timestamp, body);
  if (!timingSafeEqual(Buffer.from(given, "hex"), Buffer.from(expected, "hex"))) {
    return false;
  }
  return claim(given, Number(timestamp) + 300);
}

/** Verifies a signed hook request (HMAC-SHA256 + 5-min window + replay claim)
 * and parses the JSON body, returning null if verification fails. */
export async function verifyAndParseHook<T = Mail | InviteAccepted>(
  secret: string,
  headers: Headers,
  rawBody: string | Buffer,
  claim: (signature: string, expiresAt: number) => Promise<boolean>,
  now?: number,
): Promise<T | null> {
  const ok = await verifySignedHook(secret, headers, rawBody, claim, now);
  if (!ok) return null;
  try {
    return JSON.parse(
      typeof rawBody === "string" ? rawBody : rawBody.toString("utf8"),
    ) as T;
  } catch {
    return null;
  }
}

export function createRealmClient(options: RealmClientOptions) {
  const issuer = new URL(options.issuer).origin;
  const doFetch = options.fetch ?? fetch;
  const basicAuth =
    "Basic " +
    Buffer.from(
      `${encodeURIComponent(options.clientId)}:${encodeURIComponent(options.clientSecret)}`,
    ).toString("base64");

  let cachedDiscovery: Promise<DiscoveryMetadata> | undefined;
  let cachedJwks: { keys: JwkWithMeta[]; fetchedAt: number } | undefined;
  const adminTokenCache = new Map<string, { token: string; expiresAt: number }>();

  async function discover(): Promise<DiscoveryMetadata> {
    if (!cachedDiscovery) {
      cachedDiscovery = (async () => {
        const res = await doFetch(`${issuer}/.well-known/openid-configuration`);
        if (!res.ok) {
          throw new RealmClientError(`Discovery failed with HTTP ${res.status}`, res.status);
        }
        const metadata = (await res.json()) as DiscoveryMetadata;
        if (metadata.issuer !== issuer) {
          throw new RealmClientError(
            `Discovery issuer mismatch: expected ${issuer}, got ${metadata.issuer}`,
          );
        }
        return metadata;
      })().catch((err) => {
        cachedDiscovery = undefined;
        throw err;
      });
    }
    return cachedDiscovery;
  }

  async function getJwks(forceRefresh = false): Promise<JwkWithMeta[]> {
    const now = Date.now();
    if (!forceRefresh && cachedJwks && now - cachedJwks.fetchedAt < 5 * 60 * 1000) {
      return cachedJwks.keys;
    }
    const { jwks_uri } = await discover();
    const res = await doFetch(jwks_uri);
    if (!res.ok) {
      throw new RealmClientError(`JWKS fetch failed with HTTP ${res.status}`, res.status);
    }
    const body = (await res.json()) as { keys?: JwkWithMeta[] };
    if (!Array.isArray(body.keys)) throw new RealmClientError("Invalid JWKS response");
    cachedJwks = { keys: body.keys, fetchedAt: now };
    return body.keys;
  }

  async function verifySignedJwt(
    token: string,
    expectedTyp?: string,
  ): Promise<Record<string, unknown>> {
    const { header, payload, signingInput, signature } = parseJwt(token);
    const alg = typeof header.alg === "string" ? header.alg : "";
    if (!alg || alg === "none") throw new RealmClientError("Missing or unsafe JWT alg");
    if (expectedTyp && header.typ !== expectedTyp) {
      throw new RealmClientError(
        `Unexpected JWT typ: expected ${expectedTyp}, got ${String(header.typ)}`,
      );
    }
    const kid = typeof header.kid === "string" ? header.kid : undefined;

    const findKey = (keys: JwkWithMeta[]) =>
      kid
        ? keys.find((k) => k.kid === kid && (!k.use || k.use === "sig"))
        : keys.find((k) => !k.use || k.use === "sig");

    let keys = await getJwks(false);
    let jwk = findKey(keys);
    if (!jwk) {
      keys = await getJwks(true);
      jwk = findKey(keys);
    }
    if (!jwk) throw new RealmClientError("No matching signing key found in JWKS");
    if (!verifyJwtSignature(alg, jwk, signingInput, signature)) {
      throw new RealmClientError("Invalid JWT signature");
    }

    const now = Math.floor(Date.now() / 1000);
    if (payload.iss !== issuer) throw new RealmClientError("JWT issuer mismatch");
    if (!hasAudience(payload.aud, options.clientId)) {
      throw new RealmClientError("JWT audience mismatch");
    }
    if (typeof payload.exp !== "number" || payload.exp + CLOCK_SKEW_SECONDS <= now) {
      throw new RealmClientError("JWT expired");
    }
    if (typeof payload.iat !== "number" || payload.iat - CLOCK_SKEW_SECONDS > now) {
      throw new RealmClientError("JWT iat invalid");
    }
    return payload;
  }

  async function postTokenForm(
    params: Record<string, string>,
  ): Promise<Record<string, unknown>> {
    const { token_endpoint } = await discover();
    const res = await doFetch(token_endpoint, {
      method: "POST",
      headers: {
        authorization: basicAuth,
        "content-type": "application/x-www-form-urlencoded",
      },
      body: new URLSearchParams(params).toString(),
    });
    const body = (await res.json().catch(() => ({}))) as Record<string, unknown>;
    if (!res.ok) {
      const code = typeof body.error === "string" ? body.error : undefined;
      throw new RealmClientError(
        `Token endpoint answered ${res.status}${code ? ` (${code})` : ""}`,
        res.status,
        code,
      );
    }
    return body;
  }

  async function createAuthorizationRequest(
    opts: { scope?: string; uiLocales?: string } = {},
  ): Promise<AuthorizationRequest> {
    const { authorization_endpoint } = await discover();
    const codeVerifier = randomBase64Url(32);
    const state = randomBase64Url(24);
    const nonce = randomBase64Url(24);
    const url = new URL(authorization_endpoint);
    url.searchParams.set("response_type", "code");
    url.searchParams.set("client_id", options.clientId);
    url.searchParams.set("redirect_uri", options.redirectUri);
    url.searchParams.set("scope", opts.scope ?? "openid profile email offline_access");
    url.searchParams.set("code_challenge_method", "S256");
    url.searchParams.set("code_challenge", pkceChallenge(codeVerifier));
    url.searchParams.set("state", state);
    url.searchParams.set("nonce", nonce);
    if (opts.uiLocales) url.searchParams.set("ui_locales", opts.uiLocales);
    return { url: url.href, codeVerifier, state, nonce };
  }

  async function exchangeCode(params: {
    code: string;
    codeVerifier: string;
    expectedNonce: string;
    redirectUri?: string;
  }): Promise<CodeExchangeResult> {
    const body = await postTokenForm({
      grant_type: "authorization_code",
      code: params.code,
      code_verifier: params.codeVerifier,
      redirect_uri: params.redirectUri ?? options.redirectUri,
    });
    if (typeof body.id_token !== "string" || typeof body.access_token !== "string") {
      throw new RealmClientError("Token response missing id_token or access_token");
    }
    const payload = await verifySignedJwt(body.id_token);
    if (payload.nonce !== params.expectedNonce) {
      throw new RealmClientError("ID token nonce mismatch");
    }
    if (typeof payload.sub !== "string" || !payload.sub) {
      throw new RealmClientError("ID token missing sub");
    }
    if (
      Array.isArray(payload.aud) &&
      payload.aud.length > 1 &&
      payload.azp !== options.clientId
    ) {
      throw new RealmClientError("ID token azp mismatch");
    }
    return {
      accessToken: body.access_token,
      refreshToken: typeof body.refresh_token === "string" ? body.refresh_token : undefined,
      idToken: body.id_token,
      expiresIn: typeof body.expires_in === "number" ? body.expires_in : undefined,
      scope: typeof body.scope === "string" ? body.scope : undefined,
      tokenType: typeof body.token_type === "string" ? body.token_type : "Bearer",
      claims: payload as IdTokenClaims,
    };
  }

  async function refreshTokens(refreshToken: string): Promise<TokenResponse> {
    const body = await postTokenForm({
      grant_type: "refresh_token",
      refresh_token: refreshToken,
    });
    if (typeof body.access_token !== "string") {
      throw new RealmClientError("Refresh response missing access_token");
    }
    return {
      accessToken: body.access_token,
      refreshToken: typeof body.refresh_token === "string" ? body.refresh_token : undefined,
      idToken: typeof body.id_token === "string" ? body.id_token : undefined,
      expiresIn: typeof body.expires_in === "number" ? body.expires_in : undefined,
      scope: typeof body.scope === "string" ? body.scope : undefined,
      tokenType: typeof body.token_type === "string" ? body.token_type : "Bearer",
    };
  }

  async function verifyBackchannelLogout(logoutToken: string): Promise<BackchannelLogoutClaims> {
    const payload = await verifySignedJwt(logoutToken, "logout+jwt");
    if (payload.nonce !== undefined) {
      throw new RealmClientError("Logout token must not contain nonce");
    }
    const events = payload.events as Record<string, unknown> | undefined;
    if (
      !events ||
      typeof events[BACKCHANNEL_LOGOUT_EVENT] !== "object" ||
      events[BACKCHANNEL_LOGOUT_EVENT] === null
    ) {
      throw new RealmClientError("Logout token missing backchannel-logout event");
    }
    if (typeof payload.jti !== "string" || !payload.jti) {
      throw new RealmClientError("Logout token missing jti");
    }
    if (typeof payload.sid !== "string" && typeof payload.sub !== "string") {
      throw new RealmClientError("Logout token missing sid and sub");
    }
    return {
      iss: payload.iss as string,
      aud: payload.aud as string | string[],
      jti: payload.jti,
      iat: payload.iat as number,
      exp: payload.exp as number,
      sid: typeof payload.sid === "string" ? payload.sid : undefined,
      sub: typeof payload.sub === "string" ? payload.sub : undefined,
    };
  }

  async function buildEndSessionUrl(
    opts: {
      idTokenHint?: string;
      postLogoutRedirectUri?: string;
      state?: string;
    } = {},
  ): Promise<string> {
    const { end_session_endpoint } = await discover();
    if (!end_session_endpoint) {
      throw new RealmClientError("Realm does not advertise end_session_endpoint");
    }
    const url = new URL(end_session_endpoint);
    if (opts.idTokenHint) url.searchParams.set("id_token_hint", opts.idTokenHint);
    if (opts.postLogoutRedirectUri) {
      url.searchParams.set("post_logout_redirect_uri", opts.postLogoutRedirectUri);
    }
    if (opts.state) url.searchParams.set("state", opts.state);
    return url.href;
  }

  async function fetchUserInfo(
    accessToken: string,
  ): Promise<{ sub?: string; email?: string; email_verified?: boolean; name?: string } | null> {
    const { userinfo_endpoint } = await discover();
    if (!userinfo_endpoint) return null;
    const res = await doFetch(userinfo_endpoint, {
      method: "GET",
      headers: { authorization: `Bearer ${accessToken}` },
    });
    if (!res.ok) return null;
    return (await res.json().catch(() => null)) as {
      sub?: string;
      email?: string;
      email_verified?: boolean;
      name?: string;
    } | null;
  }

  async function getAdminToken(scope: AdminScope): Promise<string> {
    const cached = adminTokenCache.get(scope);
    if (cached && cached.expiresAt > Date.now() + 30_000) return cached.token;
    const body = await postTokenForm({
      grant_type: "client_credentials",
      scope,
    });
    if (typeof body.access_token !== "string") {
      throw new RealmClientError("Client credentials response missing access_token");
    }
    const expiresIn = typeof body.expires_in === "number" ? body.expires_in : 300;
    adminTokenCache.set(scope, {
      token: body.access_token,
      expiresAt: Date.now() + expiresIn * 1000,
    });
    return body.access_token;
  }

  async function adminRequest<T>(
    scope: AdminScope,
    method: string,
    path: string,
    body?: unknown,
  ): Promise<T> {
    const token = await getAdminToken(scope);
    const headers: Record<string, string> = { authorization: `Bearer ${token}` };
    if (body !== undefined) headers["content-type"] = "application/json";
    const res = await doFetch(`${issuer}/api/admin${path}`, {
      method,
      headers,
      body: body === undefined ? undefined : JSON.stringify(body),
    });
    const json = (await res.json().catch(() => ({}))) as Record<string, unknown>;
    if (!res.ok) {
      const code = typeof json.code === "string" ? json.code : undefined;
      throw new RealmClientError(
        `Admin API ${method} ${path} answered ${res.status}${code ? ` (${code})` : ""}`,
        res.status,
        code,
      );
    }
    return json as T;
  }

  const admin = {
    getStats: () => adminRequest<RealmStats>("stats:read", "GET", "/stats"),
    listUsers: (
      opts: { q?: string; status?: "all" | "active" | "deactivated"; limit?: number } = {},
    ) => {
      const qs = new URLSearchParams();
      if (opts.q) qs.set("q", opts.q);
      if (opts.status) qs.set("status", opts.status);
      if (opts.limit) qs.set("limit", String(opts.limit));
      const suffix = qs.toString() ? `?${qs}` : "";
      return adminRequest<{ users: RealmUserSummary[] }>("users:read", "GET", `/users${suffix}`);
    },
    listInvites: (
      opts: {
        state?: "all" | "open" | "accepted" | "expired" | "cancelled";
        limit?: number;
      } = {},
    ) => {
      const qs = new URLSearchParams();
      if (opts.state) qs.set("state", opts.state);
      if (opts.limit) qs.set("limit", String(opts.limit));
      const suffix = qs.toString() ? `?${qs}` : "";
      return adminRequest<{ invites: InviteView[] }>("invites:write", "GET", `/invites${suffix}`);
    },
    createInvite: (input: CreateInviteInput) =>
      adminRequest<InviteView>("invites:write", "POST", "/invites", input),
    getInvite: (id: string) =>
      adminRequest<InviteView>("invites:write", "GET", `/invites/${encodeURIComponent(id)}`),
    resendInvite: (id: string) =>
      adminRequest<InviteView>(
        "invites:write",
        "POST",
        `/invites/${encodeURIComponent(id)}/resend`,
      ),
    cancelInvite: (id: string) =>
      adminRequest<InviteView>(
        "invites:write",
        "POST",
        `/invites/${encodeURIComponent(id)}/cancel`,
      ),
    getUser: (id: string) =>
      adminRequest<RealmUser>("users:read", "GET", `/users/${encodeURIComponent(id)}`),
    deactivateUser: (id: string) =>
      adminRequest<{ deactivated: boolean; sessionsEnded: number }>(
        "users:deactivate",
        "POST",
        `/users/${encodeURIComponent(id)}/deactivate`,
      ),
    reactivateUser: (id: string) =>
      adminRequest<{ deactivated: boolean }>(
        "users:deactivate",
        "POST",
        `/users/${encodeURIComponent(id)}/reactivate`,
      ),
  };

  return {
    issuer,
    discover,
    createAuthorizationRequest,
    exchangeCode,
    refreshTokens,
    verifyBackchannelLogout,
    buildEndSessionUrl,
    fetchUserInfo,
    admin,
  };
}

export type RealmClient = ReturnType<typeof createRealmClient>;
