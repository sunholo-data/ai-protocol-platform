"use client";

/**
 * Top-right account area for the SkillsBar.
 *
 * - Signed out → a "Sign in" button (Google popup via AuthContext.signIn).
 * - Signed in  → the user's avatar (photoURL, else an initial chip) that opens
 *   a small menu with their name/email and Sign out.
 *
 * Uses AuthContext, which already abstracts Firebase / anonymous-group / local
 * modes, so this works across all auth modes without branching.
 */

import { useState, type ReactNode } from "react";
import Link from "next/link";
import * as DropdownMenu from "@radix-ui/react-dropdown-menu";
import { useAdminScope } from "@/hooks/useAdminScope";
import { useAuth } from "@/contexts/AuthContext";
import { FLOATING_SURFACE } from "@/lib/surfaces";
import { headerControl } from "./headerControls";
import { CircleHelp, FolderKanban, LogOut, Settings, Shield } from "lucide-react";

// Short on purpose: Settings holds instructions, memory, voice, notifications
// and connections; skill actions are in the skill picker.
const LINKS: { href: string; label: string; icon: ReactNode; admin?: boolean }[] = [
  { href: "/settings", label: "Settings", icon: <Settings className="h-4 w-4" /> },
  { href: "/projects", label: "Projects", icon: <FolderKanban className="h-4 w-4" /> },
  { href: "/help", label: "Help", icon: <CircleHelp className="h-4 w-4" /> },
  { href: "/admin", label: "Admin", icon: <Shield className="h-4 w-4" />, admin: true },
];

const ROW =
  "flex min-h-[44px] w-full items-center gap-3 rounded-[var(--radius)] px-3 text-left text-sm text-foreground outline-none hover:bg-muted data-[highlighted]:bg-muted md:min-h-[36px]";

export function UserMenu() {
  const { user, loading, signIn, signOut } = useAuth();
  const [open, setOpen] = useState(false);
  // Admin discoverability: the /admin area was URL-only. Ask the backend for
  // the caller's admin scope lazily on first menu-open and reveal an "Admin"
  // link to any admin — platform OR tenant. v6.16.0: this used to probe
  // GET /api/admin/clients (a platform-only DATA endpoint), which is exactly
  // why a tenant-admin holder never saw this link.
  const { isAdmin } = useAdminScope(open);

  if (loading) {
    return <div className="h-11 w-11 shrink-0 animate-pulse rounded-full bg-muted md:h-9 md:w-9" />;
  }

  if (!user) {
    return (
      <button
        type="button"
        onClick={() => void signIn()}
        className={headerControl}
      >
        Sign in
      </button>
    );
  }

  const name = user.displayName || user.email || "Account";
  const initial = (user.displayName || user.email || "?").charAt(0).toUpperCase();

  // Radix owns the menu keyboard model: focus moves in on open, arrows,
  // Home/End and typeahead move between items, Esc and outside clicks close
  // and return focus to the avatar.
  return (
    <DropdownMenu.Root open={open} onOpenChange={setOpen}>
      <DropdownMenu.Trigger asChild>
        <button
          type="button"
          aria-label="Account menu"
          className="flex h-11 w-11 shrink-0 items-center justify-center overflow-hidden rounded-full border border-border bg-muted text-sm font-medium text-muted-foreground hover:ring-2 hover:ring-primary/30 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring md:h-9 md:w-9"
        >
          {user.photoURL ? (
            // eslint-disable-next-line @next/next/no-img-element
            <img src={user.photoURL} alt={name} className="h-full w-full object-cover" />
          ) : (
            <span aria-hidden>{initial}</span>
          )}
        </button>
      </DropdownMenu.Trigger>
      <DropdownMenu.Portal>
        <DropdownMenu.Content
          align="end"
          sideOffset={8}
          aria-label="Account"
          className={`${FLOATING_SURFACE} w-64 p-1 motion-safe:animate-in motion-safe:fade-in-0 motion-safe:slide-in-from-top-1 motion-safe:duration-150`}
        >
          <div className="border-b px-3 py-2">
            <p className="truncate text-sm font-medium text-foreground" title={user.displayName || undefined}>
              {user.displayName || "Signed in"}
            </p>
            {user.email && (
              <p className="truncate text-xs text-muted-foreground" title={user.email}>
                {user.email}
              </p>
            )}
          </div>
          {LINKS.filter((l) => !l.admin || isAdmin).map((l) => (
            <DropdownMenu.Item key={l.href} asChild>
              <Link href={l.href} className={`mt-1 ${ROW}`}>
                <span className="text-muted-foreground" aria-hidden>
                  {l.icon}
                </span>
                {l.label}
              </Link>
            </DropdownMenu.Item>
          ))}
          <DropdownMenu.Separator className="my-1 h-px bg-border" />
          <DropdownMenu.Item onSelect={() => void signOut()} className={ROW}>
            <LogOut className="h-4 w-4 text-muted-foreground" aria-hidden />
            Sign out
          </DropdownMenu.Item>
        </DropdownMenu.Content>
      </DropdownMenu.Portal>
    </DropdownMenu.Root>
  );
}
