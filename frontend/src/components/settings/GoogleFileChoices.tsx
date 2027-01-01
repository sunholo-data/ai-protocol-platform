"use client";

// Settings → Google: "Files you've decided about".
//
// When Google asks to approve a call on a file, the person can answer "don't
// ask again for this file (90 days)". Google keeps that choice where nobody can
// list or remove it, so the backend records each one, and this lists them. A
// person can block any listed file: the platform then refuses every call on it
// before Google is asked, which also overrides a saved "always".
// Nothing shows until there is something to list.
//
// Design: docs/design/v6.46.0/google-per-file-approvals.md

import { useCallback, useEffect, useState } from "react";
import { fetchWithAuth } from "@/lib/apiClient";
import { Button } from "@/components/ui/button";
import { useFormat, useT } from "@/i18n";

const URL = "/api/proxy/api/integrations/google/files";

export type FileChoice = {
  fileId: string;
  title: string;
  serverId: string;
  state: "allowed" | "expired" | "blocked";
  allowedUntil: number | null;
  decidedAt: number;
};

export function fileLink(file: Pick<FileChoice, "fileId" | "serverId">): string {
  const id = encodeURIComponent(file.fileId);
  return file.serverId === "google-sheets"
    ? `https://docs.google.com/spreadsheets/d/${id}/edit`
    : `https://drive.google.com/file/d/${id}/view`;
}

export function GoogleFileChoices() {
  const t = useT("GoogleFileChoices");
  const fmt = useFormat();
  const [files, setFiles] = useState<FileChoice[] | null>(null);
  const [loadFailed, setLoadFailed] = useState(false);
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoadFailed(false);
    try {
      const r = await fetchWithAuth(URL);
      if (!r.ok) throw new Error(`status ${r.status}`);
      const body = (await r.json()) as { files?: FileChoice[] };
      setFiles(body.files ?? []);
    } catch {
      setLoadFailed(true);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  const setBlocked = async (file: FileChoice, blocked: boolean) => {
    setBusy(file.fileId);
    setError(null);
    try {
      const r = await fetchWithAuth(`${URL}/${encodeURIComponent(file.fileId)}`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ blocked }),
      });
      if (!r.ok) throw new Error(`status ${r.status}`);
      const row = (await r.json()) as FileChoice;
      setFiles((current) => (current ?? []).map((f) => (f.fileId === row.fileId ? row : f)));
    } catch {
      setError(blocked ? t("blockFailed") : t("unblockFailed"));
    } finally {
      setBusy(null);
    }
  };

  if (loadFailed) {
    return (
      <p role="alert" className="mt-3 text-sm text-red-600">
        {t("loadFailed")}{" "}
        <button type="button" onClick={() => void load()} className="underline">
          {t("tryAgain")}
        </button>
      </p>
    );
  }
  if (!files || files.length === 0) return null;

  const until = (seconds: number | null) =>
    seconds ? fmt.date(new Date(seconds * 1000), { day: "numeric", month: "short", year: "numeric" }) : "";

  return (
    <div className="mt-4 border-t pt-3" data-testid="google-file-choices">
      <h4 className="text-sm font-semibold">{t("title")}</h4>
      <p className="text-xs text-muted-foreground">{t("body")}</p>
      <ul className="mt-2 space-y-1.5 text-sm">
        {files.map((file) => (
          <li key={file.fileId} className="flex flex-wrap items-center justify-between gap-x-3 gap-y-1">
            <span className="min-w-0">
              <a href={fileLink(file)} target="_blank" rel="noreferrer" className="font-medium underline-offset-2 hover:underline">
                {file.title || t("untitled")}
              </a>{" "}
              {/* State is spelled out, not shown by colour alone. */}
              <span className={file.state === "blocked" ? "text-amber-600" : "text-muted-foreground"}>
                {file.state === "blocked"
                  ? t("blocked")
                  : file.state === "allowed"
                    ? t("allowedUntil", { date: until(file.allowedUntil) })
                    : t("expired", { date: until(file.allowedUntil) })}
              </span>
            </span>
            <Button
              onClick={() => void setBlocked(file, file.state !== "blocked")}
              disabled={busy !== null}
              pending={busy === file.fileId}
              pendingLabel={t("saving")}
              className="h-7 px-2.5 text-xs font-normal"
            >
              {file.state === "blocked" ? t("unblock") : t("block")}
            </Button>
          </li>
        ))}
      </ul>
      {error ? (
        <p role="alert" className="mt-2 text-sm text-red-600">
          {error}
        </p>
      ) : null}
    </div>
  );
}
