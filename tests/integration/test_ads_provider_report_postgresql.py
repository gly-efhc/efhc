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


async def test_unintegrated_providers_cannot_be_enabled_or_reported_healthy(db_session):
    from app.integrations.ads.base import AdContext
    from app.integrations.ads.registry import get_provider_adapter
    from app.models.ads_models import AdProviderConfig
    from app.services.ads.provider_registry import get_descriptor
    from app.services.admin import admin_ads_service

    for code in ("tads", "mybid", "gigapub", "cleanads", "adloop", "adsun"):
        descriptor = get_descriptor(code)
        saved = await admin_ads_service.save_provider(
            db_session, code=code, admin_global_id=10001, enabled=True,
            public_config={field: "configured" for field in descriptor.required_public_fields},
        )
        assert saved["enabled"] is False
        assert saved["configuration_status"] == "NOT_SUPPORTED"
        assert saved["health"] == "not_integrated"
        with pytest.raises(ValueError, match="UNKNOWN_PROVIDER"):
            get_provider_adapter(code)
        result = await admin_ads_service.test_provider(
            db_session, code=code, admin_global_id=10001,
            context=AdContext(app_language="ru"), mode="configuration",
        )
        assert result["status"] == "NOT_SUPPORTED"
        assert result["eligible"] is False
        row = (await db_session.execute(
            select(AdProviderConfig).where(AdProviderConfig.code == code)
        )).scalar_one()
        assert row.enabled is False
        assert row.health_status != "healthy"

    await admin_ads_service.save_provider(
        db_session, code="adsgram", admin_global_id=10001,
        enabled=True, public_config={"reward_block_id": "123"},
    )
    result = await admin_ads_service.test_provider(
        db_session, code="adsgram", admin_global_id=10001,
        context=AdContext(app_language="ru"), mode="configuration",
    )
    assert result["status"] == "CONFIGURATION_VALID"
    row = (await db_session.execute(
        select(AdProviderConfig).where(AdProviderConfig.code == "adsgram")
    )).scalar_one()
    assert row.health_status != "healthy"
