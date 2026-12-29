from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from app.core.config_core import get_settings
from app.core.sql_aliases_core import canon_schema
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql.elements import TextClause

_settings = get_settings()
CORE_SCHEMA = canon_schema(
    getattr(_settings, "DB_SCHEMA_CORE", "efhc_core") or "efhc_core"
)
ADMIN_SCHEMA = canon_schema(
    getattr(_settings, "DB_SCHEMA_ADMIN", "efhc_admin") or "efhc_admin"
)


def _trusted_static_sql(query: str) -> TextClause:
    # Вызывающий код передаёт только статический SQL из canon_schema()
    # и локальных констант. Пользовательские значения остаются
    # bind-параметрами.
    return text(query)


async def _set_statement_timeout(db: AsyncSession) -> None:
    await db.execute(text("SET LOCAL statement_timeout = '3000ms'"))


async def _first_mapping(
    db: AsyncSession,
    query: TextClause,
    params: dict[str, Any],
) -> Mapping[str, Any] | None:
    row = (await db.execute(query, params)).mappings().first()
    return dict(row) if row is not None else None


async def _all_mappings(
    db: AsyncSession,
    query: TextClause,
    params: dict[str, Any],
) -> list[Mapping[str, Any]]:
    rows = (await db.execute(query, params)).mappings().all()
    return [dict(row) for row in rows]


async def read_users(
    db: AsyncSession, *, range_hours: int, bucket: str
):
    await _set_statement_timeout(db)
    snapshot_q = _trusted_static_sql(
        "select\n"  # nosec B608
        "  count(*)::numeric as total_users,\n"
        "  count(*) filter (\n"
        "    where created_at >= now() - "
        "make_interval(hours => :hours)\n"
        "  )::numeric as new_in_range,\n"
        "  count(*) filter (\n"
        "    where last_seen_at >= date_trunc('day', now())\n"
        "  )::numeric as active_today,\n"
        "  count(*) filter (\n"
        "    where exists (\n"
        f"      select 1 from {CORE_SCHEMA}.panels p\n"
        "      where p.global_id = users.global_id\n"
        "    )\n"
        "  )::numeric as with_panel,\n"
        "  count(*) filter (\n"
        "    where exists (\n"
        f"      select 1 from {CORE_SCHEMA}.wallet_bindings wb\n"
        "      where wb.global_id = users.global_id\n"
        "        and wb.is_active = true\n"
        "        and wb.proof_verified = true\n"
        "    )\n"
        "  )::numeric as with_wallet\n"
        f"from {CORE_SCHEMA}.users\n"
    )
    trend_q = _trusted_static_sql(
        "select\n"  # nosec B608
        "  date_trunc(:bucket, created_at) as bucket_ts,\n"
        "  count(*)::numeric as value\n"
        f"from {CORE_SCHEMA}.users\n"
        "where created_at >= now() - make_interval(hours => :hours)\n"
        "group by bucket_ts\n"
        "order by bucket_ts asc\n"
    )
    params = {"hours": int(range_hours), "bucket": bucket}
    return await _first_mapping(
        db, snapshot_q, params
    ), await _all_mappings(db, trend_q, params)


async def read_bank(db: AsyncSession, *, range_hours: int, bucket: str):
    await _set_statement_timeout(db)
    snapshot_q = _trusted_static_sql(
        "with bank as (\n"  # nosec B608
        "  select\n"
        "    coalesce(max(balance) filter "
        "(where key = 'EFHC_MAIN'), 0)::numeric\n"
        "      as bank_main_balance\n"
        f"  from {CORE_SCHEMA}.bank_balance\n"
        "), transfers as (\n"
        "  select\n"
        "    coalesce(sum(amount) filter "
        "(where direction = 'credit'), 0)::numeric\n"
        "      as credits_in_range,\n"
        "    coalesce(sum(amount) filter "
        "(where direction = 'debit'), 0)::numeric\n"
        "      as debits_in_range,\n"
        "    count(*) filter (where direction = 'credit')::numeric\n"
        "      as credit_events_in_range,\n"
        "    count(*) filter (where direction = 'debit')::numeric\n"
        "      as debit_events_in_range,\n"
        "    count(*)::numeric as total_events_in_range\n"
        f"  from {CORE_SCHEMA}.efhc_transfers_log\n"
        "  where system_entity = 'BANK_EFHC'\n"
        "    and created_at >= now() - make_interval(hours => :hours)\n"
        ")\n"
        "select\n"
        "  bank.bank_main_balance,\n"
        "  transfers.credits_in_range,\n"
        "  transfers.debits_in_range,\n"
        "  transfers.credit_events_in_range,\n"
        "  transfers.debit_events_in_range,\n"
        "  transfers.total_events_in_range,\n"
        "  (transfers.credits_in_range - transfers.debits_in_range)\n"
        "    ::numeric as net_flow_in_range\n"
        "from bank cross join transfers\n"
    )
    trend_q = _trusted_static_sql(
        "select\n"  # nosec B608
        "  date_trunc(:bucket, created_at) as bucket_ts,\n"
        "  count(*)::numeric as value\n"
        f"from {CORE_SCHEMA}.efhc_transfers_log\n"
        "where system_entity = 'BANK_EFHC'\n"
        "  and created_at >= now() - make_interval(hours => :hours)\n"
        "group by bucket_ts\n"
        "order by bucket_ts asc\n"
    )
    params = {"hours": int(range_hours), "bucket": bucket}
    return await _first_mapping(
        db, snapshot_q, params
    ), await _all_mappings(db, trend_q, params)


async def read_panels(
    db: AsyncSession, *, range_hours: int, bucket: str
):
    await _set_statement_timeout(db)
    snapshot_q = _trusted_static_sql(
        "select\n"  # nosec B608
        "  count(*)::numeric as total_panels,\n"
        "  count(*) filter (where is_active)::numeric\n"
        "    as active_panels,\n"
        "  count(*) filter (where not is_active or is_archived)"
        "::numeric\n"
        "    as archived_panels,\n"
        "  count(*) filter (\n"
        "    where created_at >= now() - "
        "make_interval(hours => :hours)\n"
        "  )::numeric as created_in_range,\n"
        "  count(*) filter (\n"
        "    where is_active and expires_at >= now()\n"
        "      and expires_at < now() + interval '7 days'\n"
        "  )::numeric as expiring_7d,\n"
        "  count(*) filter (\n"
        "    where is_active and expires_at >= now()\n"
        "      and expires_at < now() + interval '30 days'\n"
        "  )::numeric as expiring_30d,\n"
        "  count(*) filter (\n"
        "    where is_active and expires_at < now()\n"
        "  )::numeric as expired_but_active,\n"
        "  count(*) filter (\n"
        "    where is_active and expires_at is null\n"
        "  )::numeric as missing_expiry,\n"
        "  count(*) filter (\n"
        "    where is_active and now() - "
        "coalesce(activated_at, created_at)"
        " < interval '30 days'\n"
        "  )::numeric as active_age_under_30d,\n"
        "  count(*) filter (\n"
        "    where is_active and now() - "
        "coalesce(activated_at, created_at)"
        " >= interval '30 days'\n"
        "      and now() - coalesce(activated_at, created_at)"
        " < interval '120 days'\n"
        "  )::numeric as active_age_30_119d,\n"
        "  count(*) filter (\n"
        "    where is_active and now() - "
        "coalesce(activated_at, created_at)"
        " >= interval '120 days'\n"
        "  )::numeric as active_age_120d_plus,\n"
        "  coalesce(sum(generated_kwh), 0)::numeric as "
        "generated_kwh_total,\n"
        "  coalesce(sum(base_gen_per_sec) filter (where "
        "is_active), 0)::numeric"
        " as active_base_rate_total,\n"
        "  coalesce(avg(\n"
        "    extract(epoch from (\n"
        "      coalesce(archived_at, now()) -\n"
        "      coalesce(activated_at, created_at)\n"
        "    )) / 86400.0\n"
        "  ), 0)::numeric as avg_lifetime_days\n"
        f"from {CORE_SCHEMA}.panels\n"
    )
    trend_q = _trusted_static_sql(
        "select\n"  # nosec B608
        "  date_trunc(:bucket, created_at) as bucket_ts,\n"
        "  count(*)::numeric as value\n"
        f"from {CORE_SCHEMA}.panels\n"
        "where created_at >= now() - make_interval(hours => :hours)\n"
        "group by bucket_ts\n"
        "order by bucket_ts asc\n"
    )
    params = {"hours": int(range_hours), "bucket": bucket}
    return await _first_mapping(
        db, snapshot_q, params
    ), await _all_mappings(db, trend_q, params)


async def read_withdrawals(
    db: AsyncSession, *, range_hours: int, bucket: str
):
    await _set_statement_timeout(db)
    snapshot_q = _trusted_static_sql(
        "select\n"  # nosec B608
        "  count(*)::numeric as total_count,\n"
        "  count(*) filter (where status = 'PENDING')::numeric\n"
        "    as pending_count,\n"
        "  count(*) filter (where status = 'PAID')::numeric\n"
        "    as paid_count,\n"
        "  count(*) filter (where status = 'REJECTED')::numeric\n"
        "    as rejected_count,\n"
        "  count(*) filter (where status = 'CANCELED')::numeric\n"
        "    as canceled_count,\n"
        "  coalesce(sum(amount) filter (\n"
        "    where status = 'PAID'\n"
        "      and coalesce(processed_at, created_at) >=\n"
        "        now() - make_interval(hours => :hours)\n"
        "  ), 0)::numeric as total_amount_paid_in_range\n"
        f"from {CORE_SCHEMA}.withdraw_requests\n"
    )
    trend_q = _trusted_static_sql(
        "select\n"  # nosec B608
        "  date_trunc(:bucket, created_at) as bucket_ts,\n"
        "  count(*)::numeric as value\n"
        f"from {CORE_SCHEMA}.withdraw_requests\n"
        "where created_at >= now() - make_interval(hours => :hours)\n"
        "group by bucket_ts\n"
        "order by bucket_ts asc\n"
    )
    params = {"hours": int(range_hours), "bucket": bucket}
    return await _first_mapping(
        db, snapshot_q, params
    ), await _all_mappings(db, trend_q, params)


async def read_deposits(
    db: AsyncSession, *, range_hours: int, bucket: str
):
    await _set_statement_timeout(db)
    snapshot_q = _trusted_static_sql(
        "select\n"  # nosec B608
        "  count(*) filter (where status = 'PENDING')\n"
        "    ::numeric as pending_intents,\n"
        "  count(*) filter (where status = 'CONFIRMED')::numeric\n"
        "    as auto_credited,\n"
        "  count(*) filter (\n"
        "    where status in ("
        "'pending_manual', 'parsed_pending_mapping')\n"
        "  )::numeric as manual_review,\n"
        "  count(*) filter (where status like 'error%')::numeric\n"
        "    as error_count,\n"
        "  coalesce(sum(efhc_amount_d8) filter (\n"
        "    where status = 'CONFIRMED'\n"
        "      and updated_at >= now() - "
        "make_interval(hours => :hours)\n"
        "  ), 0)::numeric as total_credited_in_range\n"
        f"from {CORE_SCHEMA}.payment_intents\n"
    )
    trend_q = _trusted_static_sql(
        "select\n"  # nosec B608
        "  date_trunc(:bucket, created_at) as bucket_ts,\n"
        "  count(*)::numeric as value\n"
        f"from {CORE_SCHEMA}.payment_intents\n"
        "where created_at >= now() - make_interval(hours => :hours)\n"
        "group by bucket_ts\n"
        "order by bucket_ts asc\n"
    )
    params = {"hours": int(range_hours), "bucket": bucket}
    return await _first_mapping(
        db, snapshot_q, params
    ), await _all_mappings(db, trend_q, params)


async def read_withdrawal_payout_analytics(
    db: AsyncSession, *, range_hours: int, bucket: str
) -> Mapping[str, Any] | None:
    # Reuse the existing bounded report transaction and statement
    # timeout.
    query = _trusted_static_sql(
        "with period as (select now() as period_end),\n"  # nosec B608
        "paid as materialized (\n"
        " select w.amount, w.processed_at\n"
        f" from {CORE_SCHEMA}.withdraw_requests w cross join period p\n"
        " where w.status = 'PAID' and w.processed_at is not null\n"
        " and w.processed_at >= p.period_end - "
        "make_interval(hours => :hours)\n"
        " and w.processed_at <= p.period_end\n"
        " and nullif(btrim(w.tx_hash), '') is not null\n"
        " and exists (\n"
        f"  select 1 from {ADMIN_SCHEMA}.admin_action_log l\n"
        "  where l.target_type = 'withdrawal' and "
        "l.target_id = cast(w.id as text)\n"
        "  and ((l.action = 'WITHDRAWAL_PAYOUT_NETWORK_RECONCILED'\n"
        "    and l.details_json -> 'meta' ->> 'source' = "
        "'scheduler_network_reconciliation'\n"
        "    and l.details_json -> 'meta' ->> 'tx_hash' = w.tx_hash)\n"
        "   or (l.action = 'WITHDRAWAL_WALLET_SEND_CONFIRMED'\n"
        "    and right(l.details_json ->> 'details', "
        "length('; tx_hash=' || w.tx_hash))\n"
        "       = '; tx_hash=' || w.tx_hash))\n"
        " )) ,\n"
        "series as (\n"
        " select date_trunc(:bucket, processed_at, 'UTC') "
        "as bucket_ts, sum(amount) as amount\n"
        " from paid group by bucket_ts\n"
        ")\n"
        "select p.period_end,\n"
        " coalesce((select sum(amount) from paid), 0) as "
        "paid_total_efhc,\n"
        f" coalesce((select sum(amount) from {CORE_SCHEMA}."
        "withdraw_requests\n"
        "          where status = 'PENDING'), 0) as "
        "pending_total_efhc,\n"
        " coalesce((select jsonb_agg(jsonb_build_object(\n"
        "   'bucket', to_char(bucket_ts at time zone "
        "'UTC', 'YYYY-MM-DD\"T\"HH24:MI:SS\"Z\"'),\n"
        "   'amount_efhc', amount::text) order by "
        "bucket_ts) from series), '[]'::jsonb)\n"
        " as confirmed_paid_dynamics\n"
        "from period p"
    )
    return await _first_mapping(
        db, query, {"hours": int(range_hours), "bucket": bucket}
    )
