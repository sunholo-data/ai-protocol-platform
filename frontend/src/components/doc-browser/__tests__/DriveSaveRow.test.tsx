import { fireEvent, render as rtlRender, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { Folder, ParsedDocument } from "@/hooks/useDocBrowser";
import { DocListFolder } from "../DocListFolder";
import { DocListItem } from "../DocListItem";
import { DOC_DRAG_TYPE } from "../folderActions";
import { ConfirmProvider } from "@/components/ui/confirm";

// A saved document's Drive file from the sidebar (google-drive-import.md, decision 8),
// and edited Drive copies.

const render = (ui: React.ReactElement) => rtlRender(ui, { wrapper: ConfirmProvider });

vi.mock("@/lib/apiClient", () => ({ fetchWithAuth: vi.fn() }));
vi.mock("@/components/document/DocumentPreview", () => ({
  DocumentPreview: ({ children }: { children: React.ReactNode }) => <>{children}</>,
}));
import { fetchWithAuth } from "@/lib/apiClient";
const mockFetch = vi.mocked(fetchWithAuth);
const json = (body: unknown, status = 200) => ({ ok: status < 400, status, json: async () => body }) as Response;

type Route = (init?: RequestInit) => unknown;
let routes: Record<string, Route[]> = {};
/** Answer calls whose URL contains `key`, in order (the last answer repeats). */
function on(key: string, ...answers: Route[]) {
  routes[key] = answers;
}
const callsTo = (key: string) => mockFetch.mock.calls.filter(([u]) => String(u).includes(key));

beforeEach(() => {
  routes = {};
  mockFetch.mockReset();
  mockFetch.mockImplementation(async (url, init) => {
    const u = String(url);
    const key = Object.keys(routes).find((k) => u.includes(k));
    if (!key) return json({}, 404);
    const list = routes[key];
    const answer = list.length > 1 ? list.shift()! : list[0];
    const body = answer(init);
    return body instanceof Response || (body && typeof body === "object" && "ok" in body) ? (body as Response) : json(body);
  });
});

const FOLDERS = [
  { id: "root", path: [], label: "My Drive", current: false },
  { id: "fold-reports", path: ["Reports"], label: "My Drive / Reports", current: true },
  { id: "fold-2027", path: ["Finance", "2027"], label: "My Drive / Finance / 2027", current: false },
];
const OPTIONS = {
  defaults: { title: "Supplier review.docx", parentId: "fold-reports", asGoogle: false, canGoogle: true, googleKind: "Google Doc", fileKind: "Word file", saveable: true },
  driveSave: { fileId: "gfile-1", viewUrl: "https://drive.google.com/file/d/gfile-1/view", as: "file", title: "Supplier review.docx", parentId: "fold-reports", savedAt: "2026-12-07T10:00:00Z", savedVersion: 2, copies: 1 },
  folders: FOLDERS,
};

const saved: ParsedDocument = {
  id: "d-sup",
  originalFilename: "Supplier review.docx",
  sourceFormat: "docx",
  parseStatus: "parsed",
  parseError: null,
  folderId: "f-reports",
  userId: "u1",
  blockCount: 5,
  hasA2ui: false,
  source: "generated",
  driveSave: {
    fileId: "gfile-1",
    viewUrl: "https://drive.google.com/file/d/gfile-1/view",
    as: "file",
    title: "Supplier review.docx",
    parentId: "fold-reports",
    savedAt: "2026-12-07T10:00:00Z",
    savedVersion: 2,
    copies: 1,
  },
};
const other: Folder = { id: "f-other", name: "Contracts", userId: "u1", docCount: 1, parsedCount: 1 };

async function openMenu(user: ReturnType<typeof userEvent.setup>) {
  await user.click(screen.getByRole("button", { name: "Document actions" }));
}

describe("the ··· menu of a document saved to Drive", () => {
  it("names the Drive file and offers Move in Drive…, Open in Drive and the bin", async () => {
    const user = userEvent.setup();
    render(<DocListItem doc={saved} onClick={vi.fn()} moveTargets={[other]} />);
    await openMenu(user);

    expect(await screen.findByText("Saved to Drive: Supplier review.docx")).toBeInTheDocument();
    expect(screen.getByRole("menuitem", { name: "Move in Drive…" })).toBeInTheDocument();
    const open = screen.getByRole("menuitem", { name: /Open in Drive/ });
    expect(open).toHaveAttribute("href", "https://drive.google.com/file/d/gfile-1/view");
    expect(open).toHaveAttribute("target", "_blank");
    expect(open).toHaveAttribute("rel", "noopener noreferrer");
    expect(screen.getByRole("menuitem", { name: "Move the Drive file to the bin" })).toHaveClass("text-destructive");
    // A saved document is the person's own: it moves and renames here as before.
    expect(screen.getByRole("menuitem", { name: "Rename" })).toBeInTheDocument();
  });

  it("has no Drive section for a document that wasn't saved", async () => {
    const user = userEvent.setup();
    render(<DocListItem doc={{ ...saved, driveSave: undefined }} onClick={vi.fn()} />);
    await openMenu(user);
    await screen.findByRole("menuitem", { name: "Delete" });
    expect(screen.queryByRole("menuitem", { name: "Move in Drive…" })).toBeNull();
  });

  it("Move in Drive… picks a folder, the current one marked, and moves the file there", async () => {
    const user = userEvent.setup();
    on("/drive-save", () => OPTIONS);
    on("/move-in-drive", () => ({ status: "moved", message: "Moved in Drive.", driveSave: { ...OPTIONS.driveSave, parentId: "fold-2027" } }));
    render(<DocListItem doc={saved} onClick={vi.fn()} />);
    await openMenu(user);
    await user.click(await screen.findByRole("menuitem", { name: "Move in Drive…" }));

    const picker = await screen.findByRole("group", { name: "Move “Supplier review.docx” in Drive" });
    const now = await within(picker).findByRole("radio", { name: /My Drive \/ Reports/ });
    expect(now).toBeChecked();
    expect(now).toHaveFocus();
    expect(within(picker).getByText("(now)")).toBeInTheDocument();
    expect(within(picker).getByRole("button", { name: "Move" }), "already there").toBeDisabled();

    await user.click(within(picker).getByRole("radio", { name: /Finance \/ 2027/ }));
    await user.click(within(picker).getByRole("button", { name: "Move" }));

    expect(await within(picker).findByText("Moved to Finance / 2027 in Drive")).toBeInTheDocument();
    expect(within(picker).getByRole("link", { name: "Open" })).toHaveAttribute("href", "https://drive.google.com/file/d/gfile-1/view");
    expect(JSON.parse(String(callsTo("/move-in-drive")[0][1]?.body))).toEqual({ parentId: "fold-2027" });
    expect(String(callsTo("/move-in-drive")[0][0])).toBe("/api/proxy/api/documents/d-sup/move-in-drive");

    await user.click(within(picker).getByRole("button", { name: "Close" }));
    expect(screen.queryByRole("group", { name: /in Drive$/ })).toBeNull();
    expect(screen.getByRole("button", { name: "Document actions" })).toHaveFocus();
  });

  it("binning the Drive file usually waits for approval, then tries again", async () => {
    const user = userEvent.setup();
    on(
      "/trash-in-drive",
      () => ({ status: "waiting", message: "Google asks you to approve moving the Drive file to the bin first.", approveUrl: "https://app.example.com/approve/b1" }),
      () => ({ status: "trashed", message: "Moved the Drive file to the bin. The document here stays." }),
    );
    render(<DocListItem doc={saved} onClick={vi.fn()} />);
    await openMenu(user);
    await user.click(await screen.findByRole("menuitem", { name: "Move the Drive file to the bin" }));

    const feedback = await screen.findByTestId("drive-trash-feedback");
    await within(feedback).findByText("Waiting for your approval");
    const approve = within(feedback).getByRole("link", { name: "Approve" });
    expect(approve).toHaveAttribute("href", "https://app.example.com/approve/b1");
    expect(approve).toHaveAttribute("target", "_blank");
    expect(within(feedback).queryByRole("button", { name: "Try again" })).toBeNull();

    fireEvent.click(approve);
    await user.click(within(feedback).getByRole("button", { name: "Try again" }));
    expect(await screen.findByText("Moved the Drive file to the bin. The document here stays.")).toBeInTheDocument();
    expect(callsTo("/trash-in-drive")).toHaveLength(2);
  });
});

describe("renaming a document saved to Drive", () => {
  async function rename(user: ReturnType<typeof userEvent.setup>, to: string) {
    await openMenu(user);
    await user.click(await screen.findByRole("menuitem", { name: "Rename" }));
    const input = screen.getByRole("textbox", { name: "Document name" });
    await user.clear(input);
    await user.type(input, `${to}{Enter}`);
  }

  it("says the Drive file was renamed too", async () => {
    const user = userEvent.setup();
    on("/documents/d-sup", () => ({ ...saved, originalFilename: "Supplier review final.docx", driveRename: { status: "renamed", message: "Renamed in Drive too." } }));
    render(<DocListItem doc={saved} onClick={vi.fn()} />);
    await rename(user, "Supplier review final.docx");

    expect(await screen.findByTestId("drive-rename-feedback")).toHaveTextContent("Renamed in Drive too.");
    expect(screen.getByTestId("drive-rename-feedback")).toHaveAttribute("role", "status");
  });

  it("says when Drive couldn't follow, and Try again sends the rename again", async () => {
    const user = userEvent.setup();
    on(
      "/documents/d-sup",
      () => ({ ...saved, originalFilename: "Supplier review final.docx", driveRename: { status: "failed", message: "Renamed here; couldn't rename it in Drive: Google didn't answer." } }),
      () => ({ ...saved, originalFilename: "Supplier review final.docx", driveRename: { status: "renamed", message: "Renamed in Drive too." } }),
    );
    render(<DocListItem doc={saved} onClick={vi.fn()} />);
    await rename(user, "Supplier review final.docx");

    const feedback = await screen.findByTestId("drive-rename-feedback");
    expect(feedback).toHaveTextContent("Renamed here; couldn't rename it in Drive: Google didn't answer.");
    expect(feedback).toHaveClass("text-amber-700");
    await user.click(within(feedback).getByRole("button", { name: "Try again" }));

    await waitFor(() => expect(screen.getByTestId("drive-rename-feedback")).toHaveTextContent("Renamed in Drive too."));
    const patches = callsTo("/documents/d-sup");
    expect(patches).toHaveLength(2);
    expect(JSON.parse(String(patches[1][1]?.body))).toEqual({ filename: "Supplier review final.docx" });
  });
});

describe("an edited Drive copy in the list", () => {
  const edited: ParsedDocument = { ...saved, driveSave: undefined, source: "drive", driveFileId: "file-q1", sourceState: "edited" };

  it("is marked edited", () => {
    render(<DocListItem doc={edited} onClick={vi.fn()} />);
    const label = screen.getByText("edited");
    expect(label).toHaveAttribute("title", "Changed here: no longer updates from Drive");
    expect(label).toHaveTextContent("edited: Changed here: no longer updates from Drive");
  });

  it("can be moved and renamed: it's the person's own now", async () => {
    const user = userEvent.setup();
    render(<DocListItem doc={edited} onClick={vi.fn()} moveTargets={[other]} />);
    await openMenu(user);
    expect(await screen.findByRole("menuitem", { name: "Rename" })).toBeInTheDocument();
    expect(screen.getByRole("menuitem", { name: "Move to Contracts" })).toBeInTheDocument();
  });
});

describe("dropping a saved document into the Google Drive folder", () => {
  function drop(folderName: string, payload: Record<string, unknown>) {
    const folder: Folder = { id: "f-target", name: folderName, userId: "u1", docCount: 0, parsedCount: 0 };
    const { container } = render(
      <DocListFolder folder={folder} documents={[]} isActive={false} onSelect={vi.fn()} onDocClick={vi.fn()} folders={[folder]} />,
    );
    const target = container.firstElementChild as HTMLElement;
    const dataTransfer = { types: [DOC_DRAG_TYPE], getData: (t: string) => (t === DOC_DRAG_TYPE ? JSON.stringify(payload) : ""), dropEffect: "none" };
    fireEvent.dragOver(target, { dataTransfer });
    fireEvent.drop(target, { dataTransfer });
  }

  it("asks whether to move the Drive file to the matching Drive folder, and does", async () => {
    const user = userEvent.setup();
    on("/documents/d-sup/drive-save", () => OPTIONS);
    on("/documents/d-sup/move-in-drive", () => ({ status: "moved", message: "Moved in Drive.", driveSave: OPTIONS.driveSave }));
    on("/documents/d-sup", () => ({ ...saved, folderId: "f-target" }));
    drop("Google Drive/Finance/2027", { id: "d-sup", folderId: "f-reports", savedToDrive: true });

    const ask = await screen.findByTestId("drive-drop-question");
    expect(ask).toHaveTextContent("Moved here. Also move the Drive file to Finance / 2027?");
    expect(JSON.parse(String(callsTo("/documents/d-sup")[0][1]?.body))).toEqual({ folder_id: "f-target" });
    await user.click(within(ask).getByRole("button", { name: "Move it in Drive too" }));

    expect(await within(ask).findByText("Moved to Finance / 2027 in Drive")).toBeInTheDocument();
    expect(JSON.parse(String(callsTo("/move-in-drive")[0][1]?.body))).toEqual({ parentId: "fold-2027" });
  });

  it("Leave it leaves the Drive file where it is", async () => {
    const user = userEvent.setup();
    on("/documents/d-sup/drive-save", () => OPTIONS);
    on("/documents/d-sup", () => ({ ...saved, folderId: "f-target" }));
    drop("Google Drive/Finance/2027", { id: "d-sup", folderId: "f-reports", savedToDrive: true });

    await user.click(within(await screen.findByTestId("drive-drop-question")).getByRole("button", { name: "Leave it" }));
    expect(screen.queryByTestId("drive-drop-question")).toBeNull();
    expect(callsTo("/move-in-drive")).toHaveLength(0);
  });

  it("doesn't ask when no Drive folder matches, or the document wasn't saved to Drive", async () => {
    on("/documents/d-sup/drive-save", () => OPTIONS);
    on("/documents/d-sup", () => ({ ...saved, folderId: "f-target" }));
    drop("Google Drive/Shared with me", { id: "d-sup", folderId: "f-reports", savedToDrive: true });
    await waitFor(() => expect(callsTo("/drive-save")).toHaveLength(1));
    expect(screen.queryByTestId("drive-drop-question")).toBeNull();

    drop("Google Drive/Finance/2027", { id: "d-sup", folderId: "f-reports" });
    await waitFor(() => expect(callsTo("/documents/d-sup").filter(([, i]) => i?.method === "PATCH")).toHaveLength(2));
    expect(callsTo("/drive-save")).toHaveLength(1);
    expect(screen.queryByTestId("drive-drop-question")).toBeNull();
  });
});
