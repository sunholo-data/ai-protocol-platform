"use client";

import * as TabsPrimitive from "@radix-ui/react-tabs";
import { DocTab, type DocTabData } from "./DocTab";

interface DocTabsBarProps {
  tabs: DocTabData[];
  activeTabId: string | null;
  onSelect: (id: string) => void;
  onClose: (id: string) => void;
  onToggleInclude: (id: string) => void;
  /** @deprecated The sidebar toggle moved to the header (SkillsBar, via
   * ShellActionsContext). Accepted and ignored so existing call sites compile. */
  showBrowser?: boolean;
  /** @deprecated See `showBrowser`. */
  onToggleBrowser?: () => void;
}

/**
 * The open-document tab strip. Renders nothing when no document is open — an
 * empty strip saying so cost a row of a phone screen to state the obvious.
 */
export function DocTabsBar({ tabs, activeTabId, onSelect, onClose, onToggleInclude }: DocTabsBarProps) {
  if (tabs.length === 0) return null;

  // Radix owns the keyboard model (arrows, Home/End, one tab stop). The
  // document itself shows in the workbench's Document tab, not a panel here.
  return (
    <TabsPrimitive.Root
      value={activeTabId ?? ""}
      onValueChange={onSelect}
      className="flex items-stretch border-b border-border bg-background"
    >
      {/* Tab strip — horizontally scrollable, no scrollbar */}
      <TabsPrimitive.List
        aria-label="Open documents"
        className="flex min-w-0 flex-1 overflow-x-auto"
        style={{ scrollbarWidth: "none" }}
      >
        {tabs.map((tab) => (
          <DocTab
            key={tab.id}
            tab={tab}
            isActive={tab.id === activeTabId}
            onSelect={onSelect}
            onClose={onClose}
            onToggleInclude={onToggleInclude}
          />
        ))}
      </TabsPrimitive.List>
    </TabsPrimitive.Root>
  );
}
