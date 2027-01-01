"use client";

/**
 * Google Drive files as documents (docs/design/v6.46.0/google-drive-import.md):
 * the fields a Drive copy's record carries, read the same way by the library
 * list, the document viewer and the Drive tab, plus the three calls the UI
 * makes. Every call resolves (never throws) to something the caller shows.
 */

import { firestoreTimestampToIso } from "@/lib/firebase";
import { fetchWithAuth } from "@/lib/apiClient";

/** Where the copy came from in Drive, as the backend last saw it. */
export interface DriveSourceRef {
  fileId: string;
  mimeType: string;
  modifiedTime: string;
  viewUrl: string;
  title: string;
  path: string[];
  /** Unix seconds. */
  checkedAt: number | null;
  /** Unix seconds: the last check that couldn't reach Google. */
  checkFailedAt: number | null;
  /** Unix seconds: the last check Google wanted an approval for. */
  approvalAskedAt: number | null;
  keptReason: string;
  /** ISO: the original's version in Drive when it changed after the copy was edited here. */
  originalModifiedTime: string;
}

/** `current` follows Drive; `kept`: access lost, the copy stays; `edited`: changed here, so it stopped following Drive. */
export type DriveSourceState = "current" | "kept" | "edited";

/** The Drive fields of a document record; all absent on any other document. */
export interface DriveCopyFields {
  driveFileId?: string;
  /** `kept`: access lost in Drive; `edited`: changed here. Either way it stops updating. */
  sourceState?: DriveSourceState;
  sourceRef?: DriveSourceRef;
  /** ISO: when a check last brought a new version in. */
  driveUpdatedAt?: string;
  /** ISO: when the owner last opened it. */
  driveSeenAt?: string;
  /** ISO: when it was changed here (`sourceState: "edited"`). */
  driveEditedAt?: string;
}

const seconds = (v: unknown): number | null => (typeof v === "number" && Number.isFinite(v) && v > 0 ? v : null);
const text = (v: unknown): string => (typeof v === "string" ? v : "");

/** Pick the Drive fields out of a record (Firestore data or the API's JSON). */
export function readDriveFields(data: Record<string, unknown>): DriveCopyFields {
  if (data.source !== "drive") return {};
  const raw = (data.sourceRef && typeof data.sourceRef === "object" ? data.sourceRef : {}) as Record<string, unknown>;
  return {
    driveFileId: text(data.driveFileId) || text(raw.fileId) || undefined,
    sourceState: data.sourceState === "kept" || data.sourceState === "edited" ? data.sourceState : "current",
    sourceRef: {
      fileId: text(raw.fileId),
      mimeType: text(raw.mimeType),
      modifiedTime: text(raw.modifiedTime),
      viewUrl: text(raw.viewUrl),
      title: text(raw.title),
      path: Array.isArray(raw.path) ? raw.path.filter((p): p is string => typeof p === "string") : [],
      checkedAt: seconds(raw.checkedAt),
      checkFailedAt: seconds(raw.checkFailedAt),
      approvalAskedAt: seconds(raw.approvalAskedAt),
      keptReason: text(raw.keptReason),
      originalModifiedTime: text(raw.originalModifiedTime),
    },
    driveUpdatedAt: firestoreTimestampToIso(data.driveUpdatedAt) ?? undefined,
    driveSeenAt: firestoreTimestampToIso(data.driveSeenAt) ?? undefined,
    driveEditedAt: firestoreTimestampToIso(data.driveEditedAt) ?? undefined,
  };
}

/** A check brought a new version in since the owner last opened the copy. */
export function updatedSinceSeen(doc: Pick<DriveCopyFields, "driveUpdatedAt" | "driveSeenAt">): boolean {
  const updated = doc.driveUpdatedAt ? Date.parse(doc.driveUpdatedAt) : NaN;
  if (Number.isNaN(updated)) return false;
  const seen = doc.driveSeenAt ? Date.parse(doc.driveSeenAt) : NaN;
  return Number.isNaN(seen) || updated > seen;
}

/** Only an http(s) link becomes an href. */
export function safeDriveUrl(url: string | undefined): string | undefined {
  if (!url) return undefined;
  try {
    const u = new URL(url);
    return u.protocol === "https:" || u.protocol === "http:" ? u.toString() : undefined;
  } catch {
    return undefined;
  }
}

export type DriveImportStatus = "imported" | "updated" | "unchanged" | "kept" | "edited" | "waiting" | "refused" | "failed";

export interface DriveImportResult {
  status: DriveImportStatus;
  /** Plain words for the person. */
  message: string;
  docId?: string;
  approveUrl?: string;
  /** A check Google wanted an approval for: the copy stayed as it was. */
  needsApproval?: boolean;
  /** `edited`: the original has changed in Drive since the copy was edited here. */
  originalChanged?: boolean;
  /** The stored document, on `imported` / `updated`. */
  document?: { originalFilename?: string };
}

function failed(message: string): DriveImportResult {
  return { status: "failed", message };
}

async function readResult(res: Response, fallback: string): Promise<DriveImportResult> {
  const body = (await res.json().catch(() => null)) as Record<string, unknown> | null;
  if (!res.ok || !body) {
    const detail = body?.detail;
    const said =
      typeof detail === "string"
        ? detail
        : detail && typeof detail === "object" && typeof (detail as { message?: unknown }).message === "string"
          ? (detail as { message: string }).message
          : "";
    return failed(said || `${fallback} (HTTP ${res.status}).`);
  }
  return body as unknown as DriveImportResult;
}

/** Bring a Drive file in as a document, or bring its copy up to date. `useDriveVersion`:
 * replace a copy edited here with Drive's version (the edit stays in its history). */
export async function importFromDrive(fileId: string, opts: { useDriveVersion?: boolean } = {}): Promise<DriveImportResult> {
  try {
    const res = await fetchWithAuth("/api/proxy/api/documents/import-from-drive", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(opts.useDriveVersion ? { fileId, useDriveVersion: true } : { fileId }),
    });
    return await readResult(res, "Couldn't add it to your documents");
  } catch {
    return failed("Couldn't add it to your documents (network error). Try again.");
  }
}

export interface DriveCopyState {
  docId: string;
  state: DriveSourceState;
  /** The document's filename, e.g. "Plan.docx"; "" when unknown. */
  filename: string;
}

/** Which of these Drive files the person already has as documents. Empty on any failure. */
export async function fetchDriveCopies(fileIds: string[]): Promise<Record<string, DriveCopyState>> {
  const ids = fileIds.filter(Boolean).slice(0, 100);
  if (!ids.length) return {};
  try {
    const res = await fetchWithAuth(`/api/proxy/api/documents/drive-copies?fileIds=${encodeURIComponent(ids.join(","))}`);
    if (!res?.ok) return {};
    const body = (await res.json().catch(() => null)) as { copies?: Record<string, unknown> } | null;
    const out: Record<string, DriveCopyState> = {};
    for (const [id, raw] of Object.entries(body?.copies ?? {})) {
      const r = raw as { docId?: unknown; state?: unknown; filename?: unknown } | null;
      if (r && typeof r.docId === "string" && r.docId)
        out[id] = {
          docId: r.docId,
          state: r.state === "kept" || r.state === "edited" ? r.state : "current",
          filename: typeof r.filename === "string" ? r.filename : "",
        };
    }
    return out;
  } catch {
    return {};
  }
}

export type DriveCheckResult = DriveImportResult | { status: "skipped"; message?: string };

/** Check a copy against Drive (the server checks at most every few minutes). */
export async function checkDrive(docId: string): Promise<DriveCheckResult> {
  try {
    const res = await fetchWithAuth(`/api/proxy/api/documents/${encodeURIComponent(docId)}/check-drive`, { method: "POST" });
    return await readResult(res, "Couldn't check Drive");
  } catch {
    return failed("Couldn't check Drive (network error).");
  }
}
