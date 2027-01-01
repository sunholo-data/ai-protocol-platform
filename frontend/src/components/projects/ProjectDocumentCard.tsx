"use client";

import { useState } from "react";
import Link from "next/link";
import { AlertCircle, FileText, RotateCw, X } from "lucide-react";
import type { ProjectDocument } from "@/hooks/useProjects";
import { removeDocumentFromProject } from "@/hooks/useProjects";
import { fetchWithAuth } from "@/lib/apiClient";
import { notifyDocumentsChanged } from "@/lib/documentEvents";
import { notifyProjectsChanged } from "@/lib/projectEvents";
import { useFormat, useT } from "@/i18n";

interface ProjectDocumentCardProps {
  projectId: string;
  doc: ProjectDocument;
  /** Where the document opens: a chat (the project page has no workbench).
   * A link, so it can open in a new tab. Null when there is no chat to open. */
  href: string | null;
}

/**
 * A document in the project page's "Project knowledge" panel: one compact row
 * (the panel is narrow), opening the document on click, with a remove button
 * that says the document itself is kept.
 */
export function ProjectDocumentRow({ projectId, doc, href }: ProjectDocumentCardProps) {
  const [removing, setRemoving] = useState(false);
  const [reparsing, setReparsing] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const when = doc.lastUsedAt ?? doc.updatedAt ?? doc.createdAt ?? null;
  const fmt = useFormat();
  const t = useT("ProjectDocumentRow");

  const isFailed = doc.parseStatus === "failed";
  const isEmptyParsed = doc.parseStatus === "parsed" && doc.blockCount === 0;
  const canRetry = isFailed || isEmptyParsed;

  async function remove() {
    setRemoving(true);
    setError(null);
    const r = await removeDocumentFromProject(projectId, doc.id);
    if (!r.ok) {
      setRemoving(false);
      setError(r.message);
    }
  }

  async function retryParse() {
    if (reparsing) return;
    setReparsing(true);
    setError(null);
    try {
      const res = await fetchWithAuth(`/api/proxy/api/documents/${encodeURIComponent(doc.id)}/reparse`, {
        method: "POST",
      });
      if (!res.ok) {
        const body = (await res.json().catch(() => ({}))) as { detail?: string | { message?: string } };
        const msg =
          typeof body.detail === "string"
            ? body.detail
            : body.detail?.message ?? `Retry failed (${res.status})`;
        setError(msg);
      } else {
        const body = (await res.json().catch(() => ({}))) as { status?: string; error?: string };
        notifyDocumentsChanged();
        notifyProjectsChanged();
        if (body.status === "failed") {
          setError(body.error || "Still couldn't read this file — try re-uploading an intact copy.");
        }
      }
    } catch {
      setError("Network error — try again.");
    } finally {
      setReparsing(false);
    }
  }

  const body = (
    <>
      <span className="block truncate text-sm text-foreground group-hover:text-primary" title={doc.originalFilename}>
        {doc.originalFilename}
      </span>
      {isFailed ? (
        <span
          className="block truncate text-xs text-destructive"
          title={doc.parseError || "Couldn't read this file"}
        >
          {t("unreadable")}
        </span>
      ) : isEmptyParsed ? (
        <span className="block truncate text-xs text-amber-700 dark:text-amber-400">
          {t("noText")}
        </span>
      ) : when ? (
        <span className="block text-xs text-muted-foreground">
          {doc.lastSessionId ? "Last used" : "Added"} {fmt.relative(when)}
        </span>
      ) : null}
    </>
  );

  return (
    <div className="group px-2 py-1.5">
      <div className="flex items-center gap-2">
        {isFailed ? (
          <AlertCircle className="h-4 w-4 shrink-0 text-destructive" aria-hidden />
        ) : (
          <FileText className="h-4 w-4 shrink-0 text-muted-foreground" aria-hidden />
        )}
        {href ? (
          <Link
            href={href}
            aria-label={`Open ${doc.originalFilename}`}
            className="min-w-0 flex-1 text-left focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary/40"
          >
            {body}
          </Link>
        ) : (
          <div className="min-w-0 flex-1">{body}</div>
        )}
        {canRetry && (
          <button
            type="button"
            onClick={() => void retryParse()}
            disabled={reparsing || removing}
            aria-label={reparsing ? `Retrying ${doc.originalFilename}…` : `Retry reading ${doc.originalFilename}`}
            aria-busy={reparsing || undefined}
            title={t("retryTitle")}
            className="inline-flex shrink-0 items-center gap-1 rounded border border-destructive/40 px-1.5 py-0.5 text-xs text-destructive hover:bg-destructive/10 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary/40 disabled:opacity-40"
          >
            <RotateCw className={`h-3 w-3 ${reparsing ? "animate-spin" : ""}`} aria-hidden />
            <span>{reparsing ? "Retrying…" : "Retry"}</span>
          </button>
        )}
        <button
          type="button"
          onClick={() => void remove()}
          disabled={removing || reparsing}
          aria-label={removing ? `Removing ${doc.originalFilename}…` : `Remove ${doc.originalFilename} from project`}
          aria-busy={removing || undefined}
          title="Take it out of this project. The document itself is kept."
          className="shrink-0 rounded p-1 text-muted-foreground opacity-60 hover:bg-muted hover:text-destructive hover:opacity-100 focus-visible:opacity-100 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary/40 disabled:opacity-40"
        >
          {removing ? <span className="text-xs">Removing…</span> : <X className="h-3.5 w-3.5" aria-hidden />}
        </button>
      </div>
      {error && (
        <p role="alert" className="mt-1 text-xs text-destructive">
          {error}
        </p>
      )}
    </div>
  );
}
