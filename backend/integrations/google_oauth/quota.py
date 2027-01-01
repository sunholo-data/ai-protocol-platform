"""How much of Google's Workspace MCP quota this deployment has used today.

Google gives each Cloud project a free allowance per product server — 5,000
requests a day for Drive, Calendar, Gmail and Sheets at the time of writing —
plus per-minute limits, shared by everyone the deployment serves. The day
resets at midnight Pacific time.

Nothing is stored here: the numbers come from Google.

* Requests counted so far: Cloud Monitoring,
  ``serviceruntime.googleapis.com/quota/rate/net_usage`` for each server's
  ``<server>/daily_free_requests`` quota metric (one query for every product).
* The limits: the Service Usage API's consumer quota metrics.

Both need the backend's identity to hold ``roles/monitoring.viewer`` and
``roles/serviceusage.serviceUsageConsumer`` (or Viewer) on the quota project.
Without them :func:`usage` reports ``available: False`` with the reason; the
app simply shows nothing to people and the reason to admins.

The quota project is the project of the OAuth client (where Google counts the
calls): ``GOOGLE_WORKSPACE_QUOTA_PROJECT``, else the runtime project.

Design: docs/design/v6.46.0/google-workspace-read-write.md (Quota).
"""

from __future__ import annotations

import asyncio
import logging
import os
import time
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import urlparse
from zoneinfo import ZoneInfo

from integrations.google_oauth import products

log = logging.getLogger(__name__)

PACIFIC = ZoneInfo("America/Los_Angeles")  # Google's quota day
CLOSE = 0.8
USAGE_TTL = 120.0  # seconds a reading is reused
LIMITS_TTL = 3600.0
MINUTE_HIT_TTL = 120.0  # how long a per-minute refusal keeps a product marked
DEFAULT_DAILY_LIMIT = 5000  # Google's documented default, used only when the limit can't be read
_CLOUD = "https://www.googleapis.com/auth/cloud-platform"

_usage_cache: tuple[float, dict[str, Any]] | None = None
_limits_cache: dict[str, tuple[float, dict[str, Any]]] = {}
_minute_hits: dict[str, float] = {}  # product key -> when Google last refused it per minute
_lock = asyncio.Lock()


def quota_project() -> str:
    from config.gcp import resolve_gcp_project

    return os.environ.get("GOOGLE_WORKSPACE_QUOTA_PROJECT") or resolve_gcp_project() or ""


def service_of(server_id: str) -> str:
    """google-sheets → sheetsmcp.googleapis.com"""
    return urlparse(products.SERVER_URLS[server_id]).hostname or ""


def _servers() -> list[str]:
    """The server of every enabled product, once each (Drive read and save share one)."""
    return list(dict.fromkeys(product.server_id for product in products.enabled_products()))


def _label(server_id: str) -> str:
    return {
        "google-drive": "Drive",
        "google-calendar": "Calendar",
        "google-gmail": "Gmail",
        "google-sheets": "Sheets",
    }.get(server_id, server_id)


def next_reset(now: datetime | None = None) -> datetime:
    """The next midnight Pacific, in UTC."""
    local = (now or datetime.now(UTC)).astimezone(PACIFIC)
    tomorrow = (local + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
    return tomorrow.astimezone(UTC)


def pacific_day(at: datetime) -> str:
    return at.astimezone(PACIFIC).date().isoformat()


# --------------------------------------------------------------------------- Google reads (blocking)


def _session():
    import google.auth
    from google.auth.transport.requests import AuthorizedSession

    creds, _ = google.auth.default(scopes=[_CLOUD])
    return AuthorizedSession(creds)


def _read_counts(project: str, services: list[str], now: datetime) -> dict[str, dict[str, int]]:
    """{service: {pacific day: requests}} for the last 7 Pacific days, from Cloud Monitoring."""
    start = (now - timedelta(days=7)).astimezone(PACIFIC).replace(hour=0, minute=0, second=0, microsecond=0)
    names = "|".join(s.replace(".", "\\\\.") for s in services)
    params = {
        "filter": (
            'metric.type="serviceruntime.googleapis.com/quota/rate/net_usage" '
            'AND resource.type="consumer_quota" '
            f'AND metric.label.quota_metric=monitoring.regex.full_match("({names})/daily_free_requests")'
        ),
        "interval.startTime": start.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "interval.endTime": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "aggregation.alignmentPeriod": "3600s",
        "aggregation.perSeriesAligner": "ALIGN_SUM",
    }
    url = f"https://monitoring.googleapis.com/v3/projects/{project}/timeSeries"
    session = _session()
    counts: dict[str, dict[str, int]] = {s: {} for s in services}
    page = ""
    for _ in range(20):
        resp = session.get(url, params={**params, **({"pageToken": page} if page else {})}, timeout=20)
        resp.raise_for_status()
        data = resp.json()
        for series in data.get("timeSeries") or []:
            metric = (series.get("metric") or {}).get("labels", {}).get("quota_metric", "")
            service = metric.split("/", 1)[0]
            if service not in counts:
                continue
            for point in series.get("points") or []:
                # An hourly bucket ending at endTime counts towards the Pacific day it fell in.
                end = datetime.fromisoformat(point["interval"]["endTime"].replace("Z", "+00:00"))
                day = pacific_day(end - timedelta(seconds=1))
                value = int((point.get("value") or {}).get("int64Value") or 0)
                counts[service][day] = counts[service].get(day, 0) + value
        page = data.get("nextPageToken", "")
        if not page:
            break
    return counts


def _read_limits(project: str, service: str) -> dict[str, Any]:
    """{"daily": int | None, "perMinute": [{"name", "perUser", "perProject"}]} from Service Usage."""
    url = f"https://serviceusage.googleapis.com/v1beta1/projects/{project}/services/{service}/consumerQuotaMetrics"
    resp = _session().get(url, timeout=20)
    resp.raise_for_status()
    daily: int | None = None
    per_minute: list[dict[str, Any]] = []
    for metric in resp.json().get("metrics") or []:
        name = str(metric.get("metric", "")).split("/", 1)[-1]
        limits = {}
        for limit in metric.get("consumerQuotaLimits") or []:
            buckets = limit.get("quotaBuckets") or [{}]
            value = buckets[0].get("effectiveLimit")
            limits[str(limit.get("unit", ""))] = int(value) if value not in (None, "") else None
        if name == "daily_free_requests":
            daily = next(iter(limits.values()), None)
        elif any(unit.startswith("1/min/") for unit in limits):
            per_minute.append(
                {
                    "name": name.replace("_requests", "").replace("_", " "),
                    "perUser": limits.get("1/min/{project}/{user}"),
                    "perProject": limits.get("1/min/{project}"),
                }
            )
    return {"daily": daily, "perMinute": per_minute}


# --------------------------------------------------------------------------- the reading


def _level(used: int, limit: int | None, minute_hit: bool) -> str:
    if limit and used >= limit:
        return "reached"
    if minute_hit:
        return "minute"
    if limit and used >= CLOSE * limit:
        return "close"
    return "ok"


async def _limits(project: str, service: str) -> dict[str, Any]:
    cached = _limits_cache.get(service)
    if cached and time.time() - cached[0] < LIMITS_TTL:
        return cached[1]
    try:
        limits = await asyncio.to_thread(_read_limits, project, service)
    except Exception as exc:
        log.warning("google quota: limits for %s unreadable (%s)", service, type(exc).__name__)
        limits = {"daily": None, "perMinute": [], "unread": True}
    _limits_cache[service] = (time.time(), limits)
    return limits


async def usage(*, now: datetime | None = None, fresh: bool = False) -> dict[str, Any]:
    """Today's use of each enabled product's daily allowance, cached for USAGE_TTL.

    ``{"available", "reason", "project", "resetsAt", "products": [{"key", "label", "used",
    "limit", "limitKnown", "level", "history": [{"day", "used"}], "perMinute"}]}``. ``level`` is
    ``ok``, ``close`` (80%+), ``minute`` (a per-minute refusal in the last two minutes) or
    ``reached`` (the daily allowance is used up).
    """
    global _usage_cache
    servers = _servers()
    if not servers:
        return {"available": False, "reason": "no_google_products", "products": []}
    async with _lock:
        if not fresh and _usage_cache and time.time() - _usage_cache[0] < USAGE_TTL:
            return _with_minute_hits(_usage_cache[1])
        moment = (now or datetime.now(UTC)).replace(microsecond=0)
        project = quota_project()
        services = [service_of(server_id) for server_id in servers]
        reading: dict[str, Any] = {"available": True, "reason": "", "project": project}
        try:
            if not project:
                raise RuntimeError("no project")
            counts = await asyncio.to_thread(_read_counts, project, services, moment)
        except Exception as exc:
            log.warning("google quota: usage unreadable for %s (%s: %s)", project, type(exc).__name__, exc)
            status = getattr(getattr(exc, "response", None), "status_code", None)
            reason = "no_permission" if status in (401, 403) else "unreadable"
            reading = {"available": False, "reason": reason, "project": project, "products": []}
            _usage_cache = (time.time(), reading)
            return reading
        today = pacific_day(moment)
        days = [pacific_day(moment - timedelta(days=n)) for n in range(6, -1, -1)]
        rows = []
        for server_id, service in zip(servers, services, strict=True):
            limits = await _limits(project, service)
            limit = limits.get("daily")
            per_day = counts.get(service, {})
            rows.append(
                {
                    "key": server_id.removeprefix("google-"),
                    "label": _label(server_id),
                    "used": per_day.get(today, 0),
                    "limit": limit or DEFAULT_DAILY_LIMIT,
                    "limitKnown": limit is not None,
                    "history": [{"day": d, "used": per_day.get(d, 0)} for d in days],
                    "perMinute": limits.get("perMinute") or [],
                }
            )
        reading["resetsAt"] = next_reset(moment).strftime("%Y-%m-%dT%H:%M:%SZ")
        reading["products"] = rows
        _usage_cache = (time.time(), reading)
        return _with_minute_hits(reading)


def _with_minute_hits(reading: dict[str, Any]) -> dict[str, Any]:
    now = time.time()
    rows = []
    for row in reading.get("products") or []:
        hit = now - _minute_hits.get(row["key"], 0) < MINUTE_HIT_TTL
        rows.append({**row, "level": _level(row["used"], row["limit"], hit)})
    return {**reading, "products": rows}


def for_person(reading: dict[str, Any], *, admin: bool) -> dict[str, Any]:
    """What one person sees: admins everything; others only products at or near a limit."""
    if admin:
        return {**reading, "admin": True}
    rows = [
        {k: row[k] for k in ("key", "label", "used", "limit", "level")}
        for row in reading.get("products") or []
        if row.get("level") in ("close", "minute", "reached")
    ]
    return {
        "available": reading.get("available", False),
        "admin": False,
        "resetsAt": reading.get("resetsAt"),
        "products": rows,
    }


# --------------------------------------------------------------------------- refusals


_QUOTA_WORDS = ("resource_exhausted", "quota", "rate limit", "ratelimit", "too many requests")


def is_quota_refusal(error: Any) -> bool:
    """True when Google refused a call for quota (HTTP 429 / RESOURCE_EXHAUSTED), not for any other reason."""
    for attr in ("status_code", "code"):
        if getattr(error, attr, None) == 429 or getattr(getattr(error, "response", None), attr, None) == 429:
            return True
    nested = getattr(getattr(error, "error", None), "code", None)
    text = f"{error} {getattr(error, 'message', '')} {nested or ''}".lower()
    return "429" in text.split() or any(word in text for word in _QUOTA_WORDS)


async def refusal_message(server_id: str) -> str:
    """What the model is told when Google refused a call for quota. Marks the product meanwhile."""
    key = server_id.removeprefix("google-")
    label = _label(server_id)
    try:
        reading = await usage(fresh=True)
    except Exception:  # never let the explanation fail the turn
        reading = {}
    row = next((r for r in reading.get("products") or [] if r["key"] == key), None)
    if row and row["used"] >= row["limit"]:
        hours = max(1, round((next_reset() - datetime.now(UTC)).total_seconds() / 3600))
        return (
            f"Google's daily limit for {label} has been reached for this workspace, so this was not done. "
            f"It resets at midnight Pacific time (in about {hours} hour{'s' if hours != 1 else ''}). "
            "Nothing was changed. Tell the person and when to try again; don't retry."
        )
    _minute_hits[key] = time.time()
    return (
        f"Google is limiting how fast {label} can be used right now (a per-minute limit), so this was not "
        "done. Nothing was changed. Wait a minute before trying again, and tell the person why."
    )


def reset_for_tests() -> None:
    global _usage_cache
    _usage_cache = None
    _limits_cache.clear()
    _minute_hits.clear()
