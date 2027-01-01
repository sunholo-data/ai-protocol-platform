"use client";

// A saved document's Drive file, from the sidebar (google-drive-import.md,
// decision 8): its lines in the document's ··· menu, what binning it did, and
// the question after a drop into the Google Drive mirror.

import { useState } from "react";
import * as DropdownMenu from "@radix-ui/react-dropdown-menu";
import { Check } from "lucide-react";
import { useT } from "@/i18n";
import { Button } from "@/components/ui/button";
import { notifyDocumentsChanged } from "@/lib/documentEvents";
import { safeDriveUrl } from "@/lib/driveCopy";
import { moveInDrive, type DriveFolderChoice, type DriveSaveLink, type DriveSaveResult } from "@/lib/driveSave";
import { driveFolderName } from "@/components/document/DriveMovePicker";
import { MENU_ITEM_CLASS, type DriveRenameOutcome } from "./folderActions";

const LINK = "rounded font-medium underline underline-offset-2 hover:text-foreground focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring";

/** The ··· menu's Drive section for a document saved to Drive. */
export function DriveSaveMenuItems({
  save,
  onMoveInDrive,
  onTrash,
}: {
  save: DriveSaveLink;
  onMoveInDrive: () => void;
  onTrash: () => void;
}) {
  const t = useT("DriveSaveMenu");
  const viewUrl = safeDriveUrl(save.viewUrl);
  return (
    <>
      <DropdownMenu.Label className="max-w-[16rem] truncate px-2 py-1 text-[11px] text-muted-foreground" title={save.title}>
        {t("savedTo", { where: save.title || "Google Drive" })}
      </DropdownMenu.Label>
      <DropdownMenu.Item className={MENU_ITEM_CLASS} onSelect={onMoveInDrive}>
        {t("moveInDrive")}
      </DropdownMenu.Item>
      {viewUrl ? (
        <DropdownMenu.Item className={MENU_ITEM_CLASS} asChild>
          <a href={viewUrl} target="_blank" rel="noopener noreferrer" className="justify-between gap-2">
            {t("openInDrive")}
            <span aria-hidden>↗</span>
          </a>
        </DropdownMenu.Item>
      ) : null}
      <DropdownMenu.Item className={`${MENU_ITEM_CLASS} text-destructive`} onSelect={onTrash}>
        {t("trash")}
      </DropdownMenu.Item>
      <DropdownMenu.Separator className="my-1 h-px bg-border" />
    </>
  );
}

export type TrashState = { pending: true } | { result: DriveSaveResult; approveOpened: boolean };

/** What "Move the Drive file to the bin" did: usually Google asks first. */
/** What renaming a saved document did to its Drive file (google-drive-import.md, decision 8). */
export function DriveRenameFeedback({
  state,
  retrying,
  onRetry,
  onApproveOpened,
  onDismiss,
}: {
  state: DriveRenameOutcome & { approveOpened: boolean };
  retrying: boolean;
  onRetry: () => void;
  onApproveOpened: () => void;
  onDismiss: () => void;
}) {
  const t = useT("DriveSaveMenu");
  const approve = state.status === "waiting" ? safeDriveUrl(state.approveUrl) : undefined;
  const fallback = state.status === "renamed" ? t("renamedInDrive") : t("renameFailed");
  return (
    <div
      role={state.status === "renamed" ? "status" : "alert"}
      className={`flex items-start gap-2 px-2 pb-1 text-[11px] leading-tight ${
        state.status === "renamed" ? "text-muted-foreground" : "text-amber-700 dark:text-amber-400"
      }`}
      data-testid="drive-rename-feedback"
    >
      <span className="flex flex-1 flex-wrap items-center gap-x-1">
        {state.status === "renamed" ? <span aria-hidden>✓</span> : null}
        <span>{state.message || fallback}</span>
        {approve ? (
          <a href={approve} target="_blank" rel="noopener noreferrer" onClick={onApproveOpened} className={LINK}>
            {t("approve")}
          </a>
        ) : null}
        {state.status === "failed" || (state.status === "waiting" && state.approveOpened) ? (
          <Button
            variant="link"
            size="sm"
            onClick={onRetry}
            pending={retrying}
            pendingLabel={t("retrying")}
            className="h-auto px-0 text-[11px] font-medium text-inherit underline"
          >
            {t("tryAgain")}
          </Button>
        ) : null}
      </span>
      {!retrying && (
        <button
          type="button"
          aria-label={t("dismiss")}
          onClick={onDismiss}
          className="shrink-0 rounded hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
        >
          ×
        </button>
      )}
    </div>
  );
}

export function DriveTrashFeedback({
  state,
  onRetry,
  onApproveOpened,
  onDismiss,
}: {
  state: TrashState;
  onRetry: () => void;
  onApproveOpened: () => void;
  onDismiss: () => void;
}) {
  const t = useT("DriveSaveMenu");
  if ("pending" in state) {
    return (
      <p role="status" className="px-2 pb-1 text-[11px] leading-tight text-muted-foreground">
        {t("trashing")}
      </p>
    );
  }
  const { result, approveOpened } = state;
  const approve = safeDriveUrl(result.approveUrl);
  const tone =
    result.status === "trashed" ? "text-muted-foreground" : result.status === "waiting" ? "text-amber-700 dark:text-amber-400" : "text-destructive";
  return (
    <div
      role={result.status === "refused" || result.status === "failed" ? "alert" : "status"}
      className={`flex items-start gap-2 px-2 pb-1 text-[11px] leading-tight ${tone}`}
      data-testid="drive-trash-feedback"
    >
      <span className="flex flex-1 flex-wrap items-center gap-x-1">
        {result.status === "waiting" ? (
          <>
            <span className="font-medium">{t("waiting")}</span>
            {approve ? (
              <>
                <span aria-hidden>·</span>
                <a href={approve} target="_blank" rel="noopener noreferrer" className={LINK} onClick={onApproveOpened}>
                  {t("approve")}
                </a>
              </>
            ) : null}
            {approveOpened ? (
              <>
                <span aria-hidden>·</span>
                <button type="button" className={LINK} onClick={onRetry}>
                  {t("tryAgain")}
                </button>
              </>
            ) : null}
          </>
        ) : (
          <>
            <span>{result.message}</span>
            {result.status === "failed" ? (
              <button type="button" className={LINK} onClick={onRetry}>
                {t("tryAgain")}
              </button>
            ) : null}
          </>
        )}
      </span>
      <button type="button" aria-label={t("dismiss")} onClick={onDismiss} className="shrink-0 rounded hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring">
        ×
      </button>
    </div>
  );
}

/**
 * After a drop into a folder under "Google Drive/…": the document moved here;
 * should its saved Drive file move to the matching Drive folder too?
 */
export function DriveDropQuestion({
  docId,
  target,
  viewUrl,
  onDone,
}: {
  docId: string;
  target: DriveFolderChoice;
  viewUrl?: string;
  onDone: () => void;
}) {
  const t = useT("DriveSaveMenu");
  const tm = useT("DriveMovePicker");
  const where = driveFolderName(target);
  const [pending, setPending] = useState(false);
  const [result, setResult] = useState<DriveSaveResult | null>(null);
  const [approveOpened, setApproveOpened] = useState(false);

  async function move() {
    setPending(true);
    setResult(null);
    setApproveOpened(false);
    const r = await moveInDrive(docId, target.id);
    setPending(false);
    setResult(r);
    if (r.status === "moved") notifyDocumentsChanged();
  }

  const open = safeDriveUrl(result?.driveSave?.viewUrl) ?? safeDriveUrl(viewUrl);
  return (
    <div className="mx-2 mb-1 rounded-md border border-border bg-background px-2 py-1.5 text-[11px]" data-testid="drive-drop-question">
      <div aria-live="polite">
        {result?.status === "moved" ? (
          <p className="flex flex-wrap items-center gap-x-1">
            <Check className="h-3 w-3 text-emerald-600" aria-hidden />
            <span>{tm("moved", { where })}</span>
            {open ? (
              <>
                <span aria-hidden>·</span>
                <a href={open} target="_blank" rel="noopener noreferrer" className={LINK}>
                  {tm("open")}
                </a>
              </>
            ) : null}
          </p>
        ) : result?.status === "waiting" ? (
          <p className="flex flex-wrap items-center gap-x-1 text-amber-700 dark:text-amber-400">
            <span className="font-medium">{t("waiting")}</span>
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
        ) : (
          <>
            <p>{t("dropAsk", { where })}</p>
            {result ? (
              <p role="alert" className="mt-0.5 text-destructive">
                {result.message}
              </p>
            ) : null}
          </>
        )}
      </div>
      <div className="mt-1 flex flex-wrap justify-end gap-1.5">
        {result?.status === "moved" || result?.status === "waiting" ? (
          <Button size="sm" variant="ghost" className="h-6 px-2 text-[11px]" onClick={onDone}>
            {t("dismiss")}
          </Button>
        ) : (
          <>
            <Button size="sm" variant="secondary" className="h-6 px-2 text-[11px]" onClick={onDone} disabled={pending}>
              {t("dropNo")}
            </Button>
            <Button
              size="sm"
              variant="primary"
              className="h-6 px-2 text-[11px]"
              pending={pending}
              pendingLabel={tm("moving")}
              onClick={() => void move()}
            >
              {t("dropYes")}
            </Button>
          </>
        )}
      </div>
    </div>
  );
}

/** The Drive folder a library folder under "Google Drive/…" mirrors, among the save folders; null when none. */
export function mirroredDriveFolder(folderName: string, folders: DriveFolderChoice[]): DriveFolderChoice | null {
  const parts = folderName
    .split("/")
    .map((p) => p.trim())
    .filter(Boolean);
  if (!parts.length || parts[0].toLocaleLowerCase() !== "google drive") return null;
  const want = parts.slice(1).map((p) => p.toLocaleLowerCase());
  return (
    folders.find(
      (f) => f.path.length === want.length && f.path.every((p, i) => p.toLocaleLowerCase() === want[i]),
    ) ?? null
  );
}
