import { render as rtlRender, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { Folder, ParsedDocument, useDocBrowser } from "@/hooks/useDocBrowser";
import { DocListItem } from "../DocListItem";
import { DocListView } from "../DocListView";
import { ConfirmProvider } from "@/components/ui/confirm";

// The "Google Drive" folder in Files → Browse all folders (google-drive-import.md, "In the sidebar").

const render = (ui: React.ReactElement) => rtlRender(ui, { wrapper: ConfirmProvider });

vi.mock("@/lib/apiClient", () => ({ fetchWithAuth: vi.fn() }));
vi.mock("@/components/document/DocumentPreview", () => ({
  DocumentPreview: ({ children }: { children: React.ReactNode }) => <>{children}</>,
}));
type State = ReturnType<typeof useDocBrowser>;
let hookState: State;
vi.mock("@/hooks/useDocBrowser", () => ({ useDocBrowser: () => hookState }));

import { fetchWithAuth } from "@/lib/apiClient";
const mockFetch = vi.mocked(fetchWithAuth);
const json = (body: unknown, status = 200) => ({ ok: status < 400, status, json: async () => body }) as Response;

const SYNCED = [
  { kind: "github", prefix: "docs", projectId: "p1", projectName: "Alpha", repo: "example-org/app", sourceId: "s1" },
  { kind: "drive", prefix: "Google Drive", projectId: "", projectName: "", repo: "", sourceId: "" },
];

const folder = (id: string, name: string, docCount = 1): Folder => ({ id, name, userId: "u1", docCount, parsedCount: docCount });

function state(over: Partial<State> = {}): State {
  return {
    folders: [folder("f-fin", "Google Drive/Finance", 2), folder("f-docs", "docs", 3)],
    activeFolderId: null,
    documents: [],
    searchQuery: "",
    filteredDocuments: [],
    setActiveFolderId: vi.fn(),
    setSearchQuery: vi.fn(),
    loading: false,
    error: null,
    retry: vi.fn(),
    ...over,
  };
}

beforeEach(() => {
  hookState = state();
  mockFetch.mockReset();
  mockFetch.mockImplementation(async (url) => (String(url).includes("/sources/synced-folders") ? json({ synced: SYNCED }) : json({}, 404)));
});

describe("the Google Drive folder", () => {
  it("wears a Drive mark, while a GitHub folder keeps the GitHub one", async () => {
    render(<DocListView uid="u1" onAsk={vi.fn()} />);

    expect(await screen.findByRole("img", { name: "Mirrors your Google Drive · can't be renamed" })).toBeInTheDocument();
    expect(screen.getByRole("img", { name: "Synced from GitHub (example-org/app) into Alpha · can't be renamed" })).toBeInTheDocument();
  });

  it("starts with “Add from Google Drive”, which asks the chat for the Drive tab", async () => {
    const user = userEvent.setup();
    const onAsk = vi.fn();
    render(<DocListView uid="u1" onAsk={onAsk} />);
    await screen.findByRole("img", { name: /Mirrors your Google Drive/ });

    await user.click(screen.getByRole("button", { name: /^Google Drive/ }));
    const add = screen.getByRole("button", { name: "Add from Google Drive" });
    // The first row inside the folder, above its subfolders.
    const rows = within(add.closest(".ml-5") as HTMLElement).getAllByRole("button");
    expect(rows[0]).toBe(add);
    expect(rows[1]).toHaveAccessibleName(/^Finance/);

    await user.click(add);
    expect(onAsk).toHaveBeenCalledWith("Show my recent Google Drive files.");
    expect(screen.getByText("Asked in the chat")).toBeInTheDocument();

    // Only the top folder has it.
    await user.click(screen.getByRole("button", { name: /^Finance/ }));
    expect(screen.getAllByRole("button", { name: "Add from Google Drive" })).toHaveLength(1);
  });

  it("waits while a reply is running", async () => {
    const user = userEvent.setup();
    render(<DocListView uid="u1" onAsk={vi.fn()} askBusy />);
    await screen.findByRole("img", { name: /Mirrors your Google Drive/ });
    await user.click(screen.getByRole("button", { name: /^Google Drive/ }));

    const add = screen.getByRole("button", { name: "Add from Google Drive" });
    expect(add).toBeDisabled();
    expect(add).toHaveAttribute("title", "Wait for the reply to finish");
  });
});

describe("a Drive copy in the list", () => {
  const base: ParsedDocument = {
    id: "d-q1",
    originalFilename: "Q1 planning notes.docx",
    sourceFormat: "docx",
    parseStatus: "parsed",
    parseError: null,
    folderId: "f-fin",
    userId: "u1",
    blockCount: 4,
    hasA2ui: false,
    source: "drive",
    driveFileId: "file-q1",
    sourceState: "current",
  };
  const moveTargets = [folder("f-other", "Contracts")];
  const dot = () => screen.queryByRole("img", { name: "Updated from Drive since you last opened it" });

  it("has a blue dot when Drive brought a newer version in since it was last opened", () => {
    const { rerender } = render(
      <DocListItem doc={{ ...base, driveUpdatedAt: "2026-12-07T10:00:00Z", driveSeenAt: "2026-12-06T10:00:00Z" }} onClick={vi.fn()} />,
    );
    expect(dot()).toBeInTheDocument();

    rerender(<DocListItem doc={{ ...base, driveUpdatedAt: "2026-12-07T10:00:00Z" }} onClick={vi.fn()} />);
    expect(dot(), "never opened since").toBeInTheDocument();

    rerender(<DocListItem doc={{ ...base, driveUpdatedAt: "2026-12-07T10:00:00Z", driveSeenAt: "2026-12-07T11:00:00Z" }} onClick={vi.fn()} />);
    expect(dot(), "opened since").toBeNull();

    rerender(<DocListItem doc={base} onClick={vi.fn()} />);
    expect(dot(), "never updated").toBeNull();
  });

  it("a kept copy says so", () => {
    render(<DocListItem doc={{ ...base, sourceState: "kept" }} onClick={vi.fn()} />);
    const label = screen.getByText("kept copy");
    expect(label).toHaveAttribute("title", "No longer in Drive for you: your copy, not updating");
    expect(label).toHaveTextContent("kept copy: No longer in Drive for you: your copy, not updating");
  });

  it("offers no move or rename for a copy that follows Drive", async () => {
    const user = userEvent.setup();
    render(<DocListItem doc={base} onClick={vi.fn()} moveTargets={moveTargets} />);
    await user.click(screen.getByRole("button", { name: "Document actions" }));

    await screen.findByRole("menuitem", { name: "Delete" });
    expect(screen.queryByRole("menuitem", { name: "Rename" })).toBeNull();
    expect(screen.queryByRole("menuitem", { name: "Move to Contracts" })).toBeNull();
    expect(screen.queryByText("Move to…")).toBeNull();
  });

  it("keeps move and rename for a kept copy: it's the person's own now", async () => {
    const user = userEvent.setup();
    render(<DocListItem doc={{ ...base, sourceState: "kept" }} onClick={vi.fn()} moveTargets={moveTargets} />);
    await user.click(screen.getByRole("button", { name: "Document actions" }));

    expect(await screen.findByRole("menuitem", { name: "Rename" })).toBeInTheDocument();
    expect(screen.getByRole("menuitem", { name: "Move to Contracts" })).toBeInTheDocument();
  });
});
