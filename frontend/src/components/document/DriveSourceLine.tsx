"use client";

// A document that came from Google Drive says so under its title, and checks
// Drive for a newer version when it is opened (google-drive-import.md,
// "Freshness"; decision 6, "A copy you made stays yours"). The server checks
// at most every few minutes; the check's answer is kept here for as long, so
// a header that remounts (a re-parse, a refetch) shows it again instead of
// asking twice. A copy edited here ("Save to Drive", decision 4) no longer
// follows Drive: it says so, points to Save to Drive, and when the original has
// changed too, offers Drive's version.

import { useEffect, useRef, useState } from "react";
import { useFormat, useT } from "@/i18n";
import { Button } from "@/components/ui/button";
import { Spinner } from "@/components/ui/spinner";
import { DriveMark } from "@/components/workspace/google/DriveMark";
import { notifyDocumentsChanged } from "@/lib/documentEvents";
import { checkDrive, importFromDrive, safeDriveUrl, type DriveCheckResult, type DriveImportResult } from "@/lib/driveCopy";
import type { DocumentDetail } from "@/hooks/useDocument";

type CheckView =
  | { status: "idle" }
  | { status: "checking" }
  | { status: "skipped" }
  | { status: "unchanged"; at: number }
  | { status: "updated"; at: number }
  | { status: "failed"; at: number }
  | { status: "approval"; at: number }
  | { status: "kept"; at: number }
  | { status: "edited"; at: number; originalChanged: boolean };

/** How long a check's answer stands (the server's own interval). */
const ANSWER_MS = 5 * 60 * 1000;
/** How long a "Google wants your approval" answer stands (the server backs off a day). */
const APPROVAL_S = 24 * 60 * 60;

const answers = new Map<string, { view: CheckView; at: number }>();
const running = new Map<string, Promise<DriveCheckResult>>();

/** Tests: forget every answer. */
export function __resetDriveChecks(): void {
  answers.clear();
  running.clear();
}

function toView(r: DriveCheckResult): CheckView {
  const at = Date.now();
  switch (r.status) {
    case "skipped":
      return { status: "skipped" };
    case "imported":
    case "updated":
      return { status: "updated", at };
    case "kept":
      return { status: "kept", at };
    case "edited":
      return { status: "edited", at, originalChanged: !!r.originalChanged };
    case "waiting":
      return { status: "approval", at };
    case "unchanged":
      // A check that Google wanted an approval for leaves the copy unchanged.
      return r.needsApproval ? { status: "approval", at } : { status: "unchanged", at };
    default:
      return { status: "failed", at };
  }
}

const NOTE = "mx-3 mb-2 rounded-md border px-2.5 py-1.5 text-xs";
const AMBER = `${NOTE} border-amber-500/40 bg-amber-500/10 text-amber-900 dark:text-amber-200`;
const GREEN = `${NOTE} border-emerald-500/40 bg-emerald-500/10 text-emerald-900 dark:text-emerald-200`;
const LINK = "rounded underline underline-offset-2 hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring";

export function DriveSourceLine({
  doc,
  onChanged,
  onShowHistory,
  onSaveToDrive,
}: {
  doc: DocumentDetail;
  /** Re-read the document: Drive had a newer version and the copy was updated. */
  onChanged?: () => void;
  /** Open the document's version history, where the previous version is. */
  onShowHistory?: () => void;
  /** Open the toolbar's Save to Drive (an edited copy points there). */
  onSaveToDrive?: () => void;
}) {
  const t = useT("DriveSourceLine");
  const fmt = useFormat();
  const isDrive = doc.source === "drive";
  const keptOnRecord = doc.sourceState === "kept";
  const [check, setCheck] = useState<CheckView>(() => {
    const known = answers.get(doc.id);
    return known && Date.now() - known.at < ANSWER_MS ? known.view : { status: "idle" };
  });
  // "Use Drive's version" on an edited copy.
  const [driveVersion, setDriveVersion] = useState<{ pending: true } | { result: DriveImportResult; approveOpened: boolean } | null>(null);
  const notesRef = useRef<HTMLDivElement>(null);

  async function takeDriveVersion() {
    const fileId = doc.driveFileId || doc.sourceRef?.fileId;
    if (!fileId) return;
    setDriveVersion({ pending: true });
    const result = await importFromDrive(fileId, { useDriveVersion: true });
    if (result.status === "updated" || result.status === "imported" || result.status === "unchanged") {
      const view: CheckView = { status: "updated", at: Date.now() };
      answers.set(doc.id, { view, at: Date.now() });
      setCheck(view);
      setDriveVersion(null);
      notifyDocumentsChanged();
      onChanged?.();
      // The button gave way to the note that says it's done.
      requestAnimationFrame(() => notesRef.current?.focus());
      return;
    }
    setDriveVersion({ result, approveOpened: false });
  }

  useEffect(() => {
    if (!isDrive || keptOnRecord) return;
    const known = answers.get(doc.id);
    if (known && Date.now() - known.at < ANSWER_MS) {
      setCheck(known.view);
      return;
    }
    let live = true;
    setCheck({ status: "checking" });
    let pending = running.get(doc.id);
    const mine = !pending;
    if (!pending) {
      pending = checkDrive(doc.id).finally(() => running.delete(doc.id));
      running.set(doc.id, pending);
    }
    void pending.then((result) => {
      const view = toView(result);
      answers.set(doc.id, { view, at: Date.now() });
      // Only the check's starter reloads; a remounted header just shows the answer.
      if (mine && view.status === "updated") onChanged?.();
      if (live) setCheck(view);
    });
    return () => {
      live = false;
    };
    // Once per document opened; `onChanged` is the viewer's stable reload.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [doc.id, isDrive, keptOnRecord]);

  if (!isDrive) return null;
  const ref = doc.sourceRef;
  const kept = keptOnRecord || check.status === "kept";
  // Edited here, until "Use Drive's version" brings Drive's in.
  const edited = !kept && (doc.sourceState === "edited" || check.status === "edited") && check.status !== "updated";
  const copiedAt = doc.parsedAt ?? doc.updatedAt ?? (ref?.checkedAt ? ref.checkedAt * 1000 : null);
  const copyDate = copiedAt ? fmt.date(copiedAt, { day: "numeric", month: "short" }) : "";
  const viewUrl = safeDriveUrl(ref?.viewUrl);
  const justChecked = check.status === "unchanged" || check.status === "updated" ? check.at : null;
  const checkedAt = justChecked ?? (ref?.checkedAt ? ref.checkedAt * 1000 : null);
  const checkedWhen = checkedAt ? fmt.relative(checkedAt) : "";

  const nowS = Date.now() / 1000;
  const failedOnRecord = !!ref?.checkFailedAt && ref.checkFailedAt > (ref.checkedAt ?? 0);
  const approvalOnRecord =
    !!ref?.approvalAskedAt && nowS - ref.approvalAskedAt < APPROVAL_S && ref.approvalAskedAt >= (ref.checkedAt ?? 0);
  const settled = check.status === "unchanged" || check.status === "updated" || check.status === "checking";

  let note: React.ReactNode = null;
  if (kept) {
    note = <p className={AMBER}>{t("kept", { date: copyDate })}</p>;
  } else if (edited) {
    const original = ref?.originalModifiedTime ? Date.parse(ref.originalModifiedTime) : NaN;
    const editedAt = doc.driveEditedAt ? Date.parse(doc.driveEditedAt) : NaN;
    const originalChanged =
      (check.status === "edited" && check.originalChanged) || (!Number.isNaN(original) && (Number.isNaN(editedAt) || original > editedAt));
    const failure = driveVersion && "result" in driveVersion ? driveVersion : null;
    note = (
      <>
        <p className={AMBER}>
          {t.rich("edited", {
            save: (chunks) =>
              onSaveToDrive ? (
                <button type="button" onClick={onSaveToDrive} className={LINK}>
                  {chunks}
                </button>
              ) : (
                chunks
              ),
          })}
        </p>
        {originalChanged ? (
          <div className={`${AMBER} flex flex-wrap items-center justify-between gap-2`} data-testid="drive-original-changed">
            <span>
              {Number.isNaN(original)
                ? t("originalChangedNoTime")
                : t("originalChanged", {
                    when: fmt.dateTime(original, { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" }),
                  })}
            </span>
            {failure?.result.status === "waiting" ? (
              <span className="flex flex-wrap items-center gap-x-1">
                <span className="font-medium">{t("waiting")}</span>
                {safeDriveUrl(failure.result.approveUrl) ? (
                  <>
                    <span aria-hidden>·</span>
                    <a
                      href={safeDriveUrl(failure.result.approveUrl)}
                      target="_blank"
                      rel="noopener noreferrer"
                      className={LINK}
                      onClick={() => setDriveVersion({ ...failure, approveOpened: true })}
                    >
                      {t("approve")}
                    </a>
                  </>
                ) : null}
                {failure.approveOpened ? (
                  <>
                    <span aria-hidden>·</span>
                    <button type="button" className={LINK} onClick={() => void takeDriveVersion()}>
                      {t("tryAgain")}
                    </button>
                  </>
                ) : null}
              </span>
            ) : (
              <Button
                size="sm"
                variant="secondary"
                className="h-7 px-2"
                pending={!!driveVersion && "pending" in driveVersion}
                pendingLabel={t("usingDriveVersion")}
                onClick={() => void takeDriveVersion()}
              >
                {failure ? t("tryAgain") : t("useDriveVersion")}
              </Button>
            )}
            {failure && failure.result.status !== "waiting" ? (
              <p role="alert" className="basis-full text-destructive">
                {failure.result.message}
              </p>
            ) : null}
          </div>
        ) : null}
      </>
    );
  } else if (check.status === "updated") {
    const changed = ref?.modifiedTime
      ? fmt.dateTime(ref.modifiedTime, { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" })
      : fmt.relative(check.at);
    note = (
      <p className={GREEN}>
        {t.rich("updated", {
          when: changed,
          history: (chunks) =>
            onShowHistory ? (
              <button type="button" onClick={onShowHistory} className={LINK}>
                {chunks}
              </button>
            ) : (
              chunks
            ),
        })}
      </p>
    );
  } else if (check.status === "approval" || (!settled && approvalOnRecord)) {
    note = <p className={AMBER}>{t("approval")}</p>;
  } else if (check.status === "failed" || (!settled && failedOnRecord)) {
    note = <p className={AMBER}>{checkedWhen ? t("failed", { when: checkedWhen }) : t("failedNever")}</p>;
  }

  const parts: React.ReactNode[] = kept
    ? [t("copiedFrom"), t("noLongerInDrive"), ...(copyDate ? [t("yourCopyFrom", { date: copyDate })] : [])]
    : edited
      ? [
          t("from"),
          t("editedHere"),
          ...(viewUrl
            ? [
                <a key="o" href={viewUrl} target="_blank" rel="noopener noreferrer" className={LINK}>
                  {t("openOriginal")}
                </a>,
              ]
            : []),
        ]
      : [
        t("from"),
        check.status === "checking" ? (
          <span className="inline-flex items-center gap-1">
            <Spinner size="xs" />
            {t("checking")}
          </span>
        ) : checkedWhen ? (
          t("checked", { when: checkedWhen })
        ) : null,
        viewUrl ? (
          <a href={viewUrl} target="_blank" rel="noopener noreferrer" className={LINK}>
            {t("openInDrive")}
          </a>
        ) : null,
      ].filter((p) => p !== null);

  return (
    <div data-testid="drive-source">
      <p role="status" className="flex flex-wrap items-center gap-x-1 px-3 pb-1.5 text-[11px] text-muted-foreground">
        <DriveMark className="mr-0.5 h-3 w-3" />
        {parts.map((part, i) => (
          <span key={i} className="inline-flex items-center gap-x-1">
            {i > 0 ? <span aria-hidden>·</span> : null}
            {part}
          </span>
        ))}
      </p>
      <div ref={notesRef} tabIndex={-1} aria-live="polite" className="focus:outline-none">
        {note}
      </div>
    </div>
  );
}
