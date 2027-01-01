import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import type { DocTabData } from "../DocTab";
import { DocTabsBar } from "../DocTabsBar";

const tabs: DocTabData[] = [
  { id: "d1", filename: "alpha.docx", format: "docx", included: true },
  { id: "d2", filename: "beta.pdf", format: "pdf", included: true },
  { id: "d3", filename: "gamma.xlsx", format: "xlsx", included: true },
];

function renderBar(overrides: Partial<Parameters<typeof DocTabsBar>[0]> = {}) {
  const props = {
    tabs,
    activeTabId: "d1",
    showBrowser: true,
    onSelect: vi.fn(),
    onClose: vi.fn(),
    onToggleInclude: vi.fn(),
    onToggleBrowser: vi.fn(),
    ...overrides,
  };
  return { ...render(<DocTabsBar {...props} />), props };
}

describe("DocTabsBar", () => {
  it("renders all three tab filenames", () => {
    renderBar();
    expect(screen.getByText("alpha.docx")).toBeInTheDocument();
    expect(screen.getByText("beta.pdf")).toBeInTheDocument();
    expect(screen.getByText("gamma.xlsx")).toBeInTheDocument();
  });

  it("renders nothing when no document is open", () => {
    const { container } = renderBar({ tabs: [] });
    expect(container).toBeEmptyDOMElement();
  });

  it("clicking a tab calls onSelect with its id", async () => {
    const { props } = renderBar();
    await userEvent.click(screen.getByText("beta.pdf"));
    expect(props.onSelect).toHaveBeenCalledWith("d2");
  });

  it("clicking the tab that is already active still calls onSelect (brings the document back)", async () => {
    const { props } = renderBar();
    await userEvent.click(screen.getByText("alpha.docx"));
    expect(props.onSelect).toHaveBeenCalledWith("d1");
  });

  it("is a labelled tab list that arrow keys move through", async () => {
    const user = userEvent.setup();
    const { props } = renderBar();
    expect(screen.getByRole("tablist", { name: "Open documents" })).toBeInTheDocument();
    screen.getAllByRole("tab")[0].focus();
    await user.keyboard("{ArrowRight}");
    await waitFor(() => expect(props.onSelect).toHaveBeenCalledWith("d2"));
  });

  it("no longer carries the sidebar toggle (it moved to the header)", () => {
    renderBar();
    expect(screen.queryByLabelText(/sidebar/i)).not.toBeInTheDocument();
  });

  it("does not render an upload button", () => {
    renderBar();
    expect(screen.queryByLabelText(/upload document/i)).not.toBeInTheDocument();
  });
});
