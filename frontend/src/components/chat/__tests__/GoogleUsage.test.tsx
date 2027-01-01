import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { GoogleUsage, type GoogleUsageData, type UsageRow } from "../GoogleUsage";

vi.mock("@/lib/apiClient", () => ({ fetchWithAuth: vi.fn(() => new Promise(() => {})) }));

const row = (key: string, label: string, used: number, level: UsageRow["level"] = "ok"): UsageRow => ({
  key,
  label,
  used,
  limit: 5000,
  level,
  limitKnown: true,
  history: [0, 2, 5, 0, 0, 21, used].map((n, i) => ({ day: `2026-12-0${i}`, used: n })),
  perMinute: key === "sheets" ? [{ name: "write", perUser: 60, perProject: 600 }] : [],
});

const show = (data: GoogleUsageData) => render(<GoogleUsage usage={{ data, loadedAt: Date.now() }} />);
const base = { available: true, resetsAt: "2026-12-06T08:00:00Z" };

describe("GoogleUsage", () => {
  it("most days: admins get a quiet ? that opens the numbers", () => {
    show({ ...base, admin: true, products: [row("sheets", "Sheets", 13), row("drive", "Drive", 9)] });

    expect(screen.queryByRole("status")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Google usage today" }));
    const details = screen.getByTestId("google-usage-details");
    expect(details.textContent).toMatch(/Sheets.*13 \/ 5,000/);
    expect(details.textContent).toMatch(/busiest 42/); // both products, summed per day
    expect(details.textContent).toMatch(/Sheets: write 60/);
  });

  it("most days: everyone else sees nothing", () => {
    const { container } = show({ ...base, admin: false, products: [] });
    expect(container.textContent).toBe("");
  });

  it("getting close: an amber chip for that product, for everyone", () => {
    show({ ...base, admin: false, products: [{ ...row("sheets", "Sheets", 4180, "close") }] });

    const chip = screen.getByRole("status");
    expect(chip.textContent).toMatch(/Sheets 4,180 \/ 5,000 today · resets/);
    expect(chip.innerHTML).toMatch(/amber/);
    expect(screen.queryByRole("button", { name: "Google usage today" })).toBeNull();
  });

  it("limit reached: a red chip that admins can open", () => {
    show({ ...base, admin: true, products: [row("sheets", "Sheets", 5000, "reached"), row("drive", "Drive", 9)] });

    const chip = screen.getByRole("button", { name: /Sheets limit reached · resets/ });
    expect(chip.className).toMatch(/red/);
    fireEvent.click(chip);
    expect(screen.getByTestId("google-usage-details")).toBeTruthy();
  });

  it("a per-minute refusal says to try again in a minute", () => {
    show({ ...base, admin: false, products: [{ ...row("drive", "Drive", 40, "minute") }] });
    expect(screen.getByRole("status").textContent).toBe("Drive per-minute limit · try again in a minute");
  });

  it("tells admins why the numbers are missing", () => {
    show({ available: false, admin: true, reason: "no_permission", project: "example-project", products: [] });

    fireEvent.click(screen.getByRole("button", { name: "Google usage today" }));
    expect(screen.getByTestId("google-usage-details").textContent).toMatch(/Monitoring Viewer.*example-project/);
  });
});
