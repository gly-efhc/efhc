(
    'Read-only daily earnings reports; never used as proof of an EFHC '
    'reward.'
)

from __future__ import annotations

import re
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any

import httpx
from app.contracts.ads_provider_contract import ProviderReportDay

REPORTING_PROVIDERS = ("admaven", "adexium", "richads")


def reporting_ready(
    provider: str, public: dict[str, Any], secret: dict[str, str]
) -> bool:
    if not str(secret.get("api_key", "")).strip():
        return False
    if provider == "admaven":
        return bool(
            re.fullmatch(
                r"[0-9]+(?:\s*,\s*[0-9]+)*",
                str(public.get("report_tag_ids", "")).strip(),
            )
        )
    if provider == "adexium":
        return bool(
            re.fullmatch(
                r"[0-9]+",
                str(public.get("report_widget_id", "")).strip(),
            )
        )
    if provider == "richads":
        return bool(
            re.fullmatch(
                r"[0-9]+", str(public.get("ssp_id", "")).strip()
            )
        )
    return False


def _rows(payload: Any, provider: str) -> list[Any]:
    if provider == "richads":
        if not isinstance(payload, dict) or not isinstance(
            payload.get("response"), dict
        ):
            raise ValueError("ADS_REPORT_INVALID_SHAPE")
        payload = payload["response"].get("result")
    elif provider == "admaven" and isinstance(payload, dict):
        # The documented endpoint promises JSON and named columns but
        # does
        # not publish a response example. Accept only an explicit data
        # array.
        payload = payload.get("data")
    if not isinstance(payload, list):
        raise ValueError("ADS_REPORT_INVALID_SHAPE")
    return payload


def _parse(
    payload: Any, provider: str, start: date, end: date
) -> list[ProviderReportDay]:
    keys = {
        "admaven": (
            "report_date",
            "total_impressions",
            "total_revenue",
        ),
        "adexium": ("id", "impressions", "revenue"),
        "richads": ("name", "impressions", "publisher_profit"),
    }[provider]
    result: list[ProviderReportDay] = []
    seen: set[date] = set()
    for row in _rows(payload, provider):
        if not isinstance(row, dict):
            raise ValueError("ADS_REPORT_INVALID_ROW")
        try:
            day = date.fromisoformat(str(row[keys[0]]))
            count = Decimal(str(row[keys[1]]))
            money = Decimal(str(row[keys[2]]))
        except (KeyError, ValueError, InvalidOperation):
            raise ValueError("ADS_REPORT_INVALID_ROW") from None
        if (
            not start <= day <= end
            or day in seen
            or not count.is_finite()
            or count < 0
            or count != count.to_integral_value()
            or count > 9_223_372_036_854_775_807
            or not money.is_finite()
            or abs(money) >= Decimal("10000000000000000")
        ):
            raise ValueError("ADS_REPORT_INVALID_ROW")
        seen.add(day)
        result.append(ProviderReportDay(day, int(count), money))
    return result


async def fetch_provider_report(
    client: httpx.AsyncClient,
    provider: str,
    public: dict[str, Any],
    secret: dict[str, str],
    start: date,
    end: date,
) -> list[ProviderReportDay]:
    if (
        not reporting_ready(provider, public, secret)
        or end < start
        or (end - start).days >= 30
    ):
        raise ValueError("ADS_REPORT_CONFIG_OR_PERIOD")
    first, last = start.isoformat(), end.isoformat()
    key = secret["api_key"]
    headers: dict[str, str] = {}
    params: dict[str, str]
    if provider == "admaven":
        url = "https://publishers.ad-maven.com/api/public/reports"
        tags = ",".join(
            x.strip() for x in str(public["report_tag_ids"]).split(",")
        )
        params = {
            "api_token": key,
            "from_date": first,
            "to_date": last,
            "group_by": "report_date",
            "tags": tags,
            "columns": "total_impressions,total_revenue",
        }
    elif provider == "adexium":
        widget = str(public["report_widget_id"]).strip()
        # fixed external API protocol version, not an internal name
        version = 1
        url = f"https://api.adexium.io/api/v{version}/widget/stats/{widget}"
        headers = {"Authorization": f"Bearer {key}"}
        params = {"startDate": first, "endDate": last, "viewBy": "date"}
    else:
        url = "https://api.admachine.co/api/reports/"
        params = {
            "from": first,
            "to": last,
            "segment": "day",
            "output": "json",
            "api_key": key,
            "filter[ssp_id][id][0]": str(public["ssp_id"]).strip(),
        }
    try:
        response = await client.get(
            url, params=params, headers=headers, follow_redirects=False
        )
        if response.status_code != 200:
            raise ValueError("ADS_REPORT_HTTP_ERROR")
        if len(response.content) > 2_000_000:
            raise ValueError("ADS_REPORT_TOO_LARGE")
        payload = response.json(parse_float=Decimal)
    except (httpx.HTTPError, ValueError):
        # Never propagate an exception containing a credential-bearing
        # URL.
        raise ValueError("ADS_REPORT_FETCH_FAILED") from None
    return _parse(payload, provider, start, end)


async def fetch_provider_report_once(
    provider: str,
    public: dict[str, Any],
    secret: dict[str, str],
    start: date,
    end: date,
) -> list[ProviderReportDay]:
    async with httpx.AsyncClient(
        timeout=15.0, follow_redirects=False
    ) as client:
        return await fetch_provider_report(
            client, provider, public, secret, start, end
        )
