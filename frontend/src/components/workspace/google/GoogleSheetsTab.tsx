"use client";

// The Sheets workbench tab: the cells the assistant read or wrote, as a grid
// with column letters and row numbers, the spreadsheet's tabs along the top,
// and the cells the last change touched marked. Picking a cell shows its value
// and offers to ask about it.

import { useEffect, useMemo, useState } from "react";
import { Sheet } from "lucide-react";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { useT } from "@/i18n";
import { AskChips, ExternalLink, Notice } from "./GoogleBits";
import { cellName, columnName, looksNumeric, safeHref, type SheetCell, type SheetsData } from "./googleData";

function CellValue({ value }: { value: SheetCell }) {
  const t = useT("GoogleSheetsTab");
  if (typeof value === "boolean") return <>{value ? t("yes") : t("no")}</>;
  // As written in the sheet: no locale grouping (a year 2026 must not read "2,026").
  return <>{String(value)}</>;
}

export function GoogleSheetsTab({
  data,
  onAsk,
  busy,
  className,
}: {
  data: SheetsData;
  onAsk?: (text: string) => void;
  busy?: boolean;
  className?: string;
}) {
  const t = useT("GoogleSheetsTab");
  const [tab, setTab] = useState(data.tab);
  const [picked, setPicked] = useState<[number, number] | null>(null);
  useEffect(() => {
    setTab(data.tab);
    setPicked(null);
  }, [data.tab, data.book.id]);

  const title = data.book.title || t("untitled");
  const grid = data.grids[tab];
  const [top, left] = grid?.origin ?? [0, 0];
  const values = grid?.values ?? [];
  const width = values.reduce((w, row) => Math.max(w, row.length), 0);
  const changedTab = data.changedTab ?? data.tab;
  const changed = useMemo(
    () => new Set(tab === changedTab ? data.changed.map(([r, c]) => `${r},${c}`) : []),
    [tab, changedTab, data.changed],
  );
  const current = data.tabs.find((x) => x.title === tab);
  const tabKey = String(Math.max(0, data.tabs.findIndex((x) => x.title === tab)));
  const pickedValue = picked ? values[picked[0] - top]?.[picked[1] - left] : undefined;
  const pickedName = picked ? cellName(picked[0], picked[1]) : "";

  return (
    <div className={`flex h-full flex-col overflow-hidden p-4 ${className ?? ""}`}>
      {data.notice ? (
        <Notice>
          {t(`notice_${data.notice}`, { range: data.detail, count: Number(data.detail) || 0 })}
          {data.changed.length ? <span className="ml-2 text-muted-foreground">{t("changedCount", { count: data.changed.length })}</span> : null}
        </Notice>
      ) : null}
      <div className="mb-2 flex flex-wrap items-center gap-2">
        <span aria-hidden className="grid h-7 w-6 shrink-0 place-items-center rounded bg-emerald-600 text-white">
          <Sheet className="h-4 w-4" />
        </span>
        <h2 className="min-w-0 truncate text-base font-semibold tracking-tight">{title}</h2>
        <span className="flex-1" />
        {safeHref(data.book.url) ? (
          <ExternalLink href={safeHref(data.book.url)} className="rounded-md bg-primary px-3 py-1.5 text-xs font-medium text-primary-foreground hover:opacity-90">
            {t("open")}
          </ExternalLink>
        ) : null}
      </div>

      {/* Sheet titles often have spaces ("Sheet 1"), which break the tab ↔
          panel id references, so tabs are keyed by position. */}
      <Tabs
        value={tabKey}
        onValueChange={(v) => {
          setTab(data.tabs[Number(v)]?.title ?? tab);
          setPicked(null);
        }}
        className="flex min-h-0 flex-1 flex-col"
      >
        {data.tabs.length ? (
          <TabsList aria-label={t("tabsLabel")} className="mb-2">
            {data.tabs.map((x, i) => (
              <TabsTrigger key={x.title} value={String(i)} className="text-xs">
                {x.title}
                {!x.loaded ? <span className="ml-1.5 text-[11px] text-muted-foreground">{t("notRead")}</span> : null}
              </TabsTrigger>
            ))}
          </TabsList>
        ) : null}

        <TabsContent value={tabKey} className="flex min-h-0 flex-1 flex-col">
          {current?.rows && current?.cols ? (
            <p className="mb-2 text-xs text-muted-foreground">{t("size", { rows: current.rows, cols: current.cols })}</p>
          ) : null}

          {values.length ? (
            <div className="min-h-0 flex-1 overflow-auto rounded-md border border-border" data-testid="sheet-grid">
              <table aria-label={t("grid", { tab })} className="border-collapse text-xs">
                <thead className="sticky top-0 z-10">
                  <tr>
                    <th className="sticky left-0 z-20 min-w-10 border-b border-r border-border bg-muted" />
                    {Array.from({ length: width }, (_, j) => (
                      <th key={j} scope="col" className="min-w-20 border-b border-r border-border bg-muted px-2 py-1 font-medium text-muted-foreground">
                        {columnName(left + j)}
                      </th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {values.map((row, i) => (
                    <tr key={i}>
                      <th scope="row" className="sticky left-0 border-b border-r border-border bg-muted px-2 py-1 text-right font-medium tabular-nums text-muted-foreground">
                        {top + i + 1}
                      </th>
                      {Array.from({ length: width }, (_, j) => {
                        const r = top + i;
                        const c = left + j;
                        const value = row[j] ?? "";
                        const isChanged = changed.has(`${r},${c}`);
                        const isPicked = picked?.[0] === r && picked?.[1] === c;
                        const numeric = looksNumeric(value);
                        return (
                          <td
                            key={j}
                            data-changed={isChanged || undefined}
                            title={isChanged ? t("changedCell") : undefined}
                            className={`max-w-64 truncate border-b border-r border-border p-0 ${
                              isChanged ? "bg-emerald-500/15" : r === 0 && top === 0 ? "bg-muted/40 font-semibold" : ""
                            } ${numeric ? "text-right tabular-nums" : ""}`}
                          >
                            <button
                              type="button"
                              aria-label={cellName(r, c)}
                              aria-pressed={isPicked}
                              onClick={() => setPicked([r, c])}
                              className={`block h-full min-h-6 w-full truncate px-2 py-1 text-inherit ${
                                numeric ? "text-right" : "text-left"
                              } ${isPicked ? "outline outline-2 -outline-offset-2 outline-primary" : isChanged ? "outline outline-1 -outline-offset-1 outline-emerald-600" : ""}`}
                            >
                              <CellValue value={value} />
                            </button>
                          </td>
                        );
                      })}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : (
            <p className="text-sm text-muted-foreground">{data.tabs.length ? t("empty") : t("emptyBook")}</p>
          )}
        </TabsContent>
      </Tabs>

      <div className="mt-2 min-h-6 text-xs" aria-live="polite">
        {picked ? (
          <p className="flex min-w-0 items-center gap-2">
            <span className="rounded bg-muted px-1.5 py-0.5 font-mono font-semibold">{pickedName}</span>
            <span className="truncate">{pickedValue === undefined || pickedValue === "" ? "" : <CellValue value={pickedValue} />}</span>
          </p>
        ) : values.length ? (
          <p className="text-muted-foreground">{t("pickHint")}</p>
        ) : null}
      </div>

      <AskChips
        asks={[
          ...(picked ? [{ label: t("askCellLabel", { cell: pickedName }), message: t("askCell", { cell: pickedName, tab, title }) }] : []),
          ...(values.length
            ? [{ label: t("askSummaryLabel"), message: t("askSummary", { tab, title }) }]
            : tab
              ? [{ label: t("askReadLabel"), message: t("askRead", { tab, title }) }]
              : []),
          ...data.others
            .filter((o) => o.title)
            .map((o) => ({ label: t("askOtherLabel", { title: o.title }), message: t("askOther", { title: o.title }) })),
        ]}
        onAsk={onAsk}
        busy={busy}
      />
    </div>
  );
}
