"use client";

// One human-approval request, decided outside the chat: the link an MCP client
// opens (URL elicitation), the CLI prints, or a notification carries. Inside a
// chat the same review opens as a dialog instead (components/approvals).
//
// The link itself grants nothing: you must be signed in, and the server
// answers 404 unless the request is yours. After a decision the page goes back
// to where the person came from (the chat) when it can.

import { useEffect, useState } from "react";
import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { useAuth } from "@/contexts/AuthContext";
import { SignInRequired } from "@/components/chat/SignInRequired";
import { PageLoading } from "@/components/ui/skeleton";
import { ApprovalReview, type ApprovalOutcome } from "@/components/approvals/ApprovalReview";
import { useT } from "@/i18n";

const RETURN_AFTER_MS = 1500;

function cameFromThisApp(): boolean {
  if (typeof window === "undefined" || window.history.length < 2 || !document.referrer) return false;
  try {
    return new URL(document.referrer).origin === window.location.origin;
  } catch {
    return false;
  }
}

export default function ApprovePage() {
  const t = useT("ApprovalReview");
  const { user, loading } = useAuth();
  const router = useRouter();
  const raw = useParams<{ id: string }>()?.id ?? "";
  const id = decodeURIComponent(raw);
  const [outcome, setOutcome] = useState<ApprovalOutcome | null>(null);
  const [returning, setReturning] = useState(false);

  useEffect(() => {
    if (!outcome || !["completed", "cancelled"].includes(outcome.state) || !cameFromThisApp()) return;
    setReturning(true);
    const timer = setTimeout(() => router.back(), RETURN_AFTER_MS);
    return () => clearTimeout(timer);
  }, [outcome, router]);

  if (loading) return <PageLoading />;
  if (!user) return <SignInRequired />;
  return (
    <main className="flex min-h-screen items-center justify-center px-6 py-10">
      <div className="w-full max-w-2xl space-y-4">
        <ApprovalReview id={id} onDone={setOutcome} headingLevel="h1" />
        {outcome ? (
          returning ? (
            <p className="text-sm text-muted-foreground">{t("returning")}</p>
          ) : (
            <Link href="/" className="text-sm text-primary underline underline-offset-2 hover:no-underline">
              {t("backToChat")}
            </Link>
          )
        ) : null}
      </div>
    </main>
  );
}
