import {
  getOidcServerConfig,
  getRealmClient,
  REFRESH_INTERVAL_MS,
  SESSION_COOKIE_NAME,
} from "@/lib/oidc/config";
import { RealmClientError } from "@/lib/oidc/realmClient";
import { getOidcStore, type OidcSessionRecord } from "@/lib/oidc/store";

export interface ResolvedOidcSession {
  session: OidcSessionRecord;
  bearerToken: string;
}

const EXPIRY_SKEW_MS = 60 * 1000;

function looksLikeJwtForIssuer(token: string | undefined, expectedIss: string): boolean {
  if (!token) return false;
  const parts = token.split(".");
  if (parts.length !== 3) return false;
  try {
    const payload = JSON.parse(Buffer.from(parts[1]!, "base64url").toString("utf8")) as {
      iss?: unknown;
    };
    return payload.iss === expectedIss;
  } catch {
    return false;
  }
}

/**
 * Pick the JWT to send to the FastAPI sidecar.
 *
 * `@better-auth/oauth-provider` issues opaque access tokens by default unless
 * a resource indicator is configured, while `idToken` is always an RS256 JWT
 * signed by the realm's JWKS. Prefer `accessToken` when it is a realm-issued
 * JWT; otherwise fall back to `idToken`.
 */
export function selectBackendBearerToken(session: OidcSessionRecord): string {
  if (looksLikeJwtForIssuer(session.accessToken, session.iss)) {
    return session.accessToken;
  }
  if (session.idToken) {
    return session.idToken;
  }
  return session.accessToken;
}

/**
 * Load an OIDC session by `sid` and enforce the 5-minute refresh backstop.
 *
 * If `refreshedAt` is older than 5 minutes (or the access token is within 60s
 * of expiry), refreshes tokens with `auth-server`. If `auth-server` refuses
 * the refresh (account deactivated or grant revoked), deletes the local
 * session and returns `null` so the caller clears the cookie and rejects.
 */
export async function resolveActiveOidcSession(
  sid: string | undefined | null,
  fallbackOrigin?: string,
): Promise<ResolvedOidcSession | null> {
  if (!sid) return null;
  const cfg = getOidcServerConfig(fallbackOrigin);
  const client = getRealmClient(fallbackOrigin);
  if (!cfg || !client) return null;

  const store = getOidcStore();
  let session = await store.getSession(sid);
  if (!session) return null;

  const now = Date.now();
  const needsRefresh =
    now - session.refreshedAt > REFRESH_INTERVAL_MS ||
    session.accessTokenExpiresAt - EXPIRY_SKEW_MS <= now;

  if (needsRefresh) {
    if (!session.refreshToken) {
      await store.deleteSession(sid);
      return null;
    }
    try {
      const refreshed = await client.refreshTokens(session.refreshToken);
      const nextExpiresAt = now + (refreshed.expiresIn ?? 300) * 1000;
      const patch = {
        accessToken: refreshed.accessToken,
        refreshToken: refreshed.refreshToken ?? session.refreshToken,
        idToken: refreshed.idToken ?? session.idToken,
        accessTokenExpiresAt: nextExpiresAt,
        refreshedAt: now,
      };
      await store.updateSession(sid, patch);
      session = { ...session, ...patch };
    } catch (err) {
      if (err instanceof RealmClientError) {
        await store.deleteSession(sid);
        return null;
      }
      // Transient network error: if the current token isn't expired yet, let it
      // ride until the next request; otherwise fail closed.
      if (session.accessTokenExpiresAt <= now) {
        return null;
      }
    }
  }

  return {
    session,
    bearerToken: selectBackendBearerToken(session),
  };
}

/** Parse a specific cookie from a raw `Cookie` request header. */
export function readCookieFromHeader(cookieHeader: string | null, name: string): string | null {
  if (!cookieHeader) return null;
  for (const part of cookieHeader.split(";")) {
    const idx = part.indexOf("=");
    if (idx === -1) continue;
    const key = part.slice(0, idx).trim();
    if (key === name) {
      return decodeURIComponent(part.slice(idx + 1).trim());
    }
  }
  return null;
}

export function readOidcSessionIdFromHeaders(headers: Headers): string | null {
  return readCookieFromHeader(headers.get("cookie"), SESSION_COOKIE_NAME);
}
