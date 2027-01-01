"use client";

// "Move in Drive…" (google-drive-import.md, decision 8): pick My Drive, a recent
// folder or one mirrored under the sidebar's Google Drive folder, and move the
// document's saved Drive file there. Used from the document's menu in the
// sidebar and from the saved line in the workbench.

import { useEffect, useId, useRef, useState } from "react";
import { Check } from "lucide-react";
import { useT } from "@/i18n";
import { Button } from "@/components/ui/button";
import { Spinner } from "@/components/ui/spinner";
import { notifyDocumentsChanged } from "@/lib/documentEvents";
import { safeDriveUrl } from "@/lib/driveCopy";
import { fetchDriveSaveOptions, moveInDrive, type DriveFolderChoice, type DriveSaveResult } from "@/lib/driveSave";

const LINK = "rounded font-medium underline underline-offset-2 hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring";

/** "Finance / 2027" for a folder in My Drive, "My Drive" for My Drive itself. */
export function driveFolderName(f: Pick<DriveFolderChoice, "path" | "label">): string {
  return f.path.length ? f.path.join(" / ") : f.label;
}

export function DriveMovePicker({
  docId,
  title,
  onClose,
  className = "",
}: {
  docId: string;
  /** The document's name, for the heading. */
  title: string;
  onClose: () => void;
  className?: string;
}) {
  const t = useT("DriveMovePicker");
  const headingId = useId();
  const [folders, setFolders] = useState<DriveFolderChoice[] | null>(null);
  const [viewUrl, setViewUrl] = useState<string | undefined>();
  const [loadError, setLoadError] = useState<string | null>(null);
  const [picked, setPicked] = useState<string>("");
  const [pending, setPending] = useState(false);
  const [result, setResult] = useState<DriveSaveResult | null>(null);
  const [approveOpened, setApproveOpened] = useState(false);
  const listRef = useRef<HTMLFieldSetElement>(null);
  const outcomeRef = useRef<HTMLDivElement>(null);
  const headingRef = useRef<HTMLParagraphElement>(null);

  useEffect(() => {
    let live = true;
    headingRef.current?.focus();
    void fetchDriveSaveOptions(docId).then((r) => {
      if (!live) return;
      if (!r.ok) {
        setLoadError(r.message);
        return;
      }
      setFolders(r.options.folders);
      setViewUrl(safeDriveUrl(r.options.driveSave?.viewUrl));
      setPicked(r.options.folders.find((f) => f.current)?.id ?? r.options.folders[0]?.id ?? "");
    });
    return () => {
      live = false;
    };
  }, [docId]);

  // Once the folders are in, focus lands on the picked one.
  useEffect(() => {
    if (folders) listRef.current?.querySelector<HTMLInputElement>("input:checked")?.focus();
  }, [folders]);

  // A Move that gives way to its outcome hands focus to the outcome.
  useEffect(() => {
    if (result && result.status !== "refused" && result.status !== "failed") outcomeRef.current?.focus();
  }, [result]);

  const chosen = folders?.find((f) => f.id === picked);
  const current = folders?.find((f) => f.current);

  async function move() {
    if (!chosen) return;
    setPending(true);
    setResult(null);
    setApproveOpened(false);
    const r = await moveInDrive(docId, chosen.id);
    setPending(false);
    setResult(r);
    if (r.status === "moved") notifyDocumentsChanged();
  }

  const done = result?.status === "moved" || result?.status === "waiting";

  return (
    <div
      role="group"
      aria-labelledby={headingId}
      className={`rounded-md border border-border bg-background p-2.5 text-xs shadow-sm ${className}`}
      onKeyDown={(e) => {
        if (e.key === "Escape" && !pending) {
          e.stopPropagation();
          onClose();
        }
      }}
    >
      <p id={headingId} ref={headingRef} tabIndex={-1} className="font-semibold focus:outline-none">
        {t("title", { title })}
      </p>
      {loadError ? (
        <p role="alert" className="mt-2 text-destructive">
          {loadError}
        </p>
      ) : !folders ? (
        <p role="status" className="mt-2 inline-flex items-center gap-1.5 text-muted-foreground">
          <Spinner size="xs" />
          {t("loading")}
        </p>
      ) : done ? null : (
        <fieldset ref={listRef} className="mt-2" disabled={pending}>
          <legend className="mb-1 text-[11px] text-muted-foreground">{t("folders")}</legend>
          <div className="max-h-48 space-y-0.5 overflow-y-auto">
            {folders.map((f) => (
              <label
                key={f.id}
                className={`flex cursor-pointer items-center gap-2 rounded px-2 py-1 focus-within:ring-1 focus-within:ring-ring ${
                  f.id === picked ? "bg-primary/10 ring-1 ring-primary/50" : "hover:bg-accent"
                }`}
              >
                <input
                  type="radio"
                  name={`${headingId}-folder`}
                  value={f.id}
                  checked={f.id === picked}
                  onChange={() => setPicked(f.id)}
                  className="h-3 w-3 accent-[hsl(var(--primary))]"
                />
                <span className="min-w-0 flex-1 truncate">{f.label}</span>
                {f.current ? <span className="shrink-0 text-muted-foreground">{t("now")}</span> : null}
              </label>
            ))}
          </div>
        </fieldset>
      )}

      <div aria-live="polite">
        {result ? (
          <div ref={outcomeRef} tabIndex={-1} className="mt-2 focus:outline-none">
            {result.status === "moved" ? (
              <p className="flex flex-wrap items-center gap-x-1">
                <Check className="h-3.5 w-3.5 text-emerald-600" aria-hidden />
                <span>{t("moved", { where: chosen ? driveFolderName(chosen) : "" })}</span>
                {safeDriveUrl(result.driveSave?.viewUrl) ?? viewUrl ? (
                  <>
                    <span aria-hidden>·</span>
                    <a href={safeDriveUrl(result.driveSave?.viewUrl) ?? viewUrl} target="_blank" rel="noopener noreferrer" className={LINK}>
                      {t("open")}
                    </a>
                  </>
                ) : null}
              </p>
            ) : result.status === "waiting" ? (
              <>
                <p className="flex flex-wrap items-center gap-x-1">
                  <span className="font-medium text-amber-700 dark:text-amber-400">{t("waiting")}</span>
                  {safeDriveUrl(result.approveUrl) ? (
                    <>
                      <span aria-hidden>·</span>
                      <a
                        href={safeDriveUrl(result.approveUrl)}
                        target="_blank"
                        rel="noopener noreferrer"
                        className={LINK}
                        onClick={() => setApproveOpened(true)}
                      >
                        {t("approve")}
                      </a>
                    </>
                  ) : null}
                  {approveOpened ? (
                    <>
                      <span aria-hidden>·</span>
                      <button type="button" className={LINK} onClick={() => void move()}>
                        {t("tryAgain")}
                      </button>
                    </>
                  ) : null}
                </p>
                {result.message ? <p className="mt-0.5 text-muted-foreground">{result.message}</p> : null}
              </>
            ) : (
              <p role="alert" className="text-destructive">
                {result.message}
              </p>
            )}
          </div>
        ) : null}
      </div>

      <div className="mt-2 flex justify-end gap-2">
        {done ? (
          <Button size="sm" variant="secondary" className="h-7 px-2" onClick={onClose}>
            {t("close")}
          </Button>
        ) : (
          <>
            <Button size="sm" variant="secondary" className="h-7 px-2" onClick={onClose} disabled={pending}>
              {t("cancel")}
            </Button>
            <Button
              size="sm"
              variant="primary"
              className="h-7 px-2"
              disabled={!chosen || chosen.id === current?.id}
              pending={pending}
              pendingLabel={t("moving")}
              onClick={() => void move()}
            >
              {t("move")}
            </Button>
          </>
        )}
      </div>
    </div>
  );
}
