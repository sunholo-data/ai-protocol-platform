"""Google Workspace quota: today's use of each product's daily allowance, and quota refusals."""

from __future__ import annotations

import time
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from auth import User, get_current_user
from integrations.google_oauth import quota
from integrations.google_oauth.routes import router

NOW = datetime(2026, 12, 5, 15, 0, tzinfo=UTC)  # 07:00 Pacific, 5 Dec
SHEETS = "sheetsmcp.googleapis.com"
DRIVE = "drivemcp.googleapis.com"


@pytest.fixture(autouse=True)
def env(monkeypatch):
    monkeypatch.setenv("GOOGLE_OAUTH_CLIENT_ID", "client")
    monkeypatch.setenv("GOOGLE_WORKSPACE_PRODUCTS", "drive,drive_write,sheets")
    monkeypatch.setenv("GOOGLE_WORKSPACE_QUOTA_PROJECT", "example-project")
    quota.reset_for_tests()
    yield
    quota.reset_for_tests()


@pytest.fixture
def google(monkeypatch):
    """Google's numbers: Sheets used 4,100 today, Drive 12; both 5,000 a day."""
    calls = {"counts": 0}
    counts = {SHEETS: {"2026-12-05": 4100, "2026-12-04": 300}, DRIVE: {"2026-12-05": 12}}

    def read_counts(project, services, now):
        calls["counts"] += 1
        assert project == "example-project" and set(services) == {SHEETS, DRIVE}
        return counts

    def read_limits(project, service):
        per_minute = [{"name": "write", "perUser": 60, "perProject": 600}] if service == SHEETS else []
        return {"daily": 5000, "perMinute": per_minute}

    monkeypatch.setattr(quota, "_read_counts", read_counts)
    monkeypatch.setattr(quota, "_read_limits", read_limits)
    return SimpleNamespace(calls=calls, counts=counts)


async def test_each_enabled_product_once_with_today_history_and_limits(google):
    reading = await quota.usage(now=NOW)

    assert reading["available"] and reading["resetsAt"] == "2026-12-06T08:00:00Z"
    rows = {r["key"]: r for r in reading["products"]}
    assert list(rows) == ["drive", "sheets"], "Drive read and save share one server"
    assert rows["sheets"]["used"] == 4100 and rows["sheets"]["limit"] == 5000 and rows["sheets"]["level"] == "close"
    assert rows["drive"]["level"] == "ok"
    assert [h["used"] for h in rows["sheets"]["history"]][-2:] == [300, 4100]
    assert rows["sheets"]["perMinute"] == [{"name": "write", "perUser": 60, "perProject": 600}]


async def test_a_reading_is_reused_for_a_while(google):
    await quota.usage(now=NOW)
    await quota.usage(now=NOW)
    assert google.calls["counts"] == 1

    await quota.usage(now=NOW, fresh=True)
    assert google.calls["counts"] == 2


async def test_used_up_is_reached(google):
    google.counts[SHEETS]["2026-12-05"] = 5000

    reading = await quota.usage(now=NOW)

    assert next(r for r in reading["products"] if r["key"] == "sheets")["level"] == "reached"


async def test_without_permission_it_says_so_instead_of_failing(monkeypatch):
    class Forbidden(Exception):
        response = SimpleNamespace(status_code=403)

    def refuse(*_):
        raise Forbidden("403 Permission monitoring.timeSeries.list denied")

    monkeypatch.setattr(quota, "_read_counts", refuse)

    reading = await quota.usage(now=NOW)

    assert reading == {"available": False, "reason": "no_permission", "project": "example-project", "products": []}


async def test_without_google_products_there_is_nothing_to_read(monkeypatch):
    monkeypatch.delenv("GOOGLE_OAUTH_CLIENT_ID")

    assert (await quota.usage(now=NOW))["available"] is False


def test_the_quota_day_ends_at_midnight_pacific():
    assert quota.next_reset(datetime(2026, 7, 1, 6, 59, tzinfo=UTC)) == datetime(2026, 7, 1, 7, 0, tzinfo=UTC)
    assert quota.pacific_day(datetime(2026, 12, 6, 7, 59, tzinfo=UTC)) == "2026-12-05"


class TestWhoSeesWhat:
    async def test_admins_see_everything_others_only_what_is_near_a_limit(self, google):
        reading = await quota.usage(now=NOW)

        admin = quota.for_person(reading, admin=True)
        person = quota.for_person(reading, admin=False)

        assert admin["admin"] and len(admin["products"]) == 2 and "history" in admin["products"][0]
        assert person == {
            "available": True,
            "admin": False,
            "resetsAt": "2026-12-06T08:00:00Z",
            "products": [{"key": "sheets", "label": "Sheets", "used": 4100, "limit": 5000, "level": "close"}],
        }

    def test_the_route_gives_platform_admins_the_numbers(self, google, monkeypatch):
        monkeypatch.setattr(quota, "datetime", _Frozen)

        def client(tags):
            app = FastAPI()
            app.include_router(router)
            user = User(uid="u", email="a@example.com", domain="example.com", email_verified=True, group_tags=tags)
            app.dependency_overrides[get_current_user] = lambda: user
            return TestClient(app)

        admin = client(["aitana-admin"]).get("/api/integrations/google/usage").json()
        person = client(["staff"]).get("/api/integrations/google/usage").json()

        assert admin["admin"] is True and len(admin["products"]) == 2
        assert person["admin"] is False and [p["key"] for p in person["products"]] == ["sheets"]


class _Frozen(datetime):
    @classmethod
    def now(cls, tz=None):
        return NOW


class TestRefusals:
    @pytest.mark.parametrize(
        "error",
        [
            SimpleNamespace(status_code=429),
            SimpleNamespace(response=SimpleNamespace(status_code=429)),
            RuntimeError("RESOURCE_EXHAUSTED: Quota exceeded for quota metric 'Write requests'"),
            "Rate limit exceeded",
        ],
    )
    def test_quota_refusals_are_recognised(self, error):
        assert quota.is_quota_refusal(error)

    @pytest.mark.parametrize("error", [RuntimeError("Permission denied"), "Not found: 4291 rows", SimpleNamespace()])
    def test_other_errors_are_not(self, error):
        assert not quota.is_quota_refusal(error)

    async def test_a_used_up_day_says_when_it_resets(self, google, monkeypatch):
        google.counts[SHEETS]["2026-12-05"] = 5000
        monkeypatch.setattr(quota, "datetime", _Frozen)

        message = await quota.refusal_message("google-sheets")

        assert "daily limit for Sheets has been reached" in message and "about 17 hours" in message
        assert "don't retry" in message

    async def test_otherwise_it_is_the_per_minute_limit_and_the_product_shows_it(self, google, monkeypatch):
        monkeypatch.setattr(quota, "datetime", _Frozen)
        message = await quota.refusal_message("google-drive")

        assert "per-minute limit" in message and "Wait a minute" in message
        row = next(r for r in (await quota.usage(now=NOW))["products"] if r["key"] == "drive")
        assert row["level"] == "minute"
        quota._minute_hits["drive"] = time.time() - quota.MINUTE_HIT_TTL - 1
        assert next(r for r in (await quota.usage(now=NOW))["products"] if r["key"] == "drive")["level"] == "ok"


async def test_the_tool_answers_a_quota_refusal_plainly(google, monkeypatch):
    """Through the real per-user runner: Google says 429, the model gets the explanation."""
    monkeypatch.setattr(quota, "datetime", _Frozen)
    from integrations.google_oauth import products, workspace_mcp
    from integrations.google_oauth.broker import _CachedToken, token_broker
    from tools.mcp import google_tools

    token_broker._cache["alice"] = _CachedToken("t", time.time() + 3600, frozenset({products.SPREADSHEETS}))
    monkeypatch.setattr(workspace_mcp, "call_tool", AsyncMock(side_effect=RuntimeError("429 Too Many Requests")))
    monkeypatch.setattr("integrations.google_oauth.workspace_approvals.take_result", lambda *a: None)
    ctx = SimpleNamespace(user_id="alice", _invocation_context=SimpleNamespace(session=SimpleNamespace(id="s")))
    try:
        result = await google_tools.runner("google-sheets", "get_values")(
            args={"spreadsheetId": "x", "range": "A1"}, tool_context=ctx
        )
    finally:
        token_broker.forget("alice")

    assert result["quota"] is True and "per-minute limit" in result["error"]
