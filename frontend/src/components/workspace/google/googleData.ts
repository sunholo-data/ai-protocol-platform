// The data the Google workbench tabs draw: what backend/adk/a2ui_google_data.py
// puts in the surface data model at `/google`. Every string is plain text from
// Google (shown as text, never as markdown or HTML); links are re-checked here
// before they become an href.

export interface GoogleWhen {
  dateTime?: string;
  date?: string;
  timeZone?: string;
}

export interface CalendarGuest {
  name: string;
  email: string;
  status: "accepted" | "declined" | "tentative" | "needsAction" | "";
  self: boolean;
  organizer: boolean;
  optional: boolean;
}

export interface CalendarEvent {
  id: string;
  title: string;
  start: GoogleWhen;
  end: GoogleWhen;
  url: string;
  video: string;
  location: string;
  type: string;
  cancelled: boolean;
  organizer: string;
  mine: boolean;
  me: CalendarGuest["status"];
  guests: CalendarGuest[];
  guestCount: number;
  cals: number[];
}

export interface CalendarData {
  product: "calendar";
  view: "agenda" | "search" | "calendars";
  query: string;
  window: [string | null, string | null];
  timeZone: string;
  calendars: { name: string }[];
  events: CalendarEvent[];
  slots: { start: string; end: string }[];
  slotWith: string[];
  omitted: string[];
  focus: string;
  focusDescription: string;
  notice: "" | "created" | "updated" | "answered" | "deleted";
  calendarList: { name: string; timeZone: string; description: string; primary: boolean }[];
}

export interface MailAddress {
  name: string;
  email: string;
}

export interface MailFile {
  name: string;
  type: string;
  size: number | null;
}

export interface MailMessage {
  id: string;
  from: MailAddress;
  to: MailAddress[];
  cc: MailAddress[];
  date: string;
  body: string;
  unread: boolean;
  mine: boolean;
  draft: boolean;
  files: MailFile[];
  url: string;
}

export interface MailThreadRow {
  id: string;
  subject: string;
  from: MailAddress;
  people: string[];
  date: string;
  count: number;
  unread: boolean;
  snippet: string;
  files: string[];
  url: string;
}

export interface MailData {
  product: "gmail";
  view: "threads" | "thread" | "labels" | "drafts";
  query: string;
  estimate: number | null;
  threads: MailThreadRow[];
  thread: { id: string; subject: string; url: string; skipped: number; messages: MailMessage[] } | null;
  labels: { name: string; unread: number; total: number | null }[];
  drafts: { subject: string; to: string[]; date: string; snippet: string; url: string }[];
}

export interface DriveFile {
  id: string;
  title: string;
  type: string;
  mime: string;
  owner: string;
  by: string;
  modified: string;
  created: string;
  shared: string;
  sharedDrive: boolean;
  readOnly: boolean;
  starred: boolean;
  size: number | null;
  snippet: string;
  url: string;
  new: boolean;
  description?: string;
  preview?: string;
  previewLength?: number;
  comments?: number;
}

export interface DriveData {
  product: "drive";
  view: "recent" | "search";
  query: string;
  files: DriveFile[];
  file: DriveFile | null;
  notice: "" | "saved" | "copied" | "changed" | "revised" | "trashed";
}

export type SheetCell = string | number | boolean;

export interface SheetTab {
  id: number | null;
  title: string;
  rows: number | null;
  cols: number | null;
  loaded: boolean;
}

export interface SheetsData {
  product: "sheets";
  book: { id: string; title: string; url: string };
  others: { id: string; title: string }[];
  tabs: SheetTab[];
  tab: string;
  /** Per tab: the known cells as a block whose top-left cell is origin [row, col] (0-based). */
  grids: Record<string, { origin: [number, number]; values: SheetCell[][] }>;
  /** Cells the last reply's writes changed, [row, col] 0-based, on `changedTab` (older data: on `tab`). */
  changed: [number, number][];
  changedTab?: string;
  /** "several": more than one write in the reply; `detail` is how many. */
  notice: "" | "updated" | "appended" | "formulas" | "insertedRows" | "insertedColumns" | "changed" | "several";
  detail: string;
}

/** 0 → A, 25 → Z, 26 → AA (the same as adk/a2ui_google_data.column_name). */
export function columnName(index: number): string {
  let name = "";
  let n = index + 1;
  while (n > 0) {
    const rest = (n - 1) % 26;
    name = String.fromCharCode(65 + rest) + name;
    n = Math.floor((n - 1) / 26);
  }
  return name;
}

/** A number, or text that reads as one ("10", "1,250.50", "€12", "15%"): right-aligned like Sheets does. */
export function looksNumeric(value: unknown): boolean {
  if (typeof value === "number") return true;
  return typeof value === "string" && /^[-+]?[$€£¥]?\s?\d[\d,.\s]*%?$/.test(value.trim());
}

/** The A1 name of a 0-based cell. */
export function cellName(row: number, col: number): string {
  return `${columnName(col)}${row + 1}`;
}

/** An http(s) link, or undefined: nothing else becomes an href. */
export function safeHref(url: string | null | undefined): string | undefined {
  if (!url) return undefined;
  try {
    const parsed = new URL(url);
    return parsed.protocol === "https:" || parsed.protocol === "http:" ? parsed.href : undefined;
  } catch {
    return undefined;
  }
}

/** Up to two initials for an avatar. */
export function initials(label: string): string {
  const words = label.replace(/<.*>/, "").replace(/@.*/, "").split(/[\s._-]+/).filter(Boolean);
  const letters = words.length > 1 ? words[0][0] + words[words.length - 1][0] : (words[0] ?? "?").slice(0, 2);
  return letters.toUpperCase();
}

/** A steady colour per person, readable with white text in light and dark themes. */
export function personColour(label: string): string {
  let hash = 0;
  for (const ch of label.toLowerCase()) hash = (hash * 31 + ch.charCodeAt(0)) >>> 0;
  return `hsl(${hash % 360} 52% 44%)`;
}

/** One colour per calendar, in the order the chat looked at them. */
export const CALENDAR_COLOURS = ["#2563eb", "#d97706", "#7c3aed", "#db2777", "#0891b2", "#65a30d"];

export function calendarColour(index: number): string {
  return CALENDAR_COLOURS[index % CALENDAR_COLOURS.length];
}

// --- days and times in the calendar's own time zone ---------------------------

/** "2026-12-10" for a day; days are compared and stepped as these keys. */
export type DayKey = string;

export function validZone(timeZone: string | undefined): string | undefined {
  if (!timeZone) return undefined;
  try {
    // Only checks the zone name; nothing is shown.
    // eslint-disable-next-line no-restricted-syntax
    new Intl.DateTimeFormat("en", { timeZone });
    return timeZone;
  } catch {
    return undefined;
  }
}

const partsCache = new Map<string, Intl.DateTimeFormat>();

/** The day and minute-of-day of an instant, in `timeZone` (else the browser's). */
export function zoned(instant: string | number | Date, timeZone?: string): { day: DayKey; minutes: number } | null {
  const moment = instant instanceof Date ? instant : new Date(instant);
  if (Number.isNaN(moment.getTime())) return null;
  const zone = validZone(timeZone) ?? "";
  let format = partsCache.get(zone);
  if (!format) {
    // Numeric parts for date arithmetic, never shown: a fixed locale on purpose.
    // eslint-disable-next-line no-restricted-syntax
    format = new Intl.DateTimeFormat("en-CA", {
      timeZone: zone || undefined,
      year: "numeric",
      month: "2-digit",
      day: "2-digit",
      hour: "2-digit",
      minute: "2-digit",
      hourCycle: "h23",
    });
    partsCache.set(zone, format);
  }
  const parts = Object.fromEntries(format.formatToParts(moment).map((p) => [p.type, p.value]));
  return { day: `${parts.year}-${parts.month}-${parts.day}`, minutes: Number(parts.hour) * 60 + Number(parts.minute) };
}

export function addDays(day: DayKey, n: number): DayKey {
  const [y, m, d] = day.split("-").map(Number);
  return new Date(Date.UTC(y, m - 1, d + n)).toISOString().slice(0, 10);
}

/** 0 = Monday … 6 = Sunday. */
export function weekday(day: DayKey): number {
  const [y, m, d] = day.split("-").map(Number);
  return (new Date(Date.UTC(y, m - 1, d)).getUTCDay() + 6) % 7;
}

/** A Date at noon UTC on that day, for formatting the day's name and number. */
export function dayDate(day: DayKey): Date {
  const [y, m, d] = day.split("-").map(Number);
  return new Date(Date.UTC(y, m - 1, d, 12));
}

export function daysBetween(first: DayKey, last: DayKey): DayKey[] {
  const out: DayKey[] = [];
  for (let day = first; day <= last && out.length < 400; day = addDays(day, 1)) out.push(day);
  return out;
}

/** Where an event sits on one day: minutes from midnight, or all day. */
export interface DayPlacement {
  allDay: boolean;
  start: number;
  end: number;
}

export function placeOnDay(event: Pick<CalendarEvent, "start" | "end">, day: DayKey, timeZone?: string): DayPlacement | null {
  if (event.start.date) {
    const last = event.end.date ? addDays(event.end.date.slice(0, 10), -1) : event.start.date.slice(0, 10);
    return day >= event.start.date.slice(0, 10) && day <= last ? { allDay: true, start: 0, end: 1440 } : null;
  }
  const from = event.start.dateTime ? zoned(event.start.dateTime, timeZone) : null;
  if (!from) return null;
  const to = (event.end.dateTime ? zoned(event.end.dateTime, timeZone) : null) ?? { day: from.day, minutes: from.minutes + 30 };
  if (day < from.day || day > to.day || (day === to.day && to.minutes === 0 && day !== from.day)) return null;
  return {
    allDay: false,
    start: day === from.day ? from.minutes : 0,
    end: day === to.day ? Math.max(to.minutes, (day === from.day ? from.minutes : 0) + 15) : 1440,
  };
}

/** The first day an event touches, in the calendar's time zone. */
export function eventDay(event: Pick<CalendarEvent, "start">, timeZone?: string): DayKey | null {
  if (event.start.date) return event.start.date.slice(0, 10);
  return event.start.dateTime ? (zoned(event.start.dateTime, timeZone)?.day ?? null) : null;
}

export function startMs(event: Pick<CalendarEvent, "start">): number {
  const raw = event.start.dateTime ?? (event.start.date ? `${event.start.date}T00:00:00Z` : "");
  const ms = new Date(raw).getTime();
  return Number.isNaN(ms) ? 0 : ms;
}

/** Side-by-side lanes for overlapping blocks in one day column. */
export function layoutLanes<T extends { start: number; end: number }>(items: T[]): (T & { lane: number; lanes: number })[] {
  const sorted = [...items].sort((a, b) => a.start - b.start || b.end - a.end);
  const out: (T & { lane: number; lanes: number })[] = [];
  let cluster: (T & { lane: number; lanes: number })[] = [];
  let clusterEnd = -1;
  const close = () => {
    const lanes = Math.max(1, ...cluster.map((c) => c.lane + 1));
    for (const c of cluster) c.lanes = lanes;
    out.push(...cluster);
    cluster = [];
  };
  for (const item of sorted) {
    if (item.start >= clusterEnd && cluster.length) close();
    const used = new Set(cluster.filter((c) => c.end > item.start).map((c) => c.lane));
    let lane = 0;
    while (used.has(lane)) lane += 1;
    cluster.push({ ...item, lane, lanes: 1 });
    clusterEnd = Math.max(clusterEnd, item.end);
  }
  if (cluster.length) close();
  return out;
}

/** Ids of timed events that overlap another one you haven't declined. */
export function clashes(events: CalendarEvent[]): Map<string, string[]> {
  const live = events.filter((e) => !e.cancelled && e.me !== "declined" && e.start.dateTime && e.end.dateTime);
  const found = new Map<string, string[]>();
  for (let i = 0; i < live.length; i += 1) {
    for (let j = i + 1; j < live.length; j += 1) {
      const a = live[i];
      const b = live[j];
      const a0 = Date.parse(a.start.dateTime!);
      const a1 = Date.parse(a.end.dateTime!);
      const b0 = Date.parse(b.start.dateTime!);
      const b1 = Date.parse(b.end.dateTime!);
      if (a0 < b1 && b0 < a1) {
        found.set(a.id, [...(found.get(a.id) ?? []), b.id]);
        found.set(b.id, [...(found.get(b.id) ?? []), a.id]);
      }
    }
  }
  return found;
}

/** Split text into plain and highlighted parts for the words searched for. */
export function highlight(text: string, query: string): { text: string; hit: boolean }[] {
  const words = query
    .split(/\s+/)
    .map((w) => w.replace(/[^\p{L}\p{N}]/gu, ""))
    .filter((w) => w.length > 1);
  if (!words.length || !text) return [{ text, hit: false }];
  const pattern = new RegExp(`(${words.map((w) => w.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")).join("|")})`, "giu");
  return text
    .split(pattern)
    .filter(Boolean)
    .map((part) => ({ text: part, hit: words.some((w) => w.toLowerCase() === part.toLowerCase()) }));
}

/** The short badge and colour for a Drive file type. */
export function fileBadge(type: string, mime: string): { label: string; colour: string } {
  const t = `${type} ${mime}`.toLowerCase();
  if (t.includes("folder")) return { label: "DIR", colour: "#78716c" };
  if (t.includes("sheet") || t.includes("excel") || t.includes("csv")) return { label: "XLS", colour: "#16a34a" };
  if (t.includes("slides") || t.includes("powerpoint") || t.includes("presentation")) return { label: "PPT", colour: "#d97706" };
  if (t.includes("pdf")) return { label: "PDF", colour: "#dc2626" };
  if (t.includes("image")) return { label: "IMG", colour: "#7c3aed" };
  if (t.includes("video")) return { label: "VID", colour: "#db2777" };
  if (t.includes("doc") || t.includes("word")) return { label: "DOC", colour: "#2563eb" };
  if (t.includes("text") || t.includes("markdown")) return { label: "TXT", colour: "#475569" };
  const short = type.replace(/[^A-Za-z0-9]/g, "").slice(0, 4).toUpperCase();
  return { label: short || "FILE", colour: "#64748b" };
}
