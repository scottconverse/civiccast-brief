"""Optional read-only Cloudflare audience and subscriber statistics."""

from __future__ import annotations

import os
from collections.abc import Callable, Mapping
from datetime import UTC, datetime, timedelta
from typing import Any, cast
from urllib.parse import quote, urlparse

import httpx

from civiccast_brief.record import credentials
from civiccast_brief.status.models import city_name

CREDENTIAL_TARGET = "CivicCastBrief/cloudflare-stats"
ACCOUNT_ENV = "CIVICCAST_CF_ACCOUNT_ID"
D1_DATABASE_ID = "a239de37-4415-4950-85bc-c159cf7dbaf6"
GRAPHQL_URL = "https://api.cloudflare.com/client/v4/graphql"
D1_QUERY_URL = (
    f"https://api.cloudflare.com/client/v4/accounts/{{account}}/d1/database/{D1_DATABASE_ID}/query"
)
NOT_CONNECTED_MESSAGE = "Not connected - needs a read-only Cloudflare key (see docs)"

_GRAPHQL_QUERY = """
query Audience($accountTag: String!, $start: Time!, $end: Time!) {
  viewer {
    accounts(filter: {accountTag: $accountTag}) {
      rumPageloadEventsAdaptiveGroups(
        filter: {datetime_geq: $start, datetime_leq: $end}
        limit: 10000
      ) {
        count
        sum { visits }
        dimensions { date requestHost }
      }
    }
  }
}
""".strip()

_SUBSCRIBER_SQL = (
    "SELECT city, purpose, COUNT(*) AS count FROM subscriptions "
    "WHERE status = 'confirmed' GROUP BY city, purpose"
)


class AudienceError(RuntimeError):
    """A read-only Cloudflare query failed; messages never include credentials."""


def _zero_totals() -> dict[str, int]:
    return {
        "visitors_1d": 0,
        "pageviews_1d": 0,
        "visitors_7d": 0,
        "pageviews_7d": 0,
        "visitors_30d": 0,
        "pageviews_30d": 0,
        "subscribers": 0,
    }


def not_connected() -> dict[str, Any]:
    """The calm state when the optional credential or account id is not configured."""
    return {
        "available": False,
        "connected": False,
        "state": "not_connected",
        "message": NOT_CONNECTED_MESSAGE,
        "sites": [],
        "totals": _zero_totals(),
    }


def _iso_z(value: datetime) -> str:
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z")


def _post_json(
    client: Any,
    url: str,
    token: str,
    *,
    json_body: dict[str, Any],
) -> dict[str, Any]:
    headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
    try:
        response = client.post(url, headers=headers, json=json_body, timeout=10.0)
        response.raise_for_status()
        data = response.json()
    except Exception as exc:
        raise AudienceError("Cloudflare read-only API request failed") from exc
    if not isinstance(data, dict):
        raise AudienceError("Cloudflare returned an unexpected response")
    return cast(dict[str, Any], data)


def _as_dict(value: object) -> dict[str, Any] | None:
    return cast(dict[str, Any], value) if isinstance(value, dict) else None


def _as_list(value: object) -> list[object] | None:
    return cast(list[object], value) if isinstance(value, list) else None


def _d1_rows(payload: dict[str, Any]) -> list[dict[str, Any]]:
    if payload.get("success") is False:
        raise AudienceError("Cloudflare D1 query failed")
    result = payload.get("result")
    rows: list[object]
    result_list = _as_list(result)
    if result_list is not None:
        if result_list:
            first = _as_dict(result_list[0])
            nested = _as_list(first.get("results")) if first is not None else None
            rows = nested if nested is not None else result_list
        else:
            rows = []
    else:
        result_dict = _as_dict(result)
        nested = _as_list(result_dict.get("results")) if result_dict is not None else None
        rows = nested or []
    return [cast(dict[str, Any], row) for row in rows if isinstance(row, dict)]


def _rum_rows(payload: dict[str, Any]) -> list[dict[str, Any]]:
    if payload.get("errors"):
        raise AudienceError("Cloudflare analytics query failed")
    data = _as_dict(payload.get("data"))
    if data is None:
        raise AudienceError("Cloudflare analytics returned no data")
    viewer = _as_dict(data.get("viewer"))
    accounts = _as_list(viewer.get("accounts")) if viewer is not None else None
    if not accounts:
        raise AudienceError("Cloudflare analytics returned no account")
    first = _as_dict(accounts[0])
    rows = _as_list(first.get("rumPageloadEventsAdaptiveGroups")) if first is not None else None
    if rows is None:
        raise AudienceError("Cloudflare analytics returned no rows")
    return [cast(dict[str, Any], row) for row in rows if isinstance(row, dict)]


def _num(value: object) -> int:
    try:
        return int(float(str(value or 0)))
    except (TypeError, ValueError):
        return 0


def _host_of(url: str) -> str:
    try:
        return (urlparse(url).hostname or url).lower()
    except ValueError:
        return url.lower()


def _daily_rows(rows: list[dict[str, Any]], *, now: datetime) -> dict[str, list[dict[str, Any]]]:
    end = now.astimezone(UTC).date()
    days = [end - timedelta(days=offset) for offset in range(29, -1, -1)]
    by_host: dict[str, dict[str, list[int]]] = {}
    for row in rows:
        dimensions = _as_dict(row.get("dimensions")) or {}
        host = str(dimensions.get("requestHost") or "").strip().lower()
        if not host:
            continue
        date_text = str(dimensions.get("date") or "")[:10]
        try:
            day = datetime.fromisoformat(date_text).date()
        except ValueError:
            continue
        if day not in days:
            continue
        bucket = by_host.setdefault(host, {})
        counts = bucket.setdefault(day.isoformat(), [0, 0])
        counts[0] += _num(row.get("count"))
        total = _as_dict(row.get("sum")) or {}
        counts[1] += _num(total.get("visits"))
    output: dict[str, list[dict[str, Any]]] = {}
    for host, bucket in by_host.items():
        series: list[dict[str, Any]] = []
        for day in days:
            pageviews, visits = bucket.get(day.isoformat(), [0, 0])
            series.append(
                {
                    "date": day.isoformat(),
                    "pageviews": pageviews,
                    "visits": visits,
                }
            )
        output[host] = series
    return output


def _empty_series(now: datetime) -> list[dict[str, Any]]:
    end = now.astimezone(UTC).date()
    return [
        {"date": (end - timedelta(days=offset)).isoformat(), "pageviews": 0, "visits": 0}
        for offset in range(29, -1, -1)
    ]


def _totals(series: list[dict[str, Any]]) -> dict[str, int]:
    return {
        "pageviews_1d": sum(int(row["pageviews"]) for row in series[-1:]),
        "visitors_1d": sum(int(row["visits"]) for row in series[-1:]),
        "pageviews_7d": sum(int(row["pageviews"]) for row in series[-7:]),
        "visitors_7d": sum(int(row["visits"]) for row in series[-7:]),
        "pageviews_30d": sum(int(row["pageviews"]) for row in series),
        "visitors_30d": sum(int(row["visits"]) for row in series),
    }


def collect_audience(
    sites: list[dict[str, Any]],
    *,
    now: datetime | None = None,
    environ: Mapping[str, str] | None = None,
    read_credential: Callable[[str], str | None] | None = None,
    client: Any = None,
) -> dict[str, Any]:
    """Fetch RUM visitors/pageviews and D1 confirmed subscribers when configured.

    The API token is only placed in the Authorization header for the two calls. It is never
    returned, displayed, logged or put in an exception message.
    """
    env = os.environ if environ is None else environ
    account = str(env.get(ACCOUNT_ENV) or "").strip()
    if not account:
        return not_connected()
    reader: Callable[[str], str | None] = read_credential or credentials.read_windows_credential
    try:
        token = str(reader(CREDENTIAL_TARGET) or "").strip()
    except Exception:  # noqa: BLE001 - optional source; a missing key is a calm state
        token = ""
    if not token:
        return not_connected()

    current = (now or datetime.now().astimezone()).astimezone()
    created_client = client is None
    http_client = client or httpx.Client(timeout=10.0)
    try:
        end = current.astimezone(UTC)
        start = end - timedelta(days=30)
        graph_payload = _post_json(
            http_client,
            GRAPHQL_URL,
            token,
            json_body={
                "query": _GRAPHQL_QUERY,
                "variables": {
                    "accountTag": account,
                    "start": _iso_z(start),
                    "end": _iso_z(end),
                },
            },
        )
        rum_rows = _rum_rows(graph_payload)
        by_host = _daily_rows(rum_rows, now=current)
        d1_payload = _post_json(
            http_client,
            D1_QUERY_URL.format(account=quote(account, safe="")),
            token,
            json_body={"sql": _SUBSCRIBER_SQL},
        )
        subscriber_rows = _d1_rows(d1_payload)
    except AudienceError as exc:
        return {
            "available": False,
            "connected": True,
            "state": "unavailable",
            "message": str(exc),
            "sites": [],
            "totals": _zero_totals(),
        }
    finally:
        if created_client:
            http_client.close()

    subscribers: dict[str, dict[str, int]] = {}
    for row in subscriber_rows:
        city = str(row.get("city") or "").strip().lower()
        purpose = str(row.get("purpose") or "episodes").strip().lower()
        if not city:
            continue
        if purpose not in ("episodes", "newsletter"):
            continue
        bucket = subscribers.setdefault(city, {"episodes": 0, "newsletter": 0})
        bucket[purpose] += _num(row.get("count"))
    audience_sites: list[dict[str, Any]] = []
    totals = _zero_totals()
    for site in sites:
        slug = str(site.get("slug") or "")
        host = _host_of(str(site.get("site_url") or ""))
        series = by_host.get(host) or _empty_series(current)
        site_totals = _totals(series)
        subscriber_counts = subscribers.get(slug, {"episodes": 0, "newsletter": 0})
        subscriber_total = subscriber_counts["episodes"] + subscriber_counts["newsletter"]
        for key in (
            "visitors_1d",
            "pageviews_1d",
            "visitors_7d",
            "pageviews_7d",
            "visitors_30d",
            "pageviews_30d",
        ):
            totals[key] += site_totals[key]
        totals["subscribers"] += subscriber_total
        audience_sites.append(
            {
                "slug": slug,
                "name": str(site.get("name") or city_name(slug)),
                "host": host,
                "site_url": str(site.get("site_url") or ""),
                "visitors": {
                    "1d": site_totals["visitors_1d"],
                    "7d": site_totals["visitors_7d"],
                    "30d": site_totals["visitors_30d"],
                },
                "pageviews": {
                    "1d": site_totals["pageviews_1d"],
                    "7d": site_totals["pageviews_7d"],
                    "30d": site_totals["pageviews_30d"],
                },
                "subscribers": {
                    "episodes": subscriber_counts["episodes"],
                    "newsletter": subscriber_counts["newsletter"],
                    "total": subscriber_total,
                },
                "daily": series,
            }
        )
    return {
        "available": True,
        "connected": True,
        "state": "connected",
        "message": "",
        "sites": audience_sites,
        "totals": totals,
    }
