"use client";

// The Drive workbench tab: files as tiles (or rows) with a coloured type badge,
// the owner's face and when it changed; the words searched for highlighted; a
// file the assistant just saved marked. Picking one shows its details and,
// once the assistant has read it, the start of its text. Each file can be
// added to the person's documents (GoogleDriveImport).

import { useEffect, useState } from "react";
import { MessageSquare, Star } from "lucide-react";
import { useFormat, useT } from "@/i18n";
import type { CreatedDocumentRef } from "@/lib/createdDocument";
import { AskChips, Avatar, ExternalLink, Notice, Segmented } from "./GoogleBits";
import { DriveImportAction, useDriveImports } from "./GoogleDriveImport";
import { fileBadge, highlight, safeHref, type DriveData, type DriveFile } from "./googleData";

type Layout = "grid" | "list";

function Badge({ file, size = 44 }: { file: Pick<DriveFile, "type" | "mime">; size?: number }) {
  const badge = fileBadge(file.type, file.mime);
  return (
    <span
      aria-hidden
      className="grid shrink-0 place-items-center rounded-md font-extrabold text-white shadow-sm"
      style={{ width: size, height: Math.round(size * 1.22), background: badge.colour, fontSize: Math.max(11, Math.round(size * 0.28)) }}
    >
      {badge.label}
    </span>
  );
}

function Highlighted({ text, query }: { text: string; query: string }) {
  return (
    <>
      {highlight(text, query).map((part, i) =>
        part.hit ? (
          <mark key={i} className="rounded bg-yellow-200/70 px-0.5 text-inherit dark:bg-yellow-500/30">
            {part.text}
          </mark>
        ) : (
          <span key={i}>{part.text}</span>
        ),
      )}
    </>
  );
}

export function GoogleDriveTab({
  data,
  onAsk,
  busy,
  onOpenDocument,
  className,
}: {
  data: DriveData;
  onAsk?: (text: string) => void;
  busy?: boolean;
  /** Open one of the person's documents in the workbench. */
  onOpenDocument?: (doc: CreatedDocumentRef) => void;
  className?: string;
}) {
  const t = useT("GoogleDriveTab");
  const imports = useDriveImports(data.files);
  const action = (f: DriveFile) => (
    <DriveImportAction
      file={f}
      view={imports.viewFor(f.id)}
      onAdd={(file) => void imports.add(file)}
      onApproveOpened={imports.approveOpened}
      onOpenDocument={onOpenDocument}
    />
  );
  const fmt = useFormat();
  const [layout, setLayout] = useState<Layout>("grid");
  const [picked, setPicked] = useState<string | null>(data.file?.id ?? data.files[0]?.id ?? null);
  useEffect(() => {
    if (data.file?.id) setPicked(data.file.id);
  }, [data.file?.id]);

  const listed = data.files.find((f) => f.id === picked) ?? null;
  const detail: DriveFile | null = data.file && data.file.id === picked ? { ...listed, ...data.file } : listed;
  const when = (iso: string) => fmt.relative(iso, Date.now(), { maxDays: 14 });
  const heading = data.view === "search" && data.query ? t("about", { query: data.query }) : data.view === "search" ? t("found") : t("recent");

  return (
    <div className={`flex h-full flex-col overflow-auto p-4 ${className ?? ""}`}>
      {data.notice ? <Notice>{t(`notice_${data.notice}`)}</Notice> : null}
      <div className="mb-3 flex flex-wrap items-center gap-2">
        <h2 className="text-base font-semibold tracking-tight">{heading}</h2>
        <span className="text-xs text-muted-foreground">{t("count", { count: data.files.length })}</span>
        <span className="flex-1" />
        {data.files.length ? (
          <Segmented
            label={t("layoutLabel")}
            value={layout}
            onChange={setLayout}
            options={[
              { value: "grid", label: t("grid") },
              { value: "list", label: t("list") },
            ]}
          />
        ) : null}
      </div>
      <div className="grid min-h-0 gap-4 lg:grid-cols-[minmax(0,1fr)_16rem]">
        <div className="min-w-0">
          {!data.files.length ? <p className="text-sm text-muted-foreground">{t("empty")}</p> : null}
          {layout === "grid" ? (
            <ul className="grid grid-cols-[repeat(auto-fill,minmax(10rem,1fr))] gap-3" data-testid="drive-files">
              {data.files.map((f) => (
                <li
                  key={f.id}
                  className={`flex h-full flex-col overflow-hidden rounded-lg border bg-background ${
                    f.id === picked ? "border-foreground" : f.new ? "border-emerald-600 ring-2 ring-emerald-500/30" : "border-border"
                  }`}
                >
                  <button
                    type="button"
                    onClick={() => setPicked(f.id)}
                    aria-current={f.id === picked ? "true" : undefined}
                    className="relative flex w-full flex-1 flex-col text-left hover:bg-muted/40 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring"
                  >
                    {f.new ? (
                      <span className="absolute left-2 top-2 rounded-full bg-emerald-600 px-2 py-0.5 text-[11px] font-bold text-white">{t("justSaved")}</span>
                    ) : null}
                    {f.starred ? <Star className="absolute right-2 top-2 h-4 w-4 fill-amber-400 text-amber-400" aria-label={t("starred")} /> : null}
                    <span
                      className="grid h-24 place-items-center"
                      style={{ background: `color-mix(in srgb, ${fileBadge(f.type, f.mime).colour} 9%, hsl(var(--background)))` }}
                    >
                      <Badge file={f} />
                    </span>
                    <span className="flex flex-1 flex-col p-2.5 text-xs">
                      <span className="line-clamp-2 text-[13px] font-semibold leading-snug">
                        <Highlighted text={f.title || t("untitled")} query={data.query} />
                      </span>
                      <span className="mt-auto flex items-center gap-1.5 pt-2 text-muted-foreground">
                        {f.owner || f.by ? <Avatar label={f.by || f.owner} size={20} /> : null}
                        <span className="truncate" title={f.by || f.owner || undefined}>
                          {[f.by || f.owner, when(f.modified)].filter(Boolean).join(" · ")}
                        </span>
                      </span>
                      {f.snippet ? (
                        <span className="mt-1.5 line-clamp-2 text-muted-foreground">
                          <Highlighted text={f.snippet} query={data.query} />
                        </span>
                      ) : null}
                    </span>
                  </button>
                  <div className="empty:hidden border-t border-border px-2.5 py-2">{action(f)}</div>
                </li>
              ))}
            </ul>
          ) : (
            <ul className="divide-y divide-border rounded-lg border border-border" data-testid="drive-files">
              {data.files.map((f) => (
                <li key={f.id} className={`flex items-center ${f.id === picked ? "bg-muted/60" : ""}`}>
                  <button
                    type="button"
                    onClick={() => setPicked(f.id)}
                    aria-current={f.id === picked ? "true" : undefined}
                    className="flex min-w-0 flex-1 items-center gap-3 px-3 py-2 text-left text-sm hover:bg-muted/40 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring"
                  >
                    <Badge file={f} size={28} />
                    <span className="min-w-0 flex-1 truncate font-medium" title={f.title || t("untitled")}>
                      <Highlighted text={f.title || t("untitled")} query={data.query} />
                    </span>
                    {f.new ? <span className="rounded-full bg-emerald-600 px-2 py-0.5 text-[11px] font-bold text-white">{t("justSaved")}</span> : null}
                    {f.starred ? <Star className="h-3.5 w-3.5 fill-amber-400 text-amber-400" aria-label={t("starred")} /> : null}
                    <span className="hidden w-32 truncate text-xs text-muted-foreground sm:block" title={f.owner || undefined}>
                      {f.owner}
                    </span>
                    <span className="w-20 shrink-0 text-right text-xs text-muted-foreground">{when(f.modified)}</span>
                  </button>
                  <div className="empty:hidden w-48 shrink-0 px-3 py-1.5">{action(f)}</div>
                </li>
              ))}
            </ul>
          )}
        </div>
        <aside className="min-w-0">
          {detail ? <FileCard file={detail} when={when} onAsk={onAsk} busy={busy} /> : null}
        </aside>
      </div>
    </div>
  );
}

function FileCard({ file: f, when, onAsk, busy }: { file: DriveFile; when: (iso: string) => string; onAsk?: (text: string) => void; busy?: boolean }) {
  const t = useT("GoogleDriveTab");
  const fmt = useFormat();
  const title = f.title || t("untitled");
  const rows: [string, string][] = [
    [t("owner"), f.owner],
    [t("changed"), f.modified ? [when(f.modified), f.by ? t("by", { name: f.by }) : ""].filter(Boolean).join(" ") : ""],
    [t("created"), f.created ? fmt.date(f.created, { day: "numeric", month: "short", year: "numeric" }) : ""],
    [t("shared"), f.shared ? fmt.date(f.shared, { day: "numeric", month: "short", year: "numeric" }) : ""],
    [t("size"), f.size ? fmt.bytes(f.size) : ""],
    [t("where"), f.sharedDrive ? t("sharedDrive") : ""],
  ];
  const text = f.preview || f.description || f.snippet;
  return (
    <div className="rounded-lg border border-border p-4" data-testid="drive-file-card">
      <Badge file={f} size={28} />
      <h3 className="mt-2 break-words text-base font-semibold">{title}</h3>
      <p className="text-xs text-muted-foreground">
        {[f.type, f.starred ? t("starred") : "", f.readOnly ? t("readOnly") : ""].filter(Boolean).join(" · ")}
      </p>
      <dl className="mt-3 grid grid-cols-[5.5rem_1fr] gap-x-2 gap-y-1 text-xs">
        {rows
          .filter(([, value]) => value)
          .map(([label, value]) => (
            <div key={label} className="contents">
              <dt className="text-muted-foreground">{label}</dt>
              <dd className="min-w-0 break-words">{value}</dd>
            </div>
          ))}
      </dl>
      {text ? (
        <div className="mt-3">
          {f.preview ? <p className="mb-1 text-[11px] font-semibold uppercase tracking-wide text-muted-foreground">{t("fromTheFile")}</p> : null}
          <p className="max-h-44 overflow-auto whitespace-pre-wrap rounded-md bg-muted/60 p-2 text-xs leading-relaxed">{text}</p>
          {f.previewLength && f.preview && f.previewLength > f.preview.length ? (
            <p className="mt-1 text-[11px] text-muted-foreground">{t("showingStart", { count: f.previewLength })}</p>
          ) : null}
        </div>
      ) : null}
      {f.comments ? (
        <p className="mt-2 inline-flex items-center gap-1 text-xs text-muted-foreground">
          <MessageSquare className="h-3.5 w-3.5" aria-hidden />
          {t("comments", { count: f.comments })}
        </p>
      ) : null}
      <div className="mt-3 flex flex-wrap items-center gap-2">
        {safeHref(f.url) ? (
          <ExternalLink href={safeHref(f.url)} className="rounded-md bg-primary px-3 py-1.5 text-xs font-medium text-primary-foreground hover:opacity-90">
            {t("open")}
          </ExternalLink>
        ) : null}
      </div>
      <AskChips
        asks={[
          { label: t("askAboutLabel"), message: t("askAbout", { title }) },
          ...(f.preview ? [] : [{ label: t("askReadLabel"), message: t("askRead", { title }) }]),
        ]}
        onAsk={onAsk}
        busy={busy}
      />
    </div>
  );
}
