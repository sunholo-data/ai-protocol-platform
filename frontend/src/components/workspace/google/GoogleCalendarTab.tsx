"use client";

// The Calendar workbench tab: every calendar the chat looked at, in one week
// grid (or a day, or an agenda list). One colour per calendar, clashes outlined,
// free times from "find a time" hatched in green, and a side card for the event
// picked. Follow-ups ("move this", "book that time") go to the chat, which uses
// the Calendar tools and asks for approval where Google wants it.

import { useEffect, useMemo, useState } from "react";
import { AlertTriangle, ChevronLeft, ChevronRight, MapPin, Video } from "lucide-react";
import { useFormat, useT } from "@/i18n";
import { AskChips, Avatar, ExternalLink, Notice, Segmented, type Ask } from "./GoogleBits";
import {
  addDays,
  calendarColour,
  clashes,
  dayDate,
  daysBetween,
  eventDay,
  layoutLanes,
  placeOnDay,
  safeHref,
  startMs,
  validZone,
  weekday,
  zoned,
  type CalendarData,
  type CalendarEvent,
  type CalendarGuest,
  type DayKey,
} from "./googleData";

type Mode = "day" | "week" | "agenda";
type Picked = { kind: "event"; id: string } | { kind: "slot"; index: number } | null;

const HOUR_PX = 44;
const MIN_BLOCK_PX = 18;
const STATUS_BADGE: Record<string, string> = { accepted: "✓", declined: "✕", tentative: "?", needsAction: "…" };

function tint(colour: string, percent: number): string {
  return `color-mix(in srgb, ${colour} ${percent}%, hsl(var(--background)))`;
}

export function GoogleCalendarTab({
  data,
  onAsk,
  busy,
  className,
}: {
  data: CalendarData;
  onAsk?: (text: string) => void;
  busy?: boolean;
  className?: string;
}) {
  const t = useT("GoogleCalendarTab");
  const fmt = useFormat();
  const tz = validZone(data.timeZone);
  const today = zoned(Date.now(), tz)?.day ?? new Date().toISOString().slice(0, 10);

  const [hidden, setHidden] = useState<Set<number>>(new Set());
  const [picked, setPicked] = useState<Picked>(data.focus ? { kind: "event", id: data.focus } : null);
  const [mode, setMode] = useState<Mode | null>(null);
  const [anchor, setAnchor] = useState<DayKey | null>(null);

  const events = useMemo(
    () => data.events.filter((e) => !e.cals.length || e.cals.some((c) => !hidden.has(c))),
    [data.events, hidden],
  );
  const clashing = useMemo(() => clashes(events), [events]);
  const byId = useMemo(() => new Map(data.events.map((e) => [e.id, e])), [data.events]);

  // The days the chat looked at, widened to anything it found outside them.
  const range = useMemo(() => {
    const found = [
      ...events.map((e) => eventDay(e, tz)),
      ...data.slots.map((s) => zoned(s.start, tz)?.day ?? null),
    ].filter((d): d is DayKey => !!d).sort();
    const from = data.window[0] ? zoned(data.window[0], tz)?.day : undefined;
    const to = data.window[1] ? zoned(Date.parse(data.window[1]) - 1, tz)?.day : undefined;
    const first = [from, found[0]].filter((d): d is DayKey => !!d).sort()[0] ?? today;
    const last = [to, found[found.length - 1]].filter((d): d is DayKey => !!d).sort().pop() ?? first;
    return { first, last: last < first ? first : last };
  }, [events, data.slots, data.window, tz, today]);
  const span = daysBetween(range.first, range.last).length;

  // A new event picked by the chat (opened, created, answered) comes into view.
  useEffect(() => {
    if (!data.focus) return;
    setPicked({ kind: "event", id: data.focus });
    const focused = byId.get(data.focus);
    const day = focused ? eventDay(focused, tz) : null;
    if (day) setAnchor(day);
  }, [data.focus, byId, tz]);

  const shownMode: Mode = mode ?? (data.view === "search" || span > 14 ? "agenda" : span === 1 ? "day" : "week");
  const anchorDay = anchor ?? (today >= range.first && today <= range.last ? today : range.first);
  const weekStart = addDays(anchorDay, -weekday(anchorDay));
  const hasWeekend = (day: DayKey) =>
    events.some((e) => placeOnDay(e, day, tz)) || data.slots.some((s) => zoned(s.start, tz)?.day === day);
  const days =
    shownMode === "day"
      ? [anchorDay]
      : daysBetween(weekStart, addDays(weekStart, 6)).filter((d, i) => i < 5 || hasWeekend(d));

  const dayName = (day: DayKey, long = false) =>
    fmt.date(dayDate(day), long ? { weekday: "long", day: "numeric", month: "long", timeZone: "UTC" } : { weekday: "short", timeZone: "UTC" });
  const time = (iso: string) => fmt.time(iso, { hour: "2-digit", minute: "2-digit", timeZone: tz });
  const when = (e: Pick<CalendarEvent, "start" | "end">) => {
    if (e.start.date) {
      const last = e.end.date ? addDays(e.end.date.slice(0, 10), -1) : e.start.date;
      return last > e.start.date ? t("allDayUntil", { date: dayName(last, true) }) : t("allDay");
    }
    if (!e.start.dateTime) return "";
    return e.end.dateTime ? `${time(e.start.dateTime)}–${time(e.end.dateTime)}` : time(e.start.dateTime);
  };
  const title = (e: CalendarEvent) => e.title || t("noTitle");

  const heading =
    data.view === "search"
      ? t("found", { query: data.query })
      : shownMode === "agenda"
        ? range.first === range.last
          ? dayName(range.first, true)
          : `${dayName(range.first, true)} – ${dayName(range.last, true)}`
        : shownMode === "day"
          ? dayName(anchorDay, true)
          : t("weekOf", { date: fmt.date(dayDate(weekStart), { day: "numeric", month: "long", timeZone: "UTC" }) });

  const step = shownMode === "day" ? 1 : 7;
  const notice = data.notice ? t(`notice_${data.notice}`) : "";
  const clashCount = new Set([...clashing.keys()]).size;

  const footerAsks: Ask[] = [
    ...(clashCount ? [{ label: t("askClashes") }] : []),
    { label: t("askFree") },
  ];

  return (
    <div className={`flex h-full flex-col overflow-auto p-4 ${className ?? ""}`}>
      {notice ? <Notice>{notice}</Notice> : null}
      <div className="mb-3 flex flex-wrap items-center gap-2">
        <h2 className="mr-1 text-base font-semibold tracking-tight">{heading}</h2>
        {shownMode !== "agenda" ? (
          <div className="flex items-center">
            <button type="button" aria-label={t("previous")} onClick={() => setAnchor(addDays(anchorDay, -step))} className="rounded p-1 hover:bg-muted">
              <ChevronLeft className="h-4 w-4" aria-hidden />
            </button>
            <button type="button" aria-label={t("next")} onClick={() => setAnchor(addDays(anchorDay, step))} className="rounded p-1 hover:bg-muted">
              <ChevronRight className="h-4 w-4" aria-hidden />
            </button>
          </div>
        ) : null}
        <Segmented
          label={t("viewLabel")}
          value={shownMode}
          onChange={setMode}
          options={[
            { value: "day", label: t("day") },
            { value: "week", label: t("week") },
            { value: "agenda", label: t("agenda") },
          ]}
        />
        <span className="flex-1" />
        {data.calendars.length > 1
          ? data.calendars.map((c, i) => (
              <button
                key={`${c.name}-${i}`}
                type="button"
                aria-pressed={!hidden.has(i)}
                title={hidden.has(i) ? t("showCalendar") : t("hideCalendar")}
                onClick={() =>
                  setHidden((prev) => {
                    const next = new Set(prev);
                    if (next.has(i)) next.delete(i);
                    else next.add(i);
                    return next;
                  })
                }
                className={`inline-flex items-center gap-1.5 rounded-full border border-border px-2.5 py-1 text-xs ${hidden.has(i) ? "opacity-50 line-through" : ""}`}
              >
                <span className="h-2.5 w-2.5 rounded-full" style={{ background: calendarColour(i) }} aria-hidden />
                {c.name}
              </button>
            ))
          : data.calendars.length === 1
            ? <span className="text-xs text-muted-foreground">{data.calendars[0].name}</span>
            : null}
        {data.slots.length ? (
          <span className="inline-flex items-center gap-1.5 rounded-full border border-emerald-600/50 px-2.5 py-1 text-xs">
            <span className="h-2.5 w-2.5 rounded-full bg-emerald-600" aria-hidden />
            {data.slotWith.length ? t("freeWith", { who: data.slotWith.join(", ") }) : t("free")}
          </span>
        ) : null}
      </div>
      {data.omitted.length ? (
        <p className="mb-2 text-xs text-muted-foreground">{t("omitted", { who: data.omitted.join(", ") })}</p>
      ) : null}

      <div className="grid min-h-0 gap-4 lg:grid-cols-[minmax(0,1fr)_17rem]">
        <div className="min-w-0">
          {shownMode === "agenda" ? (
            <AgendaList
              data={data}
              events={events}
              range={range}
              tz={tz}
              picked={picked}
              clashing={clashing}
              onPick={setPicked}
              dayName={dayName}
              when={when}
              title={title}
              t={t}
            />
          ) : (
            <WeekGrid
              data={data}
              events={events}
              days={days}
              range={range}
              today={today}
              tz={tz}
              picked={picked}
              clashing={clashing}
              onPick={setPicked}
              dayName={dayName}
              title={title}
              time={time}
              t={t}
            />
          )}
          <AskChips asks={footerAsks} onAsk={onAsk} busy={busy} />
        </div>
        <aside className="min-w-0">
          {picked?.kind === "event" && byId.get(picked.id) ? (
            <EventCard
              event={byId.get(picked.id)!}
              data={data}
              clashWith={(clashing.get(picked.id) ?? []).map((id) => byId.get(id)).filter((e): e is CalendarEvent => !!e)}
              when={when}
              day={(e) => {
                const d = eventDay(e, tz);
                return d ? dayName(d, true) : "";
              }}
              title={title}
              onAsk={onAsk}
              busy={busy}
            />
          ) : picked?.kind === "slot" && data.slots[picked.index] ? (
            <SlotCard data={data} index={picked.index} when={when} day={(iso) => dayName(zoned(iso, tz)?.day ?? today, true)} onAsk={onAsk} busy={busy} />
          ) : (
            <Overview data={data} events={events} clashCount={clashCount} />
          )}
        </aside>
      </div>
    </div>
  );
}

type T = ReturnType<typeof useT<"GoogleCalendarTab">>;

function WeekGrid({
  data,
  events,
  days,
  range,
  today,
  tz,
  picked,
  clashing,
  onPick,
  dayName,
  title,
  time,
  t,
}: {
  data: CalendarData;
  events: CalendarEvent[];
  days: DayKey[];
  range: { first: DayKey; last: DayKey };
  today: DayKey;
  tz: string | undefined;
  picked: Picked;
  clashing: Map<string, string[]>;
  onPick: (p: Picked) => void;
  dayName: (day: DayKey, long?: boolean) => string;
  title: (e: CalendarEvent) => string;
  time: (iso: string) => string;
  t: T;
}) {
  const columns = days.map((day) => {
    const timed: { event: CalendarEvent; start: number; end: number }[] = [];
    const allDay: CalendarEvent[] = [];
    for (const event of events) {
      const place = placeOnDay(event, day, tz);
      if (!place) continue;
      if (place.allDay) allDay.push(event);
      else timed.push({ event, start: place.start, end: place.end });
    }
    const slots = data.slots
      .map((s, index) => ({ index, place: placeOnDay({ start: { dateTime: s.start }, end: { dateTime: s.end } }, day, tz) }))
      .filter((s) => s.place && !s.place.allDay)
      .map((s) => ({ index: s.index, start: s.place!.start, end: s.place!.end }));
    return { day, timed: layoutLanes(timed), allDay, slots };
  });
  const starts = columns.flatMap((c) => [...c.timed.map((x) => x.start), ...c.slots.map((x) => x.start)]);
  const ends = columns.flatMap((c) => [...c.timed.map((x) => x.end), ...c.slots.map((x) => x.end)]);
  const lo = Math.max(0, Math.min(8 * 60, Math.floor(Math.min(...starts, 24 * 60) / 60) * 60));
  const hi = Math.min(24 * 60, Math.max(18 * 60, Math.ceil(Math.max(...ends, 0) / 60) * 60));
  const hours = Array.from({ length: (hi - lo) / 60 }, (_, i) => lo / 60 + i);
  const px = (minutes: number) => ((minutes - lo) / 60) * HOUR_PX;
  const now = zoned(Date.now(), tz);
  const grid = { gridTemplateColumns: `3rem repeat(${days.length}, minmax(0, 1fr))` };
  const anyAllDay = columns.some((c) => c.allDay.length);

  return (
    <div className="overflow-hidden rounded-lg border border-border" data-testid="calendar-grid">
      <div className="grid border-b border-border bg-muted/60 text-xs" style={grid}>
        <span />
        {days.map((day) => {
          const outside = day < range.first || day > range.last;
          return (
            <div key={day} className={`border-l border-border px-2 py-1.5 ${outside ? "opacity-50" : ""}`}>
              <span className="block text-muted-foreground">{dayName(day)}</span>
              <span
                className={`inline-grid h-6 min-w-6 place-items-center text-sm font-semibold ${day === today ? "rounded-full bg-primary px-1 text-primary-foreground" : ""}`}
              >
                {Number(day.slice(8))}
              </span>
            </div>
          );
        })}
      </div>
      {anyAllDay ? (
        <div className="grid border-b border-border" style={grid}>
          <span className="px-1 pt-1 text-right text-[11px] text-muted-foreground">{t("allDayShort")}</span>
          {columns.map((c) => (
            <div key={c.day} className="min-w-0 space-y-0.5 border-l border-border p-1">
              {c.allDay.map((e) => (
                <button
                  key={e.id}
                  type="button"
                  onClick={() => onPick({ kind: "event", id: e.id })}
                  className={`block w-full truncate rounded px-1.5 py-0.5 text-left text-xs ${picked?.kind === "event" && picked.id === e.id ? "ring-2 ring-foreground" : ""}`}
                  style={{ background: tint(calendarColour(e.cals[0] ?? 0), 22) }}
                >
                  {title(e)}
                </button>
              ))}
            </div>
          ))}
        </div>
      ) : null}
      <div className="grid" style={grid}>
        <div className="relative text-right text-[11px] text-muted-foreground" style={{ height: px(hi) }}>
          {hours.map((h) => (
            <span key={h} className="absolute right-1.5 -translate-y-1.5" style={{ top: px(h * 60) }}>
              {`${String(h).padStart(2, "0")}:00`}
            </span>
          ))}
        </div>
        {columns.map((c) => {
          const outside = c.day < range.first || c.day > range.last;
          return (
            <div
              key={c.day}
              className="relative border-l border-border"
              style={{
                height: px(hi),
                backgroundImage: `repeating-linear-gradient(to bottom, transparent 0 ${HOUR_PX - 1}px, hsl(var(--border)) ${HOUR_PX - 1}px ${HOUR_PX}px)${
                  outside ? ", repeating-linear-gradient(45deg, hsl(var(--muted)) 0 6px, transparent 6px 12px)" : ""
                }`,
              }}
              title={outside ? t("notLooked") : undefined}
            >
              {c.slots.map((s) => (
                <button
                  key={`slot-${s.index}`}
                  type="button"
                  onClick={() => onPick({ kind: "slot", index: s.index })}
                  className={`absolute left-0.5 right-0.5 overflow-hidden rounded-md border-[1.5px] border-dashed border-emerald-600 px-1.5 py-0.5 text-left text-xs font-medium text-emerald-800 dark:text-emerald-300 ${picked?.kind === "slot" && picked.index === s.index ? "ring-2 ring-foreground" : ""}`}
                  style={{
                    top: px(s.start) + 1,
                    height: Math.max(MIN_BLOCK_PX, px(s.end) - px(s.start) - 2),
                    backgroundImage: "repeating-linear-gradient(45deg, rgb(16 185 129 / 0.18) 0 6px, transparent 6px 12px)",
                  }}
                >
                  {t("freeShort")}
                </button>
              ))}
              {c.timed.map(({ event: e, start, end, lane, lanes }) => {
                const colour = calendarColour(e.cals[0] ?? 0);
                const height = Math.max(MIN_BLOCK_PX, px(end) - px(start) - 2);
                const compact = height < 34;
                const isPicked = picked?.kind === "event" && picked.id === e.id;
                const clash = clashing.has(e.id);
                const startLabel = e.start.dateTime ? time(e.start.dateTime) : "";
                const endLabel = e.end.dateTime ? time(e.end.dateTime) : "";
                return (
                  <button
                    key={`${e.id}-${start}`}
                    type="button"
                    onClick={() => onPick({ kind: "event", id: e.id })}
                    aria-label={`${title(e)}, ${startLabel}–${endLabel}`}
                    className={`absolute overflow-hidden rounded-md px-1.5 text-left text-xs leading-tight ${compact ? "whitespace-nowrap py-px" : "py-0.5"} ${
                      e.cancelled ? "line-through opacity-60" : e.me === "declined" ? "opacity-50" : ""
                    } ${isPicked ? "ring-2 ring-foreground" : ""}`}
                    style={{
                      top: px(start) + 1,
                      height,
                      left: `calc(${(lane / lanes) * 100}% + 2px)`,
                      width: `calc(${100 / lanes}% - 4px)`,
                      background: tint(colour, 18),
                      borderLeft: `3px solid ${colour}`,
                      outline: clash ? "2px solid rgb(220 38 38)" : undefined,
                      outlineOffset: clash ? "-1px" : undefined,
                    }}
                  >
                    <span className={compact ? "font-semibold" : "block font-semibold"}>{title(e)}</span>
                    {compact ? <span className="ml-1 text-muted-foreground">{startLabel}</span> : (
                      <span className="block text-muted-foreground">
                        {`${startLabel}–${endLabel}`}
                        {e.video ? <Video className="ml-1 inline h-3 w-3" aria-hidden /> : null}
                        {e.location ? <MapPin className="ml-0.5 inline h-3 w-3" aria-hidden /> : null}
                      </span>
                    )}
                    {e.cals.length > 1 ? (
                      <span className="absolute right-1 top-1 flex gap-0.5" aria-hidden>
                        {e.cals.map((ci) => (
                          <span key={ci} className="h-1.5 w-1.5 rounded-full" style={{ background: calendarColour(ci) }} />
                        ))}
                      </span>
                    ) : null}
                  </button>
                );
              })}
              {now && now.day === c.day && now.minutes >= lo && now.minutes <= hi ? (
                <span className="pointer-events-none absolute left-0 right-0 h-0.5 bg-red-600" style={{ top: px(now.minutes) }} aria-hidden>
                  <span className="absolute -left-1 -top-[3px] h-2 w-2 rounded-full bg-red-600" />
                </span>
              ) : null}
            </div>
          );
        })}
      </div>
      {!events.length && !data.slots.length ? <p className="p-3 text-sm text-muted-foreground">{t("empty")}</p> : null}
    </div>
  );
}

function AgendaList({
  data,
  events,
  range,
  tz,
  picked,
  clashing,
  onPick,
  dayName,
  when,
  title,
  t,
}: {
  data: CalendarData;
  events: CalendarEvent[];
  range: { first: DayKey; last: DayKey };
  tz: string | undefined;
  picked: Picked;
  clashing: Map<string, string[]>;
  onPick: (p: Picked) => void;
  dayName: (day: DayKey, long?: boolean) => string;
  when: (e: Pick<CalendarEvent, "start" | "end">) => string;
  title: (e: CalendarEvent) => string;
  t: T;
}) {
  const byDay = new Map<DayKey, { events: CalendarEvent[]; slots: number[] }>();
  const add = (day: DayKey | null) => {
    if (!day) return null;
    if (!byDay.has(day)) byDay.set(day, { events: [], slots: [] });
    return byDay.get(day)!;
  };
  for (const e of [...events].sort((a, b) => Number(!a.start.date) - Number(!b.start.date) || startMs(a) - startMs(b))) {
    add(eventDay(e, tz))?.events.push(e);
  }
  data.slots.forEach((s, i) => add(zoned(s.start, tz)?.day ?? null)?.slots.push(i));
  const days = [...byDay.keys()].sort();
  if (!days.length) return <p className="text-sm text-muted-foreground">{data.view === "search" ? t("nothingFound") : t("empty")}</p>;
  return (
    <div className="space-y-4" data-testid="calendar-agenda">
      {days.map((day) => (
        <section key={day}>
          <h3 className={`mb-1.5 text-xs font-semibold uppercase tracking-wide ${day < range.first || day > range.last ? "text-muted-foreground" : ""}`}>
            {dayName(day, true)}
          </h3>
          <ul className="space-y-1">
            {byDay.get(day)!.events.map((e) => (
              <li key={`${e.id}-${day}`}>
                <button
                  type="button"
                  onClick={() => onPick({ kind: "event", id: e.id })}
                  className={`flex w-full items-center gap-3 rounded-md border px-3 py-2 text-left text-sm hover:bg-muted/60 ${
                    picked?.kind === "event" && picked.id === e.id ? "border-foreground" : "border-border"
                  } ${clashing.has(e.id) ? "outline outline-2 -outline-offset-1 outline-red-600" : ""} ${e.cancelled ? "line-through opacity-60" : ""}`}
                >
                  <span className="flex shrink-0 flex-col gap-0.5" aria-hidden>
                    {(e.cals.length ? e.cals : [0]).map((ci) => (
                      <span key={ci} className="h-3 w-1 rounded-full" style={{ background: calendarColour(ci) }} />
                    ))}
                  </span>
                  <span className="w-28 shrink-0 tabular-nums text-muted-foreground">{when(e)}</span>
                  <span className="min-w-0 flex-1 truncate font-medium" title={title(e)}>
                    {title(e)}
                  </span>
                  {/* The red outline alone is colour-only; say it too. */}
                  {clashing.has(e.id) ? <span className="sr-only">{t("clashMark")}</span> : null}
                  {e.video ? <Video className="h-3.5 w-3.5 shrink-0 text-muted-foreground" aria-hidden /> : null}
                  {e.location ? <MapPin className="h-3.5 w-3.5 shrink-0 text-muted-foreground" aria-hidden /> : null}
                </button>
              </li>
            ))}
            {byDay.get(day)!.slots.map((i) => (
              <li key={`slot-${i}`}>
                <button
                  type="button"
                  onClick={() => onPick({ kind: "slot", index: i })}
                  className="flex w-full items-center gap-3 rounded-md border-[1.5px] border-dashed border-emerald-600 px-3 py-2 text-left text-sm text-emerald-800 dark:text-emerald-300"
                >
                  <span className="w-28 shrink-0 tabular-nums">{when({ start: { dateTime: data.slots[i].start }, end: { dateTime: data.slots[i].end } })}</span>
                  <span className="font-medium">{t("freeShort")}</span>
                </button>
              </li>
            ))}
          </ul>
        </section>
      ))}
    </div>
  );
}

function guestLabel(g: CalendarGuest): string {
  return g.name || g.email;
}

function EventCard({
  event: e,
  data,
  clashWith,
  when,
  day,
  title,
  onAsk,
  busy,
}: {
  event: CalendarEvent;
  data: CalendarData;
  clashWith: CalendarEvent[];
  when: (e: Pick<CalendarEvent, "start" | "end">) => string;
  day: (e: CalendarEvent) => string;
  title: (e: CalendarEvent) => string;
  onAsk?: (text: string) => void;
  busy?: boolean;
}) {
  const t = useT("GoogleCalendarTab");
  const others = e.guests.filter((g) => !g.self);
  const counts = {
    going: others.filter((g) => g.status === "accepted").length,
    maybe: others.filter((g) => g.status === "tentative").length,
    no: others.filter((g) => g.status === "declined").length,
    waiting: others.filter((g) => g.status === "needsAction" || !g.status).length,
  };
  const whenText = `${day(e)}, ${when(e)}`;
  const place = safeHref(e.location);
  const answers = [
    { value: "accepted", label: t("going") },
    { value: "tentative", label: t("maybe") },
    { value: "declined", label: t("no") },
  ] as const;
  const asks: Ask[] = [
    { label: t("askAboutLabel"), message: t("askAbout", { title: title(e), when: whenText }) },
    ...(e.mine || !e.me ? [{ label: t("askMoveLabel"), message: t("askMove", { title: title(e), when: whenText }) }] : []),
    ...(clashWith.length ? [{ label: t("askClashLabel"), message: t("askClash", { title: title(e), other: title(clashWith[0]) }) }] : []),
  ];
  return (
    <div className="rounded-lg border border-border p-4" data-testid="calendar-event-card">
      <div className="flex flex-wrap gap-1">
        {e.cals.map((ci) => (
          <span key={ci} className="inline-flex items-center gap-1.5 rounded-full border border-border px-2 py-0.5 text-xs">
            <span className="h-2 w-2 rounded-full" style={{ background: calendarColour(ci) }} aria-hidden />
            {data.calendars[ci]?.name}
          </span>
        ))}
      </div>
      <h3 className={`mt-2 text-base font-semibold ${e.cancelled ? "line-through" : ""}`}>{title(e)}</h3>
      <p className="text-xs text-muted-foreground">{whenText}</p>
      {e.cancelled ? <p className="mt-1 text-xs font-medium text-red-700 dark:text-red-400">{t("cancelled")}</p> : null}
      {clashWith.length ? (
        <p className="mt-2 flex items-start gap-1.5 rounded-md border border-red-300 bg-red-50 px-2 py-1.5 text-xs text-red-800 dark:border-red-900 dark:bg-red-950/40 dark:text-red-300">
          <AlertTriangle className="mt-px h-3.5 w-3.5 shrink-0" aria-hidden />
          {t("overlaps", { titles: clashWith.map((c) => `${title(c)} (${when(c)})`).join(", ") })}
        </p>
      ) : null}
      <div className="mt-3 flex flex-wrap items-center gap-2 text-sm">
        {safeHref(e.video) ? (
          <a
            href={safeHref(e.video)}
            target="_blank"
            rel="noopener noreferrer"
            className="inline-flex items-center gap-1.5 rounded-md bg-primary px-3 py-1.5 text-xs font-medium text-primary-foreground hover:opacity-90"
          >
            <Video className="h-3.5 w-3.5" aria-hidden />
            {t("join")}
          </a>
        ) : null}
        {e.location ? (
          <span className="inline-flex min-w-0 items-center gap-1 text-xs text-muted-foreground">
            <MapPin className="h-3.5 w-3.5 shrink-0" aria-hidden />
            <ExternalLink href={place}>
              <span className="truncate">{place ? t("place") : e.location}</span>
            </ExternalLink>
          </span>
        ) : null}
      </div>
      {others.length ? (
        <div className="mt-3">
          <p className="text-xs text-muted-foreground">
            {t("guests", { count: Math.max(others.length, e.guestCount - (e.guests.some((g) => g.self) ? 1 : 0)), ...counts })}
          </p>
          <div className="mt-1.5 flex flex-wrap gap-1.5">
            {others.slice(0, 12).map((g) => (
              <Avatar
                key={g.email || g.name}
                label={guestLabel(g)}
                title={`${guestLabel(g)}${g.status ? ` · ${t(`status_${g.status}`)}` : ""}${g.optional ? ` · ${t("optional")}` : ""}`}
                badge={STATUS_BADGE[g.status] ?? "…"}
              />
            ))}
            {others.length > 12 ? <span className="self-center text-xs text-muted-foreground">{`+${others.length - 12}`}</span> : null}
          </div>
        </div>
      ) : null}
      {e.me && !e.mine ? (
        <div className="mt-3 flex flex-wrap items-center gap-2 text-xs">
          <span className="text-muted-foreground">{t("you")}</span>
          <Segmented
            label={t("yourAnswer")}
            value={e.me}
            onChange={(value) => {
              if (value === e.me || !onAsk || busy) return;
              const answer = answers.find((a) => a.value === value)?.label ?? value;
              onAsk(t("askAnswer", { title: title(e), when: whenText, answer }));
            }}
            options={answers.map((a) => ({ value: a.value, label: a.label }))}
          />
          <span className="w-full text-muted-foreground">{busy ? t("answerBusy") : t("answerHint")}</span>
        </div>
      ) : null}
      {e.id === data.focus && data.focusDescription ? (
        <p className="mt-3 max-h-40 overflow-auto whitespace-pre-wrap rounded-md bg-muted/60 p-2 text-xs">{data.focusDescription}</p>
      ) : null}
      <p className="mt-3 text-xs text-muted-foreground">
        {e.organizer ? `${t("organisedBy", { name: e.organizer })} · ` : ""}
        <ExternalLink href={safeHref(e.url)}>{t("openInCalendar")}</ExternalLink>
      </p>
      <AskChips asks={asks} onAsk={onAsk} busy={busy} />
    </div>
  );
}

function SlotCard({
  data,
  index,
  when,
  day,
  onAsk,
  busy,
}: {
  data: CalendarData;
  index: number;
  when: (e: Pick<CalendarEvent, "start" | "end">) => string;
  day: (iso: string) => string;
  onAsk?: (text: string) => void;
  busy?: boolean;
}) {
  const t = useT("GoogleCalendarTab");
  const slot = data.slots[index];
  const whenText = `${day(slot.start)}, ${when({ start: { dateTime: slot.start }, end: { dateTime: slot.end } })}`;
  const who = data.slotWith.join(", ");
  return (
    <div className="rounded-lg border-[1.5px] border-dashed border-emerald-600 p-4" data-testid="calendar-slot-card">
      <h3 className="text-base font-semibold">{t("free")}</h3>
      <p className="text-sm">{whenText}</p>
      {who ? <p className="mt-1 text-xs text-muted-foreground">{t("withPeople", { who })}</p> : null}
      <AskChips
        asks={[{ label: t("askBookLabel"), message: who ? t("askBook", { when: whenText, who }) : t("askBookAlone", { when: whenText }) }]}
        onAsk={onAsk}
        busy={busy}
      />
    </div>
  );
}

function Overview({ data, events, clashCount }: { data: CalendarData; events: CalendarEvent[]; clashCount: number }) {
  const t = useT("GoogleCalendarTab");
  return (
    <div className="rounded-lg border border-border p-4 text-sm">
      <p className="font-medium">{t("summary", { events: events.length, clashes: clashCount, slots: data.slots.length })}</p>
      <p className="mt-1 text-xs text-muted-foreground">{t("pickHint")}</p>
      {data.calendarList.length ? (
        <>
          <h3 className="mt-4 text-xs font-semibold uppercase tracking-wide">{t("yourCalendars")}</h3>
          <ul className="mt-1.5 space-y-1.5">
            {data.calendarList.map((c) => (
              <li key={c.name} className="text-xs">
                <span className="font-medium">{c.name}</span>
                {c.primary ? <span className="ml-1 text-muted-foreground">{t("primary")}</span> : null}
                {c.timeZone ? <span className="block text-muted-foreground">{c.timeZone}</span> : null}
              </li>
            ))}
          </ul>
        </>
      ) : null}
    </div>
  );
}
