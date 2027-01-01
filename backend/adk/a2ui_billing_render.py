"""billing_report → A2UI result render.

Registers a result→A2UI mapping on the proven 7.3 path
([a2ui_result_render](a2ui_result_render.py)), so a cost report gets its own
workbench tab and is offload-exempt (a SKU breakdown can be long).

Why the Basic component tree and not the series tab (``kind: "prices"``): the
series tab draws ONLY the data model — chart, table, CSV — and hides the
component tree. A cost report's point is the comparison and the budget, which
are not a series; and a line chart drawn through service names would imply an
order that isn't there. So the report is a readable Basic tree (summary,
budgets, "what moved" as a Column of Rows — Basic has no Table) on the generic
``A2UISurfaceMount``, and the daily series rides in the data model for any
future chart, the same split the ENTSO-E render uses.

Pure functions — server-side, unit-testable, CLI-previewable
(``aiplatform a2ui render billing-report --result <file.json>``).
"""

from __future__ import annotations

import re
from typing import Any

from adk.a2ui_result_render import BASIC_CATALOG_ID, register

BILLING_SURFACE_ID = "billing_report"
BILLING_TOOL = "billing_report"

# How many breakdown lines the card shows. The full list (up to the tool's cap)
# stays in the data model.
_CARD_ROWS = 12


def _money(v: Any, cur: str) -> str:
    if not isinstance(v, int | float):
        return "—"
    return f"{v:,.0f} {cur}".strip()


def _signed_pct(p: Any) -> str:
    if not isinstance(p, int | float):
        return "new" if p is None else "—"
    return f"{p:+.0f}%"


def billing_report_to_a2ui(typed_result: Any, tool_context: Any = None) -> list[dict[str, Any]] | None:
    """Transform a ``billing_report`` result into A2UI messages; None for errors."""
    if not isinstance(typed_result, dict) or typed_result.get("error"):
        return None
    totals = typed_result.get("totals")
    if not isinstance(totals, dict) or not typed_result.get("through"):
        return None

    cur = str(typed_result.get("currency") or "")
    group_by = str(typed_result.get("group_by") or "service")
    filters = typed_result.get("filters") or {}

    components: list[dict[str, Any]] = []
    seq = 0

    def add(comp: dict[str, Any]) -> str:
        nonlocal seq
        seq += 1
        comp["id"] = f"bill-{seq}"
        components.append(comp)
        return comp["id"]

    def text(t: str, variant: str | None = None) -> str:
        c: dict[str, Any] = {"component": "Text", "text": t}
        if variant:
            c["variant"] = variant
        return add(c)

    def card(children: list[str]) -> str:
        return add({"component": "Card", "child": add({"component": "Column", "children": children})})

    # ── Summary ────────────────────────────────────────────────────────────
    month = typed_result.get("month") or ""
    scope = ", ".join(f"{k}: {v}" for k, v in filters.items())
    title = f"Cloud costs · {month}" + (f" · {scope}" if scope else "")
    days = typed_result.get("days_complete")
    dim = typed_result.get("days_in_month")
    summary = [
        text(title, "h4"),
        text(f"Through {typed_result['through']} — {days} of {dim} days complete", "caption"),
        text(
            f"Month to date {_money(totals.get('month_to_date'), cur)}  ·  "
            f"same days last month {_money(totals.get('same_days_last_month'), cur)}  "
            f"({_signed_pct(totals.get('change_pct'))})"
        ),
        text(
            f"Linear forecast {_money(totals.get('linear_forecast'), cur)}  ·  "
            f"last month in full {_money(totals.get('last_month_total'), cur)}"
        ),
    ]
    sections = [card(summary)]

    # ── Budgets ────────────────────────────────────────────────────────────
    budgets = typed_result.get("budgets") or []
    if budgets or typed_result.get("budgets_note"):
        lines = [text("Budgets", "h5")]
        for b in budgets:
            used = f" — {b['used_pct']:.0f}% used" if isinstance(b.get("used_pct"), int | float) else ""
            cap = f" · spend cap {b['spend_cap']}" if b.get("spend_cap") else ""
            scoped = " · scoped" if b.get("scoped") else ""
            lines.append(
                text(
                    f"{b.get('name')}: {_money(b.get('amount'), b.get('currency') or '')} / {b.get('period', '').lower()}{used}{scoped}{cap}"
                )
            )
        if typed_result.get("budgets_note"):
            lines.append(text(str(typed_result["budgets_note"]), "caption"))
        sections.append(card(lines))

    # ── What moved (a table as a Column of Rows) ───────────────────────────
    breakdown = [r for r in typed_result.get("breakdown") or [] if isinstance(r, dict)]
    if breakdown:
        header = add(
            {
                "component": "Row",
                "children": [
                    text(group_by.capitalize(), "caption"),
                    text("This month", "caption"),
                    text("Same days last month", "caption"),
                    text("Change", "caption"),
                ],
            }
        )
        row_ids = [header]
        for r in breakdown[:_CARD_ROWS]:
            change = r.get("change")
            change_txt = (
                f"{change:+,.0f} {cur} ({_signed_pct(r.get('change_pct'))})" if isinstance(change, int | float) else "—"
            )
            row_ids.append(
                add(
                    {
                        "component": "Row",
                        "children": [
                            text(str(r.get("name"))),
                            text(_money(r.get("month_to_date"), cur)),
                            text(_money(r.get("same_days_last_month"), cur)),
                            text(change_txt),
                        ],
                    }
                )
            )
        more = len(breakdown) - _CARD_ROWS + int(typed_result.get("breakdown_truncated") or 0)
        lines = [text(f"What moved — by {group_by}", "h5"), add({"component": "Column", "children": row_ids})]
        if more > 0:
            lines.append(text(f"…and {more} smaller lines", "caption"))
        sections.append(card(lines))

    notes = [n for n in typed_result.get("notes") or [] if isinstance(n, str)]
    if notes:
        sections.append(card([text(n, "caption") for n in notes]))

    components.append({"id": "root", "component": "Column", "children": sections})

    return [
        {"version": "v0.9", "createSurface": {"surfaceId": BILLING_SURFACE_ID, "catalogId": BASIC_CATALOG_ID}},
        {"version": "v0.9", "updateComponents": {"surfaceId": BILLING_SURFACE_ID, "components": components}},
        {
            "version": "v0.9",
            "updateDataModel": {
                "surfaceId": BILLING_SURFACE_ID,
                "value": {
                    # Declared series envelope: day-of-month on x so this month and
                    # last month overlay, ready for a chart tab with no billing
                    # knowledge.
                    "kind": "series",
                    "title": f"Daily cost · {month}",
                    "x": {"key": "day", "label": "Day of month", "type": "number"},
                    "y": [
                        {"key": "this_month", "label": "This month", "unit": cur},
                        {"key": "last_month", "label": "Last month", "unit": cur},
                    ],
                    "rows": typed_result.get("daily") or [],
                    "breakdown": breakdown,
                    "totals": totals,
                    "sourceUri": typed_result.get("source_uri"),
                },
            },
        },
    ]


_UNSAFE = re.compile(r"[^a-z0-9_.-]+")


def _slug(value: Any) -> str:
    return _UNSAFE.sub("_", str(value or "").strip().lower()).strip("_")


def _billing_surface(typed_result: Any) -> str:
    """One tab per distinct view: ``billing_report:2026-11:service[:project_x]``.

    Re-running the same view updates its tab in place; a drill-down (by SKU, or
    one project) opens beside the overview instead of replacing it.
    """
    if not isinstance(typed_result, dict):
        return BILLING_SURFACE_ID
    parts = [BILLING_SURFACE_ID, _slug(typed_result.get("month")), _slug(typed_result.get("group_by"))]
    for k, v in sorted((typed_result.get("filters") or {}).items()):
        parts.append(f"{_slug(k)}_{_slug(v)}")
    return ":".join(p for p in parts if p)


def _billing_artifact(typed_result: Any) -> dict[str, Any]:
    r = typed_result if isinstance(typed_result, dict) else {}
    filters = r.get("filters") or {}
    title = f"Cloud costs · {r.get('month') or ''} · by {r.get('group_by') or 'service'}"
    if filters:
        title += " · " + ", ".join(str(v) for v in filters.values())
    return {
        # "table" → the generic A2UISurfaceMount, which draws the Basic tree.
        "kind": "table",
        "title": title,
        "description": "Google Cloud spend from the billing export",
    }


register(
    billing_report_to_a2ui,
    tool_names=[BILLING_TOOL],
    name="billing-report",
    surface=_billing_surface,
    artifact_meta=_billing_artifact,
)
