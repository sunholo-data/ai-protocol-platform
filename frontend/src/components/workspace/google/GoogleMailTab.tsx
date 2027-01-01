"use client";

// The Gmail workbench tab: threads as cards with a face, unread and
// attachments marked, beside the open thread as a conversation. Read-only:
// replies are drafted in the chat. Message text is untrusted mail, shown as
// plain text only.
//
// The list and the open thread scroll on their own and fill the tab, so the
// open email stays in view while the list scrolls; its subject and people stay
// pinned while a long thread scrolls. When the tab is too narrow for both,
// picking a thread shows it in the list's place, with "All mail" to go back to
// the same scroll position. Width is the tab's own (it lives in a resizable
// panel), measured; unknown width (first paint, tests) means two panes.

import { useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { ArrowLeft, Paperclip } from "lucide-react";
import { useFormat, useT } from "@/i18n";
import { AskChips, Avatar, ExternalLink, Segmented } from "./GoogleBits";
import { safeHref, type MailAddress, type MailData, type MailMessage, type MailThreadRow } from "./googleData";

type Filter = "all" | "unread" | "files";

const who = (a: MailAddress) => a.name || a.email;

/** Below this tab width the list and the thread take turns (20rem list + a readable thread). */
const TWO_PANES_PX = 720;

function useWidth(el: HTMLElement | null): number {
  const [width, setWidth] = useState(0);
  useLayoutEffect(() => {
    if (!el) return;
    setWidth(el.getBoundingClientRect().width);
    const observer = new ResizeObserver((entries) => {
      const rect = entries[0]?.contentRect;
      if (rect) setWidth(rect.width);
    });
    observer.observe(el);
    return () => observer.disconnect();
  }, [el]);
  return width;
}

export function GoogleMailTab({
  data,
  onAsk,
  busy,
  className,
}: {
  data: MailData;
  onAsk?: (text: string) => void;
  busy?: boolean;
  className?: string;
}) {
  const t = useT("GoogleMailTab");
  const fmt = useFormat();
  const [filter, setFilter] = useState<Filter>("all");
  const [picked, setPicked] = useState<string | null>(data.thread?.id ?? data.threads[0]?.id ?? null);
  // In a narrow tab: is the thread showing instead of the list?
  const [reading, setReading] = useState(Boolean(data.thread));
  const [root, setRoot] = useState<HTMLDivElement | null>(null);
  const width = useWidth(root);
  const narrow = width > 0 && width < TWO_PANES_PX;
  const listRef = useRef<HTMLUListElement>(null);
  const listScroll = useRef(0);
  const paneRef = useRef<HTMLDivElement>(null);
  // Where keyboard focus goes after a narrow-tab switch removed the focused button.
  const focusNext = useRef<"back" | "row" | null>(null);
  useEffect(() => {
    if (data.thread?.id) {
      setPicked(data.thread.id);
      setReading(true);
    }
  }, [data.thread?.id]);
  useEffect(() => {
    if (paneRef.current) paneRef.current.scrollTop = 0; // a new thread starts at its subject
  }, [picked]);
  useLayoutEffect(() => {
    if (!reading && listRef.current) listRef.current.scrollTop = listScroll.current;
    const next = focusNext.current;
    focusNext.current = null;
    if (next === "back") paneRef.current?.querySelector<HTMLElement>("[data-back-to-list]")?.focus();
    if (next === "row") listRef.current?.querySelector<HTMLElement>('[aria-current="true"]')?.focus();
  }, [reading, narrow]);

  const pick = (id: string) => {
    listScroll.current = listRef.current?.scrollTop ?? 0;
    if (narrow) focusNext.current = "back";
    setPicked(id);
    setReading(true);
  };
  const back = narrow
    ? () => {
        focusNext.current = "row";
        setReading(false);
      }
    : undefined;
  const showList = !narrow || !reading;
  const showPane = !narrow || reading;

  const rows = useMemo(
    () =>
      data.threads.filter((r) => (filter === "unread" ? r.unread : filter === "files" ? r.files.length > 0 : true)),
    [data.threads, filter],
  );
  const open = data.thread && data.thread.id === picked ? data.thread : null;
  const pickedRow = data.threads.find((r) => r.id === picked) ?? null;
  const when = (date: string) => fmt.relative(date, Date.now(), { maxDays: 6 });

  if (data.view === "labels") return <Labels data={data} className={className} />;
  if (data.view === "drafts") return <Drafts data={data} className={className} when={when} />;

  const heading = data.query ? t("about", { query: data.query }) : t("mail");
  const count = data.estimate && data.estimate > data.threads.length ? t("aboutCount", { count: data.estimate }) : t("count", { count: data.threads.length });

  return (
    <div ref={setRoot} className={`flex h-full min-h-0 flex-col p-4 ${className ?? ""}`}>
      <div className="mb-3 flex shrink-0 flex-wrap items-center gap-2">
        <h2 className="text-base font-semibold tracking-tight">{heading}</h2>
        {data.threads.length ? <span className="text-xs text-muted-foreground">{count}</span> : null}
        <span className="flex-1" />
        {data.threads.length ? (
          <Segmented
            label={t("filterLabel")}
            value={filter}
            onChange={setFilter}
            options={[
              { value: "all", label: t("all") },
              { value: "unread", label: t("unread") },
              { value: "files", label: t("withFiles") },
            ]}
          />
        ) : null}
      </div>
      {data.threads.length ? (
        <div className={`grid min-h-0 flex-1 grid-rows-[minmax(0,1fr)] gap-4 ${narrow ? "grid-cols-1" : "grid-cols-[20rem_minmax(0,1fr)]"}`}>
          {showList ? (
            <ul ref={listRef} className="min-h-0 space-y-2 overflow-y-auto pr-1" data-testid="mail-threads">
              {rows.map((row) => (
                <li key={row.id}>
                  <ThreadRow row={row} picked={row.id === picked} onPick={() => pick(row.id)} when={when} />
                </li>
              ))}
              {!rows.length ? <li className="text-sm text-muted-foreground">{t("noneMatch")}</li> : null}
            </ul>
          ) : null}
          {showPane ? (
            <div ref={paneRef} className="min-h-0 min-w-0 scroll-pt-28 overflow-y-auto rounded-lg border border-border" data-testid="mail-pane">
              {open ? (
                <Conversation thread={open} when={(d) => fmt.dateTime(d, { weekday: "short", day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" })} onAsk={onAsk} busy={busy} onBack={back} />
              ) : pickedRow ? (
                <div className="p-4">
                  {back ? <BackToList onBack={back} /> : null}
                  <h3 className="text-base font-semibold">{pickedRow.subject || t("noSubject")}</h3>
                  <p className="mt-1 text-xs text-muted-foreground">{pickedRow.people.join(", ")}</p>
                  <p className="mt-3 text-sm">{pickedRow.snippet}</p>
                  <p className="mt-3 text-xs">
                    <ExternalLink href={safeHref(pickedRow.url)}>{t("openInGmail")}</ExternalLink>
                  </p>
                  <AskChips
                    asks={[
                      { label: t("askOpenLabel"), message: t("askOpen", { subject: pickedRow.subject || t("noSubject"), from: who(pickedRow.from) }) },
                    ]}
                    onAsk={onAsk}
                    busy={busy}
                  />
                </div>
              ) : null}
            </div>
          ) : null}
        </div>
      ) : (
        <p className="text-sm text-muted-foreground">{t("empty")}</p>
      )}
    </div>
  );
}

function BackToList({ onBack }: { onBack: () => void }) {
  const t = useT("GoogleMailTab");
  return (
    <button
      type="button"
      onClick={onBack}
      data-back-to-list
      className="mb-1 inline-flex items-center gap-1 rounded text-xs text-muted-foreground hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
    >
      <ArrowLeft className="h-3.5 w-3.5" aria-hidden />
      {t("allMail")}
    </button>
  );
}

function ThreadRow({ row, picked, onPick, when }: { row: MailThreadRow; picked: boolean; onPick: () => void; when: (d: string) => string }) {
  const t = useT("GoogleMailTab");
  return (
    <button
      type="button"
      onClick={onPick}
      aria-current={picked ? "true" : undefined}
      className={`flex w-full gap-2.5 rounded-lg border bg-background p-2.5 text-left hover:bg-muted/50 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring ${picked ? "border-foreground" : "border-border"}`}
    >
      <span className="mt-3 h-1.5 w-1.5 shrink-0 rounded-full" style={{ background: row.unread ? "rgb(37 99 235)" : "transparent" }} aria-hidden />
      <Avatar label={who(row.from)} />
      <span className="min-w-0 flex-1 text-sm">
        <span className="flex items-baseline gap-1.5">
          <span className={`truncate ${row.unread ? "font-bold" : ""}`} title={who(row.from)}>
            {who(row.from)}
          </span>
          {row.count > 1 ? <span className="rounded-full bg-muted px-1.5 text-[11px] text-muted-foreground">{row.count}</span> : null}
          <span className="ml-auto shrink-0 text-[11px] text-muted-foreground">{when(row.date)}</span>
        </span>
        <span className={`block truncate ${row.unread ? "font-semibold" : ""}`} title={row.subject || t("noSubject")}>
          {row.subject || t("noSubject")}
        </span>
        <span className="block truncate text-xs text-muted-foreground">{row.snippet}</span>
        {row.files.length ? (
          <span className="mt-1 flex flex-wrap gap-1">
            {row.files.slice(0, 3).map((name) => (
              <span key={name} className="inline-flex max-w-full items-center gap-1 truncate rounded border border-border px-1.5 py-px text-[11px]">
                <Paperclip className="h-3 w-3 shrink-0" aria-hidden />
                {name}
              </span>
            ))}
          </span>
        ) : null}
        {row.unread ? <span className="sr-only">{t("unread")}</span> : null}
      </span>
    </button>
  );
}

function Conversation({
  thread,
  when,
  onAsk,
  busy,
  onBack,
}: {
  thread: NonNullable<MailData["thread"]>;
  when: (d: string) => string;
  onAsk?: (text: string) => void;
  busy?: boolean;
  onBack?: () => void;
}) {
  const t = useT("GoogleMailTab");
  const fmt = useFormat();
  const people = Array.from(new Map(thread.messages.flatMap((m) => [m.from, ...m.to]).map((a) => [a.email || a.name, a])).values()).slice(0, 6);
  const subject = thread.subject || t("noSubject");
  return (
    <div data-testid="mail-conversation">
      <div className="sticky top-0 z-10 border-b border-border bg-background px-4 py-3">
        {onBack ? <BackToList onBack={onBack} /> : null}
        <h3 className="text-base font-semibold">{subject}</h3>
        <div className="mt-2 flex flex-wrap items-center gap-2">
          <span className="flex -space-x-1.5">
            {people.map((p) => (
              <span key={p.email || p.name} className="rounded-full ring-2 ring-background">
                <Avatar label={who(p)} size={24} title={who(p)} />
              </span>
            ))}
          </span>
          <span className="text-xs text-muted-foreground">{t("messages", { count: thread.messages.length + thread.skipped })}</span>
          <span className="flex-1" />
          <ExternalLink
            href={safeHref(thread.url)}
            className="rounded-md border border-border px-2.5 py-1 text-xs hover:bg-muted"
          >
            {t("openInGmail")}
          </ExternalLink>
        </div>
      </div>
      <div className="px-4 pb-4">
        {thread.skipped ? (
          <p className="mx-8 mt-3 rounded-full border border-dashed border-border py-1 text-center text-xs text-muted-foreground">
            {t("earlier", { count: thread.skipped })}
          </p>
        ) : null}
        <ol className="mt-1">
          {thread.messages.map((m, i) => (
            <MessageBubble key={m.id || i} message={m} when={when} size={(n) => fmt.bytes(n)} />
          ))}
        </ol>
        <AskChips
          asks={[
            { label: t("askSummaryLabel"), message: t("askSummary", { subject }) },
            { label: t("askDatesLabel"), message: t("askDates", { subject }) },
            { label: t("askReplyLabel"), message: t("askReply", { subject }) },
          ]}
          onAsk={onAsk}
          busy={busy}
        />
      </div>
    </div>
  );
}

function MessageBubble({ message: m, when, size }: { message: MailMessage; when: (d: string) => string; size: (n: number) => string }) {
  const t = useT("GoogleMailTab");
  const to = m.to.map(who).join(", ");
  return (
    <li className="mt-3 flex gap-2.5">
      <Avatar label={who(m.from)} />
      <div
        className={`min-w-0 flex-1 rounded-xl border px-3 py-2 text-sm ${m.mine ? "border-sky-500/30 bg-sky-500/10" : "border-border bg-background"}`}
      >
        <p className="text-xs text-muted-foreground">
          <span className="font-medium text-foreground">{who(m.from)}</span>
          {to ? ` → ${to}` : ""}
          {m.date ? ` · ${when(m.date)}` : ""}
          {m.unread ? <span className="ml-1 font-semibold text-blue-600 dark:text-blue-400">{t("new")}</span> : null}
          {m.draft ? <span className="ml-1 font-semibold">{t("draft")}</span> : null}
        </p>
        {m.body ? <p className="mt-1 whitespace-pre-wrap break-words leading-relaxed">{m.body}</p> : null}
        {m.files.length ? (
          <div className="mt-2 flex flex-wrap gap-1.5">
            {m.files.map((f) => (
              <span key={f.name} className="inline-flex items-center gap-1.5 rounded-md border border-border px-2 py-1 text-xs">
                <Paperclip className="h-3.5 w-3.5" aria-hidden />
                {f.name}
                {f.size ? <span className="text-muted-foreground">{` · ${size(f.size)}`}</span> : null}
              </span>
            ))}
          </div>
        ) : null}
        {safeHref(m.url) ? (
          <p className="mt-1 text-right text-[11px] text-muted-foreground">
            <ExternalLink href={safeHref(m.url)}>{t("openMessage")}</ExternalLink>
          </p>
        ) : null}
      </div>
    </li>
  );
}

function Labels({ data, className }: { data: MailData; className?: string }) {
  const t = useT("GoogleMailTab");
  return (
    <div className={`h-full overflow-auto p-4 ${className ?? ""}`}>
      <h2 className="mb-3 text-base font-semibold tracking-tight">{t("labels")}</h2>
      <ul className="flex flex-wrap gap-2">
        {data.labels.map((l) => (
          <li key={l.name} className="inline-flex items-center gap-2 rounded-full border border-border px-3 py-1 text-sm">
            {l.name}
            {l.unread ? <span className="rounded-full bg-blue-600 px-1.5 text-[11px] text-white">{l.unread}</span> : null}
            {l.total !== null ? <span className="text-xs text-muted-foreground">{t("threads", { count: l.total })}</span> : null}
          </li>
        ))}
      </ul>
    </div>
  );
}

function Drafts({ data, className, when }: { data: MailData; className?: string; when: (d: string) => string }) {
  const t = useT("GoogleMailTab");
  return (
    <div className={`h-full overflow-auto p-4 ${className ?? ""}`}>
      <h2 className="mb-3 text-base font-semibold tracking-tight">{t("drafts")}</h2>
      {!data.drafts.length ? <p className="text-sm text-muted-foreground">{t("noDrafts")}</p> : null}
      <ul className="space-y-2">
        {data.drafts.map((d, i) => (
          <li key={`${d.subject}-${i}`} className="rounded-lg border border-border p-3 text-sm">
            <span className="flex items-baseline gap-2">
              <ExternalLink href={safeHref(d.url)}>
                <span className="font-medium">{d.subject || t("noSubject")}</span>
              </ExternalLink>
              <span className="ml-auto text-[11px] text-muted-foreground">{when(d.date)}</span>
            </span>
            {d.to.length ? <span className="block text-xs text-muted-foreground">{t("to", { who: d.to.join(", ") })}</span> : null}
            <span className="block truncate text-xs text-muted-foreground">{d.snippet}</span>
          </li>
        ))}
      </ul>
    </div>
  );
}
