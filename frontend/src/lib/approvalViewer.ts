// Approval links (`/approve/<id>`) open as a dialog over the chat when a chat
// is on screen, instead of navigating away. The chat's approval tray registers
// itself as the opener; anywhere else the link stays a normal page link.

const APPROVE_PATH = /^\/approve\/([^/?#]+)\/?$/;

/** The approval id in an approve link (relative or absolute http/https), else null. */
export function parseApprovalHref(href: string): string | null {
  let url: URL;
  try {
    url = new URL(href, "http://relative.invalid");
  } catch {
    return null;
  }
  if (url.protocol !== "http:" && url.protocol !== "https:") return null;
  const m = APPROVE_PATH.exec(url.pathname);
  if (!m) return null;
  try {
    return decodeURIComponent(m[1]);
  } catch {
    return null;
  }
}

type Opener = (id: string) => void;
let opener: Opener | null = null;

/** The chat's tray calls this on mount; the returned function unregisters it. */
export function registerApprovalOpener(fn: Opener): () => void {
  opener = fn;
  return () => {
    if (opener === fn) opener = null;
  };
}

/** Open approval `id` in the chat's dialog. False when no chat is listening. */
export function openApprovalInChat(id: string): boolean {
  if (!opener) return false;
  opener(id);
  return true;
}
