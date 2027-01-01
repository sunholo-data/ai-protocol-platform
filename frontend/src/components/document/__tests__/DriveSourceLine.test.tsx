import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { DocumentDetail } from "@/hooks/useDocument";
import { DocumentHeader } from "../DocumentHeader";
import { __resetDriveChecks } from "../DriveSourceLine";
import { __resetDriveSaveGrant } from "@/lib/driveSave";

vi.mock("@/lib/apiClient", () => ({ fetchWithAuth: vi.fn() }));
import { fetchWithAuth } from "@/lib/apiClient";
const mockFetch = vi.mocked(fetchWithAuth);
const json = (body: unknown, status = 200) => ({ ok: status < 400, status, json: async () => body }) as Response;

let checkAnswer: () => Promise<unknown>;
let importAnswer: () => Promise<unknown>;
const checks = () => mockFetch.mock.calls.filter(([u]) => String(u).includes("/check-drive"));
const imports = () => mockFetch.mock.calls.filter(([u]) => String(u).includes("/import-from-drive"));

beforeEach(() => {
  __resetDriveChecks();
  __resetDriveSaveGrant();
  mockFetch.mockReset();
  checkAnswer = async () => ({ status: "skipped" });
  importAnswer = async () => ({ status: "failed", message: "no answer" });
  mockFetch.mockImplementation(async (url) => {
    const u = String(url);
    if (u.includes("/check-drive")) return json(await checkAnswer());
    if (u.includes("/import-from-drive")) return json(await importAnswer());
    if (u.includes("/drive-save")) return json({ defaults: { title: "Q1 planning notes (edited).docx", parentId: "", canGoogle: false, saveable: true }, folders: [] });
    return json({ versions: [] });
  });
});

const HOUR_S = 3600;
const nowS = () => Date.now() / 1000;

function driveDoc(over: Partial<DocumentDetail> = {}, ref: Partial<NonNullable<DocumentDetail["sourceRef"]>> = {}): DocumentDetail {
  return {
    id: "doc-q1",
    originalFilename: "Q1 planning notes.docx",
    sourceFormat: "docx",
    parseStatus: "parsed",
    parseError: null,
    sourceUrl: null,
    parsedAt: "2026-12-03T10:00:00.000Z",
    updatedAt: null,
    summary: null,
    blocks: [],
    template: null,
    source: "drive",
    driveFileId: "file-q1",
    sourceState: "current",
    sourceRef: {
      fileId: "file-q1",
      mimeType: "application/vnd.google-apps.document",
      modifiedTime: "2026-12-07T11:57:00.000Z",
      viewUrl: "https://docs.google.com/document/d/file-q1/edit",
      title: "Q1 planning notes",
      path: ["Finance"],
      checkedAt: nowS() - 3 * HOUR_S,
      checkFailedAt: null,
      approvalAskedAt: null,
      keptReason: "",
      originalModifiedTime: "",
      ...ref,
    },
    ...over,
  };
}

describe("DriveSourceLine (in the document header)", () => {
  it("checks Drive on open, then shows the update and reloads the document", async () => {
    let answer: (v: unknown) => void = () => {};
    checkAnswer = () => new Promise((r) => (answer = r));
    const onChanged = vi.fn();
    render(<DocumentHeader doc={driveDoc()} onChanged={onChanged} />);

    const line = screen.getByTestId("drive-source");
    expect(line).toHaveTextContent("From Google Drive");
    expect(line).toHaveTextContent("Checking Drive…");
    const link = screen.getByRole("link", { name: "Open in Drive" });
    expect(link).toHaveAttribute("href", "https://docs.google.com/document/d/file-q1/edit");
    expect(link).toHaveAttribute("target", "_blank");
    expect(link).toHaveAttribute("rel", "noopener noreferrer");
    expect(checks()).toHaveLength(1);
    expect(String(checks()[0][0])).toBe("/api/proxy/api/documents/doc-q1/check-drive");

    await act(async () => answer({ status: "updated", message: "Updated from Drive.", docId: "doc-q1" }));

    expect(onChanged).toHaveBeenCalledOnce();
    expect(line).toHaveTextContent("checked just now");
    const note = screen.getByText(/^Updated from Drive \(changed .+\)\. The previous version is in/);
    const toolbarHistory = screen.getAllByRole("button", { name: "History" }).find((b) => b.hasAttribute("aria-expanded"))!;
    expect(toolbarHistory).toHaveAttribute("aria-expanded", "false");
    fireEvent.click(within(note).getByRole("button", { name: "History" }));
    expect(toolbarHistory).toHaveAttribute("aria-expanded", "true");
  });

  it("shows the answer again after the header remounts, without asking Drive twice", async () => {
    checkAnswer = async () => ({ status: "updated", message: "", docId: "doc-q1" });
    const first = render(<DocumentHeader doc={driveDoc()} onChanged={vi.fn()} />);
    await screen.findByText(/^Updated from Drive/);
    first.unmount();

    render(<DocumentHeader doc={driveDoc()} onChanged={vi.fn()} />);
    expect(screen.getByText(/^Updated from Drive/)).toBeInTheDocument();
    expect(checks()).toHaveLength(1);
  });

  it("says so when Google can't be reached: this is the copy from the last check", async () => {
    checkAnswer = async () => ({ status: "failed", message: "Couldn't reach Google Drive just now." });
    render(<DocumentHeader doc={driveDoc()} />);

    expect(await screen.findByText("Couldn't check Drive just now, so this is the copy from 3h ago.")).toBeInTheDocument();
    expect(screen.getByTestId("drive-source")).toHaveTextContent("checked 3h ago");
  });

  it("says Google wants an approval when the check comes back needing one", async () => {
    checkAnswer = async () => ({ status: "unchanged", message: "Couldn't check Drive.", needsApproval: true });
    render(<DocumentHeader doc={driveDoc()} />);

    expect(
      await screen.findByText("Couldn't check Drive: Google asks for your approval first. Add it again from the Drive tab to approve."),
    ).toBeInTheDocument();
  });

  it("says Google wants an approval, from the record, when the check was skipped", async () => {
    const asked = nowS() - HOUR_S;
    render(<DocumentHeader doc={driveDoc({}, { checkedAt: asked, approvalAskedAt: asked })} />);

    expect(
      await screen.findByText("Couldn't check Drive: Google asks for your approval first. Add it again from the Drive tab to approve."),
    ).toBeInTheDocument();
  });

  it("a kept copy says it no longer updates, and isn't checked", async () => {
    render(<DocumentHeader doc={driveDoc({ sourceState: "kept" })} />);

    const line = screen.getByTestId("drive-source");
    expect(within(line).getByRole("status")).toHaveTextContent(/^Copied from Google Drive·no longer in Drive for you·your copy from (3 Dec|Dec 3)$/);
    expect(screen.queryByRole("link", { name: "Open in Drive" })).toBeNull();
    expect(screen.getByText(/^You no longer have access to this file in Drive\. This is your copy from (3 Dec|Dec 3); you and the assistant can still read it, but it won't update\.$/)).toBeInTheDocument();
    await waitFor(() => expect(checks()).toHaveLength(0));
  });

  it("a copy that loses access during the check turns into a kept copy", async () => {
    checkAnswer = async () => ({ status: "kept", message: "No longer in Drive for you.", docId: "doc-q1" });
    render(<DocumentHeader doc={driveDoc()} />);

    expect(await screen.findByText(/^You no longer have access to this file in Drive/)).toBeInTheDocument();
    expect(screen.getByTestId("drive-source")).toHaveTextContent(/^Copied from Google Drive/);
  });

  it("draws nothing, and checks nothing, for a document that didn't come from Drive", async () => {
    render(<DocumentHeader doc={driveDoc({ source: "uploaded", sourceRef: undefined, sourceState: undefined })} />);
    expect(screen.queryByTestId("drive-source")).toBeNull();
    await waitFor(() => expect(checks()).toHaveLength(0));
  });

  describe("a copy edited here", () => {
    const editedAt = "2026-12-07T09:00:00.000Z";

    it("says it no longer follows Drive, without a Checking line, and still checks once", async () => {
      checkAnswer = async () => ({ status: "edited", message: "You've changed this copy, so it no longer updates from Drive.", docId: "doc-q1" });
      render(<DocumentHeader doc={driveDoc({ sourceState: "edited", driveEditedAt: editedAt })} />);

      const line = within(screen.getByTestId("drive-source")).getByRole("status");
      expect(line).toHaveTextContent(/^From Google Drive·edited here·Open original in Drive$/);
      expect(within(line).getByRole("link", { name: "Open original in Drive" })).toHaveAttribute(
        "href",
        "https://docs.google.com/document/d/file-q1/edit",
      );
      expect(
        screen.getByText((_, el) =>
          el?.tagName === "P" &&
          el.textContent ===
            "You've changed this copy, so it no longer updates from Drive. Save to Drive to keep your changes there; the original stays as it is.",
        ),
      ).toBeInTheDocument();
      await waitFor(() => expect(checks()).toHaveLength(1));
      expect(screen.queryByTestId("drive-original-changed")).toBeNull();
    });

    it("its Save to Drive opens the toolbar's panel, name field focused", async () => {
      render(<DocumentHeader doc={driveDoc({ sourceState: "edited", driveEditedAt: editedAt })} />);
      const note = await screen.findByText(/^You've changed this copy/);
      fireEvent.click(await within(note).findByRole("button", { name: "Save to Drive" }));

      const panel = screen.getByTestId("drive-save-panel");
      expect(within(panel).getByRole("textbox", { name: "Name" })).toHaveFocus();
      expect(await within(panel).findByDisplayValue("Q1 planning notes (edited).docx")).toBeInTheDocument();
    });

    it("when the original changed too, offers Drive's version: working, then updated and re-read", async () => {
      checkAnswer = async () => ({ status: "edited", message: "The original also changed in Drive.", docId: "doc-q1", originalChanged: true });
      let finish: (v: unknown) => void = () => {};
      importAnswer = () => new Promise((r) => (finish = r));
      const onChanged = vi.fn();
      render(<DocumentHeader doc={driveDoc({ sourceState: "edited", driveEditedAt: editedAt })} onChanged={onChanged} />);

      const changed = await screen.findByTestId("drive-original-changed");
      expect(changed).toHaveTextContent(/^The original also changed in Drive\. Your copy keeps your edit\./);
      fireEvent.click(within(changed).getByRole("button", { name: "Use Drive's version" }));

      expect(within(changed).getByRole("button", { name: "Bringing in Drive's version…" })).toBeDisabled();
      expect(JSON.parse(String(imports()[0][1]?.body))).toEqual({ fileId: "file-q1", useDriveVersion: true });

      await act(async () => finish({ status: "updated", message: "Updated from Drive.", docId: "doc-q1" }));

      expect(onChanged).toHaveBeenCalledOnce();
      expect(screen.getByText(/^Updated from Drive \(changed .+\)\. The previous version is in/)).toBeInTheDocument();
      expect(screen.queryByTestId("drive-original-changed")).toBeNull();
    });

    it("reads an original change from the record too, with its time; a failure says why and offers Try again", async () => {
      importAnswer = async () => ({ status: "failed", message: "Couldn't reach Google Drive just now. Try again in a minute." });
      render(
        <DocumentHeader
          doc={driveDoc({ sourceState: "edited", driveEditedAt: editedAt }, { originalModifiedTime: "2026-12-07T15:10:00.000Z" })}
        />,
      );

      const changed = screen.getByTestId("drive-original-changed");
      expect(changed).toHaveTextContent(/^The original also changed in Drive \(.+\)\. Your copy keeps your edit\./);
      fireEvent.click(within(changed).getByRole("button", { name: "Use Drive's version" }));

      expect(await within(changed).findByRole("alert")).toHaveTextContent("Couldn't reach Google Drive just now. Try again in a minute.");
      expect(within(changed).getByRole("button", { name: "Try again" })).toBeInTheDocument();
    });
  });
});
