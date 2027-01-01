import { fireEvent, render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { AccessControlEditor } from "../AccessControlEditor";

const authUser = vi.fn();
vi.mock("@/contexts/AuthContext", () => ({ useAuthUser: () => authUser() }));

const confirm = vi.fn();
vi.mock("@/components/ui/confirm", () => ({ useConfirm: () => confirm }));

function pick(type: string) {
  fireEvent.change(screen.getByRole("combobox"), { target: { value: type } });
}

beforeEach(() => {
  authUser.mockReset().mockReturnValue({ email: "author@Org.example" });
  confirm.mockReset().mockResolvedValue(true);
});

describe("AccessControlEditor", () => {
  it("starts a Domain skill on the author's own email domain", async () => {
    const onChange = vi.fn();
    render(<AccessControlEditor value={{ type: "private" }} onChange={onChange} />);
    pick("domain");
    await vi.waitFor(() => expect(onChange).toHaveBeenCalled());
    expect(onChange).toHaveBeenCalledWith({ type: "domain", domain: "org.example" });
    expect(confirm).not.toHaveBeenCalled();
  });

  it("keeps a domain the author already chose", async () => {
    const onChange = vi.fn();
    render(<AccessControlEditor value={{ type: "specific", domain: "other.example" }} onChange={onChange} />);
    pick("domain");
    await vi.waitFor(() => expect(onChange).toHaveBeenCalled());
    expect(onChange).toHaveBeenCalledWith({ type: "domain", domain: "other.example" });
  });

  it("leaves the domain empty when nobody is signed in", async () => {
    authUser.mockReturnValue(null);
    const onChange = vi.fn();
    render(<AccessControlEditor value={{ type: "private" }} onChange={onChange} />);
    pick("domain");
    await vi.waitFor(() => expect(onChange).toHaveBeenCalled());
    expect(onChange).toHaveBeenCalledWith({ type: "domain", domain: null });
  });

  it("says Public is visible without signing in, and asks first", async () => {
    const onChange = vi.fn();
    render(<AccessControlEditor value={{ type: "private" }} onChange={onChange} />);
    expect(screen.getByRole("option", { name: /Public — anyone, without signing in/ })).toBeTruthy();
    pick("public");
    await vi.waitFor(() => expect(onChange).toHaveBeenCalled());
    expect(confirm).toHaveBeenCalledWith(
      expect.objectContaining({ description: expect.stringMatching(/without signing in.*instructions/) }),
    );
    expect(onChange).toHaveBeenCalledWith({ type: "public" });
  });
});
