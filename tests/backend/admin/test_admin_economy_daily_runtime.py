"""Daily aggregate persistence is idempotent, dated, and non-financial."""
from datetime import UTC, date, datetime
from decimal import Decimal
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import text
from app.services.admin import admin_economy_daily_service as daily
from app.crud.admin import admin_economy_daily_crud as crud
from app.services.admin import admin_economy_period_values as period


@pytest.mark.asyncio
async def test_daily_snapshot_seals_parts_once(db_session):
    db = db_session
    day = date(2026, 12, 30)
    first = datetime(2026, 12, 30, 1, tzinfo=UTC)
    next_day = datetime(2026, 12, 31, 1, tzinfo=UTC)
    await crud.save_flow(
        db, day=day, computed_at=next_day, coverage="retained_verified",
        values={"bank_credit": "100.00000001"},
    )
    await crud.save_flow(
        db, day=day, computed_at=next_day, coverage="expired_possible",
        values={"bank_credit": "0.00000000"},
    )
    initial = {
        "snapshot_as_of": first, "as_of": first,
        "reserve_efhc_d8": Decimal("601549339657044"),
        "pending_held_efhc": "2.00000000",
    }
    assert await daily._save_stock(db, row=initial, now=first)
    assert await daily._save_stock(
        db, row={**initial, "reserve_efhc_d8": Decimal(0)}, now=first,
    )
    assert not await daily._save_stock(db, row=initial, now=next_day)
    rows = await crud.read_days(db, start=day, end=next_day.date())
    assert len(rows) == 1
    row = rows[0]
    assert row.flows == {"bank_credit": "100.00000001"}
    assert row.coverage == "retained_verified"
    assert row.stocks is not None
    assert row.stocks["stock_reserve"] == "6015493.39657044"
    assert row.stock_as_of == first
    assert row.stocks["stock_fixed_obligations"] is None


def test_derived_legacy_stock_uses_only_same_sample():
    values = {
        "stock_reserve": "6015493.39657044",
        "stock_circulation": "3984506.60342956",
        "stock_generated_kwh": "1635198.16832397",
        "stock_pending_kwh": "1630964.76489441",
    }
    period.stock_derived(values)
    assert values["stock_actual_mass"] == "10000000.00000000"
    assert values["stock_converted_kwh"] == "4233.40342956"
    assert values.get("stock_fixed_obligations") is None

@pytest.mark.asyncio
async def test_year_bank_uses_retained_boundary_not_present_balance(db_session):
    db = db_session
    await db.execute(text("""
        INSERT INTO efhc_core.bank_balance (key,balance,created_at,updated_at)
        VALUES ('EFHC_MAIN', 6015503.39657044,
                '2026-11-10T17:58:28Z', '2027-01-01T00:00:01Z')
    """))
    for key, direction, amount, moment in (
        ("credit", "credit", "8719318.00000000", "2026-11-10T18:00:00Z"),
        ("debit", "debit", "7703824.60342956", "2026-12-29T00:00:00Z"),
        ("later", "credit", "10.00000000", "2027-01-01T00:00:01Z"),
    ):
        await db.execute(text("""
            INSERT INTO efhc_core.efhc_transfers_log
              (system_entity, amount, direction, balance_type,
               reason, idempotency_key, created_at)
            VALUES ('BANK_EFHC', CAST(:amount AS numeric), :direction,
                    'main', 'test', :key, CAST(:moment AS timestamptz))
        """), {"amount": amount, "direction": direction, "key": key,
               "moment": datetime.fromisoformat(moment)})
    result = await period.bank_values(
        db, start=datetime(2026, 1, 1, tzinfo=UTC),
        end=datetime(2027, 1, 1, tzinfo=UTC),
        now=datetime(2027, 1, 15, tzinfo=UTC),
    )
    assert result == {
        "bank_opening": "5000000.00000000",
        "bank_credit": "8719318.00000000",
        "bank_debit": "7703824.60342956",
        "bank_closing": "6015493.39657044",
    }
    expired = await period.bank_values(
        db, start=datetime(2026, 1, 1, tzinfo=UTC),
        end=datetime(2027, 1, 1, tzinfo=UTC),
        now=datetime(2028, 1, 2, tzinfo=UTC),
    )
    assert all(value is None for value in expired.values())


@pytest.mark.asyncio
async def test_daily_observation_independent_of_admin_singleton(
    db_session, monkeypatch,
):
    db = db_session
    now = datetime(2027, 1, 1, 1, tzinfo=UTC)
    projection = AsyncMock(return_value={
        "as_of": now, "pending_held_efhc": "2.00000000",
    })
    source = AsyncMock(return_value={
        "source_as_of": now, "reserve_efhc_d8": 600000000000000,
        "users_main_efhc_d8": 400000000000000,
        "users_bonus_efhc_d8": 0, "panel_spent_efhc_d8": 100000000,
        "generated_kwh_d8": 300000000, "converted_kwh_d8": 100000000,
        "fixed_generated_kwh_d8": 0, "fixed_population": 0,
        "minted_efhc_d8": 500000000000000, "burned_efhc_d8": 0,
    })
    monkeypatch.setattr(daily.crud, "has_bank", AsyncMock(return_value=True))
    monkeypatch.setattr(daily.report_crud, "read_monthly_economy_source",
                        projection)
    monkeypatch.setattr(daily.bank_crud, "read_snapshot_source", source)
    state, _ = await daily.collect_one(db, now=now)
    assert state == "sampled"
    state, _ = await daily.collect_one(db, now=now)
    assert state == "not_due"
    assert projection.await_count == 1
    assert source.await_count == 1
    rows = await crud.read_days(
        db, start=now.date(), end=date(2027, 1, 2),
    )
    assert len(rows) == 1 and rows[0].stocks is not None
    assert rows[0].stocks["stock_reserve"] == "6000000.00000000"
    assert rows[0].stocks["stock_actual_mass"] == "10000000.00000000"
    assert rows[0].stock_as_of == now



def test_missing_stock_is_partial_scheduler_outcome():
    from app.services.scheduler_service import _scheduler_error_code

    due = datetime(2027, 1, 1, 1, 10, tzinfo=UTC)
    result = daily._result("recorded_stock_pending", due)
    assert result["status"] == "partial"
    assert result["state"] == "recorded_stock_pending"
    assert _scheduler_error_code(result, "partial") == (
        "ECONOMY_DAILY_STOCK_PENDING"
    )


@pytest.mark.asyncio
async def test_failed_daily_stock_keeps_confirmed_flow(db_session, monkeypatch):
    now = datetime(2027, 1, 1, 1, tzinfo=UTC)
    day = date(2026, 12, 31)
    row = dict.fromkeys((
        "gram_paid", "gram_legacy", "usdt_paid", "efhc_paid",
        "gram_received", "usdt_received", "efhc_received",
        "vip_gram", "vip_gram_legacy", "vip_usdt", "vip_efhc",
        "paid_efhc", "generation_credited", "bonuses_awarded",
    ), "0")
    row.update(
        as_of=now, receipts_total="1.00000000",
        pending_held_efhc="0", missing_proof_count=0,
        unassigned_confirmation_count=0,
        usdt_invalid_precision=False, vip_usdt_invalid_precision=False,
    )
    monkeypatch.setattr(daily.crud, "has_bank", AsyncMock(return_value=True))
    monkeypatch.setattr(daily.crud, "missing_day", AsyncMock(return_value=day))
    monkeypatch.setattr(daily.report_crud, "read_monthly_economy_source",
                        AsyncMock(return_value=row))
    monkeypatch.setattr(daily, "bank_values", AsyncMock(
        return_value=dict.fromkeys(period.BANK_KEYS)
    ))
    monkeypatch.setattr(daily.bank_crud, "read_snapshot_source",
                        AsyncMock(side_effect=ValueError("sample failed")))
    state, due = await daily.collect_one(db_session, now=now)
    assert daily._result(state, due)["status"] == "partial"
    rows = await crud.read_days(db_session, start=day, end=now.date())
    assert len(rows) == 1 and rows[0].flows is not None
    assert rows[0].flows["receipts_total"] == "1.00000000"
    assert rows[0].stocks is None
