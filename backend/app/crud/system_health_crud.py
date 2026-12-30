from __future__ import annotations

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
