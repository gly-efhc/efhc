from __future__ import annotations

from datetime import datetime

from app.core.scheduler_background_health import (
    BACKGROUND_STATUSES,
    FINAL_BACKGROUND_STATUSES,
)
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession


async def ping(db: AsyncSession) -> None:
    await db.execute(text("SELECT 1"))


async def migration_version(db: AsyncSession):
    version = (
        await db.execute(
            text(
                "SELECT version_num FROM efhc_core.alembic_version "
                "LIMIT 1"
            )
        )
    ).scalar_one_or_none()
    return version


async def watcher_latest(db: AsyncSession):
    q = text(
        "\n".join(
            [
                "SELECT status, executed_at",
                "FROM efhc_core.scheduler_task_log",
                "WHERE task_name = 'check_ton_inbox'",
                "ORDER BY executed_at DESC NULLS LAST, id DESC",
                "LIMIT 1",
            ]
        )
    )
    return (await db.execute(q)).first()


async def withdraw_columns(
    db: AsyncSession, *, schema: str
) -> set[str]:
    q = text(
        "\n".join(
            [
                "SELECT column_name",
                "FROM information_schema.columns",
                "WHERE table_schema = :schema",
                "  AND table_name = 'withdraw_requests'",
            ]
        )
    )
    r = await db.execute(q, {"schema": schema})
    cols = {str(x[0]) for x in r.fetchall()}
    return cols


async def ping_scalar(db: AsyncSession):
    return (await db.execute(text("SELECT 1"))).scalar_one_or_none()


async def database_size(db: AsyncSession) -> int:
    result = await db.execute(
        text("SELECT pg_database_size(current_database())")
    )
    return int(result.scalar_one())



async def database_runtime_counts(db: AsyncSession) -> dict[str, int]:
    # Aggregate counts only, no query text or client addresses.
    result = await db.execute(text("""
        SELECT current_setting('max_connections')::int
                   AS max_connections,
               count(*) FILTER (WHERE backend_type = 'client backend')
                   AS current_connections,
               count(*) FILTER (WHERE state = 'active'
                   AND datname = current_database()
                   AND pid <> pg_backend_pid()) AS active_queries,
               count(*) FILTER (WHERE state = 'active'
                   AND datname = current_database()
                   AND pid <> pg_backend_pid()
                   AND query_start <
                       clock_timestamp() - interval '30 sec')
                   AS long_running_queries,
               count(*) FILTER (WHERE datname = current_database()
                   AND wait_event_type = 'Lock') AS waiting_locks
        FROM pg_stat_activity
    """))
    row = result.mappings().one()
    return {key: int(row[key]) for key in (
        "max_connections", "current_connections", "active_queries",
        "long_running_queries", "waiting_locks",
    )}


async def try_storage_observation_lock(db: AsyncSession) -> bool:
    result = await db.execute(text(
        "SELECT pg_try_advisory_xact_lock(1162233923, 5456708)"
    ))
    return bool(result.scalar_one())


async def read_storage_observations(
    db: AsyncSession, keys: list[str],
) -> dict[str, str]:
    result = await db.execute(text(
        "SELECT key, value FROM efhc_core.app_settings "
        "WHERE key = ANY(:keys)"
    ), {"keys": keys})
    return {str(row[0]): str(row[1]) for row in result.fetchall()}


async def store_storage_observation(
    db: AsyncSession, *, key: str, value: str,
) -> None:
    await db.execute(text(
        "INSERT INTO efhc_core.app_settings (key, value) "
        "VALUES (:key, :value) ON CONFLICT (key) DO UPDATE "
        "SET value=EXCLUDED.value, updated_at=now()"
    ), {"key": key, "value": value})


async def lock_background_journal(
    db: AsyncSession, *, task_name: str,
) -> None:
    await db.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:name, 0))"),
        {"name": task_name},
    )


async def read_latest_background_run(
    db: AsyncSession, *, task_name: str, completed: bool = False,
):
    result = await db.execute(
        text(
            "SELECT id, status, payload, created_at, executed_at, "
            "clock_timestamp() FROM efhc_core.scheduler_task_log "
            "WHERE task_name=:name AND global_id IS NULL "
            "AND status = ANY(:statuses) ORDER BY id DESC LIMIT 1"
        ),
        {"name": task_name, "statuses": list(
            FINAL_BACKGROUND_STATUSES if completed else BACKGROUND_STATUSES
        )},
    )
    return result.first()


async def read_background_run_by_id(
    db: AsyncSession, *, task_name: str, run_id: str,
):
    result = await db.execute(
        text(
            "SELECT id, status, payload FROM efhc_core.scheduler_task_log "
            "WHERE task_name=:name AND global_id IS NULL "
            "AND status = ANY(:statuses) AND payload->>'run_id'=:run_id "
            "ORDER BY id DESC LIMIT 1"
        ),
        {"name": task_name, "run_id": run_id,
         "statuses": list(BACKGROUND_STATUSES)},
    )
    return result.first()


async def store_background_launch(
    db: AsyncSession, *, task_name: str, status: str, payload: str,
    started_at: datetime, finished_at: datetime | None,
) -> None:
    duration = (
        int((finished_at - started_at).total_seconds())
        if finished_at is not None else None
    )
    await db.execute(text(
        "INSERT INTO efhc_core.scheduler_task_log "
        "(task_name, status, payload, executed_at, created_at, "
        "updated_at, duration_sec) VALUES (:name, :status, "
        "CAST(:payload AS json), :finished_at, :started_at, "
        ":updated_at, :duration)"
    ), {"name": task_name, "status": status, "payload": payload,
        "started_at": started_at, "finished_at": finished_at,
        "updated_at": finished_at or started_at, "duration": duration})


async def complete_background_launch(
    db: AsyncSession, *, row_id: int, task_name: str,
    status: str, payload: str, started_at: datetime,
    finished_at: datetime,
) -> None:
    await db.execute(text(
        "UPDATE efhc_core.scheduler_task_log SET status=:status, "
        "payload=CAST(:payload AS json), executed_at=:finished_at, "
        "updated_at=:finished_at, duration_sec=:duration "
        "WHERE id=:id AND task_name=:name AND global_id IS NULL "
        "AND status='background_running'"
    ), {"id": row_id, "name": task_name, "status": status,
        "payload": payload, "finished_at": finished_at,
        "duration": int((finished_at - started_at).total_seconds())})


async def read_background_history(
    db: AsyncSession, *, task_name: str, hours: int,
):
    params = {"name": task_name, "statuses": list(BACKGROUND_STATUSES),
              "hours": hours}
    counts = await db.execute(text(
        "SELECT COUNT(*) AS launches, "
        "COUNT(*) FILTER (WHERE status='background_ok') AS ok, "
        "COUNT(*) FILTER (WHERE status='background_partial') AS partial, "
        "COUNT(*) FILTER (WHERE status='background_idle') AS idle, "
        "COUNT(*) FILTER (WHERE status='background_error') AS errors, "
        "COUNT(*) FILTER (WHERE status='background_running') AS open, "
        "COUNT(*) FILTER (WHERE payload->>'late_launch'='true') AS late "
        "FROM efhc_core.scheduler_task_log WHERE task_name=:name "
        "AND global_id IS NULL AND status = ANY(:statuses) "
        "AND created_at >= clock_timestamp() - "
        "make_interval(hours => CAST(:hours AS integer))"
    ), params)
    recent = await db.execute(text(
        "SELECT status, payload "
        "FROM efhc_core.scheduler_task_log WHERE task_name=:name "
        "AND global_id IS NULL AND status = ANY(:statuses) "
        "AND created_at >= clock_timestamp() - "
        "make_interval(hours => CAST(:hours AS integer)) "
        "AND (status IN ('background_partial','background_error', "
        "'background_running') OR payload->>'late_launch'='true') "
        "ORDER BY id DESC LIMIT 20"
    ), params)
    return counts.one(), recent.fetchall()


async def read_provider_collection_health(db: AsyncSession):
    # No provider payload, wallet, observations or identities are returned.
    result = await db.execute(text(
        "SELECT DISTINCT ON (task_name) task_name, status, executed_at, "
        "(payload->>'coverage_proven') = 'true' AS coverage_proven, "
        "MAX(executed_at) FILTER (WHERE status = 'observed' "
        "AND payload->>'coverage_proven' = 'true') "
        "OVER (PARTITION BY task_name) AS last_verified_at "
        "FROM efhc_core.scheduler_task_log "
        "WHERE task_name IN ('ton_sdk_candidate_tonapi', "
        "'ton_sdk_candidate_toncenter') AND global_id IS NULL "
        "AND status IN ('observed', 'partial') "
        "AND executed_at IS NOT NULL "
        "AND payload->>'kind' = 'sdk_runtime_pass' "
        "AND payload->>'network' = 'mainnet' "
        "ORDER BY task_name, executed_at DESC, id DESC"
    ))
    return result.fetchall()


async def read_vip_collection_cursor(db: AsyncSession):
    result = await db.execute(text(
        "SELECT value FROM efhc_core.app_settings WHERE key = "
        "'scheduler.vip_collection.observation'"
    ))
    return result.scalar_one_or_none()
