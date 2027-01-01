import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { DocumentDetail } from "@/hooks/useDocument";
import { DocumentHeader } from "../DocumentHeader";
import { __resetDriveChecks } from "../DriveSourceLine";
import { __resetDriveSaveGrant } from "@/lib/driveSave";
import { subscribeDocumentsChanged } from "@/lib/documentEvents";

// Save to Drive in the workbench (google-drive-import.md, "Save to Drive").

vi.mock("@/lib/apiClient", () => ({ fetchWithAuth: vi.fn() }));
import { fetchWithAuth } from "@/lib/apiClient";
const mockFetch = vi.mocked(fetchWithAuth);
const json = (body: unknown, status = 200) => ({ ok: status < 400, status, json: async () => body }) as Response;

type Route = (init?: RequestInit) => unknown | Promise<unknown>;
let routes: Record<string, Route[]> = {};
function on(key: string, ...answers: Route[]) {
  routes[key] = answers;
}
const callsTo = (key: string) => mockFetch.mock.calls.filter(([u]) => String(u).includes(key));
const grantWith = (state: string | null) => () => ({
  status: "active",
  products: [{ key: "drive", label: "Google Drive (read)", state: "active" }, ...(state ? [{ key: "drive_write", label: "Google Drive (save files)", state }] : [])],
});

beforeEach(() => {
  __resetDriveChecks();
  __resetDriveSaveGrant();
  routes = {};
  on("/integrations/google/status", grantWith("active"));
  on("/check-drive", () => ({ status: "skipped" }));
  mockFetch.mockReset();
  mockFetch.mockImplementation(async (url, init) => {
    const u = String(url);
    const key = Object.keys(routes).find((k) => u.includes(k));
    if (!key) return json({ versions: [] });
    const list = routes[key];
    const answer = list.length > 1 ? list.shift()! : list[0];
    return json(await answer(init));
  });
});

function makeDoc(over: Partial<DocumentDetail> = {}): DocumentDetail {
  return {
    id: "doc-sup",
    originalFilename: "Supplier review.docx",
    sourceFormat: "docx",
    parseStatus: "parsed",
    parseError: null,
    sourceUrl: null,
    parsedAt: "2026-12-07T10:00:00.000Z",
    updatedAt: null,
    summary: null,
    blocks: [],
    template: null,
    source: "generated",
    currentVersion: 2,
    ...over,
  };
}

const OPTIONS = (over: Record<string, unknown> = {}) => ({
  defaults: {
    title: "Supplier review.docx",
    parentId: "",
    asGoogle: false,
    canGoogle: true,
    googleKind: "Google Doc",
    fileKind: "Word file",
    saveable: true,
    ...over,
  },
  driveSave: null,
  folders: [
    { id: "root", path: [], label: "My Drive", current: false },
    { id: "fold-2027", path: ["Finance", "2027"], label: "My Drive / Finance / 2027", current: false },
  ],
});
const SAVED_LINK = {
  fileId: "gfile-1",
  viewUrl: "https://drive.google.com/file/d/gfile-1/view",
  as: "file" as const,
  title: "Supplier review.docx",
  parentId: "root",
  savedAt: new Date(Date.now() - 2 * 60_000).toISOString(),
  savedVersion: 2,
  copies: 1,
};

describe("the toolbar's Save to Drive", () => {
  it("is there when saving is granted, and points to Settings when it isn't", async () => {
    const first = render(<DocumentHeader doc={makeDoc()} />);
    expect(await screen.findByRole("button", { name: /Save to Drive/ })).toBeInTheDocument();
    first.unmount();

    __resetDriveSaveGrant();
    on("/integrations/google/status", grantWith("missing_scopes"));
    render(<DocumentHeader doc={makeDoc()} />);
    const connect = await screen.findByTestId("drive-save-connect");
    expect(connect).toHaveTextContent("Connect “Google Drive (save files)” in Settings to save here.");
    expect(within(connect).getByRole("link", { name: "Settings" })).toHaveAttribute("href", "/settings");
    expect(screen.queryByRole("button", { name: /Save to Drive/ })).toBeNull();
  });

  it("isn't there where the deployment doesn't offer it, or for a kind Drive can't take", async () => {
    on("/integrations/google/status", grantWith(null));
    const first = render(<DocumentHeader doc={makeDoc()} />);
    await waitFor(() => expect(callsTo("/integrations/google/status")).toHaveLength(1));
    expect(screen.queryByRole("button", { name: /Save to Drive/ })).toBeNull();
    expect(screen.queryByTestId("drive-save-connect")).toBeNull();
    first.unmount();

    __resetDriveSaveGrant();
    on("/integrations/google/status", grantWith("active"));
    render(<DocumentHeader doc={makeDoc({ originalFilename: "notes.zip", sourceFormat: "zip" })} />);
    await waitFor(() => expect(callsTo("/integrations/google/status")).toHaveLength(2));
    expect(screen.queryByRole("button", { name: /Save to Drive/ })).toBeNull();
  });
});

describe("the Save to Drive panel", () => {
  async function open(user: ReturnType<typeof userEvent.setup>, doc = makeDoc()) {
    const onChanged = vi.fn();
    render(<DocumentHeader doc={doc} onChanged={onChanged} />);
    // The toolbar's button (an edited copy's note has a Save to Drive too).
    await screen.findAllByRole("button", { name: /Save to Drive/ });
    await user.click(screen.getAllByRole("button", { name: /Save to Drive/ }).find((b) => b.hasAttribute("aria-expanded"))!);
    const panel = screen.getByTestId("drive-save-panel");
    await within(panel).findByRole("option", { name: "My Drive / Finance / 2027" });
    return { panel, onChanged };
  }

  it("starts from the defaults: name focused, My Drive, Word file vs Google Doc", async () => {
    const user = userEvent.setup();
    on("/drive-save", () => OPTIONS());
    const { panel } = await open(user);

    expect(within(panel).getByRole("heading", { name: "Save to Google Drive" })).toBeInTheDocument();
    const name = within(panel).getByRole("textbox", { name: "Name" });
    expect(name).toHaveValue("Supplier review.docx");
    expect(name).toHaveFocus();
    expect(within(panel).getByRole("combobox", { name: "Where" })).toHaveValue("root");
    expect(within(panel).getByRole("radio", { name: /Google Doc/ })).not.toBeChecked();
    expect(within(panel).getByRole("radio", { name: /Word file \(\.docx\)/ })).toBeChecked();
    expect(within(panel).queryByText("The original in Drive stays as it is.")).toBeNull();
  });

  it("offers the Google kind only when the document can become one, and says a Drive copy's original stays", async () => {
    const user = userEvent.setup();
    on("/drive-save", () => OPTIONS({ canGoogle: false, googleKind: "", fileKind: "PDF file" }));
    const { panel } = await open(user, makeDoc({ originalFilename: "Contract.pdf", sourceFormat: "pdf", source: "drive", sourceState: "edited" }));

    expect(within(panel).queryByRole("radio")).toBeNull();
    expect(within(panel).getByText("The original in Drive stays as it is.")).toBeInTheDocument();
  });

  it("saves: working, then Saved to Drive with Open in Drive, the document re-read", async () => {
    const user = userEvent.setup();
    let finish: (v: unknown) => void = () => {};
    on("/drive-save", () => OPTIONS());
    on("/save-to-drive", () => new Promise((r) => (finish = r)));
    const changed = vi.fn();
    const unsubscribe = subscribeDocumentsChanged(changed);
    const { panel, onChanged } = await open(user);

    await user.selectOptions(within(panel).getByRole("combobox", { name: "Where" }), "fold-2027");
    await user.click(within(panel).getByRole("radio", { name: /Google Doc/ }));
    await user.click(within(panel).getByRole("button", { name: "Save to Drive" }));

    const working = within(panel).getByRole("button", { name: "Saving to Drive…" });
    expect(working).toBeDisabled();
    expect(JSON.parse(String(callsTo("/save-to-drive")[0][1]?.body))).toEqual({ title: "Supplier review.docx", parentId: "fold-2027", asGoogle: true });

    await act(async () => finish({ status: "saved", message: "Saved to Drive.", fileId: "gfile-9", viewUrl: "https://docs.google.com/document/d/gfile-9/edit" }));

    const outcome = within(panel).getByTestId("drive-save-outcome");
    expect(outcome).toHaveTextContent(/^Saved to Drive·Open in Drive$/);
    expect(outcome).toHaveFocus();
    const link = within(outcome).getByRole("link", { name: "Open in Drive" });
    expect(link).toHaveAttribute("href", "https://docs.google.com/document/d/gfile-9/edit");
    expect(link).toHaveAttribute("rel", "noopener noreferrer");
    expect(onChanged).toHaveBeenCalledOnce();
    expect(changed).toHaveBeenCalledOnce();

    await user.click(within(panel).getByRole("button", { name: "Close" }));
    expect(screen.queryByTestId("drive-save-panel")).toBeNull();
    expect(screen.getByRole("button", { name: /Save to Drive/ })).toHaveFocus();
    unsubscribe();
  });

  it("waits for approval, then tries again once the person has approved", async () => {
    const user = userEvent.setup();
    on("/drive-save", () => OPTIONS());
    on(
      "/save-to-drive",
      () => ({ status: "waiting", message: "Google asks you to approve saving this file first.", approveUrl: "https://app.example.com/approve/s1" }),
      () => ({ status: "saved", message: "Saved to Drive.", viewUrl: "https://drive.google.com/file/d/g2/view" }),
    );
    const { panel } = await open(user);
    await user.click(within(panel).getByRole("button", { name: "Save to Drive" }));

    const outcome = await within(panel).findByTestId("drive-save-outcome");
    expect(outcome).toHaveTextContent("Waiting for your approval");
    const approve = within(outcome).getByRole("link", { name: "Approve" });
    expect(approve).toHaveAttribute("href", "https://app.example.com/approve/s1");
    expect(approve).toHaveAttribute("target", "_blank");
    fireEvent.click(approve);
    await user.click(within(outcome).getByRole("button", { name: "Try again" }));

    await waitFor(() => expect(within(panel).getByTestId("drive-save-outcome")).toHaveTextContent("Saved to Drive"));
    expect(callsTo("/save-to-drive")).toHaveLength(2);
  });

  it("shows a refusal in the error colour and keeps the form to try something else", async () => {
    const user = userEvent.setup();
    on("/drive-save", () => OPTIONS());
    on("/save-to-drive", () => ({ status: "refused", message: "This document is 12 MB; Google Drive only takes files up to 9 MB from here." }));
    const { panel } = await open(user);
    await user.click(within(panel).getByRole("button", { name: "Save to Drive" }));

    const alert = await within(panel).findByRole("alert");
    expect(alert).toHaveTextContent("This document is 12 MB; Google Drive only takes files up to 9 MB from here.");
    expect(alert).toHaveClass("text-destructive");
    expect(within(panel).getByRole("button", { name: "Save to Drive" })).toBeEnabled();
  });
});

describe("the saved line", () => {
  it("links to the saved file, and says nothing more while unchanged", async () => {
    render(<DocumentHeader doc={makeDoc({ driveSave: SAVED_LINK })} />);
    const line = screen.getByTestId("drive-saved");
    expect(line).toHaveTextContent(/^Saved to Google Drive as a Word file·2m ago·Open in Drive·Move in Drive…$/);
    expect(within(line).getByRole("link", { name: "Open in Drive" })).toHaveAttribute("href", SAVED_LINK.viewUrl);
    expect(screen.queryByText("Changed here since you saved it.")).toBeNull();
  });

  it("changed since: Update in Drive updates the same file, then re-reads the document", async () => {
    const user = userEvent.setup();
    on("/save-to-drive", () => ({ status: "updated", message: "Updated in Drive.", viewUrl: SAVED_LINK.viewUrl }));
    const onChanged = vi.fn();
    render(<DocumentHeader doc={makeDoc({ driveSave: SAVED_LINK, currentVersion: 3 })} onChanged={onChanged} />);

    expect(screen.getByText("Changed here since you saved it.")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: /Update in Drive/ }));

    expect(await screen.findByText("Updated in Drive.")).toBeInTheDocument();
    expect(JSON.parse(String(callsTo("/save-to-drive")[0][1]?.body))).toEqual({});
    expect(onChanged).toHaveBeenCalledOnce();
  });

  it("changed since, saved as a Google Doc: Google can't update it, so Save a new copy", async () => {
    const user = userEvent.setup();
    on("/save-to-drive", () => ({ status: "saved", message: "Saved to Drive.", viewUrl: "https://docs.google.com/document/d/g3/edit" }));
    const onChanged = vi.fn();
    render(<DocumentHeader doc={makeDoc({ driveSave: { ...SAVED_LINK, as: "google" }, currentVersion: 3 })} onChanged={onChanged} />);

    expect(screen.getByTestId("drive-saved")).toHaveTextContent("Saved to Google Drive as a Google Doc");
    expect(screen.getByText(/Changed here since you saved it\. Google can't update a Google Doc from here\./)).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: /Save a new copy/ }));

    expect(await screen.findByText("Saved a new copy in Drive.")).toBeInTheDocument();
    expect(JSON.parse(String(callsTo("/save-to-drive")[0][1]?.body))).toEqual({ newCopy: true });
    expect(onChanged).toHaveBeenCalledOnce();
  });

  it("uses the right noun for a spreadsheet", () => {
    render(<DocumentHeader doc={makeDoc({ originalFilename: "Pipeline.xlsx", sourceFormat: "xlsx", driveSave: { ...SAVED_LINK, as: "google" }, currentVersion: 3 })} />);
    expect(screen.getByTestId("drive-saved")).toHaveTextContent("Saved to Google Drive as a Google Sheet");
    expect(screen.getByText(/Google can't update a Google Sheet from here\./)).toBeInTheDocument();
  });
});
