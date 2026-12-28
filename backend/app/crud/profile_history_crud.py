from __future__ import annotations

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

async def fetch_profile_history_rows(
    db: AsyncSession, *, global_id: int, include_panel_purchases: bool,
    category: str, cursor_ts, cursor_rank, cursor_id, limit: int,
):
    query = text(
        """
        WITH panel_legs AS (
            SELECT l.id, l.amount, l.idempotency_key, l.created_at,
                   m.j->>'idempotency_key' AS purchase_key, p.public_id
            FROM efhc_core.efhc_transfers_log l
            CROSS JOIN LATERAL (
               SELECT CASE WHEN pg_input_is_valid(l.meta, 'jsonb')
                           THEN CAST(l.meta AS jsonb) END AS j
            ) m
            JOIN efhc_core.panels p ON p.global_id = l.global_id
                AND p.id = CASE WHEN (m.j->'panels_created_ids'->>0) ~ '^[1-9][0-9]{0,17}$'
                     THEN CAST(m.j->'panels_created_ids'->>0 AS bigint) END
                AND p.public_id = m.j->'panels_public_ids'->>0
            WHERE :include_panel_purchases
              AND l.global_id = :global_id
              AND l.reason = 'panel_activation' AND l.direction = 'debit'
              AND m.j->>'qty' = '1'
              AND m.j->'panels_created_ids' = jsonb_build_array(p.id)
              AND m.j->'panels_public_ids' = jsonb_build_array(p.public_id)
              AND m.j->>'global_id' = CAST(l.global_id AS text)
              AND (
                  l.idempotency_key = (m.j->>'idempotency_key') || ':' || l.balance_type
                  OR (
                      l.balance_type = 'main'
                      AND l.idempotency_key = (m.j->>'idempotency_key') || ':converted:main'
                  )
              )
              AND p.public_id ~ '^PNL-[0-9]{8}$' AND p.public_id <> 'PNL-00000000'
        ), panel_purchases AS (
            SELECT max(id) AS row_id, array_agg(id) AS source_ids,
                   sum(amount) AS total, min(public_id) AS public_id, count(*) AS leg_count
            FROM panel_legs GROUP BY purchase_key
            HAVING sum(amount) = 100 AND count(*) = count(DISTINCT idempotency_key)
                 AND count(DISTINCT public_id) = 1 AND min(created_at) = max(created_at)
        ), panel_purchase_members AS (
            SELECT pp.*, unnest(pp.source_ids) AS member_id FROM panel_purchases pp
        ), journal_export_legs AS (
            SELECT t.id, t.amount, t.idempotency_key, t.created_at,
                   m.j->>'journal_export_claim' AS export_key
            FROM efhc_core.efhc_transfers_log t
            CROSS JOIN LATERAL (
               SELECT CASE WHEN pg_input_is_valid(t.meta, 'jsonb')
                           THEN CAST(t.meta AS jsonb) END AS j
            ) m
            WHERE t.global_id = :global_id
              AND t.reason = 'journal_export_hold' AND t.direction = 'debit'
              AND m.j->>'journal_export_state' = 'settled'
              AND m.j->>'journal_export_claim' ~ '^[a-f0-9]{64}
            SELECT
                t.id AS source_id,
                50::integer AS source_rank,
                'ledger'::text AS source,
                CASE
                    WHEN t.reason IN ('exchange_kwh_to_efhc', 'panel_spend_kwh_conversion')
                    THEN 'exchange'
                    ELSE 'balance_transfer'
                END::text AS kind,
                t.created_at AS occurred_at,
                NULL::text AS status,
                t.direction::text AS direction,
                CASE WHEN pp.leg_count > 1 OR jp.leg_count > 1 THEN NULL ELSE t.balance_type END::text AS balance_type,
                coalesce(jp.total,pp.total,t.amount)::text AS amount_efhc,
                NULL::text AS amount_asset,
                CASE
                    WHEN pp.leg_count > 1 OR jp.leg_count > 1 THEN 'EFHC'
                    WHEN t.balance_type = 'bonus' THEN 'EFHCb'
                    ELSE 'EFHCm'
                END::text AS asset,
                CASE WHEN jp.row_id IS NOT NULL THEN 'journal_export' ELSE t.reason END::text AS reason,
                NULL::text AS recipient_address,
                t.created_at AS executed_at,
                pp.public_id AS panel_public_id
            FROM efhc_core.efhc_transfers_log t
            LEFT JOIN panel_purchase_members pp ON pp.member_id=t.id
            LEFT JOIN journal_export_members jp ON jp.member_id=t.id
            WHERE t.global_id = :global_id
              AND (pp.row_id IS NULL OR pp.row_id=t.id)
              AND (t.reason <> 'journal_export_hold' OR jp.row_id = t.id)
              AND t.reason NOT IN (
                  'withdraw_hold',
                  'withdraw_refund',
                  'withdraw_reject_refund',
                  'journal_export_refund'
              )

            UNION ALL

            SELECT
                w.id,
                40::integer,
                'withdraw_request'::text,
                'withdraw_request'::text,
                w.created_at,
                w.status::text,
                NULL::text,
                'main'::text,
                w.amount::text,
                NULL::text,
                'EFHCm'::text,
                'withdraw_request'::text,
                w.external_address::text,
                CASE WHEN w.status = 'PAID' THEN w.processed_at
                     ELSE NULL END AS executed_at,
                NULL::text AS panel_public_id
            FROM efhc_core.withdraw_requests w
            WHERE w.global_id = :global_id AND w.status <> 'CANCELED'

        ), categorized AS (
            SELECT unified.*,
                CASE
                    WHEN kind = 'exchange' OR POSITION('exchange' IN LOWER(COALESCE(reason, ''))) > 0 THEN 'exchange'
                    WHEN source = 'withdraw_request' OR POSITION('withdraw' IN LOWER(COALESCE(reason, ''))) > 0 THEN 'withdraw'
                    WHEN POSITION('panel' IN LOWER(COALESCE(reason, ''))) > 0 THEN 'panels'
                    WHEN reason = 'journal_export' THEN 'other'
                    WHEN balance_type = 'bonus'
                         OR POSITION('bonus' IN LOWER(COALESCE(reason, ''))) > 0
                         OR POSITION('referral' IN LOWER(COALESCE(reason, ''))) > 0
                         OR POSITION('task' IN LOWER(COALESCE(reason, ''))) > 0
                         OR POSITION('ad_' IN LOWER(COALESCE(reason, ''))) > 0 THEN 'bonuses'
                    WHEN source IN ('shop_order', 'payment_intent')
                         OR POSITION('shop' IN LOWER(COALESCE(reason, ''))) > 0
                         OR POSITION('payment' IN LOWER(COALESCE(reason, ''))) > 0
                         OR POSITION('deposit' IN LOWER(COALESCE(reason, ''))) > 0
                         OR POSITION('purchase' IN LOWER(COALESCE(reason, ''))) > 0 THEN 'purchases'
                    ELSE 'other'
                END AS category
            FROM unified
        )
        SELECT
            source_id,
            source_rank,
            source,
            kind,
            occurred_at,
            status,
            direction,
            balance_type,
            amount_efhc,
            amount_asset,
            asset,
            reason,
            recipient_address,
            executed_at,
            panel_public_id
        FROM categorized
        WHERE (
            :category = 'all'
            OR (category = :category
                AND (:category <> 'withdraw' OR source = 'withdraw_request'))
        )
          AND (
            CAST(:cursor_ts AS timestamptz) IS NULL
            OR occurred_at < CAST(:cursor_ts AS timestamptz)
            OR (
                occurred_at = CAST(:cursor_ts AS timestamptz)
                AND source_rank < CAST(:cursor_rank AS integer)
            )
            OR (
                occurred_at = CAST(:cursor_ts AS timestamptz)
                AND source_rank = CAST(:cursor_rank AS integer)
                AND source_id < CAST(:cursor_id AS bigint)
            )
        )
        ORDER BY occurred_at DESC, source_rank DESC, source_id DESC
        LIMIT :limit_plus_one
        """
    )
    return (
        await db.execute(
            query,
            {
                "global_id": int(global_id),
                "include_panel_purchases": include_panel_purchases,
                "category": category,
                "cursor_ts": cursor_ts,
                "cursor_rank": cursor_rank,
                "cursor_id": cursor_id,
                "limit_plus_one": limit + 1,
            },
        )
    ).all()

        ), journal_export_paid AS (
            SELECT max(id) AS row_id, array_agg(id) AS source_ids,
                   sum(amount) AS total, count(*) AS leg_count
            FROM journal_export_legs GROUP BY export_key
            HAVING sum(amount) = 1
               AND count(*) = count(DISTINCT idempotency_key)
        ), journal_export_members AS (
            SELECT jp.*, unnest(jp.source_ids) AS member_id FROM journal_export_paid jp
        ), unified AS (
            SELECT
                t.id AS source_id,
                50::integer AS source_rank,
                'ledger'::text AS source,
                CASE
                    WHEN t.reason IN ('exchange_kwh_to_efhc', 'panel_spend_kwh_conversion')
                    THEN 'exchange'
                    ELSE 'balance_transfer'
                END::text AS kind,
                t.created_at AS occurred_at,
                NULL::text AS status,
                t.direction::text AS direction,
                CASE WHEN pp.leg_count > 1 THEN NULL ELSE t.balance_type END::text AS balance_type,
                coalesce(pp.total,t.amount)::text AS amount_efhc,
                NULL::text AS amount_asset,
                CASE
                    WHEN pp.leg_count > 1 THEN 'EFHC'
                    WHEN t.balance_type = 'bonus' THEN 'EFHCb'
                    ELSE 'EFHCm'
                END::text AS asset,
                t.reason::text AS reason,
                NULL::text AS recipient_address,
                t.created_at AS executed_at,
                pp.public_id AS panel_public_id
            FROM efhc_core.efhc_transfers_log t
            LEFT JOIN panel_purchase_members pp ON pp.member_id=t.id
            WHERE t.global_id = :global_id
              AND (pp.row_id IS NULL OR pp.row_id=t.id)
              AND t.reason NOT IN (
                  'withdraw_hold',
                  'withdraw_refund',
                  'withdraw_reject_refund'
              )

            UNION ALL

            SELECT
                w.id,
                40::integer,
                'withdraw_request'::text,
                'withdraw_request'::text,
                w.created_at,
                w.status::text,
                NULL::text,
                'main'::text,
                w.amount::text,
                NULL::text,
                'EFHCm'::text,
                'withdraw_request'::text,
                w.external_address::text,
                CASE WHEN w.status = 'PAID' THEN w.processed_at
                     ELSE NULL END AS executed_at,
                NULL::text AS panel_public_id
            FROM efhc_core.withdraw_requests w
            WHERE w.global_id = :global_id AND w.status <> 'CANCELED'

        ), categorized AS (
            SELECT unified.*,
                CASE
                    WHEN kind = 'exchange' OR POSITION('exchange' IN LOWER(COALESCE(reason, ''))) > 0 THEN 'exchange'
                    WHEN source = 'withdraw_request' OR POSITION('withdraw' IN LOWER(COALESCE(reason, ''))) > 0 THEN 'withdraw'
                    WHEN POSITION('panel' IN LOWER(COALESCE(reason, ''))) > 0 THEN 'panels'
                    WHEN balance_type = 'bonus'
                         OR POSITION('bonus' IN LOWER(COALESCE(reason, ''))) > 0
                         OR POSITION('referral' IN LOWER(COALESCE(reason, ''))) > 0
                         OR POSITION('task' IN LOWER(COALESCE(reason, ''))) > 0
                         OR POSITION('ad_' IN LOWER(COALESCE(reason, ''))) > 0 THEN 'bonuses'
                    WHEN source IN ('shop_order', 'payment_intent')
                         OR POSITION('shop' IN LOWER(COALESCE(reason, ''))) > 0
                         OR POSITION('payment' IN LOWER(COALESCE(reason, ''))) > 0
                         OR POSITION('deposit' IN LOWER(COALESCE(reason, ''))) > 0
                         OR POSITION('purchase' IN LOWER(COALESCE(reason, ''))) > 0 THEN 'purchases'
                    ELSE 'other'
                END AS category
            FROM unified
        )
        SELECT
            source_id,
            source_rank,
            source,
            kind,
            occurred_at,
            status,
            direction,
            balance_type,
            amount_efhc,
            amount_asset,
            asset,
            reason,
            recipient_address,
            executed_at,
            panel_public_id
        FROM categorized
        WHERE (
            :category = 'all'
            OR (category = :category
                AND (:category <> 'withdraw' OR source = 'withdraw_request'))
        )
          AND (
            CAST(:cursor_ts AS timestamptz) IS NULL
            OR occurred_at < CAST(:cursor_ts AS timestamptz)
            OR (
                occurred_at = CAST(:cursor_ts AS timestamptz)
                AND source_rank < CAST(:cursor_rank AS integer)
            )
            OR (
                occurred_at = CAST(:cursor_ts AS timestamptz)
                AND source_rank = CAST(:cursor_rank AS integer)
                AND source_id < CAST(:cursor_id AS bigint)
            )
        )
        ORDER BY occurred_at DESC, source_rank DESC, source_id DESC
        LIMIT :limit_plus_one
        """
    )
    return (
        await db.execute(
            query,
            {
                "global_id": int(global_id),
                "include_panel_purchases": include_panel_purchases,
                "category": category,
                "cursor_ts": cursor_ts,
                "cursor_rank": cursor_rank,
                "cursor_id": cursor_id,
                "limit_plus_one": limit + 1,
            },
        )
    ).all()
