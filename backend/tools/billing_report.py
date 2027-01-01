"""billing_report — what this deployment's Google Cloud bill is doing, and why.

Every fork of the platform runs on a Google Cloud billing account, and the first
cost question is always the same: *we are at N% of budget, is that normal, and
what moved?* This tool answers it from the deployment's own data.

There is no Google API that returns spend (verified 2026-11-10). The October-2026
"spend caps" release added cap CONFIGURATION to the Budget API, not cost figures,
and live costs exist only in the console. Spend broken down by project, service
and SKU comes from exactly one place: the Cloud Billing export to BigQuery. So:

  * ``BILLING_EXPORT_TABLE`` — the fully-qualified export table, e.g.
    ``ops-project.billing_export.gcp_billing_export_v1_XXXXXX_XXXXXX_XXXXXX``
    (standard export; the ``…_resource_v1_…`` detailed table works too). Empty
    means "not configured", and the tool says so rather than guessing.
  * The Budget API supplies what the spend is measured AGAINST (amount,
    thresholds, spend-cap state). Its billing account is parsed from the export
    table's suffix, or ``BILLING_ACCOUNT_ID`` overrides it. Budgets are optional:
    a failure there degrades to a note, never the whole report.

Three properties of the export shape every query here, each learnt against real
data before this was written:

  1. **Bucket by usage date in Pacific time, not ``invoice.month``.** Billing
     months run on America/Los_Angeles, and the invoice month pulls in boundary
     rows (31 Oct usage lands in the November invoice), which made a naive
     "data through day N" read 31 on the 10th.
  2. **The newest usage day is always partial** (rows keep arriving for ~24h),
     so comparisons run on COMPLETE days only — ``through`` is the last complete
     day, and "last month" means the same days of last month. Comparing a
     partial today against a full day reads as a fake drop.
  3. **Monthly charges are front-loaded.** Subscriptions and some commitments
     bill on the 1st, so a linear forecast over-projects early in the month.
     The result carries both the forecast and the daily series so the reader
     (and the model) can see a day-1 spike for what it is.

Access: cost data is the OPERATOR's financial data, so the tool is gated to
platform admins in ``adk.callbacks.make_permission_enforcer`` (fails closed) and
the shipped skill is tagged ``aitana-admin``. Everything stays inside the
deployment's own GCP edge: BigQuery and the Budget API run as the backend's
service account.
"""

from __future__ import annotations

import asyncio
import calendar
import logging
import os
import re
from datetime import date
from typing import Any

from google.adk.tools import ToolContext

log = logging.getLogger(__name__)

BILLING_TOOL = "billing_report"

# A table reference is interpolated into SQL (BigQuery cannot bind a table name),
# so it must match a strict shape: project.dataset.table, no quoting, no spaces.
_TABLE_RE = re.compile(r"^[a-z][a-z0-9-]{4,61}[a-z0-9]\.[A-Za-z0-9_]{1,1024}\.[A-Za-z0-9_]{1,1024}$")
_ACCOUNT_FROM_TABLE_RE = re.compile(r"_([0-9A-F]{6})_([0-9A-F]{6})_([0-9A-F]{6})$")
_ACCOUNT_RE = re.compile(r"^[0-9A-F]{6}-[0-9A-F]{6}-[0-9A-F]{6}$")

# group_by → the SQL expression it groups on. The expressions are fixed here and
# only ever SELECTED by key, so the user's words never reach the SQL text.
_GROUPINGS: dict[str, str] = {
    "service": "service.description",
    "project": "COALESCE(project.name, project.id, '(no project)')",
    "sku": "CONCAT(service.description, ' — ', sku.description)",
    "location": "COALESCE(location.region, location.location, '(global)')",
}
_GROUP_ALIASES = {
    "services": "service",
    "product": "service",
    "projects": "project",
    "skus": "sku",
    "region": "location",
    "regions": "location",
    "locations": "location",
}

_MAX_BREAKDOWN_ROWS = 25
_PACIFIC = "America/Los_Angeles"


def _export_table() -> str:
    # Read per call, not at import: a long-lived container must see a config
    # change after a redeploy, and tests set it without reloading the module.
    return os.environ.get("BILLING_EXPORT_TABLE", "").strip()


def billing_account_id(table: str) -> str:
    """The billing account the export belongs to: env override, else the table suffix.

    The standard export table is ``gcp_billing_export_v1_<ID with _ for ->``, so
    the account is recoverable without another knob. Returns "" when neither
    source yields a well-formed id.
    """
    override = os.environ.get("BILLING_ACCOUNT_ID", "").strip().upper()
    if _ACCOUNT_RE.match(override):
        return override
    m = _ACCOUNT_FROM_TABLE_RE.search(table or "")
    return "-".join(m.groups()) if m else ""


def normalise_group_by(group_by: str) -> str | None:
    """Friendly → canonical grouping ("by project", "SKUs" → "project", "sku")."""
    g = (group_by or "service").strip().lower()
    g = g.removeprefix("by ").strip()
    g = _GROUP_ALIASES.get(g, g)
    return g if g in _GROUPINGS else None


def _filters_sql(project: str, service: str) -> tuple[str, list[tuple[str, str]]]:
    """Optional filters as SQL + bound params. Friendly names accepted (CLAUDE.md #9):
    a project matches its id OR display name; a service matches by substring."""
    clauses, params = [], []
    if project:
        clauses.append("(LOWER(project.id) = LOWER(@project) OR LOWER(project.name) = LOWER(@project))")
        params.append(("project", project))
    if service:
        clauses.append("LOWER(service.description) LIKE CONCAT('%', LOWER(@service), '%')")
        params.append(("service", service))
    return ("".join(f"\n      AND {c}" for c in clauses), params)


def build_queries(table: str, group_by: str, project: str = "", service: str = "") -> dict[str, Any]:
    """The two queries (breakdown + daily) and their bound params. Pure, testable.

    ``through`` — the last COMPLETE usage day — is computed over the UNFILTERED
    table, so a filter to a quiet project cannot pull the window back to the last
    day that project happened to have usage.
    """
    if not _TABLE_RE.match(table):
        raise ValueError(f"BILLING_EXPORT_TABLE is not a project.dataset.table reference: {table!r}")
    group_expr = _GROUPINGS[group_by]
    where_extra, params = _filters_sql(project, service)

    # Partition pruning: ONE constant floor for both CTEs, three months back. Not
    # a short "recent partitions" window for `through`: a BACKFILL writes rows
    # into partitions by their usage date, so on a newly enabled export the
    # newest data can sit weeks back (measured 2026-11-10 — a 7-day window found
    # nothing while the export held September). Three months also covers "last
    # month" when `through` is itself in the previous month (the 1st, or a
    # backfill still catching up). Only usage_start_time is scanned for `w`.
    common = f"""
    WITH w AS (
      SELECT DATE_SUB(MAX(DATE(usage_start_time, "{_PACIFIC}")), INTERVAL 1 DAY) AS through_d
      FROM `{table}`
      WHERE DATE(_PARTITIONTIME) >= DATE_SUB(DATE_TRUNC(CURRENT_DATE(), MONTH), INTERVAL 3 MONTH)
    ),
    base AS (
      SELECT
        DATE(usage_start_time, "{_PACIFIC}") AS ud,
        {{group_expr}} AS k,
        currency,
        cost AS gross,
        cost + IFNULL((SELECT SUM(c.amount) FROM UNNEST(credits) AS c), 0) AS net
      FROM `{table}`
      WHERE DATE(_PARTITIONTIME) >= DATE_SUB(DATE_TRUNC(CURRENT_DATE(), MONTH), INTERVAL 3 MONTH){where_extra}
    ),
    b AS (
      SELECT base.*, w.through_d, DATE_TRUNC(w.through_d, MONTH) AS m0 FROM base, w
    )"""

    breakdown = (
        common.replace("{group_expr}", group_expr)
        + """
    SELECT
      k,
      ANY_VALUE(currency) AS currency,
      SUM(IF(ud BETWEEN m0 AND through_d, net, 0)) AS mtd,
      SUM(IF(ud BETWEEN m0 AND through_d, gross, 0)) AS mtd_gross,
      SUM(IF(ud BETWEEN DATE_SUB(m0, INTERVAL 1 MONTH) AND DATE_SUB(through_d, INTERVAL 1 MONTH), net, 0))
        AS prev_same_days,
      SUM(IF(ud >= DATE_SUB(m0, INTERVAL 1 MONTH) AND ud < m0, net, 0)) AS prev_full,
      ANY_VALUE(through_d) AS through_d
    FROM b
    GROUP BY k
    """
    )
    daily = (
        common.replace("{group_expr}", "''")
        + """
    SELECT
      EXTRACT(DAY FROM ud) AS day,
      IF(ud >= m0, 'this_month', 'last_month') AS which,
      SUM(net) AS net,
      ANY_VALUE(through_d) AS through_d
    FROM b
    WHERE ud >= DATE_SUB(m0, INTERVAL 1 MONTH) AND ud <= through_d
    GROUP BY day, which
    ORDER BY day
    """
    )
    return {"breakdown": breakdown, "daily": daily, "params": params}


def _run_query(sql: str, params: list[tuple[str, str]]) -> list[dict[str, Any]]:
    """Blocking BigQuery call — always invoked via ``asyncio.to_thread``."""
    from google.cloud import bigquery

    # Billed to the runtime project (where the backend SA holds jobUser); the
    # export table is fully qualified, so it can live in another project.
    client = bigquery.Client()
    job_config = bigquery.QueryJobConfig(
        query_parameters=[bigquery.ScalarQueryParameter(n, "STRING", v) for n, v in params]
    )
    return [dict(row.items()) for row in client.query(sql, job_config=job_config).result()]


def _list_budgets(account: str) -> list[dict[str, Any]]:
    """Blocking Budget API call (REST via google-auth; no extra dependency)."""
    import google.auth
    from google.auth.transport.requests import AuthorizedSession

    creds, _ = google.auth.default(scopes=["https://www.googleapis.com/auth/cloud-platform"])
    session = AuthorizedSession(creds)
    url = f"https://billingbudgets.googleapis.com/v1/billingAccounts/{account}/budgets"
    budgets: list[dict[str, Any]] = []
    page = ""
    for _ in range(10):  # a billing account with >500 budgets is not this tool's case
        resp = session.get(url, params={"pageToken": page} if page else None, timeout=20)
        resp.raise_for_status()
        data = resp.json()
        budgets += data.get("budgets", [])
        page = data.get("nextPageToken", "")
        if not page:
            break
    return budgets


def _money(m: dict[str, Any] | None) -> tuple[float | None, str]:
    if not m:
        return None, ""
    return float(m.get("units", 0) or 0) + float(m.get("nanos", 0) or 0) / 1e9, m.get("currencyCode", "")


def summarise_budgets(
    raw: list[dict[str, Any]], *, mtd_net: float, mtd_gross: float, currency: str, account_wide: bool = True
) -> list[dict[str, Any]]:
    """Budgets → the figures a reader needs, with % used computed like the budget does.

    A budget that EXCLUDES credits is measured on gross cost; otherwise on net.
    Scoped budgets (to projects/services/labels) are reported but carry no
    percentage — the account-wide month-to-date figure is not what they measure.
    Percentages are only computed for MONTH budgets, since the window is a month.
    """
    out = []
    for b in raw:
        f = b.get("budgetFilter") or {}
        amount, cur = _money((b.get("amount") or {}).get("specifiedAmount"))
        excludes_credits = f.get("creditTypesTreatment") == "EXCLUDE_ALL_CREDITS"
        scoped = bool(f.get("projects") or f.get("services") or f.get("labels") or f.get("subaccounts"))
        period = f.get("calendarPeriod") or ("CUSTOM" if f.get("customPeriod") else "MONTH")
        item: dict[str, Any] = {
            "name": b.get("displayName") or "(unnamed budget)",
            "amount": amount,
            "currency": cur,
            "period": period,
            "basis": "gross (credits excluded)" if excludes_credits else "net of credits",
            "scoped": scoped,
            "alert_thresholds": sorted(
                {
                    f"{round(float(t.get('thresholdPercent', 0)) * 100)}%"
                    + (" forecast" if t.get("spendBasis") == "FORECASTED_SPEND" else "")
                    for t in b.get("thresholdRules", [])
                }
            ),
        }
        cap = (b.get("spendCap") or {}).get("outputState")
        if cap:
            item["spend_cap"] = cap
        if account_wide and amount and not scoped and period == "MONTH" and cur == currency:
            spent = mtd_gross if excludes_credits else mtd_net
            item["used_pct"] = round(100 * spent / amount, 1)
        out.append(item)
    return out


def _pct(new: float, old: float) -> float | None:
    return None if not old else round(100 * (new - old) / abs(old), 1)


def assemble(
    breakdown_rows: list[dict[str, Any]],
    daily_rows: list[dict[str, Any]],
    *,
    group_by: str,
    table: str,
    project: str = "",
    service: str = "",
    today: date | None = None,
) -> dict[str, Any]:
    """Query rows → the typed result. Pure, testable."""
    through: date | None = next((r.get("through_d") for r in breakdown_rows if r.get("through_d")), None)
    currency = next((r.get("currency") for r in breakdown_rows if r.get("currency")), "") or ""

    rows = []
    for r in breakdown_rows:
        mtd, prev = float(r.get("mtd") or 0), float(r.get("prev_same_days") or 0)
        prev_full = float(r.get("prev_full") or 0)
        if abs(mtd) < 0.005 and abs(prev) < 0.005 and abs(prev_full) < 0.005:
            continue
        rows.append(
            {
                "name": str(r.get("k") or "(unlabelled)"),
                "month_to_date": round(mtd, 2),
                "same_days_last_month": round(prev, 2),
                "change": round(mtd - prev, 2),
                "change_pct": _pct(mtd, prev),
                "last_month_total": round(prev_full, 2),
            }
        )
    totals_mtd = sum(float(r.get("mtd") or 0) for r in breakdown_rows)
    totals_gross = sum(float(r.get("mtd_gross") or 0) for r in breakdown_rows)
    totals_prev = sum(float(r.get("prev_same_days") or 0) for r in breakdown_rows)
    totals_prev_full = sum(float(r.get("prev_full") or 0) for r in breakdown_rows)

    # Rank by what MOVED (absolute change), the question this tool exists for;
    # the biggest line items are a sort away in the table.
    rows.sort(key=lambda x: (-abs(x["change"]), -x["month_to_date"]))
    truncated = max(0, len(rows) - _MAX_BREAKDOWN_ROWS)
    rows = rows[:_MAX_BREAKDOWN_ROWS]

    by_day: dict[int, dict[str, Any]] = {}
    for r in daily_rows:
        d = int(r["day"])
        by_day.setdefault(d, {"day": d, "this_month": None, "last_month": None})[str(r["which"])] = round(
            float(r.get("net") or 0), 2
        )
    daily = [by_day[d] for d in sorted(by_day)]

    days_complete = through.day if through else 0
    days_in_month = calendar.monthrange(through.year, through.month)[1] if through else 0
    forecast = round(totals_mtd / days_complete * days_in_month, 2) if days_complete else None

    notes = [
        "Figures are net of credits, by usage date (Pacific time, as Google bills), "
        "over COMPLETE days only — the newest day is still arriving and is excluded.",
        "The linear forecast assumes every day costs the month-to-date average; "
        "charges billed on the 1st (subscriptions, commitments) make it over-project early "
        "in the month — check the daily series for a day-1 spike.",
    ]
    # A normal export trails by ~1-2 days. Much more means a backfill is still
    # loading (one day at a time, up to five days) or the export stopped — and
    # the report is about an EARLIER month than the reader thinks. Say so first.
    lag = ((today or date.today()) - through).days if through else 0
    if lag > 3:
        notes.insert(
            0,
            f"The billing export is {lag} days behind — its newest complete day is {through.isoformat()}. "
            "A newly enabled export backfills one day at a time (up to five days); otherwise the "
            "export may have stopped. These figures describe that period, not the current month.",
        )

    return {
        "month": through.strftime("%Y-%m") if through else None,
        "export_lag_days": lag,
        "through": through.isoformat() if through else None,
        "days_complete": days_complete,
        "days_in_month": days_in_month,
        "currency": currency,
        "group_by": group_by,
        "filters": {k: v for k, v in {"project": project, "service": service}.items() if v},
        "totals": {
            "month_to_date": round(totals_mtd, 2),
            "month_to_date_gross": round(totals_gross, 2),
            "same_days_last_month": round(totals_prev, 2),
            "change_pct": _pct(totals_mtd, totals_prev),
            "last_month_total": round(totals_prev_full, 2),
            "linear_forecast": forecast,
        },
        "breakdown": rows,
        "breakdown_truncated": truncated,
        "daily": daily,
        "notes": notes,
        "source_uri": f"bq://{table}",
    }


def _not_configured() -> dict[str, Any]:
    return {
        "error": (
            "Cloud billing data is not configured for this deployment: BILLING_EXPORT_TABLE is unset. "
            "Enable the Cloud Billing export to BigQuery (console → Billing → Billing export → "
            "Standard usage cost; choose a MULTI-REGION dataset such as EU so the previous month "
            "is backfilled), then set BILLING_EXPORT_TABLE to project.dataset.table via the "
            "_BILLING_EXPORT_TABLE deploy substitution."
        ),
        "configured": False,
    }


def _bq_error(exc: Exception, table: str) -> dict[str, Any]:
    msg = str(exc)
    project = table.split(".", 1)[0]
    if "403" in msg or "Access Denied" in msg or "Permission" in msg or "bigquery.jobs.create" in msg:
        return {
            "error": (
                "The billing export is not readable by this deployment's service account. Grant it "
                f"roles/bigquery.dataViewer on the export dataset in {project}, and "
                "roles/bigquery.jobUser on the project the backend runs in."
            ),
            "error_type": "permission_denied",
            "source_uri": f"bq://{table}",
        }
    if "Not found" in msg or "404" in msg:
        return {
            "error": (
                f"The billing export table {table} does not exist (yet). A newly enabled export "
                "creates its table with the first load, which can take a few hours; the backfill "
                "of the previous month can take up to five days."
            ),
            "error_type": "not_found",
            "source_uri": f"bq://{table}",
        }
    return {"error": f"BigQuery query failed: {msg}", "source_uri": f"bq://{table}"}


async def billing_report(
    group_by: str = "service",
    project: str = "",
    service: str = "",
    tool_context: ToolContext = None,
) -> dict[str, Any]:
    """Report this deployment's Google Cloud spend: month to date, against last month and the budget.

    Use for any question about cloud COST or the BILL — "why are we at 50% of
    budget already?", "what is costing the most?", "did Vertex AI spend go up?",
    "which project is expensive?". Call it with no arguments for the overview
    (by service); call it again with a different `group_by` or a filter to drill
    in. Never estimate costs from memory or list prices — this reads the actual
    billing data.

    The result compares month-to-date spend with the SAME number of days of last
    month (complete days only), lists what moved most, gives a daily series for
    both months, a linear forecast, and every budget with % used. When you
    explain a rise, name the lines that moved, and say if the daily series shows
    a charge on the 1st (monthly subscriptions bill up front, so early-month
    spend is naturally ahead of a straight line).

    Args:
        group_by: How to break the spend down: "service" (default), "project",
            "sku" (most detailed — use it to explain a service that moved), or
            "location".
        project: Optional — only this project (its id or display name).
        service: Optional — only services whose name contains this text, e.g.
            "Vertex AI", "Cloud Run", "BigQuery".

    Returns:
        {month, through, days_complete, days_in_month, currency, totals{
        month_to_date, same_days_last_month, change_pct, last_month_total,
        linear_forecast}, breakdown[{name, month_to_date, same_days_last_month,
        change, change_pct, last_month_total}], daily[{day, this_month,
        last_month}], budgets[{name, amount, used_pct, ...}], notes} — or
        {error, ...} explaining what is missing.
    """
    table = _export_table()
    if not table:
        return _not_configured()
    canonical = normalise_group_by(group_by)
    if canonical is None:
        return {"error": f"Unknown group_by {group_by!r}. Use one of: {', '.join(_GROUPINGS)}."}
    project, service = (project or "").strip(), (service or "").strip()

    try:
        queries = build_queries(table, canonical, project, service)
    except ValueError as exc:
        return {"error": str(exc), "configured": False}

    try:
        breakdown_rows, daily_rows = await asyncio.gather(
            asyncio.to_thread(_run_query, queries["breakdown"], queries["params"]),
            asyncio.to_thread(_run_query, queries["daily"], queries["params"]),
        )
    except Exception as exc:  # every failure becomes a readable result
        log.warning("billing_report: BigQuery failed (table=%s): %s", table, exc)
        return _bq_error(exc, table)

    result = assemble(breakdown_rows, daily_rows, group_by=canonical, table=table, project=project, service=service)
    if not result["through"]:
        result["error"] = "The billing export has no complete day of data yet" + (
            " for that filter." if project or service else ". A newly enabled export can take a few hours."
        )
        return result

    account = billing_account_id(table)
    if not account:
        result["budgets_note"] = "Budgets skipped: the billing account could not be derived (set BILLING_ACCOUNT_ID)."
        return result
    try:
        raw = await asyncio.to_thread(_list_budgets, account)
        result["budgets"] = summarise_budgets(
            raw,
            mtd_net=result["totals"]["month_to_date"],
            mtd_gross=result["totals"]["month_to_date_gross"],
            currency=result["currency"],
            # A filtered total is not what an account-wide budget measures.
            account_wide=not (project or service),
        )
    except Exception as exc:  # budgets are optional context, never fatal
        log.info("billing_report: budgets unavailable for %s: %s", account, exc)
        result["budgets_note"] = (
            "Budgets could not be read (needs the Cloud Billing Budget API enabled on the backend's "
            "project and Billing Account Viewer for its service account): " + str(exc)[:200]
        )
    return result
