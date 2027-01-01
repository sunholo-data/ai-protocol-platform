// v6.23.0 B4 — auto-focus rule tests.
//
// The blink case (third test) is THE regression guard: it is the sequence that
// the old "compare against the previous render" implementation got wrong, and
// the one that made a deliberate Workspace click appear not to register.

import { describe, expect, it } from "vitest";
import {
  forgetFocusedResult,
  nextFocusedResult,
  releaseUpdatedResults,
  requestWorkbenchFocus,
  subscribeWorkbenchFocus,
} from "@/lib/workbenchFocus";

describe("nextFocusedResult", () => {
  it("focuses the first result to arrive", () => {
    const seen = new Set<string>();
    expect(nextFocusedResult(["prices"], seen)).toBe("prices");
  });

  it("does not re-focus a result that is merely still present", () => {
    const seen = new Set<string>();
    nextFocusedResult(["prices"], seen);
    // Steady state — the same list every render must never move focus, or the
    // user could not navigate anywhere at all.
    expect(nextFocusedResult(["prices"], seen)).toBeNull();
    expect(nextFocusedResult(["prices"], seen)).toBeNull();
  });

  it("does NOT re-focus after a surface blinks out and returns — the B4 guard", () => {
    const seen = new Set<string>();
    expect(nextFocusedResult(["prices"], seen)).toBe("prices");

    // The blink: `listArtifacts()` skips surfaces whose `state.surface` is null,
    // so a re-registration removes the artifact for one render...
    expect(nextFocusedResult([], seen)).toBeNull();
    // ...and then it is back. Under the old semantics `prevIds` had been
    // overwritten with the empty set here, so this returned "prices" and stole
    // focus from wherever the user had navigated. It must return null.
    expect(nextFocusedResult(["prices"], seen)).toBeNull();
  });

  it("focuses the LAST of several results arriving together", () => {
    // extract → extract → compare: focus tracks the latest result, not the first.
    const seen = new Set<string>();
    expect(nextFocusedResult(["clauses-a", "clauses-b", "comparison"], seen)).toBe("comparison");
  });

  it("focuses a genuinely new result while an older one is still open", () => {
    const seen = new Set<string>();
    nextFocusedResult(["prices"], seen);
    expect(nextFocusedResult(["prices", "sources"], seen)).toBe("sources");
  });

  it("re-focuses a result the user explicitly CLOSED and the agent re-emitted", () => {
    // A close is deliberate, unlike a blink — so the latch is released and the
    // re-emission is treated as the new arrival it is.
    const seen = new Set<string>();
    nextFocusedResult(["prices"], seen);
    forgetFocusedResult("prices", seen);
    expect(nextFocusedResult(["prices"], seen)).toBe("prices");
  });

  it("survives an empty workbench without focusing anything", () => {
    const seen = new Set<string>();
    expect(nextFocusedResult([], seen)).toBeNull();
  });
});

describe("requestWorkbenchFocus", () => {
  it("reaches each subscriber until it unsubscribes", () => {
    const got: string[] = [];
    const unsubscribe = subscribeWorkbenchFocus((id) => got.push(id));
    requestWorkbenchFocus("daneel_approvals");
    unsubscribe();
    requestWorkbenchFocus("workspace");
    expect(got).toEqual(["daneel_approvals"]);
  });
});

describe("releaseUpdatedResults", () => {
  // What ChatShell does each render: release what a turn changed, then focus.
  function focus(entries: { surfaceId: string; updatedAt: number }[], last: Map<string, number>, seen: Set<string>) {
    const byChange = [...entries].sort((a, b) => a.updatedAt - b.updatedAt);
    releaseUpdatedResults(byChange, last, seen);
    return nextFocusedResult(byChange.map((e) => e.surfaceId), seen);
  }

  it("brings back a result a turn changed, over a newer arrival changed earlier", () => {
    const last = new Map<string, number>();
    const seen = new Set<string>();
    expect(focus([{ surfaceId: "timesheets", updatedAt: 1 }], last, seen)).toBe("timesheets");
    // The user moves elsewhere; nothing changes, nothing steals focus.
    expect(focus([{ surfaceId: "timesheets", updatedAt: 1 }], last, seen)).toBeNull();
    // One turn opens Knowledge sources, then updates the timesheet review: the
    // review is what the turn was about (2026-12-03).
    expect(
      focus(
        [
          { surfaceId: "timesheets", updatedAt: 3 },
          { surfaceId: "knowledge_sources", updatedAt: 2 },
        ],
        last,
        seen,
      ),
    ).toBe("timesheets");
  });

  it("does not re-focus a result that blinks out and back unchanged", () => {
    const last = new Map<string, number>();
    const seen = new Set<string>();
    expect(focus([{ surfaceId: "timesheets", updatedAt: 1 }], last, seen)).toBe("timesheets");
    expect(focus([], last, seen)).toBeNull();
    expect(focus([{ surfaceId: "timesheets", updatedAt: 1 }], last, seen)).toBeNull();
  });
});
