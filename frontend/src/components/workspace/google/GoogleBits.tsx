"use client";

// Small pieces the Google tabs share: faces, follow-up chips, a segmented switch.

import { useEffect, useRef, useState, type ReactNode } from "react";
import { CornerDownRight } from "lucide-react";
import { useT } from "@/i18n";
import { initials, personColour } from "./googleData";

export function Avatar({ label, size = 28, badge, title }: { label: string; size?: number; badge?: ReactNode; title?: string }) {
  return (
    <span
      title={title ?? label}
      aria-hidden={title === undefined ? true : undefined}
      className="relative inline-grid shrink-0 place-items-center rounded-full font-bold text-white"
      style={{ width: size, height: size, fontSize: Math.max(11, Math.round(size * 0.38)), background: personColour(label || "?") }}
    >
      {initials(label || "?")}
      {badge ? (
        <span className="absolute -bottom-1 -right-1 grid h-4 w-4 place-items-center rounded-full border border-border bg-background text-[11px] leading-none text-foreground">
          {badge}
        </span>
      ) : null}
    </span>
  );
}

export interface Ask {
  label: string;
  /** What is sent to the chat; the label when left out. */
  message?: string;
}

const SENT_MS = 2500;

/** Follow-up questions that go to the chat. Never silent: busy and sent both show. */
export function AskChips({ asks, onAsk, busy }: { asks: Ask[]; onAsk?: (text: string) => void; busy?: boolean }) {
  const t = useT("GoogleTabs");
  const [sent, setSent] = useState<string | null>(null);
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);
  useEffect(() => () => {
    if (timer.current) clearTimeout(timer.current);
  }, []);
  if (!asks.length || !onAsk) return null;
  return (
    <div className="mt-3 flex flex-wrap items-center gap-1.5">
      {asks.map((ask) => (
        <button
          key={ask.label}
          type="button"
          disabled={busy}
          title={busy ? t("waitForReply") : t("sendToChat")}
          onClick={() => {
            onAsk(ask.message ?? ask.label);
            setSent(ask.label);
            if (timer.current) clearTimeout(timer.current);
            timer.current = setTimeout(() => setSent(null), SENT_MS);
          }}
          className="inline-flex items-center gap-1 rounded-full border border-border bg-muted/60 px-2.5 py-1 text-xs text-foreground hover:bg-muted focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring disabled:cursor-not-allowed disabled:opacity-60"
        >
          <CornerDownRight className="h-3 w-3 text-muted-foreground" aria-hidden />
          {ask.label}
        </button>
      ))}
      <span role="status" aria-live="polite" className="text-xs text-muted-foreground">
        {busy ? t("waitForReply") : sent ? t("sent") : ""}
      </span>
    </div>
  );
}

export function Segmented<V extends string>({
  value,
  options,
  onChange,
  label,
}: {
  value: V;
  options: { value: V; label: string }[];
  onChange: (value: V) => void;
  label: string;
}) {
  return (
    <div role="group" aria-label={label} className="inline-flex overflow-hidden rounded-md border border-border text-xs">
      {options.map((o) => (
        <button
          key={o.value}
          type="button"
          aria-pressed={value === o.value}
          onClick={() => onChange(o.value)}
          className={`px-2.5 py-1 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring ${
            value === o.value ? "bg-foreground text-background" : "hover:bg-muted"
          }`}
        >
          {o.label}
        </button>
      ))}
    </div>
  );
}

export function Notice({ children }: { children: ReactNode }) {
  return (
    <div role="status" className="mb-3 rounded-md border border-emerald-500/40 bg-emerald-500/10 px-3 py-2 text-sm">
      {children}
    </div>
  );
}

export function ExternalLink({ href, children, className }: { href: string | undefined; children: ReactNode; className?: string }) {
  if (!href) return <>{children}</>;
  return (
    <a href={href} target="_blank" rel="noopener noreferrer" className={className ?? "underline underline-offset-2 hover:text-foreground"}>
      {children}
    </a>
  );
}
