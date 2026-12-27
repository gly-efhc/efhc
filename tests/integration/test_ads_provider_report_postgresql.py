"""OWNER-approved persisted report correction and failure safety."""
from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy import select

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]


async def test_daily_provider_report_upsert_and_rollback(integration_session_factory):
    from app.integrations.ads.provider_reporting import ProviderReportDay
    from app.crud.ads_provider_reporting_crud import upsert_provider_report
    from app.models.ads_models import AdProviderReport
    day = date(2026, 12, 26)
    async with integration_session_factory() as db, db.begin():
        await upsert_provider_report(db, "admaven", [
            ProviderReportDay(day, 100, Decimal("0.25"))])
        await upsert_provider_report(db, "admaven", [
            ProviderReportDay(day, 120, Decimal("0.24"))])
        rows = (await db.execute(select(AdProviderReport).where(
            AdProviderReport.provider == "admaven",
            AdProviderReport.metric_date == day))).scalars().all()
        assert len(rows) == 1
        assert rows[0].impressions == 120
        assert rows[0].revenue_usd == Decimal("0.24")
    async with integration_session_factory() as db:
        await upsert_provider_report(db, "admaven", [
            ProviderReportDay(day, 200, Decimal("1.00"))])
        await db.rollback()
    async with integration_session_factory() as db, db.begin():
        result = (await db.execute(select(AdProviderReport).where(
            AdProviderReport.provider == "admaven",
            AdProviderReport.metric_date == day))).scalar_one()
        assert result.impressions == 120
        assert result.revenue_usd == Decimal("0.24")
        await db.delete(result)
