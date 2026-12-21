"""Optional read-only Cloudflare audience and D1 statistics."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any

import httpx

from civiccast_brief.status.audience import (
    ACCOUNT_ENV,
    CREDENTIAL_TARGET,
    D1_DATABASE_ID,
    NOT_CONNECTED_MESSAGE,
    collect_audience,
)

SITES = [
    {
        "slug": "boulder",
        "name": "Boulder",
        "site_url": "https://boulder.civiccastbrief.org",
    },
    {
        "slug": "erie",
        "name": "Erie",
        "site_url": "https://erie.civiccastbrief.org",
    },
]


class FakeResponse:
    def __init__(self, data: dict[str, Any], status: int = 200) -> None:
        self._data = data
        self.status_code = status

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            request = httpx.Request("POST", "https://api.cloudflare.com/client/v4/graphql")
            response = httpx.Response(self.status_code, request=request)
            raise httpx.HTTPStatusError(
                f"Cloudflare error {self.status_code}", request=request, response=response
            )

    def json(self) -> dict[str, Any]:
        return self._data


class FakeClient:
    def __init__(self, responses: list[FakeResponse | Exception]) -> None:
        self.responses = responses
        self.calls: list[dict[str, Any]] = []

    def post(
        self,
        url: str,
        *,
        headers: dict[str, str],
        json: dict[str, Any],
        timeout: float,
    ) -> FakeResponse:
        self.calls.append({"url": url, "headers": dict(headers), "json": json, "timeout": timeout})
        result = self.responses[len(self.calls) - 1]
        if isinstance(result, Exception):
            raise result
        return result


def test_missing_account_or_credential_is_a_calm_not_connected_state() -> None:
    called: list[str] = []

    def reader(target: str) -> str | None:
        called.append(target)
        return "must-not-be-used"

    missing_account = collect_audience(SITES, environ={}, read_credential=reader)
    assert missing_account["available"] is False
    assert missing_account["connected"] is False
    assert missing_account["state"] == "not_connected"
    assert missing_account["message"] == NOT_CONNECTED_MESSAGE
    assert NOT_CONNECTED_MESSAGE == ("Not connected - needs a read-only Cloudflare key (see docs)")
    assert called == []

    missing_key = collect_audience(
        SITES, environ={ACCOUNT_ENV: "account-123"}, read_credential=lambda target: None
    )
    assert missing_key["state"] == "not_connected"
    assert missing_key["message"] == NOT_CONNECTED_MESSAGE
    assert missing_key["available"] is False


def test_connected_rum_and_d1_payloads_are_grouped_by_city() -> None:
    now = datetime(2026, 12, 21, 18, 0, tzinfo=UTC)
    token = "super-secret-read-token"
    rum_payload = {
        "data": {
            "viewer": {
                "accounts": [
                    {
                        "rumPageloadEventsAdaptiveGroups": [
                            {
                                "count": 100,
                                "sum": {"visits": 10},
                                "dimensions": {
                                    "date": "2026-12-21",
                                    "requestHost": "boulder.civiccastbrief.org",
                                },
                            },
                            {
                                "count": 40,
                                "sum": {"visits": 4},
                                "dimensions": {
                                    "date": "2026-12-18",
                                    "requestHost": "boulder.civiccastbrief.org",
                                },
                            },
                            {
                                "count": 500,
                                "sum": {"visits": 50},
                                "dimensions": {
                                    "date": "2026-12-06",
                                    "requestHost": "boulder.civiccastbrief.org",
                                },
                            },
                            {
                                "count": 999,
                                "sum": {"visits": 999},
                                "dimensions": {
                                    "date": "2026-12-21",
                                    "requestHost": "other.example",
                                },
                            },
                            {
                                "count": 777,
                                "sum": {"visits": 77},
                                "dimensions": {
                                    "date": "2026-11-01",
                                    "requestHost": "boulder.civiccastbrief.org",
                                },
                            },
                        ]
                    }
                ]
            }
        }
    }
    d1_payload = {
        "success": True,
        "result": [
            {
                "results": [
                    {"city": "boulder", "purpose": "episodes", "count": 7},
                    {"city": "boulder", "purpose": "newsletter", "count": 3},
                    {"city": "erie", "purpose": "episodes", "count": 2},
                    {"city": "erie", "purpose": "unknown", "count": 99},
                ]
            }
        ],
    }
    client = FakeClient([FakeResponse(rum_payload), FakeResponse(d1_payload)])
    targets: list[str] = []

    def reader(target: str) -> str:
        targets.append(target)
        return token

    result = collect_audience(
        SITES,
        now=now,
        environ={ACCOUNT_ENV: "account-123"},
        read_credential=reader,
        client=client,
    )

    assert targets == [CREDENTIAL_TARGET]
    assert result["available"] is True
    assert result["connected"] is True
    assert result["state"] == "connected"
    assert result["message"] == ""
    assert len(result["sites"]) == 2
    boulder, erie = result["sites"]
    assert boulder["visitors"] == {"1d": 10, "7d": 14, "30d": 64}
    assert boulder["pageviews"] == {"1d": 100, "7d": 140, "30d": 640}
    assert boulder["subscribers"] == {"episodes": 7, "newsletter": 3, "total": 10}
    assert len(boulder["daily"]) == 30
    assert erie["visitors"] == {"1d": 0, "7d": 0, "30d": 0}
    assert erie["pageviews"] == {"1d": 0, "7d": 0, "30d": 0}
    assert erie["subscribers"] == {"episodes": 2, "newsletter": 0, "total": 2}
    assert result["totals"]["visitors_30d"] == 64
    assert result["totals"]["pageviews_30d"] == 640
    assert result["totals"]["subscribers"] == 12

    assert len(client.calls) == 2
    graph, d1 = client.calls
    assert graph["url"] == "https://api.cloudflare.com/client/v4/graphql"
    assert graph["headers"]["Authorization"] == f"Bearer {token}"
    assert "rumPageloadEventsAdaptiveGroups" in graph["json"]["query"]
    variables = graph["json"]["variables"]
    assert variables["accountTag"] == "account-123"
    assert variables["start"].endswith("Z") and variables["end"].endswith("Z")
    assert D1_DATABASE_ID in d1["url"]
    assert d1["headers"]["Authorization"] == f"Bearer {token}"
    assert "status = 'confirmed'" in d1["json"]["sql"]
    assert "GROUP BY city, purpose" in d1["json"]["sql"]
    assert token not in json.dumps(result)


def test_a_cloudflare_failure_is_unavailable_and_never_leaks_the_token() -> None:
    token = "super-secret-read-token"
    client = FakeClient([RuntimeError(f"network failure with {token}")])

    result = collect_audience(
        SITES,
        environ={ACCOUNT_ENV: "account-123"},
        read_credential=lambda target: token,
        client=client,
    )

    assert result["available"] is False
    assert result["connected"] is True
    assert result["state"] == "unavailable"
    assert result["message"] == "Cloudflare read-only API request failed"
    assert token not in json.dumps(result)
    assert token not in result["message"]


def test_d1_errors_are_calm_and_do_not_echo_a_response_body() -> None:
    token = "super-secret-read-token"
    rum_payload = {
        "data": {
            "viewer": {
                "accounts": [
                    {
                        "rumPageloadEventsAdaptiveGroups": [
                            {
                                "count": 1,
                                "sum": {"visits": 1},
                                "dimensions": {
                                    "date": "2026-12-21",
                                    "requestHost": "boulder.civiccastbrief.org",
                                },
                            }
                        ]
                    }
                ]
            }
        }
    }
    d1_error = {"success": False, "errors": [{"message": f"bad {token}"}]}
    client = FakeClient([FakeResponse(rum_payload), FakeResponse(d1_error)])

    result = collect_audience(
        SITES,
        environ={ACCOUNT_ENV: "account-123"},
        read_credential=lambda target: token,
        client=client,
    )

    assert result["state"] == "unavailable"
    assert result["message"] == "Cloudflare D1 query failed"
    assert token not in json.dumps(result)
