"use client";

// One human-approval request: the server-written review and the decision
// buttons. Used by the chat's approval dialog (ApprovalTray) and by the
// /approve/<id> page. It sends back the digest of exactly what it showed
// (docs/design/v6.41.0/human-approvals.md); the server checks it, the owner,
// expiry and the fresh-sign-in rule. Every state renders something.

import { useCallback, useEffect, useState } from "react";
import { CheckCircle2, ShieldAlert } from "lucide-react";
import { useAuth } from "@/contexts/AuthContext";
import { fetchWithAuth } from "@/lib/apiClient";
import { ChatMarkdown } from "@/components/chat/ChatMarkdown";
import { Button } from "@/components/ui/button";
import { useT } from "@/i18n";

export type ApprovalOption = { key: string; label: string };

export type Approval = {
  id: string;
  title: string;
  review: string;
  risk: "routine" | "high";
  digest: string;
  expires_at: number;
  state: string;
  session_id?: string;
  options?: ApprovalOption[];
};

export type ApprovalOutcome = {
  id: string;
  title: string;
  decision: "approve" | "cancel";
  /** The provider's receipt state: completed, cancelled, failed, needs_approval… */
  state: string;
  message: string;
};

type Decision = "approve" | "cancel";

// Reviews are server-written text; they carry no document citations.
const noCitations = () => {};

export function approvalPath(id: string): string {
  return `/api/proxy/api/approvals/${encodeURIComponent(id)}`;
}

export function ApprovalReview({
  id,
  onDone,
  headingLevel = "h2",
}: {
  id: string;
  onDone?: (outcome: ApprovalOutcome) => void;
  headingLevel?: "h1" | "h2";
}) {
  const t = useT("ApprovalReview");
  const { signIn } = useAuth();
  const path = approvalPath(id);
  const [approval, setApproval] = useState<Approval | null>(null);
  const [missing, setMissing] = useState(false);
  const [receipt, setReceipt] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [needsSignIn, setNeedsSignIn] = useState(false);
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => {
    try {
      const r = await fetchWithAuth(path);
      if (r.status === 404) return setMissing(true);
      if (!r.ok) throw new Error(String(r.status));
      setApproval(await r.json());
    } catch {
      setError(t("loadFailed"));
    }
  }, [path, t]);

  useEffect(() => {
    setApproval(null);
    setMissing(false);
    setReceipt(null);
    setError(null);
    void load();
  }, [load]);

  const decide = async (decision: Decision, option?: string) => {
    if (!approval) return;
    setBusy(true);
    setError(null);
    setNeedsSignIn(false);
    try {
      const r = await fetchWithAuth(`${path}/decision`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ decision, digest: approval.digest, ...(option ? { option } : {}) }),
      });
      const body = await r.json().catch(() => ({}));
      const detail = typeof body.detail === "string" ? body.detail : "";
      if (r.ok) {
        const message = body.message || (decision === "approve" ? t("approved") : t("declined"));
        setReceipt(message);
        onDone?.({ id: approval.id, title: approval.title, decision, state: String(body.state ?? ""), message });
      } else if (r.status === 409) {
        setError(t("changed"));
        await load();
      } else if (r.status === 403 && /sign-in|sign in/i.test(detail)) {
        setNeedsSignIn(true);
        setError(detail);
      } else {
        setError(detail || t("decideFailed"));
      }
    } catch {
      setError(t("decideFailed"));
    } finally {
      setBusy(false);
    }
  };

  const signInAndApprove = async () => {
    await signIn();
    await decide("approve");
  };

  if (missing) return <p className="text-sm">{t("missing")}</p>;
  if (!approval) {
    return error ? <Alert>{error}</Alert> : <p className="text-sm text-muted-foreground">{t("loading")}</p>;
  }

  const pending = approval.state === "pending" && !receipt;
  const Heading = headingLevel;
  return (
    <div className="space-y-4" data-testid="approval-review-panel">
      <div className="space-y-1.5">
        <p className="font-mono text-[11px] uppercase tracking-[0.18em] text-muted-foreground">{t("eyebrow")}</p>
        <Heading className={headingLevel === "h1" ? "text-2xl font-semibold" : "text-lg font-semibold"}>
          {approval.title}
        </Heading>
        {approval.risk === "high" ? (
          <p className="flex items-center gap-1.5 text-sm text-amber-700 dark:text-amber-400">
            <ShieldAlert className="h-4 w-4 shrink-0" aria-hidden />
            {t("highRisk")}
          </p>
        ) : null}
      </div>
      <div
        data-testid="approval-review"
        className="max-h-[45vh] overflow-y-auto rounded-md border border-border bg-muted/40 px-4 py-3 text-sm"
      >
        <ChatMarkdown content={approval.review} navigateToBlock={noCitations} />
      </div>
      <p className="font-mono text-[11px] text-muted-foreground">
        {approval.id} · digest {approval.digest.slice(0, 12)}
      </p>
      {receipt ? (
        <p role="status" className="flex items-start gap-2 text-sm font-medium">
          <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0 text-emerald-600" aria-hidden />
          {receipt}
        </p>
      ) : null}
      {!pending && !receipt ? <p className="text-sm">{t("already", { state: approval.state })}</p> : null}
      {pending ? (
        <div className="flex flex-wrap gap-2">
          {needsSignIn ? (
            <Button variant="primary" onClick={() => void signInAndApprove()} pending={busy}>
              {t("signInAndApprove")}
            </Button>
          ) : (
            <Button variant="primary" onClick={() => void decide("approve")} pending={busy} pendingLabel={t("working")}>
              {t("approve")}
            </Button>
          )}
          {(approval.options ?? []).map((o) => (
            <Button key={o.key} variant="secondary" onClick={() => void decide("approve", o.key)} disabled={busy}>
              {o.label}
            </Button>
          ))}
          <Button variant="ghost" onClick={() => void decide("cancel")} disabled={busy}>
            {t("decline")}
          </Button>
        </div>
      ) : null}
      {error ? <Alert>{error}</Alert> : null}
    </div>
  );
}

function Alert({ children }: { children: React.ReactNode }) {
  return (
    <p role="alert" className="text-sm text-destructive">
      {children}
    </p>
  );
}
