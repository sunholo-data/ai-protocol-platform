import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { ActivityPanel } from "../ActivityPanel";
import type { ToolCallState, DelegationMarkerItem } from "@/hooks/useSkillAgent";
import { SOURCE_LOCALE, regionalLocale } from "@/i18n";

// useSurfaceState needs the SurfaceRegistry provider; stub it (no pushed
// activity surface) and stub the A2UI mount so we test the timeline in isolation.
vi.mock("@/providers/SurfaceRegistry", () => ({ useSurfaceState: () => null }));
vi.mock("@/components/protocols/A2UISurfaceMount", () => ({
  A2UISurfaceMount: () => <div data-testid="a2ui-activity" />,
}));
// The context row resolves the model tier via /api/models — reject so it
// gracefully falls back to showing the tier name.
vi.mock("@/lib/apiClient", () => ({
  fetchWithAuth: () => Promise.reject(new Error("no models in test")),
}));

const base = { sessionId: "s1" };

function tool(id: string, name: string, status: ToolCallState["status"], ts: number): ToolCallState {
  return { id, name, status, ts };
}
function deleg(id: string, targetDisplay: string, mode: DelegationMarkerItem["mode"], ts: number): DelegationMarkerItem {
  return { id, afterMessageId: null, parent: "p", target: id, targetDisplay, avatar: null, mode, ts };
}

describe("ActivityPanel", () => {
  it("shows an empty state when there is no activity", () => {
    render(<ActivityPanel toolCalls={[]} delegations={[]} isThinking={false} {...base} />);
    expect(screen.getByText(/shows up here as it works/i)).toBeInTheDocument();
  });

  it("renders tool calls and delegations together", () => {
    render(
      <ActivityPanel
        toolCalls={[tool("t1", "web_search_agent", "success", 10)]}
        delegations={[deleg("d1", "PPA Specialist", "auto", 20)]}
        isThinking={false}
        {...base}
      />,
    );
    expect(screen.getByText("Web search")).toBeInTheDocument();
    expect(screen.getByText("PPA Specialist")).toBeInTheDocument();
    expect(screen.getByText(/Delegated to/i)).toBeInTheDocument();
  });

  it("collapses internal plumbing (transfer_to_agent) under a disclosure (6.11)", () => {
    render(
      <ActivityPanel
        toolCalls={[
          tool("t1", "transfer_to_agent", "success", 10),
          tool("t2", "transfer_to_agent", "success", 11),
          tool("t3", "web_search_agent", "success", 12),
        ]}
        delegations={[]}
        isThinking={false}
        {...base}
      />,
    );
    // A useful tool shows; the internal hops are hidden behind a toggle.
    expect(screen.getByText("Web search")).toBeInTheDocument();
    expect(screen.queryByText("Hand over to another skill")).not.toBeInTheDocument();
    const toggle = screen.getByTestId("activity-internal-toggle");
    expect(toggle).toHaveTextContent("Show 2 internal steps");
    fireEvent.click(toggle);
    expect(screen.getAllByText("Hand over to another skill")).toHaveLength(2);
    expect(toggle).toHaveTextContent("Hide 2 internal steps");
  });

  it("shows no internal-steps toggle when there is no plumbing", () => {
    render(
      <ActivityPanel
        toolCalls={[tool("t1", "web_search_agent", "success", 10)]}
        delegations={[]}
        isThinking={false}
        {...base}
      />,
    );
    expect(screen.queryByTestId("activity-internal-toggle")).not.toBeInTheDocument();
  });

  it("shows a Reasoning row while thinking", () => {
    render(<ActivityPanel toolCalls={[]} delegations={[]} isThinking={true} {...base} />);
    expect(screen.getByText(/Reasoning/i)).toBeInTheDocument();
  });

  it("shows a human-friendly relative timestamp", () => {
    render(
      <ActivityPanel
        toolCalls={[tool("t1", "web_search_agent", "running", Date.now())]}
        delegations={[]}
        isThinking={false}
        {...base}
      />,
    );
    expect(screen.getByText(/just now|s ago/i)).toBeInTheDocument();
  });

  it("expands a tool row to reveal what it was called with", () => {
    const tc: ToolCallState = {
      id: "t1",
      name: "web_search_agent",
      status: "success",
      ts: Date.now(),
      argsJson: '{"query":"power purchase agreement"}',
      resultContent: "3 results found",
    };
    render(<ActivityPanel toolCalls={[tc]} delegations={[]} isThinking={false} {...base} />);
    // Collapsed: args not shown yet.
    expect(screen.queryByText(/Called with/i)).toBeNull();
    // CLAUDE.md #9 — the row shows the friendly label; the raw name is only
    // the row tooltip until expanded.
    const row = screen.getByRole("button", { name: /Web search/i });
    expect(row).toHaveAttribute("title", "web_search_agent");
    expect(screen.queryByText("web_search_agent")).toBeNull();
    fireEvent.click(row);
    expect(screen.getByTestId("activity-tool-raw-name")).toHaveTextContent("web_search_agent");
    expect(screen.getByText("Called with")).toBeInTheDocument();
    expect(screen.getByText(/power purchase agreement/i)).toBeInTheDocument();
    expect(screen.getByText("Result")).toBeInTheDocument();
    expect(screen.getByText(/3 results found/i)).toBeInTheDocument();
  });

  it("renders args as a key→value list, not a JSON blob", () => {
    const tc: ToolCallState = {
      id: "t1",
      name: "compare_ppa_contracts",
      status: "success",
      ts: Date.now(),
      argsJson: '{"left_doc_id":"abc-123","right_doc_id":"def-456"}',
    };
    render(<ActivityPanel toolCalls={[tc]} delegations={[]} isThinking={false} {...base} />);
    fireEvent.click(screen.getByRole("button", { name: /Compare ppa contracts/i }));
    expect(screen.getByText("left_doc_id")).toBeInTheDocument();
    expect(screen.getByText("abc-123")).toBeInTheDocument();
    expect(screen.getByText("right_doc_id")).toBeInTheDocument();
  });

  it("deep-unwraps a double-encoded result into clean, unescaped text", () => {
    const tc: ToolCallState = {
      id: "t1",
      name: "compare_ppa_contracts",
      status: "success",
      ts: Date.now(),
      resultContent: '{"result": "{\\"left\\":{\\"name\\":\\"Orion\\"}}"}',
    };
    render(<ActivityPanel toolCalls={[tc]} delegations={[]} isThinking={false} {...base} />);
    fireEvent.click(screen.getByRole("button", { name: /Compare ppa contracts/i }));
    // Rendered as a structured tree: nested keys + clean, unescaped string value.
    expect(screen.getByText("left:")).toBeInTheDocument();
    expect(screen.getByText("name:")).toBeInTheDocument();
    expect(screen.getByText('"Orion"')).toBeInTheDocument(); // quoted, not escaped
    // The `{ result: ... }` envelope is hoisted away — no such key node.
    expect(screen.queryByText("result:")).toBeNull();
  });

  it("shows a context row with the model tier and read-aloud config", () => {
    render(
      <ActivityPanel
        toolCalls={[]}
        delegations={[]}
        isThinking={false}
        {...base}
        context={{ modelTier: "smart", voice: { enabled: true, language: "es" } }}
      />,
    );
    expect(screen.getByText("smart")).toBeInTheDocument(); // model (falls back to tier)
    expect(screen.getByText("on")).toBeInTheDocument(); // read-aloud on
  });

  it("renders session documents as 'Added' entries", () => {
    render(
      <ActivityPanel
        toolCalls={[]}
        delegations={[]}
        isThinking={false}
        {...base}
        documents={[{ id: "d1", name: "contract.pdf", ts: 5 }]}
        sessionStartTs={1}
      />,
    );
    expect(screen.getByText("contract.pdf")).toBeInTheDocument();
  });

  it("renders a Session started marker", () => {
    render(
      <ActivityPanel toolCalls={[]} delegations={[]} isThinking={false} {...base} sessionStartTs={1} />,
    );
    expect(screen.getByText(/Session started/i)).toBeInTheDocument();
  });

  it("shows a live Running row while an action-triggered run is in flight (even before its first tool call)", () => {
    render(
      <ActivityPanel toolCalls={[]} delegations={[]} isThinking={false} {...base} isRunning />,
    );
    // The empty-state invitation is replaced by a live running indicator.
    expect(screen.queryByText(/shows up here as it works/i)).toBeNull();
    expect(screen.getByTestId("activity-running-row")).toBeInTheDocument();
    expect(screen.getByText("Running…")).toBeInTheDocument();
  });

  it("shows the server stage label on the running row when present", () => {
    render(
      <ActivityPanel
        toolCalls={[]}
        delegations={[]}
        isThinking={false}
        {...base}
        isRunning
        runStageLabel="Reading 2 documents…"
      />,
    );
    expect(screen.getByText("Reading 2 documents…")).toBeInTheDocument();
  });

  it("surfaces an action-run error as an error row (not just a console warning)", () => {
    render(
      <ActivityPanel
        toolCalls={[]}
        delegations={[]}
        isThinking={false}
        {...base}
        runError="Action-triggered run failed: mapper crashed"
      />,
    );
    expect(screen.getByTestId("activity-error-row")).toBeInTheDocument();
    expect(screen.getByText(/mapper crashed/i)).toBeInTheDocument();
  });

  it("orders newest activity first", () => {
    render(
      <ActivityPanel
        toolCalls={[tool("t1", "older_tool", "success", 10)]}
        delegations={[deleg("d1", "Newer Specialist", "auto", 99)]}
        isThinking={false}
        {...base}
      />,
    );
    const items = screen.getAllByRole("listitem");
    // Newest (the delegation at ts=99) renders before the older tool.
    expect(items[0].textContent).toContain("Newer Specialist");
    expect(items[1].textContent).toContain("Older tool");
  });
});


it("keeps the clock visible on older activity and includes a full timestamp on hover", () => {
  const ts = Date.now() - 3 * 86400_000;
  render(<ActivityPanel toolCalls={[tool("older", "read_document", "success", ts)]} delegations={[]} isThinking={false} {...base} />);
  const time = document.querySelector("time")!;
  expect(time.textContent).toMatch(/\d{2}:\d{2}:\d{2}/);
  // English interface: English formats, in the runtime's region when it is
  // an English one (identical to the runtime default under en-US / en-GB).
  const en = regionalLocale(SOURCE_LOCALE);
  expect(time.textContent).toContain(new Date(ts).toLocaleDateString(en));
  expect(time.title).toBe(new Date(ts).toLocaleString(en, {timeZoneName:"short"}));
  expect(time.dateTime).toBe(new Date(ts).toISOString());
});

describe("ActivityPanel — where a slow turn's time goes", () => {
  it("shows which model the turn is waiting on, counting up", () => {
    const since = Date.now() - 14_000;
    render(
      <ActivityPanel
        toolCalls={[]}
        delegations={[]}
        isThinking={false}
        modelWait={{ model: "gemini-3.8-flash", since, deadlineS: 20 }}
        turnStartedAt={since - 1_000}
        {...base}
      />,
    );
    const row = screen.getByTestId("activity-model-wait-row");
    expect(row).toHaveTextContent("Waiting for gemini-3.8-flash");
    expect(row).toHaveTextContent("14s");
    expect(row).toHaveAttribute("title", expect.stringContaining("20s"));
  });

  it("hides the wait row once the model is reasoning", () => {
    render(
      <ActivityPanel
        toolCalls={[]}
        delegations={[]}
        isThinking
        modelWait={{ model: "gemini-3.8-flash", since: Date.now(), deadlineS: 10 }}
        {...base}
      />,
    );
    expect(screen.queryByTestId("activity-model-wait-row")).toBeNull();
    expect(screen.getByText("Reasoning…")).toBeInTheDocument();
  });

  it("says what a stall cost and which model took over", () => {
    render(
      <ActivityPanel
        toolCalls={[]}
        delegations={[]}
        isThinking={false}
        modelEvents={[
          { id: "mf-0", ts: 10, kind: "fallback", model: "gemini-3.8-flash", toModel: "gemini-3.7-flash", code: "MODEL_SILENT_STALL", waitedS: 12.3 },
          { id: "mf-1", ts: 20, kind: "fallback", model: "gemini-3.8-flash", toModel: "gemini-3.7-flash", code: "MODEL_UNAVAILABLE", reason: "provider_cooldown" },
          { id: "mr-0", ts: 30, kind: "retry", model: "gemini-3.7-flash", code: "MODEL_RATE_LIMITED", waitedS: 0.4, delayS: 1.5 },
        ]}
        {...base}
      />,
    );
    const rows = screen.getAllByTestId("activity-model-event").map((r) => r.textContent);
    // Newest first.
    expect(rows[0]).toContain("gemini-3.7-flash rate limited after 0.4s — retrying in 1.5s");
    expect(rows[1]).toContain("Skipped gemini-3.8-flash after repeated failures — using gemini-3.7-flash");
    expect(rows[2]).toContain("gemini-3.8-flash sent nothing for 12s — switched to gemini-3.7-flash");
  });

  it("shows how long a finished tool took, and a running one's elapsed time", () => {
    const now = Date.now();
    render(
      <ActivityPanel
        toolCalls={[
          { ...tool("t1", "grep_project_documents", "success", now - 60_000), endTs: now - 52_000 },
          tool("t2", "grep_project_documents", "success", now - 5_000),
        ]}
        delegations={[]}
        isThinking={false}
        turnStartedAt={now - 6_000}
        {...base}
      />,
    );
    const durations = screen.getAllByTestId("activity-tool-duration").map((d) => d.textContent);
    expect(durations).toEqual(["5s", "8s"]);
  });

  it("an earlier turn's tool with no result time doesn't count up during a new turn", () => {
    // Tools loaded from session history carry no result time. Caught on the
    // live deploy: one showed a climbing "1m 08s" beside the next turn.
    const now = Date.now();
    render(
      <ActivityPanel
        toolCalls={[tool("old", "knowledge_search", "success", now - 70_000)]}
        delegations={[]}
        isThinking={false}
        turnStartedAt={now - 2_000}
        {...base}
      />,
    );
    expect(screen.queryByTestId("activity-tool-duration")).toBeNull();
  });

  it("a tool with no result shows no duration once the turn is over", () => {
    render(
      <ActivityPanel
        toolCalls={[tool("t1", "web_search_agent", "success", Date.now() - 5_000)]}
        delegations={[]}
        isThinking={false}
        {...base}
      />,
    );
    expect(screen.queryByTestId("activity-tool-duration")).toBeNull();
  });
});
