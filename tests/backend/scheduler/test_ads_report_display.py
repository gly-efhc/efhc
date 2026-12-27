"""OWNER-approved actual report display: weighted income, no fake zero."""
from decimal import Decimal


def test_report_display_uses_provider_impressions_and_nullable_revenue():
    from app.services.ads.provider_reporting_service import report_display
    actual = report_display(3, 100, Decimal("0.12345678"))
    assert actual["days"] == 3
    assert actual["impressions"] == 100
    assert actual["revenue_usd"] == "0.12345678"
    assert actual["revenue_per_impression_usd"] == "0.00123457"
    zero = report_display(1, 0, Decimal("0"))
    assert zero["revenue_usd"] == "0.00000000"
    assert zero["revenue_per_impression_usd"] is None
    missing = report_display(0, None, None)
    assert missing["revenue_usd"] is None
    assert missing["impressions"] is None
    assert missing["revenue_per_impression_usd"] is None
