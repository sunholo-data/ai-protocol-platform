import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { GoogleArtefactTab } from "../GoogleArtefactTab";
import { subscribeDocumentsChanged } from "@/lib/documentEvents";
import { clashes, highlight, layoutLanes, placeOnDay, safeHref, zoned } from "../googleData";

// The tabs read what backend/adk/a2ui_google_data.py puts at "/google".
let dataRoot: unknown = null;
vi.mock("@/providers/SurfaceRegistry", () => ({
  useSurfaceState: () => ({ surface: { dataModel: { get: (p: string) => (p === "/" ? dataRoot : undefined) } } }),
}));

// The Drive tab asks which files are already documents, and adds them.
vi.mock("@/lib/apiClient", () => ({ fetchWithAuth: vi.fn() }));
import { fetchWithAuth } from "@/lib/apiClient";
const mockFetch = vi.mocked(fetchWithAuth);
const json = (body: unknown, status = 200) => ({ ok: status < 400, status, json: async () => body }) as Response;
let copies: Record<string, unknown> = {};
let imports: (() => Promise<unknown>)[] = [];
beforeEach(() => {
  copies = {};
  imports = [];
  mockFetch.mockReset();
  mockFetch.mockImplementation(async (url) => {
    const u = String(url);
    if (u.includes("/drive-copies")) return json({ copies });
    if (u.includes("/import-from-drive")) return json(await (imports.shift() ?? (async () => ({ status: "failed", message: "no answer" })))());
    return json({});
  });
});
const importCalls = () => mockFetch.mock.calls.filter(([u]) => String(u).includes("/import-from-drive"));

const event = (id: string, title: string, start: string, end: string, extra: Record<string, unknown> = {}) => ({
  id,
  title,
  start: { dateTime: start },
  end: { dateTime: end },
  url: `https://calendar.google.com/event?eid=${id}`,
  video: "",
  location: "",
  type: "",
  cancelled: false,
  organizer: "",
  mine: false,
  me: "",
  guests: [],
  guestCount: 0,
  cals: [0],
  ...extra,
});

const CALENDAR = {
  product: "calendar",
  view: "agenda",
  query: "",
  window: ["2026-12-07T00:00:00+01:00", "2026-12-12T00:00:00+01:00"],
  timeZone: "Europe/Copenhagen",
  calendars: [{ name: "Sunholo" }, { name: "Example team" }],
  events: [
    event("q4", "Q4 review", "2026-12-10T14:00:00+01:00", "2026-12-10T15:00:00+01:00", {
      video: "https://meet.google.com/abc-defg-hij",
      location: "Room 2",
      me: "accepted",
      organizer: "Bob",
      guestCount: 3,
      guests: [
        { name: "", email: "alice@example.com", status: "accepted", self: true, organizer: false, optional: false },
        { name: "Bob", email: "bob@example.com", status: "accepted", self: false, organizer: true, optional: false },
        { name: "", email: "carol@example.org", status: "needsAction", self: false, organizer: false, optional: false },
      ],
    }),
    event("partner", "Partner call", "2026-12-10T14:30:00+01:00", "2026-12-10T15:15:00+01:00", { cals: [1] }),
    event("standup", "Standup", "2026-12-08T09:00:00+01:00", "2026-12-08T09:15:00+01:00", { cals: [0, 1] }),
    { ...event("xmas", "Christmas lunch", "", ""), start: { date: "2026-12-11" }, end: { date: "2026-12-12" } },
  ],
  slots: [{ start: "2026-12-09T14:00:00+01:00", end: "2026-12-09T15:00:00+01:00" }],
  slotWith: ["anna@example.com", "bob@example.com"],
  omitted: [],
  focus: "",
  focusDescription: "",
  notice: "",
  calendarList: [],
};

const MAIL = {
  product: "gmail",
  view: "thread",
  query: "contract",
  estimate: 14,
  threads: [
    {
      id: "t1",
      subject: "Contract draft v2",
      from: { name: "Bob Smith", email: "bob@example.com" },
      people: ["Bob Smith", "alice@example.com"],
      date: "2026-12-04T10:42:00Z",
      count: 3,
      unread: true,
      snippet: "Looks good, one change to clause 4",
      files: ["contract-v2.pdf"],
      url: "https://mail.google.com/mail/u/0/#all/t1",
    },
    {
      id: "t2",
      subject: "Statement of work",
      from: { name: "Anna", email: "anna@example.com" },
      people: ["Anna"],
      date: "2026-12-03T10:00:00Z",
      count: 1,
      unread: false,
      snippet: "Milestone 2 moves",
      files: [],
      url: "https://mail.google.com/mail/u/0/#all/t2",
    },
  ],
  thread: {
    id: "t1",
    subject: "Contract draft v2",
    url: "https://mail.google.com/mail/u/0/#all/t1",
    skipped: 1,
    messages: [
      {
        id: "m2",
        from: { name: "", email: "alice@example.com" },
        to: [{ name: "Bob Smith", email: "bob@example.com" }],
        cc: [],
        date: "2026-12-02T16:05:00Z",
        body: "Here's the draft. <b>Check</b> clause 4?",
        unread: false,
        mine: true,
        draft: false,
        files: [],
        url: "javascript:alert(1)",
      },
      {
        id: "m3",
        from: { name: "Bob Smith", email: "bob@example.com" },
        to: [{ name: "", email: "alice@example.com" }],
        cc: [],
        date: "2026-12-04T10:42:00Z",
        body: "Looks good, one change to clause 4.",
        unread: true,
        mine: false,
        draft: false,
        files: [{ name: "contract-v2.pdf", type: "application/pdf", size: 212000 }],
        url: "https://mail.google.com/mail/u/0/#all/t1/m3",
      },
    ],
  },
  labels: [],
  drafts: [],
};

const file = (id: string, title: string, extra: Record<string, unknown> = {}) => ({
  id,
  title,
  type: "Google Doc",
  mime: "application/vnd.google-apps.document",
  owner: "Alice",
  by: "",
  modified: "2026-12-03T08:00:00Z",
  created: "",
  shared: "",
  sharedDrive: false,
  readOnly: false,
  starred: false,
  size: null,
  snippet: "",
  url: `https://docs.google.com/document/d/${id}/edit`,
  new: false,
  ...extra,
});

const DRIVE = {
  product: "drive",
  view: "search",
  query: "budget",
  files: [
    file("f2", "Budget notes", { new: true }),
    file("f1", "Budget 2027", {
      type: "Google Sheet",
      mime: "application/vnd.google-apps.spreadsheet",
      starred: true,
      snippet: "Q1 revenue budget by client",
    }),
  ],
  file: { ...file("f1", "Budget 2027"), preview: "Q1 revenue budget by client — Client A 120k", previewLength: 4000 },
  notice: "saved",
};

function show(data: unknown, props: Partial<Parameters<typeof GoogleArtefactTab>[0]> = {}) {
  dataRoot = data === null ? null : { google: data };
  return render(<GoogleArtefactTab surfaceId="google-x" fallback={<p>text view</p>} {...props} />);
}

describe("Google Calendar tab", () => {
  it("draws every calendar in one week, clashes marked, free times hatched", () => {
    show(CALENDAR);

    const grid = screen.getByTestId("calendar-grid");
    expect(within(grid).getByRole("button", { name: /^Q4 review, .+–.+$/ })).toHaveStyle({ outline: "2px solid rgb(220 38 38)" });
    expect(within(grid).getByRole("button", { name: /Partner call/ })).toHaveStyle({ outline: "2px solid rgb(220 38 38)" });
    expect(within(grid).getByRole("button", { name: /Standup/ })).not.toHaveStyle({ outline: "2px solid rgb(220 38 38)" });
    expect(within(grid).getByRole("button", { name: "Christmas lunch" })).toBeInTheDocument();
    expect(within(grid).getByRole("button", { name: "Free" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Sunholo/, pressed: true })).toBeInTheDocument();
    expect(screen.getByText("Free with anna@example.com, bob@example.com")).toBeInTheDocument();
  });

  it("opens an event in a side card: video call, place, guests, your answer", () => {
    const onAsk = vi.fn();
    show(CALENDAR, { onAsk });

    fireEvent.click(screen.getByRole("button", { name: /^Q4 review, / }));

    const card = screen.getByTestId("calendar-event-card");
    expect(within(card).getByRole("link", { name: /Join video call/ })).toHaveAttribute("href", "https://meet.google.com/abc-defg-hij");
    expect(within(card).getByText(/Overlaps Partner call/)).toBeInTheDocument();
    expect(within(card).getByText("Room 2")).toBeInTheDocument();
    expect(within(card).getByText(/2 guests · 1 going/)).toBeInTheDocument();
    expect(within(card).getByRole("button", { name: "Going", pressed: true })).toBeInTheDocument();

    fireEvent.click(within(card).getByRole("button", { name: "Maybe" }));
    expect(onAsk).toHaveBeenCalledWith(expect.stringMatching(/^Set my answer for “Q4 review” \(.+\) to Maybe\.$/));
  });

  it("hides a calendar when its chip is switched off", () => {
    show(CALENDAR);

    fireEvent.click(screen.getByRole("button", { name: /Example team/ }));

    const grid = screen.getByTestId("calendar-grid");
    expect(within(grid).queryByRole("button", { name: /Partner call/ })).toBeNull();
    expect(within(grid).getByRole("button", { name: /Standup/ }), "on both calendars").toBeInTheDocument();
    expect(within(grid).getByRole("button", { name: /Q4 review/ })).not.toHaveStyle({ outline: "2px solid rgb(220 38 38)" });
  });

  it("books a free time through the chat, and says so", () => {
    const onAsk = vi.fn();
    show(CALENDAR, { onAsk });

    fireEvent.click(within(screen.getByTestId("calendar-grid")).getByRole("button", { name: "Free" }));
    fireEvent.click(screen.getByRole("button", { name: "Book this time" }));

    expect(onAsk).toHaveBeenCalledWith(expect.stringMatching(/^Book .+, .+–.+ with anna@example.com, bob@example.com\.$/));
    expect(screen.getAllByText("Sent to the chat").length).toBeGreaterThan(0);
  });

  it("holds follow-ups while a reply is running, and says why", () => {
    show(CALENDAR, { onAsk: vi.fn(), busy: true });

    expect(screen.getByRole("button", { name: "When am I free in these days?" })).toBeDisabled();
    expect(screen.getByText("Wait for the reply to finish")).toBeInTheDocument();
  });

  it("lists events by day in the agenda view", () => {
    show(CALENDAR);

    fireEvent.click(screen.getByRole("button", { name: "Agenda" }));

    const agenda = screen.getByTestId("calendar-agenda");
    const titles = within(agenda).getAllByRole("button").map((b) => b.textContent);
    expect(titles[0]).toContain("Standup");
    expect(titles.some((t) => t?.includes("Free"))).toBe(true);
  });
});

describe("Gmail tab", () => {
  it("shows the thread list beside the open conversation", () => {
    show(MAIL);

    expect(screen.getByText("about 14 threads")).toBeInTheDocument();
    const list = screen.getByTestId("mail-threads");
    expect(within(list).getByRole("button", { current: true })).toHaveTextContent("Contract draft v2");
    expect(within(list).getByText("contract-v2.pdf")).toBeInTheDocument();

    const talk = screen.getByTestId("mail-conversation");
    expect(within(talk).getByText("1 earlier message not shown")).toBeInTheDocument();
    expect(within(talk).getByText("Here's the draft. <b>Check</b> clause 4?"), "mail is plain text").toBeInTheDocument();
    expect(within(talk).getByText(/contract-v2\.pdf/)).toBeInTheDocument();
    expect(within(talk).getAllByRole("link", { name: "Open this message" })).toHaveLength(1);
  });

  it("asks the chat to open a thread that isn't loaded", () => {
    const onAsk = vi.fn();
    show(MAIL, { onAsk });

    fireEvent.click(screen.getByRole("button", { name: /Statement of work/ }));
    fireEvent.click(screen.getByRole("button", { name: "Open the whole thread" }));

    expect(onAsk).toHaveBeenCalledWith("Open the email thread “Statement of work” from Anna.");
  });

  it("filters to unread threads", () => {
    show(MAIL);

    fireEvent.click(screen.getByRole("button", { name: "Unread" }));

    expect(within(screen.getByTestId("mail-threads")).queryByText("Statement of work")).toBeNull();
  });

  it("keeps the list and the open thread side by side, each scrolling on its own", () => {
    show(MAIL);

    expect(screen.getByTestId("mail-threads")).toHaveClass("overflow-y-auto");
    expect(screen.getByTestId("mail-pane")).toHaveClass("overflow-y-auto");
    expect(screen.queryByRole("button", { name: "All mail" }), "no back link with room for both").toBeNull();
  });

  describe("in a narrow tab", () => {
    // jsdom has no layout: give every element a narrow width for these tests.
    beforeEach(() => {
      vi.spyOn(HTMLElement.prototype, "getBoundingClientRect").mockReturnValue({ width: 400, height: 600 } as DOMRect);
    });
    afterEach(() => vi.restoreAllMocks());

    it("shows the open thread in the list's place, with a way back", () => {
      show(MAIL);

      expect(screen.queryByTestId("mail-threads")).toBeNull();
      expect(screen.getByTestId("mail-conversation")).toHaveTextContent("Contract draft v2");

      fireEvent.click(screen.getByRole("button", { name: "All mail" }));

      expect(screen.getByTestId("mail-threads")).toBeInTheDocument();
      expect(screen.queryByTestId("mail-pane")).toBeNull();
    });

    it("opens a picked thread in place of the list", () => {
      show(MAIL, { onAsk: vi.fn() });
      fireEvent.click(screen.getByRole("button", { name: "All mail" }));

      fireEvent.click(screen.getByRole("button", { name: /Statement of work/ }));

      expect(screen.queryByTestId("mail-threads")).toBeNull();
      expect(screen.getByRole("button", { name: "Open the whole thread" })).toBeInTheDocument();
      expect(screen.getByRole("button", { name: "All mail" }), "focus follows the switch").toHaveFocus();

      fireEvent.click(screen.getByRole("button", { name: "All mail" }));

      expect(screen.getByRole("button", { name: /Statement of work/ }), "focus returns to the thread").toHaveFocus();
    });
  });
});

describe("Drive tab", () => {
  it("draws files as tiles, marks a saved file and highlights the search", () => {
    show(DRIVE);

    expect(screen.getByText("Saved to your Drive.")).toBeInTheDocument();
    const tiles = screen.getByTestId("drive-files");
    expect(within(tiles).getByText("Just saved")).toBeInTheDocument();
    expect(within(tiles).getAllByText("Budget", { selector: "mark" }).length).toBeGreaterThan(0);
    expect(within(tiles).getByLabelText("Starred")).toBeInTheDocument();

    const card = screen.getByTestId("drive-file-card");
    expect(within(card).getByText(/Client A 120k/)).toBeInTheDocument();
    expect(within(card).getByText("Showing the start: 4,000 characters in all.")).toBeInTheDocument();
    expect(within(card).getByRole("link", { name: "Open" })).toHaveAttribute("href", "https://docs.google.com/document/d/f1/edit");
  });

  it("switches to a list", () => {
    show(DRIVE);

    fireEvent.click(screen.getByRole("button", { name: "List" }));

    expect(screen.getByTestId("drive-files").tagName).toBe("UL");
    expect(within(screen.getByTestId("drive-files")).getAllByRole("listitem")).toHaveLength(2);
    expect(within(screen.getByTestId("drive-files")).getAllByRole("button", { name: /Add to documents/ })).toHaveLength(2);
  });
});

describe("Drive tab: Add to documents", () => {
  // DRIVE lists "Budget notes" (f2), then "Budget 2027" (f1).
  const tile = (title: "Budget notes" | "Budget 2027") =>
    within(screen.getByTestId("drive-files")).getAllByRole("listitem")[title === "Budget notes" ? 0 : 1];

  it("adds a file: working, then in Documents with Open, and the library hears about it", async () => {
    let finish: (v: unknown) => void = () => {};
    imports.push(() => new Promise((r) => (finish = r)));
    const changed = vi.fn();
    const unsubscribe = subscribeDocumentsChanged(changed);
    const onOpenDocument = vi.fn();
    show(DRIVE, { onOpenDocument });

    const add = within(tile("Budget notes")).getByRole("button", { name: "Add to documents" });
    add.focus();
    fireEvent.click(add);

    const working = await within(tile("Budget notes")).findByRole("button", { name: "Adding… reading and parsing" });
    expect(working).toBeDisabled();
    expect(working).toHaveAttribute("aria-busy", "true");
    expect(JSON.parse(String(importCalls()[0][1]?.body))).toEqual({ fileId: "f2" });

    await act(async () => finish({ status: "imported", message: "Added to your documents.", docId: "d9", document: { originalFilename: "Budget notes.docx" } }));

    expect(within(tile("Budget notes")).getByRole("status")).toHaveTextContent(/^In Documents·Open$/);
    expect(changed).toHaveBeenCalledOnce();
    // The Add button had focus and is gone: focus lands on Open, not the page.
    expect(within(tile("Budget notes")).getByRole("button", { name: /^Open/ })).toHaveFocus();
    fireEvent.click(within(tile("Budget notes")).getByRole("button", { name: /^Open/ }));
    expect(onOpenDocument).toHaveBeenCalledWith({ id: "d9", filename: "Budget notes.docx", format: "docx" });
    unsubscribe();
  });

  it("shows files already in Documents, a kept copy too, from one request", async () => {
    copies = { f1: { docId: "d1", state: "current" }, f2: { docId: "d2", state: "kept" } };
    show(DRIVE, { onOpenDocument: vi.fn() });

    expect(await within(tile("Budget 2027")).findByText("In Documents")).toBeInTheDocument();
    expect(within(tile("Budget notes")).getByText("In Documents (kept copy)")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Add to documents" })).toBeNull();
    const asked = mockFetch.mock.calls.filter(([u]) => String(u).includes("/drive-copies"));
    expect(asked).toHaveLength(1);
    expect(decodeURIComponent(String(asked[0][0]))).toContain("fileIds=f2,f1");
  });

  it("shows a copy edited here as such, from the list and from adding it again", async () => {
    copies = { f1: { docId: "d1", state: "edited" } };
    imports.push(async () => ({ status: "edited", message: "You've changed this copy, so it no longer updates from Drive.", docId: "d2" }));
    show(DRIVE, { onOpenDocument: vi.fn() });

    expect(await within(tile("Budget 2027")).findByText("In Documents (edited here)")).toBeInTheDocument();
    fireEvent.click(within(tile("Budget notes")).getByRole("button", { name: "Add to documents" }));
    expect(await within(tile("Budget notes")).findByText("In Documents (edited here)")).toBeInTheDocument();
    expect(within(tile("Budget notes")).getByText("You've changed this copy, so it no longer updates from Drive.")).toBeInTheDocument();
  });

  it("waits for the person's approval, then tries again when they come back", async () => {
    const waiting = { status: "waiting", message: "Google asks you to approve reading this file.", approveUrl: "https://app.example.com/approve/a1" };
    imports.push(async () => waiting, async () => ({ status: "imported", message: "", docId: "d5" }));
    show(DRIVE);

    fireEvent.click(within(tile("Budget 2027")).getByRole("button", { name: "Add to documents" }));

    const approve = await within(tile("Budget 2027")).findByRole("link", { name: "Approve" });
    expect(within(tile("Budget 2027")).getByText("Waiting for your approval")).toBeInTheDocument();
    expect(within(tile("Budget 2027")).getByText(waiting.message)).toBeInTheDocument();
    expect(approve).toHaveAttribute("href", "https://app.example.com/approve/a1");
    expect(approve).toHaveAttribute("target", "_blank");
    expect(approve).toHaveAttribute("rel", "noopener noreferrer");
    expect(within(tile("Budget 2027")).queryByRole("button", { name: "Try again" })).toBeNull();

    fireEvent.click(approve);
    fireEvent.click(within(tile("Budget 2027")).getByRole("button", { name: "Try again" }));

    expect(await within(tile("Budget 2027")).findByText("In Documents")).toBeInTheDocument();
    expect(importCalls()).toHaveLength(2);
  });

  it("says why a file can't be added; only a failure offers Try again", async () => {
    imports.push(
      async () => ({ status: "refused", message: "The owner has turned off downloads for this file." }),
      async () => ({ status: "failed", message: "Couldn't reach Google Drive just now. Try again in a minute." }),
    );
    show(DRIVE);

    fireEvent.click(within(tile("Budget notes")).getByRole("button", { name: "Add to documents" }));
    const refused = await within(tile("Budget notes")).findByText("The owner has turned off downloads for this file.");
    expect(refused).toHaveClass("text-destructive");
    expect(within(tile("Budget notes")).queryByRole("button", { name: "Try again" })).toBeNull();

    fireEvent.click(within(tile("Budget 2027")).getByRole("button", { name: "Add to documents" }));
    expect(await within(tile("Budget 2027")).findByText(/Couldn't reach Google Drive/)).toHaveClass("text-destructive");
    expect(within(tile("Budget 2027")).getByRole("button", { name: "Try again" })).toBeInTheDocument();
  });

  it("offers nothing on a folder", async () => {
    show({ ...DRIVE, files: [file("dir", "Finance", { type: "Folder", mime: "application/vnd.google-apps.folder" })], file: null });
    await waitFor(() => expect(mockFetch).not.toHaveBeenCalledWith(expect.stringContaining("fileIds=dir")));
    expect(screen.queryByRole("button", { name: "Add to documents" })).toBeNull();
  });
});

it("shows the text view for a result without the data (an older chat)", () => {
  show(null);
  expect(screen.getByText("text view")).toBeInTheDocument();
});

describe("googleData helpers", () => {
  it("only lets http(s) links through", () => {
    expect(safeHref("https://meet.google.com/x")).toBe("https://meet.google.com/x");
    expect(safeHref("javascript:alert(1)")).toBeUndefined();
    expect(safeHref("data:text/html,hi")).toBeUndefined();
    expect(safeHref("")).toBeUndefined();
  });

  it("places times in the calendar's zone, across midnight too", () => {
    expect(zoned("2026-12-10T13:00:00Z", "Europe/Copenhagen")).toEqual({ day: "2026-12-10", minutes: 14 * 60 });
    const late = { start: { dateTime: "2026-12-10T23:00:00+01:00" }, end: { dateTime: "2026-12-11T01:00:00+01:00" } };
    expect(placeOnDay(late, "2026-12-10", "Europe/Copenhagen")).toEqual({ allDay: false, start: 23 * 60, end: 1440 });
    expect(placeOnDay(late, "2026-12-11", "Europe/Copenhagen")).toEqual({ allDay: false, start: 0, end: 60 });
    expect(placeOnDay({ start: { date: "2026-12-11" }, end: { date: "2026-12-12" } }, "2026-12-12")).toBeNull();
  });

  it("puts overlapping blocks side by side", () => {
    const lanes = layoutLanes([
      { start: 600, end: 660 },
      { start: 630, end: 700 },
      { start: 720, end: 750 },
    ]);
    expect(lanes.map((l) => [l.lane, l.lanes])).toEqual([[0, 2], [1, 2], [0, 1]]);
  });

  it("ignores declined and cancelled events when finding clashes", () => {
    const a = event("a", "A", "2026-12-10T14:00:00+01:00", "2026-12-10T15:00:00+01:00");
    const b = event("b", "B", "2026-12-10T14:30:00+01:00", "2026-12-10T15:30:00+01:00", { me: "declined" });
    expect(clashes([a, b] as never).size).toBe(0);
  });

  it("highlights the words searched for", () => {
    expect(highlight("Q1 budget by client", "budget")).toEqual([
      { text: "Q1 ", hit: false },
      { text: "budget", hit: true },
      { text: " by client", hit: false },
    ]);
  });
});

describe("Google Sheets tab", () => {
  const SHEETS = {
    product: "sheets",
    book: { id: "1AbC", title: "Team tracker", url: "https://docs.google.com/spreadsheets/d/1AbC/edit" },
    others: [{ id: "2XyZ", title: "Budget 2027" }],
    tabs: [
      { id: 0, title: "Log", rows: 1000, cols: 26, loaded: true },
      { id: 7, title: "Q1 budget", rows: 50, cols: 8, loaded: false },
    ],
    tab: "Log",
    grids: {
      Log: {
        origin: [0, 0],
        values: [
          ["Date", "Owner", "Done"],
          ["2026-12-01", "Ann", true],
          ["2026-12-02", "Bob", false],
          ["2026-12-03", "Cy", 2026],
        ],
      },
    },
    changed: [
      [3, 0],
      [3, 1],
      [3, 2],
    ],
    notice: "appended",
    detail: "Log!A4:C4",
  };

  it("draws the cells as a grid with column letters and row numbers, and marks what changed", () => {
    dataRoot = { google: SHEETS };
    render(<GoogleArtefactTab surfaceId="s" fallback={<p>fallback</p>} />);

    const grid = screen.getByRole("table", { name: /Log/ });
    expect(within(grid).getByRole("columnheader", { name: "C" })).toBeTruthy();
    expect(within(grid).getByRole("rowheader", { name: "4" })).toBeTruthy();
    expect(within(grid).getByRole("button", { name: "C2" }).textContent).toBe("TRUE");
    expect(within(grid).getByRole("button", { name: "C4" }).textContent).toBe("2026");
    expect(grid.querySelectorAll("td[data-changed]")).toHaveLength(3);
    expect(screen.getByRole("status").textContent).toMatch(/Added rows at Log!A4:C4.*3 cells changed/);
    expect(screen.getByRole("link", { name: /Open in Sheets/ }).getAttribute("href")).toBe(SHEETS.book.url);
  });

  it("asks about a picked cell and offers to read a tab not read yet", () => {
    dataRoot = { google: SHEETS };
    const onAsk = vi.fn();
    render(<GoogleArtefactTab surfaceId="s" fallback={null} onAsk={onAsk} />);

    fireEvent.click(screen.getByRole("button", { name: "B3" }));
    fireEvent.click(screen.getByRole("button", { name: "Ask about B3" }));
    expect(onAsk).toHaveBeenLastCalledWith(expect.stringContaining("cell B3 on the “Log” tab"));

    fireEvent.mouseDown(screen.getByRole("tab", { name: /Q1 budget/ }), { button: 0 });
    expect(screen.queryByRole("table")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Read this tab" }));
    expect(onAsk).toHaveBeenLastCalledWith("Read the “Q1 budget” tab of Team tracker.");
  });

  it("only marks changes on the tab they were made on", () => {
    dataRoot = {
      google: {
        ...SHEETS,
        tabs: SHEETS.tabs.map((x) => ({ ...x, loaded: true })),
        grids: { ...SHEETS.grids, "Q1 budget": { origin: [0, 0], values: [["Item", "Cost"]] } },
      },
    };
    render(<GoogleArtefactTab surfaceId="s" fallback={null} />);

    fireEvent.mouseDown(screen.getByRole("tab", { name: /Q1 budget/ }), { button: 0 });
    expect(screen.getByRole("table").querySelectorAll("td[data-changed]")).toHaveLength(0);
  });

  it("an unsafe spreadsheet link is not made a link", () => {
    dataRoot = { google: { ...SHEETS, book: { ...SHEETS.book, url: "javascript:alert(1)" } } };
    render(<GoogleArtefactTab surfaceId="s" fallback={null} />);
    expect(screen.queryByRole("link", { name: /Open in Sheets/ })).toBeNull();
  });

  it("keeps a reply's marks on the tab they were made on, and right-aligns numbers read back as text", () => {
    dataRoot = {
      google: {
        ...SHEETS,
        tab: "Q1 budget",
        changedTab: "Log",
        notice: "several",
        detail: "3",
        tabs: SHEETS.tabs.map((x) => ({ ...x, loaded: true })),
        grids: { ...SHEETS.grids, "Q1 budget": { origin: [0, 0], values: [["Item", "Cost"], ["Pens", "1,250.50"]] } },
      },
    };
    render(<GoogleArtefactTab surfaceId="s" fallback={null} />);

    expect(screen.getByRole("status").textContent).toMatch(/Made 3 changes in this reply/);
    expect(screen.getByRole("button", { name: "B2" }).className).toMatch(/text-right/);
    expect(screen.getByRole("table").querySelectorAll("td[data-changed]")).toHaveLength(0);
    fireEvent.mouseDown(screen.getByRole("tab", { name: /^Log/ }), { button: 0 });
    expect(screen.getByRole("table").querySelectorAll("td[data-changed]")).toHaveLength(3);
  });
});
