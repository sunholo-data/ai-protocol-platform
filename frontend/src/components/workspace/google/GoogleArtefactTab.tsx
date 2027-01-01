"use client";

// A Google Calendar / Gmail / Drive / Sheets Result tab. The backend
// (adk/a2ui_google_render.py + a2ui_google_data.py) sends each result twice on
// the same surface: as A2UI text any client can show, and as structured data at
// `/google` that these tabs draw as a week grid, conversations, file tiles and
// a spreadsheet grid.
// A surface without the data (an older chat) shows the text view.

import type { ReactNode } from "react";
import type { CreatedDocumentRef } from "@/lib/createdDocument";
import { useSurfaceState } from "@/providers/SurfaceRegistry";
import { GoogleCalendarTab } from "./GoogleCalendarTab";
import { GoogleDriveTab } from "./GoogleDriveTab";
import { GoogleMailTab } from "./GoogleMailTab";
import { GoogleSheetsTab } from "./GoogleSheetsTab";
import type { CalendarData, DriveData, MailData, SheetsData } from "./googleData";

export const GOOGLE_ARTEFACT_KINDS = new Set(["google_calendar", "google_gmail", "google_drive", "google_sheets"]);

export function GoogleArtefactTab({
  surfaceId,
  fallback,
  onAsk,
  busy,
  onOpenDocument,
  className,
}: {
  surfaceId: string;
  /** What to show when the surface carries no structured data. */
  fallback: ReactNode;
  /** Send a follow-up to the chat. */
  onAsk?: (text: string) => void;
  /** A reply is running; follow-ups wait. */
  busy?: boolean;
  /** Open one of the person's documents in the workbench (a Drive file added to documents). */
  onOpenDocument?: (doc: CreatedDocumentRef) => void;
  className?: string;
}) {
  const state = useSurfaceState(surfaceId);
  const root = (state?.surface?.dataModel?.get("/") ?? null) as { google?: CalendarData | MailData | DriveData | SheetsData } | null;
  const data = root?.google;
  const props = { onAsk, busy, className };
  if (data?.product === "calendar" && Array.isArray(data.events)) return <GoogleCalendarTab data={data} {...props} />;
  if (data?.product === "gmail" && Array.isArray(data.threads)) return <GoogleMailTab data={data} {...props} />;
  if (data?.product === "drive" && Array.isArray(data.files)) return <GoogleDriveTab data={data} onOpenDocument={onOpenDocument} {...props} />;
  if (data?.product === "sheets" && Array.isArray(data.tabs) && data.grids) return <GoogleSheetsTab data={data} {...props} />;
  return <>{fallback}</>;
}
