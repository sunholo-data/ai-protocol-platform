"use client";

/**
 * Save to Drive (docs/design/v6.46.0/google-drive-import.md, "Save to Drive"):
 * a document's push-only link to the Drive file saved from it (`driveSave`),
 * and the calls the toolbar, the saved line and the document menu make. Every
 * call resolves (never throws) to something the caller shows.
 */

import { useEffect, useState } from "react";
import { fetchWithAuth } from "@/lib/apiClient";
import { firestoreTimestampToIso } from "@/lib/firebase";

/** Where a document was saved in Drive. */
export interface DriveSaveLink {
  fileId: string;
  viewUrl: string;
  /** `file`: later saves update the same file; `google`: a Google Doc/Sheet/Slides, later saves make a copy. */
  as: "file" | "google";
  title: string;
  parentId: string;
  /** ISO. */
  savedAt: string;
  /** The document's version when it was saved; null for a record without versions. */
  savedVersion: number | null;
  copies: number;
}

const text = (v: unknown): string => (typeof v === "string" ? v : "");

/** Read `driveSave` off a record (Firestore data or the API's JSON); null when it has none. */
export function readDriveSave(raw: unknown): DriveSaveLink | null {
  if (!raw || typeof raw !== "object") return null;
  const r = raw as Record<string, unknown>;
  if (!text(r.fileId)) return null;
  return {
    fileId: text(r.fileId),
    viewUrl: text(r.viewUrl),
    as: r.as === "google" ? "google" : "file",
    title: text(r.title),
    parentId: text(r.parentId),
    savedAt: firestoreTimestampToIso(r.savedAt) ?? "",
    savedVersion: typeof r.savedVersion === "number" ? r.savedVersion : null,
    copies: typeof r.copies === "number" ? r.copies : 1,
  };
}

/** The document changed here after it was saved to Drive. */
export function changedSinceSaved(save: DriveSaveLink | null | undefined, currentVersion: number | null | undefined): boolean {
  return !!save && typeof currentVersion === "number" && typeof save.savedVersion === "number" && currentVersion > save.savedVersion;
}

export interface DriveFolderChoice {
  /** "root" is My Drive. */
  id: string;
  path: string[];
  /** e.g. "My Drive / Finance / 2027". */
  label: string;
  /** Where the saved file is now. */
  current: boolean;
}

export interface DriveSaveDefaults {
  title: string;
  parentId: string;
  asGoogle: boolean;
  canGoogle: boolean;
  /** "Google Doc" | "Google Sheet" | "Google Slides" | "". */
  googleKind: string;
  /** "Word file", "Excel file", "PDF file"… */
  fileKind: string;
  saveable: boolean;
}

export interface DriveSaveOptions {
  defaults: DriveSaveDefaults;
  driveSave: DriveSaveLink | null;
  folders: DriveFolderChoice[];
}

export type DriveSaveStatus = "saved" | "updated" | "moved" | "trashed" | "renamed" | "waiting" | "refused" | "failed";

export interface DriveSaveResult {
  status: DriveSaveStatus;
  /** Plain words for the person. */
  message: string;
  fileId?: string;
  viewUrl?: string;
  approveUrl?: string;
  driveSave?: DriveSaveLink | null;
}

function failed(message: string): DriveSaveResult {
  return { status: "failed", message };
}

async function errorText(res: Response, fallback: string): Promise<string> {
  const body = (await res.json().catch(() => null)) as { detail?: unknown } | null;
  const detail = body?.detail;
  if (typeof detail === "string" && detail) return detail;
  if (detail && typeof detail === "object" && typeof (detail as { message?: unknown }).message === "string") {
    return (detail as { message: string }).message;
  }
  return `${fallback} (HTTP ${res.status}).`;
}

async function post(url: string, body: unknown, fallback: string): Promise<DriveSaveResult> {
  let res: Response;
  try {
    res = await fetchWithAuth(url, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body ?? {}),
    });
  } catch {
    return failed(`${fallback} (network error). Try again.`);
  }
  if (!res.ok) return failed(await errorText(res, fallback));
  const out = (await res.json().catch(() => null)) as (Omit<DriveSaveResult, "driveSave"> & { driveSave?: unknown }) | null;
  if (!out || typeof out.status !== "string") return failed(`${fallback}.`);
  return { ...out, driveSave: out.driveSave === undefined ? undefined : readDriveSave(out.driveSave) };
}

const docUrl = (docId: string, tail: string) => `/api/proxy/api/documents/${encodeURIComponent(docId)}/${tail}`;

/** What the Save to Drive dialog and "Move in Drive…" start with. */
export async function fetchDriveSaveOptions(docId: string): Promise<{ ok: true; options: DriveSaveOptions } | { ok: false; message: string }> {
  let res: Response;
  try {
    res = await fetchWithAuth(docUrl(docId, "drive-save"));
  } catch {
    return { ok: false, message: "Couldn't load your Drive folders (network error)." };
  }
  if (!res.ok) return { ok: false, message: await errorText(res, "Couldn't load your Drive folders") };
  const body = (await res.json().catch(() => null)) as Record<string, unknown> | null;
  const d = (body?.defaults ?? {}) as Record<string, unknown>;
  const folders = Array.isArray(body?.folders) ? (body.folders as Record<string, unknown>[]) : [];
  return {
    ok: true,
    options: {
      defaults: {
        title: text(d.title),
        parentId: text(d.parentId),
        asGoogle: d.asGoogle === true,
        canGoogle: d.canGoogle === true,
        googleKind: text(d.googleKind),
        fileKind: text(d.fileKind),
        saveable: d.saveable !== false,
      },
      driveSave: readDriveSave(body?.driveSave),
      folders: folders
        .filter((f) => text(f.id))
        .map((f) => ({
          id: text(f.id),
          path: Array.isArray(f.path) ? f.path.filter((p): p is string => typeof p === "string") : [],
          label: text(f.label) || text(f.id),
          current: f.current === true,
        })),
    },
  };
}

export interface SaveRequest {
  title?: string;
  parentId?: string;
  asGoogle?: boolean;
  newCopy?: boolean;
}

/** Save the document to Drive, or update the file saved before. */
export function saveToDrive(docId: string, body: SaveRequest = {}): Promise<DriveSaveResult> {
  return post(docUrl(docId, "save-to-drive"), body, "Couldn't save it to Drive");
}

/** Move the document's saved Drive file into another Drive folder ("root" = My Drive). */
export function moveInDrive(docId: string, parentId: string): Promise<DriveSaveResult> {
  return post(docUrl(docId, "move-in-drive"), { parentId }, "Couldn't move it in Drive");
}

/** Move the document's saved Drive file to the bin (Google usually asks first). */
export function trashInDrive(docId: string): Promise<DriveSaveResult> {
  return post(docUrl(docId, "trash-in-drive"), {}, "Couldn't move the Drive file to the bin");
}

/**
 * Whether this person can save to Drive here, from the Google connection status:
 * `granted`; `missing` (the deployment offers it, the person hasn't granted it:
 * point them to Settings); `off` (the deployment doesn't offer it: no button);
 * `unknown` (status unavailable: offer the button, the server's refusal speaks).
 */
export type DriveSaveGrant = "granted" | "missing" | "off" | "unknown";

let grantRequest: Promise<DriveSaveGrant> | null = null;

/** Tests: forget the cached status. */
export function __resetDriveSaveGrant(): void {
  grantRequest = null;
}

async function loadGrant(): Promise<DriveSaveGrant> {
  try {
    const res = await fetchWithAuth("/api/proxy/api/integrations/google/status");
    if (!res?.ok) return "unknown";
    const body = (await res.json().catch(() => null)) as { products?: unknown } | null;
    if (!Array.isArray(body?.products)) return "unknown";
    const product = (body.products as { key?: unknown; state?: unknown }[]).find((p) => p?.key === "drive_write");
    if (!product) return "off";
    return product.state === "active" ? "granted" : "missing";
  } catch {
    return "unknown";
  }
}

/** The "Google Drive (save files)" grant, asked once per page (a failed ask is asked again next time). */
export function useDriveSaveGrant(): DriveSaveGrant | "loading" {
  const [grant, setGrant] = useState<DriveSaveGrant | "loading">("loading");
  useEffect(() => {
    let live = true;
    grantRequest ??= loadGrant().then((g) => {
      if (g === "unknown") grantRequest = null;
      return g;
    });
    void grantRequest.then((g) => {
      if (live) setGrant(g);
    });
    return () => {
      live = false;
    };
  }, []);
  return grant;
}
