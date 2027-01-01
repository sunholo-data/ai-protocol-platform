"use client";

import { createContext, forwardRef, useContext, type ComponentPropsWithoutRef, type ElementRef } from "react";
import * as TabsPrimitive from "@radix-ui/react-tabs";
import { cn } from "@/lib/utils";

/**
 * The app's tabs, on Radix: arrow keys, Home/End, one tab stop, and
 * tab ↔ panel wiring come from the primitive, so no tab bar hand-rolls them.
 *
 * - `underline` (default): a row of text tabs over a rule, for sections of a page.
 * - `pill`: a compact segmented look, for switching views of the same thing.
 *
 * `<Tabs value onValueChange>` → `<TabsList aria-label>` → `<TabsTrigger value>`
 * and `<TabsContent value>`.
 */
type Variant = "underline" | "pill";

const VariantContext = createContext<Variant>("underline");

export const Tabs = TabsPrimitive.Root;

const LIST: Record<Variant, string> = {
  underline: "flex gap-1 overflow-x-auto border-b border-border",
  pill: "inline-flex items-center gap-1 rounded-md bg-muted/60 p-0.5",
};

const TRIGGER: Record<Variant, string> = {
  underline:
    "-mb-px inline-flex min-h-[44px] shrink-0 items-center whitespace-nowrap rounded-t-[var(--radius)] border-b-2 border-transparent px-3 text-sm text-muted-foreground hover:text-foreground data-[state=active]:border-primary data-[state=active]:font-medium data-[state=active]:text-foreground md:min-h-[36px]",
  pill:
    "inline-flex min-h-[32px] shrink-0 items-center whitespace-nowrap rounded px-2.5 text-xs text-muted-foreground hover:text-foreground data-[state=active]:bg-background data-[state=active]:font-medium data-[state=active]:text-foreground data-[state=active]:shadow-sm",
};

const FOCUS = "focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring";

export const TabsList = forwardRef<
  ElementRef<typeof TabsPrimitive.List>,
  ComponentPropsWithoutRef<typeof TabsPrimitive.List> & { variant?: Variant }
>(function TabsList({ className, variant = "underline", ...props }, ref) {
  return (
    <VariantContext.Provider value={variant}>
      <TabsPrimitive.List ref={ref} className={cn(LIST[variant], className)} {...props} />
    </VariantContext.Provider>
  );
});

export const TabsTrigger = forwardRef<
  ElementRef<typeof TabsPrimitive.Trigger>,
  ComponentPropsWithoutRef<typeof TabsPrimitive.Trigger>
>(function TabsTrigger({ className, ...props }, ref) {
  const variant = useContext(VariantContext);
  return <TabsPrimitive.Trigger ref={ref} className={cn(TRIGGER[variant], FOCUS, className)} {...props} />;
});

export const TabsContent = forwardRef<
  ElementRef<typeof TabsPrimitive.Content>,
  ComponentPropsWithoutRef<typeof TabsPrimitive.Content>
>(function TabsContent({ className, ...props }, ref) {
  return <TabsPrimitive.Content ref={ref} className={cn("rounded-sm", FOCUS, className)} {...props} />;
});
