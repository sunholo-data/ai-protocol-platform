// Settings → Google: files with a Google "always allow", or blocked (google-per-file-approvals.md).

import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { GoogleFileChoices, fileLink, type FileChoice } from "../GoogleFileChoices";

const fetchWithAuth = vi.fn();
vi.mock("@/lib/apiClient", () => ({ fetchWithAuth: (...args: unknown[]) => fetchWithAuth(...args) }));

const URL = "/api/proxy/api/integrations/google/files";

function json(status: number, body: unknown) {
  return { ok: status >= 200 && status < 300, status, json: async () => body } as Response;
}

const allowed: FileChoice = {
  fileId: "sheet-1",
  title: "Team tracker",
  serverId: "google-sheets",
  state: "allowed",
  allowedUntil: Date.UTC(2027, 2, 6) / 1000,
  decidedAt: Date.UTC(2026, 11, 6) / 1000,
};

describe("GoogleFileChoices", () => {
  beforeEach(() => fetchWithAuth.mockReset());

  it("shows nothing when no file has been decided about", async () => {
    fetchWithAuth.mockResolvedValue(json(200, { files: [] }));
    const { container } = render(<GoogleFileChoices />);
    await waitFor(() => expect(fetchWithAuth).toHaveBeenCalledWith(URL));
    expect(container).toBeEmptyDOMElement();
  });

  it("lists an allowed file with its date, links it, and offers Block", async () => {
    fetchWithAuth.mockResolvedValue(json(200, { files: [allowed] }));
    render(<GoogleFileChoices />);

    const link = await screen.findByRole("link", { name: "Team tracker" });
    expect(link).toHaveAttribute("href", "https://docs.google.com/spreadsheets/d/sheet-1/edit");
    expect(screen.getByText(/always allowed until/i)).toHaveTextContent("2027");
    expect(screen.getByRole("button", { name: "Block" })).toBeEnabled();
  });

  it("blocks a file and shows it as blocked", async () => {
    fetchWithAuth
      .mockResolvedValueOnce(json(200, { files: [allowed] }))
      .mockResolvedValueOnce(json(200, { ...allowed, state: "blocked" }));
    render(<GoogleFileChoices />);

    fireEvent.click(await screen.findByRole("button", { name: "Block" }));

    expect(await screen.findByText("Blocked")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Unblock" })).toBeEnabled();
    const [url, init] = fetchWithAuth.mock.calls[1];
    expect(url).toBe(`${URL}/sheet-1`);
    expect(JSON.parse(init.body)).toEqual({ blocked: true });
  });

  it("says so when blocking fails, and keeps the row as it was", async () => {
    fetchWithAuth.mockResolvedValueOnce(json(200, { files: [allowed] })).mockResolvedValueOnce(json(500, {}));
    render(<GoogleFileChoices />);

    fireEvent.click(await screen.findByRole("button", { name: "Block" }));

    expect(await screen.findByRole("alert")).toHaveTextContent(/couldn't block/i);
    expect(screen.getByRole("button", { name: "Block" })).toBeInTheDocument();
  });

  it("says so when the list can't load, with a retry", async () => {
    fetchWithAuth.mockResolvedValueOnce(json(500, {})).mockResolvedValueOnce(json(200, { files: [allowed] }));
    render(<GoogleFileChoices />);

    fireEvent.click(await screen.findByRole("button", { name: /try again/i }));

    expect(await screen.findByRole("link", { name: "Team tracker" })).toBeInTheDocument();
  });

  it("links Drive files to Drive", () => {
    expect(fileLink({ fileId: "f 1", serverId: "google-drive" })).toBe("https://drive.google.com/file/d/f%201/view");
  });
});
