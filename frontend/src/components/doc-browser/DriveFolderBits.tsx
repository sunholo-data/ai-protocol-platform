"use client";

// The sidebar's "Google Drive" folder (google-drive-import.md, "In the
// sidebar"): its Drive badge, the first row that goes to the Drive tab, and
// the marks on a Drive copy — updated since you last opened it, or a kept copy.

import { useEffect, useRef, useState } from "react";
import { Plus } from "lucide-react";
import { useT } from "@/i18n";
import { updatedSinceSeen, type DriveCopyFields } from "@/lib/driveCopy";
import { DriveMark } from "@/components/workspace/google/DriveMark";

/** The Drive mark on the top "Google Drive" folder. */
export function DriveFolderBadge() {
  const t = useT("DocListDrive");
  return (
    <span data-testid="folder-synced-badge" className="inline-flex">
      <DriveMark label={t("badge")} className="h-3 w-3" />
    </span>
  );
}

const SENT_MS = 2500;

/**
 * "+ Add from Google Drive": asks the assistant for the person's recent Drive
 * files, which opens the Drive tab, where each file has "Add to documents".
 */
export function AddFromDriveRow({ onAsk, busy }: { onAsk: (text: string) => void; busy?: boolean }) {
  const t = useT("DocListDrive");
  const [sent, setSent] = useState(false);
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);
  useEffect(() => () => {
    if (timer.current) clearTimeout(timer.current);
  }, []);
  return (
    <div className="flex flex-wrap items-center gap-x-2">
      <button
        type="button"
        disabled={busy}
        title={busy ? t("waitForReply") : undefined}
        onClick={() => {
          onAsk(t("addFromDriveMessage"));
          setSent(true);
          if (timer.current) clearTimeout(timer.current);
          timer.current = setTimeout(() => setSent(false), SENT_MS);
        }}
        className="flex min-w-0 items-center gap-1.5 rounded px-2 py-1 text-left text-xs text-primary hover:bg-accent focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring disabled:cursor-not-allowed disabled:opacity-60"
      >
        <Plus className="h-3.5 w-3.5 shrink-0" aria-hidden />
        <span className="truncate">{t("addFromDrive")}</span>
      </button>
      <span role="status" aria-live="polite" className="text-[11px] text-muted-foreground">
        {sent ? t("asked") : ""}
      </span>
    </div>
  );
}

/** A Drive copy's marks in its row: a blue dot when Drive brought a newer version in, or "kept copy" / "edited". */
export function DriveCopyMarks({ doc }: { doc: DriveCopyFields & { source?: string } }) {
  const t = useT("DocListDrive");
  if (doc.source !== "drive") return null;
  if (doc.sourceState === "kept" || doc.sourceState === "edited") {
    const [label, title] = doc.sourceState === "kept" ? [t("kept"), t("keptTitle")] : [t("edited"), t("editedTitle")];
    return (
      <span className="shrink-0 rounded bg-muted px-1 py-0.5 text-[11px] text-muted-foreground" title={title}>
        {label}
        <span className="sr-only">: {title}</span>
      </span>
    );
  }
  if (!updatedSinceSeen(doc)) return null;
  return (
    <span
      role="img"
      aria-label={t("updatedDot")}
      title={t("updatedDot")}
      className="h-2 w-2 shrink-0 rounded-full bg-blue-500"
      data-testid="drive-updated-dot"
    />
  );
}
