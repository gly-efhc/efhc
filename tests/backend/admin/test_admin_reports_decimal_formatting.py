from __future__ import annotations

from decimal import Decimal

from app.services.admin import admin_observability_service, admin_domain_report_service


def test_admin_observability_decimal_formatting_uses_decimals_kwarg():
    assert admin_observability_service._numeric_str(
        Decimal("1.230000009")
    ) == "1.23"


def test_admin_reports_decimal_formatting_uses_decimals_kwarg():
    assert admin_domain_report_service._num(Decimal("1.230000009")) == 1.23
