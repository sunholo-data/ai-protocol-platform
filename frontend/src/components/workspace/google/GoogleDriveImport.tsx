"use client";

// "Add to documents" on a Drive file (google-drive-import.md, UI): brings the
// file in as a real document — stored, parsed, openable in the workbench — and
// says where it stands: not yet added, adding, in Documents (or a kept copy),
// waiting for the person's approval, or refused with Google's reason.

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Check, Plus } from "lucide-react";
import { useT } from "@/i18n";
import { Button } from "@/components/ui/button";
import { notifyDocumentsChanged } from "@/lib/documentEvents";
import { fetchDriveCopies, importFromDrive, safeDriveUrl, type DriveImportResult, type DriveSourceState } from "@/lib/driveCopy";
import type { CreatedDocumentRef } from "@/lib/createdDocument";
import type { DriveFile } from "./googleData";

export type DriveImportView =
  | { kind: "none" }
  | { kind: "pending" }
  | { kind: "in"; docId: string; state: DriveSourceState; filename: string; message?: string }
  | { kind: "waiting"; approveUrl: string; message: string; opened: boolean }
  | { kind: "refused"; message: string }
  | { kind: "failed"; message: string };

const NONE: DriveImportView = { kind: "none" };

const OFFICE: Record<string, string> = {
  "application/vnd.google-apps.document": "docx",
  "application/vnd.google-apps.spreadsheet": "xlsx",
  "application/vnd.google-apps.presentation": "pptx",
};

/** A folder can't be a document: it gets no button. */
export function isDriveFolder(f: Pick<DriveFile, "type" | "mime">): boolean {
  return f.mime === "application/vnd.google-apps.folder" || /\bfolder\b/i.test(f.type);
}

/** The format chip for a copy: Google's own files arrive as Office files. */
function copyFormat(f: Pick<DriveFile, "mime" | "title">, filename: string): string {
  if (OFFICE[f.mime]) return OFFICE[f.mime];
  const name = filename || f.title;
  return name.includes(".") ? (name.split(".").pop() ?? "").toLowerCase() : "";
}

function fromResult(r: DriveImportResult, title: string): DriveImportView {
  switch (r.status) {
    case "imported":
    case "updated":
    case "unchanged":
      return r.docId ? { kind: "in", docId: r.docId, state: "current", filename: r.document?.originalFilename || title } : { kind: "failed", message: r.message };
    case "kept":
    case "edited":
      // A kept copy, or one edited here: it's in Documents and stays as it is.
      return r.docId
        ? { kind: "in", docId: r.docId, state: r.status, filename: r.document?.originalFilename || title, message: r.message }
        : { kind: "refused", message: r.message };
    case "waiting":
      return safeDriveUrl(r.approveUrl)
        ? { kind: "waiting", approveUrl: safeDriveUrl(r.approveUrl)!, message: r.message, opened: false }
        : { kind: "failed", message: r.message };
    case "refused":
      return { kind: "refused", message: r.message };
    default:
      return { kind: "failed", message: r.message };
  }
}

/**
 * Where each shown file stands. Asks the server once per list which files are
 * already documents; what the person does here (add, approve) overrides that.
 */
export function useDriveImports(files: DriveFile[]) {
  const [known, setKnown] = useState<Record<string, DriveImportView>>({});
  const [local, setLocal] = useState<Record<string, DriveImportView>>({});
  const ids = useMemo(() => files.filter((f) => !isDriveFolder(f)).map((f) => f.id).join(","), [files]);
  // Titles name a tab opened before the copy's own filename is known.
  const titles = useRef(new Map<string, string>());
  titles.current = new Map(files.map((f) => [f.id, f.title]));

  useEffect(() => {
    let cancelled = false;
    void fetchDriveCopies(ids ? ids.split(",") : []).then((copies) => {
      if (cancelled) return;
      const next: Record<string, DriveImportView> = {};
      for (const [id, c] of Object.entries(copies)) next[id] = { kind: "in", docId: c.docId, state: c.state, filename: c.filename || (titles.current.get(id) ?? "") };
      setKnown(next);
    });
    return () => {
      cancelled = true;
    };
  }, [ids]);

  const add = useCallback(async (f: DriveFile) => {
    setLocal((s) => ({ ...s, [f.id]: { kind: "pending" } }));
    const result = await importFromDrive(f.id);
    const view = fromResult(result, f.title);
    setLocal((s) => ({ ...s, [f.id]: view }));
    if (result.status === "imported" || result.status === "updated") notifyDocumentsChanged();
  }, []);

  const approveOpened = useCallback((id: string) => {
    setLocal((s) => {
      const cur = s[id];
      return cur?.kind === "waiting" ? { ...s, [id]: { ...cur, opened: true } } : s;
    });
  }, []);

  const viewFor = useCallback((id: string): DriveImportView => local[id] ?? known[id] ?? NONE, [local, known]);

  return { viewFor, add, approveOpened };
}

const LINK = "rounded font-medium underline underline-offset-2 hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring";

export function DriveImportAction({
  file,
  view,
  onAdd,
  onApproveOpened,
  onOpenDocument,
}: {
  file: DriveFile;
  view: DriveImportView;
  onAdd: (f: DriveFile) => void;
  onApproveOpened: (id: string) => void;
  /** Open a document in the workbench; without it the line has no Open. */
  onOpenDocument?: (doc: CreatedDocumentRef) => void;
}) {
  const t = useT("GoogleDriveTab");
  // The Add button gives way to the outcome: if it had focus, the outcome's
  // first control (Open, Approve, Try again) or the outcome itself takes it.
  const box = useRef<HTMLDivElement>(null);
  const wasPending = useRef(false);
  useEffect(() => {
    const el = box.current;
    if (wasPending.current && view.kind !== "pending" && el && (document.activeElement === document.body || !document.activeElement)) {
      (el.querySelector<HTMLElement>("button, a[href]") ?? el).focus();
    }
    wasPending.current = view.kind === "pending";
  }, [view.kind]);
  if (isDriveFolder(file)) return null;
  const title = file.title || t("untitled");

  if (view.kind === "none" || view.kind === "pending") {
    return (
      <Button
        size="sm"
        variant="secondary"
        className="h-7 px-2"
        pending={view.kind === "pending"}
        pendingLabel={t("adding")}
        onClick={() => onAdd(file)}
      >
        <Plus className="h-3.5 w-3.5" aria-hidden />
        {t("addToDocuments")}
      </Button>
    );
  }

  const tryAgain = (
    <button type="button" onClick={() => onAdd(file)} className={LINK}>
      {t("tryAgain")}
    </button>
  );

  return (
    <div ref={box} tabIndex={-1} className="text-xs focus:outline-none" data-testid="drive-import-state">
      <p role="status" className="flex flex-wrap items-center gap-x-1">
        {view.kind === "in" ? (
          <>
            <span className={view.state !== "current" ? "text-muted-foreground" : "inline-flex items-center gap-1 font-medium text-emerald-700 dark:text-emerald-400"}>
              {view.state !== "current" ? null : <Check className="h-3.5 w-3.5" aria-hidden />}
              {view.state === "kept" ? t("inDocumentsKept") : view.state === "edited" ? t("inDocumentsEdited") : t("inDocuments")}
            </span>
            {onOpenDocument ? (
              <>
                <span aria-hidden>·</span>
                <button
                  type="button"
                  className={LINK}
                  aria-label={t("openDocumentLabel", { title })}
                  onClick={() =>
                    onOpenDocument({ id: view.docId, filename: view.filename || title, format: copyFormat(file, view.filename) })
                  }
                >
                  {t("openDocument")}
                </button>
              </>
            ) : null}
          </>
        ) : view.kind === "waiting" ? (
          <>
            <span className="font-medium text-amber-700 dark:text-amber-400">{t("waiting")}</span>
            <span aria-hidden>·</span>
            <a href={view.approveUrl} target="_blank" rel="noopener noreferrer" className={LINK} onClick={() => onApproveOpened(file.id)}>
              {t("approve")}
            </a>
            {view.opened ? (
              <>
                <span aria-hidden>·</span>
                {tryAgain}
              </>
            ) : null}
          </>
        ) : (
          <>
            <span className="text-destructive">{view.message}</span>
            {view.kind === "failed" ? (
              <>
                <span aria-hidden>·</span>
                {tryAgain}
              </>
            ) : null}
          </>
        )}
      </p>
      {(view.kind === "waiting" || (view.kind === "in" && view.message)) && view.message ? (
        <p className="mt-0.5 text-muted-foreground">{view.message}</p>
      ) : null}
    </div>
  );
}
