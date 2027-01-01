import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const fetchWithAuth = vi.fn();
vi.mock("@/lib/apiClient", () => ({ fetchWithAuth: (...a: unknown[]) => fetchWithAuth(...a) }));
vi.mock("@/contexts/AuthContext", () => ({ useAuth: () => ({ signIn: vi.fn() }) }));

import { ApprovalTray } from "../ApprovalTray";
import { openApprovalInChat, parseApprovalHref } from "@/lib/approvalViewer";

const reply = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status });
const READ = {
  id: "google-workspace:r1",
  title: "Run list_calendars in Google",
  review: "Google asks:\n> This agent wants to read content from an external user. Allow?\n\nThis only reads.",
  risk: "routine",
  digest: "a".repeat(64),
  expires_at: 1_900_000_000,
  state: "pending",
  session_id: "s1",
  options: [{ key: "owner_always", label: "Approve, and don't ask again for content from this person" }],
};

/** Routes by URL so polling order doesn't matter. */
function server(handlers: { list?: () => unknown; get?: () => unknown; decide?: (body: unknown) => unknown }) {
  fetchWithAuth.mockImplementation(async (url: string, init?: { body?: string }) => {
    if (url.startsWith("/api/proxy/api/approvals?session=")) return reply(handlers.list?.() ?? { approvals: [] });
    if (url.endsWith("/decision")) return reply(handlers.decide?.(JSON.parse(init?.body ?? "{}")) ?? {});
    return reply(handlers.get?.() ?? READ);
  });
}

beforeEach(() => {
  fetchWithAuth.mockReset();
});

describe("approval tray", () => {
  it("lists what waits in this chat and approves in a dialog, then carries the chat on", async () => {
    let listed = [READ];
    server({ list: () => ({ approvals: listed }), decide: () => ({ state: "completed", message: "Approved. The assistant can read the answer now." }) });
    const send = vi.fn();
    render(<ApprovalTray sessionId="s1" running={false} onSendMessage={send} />);

    fireEvent.click(await screen.findByRole("button", { name: /list_calendars/ }));
    expect(await screen.findByRole("dialog")).toBeTruthy();
    listed = [];
    fireEvent.click(await screen.findByRole("button", { name: "Approve" }));

    expect(await screen.findByText("Approved. The assistant can read the answer now.")).toBeTruthy();
    expect(send).toHaveBeenCalledWith("I approved it: Run list_calendars in Google");
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    await waitFor(() => expect(screen.queryByTestId("approval-tray")).toBeNull());
  });

  it("sends a standing choice only when the person picks it", async () => {
    let sent: unknown = null;
    server({ list: () => ({ approvals: [READ] }), decide: (b) => ((sent = b), { state: "completed", message: "ok" }) });
    render(<ApprovalTray sessionId="s1" running={false} onSendMessage={vi.fn()} />);
    fireEvent.click(await screen.findByRole("button", { name: /list_calendars/ }));

    fireEvent.click(await screen.findByRole("button", { name: /don't ask again/ }));

    await waitFor(() => expect(sent).toEqual({ decision: "approve", digest: READ.digest, option: "owner_always" }));
  });

  it("holds the follow-up until the reply in progress has finished", async () => {
    server({ list: () => ({ approvals: [READ] }), decide: () => ({ state: "cancelled", message: "Cancelled." }) });
    const send = vi.fn();
    const { rerender } = render(<ApprovalTray sessionId="s1" running={false} onSendMessage={send} />);
    fireEvent.click(await screen.findByRole("button", { name: /list_calendars/ }));
    rerender(<ApprovalTray sessionId="s1" running onSendMessage={send} />);

    fireEvent.click(await screen.findByRole("button", { name: "Decline" }));
    await screen.findByText("Cancelled.");
    expect(send).not.toHaveBeenCalled();

    rerender(<ApprovalTray sessionId="s1" running={false} onSendMessage={send} />);
    expect(send).toHaveBeenCalledWith("I declined it: Run list_calendars in Google");
  });

  it("opens an approve link from the chat as the same dialog", async () => {
    server({});
    render(<ApprovalTray sessionId="s1" running={false} onSendMessage={vi.fn()} />);
    expect(screen.queryByTestId("approval-tray")).toBeNull();

    let opened = false;
    act(() => {
      opened = openApprovalInChat("google-workspace:r1");
    });

    expect(opened).toBe(true);
    expect(await screen.findByText("Run list_calendars in Google")).toBeTruthy();
  });

  it("does not continue the chat when approving failed", async () => {
    server({ list: () => ({ approvals: [READ] }), decide: () => ({ state: "failed", message: "Google asked again after your approval." }) });
    const send = vi.fn();
    render(<ApprovalTray sessionId="s1" running={false} onSendMessage={send} />);
    fireEvent.click(await screen.findByRole("button", { name: /list_calendars/ }));
    fireEvent.click(await screen.findByRole("button", { name: "Approve" }));

    expect(await screen.findByText("Google asked again after your approval.")).toBeTruthy();
    expect(send).not.toHaveBeenCalled();
    expect(screen.getByRole("dialog")).toBeTruthy();
  });
});

describe("approve links", () => {
  it.each([
    ["https://host.example.ts.net:8446/approve/google-workspace:abc", "google-workspace:abc"],
    ["/approve/timesheets%3Aabc", "timesheets:abc"],
    ["/approve/x/", "x"],
  ])("%s → %s", (href, id) => expect(parseApprovalHref(href)).toBe(id));

  it.each(["/approvals", "/approve/", "javascript:alert(1)//approve/x", "/approve/a/b", "mailto:x@example.com"])(
    "ignores %s",
    (href) => expect(parseApprovalHref(href)).toBeNull(),
  );
});
