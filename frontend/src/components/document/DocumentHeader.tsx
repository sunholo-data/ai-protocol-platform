"use client";

import { useRef, useState } from "react";
import type { DocumentDetail } from "@/hooks/useDocument";
import { DocumentDownloadButton } from "./DocumentDownloadButton";
import { DocumentFormatting } from "./DocumentFormatting";
import { DocumentVersions } from "./DocumentVersions";
import { DriveSourceLine } from "./DriveSourceLine";
import { DriveSavePanel, DriveSavedLine, DriveSaveToolbarButton, canSaveToDrive } from "./DriveSave";
import { useDriveSaveGrant } from "@/lib/driveSave";
import type { DocumentActivitySink } from "@/lib/documentActivity";

// v6.34.0 DOC-WORKBENCH. Revised 2026-09-01 after first use on test: the
// controls were bare glyphs (↓ ¶ ⟲) and nobody could tell what they did. They
// now carry their own labels, and the panels they open are toggles you can see
// the state of. An icon is a reminder of a thing you already know, not a way to
// learn it.

const FORMAT_COLORS: Record<string, string> = {
  pdf: "bg-red-100 text-red-700",
  docx: "bg-blue-100 text-blue-700",
  pptx: "bg-orange-100 text-orange-700",
  xlsx: "bg-green-100 text-green-700",
  csv: "bg-green-100 text-green-700",
  md: "bg-purple-100 text-purple-700",
  txt: "bg-muted text-muted-foreground",
};

interface DocumentHeaderProps {
  doc: DocumentDetail;
  /** Re-read the document after an edit — the live listener is best-effort. */
  onChanged?: () => void;
  /** Document actions report into the Activity feed. */
  activitySink?: DocumentActivitySink;
}

function ToolbarButton({
  label,
  hint,
  icon,
  active,
  onClick,
}: {
  label: string;
  hint: string;
  icon: string;
  active: boolean;
  onClick: () => void;
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      aria-expanded={active}
      title={hint}
      className={`flex shrink-0 items-center gap-1 rounded border px-2 py-1 text-xs transition-colors ${
        active
          ? "border-foreground/20 bg-accent text-foreground"
          : "border-transparent text-muted-foreground hover:bg-accent hover:text-foreground"
      }`}
    >
      <span aria-hidden="true">{icon}</span>
      <span>{label}</span>
    </button>
  );
}

export function DocumentHeader({ doc, onChanged, activitySink }: DocumentHeaderProps) {
  const [panel, setPanel] = useState<"formatting" | "versions" | "drive" | null>(null);
  const toggle = (next: "formatting" | "versions" | "drive") => setPanel((p) => (p === next ? null : next));
  // Save to Drive opens from its toolbar button or from an edited copy's note;
  // focus goes to the name field, and back to the button when it closes.
  const driveButtonRef = useRef<HTMLButtonElement>(null);
  const driveGrant = useDriveSaveGrant();
  const canOpenDriveSave = (driveGrant === "granted" || driveGrant === "unknown") && canSaveToDrive(doc);
  const [driveFocusTick, setDriveFocusTick] = useState(0);
  const openDriveSave = () => {
    setPanel("drive");
    setDriveFocusTick((n) => n + 1);
  };
  const closeDriveSave = () => {
    setPanel(null);
    driveButtonRef.current?.focus();
  };

  const fmtColor = FORMAT_COLORS[doc.sourceFormat.toLowerCase()] ?? "bg-muted text-muted-foreground";

  return (
    <div className="border-b">
      <div className="flex items-center gap-2 px-3 py-2">
        <span className="min-w-0 flex-1 truncate text-sm font-medium" title={doc.originalFilename}>
          {doc.originalFilename}
        </span>
        {doc.sourceFormat && (
          <span className={`shrink-0 rounded px-1.5 py-0.5 text-[11px] font-medium uppercase ${fmtColor}`}>
            {doc.sourceFormat}
          </span>
        )}
      </div>
      {/* A copy of a Google Drive file: where it came from, and whether Drive has a newer version. */}
      <DriveSourceLine
        key={doc.id}
        doc={doc}
        onChanged={onChanged}
        onShowHistory={() => setPanel("versions")}
        onSaveToDrive={canOpenDriveSave ? openDriveSave : undefined}
      />
      {/* Saved to Drive: where it went, and the next save once it has changed here. */}
      <DriveSavedLine key={`saved-${doc.id}`} doc={doc} onChanged={onChanged} />

      <div className="flex flex-wrap items-center gap-1 px-2 pb-2">
        <ToolbarButton
          label="Formatting"
          hint="Restyle this document from a template, or upload a new one"
          icon="🎨"
          active={panel === "formatting"}
          onClick={() => toggle("formatting")}
        />
        <ToolbarButton
          label="History"
          hint="Earlier versions of this document"
          icon="🕘"
          active={panel === "versions"}
          onClick={() => toggle("versions")}
        />
        <DocumentDownloadButton
          docId={doc.id}
          filename={doc.originalFilename}
          className="flex shrink-0 items-center gap-1 rounded border border-transparent px-2 py-1 text-xs text-muted-foreground hover:bg-accent hover:text-foreground disabled:opacity-50"
        />
        <DriveSaveToolbarButton
          ref={driveButtonRef}
          doc={doc}
          active={panel === "drive"}
          onToggle={() => (panel === "drive" ? closeDriveSave() : openDriveSave())}
          className={`flex shrink-0 items-center gap-1 rounded border px-2 py-1 text-xs transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring ${
            panel === "drive"
              ? "border-foreground/20 bg-accent text-foreground"
              : "border-transparent text-muted-foreground hover:bg-accent hover:text-foreground"
          }`}
        />
        <span className="ml-auto hidden text-[11px] text-muted-foreground sm:block">
          Select any text to edit it
        </span>
      </div>

      {panel === "formatting" && (
        <DocumentFormatting
          docId={doc.id}
          currentTemplate={doc.template}
          onRevised={onChanged}
          activitySink={activitySink}
        />
      )}
      {panel === "drive" && (
        <DriveSavePanel key={doc.id} doc={doc} focusTick={driveFocusTick} onClose={closeDriveSave} onSaved={onChanged} />
      )}
      {panel === "versions" && (
        <DocumentVersions docId={doc.id} filename={doc.originalFilename} onRestored={onChanged} activitySink={activitySink} />
      )}
    </div>
  );
}
