"use client";

// Approvals waiting in this chat, just above the composer, decided in a dialog
// over the chat rather than on a separate page. Works for every approval kind
// the server lists (Google Workspace, timesheets, source deletes…).
//
// After a decision the dialog closes by itself and the chat carries on: the
// tray sends a short message ("I approved it: …") so the assistant picks up
// the result without anyone typing. Approve links the assistant writes into
// the chat open the same dialog (lib/approvalViewer).

import { useCallback, useEffect, useRef, useState } from "react";
import * as Dialog from "@radix-ui/react-dialog";
import { ShieldCheck, X } from "lucide-react";
import { fetchWithAuth } from "@/lib/apiClient";
import { registerApprovalOpener } from "@/lib/approvalViewer";
import { useT } from "@/i18n";
import { ApprovalReview, type Approval, type ApprovalOutcome } from "./ApprovalReview";

const POLL_MS = 15_000;
const CLOSE_AFTER_MS = 900;

export function ApprovalTray({
  sessionId,
  running,
  onSendMessage,
}: {
  sessionId: string | null;
  /** A reply is streaming: list again when it ends, and hold the follow-up until then. */
  running: boolean;
  onSendMessage: (text: string) => void;
}) {
  const t = useT("ApprovalTray");
  const [pending, setPending] = useState<Approval[]>([]);
  const [openId, setOpenId] = useState<string | null>(null);
  const queued = useRef<string | null>(null);
  const closeTimer = useRef<ReturnType<typeof setTimeout> | null>(null);

  const load = useCallback(async () => {
    if (!sessionId) return setPending([]);
    try {
      const r = await fetchWithAuth(`/api/proxy/api/approvals?session=${encodeURIComponent(sessionId)}`);
      if (!r.ok) return;
      const body = await r.json();
      setPending(Array.isArray(body.approvals) ? body.approvals : []);
    } catch {
      // Offline or signed out: keep what we showed; the next poll tries again.
    }
  }, [sessionId]);

  // List on open, whenever a reply finishes (a tool may have just asked), and
  // every few seconds while something waits (it may be decided elsewhere).
  useEffect(() => {
    if (!running) void load();
  }, [running, load]);
  useEffect(() => {
    if (pending.length === 0) return;
    const timer = setInterval(() => {
      if (document.visibilityState === "visible") void load();
    }, POLL_MS);
    return () => clearInterval(timer);
  }, [pending.length, load]);

  useEffect(() => registerApprovalOpener(setOpenId), []);
  useEffect(() => () => {
    if (closeTimer.current) clearTimeout(closeTimer.current);
  }, []);

  // The follow-up waits for the current reply to finish.
  useEffect(() => {
    if (!running && queued.current) {
      const text = queued.current;
      queued.current = null;
      onSendMessage(text);
    }
  }, [running, onSendMessage]);

  const handleDone = (outcome: ApprovalOutcome) => {
    setPending((list) => list.filter((a) => a.id !== outcome.id));
    let text: string | null = null;
    if (outcome.decision === "approve" && outcome.state === "completed") text = t("approvedMessage", { title: outcome.title });
    if (outcome.decision === "cancel" && outcome.state === "cancelled") text = t("declinedMessage", { title: outcome.title });
    if (text) {
      if (running) queued.current = text;
      else onSendMessage(text);
    }
    // Leave the receipt on screen for a moment, then get out of the way.
    if (outcome.state === "completed" || outcome.state === "cancelled") {
      closeTimer.current = setTimeout(() => setOpenId(null), CLOSE_AFTER_MS);
    }
    void load();
  };

  return (
    <>
      {pending.length > 0 ? (
        <div
          role="status"
          aria-live="polite"
          data-testid="approval-tray"
          className="mb-2 flex flex-wrap items-center gap-x-3 gap-y-1.5 rounded-[var(--radius)] border border-amber-500/40 bg-amber-500/10 px-3 py-2 text-sm"
        >
          <span className="flex items-center gap-1.5 font-medium">
            <ShieldCheck className="h-4 w-4 shrink-0 text-amber-600" aria-hidden />
            {t("waiting", { count: pending.length })}
          </span>
          {pending.slice(0, 3).map((a) => (
            <button
              key={a.id}
              type="button"
              onClick={() => setOpenId(a.id)}
              title={a.title}
              className="max-w-full truncate rounded-md border border-border bg-background px-2.5 py-1 text-left text-xs hover:bg-muted focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
            >
              <span className="font-medium">{t("review")}</span>
              <span className="text-muted-foreground">{" · "}{a.title}</span>
            </button>
          ))}
        </div>
      ) : null}
      <Dialog.Root open={openId !== null} onOpenChange={(open) => !open && setOpenId(null)}>
        <Dialog.Portal>
          <Dialog.Overlay className="fixed inset-0 z-[90] bg-black/40 motion-safe:data-[state=open]:animate-in motion-safe:data-[state=open]:fade-in-0" />
          <Dialog.Content className="fixed left-1/2 top-1/2 z-[91] max-h-[90vh] w-[calc(100vw-2rem)] max-w-lg -translate-x-1/2 -translate-y-1/2 overflow-y-auto rounded-md border bg-popover p-5 text-popover-foreground shadow-lg motion-safe:data-[state=open]:animate-in motion-safe:data-[state=open]:fade-in-0 motion-safe:data-[state=open]:zoom-in-95">
            <Dialog.Title className="sr-only">{t("dialogTitle")}</Dialog.Title>
            <Dialog.Description className="sr-only">{t("dialogDescription")}</Dialog.Description>
            <Dialog.Close
              aria-label={t("close")}
              className="absolute right-3 top-3 rounded-sm p-1 text-muted-foreground hover:bg-muted hover:text-foreground"
            >
              <X className="h-4 w-4" aria-hidden />
            </Dialog.Close>
            {openId ? <ApprovalReview id={openId} onDone={handleDone} /> : null}
          </Dialog.Content>
        </Dialog.Portal>
      </Dialog.Root>
    </>
  );
}
