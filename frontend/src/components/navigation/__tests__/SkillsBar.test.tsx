import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { SkillsBar } from "../SkillsBar";
import { ShellActionsProvider, useRegisterSidebarToggle } from "@/components/shells/ShellActionsContext";
import type { Skill } from "@/types/skill";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn() }),
}));

// SkillsBar now renders <UserMenu>, which calls useAuth — stub it so the bar
// renders without a real AuthProvider.
vi.mock("@/hooks/useAdminScope", () => ({ useAdminScope: () => ({ isAdmin: false }) }));

vi.mock("@/contexts/AuthContext", () => ({
  useAuth: () => ({
    user: { displayName: "Ada", email: "ada@example.com", photoURL: null },
    loading: false,
    signIn: vi.fn(),
    signOut: vi.fn(),
    getIdToken: vi.fn(),
    signInWithRedirect: vi.fn(),
  }),
}));

function makeSkill(overrides: Partial<Skill> = {}): Skill {
  return {
    name: "research",
    description: "",
    instructions: "",
    skillMetadata: {
      author: "test",
      version: "1.0",
      model: "gemini-2.5-flash",
      tools: [],
      toolConfigs: {},
      subSkills: [],
    },
    references: {},
    assets: {},
    skillId: "skill-1",
    slug: null,
    displayName: "Research",
    avatar: "",
    ownerEmail: "u@example.com",
    ownerId: "uid-1",
    accessControl: { type: "private" },
    protocols: {
      mcp: { enabled: false },
      a2a: { enabled: false },
      agui: { enabled: true },
      a2ui: { enabled: false },
      mcpApps: { enabled: false },
    },
    initialMessage: "",
    tags: [],
    featured: false,
    usageCount: 0,
    createdAt: 0,
    updatedAt: 0,
    ...overrides,
  };
}

describe("SkillsBar", () => {
  it("renders the skill switcher with the active skill name", () => {
    const skills = [
      makeSkill({ skillId: "s1", displayName: "Research" }),
      makeSkill({ skillId: "s2", displayName: "Writer" }),
    ];
    render(
      <SkillsBar
        skills={skills}
        activeSkillId="s2"
        isLoading={false}
        createHref="/skills/studio/new"
        configureHref="/skills/studio/s1"
        onNewConversation={() => {}}
      />,
    );

    // The switcher trigger shows the active skill.
    const trigger = screen.getByRole("button", { name: /switch skill/i });
    expect(trigger).toHaveTextContent("Writer");
  });

  it("renders skeleton when loading", () => {
    render(
      <SkillsBar
        skills={[]}
        activeSkillId=""
        isLoading={true}
        createHref="/skills/studio/new"
        configureHref="/skills/studio/s1"
        onNewConversation={() => {}}
      />,
    );
    expect(screen.getByTestId("skill-tabs-skeleton")).toBeInTheDocument();
  });

  it("shows empty state when user has no skills", () => {
    render(
      <SkillsBar
        skills={[]}
        activeSkillId=""
        isLoading={false}
        createHref="/skills/studio/new"
        configureHref="/skills/studio/s1"
        onNewConversation={() => {}}
      />,
    );
    expect(screen.getByRole("link", { name: /create your first skill/i })).toBeInTheDocument();
  });

  it("the empty state links to a new skill", () => {
    render(
      <SkillsBar
        skills={[]}
        activeSkillId=""
        isLoading={false}
        createHref="/skills/studio/new"
        configureHref="/skills/studio/"
        onNewConversation={() => {}}
      />,
    );
    expect(screen.getByRole("link", { name: /create your first skill/i })).toHaveAttribute("href", "/skills/studio/new");
  });

  it("offers Edit and Create links at the foot of the skill picker", async () => {
    const skills = [makeSkill({ skillId: "s1", displayName: "Research" })];
    render(
      <SkillsBar
        skills={skills}
        activeSkillId="s1"
        isLoading={false}
        createHref="/skills/studio/new"
        configureHref="/skills/studio/s1"
        onNewConversation={() => {}}
      />,
    );
    await userEvent.click(screen.getByRole("button", { name: /switch skill/i }));
    // Links, so either can open in a new tab.
    expect(screen.getByRole("link", { name: /edit the research skill/i })).toHaveAttribute("href", "/skills/studio/s1");
    expect(screen.getByRole("link", { name: /create a skill/i })).toHaveAttribute("href", "/skills/studio/new");
  });

  it("calls onNewConversation when the New chat button is pressed", async () => {
    const handleNew = vi.fn();
    const skills = [makeSkill({ skillId: "s1", displayName: "Research" })];
    render(
      <SkillsBar
        skills={skills}
        activeSkillId="s1"
        isLoading={false}
        createHref="/skills/studio/new"
        configureHref="/skills/studio/s1"
        onNewConversation={handleNew}
      />,
    );
    // One button per layout (phone icon at the far right, desktop next to the
    // switcher); CSS shows one at a time. Both must start a new conversation.
    const buttons = screen.getAllByLabelText(/^new chat$/i);
    expect(buttons).toHaveLength(2);
    for (const b of buttons) await userEvent.click(b);
    expect(handleNew).toHaveBeenCalledTimes(2);
  });

  it("hides the config gear when there is no active skill", () => {
    const skills = [makeSkill({ skillId: "s1", displayName: "Research" })];
    render(
      <SkillsBar
        skills={skills}
        activeSkillId="not-a-skill"
        isLoading={false}
        createHref="/skills/studio/new"
        configureHref="/skills/studio/s1"
        onNewConversation={() => {}}
      />,
    );
    expect(screen.queryByLabelText(/configure this skill/i)).toBeNull();
  });

  it("shows the product name beside the mark", () => {
    render(
      <SkillsBar
        skills={[makeSkill()]}
        activeSkillId="skill-1"
        isLoading={false}
        createHref="/skills/studio/new"
        configureHref="/skills/studio/s1"
        onNewConversation={vi.fn()}
      />,
    );
    expect(screen.getByRole("link", { name: "Home" })).toHaveTextContent("Sunholo");
  });

  it("shows the sidebar toggle only when a shell body registers one", async () => {
    const toggle = vi.fn();
    function Body() {
      useRegisterSidebarToggle(false, toggle);
      return null;
    }
    const bar = (
      <SkillsBar
        skills={[makeSkill()]}
        activeSkillId="skill-1"
        isLoading={false}
        createHref="/skills/studio/new"
        configureHref="/skills/studio/s1"
        onNewConversation={vi.fn()}
      />
    );
    const { rerender } = render(<ShellActionsProvider>{bar}</ShellActionsProvider>);
    expect(screen.queryByRole("button", { name: /sidebar/i })).not.toBeInTheDocument();

    rerender(
      <ShellActionsProvider>
        {bar}
        <Body />
      </ShellActionsProvider>,
    );
    const button = await screen.findByRole("button", { name: "Show conversations and files" });
    expect(button).toHaveAttribute("aria-expanded", "false");
    await userEvent.click(button);
    expect(toggle).toHaveBeenCalled();
  });
});
