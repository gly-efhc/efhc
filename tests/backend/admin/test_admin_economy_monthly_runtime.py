"""Monthly close: isolated PostgreSQL exact periods and immutable snapshots."""
from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession
from app.crud.admin import admin_economy_monthly_crud as monthly_crud

from app.crud.admin import admin_economy_report_crud as report_crud
from app.services.admin import admin_economy_monthly_service as service

pytestmark = pytest.mark.asyncio


async def test_monthly_close_confirmation_time_and_restart_no_scan(
    db_session, monkeypatch, async_engine
):
    db = db_session
    now = (await db.execute(text("SELECT statement_timestamp()"))).scalar_one()
    current = now.date().replace(day=1)
    previous = (current - timedelta(days=1)).replace(day=1)
    missed = (previous - timedelta(days=1)).replace(day=1)
    old_start = datetime.combine(missed, datetime.min.time(), tzinfo=UTC)
    old_end = datetime.combine(previous, datetime.min.time(), tzinfo=UTC)
    next_end = datetime.combine(current, datetime.min.time(), tzinfo=UTC)
    gid = 8000000095
    await db.execute(text("""
        INSERT INTO efhc_core.users
        (global_id, username, is_vip, is_active, main_balance, bonus_balance,
         total_generated_kwh, exchanged_kwh_total, created_at, updated_at)
        VALUES (:gid, 'monthly-proof', false, true, 0, 0, 0, 0, now(), now())
    """), {"gid": gid})
    # External operation is physically in missed month but only confirmed
    # and credited exactly at next month's opening boundary.
    iid = 820001
    digest = "cd" * 32
    payload = f"EFHC2:deposit_efhc:{iid}:G{gid}:TON:1234567891"
    await db.execute(text("""
        INSERT INTO efhc_core.payment_intents
          (id, global_id, purpose, asset, amount_asset_d8, efhc_amount_d8,
           status, idempotency_key, payload, to_address, external_tx_hash,
           created_at, expires_at, updated_at)
        VALUES (:iid,:gid,'deposit_efhc','TON',1.23456789,20.12345678,
                'CONFIRMED','monthly-intent',:payload,'fixture',:digest,
                :old, :close, :confirmed)
    """), {"iid": iid, "gid": gid, "payload": payload, "digest": digest,
           "old": old_end - timedelta(hours=1),
           "close": old_end + timedelta(hours=1), "confirmed": old_end})
    await db.execute(text("""
        INSERT INTO efhc_core.tx_hash_locks
          (tx_hash,purpose,intent_id,global_id,trusted_operation_at,
           server_first_seen_at,created_at)
        VALUES (:digest,'deposit_efhc',:iid,:gid,:old,:old,:confirmed)
    """), {"digest": digest, "iid": iid, "gid": gid,
           "old": old_end - timedelta(hours=1), "confirmed": old_end})

    async def ledger(key, reason, amount, at, kind="main"):
        await db.execute(text("""
            INSERT INTO efhc_core.efhc_transfers_log
              (global_id,amount,direction,balance_type,reason,
               idempotency_key,created_at)
            VALUES (:gid,:amount,'credit',:kind,:reason,:key,:at)
        """), {"gid": gid, "amount": Decimal(amount), "kind": kind,
               "reason": reason, "key": key, "at": at})
    await ledger(f"intent:{iid}:confirm:{digest}", "deposit_efhc_confirm",
                 "20.12345678", old_end)
    await ledger("monthly-gen-old", "exchange_kwh_to_efhc", "1.00000001",
                 old_end - timedelta(microseconds=1))
    await ledger("monthly-gen-next", "panel_spend_kwh_conversion", "2.00000002",
                 old_end)
    await ledger("monthly-bonus", "referral_active_unit", "0.1", old_end, "bonus")
    await ledger("monthly-gen-current", "exchange_kwh_to_efhc", "9",
                 next_end)
    # A retained actual credit whose historical transaction lock has
    # expired cannot be mistaken for fully proved external receipts.
    await ledger("monthly-expired-proof", "deposit_efhc_confirm", "99",
                 old_end + timedelta(hours=1))
    before = (await db.execute(text(
        "SELECT count(*) FROM efhc_core.efhc_transfers_log"
    ))).scalar_one()

    calls: list[tuple[Any, Any]] = []
    original = report_crud.read_monthly_economy_source
    async def counted(db_, *, period_start, period_end):
        calls.append((period_start, period_end))
        return await original(db_, period_start=period_start,
                              period_end=period_end)
    monkeypatch.setattr(report_crud, "read_monthly_economy_source", counted)

    initialized = await service.close_due_month(db)
    assert initialized.state == "initialized"
    assert initialized.next_due_at == old_end
    assert not calls
    await service.close_due_month(db)
    async with AsyncSession(async_engine) as contender:
        async with contender.begin():
            other = await monthly_crud.try_lock_and_clock(contender)
            assert other["locked"] is False
    await service.close_due_month(db)
    await service.close_due_month(db)
    rows = (await db.execute(text("""
        SELECT * FROM efhc_core.economy_monthly_snapshot
         ORDER BY month_start
    """))).mappings().all()
    assert len(rows) == 3
    first, second, open_month = rows
    assert first["month_start"] == missed and first["state"] == "closed"
    assert first["history_origin"] == "retained_record"
    assert first["history_start_at"] == old_end - timedelta(microseconds=1)
    assert first["gram_paid_d9"] == 0
    assert first["receipts_total_efhc_d8"] == 0
    assert first["generation_credited_d8"] == 100000001
    assert first["stock_as_of"] is None
    assert first["stock_exact_at_boundary"] is False
    assert second["month_start"] == previous and second["state"] == "closed"
    assert second["gram_paid_d9"] == 1234567891
    assert second["receipts_total_efhc_d8"] == 2012345678
    assert second["generation_credited_d8"] == 200000002
    assert second["bonus_awarded_d8"] == 10000000
    assert second["coverage_scope"] == "retained_verified"
    assert second["external_proof_coverage"] == "expired_possible"
    assert second["missing_proof_count"] == 1
    assert open_month["month_start"] == current and open_month["state"] == "open"
    assert open_month["computed_at"] is None
    assert open_month["history_start_at"] == first["history_start_at"]
    assert calls == [(old_start, old_end), (old_end, next_end)]
    assert (await db.execute(text(
        "SELECT count(*) FROM efhc_core.efhc_transfers_log"
    ))).scalar_one() == before
    # A restart clears only in-memory scheduling; persisted state suppresses
    # the aggregate and protects finalized rows.
    await service.close_due_month(db)
    assert len(calls) == 2
    saved = (await db.execute(text("""
        SELECT generation_credited_d8 FROM efhc_core.economy_monthly_snapshot
         WHERE month_start=:month
    """), {"month": previous})).scalar_one()
    assert saved == 200000002
