"""Three OWNER-approved provider report contracts, no external traffic."""
from datetime import date
from decimal import Decimal

import httpx
import pytest

DAY = date(2026, 12, 25)


@pytest.mark.asyncio
async def test_admaven_report_contract():
    from app.integrations.ads.provider_reporting import fetch_provider_report
    def handler(request):
        assert request.url.host == "publishers.ad-maven.com"
        assert request.url.path == "/api/public/reports"
        assert request.url.params["api_token"] == "fixture"
        assert request.url.params["tags"] == "1003291"
        assert request.url.params["columns"] == "total_impressions,total_revenue"
        assert request.url.params["group_by"] == "report_date"
        return httpx.Response(200, json=[{
            "report_date": DAY.isoformat(), "total_impressions": 12,
            "total_revenue": "0.0319"}])
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        result = await fetch_provider_report(
            client, "admaven", {"report_tag_ids": "1003291"},
            {"api_key": "fixture"}, DAY, DAY)
    assert [(x.day, x.impressions, x.revenue_usd) for x in result] == [
        (DAY, 12, Decimal("0.0319"))]


@pytest.mark.asyncio
async def test_adexium_report_contract():
    from app.integrations.ads.provider_reporting import fetch_provider_report
    def handler(request):
        assert request.url.host == "api.adexium.io"
        assert request.url.path == f"/api/v{1}/widget/stats/64352"
        assert request.headers["Authorization"] == "Bearer fixture"
        assert request.url.params["viewBy"] == "date"
        return httpx.Response(200, json=[{
            "id": DAY.isoformat(), "value": DAY.isoformat(),
            "impressions": 13, "revenue": "0.0319"}])
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        result = await fetch_provider_report(
            client, "adexium", {"report_widget_id": "64352"},
            {"api_key": "fixture"}, DAY, DAY)
    assert [(x.day, x.impressions, x.revenue_usd) for x in result] == [
        (DAY, 13, Decimal("0.0319"))]


@pytest.mark.asyncio
async def test_richads_report_contract():
    from app.integrations.ads.provider_reporting import fetch_provider_report
    def handler(request):
        assert request.url.host == "api.admachine.co"
        assert request.url.params["api_key"] == "fixture"
        assert request.url.params["filter[ssp_id][id][0]"] == "42"
        assert request.url.params["segment"] == "day"
        return httpx.Response(200, json={"response": {"result": [{
            "name": DAY.isoformat(), "impressions": 100,
            "publisher_profit": "0.123456789012"}],
            "total": {"impressions": 100, "publisher_profit": "0.123456789012"}}})
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        result = await fetch_provider_report(
            client, "richads", {"ssp_id": "42"},
            {"api_key": "fixture"}, DAY, DAY)
    assert [(x.day, x.impressions, x.revenue_usd) for x in result] == [
        (DAY, 100, Decimal("0.123456789012"))]
