"use client";

// Google Workspace quota, quietly, in the Activity tab's top line.
//
// Google gives the whole deployment a daily allowance per product (Drive,
// Calendar, Gmail, Sheets) plus per-minute limits. Most days this is a small
// "?" for admins only. When a product passes 80% of its day, or Google refuses
// calls, a chip appears for everyone, because it explains slow or failing
// Google tools. Backend: GET /api/integrations/google/usage (integrations/google_oauth/quota.py).

import { useEffect, useState } from "react";
import * as Popover from "@radix-ui/react-popover";
import { fetchWithAuth } from "@/lib/apiClient";
import { FLOATING_SURFACE } from "@/lib/surfaces";
import { useFormat, useT } from "@/i18n";

const URL = "/api/proxy/api/integrations/google/usage";
const REFRESH_MS = 5 * 60_000;

export type UsageLevel = "ok" | "close" | "minute" | "reached";

export interface UsageRow {
  key: string;
  label: string;
  used: number;
  limit: number;
  level: UsageLevel;
  limitKnown?: boolean;
  history?: { day: string; used: number }[];
  perMinute?: { name: string; perUser: number | null; perProject: number | null }[];
}

export interface GoogleUsageData {
  available: boolean;
  admin: boolean;
  reason?: string;
  project?: string;
  resetsAt?: string;
  products: UsageRow[];
}

/** The usage reading, refreshed every few minutes; null until loaded or when Google isn't set up. */
export function useGoogleUsage(): { data: GoogleUsageData | null; loadedAt: number } {
  const [state, setState] = useState<{ data: GoogleUsageData | null; loadedAt: number }>({ data: null, loadedAt: 0 });
  useEffect(() => {
    let alive = true;
    const load = async () => {
      try {
        const res = await fetchWithAuth(URL);
        if (!res.ok) return; // not configured / not signed in: show nothing
        const data = (await res.json()) as GoogleUsageData;
        if (alive) setState({ data, loadedAt: Date.now() });
      } catch {
        /* quota is advisory; a failed read shows nothing */
      }
    };
    void load();
    const timer = setInterval(load, REFRESH_MS);
    return () => {
      alive = false;
      clearInterval(timer);
    };
  }, []);
  return state;
}

const CHIP = {
  close: "bg-amber-100 text-amber-800 dark:bg-amber-500/20 dark:text-amber-300",
  minute: "bg-red-100 text-red-700 dark:bg-red-500/20 dark:text-red-300",
  reached: "bg-red-100 text-red-700 dark:bg-red-500/20 dark:text-red-300",
} as const;
const FILL = { ok: "bg-muted-foreground/50", close: "bg-amber-500", minute: "bg-red-600", reached: "bg-red-600" } as const;

export function GoogleUsage({ usage }: { usage?: { data: GoogleUsageData | null; loadedAt: number } }) {
  const own = useGoogleUsage();
  const { data, loadedAt } = usage ?? own;
  const t = useT("GoogleUsage");
  const fmt = useFormat();
  if (!data || data.reason === "no_google_products") return null;
  const resets = data.resetsAt ? fmt.time(data.resetsAt, { hour: "2-digit", minute: "2-digit" }) : "";
  const warnings = data.products.filter((p) => p.level !== "ok");
  if (!data.admin && !warnings.length) return null;

  const chips = warnings.map((p) => {
    const text =
      p.level === "close"
        ? t("close", { label: p.label, used: fmt.number(p.used), limit: fmt.number(p.limit), resets })
        : p.level === "minute"
          ? t("minute", { label: p.label })
          : t("reached", { label: p.label, resets });
    return { key: p.key, level: p.level as Exclude<UsageLevel, "ok">, text };
  });

  if (!data.admin) {
    return (
      <span className="flex flex-wrap items-center gap-1.5" role="status">
        {chips.map((c) => (
          <span key={c.key} className={`rounded-full px-2 py-0.5 text-[11px] font-semibold ${CHIP[c.level]}`}>
            {c.text}
          </span>
        ))}
      </span>
    );
  }

  return (
    <Popover.Root>
      <span className="flex flex-wrap items-center gap-1.5">
        {chips.map((c) => (
          <Popover.Trigger asChild key={c.key}>
            <button type="button" className={`rounded-full px-2 py-0.5 text-xs font-semibold ${CHIP[c.level]}`}>
              {c.text}
            </button>
          </Popover.Trigger>
        ))}
        <Popover.Trigger asChild>
          <button
            type="button"
            aria-label={t("open")}
            title={t("open")}
            className="grid h-[18px] w-[18px] place-items-center rounded-full border border-border bg-background text-xs font-semibold text-muted-foreground hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring data-[state=open]:border-foreground data-[state=open]:text-foreground"
          >
            ?
          </button>
        </Popover.Trigger>
      </span>
      <Popover.Portal>
        <Popover.Content align="end" sideOffset={6} className={`${FLOATING_SURFACE} w-80 p-3 text-xs`}>
          <UsageDetails data={data} loadedAt={loadedAt} resets={resets} />
        </Popover.Content>
      </Popover.Portal>
    </Popover.Root>
  );
}

function UsageDetails({ data, loadedAt, resets }: { data: GoogleUsageData; loadedAt: number; resets: string }) {
  const t = useT("GoogleUsage");
  const fmt = useFormat();
  if (!data.available) {
    return (
      <div data-testid="google-usage-details">
        <h3 className="text-[13px] font-semibold">{t("title")}</h3>
        <p className="mt-1 text-muted-foreground">
          {data.reason === "no_permission"
            ? t("noPermission", { project: data.project ?? "" })
            : t("unreadable")}
        </p>
      </div>
    );
  }
  const days = data.products[0]?.history?.map((h, i) => ({
    day: h.day,
    used: data.products.reduce((sum, p) => sum + (p.history?.[i]?.used ?? 0), 0),
  })) ?? [];
  const busiest = Math.max(0, ...days.map((d) => d.used));
  const perMinute = data.products
    .filter((p) => p.perMinute?.some((m) => m.perUser))
    .map((p) =>
      t("perMinuteLine", {
        label: p.label,
        limits: (p.perMinute ?? [])
          .filter((m) => m.perUser)
          .map((m) => `${m.name} ${fmt.number(m.perUser ?? 0)}`)
          .join(", "),
      }),
    );
  return (
    <div data-testid="google-usage-details">
      <h3 className="text-[13px] font-semibold">{t("title")}</h3>
      <p className="mb-2 text-muted-foreground">
        {t("subtitle", { resets, updated: fmt.relative(loadedAt, Date.now()) })}
      </p>
      <ul className="space-y-1.5">
        {data.products.map((p) => (
          <li key={p.key} className="grid grid-cols-[4.5rem_1fr_6.5rem] items-center gap-2">
            <span>{p.label}</span>
            <span className="h-1.5 overflow-hidden rounded bg-muted" aria-hidden>
              <span
                className={`block h-full rounded ${FILL[p.level]}`}
                style={{ width: `${Math.min(100, (p.used / Math.max(1, p.limit)) * 100)}%` }}
              />
            </span>
            <span className={`text-right tabular-nums ${p.level === "ok" ? "" : "font-semibold"}`}>
              {t("count", { used: fmt.number(p.used), limit: fmt.number(p.limit) })}
              {p.limitKnown === false ? "*" : ""}
            </span>
          </li>
        ))}
      </ul>
      {days.length ? (
        <div className="mt-3 grid grid-cols-[4.5rem_1fr_6.5rem] items-end gap-2 text-muted-foreground">
          <span>{t("week")}</span>
          <span className="flex h-4 items-end gap-0.5" aria-hidden>
            {days.map((d) => (
              <span
                key={d.day}
                title={`${d.day}: ${fmt.number(d.used)}`}
                className="block w-1.5 rounded-sm bg-muted-foreground/40"
                style={{ height: `${busiest ? Math.max(2, Math.round((d.used / busiest) * 16)) : 2}px` }}
              />
            ))}
          </span>
          <span className="text-right tabular-nums">{t("busiest", { count: busiest })}</span>
        </div>
      ) : null}
      <div className="mt-3 space-y-1 border-t border-border pt-2 leading-relaxed text-muted-foreground">
        {perMinute.length ? <p>{t("perMinuteIntro")}</p> : null}
        {perMinute.map((line) => (
          <p key={line}>{line}</p>
        ))}
        {data.products.some((p) => p.limitKnown === false) ? <p>{t("limitGuessed")}</p> : null}
        <p>{t("whenReached")}</p>
      </div>
    </div>
  );
}
