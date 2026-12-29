from __future__ import annotations

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession


async def fetch_profile_history_rows(
    db: AsyncSession, *, global_id: int, include_panel_purchases: bool,
    category: str, cursor_ts, cursor_rank, cursor_id, limit: int,
):
    query = text(
        
            '\n        WITH panel_legs AS (\n            SELECT l.id, '
            'l.amount, l.idempotency_key, l.created_at,\n              '
            "     m.j->>'idempotency_key' AS purchase_key, "
            'p.public_id\n            FROM '
            'efhc_core.efhc_transfers_log l\n            CROSS JOIN '
            'LATERAL (\n               SELECT CASE WHEN '
            "pg_input_is_valid(l.meta, 'jsonb')\n                      "
            '     THEN CAST(l.meta AS jsonb) END AS j\n            ) '
            'm\n            JOIN efhc_core.panels p ON p.global_id = '
            'l.global_id\n                AND p.id = CASE WHEN '
            "(m.j->'panels_created_ids'->>0) ~ '^[1-9][0-9]{0,17}$'\n  "
            "                   THEN CAST(m.j->'panels_created_ids'->>0"
            ' AS bigint) END\n                AND p.public_id = '
            "m.j->'panels_public_ids'->>0\n            WHERE "
            ':include_panel_purchases\n              AND l.global_id = '
            ':global_id\n              AND l.reason = '
            "'panel_activation' AND l.direction = 'debit'\n            "
            "  AND m.j->>'qty' = '1'\n              AND "
            "m.j->'panels_created_ids' = jsonb_build_array(p.id)\n     "
            "         AND m.j->'panels_public_ids' = "
            'jsonb_build_array(p.public_id)\n              AND '
            "m.j->>'global_id' = CAST(l.global_id AS text)\n           "
            '   AND (\n                  l.idempotency_key = '
            "(m.j->>'idempotency_key') || ':' || l.balance_type\n      "
            '            OR (\n                      l.balance_type = '
            "'main'\n                      AND l.idempotency_key = "
            "(m.j->>'idempotency_key') || ':converted:main'\n          "
            '        )\n              )\n              AND p.public_id '
            "~ '^PNL-[0-9]{8}$' AND p.public_id <> 'PNL-00000000'\n    "
            '    ), panel_purchases AS (\n            SELECT max(id) '
            'AS row_id, array_agg(id) AS source_ids,\n                 '
            '  sum(amount) AS total, min(public_id) AS public_id, '
            'count(*) AS leg_count\n            FROM panel_legs GROUP '
            'BY purchase_key\n            HAVING sum(amount) = 100 AND '
            'count(*) = count(DISTINCT idempotency_key)\n              '
            '   AND count(DISTINCT public_id) = 1 AND min(created_at) '
            '= max(created_at)\n        ), panel_purchase_members AS '
            '(\n            SELECT pp.*, unnest(pp.source_ids) AS '
            'member_id FROM panel_purchases pp\n        ), '
            'journal_export_legs AS (\n            SELECT t.id, '
            't.amount, t.idempotency_key, t.created_at,\n              '
            "     m.j->>'journal_export_claim' AS export_key\n         "
            '   FROM efhc_core.efhc_transfers_log t\n            CROSS '
            'JOIN LATERAL (\n               SELECT CASE WHEN '
            "pg_input_is_valid(t.meta, 'jsonb')\n                      "
            '     THEN CAST(t.meta AS jsonb) END AS j\n            ) '
            'm\n            WHERE t.global_id = :global_id\n           '
            "   AND t.reason = 'journal_export_hold' AND t.direction = "
            "'debit'\n              AND m.j->>'journal_export_state' = "
            "'settled'\n              AND m.j->>'journal_export_claim' "
            "~ '^[a-f0-9]{64}$'\n        ), journal_export_paid AS (\n "
            '           SELECT max(id) AS row_id, array_agg(id) AS '
            'source_ids,\n                   sum(amount) AS total, '
            'count(*) AS leg_count\n            FROM '
            'journal_export_legs GROUP BY export_key\n            '
            'HAVING sum(amount) = 1\n               AND count(*) = '
            'count(DISTINCT idempotency_key)\n        ), '
            'journal_export_members AS (\n            SELECT jp.*, '
            'unnest(jp.source_ids) AS member_id FROM '
            'journal_export_paid jp\n        ), unified AS (\n         '
            '   SELECT\n                t.id AS source_id,\n           '
            '     50::integer AS source_rank,\n                '
            "'ledger'::text AS source,\n                CASE\n         "
            "           WHEN t.reason IN ('exchange_kwh_to_efhc', "
            "'panel_spend_kwh_conversion')\n                    THEN "
            "'exchange'\n                    ELSE 'balance_transfer'\n "
            '               END::text AS kind,\n                '
            't.created_at AS occurred_at,\n                NULL::text '
            'AS status,\n                t.direction::text AS '
            'direction,\n                CASE WHEN pp.leg_count > 1 OR '
            'jp.leg_count > 1 THEN NULL ELSE t.balance_type END::text '
            'AS balance_type,\n                '
            'coalesce(jp.total,pp.total,t.amount)::text AS '
            'amount_efhc,\n                NULL::text AS '
            'amount_asset,\n                CASE\n                    '
            "WHEN pp.leg_count > 1 OR jp.leg_count > 1 THEN 'EFHC'\n   "
            "                 WHEN t.balance_type = 'bonus' THEN "
            "'EFHCb'\n                    ELSE 'EFHCm'\n               "
            ' END::text AS asset,\n                CASE WHEN jp.row_id '
            "IS NOT NULL THEN 'journal_export' ELSE t.reason END::text "
            'AS reason,\n                NULL::text AS '
            'recipient_address,\n                t.created_at AS '
            'executed_at,\n                pp.public_id AS '
            'panel_public_id\n            FROM '
            'efhc_core.efhc_transfers_log t\n            LEFT JOIN '
            'panel_purchase_members pp ON pp.member_id=t.id\n          '
            '  LEFT JOIN journal_export_members jp ON '
            'jp.member_id=t.id\n            WHERE t.global_id = '
            ':global_id\n              AND (pp.row_id IS NULL OR '
            'pp.row_id=t.id)\n              AND (t.reason <> '
            "'journal_export_hold' OR jp.row_id = t.id)\n              "
            'AND t.reason NOT IN (\n                  '
            "'withdraw_hold',\n                  'withdraw_refund',\n  "
            "                'withdraw_reject_refund',\n               "
            "   'journal_export_refund'\n              )\n\n           "
            ' UNION ALL\n\n            SELECT\n                w.id,\n '
            '               40::integer,\n                '
            "'withdraw_request'::text,\n                "
            "'withdraw_request'::text,\n                w.created_at,\n"
            '                w.status::text,\n                '
            "NULL::text,\n                'main'::text,\n              "
            '  w.amount::text,\n                NULL::text,\n          '
            "      'EFHCm'::text,\n                "
            "'withdraw_request'::text,\n                "
            'w.external_address::text,\n                CASE WHEN '
            "w.status = 'PAID' THEN w.processed_at\n                   "
            '  ELSE NULL END AS executed_at,\n                '
            'NULL::text AS panel_public_id\n            FROM '
            'efhc_core.withdraw_requests w\n            WHERE '
            "w.global_id = :global_id AND w.status <> 'CANCELED'\n\n   "
            '     ), categorized AS (\n            SELECT unified.*,\n '
            '               CASE\n                    WHEN kind = '
            "'exchange' OR POSITION('exchange' IN "
            "LOWER(COALESCE(reason, ''))) > 0 THEN 'exchange'\n        "
            "            WHEN source = 'withdraw_request' OR "
            "POSITION('withdraw' IN LOWER(COALESCE(reason, ''))) > 0 "
            "THEN 'withdraw'\n                    WHEN "
            "POSITION('panel' IN LOWER(COALESCE(reason, ''))) > 0 THEN "
            "'panels'\n                    WHEN reason = "
            "'journal_export' THEN 'other'\n                    WHEN "
            "balance_type = 'bonus'\n                         OR "
            "POSITION('bonus' IN LOWER(COALESCE(reason, ''))) > 0\n    "
            "                     OR POSITION('referral' IN "
            "LOWER(COALESCE(reason, ''))) > 0\n                        "
            " OR POSITION('task' IN LOWER(COALESCE(reason, ''))) > 0\n "
            "                        OR POSITION('ad_' IN "
            "LOWER(COALESCE(reason, ''))) > 0 THEN 'bonuses'\n         "
            "           WHEN source IN ('shop_order', "
            "'payment_intent')\n                         OR "
            "POSITION('shop' IN LOWER(COALESCE(reason, ''))) > 0\n     "
            "                    OR POSITION('payment' IN "
            "LOWER(COALESCE(reason, ''))) > 0\n                        "
            " OR POSITION('deposit' IN LOWER(COALESCE(reason, ''))) > "
            "0\n                         OR POSITION('purchase' IN "
            "LOWER(COALESCE(reason, ''))) > 0 THEN 'purchases'\n       "
            "             ELSE 'other'\n                END AS "
            'category\n            FROM unified\n        )\n        '
            'SELECT\n            source_id,\n            source_rank,\n'
            '            source,\n            kind,\n            '
            'occurred_at,\n            status,\n            '
            'direction,\n            balance_type,\n            '
            'amount_efhc,\n            amount_asset,\n            '
            'asset,\n            reason,\n            '
            'recipient_address,\n            executed_at,\n            '
            'panel_public_id\n        FROM categorized\n        WHERE '
            "(\n            :category = 'all'\n            OR "
            '(category = :category\n                AND (:category <> '
            "'withdraw' OR source = 'withdraw_request'))\n        )\n  "
            '        AND (\n            CAST(:cursor_ts AS '
            'timestamptz) IS NULL\n            OR occurred_at < '
            'CAST(:cursor_ts AS timestamptz)\n            OR (\n       '
            '         occurred_at = CAST(:cursor_ts AS timestamptz)\n  '
            '              AND source_rank < CAST(:cursor_rank AS '
            'integer)\n            )\n            OR (\n               '
            ' occurred_at = CAST(:cursor_ts AS timestamptz)\n          '
            '      AND source_rank = CAST(:cursor_rank AS integer)\n   '
            '             AND source_id < CAST(:cursor_id AS bigint)\n '
            '           )\n        )\n        ORDER BY occurred_at '
            'DESC, source_rank DESC, source_id DESC\n        LIMIT '
            ':limit_plus_one\n        '
        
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
