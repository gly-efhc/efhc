"""Bounded read-only aggregate of canonical EFHC economic evidence."""
from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime
from typing import Any

from app.crud.shop_crud import _ADMIN_PAID_PROOF
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

# The all-history read combines sealed monthly flows and the disjoint
# confirmation-time interval in one statement. Current stock remains
# the pre-existing singleton; no scheduler or writes from this GET.
# Existing paid proof remains the authority for live settlement.
_SQL = text(
    """
WITH sealed AS (
    SELECT count(*) AS month_count,
           max(period_end)::timestamp AT TIME ZONE 'UTC'
               AS through_at,
           CASE WHEN count(gram_paid_d9)=count(*)
                THEN coalesce(sum(gram_paid_d9),0)
                     *0.000000001::numeric END AS gram_paid,
           CASE WHEN count(gram_legacy_paid_d8)=count(*)
                THEN coalesce(sum(gram_legacy_paid_d8),0)
                     *0.00000001::numeric END AS gram_legacy,
           coalesce(sum(usdt_paid_d6),0)
               *0.000001::numeric AS usdt_paid,
           CASE WHEN count(efhc_paid_d8)=count(*)
                THEN coalesce(sum(efhc_paid_d8),0)
                     *0.00000001::numeric END AS efhc_paid,
           CASE WHEN count(gram_received_d8)=count(*)
                THEN coalesce(sum(gram_received_d8),0)
                     *0.00000001::numeric END AS gram_received,
           CASE WHEN count(usdt_received_d8)=count(*)
                THEN coalesce(sum(usdt_received_d8),0)
                     *0.00000001::numeric END AS usdt_received,
           CASE WHEN count(efhc_received_d8)=count(*)
                THEN coalesce(sum(efhc_received_d8),0)
                     *0.00000001::numeric END AS efhc_received,
           CASE WHEN count(receipts_total_efhc_d8)=count(*)
                THEN coalesce(sum(receipts_total_efhc_d8),0)
                     *0.00000001::numeric END AS receipts_total,
           CASE WHEN count(vip_gram_paid_d9)=count(*)
                THEN coalesce(sum(vip_gram_paid_d9),0)
                     *0.000000001::numeric END AS vip_gram,
           CASE WHEN count(vip_gram_legacy_paid_d8)=count(*)
                THEN coalesce(sum(vip_gram_legacy_paid_d8),0)
                     *0.00000001::numeric END AS vip_gram_legacy,
           coalesce(sum(vip_usdt_paid_d6),0)
               *0.000001::numeric AS vip_usdt,
           CASE WHEN count(vip_efhc_paid_d8)=count(*)
                THEN coalesce(sum(vip_efhc_paid_d8),0)
                     *0.00000001::numeric END AS vip_efhc,
           CASE WHEN count(withdrawals_paid_d8)=count(*)
                THEN coalesce(sum(withdrawals_paid_d8),0)
                     *0.00000001::numeric END AS paid_efhc,
           CASE WHEN count(generation_credited_d8)=count(*)
                THEN coalesce(sum(generation_credited_d8),0)
                     *0.00000001::numeric END AS generation_credited,
           CASE WHEN count(bonus_awarded_d8)=count(*)
                THEN coalesce(sum(bonus_awarded_d8),0)
                     *0.00000001::numeric END AS bonuses_awarded,
           count(*) FILTER (WHERE usdt_paid_d6 IS NULL)
               AS usdt_invalid_precision,
           count(*) FILTER (WHERE vip_usdt_paid_d6 IS NULL)
               AS vip_usdt_invalid_precision
      FROM efhc_core.economy_monthly_snapshot
     WHERE state='closed' AND CAST(:include_closed AS boolean)
),
bounds AS (
    SELECT statement_timestamp() AS as_of,
           coalesce(s.through_at, CAST(:period_start AS timestamptz),
               statement_timestamp() -
                 make_interval(hours => CAST(:hours AS integer)))
               AS period_start,
           CASE WHEN s.month_count>0 THEN statement_timestamp()
                ELSE CAST(:period_end AS timestamptz) END AS period_end,
           CAST(:confirmation_time AS boolean) OR s.month_count>0
               AS confirmation_time
      FROM sealed s
),
paid_shop AS (
    SELECT o.id, o.type, o.global_id, o.quantity_efhc, o.extra,
           paid.asset, paid.amount, paid.precision, paid.paid_at
      FROM efhc_core.shop_orders o
      {shop_paid_proof}
      CROSS JOIN bounds b
     WHERE o.status NOT IN ('SELECTED','SELECTION_CANCELED')
       AND paid.paid_at <= b.as_of
       AND (
         (NOT b.confirmation_time
          AND (b.period_start IS NULL OR paid.paid_at >= b.period_start))
         OR (b.confirmation_time AND (
             (o.type='EFHC' AND EXISTS (
                 SELECT 1 FROM efhc_core.efhc_transfers_log period_credit
                 WHERE period_credit.idempotency_key=
                     concat('intent:',o.extra->>'intent_id',chr(58),'shop_credit')
                   AND period_credit.created_at >= b.period_start
                   AND period_credit.created_at < b.period_end
             ))
             OR (o.type='NFT' AND
                 CASE WHEN paid.asset='EFHC' THEN paid.paid_at
                      ELSE o.paid_at END >= b.period_start
                 AND CASE WHEN paid.asset='EFHC' THEN paid.paid_at
                          ELSE o.paid_at END < b.period_end)
         ))
       )
),
package_receipts AS (
    SELECT o.asset, o.amount, o.precision,
           e.amount AS received, e.id AS credit_id
      FROM paid_shop o
      JOIN efhc_core.efhc_transfers_log e
        ON e.idempotency_key = concat('intent:', o.extra->>'intent_id',
                                      chr(58), 'shop_credit')
       AND e.global_id=o.global_id AND e.system_entity IS NULL
       AND e.direction='credit' AND e.balance_type='main'
       AND e.reason='shop_external_efhc_confirm'
       AND e.amount=o.quantity_efhc
      CROSS JOIN bounds b
     WHERE o.type='EFHC' AND o.asset IN ('TON','USDT')
       AND e.amount>0 AND e.created_at <= b.as_of
       AND (NOT b.confirmation_time OR
            (e.created_at >= b.period_start AND e.created_at < b.period_end))
),
-- The old deposit intent has independent purpose/hash ownership. Its
-- exact native transport evidence is validated as for Shop; D8-only
-- native GRAM history is separated rather than padded to fake D9.
deposit_receipts AS (
    SELECT i.asset,
           CASE WHEN m.exact_payload IS NOT NULL
                THEN n.payload_atomic * scale.unit
                WHEN n.inbox_atomic IS NOT NULL
                THEN n.inbox_atomic * scale.unit
                ELSE i.amount_asset_d8 END AS amount,
           CASE WHEN m.exact_payload IS NOT NULL
                     OR n.inbox_atomic IS NOT NULL
                THEN scale.decimals ELSE 8 END AS precision,
           e.amount AS received, e.id AS credit_id
      FROM efhc_core.payment_intents i
      JOIN efhc_core.tx_hash_locks l
        ON l.tx_hash=i.external_tx_hash AND l.intent_id=i.id
       AND l.global_id=i.global_id AND l.purpose='deposit_efhc'
       AND l.order_id IS NULL
      JOIN efhc_core.efhc_transfers_log e
        ON e.idempotency_key=concat('intent:', i.id, chr(58), 'confirm:',
                                    i.external_tx_hash)
       AND e.global_id=i.global_id AND e.system_entity IS NULL
       AND e.direction='credit' AND e.balance_type='main'
       AND e.reason='deposit_efhc_confirm'
       AND e.amount=i.efhc_amount_d8 AND e.amount>0
      LEFT JOIN efhc_core.ton_inbox_logs t ON t.tx_hash=l.tx_hash
      CROSS JOIN LATERAL (
          SELECT CASE i.asset WHEN 'TON' THEN 9 ELSE 6 END AS decimals,
                 CASE i.asset WHEN 'TON' THEN 0.000000001::numeric
                              ELSE 0.000001::numeric END AS unit
      ) scale
      CROSS JOIN LATERAL (
          SELECT regexp_match(
              i.payload,
              '^EFHC2:deposit_efhc:([0-9]{1,20}):' ||
              '(G[0-9]{10}|[0-9]{1,20}):(TON|USDT):([0-9]{1,38})$'
          ) AS exact_payload,
          regexp_match(
              i.payload,
              '^EFHC:deposit_efhc:([0-9]{1,20}):' ||
              '(G[0-9]{10}|[0-9]{1,20})$'
          ) AS legacy_payload,
          coalesce(t.meta, '{}'::jsonb) AS meta
      ) m
      CROSS JOIN LATERAL (
          SELECT (m.exact_payload)[4]::numeric AS payload_atomic,
                 CASE WHEN m.meta->>'transport_version'='2'
                   AND m.meta->>'financial_asset'=i.asset
                   AND m.meta->>'token_decimals'=scale.decimals::text
                   AND ((i.asset='TON' AND m.meta->>'asset'='TON'
                         AND m.meta->>'native_amount_atomic'=
                             m.meta->>'amount_atomic')
                        OR (i.asset='USDT' AND m.meta->>'asset'='JETTON'))
                   AND m.meta->>'amount_atomic' ~ '^[0-9]{1,38}$'
                 THEN (m.meta->>'amount_atomic')::numeric
                 END AS inbox_atomic
      ) n
      CROSS JOIN bounds b
     WHERE i.purpose='deposit_efhc' AND i.status='CONFIRMED'
       AND i.asset IN ('TON','USDT')
       AND l.trusted_operation_at <= b.as_of
       AND e.created_at <= b.as_of
       AND ((NOT b.confirmation_time AND
             (b.period_start IS NULL OR l.trusted_operation_at >= b.period_start))
            OR (b.confirmation_time AND e.created_at >= b.period_start
                AND e.created_at < b.period_end))
       AND (
         (
           (m.exact_payload)[1]=i.id::text
           AND ((m.exact_payload)[2]='G'||lpad(i.global_id::text,10,'0')
                OR (m.exact_payload)[2]=i.tg_id::text)
           AND (m.exact_payload)[3]=i.asset AND n.payload_atomic > 0
           AND (t.tx_hash IS NULL OR n.inbox_atomic=n.payload_atomic)
         ) OR (
           (m.legacy_payload)[1]=i.id::text
           AND ((m.legacy_payload)[2]='G'||lpad(i.global_id::text,10,'0')
                OR (m.legacy_payload)[2]=i.tg_id::text)
           AND i.amount_asset_d8 > 0
           AND ((n.inbox_atomic > 0 AND
                 trunc(n.inbox_atomic*scale.unit,8)=i.amount_asset_d8)
                OR (n.inbox_atomic IS NULL AND
                    coalesce(m.meta->>'transport_version','1') <> '2'))
         )
       )
),
direct_receipts AS (
    SELECT 'EFHC'::text AS asset, e.amount, 8 AS precision,
           e.amount AS received, e.id AS credit_id
      FROM efhc_core.tx_hash_locks l
      JOIN efhc_core.ton_inbox_logs t
        ON t.tx_hash=l.tx_hash AND t.resolved_global_id=l.global_id
      JOIN efhc_core.efhc_transfers_log e
        ON e.global_id=l.global_id AND e.system_entity IS NULL
       AND e.direction='credit' AND e.balance_type='main'
       AND (
          (l.purpose='watcher_efhc_jetton_nomemo'
           AND e.reason='efhc_jetton_nomemo_wallet_bound'
           AND e.idempotency_key=concat('jetton:efhc:nomemo:', l.tx_hash))
          OR
          (l.purpose='watcher_efhc_jetton_direct'
           AND e.reason='efhc_external_deposit'
           AND e.idempotency_key=concat('jetton:efhc:direct:', l.tx_hash))
          OR
          (l.purpose='admin_efhc_deposit'
           AND e.reason='efhc_external_deposit'
           AND e.idempotency_key=concat('deposit:efhc:', CASE
               WHEN length(concat('deposit:efhc:', l.tx_hash)) <= 128
               THEN l.tx_hash ELSE encode(sha256(convert_to(l.tx_hash,'UTF8')),
                                          'hex') END))
       )
      CROSS JOIN bounds b
     WHERE l.intent_id IS NULL AND l.order_id IS NULL
       AND t.status='credited'
       AND t.meta->>'deposit_purpose'='direct_efhc_jetton_deposit'
       AND t.meta->>'financial_asset'='EFHC'
       AND t.meta->>'asset'='JETTON'
       AND e.amount > 0
       AND e.amount=CASE
           WHEN t.meta->>'amount_atomic' ~ '^[0-9]{1,38}$'
                AND t.meta->>'token_decimals' ~ '^([0-9]|1[0-8])$'
           THEN (t.meta->>'amount_atomic')::numeric /
                power(10::numeric,(t.meta->>'token_decimals')::int)
           END
       AND e.amount=CASE WHEN t.meta->>'credited_efhc' ~
                              '^[0-9]{1,30}([.][0-9]{1,8})?$'
                         THEN (t.meta->>'credited_efhc')::numeric END
       AND e.created_at <= b.as_of
       AND l.trusted_operation_at <= b.as_of
       AND ((NOT b.confirmation_time AND
             (b.period_start IS NULL OR l.trusted_operation_at >= b.period_start))
            OR (b.confirmation_time AND e.created_at >= b.period_start
                AND e.created_at < b.period_end))
),
receipts AS (
    SELECT * FROM package_receipts
    UNION ALL SELECT * FROM deposit_receipts
    UNION ALL SELECT * FROM direct_receipts
),
receipt_totals AS (
    SELECT coalesce(sum(amount) FILTER (WHERE asset='TON' AND precision=9),0)
               AS gram_paid,
           coalesce(sum(amount) FILTER (WHERE asset='TON' AND precision=8),0)
               AS gram_legacy,
           coalesce(sum(amount) FILTER (WHERE asset='USDT'),0) AS usdt_paid,
           count(*) FILTER (WHERE asset='USDT' AND amount<>trunc(amount,6))
               AS usdt_invalid_precision,
           coalesce(sum(amount) FILTER (WHERE asset='EFHC'),0) AS efhc_paid,
           coalesce(sum(received) FILTER (WHERE asset='TON'),0) AS gram_received,
           coalesce(sum(received) FILTER (WHERE asset='USDT'),0) AS usdt_received,
           coalesce(sum(received) FILTER (WHERE asset='EFHC'),0) AS efhc_received,
           coalesce(sum(received),0) AS receipts_total
      FROM receipts
),
vip_totals AS (
    SELECT coalesce(sum(amount) FILTER (WHERE asset='TON' AND precision=9),0)
               AS vip_gram,
           coalesce(sum(amount) FILTER (WHERE asset='TON' AND precision=8),0)
               AS vip_gram_legacy,
           coalesce(sum(amount) FILTER (WHERE asset='USDT'),0) AS vip_usdt,
           count(*) FILTER (WHERE asset='USDT' AND amount<>trunc(amount,6))
               AS vip_usdt_invalid_precision,
           coalesce(sum(amount) FILTER (WHERE asset='EFHC'),0) AS vip_efhc
      FROM paid_shop WHERE type='NFT'
),
withdrawal_totals AS (
    SELECT
      coalesce(sum(w.amount) FILTER (
        WHERE w.status='PAID' AND w.processed_at IS NOT NULL
          AND w.processed_at <= b.as_of
          AND (b.period_start IS NULL OR w.processed_at >= b.period_start)
          AND (b.period_end IS NULL OR w.processed_at < b.period_end)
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
                           '; tx_hash='||w.tx_hash))
          )
      ),0) AS paid_efhc,
      coalesce(sum(w.amount) FILTER (
        WHERE w.status='PENDING' AND w.hold_done AND NOT w.refund_done
          AND w.created_at <= b.as_of
          AND EXISTS (
            SELECT 1 FROM efhc_core.efhc_transfers_log e
             WHERE e.idempotency_key=concat(w.idempotency_key,chr(58),'hold')
               AND e.global_id=w.global_id AND e.system_entity IS NULL
               AND e.direction='debit' AND e.balance_type='main'
               AND e.reason='withdraw_hold' AND e.amount=w.amount
               AND e.created_at <= b.as_of
               AND (CASE WHEN pg_input_is_valid(e.meta,'jsonb')
                         THEN e.meta::jsonb ELSE '{}'::jsonb END)
                         ->>'withdraw_request_id'=w.id::text
          )
      ),0) AS pending_held_efhc
      FROM efhc_core.withdraw_requests w CROSS JOIN bounds b
),
ledger_totals AS (
    SELECT coalesce(sum(e.amount) FILTER (
        WHERE e.balance_type='main' AND e.reason IN
              ('exchange_kwh_to_efhc','panel_spend_kwh_conversion')
    ),0) AS generation_credited,
    coalesce(sum(e.amount) FILTER (
        WHERE e.balance_type='bonus'
          AND (e.reason LIKE 'task_bonus:%'
               OR e.reason IN ('referral_active_unit','referral_level_bonus')
               OR e.reason LIKE 'admin_manual_%' OR e.reason LIKE 'ADMIN_%'
               OR (CASE WHEN pg_input_is_valid(e.meta,'jsonb')
                        THEN e.meta::jsonb ELSE '{}'::jsonb END)
                        ->>'source'='admin_manual_bank_transfer')
    ),0) AS bonuses_awarded
    FROM efhc_core.efhc_transfers_log e CROSS JOIN bounds b
    WHERE e.global_id IS NOT NULL AND e.system_entity IS NULL
      AND e.direction='credit' AND e.created_at <= b.as_of
      AND (b.period_start IS NULL OR e.created_at >= b.period_start)
      AND (b.period_end IS NULL OR e.created_at < b.period_end)
),
bank_statement AS (
    SELECT
      (SELECT balance FROM efhc_core.bank_balance
        WHERE key='EFHC_MAIN') AS closing_efhc,
      coalesce(sum(e.amount) FILTER (
        WHERE e.direction='credit'
      ),0) AS bank_credit_efhc,
      coalesce(sum(e.amount) FILTER (
        WHERE e.direction='debit'
      ),0) AS bank_debit_efhc
      FROM efhc_core.efhc_transfers_log e CROSS JOIN bounds b
     WHERE NOT CAST(:confirmation_time AS boolean)
       AND e.system_entity='BANK_EFHC' AND e.global_id IS NULL
       AND e.created_at <= b.as_of
       AND (CAST(:hours AS integer) IS NULL OR e.created_at >=
           b.as_of - make_interval(hours => CAST(:hours AS integer)))
),
monthly_proof_gaps AS (
    SELECT
      (SELECT count(*) FROM efhc_core.efhc_transfers_log e
        WHERE b.confirmation_time AND e.created_at >= b.period_start
          AND e.created_at < b.period_end AND e.global_id IS NOT NULL
          AND e.system_entity IS NULL AND e.direction='credit'
          AND e.balance_type='main' AND e.amount>0
          AND e.reason IN ('shop_external_efhc_confirm',
              'deposit_efhc_confirm','efhc_external_deposit',
              'efhc_jetton_nomemo_wallet_bound')
          AND NOT EXISTS (SELECT 1 FROM receipts r WHERE r.credit_id=e.id))
      + (SELECT count(*) FROM efhc_core.shop_orders o
           WHERE b.confirmation_time AND o.type='NFT'
             AND o.extra->>'payment_method' IN ('TON','USDT')
             AND o.status IN ('PAID_PENDING_MANUAL','APPROVED','REJECTED')
             AND o.paid_at >= b.period_start AND o.paid_at < b.period_end
             AND NOT EXISTS (SELECT 1 FROM paid_shop p WHERE p.id=o.id))
          AS missing_proof_count,
      (SELECT count(*) FROM efhc_core.shop_orders o
        WHERE b.confirmation_time AND o.type='NFT'
          AND o.extra->>'payment_method' IN ('TON','USDT')
          AND o.status IN ('PAID_PENDING_MANUAL','APPROVED','REJECTED')
          AND o.paid_at IS NULL) AS unassigned_confirmation_count
      FROM bounds b
)
SELECT b.as_of, b.period_start,
       z.through_at AS history_archived_through,
       r.gram_paid+z.gram_paid AS gram_paid,
       r.gram_legacy+z.gram_legacy AS gram_legacy,
       r.usdt_paid+z.usdt_paid AS usdt_paid,
       r.efhc_paid+z.efhc_paid AS efhc_paid,
       r.gram_received+z.gram_received AS gram_received,
       r.usdt_received+z.usdt_received AS usdt_received,
       r.efhc_received+z.efhc_received AS efhc_received,
       r.receipts_total+z.receipts_total AS receipts_total,
       v.vip_gram+z.vip_gram AS vip_gram,
       v.vip_gram_legacy+z.vip_gram_legacy AS vip_gram_legacy,
       v.vip_usdt+z.vip_usdt AS vip_usdt,
       v.vip_efhc+z.vip_efhc AS vip_efhc,
       w.paid_efhc+z.paid_efhc AS paid_efhc,
       l.generation_credited+z.generation_credited
           AS generation_credited,
       l.bonuses_awarded+z.bonuses_awarded AS bonuses_awarded,
       r.usdt_invalid_precision+z.usdt_invalid_precision
           AS usdt_invalid_precision,
       v.vip_usdt_invalid_precision+z.vip_usdt_invalid_precision
           AS vip_usdt_invalid_precision,
       w.pending_held_efhc, g.*,
       s.updated_at AS snapshot_as_of, s.reserve_efhc_d8,
       s.users_main_efhc_d8, s.users_bonus_efhc_d8,
       s.circulation_efhc_d8, s.generated_kwh_d8, s.pending_kwh_d8,
       s.actual_mass_efhc_d8, s.panel_spent_efhc_d8,
       s.converted_kwh_d8, s.new_obligations_efhcm_d8,
       s.fixed_obligations_efhcm_d8, s.integrity_delta_efhc_d8,
       a.closing_efhc, a.bank_credit_efhc, a.bank_debit_efhc
  FROM bounds b
 CROSS JOIN sealed z
 CROSS JOIN receipt_totals r
 CROSS JOIN vip_totals v
 CROSS JOIN withdrawal_totals w
 CROSS JOIN ledger_totals l
 CROSS JOIN monthly_proof_gaps g
 CROSS JOIN bank_statement a
 LEFT JOIN efhc_core.bank_metrics_snapshot s ON s.id=1
"""
    .replace("{shop_paid_proof}", _ADMIN_PAID_PROOF)
)


async def read_economy_source(
    db: AsyncSession, *, hours: int | None
) -> Mapping[str, Any]:
    await db.execute(text("SET LOCAL statement_timeout = '3000ms'"))
    return (await db.execute(
        _SQL, {"hours": hours, "period_start": None,
               "period_end": None, "confirmation_time": False,
               "include_closed": hours is None}
    )).mappings().one()


async def read_monthly_economy_source(
    db: AsyncSession, *, period_start: datetime, period_end: datetime
) -> Mapping[str, Any]:
    """Closed UTC interval, actual settlement/credit, same proof authority."""
    await db.execute(text("SET LOCAL statement_timeout = '3000ms'"))
    return (await db.execute(
        _SQL,
        {"hours": None, "period_start": period_start,
         "period_end": period_end, "confirmation_time": True,
         "include_closed": False},
    )).mappings().one()

# Retained, single-sided Bank ledger only; closing is reconstructed by
# reverse entries after the boundary from the current balance.
# Retention may remove records beyond the execution window.
async def read_period_bank_statement(
    db: AsyncSession, *, period_start: datetime, period_end: datetime,
    retained_since: datetime,
) -> Mapping[str, Any] | None:
    row = (await db.execute(text("""
        WITH source AS (
            SELECT balance, created_at
              FROM efhc_core.bank_balance WHERE key='EFHC_MAIN'
               AND created_at < :period_end
               AND greatest(created_at, :period_start)
                   >= :retained_since
               AND :period_start < :period_end
        )
        SELECT s.balance AS current_balance,
               coalesce(sum(e.amount) FILTER (
                 WHERE e.direction='credit'
                   AND e.created_at < :period_end),0) AS credit,
               coalesce(sum(e.amount) FILTER (
                 WHERE e.direction='debit'
                   AND e.created_at < :period_end),0) AS debit,
               coalesce(sum(e.amount) FILTER (
                 WHERE e.direction='credit'
                   AND e.created_at >= :period_end),0) AS later_credit,
               coalesce(sum(e.amount) FILTER (
                 WHERE e.direction='debit'
                   AND e.created_at >= :period_end),0) AS later_debit
          FROM source s LEFT JOIN efhc_core.efhc_transfers_log e
            ON e.system_entity='BANK_EFHC' AND e.global_id IS NULL
           AND e.created_at >= greatest(s.created_at, :period_start)
           AND e.created_at <= statement_timestamp()
         GROUP BY s.balance
    """), {"period_start": period_start, "period_end": period_end,
           "retained_since": retained_since})).mappings().one_or_none()
    return row

async def read_retained_stock_components(
    db: AsyncSession, *, observed_at: datetime,
    retained_since: datetime,
) -> Mapping[str, Any] | None:
    # A historical sample lacks these ledger-based components. Only
    # reconstruct them if the bank's entire lifetime is still retained.
    row = await db.execute(text("""
        WITH source AS (
            SELECT created_at FROM efhc_core.bank_balance
             WHERE key='EFHC_MAIN' AND created_at >= :retained_since
               AND created_at <= :observed_at
        )
        SELECT coalesce(sum(e.amount) FILTER (
            WHERE e.reason IN ('panel_purchase','panel_activation',
                'panel_reactivation','panel_protective_reversal')
              AND e.direction='debit' AND e.global_id IS NOT NULL
              AND e.system_entity IS NULL),0) AS panel_spent,
            coalesce(sum(e.amount) FILTER (
                WHERE e.system_entity='BANK_EFHC'
                  AND e.reason='admin_bank_mint'),0) AS minted,
            coalesce(sum(e.amount) FILTER (
                WHERE e.system_entity='BANK_EFHC'
                  AND e.reason='admin_bank_burn'),0) AS burned
          FROM source s LEFT JOIN efhc_core.efhc_transfers_log e
            ON e.created_at >= s.created_at
           AND e.created_at <= :observed_at
           AND e.reason IN ('panel_purchase','panel_activation',
                 'panel_reactivation','panel_protective_reversal',
                 'admin_bank_mint','admin_bank_burn')
         GROUP BY s.created_at
    """), {"observed_at": observed_at,
           "retained_since": retained_since})
    return row.mappings().one_or_none()
