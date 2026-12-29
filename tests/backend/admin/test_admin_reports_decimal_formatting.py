from __future__ import annotations

from decimal import Decimal

from app.services.admin import admin_observability_service, admin_domain_report_service


def test_admin_observability_decimal_formatting_uses_decimals_kwarg():
    assert admin_observability_service._numeric_str(
        Decimal("1.230000009")
    ) == "1.23"


def test_admin_reports_decimal_formatting_uses_decimals_kwarg():
    assert admin_domain_report_service._num(Decimal("1.230000009")) == 1.23


async def _read_real_bank_reserve(db):
    from app.crud.admin.admin_stats_crud import bank_balance
    return (await bank_balance(db)).scalar_one_or_none()


import pytest


@pytest.mark.asyncio
async def test_bank_stats_use_physical_bank_balance_columns(db_session):
    from sqlalchemy import text
    await db_session.execute(text(
        "INSERT INTO efhc_core.bank_balance(key,balance) VALUES ('EFHC_MAIN', :balance) "
        "ON CONFLICT (key) DO UPDATE SET balance = EXCLUDED.balance"
    ), {"balance": Decimal("12.34567890")})
    assert await _read_real_bank_reserve(db_session) == Decimal("12.34567890")
