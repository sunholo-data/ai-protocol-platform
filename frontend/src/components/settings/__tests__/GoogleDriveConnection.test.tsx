// Settings → Connected accounts → Google account.
//
// Deliberately thin (THIN CLIENT, FAT PROTOCOL): status from the backend, two
// buttons, and a visible message for EVERY outcome — the backend's callback
// redirect codes, connect refusals (403 unverified email / 503 not configured),
// and a revocation that failed at Google (NEVER SILENT).

import { act, fireEvent, render, renderHook, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { GoogleDriveConnection, useGoogleOffered } from "../GoogleDriveConnection";

const fetchWithAuth = vi.fn();
vi.mock("@/lib/apiClient", () => ({ fetchWithAuth: (...args: unknown[]) => fetchWithAuth(...args) }));
// The files list has its own tests (GoogleFileChoices.test.tsx) and its own fetch.
vi.mock("../GoogleFileChoices", () => ({ GoogleFileChoices: () => null }));

const STATUS = "/api/proxy/api/integrations/google/status";
const CONNECT = "/api/proxy/api/integrations/google/connect";
const ROOT = "/api/proxy/api/integrations/google";

function json(status: number, body: unknown) {
  return { ok: status >= 200 && status < 300, status, json: async () => body } as Response;
}

const notConnected = { connected: false, googleEmail: null, scopes: [], status: "not_connected" };
const active = {
  connected: true,
  googleEmail: "alice@example.com",
  scopes: ["openid", "https://www.googleapis.com/auth/drive.readonly"],
  status: "active",
  products: [{ key: "drive", label: "Google Drive (read)", state: "active" }],
};
const partlyGranted = {
  ...active,
  products: [
    { key: "drive", label: "Google Drive (read)", state: "active" },
    { key: "calendar", label: "Google Calendar", state: "missing_scopes" },
  ],
};

describe("GoogleDriveConnection", () => {
  beforeEach(() => fetchWithAuth.mockReset());

  it("shows a loading state before the status arrives", async () => {
    // Held open, then released — a never-settling promise here stalls the NEXT test in this file.
    let release: (r: Response) => void = () => {};
    fetchWithAuth.mockReturnValue(new Promise<Response>((resolve) => (release = resolve)));
    render(<GoogleDriveConnection />);

    expect(screen.getByText(/checking/i)).toBeInTheDocument();

    release(json(200, notConnected));
    expect(await screen.findByText(/not connected/i)).toBeInTheDocument();
  });

  it("offers Connect when not connected", async () => {
    fetchWithAuth.mockResolvedValue(json(200, notConnected));
    render(<GoogleDriveConnection />);

    expect(await screen.findByRole("button", { name: /connect google/i })).toBeEnabled();
    expect(screen.getByText(/not connected/i)).toBeInTheDocument();
    expect(fetchWithAuth).toHaveBeenCalledWith(STATUS);
  });

  it("Connect fetches the consent URL and navigates the browser to it", async () => {
    const navigate = vi.fn();
    fetchWithAuth.mockResolvedValueOnce(json(200, notConnected));
    fetchWithAuth.mockResolvedValueOnce(json(200, { authUrl: "https://accounts.google.com/o/oauth2/v2/auth?x=1" }));
    render(<GoogleDriveConnection navigate={navigate} />);

    fireEvent.click(await screen.findByRole("button", { name: /connect google/i }));

    await waitFor(() => expect(navigate).toHaveBeenCalledWith("https://accounts.google.com/o/oauth2/v2/auth?x=1"));
    expect(fetchWithAuth).toHaveBeenCalledWith(CONNECT);
    expect(screen.getByRole("button", { name: /opening google/i })).toBeDisabled();
    expect(screen.getByRole("button", { name: /opening google/i })).toHaveAttribute("aria-busy", "true");
  });

  it("shows the backend's reason when connecting is refused (e.g. unverified email)", async () => {
    fetchWithAuth.mockResolvedValueOnce(json(200, notConnected));
    fetchWithAuth.mockResolvedValueOnce(json(403, { detail: "Connecting Google requires a verified email" }));
    render(<GoogleDriveConnection navigate={vi.fn()} />);

    fireEvent.click(await screen.findByRole("button", { name: /connect google/i }));

    expect(await screen.findByText(/requires a verified email/i)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /connect google/i })).toBeEnabled();
  });

  it("shows a message when the network fails while connecting", async () => {
    fetchWithAuth.mockResolvedValueOnce(json(200, notConnected));
    fetchWithAuth.mockRejectedValueOnce(new Error("offline"));
    render(<GoogleDriveConnection navigate={vi.fn()} />);

    fireEvent.click(await screen.findByRole("button", { name: /connect google/i }));

    expect(await screen.findByText(/couldn't start/i)).toBeInTheDocument();
  });

  it("shows the connected Google account and a Disconnect button", async () => {
    fetchWithAuth.mockResolvedValue(json(200, active));
    render(<GoogleDriveConnection />);

    expect(await screen.findByText("alice@example.com")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /disconnect/i })).toBeEnabled();
  });

  it("lists each product's state and offers no Reconnect when all are granted", async () => {
    fetchWithAuth.mockResolvedValue(json(200, active));
    render(<GoogleDriveConnection />);

    const list = await screen.findByRole("list", { name: /google products/i });
    expect(list).toHaveTextContent("Google Drive (read)");
    expect(list).toHaveTextContent("On");
    expect(screen.queryByRole("button", { name: /reconnect google/i })).not.toBeInTheDocument();
  });

  it("offers Reconnect beside Disconnect when a product isn't granted", async () => {
    const navigate = vi.fn();
    fetchWithAuth.mockResolvedValueOnce(json(200, partlyGranted));
    fetchWithAuth.mockResolvedValueOnce(json(200, { authUrl: "https://accounts.google.com/o/oauth2/v2/auth?x=2" }));
    render(<GoogleDriveConnection navigate={navigate} />);

    expect(await screen.findByText(/not granted — reconnect to add/i)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /disconnect/i })).toBeEnabled();
    fireEvent.click(screen.getByRole("button", { name: /reconnect google/i }));

    await waitFor(() => expect(navigate).toHaveBeenCalledWith("https://accounts.google.com/o/oauth2/v2/auth?x=2"));
    expect(fetchWithAuth).toHaveBeenCalledWith(CONNECT);
  });

  it("still shows the account when an older backend sends no products", async () => {
    const { products: _omit, ...legacy } = active;
    fetchWithAuth.mockResolvedValue(json(200, legacy));
    render(<GoogleDriveConnection />);

    expect(await screen.findByText("alice@example.com")).toBeInTheDocument();
    expect(screen.queryByRole("list", { name: /google products/i })).not.toBeInTheDocument();
  });

  it("Disconnect revokes and returns to not-connected", async () => {
    fetchWithAuth.mockResolvedValueOnce(json(200, active));
    fetchWithAuth.mockResolvedValueOnce(json(200, { connected: false, googleRevocation: "revoked" }));
    fetchWithAuth.mockResolvedValueOnce(json(200, notConnected));
    render(<GoogleDriveConnection />);

    fireEvent.click(await screen.findByRole("button", { name: /disconnect/i }));

    expect(await screen.findByText(/disconnected/i)).toBeInTheDocument();
    expect(fetchWithAuth).toHaveBeenCalledWith(ROOT, { method: "DELETE" });
    expect(await screen.findByRole("button", { name: /connect google/i })).toBeInTheDocument();
  });

  it("tells the user to remove access at Google when the revocation failed", async () => {
    fetchWithAuth.mockResolvedValueOnce(json(200, active));
    fetchWithAuth.mockResolvedValueOnce(json(200, { connected: false, googleRevocation: "failed" }));
    fetchWithAuth.mockResolvedValueOnce(json(200, notConnected));
    render(<GoogleDriveConnection />);

    fireEvent.click(await screen.findByRole("button", { name: /disconnect/i }));

    const link = await screen.findByRole("link", { name: /google account permissions/i });
    expect(link).toHaveAttribute("href", "https://myaccount.google.com/permissions");
  });

  it.each([
    ["incomplete", /none of the google permissions/i],
    ["revoked", /expired or was removed/i],
  ])("explains the %s state and offers Reconnect", async (status, message) => {
    fetchWithAuth.mockResolvedValue(json(200, { ...active, connected: false, status }));
    render(<GoogleDriveConnection />);

    expect(await screen.findByText(message)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /reconnect google/i })).toBeEnabled();
  });

  it("shows an error with a retry when the status can't be loaded", async () => {
    fetchWithAuth.mockResolvedValueOnce(json(500, {}));
    fetchWithAuth.mockResolvedValueOnce(json(200, notConnected));
    render(<GoogleDriveConnection />);

    fireEvent.click(await screen.findByRole("button", { name: /try again/i }));

    expect(await screen.findByRole("button", { name: /connect google/i })).toBeInTheDocument();
  });

  it("confirms a successful connect on return from Google", async () => {
    fetchWithAuth.mockResolvedValue(json(200, active));
    render(<GoogleDriveConnection connected="google" />);

    expect(await screen.findByText(/your google account is connected/i)).toBeInTheDocument();
  });

  it.each([
    ["email_mismatch", /different google account/i],
    ["not_org_account", /organisation.s google account/i],
    ["no_product_scopes", /none of the google permissions/i],
    ["missing_drive_scope", /drive access wasn't granted/i],
    ["excess_scopes", /more access than this app asks for/i],
    ["access_denied", /cancelled/i],
    ["invalid_state", /expired/i],
    ["not_configured", /isn't set up/i],
    ["something_new", /something went wrong/i],
  ])("explains connect_error=%s on return from Google", async (code, message) => {
    fetchWithAuth.mockResolvedValue(json(200, notConnected));
    render(<GoogleDriveConnection connectError={code} />);

    expect((await screen.findAllByText(message)).length).toBeGreaterThan(0);
  });
});

describe("useGoogleOffered", () => {
  beforeEach(() => fetchWithAuth.mockReset());

  it.each([
    ["Google is switched off", json(200, { ...notConnected, products: [] }), false],
    ["a product is enabled", json(200, { ...notConnected, products: partlyGranted.products }), true],
    ["someone is still connected", json(200, { ...active, products: [] }), true],
    ["the status can't be read", json(500, {}), true],
  ])("when %s", async (_when, response, offered) => {
    fetchWithAuth.mockResolvedValue(response);
    const { result } = renderHook(() => useGoogleOffered());
    await act(async () => {});
    expect(result.current).toBe(offered);
  });
});
