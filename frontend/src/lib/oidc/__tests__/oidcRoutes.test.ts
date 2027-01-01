import { createHmac } from "node:crypto";
import { NextRequest } from "next/server";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { GET as callbackGet } from "@/app/api/oidc/callback/route";
import { POST as invitePost } from "@/app/api/oidc/invite/route";
import { GET as loginGet } from "@/app/api/oidc/login/route";
import { POST as logoutPost } from "@/app/api/oidc/logout/route";
import { POST as mailPost } from "@/app/api/oidc/mail/route";
import { DELETE as sessionDelete, GET as sessionGet } from "@/app/api/oidc/session/route";
import {
  FLOW_COOKIE_NAME,
  REFRESH_INTERVAL_MS,
  SESSION_COOKIE_NAME,
  sealCookieValue,
  setRealmClientForTesting,
  unsealCookieValue,
} from "@/lib/oidc/config";
import { getScalewayTemConfig, renderOidcMail, sendViaScalewayTem } from "@/lib/oidc/mailSender";
import { RealmClientError, type RealmClient } from "@/lib/oidc/realmClient";
import { selectBackendBearerToken } from "@/lib/oidc/session";
import {
  defaultActorUid,
  identityLinkId,
  setOidcStoreForTesting,
  type IdentityLinkRecord,
  type OidcSessionRecord,
  type OidcStore,
} from "@/lib/oidc/store";

const TEST_ISSUER = "https://app.auth.sunholo.com";
const TEST_CLIENT_ID = "app-web";
const TEST_CLIENT_SECRET = "test-client-secret-32-chars-minimum";
const TEST_HOOK_SECRET = "test-hook-secret-32-chars-minimum";
const TEST_ORIGIN = "https://app.example.test";
const TEST_ID_TOKEN = `hdr.${Buffer.from(JSON.stringify({ iss: TEST_ISSUER })).toString("base64url")}.sig`;

function createInMemoryOidcStore(): OidcStore & {
  links: Map<string, IdentityLinkRecord>;
  sessions: Map<string, OidcSessionRecord>;
  replays: Set<string>;
  outbox: unknown[];
  invites: Map<string, { actorUid: string }>;
} {
  const links = new Map<string, IdentityLinkRecord>();
  const sessions = new Map<string, OidcSessionRecord>();
  const replays = new Set<string>();
  const outbox: unknown[] = [];
  const invites = new Map<string, { actorUid: string }>();

  return {
    links,
    sessions,
    replays,
    outbox,
    invites,
    async getIdentityLink(iss, sub) {
      return links.get(identityLinkId(iss, sub)) ?? null;
    },
    async resolveOrCreateIdentityLink(input) {
      const id = identityLinkId(input.iss, input.sub);
      const existing = links.get(id);
      if (existing) return existing;
      const rec: IdentityLinkRecord = {
        actorUid: input.actorUid || defaultActorUid(input.iss, input.sub),
        iss: input.iss,
        sub: input.sub,
        provider: input.provider ?? "auth-server",
        email: input.email,
        name: input.name,
        ...(input.groupTags ? { groupTags: input.groupTags } : {}),
        linkedAt: new Date().toISOString(),
      };
      links.set(id, rec);
      return rec;
    },
    async createSession(input) {
      const sid = `sid-${sessions.size + 1}`;
      const rec: OidcSessionRecord = { ...input, sid, createdAt: Date.now() };
      sessions.set(sid, rec);
      return rec;
    },
    async getSession(sid) {
      return sessions.get(sid) ?? null;
    },
    async updateSession(sid, patch) {
      const cur = sessions.get(sid);
      if (cur) sessions.set(sid, { ...cur, ...patch });
    },
    async deleteSession(sid) {
      sessions.delete(sid);
    },
    async deleteSessionsByLogout({ iss, sid, sub }) {
      let deleted = 0;
      for (const [key, sess] of [...sessions.entries()]) {
        if (sess.iss !== iss) continue;
        if ((sid && sess.oidcSid === sid) || (sub && sess.sub === sub)) {
          sessions.delete(key);
          deleted += 1;
        }
      }
      return deleted;
    },
    async claimHookReplay(signature) {
      if (replays.has(signature)) return false;
      replays.add(signature);
      return true;
    },
    async writeDevMailOutbox(mail) {
      outbox.push(mail);
      return `mail-${outbox.length}`;
    },
    async recordAcceptedInvite(input) {
      const existing = invites.get(input.inviteId);
      if (existing) return { actorUid: existing.actorUid, alreadyProcessed: true };
      const groupTags = Array.isArray(input.payload.groupTags)
        ? input.payload.groupTags.filter((t): t is string => typeof t === "string" && t.length > 0)
        : undefined;
      const link = await this.resolveOrCreateIdentityLink({
        iss: input.iss,
        sub: input.userId,
        email: input.email,
        name: input.name,
        actorUid: typeof input.payload.actorUid === "string" ? input.payload.actorUid : undefined,
        ...(groupTags && groupTags.length > 0 ? { groupTags } : {}),
      });
      invites.set(input.inviteId, { actorUid: link.actorUid });
      return { actorUid: link.actorUid, alreadyProcessed: false };
    },
  };
}

function signHook(secret: string, body: string, timestamp = Math.floor(Date.now() / 1000)) {
  const ts = String(timestamp);
  const sig = createHmac("sha256", secret).update(`${ts}.`).update(body).digest("hex");
  return { "x-auth-timestamp": ts, "x-auth-signature": sig };
}

describe("OIDC BFF routes", () => {
  let store: ReturnType<typeof createInMemoryOidcStore>;
  let mockClient: {
    issuer: string;
    createAuthorizationRequest: ReturnType<typeof vi.fn>;
    exchangeCode: ReturnType<typeof vi.fn>;
    refreshTokens: ReturnType<typeof vi.fn>;
    verifyBackchannelLogout: ReturnType<typeof vi.fn>;
    buildEndSessionUrl: ReturnType<typeof vi.fn>;
    fetchUserInfo: ReturnType<typeof vi.fn>;
  };

  beforeEach(() => {
    process.env.AUTH_ISSUER = TEST_ISSUER;
    process.env.AUTH_CLIENT_ID = TEST_CLIENT_ID;
    process.env.AUTH_CLIENT_SECRET = TEST_CLIENT_SECRET;
    process.env.AUTH_HOOK_SECRET = TEST_HOOK_SECRET;
    process.env.APP_ORIGIN = TEST_ORIGIN;

    store = createInMemoryOidcStore();
    setOidcStoreForTesting(store);

    mockClient = {
      issuer: TEST_ISSUER,
      createAuthorizationRequest: vi.fn(async () => ({
        url: `${TEST_ISSUER}/api/auth/oauth2/authorize?state=st-1`,
        codeVerifier: "verifier-1",
        state: "st-1",
        nonce: "nonce-1",
      })),
      exchangeCode: vi.fn(async () => ({
        accessToken: "opaque-access-token",
        refreshToken: "refresh-1",
        idToken: TEST_ID_TOKEN,
        expiresIn: 300,
        tokenType: "Bearer",
        claims: {
          iss: TEST_ISSUER,
          sub: "user-sub-1",
          aud: TEST_CLIENT_ID,
          exp: Math.floor(Date.now() / 1000) + 300,
          iat: Math.floor(Date.now() / 1000),
          sid: "oidc-sid-1",
          email: "user@example.test",
          name: "Test User",
        },
      })),
      refreshTokens: vi.fn(async () => ({
        accessToken: "opaque-access-token-2",
        refreshToken: "refresh-2",
        idToken: `${TEST_ID_TOKEN}2`,
        expiresIn: 300,
        tokenType: "Bearer",
      })),
      verifyBackchannelLogout: vi.fn(async () => ({
        iss: TEST_ISSUER,
        aud: TEST_CLIENT_ID,
        jti: "jti-1",
        iat: Math.floor(Date.now() / 1000),
        exp: Math.floor(Date.now() / 1000) + 60,
        sid: "oidc-sid-1",
        sub: "user-sub-1",
      })),
      buildEndSessionUrl: vi.fn(async () => `${TEST_ISSUER}/api/auth/oauth2/end-session`),
      fetchUserInfo: vi.fn(async () => ({
        sub: "user-sub-1",
        email: "user@example.test",
        name: "Test User",
      })),
    };
    setRealmClientForTesting(mockClient as unknown as RealmClient);
  });

  afterEach(() => {
    setRealmClientForTesting(null);
    setOidcStoreForTesting(null);
    delete process.env.AUTH_ISSUER;
    delete process.env.AUTH_CLIENT_ID;
    delete process.env.AUTH_CLIENT_SECRET;
    delete process.env.AUTH_HOOK_SECRET;
    delete process.env.APP_ORIGIN;
    delete process.env.MAIL_API_KEY;
    delete process.env.SCW_TEM_PROJECT_ID;
    delete process.env.MAIL_REPLY_TO;
    delete process.env.MAIL_FROM_EMAIL;
    delete process.env.MAIL_FROM_NAME;
    delete process.env.OIDC_REALM;
  });

  it("seals and unseals flow cookie values and rejects tampering", () => {
    const sealed = sealCookieValue({ state: "abc", nonce: "xyz" }, TEST_CLIENT_SECRET);
    expect(unsealCookieValue(sealed, TEST_CLIENT_SECRET)).toEqual({ state: "abc", nonce: "xyz" });
    expect(unsealCookieValue(`${sealed}x`, TEST_CLIENT_SECRET)).toBeNull();
    expect(unsealCookieValue(sealed, "wrong-secret")).toBeNull();
  });

  it("GET /api/oidc/login sets encrypted flow cookie and redirects 303", async () => {
    const req = new NextRequest(`${TEST_ORIGIN}/api/oidc/login?next=/dashboard`);
    const res = await loginGet(req);
    expect(res.status).toBe(303);
    expect(res.headers.get("location")).toBe(`${TEST_ISSUER}/api/auth/oauth2/authorize?state=st-1`);
    const cookie = res.cookies.get(FLOW_COOKIE_NAME);
    expect(cookie?.value).toBeTruthy();
    const unsealed = unsealCookieValue<{ state: string; nonce: string; next: string }>(
      cookie!.value,
      TEST_CLIENT_SECRET,
    );
    expect(unsealed).toMatchObject({ state: "st-1", nonce: "nonce-1", next: "/dashboard" });
  });

  it("GET /api/oidc/callback exchanges code, creates session + identity_link, sets cookie", async () => {
    const sealedFlow = sealCookieValue(
      { codeVerifier: "verifier-1", state: "st-1", nonce: "nonce-1", next: "/dashboard" },
      TEST_CLIENT_SECRET,
    );
    const req = new NextRequest(
      `${TEST_ORIGIN}/api/oidc/callback?code=auth-code-1&state=st-1`,
      { headers: { cookie: `${FLOW_COOKIE_NAME}=${sealedFlow}` } },
    );
    const res = await callbackGet(req);
    expect(res.status).toBe(303);
    expect(res.headers.get("location")).toBe(`${TEST_ORIGIN}/dashboard`);
    expect(res.cookies.get(SESSION_COOKIE_NAME)?.value).toBe("sid-1");
    expect(store.sessions.size).toBe(1);
    expect(store.links.size).toBe(1);
  });

  it("GET /api/oidc/callback falls back to userinfo when ID token omits email/name", async () => {
    mockClient.exchangeCode.mockResolvedValueOnce({
      accessToken: "opaque-access-token",
      refreshToken: "refresh-1",
      idToken: TEST_ID_TOKEN,
      expiresIn: 300,
      tokenType: "Bearer",
      claims: {
        iss: TEST_ISSUER,
        sub: "user-sub-1",
        aud: TEST_CLIENT_ID,
        exp: Math.floor(Date.now() / 1000) + 300,
        iat: Math.floor(Date.now() / 1000),
      },
    });
    const sealedFlow = sealCookieValue(
      { codeVerifier: "verifier-1", state: "st-1", nonce: "nonce-1", next: "/dashboard" },
      TEST_CLIENT_SECRET,
    );
    const req = new NextRequest(
      `${TEST_ORIGIN}/api/oidc/callback?code=auth-code-1&state=st-1`,
      { headers: { cookie: `${FLOW_COOKIE_NAME}=${sealedFlow}` } },
    );
    const res = await callbackGet(req);
    expect(res.status).toBe(303);
    expect(mockClient.fetchUserInfo).toHaveBeenCalledWith("opaque-access-token");
    expect(store.links.get(identityLinkId(TEST_ISSUER, "user-sub-1"))?.email).toBe(
      "user@example.test",
    );
    expect(store.sessions.get("sid-1")?.email).toBe("user@example.test");
  });

  it("GET /api/oidc/callback rejects state mismatch without exchanging code", async () => {
    const sealedFlow = sealCookieValue(
      { codeVerifier: "verifier-1", state: "st-1", nonce: "nonce-1", next: "/dashboard" },
      TEST_CLIENT_SECRET,
    );
    const req = new NextRequest(
      `${TEST_ORIGIN}/api/oidc/callback?code=auth-code-1&state=wrong-state`,
      { headers: { cookie: `${FLOW_COOKIE_NAME}=${sealedFlow}` } },
    );
    const res = await callbackGet(req);
    expect(res.status).toBe(303);
    expect(res.headers.get("location")).toContain("oidc_error=state_mismatch");
    expect(mockClient.exchangeCode).not.toHaveBeenCalled();
  });

  it("GET /api/oidc/session refreshes stale sessions and deletes refused sessions", async () => {
    const created = await store.createSession({
      sub: "user-sub-1",
      iss: TEST_ISSUER,
      actorUid: "actor-1",
      email: "user@example.test",
      name: "Test User",
      oidcSid: "oidc-sid-1",
      accessToken: "old-token",
      refreshToken: "refresh-1",
      idToken: "id-1",
      accessTokenExpiresAt: Date.now() + 60_000,
      refreshedAt: Date.now() - REFRESH_INTERVAL_MS - 10_000,
    });

    const req = new NextRequest(`${TEST_ORIGIN}/api/oidc/session`, {
      headers: { cookie: `${SESSION_COOKIE_NAME}=${created.sid}` },
    });
    const res = await sessionGet(req);
    expect(res.status).toBe(200);
    const body = (await res.json()) as { authenticated: boolean; user: { uid: string } };
    expect(body.authenticated).toBe(true);
    expect(body.user.uid).toBe("actor-1");
    expect(mockClient.refreshTokens).toHaveBeenCalledWith("refresh-1");

    // Simulate deactivated user on next refresh
    await store.updateSession(created.sid, {
      refreshedAt: Date.now() - REFRESH_INTERVAL_MS - 10_000,
    });
    mockClient.refreshTokens.mockRejectedValueOnce(new RealmClientError("invalid_grant", 400, "invalid_grant"));

    const res2 = await sessionGet(req);
    expect(res2.status).toBe(401);
    expect(store.sessions.size).toBe(0);
  });

  it("DELETE /api/oidc/session deletes session and returns endSessionUrl when everywhere=1", async () => {
    const created = await store.createSession({
      sub: "user-sub-1",
      iss: TEST_ISSUER,
      actorUid: "actor-1",
      email: "user@example.test",
      name: "Test User",
      accessToken: "tok",
      idToken: "id-1",
      accessTokenExpiresAt: Date.now() + 300_000,
      refreshedAt: Date.now(),
    });
    const req = new NextRequest(`${TEST_ORIGIN}/api/oidc/session?everywhere=1`, {
      method: "DELETE",
      headers: { cookie: `${SESSION_COOKIE_NAME}=${created.sid}` },
    });
    const res = await sessionDelete(req);
    expect(res.status).toBe(200);
    const body = (await res.json()) as { ok: boolean; endSessionUrl?: string };
    expect(body.ok).toBe(true);
    expect(body.endSessionUrl).toBe(`${TEST_ISSUER}/api/auth/oauth2/end-session`);
    expect(store.sessions.size).toBe(0);
  });

  it("POST /api/oidc/logout verifies back-channel logout token and removes matching sessions", async () => {
    await store.createSession({
      sub: "user-sub-1",
      iss: TEST_ISSUER,
      actorUid: "actor-1",
      email: "user@example.test",
      name: "Test User",
      oidcSid: "oidc-sid-1",
      accessToken: "tok",
      accessTokenExpiresAt: Date.now() + 300_000,
      refreshedAt: Date.now(),
    });

    const req = new NextRequest(`${TEST_ORIGIN}/api/oidc/logout`, {
      method: "POST",
      headers: { "content-type": "application/x-www-form-urlencoded" },
      body: "logout_token=signed.logout.jwt",
    });
    const res = await logoutPost(req);
    expect(res.status).toBe(204);
    expect(store.sessions.size).toBe(0);
  });

  it("POST /api/oidc/mail verifies HMAC, stores in dev outbox, and blocks replay", async () => {
    const payload = JSON.stringify({
      template: "invite",
      inviteId: "inv-1",
      to: "user@example.test",
      name: "User",
      locale: "en",
      link: `${TEST_ISSUER}/invite#token=abc`,
      expiresAt: new Date(Date.now() + 3600_000).toISOString(),
    });
    const headers = signHook(TEST_HOOK_SECRET, payload);

    const res1 = await mailPost(
      new NextRequest(`${TEST_ORIGIN}/api/oidc/mail`, { method: "POST", headers, body: payload }),
    );
    expect(res1.status).toBe(200);
    expect(store.outbox).toHaveLength(1);

    // Replay with same signature must be rejected
    const res2 = await mailPost(
      new NextRequest(`${TEST_ORIGIN}/api/oidc/mail`, { method: "POST", headers, body: payload }),
    );
    expect(res2.status).toBe(401);
  });

  it("POST /api/oidc/invite verifies HMAC and links identity idempotently", async () => {
    const payload = JSON.stringify({
      event: "invite-accepted",
      inviteId: "inv-42",
      userId: "user-sub-42",
      email: "new-user@example.test",
      name: "New User",
      payload: { actorUid: "existing-firebase-uid", groupTags: ["ops", "cohort-a"] },
      profile: {},
      acceptedAt: new Date().toISOString(),
    });
    const headers = signHook(TEST_HOOK_SECRET, payload);

    const res = await invitePost(
      new NextRequest(`${TEST_ORIGIN}/api/oidc/invite`, { method: "POST", headers, body: payload }),
    );
    expect(res.status).toBe(200);
    const body = (await res.json()) as { ok: boolean; actorUid: string };
    expect(body.ok).toBe(true);
    expect(body.actorUid).toBe("existing-firebase-uid");
    expect(store.links.get(identityLinkId(TEST_ISSUER, "user-sub-42"))?.actorUid).toBe(
      "existing-firebase-uid",
    );

    const created = await store.createSession({
      sub: "user-sub-42",
      iss: TEST_ISSUER,
      actorUid: "existing-firebase-uid",
      email: "new-user@example.test",
      name: "New User",
      accessToken: "tok",
      accessTokenExpiresAt: Date.now() + 300_000,
      refreshedAt: Date.now(),
    });
    const sessionRes = await sessionGet(
      new NextRequest(`${TEST_ORIGIN}/api/oidc/session`, {
        headers: { cookie: `${SESSION_COOKIE_NAME}=${created.sid}` },
      }),
    );
    expect(sessionRes.status).toBe(200);
    const sessionBody = (await sessionRes.json()) as { user: { groupTags: string[] } };
    expect(sessionBody.user.groupTags).toEqual(["ops", "cohort-a"]);
  });

  it("selectBackendBearerToken falls back to idToken when accessToken is opaque", () => {
    const session: OidcSessionRecord = {
      sid: "s1",
      sub: "u1",
      iss: TEST_ISSUER,
      actorUid: "a1",
      email: "u@example.test",
      name: "U",
      accessToken: "opaque-token-without-dots",
      idToken: "hdr.payload.sig",
      accessTokenExpiresAt: Date.now() + 300_000,
      refreshedAt: Date.now(),
      createdAt: Date.now(),
    };
    expect(selectBackendBearerToken(session)).toBe("hdr.payload.sig");
  });

  it("getScalewayTemConfig needs only a sender address; the other settings have defaults", () => {
    process.env.MAIL_API_KEY = "scw-secret-key";
    process.env.SCW_TEM_PROJECT_ID = "proj-123";
    process.env.MAIL_FROM_EMAIL = "auth@mail.example.com";
    const cfg = getScalewayTemConfig();
    expect(cfg).toEqual({
      apiKey: "scw-secret-key",
      projectId: "proj-123",
      region: "fr-par",
      fromEmail: "auth@mail.example.com",
      fromName: "Sunholo",
      replyTo: undefined,
      realm: "sunholo",
      env: "dev",
      headerSigningSecret: undefined,
    });
  });

  it("POST /api/oidc/mail answers 503 and sends nothing when no sender address is set", async () => {
    process.env.MAIL_API_KEY = "scw-secret-key";
    process.env.SCW_TEM_PROJECT_ID = "proj-123";
    expect(() => getScalewayTemConfig()).toThrow("MAIL_FROM_EMAIL is not set");
    const fetchSpy = vi.spyOn(globalThis, "fetch");
    const body = JSON.stringify({
      template: "password-reset",
      to: "user@example.test",
      link: `${TEST_ISSUER}/reset#token=abc`,
      expiresAt: new Date(Date.now() + 3600_000).toISOString(),
    });
    const res = await mailPost(
      new NextRequest(`${TEST_ORIGIN}/api/oidc/mail`, {
        method: "POST",
        headers: signHook(TEST_HOOK_SECRET, body),
        body,
      }),
    );
    expect(res.status).toBe(503);
    expect(await res.json()).toEqual({ code: "MAIL_FROM_NOT_CONFIGURED" });
    expect(fetchSpy).not.toHaveBeenCalled();
    fetchSpy.mockRestore();
  });

  it("renders localized invite mail and sends via Scaleway TEM v1alpha1 with structured Sunholo headers", async () => {
    const mail = {
      template: "invite" as const,
      inviteId: "deliv-42",
      to: "user@example.test",
      name: "Anne",
      locale: "en",
      link: `${TEST_ISSUER}/invite#token=xyz`,
      expiresAt: "2026-12-10T12:00:00Z",
    };
    const rendered = renderOidcMail(mail, "MyApp");
    expect(rendered.subject).toBe("You have been invited to MyApp");
    expect(rendered.text).toContain("Hi Anne,");
    expect(rendered.text).toContain(mail.link);

    let sentBody: Record<string, unknown> | undefined;
    const mockFetch = vi.fn(async (_url: string, init?: RequestInit) => {
      sentBody = JSON.parse(String(init?.body ?? "{}")) as Record<string, unknown>;
      return new Response(JSON.stringify({ emails: [{ id: "tem-msg-1" }] }), { status: 200 });
    });
    const result = await sendViaScalewayTem(
      mail,
      {
        apiKey: "scw-secret-key",
        projectId: "proj-123",
        region: "fr-par",
        fromEmail: "auth@mail.example.com",
        fromName: "MyApp",
        replyTo: "support@example.com",
        realm: "myapp",
        env: "dev",
        headerSigningSecret: "test-header-secret",
      },
      mockFetch as unknown as typeof fetch,
    );
    expect(result.emailId).toBe("tem-msg-1");
    expect(mockFetch).toHaveBeenCalledWith(
      "https://api.scaleway.com/transactional-email/v1alpha1/regions/fr-par/emails",
      expect.objectContaining({ method: "POST" }),
    );
    const headers = (sentBody?.additional_headers as Array<{ key: string; value: string }>) ?? [];
    const headerMap = Object.fromEntries(headers.map((h) => [h.key, h.value]));
    expect(headerMap["Reply-To"]).toBe("support@example.com");
    expect(headerMap["Auto-Submitted"]).toBe("auto-generated");
    expect(headerMap["List-Id"]).toBe("<auth.myapp.sunholo.com>");
    expect(headerMap["X-Entity-Ref-ID"]).toBe("<deliv-42>");
    expect(headerMap["X-Sunholo-Realm"]).toBe("myapp");
    expect(headerMap["X-Sunholo-Env"]).toBe("dev");
    expect(headerMap["X-Sunholo-Event"]).toBe("invite");
    expect(headerMap["X-Sunholo-Delivery-Id"]).toBe("deliv-42");
    expect(headerMap["X-Sunholo-Sig"]).toMatch(/^[a-f0-9]{64}$/);
  });
});
