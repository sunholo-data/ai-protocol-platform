"use client";

import type { useMoveDocument } from "./folderActions";

type MoveState = ReturnType<typeof useMoveDocument>;

/** Pending / error line for a document move (the replace confirm is a dialog). */
export function MoveFeedback({ state }: { state: MoveState }) {
  const { pending, error, dismissError } = state;
  if (pending) {
    return (
      <p role="status" className="px-2 pb-1 text-[11px] text-muted-foreground leading-tight">
        Moving…
      </p>
    );
  }
  if (error) {
    return (
      <div role="alert" className="flex items-start gap-2 px-2 pb-1 text-[11px] leading-tight text-destructive">
        <span className="flex-1">{error}</span>
        <button
          type="button"
          aria-label="Dismiss"
          onClick={(e) => { e.stopPropagation(); dismissError(); }}
          className="shrink-0 hover:underline"
        >
          ×
        </button>
      </div>
    );
  }
  return null;
}
