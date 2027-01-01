import { createHash, randomBytes } from "node:crypto";
import { Firestore } from "@google-cloud/firestore";
import type { Mail } from "@/lib/oidc/realmClient";

export const IDENTITY_LINKS_COLLECTION = "identity_links";
export const OIDC_SESSIONS_COLLECTION = "oidc_sessions";
export const OIDC_HOOK_REPLAYS_COLLECTION = "oidc_hook_replays";
export const OIDC_DEV_MAIL_OUTBOX_COLLECTION = "oidc_dev_mail_outbox";
export const OIDC_INVITES_COLLECTION = "oidc_invites";

export interface IdentityLinkRecord {
  actorUid: string;
  iss: string;
  sub: string;
  provider: string;
  email?: string;
  name?: string;
  groupTags?: string[];
  linkedAt: string;
}

export interface OidcSessionRecord {
  sid: string;
  sub: string;
  iss: string;
  actorUid: string;
  email: string;
  name: string;
  oidcSid?: string;
  accessToken: string;
  refreshToken?: string;
  idToken?: string;
  accessTokenExpiresAt: number; // Unix ms
  refreshedAt: number; // Unix ms
  createdAt: number; // Unix ms
}

export interface OidcStore {
  getIdentityLink(iss: string, sub: string): Promise<IdentityLinkRecord | null>;
  resolveOrCreateIdentityLink(input: {
    iss: string;
    sub: string;
    provider?: string;
    email?: string;
    name?: string;
    actorUid?: string;
    groupTags?: string[];
  }): Promise<IdentityLinkRecord>;
  createSession(input: Omit<OidcSessionRecord, "sid" | "createdAt">): Promise<OidcSessionRecord>;
  getSession(sid: string): Promise<OidcSessionRecord | null>;
  updateSession(
    sid: string,
    patch: Partial<
      Pick<
        OidcSessionRecord,
        "accessToken" | "refreshToken" | "idToken" | "accessTokenExpiresAt" | "refreshedAt"
      >
    >,
  ): Promise<void>;
  deleteSession(sid: string): Promise<void>;
  deleteSessionsByLogout(params: { iss: string; sid?: string; sub?: string }): Promise<number>;
  claimHookReplay(signature: string, expiresAt: number): Promise<boolean>;
  writeDevMailOutbox(mail: Mail): Promise<string>;
  recordAcceptedInvite(input: {
    inviteId: string;
    iss: string;
    userId: string;
    email: string;
    name: string;
    payload: Record<string, unknown>;
    profile: Record<string, unknown>;
    acceptedAt: string;
  }): Promise<{ actorUid: string; alreadyProcessed: boolean }>;
}

/** Deterministic Firestore document ID for `(iss, sub)`. Never keys on email. */
export function identityLinkId(iss: string, sub: string): string {
  return createHash("sha256").update(`${iss}\0${sub}`).digest("hex");
}

/** Default actorUid for a freshly provisioned OIDC user (if not pre-linked to a Firebase UID). */
export function defaultActorUid(iss: string, sub: string): string {
  return `oidc_${identityLinkId(iss, sub).slice(0, 24)}`;
}

let firestoreSingleton: Firestore | null = null;
let storeOverride: OidcStore | null = null;

export function setOidcStoreForTesting(store: OidcStore | null): void {
  storeOverride = store;
}

function getFirestore(): Firestore {
  if (!firestoreSingleton) {
    const projectId =
      process.env.GOOGLE_CLOUD_PROJECT?.trim() ||
      process.env.NEXT_PUBLIC_FIREBASE_PROJECT_ID?.trim() ||
      undefined;
    firestoreSingleton = new Firestore(projectId ? { projectId } : {});
  }
  return firestoreSingleton;
}

function isAlreadyExistsError(err: unknown): boolean {
  if (!err || typeof err !== "object") return false;
  const code = (err as { code?: unknown }).code;
  return code === 6 || code === "ALREADY_EXISTS" || code === "already-exists";
}

function createFirestoreOidcStore(): OidcStore {
  return {
    async getIdentityLink(iss, sub) {
      const db = getFirestore();
      const snap = await db.collection(IDENTITY_LINKS_COLLECTION).doc(identityLinkId(iss, sub)).get();
      if (!snap.exists) return null;
      return snap.data() as IdentityLinkRecord;
    },

    async resolveOrCreateIdentityLink(input) {
      const db = getFirestore();
      const docId = identityLinkId(input.iss, input.sub);
      const ref = db.collection(IDENTITY_LINKS_COLLECTION).doc(docId);
      const existing = await ref.get();
      if (existing.exists) {
        const data = existing.data() as IdentityLinkRecord;
        // Refresh non-key display fields if newly provided.
        const updates: Partial<IdentityLinkRecord> = {};
        if (input.email && input.email !== data.email) updates.email = input.email;
        if (input.name && input.name !== data.name) updates.name = input.name;
        if (input.groupTags && input.groupTags.length > 0) {
          const merged = Array.from(new Set([...(data.groupTags ?? []), ...input.groupTags]));
          if (merged.length !== (data.groupTags ?? []).length) updates.groupTags = merged;
        }
        if (Object.keys(updates).length > 0) {
          await ref.set(updates, { merge: true });
        }
        return { ...data, ...updates };
      }

      const record: IdentityLinkRecord = {
        actorUid: input.actorUid || defaultActorUid(input.iss, input.sub),
        iss: input.iss,
        sub: input.sub,
        provider: input.provider ?? "auth-server",
        ...(input.email ? { email: input.email } : {}),
        ...(input.name ? { name: input.name } : {}),
        ...(input.groupTags && input.groupTags.length > 0 ? { groupTags: input.groupTags } : {}),
        linkedAt: new Date().toISOString(),
      };

      try {
        await ref.create(record);
        return record;
      } catch (err) {
        if (isAlreadyExistsError(err)) {
          const raced = await ref.get();
          if (raced.exists) return raced.data() as IdentityLinkRecord;
        }
        throw err;
      }
    },

    async createSession(input) {
      const db = getFirestore();
      const sid = randomBytes(32).toString("base64url");
      const record: OidcSessionRecord = {
        ...input,
        sid,
        createdAt: Date.now(),
      };
      await db.collection(OIDC_SESSIONS_COLLECTION).doc(sid).set(record);
      return record;
    },

    async getSession(sid) {
      const db = getFirestore();
      const snap = await db.collection(OIDC_SESSIONS_COLLECTION).doc(sid).get();
      if (!snap.exists) return null;
      return snap.data() as OidcSessionRecord;
    },

    async updateSession(sid, patch) {
      const db = getFirestore();
      await db.collection(OIDC_SESSIONS_COLLECTION).doc(sid).set(patch, { merge: true });
    },

    async deleteSession(sid) {
      const db = getFirestore();
      await db.collection(OIDC_SESSIONS_COLLECTION).doc(sid).delete();
    },

    async deleteSessionsByLogout({ iss, sid, sub }) {
      const db = getFirestore();
      const col = db.collection(OIDC_SESSIONS_COLLECTION);
      const docIds = new Set<string>();

      if (sid) {
        const bySid = await col.where("iss", "==", iss).where("oidcSid", "==", sid).get();
        for (const doc of bySid.docs) docIds.add(doc.id);
      }
      if (sub) {
        const bySub = await col.where("iss", "==", iss).where("sub", "==", sub).get();
        for (const doc of bySub.docs) docIds.add(doc.id);
      }
      if (docIds.size === 0) return 0;

      const batch = db.batch();
      for (const id of docIds) {
        batch.delete(col.doc(id));
      }
      await batch.commit();
      return docIds.size;
    },

    async claimHookReplay(signature, expiresAt) {
      const db = getFirestore();
      const ref = db.collection(OIDC_HOOK_REPLAYS_COLLECTION).doc(signature);
      try {
        await ref.create({
          expiresAt,
          createdAt: Math.floor(Date.now() / 1000),
        });
        return true;
      } catch (err) {
        if (isAlreadyExistsError(err)) return false;
        throw err;
      }
    },

    async writeDevMailOutbox(mail) {
      const db = getFirestore();
      const ref = db.collection(OIDC_DEV_MAIL_OUTBOX_COLLECTION).doc();
      await ref.set({
        ...mail,
        receivedAt: new Date().toISOString(),
      });
      return ref.id;
    },

    async recordAcceptedInvite(input) {
      const db = getFirestore();
      const inviteRef = db.collection(OIDC_INVITES_COLLECTION).doc(input.inviteId);
      const existingInvite = await inviteRef.get();
      if (existingInvite.exists) {
        const data = existingInvite.data() as { actorUid: string };
        return { actorUid: data.actorUid, alreadyProcessed: true };
      }

      const requestedActorUid =
        typeof input.payload.actorUid === "string" && input.payload.actorUid.trim()
          ? input.payload.actorUid.trim()
          : undefined;
      const groupTags = Array.isArray(input.payload.groupTags)
        ? input.payload.groupTags.filter((t): t is string => typeof t === "string" && t.length > 0)
        : undefined;

      const link = await this.resolveOrCreateIdentityLink({
        iss: input.iss,
        sub: input.userId,
        provider: "auth-server",
        email: input.email,
        name: input.name,
        actorUid: requestedActorUid,
        ...(groupTags && groupTags.length > 0 ? { groupTags } : {}),
      });

      try {
        await inviteRef.create({
          inviteId: input.inviteId,
          iss: input.iss,
          sub: input.userId,
          actorUid: link.actorUid,
          email: input.email,
          name: input.name,
          payload: input.payload,
          acceptedAt: input.acceptedAt,
          processedAt: new Date().toISOString(),
        });
      } catch (err) {
        if (isAlreadyExistsError(err)) {
          const raced = await inviteRef.get();
          const data = raced.data() as { actorUid?: string } | undefined;
          return { actorUid: data?.actorUid ?? link.actorUid, alreadyProcessed: true };
        }
        throw err;
      }

      return { actorUid: link.actorUid, alreadyProcessed: false };
    },
  };
}

let defaultStore: OidcStore | null = null;

export function getOidcStore(): OidcStore {
  if (storeOverride) return storeOverride;
  if (!defaultStore) {
    defaultStore = createFirestoreOidcStore();
  }
  return defaultStore;
}
