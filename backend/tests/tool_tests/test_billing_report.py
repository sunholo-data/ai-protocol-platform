"""Tests for tools/billing_report.py.

The SQL itself was run against a real standard billing export while this was
written (the queries in ``build_queries`` are what ran); these tests pin the
pieces that decide correctness around it: grouping is chosen from a fixed map,
filters are bound parameters, the table reference is validated before it is
interpolated, totals/forecast/budget % are computed the way the budget does,
and every failure becomes a readable result rather than an exception.
"""

from __future__ import annotations

from datetime import date
from unittest.mock import patch

import pytest

from tools import billing_report as br

TABLE = "ops-project.billing_export.gcp_billing_export_v1_0A0A0A_0B0B0B_0C0C0C"
# Joined here, not written out: a literal ID looks like a real account to secret scanners.
ACCOUNT = "-".join(("0A0A0A", "0B0B0B", "0C0C0C"))
OVERRIDE_ACCOUNT = "-".join(("0D0D0D", "0E0E0E", "0F0F0F"))


@pytest.fixture
def configured(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("BILLING_EXPORT_TABLE", TABLE)
    monkeypatch.delenv("BILLING_ACCOUNT_ID", raising=False)


# --- configuration ------------------------------------------------------------


async def test_unconfigured_says_so(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.delenv("BILLING_EXPORT_TABLE", raising=False)
    with patch.object(br, "_run_query") as run:
        out = await br.billing_report()
    run.assert_not_called()
    assert out["configured"] is False
    assert "BILLING_EXPORT_TABLE" in out["error"]
    assert "MULTI-REGION" in out["error"]  # the backfill trap is named up front


def test_billing_account_derived_from_table_suffix(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.delenv("BILLING_ACCOUNT_ID", raising=False)
    assert br.billing_account_id(TABLE) == ACCOUNT
    assert br.billing_account_id("p.d.not_an_export") == ""
    monkeypatch.setenv("BILLING_ACCOUNT_ID", OVERRIDE_ACCOUNT.lower())
    assert br.billing_account_id(TABLE) == OVERRIDE_ACCOUNT


@pytest.mark.parametrize(
    "bad",
    ["project.dataset", "proj.ds.t; DROP TABLE x", "proj.ds.`t`", "Proj.ds.t", "proj.ds.t--"],
)
def test_table_reference_is_validated_before_interpolation(bad: str):
    with pytest.raises(ValueError):
        br.build_queries(bad, "service")


# --- query construction ---------------------------------------------------------


@pytest.mark.parametrize(
    ("given", "canonical"),
    [("", "service"), ("Services", "service"), ("by project", "project"), ("SKU", "sku"), ("region", "location")],
)
def test_group_by_accepts_friendly_forms(given: str, canonical: str):
    assert br.normalise_group_by(given) == canonical


def test_unknown_group_by_is_none():
    assert br.normalise_group_by("label; DROP") is None


def test_filters_are_bound_parameters_never_sql_text():
    evil = "x' OR 1=1 --"
    q = br.build_queries(TABLE, "project", project=evil, service=evil)
    assert evil not in q["breakdown"] and evil not in q["daily"]
    assert dict(q["params"]) == {"project": evil, "service": evil}
    assert "@project" in q["breakdown"] and "@service" in q["daily"]


def test_queries_bucket_by_pacific_usage_date_and_prune_partitions():
    q = br.build_queries(TABLE, "service")
    for sql in (q["breakdown"], q["daily"]):
        # invoice.month pulls in boundary rows — usage date in Pacific time is the bucket.
        assert 'DATE(usage_start_time, "America/Los_Angeles")' in sql
        assert "invoice.month" not in sql
        assert "_PARTITIONTIME" in sql
        # the newest day is partial: compare complete days only
        assert "INTERVAL 1 DAY" in sql


# --- assembling the result ------------------------------------------------------


def _bd(k, mtd, prev, prev_full, gross=None, through=date(2026, 11, 9)):
    return {
        "k": k,
        "currency": "DKK",
        "mtd": mtd,
        "mtd_gross": mtd if gross is None else gross,
        "prev_same_days": prev,
        "prev_full": prev_full,
        "through_d": through,
    }


def test_assemble_totals_change_and_forecast():
    rows = [_bd("Vertex AI", 1500.0, 500.0, 1600.0), _bd("Cloud Run", 900.0, 880.0, 2700.0), _bd("Idle", 0, 0, 0)]
    daily = [
        {"day": 1, "which": "this_month", "net": 1200.0},
        {"day": 1, "which": "last_month", "net": 150.0},
        {"day": 2, "which": "this_month", "net": 130.0},
    ]
    out = br.assemble(rows, daily, group_by="service", table=TABLE)
    assert out["month"] == "2026-11" and out["through"] == "2026-11-09"
    assert out["days_complete"] == 9 and out["days_in_month"] == 30
    t = out["totals"]
    assert t["month_to_date"] == 2400.0 and t["same_days_last_month"] == 1380.0
    assert t["change_pct"] == pytest.approx(73.9)
    assert t["linear_forecast"] == pytest.approx(2400 / 9 * 30, abs=0.01)
    # ranked by what MOVED, zero lines dropped
    assert [r["name"] for r in out["breakdown"]] == ["Vertex AI", "Cloud Run"]
    assert out["breakdown"][0]["change"] == 1000.0
    assert out["daily"][0] == {"day": 1, "this_month": 1200.0, "last_month": 150.0}
    assert out["daily"][1]["last_month"] is None
    assert out["source_uri"] == f"bq://{TABLE}"


def test_a_lagging_export_says_so_first():
    """A backfill loads one day at a time: on 10 Nov the newest complete day was 30 Sep.

    The report must not present September as "this month" without saying so.
    """
    rows = [_bd("X", 10.0, 0.0, 0.0, through=date(2026, 9, 30))]
    out = br.assemble(rows, [], group_by="service", table=TABLE, today=date(2026, 11, 10))
    assert out["export_lag_days"] == 41
    assert out["notes"][0].startswith("The billing export is 41 days behind")
    fresh = br.assemble([_bd("X", 1.0, 0.0, 0.0)], [], group_by="service", table=TABLE, today=date(2026, 11, 10))
    assert fresh["export_lag_days"] == 1 and "behind" not in fresh["notes"][0]


def test_latest_day_lookup_is_not_limited_to_recent_partitions():
    """Backfilled rows land in partitions by USAGE date, so a short recent-partition
    window for `through` finds nothing on a new export (measured 2026-11-10)."""
    q = br.build_queries(TABLE, "service")
    assert "INTERVAL 7 DAY" not in q["breakdown"]
    assert q["breakdown"].count("INTERVAL 3 MONTH") == 2


def test_new_line_has_no_percentage_rather_than_infinity():
    out = br.assemble([_bd("New thing", 50.0, 0.0, 0.0)], [], group_by="service", table=TABLE)
    assert out["breakdown"][0]["change_pct"] is None


def test_breakdown_is_capped_and_says_so():
    rows = [_bd(f"s{i}", float(i + 1), 0.0, 0.0) for i in range(40)]
    out = br.assemble(rows, [], group_by="sku", table=TABLE)
    assert len(out["breakdown"]) == 25 and out["breakdown_truncated"] == 15


# --- budgets ----------------------------------------------------------------------


def _budget(name, units, *, exclude=False, projects=None, period="MONTH", cap=None):
    b = {
        "displayName": name,
        "amount": {"specifiedAmount": {"currencyCode": "DKK", "units": str(units)}},
        "budgetFilter": {
            "calendarPeriod": period,
            "creditTypesTreatment": "EXCLUDE_ALL_CREDITS" if exclude else "INCLUDE_ALL_CREDITS",
        },
        "thresholdRules": [
            {"spendBasis": "CURRENT_SPEND", "thresholdPercent": 0.5},
            {"spendBasis": "FORECASTED_SPEND", "thresholdPercent": 1.0},
        ],
    }
    if projects:
        b["budgetFilter"]["projects"] = projects
    if cap:
        b["spendCap"] = {"outputState": cap}
    return b


def test_budget_percent_uses_the_budgets_own_credit_basis():
    out = br.summarise_budgets(
        [_budget("Gross", 6000, exclude=True), _budget("Net", 6000)],
        mtd_net=2400.0,
        mtd_gross=3000.0,
        currency="DKK",
    )
    assert out[0]["used_pct"] == 50.0 and out[0]["basis"].startswith("gross")
    assert out[1]["used_pct"] == 40.0
    assert out[0]["alert_thresholds"] == ["100% forecast", "50%"]


def test_scoped_filtered_or_foreign_currency_budgets_get_no_percentage():
    raw = [_budget("Scoped", 100, projects=["projects/1"]), _budget("Quarter", 100, period="QUARTER")]
    out = br.summarise_budgets(raw, mtd_net=50.0, mtd_gross=50.0, currency="DKK")
    assert all("used_pct" not in b for b in out)
    assert out[0]["scoped"] is True
    out = br.summarise_budgets([_budget("B", 100)], mtd_net=50.0, mtd_gross=50.0, currency="USD")
    assert "used_pct" not in out[0]
    out = br.summarise_budgets([_budget("B", 100)], mtd_net=50.0, mtd_gross=50.0, currency="DKK", account_wide=False)
    assert "used_pct" not in out[0]


def test_spend_cap_state_is_reported():
    out = br.summarise_budgets([_budget("Cap", 100, cap="ENFORCED")], mtd_net=1, mtd_gross=1, currency="DKK")
    assert out[0]["spend_cap"] == "ENFORCED"


# --- the tool end to end (BigQuery + Budget API mocked) -----------------------------


async def test_happy_path_with_budgets(configured):
    def fake_query(sql, params):
        if "AS which" in sql:
            return [{"day": 1, "which": "this_month", "net": 10.0}]
        return [_bd("Vertex AI", 10.0, 5.0, 20.0)]

    with (
        patch.object(br, "_run_query", side_effect=fake_query),
        patch.object(br, "_list_budgets", return_value=[_budget("Forecast", 100)]) as budgets,
    ):
        out = await br.billing_report()
    budgets.assert_called_once_with(ACCOUNT)
    assert "error" not in out
    assert out["budgets"][0]["used_pct"] == 10.0
    assert out["group_by"] == "service"


async def test_budget_failure_degrades_to_a_note(configured):
    def fake_query(sql, params):
        return [] if "AS which" in sql else [_bd("X", 1.0, 1.0, 1.0)]

    with (
        patch.object(br, "_run_query", side_effect=fake_query),
        patch.object(br, "_list_budgets", side_effect=RuntimeError("403 billingbudgets not enabled")),
    ):
        out = await br.billing_report()
    assert "error" not in out
    assert "Budget API" in out["budgets_note"]


async def test_permission_error_names_the_grants(configured):
    with patch.object(br, "_run_query", side_effect=RuntimeError("403 Access Denied: Table ...")):
        out = await br.billing_report()
    assert out["error_type"] == "permission_denied"
    assert "roles/bigquery.dataViewer" in out["error"] and "ops-project" in out["error"]


async def test_missing_table_explains_the_export_delay(configured):
    with patch.object(br, "_run_query", side_effect=RuntimeError("404 Not found: Table ops-project:...")):
        out = await br.billing_report()
    assert out["error_type"] == "not_found"
    assert "five days" in out["error"]


async def test_empty_export_is_an_error_not_a_zero_report(configured):
    with patch.object(br, "_run_query", return_value=[]):
        out = await br.billing_report(project="quiet-project")
    assert "no complete day" in out["error"]


async def test_unknown_group_by_is_refused_before_querying(configured):
    with patch.object(br, "_run_query") as run:
        out = await br.billing_report(group_by="colour")
    run.assert_not_called()
    assert "service" in out["error"]
