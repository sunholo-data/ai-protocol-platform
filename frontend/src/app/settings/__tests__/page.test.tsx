import { render, screen, waitFor } from "@testing-library/react";
import { beforeEach, expect, it, vi } from "vitest";

import SettingsPage from "../page";

const auth = vi.hoisted(() => ({ user: null as { uid: string } | null, loading: true }));
const fetchWithAuth = vi.hoisted(() => vi.fn());
vi.mock("@/contexts/AuthContext", () => ({ useAuth: () => auth }));
vi.mock("@/lib/apiClient", () => ({ fetchWithAuth }));
vi.mock("next/navigation", () => ({ useSearchParams: () => new URLSearchParams() }));
vi.mock("@/components/memory/MemoryList", () => ({ MemoryList: () => null }));
vi.mock("@/components/projects/YourInstructionsCard", () => ({ YourInstructionsCard: () => null }));
vi.mock("@/components/settings/McpTokensSection", () => ({ McpTokensSection: () => null }));
vi.mock("@/components/settings/VoiceAndAlerts", () => ({ VoiceAndAlerts: () => null }));
vi.mock("@/components/settings/ModelsSection", () => ({ ModelsSection: () => null, useShowModelsSection: () => false }));

const STATUS = "/api/proxy/api/integrations/google/status";

beforeEach(() => {
  auth.user = null;
  auth.loading = true;
  fetchWithAuth.mockReset().mockResolvedValue({
    ok: true,
    json: async () => ({ connected: false, status: "not_connected", scopes: [], products: [] }),
  });
});

it("asks for nothing until sign-in has finished, then hides Google where it is switched off", async () => {
  const { rerender } = render(<SettingsPage />);
  expect(fetchWithAuth).not.toHaveBeenCalled();

  auth.user = { uid: "u1" };
  auth.loading = false;
  rerender(<SettingsPage />);

  expect(await screen.findByRole("heading", { name: "Settings" })).toBeInTheDocument();
  await waitFor(() => expect(fetchWithAuth).toHaveBeenCalledWith(STATUS));
  expect(screen.queryByText(/google/i)).not.toBeInTheDocument();
});
