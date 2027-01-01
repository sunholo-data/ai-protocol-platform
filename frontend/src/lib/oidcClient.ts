"use client";

import type { User } from "@/lib/firebase";

export interface OidcSessionUser {
  uid: string;
  email: string | null;
  displayName: string | null;
  photoURL: string | null;
  provider: "oidc";
  iss?: string;
  sub?: string;
  groupTags?: string[];
}

export function isOidcEnabled(): boolean {
  const raw = (process.env.NEXT_PUBLIC_OIDC_ENABLED ?? "").trim().toLowerCase();
  return raw === "1" || raw === "true" || raw === "yes" || raw === "on";
}

/** Convert an OIDC BFF profile into the User shape expected by AuthContext. */
export function oidcProfileToUser(profile: OidcSessionUser): User {
  return {
    uid: profile.uid,
    email: profile.email,
    displayName: profile.displayName,
    photoURL: profile.photoURL,
  } as unknown as User;
}

/** Query the Next.js BFF `/api/oidc/session` endpoint. Returns null when signed out or unavailable. */
export async function fetchOidcSession(): Promise<OidcSessionUser | null> {
  if (!isOidcEnabled()) return null;
  try {
    const res = await fetch("/api/oidc/session", {
      method: "GET",
      credentials: "same-origin",
      cache: "no-store",
    });
    if (!res.ok) return null;
    const data = (await res.json()) as { authenticated?: boolean; user?: OidcSessionUser | null };
    if (!data.authenticated || !data.user?.uid) return null;
    return data.user;
  } catch {
    return null;
  }
}

/** End the local OIDC BFF session (and optionally return the realm's end-session URL). */
export async function signOutOidc(everywhere = false): Promise<{ endSessionUrl?: string }> {
  if (!isOidcEnabled()) return {};
  try {
    const suffix = everywhere ? "?everywhere=1" : "";
    const res = await fetch(`/api/oidc/session${suffix}`, {
      method: "DELETE",
      credentials: "same-origin",
      cache: "no-store",
    });
    if (!res.ok) return {};
    return (await res.json()) as { endSessionUrl?: string };
  } catch {
    return {};
  }
}
