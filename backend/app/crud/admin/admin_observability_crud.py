from __future__ import annotations

from dataclasses import dataclass

from app.core.config_core import get_settings
from app.core.sql_aliases_core import canon_schema
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql.elements import TextClause

_settings = get_settings()
CORE_SCHEMA = canon_schema(
    getattr(_settings, "DB_SCHEMA_CORE", "efhc_core") or "efhc_core"
)


def _trusted_static_sql(query: str) -> TextClause:
    # Здесь используются только статические фрагменты canon_schema()
    # и MetricConfig, выбранные из Literal-ограниченного набора метрик.
    # Пользовательские значения остаются bind-параметрами execute().
    return text(query)


@dataclass(frozen=True)
class MetricConfig:
    table: str
    ts_column: str
    value_sql: str
    unit: str
    source: str


METRICS: dict[str, MetricConfig] = {
    "users_created": MetricConfig(
        table=f"{CORE_SCHEMA}.users",
        ts_column="created_at",
        value_sql="count(*)::numeric",
        unit="users",
        source="users.created_at",
    ),
    "panels_created": MetricConfig(
        table=f"{CORE_SCHEMA}.panels",
        ts_column="created_at",
        value_sql="count(*)::numeric",
        unit="panels",
        source="panels.created_at",
    ),
    "withdrawals_created": MetricConfig(
        table=f"{CORE_SCHEMA}.withdraw_requests",
        ts_column="created_at",
        value_sql="count(*)::numeric",
        unit="withdrawals",
        source="withdraw_requests.created_at",
    ),
    "payment_intents_created": MetricConfig(
        table=f"{CORE_SCHEMA}.payment_intents",
        ts_column="created_at",
        value_sql="count(*)::numeric",
        unit="payment_intents",
        source="payment_intents.created_at",
    ),
    "efhc_transfer_count": MetricConfig(
        table=f"{CORE_SCHEMA}.efhc_transfers_log",
        ts_column="created_at",
        value_sql="count(*)::numeric",
        unit="events",
        source="efhc_transfers_log.created_at",
    ),
    "efhc_transfer_amount": MetricConfig(
        table=f"{CORE_SCHEMA}.efhc_transfers_log",
        ts_column="created_at",
        value_sql="coalesce(sum(amount), 0)::numeric",
        unit="EFHC gross turnover",
        source="efhc_transfers_log.amount gross turnover",
    ),
    "efhc_credit_amount": MetricConfig(
        table=f"{CORE_SCHEMA}.efhc_transfers_log",
        ts_column="created_at",
        value_sql=(
            "coalesce(sum(amount) filter "
            "(where direction = 'credit'), 0)::numeric"
        ),
        unit="EFHC credit",
        source="efhc_transfers_log.amount where direction=credit",
    ),
    "efhc_debit_amount": MetricConfig(
        table=f"{CORE_SCHEMA}.efhc_transfers_log",
        ts_column="created_at",
        value_sql=(
            "coalesce(sum(amount) filter "
            "(where direction = 'debit'), 0)::numeric"
        ),
        unit="EFHC debit",
        source="efhc_transfers_log.amount where direction=debit",
    ),
}


async def read_summary(db: AsyncSession):
    await db.execute(text("SET LOCAL statement_timeout = '750ms'"))
    q = _trusted_static_sql(
        "with\n"  # nosec B608
        "users as (\n"
        f"  select count(*)::bigint as total from {CORE_SCHEMA}.users\n"
        "),\n"
        "transfers as (\n"
        "  select\n"
        "    count(*)::bigint as total,\n"
        "    coalesce(sum(amount), 0)::numeric as amount_total\n"
        f"  from {CORE_SCHEMA}.efhc_transfers_log\n"
        "),\n"
        "panels as (\n"
        "  select count(*)::bigint as total "
        f"from {CORE_SCHEMA}.panels\n"
        "),\n"
        "withdraws as (\n"
        "  select\n"
        "    count(*)::bigint as total,\n"
        "    count(*) filter (where status = 'PENDING')::bigint\n"
        "      as pending\n"
        f"  from {CORE_SCHEMA}.withdraw_requests\n"
        "),\n"
        "intents as (\n"
        "  select\n"
        "    count(*)::bigint as total,\n"
        "    count(*) filter (\n"
        "      where status in ('pending','created')\n"
        "    )::bigint as pending\n"
        f"  from {CORE_SCHEMA}.payment_intents\n"
        ")\n"
        "select\n"
        "  users.total as users_total,\n"
        "  transfers.total as transfers_total,\n"
        "  transfers.amount_total as transfers_amount_total,\n"
        "  panels.total as panels_total,\n"
        "  withdraws.total as withdraws_total,\n"
        "  withdraws.pending as withdraws_pending,\n"
        "  intents.total as intents_total,\n"
        "  intents.pending as intents_pending\n"
        "from users\n"
        "cross join transfers\n"
        "cross join panels\n"
        "cross join withdraws\n"
        "cross join intents\n"
    )
    result = (await db.execute(q)).mappings().first()
    return result


async def read_timeseries(
    db: AsyncSession, *, metric: str, bucket: str, range_hours: int
):
    config = METRICS[str(metric)]
    await db.execute(text("SET LOCAL statement_timeout = '750ms'"))
    q = _trusted_static_sql(
        "select\n"  # nosec B608
        f"  date_trunc(:bucket, {config.ts_column}) as bucket_ts,\n"
        f"  {config.value_sql} as value\n"
        f"from {config.table}\n"
        f"where {config.ts_column} >=\n"
        "  now() - make_interval(hours => :hours)\n"
        "group by bucket_ts\n"
        "order by bucket_ts asc\n"
    )
    rows = (
        await db.execute(
            q,
            {"bucket": bucket, "hours": int(range_hours)},
        )
    ).all()
    return config, rows
