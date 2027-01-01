"""Monthly snapshot persistence: only its own table, no financial writes."""
from __future__ import annotations

from collections.abc import Mapping
from datetime import date, datetime
from typing import Any, cast

from app.models.economy_monthly_snapshot_models import EconomyMonthlySnapshot
from sqlalchemy import select, text, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

_MONTH_LOCK = 386924107652


async def try_lock_and_clock(db: AsyncSession) -> Mapping[str, Any]:
    return (await db.execute(text(
        "SELECT pg_try_advisory_xact_lock(CAST(:key AS bigint)) AS locked, "
        "statement_timestamp() AS as_of"
    ), {"key": _MONTH_LOCK})).mappings().one()


async def latest_month(db: AsyncSession) -> EconomyMonthlySnapshot | None:
    stmt = (
        select(EconomyMonthlySnapshot)
        .order_by(EconomyMonthlySnapshot.month_start.desc())
        .limit(1)
        .with_for_update()
    )
    return (await db.execute(stmt)).scalar_one_or_none()


async def insert_open(
    db: AsyncSession, *, month_start: date, period_end: date,
    tracking_started_at: datetime, history_start_at: datetime | None,
) -> None:
    stmt = insert(EconomyMonthlySnapshot).values(
        month_start=month_start, period_end=period_end,
        tracking_started_at=tracking_started_at, state="open",
        history_start_at=history_start_at,
        history_origin=("retained_record" if history_start_at is not None
                        else "activation_only"),
    ).on_conflict_do_nothing(index_elements=["month_start"])
    await db.execute(stmt)


async def finalize_open(
    db: AsyncSession, *, month_start: date, values: Mapping[str, Any],
) -> None:
    stmt = (
        update(EconomyMonthlySnapshot)
        .where(EconomyMonthlySnapshot.month_start == month_start)
        .where(EconomyMonthlySnapshot.state == "open")
        .where(EconomyMonthlySnapshot.computed_at.is_(None))
        .values(**values)
        .returning(EconomyMonthlySnapshot.month_start)
    )
    (await db.execute(stmt)).scalar_one()


async def earliest_retained_economic_record(
    db: AsyncSession,
) -> datetime | None:
    """One-time cursor, never a claim of complete earlier history.

    The user-side ledger is retained economic evidence even when its
    external settlement proof has since expired; the monthly aggregate
    will qualify the amount and mark actual proof gaps independently.
    """
    await db.execute(text("SET LOCAL statement_timeout = '3000ms'"))
    row = await db.execute(text("""
        SELECT min(source_at) FROM (
          (SELECT e.created_at AS source_at
             FROM efhc_core.efhc_transfers_log e
            WHERE e.global_id IS NOT NULL AND e.system_entity IS NULL
              AND e.amount>0 AND e.direction='credit'
              AND (
                 (e.balance_type='main' AND e.reason IN (
                    'shop_external_efhc_confirm','deposit_efhc_confirm',
                    'efhc_external_deposit','efhc_jetton_nomemo_wallet_bound',
                    'exchange_kwh_to_efhc','panel_spend_kwh_conversion'))
                 OR (e.balance_type='bonus' AND (
                    e.reason LIKE 'task_bonus:%' OR e.reason IN (
                       'referral_active_unit','referral_level_bonus')
                    OR e.reason LIKE 'admin_manual_%' OR e.reason LIKE 'ADMIN_%'
                    OR (CASE WHEN pg_input_is_valid(e.meta,'jsonb')
                         THEN e.meta::jsonb ELSE '{}'::jsonb END)
                           ->>'source'='admin_manual_bank_transfer'))
              )
            ORDER BY e.created_at ASC, e.id ASC LIMIT 1)
          UNION ALL
          SELECT min(o.paid_at)
            FROM efhc_core.shop_orders o
           WHERE o.type='NFT' AND o.paid_at IS NOT NULL
             AND o.status IN ('PAID_PENDING_MANUAL','APPROVED','REJECTED')
             AND (
                 (o.extra->>'payment_method' IN ('TON','USDT')
                  AND EXISTS (
                    SELECT 1 FROM efhc_core.payment_intents i
                      WHERE i.id::text=o.extra->>'intent_id'
                        AND i.global_id=o.global_id
                        AND i.purpose='shop_external'
                        AND i.status='CONFIRMED'
                        AND i.external_tx_hash=o.tx_hash))
                 OR (o.extra->>'payment_method'='EFHC'
                     AND EXISTS (
                        SELECT 1 FROM efhc_core.efhc_transfers_log e
                          WHERE e.global_id=o.global_id
                            AND e.idempotency_key IN (
                              concat(o.idempotency_key,chr(58),'main'),
                              concat(o.idempotency_key,chr(58),'bonus'))
                            AND e.direction='debit'
                            AND e.system_entity IS NULL))
             )
          UNION ALL
          SELECT min(w.processed_at)
            FROM efhc_core.withdraw_requests w
           WHERE w.status='PAID' AND w.processed_at IS NOT NULL
             AND nullif(btrim(w.tx_hash),'') IS NOT NULL
             AND EXISTS (
               SELECT 1 FROM efhc_admin.admin_action_log l
                WHERE l.target_type='withdrawal' AND l.target_id=w.id::text
                  AND ((l.action='WITHDRAWAL_PAYOUT_NETWORK_RECONCILED'
                    AND l.details_json->'meta'->>'source'=
                        'scheduler_network_reconciliation'
                    AND l.details_json->'meta'->>'tx_hash'=w.tx_hash)
                   OR (l.action='WITHDRAWAL_WALLET_SEND_CONFIRMED'
                    AND right(l.details_json->>'details',
                              length('; tx_hash='||w.tx_hash))=
                              '; tx_hash='||w.tx_hash)))
        ) retained
        WHERE source_at <= statement_timestamp()
    """))
    return cast(datetime | None, row.scalar_one())


async def list_closed_months(
    db: AsyncSession, *, before: date | None, limit: int
) -> list[EconomyMonthlySnapshot]:
    stmt = (
        select(EconomyMonthlySnapshot)
        .where(EconomyMonthlySnapshot.state == "closed")
        .order_by(EconomyMonthlySnapshot.month_start.desc())
        .limit(limit)
    )
    if before is not None:
        stmt = stmt.where(EconomyMonthlySnapshot.month_start < before)
    return list((await db.execute(stmt)).scalars())

async def get_closed_month(
    db: AsyncSession, *, month_start: date
) -> EconomyMonthlySnapshot | None:
    stmt = (
        select(EconomyMonthlySnapshot)
        .where(EconomyMonthlySnapshot.month_start == month_start)
        .where(EconomyMonthlySnapshot.state == "closed")
    )
    return (await db.execute(stmt)).scalar_one_or_none()
