"""billing_report → A2UI render: a readable Basic tree + the daily series in the data model."""

from __future__ import annotations

from adk.a2ui_billing_render import _billing_artifact, _billing_surface, billing_report_to_a2ui
from adk.a2ui_result_render import is_render_payload_tool

RESULT = {
    "month": "2026-11",
    "through": "2026-11-09",
    "days_complete": 9,
    "days_in_month": 30,
    "currency": "DKK",
    "group_by": "service",
    "filters": {},
    "totals": {
        "month_to_date": 3000.0,
        "month_to_date_gross": 3100.0,
        "same_days_last_month": 2000.0,
        "change_pct": 50.0,
        "last_month_total": 6500.0,
        "linear_forecast": 10000.0,
    },
    "breakdown": [
        {
            "name": "Vertex AI",
            "month_to_date": 1500.0,
            "same_days_last_month": 500.0,
            "change": 1000.0,
            "change_pct": 200.0,
            "last_month_total": 1700.0,
        },
        {
            "name": "Gemini Enterprise",
            "month_to_date": 400.0,
            "same_days_last_month": 0.0,
            "change": 400.0,
            "change_pct": None,
            "last_month_total": 0.0,
        },
    ],
    "breakdown_truncated": 0,
    "daily": [{"day": 1, "this_month": 900.0, "last_month": 200.0}],
    "budgets": [{"name": "Forecast", "amount": 6000.0, "currency": "DKK", "period": "MONTH", "used_pct": 51.7}],
    "notes": ["complete days only"],
    "source_uri": "bq://p.d.t",
}


def _texts(msgs):
    comps = msgs[1]["updateComponents"]["components"]
    return [c["text"] for c in comps if c["component"] == "Text"], comps


def test_renders_summary_budget_and_what_moved():
    msgs = billing_report_to_a2ui(RESULT)
    texts, comps = _texts(msgs)
    joined = "\n".join(texts)
    assert "Cloud costs · 2026-11" in joined
    assert "9 of 30 days complete" in joined
    assert "Month to date 3,000 DKK" in joined and "(+50%)" in joined
    assert "Forecast: 6,000 DKK / month — 52% used" in joined
    assert "Vertex AI" in texts and "+1,000 DKK (+200%)" in texts
    assert "+400 DKK (new)" in texts  # a line with no history isn't "+inf%"
    assert comps[-1]["id"] == "root"
    # every child reference resolves (Basic uses id refs, not nesting)
    ids = {c["id"] for c in comps}
    for c in comps:
        for ref in c.get("children", []) + ([c["child"]] if "child" in c else []):
            assert ref in ids


def test_daily_series_rides_in_the_data_model():
    model = billing_report_to_a2ui(RESULT)[2]["updateDataModel"]["value"]
    assert model["kind"] == "series"
    assert model["x"]["key"] == "day"
    assert [y["key"] for y in model["y"]] == ["this_month", "last_month"]
    assert model["rows"] == RESULT["daily"]


def test_errors_and_empty_reports_render_nothing():
    assert billing_report_to_a2ui({"error": "not configured"}) is None
    assert billing_report_to_a2ui({**RESULT, "through": None}) is None
    assert billing_report_to_a2ui("nope") is None


def test_one_tab_per_view_and_friendly_titles():
    assert _billing_surface(RESULT) == "billing_report:2026-11:service"
    drill = {**RESULT, "group_by": "sku", "filters": {"service": "Vertex AI"}}
    assert _billing_surface(drill) == "billing_report:2026-11:sku:service_vertex_ai"
    meta = _billing_artifact(drill)
    assert meta["kind"] == "table"
    assert meta["title"] == "Cloud costs · 2026-11 · by sku · Vertex AI"


def test_registered_so_it_is_offload_exempt():
    assert is_render_payload_tool("billing_report")
