"use client";

// Save to Drive (google-drive-import.md, "Save to Drive", decisions 1–3, 6–8):
// the toolbar button (or, without the grant, where to get it), the panel that
// asks name / where / as what, and the saved line that links to the file and
// offers the next save when the document has changed since.

import { forwardRef, useEffect, useId, useRef, useState, type ReactNode } from "react";
import Link from "next/link";
import { Check } from "lucide-react";
import { useFormat, useT } from "@/i18n";
import { Button } from "@/components/ui/button";
import { DriveMark } from "@/components/workspace/google/DriveMark";
import { notifyDocumentsChanged } from "@/lib/documentEvents";
import { safeDriveUrl } from "@/lib/driveCopy";
import {
  changedSinceSaved,
  fetchDriveSaveOptions,
  saveToDrive,
  useDriveSaveGrant,
  type DriveSaveOptions,
  type DriveSaveResult,
  type SaveRequest,
} from "@/lib/driveSave";
import type { DocumentDetail } from "@/hooks/useDocument";
import { DriveMovePicker } from "./DriveMovePicker";

const LINK = "rounded font-medium underline underline-offset-2 hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring";
const NOTE = "mx-3 mb-2 rounded-md border px-2.5 py-1.5 text-xs";
const AMBER = `${NOTE} border-amber-500/40 bg-amber-500/10 text-amber-900 dark:text-amber-200`;

/** Formats the server can upload (mirrors drive_save.UPLOAD_MIME); others get no button. */
const SAVEABLE = new Set(["docx", "xlsx", "pptx", "pdf", "md", "txt", "csv", "html", "png", "jpg", "jpeg"]);

export function canSaveToDrive(doc: Pick<DocumentDetail, "sourceFormat" | "originalFilename">): boolean {
  const fmt = (doc.sourceFormat || doc.originalFilename.split(".").pop() || "").toLowerCase().replace(/^\./, "");
  return SAVEABLE.has(fmt);
}

/** The select key the "Saved to Google Drive as …" message uses. */
function savedKind(as: "file" | "google", format: string): string {
  const fmt = format.toLowerCase();
  if (as === "google") return fmt === "xlsx" ? "googleSheet" : fmt === "pptx" ? "googleSlides" : "googleDoc";
  return { docx: "word", xlsx: "excel", pptx: "powerpoint", pdf: "pdf" }[fmt] ?? "other";
}

function Approve({ url, onOpened, label }: { url: string | undefined; onOpened: () => void; label: string }) {
  const href = safeDriveUrl(url);
  if (!href) return null;
  return (
    <>
      <span aria-hidden>·</span>
      <a href={href} target="_blank" rel="noopener noreferrer" className={LINK} onClick={onOpened}>
        {label}
      </a>
    </>
  );
}

/**
 * The toolbar's Save to Drive: a button when this person can save (or when the
 * grant can't be told: the server's refusal then speaks); a pointer to Settings
 * when the deployment offers saving and they haven't granted it; nothing when
 * the deployment doesn't offer it, or the document's kind can't be saved.
 */
export const DriveSaveToolbarButton = forwardRef<
  HTMLButtonElement,
  { doc: DocumentDetail; active: boolean; onToggle: () => void; className: string }
>(function DriveSaveToolbarButton({ doc, active, onToggle, className }, ref) {
  const t = useT("DriveSave");
  const grant = useDriveSaveGrant();
  if (grant === "loading" || grant === "off" || !canSaveToDrive(doc)) return null;
  if (grant === "missing") {
    return (
      <span className="px-1 text-[11px] text-muted-foreground" data-testid="drive-save-connect">
        {t.rich("connect", {
          settings: (chunks) => (
            <Link href="/settings" className={LINK}>
              {chunks}
            </Link>
          ),
        })}
      </span>
    );
  }
  return (
    <button ref={ref} type="button" onClick={onToggle} aria-expanded={active} title={t("buttonHint")} className={className}>
      <span aria-hidden="true">⇪</span>
      <span>{t("button")}</span>
    </button>
  );
});

/** The panel under the toolbar: name, where, as what; then the outcome in place of the buttons. */
export function DriveSavePanel({
  doc,
  onClose,
  onSaved,
  focusTick = 0,
}: {
  doc: DocumentDetail;
  onClose: () => void;
  /** After a save: re-read the document (its `driveSave`). */
  onSaved?: () => void;
  /** Bumped when it's asked to open again while open: focus goes back to the name. */
  focusTick?: number;
}) {
  const t = useT("DriveSave");
  const headingId = useId();
  const nameId = useId();
  const whereId = useId();
  const asId = useId();
  const [options, setOptions] = useState<DriveSaveOptions | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [loadTick, setLoadTick] = useState(0);
  const [name, setName] = useState(doc.originalFilename);
  const [nameTouched, setNameTouched] = useState(false);
  const [where, setWhere] = useState("root");
  const [asGoogle, setAsGoogle] = useState(false);
  const [pending, setPending] = useState(false);
  const [result, setResult] = useState<DriveSaveResult | null>(null);
  const [approveOpened, setApproveOpened] = useState(false);
  const nameRef = useRef<HTMLInputElement>(null);
  const outcomeRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    nameRef.current?.focus();
    nameRef.current?.select();
  }, [focusTick]);

  useEffect(() => {
    let live = true;
    setLoadError(null);
    void fetchDriveSaveOptions(doc.id).then((r) => {
      if (!live) return;
      if (!r.ok) {
        setLoadError(r.message);
        return;
      }
      const d = r.options.defaults;
      setOptions(r.options);
      if (!nameTouched) setName(d.title || doc.originalFilename);
      setWhere(d.parentId || "root");
      setAsGoogle(d.canGoogle && d.asGoogle);
    });
    return () => {
      live = false;
    };
    // The defaults load once per open (and on Try again); typing keeps its name.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [doc.id, loadTick]);

  const done = result?.status === "saved" || result?.status === "updated" || result?.status === "waiting";
  useEffect(() => {
    if (done) outcomeRef.current?.focus();
  }, [done, result]);

  const d = options?.defaults;
  const ext = (doc.sourceFormat || "").toLowerCase();
  const fromDrive = doc.source === "drive";
  // The default folder is "next to the original" for a Drive copy; it may not be among the recent ones.
  const folders = options?.folders ?? [];
  const choices =
    d?.parentId && !folders.some((f) => f.id === d.parentId)
      ? [
          ...folders,
          {
            id: d.parentId,
            path: [],
            label:
              fromDrive && !doc.driveSave
                ? t("nextToOriginal", { label: doc.sourceRef?.path.join(" / ") || "My Drive" })
                : t("savedBefore"),
            current: false,
          },
        ]
      : folders;

  async function save() {
    const body: SaveRequest = { title: name.trim() || undefined, parentId: where };
    if (d?.canGoogle) body.asGoogle = asGoogle;
    setPending(true);
    setResult(null);
    setApproveOpened(false);
    const r = await saveToDrive(doc.id, body);
    setPending(false);
    setResult(r);
    if (r.status === "saved" || r.status === "updated") {
      notifyDocumentsChanged();
      onSaved?.();
    }
  }

  const savedUrl = safeDriveUrl(result?.viewUrl ?? result?.driveSave?.viewUrl ?? undefined);

  return (
    <section
      aria-labelledby={headingId}
      className="border-t px-3 py-3 text-xs"
      data-testid="drive-save-panel"
      onKeyDown={(e) => {
        if (e.key === "Escape" && !pending) {
          e.stopPropagation();
          onClose();
        }
      }}
    >
      <h3 id={headingId} className="mb-2 text-sm font-semibold">
        {t("heading")}
      </h3>
      {d && !d.saveable ? <p className="mb-2 text-destructive">{t("notSaveable")}</p> : null}
      <form
        onSubmit={(e) => {
          e.preventDefault();
          if (!pending && !done) void save();
        }}
        className="grid max-w-lg grid-cols-[5rem_1fr] items-start gap-x-3 gap-y-2"
      >
        <label htmlFor={nameId} className="pt-1.5 text-muted-foreground">
          {t("name")}
        </label>
        <input
          id={nameId}
          ref={nameRef}
          value={name}
          disabled={pending || done}
          onChange={(e) => {
            setName(e.target.value);
            setNameTouched(true);
          }}
          className="rounded-md border bg-background px-2 py-1 text-sm focus:outline-none focus-visible:ring-2 focus-visible:ring-ring disabled:opacity-60"
        />
        <label htmlFor={whereId} className="pt-1.5 text-muted-foreground">
          {t("where")}
        </label>
        <div>
          <select
            id={whereId}
            value={where}
            disabled={pending || done || !options}
            onChange={(e) => setWhere(e.target.value)}
            className="w-full rounded-md border bg-background px-2 py-1 text-sm focus:outline-none focus-visible:ring-2 focus-visible:ring-ring disabled:opacity-60"
          >
            {options ? (
              choices.map((f) => (
                <option key={f.id} value={f.id}>
                  {fromDrive && !doc.driveSave && f.id === d?.parentId && folders.some((x) => x.id === f.id)
                    ? t("nextToOriginal", { label: f.label })
                    : f.label}
                </option>
              ))
            ) : (
              <option value="root">{loadError ? t("myDrive") : t("loading")}</option>
            )}
          </select>
          {loadError ? (
            <p role="alert" className="mt-1 text-destructive">
              {loadError}{" "}
              <button type="button" className={LINK} onClick={() => setLoadTick((n) => n + 1)}>
                {t("tryAgain")}
              </button>
            </p>
          ) : null}
        </div>
        {d?.canGoogle ? (
          <>
            <span id={asId} className="pt-1.5 text-muted-foreground">
              {t("saveAs")}
            </span>
            <div role="radiogroup" aria-labelledby={asId} className="space-y-1.5">
              {[
                { google: true, label: d.googleKind, hint: t("asGoogleHint") },
                { google: false, label: t("asFile", { kind: d.fileKind, ext }), hint: t("asFileHint") },
              ].map((o) => (
                <label
                  key={String(o.google)}
                  className={`flex cursor-pointer items-start gap-2 rounded-md border px-2 py-1.5 focus-within:ring-2 focus-within:ring-ring ${
                    asGoogle === o.google ? "border-primary bg-primary/5" : "border-border"
                  }`}
                >
                  <input
                    type="radio"
                    name={`${headingId}-as`}
                    disabled={pending || done}
                    checked={asGoogle === o.google}
                    onChange={() => setAsGoogle(o.google)}
                    className="mt-0.5 accent-[hsl(var(--primary))]"
                  />
                  <span>
                    <span className="block font-medium">{o.label}</span>
                    <span className="block text-muted-foreground">{o.hint}</span>
                  </span>
                </label>
              ))}
            </div>
          </>
        ) : null}
        {fromDrive ? <p className="col-span-2 text-muted-foreground">{t("originalStays")}</p> : null}

        <div className="col-span-2" aria-live="polite">
          {result && !done ? (
            <p role="alert" className="text-destructive">
              {result.message}
            </p>
          ) : null}
          {done && result ? (
            <div ref={outcomeRef} tabIndex={-1} className="flex flex-wrap items-center justify-end gap-x-1 focus:outline-none" data-testid="drive-save-outcome">
              {result.status === "waiting" ? (
                <>
                  <span className="font-medium text-amber-700 dark:text-amber-400">{t("waiting")}</span>
                  <Approve url={result.approveUrl} onOpened={() => setApproveOpened(true)} label={t("approve")} />
                  {approveOpened ? (
                    <>
                      <span aria-hidden>·</span>
                      <button type="button" className={LINK} onClick={() => void save()}>
                        {t("tryAgain")}
                      </button>
                    </>
                  ) : null}
                  {result.message ? <span className="basis-full text-right text-muted-foreground">{result.message}</span> : null}
                </>
              ) : (
                <>
                  <Check className="h-3.5 w-3.5 text-emerald-600" aria-hidden />
                  <span className="font-medium text-emerald-700 dark:text-emerald-400">
                    {result.status === "updated" ? t("updated") : t("saved")}
                  </span>
                  {savedUrl ? (
                    <>
                      <span aria-hidden>·</span>
                      <a href={savedUrl} target="_blank" rel="noopener noreferrer" className={LINK}>
                        {t("openInDrive")}
                      </a>
                    </>
                  ) : null}
                </>
              )}
            </div>
          ) : null}
        </div>

        <div className="col-span-2 flex justify-end gap-2">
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
                type="submit"
                size="sm"
                variant="primary"
                className="h-7 px-2"
                disabled={d ? !d.saveable : false}
                pending={pending}
                pendingLabel={t("saving")}
              >
                {t("save")}
              </Button>
            </>
          )}
        </div>
      </form>
    </section>
  );
}

/**
 * Under the title of a document saved to Drive: where it went, and when the
 * document has changed here since, the next save (an update of the same file,
 * or a new copy for a Google Doc / Sheet / Slides, which Google can't update).
 */
export function DriveSavedLine({ doc, onChanged }: { doc: DocumentDetail; onChanged?: () => void }) {
  const t = useT("DriveSavedLine");
  const fmt = useFormat();
  const save = doc.driveSave;
  const [moving, setMoving] = useState(false);
  const [pending, setPending] = useState(false);
  const [result, setResult] = useState<DriveSaveResult | null>(null);
  const [approveOpened, setApproveOpened] = useState(false);
  const moveRef = useRef<HTMLButtonElement>(null);
  const outcomeRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (result) outcomeRef.current?.focus();
  }, [result]);

  if (!save) return null;
  const kind = savedKind(save.as, doc.sourceFormat);
  const viewUrl = safeDriveUrl(save.viewUrl);
  const changed = changedSinceSaved(save, doc.currentVersion);
  const google = save.as === "google";

  async function next() {
    setPending(true);
    setResult(null);
    setApproveOpened(false);
    const r = await saveToDrive(doc.id, google ? { newCopy: true } : {});
    setPending(false);
    setResult(r);
    if (r.status === "saved" || r.status === "updated") {
      notifyDocumentsChanged();
      onChanged?.();
    }
  }

  let outcome: ReactNode = null;
  if (result) {
    const resultUrl = safeDriveUrl(result.viewUrl ?? result.driveSave?.viewUrl) ?? viewUrl;
    outcome =
      result.status === "saved" || result.status === "updated" ? (
        <p className={`${NOTE} flex flex-wrap items-center gap-x-1 border-emerald-500/40 bg-emerald-500/10 text-emerald-900 dark:text-emerald-200`}>
          <Check className="h-3.5 w-3.5" aria-hidden />
          {result.status === "updated" ? t("updated") : t("savedCopy")}
          {resultUrl ? (
            <>
              <span aria-hidden>·</span>
              <a href={resultUrl} target="_blank" rel="noopener noreferrer" className={LINK}>
                {t("openInDrive")}
              </a>
            </>
          ) : null}
        </p>
      ) : result.status === "waiting" ? (
        <p className={`${AMBER} flex flex-wrap items-center gap-x-1`}>
          <span className="font-medium">{t("waiting")}</span>
          <Approve url={result.approveUrl} onOpened={() => setApproveOpened(true)} label={t("approve")} />
          {approveOpened ? (
            <>
              <span aria-hidden>·</span>
              <button type="button" className={LINK} onClick={() => void next()}>
                {t("tryAgain")}
              </button>
            </>
          ) : null}
        </p>
      ) : (
        <p role="alert" className={`${NOTE} border-destructive/40 text-destructive`}>
          {result.message}{" "}
          {result.status === "failed" ? (
            <button type="button" className={LINK} onClick={() => void next()}>
              {t("tryAgain")}
            </button>
          ) : null}
        </p>
      );
  }

  return (
    <div data-testid="drive-saved">
      <p className="flex flex-wrap items-center gap-x-1 px-3 pb-1.5 text-[11px] text-muted-foreground">
        <DriveMark className="mr-0.5 h-3 w-3" />
        <span>{t("savedAs", { kind })}</span>
        {save.savedAt ? (
          <>
            <span aria-hidden>·</span>
            <span>{fmt.relative(save.savedAt)}</span>
          </>
        ) : null}
        {viewUrl ? (
          <>
            <span aria-hidden>·</span>
            <a href={viewUrl} target="_blank" rel="noopener noreferrer" className={LINK}>
              {t("openInDrive")}
            </a>
          </>
        ) : null}
        <span aria-hidden>·</span>
        <button ref={moveRef} type="button" className={LINK} aria-expanded={moving} onClick={() => setMoving((v) => !v)}>
          {t("moveInDrive")}
        </button>
      </p>
      {moving ? (
        <DriveMovePicker
          docId={doc.id}
          title={save.title || doc.originalFilename}
          className="mx-3 mb-2 max-w-sm"
          onClose={() => {
            setMoving(false);
            moveRef.current?.focus();
          }}
        />
      ) : null}
      {changed && !result ? (
        <div className={`${AMBER} flex flex-wrap items-center justify-between gap-2`}>
          <span>
            {t("changed")}
            {google ? <> {t("googleCantUpdate", { kind })}</> : null}
          </span>
          <Button
            size="sm"
            variant="secondary"
            className="h-7 px-2"
            pending={pending}
            pendingLabel={google ? t("savingCopy") : t("updating")}
            onClick={() => void next()}
          >
            <span aria-hidden>⇪</span>
            {google ? t("newCopy") : t("update")}
          </Button>
        </div>
      ) : null}
      <div ref={outcomeRef} tabIndex={-1} aria-live="polite" className="focus:outline-none">
        {outcome}
      </div>
    </div>
  );
}
